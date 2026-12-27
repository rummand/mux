#!/bin/sh
# Cold storage on this Mac (docs/cold-storage.md): model folders nobody has asked for in an hour go to the external drive
# and come back when one of their models is asked for. This builds mux, restarts it at a moment with no request in
# flight, tells it which folders each launchd model server needs (only its plist knows), which models never go out,
# and prints what it would send out first.
#   ./deploy/cold-storage.sh             all of it
#   ./deploy/cold-storage.sh --no-auto   the same, with the automatic moves off (moves only through the admin API)
# Run it from a tree on main (git pull --ff-only first). Keys and tokens are never printed.
# mux-lane: gpu (it restarts mux)
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MUX_HOME="$HOME/.mux"
M="$MUX_HOME/models"
AUTO=true
for a in "$@"; do case "$a" in --no-auto) AUTO=false ;; *) echo "unknown flag $a"; exit 2 ;; esac; done
[ "$(uname -s)" = Darwin ] || { echo "Run this on the Mac."; exit 2; }
. "$MUX_HOME/mux.env"
LOCAL="http://127.0.0.1:${MUX_PORT:-7070}"
api() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$LOCAL/api/admin$2"; }
U="gui/$(id -u)"
DRIVE=/Volumes/PortableSSD

echo "→ the drive: $DRIVE"
[ -d "$DRIVE" ] || { echo "✗ $DRIVE is not connected"; exit 1; }
[ "$(stat -f %d "$DRIVE")" != "$(stat -f %d "$M")" ] || { echo "✗ $DRIVE is on the internal disk (not mounted?)"; exit 1; }
df -h "$DRIVE" | tail -1 | awk '{print "  " $4 " free of " $2}'

echo "→ mux: build, then restart with no request in flight"
(cd "$ROOT" && npm run build >/dev/null) || { echo "✗ npm run build"; exit 1; }
i=0
until api GET /system | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const n=Object.values(JSON.parse(s).inflight||{}).reduce((a,b)=>a+b,0);process.exit(n?1:0)})"; do
  i=$((i + 1)); [ $i -lt 300 ] || { echo "  still busy after 5 minutes: restarting anyway"; break; }; sleep 1
done
launchctl kickstart -k "$U/com.mux.server"
i=0; until api GET /storage >/dev/null 2>&1; do i=$((i + 1)); [ $i -lt 60 ] || { echo "✗ mux did not come back with cold storage (is this tree on main?)"; exit 1; }; sleep 2; done
echo "  mux is back, with cold storage"

echo "→ settings: automatic moves $AUTO; never out: the models used every day and the voice"
api PATCH /settings "{\"coldStorageAuto\":$AUTO,\"coldStorageDir\":\"$DRIVE/mux-cold\",\"coldKeepInternal\":[\"qwen3.6-35b-a3b\",\"bge-m3\",\"arch-router\",\"qwen3.5-0.8b\",\"laya-gguf\",\"flux2-klein-4b-q4\",\"whisper\",\"musetalk-1.5-mlx\",\"minicpm-o-4.5\"]}" >/dev/null

# The launchd model servers' folders, from their plists (deploy/*.sh). A model mux runs itself (llama.cpp) needs no line:
# its path says. A folder two models share (wan2.1-vace-1.3b-diffusers: the VACE model and the camera model's T5) goes
# out only when neither is wanted.
echo "→ the model servers' folders"
while read -r model folders; do
  [ -n "$model" ] || continue
  # the add-ons deploy/must-haves.sh and nice-to-haves.sh registered for this model stay in its list
  [ -f "$MUX_HOME/folders-extra/$model" ] && folders="$folders $(grep -v '^#' "$MUX_HOME/folders-extra/$model" | xargs -n1 basename 2>/dev/null | tr '\n' ' ')"
  paths=""; for f in $folders; do [ -e "$M/$f" ] || [ -e "$DRIVE/mux-cold/$f" ] || { echo "  $model: $f is on neither disk, left out"; continue; }; paths="$paths${paths:+,}\"$M/$f\""; done
  [ -n "$paths" ] || continue
  api PUT /storage/folders "{\"model\":\"$model\",\"paths\":[$paths]}" >/dev/null && echo "  $model: $folders"
done <<EOF
ideogram-4.6-dev-fp8 ideogram-4.6-dev-fp8
qwen-image-2.1-q8 qwen-image-2.1-mflux-q8
flux3-image-klein-q8 flux-3-image-klein-mflux-q8
flux2-klein-4b-q4 flux2-klein-4b-mflux-q4
chroma1-hd chroma1-hd-sdcpp
mapanything-apache map-anything-apache
depth-pro depth-pro
wan2.1-vace-1.3b wan2.1-vace-1.3b-diffusers
lingbot-world-v2-1.3b lingbot-world-v2-1.3b-causal-fast wan2.1-assets wan2.1-vace-1.3b-diffusers
ltx-2.3-22b ltx-2.3-mlx-q8 gemma-3-12b-it-4bit-mlx ltx-2.3-ic-lora-union-control
ltx-2.5-22b ltx-2.5-mlx-q8 ltx-2.5-ic-lora-layout-to-render
minimax-h3-singularity-v2 minimax-h3-singularity-v2-ref2va-mlx-8bit
fasth3-omni-8step fasth3-omni-8step-v1-mlx-4bit-lowmem
minimax-h3-base-ref2va minimax-h3-ref2va-mlx-8bit
minimax-h3-singularity-v3 minimax-h3-singularity-v3-mlx-8bit minimax-h3-ref2va-mlx-8bit
musetalk-1.5-mlx musetalk-1.5-mlx-q8
whisper whisper
EOF

echo "→ a first look (sizes measured), then what goes out first"
api POST /storage/tick >/dev/null || true   # the startup look may be under way: the listing below is what counts
api GET /storage | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);
  console.log('  internal disk: '+j.internal_free_gb+' GB free; drive: '+(j.drive.online?j.drive.free_gb+' GB free':'not connected'));
  const gb=(b)=>(b/1024**3).toFixed(1);
  console.log('  folders known: '+j.folders.length+' ('+gb(j.folders.reduce((a,f)=>a+f.bytes,0))+' GB)');
  for (const p of j.plan.out) console.log('  out: '+p.path.split('/').pop()+' ('+p.gb.toFixed(1)+' GB): '+p.why);
  for (const m of j.moving) console.log('  moving now: '+m.path.split('/').pop()+' '+m.dir+' ('+m.phase+')');
  if (!j.plan.out.length) console.log('  nothing to send out now');})"
echo "✓ cold storage on: one folder at a time goes out every 5 minutes while there are any; follow it with GET /api/admin/storage"
