"""Ideogram 4.6 Dev on the Mux Mac, for the owner only (docs/ideogram.md): images as async jobs.

Ideogram's 9.3B text-to-image and reference-editing model, known for readable text in pictures, in its fp8 build through
Ideogram's own code (github ideogram-oss/ideogram4.6, Apache-2.0; PyTorch on MPS). Weights: Ideogram Non-Commercial
Model Agreement. Offering it to third parties as a service needs Ideogram's written agreement, so mux serves it on an
opt-in route (image-ideogram) that only the owner's tenants name, and Thread runs it for its instance owner alone.

A picture takes about a minute warm and three and a half cold (loading is ~2½ min; peak 43 GB), so it only runs as a
job, as Qwen-Image does on the image server: POST /v1/images/jobs {model, prompt, size, seed, images: [base64 PNG/JPEG,
up to 4], magic_prompt} answers 202 {id, status: "queued"}; GET /v1/images/jobs/{id} says {status: queued |
in_progress | completed | failed | cancelled, progress 0–1, step, steps, seconds}; GET /v1/images/jobs/{id}/content
gives {created, model, data: [{b64_json}]}; POST /v1/images/jobs/{id}/cancel stops it between two steps. One job at a
time (a second is a 503 at once); a finished job is kept an hour. Prompts and pictures are never logged or written to
disk. Its own process (PyTorch, not MLX), so the image server's lock does not cover it: before loading it checks macOS
has MUX_IDEOGRAM_NEED_GB free, and it lets the model go after MUX_IDEOGRAM_IDLE_MIN idle minutes.

The steps are counted by a forward hook on the transformer (one pass a step; Ideogram's pipeline has no callback),
which also stops a cancelled job. The magic prompt, when asked for, runs locally from the LoRA in the weights folder;
Ideogram's hosted options (OpenRouter, Hive screening) are never used: nothing leaves the Mac. Thread screens prompts
and pictures and burns in the AI label.

Started by deploy/ideogram.sh as launchd agent com.mux.ideogram on 127.0.0.1:8320.
"""
import base64, gc, io, json, os, re, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import mux_governed  # noqa: E402  server/mux_governed.py: the /health fields and POST /admin/unload of mux's memory governor

PORT = int(os.environ.get("MUX_IDEOGRAM_PORT", "8320"))
MODEL_ID = os.environ.get("MUX_IDEOGRAM_MODEL", "ideogram-4.6-dev-fp8")
WEIGHTS = os.path.expanduser(os.environ.get("MUX_IDEOGRAM_WEIGHTS", "~/.mux/models/ideogram-4.6-dev-fp8"))
DEVICE = os.environ.get("MUX_IDEOGRAM_DEVICE", "mps")
IDLE_MIN = float(os.environ.get("MUX_IDEOGRAM_IDLE_MIN", "10"))
# Measured 43 GB peak footprint at 1024² on 2026-12-18, part of it the weights mapped from disk (macOS can take those
# back), so loading asks for 40 GB free; a loaded model only room for one picture's work
NEED_GB = float(os.environ.get("MUX_IDEOGRAM_NEED_GB", "40"))
WARM_NEED_GB = float(os.environ.get("MUX_IDEOGRAM_WARM_NEED_GB", "8"))
STEPS = 12  # Ideogram 4.6 dev ships one sampler preset, V4_6_TURBO_12
MAX_IMAGES = 4
MAX_BODY = 96 * 1024 * 1024
ROUTES = ("image-ideogram", "image-edit-ideogram", "ideogram-4.6-dev", MODEL_ID)
JOB_KEEP_S = 3600

_pipe = None
_magic = None
_last_used = 0.0
_busy_since = None
_gpu = threading.Lock()  # one picture at a time; also guards loading and letting go
_jobs = {}
_jobs_lock = threading.Lock()
_progress = None  # the job whose steps the forward hook counts now


class JobCancelled(Exception):
    pass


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


def weights_present():
    return os.path.isfile(os.path.join(WEIGHTS, "model_index.json"))


def _count_step(_module, _args, _output):
    """Forward hook on the transformer: one pass is one step. Stops a cancelled job between two steps."""
    job = _progress
    if job is None:
        return
    job["step"] = min(job["steps"], job["step"] + 1)
    job["progress"] = round(job["step"] / max(1, job["steps"]), 3)
    if job.get("cancel"):
        raise JobCancelled("cancelled")


def load():
    """The pipeline, loaded once (under _gpu) and kept until the idle let-go."""
    global _pipe
    if _pipe is not None:
        return _pipe
    if not weights_present():
        raise FileNotFoundError(f"Ideogram 4.6 weights missing: {WEIGHTS}")
    import torch
    from ideogram4 import Ideogram4_6Pipeline, Ideogram4_6PipelineConfig
    t = time.time()
    config = Ideogram4_6PipelineConfig()
    config.weights_repo = WEIGHTS
    _pipe = Ideogram4_6Pipeline.from_pretrained(config=config, device=DEVICE, dtype=torch.bfloat16)
    _pipe.conditional_transformer.register_forward_hook(_count_step)
    print(f"{MODEL_ID} loaded in {time.time() - t:.1f} s", file=sys.stderr, flush=True)
    return _pipe


def magic_prompt():
    """Ideogram's magic prompt, from the LoRA in the weights folder, on the pipeline's own text encoder (local)."""
    global _magic
    if _magic is None:
        from ideogram4 import Qwen3VlLoraMagicPrompt, resolve_lora_dir
        _magic = Qwen3VlLoraMagicPrompt.from_pipeline(load(), resolve_lora_dir(WEIGHTS), seed=0)
    return _magic


def let_go():
    global _pipe, _magic
    _pipe = None
    _magic = None
    gc.collect()
    try:
        import torch
        if torch.backends.mps.is_available():
            torch.mps.empty_cache()
    except Exception:  # noqa: BLE001 – no torch here (tests)
        pass


def idle_watch():
    while True:
        time.sleep(30)
        if _pipe is not None and _busy_since is None and time.time() - _last_used > IDLE_MIN * 60:
            if _gpu.acquire(blocking=False):
                try:
                    if _pipe is not None and time.time() - _last_used > IDLE_MIN * 60:
                        let_go()
                        print(f"{MODEL_ID} let go after {IDLE_MIN:g} idle minutes", file=sys.stderr, flush=True)
                finally:
                    _gpu.release()


def dims(size):
    """'WxH' → (w, h), each side a multiple of 16 within the model's sizes; None (an edit keeps its first picture's size)."""
    if size in (None, "", "auto"):
        return None
    m = re.match(r"^\s*(\d+)\s*x\s*(\d+)\s*$", str(size).lower())
    if not m:
        raise ValueError("size must be WIDTHxHEIGHT, e.g. 1024x1024")
    w, h = (max(256, min(4096, int(v) - int(v) % 16)) for v in m.groups())
    if w * h > 4096 * 4096 or max(w, h) > 6 * min(w, h):
        raise ValueError(f"{w}x{h} is outside the sizes Ideogram 4.6 makes (at most 16 megapixels, 6:1)")
    return w, h


def aspect_of(w, h):
    from math import gcd
    g = gcd(w, h)
    return f"{w // g}:{h // g}"


def make(job, prompt, size, seed, pictures, expand):
    """The picture, on the GPU lock; PNG bytes as base64."""
    global _busy_since, _last_used, _progress
    from PIL import Image
    refs = [Image.open(io.BytesIO(p)).convert("RGB") for p in pictures]
    wh = dims(size)
    if wh is None and not refs:
        wh = (1024, 1024)
    with _gpu:
        _busy_since = time.time()
        try:
            # in progress from the load on (~2½ min cold): step 0 of 12 reads as "loading" to a caller
            with _jobs_lock:
                job.update(status="in_progress", started_at=time.time())
            pipe = load()
            if job.get("cancel"):
                raise JobCancelled("cancelled")
            text = prompt
            if expand:
                text = magic_prompt().expand(prompt, aspect_ratio=aspect_of(*wh) if wh else "1:1", reference_images=refs)
            _progress = job
            images = pipe(text, reference_images=[refs], width=wh[0] if wh else None, height=wh[1] if wh else None,
                          num_steps=STEPS, seed=seed if seed is not None else int.from_bytes(os.urandom(4), "big") >> 1,
                          raise_on_caption_issues=False)
            png = io.BytesIO()
            images[0].save(png, format="PNG")
            return [{"b64_json": base64.b64encode(png.getvalue()).decode("ascii")}]
        finally:
            _progress = None
            _busy_since = None
            _last_used = time.time()
            try:
                import torch
                if torch.backends.mps.is_available():
                    torch.mps.empty_cache()
            except Exception:  # noqa: BLE001
                pass


def _run_job(job, prompt, size, seed, pictures, expand):
    """A job's thread: makes the picture and records the outcome; never raises."""
    try:
        if job.get("cancel"):
            raise JobCancelled("cancelled")
        job["data"] = make(job, prompt, size, seed, pictures, expand)
        job.update(status="completed", progress=1.0, step=job["steps"])
    except JobCancelled:
        job.update(status="cancelled")
    except Exception as e:  # noqa: BLE001 – the caller reads the reason from the job
        job.update(status="failed", error={"type": "generation_failed", "message": str(e)[:300]})
    finally:
        job["ended_at"] = time.time()
        print(f"job {job['id']} {job['status']} ({len(pictures)} images, {job['step']}/{job['steps']} steps, "
              f"{job['ended_at'] - job['created_at']:.1f} s)", file=sys.stderr, flush=True)


def _forget_old_jobs():
    with _jobs_lock:
        for jid in [j for j, v in _jobs.items() if v.get("ended_at") and time.time() - v["ended_at"] > JOB_KEEP_S]:
            del _jobs[jid]


def active_jobs():
    """Jobs accepted and not ended: mux's memory governor never unloads while there is one."""
    return sum(1 for j in list(_jobs.values()) if j["status"] in ("queued", "in_progress"))


def job_phase(job):
    """queued, warming (the model is being loaded: nothing to show yet), running, or the job's end status."""
    if job["status"] == "in_progress":
        return "warming" if not job.get("step") and _pipe is None else "running"
    return job["status"]


def job_view(job):
    """A job as GET /v1/images/jobs/{id} says it: never the prompt, never a picture."""
    end = job.get("ended_at") or time.time()
    return {"id": job["id"], "object": "image.job", "model": job["model"], "status": job["status"], "phase": job_phase(job), "progress": job["progress"],
            "step": job["step"], "steps": job["steps"], "created_at": int(job["created_at"]),
            "seconds": round(end - (job.get("started_at") or end), 1), **({"error": job["error"]} if job.get("error") else {})}


class Handler(BaseHTTPRequestHandler):
    def _send(self, status, obj):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status, message, kind=None):
        self._send(status, {"error": {"message": message, "type": kind or ("invalid_request_error" if status < 500 else "server_error")}})

    def do_GET(self):
        path = self.path.split("?")[0].rstrip("/")
        if path in ("", "/health", "/v1/models"):
            return self._send(200, {"object": "list", "data": [{
                "id": MODEL_ID, "object": "model", "kind": "image", "weights_present": weights_present(),
                "loaded": _pipe is not None, "busy": _busy_since is not None, "steps": STEPS,
                **({"need_gb": NEED_GB} if _pipe is None else {}), **mux_governed.health(_last_used, active_jobs())}]})
        jm = re.match(r"^/v1/images/jobs/([\w-]+)(/content)?$", path)
        if jm:
            _forget_old_jobs()
            job = _jobs.get(jm.group(1))
            if job is None:
                return self._error(404, "no such image job (or it ended over an hour ago)")
            if not jm.group(2):
                return self._send(200, job_view(job))
            if job["status"] != "completed":
                return self._error(409, f"the image is not made yet (status {job['status']})", "not_ready")
            return self._send(200, {"created": int(job["ended_at"]), "model": job["model"], "data": job["data"]})
        self._error(404, "not found")

    def do_POST(self):
        path = self.path.split("?")[0].rstrip("/")
        length = int(self.headers.get("content-length") or 0)
        if length > MAX_BODY:
            return self._error(413, f"at most {MAX_BODY // 1024 // 1024} MB")
        raw = self.rfile.read(length)
        if path == "/admin/unload":  # mux's memory governor: let the model go now, never mid-picture (server/mux_governed.py)
            return self._send(*mux_governed.unload(_gpu, lambda: _pipe is not None, let_go, jobs=active_jobs, name=MODEL_ID))
        cm = re.match(r"^/v1/images/jobs/([\w-]+)/cancel$", path)
        if cm:
            job = _jobs.get(cm.group(1))
            if job is None:
                return self._error(404, "no such image job (or it ended over an hour ago)")
            if job["status"] in ("queued", "in_progress"):
                job["cancel"] = True
                if job["status"] == "queued":
                    job["status"] = "cancelled"
            return self._send(200, job_view(job))
        if path == "/v1/images/jobs":
            return self._create_job(raw)
        if path in ("/v1/images/generations", "/v1/images/edits"):
            return self._error(400, "Ideogram 4.6 runs as an async job only: POST /v1/images/jobs")
        self._error(404, "not found")

    def _create_job(self, raw):
        try:
            b = json.loads(raw or b"{}")
        except ValueError:
            return self._error(400, "body is not JSON")
        if not isinstance(b, dict):
            return self._error(400, "the body must be a JSON object")
        if str(b.get("model") or MODEL_ID) not in ROUTES:
            return self._error(400, f"this server makes {MODEL_ID} only (model image-ideogram or image-edit-ideogram)")
        prompt = str(b.get("prompt") or "").strip()
        if not prompt:
            return self._error(400, "prompt is required")
        pics = b.get("images") or []
        if not isinstance(pics, list) or len(pics) > MAX_IMAGES or not all(isinstance(x, str) for x in pics):
            return self._error(400, f"images must be a list of up to {MAX_IMAGES} base64 pictures")
        try:
            dims(b.get("size"))
            pictures = []
            for x in pics:
                data = base64.b64decode(x.split(",", 1)[1] if x.startswith("data:") else x, validate=False)
                if not data:
                    raise ValueError("an image is empty")
                pictures.append(data)
        except ValueError as e:
            return self._error(400, str(e)[:200])
        if not weights_present():
            return self._error(503, f"the {MODEL_ID} weights are not on this Mac ({WEIGHTS})", "model_missing")
        need = NEED_GB if _pipe is None else WARM_NEED_GB
        have = available_gb()
        if have is not None and have < need:
            return self._error(503, f"only {have:.1f} GB free on this Mac right now; Ideogram 4.6 needs {need:g} GB: try again in a few minutes")
        with _jobs_lock:
            if _busy_since is not None or any(j["status"] in ("queued", "in_progress") for j in _jobs.values()):
                return self._error(503, "Ideogram 4.6 is busy with another picture: try again in a few minutes")
            seed = int(b["seed"]) if str(b.get("seed", "")).strip().isdigit() else None
            job = {"id": f"imgjob_{os.urandom(10).hex()}", "status": "queued", "progress": 0.0, "step": 0, "steps": STEPS,
                   "model": MODEL_ID, "created_at": time.time(), "started_at": None, "ended_at": None, "error": None, "data": None}
            _jobs[job["id"]] = job
        view = job_view(job)  # as queued: the thread may start before the answer goes out
        threading.Thread(target=_run_job, args=(job, prompt, b.get("size"), seed, pictures, b.get("magic_prompt") is True), daemon=True).start()
        return self._send(202, view)

    def log_message(self, *_):
        pass


if __name__ == "__main__":
    threading.Thread(target=idle_watch, daemon=True).start()
    if "--warm" in sys.argv:  # deploy/ideogram.sh: load once, then exit
        with _gpu:
            load()
        sys.exit(0)
    print(f"{MODEL_ID} on 127.0.0.1:{PORT} ({DEVICE}, {STEPS} steps, idle {IDLE_MIN:g} min, needs {NEED_GB:g} GB to load)", file=sys.stderr, flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
