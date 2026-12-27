# A walk along a path (locomotion.walk_path) on the Performer's body in a plain room of the pavilion's real size, with
# a camera that follows her and keeps her at about two-thirds of the frame's height (docs/locomotion.md). Self-contained:
# it does not touch render_walk.py's rooms. Before anything is rendered the scene is read back and checked
# (scene_checks: the room's size, her path inside the walls with 0.6 m clearance, the framing on sampled frames, feet on
# the floor, no mesh cutting another or itself); a failed check stops the job loudly, with no frames written.
# Usage: Blender -b --python render_path.py -- job.json
#   job: {out, clip (path or object), macros?, targets?, fps?, size? "1344x768", engine? eevee|workbench|cycles_gpu,
#         room? {length, width, height, x0?, partition_x?, glass?: "+y"}, frames? [a, b], samples?, percent?,
#         checks? true, hair? [..], seed?, band? [0.6, 0.7]}
import bpy, sys, os, glob, json, math
from importlib import import_module
from mathutils import Vector
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scene"))
import motion_lib as ML
import scene_checks as SC


def say(*a): print("MUX", *a, flush=True)


job = json.load(open(sys.argv[sys.argv.index("--") + 1]))
OUT = job["out"]; os.makedirs(OUT, exist_ok=True)
W, H = (int(v) for v in job.get("size", "1344x768").split("x"))
clip = None
if job.get("clip"):
    clip = json.load(open(job["clip"])) if isinstance(job["clip"], str) else job["clip"]
    ML.check_clip(clip, "clip")
FPS = int(job.get("fps", clip["fps"] if clip else 30))
RM = {"length": 12.0, "width": 3.2, "height": 2.7, "x0": -6.0, "y0": -1.6, "partition_x": -3.8, "glass": "+y"}
RM.update(job.get("room") or {})
X0, X1 = RM["x0"], RM["x0"] + RM["length"]
Y0, Y1 = RM["y0"], RM["y0"] + RM["width"]
ZH = RM["height"]

# --- the body (MPFB MakeHuman, game_engine skeleton, the job's macros: Elin's) ----------------------------------------
import addon_utils; addon_utils.enable("bl_ext.blender_org.mpfb", default_set=True)
MP = "bl_ext.blender_org.mpfb"
HS = import_module(MP + ".services.humanservice").HumanService
TS = import_module(MP + ".services.targetservice").TargetService
LS = import_module(MP + ".services.locationservice").LocationService
for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
md = TS.get_default_macro_info_dict()
for k, v in (job.get("macros") or {}).items():
    if isinstance(v, dict): md.setdefault(k, {}).update(v)
    else: md[k] = v
h = HS.create_human(macro_detail_dict=md)
if job.get("targets"):
    import body_model as BM
    tdir = os.path.join(LS.get_mpfb_data(), "targets")
    for name, v in job["targets"].items():
        if v:
            rel = BM.TARGETS[name][1 if v > 0 else 0]
            TS.load_target(h, os.path.join(tdir, rel + ".target.gz"), weight=abs(float(v)), name=os.path.basename(rel))
rig = HS.add_builtin_rig(h, "game_engine")
ud = LS.get_user_data()


def proxy(sub, kind, want):
    hits = sorted(glob.glob(os.path.join(ud, sub, "**", "*.mhclo"), recursive=True))
    pick = next((x for x in hits if want in os.path.basename(x)), None)
    if pick:
        HS.add_mhclo_asset(pick, h, asset_type=kind, subdiv_levels=0); return os.path.basename(pick)


for sub, kind, want in (("eyes", "Eyes", "high-poly"), ("eyebrows", "Eyebrows", "eyebrow001"), ("eyelashes", "Eyelashes", "eyelashes01")):
    proxy(sub, kind, want)
hair = None
for want in job.get("hair", ["bun", "ponytail"]):
    hair = proxy("hair", "Hair", want)
    if hair: break
say("body", "macros", len(job.get("macros") or {}), "set (their values are not logged)", "hair", hair)


def mat(name, rgb, rough=0.6, alpha=1.0, trans=0.0):
    m = bpy.data.materials.new(name); m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]; b.inputs["Base Color"].default_value = (*rgb, 1); b.inputs["Roughness"].default_value = rough
    if trans:
        for k in ("Transmission Weight", "Transmission"):
            if k in b.inputs: b.inputs[k].default_value = trans
        b.inputs["Alpha"].default_value = alpha
        try: m.surface_render_method = "BLENDED"
        except AttributeError: pass
    return m


clay, dark = mat("clay", (0.42, 0.42, 0.42)), mat("dark", (0.06, 0.06, 0.06), 0.4)
wall_m, floor_m = mat("wall", (0.62, 0.61, 0.59), 0.85), mat("floor", (0.36, 0.30, 0.24), 0.6)
glass_m = mat("glass", (0.85, 0.92, 0.95), 0.05, alpha=0.18, trans=1.0)
for o in [o for o in bpy.data.objects if o.type == "MESH"]:
    n = o.name.lower(); o.data.materials.clear()
    o.data.materials.append(dark if any(k in n for k in ("eye", "high-poly", "brow", "lash")) else clay)

# --- the room: its real inside, walls named for scene_checks.read_room ----------------------------------------------
T_ = 0.1


def box(name, x0, x1, y0, y1, z0, z1, m):
    bpy.ops.mesh.primitive_cube_add(size=1, location=((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2))
    o = bpy.context.object; o.name = name; o.scale = (x1 - x0, y1 - y0, z1 - z0); o.data.materials.append(m); return o


box("floor", X0 - T_, X1 + T_, Y0 - T_, Y1 + T_, -T_, 0.0, floor_m)
box("ceiling", X0 - T_, X1 + T_, Y0 - T_, Y1 + T_, ZH, ZH + T_, wall_m)
box("wall_x0", X0 - T_, X0, Y0, Y1, 0, ZH, wall_m)
box("wall_x1", X1, X1 + T_, Y0, Y1, 0, ZH, wall_m)
gy = RM["glass"]
box("wall_y0" if gy == "+y" else "wall_glass_y0", X0, X1, Y0 - (T_ if gy == "+y" else 0.012), Y0, 0, ZH, wall_m if gy == "+y" else glass_m)
box("wall_glass_y1" if gy == "+y" else "wall_y1", X0, X1, Y1, Y1 + (0.012 if gy == "+y" else T_), 0, ZH, glass_m if gy == "+y" else wall_m)
gside = Y1 if gy == "+y" else Y0
nm = int(RM["length"] / 1.5)
for i in range(nm + 1):                                   # slim dark frames in the glass
    x = X0 + i * RM["length"] / nm
    box("mullion_%d" % i, x - 0.03, x + 0.03, gside - 0.03, gside + 0.03, 0, ZH, dark)
PX = RM.get("partition_x")
if PX is not None:                                        # the bathroom behind its partition (no door drawn: a plain wall)
    box("wall_part_bath", PX - 0.05, PX + 0.05, Y0, Y1, 0, ZH, wall_m)
w = bpy.context.scene.world or bpy.data.worlds.new("w"); bpy.context.scene.world = w; w.use_nodes = True
w.node_tree.nodes["Background"].inputs[0].default_value = (0.75, 0.8, 0.85, 1); w.node_tree.nodes["Background"].inputs[1].default_value = 1.0


def light(name, kind, energy, loc, rot=(0, 0, 0), size=1.0):
    d = bpy.data.lights.new(name, kind); d.energy = energy
    if kind == "AREA": d.size = size
    o = bpy.data.objects.new(name, d); o.location = loc; o.rotation_euler = rot; bpy.context.scene.collection.objects.link(o); return o


light("sun", "SUN", 3.0, (0, 0, 5), (math.radians(55), 0, math.radians(200 if gy == "+y" else 20)))
for i, x in enumerate((-2.5, 0.5, 3.5)):
    light("lamp_%d" % i, "AREA", 120, (x, 0, ZH - 0.05), (0, 0, 0), 1.2)

# --- the walk on the body ---------------------------------------------------------------------------------------------
AW = rig.matrix_world
bones, pbs = rig.data.bones, rig.pose.bones
for pb in pbs: pb.rotation_mode = "QUATERNION"
rest = {b.name: {"parent": b.parent.name if b.parent else None, "head": list(AW @ b.head_local), "tail": list(AW @ b.tail_local),
                 "matrix": [list(r) for r in (AW.to_3x3() @ b.matrix_local.to_3x3())]} for b in bones}
import locomotion as LM
if job.get("walk_path"):                                  # make the walk here, for this body's own leg
    wp = dict(job["walk_path"])
    leg = ML.Target(rest).leg
    clip = LM.walk_path(wp.pop("waypoints"), leg_m=leg, **wp)
    json.dump(ML.pack(clip), open(os.path.join(OUT, "clip.json"), "w"))
    say("walk_path", json.dumps({k: v for k, v in clip["walk"].items() if k != "planted"}))
# the body's own soles at rest (every vertex weighted mostly to a foot or its toes, within 4 cm of the floor, and the
# tip of the toes): clean_feet keeps all of them out of the floor, so the check below measures what retarget aimed for
def _sole_points():
    gname = {g.index: g.name for g in h.vertex_groups}
    # the body as evaluated (her shape keys and masks applied) with the skeleton at rest: h.data alone is the default
    # MakeHuman body, not hers
    old = rig.data.pose_position
    rig.data.pose_position = "REST"
    bpy.context.view_layer.update()
    ev = h.evaluated_get(bpy.context.evaluated_depsgraph_get())
    me = ev.to_mesh()
    mw = ev.matrix_world
    out = {"l": [], "r": []}
    for v in me.vertices:
        best = max((g for g in v.groups if gname.get(g.group) in bones), key=lambda g: g.weight, default=None)
        if best is None or best.weight < 0.5:
            continue
        n = gname[best.group]
        for sd in "lr":
            if n in (f"foot_{sd}", f"ball_{sd}"):
                p = mw @ v.co
                if p.z < 0.04:      # with its skin weights over the calf, foot and toes (the heel's back follows the calf)
                    ws = {gname[g.group]: g.weight for g in v.groups
                          if gname.get(g.group) in (f"calf_{sd}", f"foot_{sd}", f"ball_{sd}") and g.weight > 0.01}
                    tot = sum(ws.values()) or 1.0
                    out[sd].append(({k: w / tot for k, w in ws.items()}, (p.x, p.y, p.z)))
    ev.to_mesh_clear()
    rig.data.pose_position = old
    bpy.context.view_layer.update()
    return out
SOLE = _sole_points()
json.dump(SOLE, open(os.path.join(OUT, "sole_points.json"), "w"))
json.dump(rest, open(os.path.join(OUT, "rest.json"), "w"))
say("sole points", json.dumps({k: len(v) for k, v in SOLE.items()}))
T, frames, notes = ML.retarget(clip, rest, human=job.get("humanize", True), seed=int(job.get("seed", 0)), sole=SOLE)
if clip.get("walk") and abs(notes["scale"] - 1) > 0.01:   # a path clip made for another leg would walk the wrong path
    SC.require([f"the walk was made for a leg of {clip['leg_m']:.3f} m and this body's is {ML.Target(rest).leg:.3f} m: "
                f"its path would be scaled by {notes['scale']:.3f} (make it with leg_m={ML.Target(rest).leg:.3f})"], what="render_path clip")
fa, fb = job.get("frames") or [1, len(frames)]
fb = min(fb, len(frames))
N = fb - fa + 1
say("clip", clip.get("id"), clip["frames"], "frames at", clip["fps"], "fps; scale", notes["scale"], "held", notes["held"],
    "slide removed (cm)", notes["slide_cm"], "lifted", notes["lifted"], "foot_slide after (cm)", ML.foot_slide(T, frames, clip))
H_ = [T.fk(fr["rot"], fr["pelvis"]) for fr in frames]
meas = {"retarget": {k: v for k, v in notes.items() if not isinstance(v, dict)}}
# feet after the retarget: the anchored points (ankle while the heel is down, the toe joint while only the toe is)
con = clip["contacts"]; n = clip["frames"]
anch = {"contacts": {}}
for s in "lr":
    hh, tt = con["heel_" + s], con["toe_" + s]
    anch["contacts"]["heel_" + s] = hh
    anch["contacts"]["toe_" + s] = "".join("1" if tt[i] == "1" and hh[i] == "0" else "0" for i in range(n))
anch["fps"] = clip["fps"]
fpos = {"heel_l": [x["foot_l"] for x in H_], "toe_l": [x["ball_l"] for x in H_], "heel_r": [x["foot_r"] for x in H_], "toe_r": [x["ball_r"] for x in H_]}
meas["planted_after_retarget"] = LM.planted_speed(anch, fpos)
say("planted", json.dumps(meas["planted_after_retarget"]))
json.dump({"feet": fpos, "contacts": anch["contacts"], "hips": [fr["pelvis"] for fr in frames]}, open(os.path.join(OUT, "body_feet.json"), "w"))

for o in [o for o in bpy.data.objects if o.type == "MESH"]:
    for m in o.modifiers:
        if m.type == "ARMATURE": m.show_viewport = False
scn = bpy.context.scene; scn.render.fps = FPS; scn.frame_start, scn.frame_end = 1, N
for f in range(fa, fb + 1):
    fr = frames[f - 1]
    for name, (q, loc) in ML.local_pose(T, fr["rot"], fr["pelvis"]).items():
        pb = pbs[name]; pb.rotation_quaternion = q; pb.location = loc
        pb.keyframe_insert("rotation_quaternion", frame=f - fa + 1); pb.keyframe_insert("location", frame=f - fa + 1)
for o in [o for o in bpy.data.objects if o.type == "MESH"]:
    for m in o.modifiers:
        if m.type == "ARMATURE":
            m.show_viewport = True
            # dual-quaternion skinning: MakeHuman's linear skinning folds the shoulder's skin 1–1.5 cm into itself
            # with the arms down (scene_checks found it); preserve volume keeps the deltoid round
            m.use_deform_preserve_volume = bool(job.get("preserve_volume", True))

# --- the camera: rides along the glass, ahead of her and to her side, lens set so she fills about 65 % ----------------
cd = bpy.data.cameras.new("cam"); cd.sensor_fit = "HORIZONTAL"; cd.sensor_width = 36.0
cam = bpy.data.objects.new("cam", cd); scn.collection.objects.link(cam); scn.camera = cam
cam.rotation_mode = "QUATERNION"
TALL = max(x["head"][2] for x in H_) + 0.14               # the head bone's head to the top of the hair, roughly
sensor_v = 36.0 * H / W
band = job.get("band", [0.60, 0.70])
want = band[0] + 0.3 * (band[1] - band[0])              # aim under the middle: hair, steps and her distance vary
hips = [x["pelvis"] for x in H_]


def smooth(v, k):
    return [sum(v[max(0, i - k):i + k + 1]) / len(v[max(0, i - k):i + k + 1]) for i in range(len(v))]


hx, hy = smooth([p[0] for p in hips], FPS // 2), smooth([p[1] for p in hips], FPS // 2)
# which way she is heading (smoothed over a second), so the camera keeps ahead of her
vx = [hx[min(len(hx) - 1, i + FPS // 2)] - hx[max(0, i - FPS // 2)] for i in range(len(hx))]
heading = smooth([1.0 if v > 0.02 else -1.0 if v < -0.02 else 0.0 for v in vx], FPS)
# along the long wall farther from her path (the glass when she walks the middle or the far side), 0.3 m in from it:
# a path beside the glass would otherwise put the camera at her shoulder
my = sum(hy) / len(hy)
far = Y0 if abs(my - Y0) > abs(my - Y1) else Y1
cam_y = far + (0.3 if far == Y0 else -0.3)
AHEAD, MARGIN = 2.1, 0.35
cx_raw = [max(X0 + MARGIN if PX is None else PX + MARGIN, min(X1 - MARGIN, hx[i] + AHEAD * heading[i])) for i in range(len(hx))]
cx = smooth(smooth(cx_raw, FPS // 2), FPS // 2)
CAM_Z = 1.0
lens_v = {}
for f in range(fa, fb + 1):
    i = f - 1
    pos = Vector((cx[i], cam_y, CAM_Z))
    target = Vector((hx[i], hy[i], TALL * 0.5))
    d = target - pos
    cam.location = pos
    cam.rotation_quaternion = d.to_track_quat("-Z", "Y")
    dist = d.length
    cd.lens = max(10.0, min(60.0, sensor_v * dist / (TALL / want)))
    k = f - fa + 1
    lens_v[k] = cd.lens
    cam.keyframe_insert("location", frame=k); cam.keyframe_insert("rotation_quaternion", frame=k); cd.keyframe_insert("lens", frame=k)

# her real height in the frame, read back every 5 frames (her pose, the perspective near the ends of the room), and the
# lens corrected toward `want` where it is off by more than 2 % (one pass; the checks below read it again)
samp5 = list(range(1, N + 1, 5)) + ([N] if (N - 1) % 5 else [])
fr5 = SC.read_framing(scn, cam, [h], samp5, step=8)
fix = {f: want / max(1e-3, t - b) for f, t, b in fr5}
fk = sorted(fix)
if len(fk) > 1:
    for k in range(1, N + 1):
        j = max(0, min(len(fk) - 2, next((q for q in range(len(fk) - 1) if fk[q] <= k <= fk[q + 1]), 0)))
        a, b = fk[j], fk[j + 1]
        u = 0.0 if b == a else (k - a) / (b - a)
        c = fix[a] * (1 - u) + fix[b] * u
        if abs(c - 1) > 0.02:
            cd.lens = max(10.0, min(80.0, lens_v[k] * c))
            cd.keyframe_insert("lens", frame=k)
    say("framing corrected", "%d of %d sampled frames off by more than 2 %%" % (sum(abs(v - 1) > 0.02 for v in fix.values()), len(fix)))

# --- read the scene back and check it before rendering ----------------------------------------------------------------
body = h
meshes = [o for o in bpy.data.objects if o.type == "MESH" and any(m.type == "ARMATURE" for m in o.modifiers)]
if job.get("checks", True):
    room_b = SC.read_room(bpy.data.objects)
    say("check room read back", json.dumps({k: [round(x, 3) if x is not None else None for x in v] for k, v in room_b.items()}))
    walls = [((PX, Y0), (PX, Y1))] if PX is not None else []
    path_pts = [p[:2] for p in hips[fa - 1:fb]]
    samp = list(range(1, N + 1, max(1, FPS // 2)))
    framing = SC.read_framing(scn, cam, [body], samp, step=4)
    hs = [round(t - b, 3) for _, t, b in framing]
    say("check framing", "min %.2f max %.2f of the frame's height on %d frames" % (min(hs), max(hs), len(hs)))
    soles = SC.read_soles(scn, body, list(range(1, N + 1)), rig=rig)
    planted = {s: "".join("1" if (con["heel_" + s][f - 1] == "1" or con["toe_" + s][f - 1] == "1") else "0" for f in range(fa, fb + 1)) for s in "lr"}
    ints = SC.read_intersections(scn, [body], list(range(1, N + 1, FPS)), rest_rig=rig)
    say("check intersections", json.dumps(ints))
    meas["soles_per_frame"] = soles
    meas["planted_per_frame"] = planted
    lows = {s: (round(min(soles[s]), 4), round(max(z for z, p in zip(soles[s], planted[s]) if p == "1"), 4)) for s in "lr"}
    say("check soles (lowest, highest while planted)", json.dumps(lows))
    meas["checks"] = {"room": room_b, "framing": framing, "soles": lows, "intersections": ints}
    fails = {"room": SC.check_room(room_b, (RM["length"], RM["width"], RM["height"])),
             "path": SC.check_path(path_pts, room_b, walls),
             "framing": SC.check_framing(framing, tuple(band)),
             "feet": SC.check_feet(soles, planted),
             "intersections": SC.check_intersections(ints)}
    meas["check_failures"] = fails
    json.dump(meas, open(os.path.join(OUT, "measure.json"), "w"), default=str)
    for k, v in fails.items():
        say("check", k, "ok" if not v else "FAILED: " + "; ".join(v[:6]) + (" …" if len(v) > 6 else ""))
    if any(fails.values()) and not job.get("render_anyway"):
        SC.require(*fails.values(), what="render_path scene")
else:
    json.dump(meas, open(os.path.join(OUT, "measure.json"), "w"), default=str)
if job.get("checks_only"):                                # read back and checked; nothing rendered
    say("checks only: done")
    sys.exit(0)

# --- render -----------------------------------------------------------------------------------------------------------
r = scn.render
eng = job.get("engine", "eevee")
if eng == "workbench":
    r.engine = "BLENDER_WORKBENCH"; scn.display.shading.light = "STUDIO"; scn.display.shading.color_type = "MATERIAL"
elif eng == "cycles":                                     # a check without a GPU: few samples, the CPU
    r.engine = "CYCLES"; scn.cycles.device = "CPU"; scn.cycles.samples = int(job.get("samples", 12)); scn.cycles.use_denoising = False
elif eng == "cycles_gpu":
    r.engine = "CYCLES"; scn.cycles.samples = int(job.get("samples", 48))
    try:
        cp = bpy.context.preferences.addons["cycles"].preferences; cp.compute_device_type = "METAL"; cp.get_devices()
        for d in cp.devices: d.use = True
        scn.cycles.device = "GPU"
    except Exception as e:  # noqa: BLE001
        say("gpu", "not used:", type(e).__name__)
    scn.cycles.use_denoising = True
else:
    try: r.engine = "BLENDER_EEVEE_NEXT"
    except TypeError: r.engine = "BLENDER_EEVEE"
    try: scn.eevee.taa_render_samples = int(job.get("samples", 32))
    except AttributeError: pass
r.resolution_x, r.resolution_y, r.resolution_percentage = W, H, int(job.get("percent", 100))
r.image_settings.file_format = "PNG"; r.filepath = os.path.join(OUT, "f_")
try: scn.view_settings.view_transform = "AgX"
except TypeError: pass
say("render", N, "frames", f"{W}x{H}", r.engine)
bpy.app.handlers.render_write.append(lambda sc, *_: say("frame", sc.frame_current, N))
if job.get("look_at"):                                    # a close look at one spot (a check of what scene_checks found)
    la = job["look_at"]
    cam.animation_data_clear(); cd.animation_data_clear()
    cam.location = Vector(la["pos"]); cam.rotation_quaternion = (Vector(la["target"]) - Vector(la["pos"])).to_track_quat("-Z", "Y")
    cd.lens = float(la.get("lens", 85))
if job.get("only"):
    for f in job["only"]:
        scn.frame_set(int(f)); r.filepath = os.path.join(OUT, "f_%04d.png" % int(f)); bpy.ops.render.render(write_still=True)
else:
    bpy.ops.render.render(animation=True)
say("done")
