"""Tests for the portrait server without PersonaLive's weights: the request checks (subject, label, sizes), the age
answer's reading, the job API through HTTP with a stand-in model, and the AI label on every frame.
  python server/lab/test_portrait_server.py      (needs Pillow, numpy and opencv; ffmpeg on the PATH)
"""
import base64, io, json, os, sys, threading, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("MUX_LAB_KEEP_S", "60")
import portrait_server as ps  # noqa: E402
from lab_jobs import BadInput, Server  # noqa: E402
from PIL import Image  # noqa: E402
import numpy as np  # noqa: E402

ok = 0


def check(cond, what):
    global ok
    assert cond, what
    ok += 1


def png(w=320, h=320, colour=(120, 90, 70)):
    b = io.BytesIO()
    Image.new("RGB", (w, h), colour).save(b, "PNG")
    return base64.b64encode(b.getvalue()).decode()


def mp4(n=24, size=256):
    frames = np.zeros((n, size, size, 3), np.uint8)
    for i in range(n):
        frames[i, :, :, 0] = i * 8
    return base64.b64encode(ps.video_server.encode_mp4(frames, 16)).decode()


spec = ps.PortraitSpec()
BASE = {"portrait_b64": png(), "subject": "fictional", "driving": {"video_b64": mp4()}}


def refused(body, status, kind=None, words=None):
    try:
        spec.validate(body)
    except BadInput as e:
        check(e.status == status, f"{status} for {list(body)}: got {e.status} {e}")
        if kind:
            check(e.kind == kind, f"type {kind}: got {e.kind}")
        if words:
            check(words in str(e), f"'{words}' in '{e}'")
        return
    raise AssertionError(f"not refused: {list(body)}")


# ── the request ──
r = spec.validate(BASE)
check(r["subject"] == {"kind": "fictional"} and r["fps"] == 16 and r["label"]["text"] == "AI-generated", "defaults: fictional, 16 fps, the label on")
check(len(r["portrait_sha256"]) == 64, "the portrait's hash, for the consent log")
r = spec.validate({**BASE, "subject": {"consent_id": " c-77 "}, "label": {"text": "AI · Thread", "position": "top-left"}, "fps": 24, "seconds": 3})
check(r["subject"] == {"kind": "consent", "consent_id": "c-77"} and r["label"]["position"] == "top-left", "a consent id and a label of its own")
for s in (None, "real", {"consent_id": ""}, {"consent_id": "x" * 129}, {"id": "c"}):
    body = dict(BASE)
    body.pop("subject") if s is None else body.update(subject=s)
    refused(body, 403, "consent_required", "subject is required")
refused({**BASE, "label": False}, 400, words="always burned")
refused({**BASE, "label": {"every_frame": False}}, 400)
refused({**BASE, "portrait_b64": "nope!!"}, 400)
refused({**BASE, "portrait_b64": png(64, 64)}, 400, words="128 to 8192")
refused({**BASE, "driving": {}}, 400, words="driving is required")
refused({**BASE, "driving": {"video_b64": mp4(), "take": {}}}, 400)
refused({**BASE, "driving": {"take": {"tracks": {}, "seconds": 11}}}, 400, words="1 to 10")
refused({**BASE, "fps": 40}, 400, words="12 to 30")
refused({**BASE, "fps": 16.5}, 400)
refused({**BASE, "seconds": 0}, 400)
refused({**BASE, "size": "768x768"}, 400, words="512x512")
r = spec.validate({**BASE, "driving": {"take": {"fps": 24, "seconds": 4, "tracks": {"jawOpen": [[0, 0], [2, 1]]}}}})
check("take" in r["driving"], "a Performer take as the driving face")

# ── the age answer ──
check(ps.read_age('{"faces": 1, "age_low": 26, "age_high": 34, "estimate": 30, "sure": true}')[0] == "adult", "an adult, sure")
check(ps.read_age('Sure! ```json\n{"faces":1,"age_low":22,"age_high":30,"estimate":26,"sure":true}\n```')[0] == "adult", "JSON inside words")
for text, words in (('{"faces": 1, "age_low": 15, "age_high": 20, "estimate": 17, "sure": false}', "under 18"),
                    ('{"faces": 1, "age_low": 16, "age_high": 24, "estimate": 20, "sure": true}', "under 18"),
                    ('{"faces": 1, "age_low": 19, "age_high": 26, "estimate": 22, "sure": false}', "isn't sure"),
                    ('{"faces": 2, "age_low": 30, "estimate": 35, "sure": true}', "single face"),
                    ('{"faces": 1, "sure": true}', "no age"),
                    ("I can't tell.", "no readable answer"), ("", "no readable answer")):
    v, _, why = ps.read_age(text)
    check(v == "refuse" and words in why, f"refused ({words}): {why}")
ps.VISION_KEY_FILE = "/nonexistent/key"
check(ps.ask_age(b"x")[0] == "refuse", "no key: refused, never waved through")

# ── the driving clip and the face crop ──
fr = ps.video_frames(base64.b64decode(mp4(32, 200)), 16, 1.0)
check(fr.shape[1:] == (200, 200, 3) and 14 <= len(fr) <= 17, f"one second at 16 fps: {fr.shape}")
crop = ps.square_around(np.zeros((300, 400, 3), np.uint8), (350, 10, 80, 90, 0.9))
check(crop.shape == (512, 512, 3), "a crop past the picture's edge is padded, 512 a side")

# ── the faces: YuNet, when its model is here ──
if os.path.exists(ps.YUNET):
    check(ps.faces(np.full((400, 400, 3), 128, np.uint8)) == [], "no face in a grey picture")

# ── the job API, with a stand-in model ──
class Stub(ps.PortraitSpec):
    def run(self, job):
        job.step("checks", 0.1)
        if job.req["seed"] == 13:
            raise BadInput("the person may be under 18", 422, "age_check")
        job.step("animating", 0.5)
        frames = np.zeros((8, 512, 512, 3), np.uint8)
        mark = ps.video_server.Labeller(512, 512, job.req["label"])
        out = mark.all(list(frames))
        check(mark.n == 8 and int(out[0][-30:, -60:].max()) > 0 and int(out[0][:100, :100].max()) == 0, "the label in the corner of every frame")
        job.files["video"] = ("video/mp4", ps.video_server.encode_mp4(np.stack(out), job.req["fps"], mark.ffmpeg_args()))
        job.extra["label_burned"] = True


stub = Stub()
stub.gpu_lock_path = None
srv = Server(stub)
httpd = srv.serve(0)
threading.Thread(target=httpd.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{httpd.server_address[1]}"


def call(method, path, body=None):
    req = urllib.request.Request(url + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            return res.status, res.read(), res.headers.get("content-type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("content-type")


def wait(jid):
    for _ in range(200):
        j = json.loads(call("GET", f"/v1/lab/portrait/{jid}")[1])
        if j["status"] not in ("queued", "running"):
            return j
        time.sleep(0.05)
    raise AssertionError("never ended")


s, b, _ = call("GET", "/health")
check(s == 200 and json.loads(b)["data"][0]["id"] == ps.MODEL and json.loads(b)["data"][0]["can_unload"], "health for mux's governor")
s, b, _ = call("POST", "/v1/lab/portrait", {**BASE, "subject": None})
check(s == 403 and json.loads(b)["error"]["type"] == "consent_required", "403 consent_required over HTTP")
s, b, _ = call("POST", "/v1/lab/portrait", BASE)
j = json.loads(b)
check(s == 202 and j["id"].startswith("portrait_") and j["object"] == "lab.portrait", "202 with the server's id")
check(call("GET", f"/v1/lab/portrait/{j['id']}/video")[0] in (409, 200), "the video: 409 until done")
done = wait(j["id"])
check(done["status"] == "succeeded" and done["label_burned"] is True, f"done, labelled: {done}")
s, b, t = call("GET", f"/v1/lab/portrait/{j['id']}/video")
check(s == 200 and t == "video/mp4" and b[4:8] == b"ftyp", "the mp4")
s, b, _ = call("POST", "/v1/lab/portrait", {**BASE, "seed": 13})
bad = wait(json.loads(b)["id"])
check(bad["status"] == "failed" and bad["error"]["type"] == "age_check", f"a check on the Mac fails the job with its type: {bad}")
check(call("GET", "/v1/lab/portrait/portrait_nope")[0] == 404, "404 for no such job")
s, b, _ = call("POST", f"/v1/lab/portrait/{j['id']}/cancel")
check(s == 200 and json.loads(b)["status"] == "succeeded", "cancel after the end changes nothing")
check(call("POST", "/admin/unload")[0] == 200, "unload when idle")
print(f"ok: {ok} checks")
