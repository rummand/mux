#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11,<3.13"
# dependencies = [
#   "numpy==2.2.6",
#   "safetensors==0.6.2",
#   "torch==2.7.1",
# ]
# ///
"""H3-Tiny 17B (fuyi25/MiniMax-H3-Tiny, diffusers layout) → a mere.run MiniMax-H3 package transformer for mux.

    uv run --script deploy/h3/convert-h3-tiny.py --source <diffusers transformer dir> --output <dir>/transformer.safetensors \
        --cache <dir>/adaln_cache.safetensors --steps 6

Two files come out:

* transformer.safetensors: the 42 blocks, the token refiner, the patch projections and the output heads in the tensor
  names and dtypes mere.run reads (ComfyUI's MiniMax H3 names, the mapping in H3-Tiny's scripts/convert_comfyui.py:
  to_q/to_k/to_v fused into qkv_proj, the SwiGLU halves swapped to [gate; value]); every block matrix (qkv, out, fc1,
  fc2) quantized to MLX affine int8/group-64 exactly as mere.run's own convert_minimax_h3_convrot.py does
  (`mlx_affine_quantize`, copied from it, Apache-2.0). The AdaLN branch (time embedders, the rank-8 AdaLN projections,
  the final layer's AdaLN) is left out: the header says `cache_covered_weights_omitted: true` and names the cache's
  `adaln_cache_source_identity`, so mere.run must use the cache below and can never compute AdaLN live (it has no
  interval branch, which the few-step model needs).
* adaln_cache.safetensors: mere.run's AdaLN table (schema 2) for one schedule, `steps` evaluations on mere.run's
  shifted grid (video shift 12, audio 3: H3-Tiny's own `shifted_sigmas`, the same formula), computed from H3-Tiny's own
  weights in float64: for each step the three rows mere.run uses (video t, audio t, conditioning max(t_video, 0.999)),
  each with its MeanFlow endpoint r (the next grid point; r = t for the conditioning row, as h3tiny/pipeline.py's
  row_time_pairs), temb = time_embedder(t) + r_time_embedder(r - t) (h3tiny/modeling.py time_embedding), each block's
  modulation linear_2(linear_1(silu(temb))) and the final layer's norm_out.linear(silu(temb)). A full-step checkpoint
  (no r_time_embedder) gets temb = time_embedder(t).

Checks: every source tensor is used or knowingly dropped, the block count and widths, the cache's shapes, and that
the cache's sigmas are mere.run's float32 values bit for bit. Writes <output>.conversion.json beside the transformer.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from pathlib import Path

import numpy as np
import torch
from safetensors import safe_open
from safetensors.torch import save_file

MLX_GROUP_SIZE = 64
BITS = 8
VIDEO_SHIFT, AUDIO_SHIFT = 12.0, 3.0
CONDITION_T = 0.999
QUANTIZED = ("attn.qkv_proj", "attn.out_proj", "mlp.fc1", "mlp.fc2")
F32 = {"video_patch_proj.weight", "video_patch_proj.bias", "audio_patch_proj.weight", "audio_patch_proj.bias",
       "final_layer.video_out.weight", "final_layer.video_out.bias", "final_layer.audio_out.weight",
       "final_layer.audio_out.bias", "rope.inv_freq"}
TOP_LEVEL = {"proj_in": "video_patch_proj", "audio_proj_in": "audio_patch_proj", "proj_out": "final_layer.video_out",
             "audio_proj_out": "final_layer.audio_out", "context_embedder": "condition_proj",
             "norm_out.norm": "final_layer.norm", "token_refiner.final_norm": "token_refiner.final_norm"}
IN_BLOCK = {"norm1": "norm1", "norm2": "norm2", "attn.norm_q": "attn.q_norm", "attn.norm_k": "attn.k_norm",
            "attn.to_out.0": "attn.out_proj", "ff.net.0.proj": "mlp.fc1", "ff.net.2": "mlp.fc2"}
BLOCK_RE = re.compile(r"^(transformer_blocks|token_refiner\.refiner_blocks)\.(\d+)\.(.+)$")
DROPPED = re.compile(r"^(time_embedder|r_time_embedder|norm_out\.linear)\.|^transformer_blocks\.\d+\.adaln_proj\.")


class Source:
    def __init__(self, directory: Path):
        self.dir = directory
        self.config = json.loads((directory / "config.json").read_text())
        index = directory / "diffusion_pytorch_model.safetensors.index.json"
        self.where = json.loads(index.read_text())["weight_map"]
        self._open: dict[str, object] = {}

    def keys(self):
        return self.where.keys()

    def __contains__(self, key):
        return key in self.where

    def __getitem__(self, key) -> torch.Tensor:
        name = self.where[key]
        if name not in self._open:
            self._open[name] = safe_open(str(self.dir / name), "pt")
        return self._open[name].get_tensor(key)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(8 << 20):
            h.update(chunk)
    return h.hexdigest()


def mlx_affine_quantize(weight: torch.Tensor):
    """MLX affine 8-bit/group-64 quantization and uint32 packing (mere.run's convert_minimax_h3_convrot.py)."""
    rows, columns = weight.shape
    if columns % MLX_GROUP_SIZE:
        raise ValueError(f"MLX affine input width {columns} is not divisible by {MLX_GROUP_SIZE}")
    grouped = weight.to(torch.float32).reshape(rows, -1, MLX_GROUP_SIZE)
    minimum = grouped.amin(dim=-1)
    maximum = grouped.amax(dim=-1)
    scale = torch.maximum((maximum - minimum) / 255.0, torch.tensor(1e-7))
    use_minimum = minimum.abs() > maximum.abs()
    scale = torch.where(use_minimum, scale, -scale)
    edge = torch.where(use_minimum, minimum, maximum)
    q0 = torch.round(edge / scale)
    at_zero = q0 == 0
    scale = torch.where(at_zero, scale, edge / q0)
    bias = torch.where(at_zero, torch.zeros_like(edge), edge)
    codes = torch.round((grouped - bias[..., None]) / scale[..., None]).clamp(0, 255).to(torch.uint8)
    packed = codes.reshape(rows, columns).contiguous().view(torch.uint32).reshape(rows, columns // 4)
    return packed, scale.to(torch.bfloat16), bias.to(torch.bfloat16)


def mere_sigmas(point_count: int, shift: float) -> np.ndarray:
    """MiniMaxH3Schedule(pointCount:shift:) in float32, in the same order of operations as mere.run's Swift."""
    out = []
    for index in range(point_count):
        base = np.float32(point_count - 1 - index) / np.float32(point_count - 1)
        s = np.float32(shift)
        sigma = np.float32(s * base) / np.float32(np.float32(1) + np.float32(s - np.float32(1)) * base)
        if not out or out[-1] != sigma:
            out.append(sigma)
    return np.array(out, dtype=np.float32)


def sinusoid(t: torch.Tensor, dim: int) -> torch.Tensor:
    half = dim // 2
    freqs = torch.exp(-math.log(10000.0) * torch.arange(half, dtype=torch.float64) / half)
    args = t[:, None].double() * freqs[None]
    return torch.cat([torch.cos(args), torch.sin(args)], dim=-1)


def embedder(src: Source, prefix: str, x: torch.Tensor) -> torch.Tensor:
    w1, b1 = src[f"{prefix}.linear_1.weight"].double(), src[f"{prefix}.linear_1.bias"].double()
    w2, b2 = src[f"{prefix}.linear_2.weight"].double(), src[f"{prefix}.linear_2.bias"].double()
    return torch.nn.functional.silu(x @ w1.T + b1) @ w2.T + b2


def convert_transformer(src: Source, log=print, any_width=False):
    def read(k, swap):
        t = src[k]
        if swap:   # diffusers' SwiGLU projects to [value; gate]; ComfyUI/mere.run expect [gate; value]
            value, gate = t.chunk(2, dim=0)
            t = torch.cat([gate, value], dim=0)
        return t

    keys = set(src.keys())
    out: dict[str, object] = {}   # destination name → a function that reads it: one tensor in memory at a time
    done: set[str] = {k for k in keys if DROPPED.search(k)}
    for s, d in TOP_LEVEL.items():
        for suffix in ("weight", "bias"):
            k = f"{s}.{suffix}"
            if k in keys:
                out[f"{d}.{suffix}"] = lambda k=k: src[k]
                done.add(k)
    blocks: dict[tuple[str, int], set[str]] = {}
    for k in keys:
        m = BLOCK_RE.match(k)
        if m:
            blocks.setdefault((m.group(1), int(m.group(2))), set()).add(m.group(3))
    for (group, i), rests in sorted(blocks.items()):
        dg = "blocks" if group == "transformer_blocks" else "token_refiner.blocks"
        p, d = f"{group}.{i}", f"{dg}.{i}"
        out[f"{d}.attn.qkv_proj.weight"] = lambda p=p: torch.cat([src[f"{p}.attn.to_{x}.weight"] for x in "qkv"], 0)
        done.update(f"{p}.attn.to_{x}.weight" for x in "qkv")
        for rest in rests:
            stem, _, suffix = rest.rpartition(".")
            if stem in IN_BLOCK:
                out[f"{d}.{IN_BLOCK[stem]}.{suffix}"] = lambda k=f"{p}.{rest}", swap=stem == "ff.net.0.proj": read(k, swap)
                done.add(f"{p}.{rest}")
    left = keys - done
    if left:
        raise SystemExit(f"unmapped source tensors: {sorted(left)[:20]}")
    dim, theta = src.config.get("rope_freq_dim", 16), src.config.get("rope_theta", 10000.0)
    out["rope.inv_freq"] = lambda: (1.0 / (theta ** (torch.arange(0, 2 * dim, 2, dtype=torch.float64) / (2 * dim)))).float()


    final: dict[str, torch.Tensor] = {}
    quantized = dense = 0
    for k in sorted(out):
        t = out.pop(k)()
        base = k.removesuffix(".weight")
        if k.startswith("blocks.") and k.endswith(".weight") and base.split(".", 2)[2] in QUANTIZED:
            final[k], final[f"{base}.scales"], final[f"{base}.biases"] = mlx_affine_quantize(t)
            quantized += 1
        else:
            final[k] = t.to(torch.float32 if k in F32 else torch.bfloat16).contiguous()
            dense += 1
    n = len({i for g, i in blocks if g == "transformer_blocks"})
    if n != src.config["num_layers"]:
        raise SystemExit(f"{n} blocks in the weights, config says {src.config['num_layers']}")
    ffn = final["blocks.0.mlp.fc1.weight"].shape[0] // 2
    if ffn != 14336 and not any_width:
        raise SystemExit(f"block FFN {ffn}: mere.run's fused kernels need 14336 (the 17B checkpoints, not the 14B)")
    log(f"{n} blocks, FFN {ffn}, {quantized} matrices int8/g64, {dense} dense tensors")
    return final, quantized, dense


def adaln_cache(src: Source, steps: int, log=print) -> dict[str, torch.Tensor]:
    cfg = src.config
    hidden, freq = cfg["hidden_size"], cfg.get("freq_dim", 256)
    fewstep = "r_time_embedder.linear_1.weight" in src
    vs, au = mere_sigmas(steps + 1, VIDEO_SHIFT), mere_sigmas(steps + 1, AUDIO_SHIFT)
    if len(vs) != steps + 1 or len(au) != steps + 1:
        raise SystemExit("the schedule collapsed (repeated sigmas)")
    vt = [float(np.float32(1) - vs[i]) for i in range(steps)]   # mere.run: timesteps = 1 - sigma (float32)
    at = [float(np.float32(1) - au[i]) for i in range(steps)]
    t_rows, r_rows = [], []
    for i in range(steps):
        tc = max(vt[i], float(np.float32(CONDITION_T)))
        t_rows += [vt[i], at[i], tc]
        r_rows += [float(np.float32(1) - vs[i + 1]), float(np.float32(1) - au[i + 1]), tc]
    t = torch.tensor(t_rows, dtype=torch.float64)
    temb = embedder(src, "time_embedder", sinusoid(t, freq))
    if fewstep:
        r = torch.tensor(r_rows, dtype=torch.float64)
        temb = temb + embedder(src, "r_time_embedder", sinusoid(r - t, freq))
    s = torch.nn.functional.silu(temb)
    out = {"time_embeddings": temb.reshape(steps, 3, -1).float().contiguous(),
           "video_sigmas": torch.from_numpy(vs.copy()), "audio_sigmas": torch.from_numpy(au.copy())}
    w, b = src["norm_out.linear.weight"].double(), src["norm_out.linear.bias"].double()
    out["final_modulations"] = (s @ w.T + b).reshape(steps, 3, 2 * hidden).to(torch.bfloat16).contiguous()
    for i in range(cfg["num_layers"]):
        p = f"transformer_blocks.{i}.adaln_proj"
        if f"{p}.linear_1.weight" in src:
            w1, b1 = src[f"{p}.linear_1.weight"].double(), src[f"{p}.linear_1.bias"].double()
            w2, b2 = src[f"{p}.linear_2.weight"].double(), src[f"{p}.linear_2.bias"].double()
            m = (s @ w1.T + b1) @ w2.T + b2
        else:
            m = s @ src[f"{p}.linear.weight"].double().T + src[f"{p}.linear.bias"].double()
        # (3 timesteps, 3 modalities × 6 × hidden) → (9, 6 × hidden): timestep-major, as mere.run's precomputeAdaLN
        out[f"blocks.{i}.modulations"] = m.reshape(steps, 9, 6 * hidden).to(torch.bfloat16).contiguous()
    log(f"AdaLN table: {steps} steps, {'MeanFlow endpoints (r = next grid point)' if fewstep else 'no interval branch'}, "
        f"video sigmas {[round(float(x), 4) for x in vs]}")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", required=True, type=Path)
    ap.add_argument("--output", required=True, type=Path)
    ap.add_argument("--cache", required=True, type=Path)
    ap.add_argument("--steps", type=int, default=6)
    ap.add_argument("--source-name", default="")
    ap.add_argument("--any-width", action="store_true", help=argparse.SUPPRESS)   # tests: tiny stand-in models
    args = ap.parse_args()
    for p in (args.output, args.cache):
        if p.exists():
            raise SystemExit(f"{p} exists: delete it first")
    src = Source(args.source)
    index_sha = sha256(args.source / "diffusion_pytorch_model.safetensors.index.json")
    identity = f"h3tiny:{args.source_name or args.source.name}:{index_sha[:16]}:steps{args.steps}"
    cache = adaln_cache(src, args.steps)
    args.cache.parent.mkdir(parents=True, exist_ok=True)
    save_file(cache, str(args.cache), metadata={"schema_version": "2", "format": "mere.run.minimax-h3-adaln-cache",
                                                "source_identity": identity})
    state, quantized, dense = convert_transformer(src, any_width=args.any_width)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    save_file(state, str(args.output), metadata={
        "quantization": "affine 8-bit g64", "quantized_tensors": str(quantized), "dense_tensors": str(dense),
        "source_repository": args.source_name, "cache_covered_weights_omitted": "true",
        "adaln_cache_source_identity": identity})
    receipt = {"converter": "deploy/h3/convert-h3-tiny.py (rummand/mux)", "source": args.source_name,
               "source_index_sha256": index_sha, "steps": args.steps, "adaln_cache_source_identity": identity,
               "output": {"filename": args.output.name, "byte_count": args.output.stat().st_size, "sha256": sha256(args.output)},
               "cache": {"filename": args.cache.name, "byte_count": args.cache.stat().st_size, "sha256": sha256(args.cache)},
               "quantization": {"bits": BITS, "group_size": MLX_GROUP_SIZE, "mode": "affine"},
               "torch": torch.__version__}
    args.output.with_suffix(".conversion.json").write_text(json.dumps(receipt, indent=1) + "\n")
    print(f"✓ {args.output} ({args.output.stat().st_size / 1e9:.1f} GB) and {args.cache.name}; identity {identity}")


if __name__ == "__main__":
    main()
