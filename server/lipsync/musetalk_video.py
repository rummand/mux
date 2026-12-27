"""MuseTalk 1.5 on MLX over a finished clip: the lower face of every frame regenerated from a speech file and pasted
back, the rest of each frame (and the AI label burned into it) left as it was.

The same model and MLX port as Bloom's face (server/realtime/face_server.py, docs/face.md: TMElyralab MuseTalk 1.5,
MIT; xocialize/musetalk-mlx; mlx-community/MuseTalk-1.5-q8), here frame by frame over a moving clip: the face is
found in each frame (OpenCV's Haar cascade, Apache-2.0; boxes smoothed over 7 frames), each frame's own masked and
reference latents are made, and the clip is played forward and back when the speech is longer than it (as MuseTalk's
own inference does). Run with the face venv: ~/.mux/face-venv/bin/python -I musetalk_video.py …
"""

import argparse
import os
import subprocess
import time

import numpy as np

SR = 16000


def read_audio(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
                         check=True, capture_output=True).stdout
    return np.frombuffer(raw, np.float32).copy()


def read_frames(path):
    import cv2

    cap = cv2.VideoCapture(path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    frames = []
    while True:
        ok, f = cap.read()
        if not ok:
            break
        frames.append(f)
    return frames, fps


def boxes_of(frames):
    """A face box per frame, grown below the chin and squared as MuseTalk's crop expects; missing frames take the
    nearest found one; a running median over 7 frames keeps the crop from shaking."""
    import cv2

    casc = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    raw = []
    for f in frames:
        g = cv2.equalizeHist(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY))
        faces = casc.detectMultiScale(g, 1.08, 5, minSize=(48, 48))
        if len(faces):
            x, y, w, h = max(faces, key=lambda b: b[2] * b[3])
            raw.append((x + w / 2, y + h * 0.6, w * 1.1))
        else:
            raw.append(None)
    found = [i for i, b in enumerate(raw) if b is not None]
    if not found:
        raise SystemExit("no face found in the clip")
    filled = [raw[min(found, key=lambda j: abs(j - i))] for i in range(len(raw))]
    arr = np.array(filled, float)
    sm = np.array([np.median(arr[max(0, i - 3): i + 4], axis=0) for i in range(len(arr))])
    H, W = frames[0].shape[:2]
    out = []
    for cx, cy, s in sm:
        half = s / 2
        x1, y1 = int(max(0, cx - half)), int(max(0, cy - half - 0.05 * s))
        x2, y2 = int(min(W, cx + half)), int(min(H, cy + half + 0.05 * s))
        out.append((x1, y1, x2, y2))
    return out, len(found)


def mask_for(w, h):
    import cv2

    m = np.zeros((h, w), np.float32)
    cv2.ellipse(m, (w // 2, int(h * 0.74)), (int(w * 0.36), int(h * 0.27)), 0, 0, 360, 1.0, -1)
    k = max(3, (w // 10) | 1)
    return cv2.GaussianBlur(m, (k, k), 0)[..., None]


def main():
    import cv2
    import mlx.core as mx
    from musetalk_mlx.pipeline_mlx import MuseTalkPipeline
    from musetalk_mlx.whisper.audio2feature import get_whisper_chunk
    from musetalk_mlx.whisper.log_mel import log_mel_spectrogram

    ap = argparse.ArgumentParser()
    ap.add_argument("--weights", required=True)
    ap.add_argument("--video", required=True)
    ap.add_argument("--audio", required=True)
    ap.add_argument("--out", required=True, help="an mp4 without sound (the caller muxes the line in)")
    ap.add_argument("--batch", type=int, default=8)
    a = ap.parse_args()

    t0 = time.time()
    mx.set_default_device(mx.gpu)
    pipe = MuseTalkPipeline.from_pretrained_mlx(a.weights)
    load_s = time.time() - t0

    frames, fps = read_frames(a.video)
    audio = read_audio(a.audio)
    n = int(round(len(audio) / SR * fps))
    loop = frames + frames[::-1][1:-1] if len(frames) > 2 else frames
    seq = [loop[i % len(loop)] for i in range(n)]
    boxes, found = boxes_of(seq)

    t1 = time.time()
    mel = log_mel_spectrogram(mx.array(audio))
    feats = pipe.whisper_encoder(mel)
    chunks = get_whisper_chunk(feats, len(audio), fps=int(round(fps)))
    dtype = getattr(pipe, "_dtype", mx.float16)
    H, W = seq[0].shape[:2]
    vw = cv2.VideoWriter(a.out + ".raw.mp4", cv2.VideoWriter_fourcc(*"mp4v"), fps, (W, H))
    for s in range(0, n, a.batch):
        ids = list(range(s, min(n, s + a.batch)))
        lats = []
        for i in ids:
            x1, y1, x2, y2 = boxes[i]
            crop = cv2.resize(seq[i][y1:y2, x1:x2], (256, 256), interpolation=cv2.INTER_LANCZOS4)
            lats.append(pipe.get_latents_for_unet(crop))
        lat = mx.concatenate(lats, axis=0)
        aud = chunks[mx.array([min(i, chunks.shape[0] - 1) for i in ids])]
        faces = pipe.generate_faces(lat.astype(dtype), aud.astype(dtype))
        for k, i in enumerate(ids):
            x1, y1, x2, y2 = boxes[i]
            img = seq[i].astype(np.float32)
            region = cv2.resize(np.asarray(faces[k]), (x2 - x1, y2 - y1), interpolation=cv2.INTER_LINEAR).astype(np.float32)
            m = mask_for(x2 - x1, y2 - y1)
            img[y1:y2, x1:x2] = img[y1:y2, x1:x2] * (1 - m) + region * m
            vw.write(np.clip(img, 0, 255).astype(np.uint8))
    vw.release()
    run_s = time.time() - t1
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", a.out + ".raw.mp4", "-c:v", "libx264", "-crf", "18",
                    "-pix_fmt", "yuv420p", a.out], check=True)
    os.remove(a.out + ".raw.mp4")
    try:
        peak = mx.get_peak_memory() / 1e9
    except AttributeError:
        peak = mx.metal.get_peak_memory() / 1e9
    print(f"MT done: {n} frames at {fps:.0f} fps ({len(audio) / SR:.2f} s of speech), face found in {found}/{n}; "
          f"load {load_s:.1f} s, lip-sync {run_s:.1f} s ({run_s / (len(audio) / SR):.2f}× real time), "
          f"MLX peak {peak:.2f} GB")


if __name__ == "__main__":
    main()
