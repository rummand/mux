#!/bin/sh
# Krea 2 on this Mac (owner, 2026-12-30: "Kan we download and use Krea 2 raw and turbo and use it on the mac? ... Aka
# mux"). Krea.ai's open-weight text-to-image model (12B single-stream MMDiT, Qwen3-VL-4B text encoder, Qwen-Image VAE),
# on MLX through mflux 0.25 (8-bit, quantised as it loads; diffusers' Krea2Pipeline on PyTorch MPS as the other engine),
# behind server/images/krea_server.py on 127.0.0.1:8358 (launchd com.mux.krea), with a content filter and the AI label
# on every picture. docs/krea.md.
#   Turbo (krea/Krea-2-Turbo, distilled: 8 steps, CFG off, 1K–2K) is served: model krea-2-turbo, route image-krea, opt-in.
#   Raw (krea/Krea-2-Raw, the undistilled base, for fine-tuning and LoRAs) is downloaded and kept cold on the drive.
# Licence: Krea 2 Community License Agreement v1 (2026-06-22) + Krea's Acceptable Use Policy; read in docs/krea.md.
# Both repos are gated: accept the licence once on huggingface.co/krea/Krea-2-Turbo and /Krea-2-Raw with the account
# this Mac's `hf` is logged in as. Every download goes to the external drive (h3_fetch). Safe to run again.
#   ./deploy/krea.sh                  Turbo's weights and the content filter (pinned, SHA-256 checked, ~36 GB to the
#                                     drive), the venv, the agent, model and route on this Mac, then the measure through
#                                     mux: 2048² cold and warm, 1024² warm (brings Turbo in from the drive for it)
#   ./deploy/krea.sh --no-test        the same without the measure (Turbo stays on the drive until a request asks)
#   ./deploy/krea.sh --measure        after that, the engines side by side, each in a fresh process on :8359 (the live
#                                     server is unloaded first, not stopped): mflux 8-bit, mflux bf16, diffusers bf16;
#                                     2048² cold and warm, 1024² warm; numbers for docs/krea.md
#   ./deploy/krea.sh --download-only  only Turbo's download to the drive (and the filter)
#   ./deploy/krea.sh --raw            only Raw's download to the drive (~36 GB), kept cold for fine-tuning; never served
#   ./deploy/krea.sh --railway        after that, route image-krea on Railway → mac-studio/krea-2-turbo; this Mac's
#                                     gateway-railway may use it; tenants KREA_TENANTS="owner …" (default: none). Callers
#                                     through Railway use POST /v1/images/jobs (a cold 2K picture can pass its 5 minutes)
# mux-lane: gpu; --download-only=download, --raw=download, --railway=light
# mux-min-free-gb: 44
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
VENV="$MUX_HOME/krea-venv"
LABEL=com.mux.krea
PORT=8358
MODEL_ID=krea-2-turbo
ROUTE=image-krea
TURBO_REPO=krea/Krea-2-Turbo
TURBO_REV=98e0fe118d17c9e3547fbb2e25acdbae2cadf7c7
RAW_REPO=krea/Krea-2-Raw
RAW_REV=6b0ece7fffb640c5e3bcbe0a7f10f66b8e60a603
TURBO_DIR="$M/krea-2-turbo"
RAW_DIR="$M/krea-2-raw"
# The licence that was read on 2026-12-30 (the repos' LICENSE.pdf, the same file in both; Krea's jsDelivr copy too)
LICENSE_SHA=b82a2805162bde714a4eb27b9063c4fc3345d08a30be055134a6160e5430ba74
# The content filter (licence §4.2): Falconsai/nsfw_image_detection (ViT, Apache-2.0), in Turbo's folder so it moves with it
FILTER_REPO=Falconsai/nsfw_image_detection
FILTER_REV=96cb0d0342c7afb80cab76ecc58b265fa44da256
# diffusers' layout only: the single-file turbo.safetensors / raw.safetensors (26 GB, the same weights for ComfyUI) and
# the card's sample pictures are left on the Hub
PARTS="model_index.json scheduler/* text_encoder/* tokenizer/* transformer/* vae/* LICENSE.pdf README.md"
# SHA-256 from the Hub's LFS records at the pinned revisions (read 2026-12-30)
TURBO_SUMS="b82a2805162bde714a4eb27b9063c4fc3345d08a30be055134a6160e5430ba74  LICENSE.pdf
8434db05292f95e0041589a7c82abeb39385be59c85b54ae11caa7b45e9f4f13  text_encoder/model.safetensors
be75606093db2094d7cd20f3c2f385c212750648bd6ea4fb2bf507a6a4c55506  tokenizer/tokenizer.json
9ca6a4951e447d8465cf64e0d7324b65da1a44d373d7d1b7d610fc395b164861  transformer/diffusion_pytorch_model-00001-of-00003.safetensors
d092b7b22d2febe37354a54f2cfa4891b4fda397e27a3a465ee64f7597ecaad3  transformer/diffusion_pytorch_model-00002-of-00003.safetensors
df51a0e537a56ba2ebf06c0d190d3f8571f967ae1f8e7b8acf05c33b5821cdce  transformer/diffusion_pytorch_model-00003-of-00003.safetensors
ab1b61103959913d6c7e628cf793dbb2ca4726a40a3b3ae206c52b8e75bf6f08  vae/diffusion_pytorch_model.safetensors
97b2ce64ec146884b37f98ee7944ca4891aa72f6827dc0cb10684a1cbecd5830  safety/nsfw_image_detection/model.safetensors
cd8c0a19566f199b5c64da402f1d6a9daf80d094fe6536befb060a2cc59449c2  safety/nsfw_image_detection/config.json
a34861a24e781942424ad790b82bc99348404a2e64ea882de88c40905851698d  safety/nsfw_image_detection/preprocessor_config.json"
RAW_SUMS="b82a2805162bde714a4eb27b9063c4fc3345d08a30be055134a6160e5430ba74  LICENSE.pdf
8434db05292f95e0041589a7c82abeb39385be59c85b54ae11caa7b45e9f4f13  text_encoder/model.safetensors
be75606093db2094d7cd20f3c2f385c212750648bd6ea4fb2bf507a6a4c55506  tokenizer/tokenizer.json
aeed04b3fd933ff35ffb898548a585a32f2146ee6681700e2b50e4478d52d58a  transformer/diffusion_pytorch_model-00001-of-00003.safetensors
e606797c9fbfeb820b9a0222823915ac1459d11a27caa84d53aba150c85f2b26  transformer/diffusion_pytorch_model-00002-of-00003.safetensors
9300cac5c4cdbc33bbccadf176c0e5a8314b6a4aabefae7a2781782d50d78e7d  transformer/diffusion_pytorch_model-00003-of-00003.safetensors
ab1b61103959913d6c7e628cf793dbb2ca4726a40a3b3ae206c52b8e75bf6f08  vae/diffusion_pytorch_model.safetensors"
# mflux 0.25.0 (MLX; its Krea2 was read 2026-12-30), and PyTorch with MPS and diffusers 0.44.0 (its Krea2Pipeline was
# read) for the other engine and the content filter's classifier. Its own venv: the image server keeps mflux 0.24.0.
PIP_PINS="mflux==0.25.0 torch==2.16.0 torchvision diffusers==0.44.0 transformers==5.24.1 accelerate==1.16.0 safetensors==0.8.0 pillow numpy"
TEST=1 DL_ONLY= RAW= RAILWAY= MEASURE=
# jsa CODE ARGS…: lib.sh's js with arguments (process.argv[1], [2], …)
jsa() { local c=$1; shift; node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);$c})" "$@"; }
for a in "$@"; do case "$a" in --no-test) TEST= ;; --download-only) DL_ONLY=1 ;; --raw) RAW=1 ;; --railway) RAILWAY=1 ;; --measure) MEASURE=1 ;; *) echo "unknown flag $a"; exit 2 ;; esac; done

# where a model's folder is now: the internal disk, else its cold folder on the drive ("" when neither)
where() { if [ -d "$1" ]; then echo "$1"; elif [ -d "$COLD/$(basename "$1")" ]; then echo "$COLD/$(basename "$1")"; fi; }

# the licence and the attribution notice (§3.1(c); §3.3: nothing removed) beside the weights
notice() {
  d=$1 name=$2
  [ "$(shasum -a 256 "$d/LICENSE.pdf" | cut -d' ' -f1)" = "$LICENSE_SHA" ] \
    || { echo "✗ $d/LICENSE.pdf is not the licence that was read (SHA-256 differs): read the new one before serving"; exit 1; }
  cat > "$d/NOTICE" <<N
Krea 2 is licensed under the Krea 2 Community License Agreement. For more information, visit https://krea.ai/krea-2-licensing.

$name ($([ "$name" = "Krea 2 Turbo" ] && echo "$TURBO_REPO @ $TURBO_REV" || echo "$RAW_REPO @ $RAW_REV")) by Krea.ai, Inc., unchanged, in
diffusers' layout. The agreement is LICENSE.pdf in this folder; Krea's Acceptable Use Policy
(https://www.krea.ai/krea-2-use-policy) is part of it. mux serves the model on the Mac Studio for research, with a
content filter (Falconsai/nsfw_image_detection, Apache-2.0, in safety/ where present) and the AI label on every picture.
mux distributes no copy of these weights. Not an official Krea product, nor endorsed by Krea.
N
}

# fetch REPO REV DIR SUMS NAME: the diffusers parts to the drive (h3_fetch), checked, with the licence and NOTICE
fetch() {
  repo=$1 rev=$2 mdir=$3 sums=$4 name=$5
  echo "→ $name: $repo @ $(printf '%.7s' "$rev") (gated) to the external drive"
  T=$(mktemp -d /tmp/krea-gate.XXXXXX)
  if ! hf download "$repo" LICENSE.pdf --revision "$rev" --local-dir "$T" >/dev/null 2>&1; then
    rm -rf "$T"
    echo "✗ this Mac's Hugging Face login cannot read $repo. Accept the Krea 2 Community License once on"
    echo "  https://huggingface.co/$repo (\"Agree and access repository\") with the account \`hf auth whoami\` names"
    echo "  ($(hf auth whoami 2>/dev/null | head -1 || echo 'not logged in: hf auth login')), then run this again."
    exit 3
  fi
  rm -rf "$T"
  set -f   # the --include patterns go to hf as they are, not globbed here
  # shellcheck disable=SC2086
  h3_fetch "$repo" "$rev" "$mdir" $PARTS
  set +f
  d=$FETCHED
  if [ "$repo" = "$TURBO_REPO" ]; then
    hf download "$FILTER_REPO" config.json preprocessor_config.json model.safetensors --revision "$FILTER_REV" \
      --local-dir "$d/safety/nsfw_image_detection" >/dev/null
  fi
  rm -rf "$d/.cache" "$d/safety/nsfw_image_detection/.cache"
  printf '%s\n' "$sums" > "$d/SHA256SUMS"
  h3_sha_check "$d" "$d/SHA256SUMS" || exit 1
  notice "$d" "$name"
  echo "  ✓ $name in $d ($(du -sh "$d" | awk '{print $1}'))"
}

# railway: route image-krea on Railway mux → mac-studio/krea-2-turbo, and who may use it
railway() {
  . "$MUX_HOME/railway.env"
  GW="${MUX_GATEWAY_URL:-https://mux-production-0b55.up.railway.app}"
  gw() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_GATEWAY_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$GW/api/admin$2"; }
  curl -sf "$GW/health" | js 'process.exit((j.features||[]).includes("opt-in")?0:1)' || { echo "✗ Railway's mux has no opt-in models: deploy main there first"; exit 1; }
  T=$(api GET /tenants | js 'const t=(j.data||j).find(t=>t.id==="gateway-railway");if(!t)throw new Error("no tenant gateway-railway here");if(!t.allowed.includes("+'$MODEL_ID'"))console.log(JSON.stringify({allowed:[...t.allowed,"+'$MODEL_ID'"]}))')
  if [ -n "$T" ]; then api PUT /tenants/gateway-railway "$T" >/dev/null; fi
  echo "  this Mac: gateway-railway may use $MODEL_ID"
  i=0; until gw GET /models | js 'process.exit(j.some(m=>m.id==="mac-studio/'$MODEL_ID'"&&m.enabled&&m.caps&&m.caps.optIn===true)?0:1)' 2>/dev/null; do
    i=$((i + 5)); [ $i -lt 180 ] || { echo "✗ Railway has not synced mac-studio/$MODEL_ID (with optIn) yet: run again in a minute"; exit 1; }; sleep 5; done
  gw PUT "/routes/$ROUTE" '{"kind":"image","strategy":"priority","candidates":["mac-studio/'$MODEL_ID'"],"description":"Krea 2 Turbo on the Mac Studio (1024x1024 default), content filter and AI label always on. Opt-in (+image-krea). POST /v1/images/jobs (a cold 2K picture can pass 5 minutes). docs/krea.md"}' >/dev/null
  for tenant in ${KREA_TENANTS:-}; do
    T=$(gw GET /tenants | js 'const t=(j.data||j).find(t=>t.id==="'"$tenant"'");if(!t){console.error("  (no tenant '"$tenant"' on Railway: skipped)");return}if(!t.allowed.includes("+'$ROUTE'"))console.log(JSON.stringify({allowed:[...t.allowed,"+'$ROUTE'"]}))')
    if [ -n "$T" ]; then gw PUT "/tenants/$tenant" "$T" >/dev/null; fi
    echo "  Railway: $tenant may use $ROUTE"
  done
  echo "  ✓ Railway mux: route $ROUTE → mac-studio/$MODEL_ID"
}

# --railway alone (the light lane): only Railway's side; the Mac's side must have run before
if [ -n "$RAILWAY" ] && [ "$#" = 1 ]; then railway; exit 0; fi

if [ -n "$RAW" ]; then
  fetch "$RAW_REPO" "$RAW_REV" "$RAW_DIR" "$RAW_SUMS" "Krea 2 Raw"
  case "$(where "$RAW_DIR")" in "$COLD"/*) echo "  kept cold on the drive for fine-tuning; nothing serves it" ;; esac
  exit 0
fi

fetch "$TURBO_REPO" "$TURBO_REV" "$TURBO_DIR" "$TURBO_SUMS" "Krea 2 Turbo"
[ -z "$DL_ONLY" ] || exit 0

echo "→ cold storage: $MODEL_ID is its folder (filter included)"
h3_folders "$MODEL_ID" "$TURBO_DIR"

echo "→ PyTorch and diffusers in $VENV"
PY="$(command -v python3.12 || command -v python3.11)"
[ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
# shellcheck disable=SC2086
"$VENV/bin/python" -m pip install -q --upgrade pip $PIP_PINS
"$VENV/bin/python" -c "import torch, mlx.core; from mflux.models.krea2 import Krea2; from diffusers import Krea2Pipeline; assert torch.backends.mps.is_available(), 'no MPS'" \
  || { echo "✗ mflux's Krea2, torch with MPS or diffusers' Krea2Pipeline missing in $VENV"; exit 1; }

echo "→ the server's own tests (stand-ins, no weights)"
"$VENV/bin/python" "$ROOT/server/images/test_krea_server.py" >/dev/null 2>&1 || { "$VENV/bin/python" "$ROOT/server/images/test_krea_server.py"; exit 1; }
echo "  passed"

echo "→ launchd agent $LABEL on :$PORT"
if curl -sf "http://127.0.0.1:$PORT/v1/models" | js 'process.exit(j.data[0].busy||j.data[0].jobs?0:1)' 2>/dev/null; then
  echo "  waiting for the picture being made to finish…"
  i=0; while curl -sf "http://127.0.0.1:$PORT/v1/models" | js 'process.exit(j.data[0].busy||j.data[0].jobs?0:1)' 2>/dev/null && [ $i -lt 900 ]; do sleep 5; i=$((i + 5)); done
fi
h3_agent "$LABEL" "$PORT" "$MUX_HOME/logs/krea.log" "$VENV/bin/python" "$ROOT/server/images/krea_server.py" -- PYTORCH_ENABLE_MPS_FALLBACK=1

echo "→ model $MODEL_ID and route $ROUTE in mux (opt-in: no tenant has them until named in its allowed list)"
body=$(node -e 'console.log(JSON.stringify({id:"krea-2-turbo",display_name:"Krea 2 Turbo (text to image, 1K–2K; opt-in)",kind:"image",backend:"external",base_url:"http://127.0.0.1:'$PORT'/v1",upstream_model:"krea-2-turbo",size_bytes:30e9,caps:{quality:9,speed:3,optIn:true},notes:"krea/Krea-2-Turbo (12B, distilled: 8 steps, CFG off) via mflux 0.25 on MLX, 8-bit (com.mux.krea, :8358). Krea 2 Community License (research; commercial only under US$1M revenue). Content filter (prompt words + Falconsai NSFW classifier) and AI label always on. Sync /v1/images/generations or /v1/images/jobs. docs/krea.md"}))')
api POST /models "$body" >/dev/null 2>&1 || api PATCH "/models/$MODEL_ID" "$body" >/dev/null
api PUT "/routes/$ROUTE" '{"kind":"image","strategy":"priority","candidates":["'$MODEL_ID'"],"description":"Krea 2 Turbo text to image (1024x1024 default, up to 2048), content filter and AI label always on. Opt-in (+image-krea). POST /v1/images/generations, or /v1/images/jobs through Railway. docs/krea.md"}' >/dev/null
api GET /models | js 'const m=j.find(m=>m.id==="'$MODEL_ID'");if(!m||!m.caps||m.caps.optIn!==true)throw new Error("'$MODEL_ID' is not opt-in here");console.log("  '$MODEL_ID': opt-in, route '$ROUTE' (no fallback)")'
T=$(api GET /tenants | js 'const t=(j.data||j).find(t=>t.id==="owner");if(t&&!t.allowed.includes("+'$ROUTE'"))console.log(JSON.stringify({allowed:[...t.allowed,"+'$ROUTE'"]}))' || true)
if [ -n "$T" ]; then api PUT /tenants/owner "$T" >/dev/null && echo "  tenant owner may use $ROUTE"; fi

if [ -n "$TEST" ]; then
  echo "→ the measure, through this Mac's mux (a temporary tenant and key, removed at the end)"
  h3_room 40
  h3_in "$MODEL_ID" "$TURBO_DIR"
  api PUT /tenants/krea-test '{"name":"Krea 2 measure (deploy/krea.sh)","allowed":["+image-krea"]}' >/dev/null
  KEY=$(api POST /tenants/krea-test/keys '{"name":"deploy/krea.sh"}' | js 'console.log(j.key)')
  trap 'api DELETE /tenants/krea-test >/dev/null 2>&1 || true' EXIT
  curl -sf -X POST "http://127.0.0.1:$PORT/admin/unload" >/dev/null 2>&1 || true   # so the first is a cold start
  P="A small dark cat walking down the middle of a narrow abandoned street at dawn, cracked paving, tall weathered buildings on both sides, soft mist, photographed on 35mm film"
  for run in "1024x1024 cold" "1024x1024 warm"; do
    size=${run% *} what=${run#* }
    out="$MUX_HOME/logs/krea-$size-$what"
    t0=$(date +%s)
    code=
    for try in $(seq 1 40); do
      code=$(curl -s -m 1800 -o "$out.json" -w '%{http_code}' -H "Authorization: Bearer $KEY" -H "content-type: application/json" \
        -d "{\"model\":\"$ROUTE\",\"prompt\":\"$P\",\"size\":\"$size\",\"seed\":7}" "http://127.0.0.1:${MUX_PORT:-7070}/v1/images/generations")
      [ "$code" = 503 ] || break; [ "$try" = 1 ] && echo "  busy or short of memory ($(head -c 200 "$out.json")): trying every 30 s for up to 20 minutes"; sleep 30
    done
    [ "$code" = 200 ] || { echo "✗ $size $what: HTTP $code $(head -c 300 "$out.json") (see $MUX_HOME/logs/krea.log)"; rm -f "$out.json"; exit 1; }
    jsa 'if(j.model!=="'$MODEL_ID'"||j.label_burned!==true)throw new Error("answered by "+j.model+", label "+j.label_burned);require("fs").writeFileSync(process.argv[1],Buffer.from(j.data[0].b64_json,"base64"));const st=j.stats;console.log("  "+process.argv[2]+": "+st.seconds+" s on the server (load "+st.load_seconds+" s, "+st.steps+" steps "+st.generate_seconds+" s), "+process.argv[3]+" s through mux, peak "+st.peak_gb+" GB, NSFW "+st.nsfw_scores.join(","))' \
      "$out.png" "$size $what" "$(( $(date +%s) - t0 ))" < "$out.json"
    rm -f "$out.json"
  done
  echo "  pictures: $MUX_HOME/logs/krea-*.png; memory now: $(sysctl -n vm.swapusage)"
fi

if [ -n "$MEASURE" ]; then
  echo "→ the engines side by side (fresh processes on :8359; the live server is unloaded first)"
  h3_room 40
  h3_in "$MODEL_ID" "$TURBO_DIR"
  curl -sf -X POST "http://127.0.0.1:$PORT/admin/unload" >/dev/null 2>&1 || true
  P="A small dark cat walking down the middle of a narrow abandoned street at dawn, cracked paving, tall weathered buildings on both sides, soft mist, photographed on 35mm film"
  for eng in "mflux 8" "mflux 0" "diffusers 0"; do
    e=${eng% *} q=${eng#* }
    name="$e$([ "$q" = 0 ] && echo -bf16 || echo "-q$q")"
    log="$MUX_HOME/logs/krea-measure-$name.log"
    MUX_KREA_PORT=8359 MUX_KREA_ENGINE=$e MUX_KREA_QUANTIZE=$q HF_HUB_OFFLINE=1 PYTORCH_ENABLE_MPS_FALLBACK=1 \
      "$VENV/bin/python" "$ROOT/server/images/krea_server.py" > "$log" 2>&1 &
    pid=$!
    for _ in $(seq 1 30); do curl -sf -o /dev/null http://127.0.0.1:8359/health && break; sleep 1; done
    for run in "2048x2048 cold" "2048x2048 warm" "1024x1024 warm"; do
      size=${run% *} what=${run#* }
      out="$MUX_HOME/logs/krea-measure-$name-$size-$what"
      code=$(curl -s -m 3600 -o "$out.json" -w '%{http_code}' -H "content-type: application/json" \
        -d "{\"prompt\":\"$P\",\"size\":\"$size\",\"seed\":7}" http://127.0.0.1:8359/v1/images/generations)
      if [ "$code" = 200 ]; then
        jsa 'require("fs").writeFileSync(process.argv[1],Buffer.from(j.data[0].b64_json,"base64"));const st=j.stats;console.log("  "+process.argv[2]+": "+st.seconds+" s (load "+st.load_seconds+" s, 8 steps "+st.generate_seconds+" s), peak "+st.peak_gb+" GB")' \
          "$out.png" "$name $size $what" < "$out.json"
      else
        echo "  $name $size $what: HTTP $code $(head -c 200 "$out.json") (see $log)"
      fi
      rm -f "$out.json"
    done
    kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true
    sleep 5
  done
  echo "  pictures: $MUX_HOME/logs/krea-measure-*.png"
fi

[ -z "$RAILWAY" ] || railway
echo "✓ Krea 2 Turbo on :$PORT — model $MODEL_ID, route $ROUTE (opt-in). Raw: ./deploy/krea.sh --raw (kept cold)"
