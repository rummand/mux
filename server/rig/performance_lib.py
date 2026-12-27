"""A Performer take (Thread's Character and performance) → the job render_performance.py renders. Standard library only:
the scene server imports it to check a request and sample it; Blender's own Python imports it for the gain mapping.
docs/performer-render.md has the long form.

A take is {fps, seconds, tracks: {control: [[t_seconds, value, ease?], ...]}}. Controls are the 52 ARKit face units
(arkit52.txt, 0..1), head.yaw / head.pitch / head.roll (degrees, ±45) and gaze.x / gaze.y (-1..1). Each track is
sampled on every frame; the ease on a key shapes the way from that key to the next.

A take may carry body motion: take.body = {motion: "<id>", start?: seconds, rate?: 0.5..2, on_spot?: bool} (a clip
from the motion library, server/scene/motions.py) or {clip: {mux.motion/1}, on_spot?} (motion_lib.py's format, e.g.
one learned from a video). With a body the whole Performer is rendered in a room (render_walk.py; framing "full-body"
by default, or "medium", "head-and-shoulders", "face" with a camera that follows her head; default size 1344x768).
Face tracks ride on a body: the ARKit units drive the full body's face shapes, head.* turns add to the clip's own
neck and head (held to her range), gaze moves the eyes. take.body_shape = {macros, targets} shapes her (MakeHuman's
macro dials and region targets, as body fit gives them; age under 18 refused); without it she is the default body.

Directions (as the camera sees the Performer, which faces the camera):
  head.yaw   + turns the face to the character's left (the picture's right)
  head.pitch + lifts the chin (looks up)
  head.roll  + tilts the top of the head to the character's left (the picture's right)
  gaze.x     + both eyes to the character's left (the picture's right): eyeLookOutLeft and eyeLookInRight
  gaze.y     + both eyes up: eyeLookUpLeft and eyeLookUpRight
"""
import math, os

here = os.path.dirname(os.path.abspath(__file__))
ARKIT = tuple(open(os.path.join(here, "arkit52.txt")).read().split())
HEAD = ("head.yaw", "head.pitch", "head.roll")
GAZE = ("gaze.x", "gaze.y")
CONTROLS = ARKIT + HEAD + GAZE
EASES = ("linear", "easeIn", "easeOut", "easeInOut", "hold")
FRAMINGS = ("head-and-shoulders", "face", "full-body", "medium")
BODY_FRAMINGS = ("full-body", "medium")        # only with a body: the head-only Performer has no legs to show
# Thread's own body keys (motionStore.ts MOTION_CONTROLS): mux takes the motion itself (take.body) and retargets it
THREAD_BODY_KEYS = ("hipsY", "spineBend", "spineTwist", "spineSide") + tuple(
    f"{k}{a}" for k in ("handLeft", "handRight", "footLeft", "footRight") for a in "XYZ")
# body_model.py's names (it needs numpy; these are checked against it by test_performance_lib.py)
SHAPE_MACROS = ("gender", "age", "muscle", "weight", "height", "proportions", "cupsize", "firmness")
SHAPE_RACES = ("african", "asian", "caucasian")
SHAPE_TARGETS = ("shoulders", "chest", "waist", "hips", "thighs", "calves", "upperArms", "neck", "upperLegLength",
                 "lowerLegLength", "upperArmLength", "lowerArmLength", "neckHeight")
AGE_FLOOR = 0.34375                            # MakeHuman's age dial for 18 years: a younger body is refused
QUALITIES = ("draft", "final")
HEAD_MAX_DEG = 45.0
MAX_KEYS_PER_TRACK = 600
MAX_KEYS = 20000

# ── The gain: Thread's 0..1 weight → the MakeHuman faceunits01 shape key's value ─────────────────────────────────────
# MakeHuman's face units are gentler than a phone's ARKit, so a weight is scaled by GAIN with the slider opened to 2;
# the tongue unit barely leaves the mouth at 1, so tongueOut alone goes ×3 up to 3. Thread's browser Performer must
# use the same mapping (docs/performer-render.md), or its preview and this render disagree.
GAIN = 1.6
TOP = 2.0
TONGUE_GAIN = 3.0
TONGUE_TOP = 3.0


def slider_top(name):
    return TONGUE_TOP if name == "tongueOut" else TOP


def shape_value(name, w, gain=GAIN):
    """The shape key value for a weight `w` (0..1) of the ARKit unit `name`."""
    g = TONGUE_GAIN if name == "tongueOut" else gain
    return min(slider_top(name), g * float(w))


# ── Framing: how much of the body's height the picture shows, and where its middle sits under the top of the head ───
# head-and-shoulders is the render the owner liked (2026-12-26: span 0.2 of the height, centred half a span down)
FRAMING = {"head-and-shoulders": {"span": 0.2, "centre": 0.5}, "face": {"span": 0.14, "centre": 0.52}}
EEVEE_SAMPLES = {"draft": 16, "final": 64}


class BadInput(ValueError):
    pass


def _num(v, field):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise BadInput(f"{field} must be a number")
    return float(v)


def parse_size(s):
    if not isinstance(s, str) or "x" not in s:
        raise BadInput('size must be "WIDTHxHEIGHT", e.g. "768x1344"')
    try:
        w, h = (int(x) for x in s.lower().split("x"))
    except ValueError:
        raise BadInput('size must be "WIDTHxHEIGHT", e.g. "768x1344"') from None
    for v, side in ((w, "width"), (h, "height")):
        if v % 64 or not 256 <= v <= 2048:
            raise BadInput(f"size: the {side} must be a multiple of 64 from 256 to 2048 (got {v})")
    return w, h


def _range(name):
    if name in HEAD:
        return -HEAD_MAX_DEG, HEAD_MAX_DEG, f"degrees from -{HEAD_MAX_DEG:g} to {HEAD_MAX_DEG:g}"
    if name in GAZE:
        return -1.0, 1.0, "from -1 to 1"
    return 0.0, 1.0, "from 0 to 1"


def validate_track(name, keys, seconds):
    field = f"take.tracks.{name}"
    if not isinstance(keys, list) or not keys:
        raise BadInput(f"{field} must be a list of keys [[t_seconds, value, ease?], ...]")
    if len(keys) > MAX_KEYS_PER_TRACK:
        raise BadInput(f"{field}: at most {MAX_KEYS_PER_TRACK} keys a track")
    lo, hi, words = _range(name)
    out, last = [], None
    for i, k in enumerate(keys):
        kf = f"{field}[{i}]"
        if not isinstance(k, list) or len(k) not in (2, 3):
            raise BadInput(f"{kf} must be [t_seconds, value] or [t_seconds, value, ease]")
        t = _num(k[0], f"{kf} time")
        if not 0 <= t <= seconds:
            raise BadInput(f"{kf} time must be from 0 to the take's seconds ({seconds:g})")
        if last is not None and t <= last:
            raise BadInput(f"{kf} time must come after the key before it ({last:g} s)")
        v = _num(k[1], f"{kf} value")
        if not lo <= v <= hi:
            raise BadInput(f"{kf} value must be {words} (got {v:g})")
        ease = k[2] if len(k) == 3 else "linear"
        if ease not in EASES:
            raise BadInput(f"{kf} ease must be one of {', '.join(EASES)}")
        out.append((t, v, ease))
        last = t
    return out


def validate(b):
    """The request body → what a job needs. BadInput (400) names the field that is wrong."""
    if not isinstance(b, dict):
        raise BadInput("the body must be a JSON object")
    take = b.get("take")
    if not isinstance(take, dict):
        raise BadInput("take is required: {fps, seconds, tracks: {control: [[t_seconds, value, ease?], ...]}}")
    fps = take.get("fps", 24)
    if isinstance(fps, bool) or not isinstance(fps, (int, float)) or fps != int(fps) or not 12 <= fps <= 30:
        raise BadInput("take.fps must be a whole number from 12 to 30")
    seconds = _num(take.get("seconds"), "take.seconds") if take.get("seconds") is not None else None
    if seconds is None:
        raise BadInput("take.seconds is required: from 1 to 10")
    if not 1 <= seconds <= 10:
        raise BadInput("take.seconds must be from 1 to 10")
    tracks = take.get("tracks", {})
    if not isinstance(tracks, dict):
        raise BadInput("take.tracks must be an object {control: [[t_seconds, value, ease?], ...]}")
    clean, total = {}, 0
    for name, keys in tracks.items():
        if name in THREAD_BODY_KEYS:
            raise BadInput(f"take.tracks.{name} is one of Thread's body keys: send the motion itself as take.body "
                           "{motion, start, rate, on_spot} and mux retargets it")
        if name not in CONTROLS:
            raise BadInput(f"take.tracks.{name} is not a control: the 52 ARKit names (e.g. jawOpen, eyeBlinkLeft), "
                           f"{', '.join(HEAD)}, {', '.join(GAZE)}")
        clean[name] = validate_track(name, keys, seconds)
        total += len(clean[name])
    if total > MAX_KEYS:
        raise BadInput(f"take.tracks: at most {MAX_KEYS} keys in all")
    body = validate_body(take.get("body"))
    shape = validate_shape(take.get("body_shape"))
    if shape and not body:
        raise BadInput("take.body_shape goes with take.body: the head-and-shoulders Performer keeps its own body")
    w, h = parse_size(b.get("size", "1344x768" if body else "768x1344"))
    framing = b.get("framing", "full-body" if body else "head-and-shoulders")
    if framing not in FRAMINGS:
        raise BadInput(f"framing must be one of {', '.join(FRAMINGS)}")
    if framing in BODY_FRAMINGS and not body:
        raise BadInput(f"framing {framing} goes with take.body")
    quality = b.get("quality", "final")
    if quality not in QUALITIES:
        raise BadInput(f"quality must be one of {', '.join(QUALITIES)}")
    out = {"fps": int(fps), "seconds": seconds, "frames": max(1, int(round(seconds * fps))), "tracks": clean,
           "size": [w, h], "framing": framing, "quality": quality}
    if body:
        out["body"] = body
    if shape:
        out["body_shape"] = shape
    return out


def validate_shape(sh):
    """take.body_shape → {macros, targets}, checked by name and range; an age under 18 is refused, never raised."""
    if sh is None:
        return None
    if not isinstance(sh, dict):
        raise BadInput("take.body_shape must be {macros: {...}, targets: {...}}")
    unknown = set(sh) - {"macros", "targets"}
    if unknown:
        raise BadInput(f"take.body_shape.{sorted(unknown)[0]} is not a field: macros or targets")
    macros, targets = sh.get("macros") or {}, sh.get("targets") or {}
    if not isinstance(macros, dict) or not isinstance(targets, dict):
        raise BadInput("take.body_shape.macros and .targets must be objects")
    out_m, out_t = {}, {}
    for k, v in macros.items():
        f = f"take.body_shape.macros.{k}"
        if k == "race":
            if not isinstance(v, dict) or set(v) - set(SHAPE_RACES):
                raise BadInput(f"{f} must be {{african, asian, caucasian}} weights")
            r = {x: _num(v.get(x, 0), f"{f}.{x}") for x in SHAPE_RACES}
            if any(x < 0 for x in r.values()) or sum(r.values()) <= 0:
                raise BadInput(f"{f}: weights from 0, not all 0")
            out_m["race"] = {x: r[x] / sum(r.values()) for x in SHAPE_RACES}
            continue
        if k not in SHAPE_MACROS:
            raise BadInput(f"{f} is not a dial: {', '.join(SHAPE_MACROS)}, race")
        x = _num(v, f)
        if not 0 <= x <= 1:
            raise BadInput(f"{f} must be from 0 to 1")
        out_m[k] = x
    if out_m.get("age", 0.5) < AGE_FLOOR - 1e-9:
        raise BadInput(f"take.body_shape.macros.age is under 18 years ({AGE_FLOOR}): refused")
    for k, v in targets.items():
        f = f"take.body_shape.targets.{k}"
        if k not in SHAPE_TARGETS:
            raise BadInput(f"{f} is not a target: {', '.join(SHAPE_TARGETS)}")
        x = _num(v, f)
        if not -1 <= x <= 1:
            raise BadInput(f"{f} must be from -1 to 1")
        out_t[k] = x
    return {"macros": out_m, "targets": out_t}


def validate_body(body):
    """take.body → {motion, start?, rate} or {clip} (the clip itself is checked by the scene server with motion_lib)."""
    if body is None:
        return None
    if not isinstance(body, dict):
        raise BadInput("take.body must be {motion: id, start?, rate?} or {clip: {format: 'mux.motion/1', ...}}")
    unknown = set(body) - {"motion", "start", "rate", "clip", "on_spot"}
    if unknown:
        raise BadInput(f"take.body.{sorted(unknown)[0]} is not a field: motion, start, rate, on_spot or clip")
    on_spot = body.get("on_spot", False)
    if not isinstance(on_spot, bool):
        raise BadInput("take.body.on_spot must be true or false")
    if ("motion" in body) == ("clip" in body):
        raise BadInput("take.body needs one of motion (an id from GET /v1/scenes/motions) or clip")
    if "clip" in body:
        if not isinstance(body["clip"], dict):
            raise BadInput("take.body.clip must be a mux.motion/1 clip object")
        if "start" in body or "rate" in body:
            raise BadInput("take.body.start and rate go with motion, not clip")
        return {"clip": body["clip"], "on_spot": on_spot}
    m = body["motion"]
    if not isinstance(m, str) or not 1 <= len(m) <= 64:
        raise BadInput("take.body.motion must be a motion id, e.g. cmu-142_18")
    out = {"motion": m, "rate": 1.0, "on_spot": on_spot}
    if body.get("start") is not None:
        out["start"] = _num(body["start"], "take.body.start")
        if not 0 <= out["start"] <= 3600:
            raise BadInput("take.body.start must be from 0 to 3600 seconds")
    if body.get("rate") is not None:
        out["rate"] = _num(body["rate"], "take.body.rate")
        if not 0.5 <= out["rate"] <= 2:
            raise BadInput("take.body.rate must be from 0.5 to 2")
    return out


# ── Sampling ─────────────────────────────────────────────────────────────────────────────────────────────────────

def ease(kind, u):
    """The share of the way from one key to the next at `u` (0..1) of the time between them."""
    u = min(1.0, max(0.0, u))
    if kind == "hold":
        return 0.0
    if kind == "easeIn":
        return u * u
    if kind == "easeOut":
        return u * (2 - u)
    if kind == "easeInOut":
        return 2 * u * u if u < 0.5 else 1 - 2 * (1 - u) ** 2
    return u


def sample(keys, t):
    """A track's value at time `t`: the first key's value before it, the last one's after it, eased between."""
    if t <= keys[0][0]:
        return keys[0][1]
    if t >= keys[-1][0]:
        return keys[-1][1]
    for (t0, v0, e0), (t1, v1, _) in zip(keys, keys[1:]):
        if t0 <= t < t1:
            return v0 + (v1 - v0) * ease(e0, (t - t0) / (t1 - t0))
    return keys[-1][1]


def gaze_units(x, y):
    """gaze.x / gaze.y (-1..1) → the eight eyeLook units (0..1)."""
    out = dict.fromkeys(("eyeLookOutLeft", "eyeLookInLeft", "eyeLookInRight", "eyeLookOutRight",
                         "eyeLookUpLeft", "eyeLookUpRight", "eyeLookDownLeft", "eyeLookDownRight"), 0.0)
    if x > 0:
        out["eyeLookOutLeft"] = out["eyeLookInRight"] = x
    elif x < 0:
        out["eyeLookInLeft"] = out["eyeLookOutRight"] = -x
    if y > 0:
        out["eyeLookUpLeft"] = out["eyeLookUpRight"] = y
    elif y < 0:
        out["eyeLookDownLeft"] = out["eyeLookDownRight"] = -y
    return out


def frames(req):
    """Every frame's face weights ({unit: 0..1}, every unit the take moves, on every frame) and head angles
    ([yaw, pitch, roll] in degrees, or None when the take has no head track). Frame i is at i / fps seconds."""
    tracks, fps = req["tracks"], req["fps"]
    units = [n for n in ARKIT if n in tracks]
    has_gaze = any(n in tracks for n in GAZE)
    if has_gaze:
        units = [n for n in ARKIT if n in tracks or n.startswith("eyeLook")]
    has_head = any(n in tracks for n in HEAD)
    face, head = [], [] if has_head else None
    for i in range(req["frames"]):
        t = i / fps
        w = {n: sample(tracks[n], t) for n in units if n in tracks}
        if has_gaze:
            g = gaze_units(sample(tracks["gaze.x"], t) if "gaze.x" in tracks else 0.0,
                           sample(tracks["gaze.y"], t) if "gaze.y" in tracks else 0.0)
            for n, v in g.items():
                w[n] = max(w.get(n, 0.0), v)
        face.append({n: round(w.get(n, 0.0), 5) for n in units})
        if has_head:
            head.append([round(sample(tracks[n], t), 4) if n in tracks else 0.0 for n in HEAD])
    return face, head


def job_spec(req, out_dir):
    """What render_performance.py reads (job.json): Blender frames from 1, every frame keyed."""
    face, head = frames(req)
    f = FRAMING[req["framing"]]
    spec = {"frames": req["frames"], "fps": req["fps"], "size": "x".join(map(str, req["size"])),
            "keys": {str(i + 1): w for i, w in enumerate(face)}, "span": f["span"], "centre": f["centre"],
            "samples": EEVEE_SAMPLES[req["quality"]], "blend": False, "out": out_dir}
    if head is not None:
        spec["head"] = {str(i + 1): a for i, a in enumerate(head)}
    return spec


# Where the camera stands for each framing of a body take: lens (mm, 24 mm sensor high), how much of her shows from
# top to bottom (m), and what it centres on (full-body follows the pelvis; else a bone's head plus aim_dz metres up)
BODY_CAMERA = {"full-body": {"lens": 35, "camera_distance": 4.0, "camera_height": 1.0, "camera_tilt": 1.5},
               "medium": {"lens": 50, "view_m": 1.15, "aim": "spine_03", "aim_dz": 0.12},
               "head-and-shoulders": {"lens": 85, "view_m": 0.55, "aim": "neck_01", "aim_dz": 0.06},
               "face": {"lens": 85, "view_m": 0.34, "aim": "head", "aim_dz": 0.04}}


def body_job_spec(req, out_dir, clip):
    """What render_walk.py reads for a take with a body: the clip, the room, a camera for the framing, the face keys
    and head turns per frame (Blender frames from 1) and the body's shape."""
    face, head = frames(req)
    spec = {"fps": req["fps"], "seconds": req["seconds"], "size": "x".join(map(str, req["size"])), "clip": clip,
            "framing": req["framing"], **BODY_CAMERA[req["framing"]], "hair": ["bun", "ponytail"],
            "samples": EEVEE_SAMPLES[req["quality"]], "out": out_dir, "on_spot": bool(req["body"].get("on_spot")),
            "gain": GAIN}
    shape = req.get("body_shape") or {}
    spec["macros"] = shape.get("macros") or {}
    spec["targets"] = shape.get("targets") or {}
    if req["tracks"]:
        spec["keys"] = {str(i + 1): w for i, w in enumerate(face)}
    if head is not None:
        spec["head"] = {str(i + 1): a for i, a in enumerate(head)}
    return spec


def head_matrix(yaw, pitch, roll):
    """The head's turn in Blender's world (Z up, the Performer facing -Y, its left at +X) as a 3×3 row-major matrix:
    yaw about Z, then pitch about X, then roll about Y (R = Rz(yaw) · Rx(-pitch) · Ry(roll))."""
    y, p, r = (math.radians(a) for a in (yaw, -pitch, roll))
    rz = [[math.cos(y), -math.sin(y), 0], [math.sin(y), math.cos(y), 0], [0, 0, 1]]
    rx = [[1, 0, 0], [0, math.cos(p), -math.sin(p)], [0, math.sin(p), math.cos(p)]]
    ry = [[math.cos(r), 0, math.sin(r)], [0, 1, 0], [-math.sin(r), 0, math.cos(r)]]
    mul = lambda a, b: [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]  # noqa: E731
    return mul(mul(rz, rx), ry)


def neck_weight(z, top, height):
    """How much a point at height `z` turns with the head: 0 below the neck's base, 1 from the jaw up, smooth between."""
    lo, hi = top - NECK_LO * height, top - NECK_HI * height
    u = min(1.0, max(0.0, (z - lo) / (hi - lo)))
    return u * u * (3 - 2 * u)


# The neck, as shares of the body's height under the top of the head (MakeHuman's default body: the head is ~13 % of
# it): the head turns about a pivot at NECK_PIVOT, fully above NECK_HI, not at all below NECK_LO
NECK_LO, NECK_HI, NECK_PIVOT = 0.19, 0.14, 0.165
