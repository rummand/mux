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

No mark by default (owner, 2026-12-22: nothing in the clip that shows it is AI): a clip carries the AI label, in every
frame and the mp4's metadata, only when the request asks for one (`label`), as on mux's other video routes. The model's soundtrack is kept (AAC) unless the request says `audio: false`.

Runs in ~/.mux/singularity-venv (deploy/video-singularity.sh) on 127.0.0.1:8331 (launchd com.mux.video-singularity).

The same file serves other H3 builds that go through Shuttrr's fasth3 adapter, set from the environment (never a fork):
FastH3 Omni 8-Step V1 runs from it as route `video-h3` (deploy/video-h3.sh, docs/video-h3.md: 8 steps, the x2 detail
decoder, 640x352 / 352x640), and the full base H3 (route `video-h3-base`, h3_base_server.py) reuses its job handling with
mere.run instead of Shuttrr. With no MUX_SINGULARITY_* set beyond the old ones, it behaves exactly as it did:
  MUX_SINGULARITY_ROUTE          the route name it answers to (video-singularity)
  MUX_SINGULARITY_SHUTTER_MODEL  the model id in SHUTTER_HOME/config.json (singularity-v2-ref2va)
  MUX_SINGULARITY_STEPS          forwards sent to the worker (4; FastH3 Omni 8)
  MUX_SINGULARITY_X2             off | on | auto: the 2x detail decoder (off; auto = on when the Mac has room)
  MUX_SINGULARITY_X2_FREE_GB     auto: GB free beyond MIN_FREE_GB for the decoder (8)
  MUX_SINGULARITY_FACE_FIX       off | on | strong: Shuttrr's face refine (off)
  MUX_SINGULARITY_SIZES          generation sizes, comma-separated (640x352,864x480,352x640,480x864)
  MUX_SINGULARITY_DEFAULT_SIZE   the size when a request names none (864x480)
  MUX_SINGULARITY_WHAT, _DEPLOY, _LABEL   words for messages: the model's name, its deploy script, its launchd label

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
SHUTTER_MODEL = os.environ.get("MUX_SINGULARITY_SHUTTER_MODEL", "singularity-v2-ref2va")   # the id in SHUTTER_HOME/config.json
ROUTE = os.environ.get("MUX_SINGULARITY_ROUTE", "video-singularity")
STEPS = int(os.environ.get("MUX_SINGULARITY_STEPS", "4"))
X2 = os.environ.get("MUX_SINGULARITY_X2", "off").strip().lower()
if X2 not in ("off", "on", "auto"):
    raise SystemExit(f"MUX_SINGULARITY_X2 must be off, on or auto (got {X2})")
X2_FREE_GB = float(os.environ.get("MUX_SINGULARITY_X2_FREE_GB", "8"))
FACE_FIX = os.environ.get("MUX_SINGULARITY_FACE_FIX", "off").strip().lower()
WHAT = os.environ.get("MUX_SINGULARITY_WHAT", "Singularity")
DEPLOY = os.environ.get("MUX_SINGULARITY_DEPLOY", "deploy/video-singularity.sh")
SERVICE = os.environ.get("MUX_SINGULARITY_LABEL", "com.mux.video-singularity")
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
# Width and height divide by 32; 864x480 is Singularity's default size, 640x352 its fast one
SIZES = {s: tuple(int(v) for v in s.split("x")) for s in
         (x.strip() for x in os.environ.get("MUX_SINGULARITY_SIZES", "640x352,864x480,352x640,480x864").split(",")) if s}
DEFAULT_SIZE = os.environ.get("MUX_SINGULARITY_DEFAULT_SIZE", "864x480")
if DEFAULT_SIZE not in SIZES:
    raise SystemExit(f"MUX_SINGULARITY_DEFAULT_SIZE {DEFAULT_SIZE} is not one of MUX_SINGULARITY_SIZES")
# With the 2x decoder a request may also name the size that comes out (1280x704 = 640x352 drawn 2x)
DOUBLED = {f"{w * 2}x{h * 2}": s for s, (w, h) in SIZES.items()} if X2 != "off" else {}
NAMES = {ROUTE, MODEL}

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
    name = b.get("model", ROUTE)
    if name not in NAMES:
        raise vs.BadInput(f"model must be {ROUTE} (got {str(name)[:40]})")
    prompt = b.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise vs.BadInput("prompt is required")
    if len(prompt) > 5000:
        raise vs.BadInput("prompt is longer than 5000 characters")
    seconds = vs.number(b, "seconds", 1, MAX_SECONDS)
    size = b.get("size", DEFAULT_SIZE)
    x2 = None   # None: as the server is set (auto decides when the job starts)
    if X2 != "off":
        x2 = b.get("x2")
        if x2 is not None and not isinstance(x2, bool):
            raise vs.BadInput("x2 must be true or false")
        if size in DOUBLED:
            if x2 is False:
                raise vs.BadInput(f"size {size} is the 2x decoder's output: send x2 true or a size of " + ", ".join(SIZES))
            size, x2 = DOUBLED[size], True
    if size not in SIZES:
        raise vs.BadInput("size must be one of " + ", ".join(f'"{s}"' for s in [*SIZES, *DOUBLED]))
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
            raise vs.BadInput(f"{ROUTE} does not take {unsupported}: give the subject as reference_images_b64")
    audio = b.get("audio", True)
    if not isinstance(audio, bool):
        raise vs.BadInput("audio must be true or false")
    out = {"prompt": prompt.strip(), "seconds": seconds, "fps": FPS, "size": size, "seed": seed,
           "frames": frames_for(seconds), "references": pictures, "audio": audio,
           "label": vs.read_label(b.get("label")), "stats": {}}
    if X2 != "off":
        out["x2_asked"] = x2
    return out


# ── The model: one Shuttrr worker per job ───────────────────────────────────────────────────────────────────────

def load_pipeline():
    """Nothing stays loaded between jobs; this only checks that the weights and the engine are where they should be."""
    if not os.path.isfile(os.path.join(MODEL_DIR, "fasth3.json")):
        raise RuntimeError(f"the {WHAT} weights are missing ({os.path.basename(MODEL_DIR)}): run {DEPLOY}")
    if not os.path.isfile(os.path.join(SHUTTER_HOME, "config.json")):
        raise RuntimeError(f"Shuttrr's config is missing: run {DEPLOY}")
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


def wants_x2(req):
    """Whether this job uses the 2x detail decoder: as asked, else on, else (auto) when macOS has room for it."""
    if X2 == "off":
        return False
    if req.get("x2_asked") is not None:
        return bool(req["x2_asked"])
    if X2 == "on":
        return True
    have = vs.available_gb()
    return have is None or have >= MIN_FREE_GB + X2_FREE_GB


def out_size(req):
    w, h = SIZES[req["size"]]
    return (w * 2, h * 2) if req.get("x2") else (w, h)


def request_for(req, refs, out_path):
    w, h = SIZES[req["size"]]
    return {"model": SHUTTER_MODEL, "prompt": req["prompt"], "negative_prompt": "", "width": w, "height": h,
            "frames": req["frames"], "fps": FPS, "steps": STEPS, "seed": req["seed"], "output": out_path,
            "inputs": {f"ref_image_{i + 1}": p for i, p in enumerate(refs)},
            # face_fix off by default: Shuttrr's face refine reads the 8-rung DMD schedule (`dmd_denoising_steps`),
            # which fails on Singularity's 4 rungs (index 7) and is missing from FastH3 Omni's PDD contract
            "params": {"mode": "fast", "x2": bool(req.get("x2")), "face_fix": FACE_FIX}}


def wait_for_memory(on_step):
    """Wait (the job's progress at 0) until macOS can hand out MIN_FREE_GB; MemoryError after WAIT_MEM_S."""
    t_wait = time.time()
    while True:
        have = vs.available_gb()
        if not (MIN_FREE_GB and have is not None and have < MIN_FREE_GB):
            return
        if time.time() - t_wait >= WAIT_MEM_S:
            raise MemoryError(f"only {have:.0f} GB free on this Mac; {ROUTE} wants {MIN_FREE_GB:g} GB: try again when other models have been let go")
        on_step(0, 1000)
        time.sleep(5)


def render(_pipe, req, on_step):
    """Run Shuttrr's worker for one clip; uint8 frames (n, h, w, 3). on_step may raise Cancelled, which kills it."""
    n = req["frames"]
    wait_for_memory(on_step)
    if X2 != "off":
        req["x2"] = wants_x2(req)
    w, h = out_size(req)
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
        if X2 != "off":
            req["stats"].update({"x2": bool(req.get("x2")), "output_size": f"{w}x{h}"})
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
    print(f"{ROUTE} on 127.0.0.1:{PORT}: {MODEL} (Shuttrr worker, {os.path.basename(MODEL_DIR)}), "
          f"needs {MIN_FREE_GB:g} GB free", file=sys.stderr, flush=True)
    start().serve_forever()
