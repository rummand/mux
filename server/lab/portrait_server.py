"""Thread Lab's portrait animation (docs/lab.md, docs/personalive.md): PersonaLive (GVCLab, CVPR 2026) on PyTorch MPS.

One portrait and a driving face (a video, or a Performer take of ARKit tracks rendered first by the scene server) become a
512×512 talking-head clip with the AI label burned into every frame. Before any GPU work: the subject must be stated
(`"fictional"` or `{consent_id}`), the portrait must hold exactly one face (OpenCV's YuNet), and the Mac's own vision model
must judge the person an adult (refused when under 18 or unsure).

PersonaLive's own streaming wrapper (`src/wrapper.py`, the one its webcam demo runs) is used as is for the model: four
frames in, four frames out, the reference fused once. What is changed for MPS is done here, not in its files: the device
is "mps", xFormers is never asked for (diffusers' scaled-dot-product attention instead), TensorRT is not used, and the
driving frames are cut and resampled with ffmpeg (no decord on macOS).

Runs in ~/.mux/lab-personalive-venv (deploy/lab-personalive.sh) on 127.0.0.1:8337, launchd com.mux.lab-portrait.
  POST /v1/lab/portrait            → 202 {id: "portrait_…", object: "lab.portrait", status, model}
  GET  /v1/lab/portrait/{id}       → {id, object, status, progress, stage?, error?, label_burned, stats?}
  GET  /v1/lab/portrait/{id}/video → video/mp4
  POST /v1/lab/portrait/{id}/cancel
  python portrait_server.py --bench PORTRAIT DRIVING OUT.mp4 [frames]   the model alone, with times (deploy's measure)
"""
import base64, hashlib, importlib.util, io, json, os, subprocess, sys, tempfile, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from lab_jobs import BadInput, Server, Spec, b64_bytes  # noqa: E402

_vs_spec = importlib.util.spec_from_file_location("video_server", os.path.join(os.path.dirname(HERE), "video", "video_server.py"))
video_server = importlib.util.module_from_spec(_vs_spec)
_vs_spec.loader.exec_module(video_server)

PORT = int(os.environ.get("MUX_PORTRAIT_PORT", "8337"))
MODEL = os.environ.get("MUX_PORTRAIT_MODEL", "personalive")
CODE = os.path.expanduser(os.environ.get("MUX_PORTRAIT_CODE", "~/.mux/lab/personalive"))
WEIGHTS = os.path.expanduser(os.environ.get("MUX_PORTRAIT_WEIGHTS", "~/.mux/models/personalive/pretrained_weights/personalive"))
BASE = os.path.expanduser(os.environ.get("MUX_PORTRAIT_BASE", "~/.mux/models/sd-image-variations-diffusers"))
VAE = os.path.expanduser(os.environ.get("MUX_PORTRAIT_VAE", "~/.mux/models/sd-vae-ft-mse"))
YUNET = os.path.expanduser(os.environ.get("MUX_PORTRAIT_YUNET", "~/.mux/models/yunet/face_detection_yunet_2023mar.onnx"))
DEVICE = os.environ.get("MUX_PORTRAIT_DEVICE", "mps")
DTYPE = os.environ.get("MUX_PORTRAIT_DTYPE", "fp16")
SCENE = os.environ.get("MUX_PORTRAIT_SCENE", "http://127.0.0.1:8319/v1")
MUX_URL = os.environ.get("MUX_PORTRAIT_MUX", "http://127.0.0.1:7070/v1")
VISION_KEY_FILE = os.path.expanduser(os.environ.get("MUX_PORTRAIT_VISION_KEY_FILE", "~/.mux/lab-checks.key"))
VISION_MODEL = os.environ.get("MUX_PORTRAIT_VISION_MODEL", "vision")
AGE_CHECK = os.environ.get("MUX_PORTRAIT_AGE_CHECK", "vision")   # "vision" (always, in service); "off" only for --bench
SIZE = 512
MAX_SECONDS = 10
MAX_PORTRAIT = 16 * 1024 * 1024
MAX_DRIVING = 60 * 1024 * 1024


def _pil():
    from PIL import Image, ImageOps
    return Image, ImageOps


# ── checks: the face and the age ─────────────────────────────────────────────────────────────────────────────────

def faces(rgb):
    """Faces in an RGB uint8 picture with OpenCV's YuNet: [(x, y, w, h, score)], best first."""
    import cv2
    h, w = rgb.shape[:2]
    s = min(1.0, 1280 / max(h, w))
    small = cv2.resize(rgb, (max(1, round(w * s)), max(1, round(h * s)))) if s < 1 else rgb
    det = cv2.FaceDetectorYN.create(YUNET, "", (small.shape[1], small.shape[0]), 0.7, 0.3, 50)
    _, found = det.detect(cv2.cvtColor(small, cv2.COLOR_RGB2BGR))
    out = []
    for f in (found if found is not None else []):
        x, y, fw, fh = (float(v) / s for v in f[:4])
        out.append((x, y, fw, fh, float(f[-1])))
    return sorted(out, key=lambda f: -f[4])


def square_around(rgb, face, scale=2.4, up=0.12):
    """A square crop centred a little above the face (head and shoulders, as PersonaLive's references), SIZE×SIZE;
    the picture is padded by edge-replication where the square runs off it."""
    import numpy as np
    from PIL import Image
    x, y, w, h = face[:4]
    side = max(w, h) * scale
    cx, cy = x + w / 2, y + h / 2 - h * up
    x0, y0 = round(cx - side / 2), round(cy - side / 2)
    s = round(side)
    H, W = rgb.shape[:2]
    pad = max(0, -x0, -y0, x0 + s - W, y0 + s - H)
    if pad:
        rgb = np.pad(rgb, ((pad, pad), (pad, pad), (0, 0)), mode="edge")
        x0, y0 = x0 + pad, y0 + pad
    crop = rgb[y0:y0 + s, x0:x0 + s]
    return np.asarray(Image.fromarray(crop).resize((SIZE, SIZE), Image.LANCZOS))


def ask_age(jpeg):
    """The Mac's vision model on the portrait: (verdict, estimate_years, why). verdict "adult" only when it is sure the
    person is 18 or over; anything else (a minor, unsure, no answer, an error) is "refuse"."""
    try:
        key = open(VISION_KEY_FILE).read().strip()
    except OSError:
        return "refuse", None, "the age check can't run: no key for this Mac's vision route (deploy/lab-personalive.sh makes it)"
    prompt = ("You check the age of a person in a picture before it is animated. Look at the face. Answer with JSON only, "
              'no other words: {"faces": <number of human faces>, "age_low": <youngest plausible age in years>, '
              '"age_high": <oldest plausible age>, "estimate": <best estimate>, "sure": <true if you are confident the person '
              'is an adult of 18 or more, false otherwise>}. A drawn, rendered or generated face is judged the same way as a photo.')
    body = {"model": VISION_MODEL, "max_tokens": 200, "temperature": 0,
            "messages": [{"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()}},
                {"type": "text", "text": prompt}]}]}
    try:
        r = urllib.request.Request(MUX_URL + "/chat/completions", data=json.dumps(body).encode(), method="POST",
                                   headers={"authorization": "Bearer " + key, "content-type": "application/json"})
        with urllib.request.urlopen(r, timeout=180) as res:
            text = json.loads(res.read())["choices"][0]["message"]["content"] or ""
    except Exception as e:  # noqa: BLE001
        return "refuse", None, f"the age check couldn't ask the vision model ({type(e).__name__})"
    return read_age(text)


def read_age(text):
    """The vision model's answer → (verdict, estimate, why). Pure: tested without a model."""
    import re
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        j = json.loads(m.group(0)) if m else None
    except ValueError:
        j = None
    if not isinstance(j, dict):
        return "refuse", None, "the age check got no readable answer, so it can't say the person is an adult"
    try:
        low, est = float(j.get("age_low")), float(j.get("estimate", j.get("age_low")))
    except (TypeError, ValueError):
        return "refuse", None, "the age check got no age, so it can't say the person is an adult"
    if j.get("faces") not in (1, "1"):
        return "refuse", est, "the age check saw no single face"
    if low < 18 or est < 18:
        return "refuse", est, f"the person may be under 18 (estimated {est:.0f}, as young as {low:.0f}): portraits of minors are refused"
    if j.get("sure") is not True:
        return "refuse", est, "the age check isn't sure the person is 18 or over, so it is refused"
    return "adult", est, None


# ── the driving face ────────────────────────────────────────────────────────────────────────────────────────────

def ffmpeg():
    return video_server.ffmpeg()


SCALE = "scale='if(gt(iw,ih),min(1024,iw),-2)':'if(gt(iw,ih),-2,min(1024,ih))'"


def video_frames(data, fps, seconds):
    """Video bytes → uint8 frames (n, h, w, 3) at fps, at most `seconds` long, scaled to fit 1024 on the long side."""
    import numpy as np
    Image, _ = _pil()
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "in")
        with open(src, "wb") as f:
            f.write(data)
        first = subprocess.run([ffmpeg(), "-v", "error", "-i", src, "-frames:v", "1", "-vf", SCALE, "-f", "image2pipe", "-vcodec", "png", "-"],
                               capture_output=True, timeout=60)
        if first.returncode or not first.stdout:
            raise BadInput("driving.video_b64 could not be read as a video: " + first.stderr.decode("utf-8", "replace")[-160:])
        w, h = Image.open(io.BytesIO(first.stdout)).size
        p = subprocess.run([ffmpeg(), "-v", "error", "-i", src, "-t", str(seconds), "-vf", f"fps={fps},{SCALE}",
                            "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, timeout=300)
        if p.returncode:
            raise BadInput("driving.video_b64 could not be read as a video: " + p.stderr.decode("utf-8", "replace")[-160:])
    n = len(p.stdout) // (w * h * 3)
    if n < 4:
        raise BadInput("driving: the clip is shorter than four frames at that fps")
    return np.frombuffer(p.stdout[: n * w * h * 3], dtype=np.uint8).reshape(n, h, w, 3)


def render_take(take, job):
    """A Performer take of ARKit tracks → the grey Performer's face as an mp4, by the scene server on this Mac."""
    body = json.dumps({"take": take, "size": "512x512", "framing": "face", "quality": "draft"}).encode()
    try:
        r = urllib.request.Request(SCENE + "/scenes/performances", data=body, method="POST", headers={"content-type": "application/json"})
        with urllib.request.urlopen(r, timeout=30) as res:
            pid = json.loads(res.read())["id"]
    except urllib.error.HTTPError as e:
        msg = e.read().decode("utf-8", "replace")
        try:
            msg = json.loads(msg)["error"]["message"]
        except Exception:  # noqa: BLE001
            pass
        if e.code < 500 and e.code != 429:
            raise BadInput("driving.take: " + msg[:300])
        raise RuntimeError(f"the scene server could not render the take (HTTP {e.code}): {msg[:200]}")
    except OSError as e:
        raise RuntimeError(f"the scene server (Performer renders) can't be reached: {e}")
    t0 = time.time()
    while True:
        try:
            job.step()
        except Exception:
            urllib.request.urlopen(urllib.request.Request(f"{SCENE}/scenes/performances/{pid}/cancel", method="POST"), timeout=10)
            raise
        with urllib.request.urlopen(f"{SCENE}/scenes/performances/{pid}", timeout=15) as res:
            s = json.loads(res.read())
        if s["status"] == "succeeded":
            break
        if s["status"] in ("failed", "cancelled"):
            raise RuntimeError("the Performer render " + s["status"] + ": " + ((s.get("error") or {}).get("message") or "")[:200])
        if time.time() - t0 > 900:
            raise RuntimeError("the Performer render took over 15 minutes")
        job.progress = max(job.progress, 0.05 + 0.15 * float(s.get("progress") or 0))
        time.sleep(2)
    with urllib.request.urlopen(f"{SCENE}/scenes/performances/{pid}/video", timeout=120) as res:
        return res.read()


# ── the model ───────────────────────────────────────────────────────────────────────────────────────────────────

_pipe = None


def load():
    """PersonaLive's streaming wrapper on DEVICE, from a config with this Mac's paths (its own YAML is relative)."""
    global _pipe
    if _pipe is not None:
        return _pipe
    import torch
    from omegaconf import OmegaConf
    if CODE not in sys.path:
        sys.path.insert(0, CODE)
    from src.wrapper import PersonaLive
    cfg = OmegaConf.load(os.path.join(CODE, "configs", "prompts", "personalive_online.yaml"))
    p = lambda n: os.path.join(WEIGHTS, n)
    cfg.update({"dtype": DTYPE, "vae_model_path": VAE, "image_encoder_path": os.path.join(BASE, "image_encoder"),
                "pretrained_base_model_path": BASE, "reference_unet_weight_path": p("reference_unet.pth"),
                "denoising_unet_path": p("denoising_unet.pth"), "pose_guider_path": p("pose_guider.pth"),
                "motion_encoder_path": p("motion_encoder.pth"), "temporal_module_path": p("temporal_module.pth"),
                "pose_encoder_path": p("motion_extractor.pth"),
                "inference_config": os.path.join(CODE, "configs", "inference", "inference_stage3.yaml")})
    fd, path = tempfile.mkstemp(suffix=".yaml")
    os.close(fd)
    OmegaConf.save(cfg, path)
    # PyTorch 2.6+ loads with weights_only=True by default; PersonaLive's .pth files and the base's .bin files are pinned
    # downloads written before that, read here as their authors read them
    torch_load = torch.load
    torch.load = lambda f, *a, **k: torch_load(f, *a, **{"weights_only": False, **k})
    try:
        torch.set_grad_enabled(False)
        _pipe = PersonaLive(type("A", (), {"config_path": path})(), device=DEVICE)
    finally:
        torch.load = torch_load
        os.unlink(path)
    return _pipe


def let_go():
    global _pipe
    _pipe = None
    import gc
    gc.collect()
    try:
        import torch
        if DEVICE == "mps":
            torch.mps.empty_cache()
    except Exception:  # noqa: BLE001
        pass


def peak_gb():
    try:
        import torch
        return round(torch.mps.driver_allocated_memory() / 1024 ** 3, 2) if DEVICE == "mps" else None
    except Exception:  # noqa: BLE001
        return None


def animate(portrait512, frames512, step=None, seed=None):
    """PersonaLive over the driving frames (n, 512, 512, 3), four at a time: uint8 frames out, and times."""
    import numpy as np
    import torch
    Image, _ = _pil()
    t0 = time.time()
    pipe = load()
    load_s = time.time() - t0
    pipe.reset()
    if seed is not None:
        pipe.generator.manual_seed(int(seed))
    t1 = time.time()
    pipe.fuse_reference(Image.fromarray(portrait512))
    fuse_s = time.time() - t1
    n = len(frames512) // 4 * 4
    out, first, chunks = [], None, []
    t2 = time.time()
    for i in range(0, n, 4):
        x = torch.from_numpy(np.ascontiguousarray(frames512[i:i + 4])).to(DEVICE).permute(0, 3, 1, 2).float() / 255.0 * 2 - 1
        tc = time.time()
        video = pipe.process_input(x.to(pipe.dtype))
        if DEVICE == "mps":
            torch.mps.synchronize()
        chunks.append(time.time() - tc)
        if first is None:
            first = time.time() - t1
        out.extend((np.clip(v, 0, 1) * 255 + 0.5).astype(np.uint8) for v in video)
        if step:
            step(len(out) / max(1, n))
    gen_s = time.time() - t2
    steady = chunks[2:] or chunks
    return np.stack(out), {"load_s": round(load_s, 1), "fuse_s": round(fuse_s, 2), "first_frame_s": round(first or 0, 2),
                           "gen_s": round(gen_s, 1), "gen_fps": round(len(out) / gen_s, 2) if gen_s else None,
                           "steady_fps": round(4 * len(steady) / sum(steady), 2) if steady else None,
                           "chunk_ms": round(1000 * sum(steady) / len(steady)) if steady else None}


# ── the service ─────────────────────────────────────────────────────────────────────────────────────────────────

def read_subject(v):
    if v == "fictional":
        return {"kind": "fictional"}
    if isinstance(v, dict) and isinstance(v.get("consent_id"), str) and 1 <= len(v["consent_id"].strip()) <= 128:
        return {"kind": "consent", "consent_id": v["consent_id"].strip()}
    raise BadInput('subject is required: "fictional" for an invented person, or {consent_id} for a real person who has '
                   "given consent; a real person's portrait without consent is refused", 403, "consent_required")


def read_take(t):
    if not isinstance(t, dict) or not isinstance(t.get("tracks"), dict):
        raise BadInput("driving.take must be {fps, seconds, tracks} (the Performer's take, docs/performer-render.md)")
    s = t.get("seconds")
    if not isinstance(s, (int, float)) or not 1 <= s <= MAX_SECONDS:
        raise BadInput("driving.take.seconds must be from 1 to 10")
    return t


class PortraitSpec(Spec):
    model, kind, prefix, obj, port = MODEL, "portrait", "portrait", "lab.portrait", PORT
    max_body = 120 * 1024 * 1024
    gpu_lock_path = os.path.expanduser(os.environ.get("MUX_VIDEO_GPU_LOCK", "~/.mux/run/video-gpu.lock"))
    need_gb = float(os.environ.get("MUX_PORTRAIT_NEED_GB", "14"))

    def validate(self, b):
        subject = read_subject(b.get("subject"))
        if b.get("label", None) is False:
            raise BadInput("label: false is refused: the AI label is always burned into every frame")
        try:
            label = video_server.read_label(b.get("label") or {})
        except video_server.BadInput as e:
            raise BadInput(str(e))
        portrait = b64_bytes(b.get("portrait_b64"), "portrait_b64", MAX_PORTRAIT)
        Image, ImageOps = _pil()
        try:
            im = ImageOps.exif_transpose(Image.open(io.BytesIO(portrait))).convert("RGB")
        except Exception:  # noqa: BLE001
            raise BadInput("portrait_b64 is not a picture (JPEG or PNG)")
        if min(im.size) < 128 or max(im.size) > 8192:
            raise BadInput("portrait_b64 must be from 128 to 8192 pixels a side")
        d = b.get("driving")
        if not isinstance(d, dict) or ("video_b64" in d) == ("take" in d):
            raise BadInput("driving is required: {video_b64} (a face video) or {take} (ARKit tracks for the Performer)")
        driving = {"video": b64_bytes(d["video_b64"], "driving.video_b64", MAX_DRIVING)} if "video_b64" in d else {"take": read_take(d["take"])}
        fps = b.get("fps", 16)
        if not isinstance(fps, int) or isinstance(fps, bool) or not 12 <= fps <= 30:
            raise BadInput("fps must be a whole number from 12 to 30")
        seconds = b.get("seconds")
        if seconds is not None and (not isinstance(seconds, (int, float)) or isinstance(seconds, bool) or not 1 <= seconds <= MAX_SECONDS):
            raise BadInput("seconds must be from 1 to 10")
        if b.get("size", "512x512") != "512x512":
            raise BadInput('size must be "512x512" (PersonaLive\'s only size)')
        seed = b.get("seed")
        if seed is not None and (not isinstance(seed, int) or isinstance(seed, bool)):
            raise BadInput("seed must be a whole number")
        return {"subject": subject, "label": label, "portrait": im, "portrait_sha256": hashlib.sha256(portrait).hexdigest(),
                "driving": driving, "fps": fps, "seconds": seconds, "seed": seed}

    def run(self, job):
        import numpy as np
        req = job.req
        t0 = time.time()
        job.step("checks", 0.01)
        rgb = np.asarray(req["portrait"])
        found = [f for f in faces(rgb) if f[4] >= 0.8]
        if len(found) != 1:
            raise BadInput("the portrait must show exactly one face" + (" (none found)" if not found else f" ({len(found)} found)"), 422, "no_face")
        ref = square_around(rgb, found[0])
        buf = io.BytesIO()
        _pil()[0].fromarray(ref).save(buf, "JPEG", quality=92)
        if AGE_CHECK != "off":
            verdict, est, why = ask_age(buf.getvalue())
            if verdict != "adult":
                raise BadInput(why, 422, "age_check")
        else:
            est = None
        job.extra["age_check"] = {"verdict": "adult", "estimate_years": est, "by": f"mux route {VISION_MODEL} (this Mac)"} if AGE_CHECK != "off" else {"verdict": "skipped"}
        job.step("driving", 0.04)
        seconds = req["seconds"] or MAX_SECONDS
        data = req["driving"].get("video") or render_take(req["driving"]["take"], job)
        if "take" in req["driving"]:
            seconds = min(seconds, float(req["driving"]["take"]["seconds"]))
        frames = video_frames(data, req["fps"], seconds)
        head = [f for f in faces(frames[0]) if f[4] >= 0.6] or [f for f in faces(frames[min(len(frames) - 1, req["fps"])]) if f[4] >= 0.6]
        if not head:
            raise BadInput("no face in the driving clip's first second", 422, "no_face")
        drive = np.stack([square_around(f, head[0]) for f in frames])   # one crop for the whole clip: the head moves in it
        job.step("animating", 0.2)
        out, times = animate(ref, drive, lambda p: job.step(None, 0.2 + 0.7 * p), req["seed"])
        job.step("encoding", 0.92)
        mark = video_server.Labeller(SIZE, SIZE, req["label"])
        out = mark.all(list(out))
        if mark.n != len(out):
            raise RuntimeError("the AI label did not reach every frame")
        mp4 = video_server.encode_mp4(np.stack(out), req["fps"], mark.ffmpeg_args())
        job.files["video"] = ("video/mp4", mp4)
        job.extra["label_burned"] = True
        job.extra["stats"] = {"seconds": round(time.time() - t0, 1), "frames": len(out), "fps": req["fps"], "size": "512x512",
                              "peak_gb": peak_gb(), **times, "age_check": job.extra.pop("age_check")}

    def loaded(self):
        return _pipe is not None

    def let_go(self):
        let_go()


def bench(portrait, driving, out, frames=64):
    """The model alone on files: prints times and memory (deploy/lab-personalive.sh --measure)."""
    import numpy as np
    Image, ImageOps = _pil()
    im = np.asarray(ImageOps.exif_transpose(Image.open(portrait)).convert("RGB"))
    f = faces(im)
    ref = square_around(im, f[0]) if f else np.asarray(Image.fromarray(im).resize((SIZE, SIZE)))
    fr = video_frames(open(driving, "rb").read(), 16, frames / 16 + 0.5)[:frames]
    h = faces(fr[0])
    drive = np.stack([square_around(x, h[0]) if h else np.asarray(Image.fromarray(x).resize((SIZE, SIZE))) for x in fr])
    t = time.time()
    video, times = animate(ref, drive)
    label = video_server.read_label({"metadata": "AI generated by mux · PersonaLive · an invented person"})
    mark = video_server.Labeller(SIZE, SIZE, label)
    side = np.concatenate([drive[: len(video)], np.stack(mark.all(list(video)))], axis=2)   # driving | result
    open(out, "wb").write(video_server.encode_mp4(side, 16, mark.ffmpeg_args()))
    print("MUX bench " + json.dumps({**times, "frames": len(video), "total_s": round(time.time() - t, 1), "peak_gb": peak_gb(),
                                     "faces_portrait": len(f), "faces_driving": len(h)}), flush=True)


if __name__ == "__main__":
    if "--bench" in sys.argv:
        a = sys.argv[sys.argv.index("--bench") + 1:]
        bench(a[0], a[1], a[2], int(a[3]) if len(a) > 3 else 64)
        sys.exit(0)
    Server(PortraitSpec()).serve().serve_forever()
