"""Scene renders for mux: Thread's set (a GLB) dressed with real materials and rendered by Blender's Cycles on this Mac.

Thread's Sets sends a set as it is built (grey parts named by material slot) with cameras, a sky and a few words of
dressing; Blender, headless, gives it PBR materials, a ground, a physical sky and plants, and renders a colour picture
and an exact depth per camera. No model: the realism is the path tracer's. docs/scene-render.md has the long form
(the contract, the material library, the CC0 assets and their licences, timings and memory measured on this Mac).

Runs with the system's python3 (standard library only), launchd agent com.mux.scene-render on 127.0.0.1:8319
(deploy/scene-render.sh). Each job is its own Blender process (`Blender -b --factory-startup --python
render_scene.py -- job.json`), so nothing stays in memory between jobs: idle, this server holds a few MB and Blender none.

- One job at a time; jobs wait in a queue (at most MUX_SCENE_QUEUE).
- Memory: a job starts only with MUX_SCENE_NEED_GB free (macOS's free + inactive + purgeable); a new job is refused
  (429 busy, in words) while nothing runs and the Mac lacks it, and a queued job that no longer fits fails as
  out_of_memory. While Blender runs its physical footprint (what Activity Monitor shows, Metal's buffers included) is
  read every half second: that is `stats.peak_gb`, and past MUX_SCENE_MAX_GB the render is stopped (out_of_memory).
- A render with no word from Blender for MUX_SCENE_STALL_S, or longer than MUX_SCENE_TIMEOUT_S, is stopped.
- Cancel stops Blender at once (SIGTERM, then SIGKILL).
- Nothing about a set is logged: not its parts, not its words. The GLB and pictures live in the job's folder under
  MUX_SCENE_WORK only, and a finished job is kept KEEP_S (1 hour), then deleted (404).

Contract (Thread is built against it):
  POST /v1/scenes/renders {glb_b64, cameras: [{id, pos, quat, focalMm, sensorMm}], size, sky, dress, quality, passes}
       → 202 {id, status: "queued", model: "scene-render"}
  GET  /v1/scenes/renders/{id} → {id, status, progress, error?, stats?: {seconds, peak_gb, samples, …}}
  GET  /v1/scenes/renders/{id}/colour?camera=<id> → image/png
  GET  /v1/scenes/renders/{id}/depth?camera=<id>  → image/png, 16-bit, Z in mm (0 none)
  POST /v1/scenes/renders/{id}/cancel → {id, status}

Performer renders (Thread's Character and performance: a take of the grey Performer as a clip) share this server's
queue, memory gate, watchdog and expiry: one Blender at a time on the Mac, whichever kind of job. Blender runs
server/rig/render_performance.py (MPFB's MakeHuman human with the CC0 faceunits01 ARKit units, Eevee, clay) without
--factory-startup, since MPFB is a user extension. docs/performer-render.md.
  POST /v1/scenes/performances {take: {fps, seconds, tracks}, size, framing, quality} → 202 {id, status, model}
  GET  /v1/scenes/performances/{id} → {id, status, progress, error?, stats?: {seconds, peak_gb, frames, …}}
  GET  /v1/scenes/performances/{id}/video → video/mp4 (H.264, yuv420p)
  POST /v1/scenes/performances/{id}/cancel → {id, status}

Motions (Thread's Character Studio: body motion clips from CMU's capture or learned from a video; motions.py and
docs/motion.md). Learning is a job like the others (queue, memory gate, watchdog), run in the motion venv.
  GET  /v1/scenes/motions?q=&limit=  ·  GET /v1/scenes/motions/{id}?walk=&seconds=&start=&end=&fps=&rate=
  POST /v1/scenes/motions/learn {video_b64 | youtube_url+start+end, name?, fps?, engine?} → 202 {id: "motion_…", status}
  GET  /v1/scenes/motions/learn/{id} → {…, engine, stats?: {motion_id, engine, frames, found, of, root, metres}}  ·  POST …/learn/{id}/cancel
  POST /v1/scenes/motions/youtube-search {q, limit?} → {object: "list", data: [{id, title, channel, duration, url, thumbnail}]}
A performance with take.body ({motion, start?, rate?} or {clip}) renders the whole body walking (server/rig/render_walk.py).

Bodies (Thread's body sculpt and fit, docs/body-fit.md): a fit of MakeHuman's dials to 1-4 photos (body_detect.py and
fit_body.py in the body-fit venv), and a shaped body GLB with live morphs (export_body.py in Blender). Adults only: an
age under 18 is refused (422 age_floor), never clamped. The photos live only in the job's folder (mode 700) and are
deleted when the fit ends, whatever happens; nothing about them is logged.
  POST /v1/scenes/bodies/fit {images_b64: [1..4], hints?, overlays?} → 202 {id: "bodyfit_…", status}
  GET  /v1/scenes/bodies/fit/{id} → {…, result?: {macros, thread, targets, age_years, measurements, photos}}
  GET  /v1/scenes/bodies/fit/{id}/overlay?photo=<i>&view=overlay|side → image/jpeg (only with overlays: true)
  POST /v1/scenes/bodies {macros?, targets?, dials?} → 202 {id: "body_…", status}
  GET  /v1/scenes/bodies/{id} → {…, result?: {measurements, morphs, bones, bytes}}  ·  GET …/{id}/glb → model/gltf-binary
  POST /v1/scenes/bodies/fit/{id}/cancel  ·  POST /v1/scenes/bodies/{id}/cancel
"""
import ctypes, ctypes.util, json, os, queue, re, secrets, shutil, signal, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import scene_lib as L  # noqa: E402
sys.path.insert(0, os.path.join(os.path.dirname(here), "rig"))
import performance_lib as PL  # noqa: E402
import body_fit_lib as BL  # noqa: E402
import motions as MO  # noqa: E402

home = os.path.expanduser
PORT = int(os.environ.get("MUX_SCENE_PORT", "8319"))
MODEL = os.environ.get("MUX_SCENE_MODEL", "blender")   # the mux model id this server answers for
ROUTE = "scene-render"                                 # what the contract calls it
BLENDER = os.environ.get("MUX_SCENE_BLENDER", "/Applications/Blender.app/Contents/MacOS/Blender")
SCRIPT = os.environ.get("MUX_SCENE_SCRIPT", os.path.join(here, "render_scene.py"))
ASSETS = home(os.environ.get("MUX_SCENE_ASSETS", "~/.mux/scene-assets"))
WORK = home(os.environ.get("MUX_SCENE_WORK", "~/.mux/scene-render/jobs"))
KEEP_S = float(os.environ.get("MUX_SCENE_KEEP_S", "3600"))
MAX_QUEUE = int(os.environ.get("MUX_SCENE_QUEUE", "4"))
NEED_GB = float(os.environ.get("MUX_SCENE_NEED_GB", "8"))
MAX_GB = float(os.environ.get("MUX_SCENE_MAX_GB", "40"))
STALL_S = float(os.environ.get("MUX_SCENE_STALL_S", "300"))
TIMEOUT_S = float(os.environ.get("MUX_SCENE_TIMEOUT_S", "3600"))
# Cycles on Metal sizes its path states for all 60 GPU cores: 10 GB before a scene is loaded. A quarter of them renders
# the measured sets as fast and halves the peak (docs/scene-render.md: the house final 13.4 → 6.2 GB, 13.0 → 12.4 s).
STATES_FACTOR = os.environ.get("MUX_SCENE_STATES_FACTOR", "0.25")
MAX_BODY = 210 * 1024 * 1024
SAMPLE_RE = re.compile(r"Sample (\d+)/(\d+)")
PERF_SCRIPT = os.environ.get("MUX_PERF_SCRIPT", os.path.join(os.path.dirname(here), "rig", "render_performance.py"))
WALK_SCRIPT = os.environ.get("MUX_WALK_SCRIPT", os.path.join(os.path.dirname(here), "rig", "render_walk.py"))
PERF_NEED_GB = float(os.environ.get("MUX_PERF_NEED_GB", "6"))
FFMPEG = os.environ.get("MUX_SCENE_FFMPEG", "ffmpeg")
MAX_PERF_BODY = 8 * 1024 * 1024
RIG = os.path.join(os.path.dirname(here), "rig")
BODYFIT_PYTHON = home(os.environ.get("MUX_BODYFIT_PYTHON", "~/.mux/body-fit-venv/bin/python"))
BODYFIT_WEIGHTS = os.environ.get("MUX_BODYFIT_WEIGHTS", "/Volumes/PortableSSD/mux-cold/body-fit")
BODYFIT_NEED_GB = float(os.environ.get("MUX_BODYFIT_NEED_GB", "4"))
BODY_NEED_GB = float(os.environ.get("MUX_BODY_NEED_GB", "3"))
MAX_BODYFIT_BODY = 34 * 1024 * 1024  # four photos of up to 6 MB as base64, and hints
MAX_BODY_BUILD = 64 * 1024


class Cancelled(Exception):
    pass


OBJECT = {"render": "scene.render", "performance": "scene.performance", "motion": "scene.motion_learn", "bodyfit": "scene.body_fit", "body": "scene.body"}


class AgeFloor(Exception):
    """A fit landed at or under 18 years: refused (the job fails with error type age_floor)."""


class Job:
    def __init__(self, req, kind="render"):
        self.kind = kind  # "render" (a set), "performance" (a Performer take) or "motion" (learning a motion from a video)
        self.id = {"render": "scene_", "performance": "perf_", "motion": "motion_", "bodyfit": "bodyfit_", "body": "body_"}[kind] + secrets.token_hex(12)
        self.req = req  # validated request; the GLB goes to disk when the job starts, then this is dropped
        self.status = "queued"
        self.progress = 0.0
        self.error = None
        self.stats = None
        self.cameras = [c["id"] for c in req["cameras"]] if kind == "render" else []
        self.passes = list(req["passes"]) if kind == "render" else []
        self.engine = req.get("engine") if kind == "motion" else None   # learning: which pose engine reads the video
        self.need_gb = {"render": NEED_GB, "performance": PERF_NEED_GB, "motion": MO.NEED_GB, "bodyfit": BODYFIT_NEED_GB, "body": BODY_NEED_GB}[kind]
        self.result = None   # bodies: what the caller reads (dials and numbers; never anything of a photo)
        self.overlays = []   # a fit's overlay files, when asked for
        self.dir = os.path.join(WORK, self.id)
        self.created = time.time()
        self.finished = None
        self.cancel = threading.Event()
        self.proc = None

    def view(self):
        out = {"id": self.id, "object": OBJECT[self.kind], "status": self.status,
               "progress": round(self.progress, 3), "model": ROUTE, "created_at": int(self.created)}
        if self.kind == "render":
            out.update(cameras=self.cameras, passes=self.passes)
        if self.engine:
            out["engine"] = self.engine
        if self.error:
            out["error"] = self.error
        if self.stats:
            out["stats"] = self.stats
        if self.result is not None:
            out["result"] = self.result
        return out

    def end(self, status, error=None):
        self.status = status
        self.error = error
        self.finished = time.time()
        self.req = None


_jobs = {}
_jobs_lock = threading.Lock()
_queue = queue.Queue()
_running = threading.Lock()


def log(msg):
    print(msg, file=sys.stderr, flush=True)


# ── Memory ───────────────────────────────────────────────────────────────────────────────────────────────────────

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


_libproc = None


def footprint_gb(pid):
    """A process's physical footprint (rusage_info_v2 ri_phys_footprint: its memory as Activity Monitor counts it,
    Metal's buffers included), or None."""
    global _libproc
    if sys.platform != "darwin":
        return None
    try:
        if _libproc is None:
            _libproc = ctypes.CDLL(ctypes.util.find_library("proc") or "/usr/lib/libproc.dylib")
        buf = ctypes.create_string_buffer(512)
        if _libproc.proc_pid_rusage(ctypes.c_int(pid), ctypes.c_int(2), buf) != 0:  # RUSAGE_INFO_V2
            return None
        # ri_uuid[16], then uint64: user, system, pkg_idle_wkups, interrupt_wkups, pageins, wired, resident, phys_footprint
        return int.from_bytes(buf.raw[16 + 7 * 8:16 + 8 * 8], "little") / 1024**3
    except Exception:  # noqa: BLE001
        return None


def has_room(need):
    have = available_gb()
    return not need or have is None or have >= need, have


def busy_reason(need=None, what="a scene render"):
    """Why a new job cannot be taken now, in words, or None. Only when nothing runs or waits: a job already accepted
    means the room was there, and the queue holds the rest."""
    need = NEED_GB if need is None else need
    with _jobs_lock:
        if any(j.status in ("queued", "running") for j in _jobs.values()):
            return None
    ok, have = has_room(need)
    if ok:
        return None
    return (f"the Mac is busy: it has {have:.0f} GB of memory free and {what} needs about {need:g} GB; "
            "try again when it is less busy")


# ── Blender ──────────────────────────────────────────────────────────────────────────────────────────────────────

def stop(proc):
    if proc is None or proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return
    for _ in range(30):
        if proc.poll() is not None:
            return
        time.sleep(0.1)
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def blender(job, cmd, env, on_line):
    """Run one Blender for the job, watched: its footprint (peak, cap), cancel, stall and timeout. `on_line` gets every
    line. Returns (state, seconds); raises Cancelled, MemoryError or RuntimeError (Blender's reason, never content)."""
    t0 = time.time()
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1, cwd=job.dir, env=env, start_new_session=True)
    job.proc = proc
    state = {"last": time.time(), "peak": 0.0, "tail": [], "phase": None, "cam": 0, "done": False, "lines": 0}

    def watch():
        while proc.poll() is None:
            fp = footprint_gb(proc.pid)
            if fp is not None:
                state["peak"] = max(state["peak"], fp)
                if fp > MAX_GB:
                    state["killed"] = f"Blender used {fp:.0f} GB, over this server's cap of {MAX_GB:g} GB: the job is too big for one render here"
                    stop(proc)
                    return
            if job.cancel.is_set():
                stop(proc)
                return
            if time.time() - state["last"] > STALL_S:
                state["killed"] = f"Blender said nothing for {STALL_S:g} s"
                stop(proc)
                return
            if time.time() - t0 > TIMEOUT_S:
                state["killed"] = f"the render took over {TIMEOUT_S:g} s"
                stop(proc)
                return
            time.sleep(0.5)

    threading.Thread(target=watch, daemon=True).start()
    for line in proc.stdout:
        state["last"] = time.time()
        line = line.rstrip()
        state["tail"] = (state["tail"] + [line])[-30:]
        if line.startswith("MUX done"):
            state["done"] = True
        on_line(line, state)
    proc.wait()
    if job.cancel.is_set():
        raise Cancelled()
    if state.get("killed"):
        err = MemoryError if "GB" in state["killed"] else RuntimeError
        raise err(state["killed"])
    if proc.returncode != 0 or not state["done"]:
        # The reason Blender gave, never a line about the job itself (Blender's errors name operators and files)
        why = (next((ln for ln in reversed(state["tail"]) if re.match(r"^\w+(Error|Exception): ", ln)), "")
               or next((ln for ln in reversed(state["tail"]) if "Error" in ln or "error" in ln), "") or f"Blender exited with {proc.returncode}")
        raise RuntimeError(why[:300])
    return state, time.time() - t0


def render(job, req):
    """Run Blender on the job; returns stats. Progress: the dressing to 0.08, the colour passes to 0.93, depth after."""
    os.makedirs(job.dir, exist_ok=True)
    with open(os.path.join(job.dir, "set.glb"), "wb") as f:
        f.write(req["glb"])
    spec = L.job_spec(req, job.dir, ASSETS)
    with open(os.path.join(job.dir, "job.json"), "w") as f:
        json.dump(spec, f)
    n = len(req["cameras"])
    has_colour, has_depth = "colour" in req["passes"], "depth" in req["passes"]
    w_colour = 0.85 if has_colour and has_depth else 0.92 if has_colour else 0.0
    w_depth = 0.92 - w_colour
    cmd = [BLENDER, "-b", "--factory-startup", "-noaudio", "--python-exit-code", "1", "--python", SCRIPT, "--", os.path.join(job.dir, "job.json")]
    env = {**os.environ, "PYTHONNOUSERSITE": "1", "CYCLES_CONCURRENT_STATES_FACTOR": STATES_FACTOR}

    def on_line(line, state):
        if line.startswith("MUX "):
            parts = line.split()
            if parts[1] == "camera":
                state["phase"], state["cam"] = parts[2], int(parts[3])
                base = 0.08 + (w_colour if parts[2] == "depth" else 0.0)
                job.progress = max(job.progress, base + (w_colour if parts[2] == "colour" else w_depth) * state["cam"] / n)
            elif parts[1] == "stage" and parts[2] == "ready":
                job.progress = max(job.progress, 0.08)
            elif parts[1] == "stage" and parts[2] == "plants":
                job.progress = max(job.progress, 0.03)
            return
        m = SAMPLE_RE.search(line)
        if m and state["phase"] == "colour":
            k, total = int(m.group(1)), max(1, int(m.group(2)))
            job.progress = max(job.progress, 0.08 + w_colour * (state["cam"] + k / total) / n)

    state, took = blender(job, cmd, env, on_line)
    try:
        stats = json.load(open(os.path.join(job.dir, "stats.json")))
    except (OSError, ValueError):
        stats = {}
    for i, cid in enumerate(job.cameras):
        for p in req["passes"]:
            if not os.path.isfile(os.path.join(job.dir, f"{p}-{i}.png")):
                raise RuntimeError(f"Blender wrote no {p} picture for camera {cid}")
    return {"seconds": round(took, 1), "peak_gb": round(state["peak"], 2), "samples": req["samples"], "quality": req["quality"],
            "size": "x".join(map(str, req["size"])), **{k: v for k, v in stats.items() if k in ("triangles", "device", "plants", "plant_source", "sky", "exposure", "interior_lights", "cameras")}}


def perform(job, req):
    """A Performer take: Blender renders every frame (progress to 0.95), ffmpeg makes the mp4 (H.264, yuv420p)."""
    os.makedirs(job.dir, exist_ok=True)
    if req.get("body"):
        spec = PL.body_job_spec(req, job.dir, req["body"]["clip"])
        script = WALK_SCRIPT
    else:
        spec = PL.job_spec(req, job.dir)
        script = PERF_SCRIPT
    with open(os.path.join(job.dir, "job.json"), "w") as f:
        json.dump(spec, f)
    n = req["frames"]
    # Not --factory-startup: MPFB and its asset packs are the user's extension and data (deploy/face-rig.sh)
    cmd = [BLENDER, "-b", "-noaudio", "--python-exit-code", "1", "--python", script, "--", os.path.join(job.dir, "job.json")]
    env = {**os.environ, "PYTHONNOUSERSITE": "1"}

    def on_line(line, state):
        parts = line.split()
        if len(parts) >= 3 and parts[0] == "MUX" and parts[1] == "frame":
            try:
                job.progress = max(job.progress, 0.1 + 0.85 * int(parts[2]) / n)
            except ValueError:
                pass
        elif len(parts) >= 2 and parts[0] == "MUX" and parts[1] == "render":
            job.progress = max(job.progress, 0.1)

    state, took = blender(job, cmd, env, on_line)
    pngs = sorted(f for f in os.listdir(job.dir) if f.startswith("f_") and f.endswith(".png"))
    if req.get("body") and pngs:  # a body clip shorter than the take ends the render early
        n = len(pngs)
    if len(pngs) != n:
        raise RuntimeError(f"Blender wrote {len(pngs)} of {n} frames")
    t1 = time.time()
    enc = subprocess.run([FFMPEG, "-v", "error", "-y", "-framerate", str(req["fps"]), "-i", os.path.join(job.dir, "f_%04d.png"),
                          "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                          os.path.join(job.dir, "performer.mp4")], capture_output=True, text=True, timeout=600)
    if enc.returncode != 0 or not os.path.isfile(os.path.join(job.dir, "performer.mp4")):
        raise RuntimeError("ffmpeg could not make the mp4: " + (enc.stderr.strip().splitlines() or ["no reason given"])[-1][:200])
    for f in pngs:
        os.unlink(os.path.join(job.dir, f))
    return {"seconds": round(time.time() - t1 + took, 1), "blender_seconds": round(took, 1), "encode_seconds": round(time.time() - t1, 1),
            "peak_gb": round(state["peak"], 2), "frames": n, "fps": req["fps"], "size": "x".join(map(str, req["size"])),
            "framing": req["framing"], "quality": req["quality"], "bytes": os.path.getsize(os.path.join(job.dir, "performer.mp4")),
            **({"body": {k: v for k, v in req["body"].items() if k != "clip"}} if req.get("body") else {})}


def learn(job, req):
    """A motion from a video: learn_motion.py in the motion venv (download, landmarks, clip; the video deleted at once),
    then the clip into the library. Progress: download to 0.1, landmarks to 0.9."""
    os.makedirs(job.dir, exist_ok=True)
    spec = MO.learn_spec(req, job.dir)
    with open(os.path.join(job.dir, "job.json"), "w") as f:
        json.dump(spec, f)
    cmd = [MO.PYTHON, "-I", MO.LEARN_SCRIPT, os.path.join(job.dir, "job.json")]
    env = {**os.environ, "PYTHONNOUSERSITE": "1"}
    got = {}

    def on_line(line, state):
        parts = line.split()
        if len(parts) >= 3 and parts[0] == "MUX" and parts[1] == "frame":
            try:
                i, n = int(parts[2]), int(parts[3]) if len(parts) > 3 else 0
                job.progress = max(job.progress, 0.1 + 0.8 * (i / n if n else min(0.9, i / 900)))
            except ValueError:
                pass
        elif len(parts) >= 3 and parts[:3] == ["MUX", "stage", "landmarks"]:
            job.progress = max(job.progress, 0.1)
        elif len(parts) >= 3 and parts[:2] == ["MUX", "stats"]:
            got.update(json.loads(line.split(" ", 2)[2]))

    state, took = blender(job, cmd, env, on_line)
    clip = json.load(open(spec["out"]))
    mid = MO.save_learned(clip, req["name"], req["kind"], {k: got[k] for k in ("found", "of", "engine", "root") if k in got})
    os.unlink(spec["out"])
    log(f"motion learned: {got.get('frames')} frames, a person in {got.get('found')} of {got.get('of')}")
    return {"motion_id": mid, "seconds": round(took, 1), "peak_gb": round(state["peak"], 2), "engine": req["engine"], **got}


def mpfb_data():
    """MakeHuman's data where MPFB keeps it (the newest Blender's extensions), or $MPFB_DATA."""
    if os.environ.get("MPFB_DATA"):
        return os.environ["MPFB_DATA"]
    import glob
    hits = sorted(glob.glob(home("~/Library/Application Support/Blender/*/extensions/blender_org/mpfb/data")))
    return hits[-1] if hits else ""


def bodyfit_missing():
    """Why a fit can't run on this Mac, in words, or None."""
    if not os.path.isfile(BODYFIT_PYTHON):
        return f"the body-fit venv is not set up on this Mac ({BODYFIT_PYTHON}): run deploy/body-fit.sh --setup"
    if not mpfb_data():
        return "MPFB's MakeHuman data is not on this Mac: run deploy/face-rig.sh"
    return None


def fit_body(job, req):
    """1-4 photos -> MakeHuman's dials: outline and joints (body_detect.py), then the search (fit_body.py), both in the
    body-fit venv. The photos are written to the job's own folder (mode 700) and deleted when it ends (run()'s finally,
    and here as soon as the fit has read them). Progress: detection to 0.35, the search to 0.98."""
    os.makedirs(job.dir, mode=0o700, exist_ok=True)
    os.chmod(job.dir, 0o700)
    inbox, out = os.path.join(job.dir, "in"), os.path.join(job.dir, "run")
    os.makedirs(inbox, mode=0o700)
    os.makedirs(out, mode=0o700)
    for i, (kind, data) in enumerate(req["images"]):
        with open(os.path.join(inbox, f"{i}.{kind}"), "wb") as f:
            f.write(data)
    n = len(req["images"])
    hints = dict(req["hints"], overlays=bool(req["overlays"]))
    with open(os.path.join(out, "hints.in"), "w") as f:
        json.dump(hints, f)
    env = {**os.environ, "PYTHONNOUSERSITE": "1", "MPFB_DATA": mpfb_data(),
           "U2NET_HOME": os.path.join(BODYFIT_WEIGHTS, "u2net"), "TORCH_HOME": os.path.join(BODYFIT_WEIGHTS, "torch")}
    seen = {"photos": 0, "found": 0}

    def on_detect(line, state):
        parts = line.split()
        if len(parts) >= 3 and parts[0] == "MUX" and parts[1] in {str(i) for i in range(n)}:
            seen["photos"] += 1
            seen["found"] += 0 if "no person found" in line else 1
            job.progress = max(job.progress, 0.05 + 0.3 * seen["photos"] / n)
        elif len(parts) >= 3 and parts[:3] == ["MUX", "models", "loaded"]:
            job.progress = max(job.progress, 0.05)

    t0 = time.time()
    _, took_d = blender(job, [BODYFIT_PYTHON, "-I", os.path.join(RIG, "body_detect.py"), inbox, out], env, on_detect)
    shutil.rmtree(inbox, ignore_errors=True)   # the photos as sent: gone now (the working copies go after the search)
    if not any(f.endswith(".json") and f != "result.json" for f in os.listdir(out)):
        raise RuntimeError(f"no person was found in any of the {n} photos")
    stage = {"start1": 0.45, "start2": 0.6, "targets": 0.85}

    def on_fit(line, state):
        parts = line.split()
        if len(parts) >= 3 and parts[:2] == ["MUX", "stage"] and parts[2] in stage:
            job.progress = max(job.progress, stage[parts[2]])

    job.progress = max(job.progress, 0.35)
    state, took_f = blender(job, [BODYFIT_PYTHON, "-I", os.path.join(RIG, "fit_body.py"), out, os.path.join(out, "hints.in")], env, on_fit)
    res = json.load(open(os.path.join(out, "result.json")))
    keep = []
    for f in sorted(os.listdir(out)):          # every working copy of a photo, its outline and joints: deleted
        p = os.path.join(out, f)
        if req["overlays"] and re.fullmatch(r"[0-3]_(overlay|side)\.jpg", f):
            keep.append(f)
            continue
        if f != "result.json":
            os.unlink(p)
    if res.get("refused"):
        raise AgeFloor("the photos fit a body at or under 18 years; refused")
    job.overlays = keep
    photos = [dict(v, photo=int(k)) for k, v in sorted(res.get("photos", {}).items())]
    job.result = {"macros": res["macros"], "thread": res.get("thread"), "targets": res["targets"], "age_years": res["age_years"],
                  "measurements": res["measurements"], "start_measurements": res.get("start_measurements"), "photos": photos,
                  "overlays": [{"photo": int(f[0]), "view": f[2:-4]} for f in keep]}
    return {"seconds": round(time.time() - t0, 1), "detect_seconds": round(took_d, 1), "fit_seconds": round(took_f, 1),
            "peak_gb": round(state["peak"], 2), "photos": n, "found": seen["found"], "evaluations": res.get("evaluations")}


def build_body(job, req):
    """A shaped body GLB with live morphs (export_body.py in Blender, MPFB loaded: not --factory-startup)."""
    os.makedirs(job.dir, exist_ok=True)
    spec = {"macros": req["macros"], "targets": req["targets"], "dials": req["dials"]}
    with open(os.path.join(job.dir, "job.json"), "w") as f:
        json.dump(spec, f)
    got = {"checks": []}

    def on_line(line, state):
        parts = line.split(" ", 2)
        if len(parts) < 2 or parts[0] != "MUX":
            return
        if parts[1] == "measurements":
            got["measurements"] = json.loads(parts[2])
            job.progress = max(job.progress, 0.8)
        elif parts[1] == "morphs":
            got["morphs"] = parts[2].split()[1:]
        elif parts[1] == "rig":
            job.progress = max(job.progress, 0.2)
        elif parts[1] == "numpy":
            job.progress = max(job.progress, 0.4)
        elif parts[1] == "bones":
            got["bones"] = parts[2].split()
        elif line.startswith("MUX joint check"):
            got["checks"].append(line[len("MUX joint check "):][:200])

    glb = os.path.join(job.dir, "body.glb")
    cmd = [BLENDER, "-b", "-noaudio", "--python-exit-code", "1", "--python", os.path.join(RIG, "export_body.py"), "--", glb, os.path.join(job.dir, "job.json")]
    state, took = blender(job, cmd, {**os.environ, "PYTHONNOUSERSITE": "1"}, on_line)
    if not os.path.isfile(glb):
        raise RuntimeError("Blender wrote no GLB")
    size = os.path.getsize(glb)
    job.result = {"measurements": got.get("measurements"), "morphs": got.get("morphs", []), "bones": got.get("bones", []), "bytes": size}
    return {"seconds": round(took, 1), "peak_gb": round(state["peak"], 2), "bytes": size, "morphs": len(got.get("morphs", [])),
            "joint_checks": got["checks"]}


# ── Jobs ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def run(job):
    with _running:
        if job.status != "queued":  # cancelled while it waited
            return
        ok, have = has_room(job.need_gb)
        if not ok:
            job.end("failed", {"type": "out_of_memory", "message": f"only {have:.0f} GB free on this Mac when the render's turn came; it needs about {job.need_gb:g} GB: try again later"})
            return
        job.status = "running"
        req = job.req
        job.req = None
        try:
            job.stats = {"render": render, "performance": perform, "motion": learn, "bodyfit": fit_body, "body": build_body}[job.kind](job, req)
            job.progress = 1.0
            job.end("succeeded")
        except Cancelled:
            job.end("cancelled")
        except AgeFloor as e:
            log(f"job {job.id} refused: age floor")
            job.end("failed", {"type": "age_floor", "message": str(e)})
        except Exception as e:  # noqa: BLE001 – the caller gets the reason; never the set
            msg = str(e)[:300] or type(e).__name__
            kind = "out_of_memory" if isinstance(e, MemoryError) else "server_error"
            log(f"job {job.id} failed: {type(e).__name__}")
            job.end("failed", {"type": kind, "message": msg})
        finally:
            job.proc = None
            for f in ("set.glb", "job.json", "video.upload"):  # a take's job.json holds its keys: gone with the GLB
                try:
                    os.unlink(os.path.join(job.dir, f))
                except OSError:
                    pass
            if job.kind == "bodyfit":  # whatever happened: the photos and every copy of them go (overlays only if asked)
                shutil.rmtree(os.path.join(job.dir, "in"), ignore_errors=True)
                out = os.path.join(job.dir, "run")
                for f in (os.listdir(out) if os.path.isdir(out) else []):
                    if job.status != "succeeded" or f not in job.overlays:
                        try:
                            os.unlink(os.path.join(out, f))
                        except OSError:
                            pass
            if job.status != "succeeded" or job.kind == "motion":  # a learned motion is in the library; nothing stays here
                shutil.rmtree(job.dir, ignore_errors=True)


def worker():
    while True:
        job = _queue.get()
        try:
            run(job)
        finally:
            _queue.task_done()


def submit(req, kind="render"):
    with _jobs_lock:
        waiting = sum(1 for j in _jobs.values() if j.status in ("queued", "running"))
        if waiting >= MAX_QUEUE:
            return None
        job = Job(req, kind)
        _jobs[job.id] = job
    _queue.put(job)
    return job


def cancel(job):
    if job.status in ("queued", "running"):
        job.cancel.set()
        if job.status == "queued":
            job.end("cancelled")
        else:
            job.status = "cancelled"  # Blender is stopped by the watcher within half a second; no pictures come
            stop(job.proc)
    return job


def forget(job):
    shutil.rmtree(job.dir, ignore_errors=True)


def get(job_id, kind=None):
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job and kind and job.kind != kind:
            return None
        if job and job.finished and time.time() - job.finished > KEEP_S:
            del _jobs[job_id]
            forget(job)
            return None
        return job


def reap():
    with _jobs_lock:
        old = [j for j in _jobs.values() if j.finished and time.time() - j.finished > KEEP_S]
        for j in old:
            del _jobs[j.id]
    for j in old:
        forget(j)


def reaper():
    while True:
        time.sleep(30)
        reap()


def running():
    with _jobs_lock:
        return any(j.status == "running" for j in _jobs.values())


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

    def do_GET(self):
        u = urlsplit(self.path)
        path = u.path.rstrip("/")
        if path in ("", "/health", "/v1/models"):
            # loaded: Blender is running now. need_gb: what a render needs free when none runs (mux makes the room)
            busy = running()
            return self._send(200, {"object": "list", "data": [{"id": MODEL, "object": "model", "route": ROUTE, "loaded": busy,
                                                                 "need_gb": 0 if busy else NEED_GB, "blender": os.path.isfile(BLENDER)}]})
        parts = path.split("/")  # ["", "v1", "scenes", "renders", id, (colour|depth)]
        if parts[1:4] == ["v1", "scenes", "motions"]:
            return self._motions_get(parts, parse_qs(u.query))
        if parts[1:4] == ["v1", "scenes", "bodies"]:
            return self._bodies_get(parts, parse_qs(u.query))
        if len(parts) in (5, 6) and parts[1:4] == ["v1", "scenes", "performances"]:
            job = get(parts[4], "performance")
            if not job:
                return self._error(404, "no such performance render (or it expired: renders are kept 1 hour)", "not_found")
            if len(parts) == 5:
                return self._send(200, job.view())
            if parts[5] == "video":
                if job.status != "succeeded":
                    return self._error(409, f"the render is {job.status}, not ready", "not_ready")
                try:
                    data = open(os.path.join(job.dir, "performer.mp4"), "rb").read()
                except OSError:
                    return self._error(404, "the clip is gone (renders are kept 1 hour)", "not_found")
                self.send_response(200)
                self.send_header("content-type", "video/mp4")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
        if len(parts) in (5, 6) and parts[1:4] == ["v1", "scenes", "renders"]:
            job = get(parts[4], "render")
            if not job:
                return self._error(404, "no such scene render (or it expired: renders are kept 1 hour)", "not_found")
            if len(parts) == 5:
                return self._send(200, job.view())
            if parts[5] in ("colour", "depth"):
                if parts[5] not in job.passes:
                    return self._error(404, f"this render has no {parts[5]} pass (passes: {', '.join(job.passes)})", "not_found")
                cam = (parse_qs(u.query).get("camera") or [None])[0]
                if cam is None and len(job.cameras) == 1:
                    cam = job.cameras[0]
                if cam not in job.cameras:
                    return self._error(400 if cam is None else 404, "camera=<id> names one of the render's cameras: " + ", ".join(job.cameras), "invalid_request_error" if cam is None else "not_found")
                if job.status != "succeeded":
                    return self._error(409, f"the render is {job.status}, not ready", "not_ready")
                try:
                    data = open(os.path.join(job.dir, f"{parts[5]}-{job.cameras.index(cam)}.png"), "rb").read()
                except OSError:
                    return self._error(404, "the picture is gone (renders are kept 1 hour)", "not_found")
                self.send_response(200)
                self.send_header("content-type", "image/png")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
        self._error(404, "not found", "not_found")

    def _bodies_get(self, parts, qs):
        q = {k: v[0] for k, v in qs.items()}
        if len(parts) in (6, 7) and parts[4] == "fit":
            job = get(parts[5], "bodyfit")
            if not job:
                return self._error(404, "no such body fit (or it expired: fits are kept 1 hour)", "not_found")
            if len(parts) == 6:
                return self._send(200, job.view())
            if parts[6] == "overlay":
                if job.status != "succeeded":
                    return self._error(409, f"the fit is {job.status}, not ready", "not_ready")
                name = f"{q.get('photo', '0')}_{q.get('view', 'overlay')}.jpg"
                if name not in job.overlays:
                    return self._error(404, "no such overlay (ask for overlays: true; photo=<index>, view=overlay|side)", "not_found")
                return self._file(os.path.join(job.dir, "run", name), "image/jpeg")
        if len(parts) in (5, 6) and parts[4] != "fit":
            job = get(parts[4], "body")
            if not job:
                return self._error(404, "no such body (or it expired: bodies are kept 1 hour)", "not_found")
            if len(parts) == 5:
                return self._send(200, job.view())
            if parts[5] == "glb":
                if job.status != "succeeded":
                    return self._error(409, f"the body is {job.status}, not ready", "not_ready")
                return self._file(os.path.join(job.dir, "body.glb"), "model/gltf-binary")
        return self._error(404, "not found", "not_found")

    def _file(self, path, ctype):
        try:
            data = open(path, "rb").read()
        except OSError:
            return self._error(404, "the file is gone (jobs are kept 1 hour)", "not_found")
        self.send_response(200)
        self.send_header("content-type", ctype)
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _bodies_post(self, parts, raw):
        fit = parts[4:5] == ["fit"]
        if len(parts) in (6, 7) and parts[-1] == "cancel" and (len(parts) == 7) == fit:
            job = get(parts[5] if fit else parts[4], "bodyfit" if fit else "body")
            if not job:
                return self._error(404, "no such body job (or it expired)", "not_found")
            cancel(job)
            return self._send(200, {"id": job.id, "status": job.status})
        if parts[4:] not in (["fit"], []):
            return self._error(404, "not found", "not_found")
        try:
            b = json.loads(raw or b"{}")
        except ValueError:
            return self._error(400, "the body is not JSON")
        try:
            req = BL.validate_fit(b) if fit else BL.validate_build(b)
        except BL.AgeFloorError as e:
            return self._error(422, str(e), "age_floor")
        except (ValueError, TypeError) as e:
            return self._error(400, str(e)[:300])
        missing = bodyfit_missing() if fit else (None if os.path.isfile(BLENDER) else f"Blender is not installed on this Mac ({BLENDER}): run deploy/face-rig.sh")
        if missing:
            return self._error(503, missing, "backend_missing")
        why = busy_reason(BODYFIT_NEED_GB if fit else BODY_NEED_GB, "a body fit" if fit else "a body")
        if why:
            return self._error(429, why, "busy")
        job = submit(req, "bodyfit" if fit else "body")
        if job is None:
            return self._error(429, f"the Mac is busy: {MAX_QUEUE} jobs are already waiting or being made; try again later", "queue_full")
        return self._send(202, {"id": job.id, "object": OBJECT[job.kind], "status": job.status, "model": ROUTE})

    def _motions_get(self, parts, qs):
        q = {k: v[0] for k, v in qs.items()}
        if len(parts) == 4:
            try:
                limit = int(q.get("limit", 20))
            except ValueError:
                return self._error(400, "limit must be a whole number from 1 to 100")
            try:
                return self._send(200, {"object": "list", "data": MO.search(q.get("q", ""), limit)})
            except MO.BadInput as e:
                return self._error(400, str(e))
        if len(parts) == 6 and parts[4] == "learn":
            job = get(parts[5], "motion")
            if not job:
                return self._error(404, "no such motion job (or it expired: jobs are kept 1 hour)", "not_found")
            return self._send(200, job.view())
        if len(parts) == 5:
            try:
                return self._send(200, MO.clip(parts[4], q))
            except MO.BadInput as e:
                return self._error(400, str(e))
            except KeyError:
                return self._error(404, f"no such motion: {parts[4][:60]}", "not_found")
            except LookupError as e:
                return self._error(503, str(e), "backend_missing")
        return self._error(404, "not found", "not_found")

    def _motions_post(self, parts, raw):
        if parts[4:] == ["youtube-search"]:
            try:
                b = json.loads(raw or b"{}")
            except ValueError:
                return self._error(400, "the body is not JSON")
            try:
                return self._send(200, {"object": "list", "data": MO.youtube_search(b)})
            except MO.BadInput as e:
                return self._error(400, str(e))
            except FileNotFoundError as e:
                return self._error(503, str(e), "backend_missing")
            except (RuntimeError, subprocess.TimeoutExpired, ValueError) as e:
                return self._error(502, str(e)[:300] if isinstance(e, RuntimeError) else "YouTube's search did not answer in time", "upstream_error")
        if parts[4:] == ["learn"]:
            try:
                b = json.loads(raw or b"{}")
            except ValueError:
                return self._error(400, "the body is not JSON")
            try:
                req = MO.validate_learn(b)
            except MO.BadInput as e:
                return self._error(400, str(e))
            missing = MO.backend_missing(req["engine"])
            if missing:
                return self._error(503, missing, "backend_missing")
            why = busy_reason(MO.NEED_GB, "learning a motion")
            if why:
                return self._error(429, why, "busy")
            job = submit(req, "motion")
            if job is None:
                return self._error(429, f"the Mac is busy: {MAX_QUEUE} jobs are already waiting or being made; try again later", "queue_full")
            return self._send(202, {"id": job.id, "object": "scene.motion_learn", "status": job.status})
        if len(parts) == 7 and parts[4] == "learn" and parts[6] == "cancel":
            job = get(parts[5], "motion")
            if not job:
                return self._error(404, "no such motion job (or it expired)", "not_found")
            cancel(job)
            return self._send(200, {"id": job.id, "status": job.status})
        return self._error(404, "not found", "not_found")

    def do_POST(self):
        path = urlsplit(self.path).path.rstrip("/")
        try:
            length = int(self.headers.get("content-length") or 0)
        except ValueError:
            return self._error(400, "bad content-length")
        if length > MAX_BODY:
            self.close_connection = True
            return self._error(413, f"the body is over {MAX_BODY // 1024 // 1024} MB", "request_too_large")
        parts = path.split("/")
        if path == "/v1/scenes/performances" and length > MAX_PERF_BODY:
            self.close_connection = True
            return self._error(413, f"the body is over {MAX_PERF_BODY // 1024 // 1024} MB", "request_too_large")
        if parts[1:4] == ["v1", "scenes", "motions"] and length > MO.MAX_BODY:
            self.close_connection = True
            return self._error(413, f"the body is over {MO.MAX_BODY // 1024 // 1024} MB: send at most 30 s of video", "request_too_large")
        if parts[1:4] == ["v1", "scenes", "bodies"]:
            cap = MAX_BODYFIT_BODY if parts[4:5] == ["fit"] else MAX_BODY_BUILD
            if length > cap:
                self.close_connection = True
                return self._error(413, f"the body is over {cap // 1024} kB", "request_too_large")
        raw = self.rfile.read(length) if length else b""
        if parts[1:4] == ["v1", "scenes", "motions"]:
            return self._motions_post(parts, raw)
        if parts[1:4] == ["v1", "scenes", "bodies"]:
            return self._bodies_post(parts, raw)
        if path == "/v1/scenes/performances":
            try:
                b = json.loads(raw or b"{}")
            except ValueError:
                return self._error(400, "the body is not JSON")
            try:
                req = PL.validate(b)
                if req.get("body"):
                    req["body"]["clip"] = MO.body_clip(req["body"], req["seconds"], req["fps"])
            except (PL.BadInput, MO.BadInput) as e:
                return self._error(400, str(e))
            except LookupError as e:
                return self._error(503, str(e), "backend_missing")
            if not os.path.isfile(BLENDER):
                return self._error(503, f"Blender is not installed on this Mac ({BLENDER}): run deploy/face-rig.sh", "backend_missing")
            why = busy_reason(PERF_NEED_GB, "a performance render")
            if why:
                return self._error(429, why, "busy")
            job = submit(req, "performance")
            if job is None:
                return self._error(429, f"the Mac is busy: {MAX_QUEUE} scene renders are already waiting or being made; try again later", "queue_full")
            return self._send(202, {"id": job.id, "object": "scene.performance", "status": job.status, "model": ROUTE})
        if len(parts) == 6 and parts[1:4] == ["v1", "scenes", "performances"] and parts[5] == "cancel":
            job = get(parts[4], "performance")
            if not job:
                return self._error(404, "no such performance render (or it expired)", "not_found")
            cancel(job)
            return self._send(200, {"id": job.id, "status": job.status})
        if path == "/v1/scenes/renders":
            try:
                b = json.loads(raw or b"{}")
            except ValueError:
                return self._error(400, "the body is not JSON")
            try:
                req = L.validate(b)
            except L.BadInput as e:
                return self._error(400, str(e))
            if not os.path.isfile(BLENDER):
                return self._error(503, f"Blender is not installed on this Mac ({BLENDER}): run deploy/scene-render.sh", "backend_missing")
            why = busy_reason()
            if why:
                return self._error(429, why, "busy")
            job = submit(req)
            if job is None:
                return self._error(429, f"the Mac is busy: {MAX_QUEUE} scene renders are already waiting or being made; try again later", "queue_full")
            return self._send(202, {"id": job.id, "object": "scene.render", "status": job.status, "model": ROUTE})
        if len(parts) == 6 and parts[1:4] == ["v1", "scenes", "renders"] and parts[5] == "cancel":
            job = get(parts[4], "render")
            if not job:
                return self._error(404, "no such scene render (or it expired)", "not_found")
            cancel(job)
            return self._send(200, {"id": job.id, "status": job.status})
        self._error(404, "not found", "not_found")

    def log_message(self, *_):
        pass


def start(port=PORT):
    """The server and its threads; serve_forever() is the caller's (tests run it on a thread)."""
    os.makedirs(WORK, exist_ok=True)
    # Jobs left by a server that stopped: nothing can fetch them now
    for d in os.listdir(WORK):
        if d.startswith(("scene_", "perf_", "motion_", "bodyfit_", "body_")):
            shutil.rmtree(os.path.join(WORK, d), ignore_errors=True)
    threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=reaper, daemon=True).start()
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    log(f"scene-render on 127.0.0.1:{PORT}: {MODEL} ({BLENDER}), needs {NEED_GB:g} GB free, capped at {MAX_GB:g} GB, kept {KEEP_S / 60:g} min, assets {ASSETS}")
    start().serve_forever()
