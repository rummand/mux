#!/bin/sh
# MAGI-2 preview on this Mac (Sand AI, Apache-2.0; audio decoder under the Stability AI Community License) — model
# `magi-2-preview`, route `video-magi-2`. Owner, 2026-12-27: "Download magi2 to mux" and "Also install on mux and
# expose in Thread". Text to a 10 s clip with its own 44.1 kHz stereo sound, made together with the picture.
# Licences, what it is, what was measured: docs/video-magi-2.md.
#
# Sand AI's release (sand-ai/MAGI-2-preview, 307 GB) is for 8 Hopper GPUs. mux runs SarthakRawool's MLX build of it
# (SarthakRawool/MAGI-2-preview-MLX-LowMem @30ac98b, 124.7 GB: the MoE experts NVFP4 as colinb83 repacked them,
# everything else bf16 and byte-identical to Sand AI's) through Shuttrr's magi2 adapter (sarthakrawool/shuttrr
# @22a8b6c, MIT; the same engine and venv as video-h3 and video-singularity). Shuttrr streams one transformer layer at a
# time from the SSD, so the 67 GB transformer never sits in memory at once.
# server/video/magi2_server.py on 127.0.0.1:8348 (launchd com.mux.video-magi-2): one Shuttrr worker per job.
# Opt-in (+video-magi-2). No fallback.
#   ./deploy/video-magi2.sh                  download to the external drive (h3_fetch; every file's SHA-256 checked
#                                            against Shuttrr's pins), install, register, one test clip
#   ./deploy/video-magi2.sh --download-only  only the download and the SHA-256 check (nothing installed)
#   ./deploy/video-magi2.sh --no-test        without the test clip
#   ./deploy/video-magi2.sh --railway        also on Railway: route video-magi-2, for the tenants in H3_TENANTS
#                                            (default thread)
#   TEST_SIZE=448x256 TEST_STEPS=30          the test clip's size and steps (default 448x256, 30; 896x512 at 50 takes ~7 h)
#   ./deploy/video-magi2.sh --print-clip   print the last test clip (~/.mux/logs/video-magi-2-test.mp4) as base64 between
#                                            CLIP-BEGIN / CLIP-END, to read it back through the job's log; nothing else
# mux-lane: gpu; --download-only=download; --print-clip=light
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
CODE="$MUX_HOME/src/shuttrr"
VENV="$MUX_HOME/singularity-venv"        # video-h3's engine and pin: one venv
HOME_DIR="$MUX_HOME/shuttrr-magi2-home"  # its own Shuttrr config
PORT=8348
LABEL=com.mux.video-magi-2
MODEL_ID=magi-2-preview
ROUTE=video-magi-2
SHUTTER_ID=magi2-preview
SHUTTRR_REPO=https://github.com/sarthakrawool/shuttrr.git
SHUTTRR_REV=22a8b6c0a2577c2caa465790b948eb7c74da76d6   # as video-h3.sh; its catalog pins the MAGI-2 build below
WEIGHTS_REPO=SarthakRawool/MAGI-2-preview-MLX-LowMem
WEIGHTS_REV=30ac98b02cedeb971a6e5e7bc942f6d9e5efee06
WEIGHTS="$M/magi-2-preview-mlx-lowmem"
NEED_GB=125
PRINT_CLIP= TEST=1 RAILWAY= DL_ONLY=
while [ $# -gt 0 ]; do
  case "$1" in --print-clip) PRINT_CLIP=1 ;; --no-test) TEST= ;; --railway) RAILWAY=1 ;; --download-only) DL_ONLY=1 ;; *) echo "unknown flag $1"; exit 2 ;; esac
  shift
done
if [ -n "$PRINT_CLIP" ]; then
  clip="$MUX_HOME/logs/video-magi-2-test.mp4"
  [ -s "$clip" ] || { echo "✗ no test clip at $clip"; exit 1; }
  echo "  $clip: $(wc -c < "$clip" | tr -d ' ') bytes, sha256 $(shasum -a 256 "$clip" | cut -c1-64)"
  echo "CLIP-BEGIN video-magi-2-test.mp4"; base64 -i "$clip" | fold -w 120; echo "CLIP-END"
  exit 0
fi
PY=/opt/homebrew/bin/python3.11
[ -x "$PY" ] || { echo "Python 3.11 is needed (brew install python@3.11)"; exit 1; }

echo "→ Shuttrr at ${SHUTTRR_REV%"${SHUTTRR_REV#????????}"} (MIT) in $CODE, its engine in $VENV"
[ -d "$CODE/.git" ] || git clone -q "$SHUTTRR_REPO" "$CODE"
if [ "$(git -C "$CODE" rev-parse HEAD)" != "$SHUTTRR_REV" ]; then git -C "$CODE" fetch -q origin; git -C "$CODE" checkout -q "$SHUTTRR_REV"; fi
[ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
"$VENV/bin/pip" install -q -e "$CODE[mlx]" pillow
NEEDS=$("$VENV/bin/python" -c "from shutter.core.catalog import CATALOG; print(' '.join(CATALOG['$SHUTTER_ID']['needs']))")
# shellcheck disable=SC2086
"$VENV/bin/pip" install -q $NEEDS 'tokenizers<1'

echo "→ weights (pinned, 124.7 GB): $WEIGHTS_REPO @ ${WEIGHTS_REV%"${WEIGHTS_REV#????????}"}"
SUMS="$MUX_HOME/logs/magi2-preview.sha256"
"$VENV/bin/python" -c "
from shutter.core.pinned_files import MAGI2_PREVIEW as P
assert P['revision'] == '$WEIGHTS_REV', 'Shuttrr pins another revision: ' + P['revision']
print('\n'.join(f\"{f['sha256']}  {f['path']}\" for f in P['files'] if f.get('sha256')))" > "$SUMS"
echo "  $(wc -l < "$SUMS" | tr -d ' ') files with a pinned SHA-256 (Hugging Face gives none for the 9 small text files)"
if [ ! -d "$WEIGHTS" ] && drive_online && [ ! -f "$COLD/$(basename "$WEIGHTS")/shuttrr.json" ]; then
  HAVE=$(du -sg "$COLD/$(basename "$WEIGHTS")" 2>/dev/null | awk '{print $1}')
  LEFT=$((NEED_GB - ${HAVE:-0}))
  [ "$(free_gb "$DRIVE")" -ge "$LEFT" ] || { echo "✗ the external drive has $(free_gb "$DRIVE") GB free and the download needs $LEFT GB more: make room on the drive (docs/cold-storage.md)"; exit 1; }
fi
T0=$(date +%s)
h3_fetch "$WEIGHTS_REPO" "$WEIGHTS_REV" "$WEIGHTS" --exclude 'samples/*'
echo "  downloaded in $(( $(date +%s) - T0 )) s"
h3_sha_check "$FETCHED" "$SUMS"
for f in LICENSE NOTICE shuttrr.json; do [ -s "$FETCHED/$f" ] || { echo "✗ $f is missing from the download"; exit 1; }; done
echo "  $(du -sh "$FETCHED" | awk '{print $1}') at $FETCHED"
h3_folders "$MODEL_ID" "$WEIGHTS"
[ -z "$DL_ONLY" ] || { echo "✓ MAGI-2 preview downloaded and checked ($FETCHED); nothing installed (--download-only)"; exit 0; }

cat > "$HOME_DIR.json.tmp" <<CFG
{"models": {"$SHUTTER_ID": {"adapter": "magi2", "dir": "$WEIGHTS"}}}
CFG
mkdir -p "$HOME_DIR" && mv "$HOME_DIR.json.tmp" "$HOME_DIR/config.json"

echo "→ tests (stand-in worker, no weights)"
"$VENV/bin/python" "$ROOT/server/video/test_magi2_server.py" 2>&1 | tail -1

echo "→ launchd agent $LABEL"
h3_agent "$LABEL" "$PORT" "$MUX_HOME/logs/video-magi-2.log" "$VENV/bin/python" "$ROOT/server/video/magi2_server.py" -- \
  MUX_SINGULARITY_PORT=$PORT MUX_SINGULARITY_MODEL=$MODEL_ID MUX_SINGULARITY_ROUTE=$ROUTE MUX_SINGULARITY_DIR="$WEIGHTS" \
  MUX_SINGULARITY_HOME="$HOME_DIR" MUX_SINGULARITY_SHUTTER_MODEL=$SHUTTER_ID MUX_SINGULARITY_STEPS=50 \
  MUX_SINGULARITY_MIN_FREE_GB=24 MUX_SINGULARITY_TIMEOUT_S=10800 \
  MUX_SINGULARITY_WHAT="MAGI-2 preview" MUX_SINGULARITY_DEPLOY=deploy/video-magi2.sh MUX_SINGULARITY_LABEL=$LABEL

echo "→ model $MODEL_ID (opt-in), route $ROUTE, cold storage"
NOTES="MAGI-2 preview (Sand AI, Apache-2.0; audio decoder Stable Audio Open 1.0 under the Stability AI Community License; SarthakRawool's MLX build, experts NVFP4) via Shuttrr (MIT) in MLX: text to a 10 s clip at 12.5 fps with its own 44.1 kHz stereo sound, width and height multiples of 16 from 128 to 1088, 50 steps by default, one transformer layer streamed from the SSD at a time. com.mux.video-magi-2, :$PORT. No AI mark unless asked (label). Opt-in: +$ROUTE. docs/video-magi-2.md"
h3_register "$MODEL_ID" "$PORT" "$ROUTE" "MAGI-2 preview (video-magi-2; opt-in)" 124722777676 "$NOTES" \
  "Text to video with sound (MAGI-2 preview, Sand AI, MLX via Shuttrr): a prompt, 10 s at 12.5 fps, up to 1088 px on the long side, slow (tens of minutes); no AI mark unless asked (label). Opt-in (+video-magi-2); no fallback. docs/video-magi-2.md"
h3_folders "$MODEL_ID" "$WEIGHTS"

if [ -n "$RAILWAY" ]; then
  echo "→ Railway mux"
  h3_railway "$MODEL_ID" "$ROUTE" "Text to video with sound (MAGI-2 preview on the Mac, Shuttrr): 10 s at 12.5 fps, up to 1088 px, slow; no AI mark unless asked. Opt-in (+video-magi-2); no fallback. docs/video-magi-2.md"
fi

[ -n "$TEST" ] || { echo "✓ video-magi-2: $MODEL_ID on :$PORT (no test clip)"; exit 0; }
h3_in "$MODEL_ID" "$WEIGHTS"
SIZE=${TEST_SIZE:-448x256}
echo "→ one 10 s test clip at $SIZE, ${TEST_STEPS:-30} steps, through the server (tens of minutes)"
magi2_clip() {
  out="$MUX_HOME/logs/video-magi-2-test.mp4"; rm -f "$out"
  body=$(node -e 'console.log(JSON.stringify({model:"video-magi-2",prompt:process.argv[1],size:process.argv[2],steps:Number(process.argv[3]),seed:7,label:{}}))' \
    "A fictional adult woman in her thirties with shoulder-length dark hair, in a cream linen dress, walks slowly through a modern glass pavilion at golden hour. Low warm sunlight comes through the tall glass walls and throws long shadows across the polished concrete floor; the camera tracks beside her at walking pace. Soft ambient sound: her footsteps on concrete, a light breeze outside the glass, distant birds." \
    "$SIZE" "${TEST_STEPS:-30}")
  id=$(curl -sf -H "content-type: application/json" -d "$body" "http://127.0.0.1:$PORT/v1/videos/generations" | js 'console.log(j.id)')
  t0=$(date +%s)
  while :; do
    S=$(curl -sf "http://127.0.0.1:$PORT/v1/videos/$id" | js 'console.log(j.status+" "+Math.round(j.progress*100)+"%"+(j.error?" "+j.error.message:"")+(j.stats?" — "+Object.entries(j.stats).map(([k,v])=>k+" "+v).join(", "):""))')
    case "$S" in succeeded*) echo "  $S"; break ;; failed*|cancelled*) echo "✗ $S"; exit 1 ;; esac
    [ $(( $(date +%s) - t0 )) -lt 14400 ] || { echo "✗ not done after 4 hours ($S)"; exit 1; }
    printf '  %s, %s s\n' "$S" "$(( $(date +%s) - t0 ))"; sleep 60
  done
  curl -sf -o "$out" "http://127.0.0.1:$PORT/v1/videos/$id/content"
  echo "  wrote $out in $(( $(date +%s) - t0 )) s: $(ffprobe -v error -show_entries stream=codec_type,width,height,sample_rate,channels -of csv=p=0 "$out" | tr '\n' ' ')"
}
magi2_clip
echo "  record the time and peak in docs/video-magi-2.md (Measured)"
echo "✓ video-magi-2: $MODEL_ID on :$PORT — POST /v1/videos/generations with model video-magi-2 (opt-in tenants only)"
