"""The scene server's pure parts (no Blender, no numpy needed): the request, Sets' cameras and sun in Blender's terms,
and the 16-bit depth PNG. scene_server.py validates with it; render_scene.py (inside Blender) converts with it; the tests
check it without Blender (test_scene_lib.py).

Conventions (docs/scene-render.md):
- Sets: metres, y up, x east, −z north (a set's north at 0°); a camera with no turn looks down −z with +y up (glTF's).
- Blender: metres, z up. Blender's glTF importer maps a point (x, y, z) to (x, −z, y), a turn of +90° about x; a
  camera's own axes are the same in both (it looks down its −z, +y up), so its rotation is that turn times its quat.
- Depth: Z (distance along the camera's view axis, as Thread's takes measure it, not along the ray), in millimetres
  in a 16-bit greyscale PNG; 0 is nothing (the sky); 65535 is 65.535 m or more.
"""
import base64, binascii, math, re, struct, zlib

SIZE_RE = re.compile(r"^(\d{2,4})x(\d{2,4})$")
MIN_SIDE, MAX_SIDE, MAX_PIXELS = 64, 4096, 4096 * 2304
MAX_CAMERAS = 16
MAX_GLB = 150 * 1024 * 1024
PRESETS = ("noon", "morning", "golden", "dusk", "night", "overcast")
# Thread's own clock for each preset (app/src/sets/view/sky.ts PRESET_TIME); overcast keeps noon's sun behind the cloud
PRESET_TIME = {"morning": "08:30", "noon": "12:00", "golden": "18:45", "dusk": "20:15", "night": "23:00", "overcast": "12:00"}
GROUNDS = ("earth", "grass", "gravel", "asphalt", "none")
QUALITY = {"draft": 32, "final": 256}
PASSES = ("colour", "depth")
CAMERA_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
DEPTH_MAX_MM = 65535
MAX_KEEP_CLEAR = 2000  # dress.vegetation.keepClear: every camera of a film (240 frames at 24 fps is 10 s)
INTERIOR_MAX = 10.0
MAX_REACH = 60.0  # dress.vegetation.reach: how far from the path the ground cover grows, metres (default 16)


class BadInput(ValueError):
    pass


def with_part(info, part_info):
    """A kit piece's mesh carries extras of its own ({kind: "kit", name, words}) under its part's node, which holds the
    piece's material and its slots' materials (Thread's setMaterial, with or without `slot`). The piece is dressed by
    those: they come down to it, its own kind and name stay. Anything else is returned as it is."""
    info = dict(info or {})
    if info.get("kind") != "kit" or not isinstance(part_info, dict):
        return info
    for k in ("material", "slots"):
        if k not in info and isinstance(part_info.get(k), dict):
            info[k] = part_info[k]
    return info


def is_viewport_ground(info, name, has_parent):
    """Whether a GLB object is Thread's viewport ground plate (which the request's own ground replaces).

    `info` is the object's extras.thread as render_scene.thread_info reads it (the nearest one up the tree: a dict, or
    {"role": <string>, ...} from the older string form). The plate is marked role "ground" (the contract's marker; the
    download export writes thread: "ground"), or kind "ground" with no other role (Sets' render export wrote
    {kind: "ground"} alone until 2026-12-17). A set's real terrain, roads and buildings are parts whose kind is what
    they are (terrain, road, ...): never removed, even when a terrain part is named "Ground". An object with no extras
    at all is the plate only by its name, at the top of the scene."""
    info = info or {}
    role = info.get("role")
    if role == "ground":
        return True
    if info.get("kind") == "ground" and role is None:
        return True
    return not info and not has_parent and str(name).split(".")[0] in ("Ground", "Ground mesh")


def _num(v, what, lo=None, hi=None):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise BadInput(f"{what} must be a number")
    if (lo is not None and v < lo) or (hi is not None and v > hi):
        raise BadInput(f"{what} must be from {lo} to {hi}")
    return float(v)


def _vec(v, n, what):
    if not isinstance(v, (list, tuple)) or len(v) != n:
        raise BadInput(f"{what} must be {n} numbers")
    return [_num(x, what) for x in v]


def parse_size(s):
    m = SIZE_RE.match(s) if isinstance(s, str) else None
    if not m:
        raise BadInput('size must be "WIDTHxHEIGHT" in pixels, e.g. "1600x900"')
    w, h = int(m.group(1)), int(m.group(2))
    if not (MIN_SIDE <= w <= MAX_SIDE and MIN_SIDE <= h <= MAX_SIDE) or w * h > MAX_PIXELS:
        raise BadInput(f"size must be {MIN_SIDE} to {MAX_SIDE} pixels a side and at most {MAX_PIXELS // 1_000_000} megapixels")
    return w, h


def parse_time(t):
    m = re.match(r"^([01]\d|2[0-3]):([0-5]\d)$", t) if isinstance(t, str) else None
    if not m:
        raise BadInput('sky.time must be "HH:MM" (24-hour)')
    return int(m.group(1)) + int(m.group(2)) / 60


def sun_of(time_h):
    """Thread's sun (sky.ts sunOf): up at 04:30 in the east-north-east, highest (60°) at 12:00 in the south, down at
    19:30. Azimuth clockwise from north, elevation above the horizon, degrees."""
    f = (time_h - 4.5) / 15
    elevation = round(math.sin(f * math.pi) * 60, 2)
    azimuth = round(((60 + f * 240) % 360 + 360) % 360, 2)
    return azimuth, elevation


def sun_direction_sets(azimuth, elevation, north=0.0):
    """Toward the sun in set space (x east, y up, −z north), as sky.ts lightDirection does above the horizon."""
    a = math.radians(azimuth + north)
    e = math.radians(elevation)
    return [math.sin(a) * math.cos(e), math.sin(e), -math.cos(a) * math.cos(e)]


def sets_to_blender_point(p):
    x, y, z = p
    return [x, -z, y]


def quat_mul(a, b):
    """Hamilton product of (x, y, z, w) quaternions: a then applied after b (a ∘ b)."""
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return [aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
            aw * bw - ax * bx - ay * by - az * bz]


Y_UP_TO_Z_UP = [math.sin(math.pi / 4), 0.0, 0.0, math.cos(math.pi / 4)]  # +90° about x, (x, y, z, w)


def sets_to_blender_quat(q):
    """A Sets camera's quat (x, y, z, w) → Blender's rotation, as (w, x, y, z) for mathutils.Quaternion."""
    n = math.sqrt(sum(c * c for c in q))
    q = [c / n for c in q]
    x, y, z, w = quat_mul(Y_UP_TO_Z_UP, q)
    return [w, x, y, z]


def rotate(q_wxyz, v):
    """v turned by a (w, x, y, z) quaternion (for tests and the render's own checks)."""
    w, x, y, z = q_wxyz
    # v' = v + 2w(u×v) + 2u×(u×v), u = (x, y, z)
    ux, uy, uz = x, y, z
    cx, cy, cz = uy * v[2] - uz * v[1], uz * v[0] - ux * v[2], ux * v[1] - uy * v[0]
    ccx, ccy, ccz = uy * cz - uz * cy, uz * cx - ux * cz, ux * cy - uy * cx
    return [v[0] + 2 * (w * cx + ccx), v[1] + 2 * (w * cy + ccy), v[2] + 2 * (w * cz + ccz)]


def frame_mm(sensor, width, height):
    """The part of the sensor the picture uses (Thread's setDoc frameMm): the full height when the sensor is wider than
    the picture, else the full width."""
    sw, sh = sensor
    a = width / height
    return (sh * a, sh) if sw / sh >= a else (sw, sw / a)


def blender_camera(cam, width, height):
    """A validated Sets camera → what render_scene.py sets on a Blender camera."""
    fw, fh = frame_mm(cam["sensorMm"], width, height)
    return {"id": cam["id"], "location": sets_to_blender_point(cam["pos"]), "rotation_wxyz": sets_to_blender_quat(cam["quat"]),
            "lens": cam["focalMm"], "sensor_fit": "VERTICAL", "sensor_width": fw, "sensor_height": fh,
            "fov_y_deg": math.degrees(2 * math.atan(fh / 2 / cam["focalMm"]))}


def b64_glb(v):
    if not isinstance(v, str) or not v.strip():
        raise BadInput("glb_b64 is required: the set as a binary glTF (GLB), base64")
    if v.startswith("data:"):
        v = v.split(",", 1)[-1]
    if len(v) > MAX_GLB * 4 // 3 + 8:
        raise BadInput(f"glb_b64 is over {MAX_GLB // 1024 // 1024} MB")
    try:
        data = base64.b64decode(v, validate=False)
    except (binascii.Error, ValueError):
        raise BadInput("glb_b64 is not base64")
    if len(data) < 20 or data[:4] != b"glTF" or struct.unpack("<I", data[4:8])[0] != 2:
        raise BadInput("glb_b64 is not a binary glTF 2.0 file (GLB)")
    if struct.unpack("<I", data[8:12])[0] != len(data):
        raise BadInput("glb_b64 is cut short: its header gives another length")
    return data


def parse_plants(v):
    """dress.vegetation as an object: {amount 0..1, seed?, keepClear?: [[x,y,z] | {pos, quat?, focalMm?, sensorMm?}],
    flowers? 0..1, reach? metres} → (amount, plants). With a seed, where the plants grow depends on the set, the seed and keepClear only,
    never on the request's cameras: renders of one film in batches grow the same meadow (docs/scene-render.md)."""
    amount = _num(v.get("amount", 0.5), "dress.vegetation.amount", 0, 1)
    plants = {}
    if v.get("seed") is not None:
        plants["seed"] = int(_num(v["seed"], "dress.vegetation.seed", 0, 2**31 - 1))
    keep = v.get("keepClear")
    if keep is not None:
        if not isinstance(keep, list) or len(keep) > MAX_KEEP_CLEAR:
            raise BadInput(f"dress.vegetation.keepClear must be a list of at most {MAX_KEEP_CLEAR} cameras or points")
        out = []
        for i, k in enumerate(keep):
            what = f"dress.vegetation.keepClear[{i}]"
            if isinstance(k, (list, tuple)):
                k = {"pos": k}
            if not isinstance(k, dict):
                raise BadInput(f"{what} must be [x,y,z] or {{pos, quat?, focalMm?, sensorMm?}}")
            c = {"pos": _vec(k.get("pos"), 3, f"{what}.pos")}
            if any(abs(x) > 100_000 for x in c["pos"]):
                raise BadInput(f"{what}.pos is more than 100 km out")
            if k.get("quat") is not None:
                c["quat"] = _vec(k["quat"], 4, f"{what}.quat")
                if math.sqrt(sum(x * x for x in c["quat"])) < 1e-6:
                    raise BadInput(f"{what}.quat is all zero")
                c["focalMm"] = _num(k.get("focalMm", 35), f"{what}.focalMm", 1, 2000)
                c["sensorMm"] = [_num(x, f"{what}.sensorMm", 1, 100) for x in _vec(k.get("sensorMm", [36, 24]), 2, f"{what}.sensorMm")]
            out.append(c)
        plants["keepClear"] = out
    if v.get("flowers") is not None:
        plants["flowers"] = _num(v["flowers"], "dress.vegetation.flowers", 0, 1)
    if v.get("reach") is not None:
        plants["reach"] = _num(v["reach"], "dress.vegetation.reach", 4, MAX_REACH)
    return amount, plants


def plant_spec(req, width, height):
    """The plants' part of job.json, in Blender's terms: the seed their scatter draws from, and the cameras (or points)
    they keep clear of. With a seed, only keepClear: the request's cameras do not move a plant. Without one (the older
    requests), the request's cameras and any keepClear, and the job's seed, as before."""
    p = req["dress"].get("plants") or {}
    fixed = p.get("seed") is not None
    clear = [] if fixed else [{"location": c["location"], "rotation_wxyz": c["rotation_wxyz"], "lens": c["lens"],
                               "sensor_height": c["sensor_height"]} for c in (blender_camera(c, width, height) for c in req["cameras"])]
    for i, k in enumerate(p.get("keepClear", [])):
        if "quat" in k:
            b = blender_camera({"id": f"k{i}", **k}, width, height)
            clear.append({"location": b["location"], "rotation_wxyz": b["rotation_wxyz"], "lens": b["lens"],
                          "sensor_height": b["sensor_height"]})
        else:
            clear.append({"location": sets_to_blender_point(k["pos"])})
    return {"fixed": fixed, "seed": p["seed"] if fixed else req["seed"], "clear": clear, "flowers": p.get("flowers", 0.0),
            "reach": p.get("reach", 16.0)}


def validate(b):
    """The request body → what a job needs. BadInput (400) names what is wrong."""
    if not isinstance(b, dict):
        raise BadInput("the body must be a JSON object")
    req = {"glb": b64_glb(b.get("glb_b64"))}
    w, h = parse_size(b.get("size", "1600x900"))
    req["size"] = [w, h]
    cams = b.get("cameras")
    if not isinstance(cams, list) or not cams:
        raise BadInput("cameras is required: [{id, pos: [x,y,z], quat: [x,y,z,w], focalMm, sensorMm: [w,h]}]")
    if len(cams) > MAX_CAMERAS:
        raise BadInput(f"at most {MAX_CAMERAS} cameras a render")
    seen, out = set(), []
    for i, c in enumerate(cams):
        if not isinstance(c, dict):
            raise BadInput(f"cameras[{i}] must be an object")
        cid = c.get("id")
        if not isinstance(cid, str) or not CAMERA_ID.match(cid):
            raise BadInput(f"cameras[{i}].id must be 1-64 letters, digits, _ . : or -")
        if cid in seen:
            raise BadInput(f"cameras[{i}].id {cid} is used twice")
        seen.add(cid)
        q = _vec(c.get("quat"), 4, f"cameras[{i}].quat")
        if math.sqrt(sum(x * x for x in q)) < 1e-6:
            raise BadInput(f"cameras[{i}].quat is all zero")
        sensor = c.get("sensorMm", [36, 24])
        cam = {"id": cid, "pos": _vec(c.get("pos"), 3, f"cameras[{i}].pos"), "quat": q,
               "focalMm": _num(c.get("focalMm"), f"cameras[{i}].focalMm", 1, 2000),
               "sensorMm": [_num(x, f"cameras[{i}].sensorMm", 1, 100) for x in _vec(sensor, 2, f"cameras[{i}].sensorMm")]}
        if any(abs(x) > 100_000 for x in cam["pos"]):
            raise BadInput(f"cameras[{i}].pos is more than 100 km out")
        out.append(cam)
    req["cameras"] = out
    sky = b.get("sky", {}) or {}
    if not isinstance(sky, dict):
        raise BadInput("sky must be an object: {preset, time?, sunAzimuth?, sunElevation?}")
    preset = sky.get("preset", "noon")
    if preset not in PRESETS:
        raise BadInput(f"sky.preset must be one of {', '.join(PRESETS)}")
    time_h = parse_time(sky["time"]) if sky.get("time") is not None else parse_time(PRESET_TIME[preset])
    az, el = sun_of(time_h)
    if sky.get("sunAzimuth") is not None:
        az = _num(sky["sunAzimuth"], "sky.sunAzimuth", -360, 720) % 360
    if sky.get("sunElevation") is not None:
        el = _num(sky["sunElevation"], "sky.sunElevation", -90, 90)
    north = _num(sky.get("north", 0), "sky.north", -360, 360) if sky.get("north") is not None else 0.0
    req["sky"] = {"preset": preset, "time_h": round(time_h, 4), "azimuth": az, "elevation": el, "north": north}
    dress = b.get("dress", {}) or {}
    if not isinstance(dress, dict):
        raise BadInput("dress must be an object: {ground?, vegetation?, look?, interiorLight?}")
    ground = dress.get("ground", "earth")
    if ground not in GROUNDS:
        raise BadInput(f"dress.ground must be one of {', '.join(GROUNDS)}")
    plants = None
    if isinstance(dress.get("vegetation"), dict):
        veg, plants = parse_plants(dress["vegetation"])
    else:
        veg = _num(dress.get("vegetation", 0), "dress.vegetation", 0, 1) if dress.get("vegetation") is not None else 0.0
    look = dress.get("look", "")
    if look is None:
        look = ""
    if not isinstance(look, str) or len(look) > 500:
        raise BadInput("dress.look must be words, at most 500 characters")
    req["dress"] = {"ground": ground, "vegetation": veg, "look": look.strip()}
    if plants is not None:
        req["dress"]["plants"] = plants
    if dress.get("interiorLight") is not None:
        req["dress"]["interiorLight"] = _num(dress["interiorLight"], "dress.interiorLight", 0, INTERIOR_MAX)
    quality = b.get("quality", "draft")
    if quality not in QUALITY:
        raise BadInput('quality must be "draft" or "final"')
    req["quality"] = quality
    req["samples"] = QUALITY[quality]
    passes = b.get("passes", ["colour", "depth"])
    if not isinstance(passes, list) or not passes or any(p not in PASSES for p in passes):
        raise BadInput('passes must be a list of "colour" and "depth"')
    req["passes"] = sorted(set(passes), key=PASSES.index)
    if b.get("seed") is not None:
        req["seed"] = int(_num(b["seed"], "seed", 0, 2**31 - 1))
    else:
        req["seed"] = 0
    # one exposure (EV) for every camera, instead of metering each: the frames of a take rendered as stills stay the
    # same brightness from frame to frame
    if b.get("exposure") is not None:
        req["exposure"] = _num(b["exposure"], "exposure", -10, 10)
    return req


def job_spec(req, out_dir, assets_dir):
    """What render_scene.py reads (job.json): everything already in Blender's terms, no GLB bytes (it is a file)."""
    w, h = req["size"]
    sky = dict(req["sky"])
    sky["direction"] = sets_to_blender_point(sun_direction_sets(sky["azimuth"], sky["elevation"], sky["north"]))
    return {"size": [w, h], "cameras": [blender_camera(c, w, h) for c in req["cameras"]], "sky": sky, "dress": req["dress"],
            "plants": plant_spec(req, w, h),
            "quality": req["quality"], "samples": req["samples"], "passes": req["passes"], "seed": req["seed"],
            **({"exposure": req["exposure"]} if req.get("exposure") is not None else {}),
            "out": out_dir, "assets": assets_dir}


# ── Depth ────────────────────────────────────────────────────────────────────────────────────────────────────────

def depth_mm(z):
    """Z in metres → the 16-bit sample: millimetres, rounded; 0 for nothing (≤ 0, not finite); 65535 at the cap."""
    if not (z > 0) or not math.isfinite(z):
        return 0
    return max(1, min(DEPTH_MAX_MM, int(round(z * 1000))))


def png16(width, height, rows, text=None):
    """A 16-bit greyscale PNG. rows: `height` byte strings, each `width` big-endian uint16 samples, top row first."""
    def chunk(kind, data):
        c = struct.pack(">I", len(data)) + kind + data
        return c + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + r for r in rows)
    out = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 16, 0, 0, 0, 0))
    for k, v in (text or {}).items():
        out += chunk(b"tEXt", k.encode("latin-1") + b"\x00" + v.encode("latin-1"))
    return out + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")


DEPTH_NOTE = "Z-depth (along the camera's view axis) in millimetres; 0 = nothing (sky); 65535 = 65.535 m or more"


def depth_png_from_metres(width, height, z_rows_top_first):
    """Pure Python: rows of Z in metres (top first) → the depth PNG (tests; render_scene.py uses numpy for speed)."""
    rows = [struct.pack(f">{width}H", *(depth_mm(z) for z in row)) for row in z_rows_top_first]
    return png16(width, height, rows, {"mux:depth": DEPTH_NOTE})


def read_png16(data):
    """(width, height, [[samples]] top first, text) of a 16-bit greyscale PNG written by png16 (tests)."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    i, idat, text = 8, b"", {}
    w = h = 0
    while i < len(data):
        n = struct.unpack(">I", data[i:i + 4])[0]
        kind, body = data[i + 4:i + 8], data[i + 8:i + 8 + n]
        if kind == b"IHDR":
            w, h, bd, ct = struct.unpack(">IIBB", body[:10])
            assert bd == 16 and ct == 0, "not 16-bit greyscale"
        elif kind == b"IDAT":
            idat += body
        elif kind == b"tEXt":
            k, v = body.split(b"\x00", 1)
            text[k.decode("latin-1")] = v.decode("latin-1")
        i += 12 + n
    raw = zlib.decompress(idat)
    stride = 1 + 2 * w
    rows = []
    for y in range(h):
        line = raw[y * stride:(y + 1) * stride]
        assert line[0] == 0, "only filter 0 is read here"
        rows.append(list(struct.unpack(f">{w}H", line[1:])))
    return w, h, rows, text
