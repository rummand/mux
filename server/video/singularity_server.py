"""Reference video with sound for mux: MiniMax H3 Singularity V2 Ref2VA in MLX, through Shuttrr — route `video-singularity`.

What it is, its licence and what was measured: docs/video-singularity.md. In short: WAS's pruned int8 fine-tune of
MiniMax H3's reference-to-audio-video model (the community "Singularity V2"), converted to MLX int8 by SarthakRawool and
run by Shuttrr's engine (sarthakrawool/shuttrr, MIT). It makes a short clip, with its own soundtrack, of the people or
things in 1–9 reference pictures doing what the prompt says. 4 distilled steps, 24 fps, clips of 17n+5 frames.
Weights under the MiniMax H3 Community License Agreement (outputs may not train other models; keep LICENSE and NOTICE).

The job API, the queue, the Mac-wide GPU lock (one video job on this Mac at a time, across the video servers), the AI
label and the mp4 writer are video_server.py's; this file is only the model. Each job runs Shuttrr's worker
(`python -m shutter.worker`, JSON lines on stdin/stdout, docs/WORKER_PROTOCOL.md in Shuttrr) as a child process: the
weights load for the job and every byte goes back to macOS when it ends, a cancel is a kill, a crash fails one job.

**The AI label is burned into every frame of every clip and cannot be turned off** (`label: false` is 400). The words
also go into the mp4's metadata. The model's soundtrack is kept (AAC) unless the request says `audio: false`.

Runs in ~/.mux/singularity-venv (deploy/video-singularity.sh) on 127.0.0.1:8331 (launchd com.mux.video-singularity).

  POST /v1/videos/generations {model: "video-singularity", prompt, reference_images_b64: [1–9 pictures], seed?,
       seconds (1–10), size ("640x352" draft | "864x480" | "352x640" | "480x864"), audio? (default true), label?}
                                                        → 202 {id, status: "queued", model}
  GET  /v1/videos/{id}  → as video_server.py, plus stats {seconds, peak_gb} once it is done
  GET  /v1/videos/{id}/content, POST /v1/videos/{id}/cancel → as video_server.py
"""
import importlib.util, json, os, re, shutil, signal, subprocess, sys, tempfile, threading, time

here = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("video_server", os.path.join(here, "video_server.py"))
vs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vs)

PORT = int(os.environ.get("MUX_SINGULARITY_PORT", "8331"))
MODEL = os.environ.get("MUX_SINGULARITY_MODEL", "minimax-h3-singularity-v2")
MODEL_DIR = os.path.expanduser(os.environ.get("MUX_SINGULARITY_DIR", "~/.mux/models/minimax-h3-singularity-v2-ref2va-mlx-8bit"))
SHUTTER_HOME = os.path.expanduser(os.environ.get("MUX_SINGULARITY_HOME", "~/.mux/shuttrr-home"))
WORKER = [os.environ.get("MUX_SINGULARITY_PYTHON", sys.executable), "-m", "shutter.worker"]
SHUTTER_MODEL = "singularity-v2-ref2va"   # the id in SHUTTER_HOME/config.json
# Memory: macOS must be able to hand out this much before a job starts; a clip that pushes swap over MAX_SWAP_GB and
# MAX_SWAP_GROWTH_GB past where it started is stopped (Shuttrr's own memory steps pick what fits within that)
MIN_FREE_GB = float(os.environ.get("MUX_SINGULARITY_MIN_FREE_GB", "26"))
MAX_SWAP_GB = float(os.environ.get("MUX_SINGULARITY_MAX_SWAP_GB", "40"))
MAX_SWAP_GROWTH_GB = float(os.environ.get("MUX_SINGULARITY_MAX_SWAP_GROWTH_GB", "4"))
WAIT_MEM_S = float(os.environ.get("MUX_SINGULARITY_WAIT_MEM_S", "900"))
TIMEOUT_S = float(os.environ.get("MUX_SINGULARITY_TIMEOUT_S", "3600"))
FPS = 24                 # the model's own rate
MAX_SECONDS = 10
MAX_REFERENCES = 9
# Width and height divide by 32; 864x480 is the model's default size, 640x352 its fast one
SIZES = {"640x352": (640, 352), "864x480": (864, 480), "352x640": (352, 640), "480x864": (480, 864)}
NAMES = {"video-singularity", MODEL}

vs.MODEL, vs.NAMES, vs.SIZES = MODEL, NAMES, SIZES
vs.DEVICE = "mlx"  # video_server's PyTorch housekeeping (MPS cache) does not apply: the work is in a child process


def frames_for(seconds):
    """H3 makes 17k+5 frames: the fewest at 24 fps that cover the seconds asked (at least 22)."""
    n = max(22, round(seconds * FPS))
    return n if (n - 5) % 17 == 0 else n + (17 - (n - 5) % 17)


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
    return None


# ── Requests ─────────────────────────────────────────────────────────────────────────────────────────────────────

def read_label(v):
    """The AI label always goes on: no label asked means the default mark."""
    if v is False:
        raise vs.BadInput("label cannot be turned off on video-singularity: every clip carries the AI label")
    return vs.read_label({} if v is None or v is True else v)


def picture(data, what):
    """Bytes → a PNG-able RGB picture (raises BadInput when it is not one)."""
    import io
    from PIL import Image
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception:  # noqa: BLE001
        raise vs.BadInput(f"{what} is not a picture")
    return im.convert("RGB")


def validate(b):
    if not isinstance(b, dict):
        raise vs.BadInput("the body must be a JSON object")
    name = b.get("model", "video-singularity")
    if name not in NAMES:
        raise vs.BadInput(f"model must be video-singularity (got {str(name)[:40]})")
    prompt = b.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise vs.BadInput("prompt is required")
    if len(prompt) > 5000:
        raise vs.BadInput("prompt is longer than 5000 characters")
    seconds = vs.number(b, "seconds", 1, MAX_SECONDS)
    size = b.get("size", "864x480")
    if size not in SIZES:
        raise vs.BadInput("size must be one of " + ", ".join(f'"{s}"' for s in SIZES))
    seed = b.get("seed")
    if seed is None:
        seed = vs.secrets.randbelow(2**31)
    elif isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 2**31:
        raise vs.BadInput("seed must be a whole number from 0 to 2^31 - 1")
    refs = b.get("reference_images_b64")
    if not isinstance(refs, list) or not 1 <= len(refs) <= MAX_REFERENCES:
        raise vs.BadInput(f"reference_images_b64 must be a list of 1–{MAX_REFERENCES} pictures: the model works from references")
    pictures = [picture(vs.b64(r, f"reference_images_b64[{i}]"), f"reference_images_b64[{i}]") for i, r in enumerate(refs)]
    for unsupported in ("image_b64", "control", "camera"):
        if b.get(unsupported) is not None:
            raise vs.BadInput(f"video-singularity does not take {unsupported}: give the subject as reference_images_b64")
    audio = b.get("audio", True)
    if not isinstance(audio, bool):
        raise vs.BadInput("audio must be true or false")
    return {"prompt": prompt.strip(), "seconds": seconds, "fps": FPS, "size": size, "seed": seed,
            "frames": frames_for(seconds), "references": pictures, "audio": audio,
            "label": read_label(b.get("label")), "stats": {}}


# ── The model: one Shuttrr worker per job ───────────────────────────────────────────────────────────────────────

def load_pipeline():
    """Nothing stays loaded between jobs; this only checks that the weights and the engine are where they should be."""
    if not os.path.isfile(os.path.join(MODEL_DIR, "fasth3.json")):
        raise RuntimeError(f"the Singularity weights are missing ({os.path.basename(MODEL_DIR)}): run deploy/video-singularity.sh")
    if not os.path.isfile(os.path.join(SHUTTER_HOME, "config.json")):
        raise RuntimeError("Shuttrr's config is missing: run deploy/video-singularity.sh")
    return "shutter.worker"


def let_go():
    vs._pipe = None


def read_frames(path, w, h, n):
    import numpy as np
    p = subprocess.run([vs.ffmpeg(), "-v", "error", "-i", path, "-vf", f"scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                       capture_output=True, timeout=600)
    if p.returncode:
        raise RuntimeError("the clip Shuttrr wrote could not be read back")
    frames = np.frombuffer(p.stdout, dtype=np.uint8)
    k = frames.size // (w * h * 3)
    if not k:
        raise RuntimeError("Shuttrr wrote an empty clip")
    return frames[: k * w * h * 3].reshape(k, h, w, 3)[:n].copy()


def read_audio(path):
    """The clip's soundtrack as AAC in an .m4a (bytes), or None when it has none."""
    fd, out = tempfile.mkstemp(suffix=".m4a")
    os.close(fd)
    try:
        p = subprocess.run([vs.ffmpeg(), "-v", "error", "-y", "-i", path, "-vn", "-c:a", "aac", "-b:a", "192k", out],
                           capture_output=True, timeout=300)
        if p.returncode or os.path.getsize(out) == 0:
            return None
        with open(out, "rb") as f:
            return f.read()
    finally:
        os.unlink(out)


def request_for(req, refs, out_path):
    w, h = SIZES[req["size"]]
    return {"model": SHUTTER_MODEL, "prompt": req["prompt"], "negative_prompt": "", "width": w, "height": h,
            "frames": req["frames"], "fps": FPS, "steps": 4, "seed": req["seed"], "output": out_path,
            "inputs": {f"ref_image_{i + 1}": p for i, p in enumerate(refs)},
            # face_fix off: Shuttrr's face refine indexes the 8-step schedule and fails on this 4-step model
            "params": {"mode": "fast", "x2": False, "face_fix": "off"}}


def render(_pipe, req, on_step):
    """Run Shuttrr's worker for one clip; uint8 frames (n, h, w, 3). on_step may raise Cancelled, which kills it."""
    w, h = SIZES[req["size"]]
    n = req["frames"]
    t_wait = time.time()
    while True:
        have = vs.available_gb()
        if not (MIN_FREE_GB and have is not None and have < MIN_FREE_GB):
            break
        if time.time() - t_wait >= WAIT_MEM_S:
            raise MemoryError(f"only {have:.0f} GB free on this Mac; video-singularity wants {MIN_FREE_GB:g} GB: try again when other models have been let go")
        on_step(0, 1000)
        time.sleep(5)
    swap0 = swap_gb()
    tmp = tempfile.mkdtemp(prefix="mux-singularity-")
    proc = None
    t0 = time.time()
    try:
        refs = []
        for i, im in enumerate(req["references"]):
            p = os.path.join(tmp, f"ref{i + 1}.png")
            im.save(p)
            refs.append(p)
        out_path = os.path.join(tmp, "out.mp4")
        env = {**os.environ, "HF_HUB_OFFLINE": "1", "PYTHONUNBUFFERED": "1", "SHUTTER_HOME": SHUTTER_HOME}
        proc = subprocess.Popen(WORKER, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
                                cwd=tmp, start_new_session=True)
        state = {"ready": False, "progress": 0.0, "done": None, "failed": None, "tail": []}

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
                if kind == "ready":
                    state["ready"] = True
                elif kind == "progress":
                    state["progress"] = float(ev.get("progress") or 0)
                elif kind == "done":
                    state["done"] = ev.get("result") or {}
                elif kind == "failed":
                    state["failed"] = ev

        def read_log():
            for raw in proc.stderr:
                line = raw.decode("utf-8", "replace").strip()
                if line and req["prompt"][:40] not in line:   # never keep a line that carries the prompt
                    state["tail"] = (state["tail"] + [line])[-6:]

        for target in (read_events, read_log):
            threading.Thread(target=target, daemon=True).start()
        send({"op": "hello"})
        send({"op": "run", "id": "mux", "job": {"id": "mux", "request": request_for(req, refs, out_path)}, "work_dir": tmp})
        peak = 0.0
        last_mem = 0.0
        while state["done"] is None and state["failed"] is None:
            if proc.poll() is not None:
                break
            on_step(round(state["progress"] * 900), 1000)
            if time.time() - last_mem > 3:
                last_mem = time.time()
                g = footprint_gb(proc.pid)
                if g:
                    peak = max(peak, g)
                swap = swap_gb()
                if MAX_SWAP_GB and swap is not None and swap0 is not None and swap > MAX_SWAP_GB and swap - swap0 > MAX_SWAP_GROWTH_GB:
                    raise MemoryError(f"stopped: this clip pushed the Mac {swap - swap0:.0f} GB further into swap ({swap:.0f} GB, over {MAX_SWAP_GB:g})")
            if time.time() - t0 > TIMEOUT_S:
                raise RuntimeError(f"the clip took over {TIMEOUT_S / 60:g} minutes and was stopped")
            time.sleep(0.5)
        time.sleep(0.2)
        result = state["done"]
        if result is not None:
            peak = max(peak, (result.get("peak_bytes") or 0) / 1024**3)
        req["stats"].update({"seconds": round(time.time() - t0, 1), "peak_gb": round(peak, 1)})
        print(f"clip {w}x{h} {n} frames, {len(refs)} reference(s): {time.time() - t0:.0f} s, peak {peak:.1f} GB, "
              f"{'done' if result is not None else 'failed'}", file=sys.stderr, flush=True)
        if result is None or not os.path.exists(out_path):
            fail = state["failed"] or {}
            words = str(fail.get("error") or " | ".join(state["tail"][-3:]))[-300:]
            if fail.get("memory_refused") or re.search(r"out of memory|insufficient memory|\[metal::malloc\]", words, re.I) \
                    or proc.returncode == -signal.SIGKILL:
                raise MemoryError("the Mac ran out of memory for this clip: " + words)
            raise RuntimeError(f"Shuttrr stopped: {words}")
        on_step(950, 1000)
        req["audio_track"] = read_audio(out_path) if req["audio"] else None
        return read_frames(out_path, w, h, n)
    finally:
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            proc.wait(timeout=30)
        shutil.rmtree(tmp, ignore_errors=True)
        vs._pipe = None   # nothing is held between jobs


# The model's soundtrack goes into the labelled mp4: one job runs at a time (the GPU lock), so the job's track is
# handed to the writer through _track
_track = {"data": None}
_encode = vs.encode_mp4


def encode_mp4(frames, fps, extra=()):
    data = _encode(frames, fps, extra)
    track = _track.pop("data", None)
    _track["data"] = None
    if not track:
        return data
    tmp = tempfile.mkdtemp(prefix="mux-singularity-mux-")
    try:
        v, a, out = (os.path.join(tmp, x) for x in ("v.mp4", "a.m4a", "out.mp4"))
        for path, blob in ((v, data), (a, track)):
            with open(path, "wb") as f:
                f.write(blob)
        p = subprocess.run([vs.ffmpeg(), "-v", "error", "-y", "-i", v, "-i", a, "-map", "0:v", "-map", "1:a", "-c", "copy",
                            "-map_metadata", "0", "-t", f"{len(frames) / fps:.3f}", "-movflags", "+faststart", out], capture_output=True, timeout=300)
        if p.returncode:
            raise RuntimeError("ffmpeg could not add the soundtrack: " + p.stderr.decode("utf-8", "replace")[-300:])
        with open(out, "rb") as f:
            return f.read()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _render(pipe, req, on_step):
    frames = render(pipe, req, on_step)
    _track["data"] = req.pop("audio_track", None)
    return frames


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
vs.validate, vs.load_pipeline, vs.let_go, vs.render, vs.encode_mp4 = validate, load_pipeline, let_go, _render, encode_mp4


def start(port=PORT):
    return vs.start(port)


if __name__ == "__main__":
    print(f"video-singularity on 127.0.0.1:{PORT}: {MODEL} (Shuttrr worker, {os.path.basename(MODEL_DIR)}), "
          f"needs {MIN_FREE_GB:g} GB free", file=sys.stderr, flush=True)
    start().serve_forever()
