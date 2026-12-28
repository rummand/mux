#!/usr/bin/env python3
"""
mux's LoRA trainer (docs/lora-training.md), started by server/src/lora-training.ts in a process group of its own:

    train_lora.py --config <job>/job.json --dir <job> --faces <insightface root holding models/buffalo_l>

1. The faces: every picture's faces found and their age estimated (InsightFace buffalo_l: SCRFD + genderage, onnxruntime
   on the CPU). A face under `min_age` (21: 18 with a margin for the model's error) fails the job as `minor_suspected`
   before anything is trained; a person subject with faces in fewer than half the pictures fails as `faces_missing`.
2. The training: mflux 0.24.0's own trainer (TrainingRunner) on FLUX.2 klein (the distilled 4B q4, or the undistilled
   Base 4B / 9B in bf16: `kind: base`), LoRA layers on every attention and MLP projection of the double and single
   blocks, with the step and loss reported as they come. Every `checkpoint_every` steps the LoRA is kept in
   out/ckpt-s<step>.safetensors (mux lists them; a tenant picks one). Every `sample_every` steps, samples with fixed
   seeds: on the Base (`sample_steps`, CFG `sample_guidance`; BFL judges a Base LoRA at ~50 steps, CFG ~4) and on the
   distilled model the LoRA is served on (4 steps, that step's checkpoint loaded as a LoRA).
3. The file: the LoRA in mflux's names (transformer.<module>.lora_A/B.weight), which mux's library reads as flux2
   (klein 4B, 3072 wide) or flux2-9b (klein 9B, 4096 wide).

Progress goes to <job>/progress.jsonl, one JSON object a line: {"t":"stage"}, {"t":"checked"}, {"t":"step"},
{"t":"sample"}, {"t":"checkpoint"}, {"t":"fail"}, {"t":"done"}. Nothing of a picture, caption or prompt is printed: the log holds counts,
steps, loss and timings.
"""
from __future__ import annotations

import argparse
import contextlib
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

def lora_targets(rank: int, model: str) -> list[dict]:
    """Every attention and MLP projection of the double and single blocks: klein 4B has 5 and 20, klein 9B 8 and 24
    (mflux 0.24's flux2-klein(-base)-4b / -9b configs)."""
    nine = "9b" in model.lower()
    d = {"start": 0, "end": 8 if nine else 5}
    s = {"start": 0, "end": 24 if nine else 20}
    t = []
    for m in ["attn.to_q", "attn.to_k", "attn.to_v", "attn.to_out", "attn.add_q_proj", "attn.add_k_proj", "attn.add_v_proj", "attn.to_add_out",
              "ff.linear_in", "ff.linear_out", "ff_context.linear_in", "ff_context.linear_out"]:
        t.append({"module_path": f"transformer_blocks.{{block}}.{m}", "blocks": d, "rank": rank, "alpha": rank})
    for m in ["attn.to_qkv_mlp_proj", "attn.to_out"]:
        t.append({"module_path": f"single_transformer_blocks.{{block}}.{m}", "blocks": s, "rank": rank, "alpha": rank})
    return t


def train():
    import gc
    import shutil
    import mlx.core as mx
    from PIL import Image
    from mflux.models.common.config import ModelConfig
    from mflux.models.common.training.runner import TrainingRunner
    from mflux.models.common.training.trainer import TrainingTrainer
    from mflux.models.common.training.statistics.statistics import Statistics
    from mflux.models.flux2.variants import Flux2Klein

    pics = pictures()
    n = len(pics)
    want = int(CFG["steps"])
    epochs = max(1, math.ceil(want / n))
    total = epochs * n
    base = CFG.get("kind", "distilled") == "base"
    every = int(CFG["sample_every"])
    ckpt_every = int(CFG.get("checkpoint_every") or every)
    sample_steps = int(CFG.get("sample_steps") or (50 if base else 4))
    sample_guidance = float(CFG.get("sample_guidance") or (4.0 if base else 1.0))
    serve = CFG.get("serve") or {"mflux_model": CFG["mflux_model"], "model_path": CFG["model_path"], "steps": 4}
    # mflux's monitoring needs at least one data/preview*.txt: without prompts of the caller's, the trigger alone
    prompts = list(CFG.get("sample_prompts") or []) or [f"{CFG['trigger']}, a photograph"]
    for i, p in enumerate(prompts):
        (DATA / f"preview_{i}.txt").write_text(p)
    OUT.mkdir(exist_ok=True)
    SAMPLES.mkdir(exist_ok=True)
    res = int(CFG["resolution"])
    # samples at the training size up to 1024 (a likeness is judged at 1024; BFL), else 1024; 768 for the old distilled base
    side = min(res, 1024 if base else 768)
    conf = {
        "model": CFG["mflux_model"],
        "model_path": CFG["model_path"],
        "data": str(DATA),
        "seed": 42,
        # the noise schedule's grid the timesteps are drawn from: the Base's own 50 (BFL), 20 for the distilled base
        "steps": 50 if base else 20,
        "guidance": 1.0,
        "quantize": CFG.get("quantize"),
        "max_resolution": res,
        "low_ram": False,
        "cache_limit_gb": 8,
        "gradient_checkpointing": True,
        "training_loop": {"num_epochs": epochs, "batch_size": 1, "timestep_type": "sigmoid"},
        "optimizer": {"name": "AdamW", "learning_rate": float(CFG["learning_rate"]), "lr_schedule": "cosine", "lr_warmup_steps": min(50, total // 10), "lr_total_steps": total, "max_grad_norm": 1.0},
        "checkpoint": {"save_frequency": total + 1, "output_path": str(OUT / "mflux")},
        "monitoring": {"preview_width": side, "preview_height": side, "plot_frequency": total + 1, "generate_image_frequency": every},
        "lora_layers": {"targets": lora_targets(int(CFG["rank"]), CFG["mflux_model"])},
    }
    conf_path = JOB / "mflux-train.json"
    conf_path.write_text(json.dumps(conf, indent=1))

    t0 = time.time()
    state = {"step": 0, "adapter": None, "spec": None, "rendered": set(), "saved": set()}

    # The trainer's adapter and spec, for checkpoints between previews
    orig_train = TrainingTrainer.train

    def train_wrap(*, adapter, training_spec, training_state):
        state["adapter"], state["spec"] = adapter, training_spec
        return orig_train(adapter=adapter, training_spec=training_spec, training_state=training_state)

    TrainingTrainer.train = staticmethod(train_wrap)

    def checkpoint(step: int) -> Path:
        """The LoRA as it is at `step`, kept in out/ (mux lists it; POST …/checkpoints/{step} picks it)."""
        f = OUT / f"ckpt-s{step:06d}.safetensors"
        if step not in state["saved"]:
            state["adapter"].save_lora_adapter(path=f, training_spec=state["spec"])
            state["saved"].add(step)
            out(t="checkpoint", step=step, file=f.name, bytes=f.stat().st_size)
        return f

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
        if state["adapter"] is not None and step % ckpt_every == 0:
            checkpoint(step)

    Statistics.append_values = append_values

    def save(img, name: str):
        pil = img if isinstance(img, Image.Image) else Image.fromarray(img)
        pil.convert("RGB").save(SAMPLES / name, quality=88)

    def render(adapter, step: int):
        """Samples at `step`, the same seed per prompt at every step: on the Base itself (sample_steps, CFG
        sample_guidance; the LoRA as it trains), and on the distilled model mux serves it on (4 steps, no CFG), with
        this step's checkpoint loaded as a LoRA, as a tenant will use it."""
        if step in state["rendered"]:
            return
        state["rendered"].add(step)
        mx.clear_cache()
        t = time.time()
        if base:
            model = adapter.model()
            for i, prompt in enumerate(prompts[:4]):
                with (adapter._assistant_disabled() if hasattr(adapter, "_assistant_disabled") else contextlib.nullcontext()):
                    img = model.generate_image(seed=7 + i, prompt=prompt, num_inference_steps=sample_steps, height=side, width=side, guidance=sample_guidance)
                model.prompt_cache = {}
                name = f"s{step:06d}-b{i}.jpg"
                save(img.image, name)
                out(t="sample", step=step, index=i, file=name, model="base", steps=sample_steps, guidance=sample_guidance, seed=7 + i)
            mx.clear_cache()
            ck = checkpoint(step)
            served = Flux2Klein(model_config=ModelConfig.from_name(serve["mflux_model"]), model_path=serve["model_path"], quantize=None, lora_paths=[str(ck)], lora_scales=[1.0])
            try:
                for i, prompt in enumerate(prompts[:4]):
                    img = served.generate_image(seed=7 + i, prompt=prompt, num_inference_steps=int(serve.get("steps", 4)), height=side, width=side, guidance=1.0)
                    served.prompt_cache = {}
                    name = f"s{step:06d}-d{i}.jpg"
                    save(img.image, name)
                    out(t="sample", step=step, index=i, file=name, model="distilled", steps=int(serve.get("steps", 4)), guidance=1.0, seed=7 + i)
            finally:
                del served
                gc.collect()
                mx.clear_cache()
        else:
            # the distilled base is the model mux serves: its 4-step samples are both
            for i, prompt in enumerate(prompts[:4]):
                img = adapter.generate_preview_image(seed=7 + i, prompt=prompt, width=side, height=side, steps=4)
                name = f"s{step:06d}-d{i}.jpg"
                save(img, name)
                out(t="sample", step=step, index=i, file=name, model="distilled", steps=4, guidance=1.0, seed=7 + i)
            checkpoint(step)
        mx.clear_cache()
        print(f"samples at step {step} in {time.time() - t:.0f} s", flush=True)

    def previews(adapter, training_spec, training_state):
        # called by mflux's own offload wrapper (the optimizer's state is out of memory meanwhile)
        step = training_state.iterator.num_iterations
        if step == 0:
            return   # no picture before training; the first samples come at `sample_every`
        render(adapter, step)

    TrainingTrainer._generate_previews = staticmethod(previews)

    print(f"training: {n} pictures, {epochs} epochs = {total} steps, rank {CFG['rank']}, {res} px, {CFG['mflux_model']} ({'Base' if base else 'distilled'}), "
          f"checkpoints every {ckpt_every}, samples every {every}" + (f" ({sample_steps} steps CFG {sample_guidance} on the Base, 4 on {serve['mflux_model']})" if base else ""), flush=True)
    out(t="stage", stage="loading")
    adapter, spec = TrainingRunner.train(config_path=str(conf_path), resume_path=None)
    state["adapter"], state["spec"] = adapter, spec
    # the last step: its checkpoint and samples (if the loop did not make them), then the file mux registers
    ck = checkpoint(total)
    if total not in state["rendered"]:
        render(adapter, total)
    lora = OUT / "lora.safetensors"
    shutil.copyfile(ck, lora)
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
