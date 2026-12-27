#!/bin/sh
# VoiceStudio (debpalash/VoiceStudio, AGPL-3.0 open-source edition only, never the closed Pro build) as a local voice
# backend on this Mac, and Elin's voice designed with Qwen3-TTS VoiceDesign (owner said yes, 2026-12-27). docs/voicestudio.md.
# Native, not Docker (no Metal in Docker on macOS). Code pinned to tag v0.6.3 (commit below), its locked Python
# environment (uv.lock, --no-dev) in ~/.mux/voicestudio/venv; weights and caches on the external drive
# (/Volumes/PortableSSD/mux-cold/voicestudio). Runs ON DEMAND for its test, bound to 127.0.0.1:8352: no launchd agent,
# no mux model or route, no tenant, mux itself is not touched. Analytics, error reports, the gallery and the
# Hugging Face mirror race are off (env below); nothing is sent anywhere but huggingface.co/github.com/PyPI downloads.
#   ./deploy/voicestudio.sh --install   code at the pinned commit, its venv, Qwen3-TTS 1.7B VoiceDesign (bf16, MLX) on the drive
#   ./deploy/voicestudio.sh --test      start VoiceStudio, make Elin's three candidates (+ a Danish try), measure, stop it;
#                                       prints each WAV as FLAC base64 between "B64 <name>" and "END <name>"
#   ./deploy/voicestudio.sh             both
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
VS_TAG=v0.6.3
VS_SHA=ff6506738292e7e176636712f827606db72f66bd
VS_HOME="$MUX_HOME/voicestudio"
SRC="$VS_HOME/src"
VENV="$VS_HOME/venv"
VS_COLD="$COLD/voicestudio"
WEIGHTS_REPO=mlx-community/Qwen3-TTS-12Hz-1.7B-VoiceDesign-bf16
WEIGHTS_REV=7d3824abff87e49756bb0f83fb5411de75d160c4
WEIGHTS="$VS_COLD/models/Qwen3-TTS-12Hz-1.7B-VoiceDesign-bf16"
PORT=8352
INSTALL= TEST=
for a in "$@"; do case "$a" in --install) INSTALL=1 ;; --test) TEST=1 ;; *) echo "unknown flag $a"; exit 2 ;; esac; done
[ -n "$INSTALL$TEST" ] || { INSTALL=1; TEST=1; }
command -v uv >/dev/null || { echo "uv is needed (brew install uv)"; exit 1; }
mkdir -p "$VS_HOME/data" "$MUX_HOME/logs/voicestudio"

if [ -n "$INSTALL" ]; then
  echo "→ VoiceStudio $VS_TAG ($VS_SHA) in $SRC"
  if [ ! -d "$SRC/.git" ]; then
    git -c advice.detachedHead=false clone -q --depth 1 --branch "$VS_TAG" https://github.com/debpalash/VoiceStudio "$SRC"
  fi
  have=$(git -C "$SRC" rev-parse HEAD)
  [ "$have" = "$VS_SHA" ] || { echo "✗ $SRC is at $have, not the pinned $VS_SHA: delete it and run again"; exit 1; }
  head -3 "$SRC/LICENSE" | grep -q "AFFERO GENERAL PUBLIC LICENSE" || { echo "✗ LICENSE is not the AGPL"; exit 1; }
  echo "  ✓ pinned commit, AGPL-3.0"

  echo "→ its locked Python environment in $VENV (uv sync --locked --no-dev; torch, mlx-audio 0.5.0 …)"
  t0=$(date +%s)
  (cd "$SRC" && UV_PROJECT_ENVIRONMENT="$VENV" uv sync --locked --no-dev -q)
  "$VENV/bin/python" -c 'import mlx_audio, torch, importlib.metadata as m; print("  ✓ mlx-audio", m.version("mlx-audio"), "· torch", torch.__version__, "· mps", torch.backends.mps.is_available())'
  echo "  $(( $(date +%s) - t0 )) s; $(du -sh "$VENV" | awk '{print $1}') on the internal disk"

  echo "→ Qwen3-TTS 1.7B VoiceDesign, bf16 MLX ($WEIGHTS_REPO @ $WEIGHTS_REV), to the external drive"
  drive_online || { echo "✗ the external drive ($DRIVE) is not connected: every download goes to it"; exit 1; }
  mkdir -p "$WEIGHTS"
  t0=$(date +%s)
  hf download "$WEIGHTS_REPO" --revision "$WEIGHTS_REV" --local-dir "$WEIGHTS" >/dev/null
  rm -rf "$WEIGHTS/.cache"
  grep -q '"voice_design"' "$WEIGHTS/config.json" || { echo "✗ $WEIGHTS/config.json is not a VoiceDesign checkpoint"; exit 1; }
  echo "  ✓ $(du -sh "$WEIGHTS" | awk '{print $1}') in $WEIGHTS ($(( $(date +%s) - t0 )) s)"
  cat > "$VS_COLD/NOTICE" <<'N'
VoiceStudio (https://github.com/debpalash/VoiceStudio) by Palash Debnath and contributors, AGPL-3.0-only; used
unmodified at tag v0.6.3. Qwen3-TTS-12Hz-1.7B-VoiceDesign by the Qwen team, Alibaba Cloud, Apache-2.0, as
mlx-community's bf16 MLX conversion. AudioSeal watermark (Meta, MIT) is fetched by VoiceStudio into torch/ on first use.
N
fi

if [ -n "$TEST" ]; then
  [ -x "$VENV/bin/python" ] && [ -f "$WEIGHTS/config.json" ] || { echo "✗ not installed: run ./deploy/voicestudio.sh --install"; exit 1; }
  drive_online || { echo "✗ the external drive ($DRIVE) is not connected"; exit 1; }
  if curl -s -o /dev/null -m 2 "http://127.0.0.1:$PORT/health"; then echo "✗ something already answers on :$PORT"; exit 1; fi
  OUT=$(mktemp -d "${TMPDIR:-/tmp}/voicestudio-elin.XXXXXX")
  LOG="$MUX_HOME/logs/voicestudio/server.log"
  echo "→ VoiceStudio on 127.0.0.1:$PORT (on demand; stopped at the end)"
  t0=$(date +%s)
  # shellcheck disable=SC2086
  (cd "$SRC/backend" && exec env -i HOME="$HOME" PATH="/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin" \
    OMNIVOICE_BIND_HOST=127.0.0.1 OMNIVOICE_PORT=$PORT \
    OMNIVOICE_DATA_DIR="$VS_HOME/data" OMNIVOICE_LOG_DIR="$MUX_HOME/logs/voicestudio" \
    OMNIVOICE_CACHE_DIR="$VS_COLD/cache" HF_HOME="$VS_COLD/hf" TORCH_HOME="$VS_COLD/torch" XDG_CACHE_HOME="$VS_COLD/xdg" \
    OMNIVOICE_ANALYTICS_DISABLED=1 OMNIVOICE_DIAGNOSTICS_DISABLED=1 SUPERMETRY_SITE_ID= \
    OMNIVOICE_HF_ENDPOINT_MODE=manual HF_ENDPOINT=https://huggingface.co HF_HUB_DISABLE_TELEMETRY=1 DO_NOT_TRACK=1 \
    ORT_DISABLE_TELEMETRY=1 LITELLM_TELEMETRY=False \
    OMNIVOICE_TTS_BACKEND=mlx-audio OMNIVOICE_MLX_AUDIO_MODEL="$WEIGHTS" \
    "$VENV/bin/python" main.py) > "$LOG" 2>&1 &
  PID=$!
  trap 'kill $PID 2>/dev/null; sleep 3; kill -9 $PID 2>/dev/null; rm -rf "$OUT"' EXIT
  i=0; until curl -sf -o /dev/null -m 2 "http://127.0.0.1:$PORT/health"; do
    i=$((i + 2)); kill -0 $PID 2>/dev/null || { echo "✗ VoiceStudio exited:"; tail -30 "$LOG"; exit 1; }
    [ $i -lt 300 ] || { echo "✗ /health not 200 within 300 s:"; tail -30 "$LOG"; exit 1; }; sleep 2; done
  echo "  up in $(( $(date +%s) - t0 )) s (server pid $PID)"
  echo "  listening: $(lsof -nP -a -p $PID -iTCP -sTCP:LISTEN 2>/dev/null | awk 'NR>1{print $9}' | sort -u | tr '\n' ' ')"
  curl -sf "http://127.0.0.1:$PORT/watermark/status" | sed 's/^/  watermark: /' || true; echo

  echo "→ Elin's candidates (Qwen3-TTS VoiceDesign via VoiceStudio's /generate; first take includes the model load)"
  "$VENV/bin/python" -I "$ROOT/server/voice/voicestudio_elin.py" "http://127.0.0.1:$PORT" "$OUT" "$PID"

  echo "→ AudioSeal watermark check on elin-A.wav"
  [ -f "$OUT/elin-A.wav" ] && curl -s -m 300 -F "file=@$OUT/elin-A.wav" "http://127.0.0.1:$PORT/watermark/detect" | sed 's/^/  /'; echo
  echo "→ outbound connections the server holds now (expect none, or huggingface.co for AudioSeal):"
  lsof -nP -a -p $PID -iTCP -sTCP:ESTABLISHED 2>/dev/null | awk 'NR>1{print "  "$9}' | grep -v '127.0.0.1' || echo "  none"
  echo "→ server log, last lines"; tail -15 "$LOG" | cut -c1-240 | sed 's/^/  /'

  for f in "$OUT"/*.wav; do
    n=$(basename "$f" .wav)
    ffmpeg -loglevel error -y -i "$f" -c:a flac "$OUT/$n.flac"
    echo "B64 $n"; base64 -i "$OUT/$n.flac" | fold -w 76; echo "END $n"
  done
fi
echo "✓ voicestudio.sh done"
