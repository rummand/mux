#!/bin/sh
# Qwen-Image-2.1 on this Mac (Qwen, 7.1B; text to image and edits from up to 10 references), as a third model of the
# image server, through mflux (MLX), pre-quantised to 8 bits. Licence: Qwen Research License Agreement — research and
# evaluation only (we are research; if Thread charges for something made with it, raise it with the owner first).
# Measurements, licence, what is proven: docs/qwen-image.md.
#   ./deploy/qwen-image.sh            fetch the pinned weights (18.5 GB, checked by SHA-256), check the licence, write the
#                                     NOTICE, then ./deploy/images.sh --q4 --keep (it adds the model qwen-image-2.1-q8
#                                     and the routes image-qwen and image-edit-qwen when the weights are there; it
#                                     restarts com.mux.images only while no image is being made), then one test image
#   ./deploy/qwen-image.sh --no-test  the same without the test image
#   ./deploy/qwen-image.sh --measure  after that, the numbers for docs/qwen-image.md against FLUX 3 Image Klein: a portrait,
#                                     a still life and a try-on edit at 1024x1024 and 1536x2048, each model in a fresh
#                                     process on a free port (the live server is not touched), into ~/.mux/logs/qwen-measure/.
#                                     The try-on needs synthetic inputs there first: person.png and garment-*.png
#   ./deploy/qwen-image.sh --railway  after that, the routes image-qwen and image-edit-qwen on Railway mux, allowed for thread;
#                                     callers go through POST /v1/images/jobs (6–8 min an image: past Railway's 5-minute cut)
# One model in memory at a time (klein, FLUX 3 or Qwen), the same 2 GB MLX cache cap and 10-minute idle let-go; a Qwen
# request while another image is being made is a 503 at once. Nothing loaded now is unloaded. Keys are never printed.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MUX_HOME="$HOME/.mux"
VENV="$MUX_HOME/images-venv"
PORT=8312
QWEN_ID=qwen-image-2.1-q8
# Osaurus's 8-bit mflux export: transformer and the Qwen3-VL text and vision encoder at MLX affine 8-bit (group 64), the
# VAE fp32; one bundle for text to image and editing (the vision tower is in it). Qwen publishes no MLX copy.
REPO=OsaurusAI/Qwen-Image-2.1-mflux-8bit
REV=34a97012f3a8a2e2709828267b87ac084c03bbd3
DIR="$MUX_HOME/models/qwen-image-2.1-mflux-q8"
# The licence: Qwen/Qwen-Image-2.1's LICENSE at d26bb61231c349cf6b7896fa83353113880e1ba3, read on 2026-12-17; the
# export carries the same file
LICENSE_SHA=8dc973f024ff95966bea25866efa443fd16776dcb1001e681e3d467ea572b28d
# SHA-256 of every weight file, from the Hub's LFS records at $REV
FILES="processor/tokenizer.json be75606093db2094d7cd20f3c2f385c212750648bd6ea4fb2bf507a6a4c55506
text_encoder/0.safetensors 132729fcd67a03928a6c1fae2da6d0b0f2cf4b18cf9a078a16f8d09fa208cfb3
text_encoder/1.safetensors cefd0c2f485e530a73b3ef5a206927f4bde7ab40b466981f9bed2c5b9ac5dd13
text_encoder/2.safetensors 40640c6a6ce1ad3ab111d090949428e4e8d86b155d161a45ba385c9fe9cfe34c
text_encoder/3.safetensors 690dcf0fadfc4a73c6601157b9ab2fd5c56de467c7c834bca1800907c501e1eb
text_encoder/4.safetensors 72210754c2dae6afaa14cf4881062e7c77ad562e323eb43edac73af1f5d43cd0
transformer/0.safetensors b71279a1e83f00fba574c6ed660b6dfed97b30d8f5fdcd5f483216fe5f4ba526
transformer/1.safetensors f46311babbc5855f33ada07f39d9c0be9ef1ce23a6aacb5845f379a5c88b187a
transformer/2.safetensors 6c3afab198c1467422483f55671b6253f59bcac79a7ffb48f1e7b69076abac67
transformer/3.safetensors 92055cc263898600f3e4484bb9a5e997120fe6b548c15c33ea2050fb2d8a19b7
vae/0.safetensors bada17d056d9fd1e202cc911a5a5bb59fb13cc39e2dc1cf5c32bae6e878132cb"
TEST=1 MEASURE= RAILWAY=
for a in "$@"; do case "$a" in --no-test) TEST= ;; --measure) MEASURE=1 ;; --railway) RAILWAY=1 ;; *) echo "unknown flag $a"; exit 2 ;; esac; done
[ "$(uname -s)" = Darwin ] && [ "$(uname -m)" = arm64 ] || { echo "Run this on the Mac (Apple Silicon)."; exit 2; }
. "$MUX_HOME/mux.env"
sha() { shasum -a 256 "$1" | awk '{ print $1 }'; }
js() { local c="$1"; shift; node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);$c})" -- "$@"; }

echo "→ mflux with Qwen-Image-2.1's edit pipeline in $VENV"
[ -x "$VENV/bin/python" ] || { echo "✗ no $VENV: run ./deploy/images.sh --q4 first"; exit 1; }
"$VENV/bin/python" -c "from mflux.models.qwen21.variants.edit.qwen_image_21_edit import QwenImage21Edit" \
  || { echo "✗ this mflux has no QwenImage21Edit (0.24.0 has it): ./deploy/images.sh installs the pinned version"; exit 1; }

echo "→ weights $REPO @ ${REV%"${REV#???????}"} into $DIR"
if [ ! -f "$DIR/transformer/3.safetensors" ]; then
  FREE_GB=$(df -g "$MUX_HOME/models" | awk 'NR == 2 { print $4 }')
  [ "$FREE_GB" -ge 29 ] || { echo "✗ only $FREE_GB GB free: 18.5 GB to fetch and 10 GB to keep free"; exit 1; }
  "$VENV/bin/hf" download "$REPO" --revision "$REV" --local-dir "$DIR" --exclude "osaurus-x-banner.png"
fi
printf '%s\n' "$FILES" | while read -r f want; do
  [ -f "$DIR/$f" ] || { echo "✗ missing $DIR/$f"; exit 1; }
  [ "$(sha "$DIR/$f")" = "$want" ] || { echo "✗ $DIR/$f is not the pinned file (SHA-256 differs): delete $DIR and run again"; exit 1; }
done
echo "  SHA-256 of all 11 weight files match"

echo "→ licence beside the weights (Qwen Research License Agreement)"
[ -f "$DIR/LICENSE" ] && [ "$(sha "$DIR/LICENSE")" = "$LICENSE_SHA" ] \
  || { echo "✗ $DIR/LICENSE is not the licence that was read (SHA-256 differs or missing): read it again before serving"; exit 1; }
# §3(c): the attribution notice in a NOTICE file; §3(b): modified files say so (Osaurus re-saved and quantised them)
cat > "$DIR/NOTICE" <<'N'
Qwen is licensed under the Qwen RESEARCH LICENSE AGREEMENT, Copyright (c) 2026 Hangzhou Tongyi Laboratory Technology Co., Ltd. All Rights Reserved.

Modified files: the transformer, text_encoder and vae weights here were re-saved and quantised to 8 bits from
Qwen/Qwen-Image-2.1 by Osaurus with mflux (OsaurusAI/Qwen-Image-2.1-mflux-8bit); not an official Qwen release.
mux serves them unchanged, for research and evaluation only (LICENSE, §1(i) and §2).
N

echo "→ the image server with Qwen-Image-2.1: ./deploy/images.sh --q4 --keep"
sh "$ROOT/deploy/images.sh" --q4 --keep

if [ -n "$TEST" ]; then
  echo "→ a test image on image-qwen, straight from the image server (the first one loads the model)"
  S=$(date +%s)
  curl -sf -m 1800 -H "content-type: application/json" -d '{"model":"image-qwen","prompt":"A plain white ceramic mug on a wooden table, soft morning light, photograph","size":"512x512","seed":5,"steps":20}' \
    "http://127.0.0.1:$PORT/v1/images/generations" | js 'if(j.model!=="'$QWEN_ID'")throw new Error("answered by "+j.model);require("fs").writeFileSync(process.argv[1],Buffer.from(j.data[0].b64_json,"base64"))' "$MUX_HOME/logs/qwen-image-test.png"
  echo "  wrote $MUX_HOME/logs/qwen-image-test.png in $(( $(date +%s) - S )) s (load included)"
fi

if [ -n "$MEASURE" ]; then
  M="$MUX_HOME/logs/qwen-measure"
  echo "→ measure Qwen-Image-2.1 against FLUX 3 Image Klein into $M (each run a fresh process on a free port)"
  ls "$M"/person.png "$M"/garment-*.png >/dev/null 2>&1 || { echo "✗ put synthetic inputs in $M first: person.png and garment-*.png"; exit 1; }
  PORTRAIT="Editorial photograph, head-and-shoulders portrait of an invented adult fashion model, a woman in her late twenties with freckles, light brown hair tied back and grey-green eyes, wearing a charcoal wool turtleneck, against a warm grey seamless backdrop, soft window light from the left, 85mm lens at f/2.8, natural skin texture with visible pores, photorealistic."
  STILL="Product photograph of a still life on a travertine plinth: a ribbed amber glass perfume bottle with a brushed brass cap, a folded cream linen napkin and a sprig of dried eucalyptus, hard late-afternoon sunlight casting long shadows on a sand-coloured wall, 100mm macro lens, photorealistic."
  TRYON="${TRYON:-Full-length fashion photograph of the woman from image 1, the same face, eyes, hair and skin, standing in a bright studio. She wears the garments of the other images exactly as shown. Seamless warm grey backdrop, soft daylight, 50mm lens at f/5.6, natural skin texture, real fabric texture, photorealistic.}"
  for size in 1024x1024 1536x2048; do
    for m in image-qwen:qwen image-edit-hq:flux3; do
      route=${m%%:*}; tag=${m#*:}
      python3 "$ROOT/tools/image_measure.py" "$M" "portrait-$tag-$size" "$route" --size "$size" --prompt "$PORTRAIT"
      python3 "$ROOT/tools/image_measure.py" "$M" "still-$tag-$size" "$route" --size "$size" --prompt "$STILL"
      python3 "$ROOT/tools/image_measure.py" "$M" "tryon-$tag-$size" "$route" --size "$size" --prompt "$TRYON" "$M/person.png" "$M"/garment-*.png
    done
  done
  echo "  results in $M/results.jsonl; look at the pictures and write what you see in docs/qwen-image.md"
fi

if [ -n "$RAILWAY" ]; then
  echo "→ Railway mux: routes image-qwen and image-edit-qwen → mac-studio/$QWEN_ID, allowed for thread"
  . "$MUX_HOME/railway.env"
  GW="${MUX_GATEWAY_URL:-https://mux-production-0b55.up.railway.app}"
  gw() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_GATEWAY_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$GW/api/admin$2"; }
  # 6–8 minutes an image is past Railway's 5-minute request limit: callers use POST /v1/images/jobs, which Railway's mux
  # must have (its /health lists "image-jobs")
  curl -sf "$GW/health" | js 'process.exit((j.features||[]).includes("image-jobs")?0:1)' \
    || { echo "✗ Railway's mux has no image jobs yet: deploy main there first (docs/handover.md, How to ship a change)"; exit 1; }
  i=0; until gw GET /models | js 'process.exit(j.some(m=>m.id==="mac-studio/'$QWEN_ID'"&&m.enabled)?0:1)' 2>/dev/null; do i=$((i + 5)); [ $i -lt 180 ] || { echo "✗ the gateway has not synced mac-studio/$QWEN_ID"; exit 1; }; sleep 5; done
  gw PUT /routes/image-qwen '{"kind":"image","strategy":"priority","description":"Text to image with Qwen-Image-2.1 (research licence), 6–8 min: POST /v1/images/jobs (async)","candidates":["mac-studio/'$QWEN_ID'"]}' >/dev/null
  gw PUT /routes/image-edit-qwen '{"kind":"image","strategy":"priority","description":"Edits from up to 10 references with Qwen-Image-2.1 (research licence), 6–8 min: POST /v1/images/jobs with images (async)","candidates":["mac-studio/'$QWEN_ID'"]}' >/dev/null
  # Only a tenant restricted by plain entries needs the routes named: "+name" entries only add (tenants.ts mayUse), so a
  # plain name added beside thread's "+image-adult" would cut thread down to these two routes
  gw GET /tenants | js 'for (const t of j) if (t.id === "thread" && t.allowed.some((a) => !a.startsWith("+"))) { const add = ["image-qwen", "image-edit-qwen"].filter((r) => !t.allowed.includes(r)); if (add.length) console.log(JSON.stringify({ allowed: [...t.allowed, ...add] })) }' > "$MUX_HOME/logs/qwen-image-tenant.json"
  if [ -s "$MUX_HOME/logs/qwen-image-tenant.json" ]; then gw PUT /tenants/thread "$(cat "$MUX_HOME/logs/qwen-image-tenant.json")" >/dev/null && echo "  thread: image-qwen, image-edit-qwen added to its list"; else echo "  thread: no restricting list, the routes are open to it already"; fi
  rm -f "$MUX_HOME/logs/qwen-image-tenant.json"
  echo "  ✓ Railway mux: routes image-qwen, image-edit-qwen"
fi
echo "✓ Qwen-Image-2.1: $QWEN_ID on :$PORT — image-qwen / image-edit-qwen as async jobs (POST /v1/images/jobs), or /v1/images/generations and /edits on the Mac"
