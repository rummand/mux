#!/bin/sh
# Reference video with sound on this Mac: MiniMax H3 Singularity V2 Ref2VA (WAS's pruned fine-tune of MiniMax H3, in
# SarthakRawool's MLX int8 build) run by Shuttrr's engine (sarthakrawool/shuttrr, MIT) — model `minimax-h3-singularity-v2`,
# route `video-singularity`. A clip with its own soundtrack of what 1–9 reference pictures show, doing what the prompt
# says. What it is, its licence and what was measured: docs/video-singularity.md.
# server/video/singularity_server.py on 127.0.0.1:8331 (launchd com.mux.video-singularity) runs one Shuttrr worker per
# job; no AI mark in the clip unless a request asks for one (`label`).
# Opt-in only (caps.optIn): no tenant reaches it unless its `allowed` names it ("+video-singularity"); this script opens
# it to nobody here; --railway opens it to Thread on Railway.
#   ./deploy/video-singularity.sh                  install what is missing (pinned), fetch the weights (pinned, ~54 GB
#                                                  once), (re)load the agent, register model and route, then a 2 s test
#                                                  clip from a reference picture mux's image server draws
#   ./deploy/video-singularity.sh --ref face.png   the test clip from this picture instead
#   ./deploy/video-singularity.sh --no-test        the same without the test clip (the Mac's memory is left alone)
#   ./deploy/video-singularity.sh --railway        also on Railway's mux: route video-singularity → mac-studio/<model>,
#                                                  named for tenant thread (owner, 2026-12-22: "Yes go"); this Mac lets
#                                                  gateway-railway use the opt-in model
# Keys and tokens are never printed.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MUX_HOME="$HOME/.mux"
AGENTS="$HOME/Library/LaunchAgents"
CODE="$MUX_HOME/src/shuttrr"
VENV="$MUX_HOME/singularity-venv"
HOME_DIR="$MUX_HOME/shuttrr-home"
PORT=8331
LABEL=com.mux.video-singularity
MODEL_ID=minimax-h3-singularity-v2
ROUTE=video-singularity
# Pinned: the engine's commit and the weights' revision (docs/video-singularity.md). Change them together, then test.
SHUTTRR_REPO=https://github.com/sarthakrawool/shuttrr.git
SHUTTRR_REV=22a8b6c0a2577c2caa465790b948eb7c74da76d6   # 0.4.5+, 2026-12-15
WEIGHTS_REPO=SarthakRawool/MiniMax-H3-Singularity-V2-Ref2VA-MLX-8bit
WEIGHTS_REV=ace213d31be0a4e31f9d2539c83e979f3b37aad1
WEIGHTS="$MUX_HOME/models/minimax-h3-singularity-v2-ref2va-mlx-8bit"
TEST=1
REF=
RAILWAY=
while [ $# -gt 0 ]; do
  case "$1" in
    --no-test) TEST= ;;
    --railway) RAILWAY=1 ;;
    --ref) REF="$2"; shift ;;
    *) echo "unknown flag $1"; exit 2 ;;
  esac
  shift
done
[ "$(uname -s)" = Darwin ] && [ "$(uname -m)" = arm64 ] || { echo "Run this on the Mac (Apple Silicon)."; exit 2; }
command -v ffmpeg >/dev/null || { echo "ffmpeg is needed (brew install ffmpeg)"; exit 1; }
command -v hf >/dev/null || { echo "the Hub CLI is needed (brew install huggingface-cli)"; exit 1; }
PY=/opt/homebrew/bin/python3.11
[ -x "$PY" ] || { echo "Python 3.11 is needed (brew install python@3.11)"; exit 1; }
. "$MUX_HOME/mux.env"
MUX="http://127.0.0.1:${MUX_PORT:-7070}/api/admin"
api() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$MUX$2"; }
js() { node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);$1})"; }
mkdir -p "$MUX_HOME/logs" "$MUX_HOME/models" "$MUX_HOME/src" "$AGENTS" "$HOME_DIR"

echo "→ Shuttrr at ${SHUTTRR_REV%"${SHUTTRR_REV#????????}"} (MIT) in $CODE, its engine in $VENV"
[ -d "$CODE/.git" ] || git clone -q "$SHUTTRR_REPO" "$CODE"
if [ "$(git -C "$CODE" rev-parse HEAD)" != "$SHUTTRR_REV" ]; then
  git -C "$CODE" fetch -q origin
  git -C "$CODE" checkout -q "$SHUTTRR_REV"
fi
[ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
"$VENV/bin/pip" install -q -e "$CODE[mlx]" pillow
# what this model needs beyond the engine (Shuttrr's catalog lists it; its app installs every model's)
NEEDS=$("$VENV/bin/python" -c 'from shutter.core.catalog import CATALOG; print(" ".join(CATALOG["singularity-v2-ref2va"]["needs"]))')
# shellcheck disable=SC2086
"$VENV/bin/pip" install -q $NEEDS 'tokenizers<1'   # 1.0 dropped Tokenizer.encode, which Shuttrr calls
"$VENV/bin/python" -c "import mlx.core as mx, shutter.worker, numpy, PIL; print('  mlx', mx.__version__)"

echo "→ weights (pinned; ~54 GB once, the optional 2x detail decoder left out): $WEIGHTS_REPO"
if [ ! -f "$WEIGHTS/transformer/block-49.safetensors" ]; then
  FREE_GB=$(df -g "$MUX_HOME/models" | awk 'NR == 2 { print $4 }')
  HAVE_GB=$(du -sg "$WEIGHTS" 2>/dev/null | awk '{ print $1 }')
  [ "$FREE_GB" -ge $((54 - ${HAVE_GB:-0} + 8)) ] || { echo "only $FREE_GB GB free; ~$((54 - ${HAVE_GB:-0})) GB to fetch and 8 GB kept free"; exit 1; }
fi
hf download "$WEIGHTS_REPO" --revision "$WEIGHTS_REV" --exclude 'x2/*' --local-dir "$WEIGHTS" >/dev/null
[ -f "$WEIGHTS/transformer/block-49.safetensors" ] && [ -f "$WEIGHTS/video_vae/source/model.safetensors" ] || { echo "✗ weights incomplete"; exit 1; }
echo "  $(du -sh "$WEIGHTS" | awk '{print $1}') on disk"

echo "→ Shuttrr's config ($HOME_DIR/config.json: this model only)"
cat > "$HOME_DIR/config.json" <<CFG
{"models": {"singularity-v2-ref2va": {"adapter": "singularity-v2-ref2va", "dir": "$WEIGHTS"}}}
CFG

echo "→ tests (stand-in worker, no weights)"
"$VENV/bin/python" "$ROOT/server/video/test_singularity_server.py" 2>/dev/null | tail -1

echo "→ launchd agent $LABEL on :$PORT"
cat > "$AGENTS/$LABEL.plist" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>$VENV/bin/python</string><string>$ROOT/server/video/singularity_server.py</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>ProcessType</key><string>Interactive</string>
  <key>WorkingDirectory</key><string>$HOME_DIR</string>
  <key>StandardOutPath</key><string>$MUX_HOME/logs/video-singularity.log</string>
  <key>StandardErrorPath</key><string>$MUX_HOME/logs/video-singularity.log</string>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
    <key>HF_HUB_OFFLINE</key><string>1</string>
    <key>MUX_SINGULARITY_PORT</key><string>$PORT</string>
    <key>MUX_SINGULARITY_MODEL</key><string>$MODEL_ID</string>
    <key>MUX_SINGULARITY_DIR</key><string>$WEIGHTS</string>
    <key>MUX_SINGULARITY_HOME</key><string>$HOME_DIR</string>
  </dict>
</dict></plist>
PL
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
sleep 1
launchctl bootstrap "gui/$(id -u)" "$AGENTS/$LABEL.plist" 2>/dev/null || { sleep 3; launchctl bootstrap "gui/$(id -u)" "$AGENTS/$LABEL.plist"; }
for i in $(seq 1 30); do curl -sf -o /dev/null "http://127.0.0.1:$PORT/health" && break; sleep 1; done
curl -sf -o /dev/null "http://127.0.0.1:$PORT/health" || { echo "✗ the video-singularity server is not up: see $MUX_HOME/logs/video-singularity.log"; exit 1; }

echo "→ model $MODEL_ID (opt-in) and route $ROUTE in mux on this Mac"
NOTES="MiniMax H3 Singularity V2 Ref2VA (WAS's pruned fine-tune of MiniMax H3; SarthakRawool's MLX int8 build; MiniMax H3 Community License: keep LICENSE/NOTICE, outputs may not train other models, show MiniMax H3 in commercial products) via Shuttrr (MIT) in MLX: a clip with its own soundtrack from 1-9 reference pictures and a prompt, 4 steps, 24 fps, up to 864x480, 1-10 s. One Shuttrr worker per job (com.mux.video-singularity, :$PORT), nothing held between jobs. No AI mark unless a request asks (label). Opt-in: a tenant needs +$ROUTE. docs/video-singularity.md"
MODEL=$(node -e 'console.log(JSON.stringify({id:process.argv[1],display_name:"MiniMax H3 Singularity V2 (video-singularity; opt-in)",kind:"video",backend:"external",base_url:"http://127.0.0.1:"+process.argv[2]+"/v1",upstream_model:process.argv[1],size_bytes:30000000000,caps:{quality:8,speed:3,optIn:true},notes:process.argv[3]}))' "$MODEL_ID" "$PORT" "$NOTES")
api POST /models "$MODEL" >/dev/null 2>&1 || api PATCH "/models/$MODEL_ID" "$MODEL" >/dev/null
api PUT "/routes/$ROUTE" '{"kind":"video","strategy":"priority","candidates":["'$MODEL_ID'"],"description":"Reference video with sound (MiniMax H3 Singularity V2 in MLX): 1-9 reference pictures and a prompt, up to 864x480, 1-10 s; no AI mark unless asked (label). Opt-in: only for tenants whose allowed list names it (+video-singularity). docs/video-singularity.md"}' >/dev/null
api GET /models | js 'const m=j.find(m=>m.id==="'$MODEL_ID'");if(!m||!m.caps||m.caps.optIn!==true)throw new Error("'$MODEL_ID' is not opt-in here");console.log("  "+m.id+": opt-in, route '$ROUTE'")'

if [ -n "$RAILWAY" ]; then
  echo "→ Railway mux: route $ROUTE → mac-studio/$MODEL_ID, named for thread"
  . "$MUX_HOME/railway.env"
  GW="${MUX_GATEWAY_URL:-https://mux-production-0b55.up.railway.app}"
  gw() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_GATEWAY_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$GW/api/admin$2"; }
  curl -sf "$GW/health" | js 'process.exit((j.features||[]).includes("opt-in")?0:1)' \
    || { echo "✗ Railway's mux has no opt-in models: deploy main there first"; exit 1; }
  # Railway reaches this Mac as tenant gateway-railway, which must name the opt-in model too (as for Chroma, Ideogram)
  T=$(api GET /tenants | js 'const t=j.find(t=>t.id==="gateway-railway");if(!t)throw new Error("no tenant gateway-railway here");if(!t.allowed.includes("+'$MODEL_ID'"))console.log(JSON.stringify({allowed:[...t.allowed,"+'$MODEL_ID'"]}))')
  if [ -n "$T" ]; then api PUT /tenants/gateway-railway "$T" >/dev/null; echo "  this Mac: gateway-railway may use $MODEL_ID"; fi
  i=0; until gw GET /models | js 'process.exit(j.some(m=>m.id==="mac-studio/'$MODEL_ID'"&&m.enabled&&m.caps&&m.caps.optIn===true)?0:1)' 2>/dev/null; do i=$((i + 5)); [ $i -lt 180 ] || { echo "✗ the gateway has not synced mac-studio/$MODEL_ID (with optIn) yet: run again in a minute"; exit 1; }; sleep 5; done
  gw PUT "/routes/$ROUTE" '{"kind":"video","strategy":"priority","candidates":["mac-studio/'$MODEL_ID'"],"description":"Reference video with sound (MiniMax H3 Singularity V2 on the Mac): 1-9 reference pictures and a prompt, up to 864x480, 1-10 s; no AI mark unless asked (label). Opt-in (+video-singularity). docs/video-singularity.md"}' >/dev/null
  T=$(gw GET /tenants | js 'const t=j.find(t=>t.id==="thread");if(!t)throw new Error("no tenant thread on Railway");if(!t.allowed.includes("+'$ROUTE'"))console.log(JSON.stringify({allowed:[...t.allowed,"+'$ROUTE'"]}))')
  if [ -n "$T" ]; then gw PUT /tenants/thread "$T" >/dev/null; fi
  echo "  ✓ Railway mux: route $ROUTE; thread: +$ROUTE"
fi

[ -n "$TEST" ] || { echo "✓ video-singularity: $MODEL_ID on :$PORT (no test clip)"; exit 0; }
if [ -z "$REF" ]; then
  echo "→ a reference picture from mux's image server (FLUX.2 klein, :8312)"
  REF="$MUX_HOME/logs/video-singularity-ref.png"
  curl -sf -H "content-type: application/json" \
    -d '{"model":"flux2-klein-4b-q4","prompt":"A photo of a smiling woman in a green raincoat on a city street, natural light, waist up","size":"768x1024","seed":7}' \
    "http://127.0.0.1:8312/v1/images/generations" | node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>require("fs").writeFileSync(process.argv[1],Buffer.from(JSON.parse(s).data[0].b64_json,"base64")))' "$REF"
fi
[ -f "$REF" ] || { echo "✗ no reference picture at $REF"; exit 1; }
echo "→ a 2 s test clip with sound, straight from the server (640x352; loads the model for the job: minutes)"
OUT="$MUX_HOME/logs/video-singularity-test.mp4"
rm -f "$OUT"
BODY="$MUX_HOME/logs/video-singularity-test.json"
node -e 'const fs=require("fs");fs.writeFileSync(process.argv[2],JSON.stringify({model:"video-singularity",prompt:"She looks into the camera, smiles and says hello, cars pass behind her",seconds:2,size:"640x352",seed:7,reference_images_b64:[fs.readFileSync(process.argv[1]).toString("base64")]}))' "$REF" "$BODY"
ID=$(curl -sf -H "content-type: application/json" --data-binary "@$BODY" "http://127.0.0.1:$PORT/v1/videos/generations" | js 'console.log(j.id)')
rm -f "$BODY"
T0=$(date +%s)
while :; do
  S=$(curl -sf "http://127.0.0.1:$PORT/v1/videos/$ID" | js 'console.log(j.status+" "+Math.round(j.progress*100)+"%"+(j.error?" "+j.error.message:"")+(j.stats?" "+j.stats.seconds+" s, peak "+j.stats.peak_gb+" GB":"")+(j.label_burned?" (label burned)":" (no mark)"))')
  case "$S" in
    succeeded*) echo "  $S"; break ;;
    failed*|cancelled*) echo "✗ test clip: $S (see $MUX_HOME/logs/video-singularity.log)"; exit 1 ;;
  esac
  [ $(( $(date +%s) - T0 )) -lt 3600 ] || { echo "✗ test clip: not done after an hour ($S)"; exit 1; }
  printf '  %s, %s s\n' "$S" "$(( $(date +%s) - T0 ))"
  sleep 15
done
curl -sf -o "$OUT" "http://127.0.0.1:$PORT/v1/videos/$ID/content"
echo "  wrote $OUT in $(( $(date +%s) - T0 )) s — record it in docs/video-singularity.md"
echo "✓ video-singularity: $MODEL_ID on :$PORT — POST /v1/videos/generations with model video-singularity (opt-in tenants only)"
