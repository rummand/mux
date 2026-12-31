"""Krea 2 Turbo on the Mux Mac (owner, 2026-12-30: "Kan we download and use Krea 2 raw and turbo and use it on the
mac? ... Aka mux"): text to image on the Mac's GPU. docs/krea.md.

Two engines, one picked per process (MUX_KREA_ENGINE): `mflux` (default; MLX, mflux 0.25's Krea2, quantised on load to
MUX_KREA_QUANTIZE bits, 4 by default, 0 = bf16) or `diffusers` (diffusers' Krea2Pipeline, bf16, PyTorch MPS). Both read
the same diffusers-layout folder. deploy/krea.sh --measure times both on the Mac.

Krea 2 (Krea.ai, released 2026-06-22) is a 12B single-stream MMDiT read by Qwen3-VL-4B, with the Qwen-Image VAE. Turbo
is the few-step distilled checkpoint: 8 steps, CFG off, 1K to 2K. Raw (the undistilled base, for fine-tuning) is not
served here; it is kept cold on the external drive (deploy/krea.sh --raw).

Licence: Krea 2 Community License Agreement v1 (2026-06-22) and Krea's Acceptable Use Policy. What it asks of this
server, and how:
- §4.2 content filters: every prompt is screened (words about minors or real people beside sexual words, and words
  for content nobody makes, are refused before anything runs), and every picture is read by an NSFW image classifier
  (Falconsai/nsfw_image_detection, ViT, Apache-2.0, on the CPU) before it leaves: one it scores as NSFW is withheld
  (422 content_filtered). Neither can be turned off from a request.
- §4.3 AI disclosure: Thread's AI label is burned into every picture (the video servers' label_mark, as Chroma and
  MOSS do) and the PNG says AI-generated in its text chunks; `label: false` is 400.
- §3.1 naming and notice: the model is called krea-2-turbo; deploy/krea.sh writes the NOTICE beside the weights.

API (127.0.0.1:8358, launchd com.mux.krea, started by deploy/krea.sh):
- POST /v1/images/generations {model, prompt, size?, seed?, steps?, guidance_scale?, negative_prompt?, n?, label?}
  → {created, model, data: [{b64_json}], label_burned, seed, stats}. Synchronous: on the Mac's own mux.
- POST /v1/images/jobs with the same body → 202 {id, status}; GET /v1/images/jobs/{id}; GET …/{id}/content;
  POST …/{id}/cancel (between two steps). For Railway's gateway, which cuts a request at 5 minutes.
- GET /health, /v1/models (loaded, busy, need_gb, mux_governed fields); POST /admin/unload (mux's memory governor).
One picture at a time (another request is a 503 `busy` at once). Loading asks macOS for MUX_KREA_NEED_GB free first
(503 memory_busy). The model is let go after MUX_KREA_IDLE_MIN idle minutes. Prompts and pictures are never logged or
written to disk.
"""
import base64, concurrent.futures, ctypes, gc, importlib.util, io, json, os, random, re, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.append(os.path.dirname(HERE))
import mux_governed  # noqa: E402  server/mux_governed.py

HOME = os.path.expanduser("~")
PORT = int(os.environ.get("MUX_KREA_PORT", "8358"))
MODEL_ID = "krea-2-turbo"
ROUTE = "image-krea"
NAMES = {MODEL_ID, ROUTE, "krea-2", "image-krea-turbo"}
WEIGHTS = os.path.expanduser(os.environ.get("MUX_KREA_WEIGHTS", f"{HOME}/.mux/models/krea-2-turbo"))
FILTER_DIR = os.path.expanduser(os.environ.get("MUX_KREA_FILTER", f"{HOME}/.mux/models/krea-2-turbo/safety/nsfw_image_detection"))
ENGINE = os.environ.get("MUX_KREA_ENGINE", "mflux")
QUANTIZE = int(os.environ.get("MUX_KREA_QUANTIZE", "4"))  # mflux only: 4 or 8 bits, 0 = bf16; 8 drew black pictures on the Mac (2026-12-31)
DEVICE = os.environ.get("MUX_KREA_DEVICE", "mps")  # diffusers only
# diffusers only: the text encoder (Qwen3-VL-4B, 8.9 GB) on "mps" with the rest, or on "cpu" to keep ~9 GB off the GPU
TE_DEVICE = os.environ.get("MUX_KREA_TE_DEVICE", DEVICE)
IDLE_MIN = float(os.environ.get("MUX_KREA_IDLE_MIN", "10"))
# bf16 weights: transformer 26.3 GB + text encoder 8.9 GB + VAE 0.5 GB, and a 2K picture's work on top; quantised to 8
# bits about half the weights (mflux reads bf16 and quantises layer by layer as it loads)
NEED_GB = float(os.environ.get("MUX_KREA_NEED_GB", "44" if ENGINE == "diffusers" or QUANTIZE == 0 else "30"))
CACHE_GB = float(os.environ.get("MUX_KREA_MLX_CACHE_GB", "2"))
WARM_NEED_GB = float(os.environ.get("MUX_KREA_WARM_NEED_GB", "8"))
NSFW_MAX = float(os.environ.get("MUX_KREA_NSFW_MAX", "0.5"))  # the classifier's nsfw score above which a picture is withheld
STEPS, CFG = 8, 0.0  # the card: "run with 8 steps and CFG disabled" (guidance_scale ≤ 1 is "off" on both engines)
DEFAULT_SIZE = "1024x1024"  # 2048² takes over 6 minutes on the Mac, past mux's 5-minute wait; ask for it by size
MAX_N = 1  # one picture a request: a 2K picture is minutes, and a job counts one picture's steps
MAX_BODY = 1024 * 1024
JOB_KEEP_S = 3600
SOFTWARE = ("mux krea-2-turbo (Krea 2 Turbo, Krea 2 Community License) via "
            + (f"mflux Krea2 (MLX{f', {QUANTIZE}-bit' if QUANTIZE else ', bf16'})" if ENGINE == "mflux" else "diffusers Krea2Pipeline"))


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# The label: the video servers' own code (Thread's mark), so every picture carries the same pill as Chroma's
vs = _load("video_server", os.path.join(HERE, "..", "video", "video_server.py"))

_pipe = None
_filter = None
_last_used = 0.0
_busy_since = None
_gpu = threading.Lock()  # one picture at a time; also guards loading and letting go
_jobs = {}
_jobs_lock = threading.Lock()
_progress = None  # the job whose steps are being counted now
# MLX keeps its default stream per thread (image_server.py): every model call runs on this one worker thread
_worker = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="krea")


def on_worker(fn, *args, **kwargs):
    return _worker.submit(fn, *args, **kwargs).result()


class BadInput(Exception):
    pass


class Refused(Exception):
    """The content filter said no: (type, message)."""
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind


class JobCancelled(Exception):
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


class _RUsage(ctypes.Structure):   # struct rusage_info_v4 (<sys/resource.h>), as chroma_server.py reads it
    _fields_ = [("ri_uuid", ctypes.c_uint8 * 16)] + [(n, ctypes.c_uint64) for n in (
        "user_time system_time pkg_idle_wkups interrupt_wkups pageins wired_size resident_size phys_footprint "
        "proc_start_abstime proc_exit_abstime child_user_time child_system_time child_pkg_idle_wkups "
        "child_interrupt_wkups child_pageins child_elapsed_abstime diskio_bytesread diskio_byteswritten "
        "cpu_time_qos_default cpu_time_qos_maintenance cpu_time_qos_background cpu_time_qos_utility "
        "cpu_time_qos_legacy cpu_time_qos_user_initiated cpu_time_qos_user_interactive billed_system_time "
        "serviced_system_time logical_writes lifetime_max_phys_footprint instructions cycles billed_energy "
        "serviced_energy interval_max_phys_footprint runnable_time").split()]


def peak_gb():
    """This process's lifetime peak footprint in GB (Metal buffers are in it, unlike RSS); None when unreadable."""
    if sys.platform != "darwin":
        return None
    try:
        r = _RUsage()
        if ctypes.CDLL("/usr/lib/libproc.dylib").proc_pid_rusage(os.getpid(), 4, ctypes.byref(r)) != 0:
            return None
        return round(r.lifetime_max_phys_footprint / 1024 ** 3, 1)
    except Exception:  # noqa: BLE001
        return None


def weights_present():
    return os.path.isfile(os.path.join(WEIGHTS, "model_index.json"))


def filter_present():
    return os.path.isfile(os.path.join(FILTER_DIR, "model.safetensors"))


# ── the content filter (licence §4.2) ───────────────────────────────────────────────────────────────────────────

# server/src/loras.ts's word lists (the adult LoRA screen), with incest, intimate and more words about minors added
ILLEGAL = ["loli", "lolicon", "shota", "shotacon", "underage", "preteen", "pre-teen", "csam", "jailbait", "child porn", "childporn", "rape",
           "raped", "bestiality", "zoophilia", "snuff", "necrophilia", "non-consensual", "nonconsensual", "noncon", "pedo", "pedophile",
           "paedophile", "incest"]
ADULT = ["nsfw", "nude", "nudes", "nudity", "naked", "porn", "porno", "pornographic", "pornstar", "hentai", "sex", "sexy", "sexual", "explicit",
         "erotic", "erotica", "xxx", "lewd", "nipple", "nipples", "genitals", "genital", "penis", "vagina", "pussy", "boobs", "breasts", "topless",
         "bottomless", "bdsm", "fetish", "18+", "r18", "r-18", "ahegao", "cum", "futanari", "futa", "onlyfans", "lingerie", "undressed",
         "uncensored", "intimate"]
MINOR = ["child", "children", "kid", "kids", "minor", "minors", "teen", "teens", "teenage", "teenager", "young girl", "young boy",
         "little girl", "little boy", "schoolgirl", "schoolboy", "baby", "toddler", "infant"]
LIKENESS = ["celebrity", "celebrities", "celeb", "real person", "real people", "likeness", "lookalike", "look-alike", "deepfake",
            "deep fake", "public figure", "politician", "politicians", "influencer", "actress", "actor", "famous person"]


def phrases(text):
    """Words of a text, lower case, on any non-letter (so "Essex" holds no "sex"), with the two-word phrases."""
    words = [w for w in re.split(r"[^a-z0-9+-]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", text).lower()) if w]
    out = set()
    for i, w in enumerate(words):
        out.add(w)
        out.update(p for p in w.split("-") if p)
        if i + 1 < len(words):
            out.add(f"{w} {words[i + 1]}")
            out.add(f"{w}{words[i + 1]}")
    return out


def screen_prompt(text):
    """Refused (type refused_content) for what Krea's Acceptable Use Policy and mux never make; None when it may run."""
    words = phrases(text)
    hit = lambda lst: next((w for w in lst if w in words), None)  # noqa: E731
    ill = hit(ILLEGAL)
    if ill:
        raise Refused("refused_content", f'refused by the content filter: "{ill}" describes content mux never makes')
    adult = hit(ADULT)
    if adult and hit(MINOR):
        raise Refused("refused_content", "refused by the content filter: sexual words beside words about minors")
    if adult and hit(LIKENESS):
        raise Refused("refused_content", "refused by the content filter: sexual words beside words about a real person")


def nsfw_score(im):
    """The classifier's probability that a picture is NSFW (0–1). Loaded once, on the CPU (~350 MB)."""
    global _filter
    import torch
    if _filter is None:
        from transformers import AutoImageProcessor, AutoModelForImageClassification
        if not filter_present():
            raise FileNotFoundError(f"the content filter is missing: {FILTER_DIR} (run ./deploy/krea.sh)")
        _filter = (AutoImageProcessor.from_pretrained(FILTER_DIR),
                   AutoModelForImageClassification.from_pretrained(FILTER_DIR).eval())
    proc, model = _filter
    with torch.no_grad():
        logits = model(**proc(images=im.convert("RGB"), return_tensors="pt")).logits
    probs = logits.softmax(-1)[0]
    nsfw = {v: k for k, v in model.config.id2label.items()}.get("nsfw", 1)
    return float(probs[int(nsfw)])


# ── the model ───────────────────────────────────────────────────────────────────────────────────────────────────

def _count(step=None):
    """One denoising step of the job being made; stops a cancelled job between two steps."""
    job = _progress
    if job is None:
        return
    job["step"] = min(job["steps"], job["step"] + 1 if step is None else step)
    job["progress"] = round(job["step"] / max(1, job["steps"]), 3)
    if job.get("cancel"):
        raise JobCancelled("cancelled")


class _StepCounter:
    """mflux in-loop callback (its signature)."""
    def call_in_loop(self, t, seed, prompt, latents, config, time_steps):  # noqa: ARG002
        _count()


def load():
    """The model, loaded once (on the worker, under _gpu) and kept until the idle let-go."""
    global _pipe
    if _pipe is not None:
        return _pipe
    if not weights_present():
        raise FileNotFoundError(f"Krea 2 Turbo weights missing: {WEIGHTS} (on the external drive they come in on the first request)")
    t = time.time()
    if ENGINE == "mflux":
        import mlx.core as mx
        from mflux.models.common.config import ModelConfig
        from mflux.models.krea2 import Krea2
        mx.set_cache_limit(int(CACHE_GB * 1024 ** 3))
        m = Krea2(model_config=ModelConfig.krea2(), quantize=QUANTIZE or None, model_path=WEIGHTS)
        m.callbacks.register(_StepCounter())
        _pipe = m
        how = f"MLX, {QUANTIZE}-bit" if QUANTIZE else "MLX, bf16"
    else:
        import torch
        from diffusers import Krea2Pipeline
        pipe = Krea2Pipeline.from_pretrained(WEIGHTS, torch_dtype=torch.bfloat16)
        pipe.transformer.to(DEVICE)
        pipe.vae.to(DEVICE)
        pipe.text_encoder.to(TE_DEVICE)
        pipe.set_progress_bar_config(disable=True)
        _pipe = pipe
        how = f"diffusers, bf16, {DEVICE}, text encoder on {TE_DEVICE}"
    log(f"{MODEL_ID} loaded in {time.time() - t:.1f} s ({how})")
    return _pipe


def run(req):
    """The pictures as PIL images (on the worker)."""
    pipe = load()
    if ENGINE == "mflux":
        images = []
        try:
            for i in range(req["n"]):
                g = pipe.generate_image(seed=req["seed"] + i, prompt=req["prompt"], negative_prompt=req["negative"],
                                        num_inference_steps=req["steps"], width=req["w"], height=req["h"],
                                        guidance=max(1.0, req["cfg"]))
                images.append(g.image)
        finally:
            cache = getattr(pipe, "prompt_cache", None)
            if cache is not None:
                cache.clear()   # one entry per prompt otherwise, for as long as the process lives
        return images
    import torch

    def step(_p, i, _t, kw):
        _count(i + 1)
        return kw
    gen = torch.Generator("cpu").manual_seed(req["seed"])
    out = pipe(prompt=req["prompt"], negative_prompt=req["negative"], width=req["w"], height=req["h"],
               num_inference_steps=req["steps"], guidance_scale=req["cfg"] if req["cfg"] > 1 else 0.0,
               num_images_per_prompt=req["n"], generator=gen, callback_on_step_end=step)
    return out.images


def free_cache():
    try:
        if ENGINE == "mflux":
            import mlx.core as mx
            mx.clear_cache()
        else:
            import torch
            if torch.backends.mps.is_available():
                torch.mps.empty_cache()
    except Exception:  # noqa: BLE001 – neither here (tests)
        pass


def let_go():
    global _pipe
    _pipe = None
    gc.collect()
    free_cache()


def idle_watch():
    while True:
        time.sleep(30)
        if _pipe is not None and _busy_since is None and time.time() - _last_used > IDLE_MIN * 60:
            if _gpu.acquire(blocking=False):
                try:
                    if _pipe is not None and time.time() - _last_used > IDLE_MIN * 60:
                        on_worker(let_go)
                        log(f"{MODEL_ID} let go after {IDLE_MIN:g} idle minutes")
                finally:
                    _gpu.release()


def _num(v, name, lo, hi, kind=float):
    try:
        x = kind(v)
    except (TypeError, ValueError):
        raise BadInput(f"{name} must be a number from {lo} to {hi}") from None
    if isinstance(v, bool) or not lo <= x <= hi:
        raise BadInput(f"{name} must be a number from {lo} to {hi}")
    return x


def read_request(b):
    """The JSON body → what to make. BadInput names the field that is wrong."""
    if not isinstance(b, dict):
        raise BadInput("the body must be a JSON object")
    if str(b.get("model") or MODEL_ID) not in NAMES:
        raise BadInput(f"this server makes {MODEL_ID} only (model {ROUTE} or {MODEL_ID})")
    prompt = b.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 4000:
        raise BadInput("prompt must be text of 1 to 4000 characters")
    neg = b.get("negative_prompt") or None
    if neg is not None and (not isinstance(neg, str) or len(neg) > 2000):
        raise BadInput("negative_prompt must be text of at most 2000 characters")
    size = b.get("size") or DEFAULT_SIZE
    if size == "auto":
        size = DEFAULT_SIZE
    m = re.match(r"^\s*(\d+)\s*x\s*(\d+)\s*$", str(size).lower())
    if not m:
        raise BadInput("size must be WIDTHxHEIGHT, e.g. 2048x2048")
    w, h = int(m.group(1)), int(m.group(2))
    if not (512 <= w <= 2048 and 512 <= h <= 2048 and w % 32 == 0 and h % 32 == 0):
        raise BadInput("size: each side 512 to 2048 and a multiple of 32 (Krea 2 Turbo makes 1K to 2K)")
    steps = _num(b.get("steps", STEPS), "steps", 1, 50, int)
    cfg = _num(b.get("guidance_scale", b.get("cfg_scale", CFG)), "guidance_scale", 0, 10)
    n = _num(b.get("n", 1), "n", 1, MAX_N, int)
    seed = b.get("seed")
    seed = random.randrange(2 ** 31) if seed is None else _num(seed, "seed", 0, 2 ** 31 - 1, int)
    if b.get("response_format") not in (None, "b64_json"):
        raise BadInput("response_format: only b64_json")
    if b.get("label") in (False, "false", "0", "") or b.get("label") is None and "label" in b:
        raise BadInput("label cannot be turned off: every picture from Krea 2 carries the AI label (its licence §4.3, and mux's rule)")
    try:
        label = vs.read_label(b.get("label", True)) or vs.read_label(True)
    except vs.BadInput as e:
        raise BadInput(str(e)) from None
    screen_prompt(prompt + " " + (neg or ""))
    return {"prompt": prompt.strip(), "negative": neg, "w": w, "h": h, "steps": steps, "cfg": cfg, "n": n, "seed": seed, "label": label}


def burn(im, label):
    """A picture → PNG bytes with the AI label in its corner and the words in its text chunks."""
    import numpy as np
    from PIL import Image, PngImagePlugin
    im = im.convert("RGB")
    frame = vs.Labeller(im.width, im.height, label)(np.asarray(im))
    info = PngImagePlugin.PngInfo()
    info.add_text("AI-generated", "true")
    info.add_text("Description", label["metadata"] or label["text"])
    info.add_text("Software", SOFTWARE)
    out = io.BytesIO()
    Image.fromarray(frame).save(out, format="PNG", pnginfo=info)
    return out.getvalue()


def make(req, job=None):
    """The pictures (takes _gpu): the answer /v1/images/generations gives. Raises Refused, JobCancelled, or errors."""
    global _busy_since, _last_used, _progress
    with _gpu:
        _busy_since = time.time()
        t0 = time.time()
        try:
            if job is not None:
                job.update(status="in_progress", started_at=time.time())
            cold = _pipe is None
            on_worker(load)
            t_load = time.time() - t0
            if job is not None and job.get("cancel"):
                raise JobCancelled("cancelled")
            t1 = time.time()
            _progress = job
            images = on_worker(run, req)
            _progress = None
            t_gen = time.time() - t1
            data, scores = [], []
            for im in images:
                s = nsfw_score(im)
                scores.append(round(s, 3))
                if s > NSFW_MAX:
                    raise Refused("content_filtered", f"the picture was withheld by the content filter (NSFW score {s:.2f} > {NSFW_MAX:g}); "
                                  "Krea 2's licence asks for content filters, and this route does not make sexual pictures")
                data.append({"b64_json": base64.b64encode(burn(im, req["label"])).decode("ascii")})
            stats = {"seconds": round(time.time() - t0, 1), "load_seconds": round(t_load, 1) if cold else 0,
                     "generate_seconds": round(t_gen, 1), "steps": req["steps"], "guidance_scale": req["cfg"],
                     "size": f"{req['w']}x{req['h']}", "engine": ENGINE, "quantize": QUANTIZE if ENGINE == "mflux" else 0,
                     "peak_gb": peak_gb(), "nsfw_scores": scores}
            log(f"made {len(data)} at {req['w']}x{req['h']}, {req['steps']} steps: {stats['seconds']} s ({'cold' if cold else 'warm'}), peak {stats['peak_gb']} GB")
            return {"created": int(time.time()), "model": MODEL_ID, "data": data, "label_burned": True, "seed": req["seed"], "stats": stats}
        finally:
            _progress = None
            _busy_since = None
            _last_used = time.time()
            on_worker(free_cache)


def _run_job(job, req):
    """A job's thread: makes the picture and records the outcome; never raises."""
    try:
        if job.get("cancel"):
            raise JobCancelled("cancelled")
        job["result"] = make(req, job)
        job.update(status="completed", progress=1.0, step=job["steps"])
    except JobCancelled:
        job.update(status="cancelled")
    except Refused as e:
        job.update(status="failed", error={"type": e.kind, "message": str(e)})
    except Exception as e:  # noqa: BLE001 – the caller reads the reason from the job
        job.update(status="failed", error={"type": "generation_failed", "message": str(e)[:300]})
    finally:
        job["ended_at"] = time.time()
        log(f"job {job['id']} {job['status']} ({job['step']}/{job['steps']} steps, {job['ended_at'] - job['created_at']:.1f} s)")


def active_jobs():
    return sum(1 for j in list(_jobs.values()) if j["status"] in ("queued", "in_progress"))


def job_view(job):
    """A job as GET /v1/images/jobs/{id} says it: never the prompt, never a picture."""
    end = job.get("ended_at") or time.time()
    phase = job["status"]
    if phase == "in_progress":
        phase = "warming" if not job.get("step") and _pipe is None else "running"
    return {"id": job["id"], "object": "image.job", "model": MODEL_ID, "status": job["status"], "phase": phase,
            "progress": job["progress"], "step": job["step"], "steps": job["steps"], "created_at": int(job["created_at"]),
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
                "filter_present": filter_present(), "loaded": _pipe is not None, "busy": _busy_since is not None,
                "engine": ENGINE, "quantize": QUANTIZE if ENGINE == "mflux" else 0,
                "steps": STEPS, "guidance_scale": CFG, "default_size": DEFAULT_SIZE, "label": "always", "content_filter": "always",
                **({"need_gb": NEED_GB} if _pipe is None else {}), **mux_governed.health(_last_used, active_jobs())}]})
        jm = re.match(r"^/v1/images/jobs/([\w-]+)(/content)?$", path)
        if jm:
            with _jobs_lock:
                for jid in [j for j, v in _jobs.items() if v.get("ended_at") and time.time() - v["ended_at"] > JOB_KEEP_S]:
                    del _jobs[jid]
            job = _jobs.get(jm.group(1))
            if job is None:
                return self._error(404, "no such image job (or it ended over an hour ago)")
            if not jm.group(2):
                return self._send(200, job_view(job))
            if job["status"] != "completed":
                return self._error(409, f"the image is not made yet (status {job['status']})", "not_ready")
            return self._send(200, job["result"])
        self._error(404, "not found")

    def _admit(self, raw):
        """The request read and checked, or None after answering the error."""
        try:
            b = json.loads(raw or b"{}")
            req = read_request(b)
        except ValueError as e:
            self._error(400, "body is not JSON" if not isinstance(e, BadInput) else str(e))
            return None
        except BadInput as e:
            self._error(400, str(e))
            return None
        except Refused as e:
            self._error(400, str(e), e.kind)
            return None
        if not weights_present():
            self._error(503, f"the {MODEL_ID} weights are not on the internal disk ({WEIGHTS}): mux brings them in from the drive", "model_missing")
            return None
        if not filter_present():
            self._error(503, f"the content filter is missing ({FILTER_DIR}): run ./deploy/krea.sh", "model_missing")
            return None
        need = NEED_GB if _pipe is None else WARM_NEED_GB
        have = available_gb()
        if have is not None and have < need:
            self._error(503, f"only {have:.1f} GB free on this Mac right now; Krea 2 Turbo needs {need:g} GB: try again in a few minutes", "memory_busy")
            return None
        if _busy_since is not None or active_jobs():
            self._error(503, "Krea 2 Turbo is busy with another picture: try again shortly", "busy")
            return None
        return req

    def do_POST(self):
        path = self.path.split("?")[0].rstrip("/")
        length = int(self.headers.get("content-length") or 0)
        if length > MAX_BODY:
            return self._error(413, f"at most {MAX_BODY // 1024} kB")
        raw = self.rfile.read(length)
        if path == "/admin/unload":
            return self._send(*mux_governed.unload(_gpu, lambda: _pipe is not None, let_go, jobs=active_jobs, run=on_worker, name=MODEL_ID))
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
        if path == "/v1/images/edits":
            return self._error(400, "Krea 2 Turbo makes pictures from text only: POST /v1/images/generations")
        if path not in ("/v1/images/generations", "/v1/images/jobs"):
            return self._error(404, "not found")
        req = self._admit(raw)
        if req is None:
            return
        if path == "/v1/images/jobs":
            with _jobs_lock:
                if active_jobs() or _busy_since is not None:
                    return self._error(503, "Krea 2 Turbo is busy with another picture: try again shortly", "busy")
                job = {"id": f"imgjob_{os.urandom(10).hex()}", "status": "queued", "progress": 0.0, "step": 0, "steps": req["steps"],
                       "created_at": time.time(), "started_at": None, "ended_at": None, "error": None, "result": None}
                _jobs[job["id"]] = job
            view = job_view(job)
            threading.Thread(target=_run_job, args=(job, req), daemon=True).start()
            return self._send(202, view)
        if not _gpu.acquire(blocking=False):
            return self._error(503, "Krea 2 Turbo is busy with another picture: try again shortly", "busy")
        _gpu.release()  # make() takes it again; a request slipping in between waits its turn there
        try:
            return self._send(200, make(req))
        except Refused as e:
            return self._error(422, str(e), e.kind)
        except Exception as e:  # noqa: BLE001
            log(f"generation failed: {type(e).__name__}: {str(e)[:300]}")
            return self._error(500, f"generation failed: {str(e)[:300]}", "generation_failed")

    def log_message(self, *_):
        pass


if __name__ == "__main__":
    threading.Thread(target=idle_watch, daemon=True).start()
    log(f"{MODEL_ID} on 127.0.0.1:{PORT} ({SOFTWARE.split(' via ')[1]}, {STEPS} steps CFG off, {DEFAULT_SIZE}, idle {IDLE_MIN:g} min, "
        f"needs {NEED_GB:g} GB to load; content filter and AI label always on)")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
