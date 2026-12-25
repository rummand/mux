"""High-quality video for mux: LTX-2.3 22B (Lightricks) in MLX, through dgrauet/ltx-2-mlx — route `video-hq`; and the
same server again for LTX-2.5 22B — route `video-hq-25` (MUX_HQ_LTX=2.5, its own launchd agent, docs/video-hq-25.md).

Why this model, its licence, what it costs and what was measured: docs/video-hq.md. In short: a 22B audio-video
diffusion transformer, distilled (8 + 3 steps), int8, run natively on Apple's GPU by the MIT-licensed `ltx-2-mlx` port.
It makes 720p-class clips from a prompt and a first frame (image to video), and follows a control video (depth, pose or
edges) through Lightricks' Union-Control IC-LoRA. Weights under the LTX-2.x Community License (free below USD 10 M
revenue; Attachment A's use restrictions; the AI disclosure kept).

The job API, the queue, the Mac-wide GPU lock (one video job on this Mac at a time, across the video servers), the AI
label and the mp4 writer are video_server.py's; this file is only the model. Each job runs `ltx-2-mlx` as a child
process: the weights load for the job (about a minute from the SSD) and every byte of it goes back to macOS when the job
ends, so nothing is held between jobs, a cancel is a kill, and a crash in MLX fails one job, not the server.

**The AI label is burned into every frame of every clip and cannot be turned off** (a request without `label` gets the
default "AI-generated" mark; `label: false` is refused). The words also go into the mp4's metadata.

Runs in ~/.mux/video-hq-venv (the port's own lockfile, deploy/video-hq.sh) on 127.0.0.1:8330 (launchd com.mux.video-hq).
As LTX-2.5 (deploy/video-hq-25.sh: ~/.mux/video-hq-25-venv, 127.0.0.1:8340, com.mux.video-hq-25): the pack carries its
own Gemma 4 text encoder (no --gemma), two more sizes (1920x1088 and 1088x1920, up to MUX_HQ_MAX_SECONDS_1080 s), the
control is Lightricks' Layout-To-Render IC-LoRA (`control.type: "layout"`, a grey 3D viewport clip, with image_b64 as
the look; there is no Union-Control for 2.5), and no LoRAs from mux's library (they are LTX-2.3's).

  POST /v1/videos/generations {model: "video-hq", prompt, seed?, seconds (1–10), fps (12–30, 24 is native),
       size ("768x448" draft | "1280x704" | "1344x768" | "704x1280" | "768x1344"), image_b64? (the first frame, cropped
       to fill), control?: {type: "depth" | "pose" | "edges", video_b64: mp4, strength? 0–1}, label?}
                                                        → 202 {id, status: "queued", model}
       LTX-2.5 also takes (deploy/must-haves.sh, docs/video-hq-25.md "Detail"): detail? (true: Lightricks' DFR path,
       `ltx-2-mlx generate --dfr` with the Pixel-Spatial-Upscaler IC-LoRA; and the sizes "2560x1408" | "1408x2560" |
       "3840x2176" | "2176x3840" through its spatial epilogue), fps_x2? (with detail: one temporal x2 round, twice the
       frames at twice the fps), decoder? ("conv" | "diffusion": the pack's sharper, slower diffusion VAE decoder)
       LTX-2.3's text encoder is the folder named in MUX_HQ_GEMMA_CHOICE's file (deploy/must-haves.sh --gemma), else
       MUX_HQ_GEMMA: read per job, so switching back needs no restart
  GET  /v1/videos/{id}  → as video_server.py, plus stats {seconds, peak_gb} once it is done
  GET  /v1/videos/{id}/content, POST /v1/videos/{id}/cancel → as video_server.py
"""
import importlib.util, os, re, shutil, signal, subprocess, sys, tempfile, threading, time

here = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("video_server", os.path.join(here, "video_server.py"))
vs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vs)

PORT = int(os.environ.get("MUX_HQ_PORT", "8330"))
MODEL = os.environ.get("MUX_HQ_MODEL", "ltx-2.3-22b")
ROUTE = os.environ.get("MUX_HQ_ROUTE", "video-hq")
PACK = os.path.expanduser(os.environ.get("MUX_HQ_PACK", "~/.mux/models/ltx-2.3-mlx-q8"))
# Which LTX the pack is: 2.5 packs carry their own text encoder (text_encoder_config.json); ltx-2-mlx detects it the same way
LTX = os.environ.get("MUX_HQ_LTX") or ("2.5" if os.path.exists(os.path.join(PACK, "text_encoder_config.json")) else "2.3")
IS25 = LTX == "2.5"
GEMMA = os.path.expanduser(os.environ.get("MUX_HQ_GEMMA", "~/.mux/models/gemma-3-12b-it-4bit-mlx"))
CONTROL_LORA = os.path.expanduser(os.environ.get(
    "MUX_HQ_CONTROL_LORA", "~/.mux/models/ltx-2.3-ic-lora-union-control/ltx-2.3-22b-ic-lora-union-control-ref0.5.safetensors"))
# deploy/must-haves.sh writes the path of the chosen LTX-2.3 text encoder here (QAT 4-bit, plain 4-bit, 8-bit); a
# missing file or folder means MUX_HQ_GEMMA, the one video-hq.sh installed
GEMMA_CHOICE = os.path.expanduser(os.environ.get("MUX_HQ_GEMMA_CHOICE", "~/.mux/video-hq-gemma"))
# LTX-2.5's DFR detailing IC-LoRA and the temporal x2 upsampler (deploy/must-haves.sh, on the drive until first use)
DETAIL_LORA = os.path.expanduser(os.environ.get(
    "MUX_HQ_DETAIL_LORA", "~/.mux/models/ltx-2.5-ic-lora-pixel-spatial-upscaler/ltx-2.5-22b-ic-lora-pixel-spatial-upscaler-x2-1.0.safetensors"))
TEMPORAL = os.path.expanduser(os.environ.get(
    "MUX_HQ_TEMPORAL_UPSAMPLER", "~/.mux/models/ltx-2.5-temporal-upscaler/temporal_upscaler_x2_v1_0.safetensors"))
CLI = os.path.expanduser(os.environ.get("MUX_HQ_CLI", os.path.join(os.path.dirname(sys.executable), "ltx-2-mlx")))
# Memory: macOS must be able to hand out this much before a job starts (mux's budget does not count this server); a
# clip that pushes swap over MAX_SWAP_GB and MAX_SWAP_GROWTH_GB past where it started is stopped
LOW_RAM = os.environ.get("MUX_HQ_LOW_RAM", "1") == "1"   # stream the transformer's blocks from the SSD (docs/video-hq.md)
MIN_FREE_GB = float(os.environ.get("MUX_HQ_MIN_FREE_GB", "20" if LOW_RAM else "32"))
MAX_SWAP_GB = float(os.environ.get("MUX_HQ_MAX_SWAP_GB", "30"))
MAX_SWAP_GROWTH_GB = float(os.environ.get("MUX_HQ_MAX_SWAP_GROWTH_GB", "4"))
WAIT_MEM_S = float(os.environ.get("MUX_HQ_WAIT_MEM_S", "900"))   # how long a job waits for that memory before it fails
TIMEOUT_S = float(os.environ.get("MUX_HQ_TIMEOUT_S", "3600"))
MAX_SECONDS = 10   # 241 frames at 24 fps; at 1280x704 one pass fits with --low-ram (docs/video-hq.md)
# 2.3: Union-Control (depth, pose, edges). 2.5: Layout-To-Render (a 3D viewport clip; Lightricks published no Union-Control)
CONTROL_TYPES = ("layout",) if IS25 else ("depth", "pose", "edges")
# Width and height divide by 64: the distilled pipeline works at half size first (÷32), then upscales ×2
SIZES = {"768x448": (768, 448), "1280x704": (1280, 704), "1344x768": (1344, 768), "704x1280": (704, 1280), "768x1344": (768, 1344)}
FULL_HD = {"1920x1088": (1920, 1088), "1088x1920": (1088, 1920)}   # 2.5 only: Layout-To-Render's "known good size"
# 2.5 with detail only: DFR's spatial epilogue (stage 1 at H/4, stage 2 at H/2, full-res detailing); sides divide by 128
DETAIL_SIZES = {"2560x1408": (2560, 1408), "1408x2560": (1408, 2560), "3840x2176": (3840, 2176), "2176x3840": (2176, 3840)}
if IS25:
    SIZES.update(FULL_HD)
    SIZES.update(DETAIL_SIZES)
# 1088x1920x121 is what upstream measured (53 GB without --low-ram on a 64 GB Mac); longer at that size is unmeasured
MAX_SECONDS_1080 = float(os.environ.get("MUX_HQ_MAX_SECONDS_1080", "5"))
# Unmeasured on this Mac (upstream: 1536x1024x49 with the epilogue took 19 min on an M2 Pro): kept short until measured
MAX_SECONDS_DETAIL_BIG = float(os.environ.get("MUX_HQ_MAX_SECONDS_DETAIL_BIG", "3"))
MAX_SECONDS_FPS_X2 = float(os.environ.get("MUX_HQ_MAX_SECONDS_FPS_X2", "5"))
DETAIL_TIMEOUT_S = float(os.environ.get("MUX_HQ_DETAIL_TIMEOUT_S", "14400"))
NAMES = {ROUTE, MODEL}

vs.MODEL, vs.NAMES, vs.SIZES = MODEL, NAMES, SIZES
vs.DEVICE = "mlx"  # video_server's PyTorch housekeeping (MPS cache) does not apply: the work is in a child process


def gemma_path():
    """LTX-2.3's text encoder for this job: the folder MUX_HQ_GEMMA_CHOICE names when it is there (a config.json in
    it), else MUX_HQ_GEMMA. Read per job: deploy/must-haves.sh --gemma plain switches back without a restart."""
    try:
        with open(GEMMA_CHOICE) as f:
            chosen = os.path.expanduser(f.read().strip())
    except OSError:
        return GEMMA
    if chosen and os.path.isfile(os.path.join(chosen, "config.json")):
        return chosen
    if chosen and os.path.realpath(chosen) != os.path.realpath(GEMMA):
        print(f"text encoder {os.path.basename(chosen)} is not on the internal disk: {os.path.basename(GEMMA)} instead", file=sys.stderr, flush=True)
    return GEMMA


def frames_for(n):
    """LTX makes 8k+1 frames: the fewest that cover n."""
    return n if (n - 1) % 8 == 0 else n + (8 - (n - 1) % 8)


def swap_gb():
    try:
        out = subprocess.run(["sysctl", "-n", "vm.swapusage"], capture_output=True, text=True, timeout=5).stdout
        m = re.search(r"used = ([\d.]+)([MG])", out)
        return float(m.group(1)) / (1024 if m.group(2) == "M" else 1) if m else None
    except Exception:  # noqa: BLE001
        return None


def footprint_gb(pid):
    """The process's physical footprint (what Activity Monitor calls Memory, MLX's Metal buffers included)."""
    try:
        out = subprocess.run(["footprint", "-p", str(pid), "-f", "bytes", "--noCategories"], capture_output=True, text=True, timeout=10).stdout
        m = re.search(r"Footprint: (\d+) B", out)
        if m:
            return int(m.group(1)) / 1024**3
    except Exception:  # noqa: BLE001
        pass
    try:
        return int(subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True, timeout=5).stdout) / 1024**2
    except Exception:  # noqa: BLE001
        return None


# ── Requests ─────────────────────────────────────────────────────────────────────────────────────────────────────

def read_label(v):
    """The AI label always goes on: no label asked means the default mark; false (or an empty object's defaults) too."""
    if v is False:
        raise vs.BadInput(f"label cannot be turned off on {ROUTE}: every clip carries the AI label")
    return vs.read_label({} if v is None or v is True else v)


def validate(b):
    if not isinstance(b, dict):
        raise vs.BadInput("the body must be a JSON object")
    name = b.get("model", ROUTE)
    if name not in NAMES:
        raise vs.BadInput(f"model must be {ROUTE} (got {str(name)[:40]})")
    prompt = b.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise vs.BadInput("prompt is required")
    if len(prompt) > 4000:
        raise vs.BadInput("prompt is longer than 4000 characters")
    seconds = vs.number(b, "seconds", 1, MAX_SECONDS)
    fps = vs.number({"fps": b.get("fps", 24)}, "fps", 12, 30, integer=True)
    size = b.get("size", "1280x704")
    detail, fps_x2, decoder = read_detail(b)
    if size not in SIZES or (size in DETAIL_SIZES and not detail):
        allowed = [s for s in SIZES if s not in DETAIL_SIZES]
        more = (" (and with detail: true " + ", ".join(f'"{s}"' for s in DETAIL_SIZES) + ")") if IS25 else ""
        raise vs.BadInput("size must be one of " + ", ".join(f'"{s}"' for s in allowed) + more)
    if size in FULL_HD and seconds > MAX_SECONDS_1080:
        raise vs.BadInput(f"seconds: at most {MAX_SECONDS_1080:g} at {size}")
    if size in DETAIL_SIZES and seconds > MAX_SECONDS_DETAIL_BIG:
        raise vs.BadInput(f"seconds: at most {MAX_SECONDS_DETAIL_BIG:g} at {size} (not measured on this Mac yet)")
    if fps_x2 and seconds > MAX_SECONDS_FPS_X2:
        raise vs.BadInput(f"seconds: at most {MAX_SECONDS_FPS_X2:g} with fps_x2")
    seed = b.get("seed")
    if seed is None:
        seed = vs.secrets.randbelow(2**31)
    elif isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 2**31:
        raise vs.BadInput("seed must be a whole number from 0 to 2^31 - 1")
    for unsupported in ("reference_images_b64", "camera"):
        if b.get(unsupported) is not None:
            raise vs.BadInput(f"{ROUTE} does not take {unsupported}: use image_b64 (the first frame) and control")
    if IS25 and b.get("loras") not in (None, []):
        raise vs.BadInput("loras: mux's LoRAs are LTX-2.3's; LTX-2.5 takes none here yet (use video-hq for them)")
    loras, applied = lora_files(b.get("loras"))
    w, h = SIZES[size]
    n = max(1, round(seconds * fps))
    req = {"prompt": prompt.strip(), "seconds": seconds, "fps": fps, "size": size, "seed": seed, "frames": n,
           "steps": 11, "image": None, "control": None, "control_strength": 1.0, "label": read_label(b.get("label")),
           "stats": {}, "loras": loras, "loras_applied": applied, "detail": detail, "fps_x2": fps_x2, "decoder": decoder,
           "base_fps": fps}
    if fps_x2:
        req["fps"] = fps * 2   # the clip comes out at twice the frames and twice the fps (one temporal round)
    if b.get("image_b64") is not None:
        req["image"] = vs.first_frame(vs.b64(b.get("image_b64"), "image_b64"), w, h)
    control = b.get("control")
    if control is not None:
        if not isinstance(control, dict):
            raise vs.BadInput("control must be an object {type, video_b64, strength?}")
        if control.get("type") not in CONTROL_TYPES:
            other = " (depth, pose and edges are LTX-2.3's Union-Control: use video-hq)" if IS25 else ""
            raise vs.BadInput("control.type must be one of " + ", ".join(CONTROL_TYPES) + other)
        if control.get("format", "mp4") != "mp4":
            raise vs.BadInput(f'control.format must be "mp4" on {ROUTE}')
        req["control"] = vs.b64(control.get("video_b64"), "control.video_b64")
        if not os.path.isfile(CONTROL_LORA):
            raise vs.BadInput(f"control: its IC-LoRA is not installed on this Mac ({os.path.basename(CONTROL_LORA)}): run the deploy script")
        if control["type"] == "layout" and req["image"] is None:
            # Layout-To-Render takes its look from a picture: without one the grey viewport comes out grey (its card)
            raise vs.BadInput("control.type layout needs image_b64: the finished look of the layout's first frame (not the grey frame)")
        if control.get("strength") is not None:
            req["control_strength"] = vs.number(control, "strength", 0, 1)
        if detail or decoder != "conv":
            raise vs.BadInput("detail and decoder are for clips without control (ltx-2-mlx's ic-lora pipeline takes neither)")
    return req


def read_detail(b):
    """detail, fps_x2 and decoder: LTX-2.5 only, each opt-in; refused in words when its file is not on this Mac."""
    detail, fps_x2, decoder = b.get("detail"), b.get("fps_x2"), b.get("decoder", "conv")
    for key, v in (("detail", detail), ("fps_x2", fps_x2)):
        if v is not None and not isinstance(v, bool):
            raise vs.BadInput(f"{key} must be true or false")
    if decoder not in ("conv", "diffusion"):
        raise vs.BadInput('decoder must be "conv" or "diffusion"')
    detail, fps_x2 = bool(detail), bool(fps_x2)
    if not IS25 and (detail or fps_x2 or decoder != "conv"):
        raise vs.BadInput(f"detail, fps_x2 and decoder are LTX-2.5's (video-hq-25); {ROUTE} takes none of them")
    if fps_x2 and not detail:
        raise vs.BadInput("fps_x2 needs detail: true (it is a round of the DFR path)")
    if detail and not os.path.isfile(DETAIL_LORA):
        raise vs.BadInput(f"detail: its IC-LoRA ({os.path.basename(DETAIL_LORA)}) is not on the internal disk: run deploy/must-haves.sh, "
                          "or try again in a few minutes if cold storage is bringing it in")
    if fps_x2 and not os.path.isfile(TEMPORAL):
        raise vs.BadInput(f"fps_x2: the temporal upsampler ({os.path.basename(TEMPORAL)}) is not on the internal disk: run deploy/must-haves.sh")
    return detail, fps_x2, decoder


# ── The model: one ltx-2-mlx process per job ─────────────────────────────────────────────────────────────────────

def load_pipeline():
    """Nothing stays loaded between jobs; this only checks that the weights are where they should be."""
    need = ((PACK, "the LTX pack"), (CLI, "ltx-2-mlx")) if IS25 else ((PACK, "the LTX pack"), (gemma_path(), "the Gemma text encoder"), (CLI, "ltx-2-mlx"))
    for path, what in need:
        if not os.path.exists(path):
            raise RuntimeError(f"{what} is missing ({os.path.basename(path)}): run deploy/{'video-hq-25' if IS25 else 'video-hq'}.sh")
    return "ltx-2-mlx"


def let_go():
    vs._pipe = None


# LoRAs come from mux's library only (server/src/loras.ts): files mux has checked, never a path or repo from a caller.
LORA_ROOT = os.path.realpath(os.path.expanduser(os.environ.get("MUX_LORA_DIR", "~/.mux/loras")))


def lora_files(raw):
    """mux's resolved `loras` ([{id, scale, sha256, path}]) → ([(path, scale)], loras_applied). At most 3, scale 0–2."""
    if raw in (None, []):
        return [], []
    if not isinstance(raw, list) or len(raw) > 3:
        raise vs.BadInput("loras: at most 3")
    files, applied = [], []
    for it in raw:
        it = it if isinstance(it, dict) else {}
        path = os.path.realpath(str(it.get("path") or ""))
        if not path.startswith(LORA_ROOT + os.sep) or not path.endswith(".safetensors") or not os.path.isfile(path):
            raise vs.BadInput("loras: a LoRA must be a file of mux's library (send its id to mux, not here)")
        scale = it.get("scale", 1)
        if isinstance(scale, bool) or not isinstance(scale, (int, float)) or not 0 <= scale <= 2:
            raise vs.BadInput("loras: scale from 0 to 2")
        files.append((path, float(scale)))
        applied.append({"id": str(it.get("id") or ""), "scale": float(scale), "sha256": str(it.get("sha256") or "")})
    return files, applied


def command(req, w, h, n8, image_path, control_path, out_path):
    # 2.5 packs carry their own Gemma 4 text encoder (ltx-2-mlx ignores --gemma there; it is left out). --frames is
    # always given: on 2.5 it would otherwise be predicted from the prompt (DurationHead)
    common = ["--prompt", req["prompt"], "--output", out_path, "--model", PACK, *([] if IS25 else ["--gemma", gemma_path()]),
              "--seed", str(req["seed"]), "--height", str(h), "--width", str(w), "--frames", str(n8),
              "--frame-rate", str(req.get("base_fps") or req["fps"])]
    layout = bool(control_path) and IS25
    if image_path:
        # Layout-To-Render's recipe puts the look one frame before the clip (a guide, -1), as its card's command does
        common += ["--image", image_path, "-1" if layout else "0", "1.0"]
    if LOW_RAM:
        common += ["--low-ram"]
    # A camera (or any) LoRA rides with ltx-2-mlx's repeatable --lora, on both pipelines (v0.18.0): `generate --distilled`
    # fuses it into the distilled transformer; `ic-lora` takes it beside the Union-Control IC-LoRA, both at once (their
    # deltas add; with --low-ram each is streamed per block). The IC-LoRA goes first: ltx-2-mlx reads the reference
    # downscale factor from the LoRAs' metadata, and a camera LoRA has none.
    extra = [x for path, scale in req.get("loras") or [] for x in ("--lora", path, f"{scale:g}")]
    if layout:
        # Its card: the IC-LoRA at 1.0 in both stages (--stage-2-ic-lora), the layout clip as the video conditioning
        return [CLI, "ic-lora", *common, "--lora", CONTROL_LORA, "1.0", "--stage-2-ic-lora", "--video-conditioning", control_path, str(req["control_strength"])]
    if control_path:
        return [CLI, "ic-lora", *common, "--lora", CONTROL_LORA, "1.0", *extra, "--video-conditioning", control_path, str(req["control_strength"])]
    tail = ["--video-decoder", "diffusion"] if req.get("decoder") == "diffusion" else []
    if req.get("detail"):
        # Lightricks' DFR (ltx-2-mlx v0.19 `generate --dfr`): the detailing IC-LoRA from this Mac, never a Hub download;
        # the big sizes through the spatial epilogue, fps_x2 as one temporal round with the upsampler from this Mac
        big = req["size"] in DETAIL_SIZES
        tail += ["--detailing-lora", DETAIL_LORA, *(["--spatial-upscalings", "2"] if big else [])]
        if req.get("fps_x2"):
            tail += ["--temporal-upscalings", "1", "--temporal-upsampler-path", TEMPORAL]
        return [CLI, "generate", "--dfr", "--no-audio", *common, *extra, *tail]
    return [CLI, "generate", "--distilled", "--no-audio", *common, *extra, *tail]


def prepare_control(data, w, h, n8, fps, tmp):
    """The control mp4 → w×h (cropped to fill), at the clip's fps, exactly n8 frames (the last one held if short)."""
    src, dst = os.path.join(tmp, "control-in.mp4"), os.path.join(tmp, "control.mp4")
    with open(src, "wb") as f:
        f.write(data)
    vf = (f"fps={fps},scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
          f"tpad=stop_mode=clone:stop_duration={n8 / fps:.3f},format=yuv420p")
    p = subprocess.run([vs.ffmpeg(), "-v", "error", "-y", "-i", src, "-vf", vf, "-frames:v", str(n8), "-an",
                        "-c:v", "libx264", "-crf", "12", dst], capture_output=True, timeout=300)
    if p.returncode or not os.path.exists(dst):
        raise vs.BadInput("control.video_b64 is not a video ffmpeg can read")
    return dst


def read_frames(path, w, h, n):
    import numpy as np
    p = subprocess.run([vs.ffmpeg(), "-v", "error", "-i", path, "-vf", f"scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                       capture_output=True, timeout=600)
    if p.returncode:
        raise RuntimeError("the clip LTX wrote could not be read back")
    frames = np.frombuffer(p.stdout, dtype=np.uint8)
    k = frames.size // (w * h * 3)
    if not k:
        raise RuntimeError("LTX wrote an empty clip")
    return frames[: k * w * h * 3].reshape(k, h, w, 3)[:n].copy()


_BAR = re.compile(r"(\d+)/(\d+) \[")


def render(_pipe, req, on_step):
    """Run ltx-2-mlx for one clip; uint8 frames (n, h, w, 3). on_step may raise Cancelled, which kills the child."""
    w, h = SIZES[req["size"]]
    n = req["frames"]
    n8 = frames_for(n)
    timeout_s = DETAIL_TIMEOUT_S if req.get("detail") else TIMEOUT_S
    # Another video server lets its model go 10 idle minutes after its job, and the image server after its own: wait for
    # the memory (cancel still works) rather than fail a clip that would fit a few minutes later. Swap is not a reason to
    # wait: macOS keeps pages in swap long after RAM is free again; what matters is that this clip does not add to it
    t_wait = time.time()
    while True:
        have = vs.available_gb()
        if not (MIN_FREE_GB and have is not None and have < MIN_FREE_GB):
            break
        if time.time() - t_wait >= WAIT_MEM_S:
            raise MemoryError(f"only {have:.0f} GB free on this Mac; {ROUTE} wants {MIN_FREE_GB:g} GB: try again when other models have been let go")
        on_step(0, 1000)
        time.sleep(5)
    swap0 = swap_gb()
    tmp = tempfile.mkdtemp(prefix="mux-hq-")
    proc = None
    t0 = time.time()
    try:
        image_path = None
        if req.get("image") is not None:
            image_path = os.path.join(tmp, "first.png")
            req["image"].save(image_path)
        control_path = prepare_control(req["control"], w, h, n8, req["fps"], tmp) if req.get("control") else None
        out_path = os.path.join(tmp, "out.mp4")
        env = {**os.environ, "HF_HUB_OFFLINE": "1", "PYTHONUNBUFFERED": "1", "TQDM_MININTERVAL": "1"}
        proc = subprocess.Popen(command(req, w, h, n8, image_path, control_path, out_path), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, env=env, cwd=tmp, start_new_session=True)
        state = {"bars": 0, "frac": 0.0, "tail": []}

        def read():
            buf = b""
            while True:
                chunk = proc.stdout.read1(4096) if hasattr(proc.stdout, "read1") else proc.stdout.read(4096)
                if not chunk:
                    return
                buf += chunk
                *lines, buf = re.split(rb"[\r\n]", buf)
                for raw in lines:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line:
                        continue
                    m = _BAR.search(line)
                    if m:
                        i, total = int(m.group(1)), int(m.group(2))
                        if i == 0 and state["frac"] > 0:
                            state["bars"] += 1
                        state["frac"] = i / total if total else 0.0
                    elif req["prompt"][:40] not in line:   # never keep a line that carries the prompt
                        state["tail"] = (state["tail"] + [line])[-6:]

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        peak = 0.0
        last_mem = 0.0
        while proc.poll() is None:
            # Two denoising stages (8 steps at half size, 3 at full size), then the decode
            done = min(2.0, state["bars"] + state["frac"]) / 2.0
            on_step(round(done * 900), 1000)
            if time.time() - last_mem > 3:
                last_mem = time.time()
                g = footprint_gb(proc.pid)
                if g:
                    peak = max(peak, g)
                swap = swap_gb()
                # This clip pushing the Mac into swap (over the ceiling and growing since it started) stops it: the chat
                # models and other agents' work come first
                if MAX_SWAP_GB and swap is not None and swap0 is not None and swap > MAX_SWAP_GB and swap - swap0 > MAX_SWAP_GROWTH_GB:
                    raise MemoryError(f"stopped: this clip pushed the Mac {swap - swap0:.0f} GB further into swap ({swap:.0f} GB, over {MAX_SWAP_GB:g})")
            if time.time() - t0 > timeout_s:
                raise RuntimeError(f"the clip took over {timeout_s / 60:g} minutes and was stopped")
            time.sleep(0.5)
        reader.join(timeout=5)
        req["stats"].update({"seconds": round(time.time() - t0, 1), "peak_gb": round(peak, 1)})
        if req.get("detail"):
            req["stats"].update({"detail": True, "fps_x2": bool(req.get("fps_x2")), "decoder": req.get("decoder", "conv")})
        if not IS25:
            req["stats"]["text_encoder"] = os.path.basename(gemma_path())
        print(f"clip {w}x{h} {n8} frames{' control' if control_path else ''}{' first-frame' if image_path else ''}: "
              f"{time.time() - t0:.0f} s, peak {peak:.1f} GB, exit {proc.returncode}", file=sys.stderr, flush=True)
        if proc.returncode or not os.path.exists(out_path):
            tail = " | ".join(state["tail"][-3:])[-300:]
            if re.search(r"out of memory|insufficient memory|\[metal::malloc\]", tail, re.I) or proc.returncode == -signal.SIGKILL:
                raise MemoryError("the Mac ran out of memory for this clip: " + tail)
            raise RuntimeError(f"ltx-2-mlx stopped (exit {proc.returncode}): {tail}")
        on_step(950, 1000)
        # fps_x2: one temporal round makes (n8 - 1) * 2 + 1 frames at twice the fps
        return read_frames(out_path, w, h, (n - 1) * 2 + 1 if req.get("fps_x2") else n)
    finally:
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            proc.wait(timeout=30)
        shutil.rmtree(tmp, ignore_errors=True)
        vs._pipe = None   # nothing is held between jobs


# A job keeps its stats (seconds, peak memory) for its status after the request is dropped
_job_init, _job_view = vs.Job.__init__, vs.Job.view


def _init(self, req):
    _job_init(self, req)
    self.stats = req.get("stats")


def _view(self):
    out = _job_view(self)
    if self.status == "succeeded" and self.stats:
        out["stats"] = dict(self.stats)
    return out


vs.Job.__init__, vs.Job.view = _init, _view
vs.validate, vs.load_pipeline, vs.let_go, vs.render = validate, load_pipeline, let_go, render


def start(port=PORT):
    return vs.start(port)


if __name__ == "__main__":
    print(f"{ROUTE} on 127.0.0.1:{PORT}: {MODEL} (LTX-{LTX}, ltx-2-mlx, {os.path.basename(PACK)}{', low-ram' if LOW_RAM else ''}), "
          f"needs {MIN_FREE_GB:g} GB free, kept {vs.KEEP_S / 60:g} min", file=sys.stderr, flush=True)
    start().serve_forever()
