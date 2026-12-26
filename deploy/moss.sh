#!/bin/sh
# MOSS Image checkpoints on this Mac (owner, 2026-12-26, after downloading Dirty-Moss from Civitai: "Yes set it up").
# MOSS Image (OpenMOSS, Apache-2.0): a 5B diffusion transformer with Qwen3.5 9B as its text encoder and the FLUX.2 VAE.
# Civitai's fine-tunes are whole checkpoints sharing those parts: Dirty-Moss V3 (Sateluco), Juggernaut Moss V1 and
# Juggernaut Moss Turbo V1 beta (KandooAI). Engine: stable-diffusion.cpp's sd-server (its own newer build in
# ~/.mux/sdcpp-moss) behind server/images/moss_server.py on 127.0.0.1:8346 (launchd com.mux.moss), which burns the AI
# label into every image. Models dirty-moss-v3, juggernaut-moss-v1, juggernaut-moss-turbo-v1, route `image-moss`
# (Dirty-Moss) — opt-in only, like Chroma: no tenant reaches them unless its `allowed` names them. docs/moss.md.
# Every download goes to the external drive; cold storage brings a model in on its first request. Safe to run again.
#   ./deploy/moss.sh             sd.cpp, shared parts and checkpoints (pinned, SHA-256 checked), the agent, the models
#                                and the route on this Mac, one small test image from Dirty-Moss
#   ./deploy/moss.sh --no-test   the same without the test image
#   ./deploy/moss.sh --railway   then the route on Railway → mac-studio/dirty-moss-v3, and this Mac's gateway-railway
#                                may use the three models. Tenants: MOSS_TENANTS="thread …" (default: none)
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
VENV="$MUX_HOME/images-venv"
SD_DIR="$MUX_HOME/sdcpp-moss"
SD_RELEASE=master-1307-0a45f1e
SD_ZIP=sd-master-0a45f1e-bin-Darwin-macOS-26.7.3-arm64.zip
SD_ZIP_SHA=01c76ce533a1b1071a6e9c790de6a48f0cbdf254b19f039948e4b94caa6b3b11
SHARED="$M/moss-image-sdcpp"
LABEL=com.mux.moss
PORT=8346
ROUTE=image-moss
# Civitai checkpoints: folder, model version, file id, file, SHA-256 (Civitai's records, checked on this Mac 2026-12-26)
CKPTS="dirty-moss-v3 3511181 3426662 Dirty-MossV3.safetensors A8B8B41D426AC46B0CF1551B66B46709E93EDD88CCD807916D5F6F3AE5AAD219
juggernaut-moss-v1 3458135 3359514 juggernaut_moss_v1_bf16.safetensors 99F2920ABC0F280D35FA927103475FC547106FC0DFAD80CEAC2967609461BE2B
juggernaut-moss-turbo-v1 3473809 3378631 juggernaut_moss_turbo_v1_bf16.safetensors BC004C5505D8481AB0631277BCB3B3B02BD3E76B87D73667E2FE8A129071F004"
RAILWAY= TEST=1
for a in "$@"; do case "$a" in --railway) RAILWAY=1 ;; --no-test) TEST= ;; *) echo "unknown flag $a"; exit 2 ;; esac; done
[ -x "$VENV/bin/python" ] || { echo "✗ no $VENV: run ./deploy/images.sh first (Pillow, numpy)"; exit 1; }
sha() { shasum -a 256 "$1" | awk '{ print $1 }'; }

echo "→ stable-diffusion.cpp $SD_RELEASE in $SD_DIR (Chroma keeps its own in ~/.mux/sdcpp)"
mkdir -p "$SD_DIR"
if [ ! -x "$SD_DIR/sd-server" ] || ! "$SD_DIR/sd-server" --help 2>&1 | grep -q "commit ${SD_RELEASE##*-}"; then
  curl -fsSL -o "$SD_DIR/sd.zip" "https://github.com/leejet/stable-diffusion.cpp/releases/download/$SD_RELEASE/$SD_ZIP"
  [ "$(sha "$SD_DIR/sd.zip")" = "$SD_ZIP_SHA" ] || { rm -f "$SD_DIR/sd.zip"; echo "✗ $SD_ZIP is not the pinned build (SHA-256 differs)"; exit 1; }
  (cd "$SD_DIR" && unzip -oq sd.zip && rm sd.zip && xattr -dr com.apple.quarantine . 2>/dev/null || true)
fi

echo "→ shared parts: Qwen3.5 9B Q8_0 (text encoder), MOSS's tokenizer, the FLUX.2 VAE (~9.9 GB)"
if [ ! -f "$SHARED/.mux-sha-ok-shared" ] && [ ! -f "$COLD/moss-image-sdcpp/.mux-sha-ok-shared" ]; then
  h3_fetch unsloth/Qwen3.5-9B-GGUF 3885219b6810b007914f3a7950a8d1b469d598a5 "$SHARED" --include Qwen3.5-9B-Q8_0.gguf
  h3_fetch OpenMOSS-Team/MOSS-Image-Base 85975793d8b3d432f1b6e27f352abaa4c2a4c0d3 "$SHARED" --include tokenizer/tokenizer.json
  h3_fetch Comfy-Org/MOSS-Image 2929efe3cdd506c0a430bcfca70a9a8d805cc095 "$SHARED" --include vae/flux2-vae.safetensors
  rm -rf "$FETCHED/.cache"
  cat > "$FETCHED/SHA256SUMS" <<'S'
809626574d0cb43d4becfa56169980da2bb448f2299270f7be443cb89d0a6ae4  Qwen3.5-9B-Q8_0.gguf
06b9509352d2af50381ab2247e083b80d32d5c0aba91c272ca9ff729b6a0e523  tokenizer/tokenizer.json
868fe7b343cc8f3a19dbcfcafbc3d5f888802be3f89bd81b65b3621a066ce8f3  vae/flux2-vae.safetensors
S
  (cd "$FETCHED" && shasum -a 256 -c SHA256SUMS --quiet) || { echo "✗ a shared file does not match its SHA-256: delete it and run again"; exit 1; }
  touch "$FETCHED/.mux-sha-ok-shared"
  echo "  ✓ SHA-256 of all 3 match"
else
  echo "  have them (checked before)"
fi

echo "→ checkpoints from Civitai (~10 GB each), to the external drive"
. "$MUX_HOME/civitai.env"
printf '%s\n' "$CKPTS" | while read -r dir ver fid f want; do
  if [ -f "$M/$dir/.mux-sha-ok-$f" ] || [ -f "$COLD/$dir/.mux-sha-ok-$f" ]; then echo "  have $dir"; continue; fi
  drive_online || { echo "✗ the external drive ($DRIVE) is not connected: every download goes to it"; exit 1; }
  mkdir -p "$COLD/$dir"
  echo "  downloading $f to $COLD/$dir"
  curl -sfL --retry 5 -C - -H "Authorization: Bearer $CIVITAI_TOKEN" -o "$COLD/$dir/$f" "https://civitai.com/api/download/models/$ver?fileId=$fid"
  [ "$(sha "$COLD/$dir/$f" | tr a-f A-F)" = "$want" ] || { echo "✗ $COLD/$dir/$f is not the pinned file (SHA-256 differs): delete it and run again"; exit 1; }
  touch "$COLD/$dir/.mux-sha-ok-$f"
done

for d in moss-image-sdcpp dirty-moss-v3 juggernaut-moss-v1 juggernaut-moss-turbo-v1; do
  for where in "$M/$d" "$COLD/$d"; do [ -d "$where" ] || continue; cat > "$where/NOTICE" <<'N'
MOSS Image (https://huggingface.co/OpenMOSS-Team/MOSS-Image-Base) by the OpenMOSS team, Apache License 2.0. Text
encoder: Qwen3.5 9B (Alibaba Qwen, Apache-2.0) as unsloth's Q8_0 GGUF. VAE: Black Forest Labs' FLUX.2 VAE as
Comfy-Org/MOSS-Image ships it (Apache-2.0). Checkpoints from Civitai: Dirty-Moss V3 by Sateluco
(civitai.com/models/3015644), Juggernaut Moss V1 and Turbo V1 beta by KandooAI (civitai.com/models/3042282); Civitai
lists image use, renting and selling as allowed for both. mux serves these unchanged; it distributes none.
N
  done
done

echo "→ cold storage: which folders each model needs"
for id in dirty-moss-v3 juggernaut-moss-v1 juggernaut-moss-turbo-v1; do h3_folders "$id" "$SHARED" "$M/$id"; done

echo "→ launchd agent $LABEL on :$PORT"
if curl -sf "http://127.0.0.1:$PORT/v1/models" | js 'process.exit(j.data.some(m=>m.busy)?0:1)' 2>/dev/null; then
  echo "  waiting for the image being made to finish…"
  i=0; while curl -sf "http://127.0.0.1:$PORT/v1/models" | js 'process.exit(j.data.some(m=>m.busy)?0:1)' 2>/dev/null && [ $i -lt 900 ]; do sleep 5; i=$((i + 5)); done
fi
h3_agent "$LABEL" "$PORT" "$MUX_HOME/logs/moss.log" "$VENV/bin/python" "$ROOT/server/images/moss_server.py"

echo "→ models and route $ROUTE in mux (opt-in: no tenant has them until named in its allowed list)"
reg() {
  body=$(node -e 'const [id,port,disp,q,s,notes]=process.argv.slice(1);console.log(JSON.stringify({id,display_name:disp,kind:"image",backend:"external",base_url:"http://127.0.0.1:"+port+"/v1",upstream_model:id,size_bytes:24e9,caps:{quality:Number(q),speed:Number(s),optIn:true},notes}))' "$@")
  api POST /models "$body" >/dev/null 2>&1 || api PATCH "/models/$1" "$body" >/dev/null
}
reg dirty-moss-v3 $PORT "Dirty-Moss V3 (MOSS Image; photographic realism; opt-in)" 9 2 "Sateluco's Dirty-Moss V3 (Civitai 3015644), a MOSS Image fine-tune, bf16; Qwen3.5 9B Q8 + FLUX.2 VAE via stable-diffusion.cpp (com.mux.moss, :8346). 25 steps er_sde, CFG 2.5, 1152x1440 default. AI label always burned in. Opt-in. docs/moss.md"
reg juggernaut-moss-v1 $PORT "Juggernaut Moss V1 (MOSS Image; photography, cinematic; opt-in)" 9 2 "KandooAI's Juggernaut Moss V1 (Civitai 3042282), full fine-tune of MOSS Image Base, bf16, via stable-diffusion.cpp (com.mux.moss). 30 steps, CFG 3. AI label always burned in. Opt-in. docs/moss.md"
reg juggernaut-moss-turbo-v1 $PORT "Juggernaut Moss Turbo V1 beta (MOSS Image, 6 steps; opt-in)" 8 4 "KandooAI's Juggernaut Moss Turbo V1 beta (DMD2), bf16, via stable-diffusion.cpp (com.mux.moss). 6 steps euler_a, CFG 1. AI label always burned in. Opt-in. docs/moss.md"
api PUT "/routes/$ROUTE" '{"kind":"image","strategy":"priority","candidates":["dirty-moss-v3"],"description":"MOSS Image photoreal (Dirty-Moss V3), the AI label burned in. Opt-in: only for tenants whose allowed list names it (+image-moss). Other checkpoints by model id: juggernaut-moss-v1, juggernaut-moss-turbo-v1. docs/moss.md"}' >/dev/null
api GET /models | js 'for(const id of ["dirty-moss-v3","juggernaut-moss-v1","juggernaut-moss-turbo-v1"]){const m=j.find(m=>m.id===id);if(!m||!m.caps||m.caps.optIn!==true)throw new Error(id+" is not opt-in here")}console.log("  3 models, opt-in; route '"$ROUTE"' → dirty-moss-v3")'

if [ -n "$TEST" ]; then
  echo "→ a test image from Dirty-Moss, straight from the server (512x640, 12 steps)"
  h3_room 30
  h3_in dirty-moss-v3 "$M/dirty-moss-v3"   # brings its folders in: the shared parts and the checkpoint
  h3_in dirty-moss-v3 "$SHARED"
  T=$(mktemp -d /tmp/moss-test.XXXXXX)
  code=
  for try in $(seq 1 60); do
    code=$(curl -s -m 1200 -o "$T/out.json" -w '%{http_code}' -H "content-type: application/json" \
      -d '{"model":"dirty-moss-v3","prompt":"A photograph of a mossy stone wall in a forest after rain, soft overcast light, 35mm film grain","size":"512x640","seed":5,"steps":12}' \
      "http://127.0.0.1:$PORT/v1/images/generations")
    [ "$code" = 503 ] || break; [ "$try" = 1 ] && echo "  busy or short of memory: trying every 30 s for up to 30 minutes"; sleep 30
  done
  [ "$code" = 200 ] || { echo "✗ no test image (HTTP $code: $(head -c 300 "$T/out.json"); see $MUX_HOME/logs/moss.log and moss-sdcpp.log)"; rm -rf "$T"; exit 1; }
  node -e 'const j=JSON.parse(require("fs").readFileSync(process.argv[1]));if(j.model!=="dirty-moss-v3"||j.label_burned!==true)throw new Error("not labelled");require("fs").writeFileSync(process.argv[2],Buffer.from(j.data[0].b64_json,"base64"));console.log("  "+process.argv[2]+": "+j.stats.seconds+" s, peak "+j.stats.peak_gb+" GB, label burned")' "$T/out.json" "$MUX_HOME/logs/moss-test.png"
  rm -rf "$T"
fi

if [ -n "$RAILWAY" ]; then
  . "$MUX_HOME/railway.env"
  GW="${MUX_GATEWAY_URL:-https://mux-production-0b55.up.railway.app}"
  gw() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_GATEWAY_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$GW/api/admin$2"; }
  curl -sf "$GW/health" | js 'process.exit((j.features||[]).includes("opt-in")?0:1)' || { echo "✗ Railway's mux has no opt-in models: deploy main there first"; exit 1; }
  for id in dirty-moss-v3 juggernaut-moss-v1 juggernaut-moss-turbo-v1; do
    T=$(api GET /tenants | js 'const t=j.find(t=>t.id==="gateway-railway");if(!t)throw new Error("no tenant gateway-railway here");if(!t.allowed.includes("+'"$id"'"))console.log(JSON.stringify({allowed:[...t.allowed,"+'"$id"'"]}))')
    if [ -n "$T" ]; then api PUT /tenants/gateway-railway "$T" >/dev/null; fi
  done
  echo "  this Mac: gateway-railway may use the three"
  i=0; until gw GET /models | js 'process.exit(["dirty-moss-v3","juggernaut-moss-v1","juggernaut-moss-turbo-v1"].every(id=>j.some(m=>m.id==="mac-studio/"+id&&m.enabled&&m.caps&&m.caps.optIn===true))?0:1)' 2>/dev/null; do
    i=$((i + 5)); [ $i -lt 180 ] || { echo "✗ the gateway has not synced the mac-studio/ MOSS models (with optIn) yet: run again in a minute"; exit 1; }; sleep 5; done
  gw PUT "/routes/$ROUTE" '{"kind":"image","strategy":"priority","candidates":["mac-studio/dirty-moss-v3"],"description":"MOSS Image photoreal (Dirty-Moss V3 on the Mac Studio), the AI label burned in. Opt-in (+image-moss). Other checkpoints: mac-studio/juggernaut-moss-v1, mac-studio/juggernaut-moss-turbo-v1. docs/moss.md"}' >/dev/null
  for tenant in ${MOSS_TENANTS:-}; do
    T=$(gw GET /tenants | js 'const t=j.find(t=>t.id==="'"$tenant"'");if(!t){console.error("  (no tenant '"$tenant"' on Railway: skipped)");return}if(!t.allowed.includes("+'"$ROUTE"'"))console.log(JSON.stringify({allowed:[...t.allowed,"+'"$ROUTE"'"]}))')
    if [ -n "$T" ]; then gw PUT "/tenants/$tenant" "$T" >/dev/null; fi
    echo "  Railway: $tenant may use $ROUTE"
  done
  echo "  ✓ Railway mux: route $ROUTE → mac-studio/dirty-moss-v3"
fi
echo "✓ MOSS Image on :$PORT — route $ROUTE (opt-in) and models dirty-moss-v3, juggernaut-moss-v1, juggernaut-moss-turbo-v1"
