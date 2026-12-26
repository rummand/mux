"""The contract of mux's body routes for Thread (docs/body-fit.md): checks a request before any work starts.

  POST /v1/scenes/bodies/fit  {images_b64: [1..4], hints?: {height_cm, age_years, macros, weights}}
       -> 202 {id}; GET .../{id} -> {status, result?: {macros, targets, measurements, photos, overlays_b64}}
  POST /v1/scenes/bodies      {macros?, targets?, dials?: true} -> 202 {id}; GET .../{id}/glb -> model/gltf-binary

Adults only: an age under 18 (MakeHuman 0.34375) in macros or hints is refused here (AgeFloorError, HTTP 422), and a
fit that lands at the floor is refused by fit_body.py, never clamped. Photos are checked by their magic bytes only;
nothing about them is logged. Standard library plus body_model (numpy).
"""
import base64, binascii, math, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import body_model as bm  # noqa: E402

MAX_IMAGES = 4
MAX_IMAGE_BYTES = 6 * 1024 * 1024
MIN_IMAGE_BYTES = 1024
HEIGHT_CM = (120.0, 230.0)
AgeFloorError = bm.AgeFloorError


def _image(s, i):
    if not isinstance(s, str) or not s:
        raise ValueError(f"images_b64[{i}]: a base64 string")
    if s.startswith("data:"):
        s = s.split(",", 1)[-1]
    try:
        b = base64.b64decode(s, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError(f"images_b64[{i}]: not base64") from None
    if len(b) < MIN_IMAGE_BYTES or len(b) > MAX_IMAGE_BYTES:
        raise ValueError(f"images_b64[{i}]: {len(b)} bytes; 1 kB to 6 MB")
    if b[:3] == b"\xff\xd8\xff": kind = "jpg"
    elif b[:8] == b"\x89PNG\r\n\x1a\n": kind = "png"
    elif b[:4] == b"RIFF" and b[8:12] == b"WEBP": kind = "webp"
    else: raise ValueError(f"images_b64[{i}]: JPEG, PNG or WebP")
    return kind, b


def _num(v, name, lo, hi):
    try: f = float(v)
    except (TypeError, ValueError): raise ValueError(f"{name}: a number") from None
    if not math.isfinite(f) or f < lo or f > hi: raise ValueError(f"{name}: {lo} to {hi}")
    return f


def validate_hints(h):
    if h is None: return {}
    if not isinstance(h, dict): raise ValueError("hints: an object")
    unknown = set(h) - {"height_cm", "age_years", "macros", "weights", "iters"}
    if unknown: raise ValueError(f"hints: unknown {sorted(unknown)[0]}")
    out = {}
    if "height_cm" in h: out["height_cm"] = _num(h["height_cm"], "hints.height_cm", *HEIGHT_CM)
    if "age_years" in h:
        a = _num(h["age_years"], "hints.age_years", 0, 90)
        if a < 18: raise AgeFloorError("hints.age_years is under 18; refused")
        out["age_years"] = a
    if "macros" in h: out["macros"] = bm.clean_macros(h["macros"])           # refuses an age under 18
    if "weights" in h:
        w = h["weights"]
        if not isinstance(w, dict) or len(w) > MAX_IMAGES: raise ValueError("hints.weights: {photo index: weight}")
        out["weights"] = {str(k): _num(v, f"hints.weights.{k}", 0, 1) for k, v in w.items()}
    if "iters" in h: out["iters"] = int(_num(h["iters"], "hints.iters", 50, 800))
    return out


def validate_fit(body):
    """POST /v1/scenes/bodies/fit -> {"images": [(kind, bytes)], "hints": {...}}."""
    if not isinstance(body, dict): raise ValueError("an object")
    unknown = set(body) - {"images_b64", "hints"}
    if unknown: raise ValueError(f"unknown field {sorted(unknown)[0]}")
    imgs = body.get("images_b64")
    if not isinstance(imgs, list) or not 1 <= len(imgs) <= MAX_IMAGES: raise ValueError("images_b64: 1 to 4 photos")
    return {"images": [_image(s, i) for i, s in enumerate(imgs)], "hints": validate_hints(body.get("hints"))}


def validate_build(body):
    """POST /v1/scenes/bodies -> {"macros", "targets", "dials"} (the export job for export_body.py)."""
    if not isinstance(body, dict): raise ValueError("an object")
    unknown = set(body) - {"macros", "targets", "dials"}
    if unknown: raise ValueError(f"unknown field {sorted(unknown)[0]}")
    d = body.get("dials", True)
    if not isinstance(d, bool): raise ValueError("dials: true or false")
    return {"macros": bm.clean_macros(body.get("macros") or {}), "targets": bm.clean_targets(body.get("targets") or {}), "dials": d}
