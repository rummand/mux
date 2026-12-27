"""h3_base_server.py (routes video-h3-base and video-h3-v3, mere.run) without weights or mere.run: a stand-in mere.run
that parses the same command line, writes `--progress-json` lines and an mp4 with sound. Run once per configuration
(the launchd agents' environments from deploy/video-h3-base.sh and deploy/video-h3-v3.sh), each in its own process.

Run: ~/.mux/singularity-venv/bin/python server/video/test_h3_base_server.py  (any Python with numpy and Pillow, and ffmpeg)
What it cannot prove: mere.run itself and the real models' pictures. That is the deploy scripts' smoke and test clips.
"""
import base64, http.client, importlib.util, io, json, os, subprocess, sys, tempfile, threading, time

here = os.path.dirname(os.path.abspath(__file__))
CONFIGS = {
    "base": {"MUX_SINGULARITY_MODEL": "minimax-h3-base-ref2va", "MUX_SINGULARITY_ROUTE": "video-h3-base",
             "MUX_SINGULARITY_WHAT": "H3 Base", "MUX_SINGULARITY_DEPLOY": "deploy/video-h3-base.sh"},
    "v3": {"MUX_SINGULARITY_MODEL": "minimax-h3-singularity-v3", "MUX_SINGULARITY_ROUTE": "video-h3-v3",
           "MUX_SINGULARITY_WHAT": "Singularity V3", "MUX_SINGULARITY_DEPLOY": "deploy/video-h3-v3.sh"},
    # what deploy/video-h3-tiny.sh puts in its launchd agent
    "tiny": {"MUX_SINGULARITY_MODEL": "minimax-h3-tiny-17b-fewstep", "MUX_SINGULARITY_ROUTE": "video-h3-tiny",
             "MUX_SINGULARITY_WHAT": "H3-Tiny", "MUX_SINGULARITY_DEPLOY": "deploy/video-h3-tiny.sh",
             "MUX_SINGULARITY_SIZES": "1344x768,768x1344,864x480,480x864,512x320,320x512,256x160,160x256",
             "MUX_SINGULARITY_DEFAULT_SIZE": "864x480", "MUX_H3_ACCELERATION": "quality",
             "MUX_H3_ACCELERATIONS": "quality", "MUX_H3_POINTS": "7"},
}
which = os.environ.get("MUX_TEST_H3_CONFIG")
if which is None:   # run each configuration in a process of its own (the module reads its environment once)
    for name in CONFIGS:
        r = subprocess.run([sys.executable, __file__], env={**os.environ, "MUX_TEST_H3_CONFIG": name})
        if r.returncode:
            sys.exit(r.returncode)
    print("all ok (base, v3 and tiny)")
    sys.exit(0)
cfg = CONFIGS[which]

tmp = tempfile.mkdtemp(prefix=f"mux-h3-{which}-test-")
os.environ["MUX_VIDEO_GPU_LOCK"] = os.path.join(tmp, "video-gpu.lock")
model_dir = os.path.join(tmp, "model")
os.makedirs(model_dir)
for f in ("config.json", "transformer.safetensors", "text_encoder.safetensors", "video_vae.safetensors"):
    open(os.path.join(model_dir, f), "w").write("{}")
fake = os.path.join(tmp, "mere.run")
with open(fake, "w") as f:
    f.write(f"""#!{sys.executable}
import json, os, subprocess, sys, time
a = sys.argv[1:]
open(os.path.join({tmp!r}, "argv.json"), "w").write(json.dumps({{"argv": a, "models": os.environ.get("MERERUN_MODELS_DIR")}}))
assert a[:2] == ["video", "generate"], a
opt = lambda k: a[a.index(k) + 1]
if os.environ.get("FAKE_FAIL"):
    print("Error: [metal::malloc] Unable to allocate 40 GB", file=sys.stderr); sys.exit(1)
for stage, total in (("loadingModel", 0), ("encodingText", 1), ("denoising", 4), ("decoding", 1)):
    for i in range(total + 1):
        time.sleep(float(os.environ.get("FAKE_SLEEP", "0")))
        print(json.dumps({{"event": "progress", "stage": stage, "step": i, "total_steps": total}}), file=sys.stderr, flush=True)
print("a line that is not JSON", file=sys.stderr, flush=True)
subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=0x406080:s={{opt('--width')}}x{{opt('--height')}}:r=24",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=32000", "-frames:v", opt("--num-frames"), "-shortest",
                "-pix_fmt", "yuv420p", "-c:a", "aac", opt("--output")], check=True)
print(opt("--output"))
""")
os.chmod(fake, 0o755)
os.environ.update({**cfg, "MUX_SINGULARITY_DIR": model_dir, "MUX_MERE_RUN": fake, "MUX_MERE_MODELS": os.path.join(tmp, "store"),
                   "MUX_SINGULARITY_MIN_FREE_GB": "0", "MUX_SINGULARITY_MAX_SWAP_GB": "0", "MUX_SINGULARITY_WAIT_MEM_S": "0"})

spec = importlib.util.spec_from_file_location("h3_base_server", os.path.join(here, "h3_base_server.py"))
hb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hb)
from PIL import Image

ok = lambda name: print(f"ok [{which}] {name}", flush=True)


def png_b64(size, color=(200, 30, 40)):
    b = io.BytesIO(); Image.new("RGB", size, color).save(b, format="PNG"); return base64.b64encode(b.getvalue()).decode()


server = hb.start(0)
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
        d = call("GET", f"/v1/videos/{jid}")[1]
        if d["status"] in ("succeeded", "failed", "cancelled"):
            return d
        time.sleep(0.05)
    raise AssertionError(d)


route, model = cfg["MUX_SINGULARITY_ROUTE"], cfg["MUX_SINGULARITY_MODEL"]
ACC = cfg.get("MUX_H3_ACCELERATION", "maximum")
s, j = call("GET", "/health")
assert s == 200 and j["data"][0]["id"] == model, j
PROMPT = "subject_definitions:\n<Subject 1> is the woman in <Picture 1>.\n\nsummary:\n[reference generation] She does a goblet squat."
BASE = {"model": route, "prompt": PROMPT, "seconds": 4, "size": "512x320", "seed": 9,
        "reference_images_b64": [png_b64((512, 768)), png_b64((640, 480), (20, 200, 40))]}

s, j = call("POST", "/v1/videos/generations", BASE)
assert s == 202 and j["model"] == model, (s, j)
d = wait(j["id"])
assert d["status"] == "succeeded" and not d.get("label_burned"), d
assert d["stats"]["acceleration"] == ACC and d["stats"]["seconds"] >= 0, d
got = json.load(open(os.path.join(tmp, "argv.json")))
a = got["argv"]
assert a[:4] == ["video", "generate", "--model-root", model_dir], a
assert [a[i + 1] for i, x in enumerate(a) if x == "--reference"] == [f"image:{os.path.join(os.path.dirname(a[a.index('--output') + 1]), n)}" for n in ("ref1.png", "ref2.png")], a
pairs = {a[i]: a[i + 1] for i in range(len(a) - 1) if a[i].startswith("--") and a[i] not in ("--progress-json", "--")}
assert (pairs["--num-frames"], pairs["--width"], pairs["--height"], pairs["--seed"], pairs["--h3-acceleration"]) == ("107", "512", "320", "9", ACC), pairs
assert pairs.get("--steps") == cfg.get("MUX_H3_POINTS"), pairs   # H3-Tiny: the 7-point schedule its AdaLN table holds
assert "--progress-json" in a and a[-2:] == ["--", PROMPT], a
assert got["models"] == os.path.join(tmp, "store"), got
s, data = call("GET", f"/v1/videos/{j['id']}/content")
p = os.path.join(tmp, "got.mp4"); open(p, "wb").write(data)
st = json.loads(subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries", "stream=codec_type,width,height,nb_read_frames",
                                "-of", "json", p], capture_output=True, text=True).stdout)["streams"]
v = [x for x in st if x["codec_type"] == "video"][0]
assert (v["width"], v["height"], int(v["nb_read_frames"])) == (512, 320, 107) and any(x["codec_type"] == "audio" for x in st), st
ok("mere.run's command line (model root, ordered image references, 17n+5 frames, seed, acceleration, the prompt after --), the clip with sound, no mark")

s, j = call("POST", "/v1/videos/generations", {**BASE, "size": "256x160", "seconds": 1, "acceleration": "quality", "label": True})
d = wait(j["id"])
assert d["status"] == "succeeded" and d["label_burned"] is True and d["stats"]["acceleration"] == "quality", d
ok("the 256x160 smoke size, acceleration asked for, a label when asked")

bad = [({"model": "video-singularity"}, route), ({"size": "640x352"}, "size"), ({"acceleration": "fast"}, "acceleration"),
       ({"x2": True}, "x2"), ({"steps": 8}, "steps"), ({"reference_images_b64": []}, "reference_images_b64")]
if which == "tiny":
    bad += [({"acceleration": "maximum"}, "acceleration")]   # block reuse would skip some of its 6 steps
for change, word in bad:
    s, j = call("POST", "/v1/videos/generations", {**BASE, **change})
    assert s == 400 and word in j["error"]["message"], (change, s, j)
ok("400s: other routes' names and sizes, unknown acceleration, Shuttrr's x2/steps")

os.environ["FAKE_FAIL"] = "1"
s, j = call("POST", "/v1/videos/generations", BASE)
d = wait(j["id"])
del os.environ["FAKE_FAIL"]
assert d["status"] == "failed" and d["error"]["type"] == "out_of_memory" and "malloc" in d["error"]["message"], d
ok("mere.run's Metal allocation failure is out_of_memory, in its words")

os.environ["FAKE_SLEEP"] = "0.3"
s, j = call("POST", "/v1/videos/generations", BASE)
t = time.time()
while call("GET", f"/v1/videos/{j['id']}")[1]["progress"] < 0.15:
    assert time.time() - t < 20
    time.sleep(0.05)
call("POST", f"/v1/videos/{j['id']}/cancel")
d = wait(j["id"])
del os.environ["FAKE_SLEEP"]
assert d["status"] == "cancelled", d
ok("progress follows mere.run's denoise steps; cancel kills it")

os.remove(os.path.join(model_dir, "transformer.safetensors"))
s, j = call("POST", "/v1/videos/generations", BASE)
d = wait(j["id"])
assert d["status"] == "failed" and cfg["MUX_SINGULARITY_WHAT"] in d["error"]["message"] and cfg["MUX_SINGULARITY_DEPLOY"] in d["error"]["message"], d
ok("missing weights name this model and its deploy script")
print("all ok")
