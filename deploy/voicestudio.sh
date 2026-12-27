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
#   ./deploy/voicestudio.sh --put-ref NAME PART TOTAL
#                                       store part PART of TOTAL of a reference clip (Ogg Opus, base64 split over env
#                                       B64_00..B64_19; the last part checks env REF_SHA, the clip's sha256) in
#                                       ~/.mux/voicestudio/clone-inbox; prints byte counts only
#   ./deploy/voicestudio.sh --clone     Qwen3-TTS 1.7B Base (bf16 MLX, fetched to the drive on first use) clones every
#                                       clip in the inbox into Elin's English line (env REF_TEXT_<NAME>: the clip's
#                                       transcript; MOD_<NAME>="semitones,formant ratio": the change that makes it a new
#                                       voice; NAME in capitals, - as _), measures, checks the watermark, prints each
#                                       take as FLAC base64, and deletes the clips. docs/voicestudio.md, "Elin's voice:
#                                       cloned from open TTS corpora".
#   ./deploy/voicestudio.sh --bench-install
#                                       the other cross-lingual cloning engines, on the drive: VoxCPM2, OmniVoice and
#                                       Chatterbox Multilingual (bf16/fp MLX, pinned) for mlx-audio, and CosyVoice 3 and
#                                       IndexTTS 2.5 by VoiceStudio's own one-click installer (its pinned sources and
#                                       weights) into $VS_COLD/engines
#   ./deploy/voicestudio.sh --bench     Elin from NST speaker 188 (the owner's pick, 2026-12-27): fetches her read
#                                       sentences from nb.no (CC0, only the files named in server/voice/elin-sv188.json),
#                                       builds the references, has every engine say the English lines (several seeds),
#                                       watermarks and checks each take, prints each as FLAC base64, deletes the clips.
#                                       env BENCH_ONLY (config ids), BENCH_SEEDS, BENCH_PARAMS (see voicestudio_bench.py)
#   ./deploy/voicestudio.sh --natural-install
#                                       Seed-VC (Plachtaa/seed-vc, GPL-3.0, pinned commit) in its own venv
#                                       (~/.mux/seedvc/venv) and its checkpoints on the drive ($VS_COLD/seedvc), main
#                                       revisions checked against the pins below
#   ./deploy/voicestudio.sh --natural   Elin, natural not read (owner, 2026-12-27: "The two first are a bit like reading
#                                       from a book"): her references + a "lively" one from her own NST session, the
#                                       haul as spoken lines (server/voice/elin-natural.json) by VoxCPM2/CosyVoice/
#                                       IndexTTS, designed voices (words only, no one's clip) converted to her timbre
#                                       with Seed-VC, and VoxCPM2 continuing from such a converted chatty prompt; every
#                                       take marked and printed as FLAC base64. env BENCH_ONLY, BENCH_SEEDS, BENCH_PARAMS
#   ./deploy/voicestudio.sh --open      start VoiceStudio's own app for the owner on 127.0.0.1:8352 (Qwen3-TTS Base, the
#                                       engines on the drive) under launchd (com.mux.voicestudio-ui, not kept alive, gone
#                                       at logout) and open it in the Mac's browser, e.g. to accept a model licence in its
#                                       Model Catalogue (owner, 2026-12-27: "Open voice studio on the Mac"). Stays up.
#   ./deploy/voicestudio.sh --stop      stop it again (com.mux.voicestudio-ui)
#   ./deploy/voicestudio.sh             --install and --test
# mux-lane: gpu; --natural-install=download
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
BASE_REPO=mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16
BASE_REV=a6eb4f68e4b056f1215157bb696209bc82a6db48
BASE_WEIGHTS="$VS_COLD/models/Qwen3-TTS-12Hz-1.7B-Base-bf16"
INBOX="$VS_HOME/clone-inbox"
ENGINES="$VS_COLD/engines"
# mlx-audio checkpoints for --bench (mlx-community conversions, pinned): folder repo revision
BENCH_MODELS="VoxCPM2-bf16 mlx-community/VoxCPM2-bf16 a7fb80d9056983135a54ca3f71fcc5a637ccddf5
OmniVoice-bf16 mlx-community/OmniVoice-bf16 8fb0b754cad788aaefec690cd55c207e8a628f85
chatterbox-multilingual-v3 mlx-community/chatterbox-multilingual-v3 03565773edd72e949572557597af8063bb49a18a"
PORT=8352
# Seed-VC (voice conversion, GPL-3.0): code pinned, checkpoints fetched from each repo's main and checked against these
SVC_SHA=51383efd921027683c89e5348211d93ff12ac2a8
SVC_HOME="$MUX_HOME/seedvc"; SVC_SRC="$SVC_HOME/src"; SVC_VENV="$SVC_HOME/venv"; SVC_COLD="$VS_COLD/seedvc"
SVC_PINS="Plachta/Seed-VC 257283f9f41585055e8f858fba4fd044e5caed6e ckpt DiT_seed_v2_uvit_whisper_small_wavenet_bigvgan_pruned.pth,config_dit_mel_seed_uvit_whisper_small_wavenet.yml,DiT_seed_v2_uvit_whisper_base_f0_44k_bigvgan_pruned_ft_ema.pth,config_dit_mel_seed_uvit_whisper_base_f0_44k.yml
funasr/campplus 4fabf087b172c8d3c2e461a824025321bfab0240 ckpt campplus_cn_common.bin
lj1995/VoiceConversionWebUI e6d0c1a17da07c33557852f9dfa2bd44cc75737d ckpt rmvpe.pt
openai/whisper-small 973afd24965f72e36ca33b3055d56a652f456b4d hf config.json,model.safetensors,preprocessor_config.json,generation_config.json
nvidia/bigvgan_v2_22khz_80band_256x 633ff708ed5b74903e86ff1298cf4a98e921c513 hf config.json,bigvgan_generator.pt
nvidia/bigvgan_v2_44khz_128band_512x 95a9d1dcb12906c03edd938d77b9333d6ded7dfb hf config.json,bigvgan_generator.pt"
INSTALL= TEST= PUT= CLONE= BINST= BENCH= OPEN= STOPUI= NINST= NAT=
case "${1:-}" in
  --natural-install) NINST=1 ;;
  --natural) NAT=1 ;;
  --put-ref) PUT=1 ;;
  --open) OPEN=1 ;;
  --stop) STOPUI=1 ;;
  --bench-install) BINST=1 ;;
  --bench) BENCH=1 ;;
  --clone) CLONE=1; [ $# -eq 1 ] || { echo "--clone takes no other flag"; exit 2; } ;;
  *) for a in "$@"; do case "$a" in --install) INSTALL=1 ;; --test) TEST=1 ;; *) echo "unknown flag $a"; exit 2 ;; esac; done
     [ -n "$INSTALL$TEST" ] || { INSTALL=1; TEST=1; } ;;
esac
PID= OUT=
# Stops the on-demand server and cleans up. Under `set -e` a `kill` that failed inside the old EXIT trap (the server
# already gone) ended the trap, and the script, with status 1 after every step had worked (job 20261227-0c58b0):
# here no step may fail, and the trap exits with the script's own status.
stop_server() {
  [ -n "$PID" ] || return 0
  kill "$PID" 2>/dev/null || true
  i=0; while kill -0 "$PID" 2>/dev/null && [ $i -lt 15 ]; do sleep 1; i=$((i + 1)); done
  kill -9 "$PID" 2>/dev/null || true
  wait "$PID" 2>/dev/null || true
  PID=
}
trap 'rc=$?; set +e; stop_server; [ -n "$OUT" ] && rm -rf "$OUT"; exit $rc' EXIT

UI_LABEL=com.mux.voicestudio-ui
if [ -n "$STOPUI" ]; then
  launchctl remove "$UI_LABEL" 2>/dev/null && echo "✓ VoiceStudio stopped" || echo "  VoiceStudio was not running"
  exit 0
fi
if [ -n "$OPEN" ]; then
  if curl -sf -o /dev/null -m 2 "http://127.0.0.1:$PORT/health"; then echo "  VoiceStudio already answers on :$PORT"; else
    [ -d "$BASE_WEIGHTS" ] || { echo "✗ $BASE_WEIGHTS is missing: run --clone or --bench-install once"; exit 1; }
    mkdir -p "$MUX_HOME/logs/voicestudio" "$VS_HOME/data"; LOG="$MUX_HOME/logs/voicestudio/ui.log"
    launchctl remove "$UI_LABEL" 2>/dev/null || true
    launchctl submit -l "$UI_LABEL" -o "$LOG" -e "$LOG" -- /bin/sh -c "cd '$SRC/backend' && exec env -i HOME='$HOME' PATH=/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin \
      OMNIVOICE_BIND_HOST=127.0.0.1 OMNIVOICE_PORT=$PORT OMNIVOICE_DATA_DIR='$VS_HOME/data' OMNIVOICE_LOG_DIR='$MUX_HOME/logs/voicestudio' \
      OMNIVOICE_CACHE_DIR='$VS_COLD/cache' HF_HOME='$VS_COLD/hf' TORCH_HOME='$VS_COLD/torch' XDG_CACHE_HOME='$VS_COLD/xdg' \
      OMNIVOICE_ANALYTICS_DISABLED=1 OMNIVOICE_DIAGNOSTICS_DISABLED=1 SUPERMETRY_SITE_ID= OMNIVOICE_HF_ENDPOINT_MODE=manual \
      HF_ENDPOINT=https://huggingface.co HF_HUB_DISABLE_TELEMETRY=1 DO_NOT_TRACK=1 ORT_DISABLE_TELEMETRY=1 LITELLM_TELEMETRY=False \
      OMNIVOICE_TTS_BACKEND=mlx-audio OMNIVOICE_MLX_AUDIO_MODEL='$BASE_WEIGHTS' OMNIVOICE_ENGINES_DIR='$ENGINES' \
      '$VENV/bin/python' main.py"
    i=0; until curl -sf -o /dev/null -m 2 "http://127.0.0.1:$PORT/health"; do
      i=$((i + 2)); [ $i -lt 300 ] || { echo "✗ /health not 200 within 300 s:"; tail -30 "$LOG"; launchctl remove "$UI_LABEL"; exit 1; }; sleep 2; done
    echo "  VoiceStudio up on 127.0.0.1:$PORT after $i s (launchd $UI_LABEL)"
  fi
  open "http://127.0.0.1:$PORT/" && echo "✓ opened http://127.0.0.1:$PORT/ in the Mac's browser (stop it with --stop)"
  exit 0
fi
if [ -n "$PUT" ]; then
  name="${2:-}" part="${3:-}" total="${4:-}"
  echo "$name" | grep -Eq '^[a-z0-9][a-z0-9-]{0,39}$' || { echo "✗ NAME: a-z 0-9 -, up to 40"; exit 2; }
  case "$part$total" in *[!0-9]*|"") echo "✗ PART and TOTAL are numbers"; exit 2 ;; esac
  [ "$part" -ge 1 ] && [ "$part" -le "$total" ] && [ "$total" -le 9 ] || { echo "✗ 1 <= PART <= TOTAL <= 9"; exit 2; }
  mkdir -p "$INBOX"; chmod 700 "$VS_HOME" "$INBOX"
  python3 -I - "$INBOX" "$name" "$part" "$total" <<'EOPY'
import base64, hashlib, os, sys
inbox, name, part, total = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
s = "".join(os.environ.get(f"B64_{i:02d}", "") for i in range(20)).strip()
base64.b64decode(s, validate=True)  # refuse anything that is not base64 before it is kept
open(f"{inbox}/{name}.part{part}", "w").write(s)
print(f"  part {part}/{total} of {name}: {len(s)} base64 characters")
parts = [f"{inbox}/{name}.part{i}" for i in range(1, total + 1)]
if all(os.path.exists(p) for p in parts):
    b = base64.b64decode("".join(open(p).read() for p in parts))
    want = os.environ.get("REF_SHA", "").strip().lower()
    got = hashlib.sha256(b).hexdigest()
    for p in parts:
        os.remove(p)
    if b[:4] != b"OggS":
        sys.exit("✗ not an Ogg file: parts dropped")
    if want and want != got:
        sys.exit("✗ sha256 does not match REF_SHA: parts dropped, send them again")
    open(f"{inbox}/{name}.opus", "wb").write(b)
    print(f"  ✓ stored {name}.opus: {len(b)} bytes, sha256 {'checked' if want else 'not given'}")
EOPY
  ls "$INBOX" | sed 's/^/  inbox: /'
  exit 0
fi
command -v uv >/dev/null || { echo "uv is needed (brew install uv)"; exit 1; }
mkdir -p "$VS_HOME/data" "$MUX_HOME/logs/voicestudio"

# start_server MODEL_DIR: VoiceStudio on 127.0.0.1:$PORT with mlx-audio on MODEL_DIR, until /health answers
start_server() {
  LOG="$MUX_HOME/logs/voicestudio/server.log"
  echo "→ VoiceStudio on 127.0.0.1:$PORT (on demand; stopped at the end), model $(basename "$1")"
  t0=$(date +%s)
  # shellcheck disable=SC2086
  (cd "$SRC/backend" && exec env -i HOME="$HOME" PATH="/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin" \
    OMNIVOICE_BIND_HOST=127.0.0.1 OMNIVOICE_PORT=$PORT \
    OMNIVOICE_DATA_DIR="$VS_HOME/data" OMNIVOICE_LOG_DIR="$MUX_HOME/logs/voicestudio" \
    OMNIVOICE_CACHE_DIR="$VS_COLD/cache" HF_HOME="$VS_COLD/hf" TORCH_HOME="$VS_COLD/torch" XDG_CACHE_HOME="$VS_COLD/xdg" \
    OMNIVOICE_ANALYTICS_DISABLED=1 OMNIVOICE_DIAGNOSTICS_DISABLED=1 SUPERMETRY_SITE_ID= \
    OMNIVOICE_HF_ENDPOINT_MODE=manual HF_ENDPOINT=https://huggingface.co HF_HUB_DISABLE_TELEMETRY=1 DO_NOT_TRACK=1 \
    ORT_DISABLE_TELEMETRY=1 LITELLM_TELEMETRY=False \
    OMNIVOICE_TTS_BACKEND=mlx-audio OMNIVOICE_MLX_AUDIO_MODEL="$1" OMNIVOICE_ENGINES_DIR="$ENGINES" \
    "$VENV/bin/python" main.py) > "$LOG" 2>&1 &
  PID=$!
  i=0; until curl -sf -o /dev/null -m 2 "http://127.0.0.1:$PORT/health"; do
    i=$((i + 2)); kill -0 $PID 2>/dev/null || { echo "✗ VoiceStudio exited:"; tail -30 "$LOG"; exit 1; }
    [ $i -lt 300 ] || { echo "✗ /health not 200 within 300 s:"; tail -30 "$LOG"; exit 1; }; sleep 2; done
  echo "  up in $(( $(date +%s) - t0 )) s (server pid $PID)"
  echo "  listening: $(lsof -nP -a -p $PID -iTCP -sTCP:LISTEN 2>/dev/null | awk 'NR>1{print $9}' | sort -u | tr '\n' ' ')"
}

# fetch_base: Qwen3-TTS 1.7B Base (cloning) on the drive, once
fetch_base() {
  if [ ! -f "$BASE_WEIGHTS/.mux-rev-$BASE_REV" ]; then
    echo "→ Qwen3-TTS 1.7B Base, bf16 MLX ($BASE_REPO @ $BASE_REV), to the external drive"
    mkdir -p "$BASE_WEIGHTS"; t0=$(date +%s)
    hf download "$BASE_REPO" --revision "$BASE_REV" --local-dir "$BASE_WEIGHTS" >/dev/null
    rm -rf "$BASE_WEIGHTS/.cache"
    grep -q '"base"' "$BASE_WEIGHTS/config.json" || { echo "✗ $BASE_WEIGHTS/config.json is not a Base checkpoint"; exit 1; }
    touch "$BASE_WEIGHTS/.mux-rev-$BASE_REV"
    echo "  ✓ $(du -sh "$BASE_WEIGHTS" | awk '{print $1}') in $BASE_WEIGHTS ($(( $(date +%s) - t0 )) s)"
    grep -q 'Base' "$VS_COLD/NOTICE" 2>/dev/null || echo "Qwen3-TTS-12Hz-1.7B-Base by the Qwen team, Alibaba Cloud, Apache-2.0, as mlx-community's bf16 MLX conversion (cloning)." >> "$VS_COLD/NOTICE"
  fi
}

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
  start_server "$WEIGHTS"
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

if [ -n "$CLONE" ]; then
  [ -x "$VENV/bin/python" ] || { echo "✗ not installed: run ./deploy/voicestudio.sh --install"; exit 1; }
  drive_online || { echo "✗ the external drive ($DRIVE) is not connected"; exit 1; }
  ls "$INBOX"/*.opus >/dev/null 2>&1 || { echo "✗ no reference clip in the inbox: --put-ref first"; exit 1; }
  if curl -s -o /dev/null -m 2 "http://127.0.0.1:$PORT/health"; then echo "✗ something already answers on :$PORT"; exit 1; fi
  RB=1; ffmpeg -hide_banner -filters 2>/dev/null | grep -q ' rubberband ' || { RB=; echo "  this ffmpeg has no rubberband filter: raw clones only (the change is made where rubberband is)"; }
  fetch_base
  OUT=$(mktemp -d "${TMPDIR:-/tmp}/voicestudio-clone.XXXXXX")
  # the clips leave the inbox now: whatever happens next, they are not kept
  n=0
  for f in "$INBOX"/*.opus; do
    name=$(basename "$f" .opus); var=$(echo "$name" | tr 'a-z-' 'A-Z_')
    ffmpeg -loglevel error -y -i "$f" -ar 24000 -ac 1 -c:a pcm_s16le "$OUT/ref-$name.wav"
    rm -f "$f"; n=$((n + 1))
    eval "rt=\${REF_TEXT_$var:-}"; eval "md=\${MOD_$var:-0,1}"; [ -n "$RB" ] || md="0,1"
    [ -n "$rt" ] || { echo "✗ REF_TEXT_$var is not set"; exit 2; }
    printf '%s\t%s\t%s\t%s\n' "$name" "$OUT/ref-$name.wav" "$md" "$rt" >> "$OUT/list.tsv"
  done
  echo "→ $n reference clips taken from the inbox (deleted there)"
  "$VENV/bin/python" -I - "$OUT/list.tsv" "$OUT/manifest.json" <<'EOPY'
import json, sys
out = []
for line in open(sys.argv[1], encoding="utf-8"):
    name, ref, md, text = line.rstrip("\n").split("\t", 3)
    st, fm = (md.split(",") + ["1"])[:2]
    assert -3 <= float(st) <= 3 and 0.9 <= float(fm) <= 1.1, f"{name}: MOD out of range (semitones -3..3, formant 0.9..1.1)"
    out.append({"name": name, "ref": ref, "ref_text": text, "semitones": float(st), "formant": float(fm)})
json.dump(out, open(sys.argv[2], "w", encoding="utf-8"))
EOPY
  start_server "$BASE_WEIGHTS"
  curl -sf "http://127.0.0.1:$PORT/watermark/status" | sed 's/^/  watermark: /' || true; echo
  echo "→ Elin's cloned candidates (Qwen3-TTS Base via /generate; the first includes the model load)"
  (cd "$SRC/backend" && env OMNIVOICE_DATA_DIR="$VS_HOME/data" OMNIVOICE_LOG_DIR="$MUX_HOME/logs/voicestudio" \
    OMNIVOICE_CACHE_DIR="$VS_COLD/cache" HF_HOME="$VS_COLD/hf" TORCH_HOME="$VS_COLD/torch" XDG_CACHE_HOME="$VS_COLD/xdg" \
    OMNIVOICE_ANALYTICS_DISABLED=1 OMNIVOICE_DIAGNOSTICS_DISABLED=1 HF_HUB_DISABLE_TELEMETRY=1 HF_HUB_OFFLINE=1 \
    "$VENV/bin/python" -I "$ROOT/server/voice/voicestudio_clone.py" "http://127.0.0.1:$PORT" "$OUT" "$OUT/manifest.json" "$SRC/backend")
  rm -f "$OUT"/ref-*.wav "$OUT/list.tsv" "$OUT/manifest.json"
  echo "→ outbound connections the server holds now (expect none):"
  lsof -nP -a -p $PID -iTCP -sTCP:ESTABLISHED 2>/dev/null | awk 'NR>1{print "  "$9}' | grep -v '127.0.0.1' || echo "  none"
  echo "→ server log, last lines"; tail -8 "$LOG" | cut -c1-200 | sed 's/^/  /'
  for f in "$OUT"/elin-clone-*.wav; do
    [ -f "$f" ] || continue
    n=$(basename "$f" .wav)
    ffmpeg -loglevel error -y -i "$f" -c:a flac "$OUT/$n.flac"
    echo "B64 $n"; base64 -i "$OUT/$n.flac" | fold -w 76; echo "END $n"
  done
fi
if [ -n "$BINST" ]; then
  [ -x "$VENV/bin/python" ] || { echo "✗ not installed: run ./deploy/voicestudio.sh --install"; exit 1; }
  drive_online || { echo "✗ the external drive ($DRIVE) is not connected: every download goes to it"; exit 1; }
  fetch_base
  echo "$BENCH_MODELS" | while read -r folder repo rev; do
    d="$VS_COLD/models/$folder"
    [ -f "$d/.mux-rev-$rev" ] && { echo "  ✓ $folder ($rev) already on the drive"; continue; }
    echo "→ $repo @ $rev to the external drive"; mkdir -p "$d"; t0=$(date +%s)
    hf download "$repo" --revision "$rev" --local-dir "$d" >/dev/null
    rm -rf "$d/.cache"; touch "$d/.mux-rev-$rev"
    echo "  ✓ $(du -sh "$d" | awk '{print $1}') in $d ($(( $(date +%s) - t0 )) s)"
  done
  # Chatterbox loads its speech tokenizer from the Hugging Face cache by repo name (offline at generate time)
  S3REV=e0c9886f0e1c35ae85b1f27277416fb19fc72bec
  if [ ! -d "$VS_COLD/hf/hub/models--mlx-community--S3TokenizerV2/snapshots/$S3REV" ]; then
    echo "→ mlx-community/S3TokenizerV2 (Chatterbox's speech tokenizer) to the drive's HF cache"
    HF_HOME="$VS_COLD/hf" hf download mlx-community/S3TokenizerV2 >/dev/null
    [ -d "$VS_COLD/hf/hub/models--mlx-community--S3TokenizerV2/snapshots/$S3REV" ] || { echo "✗ S3TokenizerV2 main is no longer $S3REV"; exit 1; }
    echo "  ✓ S3TokenizerV2 @ $S3REV"
  fi
  grep -q 'VoxCPM2' "$VS_COLD/NOTICE" 2>/dev/null || cat >> "$VS_COLD/NOTICE" <<'N'
VoxCPM2 (OpenBMB, Apache-2.0), mlx-community's bf16 MLX conversion. OmniVoice (k2-fsa; code Apache-2.0, weights
CC BY-NC; audio tokenizer under Boson Higgs Audio 2 and Meta Llama 3 terms), mlx-community's bf16 conversion.
Chatterbox Multilingual V3 (Resemble AI, MIT), mlx-community's conversion. CosyVoice 3 (FunAudioLLM, Apache-2.0) and
IndexTTS 2.5 (bilibili Model Use License Agreement; BigVGAN v2 NVIDIA MIT, w2v-BERT 2.0 Meta MIT) installed by
VoiceStudio's own installer in engines/.
N
  mkdir -p "$ENGINES"
  if curl -s -o /dev/null -m 2 "http://127.0.0.1:$PORT/health"; then echo "✗ something already answers on :$PORT"; exit 1; fi
  start_server "$BASE_WEIGHTS"
  for e in cosyvoice indextts2; do
    echo "→ $e: VoiceStudio's one-click install into $ENGINES"
    curl -s -m 60 -X POST "http://127.0.0.1:$PORT/engines/sidecar/$e/install" | cut -c1-300 | sed 's/^/  /'; echo
    last=
    while :; do
      st=$(curl -s -m 30 "http://127.0.0.1:$PORT/engines/sidecar/$e/install/status")
      line=$(echo "$st" | "$VENV/bin/python" -I -c 'import json,sys
j=json.load(sys.stdin); job=j.get("job") or {}
if not job: print("installed" if j.get("installed") else "nojob"); sys.exit()
run=[s["id"] for s in job.get("steps", []) if s.get("state") == "running"]
err=[s["id"] + ": " + str(s.get("detail"))[:300] for s in job.get("steps", []) if s.get("state") == "error"]
print(job.get("state"), "|", ",".join(run), "|", "; ".join(err) or (job.get("log") or [""])[-1][:200])' 2>/dev/null || echo "? $st" | cut -c1-300)
      [ "$line" != "$last" ] && { echo "  $(date +%H:%M:%S) $line"; last=$line; }
      case "$line" in succeeded*|failed*|installed*|nojob*) break ;; esac
      sleep 20
    done
    echo "$st" | "$VENV/bin/python" -I -c 'import json,sys
j=json.load(sys.stdin); job=j.get("job") or {}
print("  installed:", j.get("installed"), "dir:", j.get("install_dir"))
for s in job.get("steps", []): print("   step", s.get("id"), s.get("state"), str(s.get("detail") or "")[:200])
for l in (job.get("log") or [])[-15:]: print("   log", str(l)[:220])' 2>/dev/null || true
  done
  echo "  engines: $(du -sh "$ENGINES" 2>/dev/null | awk '{print $1}') in $ENGINES"
  curl -s -m 120 "http://127.0.0.1:$PORT/engines/tts" | "$VENV/bin/python" -I -c 'import json,sys
j=json.load(sys.stdin); xs=j if isinstance(j,list) else j.get("engines") or j.get("backends") or []
for x in xs:
    if x.get("id") in ("cosyvoice","indextts2","mlx-audio"): print("  engine", x.get("id"), "available:", x.get("available"), "|", str(x.get("reason") or x.get("last_error") or "")[:200])' || true
fi

if [ -n "$BENCH" ]; then
  [ -x "$VENV/bin/python" ] || { echo "✗ not installed: run ./deploy/voicestudio.sh --install"; exit 1; }
  drive_online || { echo "✗ the external drive ($DRIVE) is not connected"; exit 1; }
  if curl -s -o /dev/null -m 2 "http://127.0.0.1:$PORT/health"; then echo "✗ something already answers on :$PORT"; exit 1; fi
  OUT=$(mktemp -d "${TMPDIR:-/tmp}/voicestudio-bench.XXXXXX")
  B="$ROOT/server/voice/voicestudio_bench.py"; DATA="$ROOT/server/voice/elin-sv188.json"
  echo "→ her references, built from NST (nb.no, CC0)"
  "$VENV/bin/python" -I "$B" refs "$OUT" "$DATA"
  "$VENV/bin/python" -I "$B" plan "$OUT" "$DATA" "$VS_COLD/models"
  VSENV="OMNIVOICE_DATA_DIR=$VS_HOME/data OMNIVOICE_LOG_DIR=$MUX_HOME/logs/voicestudio OMNIVOICE_CACHE_DIR=$VS_COLD/cache HF_HOME=$VS_COLD/hf TORCH_HOME=$VS_COLD/torch XDG_CACHE_HOME=$VS_COLD/xdg OMNIVOICE_ANALYTICS_DISABLED=1 OMNIVOICE_DIAGNOSTICS_DISABLED=1 HF_HUB_DISABLE_TELEMETRY=1 HF_HUB_OFFLINE=1"
  if grep -q '"id"' "$OUT/plan-mlx.json"; then
    echo "→ mlx-audio engines in VoiceStudio's environment (in-process; each take marked with its AudioSeal)"
    # shellcheck disable=SC2086
    (cd "$SRC/backend" && env $VSENV "$VENV/bin/python" -I "$B" mlx "$OUT" "$OUT/plan-mlx.json" "$SRC/backend")
  fi
  if grep -q '"id"' "$OUT/plan-vs.json"; then
    start_server "$BASE_WEIGHTS"
    echo "→ CosyVoice 3 / IndexTTS 2.5 through VoiceStudio's /generate (its sidecars; it marks each take)"
    # shellcheck disable=SC2086
    (cd "$SRC/backend" && env $VSENV "$VENV/bin/python" -I "$B" vs "$OUT" "$OUT/plan-vs.json" "http://127.0.0.1:$PORT" "$SRC/backend")
    echo "→ outbound connections the server holds now (expect none):"
    lsof -nP -a -p $PID -iTCP -sTCP:ESTABLISHED 2>/dev/null | awk 'NR>1{print "  "$9}' | grep -v '127.0.0.1' || echo "  none"
    echo "→ server log, last lines"; tail -12 "$LOG" | cut -c1-240 | sed 's/^/  /'
  fi
  rm -f "$OUT"/ref-*.wav "$OUT"/plan-*.json
  for f in "$OUT"/*.wav; do
    [ -f "$f" ] || continue
    n=$(basename "$f" .wav)
    ffmpeg -loglevel error -y -i "$f" -c:a flac "$OUT/$n.flac"
    echo "B64 $n"; base64 -i "$OUT/$n.flac" | fold -w 76; echo "END $n"
  done
fi

if [ -n "$NINST" ]; then
  drive_online || { echo "✗ the external drive ($DRIVE) is not connected: every download goes to it"; exit 1; }
  echo "→ Seed-VC $SVC_SHA in $SVC_SRC"
  if [ ! -d "$SVC_SRC/.git" ]; then
    mkdir -p "$SVC_SRC"; git -C "$SVC_SRC" init -q
    git -C "$SVC_SRC" fetch -q --depth 1 https://github.com/Plachtaa/seed-vc "$SVC_SHA"
    git -C "$SVC_SRC" -c advice.detachedHead=false checkout -q FETCH_HEAD
  fi
  [ "$(git -C "$SVC_SRC" rev-parse HEAD)" = "$SVC_SHA" ] || { echo "✗ $SVC_SRC is not at $SVC_SHA: delete it and run again"; exit 1; }
  head -2 "$SVC_SRC/LICENSE" | grep -q "GNU GENERAL PUBLIC LICENSE" || { echo "✗ LICENSE is not the GPL"; exit 1; }
  echo "  ✓ pinned commit, GPL-3.0"
  mkdir -p "$SVC_COLD/checkpoints" "$SVC_COLD/hf"
  [ -L "$SVC_SRC/checkpoints" ] || { rm -rf "$SVC_SRC/checkpoints"; ln -s "$SVC_COLD/checkpoints" "$SVC_SRC/checkpoints"; }
  echo "→ its venv (Python 3.10, torch 2.8, transformers 4.46.3 as its requirements say) in $SVC_VENV"
  [ -x "$SVC_VENV/bin/python" ] || uv venv -q -p 3.10 "$SVC_VENV"
  uv pip install -q --python "$SVC_VENV/bin/python" torch==2.8.0 torchaudio==2.8.0 numpy==1.26.4 scipy==1.13.1 \
    librosa==0.10.2 "huggingface-hub>=0.28.1,<1.0" munch==4.0.0 einops==0.8.0 descript-audio-codec==1.0.0 pydub==0.25.1 \
    transformers==4.46.3 soundfile pyyaml matplotlib onnxruntime tqdm
  "$SVC_VENV/bin/python" -c 'import torch, transformers; print("  ✓ torch", torch.__version__, "mps", torch.backends.mps.is_available(), "· transformers", transformers.__version__)'
  echo "→ checkpoints to the drive ($SVC_COLD), each repo's main checked against its pin"
  echo "$SVC_PINS" | HF_HOME="$SVC_COLD/hf" HF_HUB_DISABLE_TELEMETRY=1 "$SVC_VENV/bin/python" -I -c '
import sys
from huggingface_hub import HfApi, hf_hub_download
ck = sys.argv[1]
for line in sys.stdin.read().strip().split("\n"):
    repo, pin, where, files = line.split()
    sha = HfApi().model_info(repo).sha
    if sha != pin:
        sys.exit(f"✗ {repo} main is {sha}, not the pinned {pin}: check it, then move the pin")
    for f in files.split(","):
        hf_hub_download(repo, f, cache_dir=ck if where == "ckpt" else None)
    print(f"  ✓ {repo} @ {pin[:7]}: {files}")
' "$SVC_COLD/checkpoints"
  echo "  $(du -sh "$SVC_COLD" | awk '{print $1}') in $SVC_COLD"
  grep -q 'Seed-VC' "$VS_COLD/NOTICE" 2>/dev/null || cat >> "$VS_COLD/NOTICE" <<'N'
Seed-VC (Plachtaa/seed-vc, code and Plachta/Seed-VC weights GPL-3.0) for voice conversion, with Whisper small (OpenAI,
Apache-2.0), BigVGAN v2 22 kHz and 44 kHz (NVIDIA, MIT), CAM++ (FunASR / 3D-Speaker, Apache-2.0) and RMVPE (as shipped
by RVC-Project, lj1995/VoiceConversionWebUI, MIT).
N
fi

if [ -n "$NAT" ]; then
  [ -x "$VENV/bin/python" ] || { echo "✗ not installed: run ./deploy/voicestudio.sh --install"; exit 1; }
  [ -x "$SVC_VENV/bin/python" ] || { echo "✗ Seed-VC not installed: run ./deploy/voicestudio.sh --natural-install"; exit 1; }
  drive_online || { echo "✗ the external drive ($DRIVE) is not connected"; exit 1; }
  if curl -s -o /dev/null -m 2 "http://127.0.0.1:$PORT/health"; then echo "✗ something already answers on :$PORT"; exit 1; fi
  OUT=$(mktemp -d "${TMPDIR:-/tmp}/voicestudio-natural.XXXXXX")
  N="$ROOT/server/voice/voicestudio_natural.py"; B="$ROOT/server/voice/voicestudio_bench.py"
  VSENV="OMNIVOICE_DATA_DIR=$VS_HOME/data OMNIVOICE_LOG_DIR=$MUX_HOME/logs/voicestudio OMNIVOICE_CACHE_DIR=$VS_COLD/cache HF_HOME=$VS_COLD/hf TORCH_HOME=$VS_COLD/torch XDG_CACHE_HOME=$VS_COLD/xdg OMNIVOICE_ANALYTICS_DISABLED=1 OMNIVOICE_DIAGNOSTICS_DISABLED=1 HF_HUB_DISABLE_TELEMETRY=1 HF_HUB_OFFLINE=1"
  echo "→ her references from NST (nb.no, CC0), and a lively one from her own session"
  "$VENV/bin/python" -I "$N" refs "$OUT" "$ROOT/server/voice/elin-sv188.json" "$ROOT/server/voice/elin-natural.json"
  "$VENV/bin/python" -I "$N" plan "$OUT" "$ROOT/server/voice/elin-natural.json" "$VS_COLD/models" a
  if grep -q '"id"' "$OUT/plan-mlx.json"; then
    echo "→ A: VoxCPM2 on the spoken lines, and the designed source voices (mlx-audio, in-process)"
    # shellcheck disable=SC2086
    (cd "$SRC/backend" && env $VSENV BENCH_KEEP=1 "$VENV/bin/python" -I "$B" mlx "$OUT" "$OUT/plan-mlx.json" "$SRC/backend")
  fi
  if grep -q '"id"' "$OUT/plan-vs.json"; then
    start_server "$BASE_WEIGHTS"
    echo "→ A: CosyVoice 3 instruct / IndexTTS 2.5 emotion through /generate"
    # shellcheck disable=SC2086
    (cd "$SRC/backend" && env $VSENV BENCH_KEEP=1 "$VENV/bin/python" -I "$B" vs "$OUT" "$OUT/plan-vs.json" "http://127.0.0.1:$PORT" "$SRC/backend")
    stop_server
  fi
  "$VENV/bin/python" -I "$N" plan "$OUT" "$ROOT/server/voice/elin-natural.json" "$VS_COLD/models" vc
  if grep -q '"id"' "$OUT/plan-vc.json"; then
    echo "→ VC: the designed voices to her timbre (Seed-VC, its own venv, offline)"
    env HF_HOME="$SVC_COLD/hf" HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1 \
      PYTORCH_ENABLE_MPS_FALLBACK=1 "$SVC_VENV/bin/python" -I "$N" vc "$OUT" "$OUT/plan-vc.json" "$SVC_SRC" 2>&1 \
      | grep -v -E 'FutureWarning|UserWarning|warnings.warn|^ *$' || true
  fi
  "$VENV/bin/python" -I "$N" plan "$OUT" "$ROOT/server/voice/elin-natural.json" "$VS_COLD/models" c
  if grep -q '"id"' "$OUT/plan-mlx.json"; then
    echo "→ C: VoxCPM2, her long reference + a converted chatty prompt to continue from"
    # shellcheck disable=SC2086
    (cd "$SRC/backend" && env $VSENV BENCH_KEEP=1 "$VENV/bin/python" -I "$B" mlx "$OUT" "$OUT/plan-mlx.json" "$SRC/backend")
  fi
  rm -f "$OUT"/ref-*.wav "$OUT"/plan-*.json "$OUT/refs.json"
  echo "→ every take: AudioSeal (added where missing), checked, printed"
  # shellcheck disable=SC2086
  (cd "$SRC/backend" && env $VSENV "$VENV/bin/python" -I "$N" finish "$OUT" "$SRC/backend")
fi
echo "✓ voicestudio.sh done"
