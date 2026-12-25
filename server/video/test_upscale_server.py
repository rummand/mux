"""The video-upscale server (Kandinsky VSR 2.0 through Shuttrr's worker) without its weights: the job API, validation
(361 frames, 2560 on the long side, factor 2 or 4), the run request it sends the worker, the source's sound kept, no AI
label unless asked (then in every frame), progress, stats, failures and cancel — with a stand-in worker that speaks
Shuttrr's JSON-lines protocol and scales the clip with ffmpeg.

Run: ~/.mux/singularity-venv/bin/python server/video/test_upscale_server.py  (any Python with numpy and Pillow, and ffmpeg)
What it cannot prove: the pictures of the real model. That is deploy/video-upscale.sh's test, on the Mac.
"""
import base64, http.client, importlib.util, json, os, subprocess, sys, tempfile, threading, time

here = os.path.dirname(os.path.abspath(__file__))
tmp = tempfile.mkdtemp(prefix="mux-upscale-test-")
os.environ["MUX_VIDEO_GPU_LOCK"] = os.path.join(tmp, "video-gpu.lock")
model_dir, home = os.path.join(tmp, "model"), os.path.join(tmp, "home")
for d in ("transformer", "vae", "latent_upscaler", "scheduler"):
    os.makedirs(os.path.join(model_dir, d))
os.makedirs(home)
open(os.path.join(home, "config.json"), "w").write("{}")
os.environ.update(MUX_UPSCALE_DIR=model_dir, MUX_UPSCALE_HOME=home, MUX_UPSCALE_MIN_FREE_GB="0", MUX_UPSCALE_MAX_SWAP_GB="0",
                  MUX_UPSCALE_WAIT_MEM_S="0")
# The stand-in worker: answers hello with ready, records the run message, sends progress, scales inputs.video by the
# factor (the first 1 + 4k frames, sound copied as Shuttrr does), says done. FAKE_SLEEP makes it slow (for cancel);
# FAKE_FAIL makes it fail as Shuttrr refuses a clip that cannot fit.
fake = os.path.join(tmp, "fake_worker.py")
with open(fake, "w") as f:
    f.write(f"""import json, os, subprocess, sys, time
out = lambda m: (sys.stdout.write(json.dumps(m) + "\\n"), sys.stdout.flush())
for line in sys.stdin:
    m = json.loads(line)
    if m["op"] == "hello":
        out({{"ev": "ready", "version": "test", "pid": os.getpid(), "protocol": 1}})
    elif m["op"] == "run":
        open(os.path.join({tmp!r}, "run.json"), "w").write(json.dumps(m))
        r = m["job"]["request"]
        print("loading the upscaler", file=sys.stderr, flush=True)
        if os.environ.get("FAKE_FAIL"):
            out({{"ev": "failed", "id": m["id"], "error": "This clip needs about 70.0 GB at its peak even with the lowest memory plan, more than this Mac's 64 GB can give.", "cancelled": False}})
            continue
        for i in range(1, 5):
            time.sleep(float(os.environ.get("FAKE_SLEEP", "0")))
            out({{"ev": "progress", "id": m["id"], "progress": i / 5, "stage": f"denoise tile {{i}}/4"}})
        k = int(r["params"]["upscale_factor"])
        n = 1 + 4 * ((r["frames"] - 1) // 4)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", r["inputs"]["video"], "-vf", f"scale={{r['width'] * k}}:{{r['height'] * k}}",
                        "-frames:v", str(n), "-map", "0:v:0", "-map", "0:a:0?", "-c:v", "libx264", "-crf", "14", "-pix_fmt", "yuv420p",
                        "-c:a", "copy", r["output"]], check=True)
        out({{"ev": "done", "id": m["id"], "result": {{"output": r["output"], "seconds": 1.0, "peak_bytes": 9 * 1024**3, "frames": n,
                                                    "memory_plan": "full", "precision": "bf16", "notes": []}}}})
""")
os.environ["MUX_UPSCALE_PYTHON"] = sys.executable

spec = importlib.util.spec_from_file_location("upscale_server", os.path.join(here, "upscale_server.py"))
up = importlib.util.module_from_spec(spec)
spec.loader.exec_module(up)
up.WORKER = [sys.executable, fake]

ok = lambda name: print(f"ok {name}", flush=True)
run_msg = lambda: json.load(open(os.path.join(tmp, "run.json")))


def clip(w, h, frames, audio=True):
    p = os.path.join(tmp, f"in-{w}x{h}-{frames}.mp4")
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={w}x{h}:r=24"]
    if audio:
        cmd += ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-c:a", "aac", "-shortest"]
    subprocess.run(cmd + ["-frames:v", str(frames), "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast", p], check=True)
    return base64.b64encode(open(p, "rb").read()).decode()


server = up.start(0)
port = server.server_address[1]
threading.Thread(target=server.serve_forever, daemon=True).start()


def call(method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    c.request(method, path, body=json.dumps(body).encode() if body is not None else None, headers={"content-type": "application/json"})
    r = c.getresponse(); out = r.read(); c.close()
    try:
        return r.status, json.loads(out)
    except ValueError:
        return r.status, out


def wait(jid, limit=120):
    t = time.time()
    while time.time() - t < limit:
        s, j = call("GET", f"/v1/videos/{jid}")
        if j["status"] in ("succeeded", "failed", "cancelled"):
            return j
        time.sleep(0.05)
    raise AssertionError(j)


def probe(data):
    p = os.path.join(tmp, "got.mp4"); open(p, "wb").write(data)
    return json.loads(subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries",
                                      "stream=codec_type,width,height,nb_read_frames:format_tags", "-of", "json", p],
                                     capture_output=True, text=True).stdout)


def leftovers():
    return [f for f in os.listdir(tempfile.gettempdir()) if f.startswith("mux-upscale-in-")]


before = set(leftovers())
s, j = call("GET", "/health")
assert s == 200 and j["data"][0]["id"] == "kandinsky-vsr-2" and "busy" in j["data"][0], j

# ── the iPhone chain's shape: a portrait clip x2, sound kept, no mark ─────────────────────────────────────────────
PORTRAIT = clip(176, 320, 25)
s, j = call("POST", "/v1/videos/upscale", {"model": "video-upscale", "video_b64": PORTRAIT, "seed": 3})
assert s == 202 and j["model"] == "kandinsky-vsr-2", (s, j)
d = wait(j["id"])
assert d["status"] == "succeeded", d
assert d["size"] == "352x640" and d["factor"] == 2 and d["fps"] == 24, d
assert d["stats"]["output_size"] == "352x640" and d["stats"]["input_size"] == "176x320" and d["stats"]["peak_gb"] == 9 and d["stats"]["frames"] == 25, d
assert "label_burned" not in d, d
r = run_msg()["job"]["request"]
assert r["model"] == "kandinsky-vsr-2.0" and r["width"] == 176 and r["height"] == 320 and r["frames"] == 25 and r["seed"] == 3, r
assert r["params"]["upscale_factor"] == 2 and r["params"]["memory"] == "auto" and r["params"]["attention"] == "dense", r
assert os.path.isabs(r["inputs"]["video"]), r
s, data = call("GET", f"/v1/videos/{j['id']}/content")
assert s == 200 and isinstance(data, bytes)
streams = {x["codec_type"]: x for x in probe(data)["streams"]}
assert (streams["video"]["width"], streams["video"]["height"]) == (352, 640) and int(streams["video"]["nb_read_frames"]) == 25, streams
assert "audio" in streams, "the source's sound is kept"
assert not (set(leftovers()) - before), "the input clip is deleted after the job"
ok("a portrait clip x2: 176x320 → 352x640, the run request, stats, sound kept, no mark, input deleted")

# ── factor 4, the label in every frame (sound still kept) ────────────────────────────────────────────────────────
SMALL = clip(160, 96, 13)
s, j = call("POST", "/v1/videos/upscale", {"model": "kandinsky-vsr-2", "video_b64": SMALL, "factor": 4, "label": {"text": "Made with AI"}})
assert s == 202, j
d = wait(j["id"])
assert d["status"] == "succeeded" and d["size"] == "640x384" and d["label_burned"] is True, d
assert run_msg()["job"]["request"]["params"]["upscale_factor"] == 4
s, data = call("GET", f"/v1/videos/{j['id']}/content")
p = probe(data)
streams = {x["codec_type"]: x for x in p["streams"]}
assert (streams["video"]["width"], streams["video"]["height"]) == (640, 384) and "audio" in streams, streams
assert "Made with AI" in json.dumps(p.get("format", {})), p
import numpy as np
raw = subprocess.run(["ffmpeg", "-v", "error", "-i", os.path.join(tmp, "got.mp4"), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
frames = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 384, 640, 3)
mx, my, rgb, alpha = up.vs.label_mark(640, 384, up.vs.read_label({"text": "Made with AI"}))
cy, cx = my + rgb.shape[0] // 2, mx + 4
assert all(f[cy, cx].mean() < 90 for f in frames), "the label's dark pill is in every frame"
ok("factor 4 with a label: 160x96 → 640x384, the mark in every frame and the metadata, sound kept")

s, j = call("POST", "/v1/videos/upscale", {"video_b64": clip(64, 64, 5, audio=False), "factor": "x2"})
d = wait(j["id"])
assert s == 202 and d["status"] == "succeeded" and d["size"] == "128x128", d
s, data = call("GET", f"/v1/videos/{j['id']}/content")
assert "audio" not in {x["codec_type"] for x in probe(data)["streams"]}
ok("model defaults to video-upscale, factor \"x2\" is 2, a silent clip stays silent")

# ── what is refused, in words ───────────────────────────────────────────────────────────────────────────────────
LONG = clip(64, 64, 362, audio=False)
for body, words in [
    ({"video_b64": LONG}, "at most 361"),
    ({"video_b64": clip(1300, 720, 5, audio=False)}, "2560 on its long side"),
    ({"video_b64": clip(704, 400, 5, audio=False), "factor": 4}, "up to 640 on its long side"),
    ({"video_b64": PORTRAIT, "factor": 3}, "factor must be 2 or 4"),
    ({"video_b64": PORTRAIT, "model": "video-h3"}, "model must be video-upscale"),
    ({"video_b64": base64.b64encode(b"not a video at all").decode()}, "not a video"),
    ({}, "video_b64"),
    ({"video_url": "https://example.com/a.mp4"}, "mux's gateway"),
    ({"source_video_id": "video_abc"}, "mux's gateway"),
    ({"video_b64": PORTRAIT, "prompt": "sharper"}, "takes no prompt"),
    ({"video_b64": PORTRAIT, "seed": -1}, "seed"),
    ({"video_b64": PORTRAIT, "label": {"position": "middle"}}, "label.position"),
]:
    s, j = call("POST", "/v1/videos/upscale", body)
    assert s == 400 and words in j["error"]["message"], (list(body), s, j)
s, j = call("POST", "/v1/videos/generations", {"video_b64": PORTRAIT})
assert s == 400 and "/v1/videos/upscale" in j["error"]["message"], j
time.sleep(0.2)
assert not (set(leftovers()) - before), "a refused clip is not kept"
ok("400s: over 361 frames, over 2560 (x2) and over 640 (x4) with the sizes, factor, model, not a video, gateway fields, generations")

# ── failures and cancel ─────────────────────────────────────────────────────────────────────────────────────────
os.environ["FAKE_FAIL"] = "1"
s, j = call("POST", "/v1/videos/upscale", {"video_b64": PORTRAIT})
d = wait(j["id"])
del os.environ["FAKE_FAIL"]
assert d["status"] == "failed" and d["error"]["type"] == "out_of_memory" and "lowest memory plan" in d["error"]["message"], d
ok("Shuttrr's refusal of a clip that cannot fit is out_of_memory, in its words")

os.environ["FAKE_SLEEP"] = "0.4"
s, j = call("POST", "/v1/videos/upscale", {"video_b64": PORTRAIT})
t = time.time()
while call("GET", f"/v1/videos/{j['id']}")[1]["progress"] < 0.2:
    assert time.time() - t < 20
    time.sleep(0.05)
s2, j2 = call("POST", "/v1/videos/upscale", {"video_b64": PORTRAIT})
assert call("GET", f"/v1/videos/{j2['id']}")[1]["status"] == "queued"
call("POST", f"/v1/videos/{j2['id']}/cancel")
call("POST", f"/v1/videos/{j['id']}/cancel")
d = wait(j["id"])
del os.environ["FAKE_SLEEP"]
assert d["status"] == "cancelled" and wait(j2["id"])["status"] == "cancelled", d
time.sleep(1)
assert not (set(leftovers()) - before), "cancelled clips (running and queued) are deleted"
ok("progress follows the worker; cancel kills it, and a queued job's clip is dropped")

import shutil
shutil.rmtree(os.path.join(model_dir, "vae"))
s, j = call("POST", "/v1/videos/upscale", {"video_b64": PORTRAIT})
d = wait(j["id"])
assert d["status"] == "failed" and "deploy/video-upscale.sh" in d["error"]["message"], d
ok("missing weights name the deploy script")
print("all ok")
