#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "numpy==2.2.6",
#   "packaging==26.3",
#   "safetensors==0.6.2",
#   "torch==2.7.1",
# ]
# ///
"""Singularity V3's int8 ConvRot transformer → MLX affine int8/group-64, with mere.run's own converter.

mere.run's `scripts/model-conversion/convert_minimax_h3_convrot.py` (the tool that made Sawfwair's Ref2VA package) is
loaded from the pinned mere.run checkout and run unchanged, except for what it pins to Comfy-Org's base file:
  - the source pin (name, bytes, SHA-256, repository, revision) is V3's file at its pinned revision, so its own
    `verify_source` checks V3's bytes and hash in full;
  - V3's file names its tensors `model.diffusion_model.<name>` (ComfyUI's checkpoint prefix); the converter reads it
    through a view that drops the prefix, so the output has the base package's names;
  - the output carries `adaln_cache_source_identity` (V3's source hash), so the AdaLN cache pack mux builds for it
    stays valid when cold storage moves the folder;
  - six dense tensors V3 keeps in bf16 (the patch and output projections and the time embedder) are read as f32,
    the dtype of the same tensors in Comfy-Org's base file and in Sawfwair's package (bf16 → f32 is exact).
Every ConvRot record (`*.comfy_quant`: format int8_tensorwise, convrot true, convrot_groupsize) is decoded and checked
by the converter itself, and it refuses a file where any record goes unused. After it, this script compares the
output's header with the base package's transformer.safetensors: every tensor's name, dtype and shape must match.

  uv run deploy/h3/convert-singularity-v3.py --mere <mere-run checkout> --source <V3 int8 .safetensors> \
      --output <folder>/transformer.safetensors --base <base package>/transformer.safetensors
"""
import argparse, importlib.util, json, sys
from pathlib import Path

V3 = {"repository": "DataifyResearch/Minimax-h3_Singularity_V3", "revision": "6a071b1cab44c5ace5b611644673683005d42653",
      "name": "Minimax-h3_Singularity_ref2va_v3_int8.safetensors", "byte_count": 34_004_507_622,
      "sha256": "ad57a3e799d568194193c5035a0f947140b2630f0ed9125465d0b95338527c48"}
PREFIX = "model.diffusion_model."
IDENTITY = f"sha256:{V3['sha256']}:mux-convrot-mlx-int8-g64"   # the source's hash: the same conversion, the same pack
AS_F32 = {"audio_patch_proj.weight", "video_patch_proj.weight", "final_layer.audio_out.weight",
          "final_layer.video_out.weight", "time_embedder.proj_in.weight", "time_embedder.proj_out.weight"}


def header(path):
    with open(path, "rb") as f:
        n = int.from_bytes(f.read(8), "little")
        h = json.loads(f.read(n))
    h.pop("__metadata__", None)
    return h


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--mere", type=Path, required=True)
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--base", type=Path, required=True, help="the base package's transformer.safetensors, to compare with")
    ap.add_argument("--device", default="cpu")
    a = ap.parse_args()
    conv_path = a.mere / "scripts/model-conversion/convert_minimax_h3_convrot.py"
    spec = importlib.util.spec_from_file_location("convert_minimax_h3_convrot", conv_path)
    conv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(conv)
    import torch

    conv.SOURCE_REPOSITORY, conv.SOURCE_REVISION = V3["repository"], V3["revision"]
    conv.SOURCE_FILES["ref2va"] = {"name": V3["name"], "byte_count": V3["byte_count"], "sha256": V3["sha256"]}
    real_open = conv.safe_open

    class Stripped:
        """safe_open over V3's file with ComfyUI's prefix dropped and the six bf16 tensors read as f32."""
        def __init__(self, *args, **kw):
            self.inner = real_open(*args, **kw)

        def __enter__(self):
            self.a = self.inner.__enter__()
            names = list(self.a.keys())
            if not all(k.startswith(PREFIX) for k in names):
                raise ValueError(f"expected every tensor under {PREFIX}")
            self.map = {k[len(PREFIX):]: k for k in names}
            return self

        def __exit__(self, *e):
            return self.inner.__exit__(*e)

        def keys(self):
            return list(self.map)

        def get_tensor(self, key):
            t = self.a.get_tensor(self.map[key])
            return t.to(torch.float32) if key in AS_F32 and t.dtype == torch.bfloat16 else t

    conv.safe_open = Stripped
    real_save = conv.save_file

    def save_file(tensors, path, metadata=None):
        # A fixed identity for mere.run's AdaLN cache pack (`mere.run model optimize`): without it mere.run binds the
        # pack to the file's size and modification time, which a move to the cold-storage drive and back may change
        return real_save(tensors, path, metadata={**(metadata or {}), "adaln_cache_source_identity": IDENTITY})

    conv.save_file = save_file
    src, out = a.source.expanduser().resolve(), a.output.expanduser().resolve()
    dev = torch.device(a.device)
    conv.verify_source(src, "ref2va")
    print(f"source checked: {src.name}, {V3['byte_count']} bytes, SHA-256 {V3['sha256'][:12]}…", flush=True)
    groups = conv.convert(src, out, dev)
    conv.write_receipt(src, out, "ref2va", groups, dev)
    print(f"ConvRot groups: {groups}", flush=True)
    mine, base = header(out), header(a.base.expanduser())
    bad = sorted(k for k in set(mine) | set(base) if (mine.get(k) or {}).get("dtype") != (base.get(k) or {}).get("dtype")
                 or (mine.get(k) or {}).get("shape") != (base.get(k) or {}).get("shape"))
    if bad:
        print(f"✗ {len(bad)} tensors differ from the base package in name, dtype or shape: {bad[:5]}", file=sys.stderr)
        sys.exit(1)
    print(f"✓ {len(mine)} tensors, names, dtypes and shapes as the base package's transformer", flush=True)


if __name__ == "__main__":
    main()
