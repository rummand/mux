"""Images for mux: OpenAI's POST /v1/images/generations and /v1/images/edits in front of mflux (MLX, open source).

Runs in ~/.mux/images-venv (python3.12 -m venv ~/.mux/images-venv && ~/.mux/images-venv/bin/pip install mflux).
The model is FLUX.2 [klein] 4B (Black Forest Labs, Apache-2.0): text to image, and editing from one or more input
images, in 4 steps. Text to image runs mflux's Flux2Klein, edits its Flux2KleinEdit (0.24's edit pipeline needs an input
image), one of them in memory at a time. Weights come from Hugging Face into HF_HUB_CACHE (deploy/images.sh points it at ~/.mux/models/hf and
fetches them first). The model loads on the first request and is let go after MUX_IMAGE_IDLE_MIN idle minutes, so
its ~9 GB (8-bit) go back to the chat models. MLX's buffer cache is capped (MUX_IMAGES_CACHE_GB, 2) and emptied after
every request: uncapped, it grew to 71 GB (2026-11-17). One image at a time: the GPU does one well, not two at half speed.
Started by deploy/images.sh as launchd agent com.mux.images on 127.0.0.1:8312. Images are never written to disk.

A second, stronger model for identity edits (Thread's try-on: a person and garments into one picture), on the same
server so that only one model is ever in memory, under the same lock, cache cap and idle let-go: MUX_IMAGE_HQ_MODEL
(the name it answers as, e.g. flux3-image-klein-q8), MUX_IMAGE_HQ_BASE_MODEL (its mflux architecture,
flux3-image-klein), MUX_IMAGE_HQ_MODEL_PATH (its pre-quantised weights, deploy/image-edit-hq.sh), MUX_IMAGE_HQ_STEPS
(16, the distilled checkpoint's own). A request whose `model` is that name, `image-edit-hq` or `image-hq` gets it;
every other request gets the fast model, as before. docs/image-edit.md has the measurements and the licence.

A third, Qwen-Image-2.1 (Qwen, 7.1B, Qwen Research License: research and evaluation only; docs/qwen-image.md), for
text to image and edits from up to 10 references, on the same terms (one model in memory, the same lock, cache cap and
idle let-go): MUX_IMAGE_QWEN_MODEL (the name it answers as, e.g. qwen-image-2.1-q8), MUX_IMAGE_QWEN_MODEL_PATH (its
pre-quantised weights, deploy/qwen-image.sh), MUX_IMAGE_QWEN_STEPS (40, the model's own). A request whose `model` is
that name, `image-qwen`, `image-edit-qwen` or `qwen-image-2.1` gets it. mflux's edit pipeline does both: with no image
it is text to image, so one pipeline serves both routes and a switch between them reloads nothing.

Qwen-Image-2.1 takes 6–8 minutes an image on this Mac, past a gateway's 5-minute request limit, so it also runs as an
async job (Qwen only): POST /v1/images/jobs {model, prompt, size, seed, steps, images: [base64 PNG/JPEG, up to 10]}
answers 202 {id, status: "queued"}; GET /v1/images/jobs/{id} says {status: queued | in_progress | completed | failed |
cancelled, progress 0–1, step, steps, seconds}; GET /v1/images/jobs/{id}/content gives {created, model, data:
[{b64_json}]} once completed; POST /v1/images/jobs/{id}/cancel stops it between two steps. One job at a time, behind the
same lock as every other image (a second is a 503 at once); a finished job is kept an hour, then forgotten. Prompts and
pictures are never logged.

A fourth, FLUX.2 [klein] 9B (Black Forest Labs, distilled, 4 steps; FLUX Non-Commercial License v2.1: allowed, we are
research; docs/lora-training.md), for LoRAs trained on the klein Base 9B, on the same terms (one model in memory, the
same lock, cache cap and idle let-go): MUX_IMAGE_9B_MODEL (the name it answers as, e.g. flux2-klein-9b-q8),
MUX_IMAGE_9B_MODEL_PATH (mflux-community's pre-quantised 8-bit weights, deploy/lora-training.sh --setup-base),
MUX_IMAGE_9B_STEPS (4). A request whose `model` is that name, `image-9b` or `image-edit-9b` gets it.

A fifth, FLUX.2 [klein] Base 4B (Black Forest Labs, Apache-2.0; the undistilled model mux's LoRA trainer trains on,
docs/lora-training.md), text to image only, so that a LoRA trained on it can be drawn on the model it was trained on:
more steps and real CFG (a second pass a step with an empty negative prompt). On the same terms (one model in memory,
the same lock, cache cap and idle let-go): MUX_IMAGE_BASE4B_MODEL (the name it answers as, flux2-klein-base-4b),
MUX_IMAGE_BASE4B_MODEL_PATH (mflux-community's bf16 weights, the trainer's own copy: deploy/lora-training.sh
--setup-base), MUX_IMAGE_BASE4B_STEPS (50) and MUX_IMAGE_BASE4B_GUIDANCE (4): mflux's own default steps for the Base and
the trainer's Base samples (BFL judges a Base LoRA at ~50 steps, CFG ~4). A request may set `guidance` (or
`guidance_scale`), 1–10, on this model only. It takes the same flux2 LoRAs as the fast 4B (the same layers). A request
whose `model` is that name or `image-base` gets it; an edit on it is refused (no images: the distilled models edit).

A pre-quantised local copy instead of the Hugging Face cache: MUX_IMAGE_MODEL_PATH (a directory of mflux weights, e.g.
~/.mux/models/flux2-klein-4b-mflux-q4, 4.6 GB, from deploy/images.sh --q4), MUX_IMAGE_BASE_MODEL the architecture it
is (flux2-klein-4b), MUX_IMAGE_MODEL the name it answers as (flux2-klein-4b-q4). Its quantisation is in the weights.
"""
import base64, concurrent.futures, email.parser, email.policy, gc, io, json, os, random, re, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import mux_governed  # noqa: E402  server/mux_governed.py: the /health fields and POST /admin/unload of mux's memory governor

PORT = int(os.environ.get("MUX_IMAGES_PORT", "8312"))
MODEL = os.environ.get("MUX_IMAGE_MODEL", "flux2-klein-4b")
BASE_MODEL = os.environ.get("MUX_IMAGE_BASE_MODEL", MODEL)
MODEL_PATH = os.path.expanduser(os.environ.get("MUX_IMAGE_MODEL_PATH", "")) or None
QUANTIZE = None if MODEL_PATH else (int(os.environ.get("MUX_IMAGE_QUANTIZE", "8")) or None)
STEPS = int(os.environ.get("MUX_IMAGE_STEPS", "4"))
IDLE_MIN = float(os.environ.get("MUX_IMAGE_IDLE_MIN", "10"))
MAX_SIDE = 2048
MAX_N = 4
MAX_BODY = 48 * 1024 * 1024
# Free memory a request needs before it starts (MUX_IMAGES_MIN_FREE_GB; 0 turns the check off). mux's memory budget does
# not count this server: on 2026-11-17, with the video and measure models loading beside the chat models, an edit ran at
# 32 s a step instead of 3 and the next request had the process killed by macOS (the caller saw "fetch failed"). Now a
# request that would not fit is refused at once with a 503 that says why, and the process lives.
MIN_FREE_GB = float(os.environ.get("MUX_IMAGES_MIN_FREE_GB", "6"))
# MLX's buffer cache. MLX keeps every freed GPU buffer for reuse, by default up to its memory limit (~78 GB on this
# 96 GB Mac). Sizes, input-image counts and the edit/text-to-image switch each make buffers of other shapes, which the
# next request cannot reuse, so the cache only grew: on 2026-11-17 the server reached 67–71 GB with ~5 GB of model in
# it and pushed macOS 43 GB into swap. Now the cache is capped (MUX_IMAGES_CACHE_GB) and emptied after every request and
# whenever a pipeline is let go.
CACHE_GB = float(os.environ.get("MUX_IMAGES_CACHE_GB", "2"))

# The second model (none unless MUX_IMAGE_HQ_MODEL is set). FLUX 3 Image Klein's distilled checkpoint runs 16 steps.
HQ_MODEL = os.environ.get("MUX_IMAGE_HQ_MODEL", "").strip()
HQ_BASE_MODEL = os.environ.get("MUX_IMAGE_HQ_BASE_MODEL", "flux3-image-klein")
HQ_MODEL_PATH = os.path.expanduser(os.environ.get("MUX_IMAGE_HQ_MODEL_PATH", "")) or None
HQ_STEPS = int(os.environ.get("MUX_IMAGE_HQ_STEPS", "16"))
HQ_NAMES = {"image-edit-hq", "image-hq"} | ({HQ_MODEL} if HQ_MODEL else set())
# Free memory the second model needs before it loads (its peak while it works, measured in docs/image-edit.md);
# once it is in memory, MIN_FREE_GB as for the fast one.
HQ_MIN_FREE_GB = float(os.environ.get("MUX_IMAGE_HQ_MIN_FREE_GB", "24"))
# Every input image after the first (the garments of a try-on; the first is the person or the picture being edited) is
# made at most this many megapixels for the second model: each image is tokens the transformer attends over at every
# step, so three 1024x1024 garments made a try-on 4x slower (310 s against 77 s, 8 steps, the same look; docs/image-edit.md).
HQ_REF_MP = float(os.environ.get("MUX_IMAGE_HQ_REF_MP", "0.26"))
# At most this many input images are used (FLUX 3 Image Klein takes up to 10; klein 4B is given the same).
MAX_IMAGES = 10

# The third model (none unless MUX_IMAGE_QWEN_MODEL is set): Qwen-Image-2.1, 40 steps, no guidance (its defaults).
QWEN_MODEL = os.environ.get("MUX_IMAGE_QWEN_MODEL", "").strip()
QWEN_BASE_MODEL = os.environ.get("MUX_IMAGE_QWEN_BASE_MODEL", "qwen-image-2.1")
QWEN_MODEL_PATH = os.path.expanduser(os.environ.get("MUX_IMAGE_QWEN_MODEL_PATH", "")) or None
QWEN_STEPS = int(os.environ.get("MUX_IMAGE_QWEN_STEPS", "40"))
# Fast mode (deploy/must-haves.sh, docs/qwen-image.md): lightx2v's Qwen-Image-2.1 Lightning v2-RL 4-step LoRA (Qwen
# Research License), baked in by mflux at load like any LoRA, asked with `fast: true`; 4 steps unless steps says otherwise
QWEN_FAST_LORA = os.path.expanduser(os.environ.get(
    "MUX_IMAGE_QWEN_FAST_LORA", "~/.mux/models/qwen-image-2.1-lightning-v2-rl/qwen_image_21_lightning_v2_rl_4steps_lora_rank64.safetensors"))
QWEN_FAST_STEPS = int(os.environ.get("MUX_IMAGE_QWEN_FAST_STEPS", "4"))
QWEN_NAMES = {"image-qwen", "image-edit-qwen", "qwen-image-2.1"} | ({QWEN_MODEL} if QWEN_MODEL else set())
# Free memory Qwen-Image-2.1 needs before it loads (its measured peak plus a margin, docs/qwen-image.md).
QWEN_MIN_FREE_GB = float(os.environ.get("MUX_IMAGE_QWEN_MIN_FREE_GB", "30"))
# Every reference is resized by mflux to this many pixels squared (its `output_resolution`, a multiple of 32): the
# reference budget, not the output size (that is `size`).
QWEN_REF_RES = int(os.environ.get("MUX_IMAGE_QWEN_REF_RES", "1024"))


# The fourth model (none unless MUX_IMAGE_9B_MODEL is set): FLUX.2 klein 9B, distilled, 4 steps.
K9_MODEL = os.environ.get("MUX_IMAGE_9B_MODEL", "").strip()
K9_BASE_MODEL = os.environ.get("MUX_IMAGE_9B_BASE_MODEL", "flux2-klein-9b")
K9_MODEL_PATH = os.path.expanduser(os.environ.get("MUX_IMAGE_9B_MODEL_PATH", "")) or None
K9_STEPS = int(os.environ.get("MUX_IMAGE_9B_STEPS", "4"))
K9_NAMES = {"image-9b", "image-edit-9b"} | ({K9_MODEL} if K9_MODEL else set())
# Free memory klein 9B at 8 bits needs before it loads (~18 GB of weights and a margin; once loaded, MIN_FREE_GB)
K9_MIN_FREE_GB = float(os.environ.get("MUX_IMAGE_9B_MIN_FREE_GB", "24"))

# The fifth model (none unless MUX_IMAGE_BASE4B_MODEL is set): FLUX.2 klein Base 4B, undistilled, 50 steps with CFG 4.
B4_MODEL = os.environ.get("MUX_IMAGE_BASE4B_MODEL", "").strip()
B4_BASE_MODEL = os.environ.get("MUX_IMAGE_BASE4B_BASE_MODEL", "flux2-klein-base-4b")
B4_MODEL_PATH = os.path.expanduser(os.environ.get("MUX_IMAGE_BASE4B_MODEL_PATH", "")) or None
B4_QUANTIZE = int(os.environ.get("MUX_IMAGE_BASE4B_QUANTIZE", "0")) or None   # bf16 as trained on, unless asked
B4_STEPS = int(os.environ.get("MUX_IMAGE_BASE4B_STEPS", "50"))
B4_GUIDANCE = float(os.environ.get("MUX_IMAGE_BASE4B_GUIDANCE", "4"))
B4_NAMES = {"image-base"} | ({B4_MODEL} if B4_MODEL else set())
# Free memory the Base 4B in bf16 needs before it loads (~16 GB of weights and a margin; once loaded, MIN_FREE_GB)
B4_MIN_FREE_GB = float(os.environ.get("MUX_IMAGE_BASE4B_MIN_FREE_GB", "22"))


def family(base):
    """mflux's model family for an architecture name: qwen21 (Qwen-Image-2.1), flux3 (FLUX 3 Image Klein) or flux2."""
    b = str(base)
    if b.startswith(("qwen-image-2.1", "qwen-2.1", "qwen-image-21")):
        return "qwen21"
    return "flux3" if b.startswith(("flux3", "flux-3")) else "flux2"


SPECS = {MODEL: {"base": BASE_MODEL, "path": MODEL_PATH, "quantize": QUANTIZE, "steps": STEPS}}
if HQ_MODEL:
    SPECS[HQ_MODEL] = {"base": HQ_BASE_MODEL, "path": HQ_MODEL_PATH, "quantize": None if HQ_MODEL_PATH else 8, "steps": HQ_STEPS}
if QWEN_MODEL:
    SPECS[QWEN_MODEL] = {"base": QWEN_BASE_MODEL, "path": QWEN_MODEL_PATH, "quantize": None if QWEN_MODEL_PATH else 8, "steps": QWEN_STEPS}
if K9_MODEL:
    SPECS[K9_MODEL] = {"base": K9_BASE_MODEL, "path": K9_MODEL_PATH, "quantize": None if K9_MODEL_PATH else 8, "steps": K9_STEPS}
if B4_MODEL:
    SPECS[B4_MODEL] = {"base": B4_BASE_MODEL, "path": B4_MODEL_PATH, "quantize": B4_QUANTIZE, "steps": B4_STEPS, "guidance": B4_GUIDANCE,
                       "txt2img_only": True}
# Free memory each slow model needs before it loads (once loaded, MIN_FREE_GB as for the fast one).
NEED_GB = {**({HQ_MODEL: HQ_MIN_FREE_GB} if HQ_MODEL else {}), **({QWEN_MODEL: QWEN_MIN_FREE_GB} if QWEN_MODEL else {}),
           **({K9_MODEL: K9_MIN_FREE_GB} if K9_MODEL else {}), **({B4_MODEL: B4_MIN_FREE_GB} if B4_MODEL else {})}


def pick(requested):
    """The model a request gets: the second or third one when it asks for it by name, else the fast one (as before)."""
    r = str(requested or "").strip()
    if HQ_MODEL and r in HQ_NAMES:
        return HQ_MODEL
    if QWEN_MODEL and r in QWEN_NAMES:
        return QWEN_MODEL
    if K9_MODEL and r in K9_NAMES:
        return K9_MODEL
    if B4_MODEL and r in B4_NAMES:
        return B4_MODEL
    return MODEL


def mult(name):
    """Each side of an image must be a multiple of this: 32 for Qwen-Image-2.1 (mflux checks it), 16 for FLUX."""
    return 32 if family(SPECS.get(name, {}).get("base", "")) == "qwen21" else 16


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

_model = None
_model_kind = None  # "edit" or "txt2img": mflux 0.24's edit pipeline needs an input image, so text to image has its own
_model_name = None  # which of SPECS is in memory
_model_loras = ()   # the LoRAs baked into it: ((path, scale), …); another set means another load (mflux bakes them in)
# LoRAs come from mux's library only (server/src/loras.ts), as files mux has checked: a path outside it is refused.
LORA_ROOT = os.path.realpath(os.path.expanduser(os.environ.get("MUX_LORA_DIR", "~/.mux/loras")))
MAX_LORAS = 3


def lora_files(raw):
    """mux's resolved `loras` ([{id, scale, sha256, path}], a list or its JSON) → (((path, scale), …), loras_applied).
    Raises ValueError for anything that is not a file in mux's library: the image server never fetches a LoRA."""
    if raw in (None, "", []):
        return (), []
    items = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(items, list) or len(items) > MAX_LORAS:
        raise ValueError(f"loras: at most {MAX_LORAS}")
    files, applied = [], []
    for it in items:
        path = os.path.realpath(str((it or {}).get("path") or ""))
        if not path.startswith(LORA_ROOT + os.sep) or not path.endswith(".safetensors") or not os.path.isfile(path):
            raise ValueError("loras: a LoRA must be a file of mux's library (send its id to mux, not here)")
        scale = float(it.get("scale", 1))
        if not 0 <= scale <= 2:
            raise ValueError("loras: scale from 0 to 2")
        files.append((path, scale))
        applied.append({"id": str(it.get("id") or os.path.basename(path)[:-12]), "scale": scale, "sha256": str(it.get("sha256") or "")})
    return tuple(files), applied


def adult_loras(raw):
    """Does this request carry an adult LoRA (mux marks each one it resolved, `adult: true`; docs/adult-loras.md)?"""
    if raw in (None, "", []):
        return False
    try:
        items = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return False
    return isinstance(items, list) and any(isinstance(it, dict) and it.get("adult") is True for it in items)


# The AI label, burned in whenever an adult LoRA is applied (as on image-adult, docs/chroma.md): the video servers' own
# mark (Thread's pill), loaded only when first needed so the plain routes import nothing more.
_vs = None


def _label_code():
    global _vs
    if _vs is None:
        import importlib.util
        spec = importlib.util.spec_from_file_location("video_server", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "video", "video_server.py"))
        _vs = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_vs)
    return _vs


def burn_label(b64):
    """One base64 PNG → the same picture with the AI label in its corner and `AI-generated: true` in its text chunks."""
    import numpy as np
    from PIL import Image, PngImagePlugin
    vs = _label_code()
    label = vs.read_label({})
    im = Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")
    frame = vs.Labeller(im.width, im.height, label)(np.asarray(im))
    info = PngImagePlugin.PngInfo()
    info.add_text("AI-generated", "true")
    info.add_text("Description", label["metadata"] or label["text"])
    info.add_text("Software", f"mux {MODEL} via mflux, with an adult LoRA")
    out = io.BytesIO()
    Image.fromarray(frame).save(out, format="PNG", pnginfo=info)
    return base64.b64encode(out.getvalue()).decode()
_last_used = 0.0
_busy_since = None  # when the request now on the GPU started (None: idle); /v1/models says it, Qwen's 503 uses it
_gpu = threading.Lock()  # one generation at a time; also guards loading and letting go
# MLX keeps its default stream per thread: a model loaded on one thread fails on another with "There is no
# Stream(cpu, 0) in current thread". ThreadingHTTPServer answers each request on a new thread, so every MLX call
# (load, generate, let go) runs on this one worker thread instead.
_mlx = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="mlx")

# Async jobs (Qwen only): id → {id, status, progress, step, steps, model, created_at, started_at, ended_at, error, data,
# cancel}. Kept JOB_KEEP_S after they end. _progress is the job whose steps the in-loop callback counts now.
JOB_KEEP_S = 3600
_jobs = {}
_jobs_lock = threading.Lock()
_progress = None


class JobCancelled(Exception):
    pass


class _StepCounter:
    """mflux in-loop callback: counts the steps of the job being made and stops it, between two steps, when cancelled."""
    def call_in_loop(self, t, seed, prompt, latents, config, time_steps):  # noqa: ARG002 – mflux's signature
        job = _progress
        if job is None:
            return
        job["step"] = min(job["steps"], job["step"] + 1)
        job["progress"] = round(job["step"] / max(1, job["steps"]), 3)
        if job.get("cancel"):
            raise JobCancelled("cancelled")


_counter = _StepCounter()


def on_mlx(fn, *args, **kwargs):
    """Run fn on the MLX thread and wait for it; exceptions come back to the caller."""
    return _mlx.submit(fn, *args, **kwargs).result()


def _mx():
    try:
        import mlx.core as mx
        return mx
    except Exception:  # noqa: BLE001 – no MLX here (tests)
        return None


def cap_cache():
    """Cap MLX's buffer cache (once, on the MLX thread)."""
    mx = _mx()
    if mx is not None:
        mx.set_cache_limit(int(CACHE_GB * 1024**3))


def empty_cache():
    """Give MLX's cached buffers back to macOS; (active, cache, peak) GB before it, for the log."""
    mx = _mx()
    if mx is None:
        return None
    seen = (mx.get_active_memory() / 1024**3, mx.get_cache_memory() / 1024**3, mx.get_peak_memory() / 1024**3)
    mx.clear_cache()
    mx.reset_peak_memory()
    return seen


def model(kind="txt2img", name=None, loras=()):
    """The pipeline for this model, kind and LoRAs, loaded once; any other is let go first, so only one is ever in
    memory. LoRAs go through mflux's own `lora_paths` / `lora_scales` (baked into the weights at load, mflux 0.24), so a
    different set of LoRAs is a reload of the pipeline, and a request without LoRAs after one with them is one too."""
    global _model, _model_kind, _model_name, _model_loras
    name = name or MODEL
    if family(SPECS[name]["base"]) == "qwen21":
        kind = "edit"   # its edit pipeline is also its text to image: one pipeline for both routes
        if loras and any(p != QWEN_FAST_LORA for p, _ in loras):
            raise ValueError("loras: Qwen-Image-2.1 takes no LoRAs on mux yet (only its own fast mode)")
    if _model is not None and (_model_kind, _model_name, _model_loras) != (kind, name, tuple(loras)):
        _model = None
        gc.collect()
        empty_cache()   # else the other pipeline's weights stay in MLX's cache
    if _model is None:
        from mflux.models.common.config import ModelConfig
        spec = SPECS[name]
        if family(spec["base"]) == "qwen21":
            from mflux.models.qwen21.variants.edit.qwen_image_21_edit import QwenImage21Edit as Edit
            Txt2Img = Edit
        elif family(spec["base"]) == "flux3":
            from mflux.models.flux3.variants import Flux3Klein as Txt2Img, Flux3KleinEdit as Edit
        else:
            from mflux.models.flux2.variants import Flux2Klein as Txt2Img, Flux2KleinEdit as Edit
        t = time.time()
        cls = Edit if kind == "edit" else Txt2Img
        extra = {"lora_paths": [p for p, _ in loras], "lora_scales": [k for _, k in loras]} if loras else {}
        _model = cls(quantize=spec["quantize"], model_path=spec["path"], model_config=ModelConfig.from_name(spec["base"]), **extra)
        _model_kind, _model_name, _model_loras = kind, name, tuple(loras)
        how = spec["path"] or f"q{spec['quantize'] or 'bf16'}"
        print(f"loaded {name} {kind} ({how}{f', {len(loras)} LoRAs' if loras else ''}) in {time.time() - t:.0f} s", file=sys.stderr, flush=True)
    return _model


def forget_prompts():
    """mflux keeps every prompt's text embeddings (`prompt_cache`) for the life of the pipeline: memory that only grows,
    and prompts kept after their request. Dropped after every request. Qwen-Image-2.1 also keeps the vision features of
    its last 32 reference images (`_vision_cache`) and its last two prompts' attention prefix (`transformer._text_caches`):
    dropped too, so no picture or prompt outlives its request."""
    for holder, attr in ((_model, "prompt_cache"), (_model, "_vision_cache"), (getattr(_model, "transformer", None), "_text_caches")):
        cache = getattr(holder, attr, None) if holder is not None else None
        if isinstance(cache, dict):
            cache.clear()


def let_go(why=None):
    global _model, _model_name
    _model = None
    _model_name = None
    gc.collect()
    try:
        import mlx.core as mx
        mx.clear_cache()
    except Exception:  # noqa: BLE001 – an older mlx; the memory still goes when Python frees it
        pass
    print(f"let go of the image model: {why or f'{IDLE_MIN:g} idle minutes'}", file=sys.stderr, flush=True)


def idle_watch():
    while True:
        time.sleep(30)
        if _model is not None and time.time() - _last_used > IDLE_MIN * 60 and _gpu.acquire(blocking=False):
            try:
                if _model is not None and time.time() - _last_used > IDLE_MIN * 60:
                    on_mlx(let_go)
            finally:
                _gpu.release()


def dims(size, fallback=(1024, 1024), m=16):
    """'1536x1024' → (1536, 1024), each side a multiple of m (16; 32 for Qwen) and at most MAX_SIDE; 'auto' or nothing → fallback."""
    try:
        w, h = (int(x) for x in str(size).lower().split("x"))
    except ValueError:
        w, h = fallback
    fit = lambda v: max(256, min(MAX_SIDE, v - v % m))
    return fit(w), fit(h)


def edit_dims(paths, m=16):
    """No size asked for: the first image's shape at about a megapixel, as the edit should look like the input."""
    from PIL import Image
    with Image.open(paths[0]) as im:
        w, h = im.size
    scale = (1024 * 1024 / (w * h)) ** 0.5
    return dims(f"{round(w * scale)}x{round(h * scale)}", m=m)


def shrink_refs(paths, max_mp):
    """Each image after the first made at most max_mp megapixels (in place, aspect kept); the first is left as it came."""
    from PIL import Image
    for p in paths[1:]:
        with Image.open(p) as im:
            w, h = im.size
            if w * h <= max_mp * 1e6:
                continue
            k = (max_mp * 1e6 / (w * h)) ** 0.5
            small = im.convert("RGBA" if im.mode in ("RGBA", "LA", "P") else "RGB").resize((max(16, int(w * k)), max(16, int(h * k))), Image.LANCZOS)
        small.save(p, format="PNG")


def guidance_of(b, name):
    """The CFG a request gets: the Base's default, or its `guidance` / `guidance_scale` (1–10); None for every other
    model, whatever was sent (they run as before: callers that send a guidance_scale to the distilled models were never
    refused). ValueError in words for a bad value on the Base."""
    g = b.get("guidance", b.get("guidance_scale"))
    default = SPECS.get(name, {}).get("guidance")
    if default is None or g in (None, ""):
        return default
    try:
        g = float(g)
    except (TypeError, ValueError):
        raise ValueError("guidance must be a number from 1 to 10") from None
    if not 1 <= g <= 10:
        raise ValueError("guidance must be a number from 1 to 10")
    return g


def _generate_on_mlx(prompt, size, n, seed, steps, images, name=None, loras=(), guidance=None):
    out = []
    if images and name == HQ_MODEL and HQ_REF_MP > 0:
        shrink_refs(images, HQ_REF_MP)
    m = model("edit" if images else "txt2img", name, loras)
    reg = getattr(m, "callbacks", None)
    if reg is not None and _counter not in getattr(reg, "in_loop", []):
        reg.register(_counter)  # counts an async job's steps (a no-op for a plain request)
    k = mult(name or MODEL)
    w, h = edit_dims(images, k) if images and size in (None, "", "auto") else dims(size, m=k)
    qwen = family(SPECS[name or MODEL]["base"]) == "qwen21"
    for i in range(n):
        s = (seed + i) if seed is not None else random.randrange(2**31)
        extra = {"image_paths": images} if images else {}
        if guidance is not None:
            extra["guidance"] = guidance
        if images and qwen:
            extra["output_resolution"] = QWEN_REF_RES
        img = m.generate_image(seed=s, prompt=prompt, num_inference_steps=steps, width=w, height=h, **extra)
        buf = io.BytesIO()
        img.image.save(buf, format="PNG")
        out.append({"b64_json": base64.b64encode(buf.getvalue()).decode()})
    return out


def _after_request():
    forget_prompts()
    return empty_cache()


def read_fast(b, name):
    """`fast: true` → (the Lightning LoRA as this request's LoRAs, its steps). Qwen-Image-2.1 only; ValueError in words."""
    fast = b.get("fast")
    if isinstance(fast, str):   # a multipart edit's form field
        fast = {"true": True, "false": False, "": None}.get(fast.strip().lower(), fast)
    if fast is None or fast is False:
        return (), None
    if fast is not True:
        raise ValueError("fast must be true or false")
    if not QWEN_MODEL or name != QWEN_MODEL:
        raise ValueError("fast is Qwen-Image-2.1's (image-qwen, image-edit-qwen): the other image models are fast already")
    if not os.path.isfile(QWEN_FAST_LORA):
        raise ValueError(f"fast: its Lightning LoRA ({os.path.basename(QWEN_FAST_LORA)}) is not on the internal disk: run deploy/must-haves.sh, "
                         "or try again in a few minutes if cold storage is bringing it in")
    steps = QWEN_FAST_STEPS if b.get("steps") is None else max(1, min(8, int(b.get("steps"))))
    return ((QWEN_FAST_LORA, 1.0),), steps


def generate(prompt, size, n, seed, steps, images=None, name=None, loras=(), guidance=None):
    global _last_used, _busy_since
    with _gpu:
        t = _busy_since = time.time()
        try:
            out = on_mlx(_generate_on_mlx, prompt, size, n, seed, steps, images, name, loras, guidance)
        finally:
            seen = on_mlx(_after_request)
            _last_used = time.time()
            _busy_since = None
            if seen:  # sizes only; never a prompt or an image
                print(f"request done ({name or MODEL}, {len(images or [])} images, {steps} steps{f', CFG {guidance:g}' if guidance is not None else ''}, {time.time() - t:.1f} s): active {seen[0]:.1f} GB, "
                      f"cache {seen[1]:.1f} GB emptied, peak {seen[2]:.1f} GB", file=sys.stderr, flush=True)
    return out


def _forget_old_jobs():
    with _jobs_lock:
        for jid in [j for j, v in _jobs.items() if v.get("ended_at") and time.time() - v["ended_at"] > JOB_KEEP_S]:
            del _jobs[jid]


def _run_job(job, prompt, size, seed, steps, paths, name, loras=()):
    """A job's thread: waits its turn on the GPU lock, makes the picture, records the outcome; never raises."""
    global _progress
    try:
        if job.get("cancel"):
            raise JobCancelled("cancelled")
        with _jobs_lock:
            job.update(status="in_progress", started_at=time.time())
        _progress = job
        job["data"] = generate(prompt, size, 1, seed, steps, paths or None, name, loras)
        job.update(status="completed", progress=1.0, step=job["steps"])
    except JobCancelled:
        job.update(status="cancelled")
    except Exception as e:  # noqa: BLE001 – the caller reads the reason from the job
        job.update(status="failed", error={"type": "generation_failed", "message": str(e)[:300]})
    finally:
        _progress = None
        job["ended_at"] = time.time()
        for p in paths:
            try:
                os.unlink(p)
            except OSError:
                pass
        print(f"job {job['id']} {job['status']} ({name}, {len(paths)} images, {job['step']}/{job['steps']} steps, "
              f"{job['ended_at'] - job['created_at']:.1f} s)", file=sys.stderr, flush=True)


def active_jobs():
    """Jobs accepted and not ended: mux's memory governor never unloads while there is one."""
    return sum(1 for j in list(_jobs.values()) if j["status"] in ("queued", "in_progress"))


def job_phase(job):
    """queued, warming (its model is being loaded: nothing to show yet), running, or the job's end status."""
    if job["status"] == "in_progress":
        return "warming" if not job.get("step") and (_model is None or _model_name != job["model"]) else "running"
    return job["status"]


def job_view(job):
    """A job as GET /v1/images/jobs/{id} says it: never the prompt, never a picture."""
    end = job.get("ended_at") or time.time()
    return {"id": job["id"], "object": "image.job", "model": job["model"], "status": job["status"], "phase": job_phase(job), "progress": job["progress"],
            "step": job["step"], "steps": job["steps"], "created_at": int(job["created_at"]),
            "seconds": round(end - (job.get("started_at") or end), 1), **({"error": job["error"]} if job.get("error") else {}),
            **({"fast": True} if job.get("fast") else {})}


def form(body, content_type):
    """multipart/form-data → ({field: text}, [image bytes]). OpenAI's clients send `image` or `image[]`."""
    msg = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(b"content-type: " + content_type.encode() + b"\r\n\r\n" + body)
    fields, images = {}, []
    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if not name:
            continue
        data = part.get_payload(decode=True) or b""
        if name in ("image", "image[]") or part.get_filename():
            if name != "mask" and data:
                images.append(data)
        else:
            fields[name] = data.decode("utf-8", "replace").strip()
    return fields, images


class Handler(BaseHTTPRequestHandler):
    def _send(self, status, obj):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status, message):
        self._send(status, {"error": {"message": message, "type": "invalid_request_error" if status < 500 else "server_error"}})

    def do_GET(self):
        if self.path.rstrip("/") in ("", "/health", "/v1/models"):
            return self._send(200, {"object": "list", "data": [
                {"id": n, "object": "model", "loaded": _model is not None and _model_name == n, "steps": SPECS[n]["steps"], **({"guidance": SPECS[n]["guidance"]} if "guidance" in SPECS[n] else {}), "busy": _busy_since is not None,
                 **({"need_gb": NEED_GB[n]} if n in NEED_GB and _model_name != n else {}), **mux_governed.health(_last_used, active_jobs())} for n in SPECS]})
        jm = re.match(r"^/v1/images/jobs/([\w-]+)(/content)?$", self.path.split("?")[0].rstrip("/"))
        if jm:
            _forget_old_jobs()
            job = _jobs.get(jm.group(1))
            if job is None:
                return self._error(404, "no such image job (or it ended over an hour ago)")
            if not jm.group(2):
                return self._send(200, job_view(job))
            if job["status"] != "completed":
                return self._send(409, {"error": {"message": f"the image is not made yet (status {job['status']})", "type": "not_ready"}})
            return self._send(200, {"created": int(job["ended_at"]), "model": job["model"], "data": job["data"]})
        self._error(404, "not found")

    def do_POST(self):
        path = self.path.split("?")[0].rstrip("/")
        length = int(self.headers.get("content-length") or 0)
        if length > MAX_BODY:
            return self._error(413, f"at most {MAX_BODY // 1024 // 1024} MB")
        raw = self.rfile.read(length)
        if path == "/admin/unload":  # mux's memory governor: let the model go now, never mid-image (server/mux_governed.py)
            return self._send(*mux_governed.unload(_gpu, lambda: _model is not None, lambda: on_mlx(let_go, "mux's memory governor"),
                                                   jobs=active_jobs, name=_model_name or "the image model"))
        tmp = []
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
        try:
            if path.endswith("/images/generations"):
                try:
                    b = json.loads(raw or b"{}")
                except ValueError:
                    return self._error(400, "body is not JSON")
                images = None
            elif path.endswith("/images/edits"):
                b, data = form(raw, self.headers.get("content-type") or "")
                if not data:
                    return self._error(400, "an image is required")
                for d in data[:MAX_IMAGES]:
                    f = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
                    f.write(d)
                    f.close()
                    tmp.append(f.name)
                images = tmp
            else:
                return self._error(404, "not found")
            prompt = str(b.get("prompt") or "").strip()
            if not prompt:
                return self._error(400, "prompt is required")
            name = pick(b.get("model") or (self.path.split("model=", 1)[1].split("&")[0] if "model=" in self.path else ""))
            if images and SPECS[name].get("txt2img_only"):
                return self._error(400, f"{name} draws from text only: edits run on image-edit (or image-edit-9b)")
            try:
                guidance = guidance_of(b, name)
            except ValueError as e:
                return self._error(400, str(e)[:300])
            need = NEED_GB[name] if name in NEED_GB and _model_name != name else MIN_FREE_GB
            have = available_gb() if need else None
            if have is not None and have < need:
                return self._error(503, f"only {have:.1f} GB free on this Mac right now; {name} needs {need:g} GB: try again in a minute")
            # Qwen-Image-2.1 takes minutes an image: a request for it while another image is being made is a 503 at once,
            # in words, rather than a wait the caller cannot see (the fast models still queue, as before)
            if name == QWEN_MODEL and _busy_since is not None:
                return self._error(503, f"the image server is busy with another image (started {time.time() - _busy_since:.0f} s ago): try again in a few minutes")
            n = max(1, min(MAX_N, int(b.get("n") or 1)))
            seed = int(b["seed"]) if str(b.get("seed", "")).strip().lstrip("-").isdigit() else None
            steps = max(1, min(50, int(b.get("steps") or SPECS[name]["steps"])))
            try:
                loras, applied = lora_files(b.get("loras"))
            except (ValueError, TypeError) as e:
                return self._send(400, {"error": {"message": str(e)[:300], "type": "lora_invalid"}})
            if loras and family(SPECS[name]["base"]) == "qwen21":
                return self._send(400, {"error": {"message": f"{name} takes no LoRAs on mux", "type": "lora_family_mismatch"}})
            try:
                fast, fast_steps = read_fast(b, name)
            except ValueError as e:
                return self._error(400, str(e)[:300])
            if fast:
                loras, steps = fast, fast_steps
            adult = adult_loras(b.get("loras"))
            data = generate(prompt, b.get("size"), n, seed, steps, images, name, loras, guidance)
            if adult:   # an adult LoRA: the AI label always, as on every adult route (it cannot be turned off here)
                data = [{**d, "b64_json": burn_label(d["b64_json"])} for d in data]
            self._send(200, {"created": int(time.time()), "model": name, "data": data, **({"loras_applied": applied} if applied else {}),
                             **({"fast": True, "steps": steps} if fast else {}), **({"label_burned": True} if adult else {}),
                             **({"steps": steps, "guidance": guidance} if guidance is not None else {})})
        except Exception as e:  # noqa: BLE001 – the caller gets the reason, mux falls through to the next model
            self._error(500, str(e)[:300])
        finally:
            for p in tmp:
                try:
                    os.unlink(p)
                except OSError:
                    pass

    def _create_job(self, raw):
        """POST /v1/images/jobs: checks as a plain request does, then 202 with the job's id; the work runs on its own thread."""
        try:
            b = json.loads(raw or b"{}")
        except ValueError:
            return self._error(400, "body is not JSON")
        if not isinstance(b, dict):
            return self._error(400, "the body must be a JSON object")
        if b.get("loras"):
            return self._error(400, "loras are not taken on image jobs yet: use /v1/images/generations or /v1/images/edits")
        name = pick(b.get("model") or "")
        if not QWEN_MODEL or name != QWEN_MODEL:
            return self._error(400, "async image jobs are for Qwen-Image-2.1 only (model image-qwen or image-edit-qwen)")
        prompt = str(b.get("prompt") or "").strip()
        if not prompt:
            return self._error(400, "prompt is required")
        pics = b.get("images") or []
        if not isinstance(pics, list) or not all(isinstance(x, str) for x in pics):
            return self._error(400, "images must be a list of base64 pictures")
        need = NEED_GB[name] if name in NEED_GB and _model_name != name else MIN_FREE_GB
        have = available_gb() if need else None
        if have is not None and have < need:
            return self._error(503, f"only {have:.1f} GB free on this Mac right now; {name} needs {need:g} GB: try again in a few minutes")
        with _jobs_lock:
            if _busy_since is not None or any(j["status"] in ("queued", "in_progress") for j in _jobs.values()):
                return self._error(503, "the image server is busy with another image: try again in a few minutes")
            paths = []
            try:
                for x in pics[:MAX_IMAGES]:
                    data = base64.b64decode(x.split(",", 1)[1] if x.startswith("data:") else x, validate=False)
                    if not data:
                        raise ValueError("an image is empty")
                    f = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
                    f.write(data)
                    f.close()
                    paths.append(f.name)
            except Exception as e:  # noqa: BLE001
                for p in paths:
                    os.unlink(p)
                return self._error(400, f"an image could not be read: {str(e)[:100]}")
            steps = max(1, min(50, int(b.get("steps") or SPECS[name]["steps"])))
            try:
                fast, fast_steps = read_fast(b, name)
            except ValueError as e:
                for p in paths:
                    os.unlink(p)
                return self._error(400, str(e)[:300])
            if fast:
                steps = fast_steps
            seed = int(b["seed"]) if str(b.get("seed", "")).strip().lstrip("-").isdigit() else None
            job = {"fast": bool(fast), "id": f"imgjob_{os.urandom(10).hex()}", "status": "queued", "progress": 0.0, "step": 0, "steps": steps,
                   "model": name, "created_at": time.time(), "started_at": None, "ended_at": None, "error": None, "data": None}
            _jobs[job["id"]] = job
        view = job_view(job)  # as queued: the thread may start before the answer goes out
        threading.Thread(target=_run_job, args=(job, prompt, b.get("size"), seed, steps, paths, name, fast), daemon=True).start()
        return self._send(202, view)

    def log_message(self, *_):
        pass


if __name__ == "__main__":
    on_mlx(cap_cache)
    threading.Thread(target=idle_watch, daemon=True).start()
    if "--warm" in sys.argv:  # deploy/images.sh: fetch the weights and load once, then exit
        on_mlx(model)
        sys.exit(0)
    if "--warm-hq" in sys.argv:  # deploy/image-edit-hq.sh: load the second model's edit pipeline once, then exit
        on_mlx(model, "edit", HQ_MODEL)
        sys.exit(0)
    if "--warm-qwen" in sys.argv:  # deploy/qwen-image.sh: load Qwen-Image-2.1 once, then exit
        on_mlx(model, "edit", QWEN_MODEL)
        sys.exit(0)
    hq = f"; {HQ_MODEL} ({HQ_BASE_MODEL}) {HQ_STEPS} steps on image-edit-hq" if HQ_MODEL else ""
    hq += f"; {QWEN_MODEL} ({QWEN_BASE_MODEL}) {QWEN_STEPS} steps on image-qwen and image-edit-qwen" if QWEN_MODEL else ""
    hq += f"; {B4_MODEL} ({B4_BASE_MODEL}) {B4_STEPS} steps CFG {B4_GUIDANCE:g} on image-base" if B4_MODEL else ""
    print(f"mflux images on 127.0.0.1:{PORT}: {MODEL} {MODEL_PATH or f'q{QUANTIZE or 'bf16'}'}, {STEPS} steps{hq}, idle {IDLE_MIN:g} min", file=sys.stderr, flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
