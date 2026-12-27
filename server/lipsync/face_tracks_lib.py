"""Speech → ARKit face tracks, shared parts (a lip-sync test on mux, docs/lipsync.md). numpy only.

An engine (a2f_onnx.py, visemes.py, lam_a2e.py) gives a weight array [frames, 52] at 30 fps in arkit52.txt's order.
This module adds what speech alone doesn't (blinks, a small head motion, glances), turns it into a Performer take
(docs/performer-render.md: {fps, seconds, tracks: {control: [[t, value, ease?], ...]}}), and measures how well a mouth
follows the voice: the lag between the audio's loudness and the mouth's opening, by cross-correlation.
"""
import json, math, os

import numpy as np

here = os.path.dirname(os.path.abspath(__file__))
ARKIT = tuple(open(os.path.join(here, "..", "rig", "arkit52.txt")).read().split())
IDX = {n: i for i, n in enumerate(ARKIT)}
FPS = 30
MOUTH_OPEN = ("jawOpen", "mouthLowerDownLeft", "mouthLowerDownRight", "mouthUpperUpLeft", "mouthUpperUpRight",
              "mouthFunnel")


def by_name(names, weights):
    """An engine's own order (`names`, any case) → [frames, 52] in arkit52.txt's order; names not in ARKit dropped."""
    out = np.zeros((weights.shape[0], len(ARKIT)), np.float32)
    low = {n.lower(): i for i, n in enumerate(ARKIT)}
    for j, n in enumerate(names):
        i = low.get(str(n).lower())
        if i is not None:
            out[:, i] = weights[:, j]
    return out


def envelope(audio, sr, fps=FPS):
    """RMS loudness per video frame (frame i covers [i/fps, (i+1)/fps)), as dB above the clip's floor, 0..1."""
    hop = sr / fps
    n = int(math.ceil(len(audio) / hop))
    rms = np.zeros(n, np.float32)
    for i in range(n):
        seg = audio[int(i * hop):int((i + 1) * hop)]
        rms[i] = math.sqrt(float(np.mean(seg.astype(np.float64) ** 2))) if len(seg) else 0.0
    db = 20 * np.log10(rms + 1e-6)
    floor, top = np.percentile(db, 10), np.percentile(db, 99)
    return np.clip((db - floor) / max(1e-3, top - floor), 0, 1)


def speech_envelope(audio, sr, fps=FPS):
    """The voice's amplitude per video frame: RMS of the 300–4000 Hz band (where the mouth shapes the sound), linear,
    scaled to 0..1 by its 99th percentile. Mouth opening follows this envelope (Chandrasekaran et al. 2009)."""
    from scipy.signal import butter, sosfiltfilt
    b = sosfiltfilt(butter(4, [300, 4000], btype="band", fs=sr, output="sos"), audio.astype(np.float64))
    hop = sr / fps
    n = int(math.ceil(len(audio) / hop))
    e = np.array([math.sqrt(float(np.mean(b[int(i * hop):int((i + 1) * hop)] ** 2))) if int(i * hop) < len(b) else 0.0
                  for i in range(n)])
    return np.clip(e / (np.percentile(e, 99) + 1e-9), 0, 1).astype(np.float32)


def mouth_open(w):
    """How open the mouth is per frame from ARKit weights: the jaw, plus the lips parting a little."""
    return (w[:, IDX["jawOpen"]] + 0.3 * (w[:, IDX["mouthLowerDownLeft"]] + w[:, IDX["mouthLowerDownRight"]]) / 2
            + 0.15 * (w[:, IDX["mouthUpperUpLeft"]] + w[:, IDX["mouthUpperUpRight"]]) / 2)


def lag(audio_env, mouth, fps=FPS, max_ms=300):
    """The lag (ms) of `mouth` behind `audio_env` where their correlation (Pearson, over the frames both cover) is
    highest, refined between frames by a parabola, and that correlation. Positive: the mouth comes after the sound;
    a real mouth leads its sound by 0–2 frames (it forms the shape first), so about −30..0 ms is natural."""
    a = np.asarray(audio_env, np.float64)
    m = np.asarray(mouth, np.float64)
    n = min(len(a), len(m))
    a, m = a[:n], m[:n]
    k = int(round(max_ms / 1000 * fps))

    def corr(d):
        x, y = (a[:n - d], m[d:]) if d >= 0 else (a[-d:], m[:n + d])
        if len(x) < 10 or x.std() < 1e-9 or y.std() < 1e-9:
            return -2.0
        return float(np.corrcoef(x, y)[0, 1])

    cs = {d: corr(d) for d in range(-k, k + 1)}
    d = max(cs, key=cs.get)
    frac = 0.0
    if -k < d < k:
        c0, c1, c2 = cs[d - 1], cs[d], cs[d + 1]
        den = c0 - 2 * c1 + c2
        frac = max(-0.5, min(0.5, 0.5 * (c0 - c2) / den)) if abs(den) > 1e-9 else 0.0
    return round((d + frac) * 1000 / fps, 1), round(cs[d], 3)


def blinks(n, fps=FPS, seed=7, every=(2.4, 5.0)):
    """A blink track [n]: a 0.05 s close, 0.04 s held, a 0.12 s open, every 2.4–5 s (seeded), the first after 0.6–1.6 s."""
    rng = np.random.default_rng(seed)
    out = np.zeros(n, np.float32)
    t = rng.uniform(0.6, 1.6)
    while t < n / fps:
        for i in range(n):
            u = i / fps - t
            v = u / 0.05 if 0 <= u < 0.05 else 1.0 if 0.05 <= u < 0.09 else 1 - (u - 0.09) / 0.12 if 0.09 <= u < 0.21 else 0
            out[i] = max(out[i], v)
        t += rng.uniform(*every)
    return out


def head_motion(env, fps=FPS, seed=11):
    """A small, living head motion [n, 3] (yaw, pitch, roll in degrees): incommensurate slow sines (no loop the eye
    catches), plus a nod (chin down 2–3°) on the stronger syllables, from the loudness's rises."""
    rng = np.random.default_rng(seed)
    n = len(env)
    t = np.arange(n) / fps
    ph = rng.uniform(0, 2 * np.pi, 6)
    yaw = 2.2 * np.sin(2 * np.pi * 0.13 * t + ph[0]) + 1.0 * np.sin(2 * np.pi * 0.31 * t + ph[1])
    pitch = 1.2 * np.sin(2 * np.pi * 0.17 * t + ph[2]) + 0.6 * np.sin(2 * np.pi * 0.41 * t + ph[3])
    roll = 1.4 * np.sin(2 * np.pi * 0.11 * t + ph[4]) + 0.5 * np.sin(2 * np.pi * 0.37 * t + ph[5])
    rise = np.clip(np.diff(np.concatenate([[0], env])), 0, None)
    k = np.exp(-np.arange(0, int(0.5 * fps)) / (0.15 * fps))
    nod = np.convolve(rise, k)[:n]
    nod = nod / (nod.max() + 1e-6)
    pitch = pitch - 2.5 * nod * (env > 0.35)
    return np.stack([yaw, pitch, roll], 1).astype(np.float32)


def glances(n, fps=FPS, seed=5):
    """gaze.x / gaze.y [n, 2]: mostly at the camera, a small glance aside every 1.5–4 s, held 0.3–0.8 s."""
    rng = np.random.default_rng(seed)
    out = np.zeros((n, 2), np.float32)
    t = rng.uniform(1.0, 2.0)
    while t < n / fps:
        hold = rng.uniform(0.3, 0.8)
        g = (rng.uniform(-0.18, 0.18), rng.uniform(-0.08, 0.06))
        a, b = int(t * fps), min(n, int((t + hold) * fps))
        out[a:b] = g
        t += hold + rng.uniform(1.5, 4.0)
    return out


def finish(weights, env, fps=FPS, add_blinks=True, seed=7):
    """An engine's weights → weights + blinks (unless it blinks itself) + head + gaze; returns (weights, head, gaze)."""
    w = np.clip(np.asarray(weights, np.float32), 0, 1).copy()
    n = len(w)
    if add_blinks:
        b = blinks(n, fps, seed)
        for s in ("eyeBlinkLeft", "eyeBlinkRight"):
            w[:, IDX[s]] = np.maximum(w[:, IDX[s]], b)
    return w, head_motion(env[:n] if len(env) >= n else np.pad(env, (0, n - len(env))), fps, seed + 4), glances(n, fps, seed - 2)


def to_take(weights, head, gaze, seconds, fps=FPS, every=1, eps=0.004):
    """[frames, 52] + head [frames, 3] + gaze [frames, 2] → take.tracks, linear keys, a key kept where the value
    differs from the straight line between its neighbours by more than `eps` (and every `every`-th frame at least
    at the ends). Tracks that never leave 0 are left out. Times are clipped to the take's seconds."""
    n = min(len(weights), int(round(seconds * fps)) + 1)
    times = np.arange(n) / fps
    tracks = {}

    def thin(v, scale):
        keep = [0]
        for i in range(1, n - 1):
            a, b = keep[-1], i + 1
            if abs(v[i] - (v[a] + (v[b] - v[a]) * (i - a) / (b - a))) > eps * scale or i - keep[-1] >= 30:
                keep.append(i)
        keep.append(n - 1)
        return [[round(float(min(times[i], seconds)), 4), round(float(v[i]), 4)] for i in keep]

    for j, name in enumerate(ARKIT):
        v = weights[:n, j]
        if float(np.max(v)) < 0.01:
            continue
        tracks[name] = thin(np.clip(v, 0, 1), 1.0)
    for j, name in enumerate(("head.yaw", "head.pitch", "head.roll")):
        tracks[name] = thin(np.clip(head[:n, j], -45, 45), 20.0)
    for j, name in enumerate(("gaze.x", "gaze.y")):
        tracks[name] = thin(np.clip(gaze[:n, j], -1, 1), 1.0)
    return tracks


def save_weights(path, weights, fps=FPS, engine="", extra=None):
    json.dump({"format": "mux.face-tracks/1", "engine": engine, "fps": fps, "names": list(ARKIT),
               "frames": np.round(np.asarray(weights, np.float64), 4).tolist(), **(extra or {})}, open(path, "w"))


def load_weights(path):
    j = json.load(open(path))
    return np.asarray(j["frames"], np.float32), j


def read_audio(path, sr=16000):
    """Any audio file → mono float32 at `sr`, through ffmpeg (no Python decoder needed)."""
    import subprocess
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.float32).copy()
