"""Krea 2 Turbo's server without weights: torch, diffusers and transformers are replaced by stand-ins.
Run: python3 server/images/test_krea_server.py (any Python 3.11+ with Pillow and numpy)."""
import base64, importlib.util, io, json, os, sys, tempfile, threading, time, types, urllib.error, urllib.request
from http.server import ThreadingHTTPServer

here = os.path.dirname(os.path.abspath(__file__))
weights = tempfile.mkdtemp(prefix="krea-weights-")
open(os.path.join(weights, "model_index.json"), "w").write("{}")
filt = os.path.join(weights, "safety", "nsfw_image_detection")
os.makedirs(filt)
open(os.path.join(filt, "model.safetensors"), "w").write("x")
os.environ.update({"MUX_KREA_WEIGHTS": weights, "MUX_KREA_FILTER": filt, "MUX_KREA_DEVICE": "cpu"})  # the default engine, mflux 8-bit

loaded, asked = [], []
hold = threading.Event()
hold.set()
nsfw = {"score": 0.01}


class Part:
    def __init__(self, name):
        self.name = name

    def to(self, device):
        loaded.append((self.name, device))
        return self


class Pipe:
    def __init__(self):
        self.transformer, self.vae, self.text_encoder = Part("transformer"), Part("vae"), Part("text_encoder")
        self._interrupt = False

    def set_progress_bar_config(self, **_):
        pass

    def __call__(self, *, prompt, negative_prompt, width, height, num_inference_steps, guidance_scale, num_images_per_prompt,
                 generator, callback_on_step_end):
        from PIL import Image
        self._interrupt = False
        asked.append(dict(prompt=prompt, w=width, h=height, steps=num_inference_steps, cfg=guidance_scale, n=num_images_per_prompt, seed=generator.seed, engine="diffusers"))
        for i in range(num_inference_steps):
            hold.wait(5)
            if self._interrupt:
                continue
            callback_on_step_end(self, i, 0, {})
        return types.SimpleNamespace(images=[Image.new("RGB", (width, height), (40, 90, 160)) for _ in range(num_images_per_prompt)])


class Krea2:
    """mflux's Krea2 stand-in: generate_image runs the in-loop callbacks once a step."""
    def __init__(self, model_config, quantize, model_path):
        loaded.append(("mflux", model_path, quantize))
        self.prompt_cache = {}
        self.callbacks = types.SimpleNamespace(cbs=[], register=lambda cb: self.callbacks.cbs.append(cb))

    def generate_image(self, *, seed, prompt, negative_prompt, num_inference_steps, width, height, guidance):
        from PIL import Image
        self.prompt_cache[prompt] = 1
        asked.append(dict(prompt=prompt, w=width, h=height, steps=num_inference_steps, cfg=guidance, n=1, seed=seed, engine="mflux"))
        for i in range(num_inference_steps):
            hold.wait(5)
            for cb in self.callbacks.cbs:
                cb.call_in_loop(i, seed, prompt, None, None, None)
        return types.SimpleNamespace(image=Image.new("RGB", (width, height), (40, 90, 160)))


mlx = types.ModuleType("mlx")
mlx.core = types.SimpleNamespace(set_cache_limit=lambda n: None, clear_cache=lambda: None)
sys.modules["mlx"] = mlx
sys.modules["mlx.core"] = mlx.core
for name in ("mflux", "mflux.models", "mflux.models.common", "mflux.models.common.config", "mflux.models.krea2"):
    sys.modules[name] = types.ModuleType(name)
sys.modules["mflux.models.common.config"].ModelConfig = types.SimpleNamespace(krea2=lambda: "krea-2")
sys.modules["mflux.models.krea2"].Krea2 = Krea2


class Gen:
    def __init__(self, device):
        self.seed = None

    def manual_seed(self, s):
        self.seed = s
        return self


class Tensor:
    def __init__(self, v):
        self.v = v

    def softmax(self, _):
        return self

    def __getitem__(self, i):
        return self.v if i == 0 else self.v[i]


class NoGrad:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


torch = types.ModuleType("torch")
torch.bfloat16 = "bf16"
torch.Generator = Gen
torch.no_grad = NoGrad
torch.backends = types.SimpleNamespace(mps=types.SimpleNamespace(is_available=lambda: False))
sys.modules["torch"] = torch
diffusers = types.ModuleType("diffusers")
diffusers.Krea2Pipeline = types.SimpleNamespace(from_pretrained=lambda path, torch_dtype: (loaded.append(("pipe", path, torch_dtype)), Pipe())[1])
sys.modules["diffusers"] = diffusers
transformers = types.ModuleType("transformers")


class Classifier:
    config = types.SimpleNamespace(id2label={0: "normal", 1: "nsfw"})

    def eval(self):
        return self

    def __call__(self, **_):
        return types.SimpleNamespace(logits=Tensor([1 - nsfw["score"], nsfw["score"]]))


transformers.AutoImageProcessor = types.SimpleNamespace(from_pretrained=lambda p: (lambda images, return_tensors: {}))
transformers.AutoModelForImageClassification = types.SimpleNamespace(from_pretrained=lambda p: Classifier())
sys.modules["transformers"] = transformers

spec = importlib.util.spec_from_file_location("krea_server", os.path.join(here, "krea_server.py"))
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)
srv.available_gb = lambda: 100.0

httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.Handler)
threading.Thread(target=httpd.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{httpd.server_address[1]}"


def call(method, path, body=None):
    req = urllib.request.Request(base + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def wait(jid, until=("completed", "failed", "cancelled")):
    for _ in range(300):
        st = call("GET", f"/v1/images/jobs/{jid}")[1]
        if st["status"] in until:
            return st
        time.sleep(0.02)
    raise AssertionError(f"job {jid} never reached {until}: {st}")


def picture(c):
    from PIL import Image
    raw = base64.b64decode(c["data"][0]["b64_json"])
    im = Image.open(io.BytesIO(raw))
    return raw, im


# health: what it is, unloaded, filter and label always on
s, h = call("GET", "/health")
m = h["data"][0]
assert s == 200 and m["id"] == "krea-2-turbo" and m["loaded"] is False and m["need_gb"] == 30 and m["engine"] == "mflux" and m["quantize"] == 4 and m["label"] == "always" and m["content_filter"] == "always", h

# text to image, the card's defaults: 1024x1024 (mux default), 8 steps, CFG 0; loaded once; labelled PNG with AI-generated text
s, c = call("POST", "/v1/images/generations", {"model": "image-krea", "prompt": "a fox walking in the snow", "seed": 7})
assert s == 200 and c["model"] == "krea-2-turbo" and c["label_burned"] is True and c["seed"] == 7, (s, c.get("error"))
raw, im = picture(c)
assert raw.startswith(b"\x89PNG") and im.size == (1024, 1024) and im.text.get("AI-generated") == "true", (im.size, im.text)
assert im.getpixel((1023, 1023)) != (40, 90, 160) or im.getpixel((10, 10)) == (40, 90, 160), "the label is not in the corner"
# mflux: CFG off is guidance 1.0 there; quantised to 4 bits from the same folder
assert asked[-1] == dict(prompt="a fox walking in the snow", w=1024, h=1024, steps=8, cfg=1.0, n=1, seed=7, engine="mflux"), asked[-1]
assert c["stats"]["steps"] == 8 and c["stats"]["nsfw_scores"] == [0.01] and c["stats"]["engine"] == "mflux", c["stats"]
assert loaded == [("mflux", weights, 4)], loaded
assert srv._pipe.prompt_cache == {}, "the prompt cache grows for ever"

# a second picture does not load again; size and steps from the request
s, c = call("POST", "/v1/images/generations", {"prompt": "a lighthouse", "size": "1024x1536", "steps": 6, "seed": 1})
assert s == 200 and picture(c)[1].size == (1024, 1536) and asked[-1]["steps"] == 6, (s, c.get("error"))
assert len(loaded) == 1, loaded
assert c["stats"]["load_seconds"] == 0, c["stats"]

# the request is checked: label cannot be turned off, sizes outside 512–2048, another model, edits
for body, want in [({"prompt": "x", "label": False}, "label cannot be turned off"),
                   ({"prompt": "x", "size": "4096x4096"}, "size"),
                   ({"prompt": "x", "model": "image-qwen"}, "krea-2-turbo only"),
                   ({"prompt": ""}, "prompt")]:
    s, e = call("POST", "/v1/images/generations", body)
    assert s == 400 and want in e["error"]["message"], (body, s, e)
s, e = call("POST", "/v1/images/edits", {"prompt": "x"})
assert s == 400 and "text only" in e["error"]["message"], e

# the prompt filter (licence §4.2): minors or real people beside sexual words, and illegal words, never run
n = len(asked)
for p in ["a nude teenager", "explicit photo of a celebrity", "lolicon art", "sexy schoolgirl"]:
    s, e = call("POST", "/v1/images/generations", {"prompt": p})
    assert s == 400 and e["error"]["type"] == "refused_content", (p, s, e)
s, _ = call("POST", "/v1/images/generations", {"prompt": "kids building a sandcastle in Essex"})
assert s == 200 and len(asked) == n + 1, "an innocent prompt was refused"

# the image filter: a picture the classifier scores as NSFW is withheld (422 content_filtered), never sent
nsfw["score"] = 0.93
s, e = call("POST", "/v1/images/generations", {"prompt": "a beach"})
assert s == 422 and e["error"]["type"] == "content_filtered" and "data" not in e, (s, e)
nsfw["score"] = 0.01

# jobs (Railway's way): 202, steps counted by the callback, content as /generations gives it
s, j = call("POST", "/v1/images/jobs", {"model": "image-krea", "prompt": "a red bicycle", "size": "1024x1024", "seed": 3})
assert s == 202 and j["status"] == "queued" and j["id"].startswith("imgjob_"), (s, j)
st = wait(j["id"])
assert st["status"] == "completed" and st["step"] == 8 and st["progress"] == 1.0 and "prompt" not in st, st
s, c = call("GET", f"/v1/images/jobs/{j['id']}/content")
assert s == 200 and c["label_burned"] is True and picture(c)[1].size == (1024, 1024), s

# a job whose picture the filter withholds fails with the filter's type
nsfw["score"] = 0.9
s, j = call("POST", "/v1/images/jobs", {"prompt": "a beach", "size": "512x512"})
st = wait(j["id"])
assert st["status"] == "failed" and st["error"]["type"] == "content_filtered", st
nsfw["score"] = 0.01

# one at a time: busy is a 503 at once (both ways in); cancel stops a job between two steps
hold.clear()
s, j = call("POST", "/v1/images/jobs", {"prompt": "slow one", "size": "512x512"})
assert s == 202, j
time.sleep(0.1)
s, busy = call("POST", "/v1/images/jobs", {"prompt": "another", "size": "512x512"})
assert s == 503 and busy["error"]["type"] == "busy", busy
s, busy = call("POST", "/v1/images/generations", {"prompt": "another", "size": "512x512"})
assert s == 503 and busy["error"]["type"] == "busy", busy
s, u = call("POST", "/admin/unload")
assert s == 409 and u["busy"] is True, u
s, _ = call("POST", f"/v1/images/jobs/{j['id']}/cancel")
hold.set()
st = wait(j["id"])
assert s == 200 and st["status"] == "cancelled" and st["step"] < 8, st

# mux's memory governor: health fields, and unload lets the model go; then the next request loads again
s, h = call("GET", "/health")
assert h["data"][0]["can_unload"] is True and h["data"][0]["jobs"] == 0 and h["data"][0]["loaded"] is True, h
s, u = call("POST", "/admin/unload")
assert s == 200 and u["unloaded"] is True and srv._pipe is None, u

# short of memory before loading: 503 memory_busy, nothing loaded
srv.available_gb = lambda: 20.0
s, e = call("POST", "/v1/images/generations", {"prompt": "x"})
assert s == 503 and e["error"]["type"] == "memory_busy" and srv._pipe is None, e
srv.available_gb = lambda: 100.0

# the diffusers engine: bf16 from the same folder, CFG off is 0 there, steps counted by its callback
srv.ENGINE = "diffusers"
s, c = call("POST", "/v1/images/generations", {"prompt": "a fox", "size": "1024x1024", "seed": 2})
assert s == 200 and c["stats"]["engine"] == "diffusers", (s, c.get("error"))
assert asked[-1] == dict(prompt="a fox", w=1024, h=1024, steps=8, cfg=0.0, n=1, seed=2, engine="diffusers"), asked[-1]
assert ("pipe", weights, "bf16") in loaded and ("transformer", "cpu") in loaded and ("text_encoder", "cpu") in loaded, loaded
s, j = call("POST", "/v1/images/jobs", {"prompt": "a fox", "size": "512x512"})
st = wait(j["id"])
assert st["status"] == "completed" and st["step"] == 8, st
hold.clear()
s, j = call("POST", "/v1/images/jobs", {"prompt": "slow", "size": "512x512"})
time.sleep(0.1)
call("POST", f"/v1/images/jobs/{j['id']}/cancel")
hold.set()
st = wait(j["id"])
assert st["status"] == "cancelled" and st["step"] < 8, st
call("POST", "/admin/unload")

# weights not on the internal disk (cold on the drive): 503 model_missing
os.rename(os.path.join(weights, "model_index.json"), os.path.join(weights, "gone.json"))
s, e = call("POST", "/v1/images/generations", {"prompt": "x"})
assert s == 503 and e["error"]["type"] == "model_missing", e

print("krea server: all checks passed")
