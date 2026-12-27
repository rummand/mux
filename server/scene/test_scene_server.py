"""The scene server's job API with a stub Blender: no Blender, no GPU, no Mac.

Run: python3 server/scene/test_scene_server.py   (standard library only)
The stub stands where Blender's binary is: it reads the job the server wrote, prints Cycles-like progress and the
"MUX " lines render_scene.py prints, and writes a colour and a depth PNG per camera, or misbehaves when told (wait,
fail, stop early). Everything after that is the server's own: validation, the queue, progress, cancel, files by
camera, busy (429), expiry and the job folder's clean-up, and no word of the set in its log.
What it cannot prove: that Blender renders the set (try_scene.py on the Mac; docs/scene-render.md).
Motions: CMU's library from a fixture BVH and index, learning with a stub for the motion venv's Python (it reads the
job, deletes the video as learn_motion.py does and writes a clip made from the fixture) and a stub yt-dlp.
"""
import base64, http.client, importlib.util, io, json, os, stat, struct, sys, tempfile, threading, time, unittest

here = os.path.dirname(os.path.abspath(__file__))
tmp = tempfile.mkdtemp(prefix="mux-scene-test-")
STUB = os.path.join(tmp, "Blender")
CTRL = os.path.join(tmp, "mode")
open(STUB, "w").write(f'''#!{sys.executable}
import json, os, sys, time
sys.path.insert(0, {here!r})
import scene_lib as L
job = json.load(open(sys.argv[-1]))  # the job is the last argument (export_body.py: -- out.glb job.json)
mode = open({CTRL!r}).read().strip() if os.path.exists({CTRL!r}) else "ok"
print("Blender 5.3.1 (stub)", flush=True)
if "dials" in job and sys.argv[sys.argv.index("--python") + 1].endswith("export_body.py"):  # a shaped body (export_body.py)
    assert "--factory-startup" not in sys.argv, "MPFB is a user extension"
    out = sys.argv[sys.argv.index("--") + 1]
    json.dump(job, open(os.path.dirname(out) + ".seen.json", "w"))
    if mode == "fail":
        print("RuntimeError: the stub fails", flush=True)
        sys.exit(1)
    print("MUX rig game_engine Game_engine bones 53", flush=True)
    print("MUX numpy vs MPFB basis: max 0.142 mm", flush=True)
    print("MUX joint check target:upperLegLength max 0.20 mm, after the common shift 0.10 mm (shift [0.0, 0.1, 0.0] mm)", flush=True)
    print("MUX measurements " + json.dumps({{"height_cm": 165.9, "waist_cm": 64.1}}), flush=True)
    print("MUX morphs 3 dial:sex dial:sex:min target:upperLegLength", flush=True)
    print("MUX bones Root pelvis head", flush=True)
    open(out, "wb").write(b"glTF stub body")
    print("MUX done", flush=True)
    sys.exit(0)
if "keys" in job or "clip" in job:  # a Performer take (render_performance.py) or a take with a body (render_walk.py)
    assert "--factory-startup" not in sys.argv, "MPFB is a user extension"
    if "clip" in job:
        assert sys.argv[sys.argv.index("--python") + 1].endswith("render_walk.py")
        job["frames"] = min(int(round(job["fps"] * job["seconds"])), job["clip"]["frames"])
    if mode == "fail":
        print("Error: Python: Traceback ... RuntimeError: the stub fails", flush=True)
        sys.exit(1)
    print("MUX render BLENDER_EEVEE " + job["size"] + " " + str(job["frames"]) + " frames", flush=True)
    json.dump(job, open(os.path.join(os.path.dirname(job["out"]), job["out"].split(os.sep)[-1] + ".seen.json"), "w"))
    for f in range(1, job["frames"] + 1):
        if mode == "wait" and f == 2:
            while not os.path.exists({CTRL!r} + ".go"):
                time.sleep(0.02)
        if mode == "early" and f == 3:
            break
        open(os.path.join(job["out"], "f_%04d.png" % f), "wb").write(b"\\x89PNG frame")
        print("MUX frame", f, job["frames"], flush=True)
    print("MUX done", flush=True)
    sys.exit(0)
print("MUX stage ready 0.1", flush=True)
if mode == "fail":
    print("Error: Python: Traceback ... RuntimeError: the stub fails", flush=True)
    sys.exit(1)
n = len(job["cameras"])
for i, c in enumerate(job["cameras"]):
    if "colour" in job["passes"]:
        print(f"MUX camera colour {{i}} {{n}}", flush=True)
        for k in range(1, 5):
            print(f"Fra:1 Mem:12M | Time:00:00.10 | Sample {{k}}/4", flush=True)
            if mode == "wait":
                while not os.path.exists({CTRL!r} + ".go"):
                    time.sleep(0.02)
        open(os.path.join(job["out"], f"colour-{{i}}.png"), "wb").write(b"\\x89PNG colour " + c["id"].encode())
    if "depth" in job["passes"]:
        print(f"MUX camera depth {{i}} {{n}}", flush=True)
        open(os.path.join(job["out"], f"depth-{{i}}.png"), "wb").write(L.depth_png_from_metres(2, 1, [[1.0, 0.0]]))
if mode == "early":
    sys.exit(0)
json.dump({{"triangles": 12, "device": "STUB", "cameras": [{{"id": c["id"]}} for c in job["cameras"]], "secret": "x"}}, open(os.path.join(job["out"], "stats.json"), "w"))
print("MUX done", flush=True)
''')
os.chmod(STUB, os.stat(STUB).st_mode | stat.S_IEXEC)
BFPY = os.path.join(tmp, "bodyfit-python")  # stands in for the body-fit venv's python running body_detect.py / fit_body.py
open(BFPY, "w").write(f'''#!{sys.executable}
import glob, json, os, sys, time
assert sys.argv[1] == "-I"
script = os.path.basename(sys.argv[2])
mode = open({CTRL!r}).read().strip() if os.path.exists({CTRL!r}) else "ok"
if script == "body_detect.py":
    inbox, out = sys.argv[3], sys.argv[4]
    assert oct(os.stat(os.path.dirname(inbox)).st_mode & 0o777) == "0o700", "the job folder is private"
    photos = sorted(glob.glob(os.path.join(inbox, "*")))
    json.dump([os.path.basename(p) for p in photos], open(os.path.dirname(os.path.dirname(inbox)) + "." + os.path.basename(os.path.dirname(inbox)) + ".inbox.json", "w"))
    print("MUX models loaded in 0.1 s", flush=True)
    for p in photos:
        name = os.path.splitext(os.path.basename(p))[0]
        open(os.path.join(out, name + ".jpg"), "wb").write(open(p, "rb").read())
        open(os.path.join(out, name + "_mask.png"), "wb").write(b"mask")
        if mode == "nobody":
            print("MUX", name, "640x480", "no person found", flush=True); continue
        json.dump({{"name": name}}, open(os.path.join(out, name + ".json"), "w"))
        print("MUX", name, "640x480", "outline 0.1 s", flush=True)
    print("MUX done", flush=True)
    sys.exit(0)
assert script == "fit_body.py"
run, hints = sys.argv[3], json.load(open(sys.argv[4]))
json.dump(hints, open(os.path.dirname(run) + ".hints.json", "w"))
print("MUX stage start1", flush=True)
if mode == "wait":
    while not os.path.exists({CTRL!r} + ".go"):
        time.sleep(0.02)
if mode == "fail":
    print("ValueError: the stub fails", flush=True)
    sys.exit(1)
names = sorted(os.path.splitext(os.path.basename(p))[0] for p in glob.glob(os.path.join(run, "*.json")) if not p.endswith("result.json"))
if mode == "young":
    json.dump({{"refused": "age under 18"}}, open(os.path.join(run, "result.json"), "w"))
    print("MUX done", flush=True); sys.exit(0)
print("MUX stage targets", flush=True)
if hints.get("overlays"):
    for n in names:
        open(os.path.join(run, n + "_overlay.jpg"), "wb").write(b"\\xff\\xd8\\xff overlay " + n.encode())
        open(os.path.join(run, n + "_side.jpg"), "wb").write(b"\\xff\\xd8\\xff side " + n.encode())
json.dump({{"macros": {{"gender": 0.003, "age": 0.51, "race": {{"african": 0, "asian": 0, "caucasian": 1}}}}, "thread": {{"sex": 0.003, "age": 0.51, "european": 1.0}},
           "targets": {{"waist": 0.028, "upperLegLength": 0.03}}, "age_years": 26.3, "measurements": {{"height_cm": 175.9}},
           "start_measurements": {{"height_cm": 176.0}}, "photos": {{n: {{"yaw_deg": -12, "iou_upper": 0.93}} for n in names}}, "evaluations": 2199}},
          open(os.path.join(run, "result.json"), "w"))
print("MUX done", flush=True)
''')
os.chmod(BFPY, os.stat(BFPY).st_mode | stat.S_IEXEC)
FFMPEG = os.path.join(tmp, "ffmpeg")  # writes "MP4 <n frames>" to its last argument
open(FFMPEG, "w").write(f'''#!{sys.executable}
import glob, os, sys
src = sys.argv[sys.argv.index("-i") + 1]
open(sys.argv[-1], "wb").write(b"MP4 %d" % len(glob.glob(os.path.join(os.path.dirname(src), "f_*.png"))))
''')
os.chmod(FFMPEG, os.stat(FFMPEG).st_mode | stat.S_IEXEC)
RIG = os.path.join(os.path.dirname(here), "rig")
MOTION = os.path.join(tmp, "motion")
os.makedirs(os.path.join(MOTION, "cmu", "data", "035"))
import shutil  # noqa: E402
shutil.copy(os.path.join(RIG, "fixtures", "cmu_35_01_30fps.bvh"), os.path.join(MOTION, "cmu", "data", "035", "35_01.bvh"))
json.dump({"source": "cmu", "entries": [{"id": "cmu-35_01", "subject": 35, "trial": 1, "description": "walk", "about": "walk and jog"},
                                        {"id": "cmu-137_38", "subject": 137, "trial": 38, "description": "Sexy Lady Walk", "about": "stylized motions"}]},
          open(os.path.join(MOTION, "cmu-index.json"), "w"))
os.makedirs(os.path.join(MOTION, "models"))
open(os.path.join(MOTION, "models", "pose.task"), "wb").write(b"stub")
MPY = os.path.join(tmp, "motion-python")  # stands in for the motion venv's python running learn_motion.py
open(MPY, "w").write(f'''#!{sys.executable}
import glob, json, os, sys, time
sys.path.insert(0, {RIG!r})
import motion_lib as ML
job = json.load(open(sys.argv[-1]))
assert sys.argv[-2].endswith("learn_motion.py") and "-I" in sys.argv
mode = open({CTRL!r}).read().strip() if os.path.exists({CTRL!r}) else "ok"
if job["kind"] == "youtube":
    print("MUX stage download", flush=True)
    json.dump(job["youtube"], open(job["dir"] + ".yt.json", "w"))
    open(os.path.join(job["dir"], "video.mp4"), "wb").write(b"video")
else:
    assert open(job["video"], "rb").read(8)[4:8] == b"ftyp"
print("MUX stage landmarks", flush=True)
for i in range(1, 5):
    if mode == "wait" and i == 2:
        while not os.path.exists({CTRL!r} + ".go"):
            time.sleep(0.02)
    print("MUX frame", i * 30, 120, flush=True)
for p in glob.glob(os.path.join(os.path.dirname(job["out"]), "video.*")):
    os.unlink(p)
open(os.path.dirname(job["out"]) + ".deleted", "w").write("yes")
print("MUX video deleted", flush=True)
if mode == "fail":
    print("ValueError: a person was found in only 3 of 120 frames", flush=True)
    sys.exit(2)
c = ML.clip_from_bvh(ML.parse_bvh(open({os.path.join(RIG, "fixtures", "cmu_35_01_30fps.bvh")!r}).read()), fps=job["fps"])
json.dump(ML.pack(c), open(job["out"], "w"))
print("MUX stats " + json.dumps({{"frames": c["frames"], "fps": c["fps"], "found": 118, "of": 120, "metres": 2.5}}), flush=True)
print("MUX done", flush=True)
''')
os.chmod(MPY, os.stat(MPY).st_mode | stat.S_IEXEC)
YTDLP = os.path.join(tmp, "yt-dlp")
open(YTDLP, "w").write(f'''#!{sys.executable}
import json, sys
q = sys.argv[-1]
if "boom" in q:
    print("ERROR: unable to reach YouTube", file=sys.stderr)
    sys.exit(1)
n = int(q.split(":")[0][len("ytsearch"):])
print(json.dumps({{"entries": [{{"id": "abcdefghij%d" % i, "title": "Runway walk %d" % i, "channel": "Some channel", "duration": 61.4}} for i in range(n)]
                  + [{{"id": "../etc", "title": "bad id"}}]}}))
''')
os.chmod(YTDLP, os.stat(YTDLP).st_mode | stat.S_IEXEC)
os.environ.update({"MUX_MOTION_DRIVE": os.path.join(tmp, "no-drive"), "MUX_MOTION_HOME": MOTION, "MUX_MOTION_COLD": os.path.join(MOTION, "cold"), "MUX_MOTION_CMU": os.path.join(MOTION, "cmu"),
                   "MUX_MOTION_PYTHON": MPY, "MUX_MOTION_YTDLP": YTDLP, "MUX_MOTION_POSE_MODEL": os.path.join(MOTION, "models", "pose.task"),
                   "MUX_MOTION_NEED_GB": "0"})
os.environ.update({"MUX_BODYFIT_PYTHON": BFPY, "MUX_BODYFIT_NEED_GB": "0", "MUX_BODY_NEED_GB": "0", "MPFB_DATA": os.path.join(tmp, "mpfb-data"),
                   "MUX_BODYFIT_WEIGHTS": os.path.join(tmp, "weights")})
os.environ.update({"MUX_SCENE_FFMPEG": FFMPEG, "MUX_PERF_NEED_GB": "0", "MUX_SCENE_BLENDER": STUB, "MUX_SCENE_WORK": os.path.join(tmp, "jobs"), "MUX_SCENE_ASSETS": os.path.join(tmp, "assets"),
                   "MUX_SCENE_NEED_GB": "0", "MUX_SCENE_QUEUE": "3"})
spec = importlib.util.spec_from_file_location("scene_server", os.path.join(here, "scene_server.py"))
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)
err = io.StringIO()
real_stderr = sys.stderr


def glb():
    body = b'{"asset":{"version":"2.0"},"nodes":[{"name":"kestrel-4417 tower","extras":{"thread":{"words":"kestrel-4417 brick"}}}]}'
    while len(body) % 4:
        body += b" "
    chunk = struct.pack("<II", len(body), 0x4E4F534A) + body
    return b"glTF" + struct.pack("<II", 2, 12 + len(chunk)) + chunk


GLB = base64.b64encode(glb()).decode()
CAMS = [{"id": "front", "pos": [0, 1.6, 8], "quat": [0, 0, 0, 1], "focalMm": 35, "sensorMm": [36, 24]},
        {"id": "side", "pos": [8, 1.6, 0], "quat": [0, 0.7071, 0, 0.7071], "focalMm": 50, "sensorMm": [36, 24]}]
ASK = {"glb_b64": GLB, "cameras": CAMS, "size": "320x180", "sky": {"preset": "golden"}, "dress": {"ground": "grass", "look": "kestrel-4417"}, "quality": "draft"}

server = S.start(0)
PORT = server.server_address[1]
threading.Thread(target=server.serve_forever, daemon=True).start()


def mode(m):
    for p in (CTRL, CTRL + ".go"):
        if os.path.exists(p):
            os.unlink(p)
    open(CTRL, "w").write(m)


def call(method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=30)
    c.request(method, path, body=json.dumps(body) if body is not None else None, headers={"content-type": "application/json"})
    r = c.getresponse()
    data = r.read()
    ctype = r.getheader("content-type")
    c.close()
    return r.status, (json.loads(data) if ctype == "application/json" else data), ctype


def wait(jid, until=("succeeded", "failed", "cancelled"), timeout=20):
    t = time.time()
    kind = ("performances" if jid.startswith("perf_") else "motions/learn" if jid.startswith("motion_") else "bodies/fit" if jid.startswith("bodyfit_")
            else "bodies" if jid.startswith("body_") else "renders")
    while time.time() - t < timeout:
        st, j, _ = call("GET", f"/v1/scenes/{kind}/{jid}")
        if j["status"] in until:
            return j
        time.sleep(0.05)
    raise AssertionError(f"{jid} still {j['status']}")


class Jobs(unittest.TestCase):
    def setUp(self):
        sys.stderr = err
        S.NEED_GB = 0
        mode("ok")

    def tearDown(self):
        sys.stderr = real_stderr
        open(CTRL + ".go", "w").close()  # never leave a stub waiting
        S._queue.join()

    def test_models_says_what_it_is(self):
        st, j, _ = call("GET", "/v1/models")
        self.assertEqual(st, 200)
        self.assertEqual(j["data"][0]["id"], "blender")
        self.assertEqual(j["data"][0]["route"], "scene-render")
        self.assertFalse(j["data"][0]["loaded"])
        self.assertEqual(j["data"][0]["need_gb"], 0)

    def test_a_render_from_queue_to_files(self):
        st, j, _ = call("POST", "/v1/scenes/renders", ASK)
        self.assertEqual(st, 202, j)
        self.assertEqual((j["status"], j["model"]), ("queued", "scene-render"))
        self.assertRegex(j["id"], r"^scene_[0-9a-f]{24}$")
        done = wait(j["id"])
        self.assertEqual(done["status"], "succeeded", done)
        self.assertEqual(done["progress"], 1.0)
        self.assertEqual(done["cameras"], ["front", "side"])
        s = done["stats"]
        self.assertEqual((s["samples"], s["quality"], s["size"], s["triangles"], s["device"]), (32, "draft", "320x180", 12, "STUB"))
        self.assertIn("peak_gb", s)
        self.assertIn("seconds", s)
        self.assertNotIn("secret", s)  # only the stats the contract names pass on
        st, body, ctype = call("GET", f"/v1/scenes/renders/{j['id']}/colour?camera=side")
        self.assertEqual((st, ctype), (200, "image/png"))
        self.assertEqual(body, b"\x89PNG colour side")
        st, body, ctype = call("GET", f"/v1/scenes/renders/{j['id']}/depth?camera=front")
        self.assertEqual((st, ctype), (200, "image/png"))
        self.assertEqual(S.L.read_png16(body)[2], [[1000, 0]])
        # a render with two cameras needs camera=; one it does not have is 404
        self.assertEqual(call("GET", f"/v1/scenes/renders/{j['id']}/colour")[0], 400)
        self.assertEqual(call("GET", f"/v1/scenes/renders/{j['id']}/colour?camera=top")[0], 404)
        self.assertEqual(call("GET", f"/v1/scenes/renders/{j['id']}/normals?camera=front")[0], 404)
        # the set itself is gone from disk once rendered; the pictures stay
        left = sorted(os.listdir(os.path.join(S.WORK, j["id"])))
        self.assertNotIn("set.glb", left)
        self.assertNotIn("job.json", left)
        self.assertIn("colour-0.png", left)

    def test_one_camera_and_one_pass(self):
        st, j, _ = call("POST", "/v1/scenes/renders", {**ASK, "cameras": CAMS[:1], "passes": ["depth"]})
        done = wait(j["id"])
        self.assertEqual(done["passes"], ["depth"])
        self.assertEqual(call("GET", f"/v1/scenes/renders/{j['id']}/depth")[0], 200)   # one camera: camera= may be left out
        self.assertEqual(call("GET", f"/v1/scenes/renders/{j['id']}/colour")[0], 404)

    def test_progress_moves_and_cancel_stops_blender(self):
        mode("wait")
        st, j, _ = call("POST", "/v1/scenes/renders", ASK)
        running = wait(j["id"], ("running",))
        t = time.time()
        while time.time() - t < 5:
            p = call("GET", f"/v1/scenes/renders/{j['id']}")[1]["progress"]
            if p > 0.08:
                break
            time.sleep(0.05)
        self.assertGreater(p, 0.08, "Cycles' Sample lines move the progress")
        self.assertEqual(call("GET", f"/v1/scenes/renders/{j['id']}/colour?camera=front")[0], 409)
        proc = next(x.proc for x in S._jobs.values() if x.id == j["id"])
        st, c, _ = call("POST", f"/v1/scenes/renders/{j['id']}/cancel")
        self.assertEqual((st, c["status"]), (200, "cancelled"))
        proc.wait(timeout=5)
        self.assertIsNotNone(proc.returncode, "Blender is stopped")
        S._queue.join()
        self.assertEqual(wait(j["id"])["status"], "cancelled")
        self.assertFalse(os.path.exists(os.path.join(S.WORK, j["id"])), "a cancelled job leaves nothing on disk")
        self.assertEqual(running["status"], "running")

    def test_cancel_while_queued_and_queue_full(self):
        mode("wait")
        ids = [call("POST", "/v1/scenes/renders", ASK)[1]["id"] for _ in range(3)]
        st, j, _ = call("POST", "/v1/scenes/renders", ASK)
        self.assertEqual((st, j["error"]["type"]), (429, "queue_full"))
        self.assertIn("busy", j["error"]["message"])
        self.assertEqual(call("POST", f"/v1/scenes/renders/{ids[2]}/cancel")[1]["status"], "cancelled")
        open(CTRL + ".go", "w").close()
        S._queue.join()
        self.assertEqual([wait(i)["status"] for i in ids], ["succeeded", "succeeded", "cancelled"])

    def test_busy_when_the_mac_is_short_of_memory(self):
        S.NEED_GB = 10_000
        real, S.available_gb = S.available_gb, lambda: 3.0  # vm_stat is macOS's: off a Mac the free memory is said here
        try:
            st, j, _ = call("POST", "/v1/scenes/renders", ASK)
            self.assertEqual((st, j["error"]["type"]), (429, "busy"))
            self.assertIn("the Mac is busy", j["error"]["message"])
            self.assertEqual(call("GET", "/v1/models")[1]["data"][0]["need_gb"], 10_000)
            S.PERF_NEED_GB = 6
            st, j, _ = call("POST", "/v1/scenes/performances", TAKE)
            self.assertEqual((st, j["error"]["type"]), (429, "busy"))
            self.assertIn("a performance render needs about 6 GB", j["error"]["message"])
        finally:
            S.available_gb, S.PERF_NEED_GB = real, 0

    def test_failures_say_why_and_clean_up(self):
        for m, words in (("fail", "the stub fails"), ("early", "")):
            mode(m)
            st, j, _ = call("POST", "/v1/scenes/renders", ASK)
            done = wait(j["id"])
            self.assertEqual(done["status"], "failed")
            self.assertEqual(done["error"]["type"], "server_error")
            self.assertIn(words, done["error"]["message"])
            self.assertFalse(os.path.exists(os.path.join(S.WORK, j["id"])))

    def test_bad_input_is_400_before_anything_runs(self):
        for body in ({}, {**ASK, "cameras": []}, {**ASK, "size": "huge"}, {**ASK, "glb_b64": "bm90IGEgZ2xi"}, {**ASK, "quality": "best"}):
            st, j, _ = call("POST", "/v1/scenes/renders", body)
            self.assertEqual(st, 400, body.keys())
            self.assertEqual(j["error"]["type"], "invalid_request_error")
        self.assertEqual(call("GET", "/v1/scenes/renders/scene_nope")[0], 404)
        self.assertEqual(call("POST", "/v1/scenes/renders/scene_nope/cancel")[0], 404)

    def test_kept_an_hour_then_gone(self):
        st, j, _ = call("POST", "/v1/scenes/renders", {**ASK, "cameras": CAMS[:1]})
        wait(j["id"])
        d = os.path.join(S.WORK, j["id"])
        self.assertTrue(os.path.isdir(d))
        S._jobs[j["id"]].finished -= S.KEEP_S + 1
        self.assertEqual(call("GET", f"/v1/scenes/renders/{j['id']}")[0], 404)
        self.assertFalse(os.path.exists(d))

    def test_nothing_of_the_set_is_logged(self):
        mode("fail")
        wait(call("POST", "/v1/scenes/renders", ASK)[1]["id"])
        self.assertNotIn("kestrel", err.getvalue())



TAKE = {"take": {"fps": 12, "seconds": 1, "tracks": {"jawOpen": [[0, 0], [0.5, 1, "easeOut"], [1, 0]], "head.yaw": [[0, 0], [1, 20]],
                                                    "gaze.x": [[0, -0.5]]}}, "size": "256x448", "framing": "face", "quality": "draft"}


class Performances(unittest.TestCase):
    setUp = Jobs.setUp
    tearDown = Jobs.tearDown

    def test_a_take_from_queue_to_clip(self):
        st, j, _ = call("POST", "/v1/scenes/performances", TAKE)
        self.assertEqual(st, 202, j)
        self.assertRegex(j["id"], r"^perf_[0-9a-f]{24}$")
        self.assertEqual((j["object"], j["status"], j["model"]), ("scene.performance", "queued", "scene-render"))
        done = wait(j["id"])
        self.assertEqual(done["status"], "succeeded", done)
        self.assertEqual(done["progress"], 1.0)
        for k in ("seconds", "blender_seconds", "encode_seconds", "peak_gb", "bytes"):
            self.assertIn(k, done["stats"])
        self.assertEqual((done["stats"]["frames"], done["stats"]["fps"], done["stats"]["size"], done["stats"]["framing"]), (12, 12, "256x448", "face"))
        st, body, ctype = call("GET", f"/v1/scenes/performances/{j['id']}/video")
        self.assertEqual((st, ctype, body), (200, "video/mp4", b"MP4 12"))
        d = os.path.join(S.WORK, j["id"])
        self.assertEqual(sorted(os.listdir(d)), ["performer.mp4"], "the frames and the job's keys are gone")
        seen = json.load(open(d + ".seen.json"))
        self.assertEqual(len(seen["keys"]), 12)
        self.assertEqual(len(seen["head"]), 12)
        self.assertEqual(seen["keys"]["1"]["eyeLookInLeft"], 0.5)
        self.assertEqual(seen["samples"], 16)
        # a render id is not a performance and the other way round
        self.assertEqual(call("GET", f"/v1/scenes/renders/{j['id']}")[0], 404)

    def test_cancel_stops_it_and_bad_input_is_400(self):
        mode("wait")
        st, j, _ = call("POST", "/v1/scenes/performances", TAKE)
        wait(j["id"], until=("running",))
        t = time.time()
        while S._jobs[j["id"]].progress <= 0.1 and time.time() - t < 10:
            time.sleep(0.02)
        self.assertGreater(S._jobs[j["id"]].progress, 0.1)
        self.assertEqual(call("GET", f"/v1/scenes/performances/{j['id']}/video")[0], 409)
        self.assertEqual(call("POST", f"/v1/scenes/performances/{j['id']}/cancel")[1]["status"], "cancelled")
        self.assertEqual(wait(j["id"])["status"], "cancelled")
        S._queue.join()
        self.assertFalse(os.path.exists(os.path.join(S.WORK, j["id"])))
        for body, words in (({}, "take is required"), ({**TAKE, "size": "250x448"}, "size"),
                            ({"take": {**TAKE["take"], "tracks": {"smile": [[0, 1]]}}}, "take.tracks.smile")):
            st, e, _ = call("POST", "/v1/scenes/performances", body)
            self.assertEqual(st, 400)
            self.assertIn(words, e["error"]["message"])
        self.assertEqual(call("GET", "/v1/scenes/performances/perf_nope")[0], 404)
        self.assertEqual(call("POST", "/v1/scenes/performances/perf_nope/cancel")[0], 404)

    def test_failures_say_why_and_clean_up(self):
        for m, words in (("fail", "the stub fails"), ("early", "Blender wrote 2 of 12 frames")):
            mode(m)
            st, j, _ = call("POST", "/v1/scenes/performances", TAKE)
            done = wait(j["id"])
            self.assertEqual(done["status"], "failed")
            self.assertIn(words, done["error"]["message"])
            self.assertFalse(os.path.exists(os.path.join(S.WORK, j["id"])))
        self.assertNotIn("jawOpen", err.getvalue())

    def test_kept_an_hour_then_gone(self):
        st, j, _ = call("POST", "/v1/scenes/performances", TAKE)
        wait(j["id"])
        S._jobs[j["id"]].finished -= S.KEEP_S + 1
        self.assertEqual(call("GET", f"/v1/scenes/performances/{j['id']}")[0], 404)
        self.assertFalse(os.path.exists(os.path.join(S.WORK, j["id"])))


def photo(marker=b"lark-8812"):
    return base64.b64encode(b"\xff\xd8\xff\xe0" + marker + b"\x00" * 2048).decode()


class Bodies(unittest.TestCase):
    setUp = Jobs.setUp
    tearDown = Jobs.tearDown

    def left(self, jid):
        d = os.path.join(S.WORK, jid)
        return sorted(os.path.relpath(os.path.join(r, f), d) for r, _, fs in os.walk(d) for f in fs) if os.path.isdir(d) else None

    def test_a_fit_from_photos_to_dials_and_the_photos_are_gone(self):
        st, j, _ = call("POST", "/v1/scenes/bodies/fit", {"images_b64": [photo(), "data:image/jpeg;base64," + photo()],
                                                          "hints": {"height_cm": 176, "age_years": 25, "weights": {"1": 0.7}}})
        self.assertEqual(st, 202, j)
        self.assertRegex(j["id"], r"^bodyfit_[0-9a-f]{24}$")
        self.assertEqual((j["object"], j["status"]), ("scene.body_fit", "queued"))
        done = wait(j["id"])
        self.assertEqual(done["status"], "succeeded", done)
        r = done["result"]
        self.assertEqual((r["macros"]["gender"], r["thread"]["european"], r["targets"]["upperLegLength"], r["age_years"]), (0.003, 1.0, 0.03, 26.3))
        self.assertEqual([p["photo"] for p in r["photos"]], [0, 1])
        self.assertEqual(r["overlays"], [])
        self.assertEqual((done["stats"]["photos"], done["stats"]["found"]), (2, 2))
        self.assertEqual(self.left(j["id"]), [], "every photo and copy of it is deleted")
        self.assertEqual(json.load(open(S.WORK + "." + j["id"] + ".inbox.json")), ["0.jpg", "1.jpg"])
        hints = json.load(open(os.path.join(S.WORK, j["id"]) + ".hints.json"))
        self.assertEqual(hints, {"height_cm": 176.0, "age_years": 25.0, "weights": {"1": 0.7}, "overlays": False})
        self.assertEqual(call("GET", f"/v1/scenes/bodies/fit/{j['id']}/overlay?photo=0")[0], 404)
        self.assertEqual(call("GET", f"/v1/scenes/bodies/{j['id']}")[0], 404, "a fit is not a body")
        self.assertNotIn("lark-8812", err.getvalue())

    def test_overlays_only_when_asked_and_kept_an_hour(self):
        st, j, _ = call("POST", "/v1/scenes/bodies/fit", {"images_b64": [photo()], "overlays": True})
        done = wait(j["id"])
        self.assertEqual(done["result"]["overlays"], [{"photo": 0, "view": "overlay"}, {"photo": 0, "view": "side"}])
        self.assertEqual(self.left(j["id"]), ["run/0_overlay.jpg", "run/0_side.jpg"])
        st, body, ctype = call("GET", f"/v1/scenes/bodies/fit/{j['id']}/overlay?photo=0&view=side")
        self.assertEqual((st, ctype, body[3:]), (200, "image/jpeg", b" side 0"))
        self.assertEqual(call("GET", f"/v1/scenes/bodies/fit/{j['id']}/overlay?photo=1")[0], 404)
        self.assertEqual(call("GET", f"/v1/scenes/bodies/fit/{j['id']}/overlay?photo=../result&view=x")[0], 404)
        S._jobs[j["id"]].finished -= S.KEEP_S + 1
        self.assertEqual(call("GET", f"/v1/scenes/bodies/fit/{j['id']}")[0], 404)
        self.assertIsNone(self.left(j["id"]))

    def test_under_18_is_422_and_a_young_fit_is_refused(self):
        for body in ({"images_b64": [photo()], "hints": {"age_years": 16}}, {"images_b64": [photo()], "hints": {"macros": {"age": 0.2}}}):
            st, e, _ = call("POST", "/v1/scenes/bodies/fit", body)
            self.assertEqual((st, e["error"]["type"]), (422, "age_floor"), e)
        st, e, _ = call("POST", "/v1/scenes/bodies", {"macros": {"age": 0.3}})
        self.assertEqual((st, e["error"]["type"]), (422, "age_floor"))
        mode("young")
        st, j, _ = call("POST", "/v1/scenes/bodies/fit", {"images_b64": [photo()], "overlays": True})
        done = wait(j["id"])
        self.assertEqual((done["status"], done["error"]["type"]), ("failed", "age_floor"))
        self.assertNotIn("result", done)
        self.assertIsNone(self.left(j["id"]))

    def test_failures_say_why_and_delete_the_photos(self):
        for m, words in (("nobody", "no person was found in any of the 1 photos"), ("fail", "the stub fails")):
            mode(m)
            st, j, _ = call("POST", "/v1/scenes/bodies/fit", {"images_b64": [photo()]})
            done = wait(j["id"])
            self.assertEqual(done["status"], "failed")
            self.assertIn(words, done["error"]["message"])
            self.assertIsNone(self.left(j["id"]))
        self.assertNotIn("lark-8812", err.getvalue())

    def test_cancel_deletes_the_photos(self):
        mode("wait")
        st, j, _ = call("POST", "/v1/scenes/bodies/fit", {"images_b64": [photo()]})
        wait(j["id"], until=("running",))
        t = time.time()
        while S._jobs[j["id"]].progress < 0.35 and time.time() - t < 10:
            time.sleep(0.02)
        self.assertEqual(call("POST", f"/v1/scenes/bodies/fit/{j['id']}/cancel")[1]["status"], "cancelled")
        self.assertEqual(wait(j["id"])["status"], "cancelled")
        S._queue.join()
        self.assertIsNone(self.left(j["id"]))

    def test_bad_input_is_400_and_missing_backend_503(self):
        for body, words in (({}, "images_b64"), ({"images_b64": ["!!"]}, "not base64"), ({"images_b64": [photo()], "x": 1}, "unknown field"),
                            ({"images_b64": [base64.b64encode(b"GIF89a" + b"\0" * 3000).decode()]}, "JPEG, PNG or WebP")):
            st, e, _ = call("POST", "/v1/scenes/bodies/fit", body)
            self.assertEqual(st, 400, body)
            self.assertIn(words, e["error"]["message"])
        st, e, _ = call("POST", "/v1/scenes/bodies", {"targets": {"tail": 1}})
        self.assertEqual((st, e["error"]["message"]), (400, "unknown target tail"))
        old = S.BODYFIT_PYTHON
        S.BODYFIT_PYTHON = os.path.join(tmp, "no-venv")
        try:
            st, e, _ = call("POST", "/v1/scenes/bodies/fit", {"images_b64": [photo()]})
            self.assertEqual((st, e["error"]["type"]), (503, "backend_missing"))
        finally:
            S.BODYFIT_PYTHON = old
        self.assertEqual(call("GET", "/v1/scenes/bodies/fit/bodyfit_nope")[0], 404)
        self.assertEqual(call("POST", "/v1/scenes/bodies/body_nope/cancel")[0], 404)

    def test_a_body_glb_with_thread_names(self):
        st, j, _ = call("POST", "/v1/scenes/bodies", {"macros": {"sex": 0.003, "age": 0.51, "european": 1, "bustSize": 0.48},
                                                       "targets": {"upperLegLength": 0.03, "lowerLegLength": -0.081}})
        self.assertEqual(st, 202, j)
        self.assertRegex(j["id"], r"^body_[0-9a-f]{24}$")
        done = wait(j["id"])
        self.assertEqual(done["status"], "succeeded", done)
        self.assertEqual(done["result"]["morphs"], ["dial:sex", "dial:sex:min", "target:upperLegLength"])
        self.assertEqual(done["result"]["measurements"]["height_cm"], 165.9)
        self.assertEqual(done["result"]["bones"], ["Root", "pelvis", "head"])
        self.assertIn("target:upperLegLength", done["stats"]["joint_checks"][0])
        seen = json.load(open(os.path.join(S.WORK, j["id"]) + ".seen.json"))
        self.assertEqual((seen["macros"]["gender"], seen["macros"]["cupsize"], seen["macros"]["race"]["caucasian"], seen["dials"]), (0.003, 0.48, 1.0, True))
        self.assertEqual(seen["targets"], {"upperLegLength": 0.03, "lowerLegLength": -0.081})
        st, body, ctype = call("GET", f"/v1/scenes/bodies/{j['id']}/glb")
        self.assertEqual((st, ctype, body), (200, "model/gltf-binary", b"glTF stub body"))
        self.assertEqual(self.left(j["id"]), ["body.glb"], "the job file is gone")
        self.assertEqual(call("GET", f"/v1/scenes/bodies/fit/{j['id']}")[0], 404, "a body is not a fit")
        mode("fail")
        st, j, _ = call("POST", "/v1/scenes/bodies", {})
        done = wait(j["id"])
        self.assertEqual(done["status"], "failed")
        self.assertIn("the stub fails", done["error"]["message"])


MP4 = base64.b64encode(b"\x00\x00\x00\x18ftypisom" + b"\x00" * 2048).decode()


class Motions(unittest.TestCase):
    setUp = Jobs.setUp
    tearDown = Jobs.tearDown

    def test_search_finds_by_words(self):
        st, j, _ = call("GET", "/v1/scenes/motions?q=catwalk")
        self.assertEqual(st, 200, j)
        ids = [d["id"] for d in j["data"]]
        self.assertEqual(ids[0], "bandai-2-walk-feminine-003", "the professional runway pick leads")
        self.assertEqual((j["data"][0]["source"]["kind"], j["data"][0]["source"]["licence"]), ("bandai", "CC BY-NC 4.0"))
        self.assertIn("cmu-137_38", ids)
        for q in ("runway", "model%20walk"):
            self.assertEqual(call("GET", "/v1/scenes/motions?q=" + q)[1]["data"][0]["id"], "bandai-2-walk-feminine-003")
        self.assertEqual(call("GET", "/v1/scenes/motions?q=walk&limit=1")[1]["data"].__len__(), 1)
        self.assertEqual(call("GET", "/v1/scenes/motions?limit=0")[0], 400)
        self.assertIn("limit", call("GET", "/v1/scenes/motions?limit=x")[1]["error"]["message"])

    def test_a_styled_walk_from_the_library(self):
        e = S.MO.ML.STYLED_BY_ID["bandai-2-walk-feminine-019"]
        st, j, _ = call("GET", "/v1/scenes/motions/bandai-2-walk-feminine-019?walk=1&seconds=1.5")
        self.assertEqual(st, 503, j)
        self.assertIn("--fetch-styles", j["error"]["message"])
        dst = os.path.join(MOTION, "library", "bandai-namco", e["file"])
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy(os.path.join(RIG, "fixtures", "bandai_walk_feminine_019_trim.bvh"), dst)
        st, c, _ = call("GET", "/v1/scenes/motions/bandai-2-walk-feminine-019?walk=1&seconds=1.5&rate=1.1")
        self.assertEqual(st, 200, c)
        self.assertEqual((c["id"], c["fps"], c["frames"]), ("bandai-2-walk-feminine-019", 24, 36))
        self.assertIn("CC BY-NC 4.0", c["source"]["credit"])

    def test_a_cmu_clip_cut_to_its_walk(self):
        st, c, _ = call("GET", "/v1/scenes/motions/cmu-35_01?walk=1&seconds=1.5&fps=30")
        self.assertEqual(st, 200, c)
        self.assertEqual((c["format"], c["fps"], c["id"]), ("mux.motion/1", 30, "cmu-35_01"))
        self.assertLessEqual(c["frames"], 45)
        self.assertIn("mocap.cs.cmu.edu", c["source"]["credit"])
        self.assertEqual(len(c["window_s"] if "window_s" in c else c["source"]["window_s"]), 2)
        st, c, _ = call("GET", "/v1/scenes/motions/cmu-35_01?start=0.5&end=1.5&rate=1.25")
        self.assertEqual((st, c["frames"]), (200, 19))
        for path, words in (("cmu-35_01?fps=5", "fps"), ("cmu-35_01?rate=3", "rate"), ("cmu-35_01?start=2&end=1", "end"),
                            ("cmu-35_01?seconds=x", "seconds")):
            st, e, _ = call("GET", "/v1/scenes/motions/" + path)
            self.assertEqual(st, 400, path)
            self.assertIn(words, e["error"]["message"])
        self.assertEqual(call("GET", "/v1/scenes/motions/cmu-..%2f1_1")[0], 404)
        self.assertEqual(call("GET", "/v1/scenes/motions/learned-0000000000000000")[0], 404)
        # in the index but not copied in: 503 naming the command, nothing fetched from here
        st, e, _ = call("GET", "/v1/scenes/motions/cmu-137_38")
        self.assertEqual((st, e["error"]["type"]), (503, "backend_missing"))
        self.assertIn("deploy/motion.sh --fetch cmu-137_38", e["error"]["message"])

    def test_learn_from_an_upload_into_the_library(self):
        st, j, _ = call("POST", "/v1/scenes/motions/learn", {"video_b64": MP4, "name": "Runway turn", "fps": 30})
        self.assertEqual(st, 202, j)
        self.assertRegex(j["id"], r"^motion_[0-9a-f]{24}$")
        done = wait(j["id"])
        self.assertEqual(done["status"], "succeeded", done)
        self.assertEqual(done["object"], "scene.motion_learn")
        mid = done["stats"]["motion_id"]
        self.assertRegex(mid, r"^learned-[0-9a-f]{16}$")
        S._queue.join()
        self.assertEqual((done["stats"]["found"], done["stats"]["of"]), (118, 120))
        self.assertEqual((done["engine"], done["stats"]["engine"]), ("mediapipe", "mediapipe"), "without the pose3d venv: mediapipe")
        self.assertFalse(os.path.exists(os.path.join(S.WORK, j["id"])), "nothing of the video stays")
        self.assertTrue(os.path.exists(os.path.join(S.WORK, j["id"]) + ".deleted"))
        st, c, _ = call("GET", f"/v1/scenes/motions/{mid}")
        self.assertEqual((st, c["id"], c["fps"], c["source"]["kind"]), (200, mid, 30, "video"))
        hits = call("GET", "/v1/scenes/motions?q=runway+turn")[1]["data"]
        self.assertEqual(hits[0]["id"], mid)
        self.assertEqual(hits[0]["title"], "Runway turn")
        # a take walks it
        st, p, _ = call("POST", "/v1/scenes/performances", {"take": {"fps": 12, "seconds": 1, "body": {"motion": mid}}, "quality": "draft"})
        self.assertEqual(st, 202, p)
        done = wait(p["id"])
        self.assertEqual(done["status"], "succeeded", done)
        self.assertEqual((done["stats"]["framing"], done["stats"]["size"], done["stats"]["frames"]), ("full-body", "1344x768", 12))
        seen = json.load(open(os.path.join(S.WORK, p["id"]) + ".seen.json"))
        self.assertEqual((seen["clip"]["fps"], seen["clip"]["format"]), (12, "mux.motion/1"))

    def test_learn_from_youtube_keeps_only_the_motion(self):
        st, j, _ = call("POST", "/v1/scenes/motions/learn", {"youtube_url": "https://youtu.be/dQw4w9WgXcQ?t=3", "start": 12, "end": 20.5})
        self.assertEqual(st, 202, j)
        done = wait(j["id"])
        self.assertEqual(done["status"], "succeeded", done)
        asked = json.load(open(os.path.join(S.WORK, j["id"]) + ".yt.json"))
        self.assertEqual(asked, {"id": "dQw4w9WgXcQ", "start": 12.0, "end": 20.5})
        meta = json.load(open(os.path.join(MOTION, "learned", done["stats"]["motion_id"] + ".meta.json")))
        self.assertNotIn("dQw4w9WgXcQ", json.dumps(meta), "the video's address is not kept")
        self.assertEqual(meta["source"]["kind"], "youtube")
        self.assertNotIn("dQw4w9WgXcQ", err.getvalue())

    def test_learn_bad_input_is_400_and_failures_clean_up(self):
        for body, words in (({}, "send one of"), ({"video_b64": MP4, "youtube_url": "https://youtu.be/dQw4w9WgXcQ"}, "send one of"),
                            ({"video_b64": "!!"}, "video_b64"), ({"video_b64": base64.b64encode(b"x" * 4096).decode()}, "mp4, mov or webm"),
                            ({"youtube_url": "https://evil.example/watch?v=dQw4w9WgXcQ", "start": 0, "end": 5}, "youtube_url"),
                            ({"youtube_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "end": 5}, "start"),
                            ({"youtube_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "start": 0, "end": 31}, "at most 30"),
                            ({"youtube_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "start": 9, "end": 5}, "end"),
                            ({"video_b64": MP4, "fps": 5}, "fps"), ({"video_b64": MP4, "name": ""}, "name"),
                            ({"video_b64": MP4, "engine": "openpose"}, "engine")):
            st, e, _ = call("POST", "/v1/scenes/motions/learn", body)
            self.assertEqual(st, 400, (body.keys(), e))
            self.assertIn(words, e["error"]["message"])
        st, e, _ = call("POST", "/v1/scenes/motions/learn", {"video_b64": MP4, "engine": "rtmw-motionbert"})
        self.assertEqual((st, e["error"]["type"]), (503, "backend_missing"))
        self.assertIn("deploy/pose3d.sh --setup", e["error"]["message"])
        mode("fail")
        st, j, _ = call("POST", "/v1/scenes/motions/learn", {"video_b64": MP4})
        done = wait(j["id"])
        self.assertEqual(done["status"], "failed")
        self.assertIn("only 3 of 120", done["error"]["message"])
        self.assertFalse(os.path.exists(os.path.join(S.WORK, j["id"])))
        mode("wait")
        st, j, _ = call("POST", "/v1/scenes/motions/learn", {"video_b64": MP4})
        wait(j["id"], until=("running",))
        self.assertEqual(call("POST", f"/v1/scenes/motions/learn/{j['id']}/cancel")[1]["status"], "cancelled")
        self.assertEqual(wait(j["id"])["status"], "cancelled")
        S._queue.join()
        self.assertFalse(os.path.exists(os.path.join(S.WORK, j["id"])))
        self.assertEqual(call("GET", "/v1/scenes/motions/learn/motion_nope")[0], 404)
        self.assertEqual(call("GET", f"/v1/scenes/performances/{j['id']}")[0], 404)

    def test_youtube_search(self):
        st, j, _ = call("POST", "/v1/scenes/motions/youtube-search", {"q": "runway walk", "limit": 3})
        self.assertEqual(st, 200, j)
        self.assertEqual(len(j["data"]), 3, "an id that isn't YouTube's shape is dropped")
        self.assertEqual(j["data"][0], {"id": "abcdefghij0", "title": "Runway walk 0", "channel": "Some channel", "duration": 61,
                                        "url": "https://www.youtube.com/watch?v=abcdefghij0", "thumbnail": "https://i.ytimg.com/vi/abcdefghij0/hqdefault.jpg"})
        for body, words in (({}, "q is required"), ({"q": "x", "limit": 50}, "limit")):
            st, e, _ = call("POST", "/v1/scenes/motions/youtube-search", body)
            self.assertEqual(st, 400)
            self.assertIn(words, e["error"]["message"])
        st, e, _ = call("POST", "/v1/scenes/motions/youtube-search", {"q": "boom"})
        self.assertEqual((st, e["error"]["type"]), (502, "upstream_error"))

    def test_take_body_validation(self):
        for body, words in (({"motion": "cmu-35_01"}, None), ({"motion": "nope"}, "take.body.motion: no such motion"),
                            ({"motion": "cmu-35_01", "rate": 4}, "take.body.rate"), ({"clip": {"format": "x"}}, "take.body.clip.format"),
                            ({"motion": "cmu-35_01", "clip": {}}, "one of motion"), ({"move": 1}, "take.body.move")):
            st, e, _ = call("POST", "/v1/scenes/performances", {"take": {"fps": 12, "seconds": 1, "body": body}, "quality": "draft"})
            if words is None:
                self.assertEqual(st, 202, e)
                wait(e["id"])
            else:
                self.assertEqual(st, 400, (body, e))
                self.assertIn(words, e["error"]["message"])
        for take, words in (({"tracks": {"hipsY": [[0, 0.1]]}}, "take.tracks.hipsY is one of Thread's body keys"),
                            ({"body_shape": {"macros": {"age": 0.2}}}, "take.body_shape.macros.age is under 18"),
                            ({"body_shape": {"targets": {"upperleg": 0.1}}}, "take.body_shape.targets.upperleg is not a target"),
                            ({"body": {"motion": "cmu-35_01", "on_spot": "yes"}}, "take.body.on_spot")):
            t = {"fps": 12, "seconds": 1, "body": {"motion": "cmu-35_01"}, **take}
            st, e, _ = call("POST", "/v1/scenes/performances", {"take": t})
            self.assertEqual(st, 400, (take, e))
            self.assertIn(words, e["error"]["message"])
        st, e, _ = call("POST", "/v1/scenes/performances", {**TAKE, "framing": "full-body"})
        self.assertIn("full-body goes with take.body", e["error"]["message"])
        st, e, _ = call("POST", "/v1/scenes/performances", {"take": {**TAKE["take"], "body_shape": {"macros": {"gender": 0}}}, "framing": "face"})
        self.assertIn("body_shape goes with take.body", e["error"]["message"])

    def test_a_take_with_face_and_body_together(self):
        take = {"fps": 12, "seconds": 1, "body": {"motion": "cmu-35_01", "rate": 1.2, "on_spot": True},
                "body_shape": {"macros": {"gender": 0.0, "height": 0.62, "age": 0.51}, "targets": {"lowerLegLength": -0.08}},
                "tracks": {"mouthSmileLeft": [[0, 0], [1, 0.8]], "head.yaw": [[0, 0], [1, -14]], "gaze.x": [[0, 0.5]]}}
        st, j, _ = call("POST", "/v1/scenes/performances", {"take": take, "framing": "medium", "quality": "draft"})
        self.assertEqual(st, 202, j)
        done = wait(j["id"])
        self.assertEqual(done["status"], "succeeded", done)
        self.assertEqual((done["stats"]["framing"], done["stats"]["frames"]), ("medium", 12))
        self.assertTrue(done["stats"]["body"]["on_spot"])
        seen = json.load(open(os.path.join(S.WORK, j["id"]) + ".seen.json"))
        self.assertEqual((len(seen["keys"]), len(seen["head"])), (12, 12))
        self.assertAlmostEqual(seen["keys"]["12"]["mouthSmileLeft"], 0.8 * 11 / 12, places=4)
        self.assertEqual(seen["keys"]["1"]["eyeLookOutLeft"], 0.5, "gaze goes to the eye units")
        self.assertAlmostEqual(seen["head"]["12"][0], -14 * 11 / 12, places=3)
        self.assertEqual((seen["macros"]["height"], seen["targets"], seen["on_spot"]), (0.62, {"lowerLegLength": -0.08}, True))
        self.assertEqual((seen["aim"], seen["lens"]), ("spine_03", 50))
        self.assertNotIn("mouthSmileLeft", err.getvalue(), "the take is never logged")

if __name__ == "__main__":
    unittest.main()
