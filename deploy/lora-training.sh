#!/bin/sh
# LoRA training on this Mac (docs/lora-training.md) and Thread's consistency pipeline (docs/consistency.md).
#   ./deploy/lora-training.sh --setup    the trainer's venv (~/.mux/lora-training/venv: mflux 0.24.0, insightface,
#                                        onnxruntime, opencv) and InsightFace buffalo_l on the external drive (linked in),
#                                        then a check that the base weights and the face models load. No restart.
#   ./deploy/lora-training.sh --setup-base   the undistilled FLUX.2 [klein] Base weights LoRAs are trained on (BFL's advice;
#                                        docs/lora-training.md *Base*), to the external drive (h3_fetch), pinned and checked
#                                        by SHA-256: Base 4B bf16 (16 GB, Apache-2.0), Base 9B bf16 (33.5 GB, FLUX
#                                        Non-Commercial v2.1) and the distilled klein 9B at 8 bits (17.9 GB) that 9B LoRAs
#                                        are served on; cold storage told their folders. No restart (then ./deploy/images.sh
#                                        --q4 --keep serves klein 9B on image-9b / image-edit-9b). SETUP_BASE=4b|9b: one.
#   ./deploy/lora-training.sh --smoke    a short training on the Base 4B through this Mac's mux, of 10 pictures of a
#                                        teapot made by the image route (no person): 200 steps at 512 px, checkpoints and
#                                        samples every 100, then checkpoint 100 picked and both LoRAs used on the route
#                                        base's route; the samples and pictures printed back (base64). SMOKE_BASE (flux2-
#                                        klein-base-4b; -9b uses image-9b), SMOKE_KEEP=1 keeps its LoRAs.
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
# mux-lane: gpu; --setup=download, --setup-base=download, --smoke=light, --access=light, --elin=light, --train=light, --follow=light, --prove=light
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MUX_HOME="$HOME/.mux"
TH="$MUX_HOME/lora-training"
VENV="$TH/venv"
MODE=
case "${1:-}" in --setup|--setup-base|--smoke|--access|--elin|--train|--follow|--prove) MODE="${1#--}"; [ $# -eq 1 ] || { echo "$1 takes no arguments"; exit 2; } ;;
  *) echo "say --setup, --setup-base, --smoke, --access, --elin, --train, --follow or --prove"; exit 2 ;; esac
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

if [ "$MODE" = setup-base ]; then
  [ -x "$VENV/bin/python" ] || { echo "✗ run ./deploy/lora-training.sh --setup first (the trainer's venv)"; exit 1; }
  drive_online || { echo "✗ the external drive ($DRIVE) is not connected: every download goes to it"; exit 1; }
  SUMS="$ROOT/deploy/lora-training"
  # fetch ID REPO REV FOLDER: pinned, to the drive (or finished where it is), every file's SHA-256 checked
  fetch() {
    fid=$1 frepo=$2 frev=$3 tgt="$M/$4"   # not dir/repo/rev: h3_fetch and h3_sha_check set those
    echo "→ $fid: $frepo @ $(printf %.7s "$frev")"
    if ls "$tgt"/.mux-sha-ok-* >/dev/null 2>&1; then FETCHED="$tgt"; echo "  on the internal disk, checked before"
    elif ls "$COLD/$4"/.mux-sha-ok-* >/dev/null 2>&1; then FETCHED="$COLD/$4"; echo "  on the external drive, checked before"
    else h3_fetch "$frepo" "$frev" "$tgt"; fi
    h3_sha_check "$FETCHED" "$SUMS/$4.sha256"
    echo "  $(du -sh "$FETCHED/" | awk '{print $1}') in $FETCHED"
    # cold storage told the folder (its answer shown when it refuses)
    out=$(curl -s -X PUT -H "Authorization: Bearer $MUX_ADMIN_TOKEN" -H "content-type: application/json" -d "{\"model\":\"$fid\",\"paths\":[\"$tgt\"]}" -w '\n%{http_code}' "$MUX/storage/folders")
    [ "$(printf '%s' "$out" | tail -n 1)" = 200 ] || { echo "✗ cold storage refused the folder of $fid: $(printf '%s' "$out" | head -n 1 | cut -c1-300)"; exit 1; }
    echo "  cold storage: $fid is $(basename "$tgt") ($(printf '%s' "$out" | head -n 1 | node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>{const j=JSON.parse(s);console.log(j.folders.map(f=>f.state).join(", "))})'))"
  }
  if [ -z "${SETUP_BASE:-}" ] || [ "${SETUP_BASE:-}" = 4b ]; then
    fetch flux2-klein-base-4b mflux-community/flux-2-klein-base-4b-mflux-bf16 4bd950744e23b76059848d78bcaaf702b919bda2 flux-2-klein-base-4b-mflux-bf16
    # BFL's own licence for the Base 4B (Apache-2.0, ungated), beside the weights
    LIC=ca02bc51900ab07789d1b70283329e7137f5af98f5161c23a1c81fc38a4af1fe
    if [ "$(shasum -a 256 "$FETCHED/LICENSE.md" 2>/dev/null | awk '{print $1}')" != "$LIC" ]; then
      rm -f "$FETCHED/LICENSE.md"
      hf download black-forest-labs/FLUX.2-klein-base-4B LICENSE.md --revision a3b4f4849157f664bdbc776fd7453c2783562f4d --local-dir "$TH/lic" >/dev/null 2>&1 \
        || curl -sfL -m 120 -o "$TH/lic/LICENSE.md" --create-dirs "https://huggingface.co/black-forest-labs/FLUX.2-klein-base-4B/resolve/a3b4f4849157f664bdbc776fd7453c2783562f4d/LICENSE.md" || true
      if [ "$(shasum -a 256 "$TH/lic/LICENSE.md" 2>/dev/null | awk '{print $1}')" = "$LIC" ]; then cp "$TH/lic/LICENSE.md" "$FETCHED/LICENSE.md"
      else echo "  (BFL's LICENSE.md for the Base 4B could not be fetched as read: $(wc -c < "$TH/lic/LICENSE.md" 2>/dev/null || echo 0) bytes, first line: $(head -n 1 "$TH/lic/LICENSE.md" 2>/dev/null | cut -c1-80); the NOTICE names Apache-2.0)"; fi
      rm -rf "$TH/lic"
    fi
    printf '%s\n' "FLUX.2 [klein] Base 4B by Black Forest Labs Inc., Apache-2.0 (LICENSE.md). These are mflux-community's MLX bf16" \
      "weights (mflux-community/flux-2-klein-base-4b-mflux-bf16), not an official release. mux trains LoRAs on them (docs/lora-training.md)." > "$FETCHED/NOTICE"
    echo "  licence: Apache-2.0 (LICENSE.md beside the weights)"
  fi
  if [ -z "${SETUP_BASE:-}" ] || [ "${SETUP_BASE:-}" = 9b ]; then
    fetch flux2-klein-base-9b mflux-community/flux-2-klein-base-9b-mflux-bf16 d78b4b0a147a0d484cb7354caba380708f8bd2e6 flux-2-klein-base-9b-mflux-bf16
    B9="$FETCHED"
    fetch flux2-klein-9b-q8 mflux-community/flux2-klein-9b-mflux-q8 9d2042db8ff36cb27b0a86960a1fbe8433f7464b flux2-klein-9b-mflux-q8
    # The FLUX Non-Commercial License v2.1 sits in BFL's gated repositories: fetched when this Mac's Hub login has
    # accepted it, else the NOTICE names it (its terms: docs/lora-training.md, docs/image-edit.md)
    for d in "$B9" "$FETCHED"; do
      [ -f "$d/LICENSE.md" ] || hf download black-forest-labs/FLUX.2-klein-9B LICENSE.md --local-dir "$d" >/dev/null 2>&1 \
        || echo "  (BFL's LICENSE.md not fetched for $(basename "$d"): accept the licence on huggingface.co/black-forest-labs/FLUX.2-klein-9B to have it beside the weights)"
      printf '%s\n' "FLUX.2 [klein] 9B (Base and distilled) by Black Forest Labs Inc., under the FLUX Non-Commercial License v2.1:" \
        "non-commercial use only (mux is research, not commercial: owner, 2026-11-17). Copyright Black Forest Labs Inc." \
        "IN NO EVENT SHALL BLACK FOREST LABS INC. BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY ARISING FROM USE OF THIS MODEL." \
        "These are mflux-community's MLX conversions, not an official release. docs/lora-training.md." > "$d/NOTICE"
    done
    echo "  licence: FLUX Non-Commercial License v2.1 (NOTICE beside the weights)"
  fi
  echo "✓ the Base weights are on this Mac (cold storage brings them in for a training). Next: ./deploy/images.sh --q4 --keep (klein 9B on image-9b)"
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
# no content-type on the DELETE: Fastify refuses an empty JSON body (400), which left every one-day key to expire on its own
revoke() {
  if [ -n "$KEY_ID" ]; then
    curl -sf -X DELETE -H "Authorization: Bearer $MUX_ADMIN_TOKEN" "$MUX/keys/$KEY_ID" >/dev/null 2>&1 || echo "  (the one-day key $KEY_ID could not be revoked; it expires within a day)"
  fi
  KEY_ID=; rm -rf "$T"
}
trap revoke EXIT
api POST /tenants/gateway-railway/keys '{"name":"lora-training.sh --elin (one day)","expiresInDays":1}' > "$T/key.json"
KEY_ID=$(js 'console.log(j.record.id)' < "$T/key.json")
printf 'Authorization: Bearer %s\n' "$(js 'console.log(j.key)' < "$T/key.json")" > "$T/auth"; chmod 600 "$T/auth"; rm -f "$T/key.json"
C="$VENV/bin/python -I $ROOT/tools/consistency.py --recipe $ROOT/deploy/consistency/elin.json --work $WORK --api $LOCAL --auth $T/auth --as thread --models $TH/insightface"
BAR="${ELIN_BAR:-0.45}"

if [ "$MODE" = smoke ]; then
  SB="${SMOKE_BASE:-flux2-klein-base-4b}"
  H="x-mux-lora-tenant: mux-smoke"
  call() { curl -sf -m "${3:-600}" -H @"$T/auth" -H "$H" -H "content-type: application/json" ${2:+-d @"$2"} "$LOCAL$1"; }
  echo "→ the bases this mux trains"
  call /v1/loras/trainings/bases > "$T/bases.json"
  js 'for (const b of j.data) console.log("  " + b.id.padEnd(22) + b.kind.padEnd(10) + b.family.padEnd(9) + " weights " + JSON.stringify(b.weights) + " on " + b.serves_on + " · " + b.licence)' < "$T/bases.json"
  R=$(js 'const b=j.data.find(b=>b.id===process.argv[1]);if(!b)throw new Error("no base "+process.argv[1]);console.log(b.routes[0])' "$SB" < "$T/bases.json")
  echo "→ 10 pictures of a teapot from the image route (klein 4B, 768 px; no person)"
  i=0
  for scene in "on a wooden kitchen table, morning light" "on a stone windowsill, overcast light" "on a red checked tablecloth, close-up" \
    "on a shelf beside books, warm lamp light" "in a garden on a metal table, sunlight" "on a white studio background, product photo" \
    "on a stove top, steam rising" "on a picnic blanket in a meadow" "on a marble counter, top-down view" "on a cafe table by a rainy window"; do
    printf '{"model":"image","prompt":"a small cobalt-blue enamel teapot with a bamboo handle %s, photograph","size":"768x768","seed":%d}' "$scene" "$((100 + i))" > "$T/gen.json"
    call /v1/images/generations "$T/gen.json" | js 'require("fs").writeFileSync(process.argv[1], j.data[0].b64_json)' "$T/p$i.b64"
    i=$((i + 1))
  done
  node -e 'const fs=require("fs"),d=process.argv[1],base=process.argv[2];const images=[];for(let i=0;i<10;i++)images.push({b64:fs.readFileSync(d+"/p"+i+".b64","utf8"),caption:"muxsmoke teapot, a small cobalt-blue enamel teapot with a bamboo handle, photograph"});
    fs.writeFileSync(d+"/train.json",JSON.stringify({base,name:"mux smoke teapot",trigger:"muxsmoke teapot",subject:"object",images,auto_caption:false,steps:200,rank:16,resolution:512,checkpoint_every:100,sample_every:100,sample_steps:20,sample_prompts:["muxsmoke teapot on a wooden table, photograph"]}))' "$T" "$SB"
  echo "→ POST /v1/loras/trainings ($SB, 200 steps, 512 px, checkpoints and samples every 100, Base samples at 20 steps CFG 4)"
  call /v1/loras/trainings "$T/train.json" > "$T/t.json"
  TID=$(js 'console.log(j.id)' < "$T/t.json"); echo "  $TID"
  S=$(date +%s); last=
  while :; do
    call "/v1/loras/trainings/$TID" "" 60 > "$T/t.json"
    line=$(js 'const l=j.loss.at(-1);console.log(j.status+" step "+j.step+"/"+j.steps+(l?" loss "+l.loss:"")+(j.waiting_for?" · waiting for "+j.waiting_for:"")+" · checkpoints "+j.checkpoints.map(k=>k.step).join(",")+" · samples "+j.samples.length)' < "$T/t.json")
    [ "$line" = "$last" ] || { echo "  $(( $(date +%s) - S )) s: $line"; last=$line; }
    st=$(js 'console.log(j.status)' < "$T/t.json")
    case "$st" in succeeded|failed|cancelled) break ;; esac
    [ $(( $(date +%s) - S )) -lt 5400 ] || { echo "✗ not done in 90 minutes (left running: $TID)"; exit 1; }
    sleep 20
  done
  [ "$st" = succeeded ] || { echo "✗ $st: $(js 'console.log(JSON.stringify(j.error))' < "$T/t.json")"; exit 1; }
  FINAL=$(js 'console.log(j.lora_id)' < "$T/t.json")
  echo "→ pick checkpoint 100 (POST /v1/loras/trainings/$TID/checkpoints/100)"
  echo '{}' > "$T/empty.json"
  call "/v1/loras/trainings/$TID/checkpoints/100" "$T/empty.json" > "$T/pick.json"
  PICK=$(js 'console.log(j.lora_id)' < "$T/pick.json")
  js 'console.log("  "+j.lora_id+" · "+j.lora.name+" · family "+j.lora.family+" · routes "+j.lora.routes.join(","))' < "$T/pick.json"
  echo "SAMPLES-BEGIN"
  js 'for (const s of j.samples) console.log(s.step+" "+s.model+" "+s.steps+" "+s.guidance+" "+s.url)' < "$T/t.json" | while read -r step model steps g url; do
    call "$url" "" 60 > "$T/s.jpg"
    echo "FILE step${step}-${model}-${steps}steps-cfg${g}.jpg"; base64 < "$T/s.jpg" | fold -w 160
  done
  echo "SAMPLES-END"
  echo "→ the LoRAs on the route $R (4 steps): none, checkpoint 100, the last"
  echo "PROOF-BEGIN"
  for l in none "$PICK" "$FINAL"; do
    if [ "$l" = none ]; then printf '{"model":"%s","prompt":"muxsmoke teapot on a wooden table, photograph","size":"512x512","seed":7}' "$R" > "$T/g.json"
    else printf '{"model":"%s","prompt":"muxsmoke teapot on a wooden table, photograph","size":"512x512","seed":7,"loras":[{"id":"%s","scale":1}]}' "$R" "$l" > "$T/g.json"; fi
    call /v1/images/generations "$T/g.json" > "$T/g.out"
    echo "  $l: loras_applied $(js 'console.log(JSON.stringify(j.loras_applied||null))' < "$T/g.out")" >&2
    js 'require("fs").writeFileSync(process.argv[1],Buffer.from(j.data[0].b64_json,"base64"))' "$T/g.png" < "$T/g.out"
    sips -s format jpeg -s formatOptions 80 "$T/g.png" --out "$T/g.jpg" >/dev/null 2>&1
    echo "FILE route-$R-$l.jpg"; base64 < "$T/g.jpg" | fold -w 160
  done
  echo "PROOF-END"
  if [ -z "${SMOKE_KEEP:-}" ]; then
    for l in "$PICK" "$FINAL"; do curl -sf -X DELETE -H @"$T/auth" -H "$H" "$LOCAL/v1/loras/$l" >/dev/null && echo "  deleted the smoke LoRA $l"; done
  fi
  echo "✓ smoke: $TID trained $SB, kept checkpoints and samples, and its LoRAs applied on the route $R"
  exit 0
fi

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
