"""The video-singularity server (MiniMax H3 Singularity V2 through Shuttrr's worker) without its weights: the job API,
validation, no AI label unless asked (then in every frame), the run request it sends the worker, progress, stats, the soundtrack kept
(or dropped on request), failures and cancel — with a stand-in worker that speaks Shuttrr's JSON-lines protocol and
writes a clip with sound with ffmpeg.

Run: ~/.mux/singularity-venv/bin/python server/video/test_singularity_server.py  (any Python with numpy and Pillow, and ffmpeg)
What it cannot prove: the pictures of the real model. That is deploy/video-singularity.sh's test clip, on the Mac.
"""
import base64, http.client, importlib.util, io, json, os, subprocess, sys, tempfile, threading, time

here = os.path.dirname(os.path.abspath(__file__))
tmp = tempfile.mkdtemp(prefix="mux-singularity-test-")
os.environ["MUX_VIDEO_GPU_LOCK"] = os.path.join(tmp, "video-gpu.lock")
model_dir, home = os.path.join(tmp, "model"), os.path.join(tmp, "home")
for d in (model_dir, home):
    os.makedirs(d)
open(os.path.join(model_dir, "fasth3.json"), "w").write('{"variant": "singularity-v2-ref2va"}')
open(os.path.join(home, "config.json"), "w").write("{}")
os.environ["MUX_SINGULARITY_DIR"] = model_dir
os.environ["MUX_SINGULARITY_HOME"] = home
os.environ["MUX_SINGULARITY_MIN_FREE_GB"] = "0"
os.environ["MUX_SINGULARITY_MAX_SWAP_GB"] = "0"
os.environ["MUX_SINGULARITY_WAIT_MEM_S"] = "0"
# The stand-in worker: answers hello with ready, records the run message, sends progress, writes an mp4 (with a tone) of
# the asked size and frame count, says done. FAKE_SLEEP makes it slow (for cancel); FAKE_FAIL makes it fail like a
# refused model load.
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
        print("loading the transformer", file=sys.stderr, flush=True)
        if os.environ.get("FAKE_FAIL"):
            out({{"ev": "failed", "id": m["id"], "error": "not enough memory for the transformer", "cancelled": False, "memory_refused": True}})
            continue
        for i in range(1, 5):
            time.sleep(float(os.environ.get("FAKE_SLEEP", "0")))
            out({{"ev": "progress", "id": m["id"], "progress": i / 5, "stage": f"denoise {{i}}/4"}})
        k = 2 if r["params"].get("x2") else 1   # the 2x detail decoder doubles the clip
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=0x406080:s={{r['width'] * k}}x{{r['height'] * k}}:r=24",
                        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=32000", "-frames:v", str(r["frames"]), "-shortest",
                        "-pix_fmt", "yuv420p", "-c:a", "aac", r["output"]], check=True)
        out({{"ev": "done", "id": m["id"], "result": {{"output": r["output"], "seconds": 1.0, "peak_bytes": 3 * 1024**3}}}})
""")
os.environ["MUX_SINGULARITY_PYTHON"] = sys.executable

spec = importlib.util.spec_from_file_location("singularity_server", os.path.join(here, "singularity_server.py"))
sg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sg)
sg.WORKER = [sys.executable, fake]
vs = sg.vs

import numpy as np
from PIL import Image

ok = lambda name: print(f"ok {name}", flush=True)
run_msg = lambda: json.load(open(os.path.join(tmp, "run.json")))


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


def wait(jid, limit=60):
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


# ── the job API: references to video with sound, no mark unless asked ─────────────────────────────────────────────
assert [sg.frames_for(s) for s in (1, 2, 5, 10)] == [39, 56, 124, 243], [sg.frames_for(s) for s in (1, 2, 5, 10)]
s, j = call("GET", "/health")
assert s == 200 and j["data"][0]["id"] == "minimax-h3-singularity-v2", j
BASE = {"model": "video-singularity", "prompt": "She turns to the camera and laughs", "seconds": 2, "size": "640x352", "seed": 5,
        "reference_images_b64": [png_b64((512, 768)), png_b64((768, 512), (20, 200, 40))]}
s, j = call("POST", "/v1/videos/generations", BASE)
assert s == 202 and j["model"] == "minimax-h3-singularity-v2", (s, j)
done = wait(j["id"])
assert done["status"] == "succeeded", done
assert not done.get("label_burned"), done
assert done["stats"]["seconds"] >= 0 and done["stats"]["peak_gb"] >= 3.0, done
r = run_msg()["job"]["request"]
assert (r["model"], r["width"], r["height"], r["frames"], r["fps"], r["steps"], r["seed"]) == ("singularity-v2-ref2va", 640, 352, 56, 24, 4, 5), r
assert list(r["inputs"]) == ["ref_image_1", "ref_image_2"] and all(os.path.basename(p).startswith("ref") for p in r["inputs"].values()), r
assert r["params"] == {"mode": "fast", "x2": False, "face_fix": "off"}, r
s, data = call("GET", f"/v1/videos/{j['id']}/content")
p = probe(data)
kinds = {st["codec_type"]: st for st in p["streams"]}
assert set(kinds) == {"video", "audio"}, p
assert (kinds["video"]["width"], kinds["video"]["height"], int(kinds["video"]["nb_read_frames"])) == (640, 352, 56), p
tags = p["format"]["tags"]
assert "comment" not in tags and "description" not in tags, tags


def corner(jid):
    s, data = call("GET", f"/v1/videos/{jid}/content")
    probe(data)
    px = subprocess.run(["ffmpeg", "-v", "error", "-i", os.path.join(tmp, "got.mp4"), "-vf", "select=eq(n\\,55)", "-frames:v", "1", "-f", "rawvideo",
                         "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
    return np.frombuffer(px, np.uint8).reshape(352, 640, 3)[320:340, 580:620].astype(int)


assert np.abs(corner(j["id"]) - [0x40, 0x60, 0x80]).max() < 8   # the corner is the stand-in's flat colour: no mark
ok("references to video: the worker's run request (17n+5 frames, 4 steps, references in order), the soundtrack kept, no mark in the pixels or the metadata, stats")

s, j = call("POST", "/v1/videos/generations", {**BASE, "label": True})
done = wait(j["id"])
assert done["label_burned"] is True, done
assert np.abs(corner(j["id"]) - [0x40, 0x60, 0x80]).max() > 40
assert probe(call("GET", f"/v1/videos/{j['id']}/content")[1])["format"]["tags"].get("comment") == "AI-generated"
ok("a label asked for goes into every frame and the metadata")

s, j = call("POST", "/v1/videos/generations", {**BASE, "audio": False})
done = wait(j["id"])
s, data = call("GET", f"/v1/videos/{j['id']}/content")
assert [st["codec_type"] for st in probe(data)["streams"]] == ["video"]
ok("audio: false gives a silent clip")

# ── 400s ─────────────────────────────────────────────────────────────────────────────────────────────────────────
for change, word in [({"model": "video"}, "model"), ({"seconds": 11}, "seconds"),
                     ({"size": "1280x720"}, "size"), ({"prompt": " "}, "prompt"), ({"seed": -1}, "seed"),
                     ({"reference_images_b64": []}, "reference_images_b64"), ({"reference_images_b64": ["bm90IGFuIGltYWdl"]}, "reference_images_b64[0]"),
                     ({"reference_images_b64": [png_b64((8, 8))] * 10}, "reference_images_b64"), ({"image_b64": png_b64((8, 8))}, "image_b64"),
                     ({"audio": "yes"}, "audio"), ({"label": {"position": "middle"}}, "label.position")]:
    s, j = call("POST", "/v1/videos/generations", {**BASE, **change})
    assert s == 400 and word in j["error"]["message"], (change, s, j)
ok("400 names what is wrong; references are required")

# ── failures, guards and cancel ──────────────────────────────────────────────────────────────────────────────────
os.environ["FAKE_FAIL"] = "1"
s, j = call("POST", "/v1/videos/generations", BASE)
done = wait(j["id"])
assert done["status"] == "failed" and done["error"]["type"] == "out_of_memory" and not done.get("label_burned"), done
del os.environ["FAKE_FAIL"]
ok("a model load the worker refuses for memory is out_of_memory, and no label is claimed")

sg.MIN_FREE_GB, real_avail = 10**6, vs.available_gb
vs.available_gb = lambda: 12.0
s, j = call("POST", "/v1/videos/generations", BASE)
done = wait(j["id"])
assert done["status"] == "failed" and done["error"]["type"] == "out_of_memory" and "12 GB free" in done["error"]["message"], done
sg.MIN_FREE_GB, vs.available_gb = 0, real_avail
ok("too little memory is refused in words")

os.environ["FAKE_SLEEP"] = "0.5"
s, j = call("POST", "/v1/videos/generations", BASE)
t = time.time()
while call("GET", f"/v1/videos/{j['id']}")[1]["progress"] < 0.1:
    assert time.time() - t < 20
    time.sleep(0.05)
call("POST", f"/v1/videos/{j['id']}/cancel")
done = wait(j["id"])
del os.environ["FAKE_SLEEP"]
assert done["status"] == "cancelled", done
ok("cancel kills the worker")
print("all ok")
