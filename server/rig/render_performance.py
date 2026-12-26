# A real Blender face rig performance, rendered grey (clay) like a viewport: MPFB's MakeHuman base mesh with the
# faceunits01 pack's ARKit face shapes, keyed from a JSON of {frame: {arkitName: weight}}. Thread's Performer keys use
# the same 52 ARKit names. Usage: Blender -b --python render_performance.py -- job.json   (prints MUX lines)
# Run by deploy/face-rig.sh --render and by the scene server's performances (performance_lib.job_spec writes the job:
# every frame keyed, optional "head": {frame: [yaw, pitch, roll]} in degrees, "span"/"centre" framing, "samples").
import bpy, sys, json, os, glob, math
from mathutils import Matrix, Vector
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import performance_lib as PL  # noqa: E402
def say(*a): print("MUX", *a, flush=True)
job = json.load(open(sys.argv[sys.argv.index("--") + 1]))
import addon_utils
addon_utils.enable("bl_ext.blender_org.mpfb", default_set=True)
from importlib import import_module
M = "bl_ext.blender_org.mpfb"
HumanService = import_module(M + ".services.humanservice").HumanService
FaceService = import_module(M + ".services.faceservice").FaceService
AssetService = import_module(M + ".services.assetservice").AssetService
LocationService = import_module(M + ".services.locationservice").LocationService

# packs (zips downloaded by the deploy script) into MPFB's user data, once
def installed():
    try: sysok = AssetService.system_assets_pack_is_installed()
    except Exception as e: sysok = f"? {e!r}"[:80]
    try: fu = FaceService.is_faceunits01_installed(force_recheck=True)
    except Exception as e: fu = f"? {e!r}"[:80]
    return sysok, fu
say("installed before (system assets, faceunits01):", *installed(), "user data:", LocationService.get_user_data())
have_sys, have_fu = installed()
for z in job.get("packs", []):
    if ("system_assets" in z and have_sys is True) or ("faceunits" in z and have_fu is True): continue
    for mode in ("FIX", "INSTALL"):
        try:
            r = AssetService.install_asset_pack_zip(z, LocationService.get_user_data(), mode)
            say("pack", os.path.basename(z), mode, str(r)[:300])
            if r and r[0]: break
        except Exception as e: say("pack failed", os.path.basename(z), mode, repr(e)[:300])
try: AssetService.rescan_pack_metadata()
except Exception: pass
say("installed after:", *installed())
for sub in ("eyes", "teeth", "tongue", "targets"):
    say("user data", sub, len(glob.glob(os.path.join(LocationService.get_user_data(), sub, "**", "*"), recursive=True)))

for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
macro = job.get("macro")  # e.g. {"gender": 0.0}
h = HumanService.create_human(macro_detail_dict=None)
if macro:
    try:
        TargetService = import_module(M + ".services.targetservice").TargetService
        for k, v in macro.items(): TargetService.set_macro_target_value(h, k, v) if hasattr(TargetService, "set_macro_target_value") else None
        TargetService.reapply_macro_details(h) if hasattr(TargetService, "reapply_macro_details") else None
    except Exception as e: say("macro failed", repr(e)[:200])

# eyes, brows, lashes, teeth, tongue from the system assets
roots = [LocationService.get_user_data(), LocationService.get_mpfb_data() if hasattr(LocationService, "get_mpfb_data") else ""]
for sub, kind in (("eyes", "Eyes"), ("eyebrows", "Eyebrows"), ("eyelashes", "Eyelashes"), ("teeth", "Teeth"), ("tongue", "Tongue")):
    hits = sorted(sum([glob.glob(os.path.join(r, sub, "**", "*.mhclo"), recursive=True) for r in roots if r], []))
    pick = next((x for x in hits if any(w in x.lower() for w in ("high-poly", "eyebrow001", "eyelashes01", "teeth_base", "tongue01"))), hits[0] if hits else None)
    if not pick: say("no", sub); continue
    try: HumanService.add_mhclo_asset(pick, h, asset_type=kind, subdiv_levels=0); say("added", sub, os.path.basename(pick))
    except Exception as e: say("add failed", sub, repr(e)[:200])

FaceService.load_targets(h, load_microsoft_visemes=False, load_meta_visemes=False, load_arkit_faceunits=True)
try: FaceService.interpolate_targets(h)
except Exception as e: say("interpolate failed", repr(e)[:200])
objs = [h] + [c for c in bpy.data.objects if c.type == "MESH" and c is not h]
def keys_of(o): return {kb.name: kb for kb in (o.data.shape_keys.key_blocks if o.data.shape_keys else [])}
names = list(keys_of(h).keys())
say("shape keys on the body", len(names), " ".join(names[:70]))
def find(o, arkit):
    ks = keys_of(o); a = arkit.lower()
    for n, kb in ks.items():
        if n.lower() == a or n.lower().endswith(a) or n.lower().endswith("-" + a) or a in n.lower().replace("_", ""): return kb
    return None

# keys
frames = {int(f): v for f, v in job["keys"].items()}
used = sorted({k for v in frames.values() for k in v})
missing = [k for k in used if not find(h, k)]
say("keys", len(frames), "controls", len(used), "missing on body", missing)
# Thread's weights are 0..1 like ARKit; the mapping to MakeHuman's gentler units lives in performance_lib (GAIN 1.6,
# slider to 2; tongueOut ×3 to 3), which Thread's browser Performer matches. A job may still set its own `gain`.
gain = float(job.get("gain", PL.GAIN))
for o in objs:
    hit = 0
    for arkit in used:
        kb = find(o, arkit)
        if not kb: continue
        hit += 1; kb.slider_max = PL.slider_top(arkit)
        for f in sorted(frames):
            kb.value = PL.shape_value(arkit, frames[f].get(arkit, 0.0), gain); kb.keyframe_insert("value", frame=f)
    say("keyed", o.name, hit, "of", len(used), "shape keys", len(keys_of(o)))
scn = bpy.context.scene; scn.frame_start = 1; scn.frame_end = job.get("frames", 120); scn.render.fps = job.get("fps", 24)

# clay
clay = bpy.data.materials.new("clay"); clay.use_nodes = True
b = clay.node_tree.nodes["Principled BSDF"]; b.inputs["Base Color"].default_value = (0.42, 0.42, 0.43, 1); b.inputs["Roughness"].default_value = 0.6
def mat(name, rgb, rough):
    m = bpy.data.materials.new(name); m.use_nodes = True; p = m.node_tree.nodes["Principled BSDF"]
    p.inputs["Base Color"].default_value = (*rgb, 1); p.inputs["Roughness"].default_value = rough; return m
dark = mat("eyes", (0.06, 0.06, 0.065), 0.25); teeth = mat("teeth", (0.7, 0.7, 0.68), 0.35); tongue = mat("tongue", (0.36, 0.3, 0.3), 0.5)
for o in objs:
    o.data.materials.clear()
    n = o.name.lower()
    o.data.materials.append(dark if (("eye" in n or "high-poly" in n or "low-poly" in n) and "brow" not in n and "lash" not in n) else teeth if "teeth" in n else tongue if "tongue" in n else dark if ("brow" in n or "lash" in n) else clay)
    for m in [m for m in o.modifiers if m.type == "MASK"]: pass
# frame the head and shoulders
ws = [h.matrix_world @ v.co for v in h.data.vertices]
top = max(w.z for w in ws); height = top - min(w.z for w in ws)
head = [w for w in ws if w.z > top - 0.13 * height]
cx = sum(w.x for w in head) / len(head); fy = min(w.y for w in head)
span = float(job.get('span', 0.2)) * height; cz = top - span * float(job.get("centre", 0.5))

# head turns: a two-bone armature of our own (mux_body still, mux_head about a pivot in the neck), the neck's vertices
# weighted smoothly between them by height (performance_lib.neck_weight), on the body and every proxy (eyes, teeth,
# tongue, brows, lashes). Light next to MPFB's 160-bone default rig, and the shoulders stay where they are.
if job.get("head"):
    pz = top - PL.NECK_PIVOT * height
    band = [w for w in ws if abs(w.z - pz) < 0.01 * height] or [w for w in ws if abs(w.z - pz) < 0.03 * height] or head
    px = sum(w.x for w in band) / len(band); py = sum(w.y for w in band) / len(band)
    arm = bpy.data.armatures.new("mux_neck"); ao = bpy.data.objects.new("mux_neck", arm)
    scn.collection.objects.link(ao); bpy.context.view_layer.objects.active = ao
    bpy.ops.object.mode_set(mode="EDIT")
    b0 = arm.edit_bones.new("mux_body"); b0.head = (px, py, pz - 0.3); b0.tail = (px, py, pz)
    b1 = arm.edit_bones.new("mux_head"); b1.head = (px, py, pz); b1.tail = (px, py, pz + 0.2)
    bpy.ops.object.mode_set(mode="OBJECT")
    for o in objs:
        gh = o.vertex_groups.new(name="mux_head"); gb = o.vertex_groups.new(name="mux_body"); mw = o.matrix_world
        for v in o.data.vertices:
            wgt = PL.neck_weight((mw @ v.co).z, top, height)
            if wgt > 0: gh.add([v.index], wgt, "REPLACE")
            if wgt < 1: gb.add([v.index], 1 - wgt, "REPLACE")
        m = o.modifiers.new("mux_neck", "ARMATURE"); m.object = ao
        try: o.modifiers.move(len(o.modifiers) - 1, 0)
        except Exception as e: say("armature first failed", o.name, repr(e)[:120])
    pb = ao.pose.bones["mux_head"]; pb.rotation_mode = "QUATERNION"
    B = ao.data.bones["mux_head"].matrix_local.to_3x3(); Bi = B.inverted()
    for f, (yaw, pitch, roll) in sorted(((int(k), v) for k, v in job["head"].items())):
        pb.rotation_quaternion = (Bi @ Matrix(PL.head_matrix(yaw, pitch, roll)) @ B).to_quaternion()
        pb.keyframe_insert("rotation_quaternion", frame=f)
    say("head", len(job["head"]), "frames keyed, pivot", round(px, 3), round(py, 3), round(pz, 3))
W, H = [int(x) for x in job.get("size", "768x1344").split("x")]
cam = bpy.data.cameras.new("cam"); cam.lens = 85; cam.sensor_fit = "VERTICAL"; cam.sensor_height = 24
dist = (span / 2) / math.tan(math.atan(12 / 85))
co = bpy.data.objects.new("cam", cam); scn.collection.objects.link(co)
co.location = (cx, fy - dist, cz); co.rotation_euler = (math.radians(90), 0, 0); scn.camera = co
def light(name, energy, loc, size=0.6):
    l = bpy.data.lights.new(name, "AREA"); l.energy = energy; l.size = size
    lo = bpy.data.objects.new(name, l); scn.collection.objects.link(lo); lo.location = loc
    d = Vector((cx, fy, cz)) - lo.location; lo.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
light("key", 14, (cx - 0.6, fy - 0.9, cz + 0.5)); light("fill", 4, (cx + 0.8, fy - 0.8, cz)); light("rim", 8, (cx + 0.2, fy + 0.6, cz + 0.6))
w = scn.world or bpy.data.worlds.new("w"); scn.world = w; w.use_nodes = True
w.node_tree.nodes["Background"].inputs[0].default_value = (0.045, 0.05, 0.06, 1)
scn.render.resolution_x, scn.render.resolution_y = W, H
for eng in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT", "CYCLES"):
    try: scn.render.engine = eng; break
    except Exception: continue
if scn.render.engine != "CYCLES" and job.get("samples"):
    try: scn.eevee.taa_render_samples = int(job["samples"])
    except Exception as e: say("samples failed", repr(e)[:120])
if scn.render.engine == "CYCLES":
    scn.cycles.samples = 24; scn.cycles.use_denoising = True
    try: bpy.context.preferences.addons["cycles"].preferences.compute_device_type = "METAL"; scn.cycles.device = "GPU"
    except Exception: pass
for vt in ("AgX", "Filmic", "Standard"):
    try: scn.view_settings.view_transform = vt; break
    except Exception: continue
out = job["out"]; os.makedirs(out, exist_ok=True)
scn.render.filepath = os.path.join(out, "f_"); scn.render.image_settings.file_format = "PNG"
say("render", scn.render.engine, f"{W}x{H}", scn.frame_end, "frames")
# one line a frame, for the scene server's progress
bpy.app.handlers.render_write.append(lambda s, *_: say("frame", s.frame_current, s.frame_end))
bpy.ops.render.render(animation=True)
if job.get("blend", True): bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "performer.blend"))
say("done", len(glob.glob(os.path.join(out, "f_*.png"))), "frames")
