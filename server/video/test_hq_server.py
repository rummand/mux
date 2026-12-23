"""The video-hq server (LTX-2.3 through ltx-2-mlx) without its weights: the job API, validation, the AI label that is
always on, the command it builds, progress, stats, the memory and swap guards, and cancel — with a stand-in ltx-2-mlx
that prints progress bars like the real one and writes a clip with ffmpeg.

Run: ~/.mux/video-hq-venv/bin/python server/video/test_hq_server.py  (any Python with numpy and Pillow, and ffmpeg)
What it cannot prove: the pictures of the real model. That is deploy/video-hq.sh's test clip, on the Mac.
"""
import base64, http.client, importlib.util, io, json, os, stat, subprocess, sys, tempfile, threading, time

here = os.path.dirname(os.path.abspath(__file__))
tmp = tempfile.mkdtemp(prefix="mux-hq-test-")
os.environ["MUX_VIDEO_GPU_LOCK"] = os.path.join(tmp, "video-gpu.lock")
for d in ("pack", "gemma"):
    os.makedirs(os.path.join(tmp, d))
os.environ["MUX_HQ_PACK"] = os.path.join(tmp, "pack")
os.environ["MUX_HQ_GEMMA"] = os.path.join(tmp, "gemma")
os.environ["MUX_HQ_CONTROL_LORA"] = os.path.join(tmp, "union.safetensors")
os.environ["MUX_HQ_MIN_FREE_GB"] = "0"
os.environ["MUX_HQ_MAX_SWAP_GB"] = "0"
os.environ["MUX_HQ_WAIT_MEM_S"] = "0"
os.environ["MUX_LORA_DIR"] = os.path.join(tmp, "loras")
os.makedirs(os.path.join(tmp, "loras", "ltx2"))
# The stand-in: records its arguments, prints two tqdm-like bars, writes an mp4 of the asked size and frame count.
# FAKE_SLEEP makes it slow (for cancel); FAKE_FAIL makes it die like an out-of-memory Metal allocation.
fake = os.path.join(tmp, "ltx-2-mlx")
with open(fake, "w") as f:
    f.write(f"""#!{sys.executable}
import json, os, subprocess, sys, time
a = sys.argv[1:]
open(os.path.join({tmp!r}, "args.json"), "w").write(json.dumps(a))
if os.environ.get("FAKE_FAIL"):
    print("[metal::malloc] Resource limit exceeded: out of memory", flush=True); sys.exit(1)
for total in (8, 3):
    for i in range(total + 1):
        sys.stdout.write(f"\\r  Denoising: {{i * 100 // total}}%| {{i}}/{{total}} [00:01<00:01, 1.00s/it]"); sys.stdout.flush()
        time.sleep(float(os.environ.get("FAKE_SLEEP", "0")))
    print(flush=True)
g = lambda k: a[a.index(k) + 1]
subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=0x406080:s={{g('--width')}}x{{g('--height')}}:r={{g('--frame-rate')}}",
                "-frames:v", g("--frames"), "-pix_fmt", "yuv420p", g("--output")], check=True)
""")
os.chmod(fake, os.stat(fake).st_mode | stat.S_IEXEC)
os.environ["MUX_HQ_CLI"] = fake

spec = importlib.util.spec_from_file_location("hq_server", os.path.join(here, "hq_server.py"))
hq = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hq)
vs = hq.vs

import numpy as np
from PIL import Image

ok = lambda name: print(f"ok {name}", flush=True)
args = lambda: json.load(open(os.path.join(tmp, "args.json")))


def png_b64(size, color=(200, 30, 40)):
    b = io.BytesIO(); Image.new("RGB", size, color).save(b, format="PNG"); return base64.b64encode(b.getvalue()).decode()


def mp4_b64(w, h, n, fps=16):
    p = os.path.join(tmp, f"ctl-{w}x{h}-{n}.mp4")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=s={w}x{h}:r={fps}", "-frames:v", str(n), "-pix_fmt", "yuv420p", p], check=True)
    return base64.b64encode(open(p, "rb").read()).decode()


server = hq.start(0)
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


def wait(jid, limit=60):
    t = time.time()
    while time.time() - t < limit:
        s, j = call("GET", f"/v1/videos/{jid}")
        if j["status"] in ("succeeded", "failed", "cancelled"):
            return j
        time.sleep(0.05)
    raise AssertionError(j)


def frames_of(data):
    p = os.path.join(tmp, "got.mp4"); open(p, "wb").write(data)
    probe = json.loads(subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries", "stream=width,height,nb_read_frames:format_tags",
                                       "-of", "json", p], capture_output=True, text=True).stdout)
    return probe


# ── the job API: text to video, the label always on ──────────────────────────────────────────────────────────────
s, j = call("GET", "/health")
assert s == 200 and j["data"][0]["id"] == "ltx-2.3-22b", j
BASE = {"model": "video-hq", "prompt": "A woman walks along a glass wall at golden hour", "seconds": 2, "size": "768x448", "seed": 5}
s, j = call("POST", "/v1/videos/generations", BASE)
assert s == 202 and j["model"] == "ltx-2.3-22b", (s, j)
done = wait(j["id"])
assert done["status"] == "succeeded", done
assert done["label_burned"] is True, done                     # no label asked: it is burned in all the same
assert done["stats"]["seconds"] >= 0 and "peak_gb" in done["stats"], done
a = args()
assert a[:2] == ["generate", "--distilled"] and "--no-audio" in a and "--low-ram" in a, a
g = lambda k: a[a.index(k) + 1]
assert (g("--width"), g("--height"), g("--frames"), g("--frame-rate"), g("--seed")) == ("768", "448", "49", "24", "5"), a  # 48 → 8k+1
assert g("--model") == os.environ["MUX_HQ_PACK"] and g("--gemma") == os.environ["MUX_HQ_GEMMA"] and "--image" not in a, a
s, data = call("GET", f"/v1/videos/{j['id']}/content")
p = frames_of(data)
st = p["streams"][0]
assert (st["width"], st["height"], int(st["nb_read_frames"])) == (768, 448, 48), p   # trimmed to seconds × fps
assert p["format"]["tags"].get("comment") == "AI-generated", p["format"]
# the mark is in the pixels: the bottom-right corner is no longer the stand-in's flat 0x406080
px = subprocess.run(["ffmpeg", "-v", "error", "-i", os.path.join(tmp, "got.mp4"), "-vf", "select=eq(n\\,47)", "-frames:v", "1", "-f", "rawvideo",
                     "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
last = np.frombuffer(px, np.uint8).reshape(448, 768, 3)
assert abs(int(last[5, 5, 2]) - 0x80) < 8 and np.abs(last[410:430, 700:740].astype(int) - [0x40, 0x60, 0x80]).max() > 40
ok("text to video: distilled, low-ram, no audio, 8k+1 frames trimmed to seconds × fps, the AI label in every frame and the metadata, stats")

s, j = call("POST", "/v1/videos/generations", {**BASE, "label": {"text": "AI-generated · Thread", "position": "top-left"}})
done = wait(j["id"])
assert done["label_burned"] is True, done
ok("a label asked for is used as asked")

# ── first frame and control ──────────────────────────────────────────────────────────────────────────────────────
open(os.environ["MUX_HQ_CONTROL_LORA"], "wb").write(b"x")
s, j = call("POST", "/v1/videos/generations", {**BASE, "size": "1280x704", "seconds": 1, "fps": 24, "image_b64": png_b64((1344, 768)),
                                               "control": {"type": "depth", "video_b64": mp4_b64(640, 360, 20), "strength": 0.8}})
done = wait(j["id"])
assert done["status"] == "succeeded", done
a = args()
assert a[0] == "ic-lora" and g("--lora") == os.environ["MUX_HQ_CONTROL_LORA"] and a[a.index("--lora") + 2] == "1.0", a
i = a.index("--image")
assert a[a.index("--video-conditioning") + 2] == "0.8" and a[i + 1].endswith("first.png") and a[i + 2:i + 4] == ["0", "1.0"], a
assert (g("--width"), g("--height"), g("--frames")) == ("1280", "704", "25"), a
ok("first frame (frame 0, strength 1) and control (Union-Control IC-LoRA, its strength) go to ic-lora")

# the control is fitted before LTX sees it: w×h, the clip's fps, exactly 8k+1 frames (the last held)
d = tempfile.mkdtemp(dir=tmp)
out = hq.prepare_control(base64.b64decode(mp4_b64(640, 360, 20)), 768, 448, 49, 24, d)
pr = json.loads(subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries", "stream=width,height,nb_read_frames", "-of", "json", out],
                               capture_output=True, text=True).stdout)["streams"][0]
assert (pr["width"], pr["height"], int(pr["nb_read_frames"])) == (768, 448, 49), pr
ok("the control video is cropped to fill, resampled to the clip's fps and held to 8k+1 frames")

# ── LoRAs from mux's library: a camera LoRA alone (generate) and beside the IC-LoRA (ic-lora) ──────────────────────
cam = os.path.join(tmp, "loras", "ltx2", "ltx-camera-dolly-in.safetensors")
open(cam, "wb").write(b"x")
L = [{"id": "ltx-camera-dolly-in", "scale": 0.75, "sha256": "ab" * 32, "path": cam}]
s, j = call("POST", "/v1/videos/generations", {**BASE, "loras": L})
done = wait(j["id"])
assert done["status"] == "succeeded" and done["loras_applied"] == [{"id": "ltx-camera-dolly-in", "scale": 0.75, "sha256": "ab" * 32}], done
a = args()
assert a[:2] == ["generate", "--distilled"] and a[a.index("--lora") + 1:a.index("--lora") + 3] == [cam, "0.75"], a
s, j = call("POST", "/v1/videos/generations", {**BASE, "loras": L, "control": {"type": "edges", "video_b64": mp4_b64(640, 360, 20)}})
assert wait(j["id"])["status"] == "succeeded"
a = args()
lo = [a[i + 1:i + 3] for i, x in enumerate(a) if x == "--lora"]
assert a[0] == "ic-lora" and lo == [[os.environ["MUX_HQ_CONTROL_LORA"], "1.0"], [cam, "0.75"]], a
for bad in ([{"id": "x", "scale": 1, "path": "/etc/passwd"}], [{"id": "x", "scale": 2.5, "path": cam}], L * 4):
    s, j = call("POST", "/v1/videos/generations", {**BASE, "loras": bad})
    assert s == 400 and "loras" in j["error"]["message"], (bad, s, j)
ok("a camera LoRA rides with --lora: alone on generate, after the Union-Control IC-LoRA on ic-lora; loras_applied on the job; outside paths refused")

# ── 400s ─────────────────────────────────────────────────────────────────────────────────────────────────────────
for change, word in [({"label": False}, "label"), ({"model": "video"}, "model"), ({"seconds": 11}, "seconds"), ({"fps": 60}, "fps"),
                     ({"size": "832x480"}, "size"), ({"prompt": " "}, "prompt"), ({"seed": -1}, "seed"),
                     ({"control": {"type": "normal", "video_b64": "AA=="}}, "control.type"), ({"control": {"type": "pose"}}, "control.video_b64"),
                     ({"control": {"type": "depth", "video_b64": "AA==", "format": "png16-zip"}}, "control.format"),
                     ({"reference_images_b64": ["AA=="]}, "reference_images_b64"), ({"image_b64": "bm90IGFuIGltYWdl"}, "image_b64"),
                     ({"label": {"position": "middle"}}, "label.position")]:
    s, j = call("POST", "/v1/videos/generations", {**BASE, **change})
    assert s == 400 and word in j["error"]["message"], (change, s, j)
ok("400 names what is wrong; the label cannot be turned off")

# ── failures, guards and cancel ──────────────────────────────────────────────────────────────────────────────────
os.environ["FAKE_FAIL"] = "1"
s, j = call("POST", "/v1/videos/generations", BASE)
done = wait(j["id"])
assert done["status"] == "failed" and done["error"]["type"] == "out_of_memory" and "label_burned" in done and not done["label_burned"], done
del os.environ["FAKE_FAIL"]
ok("a Metal out-of-memory in ltx-2-mlx is out_of_memory, and no label is claimed")

hq.MIN_FREE_GB, real_avail = 10**6, vs.available_gb
vs.available_gb = lambda: 12.0
s, j = call("POST", "/v1/videos/generations", BASE)
done = wait(j["id"])
assert done["status"] == "failed" and done["error"]["type"] == "out_of_memory" and "12 GB free" in done["error"]["message"], done
hq.MIN_FREE_GB, vs.available_gb = 0, real_avail
hq.MAX_SWAP_GB, real_swap = 30, hq.swap_gb
hq.swap_gb = lambda: 31.5          # already deep in swap (other work), with the memory free: the clip runs
s, j = call("POST", "/v1/videos/generations", BASE)
assert wait(j["id"])["status"] == "succeeded"
swaps = iter([24.0])
hq.swap_gb = lambda: next(swaps, 36.0)   # then this clip pushes it 12 GB deeper, past 30: stopped
os.environ["FAKE_SLEEP"] = "0.5"
s, j = call("POST", "/v1/videos/generations", BASE)
done = wait(j["id"])
del os.environ["FAKE_SLEEP"]
assert done["status"] == "failed" and done["error"]["type"] == "out_of_memory" and "swap" in done["error"]["message"], done
hq.MAX_SWAP_GB, hq.swap_gb = 0, real_swap
hq.MIN_FREE_GB, hq.WAIT_MEM_S = 30, 20
left = iter([12.0, 12.0])
vs.available_gb = lambda: next(left, 64.0)   # short twice (another model still loaded), then let go
s, j = call("POST", "/v1/videos/generations", BASE)
done = wait(j["id"])
assert done["status"] == "succeeded", done
hq.MIN_FREE_GB, hq.WAIT_MEM_S, vs.available_gb = 0, 0, real_avail
ok("too little memory: waited for, then refused in words; swap from before is no reason to wait, a clip that adds to it is stopped")

os.environ["FAKE_SLEEP"] = "0.3"
s, j = call("POST", "/v1/videos/generations", BASE)
t = time.time()
while call("GET", f"/v1/videos/{j['id']}")[1]["progress"] < 0.1:
    assert time.time() - t < 20
    time.sleep(0.05)
mid = call("GET", f"/v1/videos/{j['id']}")[1]
assert mid["status"] == "running" and 0.05 < mid["progress"] < 0.95, mid
s, c = call("POST", f"/v1/videos/{j['id']}/cancel")
assert c["status"] == "cancelled", c
done = wait(j["id"])
assert done["status"] == "cancelled", done
time.sleep(0.5)
assert not subprocess.run(["pgrep", "-f", fake], capture_output=True).stdout.strip(), "the child is still running"
del os.environ["FAKE_SLEEP"]
ok("progress follows the two denoising bars; a cancel kills ltx-2-mlx at once")

assert hq.frames_for(96) == 97 and hq.frames_for(97) == 97 and hq.frames_for(1) == 1 and hq.frames_for(120) == 121
ok("frames_for: 8k+1")
print("all hq_server tests passed")
