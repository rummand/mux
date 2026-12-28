"""Faces for mux: how alike the faces in some pictures are to a reference face, and how old they look.

Thread's Train a LoRA workflow (its Pick node) asks this of every training candidate: is it the reference's face, and
could the person be under 24? Contract, licence, rules and measurements: docs/faces.md. In short:

- InsightFace `buffalo_l` (SCRFD-10G detection, ArcFace R50 on WebFace600K, genderage, the 68-point 1k3d68 landmarks)
  and a second opinion, AdaFace IR-101 on WebFace12M (exported to ONNX by adaface_export.py), in onnxruntime, CPU by
  default (`MUX_FACES_PROVIDERS=CoreMLExecutionProvider,CPUExecutionProvider` to try the Neural Engine). Both are for
  non-commercial research only: allowed under the owner's rule (we are research); docs/faces.md has the terms.
- Per-feature measurements (face width, jaw, nose, mouth, lips, eyes, brows) from the 68 landmarks, each a ratio to
  the distance between the eyes, given only as a % difference from the reference's; never the landmarks themselves.
- Only the pictures in the request are compared with each other. No database, no gallery, no identification.
- Nothing about a picture is logged or kept: not its size, not a box, not an embedding. Embeddings never leave this
  process; the answer holds scores, boxes and ages only. Pictures live in memory for the request.
- One request at a time (a lock; another waits up to MUX_FACES_WAIT_S, then hears `busy`); inside one, the pictures
  are read and searched for faces on MUX_FACES_WORKERS threads, and the faces are embedded and aged in batches.
- The models load on first use and are let go after MUX_FACES_IDLE_MIN idle minutes (or on mux's POST /admin/unload).
- A picture is scored as it is given: nothing here retouches, crops for looks or pastes anything.

Runs in ~/.mux/faces/venv (deploy/faces.sh), launchd agent com.mux.faces on 127.0.0.1:8355.

  POST /v1/faces/compare  {reference: [b64 × 1–3], candidates: [b64 × 1–64], min_face_px?}
  POST /v1/faces/analyze  {images: [b64 × 1–64]} or {image: b64}, min_face_px?
  GET  /health, /v1/models; POST /admin/unload
"""
import base64, binascii, io, json, math, os, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import mux_governed  # noqa: E402  server/mux_governed.py: the /health fields and POST /admin/unload

PORT = int(os.environ.get("MUX_FACES_PORT", "8355"))
MODEL_ID = os.environ.get("MUX_FACES_MODEL", "faces-buffalo-l")
ROOT = os.path.expanduser(os.environ.get("MUX_FACES_ROOT", "~/.mux/models/faces-buffalo-l"))
PROVIDERS = [p.strip() for p in os.environ.get("MUX_FACES_PROVIDERS", "CPUExecutionProvider").split(",") if p.strip()]
IDLE_MIN = float(os.environ.get("MUX_FACES_IDLE_MIN", "10"))
WAIT_S = float(os.environ.get("MUX_FACES_WAIT_S", "120"))
WORKERS = max(1, int(os.environ.get("MUX_FACES_WORKERS", "4")))
SHARP = float(os.environ.get("MUX_FACES_SHARP", "40"))       # Laplacian variance on the 112-px face: below it, blurred
MAX_BODY = 160 * 1024 * 1024
MAX_IMAGE_BYTES = 20 * 1024 * 1024                              # one picture, decoded from base64
MAX_PIXELS = 50_000_000                                         # a 48 MP photo fits, a decompression bomb does not
WORK_SIDE = 1600                                                # faces are found and read on the picture at most this big
MAX_REFERENCE, MAX_CANDIDATES, MAX_ANALYZE = 3, 64, 64
DET_MIN = 0.5                                                   # SCRFD's score below which a box is not a face
DEFAULT_MIN_FACE_PX = 40                                        # a smaller face is counted but not scored
AGE_BAR = 24                                                    # under it (or unsure) a face is under_age_suspected
FILES = ("det_10g.onnx", "w600k_r50.onnx", "genderage.onnx")    # the three buffalo_l models it cannot work without
LANDMARKS = "1k3d68.onnx"                                       # buffalo_l's 68-point landmarks: the features (optional)
ADAFACE = os.path.expanduser(os.environ.get("MUX_FACES_ADAFACE", "~/.mux/models/faces-adaface/adaface_ir101_webface12m.onnx"))
TURNED = 0.12                                                   # |yaw| over this (nose tip off the eyes' middle, in IODs): shape not comparable
NEED_GB = 1.5


class BadInput(ValueError):
    pass


class Busy(Exception):
    pass


class NoReferenceFace(ValueError):
    pass


# ── pictures ────────────────────────────────────────────────────────────────────────────────────────────────────

def b64(value, what):
    if not isinstance(value, str) or not value:
        raise BadInput(f"{what} must be a base64 picture")
    if value.startswith("data:"):
        value = value.split(",", 1)[-1]
    if len(value) > MAX_IMAGE_BYTES * 4 // 3 + 8:
        raise BadInput(f"{what} is over {MAX_IMAGE_BYTES // 1024 // 1024} MB")
    try:
        return base64.b64decode(value, validate=False)
    except (binascii.Error, ValueError):
        raise BadInput(f"{what} is not base64")


def decode(data):
    """Bytes → (BGR array at most WORK_SIDE on its long side, scale from it back to the upright picture's pixels,
    the upright picture's width and height). EXIF orientation applied: boxes are in the picture as it is seen."""
    import numpy as np
    from PIL import Image, ImageOps
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    try:
        im = Image.open(io.BytesIO(data))
        if im.width * im.height > MAX_PIXELS:
            raise BadInput("over 50 megapixels")
        im = ImageOps.exif_transpose(im).convert("RGB")
    except BadInput:
        raise
    except Exception:  # noqa: BLE001 – the kind of failure, never the picture
        raise BadInput("not a picture this server can read (JPEG, PNG or WebP)")
    w, h = im.size
    scale = 1.0
    if max(w, h) > WORK_SIDE:
        scale = max(w, h) / WORK_SIDE
        im = im.resize((max(1, round(w / scale)), max(1, round(h / scale))), Image.LANCZOS)
    return np.ascontiguousarray(np.asarray(im)[:, :, ::-1]), scale, w, h


# ── the models ──────────────────────────────────────────────────────────────────────────────────────────────────

class Buffalo:
    """buffalo_l's detector, ArcFace and genderage, called directly so faces can be embedded and aged in batches."""

    def __init__(self, root=ROOT, providers=PROVIDERS):
        d = os.path.join(root, "models", "buffalo_l")
        missing = [f for f in FILES if not os.path.isfile(os.path.join(d, f))]
        if missing:  # never let insightface download anything: the weights come from deploy/faces.sh only
            raise FileNotFoundError(f"buffalo_l is not in {d} (missing {', '.join(missing)}): run deploy/faces.sh --install")
        import onnxruntime
        from insightface.model_zoo import model_zoo
        onnxruntime.set_default_logger_severity(3)
        ctx = 0 if any(p != "CPUExecutionProvider" for p in providers) else -1
        get = lambda f: model_zoo.get_model(os.path.join(d, f), providers=providers, provider_options=[{} for _ in providers])  # noqa: E731
        self.det, self.rec, self.ga = get(FILES[0]), get(FILES[1]), get(FILES[2])
        self.det.prepare(ctx, input_size=(640, 640), det_thresh=DET_MIN)
        self.rec.prepare(ctx)
        self.ga.prepare(ctx)
        # The two optional parts: without them the answer says adaface/features null, ArcFace and age as before
        self.lmk = None
        if os.path.isfile(os.path.join(d, LANDMARKS)):
            self.lmk = get(LANDMARKS)
            self.lmk.prepare(ctx)
        self.ada = None
        if os.path.isfile(ADAFACE):
            self.ada = onnxruntime.InferenceSession(ADAFACE, providers=providers)
            self.ada_in = self.ada.get_inputs()[0].name
        print(f"faces: landmarks {'on' if self.lmk else 'off (no ' + LANDMARKS + ')'}, AdaFace {'on' if self.ada else 'off (no ' + ADAFACE + ')'}", file=sys.stderr, flush=True)

    def detect(self, bgr):
        """→ [(box x1 y1 x2 y2, det score, 5 landmarks)] in bgr's pixels."""
        boxes, kps = self.det.detect(bgr, input_size=(640, 640))
        return [(boxes[i, :4].tolist(), float(boxes[i, 4]), kps[i]) for i in range(boxes.shape[0])]

    def embed(self, crops):
        """[(bgr, landmarks)] → unit ArcFace embeddings, one batch."""
        import numpy as np
        from insightface.utils import face_align
        if not crops:
            return []
        al = [face_align.norm_crop(img, landmark=k, image_size=self.rec.input_size[0]) for img, k in crops]
        out = []
        for i in range(0, len(al), 32):
            out.extend(self.rec.get_feat(al[i:i + 32]))
        return [unit(np.asarray(v, dtype=np.float32)) for v in out]

    def embed_ada(self, crops):
        """[(bgr, landmarks)] → unit AdaFace embeddings (or None without the model): the same 5-point 112-px alignment
        as ArcFace, RGB, (x/255 − 0.5)/0.5, as CVLFace's release of the model expects."""
        import numpy as np
        from insightface.utils import face_align
        if self.ada is None or not crops:
            return [None] * len(crops)
        al = np.stack([face_align.norm_crop(img, landmark=k, image_size=112)[:, :, ::-1] for img, k in crops]).astype(np.float32)
        x = np.ascontiguousarray(((al / 255.0 - 0.5) / 0.5).transpose(0, 3, 1, 2))
        out = []
        for i in range(0, len(x), 16):
            out.extend(self.ada.run(None, {self.ada_in: x[i:i + 16]})[0])
        return [unit(np.asarray(v, dtype=np.float32)) for v in out]

    def landmarks(self, crops):
        """[(bgr, box)] → the 68 iBUG points (x, y in bgr's pixels) of each face, or None without the model."""
        import numpy as np
        from insightface.app.common import Face
        if self.lmk is None:
            return [None] * len(crops)
        out = []
        for img, b in crops:
            f = Face(bbox=np.asarray(b, dtype=np.float32))
            out.append(np.asarray(self.lmk.get(img, f))[:, :2].astype(np.float64))
        return out

    def age(self, crops):
        """[(bgr, box)] → [(age, spread)]: genderage on the face and on its mirror image, one batch; the mean is the
        age, the difference between the two readings how unsure it is (the model gives no confidence of its own)."""
        import cv2
        import numpy as np
        from insightface.utils import face_align
        if not crops:
            return []
        size = self.ga.input_size[0]
        al = []
        for img, b in crops:
            w, h = b[2] - b[0], b[3] - b[1]
            a, _ = face_align.transform(img, ((b[2] + b[0]) / 2, (b[3] + b[1]) / 2), size, size / (max(w, h) * 1.5), 0)
            al += [a, np.ascontiguousarray(a[:, ::-1])]
        blob = cv2.dnn.blobFromImages(al, 1.0 / self.ga.input_std, (size, size), (self.ga.input_mean,) * 3, swapRB=True)
        pred = self.ga.session.run(self.ga.output_names, {self.ga.input_name: blob})[0]
        ages = [float(p[2]) * 100 for p in pred]
        return [((ages[2 * i] + ages[2 * i + 1]) / 2, abs(ages[2 * i] - ages[2 * i + 1])) for i in range(len(crops))]


def unit(v):
    import numpy as np
    return v / (float(np.linalg.norm(v)) + 1e-9)


def blur_of(bgr, box):
    """Variance of the Laplacian of the face resized to 112 px: higher is sharper. None for a box off the picture."""
    import cv2
    x1, y1, x2, y2 = (int(round(v)) for v in box)
    h, w = bgr.shape[:2]
    x1, y1, x2, y2 = max(0, x1), max(0, y1), min(w, x2), min(h, y2)
    if x2 - x1 < 4 or y2 - y1 < 4:
        return None
    g = cv2.cvtColor(cv2.resize(bgr[y1:y2, x1:x2], (112, 112), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    return round(float(cv2.Laplacian(g, cv2.CV_64F).var()), 1)


def age_confidence(face_px, det, spread):
    if face_px < 64 or det < 0.6 or spread > 8:
        return "low"
    if face_px >= 112 and det >= 0.75 and spread <= 4:
        return "high"
    return "medium"


# ── the features: shape from the 68 landmarks ──────────────────────────────────────────────────────────────────

# Each a ratio to the inter-ocular distance (IOD, between the eyes' centres), except eye_opening (to the eye's width).
# The answer gives only the % difference from the reference's ratio (brow_arch: the difference in % of the IOD, since
# a nearly straight brow's ratio is near 0), so no measurement of a face on its own ever leaves.
FEATURES = ("face_width", "jaw_width", "face_length", "nose_length", "nose_width", "mouth_width", "lip_thickness",
            "eye_size", "eye_opening", "brow_height", "brow_arch")


def shape_of(L):
    """68 iBUG points (jaw 0–16, brows 17–26, nose 27–35, eyes 36–47, mouth 48–67) → {yaw, feature ratios}, or None.
    The points are turned so the eyes lie level first, so a tilted head measures like an upright one."""
    import numpy as np
    if L is None:
        return None
    L = np.asarray(L, dtype=np.float64)[:, :2]
    if L.shape != (68, 2) or not np.isfinite(L).all():
        return None
    le, re = L[36:42].mean(0), L[42:48].mean(0)
    iod = float(np.linalg.norm(re - le))
    if iod < 1e-6:
        return None
    a = math.atan2(re[1] - le[1], re[0] - le[0])
    c, s = math.cos(-a), math.sin(-a)
    mid = (le + re) / 2
    L = (L - mid) @ np.array([[c, s], [-s, c]])   # rotate by −a about the eyes' middle: eyes level, left eye at −x
    D = lambda i, j: float(np.linalg.norm(L[i] - L[j]))  # noqa: E731
    eye_w = (D(36, 39) + D(42, 45)) / 2
    eye_o = (D(37, 41) + D(38, 40) + D(43, 47) + D(44, 46)) / 4
    r = {
        "face_width": D(1, 15) / iod, "jaw_width": D(5, 11) / iod, "face_length": D(27, 8) / iod,
        "nose_length": D(27, 33) / iod, "nose_width": D(31, 35) / iod, "mouth_width": D(48, 54) / iod,
        "lip_thickness": D(51, 57) / iod, "eye_size": eye_w / iod, "eye_opening": eye_o / eye_w if eye_w > 1e-6 else 0.0,
        # from the eye's corners (which don't move when the lid does) up to the brow's middle
        "brow_height": (((L[36][1] + L[39][1]) / 2 - L[19][1]) + ((L[42][1] + L[45][1]) / 2 - L[24][1])) / 2 / iod,
        "brow_arch": float(np.mean([(L[17][1] + L[21][1]) / 2 - L[19][1], (L[22][1] + L[26][1]) / 2 - L[24][1]])) / iod}
    return {"yaw": float(L[30][0]) / iod, "ratios": {k: float(v) for k, v in r.items()}}


def turned(shape):
    return shape is not None and abs(shape["yaw"]) > TURNED


def reference_shape(shapes):
    """The mean of the references' ratios, from the ones facing forward (all of them if none is): → (ratios, turned)."""
    ok = [s for s in shapes if s is not None]
    if not ok:
        return None, False
    front = [s for s in ok if not turned(s)]
    use = front or ok
    return {k: sum(s["ratios"][k] for s in use) / len(use) for k in FEATURES}, not front


def features_vs(shape, ref, ref_turned):
    """A candidate's shape against the reference's: yaw, turned, comparable, and % differences (null when not comparable)."""
    if shape is None or ref is None:
        return None
    t = turned(shape)
    comparable = not t and not ref_turned
    diff = None
    if comparable:
        diff = {}
        for k in FEATURES:
            f, r = shape["ratios"][k], ref[k]
            diff[k] = round((f - r) * 100, 1) if k == "brow_arch" else (round((f - r) / abs(r) * 100, 1) if abs(r) > 1e-9 else None)
    return {"yaw": round(shape["yaw"], 3), "turned": t, "comparable": comparable, "diff_pct": diff}


# ── the work ────────────────────────────────────────────────────────────────────────────────────────────────────

_model = None
_lock = threading.Lock()          # one request (and one load or let-go) at a time
_last_used = 0.0
_pool = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="faces")
make_model = Buffalo              # tests put a stand-in here


def model():
    global _model
    if _model is None:
        t = time.time()
        _model = make_model()
        print(f"faces: {MODEL_ID} loaded in {time.time() - t:.1f} s ({', '.join(PROVIDERS)})", file=sys.stderr, flush=True)
    return _model


def let_go():
    global _model
    _model = None
    import gc
    gc.collect()


def read_all(m, blobs, embed, min_px, keep=False):
    """Every picture read and searched on the pool; then every face big enough embedded (if asked) and aged, in one
    batch each. → per picture {faces: [face…], error?}; a face is a dict whose `emb` stays in this process. With keep,
    each face keeps its picture and points (for the second opinion and the landmarks); the caller lets them go."""
    def one(data):
        if isinstance(data, BadInput):
            return {"error": "image_unreadable", "message": str(data), "faces": []}
        try:
            bgr, scale, _, _ = decode(data)
        except BadInput as e:
            return {"error": "image_unreadable", "message": str(e), "faces": []}
        faces = []
        for box, det, kps in m.detect(bgr):
            if det < DET_MIN:
                continue
            ob = [round(v * scale) for v in box]
            faces.append({"bgr": bgr, "box_work": box, "kps": kps, "det": det, "box": ob,
                          "face_px": int(min(ob[2] - ob[0], ob[3] - ob[1])), "blur": blur_of(bgr, box)})
        return {"faces": faces}

    pics = list(_pool.map(one, blobs))
    big = [f for p in pics for f in p["faces"] if f["face_px"] >= min_px]
    if embed:
        for f, e in zip(big, m.embed([(f["bgr"], f["kps"]) for f in big])):
            f["emb"] = e
    for f, (a, s) in zip(big, m.age([(f["bgr"], f["box_work"]) for f in big])):
        f["age"], f["spread"] = a, s
    if not keep:
        drop(pics)
    return pics


def drop(pics):
    for p in pics:
        for f in p["faces"]:
            f.pop("bgr", None)
            f.pop("kps", None)


def second_look(m, faces):
    """AdaFace's embedding and the 68-point shape for the chosen faces only (the references used, each candidate's best)."""
    ada = getattr(m, "embed_ada", None)
    lmk = getattr(m, "landmarks", None)
    embs = ada([(f["bgr"], f["kps"]) for f in faces]) if ada else [None] * len(faces)
    marks = lmk([(f["bgr"], f["box_work"]) for f in faces]) if lmk else [None] * len(faces)
    for f, e, L in zip(faces, embs, marks):
        f["ada"] = e
        f["shape"] = shape_of(L)


def face_view(f):
    """What the answer may say about a face: never its embedding."""
    if "age" not in f:  # too small to read
        return {"box": f["box"], "face_px": f["face_px"], "est_age": None, "age_confidence": "low", "under_age_suspected": True,
                "quality": {"det_score": round(f["det"], 3), "blur": f["blur"], "sharp": bool(f["blur"] and f["blur"] >= SHARP)}}
    conf = age_confidence(f["face_px"], f["det"], f["spread"])
    return {"box": f["box"], "face_px": f["face_px"], "est_age": round(f["age"], 1), "age_confidence": conf,
            "under_age_suspected": bool(f["age"] < AGE_BAR or conf == "low"),
            "quality": {"det_score": round(f["det"], 3), "blur": f["blur"], "sharp": bool(f["blur"] is not None and f["blur"] >= SHARP)}}


def decode_list(value, what, lo, hi):
    if not isinstance(value, list) or not (lo <= len(value) <= hi):
        raise BadInput(f"{what} must be a list of {lo} to {hi} base64 pictures")
    out = []
    for i, v in enumerate(value):
        try:
            out.append(b64(v, f"{what}[{i}]"))
        except BadInput as e:
            if what == "reference":
                raise
            out.append(e)  # one bad candidate is its own error, not the request's
    return out


def min_px_of(b):
    v = b.get("min_face_px", DEFAULT_MIN_FACE_PX)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not (16 <= v <= 2048):
        raise BadInput("min_face_px must be a number of pixels from 16 to 2048")
    return int(v)


def validate_compare(b):
    if not isinstance(b, dict):
        raise BadInput("the body must be a JSON object")
    return {"reference": decode_list(b.get("reference"), "reference", 1, MAX_REFERENCE),
            "candidates": decode_list(b.get("candidates"), "candidates", 1, MAX_CANDIDATES), "min_px": min_px_of(b)}


def validate_analyze(b):
    if not isinstance(b, dict):
        raise BadInput("the body must be a JSON object")
    imgs = b.get("images", [b["image"]] if "image" in b else None)
    return {"images": decode_list(imgs, "images", 1, MAX_ANALYZE), "min_px": min_px_of(b)}


def compare(m, req):
    t0 = time.time()
    n_ref = len(req["reference"])
    pics = read_all(m, req["reference"] + req["candidates"], True, req["min_px"], keep=True)
    try:
        return _compare(m, req, pics, n_ref, t0)
    finally:
        drop(pics)


def _compare(m, req, pics, n_ref, t0):
    import numpy as np
    refs, cands = pics[:n_ref], pics[n_ref:]
    used, ref_rows = [], []
    for p in refs:
        if p.get("error"):
            ref_rows.append({"faces_found": 0, "error": p["error"]})
            continue
        ok = [f for f in p["faces"] if "emb" in f]
        if not ok:
            ref_rows.append({"faces_found": len(p["faces"]), "error": "face_too_small" if p["faces"] else "no_face"})
            continue
        big = max(ok, key=lambda f: (f["box"][2] - f["box"][0]) * (f["box"][3] - f["box"][1]))
        used.append(big)
        v = face_view(big)
        ref_rows.append({"faces_found": len(p["faces"]), "best_face_box": v["box"], "face_px": v["face_px"], "est_age": v["est_age"],
                         "age_confidence": v["age_confidence"], "under_age_suspected": v["under_age_suspected"], "quality": v["quality"]})
    if not used:
        raise NoReferenceFace("no face was found in any reference picture (or every one was under min_face_px)")
    best_of = {}
    for i, p in enumerate(cands):
        ok = [f for f in p["faces"] if "emb" in f] if not p.get("error") else []
        if ok:
            best_of[i] = ok
    mean = unit(np.mean([f["emb"] for f in used], axis=0))
    for i, ok in best_of.items():
        best_of[i] = max(ok, key=lambda f: float(np.dot(f["emb"], mean)))
    second_look(m, used + list(best_of.values()))
    ada_used = [f["ada"] for f in used if f.get("ada") is not None]
    ada_mean = unit(np.mean(ada_used, axis=0)) if len(ada_used) == len(used) else None
    ada = lambda f: round(float(np.dot(f["ada"], ada_mean)), 4) if ada_mean is not None and f.get("ada") is not None else None  # noqa: E731
    ref_shape, ref_turned = reference_shape([f["shape"] for f in used])
    k = 0
    for row in ref_rows:
        if "error" not in row:
            f = used[k]
            row["score"] = round(float(np.dot(f["emb"], mean)), 4)
            row["adaface"] = ada(f)
            row["yaw"] = round(f["shape"]["yaw"], 3) if f["shape"] else None
            row["turned"] = turned(f["shape"]) if f["shape"] else None
            k += 1
    pair = [float(np.dot(a["emb"], b["emb"])) for i, a in enumerate(used) for b in used[i + 1:]]
    pair_ada = [float(np.dot(a["ada"], b["ada"])) for i, a in enumerate(used) for b in used[i + 1:]] if ada_mean is not None else []
    out = []
    for i, p in enumerate(cands):
        if p.get("error"):
            out.append({"index": i, "faces_found": 0, "score": None, "adaface": None, "features": None, "best_face_box": None, "face_px": None, "est_age": None,
                        "age_confidence": None, "under_age_suspected": True, "quality": None, "error": p["error"]})
            continue
        ok = [f for f in p["faces"] if "emb" in f]
        if not ok:
            out.append({"index": i, "faces_found": len(p["faces"]), "score": None, "adaface": None, "features": None, "best_face_box": None, "face_px": None, "est_age": None,
                        "age_confidence": None, "under_age_suspected": True, "quality": None, "error": "face_too_small" if p["faces"] else "no_face"})
            continue
        best = best_of[i]
        v = face_view(best)
        # another face in the picture, big enough to read, that looks under the bar makes the picture suspect too
        others = any(face_view(f)["est_age"] is not None and face_view(f)["est_age"] < AGE_BAR for f in ok if f is not best)
        out.append({"index": i, "faces_found": len(p["faces"]), "score": round(float(np.dot(best["emb"], mean)), 4),
                    "adaface": ada(best), "features": features_vs(best["shape"], ref_shape, ref_turned), "best_face_box": v["box"],
                    "face_px": v["face_px"], "est_age": v["est_age"], "age_confidence": v["age_confidence"],
                    "under_age_suspected": bool(v["under_age_suspected"] or others), "quality": v["quality"],
                    **({"other_face_under_age": True} if others else {})})
    faces = sum(len(p["faces"]) for p in pics)
    ms = round((time.time() - t0) * 1000)
    return {"object": "faces.compare", "model": MODEL_ID, "min_face_px": req["min_px"],
            "models": {"score": "arcface-r50-webface600k", "adaface": "adaface-ir101-webface12m" if ada_mean is not None else None,
                       "features": "1k3d68" if ref_shape is not None else None},
            "reference": {"images": n_ref, "used": len(used), "consistency": round(min(pair), 4) if pair else None,
                          "adaface_consistency": round(min(pair_ada), 4) if pair_ada else None,
                          "features": None if ref_shape is None else {"turned": ref_turned},
                          "under_age_suspected": any(r.get("under_age_suspected") for r in ref_rows if "error" not in r), "faces": ref_rows},
            "candidates": out, "stats": {"images": len(pics), "faces": faces, "ms": ms, "ms_per_face": round(ms / faces, 1) if faces else None}}


def analyze(m, req):
    t0 = time.time()
    pics = read_all(m, req["images"], False, req["min_px"])
    out = []
    for i, p in enumerate(pics):
        row = {"index": i, "faces_found": len(p["faces"]), "faces": [face_view(f) for f in sorted(p["faces"], key=lambda f: -f["face_px"])]}
        if p.get("error"):
            row["error"] = p["error"]
        elif not p["faces"]:
            row["error"] = "no_face"
        out.append(row)
    faces = sum(len(p["faces"]) for p in pics)
    ms = round((time.time() - t0) * 1000)
    return {"object": "faces.analyze", "model": MODEL_ID, "min_face_px": req["min_px"], "images": out,
            "stats": {"images": len(pics), "faces": faces, "ms": ms, "ms_per_face": round(ms / faces, 1) if faces else None}}


def run(kind, req):
    global _last_used
    if not _lock.acquire(timeout=WAIT_S):
        raise Busy(f"another faces request has been running for over {WAIT_S:g} s; try again shortly")
    try:
        res = (compare if kind == "compare" else analyze)(model(), req)
        _last_used = time.time()
        # counts only: never a size, a box or a score
        print(f"faces {kind}: {res['stats']['images']} pictures, {res['stats']['faces']} faces, {res['stats']['ms']} ms", file=sys.stderr, flush=True)
        return res
    finally:
        _lock.release()


def idle_watch():
    while True:
        time.sleep(30)
        if _model is not None and time.time() - _last_used > IDLE_MIN * 60 and _lock.acquire(blocking=False):
            try:
                if _model is not None and time.time() - _last_used > IDLE_MIN * 60:
                    let_go()
                    print(f"faces: let go of {MODEL_ID} after {IDLE_MIN:g} idle minutes", file=sys.stderr, flush=True)
            finally:
                _lock.release()


# ── HTTP ────────────────────────────────────────────────────────────────────────────────────────────────────────

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, status, obj):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status, message, kind=None):
        self._send(status, {"error": {"message": message, "type": kind or ("invalid_request_error" if status < 500 else "server_error")}})

    def _path(self):
        return self.path.split("?")[0].rstrip("/")

    def do_GET(self):
        if self._path() in ("", "/health", "/v1/models"):
            return self._send(200, {"object": "list", "data": [{
                "id": MODEL_ID, "object": "model", "route": "faces", "loaded": _model is not None, "busy": _lock.locked(),
                **({} if _model is not None else {"need_gb": NEED_GB}),
                **({"adaface": getattr(_model, "ada", None) is not None, "features": getattr(_model, "lmk", None) is not None} if _model is not None else {}),
                **mux_governed.health(_last_used)}]})
        self._error(404, "not found", "not_found")

    def do_POST(self):
        path = self._path()
        try:
            length = int(self.headers.get("content-length") or 0)
        except ValueError:
            return self._error(400, "bad content-length")
        if length > MAX_BODY:
            self.close_connection = True
            return self._error(413, f"the body is over {MAX_BODY // 1024 // 1024} MB", "request_too_large")
        raw = self.rfile.read(length) if length else b""
        if path == "/admin/unload":
            return self._send(*mux_governed.unload(_lock, lambda: _model is not None, let_go, name=MODEL_ID))
        if path not in ("/v1/faces/compare", "/v1/faces/analyze"):
            return self._error(404, "not found", "not_found")
        try:
            b = json.loads(raw or b"{}")
        except ValueError:
            return self._error(400, "the body is not JSON")
        kind = path.rsplit("/", 1)[-1]
        try:
            req = validate_compare(b) if kind == "compare" else validate_analyze(b)
        except BadInput as e:
            return self._error(400, str(e))
        try:
            return self._send(200, run(kind, req))
        except NoReferenceFace as e:
            return self._error(422, str(e), "no_reference_face")
        except Busy as e:
            return self._error(503, str(e), "busy")
        except FileNotFoundError as e:
            return self._error(503, str(e), "model_missing")
        except Exception as e:  # noqa: BLE001 – the kind of failure, never the picture
            print(f"faces {kind} failed: {type(e).__name__}", file=sys.stderr, flush=True)
            oom = isinstance(e, MemoryError)
            return self._error(503 if oom else 500, f"{type(e).__name__}: {str(e)[:200]}", "out_of_memory" if oom else "server_error")

    def log_message(self, *_):
        pass


def start(port=PORT):
    threading.Thread(target=idle_watch, daemon=True).start()
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def bench(paths, n):
    """deploy/faces.sh --test: the first picture is the reference, the rest repeated to n candidates; numbers only."""
    t = time.time()
    m = model()
    load_ms = round((time.time() - t) * 1000)
    blobs = [open(p, "rb").read() for p in paths]
    req = {"reference": blobs[:1], "candidates": [blobs[1:][i % len(blobs[1:])] for i in range(n)], "min_px": DEFAULT_MIN_FACE_PX}
    compare(m, {**req, "candidates": req["candidates"][:2]})  # warm
    runs = [compare(m, req)["stats"] for _ in range(3)]
    best = min(runs, key=lambda s: s["ms"])
    print(json.dumps({"providers": PROVIDERS, "load_ms": load_ms, "candidates": n, "faces": best["faces"], "ms": best["ms"], "ms_per_face": best["ms_per_face"],
                      "ms_per_picture": round(best["ms"] / (n + 1), 1)}), flush=True)


if __name__ == "__main__":
    if "--warm" in sys.argv:  # deploy/faces.sh: load once, then exit
        model()
        sys.exit(0)
    if "--bench" in sys.argv:  # --bench N picture…
        i = sys.argv.index("--bench")
        bench(sys.argv[i + 2:], int(sys.argv[i + 1]))
        sys.exit(0)
    print(f"faces on 127.0.0.1:{PORT}: {MODEL_ID} ({', '.join(PROVIDERS)}), idle {IDLE_MIN:g} min, {WORKERS} workers", file=sys.stderr, flush=True)
    start().serve_forever()
