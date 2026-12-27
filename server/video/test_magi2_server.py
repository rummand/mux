"""magi2_server.py (route video-magi-2, deploy/video-magi2.sh) without its weights: a stand-in Shuttrr worker that writes
a 125-frame 12.5 fps clip with sound. Checks the request Shuttrr's magi2 adapter gets (size, 50 steps, guidance, stream
residency, no references), that the clip comes back 10 s with its sound, the label at the clip's size, and the 400s.

Run: ~/.mux/singularity-venv/bin/python server/video/test_magi2_server.py  (any Python with numpy and Pillow, and ffmpeg)
What it cannot prove: the real model's pictures and sound. That is deploy/video-magi2.sh's test clip, on the Mac.
"""
import http.client, importlib.util, json, os, subprocess, sys, tempfile, threading, time

here = os.path.dirname(os.path.abspath(__file__))
tmp = tempfile.mkdtemp(prefix="mux-magi2-test-")
os.environ["MUX_VIDEO_GPU_LOCK"] = os.path.join(tmp, "video-gpu.lock")
model_dir, home = os.path.join(tmp, "model"), os.path.join(tmp, "home")
for d in (model_dir, home):
    os.makedirs(d)
open(os.path.join(model_dir, "shuttrr.json"), "w").write('{"format": "shuttrr-magi2-preview"}')
open(os.path.join(home, "config.json"), "w").write("{}")
os.environ.update({
    "MUX_SINGULARITY_DIR": model_dir, "MUX_SINGULARITY_HOME": home,
    "MUX_SINGULARITY_MIN_FREE_GB": "20", "MUX_SINGULARITY_MAX_SWAP_GB": "0", "MUX_SINGULARITY_WAIT_MEM_S": "0",
})
fake = os.path.join(tmp, "fake_worker.py")
with open(fake, "w") as f:
    f.write(f"""import json, os, subprocess, sys
out = lambda m: (sys.stdout.write(json.dumps(m) + "\\n"), sys.stdout.flush())
for line in sys.stdin:
    m = json.loads(line)
    if m["op"] == "hello":
        out({{"ev": "ready", "version": "test", "pid": os.getpid(), "protocol": 1}})
    elif m["op"] == "run":
        open(os.path.join({tmp!r}, "run.json"), "w").write(json.dumps(m))
        r = m["job"]["request"]
        out({{"ev": "progress", "id": m["id"], "progress": 0.5, "stage": "denoise 25/50"}})
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=0x806040:s={{r['width']}}x{{r['height']}}:r=12.5",
                        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100", "-ac", "2", "-frames:v", "125", "-t", "10",
                        "-pix_fmt", "yuv420p", "-c:a", "aac", r["output"]], check=True)
        out({{"ev": "done", "id": m["id"], "result": {{"output": r["output"], "seconds": 1.0, "peak_bytes": 9 * 1024**3}}}})
""")

spec = importlib.util.spec_from_file_location("magi2_server", os.path.join(here, "magi2_server.py"))
mg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mg)
mg.ss.WORKER = [sys.executable, fake]
vs = mg.vs
vs.available_gb = lambda: 64.0

ok = lambda name: print(f"ok {name}", flush=True)
run_req = lambda: json.load(open(os.path.join(tmp, "run.json")))["job"]["request"]

server = mg.start(0)
port = server.server_address[1]
threading.Thread(target=server.serve_forever, daemon=True).start()


def call(method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    c.request(method, path, body=json.dumps(body).encode() if body is not None else None, headers={"content-type": "application/json"})
    r = c.getresponse(); out = r.read(); c.close()
    try:
        return r.status, json.loads(out)
    except ValueError:
        return r.status, out


def clip(body):
    s, j = call("POST", "/v1/videos/generations", body)
    assert s == 202, (s, j)
    t = time.time()
    while time.time() - t < 60:
        s, d = call("GET", f"/v1/videos/{j['id']}")
        if d["status"] in ("succeeded", "failed", "cancelled"):
            break
        time.sleep(0.05)
    assert d["status"] == "succeeded", d
    s, data = call("GET", f"/v1/videos/{j['id']}/content")
    p = os.path.join(tmp, "got.mp4"); open(p, "wb").write(data)
    probe = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height,channels,sample_rate,nb_frames:format=duration",
                                       "-of", "json", p], capture_output=True, text=True).stdout)
    return d, run_req(), probe


s, j = call("GET", "/health")
assert s == 200 and j["data"][0]["id"] == "magi-2-preview", j
BASE = {"model": "video-magi-2", "prompt": "A woman walks through a glass pavilion at golden hour", "seed": 3}

d, r, probe = clip(BASE)
assert (r["model"], r["width"], r["height"], r["frames"], r["fps"], r["steps"], r["seed"]) == ("magi2-preview", 448, 256, 125, 12.5, 30, 3), r
assert r["params"] == {"video_guidance": 5.0, "audio_guidance": 7.0, "residency": "stream"} and r["inputs"] == {}, r
v = [x for x in probe["streams"] if x["codec_type"] == "video"][0]
a = [x for x in probe["streams"] if x["codec_type"] == "audio"]
assert (v["width"], v["height"]) == (448, 256) and a and abs(float(probe["format"]["duration"]) - 10) < 0.2, probe
assert d["seconds"] == 10 and d["fps"] == 12.5 and d["stats"]["peak_gb"] >= 9 and not d.get("label_burned"), d
ok("default: 448x256, 30 steps, guidance 5/7, streamed, 10 s at 12.5 fps with sound, no mark unless asked")

d, r, probe = clip({**BASE, "size": "448x768", "steps": 30, "video_guidance": 4, "label": {}, "negative_prompt": "blurry"})
v = [x for x in probe["streams"] if x["codec_type"] == "video"][0]
assert (r["width"], r["height"], r["steps"], r["params"]["video_guidance"], r["negative_prompt"]) == (448, 768, 30, 4.0, "blurry"), r
assert (v["width"], v["height"]) == (448, 768) and d["label_burned"] is True, (v, d)
ok("portrait 448x768, 30 steps, a negative prompt; the label asked for is burned in every frame")

d, r, probe = clip({**BASE, "audio": False})
assert not [x for x in probe["streams"] if x["codec_type"] == "audio"], probe
ok("audio: false leaves the track out")

for change, word in [({"model": "video-h3"}, "video-magi-2"), ({"size": "1344x768"}, "1088"), ({"size": "900x512"}, "16"),
                     ({"seconds": 5}, "10 s"), ({"steps": 4}, "steps"), ({"reference_images_b64": ["x"]}, "prompt only"),
                     ({"image_b64": "x"}, "prompt only"), ({"video_guidance": 40}, "video_guidance"), ({"prompt": " "}, "prompt")]:
    s, j = call("POST", "/v1/videos/generations", {**BASE, **change})
    assert s == 400 and word in j["error"]["message"], (change, s, j)
ok("400s: other routes' names, sizes over 1088 or off the 16 grid, other lengths, few steps, pictures")

os.remove(os.path.join(model_dir, "shuttrr.json"))
s, j = call("POST", "/v1/videos/generations", BASE)
t = time.time()
while call("GET", f"/v1/videos/{j['id']}")[1]["status"] not in ("failed", "succeeded") and time.time() - t < 30:
    time.sleep(0.05)
d = call("GET", f"/v1/videos/{j['id']}")[1]
assert d["status"] == "failed" and "MAGI-2 weights are missing" in d["error"]["message"] and "deploy/video-magi2.sh" in d["error"]["message"], d
ok("missing weights name the model and its deploy script")
print("all ok")
