"""The scene server's job API with a stub Blender: no Blender, no GPU, no Mac.

Run: python3 server/scene/test_scene_server.py   (standard library only)
The stub stands where Blender's binary is: it reads the job the server wrote, prints Cycles-like progress and the
"MUX " lines render_scene.py prints, and writes a colour and a depth PNG per camera, or misbehaves when told (wait,
fail, stop early). Everything after that is the server's own: validation, the queue, progress, cancel, files by
camera, busy (429), expiry and the job folder's clean-up, and no word of the set in its log.
What it cannot prove: that Blender renders the set (try_scene.py on the Mac; docs/scene-render.md).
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
job = json.load(open(sys.argv[sys.argv.index("--") + 1]))
mode = open({CTRL!r}).read().strip() if os.path.exists({CTRL!r}) else "ok"
print("Blender 5.3.1 (stub)", flush=True)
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
os.environ.update({"MUX_SCENE_BLENDER": STUB, "MUX_SCENE_WORK": os.path.join(tmp, "jobs"), "MUX_SCENE_ASSETS": os.path.join(tmp, "assets"),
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
    while time.time() - t < timeout:
        st, j, _ = call("GET", f"/v1/scenes/renders/{jid}")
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
        st, j, _ = call("POST", "/v1/scenes/renders", ASK)
        self.assertEqual((st, j["error"]["type"]), (429, "busy"))
        self.assertIn("the Mac is busy", j["error"]["message"])
        self.assertEqual(call("GET", "/v1/models")[1]["data"][0]["need_gb"], 10_000)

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


if __name__ == "__main__":
    unittest.main()
