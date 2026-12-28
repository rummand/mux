#!/bin/sh
# Faces on this Mac, route `faces` (opt-in): how alike the faces in some pictures are to a reference face (ArcFace
# cosine, and AdaFace's as a second opinion), per-feature shape differences from the 68 landmarks, and how old they
# look, for Thread's Train a LoRA Pick. InsightFace buffalo_l (SCRFD-10G, ArcFace R50 WebFace600K, genderage, 1k3d68)
# and AdaFace IR-101 WebFace12M (CVLFace's release, exported to ONNX here) in onnxruntime on the CPU,
# server/faces/faces_server.py on 127.0.0.1:8355 (launchd com.mux.faces). Contract, rules, licences (buffalo_l and
# AdaFace: non-commercial research only, allowed under the owner's rule) and measurements: docs/faces.md. Only the
# pictures in a request are compared; nothing is identified or kept.
#   ./deploy/faces.sh --install   the venv (~/.mux/faces/venv: insightface 0.7.3, onnxruntime, OpenCV headless, Pillow;
#                                 pip's cache on the drive), buffalo_l's four models to the external drive as
#                                 faces-buffalo-l (copied from a buffalo_l already on the drive, else downloaded; every
#                                 file's SHA-256 pinned), AdaFace's checkpoint to the drive as faces-adaface (h3_fetch,
#                                 revision and SHA-256 pinned) and exported once to ONNX in a venv of its own
#                                 (~/.mux/faces/export-venv: torch, onnx), cold storage told, the tests without weights,
#                                 mux rebuilt if it has no faces route, the agent, the opt-in model and its route
#   ./deploy/faces.sh --test      a known pair (Bloom's face and her blink, docs/face/) and unrelated pairs (try-on people
#                                 A and B, docs/identity/: all synthetic), ArcFace and AdaFace both, the blink's features
#                                 (eyes less open), straight to the server and once through mux
#                                 with a one-hour key of a test tenant (+faces); then ms per face on the CPU and on
#                                 CoreML. Prints numbers only
#   ./deploy/faces.sh --railway   Railway's faces → mac-studio/faces-buffalo-l, this Mac's gateway-railway may use the
#                                 model, +faces for thread (FACES_TENANTS). Needs Railway's mux deployed with the faces
#                                 route (the owner's go)
# mux-lane: gpu; --test=light, --railway=light
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
MODE=${1:---install}
PORT=8355
MODEL_ID=faces-buffalo-l
VENV="$MUX_HOME/faces/venv"
DIR="$M/faces-buffalo-l"                # the folder cold storage moves; the server reads $DIR/models/buffalo_l
ADA_DIR="$M/faces-adaface"              # AdaFace's folder (moved with it): model.pt as fetched, adaface_ir101_webface12m.onnx
ADA_REPO=minchul/cvlface_adaface_ir101_webface12m
ADA_REV=54f602a0737bd1ee4a4e7e9fd089a485f397fefd
ADA_PT_SHA=e312d79222d28027f146ed495e182e48fe0dddf404cdbbdabcccdbdd07cc3758   # pretrained_model/model.pt at ADA_REV
ADA_ONNX=adaface_ir101_webface12m.onnx
EXPORT_VENV="$MUX_HOME/faces/export-venv"
EXPORT_PINS="torch onnx onnxruntime numpy"
LOG="$MUX_HOME/logs/faces.log"
LOCAL="http://127.0.0.1:${MUX_PORT:-7070}"
PINS="insightface==0.7.3 onnxruntime opencv-python-headless pillow numpy"
BUFFALO_URL=https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip
BUFFALO_SHA=80ffe37d8a5940d59a7384c201a2a38d4741f2f3c51eef46ebb28218a7b0ca2f
# The four files used, from that zip (checked here on 2026-12-27/28); 2d106det is left out
FILES="det_10g.onnx w600k_r50.onnx genderage.onnx 1k3d68.onnx"
SUMS="5838f7fe053675b1c7a08b633df49e7af5495cee0493c7dcf6697200b85b5b91  det_10g.onnx
4c06341c33c2ca1f86781dab0e829f88ad5b64be9fba56e56bc9ebdefc619e43  w600k_r50.onnx
4fde69b1c810857b88c64a335084f1c3fe8f01246c9a191b48c7bb756d6652fb  genderage.onnx
df5c06b8a0c12e422b2ed8947b8869faa4105387f199c477af038aa01f9a45cc  1k3d68.onnx"

sums_ok() { [ -d "$1" ] && (cd "$1" && printf '%s\n' "$SUMS" | shasum -a 256 -c --quiet >/dev/null 2>&1); }
file_ok() { [ -f "$1/$2" ] && [ "$(shasum -a 256 "$1/$2" | cut -d' ' -f1)" = "$(printf '%s\n' "$SUMS" | awk -v f="$2" '$2 == f { print $1 }')" ]; }

agent() {
  h3_agent com.mux.faces "$PORT" "$LOG" "$VENV/bin/python" "$ROOT/server/faces/faces_server.py" -- \
    MUX_FACES_PORT=$PORT MUX_FACES_MODEL=$MODEL_ID MUX_FACES_ROOT="$DIR" MUX_FACES_ADAFACE="$ADA_DIR/$ADA_ONNX" MUX_FACES_PROVIDERS="${FACES_PROVIDERS:-CPUExecutionProvider}"
}

if [ "$MODE" = --install ]; then
  echo "→ venv $VENV: insightface 0.7.3 (MIT code), onnxruntime (MIT), OpenCV headless (Apache-2.0), Pillow (MIT-CMU)"
  PY="$(command -v python3.12 || command -v python3.11)"
  mkdir -p "$(dirname "$VENV")"
  [ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
  if [ "$(cat "$VENV/.mux-pins" 2>/dev/null || true)" != "$PINS" ]; then
    PIP_CACHE_DIR="$COLD/pip-cache" "$VENV/bin/pip" install -q --disable-pip-version-check --upgrade pip
    # shellcheck disable=SC2086
    PIP_CACHE_DIR="$COLD/pip-cache" "$VENV/bin/pip" install -q --disable-pip-version-check $PINS
    printf '%s' "$PINS" > "$VENV/.mux-pins"
  fi
  "$VENV/bin/python" -c "import insightface, onnxruntime, cv2, PIL; print('  insightface', insightface.__version__, '| onnxruntime', onnxruntime.__version__, onnxruntime.get_available_providers(), '| cv2', cv2.__version__)"

  echo "→ buffalo_l's four models (non-commercial research only: allowed under the owner's rule, docs/faces.md)"
  if sums_ok "$DIR/models/buffalo_l"; then
    echo "  on the internal disk: $DIR"
  elif sums_ok "$COLD/faces-buffalo-l/models/buffalo_l"; then
    echo "  on the external drive: $COLD/faces-buffalo-l"
  else
    # the files missing are added where the folder is (an install from before 1k3d68 lacks only that one)
    if [ -d "$DIR/models/buffalo_l" ]; then D="$DIR/models/buffalo_l"; else
      drive_online || { echo "✗ the external drive ($DRIVE) is not connected: every download goes to it"; exit 1; }
      D="$COLD/faces-buffalo-l/models/buffalo_l"; mkdir -p "$D"; fi
    for f in $FILES; do
      file_ok "$D" "$f" && continue
      for src in "$COLD/lora-training-insightface/models/buffalo_l" "$COLD/lipsync-insightface/models/buffalo_l" "$COLD/faceswap/models/buffalo_l" "$M/faceswap/models/buffalo_l"; do
        if file_ok "$src" "$f"; then cp "$src/$f" "$D/$f"; echo "  $f copied from $src (no download)"; break; fi
      done
    done
    if ! sums_ok "$D"; then
      drive_online || { echo "✗ the external drive ($DRIVE) is not connected: every download goes to it"; exit 1; }
      echo "  downloading buffalo_l.zip (281 MB) to the drive"
      ZIP="${COLD:?}/faces-buffalo-l.zip.part"
      curl -sfL -m 900 -o "$ZIP" "$BUFFALO_URL" || { echo "✗ could not download buffalo_l.zip"; exit 1; }
      [ "$(shasum -a 256 "$ZIP" | cut -d' ' -f1)" = "$BUFFALO_SHA" ] || { rm -f "${COLD:?}/faces-buffalo-l.zip.part"; echo "✗ buffalo_l.zip is not the pinned file (SHA-256)"; exit 1; }
      # shellcheck disable=SC2086
      (cd "$D" && unzip -qo "$ZIP" $FILES)
      rm -f "${COLD:?}/faces-buffalo-l.zip.part"
    fi
    sums_ok "$D" || { echo "✗ a buffalo_l file does not match its SHA-256"; exit 1; }
    echo "  in place: $D"
  fi
  for N in "$DIR" "$COLD/faces-buffalo-l"; do
    [ -d "$N/models/buffalo_l" ] || continue
    printf '%s\n' "InsightFace buffalo_l (det_10g, w600k_r50, genderage, 1k3d68) from $BUFFALO_URL (zip SHA-256 $BUFFALO_SHA), unchanged." \
      "Code: deepinsight/insightface, MIT. Models: \"available for non-commercial research purposes only\" (insightface README)." \
      "ArcFace (Deng et al., CVPR 2019), SCRFD (Guo et al., 2021), WebFace260M/600K training data. Served by mux's server/faces/faces_server.py; docs/faces.md." \
      > "$N/NOTICE"
  done

  echo "→ AdaFace IR-101 WebFace12M ($ADA_REPO): models non-commercial research only, allowed (docs/faces.md)"
  if [ -d "$ADA_DIR" ]; then AD="$ADA_DIR"; elif [ -d "$COLD/faces-adaface" ]; then AD="$COLD/faces-adaface"; else AD=; fi
  if [ -z "$AD" ] || [ "$(shasum -a 256 "$AD/pretrained_model/model.pt" 2>/dev/null | cut -d' ' -f1)" != "$ADA_PT_SHA" ]; then
    h3_fetch "$ADA_REPO" "$ADA_REV" "$ADA_DIR" pretrained_model/model.pt
    AD="$FETCHED"
    [ "$(shasum -a 256 "$AD/pretrained_model/model.pt" | cut -d' ' -f1)" = "$ADA_PT_SHA" ] || { echo "✗ AdaFace's model.pt is not the pinned file (SHA-256)"; exit 1; }
    rm -f "${AD:?}/adaface_ir101_webface12m.onnx"
  fi
  echo "  checkpoint: $AD/pretrained_model/model.pt (SHA-256 checked)"
  if [ ! -s "$AD/$ADA_ONNX" ]; then
    echo "  exporting to ONNX once, in $EXPORT_VENV: torch (BSD-3-Clause), onnx (Apache-2.0)"
    [ -x "$EXPORT_VENV/bin/python" ] || "$PY" -m venv "$EXPORT_VENV"
    if [ "$(cat "$EXPORT_VENV/.mux-pins" 2>/dev/null || true)" != "$EXPORT_PINS" ]; then
      # shellcheck disable=SC2086
      PIP_CACHE_DIR="$COLD/pip-cache" "$EXPORT_VENV/bin/pip" install -q --disable-pip-version-check $EXPORT_PINS
      printf '%s' "$EXPORT_PINS" > "$EXPORT_VENV/.mux-pins"
    fi
    "$EXPORT_VENV/bin/python" -W ignore "$ROOT/server/faces/adaface_export.py" "$AD/pretrained_model/model.pt" "$AD/$ADA_ONNX.part" > "$AD/export.log" 2>&1 \
      || { tail -5 "$AD/export.log" | sed 's/^/  /'; echo "✗ AdaFace's export failed"; exit 1; }
    grep 'adaface:' "$AD/export.log" | sed 's/^/  /'
    mv "$AD/$ADA_ONNX.part" "$AD/$ADA_ONNX"
  fi
  echo "  ONNX: $AD/$ADA_ONNX (SHA-256 $(shasum -a 256 "$AD/$ADA_ONNX" | cut -c1-16)…)"
  printf '%s\n' "AdaFace IR-101 trained on WebFace12M: CVLFace's release, huggingface.co/$ADA_REPO at revision $ADA_REV," \
    "pretrained_model/model.pt (SHA-256 $ADA_PT_SHA), unchanged; $ADA_ONNX is the same network exported to ONNX by mux's" \
    "server/faces/adaface_export.py. Kim, Jain, Liu, \"AdaFace: Quality Adaptive Margin for Face Recognition\", CVPR 2022." \
    "Code (AdaFace, CVLFace): MIT, (c) 2022 Minchul Kim. Pretrained models: free for non-commercial research; commercial use needs" \
    "a licence from Michigan State University (AdaFace LICENSE). WebFace12M is part of WebFace260M (Zhu et al., CVPR 2021):" \
    "research use only. Served by mux's server/faces/faces_server.py; docs/faces.md." > "$AD/NOTICE"

  echo "→ the server's tests (a stand-in model, no weights)"
  "$VENV/bin/python" "$ROOT/server/faces/test_faces_server.py" 2>/dev/null | tail -1 | sed 's/^/  /'

  if ! api GET /routes | js 'process.exit(j.some(r=>r.name==="faces"&&r.kind==="faces")?0:1)' 2>/dev/null; then
    echo "→ this Mac's mux has no faces route: build and restart it (no request in flight)"
    "$ROOT/deploy/mux-update.sh" --server
  fi

  echo "→ the opt-in model $MODEL_ID and the route faces in mux"
  NOTES="InsightFace buffalo_l (SCRFD-10G, ArcFace R50 WebFace600K, genderage, 1k3d68 landmarks) and AdaFace IR-101 WebFace12M as a second opinion (models non-commercial research only, allowed under the owner's rule) in onnxruntime: POST /v1/faces/compare (ArcFace score, adaface, per-feature % differences) and /v1/faces/analyze. Only the pictures sent are compared; no embedding, landmark, picture or score is logged or kept. server/faces/faces_server.py, com.mux.faces, docs/faces.md."
  M_JSON=$(node -e 'const [id,port,notes]=process.argv.slice(1);console.log(JSON.stringify({id,display_name:"Faces (buffalo_l)",kind:"faces",backend:"external",base_url:"http://127.0.0.1:"+port+"/v1",upstream_model:id,size_bytes:858049798,caps:{quality:6,speed:7,optIn:true},notes}))' "$MODEL_ID" "$PORT" "$NOTES")
  api POST /models "$M_JSON" >/dev/null 2>&1 || api PATCH "/models/$MODEL_ID" "$M_JSON" >/dev/null
  api PUT /routes/faces "{\"kind\":\"faces\",\"strategy\":\"priority\",\"candidates\":[\"$MODEL_ID\"]}" >/dev/null
  api GET /models | js 'const m=j.find(m=>m.id==="'"$MODEL_ID"'");if(!m||!m.caps||m.caps.optIn!==true)throw new Error("'"$MODEL_ID"' is not opt-in here");console.log("  '"$MODEL_ID"': opt-in, route faces")'
  h3_folders "$MODEL_ID" "$DIR" "$ADA_DIR"
  h3_in "$MODEL_ID" "$DIR"
  h3_in "$MODEL_ID" "$ADA_DIR"
  echo "→ load once"
  T0=$(date +%s)
  MUX_FACES_ROOT="$DIR" MUX_FACES_ADAFACE="$ADA_DIR/$ADA_ONNX" "$VENV/bin/python" "$ROOT/server/faces/faces_server.py" --warm 2>&1 | grep -E 'loaded|landmarks|Error' | sed 's/^/  /'
  echo "  $(( $(date +%s) - T0 )) s"
  echo "→ launchd agent"
  agent
  echo "✓ faces on :$PORT (opt-in). Next: ./deploy/faces.sh --test"
  exit 0
fi

if [ "$MODE" = --test ]; then
  [ -x "$VENV/bin/python" ] || { echo "✗ run ./deploy/faces.sh --install first"; exit 1; }
  curl -sf -o /dev/null "http://127.0.0.1:$PORT/health" || { echo "✗ com.mux.faces is not up on :$PORT (see $LOG)"; exit 1; }
  h3_in "$MODEL_ID" "$DIR"
  h3_in "$MODEL_ID" "$ADA_DIR"
  A="$ROOT/docs/face/bloom-face.jpg" B="$ROOT/docs/face/bloom-blink.jpg" P="$ROOT/docs/identity/tryon-person.jpg" Q="$ROOT/docs/identity/tryon-person-b.jpg"
  T=$(mktemp -d /tmp/mux-faces.XXXXXX)
  KEY_ID=
  # DELETE goes without a JSON content type (Fastify refuses an empty JSON body), and a failure here never fails the test
  cleanup() {
    if [ -n "$KEY_ID" ]; then
      curl -sf -X DELETE -H "Authorization: Bearer $MUX_ADMIN_TOKEN" "$MUX/keys/$KEY_ID" >/dev/null 2>&1 || echo "  (the test key was not revoked: it expires within a day)"
    fi
    KEY_ID=; rm -rf "${T:?}"
  }
  trap cleanup EXIT
  node -e 'const fs=require("fs");const b=p=>fs.readFileSync(p).toString("base64");const [a,bl,p,q,out]=process.argv.slice(1);fs.writeFileSync(out,JSON.stringify({reference:[b(a)],candidates:[b(bl),b(q),b(p)]}))' "$A" "$B" "$P" "$Q" "$T/pairs.json"
  show() { js 'const c=j.candidates;if(!c){console.log("  ✗ "+JSON.stringify(j.error||j).slice(0,300));process.exit(1)}
    const r=j.reference.faces[0];console.log("  reference: age "+r.est_age+" ("+r.age_confidence+"), face "+r.face_px+" px");
    const n=["known pair (blink)","unrelated (person B)","unrelated (person A)"];c.forEach((x,i)=>console.log("  "+n[i]+": ArcFace "+x.score+", AdaFace "+x.adaface+", age "+x.est_age+" ("+x.age_confidence+"), under 24 suspected "+x.under_age_suspected+", face "+x.face_px+" px, blur "+(x.quality&&x.quality.blur)));
    c.forEach((x,i)=>{const f=x.features;console.log("  "+n[i]+" features: "+(!f?"none":"yaw "+f.yaw+(f.comparable?", "+Object.entries(f.diff_pct).map(([k,v])=>k+" "+(v>0?"+":"")+v).join(", "):", turned: not comparable")))});
    console.log("  models "+JSON.stringify(j.models)+"; "+j.stats.images+" pictures, "+j.stats.faces+" faces, "+j.stats.ms+" ms ("+j.stats.ms_per_face+" ms a face)");
    if(!(c[0].score>=0.6&&c[1].score<=0.3&&c[2].score<=0.3)){console.log("  ✗ the known pair should score ≥ 0.6 and the unrelated ≤ 0.3");process.exit(1)}
    if(!(c[0].adaface>=0.6&&c[1].adaface<=0.35&&c[2].adaface<=0.35)){console.log("  ✗ AdaFace: the known pair should score ≥ 0.6 and the unrelated ≤ 0.35");process.exit(1)}
    if(!(c[0].features&&c[0].features.comparable&&c[0].features.diff_pct.eye_opening<-20)){console.log("  ✗ the blink should read as eyes less open (eye_opening under −20 %)");process.exit(1)}'; }
  echo "→ straight to the server (:$PORT)"
  curl -sf -H "content-type: application/json" --data-binary "@$T/pairs.json" "http://127.0.0.1:$PORT/v1/faces/compare" | show

  echo "→ once through mux, as a test tenant with +faces (a one-hour key, revoked at the end)"
  api PUT /tenants/faces-test '{"name":"faces test (deploy/faces.sh --test)","allowed":["+faces"]}' >/dev/null
  api POST /tenants/faces-test/keys '{"name":"faces.sh --test (one day)","expiresInDays":1}' > "$T/key.json"
  KEY_ID=$(js 'console.log(j.record.id)' < "$T/key.json")
  printf 'Authorization: Bearer %s\n' "$(js 'console.log(j.key)' < "$T/key.json")" > "$T/auth"; chmod 600 "$T/auth"; rm -f "$T/key.json"
  curl -s -D "$T/h" -H @"$T/auth" -H "content-type: application/json" --data-binary "@$T/pairs.json" "$LOCAL/v1/faces/compare" | show
  grep -i '^x-mux-model' "$T/h" | tr -d '\r' | sed 's/^/  /'
  node -e 'const fs=require("fs");const b=p=>fs.readFileSync(p).toString("base64");fs.writeFileSync(process.argv[2],JSON.stringify({reference:[b(process.argv[1])],candidates:[b(process.argv[1])]}))' "$A" "$T/one.json"
  echo "  without a valid key: HTTP $(curl -s -o /dev/null -w '%{http_code}' -H "Authorization: Bearer nope" -H 'content-type: application/json' --data-binary "@$T/one.json" "$LOCAL/v1/faces/compare")"

  echo "→ speed: a reference and 32 candidates, best of three, in a process of its own"
  for prov in CPUExecutionProvider "CoreMLExecutionProvider,CPUExecutionProvider"; do
    MUX_FACES_ROOT="$DIR" MUX_FACES_ADAFACE="$ADA_DIR/$ADA_ONNX" MUX_FACES_PROVIDERS="$prov" "$VENV/bin/python" "$ROOT/server/faces/faces_server.py" --bench 32 "$A" "$B" "$P" "$Q" 2>/dev/null | grep '^{' | sed 's/^/  /' \
      || echo "  $prov: did not run"
  done
  tail -3 "$LOG" | sed 's/^/  server: /'
  echo "✓ faces test done"
  exit 0
fi

if [ "$MODE" = --railway ]; then
  # shellcheck disable=SC1091
  . "$MUX_HOME/railway.env"
  GW="${MUX_GATEWAY_URL:-https://mux-production-0b55.up.railway.app}"
  gw() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_GATEWAY_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$GW/api/admin$2"; }
  curl -sf "$GW/health" | js 'process.exit((j.features||[]).includes("faces")?0:1)' || { echo "✗ Railway's mux has no faces route: deploy main there first (the owner's go)"; exit 1; }
  T=$(api GET /tenants | js 'const t=j.find(t=>t.id==="gateway-railway");if(!t)throw new Error("no tenant gateway-railway here");if(!t.allowed.includes("+'"$MODEL_ID"'"))console.log(JSON.stringify({allowed:[...t.allowed,"+'"$MODEL_ID"'"]}))')
  if [ -n "$T" ]; then api PUT /tenants/gateway-railway "$T" >/dev/null; fi
  echo "  this Mac: gateway-railway may use $MODEL_ID"
  i=0; until gw GET /models | js 'process.exit(j.some(m=>m.id==="mac-studio/'"$MODEL_ID"'"&&m.enabled&&m.caps&&m.caps.optIn===true)?0:1)' 2>/dev/null; do i=$((i + 5)); [ $i -lt 180 ] || { echo "✗ the gateway has not synced mac-studio/$MODEL_ID yet: run again in a minute"; exit 1; }; sleep 5; done
  gw PUT /routes/faces "{\"kind\":\"faces\",\"strategy\":\"priority\",\"candidates\":[\"mac-studio/$MODEL_ID\"]}" >/dev/null
  echo "  Railway: route faces → mac-studio/$MODEL_ID"
  for tenant in ${FACES_TENANTS:-thread}; do
    T=$(gw GET /tenants | js 'const t=j.find(t=>t.id==="'"$tenant"'");if(!t){console.error("  (no tenant '"$tenant"' on Railway)");return}if(!t.allowed.includes("+faces"))console.log(JSON.stringify({allowed:[...t.allowed,"+faces"]}))')
    if [ -n "$T" ]; then gw PUT "/tenants/$tenant" "$T" >/dev/null; fi
    echo "  Railway: $tenant may use faces"
  done
  echo "✓ Railway mux: faces"
  exit 0
fi
echo "usage: $0 [--install | --test | --railway]"; exit 2
