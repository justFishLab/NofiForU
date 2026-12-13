#!/usr/bin/env python3
"""
pipelines/bpy_head.py - head-only build.

Why this exists: the body pipeline renders a whole figure with no materials, so the
face reads as a mannequin at review size. This stage stops at the neck, keeps the
mesh dense and smooth, and shades it, so the head itself can be judged.

    blender -b --factory-startup --python pipeline/blender/bpy_head.py -- \
        --recipe pipeline/recipes/hero_head.json --out build

Stages
    head    build the head, shade it, export head.glb
    review  three Cycles CPU views of head.glb
    all     both

The shape pass is analytic: it moves vertices inside a vertical band, weighted toward
the front of the head, so the silhouette changes without needing MPFB's target packs.
"""
import argparse
import json
import math
import os
import sys


# --------------------------------------------------------------------- utils
def parse_args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--stage", default="all", choices=["head", "review", "all"])
    ap.add_argument("--out", default="build")
    return ap.parse_args(argv)


def enable_mpfb():
    import bpy
    mod = "bl_ext.user_default.mpfb"
    try:
        bpy.ops.preferences.addon_enable(module=mod)
    except Exception as e:
        raise RuntimeError(f"could not enable MPFB ({mod}): {e}")


def mpfb():
    import importlib
    base = "bl_ext.user_default.mpfb"
    return {
        "HumanService": importlib.import_module(f"{base}.services.humanservice").HumanService,
        "HumanObjectProperties":
            importlib.import_module(f"{base}.entities.objectproperties").HumanObjectProperties,
    }


def srgb_to_linear(c):
    """Blender colours are linear; hex values are sRGB."""
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def hex_lin(h, alpha=1.0):
    h = h.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    return (srgb_to_linear(r), srgb_to_linear(g), srgb_to_linear(b), alpha)


def smoothstep(t):
    t = min(1.0, max(0.0, t))
    return t * t * (3.0 - 2.0 * t)


# ------------------------------------------------------------------- shaping
def head_vertex_indices(obj):
    """Indices of vertices above the neck: the top ~30 cm of the figure."""
    import bpy
    bpy.context.view_layer.update()
    zs = [v.co.z for v in obj.data.vertices]
    cut = max(zs) - 0.30
    return [i for i, v in enumerate(obj.data.vertices) if v.co.z >= cut], cut


def band_weight(t, lo, hi, feather=0.10):
    """1.0 inside [lo, hi], fading out over `feather` on both sides."""
    if t < lo - feather or t > hi + feather:
        return 0.0
    if lo <= t <= hi:
        return 1.0
    if t < lo:
        return smoothstep((t - (lo - feather)) / feather)
    return smoothstep(((hi + feather) - t) / feather)


def shape_head(mesh, box, cfg):
    """Move head vertices inside vertical bands, biased toward the face (-Y)."""
    import mathutils
    zs = [v.co.z for v in mesh.data.vertices]
    z0, z1 = min(zs) + cfg.get("_band_min", 0.0), max(zs)
    span = max(1e-6, z1 - z0)
    fwd = mathutils.Vector((0.0, -1.0, 0.0))
    bands = (
        ("cheek", cfg.get("cheek", 1.0), cfg.get("cheek_band", [0.33, 0.55]), 1.0),
        ("jaw", cfg.get("jaw", 1.0), cfg.get("jaw_band", [0.02, 0.20]), 1.0),
        ("forehead", cfg.get("forehead", 1.0), cfg.get("forehead_band", [0.62, 0.86]), 0.7),
    )
    moved = 0
    for v in mesh.data.vertices:
        co = v.co
        t = (co.z - z0) / span
        front = max(0.0, co.normalized().dot(fwd) if co.length else 0.0)
        face_bias = 0.35 + 0.65 * front      # the back of the skull barely moves

        for _, scale, (lo, hi), bias in bands:
            w = band_weight(t, lo, hi) * face_bias * bias
            if w <= 0.0 or abs(scale - 1.0) < 1e-6:
                continue
            co.x *= 1.0 + (scale - 1.0) * w
            co.y *= 1.0 + (scale - 1.0) * w * 0.55

        # chin and lips get a forward nudge rather than a scale
        for key, band in (("chin_forward", None), ("lip_fullness", None)):
            amount = float(cfg.get(key, 0.0))
            if amount == 0.0:
                continue
            lo, hi = cfg.get(f"{key.split('_')[0]}_band", [0.05, 0.20])
            w = band_weight(t, lo, hi) * face_bias
            if w > 0.0:
                v.co.y -= amount * w
        moved += 1
    mesh.data.update()
    return moved


def slice_head(mesh, cut_z, close_bottom=True):
    """Keep everything above the jaw cut: a bust, not a whole person."""
    import bmesh, bpy
    bpy.context.view_layer.objects.active = mesh
    bm = bmesh.new()
    bm.from_mesh(mesh.data)
    geom = bm.verts[:] + bm.edges[:] + bm.faces[:]
    bmesh.ops.bisect_plane(
        bm, geom=geom, dist=1e-6, plane_co=(0.0, 0.0, cut_z), plane_no=(0.0, 0.0, 1.0),
        clear_inner=True,
    )
    bm.to_mesh(mesh.data)
    bm.free()
    mesh.data.update()

    if close_bottom:
        bpy.ops.object.select_all(action="DESELECT")
        mesh.select_set(True)
        bpy.context.view_layer.objects.active = mesh
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.mesh.fill_holes(sides=0)
        bpy.ops.mesh.normals_make_consistent(inside=False)
        bpy.ops.object.mode_set(mode="OBJECT")


# ----------------------------------------------------------------- materials
def build_skin_material(palette, features, name="HeadSkin"):
    """
    Principled skin with the measured palette. Blush, lips, brows and the lash line are
    masks driven by the vertex position (Object coordinates are metres from the origin),
    so they need no UV unwrap and survive subdivision.
    """
    import bpy
    from mathutils import Vector

    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.55
    bsdf.inputs["Specular IOR Level"].default_value = 0.35
    if "Subsurface Weight" in bsdf.inputs:
        bsdf.inputs["Subsurface Weight"].default_value = 0.12
        bsdf.inputs["Subsurface Radius"].default_value = (0.9, 0.35, 0.25)
        if "Subsurface Scale" in bsdf.inputs:
            bsdf.inputs["Subsurface Scale"].default_value = 0.010
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    coord = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(coord.outputs["Object"], sep.inputs["Vector"])

    def map_range(value_socket, lo, hi):
        m = nt.nodes.new("ShaderNodeMapRange")
        m.clamp = True
        m.inputs["From Min"].default_value = lo
        m.inputs["From Max"].default_value = hi
        nt.links.new(value_socket, m.inputs["Value"])
        return m.outputs["Result"]

    def band(value_socket, lo, hi, feather):
        a = map_range(value_socket, lo - feather, lo)
        b = map_range(value_socket, hi, hi + feather)
        inv = nt.nodes.new("ShaderNodeMath")
        inv.operation = "SUBTRACT"
        inv.inputs[0].default_value = 1.0
        nt.links.new(b, inv.inputs[1])
        mul = nt.nodes.new("ShaderNodeMath")
        mul.operation = "MULTIPLY"
        nt.links.new(a, mul.inputs[0])
        nt.links.new(inv.outputs["Value"], mul.inputs[1])
        return mul.outputs["Value"]

    def mul(a_socket, b_socket):
        m = nt.nodes.new("ShaderNodeMath")
        m.operation = "MULTIPLY"
        nt.links.new(a_socket, m.inputs[0])
        nt.links.new(b_socket, m.inputs[1])
        return m.outputs["Value"]

    def scale(socket, amount):
        m = nt.nodes.new("ShaderNodeMath")
        m.operation = "MULTIPLY"
        m.use_clamp = True
        nt.links.new(socket, m.inputs[0])
        m.inputs[1].default_value = amount
        return m.outputs["Value"]

    def mix(base_socket, mask_socket, color):
        mx = nt.nodes.new("ShaderNodeMix")
        mx.data_type = "RGBA"
        mx.blend_type = "MIX"
        nt.links.new(base_socket, mx.inputs[6])
        mx.inputs[7].default_value = hex_lin(color)
        nt.links.new(mask_socket, mx.inputs[0])
        return mx.outputs[2]

    def blob(center, radius):
        """1.0 at `center`, 0 by `radius` away — soft and radial."""
        d = nt.nodes.new("ShaderNodeVectorMath")
        d.operation = "DISTANCE"
        d.inputs[1].default_value = center
        nt.links.new(coord.outputs["Object"], d.inputs[0])
        return map_range(d.outputs["Value"], radius, radius * 0.15)

    # base colour is a node, so every mask has something to mix into
    base = nt.nodes.new("ShaderNodeRGB")
    base.outputs[0].default_value = hex_lin(palette.get("skin", "#DDB3A0"))
    color = base.outputs[0]

    # --- blush: two soft patches on the cheekbones (sampled from the reference)
    for sign in (-1.0, 1.0):
        near = blob((sign * features.get("blush_x", 0.26), -0.085,
                     features.get("blush_z", 0.40)), features.get("blush_r", 0.11))
        color = mix(color, scale(near, 0.45), palette.get("blush", "#D98C82"))

    # --- only the front half of the head gets features
    front = map_range(sep.outputs["Y"], -0.015, -0.065)

    # --- lips: a horizontal patch, nudged onto the mouth
    lip_z = features.get("brow_z", 0.545) - 0.40
    h = features.get("lip_height", 0.055)
    lips = band(sep.outputs["Z"], lip_z - h * 0.5, lip_z + h * 0.5, 0.010)
    color = mix(color, scale(mul(lips, front), 0.9), palette.get("lips", "#8E3A34"))

    # --- brows: two short bars above each eye
    ex = features.get("eye_x", 0.17)
    brow_z = features.get("brow_z", 0.545)
    bh = features.get("brow_height", 0.028)
    for lo, hi in ((-ex - 0.075, -ex + 0.062), (ex - 0.062, ex + 0.075)):
        side = band(sep.outputs["X"], lo, hi, 0.012)
        bar = band(sep.outputs["Z"], brow_z - bh * 0.5, brow_z + bh * 0.5, 0.010)
        color = mix(color, scale(mul(mul(side, bar), front), 0.85),
                    palette.get("brows", "#4A342D"))

    # --- lash line: a thin dark slit under the brow
    eye_z = features.get("eye_z", 0.505)
    lash = band(sep.outputs["Z"], eye_z - 0.007, eye_z + 0.007, 0.006)
    span = band(sep.outputs["X"], 0.05, ex + 0.05, 0.012)
    color = mix(color, scale(mul(mul(lash, span), front), 0.9), palette.get("eye", "#2A1D18"))

    nt.links.new(color, bsdf.inputs["Base Color"])
    return mat


# -------------------------------------------------------------------- stages
def stage_head(recipe, out):
    import bpy
    bpy.ops.wm.read_factory_settings(use_empty=True)
    enable_mpfb()
    svc = mpfb()

    human = svc["HumanService"].create_human()
    for key, value in recipe["body"].get("phenotype", {}).items():
        try:
            svc["HumanObjectProperties"].set_value(key, float(value), entity_reference=human)
        except Exception as e:
            print(f"[warn] phenotype '{key}' not set: {e}")

    mesh = human
    if mesh.type != "MESH":
        mesh = next((c for c in human.children if c.type == "MESH"), mesh)
    print(f"[info] base mesh: {len(mesh.data.vertices)} verts")

    head_cfg = dict(recipe.get("head", {}).get("shape", {}))
    head_cfg.update(recipe.get("head", {}).get("features", {}))

    # 1. neck cut: keep the head plus a short neck
    zs = [v.co.z for v in mesh.data.vertices]
    top = max(zs)
    cut = top - (0.245 + float(recipe.get("head", {}).get("neck_length_m", 0.10)))
    head_cfg["_band_min"] = cut
    slice_head(mesh, cut)
    print(f"[info] after cut: {len(mesh.data.vertices)} verts")

    # 2. shape in bands
    moved = shape_head(mesh, None, head_cfg)
    print(f"[info] shaped {moved} verts")

    # 3. smooth shading + one level of subdivision
    bpy.ops.object.select_all(action="DESELECT")
    mesh.select_set(True)
    bpy.context.view_layer.objects.active = mesh
    bpy.ops.object.shade_smooth()
    # MPFB keeps its macro sliders as shape keys; a modifier cannot be applied on top of
    # them, and the sliders are already baked into the coordinates by now.
    if mesh.data.shape_keys:
        mesh.shape_key_clear()
        print("[info] cleared shape keys so the mesh can be subdivided")
    levels = int(recipe.get("head", {}).get("subsurf", 1))
    if levels > 0:
        mod = mesh.modifiers.new("Smooth", "SUBSURF")
        mod.levels = levels
        mod.render_levels = levels
        bpy.ops.object.modifier_apply(modifier=mod.name)
    print(f"[info] after subdivision: {len(mesh.data.vertices)} verts")

    # 4. skin
    palette = recipe.get("head", {}).get("palette", {})
    feats = recipe.get("head", {}).get("features", {})
    mesh.data.materials.clear()
    mesh.data.materials.append(build_skin_material(palette, feats))

    os.makedirs(out, exist_ok=True)
    glb = os.path.join(out, "head.glb")
    bpy.ops.object.select_all(action="DESELECT")
    mesh.select_set(True)
    bpy.ops.export_scene.gltf(filepath=glb, export_format="GLB", use_selection=True,
                              export_apply=True)

    meta = {
        "stage": "head",
        "vertices": len(mesh.data.vertices),
        "faces": len(mesh.data.polygons),
        "height_m": round(float(mesh.dimensions.z), 3),
        "glb": glb,
        "glb_bytes": os.path.getsize(glb),
        "palette": palette,
    }
    json.dump(meta, open(os.path.join(out, "head_meta.json"), "w"), indent=2)
    print("[meta]", json.dumps(meta))
    return glb


def scene_setup(recipe, transparent=False):
    import bpy
    sc = bpy.context.scene
    r = recipe["render"]
    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.samples = int(r.get("samples", 64))
    sc.cycles.use_denoising = True
    sc.render.resolution_x, sc.render.resolution_y = r.get("resolution", [760, 950])
    sc.render.film_transparent = transparent
    sc.view_settings.view_transform = "Filmic" if "Filmic" in [
        t.name for t in sc.view_settings.bl_rna.properties["view_transform"].enum_items] else "Standard"

    w = bpy.data.worlds.new("W")
    w.use_nodes = True
    bg = w.node_tree.nodes["Background"]
    bg.inputs[0].default_value = (0.045, 0.05, 0.06, 1.0)
    bg.inputs[1].default_value = 0.9
    sc.world = w

    # soft three-point light: a face is judged by its shading gradient, not by flat fill
    for name, loc, energy, size in (
        ("key", (0.9, -1.1, 0.9), 55, 0.9),
        ("fill", (-1.0, -0.8, 0.4), 18, 1.4),
        ("rim", (0.0, 1.2, 0.8), 30, 1.0),
    ):
        bpy.ops.object.light_add(type="AREA", location=loc)
        lt = bpy.context.object
        lt.name = name
        lt.data.energy = energy
        lt.data.size = size
        lt.rotation_euler = (0.0, 0.0, 0.0)
        # aim the light at the head centre (0, 0, ~0.1 above the cut)
        from mathutils import Vector
        d = Vector((0.0, 0.0, 0.16)) - lt.location
        lt.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
    return sc


def add_camera(sc, location, target, lens=85):
    import bpy
    from mathutils import Vector
    bpy.ops.object.camera_add(location=location)
    cam = bpy.context.object
    cam.data.lens = lens
    cam.rotation_euler = (Vector(target) - cam.location).to_track_quat("-Z", "Y").to_euler()
    sc.camera = cam
    return cam


def stage_review(recipe, out, glb=None):
    import bpy
    glb = glb or os.path.join(out, "head.glb")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=glb)
    meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    zs = [(o.matrix_world @ v.co).z for o in meshes for v in o.data.vertices]
    cz = (min(zs) + max(zs)) / 2 + 0.035

    sc = scene_setup(recipe)
    dist = 0.62
    for name, ang in (("front", 0.0), ("side", 90.0), ("34", 38.0)):
        for c in [o for o in bpy.data.objects if o.type == "CAMERA"]:
            bpy.data.objects.remove(c, do_unlink=True)
        a = math.radians(ang)
        add_camera(sc, (math.sin(a) * dist, -math.cos(a) * dist, cz + 0.02), (0.0, 0.0, cz))
        path = os.path.join(out, f"head_{name}.png")
        sc.render.filepath = path
        bpy.ops.render.render(write_still=True)
        print("[ok] head review", name, path)
    return True


def main():
    a = parse_args()
    recipe = json.load(open(a.recipe))
    os.makedirs(a.out, exist_ok=True)
    if a.stage in ("head", "all"):
        stage_head(recipe, a.out)
    if a.stage in ("review", "all"):
        stage_review(recipe, a.out)
    print("[done] stage:", a.stage)


if __name__ == "__main__":
    main()
