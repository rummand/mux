"""The MOSS Image front (moss_server.py) without weights: sd-server is a stand-in that speaks its native job API and
makes a flat grey PNG (the same one test_chroma_server.py uses). Run: ~/.mux/images-venv/bin/python
server/images/test_moss_server.py (any Python 3.11+ with Pillow and numpy)."""
import base64, importlib.util, io, json, os, socket, sys, tempfile, threading, urllib.error, urllib.request
from http.server import ThreadingHTTPServer

here = os.path.dirname(os.path.abspath(__file__))
tmp = tempfile.mkdtemp(prefix="moss-test-")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


SD_PORT = free_port()
seen_file = os.path.join(tmp, "seen.jsonl")
# The stand-in sd-server: takes --listen-port, answers status, img_gen (a job) and the job's state; writes each
# img_gen body to seen.jsonl; a prompt with "slow" takes 3 s.
fake = os.path.join(tmp, "sd-server")
with open(fake, "w") as f:
    f.write(f"""#!{sys.executable}
import base64, io, json, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from PIL import Image
port = int(sys.argv[sys.argv.index("--listen-port") + 1])
with open({seen_file!r} + ".args", "w") as a:
    a.write(json.dumps(sys.argv[1:]))
jobs = {{}}
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, code, body):
        d = json.dumps(body).encode()
        self.send_response(code); self.send_header("content-type", "application/json"); self.send_header("content-length", str(len(d))); self.end_headers(); self.wfile.write(d)
    def do_GET(self):
        if self.path == "/sdcpp/v1/models/status":
            return self.send(200, {{"state": "configured"}})
        j = jobs.get(self.path.rsplit("/", 1)[-1])
        if not j: return self.send(404, {{}})
        if time.time() < j["ready"]: return self.send(200, {{"id": j["id"], "status": "generating"}})
        b = j["body"]
        out = []
        for i in range(b["batch_count"]):
            buf = io.BytesIO(); Image.new("RGB", (b["width"], b["height"]), (128, 128, 128)).save(buf, "PNG")
            out.append({{"index": i, "b64_json": base64.b64encode(buf.getvalue()).decode()}})
        self.send(200, {{"id": j["id"], "status": "completed", "started": 1000, "completed": 3500, "result": {{"output_format": "png", "images": out}}}})
    def do_POST(self):
        b = json.loads(self.rfile.read(int(self.headers["content-length"])))
        with open({seen_file!r}, "a") as f: f.write(json.dumps(b) + "\\n")
        jid = "job_%d" % len(jobs)
        jobs[jid] = {{"id": jid, "body": b, "ready": time.time() + (3 if "slow" in b["prompt"] else 0)}}
        self.send(202, {{"id": jid, "status": "queued"}})
ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
""")
os.chmod(fake, 0o755)
for name in ("a.safetensors", "b.safetensors", "llm.gguf", "tokenizer.json", "vae.safetensors"):
    open(os.path.join(tmp, name), "w").close()
presets = {"moss-a": {"file": os.path.join(tmp, "a.safetensors"), "steps": 25, "cfg": 2.5, "sampler": "er_sde", "scheduler": "simple", "default_size": "512x640"},
           "moss-b": {"file": os.path.join(tmp, "b.safetensors"), "steps": 6, "cfg": 1.0, "sampler": "euler_a", "scheduler": "simple", "default_size": "512x512"},
           "moss-gone": {"file": os.path.join(tmp, "missing.safetensors"), "steps": 6, "cfg": 1.0, "sampler": "euler", "scheduler": "simple", "default_size": "512x512"}}
os.environ.update({"MUX_MOSS_SD_BIN": fake, "MUX_MOSS_SD_PORT": str(SD_PORT), "MUX_MOSS_PRESETS": json.dumps(presets),
                   "MUX_MOSS_LLM": os.path.join(tmp, "llm.gguf"), "MUX_MOSS_TOKENIZER": os.path.join(tmp, "tokenizer.json"),
                   "MUX_MOSS_VAE": os.path.join(tmp, "vae.safetensors"), "MUX_MOSS_MIN_FREE_GB": "0",
                   "MUX_MOSS_LORA_DIR": os.path.join(tmp, "loras"), "MUX_MOSS_SD_LOG": os.path.join(tmp, "sd.log")})
spec = importlib.util.spec_from_file_location("moss_server", os.path.join(here, "moss_server.py"))
ms = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ms)
srv = ThreadingHTTPServer(("127.0.0.1", 0), ms.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_address[1]}"


def call(method, path, body=None):
    req = urllib.request.Request(URL + path, data=None if body is None else json.dumps(body).encode(), method=method, headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def seen():
    with open(seen_file) as f:
        return [json.loads(x) for x in f]


def args():
    return json.load(open(seen_file + ".args"))


try:
    from PIL import Image
    st, j = call("GET", "/v1/models")
    ids = [m["id"] for m in j["data"]]
    assert st == 200 and ids == ["moss-a", "moss-b", "moss-gone"] and all(m["need_gb"] == 24 and m["label"] == "always" for m in j["data"]), j
    assert [m["on_disk"] for m in j["data"]] == [True, True, False], j
    print("ok /v1/models: every checkpoint, need_gb 24, on_disk")

    st, j = call("POST", "/v1/images/generations", {"model": "image-moss", "prompt": "a moss-covered stone", "seed": 3})
    assert st == 200 and j["model"] == "moss-a" and j["label_burned"] is True and j["stats"]["steps"] == 25 and j["stats"]["size"] == "512x640", j
    sent = seen()[-1]
    assert sent["sample_params"] == {"sample_method": "er_sde", "sample_steps": 25, "guidance": {"txt_cfg": 2.5}, "scheduler": "simple"}, sent
    assert sent["negative_prompt"] == "" and sent["lora"] == [] and sent["embed_image_metadata"] is False, sent
    a = args()
    for k, v in (("--diffusion-model", presets["moss-a"]["file"]), ("--llm", os.path.join(tmp, "llm.gguf")),
                 ("--tokenizer", os.path.join(tmp, "tokenizer.json")), ("--vae", os.path.join(tmp, "vae.safetensors")), ("--log-level", "warn")):
        assert a[a.index(k) + 1] == v, (k, a)
    assert "--t5xxl" not in a and "chroma_use_dit_mask=false" not in a, a
    im = Image.open(io.BytesIO(base64.b64decode(j["data"][0]["b64_json"])))
    assert im.text.get("AI-generated") == "true" and "MOSS" in im.text.get("Software", ""), im.text
    print("ok the route gives the default checkpoint with its own settings, sd-server gets --llm/--tokenizer/--vae, labelled")

    st, j = call("POST", "/v1/images/generations", {"model": "moss-b", "prompt": "a fern", "size": "512x512"})
    assert st == 200 and j["model"] == "moss-b" and j["stats"]["steps"] == 6 and j["stats"]["guidance_scale"] == 1.0, j
    assert args()[args().index("--diffusion-model") + 1] == presets["moss-b"]["file"], "sd-server restarted with the other checkpoint"
    assert seen()[-1]["sample_params"]["sample_method"] == "euler_a"
    st, j = call("GET", "/v1/models")
    assert [m["loaded"] for m in j["data"]] == [False, True, False], j
    print("ok another checkpoint restarts sd-server with it; /v1/models says which is loaded")

    st, j = call("POST", "/v1/images/generations", {"model": "moss-b", "prompt": "a fern", "steps": 9, "guidance_scale": 2})
    assert st == 200 and j["stats"]["steps"] == 9 and j["stats"]["guidance_scale"] == 2.0, j
    print("ok steps and guidance from the request win over the preset")

    for body, words in (({"prompt": "x", "mode": "fast"}, "one mode"), ({"prompt": "x", "label": False}, "cannot be turned off")):
        st, j = call("POST", "/v1/images/generations", body)
        assert st == 400 and words in j["error"]["message"], (body, j)
    st, j = call("POST", "/v1/images/generations", {"model": "moss-gone", "prompt": "x"})
    assert st == 503 and "missing" in j["error"]["message"] and "deploy/moss.sh" in j["error"]["message"], j
    print("ok refusals: mode fast, label off (400); a checkpoint not on the disk (503, in words)")
    print("all passed")
finally:
    ms.cs.stop()
