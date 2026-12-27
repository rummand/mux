# The Performer's whole human for Thread's browser rig: MPFB's MakeHuman base mesh with the game_engine rig (a light
# humanoid skeleton three.js can skin), eyes/brows/lashes/teeth/tongue, and the faceunits01 ARKit shape keys on the
# head. Helper geometry removed, macro keys baked, GLB with skin + morph targets. Joint limits live in Thread (they are
# anatomy, not mesh); the bone names printed here are what Thread's limits table keys on.
#
# Shaped bodies (Thread's body sculpt and fit, docs/body-fit.md): a job {macros, targets, dials} shapes the body by
# MakeHuman's macro dials and region targets, and adds live morphs on EVERY mesh (body and each proxy, so nothing stays
# behind when Thread rebinds the skeleton):
#   dial:<thread name>       the shape with that dial at its top (1), as a delta from the exported body
#   dial:<thread name>:min   the shape at its bottom (0); for age the bottom is 18 years (0.34375), never younger
#   dial:african|asian|european(:min)   the mix all one way (top) or without that one (min)
#   target:<name>(:min)      MakeHuman's measurement target at +1 (min: -1): the 8 girth handles and the 5 lengths
# The lengths (and the height, age and proportions dials) move the joints: the scene's extras carry, per morph, where
# each bone's head goes at weight 1 ("mux.joint_deltas", glTF space), and MPFB's own rig fitting checks five of them.
# Variant shapes come from body_model.py (numpy, checked against MPFB to 0.1 mm by check_body_model.py); proxies follow
# by their own mhclo binding, the same formula MPFB's ClothesService uses to refit them.
# Usage: Blender -b --python export_body.py -- out.glb [rig | job.json]   (prints MUX lines)
import bpy, bmesh, sys, os, glob, json
import numpy as np
from importlib import import_module
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
def say(*a): print("MUX", *a, flush=True)
args = sys.argv[sys.argv.index("--") + 1:]; out = args[0]
job = {}
if len(args) > 1 and args[1].endswith(".json"): job = json.load(open(args[1]))
elif len(args) > 1: job = {"rig": args[1]}
rig_name = job.get("rig", "game_engine")
import addon_utils; addon_utils.enable("bl_ext.blender_org.mpfb", default_set=True)
M = "bl_ext.blender_org.mpfb"
HS = import_module(M + ".services.humanservice").HumanService
FS = import_module(M + ".services.faceservice").FaceService
LS = import_module(M + ".services.locationservice").LocationService
Mhclo = import_module(M + ".entities.clothes.mhclo").Mhclo
RS = import_module(M + ".services.rigservice").RigService
os.environ["MPFB_DATA"] = LS.get_mpfb_data()
import body_model as bm  # noqa: E402

md = bm.clean_macros(job.get("macros") or {})          # refuses an age under 18
targets = bm.clean_targets(job.get("targets") or {})
want_dials = bool(job.get("dials", "macros" in job or "targets" in job))
say("macros", json.dumps(md), "targets", json.dumps(targets))
for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
h = HS.create_human(macro_detail_dict=json.loads(json.dumps(md)))
rig = HS.add_builtin_rig(h, rig_name)
say("rig", rig_name, rig.name if rig else None, "bones", len(rig.data.bones) if rig else 0)
ud = LS.get_user_data()
proxies = {}
for sub, kind, want in (("eyes","Eyes","high-poly"),("eyebrows","Eyebrows","eyebrow001"),("eyelashes","Eyelashes","eyelashes01"),("teeth","Teeth","teeth_base"),("tongue","Tongue","tongue01")):
    hits = sorted(glob.glob(os.path.join(ud, sub, "**", "*.mhclo"), recursive=True))
    pick = next((x for x in hits if want in x), hits[0] if hits else None)
    if pick:
        before = set(bpy.data.objects)
        HS.add_mhclo_asset(pick, h, asset_type=kind, subdiv_levels=0)
        for o in set(bpy.data.objects) - before:
            if o.type == "MESH": proxies[o.name] = pick
FS.load_targets(h, load_microsoft_visemes=False, load_meta_visemes=False, load_arkit_faceunits=True)
FS.interpolate_targets(h)
arkit = set(open(os.path.join(os.path.dirname(__file__), "arkit52.txt")).read().split())

def coords(kb):
    a = np.zeros(len(kb.data) * 3, np.float32); kb.data.foreach_get("co", a); return a.reshape(-1, 3)

def put(kb, a):
    kb.data.foreach_set("co", np.ascontiguousarray(a, np.float32).ravel())

meshes = [o for o in bpy.data.objects if o.type == "MESH"]
masks = {}
for o in meshes:                       # 1. bake every non-ARKit key into the basis (helpers are cut later)
    for m in list(o.modifiers):
        if m.type == "MASK": masks[o.name] = (m.vertex_group, m.invert_vertex_group); o.modifiers.remove(m)
        elif m.type not in ("ARMATURE",): o.modifiers.remove(m)
    if o.data.shape_keys:
        kbs = o.data.shape_keys.key_blocks; basis = kbs[0]
        for kb in list(kbs)[1:]:
            if kb.name not in arkit:
                if kb.value:
                    d = (coords(kb) - coords(basis)) * kb.value
                    for k2 in kbs:
                        if k2 is not kb: put(k2, coords(k2) + d)
                o.shape_key_remove(kb)
        # bmesh reads mesh.vertices, not the basis key: copy the baked basis there, or to_mesh undoes the bake
        o.data.vertices.foreach_set("co", coords(basis).ravel())

def ensure_basis(o):
    if not o.data.shape_keys: o.shape_key_add(name="Basis", from_mix=False)
    return o.data.shape_keys.key_blocks

def move_all(o, disp):
    """Move the basis and every key by the same displacement (keeps ARKit deltas as they were)."""
    for kb in ensure_basis(o): put(kb, coords(kb) + disp)
    o.data.vertices.foreach_set("co", coords(o.data.shape_keys.key_blocks[0]).ravel())

morphs = []
joint_deltas = {}
if want_dials:
    body = bm.Body(os.environ["MPFB_DATA"], rig_name)
    hb = ensure_basis(h); H0 = coords(hb[0])
    to_local = lambda V: np.stack([V[:, 0], -V[:, 2], V[:, 1]], 1).astype(np.float32) * 0.1
    plain = to_local(body.shape(md)); off = (H0 - plain).mean(0)
    say("numpy vs MPFB basis: max %.3f mm" % (1000 * float(np.abs(H0 - plain - off).max())))
    shape = lambda m, t: to_local(body.shape(m, t, refuse_young=False)) + off
    Hb = shape(md, targets)
    binds = {}
    for name, path in proxies.items():
        mh = Mhclo(); mh.load(path)
        n = len(mh.verts)
        idx = np.array([mh.verts[i]["verts"] for i in range(n)]); w = np.array([mh.verts[i]["weights"] for i in range(n)], np.float32)
        ofs = np.array([mh.verts[i]["offsets"] for i in range(n)], np.float32)
        binds[name] = (idx, w, ofs, mh.x_scale, mh.y_scale, mh.z_scale)
    def fit(name, Hc):
        idx, w, ofs, xs, ys, zs = binds[name]
        sx = abs(Hc[xs[0], 0] - Hc[xs[1], 0]) / xs[2] if xs else 0.1
        sy = abs(Hc[ys[0], 2] - Hc[ys[1], 2]) / ys[2] if ys else 0.1
        sz = abs(Hc[zs[0], 1] - Hc[zs[1], 1]) / zs[2] if zs else 0.1
        return (w[:, :, None] * Hc[idx]).sum(1) + ofs * np.array([sx, sz, sy], np.float32)
    for name in proxies:
        o = bpy.data.objects[name]
        P0 = coords(ensure_basis(o)[0])
        dev = fit(name, H0) - P0
        say("proxy", name, "verts", len(P0), "binding check: max %.3f mm" % (1000 * float(np.abs(dev - dev.mean(0)).max())))
    if targets:                         # 2. the region targets into the exported body (and its proxies), bones refitted
        for name in proxies: move_all(bpy.data.objects[name], fit(name, Hb) - fit(name, H0))
        move_all(h, Hb - H0)
        if rig: RS.refit_existing_armature(rig, h)
    variants = []
    for tn, mk in bm.THREAD_DIALS.items():
        variants.append((f"dial:{tn}", {**md, mk: 1.0}, targets))
        variants.append((f"dial:{tn}:min", {**md, mk: bm.AGE_FLOOR if mk == "age" else 0.0}, targets))
    for tn, rk in bm.THREAD_RACES.items():
        variants.append((f"dial:{tn}", {**md, "race": {r: (1.0 if r == rk else 0.0) for r in bm.RACES}}, targets))
        rest = {r: (0.0 if r == rk else md["race"][r]) for r in bm.RACES}
        if sum(rest.values()) <= 1e-6: rest = {r: (0.0 if r == rk else 0.5) for r in bm.RACES}
        variants.append((f"dial:{tn}:min", {**md, "race": rest}, targets))
    for hn in bm.TARGETS:              # the 8 handles and the 5 lengths the fit uses
        variants.append((f"target:{hn}", md, {**targets, hn: 1.0}))
        variants.append((f"target:{hn}:min", md, {**targets, hn: -1.0}))
    Pb = {name: fit(name, Hb) for name in proxies}
    Jb = body.joints(body.shape(md, targets, refuse_young=False))
    for key, mv, tv in variants:       # 3. one shape key per variant on the body and on every proxy
        Vmh = body.shape(mv, tv, refuse_young=False)
        Hv = to_local(Vmh) + off
        Jv = body.joints(Vmh)          # where the joints go at the morph's end: MakeHuman dm -> glTF metres is x0.1
        d = {bn: [round(0.1 * float(c), 5) for c in (Jv[bn][0] - Jb[bn][0])] for bn in body.bones}
        joint_deltas[key] = {bn: v for bn, v in d.items() if max(abs(c) for c in v) >= 5e-5}
        kb = h.shape_key_add(name=key, from_mix=False); put(kb, coords(hb[0]) + (Hv - Hb)); kb.value = 0
        for name in proxies:
            o = bpy.data.objects[name]; ks = ensure_basis(o)
            kb = o.shape_key_add(name=key, from_mix=False); put(kb, coords(ks[0]) + (fit(name, Hv) - Pb[name])); kb.value = 0
        morphs.append(key)
    # check: MPFB's own rig fitting with a morph at 1 against the joint offsets above (lengths and height)
    if rig:
        loc = tuple(h.location)            # MPFB's fitting may lift the human to the ground: put it back after
        base_heads = {b.name: np.array(b.head_local) for b in rig.data.bones}
        for key in [f"target:{n}" for n in bm.LENGTH_TARGETS] + ["dial:height"]:
            kb = h.data.shape_keys.key_blocks[key]; kb.value = 1.0
            try:
                RS.refit_existing_armature(rig, h)
                err = []
                for b in rig.data.bones:
                    bd = np.array(b.head_local) - base_heads[b.name]
                    g = np.array([bd[0], bd[2], -bd[1]])           # Blender z-up -> glTF y-up
                    err.append(g - np.array(joint_deltas[key].get(b.name, [0.0, 0.0, 0.0])))
                err = np.array(err); shift = err.mean(0)
                say("joint check", key, "max %.2f mm, after the common shift %.2f mm (shift %s mm)" % (
                    1000 * float(np.linalg.norm(err, axis=1).max()), 1000 * float(np.linalg.norm(err - shift, axis=1).max()),
                    np.round(1000 * shift, 2).tolist()))
            except Exception as e:  # noqa: BLE001
                say("joint check", key, "could not refit:", repr(e)[:200])
            kb.value = 0.0
        RS.refit_existing_armature(rig, h)
        h.location = loc
    meas = body.measure(body.shape(md, targets))
    say("measurements", json.dumps(meas))
    say("morphs", len(morphs), " ".join(morphs))
keep = arkit | set(morphs)
for o in meshes:                       # 4. cut the helper geometry (bmesh keeps the shape keys)
    keep_mask = masks.get(o.name)
    if keep_mask and keep_mask[0] in o.vertex_groups:
        gi = o.vertex_groups[keep_mask[0]].index
        bm_ = bmesh.new(); bm_.from_mesh(o.data); dl = bm_.verts.layers.deform.active
        kill = [v for v in bm_.verts if dl is not None and ((gi in v[dl]) == keep_mask[1])]
        bmesh.ops.delete(bm_, geom=kill, context="VERTS"); bm_.to_mesh(o.data); bm_.free()
        o.vertex_groups.remove(o.vertex_groups[keep_mask[0]])
    names = [k.name for k in o.data.shape_keys.key_blocks[1:]] if o.data.shape_keys else []
    say("mesh", o.name, "verts", len(o.data.vertices), "keys", len(names),
        "arkit", sum(n in arkit for n in names), "dial/target", sum(n in morphs for n in names))
if rig:
    say("bones", " ".join(b.name for b in rig.data.bones))
    for b in rig.data.bones:
        hd = rig.matrix_world @ b.head_local; tl = rig.matrix_world @ b.tail_local
        say("bone", b.name, "parent", b.parent.name if b.parent else "-", "head %.3f %.3f %.3f" % tuple(hd), "tail %.3f %.3f %.3f" % tuple(tl))
bpy.ops.export_scene.gltf(filepath=out, export_format="GLB", export_morph=True, export_morph_normal=False, export_skins=True,
                          export_apply=False, export_materials="NONE", export_animations=False, export_yup=True)
if joint_deltas:                       # 5. the joint offsets go in the scene's extras (glTF JSON chunk, rewritten)
    import struct
    raw = open(out, "rb").read()
    jl, jt = struct.unpack("<II", raw[12:20]); assert jt == 0x4E4F534A
    gj = json.loads(raw[20:20 + jl]); rest = raw[20 + jl:]
    sc = gj["scenes"][gj.get("scene", 0)]
    sc.setdefault("extras", {})["mux.joint_deltas"] = joint_deltas
    sc["extras"]["mux.joint_deltas_info"] = {"space": "glTF (y up, metres)", "of": "bone heads, rest pose",
        "per": "morph weight 1 (linear between)", "omitted": "bones that move under 0.05 mm", "bones": len(body.bones)}
    nj = json.dumps(gj, separators=(",", ":")).encode()
    nj += b" " * ((4 - len(nj) % 4) % 4)
    open(out, "wb").write(b"glTF" + struct.pack("<II", 2, 12 + 8 + len(nj) + len(rest)) + struct.pack("<II", len(nj), 0x4E4F534A) + nj + rest)
    say("joint deltas", len(joint_deltas), "morphs,", len(json.dumps(joint_deltas)), "bytes of JSON")
say("glb", out, os.path.getsize(out), "bytes")
say("done")
