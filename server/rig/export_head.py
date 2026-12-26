# The Performer's head for Thread's browser rig: the same MPFB MakeHuman head render_performance.py renders, with the
# faceunits01 ARKit shape keys, cut at the chest, helper geometry removed, exported as GLB (morph targets named by ARKit).
# Usage: Blender -b --python export_head.py -- out.glb [cut]   (prints MUX lines)
import bpy, bmesh, sys, os
from importlib import import_module
def say(*a): print("MUX", *a, flush=True)
args = sys.argv[sys.argv.index("--") + 1:]; out = args[0]; cut = float(args[1]) if len(args) > 1 else 0.24
import addon_utils; addon_utils.enable("bl_ext.blender_org.mpfb", default_set=True)
M = "bl_ext.blender_org.mpfb"
HS = import_module(M + ".services.humanservice").HumanService
FS = import_module(M + ".services.faceservice").FaceService
LS = import_module(M + ".services.locationservice").LocationService
import glob
for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
h = HS.create_human()
ud = LS.get_user_data()
for sub, kind, want in (("eyes","Eyes","high-poly"),("eyebrows","Eyebrows","eyebrow001"),("eyelashes","Eyelashes","eyelashes01"),("teeth","Teeth","teeth_base"),("tongue","Tongue","tongue01")):
    hits = sorted(glob.glob(os.path.join(ud, sub, "**", "*.mhclo"), recursive=True))
    pick = next((x for x in hits if want in x), hits[0] if hits else None)
    if pick: HS.add_mhclo_asset(pick, h, asset_type=kind, subdiv_levels=0)
FS.load_targets(h, load_microsoft_visemes=False, load_meta_visemes=False, load_arkit_faceunits=True)
FS.interpolate_targets(h)
ws = [h.matrix_world @ v.co for v in h.data.vertices]; top = max(w.z for w in ws); height = top - min(w.z for w in ws)
zcut = top - cut * height
arkit = set(open(os.path.join(os.path.dirname(__file__), "arkit52.txt")).read().split())
for o in [o for o in bpy.data.objects if o.type == "MESH"]:
    # helper geometry: what the MASK modifier hides
    keep_group = None
    for m in list(o.modifiers):
        if m.type == "MASK": keep_group = (m.vertex_group, m.invert_vertex_group)
        o.modifiers.remove(m)
    # drop the macro shape keys (bake their current mix into the basis first) and keep ARKit ones
    if o.data.shape_keys:
        kbs = o.data.shape_keys.key_blocks
        basis = kbs[0]
        for kb in list(kbs)[1:]:
            if kb.name not in arkit:
                if kb.value:
                    for i, p in enumerate(kb.data):
                        d = (p.co - basis.data[i].co) * kb.value
                        for k2 in kbs:
                            if k2 is not kb: k2.data[i].co += d
                o.shape_key_remove(kb)
        # bmesh reads mesh.vertices, not the basis key: copy the baked basis there, or to_mesh undoes the bake
        for i, v in enumerate(o.data.vertices): v.co = basis.data[i].co
    bm = bmesh.new(); bm.from_mesh(o.data)
    dl = bm.verts.layers.deform.active
    gi = o.vertex_groups[keep_group[0]].index if keep_group and keep_group[0] in o.vertex_groups else None
    mw = o.matrix_world
    kill = []
    for v in bm.verts:
        if (mw @ v.co).z < zcut: kill.append(v); continue
        if gi is not None and dl is not None:
            inside = gi in v[dl]
            if inside == keep_group[1]: kill.append(v)
    bmesh.ops.delete(bm, geom=kill, context="VERTS"); bm.to_mesh(o.data); bm.free()
    for vg in list(o.vertex_groups): o.vertex_groups.remove(vg)
    say("mesh", o.name, "verts", len(o.data.vertices), "keys", len(o.data.shape_keys.key_blocks) - 1 if o.data.shape_keys else 0)
    if not o.data.vertices: bpy.data.objects.remove(o, do_unlink=True)
for o in [o for o in bpy.data.objects if o.type != "MESH"]: bpy.data.objects.remove(o, do_unlink=True)
bpy.ops.export_scene.gltf(filepath=out, export_format="GLB", export_morph=True, export_morph_normal=False,
                          export_apply=False, export_materials="NONE", export_animations=False, export_yup=True)
say("glb", out, os.path.getsize(out), "bytes")
