#!/bin/sh
# Face swap on stills on this Mac, as an opt-in mux route (docs/faceswap.md): a source face onto a target picture.
#   ./deploy/faceswap.sh --download  the models at pinned revisions to the external drive (download lane): HyperSwap
#                                    1a/1b/1c (FaceFusion, models-3.3.0), inswapper_128 and GFPGAN 1.4 (models-3.0.0),
#                                    InsightFace buffalo_l's detector and recogniser (copied from the drive's copy, or
#                                    the pinned zip); every file's SHA-256 checked. ~1.9 GB.
#   ./deploy/faceswap.sh             the venv (~/.mux/faceswap-venv), the server server/faceswap/faceswap_server.py as
#                                    launchd agent com.mux.faceswap on 127.0.0.1:8343 (models load on the first request,
#                                    let go after 15 idle minutes), the opt-in model faceswap (kind faceswap) on the route
#                                    face-swap (no fallback), cold storage told its folder; then one swap through this
#                                    Mac's mux (Bloom's synthetic face onto itself blinking) with a one-day key
#   ./deploy/faceswap.sh --railway   then Railway's route face-swap → mac-studio/faceswap, this Mac's gateway-railway may
#                                    use it, and each tenant in FACESWAP_TENANTS (default: thread) gets +face-swap. Run
#                                    this only once Railway's gateway runs a mux with /v1/faces/swap (the owner deploys).
# No image is stored or logged, here or by the server. Keys and tokens are never printed. Faces of fictional or
# consenting people only (Thread's consent and AI-label rules apply to every output).
# mux-lane: gpu; --download=download
# mux-min-free-gb: 4
set -eu
. "$(cd "$(dirname "$0")" && pwd)/h3/lib.sh"
MODE=install
for a in "$@"; do case "$a" in --download) MODE=download ;; --railway) MODE=railway ;; *) echo "unknown flag $a"; exit 2 ;; esac; done
h3_setup
PORT=8343
MODEL_ID=faceswap
ROUTE=face-swap
DIR="$M/faceswap-onnx"
VENV="$MUX_HOME/faceswap-venv"
REV_33=6271ab1c4619ceb2e534d65e0ec973f22a9aec38     # huggingface.co/facefusion/models-3.3.0 (HyperSwap)
REV_30=728b9659bd9691bf32cbf7f61af478d94b7ba81e     # huggingface.co/facefusion/models-3.0.0 (inswapper, GFPGAN)
BUFFALO_URL=https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip
BUFFALO_SHA=80ffe37d8a5940d59a7384c201a2a38d4741f2f3c51eef46ebb28218a7b0ca2f
PINS="insightface==0.7.3 onnxruntime==1.22.1 opencv-python-headless==4.11.0.86 numpy<2.3 scikit-image"
T=$(mktemp -d /tmp/mux-faceswap.XXXXXX); trap 'rm -rf "$T"' EXIT
cat > "$T/sums" <<'SUMS'
c0e98a8a03a238f461ed3d2570e426b49f46745ee400854a60dceeb70c246add  hyperswap_1a_256.onnx
5124031789c42f71b9558fb71954ef7aedb6da7ed9fac79293e23c61a792a73e  hyperswap_1b_256.onnx
5528c2d76fe9986c99d829278987ef9f3a630cb606db7628d02b57b330f406a5  hyperswap_1c_256.onnx
accc4757b26bdb89b32b4d3500d4f79c9dff97c1dd7c7104bf9dcb95e3311385  gfpgan_1.4.onnx
SUMS

if [ "$MODE" = download ]; then
  echo "→ HyperSwap 1a/1b/1c (FaceFusion, ResearchRAIL), inswapper_128 (InsightFace, non-commercial), GFPGAN 1.4 (Apache-2.0)"
  h3_fetch facefusion/models-3.3.0 "$REV_33" "$DIR" hyperswap_1a_256.onnx hyperswap_1b_256.onnx hyperswap_1c_256.onnx
  h3_fetch facefusion/models-3.0.0 "$REV_30" "$DIR" inswapper_128.onnx gfpgan_1.4.onnx
  echo "→ InsightFace buffalo_l: the detector (det_10g) and the recogniser (w600k_r50) only"
  mkdir -p "$FETCHED/models/buffalo_l"
  if [ ! -f "$FETCHED/models/buffalo_l/w600k_r50.onnx" ]; then
    SRC=
    for c in "$COLD/lora-training-insightface" "$COLD/lipsync-insightface" "$MUX_HOME/lora-training/insightface"; do
      [ -f "$c/models/buffalo_l/w600k_r50.onnx" ] && { SRC="$c/models/buffalo_l"; break; }
    done
    if [ -n "$SRC" ]; then cp "$SRC/det_10g.onnx" "$SRC/w600k_r50.onnx" "$FETCHED/models/buffalo_l/"; echo "  copied from $SRC"
    else
      curl -sfL -m 900 -o "$T/b.zip" "$BUFFALO_URL"
      [ "$(shasum -a 256 "$T/b.zip" | awk '{print $1}')" = "$BUFFALO_SHA" ] || { echo "✗ buffalo_l.zip is not the pinned file"; exit 1; }
      (cd "$FETCHED/models/buffalo_l" && unzip -qo "$T/b.zip" det_10g.onnx w600k_r50.onnx)
    fi
  fi
  shasum -a 256 "$FETCHED/inswapper_128.onnx" | awk '{print "  inswapper_128.onnx sha256 " $1}'
  h3_sha_check "$FETCHED" "$T/sums"
  du -sh "$FETCHED" | awk '{print "✓ " $2 " (" $1 "): now ./deploy/faceswap.sh"}'
  exit 0
fi

if [ "$MODE" = install ]; then
  [ -d "$DIR" ] || [ -d "$COLD/faceswap-onnx" ] || { echo "✗ the models are not here: ./deploy/faceswap.sh --download first"; exit 1; }
  api GET /routes | js 'process.exit(j.some(r=>r.name==="face-swap")?0:1)' || {
    echo "✗ mux on this Mac has no route face-swap yet: ./deploy/mux-update.sh --server first"; exit 1; }
  echo "→ the venv $VENV: insightface 0.7.3 (MIT code), onnxruntime (MIT), opencv-headless (Apache-2.0)"
  PY="$(command -v python3.12 || command -v python3.11 || true)"
  [ -n "$PY" ] || { echo "✗ python 3.11 or 3.12 is needed (brew install python@3.12)"; exit 1; }
  [ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
  if [ "$(cat "$VENV/.mux-pins" 2>/dev/null || true)" != "$PINS" ]; then
    "$VENV/bin/pip" install -q --upgrade pip 2>&1 | grep -v notice || true
    # shellcheck disable=SC2086
    "$VENV/bin/pip" install -q $PINS 2>&1 | grep -v notice || true
    echo "$PINS" > "$VENV/.mux-pins"
  fi
  "$VENV/bin/python" -c "import insightface, onnxruntime as o; print('  insightface', insightface.__version__, '| onnxruntime', o.__version__, o.get_available_providers())"
  echo "→ the server: com.mux.faceswap on :$PORT"
  h3_agent com.mux.faceswap "$PORT" "$MUX_HOME/logs/faceswap.log" "$VENV/bin/python" "$ROOT/server/faceswap/faceswap_server.py" --port "$PORT" --models "$DIR" --idle-min 15
  h3_folders "$MODEL_ID" "$DIR"
  echo "→ the opt-in model $MODEL_ID on the route $ROUTE (no fallback)"
  body=$(node -e 'console.log(JSON.stringify({id:"faceswap",display_name:"Face swap (HyperSwap 1a/1b/1c, inswapper_128, GFPGAN 1.4)",kind:"faceswap",backend:"external",base_url:"http://127.0.0.1:"+process.argv[1]+"/v1",upstream_model:"faceswap",size_bytes:1900000000,caps:{quality:8,speed:8,optIn:true},notes:"FaceFusion HyperSwap 1a/1b/1c (ResearchRAIL) and InsightFace inswapper_128 (non-commercial research) on ONNX Runtime, faces by InsightFace buffalo_l, GFPGAN 1.4 (Apache-2.0) as an optional restorer. server/faceswap/faceswap_server.py, com.mux.faceswap :8343. Images never stored or logged. docs/faceswap.md."}))' "$PORT")
  api POST /models "$body" >/dev/null 2>&1 || api PATCH "/models/$MODEL_ID" "$body" >/dev/null
  api PUT "/routes/$ROUTE" '{"kind":"faceswap","strategy":"priority","candidates":["faceswap"],"description":"Face swap on a still (opt-in: a tenant needs +face-swap): POST /v1/faces/swap (docs/faceswap.md)"}' >/dev/null
  api GET /models | js 'const m=j.find(m=>m.id==="faceswap");if(!m||!m.caps||m.caps.optIn!==true)throw new Error("faceswap is not opt-in here");console.log("  faceswap: opt-in, route face-swap")'

  echo "→ one swap through this Mac's mux, as gateway-railway (a one-day key; +face-swap only for the test unless --railway gave it)"
  h3_in "$MODEL_ID" "$DIR"
  had=$(api GET /tenants | js 'const t=j.find(t=>t.id==="gateway-railway");console.log(t&&t.allowed.includes("+face-swap")?1:0)')
  [ "$had" = 1 ] || api PUT /tenants/gateway-railway "$(api GET /tenants | js 'const t=j.find(t=>t.id==="gateway-railway");console.log(JSON.stringify({allowed:[...t.allowed,"+face-swap","+faceswap"]}))')" >/dev/null
  api POST /tenants/gateway-railway/keys '{"name":"faceswap.sh test (one day)","expiresInDays":1}' > "$T/key.json"
  KEY_ID=$(js 'console.log(j.record.id)' < "$T/key.json"); js 'console.log(j.key)' < "$T/key.json" > "$T/key"; rm -f "$T/key.json"
  node -e 'const fs=require("fs");const b=p=>fs.readFileSync(p).toString("base64");fs.writeFileSync(process.argv[3],JSON.stringify({source:b(process.argv[1]+"/docs/face/bloom-face.jpg"),target:b(process.argv[1]+"/docs/face/bloom-blink.jpg"),model:process.argv[2],restore:0.3}))' "$ROOT" hyperswap_1a "$T/req.json"
  for i in 1 2; do
    code=$(curl -s -m 600 -o "$T/out.json" -w '%{http_code}' "http://127.0.0.1:${MUX_PORT:-7070}/v1/faces/swap" -H "Authorization: Bearer $(cat "$T/key")" -H "content-type: application/json" --data-binary @"$T/req.json")
    if [ "$code" = 200 ]; then printf '  ✓ swap %s: ' "$i"; js 'console.log(j.model+", faces "+j.faces_found+", swapped "+j.swapped+", "+JSON.stringify(j.timing)+", "+Math.round(j.image.length*3/4/1024)+" kB PNG")' < "$T/out.json"
    else echo "  ✗ $code: $(head -c 300 "$T/out.json")"; fi
  done
  code404=$(curl -s -m 60 -o "$T/e.json" -w '%{http_code}' "http://127.0.0.1:${MUX_PORT:-7070}/v1/faces/swap" -H "Authorization: Bearer $(cat "$T/key")" -H "content-type: application/json" -d '{"source":"x","target":"y","model":"nope"}')
  echo "  a wrong model: $code404 $(head -c 160 "$T/e.json")"
  curl -s -o /dev/null -X DELETE -H "Authorization: Bearer $MUX_ADMIN_TOKEN" "$MUX/keys/$KEY_ID"
  [ "$had" = 1 ] || api PUT /tenants/gateway-railway "$(api GET /tenants | js 'const t=j.find(t=>t.id==="gateway-railway");console.log(JSON.stringify({allowed:t.allowed.filter(x=>x!=="+face-swap"&&x!=="+faceswap")}))')" >/dev/null
  tail -3 "$MUX_HOME/logs/faceswap.log" | sed 's/^/  log: /'
  echo "✓ face swap: POST /v1/faces/swap on this Mac's mux (opt-in route face-swap). Railway: ./deploy/faceswap.sh --railway"
  exit 0
fi

# --railway: like h3_railway, for kind faceswap
. "$MUX_HOME/railway.env"
GW="${MUX_GATEWAY_URL:-https://mux-production-0b55.up.railway.app}"
gw() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_GATEWAY_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$GW/api/admin$2"; }
code=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$GW/v1/faces/swap" -H 'content-type: application/json' -d '{}')
[ "$code" != 404 ] || { echo "✗ Railway's mux has no /v1/faces/swap yet: the owner deploys main to Railway first"; exit 1; }
T2=$(api GET /tenants | js 'const t=j.find(t=>t.id==="gateway-railway");if(!t)throw new Error("no tenant gateway-railway here");const add=["+faceswap","+face-swap"].filter(x=>!t.allowed.includes(x));if(add.length)console.log(JSON.stringify({allowed:[...t.allowed,...add]}))')
if [ -n "$T2" ]; then api PUT /tenants/gateway-railway "$T2" >/dev/null; fi
echo "  this Mac: gateway-railway may use faceswap and face-swap"
i=0; until gw GET /models | js 'process.exit(j.some(m=>m.id==="mac-studio/faceswap"&&m.enabled&&m.caps&&m.caps.optIn===true)?0:1)' 2>/dev/null; do i=$((i + 5)); [ $i -lt 180 ] || { echo "✗ the gateway has not synced mac-studio/faceswap (with optIn) yet: run again in a minute"; exit 1; }; sleep 5; done
gw PUT "/routes/$ROUTE" '{"kind":"faceswap","strategy":"priority","candidates":["mac-studio/faceswap"],"description":"Face swap on a still (opt-in: a tenant needs +face-swap): POST /v1/faces/swap (docs/faceswap.md)"}' >/dev/null
for tenant in ${FACESWAP_TENANTS:-thread}; do
  T3=$(gw GET /tenants | js 'const t=j.find(t=>t.id==="'"$tenant"'");if(!t){console.error("  (no tenant '"$tenant"' on Railway: skipped)");return}if(!t.allowed.includes("+face-swap"))console.log(JSON.stringify({allowed:[...t.allowed,"+face-swap"]}))')
  if [ -n "$T3" ]; then gw PUT "/tenants/$tenant" "$T3" >/dev/null; fi
  echo "  Railway: $tenant may use face-swap"
done
echo "✓ Railway mux: route face-swap → mac-studio/faceswap"
