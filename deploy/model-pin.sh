#!/bin/sh
# Pin or unpin a model on this Mac, and optionally unload it now. A pinned model is never unloaded by the memory
# governor, so a job that needs the room (a klein Base 9B LoRA training needs ~64 GB + 10 GB free) waits for ever.
#   ./deploy/model-pin.sh qwen3.6-35b-a3b off --unload   unpin, and unload it now if it is idle
#   ./deploy/model-pin.sh qwen3.6-35b-a3b on             pin it again (it loads on its next request)
# Unpinning or unloading the owner's everyday chat model is the owner's call each time.
# mux-lane: light
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
ID=${1:?model id}; WANT=${2:?on or off}; NOW=${3:-}
case "$WANT" in
  on) P=true ;; off) P=false ;;
  disable|enable)   # offline: not routed to and not loaded on demand (enable brings it back; pinning is left as it is)
    E=$([ "$WANT" = enable ] && echo true || echo false)
    api GET /models | js 'process.exit(j.some(m=>m.id==="'"$ID"'")?0:1)' || { echo "✗ no model $ID on this Mac"; exit 1; }
    api PATCH "/models/$ID" '{"enabled":'"$E"'}' >/dev/null; echo "  $ID enabled: $E"
    [ "$E" = false ] && { r=$(api POST "/memory/unload/$ID" '{}' || api POST "/models/$ID/unload" '{}' || true); echo "  unload: ${r:-no answer}"; }
    echo "✓ done"; exit 0 ;;
  *) echo "✗ second argument is on, off, disable or enable"; exit 1 ;;
esac
api GET /models | js 'process.exit(j.some(m=>m.id==="'"$ID"'")?0:1)' || { echo "✗ no model $ID on this Mac"; exit 1; }
api PATCH "/models/$ID" '{"pinned":'"$P"'}' >/dev/null
echo "  $ID pinned: $P"
if [ "$NOW" = "--unload" ]; then
  r=$(api POST "/memory/unload/$ID" '{}' || true); echo "  unload: ${r:-no answer}"
fi
echo "✓ done"
