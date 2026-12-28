#!/bin/sh
# Railway's routes image-9b and image-edit-9b → mac-studio/flux2-klein-9b-q8 (FLUX.2 klein 9B distilled q8, FLUX
# Non-Commercial License v2.1; serves LoRAs trained on the klein Base 9B, docs/lora-training.md). Needs the model on
# this Mac (./deploy/images.sh --q4 --keep) and Railway's mux on main. Owner's go for the Railway deploy: 2026-12-28.
# klein 9B is not an opt-in model, so tenants without a route list (only "+" entries) may use it once routed.
#   ./deploy/klein9b-railway.sh
# mux-lane: light
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
MODEL=flux2-klein-9b-q8
# shellcheck disable=SC1091
. "$MUX_HOME/railway.env"
GW="${MUX_GATEWAY_URL:-https://mux-production-0b55.up.railway.app}"
gw() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_GATEWAY_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$GW/api/admin$2"; }
api GET /models | js 'process.exit(j.some(m=>m.id==="'"$MODEL"'")?0:1)' || { echo "✗ $MODEL is not on this Mac: ./deploy/images.sh --q4 --keep first"; exit 1; }
T=$(api GET /tenants | js 'const t=j.find(t=>t.id==="gateway-railway");if(!t)throw new Error("no tenant gateway-railway here");if(t.allowed.some(x=>!x.startsWith("+"))&&!t.allowed.includes("'"$MODEL"'"))console.log(JSON.stringify({allowed:[...t.allowed,"'"$MODEL"'"]}))')
if [ -n "$T" ]; then api PUT /tenants/gateway-railway "$T" >/dev/null; echo "  this Mac: gateway-railway may use $MODEL"; fi
i=0; until gw GET /models | js 'process.exit(j.some(m=>m.id==="mac-studio/'"$MODEL"'"&&m.enabled)?0:1)' 2>/dev/null; do
  i=$((i + 5)); [ $i -lt 180 ] || { echo "✗ the gateway has not synced mac-studio/$MODEL yet: run again in a minute"; exit 1; }; sleep 5; done
echo "  Railway sees mac-studio/$MODEL"
gw PUT /routes/image-9b '{"kind":"image","strategy":"priority","description":"Text to image with FLUX.2 klein 9B (non-commercial licence), 4 steps; takes LoRAs trained on the klein Base 9B","candidates":["mac-studio/'"$MODEL"'"]}' >/dev/null
gw PUT /routes/image-edit-9b '{"kind":"image","strategy":"priority","description":"Edits with FLUX.2 klein 9B (non-commercial licence), 4 steps; takes LoRAs trained on the klein Base 9B","candidates":["mac-studio/'"$MODEL"'"]}' >/dev/null
echo "  Railway: routes image-9b, image-edit-9b → mac-studio/$MODEL"
for tenant in ${K9_TENANTS:-thread}; do
  gw GET /tenants | js 'const t=j.find(t=>t.id==="'"$tenant"'");if(!t){console.log("  (no tenant '"$tenant"' on Railway)");return}const r=t.allowed.some(x=>!x.startsWith("+"));console.log("  Railway: "+t.id+(r?(t.allowed.includes("image-9b")?" lists image-9b":" has a route list without image-9b: add it if wanted"):" may use every non-opt-in route, image-9b included"))'
done
echo "✓ Railway: klein 9B routed"
