"""deploy/h3/convert-h3-tiny.py against H3-Tiny's own code, on a tiny random stand-in model (no weights, CPU, seconds).

Needs torch, safetensors, numpy, diffusers >= 0.42 (MiniMax H3) and a checkout of fuyi25/MiniMax-H3-Tiny:
    H3TINY_SRC=<checkout> python deploy/h3/test_convert_h3_tiny.py
Checks, for a few-step (MeanFlow) stand-in and a full-step one:
  * the AdaLN table: every step's three rows (video t, audio t, conditioning 0.999) against H3-Tiny's own
    `time_embedding(t, r)`, each block's `adaln_proj` and `norm_out.linear` (r = the next grid point, r = t when held);
  * the sigmas are mere.run's MiniMaxH3Schedule (linspace, shift 12 / 3) and H3-Tiny's `shifted_sigmas`;
  * the transformer: the same tensors H3-Tiny's convert_comfyui.py writes for ComfyUI (qkv fused, SwiGLU halves
    swapped), the block matrices int8/g64 within quantization error, the AdaLN branch left out and said so.
"""
import importlib.util, json, math, os, subprocess, sys, tempfile
from pathlib import Path

import numpy as np
import torch
from safetensors import safe_open
from safetensors.torch import save_file

here = Path(__file__).resolve().parent
H3 = Path(os.environ["H3TINY_SRC"])
sys.path.insert(0, str(H3))
from h3tiny.modeling import H3TinyTransformer3DModel  # noqa: E402
from h3tiny.pipeline import shifted_sigmas  # noqa: E402

spec = importlib.util.spec_from_file_location("convert_comfyui", H3 / "scripts" / "convert_comfyui.py")
cc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cc)
spec = importlib.util.spec_from_file_location("conv", here / "convert-h3-tiny.py")
conv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(conv)

STEPS = 6
torch.manual_seed(0)


def stand_in(tmp: Path, fewstep: bool) -> Path:
    cfg = dict(num_attention_heads=2, attention_head_dim=32, hidden_size=64, num_layers=3, num_refiner_layers=2,
               ffn_dim=128, in_channels=24, audio_in_channels=32, text_dim=48, freq_dim=256, time_embed_hidden_dim=64,
               time_embed_dim=32, adaln_rank=8, endpoint_mode="meanflow" if fewstep else "none")
    m = H3TinyTransformer3DModel(**cfg).float()
    with torch.no_grad():
        for p in m.parameters():
            p.normal_(0, 0.05)
    d = tmp / ("fewstep" if fewstep else "full")
    d.mkdir()
    state = {k: v.contiguous() for k, v in m.state_dict().items() if "inv_freq" not in k}
    save_file(state, str(d / "diffusion_pytorch_model-00001.safetensors"))
    (d / "diffusion_pytorch_model.safetensors.index.json").write_text(
        json.dumps({"weight_map": {k: "diffusion_pytorch_model-00001.safetensors" for k in state}}))
    c = {k: v for k, v in cfg.items() if k != "endpoint_mode"}
    c["refiner_ffn_dim"] = 128
    (d / "config.json").write_text(json.dumps(c))
    return d, m.eval()


def load(path):
    with safe_open(str(path), "pt") as f:
        return {k: f.get_tensor(k) for k in f.keys()}, f.metadata()


def dequant(q, scales, biases):
    codes = q.contiguous().view(torch.uint8).reshape(q.shape[0], -1).float()
    g = codes.reshape(q.shape[0], -1, 64)
    return (g * scales.float()[..., None] + biases.float()[..., None]).reshape(q.shape[0], -1)


tmp = Path(tempfile.mkdtemp(prefix="h3tiny-conv-"))
for fewstep in (True, False):
    src_dir, model = stand_in(tmp, fewstep)
    out, cache_path = tmp / f"{src_dir.name}-transformer.safetensors", tmp / f"{src_dir.name}-adaln.safetensors"
    r = subprocess.run([sys.executable, str(here / "convert-h3-tiny.py"), "--source", str(src_dir), "--output", str(out),
                        "--cache", str(cache_path), "--steps", str(STEPS), "--source-name", "test/stand-in", "--any-width"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    cache, cmeta = load(cache_path)
    tf, tmeta = load(out)
    assert cmeta["source_identity"] == tmeta["adaln_cache_source_identity"] and tmeta["cache_covered_weights_omitted"] == "true"

    # sigmas: mere.run's schedule == H3-Tiny's shifted_sigmas
    for key, shift in (("video_sigmas", 12.0), ("audio_sigmas", 3.0)):
        assert torch.allclose(cache[key].double(), shifted_sigmas(STEPS, shift).double(), atol=1e-6), key
    vs, au = cache["video_sigmas"], cache["audio_sigmas"]

    # the table against H3-Tiny's own modules
    worst = 0.0
    with torch.no_grad():
        for i in range(STEPS):
            tv, ta = float(1 - vs[i]), float(1 - au[i])
            tc = max(tv, float(np.float32(0.999)))
            t = torch.tensor([tv, ta, tc])
            rr = torch.tensor([float(1 - vs[i + 1]), float(1 - au[i + 1]), tc])
            temb = model.time_embedding(t, rr if fewstep else None)
            assert torch.allclose(cache["time_embeddings"][i], temb, atol=1e-4), (i, (cache["time_embeddings"][i] - temb).abs().max())
            final = model.norm_out.linear(torch.nn.functional.silu(temb))
            worst = max(worst, float((cache["final_modulations"][i].float() - final).abs().max() / final.abs().max()))
            for b, block in enumerate(model.transformer_blocks):
                parts = block.adaln_proj(temb)                        # 6 chunks of (3 timesteps × 3 modalities, hidden)
                ref = torch.cat(parts, dim=-1).reshape(9, -1)
                got = cache[f"blocks.{b}.modulations"][i].float()
                worst = max(worst, float((got - ref).abs().max() / ref.abs().max()))
    assert worst < 1e-2, worst   # bf16 storage
    print(f"ok {src_dir.name}: AdaLN table matches H3-Tiny's modules (worst bf16 rel. error {worst:.1e})")

    # the transformer against H3-Tiny's ComfyUI converter
    ref = cc.convert(cc.Source(src_dir), adaln="lowrank", log=lambda *_: None)
    skipped = {k for k in ref if "adaln" in k or k.startswith(("time_embedder", "r_time_embedder"))}
    for k, v in ref.items():
        if k in skipped:
            assert k not in tf, k
            continue
        base = k.removesuffix(".weight")
        if f"{base}.scales" in tf:
            w = dequant(tf[k], tf[f"{base}.scales"], tf[f"{base}.biases"])
            err = float((w - v.float()).abs().max() / v.float().abs().max())
            assert err < 0.02, (k, err)   # int8, group 64
        else:
            assert torch.allclose(tf[k].float(), v.float(), atol=1e-2, rtol=1e-2), k
    assert not [k for k in tf if "adaln" in k or k.startswith(("time_embedder", "r_time_embedder"))]
    n_q = sum(1 for k in tf if k.endswith(".scales"))
    assert n_q == 3 * 4, n_q
    assert tf["video_patch_proj.weight"].dtype == torch.float32 and tf["blocks.0.norm1.weight"].dtype == torch.bfloat16
    print(f"ok {src_dir.name}: transformer = convert_comfyui.py's tensors, 12 matrices int8/g64, AdaLN branch left out")
print("all ok")
