#!/usr/bin/env python3
"""
mux's LoRA trainer (docs/lora-training.md), started by server/src/lora-training.ts in a process group of its own:

    train_lora.py --config <job>/job.json --dir <job> --faces <insightface root holding models/buffalo_l>

1. The faces: every picture's faces found and their age estimated (InsightFace buffalo_l: SCRFD + genderage, onnxruntime
   on the CPU). A face under `min_age` (21: 18 with a margin for the model's error) fails the job as `minor_suspected`
   before anything is trained; a person subject with faces in fewer than half the pictures fails as `faces_missing`.
2. The training: mflux 0.24.0's own trainer (TrainingRunner) on FLUX.2 klein 4B, LoRA layers on every attention and MLP
   projection of the 5 double and 20 single blocks, with the step, loss and sample pictures reported as they come.
3. The file: the LoRA in mflux's names (transformer.<module>.lora_A/B.weight), which mux's library reads as flux2.

Progress goes to <job>/progress.jsonl, one JSON object a line: {"t":"stage"}, {"t":"checked"}, {"t":"step"},
{"t":"sample"}, {"t":"fail"}, {"t":"done"}. Nothing of a picture, caption or prompt is printed: the log holds counts,
steps, loss and timings.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
import traceback
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--config", required=True)
ap.add_argument("--dir", required=True)
ap.add_argument("--faces", required=True)
ap.add_argument("--check-only", action="store_true", help="the face check alone (deploy/lora-training.sh --test)")
args = ap.parse_args()

JOB = Path(args.dir)
CFG = json.loads(Path(args.config).read_text())
DATA = JOB / "data"
SAMPLES = JOB / "samples"
OUT = JOB / "out"
PROGRESS = JOB / "progress.jsonl"


def out(**o):
    with open(PROGRESS, "a") as f:
        f.write(json.dumps(o) + "\n")


def fail(kind: str, message: str):
    out(t="fail", type=kind, message=message[:300])
    print(f"failed: {kind}", flush=True)
    sys.exit(0)


def pictures() -> list[Path]:
    return sorted(p for p in DATA.iterdir() if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp") and p.stem.isdigit())


# ── 1. Faces and ages ─────────────────────────────────────────────────────────────────────────────────────────────

def check_faces():
    out(t="stage", stage="checking")
    import numpy as np
    from PIL import Image, ImageOps
    from insightface.app import FaceAnalysis

    root = Path(args.faces)
    if not (root / "models" / "buffalo_l" / "genderage.onnx").exists():
        fail("trainer_unavailable", "the face models are not on this Mac (./deploy/lora-training.sh --setup)")
    app = FaceAnalysis(name="buffalo_l", root=str(root), allowed_modules=["detection", "genderage"], providers=["CPUExecutionProvider"])
    app.prepare(ctx_id=-1, det_size=(640, 640))
    min_age = float(CFG.get("min_age", 21))
    with_face = 0
    pics = pictures()
    youngest = None
    for i, p in enumerate(pics):
        im = ImageOps.exif_transpose(Image.open(p)).convert("RGB")
        im.thumbnail((1280, 1280))
        bgr = np.asarray(im)[:, :, ::-1].copy()
        faces = [f for f in app.get(bgr) if float(f.det_score) >= 0.5]
        if faces:
            with_face += 1
        for f in faces:
            age = float(f.age)
            youngest = age if youngest is None else min(youngest, age)
            if age < min_age:
                fail("minor_suspected", f"image {int(p.stem)}: a face estimated at {age:.0f}, under {min_age:.0f} (18 with a margin); nothing was trained")
        out(t="check", i=i + 1, n=len(pics))
    if CFG.get("person", True) and with_face * 2 < len(pics):
        fail("faces_missing", f"a face in {with_face} of {len(pics)} pictures; a character LoRA needs one in at least half")
    print(f"faces: {with_face} of {len(pics)} pictures, youngest estimate {youngest if youngest is None else round(youngest)}", flush=True)
    out(t="checked", with_face=with_face, pictures=len(pics))


# ── 2. Training with mflux ────────────────────────────────────────────────────────────────────────────────────────

def lora_targets(rank: int) -> list[dict]:
    d = {"start": 0, "end": 5}
    s = {"start": 0, "end": 20}
    t = []
    for m in ["attn.to_q", "attn.to_k", "attn.to_v", "attn.to_out", "attn.add_q_proj", "attn.add_k_proj", "attn.add_v_proj", "attn.to_add_out",
              "ff.linear_in", "ff.linear_out", "ff_context.linear_in", "ff_context.linear_out"]:
        t.append({"module_path": f"transformer_blocks.{{block}}.{m}", "blocks": d, "rank": rank, "alpha": rank})
    for m in ["attn.to_qkv_mlp_proj", "attn.to_out"]:
        t.append({"module_path": f"single_transformer_blocks.{{block}}.{m}", "blocks": s, "rank": rank, "alpha": rank})
    return t


def train():
    import mlx.core as mx
    from PIL import Image
    from mflux.models.common.training.runner import TrainingRunner
    from mflux.models.common.training.trainer import TrainingTrainer
    from mflux.models.common.training.statistics.statistics import Statistics

    pics = pictures()
    n = len(pics)
    want = int(CFG["steps"])
    epochs = max(1, math.ceil(want / n))
    total = epochs * n
    every = int(CFG["sample_every"])
    # mflux's monitoring needs at least one data/preview*.txt: without prompts of the caller's, the trigger alone
    prompts = list(CFG.get("sample_prompts") or []) or [f"{CFG['trigger']}, a photograph"]
    for i, p in enumerate(prompts):
        (DATA / f"preview_{i}.txt").write_text(p)
    OUT.mkdir(exist_ok=True)
    SAMPLES.mkdir(exist_ok=True)
    res = int(CFG["resolution"])
    conf = {
        "model": CFG["mflux_model"],
        "model_path": CFG["model_path"],
        "data": str(DATA),
        "seed": 42,
        "steps": 20,                  # the noise schedule's grid the timesteps are drawn from (sampling uses 4)
        "guidance": 1.0,
        "quantize": None,
        "max_resolution": res,
        "low_ram": False,
        "cache_limit_gb": 8,
        "gradient_checkpointing": True,
        "training_loop": {"num_epochs": epochs, "batch_size": 1, "timestep_type": "sigmoid"},
        "optimizer": {"name": "AdamW", "learning_rate": float(CFG["learning_rate"]), "lr_schedule": "cosine", "lr_warmup_steps": min(50, total // 10), "lr_total_steps": total, "max_grad_norm": 1.0},
        "checkpoint": {"save_frequency": total + 1, "output_path": str(OUT / "mflux")},
        "monitoring": {"preview_width": res if res <= 768 else 768, "preview_height": res if res <= 768 else 768, "plot_frequency": total + 1, "generate_image_frequency": every},
        "lora_layers": {"targets": lora_targets(int(CFG["rank"]))},
    }
    conf_path = JOB / "mflux-train.json"
    conf_path.write_text(json.dumps(conf, indent=1))

    t0 = time.time()
    state = {"step": 0}

    orig_append = Statistics.append_values

    def append_values(self, step: int, loss: float):
        orig_append(self, step, loss)
        state["step"] = step
        if step == 1:
            out(t="stage", stage="training")
        if step % 10 == 0 or step == total:
            out(t="step", step=step, steps=total, loss=float(loss), s=round(time.time() - t0, 1))
        if step % 50 == 0:
            print(f"step {step}/{total} loss {loss:.4f} {((time.time() - t0) / max(step, 1)):.2f} s/step", flush=True)

    Statistics.append_values = append_values

    def previews(adapter, training_spec, training_state):
        step = training_state.iterator.num_iterations
        if step == 0:
            return   # no picture before training; the first sample comes at `sample_every`
        mx.clear_cache()
        for i, prompt in enumerate(prompts[:4]):
            img = adapter.generate_preview_image(seed=7 + i, prompt=prompt, width=training_spec.monitoring.preview_width,
                                                 height=training_spec.monitoring.preview_height, steps=4)
            name = f"s{step:06d}-{i}.jpg"
            pil = img if isinstance(img, Image.Image) else Image.fromarray(img)
            pil.convert("RGB").save(SAMPLES / name, quality=88)
            out(t="sample", step=step, index=i, file=name)
        mx.clear_cache()

    TrainingTrainer._generate_previews_with_optimizer_offload = staticmethod(previews)

    print(f"training: {n} pictures, {epochs} epochs = {total} steps, rank {CFG['rank']}, {res} px", flush=True)
    out(t="stage", stage="loading")
    adapter, spec = TrainingRunner.train(config_path=str(conf_path), resume_path=None)
    # the final samples, then the file
    class S:  # the iterator's step as previews() reads it
        class iterator:
            num_iterations = total
    if state["step"] % every:
        previews(adapter, spec, S)
    lora = OUT / "lora.safetensors"
    adapter.save_lora_adapter(path=lora, training_spec=spec)
    print(f"done: {total} steps in {time.time() - t0:.0f} s, {lora.stat().st_size / 1e6:.0f} MB, peak {mx.get_peak_memory() / 1e9:.1f} GB", flush=True)
    out(t="done", lora=str(lora), seconds=round(time.time() - t0), peak_gb=round(mx.get_peak_memory() / 1e9, 1))


try:
    check_faces()
    if args.check_only:
        sys.exit(0)
    train()
except SystemExit:
    raise
except Exception as e:  # the error's type and its first line, never data
    traceback.print_exc()
    msg = f"{type(e).__name__}: {str(e).splitlines()[0] if str(e) else ''}"
    kind = "training_failed"
    if "memory" in msg.lower() or "Insufficient" in msg:
        kind = "training_failed"
    fail(kind, msg)
