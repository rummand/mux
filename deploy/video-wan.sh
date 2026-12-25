#!/bin/sh
# Wan 2.2 A14B on this Mac (Alibaba Wan-AI, Apache-2.0): text to video and image to video, both two-expert MoE, in MLX
# through Blaizzy/mlx-video (MIT) — model `wan2.2-a14b`, route `video-wan`. Owner, 2026-12-25: "Download latest LTX and
# two other super models for Mac also uncensored for porn"; "ADD these Wan and Hunyuan have community adult add-ons".
# Why, licences, pins, the adult LoRAs and their rules, memory and disk: docs/video-wan.md.
# server/video/wan_server.py on 127.0.0.1:8338 (launchd com.mux.video-wan) runs one mlx-video process per job; the AI
# label is burned into every frame (it cannot be turned off). Opt-in: a tenant needs "+video-wan"; adult LoRAs also need
# "+adult-loras". No fallback route.
#   ./deploy/video-wan.sh              mlx-video (pinned) in ~/.mux/video-wan-venv; the official T2V and I2V weights
#                                      (pinned, 126 GB each, SHA-256 checked) onto the cold-storage drive, converted there
#                                      to bf16 and then to int8 on the internal disk (~31 GB each, the text encoder and VAE
#                                      shared), the Lightning 4-step LoRAs (4.9 GB), the agent, model, route, cold-storage
#                                      folders, the adult LoRAs from Hugging Face (Civitai's with a key), a 2 s test clip of
#                                      each mode, then the model goes out to the drive until it is asked for
#   --t2v-only      text to video only (skip the I2V download and conversion)
#   --no-test       no test clips (nothing loaded)
#   --keep-in       leave the model on the internal disk after the test
#   --keep-source   keep the official weights and the bf16 conversion on the drive (252 + 114 GB)
#   --no-adult      do not fetch the adult LoRAs
#   --railway       also on Railway's mux: route video-wan → mac-studio/wan2.2-a14b for H3_TENANTS (default thread), and
#                   "+adult-loras" for WAN_ADULT_TENANTS (default thread) there and for gateway-railway here
# Keys and tokens are never printed.
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
PORT=8338
LABEL=com.mux.video-wan
MODEL_ID=wan2.2-a14b
ROUTE=video-wan
CODE="$MUX_HOME/src/mlx-video"
VENV="$MUX_HOME/video-wan-venv"
# Pinned (docs/video-wan.md). Change them together, then run the test.
MLXV_REPO=https://github.com/Blaizzy/mlx-video.git
MLXV_REV=87db56a51758fefb748a359b90a5283bb8ba4837   # main, 2026-05-13 (no release tags; version 0.0.1)
TORCH_VER=2.16.0                                    # only the converter reads the official .pth files with it
T2V_REPO=Wan-AI/Wan2.2-T2V-A14B
T2V_REV=c8c270b13ee05bfa474194ac9fb07a5868a97cea
I2V_REPO=Wan-AI/Wan2.2-I2V-A14B
I2V_REV=206a9ee1b7bfaaf8f7e4d81335650533490646a3
LIGHT_REPO=lightx2v/Wan2.2-Lightning
LIGHT_REV=18bccf8884ec0a078eed79785eb4ef13ea16ce1e
TOK_REPO=google/umt5-xxl                            # mlx-video loads the tokenizer by this name
TOK_REV=66cb9e7e85526fe440a945569e42c72fb6cbc0ad
T2V="$M/wan2.2-t2v-a14b-mlx-q8"
I2V="$M/wan2.2-i2v-a14b-mlx-q8"
LIGHT="$M/wan2.2-lightning"
T2V_ON=1 I2V_ON=1 TEST=1 KEEP_IN= KEEP_SRC= ADULT=1 RAILWAY=
while [ $# -gt 0 ]; do
  case "$1" in
    --t2v-only) I2V_ON= ;; --no-test) TEST= ;; --keep-in) KEEP_IN=1 ;; --keep-source) KEEP_SRC=1 ;; --no-adult) ADULT= ;;
    --railway) RAILWAY=1 ;; *) echo "unknown flag $1"; exit 2 ;;
  esac
  shift
done
command -v uv >/dev/null || { echo "uv is needed (brew install uv)"; exit 1; }
# Memory macOS can hand out now (free, inactive, speculative), in GB
avail_gb() { vm_stat | awk '/page size of/ {ps=$8} /Pages free/ {f=$3} /Pages inactive/ {i=$3} /Pages speculative/ {s=$3} END {printf "%d", (f+i+s)*ps/1073741824}'; }
# wait_mem GB WHAT: wait up to 30 minutes for that much memory (other models let go after 10 idle minutes)
wait_mem() {
  for _ in $(seq 1 180); do [ "$(avail_gb)" -ge "$1" ] && return 0; printf '  %s wants %s GB free, %s GB now: waiting\n' "$2" "$1" "$(avail_gb)"; sleep 10; done
  echo "✗ $2: only $(avail_gb) GB free after 30 minutes; run again when the Mac is quieter"; exit 1
}
feature() { curl -sf "$1/health" | js 'process.exit((j.features||[]).includes("video-wan")?0:1)'; }

echo "→ mlx-video at ${MLXV_REV%"${MLXV_REV#????????}"} (MIT) in $CODE, its locked packages in $VENV (+ torch $TORCH_VER for the converter)"
[ -d "$CODE/.git" ] || git clone -q "$MLXV_REPO" "$CODE"
if [ "$(git -C "$CODE" rev-parse HEAD)" != "$MLXV_REV" ]; then git -C "$CODE" fetch -q origin; git -C "$CODE" checkout -q "$MLXV_REV"; fi
(cd "$CODE" && UV_PROJECT_ENVIRONMENT="$VENV" uv sync --frozen --inexact --python 3.12 -q)
uv pip install -q --python "$VENV/bin/python" "torch==$TORCH_VER"
[ -x "$VENV/bin/mlx_video.wan_2.generate" ] || { echo "✗ no mlx_video.wan_2.generate in $VENV/bin"; exit 1; }
"$VENV/bin/python" -c "import mlx.core as mx, mlx_video, numpy, PIL, torch; print('  mlx', mx.__version__, '· torch', torch.__version__)"

echo "→ the UMT5 tokenizer ($TOK_REPO @ ${TOK_REV%"${TOK_REV#????????}"}, tokenizer files only) in the Hub cache, for offline runs"
hf download "$TOK_REPO" --revision "$TOK_REV" --include "tokenizer*" --include "spiece.model" --include "special_tokens_map.json" --include "config.json" >/dev/null
HUB="${HF_HOME:-$HOME/.cache/huggingface}/hub/models--google--umt5-xxl"
mkdir -p "$HUB/refs" && printf '%s' "$TOK_REV" > "$HUB/refs/main"   # "main" offline is the pinned revision

# fetch_convert REPO REV OUT NAME: the official weights onto the drive (SHA-256 checked against the Hub's LFS records at
# that revision), mlx-video's converter to bf16 on the drive, then its int8 quantizer onto the internal disk
fetch_convert() {
  repo=$1 rev=$2 out=$3 name=$4
  if [ -f "$out/high_noise_model.safetensors" ] && [ -f "$out/low_noise_model.safetensors" ] && grep -q '"bits": 8' "$out/config.json" 2>/dev/null; then
    echo "  $name: int8 already in $out ($(du -sh "$out" | awk '{print $1}'))"; return 0
  fi
  drive_online || { echo "✗ the cold-storage drive ($DRIVE) is needed: the official $name is 126 GB, converted on the drive"; exit 1; }
  src="$COLD/staging/$name-src" bf="$COLD/staging/$name-bf16"
  mkdir -p "$src" "$bf"
  have=$(du -sg "$src" "$bf" 2>/dev/null | awk '{s+=$1} END {print s+0}')
  [ "$(free_gb "$DRIVE")" -ge $((126 + 58 - have + 20)) ] || { echo "✗ the drive has $(free_gb "$DRIVE") GB free; $name needs ~$((126 + 58 - have)) GB more there and 20 kept free"; exit 1; }
  echo "  $name: $repo @ ${rev%"${rev#????????}"} (126 GB) → $src"
  hf download "$repo" --revision "$rev" --local-dir "$src" --include "high_noise_model/*" --include "low_noise_model/*" \
    --include "models_t5_umt5-xxl-enc-bf16.pth" --include "Wan2.1_VAE.pth" --include "google/*" --include "configuration.json" --include "README.md" >/dev/null
  curl -sf "https://huggingface.co/api/models/$repo/revision/$rev?blobs=true" | node -e '
    let s="";process.stdin.on("data",d=>s+=d).on("end",()=>{for(const f of JSON.parse(s).siblings)if(f.lfs&&/^(high_noise_model|low_noise_model)\/|^models_t5|^Wan2\.1_VAE/.test(f.rfilename))console.log(f.lfs.sha256+"  "+f.rfilename)})' > "$src/SHA256SUMS"
  [ -s "$src/SHA256SUMS" ] || { echo "✗ could not read the Hub's SHA-256 records for $repo"; exit 1; }
  h3_sha_check "$src" "$src/SHA256SUMS"
  if [ ! -f "$bf/high_noise_model.safetensors" ] || [ ! -f "$bf/low_noise_model.safetensors" ] || [ ! -f "$bf/vae.safetensors" ]; then
    wait_mem 72 "converting $name to bf16"
    echo "  $name: converting to bf16 on the drive (mlx-video's converter; tens of minutes)"
    "$VENV/bin/python" -m mlx_video.models.wan_2.convert --checkpoint-dir "$src" --output-dir "$bf" --dtype bfloat16 --model-version 2.2 \
      > "$MUX_HOME/logs/video-wan-convert-$name.log" 2>&1 || { echo "✗ conversion failed: tail $MUX_HOME/logs/video-wan-convert-$name.log"; tail -5 "$MUX_HOME/logs/video-wan-convert-$name.log"; exit 1; }
  fi
  h3_room 45
  wait_mem 40 "quantizing $name to int8"
  echo "  $name: int8 (group 64) onto the internal disk → $out"
  "$VENV/bin/python" -m mlx_video.models.wan_2.convert --checkpoint-dir "$bf" --output-dir "$out" --quantize-only --bits 8 --group-size 64 \
    >> "$MUX_HOME/logs/video-wan-convert-$name.log" 2>&1 || { echo "✗ quantizing failed: tail $MUX_HOME/logs/video-wan-convert-$name.log"; exit 1; }
  grep -q '"bits": 8' "$out/config.json" || { echo "✗ $out/config.json does not say 8-bit"; exit 1; }
  printf 'Converted from %s @ %s (Apache-2.0, Copyright Alibaba Wan Team) with Blaizzy/mlx-video @ %s, int8 group 64. Modified: converted and quantized.\n' "$repo" "$rev" "$MLXV_REV" > "$out/NOTICE.txt"
  if [ -z "$KEEP_SRC" ]; then rm -rf "$src" "$bf"; echo "  $name: the official weights and the bf16 copy deleted from the drive (--keep-source keeps them)"; fi
  echo "  $name: $(du -sh "$out" | awk '{print $1}') in $out"
}

echo "→ weights: official Wan 2.2 A14B, converted with mlx-video's own converter"
fetch_convert "$T2V_REPO" "$T2V_REV" "$T2V" wan2.2-t2v-a14b
if [ -n "$I2V_ON" ]; then
  fetch_convert "$I2V_REPO" "$I2V_REV" "$I2V" wan2.2-i2v-a14b
  # The text encoder and the VAE are the same files in both (the same .pth upstream): one copy on disk
  for f in t5_encoder.safetensors vae.safetensors; do
    if [ -f "$T2V/$f" ] && [ -f "$I2V/$f" ] && [ "$(stat -f %i "$T2V/$f")" != "$(stat -f %i "$I2V/$f")" ] && cmp -s "$T2V/$f" "$I2V/$f"; then
      ln -f "$T2V/$f" "$I2V/$f" && echo "  $f shared between T2V and I2V"
    fi
  done
fi

echo "→ Lightning 4-step LoRAs ($LIGHT_REPO @ ${LIGHT_REV%"${LIGHT_REV#????????}"}, Apache-2.0; 4.9 GB)"
h3_room 10
h3_hf_fetch "$LIGHT_REPO" "$LIGHT_REV" "$LIGHT" --include "Wan2.2-T2V-A14B-4steps-lora-rank64-Seko-V2.0/*.safetensors" \
  --include "Wan2.2-I2V-A14B-4steps-lora-rank64-Seko-V1/*.safetensors" --include README.md
cat > "$LIGHT/SHA256SUMS" <<'SUMS'
78cc2c9b44aca9ded8f69c6619639edca7459308051161253c3aa04ac6169a58  Wan2.2-T2V-A14B-4steps-lora-rank64-Seko-V2.0/high_noise_model.safetensors
6bb498f926e71217106c3642e75273580c1de2dec0a6902cbae8e83d2402d5cf  Wan2.2-T2V-A14B-4steps-lora-rank64-Seko-V2.0/low_noise_model.safetensors
d176c808d6fc461999b68e321efcb7501b20b8c3797523ed0df14f7d1deff11e  Wan2.2-I2V-A14B-4steps-lora-rank64-Seko-V1/high_noise_model.safetensors
024f21de095bc8fad9809ded3e9e49a2e170dcf27075da8145ba7d60d8aab7f9  Wan2.2-I2V-A14B-4steps-lora-rank64-Seko-V1/low_noise_model.safetensors
SUMS
h3_sha_check "$LIGHT" "$LIGHT/SHA256SUMS"

echo "→ tests (stand-in mlx-video, no weights)"
"$VENV/bin/python" "$ROOT/server/video/test_wan_server.py" 2>/dev/null | tail -1

echo "→ launchd agent $LABEL"
h3_agent "$LABEL" "$PORT" "$MUX_HOME/logs/video-wan.log" "$VENV/bin/python" "$ROOT/server/video/wan_server.py" -- \
  MUX_WAN_PORT=$PORT MUX_WAN_MODEL=$MODEL_ID MUX_WAN_T2V="$T2V" MUX_WAN_I2V="$I2V" MUX_WAN_LIGHTNING="$LIGHT"

# This Mac's mux must know the Wan LoRA family and the adult-LoRA rule (feature video-wan)
if ! feature "http://127.0.0.1:${MUX_PORT:-7070}"; then
  echo "→ mux on this Mac: build with video-wan, then restart with no request in flight"
  (cd "$ROOT" && npm run build -w server >/dev/null) || { echo "✗ npm run build"; exit 1; }
  i=0
  until api GET /system | js 'process.exit(Object.values(j.inflight||{}).reduce((a,b)=>a+b,0)?1:0)'; do
    i=$((i + 1)); [ $i -lt 300 ] || { echo "  still busy after 5 minutes: restarting anyway"; break; }; sleep 1
  done
  launchctl kickstart -k "gui/$(id -u)/com.mux.server"
  i=0; until feature "http://127.0.0.1:${MUX_PORT:-7070}" 2>/dev/null; do
    i=$((i + 1)); [ $i -lt 60 ] || { echo "✗ mux did not come back with video-wan (is this tree on main?)"; exit 1; }; sleep 2
  done
  echo "  mux is back, with video-wan"
fi

echo "→ model $MODEL_ID (opt-in), route $ROUTE, cold storage"
NOTES="Wan 2.2 A14B (Wan-AI, Apache-2.0; credit the Wan team) T2V and I2V, two-expert MoE, int8 MLX converted with Blaizzy/mlx-video @${MLXV_REV%"${MLXV_REV#???????}"} (MIT): 1-5 s at 16 fps, 1280x720 / 720x1280 / 832x480 / 480x832; speed lightning (lightx2v 4-step LoRAs, Apache-2.0) or full. LoRAs: wan22 family, high/low pairs; adult LoRAs only with +adult-loras, fictional adults only, a first frame needs first_frame_source. AI label always burned in. One mlx-video per job (com.mux.video-wan, :$PORT). Opt-in: +$ROUTE. docs/video-wan.md"
h3_register "$MODEL_ID" "$PORT" "$ROUTE" "Wan 2.2 A14B (video-wan; opt-in)" 70000000000 "$NOTES" \
  "Video from Wan 2.2 A14B on the Mac (MLX int8): a prompt, or a first frame (image_b64), 1-5 s at 16 fps, 1280x720 / 720x1280 / 832x480 / 480x832, speed lightning (4 steps) or full; Wan 2.2 LoRAs (adult ones only for +adult-loras); the AI label burned in. Opt-in (+video-wan); no fallback. docs/video-wan.md"
if [ -n "$I2V_ON" ] || [ -d "$I2V" ]; then h3_folders "$MODEL_ID" "$T2V" "$I2V" "$LIGHT"; else h3_folders "$MODEL_ID" "$T2V" "$LIGHT"; fi

if [ -n "$ADULT" ]; then
  echo "→ adult LoRAs for Wan 2.2 (pinned; docs/video-wan.md says why each passed): seen only by tenants with +adult-loras"
  grep -q '^CIVITAI_TOKEN=.' "$MUX_HOME/mux.env" 2>/dev/null || echo "  (no CIVITAI_TOKEN in $MUX_HOME/mux.env: the DR34ML4Y pair waits; owner: add CIVITAI_TOKEN=<your Civitai API key> there, restart mux, run again)"
  api POST "/loras/builtins?set=wan-adult" | js 'for (const x of j.data) console.log("  "+x.id+": "+x.status)'
  for _ in $(seq 1 120); do
    left=$(api GET /loras | js 'const a=j.data.filter(l=>/^wan-(general-nsfw|dr34ml4y)-/.test(l.id));console.log(a.filter(l=>l.status==="fetching").length)')
    [ "$left" = 0 ] && break; sleep 10
  done
  api GET /loras | js 'for (const l of j.data.filter(l=>/^wan-(general-nsfw|dr34ml4y)-/.test(l.id))) console.log("  "+l.id+": "+l.status+(l.error?" ("+l.error+")":"")+(l.status==="ready"?" "+l.family+", adult "+l.adult:""))'
fi

if [ -n "$RAILWAY" ]; then
  echo "→ Railway mux"
  # shellcheck disable=SC1091
  . "$MUX_HOME/railway.env"
  GW="${MUX_GATEWAY_URL:-https://mux-production-0b55.up.railway.app}"
  if ! feature "$GW"; then
    # Railway's mux is deployed with `railway up`, not from GitHub: upload a clean worktree of origin/main
    echo "  Railway's mux does not know video-wan yet: railway up of origin/main"
    git -C "$ROOT" fetch -q origin main
    WT=$(mktemp -d /tmp/mux-deploy.XXXXXX) && rmdir "$WT"
    git -C "$ROOT" worktree add --detach "$WT" origin/main >/dev/null
    (cd "$WT" && railway up --detach -p a5bf89be-0ec9-4d3d-afcc-40226c2a86f4 -e production -s mux) || { git -C "$ROOT" worktree remove --force "$WT"; echo "✗ railway up"; exit 1; }
    git -C "$ROOT" worktree remove --force "$WT"
    i=0; until feature "$GW" 2>/dev/null; do i=$((i + 10)); [ $i -lt 900 ] || { echo "✗ Railway's mux still lacks video-wan after 15 min"; exit 1; }; sleep 10; done
    echo "  ✓ Railway's mux knows video-wan"
  fi
  h3_railway "$MODEL_ID" "$ROUTE" "Video from Wan 2.2 A14B on the Mac (MLX int8): a prompt or a first frame, 1-5 s at 16 fps, up to 1280x720 / 720x1280, speed lightning or full; Wan 2.2 LoRAs (adult ones only for +adult-loras); the AI label burned in. Opt-in (+video-wan); no fallback. docs/video-wan.md"
  # Adult LoRAs: this Mac's gateway-railway must be opted in for the node to believe Railway's word for a caller
  T=$(api GET /tenants | js 'const t=j.find(t=>t.id==="gateway-railway");if(t&&!t.allowed.includes("+adult-loras"))console.log(JSON.stringify({allowed:[...t.allowed,"+adult-loras"]}))')
  if [ -n "$T" ]; then api PUT /tenants/gateway-railway "$T" >/dev/null; fi
  echo "  ADULT LORAS: this Mac's gateway-railway passes on Railway's adult-loras opt-in (each Railway tenant still needs its own)"
  for tenant in ${WAN_ADULT_TENANTS:-thread}; do
    T=$(gw GET /tenants | js 'const t=j.find(t=>t.id==="'"$tenant"'");if(!t){console.error("  (no tenant '"$tenant"' on Railway: skipped)");return}if(!t.allowed.includes("+adult-loras"))console.log(JSON.stringify({allowed:[...t.allowed,"+adult-loras"]}))')
    if [ -n "$T" ]; then gw PUT "/tenants/$tenant" "$T" >/dev/null; fi
    echo "  ADULT LORAS ON for Railway tenant $tenant (+adult-loras): it may use the adult Wan LoRAs; its consent and age checks stay its own"
  done
fi

if [ -n "$TEST" ]; then
  # wan_clip NAME BODY_FILE: one clip straight from the server, with its time and peak memory
  wan_clip() {
    name=$1 body=$2 out="$MUX_HOME/logs/$1.mp4"
    id=$(curl -sf -H "content-type: application/json" --data-binary "@$body" "http://127.0.0.1:$PORT/v1/videos/generations" | js 'console.log(j.id)')
    rm -f "$body" "$out"
    t0=$(date +%s)
    while :; do
      S=$(curl -sf "http://127.0.0.1:$PORT/v1/videos/$id" | js 'console.log(j.status+" "+Math.round(j.progress*100)+"%"+(j.error?" "+j.error.message:"")+(j.stats?" — "+Object.entries(j.stats).map(([k,v])=>k+" "+v).join(", "):"")+(j.label_burned?" (label burned)":""))')
      case "$S" in succeeded*) echo "  $name: $S"; break ;; failed*|cancelled*) echo "✗ $name: $S (see $MUX_HOME/logs/video-wan.log)"; exit 1 ;; esac
      [ $(( $(date +%s) - t0 )) -lt 7200 ] || { echo "✗ $name: not done after 2 hours ($S)"; exit 1; }
      printf '  %s: %s, %s s\n' "$name" "$S" "$(( $(date +%s) - t0 ))"; sleep 20
    done
    curl -sf -o "$out" "http://127.0.0.1:$PORT/v1/videos/$id/content"
    echo "  wrote $out in $(( $(date +%s) - t0 )) s — record it in docs/video-wan.md (Measured)"
  }
  echo "→ test clips straight from the server (2 s, 832x480, Lightning 4 steps; load ~60 GB for the job: minutes)"
  printf '%s' '{"model":"video-wan","prompt":"A red bicycle leaning on a brick wall in soft morning light, the camera slowly pans right","seconds":2,"size":"832x480","seed":7}' > "$MUX_HOME/logs/video-wan-t2v.req"
  wan_clip video-wan-test-t2v "$MUX_HOME/logs/video-wan-t2v.req"
  if [ -d "$I2V" ]; then
    h3_reference
    node -e 'const fs=require("fs");console.log(JSON.stringify({model:"video-wan",prompt:"The woman lifts the kettlebell to her chest and smiles, static camera, bright gym",seconds:2,size:"480x832",seed:7,image_b64:fs.readFileSync(process.argv[1]).toString("base64")}))' "$REF" > "$MUX_HOME/logs/video-wan-i2v.req"
    wan_clip video-wan-test-i2v "$MUX_HOME/logs/video-wan-i2v.req"
  fi
fi

if [ -z "$KEEP_IN" ]; then
  echo "→ the model to the cold-storage drive until a tenant asks for it (--keep-in keeps it here)"
  if drive_online && api POST "/storage/models/$MODEL_ID/out" '{}' >/dev/null; then echo "  going out: GET /api/admin/storage shows the move"; else echo "  (cold storage did not take it now: it moves it when idle)"; fi
fi
echo "✓ video-wan: $MODEL_ID on :$PORT — POST /v1/videos/generations with model video-wan (opt-in tenants only)"
