#!/bin/sh
# HunyuanVideo 1.5 (Tencent, 8.3B) on this Mac through diffusers on MPS — model `hunyuanvideo-1.5`, route `video-hunyuan`.
# Owner, 2026-12-25: "Download latest LTX and two other super models for Mac also uncensored for porn" and "ADD these Wan
# and Hunyuan have community adult add-ons." What it is, its licence (Tencent Hunyuan Community License: the territory
# excludes the EU, UK and South Korea, which by the owner's rule does not rule it out), the pins, the adult LoRAs and why
# each passed, the API and the estimated times: docs/video-hunyuan.md.
#
# Downloads go to the external drive (owner, 2026-12-25), each folder SHA-256 checked against the Hub's LFS hashes at
# the pinned revision (deploy/hunyuan/*.sha256); the float32 transformers are stored in bfloat16 (deploy/hunyuan/to-bf16.py).
# Cold storage knows the folders and brings them in on the first request (or h3_in for the test clip).
# server/video/hunyuan_server.py on 127.0.0.1:8341 (launchd com.mux.video-hunyuan). Opt-in (+video-hunyuan). No fallback.
#   ./deploy/video-hunyuan.sh                 the base (720p T2V, the shared text encoders and VAE: 53 GB, 37 after bf16),
#                                             480p T2V CFG-distilled (33 GB, 17 after bf16), 480p I2V step-distilled (17 GB);
#                                             the venv, the server, the model and route; the adult LoRAs if
#                                             ~/.mux/civitai.env has CIVITAI_TOKEN; one 2 s 480p image-to-video test clip
#   ./deploy/video-hunyuan.sh --with-i2v-720  also 720p I2V CFG-distilled (33 GB, 17 after bf16)
#   ./deploy/video-hunyuan.sh --no-test       without the test clip
#   ./deploy/video-hunyuan.sh --free-memory   unload qwen3.6 (HUNYUAN_FREE_MODELS) for the test clip, which wants 48 GB
#                                             free, and load it again when the script ends
#   ./deploy/video-hunyuan.sh --railway       also on Railway: route video-hunyuan for the tenants in H3_TENANTS (default
#                                             thread), and the adult LoRAs opened to thread (+adult-loras)
# Adult LoRAs (Civitai needs an account key to download): owner, put CIVITAI_TOKEN=<your key> in ~/.mux/civitai.env
# (chmod 600) and run this again. mux reads it there on each use and sends it only to civitai.com; never printed or committed.
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
PORT=8341
LABEL=com.mux.video-hunyuan
MODEL_ID=hunyuanvideo-1.5
ROUTE=video-hunyuan
VENV="$MUX_HOME/video-hunyuan-venv"
PIP_PINS="torch==2.14.1 diffusers==0.42.1 transformers==5.22.2 accelerate==1.15.0 peft==0.22.0 safetensors==0.8.0 sentencepiece==0.2.2 protobuf pillow numpy"
LICENSE_REPO=tencent/HunyuanVideo-1.5
LICENSE_REV=9b49404b3f5df2a8f0b31df27a0c7ab872e7b038
COMMUNITY=hunyuanvideo-community/HunyuanVideo-1.5-Diffusers
# variant repo name → revision (the Hub's commit, 2026-12-25)
REV_720p_t2v=f4dbc4a1efa4ac8ea56680cdf79d9f455105e814
REV_480p_t2v_distilled=1abb14f06518f37448dcf3a6917dd086dd7045c7
REV_480p_i2v_step_distilled=854c04a4c8a53d990b418c7478f0802c0fc8c726
REV_720p_i2v_distilled=a1d10cf3af7978bf090b0ab3d8cd79b143444e23
TEST=1 RAILWAY= I2V720= FREE_MEM=
while [ $# -gt 0 ]; do
  case "$1" in --no-test) TEST= ;; --railway) RAILWAY=1 ;; --with-i2v-720) I2V720=1 ;; --free-memory) FREE_MEM=1 ;; *) echo "unknown flag $1"; exit 2 ;; esac
  shift
done

echo "→ venv $VENV (PyTorch with MPS, diffusers 0.42.1: HunyuanVideo15Pipeline)"
PY=/opt/homebrew/bin/python3.11
[ -x "$PY" ] || PY=$(command -v python3)
[ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
# shellcheck disable=SC2086
"$VENV/bin/python" -c 'import torch, diffusers, peft; from diffusers import HunyuanVideo15Pipeline; assert diffusers.__version__ == "0.42.1"' 2>/dev/null \
  || "$VENV/bin/pip" install -q $PIP_PINS
"$VENV/bin/python" -c 'import torch; assert torch.backends.mps.is_available(), "no MPS"; print("  torch", torch.__version__, "MPS ok")'

# fetch NAME DIR INCLUDE…: one community repo at its pin into DIR (on the drive), SHA-checked, its transformer in bf16
fetch() {
  name=$1 dir=$2; shift 2
  rev=$(eval echo "\$REV_$name")
  if [ -f "$dir/.mux-ready" ] || [ -f "$COLD/$(basename "$dir")/.mux-ready" ]; then echo "  $(basename "$dir"): ready"; return 0; fi
  repo="$COMMUNITY-$name"   # the community publishes one repo per variant (…-Diffusers-720p_t2v), not one with subfolders
  echo "→ $repo @ $(echo "$rev" | cut -c1-8)"
  FETCHED=
  inc=; for pat in "$@" README.md; do inc="$inc --include $pat"; done   # hf takes each pattern after its own --include
  set -f; h3_fetch "$repo" "$rev" "$dir" --repo-type model $inc; set +f   # patterns hold no spaces; -f keeps their * for hf
  h3_fetch_license "$FETCHED"
  sums="$FETCHED/SHA256SUMS.mux"
  : > "$sums"
  for pat in "$@"; do
    case "$pat" in */\*) grep "  ${pat%\*}" "$ROOT/deploy/hunyuan/$name.sha256" >> "$sums" || true ;; *) grep "  $pat\$" "$ROOT/deploy/hunyuan/$name.sha256" >> "$sums" || true ;; esac
  done
  h3_sha_check "$FETCHED" "$sums"
  printf '%s@%s (files: %s), from %s@%s\n' "$repo" "$rev" "$*" "$LICENSE_REPO" "$LICENSE_REV" > "$FETCHED/SOURCE.mux"
  if grep -q '"float32"\|"torch_dtype": "float32"' "$FETCHED/transformer/config.json" 2>/dev/null \
     || [ "$(du -sk "$FETCHED/transformer" | awk '{print $1}')" -gt 25000000 ]; then
    echo "  storing the float32 transformer in bfloat16 (halves 33 GB; ~45 GB of memory, minutes)"
    "$VENV/bin/python" -I "$ROOT/deploy/hunyuan/to-bf16.py" "$FETCHED" "$repo@$rev"
  fi
  touch "$FETCHED/.mux-ready"
}
# the licence and its notice come from Tencent's own repo (the community repos carry no LICENSE file)
h3_fetch_license() {
  [ -f "$1/LICENSE" ] && return 0
  hf download "$LICENSE_REPO" --revision "$LICENSE_REV" --include "LICENSE*" --include "NOTICE*" --include "Notice*" --local-dir "$1" >/dev/null
  [ -f "$1/LICENSE" ] || { echo "✗ no LICENSE from $LICENSE_REPO@$LICENSE_REV"; exit 1; }
}

BASE="$M/hunyuanvideo-1.5-base"
T480="$M/hunyuanvideo-1.5-480p_t2v_distilled"
I480="$M/hunyuanvideo-1.5-480p_i2v_step_distilled"
I720="$M/hunyuanvideo-1.5-720p_i2v_distilled"
COMMON="model_index.json scheduler/* guider/* transformer/*"
# shellcheck disable=SC2086
{
  fetch 720p_t2v "$BASE" $COMMON "text_encoder/*" "text_encoder_2/*" "tokenizer/*" "tokenizer_2/*" "vae/*"
  fetch 480p_t2v_distilled "$T480" $COMMON
  fetch 480p_i2v_step_distilled "$I480" $COMMON "image_encoder/*" "feature_extractor/*"
  [ -z "$I2V720" ] || fetch 720p_i2v_distilled "$I720" $COMMON "image_encoder/*" "feature_extractor/*"
}
FOLDERS="$BASE $T480 $I480"
[ -z "$I2V720" ] && [ ! -e "$I720" ] && [ ! -e "$COLD/$(basename "$I720")" ] || FOLDERS="$FOLDERS $I720"

echo "→ the server's stand-in tests in this venv (with PyTorch: sliced attention and the VAE's conv3d by frames too)"
"$VENV/bin/python" "$ROOT/server/video/test_hunyuan_server.py" > "$MUX_HOME/logs/video-hunyuan-tests.log" 2>&1 \
  || { echo "✗ tests failed: tail $MUX_HOME/logs/video-hunyuan-tests.log"; tail -5 "$MUX_HOME/logs/video-hunyuan-tests.log"; exit 1; }
grep '^ok\|^all' "$MUX_HOME/logs/video-hunyuan-tests.log" | tail -3 | sed 's/^/  /'

echo "→ launchd agent $LABEL"
h3_agent "$LABEL" "$PORT" "$MUX_HOME/logs/video-hunyuan.log" "$VENV/bin/python" "$ROOT/server/video/hunyuan_server.py" -- \
  MUX_HUNYUAN_PORT=$PORT MUX_HUNYUAN_MODEL=$MODEL_ID MUX_HUNYUAN_DIR="$M" PYTORCH_ENABLE_MPS_FALLBACK=1 \
  PYTORCH_MPS_HIGH_WATERMARK_RATIO=0.0 TOKENIZERS_PARALLELISM=false

echo "→ model $MODEL_ID (opt-in; LoRA family hunyuan15 by its name), route $ROUTE, cold storage"
NOTES="HunyuanVideo 1.5 (Tencent, 8.3B; Tencent Hunyuan Community License: territory excludes the EU, UK and South Korea, which the owner's rule accepts; keep the Notice; no outputs to improve other models; 100M MAU cap; its Acceptable Use Policy passes on) via diffusers 0.42.1 on MPS: text to video 848x480 / 480x848 (CFG-distilled) and 1280x720 / 720x1280 (full), image to video 848x480 / 480x832 (step-distilled, 8 steps), 1-5 s at 16-24 fps, slow (tens of minutes to hours). LoRAs of family hunyuan15; adult LoRAs only for tenants with +adult-loras. AI label always burned in. com.mux.video-hunyuan, :$PORT. Opt-in: +$ROUTE. docs/video-hunyuan.md"
h3_register "$MODEL_ID" "$PORT" "$ROUTE" "HunyuanVideo 1.5 (video-hunyuan; opt-in)" 72000000000 "$NOTES" \
  "Text or image to video from HunyuanVideo 1.5 (Tencent, diffusers on MPS): 480p and 720p, 1-5 s, slow; LoRAs of family hunyuan15; the AI label is always burned in. Opt-in (+video-hunyuan); no fallback. docs/video-hunyuan.md"
# shellcheck disable=SC2086
h3_folders "$MODEL_ID" $FOLDERS

echo "→ adult LoRAs for HunyuanVideo 1.5 (Civitai, MrReclusive666; pinned by SHA-256; docs/video-hunyuan.md)"
# mux reads CIVITAI_TOKEN from ~/.mux/civitai.env (else mux.env) on each use; it is never printed or sent here
grep -qs '^CIVITAI_TOKEN=.' "$MUX_HOME/civitai.env" "$MUX_HOME/mux.env" || echo "  (no CIVITAI_TOKEN: they wait; owner: put CIVITAI_TOKEN=<your Civitai API key> in ~/.mux/civitai.env (chmod 600), then run ./deploy/video-hunyuan.sh --no-test again)"
api POST "/loras/builtins?set=hunyuan-adult" | js 'for (const x of j.data||[]) console.log("  "+x.id+": "+x.status)' || echo "  (mux refused: see its log)"
echo "  they download into the LoRA library (1.6 GB); adult LoRAs are seen only by tenants with +adult-loras"

if [ -n "$RAILWAY" ]; then
  echo "→ Railway mux"
  . "$MUX_HOME/railway.env"
  GW="${MUX_GATEWAY_URL:-https://mux-production-0b55.up.railway.app}"
  curl -sf "$GW/health" | js 'process.exit((j.features||[]).includes("adult-loras")?0:1)' \
    || { echo "✗ Railway's mux does not know adult LoRAs yet (no adult-loras in /health features): deploy this branch there first"; exit 1; }
  h3_railway "$MODEL_ID" "$ROUTE" "Text or image to video (HunyuanVideo 1.5 on the Mac, diffusers): 480p / 720p, 1-5 s, slow; the AI label is always on. Opt-in (+video-hunyuan); no fallback. docs/video-hunyuan.md"
  # Adult LoRAs: off for every tenant unless opened. thread only, on both sides: Railway's tenant (+adult-loras) and this
  # Mac's gateway-railway for thread (+adult-loras:thread; a header alone never opens them)
  for side in mac railway; do
    if [ $side = mac ]; then get() { api GET /tenants; }; put() { api PUT "/tenants/$1" "$2"; }; t=gateway-railway; flag=+adult-loras:thread
    else get() { curl -sf -H "Authorization: Bearer $MUX_GATEWAY_ADMIN_TOKEN" "$GW/api/admin/tenants"; }; put() { curl -sf -X PUT -H "Authorization: Bearer $MUX_GATEWAY_ADMIN_TOKEN" -H "content-type: application/json" -d "$2" "$GW/api/admin/tenants/$1"; }; t=thread; flag=+adult-loras; fi
    T=$(get | js 'const t=j.find(t=>t.id==="'"$t"'");if(t&&!t.allowed.includes("'"$flag"'"))console.log(JSON.stringify({allowed:[...t.allowed,"'"$flag"'"]}))')
    [ -z "$T" ] || put "$t" "$T" >/dev/null
  done
  echo "  ADULT LORAS OPENED FOR TENANT thread ONLY (Railway thread: +adult-loras; this Mac's gateway-railway: +adult-loras:thread). Every other tenant stays without them."
fi

[ -n "$TEST" ] || { echo "✓ video-hunyuan: $MODEL_ID on :$PORT (no test)"; exit 0; }
echo "→ one 2 s 480p image-to-video clip (step-distilled, 8 steps; estimated ~10 min plus loading)"
h3_room 75
for f in $FOLDERS; do h3_in "$MODEL_ID" "$f"; done
FREED=
if [ -n "$FREE_MEM" ]; then
  for id in ${HUNYUAN_FREE_MODELS:-qwen3.6-35b-a3b}; do
    # switched off, then unloaded: a chat request would load it straight back otherwise (owner, 2026-12-26: "1")
    api PATCH "/models/$id" '{"enabled":false}' >/dev/null || true
    api POST "/models/$id/unload" '{}' >/dev/null || true
    FREED="$FREED $id"; echo "  $id switched off and unloaded for the test (--free-memory; back on when this ends)"
  done
  trap 'for id in $FREED; do api PATCH "/models/$id" "{\"enabled\":true}" >/dev/null || echo "  ✗ $id: switch it on by hand"; api POST "/models/$id/load" "{}" >/dev/null && echo "  $id on and loaded again"; done' EXIT
fi
REF="$MUX_HOME/logs/hunyuan-reference.png"
[ -s "$REF" ] || curl -sf -H "content-type: application/json" \
  -d '{"model":"flux2-klein-4b-q4","prompt":"A woman in her thirties with short dark hair in a denim jacket stands on a sunny city street, looking at the camera, natural light","size":"848x480","seed":11}' \
  "http://127.0.0.1:8312/v1/images/generations" | node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>require("fs").writeFileSync(process.argv[1],Buffer.from(JSON.parse(s).data[0].b64_json,"base64")))' "$REF"
[ -s "$REF" ] || { echo "✗ no reference picture from the image server (:8312)"; exit 1; }
BODY="$MUX_HOME/logs/video-hunyuan-test.json"
node -e 'const fs=require("fs");fs.writeFileSync(process.argv[2],JSON.stringify({model:"video-hunyuan",prompt:"The woman smiles, turns her head toward the passing traffic and brushes her hair back; the camera slowly pushes in",seconds:2,size:"848x480",seed:7,image_b64:fs.readFileSync(process.argv[1]).toString("base64")}))' "$REF" "$BODY"
# the agent was just (re)started above: wait for it to answer before sending the job (2026-12-26 the job went to a
# server still starting, the empty answer stopped the script with a JSON error)
n=0; until curl -sf "http://127.0.0.1:$PORT/v1/models" >/dev/null; do n=$((n + 1)); [ $n -lt 60 ] || { echo "✗ the server on :$PORT did not answer in 5 minutes: tail $MUX_HOME/logs/video-hunyuan.log"; exit 1; }; sleep 5; done
ANS=$(curl -s -H "content-type: application/json" --data-binary "@$BODY" -w '\n%{http_code}' "http://127.0.0.1:$PORT/v1/videos/generations")
case "$(printf '%s' "$ANS" | tail -1)" in 2*) ;; *) echo "✗ the server answered $(printf '%s' "$ANS" | tail -1): $(printf '%s' "$ANS" | sed '$d' | head -c 400)"; rm -f "$BODY"; exit 1 ;; esac
ID=$(printf '%s' "$ANS" | sed '$d' | js 'console.log(j.id)')
rm -f "$BODY"
T0=$(date +%s)
while :; do
  J=$(curl -sf "http://127.0.0.1:$PORT/v1/videos/$ID") || { echo "✗ the server stopped answering mid-job (it died: on 2026-12-26 the clip's process ended with no traceback, most likely macOS taking it for memory): tail $MUX_HOME/logs/video-hunyuan.log"; exit 1; }
  S=$(printf '%s' "$J" | js 'console.log(j.status+" "+Math.round(j.progress*100)+"%"+(j.error?" "+j.error.message:"")+(j.stats?" — "+Object.entries(j.stats).map(([k,v])=>k+" "+v).join(", "):""))')
  case "$S" in succeeded*) echo "  $S"; break ;; failed*|cancelled*) echo "✗ $S"; exit 1 ;; esac
  [ $(( $(date +%s) - T0 )) -lt 10800 ] || { echo "✗ not done after 3 hours ($S)"; exit 1; }
  printf '  %s, %s s\n' "$S" "$(( $(date +%s) - T0 ))"; sleep 30
done
curl -sf -o "$MUX_HOME/logs/video-hunyuan-test.mp4" "http://127.0.0.1:$PORT/v1/videos/$ID/content"
echo "  wrote $MUX_HOME/logs/video-hunyuan-test.mp4 in $(( $(date +%s) - T0 )) s; record the time and peak in docs/video-hunyuan.md (Measured)"
echo "  (cold storage sends the folders back out to the drive after an hour unused)"
echo "✓ video-hunyuan: $MODEL_ID on :$PORT — POST /v1/videos/generations with model video-hunyuan (opt-in tenants only)"
