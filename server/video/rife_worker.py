"""Frame interpolation for mux's video-interpolate route: RIFE 4.25 in MLX (xocialize/rife-mlx, MIT; the weights
mlx-community/RIFE-4.25, MIT, converted from hzwer's Practical-RIFE 4.25). Run by interpolate_server.py as a child, one
per job:

  python rife_worker.py IN.mp4 OUT.mp4 --src-fps 24 --fps 60 --frames N --size WxH [--scale 1.0] [--weights DIR]

Each output frame k sits at time k / fps; it is the source frame there when one falls on it, else RIFE's frame at that
fraction between the two source frames around it (interpolate_pair with an arbitrary timestep), so 24 → 60 fps (2.5x)
is as even as 24 → 48 (2x). Frames go in and out as raw RGB through ffmpeg; no sound (the server puts the source's
back) and no label (the server burns it into every frame). Progress: "k/total [" lines, as tqdm prints them.
"""
import argparse, math, subprocess, sys


def plan(n, src_fps, fps):
    """[(i, t)] for every output frame: source frame i, and the fraction t (0 ≤ t < 1) of the way to frame i + 1."""
    if n < 1:
        return []
    count = int(math.floor((n - 1) * fps / src_fps + 1e-9)) + 1
    out = []
    for k in range(count):
        p = k * src_fps / fps
        i = int(math.floor(p + 1e-9))
        t = p - i
        if t < 1e-6 or i >= n - 1:
            out.append((min(i, n - 1), 0.0))
        else:
            out.append((i, t))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input")
    ap.add_argument("output")
    ap.add_argument("--src-fps", type=float, required=True)
    ap.add_argument("--fps", type=float, required=True)
    ap.add_argument("--frames", type=int, required=True)
    ap.add_argument("--size", required=True)
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("--weights", default=None)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args()
    import numpy as np
    from rife_mlx.pipeline_mlx import interpolate_pair
    from rife_mlx.utils.weights import build_model

    w, h = (int(x) for x in a.size.split("x"))
    model = build_model("4.25", weights_dir=a.weights)
    raw = subprocess.run([a.ffmpeg, "-v", "error", "-i", a.input, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
    frames = np.frombuffer(raw, np.uint8)
    n = min(a.frames, frames.size // (w * h * 3))
    frames = frames[: n * w * h * 3].reshape(n, h, w, 3)
    steps = plan(n, a.src_fps, a.fps)
    enc = subprocess.Popen([a.ffmpeg, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", f"{a.fps:g}",
                            "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "14", a.output], stdin=subprocess.PIPE)
    for k, (i, t) in enumerate(steps):
        frame = frames[i] if t == 0.0 else interpolate_pair(model, frames[i], frames[i + 1], t, a.scale)
        enc.stdin.write(np.ascontiguousarray(frame, dtype=np.uint8).tobytes())
        if k % 4 == 0 or k == len(steps) - 1:
            print(f"\r{k + 1}/{len(steps)} [", end="", flush=True)
    enc.stdin.close()
    sys.exit(enc.wait())


if __name__ == "__main__":
    main()
