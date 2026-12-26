"""Wan 2.2 to MLX bf16 with mlx-video's own converter, one source shard at a time.

mlx-video's convert_wan_checkpoint loads a whole transformer (57 GB of float32 shards) before casting it to bfloat16,
so it wants ~72 GB of free memory, more than the Mac has with its everyday models and apps (2026-12-25: 23-53 GB
free). This swaps in a loader that casts each shard to bfloat16 as it is read and lets the float32 copy go, so the
peak is the bf16 model (~28 GB) plus one shard (~10 GB). The output is the same: the cast is the one the converter
does next anyway (bfloat16 to bfloat16 is a no-op), the keys and shapes come from its own sanitize step.

    python -I lowmem_convert.py CHECKPOINT_DIR OUTPUT_DIR
"""
import sys
from pathlib import Path

import mlx.core as mx
import mlx_video.models.wan_2.convert as conv

_whole = conv.load_safetensors_weights


def load_by_shard(path):
    p = Path(path)
    if not p.is_dir():
        return _whole(path)
    out = {}
    for sf in sorted(p.glob("*.safetensors")):
        shard = mx.load(str(sf))
        names = list(shard)
        for k in names:   # one tensor at a time on the CPU: a whole shard in one GPU batch hit Metal's GPU timeout
            out[k] = shard[k].astype(mx.bfloat16, stream=mx.cpu)
            mx.eval(out[k])
        del shard
        mx.clear_cache()
        print(f"  {sf.parent.name}/{sf.name}: {len(names)} tensors in bf16", flush=True)
    return out


conv.load_safetensors_weights = load_by_shard
mx.set_default_device(mx.cpu)   # the rest of the converter (sanitize, the casts, T5, VAE) on the CPU too: no GPU timeouts

if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    conv.convert_wan_checkpoint(sys.argv[1], sys.argv[2], dtype="bfloat16", model_version="2.2")
