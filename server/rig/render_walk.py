# A catwalk on the Performer's body (owner, 2026-12-26: "Make her do a real catwalk in the house using the movements in
# the setup"): MPFB's MakeHuman with the game_engine skeleton (the body Thread's Performer poses), shaped by macro values
# (job "macros", e.g. Elin's), walking toward a camera that dollies back with her through a grey stand-in for the
# pavilion's room (as in Elin's pavilion still: glass and curtains on her left, sofa and sideboard on her right). The walk is procedural
# and stays inside the Performer's joint limits: feet planted on one line (two-bone IK solved here, knees bend forward),
# hips sway and drop toward the swing side, shoulders counter-turn, arms swing opposite the legs, the head looks ahead.
# Clay render with Eevee, like render_performance.py. Usage: Blender -b --python render_walk.py -- job.json
import bpy, sys, os, glob, json, math
from importlib import import_module
from mathutils import Vector, Matrix, Quaternion
def say(*a): print("MUX", *a, flush=True)
job = json.load(open(sys.argv[sys.argv.index("--") + 1]))
OUT = job["out"]; FPS = int(job.get("fps", 24)); SECONDS = float(job.get("seconds", 5)); N = int(round(FPS * SECONDS))
W, H = (int(v) for v in job.get("size", "1344x768").split("x"))
STEP = float(job.get("step_m", 0.55)); PERIOD = float(job.get("step_s", 0.55))   # one step: 0.55 m in 0.55 s, 1 m/s
SPEED = STEP / PERIOD
import addon_utils; addon_utils.enable("bl_ext.blender_org.mpfb", default_set=True)
M = "bl_ext.blender_org.mpfb"
HS = import_module(M + ".services.humanservice").HumanService
TS = import_module(M + ".services.targetservice").TargetService
LS = import_module(M + ".services.locationservice").LocationService
for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)

md = TS.get_default_macro_info_dict()
for k, v in (job.get("macros") or {}).items():
    if isinstance(v, dict): md.setdefault(k, {}).update(v)
    else: md[k] = v
say("macros", json.dumps(md))
h = HS.create_human(macro_detail_dict=md)
rig = HS.add_builtin_rig(h, "game_engine")
ud = LS.get_user_data()
def proxy(sub, kind, want):
    hits = sorted(glob.glob(os.path.join(ud, sub, "**", "*.mhclo"), recursive=True))
    pick = next((x for x in hits if want in os.path.basename(x)), None)
    if pick: HS.add_mhclo_asset(pick, h, asset_type=kind, subdiv_levels=0); return os.path.basename(pick)
for sub, kind, want in (("eyes", "Eyes", "high-poly"), ("eyebrows", "Eyebrows", "eyebrow001"), ("eyelashes", "Eyelashes", "eyelashes01")):
    proxy(sub, kind, want)
hair = None
for want in job.get("hair", ["bun", "ponytail"]):
    hair = proxy("hair", "Hair", want)
    if hair: break
say("hair", hair or "none")

# --- materials, room, camera, lights ---------------------------------------------------------------------------------
def mat(name, rgb, rough=0.6):
    m = bpy.data.materials.new(name); m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]; b.inputs["Base Color"].default_value = (*rgb, 1); b.inputs["Roughness"].default_value = rough
    return m
clay, dark, room = mat("clay", (0.42, 0.42, 0.42)), mat("dark", (0.06, 0.06, 0.06), 0.4), mat("room", (0.30, 0.30, 0.31), 0.8)
for o in [o for o in bpy.data.objects if o.type == "MESH"]:
    n = o.name.lower()
    o.data.materials.clear(); o.data.materials.append(dark if any(k in n for k in ("eye", "high-poly", "brow", "lash")) else clay)
def box(name, x, y, z, sx, sy, sz, m=room):
    bpy.ops.mesh.primitive_cube_add(size=1, location=(x, y, z)); o = bpy.context.object; o.name = name
    o.scale = (sx, sy, sz); o.data.materials.append(m); return o
Y0, Y1 = -10.0, 7.0                                          # the room's length along the walk (she walks toward -Y)
box("floor", 0, (Y0 + Y1) / 2, -0.01, 3.6, Y1 - Y0, 0.02)
box("ceiling", 0, (Y0 + Y1) / 2, 2.71, 3.6, Y1 - Y0, 0.02)
box("wall_right", -1.8, (Y0 + Y1) / 2, 1.35, 0.1, Y1 - Y0, 2.7)          # her right: the oak wall, sofa, sideboard
box("wall_back", 0, Y1, 1.35, 3.6, 0.1, 2.7)
box("door", -0.2, Y1 - 0.06, 1.05, 0.9, 0.04, 2.1, dark)
for y in [Y0 + i * 1.6 for i in range(int((Y1 - Y0) / 1.6) + 1)]:   # her left: glass in slim frames, curtains
    box("mullion", 1.8, y, 1.35, 0.06, 0.06, 2.7, dark)
box("sill", 1.8, (Y0 + Y1) / 2, 0.02, 0.08, Y1 - Y0, 0.04, dark)
for y in (4.5, 3.6, -3.0, -6.5): box("curtain", 1.45, y, 1.33, 0.12, 0.7, 2.62)
box("sofa", -1.15, 1.2, 0.36, 0.9, 2.3, 0.72); box("table", -0.45, 1.0, 0.2, 0.8, 0.8, 0.4); box("sideboard", -1.55, 3.4, 0.4, 0.4, 1.8, 0.8)
box("sofa2", -1.15, -4.5, 0.36, 0.9, 2.0, 0.72)

cam_d, cam_z = float(job.get("camera_distance", 3.1)), float(job.get("camera_height", 0.95))
cd = bpy.data.cameras.new("cam"); cd.lens = float(job.get("lens", 35)); cam = bpy.data.objects.new("cam", cd)
bpy.context.scene.collection.objects.link(cam); bpy.context.scene.camera = cam
cam.rotation_euler = (math.radians(90 + float(job.get("camera_tilt", -2))), 0, 0)
def light(name, kind, energy, loc, rot=(0, 0, 0), size=1.0):
    d = bpy.data.lights.new(name, kind); d.energy = energy
    if kind == "AREA": d.size = size
    o = bpy.data.objects.new(name, d); o.location = loc; o.rotation_euler = rot; bpy.context.scene.collection.objects.link(o); return o
sun = light("window", "SUN", 3.0, (0, 0, 5), (math.radians(60), math.radians(-35), math.radians(-70)))
key = light("key", "AREA", 220, (0, 0, 2.6), (0, 0, 0), 2.5)
w = bpy.context.scene.world or bpy.data.worlds.new("w"); bpy.context.scene.world = w; w.use_nodes = True
w.node_tree.nodes["Background"].inputs[0].default_value = (0.32, 0.33, 0.34, 1); w.node_tree.nodes["Background"].inputs[1].default_value = 0.8

# --- the walk --------------------------------------------------------------------------------------------------------
A = rig.matrix_world.inverted(); AW = rig.matrix_world
pbs = rig.pose.bones; bones = rig.data.bones
for pb in pbs: pb.rotation_mode = "QUATERNION"
meshes = [o for o in bpy.data.objects if o.type == "MESH" and any(m.type == "ARMATURE" for m in o.modifiers)]
def upd(): bpy.context.view_layer.update()
def wpos(v): return AW @ v
def rest_head(n): return AW @ bones[n].head_local
def place(pb, rot_world, head_arm=None):
    """Rotate a posed bone about its head by a world rotation (its children follow)."""
    upd(); m = pb.matrix.copy(); r = (A.to_3x3() @ rot_world.to_matrix() @ AW.to_3x3()).to_4x4()
    t = head_arm if head_arm is not None else m.to_translation()
    pb.matrix = Matrix.Translation(t) @ r @ m.to_3x3().to_4x4()
def aim(pb, target_world):
    """Turn a bone so its tail points at a world point."""
    upd(); m = pb.matrix.copy(); head = AW @ pb.head; tail = AW @ pb.tail
    q = (tail - head).normalized().rotation_difference((target_world - head).normalized())
    pb.matrix = Matrix.Translation(m.to_translation()) @ (A.to_3x3() @ q.to_matrix() @ AW.to_3x3()).to_4x4() @ m.to_3x3().to_4x4()
L1 = {s: (rest_head(f"calf_{s}") - rest_head(f"thigh_{s}")).length for s in "lr"}
L2 = {s: (rest_head(f"foot_{s}") - rest_head(f"calf_{s}")).length for s in "lr"}
ANKLE = {s: rest_head(f"foot_{s}").z for s in "lr"}
PELVIS = rest_head("pelvis"); LEG = (L1["l"] + L2["l"])
say("legs", "thigh %.3f calf %.3f ankle %.3f pelvis z %.3f" % (L1["l"], L2["l"], ANKLE["l"], PELVIS.z))
def ease(u): return u * u * (3 - 2 * u)
def foot_at(t, side):
    """Where a foot is at time t: planted on the line during stance, an arc during swing."""
    off = 0.0 if side == "l" else 0.5
    c = t / (2 * PERIOD) + off; n = math.floor(c); u = c - n
    land = lambda k: -SPEED * ((k - off) * 2 * PERIOD + 0.6 * PERIOD)       # under the hips at mid-stance
    x = (0.012 if side == "l" else -0.012)                                    # one line, a touch of cross-over
    if u < 0.6: return Vector((x, land(n), ANKLE[side])), 0.0
    s = ease((u - 0.6) / 0.4); y = land(n) + (land(n + 1) - land(n)) * s
    return Vector((x, y, ANKLE[side] + 0.09 * math.sin(math.pi * s))), s
def two_bone(side, target):
    upd(); hip = AW @ pbs[f"thigh_{side}"].head
    d = target - hip; dist = min(d.length, (L1[side] + L2[side]) * 0.998); dn = d.normalized()
    a = (L1[side] ** 2 - L2[side] ** 2 + dist ** 2) / (2 * dist); hh = math.sqrt(max(L1[side] ** 2 - a * a, 0))
    fwd = Vector((0, -1, 0)); fwd = (fwd - dn * fwd.dot(dn)).normalized()      # knees bend forward, never back
    knee = hip + dn * a + fwd * hh
    aim(pbs[f"thigh_{side}"], knee); aim(pbs[f"calf_{side}"], hip + dn * dist)
def Rx(deg): return Quaternion((1, 0, 0), math.radians(deg))
def Ry(deg): return Quaternion((0, 1, 0), math.radians(deg))
def Rz(deg): return Quaternion((0, 0, 1), math.radians(deg))
for o in meshes:
    for m in o.modifiers:
        if m.type == "ARMATURE": m.show_viewport = False
scn = bpy.context.scene; scn.frame_start, scn.frame_end = 1, N; scn.render.fps = FPS
CLIP = job.get("clip")
if CLIP:
    # A learned movement (motion_lib: a CMU capture or a video's) retargeted onto this skeleton: every bone keyed every
    # frame, the camera dollying back with the hips (smoothed), the key light over her
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import motion_lib as ML
    clip = json.load(open(CLIP)) if isinstance(CLIP, str) else CLIP
    ML.check_clip(clip, "clip")
    rest = {b.name: {"parent": b.parent.name if b.parent else None, "head": list(AW @ b.head_local), "tail": list(AW @ b.tail_local),
                     "matrix": [list(r) for r in (AW.to_3x3() @ b.matrix_local.to_3x3())]} for b in bones}
    T, frames, notes = ML.retarget(clip, rest, feet=job.get("clean_feet", True), limits=job.get("limits", True))
    say("clip", clip.get("id", "?"), clip["frames"], "frames at", clip["fps"], "fps; scale", notes["scale"], "held", notes["held"],
        "slide removed (cm, worst)", notes["slide_cm"], "lifted", notes["lifted"], "slide after (cm)", ML.foot_slide(T, frames, clip))
    if clip["fps"] != FPS:
        say("note: the clip is", clip["fps"], "fps; rendering at", FPS)
    N = min(N, len(frames)) if job.get("seconds") else len(frames)
    ys = [fr["pelvis"][1] for fr in frames[:N]]
    xs = [fr["pelvis"][0] for fr in frames[:N]]
    def smooth(v, k):
        return [sum(v[max(0, i - k):i + k + 1]) / len(v[max(0, i - k):i + k + 1]) for i in range(len(v))]
    ys, xs = smooth(ys, FPS // 2), smooth(xs, FPS)
    scn.frame_end = N
    for f in range(1, N + 1):
        fr = frames[f - 1]
        lp = ML.local_pose(T, fr["rot"], fr["pelvis"])
        for name, (q, loc) in lp.items():
            pb = pbs[name]; pb.rotation_quaternion = q; pb.location = loc
            pb.keyframe_insert("rotation_quaternion", frame=f); pb.keyframe_insert("location", frame=f)
        if job.get("view") == "side":                     # a check of knees and posture: from her left, level
            cam.rotation_euler = (math.radians(90), 0, math.radians(90))
            cam.location = (cam_d + 1.0, ys[f - 1], cam_z)
            for o in bpy.data.objects:                    # through the glass side: no frames or curtains in the way
                if o.name.startswith(("mullion", "curtain", "sill")): o.hide_render = True
        else:
            cam.location = (xs[f - 1], ys[f - 1] - cam_d, cam_z)
        cam.keyframe_insert("location", frame=f)
        key.location = (0.4, ys[f - 1] - 1.2, 2.6); key.keyframe_insert("location", frame=f)
        if f % 24 == 1: say("posed", f, "of", N)
else:
    for f in range(1, N + 1):
        t = (f - 1) / FPS; ph = 2 * math.pi * t / (2 * PERIOD)          # one full cycle = two steps; sin>0: left leg swings
        for pb in pbs: pb.rotation_quaternion = (1, 0, 0, 0); pb.location = (0, 0, 0)
        (fl, sl), (fr, sr) = foot_at(t, "l"), foot_at(t, "r")
        y = -SPEED * t
        sway = 0.028 * math.sin(ph + math.pi / 2)                            # hips over the stance foot
        bob = -0.035 + 0.012 * math.cos(2 * ph)
        hips = Vector((sway, y, PELVIS.z + bob))
        upd(); pel = pbs["pelvis"]
        place(pel, Rz(7 * math.sin(ph)) @ Ry(-6 * math.cos(ph)), head_arm=A @ hips)    # twist with the swing leg, drop its side
        for sp, k in (("spine_01", -0.3), ("spine_02", -0.4), ("spine_03", -0.5)): place(pbs[sp], Rz(k * 7 * math.sin(ph)) @ Ry(k * -6 * math.cos(ph)))
        place(pbs["neck_01"], Rx(-3)); place(pbs["head"], Rz(-1.5 * math.sin(ph)) @ Rx(2))
        two_bone("l", fl); two_bone("r", fr)
        for s in "lr":                                                        # feet flat and forward, toes lift in swing
            upd(); pb = pbs[f"foot_{s}"]; m = pb.matrix.copy()
            rest = bones[f"foot_{s}"].matrix_local.to_3x3()
            lift = -12 * math.sin(math.pi * (sl if s == "l" else sr))
            pb.matrix = Matrix.Translation(m.to_translation()) @ (A.to_3x3() @ Rx(lift).to_matrix() @ AW.to_3x3() @ rest).to_4x4()
        for s, sign in (("l", 1), ("r", -1)):                                 # arms down from the A-pose, swing opposite the legs
            pb = pbs[f"upperarm_{s}"]; upd(); head = AW @ pb.head
            down = Vector((sign * 0.16, 0.02, -1)).normalized()
            swing = (-1 if s == "l" else 1) * 13 * math.sin(ph) - 3            # catwalk arms: a little behind
            aim(pb, head + Rx(swing) @ down * 0.3)
            place(pbs[f"lowerarm_{s}"], Rx(-14 - 4 * abs(math.sin(ph))))
        for pb in pbs:
            pb.keyframe_insert("rotation_quaternion", frame=f)
            pb.keyframe_insert("location", frame=f)
        cam.location = (0.0, y - cam_d, cam_z); cam.keyframe_insert("location", frame=f)
        key.location = (0.4, y - 1.2, 2.6); key.keyframe_insert("location", frame=f)
        if f % 24 == 1: say("posed", f, "of", N)
for o in meshes:
    for m in o.modifiers:
        if m.type == "ARMATURE": m.show_viewport = True

r = scn.render
if job.get("engine") == "workbench":                      # a quick look (no materials), for checking a retarget
    r.engine = "BLENDER_WORKBENCH"; scn.display.shading.light = "STUDIO"; scn.display.shading.color_type = "SINGLE"
else:
    try: r.engine = "BLENDER_EEVEE_NEXT"
    except TypeError: r.engine = "BLENDER_EEVEE"
r.resolution_x, r.resolution_y, r.resolution_percentage = W, H, int(job.get("percent", 100))
r.image_settings.file_format = "PNG"; r.filepath = os.path.join(OUT, "f_")
try: scn.view_settings.view_transform = "AgX"
except TypeError: pass
try: scn.eevee.taa_render_samples = int(job.get("samples", 32))
except AttributeError: pass
say("render", N, "frames", f"{W}x{H}")
bpy.app.handlers.render_write.append(lambda sc, *_: say("frame", sc.frame_current, sc.frame_end))  # the scene server's progress
bpy.ops.render.render(animation=True)
say("done")
