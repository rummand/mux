#!/bin/sh
# Images on this Mac, as a mux model: FLUX.2 [klein] 4B through mflux (MLX), for LBS Studio and anyone else.
#   ./deploy/images.sh            make room, install what is missing, (re)load the agent, register model and routes
#   ./deploy/images.sh --keep     the same, without unloading any loaded model first
#   ./deploy/images.sh --q4       the same model pre-quantised to 4 bits (mflux-community/flux2-klein-4b-mflux-q4,
#                                 Apache-2.0, 4.6 GB, pinned revision) as `flux2-klein-4b-q4`, for a Mac short of disk;
#                                 needs 15 GB free, not 30. Flags combine (--q4 --keep).
# What "make room" does: every loaded model that is neither pinned nor first on the agent route is unloaded
# (LBS Studio's assistant uses `agent`; pinned models are kept warm on purpose). Nothing is deleted.
# server/images/image_server.py runs on 127.0.0.1:8312 (com.mux.images) and answers /v1/images/generations and
# /v1/images/edits. It becomes the model `flux2-klein-4b` on the routes `image` and `image-edit`, which are the
# names LBS Studio asks for; a gateway that has this Mac as a node gets it as mac-studio/flux2-klein-4b.
# When FLUX 3 Image Klein's weights are on disk (deploy/image-edit-hq.sh fetches them), the same server also serves it
# as `flux3-image-klein-q8` on the route `image-edit-hq` (identity edits: Thread's try-on), one model in memory at a
# time; docs/image-edit.md. When Qwen-Image-2.1's weights and licence are on disk (deploy/qwen-image.sh fetches them),
# it also serves `qwen-image-2.1-q8` on the routes `image-qwen` and `image-edit-qwen` (docs/qwen-image.md).
# When FLUX.2 klein 9B's 8-bit weights are on this Mac or its drive (deploy/lora-training.sh --setup-base fetches them),
# it also serves `flux2-klein-9b-q8` on the routes `image-9b` and `image-edit-9b`, with LoRAs trained on the klein Base 9B
# (FLUX Non-Commercial License v2.1: allowed, we are research; docs/lora-training.md).
# When FLUX.2 klein Base 4B's bf16 weights are on this Mac or its drive (the LoRA trainer's own copy, deploy/lora-training.sh
# --setup-base), it also serves `flux2-klein-base-4b` on the route `image-base`: text to image on the undistilled model,
# 50 steps with CFG 4, with the flux2 LoRAs trained on it (Apache-2.0; docs/lora-training.md). Nothing is downloaded for it.
# The agent is restarted only when the server is idle (no image being made); it waits up to 30 minutes for that.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MUX_HOME="$HOME/.mux"
AGENTS="$HOME/Library/LaunchAgents"
VENV="$MUX_HOME/images-venv"
HF_CACHE="$MUX_HOME/models/hf"
MFLUX_VERSION=0.24.0
PORT=8312
KEEP=; Q4=
for a in "$@"; do case "$a" in --keep) KEEP=1 ;; --q4) Q4=1 ;; *) echo "unknown flag $a"; exit 2 ;; esac; done
MODEL_ID=flux2-klein-4b
Q4_REPO=mflux-community/flux2-klein-4b-mflux-q4
Q4_REV=794cd159538149ad9830848508c31f0ea7088e58
Q4_DIR="$MUX_HOME/models/flux2-klein-4b-mflux-q4"
[ -z "$Q4" ] || MODEL_ID=flux2-klein-4b-q4
. "$MUX_HOME/mux.env"
MUX="http://127.0.0.1:${MUX_PORT:-7070}/api/admin"
mkdir -p "$MUX_HOME/logs" "$HF_CACHE" "$AGENTS"

api() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$MUX$2"; }

if [ -z "$KEEP" ]; then
  echo "→ make room: unload what is loaded but not pinned and not first on the agent route"
  api GET /models > "$MUX_HOME/logs/images-models.json"
  api GET /routes > "$MUX_HOME/logs/images-routes.json"
  node -e '
    const fs = require("fs");
    const models = JSON.parse(fs.readFileSync(process.argv[1], "utf8"));
    const agent = JSON.parse(fs.readFileSync(process.argv[2], "utf8")).find((r) => r.name === "agent");
    const keep = new Set([agent && agent.candidates[0]].filter(Boolean));
    for (const m of models) {
      if (!m.instance || m.backend === "node" || m.backend === "external") continue;
      const gb = m.instance.rssGb ?? m.instance.estimateGb ?? 0;
      const why = m.pinned ? "pinned" : keep.has(m.id) ? "first on agent" : "";
      console.log((why ? "keep   " : "unload ") + m.id.padEnd(32) + String(Math.round(gb * 10) / 10).padStart(6) + " GB" + (why ? "  (" + why + ")" : ""));
    }' "$MUX_HOME/logs/images-models.json" "$MUX_HOME/logs/images-routes.json" | tee "$MUX_HOME/logs/images-room.txt"
  for id in $(awk '$1 == "unload" { print $2 }' "$MUX_HOME/logs/images-room.txt"); do
    api POST "/models/$id/unload" >/dev/null && echo "  unloaded $id"
  done
fi

echo "→ mflux $MFLUX_VERSION"
PY="$(command -v python3.12 || command -v python3.11 || true)"
[ -n "$PY" ] || { echo "python 3.11 or 3.12 is needed (brew install python@3.12)"; exit 1; }
[ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
"$VENV/bin/python" -c "import mflux, importlib.metadata as m; assert m.version('mflux') == '$MFLUX_VERSION'" 2>/dev/null \
  || "$VENV/bin/pip" install -q "mflux==$MFLUX_VERSION"

FREE_GB=$(df -g "$HF_CACHE" | awk 'NR == 2 { print $4 }')
if [ -n "$Q4" ]; then
  echo "→ FLUX.2 [klein] 4B Q4 weights (4.6 GB, once) into $Q4_DIR, and one load to check them"
  [ -f "$Q4_DIR/transformer/0.safetensors" ] || [ "$FREE_GB" -ge 15 ] || { echo "only $FREE_GB GB free; 15 GB wanted"; exit 1; }
  [ -f "$Q4_DIR/transformer/0.safetensors" ] || "$VENV/bin/hf" download "$Q4_REPO" --revision "$Q4_REV" --local-dir "$Q4_DIR"
  IMAGE_ENV="MUX_IMAGE_MODEL=$MODEL_ID MUX_IMAGE_BASE_MODEL=flux2-klein-4b MUX_IMAGE_MODEL_PATH=$Q4_DIR"
  NOTES="mflux, FLUX.2 klein 4B pre-quantised to 4 bits (mflux-community/flux2-klein-4b-mflux-q4 @ ${Q4_REV%"${Q4_REV#???????}"}, Apache-2.0, 4.6 GB in $Q4_DIR): text to image and edits; server/images/image_server.py, com.mux.images. Loads on first use (~5 GB), lets go after 10 idle minutes; presence applies (polite: only when loaded)."
  NAME="FLUX.2 [klein] 4B Q4 (images)"
else
  echo "→ FLUX.2 [klein] 4B weights (~16 GB, once) into $HF_CACHE, and one load to check them"
  [ -d "$HF_CACHE/models--black-forest-labs--FLUX.2-klein-4B" ] || [ "$FREE_GB" -ge 30 ] || { echo "only $FREE_GB GB free; 30 GB wanted"; exit 1; }
  IMAGE_ENV="MUX_IMAGE_MODEL=$MODEL_ID"
  NOTES="mflux, FLUX.2 klein 4B 8-bit (Apache-2.0): text to image and edits; server/images/image_server.py, com.mux.images. Loads on first use, lets go after 10 idle minutes; presence applies (polite: only when loaded)."
  NAME="FLUX.2 [klein] 4B (images)"
fi
env HF_HUB_CACHE="$HF_CACHE" $IMAGE_ENV "$VENV/bin/python" "$ROOT/server/images/image_server.py" --warm
HQ_ID=flux3-image-klein-q8
HQ_DIR="$MUX_HOME/models/flux-3-image-klein-mflux-q8"
HQ=; [ -f "$HQ_DIR/transformer/0.safetensors" ] && HQ=1
# free memory FLUX 3 wants before it loads: its measured peak was 15.3 GB (docs/image-edit.md), so 18 leaves a margin
# without refusing whenever the chat model is resident (24 did, with 23 GB free)
[ -z "$HQ" ] || IMAGE_ENV="$IMAGE_ENV MUX_IMAGE_HQ_MODEL=$HQ_ID MUX_IMAGE_HQ_BASE_MODEL=flux3-image-klein MUX_IMAGE_HQ_MODEL_PATH=$HQ_DIR MUX_IMAGE_HQ_MIN_FREE_GB=${MUX_IMAGE_HQ_MIN_FREE_GB:-18}"
QWEN_ID=qwen-image-2.1-q8
QWEN_DIR="$MUX_HOME/models/qwen-image-2.1-mflux-q8"
QWEN=; [ -f "$QWEN_DIR/transformer/0.safetensors" ] && [ -f "$QWEN_DIR/LICENSE" ] && [ -f "$QWEN_DIR/NOTICE" ] && QWEN=1
# free memory Qwen-Image-2.1 wants before it loads: its measured peak (docs/qwen-image.md) and a margin
[ -z "$QWEN" ] || IMAGE_ENV="$IMAGE_ENV MUX_IMAGE_QWEN_MODEL=$QWEN_ID MUX_IMAGE_QWEN_MODEL_PATH=$QWEN_DIR MUX_IMAGE_QWEN_MIN_FREE_GB=${MUX_IMAGE_QWEN_MIN_FREE_GB:-30}"
K9_ID=flux2-klein-9b-q8
K9_DIR="$MUX_HOME/models/flux2-klein-9b-mflux-q8"
K9_COLD="${MUX_COLD_DRIVE:-/Volumes/PortableSSD}/mux-cold/flux2-klein-9b-mflux-q8"
# on the drive is enough: cold storage brings the folder in on the route's first request (lora-training.sh told it the folder)
K9=; { ls "$K9_DIR"/.mux-sha-ok-* || ls "$K9_COLD"/.mux-sha-ok-*; } >/dev/null 2>&1 && K9=1
[ -z "$K9" ] || IMAGE_ENV="$IMAGE_ENV MUX_IMAGE_9B_MODEL=$K9_ID MUX_IMAGE_9B_BASE_MODEL=flux2-klein-9b MUX_IMAGE_9B_MODEL_PATH=$K9_DIR MUX_IMAGE_9B_MIN_FREE_GB=${MUX_IMAGE_9B_MIN_FREE_GB:-24}"
B4_ID=flux2-klein-base-4b
B4_DIR="$MUX_HOME/models/flux-2-klein-base-4b-mflux-bf16"
B4_COLD="${MUX_COLD_DRIVE:-/Volumes/PortableSSD}/mux-cold/flux-2-klein-base-4b-mflux-bf16"
# the trainer's checked copy, in or on the drive: cold storage brings it in on the route's first request
B4=; { ls "$B4_DIR"/.mux-sha-ok-* || ls "$B4_COLD"/.mux-sha-ok-*; } >/dev/null 2>&1 && B4=1
[ -z "$B4" ] || IMAGE_ENV="$IMAGE_ENV MUX_IMAGE_BASE4B_MODEL=$B4_ID MUX_IMAGE_BASE4B_MODEL_PATH=$B4_DIR MUX_IMAGE_BASE4B_MIN_FREE_GB=${MUX_IMAGE_BASE4B_MIN_FREE_GB:-22}"
PLIST_ENV=$(for kv in $IMAGE_ENV; do printf '    <key>%s</key><string>%s</string>\n' "${kv%%=*}" "${kv#*=}"; done)

echo "→ launchd agent com.mux.images on :$PORT"
cat > "$AGENTS/com.mux.images.plist" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.mux.images</string>
  <key>ProgramArguments</key><array><string>$VENV/bin/python</string><string>$ROOT/server/images/image_server.py</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardOutPath</key><string>$MUX_HOME/logs/images.log</string>
  <key>StandardErrorPath</key><string>$MUX_HOME/logs/images.log</string>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
    <key>HF_HUB_CACHE</key><string>$HF_CACHE</string>
    <key>HF_HUB_OFFLINE</key><string>1</string>
    <key>MUX_IMAGES_PORT</key><string>$PORT</string>
$PLIST_ENV
  </dict>
</dict></plist>
PL
# never cut an image being made: wait while the running server says busy (a server older than the flag says nothing)
for i in $(seq 1 360); do curl -sf -m 5 "http://127.0.0.1:$PORT/v1/models" 2>/dev/null | grep -q '"busy": true' || break; [ "$i" = 1 ] && echo "  an image is being made: waiting for it"; sleep 5; done
launchctl bootout "gui/$(id -u)/com.mux.images" 2>/dev/null || true
# bootout returns before the old agent is gone; bootstrapping too soon fails with "5: Input/output error"
for i in $(seq 1 30); do launchctl print "gui/$(id -u)/com.mux.images" >/dev/null 2>&1 || break; sleep 1; done
launchctl bootstrap "gui/$(id -u)" "$AGENTS/com.mux.images.plist" || { sleep 3; launchctl bootstrap "gui/$(id -u)" "$AGENTS/com.mux.images.plist"; }
for i in $(seq 1 30); do curl -sf -o /dev/null "http://127.0.0.1:$PORT/health" && break; sleep 1; done

echo "→ model $MODEL_ID and routes image, image-edit in mux"
MODEL=$(node -e 'console.log(JSON.stringify({id:process.argv[1],display_name:process.argv[2],kind:"image",backend:"external",base_url:"http://127.0.0.1:"+process.argv[3]+"/v1",upstream_model:process.argv[1],catalog_id:"flux2-klein-4b",caps:{quality:process.argv[1].endsWith("-q4")?7:7.5,speed:9},notes:process.argv[4]}))' "$MODEL_ID" "$NAME" "$PORT" "$NOTES")
api POST /models "$MODEL" >/dev/null 2>&1 || api PATCH "/models/$MODEL_ID" "$MODEL" >/dev/null
api PUT /routes/image '{"kind":"image","strategy":"priority","candidates":["'$MODEL_ID'"]}' >/dev/null
api PUT /routes/image-edit '{"kind":"image","strategy":"priority","candidates":["'$MODEL_ID'"]}' >/dev/null
if [ -n "$HQ" ]; then
  echo "→ model $HQ_ID and route image-edit-hq ($HQ_ID, then $MODEL_ID if it cannot)"
  HQ_NOTES="mflux, FLUX 3 Image Klein (Black Forest Labs, FLUX Kommunity License v1.0: non-commercial use; we are research) pre-quantised to 8 bits (mflux-community/flux-3-image-klein-mflux-q8, 9.9 GB in $HQ_DIR): identity edits from up to 10 references in 16 steps, on the same server as $MODEL_ID (one in memory at a time); docs/image-edit.md. Peak ~15 GB."
  HQ_MODEL=$(node -e 'console.log(JSON.stringify({id:process.argv[1],display_name:"FLUX 3 Image Klein Q8 (identity edits)",kind:"image",backend:"external",base_url:"http://127.0.0.1:"+process.argv[2]+"/v1",upstream_model:process.argv[1],size_bytes:16*1024**3,caps:{quality:9,speed:4},notes:process.argv[3]}))' "$HQ_ID" "$PORT" "$HQ_NOTES")
  api POST /models "$HQ_MODEL" >/dev/null 2>&1 || api PATCH "/models/$HQ_ID" "$HQ_MODEL" >/dev/null
  api PUT /routes/image-edit-hq '{"kind":"image","strategy":"priority","candidates":["'$HQ_ID'","'$MODEL_ID'"]}' >/dev/null
fi
if [ -n "$QWEN" ]; then
  echo "→ model $QWEN_ID and routes image-qwen, image-edit-qwen ($QWEN_ID only: a try of this model, never another in its place)"
  QWEN_NOTES="mflux, Qwen-Image-2.1 (Qwen, 7.1B; Qwen Research License: research and evaluation only, we are research; NOTICE beside the weights) pre-quantised to 8 bits (OsaurusAI/Qwen-Image-2.1-mflux-8bit, 18.5 GB in $QWEN_DIR): text to image and edits from up to 10 references in 40 steps, on the same server as $MODEL_ID (one in memory at a time); docs/qwen-image.md."
  QWEN_MODEL=$(node -e 'console.log(JSON.stringify({id:process.argv[1],display_name:"Qwen-Image-2.1 Q8 (research licence)",kind:"image",backend:"external",base_url:"http://127.0.0.1:"+process.argv[2]+"/v1",upstream_model:process.argv[1],size_bytes:30*1024**3,caps:{quality:9,speed:3},notes:process.argv[3]}))' "$QWEN_ID" "$PORT" "$QWEN_NOTES")
  api POST /models "$QWEN_MODEL" >/dev/null 2>&1 || api PATCH "/models/$QWEN_ID" "$QWEN_MODEL" >/dev/null
  api PUT /routes/image-qwen '{"kind":"image","strategy":"priority","description":"Text to image with Qwen-Image-2.1 (research licence; docs/qwen-image.md), 6–8 min: POST /v1/images/jobs (async)","candidates":["'$QWEN_ID'"]}' >/dev/null
  api PUT /routes/image-edit-qwen '{"kind":"image","strategy":"priority","description":"Edits from up to 10 references with Qwen-Image-2.1 (research licence; docs/qwen-image.md), 6–8 min: POST /v1/images/jobs with images (async)","candidates":["'$QWEN_ID'"]}' >/dev/null
fi

if [ -n "$K9" ]; then
  echo "→ model $K9_ID and routes image-9b, image-edit-9b ($K9_ID only)"
  K9_NOTES="mflux, FLUX.2 [klein] 9B distilled (Black Forest Labs; FLUX Non-Commercial License v2.1: non-commercial use, we are research) pre-quantised to 8 bits (mflux-community/flux2-klein-9b-mflux-q8 @ 9d2042d, 17.9 GB in $K9_DIR): text to image and edits in 4 steps, with LoRAs trained on the klein Base 9B (docs/lora-training.md); on the same server as $MODEL_ID (one in memory at a time)."
  K9_MODEL=$(node -e 'console.log(JSON.stringify({id:process.argv[1],display_name:"FLUX.2 [klein] 9B Q8 (non-commercial licence)",kind:"image",backend:"external",base_url:"http://127.0.0.1:"+process.argv[2]+"/v1",upstream_model:process.argv[1],size_bytes:18*1024**3,caps:{quality:8.5,speed:7,lora_family:"flux2-9b"},notes:process.argv[3]}))' "$K9_ID" "$PORT" "$K9_NOTES")
  api POST /models "$K9_MODEL" >/dev/null 2>&1 || api PATCH "/models/$K9_ID" "$K9_MODEL" >/dev/null
  api PUT /routes/image-9b '{"kind":"image","strategy":"priority","description":"Text to image with FLUX.2 klein 9B (non-commercial licence), 4 steps; takes LoRAs trained on the klein Base 9B","candidates":["'$K9_ID'"]}' >/dev/null
  api PUT /routes/image-edit-9b '{"kind":"image","strategy":"priority","description":"Edits with FLUX.2 klein 9B (non-commercial licence), 4 steps; takes LoRAs trained on the klein Base 9B","candidates":["'$K9_ID'"]}' >/dev/null
  api PUT /storage/folders '{"model":"'$K9_ID'","paths":["'$K9_DIR'"]}' >/dev/null || true
fi

if [ -n "$B4" ]; then
  echo "→ model $B4_ID and route image-base ($B4_ID only)"
  B4_NOTES="mflux, FLUX.2 [klein] Base 4B (Black Forest Labs, Apache-2.0; undistilled) in bf16 (mflux-community/flux-2-klein-base-4b-mflux-bf16 @ 4bd9507, ~16 GB in $B4_DIR, the LoRA trainer's own copy, LICENSE.md and NOTICE beside it): text to image in 50 steps with CFG 4 (guidance 1–10 per request), with the flux2 LoRAs trained on it (docs/lora-training.md); on the same server as $MODEL_ID (one in memory at a time). ~1–2 min a 1024 px picture."
  B4_MODEL=$(node -e 'console.log(JSON.stringify({id:process.argv[1],display_name:"FLUX.2 [klein] Base 4B (undistilled, CFG)",kind:"image",backend:"external",base_url:"http://127.0.0.1:"+process.argv[2]+"/v1",upstream_model:process.argv[1],size_bytes:16*1024**3,caps:{quality:8,speed:3,lora_family:"flux2"},notes:process.argv[3]}))' "$B4_ID" "$PORT" "$B4_NOTES")
  api POST /models "$B4_MODEL" >/dev/null 2>&1 || api PATCH "/models/$B4_ID" "$B4_MODEL" >/dev/null
  api PUT /routes/image-base '{"kind":"image","strategy":"priority","description":"Text to image on FLUX.2 klein Base 4B (Apache-2.0, undistilled): 50 steps, CFG 4 (guidance 1–10), ~1–2 min; takes LoRAs trained on the Base 4B","candidates":["'$B4_ID'"]}' >/dev/null
  api PUT /storage/folders '{"model":"'$B4_ID'","paths":["'$B4_DIR'"]}' >/dev/null || true
fi

echo "→ a test image, straight from the image server (512x512, the first one loads the model)"
curl -sf -m 600 -H "content-type: application/json" -d '{"prompt":"A red bicycle leaning on a brick wall, soft morning light","size":"512x512","seed":7}' \
  "http://127.0.0.1:$PORT/v1/images/generations" | node -e 'let s="";process.stdin.on("data",(d)=>s+=d).on("end",()=>{require("fs").writeFileSync(process.argv[1],Buffer.from(JSON.parse(s).data[0].b64_json,"base64"))})' "$MUX_HOME/logs/images-test.png" \
  && echo "  wrote $MUX_HOME/logs/images-test.png"
echo "✓ images: $MODEL_ID on :$PORT — POST /v1/images/generations and /v1/images/edits on mux (routes image, image-edit)"
