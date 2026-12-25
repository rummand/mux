"""The third image model (Qwen-Image-2.1: image-qwen, image-edit-qwen) without weights: mflux is replaced by stand-ins.
Run: python3 server/images/test_image_qwen.py (any Python 3.11+ with Pillow; mflux and MLX are not needed)."""
import importlib.util, io, json, os, sys, threading, time, types, urllib.request
from http.server import ThreadingHTTPServer

here = os.path.dirname(os.path.abspath(__file__))
os.environ.update({
    "MUX_IMAGE_MODEL": "flux2-klein-4b-q4", "MUX_IMAGE_BASE_MODEL": "flux2-klein-4b", "MUX_IMAGE_MODEL_PATH": "/weights/klein",
    "MUX_IMAGE_HQ_MODEL": "flux3-image-klein-q8", "MUX_IMAGE_HQ_BASE_MODEL": "flux3-image-klein",
    "MUX_IMAGE_HQ_MODEL_PATH": "/weights/flux3", "MUX_IMAGE_HQ_MIN_FREE_GB": "18",
    "MUX_IMAGE_QWEN_MODEL": "qwen-image-2.1-q8", "MUX_IMAGE_QWEN_MODEL_PATH": "/weights/qwen",
    "MUX_IMAGE_QWEN_MIN_FREE_GB": "30", "MUX_IMAGES_MIN_FREE_GB": "6",
})

made, asked = [], []
hold = threading.Event()  # cleared: a stand-in generation waits before each step (a job held mid-run)
hold.set()


def pipeline(cls_name):
    class Pipe:
        def __init__(self, quantize=None, model_path=None, model_config=None, lora_paths=None, lora_scales=None):
            self.lora_paths, self.lora_scales = lora_paths, lora_scales
            self.callbacks = types.SimpleNamespace(in_loop=[])
            self.callbacks.register = lambda cb: self.callbacks.in_loop.append(cb)
            self.prompt_cache = {}
            self._vision_cache = {}
            self.transformer = types.SimpleNamespace(_text_caches={})
            made.append((cls_name, quantize, model_path, model_config))

        def generate_image(self, **kw):
            self.prompt_cache[kw["prompt"]] = "embeddings"
            self._vision_cache["ref"] = "features"
            self.transformer._text_caches[1] = "prefix"
            asked.append((cls_name, kw))
            for t in range(kw["num_inference_steps"]):
                hold.wait(5)
                for cb in self.callbacks.in_loop:
                    cb.call_in_loop(t=t, seed=kw["seed"], prompt=kw["prompt"], latents=None, config=None, time_steps=None)
            from PIL import Image
            return types.SimpleNamespace(image=Image.new("RGB", (kw["width"], kw["height"]), (200, 10, 10)))
    Pipe.__name__ = cls_name
    return Pipe


def module(name, **attrs):
    m = types.ModuleType(name)
    m.__dict__.update(attrs)
    sys.modules[name] = m


for n in ("mflux", "mflux.models", "mflux.models.common", "mflux.models.flux2", "mflux.models.flux3", "mflux.models.qwen21",
          "mflux.models.qwen21.variants", "mflux.models.qwen21.variants.edit"):
    module(n)
module("mflux.models.common.config", ModelConfig=types.SimpleNamespace(from_name=lambda n: f"config:{n}"))
module("mflux.models.flux2.variants", Flux2Klein=pipeline("Flux2Klein"), Flux2KleinEdit=pipeline("Flux2KleinEdit"))
module("mflux.models.flux3.variants", Flux3Klein=pipeline("Flux3Klein"), Flux3KleinEdit=pipeline("Flux3KleinEdit"))
module("mflux.models.qwen21.variants.edit.qwen_image_21_edit", QwenImage21Edit=pipeline("QwenImage21Edit"))

spec = importlib.util.spec_from_file_location("image_server", os.path.join(here, "image_server.py"))
im = importlib.util.module_from_spec(spec)
spec.loader.exec_module(im)
im._mx = lambda: None
free = {"gb": 64.0}
im.available_gb = lambda: free["gb"]

# ── which model a request gets ────────────────────────────────────────────────────────────────────────────────────────
for name in ("image-qwen", "image-edit-qwen", "qwen-image-2.1", "qwen-image-2.1-q8"):
    assert im.pick(name) == "qwen-image-2.1-q8", name
assert im.pick("image-edit-hq") == "flux3-image-klein-q8"
for other in ("image", "image-edit", "", None, "flux2-klein-4b-q4"):
    assert im.pick(other) == "flux2-klein-4b-q4", other
assert im.family("qwen-image-2.1") == "qwen21" and im.mult("qwen-image-2.1-q8") == 32 and im.mult("flux2-klein-4b-q4") == 16
assert im.SPECS["qwen-image-2.1-q8"] == {"base": "qwen-image-2.1", "path": "/weights/qwen", "quantize": None, "steps": 40}
print("ok pick: image-qwen, image-edit-qwen, qwen-image-2.1 and the model's own name get Qwen-Image-2.1; others unchanged")

srv = ThreadingHTTPServer(("127.0.0.1", 0), im.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_address[1]}"


def call(req):
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def gen(model, extra=None):
    body = json.dumps({"model": model, "prompt": "A studio portrait of a woman in a linen shirt", "seed": 3, **(extra or {})}).encode()
    return call(urllib.request.Request(f"{base}/v1/images/generations", data=body, method="POST", headers={"content-type": "application/json"}))


def png(w, h):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (1, 2, 3)).save(buf, format="PNG")
    return buf.getvalue()


def edit(model, n_images, extra=None):
    b = "qwen-boundary"
    parts = [("prompt", "The person from image 1 wears the jacket from image 2"), ("model", model), ("seed", "7")] + list((extra or {}).items())
    body = b"".join(f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode() for k, v in parts)
    for i in range(n_images):
        body += f"--{b}\r\nContent-Disposition: form-data; name=\"image[]\"; filename=\"{i}.png\"\r\nContent-Type: image/png\r\n\r\n".encode()
        body += (png(768, 1152) if i == 0 else png(1024, 1024)) + b"\r\n"
    body += f"--{b}--\r\n".encode()
    return call(urllib.request.Request(f"{base}/v1/images/edits?model={model}", data=body, method="POST", headers={"content-type": f"multipart/form-data; boundary={b}"}))


def models():
    with urllib.request.urlopen(f"{base}/v1/models") as r:
        return {d["id"]: d for d in json.loads(r.read())["data"]}


ms = models()
assert set(ms) == {"flux2-klein-4b-q4", "flux3-image-klein-q8", "qwen-image-2.1-q8"}, ms
assert ms["qwen-image-2.1-q8"]["need_gb"] == 30 and ms["qwen-image-2.1-q8"]["steps"] == 40 and ms["flux3-image-klein-q8"]["need_gb"] == 18, ms

# text to image: the edit pipeline with no images, 40 steps, sides multiples of 32
status, out = gen("image-qwen", {"size": "1000x1500"})
assert status == 200 and out["model"] == "qwen-image-2.1-q8", (status, out)
cls, kw = asked[-1]
assert cls == "QwenImage21Edit" and made[-1] == ("QwenImage21Edit", None, "/weights/qwen", "config:qwen-image-2.1"), made
assert kw["num_inference_steps"] == 40 and (kw["width"], kw["height"]) == (992, 1472) and "image_paths" not in kw, kw
assert im._model.prompt_cache == {} and im._model._vision_cache == {} and im._model.transformer._text_caches == {}, "caches dropped"
print("ok image-qwen: QwenImage21Edit with no images, 40 steps, sides multiples of 32; prompts and features dropped")

# an edit on the same pipeline: nothing reloads; up to 10 references, the reference budget passed, 1536x2048 as asked
n_made = len(made)
status, out = edit("image-edit-qwen", 12, {"size": "1536x2048", "steps": "30"})
assert status == 200 and out["model"] == "qwen-image-2.1-q8", out
cls, kw = asked[-1]
assert len(made) == n_made, "text to image and edit share one pipeline"
assert cls == "QwenImage21Edit" and len(kw["image_paths"]) == 10 and kw["output_resolution"] == 1024, kw
assert (kw["width"], kw["height"], kw["num_inference_steps"]) == (1536, 2048, 30), kw
assert im._model._vision_cache == {}, "reference features dropped"
from PIL import Image
for _ in range(50):
    if not any(os.path.exists(p) for p in kw["image_paths"]):
        break
    time.sleep(0.02)
assert not any(os.path.exists(p) for p in kw["image_paths"]), "the input images are deleted"
# no size: the first image's shape at about a megapixel, multiples of 32
status, out = edit("image-edit-qwen", 2)
assert (asked[-1][1]["width"], asked[-1][1]["height"]) == (832, 1248), asked[-1][1]
print("ok image-edit-qwen: the same pipeline, the first 10 images, size and steps as asked, auto size in multiples of 32")

# one model in memory: FLUX 3 after Qwen lets Qwen go, and back
status, out = edit("image-edit-hq", 2)
assert status == 200 and out["model"] == "flux3-image-klein-q8" and made[-1][0] == "Flux3KleinEdit" and im._model_name == "flux3-image-klein-q8"
ms = models()
assert not ms["qwen-image-2.1-q8"]["loaded"] and ms["qwen-image-2.1-q8"]["need_gb"] == 30, ms
print("ok one model in memory: asking for FLUX 3 lets Qwen go")

# memory: Qwen needs 30 GB free to load, a 503 in words below that
free["gb"] = 20.0
status, out = gen("image-qwen")
assert status == 503 and "qwen-image-2.1-q8 needs 30 GB" in out["error"]["message"], out
status, out = edit("image-edit-hq", 1)   # FLUX 3 is loaded: only MIN_FREE_GB
assert status == 200, out
print("ok memory: Qwen-Image-2.1 is refused in words below 30 GB free when it is not loaded")

# busy: while another image is on the GPU, a Qwen request is a 503 at once in words; /v1/models says busy
free["gb"] = 64.0
im._busy_since = time.time() - 42
assert models()["qwen-image-2.1-q8"]["busy"] is True
status, out = gen("image-qwen")
assert status == 503 and "busy with another image" in out["error"]["message"], out
im._busy_since = None
status, out = gen("image-qwen")
assert status == 200 and not models()["qwen-image-2.1-q8"]["busy"], out
print("ok busy: a Qwen request while the GPU works is a 503 at once; /v1/models says busy")

# async jobs (Qwen only): 202 with an id, progress by step, the picture once completed, one at a time, cancel between steps
import base64 as b64


def job(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else (b"" if method == "POST" else None)
    return call(urllib.request.Request(f"{base}/v1/images/jobs{path}", data=data, method=method, headers={"content-type": "application/json"}))


def wait(jid, until):
    for _ in range(300):
        status, j = job("GET", f"/{jid}")
        if j.get("status") in until:
            return j
        time.sleep(0.02)
    raise AssertionError(f"job {jid} stuck: {j}")


status, out = job("POST", "", {"model": "image", "prompt": "a still life"})
assert status == 400 and "Qwen-Image-2.1 only" in out["error"]["message"], out
status, out = job("POST", "", {"model": "image-qwen"})
assert status == 400 and "prompt" in out["error"]["message"], out
status, out = job("POST", "", {"model": "image-qwen", "prompt": "A bakery at dusk", "size": "1024x1024", "seed": 4, "steps": 8})
assert status == 202 and out["status"] == "queued" and out["id"].startswith("imgjob_") and out["steps"] == 8 and "prompt" not in out, out
done = wait(out["id"], ("completed", "failed"))
assert done["status"] == "completed" and done["step"] == 8 and done["progress"] == 1.0, done
assert asked[-1][1]["num_inference_steps"] == 8 and (asked[-1][1]["width"], asked[-1][1]["height"]) == (1024, 1024), asked[-1]
status, c = job("GET", f"/{out['id']}/content")
assert status == 200 and c["model"] == "qwen-image-2.1-q8" and b64.b64decode(c["data"][0]["b64_json"])[:4] == b"\x89PNG", c.keys()
print("ok jobs: 202 with an id, progress by step, the picture from /content once completed; Qwen only")

# an edit job with references: the pictures reach the pipeline, and their files are gone afterwards
status, out = job("POST", "", {"model": "image-edit-qwen", "prompt": "The room from image 1 at night", "steps": 3, "images": [b64.b64encode(png(640, 480)).decode(), "data:image/png;base64," + b64.b64encode(png(64, 64)).decode()]})
assert status == 202, out
assert wait(out["id"], ("completed", "failed"))["status"] == "completed"
paths = asked[-1][1]["image_paths"]
assert len(paths) == 2 and not any(os.path.exists(p) for p in paths), paths
print("ok edit jobs: references as base64 (or data URLs) reach the pipeline and are deleted after")

# one at a time; a job held mid-run is in_progress with its step; cancel stops it between two steps
hold.clear()
status, a = job("POST", "", {"model": "image-qwen", "prompt": "An interior", "steps": 20})
assert status == 202, a
for _ in range(200):
    if job("GET", f"/{a['id']}")[1]["status"] == "in_progress":
        break
    time.sleep(0.01)
status, b = job("POST", "", {"model": "image-qwen", "prompt": "Another"})
assert status == 503 and "busy" in b["error"]["message"], b
status, c = job("POST", f"/{a['id']}/cancel")
assert status == 200, c
hold.set()
end = wait(a["id"], ("cancelled", "completed", "failed"))
assert end["status"] == "cancelled" and end["step"] < 20, end
assert job("GET", f"/{a['id']}/content")[0] == 409
assert not models()["qwen-image-2.1-q8"]["busy"], "the GPU is free again"
assert job("GET", "/imgjob_nope")[0] == 404
print("ok jobs: one at a time (503 in words), cancel stops between steps, content 409 until made, 404 for none")

# a job that fails says why; the next one runs
real = im._generate_on_mlx
im._generate_on_mlx = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("out of memory on the GPU"))
status, f = job("POST", "", {"model": "image-qwen", "prompt": "x", "steps": 2})
fail = wait(f["id"], ("failed", "completed"))
assert fail["status"] == "failed" and "out of memory" in fail["error"]["message"], fail
im._generate_on_mlx = real
free["gb"] = 10.0
im.let_go()
status, out = job("POST", "", {"model": "image-qwen", "prompt": "x"})
assert status == 503 and "needs 30 GB" in out["error"]["message"], out
free["gb"] = 64.0
print("ok jobs: a failure is reported in words; memory below 30 GB is a 503 before a job starts")

# fast: the Lightning v2-RL LoRA baked in, 4 steps, Qwen only, refused in words when the LoRA is not on the disk
import tempfile
fast_lora = os.path.join(tempfile.mkdtemp(), "qwen_image_21_lightning_v2_rl_4steps_lora_rank64.safetensors")
im.QWEN_FAST_LORA = fast_lora
status, out = gen("image-qwen", {"fast": True})
assert status == 400 and "not on the internal disk" in out["error"]["message"], out
open(fast_lora, "wb").write(b"x")
status, out = gen("image-qwen", {"fast": True, "size": "1024x1024"})
assert status == 200 and out["fast"] is True and out["steps"] == 4, out
assert asked[-1][1]["num_inference_steps"] == 4 and im._model.lora_paths == [fast_lora] and im._model.lora_scales == [1.0], im._model.lora_paths
n_made = len(made)
status, out = gen("image-qwen")                       # without fast: the pipeline is loaded again without the LoRA
assert status == 200 and len(made) == n_made + 1 and not im._model.lora_paths and asked[-1][1]["num_inference_steps"] == 40
status, out = gen("image-qwen", {"fast": True, "steps": 30})
assert status == 200 and out["steps"] == 8, out          # fast caps steps at 8
for model, extra, word in (("image", {"fast": True}, "Qwen-Image-2.1"), ("image-qwen", {"fast": "yes"}, "true or false")):
    status, out = gen(model, extra)
    assert status == 400 and word in out["error"]["message"], out
status, out = job("POST", "", {"model": "image-qwen", "prompt": "A bakery at dusk", "fast": True})
assert status == 202 and out["steps"] == 4 and out["fast"] is True, out
done = wait(out["id"], ("completed", "failed"))
assert done["status"] == "completed" and done["fast"] is True and im._model.lora_paths == [fast_lora], done
status, out = edit("image-edit-qwen", 1, {"fast": "true"})
assert status == 200 and out["fast"] is True and asked[-1][1]["num_inference_steps"] == 4, out
print("ok fast: Lightning v2-RL baked in at 4 steps (8 at most), plain and as a job; Qwen only; refused in words without its file")

srv.shutdown()
print("all image-qwen tests pass")
