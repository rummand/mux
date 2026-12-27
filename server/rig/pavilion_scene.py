# Thread's pavilion in Blender for the motion renders (owner, 2026-12-27: "how do we get the videos to be like the real
# world, and you to respect the interior of the house?"). The set is Thread's own geometry, not a stand-in:
# fixtures/pavilion.json is the house generator's mesh (houseSheet.ts modernHouse 12 m, two panes down the long glass,
# version 3) and the room's pieces (the kit's and the built ones, pavilion.ts), exported by pavilion_export.ts from
# Thread's own code; every surface takes the bible's material (PAVILION.md). Two looks: "shaded" (the bible's
# materials) and "paper" (the same light on white card). The cameras are Thread's (elin-runway.pw.ts: the inside camera
# A of the made-real still, the window and meadow cameras), golden hour from Thread's sun (azimuth 40, elevation 10).
#
# Frames: the json is Thread's house frame (y up, the long glass faces -z, floor at y 0.30); Blender's house frame is
# (x, -z, y). `root` (a 4x4) puts the house frame in the world, so a take walking along -y can be stood on a line in the
# room; every object, the cameras and the sun go through it.
import bpy, json, math, os, random
from mathutils import Matrix, Vector

HERE = os.path.dirname(os.path.abspath(__file__))
JSON = os.path.join(HERE, "fixtures", "pavilion.json")
FLOOR = 0.30
SENSOR = (36.0, 24.0)
# Thread's views (elin-runway.pw.ts `views`, house frame): position, target, focal length (mm) on a 36 x 24 sensor, a
# 16:9 frame. "inside" is camera A, the made-real still 1 (j5-still-1) and its plate.
CAMERAS = {
    "inside": ((5.5, FLOOR + 1.4, -0.85), (-3.0, FLOOR + 1.05, -0.55), 24.0),
    "window": ((1.4, FLOOR + 1.5, -0.9), (3.8, FLOOR + 1.45, -1.2), 85.0),
    "meadow": ((4.6, 0.95, -8.0), (1.2, 1.2, -3.4), 50.0),
    "hero": ((-9.5, 1.1, -12.5), (0.6, 1.45, 0.0), 35.0),
}
SUN = (40.0, 10.0)            # Thread's JOURNEY_SKY: azimuth (clockwise from the set's -z), elevation, degrees
PAPER = (0.80, 0.785, 0.75)   # white card under golden light


def tb(p):
    """Thread's house frame -> Blender's house frame."""
    return Vector((p[0], -p[2], p[1]))


def frame_mm(w, h):
    """The part of the 36 x 24 sensor a w x h picture uses (scene_lib.frame_mm, Thread's frameMm)."""
    sw, sh = SENSOR
    a = w / h
    return (sh * a, sh) if sw / sh >= a else (sw, sw / a)


def sun_toward(az=SUN[0], el=SUN[1]):
    """Toward the sun in Blender's house frame (Thread's lightDirection, as render_scene.py points its sun)."""
    a, e = math.radians(az), math.radians(el)
    return Vector((math.sin(a) * math.cos(e), math.cos(a) * math.cos(e), math.sin(e)))


def hexrgb(h):
    h = h.lstrip("#")
    srgb = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    return tuple(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in srgb)


# --- materials -------------------------------------------------------------------------------------------------------
class NT:
    def __init__(self, name):
        self.m = bpy.data.materials.new(name); self.m.use_nodes = True
        self.t = self.m.node_tree; self.n = self.t.nodes
        self.b = self.n["Principled BSDF"]; self.out = self.n["Material Output"]

    def node(self, kind, **kw):
        x = self.n.new(kind)
        for k, v in kw.items():
            if k in x.inputs: x.inputs[k].default_value = v
            else: setattr(x, k, v)
        return x

    def link(self, a, b): self.t.links.new(a, b)

    def math(self, op, a, b=None):
        x = self.node("ShaderNodeMath", operation=op)
        for i, v in enumerate((a, b)):
            if v is None: continue
            if isinstance(v, (int, float)): x.inputs[i].default_value = v
            else: self.link(v, x.inputs[i])
        return x.outputs[0]

    def set(self, name, v):
        if name in self.b.inputs: self.b.inputs[name].default_value = v


def _coords(t):
    tc = t.node("ShaderNodeTexCoord"); sep = t.node("ShaderNodeSeparateXYZ"); t.link(tc.outputs["Object"], sep.inputs[0])
    return tc, sep


def _bump(t, height, strength):
    bm = t.node("ShaderNodeBump", Strength=strength); t.link(height, bm.inputs["Height"]); t.link(bm.outputs[0], t.b.inputs["Normal"])


def boards(name, base, rough, across="xy", width=0.16, stagger=2.4, contrast=0.16):
    """Oak boards: each board its own shade (white noise on its index), fine grain along it, a dark seam between."""
    t = NT(name); tc, sep = _coords(t)
    if across == "xy":       # walls: vertical boards, their index from x + y (a wall along x or one along y)
        u = t.math("ADD", sep.outputs[0], sep.outputs[1]); v = sep.outputs[2]
    else:                    # floor and ceiling: boards along x, their index from y, ends staggered
        u = sep.outputs[1]; v = sep.outputs[0]
    k = t.math("FLOOR", t.math("DIVIDE", u, width))
    seg = t.math("FLOOR", t.math("DIVIDE", t.math("ADD", v, t.math("MULTIPLY", k, 0.61)), stagger))
    idx = t.math("ADD", k, t.math("MULTIPLY", seg, 17.0))
    wn = t.node("ShaderNodeTexWhiteNoise", noise_dimensions="1D"); t.link(idx, wn.inputs["W"])
    shade = t.math("ADD", t.math("MULTIPLY", wn.outputs["Value"], contrast), 1.0 - contrast / 2)
    # grain: noise stretched along the board
    comb = t.node("ShaderNodeCombineXYZ")
    t.link(t.math("MULTIPLY", u, 90.0), comb.inputs[0]); t.link(t.math("MULTIPLY", v, 4.0), comb.inputs[1]); t.link(idx, comb.inputs[2])
    gr = t.node("ShaderNodeTexNoise", **{"Scale": 1.0, "Detail": 6.0, "Roughness": 0.6}); t.link(comb.outputs[0], gr.inputs["Vector"])
    grain = t.math("ADD", t.math("MULTIPLY", gr.outputs["Fac"], 0.22), 0.89)
    seam = t.math("GREATER_THAN", t.math("FRACT", t.math("DIVIDE", u, width)), 0.985)
    val = t.math("MULTIPLY", t.math("MULTIPLY", shade, grain), t.math("SUBTRACT", 1.0, t.math("MULTIPLY", seam, 0.45)))
    mix = t.node("ShaderNodeMix", data_type="RGBA", blend_type="MULTIPLY")
    mix.inputs[0].default_value = 1.0; mix.inputs[6].default_value = (*base, 1)
    cv = t.node("ShaderNodeCombineColor"); [t.link(val, cv.inputs[i]) for i in range(3)]
    t.link(cv.outputs[0], mix.inputs[7]); t.link(mix.outputs[2], t.b.inputs["Base Color"])
    t.set("Roughness", rough)
    _bump(t, t.math("ADD", t.math("MULTIPLY", gr.outputs["Fac"], 0.3), t.math("MULTIPLY", seam, -1.0)), 0.08)
    return t.m


def plain(name, base, rough, metal=0.0):
    t = NT(name); t.set("Base Color", (*base, 1)); t.set("Roughness", rough); t.set("Metallic", metal); return t.m


def textile(name, base, rough, scale, depth, sheen=0.5, translucent=0.0):
    """Wool, bouclé, a woven rug: a soft colour with a small-scale bump (and light through it for linen)."""
    t = NT(name); t.set("Base Color", (*base, 1)); t.set("Roughness", rough)
    t.set("Sheen Weight", sheen); t.set("Sheen Roughness", 0.6)
    if translucent:
        t.set("Transmission Weight", translucent); t.set("Thin Film Thickness", 0.0)
    tc = t.node("ShaderNodeTexCoord")
    vo = t.node("ShaderNodeTexVoronoi", **{"Scale": scale}); t.link(tc.outputs["Object"], vo.inputs["Vector"])
    nz = t.node("ShaderNodeTexNoise", **{"Scale": scale * 0.3, "Detail": 4.0}); t.link(tc.outputs["Object"], nz.inputs["Vector"])
    _bump(t, t.math("ADD", vo.outputs["Distance"], t.math("MULTIPLY", nz.outputs["Fac"], 0.5)), depth)
    return t.m


def stone(name, base, rough):
    """Honed travertine: a pale stone, banded, with pits."""
    t = NT(name); tc = t.node("ShaderNodeTexCoord")
    nz = t.node("ShaderNodeTexNoise", **{"Scale": 3.0, "Detail": 8.0, "Distortion": 0.4}); t.link(tc.outputs["Object"], nz.inputs["Vector"])
    vo = t.node("ShaderNodeTexVoronoi", **{"Scale": 28.0}); t.link(tc.outputs["Object"], vo.inputs["Vector"])
    pit = t.math("LESS_THAN", vo.outputs["Distance"], 0.12)
    val = t.math("SUBTRACT", t.math("ADD", t.math("MULTIPLY", nz.outputs["Fac"], 0.18), 0.91), t.math("MULTIPLY", pit, 0.25))
    mix = t.node("ShaderNodeMix", data_type="RGBA", blend_type="MULTIPLY"); mix.inputs[0].default_value = 1.0
    mix.inputs[6].default_value = (*base, 1)
    cv = t.node("ShaderNodeCombineColor"); [t.link(val, cv.inputs[i]) for i in range(3)]
    t.link(cv.outputs[0], mix.inputs[7]); t.link(mix.outputs[2], t.b.inputs["Base Color"])
    t.set("Roughness", rough); _bump(t, t.math("MULTIPLY", pit, -1.0), 0.25)
    return t.m


def glass(name):
    """Clear glass: the sun's shadow rays pass (a transparent shadow), the camera sees a little reflection."""
    t = NT(name); n, L = t.n, t.link
    n.remove(t.b)
    lp = t.node("ShaderNodeLightPath"); tr = t.node("ShaderNodeBsdfTransparent")
    gl = t.node("ShaderNodeBsdfGlossy", **{"Roughness": 0.02})
    fr = t.node("ShaderNodeFresnel", IOR=1.5)
    mx = t.node("ShaderNodeMixShader"); L(t.math("MULTIPLY", fr.outputs[0], 0.6), mx.inputs[0]); L(tr.outputs[0], mx.inputs[1]); L(gl.outputs[0], mx.inputs[2])
    sh = t.node("ShaderNodeMixShader"); L(lp.outputs["Is Shadow Ray"], sh.inputs[0]); L(mx.outputs[0], sh.inputs[1]); L(tr.outputs[0], sh.inputs[2])
    L(sh.outputs[0], t.out.inputs["Surface"])
    return t.m


def emission(name, rgb, strength):
    t = NT(name); t.set("Base Color", (*rgb, 1)); t.set("Emission Color", (*rgb, 1)); t.set("Emission Strength", strength); return t.m


def paper(name="paper"):
    """White card: matte, a faint fibre."""
    return textile(name, PAPER, 0.92, 220.0, 0.02, sheen=0.0)


CORTEN = (0.13, 0.03, 0.008)


def material_for(slot, spec, look, cache):
    """A part's slot -> its material in this look."""
    key = (slot.split("~")[0], (spec or {}).get("name"))
    if key in cache: return cache[key]
    s = key[0]; name = (spec or {}).get("name", s)
    base = hexrgb(spec["base"]) if spec and spec.get("base") else (0.5, 0.5, 0.5)
    rough = float((spec or {}).get("roughness", 0.6))
    if s == "glazing": m = glass("glass")
    elif look == "paper":
        m = cache.get("_paper") or paper()
        cache["_paper"] = m
        if s in ("frame", "gutter"): m = cache.setdefault("_paper_dark", plain("paper dark", (0.32, 0.31, 0.3), 0.8))
        if s == "lamp": m = emission("lamp", (1.0, 0.85, 0.7), 2.0)
    elif s in ("cladding", "trim"): m = plain("corten", CORTEN, 0.82, 0.25)
    elif s in ("rust", "patina"): m = plain("corten " + s, (0.2, 0.06, 0.015) if s == "rust" else (0.05, 0.015, 0.004), 0.85, 0.2)
    elif s == "lining": m = boards("oak walls", base, rough, "xy", 0.15)
    elif s == "soffit": m = boards("oak ceiling", base, rough, "x", 0.15)
    elif s == "floor": m = boards("oak floor", base, 0.42, "x", 0.19, 2.2, 0.2)
    elif s == "door": m = boards("oak door", base, rough, "xy", 0.9, 9.0, 0.04)
    elif s == "lamp": m = emission("lamp", (1.0, 0.85, 0.7), 2.0)
    elif s == "glass" or name == "Opal glass": m = textile("opal glass", base, 0.35, 10.0, 0.0, sheen=0.0, translucent=0.4)
    elif name == "Cream boucle": m = textile("boucle", base, 1.0, 260.0, 0.35, sheen=0.8)
    elif name == "Cream wool": m = textile("wool", base, 0.95, 160.0, 0.2, sheen=0.6)
    elif name == "Oatmeal wool": m = textile("rug", base, 0.98, 120.0, 0.3, sheen=0.4)
    elif name == "Linen": m = textile("linen", base, 0.9, 60.0, 0.05, sheen=0.3, translucent=0.55)
    elif name == "Travertine": m = stone("travertine", base, rough)
    elif name in ("Light oak", "Oak stem"): m = boards("oak", base, rough, "xy", 0.6, 9.0, 0.06)
    else: m = plain(name, base, rough, float((spec or {}).get("metal", 0.0)))
    cache[key] = m
    return m


# --- the set ---------------------------------------------------------------------------------------------------------
def build(root=None, look="shaded", path=JSON, ground=True):
    """The pavilion, its room and the ground in the scene: {objects, root, info}. root: house frame -> world (4x4)."""
    data = json.load(open(path))
    root = root or Matrix.Identity(4)
    emp = bpy.data.objects.new("pavilion", None); bpy.context.scene.collection.objects.link(emp); emp.matrix_world = root
    cache, objs = {}, []
    for part in data["parts"]:
        P = part["pos"]
        verts = [tuple(tb(P[i:i + 3])) for i in range(0, len(P), 3)]
        faces, mats = [], []
        for g in part["groups"]:
            m = material_for(g["slot"], g["mat"], look, cache)
            if m.name not in [x.name for x in mats]: mats.append(m)
            mi = [x.name for x in mats].index(m.name)
            tr = g["tris"]
            for i in range(0, len(tr), 3):
                faces.append(((tr[i], tr[i + 1], tr[i + 2]), mi))   # (x, -z, y) is a rotation: the winding holds
        me = bpy.data.meshes.new(part["name"])
        me.from_pydata(verts, [], [f for f, _ in faces]); me.update()
        for m in mats: me.materials.append(m)
        for p, (_, mi) in zip(me.polygons, faces): p.material_index = mi
        rounded = part["name"].startswith(("sofa", "chair", "table", "curtain")) or part["name"] in ("floor-lamp", "potted-tree", "plant-pot")
        for p in me.polygons: p.use_smooth = rounded
        o = bpy.data.objects.new("pav_" + part["name"], me); bpy.context.scene.collection.objects.link(o)
        o.parent = emp
        if rounded and part["name"].startswith(("sofa", "chair", "curtain")):
            bv = o.modifiers.new("Bevel", "BEVEL"); bv.width = 0.03 if part["name"].startswith("curtain") else 0.06
            bv.segments = 4; bv.limit_method = "ANGLE"
        objs.append(o)
    if ground:   # the meadow round the house: golden grass as a ground with a fine, uneven colour
        me = bpy.data.meshes.new("ground")
        S = 120.0
        me.from_pydata([(-S, -S, 0), (S, -S, 0), (S, S, 0), (-S, S, 0)], [], [(0, 1, 2, 3)]); me.update()
        if look == "paper": me.materials.append(cache.get("_paper") or paper())
        else: me.materials.append(textile("meadow", (0.42, 0.30, 0.12), 0.95, 40.0, 0.6, sheen=0.7))
        g = bpy.data.objects.new("pav_ground", me); bpy.context.scene.collection.objects.link(g); g.parent = emp
        objs.append(g)
    return {"objects": objs, "root": emp, "params": data["params"], "meta": data.get("meta")}


def camera(name, cam, root, w, h):
    """Thread's camera `name` on a Blender camera object, through root: its place, aim and lens (sensor as scene-render)."""
    pos, target, f = CAMERAS[name]
    p, t = root @ tb(pos), root @ tb(target)
    cam.location = p
    cam.rotation_mode = "QUATERNION"
    cam.rotation_quaternion = (t - p).to_track_quat("-Z", "Y")
    fw, fh = frame_mm(w, h)
    cam.data.lens = f; cam.data.sensor_fit = "VERTICAL"; cam.data.sensor_height = fh; cam.data.sensor_width = fw
    return p, t, f


def sky(root, look="shaded", strength=1.0):
    """Golden hour: the physical sky and a sun lamp along Thread's light direction (as render_scene.py), turned by root."""
    sc = bpy.context.scene
    w = sc.world or bpy.data.worlds.new("w"); sc.world = w; w.use_nodes = True
    nt = w.node_tree; bg = nt.nodes["Background"]
    for n in list(nt.nodes):
        if n.type == "TEX_SKY": nt.nodes.remove(n)
    toward = (root.to_3x3() @ sun_toward()).normalized()
    az = math.degrees(math.atan2(toward.x, toward.y))
    sk = nt.nodes.new("ShaderNodeTexSky")
    for kind in ("MULTIPLE_SCATTERING", "NISHITA"):
        try: sk.sky_type = kind; break
        except TypeError: continue
    sk.sun_elevation = math.radians(SUN[1]); sk.sun_rotation = math.radians(az)
    for k, v in (("altitude", 50.0), ("air_density", 1.0), ("aerosol_density", 1.6), ("sun_disc", False)):
        try: setattr(sk, k, v)
        except (AttributeError, TypeError): pass
    nt.links.new(sk.outputs[0], bg.inputs["Color"]); bg.inputs["Strength"].default_value = strength
    sl = bpy.data.lights.new("sun", "SUN")
    m = 1.0 / max(0.04, math.sin(math.radians(max(SUN[1], 0.5))))
    sl.energy = 6.0 * math.exp(-0.12 * m)
    warm = max(0.0, min(1.0, (12.0 - SUN[1]) / 12.0))
    sl.color = (1.0, 0.95 - 0.28 * warm, 0.88 - 0.5 * warm); sl.angle = math.radians(0.54)
    so = bpy.data.objects.new("sun", sl); sc.collection.objects.link(so)
    so.rotation_mode = "QUATERNION"; so.rotation_quaternion = toward.to_track_quat("Z", "Y")
    return so, toward, az


def root_for(start, end, line_z=-0.9, end_x=2.0):
    """The house frame in the world for a take that walks from `start` to `end` (world xy, toward -y): her line runs
    along the house's x (toward camera A, which looks down the room from the glass end) at Thread z = line_z, and she
    ends at house x = end_x. House x -> world -y, Thread z -> world -x (Blender house y = -z -> world x); floor at 0."""
    xm = (start[0] + end[0]) / 2
    R = Matrix.Rotation(math.radians(-90), 4, "Z")
    # world = R @ (x, -z, y) + T: x = end_x lands on end[1], -line_z lands on xm, the floor (y 0.30) on 0
    T = Vector((xm + line_z, end[1] + end_x, -FLOOR))
    return Matrix.Translation(T) @ R


def drift(n, fps, seed, deg=0.12, roll=0.06, mm=4.0):
    """A held camera's small wander, seeded: per frame (pan, tilt, roll degrees; dx, dy, dz metres). Two octaves of smooth
    value noise, under 0.2 degrees, so the room moves a couple of pixels and a plate can follow it."""
    rnd = random.Random(seed)
    def chan(period_s, amp):
        k = [rnd.uniform(-1, 1) for _ in range(int(n / fps / period_s) + 4)]
        out = []
        for f in range(n):
            u = f / fps / period_s; i = int(u); s = u - i; s = s * s * (3 - 2 * s)
            out.append(amp * (k[i] * (1 - s) + k[i + 1] * s))
        return out
    pan = [a + b for a, b in zip(chan(2.3, deg), chan(0.7, deg * 0.3))]
    tilt = [a + b for a, b in zip(chan(2.9, deg * 0.8), chan(0.8, deg * 0.25))]
    rl = chan(3.1, roll)
    pos = [chan(2.6, mm / 1000) for _ in range(3)]
    return [(pan[f], tilt[f], rl[f], pos[0][f], pos[1][f], pos[2][f]) for f in range(n)]


SEAT_TOP = 0.42                 # the built sofa's seat (pavilion.ts BUILT sofaseat: 0.42 high on the floor)
SEAT = (1.9, 0.83)              # where she sits (Thread x, z): left of the travertine table, which stands 2.5 cm off
                                # the seat's front at x 2.6; hips 0.33 m behind the oval seat's front edge there
INSIDE = ((-3.6, 5.75), (-1.38, 1.38), (FLOOR + 0.15, FLOOR + 2.6))   # the living room, Blender house frame, a margin in


def root_seat(seat=SEAT, yaw=180.0):
    """The house frame in the world for a shot built about her hips at (0, 0) facing -y (film_lib's sit origin): her hips
    on the sofa at `seat`, facing the glass (Thread -z, Blender house +y): house -> world turned by yaw about z."""
    R = Matrix.Rotation(math.radians(yaw), 4, "Z")
    hb = R @ tb((seat[0], FLOOR, seat[1]))
    return Matrix.Translation(Vector((-hb.x, -hb.y, -FLOOR))) @ R


def keep_inside(loc, look, lens, root, box=INSIDE):
    """A camera key (world loc, look point, lens) moved along its line of sight until it stands inside the room, the lens
    shortened by the same ratio so the subject keeps her size: the haul's cameras were set for a deeper room."""
    inv = root.inverted()
    p, t = inv @ Vector(loc), inv @ Vector(look)
    d = t - p
    k = 0.0
    for ax, (lo, hi) in enumerate(box):
        for lim in (lo, hi):
            if (p[ax] < lo and lim == lo) or (p[ax] > hi and lim == hi):
                if abs(d[ax]) > 1e-6:
                    k = max(k, (lim - p[ax]) / d[ax])
    if k <= 0: return tuple(loc), lens, False
    k = min(k, 0.85)
    q = p + d * k
    return tuple(root @ q), lens * (1 - k) * 0.88, True   # and a little wider: headroom a deeper room gave
