# Check body_model.py (plain numpy) against MPFB in Blender: the same macro dials must give the same target stack, the
# same vertices and the same game_engine joints. Run by deploy/body-fit.sh --check (and before every --fit).
# Usage: Blender -b --python check_body_model.py -- '<macros json>'
import bpy, sys, os, json
import numpy as np
from importlib import import_module
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
def say(*a): print("MUX", *a, flush=True)
import addon_utils; addon_utils.enable("bl_ext.blender_org.mpfb", default_set=True)
M = "bl_ext.blender_org.mpfb"
HS = import_module(M + ".services.humanservice").HumanService
TS = import_module(M + ".services.targetservice").TargetService
LS = import_module(M + ".services.locationservice").LocationService
data = LS.get_mpfb_data()
os.environ["MPFB_DATA"] = data
import body_model as bm  # noqa: E402
say("mpfb data", data)
arg = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
cases = [json.loads(arg[0])] if arg and arg[0] else []
cases += [{}, {"gender": 0.0, "age": 0.5, "muscle": 0.5, "weight": 0.42, "height": 0.78, "proportions": 0.8, "cupsize": 0.45,
               "firmness": 0.6, "race": {"african": 0.0, "asian": 0.0, "caucasian": 1.0}},
          {"gender": 0.8, "age": 0.36, "muscle": 0.7, "weight": 0.3, "height": 0.2, "proportions": 0.3, "cupsize": 0.5, "firmness": 0.5},
          {"weight": 1.0}, {"weight": 0.0}]    # the weight dial's ends (Thread measured dial:weight's biggest move at 2.1 cm)
b = bm.Body(data)
worst = 0.0
seen = {}
for c in cases:
    md = bm.clean_macros(c)
    mine = {n: round(w, 4) for n, w in bm.macro_stack(md, b.cfg)}
    theirs = {n: round(w, 4) for n, w in TS.calculate_target_stack_from_macro_info_dict(md)}
    dstack = max([abs(mine.get(k, 0) - theirs.get(k, 0)) for k in set(mine) | set(theirs)] or [0])
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    h = HS.create_human(macro_detail_dict=json.loads(json.dumps(md)))
    rig = HS.add_builtin_rig(h, "game_engine")
    dg = bpy.context.evaluated_depsgraph_get()
    kb = h.data.shape_keys.key_blocks if h.data.shape_keys else None
    if kb is not None:
        co = np.zeros(len(h.data.vertices) * 3, np.float32); kb[0].data.foreach_get("co", co); base = co.reshape(-1, 3).copy()
        V = base.copy()
        for k in list(kb)[1:]:
            if k.value == 0 or k.mute: continue
            k.data.foreach_get("co", co); V += k.value * (co.reshape(-1, 3) - base)
    else:
        co = np.zeros(len(h.data.vertices) * 3, np.float32); h.data.vertices.foreach_get("co", co); V = co.reshape(-1, 3)
    W = np.asarray(h.matrix_world)
    Vb = (V @ W[:3, :3].T + W[:3, 3])
    ours = b.shape(c)
    o = np.stack([ours[:, 0], -ours[:, 2], ours[:, 1]], 1) * 0.1     # MakeHuman dm, y up -> Blender m, z up
    off = (Vb[:b.nb] - o[:b.nb]).mean(0)
    dv = float(np.abs(Vb[:b.nb] - (o[:b.nb] + off)).max())
    J = b.joints(ours)
    dj = 0.0
    for bone in ("pelvis", "thigh_l", "calf_r", "upperarm_l", "hand_r", "head"):
        bh = rig.matrix_world @ rig.data.bones[bone].head_local
        oh = np.array([J[bone][0][0], -J[bone][0][2], J[bone][0][1]]) * 0.1 + off
        dj = max(dj, float(np.linalg.norm(np.array(bh) - oh)))
    meas = b.measure(ours)
    say("case", json.dumps({k: (round(v, 3) if not isinstance(v, dict) else v) for k, v in md.items() if k != "race"}))
    say(f"  stack {len(mine)} vs MPFB {len(theirs)} targets, max weight diff {dstack:.4f}; vertices max diff {1000 * dv:.2f} mm "
        f"(offset {np.round(off, 3).tolist()}); joints max diff {1000 * dj:.2f} mm; height {meas['height_cm']} cm "
        f"(Blender {100 * float(np.ptp(Vb[:b.nb, 2])):.1f} cm)")
    worst = max(worst, dv, dj / 5)
    seen[json.dumps(c, sort_keys=True)] = (Vb[:b.nb] - off, o[:b.nb])
d0 = seen.get("{}")
for end in ('{"weight": 1.0}', '{"weight": 0.0}'):
    if d0 is None or end not in seen: continue
    for who, i in (("MPFB", 0), ("numpy", 1)):
        mv = np.linalg.norm(seen[end][i] - d0[i], axis=1)
        k = int(mv.argmax())
        say(f"weight dial {end}: {who} largest single-vertex move {100 * float(mv.max()):.2f} cm (vertex {k}, "
            f"{100 * float(d0[i][k, 2]):.0f} cm up), mean {100 * float(mv.mean()):.2f} cm, 95th percentile {100 * float(np.percentile(mv, 95)):.2f} cm")
say("CHECK", "ok" if worst < 0.002 else "MISMATCH", f"worst {1000 * worst:.2f} mm")
