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
        "TargetService": importlib.import_module(f"{base}.services.targetservice").TargetService,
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

def read_geometry(mesh):
    """
    Where the face actually is. MPFB puts the origin at the feet, so every feature
    position has to be measured, never hardcoded: crown, nose tip and head half-width
    are enough to place eyes, brows, lips and blush relative to the real skull.
    """
    zs = [v.co.z for v in mesh.data.vertices]
    top, bottom = max(zs), min(zs)
    # the bust is cut 0.345 m below the crown, which is ~1.47 head heights
    H = (top - bottom) / 1.47

    band = [v for v in mesh.data.vertices if top - 0.80 * H <= v.co.z <= top - 0.50 * H]
    nose = min(band, key=lambda v: v.co.y)
    halfw = max(abs(v.co.x) for v in band)

    geo = {
        "top": top, "bottom": bottom, "H": H,
        "nose_y": nose.co.y, "nose_z": nose.co.z,
        "halfw": halfw,
        "eye_z": nose.co.z + 0.27 * H,
        "brow_z": nose.co.z + 0.35 * H,
        "lips_z": nose.co.z - 0.13 * H,
        "blush_z": nose.co.z - 0.02 * H,
        "eye_x": 0.42 * halfw,
        "blush_x": 0.58 * halfw,
    }
    print("[geo]", json.dumps({k: (round(v, 4) if isinstance(v, (int, float)) else v)
                               for k, v in geo.items()}))
    return geo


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
        ("lower_cheek", cfg.get("lower_cheek", 1.0), cfg.get("lower_cheek_band", [0.16, 0.36]), 1.0),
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


def count_islands(mesh):
    """Number of disconnected shells in the mesh."""
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(mesh.data)
    bm.verts.ensure_lookup_table()
    seen, islands = set(), 0
    for v in bm.verts:
        if v.index in seen:
            continue
        islands += 1
        stack = [v]
        while stack:
            cur = stack.pop()
            if cur.index in seen:
                continue
            seen.add(cur.index)
            for e in cur.link_edges:
                other = e.other_vert(cur)
                if other.index not in seen:
                    stack.append(other)
    bm.free()
    return islands


def report_islands(mesh, tag):
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(mesh.data)
    bm.verts.ensure_lookup_table()
    seen = set()
    rows = []
    for v in bm.verts:
        if v.index in seen:
            continue
        comp, stack = [], [v]
        while stack:
            cur = stack.pop()
            if cur.index in seen:
                continue
            seen.add(cur.index)
            comp.append(cur)
            for e in cur.link_edges:
                o = e.other_vert(cur)
                if o.index not in seen:
                    stack.append(o)
        zs = [c.co.z for c in comp]
        xs = [c.co.x for c in comp]
        rows.append((len(comp), min(zs), max(zs), max(abs(x) for x in xs)))
    rows.sort(reverse=True)
    print(f"[islands:{tag}] {len(rows)} shells")
    for n, z0, z1, w in rows[:8]:
        print(f"    {n:6d} verts  z {z0:.3f}..{z1:.3f}  half-width {w:.3f}")
    bm.free()
    return rows


# z range of each lash strip, taken while the geometry still exists
_LASHES = {}


def open_lids(svc, human, cfg):
    """
    Raise the upper and lower lids with MPFB's own targets.

    ``data/targets/eyes/{l,r}-eye-height{1,2,3}-incr.target.gz`` widen the lid opening;
    the target stack is loaded through TargetService.bulk_load_targets, the same call MPFB
    uses for a saved human preset, so the weights behave exactly as they do in the UI.
    """
    import bpy

    if not cfg:
        return
    stack = []
    for num, weight in (("1", cfg.get("height1")), ("2", cfg.get("height2")), ("3", cfg.get("height3"))):
        if not weight:
            continue
        for side in ("l", "r"):
            name = f"{side}-eye-height{num}-incr"
            if svc["TargetService"].target_full_path(name):
                stack.append({"target": name, "value": float(weight)})
            else:
                print(f"[warn] target {name} not found in this MPFB build")
    if not stack:
        return
    svc["TargetService"].bulk_load_targets(human, stack)
    bpy.context.view_layer.update()
    print(f"[ok] eyelids opened with {len(stack)} MPFB targets: "
          f"{[(t['target'], t['value']) for t in stack]}")


def split_mpfb_eyes(mesh, cut_z):
    """
    Pull MPFB's own eyeball geometry out of the helper shells before anything is cut.

    The MPFB basemesh already contains eyeballs, eyelash strips and brow strips as separate
    shells recorded in vertex groups (``hm08_config.json``: helper-l-eye = verts 14598-14669,
    helper-r-eye = 14670-14741, helper-l/r-eyelashes = 14540-14597, helper-l/r-eyebrows =
    14486-14539 in the 19158-vert basemesh). The importer hides them behind a Mask modifier,
    and the previous version of this script deleted them as "small islands" and then put
    hand-placed spheres in their place. This lifts them out intact instead, so the eye
    position, radius and lid line are MPFB's data, not guesses.
    Returns a dict of object suffix -> bpy object (may be empty if the groups are missing).
    """
    import bpy

    groups = {g.name: g.index for g in mesh.vertex_groups}
    wanted = {}
    for key in ("helper-l-eye", "helper-r-eye", "helper-l-eyelashes-1", "helper-l-eyelashes-2",
                "helper-r-eyelashes-1", "helper-r-eyelashes-2", "helper-l-eyebrows",
                "helper-r-eyebrows"):
        if key in groups:
            wanted[key] = groups[key]
    if not wanted:
        print("[warn] no MPFB eye vertex groups found, eyes will be missing")
        return {}

    # collect vertices per group, then the faces that are made only of those vertices
    me = mesh.data
    idx_by_group = {k: set() for k in wanted}
    for v in me.vertices:
        for g in v.groups:
            for key, gi in wanted.items():
                if g.group == gi and g.weight > 0.5:
                    idx_by_group[key].add(v.index)

    # the lash strips are solid bands in the base mesh and only read as lashes because MPFB
    # shades them with an alpha texture; with vertex colours they become a black bar over
    # the eye, so they are lifted out and dropped, and the lid line is painted from the
    # measured aperture instead
    DROP = {"helper-l-eyelashes-1", "helper-l-eyelashes-2",
            "helper-r-eyelashes-1", "helper-r-eyelashes-2"}
    made, lifted = {}, set()
    for key, vids in idx_by_group.items():
        if not vids:
            continue
        faces = [p for p in me.polygons if all(vi in vids for vi in p.vertices)]
        if not faces:
            print(f"[warn] {key}: {len(vids)} verts but no closed faces")
            continue
        used = sorted({vi for p in faces for vi in p.vertices})
        remap = {old: new for new, old in enumerate(used)}
        verts = [tuple(me.vertices[i].co) for i in used]
        polys = [[remap[vi] for vi in p.vertices] for p in faces]
        sub = bpy.data.meshes.new(key)
        sub.from_pydata(verts, [], polys)
        sub.update()
        for poly in sub.polygons:
            poly.use_smooth = True
        obj = bpy.data.objects.new(key, sub)
        bpy.context.scene.collection.objects.link(obj)
        zs = [v[2] for v in verts]
        if max(zs) < cut_z:
            bpy.data.objects.remove(obj, do_unlink=True)
            print(f"[info] {key}: below the neck cut, dropped")
            continue
        lifted.update(used)              # remove from the body mesh further down
        if key in DROP:
            zs = [v.co.z for v in obj.data.vertices]
            _LASHES[key] = (min(zs), max(zs))   # numbers outlive the object
            bpy.data.objects.remove(obj, do_unlink=True)
            print(f"[info] {key}: lash band dropped (needs its alpha texture to look right)")
            continue
        made[key] = obj
        xs = [v[0] for v in verts]
        print(f"[ok] {key}: {len(verts)} verts, {len(polys)} faces, "
              f"x {min(xs):.3f}..{max(xs):.3f}, z {min(zs):.3f}..{max(zs):.3f}")

    if lifted:
        import bmesh
        bm = bmesh.new()
        bm.from_mesh(me)
        bm.verts.ensure_lookup_table()
        bmesh.ops.delete(bm, geom=[bm.verts[i] for i in sorted(lifted)], context="VERTS")
        bm.to_mesh(me)
        bm.free()
        me.update()
        print(f"[ok] lifted {len(lifted)} verts out of the body mesh")
    return made


def aperture_from_lashes(lashes):
    """
    The eyelid opening, read off MPFB's own lash strips.

    ``helper-*-eyelashes-1`` marks the lower lid line and ``-2`` the upper: on the default
    female basemesh they sit at z 1.5380-1.5453 and 1.5456-1.5540, i.e. a 16 mm aperture.
    No raycast, no constants, and it follows whatever the phenotype changed.
    """
    lo = [r[0] for k, r in lashes.items() if "eyelashes-1" in k]
    hi = [r[1] for k, r in lashes.items() if "eyelashes-2" in k]
    if not lo or not hi:
        print("[warn] no lash strips to read the aperture from")
        return None
    ap_lo, ap_hi = min(lo), max(hi)
    print(f"[geo] lid aperture {ap_lo:.4f}..{ap_hi:.4f} ({(ap_hi-ap_lo)*1000:.1f} mm)")
    return (ap_lo, ap_hi)


def eye_measurements(eyes):
    """Centre and radius of each MPFB eyeball, straight off its vertices."""
    out = {}
    for key, obj in eyes.items():
        if not key.endswith("-eye"):
            continue
        vs = [v.co for v in obj.data.vertices]
        cx = sum(v.x for v in vs) / len(vs)
        cy = sum(v.y for v in vs) / len(vs)
        cz = sum(v.z for v in vs) / len(vs)
        r = max(((v.x - cx) ** 2 + (v.z - cz) ** 2) ** 0.5 for v in vs)
        out[key] = (cx, cy, cz, r)
        print(f"[geo] {key}: centre ({cx:.4f}, {cy:.4f}, {cz:.4f}) radius {r*1000:.1f} mm")
    return out


def keep_head_islands(mesh, cut_z, min_share=0.02):
    """
    Delete every shell that is not the head.

    MPFB's human object also carries nested shells (the macro-slider helpers and the
    shoulder geometry), and bisecting at a plane leaves them all in place with fresh,
    skin-coloured cut edges. Keeping only the shells that sit above the jaw removes
    them by construction instead of by luck.
    """
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(mesh.data)
    bm.verts.ensure_lookup_table()
    seen, comps = set(), []
    for v in bm.verts:
        if v.index in seen:
            continue
        comp, stack = [], [v]
        while stack:
            cur = stack.pop()
            if cur.index in seen:
                continue
            seen.add(cur.index)
            comp.append(cur)
            for e in cur.link_edges:
                o = e.other_vert(cur)
                if o.index not in seen:
                    stack.append(o)
        comps.append(comp)
    comps.sort(key=len, reverse=True)
    biggest = len(comps[0]) if comps else 1

    doomed = []
    for comp in comps[1:]:
        if len(comp) < biggest * min_share:
            doomed.extend(comp)          # helper shells: tiny, never wanted
    bmesh.ops.delete(bm, geom=doomed, context="VERTS")
    bm.to_mesh(mesh.data)
    bm.free()
    mesh.data.update()
    print(f"[ok] dropped {len(doomed)} verts in {len([c for c in comps[1:] if len(c) < biggest*min_share])} helper shells")

    # now cut the remaining shells at the jaw and close the hole
    slice_head(mesh, cut_z)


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
def _smoothstep(edge0, edge1, x):
    if edge1 == edge0:
        return 0.0 if x < edge0 else 1.0
    t = min(1.0, max(0.0, (x - edge0) / (edge1 - edge0)))
    return t * t * (3.0 - 2.0 * t)


def _ellipse(x, y, cx, cy, rx, ry, feather=0.35):
    """soft elliptical mask, 1 at the centre, 0 outside the (feathered) rim"""
    dx = (x - cx) / max(1e-6, rx)
    dy = (y - cy) / max(1e-6, ry)
    d = math.sqrt(dx * dx + dy * dy)
    return 1.0 - _smoothstep(1.0 - feather, 1.0, d)


def paint_skin(mesh, palette, geo):
    """
    Per-vertex albedo, in metres, from the measured geometry.

    Vertex colours instead of a baked texture: no UV unwrap to overlap, no image to keep
    in sync, and they survive the GLB round trip so the web viewer matches the render.
    """
    import bpy

    H, halfw = geo["H"], geo["halfw"]
    skin = hex_lin(palette.get("skin", "#DDB3A0"))[:3]
    blush = hex_lin(palette.get("blush", "#D98C82"))[:3]
    lips = hex_lin(palette.get("lips", "#8E3A34"))[:3]
    brows = hex_lin(palette.get("brows", "#4A342D"))[:3]
    lash = hex_lin(palette.get("lash", "#31211B"))[:3]

    me = mesh.data
    layer = me.color_attributes.new(name="Col", type="FLOAT_COLOR", domain="POINT")

    front_lo = geo["nose_y"] + 0.50 * halfw     # behind this the face is not visible
    front_hi = geo["nose_y"] + 0.15 * halfw

    lip_w = 0.30 * halfw
    lip_h = 0.034 * H
    brow_w = 0.34 * halfw
    brow_h = 0.022 * H

    for i, v in enumerate(me.vertices):
        x, y, z = v.co
        c = list(skin)
        face = 1.0 - _smoothstep(front_lo, front_hi, y)   # 1 on the front of the head

        # blush on both cheekbones
        for sign in (-1.0, 1.0):
            m = _ellipse(x * sign, z, geo["blush_x"], geo["blush_z"], 0.44 * halfw, 0.11 * H) * face
            a = 0.30 * m
            c = [c[k] * (1 - a) + blush[k] * a for k in range(3)]

        # lips
        m = _ellipse(x, z, 0.0, geo["lips_z"], lip_w, lip_h, 0.45) * face
        a = 0.80 * m
        c = [c[k] * (1 - a) + lips[k] * a for k in range(3)]

        for sign in (-1.0, 1.0):
            # brow
            m = _ellipse(x * sign, z, geo["eye_x"], geo["brow_z"], brow_w, brow_h, 0.5) * face
            a = 0.72 * m
            c = [c[k] * (1 - a) + brows[k] * a for k in range(3)]
            # lid line: a dark edge hugging the measured aperture, widest at the outer corner
            if "aperture_lo" in geo:
                ap = (geo["aperture_lo"], geo["aperture_hi"])
                dx = (abs(x) - geo["eye_x"]) / (0.55 * brow_w)
                if abs(dx) < 1.0:
                    taper = 1.0 - abs(dx)
                    if ap[0] - 0.0022 < z < ap[0] + 0.0008 or ap[1] - 0.0008 < z < ap[1] + 0.0026:
                        a = 0.85 * taper
                        c = [c[k] * (1 - a) + lash[k] * a for k in range(3)]

        layer.data[i].color = (c[0], c[1], c[2], 1.0)

    me.update()
    print("[ok] painted", len(me.vertices), "vertices")
    return layer.name


def skin_material(layer_name, palette, name="HeadSkin"):
    """Principled skin reading the vertex colour layer: exports as COLOR_0 in the GLB."""
    import bpy
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    bsdf.inputs["Roughness"].default_value = 0.55
    bsdf.inputs["Specular IOR Level"].default_value = 0.30
    if "Subsurface Weight" in bsdf.inputs:
        bsdf.inputs["Subsurface Weight"].default_value = 0.12
        bsdf.inputs["Subsurface Radius"].default_value = (0.9, 0.35, 0.25)
        if "Subsurface Scale" in bsdf.inputs:
            bsdf.inputs["Subsurface Scale"].default_value = 0.007
    attr = nt.nodes.new("ShaderNodeVertexColor")
    attr.layer_name = layer_name
    nt.links.new(attr.outputs["Color"], bsdf.inputs["Base Color"])
    return mat


def find_eye_socket(mesh, geo):
    """Raycast down the front of the face: the deepest hit above the nose is the socket."""
    from mathutils import Vector

    best = None
    x0 = 0.40 * geo["halfw"]
    for xf in (0.32, 0.36, 0.40, 0.44, 0.48):
        for zf in [geo["nose_z"] + 0.10 * geo["H"] + i * 0.012 * geo["H"] for i in range(-6, 10)]:
            origin = Vector((xf * geo["halfw"], geo["nose_y"] - 0.12, zf))
            hit, loc, normal, _ = mesh.ray_cast(origin, Vector((0.0, 1.0, 0.0)))
            if not hit:
                continue
            depth = loc.y
            if best is None or depth > best[1]:
                best = (loc.copy(), depth)
    if best is None:
        return geo["eye_x"], geo["eye_z"]
    print("[geo] socket at", [round(v, 4) for v in best[0]])
    return abs(best[0].x), best[0].z


def debug_eye_geometry(mesh, geo, eye_data):
    """
    Print how much of each eyeball the skin actually exposes.

    A ray from in front of the face towards +Y either lands on skin (lid) or passes into the
    socket. Scanning a grid over the eye tells us the size of the opening and where the skin
    surface sits relative to the eyeball pole, which is the number needed to seat the ball.
    """
    from mathutils import Vector

    ex, ez = geo["eye_x"], geo["eye_z"]
    r = geo.get("eye_r", 0.015)
    pole_y = next(iter(eye_data.values()))[1] - r if eye_data else None
    print(f"[dbg] eye centre x={ex:.4f} z={ez:.4f} r={r*1000:.1f}mm pole_y={pole_y}")
    hits, misses = [], []
    for i in range(-8, 9):
        row = []
        for j in range(-8, 9):
            x = ex + i * r / 8.0
            z = ez + j * r / 8.0
            hit, loc, _, _ = mesh.ray_cast(Vector((x, geo["nose_y"] - 0.15, z)), Vector((0.0, 1.0, 0.0)))
            row.append("." if not hit else ("#" if loc.y < (pole_y or -9) else "o"))
            if not hit:
                misses.append((x, z))
            else:
                hits.append(loc.y)
        print("[dbg] " + "".join(row))
    print(f"[dbg] open {len(misses)} of 289 samples; "
          f"lid surface y {min(hits):.4f}..{max(hits):.4f} (nearer face = smaller y)")
    print(f"[dbg] eyeball pole y {pole_y:.4f}; skin in front of the pole by "
          f"{(pole_y - min(hits))*1000:.1f} mm")


def dress_eye_object(obj, key, palette):
    """
    Color an MPFB eye/lash/brow shell from its own geometry.

    The eyeball comes in as a hemisphere-ish shell; the iris and pupil are painted by angle
    off the forward (-Y) axis, so no extra spheres and no guessed offsets are involved.
    Lash and brow strips are solid, so they just take their palette colour.
    """
    import bpy

    me = obj.data
    layer = me.color_attributes.new(name="Col", type="FLOAT_COLOR", domain="POINT")

    if key.endswith("-eye"):
        sclera = hex_lin(palette.get("eye_white", "#F4F1EE"))[:3]
        iris_c = hex_lin(palette.get("iris", "#3A2519"))[:3]
        pupil_c = hex_lin(palette.get("pupil", "#120C09"))[:3]
        vs = [v.co for v in me.vertices]
        c = [sum(v[k] for v in vs) / len(vs) for k in range(3)]
        r = max(math.dist((v.x, v.z), (c[0], c[2])) for v in vs)

        # MPFB's own iris structure (data/settings/eye_settings.default.json):
        #   IrisToEyeWhiteRelation 0.39 -> iris radius, PupilSize 0.30 of the iris radius,
        #   IrisSection1End 0.10 / IrisSection2End 0.80 / IrisSection3End 0.85 of the iris
        #   radius, with IrisSection4Color outside that as the limbal ring.
        iris_r = 0.39 * r
        pupil_r = 0.30 * iris_r
        border = hex_lin(palette.get("iris_border", "#241708"))[:3]
        iris_ang = math.degrees(math.asin(min(1.0, iris_r / r)))
        pupil_ang = math.degrees(math.asin(min(1.0, pupil_r / r)))
        print(f"[geo] {key}: r={r*1000:.1f}mm iris {iris_r*1000:.1f}mm ({iris_ang:.1f} deg) "
              f"pupil {pupil_r*1000:.1f}mm ({pupil_ang:.1f} deg)")

        for i, v in enumerate(me.vertices):
            dx, dy, dz = v.co.x - c[0], v.co.y - c[1], v.co.z - c[2]
            radial = math.sqrt(dx * dx + dz * dz)
            ang = math.degrees(math.atan2(radial, max(1e-6, -dy)))
            if ang < pupil_ang:
                col = pupil_c
            elif ang < iris_ang:
                # 0.85 of the iris radius and out is the limbal ring, inside it the iris
                col = border if ang > iris_ang * 0.85 else iris_c
            else:
                col = sclera
            layer.data[i].color = (col[0], col[1], col[2], 1.0)
        rough, spec = 0.12, 0.6
    else:
        base = hex_lin(palette.get("lash", "#31211B") if "lash" in key else palette.get("brows", "#4A342D"))[:3]
        for i in range(len(me.vertices)):
            layer.data[i].color = (base[0], base[1], base[2], 1.0)
        rough, spec = 0.45, 0.2

    mat = bpy.data.materials.new(f"M_{key}")
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Roughness"].default_value = rough
    bsdf.inputs["Specular IOR Level"].default_value = spec
    attr = mat.node_tree.nodes.new("ShaderNodeVertexColor")
    attr.layer_name = layer.name
    mat.node_tree.links.new(attr.outputs["Color"], bsdf.inputs["Base Color"])
    me.materials.clear()
    me.materials.append(mat)
    me.update()
    print(f"[ok] dressed {key} ({len(me.vertices)} verts)")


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

    # MPFB ships eyelid controls as targets; raising the lid is theirs, not a number of mine.
    # Loaded before the mesh is cut so the sliders act on the untouched topology.
    open_lids(svc, human, recipe.get("head", {}).get("eyelids", {}))

    head_cfg = dict(recipe.get("head", {}).get("shape", {}))
    head_cfg.update(recipe.get("head", {}).get("features", {}))

    # 1. neck cut: keep the head plus a short neck
    zs = [v.co.z for v in mesh.data.vertices]
    top = max(zs)
    # cut_below_crown_m is measured off the silhouette: on an MPFB female the shoulders
    # start flaring ~0.272 m under the crown, and anything below that is body, not bust
    if "cut_below_crown_m" in recipe.get("head", {}):
        cut = top - float(recipe["head"]["cut_below_crown_m"])
    else:
        cut = top - (0.245 + float(recipe.get("head", {}).get("neck_length_m", 0.10)))
    head_cfg["_band_min"] = cut
    # MPFB's own eyeballs, lashes and brows are helper shells inside this mesh: lift them
    # out first so neither the island clean-up nor the bisect can destroy them
    eyes = split_mpfb_eyes(mesh, cut)
    eye_data = eye_measurements(eyes)
    report_islands(mesh, "before cut")
    keep_head_islands(mesh, cut)
    print(f"[info] after cut: {len(mesh.data.vertices)} verts")
    report_islands(mesh, "after cut")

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

    # 4. skin — feature positions are measured from the mesh, not from constants
    palette = recipe.get("head", {}).get("palette", {})
    geo = read_geometry(mesh)
    if eye_data:
        # the socket position is MPFB's eyeball centre, not a raycast guess
        cx, cy, cz, r = next(iter(eye_data.values()))
        geo["eye_x"], geo["eye_z"], geo["eye_r"] = abs(cx), cz, r
        print(f"[geo] using MPFB eye centre: x={abs(cx):.4f} z={cz:.4f} r={r*1000:.1f}mm")

    if os.environ.get("HEAD_DEBUG_EYES"):
        debug_eye_geometry(mesh, geo, eye_data)

    ap = aperture_from_lashes(_LASHES)
    if ap:
        geo["aperture_lo"], geo["aperture_hi"] = ap
    layer = paint_skin(mesh, palette, geo)
    mesh.data.materials.clear()
    mesh.data.materials.append(skin_material(layer, palette))

    # paint the lifted shells with MPFB's eye colours: sclera, iris ring, pupil, lashes
    for key, obj in eyes.items():
        dress_eye_object(obj, key, palette)

    glb = os.path.join(out, "head.glb")
    bpy.ops.object.select_all(action="SELECT")
    # only filter the optional keywords: filepath is inherited, and dropping it silently
    # makes the exporter look for an empty filename
    props = {p.identifier for p in bpy.types.EXPORT_SCENE_OT_gltf.bl_rna.properties}
    kwargs = dict(export_apply=True, export_yup=True,
                  export_vertex_color="ACTIVE", export_all_vertex_colors=True)
    bpy.ops.export_scene.gltf(filepath=glb, export_format="GLB", use_selection=True,
                              **{k: v for k, v in kwargs.items() if k in props})

    meta = {
        "stage": "head",
        "vertices": len(mesh.data.vertices),
        "faces": len(mesh.data.polygons),
        "height_m": round(float(mesh.dimensions.z), 3),
        "glb": glb,
        "glb_bytes": os.path.getsize(glb),
        "palette": palette,
        "geometry": {k: (round(v, 4) if isinstance(v, (int, float)) else v)
                     for k, v in geo.items()},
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
    # AgX holds highlight rolloff, so a light skin does not clip to white
    opts = [t.name for t in sc.view_settings.bl_rna.properties["view_transform"].enum_items]
    for want in ("AgX", "Filmic", "Standard"):
        if want in opts:
            sc.view_settings.view_transform = want
            break
    sc.view_settings.look = "None"
    sc.view_settings.exposure = 0.0

    w = bpy.data.worlds.new("W")
    w.use_nodes = True
    bg = w.node_tree.nodes["Background"]
    bg.inputs[0].default_value = (0.035, 0.038, 0.045, 1.0)
    bg.inputs[1].default_value = 0.35
    sc.world = w

    # soft three-point light: a face is judged by its shading gradient, not by flat fill
    for name, loc, energy, size in (
        ("key", (0.55, -0.75, 0.55), 26, 0.45),
        ("fill", (-0.7, -0.55, 0.15), 12, 0.8),
        ("eye_fill", (0.0, -0.9, 0.06), 6, 0.35),
        ("rim", (0.0, 0.8, 0.5), 12, 0.6),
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
    co = [o.matrix_world @ v.co for o in meshes for v in o.data.vertices]
    zs = [c.z for c in co]
    ys = [c.y for c in co]
    cz = (min(zs) + max(zs)) / 2
    height = max(zs) - min(zs)
    depth = max(ys) - min(ys)

    sc = scene_setup(recipe)
    # frame on the whole imported box (head + the short neck the cut leaves behind).
    # 85 mm on a 36 mm sensor over a 760x950 frame gives a ~29.6 deg vertical FOV.
    dist = max(height, depth) / 2 / math.tan(math.radians(29.6 / 2)) * 1.18
    print(f"[geo] frame: height {height:.3f} depth {depth:.3f} -> camera {dist:.3f} m at z {cz:.3f}")
    for name, ang in (("front", 0.0), ("side", 90.0), ("34", 38.0)):
        for c in [o for o in bpy.data.objects if o.type == "CAMERA"]:
            bpy.data.objects.remove(c, do_unlink=True)
        a = math.radians(ang)
        add_camera(sc, (math.sin(a) * dist, -math.cos(a) * dist, cz + 0.015), (0.0, 0.0, cz))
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
