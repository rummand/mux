"""Video upscaling for mux: Kandinsky 6.0 VSR 2.0 (2-step distilled) in MLX, through Shuttrr — route `video-upscale`.

What it is, its licence and what was measured: docs/video-upscale.md. In short: kandinskylab's video super-resolution
model (MIT), the 1.4B SR DiT distilled to 2 evaluations per tile with its KVAE video VAE and x2 / x4 latent upscalers,
run by Shuttrr's MLX port (sarthakrawool/shuttrr, MIT, adapter `kandinsky-vsr`). A clip in, the same clip 2x or 4x its
size out, sharper, with the source's sound copied over. The iPhone chain: FastH3 Omni portrait drawn 2x (704x1280) →
this, x2 → 1408x2560.

The queue, the Mac-wide GPU lock (one video job on this Mac at a time, across the video servers), the memory governor's
/health fields and /admin/unload, the job API and the AI label are video_server.py's; this file is only the model.
Each job runs Shuttrr's worker (`python -m shutter.worker`, JSON lines on stdin/stdout) as a child process: the weights
load for the job and every byte goes back to macOS when it ends, a cancel is a kill, a crash fails one job.

No mark by default, as on mux's other video routes: the clip carries the AI label, in every frame and the mp4's
metadata, only when the request asks for one (`label`). Without a label Shuttrr's own mp4 (H.264 crf 14, the source's
audio copied) is returned as it is; with one, its frames are marked and written again with the same audio.

Runs in ~/.mux/singularity-venv (the same Shuttrr pin as video-h3) on 127.0.0.1:8335 (launchd com.mux.video-upscale,
deploy/video-upscale.sh).

  POST /v1/videos/upscale {model: "video-upscale", video_b64 (an mp4 or mov, at most 361 frames), factor: 2 | 4
       (default 2), seed?, label?}                     → 202 {id, status: "queued", model}
       The output's long side is at most 2560 (704x1280 x2 = 1408x2560; x4 takes a clip up to 640 on its long side).
       video_url and source_video_id are resolved by mux's gateway (server/src/router/video.ts), which sends video_b64.
  GET  /v1/videos/{id}  → as video_server.py (size is the output's), plus stats once it is done
  GET  /v1/videos/{id}/content, POST /v1/videos/{id}/cancel → as video_server.py
"""
import importlib.util, json, os, re, shutil, signal, subprocess, sys, tempfile, threading, time

here = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("video_server", os.path.join(here, "video_server.py"))
vs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vs)

PORT = int(os.environ.get("MUX_UPSCALE_PORT", "8335"))
MODEL = os.environ.get("MUX_UPSCALE_MODEL", "kandinsky-vsr-2")
ROUTE = os.environ.get("MUX_UPSCALE_ROUTE", "video-upscale")
MODEL_DIR = os.path.expanduser(os.environ.get("MUX_UPSCALE_DIR", "~/.mux/models/kandinsky-6.0-vsr-2.0-distilled2steps"))
SHUTTER_HOME = os.path.expanduser(os.environ.get("MUX_UPSCALE_HOME", "~/.mux/shuttrr-upscale-home"))
SHUTTER_MODEL = os.environ.get("MUX_UPSCALE_SHUTTER_MODEL", "kandinsky-vsr-2.0")   # the id in SHUTTER_HOME/config.json
WORKER = [os.environ.get("MUX_UPSCALE_PYTHON", sys.executable), "-m", "shutter.worker"]
DEPLOY = "deploy/video-upscale.sh"
# Shuttrr's own choices, passed on: dense attention (diffusers' order), the canvas decode, the memory plan picked by what
# macOS can give now (full → lean → tight; refused in words when even tight cannot fit)
ATTENTION = os.environ.get("MUX_UPSCALE_ATTENTION", "dense")
MEMORY = os.environ.get("MUX_UPSCALE_MEMORY", "auto")
MIN_FREE_GB = float(os.environ.get("MUX_UPSCALE_MIN_FREE_GB", "16"))
MAX_SWAP_GB = float(os.environ.get("MUX_UPSCALE_MAX_SWAP_GB", "40"))
MAX_SWAP_GROWTH_GB = float(os.environ.get("MUX_UPSCALE_MAX_SWAP_GROWTH_GB", "4"))
WAIT_MEM_S = float(os.environ.get("MUX_UPSCALE_WAIT_MEM_S", "900"))
TIMEOUT_S = float(os.environ.get("MUX_UPSCALE_TIMEOUT_S", "5400"))
FACTORS = (2, 4)
MAX_FRAMES = 361        # Shuttrr's cap (15 s at 24 fps); the model was trained on 5 s clips
MAX_LONG_SIDE = 2560    # the output's long side: 1408x2560 is the iPhone chain's
MIN_SIDE = 64
NAMES = {ROUTE, MODEL}

vs.MODEL, vs.NAMES = MODEL, NAMES
vs.DEVICE = "mlx"  # video_server's PyTorch housekeeping (MPS cache) does not apply: the work is in a child process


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
    try:
        seconds = float((info.get("format") or {}).get("duration") or 0) or frames / fps
    except ValueError:
        seconds = frames / fps
    w, h = int(v.get("width") or 0), int(v.get("height") or 0)
    return {"width": w, "height": h, "fps": fps, "frames": frames, "seconds": round(seconds, 3),
            "has_audio": any(s.get("codec_type") == "audio" for s in info.get("streams", []))}


def read_factor(v):
    if v is None:
        return 2
    if isinstance(v, str) and re.fullmatch(r"\s*[xX]?\s*[24]\s*[xX]?\s*", v):
        v = int(re.sub(r"\D", "", v))
    if isinstance(v, bool) or v not in FACTORS:
        raise vs.BadInput("factor must be 2 or 4")
    return int(v)


def validate(b):
    if not isinstance(b, dict):
        raise vs.BadInput("the body must be a JSON object")
    name = b.get("model", ROUTE)
    if name not in NAMES:
        raise vs.BadInput(f"model must be {ROUTE} (got {str(name)[:40]})")
    for gw in ("video_url", "source_video_id"):
        if b.get(gw) is not None:
            raise vs.BadInput(f"{gw} is read by mux's gateway: send the request to mux (POST /v1/videos/upscale), or send video_b64 here")
    for other in ("prompt", "reference_images_b64", "image_b64", "control", "camera"):
        if b.get(other) is not None:
            raise vs.BadInput(f"{ROUTE} makes a clip bigger and takes no {other}: send video_b64 and factor")
    factor = read_factor(b.get("factor"))
    seed = b.get("seed")
    if seed is None:
        seed = vs.secrets.randbelow(2**31)
    elif isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 2**31:
        raise vs.BadInput("seed must be a whole number from 0 to 2^31 - 1")
    label = vs.read_label(b.get("label"))
    data = vs.b64(b.get("video_b64"), "video_b64 (the clip to upscale)")
    if not data:
        raise vs.BadInput("video_b64 is empty")
    fd, path = tempfile.mkstemp(prefix="mux-upscale-in-", suffix=".mp4")
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    try:
        info = probe(path)
        if info["frames"] < 1:
            raise vs.BadInput("the clip has no frames")
        if info["frames"] > MAX_FRAMES:
            raise vs.BadInput(f"the clip has {info['frames']} frames; {ROUTE} takes at most {MAX_FRAMES} "
                              f"({MAX_FRAMES / info['fps']:.1f} s at its {info['fps']:g} fps): cut it shorter")
        w, h = info["width"], info["height"]
        if min(w, h) < MIN_SIDE:
            raise vs.BadInput(f"the clip is {w}x{h}; {ROUTE} needs at least {MIN_SIDE} pixels on each side")
        ow, oh = w * factor, h * factor
        if max(ow, oh) > MAX_LONG_SIDE:
            most = MAX_LONG_SIDE // factor
            raise vs.BadInput(f"x{factor} would make this {w}x{h} clip {ow}x{oh}; the output is at most {MAX_LONG_SIDE} on its "
                              f"long side, so x{factor} takes a clip up to {most} on its long side"
                              + (" (try factor 2)" if factor == 4 and max(w, h) * 2 <= MAX_LONG_SIDE else ""))
    except BaseException:
        os.unlink(path)
        raise
    return {"input_path": path, "input": info, "factor": factor, "seed": seed, "label": label,
            "seconds": info["seconds"], "fps": round(info["fps"], 3), "size": f"{ow}x{oh}", "stats": {}}


# ── The model: one Shuttrr worker per job ───────────────────────────────────────────────────────────────────────

def load_pipeline():
    """Nothing stays loaded between jobs; this only checks that the weights and the engine are where they should be."""
    for sub in ("transformer", "vae", "latent_upscaler", "scheduler"):
        if not os.path.isdir(os.path.join(MODEL_DIR, sub)):
            raise RuntimeError(f"the Kandinsky VSR 2.0 weights are missing ({os.path.basename(MODEL_DIR)}/{sub}): run {DEPLOY}")
    if not os.path.isfile(os.path.join(SHUTTER_HOME, "config.json")):
        raise RuntimeError(f"Shuttrr's config is missing: run {DEPLOY}")
    return "shutter.worker"


def let_go():
    vs._pipe = None


def request_for(req, out_path):
    i = req["input"]
    return {"model": SHUTTER_MODEL, "prompt": "", "width": i["width"], "height": i["height"], "frames": min(i["frames"], MAX_FRAMES),
            "fps": i["fps"], "seed": req["seed"], "output": out_path, "inputs": {"video": req["input_path"]},
            "params": {"upscale_factor": req["factor"], "attention": ATTENTION, "memory": MEMORY, "decode": "canvas",
                       "seed": req["seed"]}}


def wait_for_memory(job):
    """Wait (the job at its start) until macOS can hand out MIN_FREE_GB; MemoryError after WAIT_MEM_S."""
    t_wait = time.time()
    while True:
        have = vs.available_gb()
        if not (MIN_FREE_GB and have is not None and have < MIN_FREE_GB):
            return
        if time.time() - t_wait >= WAIT_MEM_S:
            raise MemoryError(f"only {have:.0f} GB free on this Mac; {ROUTE} wants {MIN_FREE_GB:g} GB: try again when other models have been let go")
        if job.cancel.is_set():
            raise vs.Cancelled()
        time.sleep(5)


def swap_gb():
    try:
        out = subprocess.run(["sysctl", "-n", "vm.swapusage"], capture_output=True, text=True, timeout=5).stdout
        m = re.search(r"used = ([\d.]+)([MG])", out)
        return float(m.group(1)) / (1024 if m.group(2) == "M" else 1) if m else None
    except Exception:  # noqa: BLE001
        return None


def footprint_gb(pid):
    try:
        out = subprocess.run(["footprint", "-p", str(pid), "-f", "bytes", "--noCategories"], capture_output=True, text=True, timeout=10).stdout
        m = re.search(r"Footprint: (\d+) B", out)
        if m:
            return int(m.group(1)) / 1024**3
    except Exception:  # noqa: BLE001
        pass
    return None


def upscale(job, tmp):
    """Run Shuttrr's worker on the clip; the path of the mp4 it wrote. Cancel kills it."""
    req = job.req
    out_path = os.path.join(tmp, "out.mp4")
    env = {**os.environ, "HF_HUB_OFFLINE": "1", "PYTHONUNBUFFERED": "1", "SHUTTER_HOME": SHUTTER_HOME}
    proc = subprocess.Popen(WORKER, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
                            cwd=tmp, start_new_session=True)
    state = {"progress": 0.0, "stage": "", "done": None, "failed": None, "tail": []}

    def send(msg):
        proc.stdin.write((json.dumps(msg) + "\n").encode())
        proc.stdin.flush()

    def read_events():
        for raw in proc.stdout:
            try:
                ev = json.loads(raw)
            except ValueError:
                continue
            kind = ev.get("ev")
            if kind == "progress":
                state["progress"] = float(ev.get("progress") or 0)
                state["stage"] = str(ev.get("stage") or "")[:80]
            elif kind == "done":
                state["done"] = ev.get("result") or {}
            elif kind == "failed":
                state["failed"] = ev

    def read_log():
        for raw in proc.stderr:
            line = raw.decode("utf-8", "replace").strip()
            if line:
                state["tail"] = (state["tail"] + [line])[-6:]

    t0 = time.time()
    swap0 = swap_gb()
    peak = 0.0
    try:
        for target in (read_events, read_log):
            threading.Thread(target=target, daemon=True).start()
        send({"op": "hello"})
        send({"op": "run", "id": "mux", "job": {"id": "mux", "request": request_for(req, out_path)}, "work_dir": tmp})
        last_mem = 0.0
        while state["done"] is None and state["failed"] is None:
            if proc.poll() is not None:
                break
            if job.cancel.is_set():
                raise vs.Cancelled()
            job.progress = 0.05 + 0.85 * state["progress"]
            if time.time() - last_mem > 3:
                last_mem = time.time()
                g = footprint_gb(proc.pid)
                if g:
                    peak = max(peak, g)
                swap = swap_gb()
                if MAX_SWAP_GB and swap is not None and swap0 is not None and swap > MAX_SWAP_GB and swap - swap0 > MAX_SWAP_GROWTH_GB:
                    raise MemoryError(f"stopped: this clip pushed the Mac {swap - swap0:.0f} GB further into swap ({swap:.0f} GB, over {MAX_SWAP_GB:g})")
            if time.time() - t0 > TIMEOUT_S:
                raise RuntimeError(f"the upscale took over {TIMEOUT_S / 60:g} minutes and was stopped")
            time.sleep(0.5)
        time.sleep(0.2)
        result = state["done"]
        if result is not None:
            peak = max(peak, (result.get("peak_bytes") or 0) / 1024**3)
        i = req["input"]
        print(f"upscale {i['width']}x{i['height']} x{req['factor']} {i['frames']} frames: {time.time() - t0:.0f} s, peak {peak:.1f} GB, "
              f"{'done' if result is not None else 'failed'}", file=sys.stderr, flush=True)
        if result is None or not os.path.exists(out_path):
            fail = state["failed"] or {}
            words = str(fail.get("error") or " | ".join(state["tail"][-3:]))[-300:]
            if fail.get("memory_refused") or re.search(r"out of memory|insufficient memory|more than this Mac|\[metal::malloc\]", words, re.I) \
                    or proc.returncode == -signal.SIGKILL:
                raise MemoryError("the Mac ran out of memory for this clip: " + words)
            raise RuntimeError(f"Shuttrr stopped: {words}")
        req["stats"].update({"seconds": round(time.time() - t0, 1), "peak_gb": round(peak, 1), "factor": req["factor"],
                             "input_size": f"{i['width']}x{i['height']}", "frames": int(result.get("frames") or i["frames"]),
                             "memory_plan": result.get("memory_plan"), "precision": result.get("precision")})
        if result.get("notes"):
            req["stats"]["notes"] = [str(n)[:200] for n in result["notes"]][:4]
        return out_path
    finally:
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            proc.wait(timeout=30)


def dims(path):
    p = subprocess.run([ffprobe(), "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0", path],
                       capture_output=True, text=True, timeout=60)
    w, h = (int(x) for x in p.stdout.strip().split(",")[:2])
    return w, h


def labelled(path, req, tmp):
    """Shuttrr's clip with the AI label in every frame and the mp4's metadata, its audio kept; the mp4's bytes."""
    import numpy as np
    w, h = dims(path)
    fps = req["fps"]
    p = subprocess.run([vs.ffmpeg(), "-v", "error", "-i", path, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, timeout=1200)
    if p.returncode:
        raise RuntimeError("the clip Shuttrr wrote could not be read back")
    frames = np.frombuffer(p.stdout, dtype=np.uint8)
    n = frames.size // (w * h * 3)
    if not n:
        raise RuntimeError("Shuttrr wrote an empty clip")
    frames = frames[: n * w * h * 3].reshape(n, h, w, 3).copy()
    mark = vs.Labeller(w, h, req["label"])
    frames = mark.all(frames)
    if mark.n != len(frames):
        raise RuntimeError("the AI label did not reach every frame")
    video = vs.encode_mp4(frames, fps, mark.ffmpeg_args())
    del frames
    v, out = os.path.join(tmp, "v.mp4"), os.path.join(tmp, "labelled.mp4")
    with open(v, "wb") as f:
        f.write(video)
    q = subprocess.run([vs.ffmpeg(), "-v", "error", "-y", "-i", v, "-i", path, "-map", "0:v", "-map", "1:a?", "-c", "copy",
                        "-map_metadata", "0", "-movflags", "+faststart", out], capture_output=True, timeout=600)
    if q.returncode:
        raise RuntimeError("ffmpeg could not put the sound back: " + q.stderr.decode("utf-8", "replace")[-300:])
    with open(out, "rb") as f:
        return f.read()


def _run_on_device(job):
    """One job: wait for memory, Shuttrr's worker, the label when asked; the mp4's bytes."""
    req = job.req
    tmp = tempfile.mkdtemp(prefix="mux-upscale-")
    try:
        vs.pipeline()
        job.progress = 0.02
        wait_for_memory(job)
        job.progress = 0.05
        out = upscale(job, tmp)
        if job.cancel.is_set():
            raise vs.Cancelled()
        job.progress = 0.95
        w, h = dims(out)
        req["stats"]["output_size"] = f"{w}x{h}"
        if req.get("label"):
            data = labelled(out, req, tmp)
            job.label_burned = True
        else:
            with open(out, "rb") as f:
                data = f.read()
        vs._last_used = time.time()
        return data
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        try:
            os.unlink(req["input_path"])
        except OSError:
            pass
        vs._pipe = None   # nothing is held between jobs


# A job keeps its stats (seconds, peak memory, the sizes) for its status after the request is dropped; a job that
# ends without running (cancelled in the queue) drops its input file
_job_init, _job_view, _job_end = vs.Job.__init__, vs.Job.view, vs.Job.end


def _init(self, req):
    _job_init(self, req)
    self.stats = req.get("stats")
    self.factor = req.get("factor")


def _view(self):
    out = _job_view(self)
    out["factor"] = self.factor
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
    if job is None:   # the queue is full: the clip is not kept
        try:
            os.unlink(req["input_path"])
        except OSError:
            pass
    return job


vs.submit = submit


class Handler(vs.Handler):
    """video_server's handler, answering POST /v1/videos/upscale (its generations path says where to go)."""

    def do_POST(self):
        path = self._path()
        if path == "/v1/videos/generations":
            self.rfile.read(int(self.headers.get("content-length") or 0) or 0)
            return self._error(400, f"{ROUTE} makes a clip bigger: POST /v1/videos/upscale with video_b64 and factor")
        if path == "/v1/videos/upscale":
            self.path = "/v1/videos/generations"
        return super().do_POST()


vs.Handler = Handler


def start(port=PORT):
    return vs.start(port)


if __name__ == "__main__":
    print(f"{ROUTE} on 127.0.0.1:{PORT}: {MODEL} (Shuttrr worker, {os.path.basename(MODEL_DIR)}), "
          f"needs {MIN_FREE_GB:g} GB free", file=sys.stderr, flush=True)
    start().serve_forever()
