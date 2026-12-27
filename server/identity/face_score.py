#!/usr/bin/env python3
"""
Face identity score (docs/consistency.md): how close a picture's face is to a character's reference face, as the
cosine similarity of ArcFace embeddings (InsightFace buffalo_l: SCRFD-10G detector, ArcFace R50 trained on WebFace600K,
genderage; onnxruntime on the CPU). 1 is the same embedding; two photos of one real person usually score 0.5–0.8,
two different people under 0.3.

    face_score.py --models <root holding models/buffalo_l> --ref ref1.jpg [--ref ref2.jpg …] img1 img2 …
        → one JSON object a line: {"file", "faces", "score", "age", "box"}   (score null: no face)

With several references the reference embedding is their normalised mean. In a picture with more than one face the
best-matching face counts (a reflection in glass, a second person). Licence: InsightFace's code is MIT; its buffalo_l
models are for non-commercial research only, which the owner's rule allows (we are research, not commercial).
"""
from __future__ import annotations

import argparse
import json
import sys

import numpy as np
from PIL import Image, ImageOps


def load_app(root: str):
    from insightface.app import FaceAnalysis
    app = FaceAnalysis(name="buffalo_l", root=root, allowed_modules=["detection", "recognition", "genderage"], providers=["CPUExecutionProvider"])
    app.prepare(ctx_id=-1, det_size=(640, 640))
    return app


def faces_of(app, path: str, max_side: int = 1600):
    im = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    im.thumbnail((max_side, max_side))
    bgr = np.asarray(im)[:, :, ::-1].copy()
    return [f for f in app.get(bgr) if float(f.det_score) >= 0.5]


def unit(v):
    v = np.asarray(v, dtype=np.float32)
    return v / (np.linalg.norm(v) + 1e-9)


def reference(app, paths: list[str]):
    embs = []
    for p in paths:
        fs = faces_of(app, p)
        if not fs:
            raise SystemExit(f"no face in the reference {p}")
        big = max(fs, key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]))
        embs.append(unit(big.normed_embedding))
    return unit(np.mean(embs, axis=0))


def score(app, ref, path: str) -> dict:
    fs = faces_of(app, path)
    if not fs:
        return {"file": path, "faces": 0, "score": None, "age": None, "box": None}
    best = max(fs, key=lambda f: float(np.dot(unit(f.normed_embedding), ref)))
    return {"file": path, "faces": len(fs), "score": round(float(np.dot(unit(best.normed_embedding), ref)), 4),
            "age": round(float(best.age), 1), "box": [int(x) for x in best.bbox]}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", required=True)
    ap.add_argument("--ref", action="append", required=True)
    ap.add_argument("images", nargs="+")
    a = ap.parse_args()
    app = load_app(a.models)
    ref = reference(app, a.ref)
    for p in a.images:
        try:
            print(json.dumps(score(app, ref, p)), flush=True)
        except Exception as e:  # one unreadable picture never stops the rest
            print(json.dumps({"file": p, "faces": 0, "score": None, "error": type(e).__name__}), flush=True)
    sys.exit(0)
