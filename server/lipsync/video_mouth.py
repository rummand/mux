"""How open the mouth is in each frame of a video, and how far it lags the audio (the lip-sync test, docs/lipsync.md).

The face per frame from insightface's buffalo_l (SCRFD detector + 2d106 landmarks, onnxruntime on the CPU; the
models are for non-commercial research, which mux's rule allows). The mouth's opening is the height of the 20 mouth
landmarks (52–71) over the distance between the eyes, so it doesn't change with the face's size in the frame. The lag
is face_tracks_lib.lag of that signal against the voice's 300–4000 Hz envelope at the video's own frame rate.

    python video_mouth.py --video clip.mp4 --audio line.wav [--models DIR] [--json out.json]
"""
import argparse, json, os, sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import face_tracks_lib as F


def mouth_signal(video, models_root):
    import cv2
    from insightface.app import FaceAnalysis
    app = FaceAnalysis(allowed_modules=["detection", "landmark_2d_106"], root=models_root, providers=["CPUExecutionProvider"])
    app.prepare(ctx_id=-1, det_size=(640, 640))
    cap = cv2.VideoCapture(video)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    sig, found = [], 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        faces = app.get(frame)
        if not faces:
            sig.append(np.nan)
            continue
        f = max(faces, key=lambda x: (x.bbox[2] - x.bbox[0]) * (x.bbox[3] - x.bbox[1]))
        lm = f.landmark_2d_106
        eyes = np.linalg.norm(f.kps[0] - f.kps[1]) if getattr(f, "kps", None) is not None else (f.bbox[2] - f.bbox[0]) / 2.5
        mouth = lm[52:72]
        sig.append(float((mouth[:, 1].max() - mouth[:, 1].min()) / max(1e-6, eyes)))
        found += 1
    s = np.array(sig, np.float64)
    if np.isnan(s).any() and found:
        idx = np.arange(len(s))
        s[np.isnan(s)] = np.interp(idx[np.isnan(s)], idx[~np.isnan(s)], s[~np.isnan(s)])
    return s, fps, found


def measure(video, audio_path, models_root):
    s, fps, found = mouth_signal(video, models_root)
    audio = F.read_audio(audio_path)
    env = F.speech_envelope(audio, 16000, fps)
    if found < 10:
        lag_ms, corr = None, None
        s = np.zeros(len(s))
    else:
        lag_ms, corr = F.lag(env, s, fps)
    return {"video": os.path.basename(video), "fps": round(fps, 3), "frames": len(s), "face_frames": found,
            "lag_ms": lag_ms, "corr": corr, "mouth": np.round(s, 4).tolist(), "env": np.round(env, 4).tolist()}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", required=True)
    ap.add_argument("--audio", required=True)
    ap.add_argument("--models", default=os.path.expanduser("~/.insightface"))
    ap.add_argument("--json")
    a = ap.parse_args()
    r = measure(a.video, a.audio, a.models)
    print(f"MOUTH {r['video']}: {r['face_frames']}/{r['frames']} frames with a face, lag {r['lag_ms']} ms, corr {r['corr']}")
    if a.json:
        json.dump(r, open(a.json, "w"))
