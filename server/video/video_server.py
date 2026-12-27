"""Video for mux: an async job API (POST /v1/videos/generations, then poll) in front of Wan 2.1 VACE 1.3B.

Why this model, what it costs and what else was considered: docs/video.md. In short: Wan2.1-VACE-1.3B (Alibaba Wan
team, Apache-2.0) through diffusers' WanVACEPipeline on PyTorch's MPS backend: text to video, and video from a depth
pass (Thread's Sets: a grey 3D take's exact depth becomes real footage), with an optional first frame.

Runs in ~/.mux/video-venv (deploy/video.sh). Weights at a pinned revision in MUX_VIDEO_MODEL_PATH
(~/.mux/models/wan2.1-vace-1.3b-diffusers). Started by deploy/video.sh as launchd agent com.mux.video on
127.0.0.1:8313.

- One job at a time: the GPU does one well, not two at half speed. Jobs wait in a queue (at most MUX_VIDEO_QUEUE).
- The model loads on the first job and is let go after MUX_VIDEO_IDLE_MIN idle minutes, so its memory goes back to
  the chat models.
- Every PyTorch call (load, generate, let go) runs on one worker thread, `on_device`, like the image server's MLX
  thread: ThreadingHTTPServer answers each request on a new thread, and device state is kept per thread.
- Nothing about a prompt or media is logged. Media is held in memory; ffmpeg's temporary files are deleted at once.
- A finished video is kept KEEP_S (1 hour), then the job is gone (404).

Contract (Thread is built against it):
  POST /v1/videos/generations {model: "video-depth" | "video", prompt, negative_prompt?, seed?, seconds (1–10),
       fps (8–24), size ("832x480" draft | "1280x720" finish), control?: {type: "depth", video_b64, format: "mp4" |
       "png16-zip"}, image_b64?, reference_images_b64?: [1–3 images of the subject, on white],
       label?: {text?, position?, every_frame?, metadata?}}
                                                       → 202 {id, status: "queued", model}
  GET  /v1/videos/{id}                                 → {id, status, progress, model, error?, seconds, size,
                                                          label_burned? (true once the label is in every frame)}
  GET  /v1/videos/{id}/content                         → video/mp4
  POST /v1/videos/{id}/cancel                          → {id, status}
"""
import base64, binascii, concurrent.futures, contextlib, fcntl, gc, io, json, os, queue, secrets, shutil, subprocess, sys, tempfile, threading, time, zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import mux_governed  # noqa: E402  server/mux_governed.py: the /health fields and POST /admin/unload of mux's memory governor

PORT = int(os.environ.get("MUX_VIDEO_PORT", "8313"))
MODEL = os.environ.get("MUX_VIDEO_MODEL", "wan2.1-vace-1.3b")
MODEL_PATH = os.path.expanduser(os.environ.get("MUX_VIDEO_MODEL_PATH", "~/.mux/models/wan2.1-vace-1.3b-diffusers"))
DEVICE = os.environ.get("MUX_VIDEO_DEVICE", "mps")
IDLE_MIN = float(os.environ.get("MUX_VIDEO_IDLE_MIN", "10"))
KEEP_S = float(os.environ.get("MUX_VIDEO_KEEP_S", "3600"))
# What a job needs free while nothing is loaded, said to mux as `need_gb` (its memory governor and video yield,
# docs/memory.md); a server built on this one (wan_server.py, hunyuan_server.py) sets it to its own check. None: not said.
NEED_GB = None
MAX_QUEUE = int(os.environ.get("MUX_VIDEO_QUEUE", "6"))
MAX_BODY = 200 * 1024 * 1024
SIZES = {"832x480": (832, 480), "1280x720": (1280, 720)}
# Steps per size: the draft is for looking, the finish for keeping. Guidance as Wan's own examples.
STEPS = {"832x480": int(os.environ.get("MUX_VIDEO_STEPS_DRAFT", "20")), "1280x720": int(os.environ.get("MUX_VIDEO_STEPS_FINISH", "30"))}
# UniPC's flow shift as Wan recommends: 3.0 at 480p, 5.0 at 720p
FLOW_SHIFT = {"832x480": 3.0, "1280x720": 5.0}
GUIDANCE = float(os.environ.get("MUX_VIDEO_GUIDANCE", "5.0"))
NAMES = {"video", "video-depth", MODEL}
# One video job on this Mac at a time, across processes: this server and the camera server (camera_server.py, the
# `video-camera` route) take this file lock for each job, so the GPU never runs two takes at once.
GPU_LOCK = os.path.expanduser(os.environ.get("MUX_VIDEO_GPU_LOCK", "~/.mux/run/video-gpu.lock"))
MAX_REFS = 3  # VACE's reference images: each is one more latent frame (four video frames' worth of attention)
NEGATIVE = "blurry, low quality, distorted, deformed, flickering, watermark, text, static frame, oversaturated"


class BadInput(ValueError):
    pass


class Cancelled(Exception):
    pass


class Job:
    def __init__(self, req):
        self.id = "video_" + secrets.token_hex(12)
        self.req = req  # validated request: prompt, frames, image … (dropped once the job ends)
        self.status = "queued"
        self.progress = 0.0
        self.error = None
        self.content = None
        self.created = time.time()
        self.finished = None
        self.cancel = threading.Event()
        self.waiting = None  # while queued behind another server's job: for whom (gpu_lock)
        self.req_seconds, self.req_size, self.req_fps = req["seconds"], req["size"], req["fps"]
        self.label_asked = req.get("label") is not None
        self.label_burned = False
        self.loras_applied = req.get("loras_applied") or None   # video-hq's LoRAs (hq_server.py): [{id, scale, sha256}]

    def view(self):
        out = {"id": self.id, "object": "video", "status": self.status, "progress": round(self.progress, 3), "model": MODEL,
               "seconds": self.req_seconds, "size": self.req_size, "fps": self.req_fps, "created_at": int(self.created)}
        if self.error:
            out["error"] = self.error
        if self.status == "queued" and getattr(self, "waiting", None):
            out["waiting"] = self.waiting
        if self.label_asked:
            out["label_burned"] = self.status == "succeeded" and self.label_burned
        if getattr(self, "loras_applied", None):
            out["loras_applied"] = self.loras_applied
        return out

    def end(self, status, error=None):
        self.status = status
        self.error = error
        self.finished = time.time()
        self.req = None


_jobs = {}
_jobs_lock = threading.Lock()
_queue = queue.Queue()
_pipe = None
_last_used = 0.0
_gpu = threading.Lock()  # one job at a time; also guards loading and letting go
# PyTorch's device state (MPS streams, the allocator) is used from one thread only, as the image server does for MLX.
_device = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="mps")


def on_device(fn, *args, **kwargs):
    """Run fn on the device thread and wait for it; exceptions come back to the caller."""
    return _device.submit(fn, *args, **kwargs).result()


# ── The model ────────────────────────────────────────────────────────────────────────────────────────────────────

def available_gb():
    """What macOS could hand out now (free, inactive, purgeable, speculative pages); None where it cannot be read."""
    if sys.platform != "darwin":
        return None
    try:
        out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=5).stdout
        page = int(out.split("page size of ")[1].split()[0])
        pages = {k.strip(): int(v.strip().rstrip(".")) for k, v in (ln.split(":", 1) for ln in out.splitlines()[1:] if ":" in ln)}
        n = sum(pages.get(k, 0) for k in ("Pages free", "Pages inactive", "Pages purgeable", "Pages speculative"))
        return n * page / 1024**3
    except Exception:  # noqa: BLE001
        return None


def conv3d_by_frames(self, x, cache_x=None):
    """diffusers' WanCausalConv3d.forward computed as conv2d over the kernel's time taps, one output frame at a time.

    Same sums as diffusers' (front zero padding in time, cached frames first, spatial zero padding) without its padded
    input or the conv3d: on MPS a conv3d of the VAE's size holds scratch outside PyTorch's allocator (mux's LingBot port
    measured the driver at 69 GB with 21 GB in use; docs/video-camera.md), and this server's 2 s clip pushed macOS ~9 GB
    into swap the same way (2026-11-17). Zero frames add nothing and are skipped. Within float32 rounding of diffusers'
    own forward (test_video_server.py)."""
    import torch
    import torch.nn.functional as F
    p = self._padding   # (w, w, h, h, front in time, 0)
    if self.dilation != (1, 1, 1) or self.groups != 1 or p[0] != p[1] or p[2] != p[3] or p[5] != 0:
        return _CONV3D_FORWARD[0](self, x, cache_x)
    front = p[4]
    frames = []
    if cache_x is not None and front > 0:
        frames = [f for f in cache_x.to(x.device).unbind(2)]
        front -= len(frames)
    frames += list(x.unbind(2))
    frames = [None] * front + frames if front >= 0 else frames[-front:]
    kt, st = self.kernel_size[0], self.stride[0]
    n = (len(frames) - kt) // st + 1
    out = None
    for o in range(n):
        acc = None
        for k in range(kt):
            f = frames[o * st + k]
            if f is not None:
                y = F.conv2d(f, self.weight[:, :, k], None, self.stride[1:], (p[2], p[0]))
                acc = y if acc is None else acc.add_(y)
        if acc is None:   # every tap on padding: the bias alone
            acc = F.conv2d(torch.zeros_like(x[:, :, 0]), self.weight[:, :, 0], None, self.stride[1:], (p[2], p[0]))
        if self.bias is not None:
            acc.add_(self.bias.view(1, -1, 1, 1))
        if out is None:
            out = acc.new_empty(acc.shape[0], acc.shape[1], n, acc.shape[2], acc.shape[3])
        out[:, :, o] = acc
        del acc
    return out


_CONV3D_FORWARD = []


def use_conv3d_by_frames():
    """Put conv3d_by_frames in place of diffusers' WanCausalConv3d.forward (once)."""
    from diffusers.models.autoencoders import autoencoder_kl_wan as akw
    if not _CONV3D_FORWARD:
        _CONV3D_FORWARD.append(akw.WanCausalConv3d.forward)
        akw.WanCausalConv3d.forward = conv3d_by_frames


def load_pipeline():
    # mux's memory budget does not count this server, so it checks for itself: a load that cannot fit would push the
    # chat models into swap. MUX_VIDEO_MIN_FREE_GB 0 turns the check off.
    need = float(os.environ.get("MUX_VIDEO_MIN_FREE_GB", "24"))
    have = available_gb()
    if need and have is not None and have < need:
        raise MemoryError(f"only {have:.0f} GB free on this Mac; the video model wants {need:g} GB: try again when the chat models have been let go")
    import torch
    from diffusers import AutoencoderKLWan, WanVACEPipeline
    if DEVICE == "mps" and not torch.backends.mps.is_available():
        raise RuntimeError("PyTorch has no MPS device here (Apple Silicon with macOS 14 or later is needed)")
    if DEVICE == "mps" and os.environ.get("MUX_VIDEO_CONV3D", "frames") == "frames":
        use_conv3d_by_frames()   # MUX_VIDEO_CONV3D=native keeps diffusers' conv3d
    t = time.time()
    vae = AutoencoderKLWan.from_pretrained(MODEL_PATH, subfolder="vae", torch_dtype=torch.float32)
    pipe = WanVACEPipeline.from_pretrained(MODEL_PATH, vae=vae, torch_dtype=torch.bfloat16)
    pipe.to(DEVICE)
    pipe.set_progress_bar_config(disable=True)
    print(f"loaded {MODEL} in {time.time() - t:.0f} s", file=sys.stderr, flush=True)
    return pipe


def pipeline():
    global _pipe
    if _pipe is None:
        _pipe = load_pipeline()
    return _pipe


def let_go():
    global _pipe
    _pipe = None
    gc.collect()
    try:
        import torch
        if DEVICE == "mps":
            torch.mps.empty_cache()
    except Exception:  # noqa: BLE001 – the memory still goes when Python frees it
        pass
    print(f"let go of {MODEL} after {IDLE_MIN:g} idle minutes", file=sys.stderr, flush=True)


def frames_for(n):
    """Wan makes 4k+1 frames: the fewest that cover n."""
    return n if (n - 1) % 4 == 0 else n + (4 - (n - 1) % 4)


def render(pipe, req, on_step):
    """Run the pipeline; return frames as uint8 numpy (n, h, w, 3). on_step(i, steps) may raise Cancelled."""
    import numpy as np
    import torch
    from PIL import Image
    from diffusers.schedulers.scheduling_unipc_multistep import UniPCMultistepScheduler
    w, h = SIZES[req["size"]]
    n = req["frames"]
    n4 = frames_for(n)
    steps = req["steps"]
    pipe.scheduler = UniPCMultistepScheduler.from_config(pipe.scheduler.config, flow_shift=FLOW_SHIFT[req["size"]])
    video, mask = None, None
    control = req.get("control")  # uint8 (n, h, w): depth, near is bright
    if control is not None:
        control = np.concatenate([control, np.repeat(control[-1:], n4 - len(control), axis=0)]) if len(control) < n4 else control[:n4]
        video = [Image.fromarray(f).convert("RGB") for f in control]
    first = req.get("image")  # PIL RGB at w×h
    if first is not None:
        # VACE's composition: frame 0 is kept as given (mask black), the rest is made (mask white), from the depth
        # where there is one, from grey (nothing) where there is not.
        rest = video[1:] if video else [Image.new("RGB", (w, h), (128, 128, 128))] * (n4 - 1)
        video = [first, *rest]
        mask = [Image.new("L", (w, h), 0)] + [Image.new("L", (w, h), 255)] * (n4 - 1)

    def cb(_pipe, i, _t, kwargs):
        on_step(i + 1, steps)
        return kwargs

    # VACE's reference images (the subject, on white): diffusers fits each to w×h on a white canvas, encodes it as one
    # latent frame ahead of the clip with a zero mask, and drops those frames from the output.
    refs = req.get("refs") or None
    out = pipe(prompt=req["prompt"], negative_prompt=req["negative_prompt"], video=video, mask=mask, reference_images=refs,
               height=h, width=w, num_frames=n4, num_inference_steps=steps, guidance_scale=GUIDANCE,
               generator=torch.Generator(device="cpu").manual_seed(req["seed"]), output_type="np",
               callback_on_step_end=cb).frames[0]
    return (np.clip(out[:n], 0, 1) * 255).round().astype("uint8")


# ── Media ────────────────────────────────────────────────────────────────────────────────────────────────────────

def ffmpeg():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        exe = shutil.which("ffmpeg")
        if not exe:
            raise RuntimeError("ffmpeg is missing (deploy/video.sh installs imageio-ffmpeg)")
        return exe


def encode_mp4(frames, fps, extra=()):
    """uint8 (n, h, w, 3) → H.264 mp4 bytes (extra: more ffmpeg output options, e.g. metadata). The temporary file is
    deleted before this returns."""
    n, h, w, _ = frames.shape
    fd, path = tempfile.mkstemp(suffix=".mp4")
    os.close(fd)
    try:
        cmd = [ffmpeg(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-",
               "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "17", "-preset", "medium", "-movflags", "+faststart", *extra, path]
        p = subprocess.run(cmd, input=frames.tobytes(), capture_output=True, timeout=600)
        if p.returncode:
            raise RuntimeError("ffmpeg could not write the video: " + p.stderr.decode("utf-8", "replace")[-300:])
        with open(path, "rb") as f:
            return f.read()
    finally:
        os.unlink(path)


def pick(n_have, n_want):
    """n_want indices spread over n_have frames, first and last included."""
    if n_have == 1 or n_want == 1:
        return [0] * n_want
    return [round(i * (n_have - 1) / (n_want - 1)) for i in range(n_want)]


def depth_from_png16_zip(data, w, h, n):
    """A zip of 16-bit PNG depth frames (in name order; larger = farther, 0 = no depth) → uint8 (n, h, w), near bright.

    VACE learned depth as the depth estimators draw it (relative inverse depth: near is bright), so exact depth is
    turned into disparity (1/d) and stretched over the whole clip at once — per frame would make it flicker.
    """
    import numpy as np
    from PIL import Image
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise BadInput("control.video_b64 is not a zip (format png16-zip)")
    names = sorted(i.filename for i in z.infolist() if not i.is_dir() and i.filename.lower().endswith(".png") and not i.filename.startswith("__MACOSX"))
    if not names:
        raise BadInput("the control zip holds no PNG frames")
    if len(names) > 2000:
        raise BadInput("the control zip holds more than 2000 frames")
    picked = [names[i] for i in pick(len(names), n)]
    raw = {}
    for name in dict.fromkeys(picked):
        try:
            with Image.open(io.BytesIO(z.read(name))) as im:
                if im.mode not in ("I;16", "I;16B", "I;16L", "I"):
                    raise BadInput(f"{name} is not a 16-bit PNG (mode {im.mode})")
                if im.size != (w, h):
                    im = im.convert("I").resize((w, h), Image.NEAREST)  # depth is not blended across edges
                raw[name] = np.asarray(im, dtype=np.float64)
        except BadInput:
            raise
        except Exception as e:  # noqa: BLE001
            raise BadInput(f"{name} could not be read as a PNG: {e}")
    stack = np.stack([raw[nm] for nm in picked])
    valid = stack > 0
    if not valid.any():
        raise BadInput("the depth frames are all zero")
    disp = np.zeros_like(stack)
    disp[valid] = 1.0 / stack[valid]
    lo, hi = np.percentile(disp[valid], [1, 99])
    if hi <= lo:
        hi = lo + 1e-9
    out = np.clip((disp - lo) / (hi - lo), 0, 1) * 255
    out[~valid] = 0  # no depth (the sky, the void): far
    return out.round().astype("uint8")


def depth_from_mp4(data, w, h, n):
    """An mp4 depth pass (already drawn as depth maps are: near bright) → uint8 (n, h, w)."""
    import numpy as np
    fd, path = tempfile.mkstemp(suffix=".mp4")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        cmd = [ffmpeg(), "-v", "error", "-i", path, "-vf", f"scale={w}:{h}:flags=bicubic,format=gray", "-f", "rawvideo", "-pix_fmt", "gray", "-"]
        p = subprocess.run(cmd, capture_output=True, timeout=300)
    finally:
        os.unlink(path)
    if p.returncode or not p.stdout:
        raise BadInput("control.video_b64 could not be read as an mp4")
    frames = np.frombuffer(p.stdout, dtype=np.uint8)
    if frames.size % (w * h):
        raise BadInput("control.video_b64 decoded to a partial frame")
    frames = frames.reshape(-1, h, w)
    return frames[pick(len(frames), n)].copy()


def first_frame(data, w, h):
    """An image → PIL RGB w×h, cropped to fill (centred)."""
    from PIL import Image
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception:  # noqa: BLE001
        raise BadInput("image_b64 is not an image")
    im = im.convert("RGB")
    scale = max(w / im.width, h / im.height)
    im = im.resize((max(w, round(im.width * scale)), max(h, round(im.height * scale))), Image.LANCZOS)
    left, top = (im.width - w) // 2, (im.height - h) // 2
    return im.crop((left, top, left + w, top + h))


def reference_image(data, i):
    """A reference image → PIL RGB, at most 1280 px on its long side; transparency becomes white (VACE's references
    are subjects on white). Fitting to the frame is diffusers' (letterboxed on white, never cropped)."""
    from PIL import Image
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception:  # noqa: BLE001
        raise BadInput(f"reference_images_b64[{i}] is not an image")
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
        im = Image.alpha_composite(bg, im)
    im = im.convert("RGB")
    if max(im.size) > 1280:
        k = 1280 / max(im.size)
        im = im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))), Image.LANCZOS)
    return im


def b64(value, what):
    if not isinstance(value, str) or not value.strip():
        raise BadInput(f"{what} is required")
    if value.startswith("data:"):
        value = value.split(",", 1)[-1]
    try:
        return base64.b64decode(value, validate=False)
    except (binascii.Error, ValueError):
        raise BadInput(f"{what} is not base64")


def number(b, key, lo, hi, integer=False):
    v = b.get(key)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or (integer and int(v) != v):
        raise BadInput(f"{key} must be {'a whole number' if integer else 'a number'} from {lo} to {hi}")
    if not lo <= v <= hi:
        raise BadInput(f"{key} must be from {lo} to {hi} (got {v})")
    return int(v) if integer else float(v)


def validate(b):
    """The request body → what a job needs. BadInput (400) names what is wrong."""
    if not isinstance(b, dict):
        raise BadInput("the body must be a JSON object")
    name = b.get("model", "video")
    if name not in NAMES:
        raise BadInput(f"model must be video or video-depth (got {str(name)[:40]})")
    prompt = b.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise BadInput("prompt is required")
    if len(prompt) > 4000:
        raise BadInput("prompt is longer than 4000 characters")
    neg = b.get("negative_prompt")
    if neg is not None and not isinstance(neg, str):
        raise BadInput("negative_prompt must be text")
    seconds = number(b, "seconds", 1, 10)
    fps = number(b, "fps", 8, 24, integer=True)
    size = b.get("size")
    if size not in SIZES:
        raise BadInput('size must be "832x480" (draft) or "1280x720" (finish)')
    seed = b.get("seed")
    if seed is None:
        seed = secrets.randbelow(2**31)
    elif isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 2**63:
        raise BadInput("seed must be a whole number from 0")
    control = b.get("control")
    if name == "video-depth" and control is None:
        raise BadInput("video-depth needs control: {type: \"depth\", video_b64, format}")
    w, h = SIZES[size]
    frames = max(1, round(seconds * fps))
    req = {"prompt": prompt.strip(), "negative_prompt": (neg or "").strip() or NEGATIVE, "seconds": seconds, "fps": fps,
           "size": size, "seed": seed, "frames": frames, "steps": STEPS[size], "control": None, "image": None,
           "refs": None, "label": read_label(b.get("label"))}
    if control is not None:
        if not isinstance(control, dict):
            raise BadInput("control must be an object")
        if control.get("type") != "depth":
            raise BadInput('control.type must be "depth"')
        fmt = control.get("format")
        if fmt not in ("mp4", "png16-zip"):
            raise BadInput('control.format must be "mp4" or "png16-zip"')
        data = b64(control.get("video_b64"), "control.video_b64")
        req["control"] = depth_from_mp4(data, w, h, frames) if fmt == "mp4" else depth_from_png16_zip(data, w, h, frames)
    if b.get("image_b64") is not None:
        req["image"] = first_frame(b64(b.get("image_b64"), "image_b64"), w, h)
    refs = b.get("reference_images_b64")
    if refs is not None:
        if not isinstance(refs, list) or not 1 <= len(refs) <= MAX_REFS:
            raise BadInput(f"reference_images_b64 must be a list of 1 to {MAX_REFS} images")
        req["refs"] = [reference_image(b64(r, f"reference_images_b64[{i}]"), i) for i, r in enumerate(refs)]
    return req


# ── The AI label, burned into every frame ───────────────────────────────────────────────────────────────────────
# Thread's Studio Cast (a made-real take with a real person, with recorded consent) asks for it and keeps the file only
# when the job says label_burned: true. The look is Thread's own mark (src/identity/aiLabel.ts, labelBox/drawLabel): a
# dark rounded pill with a white rim, a yellow four-point spark and the words, in a corner, sized to the frame. It is
# drawn once per job and composited into every frame after decoding, before encoding; the words also go into the
# mp4's metadata (comment, description). The camera server (camera_server.py) uses the same code.

LABEL_POSITIONS = ("bottom-right", "bottom-left", "top-right", "top-left")
LABEL_FONTS = ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", "/System/Library/Fonts/Helvetica.ttc",
               "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")


def read_label(v):
    """The request's `label` → {text, position, metadata}, or None when there is none. BadInput names what is wrong."""
    if v is None or v is False:
        return None
    if v is True:
        v = {}
    if not isinstance(v, dict):
        raise BadInput("label must be an object {text?, position?, every_frame?, metadata?}")
    text = v.get("text", "AI-generated")
    if not isinstance(text, str) or not text.strip() or len(text) > 120:
        raise BadInput("label.text must be text of 1 to 120 characters")
    position = v.get("position", "bottom-right")
    if position not in LABEL_POSITIONS:
        raise BadInput("label.position must be one of " + ", ".join(LABEL_POSITIONS))
    if v.get("every_frame", True) is not True:
        raise BadInput("label.every_frame can only be true: the label goes on every frame")
    meta = v.get("metadata")
    if meta is not None and (not isinstance(meta, str) or len(meta) > 500):
        raise BadInput("label.metadata must be text of at most 500 characters")
    clean = lambda t: "".join(ch for ch in t if ch.isprintable()).strip()
    return {"text": clean(text), "position": position, "metadata": clean(meta) if meta else None}


def _label_font(size):
    from PIL import ImageFont
    for f in LABEL_FONTS:
        if os.path.exists(f):
            try:
                return ImageFont.truetype(f, size)
            except OSError:
                continue
    return ImageFont.load_default(size=size)


def label_box(w, h, position, text_width):
    """Thread's labelBox: the mark's box on a w×h frame (a corner, inset, sized to the frame)."""
    font = max(11, round(min(w, h) * 0.034))
    pad = round(font * 0.55)
    inset = round(min(w, h) * 0.025) + 2
    bw = min(w - inset * 2, round(text_width(font) + pad * 2 + font * 1.1))
    bh = round(font + pad * 1.4)
    x = inset if position.endswith("left") else w - inset - bw
    y = inset if position.startswith("top") else h - inset - bh
    return {"x": x, "y": y, "w": bw, "h": bh, "font": font, "pad": pad}


def label_mark(w, h, label):
    """The mark for a w×h frame: (x, y, rgb float32 (bh, bw, 3), alpha float32 (bh, bw, 1)). Drawn at 4× and reduced,
    so its edges and words are smooth."""
    import numpy as np
    from PIL import Image, ImageDraw
    text = label["text"]
    k = 4
    # The words are measured at the size they are drawn (4×), so the pill holds all of them: measured at 1× the box
    # came out a few pixels short and the last letter was cut ("AI-generate", seen on chroma1-hd's first picture)
    b = label_box(w, h, label["position"], lambda f: _label_font(f * k).getlength(text) / k)
    f = _label_font(b["font"] * k)
    im = Image.new("RGBA", (b["w"] * k, b["h"] * k), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    r = b["h"] * k / 2
    rim = max(1, round(b["font"] * 0.08 * k))
    d.rounded_rectangle((0, 0, b["w"] * k - 1, b["h"] * k - 1), radius=r, fill=(17, 17, 20, 209), outline=(255, 255, 255, 217), width=rim)
    cx, cy, sp = (b["pad"] + b["font"] * 0.4) * k, b["h"] * k / 2, b["font"] * 0.42 * k
    star = []  # the four-point spark: quadratic curves through the centre, as Thread draws it
    for (x0, y0), (x1, y1) in (((0, -sp), (sp, 0)), ((sp, 0), (0, sp)), ((0, sp), (-sp, 0)), ((-sp, 0), (0, -sp))):
        for i in range(12):
            t = i / 12
            star.append((cx + (1 - t) ** 2 * x0 + t ** 2 * x1, cy + (1 - t) ** 2 * y0 + t ** 2 * y1))
    d.polygon(star, fill=(250, 204, 21, 255))
    tx = (b["pad"] + b["font"] * 1.1) * k
    room = b["w"] * k - tx - b["pad"] * k
    while text and f.getlength(text) > room + k:  # as fillText's maxWidth: never past the pill (a pixel of rounding kept)
        text = text[:-1]
    d.text((tx, cy + 0.5 * k), text, font=f, fill=(255, 255, 255, 255), anchor="lm")
    im = im.resize((b["w"], b["h"]), Image.LANCZOS)
    a = np.asarray(im, dtype=np.float32) / 255.0
    return b["x"], b["y"], a[..., :3] * 255.0, a[..., 3:4]


class Labeller:
    """Composites the mark into frames; counts what it did, so label_burned is said only when every frame has it."""

    def __init__(self, w, h, label):
        self.label = label
        self.x, self.y, self.rgb, self.alpha = label_mark(w, h, label)
        self.n = 0

    def __call__(self, frame):
        """One uint8 (h, w, 3) frame → a copy with the mark. Always a copy: the camera server writes a frame twice at
        24 fps (and holds the last), and the mark must not be blended into the same pixels twice."""
        import numpy as np
        frame = np.array(frame, dtype=np.uint8, copy=True)
        bh, bw = self.alpha.shape[:2]
        sub = frame[self.y:self.y + bh, self.x:self.x + bw].astype(np.float32)
        frame[self.y:self.y + bh, self.x:self.x + bw] = np.clip(sub * (1 - self.alpha) + self.rgb * self.alpha + 0.5, 0, 255).astype(np.uint8)
        self.n += 1
        return frame

    def all(self, frames):
        for i in range(len(frames)):
            frames[i] = self(frames[i])
        return frames

    def ffmpeg_args(self):
        words = self.label["metadata"] or self.label["text"]
        return ["-metadata", f"comment={words}", "-metadata", f"description={words}"]


# ── Jobs ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def _run_on_device(job):
    global _last_used
    req = job.req

    def on_step(i, steps):
        if job.cancel.is_set():
            raise Cancelled()
        job.progress = 0.05 + 0.9 * i / steps

    pipe = pipeline()
    job.progress = 0.05
    try:
        frames = render(pipe, req, on_step)
    finally:
        if DEVICE == "mps":
            import torch
            torch.mps.empty_cache()
    if job.cancel.is_set():
        raise Cancelled()
    job.progress = 0.97
    extra = ()
    if req.get("label"):
        w, h = SIZES[req["size"]]
        shape = getattr(frames[0], "shape", None) if len(frames) else None
        if shape is not None and len(shape) == 3:   # the frames' own size (a server whose decoder doubles the size, x2)
            h, w = int(shape[0]), int(shape[1])
        mark = Labeller(w, h, req["label"])
        frames = mark.all(frames)
        if mark.n != len(frames):
            raise RuntimeError("the AI label did not reach every frame")
        extra = mark.ffmpeg_args()
    data = encode_mp4(frames, req["fps"], extra)
    job.label_burned = bool(req.get("label"))
    _last_used = time.time()
    return data


# How long a queued job waits for another server's job to let go of the Mac-wide lock before it fails in words (a stuck or
# very long job elsewhere must not leave this one "queued, 0 %" for ever). 0 waits for ever.
LOCK_WAIT_S = float(os.environ.get("MUX_VIDEO_LOCK_WAIT_S", "1200"))


def lock_holder(path=None):
    """Who holds the Mac-wide video lock, in words ("magi-2-preview's job video_… (pid 123) for 41 min"), or None. The
    holder writes `<lock>.holder` when it takes the lock; a record whose process is gone says nothing."""
    path = path or GPU_LOCK
    try:
        with open(path + ".holder") as f:
            h = json.load(f)
        os.kill(int(h["pid"]), 0)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    mins = max(0, (time.time() - float(h.get("since") or time.time())) / 60)
    return f"{h.get('server') or 'another video server'}'s job {h.get('job') or '?'} (pid {h['pid']}) for {mins:.0f} min"


def _write_holder(path, job):
    try:
        tmp = f"{path}.holder.{os.getpid()}"
        with open(tmp, "w") as f:
            json.dump({"pid": os.getpid(), "server": MODEL, "job": job.id, "since": time.time()}, f)
        os.replace(tmp, path + ".holder")
    except OSError:
        pass


def _clear_holder(path):
    try:
        with open(path + ".holder") as f:
            if json.load(f).get("pid") != os.getpid():
                return
        os.remove(path + ".holder")
    except (OSError, ValueError):
        pass


@contextlib.contextmanager
def gpu_lock(job, path=None, wait_s=None):
    """Hold the Mac-wide video lock while the job runs; wait (the job stays queued, its `waiting` says for whom) while
    another server's job has it, for at most `wait_s` (LOCK_WAIT_S): then the job fails with type gpu_busy and the
    holder named. Yields False if the job was cancelled or gave up while it waited."""
    path = path or GPU_LOCK
    wait_s = LOCK_WAIT_S if wait_s is None else wait_s
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    t0 = time.time()
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if job.cancel.is_set() or job.status != "queued":
                    yield False
                    return
                who = lock_holder(path) or "another video server's job"
                job.waiting = f"waiting for the Mac's video GPU, held by {who}"
                if wait_s and time.time() - t0 >= wait_s:
                    print(f"job {job.id} gave up on the video lock after {wait_s:.0f} s", file=sys.stderr, flush=True)
                    job.end("failed", {"type": "gpu_busy", "message": f"waited {wait_s / 60:.0f} min for the Mac's video GPU and gave up: "
                                       f"it is held by {who}; try again when that job has ended"})
                    yield False
                    return
                time.sleep(0.5)
        job.waiting = None
        _write_holder(path, job)
        try:
            yield True
        finally:
            _clear_holder(path)
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def run(job):
    with _gpu, gpu_lock(job) as mine:
        if not mine or job.status != "queued":  # cancelled while it waited
            return
        job.status = "running"
        try:
            data = on_device(_run_on_device, job)
            if job.cancel.is_set():
                raise Cancelled()
            job.content = data
            job.progress = 1.0
            job.end("succeeded")
        except Cancelled:
            job.end("cancelled")
        except Exception as e:  # noqa: BLE001 – the caller gets the reason; never the prompt or the media
            msg = str(e)[:300] or type(e).__name__
            kind = "out_of_memory" if isinstance(e, MemoryError) or "out of memory" in msg.lower() else "server_error"
            print(f"job {job.id} failed: {type(e).__name__}", file=sys.stderr, flush=True)
            job.end("failed", {"type": kind, "message": msg})


def worker():
    while True:
        job = _queue.get()
        try:
            run(job)
        finally:
            _queue.task_done()


def submit(req):
    with _jobs_lock:
        waiting = sum(1 for j in _jobs.values() if j.status in ("queued", "running"))
        if waiting >= MAX_QUEUE:
            return None
        job = Job(req)
        _jobs[job.id] = job
    _queue.put(job)
    return job


def cancel(job):
    if job.status in ("queued", "running"):
        job.cancel.set()
        if job.status == "queued":
            job.end("cancelled")
        else:
            # The device stops at its next step; the job says so now, and its content never comes.
            job.status = "cancelled"
    return job


def get(job_id):
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job and job.finished and time.time() - job.finished > KEEP_S:
            del _jobs[job_id]
            return None
        return job


def reap():
    with _jobs_lock:
        for jid in [j.id for j in _jobs.values() if j.finished and time.time() - j.finished > KEEP_S]:
            del _jobs[jid]


def loaded():
    return _pipe is not None


def active_jobs():
    """Jobs accepted and not ended: mux's memory governor never unloads while there is one."""
    return sum(1 for j in list(_jobs.values()) if j.status in ("queued", "running"))


def idle_watch():
    while True:
        time.sleep(30)
        reap()
        if _pipe is not None and time.time() - _last_used > IDLE_MIN * 60 and _gpu.acquire(blocking=False):
            try:
                if _pipe is not None and time.time() - _last_used > IDLE_MIN * 60:
                    on_device(let_go)
            finally:
                _gpu.release()


# ── HTTP ─────────────────────────────────────────────────────────────────────────────────────────────────────────

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, status, obj):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status, message, kind=None):
        self._send(status, {"error": {"message": message, "type": kind or ("invalid_request_error" if status < 500 else "server_error")}})

    def _path(self):
        return self.path.split("?")[0].rstrip("/")

    def do_GET(self):
        path = self._path()
        if path in ("", "/health", "/v1/models"):
            return self._send(200, {"object": "list", "data": [{"id": MODEL, "object": "model", "loaded": loaded(), "busy": bool(active_jobs()) or _gpu.locked(),
                                                                "queued": sum(1 for j in list(_jobs.values()) if j.status == "queued"),
                                                                **({"need_gb": NEED_GB} if NEED_GB and not loaded() else {}),
                                                                **mux_governed.health(_last_used, active_jobs())}]})
        parts = path.split("/")  # ["", "v1", "videos", id, ("content")]
        if len(parts) in (4, 5) and parts[1:3] == ["v1", "videos"]:
            job = get(parts[3])
            if not job:
                return self._error(404, "no such video (or it expired: videos are kept 1 hour)", "not_found")
            if len(parts) == 4:
                return self._send(200, job.view())
            if parts[4] == "content":
                if job.status != "succeeded" or job.content is None:
                    return self._error(409, f"the video is {job.status}, not ready", "not_ready")
                self.send_response(200)
                self.send_header("content-type", "video/mp4")
                self.send_header("content-length", str(len(job.content)))
                self.end_headers()
                self.wfile.write(job.content)
                return
        self._error(404, "not found", "not_found")

    def do_POST(self):
        path = self._path()
        try:
            length = int(self.headers.get("content-length") or 0)
        except ValueError:
            return self._error(400, "bad content-length")
        if length > MAX_BODY:
            self.close_connection = True
            return self._error(413, f"the body is over {MAX_BODY // 1024 // 1024} MB", "request_too_large")
        raw = self.rfile.read(length) if length else b""
        if path == "/admin/unload":  # mux's memory governor: let the model go now, never mid-job (server/mux_governed.py)
            return self._send(*mux_governed.unload(_gpu, loaded, lambda: on_device(let_go), jobs=active_jobs, name=MODEL))
        parts = path.split("/")
        if path == "/v1/videos/generations":
            try:
                b = json.loads(raw or b"{}")
            except ValueError:
                return self._error(400, "the body is not JSON")
            try:
                req = validate(b)
            except BadInput as e:
                return self._error(400, str(e))
            except Exception as e:  # noqa: BLE001
                return self._error(400, f"the input could not be read: {str(e)[:200]}")
            job = submit(req)
            if job is None:
                return self._error(429, f"{MAX_QUEUE} videos are already waiting or running; try again later", "queue_full")
            return self._send(202, {"id": job.id, "object": "video", "status": job.status, "model": MODEL})
        if len(parts) == 5 and parts[1:3] == ["v1", "videos"] and parts[4] == "cancel":
            job = get(parts[3])
            if not job:
                return self._error(404, "no such video (or it expired)", "not_found")
            cancel(job)
            return self._send(200, {"id": job.id, "status": job.status})
        self._error(404, "not found", "not_found")

    def log_message(self, *_):
        pass


def start(port=PORT):
    """The server and its threads; serve_forever() is the caller's (tests run it on a thread)."""
    threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=idle_watch, daemon=True).start()
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    if "--warm" in sys.argv:  # deploy/video.sh: load once to check the weights, then exit
        on_device(pipeline)
        sys.exit(0)
    print(f"video on 127.0.0.1:{PORT}: {MODEL} ({DEVICE}), steps {STEPS}, idle {IDLE_MIN:g} min, kept {KEEP_S / 60:g} min", file=sys.stderr, flush=True)
    start().serve_forever()
