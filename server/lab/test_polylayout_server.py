"""Checks for polylayout_server.py that need no model: the request's checks, the frame and quaternion maths, the edge
projection, OpenCV's line segments and the job API with a stub. python test_polylayout_server.py → "N checks passed"."""
import base64, io, json, math, os, sys, threading, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

import polylayout_server as ps  # noqa: E402
from lab_jobs import BadInput, Server  # noqa: E402

n = 0


def ok(cond, what):
    global n
    if not cond:
        raise SystemExit(f"✗ {what}")
    n += 1


def png(w=64, h=48, seed=0):
    rng = np.random.RandomState(seed)
    buf = io.BytesIO()
    Image.fromarray((rng.rand(h, w, 3) * 255).astype(np.uint8)).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def refused(body, words):
    try:
        ps.read_request(body)
    except BadInput as e:
        ok(words in str(e), f"refusal says {words!r}: {e}")
        return
    raise SystemExit(f"✗ accepted {json.dumps(body)[:120]}")


P = [png(seed=i) for i in range(4)]
refused({}, "images_b64 must be a list of 3 to 30")
refused({"images_b64": P[:2]}, "3 to 30")
refused({"images_b64": P[:3] + ["not base64!"]}, "images_b64[3]")
refused({"images_b64": P, "rooms": [[0]]}, "at least 2 photos")
refused({"images_b64": P, "rooms": [[0, 1], [1, 2]]}, "photo 1 is in two rooms")
refused({"images_b64": P, "rooms": [[0, 9]]}, "0 to 3")
refused({"images_b64": P, "rooms": "all"}, "rooms must be a list")
refused({"images_b64": P, "intrinsics": [None]}, "one entry per photo")
refused({"images_b64": P, "intrinsics": [{"fx": 1}, None, None, None]}, "intrinsics[0]")
refused({"images_b64": P, "intrinsics": [{"fx": -1, "fy": 1, "cx": 0, "cy": 0}, None, None, None]}, "positive")
refused({"images_b64": P, "known": {"ceiling_m": 9}}, "1.8 to 6")
refused({"images_b64": P, "known": {"height": 2}}, "not height")
refused({"images_b64": P, "known": {"measurement": {"photo": 0, "p1": [1, 1], "p2": [2, 1], "metres": 1}}}, "less than 4 pixels")
refused({"images_b64": P, "known": {"measurement": {"photo": 0, "p1": [1, 1], "p2": [200, 1], "metres": 1}}}, "inside photo 0")
refused({"images_b64": P, "known": {"ceiling_m": 2.5, "measurement": {"photo": 0, "p1": [1, 1], "p2": [20, 1], "metres": 1}}}, "not both")
req = ps.read_request({"images_b64": P, "rooms": [[0, 1], [2, 3]], "intrinsics": [{"fx": 50, "fy": 50, "cx": 32, "cy": 24}, None, None, None],
                       "known": {"measurement": {"photo": 1, "p1": [1, 1], "p2": [40, 30], "metres": 2.5}}})
ok(len(req["photos"]) == 4 and req["photos"][0].size == (64, 48), "photos decoded")
ok(req["intrinsics"][0][0][0] == 50.0 and req["intrinsics"][1] is None, "intrinsics read per photo")
ok(req["measurement"]["metres"] == 2.5 and req["rooms"] == [[0, 1], [2, 3]], "measurement and rooms kept")
ok(ps.rooms_of({"photos": [0] * 5, "rooms": None}) == [[0, 1, 2, 3, 4]], "no rooms: one room of every photo")

# quaternions: identity, a quarter turn about y, and a round trip through a matrix
ok(ps.mat_to_quat(np.eye(3)) == [0.0, 0.0, 0.0, 1.0], "identity quaternion")
c, s_ = math.cos(math.pi / 2), math.sin(math.pi / 2)
q = ps.mat_to_quat(np.array([[c, 0, s_], [0, 1, 0], [-s_, 0, c]]))
ok(abs(q[1] - math.sqrt(0.5)) < 1e-5 and abs(q[3] - math.sqrt(0.5)) < 1e-5, f"quarter turn about y: {q}")
for seed in range(20):
    rng = np.random.RandomState(seed)
    A = np.linalg.qr(rng.randn(3, 3))[0]
    A *= np.sign(np.linalg.det(A))
    x, y, z, w = ps.mat_to_quat(A)
    B = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                  [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                  [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
    ok(np.abs(A - B).max() < 1e-4, f"quaternion round trip {seed}")

# the up axis: PolyLayout's room frame (z up) → the result's (y up), right-handed
M = np.array(ps.M_UP)
ok(abs(np.linalg.det(M) - 1) < 1e-9 and (M @ [0, 0, 1]).tolist() == [0, 1, 0], "room z up becomes y up, no mirror")

# projection: a point straight ahead lands on the principal point; behind the camera is not drawn
K = np.array([[100.0, 0, 50], [0, 100.0, 40], [0, 0, 1]])
uv, z = ps.project(K, np.eye(4), np.array([[0, 0, 2.0], [1, 0, 2.0]]))
ok(np.allclose(uv[0], [50, 40]) and np.allclose(uv[1], [100, 40]) and np.allclose(z, 2), "pinhole projection")
runs = ps.edge_samples(K, np.eye(4), [(np.array([-0.2, 0, 1.0]), np.array([0.2, 0, 1.0])), (np.array([0, 0, -1.0]), np.array([0, 0.1, -1.0]))], (100, 80))
ok(len(runs) == 1 and len(runs[0]) > 10, "an edge in view is one run; one behind the camera is none")

# OpenCV's LSD finds a drawn line and keeps at most 100
img = np.full((200, 300), 40, np.uint8)
img[:, 150:] = 200
L = ps.line_segments(img)
ok(len(L) >= 1 and L.shape[1:] == (2, 2) and abs(L[0][0][0] - L[0][1][0]) < 3, f"a vertical edge is found: {L[:1].tolist()}")
noise = (np.random.RandomState(3).rand(400, 400) * 255).astype(np.uint8)
ok(len(ps.line_segments(noise)) <= ps.MAX_LINES, "at most 100 segments")
ok(ps.layout_size(Image.new("RGB", (4032, 3024))) == (680, 512) and ps.layout_size(Image.new("RGB", (640, 480))) == (680, 512), "short side 512, a multiple of 8")


# the job API with a stub in place of the models
class Stub(ps.PolyLayoutSpec):
    port = 0

    def run(self, job):
        job.step("poses", 0.2)
        if job.req["ceiling_m"] == 5.5:
            raise BadInput("known.measurement: no depth under p1 or p2", 422, "unmeasurable")
        job.step("layout", 0.7)
        job.result = {"units": "m", "rooms": [{"id": "room_0"}], "cameras": []}
        job.files["_keep"] = {"photos": job.req["photos"], "fake": True}

    def files(self, job, name, query):
        if name == "preview":
            return ("image/png", b"\x89PNG fake " + query.get("photo", "0").encode())
        return None


httpd = Server(Stub()).serve(0)
threading.Thread(target=httpd.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{httpd.server_address[1]}"


def call(method, path, body=None):
    req = urllib.request.Request(base + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:
            data = r.read()
            return r.status, (json.loads(data) if r.headers.get("content-type") == "application/json" else data)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def wait(jid):
    for _ in range(100):
        st, j = call("GET", f"/v1/lab/polylayout/{jid}")
        if j["status"] not in ("queued", "running"):
            return j
        time.sleep(0.05)
    raise SystemExit("✗ the job never ended")


st, h = call("GET", "/health")
ok(st == 200 and h["data"][0]["id"] == ps.MODEL and "can_unload" in h["data"][0], "health with the governor's fields")
st, e = call("POST", "/v1/lab/polylayout", {"images_b64": P[:2]})
ok(st == 400 and "3 to 30" in e["error"]["message"], "a bad request is refused before the queue")
st, j = call("POST", "/v1/lab/polylayout", {"images_b64": P})
ok(st == 202 and j["id"].startswith("layout_") and j["object"] == "lab.polylayout", "202 with a layout_ id")
st, e = call("GET", f"/v1/lab/polylayout/{j['id']}/preview?photo=1")
ok(st in (200, 409), "preview answers (409 until done)")
done = wait(j["id"])
ok(done["status"] == "succeeded" and done["result"]["rooms"][0]["id"] == "room_0", "the result")
ok("_keep" not in json.dumps(done), "what previews are drawn from is never in the JSON")
st, img = call("GET", f"/v1/lab/polylayout/{j['id']}/preview?photo=2")
ok(st == 200 and img.endswith(b"2"), "preview of photo 2")
st, j2 = call("POST", "/v1/lab/polylayout", {"images_b64": P, "known": {"ceiling_m": 5.5}})
f = wait(j2["id"])
ok(f["status"] == "failed" and f["error"]["type"] == "unmeasurable", "a check inside the job fails it with its own type")
st, e = call("GET", "/v1/lab/polylayout/layout_nope")
ok(st == 404, "unknown job: 404")
st, u = call("POST", "/admin/unload")
ok(st == 200, "unload answers")
print(f"{n} checks passed")
