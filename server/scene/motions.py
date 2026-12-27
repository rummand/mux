"""Motions for Thread's Character Studio: a library of body motion clips (CMU's motion capture, and clips learned from
a video), served by the scene server. Standard library only; docs/motion.md has the long form.

  GET  /v1/scenes/motions?q=words&limit=n     → {object: "list", data: [{id, title, source, tags}]}
  GET  /v1/scenes/motions/{id}?seconds&walk&start&end&fps&rate → a mux.motion/1 clip (server/rig/motion_lib.py)
  POST /v1/scenes/motions/learn {video_b64 | youtube_url, start, end; name?, fps?} → 202 {id: "motion_…", status}
  GET  /v1/scenes/motions/learn/{id}           → {id, status, progress, error?, stats?: {motion_id, frames, found, of}}
  POST /v1/scenes/motions/learn/{id}/cancel    → {id, status}
  POST /v1/scenes/motions/youtube-search {q, limit?} → {object: "list", data: [{id, title, channel, duration, url, thumbnail}]}

Only movement is kept from a video: the 3D landmarks become a clip, and the video is deleted as soon as the landmarks
are read (and on any failure). No picture, face or name from a video is kept; a learned clip keeps the name the caller
gave it, the kind of source and the counts, not the video's address or title.
"""
import json, os, re, secrets, subprocess, sys, time

here = os.path.dirname(os.path.abspath(__file__))
RIG = os.path.join(os.path.dirname(here), "rig")
sys.path.insert(0, RIG)
import motion_lib as ML  # noqa: E402

home = os.path.expanduser
MOTION_HOME = home(os.environ.get("MUX_MOTION_HOME", "~/.mux/motion"))
# The server reads nothing from the drive: a launchd agent's first read of a removable volume waits on macOS's privacy
# prompt. deploy/motion.sh downloads to the drive and copies what the library serves in (CMU's tagged clips, 17 MB; the
# pose model, 30 MB), the way h3_in brings a model in for use.
CMU_DIR = os.environ.get("MUX_MOTION_CMU", os.path.join(MOTION_HOME, "cmu"))
STYLE_DIR = os.environ.get("MUX_MOTION_LIBRARY", os.path.join(MOTION_HOME, "library"))  # deploy/motion.sh --fetch-styles
INDEX = os.environ.get("MUX_MOTION_INDEX", os.path.join(MOTION_HOME, "cmu-index.json"))
LEARNED = os.environ.get("MUX_MOTION_LEARNED", os.path.join(MOTION_HOME, "learned"))
PYTHON = os.environ.get("MUX_MOTION_PYTHON", os.path.join(MOTION_HOME, "venv", "bin", "python"))
YTDLP = os.environ.get("MUX_MOTION_YTDLP", os.path.join(MOTION_HOME, "venv", "bin", "yt-dlp"))
POSE_MODEL = os.environ.get("MUX_MOTION_POSE_MODEL", os.path.join(MOTION_HOME, "models", "pose_landmarker_heavy.task"))
LEARN_SCRIPT = os.path.join(RIG, "learn_motion.py")
# The "rtmw-motionbert" engine (deploy/motion.sh --setup-pose3d): its own venv (torch, onnxruntime, rtmlib) and models
# copied in from the drive (det.onnx, rtmw.onnx, motionbert/ with its code and weights)
POSE3D_PYTHON = os.environ.get("MUX_MOTION_POSE3D_PYTHON", os.path.join(MOTION_HOME, "pose3d-venv", "bin", "python"))
POSE3D_MODELS = os.environ.get("MUX_MOTION_POSE3D_MODELS", os.path.join(MOTION_HOME, "pose3d"))
ENGINES = ("rtmw-motionbert", "mediapipe")
MAX_VIDEO_S = 30.0
MAX_VIDEO_BYTES = 48 * 1024 * 1024
MAX_BODY = 70 * 1024 * 1024
NEED_GB = float(os.environ.get("MUX_MOTION_NEED_GB", "3"))

BadInput = ML.BadInput
YT_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
LEARNED_ID = re.compile(r"^learned-[0-9a-f]{16}$")


# ── The library ──────────────────────────────────────────────────────────────────────────────────────────────────

_index = {"mtime": None, "entries": []}


def cmu_entries():
    """CMU's index (deploy/motion.sh --fetch builds it), read again when the file changes; [] before it exists."""
    try:
        m = os.path.getmtime(INDEX)
    except OSError:
        return []
    if _index["mtime"] != m:
        _index["entries"] = json.load(open(INDEX))["entries"]
        _index["mtime"] = m
    return _index["entries"]


def learned_entries():
    out = []
    try:
        names = sorted(os.listdir(LEARNED))
    except OSError:
        return out
    for n in names:
        if n.endswith(".meta.json"):
            try:
                out.append(json.load(open(os.path.join(LEARNED, n))))
            except (OSError, ValueError):
                continue
    return out


def search(q, limit=20):
    """Words → the best motions, learned ones first when they match as well."""
    if not isinstance(q, str) or len(q) > 200:
        raise BadInput("q must be words, at most 200 characters")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
        raise BadInput("limit must be a whole number from 1 to 100")
    learned = learned_entries()
    every = learned + ML.STYLED + cmu_entries()
    hits = ML.search(every, q, limit) if q.strip() else every[:limit]
    return [view(e) for e in hits]


def view(e):
    if e["id"] in ML.STYLED_BY_ID:
        src = ML.SOURCES[e["source"]]
        return {"id": e["id"], "title": e["title"], "source": {"kind": e["source"], "licence": src["licence"], "credit": src["credit"]}}
    if e["id"].startswith("cmu-"):
        return {"id": e["id"], "title": e["description"], "source": {"kind": "cmu", "subject": e.get("subject"), "about": e.get("about")}}
    return {"id": e["id"], "title": e.get("title") or e["description"], "source": e.get("source", {}), "created_at": e.get("created_at")}


def _bvh_path(cid):
    """cmu-137_38 → its BVH in the library's copy (deploy/motion.sh --fetch puts clips there). A clip not copied in is
    a LookupError naming the command, not a download from here (downloads go to the drive, by the deploy script)."""
    path = os.path.join(CMU_DIR, ML.cmu_path(cid))
    if os.path.isfile(path):
        return path
    raise LookupError(f"{cid} is not in this Mac's library yet: run deploy/motion.sh --fetch {cid} (or --fetch all)")


def _opt_num(qs, name, lo, hi, cast=float):
    v = qs.get(name)
    if v is None:
        return None
    try:
        x = cast(v)
    except (TypeError, ValueError):
        raise BadInput(f"{name} must be a number from {lo:g} to {hi:g}") from None
    if not lo <= x <= hi:
        raise BadInput(f"{name} must be from {lo:g} to {hi:g}")
    return x


def clip(mid, qs=None):
    """A motion by id → a packed mux.motion/1 clip. CMU clips are cut here: `walk` picks the straightest stretch of
    `seconds` and turns it to walk toward -y; else `start`/`end` (seconds into the capture). `rate` plays it faster."""
    qs = qs or {}
    if LEARNED_ID.match(mid or ""):
        try:
            return json.load(open(os.path.join(LEARNED, mid + ".json")))
        except OSError:
            raise KeyError(mid) from None
    if mid in ML.STYLED_BY_ID:
        return styled(mid, qs)
    if not (mid or "").startswith("cmu-"):
        raise KeyError(mid)
    try:
        ML.cmu_path(mid)
    except ML.BadInput:
        raise KeyError(mid) from None
    fps = int(_opt_num(qs, "fps", 12, 60, int) or 24)
    seconds = _opt_num(qs, "seconds", 1, 60)
    rate = _opt_num(qs, "rate", 0.5, 2) or 1.0
    start, end = _opt_num(qs, "start", 0, 3600), _opt_num(qs, "end", 0, 3600)
    walk = str(qs.get("walk", "")).lower() in ("1", "true", "yes")
    if start is not None and end is not None and end <= start:
        raise BadInput("end must come after start")
    entry = next((e for e in cmu_entries() if e["id"] == mid), None)
    b = ML.parse_bvh(open(_bvh_path(mid)).read())
    meta = {"id": mid, "source": {"kind": "cmu", "title": entry["description"] if entry else None, "credit": ML.CMU_CREDIT}}
    c = ML.clip_from_bvh(b, unit_m=ML.CMU_UNIT_M, fps=fps, start_s=start, end_s=end, meta=meta, rate=rate)
    if walk:
        c, (a, e) = ML.facing_walk(c, seconds or 5)
        c["source"]["window_s"] = [round((start or 0) + a * rate / fps, 2), round((start or 0) + e * rate / fps, 2)]
    elif seconds and c["frames"] > seconds * fps:
        c = ML.cut(c, 0, int(round(seconds * fps)))
    if c["frames"] > 60 * fps:
        c = ML.cut(c, 0, 60 * fps)
    return ML.pack(c)


def styled(mid, qs):
    """A professional walk (motion_lib.STYLED) from the library's copy; cut like a CMU clip (walk, start/end, rate)."""
    e = ML.STYLED_BY_ID[mid]
    path = os.path.join(STYLE_DIR, ML.SOURCES[e["source"]]["root"], e["file"])
    if not os.path.isfile(path):
        raise LookupError(f"{mid} is not in this Mac's library yet: run deploy/motion.sh --fetch-styles")
    fps = int(_opt_num(qs, "fps", 12, 60, int) or 24)
    seconds = _opt_num(qs, "seconds", 1, 60)
    rate = _opt_num(qs, "rate", 0.5, 2) or 1.0
    start, end = _opt_num(qs, "start", 0, 3600), _opt_num(qs, "end", 0, 3600)
    if start is not None and end is not None and end <= start:
        raise BadInput("end must come after start")
    c = ML.styled_clip(e, path, fps=fps, rate=rate, start_s=start, end_s=end)
    if str(qs.get("walk", "")).lower() in ("1", "true", "yes"):
        c, (a, z) = ML.facing_walk(c, seconds or 5)
        c["source"]["window_s"] = [round((start or 0) + a * rate / fps, 2), round((start or 0) + z * rate / fps, 2)]
    elif seconds and c["frames"] > seconds * fps:
        c = ML.cut(c, 0, int(round(seconds * fps)))
    if c["frames"] > 60 * fps:
        c = ML.cut(c, 0, 60 * fps)
    return ML.pack(c)


def save_learned(clip_obj, name, source_kind, stats):
    """A learned clip into the library: {id}.json (the clip) and {id}.meta.json (what search shows)."""
    os.makedirs(LEARNED, exist_ok=True)
    mid = "learned-" + secrets.token_hex(8)
    clip_obj["id"] = mid
    ML.check_clip(clip_obj)
    title = name or f"Learned from a {'YouTube video' if source_kind == 'youtube' else 'video'}"
    meta = {"id": mid, "title": title, "description": title, "about": "learned from a video",
            "source": {"kind": source_kind, "method": "landmarks", **stats}, "created_at": int(time.time())}
    clip_obj["source"] = meta["source"]
    tmp = os.path.join(LEARNED, mid + ".json.part")
    json.dump(clip_obj, open(tmp, "w"), separators=(",", ":"))
    os.replace(tmp, os.path.join(LEARNED, mid + ".json"))
    json.dump(meta, open(os.path.join(LEARNED, mid + ".meta.json"), "w"))
    return mid


def body_clip(body, seconds, fps):
    """A performance's take.body ({motion, start?, rate?} or {clip}) → the clip it walks. A CMU motion with no start
    is cut to its straightest walking stretch long enough for the take; a learned one plays from `start`."""
    if "clip" in body:
        ML.check_clip(body["clip"], "take.body.clip")
        c = body["clip"]
        return c if c["fps"] == fps else retime(c, 0.0, 1.0, fps)
    mid, rate, start = body["motion"], body.get("rate", 1.0), body.get("start")
    qs = {"rate": rate, "fps": fps}
    if (mid.startswith("cmu-") or mid in ML.STYLED_BY_ID) and start is None:
        qs.update(walk="1", seconds=seconds * rate + 0.5)
    elif start is not None:
        qs["start"] = start
    try:
        c = clip(mid, {k: str(v) for k, v in qs.items()})
    except KeyError:
        raise BadInput(f"take.body.motion: no such motion ({mid[:60]}); GET /v1/scenes/motions?q= lists them") from None
    if LEARNED_ID.match(mid) and (start or rate != 1.0 or c["fps"] != fps):
        c = retime(c, start or 0.0, rate, fps)
    ML.check_clip(c, "take.body.motion")
    return c


def retime(c, start, rate, fps):
    """A stored clip from `start` seconds, played `rate` times as fast, resampled to `fps` (nearest frame)."""
    src = c["fps"]
    n = int((c["frames"] / src - start) * fps / rate)
    if n < 2:
        raise BadInput("take.body.start is past the motion's end")
    idx = [min(c["frames"] - 1, int(round((start + i * rate / fps) * src))) for i in range(n)]
    out = dict(c, fps=fps, frames=n)
    out["hips"] = [c["hips"][i] for i in idx]
    out["rot"] = {k: [v[i] for i in idx] for k, v in c["rot"].items()}
    out["feet"] = {k: [v[i] for i in idx] for k, v in c["feet"].items()}
    out["contacts"] = {k: "".join(v[i] for i in idx) if isinstance(v, str) else [v[i] for i in idx] for k, v in c.get("contacts", {}).items()}
    if "curl" in c:
        out["curl"] = {k: [v[i] for i in idx] for k, v in c["curl"].items()}
    return out


# ── Learning from a video ───────────────────────────────────────────────────────────────────────────────────────

def youtube_id(url):
    """A YouTube address → its video id, or BadInput. Only watch, youtu.be and shorts addresses: nothing else is fetched."""
    if not isinstance(url, str) or len(url) > 300:
        raise BadInput("youtube_url must be a YouTube address, e.g. https://www.youtube.com/watch?v=…")
    m = (re.match(r"^https?://(?:www\.|m\.)?youtube\.com/watch\?(?:[^#]*&)?v=([A-Za-z0-9_-]{11})(?:[&#].*)?$", url)
         or re.match(r"^https?://youtu\.be/([A-Za-z0-9_-]{11})(?:[?#].*)?$", url)
         or re.match(r"^https?://(?:www\.|m\.)?youtube\.com/shorts/([A-Za-z0-9_-]{11})(?:[?#].*)?$", url))
    if not m:
        raise BadInput("youtube_url must be a YouTube address, e.g. https://www.youtube.com/watch?v=…")
    return m.group(1)


def validate_learn(b):
    """The learn request → what the job needs. BadInput (400) names the field."""
    import base64, binascii
    if not isinstance(b, dict):
        raise BadInput("the body must be a JSON object")
    has_v, has_y = b.get("video_b64") is not None, b.get("youtube_url") is not None
    if has_v == has_y:
        raise BadInput("send one of video_b64 (an mp4, mov or webm, at most 30 s) or youtube_url with start and end")
    name = b.get("name")
    if name is not None and (not isinstance(name, str) or not 1 <= len(name.strip()) <= 120):
        raise BadInput("name must be words, 1 to 120 characters")
    fps = b.get("fps", 24)
    if isinstance(fps, bool) or not isinstance(fps, int) or not 12 <= fps <= 60:
        raise BadInput("fps must be a whole number from 12 to 60")
    engine = b.get("engine")
    if engine is not None and engine not in ENGINES:
        raise BadInput("engine must be " + " or ".join(f'"{e}"' for e in ENGINES) + " (or left out: the best one installed)")
    out = {"name": name.strip() if name else None, "fps": fps, "engine": engine or default_engine()}
    if has_v:
        v = b["video_b64"]
        if not isinstance(v, str):
            raise BadInput("video_b64 must be the video as base64")
        if len(v) > MAX_VIDEO_BYTES * 4 // 3 + 8:
            raise BadInput(f"video_b64: the video is over {MAX_VIDEO_BYTES // 1024 // 1024} MB; send at most 30 s")
        try:
            data = base64.b64decode(v, validate=True)
        except (binascii.Error, ValueError):
            raise BadInput("video_b64 is not base64") from None
        if len(data) < 1024:
            raise BadInput("video_b64 is too small to be a video")
        head = data[:16]
        if not (head[4:8] == b"ftyp" or head[:4] == b"\x1a\x45\xdf\xa3"):
            raise BadInput("video_b64 must be an mp4, mov or webm")
        out.update(kind="video", video=data)
        return out
    vid = youtube_id(b["youtube_url"])
    start, end = b.get("start"), b.get("end")
    for nm, x in (("start", start), ("end", end)):
        if isinstance(x, bool) or not isinstance(x, (int, float)) or not 0 <= x <= 36000:
            raise BadInput(f"{nm} is required with youtube_url: seconds into the video, a number from 0")
    if end <= start:
        raise BadInput("end must come after start")
    if end - start > MAX_VIDEO_S:
        raise BadInput(f"end - start must be at most {MAX_VIDEO_S:g} seconds")
    if end - start < 1:
        raise BadInput("end - start must be at least 1 second")
    out.update(kind="youtube", youtube={"id": vid, "start": float(start), "end": float(end)})
    return out


def learn_spec(req, job_dir):
    """What learn_motion.py reads; the uploaded video goes to the job's folder (and is deleted by the script)."""
    spec = {"out": os.path.join(job_dir, "clip.json"), "model": POSE_MODEL, "max_seconds": MAX_VIDEO_S, "fps": req["fps"],
            "kind": req["kind"], "engine": req.get("engine", "mediapipe")}
    if spec["engine"] == "rtmw-motionbert":
        spec["pose3d"] = {"python": POSE3D_PYTHON, "models": POSE3D_MODELS}
    if req["kind"] == "video":
        path = os.path.join(job_dir, "video.upload")
        with open(path, "wb") as f:
            f.write(req["video"])
        spec["video"] = path
    else:
        spec["youtube"] = req["youtube"]
        spec["dir"] = job_dir
    return spec


def pose3d_missing():
    """Why the "rtmw-motionbert" engine can't run, or None."""
    need = [POSE3D_PYTHON] + [os.path.join(POSE3D_MODELS, f) for f in ("det.onnx", "rtmw.onnx", "motionbert/best_epoch.bin",
                                                                       "motionbert/lib/model/DSTformer.py")]
    gone = [p for p in need if not os.path.isfile(p)]
    return f"the rtmw-motionbert engine is not installed ({gone[0]}): run deploy/motion.sh --setup-pose3d" if gone else None


def default_engine():
    """The engine a request without one gets: rtmw-motionbert when it is installed, else mediapipe."""
    return "rtmw-motionbert" if pose3d_missing() is None else "mediapipe"


def backend_missing(engine="mediapipe"):
    """Why learning (with this engine) can't run on this Mac, or None. Both engines download and delete the video in
    the motion venv, so it is needed either way."""
    if not os.path.isfile(PYTHON):
        return f"the motion tools are not installed ({PYTHON}): run deploy/motion.sh --setup"
    if engine == "rtmw-motionbert":
        return pose3d_missing()
    if not os.path.isfile(POSE_MODEL):
        return "the pose model is not installed: run deploy/motion.sh --setup"
    return None


def youtube_search(b):
    """{q, limit?} → candidates from YouTube's search (yt-dlp, no download): id, title, channel, duration, url, thumbnail."""
    if not isinstance(b, dict):
        raise BadInput("the body must be a JSON object")
    q = b.get("q")
    if not isinstance(q, str) or not 1 <= len(q.strip()) <= 200:
        raise BadInput("q is required: words to search YouTube for, at most 200 characters")
    limit = b.get("limit", 8)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 20:
        raise BadInput("limit must be a whole number from 1 to 20")
    if not os.path.isfile(YTDLP):
        raise FileNotFoundError(f"yt-dlp is not installed ({YTDLP}): run deploy/motion.sh --setup")
    r = subprocess.run([YTDLP, "--flat-playlist", "-J", "--no-warnings", "--ignore-config", f"ytsearch{limit}:{q.strip()}"],
                       capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise RuntimeError("YouTube's search did not answer: " + ((r.stderr.strip().splitlines() or ["no reason given"])[-1])[:200])
    return parse_search(json.loads(r.stdout or "{}"))


def parse_search(j):
    out = []
    for e in j.get("entries") or []:
        vid = e.get("id")
        if not isinstance(vid, str) or not YT_ID.match(vid):
            continue
        d = e.get("duration")
        out.append({"id": vid, "title": e.get("title"), "channel": e.get("channel") or e.get("uploader"),
                    "duration": round(d) if isinstance(d, (int, float)) else None,
                    "url": f"https://www.youtube.com/watch?v={vid}", "thumbnail": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"})
    return out
