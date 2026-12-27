#!/bin/sh
# LoRA training on this Mac (docs/lora-training.md) and Thread's consistency pipeline (docs/consistency.md).
#   ./deploy/lora-training.sh --setup    the trainer's venv (~/.mux/lora-training/venv: mflux 0.24.0, insightface,
#                                        onnxruntime, opencv) and InsightFace buffalo_l on the external drive (linked in),
#                                        then a check that the base weights and the face models load. No restart.
#   ./deploy/lora-training.sh --access   the routes Thread needs: on this Mac, gateway-railway may use lora-training and the
#                                        image-edit routes; on Railway, thread too (only where a list restricts; adult
#                                        LoRAs stay off). Prints both lists.
#   ./deploy/lora-training.sh --elin     Elin's LoRA end to end through this Mac's mux, as gateway-railway speaking for
#                                        thread (a one-day key, revoked at the end): the training set from her reference
#                                        (image-edit), face scores, the pick, POST /v1/loras/trainings; returns once it is
#                                        queued (--follow, then --prove). ELIN_BAR (default 0.45), ELIN_STEPS.
#   ./deploy/lora-training.sh --train    the training from the last --elin's picked set (POST /v1/loras/trainings as thread); returns at once
#   ./deploy/lora-training.sh --follow   the last training's status and its new samples (base64), once
#   ./deploy/lora-training.sh --prove    the proof shots with Elin's LoRA (LORA=<id>, else the last training's; LORA=none for), scored,
#                                        image-edit alone), PROVE_FACE_REF=1 adds her face crop to plate shots; the pictures printed back as base64 between PROOF-BEGIN/END.
# --elin and --prove only call this Mac's mux over HTTP (as a tenant would) and score faces on the CPU: they change no
# tree and restart nothing. The training itself runs inside mux, one at a time, holding the gpu lane.
# mux-lane: gpu; --setup=download, --access=light, --elin=light, --train=light, --follow=light, --prove=light
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MUX_HOME="$HOME/.mux"
TH="$MUX_HOME/lora-training"
VENV="$TH/venv"
MODE=
case "${1:-}" in --setup|--access|--elin|--train|--follow|--prove) MODE="${1#--}"; [ $# -eq 1 ] || { echo "$1 takes no arguments"; exit 2; } ;;
  *) echo "say --setup, --access, --elin, --train, --follow or --prove"; exit 2 ;; esac
[ "$(uname -s)" = Darwin ] && [ "$(uname -m)" = arm64 ] || { echo "Run this on the Mac (Apple Silicon)."; exit 2; }
. "$ROOT/deploy/h3/lib.sh"
h3_setup
LOCAL="http://127.0.0.1:${MUX_PORT:-7070}"
js() { local c="$1"; shift; node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);$c})" -- "$@"; }
mkdir -p "$TH"

BUFFALO_URL=https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip
BUFFALO_SHA=80ffe37d8a5940d59a7384c201a2a38d4741f2f3c51eef46ebb28218a7b0ca2f
FACES_COLD="$COLD/lora-training-insightface"

if [ "$MODE" = setup ]; then
  echo "→ the trainer's venv: mflux 0.24.0 (MIT), insightface (MIT code), onnxruntime (MIT), opencv-headless (Apache-2.0)"
  PY="$(command -v python3.12 || command -v python3.11 || true)"
  [ -n "$PY" ] || { echo "✗ python 3.11 or 3.12 is needed (brew install python@3.12)"; exit 1; }
  [ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
  PINS="mflux==0.24.0 insightface==0.7.3 onnxruntime opencv-python-headless pillow"
  if [ "$(cat "$VENV/.mux-pins" 2>/dev/null || true)" != "$PINS" ]; then
    "$VENV/bin/pip" install -q --upgrade pip 2>&1 | grep -v notice || true
    "$VENV/bin/pip" install -q $PINS 2>&1 | grep -v notice || true
    echo "$PINS" > "$VENV/.mux-pins"
  fi
  "$VENV/bin/python" -c "import mflux, insightface, onnxruntime, PIL; from mflux.models.common.training.runner import TrainingRunner; print('  mflux', mflux.__version__ if hasattr(mflux,'__version__') else '0.24.0', '| insightface', insightface.__version__, '| onnxruntime', onnxruntime.__version__)"

  echo "→ InsightFace buffalo_l (models: non-commercial research only, allowed under the owner's rule) on the drive"
  drive_online || { echo "✗ the external drive is not connected"; exit 1; }
  # lipsync's copy is the same pinned zip: reuse it rather than spend the drive's room twice
  [ -f "$COLD/lipsync-insightface/models/buffalo_l/genderage.onnx" ] && [ ! -e "$FACES_COLD" ] && FACES_COLD="$COLD/lipsync-insightface"
  if [ ! -f "$FACES_COLD/models/buffalo_l/genderage.onnx" ]; then
    mkdir -p "$FACES_COLD/models/buffalo_l"
    curl -sfL -m 900 -o "$FACES_COLD/buffalo_l.zip" "$BUFFALO_URL"
    [ "$(shasum -a 256 "$FACES_COLD/buffalo_l.zip" | awk '{print $1}')" = "$BUFFALO_SHA" ] || { echo "✗ buffalo_l.zip is not the pinned file"; rm -f "$FACES_COLD/buffalo_l.zip"; exit 1; }
    (cd "$FACES_COLD/models/buffalo_l" && unzip -qo "$FACES_COLD/buffalo_l.zip") && rm -f "$FACES_COLD/buffalo_l.zip"
  fi
  [ -e "$TH/insightface" ] || ln -s "$FACES_COLD" "$TH/insightface"
  ls "$TH/insightface/models/buffalo_l" | tr '\n' ' ' | sed 's/^/  /'; echo

  echo "→ the base: FLUX.2 klein 4B q4 (the image server's own copy)"
  KLEIN="$MUX_HOME/models/flux2-klein-4b-mflux-q4"
  [ -d "$KLEIN" ] || [ -L "$KLEIN" ] || { echo "✗ $KLEIN is missing: ./deploy/images.sh --q4"; exit 1; }
  echo "  $KLEIN ($(du -sh "$KLEIN/" 2>/dev/null | awk '{print $1}'))"
  echo "→ the face check loads (CPU)"
  "$VENV/bin/python" -c "
import sys; sys.path.insert(0, '$ROOT/server/identity'); import face_score
app = face_score.load_app('$TH/insightface'); print('  buffalo_l loaded:', ', '.join(sorted(app.models.keys())))"
  echo "✓ LoRA training is set up: POST /v1/loras/trainings on this Mac (docs/lora-training.md)"
  exit 0
fi

if [ "$MODE" = access ]; then
  echo "→ this Mac: gateway-railway"
  api GET /tenants | js 'for (const t of j) if (t.id === "gateway-railway") { const plain = t.allowed.filter(x => !x.startsWith("+")); console.log("  allowed now: " + (t.allowed.length ? t.allowed.join(", ") : "(no list: every route that is not opt-in)")); if (plain.length) { const add = ["lora-training","image-edit","image-edit-hq","image-edit-qwen"].filter(r => !t.allowed.includes(r)); if (add.length) require("fs").writeFileSync(process.argv[1], JSON.stringify({ allowed: [...t.allowed, ...add] })) } }' "$TH/gw-tenant.json"
  if [ -s "$TH/gw-tenant.json" ]; then api PUT /tenants/gateway-railway "$(cat "$TH/gw-tenant.json")" >/dev/null && echo "  gateway-railway: added $(js 'console.log(j.allowed.join(", "))' < "$TH/gw-tenant.json")"; rm -f "$TH/gw-tenant.json"; else echo "  gateway-railway: nothing to add"; fi
  . "$MUX_HOME/railway.env"
  GW="${MUX_GATEWAY_URL:-https://mux-production-0b55.up.railway.app}"
  gw() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_GATEWAY_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$GW/api/admin$2"; }
  echo "→ Railway: thread"
  gw GET /tenants | js 'for (const t of j) if (t.id === "thread") { const plain = t.allowed.filter(x => !x.startsWith("+")); console.log("  allowed now: " + (t.allowed.length ? t.allowed.join(", ") : "(none)") + (plain.length ? "" : " — no restricting list: every route that is not opt-in, lora-training and the image-edit routes included")); console.log("  adult LoRAs: " + (t.allowed.includes("+adult-loras") ? "ON (remove it)" : "off")); if (plain.length) { const add = ["lora-training","image-edit","image-edit-hq","image-edit-qwen"].filter(r => !t.allowed.includes(r)); if (add.length) require("fs").writeFileSync(process.argv[1], JSON.stringify({ allowed: [...t.allowed, ...add] })) } }' "$TH/thread-tenant.json"
  if [ -s "$TH/thread-tenant.json" ]; then gw PUT /tenants/thread "$(cat "$TH/thread-tenant.json")" >/dev/null && echo "  thread: added to its list"; rm -f "$TH/thread-tenant.json"; fi
  gw GET /routes | js 'for (const n of ["image-edit","image-edit-hq","image-edit-qwen"]) { const r = j.find(x => x.name === n); console.log("  route " + n + ": " + (r ? r.candidates.join(" → ") + (r.optIn ? " (opt-in)" : "") : "missing")) }'
  echo "✓ access checked"
  exit 0
fi

# --elin / --train / --follow / --prove: this Mac's mux as gateway-railway speaking for thread, with a one-day key revoked at the end
[ -x "$VENV/bin/python" ] || { echo "✗ run ./deploy/lora-training.sh --setup first"; exit 1; }
curl -sf "$LOCAL/health" | js 'process.exit((j.features||[]).includes("lora-training")?0:1)' || { echo "✗ this Mac's mux has no lora-training yet: ./deploy/mux-update.sh --server"; exit 1; }
WORK="$TH/elin"
mkdir -p "$WORK"
T=$(mktemp -d /tmp/mux-elin.XXXXXX)
KEY_ID=
revoke() { [ -n "$KEY_ID" ] && api DELETE "/keys/$KEY_ID" >/dev/null 2>&1; KEY_ID=; rm -rf "$T"; }
trap revoke EXIT
api POST /tenants/gateway-railway/keys '{"name":"lora-training.sh --elin (one day)","expiresInDays":1}' > "$T/key.json"
KEY_ID=$(js 'console.log(j.record.id)' < "$T/key.json")
printf 'Authorization: Bearer %s\n' "$(js 'console.log(j.key)' < "$T/key.json")" > "$T/auth"; chmod 600 "$T/auth"; rm -f "$T/key.json"
C="$VENV/bin/python -I $ROOT/tools/consistency.py --recipe $ROOT/deploy/consistency/elin.json --work $WORK --api $LOCAL --auth $T/auth --as thread --models $TH/insightface"
BAR="${ELIN_BAR:-0.45}"

if [ "$MODE" = elin ]; then
  echo "→ the training set: one picture per shot of the recipe, from her reference (image-edit)"
  $C gen --seeds 2
  echo "→ face scores against her reference (ArcFace, cosine)"
  $C score | tail -n 70
  echo "→ the pick: at or over $BAR"
  $C pick --bar "$BAR" --max 32
  echo "→ the training (POST /v1/loras/trainings as thread)"
fi
samples() { echo "SAMPLES-BEGIN"; for f in "$WORK"/samples/*.jpg; do [ -f "$f" ] || continue; echo "FILE $(basename "$f")"; base64 < "$f" | fold -w 160; done; echo "SAMPLES-END"; }
if [ "$MODE" = train ] || [ "$MODE" = elin ]; then
  [ "$MODE" = elin ] || echo "→ the training (POST /v1/loras/trainings as thread)"
  $C train --detach ${ELIN_STEPS:+--steps "$ELIN_STEPS"}
  echo "✓ started: $(cat "$WORK/training.txt") (./deploy/lora-training.sh --follow)"; exit 0
fi
if [ "$MODE" = follow ]; then
  $C train --once --existing "$(cat "$WORK/training.txt")"; samples; exit 0
fi

echo "→ the proof shots with her LoRA"
$C prove --bar "$BAR" -n "${PROVE_N:-4}" ${LORA:+--lora "$LORA"} ${PROVE_ONLY:+--only "$PROVE_ONLY"} ${PROVE_FACE_REF:+--face-ref}
echo "PROOF-JSON-BEGIN"; cat "$WORK/proof.json"; echo; echo "PROOF-JSON-END"
echo "PROOF-BEGIN"
for f in "$WORK"/proof/*.jpg; do
  [ -f "$f" ] || continue
  echo "FILE $(basename "$f")"
  sips -Z 640 -s formatOptions 82 "$f" --out "$T/s.jpg" >/dev/null 2>&1 && base64 < "$T/s.jpg" | fold -w 160
done
echo "PROOF-END"
echo "✓ done: $WORK (private, on this Mac)"
