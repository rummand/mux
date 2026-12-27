#!/bin/sh
# Read-only: list every model folder mux knows on the internal disk and the external drive, biggest first, with where it
# is, its size, when it was last used and the models that use it, and every folder on the drive that mux doesn't know.
# Deletes nothing. For the owner's question "What else could we delete" (2026-12-27).
# mux-lane: light
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
api GET /storage > /tmp/mux-storage.$$.json
node -e "const j=require('/tmp/mux-storage.$$.json');const gb=b=>(b/1024**3).toFixed(1);
console.log('internal: '+j.internal_free_gb+' GB free; drive: '+(j.drive.online?j.drive.free_gb+' GB free':'offline'));
console.log('fields: '+Object.keys(j.folders[0]||{}).join(','));
const now=Date.now();
for (const f of [...j.folders].sort((a,b)=>b.bytes-a.bytes)) {
  const used=f.lastUsed||f.last_used||f.usedAt||f.used_at; const ago=used?Math.round((now-new Date(used).getTime())/864e5)+'d':'never';
  console.log([gb(f.bytes)+' GB', f.where||f.location||f.state||'', ago, (f.path||'').split('/').pop(), (f.models||f.users||[]).join(' ')].join(' | '));
}" 
rm -f /tmp/mux-storage.$$.json
echo "== on the drive, not known to mux:"
if drive_online; then
  for d in "$COLD"/*; do n=$(basename "$d"); grep -q "$n" "$(dirname "$0")/cold-storage.sh" 2>/dev/null && continue; echo "  $(du -sh "$d" 2>/dev/null | awk '{print $1}') $n"; done | sort -h -r
fi
echo "== internal ~/.mux/models:"; du -sh "$M"/* 2>/dev/null | sort -h -r | head -25
