"""Store a HunyuanVideo 1.5 transformer in bfloat16 (deploy/video-hunyuan.sh): the community repos ship the 720p and the
CFG-distilled transformers in float32 (33.3 GB); the server loads them in bfloat16 anyway, so the file on disk is halved
(16.7 GB) with the same numbers the server would compute with. Writes DIR/transformer.bf16, then swaps it in for
DIR/transformer (the float32 files are deleted) and adds a line to DIR/MODIFICATIONS.md.

Run: <venv>/bin/python -I deploy/hunyuan/to-bf16.py DIR SOURCE_REPO@REVISION
"""
import datetime, os, shutil, sys

import torch
from diffusers import HunyuanVideo15Transformer3DModel

d, source = sys.argv[1], sys.argv[2]
src, part = os.path.join(d, "transformer"), os.path.join(d, "transformer.bf16")
if os.path.exists(os.path.join(src, ".mux-bf16")):
    print("  already bfloat16")
    sys.exit(0)
shutil.rmtree(part, ignore_errors=True)
m = HunyuanVideo15Transformer3DModel.from_pretrained(src, torch_dtype=torch.bfloat16, low_cpu_mem_usage=True)
m.save_pretrained(part, safe_serialization=True, max_shard_size="10GB")
del m
open(os.path.join(part, ".mux-bf16"), "w").write(source + "\n")
shutil.rmtree(src)
os.rename(part, src)
with open(os.path.join(d, "MODIFICATIONS.md"), "a") as f:
    f.write(f"- {datetime.date.today().isoformat()}: transformer/ converted by mux (deploy/hunyuan/to-bf16.py, rummand/mux) from the "
            f"float32 files of {source} to bfloat16 (each weight rounded to bfloat16; nothing else changed). This is a modified "
            "file of Tencent Hunyuan Works, under the Tencent Hunyuan Community License Agreement (LICENSE).\n")
print(f"  bfloat16: {sum(os.path.getsize(os.path.join(src, f)) for f in os.listdir(src)) / 1e9:.1f} GB")
