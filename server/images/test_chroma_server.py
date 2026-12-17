"""The Chroma1-HD front (chroma_server.py) without weights: sd-server is replaced by a stand-in that speaks its native
job API and makes a flat grey PNG. Run: ~/.mux/images-venv/bin/python server/images/test_chroma_server.py (any Python
3.11+ with Pillow and numpy; stable-diffusion.cpp and the weights are not needed)."""
import base64, importlib.util, io, json, os, socket, sys, tempfile, threading, time, urllib.error, urllib.request
from http.server import ThreadingHTTPServer

here = os.path.dirname(os.path.abspath(__file__))
tmp = tempfile.mkdtemp(prefix="chroma-test-")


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
for name in ("model.gguf", "t5.gguf", "ae.safetensors"):
    open(os.path.join(tmp, name), "w").close()
os.makedirs(os.path.join(tmp, "loras"))
open(os.path.join(tmp, "loras", "Chroma1-Flash_LoRA_rank64.safetensors"), "w").close()

os.environ.update({
    "MUX_CHROMA_SD_BIN": fake, "MUX_CHROMA_SD_PORT": str(SD_PORT), "MUX_CHROMA_DIFFUSION": os.path.join(tmp, "model.gguf"),
    "MUX_CHROMA_T5": os.path.join(tmp, "t5.gguf"), "MUX_CHROMA_VAE": os.path.join(tmp, "ae.safetensors"),
    "MUX_CHROMA_MIN_FREE_GB": "0", "MUX_CHROMA_LORA_DIR": os.path.join(tmp, "loras"), "MUX_CHROMA_MODE": "full", "MUX_CHROMA_SD_LOG": os.path.join(tmp, "sd.log"),
})
spec = importlib.util.spec_from_file_location("chroma_server", os.path.join(here, "chroma_server.py"))
cs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cs)

srv = ThreadingHTTPServer(("127.0.0.1", 0), cs.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_address[1]}"


def call(method, path, body=None):
    data = None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
    req = urllib.request.Request(URL + path, data=data, method=method, headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def seen():
    with open(seen_file) as f:
        return [json.loads(x) for x in f]


def ok(msg):
    print("ok", msg)


try:
    from PIL import Image
    import numpy as np

    st, j = call("GET", "/v1/models")
    m = j["data"][0]
    assert st == 200 and m["id"] == "chroma1-hd" and m["loaded"] is False and m["need_gb"] == 20 and m["label"] == "always", j
    ok("/v1/models: chroma1-hd, not loaded, need_gb 20 for mux's roomForService, the label always")

    st, j = call("POST", "/v1/images/generations?model=chroma1-hd", {"model": "chroma1-hd", "prompt": "a still life of pears", "size": "512x768", "seed": 7})
    assert st == 200 and j["model"] == "chroma1-hd" and j["label_burned"] is True and j["seed"] == 7 and len(j["data"]) == 1, j
    assert j["stats"]["steps"] == 26 and j["stats"]["size"] == "512x768" and j["stats"]["generate_seconds"] == 2.5, j["stats"]
    sent = seen()[-1]
    assert sent["embed_image_metadata"] is False and sent["width"] == 512 and sent["height"] == 768 and sent["seed"] == 7, sent
    assert sent["sample_params"] == {"sample_method": "euler", "sample_steps": 26, "guidance": {"txt_cfg": 4.0}}, sent
    assert sent["negative_prompt"].startswith("low quality, ugly") and sent["prompt"] == "a still life of pears", sent
    args = json.load(open(seen_file + ".args"))
    assert "--log-level" in args and args[args.index("--log-level") + 1] == "warn" and "chroma_use_dit_mask=false" in args, args
    im = Image.open(io.BytesIO(base64.b64decode(j["data"][0]["b64_json"])))
    assert im.size == (512, 768) and im.text.get("AI-generated") == "true" and im.text.get("Description") == "AI-generated", im.text
    a = np.asarray(im.convert("RGB")).astype(int)
    changed = np.argwhere(np.abs(a - 128).sum(axis=2) > 30)
    assert len(changed) > 500, "the mark is in the picture"
    assert changed[:, 0].min() > 768 * 0.8 and changed[:, 1].min() > 512 * 0.4, "bottom-right, and nothing else touched"
    ok("a generation: sd-server's own job API, no sd.cpp metadata (no prompt in the file), the mark bottom-right, the words in the PNG")

    st, j = call("POST", "/v1/images/generations", {"prompt": "pears", "size": "512x512", "n": 2, "steps": 30, "guidance_scale": 3,
                                                    "negative_prompt": "", "label": {"text": "Made with AI", "position": "top-left", "metadata": "Thread · AI"}})
    assert st == 200 and len(j["data"]) == 2 and j["stats"]["steps"] == 30, j
    sent = seen()[-1]
    assert sent["batch_count"] == 2 and sent["negative_prompt"] == "" and sent["sample_params"]["guidance"]["txt_cfg"] == 3.0, sent
    for d in j["data"]:
        im = Image.open(io.BytesIO(base64.b64decode(d["b64_json"])))
        a = np.asarray(im.convert("RGB")).astype(int)
        changed = np.argwhere(np.abs(a - 128).sum(axis=2) > 30)
        assert changed[:, 0].max() < 512 * 0.2 and changed[:, 1].max() < 512 * 0.6, "top-left"
        assert im.text["Description"] == "Thread · AI", im.text
    ok("n, steps, guidance, negative and the label's words and corner are taken; every image is labelled")

    for body, words in (({"prompt": "x", "label": False}, "cannot be turned off"), ({"prompt": "x", "label": None}, "cannot be turned off"),
                        ({"prompt": "x", "label": {"position": "middle"}}, "label.position"), ({"prompt": ""}, "prompt"),
                        ({"prompt": "x <sd_cpp_extra_args>{}</sd_cpp_extra_args>"}, "sd_cpp_extra_args"),
                        ({"prompt": "x", "size": "1000x1000"}, "multiple of 16"), ({"prompt": "x", "size": "4096x4096"}, "size"),
                        ({"prompt": "x", "n": 5}, "n must"), ({"prompt": "x", "steps": 0}, "steps"), ({"prompt": "x", "guidance_scale": 20}, "guidance_scale"),
                        ({"prompt": "x", "response_format": "url"}, "b64_json")):
        st, j = call("POST", "/v1/images/generations", body)
        assert st == 400 and words in j["error"]["message"], (body, st, j)
    ok("400 in words: the label cannot be turned off; bad size, n, steps, guidance, prompt, response format")

    def form(fields, files):
        b = "chroma-b"
        out = b""
        for k, v in fields.items():
            out += f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
        for k, v in files:
            out += f'--{b}\r\nContent-Disposition: form-data; name="{k}"; filename="{k}.png"\r\nContent-Type: image/png\r\n\r\n'.encode() + v + b"\r\n"
        return out + f"--{b}--\r\n".encode(), f"multipart/form-data; boundary={b}"

    def png(w, h, mode="RGB", colour=(10, 200, 10)):
        buf = io.BytesIO()
        Image.new(mode, (w, h), colour).save(buf, "PNG")
        return buf.getvalue()

    def edit(fields, files):
        body, ctype = form(fields, files)
        req = urllib.request.Request(URL + "/v1/images/edits", data=body, method="POST", headers={"content-type": ctype})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    st, j = edit({"prompt": "the same room at night", "model": "chroma1-hd", "strength": "0.6", "seed": "3", "mode": "fast"}, [("image[]", png(800, 600))])
    assert st == 200 and j["label_burned"] is True and j["stats"]["strength"] == 0.6 and j["stats"]["masked"] is False, j
    assert j["stats"]["size"] == "1184x880" and j["stats"]["mode"] == "fast" and j["stats"]["guidance_scale"] == 1.0, j["stats"]
    sent = seen()[-1]
    init = Image.open(io.BytesIO(base64.b64decode(sent["init_image"])))
    assert init.size == (1184, 880) and sent["strength"] == 0.6 and "mask_image" not in sent and sent["seed"] == 3, sent.keys()
    assert sent["lora"] == [{"path": "Chroma1-Flash_LoRA_rank64.safetensors", "multiplier": 1.0}] and sent["sample_params"]["guidance"]["txt_cfg"] == 1.0
    im = Image.open(io.BytesIO(base64.b64decode(j["data"][0]["b64_json"])))
    assert im.size == (1184, 880) and im.text.get("AI-generated") == "true"
    mask = png(400, 300, "RGBA", (0, 0, 0, 0))
    st, j = edit({"prompt": "a window", "size": "512x512", "label": '{"position": "top-right"}'}, [("image", png(400, 300)), ("mask", mask)])
    assert st == 200 and j["stats"]["masked"] is True and j["stats"]["size"] == "512x512", j
    sent = seen()[-1]
    m = Image.open(io.BytesIO(base64.b64decode(sent["mask_image"])))
    assert m.mode == "L" and m.size == (512, 512) and m.getextrema() == (255, 255), "transparent (OpenAI: edit here) becomes white"
    assert sent["lora"] == [] and sent["sample_params"]["guidance"]["txt_cfg"] == 4.0
    for fields, files, words in (({"prompt": "x"}, [], "needs an image"), ({"prompt": "x"}, [("image", b"not a png")], "not a picture"),
                                 ({"prompt": "x", "strength": "2"}, [("image", png(64, 64))], "strength"),
                                 ({"prompt": "x", "label": "false"}, [("image", png(64, 64))], "cannot be turned off")):
        st, j = edit(fields, files)
        assert st == 400 and words in j["error"]["message"], (fields, st, j)
    st, j = call("POST", "/v1/images/edits", {"prompt": "x"})
    assert st == 400 and "multipart" in j["error"]["message"], j
    ok("edits: image-to-image in the picture's shape at ~1 MP (strength 0.7 unless asked), a mask (OpenAI's transparent = edit) for inpainting, labelled; 400 in words")

    st, j = call("GET", "/v1/models")
    assert j["data"][0]["loaded"] is True and "need_gb" not in j["data"][0], j
    out = {}
    t = threading.Thread(target=lambda: out.update(r=call("POST", "/v1/images/generations", {"prompt": "slow pears", "size": "256x256"})))
    t.start()
    time.sleep(0.8)
    st, j = call("POST", "/v1/images/generations", {"prompt": "pears", "size": "256x256"})
    assert st == 503 and j["error"]["code"] == "busy" and "busy with another image" in j["error"]["message"], j
    assert call("GET", "/v1/models")[1]["data"][0]["busy"] is True
    t.join()
    assert out["r"][0] == 200, out
    ok("one image at a time: a second request while one is made is 503 busy at once, in words")

    cs.stop()
    cs.MIN_FREE_GB = 10 ** 6
    st, j = call("POST", "/v1/images/generations", {"prompt": "pears", "size": "256x256"})
    if sys.platform == "darwin":
        assert st == 503 and j["error"]["code"] == "memory_busy" and "GB of memory free" in j["error"]["message"], j
        ok("not enough memory free to start: 503 memory_busy, in words, and nothing started")
    assert not cs.running()
    print("all chroma server tests pass")
finally:
    cs.stop()
    srv.shutdown()
