"""Text to video with sound for mux: MAGI-2 preview (Sand AI) in MLX, through Shuttrr — route `video-magi-2`.

What it is, its licences and what was measured: docs/video-magi-2.md. In short: Sand AI's MAGI-2 preview (a mixture-of-
experts audio-video DiT, Apache-2.0), in SarthakRawool's MLX build (experts NVFP4 as colinb83 repacked them, the rest
bf16; audio decoder Stable Audio Open 1.0 under the Stability AI Community License), run by Shuttrr's magi2 adapter
(sarthakrawool/shuttrr, MIT). One prompt → a 10 s clip at 12.5 fps (125 frames) with a 44.1 kHz stereo track made with
the picture. 10 s is the only length the model makes. Text only: Shuttrr does not port the model's image-to-video.

Everything but the request and the worker's request is singularity_server.py's (one Shuttrr worker per job, the memory
wait, the swap guard, the soundtrack kept as AAC, stats) and video_server.py's (the job API, the Mac-wide GPU lock, the AI
label in every frame and the metadata when the request asks for one with `label`).

  POST /v1/videos/generations {model: "video-magi-2", prompt (a sentence, or Sand AI's structured JSON caption),
       size? ("WxH", multiples of 16 from 128 to 1088; default 448x256), steps? (20–100, default 30), seed?,
       negative_prompt?, video_guidance? (0–30, 5), audio_guidance? (0–30, 7), seconds? (10 only), audio? (true),
       label?}                                         → 202 {id, status: "queued", model}
  GET  /v1/videos/{id}, /content, POST /cancel        → as video_server.py, plus stats {seconds, peak_gb}

Runs in ~/.mux/singularity-venv (deploy/video-magi2.sh) on 127.0.0.1:8348 (launchd com.mux.video-magi-2).
"""
import importlib.util, os, sys

os.environ.setdefault("MUX_SINGULARITY_PORT", "8348")
os.environ.setdefault("MUX_SINGULARITY_MODEL", "magi-2-preview")
os.environ.setdefault("MUX_SINGULARITY_ROUTE", "video-magi-2")
os.environ.setdefault("MUX_SINGULARITY_DIR", "~/.mux/models/magi-2-preview-mlx-lowmem")
os.environ.setdefault("MUX_SINGULARITY_HOME", "~/.mux/shuttrr-magi2-home")
os.environ.setdefault("MUX_SINGULARITY_SHUTTER_MODEL", "magi2-preview")
os.environ.setdefault("MUX_SINGULARITY_STEPS", "30")  # measured: 448x256 at 30 steps took 53 min; 896x512 at 50 ~7 h
os.environ.setdefault("MUX_SINGULARITY_WHAT", "MAGI-2 preview")
os.environ.setdefault("MUX_SINGULARITY_DEPLOY", "deploy/video-magi2.sh")
os.environ.setdefault("MUX_SINGULARITY_LABEL", "com.mux.video-magi-2")
os.environ.setdefault("MUX_SINGULARITY_TIMEOUT_S", "10800")
os.environ["MUX_SINGULARITY_X2"] = "off"
os.environ["MUX_SINGULARITY_SIZES"] = os.environ.get("MUX_MAGI2_DEFAULT_SIZE", "448x256")
os.environ["MUX_SINGULARITY_DEFAULT_SIZE"] = os.environ["MUX_SINGULARITY_SIZES"]

here = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("singularity_server", os.path.join(here, "singularity_server.py"))
ss = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ss)
vs = ss.vs

FPS = 12.5
FRAMES = 125
SECONDS = 10
DEFAULT_SIZE = ss.DEFAULT_SIZE
MIN_SIDE, MAX_SIDE = 128, 1088
NAMES = ss.NAMES | {"magi-2", "video-magi2"}
vs.NAMES = NAMES


def parse_size(size):
    try:
        w, h = (int(v) for v in str(size).lower().split("x"))
    except ValueError:
        raise vs.BadInput('size must be "WxH", e.g. "896x512"')
    if w % 16 or h % 16 or min(w, h) < MIN_SIDE or max(w, h) > MAX_SIDE:
        raise vs.BadInput(f"size: width and height must be multiples of 16 from {MIN_SIDE} to {MAX_SIDE} (got {w}x{h})")
    return w, h


def guidance(b, key, default):
    v = b.get(key, default)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 30:
        raise vs.BadInput(f"{key} must be a number from 0 to 30")
    return float(v)


def validate(b):
    if not isinstance(b, dict):
        raise vs.BadInput("the body must be a JSON object")
    name = b.get("model", ss.ROUTE)
    if name not in NAMES:
        raise vs.BadInput(f"model must be {ss.ROUTE} (got {str(name)[:40]})")
    prompt = b.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise vs.BadInput("prompt is required")
    if len(prompt) > 8000:
        raise vs.BadInput("prompt is longer than 8000 characters")
    neg = b.get("negative_prompt")
    if neg is not None and (not isinstance(neg, str) or len(neg) > 2000):
        raise vs.BadInput("negative_prompt must be text of at most 2000 characters")
    seconds = b.get("seconds", SECONDS)
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or seconds != SECONDS:
        raise vs.BadInput(f"seconds: MAGI-2 preview makes {SECONDS} s clips only")
    for unsupported in ("reference_images_b64", "image_b64", "control", "camera", "x2"):
        if b.get(unsupported) is not None:
            raise vs.BadInput(f"{ss.ROUTE} takes a prompt only (no {unsupported}): MAGI-2's image-to-video is not ported to the Mac")
    size = str(b.get("size", DEFAULT_SIZE))
    w, h = parse_size(size)
    size = f"{w}x{h}"
    ss.SIZES[size] = (w, h)   # the same dict as video_server's SIZES (the label's frame size)
    steps = b.get("steps", ss.STEPS)
    if isinstance(steps, bool) or not isinstance(steps, int) or not 20 <= steps <= 100:
        raise vs.BadInput("steps must be a whole number from 20 to 100 (30 by default: on this Mac 448x256 at 30 steps takes ~53 min, and 896x512 at 50 runs past the 3 h job limit)")
    seed = b.get("seed")
    if seed is None:
        seed = vs.secrets.randbelow(2**31)
    elif isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 2**31:
        raise vs.BadInput("seed must be a whole number from 0 to 2^31 - 1")
    audio = b.get("audio", True)
    if not isinstance(audio, bool):
        raise vs.BadInput("audio must be true or false")
    return {"prompt": prompt.strip(), "negative_prompt": (neg or "").strip(), "seconds": SECONDS, "fps": FPS,
            "size": size, "seed": seed, "steps": steps, "frames": FRAMES, "references": [], "audio": audio,
            "video_guidance": guidance(b, "video_guidance", 5.0), "audio_guidance": guidance(b, "audio_guidance", 7.0),
            "label": vs.read_label(b.get("label")), "stats": {}}


def load_pipeline():
    """Nothing stays loaded between jobs; this only checks the weights and Shuttrr's config are where they should be."""
    if not os.path.isfile(os.path.join(ss.MODEL_DIR, "shuttrr.json")):
        raise RuntimeError(f"the MAGI-2 weights are missing ({os.path.basename(ss.MODEL_DIR)}): run {ss.DEPLOY}")
    if not os.path.isfile(os.path.join(ss.SHUTTER_HOME, "config.json")):
        raise RuntimeError(f"Shuttrr's config is missing: run {ss.DEPLOY}")
    return "shutter.worker"


def request_for(req, refs, out_path):
    w, h = ss.SIZES[req["size"]]
    return {"model": ss.SHUTTER_MODEL, "prompt": req["prompt"], "negative_prompt": req["negative_prompt"],
            "width": w, "height": h, "frames": FRAMES, "fps": FPS, "duration_s": SECONDS, "steps": req["steps"],
            "seed": req["seed"], "output": out_path, "inputs": {},
            "params": {"video_guidance": req["video_guidance"], "audio_guidance": req["audio_guidance"],
                       "residency": "stream"}}


ss.request_for, ss.load_pipeline = request_for, load_pipeline
vs.validate, vs.load_pipeline = validate, load_pipeline


def start(port=ss.PORT):
    return vs.start(port)


if __name__ == "__main__":
    print(f"{ss.ROUTE} on 127.0.0.1:{ss.PORT}: {ss.MODEL} (Shuttrr worker, {os.path.basename(ss.MODEL_DIR)}), "
          f"needs {ss.MIN_FREE_GB:g} GB free", file=sys.stderr, flush=True)
    start().serve_forever()
