"""FLUX.2 klein Base 4B on the image server (route image-base) without weights: mflux is replaced by stand-ins that
record how they were built and what each generate_image was asked (steps, guidance, LoRAs).
Run: python3 server/images/test_image_base.py (any Python 3.11+ with Pillow; mflux and MLX are not needed)."""
import importlib.util, io, json, os, sys, tempfile, threading, types, urllib.error, urllib.request
from http.server import ThreadingHTTPServer

here = os.path.dirname(os.path.abspath(__file__))
lib = tempfile.mkdtemp(prefix="mux-base-")
os.makedirs(os.path.join(lib, "flux2"))
open(os.path.join(lib, "flux2/lora_a.safetensors"), "wb").write(b"\x02\x00\x00\x00\x00\x00\x00\x00{}")
os.environ.update({
    "MUX_LORA_DIR": lib, "MUX_IMAGE_MODEL": "flux2-klein-4b-q4", "MUX_IMAGE_BASE_MODEL": "flux2-klein-4b", "MUX_IMAGES_MIN_FREE_GB": "0",
    "MUX_IMAGE_BASE4B_MODEL": "flux2-klein-base-4b", "MUX_IMAGE_BASE4B_MODEL_PATH": "/weights/flux-2-klein-base-4b-mflux-bf16",
    "MUX_IMAGE_BASE4B_MIN_FREE_GB": "0",
})
made, calls = [], []


def pipeline(cls_name):
    class Pipe:
        def __init__(self, quantize=None, model_path=None, model_config=None, lora_paths=None, lora_scales=None):
            self.prompt_cache = {}
            made.append((cls_name, model_config, model_path, quantize, lora_paths))

        def generate_image(self, **kw):
            from PIL import Image
            calls.append(kw)
            return types.SimpleNamespace(image=Image.new("RGB", (kw["width"], kw["height"])))
    return Pipe


def module(name, **attrs):
    m = types.ModuleType(name)
    m.__dict__.update(attrs)
    sys.modules[name] = m


for n in ("mflux", "mflux.models", "mflux.models.common", "mflux.models.flux2"):
    module(n)
module("mflux.models.common.config", ModelConfig=types.SimpleNamespace(from_name=lambda n: f"config:{n}"))
module("mflux.models.flux2.variants", Flux2Klein=pipeline("Flux2Klein"), Flux2KleinEdit=pipeline("Flux2KleinEdit"))
spec = importlib.util.spec_from_file_location("image_server", os.path.join(here, "image_server.py"))
im = importlib.util.module_from_spec(spec)
spec.loader.exec_module(im)
im._mx = lambda: None
im.available_gb = lambda: 64.0
srv = ThreadingHTTPServer(("127.0.0.1", 0), im.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_address[1]}"


def post(path, body, ctype="application/json"):
    req = urllib.request.Request(base + path, data=body if isinstance(body, bytes) else json.dumps(body).encode(), method="POST", headers={"content-type": ctype})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


st, out = post("/v1/images/generations", {"model": "image-base", "prompt": "a lighthouse", "size": "256x256"})
assert st == 200 and out["model"] == "flux2-klein-base-4b" and out["steps"] == 50 and out["guidance"] == 4, out
assert made[-1] == ("Flux2Klein", "config:flux2-klein-base-4b", "/weights/flux-2-klein-base-4b-mflux-bf16", None, None), made[-1]
assert calls[-1]["num_inference_steps"] == 50 and calls[-1]["guidance"] == 4, calls[-1]
print("ok image-base: the Base's bf16 weights, 50 steps, CFG 4")
st, out = post("/v1/images/generations", {"model": "flux2-klein-base-4b", "prompt": "x", "size": "256x256", "steps": 28, "guidance_scale": 3.5})
assert st == 200 and calls[-1]["num_inference_steps"] == 28 and calls[-1]["guidance"] == 3.5, calls[-1]
for bad in (0.5, 11, "lots"):
    st, out = post("/v1/images/generations", {"model": "image-base", "prompt": "x", "guidance": bad})
    assert st == 400 and "guidance" in out["error"]["message"], (bad, out)
print("ok steps and guidance (or guidance_scale) are taken, 1–10")
st, out = post("/v1/images/generations", {"model": "flux2-klein-4b-q4", "prompt": "x", "size": "256x256"})
assert st == 200 and "guidance" not in calls[-1] and calls[-1]["num_inference_steps"] == 4 and "guidance" not in out, (calls[-1], out)
st, out = post("/v1/images/generations", {"model": "image", "prompt": "x", "size": "256x256", "guidance_scale": 4})
assert st == 200 and "guidance" not in calls[-1], calls[-1]
print("ok the fast 4B is as before: no CFG, a guidance sent to it ignored as it always was")
a = {"id": "lora_a", "scale": 1.0, "sha256": "aa", "path": os.path.join(lib, "flux2/lora_a.safetensors")}
st, out = post("/v1/images/generations", {"model": "image-base", "prompt": "x", "size": "256x256", "loras": [a]})
assert st == 200 and out["loras_applied"][0]["id"] == "lora_a" and made[-1][1] == "config:flux2-klein-base-4b" and made[-1][4] == [a["path"]], (out, made[-1])
print("ok a flux2 LoRA is baked into the Base")
bd = "lb"
pic = io.BytesIO()
from PIL import Image
Image.new("RGB", (64, 64)).save(pic, format="PNG")
body = b"".join(f"--{bd}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode() for k, v in (("prompt", "blue"), ("model", "image-base")))
body += f"--{bd}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"a.png\"\r\n\r\n".encode() + pic.getvalue() + f"\r\n--{bd}--\r\n".encode()
st, out = post("/v1/images/edits", body, f"multipart/form-data; boundary={bd}")
assert st == 400 and "text only" in out["error"]["message"], out
print("ok an edit on the Base is refused in words")
with urllib.request.urlopen(base + "/v1/models") as r:
    ms = {m["id"]: m for m in json.loads(r.read())["data"]}
assert ms["flux2-klein-base-4b"]["steps"] == 50 and ms["flux2-klein-base-4b"]["guidance"] == 4, ms
srv.shutdown()
print("all image-base tests passed")
