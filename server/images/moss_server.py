"""MOSS Image checkpoints for mux (owner, 2026-12-26: Dirty-Moss from Civitai, "Yes set it up"): OpenAI's POST
/v1/images/generations and /v1/images/edits in front of stable-diffusion.cpp, with the AI label burned in.

MOSS Image (OpenMOSS, Apache-2.0) is a 5B diffusion transformer read by Qwen3.5 9B as its text encoder, with the
FLUX.2 VAE. Civitai's fine-tunes of it (Dirty-Moss, Juggernaut Moss, Juggernaut Moss Turbo) are whole checkpoints that
share that encoder, tokenizer and VAE, so one front serves them all: the request's `model` picks the checkpoint, and
sd-server is restarted with it when it changes (the encoder is read again, ~10-20 s).

Everything else is chroma_server.py's, unchanged: one image at a time (503 `busy` in words), sd-server started only
with MUX_MOSS_MIN_FREE_GB free (503 `memory_busy`) and stopped after idle minutes, the AI label always burned in
(`label: false` is 400), no prompt in a log or a file, GET /v1/models with `need_gb` while not loaded, POST
/admin/unload for mux's memory governor. On 127.0.0.1:8346 (launchd com.mux.moss), sd-server on :8347, its own sd.cpp
build (~/.mux/sdcpp-moss: MOSS needs a newer one than Chroma's). docs/moss.md.
"""
import json, os, subprocess, sys, time, urllib.error

HOME = os.path.expanduser("~")
HERE = os.path.dirname(os.path.abspath(__file__))
M = os.environ.get("MUX_MOSS_MODELS_DIR", f"{HOME}/.mux/models")
SHARED = os.environ.get("MUX_MOSS_SHARED", f"{M}/moss-image-sdcpp")
LLM = os.environ.get("MUX_MOSS_LLM", f"{SHARED}/Qwen3.5-9B-Q8_0.gguf")
TOKENIZER = os.environ.get("MUX_MOSS_TOKENIZER", f"{SHARED}/tokenizer/tokenizer.json")
VAE = os.environ.get("MUX_MOSS_VAE", f"{SHARED}/vae/flux2-vae.safetensors")

# Each checkpoint with its creator's recommended settings (Civitai model pages, read 2026-12-26). shift is sd.cpp's
# default for MOSS (5), which is what the creators use.
PRESETS = {
    "dirty-moss-v3": {"file": f"{M}/dirty-moss-v3/Dirty-MossV3.safetensors", "steps": 25, "cfg": 2.5,
                      "sampler": "er_sde", "scheduler": "simple", "default_size": "1152x1440",
                      "about": "Sateluco's Dirty-Moss V3 (photographic realism)"},
    "juggernaut-moss-v1": {"file": f"{M}/juggernaut-moss-v1/juggernaut_moss_v1_bf16.safetensors", "steps": 30, "cfg": 3.0,
                           "sampler": "euler", "scheduler": "simple", "default_size": "1024x1024",
                           "about": "KandooAI's Juggernaut Moss V1 (photography, cinematic)"},
    "juggernaut-moss-turbo-v1": {"file": f"{M}/juggernaut-moss-turbo-v1/juggernaut_moss_turbo_v1_bf16.safetensors", "steps": 6, "cfg": 1.0,
                                 "sampler": "euler_a", "scheduler": "simple", "default_size": "1024x1024",
                                 "about": "KandooAI's Juggernaut Moss Turbo V1 beta (DMD2, 6 steps at CFG 1)"},
}
if os.environ.get("MUX_MOSS_PRESETS"):   # a JSON object of the same shape replaces the list (tests)
    PRESETS = json.loads(os.environ["MUX_MOSS_PRESETS"])
DEFAULT = os.environ.get("MUX_MOSS_DEFAULT", next(iter(PRESETS)))
ROUTE = "image-moss"

# chroma_server.py reads these when it is loaded: its port, sd.cpp, logs and memory, set for MOSS
for k, v in {"MUX_CHROMA_PORT": os.environ.get("MUX_MOSS_PORT", "8346"), "MUX_CHROMA_SD_PORT": os.environ.get("MUX_MOSS_SD_PORT", "8347"),
             "MUX_CHROMA_SD_BIN": os.environ.get("MUX_MOSS_SD_BIN", f"{HOME}/.mux/sdcpp-moss/sd-server"),
             "MUX_CHROMA_SD_LOG": os.environ.get("MUX_MOSS_SD_LOG", f"{HOME}/.mux/logs/moss-sdcpp.log"),
             "MUX_CHROMA_MODEL": DEFAULT, "MUX_CHROMA_MODE": "full", "MUX_CHROMA_NEGATIVE": "",
             "MUX_CHROMA_IDLE_MIN": os.environ.get("MUX_MOSS_IDLE_MIN", "10"),
             "MUX_CHROMA_MIN_FREE_GB": os.environ.get("MUX_MOSS_MIN_FREE_GB", "28"),
             "MUX_CHROMA_NEED_GB": os.environ.get("MUX_MOSS_NEED_GB", "24"),
             "MUX_CHROMA_LORA_DIR": os.environ.get("MUX_MOSS_LORA_DIR", f"{SHARED}/loras"),
             "MUX_CHROMA_FAST_LORA": "-"}.items():
    os.environ[k] = v
sys.path.insert(0, HERE)
import chroma_server as cs  # noqa: E402

cs.SOFTWARE = "mux MOSS Image (OpenMOSS MOSS-Image, Apache-2.0; Civitai fine-tunes) via stable-diffusion.cpp"
cs.NAMES = set(PRESETS) | {ROUTE}
_loaded = None   # the checkpoint sd-server runs now


def start():
    """sd-server with the checkpoint cs.MODEL names (restarted if another is loaded), or an error. Called holding _gpu."""
    global _loaded
    p = PRESETS[cs.MODEL]
    if cs.running() and _loaded == cs.MODEL:
        return None
    for f in (cs.SD_BIN, p["file"], LLM, TOKENIZER, VAE):
        if not os.path.exists(f):
            return f"missing {f}: run ./deploy/moss.sh (a checkpoint on the external drive comes in on its first request)"
    if cs.running():   # another checkpoint: let it go (stop() logs the name, so it says the one going)
        want, cs.MODEL = cs.MODEL, _loaded
        cs.stop()
        cs.MODEL = want
    have = cs.available_gb()
    if cs.MIN_FREE_GB and have is not None and have < cs.MIN_FREE_GB:
        return f"only {have:.0f} GB of memory free on this Mac right now; {cs.MODEL} needs {cs.MIN_FREE_GB:g} GB: try again in a few minutes"
    os.makedirs(cs.LORA_DIR, exist_ok=True)
    t = time.time()
    # --log-level warn: sd-server's info lines would carry the prompt, and prompts are not logged
    cs._proc = subprocess.Popen([cs.SD_BIN, "--listen-ip", "127.0.0.1", "--listen-port", str(cs.SD_PORT), "--log-level", "warn",
                                 "--diffusion-model", p["file"], "--llm", LLM, "--tokenizer", TOKENIZER, "--vae", VAE,
                                 "--flash-attn", "auto", "--lora-model-dir", cs.LORA_DIR,
                                 "--no-media-view", "--max-pending-jobs", "2", "--completed-ttl-seconds", "120"],
                                stdout=cs.LOG, stderr=cs.LOG, cwd=os.path.dirname(cs.SD_BIN))
    while time.time() - t < cs.LOAD_TIMEOUT_S:
        if cs._proc.poll() is not None:
            cs._proc = None
            return f"sd-server stopped while starting {cs.MODEL} (see {HOME}/.mux/logs/moss-sdcpp.log)"
        try:
            st = cs.sd("/sdcpp/v1/models/status", timeout=3)
            if str(st.get("state") or st.get("status") or "configured").lower() in ("configured", "ready", "loaded"):
                _loaded = cs.MODEL
                cs.log(f"sd-server up for {cs.MODEL} in {time.time() - t:.0f} s")
                return None
        except (urllib.error.URLError, OSError, ValueError):
            pass
        time.sleep(1)
    cs.stop()
    return f"sd-server did not start in {cs.LOAD_TIMEOUT_S} s"


def pick(b):
    """The checkpoint a request asks for: a preset's id, or the route (and anything else) → the default."""
    m = b.get("model") if isinstance(b, dict) else None
    return m if m in PRESETS else DEFAULT


def _with_defaults(b, model):
    if not isinstance(b, dict):
        return b
    p = PRESETS[model]
    if b.get("mode") not in (None, "full"):
        raise cs.BadInput("mode: MOSS checkpoints have one mode; for speed ask juggernaut-moss-turbo-v1")
    b = {**b, "mode": "full"}
    b.setdefault("steps", p["steps"])
    if "guidance_scale" not in b and "cfg_scale" not in b:
        b["guidance_scale"] = p["cfg"]
    if not b.get("size") or b.get("size") == "auto":
        b["size"] = p["default_size"]
    return b


_read_request = cs.read_request


def read_request(b):
    """chroma_server's, with the checkpoint's own settings as defaults (its read_edit calls this one too)."""
    model = pick(b)
    req = _read_request(_with_defaults(b, model))
    req["model"] = model
    return req


_native = cs.native


def native(req):
    body = _native(req)
    p = PRESETS[req["model"]]
    body["sample_params"]["sample_method"] = p["sampler"]
    body["sample_params"]["scheduler"] = p["scheduler"]
    body["lora"] = []
    return body


_generate = cs.generate


def generate(req):
    cs.MODEL = req["model"]   # under _gpu: one request at a time, so the name the messages and the answer carry is its
    try:
        return _generate(req)
    finally:
        cs.MODEL = _loaded or DEFAULT   # what the idle stop and the busy message name between requests


class Handler(cs.Handler):
    def do_GET(self):
        if self.path.split("?")[0].rstrip("/") in ("/health", "/v1/models"):
            running = cs.running()
            return self._send(200, {"object": "list", "data": [
                {"id": mid, "object": "model", "loaded": running and _loaded == mid, "busy": cs._busy_since is not None,
                 "steps": p["steps"], "guidance_scale": p["cfg"], "sampler": p["sampler"], "label": "always",
                 "on_disk": os.path.exists(p["file"]), **({} if running else {"need_gb": cs.NEED_GB}),
                 **cs.mux_governed.health(cs._last_used)} for mid, p in PRESETS.items()]})
        self._error(404, "not found")


cs.start, cs.read_request, cs.native, cs.generate = start, read_request, native, generate

if __name__ == "__main__":
    import threading
    from http.server import ThreadingHTTPServer
    threading.Thread(target=cs.idle_watch, daemon=True).start()
    cs.log(f"MOSS Image via stable-diffusion.cpp on 127.0.0.1:{cs.PORT} (sd-server :{cs.SD_PORT}; {', '.join(PRESETS)}; "
           f"needs {cs.MIN_FREE_GB:g} GB free; AI label always burned in)")
    ThreadingHTTPServer(("127.0.0.1", cs.PORT), Handler).serve_forever()
