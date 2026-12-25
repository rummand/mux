"""The video-interpolate server (RIFE 4.25 in MLX) without MLX or weights: the job API, validation, the AI label that is
always on, the sound put back, progress, cancel, and the worker's frame plan — with a stand-in rife_worker that writes
the clip at the asked fps with ffmpeg.

Run: python3 server/video/test_interpolate_server.py  (any Python with numpy and Pillow, and ffmpeg)
What it cannot prove: RIFE's frames themselves. That is deploy/must-haves.sh's test, on the Mac.
"""
import base64, http.client, importlib.util, json, os, stat, subprocess, sys, tempfile, threading, time

here = os.path.dirname(os.path.abspath(__file__))
tmp = tempfile.mkdtemp(prefix="mux-interp-test-")
os.environ["MUX_VIDEO_GPU_LOCK"] = os.path.join(tmp, "video-gpu.lock")
weights = os.path.join(tmp, "rife-4.25")
os.makedirs(weights)
open(os.path.join(weights, "model.safetensors"), "wb").write(b"x")
os.environ["MUX_INTERP_WEIGHTS"] = weights
fake = os.path.join(tmp, "rife_worker.py")
with open(fake, "w") as f:
    f.write(f"""import json, os, subprocess, sys, time
a = sys.argv[1:]
open(os.path.join({tmp!r}, "args.json"), "w").write(json.dumps(a))
if os.environ.get("FAKE_FAIL"):
    print("RuntimeError: [metal::malloc] out of memory", flush=True); sys.exit(1)
g = lambda k: a[a.index(k) + 1]
for i in range(1, 11):
    print(f"\\r{{i}}/10 [", end="", flush=True)
    time.sleep(float(os.environ.get("FAKE_SLEEP", "0")))
subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", a[0], "-vf", f"fps={{g('--fps')}}", "-an", "-pix_fmt", "yuv420p", a[1]], check=True)
""")
os.environ["MUX_INTERP_WORKER"] = fake

spec = importlib.util.spec_from_file_location("interpolate_server", os.path.join(here, "interpolate_server.py"))
ip = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ip)
spec_w = importlib.util.spec_from_file_location("rife_worker", os.path.join(here, "rife_worker.py"))
rw = importlib.util.module_from_spec(spec_w)
spec_w.loader.exec_module(rw)

ok = lambda name: print(f"ok {name}", flush=True)
args = lambda: json.load(open(os.path.join(tmp, "args.json")))
g = lambda a, k: a[a.index(k) + 1]

# ── the worker's frame plan: every output frame at k / fps, a source frame where one falls, else RIFE at t ──────────
p = rw.plan(25, 24, 48)
assert len(p) == 49 and p[0] == (0, 0.0) and p[1] == (0, 0.5) and p[2] == (1, 0.0) and p[-1] == (24, 0.0), p
p = rw.plan(25, 24, 60)                     # 2.5x: 61 frames, source frames every 5th, t in 0.4 steps
assert len(p) == 61 and p[5] == (2, 0.0) and abs(p[1][1] - 0.4) < 1e-9 and abs(p[2][1] - 0.8) < 1e-9 and p[-1] == (24, 0.0), p
p = rw.plan(17, 16, 48)
assert len(p) == 49 and all(t < 1 for _, t in p) and max(i for i, _ in p) == 16
ok("the worker's plan: 24→48 halves, 24→60 in fifths, 16→48 in thirds; first and last frames are the source's")


def clip_b64(w, h, n, fps, audio=True):
    path = os.path.join(tmp, f"in-{w}x{h}-{n}-{fps}.mp4")
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=s={w}x{h}:r={fps}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100", "-shortest"]
    cmd += ["-frames:v", str(n), "-pix_fmt", "yuv420p", path]
    subprocess.run(cmd, check=True)
    return base64.b64encode(open(path, "rb").read()).decode()


server = ip.start(0)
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


def wait(jid, limit=60):
    t = time.time()
    while time.time() - t < limit:
        s, j = call("GET", f"/v1/videos/{jid}")
        if j["status"] in ("succeeded", "failed", "cancelled"):
            return j
        time.sleep(0.05)
    raise AssertionError(j)


def probe(data):
    path = os.path.join(tmp, "got.mp4"); open(path, "wb").write(data)
    return json.loads(subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_streams", "-show_format", "-of", "json", path],
                                     capture_output=True, text=True).stdout)


CLIP = clip_b64(320, 192, 25, 24)
s, j = call("POST", "/v1/videos/interpolate", {"model": "video-interpolate", "video_b64": CLIP, "fps": 60})
assert s == 202 and j["model"] == "rife-4.25", (s, j)
done = wait(j["id"])
assert done["status"] == "succeeded" and done["label_burned"] is True, done
assert done["stats"]["fps"] == 60 and done["stats"]["input_fps"] == 24 and done["stats"]["frames"] == 61 and done["stats"]["scale"] == 1.0, done
a = args()
assert g(a, "--src-fps") == "24" and g(a, "--fps") == "60" and g(a, "--size") == "320x192" and g(a, "--weights") == weights, a
s, data = call("GET", f"/v1/videos/{j['id']}/content")
pr = probe(data)
v = next(x for x in pr["streams"] if x["codec_type"] == "video")
assert v["avg_frame_rate"] == "60/1" and (v["width"], v["height"]) == (320, 192), v
assert any(x["codec_type"] == "audio" for x in pr["streams"]), "the source's sound is put back"
assert pr["format"]["tags"].get("comment") == "AI-generated", pr["format"]
ok("24 → 60 fps: RIFE's clip with the AI label in every frame and the metadata, the source's sound kept, stats")

s, j = call("POST", "/v1/videos/interpolate", {"video_b64": clip_b64(256, 144, 17, 16, audio=False), "factor": 3})
done = wait(j["id"])
assert done["status"] == "succeeded" and done["stats"]["fps"] == 48 and done["stats"]["frames"] == 49, done
s, j = call("POST", "/v1/videos/interpolate", {"video_b64": CLIP, "label": {"text": "AI-generated · Thread", "position": "top-left"}})
done = wait(j["id"])
assert done["status"] == "succeeded" and done["stats"]["fps"] == 48 and done["label_burned"], done
ok("factor 3 (16 → 48 fps, no sound in, none out); the default is 2x; a label asked for is used as asked")

s, j = call("POST", "/v1/videos/generations", {"video_b64": CLIP})
assert s == 400 and "interpolate" in j["error"]["message"], j
for change, word in [({"label": False}, "label"), ({"model": "video"}, "model"), ({"fps": 20}, "fps"), ({"fps": 24}, "more than"),
                     ({"factor": 5}, "factor"), ({"fps": 48, "factor": 2}, "not both"), ({"factor": 4, "fps": None}, None),
                     ({"scale": 0.3}, "scale"), ({"prompt": "x"}, "prompt"), ({"source_video_id": "video_x"}, "gateway"),
                     ({"video_b64": base64.b64encode(b"not a video").decode()}, "not a video"), ({"video_b64": clip_b64(64, 64, 1, 24)}, "2 frames")]:
    body = {"video_b64": CLIP, **change}
    body = {k: v for k, v in body.items() if v is not None}
    s, j = call("POST", "/v1/videos/interpolate", body)
    if word is None:
        assert s == 202, (change, s, j)
        wait(j["id"])
        continue
    assert s == 400 and word in j["error"]["message"], (change, s, j)
ok("400 names what is wrong; the label cannot be turned off; fps or factor, more than the source's, at most 4x and 120")

os.environ["FAKE_FAIL"] = "1"
s, j = call("POST", "/v1/videos/interpolate", {"video_b64": CLIP})
done = wait(j["id"])
assert done["status"] == "failed" and "RIFE stopped" in done["error"]["message"] and not done["label_burned"], done
del os.environ["FAKE_FAIL"]
os.environ["FAKE_SLEEP"] = "0.3"
s, j = call("POST", "/v1/videos/interpolate", {"video_b64": CLIP})
t = time.time()
while call("GET", f"/v1/videos/{j['id']}")[1]["progress"] < 0.1:
    assert time.time() - t < 20
    time.sleep(0.05)
s, c = call("POST", f"/v1/videos/{j['id']}/cancel")
assert wait(j["id"])["status"] == "cancelled"
time.sleep(0.5)
assert not subprocess.run(["pgrep", "-f", fake], capture_output=True).stdout.strip(), "the worker is still running"
del os.environ["FAKE_SLEEP"]
os.unlink(os.path.join(weights, "model.safetensors"))
s, j = call("POST", "/v1/videos/interpolate", {"video_b64": CLIP})
done = wait(j["id"])
assert done["status"] == "failed" and "must-haves" in done["error"]["message"], done
ok("a worker failure fails the job without claiming the label; progress follows the worker; cancel kills it; missing weights say what to run")
print("all interpolate_server tests passed")
