#!/bin/sh
# Klein Anatomy / Quality Fixer (l226, Civitai model 2324991): a slider LoRA for FLUX.2 [klein] that corrects anatomy
# (hands, fingers, limbs); weight 2.0 keeps the seed and fixes minor glitches (its author: 3.0 fixes more; mux allows 2).
# Owner, 2026-12-29: "we need to use tiny hands in some way" (TinyHands, the one 9B hand LoRA found, is gone from Hugging
# Face; this is the hand/anatomy LoRA klein has). Licence (Civitai's flags, 2026-12-29): commercial use of images, rent
# and sale allowed, derivatives allowed, no credit required, a different licence allowed. Not adult. Two files, pinned:
#   klein-anatomy-4b  version 2617474 "Klein 4B"         klein4B_slider_anatomy.safetensors (11 MB)  sha256 e035a00e…
#   klein-anatomy-9b  version 2615554 "Klein 9B v1.5"    klein_slider_anatomy.safetensors (20 MB)    sha256 2076ad1e…
# Shared to the tenant `owner` (and any tenant the admin adds later), default strength 2.0.
#   ./deploy/klein-anatomy.sh --install | --check
# mux-lane: light
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
# shellcheck disable=SC1091
. "$MUX_HOME/mux.env"
MUX="http://127.0.0.1:${MUX_PORT:-7070}/api/admin"
LIC="Civitai licence flags (2026-12-29): images may be used commercially, rent and sale allowed, derivatives allowed, no credit required, a different licence allowed"
CREDIT="l226, Klein Anatomy / Quality Fixer (civitai.com/models/2324991)"
show() { api GET /loras | js 'for(const l of (j.data||j).filter(l=>/^klein-anatomy-/.test(l.id)))console.log("  "+l.id+": "+l.status+" · "+(l.family||"")+(l.error?" ("+l.error+")":""))'; }
case "${1:---check}" in
--check) show ;;
--install)
  add() {
    body=$(ID="$1" V="$2" SHA="$3" NAME="$4" LIC="$LIC" CREDIT="$CREDIT" node -e 'console.log(JSON.stringify({url:"https://civitai.com/api/download/models/"+process.env.V,id:process.env.ID,name:process.env.NAME,licence:process.env.LIC,credit:process.env.CREDIT,sha256:process.env.SHA,default_scale:2,kind:"other",tenants:["owner"],notes:"anatomy slider; 2.0 fixes minor glitches and keeps the seed (owner 2026-12-29, for Elin)"}))')
    api POST /loras "$body" >/dev/null && echo "  asked for $1" || echo "  ✗ $1 refused"
  }
  add klein-anatomy-4b 2617474 e035a00e66790d203f93eb714fa57f768847f316fa5810758dc563fd093a4eb9 "Klein Anatomy Fixer (4B)"
  add klein-anatomy-9b 2615554 2076ad1ea2de379901a2786466fac62ed2810e3d3738001a89f8be587928943c "Klein Anatomy Fixer (9B v1.5)"
  i=0; while api GET /loras | js 'process.exit((j.data||j).some(l=>/^klein-anatomy-/.test(l.id)&&l.status==="fetching")?0:1)'; do i=$((i+1)); [ $i -lt 60 ] || break; sleep 5; done
  show ;;
*) echo "--install or --check"; exit 2 ;;
esac
