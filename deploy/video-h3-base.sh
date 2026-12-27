#!/bin/sh
# The full base MiniMax H3 Ref2VA on this Mac (not pruned, not distilled: the released schedule), as Sawfwair's MLX
# int8 package, run by mere.run's native Swift/MLX engine (sawfwair/mere-run, Apache-2.0) — model
# `minimax-h3-base-ref2va`, route `video-h3-base`. Owner, 2026-12-25: "We want to download a full h3 base".
# Why, its licence, the comparison plan and expected times: docs/video-h3-base.md.
# server/video/h3_base_server.py on 127.0.0.1:8333 (launchd com.mux.video-h3-base) runs one `mere.run video generate`
# per job; no AI mark unless a request asks (`label`). Opt-in: a tenant needs "+video-h3-base". No fallback route.
# The weights are downloaded to the external drive (owner's rule); mux copies them in when the model is asked for.
#   ./deploy/video-h3-base.sh             build mere.run (pinned; Xcode needed, ~15-30 min the first time), make room with
#                                         cold storage if the internal disk is short, fetch the weights (pinned, 70.9 GB,
#                                         every file's SHA-256 checked), (re)load the agent, register model, route and
#                                         cold-storage folder, a 22-frame 256x160 smoke straight from mere.run, then one
#                                         4 s 512x320 clip through the server (~30 min)
#   ./deploy/video-h3-base.sh --no-test   the same without the smoke and the clip
#   ./deploy/video-h3-base.sh --download-only  only make room and fetch the weights (every SHA-256 checked): no mere.run
#                                         build, no agent, no model or route, no test. Run again without it to finish.
#   ./deploy/video-h3-base.sh --railway   also on Railway's mux: route video-h3-base → mac-studio/<model>, for the
#                                         tenants in H3_TENANTS (default: thread)
#   ./deploy/video-h3-base.sh --original  also download MiniMax's official BF16 Ref2VA (MiniMaxAI/MiniMax-H3, Ref2VA/
#                                         only, ~144 GB) straight onto the cold-storage drive, as an archive; not run
# mux-lane: gpu; --download-only=download
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
PORT=8333
LABEL=com.mux.video-h3-base
MODEL_ID=minimax-h3-base-ref2va
ROUTE=video-h3-base
WEIGHTS_REPO=Sawfwair/MiniMax-H3-Ref2VA-MLX-8bit
WEIGHTS_REV=61dc387ef1a7166425cdacd63c2340598dcc364f   # the revision mere.run 8fbe433 pins for video-minimax-h3-ref2va-mlx
WEIGHTS="$M/minimax-h3-ref2va-mlx-8bit"
ORIGINAL_REPO=MiniMaxAI/MiniMax-H3
ORIGINAL_REV=ec19cc6daf5d8add9417c18e86b6b58cc6c55027  # the source revision mere.run pins
TEST=1 RAILWAY= ORIGINAL= DOWNLOAD_ONLY=
while [ $# -gt 0 ]; do
  case "$1" in --download-only) DOWNLOAD_ONLY=1 ;; --no-test) TEST= ;; --railway) RAILWAY=1 ;; --original) ORIGINAL=1 ;; *) echo "unknown flag $1"; exit 2 ;; esac
  shift
done
. "$(dirname "$0")/h3/mere-run.sh"   # MERE_REV, mere_build: builds ~/.mux/mere-run/bin/mere.run once per pin

if [ -z "$DOWNLOAD_ONLY" ]; then
  echo "→ mere.run at ${MERE_REV%"${MERE_REV#????????}"} (Apache-2.0)"
  mere_build
fi

echo "→ weights (pinned, 70.9 GB): $WEIGHTS_REPO"
h3_fetch "$WEIGHTS_REPO" "$WEIGHTS_REV" "$WEIGHTS"
h3_sha_check "$FETCHED" "$FETCHED/SHA256SUMS"
echo "  $(du -sh "$FETCHED" | awk '{print $1}') in $FETCHED"
[ -z "$DOWNLOAD_ONLY" ] || { echo "✓ H3 base weights downloaded and checked in $FETCHED (--download-only: nothing built, loaded or registered)"; exit 0; }

PYBIN="$MUX_HOME/singularity-venv/bin/python"   # numpy and Pillow; any Python with both does
[ -x "$PYBIN" ] || { PYBIN=/opt/homebrew/bin/python3.11; "$PYBIN" -c 'import numpy, PIL' 2>/dev/null || { echo "✗ numpy and Pillow are needed: run deploy/video-singularity.sh or deploy/video-h3.sh first"; exit 1; }; }
echo "→ tests (stand-in mere.run, no weights)"
"$PYBIN" "$ROOT/server/video/test_h3_base_server.py" 2>/dev/null | tail -1

echo "→ launchd agent $LABEL"
h3_agent "$LABEL" "$PORT" "$MUX_HOME/logs/video-h3-base.log" "$PYBIN" "$ROOT/server/video/h3_base_server.py" -- \
  MUX_SINGULARITY_PORT=$PORT MUX_SINGULARITY_MODEL=$MODEL_ID MUX_SINGULARITY_ROUTE=$ROUTE MUX_SINGULARITY_DIR="$WEIGHTS" \
  MUX_SINGULARITY_WHAT="H3 Base" MUX_SINGULARITY_DEPLOY=deploy/video-h3-base.sh MUX_SINGULARITY_LABEL=$LABEL \
  MUX_MERE_RUN="$MERE" MUX_MERE_MODELS="$MERE_MODELS" MUX_H3_ACCELERATION=maximum MUX_SINGULARITY_TIMEOUT_S=10800

echo "→ model $MODEL_ID (opt-in), route $ROUTE, cold storage"
NOTES="MiniMax H3 Ref2VA, the full base (not pruned, not distilled; Sawfwair's MLX affine int8 conversion of Comfy-Org's int8 ConvRot, @61dc387; MiniMax H3 Community License: keep LICENSE/NOTICE, outputs may not train other models, show MiniMax H3 in commercial products) via mere.run (Apache-2.0) in Swift/MLX: a clip with its own soundtrack from 1-9 reference pictures and a prompt, the released schedule, 512x320 / 320x512 (256x160 smoke, 864x480 slow), 1-10 s; ~30 min for 5 s at 512x320. One mere.run per job (com.mux.video-h3-base, :$PORT). No AI mark unless asked (label). Opt-in: +$ROUTE. docs/video-h3-base.md"
h3_register "$MODEL_ID" "$PORT" "$ROUTE" "MiniMax H3 Base Ref2VA (video-h3-base; opt-in)" 64000000000 "$NOTES" \
  "Reference video with sound from the full base MiniMax H3 Ref2VA (int8, mere.run): 1-9 reference pictures and a prompt in H3's format, 512x320 or 320x512, 1-10 s, slow (~30 min for 5 s); no AI mark unless asked (label). Opt-in (+video-h3-base); no fallback. docs/video-h3-base.md"
h3_folders "$MODEL_ID" "$WEIGHTS"

if [ -n "$RAILWAY" ]; then
  echo "→ Railway mux"
  h3_railway "$MODEL_ID" "$ROUTE" "Reference video with sound (full base MiniMax H3 Ref2VA on the Mac, mere.run): 1-9 reference pictures, 512x320 / 320x512, 1-10 s, slow; no AI mark unless asked. Opt-in (+video-h3-base); no fallback. docs/video-h3-base.md"
fi

if [ -n "$ORIGINAL" ]; then
  echo "→ MiniMax's official BF16 Ref2VA ($ORIGINAL_REPO @ ${ORIGINAL_REV%"${ORIGINAL_REV#????????}"}, Ref2VA/ only, ~144 GB) onto the drive, as an archive"
  drive_online || { echo "✗ the cold storage drive ($DRIVE) is not connected"; exit 1; }
  ARCHIVE="$COLD/archive/minimax-h3-official-ref2va-bf16"
  mkdir -p "$ARCHIVE"
  HAVE_GB=$(du -sg "$ARCHIVE" 2>/dev/null | awk '{ print $1 }')
  [ "$(free_gb "$DRIVE")" -ge $((145 - ${HAVE_GB:-0} + 20)) ] || { echo "✗ the drive has $(free_gb "$DRIVE") GB free; ~$((145 - ${HAVE_GB:-0})) GB to fetch and 20 GB kept free"; exit 1; }
  # gated on the Hub: accept the licence on huggingface.co/MiniMaxAI/MiniMax-H3 and `hf auth login` once if it refuses
  hf download "$ORIGINAL_REPO" --revision "$ORIGINAL_REV" --include "Ref2VA/*" --local-dir "$ARCHIVE" >/dev/null
  hf download "$ORIGINAL_REPO" LICENSE README.md --revision "$ORIGINAL_REV" --local-dir "$ARCHIVE" >/dev/null
  echo "  $(du -sh "$ARCHIVE" | awk '{print $1}') in $ARCHIVE (not registered with mux: an archive; cold storage never moves it)"
fi

[ -n "$TEST" ] || { echo "✓ video-h3-base: $MODEL_ID on :$PORT (no test)"; exit 0; }
h3_reference
[ -d "$WEIGHTS" ] || { h3_room $((71 + 25)); h3_in "$MODEL_ID" "$WEIGHTS"; }
echo "→ smoke: 22 frames at 256x160 straight from mere.run (proves the engine reads the folder; a few minutes)"
T0=$(date +%s)
MERERUN_MODELS_DIR="$MERE_MODELS" HF_HUB_OFFLINE=1 "$MERE" video generate --model-root "$WEIGHTS" --reference "image:$REF" \
  --num-frames 22 --width 256 --height 160 --seed 7 --h3-acceleration maximum --output "$MUX_HOME/logs/video-h3-base-smoke.mp4" \
  -- "$H3_SQUAT_PROMPT" 2>"$MUX_HOME/logs/video-h3-base-smoke.log" >/dev/null \
  || { echo "✗ smoke failed: tail $MUX_HOME/logs/video-h3-base-smoke.log"; tail -5 "$MUX_HOME/logs/video-h3-base-smoke.log"; exit 1; }
echo "  smoke: $(( $(date +%s) - T0 )) s → $MUX_HOME/logs/video-h3-base-smoke.mp4"
echo "→ one 4 s clip at 512x320 in H3's prompt format, through the server (~30 min)"
h3_clip "$PORT" "$ROUTE" 512x320 4 video-h3-base-test
echo "  record the times and peaks in docs/video-h3-base.md (Measured)"
echo "✓ video-h3-base: $MODEL_ID on :$PORT — POST /v1/videos/generations with model video-h3-base (opt-in tenants only)"
