"""LoRAs on the image server (routes image, image-edit, image-edit-hq) without weights: mflux is replaced by stand-ins
that record the `lora_paths` / `lora_scales` they were built with (mflux 0.24's own LoRA arguments).
Run: python3 server/images/test_image_loras.py (any Python 3.11+ with Pillow; mflux and MLX are not needed)."""
import importlib.util, io, json, os, sys, tempfile, threading, types, urllib.error, urllib.request
from http.server import ThreadingHTTPServer

here = os.path.dirname(os.path.abspath(__file__))
lib = tempfile.mkdtemp(prefix="mux-loras-")
os.makedirs(os.path.join(lib, "flux2"))
os.makedirs(os.path.join(lib, "flux3"))
for f in ("flux2/lora_a.safetensors", "flux2/lora_b.safetensors", "flux3/lora_c.safetensors"):
    open(os.path.join(lib, f), "wb").write(b"\x02\x00\x00\x00\x00\x00\x00\x00{}")
outside = os.path.join(tempfile.mkdtemp(), "evil.safetensors")
open(outside, "wb").write(b"x")
os.environ.update({
    "MUX_LORA_DIR": lib, "MUX_IMAGE_MODEL": "flux2-klein-4b", "MUX_IMAGE_BASE_MODEL": "flux2-klein-4b",
    "MUX_IMAGE_HQ_MODEL": "flux3-image-klein-q8", "MUX_IMAGE_HQ_BASE_MODEL": "flux3-image-klein", "MUX_IMAGES_MIN_FREE_GB": "0",
    "MUX_IMAGE_HQ_MIN_FREE_GB": "0",
})
made = []


def pipeline(cls_name):
    class Pipe:
        def __init__(self, quantize=None, model_path=None, model_config=None, lora_paths=None, lora_scales=None):
            self.prompt_cache = {}
            made.append((cls_name, lora_paths, lora_scales))

        def generate_image(self, **kw):
            from PIL import Image
            return types.SimpleNamespace(image=Image.new("RGB", (kw["width"], kw["height"])))
    return Pipe


def module(name, **attrs):
    m = types.ModuleType(name)
    m.__dict__.update(attrs)
    sys.modules[name] = m


for n in ("mflux", "mflux.models", "mflux.models.common", "mflux.models.flux2", "mflux.models.flux3"):
    module(n)
module("mflux.models.common.config", ModelConfig=types.SimpleNamespace(from_name=lambda n: f"config:{n}"))
module("mflux.models.flux2.variants", Flux2Klein=pipeline("Flux2Klein"), Flux2KleinEdit=pipeline("Flux2KleinEdit"))
module("mflux.models.flux3.variants", Flux3Klein=pipeline("Flux3Klein"), Flux3KleinEdit=pipeline("Flux3KleinEdit"))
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


a = {"id": "lora_a", "scale": 0.8, "sha256": "aa", "path": os.path.join(lib, "flux2/lora_a.safetensors")}
b = {"id": "lora_b", "scale": 1.5, "sha256": "bb", "path": os.path.join(lib, "flux2/lora_b.safetensors")}
st, out = post("/v1/images/generations", {"model": "flux2-klein-4b", "prompt": "a cat", "size": "256x256", "loras": [a, b]})
assert st == 200, out
assert out["loras_applied"] == [{"id": "lora_a", "scale": 0.8, "sha256": "aa"}, {"id": "lora_b", "scale": 1.5, "sha256": "bb"}], out
assert made[-1] == ("Flux2Klein", [a["path"], b["path"]], [0.8, 1.5]), made[-1]
print("ok generations: mflux built with lora_paths and lora_scales; loras_applied in the answer")
n = len(made)
st, out = post("/v1/images/generations", {"model": "flux2-klein-4b", "prompt": "a cat", "size": "256x256", "loras": [a, b]})
assert st == 200 and len(made) == n, "the same LoRAs reuse the loaded pipeline"
st, out = post("/v1/images/generations", {"model": "flux2-klein-4b", "prompt": "a cat", "size": "256x256"})
assert st == 200 and "loras_applied" not in out and made[-1] == ("Flux2Klein", None, None), made[-1]
print("ok a request without LoRAs after one with them reloads a clean pipeline (mflux bakes LoRAs in)")
for bad in ([{"id": "x", "scale": 1, "path": outside}], [{"id": "x", "scale": 1, "path": os.path.join(lib, "../etc.safetensors")}],
            [{"id": "x", "scale": 3, "path": a["path"]}], [a, a, a, a]):
    st, out = post("/v1/images/generations", {"model": "flux2-klein-4b", "prompt": "a cat", "loras": bad})
    assert st == 400 and out["error"]["type"] == "lora_invalid", (bad, out)
print("ok a path outside mux's library, a scale over 2 and more than 3 LoRAs are refused")
# an edit (multipart): `loras` is a JSON field; image-edit-hq's FLUX 3 Klein takes its own LoRAs
bd = "lb"
pic = io.BytesIO()
from PIL import Image
Image.new("RGB", (64, 64)).save(pic, format="PNG")
c = {"id": "lora_c", "scale": 1.0, "sha256": "cc", "path": os.path.join(lib, "flux3/lora_c.safetensors")}
parts = [("prompt", "make it blue"), ("model", "flux3-image-klein-q8"), ("loras", json.dumps([c]))]
body = b"".join(f"--{bd}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode() for k, v in parts)
body += f"--{bd}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"a.png\"\r\n\r\n".encode() + pic.getvalue() + f"\r\n--{bd}--\r\n".encode()
st, out = post("/v1/images/edits", body, f"multipart/form-data; boundary={bd}")
assert st == 200 and out["loras_applied"][0]["id"] == "lora_c", out
assert made[-1] == ("Flux3KleinEdit", [c["path"]], [1.0]), made[-1]
print("ok edits: the multipart `loras` field reaches FLUX 3 Klein's edit pipeline")
# an adult LoRA (mux marks it `adult: true`): the AI label burned into every picture, said in the answer
import base64
st, out = post("/v1/images/generations", {"model": "flux2-klein-4b", "prompt": "an adult woman", "size": "512x512", "loras": [a, {**b, "adult": True}]})
assert st == 200 and out.get("label_burned") is True, out
lab = Image.open(io.BytesIO(base64.b64decode(out["data"][0]["b64_json"])))
assert lab.text.get("AI-generated") == "true", lab.text
assert max(lab.convert("RGB").getpixel((x, y))[0] for x in range(380, 510) for y in range(470, 510)) > 200, "the pill is drawn in the corner"
st, out = post("/v1/images/generations", {"model": "flux2-klein-4b", "prompt": "a cat", "size": "256x256", "loras": [a]})
assert st == 200 and "label_burned" not in out, out
print("ok an adult LoRA burns the AI label in (pill and PNG text); a plain LoRA does not")
st, out = post("/v1/images/jobs", {"model": "image-qwen", "prompt": "x", "loras": [a]})
assert st == 400, out
print("ok image jobs refuse loras rather than drop them")
srv.shutdown()
print("all image LoRA tests passed")
