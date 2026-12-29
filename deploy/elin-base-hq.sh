#!/bin/sh
# Elin (a fictional adult character, 24) at full quality, for the owner only (owner, 2026-12-29: "Is that really the best
# quality we can do?"). The served route is klein 4B distilled at 4 bits and 4 steps; this runs the undistilled FLUX.2
# [klein] Base 4B in bf16 (Apache-2.0), 50 steps, CFG 4, the model her LoRA and Party Time were trained on, with her LoRA,
# Party Time v2.1, Klein Fixes and the Klein Anatomy Fixer (deploy/klein-anatomy.sh) (docs/adult-loras.md). The AI label is burned into every picture (the image server's
# own burn_label); pictures are printed as JPEGs between ===IMG markers and nothing is kept on disk.
#   ./deploy/elin-base-hq.sh LORA [SEED] [TRIES] [HER,PARTY,FIXES] [STEPS]
# mux-lane: gpu
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
# shellcheck disable=SC1091
. "$MUX_HOME/mux.env"
MUX="http://127.0.0.1:${MUX_PORT:-7070}/api/admin"
HER=${1:?her LoRA id}; SEED=${2:-3000}; N=${3:-3}; SCALES=${4:-1.0,0.6,0.7,2.0}; STEPS=${5:-50}   # her,party,fixes,anatomy
PY="$MUX_HOME/lora-training/venv/bin/python"
BASE="${MUX_LORA_TRAIN_BASE_4B_PATH:-$M/flux-2-klein-base-4b-mflux-bf16}"
[ -d "$BASE" ] || h3_in flux2-klein-base-4b "$BASE"
L="$MUX_HOME/loras/flux2"
for f in "$L/$HER.safetensors" "$L/klein-party-time.safetensors" "$L/klein-nsfw-fixes.safetensors" "$L/klein-anatomy-4b.safetensors"; do
  [ -f "$f" ] || { echo "✗ missing $(basename "$f")"; ls "$L" | head -20; exit 1; }
done
OUT="$MUX_HOME/logs/elin-base-hq"; mkdir -p "$OUT"; chmod 700 "$OUT"; trap 'rm -rf "$OUT"' EXIT
echo "→ waiting for the image server to be idle, then letting its model go (memory for the Base)"
curl -sf -m 600 -X POST "http://127.0.0.1:8312/admin/unload" >/dev/null 2>&1 || true
echo "→ Base 4B bf16, $STEPS steps, CFG 4, LoRAs her/party/fixes $SCALES, $N tries per picture"
HER_F="$L/$HER.safetensors" PARTY_F="$L/klein-party-time.safetensors" FIX_F="$L/klein-nsfw-fixes.safetensors" ANAT_F="$L/klein-anatomy-4b.safetensors" \
BASE="$BASE" SEED="$SEED" N="$N" SCALES="$SCALES" STEPS="$STEPS" OUT="$OUT" IMGDIR="$ROOT/server/images" "$PY" - <<'PYEOF'
import os, io, sys, time, base64
import importlib.util, numpy as np
from PIL import Image, PngImagePlugin
spec = importlib.util.spec_from_file_location("video_server", os.path.join(os.environ["IMGDIR"], "..", "video", "video_server.py"))
vs = importlib.util.module_from_spec(spec); spec.loader.exec_module(vs)
LABEL = vs.read_label({})
def burn(png):   # the image server's burn_label: the AI label in the corner, AI-generated in the PNG's text
    im = Image.open(io.BytesIO(png)).convert("RGB")
    frame = vs.Labeller(im.width, im.height, LABEL)(np.asarray(im))
    info = PngImagePlugin.PngInfo(); info.add_text("AI-generated", "true"); info.add_text("Description", LABEL["metadata"] or LABEL["text"])
    out = io.BytesIO(); Image.fromarray(frame).save(out, format="PNG", pnginfo=info); return out.getvalue()
from mflux.models.common.config import ModelConfig
from mflux.models.flux2.variants import Flux2Klein
s = [float(x) for x in os.environ["SCALES"].split(",")]
m = Flux2Klein(model_config=ModelConfig.from_name("flux2-klein-base-4b"), model_path=os.environ["BASE"], quantize=None,
               lora_paths=[os.environ["HER_F"], os.environ["PARTY_F"], os.environ["FIX_F"], os.environ["ANAT_F"]][:len(s)], lora_scales=s)
BODY = ("anatomically correct, long slim straight legs with smooth knees and slim ankles, slim natural arms with "
        "correct elbows, slender hands with five long thin fingers, a very short, very narrow ultra-thin landing strip of pubic hair, half the usual length, the rest of the pubic area completely smooth and hairless with no hair at the sides, "
        "natural proportions")
P = [
  "elinthread woman, a fictional adult woman aged 24, standing nude in a sunlit Scandinavian bedroom, full body, front view, weight on one leg, arms relaxed at her sides, " + BODY + ", soft morning window light, candid photograph, shot on a Canon R5, 50mm, natural skin texture",
  "elinthread woman, a fictional adult woman aged 24, sitting nude on the edge of a bed with white linen, legs together and angled to one side, hands resting flat on the bed beside her, " + BODY + ", calm expression, soft daylight, candid photograph, shot on a Leica Q3, natural skin texture",
  "elinthread woman, a fictional adult woman aged 24, standing nude by a tall window seen from behind, looking back over her shoulder, full body, one hand resting on the window frame, " + BODY + ", warm evening light, candid photograph, natural skin texture",
]
seed0, n, steps = int(os.environ["SEED"]), int(os.environ["N"]), int(os.environ["STEPS"])
for i, p in enumerate(P, 1):
    for k in range(1, n + 1):
        t = time.time()
        img = m.generate_image(seed=seed0 + i * 100 + k, prompt=p, num_inference_steps=steps, width=896, height=1344, guidance=4.0)
        b = io.BytesIO(); img.image.save(b, format="PNG")
        lab = burn(b.getvalue())
        im = Image.open(io.BytesIO(lab)); print(f"  elin-{i}-{k}: {time.time() - t:.0f} s · AI-generated {im.text.get('AI-generated')}", flush=True)
        j = io.BytesIO(); im.convert("RGB").save(j, "JPEG", quality=90)
        print(f"===IMG elin-{i}-{k}"); print(base64.b64encode(j.getvalue()).decode()); print("===END", flush=True)
PYEOF
echo "✓ done (pictures only in this log; nothing kept on disk)"
