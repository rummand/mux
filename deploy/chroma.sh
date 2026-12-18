#!/bin/sh
# Chroma1-HD on this Mac (owner, 2026-12-17: "Download and install Chroma1-HD"): lodestones' 8.9B text-to-image model,
# FLUX.1-schnell derived, trained without content filtering, Apache-2.0 — the open model for adult and mature photoreal
# images. Engine: stable-diffusion.cpp's sd-server (Metal, GGUF; mflux has no Chroma), behind
# server/images/chroma_server.py on 127.0.0.1:8328 (launchd com.mux.chroma), which burns the AI label into every image.
# Model `chroma1-hd`, route `image-adult` — opt-in only (caps.optIn): no tenant reaches it unless its `allowed` names it
# ("+image-adult"). Licences, runtime, measurements: docs/chroma.md. Safe to run again.
#   ./deploy/chroma.sh             fetch what is missing (pinned, SHA-256 checked; ~15.6 GB), (re)load the agent,
#                                  register the model and the route on this Mac, one small test image
#   ./deploy/chroma.sh --no-test   the same without the test image (nothing is loaded: the Mac's memory is left alone)
#   ./deploy/chroma.sh --measure   then a still life and a portrait at 1024² in each mode, one at a time (times, peak)
#   ./deploy/chroma.sh --railway   then route image-adult on Railway mux and open it to the `thread` tenant
#                                  ("+image-adult"), and to Railway's way in here (gateway-railway: "+chroma1-hd").
#                                  Needs Railway to run a mux with the opt-in rule (its /health lists "opt-in").
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MUX_HOME="$HOME/.mux"
AGENTS="$HOME/Library/LaunchAgents"
VENV="$MUX_HOME/images-venv"
HF="$VENV/bin/hf"
SD_DIR="$MUX_HOME/sdcpp"
SD_RELEASE=master-1255-4e8a6eb
SD_ZIP=sd-master-4e8a6eb-bin-Darwin-macOS-26.7.3-arm64.zip
SD_ZIP_SHA=c889938c7b57b276bd65c259c630862efb92cf50ad4fe42120060e466c9d43a8
DIR="$MUX_HOME/models/chroma1-hd-sdcpp"
MODEL_ID=chroma1-hd
ROUTE=image-adult
LABEL=com.mux.chroma
PORT=8328
# repo revision file sha256 — from the Hub's LFS records, checked on this Mac 2026-12-17
FILES="silveroxides/Chroma1-HD-GGUF d3b77bf4eb5b84c0b50e9a1e83f6e8074ed85f82 Chroma1-HD-Q8_0.gguf 8c8d66177bfc584573dd21584399ebc1f00bde60acbbc48ac3cc8f58f10c6094
city96/t5-v1_1-xxl-encoder-gguf 005a6ea51a7d0b84d677b3e633bb52a8c85a83d9 t5-v1_1-xxl-encoder-Q8_0.gguf 9ec60f6028534b7fe5af439fcb535d75a68592a9ca3fcdeb175ef89e3ee99825
lodestones/Chroma 2f3b2730d7b5edbd02cdff12f72610af5787300b ae.safetensors afc8e28272cd15db3919bacdb6918ce9c1ed22e96cb12c4d5ed0fba823529e38
darian23/Chroma1-Flash-LoRA b2cc63c989274c012db29b34c34710fa2c0302a1 Chroma1-Flash_LoRA_rank64.safetensors f5a10001d6d6ea14d1399f09065de5d6dc28d1bc005120d8508062142e690aff"
MEASURE= RAILWAY= TEST=1
for a in "$@"; do case "$a" in --measure) MEASURE=1 ;; --railway) RAILWAY=1 ;; --no-test) TEST= ;; *) echo "unknown flag $a"; exit 2 ;; esac; done
[ "$(uname -s)" = Darwin ] && [ "$(uname -m)" = arm64 ] || { echo "Run this on the Mac (Apple Silicon)."; exit 2; }
. "$MUX_HOME/mux.env"
MUX="http://127.0.0.1:${MUX_PORT:-7070}/api/admin"
api() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$MUX$2"; }
# js CODE [ARG…]: run CODE with the JSON on stdin as j; ARGs are process.argv[1…]
js() { local c="$1"; shift; node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);$c})" -- "$@"; }
sha() { shasum -a 256 "$1" | awk '{ print $1 }'; }
mkdir -p "$MUX_HOME/logs" "$DIR/loras" "$AGENTS" "$SD_DIR"
[ -x "$HF" ] || { echo "✗ no $HF: run ./deploy/images.sh first (it makes the images venv: Pillow, numpy, hf)"; exit 1; }

echo "→ stable-diffusion.cpp $SD_RELEASE in $SD_DIR"
if [ ! -x "$SD_DIR/sd-server" ] || ! "$SD_DIR/sd-server" --help 2>&1 | grep -q "commit ${SD_RELEASE##*-}"; then
  curl -fsSL -o "$SD_DIR/sd.zip" "https://github.com/leejet/stable-diffusion.cpp/releases/download/$SD_RELEASE/$SD_ZIP"
  [ "$(sha "$SD_DIR/sd.zip")" = "$SD_ZIP_SHA" ] || { rm -f "$SD_DIR/sd.zip"; echo "✗ $SD_ZIP is not the pinned build (SHA-256 differs)"; exit 1; }
  (cd "$SD_DIR" && unzip -oq sd.zip && rm sd.zip && xattr -dr com.apple.quarantine . 2>/dev/null || true)
fi

echo "→ weights into $DIR (~15.6 GB the first time)"
printf '%s\n' "$FILES" | while read -r repo rev f want; do
  case "$f" in *LoRA*) dest="$DIR/loras" ;; *) dest="$DIR" ;; esac
  if [ ! -f "$dest/$f" ]; then
    FREE_GB=$(df -g "$MUX_HOME/models" | awk 'NR == 2 { print $4 }')
    [ "$FREE_GB" -ge 20 ] || { echo "✗ only $FREE_GB GB free: $f needs up to 10 GB and 10 GB must stay free"; exit 1; }
    "$HF" download "$repo" "$f" --revision "$rev" --local-dir "$dest" >/dev/null
  fi
  [ "$(sha "$dest/$f")" = "$want" ] || { echo "✗ $dest/$f is not the pinned file (SHA-256 differs): delete it and run again"; exit 1; }
done
rm -rf "$DIR/.cache" "$DIR/loras/.cache"
echo "  SHA-256 of all 4 files match"
cat > "$DIR/NOTICE" <<'N'
Chroma1-HD (https://huggingface.co/lodestones/Chroma1-HD) by Lodestone Rock, Apache License 2.0; 8-bit GGUF by
silveroxides (silveroxides/Chroma1-HD-GGUF, Apache-2.0). Text encoder: Google's T5 v1.1 XXL encoder, Apache-2.0, as
city96's GGUF (city96/t5-v1_1-xxl-encoder-gguf). VAE: Black Forest Labs' FLUX.1 autoencoder (ae.safetensors, as in
FLUX.1-schnell, Apache-2.0), from lodestones/Chroma. Flash LoRA: darian23/Chroma1-Flash-LoRA (rank 64), Apache-2.0,
the difference between lodestones/Chroma1-Flash and Chroma1-HD. mux serves all of these unchanged; it distributes none.
Licence text: https://www.apache.org/licenses/LICENSE-2.0
N

echo "→ launchd agent $LABEL on :$PORT"
cat > "$AGENTS/$LABEL.plist" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>$VENV/bin/python</string><string>$ROOT/server/images/chroma_server.py</string></array>
  <key>WorkingDirectory</key><string>$MUX_HOME</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardOutPath</key><string>$MUX_HOME/logs/chroma.log</string>
  <key>StandardErrorPath</key><string>$MUX_HOME/logs/chroma.log</string>
  <key>EnvironmentVariables</key><dict><key>PATH</key><string>/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin</string></dict>
</dict></plist>
PL
# Only this agent: an image being made now is cut (the caller gets an error and may ask again); nothing else stops
if curl -sf "http://127.0.0.1:$PORT/v1/models" | js 'process.exit(j.data[0].busy?0:1)' 2>/dev/null; then
  echo "  waiting for the image being made to finish…"
  i=0; while curl -sf "http://127.0.0.1:$PORT/v1/models" | js 'process.exit(j.data[0].busy?0:1)' 2>/dev/null && [ $i -lt 900 ]; do sleep 5; i=$((i + 5)); done
fi
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
sleep 1
launchctl bootstrap "gui/$(id -u)" "$AGENTS/$LABEL.plist" || { sleep 3; launchctl bootstrap "gui/$(id -u)" "$AGENTS/$LABEL.plist"; }
for i in $(seq 1 30); do curl -sf -o /dev/null "http://127.0.0.1:$PORT/health" && break; sleep 1; done
curl -sf -o /dev/null "http://127.0.0.1:$PORT/health" || { echo "✗ $LABEL does not answer on :$PORT (see $MUX_HOME/logs/chroma.log)"; exit 1; }

echo "→ model $MODEL_ID and route $ROUTE in mux (opt-in: no tenant has it until named in its allowed list)"
MODEL='{"id":"'$MODEL_ID'","display_name":"Chroma1-HD Q8 (adult-capable text to image and edits; opt-in)","kind":"image","backend":"external","base_url":"http://127.0.0.1:'$PORT'/v1","upstream_model":"'$MODEL_ID'","size_bytes":20000000000,"caps":{"quality":9,"speed":3,"optIn":true},"notes":"lodestones/Chroma1-HD (8.9B, FLUX.1-schnell derived, no content filter; Apache-2.0), silveroxides Q8_0 GGUF + T5-XXL Q8_0 + FLUX.1 VAE, via stable-diffusion.cpp (com.mux.chroma, :8328). AI label always burned in. mode fast = Chroma1-Flash LoRA. Opt-in only: a tenant needs +image-adult. docs/chroma.md"}'
api POST /models "$MODEL" >/dev/null 2>&1 || api PATCH "/models/$MODEL_ID" "$MODEL" >/dev/null
api PUT "/routes/$ROUTE" '{"kind":"image","strategy":"priority","candidates":["'$MODEL_ID'"],"description":"Adult-capable photoreal images (Chroma1-HD, no content filter), the AI label burned in. Opt-in: only for tenants whose allowed list names it (+image-adult). docs/chroma.md"}' >/dev/null

if [ -n "$TEST" ]; then
echo "→ a test image straight from the server (512², fast; the first loads the model)"
T=$(mktemp -d /tmp/chroma-test.XXXXXX)
# a 503 (busy, or memory_busy on a crowded Mac) is waited out for up to 30 minutes, as the measure below does
code=
for try in $(seq 1 60); do
  code=$(curl -s -m 900 -o "$T/out.json" -w '%{http_code}' -H "content-type: application/json" \
    -d '{"prompt":"A photograph of a white ceramic mug on a wooden table, soft morning light","size":"512x512","seed":5,"mode":"fast","steps":6}' \
    "http://127.0.0.1:$PORT/v1/images/generations")
  [ "$code" = 503 ] || break; [ "$try" = 1 ] && echo "  busy or short of memory: trying every 30 s for up to 30 minutes"; sleep 30
done
[ "$code" = 200 ] || { echo "✗ no test image (HTTP $code; see $MUX_HOME/logs/chroma.log); run again later"; rm -rf "$T"; exit 1; }
js 'if(j.model!=="'$MODEL_ID'"||j.label_burned!==true)throw new Error("not labelled");require("fs").writeFileSync(process.argv[1],Buffer.from(j.data[0].b64_json,"base64"));console.log("  "+process.argv[1]+": "+j.stats.seconds+" s, peak "+j.stats.peak_gb+" GB, label burned")' "$MUX_HOME/logs/chroma-test.png" < "$T/out.json"
rm -rf "$T"
fi

if [ -n "$MEASURE" ]; then
  echo "→ measure: 1024², one at a time (skipped while swap > 30 GB)"
  STILL="A photograph of a still life on a rustic wooden table: three ripe pears, a blue ceramic jug, a half-cut lemon and a linen napkin, soft window light from the left, shallow depth of field, 50mm lens, natural colours"
  PORTRAIT="A candid photorealistic portrait of an invented man in his late thirties, short dark curly hair with a few grey strands, a trimmed beard, warm brown skin, a navy wool coat over a grey knit sweater, standing on a city street at dusk, soft neon reflections, natural skin texture, 85mm lens, shallow depth of field"
  for mode in fast full; do for what in still portrait; do
    SWAP=$(sysctl -n vm.swapusage | awk '{ print int($6) }')
    [ "$SWAP" -lt 30720 ] || { echo "  skip $what/$mode: swap at $SWAP MB"; continue; }
    if [ "$what" = still ]; then P="$STILL"; else P="$PORTRAIT"; fi
    for try in 1 2 3 4 5 6; do
      code=$(curl -s -m 1800 -o "$MUX_HOME/logs/chroma-$what-$mode.json" -w '%{http_code}' -H "content-type: application/json" \
        -d "{\"prompt\":\"$P\",\"size\":\"1024x1024\",\"seed\":11,\"mode\":\"$mode\"}" "http://127.0.0.1:$PORT/v1/images/generations")
      [ "$code" = 503 ] || break; echo "  busy, again in 60 s"; sleep 60
    done
    js 'if(!j.data)return console.log("  "+process.argv[2]+": "+JSON.stringify(j.error));require("fs").writeFileSync(process.argv[1],Buffer.from(j.data[0].b64_json,"base64"));const s=j.stats;console.log("  "+process.argv[2]+": "+s.seconds+" s ("+s.steps+" steps, CFG "+s.guidance_scale+"), peak "+s.peak_gb+" GB")' \
      "$MUX_HOME/logs/chroma-$what-$mode.png" "$what/$mode" < "$MUX_HOME/logs/chroma-$what-$mode.json"
    rm -f "$MUX_HOME/logs/chroma-$what-$mode.json"
  done; done
  echo "  look at $MUX_HOME/logs/chroma-*.png; swap now: $(sysctl -n vm.swapusage)"
fi

if [ -n "$RAILWAY" ]; then
  . "$MUX_HOME/railway.env"
  GW="${MUX_GATEWAY_URL:-https://mux-production-0b55.up.railway.app}"
  gw() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_GATEWAY_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$GW/api/admin$2"; }
  # An older mux reads "+image-adult" as "only image-adult": never write it into a tenant before Railway has the rule
  curl -sf "$GW/health" | js 'process.exit((j.features||[]).includes("opt-in")?0:1)' \
    || { echo "✗ Railway's mux has no opt-in rule yet: deploy main there first (docs/handover.md, How to ship a change)"; exit 1; }
  echo "→ this Mac: Railway's way in (tenant gateway-railway) may use $MODEL_ID"
  api GET /tenants | js 'const t=j.find(t=>t.id==="gateway-railway");if(!t)throw new Error("no tenant gateway-railway here");if(!t.allowed.includes("+'$MODEL_ID'"))console.log(JSON.stringify({allowed:[...t.allowed,"+'$MODEL_ID'"]}))' > "$MUX_HOME/logs/chroma-gw-tenant.json"
  [ -s "$MUX_HOME/logs/chroma-gw-tenant.json" ] && api PUT /tenants/gateway-railway "$(cat "$MUX_HOME/logs/chroma-gw-tenant.json")" >/dev/null
  echo "→ Railway mux: route $ROUTE → mac-studio/$MODEL_ID, opened to thread (+$ROUTE)"
  i=0; until gw GET /models | js 'process.exit(j.some(m=>m.id==="mac-studio/'$MODEL_ID'"&&m.enabled&&m.caps&&m.caps.optIn===true)?0:1)' 2>/dev/null; do
    i=$((i + 5)); [ $i -lt 180 ] || { echo "✗ Railway has not synced mac-studio/$MODEL_ID (with optIn) yet: run again in a minute"; exit 1; }; sleep 5; done
  gw PUT "/routes/$ROUTE" '{"kind":"image","strategy":"priority","candidates":["mac-studio/'$MODEL_ID'"],"description":"Adult-capable photoreal images (Chroma1-HD on the Mac Studio, no content filter), the AI label burned in. Opt-in: only for tenants whose allowed list names it (+image-adult). docs/chroma.md"}' >/dev/null
  gw GET /tenants | js 'const t=j.find(t=>t.id==="thread");if(!t)throw new Error("no tenant thread on Railway");if(!t.allowed.includes("+'$ROUTE'")&&!t.allowed.includes("'$ROUTE'"))console.log(JSON.stringify({allowed:[...t.allowed,"+'$ROUTE'"]}))' > "$MUX_HOME/logs/chroma-thread-tenant.json"
  [ -s "$MUX_HOME/logs/chroma-thread-tenant.json" ] && gw PUT /tenants/thread "$(cat "$MUX_HOME/logs/chroma-thread-tenant.json")" >/dev/null
  rm -f "$MUX_HOME/logs/chroma-gw-tenant.json" "$MUX_HOME/logs/chroma-thread-tenant.json"
  echo "  ✓ Railway mux: route $ROUTE, thread may use it"
fi
echo "✓ $MODEL_ID on :$PORT — route $ROUTE (opt-in) — POST /v1/images/generations or /v1/images/edits with model $ROUTE"
