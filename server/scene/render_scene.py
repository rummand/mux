"""Inside Blender: dress a Thread set (GLB) with real materials, a ground, a sky and plants, and render it with Cycles.

Run by scene_server.py, one Blender per job:
    Blender -b --factory-startup --python server/scene/render_scene.py -- job.json
job.json (scene_lib.job_spec): the cameras, sky and dressing already in Blender's terms; the GLB is `set.glb` beside it.
Writes into job["out"]: colour-<i>.png (8-bit sRGB), depth-<i>.png (16-bit Z in mm), stats.json. Prints lines that
start with "MUX " for the server (stage, camera, done); Cycles' own "Sample n/m" lines give the progress within a pass.

The dressing, the material library and what is proven: docs/scene-render.md. In short: every material slot → a PBR
material (materials.py), textures from CC0 Poly Haven sets when they are on this Mac (box-projected in metres, so no
UVs are needed), procedural otherwise; a ground to the horizon; a physical sky (Blender's multiple-scattering model)
with the sun where Thread puts it, or an HDRI for overcast and night; warm light inside houses at dusk; CC0 trees and
shrubs scattered where the ground is open; Cycles on the Metal GPU, AgX. Depth is a second pass with every surface
replaced by its distance along the camera's axis (Camera Data's View Z Depth), one sample at each pixel's centre.
"""
import bpy, json, math, os, random, sys, time

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import materials as M  # noqa: E402
import scene_lib as L  # noqa: E402

import numpy as np  # Blender ships numpy  # noqa: E402

T0 = time.time()


def say(*a):
    print("MUX", *a, flush=True)


def args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    return json.load(open(argv[0]))


JOB = args()
OUT = JOB["out"]
ASSET_DIR = JOB.get("assets") or ""
try:
    ASSETS = json.load(open(os.path.join(ASSET_DIR, "index.json"))) if ASSET_DIR else {}
except (OSError, ValueError):
    ASSETS = {}
LOOK = (JOB["dress"].get("look") or "").lower()
FINAL = JOB["quality"] == "final"
PRESET = JOB["sky"]["preset"]
rng = random.Random(JOB.get("seed", 0))


def has_word(*ws):
    return any(w in LOOK for w in ws)


WET = has_word("wet", "rain")
MIST = has_word("mist", "fog", "haze", "hazy", "misty", "foggy")
AUTUMN = has_word("autumn", "fall foliage")
SNOW = has_word("snow")
DRY = has_word("dry", "parched", "autumn", "drought")
LIGHTS_ON = (PRESET in ("golden", "dusk", "night") or has_word("lights on", "lit")) and not has_word("lights off", "dark windows")

# ── Scene ────────────────────────────────────────────────────────────────────────────────────────────────────────

bpy.ops.wm.read_homefile(use_empty=True)
sc = bpy.context.scene
say("stage import")
bpy.ops.import_scene.gltf(filepath=os.path.join(os.path.dirname(os.path.abspath(sys.argv[-1])), "set.glb"))
GLB_OBJECTS = list(sc.objects)


def thread_info(ob):
    """The part an object belongs to: (node, {kind, name, words, material}) from the nearest extras.thread up the tree.
    Thread's export writes extras.thread as {kind, name, words, material?}; its older one wrote thread: "part" with kind
    beside it. Both read."""
    x = ob
    while x is not None:
        t = x.get("thread") if hasattr(x, "get") else None
        if t is not None:
            try:
                t = t.to_dict()
            except AttributeError:
                pass
            if isinstance(t, dict):
                return x, t
            if isinstance(t, str):
                info = {"role": t}
                for k in ("kind", "name", "words", "material", "slots", "id"):
                    v = x.get(k)
                    if v is not None:
                        try:
                            v = v.to_dict()
                        except AttributeError:
                            pass
                        info[k] = v
                return x, info
        x = x.parent
    return None, {}


# Thread's own viewport ground, cameras and sun go: the request's ground, cameras and sky stand in for them (the
# ground plate by its role or kind "ground", scene_lib.is_viewport_ground; a set's terrain and roads stay)
for ob in GLB_OBJECTS:
    node, info = thread_info(ob)
    if ob.type == "CAMERA" or (ob.type == "LIGHT" and ob.data.type == "SUN"):
        bpy.data.objects.remove(ob, do_unlink=True)
    elif JOB["dress"]["ground"] != "none" and L.is_viewport_ground(info, ob.name, ob.parent is not None):
        bpy.data.objects.remove(ob, do_unlink=True)
SET_MESHES = [o for o in sc.objects if o.type == "MESH"]
PRACTICALS = [o for o in sc.objects if o.type == "LIGHT"]
tri_count = 0
for o in SET_MESHES:
    o.data.calc_loop_triangles()
    tri_count += len(o.data.loop_triangles)
say(f"stat triangles {tri_count}")

# ── Materials ────────────────────────────────────────────────────────────────────────────────────────────────────

_textures = {}


def tex_image(path, non_color):
    key = (path, non_color)
    if key not in _textures:
        img = bpy.data.images.load(path, check_existing=True)
        img.colorspace_settings.name = "Non-Color" if non_color else "sRGB"
        _textures[key] = img
    return _textures[key]


class Tree:
    """A small helper over a material's node tree."""

    def __init__(self, mat):
        mat.use_nodes = True
        self.nt = mat.node_tree
        for n in list(self.nt.nodes):
            self.nt.nodes.remove(n)
        self.out = self.node("ShaderNodeOutputMaterial")
        self.out.target = "CYCLES"

    def node(self, kind, **props):
        n = self.nt.nodes.new(kind)
        for k, v in props.items():
            setattr(n, k, v)
        return n

    def link(self, a, b):
        self.nt.links.new(a, b)

    def val(self, v):
        n = self.node("ShaderNodeValue")
        n.outputs[0].default_value = v
        return n.outputs[0]

    def rgb(self, c):
        n = self.node("ShaderNodeRGB")
        n.outputs[0].default_value = (*c, 1.0)
        return n.outputs[0]

    def math(self, op, a, b=None, clamp=False):
        n = self.node("ShaderNodeMath", operation=op, use_clamp=clamp)
        for i, x in enumerate((a, b)):
            if x is None:
                continue
            if isinstance(x, (int, float)):
                n.inputs[i].default_value = x
            else:
                self.link(x, n.inputs[i])
        return n.outputs[0]

    def mix_rgb(self, fac, a, b, blend="MIX"):
        n = self.node("ShaderNodeMix", data_type="RGBA", blend_type=blend)
        for sock, x in ((n.inputs[0], fac), (n.inputs[6], a), (n.inputs[7], b)):
            if isinstance(x, (int, float)):
                sock.default_value = x
            elif isinstance(x, (tuple, list)):
                sock.default_value = (*x[:3], 1.0)
            else:
                self.link(x, sock)
        return n.outputs[2]

    def coords(self, scale_m=1.0):
        """Object coordinates in metres, divided by scale_m (a texture's size in metres)."""
        tc = self.node("ShaderNodeTexCoord")
        mp = self.node("ShaderNodeMapping")
        s = 1.0 / max(scale_m, 1e-4)
        mp.inputs["Scale"].default_value = (s, s, s)
        self.link(tc.outputs["Object"], mp.inputs["Vector"])
        return mp.outputs[0]

    def world_coords(self, scale_m=1.0):
        geo = self.node("ShaderNodeNewGeometry")
        mp = self.node("ShaderNodeMapping")
        s = 1.0 / max(scale_m, 1e-4)
        mp.inputs["Scale"].default_value = (s, s, s)
        self.link(geo.outputs["Position"], mp.inputs["Vector"])
        return mp.outputs[0]

    def noise(self, vec, scale, detail=6.0, rough=0.55):
        n = self.node("ShaderNodeTexNoise")
        n.inputs["Scale"].default_value = scale
        n.inputs["Detail"].default_value = detail
        n.inputs["Roughness"].default_value = rough
        self.link(vec, n.inputs["Vector"])
        return n.outputs["Fac"]

    def ramp(self, fac, stops):
        r = self.node("ShaderNodeValToRGB")
        cr = r.color_ramp
        cr.elements[0].position, cr.elements[0].color = stops[0][0], (*stops[0][1], 1)
        cr.elements[1].position, cr.elements[1].color = stops[-1][0], (*stops[-1][1], 1)
        for pos, col in stops[1:-1]:
            e = cr.elements.new(pos)
            e.color = (*col, 1)
        self.link(fac, r.inputs["Fac"])
        return r.outputs["Color"]


def shade(c, k):
    return [max(0.0, min(1.0, x * k)) for x in c]


def principled(t, spec):
    b = t.node("ShaderNodeBsdfPrincipled")
    b.inputs["Base Color"].default_value = (*spec["color"], 1)
    b.inputs["Roughness"].default_value = spec["roughness"]
    b.inputs["Metallic"].default_value = spec["metallic"]
    b.inputs["IOR"].default_value = spec["ior"]
    if spec["coat"]:
        b.inputs["Coat Weight"].default_value = spec["coat"]
        b.inputs["Coat Roughness"].default_value = 0.05
    if spec["sheen"]:
        b.inputs["Sheen Weight"].default_value = spec["sheen"]
    if spec["subsurface"]:
        b.inputs["Subsurface Weight"].default_value = spec["subsurface"]
        b.inputs["Subsurface Radius"].default_value = (0.2, 0.1, 0.05)
    if spec["aniso"]:
        b.inputs["Anisotropic"].default_value = spec["aniso"]
    return b


def texture_maps(t, spec):
    """The spec's CC0 texture set (diff, rough, disp), box-projected in metres: (colour, roughness, height) sockets, or None."""
    a = ASSETS.get(spec.get("texture") or "")
    if not a or not all(os.path.isfile(a.get(k, "")) for k in ("diff", "rough", "disp")):
        return None
    vec = t.coords(a.get("tile_m", spec["tile_m"]))
    outs = []
    for k, non_color in (("diff", False), ("rough", True), ("disp", True)):
        n = t.node("ShaderNodeTexImage", projection="BOX", projection_blend=0.25, interpolation="Linear")
        n.image = tex_image(a[k], non_color)
        t.link(vec, n.inputs["Vector"])
        outs.append(n.outputs["Color"])
    return outs


def pattern_maps(t, spec):
    """Procedural stand-ins for the texture sets: (colour, roughness factor, height), or Nones."""
    p = spec.get("pattern")
    c = spec["color"]
    if p is None:
        return None, None, None
    if p == "brick":
        vec = t.coords(1.0)
        bt = t.node("ShaderNodeTexBrick")
        bt.inputs["Color1"].default_value = (*c, 1)
        bt.inputs["Color2"].default_value = (*shade(c, 0.78), 1)
        bt.inputs["Mortar"].default_value = (*shade([0.55, 0.53, 0.5], 1.0), 1)
        bt.inputs["Scale"].default_value = 1.0
        bt.inputs["Mortar Size"].default_value = 0.01
        bt.inputs["Brick Width"].default_value = 0.225
        bt.inputs["Row Height"].default_value = 0.075
        t.link(vec, bt.inputs["Vector"])
        return bt.outputs["Color"], None, bt.outputs["Fac"]
    if p in ("wood", "planks"):
        vec = t.coords(1.0)
        mp = t.node("ShaderNodeMapping")
        mp.inputs["Scale"].default_value = (1.0, 1.0, 14.0) if p == "wood" else (1.0, 1.0, 3.0)
        t.link(vec, mp.inputs["Vector"])
        grain = t.noise(mp.outputs[0], 6.0, 10.0, 0.6)
        col = t.ramp(grain, [(0.3, shade(c, 0.7)), (0.55, c), (0.8, shade(c, 1.2))])
        return col, None, grain
    if p == "tiles":
        vec = t.coords(1.0)
        bt = t.node("ShaderNodeTexBrick", offset=0.0)
        bt.inputs["Color1"].default_value = (*c, 1)
        bt.inputs["Color2"].default_value = (*shade(c, 0.88), 1)
        bt.inputs["Mortar"].default_value = (*shade(c, 0.6), 1)
        bt.inputs["Scale"].default_value = 1.0
        bt.inputs["Mortar Size"].default_value = 0.006
        bt.inputs["Brick Width"].default_value = 0.6
        bt.inputs["Row Height"].default_value = 0.6
        t.link(vec, bt.inputs["Vector"])
        return bt.outputs["Color"], None, bt.outputs["Fac"]
    if p == "corrugated":
        vec = t.coords(1.0)
        wave = t.node("ShaderNodeTexWave", wave_type="BANDS", bands_direction="X")
        wave.inputs["Scale"].default_value = 14.0
        t.link(vec, wave.inputs["Vector"])
        return None, None, wave.outputs["Fac"]
    vec = t.coords(1.0)
    scale = {"rust": 2.0, "earth": 1.5, "grass": 3.0, "gravel": 18.0, "asphalt": 40.0, "noise": 1.2}.get(p, 1.5)
    n1 = t.noise(vec, scale, 8.0, 0.6)
    n2 = t.noise(vec, scale * 14, 4.0, 0.5)
    fac = t.math("ADD", t.math("MULTIPLY", n1, 0.7), t.math("MULTIPLY", n2, 0.3))
    k = {"rust": 0.55, "grass": 0.35, "earth": 0.3, "gravel": 0.3}.get(p, 0.18)
    col = t.ramp(fac, [(0.3, shade(c, 1 - k)), (0.55, c), (0.8, shade(c, 1 + k))])
    return col, None, n2


def variation(t, col_sock, spec, b):
    """Grime and colour drift over a surface in world metres: nothing a camera sees is one flat colour."""
    v = spec["variation"]
    if v <= 0:
        return col_sock
    wc = t.world_coords(1.0)
    big = t.noise(wc, 0.35, 4.0, 0.5)
    small = t.noise(wc, 3.5, 6.0, 0.6)
    fac = t.math("MULTIPLY", t.math("ADD", t.math("MULTIPLY", big, 0.7), t.math("MULTIPLY", small, 0.3)), 1.0)
    # darker and a touch rougher where the noise is high
    dark = t.ramp(fac, [(0.35, (1, 1, 1)), (0.75, shade([1, 1, 1], 1 - 0.55 * v))])
    col = t.mix_rgb(1.0, col_sock, dark, "MULTIPLY")
    r = b.inputs["Roughness"]
    if not r.is_linked:
        rr = t.math("ADD", t.math("MULTIPLY", fac, 0.25 * v), spec["roughness"] - 0.1 * v, clamp=True)
        t.link(rr, r)
    return col


def surface_material(mat, spec, terrain=False):
    t = Tree(mat)
    b = principled(t, spec)
    col = rough = height = None
    maps = texture_maps(t, spec)
    if maps:
        col, rough, height = maps
        if spec["tint"] and not (DRY and spec.get("_lib") in ("grass", "terrain")):
            # the texture's light and dark, in the spec's colour
            bw = t.node("ShaderNodeRGBToBW")
            t.link(col, bw.inputs[0])
            gain = t.math("MULTIPLY", bw.outputs[0], 2.2)
            col = t.mix_rgb(1.0, t.rgb(spec["color"]), t.math("POWER", gain, 0.8), "MULTIPLY")
        # the texture's roughness, moved to the spec's own level
        rr = t.node("ShaderNodeMapRange")
        rr.inputs["To Min"].default_value = max(0.02, spec["roughness"] - 0.2)
        rr.inputs["To Max"].default_value = min(1.0, spec["roughness"] + 0.15)
        sep = t.node("ShaderNodeSeparateColor")
        t.link(rough, sep.inputs[0])
        t.link(sep.outputs[0], rr.inputs["Value"])
        t.link(rr.outputs[0], b.inputs["Roughness"])
    else:
        col, _, height = pattern_maps(t, spec)
    if terrain:
        # rock where the ground is steep
        rock = M.lib_spec("rock")
        ra = ASSETS.get("rocks_ground_02")
        if ra and os.path.isfile(ra.get("diff", "")):
            n = t.node("ShaderNodeTexImage", projection="BOX", projection_blend=0.3)
            n.image = tex_image(ra["diff"], False)
            t.link(t.coords(ra["tile_m"]), n.inputs["Vector"])
            rock_col = n.outputs["Color"]
        else:
            rock_col = t.rgb(rock["color"])
        geo = t.node("ShaderNodeNewGeometry")
        sep = t.node("ShaderNodeSeparateXYZ")
        t.link(geo.outputs["Normal"], sep.inputs[0])
        steep = t.math("SUBTRACT", 0.82, sep.outputs["Z"])
        steep = t.math("MULTIPLY", steep, 8.0, clamp=True)
        col = t.mix_rgb(steep, col if col is not None else t.rgb(spec["color"]), rock_col)
    if col is not None:
        col = variation(t, col, spec, b)
        col = haze(t, col, spec)
        t.link(col, b.inputs["Base Color"])
    elif spec["variation"] > 0:
        t.link(haze(t, variation(t, t.rgb(spec["color"]), spec, b), spec), b.inputs["Base Color"])
    normal = None
    if height is not None and spec["bump"] > 0:
        bump = t.node("ShaderNodeBump")
        bump.inputs["Strength"].default_value = min(1.0, spec["bump"])
        bump.inputs["Distance"].default_value = 0.02
        t.link(height, bump.inputs["Height"])
        normal = bump
    if FINAL and spec["bevel"] and not terrain:
        bev = t.node("ShaderNodeBevel", samples=6)
        bev.inputs["Radius"].default_value = 0.006
        if normal is not None:
            t.link(normal.outputs["Normal"], bev.inputs["Normal"])
        normal = bev
    if normal is not None:
        t.link(normal.outputs["Normal"], b.inputs["Normal"])
    if WET and spec.get("slot") in ("road", "asphalt", "pavement", "kerb", "terrain", "ground", "quay", "base", "deck", "steps", "ground-plane"):
        r = b.inputs["Roughness"]
        if r.is_linked:
            t.link(t.math("MULTIPLY", r.links[0].from_socket, 0.25), r)
        else:
            r.default_value *= 0.25
        b.inputs["Coat Weight"].default_value = 0.6
    t.link(b.outputs[0], t.out.inputs["Surface"])
    return b


def haze(t, col, spec):
    """The ground fades to the horizon's colour with distance, as air does (only on the ground; the set is near)."""
    if spec.get("slot") != "ground-plane":
        return col
    lp = t.node("ShaderNodeCameraData")
    vis = (300.0 if MIST else 2500.0) * (0.5 if PRESET == "overcast" else 1.0)
    f = t.math("DIVIDE", lp.outputs["View Distance"], vis)
    f = t.math("MULTIPLY", f, -1.0)
    f = t.math("EXPONENT", f)
    f = t.math("SUBTRACT", 1.0, f, clamp=True)
    return t.mix_rgb(f, col, HORIZON)


def glass_material(mat, spec):
    """Thin architectural glass: a pane is one face (or a thin box) in Thread, so no refraction offset — the sky and the
    room behind it through, reflections by Fresnel on top."""
    t = Tree(mat)
    tr = t.node("ShaderNodeBsdfTransparent")
    tr.inputs["Color"].default_value = (*spec["color"], 1)
    gl = t.node("ShaderNodeBsdfGlossy")
    gl.inputs["Roughness"].default_value = spec["roughness"]
    gl.inputs["Color"].default_value = (1, 1, 1, 1)
    fr = t.node("ShaderNodeFresnel")
    fr.inputs["IOR"].default_value = spec["ior"]
    mix = t.node("ShaderNodeMixShader")
    t.link(fr.outputs[0], mix.inputs[0])
    t.link(tr.outputs[0], mix.inputs[1])
    t.link(gl.outputs[0], mix.inputs[2])
    if spec["roughness"] > 0.1:  # frosted: light through, scattered
        tl = t.node("ShaderNodeBsdfTranslucent")
        tl.inputs["Color"].default_value = (*spec["color"], 1)
        m2 = t.node("ShaderNodeMixShader")
        m2.inputs[0].default_value = 0.6
        t.link(mix.outputs[0], m2.inputs[1])
        t.link(tl.outputs[0], m2.inputs[2])
        mix = m2
    t.link(mix.outputs[0], t.out.inputs["Surface"])


def curtain_material(mat, spec, lit):
    """A building's glass with no rooms behind it: dark, coated, reflective; at dusk and night some panes lit."""
    t = Tree(mat)
    b = principled(t, {**spec, "coat": 1.0})
    b.inputs["Roughness"].default_value = 0.03
    if lit:
        wc = t.world_coords(1.0)
        cells = t.node("ShaderNodeTexVoronoi", feature="F1")
        cells.inputs["Scale"].default_value = 0.45
        t.link(wc, cells.inputs["Vector"])
        sep = t.node("ShaderNodeSeparateColor")
        t.link(cells.outputs["Color"], sep.inputs[0])
        on = t.math("GREATER_THAN", sep.outputs[0], 0.62)
        b.inputs["Emission Color"].default_value = (1.0, 0.72, 0.45, 1)
        t.link(t.math("MULTIPLY", on, 3.0 if PRESET == "night" else 1.5), b.inputs["Emission Strength"])
    t.link(b.outputs[0], t.out.inputs["Surface"])


def water_material(mat, spec):
    """Deep water: dark, clear, the sky in it, small waves (a bump of two scales of noise, moving nothing)."""
    t = Tree(mat)
    b = principled(t, spec)
    b.inputs["Roughness"].default_value = 0.015
    b.inputs["Transmission Weight"].default_value = 0.0
    wc = t.world_coords(1.0)
    n1 = t.noise(wc, 0.6, 3.0, 0.5)
    n2 = t.noise(wc, 4.0, 2.0, 0.5)
    h = t.math("ADD", t.math("MULTIPLY", n1, 0.8), t.math("MULTIPLY", n2, 0.2))
    bump = t.node("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.25
    bump.inputs["Distance"].default_value = 0.05
    t.link(h, bump.inputs["Height"])
    t.link(bump.outputs["Normal"], b.inputs["Normal"])
    t.link(b.outputs[0], t.out.inputs["Surface"])


def emission_material(mat, spec):
    t = Tree(mat)
    b = principled(t, spec)
    b.inputs["Emission Color"].default_value = (*spec["emission"], 1)
    b.inputs["Emission Strength"].default_value = spec["emission_strength"] * (1.0 if LIGHTS_ON else 0.15)
    t.link(b.outputs[0], t.out.inputs["Surface"])


def corten_material(mat, spec):
    """Weathering steel: the rust texture where it is on this Mac (else the prototype's procedural rust), its tone
    pulled to the spec (corten, its light rust or its dark patina), a little metal showing through."""
    s = dict(spec)
    s["tint"] = False
    b = surface_material(mat, {**s, "variation": max(0.25, spec["variation"])})
    if spec["_lib"] != "corten":
        # the plate's patches: same rust, lighter or darker
        t = Tree.__new__(Tree)
        t.nt = mat.node_tree
        link = b.inputs["Base Color"].links[0] if b.inputs["Base Color"].is_linked else None
        if link:
            k = 1.15 if spec["_lib"] == "corten light" else 0.78
            gain = t.nt.nodes.new("ShaderNodeMix")
            gain.data_type, gain.blend_type = "RGBA", "MULTIPLY"
            gain.inputs[0].default_value = 1.0
            gain.inputs[7].default_value = (k, k * 0.92, k * 0.85, 1)
            t.nt.links.new(link.from_socket, gain.inputs[6])
            t.nt.links.new(gain.outputs[2], b.inputs["Base Color"])


def mannequin_material(mat, spec):
    """Stand-ins: matte grey mannequins, a soft sheen, so people read as people and never as anyone."""
    t = Tree(mat)
    b = principled(t, spec)
    b.inputs["Sheen Weight"].default_value = 0.3
    b.inputs["Coat Weight"].default_value = 0.1
    t.link(b.outputs[0], t.out.inputs["Surface"])


def foliage_material(mat, spec):
    t = Tree(mat)
    b = principled(t, spec)
    b.inputs["Subsurface Weight"].default_value = 0.2
    t.link(b.outputs[0], t.out.inputs["Surface"])


_mats = {}


def material_for(spec):
    key = M.spec_key(spec)
    if key in _mats:
        return _mats[key]
    mat = bpy.data.materials.new(spec.get("_lib", "material") + ":" + str(len(_mats)))
    sh = spec["shader"]
    if sh == "glass":
        glass_material(mat, spec)
    elif sh == "curtain":
        curtain_material(mat, spec, LIGHTS_ON and spec.get("lit_windows"))
    elif sh == "water":
        water_material(mat, spec)
    elif sh == "emission":
        emission_material(mat, spec)
    elif sh == "corten":
        corten_material(mat, spec)
    elif sh == "mannequin":
        mannequin_material(mat, spec)
    elif sh == "foliage":
        foliage_material(mat, spec)
    else:
        surface_material(mat, spec, terrain=(sh == "terrain"))
    mat["mux_see_through"] = bool(spec.get("see_through"))
    _mats[key] = mat
    return mat


# ── The sky (and the colour the far ground fades to) ─────────────────────────────────────────────────────────────

SKY = JOB["sky"]
EL = SKY["elevation"]
HORIZON = {"noon": (0.62, 0.70, 0.80), "morning": (0.68, 0.72, 0.78), "golden": (0.85, 0.66, 0.48), "dusk": (0.30, 0.28, 0.36),
           "night": (0.02, 0.025, 0.04), "overcast": (0.62, 0.64, 0.66)}[PRESET]


def hdri(name):
    a = ASSETS.get(name)
    return a["hdr"] if a and os.path.isfile(a.get("hdr", "")) else None


world = bpy.data.worlds.new("sky")
sc.world = world
world.use_nodes = True
wn = world.node_tree
for n in list(wn.nodes):
    wn.nodes.remove(n)
wout = wn.nodes.new("ShaderNodeOutputWorld")
bg = wn.nodes.new("ShaderNodeBackground")
wn.links.new(bg.outputs[0], wout.inputs["Surface"])
sun_obj = None
SUN_DISC = os.environ.get("MUX_SCENE_SUN", "disc") == "disc"
if PRESET in ("overcast", "night") and hdri("overcast_soil_puresky" if PRESET == "overcast" else "rogland_clear_night"):
    env = wn.nodes.new("ShaderNodeTexEnvironment")
    env.image = bpy.data.images.load(hdri("overcast_soil_puresky" if PRESET == "overcast" else "rogland_clear_night"))
    mp = wn.nodes.new("ShaderNodeMapping")
    tc = wn.nodes.new("ShaderNodeTexCoord")
    mp.inputs["Rotation"].default_value = (0, 0, math.radians(SKY["azimuth"]))
    wn.links.new(tc.outputs["Generated"], mp.inputs["Vector"])
    wn.links.new(mp.outputs[0], env.inputs["Vector"])
    wn.links.new(env.outputs[0], bg.inputs["Color"])
    bg.inputs["Strength"].default_value = 1.0 if PRESET == "overcast" else 0.6
    sky_kind = "hdri"
elif PRESET in ("overcast", "night"):
    bg.inputs["Color"].default_value = (*(0.55, 0.58, 0.62), 1) if PRESET == "overcast" else (0.004, 0.006, 0.012, 1)
    bg.inputs["Strength"].default_value = 1.0
    sky_kind = "flat"
else:
    sky = wn.nodes.new("ShaderNodeTexSky")
    sky.sky_type = "MULTIPLE_SCATTERING"
    sky.sun_elevation = math.radians(EL)
    sky.sun_rotation = math.radians(SKY["azimuth"] + SKY.get("north", 0.0))
    sky.altitude = 50.0
    sky.air_density = 1.0
    sky.aerosol_density = 1.6 if PRESET in ("golden", "dusk") else 1.0
    sky.sun_disc = SUN_DISC
    wn.links.new(sky.outputs[0], bg.inputs["Color"])
    bg.inputs["Strength"].default_value = 1.0
    sky_kind = "physical"
# The sun (or, at night, the moon opposite it): a sun lamp along Thread's light direction
moon = PRESET == "night" or EL < 1.0
if moon:
    az = (SKY["azimuth"] + 180) % 360
    el = max(25.0, -EL) if PRESET == "night" else 0.0
else:
    az, el = SKY["azimuth"] + SKY.get("north", 0.0), EL
if PRESET != "overcast" and (PRESET == "night" or el > 0) and not (SUN_DISC and not moon):
    sl = bpy.data.lights.new("sun", "SUN")
    sun_obj = bpy.data.objects.new("sun", sl)
    sc.collection.objects.link(sun_obj)
    a, e = math.radians(az), math.radians(el)
    toward = (math.sin(a) * math.cos(e), math.cos(a) * math.cos(e), math.sin(e))
    # a sun lamp shines down its −z: point −z away from the sun
    from mathutils import Vector  # noqa: E402
    sun_obj.rotation_mode = "QUATERNION"
    sun_obj.rotation_quaternion = Vector(toward).to_track_quat("Z", "Y")
    if moon:
        sl.energy, sl.color, sl.angle = 0.06, (0.62, 0.72, 1.0), math.radians(0.6)
    else:
        # The sky model's own sun through the air: strong and white high up, weaker and warmer low down
        m = 1.0 / max(0.04, math.sin(math.radians(max(el, 0.5))))
        trans = math.exp(-0.12 * m)
        sl.energy = 6.0 * trans * (0.92 if has_word("hazy", "haze") else 1.0)
        warm = max(0.0, min(1.0, (12.0 - el) / 12.0))
        sl.color = (1.0, 0.95 - 0.28 * warm, 0.88 - 0.5 * warm)
        sl.angle = math.radians(0.54)
# Exposure per light, set so a sunlit white wall at noon sits just under white and lamps read at night (measured)
EXPOSURE = float(os.environ["MUX_SCENE_EXPOSURE"]) if os.environ.get("MUX_SCENE_EXPOSURE") else {"noon": -0.2, "morning": 0.0, "golden": 0.4, "dusk": 2.2, "night": 3.0, "overcast": 0.4}[PRESET]
if PRESET not in ("night", "overcast") and el < 6:
    EXPOSURE += min(2.5, (6 - max(el, -6)) * 0.22)

# ── Ground ───────────────────────────────────────────────────────────────────────────────────────────────────────

def set_bounds(objs):
    lo, hi = [1e18] * 3, [-1e18] * 3
    from mathutils import Vector  # noqa: E402
    for o in objs:
        for c in o.bound_box:
            w = o.matrix_world @ Vector(c)
            for i in range(3):
                lo[i], hi[i] = min(lo[i], w[i]), max(hi[i], w[i])
    if lo[0] > hi[0]:
        return [-10, -10, 0], [10, 10, 5]
    return lo, hi


BOUNDS = set_bounds(SET_MESHES)
ground_obj = None
if JOB["dress"]["ground"] != "none":
    # To the horizon, as a grid that is fine near the set and coarse far out: one 40 km quad costs float precision
    # where a ray meets it (millimetres of depth); 20 m cells near the cameras keep the depth exact
    cx0, cy0 = (BOUNDS[0][0] + BOUNDS[1][0]) / 2, (BOUNDS[0][1] + BOUNDS[1][1]) / 2
    near = max(200.0, max(BOUNDS[1][0] - BOUNDS[0][0], BOUNDS[1][1] - BOUNDS[0][1]) + 200.0)
    steps = sorted({*(k * 20.0 for k in range(-int(near / 20), int(near / 20) + 1)), -1000.0, 1000.0, -5000.0, 5000.0, -20000.0, 20000.0})
    steps = [t for t in steps if abs(t) <= near or abs(t) >= 1000.0]
    me = bpy.data.meshes.new("ground")
    nx = len(steps)
    verts = [(cx0 + x, cy0 + y, 0.0) for y in steps for x in steps]
    faces = [(j * nx + i, j * nx + i + 1, (j + 1) * nx + i + 1, (j + 1) * nx + i) for j in range(nx - 1) for i in range(nx - 1)]
    me.from_pydata(verts, [], faces)
    ground_obj = bpy.data.objects.new("mux ground", me)
    ground_obj.location.z = -0.004  # under the set's own surfaces, which sit at 0
    sc.collection.objects.link(ground_obj)
    gspec = M.ground_spec(JOB["dress"]["ground"])
    gspec["slot"] = "ground-plane"
    if SNOW:
        gspec = {**M.lib_spec("snow"), "slot": "ground-plane"}
    me.materials.append(material_for(gspec))

# ── Materials onto the set ───────────────────────────────────────────────────────────────────────────────────────

corten_parts = set()
for o in SET_MESHES:
    node, _ = thread_info(o)
    if any(M.slot_of(s.material.name if s.material else "") in ("rust", "patina") for s in o.material_slots):
        corten_parts.add(node.name if node else o.name)
see_through_objects = []
resolved = {}
for o in SET_MESHES:
    node, info = thread_info(o)
    if info.get("kind") == "kit" and node is not None and node.parent is not None:
        info = L.with_part(info, thread_info(node.parent)[1])  # the piece's materials are on its part's node
    kind = info.get("kind") if isinstance(info.get("kind"), str) else None
    words = info.get("words") if isinstance(info.get("words"), str) else ""
    corten = (node.name if node else o.name) in corten_parts
    if not o.material_slots:
        o.data.materials.append(None)
    for s in o.material_slots:
        name = s.material.name if s.material else (kind or "neutral")
        spec = M.resolve(name, kind=kind, words=words, material=M.slot_material(info, name), corten_part=corten)
        mat = material_for(spec)
        s.link = "OBJECT"
        s.material = mat
        resolved[M.slot_of(name)] = spec.get("_lib")
    for p in o.data.polygons:
        p.use_smooth = p.use_smooth  # the GLB's own normals stand
say("stat materials " + json.dumps(resolved, sort_keys=True))

# ── Light inside houses and rooms at dusk ────────────────────────────────────────────────────────────────────────

added_lights = 0
# dress.interiorLight: how bright the rooms are lit, times the default (0 none; a glass house at golden hour wants ~4)
INTERIOR = float(JOB["dress"].get("interiorLight", 1.0))
if LIGHTS_ON and INTERIOR > 0:
    from mathutils import Vector  # noqa: E402
    parts = {}
    for o in SET_MESHES:
        node, info = thread_info(o)
        if info.get("kind") in ("house", "room") and node is not None:
            parts.setdefault(node.name, []).append(o)
    for name, objs in parts.items():
        lo, hi = set_bounds(objs)
        length = max(hi[0] - lo[0], hi[1] - lo[1])
        n = max(1, min(6, int(length / 3.5)))
        along = 0 if hi[0] - lo[0] >= hi[1] - lo[1] else 1
        for i in range(n):
            pt = [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, lo[2] + (hi[2] - lo[2]) * 0.55]
            pt[along] = lo[along] + (hi[along] - lo[along]) * (i + 0.5) / n
            li = bpy.data.lights.new("warm", "POINT")
            li.energy = (140.0 if PRESET != "night" else 110.0) * INTERIOR
            li.color = (1.0, 0.70, 0.42)
            li.shadow_soft_size = 0.35
            lo_ = bpy.data.objects.new("warm", li)
            lo_.location = pt
            sc.collection.objects.link(lo_)
            added_lights += 1
# A practical lamp from Thread keeps its own power (the glTF importer's watts from its lumens)

# ── Plants (CC0 models from Poly Haven, scattered where the ground is open) ─────────────────────────────────────

VEG = JOB["dress"]["vegetation"]
plant_count = {"trees": 0, "shrubs": 0, "cover": 0}
if (JOB.get("plants") or {}).get("flowers"):
    plant_count["flowers"] = 0
# Where plants grow (scene_lib.plant_spec): with dress.vegetation.seed it is the set, the seed and keepClear alone, so a
# film rendered in batches grows one meadow in every batch; without it, the request's cameras and the job's seed.
PLANTS = JOB.get("plants") or {"fixed": False, "seed": JOB.get("seed", 0), "flowers": 0.0,
                               "clear": [{k: c[k] for k in ("location", "rotation_wxyz", "lens", "sensor_height")} for c in JOB["cameras"]]}
prng = random.Random(PLANTS["seed"]) if PLANTS["fixed"] else rng
plant_source = "none"


def plant_library():
    """{group: (collection, [objects])}: the CC0 plants prepare_plants.py made ready (plants.blend, appended: one
    binary read, origins at their base, sizes tagged), or {} when this Mac has not prepared them."""
    path = os.path.join(ASSET_DIR, "plants.blend") if ASSET_DIR else ""
    out = {}
    if not (path and os.path.isfile(path)):
        return out
    with bpy.data.libraries.load(path, link=False) as (src, dst):
        dst.collections = [c for c in src.collections if c.startswith("plants ")]
    for c in dst.collections:
        if c is None:
            continue
        objs = [o for o in c.objects if o.type == "MESH"]
        if objs:
            out[c.name.split(" ", 1)[1].split(".")[0]] = (c, objs)
    return out


def procedural_plants():
    """Without the CC0 plants: a trunk and a lumpy crown, and a bush; plain, but in the right place and colour."""
    import bmesh  # noqa: E402
    from mathutils import Matrix  # noqa: E402
    leaves = material_for(M.lib_spec("leaves"))
    bark = material_for(M.lib_spec("bark"))
    out = {}
    for group, n in (("trees", 3), ("shrubs", 2)):
        coll = bpy.data.collections.new(f"plants {group}")
        objs = []
        for i in range(n):
            bm = bmesh.new()
            r = random.Random(i)
            if group == "trees":
                bmesh.ops.create_cone(bm, cap_ends=True, segments=10, radius1=0.2, radius2=0.12, depth=3.2,
                                      matrix=Matrix.Translation((0, 0, 1.6)))
                crown = bmesh.ops.create_icosphere(bm, subdivisions=3, radius=2.2 + 0.4 * i,
                                                   matrix=Matrix.Translation((0, 0, 4.3 + 0.3 * i)))
                cv = set(crown["verts"])
            else:
                crown = bmesh.ops.create_icosphere(bm, subdivisions=2, radius=0.7 + 0.2 * i,
                                                   matrix=Matrix.Diagonal((1, 1, 0.7, 1)) @ Matrix.Translation((0, 0, 0.6)))
                cv = set(crown["verts"])
            for v in cv:
                v.co *= 0.88 + 0.24 * r.random()
            me = bpy.data.meshes.new(f"{group} {i}")
            bm.to_mesh(me)
            bm.free()
            me.materials.append(bark)
            me.materials.append(leaves)
            for poly in me.polygons:
                poly.material_index = 1 if poly.center.z > (3.2 if group == "trees" else -1) else 0
            o = bpy.data.objects.new(f"{group} {i}", me)
            coll.objects.link(o)
            o["mux_radius"] = max(o.dimensions.x, o.dimensions.y) / 2 or (2.5 if group == "trees" else 0.8)
            objs.append(o)
        out[group] = (coll, objs)
    return out


def instance(group, coll, pts):
    """The group's plants at pts [(x, y, z, turn, scale, variant)], as instances by Geometry Nodes on one point cloud:
    one object, however many plants (Cycles keeps one copy of each plant's mesh)."""
    me = bpy.data.meshes.new(f"mux {group} points")
    me.vertices.add(len(pts))
    me.vertices.foreach_set("co", np.array([p[:3] for p in pts], dtype=np.float32).ravel())
    for name, kind, i in (("mux_turn", "FLOAT", 3), ("mux_scale", "FLOAT", 4), ("mux_variant", "INT", 5)):
        a = me.attributes.new(name, kind, "POINT")
        a.data.foreach_set("value", [p[i] for p in pts])
    me.update()
    ob = bpy.data.objects.new(f"mux {group}", me)
    sc.collection.objects.link(ob)
    ng = bpy.data.node_groups.new(f"mux scatter {group}", "GeometryNodeTree")
    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    nn, ln = ng.nodes, ng.links
    gi, go = nn.new("NodeGroupInput"), nn.new("NodeGroupOutput")
    m2p = nn.new("GeometryNodeMeshToPoints")
    iop = nn.new("GeometryNodeInstanceOnPoints")
    ci = nn.new("GeometryNodeCollectionInfo")
    ci.transform_space = "ORIGINAL"
    ci.inputs["Collection"].default_value = coll
    ci.inputs["Separate Children"].default_value = True
    ci.inputs["Reset Children"].default_value = True

    def attr(name, kind):
        n = nn.new("GeometryNodeInputNamedAttribute")
        n.data_type = kind
        n.inputs["Name"].default_value = name
        return n.outputs["Attribute"]
    turn = nn.new("ShaderNodeCombineXYZ")
    ln.new(attr("mux_turn", "FLOAT"), turn.inputs["Z"])
    ln.new(gi.outputs[0], m2p.inputs["Mesh"])
    ln.new(m2p.outputs["Points"], iop.inputs["Points"])
    ln.new(ci.outputs[0], iop.inputs["Instance"])
    iop.inputs["Pick Instance"].default_value = True
    ln.new(attr("mux_variant", "INT"), iop.inputs["Instance Index"])
    ln.new(turn.outputs[0], iop.inputs["Rotation"])
    ln.new(attr("mux_scale", "FLOAT"), iop.inputs["Scale"])
    ln.new(iop.outputs["Instances"], go.inputs[0])
    ob.modifiers.new("scatter", "NODES").node_group = ng
    return ob


OPEN_SLOTS = {"terrain", "ground", "grass", "earth"}


def open_ground(hit_obj, face):
    if hit_obj == ground_obj:
        return True
    if hit_obj is None or hit_obj.type != "MESH" or face < 0 or face >= len(hit_obj.data.polygons):
        return False
    mi = hit_obj.data.polygons[face].material_index
    slot = hit_obj.material_slots[mi] if mi < len(hit_obj.material_slots) else None
    spec_slot = (slot.material.get("mux_slot") if slot and slot.material else None)
    return spec_slot in OPEN_SLOTS


if VEG > 0:
    say("stage plants")
    from mathutils import Quaternion, Vector  # noqa: E402
    lib = plant_library()
    plant_source = "polyhaven" if lib.get("trees") else "procedural"
    if not lib.get("trees"):
        lib = procedural_plants()
    # the set's materials' slots, for the open-ground test (a hit on a road, a roof or water is not open)
    for o in SET_MESHES:
        for s in o.material_slots:
            if s.material is not None:
                s.material["mux_slot"] = {"terrain": "terrain", "grass": "grass", "earth": "earth"}.get(s.material.name.split(":")[0], "")
    # obstacles: every set object that stands up from the ground, as its footprint, in 10 m cells
    CELL = 10.0
    cells = {}
    for o in SET_MESHES:
        # ground itself (terrain, grass, earth; water and roads) is never an obstacle, however it undulates
        if thread_info(o)[1].get("kind") in ("terrain", "water", "road") or all(
                (s.material.get("mux_slot") if s.material else "") in OPEN_SLOTS for s in o.material_slots):
            continue
        blo, bhi = set_bounds([o])
        if bhi[2] - blo[2] > 0.3:
            for gx in range(math.floor((blo[0] - 5) / CELL), math.floor((bhi[0] + 5) / CELL) + 1):
                for gy in range(math.floor((blo[1] - 5) / CELL), math.floor((bhi[1] + 5) / CELL) + 1):
                    cells.setdefault((gx, gy), []).append((blo, bhi))
    cams = PLANTS["clear"]
    lo, hi = BOUNDS
    xs = [lo[0], hi[0]] + [c["location"][0] for c in cams]
    ys = [lo[1], hi[1]] + [c["location"][1] for c in cams]
    margin = 45.0
    x0, x1, y0, y1 = min(xs) - margin, max(xs) + margin, min(ys) - margin, max(ys) + margin
    area = (x1 - x0) * (y1 - y0)
    top = hi[2] + 60.0
    depsgraph = bpy.context.evaluated_depsgraph_get()
    centre = Vector(((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, (lo[2] + hi[2]) / 2))
    cam_frames = []
    for c in cams:
        loc = Vector(c["location"])
        subject = max(2.0, (centre - loc).length - 0.5 * max(hi[0] - lo[0], hi[1] - lo[1]))
        if "rotation_wxyz" in c:
            half = math.atan((c["sensor_height"] * JOB["size"][0] / JOB["size"][1]) / 2 / c["lens"])
            cam_frames.append((loc, Quaternion(c["rotation_wxyz"]).inverted(), subject, half))
        else:  # a point to keep clear: no lens, only the distance
            cam_frames.append((loc, None, subject, 0.0))
    # shrubs and tufts only keep the first metres in front of a lens clear: with a whole film's cameras to keep clear
    # of (a fixed scatter), each looks only at the cameras within 8 m of it (the older requests' few cameras: all)
    NEAR = 8.0
    near_cams = {}
    for f in cam_frames:
        near_cams.setdefault((math.floor(f[0].x / NEAR), math.floor(f[0].y / NEAR)), []).append(f)

    def blocked(p, clear, kind):
        for blo, bhi in cells.get((math.floor(p.x / CELL), math.floor(p.y / CELL)), ()):
            if blo[0] - clear < p.x < bhi[0] + clear and blo[1] - clear < p.y < bhi[1] + clear:
                return True
        if kind == "trees" or not PLANTS["fixed"]:
            frames = cam_frames
        else:
            gx, gy = math.floor(p.x / NEAR), math.floor(p.y / NEAR)
            frames = [f for dx in (-1, 0, 1) for dy in (-1, 0, 1) for f in near_cams.get((gx + dx, gy + dy), ())]
        for loc, qi, subject, half in frames:
            d = p - loc
            if d.length < (4.0 if kind == "trees" else 1.2 if kind == "shrubs" else 0.6):
                return True
            if qi is None:
                continue
            v = qi @ d
            depth = -v.z
            if depth > 0 and abs(math.atan2(v.x, depth)) < half * 1.1:
                # in front of the lens: a tree never stands between a camera and the set; shrubs and tufts only
                # keep the first metres clear
                if kind == "trees" and depth < subject:
                    return True
                if kind != "trees" and depth < (2.5 if kind == "shrubs" else 1.0):
                    return True
        return False

    def scatter(kind, count, region=None):
        """Points on open ground for `count` plants of a group: [(x, y, z, turn, scale, variant)]. region: a disc
        (x, y, radius), or a set of 1 m cells {(i, j)} the plants keep to."""
        if kind not in lib or count <= 0:
            return []
        objs = lib[kind][1]
        clear = sum(o.get("mux_radius", 1.0) for o in objs) / len(objs) * (0.6 if kind == "trees" else 0.3)
        pts, tries = [], 0
        while len(pts) < count and tries < count * 6:
            tries += 1
            if isinstance(region, list):
                i, j = region[prng.randrange(len(region))]
                x, y = i + prng.random(), j + prng.random()
            elif region:
                cx, cy, rr = region
                a, r = prng.random() * 2 * math.pi, rr * math.sqrt(prng.random())
                x, y = cx + r * math.cos(a), cy + r * math.sin(a)
            else:
                x, y = x0 + prng.random() * (x1 - x0), y0 + prng.random() * (y1 - y0)
            hit, loc, nrm, face, ob, _ = sc.ray_cast(depsgraph, Vector((x, y, top)), Vector((0, 0, -1)))
            if not hit or nrm.z < 0.75 or not open_ground(ob, face) or blocked(loc, clear, kind):
                continue
            k = prng.uniform(0.75, 1.25) if kind == "trees" else prng.uniform(0.7, 1.3) if kind == "shrubs" else prng.uniform(0.8, 1.6)
            pts.append((loc.x, loc.y, loc.z, prng.random() * 2 * math.pi, k, prng.randrange(len(objs))))
        return pts

    groups = {"trees": scatter("trees", min(400, int(VEG * area / 160))), "shrubs": scatter("shrubs", min(1500, int(VEG * area / 35)))}
    if JOB["dress"]["ground"] == "grass" or any(v in ("terrain", "grass") for v in resolved.values()):
        # tufts where a camera can see them one by one: up to 18 a square metre within 16 m of each camera
        groups["cover"] = []
        if PLANTS["fixed"]:
            # one meadow for the whole path: the 1 m cells within `reach` (16 m) of any point kept clear (or round the set), in
            # a fixed order, so the same seed fills them the same way whichever cameras this render has
            pts2 = [(f[0].x, f[0].y) for f in cam_frames] or [((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2)]
            reach = PLANTS.get("reach", 16.0) + (0 if cam_frames else 0.5 * max(hi[0] - lo[0], hi[1] - lo[1]))
            region = set()
            for px, py in pts2:
                for i in range(math.floor(px - reach), math.floor(px + reach) + 1):
                    for j in range(math.floor(py - reach), math.floor(py + reach) + 1):
                        if (i + 0.5 - px) ** 2 + (j + 0.5 - py) ** 2 <= reach * reach:
                            region.add((i, j))
            region = sorted(region)
            n_cover = min(80000, int(VEG * 18 * len(region)))
            groups["cover"] = scatter("cover", n_cover, region)
            if PLANTS.get("flowers", 0) > 0:
                groups["flowers"] = scatter("flowers", min(20000, int(PLANTS["flowers"] * 0.5 * n_cover)), region)
        else:
            for loc, _, _, _ in cam_frames:
                if loc is not None:
                    groups["cover"] += scatter("cover", min(14000, int(VEG * 18 * math.pi * 16 ** 2)), (loc.x, loc.y, 16.0))
    for g, pts in groups.items():
        if pts and g in lib:
            instance(g, lib[g][0], pts)
        plant_count[g] = len(pts)
    say("stat plants " + json.dumps(plant_count))

# ── Mist ────────────────────────────────────────────────────────────────────────────────────────────────────────

if MIST:
    lo, hi = BOUNDS
    size = max(hi[0] - lo[0], hi[1] - lo[1]) + 400
    bpy.ops.mesh.primitive_cube_add(size=1, location=((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, 40))
    box = bpy.context.active_object
    box.scale = (size, size, 120)
    vm = bpy.data.materials.new("mist")
    vt = Tree(vm)
    v = vt.node("ShaderNodeVolumePrincipled")
    v.inputs["Density"].default_value = 0.008 if FINAL else 0.006
    v.inputs["Anisotropy"].default_value = 0.4
    vt.link(v.outputs[0], vt.out.inputs["Volume"])
    box.data.materials.append(vm)
    box["mux_volume"] = True

# ── Render settings ──────────────────────────────────────────────────────────────────────────────────────────────

sc.render.engine = "CYCLES"
gpu = "CPU"
try:
    prefs = bpy.context.preferences.addons["cycles"].preferences
    prefs.compute_device_type = "METAL"
    prefs.get_devices()
    for dv in prefs.devices:
        dv.use = dv.type == "METAL"
    if any(dv.use for dv in prefs.devices):
        sc.cycles.device = "GPU"
        gpu = "METAL"
except Exception as e:  # noqa: BLE001
    say(f"note no GPU: {e}")
say(f"stat device {gpu}")
cy = sc.cycles
cy.seed = JOB.get("seed", 0)
cy.use_adaptive_sampling = True
cy.adaptive_threshold = 0.01 if FINAL else 0.04
cy.max_bounces = 12 if FINAL else 6
cy.diffuse_bounces = 4 if FINAL else 2
cy.glossy_bounces = 4 if FINAL else 2
cy.transmission_bounces = 8
cy.transparent_max_bounces = 32
cy.volume_bounces = 1
cy.sample_clamp_indirect = 8.0
cy.caustics_reflective = False
cy.caustics_refractive = False
cy.blur_glossy = 1.0
try:
    cy.use_light_tree = True
except AttributeError:
    pass
sc.render.use_persistent_data = True
W, H = JOB["size"]
sc.render.resolution_x, sc.render.resolution_y = W, H
sc.render.resolution_percentage = 100
sc.render.film_transparent = False
vs = sc.view_settings
vs.view_transform = "AgX"
looks = [lk.identifier for lk in vs.bl_rna.properties["look"].enum_items]
for want in ("AgX - Medium High Contrast", "AgX - Base Contrast", "Medium High Contrast"):
    if want in looks:
        vs.look = want
        break
vs.exposure = EXPOSURE
sc.display_settings.display_device = "sRGB"

camdata = bpy.data.cameras.new("mux camera")
cam = bpy.data.objects.new("mux camera", camdata)
sc.collection.objects.link(cam)
sc.camera = cam
cam.rotation_mode = "QUATERNION"
camdata.clip_start = 0.05
camdata.clip_end = 50000.0


def place(c):
    cam.location = c["location"]
    cam.rotation_quaternion = c["rotation_wxyz"]
    camdata.lens = c["lens"]
    camdata.sensor_fit = "VERTICAL"
    camdata.sensor_height = c["sensor_height"]
    camdata.sensor_width = c["sensor_width"]
    camdata.shift_x = camdata.shift_y = 0.0


stats = {"triangles": tri_count, "device": gpu, "samples": JOB["samples"], "sky": sky_kind, "exposure": round(EXPOSURE, 2),
         "plants": plant_count, "plant_source": plant_source, "interior_lights": added_lights, "materials": resolved,
         "textures": sum(1 for a in ASSETS.values() if a.get("type") == "texture"), "cameras": []}
say(f"stage ready {time.time() - T0:.1f}")

# ── Exposure: metered per camera, as a camera does ──────────────────────────────────────────────────────────────

# What each light should look like once metered: noon as bright as the eye sees it, dusk and night kept dark
METER_BIAS = {"noon": 0.0, "morning": 0.0, "golden": -0.35, "dusk": -1.1, "night": -2.0, "overcast": 0.25}[PRESET]
AUTO_EXPOSURE = not os.environ.get("MUX_SCENE_EXPOSURE") and JOB.get("exposure") is None
if JOB.get("exposure") is not None:
    EXPOSURE = float(JOB["exposure"])  # the request's own: every camera at this EV


def meter():
    """A small, quick render of the view in scene light (no tone curve), metered centre-weighted on the log-average
    luminance; the exposure puts that at middle grey, then the preset's bias. EV, clamped to ±10."""
    im = sc.render.image_settings
    im.file_format = "OPEN_EXR"
    im.color_mode = "RGB"
    im.color_depth = "32"
    sc.render.resolution_x, sc.render.resolution_y = 192, max(8, round(192 * H / W))
    cy.samples = 16
    cy.use_adaptive_sampling = False
    cy.use_denoising = False
    path = os.path.join(OUT, "meter.exr")
    sc.render.filepath = path
    bpy.ops.render.render(write_still=True)
    img = bpy.data.images.load(path)
    w, h = img.size
    px = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(px)
    bpy.data.images.remove(img)
    os.unlink(path)
    rgb = px.reshape(h, w, 4)[:, :, :3]
    y = np.clip(0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2], 1e-5, 1e4)
    yy, xx = np.mgrid[0:h, 0:w]
    wgt = np.exp(-(((xx - w / 2) / (0.45 * w)) ** 2 + ((yy - h / 2) / (0.45 * h)) ** 2))
    # the brightest 2% (the sun's glare, lamps) do not move the meter
    cut = np.quantile(y, 0.98)
    keep = y <= cut
    lavg = float(np.exp(np.sum(np.log(y[keep]) * wgt[keep]) / np.sum(wgt[keep])))
    return max(-10.0, min(10.0, math.log2(0.18 / lavg) + METER_BIAS))


# ── Colour ───────────────────────────────────────────────────────────────────────────────────────────────────────

n = len(JOB["cameras"])
if "colour" in JOB["passes"]:
    cy.samples = JOB["samples"]
    cy.use_denoising = True
    try:
        cy.denoiser = "OPENIMAGEDENOISE"
        cy.denoising_use_gpu = True
        cy.denoising_input_passes = "RGB_ALBEDO_NORMAL"
        cy.denoising_prefilter = "ACCURATE"
    except (AttributeError, TypeError):
        pass
    im = sc.render.image_settings
    im.file_format = "PNG"
    im.color_mode = "RGB"
    im.color_depth = "8"
    im.compression = 30
    for i, c in enumerate(JOB["cameras"]):
        place(c)
        say(f"camera colour {i} {n}")
        t = time.time()
        ev = meter() if AUTO_EXPOSURE else EXPOSURE
        vs.exposure = ev
        im.file_format = "PNG"
        im.color_mode = "RGB"
        im.color_depth = "8"
        sc.render.resolution_x, sc.render.resolution_y = W, H
        cy.samples = JOB["samples"]
        cy.use_adaptive_sampling = True
        cy.use_denoising = True
        sc.render.filepath = os.path.join(OUT, f"colour-{i}.png")
        bpy.ops.render.render(write_still=True)
        stats["cameras"].append({"id": c["id"], "colour_s": round(time.time() - t, 2), "exposure": round(ev, 2)})

# ── Depth: every surface its distance along the camera's axis; glass and leaf cut-outs let it through ──────────

if "depth" in JOB["passes"]:
    say("stage depth")
    dm = bpy.data.materials.new("mux depth")
    dt = Tree(dm)
    cd = dt.node("ShaderNodeCameraData")
    em = dt.node("ShaderNodeEmission")
    em.inputs["Strength"].default_value = 1.0
    dt.link(cd.outputs["View Z Depth"], em.inputs["Color"])
    dt.link(em.outputs[0], dt.out.inputs["Surface"])
    through = bpy.data.materials.new("mux depth through")
    tt = Tree(through)
    tb = tt.node("ShaderNodeBsdfTransparent")
    tt.link(tb.outputs[0], tt.out.inputs["Surface"])

    def depth_version(mat):
        """The material's depth stand-in: see-through (glass) lets the ray on; an alpha cut-out (leaves) keeps its
        holes; anything else is its Z."""
        if mat is None:
            return dm
        if mat.get("mux_see_through"):
            return through
        alpha = None
        if mat.node_tree:
            for nd in mat.node_tree.nodes:
                if nd.type == "BSDF_PRINCIPLED" and nd.inputs["Alpha"].is_linked:
                    alpha = nd
                    break
        if alpha is None:
            return dm
        cut = mat.copy()
        ct = cut.node_tree
        p = next(nd for nd in ct.nodes if nd.type == "BSDF_PRINCIPLED")
        src_alpha = p.inputs["Alpha"].links[0].from_socket
        out_n = next(nd for nd in ct.nodes if nd.type == "OUTPUT_MATERIAL" and nd.is_active_output) if any(nd.type == "OUTPUT_MATERIAL" for nd in ct.nodes) else ct.nodes.new("ShaderNodeOutputMaterial")
        cdn = ct.nodes.new("ShaderNodeCameraData")
        emn = ct.nodes.new("ShaderNodeEmission")
        ct.links.new(cdn.outputs["View Z Depth"], emn.inputs["Color"])
        trn = ct.nodes.new("ShaderNodeBsdfTransparent")
        mix = ct.nodes.new("ShaderNodeMixShader")
        ct.links.new(src_alpha, mix.inputs[0])
        ct.links.new(trn.outputs[0], mix.inputs[1])
        ct.links.new(emn.outputs[0], mix.inputs[2])
        ct.links.new(mix.outputs[0], out_n.inputs["Surface"])
        return cut

    swaps = {}

    def swap(m):
        if m not in swaps:
            swaps[m] = depth_version(m)
        return swaps[m]
    for o in sc.objects:
        if o.get("mux_volume"):
            o.hide_render = True
    # every mesh's own slots (the plants are no scene objects: their instances read their meshes), then the set's
    # object-linked ones
    for me in list(bpy.data.meshes):
        for i, m in enumerate(list(me.materials)):
            me.materials[i] = swap(m)
    for o in sc.objects:
        if o.type == "MESH":
            for s in o.material_slots:
                if s.link == "OBJECT":
                    s.material = swap(s.material)
    for o in sc.objects:
        if o.type == "LIGHT":
            o.hide_render = True
    sc.world = None
    cy.samples = 1
    cy.use_adaptive_sampling = False
    cy.use_denoising = False
    cy.filter_width = 0.01  # one sample at each pixel's centre: the depth of what is there, never a blend
    cy.max_bounces = 64
    cy.diffuse_bounces = cy.glossy_bounces = cy.transmission_bounces = 0
    cy.transparent_max_bounces = 64
    vs.view_transform = "Standard"
    vs.look = "None"
    vs.exposure = 0.0
    im = sc.render.image_settings
    im.file_format = "OPEN_EXR"
    im.color_mode = "RGB"
    im.color_depth = "32"
    im.exr_codec = "ZIP"
    for i, c in enumerate(JOB["cameras"]):
        place(c)
        say(f"camera depth {i} {n}")
        t = time.time()
        exr = os.path.join(OUT, f"depth-{i}.exr")
        sc.render.filepath = exr
        bpy.ops.render.render(write_still=True)
        img = bpy.data.images.load(exr)
        px = np.empty(W * H * 4, dtype=np.float32)
        img.pixels.foreach_get(px)
        z = px.reshape(H, W, 4)[::-1, :, 0]  # Blender's rows are bottom first
        mm = np.where(np.isfinite(z) & (z > 0), np.clip(np.rint(z * 1000.0), 1, L.DEPTH_MAX_MM), 0).astype(">u2")
        png = L.png16(W, H, [mm[y].tobytes() for y in range(H)], {"mux:depth": L.DEPTH_NOTE})
        with open(os.path.join(OUT, f"depth-{i}.png"), "wb") as f:
            f.write(png)
        bpy.data.images.remove(img)
        os.unlink(exr)
        valid = z[(z > 0) & np.isfinite(z)]
        entry = next((e for e in stats["cameras"] if e["id"] == c["id"]), None)
        if entry is None:
            entry = {"id": c["id"]}
            stats["cameras"].append(entry)
        entry.update({"depth_s": round(time.time() - t, 2), "depth_min_m": round(float(valid.min()), 3) if valid.size else None,
                      "depth_max_m": round(float(valid.max()), 3) if valid.size else None, "covered": round(float(valid.size) / (W * H), 4)})

stats["seconds"] = round(time.time() - T0, 1)
with open(os.path.join(OUT, "stats.json"), "w") as f:
    json.dump(stats, f)
say("done")
