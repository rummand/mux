# A catwalk on the Performer's body (owner, 2026-12-26: "Make her do a real catwalk in the house using the movements in
# the setup"): MPFB's MakeHuman with the game_engine skeleton (the body Thread's Performer poses), shaped by macro values
# (job "macros", e.g. Elin's), walking toward a camera that dollies back with her through a grey stand-in for the
# pavilion's room (as in Elin's pavilion still: glass and curtains on her left, sofa and sideboard on her right). The walk is procedural
# and stays inside the Performer's joint limits: feet planted on one line (two-bone IK solved here, knees bend forward),
# hips sway and drop toward the swing side, shoulders counter-turn, arms swing opposite the legs, the head looks ahead.
# Clay render with Eevee, like render_performance.py. Usage: Blender -b --python render_walk.py -- job.json
# With a clip (job "clip": motion_lib's mux.motion/1) the clip drives the skeleton instead (docs/motion.md); a
# performance take with a body (performance_lib.body_job_spec) adds "keys" {frame: {arkit: weight}} for the face's
# ARKit shapes (MPFB's faceunits01, on the body and its eyes, teeth, tongue), "head" {frame: [yaw, pitch, roll]}
# added to the clip's neck and head, "targets" {region target: -1..1} on top of "macros", "on_spot" and "framing".
import bpy, sys, os, glob, json, math
from importlib import import_module
from mathutils import Vector, Matrix, Quaternion
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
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
# region targets (body fit's lengths and girths) before the rig, so the skeleton is fitted to the shaped body
TARGETS = job.get("targets") or {}
if TARGETS:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import body_model as BM
    tdir = os.path.join(LS.get_mpfb_data(), "targets")
    for name, v in TARGETS.items():
        if not v: continue
        rel = BM.TARGETS[name][1 if v > 0 else 0]
        TS.load_target(h, os.path.join(tdir, rel + ".target.gz"), weight=abs(float(v)), name=os.path.basename(rel))
    say("targets", json.dumps(TARGETS))
rig = HS.add_builtin_rig(h, "game_engine")
ud = LS.get_user_data()
# Thread's real pavilion (pavilion_scene: its geometry, the bible's materials, its cameras and golden-hour sun) and the
# look: "clay" (grey, as before), "paper" (white card in the real light) or "shaded" (skin, hair, a black dress)
PAV = job.get("room") == "pavilion"
LOOK = job.get("look", "shaded" if PAV else "clay")
if PAV:
    import pavilion_scene as PS, haul_scene as HC
    _got, _miss = PS.use_assets(job.get("assets"))       # Poly Haven's CC0 photographs (fixtures/pavilion_assets.json)
    print("MUX assets", len(_got), "Poly Haven sets", ("; missing " + ", ".join(_miss)) if _miss else "", flush=True)
# the try-on haul (film_lib): a hand-keyed shot, or any clip in the haul's room; the shot decides outfit, dress and face
SHOT, HAUL, ROOM_OFF = None, bool(job.get("shot") or job.get("room") == "haul"), (0.0, 0.0)
if HAUL:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import film_lib as FL, haul_scene as HC
    _AW = rig.matrix_world
    REST = {b.name: {"parent": b.parent.name if b.parent else None, "head": list(_AW @ b.head_local), "tail": list(_AW @ b.tail_local),
                     "matrix": [list(r) for r in (_AW.to_3x3() @ b.matrix_local.to_3x3())]} for b in rig.data.bones}
    if PAV: FL.SEAT_H = PS.SEAT_TOP                       # the real sofa's seat
    ROOM = FL.haul_room(FL.Target(REST))
    if job.get("shot"):
        SHOT = FL.shot(job["shot"], REST, fps=FPS, seed=int(job.get("seed", 0)))
        job.setdefault("outfit", SHOT["outfit"]); job.setdefault("dress", SHOT["dress"])
        if not job.get("keys"): job["keys"] = {str(k): v for k, v in SHOT["keys"].items()}
        N = len(SHOT["frames"])
        say("shot", job["shot"], N, "frames;", json.dumps(SHOT["notes"].get("talk")), "human", json.dumps(SHOT["notes"].get("human")))
    o = ROOM["sit"] if SHOT else ROOM["walk_start"]
    ROOM_OFF = (-o[0], -o[1])
PRE = int(job.get("preroll", 36 if job.get("dress") else 0))   # frames held at the start so a cloth settles, not rendered
def proxy(sub, kind, want):
    hits = sorted(glob.glob(os.path.join(ud, sub, "**", "*.mhclo"), recursive=True))
    pick = next((x for x in hits if want in os.path.basename(x)), None)
    if pick: HS.add_mhclo_asset(pick, h, asset_type=kind, subdiv_levels=0); return os.path.basename(pick)
FACE_KEYS = {int(f): v for f, v in (job.get("keys") or {}).items()}
for sub, kind, want in (("eyes", "Eyes", "high-poly"), ("eyebrows", "Eyebrows", "eyebrow001"), ("eyelashes", "Eyelashes", "eyelashes01")) + (
        (("teeth", "Teeth", "teeth_base"), ("tongue", "Tongue", "tongue01")) if FACE_KEYS else ()):
    proxy(sub, kind, want)
hair = None
for want in job.get("hair", ["bun", "ponytail"]):
    hair = proxy("hair", "Hair", want)
    if hair: break
say("hair", hair or "none")
OUTFITS = {"casual": "female_casualsuit01"}
if job.get("outfit"): say("outfit", proxy("clothes", "Clothes", OUTFITS.get(job["outfit"], job["outfit"])))
if FACE_KEYS:                                              # the 52 ARKit face shapes, on the body and moved to its proxies
    FS = import_module(M + ".services.faceservice").FaceService
    FS.load_targets(h, load_microsoft_visemes=False, load_meta_visemes=False, load_arkit_faceunits=True)
    FS.interpolate_targets(h)

# --- materials, room, camera, lights ---------------------------------------------------------------------------------
def mat(name, rgb, rough=0.6):
    m = bpy.data.materials.new(name); m.use_nodes = True; m.use_fake_user = True
    b = m.node_tree.nodes["Principled BSDF"]; b.inputs["Base Color"].default_value = (*rgb, 1); b.inputs["Roughness"].default_value = rough
    return m
clay, dark, room = mat("clay", (0.42, 0.42, 0.42)), mat("dark", (0.06, 0.06, 0.06), 0.4), mat("room", (0.30, 0.30, 0.31), 0.8)
teeth_m, tongue_m = mat("teeth", (0.7, 0.7, 0.68), 0.35), mat("tongue", (0.36, 0.3, 0.3), 0.5)
cloth_m, dress_m, belt_m = mat("outfit", (0.55, 0.55, 0.54), 0.75), mat("dress", (0.66, 0.65, 0.63), 0.7), mat("belt", (0.2, 0.2, 0.2), 0.5)
if LOOK == "clay":
    for o in [o for o in bpy.data.objects if o.type == "MESH"]:
        n = o.name.lower()
        o.data.materials.clear()
        o.data.materials.append(cloth_m if "suit" in n else teeth_m if "teeth" in n else tongue_m if "tongue" in n else dark if any(k in n for k in ("eye", "high-poly", "brow", "lash")) else clay)
else:
    import person_look as PLK
    say("look", LOOK, json.dumps(PLK.dress_person(h, LOOK, ud, teeth_m, tongue_m, cloth_m)))
    dress_m, belt_m = PLK.dress_materials(LOOK)        # after the skin: MPFB clears unused materials as it sets one
def box(name, x, y, z, sx, sy, sz, m=room):
    bpy.ops.mesh.primitive_cube_add(size=1, location=(x + ROOM_OFF[0], y + ROOM_OFF[1], z)); o = bpy.context.object; o.name = name
    o.scale = (sx, sy, sz); o.data.materials.append(m); return o
Y0, Y1 = -10.0, 7.0                                          # the room's length along the walk (she walks toward -Y)
if PAV:                                                      # the real room comes once the walk's line is known
    box = lambda *a, **k: None
box("floor", 0, (Y0 + Y1) / 2, -0.01, 3.6, Y1 - Y0, 0.02)
box("ceiling", 0, (Y0 + Y1) / 2, 2.71, 3.6, Y1 - Y0, 0.02)
box("wall_right", -1.8, (Y0 + Y1) / 2, 1.35, 0.1, Y1 - Y0, 2.7)          # her right: the oak wall, sofa, sideboard
box("wall_back", 0, Y1, 1.35, 3.6, 0.1, 2.7)
box("door", -0.2, Y1 - 0.06, 1.05, 0.9, 0.04, 2.1, dark)
for y in [Y0 + i * 1.6 for i in range(int((Y1 - Y0) / 1.6) + 1)]:   # her left: glass in slim frames, curtains
    box("mullion", 1.8, y, 1.35, 0.06, 0.06, 2.7, dark)
box("sill", 1.8, (Y0 + Y1) / 2, 0.02, 0.08, Y1 - Y0, 0.04, dark)
for y in (4.5, 3.6, -3.0, -6.5): box("curtain", 1.45, y, 1.33, 0.12, 0.7, 2.62)
# only a sofa and a low table, far behind her start (the owner, 2026-12-27: grey boxes near the camera become stone
# blocks once LTX paints the room)
if HAUL and not PAV:                                         # the haul: a real sofa she sits on, a low table by the glass
    SOFA = HC.build_sofa(ROOM, ROOM_OFF, room, mat("cushion", (0.36, 0.36, 0.36), 0.85))
    HC.collide([bpy.data.objects["floor"]], friction=0.5, thickness=0.012)
else:
    box("sofa", -1.15, 5.6, 0.36, 0.9, 2.3, 0.72); box("table", -0.55, 5.0, 0.2, 0.8, 0.8, 0.4)
if PAV:
    for o in [o for o in bpy.data.objects if o.type == "MESH" and o.name.startswith(("floor", "ceiling", "wall", "door", "mullion", "sill", "curtain"))]:
        bpy.data.objects.remove(o, do_unlink=True)

cam_d, cam_z = float(job.get("camera_distance", 3.1)), float(job.get("camera_height", 0.95))
cd = bpy.data.cameras.new("cam"); cd.lens = float(job.get("lens", 35)); cam = bpy.data.objects.new("cam", cd)
bpy.context.scene.collection.objects.link(cam); bpy.context.scene.camera = cam
cam.rotation_euler = (math.radians(90 + float(job.get("camera_tilt", -2))), 0, 0)
def light(name, kind, energy, loc, rot=(0, 0, 0), size=1.0):
    d = bpy.data.lights.new(name, kind); d.energy = energy
    if kind == "AREA": d.size = size
    o = bpy.data.objects.new(name, d); o.location = loc; o.rotation_euler = rot; bpy.context.scene.collection.objects.link(o); return o
sun = light("window", "SUN", 0.0 if PAV else 3.0, (0, 0, 5), (math.radians(60), math.radians(-35), math.radians(-70)))
key = light("key", "AREA", 0.0 if PAV else 220, (0, 0, 2.6), (0, 0, 0), 2.5)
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
PATH = WINDOW = RIGS = None
if CLIP:
    # A learned movement (motion_lib: a CMU capture or a video's) retargeted onto this skeleton: every bone keyed every
    # frame, the camera dollying back with the hips (smoothed), the key light over her
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import motion_lib as ML
    clip = json.load(open(CLIP)) if isinstance(CLIP, str) else CLIP
    ML.check_clip(clip, "clip")
    if job.get("on_spot"):
        clip = ML.on_spot(clip)
    rest = {b.name: {"parent": b.parent.name if b.parent else None, "head": list(AW @ b.head_local), "tail": list(AW @ b.tail_local),
                     "matrix": [list(r) for r in (AW.to_3x3() @ b.matrix_local.to_3x3())]} for b in bones}
    PATH = job.get("path") if PAV else None
    if PATH:                                              # back and forth on the aisle the set leaves her (walk_path.py)
        import walk_path as WP
        turn_c = json.load(open(PATH["turn"])); ML.check_clip(turn_c, "turn")
        PLAN = WP.plan(json.load(open(PS.JSON)), clear=float(PATH.get("clear", 0.6)), glass_gap=float(PATH.get("glass_gap", 1.0)))
        scale_ = ML.Target(rest).leg / clip["leg_m"]
        secs_ = float(PATH.get("seconds", job.get("seconds", 16)))
        if PATH.get("engine", "locomotion") == "locomotion":   # the motion-matching walk (locomotion.py) on the waypoints
            import locomotion as LM
            clip = LM.walk_path([(x, -z) for x, z in PLAN["waypoints"]], seconds=secs_, fps=FPS, leg_m=ML.Target(rest).leg,
                                db_path=PATH.get("db"), seed=int(job.get("seed", 0)))
            PNOTES = {"engine": "locomotion", "legs": [], "turn": clip["walk"].get("turns"), "crossing_removed_cm": 0,
                      "walk": {k: v for k, v in clip["walk"].items() if k != "planted"}}
            if job.get("dress") == "worn":                 # a shirt's sleeve and side add 8 mm each under the arm
                clip["arm_min_deg"] = max(float(clip.get("arm_min_deg", 7.0)), float(job.get("arm_min_deg", 13.0)))
        else:                                              # engine "provisional": a captured walk and one turn, stretched
            clip, PNOTES = WP.follow(clip, turn_c, PLAN, secs_, scale=scale_, lateral=float(PATH.get("lateral", 0.08)))
            # MakeHuman's armpit cuts into the chest closer than 7° (locomotion.md); a shirt's sleeve and side add 8 mm each
            clip["arm_min_deg"] = 7.0 if job.get("dress") != "worn" else float(job.get("arm_min_deg", 13.0))
            clip["plant_feet"] = True                      # soles on the floor, as walk_path's clips ask (motion_lib)
            clip["thigh_gap"] = 0.85                       # the leg in the air turns out where the thighs meet (the pivot)
        ML.check_clip(clip, "path clip")
        say("path", json.dumps({"line_z": PLAN["line_z"], "from_x": PLAN["from_x"], "to_x": PLAN["to_x"], "metres": PLAN["metres"],
                                "ends_clear": PLAN["ends_clear"], "tightest": [PLAN["clear_min"], PLAN["clear_min_by"]],
                                "legs": PNOTES["legs"], "turn": PNOTES["turn"], "crossing_removed_cm": PNOTES["crossing_removed_cm"]}))
    SOLE = None
    if PATH:                                              # her own soles at rest, for the planting (as render_path.py)
        _gn = {g.index: g.name for g in h.vertex_groups}; _bn = {b.name for b in rig.data.bones}
        _old = rig.data.pose_position; rig.data.pose_position = "REST"; bpy.context.view_layer.update()
        _ev = h.evaluated_get(bpy.context.evaluated_depsgraph_get()); _me = _ev.to_mesh(); _mw = _ev.matrix_world
        SOLE = {"l": [], "r": []}
        for v in _me.vertices:
            best = max((g for g in v.groups if _gn.get(g.group) in _bn), key=lambda g: g.weight, default=None)
            if best is None or best.weight < 0.5:
                continue
            for sd in "lr":
                if _gn[best.group] in (f"foot_{sd}", f"ball_{sd}"):
                    p_ = _mw @ v.co
                    if p_.z < 0.04:
                        ws = {_gn[g.group]: g.weight for g in v.groups
                              if _gn.get(g.group) in (f"calf_{sd}", f"foot_{sd}", f"ball_{sd}") and g.weight > 0.01}
                        tot = sum(ws.values()) or 1.0
                        SOLE[sd].append(({k: w / tot for k, w in ws.items()}, (p_.x, p_.y, p_.z)))
        _ev.to_mesh_clear(); rig.data.pose_position = _old; bpy.context.view_layer.update()
        say("sole points", json.dumps({k: len(v) for k, v in SOLE.items()}))
    T, frames, notes = ML.retarget(clip, rest, feet=job.get("clean_feet", not job.get("on_spot")), limits=job.get("limits", True), sole=SOLE,
                                   human=job.get("humanize", True), seed=job.get("seed", 0),
                                   knee_gap=float(job.get("knee_gap", 0.13 if PATH else 0.0)),
                                   # a long skirt flares: the hands hang a little wider so they ride over it, not into it
                                   hang=job.get("arm_hang_deg", 16.0 if PATH and job.get("dress") == "worn" else None),
                                   skirt=float(job.get("skirt_m", 0.05 if PATH and job.get("dress") == "worn" else 0.0)))
    if PATH: say("knees", "apart by up to (cm)", notes.get("knees_apart_cm"))
    HEAD = {int(f): v for f, v in (job.get("head") or {}).items()}
    for f, fr in enumerate(frames, 1):
        if f in HEAD:
            ML.add_head(T, fr, *HEAD[f], notes=notes, limits=job.get("limits", True))
    if HEAD: say("head", len(HEAD), "frames turned; held", notes.get("head_held", 0))
    say("clip", clip.get("id", "?"), clip["frames"], "frames at", clip["fps"], "fps; scale", notes["scale"], "held", notes["held"],
        "slide removed (cm, worst)", notes["slide_cm"], "lifted", notes["lifted"], "slide after (cm)", ML.foot_slide(T, frames, clip))
    say("arms", "in (deg)", notes.get("arms_in_deg"), "elbow eased (deg)", notes.get("elbow_eased_deg"), "out of the hips (deg)",
        notes.get("arms_out_deg"), "toes lifted", notes.get("toes_lifted"), "palm turned (deg)",
        notes.get("palm_turned_deg"))
    say("human", json.dumps(notes.get("human")))
    if clip["fps"] != FPS:
        say("note: the clip is", clip["fps"], "fps; rendering at", FPS)
    N = min(N, len(frames)) if job.get("seconds") else len(frames)
    ys = [fr["pelvis"][1] for fr in frames[:N]]
    xs = [fr["pelvis"][0] for fr in frames[:N]]
    def smooth(v, k):
        return [sum(v[max(0, i - k):i + k + 1]) / len(v[max(0, i - k):i + k + 1]) for i in range(len(v))]
    ys, xs = smooth(ys, FPS // 2), smooth(xs, FPS)
    scn.frame_end = N
    AIM = job.get("aim")                                  # a closer framing: the camera follows a bone's head, level
    if AIM:
        heads = [T.fk(fr["rot"], fr["pelvis"])[AIM] for fr in frames[:N]]
        ax, ay, az = (smooth([p[i] for p in heads], FPS // 2) for i in range(3))
        az = [z + float(job.get("aim_dz", 0)) for z in az]
        cd.sensor_fit = "VERTICAL"; cd.sensor_height = 24
        dist = float(job["view_m"]) * cd.lens / 24
        cam.rotation_euler = (math.radians(90), 0, 0)
        say("framing", job.get("framing"), "aim", AIM, "distance %.2f m" % dist)
    PAVR = None
    if PATH:                                              # the take is in the room's own frame; follow cameras, cut by distance
        ROOT = Matrix.Translation((0, 0, -PS.FLOOR))
        PAVR = PS.build(ROOT, "paper" if LOOK == "paper" else "shaded")
        sun_o, toward, az = PS.sky(ROOT, strength=float(job.get("sky", 0.6)))
        sun_o.data.energy *= float(job.get("sun_gain", 5.0))
        H_ = [T.fk(fr["rot"], fr["pelvis"]) for fr in frames[:N]]
        top_ = max(max((AW @ Vector(c)).z for c in o.bound_box) for o in meshes) - rest_head("head").z
        RIGS = PS.follow_cameras(job.get("cams") or PS.FOLLOW_DEFAULT, cam, H_, top_, N, FPS, W, H, ROOT,
                                 int(job.get("seed", 0)), rig, float(job.get("fstop", 2.8)), float(job.get("handheld", 0.12)), PRE)
        WINDOW = job.get("frames")
        say("pavilion", "follow", json.dumps(RIGS["notes"]))
    elif PAV:                                             # stand the take on its line in the real room, Thread's camera
        fr0, frN = frames[0]["pelvis"], frames[N - 1]["pelvis"]
        ROOT = PS.root_for((fr0[0], fr0[1]), (frN[0], frN[1]), float(job.get("line_z", -0.9)), float(job.get("end_x", 2.1)))
        PAVR = PS.build(ROOT, "paper" if LOOK == "paper" else "shaded")
        CAMN = job.get("pavilion_camera", "inside")
        cpos, ctarget, cf = PS.camera(CAMN, cam, ROOT, W, H)
        CAM_Q = cam.rotation_quaternion.copy(); CAM_P = cam.location.copy()
        sun_o, toward, az = PS.sky(ROOT, strength=float(job.get("sky", 0.6)))
        sun_o.data.energy *= float(job.get("sun_gain", 5.0))
        DRIFT = PS.drift(N, FPS, int(job.get("seed", 0)) + 11, deg=float(job.get("handheld", 0.12)))
        cd.dof.use_dof = True; cd.dof.focus_object = rig; cd.dof.focus_subtarget = "spine_03"
        cd.dof.aperture_fstop = float(job.get("fstop", 2.8))
        say("pavilion", CAMN, "lens", cf, "f/%s" % cd.dof.aperture_fstop, "sun az %.1f" % az, "line z", job.get("line_z", -0.9),
            "ends at x", job.get("end_x", 2.1), "parts", len(PAVR["objects"]),
            "walk %.2f,%.2f -> %.2f,%.2f" % (fr0[0], fr0[1], frN[0], frN[1]))
    FIXED = None                                          # a still camera (learning a render back: travel must show)
    if job.get("camera") == "fixed":
        FIXED = (((cam_d + 3.0, (ys[0] + ys[-1]) / 2, cam_z), (math.radians(90), 0, math.radians(90))) if job.get("view") == "side"
                 else ((sum(xs) / len(xs), ys[-1] - cam_d, cam_z), (math.radians(90 + float(job.get("camera_tilt", -2))), 0, 0)))
    for f in range(1, N + 1):
        fr = frames[f - 1]
        lp = ML.local_pose(T, fr["rot"], fr["pelvis"])
        for name, (q, loc) in lp.items():
            pb = pbs[name]; pb.rotation_quaternion = q; pb.location = loc
            for kf in ((1, f + PRE) if f == 1 and PRE else (f + PRE,)):
                pb.keyframe_insert("rotation_quaternion", frame=kf); pb.keyframe_insert("location", frame=kf)
        if PATH:                                          # the follow cameras are keyed already (follow_cameras)
            pass
        elif PAV:                                         # Thread's camera, held: a small seeded wander
            pan, tilt, roll, dx, dy, dz = DRIFT[f - 1]
            from mathutils import Euler
            cam.rotation_quaternion = CAM_Q @ Euler((math.radians(tilt), math.radians(pan), math.radians(roll))).to_quaternion()
            cam.location = CAM_P + CAM_Q @ Vector((dx, dy, dz))
            cam.keyframe_insert("rotation_quaternion", frame=f + PRE)
        elif FIXED:
            cam.location, cam.rotation_euler = FIXED
            if job.get("view") == "side":
                for o in bpy.data.objects:
                    if o.name.startswith(("mullion", "curtain", "sill")): o.hide_render = True
        elif job.get("view") == "side":                     # a check of knees and posture: from her left, level
            cam.rotation_euler = (math.radians(90), 0, math.radians(90))
            cam.location = (cam_d + 1.0, ys[f - 1], cam_z)
            for o in bpy.data.objects:                    # through the glass side: no frames or curtains in the way
                if o.name.startswith(("mullion", "curtain", "sill")): o.hide_render = True
        elif AIM:
            cam.location = (ax[f - 1], ay[f - 1] - dist, az[f - 1])
        else:
            cam.location = (xs[f - 1], ys[f - 1] - cam_d, cam_z)
        if not PATH:
            cam.keyframe_insert("location", frame=f + PRE)
        key.location = (0.4, ys[f - 1] - 1.2, 2.6); key.keyframe_insert("location", frame=f + PRE)
        if f % 24 == 1: say("posed", f, "of", N)
elif SHOT:
    # a hand-keyed shot (film_lib): solved and humanized already; the talk's head motion goes on top, the camera as keyed
    import motion_lib as ML
    T, frames = SHOT["target"], SHOT["frames"]
    for f, fr in enumerate(frames, 1):
        ML.add_head(T, fr, *SHOT["head"].get(f, (0, 0, 0)))
    scn.frame_end = N
    cd.sensor_fit = "HORIZONTAL"
    if PAV:                                               # the shot about the real sofa's seat, in the real room
        ROOT = PS.root_seat()
        PAVR = PS.build(ROOT, "paper" if LOOK == "paper" else "shaded")
        sun_o, toward, az = PS.sky(ROOT, strength=float(job.get("sky", 0.6)))
        sun_o.data.energy *= float(job.get("sun_gain", 5.0))
        HC.collide([o for o in PAVR["objects"] if o.name.startswith(("pav_sofa", "pav_table", "pav_House"))], friction=2.0)
        DRIFT = PS.drift(N, FPS, int(job.get("seed", 0)) + 11, deg=float(job.get("handheld", 0.12)))
        cd.dof.use_dof = True; cd.dof.focus_object = rig; cd.dof.focus_subtarget = "spine_03"
        cd.dof.aperture_fstop = float(job.get("fstop", 2.8))
        moved = 0
        for k_, (loc, look, lens) in enumerate(SHOT["camera"]):
            nl, nlens, m_ = PS.keep_inside(loc, look, lens, ROOT); moved += m_
            SHOT["camera"][k_] = (nl, look, nlens)
        say("pavilion", "seat", PS.SEAT, "seat top", PS.SEAT_TOP, "camera keys moved inside", moved, "of", len(SHOT["camera"]))
    for f in range(1, N + 1):
        fr = frames[f - 1]
        lp = ML.local_pose(T, fr["rot"], fr["pelvis"])
        for name, (q, loc) in lp.items():
            pb = pbs[name]; pb.rotation_quaternion = q; pb.location = loc
            for kf in ((1, f + PRE) if f == 1 and PRE else (f + PRE,)):
                pb.keyframe_insert("rotation_quaternion", frame=kf); pb.keyframe_insert("location", frame=kf)
        loc, look, lens = SHOT["camera"][f - 1]
        HC.look_at(cam, loc, look); cd.lens = lens
        if PAV:
            from mathutils import Euler
            pan, tilt, roll, dx, dy, dz = DRIFT[f - 1]
            cam.rotation_euler.rotate(cam.rotation_euler.to_quaternion() @ Euler((math.radians(tilt), math.radians(pan), math.radians(roll))).to_quaternion() @ cam.rotation_euler.to_quaternion().inverted())
        for kf in ((1, f + PRE) if f == 1 and PRE else (f + PRE,)):
            cam.keyframe_insert("location", frame=kf); cam.keyframe_insert("rotation_euler", frame=kf); cd.keyframe_insert("lens", frame=kf)
        key.location = (loc[0] + 0.9, loc[1] + 0.8, 2.5); key.keyframe_insert("location", frame=f + PRE)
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
if PATH:                                                   # feet on the floor: every planted sole, measured on the mesh
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scene"))
    import scene_checks as SC
    TO_WORLD = ROOT @ Matrix.Translation((0, 0, PS.FLOOR)); TO_ROOM = TO_WORLD.inverted()
    CON = clip["contacts"]
    PLANTED = [f for f in range(1, N + 1) if CON["heel_l"][f - 1] == "1" or CON["heel_r"][f - 1] == "1"]
    low = {f: SC.read_lowest(scn, h, f + PRE, TO_ROOM) for f in PLANTED}
    known = sorted(low)                                    # between planted frames the correction is carried across
    corr = []
    for f in range(1, N + 1):
        if f in low: corr.append(low[f]); continue
        lo_ = max((k for k in known if k < f), default=None); hi_ = min((k for k in known if k > f), default=None)
        if lo_ is None or hi_ is None: corr.append(low[lo_ if hi_ is None else hi_] if known else 0.0)
        else: corr.append(low[lo_] + (low[hi_] - low[lo_]) * (f - lo_) / (hi_ - lo_))
    corr = [max(-0.06, min(0.06, sum(corr[max(0, i - 1):i + 2]) / len(corr[max(0, i - 1):i + 2]))) for i in range(N)]
    z0 = rig.location.z
    for f in range(1, N + 1):
        rig.location.z = z0 - corr[f - 1]
        for kf in ((1, f + PRE) if f == 1 and PRE else (f + PRE,)):
            rig.keyframe_insert("location", index=2, frame=kf)
    vals = sorted(low.values()) or [0.0]
    say("floor", "planted soles %.1f..%.1f cm before; each frame moved by its own (%d planted frames)" % (100 * vals[0], 100 * vals[-1], len(low)))
if FACE_KEYS:                                              # the face, keyed every frame with the Performer's gain
    import performance_lib as PL
    gain = float(job.get("gain", PL.GAIN)); used = sorted({u for w in FACE_KEYS.values() for u in w})
    hit = 0
    def find(o, u):                                        # MPFB may prefix a unit's name (as render_performance.py finds it)
        a = u.lower()
        for kb in o.data.shape_keys.key_blocks:
            n = kb.name.lower()
            if n == a or n.endswith("-" + a) or n.endswith(a): return kb
        return None
    for o in [o for o in bpy.data.objects if o.type == "MESH" and o.data.shape_keys]:
        for u in used:
            kb = find(o, u)
            if kb is None: continue
            kb.slider_max = PL.slider_top(u); hit += 1
            for f in sorted(FACE_KEYS):
                if f > N: break
                kb.value = PL.shape_value(u, FACE_KEYS[f].get(u, 0.0), gain)
                for kf in ((1, f + PRE) if f == 1 and PRE else (f + PRE,)):
                    kb.keyframe_insert("value", frame=kf)
    say("face", len(used), "units keyed on", hit, "shape keys")
    if used and not hit:
        raise RuntimeError("the face has no ARKit shapes: install MakeHuman's faceunits01 pack (deploy/face-rig.sh --render once)")

INT_BASE = None
if job.get("dress"):                                       # the dress (haul_scene): worn and skinned, or held on its hanger
    if job["dress"] == "worn":
        dress, belt, dinfo = HC.make_worn(h, rig, dress_m, belt_m, PRE + N, long=bool(job.get("dress_long", PAV)))
        if PATH:                                           # a walk with turns: finer steps, so swinging hands meet the skirt
            cs_ = dress.modifiers["Cloth"]
            cs_.settings.quality = int(job.get("cloth_quality", 8))
            cs_.settings.bending_stiffness = float(job.get("cloth_bending", 2.0))   # a heavier shirting: wide soft folds,
            cs_.settings.mass = float(job.get("cloth_mass", 0.3))                   # not sharp ones that cross themselves
            cs_.collision_settings.collision_quality = int(job.get("cloth_collision_quality", 5))
            cs_.collision_settings.distance_min = float(job.get("cloth_distance", 0.008))
            cs_.collision_settings.use_self_collision = bool(job.get("cloth_self", True))   # a stride folds the long skirt
            cs_.collision_settings.self_distance_min = float(job.get("cloth_self_distance", 0.006))
            cs_.collision_settings.self_impulse_clamp = 0.05             # a fold pushed apart gently, not thrown
    else:
        dress, dinfo = HC.make_held(h, rig, dress_m, dark, "hand_l", 1, PRE + N, lie=job.get("dress_lie", True),
                                   long=bool(job.get("dress_long", PAV)))
    say("dress", job["dress"], json.dumps({k: (round(v, 3) if isinstance(v, float) else v) for k, v in dinfo.items() if k not in ("covered", "ring0")}))
    HC.collide([h] + [o for o in bpy.data.objects if o.type == "MESH" and "suit" in o.name.lower()],
               thickness=float(job.get("body_collision_m", 0.015 if PATH else 0.006)))
    say("cloth", "simulating", PRE + N, "frames")
    if job["dress"] == "worn" and dinfo.get("covered"):    # the skin the dress hides: masked after the collision modifier,
        say("dress", "skin hidden under it", HC.mask_under(h, dinfo["covered"]), "vertices")   # so the cloth meets all of it
    if PATH:                                               # what cuts at rest, read before the cloth is solved (putting
        INT_BASE = SC.read_rest_pairs([h, dress] + ([belt] if job["dress"] == "worn" else []), rig)   # the skeleton at
    HC.simulate(1, PRE + N)                                # rest afterwards would reset the cloth's cache)
    for f in (1, PRE + 1, PRE + N):
        scn.frame_set(f); dg = bpy.context.evaluated_depsgraph_get(); me = dress.evaluated_get(dg).to_mesh()
        vs = [dress.matrix_world @ v.co for v in me.vertices]
        say("dress at", f, "x %.2f..%.2f y %.2f..%.2f z %.2f..%.2f" % (min(v.x for v in vs), max(v.x for v in vs), min(v.y for v in vs),
            max(v.y for v in vs), min(v.z for v in vs), max(v.z for v in vs)))
        dress.evaluated_get(dg).to_mesh_clear()
scn.frame_start, scn.frame_end = PRE + 1, PRE + N
r = scn.render
if job.get("engine") == "workbench":                      # a quick look (no materials), for checking a retarget
    r.engine = "BLENDER_WORKBENCH"; scn.display.shading.light = "STUDIO"; scn.display.shading.color_type = "SINGLE"
elif job.get("engine") == "cycles":                       # a check on a machine with no GPU (few samples, the CPU)
    r.engine = "CYCLES"; scn.cycles.device = "CPU"; scn.cycles.samples = int(job.get("samples", 16))
elif PAV or job.get("engine") == "cycles_gpu":            # the real room: path traced on the Mac's GPU (Metal)
    r.engine = "CYCLES"; scn.cycles.samples = int(job.get("samples", 64))
    try:
        cp = bpy.context.preferences.addons["cycles"].preferences; cp.compute_device_type = "METAL"; cp.get_devices()
        for d in cp.devices: d.use = True
        scn.cycles.device = "GPU"
    except Exception as e:  # noqa: BLE001
        say("gpu", "not used:", type(e).__name__)
else:
    try: r.engine = "BLENDER_EEVEE_NEXT"
    except TypeError: r.engine = "BLENDER_EEVEE"
r.resolution_x, r.resolution_y, r.resolution_percentage = W, H, int(job.get("percent", 100))
r.image_settings.file_format = "PNG"; r.filepath = os.path.join(OUT, "f_")
try: scn.view_settings.view_transform = "AgX"
except TypeError: pass
if r.engine == "CYCLES":
    scn.cycles.use_denoising = True
if PAV:                                                   # a camera: shutter 180 degrees, the room's exposure, AgX punchy
    r.use_motion_blur = bool(job.get("motion_blur", True)); r.motion_blur_shutter = 0.5
    scn.view_settings.exposure = float(job.get("exposure", -1.0))
    try: scn.view_settings.look = "AgX - Punchy"
    except TypeError: pass
    scn.cycles.max_bounces = 6
try: scn.eevee.taa_render_samples = int(job.get("samples", 32))
except AttributeError: pass
if PATH:                                                   # read the scene back; render only if every check passes
    import walk_path as WP
    prm = PAVR["params"]
    meas, fails = {}, {}
    # the room: rays to the shell's inner faces (through curtains, glass and furniture), along from the bathroom to the
    # far end and across at x -3.2 (corten on one side, oak on the other, clear of the door)
    room_b = SC.read_room_rays(scn, TO_WORLD, along=(1.7, -1.38, 2.3), back_x=-4.6, across=(-3.2, 0.0, 1.2), up_at=(0.0, 0.0),
                               walls=lambda ob, mat: ob is not None and ob.name == "pav_House" and not mat.lower().startswith("glass"))
    inner_size = (prm["length"] - 2 * prm["wall"], prm["width"] - 2 * prm["wall"], prm["wallHeight"])
    meas["room"] = {k: [round(v, 3) if v is not None else None for v in b_] for k, b_ in room_b.items()}
    fails["room"] = SC.check_room(room_b, inner_size)
    # nothing beyond the walls: every mesh's box and every camera
    ix, iy = inner_size[0] / 2, inner_size[1] / 2
    bx = SC.read_boxes(bpy.data.objects, TO_ROOM)
    bx += [("camera " + o.name, tuple(TO_ROOM @ o.matrix_world.translation), tuple(TO_ROOM @ o.matrix_world.translation)) for o in RIGS["cams"]]
    fails["inside"] = SC.check_inside(bx, ((-ix, ix), (-iy, iy), (-0.02, inner_size[2])))
    # the path: the waypoints 0.6 m from every wall and piece of furniture; her hips on every frame inside the living
    # room, `track_clear` from its walls and the partition (she sways and weaves along the line)
    lr = PLAN["room"]
    wps = [(x, -z) for x, z in PLAN["waypoints"]]
    fails["waypoints"] = SC.check_waypoints(wps, lambda x, y: WP.clearance(lr, x, -y), float(PATH.get("clear", SC.CLEARANCE)))
    track = [tuple((TO_ROOM @ Vector(fr["pelvis"]))[:2]) for fr in frames[:N]]
    living = {"x": tuple(lr["living_x"]), "y": (-lr["z"][1], -lr["z"][0])}
    fails["path"] = SC.check_path(track, living, clearance=float(PATH.get("track_clear", 0.45)), what="her hips")
    fails["path"] += SC.check_waypoints(track, lambda x, y: WP.clearance(lr, x, -y), float(PATH.get("furniture_clear", 0.25)),
                                        what="her hips")
    meas["path"] = {"waypoints": wps, "ends_clear": PLAN["ends_clear"], "tightest_on_line": [PLAN["clear_min"], PLAN["clear_min_by"]],
                    "hips_x": [round(min(p[0] for p in track), 2), round(max(p[0] for p in track), 2)],
                    "hips_y": [round(min(p[1] for p in track), 2), round(max(p[1] for p in track), 2)]}
    # framing: her meshes in the picture of the camera in use, every 12th frame
    her = list(meshes) + [o for o in (globals().get("dress"), globals().get("belt")) if o is not None]
    a0, a1 = (WINDOW or [1, N])
    fsamp = sorted(set(list(range(a0, a1 + 1, 12)) + [a1]))
    full, med, side_ = [], [], []
    for f in fsamp:
        rg = RIGS["rigs"][RIGS["active"][f - 1]]
        t_, b_, l_, r_ = SC.read_extent(scn, RIGS["cams"][RIGS["active"][f - 1]], her, f + PRE)
        (med if rg.get("frame_m") else full).append((f, t_, b_)); side_.append((f, l_, r_))
    fails["framing"] = SC.check_framing(full, tuple(job.get("fill_range", SC.FRAMING))) + SC.check_sideways(side_)
    fails["framing"] += [f"frame {f}: her head's top at {100 * t_:.0f}% of the frame's height, not 80-97% (a medium shot)"
                         for f, t_, b_ in med if not 0.80 <= t_ <= 0.97]
    meas["framing"] = [[f, round(t_ - b_, 3)] for f, t_, b_ in full] + [[f, "top", round(t_, 3)] for f, t_, b_ in med]
    for f in sorted({int(x.split(":")[0].split()[1]) for x in fails["framing"]})[:3]:   # which part of her left it
        say("framing at", f, json.dumps(SC.read_extent(scn, RIGS["cams"][RIGS["active"][f - 1]], her, f + PRE, by_object=True)))
    # feet: each foot's sole on every frame of the window; planted ones on the floor
    fr_ = list(range(a0, a1 + 1))
    soles = SC.read_soles(scn, h, [f + PRE for f in fr_], rig=rig)
    soles = {k: [(TO_ROOM @ Vector((0, 0, z))).z for z in v] for k, v in soles.items()}
    planted = {sd: "".join("1" if CON[f"heel_{sd}"][f - 1] == "1" or CON[f"toe_{sd}"][f - 1] == "1" else "0" for f in fr_) for sd in "lr"}
    fails["feet"] = SC.check_feet(soles, planted)
    meas["soles_cm"] = {sd: [round(100 * min(v), 1), round(100 * max((z for z, p in zip(v, planted[sd]) if p == "1"), default=0.0), 1)]
                        for sd, v in soles.items()}
    # surfaces through each other: the body and the dress (and the belt), every second of the window, past those at rest
    objs_ = [h] + [o for o in (globals().get("dress"), globals().get("belt")) if o is not None]
    if INT_BASE is None:                                   # no cloth: the rest baseline can be read now
        INT_BASE = SC.read_rest_pairs(objs_, rig)
    ints = SC.read_intersections(scn, objs_, [f + PRE for f in range(a0, a1 + 1, FPS)], rest_rig=rig, base=INT_BASE)
    fails["intersections"] = SC.check_intersections(ints)
    meas["intersections"] = [x for x in ints if x[3]][:40]
    json.dump({"measured": meas, "failures": fails}, open(os.path.join(OUT, "checks.json"), "w"), indent=1, default=str)
    for k_, v_ in fails.items():
        say("check", k_, "ok" if not v_ else "FAILED", "; ".join(v_[:3]))
    if job.get("checks_only"):
        say("done"); raise SystemExit(0)
    if not (job.get("checks_report_only") or job.get("render_anyway")):   # render_anyway: a look at a failure only
        SC.require(*fails.values(), what="the take in the pavilion")
if WINDOW:                                                 # a window of the take (a medium shot)
    scn.frame_start, scn.frame_end = PRE + WINDOW[0], PRE + WINDOW[1]
say("render", N, "frames", f"{W}x{H}")
bpy.app.handlers.render_write.append(lambda sc, *_: say("frame", sc.frame_current - PRE, N))  # the scene server's progress
if job.get("only"):                                       # a few stills (a check): their numbers as in the take
    for f in job["only"]:
        scn.frame_set(PRE + int(f)); r.filepath = os.path.join(OUT, "f_%04d.png" % int(f)); bpy.ops.render.render(write_still=True)
else:
    def sequence(prefix):
        r.filepath = os.path.join(OUT, prefix); bpy.ops.render.render(animation=True)
        a0, a1 = WINDOW or (1, N)
        if PRE or a0 != 1:                                # numbered from 1 again, as the encoders expect
            for i, f in enumerate(range(a0, a1 + 1), 1):
                os.replace(os.path.join(OUT, "%s%04d.png" % (prefix, f + PRE)), os.path.join(OUT, "%s%04d.png" % (prefix, i)))
    sequence("f_")
    if PAV and CLIP and job.get("passes", True):                   # what the AI pass and the plate comp need (ai_pass.py)
        import pavilion_passes as PP
        if PATH:
            PP.write_follow(os.path.join(OUT, "camera.json"), RIGS, scn, W, H, PRE, WINDOW or (1, N))
        else:
            PP.write_camera(os.path.join(OUT, "camera.json"), cam, CAM_P, CAM_Q, DRIFT, W, H, CAMN, ROOT, PRE)
        PP.passes(OUT, PAVR["objects"], sequence, scn, PRE)
say("done")
