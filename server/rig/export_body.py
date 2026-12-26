# The Performer's whole human for Thread's browser rig: MPFB's MakeHuman base mesh with the game_engine rig (a light
# humanoid skeleton three.js can skin), eyes/brows/lashes/teeth/tongue, and the faceunits01 ARKit shape keys on the
# head. Helper geometry removed, macro keys baked, GLB with skin + morph targets. Joint limits live in Thread (they are
# anatomy, not mesh); the bone names printed here are what Thread's limits table keys on.
# Usage: Blender -b --python export_body.py -- out.glb [rig]   (prints MUX lines)
import bpy, bmesh, sys, os, glob
from importlib import import_module
def say(*a): print("MUX", *a, flush=True)
args = sys.argv[sys.argv.index("--") + 1:]; out = args[0]; rig_name = args[1] if len(args) > 1 else "game_engine"
import addon_utils; addon_utils.enable("bl_ext.blender_org.mpfb", default_set=True)
M = "bl_ext.blender_org.mpfb"
HS = import_module(M + ".services.humanservice").HumanService
FS = import_module(M + ".services.faceservice").FaceService
LS = import_module(M + ".services.locationservice").LocationService
for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
h = HS.create_human()
rig = HS.add_builtin_rig(h, rig_name)
say("rig", rig_name, rig.name if rig else None, "bones", len(rig.data.bones) if rig else 0)
ud = LS.get_user_data()
for sub, kind, want in (("eyes","Eyes","high-poly"),("eyebrows","Eyebrows","eyebrow001"),("eyelashes","Eyelashes","eyelashes01"),("teeth","Teeth","teeth_base"),("tongue","Tongue","tongue01")):
    hits = sorted(glob.glob(os.path.join(ud, sub, "**", "*.mhclo"), recursive=True))
    pick = next((x for x in hits if want in x), hits[0] if hits else None)
    if pick: HS.add_mhclo_asset(pick, h, asset_type=kind, subdiv_levels=0)
FS.load_targets(h, load_microsoft_visemes=False, load_meta_visemes=False, load_arkit_faceunits=True)
FS.interpolate_targets(h)
arkit = set(open(os.path.join(os.path.dirname(__file__), "arkit52.txt")).read().split())
for o in [o for o in bpy.data.objects if o.type == "MESH"]:
    keep = None
    for m in list(o.modifiers):
        if m.type == "MASK": keep = (m.vertex_group, m.invert_vertex_group); o.modifiers.remove(m)
        elif m.type not in ("ARMATURE",): o.modifiers.remove(m)
    if o.data.shape_keys:
        kbs = o.data.shape_keys.key_blocks; basis = kbs[0]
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
    if keep and keep[0] in o.vertex_groups:
        gi = o.vertex_groups[keep[0]].index
        bm = bmesh.new(); bm.from_mesh(o.data); dl = bm.verts.layers.deform.active
        kill = [v for v in bm.verts if dl is not None and ((gi in v[dl]) == keep[1])]
        bmesh.ops.delete(bm, geom=kill, context="VERTS"); bm.to_mesh(o.data); bm.free()
        o.vertex_groups.remove(o.vertex_groups[keep[0]])
    say("mesh", o.name, "verts", len(o.data.vertices), "keys", len(o.data.shape_keys.key_blocks) - 1 if o.data.shape_keys else 0)
if rig:
    say("bones", " ".join(b.name for b in rig.data.bones))
    for b in rig.data.bones:
        hd = rig.matrix_world @ b.head_local; tl = rig.matrix_world @ b.tail_local
        say("bone", b.name, "parent", b.parent.name if b.parent else "-", "head %.3f %.3f %.3f" % tuple(hd), "tail %.3f %.3f %.3f" % tuple(tl))
bpy.ops.export_scene.gltf(filepath=out, export_format="GLB", export_morph=True, export_morph_normal=False, export_skins=True,
                          export_apply=False, export_materials="NONE", export_animations=False, export_yup=True)
say("glb", out, os.path.getsize(out), "bytes")
