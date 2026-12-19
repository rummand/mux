"""Chroma1-HD for mux: OpenAI's POST /v1/images/generations and /v1/images/edits (image-to-image, optionally masked) in
front of stable-diffusion.cpp, with the AI label burned in.

The owner (2026-12-17): "Download and install Chroma1-HD" — lodestones' 8.9B text-to-image model (FLUX.1-schnell
derived, trained without content filtering, Apache-2.0), the open model for adult and mature photoreal images. mflux
has no Chroma; stable-diffusion.cpp does (Metal, GGUF), so this front runs its sd-server and speaks OpenAI's image API.

On 127.0.0.1:8328 (launchd com.mux.chroma) it starts sd-server (127.0.0.1:8329) with Chroma1-HD Q8_0, T5-XXL Q8_0
and the FLUX.1 VAE on the first request — only with MUX_CHROMA_MIN_FREE_GB free, else a 503 that says why — makes one
image at a time (a second request while one is being made is a 503 at once, in words), and stops sd-server after
MUX_CHROMA_IDLE_MIN idle minutes so its memory goes back. GET /v1/models says `loaded`, and `need_gb` while it is not,
so mux's roomForService lets idle chat models go first.

**The AI label is always burned in.** Every image this server returns carries Thread's mark (the pill, spark and
words of src/identity/aiLabel.ts, drawn by server/video/video_server.py's label_mark) in a corner, and the words in
the PNG's text chunks (`AI-generated`, `Description`, `Software`); the answer says `label_burned: true`. A request may
change the words or the corner (`label: {text, position, metadata}`) but cannot turn it off (`label: false` is 400).
sd.cpp's own metadata (which would carry the prompt) is turned off.

Prompts and images are never logged or written to disk. Route `image-adult`, model `chroma1-hd`: opt-in only (a
tenant must list `+image-adult` or `+chroma1-hd` in `allowed`), not open to Thread yet. docs/chroma.md.
"""
import base64, ctypes, importlib.util, io, json, os, random, subprocess, sys, threading, time, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import mux_governed  # noqa: E402  server/mux_governed.py: the /health fields and POST /admin/unload of mux's memory governor

HOME = os.path.expanduser("~")
HERE = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get("MUX_CHROMA_PORT", "8328"))
SD_PORT = int(os.environ.get("MUX_CHROMA_SD_PORT", "8329"))
SD_BIN = os.environ.get("MUX_CHROMA_SD_BIN", f"{HOME}/.mux/sdcpp/sd-server")
DIR = os.environ.get("MUX_CHROMA_DIR", f"{HOME}/.mux/models/chroma1-hd-sdcpp")
DIFFUSION = os.environ.get("MUX_CHROMA_DIFFUSION", f"{DIR}/Chroma1-HD-Q8_0.gguf")
T5 = os.environ.get("MUX_CHROMA_T5", f"{DIR}/t5-v1_1-xxl-encoder-Q8_0.gguf")
VAE = os.environ.get("MUX_CHROMA_VAE", f"{DIR}/ae.safetensors")
MODEL = os.environ.get("MUX_CHROMA_MODEL", "chroma1-hd")
STEPS = int(os.environ.get("MUX_CHROMA_STEPS", "26"))
CFG = float(os.environ.get("MUX_CHROMA_CFG", "4.0"))
SAMPLER = os.environ.get("MUX_CHROMA_SAMPLER", "euler")
SCHEDULER = os.environ.get("MUX_CHROMA_SCHEDULER", "")             # "" = sd.cpp's default for the model
# Fast: darian23's Chroma1-Flash LoRA (rank 64, the difference between Chroma1-Flash and Chroma1-HD, Apache-2.0) on
# the same weights, at CFG 1 (one pass a step instead of two) and few steps. docs/chroma.md has the comparison.
LORA_DIR = os.environ.get("MUX_CHROMA_LORA_DIR", f"{DIR}/loras")
FAST_LORA = os.environ.get("MUX_CHROMA_FAST_LORA", "Chroma1-Flash_LoRA_rank64.safetensors")
FAST_STEPS = int(os.environ.get("MUX_CHROMA_FAST_STEPS", "8"))
FAST_SAMPLER = os.environ.get("MUX_CHROMA_FAST_SAMPLER", "ipndm")
FAST_SCHEDULER = os.environ.get("MUX_CHROMA_FAST_SCHEDULER", "beta")
DEFAULT_MODE = os.environ.get("MUX_CHROMA_MODE", "fast")
NEGATIVE = os.environ.get("MUX_CHROMA_NEGATIVE", "low quality, ugly, unfinished, out of focus, deformed, disfigure, blurry, "
                          "smudged, restricted palette, flat colors")   # the model card's
IDLE_MIN = float(os.environ.get("MUX_CHROMA_IDLE_MIN", "10"))
MIN_FREE_GB = float(os.environ.get("MUX_CHROMA_MIN_FREE_GB", "24"))   # to start sd-server; docs/chroma.md has the peak
NEED_GB = float(os.environ.get("MUX_CHROMA_NEED_GB", "20"))           # what mux makes room for while it is not loaded
LOAD_TIMEOUT_S = 600
JOB_TIMEOUT_S = float(os.environ.get("MUX_CHROMA_JOB_TIMEOUT_S", "1800"))
MAX_BODY = 48 * 1024 * 1024   # an edit carries a picture (and a mask)
MAX_JSON = 1024 * 1024
MAX_N = 4
NAMES = {MODEL, "image-adult"}
SOFTWARE = "mux chroma1-hd (lodestones/Chroma1-HD, Apache-2.0) via stable-diffusion.cpp"


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# The label: the video servers' own code (Thread's mark), so a picture and a video carry the same pill
vs = _load("video_server", os.path.join(HERE, "..", "video", "video_server.py"))

_proc = None            # sd-server, while it runs
_last_used = 0.0
_busy_since = None      # when the image being made now started
_gpu = threading.Lock()  # one image at a time; also guards starting and stopping
LOG = open(os.environ.get("MUX_CHROMA_SD_LOG", f"{HOME}/.mux/logs/chroma-sdcpp.log"), "ab", buffering=0)


class BadInput(Exception):
    pass


def log(msg):
    print(msg, file=sys.stderr, flush=True)


# ── memory ──────────────────────────────────────────────────────────────────────────────────────────────────────

def available_gb():
    """What macOS could hand out now (free, inactive, purgeable, speculative pages); None where it cannot be read."""
    if sys.platform != "darwin":
        return None
    try:
        out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=5).stdout
        page = int(out.split("page size of ")[1].split()[0])
        pages = {k.strip(): int(v.strip().rstrip(".")) for k, v in (ln.split(":", 1) for ln in out.splitlines()[1:] if ":" in ln)}
        return sum(pages.get(k, 0) for k in ("Pages free", "Pages inactive", "Pages purgeable", "Pages speculative")) * page / 1024**3
    except Exception:  # noqa: BLE001
        return None


class _RUsage(ctypes.Structure):   # struct rusage_info_v4 (<sys/resource.h>), as camera_server.py reads it
    _fields_ = [("ri_uuid", ctypes.c_uint8 * 16)] + [(n, ctypes.c_uint64) for n in (
        "user_time system_time pkg_idle_wkups interrupt_wkups pageins wired_size resident_size phys_footprint "
        "proc_start_abstime proc_exit_abstime child_user_time child_system_time child_pkg_idle_wkups "
        "child_interrupt_wkups child_pageins child_elapsed_abstime diskio_bytesread diskio_byteswritten "
        "cpu_time_qos_default cpu_time_qos_maintenance cpu_time_qos_background cpu_time_qos_utility "
        "cpu_time_qos_legacy cpu_time_qos_user_initiated cpu_time_qos_user_interactive billed_system_time "
        "serviced_system_time logical_writes lifetime_max_phys_footprint instructions cycles billed_energy "
        "serviced_energy interval_max_phys_footprint runnable_time").split()]


def peak_gb():
    """sd-server's lifetime peak footprint in GB (Metal buffers are in it, unlike RSS); None when it cannot be read."""
    if sys.platform != "darwin" or not running():
        return None
    try:
        r = _RUsage()
        if ctypes.CDLL("/usr/lib/libproc.dylib").proc_pid_rusage(_proc.pid, 4, ctypes.byref(r)) != 0:
            return None
        return round(r.lifetime_max_phys_footprint / 1024 ** 3, 1)
    except Exception:  # noqa: BLE001
        return None


# ── sd-server ───────────────────────────────────────────────────────────────────────────────────────────────────

def sd(path, body=None, timeout=10):
    req = urllib.request.Request(f"http://127.0.0.1:{SD_PORT}{path}", data=None if body is None else json.dumps(body).encode(),
                                 method="GET" if body is None else "POST", headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def running():
    return _proc is not None and _proc.poll() is None


def start():
    """sd-server with Chroma1-HD configured, or an error to give the caller. Called holding _gpu."""
    global _proc
    if running():
        return None
    for f in (SD_BIN, DIFFUSION, T5, VAE):
        if not os.path.exists(f):
            return f"missing {f}: run ./deploy/chroma.sh"
    have = available_gb()
    if MIN_FREE_GB and have is not None and have < MIN_FREE_GB:
        return f"only {have:.0f} GB of memory free on this Mac right now; {MODEL} needs {MIN_FREE_GB:g} GB: try again in a few minutes"
    t = time.time()
    # --log-level warn: sd-server's info lines would carry the prompt, and prompts are not logged
    _proc = subprocess.Popen([SD_BIN, "--listen-ip", "127.0.0.1", "--listen-port", str(SD_PORT), "--log-level", "warn",
                              "--diffusion-model", DIFFUSION, "--t5xxl", T5, "--vae", VAE,
                              "--model-args", "chroma_use_dit_mask=false", "--flash-attn", "auto", "--lora-model-dir", LORA_DIR,
                              "--no-media-view", "--max-pending-jobs", "2", "--completed-ttl-seconds", "120"],
                             stdout=LOG, stderr=LOG, cwd=os.path.dirname(SD_BIN))
    while time.time() - t < LOAD_TIMEOUT_S:
        if _proc.poll() is not None:
            _proc = None
            return f"sd-server stopped while starting {MODEL} (see {HOME}/.mux/logs/chroma-sdcpp.log)"
        try:
            st = sd("/sdcpp/v1/models/status", timeout=3)
            if str(st.get("state") or st.get("status") or "configured").lower() in ("configured", "ready", "loaded"):
                log(f"sd-server up for {MODEL} in {time.time() - t:.0f} s")
                return None
        except (urllib.error.URLError, OSError, ValueError):
            pass
        time.sleep(1)
    stop()
    return f"sd-server did not start in {LOAD_TIMEOUT_S} s"


def stop():
    global _proc
    if _proc is not None:
        _proc.terminate()
        try:
            _proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            _proc.kill()
        _proc = None
        log(f"let go of {MODEL}")


def idle_watch():
    while True:
        time.sleep(30)
        if running() and time.time() - _last_used > IDLE_MIN * 60 and _gpu.acquire(blocking=False):
            try:
                if running() and time.time() - _last_used > IDLE_MIN * 60:
                    stop()
            finally:
                _gpu.release()


# ── the request ─────────────────────────────────────────────────────────────────────────────────────────────────

def _int(v, name, lo, hi):
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise BadInput(f"{name} must be a whole number from {lo} to {hi}")
    try:
        n = int(v)
    except ValueError:
        raise BadInput(f"{name} must be a whole number from {lo} to {hi}") from None
    if n != float(v) or not lo <= n <= hi:
        raise BadInput(f"{name} must be a whole number from {lo} to {hi}")
    return n


def read_request(b):
    """The JSON body → what to make. BadInput names the field that is wrong."""
    if not isinstance(b, dict):
        raise BadInput("the body must be a JSON object")
    prompt = b.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 4000:
        raise BadInput("prompt must be text of 1 to 4000 characters")
    if "<sd_cpp_extra_args>" in prompt:
        raise BadInput("prompt may not carry sd_cpp_extra_args")
    neg = b.get("negative_prompt", NEGATIVE)
    if not isinstance(neg, str) or len(neg) > 2000:
        raise BadInput("negative_prompt must be text of at most 2000 characters")
    size = b.get("size") or "1024x1024"
    if size == "auto":
        size = "1024x1024"
    try:
        w, h = (int(x) for x in str(size).lower().split("x"))
    except ValueError:
        raise BadInput("size must be WIDTHxHEIGHT, e.g. 1024x1024") from None
    if not (256 <= w <= 2048 and 256 <= h <= 2048 and w % 16 == 0 and h % 16 == 0 and w * h <= 2048 * 1536):
        raise BadInput("size: each side 256 to 2048 and a multiple of 16, at most ~3 MP")
    n = _int(b.get("n", 1), "n", 1, MAX_N)
    mode = b.get("mode", DEFAULT_MODE)
    if mode not in ("full", "fast"):
        raise BadInput("mode must be full (Chroma1-HD as released, CFG, ~26 steps) or fast (the Flash LoRA, CFG 1, ~8 steps)")
    if mode == "fast" and not os.path.exists(os.path.join(LORA_DIR, FAST_LORA)):
        raise BadInput(f"mode fast needs {FAST_LORA} in {LORA_DIR}: run ./deploy/chroma.sh")
    steps = _int(b.get("steps", FAST_STEPS if mode == "fast" else STEPS), "steps", 1, 60)
    seed = b.get("seed")
    seed = random.randrange(2 ** 31) if seed is None else _int(seed, "seed", 0, 2 ** 31 - 1)
    cfg = 1.0 if mode == "fast" else b.get("guidance_scale", b.get("cfg_scale", CFG))   # Flash: exactly 1, one pass a step
    if isinstance(cfg, str):
        try:
            cfg = float(cfg)
        except ValueError:
            raise BadInput("guidance_scale must be a number from 1 to 10") from None
    if isinstance(cfg, bool) or not isinstance(cfg, (int, float)) or not 1.0 <= cfg <= 10.0:
        raise BadInput("guidance_scale must be a number from 1 to 10")
    if b.get("response_format") not in (None, "b64_json"):
        raise BadInput("response_format: only b64_json")
    if b.get("output_format") not in (None, "png"):
        raise BadInput("output_format: only png")
    if b.get("label") in (False, "false", "0", "") or b.get("label") is None and "label" in b:
        raise BadInput("label cannot be turned off: every image from this model carries the AI label")
    lab = b.get("label", True)
    if isinstance(lab, str):   # a multipart field: "true" or the label as JSON
        try:
            lab = True if lab == "true" else json.loads(lab)
        except ValueError:
            raise BadInput("label must be true or a JSON object {text?, position?, metadata?}") from None
    try:
        label = vs.read_label(lab)
    except vs.BadInput as e:
        raise BadInput(str(e)) from None
    return {"prompt": prompt.strip(), "negative": neg, "w": w, "h": h, "n": n, "steps": steps, "seed": seed, "cfg": float(cfg), "label": label, "mode": mode}


def form_fields(raw, content_type):
    """A multipart/form-data body → ({name: text}, {name: [bytes, …]}): text fields and files (image, image[], mask)."""
    from email.parser import BytesParser
    from email.policy import HTTP
    if "multipart/form-data" not in (content_type or ""):
        raise BadInput("an edit is multipart/form-data: prompt, image (or image[]), and optionally mask, size, strength")
    msg = BytesParser(policy=HTTP).parsebytes(b"Content-Type: " + content_type.encode() + b"\r\n\r\n" + raw)
    if not msg.is_multipart():
        raise BadInput("the multipart body could not be read")
    fields, files = {}, {}
    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if not name:
            continue
        data = part.get_payload(decode=True) or b""
        if part.get_filename() is not None or name in ("image", "image[]", "mask"):
            files.setdefault(name.rstrip("[]"), []).append(data)
        else:
            fields[name] = data.decode("utf-8", "replace")
    return fields, files


def read_edit(fields, files):
    """An edit: Chroma1-HD redraws the first image (image-to-image, `strength` of it re-imagined; with a mask, only the
    mask's white). The output takes the image's shape at about 1 MP unless `size` says otherwise."""
    from PIL import Image
    imgs = files.get("image") or []
    if not imgs:
        raise BadInput("an edit needs an image (field image or image[])")
    try:
        im = Image.open(io.BytesIO(imgs[0]))
        im.load()
    except Exception:  # noqa: BLE001
        raise BadInput("image is not a picture this server can read (PNG, JPEG or WebP)") from None
    if not fields.get("size") or fields["size"] == "auto":
        k = (1024 * 1024 / (im.width * im.height)) ** 0.5
        fields["size"] = f"{max(256, min(2048, round(im.width * k / 16) * 16))}x{max(256, min(2048, round(im.height * k / 16) * 16))}"
    req = read_request(fields)
    strength = fields.get("strength", "0.7")
    try:
        strength = float(strength)
    except ValueError:
        strength = -1
    if not 0.05 <= strength <= 1.0:
        raise BadInput("strength must be a number from 0.05 to 1 (how much of the image is redrawn)")
    if im.mode in ("RGBA", "LA", "P"):
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bg.paste(im.convert("RGBA"), mask=im.convert("RGBA").split()[3])
        im = bg
    req["init"] = _png_b64(im.convert("RGB").resize((req["w"], req["h"]), Image.LANCZOS))
    req["strength"] = strength
    if files.get("mask"):
        try:
            m = Image.open(io.BytesIO(files["mask"][0]))
            m.load()
        except Exception:  # noqa: BLE001
            raise BadInput("mask is not a picture this server can read") from None
        # OpenAI's masks are transparent where to edit; a grey mask is white where to edit (sd.cpp's way)
        g = m.split()[3].point(lambda v: 255 - v) if m.mode == "RGBA" else m.convert("L")
        req["mask"] = _png_b64(g.resize((req["w"], req["h"]), Image.NEAREST))
    return req


def _png_b64(im):
    out = io.BytesIO()
    im.save(out, format="PNG")
    return base64.b64encode(out.getvalue()).decode()


def native(req):
    """The request in sd-server's own schema (POST /sdcpp/v1/img_gen)."""
    fast = req["mode"] == "fast"
    sample = {"sample_method": FAST_SAMPLER if fast else SAMPLER, "sample_steps": req["steps"], "guidance": {"txt_cfg": req["cfg"]}}
    scheduler = FAST_SCHEDULER if fast else SCHEDULER
    if scheduler:
        sample["scheduler"] = scheduler
    return {"prompt": req["prompt"], "negative_prompt": req["negative"], "width": req["w"], "height": req["h"],
            "seed": req["seed"], "batch_count": req["n"], "embed_image_metadata": False, "preview": "none",
            "output_format": "png", "output_compression": 100, "sample_params": sample,
            "lora": [{"path": FAST_LORA, "multiplier": 1.0}] if fast else [],
            **({"init_image": req["init"], "strength": req["strength"]} if req.get("init") else {}),
            **({"mask_image": req["mask"]} if req.get("mask") else {})}


def burn(png, label):
    """One PNG → the same picture with the AI label in its corner and the words in its text chunks."""
    import numpy as np
    from PIL import Image, PngImagePlugin
    im = Image.open(io.BytesIO(png)).convert("RGB")
    frame = vs.Labeller(im.width, im.height, label)(np.asarray(im))
    info = PngImagePlugin.PngInfo()
    words = label["metadata"] or label["text"]
    info.add_text("AI-generated", "true")
    info.add_text("Description", words)
    info.add_text("Software", SOFTWARE)
    out = io.BytesIO()
    Image.fromarray(frame).save(out, format="PNG", pnginfo=info)
    return out.getvalue()


def generate(req):
    """Make the images (holding _gpu): (status, body)."""
    global _last_used
    err = start()
    if err:
        return 503, {"error": {"message": err, "type": "server_error", "code": "memory_busy" if "memory" in err else "unavailable"}}
    t = time.time()
    _last_used = t
    job = sd("/sdcpp/v1/img_gen", native(req), timeout=30)
    jid = job.get("id")
    if not jid:
        return 502, {"error": {"message": f"sd-server did not take the job: {str(job)[:200]}", "type": "server_error"}}
    st = job
    while time.time() - t < JOB_TIMEOUT_S:
        time.sleep(1)
        st = sd(f"/sdcpp/v1/jobs/{jid}", timeout=10)
        if st.get("status") in ("completed", "failed", "cancelled"):
            break
    else:
        try:
            sd(f"/sdcpp/v1/jobs/{jid}/cancel", {}, timeout=10)
        except (urllib.error.URLError, OSError, ValueError):
            pass
        return 504, {"error": {"message": f"{MODEL} did not finish in {JOB_TIMEOUT_S:.0f} s", "type": "server_error"}}
    _last_used = time.time()
    if st.get("status") != "completed":
        e = st.get("error") or {}
        return 500, {"error": {"message": f"{MODEL}: {e.get('message') or st.get('status')}", "type": "server_error"}}
    images = (st.get("result") or {}).get("images") or []
    if len(images) != req["n"]:
        return 500, {"error": {"message": f"{MODEL} made {len(images)} of {req['n']} images", "type": "server_error"}}
    data = [{"b64_json": base64.b64encode(burn(base64.b64decode(i["b64_json"]), req["label"])).decode()} for i in images]
    took = (st.get("completed") or 0) - (st.get("started") or 0)
    return 200, {"created": int(time.time()), "model": MODEL, "data": data, "label_burned": True, "seed": req["seed"],
                 "stats": {"seconds": round(time.time() - t, 1), "generate_seconds": round(took / 1000, 1) if took > 0 else None,
                           "mode": req["mode"], "steps": req["steps"], "guidance_scale": req["cfg"], "size": f"{req['w']}x{req['h']}", "peak_gb": peak_gb(),
                           **({"strength": req["strength"], "masked": bool(req.get("mask"))} if req.get("init") else {})}}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):  # quiet: prompts are not logged
        pass

    def _send(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _error(self, status, message, code=None):
        self._send(status, {"error": {"message": message, "type": "invalid_request_error" if status < 500 else "server_error", **({"code": code} if code else {})}})

    def do_GET(self):
        if self.path.split("?")[0].rstrip("/") in ("/health", "/v1/models"):
            loaded = running()
            return self._send(200, {"object": "list", "data": [{"id": MODEL, "object": "model", "loaded": loaded, "busy": _busy_since is not None,
                                                                 "mode": DEFAULT_MODE, "steps": STEPS, "fast_steps": FAST_STEPS, "guidance_scale": CFG, "label": "always",
                                                                 **({} if loaded else {"need_gb": NEED_GB}), **mux_governed.health(_last_used)}]})
        self._error(404, "not found")

    def do_POST(self):
        global _busy_since
        path = self.path.split("?")[0].rstrip("/")
        length = int(self.headers.get("content-length") or 0)
        if length > MAX_BODY:
            return self._error(413, f"at most {MAX_BODY // 1024} KB")
        raw = self.rfile.read(length)
        if path == "/admin/unload":  # mux's memory governor: stop sd-server now, never mid-image (server/mux_governed.py)
            return self._send(*mux_governed.unload(_gpu, running, stop, name=MODEL))
        if not (path.endswith("/images/generations") or path.endswith("/images/edits")):
            return self._error(404, "POST /v1/images/generations or /v1/images/edits")
        try:
            if path.endswith("/images/edits"):
                req = read_edit(*form_fields(raw, self.headers.get("content-type")))
            elif length > MAX_JSON:
                return self._error(413, f"at most {MAX_JSON // 1024} KB")
            else:
                req = read_request(json.loads(raw or b"{}"))
        except ValueError:
            return self._error(400, "the body must be JSON")
        except BadInput as e:
            return self._error(400, str(e))
        if not _gpu.acquire(blocking=False):
            since = time.time() - (_busy_since or time.time())
            return self._error(503, f"{MODEL} is busy with another image (started {since:.0f} s ago; one image takes a few minutes): try again shortly", "busy")
        _busy_since = time.time()
        try:
            status, body = generate(req)
            self._send(status, body)
        except (urllib.error.URLError, OSError, ValueError) as e:
            self._error(502, f"sd-server: {e}")
        finally:
            _busy_since = None
            _gpu.release()


if __name__ == "__main__":
    threading.Thread(target=idle_watch, daemon=True).start()
    log(f"{MODEL} via stable-diffusion.cpp on 127.0.0.1:{PORT} (sd-server :{SD_PORT}, {STEPS} steps, CFG {CFG:g}, "
        f"idle {IDLE_MIN:g} min, needs {MIN_FREE_GB:g} GB free; AI label always burned in)")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
