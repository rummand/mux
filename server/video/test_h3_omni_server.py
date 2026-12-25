"""singularity_server.py set up as route video-h3 (FastH3 Omni 8-Step V1, deploy/video-h3.sh) without its weights: the
same stand-in Shuttrr worker as test_singularity_server.py, with the environment the launchd agent gets. Checks what is
different from Singularity: the model and route names, 8 steps, the sizes, the 2x detail decoder (on, off, auto by free
memory, and asked by its output size), the label at the doubled size, and that Singularity's names are refused.

Run: ~/.mux/singularity-venv/bin/python server/video/test_h3_omni_server.py  (any Python with numpy and Pillow, and ffmpeg)
What it cannot prove: the real model's pictures. That is deploy/video-h3.sh's test clips, on the Mac.
"""
import base64, http.client, importlib.util, io, json, os, subprocess, sys, tempfile, threading, time

here = os.path.dirname(os.path.abspath(__file__))
tmp = tempfile.mkdtemp(prefix="mux-h3-omni-test-")
os.environ["MUX_VIDEO_GPU_LOCK"] = os.path.join(tmp, "video-gpu.lock")
model_dir, home = os.path.join(tmp, "model"), os.path.join(tmp, "home")
for d in (model_dir, home):
    os.makedirs(d)
open(os.path.join(model_dir, "fasth3.json"), "w").write('{"variant": "fasth3-omni-8-step-v1"}')
open(os.path.join(home, "config.json"), "w").write("{}")
# what deploy/video-h3.sh puts in the launchd agent
os.environ.update({
    "MUX_SINGULARITY_DIR": model_dir, "MUX_SINGULARITY_HOME": home, "MUX_SINGULARITY_MODEL": "fasth3-omni-8step",
    "MUX_SINGULARITY_ROUTE": "video-h3", "MUX_SINGULARITY_SHUTTER_MODEL": "fasth3-omni-8step-4bit",
    "MUX_SINGULARITY_STEPS": "8", "MUX_SINGULARITY_X2": "auto", "MUX_SINGULARITY_X2_FREE_GB": "8",
    "MUX_SINGULARITY_SIZES": "640x352,352x640", "MUX_SINGULARITY_DEFAULT_SIZE": "640x352",
    "MUX_SINGULARITY_WHAT": "FastH3 Omni", "MUX_SINGULARITY_DEPLOY": "deploy/video-h3.sh",
    "MUX_SINGULARITY_LABEL": "com.mux.video-h3",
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
        k = 2 if r["params"].get("x2") else 1
        out({{"ev": "progress", "id": m["id"], "progress": 0.5, "stage": "denoise 4/8"}})
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=0x406080:s={{r['width'] * k}}x{{r['height'] * k}}:r=24",
                        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=32000", "-frames:v", str(r["frames"]), "-shortest",
                        "-pix_fmt", "yuv420p", "-c:a", "aac", r["output"]], check=True)
        out({{"ev": "done", "id": m["id"], "result": {{"output": r["output"], "seconds": 1.0, "peak_bytes": 17 * 1024**3}}}})
""")

spec = importlib.util.spec_from_file_location("singularity_server", os.path.join(here, "singularity_server.py"))
sg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sg)
sg.WORKER = [sys.executable, fake]
vs = sg.vs
free = {"gb": 64.0}
vs.available_gb = lambda: free["gb"]

from PIL import Image

ok = lambda name: print(f"ok {name}", flush=True)
run_req = lambda: json.load(open(os.path.join(tmp, "run.json")))["job"]["request"]


def png_b64(size, color=(200, 30, 40)):
    b = io.BytesIO(); Image.new("RGB", size, color).save(b, format="PNG"); return base64.b64encode(b.getvalue()).decode()


server = sg.start(0)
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
    st = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height", "-of", "json", p],
                                   capture_output=True, text=True).stdout)["streams"]
    v = [x for x in st if x["codec_type"] == "video"][0]
    return d, run_req(), (v["width"], v["height"]), sorted(x["codec_type"] for x in st)


s, j = call("GET", "/health")
assert s == 200 and j["data"][0]["id"] == "fasth3-omni-8step", j
BASE = {"model": "video-h3", "prompt": "She does a goblet squat and stands up", "seconds": 4, "size": "352x640", "seed": 3,
        "reference_images_b64": [png_b64((512, 768))]}

d, r, wh, kinds = clip(BASE)
assert (r["model"], r["width"], r["height"], r["frames"], r["steps"], r["seed"]) == ("fasth3-omni-8step-4bit", 352, 640, 107, 8, 3), r
assert r["params"] == {"mode": "fast", "x2": True, "face_fix": "off"}, r
assert wh == (704, 1280) and kinds == ["audio", "video"], (wh, kinds)
assert d["size"] == "352x640" and d["stats"]["x2"] is True and d["stats"]["output_size"] == "704x1280", d
assert not d.get("label_burned"), d
ok("video-h3: 8 steps to Shuttrr's fasth3-omni-8step-4bit, 352x640 drawn 2x to 704x1280 when the Mac has room, sound kept, no mark")

free["gb"] = 25.0   # over MIN_FREE_GB (20) but not 8 GB more: auto leaves the decoder out
d, r, wh, _ = clip({**BASE, "size": "640x352"})
assert r["params"]["x2"] is False and wh == (640, 352) and d["stats"]["x2"] is False, (r, wh, d)
free["gb"] = 64.0
ok("x2 auto: without room for the decoder the clip comes out at the generation size")

d, r, wh, _ = clip({**BASE, "x2": False})
assert r["params"]["x2"] is False and wh == (352, 640), (r, wh)
d, r, wh, _ = clip({**BASE, "size": "1280x704"})
assert (r["width"], r["height"], r["params"]["x2"]) == (640, 352, True) and wh == (1280, 704) and d["size"] == "640x352", (r, wh, d)
ok("x2: false asks for the generation size; the output size 1280x704 asks for 640x352 drawn 2x")

d, r, wh, _ = clip({**BASE, "label": True})
assert d["label_burned"] is True and wh == (704, 1280), d
ok("a label asked for is burned at the doubled size")

for change, word in [({"model": "video-singularity"}, "video-h3"), ({"size": "864x480"}, "size"), ({"size": "480x864"}, "size"),
                     ({"x2": "yes"}, "x2"), ({"size": "1280x704", "x2": False}, "x2"), ({"image_b64": png_b64((8, 8))}, "video-h3")]:
    s, j = call("POST", "/v1/videos/generations", {**BASE, **change})
    assert s == 400 and word in j["error"]["message"], (change, s, j)
ok("400s: Singularity's name and sizes are not this route's")

os.remove(os.path.join(model_dir, "fasth3.json"))
s, j = call("POST", "/v1/videos/generations", BASE)
t = time.time()
while call("GET", f"/v1/videos/{j['id']}")[1]["status"] not in ("failed", "succeeded") and time.time() - t < 30:
    time.sleep(0.05)
d = call("GET", f"/v1/videos/{j['id']}")[1]
assert d["status"] == "failed" and "FastH3 Omni weights are missing" in d["error"]["message"] and "deploy/video-h3.sh" in d["error"]["message"], d
ok("missing weights name this model and its deploy script")
print("all ok")
