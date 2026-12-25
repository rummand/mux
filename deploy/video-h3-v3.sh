#!/bin/sh
# MiniMax H3 Singularity V3 on this Mac (DataifyResearch / AIGC-Singularity: a fine-tune of the full base Ref2VA with
# FL2VA layers merged in; not distilled, so it runs the base's released schedule) — model `minimax-h3-singularity-v3`,
# route `video-h3-v3`. Owner, 2026-12-25: "Add Singularity V3 too". Its card's notes, its licence, its own evaluation:
# docs/video-h3-v3.md. `video-singularity` (V2) stays as it is, for the comparison.
#
# V3 is published for ComfyUI. mux converts its unpruned int8 ConvRot transformer with mere.run's own converter (the one
# that made the base package) into MLX affine int8/group-64, and runs it with mere.run beside the base package's text
# encoder, tokenizer and VAEs (unchanged by V3; symlinked, so cold storage moves the two folders together). The base's
# AdaLN cache is bound to the base transformer and is not used: mux builds V3's own (`mere.run model optimize`), and
# mere.run computes AdaLN live if that pack is missing or does not match.
# server/video/h3_base_server.py on 127.0.0.1:8334 (launchd com.mux.video-h3-v3). Opt-in (+video-h3-v3). No fallback.
#   ./deploy/video-h3-v3.sh             needs the base (./deploy/video-h3-base.sh first): fetches V3's int8 file (34 GB,
#                                       SHA-256 checked; onto the drive when the internal disk is short), converts it
#                                       (CPU, ~45 GB of memory, tens of minutes; needs uv), checks the result against the
#                                       base's tensor layout, builds V3's AdaLN cache, a 22-frame 256x160 smoke, installs,
#                                       registers, then a 4 s 512x320 clip through the server
#   ./deploy/video-h3-v3.sh --no-test   without the smoke and the clip
#   ./deploy/video-h3-v3.sh --railway   also on Railway: route video-h3-v3, for the tenants in H3_TENANTS (default thread)
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
. "$(dirname "$0")/h3/mere-run.sh"
PORT=8334
LABEL=com.mux.video-h3-v3
MODEL_ID=minimax-h3-singularity-v3
ROUTE=video-h3-v3
BASE_ID=minimax-h3-base-ref2va
BASE="$M/minimax-h3-ref2va-mlx-8bit"
V3_REPO=DataifyResearch/Minimax-h3_Singularity_V3
V3_REV=6a071b1cab44c5ace5b611644673683005d42653
V3_FILE=Minimax-h3_Singularity_ref2va_v3_int8.safetensors
V3_SHA=ad57a3e799d568194193c5035a0f947140b2630f0ed9125465d0b95338527c48   # the Hub's LFS SHA-256 at that revision
V3_BYTES=34004507622
V3="$M/minimax-h3-singularity-v3-mlx-8bit"
TEST=1 RAILWAY=
while [ $# -gt 0 ]; do
  case "$1" in --no-test) TEST= ;; --railway) RAILWAY=1 ;; *) echo "unknown flag $1"; exit 2 ;; esac
  shift
done
command -v uv >/dev/null || { echo "uv is needed for the converter (brew install uv)"; exit 1; }

echo "→ mere.run at ${MERE_REV%"${MERE_REV#????????}"}"
mere_build

echo "→ the base package (text encoder, tokenizer, VAEs; and the layout V3's conversion is checked against)"
if [ ! -f "$BASE/transformer.safetensors" ]; then
  if api GET /storage | js 'process.exit(j.folders.some(f=>f.models.includes("'"$BASE_ID"'")&&f.state==="external")?0:1)'; then
    echo "  the base is on the drive: bringing it in"
    api POST "/storage/models/$BASE_ID/in" '{}' >/dev/null
    T0=$(date +%s); until [ -f "$BASE/transformer.safetensors" ]; do [ $(( $(date +%s) - T0 )) -lt 3600 ] || { echo "✗ the base is not in after an hour"; exit 1; }; sleep 15; done
  else
    echo "✗ no base package at $BASE: run ./deploy/video-h3-base.sh first"; exit 1
  fi
fi
ls "$BASE"/.mux-sha-ok-* >/dev/null 2>&1 || { echo "✗ the base package was never SHA-checked: run ./deploy/video-h3-base.sh"; exit 1; }

if [ ! -f "$V3/transformer.safetensors" ]; then
  echo "→ V3's int8 ConvRot transformer ($V3_REPO @ ${V3_REV%"${V3_REV#????????}"}, 34.0 GB)"
  # where it goes: the internal disk if it also has room for the converted file, else the drive (as an archive)
  if [ "$(free_gb "$M")" -ge $((34 + 40 + 25)) ]; then SRC="$MUX_HOME/downloads/singularity-v3"
  elif drive_online; then SRC="$COLD/archive/singularity-v3-source"; echo "  the internal disk is short: downloading onto the drive"
  else SRC="$MUX_HOME/downloads/singularity-v3"; h3_room $((34 + 40 + 25)); fi
  mkdir -p "$SRC"
  hf download "$V3_REPO" "$V3_FILE" LICENSE NOTICE README.md --revision "$V3_REV" --local-dir "$SRC" >/dev/null
  [ "$(stat -f %z "$SRC/$V3_FILE")" = "$V3_BYTES" ] || { echo "✗ $V3_FILE has the wrong size: delete it and run again"; exit 1; }
  printf '%s  %s\n' "$V3_SHA" "$V3_FILE" > "$SRC/SHA256SUMS.mux"
  h3_sha_check "$SRC" "$SRC/SHA256SUMS.mux"

  echo "→ converting (mere.run's convert_minimax_h3_convrot.py through deploy/h3/convert-singularity-v3.py; CPU)"
  h3_room $((40 + 25))
  AVAIL=$(vm_stat | awk '/page size of/ {p=$8} /Pages (free|inactive|purgeable|speculative)/ {gsub("\\.","",$NF); n+=$NF} END {printf "%d", n*p/1073741824}')
  [ "$AVAIL" -ge 45 ] || { echo "✗ the converter holds the whole 36 GB output in memory and macOS can give $AVAIL GB now: let other models go (GET /api/admin/memory) and run again"; exit 1; }
  PART="$V3.partial"
  rm -rf "$PART"; mkdir -p "$PART"
  T0=$(date +%s)
  uv run --script "$ROOT/deploy/h3/convert-singularity-v3.py" --mere "$MERE_SRC" --source "$SRC/$V3_FILE" \
    --output "$PART/transformer.safetensors" --base "$BASE/transformer.safetensors" 2>&1 | tee "$MUX_HOME/logs/video-h3-v3-convert.log"
  [ -f "$PART/transformer.conversion.json" ] && grep -q '✓' "$MUX_HOME/logs/video-h3-v3-convert.log" || { echo "✗ the conversion failed: see $MUX_HOME/logs/video-h3-v3-convert.log"; exit 1; }
  echo "  converted in $(( $(date +%s) - T0 )) s"
  for f in config.json text_encoder.safetensors tokenizer.json tokenizer_config.json video_vae.safetensors audio_vae.safetensors; do
    ln -s "$BASE/$f" "$PART/$f"
  done
  cp "$SRC/LICENSE" "$SRC/NOTICE" "$PART/"
  cp "$SRC/README.md" "$PART/README.singularity-v3.md"
  cat > "$PART/MODIFICATIONS.md" <<MOD
# Modifications to MiniMax H3 (Singularity V3, as run by mux)

These files are MODIFIED versions of the MiniMax H3 Works, used under the MiniMax H3 Community License Agreement in
\`LICENSE\` and \`NOTICE\`.

- \`transformer.safetensors\`: $V3_REPO@$V3_REV \`$V3_FILE\` (SHA-256 $V3_SHA), a fine-tune of MiniMax H3 Ref2VA
  with FL2VA layers merged in by DataifyResearch / AIGC-Singularity (see README.singularity-v3.md). MODIFIED by mux on
  $(date -u +%Y-%m-%d) with mere.run's scripts/model-conversion/convert_minimax_h3_convrot.py (sawfwair/mere-run@$MERE_REV)
  through deploy/h3/convert-singularity-v3.py (rummand/mux): each int8 ConvRot matrix's rotation undone and
  requantized to MLX affine int8/group-64; ComfyUI's tensor-name prefix dropped; six bf16 dense tensors stored as f32.
  The receipt is transformer.conversion.json.
- Every other model file is a link to the unmodified base package Sawfwair/MiniMax-H3-Ref2VA-MLX-8bit@61dc387
  (its own MODIFICATIONS.md says what it changed).
MOD
  rm -rf "$V3"; mv "$PART" "$V3"
  if [ "${SRC#"$MUX_HOME"}" != "$SRC" ] && drive_online; then
    echo "  keeping V3's source file on the drive as an archive ($COLD/archive/singularity-v3-source)"
    mkdir -p "$COLD/archive/singularity-v3-source" && mv "$SRC"/* "$COLD/archive/singularity-v3-source/" && rm -rf "$SRC"
  fi
fi
echo "  $(du -shL "$V3/transformer.safetensors" | awk '{print $1}') transformer; the rest linked to the base"

echo "→ V3's own AdaLN cache pack (mere.run model optimize; without it mere.run computes AdaLN live)"
if MERERUN_MODELS_DIR="$MERE_MODELS" "$MERE" model optimize "$V3" > "$MUX_HOME/logs/video-h3-v3-optimize.log" 2>&1; then
  echo "  built: $(ls "$V3" | grep -c adaln) files"
else
  echo "  not built (V3 runs with live AdaLN): tail $MUX_HOME/logs/video-h3-v3-optimize.log"; tail -3 "$MUX_HOME/logs/video-h3-v3-optimize.log"
fi

PYBIN="$MUX_HOME/singularity-venv/bin/python"
[ -x "$PYBIN" ] || { PYBIN=/opt/homebrew/bin/python3.11; "$PYBIN" -c 'import numpy, PIL' 2>/dev/null || { echo "✗ numpy and Pillow are needed: run deploy/video-h3.sh first"; exit 1; }; }
if [ -n "$TEST" ]; then
  h3_reference
  echo "→ smoke: 22 frames at 256x160 straight from mere.run"
  T0=$(date +%s)
  MERERUN_MODELS_DIR="$MERE_MODELS" HF_HUB_OFFLINE=1 "$MERE" video generate --model-root "$V3" --reference "image:$REF" \
    --num-frames 22 --width 256 --height 160 --seed 7 --h3-acceleration maximum --output "$MUX_HOME/logs/video-h3-v3-smoke.mp4" \
    -- "$H3_SQUAT_PROMPT" 2>"$MUX_HOME/logs/video-h3-v3-smoke.log" >/dev/null \
    || { echo "✗ smoke failed: tail $MUX_HOME/logs/video-h3-v3-smoke.log"; tail -5 "$MUX_HOME/logs/video-h3-v3-smoke.log"; exit 1; }
  echo "  smoke: $(( $(date +%s) - T0 )) s → $MUX_HOME/logs/video-h3-v3-smoke.mp4"
fi

echo "→ launchd agent $LABEL"
h3_agent "$LABEL" "$PORT" "$MUX_HOME/logs/video-h3-v3.log" "$PYBIN" "$ROOT/server/video/h3_base_server.py" -- \
  MUX_SINGULARITY_PORT=$PORT MUX_SINGULARITY_MODEL=$MODEL_ID MUX_SINGULARITY_ROUTE=$ROUTE MUX_SINGULARITY_DIR="$V3" \
  MUX_SINGULARITY_WHAT="Singularity V3" MUX_SINGULARITY_DEPLOY=deploy/video-h3-v3.sh MUX_SINGULARITY_LABEL=$LABEL \
  MUX_MERE_RUN="$MERE" MUX_MERE_MODELS="$MERE_MODELS" MUX_H3_ACCELERATION=maximum MUX_SINGULARITY_TIMEOUT_S=10800

echo "→ model $MODEL_ID (opt-in), route $ROUTE, cold storage (V3's folder with the base's, which it links into)"
NOTES="MiniMax H3 Singularity V3 (DataifyResearch / AIGC-Singularity: a fine-tune of the base MiniMax H3 Ref2VA with FL2VA layers merged in, not distilled; its unpruned int8 ConvRot converted by mux with mere.run's converter to MLX int8/g64, beside the base package's text encoder and VAEs; MiniMax H3 Community License: keep LICENSE/NOTICE, outputs may not train other models, show MiniMax H3 in commercial products) via mere.run (Apache-2.0): a clip with its own soundtrack from 1-9 reference pictures and a prompt, the released schedule, 512x320 / 320x512, 1-10 s, slow like the base. com.mux.video-h3-v3, :$PORT. No AI mark unless asked. Opt-in: +$ROUTE. docs/video-h3-v3.md"
h3_register "$MODEL_ID" "$PORT" "$ROUTE" "MiniMax H3 Singularity V3 (video-h3-v3; opt-in)" 64000000000 "$NOTES" \
  "Reference video with sound from Singularity V3 (a fine-tune of the base MiniMax H3 Ref2VA, int8, mere.run): 1-9 reference pictures and a prompt in H3's format, 512x320 or 320x512, 1-10 s, slow; no AI mark unless asked (label). Opt-in (+video-h3-v3); no fallback. docs/video-h3-v3.md"
h3_folders "$MODEL_ID" "$V3" "$BASE"

if [ -n "$RAILWAY" ]; then
  echo "→ Railway mux"
  h3_railway "$MODEL_ID" "$ROUTE" "Reference video with sound (Singularity V3 on the Mac, mere.run): 1-9 reference pictures, 512x320 / 320x512, 1-10 s, slow; no AI mark unless asked. Opt-in (+video-h3-v3); no fallback. docs/video-h3-v3.md"
fi

[ -n "$TEST" ] || { echo "✓ video-h3-v3: $MODEL_ID on :$PORT (no test)"; exit 0; }
echo "→ one 4 s clip at 512x320 in H3's prompt format, through the server (~30 min)"
h3_clip "$PORT" "$ROUTE" 512x320 4 video-h3-v3-test
echo "  record the times and peaks in docs/video-h3-v3.md (Measured); then ./deploy/h3-compare.sh"
echo "✓ video-h3-v3: $MODEL_ID on :$PORT — POST /v1/videos/generations with model video-h3-v3 (opt-in tenants only)"
