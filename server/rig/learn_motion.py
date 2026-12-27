"""Learn a motion from a video, in the motion venv (deploy/motion.sh --setup): the scene server runs it for
POST /v1/scenes/motions/learn and watches it like a Blender (memory, cancel, stall), so it speaks in MUX lines.

  python learn_motion.py job.json

job.json: {out, model, max_seconds, fps, kind: "video" | "youtube", video?: path, youtube?: {id, start, end}, dir?,
           engine?: "mediapipe" (default) | "rtmw-motionbert", pose3d?: {python, models}}

1. A YouTube segment is downloaded with yt-dlp (the chosen seconds only, at most 720p, no sound) into the job's folder.
2. The engine reads the person's 3D landmarks frame by frame: MediaPipe Pose Landmarker (video_pose.py), or RTMW's 2D
   joints lifted by MotionBERT (video_pose3d.py, in the pose3d venv), which also gives the hips' path by perspective.
3. The video is deleted, at once and on any failure: only the landmarks go on.
4. motion_lib.clip_from_landmarks makes a mux.motion/1 clip; a clip that travels is turned to walk toward -y.
Prints counts only: never a title, an address or anything seen in the video.
"""
import glob, json, math, os, sys

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import motion_lib as ML  # noqa: E402


def say(*a):
    print("MUX", *a, flush=True)


def download(yt, folder):
    """The segment [start, end] of a YouTube video, ≤ 720p, video only → its path."""
    import yt_dlp
    from yt_dlp.utils import download_range_func
    opts = {"format": "bv*[height<=720][ext=mp4]/bv*[height<=720]/b[height<=720]", "outtmpl": os.path.join(folder, "video.%(ext)s"),
            "download_ranges": download_range_func(None, [(yt["start"], yt["end"])]), "force_keyframes_at_cuts": True,
            "noplaylist": True, "quiet": True, "no_warnings": True, "noprogress": True, "ignoreconfig": True,
            "writethumbnail": False, "writesubtitles": False, "writeinfojson": False}
    url = f"https://www.youtube.com/watch?v={yt['id']}"
    # ffmpeg sometimes can't cut the 720p stream (it exits 8 on a refused read): then 480p, as --yt-pick reads it
    last = None
    fmts = (opts["format"], "bv*[height<=480][ext=mp4]/bv*[height<=480]", "bv*[height<=720]/bv*/b")
    for fmt in fmts:
        for p in glob.glob(os.path.join(folder, "video.*")):
            os.remove(p)
        try:
            with yt_dlp.YoutubeDL(dict(opts, format=fmt)) as y:
                y.download([url])
            last = None
            break
        except yt_dlp.utils.DownloadError as e:
            say("download failed at", fmt.split("/")[0], type(e).__name__)
            last = e
    if last is not None:   # yt-dlp's own message names the video: the log keeps counts only
        raise RuntimeError(f"the YouTube segment could not be downloaded ({len(fmts)} formats tried)")
    got = [p for p in glob.glob(os.path.join(folder, "video.*")) if not p.endswith((".part", ".ytdl"))]
    if not got:
        raise RuntimeError("yt-dlp gave no video for that segment")
    return got[0]


def pose3d_landmarks(job, video, lm_path):
    """video_pose3d.py in the pose3d venv (torch and onnxruntime live there, not here); its MUX lines pass through."""
    import subprocess
    p3 = job["pose3d"]
    cmd = [p3["python"], "-I", os.path.join(here, "video_pose3d.py"), video, lm_path, p3["models"], "--max-seconds", str(job["max_seconds"])]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env={**os.environ, "PYTHONNOUSERSITE": "1"})
    for line in proc.stdout:
        if line.startswith("MUX ") or "Error" in line:
            print(line.rstrip(), flush=True)
    return proc.wait()


def main(path):
    job = json.load(open(path))
    video = job.get("video")
    try:
        if job["kind"] == "youtube":
            say("stage download")
            video = download(job["youtube"], job["dir"])
        say("stage landmarks")
        lm_path = os.path.join(os.path.dirname(job["out"]), "landmarks.json")
        if job.get("engine") == "rtmw-motionbert":
            rc = pose3d_landmarks(job, video, lm_path)
        else:
            import video_pose
            rc = video_pose.main([video, lm_path, job["model"], "--max-seconds", str(job["max_seconds"])])
        if rc not in (0, 4):
            raise RuntimeError("the video could not be read")
    finally:
        # only movement is kept: the video goes now, whatever happened
        for p in [video] + glob.glob(os.path.join(job.get("dir") or os.path.dirname(job["out"]), "video.*")):
            if p and os.path.exists(p):
                os.unlink(p)
        say("video deleted")
    lm = json.load(open(lm_path))
    os.unlink(lm_path)
    say("stage clip", lm["found"], "of", len(lm["frames"]), "frames with a person")
    try:
        c = ML.clip_from_landmarks(lm["frames"], lm["fps"], fps=job["fps"])
    except ML.BadInput as e:
        say("error", str(e))
        print(f"ValueError: {e}", flush=True)
        return 2
    root = None
    if lm.get("root"):                     # rtmw-motionbert: the hips' path by perspective, when it holds up
        import pose3d_lib as P3
        root = P3.choose_root(lm)
        if root == "perspective":
            P3.apply_root(c, lm["root"], lm["fps"])
        elif root == "steps":
            P3.apply_steps(c, lm["step_speed"])
        if lm.get("curl"):
            P3.apply_curl(c, lm["curl"], lm["fps"])
    hp = c["hips"]
    travel = math.hypot(hp[-1][0] - hp[0][0], hp[-1][1] - hp[0][1])
    if travel > 0.5:
        c = ML.turn(c, -ML.heading(c))
    stats = {"frames": c["frames"], "fps": c["fps"], "found": lm["found"], "of": len(lm["frames"]), "metres": round(travel, 2),
             "engine": lm.get("engine", "mediapipe")}
    if root:
        stats.update(root=root, focal=lm.get("focal_how"), steps=lm.get("steps"))
    if lm.get("cut"):      # source frames cut at the start and the end (a far or unclear walker)
        stats["cut"] = lm["cut"]
    if lm.get("steps_how"):  # stances found by each reading (the lift, finer, the picture, which foot is ahead)
        stats["stances"] = lm["steps_how"]
    if lm.get("legs_held"):
        stats["legs"] = lm["legs_held"]
    out = ML.pack(c)
    ML.check_clip(out)
    json.dump(out, open(job["out"], "w"), separators=(",", ":"))
    say("stats", json.dumps(stats))
    say("done")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
