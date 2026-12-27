#!/bin/sh
# H3-Tiny 17B few-step on this Mac (fuyi25/MiniMax-H3-Tiny: MiniMax H3 Ref2VA pruned 33B → 17B, 8 of 50 blocks out and
# AdaLN low-rank, then MeanFlow few-step distilled; 6 steps) — model `minimax-h3-tiny-17b-fewstep`, route
# `video-h3-tiny`. Owner, 2026-12-27: "Also install on mux and expose in Thread". A clip with its own soundtrack from
# 1-9 reference pictures and a prompt in H3's format. Licence, why this variant, what was measured: docs/video-h3-tiny.md.
#
# H3-Tiny ships PyTorch/diffusers (CUDA) and ComfyUI files only. mux runs it with mere.run (the Swift/MLX engine of
# video-h3-base and -v3), as a package it puts together:
#   - the transformer: H3-Tiny-17B-FewStep-Ref2VA-v0.1 (bf16, 34 GB, every file's SHA-256 checked) converted by
#     deploy/h3/convert-h3-tiny.py to mere.run's tensor names, int8/group-64 (~18 GB), its AdaLN branch left out;
#   - an AdaLN table for its 6-step schedule computed from H3-Tiny's own weights, with each step's MeanFlow endpoint
#     (mere.run has no interval branch; the table carries it, and the transformer can only run from the table);
#   - the official H3 text encoder, tokenizer and VAEs, from Sawfwair's MLX int8 base package (not its transformer).
#   - mere.run with one patch (deploy/h3/mere-run.sh mere_patch): its config check accepts 42 blocks.
# server/video/h3_base_server.py on 127.0.0.1:8349 (launchd com.mux.video-h3-tiny), 6 steps, quality lane only.
# Opt-in (+video-h3-tiny). No fallback.
#   ./deploy/video-h3-tiny.sh             build mere.run (patched), download to the external drive (the base's parts and
#                                         H3-Tiny's source, deleted once converted), convert there, register,
#                                         a 22-frame 256x160 smoke, then a 5 s 1344x768 clip from a reference picture
#   ./deploy/video-h3-tiny.sh --no-test   without the smoke and the clip
#   ./deploy/video-h3-tiny.sh --railway   also on Railway: route video-h3-tiny, for the tenants in H3_TENANTS (thread)
#   TEST_SIZE=864x480                     the test clip's size (default 1344x768)
#   ./deploy/video-h3-tiny.sh --print-clip  print the last test clip (~/.mux/logs/video-h3-tiny-test.mp4) as base64
#                                         between CLIP-BEGIN / CLIP-END, to read it back through the job's log; nothing else
# mux-lane: gpu; --print-clip=light
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
. "$(dirname "$0")/h3/mere-run.sh"
PORT=8349
LABEL=com.mux.video-h3-tiny
MODEL_ID=minimax-h3-tiny-17b-fewstep
ROUTE=video-h3-tiny
STEPS=6
TINY_REPO=H3-Tiny/MiniMax-H3-Tiny-17B-FewStep-Ref2VA-v0.1
TINY_REV=83aa8091053aeed77de0b94fe1a6450d112de512
BASE_REPO=Sawfwair/MiniMax-H3-Ref2VA-MLX-8bit
BASE_REV=61dc387ef1a7166425cdacd63c2340598dcc364f
BASE_FILES="text_encoder.safetensors tokenizer.json tokenizer_config.json video_vae.safetensors audio_vae.safetensors config.json LICENSE NOTICE SHA256SUMS MODIFICATIONS.md"
PKG="$M/minimax-h3-tiny-17b-fewstep-mlx-8bit"
PKG_GB=55     # text encoder 28.2 + VAEs 5.8 + the converted transformer ~18 + table
SRC_NAME=h3-tiny-17b-fewstep-source   # the bf16 source, on the drive while it is converted, then deleted
PRINT_CLIP= TEST=1 RAILWAY=
while [ $# -gt 0 ]; do
  case "$1" in --print-clip) PRINT_CLIP=1 ;; --no-test) TEST= ;; --railway) RAILWAY=1 ;; *) echo "unknown flag $1"; exit 2 ;; esac
  shift
done
if [ -n "$PRINT_CLIP" ]; then
  clip="$MUX_HOME/logs/video-h3-tiny-test.mp4"
  [ -s "$clip" ] || { echo "✗ no test clip at $clip"; exit 1; }
  echo "  $clip: $(wc -c < "$clip" | tr -d ' ') bytes, sha256 $(shasum -a 256 "$clip" | cut -c1-64)"
  echo "CLIP-BEGIN video-h3-tiny-test.mp4"; base64 -i "$clip" | fold -w 120; echo "CLIP-END"
  exit 0
fi
command -v uv >/dev/null || { echo "uv is needed for the converter (brew install uv)"; exit 1; }

READY=
if [ -d "$PKG" ] && [ -f "$PKG/transformer.safetensors" ] && [ -f "$PKG/adaln_cache.safetensors" ]; then READY=1; fi
if [ -z "$READY" ] && drive_online && [ -f "$COLD/$(basename "$PKG")/transformer.safetensors" ] && [ -f "$COLD/$(basename "$PKG")/adaln_cache.safetensors" ]; then READY=1; fi
if [ -z "$READY" ]; then
  drive_online || { echo "✗ the external drive ($DRIVE) is not connected: every download goes to it"; exit 1; }
  HAVE=$(du -sg "$COLD/$(basename "$PKG")" 2>/dev/null | awk '{print $1}')
  SRC="$COLD/$SRC_NAME"
  SRC_HAVE=$(du -sg "$SRC" 2>/dev/null | awk '{print $1}')
  MORE=$((PKG_GB - ${HAVE:-0} + 35 - ${SRC_HAVE:-0}))   # the package, and H3-Tiny's 34.2 GB source while it is converted
  NEED=$((MORE + 30))   # 30 GB: cold storage's own reserve on the drive (coldDriveReserveGb)
  if [ "$(free_gb "$DRIVE")" -lt "$NEED" ]; then
    echo "✗ the external drive has $(free_gb "$DRIVE") GB free; H3-Tiny needs $MORE GB more there (the package, ~$PKG_GB GB, and its 34 GB source until it is converted) and cold storage keeps 30 GB free."
    echo "  Nothing was downloaded. Make room on the drive (docs/cold-storage.md; what leaves it for good is the owner's call), then run again."
    exit 1
  fi

  echo "→ the H3 base's text encoder, tokenizer and VAEs ($BASE_REPO @ ${BASE_REV%"${BASE_REV#????????}"}, 34 GB; not its transformer)"
  # shellcheck disable=SC2086
  h3_fetch "$BASE_REPO" "$BASE_REV" "$PKG" $(for f in $BASE_FILES; do printf -- '--include %s ' "$f"; done)
  P="$FETCHED"
  for f in $BASE_FILES; do [ -s "$P/$f" ] || { echo "✗ $f is missing from the download"; exit 1; }; done
  grep -E '  (text_encoder\.safetensors|tokenizer\.json|tokenizer_config\.json|video_vae\.safetensors|audio_vae\.safetensors)$' "$P/SHA256SUMS" > "$P/SHA256SUMS.base"
  [ "$(wc -l < "$P/SHA256SUMS.base" | tr -d ' ')" = 5 ] || { echo "✗ the base's SHA256SUMS does not list the five files"; exit 1; }
  h3_sha_check "$P" "$P/SHA256SUMS.base"
  mv "$P/MODIFICATIONS.md" "$P/MODIFICATIONS.base.md" 2>/dev/null || true

  if [ ! -f "$P/transformer.safetensors" ]; then
    echo "→ H3-Tiny's transformer ($TINY_REPO @ ${TINY_REV%"${TINY_REV#????????}"}, bf16, 34.2 GB), to the drive until it is converted"
    h3_fetch "$TINY_REPO" "$TINY_REV" "$M/$SRC_NAME"
    SRC="$FETCHED"
    # every LFS file's SHA-256 as the Hub reports it at that revision
    curl -sf "https://huggingface.co/api/models/$TINY_REPO/revision/$TINY_REV?blobs=true" \
      | js 'for (const f of j.siblings) if (f.lfs && f.lfs.sha256) console.log(f.lfs.sha256+"  "+f.rfilename)' > "$SRC/SHA256SUMS.mux"
    [ "$(wc -l < "$SRC/SHA256SUMS.mux" | tr -d ' ')" -ge 7 ] || { echo "✗ could not read the Hub's SHA-256 list for $TINY_REPO"; exit 1; }
    h3_sha_check "$SRC" "$SRC/SHA256SUMS.mux"

    echo "→ converting (deploy/h3/convert-h3-tiny.py: int8/g64 transformer and the 6-step AdaLN table; CPU, ~40 GB of memory)"
    AVAIL=$(vm_stat | awk '/page size of/ {p=$8} /Pages (free|inactive|purgeable|speculative)/ {gsub("\\.","",$NF); n+=$NF} END {printf "%d", n*p/1073741824}')
    [ "$AVAIL" -ge 30 ] || { echo "✗ the converter holds the 18 GB output and one bf16 matrix at a time; macOS can give $AVAIL GB now: let other models go and run again"; exit 1; }
    T0=$(date +%s)
    rm -f "$P/transformer.safetensors.partial" "$P/adaln_cache.safetensors.partial"
    uv run --script "$ROOT/deploy/h3/convert-h3-tiny.py" --source "$SRC" --output "$SRC/transformer.safetensors" \
      --cache "$SRC/adaln_cache.safetensors" --steps "$STEPS" --source-name "$TINY_REPO@$TINY_REV" 2>&1 | tee "$MUX_HOME/logs/video-h3-tiny-convert.log"
    grep -q '^✓' "$MUX_HOME/logs/video-h3-tiny-convert.log" || { echo "✗ the conversion failed: see $MUX_HOME/logs/video-h3-tiny-convert.log"; exit 1; }
    echo "  converted in $(( $(date +%s) - T0 )) s"
    for f in adaln_cache.safetensors transformer.conversion.json transformer.safetensors; do mv "$SRC/$f" "$P/$f"; done
    cp "$SRC/README.md" "$P/README.h3-tiny.md"
    cp "$SRC/LICENSE-MiniMax-H3" "$P/LICENSE-MiniMax-H3.h3-tiny"
    cp "$SRC/NOTICE" "$P/NOTICE.h3-tiny"
    cp "$SRC/SHA256SUMS.mux" "$P/SHA256SUMS.h3-tiny-source"
    rm -rf "$SRC"   # the bf16 source: 34 GB, the Hub keeps it at the pinned revision
  fi
  # the base's config with H3-Tiny's 42 blocks
  node -e 'const fs=require("fs");const p=process.argv[1];const c=JSON.parse(fs.readFileSync(p));c.transformer.num_layers=42;fs.writeFileSync(p,JSON.stringify(c,null,2)+"\n")' "$P/config.json"
  cat > "$P/MODIFICATIONS.md" <<MOD
# Modifications to MiniMax H3 (H3-Tiny 17B few-step, as run by mux)

These files are MODIFIED versions of the MiniMax H3 Works, used under the MiniMax H3 Community License Agreement in
\`LICENSE\` and \`NOTICE\` (H3-Tiny's own copies: \`LICENSE-MiniMax-H3.h3-tiny\`, \`NOTICE.h3-tiny\`).

- \`transformer.safetensors\`: $TINY_REPO@$TINY_REV (Haoshuai Fu and Bin Chen's structured pruning of MiniMax H3
  Ref2VA, 33B → 17B, few-step distilled; README.h3-tiny.md), MODIFIED by mux on $(date -u +%Y-%m-%d) with
  deploy/h3/convert-h3-tiny.py (rummand/mux): renamed to mere.run's MiniMax H3 tensor names, q/k/v fused, the SwiGLU
  halves reordered, block matrices requantized to MLX affine int8/group-64, the AdaLN branch left out.
- \`adaln_cache.safetensors\`: computed by the same script from H3-Tiny's time embedders and low-rank AdaLN for its
  $STEPS-step schedule, with each step's MeanFlow endpoint. The receipt is transformer.conversion.json.
- \`config.json\`: the base package's, with num_layers 42.
- Every other model file is the unmodified base package $BASE_REPO@$BASE_REV (its MODIFICATIONS.base.md says what it
  changed from MiniMax's release).
MOD
  h3_folders "$MODEL_ID" "$PKG"
fi
echo "  package: $(du -sh "$PKG" 2>/dev/null | awk '{print $1}' || du -sh "$COLD/$(basename "$PKG")" | awk '{print $1}')"

echo "→ mere.run at ${MERE_REV%"${MERE_REV#????????}"} ($MERE_PATCH)"
mere_build
PYBIN="$MUX_HOME/singularity-venv/bin/python"
[ -x "$PYBIN" ] || { PYBIN=/opt/homebrew/bin/python3.11; "$PYBIN" -c 'import numpy, PIL' 2>/dev/null || { echo "✗ numpy and Pillow are needed: run deploy/video-h3.sh first"; exit 1; }; }
echo "→ tests (stand-in mere.run)"
"$PYBIN" "$ROOT/server/video/test_h3_base_server.py" 2>&1 | tail -1

echo "→ launchd agent $LABEL"
h3_agent "$LABEL" "$PORT" "$MUX_HOME/logs/video-h3-tiny.log" "$PYBIN" "$ROOT/server/video/h3_base_server.py" -- \
  MUX_SINGULARITY_PORT=$PORT MUX_SINGULARITY_MODEL=$MODEL_ID MUX_SINGULARITY_ROUTE=$ROUTE MUX_SINGULARITY_DIR="$PKG" \
  MUX_SINGULARITY_WHAT="H3-Tiny" MUX_SINGULARITY_DEPLOY=deploy/video-h3-tiny.sh MUX_SINGULARITY_LABEL=$LABEL \
  MUX_SINGULARITY_SIZES=1344x768,768x1344,864x480,480x864,512x320,320x512,256x160,160x256 MUX_SINGULARITY_DEFAULT_SIZE=864x480 \
  MUX_SINGULARITY_MIN_FREE_GB=40 MUX_SINGULARITY_TIMEOUT_S=7200 \
  MUX_MERE_RUN="$MERE" MUX_MERE_MODELS="$MERE_MODELS" MUX_H3_ACCELERATION=quality MUX_H3_ACCELERATIONS=quality MUX_H3_POINTS=$((STEPS + 1))

echo "→ model $MODEL_ID (opt-in), route $ROUTE, cold storage"
NOTES="H3-Tiny 17B few-step v0.1 (fuyi25/MiniMax-H3-Tiny: MiniMax H3 Ref2VA pruned 33B to 17B, MeanFlow few-step distilled; code Apache-2.0, weights MiniMax H3 Community License: keep LICENSE/NOTICE, outputs may not train other models, show MiniMax H3 in commercial products, territory excludes EU/UK/KR/US) via mere.run (Apache-2.0, patched for 42 blocks), converted by mux to int8 with a 6-step AdaLN table, beside the base package's text encoder and VAEs: a clip with its own soundtrack from 1-9 reference pictures and a prompt, 6 steps, up to 1344x768, 1-10 s. com.mux.video-h3-tiny, :$PORT. No AI mark unless asked (label). Opt-in: +$ROUTE. docs/video-h3-tiny.md"
h3_register "$MODEL_ID" "$PORT" "$ROUTE" "H3-Tiny 17B few-step (video-h3-tiny; opt-in)" 52000000000 "$NOTES" \
  "Reference video with sound from H3-Tiny (MiniMax H3 pruned to 17B, 6 steps, int8, mere.run): 1-9 reference pictures and a prompt in H3's format, 864x480 by default, up to 1344x768, 1-10 s; no AI mark unless asked (label). Opt-in (+video-h3-tiny); no fallback. docs/video-h3-tiny.md"
h3_folders "$MODEL_ID" "$PKG"

if [ -n "$RAILWAY" ]; then
  echo "→ Railway mux"
  h3_railway "$MODEL_ID" "$ROUTE" "Reference video with sound (H3-Tiny 17B few-step on the Mac, mere.run): 1-9 reference pictures, 864x480 by default, up to 1344x768, 1-10 s; no AI mark unless asked. Opt-in (+video-h3-tiny); no fallback. docs/video-h3-tiny.md"
fi

[ -n "$TEST" ] || { echo "✓ video-h3-tiny: $MODEL_ID on :$PORT (no test)"; exit 0; }
h3_in "$MODEL_ID" "$PKG"
REF="$MUX_HOME/logs/h3-tiny-reference.png"
if [ ! -f "$REF" ]; then
  echo "→ a reference picture of a fictional adult woman (FLUX.2 klein, :8312)"
  curl -sf -H "content-type: application/json" \
    -d '{"model":"flux2-klein-4b-q4","prompt":"A full-body photo of a fictional woman in her thirties with shoulder-length dark hair, wearing a cream linen dress and flat tan sandals, standing relaxed and facing the camera against a plain light grey wall, soft even daylight","size":"768x1024","seed":21}' \
    "http://127.0.0.1:8312/v1/images/generations" | node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>require("fs").writeFileSync(process.argv[1],Buffer.from(JSON.parse(s).data[0].b64_json,"base64")))' "$REF"
  [ -s "$REF" ] || { echo "✗ no reference picture"; exit 1; }
fi
echo "→ smoke: 22 frames at 256x160 straight from mere.run ($((STEPS + 1)) schedule points)"
T0=$(date +%s)
MERERUN_MODELS_DIR="$MERE_MODELS" HF_HUB_OFFLINE=1 "$MERE" video generate --model-root "$PKG" --reference "image:$REF" \
  --steps $((STEPS + 1)) --num-frames 22 --width 256 --height 160 --seed 7 --h3-acceleration quality \
  --output "$MUX_HOME/logs/video-h3-tiny-smoke.mp4" -- "<Picture 1> A woman in a cream linen dress walks slowly toward the camera." \
  2>"$MUX_HOME/logs/video-h3-tiny-smoke.log" >/dev/null \
  || { echo "✗ smoke failed: tail $MUX_HOME/logs/video-h3-tiny-smoke.log"; tail -8 "$MUX_HOME/logs/video-h3-tiny-smoke.log"; exit 1; }
grep -i "adaln\|cache" "$MUX_HOME/logs/video-h3-tiny-smoke.log" | tail -3 || true
echo "  smoke: $(( $(date +%s) - T0 )) s → $MUX_HOME/logs/video-h3-tiny-smoke.mp4"

H3_PAVILION_PROMPT='subject_definitions:
<Subject 1> is the woman in <Picture 1>, an adult in her thirties with shoulder-length dark hair, a cream linen dress and flat tan sandals.

summary:
[reference generation] At golden hour, <Subject 1> walks slowly through a modern glass pavilion, with no spoken dialogue.

retention_analysis:
<Subject 1> (appears in [Shot 1]): fully_preserved - her face, hair, cream linen dress and sandals from <Picture 1> are retained.

detailed_description:
The target video uses a realistic, cinematic style with warm natural light.
[Shot 1] A medium-wide tracking shot follows <Subject 1> as she walks at an easy pace along the polished concrete floor of a modern glass pavilion. Low golden sunlight pours through the tall glass walls and throws long shadows across the floor; trees outside the glass glow in the evening light. She looks ahead, then glances out through the glass as she passes.

overall_soundscape:
Her soft footsteps on concrete, a light breeze against the glass, distant birdsong outside.

non_diegetic_music:
No background music.'
SIZE=${TEST_SIZE:-1344x768}
echo "→ one 5 s clip at $SIZE from the reference picture, through the server"
h3_clip_tiny() {
  out="$MUX_HOME/logs/video-h3-tiny-test.mp4"; body="$MUX_HOME/logs/video-h3-tiny-test.json"; rm -f "$out"
  node -e 'const fs=require("fs");const [ref,b,size,prompt]=process.argv.slice(1);fs.writeFileSync(b,JSON.stringify({model:"video-h3-tiny",prompt,seconds:5,size,seed:7,label:{},reference_images_b64:[fs.readFileSync(ref).toString("base64")]}))' \
    "$REF" "$body" "$SIZE" "$H3_PAVILION_PROMPT"
  id=$(curl -sf -H "content-type: application/json" --data-binary "@$body" "http://127.0.0.1:$PORT/v1/videos/generations" | js 'console.log(j.id)')
  rm -f "$body"; t0=$(date +%s)
  while :; do
    S=$(curl -sf "http://127.0.0.1:$PORT/v1/videos/$id" | js 'console.log(j.status+" "+Math.round(j.progress*100)+"%"+(j.error?" "+j.error.message:"")+(j.stats?" — "+Object.entries(j.stats).map(([k,v])=>k+" "+v).join(", "):""))')
    case "$S" in succeeded*) echo "  $S"; break ;; failed*|cancelled*) echo "✗ $S"; exit 1 ;; esac
    [ $(( $(date +%s) - t0 )) -lt 7200 ] || { echo "✗ not done after 2 hours ($S)"; exit 1; }
    printf '  %s, %s s\n' "$S" "$(( $(date +%s) - t0 ))"; sleep 30
  done
  curl -sf -o "$out" "http://127.0.0.1:$PORT/v1/videos/$id/content"
  echo "  wrote $out in $(( $(date +%s) - t0 )) s: $(ffprobe -v error -show_entries stream=codec_type,width,height,nb_frames -of csv=p=0 "$out" | tr '\n' ' ')"
}
h3_clip_tiny
echo "  record the times and peaks in docs/video-h3-tiny.md (Measured)"
echo "✓ video-h3-tiny: $MODEL_ID on :$PORT — POST /v1/videos/generations with model video-h3-tiny (opt-in tenants only)"
