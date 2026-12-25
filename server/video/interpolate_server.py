"""Frame interpolation for mux: RIFE 4.25 in MLX — route `video-interpolate` (docs/video-interpolate.md).

A clip in (any video route's output, or the caller's own), the same clip at a higher frame rate out: 16 fps Wan or
24 fps LTX/H3 to 48, 50 or 60 fps, its sound copied over. RIFE (hzwer's Practical-RIFE 4.25, MIT) through the MLX port
xocialize/rife-mlx (MIT) with mlx-community/RIFE-4.25's weights (MIT, 23 MB). Small and quick next to the video models:
it makes no new content, only the frames between two that exist.

**The AI label is burned into every frame and cannot be turned off** (a request without `label` gets the default
"AI-generated" mark; `label: false` is refused): the output is a new encode of AI video, so it carries the mark again.

The queue, the Mac-wide GPU lock, the job API and the label are video_server.py's. Each job runs rife_worker.py as a
child process in ~/.mux/video-interpolate-venv: the model loads for the job, a cancel is a kill, a crash fails one job.
127.0.0.1:8342 (launchd com.mux.video-interpolate, deploy/must-haves.sh).

  POST /v1/videos/interpolate {model: "video-interpolate", video_b64 (mp4 or mov), fps? (24–120: the output's frame
       rate, default 2x the source's) | factor? (2 | 2.5 | 3 | 4), scale? (RIFE's flow scale 0.25–1.0; default 1.0, 0.5
       above 2048 on the long side), label?}       → 202 {id, status: "queued", model}
       video_url and source_video_id are resolved by mux's gateway (server/src/router/video.ts), which sends video_b64.
  GET  /v1/videos/{id}, /content, POST /v1/videos/{id}/cancel → as video_server.py (stats once it is done)
"""
import importlib.util, json, os, re, shutil, signal, subprocess, sys, tempfile, threading, time

here = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("video_server", os.path.join(here, "video_server.py"))
vs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vs)

PORT = int(os.environ.get("MUX_INTERP_PORT", "8342"))
MODEL = os.environ.get("MUX_INTERP_MODEL", "rife-4.25")
ROUTE = os.environ.get("MUX_INTERP_ROUTE", "video-interpolate")
WEIGHTS = os.path.expanduser(os.environ.get("MUX_INTERP_WEIGHTS", "~/.mux/models/rife-4.25"))
WORKER = [os.environ.get("MUX_INTERP_PYTHON", sys.executable), os.environ.get("MUX_INTERP_WORKER", os.path.join(here, "rife_worker.py"))]
DEPLOY = "deploy/must-haves.sh"
TIMEOUT_S = float(os.environ.get("MUX_INTERP_TIMEOUT_S", "3600"))
MAX_IN_FRAMES = 361          # 15 s at 24 fps, as video-upscale
MAX_OUT_FRAMES = 1200        # 20 s at 60 fps
MAX_OUT_FRAMES_BIG = 300     # above 2048 on the long side: every frame is held for the label (~25 MB a 4K frame)
MAX_LONG_SIDE = 3840
FACTORS = (2, 2.5, 3, 4)
NAMES = {ROUTE, MODEL}

vs.MODEL, vs.NAMES = MODEL, NAMES
vs.DEVICE = "mlx"   # the work is in a child process


def ffprobe():
    exe = shutil.which("ffprobe")
    if exe:
        return exe
    sibling = os.path.join(os.path.dirname(vs.ffmpeg()), "ffprobe")
    if os.path.exists(sibling):
        return sibling
    raise RuntimeError("ffprobe is missing (brew install ffmpeg)")


def probe(path):
    """{width, height, fps, frames, has_audio, seconds} of a clip (BadInput when it is not one)."""
    p = subprocess.run([ffprobe(), "-v", "error", "-count_packets", "-show_streams", "-show_format", "-of", "json", path],
                       capture_output=True, text=True, timeout=120)
    try:
        info = json.loads(p.stdout or "{}")
        v = next(s for s in info.get("streams", []) if s.get("codec_type") == "video")
    except (ValueError, StopIteration):
        raise vs.BadInput("video_b64 is not a video (no video stream in it)")
    num, _, den = str(v.get("avg_frame_rate") or v.get("r_frame_rate") or "24/1").partition("/")
    try:
        fps = float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        fps = 0.0
    if not 1 <= fps <= 120:
        fps = 24.0
    frames = next((int(v[k]) for k in ("nb_read_packets", "nb_frames") if str(v.get(k, "")).isdigit()), 0)
    w, h = int(v.get("width") or 0), int(v.get("height") or 0)
    return {"width": w, "height": h, "fps": round(fps, 3), "frames": frames, "seconds": round(frames / fps, 3) if fps else 0,
            "has_audio": any(s.get("codec_type") == "audio" for s in info.get("streams", []))}


def read_label(v):
    if v is False:
        raise vs.BadInput(f"label cannot be turned off on {ROUTE}: every clip carries the AI label")
    return vs.read_label({} if v is None or v is True else v)


def validate(b):
    if not isinstance(b, dict):
        raise vs.BadInput("the body must be a JSON object")
    name = b.get("model", ROUTE)
    if name not in NAMES:
        raise vs.BadInput(f"model must be {ROUTE} (got {str(name)[:40]})")
    for gw in ("video_url", "source_video_id"):
        if b.get(gw) is not None:
            raise vs.BadInput(f"{gw} is read by mux's gateway: send the request to mux (POST /v1/videos/interpolate), or send video_b64 here")
    for other in ("prompt", "reference_images_b64", "image_b64", "control", "camera", "loras"):
        if b.get(other) is not None:
            raise vs.BadInput(f"{ROUTE} adds frames between a clip's frames and takes no {other}: send video_b64 and fps (or factor)")
    if b.get("fps") is not None and b.get("factor") is not None:
        raise vs.BadInput("send fps or factor, not both")
    factor = b.get("factor")
    if factor is not None and (isinstance(factor, bool) or factor not in FACTORS):
        raise vs.BadInput("factor must be 2, 2.5, 3 or 4")
    fps_out = None if b.get("fps") is None else vs.number(b, "fps", 24, 120)
    scale = b.get("scale")
    if scale is not None and (isinstance(scale, bool) or scale not in (0.25, 0.5, 1, 1.0)):
        raise vs.BadInput("scale must be 0.25, 0.5 or 1.0")
    label = read_label(b.get("label"))
    data = vs.b64(b.get("video_b64"), "video_b64 (the clip to interpolate)")
    if not data:
        raise vs.BadInput("video_b64 is empty")
    fd, path = tempfile.mkstemp(prefix="mux-interp-in-", suffix=".mp4")
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    try:
        info = probe(path)
        n, src = info["frames"], info["fps"]
        if n < 2:
            raise vs.BadInput("the clip needs at least 2 frames")
        if n > MAX_IN_FRAMES:
            raise vs.BadInput(f"the clip has {n} frames; {ROUTE} takes at most {MAX_IN_FRAMES}: cut it shorter")
        w, h = info["width"], info["height"]
        if max(w, h) > MAX_LONG_SIDE or min(w, h) < 64:
            raise vs.BadInput(f"the clip is {w}x{h}; {ROUTE} takes 64 to {MAX_LONG_SIDE} pixels a side")
        fps = fps_out if fps_out is not None else src * (factor or 2)
        if fps > 120:
            raise vs.BadInput(f"that would be {fps:g} fps from this {src:g} fps clip; at most 120")
        if fps <= src:
            raise vs.BadInput(f"fps must be more than the clip's own {src:g}")
        if fps / src > 4:
            raise vs.BadInput(f"at most 4x the clip's own {src:g} fps")
        out_n = int((n - 1) * fps / src + 1e-9) + 1
        cap = MAX_OUT_FRAMES_BIG if max(w, h) > 2048 else MAX_OUT_FRAMES
        if out_n > cap:
            raise vs.BadInput(f"that would be {out_n} frames; at most {cap} at {w}x{h}: cut the clip shorter or ask fewer fps")
        if scale is None:
            scale = 0.5 if max(w, h) > 2048 else 1.0
    except BaseException:
        os.unlink(path)
        raise
    return {"input_path": path, "input": info, "fps": round(fps, 3), "out_frames": out_n, "scale": float(scale), "label": label,
            "seconds": info["seconds"], "size": f"{w}x{h}", "stats": {}}


def load_pipeline():
    if not os.path.isfile(os.path.join(WEIGHTS, "model.safetensors")):
        raise RuntimeError(f"RIFE 4.25's weights are not on the internal disk ({os.path.basename(WEIGHTS)}): run {DEPLOY}")
    return "rife_worker"


def let_go():
    vs._pipe = None


_BAR = re.compile(r"(\d+)/(\d+) \[")


def interpolate(job, tmp):
    req, i = job.req, job.req["input"]
    out_path = os.path.join(tmp, "out.mp4")
    cmd = [*WORKER, req["input_path"], out_path, "--src-fps", f"{i['fps']:g}", "--fps", f"{req['fps']:g}", "--frames", str(i["frames"]),
           "--size", f"{i['width']}x{i['height']}", "--scale", f"{req['scale']:g}", "--weights", WEIGHTS, "--ffmpeg", vs.ffmpeg()]
    env = {**os.environ, "HF_HUB_OFFLINE": "1", "PYTHONUNBUFFERED": "1"}
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, cwd=tmp, start_new_session=True)
    state = {"frac": 0.0, "tail": []}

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
                m = _BAR.search(line)
                if m:
                    state["frac"] = int(m.group(1)) / max(1, int(m.group(2)))
                elif line:
                    state["tail"] = (state["tail"] + [line])[-6:]

    t0 = time.time()
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    try:
        while proc.poll() is None:
            if job.cancel.is_set():
                raise vs.Cancelled()
            job.progress = 0.05 + 0.8 * state["frac"]
            if time.time() - t0 > TIMEOUT_S:
                raise RuntimeError(f"the interpolation took over {TIMEOUT_S / 60:g} minutes and was stopped")
            time.sleep(0.2)
        reader.join(timeout=5)
        if proc.returncode or not os.path.exists(out_path):
            raise RuntimeError(f"RIFE stopped (exit {proc.returncode}): {' | '.join(state['tail'][-3:])[-300:]}")
        req["stats"].update({"seconds": round(time.time() - t0, 1), "fps": req["fps"], "input_fps": i["fps"],
                             "frames": req["out_frames"], "input_frames": i["frames"], "scale": req["scale"]})
        return out_path
    finally:
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            proc.wait(timeout=30)


def labelled(path, req, tmp):
    """RIFE's clip with the AI label in every frame and the mp4's metadata, the source's sound put back; the bytes."""
    import numpy as np
    i = req["input"]
    w, h = i["width"], i["height"]
    p = subprocess.run([vs.ffmpeg(), "-v", "error", "-i", path, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, timeout=1200)
    if p.returncode:
        raise RuntimeError("the clip RIFE wrote could not be read back")
    frames = np.frombuffer(p.stdout, dtype=np.uint8)
    n = frames.size // (w * h * 3)
    if not n:
        raise RuntimeError("RIFE wrote an empty clip")
    frames = frames[: n * w * h * 3].reshape(n, h, w, 3).copy()
    mark = vs.Labeller(w, h, req["label"])
    frames = mark.all(frames)
    if mark.n != len(frames):
        raise RuntimeError("the AI label did not reach every frame")
    video = vs.encode_mp4(frames, req["fps"], mark.ffmpeg_args())
    del frames
    v, out = os.path.join(tmp, "v.mp4"), os.path.join(tmp, "labelled.mp4")
    with open(v, "wb") as f:
        f.write(video)
    q = subprocess.run([vs.ffmpeg(), "-v", "error", "-y", "-i", v, "-i", req["input_path"], "-map", "0:v", "-map", "1:a?", "-c", "copy",
                        "-map_metadata", "0", "-shortest", "-movflags", "+faststart", out], capture_output=True, timeout=600)
    if q.returncode:
        raise RuntimeError("ffmpeg could not put the sound back: " + q.stderr.decode("utf-8", "replace")[-300:])
    with open(out, "rb") as f:
        return f.read()


def _run_on_device(job):
    req = job.req
    tmp = tempfile.mkdtemp(prefix="mux-interp-")
    try:
        vs.pipeline()
        job.progress = 0.05
        out = interpolate(job, tmp)
        if job.cancel.is_set():
            raise vs.Cancelled()
        job.progress = 0.9
        data = labelled(out, req, tmp)
        job.label_burned = True
        vs._last_used = time.time()
        return data
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        try:
            os.unlink(req["input_path"])
        except OSError:
            pass
        vs._pipe = None


_job_init, _job_view, _job_end = vs.Job.__init__, vs.Job.view, vs.Job.end


def _init(self, req):
    _job_init(self, req)
    self.stats = req.get("stats")
    self.label_asked = True   # the label is always burned here: the job says label_burned


def _view(self):
    out = _job_view(self)
    if self.status == "succeeded" and self.stats:
        out["stats"] = dict(self.stats)
    return out


def _end(self, status, error=None):
    path = (self.req or {}).get("input_path")
    if path and status == "cancelled" and self.status == "queued":
        try:
            os.unlink(path)
        except OSError:
            pass
    _job_end(self, status, error)


vs.Job.__init__, vs.Job.view, vs.Job.end = _init, _view, _end
vs.validate, vs.load_pipeline, vs.let_go, vs._run_on_device = validate, load_pipeline, let_go, _run_on_device
_submit = vs.submit


def submit(req):
    job = _submit(req)
    if job is None:
        try:
            os.unlink(req["input_path"])
        except OSError:
            pass
    return job


vs.submit = submit


class Handler(vs.Handler):
    """video_server's handler, answering POST /v1/videos/interpolate."""

    def do_POST(self):
        path = self._path()
        if path == "/v1/videos/generations":
            self.rfile.read(int(self.headers.get("content-length") or 0) or 0)
            return self._error(400, f"{ROUTE} adds frames to a clip: POST /v1/videos/interpolate with video_b64 and fps")
        if path == "/v1/videos/interpolate":
            self.path = "/v1/videos/generations"
        return super().do_POST()


vs.Handler = Handler


def start(port=PORT):
    return vs.start(port)


if __name__ == "__main__":
    print(f"{ROUTE} on 127.0.0.1:{PORT}: {MODEL} (RIFE 4.25 MLX, {os.path.basename(WEIGHTS)})", file=sys.stderr, flush=True)
    start().serve_forever()
