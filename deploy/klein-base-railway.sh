#!/bin/sh
# Railway's route image-base → mac-studio/flux2-klein-base-4b (FLUX.2 klein Base 4B, Apache-2.0, undistilled: 50 steps
# with CFG 4; draws LoRAs trained on the Base 4B on the model they were trained on, docs/lora-training.md). Needs the model
# on this Mac (./deploy/images.sh --q4 --keep, with the Base's weights from ./deploy/lora-training.sh --setup-base) and
# Railway's mux on main. Owner's go: 2026-12-30 ("Add the model then"). Routes only: no Railway code deploy.
#   ./deploy/klein-base-railway.sh
# mux-lane: light
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
MODEL=flux2-klein-base-4b
# shellcheck disable=SC1091
. "$MUX_HOME/railway.env"
GW="${MUX_GATEWAY_URL:-https://mux-production-0b55.up.railway.app}"
gw() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_GATEWAY_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$GW/api/admin$2"; }
api GET /models | js 'process.exit(j.some(m=>m.id==="'"$MODEL"'")?0:1)' || { echo "✗ $MODEL is not on this Mac: ./deploy/images.sh --q4 --keep first"; exit 1; }
T=$(api GET /tenants | js 'const t=j.find(t=>t.id==="gateway-railway");if(!t)throw new Error("no tenant gateway-railway here");if(t.allowed.some(x=>!x.startsWith("+"))&&!t.allowed.includes("'"$MODEL"'"))console.log(JSON.stringify({allowed:[...t.allowed,"'"$MODEL"'"]}))')
if [ -n "$T" ]; then api PUT /tenants/gateway-railway "$T" >/dev/null; echo "  this Mac: gateway-railway may use $MODEL"; fi
i=0; until gw GET /models | js 'process.exit(j.some(m=>m.id==="mac-studio/'"$MODEL"'"&&m.enabled)?0:1)' 2>/dev/null; do
  i=$((i + 5)); [ $i -lt 180 ] || { echo "✗ the gateway has not synced mac-studio/$MODEL yet: run again in a minute"; exit 1; }; sleep 5; done
echo "  Railway sees mac-studio/$MODEL ($(gw GET /models | js 'const m=j.find(m=>m.id==="mac-studio/'"$MODEL"'");console.log("lora_family "+((m.caps||{}).lora_family||"none"))'))"
gw PUT /routes/image-base '{"kind":"image","strategy":"priority","description":"Text to image on FLUX.2 klein Base 4B (Apache-2.0, undistilled): 50 steps, CFG 4 (guidance 1–10), ~1–2 min; takes LoRAs trained on the Base 4B","candidates":["mac-studio/'"$MODEL"'"]}' >/dev/null
echo "  Railway: route image-base → mac-studio/$MODEL"
for tenant in ${B4_TENANTS:-thread}; do
  gw GET /tenants | js 'const t=j.find(t=>t.id==="'"$tenant"'");if(!t){console.log("  (no tenant '"$tenant"' on Railway)");return}const r=t.allowed.some(x=>!x.startsWith("+"));console.log("  Railway: "+t.id+(r?(t.allowed.includes("image-base")?" lists image-base":" has a route list without image-base: add it if wanted"):" may use every non-opt-in route, image-base included"))'
done
echo "✓ Railway: klein Base 4B routed (image-base)"
