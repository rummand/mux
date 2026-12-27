#!/bin/sh
# Thread Lab's portraits on this Mac, route `lab-portrait`: PersonaLive (GVCLab, CVPR 2026; code Apache-2.0, weights
# "academic research only") on PyTorch MPS, server/lab/portrait_server.py on 127.0.0.1:8337 (launchd com.mux.lab-portrait).
# The contract: docs/lab.md. Licences, the port and what was measured: docs/personalive.md.
#   ./deploy/lab-personalive.sh             (--setup) code at the pinned commit, its venv (~/.mux/lab-personalive-venv),
#                                           the weights to the external drive (PersonaLive 10.5 GB, SD image variations'
#                                           UNet + CLIP image encoder, sd-vae-ft-mse, YuNet), the age check's key (tenant
#                                           lab-checks: route vision only, no bodies logged), the tests, the agent, mux's
#                                           Lab routes (builds and restarts mux when it has none) and the opt-in model
#   ./deploy/lab-personalive.sh --download  the weights alone, to the drive (runs in ops' download lane beside a gpu job)
#   ./deploy/lab-personalive.sh --measure   brings the weights in, a fictional portrait (FLUX.2 klein) and a Performer take
#                                           (ARKit tracks, the scene server) as the driving face; the model alone (fps,
#                                           first frame, memory), then a whole job through the server (checks, age, label);
#                                           both clips back as base64 between MP4-…-BEGIN/END
#   ./deploy/lab-personalive.sh --railway   Railway's lab-portrait → mac-studio/personalive, +lab-portrait for thread
#                                           (needs Railway's mux deployed with the Lab: the owner's go)
# mux-lane: gpu; --download=download, --railway=light
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
. "$ROOT/deploy/lab/lib.sh"
MODE=${1:---setup}
PORT=8337
MODEL_ID=personalive
VENV="$MUX_HOME/lab-personalive-venv"
CODE="$MUX_HOME/lab/personalive"
CODE_REPO=https://github.com/GVCLab/PersonaLive.git
CODE_REV=e82e4eeb11601abab2751479f22cee4facdea762
W_REPO=huaichang/PersonaLive
W_REV=b247581c0361b8bee0aa7232eea6e3fdd6e38e60
W="$M/personalive"
# Lambda Labs' own repo (lambdalabs/sd-image-variations-diffusers, PersonaLive's README) answers 401 on Hugging Face since
# at least 2026-12-27 (gone or private); fusing/ is the Hugging Face team's diffusers copy of it, the same files PersonaLive
# reads (unet config and weights, the CLIP image encoder). docs/personalive.md.
BASE_REPO=fusing/sd-image-variations-diffusers
BASE_REV=4ff37f5862b207ff400a343efcdb349de2007e8b
BASE="$M/sd-image-variations-diffusers"
VAE_REPO=stabilityai/sd-vae-ft-mse
VAE_REV=31f26fdeee1355a5c34592e401dd41e45d25a493
VAE="$M/sd-vae-ft-mse"
YUNET="$M/yunet"
YUNET_URL=https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx
YUNET_SHA=8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4
KEYFILE="$MUX_HOME/lab-checks.key"
LOG="$MUX_HOME/logs/lab-portrait.log"
WEIGHTS="$W/pretrained_weights/personalive"

agent() {
  h3_agent com.mux.lab-portrait "$PORT" "$LOG" "$VENV/bin/python" "$ROOT/server/lab/portrait_server.py" -- \
    MUX_PORTRAIT_PORT=$PORT MUX_PORTRAIT_MODEL=$MODEL_ID MUX_PORTRAIT_CODE="$CODE" MUX_PORTRAIT_WEIGHTS="$WEIGHTS" \
    MUX_PORTRAIT_BASE="$BASE" MUX_PORTRAIT_VAE="$VAE" MUX_PORTRAIT_YUNET="$YUNET/face_detection_yunet_2023mar.onnx" \
    MUX_PORTRAIT_VISION_KEY_FILE="$KEYFILE" MUX_PORTRAIT_MUX="http://127.0.0.1:${MUX_PORT:-7070}/v1" PYTORCH_ENABLE_MPS_FALLBACK=1
}

fetch() {
  # hf download reads the names after --include as files, not patterns: every file by name
  if [ ! -d "$W" ] && drive_online; then
    have=$(free_gb "$DRIVE"); [ "$have" -ge 12 ] || { echo "✗ the external drive has $have GB free; PersonaLive's weights want about 11 GB there (every download goes to the drive): free room on it first"; exit 1; }
  fi
  h3_fetch "$W_REPO" "$W_REV" "$W" --include README.md $(for f in denoising_unet reference_unet temporal_module motion_encoder motion_extractor pose_guider; do printf 'pretrained_weights/personalive/%s.pth ' "$f"; done)
  ls "$FETCHED"/pretrained_weights/personalive/denoising_unet.pth >/dev/null || { echo "✗ PersonaLive's weights did not arrive"; exit 1; }
  h3_fetch "$BASE_REPO" "$BASE_REV" "$BASE" --include "model_index.json" "unet/config.json" "unet/diffusion_pytorch_model.bin" \
    "image_encoder/config.json" "image_encoder/pytorch_model.bin"
  h3_fetch "$VAE_REPO" "$VAE_REV" "$VAE" --include "config.json" "diffusion_pytorch_model.safetensors" "README.md"
  lab_url_fetch "$YUNET_URL" "$YUNET_SHA" "$YUNET" face_detection_yunet_2023mar.onnx
  for d in "$W" "$BASE" "$VAE"; do [ -d "$d" ] && where="$d" || where="$COLD/$(basename "$d")"; printf '  %s: %s\n' "$(basename "$d")" "$(du -sh "$where" | awk '{print $1}')"; done
}

if [ "$MODE" = --download ]; then
  echo "→ the weights to the external drive (about 15.5 GB; the download lane)"
  fetch
  echo "✓ downloaded. Next: ./deploy/lab-personalive.sh"
  exit 0
fi

if [ "$MODE" = --setup ]; then
  echo "→ PersonaLive's code at ${CODE_REV%"${CODE_REV#???????}"} ($CODE)"
  mkdir -p "$(dirname "$CODE")"
  [ -d "$CODE/.git" ] || git clone -q --filter=blob:none "$CODE_REPO" "$CODE"
  git -C "$CODE" fetch -q origin "$CODE_REV" 2>/dev/null || true
  git -C "$CODE" checkout -q "$CODE_REV"

  echo "→ venv $VENV (Python 3.12, PyTorch for MPS; no xFormers, no TensorRT, no decord)"
  PY="$(command -v python3.12 || command -v python3.11)"
  [ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
  lab_pip "$VENV" --upgrade pip
  lab_pip "$VENV" torch==2.7.1 torchvision==0.22.1 diffusers==0.27.0 transformers==4.36.2 huggingface_hub==0.25.2 \
    accelerate==0.34.2 peft==0.10.0 einops==0.8.1 omegaconf==2.3.0 safetensors av opencv-python-headless==4.10.0.84 \
    "numpy<2" Pillow imageio-ffmpeg
  "$VENV/bin/python" -c 'import torch, diffusers, transformers, cv2; assert torch.backends.mps.is_available(), "no MPS"; print("  torch", torch.__version__, "diffusers", diffusers.__version__, "transformers", transformers.__version__, "MPS ok")'

  echo "→ weights to the external drive"
  fetch
  [ -d "$W" ] && WD="$W" || WD="$COLD/personalive"
  cp "$CODE/LICENSE" "$WD/LICENSE-code" 2>/dev/null || true
  printf '%s\n' "PersonaLive weights by Zhiyuan Li, Chi-Man Pun, Chen Fang, Jue Wang, Xiaodong Cun (arXiv:2512.11253), https://huggingface.co/$W_REPO @ $W_REV." \
    "The repository says: released for academic research only (README, Disclaimer); its model card is tagged apache-2.0. Unchanged weights." \
    "Base: $BASE_REPO @ $BASE_REV (Lambda Labs' Stable Diffusion Image Variations, CreativeML OpenRAIL-M; the Hugging Face team's diffusers copy), $VAE_REPO @ $VAE_REV (MIT). Served by mux's server/lab/portrait_server.py." > "$WD/NOTICE"
  h3_folders "$MODEL_ID" "$W" "$BASE" "$VAE" "$YUNET"

  echo "→ the age check's key: tenant lab-checks on this Mac (route vision only, bodies not logged)"
  api PUT /tenants/lab-checks '{"name":"Thread Lab checks (age)","default_route":"vision","status":"active","allowed":["vision"],"log_bodies":false}' >/dev/null
  if [ ! -s "$KEYFILE" ]; then
    (umask 077; api POST /tenants/lab-checks/keys '{"name":"lab-personalive.sh: the portrait server age check"}' | js 'process.stdout.write(j.key)' > "$KEYFILE")
    [ -s "$KEYFILE" ] || { echo "✗ no key for lab-checks"; exit 1; }
    echo "  key written to $KEYFILE (600)"
  fi

  echo "→ tests without the weights"
  MUX_PORTRAIT_YUNET="$(ls "$YUNET"/face_detection_yunet_2023mar.onnx "$COLD/yunet"/face_detection_yunet_2023mar.onnx 2>/dev/null | head -1)" \
    "$VENV/bin/python" "$ROOT/server/lab/test_portrait_server.py" 2>&1 | tail -1 | sed 's/^/  /'

  echo "→ launchd agent"
  agent
  lab_mux
  NOTES="PersonaLive (GVCLab, CVPR 2026; $W_REPO @ ${W_REV%"${W_REV#???????}"}, academic research only) on PyTorch MPS fp16: a portrait animated by a driving face video or a Performer take, 512x512, AI label burned in; subject (fictional | consent_id) required, adults only (the Mac's vision route). server/lab/portrait_server.py, com.mux.lab-portrait, docs/personalive.md."
  lab_register "$MODEL_ID" "$PORT" lab-portrait "PersonaLive (Thread Lab portraits)" $((14 * 1024 * 1024 * 1024)) "$NOTES"
  echo "✓ lab-portrait on :$PORT (opt-in). Next: ./deploy/lab-personalive.sh --measure"
  exit 0
fi

if [ "$MODE" = --measure ]; then
  OUT="$MUX_HOME/logs/lab-portrait-measure"; mkdir -p "$OUT"
  h3_in "$MODEL_ID" "$WEIGHTS"
  for d in "$BASE" "$VAE" "$YUNET"; do n=0; until [ -d "$d" ]; do n=$((n + 1)); [ $n -lt 180 ] || { echo "✗ $d did not come in"; exit 1; }; sleep 10; done; done
  echo "→ a fictional portrait (FLUX.2 klein, :8312): an invented adult, never a real person"
  P="$OUT/portrait.png"
  if [ ! -s "$P" ]; then
    curl -sf -H "content-type: application/json" \
      -d '{"model":"flux2-klein-4b-q4","prompt":"A head-and-shoulders photo portrait of an invented woman in her early thirties with shoulder-length dark brown hair, a calm friendly expression, looking straight at the camera, plain light grey studio background, soft window light, natural skin texture, 85mm lens","size":"768x768","seed":31}' \
      "http://127.0.0.1:8312/v1/images/generations" | node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>require("fs").writeFileSync(process.argv[1],Buffer.from(JSON.parse(s).data[0].b64_json,"base64")))' "$P" \
      || { echo "✗ no portrait from the image server"; exit 1; }
  fi
  echo "→ the driving face: a 6 s Performer take (ARKit tracks), rendered by the scene server (framing face, draft)"
  "$VENV/bin/python" "$ROOT/server/lab/try_portrait.py" take "$OUT/take.json"
  D="$OUT/driving.mp4"
  if [ ! -s "$D" ]; then
    node -e 'const fs=require("fs");fs.writeFileSync(process.argv[2],JSON.stringify({take:JSON.parse(fs.readFileSync(process.argv[1])),size:"512x512",framing:"face",quality:"draft"}))' "$OUT/take.json" "$OUT/perf.json"
    PID=$(curl -sf -H "content-type: application/json" --data-binary "@$OUT/perf.json" http://127.0.0.1:8319/v1/scenes/performances | js 'console.log(j.id)')
    i=0; while :; do
      S=$(curl -sf "http://127.0.0.1:8319/v1/scenes/performances/$PID" | js 'console.log(j.status+(j.error?" "+j.error.message:""))')
      case "$S" in succeeded*) break ;; failed*|cancelled*) echo "✗ the Performer render: $S"; exit 1 ;; esac
      i=$((i + 5)); [ $i -lt 1200 ] || { echo "✗ the Performer render took over 20 minutes"; exit 1; }; sleep 5
    done
    curl -sf -o "$D" "http://127.0.0.1:8319/v1/scenes/performances/$PID/video"
  fi
  echo "  driving: $(du -h "$D" | awk '{print $1}')"
  echo "→ the model alone (96 frames at 16 fps; the agent is stopped so one copy of the weights is in memory)"
  launchctl bootout "gui/$(id -u)/com.mux.lab-portrait" 2>/dev/null || true
  FREE0=$(memory_pressure -Q 2>/dev/null | awk -F': ' '/free percentage/ {print $2}')
  PYTORCH_ENABLE_MPS_FALLBACK=1 /usr/bin/time -l "$VENV/bin/python" "$ROOT/server/lab/portrait_server.py" --bench "$P" "$D" "$OUT/bench.mp4" 96 > "$OUT/bench.log" 2>&1 \
    || { tail -40 "$OUT/bench.log"; echo "✗ the model failed"; agent; exit 1; }
  grep -E '^MUX|maximum resident|Error' "$OUT/bench.log" | sed 's/^/  /'
  echo "  (memory free before: $FREE0)"
  agent
  echo "→ a whole job through the server (fictional subject, the face and age checks, the take rendered, the label)"
  PYTHONUNBUFFERED=1 "$VENV/bin/python" "$ROOT/server/lab/try_portrait.py" job "$P" "$OUT/take.json" --port "$PORT" | tee "$OUT/job.log" | grep '^MUX'
  echo "PNG-portrait-BEGIN"; sips -s format jpeg -s formatOptions 80 -Z 384 "$P" --out "$OUT/portrait-small.jpg" >/dev/null 2>&1; base64 < "$OUT/portrait-small.jpg" | fold -w 160; echo "PNG-portrait-END"
  echo "MP4-bench-BEGIN"; base64 < "$OUT/bench.mp4" | fold -w 160; echo "MP4-bench-END"
  sed -n '/^MP4-job-BEGIN/,/^MP4-job-END/p' "$OUT/job.log"
  tail -5 "$LOG" | sed 's/^/  server: /'
  exit 0
fi

if [ "$MODE" = --railway ]; then
  lab_railway "$MODEL_ID" lab-portrait
  exit 0
fi
echo "usage: $0 [--setup | --measure | --railway]"; exit 2
