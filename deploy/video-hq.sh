#!/bin/sh
# High-quality video on this Mac: LTX-2.3 22B (Lightricks), int8, in MLX through dgrauet/ltx-2-mlx — model `ltx-2.3-22b`,
# route `video-hq`. Image to video from a first frame at up to 1344×768, and video that follows a depth, pose or edge pass
# (Lightricks' Union-Control IC-LoRA). Why this model, its licence and what was measured: docs/video-hq.md.
# server/video/hq_server.py on 127.0.0.1:8330 (launchd com.mux.video-hq) runs one ltx-2-mlx process per job and burns
# the AI label into every frame (it cannot be turned off).
# Opt-in only (caps.optIn): no tenant reaches it unless its `allowed` names it ("+video-hq"); this script opens it to
# nobody, and nothing here touches Railway.
#   ./deploy/video-hq.sh            install what is missing (pinned), fetch the weights (pinned, ~38 GB once), (re)load
#                                   the agent, register model and route on this Mac, then a 2 s test clip
#   ./deploy/video-hq.sh --no-test  the same without the test clip (nothing is loaded: the Mac's memory is left alone)
# Keys and tokens are never printed.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MUX_HOME="$HOME/.mux"
AGENTS="$HOME/Library/LaunchAgents"
CODE="$MUX_HOME/ltx-2-mlx"
VENV="$MUX_HOME/video-hq-venv"
HF="$MUX_HOME/video-venv/bin/hf"   # the Wan server's venv has the Hub CLI; deploy/video.sh makes it
PORT=8330
LABEL=com.mux.video-hq
MODEL_ID=ltx-2.3-22b
ROUTE=video-hq
# Pinned: the port's release and every weight repo's revision (docs/video-hq.md). Change them together, then run the test.
LTX_MLX_REPO=https://github.com/dgrauet/ltx-2-mlx.git
LTX_MLX_REV=b82b97e3d000e01361f8cfcb745244b15b89a521   # v0.18.0
PACK_REPO=dgrauet/ltx-2.3-mlx-q8
PACK_REV=69f8f11996b7b2ee54e82d0db7a5acad14b8685d
PACK="$MUX_HOME/models/ltx-2.3-mlx-q8"
GEMMA_REPO=mlx-community/gemma-3-12b-it-4bit
GEMMA_REV=86cc6a8dedbc456dd0e4af01a9d09f396f77e558
GEMMA="$MUX_HOME/models/gemma-3-12b-it-4bit-mlx"
LORA_REPO=Lightricks/LTX-2.3-22b-IC-LoRA-Union-Control
LORA_REV=20a580c8606c06a0988d40375a61309e0fe5893d
LORA_DIR="$MUX_HOME/models/ltx-2.3-ic-lora-union-control"
LORA="$LORA_DIR/ltx-2.3-22b-ic-lora-union-control-ref0.5.safetensors"
TEST=1
for a in "$@"; do case "$a" in --no-test) TEST= ;; *) echo "unknown flag $a"; exit 2 ;; esac; done
[ "$(uname -s)" = Darwin ] && [ "$(uname -m)" = arm64 ] || { echo "Run this on the Mac (Apple Silicon)."; exit 2; }
command -v uv >/dev/null || { echo "uv is needed (brew install uv)"; exit 1; }
command -v ffmpeg >/dev/null || { echo "ffmpeg is needed (brew install ffmpeg)"; exit 1; }
[ -x "$HF" ] || { echo "no Hub CLI at $HF: run ./deploy/video.sh first (it makes the video venv)"; exit 1; }
. "$MUX_HOME/mux.env"
MUX="http://127.0.0.1:${MUX_PORT:-7070}/api/admin"
api() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$MUX$2"; }
js() { node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);$1})"; }
mkdir -p "$MUX_HOME/logs" "$MUX_HOME/models" "$AGENTS"

echo "→ ltx-2-mlx at ${LTX_MLX_REV%"${LTX_MLX_REV#????????}"} (MIT) in $CODE, its locked packages in $VENV"
[ -d "$CODE/.git" ] || git clone -q "$LTX_MLX_REPO" "$CODE"
if [ "$(git -C "$CODE" rev-parse HEAD)" != "$LTX_MLX_REV" ]; then
  git -C "$CODE" fetch -q origin
  git -C "$CODE" checkout -q "$LTX_MLX_REV"
fi
(cd "$CODE" && UV_PROJECT_ENVIRONMENT="$VENV" uv sync --frozen --python 3.12 -q)
"$VENV/bin/python" -c "import mlx.core as mx, ltx_pipelines_mlx, numpy, PIL; print('  mlx', mx.__version__)"

echo "→ weights (pinned; ~38 GB once): $PACK_REPO (distilled transformer only), $GEMMA_REPO, $LORA_REPO"
need_gb=0
[ -f "$PACK/transformer-distilled-1.1.safetensors" ] || need_gb=$((need_gb + 30))
[ -f "$GEMMA/model-00002-of-00002.safetensors" ] || need_gb=$((need_gb + 8))
if [ $need_gb -gt 0 ]; then
  FREE_GB=$(df -g "$MUX_HOME/models" | awk 'NR == 2 { print $4 }')
  [ "$FREE_GB" -ge $((need_gb + 40)) ] || { echo "only $FREE_GB GB free; $need_gb GB to fetch and 40 GB kept free"; exit 1; }
fi
# The pack carries three transformers (dev, distilled, distilled 1.1) and the dev model's LoRAs: the distilled pipeline
# reads only distilled 1.1, the connector, the VAEs, the x2 upscaler and the audio parts (87 GB → 30 GB)
"$HF" download "$PACK_REPO" --revision "$PACK_REV" --local-dir "$PACK" \
  --include transformer-distilled-1.1.safetensors --include connector.safetensors --include 'vae_*' \
  --include audio_vae.safetensors --include vocoder.safetensors --include 'spatial_upscaler_x2_v1_1*' \
  --include '*.json' --include LICENSE --include README.md >/dev/null
"$HF" download "$GEMMA_REPO" --revision "$GEMMA_REV" --local-dir "$GEMMA" >/dev/null
"$HF" download "$LORA_REPO" --revision "$LORA_REV" --local-dir "$LORA_DIR" >/dev/null
[ -f "$PACK/transformer-distilled-1.1.safetensors" ] && [ -f "$LORA" ] || { echo "✗ weights incomplete"; exit 1; }
echo "  $(du -sh "$PACK" "$GEMMA" "$LORA_DIR" | awk '{print $1}' | tr '\n' ' ')on disk"

echo "→ tests (stand-in ltx-2-mlx, no weights)"
"$VENV/bin/python" "$ROOT/server/video/test_hq_server.py" 2>/dev/null | tail -1

echo "→ launchd agent $LABEL on :$PORT"
cat > "$AGENTS/$LABEL.plist" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>$VENV/bin/python</string><string>$ROOT/server/video/hq_server.py</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardOutPath</key><string>$MUX_HOME/logs/video-hq.log</string>
  <key>StandardErrorPath</key><string>$MUX_HOME/logs/video-hq.log</string>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
    <key>HF_HUB_OFFLINE</key><string>1</string>
    <key>MUX_HQ_PORT</key><string>$PORT</string>
    <key>MUX_HQ_MODEL</key><string>$MODEL_ID</string>
    <key>MUX_HQ_PACK</key><string>$PACK</string>
    <key>MUX_HQ_GEMMA</key><string>$GEMMA</string>
    <key>MUX_HQ_CONTROL_LORA</key><string>$LORA</string>
  </dict>
</dict></plist>
PL
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
sleep 1
launchctl bootstrap "gui/$(id -u)" "$AGENTS/$LABEL.plist" 2>/dev/null || { sleep 3; launchctl bootstrap "gui/$(id -u)" "$AGENTS/$LABEL.plist"; }
for i in $(seq 1 30); do curl -sf -o /dev/null "http://127.0.0.1:$PORT/health" && break; sleep 1; done
curl -sf -o /dev/null "http://127.0.0.1:$PORT/health" || { echo "✗ the video-hq server is not up: see $MUX_HOME/logs/video-hq.log"; exit 1; }

echo "→ model $MODEL_ID (opt-in) and route $ROUTE in mux on this Mac"
NOTES="LTX-2.3 22B distilled int8 (Lightricks, LTX-2.x Community License: free under USD 10M revenue, Attachment A use rules, keep AI disclosures) via dgrauet/ltx-2-mlx v0.18.0 (MIT) in MLX: image to video from a first frame, and depth/pose/edge control (Union-Control IC-LoRA), up to 1344x768, 24 fps, 1-8 s. One ltx-2-mlx process per job (com.mux.video-hq, :$PORT), nothing held between jobs; 36 GB free to start. The AI label is always burned in. Opt-in: a tenant needs +$ROUTE. docs/video-hq.md"
MODEL=$(node -e 'console.log(JSON.stringify({id:process.argv[1],display_name:"LTX-2.3 22B (video-hq; opt-in)",kind:"video",backend:"external",base_url:"http://127.0.0.1:"+process.argv[2]+"/v1",upstream_model:process.argv[1],size_bytes:38000000000,caps:{quality:8,speed:2,optIn:true},notes:process.argv[3]}))' "$MODEL_ID" "$PORT" "$NOTES")
api POST /models "$MODEL" >/dev/null 2>&1 || api PATCH "/models/$MODEL_ID" "$MODEL" >/dev/null
api PUT "/routes/$ROUTE" '{"kind":"video","strategy":"priority","candidates":["'$MODEL_ID'"],"description":"High-quality video (LTX-2.3 22B in MLX): a first frame and a prompt, or a depth/pose/edge pass, at up to 1344x768; the AI label burned in. Opt-in: only for tenants whose allowed list names it (+video-hq). docs/video-hq.md"}' >/dev/null
api GET /models | js 'const m=j.find(m=>m.id==="'$MODEL_ID'");if(!m||!m.caps||m.caps.optIn!==true)throw new Error("'$MODEL_ID' is not opt-in here");console.log("  "+m.id+": opt-in, route '$ROUTE'")'

[ -n "$TEST" ] || { echo "✓ video-hq: $MODEL_ID on :$PORT (no test clip)"; exit 0; }
echo "→ a 2 s test clip, straight from the server (768x448, 24 fps; loads ~30 GB for the job: minutes)"
OUT="$MUX_HOME/logs/video-hq-test.mp4"
rm -f "$OUT"
ID=$(curl -sf -H "content-type: application/json" \
  -d '{"model":"video-hq","prompt":"A red bicycle leaning on a brick wall in soft morning light, the camera slowly pans right","seconds":2,"size":"768x448","seed":7}' \
  "http://127.0.0.1:$PORT/v1/videos/generations" | js 'console.log(j.id)')
T0=$(date +%s)
while :; do
  S=$(curl -sf "http://127.0.0.1:$PORT/v1/videos/$ID" | js 'console.log(j.status+" "+Math.round(j.progress*100)+"%"+(j.error?" "+j.error.message:"")+(j.stats?" "+j.stats.seconds+" s, peak "+j.stats.peak_gb+" GB":"")+(j.label_burned?" (label burned)":""))')
  case "$S" in
    succeeded*) echo "  $S"; break ;;
    failed*|cancelled*) echo "✗ test clip: $S (see $MUX_HOME/logs/video-hq.log)"; exit 1 ;;
  esac
  [ $(( $(date +%s) - T0 )) -lt 3600 ] || { echo "✗ test clip: not done after an hour ($S)"; exit 1; }
  printf '  %s, %s s\n' "$S" "$(( $(date +%s) - T0 ))"
  sleep 15
done
curl -sf -o "$OUT" "http://127.0.0.1:$PORT/v1/videos/$ID/content"
echo "  wrote $OUT in $(( $(date +%s) - T0 )) s — record it in docs/video-hq.md"
echo "✓ video-hq: $MODEL_ID on :$PORT — POST /v1/videos/generations with model video-hq (opt-in tenants only)"
