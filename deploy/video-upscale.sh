#!/bin/sh
# Video upscaling on this Mac: Kandinsky 6.0 VSR 2.0 (kandinskylab, MIT; the 2-step distilled Diffusers bundle) run
# in MLX by Shuttrr's engine (sarthakrawool/shuttrr, MIT, adapter kandinsky-vsr) — model `kandinsky-vsr-2`, route
# `video-upscale`. A clip in, the same clip 2x (or 4x) its size out, its sound kept: FastH3 Omni's 704x1280 portrait
# → 1408x2560 for the iPhone. Why, its licence and what to measure: docs/video-upscale.md.
# server/video/upscale_server.py on 127.0.0.1:8335 (launchd com.mux.video-upscale); one Shuttrr worker per job, on the
# Mac-wide video GPU lock; no AI mark unless a request asks (`label`). Opt-in: a tenant needs "+video-upscale". No
# fallback route.
#   ./deploy/video-upscale.sh             install what is missing (Shuttrr at video-h3's pin), make room with cold
#                                         storage if the internal disk is short, fetch the weights (pinned, 16.3 GB,
#                                         every file's SHA-256 checked), (re)load the agent, register model, route and
#                                         cold-storage folder, then upscale the newest H3 portrait test clip
#                                         (~/.mux/logs/video-h3-test-portrait.mp4, 704x1280) x2 to 1408x2560
#   ./deploy/video-upscale.sh --no-test   the same without the test
#   ./deploy/video-upscale.sh --railway   also on Railway's mux: route video-upscale → mac-studio/kandinsky-vsr-2, for
#                                         the tenants in H3_TENANTS (default: thread)
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
CODE="$MUX_HOME/src/shuttrr"
VENV="$MUX_HOME/singularity-venv"         # the same engine and pin as video-singularity and video-h3
HOME_DIR="$MUX_HOME/shuttrr-upscale-home"  # its own Shuttrr config, naming only this model
PORT=8335
LABEL=com.mux.video-upscale
MODEL_ID=kandinsky-vsr-2
ROUTE=video-upscale
SHUTTER_ID=kandinsky-vsr-2.0
SHUTTRR_REPO=https://github.com/sarthakrawool/shuttrr.git
SHUTTRR_REV=22a8b6c0a2577c2caa465790b948eb7c74da76d6   # as video-h3.sh
WEIGHTS_REPO=kandinskylab/Kandinsky-6.0-VSR-2.0-distilled2steps-Diffusers
WEIGHTS_REV=97dec7ebe8b617aecbaac1938d265c7b6cdb35a3   # Shuttrr's KANDINSKY_VSR pin
WEIGHTS="$M/kandinsky-6.0-vsr-2.0-distilled2steps"
TEST=1 RAILWAY=
while [ $# -gt 0 ]; do
  case "$1" in --no-test) TEST= ;; --railway) RAILWAY=1 ;; *) echo "unknown flag $1"; exit 2 ;; esac
  shift
done
PY=/opt/homebrew/bin/python3.11
[ -x "$PY" ] || { echo "Python 3.11 is needed (brew install python@3.11)"; exit 1; }
command -v ffprobe >/dev/null || { echo "ffprobe is needed (brew install ffmpeg)"; exit 1; }

echo "→ Shuttrr at ${SHUTTRR_REV%"${SHUTTRR_REV#????????}"} (MIT) in $CODE, its engine in $VENV"
[ -d "$CODE/.git" ] || git clone -q "$SHUTTRR_REPO" "$CODE"
if [ "$(git -C "$CODE" rev-parse HEAD)" != "$SHUTTRR_REV" ]; then git -C "$CODE" fetch -q origin; git -C "$CODE" checkout -q "$SHUTTRR_REV"; fi
[ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
"$VENV/bin/pip" install -q -e "$CODE[mlx]" pillow
NEEDS=$("$VENV/bin/python" -c "from shutter.core.catalog import CATALOG; print(' '.join(CATALOG['$SHUTTER_ID']['needs']))")
# shellcheck disable=SC2086
"$VENV/bin/pip" install -q $NEEDS

echo "→ weights (pinned, 16.3 GB): $WEIGHTS_REPO"
SUMS="$MUX_HOME/logs/kandinsky-vsr-2.sha256"
"$VENV/bin/python" -c "
from shutter.core.pinned_files import KANDINSKY_VSR as P
assert P['revision'] == '$WEIGHTS_REV', 'Shuttrr pins another revision: ' + P['revision']
print('\n'.join(f\"{f['sha256']}  {f['path']}\" for f in P['files'] if f['sha256']))" > "$SUMS"
FILES=$("$VENV/bin/python" -c "
from shutter.core.pinned_files import KANDINSKY_VSR as P
print(' '.join(f['path'] for f in P['files'] if f['sha256']))")
HAVE_GB=$(du -sg "$WEIGHTS" 2>/dev/null | awk '{ print $1 }')
h3_room $((17 - ${HAVE_GB:-0} + 25))   # 25 GB kept free beside it (mux's diskReserveGb)
# shellcheck disable=SC2086
h3_hf_fetch "$WEIGHTS_REPO" "$WEIGHTS_REV" "$WEIGHTS" $FILES   # the pinned files only (no promo assets)
h3_sha_check "$WEIGHTS" "$SUMS"
echo "  $(du -sh "$WEIGHTS" | awk '{print $1}') on disk (MIT, kandinskylab: README.md kept beside the weights)"
cat > "$HOME_DIR.json.tmp" <<CFG
{"models": {"$SHUTTER_ID": {"adapter": "kandinsky-vsr", "dir": "$WEIGHTS"}}}
CFG
mkdir -p "$HOME_DIR" && mv "$HOME_DIR.json.tmp" "$HOME_DIR/config.json"
"$VENV/bin/python" -c "
import os
os.environ['SHUTTER_HOME'] = '$HOME_DIR'
from shutter.adapters.kandinsky_vsr import KandinskyVSRAdapter
from pathlib import Path
a = KandinskyVSRAdapter.__new__(KandinskyVSRAdapter); a.model_dir = Path('$WEIGHTS')
p = a.problems(); assert not p, p
print('  Shuttrr reads the folder as Kandinsky VSR 2.0')" 2>/dev/null || echo "  (could not ask Shuttrr's adapter about the folder; the first job will say)"

echo "→ tests (stand-in worker, no weights)"
"$VENV/bin/python" "$ROOT/server/video/test_upscale_server.py" 2>/dev/null | tail -1

echo "→ launchd agent $LABEL"
h3_agent "$LABEL" "$PORT" "$MUX_HOME/logs/video-upscale.log" "$VENV/bin/python" "$ROOT/server/video/upscale_server.py" -- \
  MUX_UPSCALE_PORT=$PORT MUX_UPSCALE_MODEL=$MODEL_ID MUX_UPSCALE_ROUTE=$ROUTE MUX_UPSCALE_DIR="$WEIGHTS" \
  MUX_UPSCALE_HOME="$HOME_DIR" MUX_UPSCALE_SHUTTER_MODEL=$SHUTTER_ID MUX_UPSCALE_MIN_FREE_GB=16

# This Mac's mux must know POST /v1/videos/upscale too: Railway passes the request on to it
if ! curl -sf "http://127.0.0.1:${MUX_PORT:-7070}/health" | js 'process.exit((j.features||[]).includes("video-upscale")?0:1)'; then
  echo "→ mux on this Mac: build with /v1/videos/upscale, then restart with no request in flight"
  (cd "$ROOT" && npm run build -w server >/dev/null) || { echo "✗ npm run build"; exit 1; }
  i=0
  until api GET /system | js 'process.exit(Object.values(j.inflight||{}).reduce((a,b)=>a+b,0)?1:0)'; do
    i=$((i + 1)); [ $i -lt 300 ] || { echo "  still busy after 5 minutes: restarting anyway"; break; }; sleep 1
  done
  launchctl kickstart -k "gui/$(id -u)/com.mux.server"
  i=0; until curl -sf "http://127.0.0.1:${MUX_PORT:-7070}/health" | js 'process.exit((j.features||[]).includes("video-upscale")?0:1)' 2>/dev/null; do
    i=$((i + 1)); [ $i -lt 60 ] || { echo "✗ mux did not come back with /v1/videos/upscale (is this tree on main?)"; exit 1; }; sleep 2
  done
  echo "  mux is back, with /v1/videos/upscale"
fi

echo "→ model $MODEL_ID (opt-in), route $ROUTE, cold storage"
NOTES="Kandinsky 6.0 VSR 2.0, 2-step distilled (kandinskylab, MIT: keep the copyright notice) via Shuttrr (MIT) in MLX: a clip made 2x or 4x bigger and sharper, the source's sound kept; up to 361 frames, output at most 2560 on its long side (704x1280 x2 = 1408x2560). POST /v1/videos/upscale (video_b64, video_url or source_video_id). One Shuttrr worker per job (com.mux.video-upscale, :$PORT). No AI mark unless asked (label). Opt-in: +$ROUTE. docs/video-upscale.md"
# about 13 GB at the peak for 121 frames of 704x1280 x2 by Shuttrr's own model (16 GB counted; its memory plan picks what fits)
h3_register "$MODEL_ID" "$PORT" "$ROUTE" "Kandinsky VSR 2.0 (video-upscale; opt-in)" 16000000000 "$NOTES" \
  "Video upscaling (Kandinsky VSR 2.0 in MLX): POST /v1/videos/upscale with video_b64, video_url or source_video_id (an H3 clip you made), factor 2 or 4; sound kept; output at most 2560 on its long side. Opt-in (+video-upscale); no fallback. docs/video-upscale.md"
h3_folders "$MODEL_ID" "$WEIGHTS"

if [ -n "$RAILWAY" ]; then
  echo "→ Railway mux"
  # shellcheck disable=SC1091
  . "$MUX_HOME/railway.env"
  GW="${MUX_GATEWAY_URL:-https://mux-production-0b55.up.railway.app}"
  if ! curl -sf "$GW/health" | js 'process.exit((j.features||[]).includes("video-upscale")?0:1)'; then
    # Railway's mux is deployed with `railway up`, not from GitHub: upload a clean worktree of origin/main
    echo "  Railway's mux does not know POST /v1/videos/upscale yet: railway up of origin/main"
    git -C "$ROOT" fetch -q origin main
    WT=$(mktemp -d /tmp/mux-deploy.XXXXXX) && rmdir "$WT"
    git -C "$ROOT" worktree add --detach "$WT" origin/main >/dev/null
    (cd "$WT" && railway up --detach -p a5bf89be-0ec9-4d3d-afcc-40226c2a86f4 -e production -s mux) || { git -C "$ROOT" worktree remove --force "$WT"; echo "✗ railway up"; exit 1; }
    git -C "$ROOT" worktree remove --force "$WT"
    i=0; until curl -sf "$GW/health" | js 'process.exit((j.features||[]).includes("video-upscale")?0:1)' 2>/dev/null; do
      i=$((i + 10)); [ $i -lt 900 ] || { echo "✗ Railway's mux still lacks video-upscale after 15 min"; exit 1; }; sleep 10; done
    echo "  ✓ Railway's mux knows POST /v1/videos/upscale"
  fi
  h3_railway "$MODEL_ID" "$ROUTE" "Video upscaling (Kandinsky VSR 2.0 on the Mac): POST /v1/videos/upscale, factor 2 or 4, sound kept, output at most 2560 on its long side. Opt-in (+video-upscale); no fallback. docs/video-upscale.md"
fi

[ -n "$TEST" ] || { echo "✓ video-upscale: $MODEL_ID on :$PORT (no test)"; exit 0; }
# The newest H3 portrait test clip (deploy/video-h3.sh writes it: 352x640 drawn 2x = 704x1280)
SRC=$(ls -t "$MUX_HOME"/logs/video-h3*-test-portrait*.mp4 2>/dev/null | head -1 || true)
if [ -z "$SRC" ]; then
  echo "  no H3 portrait test clip in $MUX_HOME/logs: run ./deploy/video-h3.sh first (it writes video-h3-test-portrait.mp4)"
  echo "✓ video-upscale: $MODEL_ID on :$PORT (not tested)"
  exit 0
fi
IN=$(ffprobe -v error -select_streams v:0 -show_entries stream=width,height -of csv=p=0 "$SRC" | tr , x)
echo "→ test: $(basename "$SRC") ($IN) x2, straight from the server (loads the model: minutes)"
[ "$IN" = 704x1280 ] || echo "  (not 704x1280: the H3 clip was made without x2; the output will be $IN x2)"
OUT="$MUX_HOME/logs/video-upscale-test-portrait.mp4"
BODY="$MUX_HOME/logs/video-upscale-test.json"
node -e 'const fs=require("fs");fs.writeFileSync(process.argv[2],JSON.stringify({model:"video-upscale",factor:2,seed:7,video_b64:fs.readFileSync(process.argv[1]).toString("base64")}))' "$SRC" "$BODY"
id=$(curl -sf -H "content-type: application/json" --data-binary "@$BODY" "http://127.0.0.1:$PORT/v1/videos/upscale" | js 'console.log(j.id)')
rm -f "$BODY"
t0=$(date +%s)
while :; do
  S=$(curl -sf "http://127.0.0.1:$PORT/v1/videos/$id" | js 'console.log(j.status+" "+Math.round(j.progress*100)+"%"+(j.error?" "+j.error.message:"")+(j.stats?" — "+Object.entries(j.stats).map(([k,v])=>k+" "+v).join(", "):""))')
  case "$S" in
    succeeded*) echo "  $S"; break ;;
    failed*|cancelled*) echo "✗ $S"; exit 1 ;;
  esac
  [ $(( $(date +%s) - t0 )) -lt 7200 ] || { echo "✗ not done after 2 hours ($S)"; exit 1; }
  printf '  %s, %s s\n' "$S" "$(( $(date +%s) - t0 ))"
  sleep 30
done
curl -sf -o "$OUT" "http://127.0.0.1:$PORT/v1/videos/$id/content"
GOT=$(ffprobe -v error -select_streams v:0 -show_entries stream=width,height -of csv=p=0 "$OUT" | tr , x)
SOUND=$(ffprobe -v error -select_streams a -show_entries stream=codec_name -of csv=p=0 "$OUT" | head -1)
echo "  wrote $OUT ($GOT, sound: ${SOUND:-none}) in $(( $(date +%s) - t0 )) s wall"
echo "  record the time and peak in docs/video-upscale.md (Measured)"
echo "✓ video-upscale: $MODEL_ID on :$PORT — POST /v1/videos/upscale with model video-upscale (opt-in tenants only)"
