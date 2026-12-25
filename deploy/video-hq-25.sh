#!/bin/sh
# LTX-2.5 22B (Lightricks), int8, in MLX through dgrauet/ltx-2-mlx v0.19.1 — model `ltx-2.5-22b`, route `video-hq-25`.
# Owner, 2026-12-25: "Download latest LTX ... for Mac". The same server as video-hq (server/video/hq_server.py) as a
# second launchd agent, with MUX_HQ_LTX=2.5: image to video from a first frame, portrait and landscape up to 1088x1920 /
# 1920x1088, and Lightricks' Layout-To-Render IC-LoRA (a grey 3D viewport clip + a look → the finished shot). The AI label
# is burned into every frame (it cannot be turned off). Why a second agent, the licence, what to measure: docs/video-hq-25.md.
# video-hq (LTX-2.3, :8330) is not touched: its own checkout (v0.18.0), venv, pack and route stay as they are.
# 127.0.0.1:8340 (launchd com.mux.video-hq-25). Opt-in: a tenant needs "+video-hq-25". No fallback route.
#
# The LTX-2.5 repos on Hugging Face are gated (Lightricks' "Agree and Access", which shares the account's contact
# details): this script checks first that the Mac's token can read them and stops with the URL to accept if not.
#   ./deploy/video-hq-25.sh                  gate check; ltx-2-mlx v0.19.1 in its own venv; room on the internal disk
#                                            (cold storage); the pack's distilled parts (45 GB) and Layout-To-Render
#                                            (1.3 GB), every file checked against the official SHA-256 / git blob ids;
#                                            the agent; model, route and cold-storage folders; a 2 s 768x1344 portrait
#                                            test clip; then the model's folders go out to the external drive until used
#   ./deploy/video-hq-25.sh --no-test        the same without the clip (the folders stay internal)
#   ./deploy/video-hq-25.sh --keep-internal  do not send the folders out after the clip
#   ./deploy/video-hq-25.sh --railway        also on Railway's mux: route video-hq-25 → mac-studio/ltx-2.5-22b, for the
#                                            tenants in H3_TENANTS (default: thread)
#   ./deploy/video-hq-25.sh --mirror REPO@REV  only when the gate is not accepted: take the pack from a named community
#                                            re-upload instead. It is UNOFFICIAL; every file must be byte-identical to
#                                            dgrauet/ltx-2.5-mlx-q8 at the pin, or the run stops. Byte-identical copies
#                                            seen on 2026-12-25: reverie-studio/ltx-2.5-mlx-q8-distilled@c68a2eba7556c60b605962f374debe43e88fb4e9
#                                            and eslidiingz/ltx-2.5-mlx-q8@0e4743a6eef811ddbfcb51421c6b40a9e93ebd10.
#                                            Layout-To-Render has no mirror: without the gate there is no layout control.
# Keys and tokens are never printed.
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
PORT=8340
LABEL=com.mux.video-hq-25
MODEL_ID=ltx-2.5-22b
ROUTE=video-hq-25
CODE="$MUX_HOME/src/ltx-2-mlx-0.19.1"
VENV="$MUX_HOME/video-hq-25-venv"
# Pinned: the port's release and every weight repo's revision (docs/video-hq-25.md). Change them together, then test.
LTX_MLX_REPO=https://github.com/dgrauet/ltx-2-mlx.git
LTX_MLX_REV=2676343f811b02f42ccfc8cd15114af5e1cfe972   # v0.19.1 (2026-12-24)
PACK_REPO=dgrauet/ltx-2.5-mlx-q8
PACK_REV=746ca9aacb697d2c739f544d68b584214dedcc75
PACK="$M/ltx-2.5-mlx-q8"
L2R_REPO=Lightricks/LTX-2.5-22b-IC-LoRA-Layout-To-Render
L2R_REV=892901ee494ccc0b19b0928c68c12c230fa3a06b
L2R_DIR="$M/ltx-2.5-ic-lora-layout-to-render"
L2R_FILE=ltx-2.5-22b-ic-lora-layout-to-render-1.0.safetensors
L2R_SHA=77567d81d71b4df558d622dffc0ec218ba1e22c69b2932f6fa12f34772697eae
TEST=1 RAILWAY= KEEP= MIRROR=
while [ $# -gt 0 ]; do
  case "$1" in
    --no-test) TEST= ;;
    --railway) RAILWAY=1 ;;
    --keep-internal) KEEP=1 ;;
    --mirror) [ $# -ge 2 ] || { echo "--mirror needs REPO@REV"; exit 2; }; MIRROR=$2; shift ;;
    *) echo "unknown flag $1"; exit 2 ;;
  esac
  shift
done
if [ -n "$MIRROR" ]; then
  printf '%s' "$MIRROR" | grep -Eq '^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+@[0-9a-f]{40}$' || { echo "--mirror wants OWNER/REPO@<40-hex commit>"; exit 2; }
fi
command -v uv >/dev/null || { echo "uv is needed (brew install uv)"; exit 1; }
command -v git >/dev/null || { echo "git is needed"; exit 1; }

# The pack's distilled parts, as ltx-2-mlx's `generate --distilled` and `ic-lora` read them (not transformer-dev, the
# distilled LoRA or the temporal upscaler: 75 GB → 45 GB). "sha256 <hex>" for LFS files, "git <blob id>" for small ones;
# both from the Hub's API at PACK_REV, so a mirror is checked byte for byte against the official pack.
PINS="sha256 451105f92aab7f6809a02e8cfc4959279e2ecbf64c8162c68f23012bd33add2c transformer-distilled.safetensors
sha256 1becd18288424a5aa9d66c5e182092dde40277bcf2db38a1c64b150b85d76016 text_encoder.safetensors
sha256 dd1273769b8b7ada9edd3887999c8384d2357f91cce21ad4ac09f5816b2d70d5 connector.safetensors
sha256 9a2c5fc6b8cd6349188d0d8295223f9ed70ea1362ed3f94e9dab10d991db9268 vae_decoder_av.safetensors
sha256 c81bc87c8739fbcafb8c33c66b8351ef5232f3a66ea347914f85619d67b206b5 vae_decoder_conv.safetensors
sha256 5d627fb2c2e6e958fe5bf4b36ca05ea6a54d9db469f8f2b228925c895cdbcd96 vae_encoder_av.safetensors
sha256 5e1be85f6d31ec059853077101ff673fd6c37f3057194432a8b6f1117e2795fd vae_encoder_conv.safetensors
sha256 a6306165ccd89cc55833d88cf0b8713b1a80e968bbe87fa28ac5d458403dc240 spatial_upscaler_x2_v1_0.safetensors
sha256 847a62b7b20691a55fe9c097f5d745eb4bbcc1f68bdeeb570140dfeec5175624 audio_vae.safetensors
sha256 da8635f84dc97d35aad860810ca86a2fad8e5f4df8073fff23a4d5d5043ea506 vocoder.safetensors
sha256 9b2d78ade8aced87586523c795b8b76c6241516b8ea7bf969b6fa5818f0e1604 duration_head.safetensors
sha256 cc8d3a0ce36466ccc1278bf987df5f71db1719b9ca6b4118264f45cb627bfe0f tokenizer.json
git aa1e32a736bb14f4da11fadca8ad4507a2764edb LICENSE
git e61bbfe9a31db79ea1e4e557b046f895ad7899d0 chat_template.jinja
git 62f78f1aba7b1d3bdf47c8bc1557cd6bafdedae8 embedded_config.json
git 2528bb46703f6abf6489b1bd15e6a724ab4525d7 generation_config.json
git b889adcd78015bf5a0139438c5fb0b7067529a61 processor_config.json
git 0e3a6b1e04c40e3668acb87fd98ea6e3bdf9c713 quantize_config.json
git b36a7304dd0e3cbc4afc3bad766ab5a897759238 spatial_upscaler_x2_v1_0_config.json
git b6cf9f7b0aa7b728196d37806e731c680b821643 split_model.json
git c6148a703195fd3dec6646b6c7db738d8d18295a text_encoder_config.json
git df4afd629c3e51c2a7ef4e72b967a3f17acbffe1 tokenizer_config.json"
PACK_GB=45

# gate REPO REV FILE: 0 the token reads it; 3 the repo is gated for this token; 1 anything else (network, typo)
gate() {
  d=$(mktemp -d "${TMPDIR:-/tmp}/mux-gate.XXXXXX")
  if out=$(hf download "$1" "$3" --revision "$2" --local-dir "$d" 2>&1); then rm -rf "$d"; return 0; fi
  rm -rf "$d"
  printf '%s' "$out" | grep -Eqi 'gated|restricted|401|403|awaiting|not in the authorized list|access to model' && return 3
  echo "  ($1: $(printf '%s' "$out" | tail -1 | cut -c1-200))"
  return 1
}

echo "→ gate check: can this Mac's Hugging Face token read the LTX-2.5 repos?"
SRC_REPO=$PACK_REPO SRC_REV=$PACK_REV
set +e; gate "$PACK_REPO" "$PACK_REV" quantize_config.json; G=$?; set -e
if [ $G = 0 ]; then
  echo "  ✓ $PACK_REPO: open to this token (official source)"
  [ -z "$MIRROR" ] || echo "  (--mirror $MIRROR not used: the official repo is open)"
elif [ $G = 3 ] && [ -n "$MIRROR" ]; then
  SRC_REPO=${MIRROR%@*} SRC_REV=${MIRROR#*@}
  echo "  ⚠ UNOFFICIAL SOURCE: $SRC_REPO @ $SRC_REV, a community re-upload, not Lightricks' or dgrauet's repo (--mirror)."
  echo "    Every file is checked against the official pack ($PACK_REPO @ ${PACK_REV%"${PACK_REV#????????}"}); one that differs stops the run."
elif [ $G = 3 ]; then
  echo "✗ The LTX-2.5 weights are gated, and this Mac's token (the account \`hf auth whoami\` names) has not accepted them."
  echo "  Owner: open these with that account and click \"Agree and Access\" (it shares the account's contact details"
  echo "  with Lightricks, who may use them for marketing; opt out at dpo@ltx.io), then run this again:"
  echo "    https://huggingface.co/$PACK_REPO"
  echo "    https://huggingface.co/$L2R_REPO   (layout control; optional)"
  echo "  Or, without the gate, a byte-identical community copy (unofficial): $0 --mirror reverie-studio/ltx-2.5-mlx-q8-distilled@c68a2eba7556c60b605962f374debe43e88fb4e9"
  exit 3
else
  echo "✗ could not ask Hugging Face about $PACK_REPO (network, or \`hf auth login\` missing): see the line above"; exit 1
fi
set +e; gate "$L2R_REPO" "$L2R_REV" LTX-2.5_ICLoRA_Layout_To_Render_Two_Stage_Distilled.json; G=$?; set -e
if [ $G = 0 ]; then L2R=1; echo "  ✓ $L2R_REPO: open to this token"
else L2R=; echo "  ⚠ $L2R_REPO is not open to this token: no layout control (accept https://huggingface.co/$L2R_REPO and run again to add it)"; fi

echo "→ ltx-2-mlx at ${LTX_MLX_REV%"${LTX_MLX_REV#????????}"} (v0.19.1, MIT) in $CODE, its locked packages in $VENV"
[ -d "$CODE/.git" ] || git clone -q "$LTX_MLX_REPO" "$CODE"
if [ "$(git -C "$CODE" rev-parse HEAD)" != "$LTX_MLX_REV" ]; then git -C "$CODE" fetch -q origin; git -C "$CODE" checkout -q "$LTX_MLX_REV"; fi
(cd "$CODE" && UV_PROJECT_ENVIRONMENT="$VENV" uv sync --frozen --python 3.12 -q)
"$VENV/bin/python" -c "import mlx.core as mx, ltx_pipelines_mlx, numpy, PIL; print('  mlx', mx.__version__)"

echo "→ weights (pinned): $SRC_REPO (distilled parts, $PACK_GB GB)${L2R:+ and $L2R_REPO (1.3 GB)}"
if api GET /storage | js 'process.exit(j.folders.some(f=>f.models.includes("'"$MODEL_ID"'")&&f.state==="external")?0:1)' 2>/dev/null; then
  echo "  the model is on the external drive: bringing it in"
  api POST "/storage/models/$MODEL_ID/in" '{}' >/dev/null
  T0=$(date +%s); until [ -f "$PACK/transformer-distilled.safetensors" ] && ! api GET /storage | js 'process.exit(j.moving.length?0:1)'; do
    [ $(( $(date +%s) - T0 )) -lt 3600 ] || { echo "✗ not in after an hour"; exit 1; }; sleep 15; done
fi
HAVE_GB=$(du -sg "$PACK" "$L2R_DIR" 2>/dev/null | awk '{ s += $1 } END { print s + 0 }')
NEED=$((PACK_GB + 2 - HAVE_GB)); [ $NEED -gt 0 ] || NEED=0
h3_room $((NEED + 25))   # 25 GB kept free beside it (mux's diskReserveGb)
FILES=$(printf '%s\n' "$PINS" | awk '{ print $3 }' | tr '\n' ' ')
# shellcheck disable=SC2086
h3_hf_fetch "$SRC_REPO" "$SRC_REV" "$PACK" $FILES
printf '%s\n' "$PINS" | awk '$1 == "sha256" { print $2 "  " $3 }' > "$MUX_HOME/logs/ltx-2.5-pack.sha256"
h3_sha_check "$PACK" "$MUX_HOME/logs/ltx-2.5-pack.sha256"
printf '%s\n' "$PINS" | awk '$1 == "git"' | while read -r _ id f; do
  [ "$(git hash-object "$PACK/$f")" = "$id" ] || { echo "✗ $f is not the official file (git blob id): delete $PACK and run again"; exit 1; }
done
[ "$SRC_REPO" = "$PACK_REPO" ] || echo "$SRC_REPO@$SRC_REV (unofficial re-upload, byte-identical to $PACK_REPO@$PACK_REV)" > "$PACK/SOURCE-MIRROR.txt"
echo "  ✓ the pack is $PACK_REPO @ ${PACK_REV%"${PACK_REV#????????}"}, file for file (LTX-2.x Community License in $PACK/LICENSE)"
"$VENV/bin/python" -c "from ltx_pipelines_mlx.utils.generation import is_ltx25_pack as f; import sys; sys.exit(0 if f('$PACK') else 1)" \
  || { echo "✗ ltx-2-mlx does not read $PACK as an LTX-2.5 pack"; exit 1; }
if [ -n "$L2R" ]; then
  h3_hf_fetch "$L2R_REPO" "$L2R_REV" "$L2R_DIR" "$L2R_FILE" README.md
  echo "$L2R_SHA  $L2R_FILE" > "$MUX_HOME/logs/ltx-2.5-l2r.sha256"
  h3_sha_check "$L2R_DIR" "$MUX_HOME/logs/ltx-2.5-l2r.sha256"
fi
echo "  $(du -sh "$PACK" | awk '{print $1}') pack${L2R:+, $(du -sh "$L2R_DIR" | awk '{print $1}') Layout-To-Render} on disk"

echo "→ tests (stand-in ltx-2-mlx, no weights)"
"$VENV/bin/python" "$ROOT/server/video/test_hq_server.py" 2>/dev/null | tail -1

echo "→ launchd agent $LABEL"
# 32 GB free to start: 2.5's text encoder (Gemma 4 12B int8, 16 GB) loads first, and 1080p clips run up to ~53 GB
# without --low-ram upstream (docs/video-hq-25.md); --low-ram is on (MUX_HQ_LOW_RAM defaults to 1)
h3_agent "$LABEL" "$PORT" "$MUX_HOME/logs/video-hq-25.log" "$VENV/bin/python" "$ROOT/server/video/hq_server.py" -- \
  MUX_HQ_PORT=$PORT MUX_HQ_MODEL=$MODEL_ID MUX_HQ_ROUTE=$ROUTE MUX_HQ_LTX=2.5 MUX_HQ_PACK="$PACK" \
  MUX_HQ_CONTROL_LORA="$L2R_DIR/$L2R_FILE" MUX_HQ_CLI="$VENV/bin/ltx-2-mlx" MUX_HQ_MIN_FREE_GB=32

echo "→ model $MODEL_ID (opt-in), route $ROUTE, cold storage"
NOTES="LTX-2.5 22B distilled int8 (Lightricks; LTX-2.x Community License 2026-08-11: free below USD 10M revenue, Attachment A and Lightricks' Acceptable Use Policy apply, keep AI disclosures) via dgrauet/ltx-2-mlx v0.19.1 (MIT) in MLX: text or first frame to video, 768x448 to 1344x768 and portrait, 1920x1088 / 1088x1920 up to 5 s, 1-10 s, 12-30 fps; layout control (Layout-To-Render IC-LoRA). One ltx-2-mlx process per job (com.mux.video-hq-25, :$PORT); 32 GB free to start. The AI label is always burned in. Opt-in: +$ROUTE. docs/video-hq-25.md"
h3_register "$MODEL_ID" "$PORT" "$ROUTE" "LTX-2.5 22B (video-hq-25; opt-in)" 47000000000 "$NOTES" \
  "High-quality video (LTX-2.5 22B in MLX): a prompt and a first frame, up to 1920x1088 or 1088x1920 portrait, or a grey 3D layout clip with a look (control.type layout); the AI label burned in. Opt-in (+video-hq-25); no fallback. docs/video-hq-25.md"
if [ -n "$L2R" ]; then h3_folders "$MODEL_ID" "$PACK" "$L2R_DIR"; else h3_folders "$MODEL_ID" "$PACK"; fi

if [ -n "$RAILWAY" ]; then
  echo "→ Railway mux"
  h3_railway "$MODEL_ID" "$ROUTE" "High-quality video (LTX-2.5 22B on the Mac, MLX): a prompt and a first frame, up to 1920x1088 / 1088x1920 portrait, or a 3D layout clip with a look (control.type layout); the AI label burned in. Opt-in (+video-hq-25); no fallback. docs/video-hq-25.md"
fi

[ -n "$TEST" ] || { echo "✓ video-hq-25: $MODEL_ID on :$PORT (no test clip; its folders stay on the internal disk)"; exit 0; }
echo "→ a 2 s portrait test clip, straight from the server (768x1344, 24 fps; loads the model for the job: minutes)"
OUT="$MUX_HOME/logs/video-hq-25-test-portrait.mp4"
rm -f "$OUT"
ID=$(curl -sf -H "content-type: application/json" \
  -d '{"model":"video-hq-25","prompt":"A woman in a long cream coat walks toward the camera along a quiet tree-lined street in soft morning light, leaves moving in the wind, the camera slowly tracks back","seconds":2,"size":"768x1344","seed":7}' \
  "http://127.0.0.1:$PORT/v1/videos/generations" | js 'console.log(j.id)')
T0=$(date +%s)
while :; do
  S=$(curl -sf "http://127.0.0.1:$PORT/v1/videos/$ID" | js 'console.log(j.status+" "+Math.round(j.progress*100)+"%"+(j.error?" "+j.error.message:"")+(j.stats?" "+j.stats.seconds+" s, peak "+j.stats.peak_gb+" GB":"")+(j.label_burned?" (label burned)":""))')
  case "$S" in
    succeeded*) echo "  $S"; break ;;
    failed*|cancelled*) echo "✗ test clip: $S (see $MUX_HOME/logs/video-hq-25.log)"; exit 1 ;;
  esac
  [ $(( $(date +%s) - T0 )) -lt 3600 ] || { echo "✗ test clip: not done after an hour ($S)"; exit 1; }
  printf '  %s, %s s\n' "$S" "$(( $(date +%s) - T0 ))"
  sleep 15
done
curl -sf -o "$OUT" "http://127.0.0.1:$PORT/v1/videos/$ID/content"
echo "  wrote $OUT ($(ffprobe -v error -select_streams v:0 -show_entries stream=width,height -of csv=p=0 "$OUT" | tr , x)) in $(( $(date +%s) - T0 )) s — record it in docs/video-hq-25.md"

if [ -n "$KEEP" ]; then
  echo "✓ video-hq-25: $MODEL_ID on :$PORT (folders kept internal: --keep-internal)"; exit 0
fi
echo "→ to the external drive until it is used (cold storage brings it back on the first request: 503 model_moving_in meanwhile)"
if drive_online; then
  api POST "/storage/models/$MODEL_ID/out" '{}' >/dev/null || { echo "  (cold storage refused: it stays internal)"; exit 0; }
  T0=$(date +%s)
  until api GET /storage | js 'process.exit(j.folders.filter(f=>f.models.includes("'"$MODEL_ID"'")).every(f=>f.state==="external")?0:1)' 2>/dev/null; do
    [ $(( $(date +%s) - T0 )) -lt 3600 ] || { echo "  still moving after an hour: follow GET /api/admin/storage"; break; }; sleep 20
  done
  echo "  internal disk: $(free_gb "$M") GB free"
else
  echo "  the cold storage drive ($DRIVE) is not connected: the folders stay internal"
fi
echo "✓ video-hq-25: $MODEL_ID on :$PORT — POST /v1/videos/generations with model video-hq-25 (opt-in tenants only)"
