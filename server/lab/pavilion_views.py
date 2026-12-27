# Photos of Thread's pavilion from inside, for PolyLayout's test (deploy/lab-polylayout.sh --test): the living room and
# the bathroom, each from several held-camera positions that see every corner from at least two places (PolyLayout fixes
# a wall's depth by parallax between photos; a corner seen once can slide along its ray). The set is Thread's own
# (server/rig/pavilion_scene.py: its geometry and the bible's materials, golden hour); the bathroom has no window, so a
# ceiling lamp lights it. Each room's inside size is measured here by casting rays at the set's own mesh, so the test
# compares PolyLayout with the set as built, not with a number from memory.
#   Blender -b -noaudio --python pavilion_views.py -- OUT_DIR [samples]
# → OUT_DIR/view-NN.png and OUT_DIR/views.json {rooms: [[photo…]…], truth: [{name, width_m, depth_m, height_m}],
#   cameras: [{photo, room, K, cam2world (OpenCV, Blender world, metres)}]}
import bpy, json, math, os, sys
from mathutils import Vector

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "rig"))
import pavilion_scene as PS  # noqa: E402

argv = sys.argv[sys.argv.index("--") + 1:]
OUT = argv[0]
SAMPLES = int(argv[1]) if len(argv) > 1 else 48
W, H, LENS = 960, 640, 20.0
EYE = 1.45
os.makedirs(OUT, exist_ok=True)

for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
sc = bpy.context.scene
built = PS.build(look="shaded", ground=True)
PS.sky(built["root"].matrix_world)
bpy.context.view_layer.update()
dg = bpy.context.evaluated_depsgraph_get()
F = PS.FLOOR


def cast(p, d, far=20.0):
    hit, loc, *_ = sc.ray_cast(dg, Vector(p), Vector(d).normalized(), distance=far)
    return (loc - Vector(p)).length if hit else None


def extents(c):
    """The inside of the room around point c: (x0, x1, y0, y1, floor, ceiling), the median of a few rays each way."""
    out = []
    for ax in range(3):
        for sgn in (-1, 1):
            ds = []
            for off in (-0.4, 0.0, 0.4):
                for h in (0.9, 1.6):
                    p = list(c)
                    if ax != 2:
                        p[2] = F + h
                        p[1 - ax] += off
                    else:
                        p[0] += off
                    d = [0.0, 0.0, 0.0]
                    d[ax] = sgn
                    r = cast(p, d)
                    if r is not None:
                        ds.append(p[ax] + sgn * r)
            ds.sort()
            out.append(ds[len(ds) // 2] if ds else None)
    return out


living_c = ((PS.INSIDE[0][0] + PS.INSIDE[0][1]) / 2, 0.0, F + 1.4)
lv = extents(living_c)
END = 12.0 / 2 - 0.15                    # the end walls' inner faces (a 12 m house, 0.15 m walls)
left = lv[0] - (-END) > END - lv[1]     # the bathroom is past the living room's shorter end
bath_c = ((lv[0] - 0.15 - END) / 2 if left else (lv[1] + 0.15 + END) / 2, 0.0, F + 1.4)
bt = extents(bath_c)
if None in lv or None in bt:
    raise SystemExit(f"a ray left the room: living {lv}, bath {bt}")
print("MUX extents living", [round(v, 3) if v is not None else None for v in lv], "bath", [round(v, 3) if v is not None else None for v in bt], flush=True)

# the bathroom has no window: a lamp under its ceiling
lamp = bpy.data.lights.new("bath-lamp", "AREA")
lamp.energy = 120.0
lamp.size = 0.6
lo = bpy.data.objects.new("bath-lamp", lamp)
sc.collection.objects.link(lo)
lo.location = ((bt[0] + bt[1]) / 2, (bt[2] + bt[3]) / 2, bt[5] - 0.05)


def plan(ext, inset, corners_per_cam):
    """Positions inset from each wall; each aims at the two corners farthest from it, so every corner is seen twice."""
    x0, x1, y0, y1, fl, ce = ext
    cs = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    ix, iy = min(inset, (x1 - x0) / 3), min(inset, (y1 - y0) / 3)
    ps = [(x0 + ix, y0 + iy), (x1 - ix, y0 + iy), (x1 - ix, y1 - iy), (x0 + ix, y1 - iy)]
    shots = []
    for k, p in enumerate(ps):
        far = sorted(cs, key=lambda c: -math.dist(c, p))[:corners_per_cam]
        for c in far:
            shots.append(((p[0], p[1], fl + EYE), (c[0], c[1], fl + 1.2)))
    return shots


def look_at(cam, p, t):
    cam.location = Vector(p)
    cam.rotation_mode = "QUATERNION"
    cam.rotation_quaternion = (Vector(t) - Vector(p)).to_track_quat("-Z", "Y")


cd = bpy.data.cameras.new("cam")
cd.lens = LENS
cd.sensor_fit = "HORIZONTAL"
cd.sensor_width = 36.0
co = bpy.data.objects.new("cam", cd)
sc.collection.objects.link(co)
sc.camera = co
r = sc.render
r.engine = "CYCLES"
sc.cycles.samples = SAMPLES
sc.cycles.use_denoising = True
sc.cycles.max_bounces = 6
try:
    cp = bpy.context.preferences.addons["cycles"].preferences
    cp.compute_device_type = "METAL"
    cp.get_devices()
    for d in cp.devices:
        d.use = True
    sc.cycles.device = "GPU"
except Exception as e:  # noqa: BLE001
    print("MUX gpu not used", type(e).__name__, flush=True)
r.resolution_x, r.resolution_y, r.resolution_percentage = W, H, 100
r.image_settings.file_format = "PNG"
try:
    sc.view_settings.view_transform = "AgX"
except TypeError:
    pass
sc.view_settings.exposure = 0.0

shots = [("living", s) for s in plan(lv, 1.2, 2)] + [("bath", s) for s in plan(bt, 0.45, 2)]
fx = LENS / 36.0 * W
K = [[fx, 0.0, (W - 1) / 2], [0.0, fx, (H - 1) / 2], [0.0, 0.0, 1.0]]
cams, rooms = [], {"living": [], "bath": []}
for i, (room, (p, t)) in enumerate(shots):
    look_at(co, p, t)
    bpy.context.view_layer.update()
    r.filepath = os.path.join(OUT, f"view-{i:02d}.png")
    bpy.ops.render.render(write_still=True)
    m = co.matrix_world.copy()
    c2w = [[m[0][0], -m[0][1], -m[0][2], m[0][3]], [m[1][0], -m[1][1], -m[1][2], m[1][3]],
           [m[2][0], -m[2][1], -m[2][2], m[2][3]], [0.0, 0.0, 0.0, 1.0]]          # Blender camera (y up, -z) → OpenCV
    cams.append({"photo": i, "room": room, "K": K, "cam2world": c2w})
    rooms[room].append(i)
    print(f"MUX view {i} {room}", flush=True)


def truth(name, e):
    return {"name": name, "width_m": round(e[1] - e[0], 3), "depth_m": round(e[3] - e[2], 3), "height_m": round(e[5] - e[4], 3)}


json.dump({"rooms": [rooms["living"], rooms["bath"]], "truth": [truth("living", lv), truth("bath", bt)], "cameras": cams,
           "lens_mm": LENS, "size": [W, H]}, open(os.path.join(OUT, "views.json"), "w"), indent=1)
print("MUX truth " + json.dumps([truth("living", lv), truth("bath", bt)]), flush=True)
