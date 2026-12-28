"""The faces server with a stand-in model: no onnxruntime, no insightface, no weights, no Mac.

Run: python3 server/faces/test_faces_server.py   (needs numpy and Pillow; opencv for the blur, else it is skipped)
What it proves: the HTTP contract, validation and limits, the reference's mean, the best face per candidate, min_face_px,
the age rule (under 24 or unsure is suspect, another face in the picture too), that no embedding or picture ever leaves
in an answer or the log, and one request at a time. What it cannot prove: that buffalo_l scores faces well on the Mac;
that is `deploy/faces.sh --test` (a known pair and an unrelated pair).

The stand-in reads a picture's faces from its colours: each 64×64 tile whose red channel is above 0 is a face; red / 255
is the identity's angle on a circle (so two tiles of the same red are the same face) and green is its age. Its AdaFace
is the same circle at 0.9 of the angle (a second opinion that agrees on "same" and differs a little elsewhere); its 68
landmarks are one fixed face (`TEMPLATE`), whose nose is wider for OTHER and turned (nose tip off the middle) for TURN.
"""
import base64, contextlib, http.client, importlib.util, io, json, math, os, sys, threading, time

here = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("faces_server", os.path.join(here, "faces_server.py"))
fs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fs)

import numpy as np
from PIL import Image

try:
    import cv2  # noqa: F401
except ImportError:  # the blur needs OpenCV; the stand-in's faces are flat, so it only says "blurred"
    fs.blur_of = lambda bgr, box: 0.0


def template():
    """68 iBUG points of a plain upright face, eyes 100 px apart, centred on (0, 0)."""
    L = np.zeros((68, 2))
    L[0:17] = [(-110 + 220 * i / 16, 20 + 100 * math.sin(math.pi * i / 16)) for i in range(17)]   # jaw
    L[17:22] = [(-90 + 15 * i, -40 - 8 * math.sin(math.pi * i / 4)) for i in range(5)]           # left brow
    L[22:27] = [(30 + 15 * i, -40 - 8 * math.sin(math.pi * i / 4)) for i in range(5)]            # right brow
    L[27:31] = [(0, -10 + 15 * i) for i in range(4)]                                               # nose bridge, 30 the tip
    L[31:36] = [(-20 + 10 * i, 55) for i in range(5)]                                              # nostrils
    for c, base in ((-50, 36), (50, 42)):                                                          # eyes, 30 wide, 10 open
        L[base:base + 6] = [(c - 15, 0), (c - 5, -5), (c + 5, -5), (c + 15, 0), (c + 5, 5), (c - 5, 5)]
    L[48:60] = [(-30 + 60 * i / 6, 90 + 8 * math.sin(math.pi * i / 6)) if i <= 6 else (30 - 60 * (i - 6) / 6, 90 + 12 * math.sin(math.pi * (i - 6) / 6)) for i in range(12)]
    L[60:68] = [(-20 + 40 * i / 4, 92) if i <= 4 else (20 - 40 * (i - 4) / 4, 94) for i in range(8)]
    return L


TEMPLATE = template()


class Stub:
    def __init__(self):
        self.calls = {"embed": 0, "age": 0, "ada": 0, "landmarks": 0}
        self.batch_sizes = []
        self.ada_sizes = []

    def detect(self, bgr):
        out = []
        h, w = bgr.shape[:2]
        for y in range(0, h - 63, 64):
            for x in range(0, w - 63, 64):
                r = int(bgr[y + 32, x + 32, 2])
                if r > 0:
                    size = int(bgr[y + 32, x + 32, 0]) or 64  # blue: the face's size in work pixels (0: the tile)
                    out.append(([x, y, x + size, y + size], 0.9, (r, int(bgr[y + 32, x + 32, 1]))))
        return out

    def embed(self, crops):
        self.calls["embed"] += 1
        self.batch_sizes.append(len(crops))
        return [fs.unit(np.array([math.cos(k[0] / 255 * math.pi), math.sin(k[0] / 255 * math.pi), 0.0], dtype=np.float32)) for _, k in crops]

    def embed_ada(self, crops):
        self.calls["ada"] += 1
        self.ada_sizes.append(len(crops))
        return [fs.unit(np.array([math.cos(k[0] / 255 * math.pi * 0.9), math.sin(k[0] / 255 * math.pi * 0.9), 0.0], dtype=np.float32)) for _, k in crops]

    def landmarks(self, crops):
        self.calls["landmarks"] += 1
        out = []
        for img, b in crops:
            red = int(img[int(b[1]) + 32, int(b[0]) + 32, 2])
            L = TEMPLATE.copy()
            if red == OTHER:
                L[31, 0] -= 5; L[35, 0] += 5           # a nose 25 % wider (40 → 50 px)
            if red == TURN:
                L[27:36, 0] += 30                      # the nose 0.3 of the eyes' distance off the middle
            out.append(L * 0.4 + [b[0] + 32, b[1] + 32])
        return out

    def age(self, crops):
        self.calls["age"] += 1
        return [(float(img[int(b[1]) + 32, int(b[0]) + 32, 1]), 1.0) for img, b in crops]


stub = Stub()
fs.make_model = lambda: stub


def picture(faces, size=(256, 256), fmt="PNG"):
    """faces: [(tile x, tile y, red = identity, green = age, blue = size in px or 0)] → base64 picture."""
    a = np.zeros((size[1], size[0], 3), dtype=np.uint8)
    for tx, ty, r, g, b in faces:
        a[ty * 64:(ty + 1) * 64, tx * 64:(tx + 1) * 64] = (r, g, b)
    buf = io.BytesIO()
    Image.fromarray(a).save(buf, fmt)
    return base64.b64encode(buf.getvalue()).decode()


server = fs.start(0)
port = server.server_address[1]
threading.Thread(target=server.serve_forever, daemon=True).start()


def post(path, body, raw=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    data = raw if raw is not None else json.dumps(body).encode()
    c.request("POST", path, data, {"content-type": "application/json"})
    r = c.getresponse()
    return r.status, json.loads(r.read() or b"{}")


def get(path):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    c.request("GET", path)
    r = c.getresponse()
    return r.status, json.loads(r.read())


def walk(o):
    if isinstance(o, dict):
        for k, v in o.items():
            yield k, v
            yield from walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from walk(v)


passed = 0


def check(name, cond):
    global passed
    if not cond:
        raise AssertionError(name)
    passed += 1


ELIN, OTHER, TURN = 40, 200, 120   # identities (reds); TURN's head is turned
REF = picture([(1, 1, ELIN, 35, 0)])

# health before anything loads
s, h = get("/health")
check("health lists the model, not loaded, with need_gb", s == 200 and h["data"][0]["id"] == fs.MODEL_ID and h["data"][0]["loaded"] is False and h["data"][0]["need_gb"] > 0 and h["data"][0]["can_unload"])

# compare: the same face, another face, two faces, no face, a small face, a young face, an unreadable one
log = io.StringIO()
with contextlib.redirect_stderr(log):
    s, j = post("/v1/faces/compare", {"reference": [REF], "candidates": [
        picture([(0, 0, ELIN, 30, 0)]),                          # 0: same identity, 30
        picture([(2, 2, OTHER, 40, 0)]),                         # 1: someone else
        picture([(0, 0, OTHER, 40, 0), (3, 3, ELIN, 28, 0)]),    # 2: two faces, the match is the second
        picture([]),                                             # 3: no face
        picture([(0, 0, ELIN, 30, 20)]),                         # 4: a 20-px face, under min_face_px
        picture([(1, 0, ELIN, 19, 0)]),                          # 5: looks 19
        "bm90IGEgcGljdHVyZQ==",                                  # 6: not a picture
        picture([(0, 0, ELIN, 33, 0), (2, 2, OTHER, 15, 0)]),    # 7: her, with a young face beside her
    ]})
check("compare answers 200", s == 200)
c = j["candidates"]
check("one row a candidate, in order", [x["index"] for x in c] == list(range(8)))
check("the same face scores 1", c[0]["score"] == 1.0 and c[0]["faces_found"] == 1 and c[0]["est_age"] == 30.0 and c[0]["under_age_suspected"] is False)
check("another face scores low", c[1]["score"] < 0.2)
check("the best of two faces is taken, and its box", c[2]["score"] == 1.0 and c[2]["faces_found"] == 2 and c[2]["best_face_box"] == [192, 192, 256, 256])
check("no face: null score, error, suspect", c[3]["score"] is None and c[3]["error"] == "no_face" and c[3]["under_age_suspected"] is True)
check("a face under min_face_px is counted, not scored", c[4]["faces_found"] == 1 and c[4]["score"] is None and c[4]["error"] == "face_too_small")
check("under 24 is suspect", c[5]["est_age"] == 19.0 and c[5]["under_age_suspected"] is True)
check("an unreadable picture is its own error", c[6]["error"] == "image_unreadable" and c[6]["score"] is None)
check("a young face beside her makes the picture suspect", c[7]["score"] == 1.0 and c[7]["under_age_suspected"] is True and c[7].get("other_face_under_age") is True)
check("a 64-px face reads its age with medium confidence", c[0]["age_confidence"] == "medium" and c[0]["face_px"] == 64)
check("reference stats", j["reference"]["images"] == 1 and j["reference"]["used"] == 1 and j["reference"]["faces"][0]["score"] == 1.0 and j["reference"]["faces"][0]["est_age"] == 35.0)
check("stats are counts and times", j["stats"]["images"] == 9 and j["stats"]["faces"] == 9 and isinstance(j["stats"]["ms"], int))
check("faces were embedded in one batch", stub.batch_sizes[-1] == 8)
check("AdaFace: a second score beside ArcFace's", c[0]["adaface"] == 1.0 and c[1]["adaface"] is not None and c[1]["adaface"] < 0.5 and c[1]["adaface"] != c[1]["score"])
check("AdaFace only for the references used and each candidate's best face, in one batch", stub.ada_sizes[-1] == 1 + 5)
check("no face, no AdaFace, no features", c[3]["adaface"] is None and c[3]["features"] is None and c[6]["adaface"] is None and c[6]["features"] is None)
f0, f1 = c[0]["features"], c[1]["features"]
check("features: the same shape differs by 0 % everywhere", f0["comparable"] is True and f0["turned"] is False and set(f0["diff_pct"]) == set(fs.FEATURES) and all(v == 0 for v in f0["diff_pct"].values()))
check("features: a wider nose reads +25 %, the rest 0", f1["diff_pct"]["nose_width"] == 25.0 and all(v == 0 for k, v in f1["diff_pct"].items() if k != "nose_width"))
check("the reference's own yaw, and the models named", j["reference"]["faces"][0]["yaw"] == 0.0 and j["reference"]["faces"][0]["turned"] is False and j["reference"]["faces"][0]["adaface"] == 1.0
      and j["models"] == {"score": "arcface-r50-webface600k", "adaface": "adaface-ir101-webface12m", "features": "1k3d68"})
keys = {k for k, _ in walk(j)}
check("no embedding or landmark in the answer", not any("emb" in k or "kps" in k or "bgr" in k or k in ("ada", "shape", "ratios", "landmarks") for k in keys))
check("no list longer than a box in the answer", all(not (isinstance(v, list) and len(v) > 4 and not isinstance(v[0], dict)) for _, v in walk(j)))
check("no long string in the answer (no picture, no vector)", all(not (isinstance(v, str) and len(v) > 100) for _, v in walk(j)))
check("the log holds counts only", log.getvalue().strip().splitlines()[-1].startswith("faces compare: 9 pictures, 9 faces,") and "0." not in log.getvalue().split("faces,")[-1].split("ms")[0])

# a turned head: shape not comparable, the scores still are
s, j = post("/v1/faces/compare", {"reference": [REF], "candidates": [picture([(0, 0, TURN, 30, 0)])]})
ft = j["candidates"][0]["features"]
check("a turned head says so and gives no differences", s == 200 and ft["turned"] is True and ft["comparable"] is False and ft["diff_pct"] is None and abs(ft["yaw"] - 0.3) < 1e-6
      and j["candidates"][0]["score"] is not None and j["candidates"][0]["adaface"] is not None)
s, j = post("/v1/faces/compare", {"reference": [picture([(0, 0, TURN, 30, 0)])], "candidates": [REF]})
check("a turned reference: nothing is comparable", j["reference"]["features"] == {"turned": True} and j["candidates"][0]["features"]["comparable"] is False and j["reference"]["faces"][0]["turned"] is True)
s, j = post("/v1/faces/compare", {"reference": [picture([(0, 0, TURN, 30, 0)]), REF], "candidates": [REF]})
check("of several references the ones facing forward make the shape", j["reference"]["features"] == {"turned": False} and all(v == 0 for v in j["candidates"][0]["features"]["diff_pct"].values()))

# the shape itself: size and tilt don't change it; each measurement on a known face
a = fs.shape_of(TEMPLATE)
th = math.radians(17)
R = np.array([[math.cos(th), -math.sin(th)], [math.sin(th), math.cos(th)]])
b = fs.shape_of((TEMPLATE @ R.T) * 2.7 + [400, 300])
check("shape: a tilted, bigger, moved face measures the same", all(abs(a["ratios"][k] - b["ratios"][k]) < 1e-9 for k in fs.FEATURES) and abs(b["yaw"]) < 1e-9)
check("shape: known ratios", abs(a["ratios"]["eye_size"] - 0.3) < 1e-9 and abs(a["ratios"]["eye_opening"] - 1 / 3) < 1e-9 and abs(a["ratios"]["nose_width"] - 0.4) < 1e-9
      and abs(a["ratios"]["face_width"] - fs.math.dist(TEMPLATE[1], TEMPLATE[15]) / 100) < 1e-9 and abs(a["ratios"]["brow_height"] - (40 + 8 * math.sin(math.pi / 2)) / 100) < 1e-9)
check("shape: no points, or bad ones, is None", fs.shape_of(None) is None and fs.shape_of(np.zeros((68, 2))) is None and fs.shape_of(np.zeros((5, 2))) is None)
fewer = TEMPLATE.copy(); fewer[17:27, 1] -= 4                      # brows 4 px (0.04 IOD) higher
d = fs.features_vs(fs.shape_of(fewer), a["ratios"], False)["diff_pct"]
check("brow_arch is a difference in % of the IOD, brow_height a % difference", d["brow_arch"] == 0.0 and d["brow_height"] == round(4 / 48 * 100, 1))

# the face is old enough only when the age reads sure: confidence rules
check("confidence: big, sure, steady is high", fs.age_confidence(150, 0.9, 2) == "high")
check("confidence: small is low", fs.age_confidence(50, 0.9, 1) == "low")
check("confidence: two readings far apart is low", fs.age_confidence(200, 0.9, 12) == "low")
check("confidence: in between is medium", fs.age_confidence(90, 0.8, 5) == "medium")

# several references: their mean; the reference's own scores and consistency
s, j = post("/v1/faces/compare", {"reference": [picture([(0, 0, ELIN, 35, 0)]), picture([(0, 0, ELIN + 20, 35, 0)])], "candidates": [picture([(0, 0, ELIN + 10, 30, 0)])], "min_face_px": 32})
check("two references: the mean sits between them", s == 200 and j["candidates"][0]["score"] > 0.999 and j["reference"]["used"] == 2)
check("reference consistency is their own cosine", 0.95 < j["reference"]["consistency"] < 1.0 and j["min_face_px"] == 32)

# a reference without a face
s, j = post("/v1/faces/compare", {"reference": [picture([])], "candidates": [REF]})
check("no reference face: 422", s == 422 and j["error"]["type"] == "no_reference_face")

# validation
check("no reference: 400", post("/v1/faces/compare", {"candidates": [REF]})[0] == 400)
check("four references: 400", post("/v1/faces/compare", {"reference": [REF] * 4, "candidates": [REF]})[0] == 400)
check("65 candidates: 400", post("/v1/faces/compare", {"reference": [REF], "candidates": [REF] * 65})[0] == 400)
check("a bad reference is the request's error", post("/v1/faces/compare", {"reference": [123], "candidates": [REF]})[0] == 400)
check("min_face_px out of range: 400", post("/v1/faces/compare", {"reference": [REF], "candidates": [REF], "min_face_px": 4})[0] == 400)
check("not JSON: 400", post("/v1/faces/compare", None, raw=b"{nope")[0] == 400)
check("unknown path: 404", post("/v1/faces/identify", {})[0] == 404)
check("a data: prefix is fine", post("/v1/faces/compare", {"reference": ["data:image/png;base64," + REF], "candidates": [REF]})[0] == 200)

# analyze: one picture or many; no embedding is made
before = stub.calls["embed"]
s, j = post("/v1/faces/analyze", {"image": picture([(0, 0, ELIN, 30, 0), (2, 1, OTHER, 21, 0)], size=(256, 128))})
check("analyze one picture", s == 200 and j["images"][0]["faces_found"] == 2 and {f["est_age"] for f in j["images"][0]["faces"]} == {30.0, 21.0})
check("analyze: the young face is suspect", any(f["under_age_suspected"] and f["est_age"] == 21.0 for f in j["images"][0]["faces"]))
check("analyze makes no embedding", stub.calls["embed"] == before)
s, j = post("/v1/faces/analyze", {"images": [picture([]), REF]})
check("analyze many, a picture without a face says so", s == 200 and j["images"][0]["error"] == "no_face" and j["images"][1]["faces_found"] == 1)

# a big picture: boxes come back in the picture's own pixels
big = picture([(x, y, ELIN, 30, 0) for x in (0, 1) for y in (0, 1)], size=(3200, 640))  # 128 px here, 64 px at 1600
s, j = post("/v1/faces/analyze", {"images": [big]})
check("boxes in the picture's own pixels (worked on at 1600 px)", j["images"][0]["faces"][0]["box"] == [0, 0, 128, 128])

# one request at a time: a second waits behind the first
fs.WAIT_S = 0.2
fs._lock.acquire()
try:
    s, j = post("/v1/faces/analyze", {"images": [REF]})
    check("busy while another runs: 503 busy", s == 503 and j["error"]["type"] == "busy")
finally:
    fs._lock.release()

# health after use; unload
s, h = get("/health")
check("health: loaded, last used", h["data"][0]["loaded"] is True and h["data"][0]["last_used"])
s, u = post("/admin/unload", {})
check("unload lets go", s == 200 and u["unloaded"] is True and get("/health")[1]["data"][0]["loaded"] is False)

# a model without the second opinion and the landmarks (an older install): ArcFace and age as before, nulls beside
class Plain(Stub):
    embed_ada = None
    landmarks = None


fs.make_model = lambda: Plain()
post("/admin/unload", {})
s, j = post("/v1/faces/compare", {"reference": [REF], "candidates": [picture([(0, 0, ELIN, 30, 0)])]})
check("without AdaFace and landmarks: score as before, adaface and features null", s == 200 and j["candidates"][0]["score"] == 1.0 and j["candidates"][0]["adaface"] is None
      and j["candidates"][0]["features"] is None and j["models"]["adaface"] is None and j["models"]["features"] is None and j["reference"]["adaface_consistency"] is None)
fs.make_model = lambda: stub

# a missing model folder is said, and insightface never downloads
try:
    fs.Buffalo(root="/nonexistent-faces-root")
    check("missing weights refused", False)
except FileNotFoundError as e:
    check("missing weights refused with the fix", "deploy/faces.sh --install" in str(e))

print(f"faces server: {passed} checks passed")
