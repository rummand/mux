#!/bin/sh
# FastH3 Omni 8-Step V1 on this Mac: FastVideo's own 8-step reference-to-audio-video distill of MiniMax H3, in
# SarthakRawool's MLX 4-bit low-memory build, run by Shuttrr's engine (sarthakrawool/shuttrr, MIT) — model
# `fasth3-omni-8step`, route `video-h3`. A second H3 beside Singularity V2 (video-singularity), with the 2x detail
# decoder: 640x352 → 1280x704, 352x640 → 704x1280. Why, its licence and what to measure: docs/video-h3.md.
# server/video/singularity_server.py, set up by environment, on 127.0.0.1:8332 (launchd com.mux.video-h3); one Shuttrr
# worker per job; no AI mark unless a request asks (`label`). Opt-in: a tenant needs "+video-h3". No fallback route.
#   ./deploy/video-h3.sh             install what is missing (pinned), make room with cold storage if the internal
#                                    disk is short, fetch the weights (pinned, 60.6 GB, every file's SHA-256 checked),
#                                    (re)load the agent, register model, route and cold-storage folder, then two 4 s
#                                    test clips (352x640 and 640x352, both drawn 2x) from a FLUX.2 klein reference
#   ./deploy/video-h3.sh --no-test   the same without the test clips
#   ./deploy/video-h3.sh --railway   also on Railway's mux: route video-h3 → mac-studio/fasth3-omni-8step, for the
#                                    tenants in H3_TENANTS (default: thread)
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
CODE="$MUX_HOME/src/shuttrr"
VENV="$MUX_HOME/singularity-venv"       # the same engine and pin as video-singularity: one venv for both
HOME_DIR="$MUX_HOME/shuttrr-h3-home"     # its own Shuttrr config (video-singularity's names only its model)
PORT=8332
LABEL=com.mux.video-h3
MODEL_ID=fasth3-omni-8step
ROUTE=video-h3
SHUTTER_ID=fasth3-omni-8step-4bit
SHUTTRR_REPO=https://github.com/sarthakrawool/shuttrr.git
SHUTTRR_REV=22a8b6c0a2577c2caa465790b948eb7c74da76d6   # as video-singularity.sh
WEIGHTS_REPO=SarthakRawool/FastH3-Omni-8-Step-V1-MLX-4bit-LowMem
WEIGHTS_REV=aeb9cadcaff87a2781fdbc6ff9c34919c84c6b07
WEIGHTS="$M/fasth3-omni-8step-v1-mlx-4bit-lowmem"
TEST=1 RAILWAY=
while [ $# -gt 0 ]; do
  case "$1" in --no-test) TEST= ;; --railway) RAILWAY=1 ;; *) echo "unknown flag $1"; exit 2 ;; esac
  shift
done
PY=/opt/homebrew/bin/python3.11
[ -x "$PY" ] || { echo "Python 3.11 is needed (brew install python@3.11)"; exit 1; }

echo "→ Shuttrr at ${SHUTTRR_REV%"${SHUTTRR_REV#????????}"} (MIT) in $CODE, its engine in $VENV"
[ -d "$CODE/.git" ] || git clone -q "$SHUTTRR_REPO" "$CODE"
if [ "$(git -C "$CODE" rev-parse HEAD)" != "$SHUTTRR_REV" ]; then git -C "$CODE" fetch -q origin; git -C "$CODE" checkout -q "$SHUTTRR_REV"; fi
[ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
"$VENV/bin/pip" install -q -e "$CODE[mlx]" pillow
NEEDS=$("$VENV/bin/python" -c "from shutter.core.catalog import CATALOG; print(' '.join(CATALOG['$SHUTTER_ID']['needs']))")
# shellcheck disable=SC2086
"$VENV/bin/pip" install -q $NEEDS 'tokenizers<1'   # 1.0 dropped Tokenizer.encode, which Shuttrr calls

echo "→ weights (pinned, 60.6 GB with the x2 decoder): $WEIGHTS_REPO"
SUMS="$MUX_HOME/logs/fasth3-omni.sha256"
"$VENV/bin/python" -c "
from shutter.core.pinned_files import FASTH3_OMNI as P
assert P['revision'] == '$WEIGHTS_REV', 'Shuttrr pins another revision: ' + P['revision']
print('\n'.join(f\"{f['sha256']}  {f['path']}\" for f in P['files']))" > "$SUMS"
HAVE_GB=$(du -sg "$WEIGHTS" 2>/dev/null | awk '{ print $1 }')
h3_room $((61 - ${HAVE_GB:-0} + 25))   # 25 GB kept free beside it (mux's diskReserveGb)
h3_hf_fetch "$WEIGHTS_REPO" "$WEIGHTS_REV" "$WEIGHTS"
h3_sha_check "$WEIGHTS" "$SUMS"
[ -d "$WEIGHTS/x2" ] || { echo "✗ no x2/ decoder in the weights"; exit 1; }
echo "  $(du -sh "$WEIGHTS" | awk '{print $1}') on disk"
cat > "$HOME_DIR.json.tmp" <<CFG
{"models": {"$SHUTTER_ID": {"adapter": "fasth3", "dir": "$WEIGHTS"}}}
CFG
mkdir -p "$HOME_DIR" && mv "$HOME_DIR.json.tmp" "$HOME_DIR/config.json"

echo "→ tests (stand-in worker, no weights)"
"$VENV/bin/python" "$ROOT/server/video/test_h3_omni_server.py" 2>/dev/null | tail -1
"$VENV/bin/python" "$ROOT/server/video/test_singularity_server.py" 2>/dev/null | tail -1

echo "→ launchd agent $LABEL"
h3_agent "$LABEL" "$PORT" "$MUX_HOME/logs/video-h3.log" "$VENV/bin/python" "$ROOT/server/video/singularity_server.py" -- \
  MUX_SINGULARITY_PORT=$PORT MUX_SINGULARITY_MODEL=$MODEL_ID MUX_SINGULARITY_ROUTE=$ROUTE MUX_SINGULARITY_DIR="$WEIGHTS" \
  MUX_SINGULARITY_HOME="$HOME_DIR" MUX_SINGULARITY_SHUTTER_MODEL=$SHUTTER_ID MUX_SINGULARITY_STEPS=8 \
  MUX_SINGULARITY_X2=auto MUX_SINGULARITY_X2_FREE_GB=8 MUX_SINGULARITY_FACE_FIX=off \
  MUX_SINGULARITY_SIZES=640x352,352x640 MUX_SINGULARITY_DEFAULT_SIZE=640x352 MUX_SINGULARITY_MIN_FREE_GB=24 \
  MUX_SINGULARITY_WHAT="FastH3 Omni" MUX_SINGULARITY_DEPLOY=deploy/video-h3.sh MUX_SINGULARITY_LABEL=$LABEL

echo "→ model $MODEL_ID (opt-in), route $ROUTE, cold storage"
NOTES="FastH3 Omni 8-Step V1 (FastVideo's 8-step Ref2VA distill of MiniMax H3; SarthakRawool's MLX 4-bit low-memory build; MiniMax H3 Community License: keep LICENSE/NOTICE, outputs may not train other models, show MiniMax H3 in commercial products) via Shuttrr (MIT) in MLX: a clip with its own soundtrack from 1-9 reference pictures and a prompt, 8 steps, 640x352 or 352x640, drawn 2x (1280x704 / 704x1280) when the Mac has room, 1-10 s. One Shuttrr worker per job (com.mux.video-h3, :$PORT). No AI mark unless asked (label). Opt-in: +$ROUTE. docs/video-h3.md"
h3_register "$MODEL_ID" "$PORT" "$ROUTE" "FastH3 Omni 8-Step (video-h3; opt-in)" 22000000000 "$NOTES" \
  "Reference video with sound (FastH3 Omni 8-step, MiniMax H3 in MLX): 1-9 reference pictures and a prompt in H3's format, 640x352 or 352x640 drawn 2x, 1-10 s; no AI mark unless asked (label). Opt-in (+video-h3); no fallback. docs/video-h3.md"
h3_folders "$MODEL_ID" "$WEIGHTS"

if [ -n "$RAILWAY" ]; then
  echo "→ Railway mux"
  h3_railway "$MODEL_ID" "$ROUTE" "Reference video with sound (FastH3 Omni 8-step on the Mac): 1-9 reference pictures, 640x352 / 352x640 drawn 2x, 1-10 s; no AI mark unless asked. Opt-in (+video-h3); no fallback. docs/video-h3.md"
fi

[ -n "$TEST" ] || { echo "✓ video-h3: $MODEL_ID on :$PORT (no test clips)"; exit 0; }
h3_reference
echo "→ two 4 s test clips in H3's prompt format, straight from the server (each loads the model: minutes)"
h3_clip "$PORT" "$ROUTE" 352x640 4 video-h3-test-portrait '{"x2":true}'
h3_clip "$PORT" "$ROUTE" 640x352 4 video-h3-test-landscape '{"x2":true}'
echo "  record the times and peaks in docs/video-h3.md (Measured)"
echo "✓ video-h3: $MODEL_ID on :$PORT — POST /v1/videos/generations with model video-h3 (opt-in tenants only)"
