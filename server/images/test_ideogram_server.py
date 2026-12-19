"""Ideogram 4.6 Dev's job server without weights: torch and ideogram4 are replaced by stand-ins.
Run: python3 server/images/test_ideogram_server.py (any Python 3.11+ with Pillow; torch and ideogram4 are not needed)."""
import base64, importlib.util, io, json, os, sys, tempfile, threading, time, types, urllib.error, urllib.request
from http.server import ThreadingHTTPServer

here = os.path.dirname(os.path.abspath(__file__))
weights = tempfile.mkdtemp(prefix="ideogram-weights-")
open(os.path.join(weights, "model_index.json"), "w").write("{}")
os.environ.update({"MUX_IDEOGRAM_WEIGHTS": weights, "MUX_IDEOGRAM_DEVICE": "cpu"})

made, asked, expanded = [], [], []
hold = threading.Event()  # cleared: a stand-in picture waits before each step (a job held mid-run)
hold.set()


class Transformer:
    def __init__(self):
        self.hooks = []

    def register_forward_hook(self, fn):
        self.hooks.append(fn)

    def __call__(self):
        for h in self.hooks:
            h(self, (), None)


class Pipe:
    def __init__(self, config, device, dtype):
        self.conditional_transformer = Transformer()
        made.append((config.weights_repo, device, dtype))

    def __call__(self, prompt, *, reference_images, width, height, num_steps, seed, raise_on_caption_issues):
        asked.append(dict(prompt=prompt, refs=len(reference_images[0]), width=width, height=height, steps=num_steps, seed=seed))
        for _ in range(num_steps):
            hold.wait(5)
            self.conditional_transformer()
        from PIL import Image
        size = (width, height) if width else reference_images[0][0].size
        return [Image.new("RGB", size, (10, 200, 10))]


class Config:
    weights_repo = "ideogram-ai/Ideogram-4.6-dev"


class Magic:
    @classmethod
    def from_pipeline(cls, pipe, lora, seed):
        return cls()

    def expand(self, prompt, aspect_ratio, reference_images):
        expanded.append((prompt, aspect_ratio, len(reference_images)))
        return '{"caption": "expanded"}'


torch = types.ModuleType("torch")
torch.bfloat16 = "bf16"
torch.backends = types.SimpleNamespace(mps=types.SimpleNamespace(is_available=lambda: False))
sys.modules["torch"] = torch
ideogram4 = types.ModuleType("ideogram4")
ideogram4.Ideogram4_6Pipeline = types.SimpleNamespace(from_pretrained=lambda config, device, dtype: Pipe(config, device, dtype))
ideogram4.Ideogram4_6PipelineConfig = Config
ideogram4.Qwen3VlLoraMagicPrompt = Magic
ideogram4.resolve_lora_dir = lambda path: os.path.join(path, "magic_prompt_lora")
sys.modules["ideogram4"] = ideogram4

spec = importlib.util.spec_from_file_location("ideogram_server", os.path.join(here, "ideogram_server.py"))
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
    for _ in range(200):
        st = call("GET", f"/v1/images/jobs/{jid}")[1]
        if st["status"] in until:
            return st
        time.sleep(0.02)
    raise AssertionError(f"job {jid} never reached {until}: {st}")


def png(w=64, h=48):
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (w, h), (1, 2, 3)).save(b, format="PNG")
    return base64.b64encode(b.getvalue()).decode()


# health says what it is, unloaded
s, h = call("GET", "/health")
assert s == 200 and h["data"][0]["id"] == "ideogram-4.6-dev-fp8" and h["data"][0]["loaded"] is False and h["data"][0]["need_gb"] == 40, h

# text to image: loads once, 12 steps counted by the hook, a PNG of the size asked, the seed kept
s, j = call("POST", "/v1/images/jobs", {"model": "image-ideogram", "prompt": "a poster that says OPEN", "size": "1024x768", "seed": 7})
assert s == 202 and j["status"] == "queued" and j["id"].startswith("imgjob_"), (s, j)
st = wait(j["id"])
assert st["status"] == "completed" and st["step"] == 12 and st["progress"] == 1.0 and "prompt" not in st, st
s, c = call("GET", f"/v1/images/jobs/{j['id']}/content")
pic = base64.b64decode(c["data"][0]["b64_json"])
assert s == 200 and pic.startswith(b"\x89PNG"), s
assert asked[-1] == dict(prompt="a poster that says OPEN", refs=0, width=1024, height=768, steps=12, seed=7), asked[-1]
assert made == [(weights, "cpu", "bf16")], made

# an edit keeps the first picture's size, and the magic prompt runs locally when asked; the model is not loaded again
s, j = call("POST", "/v1/images/jobs", {"model": "image-edit-ideogram", "prompt": "make the sign say CLOSED", "images": [png(), png()], "magic_prompt": True})
st = wait(j["id"])
assert st["status"] == "completed", st
assert asked[-1]["refs"] == 2 and asked[-1]["width"] is None and asked[-1]["prompt"] == '{"caption": "expanded"}', asked[-1]
assert expanded == [("make the sign say CLOSED", "1:1", 2)], expanded
assert len(made) == 1, made

# one at a time: a second job while one runs is a 503 at once; cancel stops the first between two steps
hold.clear()
s, j = call("POST", "/v1/images/jobs", {"prompt": "slow one", "size": "512x512"})
assert s == 202, j
s, busy = call("POST", "/v1/images/jobs", {"prompt": "another", "size": "512x512"})
assert s == 503 and "busy" in busy["error"]["message"], busy
s, _ = call("POST", f"/v1/images/jobs/{j['id']}/cancel")
hold.set()
st = wait(j["id"])
assert s == 200 and st["status"] == "cancelled" and st["step"] < 12, st
s, c = call("GET", f"/v1/images/jobs/{j['id']}/content")
assert s == 409 and c["error"]["type"] == "not_ready", c

# mux's memory governor (server/mux_governed.py): /health says last use, jobs and that it can unload; POST /admin/unload
# never lets go mid-job (409 with the reason, the model kept), lets go when idle, and says when nothing was loaded
h = call("GET", "/health")[1]["data"][0]
assert h["loaded"] is True and h["can_unload"] is True and h["jobs"] == 0 and h["last_used"] > 0 and h["busy"] is False, h
hold.clear()
s, j = call("POST", "/v1/images/jobs", {"prompt": "held", "size": "512x512"})
for _ in range(200):
    v = call("GET", f"/v1/images/jobs/{j['id']}")[1]
    if v["status"] == "in_progress":
        break
    time.sleep(0.01)
assert v["phase"] == "running", v  # the model is in memory: no warming
assert call("GET", "/health")[1]["data"][0]["jobs"] == 1
s, u = call("POST", "/admin/unload")
assert s == 409 and u["unloaded"] is False and u["busy"] is True and "mid-job" in u["reason"] and srv._pipe is not None, (s, u)
hold.set()
assert wait(j["id"])["status"] == "completed"
s, u = call("POST", "/admin/unload")
assert s == 200 and u == {"unloaded": True, "loaded": False} and srv._pipe is None, (s, u)
h = call("GET", "/health")[1]["data"][0]
assert h["loaded"] is False and h["need_gb"] == 40, h
s, u = call("POST", "/admin/unload")
assert s == 200 and u["unloaded"] is False and u["loaded"] is False, u
# a cold job says it is warming while the model loads (hold the load itself)
slow_load, srv.load = srv.load, (lambda: (hold.wait(5), slow_load())[1])
hold.clear()
s, j = call("POST", "/v1/images/jobs", {"prompt": "cold", "size": "512x512"})
for _ in range(200):
    v = call("GET", f"/v1/images/jobs/{j['id']}")[1]
    if v["status"] == "in_progress":
        break
    time.sleep(0.01)
assert v["phase"] == "warming", v
hold.set()
assert wait(j["id"])["status"] == "completed"
srv.load = slow_load

# what it refuses, in words
assert call("POST", "/v1/images/jobs", {"prompt": " "})[0] == 400
assert call("POST", "/v1/images/jobs", {"model": "image-qwen", "prompt": "x"})[0] == 400
assert call("POST", "/v1/images/jobs", {"prompt": "x", "size": "huge"})[0] == 400
assert call("POST", "/v1/images/jobs", {"prompt": "x", "size": "4096x256"})[0] == 400  # past 6:1
assert call("POST", "/v1/images/jobs", {"prompt": "x", "images": [png()] * 5})[0] == 400
assert call("POST", "/v1/images/generations", {"prompt": "x"})[0] == 400  # jobs only
assert call("GET", "/v1/images/jobs/imgjob_nope")[0] == 404

# short of memory: a 503 that says why, before anything loads
srv.let_go()
srv.available_gb = lambda: 20.0
s, e = call("POST", "/v1/images/jobs", {"prompt": "x", "size": "512x512"})
assert s == 503 and "40 GB" in e["error"]["message"], e
srv.available_gb = lambda: 100.0

# a failure in the pipeline is a failed job with the reason, and the server carries on
Pipe.__call__, ok = (lambda *a, **k: (_ for _ in ()).throw(RuntimeError("MPS out of memory"))), Pipe.__call__
st = wait(call("POST", "/v1/images/jobs", {"prompt": "x", "size": "512x512"})[1]["id"])
assert st["status"] == "failed" and "MPS out of memory" in st["error"]["message"], st
Pipe.__call__ = ok
assert wait(call("POST", "/v1/images/jobs", {"prompt": "x", "size": "512x512"})[1]["id"])["status"] == "completed"

# idle let-go: after the idle time the model goes, and the next job loads it again
srv._last_used = time.time() - srv.IDLE_MIN * 60 - 1
srv.let_go()
assert srv._pipe is None
assert wait(call("POST", "/v1/images/jobs", {"prompt": "x", "size": "512x512"})[1]["id"])["status"] == "completed"
assert len(made) == 4, made  # loaded again after each let-go (the governor's unload is one)

httpd.shutdown()
print("ideogram server: all checks passed")
