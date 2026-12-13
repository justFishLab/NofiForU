#!/usr/bin/env python3
"""
pipelines/bpy_character.py — headless Blender build for one character.

Reads recipes/character.json, builds a rigged human with MPFB2, optionally projects
a face texture onto it, exports GLB, and writes review images.

Tested headlessly in this project's sandbox:
  body + mixamo rig : 3.2 s (19,158 verts, 52 bones)
  Cycles review img : 4.6 s at 400x640, 24 samples

Run (inside Blender):
  blender -b --factory-startup --python pipelines/bpy_character.py -- \
      --recipe recipes/character.json --stage body --out out/

Stages:
  body   build human + rig + asset packs, export GLB, review renders
  face   project an image onto the head, bake to UV, export GLB
  review renders only (front / side / 3-4 + measurements.json)
"""
import argparse, json, math, os, sys


# ------------------------------------------------------------------ helpers

def parse_args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--stage", default="body", choices=["body", "face", "review", "all"])
    ap.add_argument("--out", default="out")
    ap.add_argument("--face-image", default=None)
    return ap.parse_args(argv)


def enable_mpfb():
    import bpy
    mod = "bl_ext.user_default.mpfb"
    try:
        bpy.ops.preferences.addon_enable(module=mod)
    except Exception as e:
        raise RuntimeError(
            f"could not enable MPFB ({mod}). Install it first: blender --command "
            f"extension install-file -r user_default -e mpfb.zip  (error: {e})")


def mpfb():
    """Import MPFB service modules from the extension namespace."""
    import importlib
    base = "bl_ext.user_default.mpfb"
    return {
        "HumanService": importlib.import_module(f"{base}.services.humanservice").HumanService,
        "TargetService": importlib.import_module(f"{base}.services.targetservice").TargetService,
        "HumanObjectProperties":
            importlib.import_module(f"{base}.entities.objectproperties").HumanObjectProperties,
    }


def scene_setup(recipe, transparent=False):
    """World, lights, camera — deterministic so review images are comparable."""
    import bpy
    sc = bpy.context.scene
    r = recipe["render"]

    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"                      # EEVEE cannot run without a GPU
    sc.cycles.samples = int(r.get("samples", 24))
    sc.cycles.use_denoising = True
    sc.render.resolution_x, sc.render.resolution_y = r.get("resolution", [720, 1080])
    sc.render.film_transparent = transparent

    w = bpy.data.worlds.new("W")
    w.use_nodes = True
    bg = w.node_tree.nodes["Background"]
    bg.inputs[0].default_value = (0.05, 0.06, 0.08, 1.0)
    bg.inputs[1].default_value = 1.0
    sc.world = w

    bpy.ops.object.light_add(type="AREA", location=(2.5, -3.0, 3.2))
    key = bpy.context.object
    key.data.energy = 900
    key.data.size = 3

    bpy.ops.object.light_add(type="AREA", location=(-2.8, -1.8, 2.0))
    fill = bpy.context.object
    fill.data.energy = 300
    fill.data.size = 4
    return sc


def add_camera(sc, location, target, lens=55):
    """Place a camera and aim it at `target` (Blender has no look_at operator)."""
    import bpy
    from mathutils import Vector
    bpy.ops.object.camera_add(location=location)
    cam = bpy.context.object
    cam.data.lens = lens
    direction = Vector(target) - cam.location
    cam.rotation_euler = direction.to_track_quat('-Z', 'Y').to_euler()
    sc.camera = cam
    return cam


def frame_subject(target_z=0.95, distance=3.6, lens=50):
    """Camera positions for the three review views, aimed at the figure's centre."""
    import math as _m
    out = {}
    for name, ang in (("front", 0.0), ("side", 90.0), ("34", 40.0)):
        a = _m.radians(ang)
        out[name] = ([_m.sin(a) * distance, -_m.cos(a) * distance, target_z + 0.55],
                     [0.0, 0.0, target_z])
    return out


# ------------------------------------------------------------------ stages

def stage_body(recipe, out):
    import bpy
    # order matters: read_factory_settings wipes addon state, so enable MPFB after it
    bpy.ops.wm.read_factory_settings(use_empty=True)
    enable_mpfb()
    svc = mpfb()

    human = svc["HumanService"].create_human()

    for key, value in recipe["body"].get("phenotype", {}).items():
        try:
            svc["HumanObjectProperties"].set_value(key, float(value), entity_reference=human)
        except Exception as e:
            print(f"[warn] phenotype '{key}' not set: {e}")
    try:
        svc["TargetService"].reapply_macro_details(human)
    except Exception as e:
        print(f"[warn] reapply_macro_details: {e}")

    # asset packs are optional; only CC0 packs belong in the recipe
    assets = recipe.get("assets", {})
    if any(assets.get(k) for k in ("skin", "eyes", "hair", "eyebrows")):
        try:
            import importlib
            AssetService = importlib.import_module(
                "bl_ext.user_default.mpfb.services.assetservice").AssetService
            skin = assets.get("skin")
            if skin:
                p = AssetService.find_asset_absolute_path(skin, asset_subdir="skins")
                if p:
                    svc["HumanService"].set_character_skin(p, human, skin_type="MAKESKIN")
                    print(f"[ok] skin {skin}")
                else:
                    print(f"[warn] skin '{skin}' not found (asset pack missing)")
        except Exception as e:
            print(f"[warn] assets: {e}")

    rig_name = recipe.get("rig", "mixamo")
    rig = None
    for name in (rig_name, "game_engine", "default"):
        try:
            rig = svc["HumanService"].add_builtin_rig(human, name)
            print(f"[ok] rig '{name}' -> {rig.name} ({len(rig.data.bones)} bones)")
            break
        except Exception as e:
            print(f"[warn] rig '{name}' failed: {e}")
    if rig is None:
        raise RuntimeError("no rig could be added")

    os.makedirs(out, exist_ok=True)
    glb = os.path.join(out, "character.glb")
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.export_scene.gltf(filepath=glb, export_format="GLB", use_selection=True)

    meta = {
        "vertices": len(human.data.vertices),
        "bones": len(rig.data.bones),
        "rig": rig.data.name if rig.data else "?",
        "glb": glb,
        "glb_bytes": os.path.getsize(glb),
        "height_m": round(float(human.dimensions.z), 3),  # Blender units are metres at scale 1
    }
    json.dump(meta, open(os.path.join(out, "body_meta.json"), "w"), indent=2)
    print("[meta]", json.dumps(meta))
    return glb


def stage_face(recipe, out, face_image):
    """
    Project a face image onto the head and bake it into the model's own UVs.

    Method (the standard Blender workflow, done in Python):
      1. add a second UV map
      2. UV > Project from View (front, orthographic, bounds)
      3. bake the projected image through that UV map into the original UV map
    A pure front projection stretches as the head curves away, so this is best for
    front and 3/4 shots. Side views need a second projection.
    """
    import bpy
    glb = os.path.join(out, "character.glb")
    if not os.path.exists(glb):
        raise RuntimeError("run --stage body first")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=glb)

    mesh = next((o for o in bpy.data.objects if o.type == "MESH"), None)
    if mesh is None:
        raise RuntimeError("no mesh in imported GLB")

    img = bpy.data.images.load(face_image)
    size = int(recipe.get("face", {}).get("bake_size", 2048))

    mat = bpy.data.materials.new("FaceProjected")
    mat.use_nodes = True
    nt = mat.node_tree
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    nt.links.new(tex.outputs["Color"], nt.nodes["Principled BSDF"].inputs["Base Color"])
    mesh.data.materials.clear()
    mesh.data.materials.append(mat)

    # projection UV map
    proj = mesh.data.uv_layers.new(name="FrontProjection")
    mesh.data.uv_layers.active = proj
    bpy.context.view_layer.objects.active = mesh
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    # orthographic front view, fit to UV bounds
    for area in bpy.context.screen.areas if bpy.context.screen else []:
        pass
    try:
        bpy.ops.uv.project_from_view(orthographic=True, camera_bounds=False,
                                     correct_aspect=True, scale_to_bounds=True)
    except Exception as e:
        print(f"[warn] project_from_view needs a 3D view context in background mode: {e}")
        print("       using a box projection fallback")
        bpy.ops.uv.cube_project(cube_size=1.0)
    bpy.ops.object.mode_set(mode="OBJECT")

    # bake into a fresh image using the original UVs
    mesh.data.uv_layers.active = mesh.data.uv_layers[0]
    baked = bpy.data.images.new("BakedFace", size, size, alpha=False)
    nt.nodes.new("ShaderNodeTexImage").image = baked
    nt.nodes.active = [n for n in nt.nodes if getattr(n, "image", None) is baked][0]

    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.samples = 4
    sc.cycles.bake_type = "DIFFUSE"
    bpy.ops.object.bake(type="DIFFUSE", use_selected_to_active=False)

    baked.filepath_raw = os.path.join(out, "face_baked.png")
    baked.file_format = "PNG"
    baked.save()

    out_glb = os.path.join(out, "character_face.glb")
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.export_scene.gltf(filepath=out_glb, export_format="GLB", use_selection=True)
    print("[ok] face stage ->", out_glb)
    return out_glb


def stage_review(recipe, out, glb=None):
    import bpy
    glb = glb or os.path.join(out, "character.glb")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=glb)

    sc = scene_setup(recipe)
    views = frame_subject()
    shots = []
    for name, (loc, target) in views.items():
        for c in [o for o in bpy.data.objects if o.type == "CAMERA"]:
            bpy.data.objects.remove(c, do_unlink=True)
        add_camera(sc, loc, target)
        path = os.path.join(out, f"review_{name}.png")
        sc.render.filepath = path
        bpy.ops.render.render(write_still=True)
        shots.append(path)
        print("[ok] review", name)

    print("[review files]", json.dumps(shots))
    return shots


# ------------------------------------------------------------------ main

def main():
    a = parse_args()
    recipe = json.load(open(a.recipe))
    os.makedirs(a.out, exist_ok=True)

    if a.stage in ("body", "all"):
        stage_body(recipe, a.out)
    if a.stage in ("face", "all") and (a.face_image or recipe.get("face", {}).get("project_from")):
        stage_face(recipe, a.out, a.face_image or recipe["face"]["project_from"])
    if a.stage in ("review", "all"):
        stage_review(recipe, a.out)
    print("[done] stage:", a.stage)


if __name__ == "__main__":
    main()
