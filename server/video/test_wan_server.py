"""The video-wan server (Wan 2.2 A14B through mlx-video) without its weights: the job API, validation, the AI label
that is always on, T2V and I2V, Lightning and full, LoRAs per expert, the adult rules, progress, the memory guard and
cancel — with a stand-in `mlx_video.wan_2.generate` that prints a tqdm bar like the real one and writes a clip.

Run: ~/.mux/video-wan-venv/bin/python server/video/test_wan_server.py  (any Python with numpy and Pillow, and ffmpeg)
What it cannot prove: the pictures of the real model. That is deploy/video-wan.sh's test clip, on the Mac.
"""
import base64, http.client, importlib.util, io, json, os, stat, subprocess, sys, tempfile, threading, time

here = os.path.dirname(os.path.abspath(__file__))
tmp = tempfile.mkdtemp(prefix="mux-wan-test-")
os.environ["MUX_VIDEO_GPU_LOCK"] = os.path.join(tmp, "video-gpu.lock")
for d in ("t2v", "i2v", "light/Wan2.2-T2V-A14B-4steps-lora-rank64-Seko-V2.0", "light/Wan2.2-I2V-A14B-4steps-lora-rank64-Seko-V1", "loras/wan22"):
    os.makedirs(os.path.join(tmp, d))
for d in ("Wan2.2-T2V-A14B-4steps-lora-rank64-Seko-V2.0", "Wan2.2-I2V-A14B-4steps-lora-rank64-Seko-V1"):
    for e in ("high", "low"):
        open(os.path.join(tmp, "light", d, f"{e}_noise_model.safetensors"), "wb").write(b"x")
os.environ.update({"MUX_WAN_T2V": os.path.join(tmp, "t2v"), "MUX_WAN_I2V": os.path.join(tmp, "i2v"), "MUX_WAN_LIGHTNING": os.path.join(tmp, "light"),
                   "MUX_WAN_MIN_FREE_GB": "0", "MUX_WAN_MIN_FREE_GB_LORA": "0", "MUX_WAN_MAX_SWAP_GB": "0", "MUX_WAN_WAIT_MEM_S": "0",
                   "MUX_LORA_DIR": os.path.join(tmp, "loras")})
fake = os.path.join(tmp, "mlx_video.wan_2.generate")
with open(fake, "w") as f:
    f.write(f"""#!{sys.executable}
import json, os, subprocess, sys, time
a = sys.argv[1:]
open(os.path.join({tmp!r}, "args.json"), "w").write(json.dumps(a))
if os.environ.get("FAKE_FAIL"):
    print("[metal::malloc] Resource limit exceeded: out of memory", flush=True); sys.exit(1)
g = lambda k: a[a.index(k) + 1]
print("  Prompt: " + g("--prompt"), flush=True)
total = int(g("--steps"))
for i in range(total + 1):
    sys.stdout.write(f"\\rDiffusion: {{i * 100 // total}}%| {{i}}/{{total}} [00:01<00:01, 1.00s/it]"); sys.stdout.flush()
    time.sleep(float(os.environ.get("FAKE_SLEEP", "0")))
print(flush=True)
subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=0x406080:s={{g('--width')}}x{{g('--height')}}:r=16",
                "-frames:v", g("--num-frames"), "-pix_fmt", "yuv420p", g("--output-path")], check=True)
""")
os.chmod(fake, os.stat(fake).st_mode | stat.S_IEXEC)
os.environ["MUX_WAN_CLI"] = fake

spec = importlib.util.spec_from_file_location("wan_server", os.path.join(here, "wan_server.py"))
wan = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wan)
vs = wan.vs

import numpy as np
from PIL import Image

ok = lambda name: print(f"ok {name}", flush=True)
args = lambda: json.load(open(os.path.join(tmp, "args.json")))


def png_b64(size, color=(200, 30, 40)):
    b = io.BytesIO(); Image.new("RGB", size, color).save(b, format="PNG"); return base64.b64encode(b.getvalue()).decode()


server = wan.start(0)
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


g = lambda a, k: a[a.index(k) + 1]

# ── text to video, Lightning (the default), the label always on ──────────────────────────────────────────────────
s, j = call("GET", "/health")
assert s == 200 and j["data"][0]["id"] == "wan2.2-a14b", j
BASE = {"model": "video-wan", "prompt": "A woman walks along a glass wall at golden hour", "seconds": 2, "size": "832x480", "seed": 5}
s, j = call("POST", "/v1/videos/generations", BASE)
assert s == 202 and j["model"] == "wan2.2-a14b", (s, j)
done = wait(j["id"])
assert done["status"] == "succeeded", done
assert done["label_burned"] is True and done["fps"] == 16, done
assert done["stats"]["mode"] == "t2v" and done["stats"]["steps"] == 4 and done["stats"]["speed"] == "lightning", done
a = args()
assert g(a, "--model-dir") == os.environ["MUX_WAN_T2V"] and "--image" not in a, a
assert (g(a, "--width"), g(a, "--height"), g(a, "--num-frames"), g(a, "--steps"), g(a, "--seed")) == ("832", "480", "33", "4", "5"), a  # 32 → 4k+1
assert g(a, "--guide-scale") == "1,1" and g(a, "--trim-first-frames") == "1", a
light = os.path.join(tmp, "light", "Wan2.2-T2V-A14B-4steps-lora-rank64-Seko-V2.0")
assert a[a.index("--lora-high") + 1:a.index("--lora-high") + 3] == [os.path.join(light, "high_noise_model.safetensors"), "1"], a
assert a[a.index("--lora-low") + 1:a.index("--lora-low") + 3] == [os.path.join(light, "low_noise_model.safetensors"), "1"], a
s, data = call("GET", f"/v1/videos/{j['id']}/content")
p = os.path.join(tmp, "got.mp4"); open(p, "wb").write(data)
pr = json.loads(subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries", "stream=width,height,nb_read_frames:format_tags",
                                "-of", "json", p], capture_output=True, text=True).stdout)
st = pr["streams"][0]
assert (st["width"], st["height"], int(st["nb_read_frames"])) == (832, 480, 32), pr   # trimmed to seconds × 16
assert pr["format"]["tags"].get("comment") == "AI-generated", pr["format"]
px = subprocess.run(["ffmpeg", "-v", "error", "-i", p, "-vf", "select=eq(n\\,31)", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                    capture_output=True).stdout
last = np.frombuffer(px, np.uint8).reshape(480, 832, 3)
assert abs(int(last[5, 5, 2]) - 0x80) < 8 and np.abs(last[440:470, 740:810].astype(int) - [0x40, 0x60, 0x80]).max() > 40
ok("text to video: T2V weights, Lightning on both experts, no CFG, 4k+1 frames trimmed to seconds × 16, the AI label in every frame and the metadata")

# ── full schedule, image to video ────────────────────────────────────────────────────────────────────────────────
s, j = call("POST", "/v1/videos/generations", {**BASE, "speed": "full", "steps": 12, "negative_prompt": "blurry"})
assert wait(j["id"])["status"] == "succeeded"
a = args()
assert g(a, "--steps") == "12" and "--guide-scale" not in a and "--lora-high" not in a and g(a, "--negative-prompt") == "blurry", a
s, j = call("POST", "/v1/videos/generations", {**BASE, "size": "720x1280", "seconds": 1, "image_b64": png_b64((768, 1344))})
done = wait(j["id"])
assert done["status"] == "succeeded" and done["stats"]["mode"] == "i2v", done
a = args()
assert g(a, "--model-dir") == os.environ["MUX_WAN_I2V"] and g(a, "--image").endswith("first.png") and "--trim-first-frames" not in a, a
assert "Seko-V1" in g(a, "--lora-high") and (g(a, "--width"), g(a, "--height"), g(a, "--num-frames")) == ("720", "1280", "17"), a
ok("full schedule (CFG from the model's config, no Lightning); image to video on the I2V weights with I2V Lightning, portrait 720x1280")

# ── speed "distill": lightx2v's newer 4-step distill LoRAs (deploy/must-haves.sh), refused in words when absent ──────
dist = os.path.join(tmp, "distill")
wan.DISTILL = dist
s, j = call("POST", "/v1/videos/generations", {**BASE, "speed": "distill"})
done = wait(j["id"])
assert done["status"] == "failed" and "must-haves" in done["error"]["message"], done
os.makedirs(dist)
for pair in wan.DISTILL_FILES.values():
    for f in pair:
        open(os.path.join(dist, f), "wb").write(b"x")
s, j = call("POST", "/v1/videos/generations", {**BASE, "speed": "distill"})
done = wait(j["id"])
assert done["status"] == "succeeded" and done["stats"]["speed"] == "distill" and done["stats"]["steps"] == 4 and done["label_burned"], done
a = args()
assert g(a, "--lora-high").endswith("t2v_A14b_high_noise_lora_rank64_lightx2v_4step_1217.safetensors") and g(a, "--guide-scale") == "1,1", a
assert g(a, "--lora-low").endswith("t2v_A14b_low_noise_lora_rank64_lightx2v_4step_1217.safetensors") and "Seko" not in " ".join(a), a
s, j = call("POST", "/v1/videos/generations", {**BASE, "speed": "distill", "seconds": 1, "image_b64": png_b64((832, 480))})
assert wait(j["id"])["status"] == "succeeded"
a = args()
assert g(a, "--lora-high").endswith("i2v_A14b_high_noise_lora_rank64_lightx2v_4step_1022.safetensors"), a
ok("speed distill: the 1217 (T2V) and 1022 (I2V) pairs, 4 steps without CFG, the label on; refused in words when not on the disk")

# ── LoRAs from mux's library, per expert ─────────────────────────────────────────────────────────────────────────
lib = os.path.join(tmp, "loras", "wan22")
for n in ("wan-general-nsfw-high", "wan-general-nsfw-low", "style"):
    open(os.path.join(lib, f"{n}.safetensors"), "wb").write(b"x")
L = [{"id": "wan-general-nsfw-high", "scale": 0.9, "sha256": "ab" * 32, "path": os.path.join(lib, "wan-general-nsfw-high.safetensors"), "adult": True},
     {"id": "wan-general-nsfw-low", "scale": 0.9, "sha256": "cd" * 32, "path": os.path.join(lib, "wan-general-nsfw-low.safetensors"), "adult": True},
     {"id": "style", "scale": 0.5, "sha256": "ef" * 32, "path": os.path.join(lib, "style.safetensors")}]
s, j = call("POST", "/v1/videos/generations", {**BASE, "prompt": "Two adults kiss on a bed", "loras": L})
done = wait(j["id"])
assert done["status"] == "succeeded", done
assert [x["expert"] for x in done["loras_applied"]] == ["high", "low", "both"], done
a = args()
hi = [a[i + 1:i + 3] for i, x in enumerate(a) if x == "--lora-high"]
lo = [a[i + 1:i + 3] for i, x in enumerate(a) if x == "--lora-low"]
assert hi[1] == [L[0]["path"], "0.9"] and lo[1] == [L[1]["path"], "0.9"] and a[a.index("--lora") + 1:a.index("--lora") + 3] == [L[2]["path"], "0.5"], a
assert "Seko" in hi[0][0] and "Seko" in lo[0][0], a   # Lightning first
for bad in ([{"id": "x", "scale": 1, "path": "/etc/passwd"}], [{**L[2], "scale": 2.5}], [L[2]] * 7):
    s, j = call("POST", "/v1/videos/generations", {**BASE, "loras": bad})
    assert s == 400 and "loras" in j["error"]["message"], (bad, s, j)
ok("LoRAs: -high to the high-noise expert, -low to the low-noise one, others to both, after Lightning; library files only")

# ── the adult rules: fictional adults, consent for a first frame ────────────────────────────────────────────────
for prompt in ("A teen girl undresses", "a schoolgirl in a classroom", "she is asleep and he touches her", "non-consensual scene"):
    s, j = call("POST", "/v1/videos/generations", {**BASE, "prompt": prompt, "loras": L[:2]})
    assert s == 400 and "refused" in j["error"]["message"], (prompt, s, j)
s, j = call("POST", "/v1/videos/generations", {**BASE, "prompt": "A teen walks home", "loras": L[2:]})
assert s == 202, j   # no adult LoRA: no adult rule
s, j = call("POST", "/v1/videos/generations", {**BASE, "loras": L[:2], "image_b64": png_b64((832, 480))})
assert s == 400 and "first_frame_source" in j["error"]["message"], j
s, j = call("POST", "/v1/videos/generations", {**BASE, "loras": L[:2], "image_b64": png_b64((832, 480)), "first_frame_source": "generated"})
assert s == 202 and wait(j["id"])["status"] == "succeeded", j
ok("with an adult LoRA: words about minors or non-consent refused; a first frame needs first_frame_source")

# ── 400s ─────────────────────────────────────────────────────────────────────────────────────────────────────────
for change, word in [({"label": False}, "label"), ({"model": "video-hq"}, "model"), ({"seconds": 6}, "seconds"), ({"fps": 24}, "fps"),
                     ({"size": "1280x704"}, "size"), ({"prompt": " "}, "prompt"), ({"seed": -1}, "seed"), ({"speed": "turbo"}, "speed"),
                     ({"steps": 20}, "steps"), ({"speed": "full", "steps": 4}, "steps"), ({"control": {"type": "depth"}}, "control"),
                     ({"reference_images_b64": ["AA=="]}, "reference_images_b64"), ({"image_b64": "bm90IGFuIGltYWdl"}, "image_b64"),
                     ({"label": {"position": "middle"}}, "label.position")]:
    s, j = call("POST", "/v1/videos/generations", {**BASE, **change})
    assert s == 400 and word in j["error"]["message"], (change, s, j)
ok("400 names what is wrong; the label cannot be turned off")

# ── failures, guards, progress and cancel ────────────────────────────────────────────────────────────────────────
os.environ["FAKE_FAIL"] = "1"
s, j = call("POST", "/v1/videos/generations", BASE)
done = wait(j["id"])
assert done["status"] == "failed" and done["error"]["type"] == "out_of_memory" and not done["label_burned"], done
del os.environ["FAKE_FAIL"]
wan.MIN_FREE_GB_LORA, real_avail = 10**6, vs.available_gb
vs.available_gb = lambda: 20.0
s, j = call("POST", "/v1/videos/generations", BASE)
done = wait(j["id"])
assert done["status"] == "failed" and done["error"]["type"] == "out_of_memory" and "20 GB free" in done["error"]["message"], done
wan.MIN_FREE_GB_LORA, vs.available_gb = 0, real_avail
ok("a Metal out-of-memory is out_of_memory; too little memory is refused in words")

os.environ["FAKE_SLEEP"] = "0.4"
s, j = call("POST", "/v1/videos/generations", {**BASE, "speed": "full", "steps": 20})
t = time.time()
while call("GET", f"/v1/videos/{j['id']}")[1]["progress"] < 0.1:
    assert time.time() - t < 20
    time.sleep(0.05)
mid = call("GET", f"/v1/videos/{j['id']}")[1]
assert mid["status"] == "running" and 0.05 < mid["progress"] < 0.95, mid
s, c = call("POST", f"/v1/videos/{j['id']}/cancel")
assert wait(j["id"])["status"] == "cancelled"
time.sleep(0.5)
assert not subprocess.run(["pgrep", "-f", fake], capture_output=True).stdout.strip(), "the child is still running"
del os.environ["FAKE_SLEEP"]
ok("progress follows the denoising bar; a cancel kills mlx-video at once")

assert wan.frames_for(32) == 33 and wan.frames_for(81) == 81 and wan.frames_for(80) == 81 and wan.frames_for(1) == 1
assert wan.expert_of("x-high") == "high" and wan.expert_of("x-low") == "low" and wan.expert_of("x") == "both" and wan.expert_of("x-high", "both") == "both"
ok("frames_for: 4k+1; expert_of")
print("all wan_server tests passed")
