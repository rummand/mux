#!/bin/sh
# Learned movement for Thread's Character Studio (owner, 2026-12-26: "1, CMU and 2 and find and learn from YouTube
# videos, all part of something you can do in the Character Studio in Thread"). docs/motion.md has the long form:
# sources, licences, the retarget and what was measured.
#   ./deploy/motion.sh --fetch [all]     the CMU Graphics Lab Motion Capture Database in Bruce Hahne's BVH release
#                                        (the una-dinosauria/cmu-mocap mirror) to the external drive: its index and
#                                        READMEFIRST, and the clips the library's tags name; `all` clones every clip
#                                        (about 1 GB, shallow); prints the licence lines and the index's size
#   ./deploy/motion.sh --search WORDS    the library's best matches for a few words (e.g. catwalk)
#   ./deploy/motion.sh --walk [ID] [k=v…]  a CMU clip (default cmu-142_18) retargeted onto the Performer's MakeHuman
#                                        body (walk_elin.json's macros) walking toward the dolly camera through the
#                                        grey pavilion room, Eevee clay, 1344x768; the mp4 and a contact sheet come
#                                        back base64 in the log (B64-BEGIN/B64-END, SHEET-BEGIN/SHEET-END); k=v sets a
#                                        job key (rate=1.2, seconds=5, view=side, samples=16, lens=35)
# Downloads go to the external drive (owner's rule); converted clips and renders under ~/.mux/motion. Nothing about a
# clip or a video is logged beyond counts. Never unloads or restarts anything.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MUX_HOME="$HOME/.mux"
BLENDER="${MUX_SCENE_BLENDER:-/Applications/Blender.app/Contents/MacOS/Blender}"
DRIVE="${MUX_COLD_DRIVE:-/Volumes/PortableSSD}"
COLD="$DRIVE/mux-cold"
CMU="${MUX_MOTION_CMU:-$COLD/motion/cmu-mocap}"
MIRROR="https://raw.githubusercontent.com/una-dinosauria/cmu-mocap/master"
REPO="https://github.com/una-dinosauria/cmu-mocap.git"
WORKS="$MUX_HOME/motion"
PY="$(command -v python3.12 || command -v python3)"
TOOL="$ROOT/server/rig/motion_tool.py"
mkdir -p "$WORKS"
drive_online() { [ -d "$COLD" ] && [ "$(stat -f %d "$DRIVE")" != "$(stat -f %d /)" ]; }

fetch_one() {  # fetch_one cmu-142_18 → the BVH on the drive (if missing)
  rel=$("$PY" -I -c "import sys;sys.path.insert(0,'$ROOT/server/rig');import motion_lib as M;print(M.cmu_path('$1'))")
  f="$CMU/$rel"
  [ -s "$f" ] && return 0
  drive_online || { echo "✗ the external drive ($DRIVE) is not connected: every download goes to it"; exit 1; }
  mkdir -p "$(dirname "$f")"
  curl -sfL -o "$f.part" "$MIRROR/$rel" && mv "$f.part" "$f" || { rm -f "$f.part"; echo "✗ could not fetch $1"; exit 1; }
}

case "${1:-}" in
--fetch)
  drive_online || { echo "✗ the external drive ($DRIVE) is not connected: every download goes to it"; exit 1; }
  mkdir -p "$CMU"
  if [ "${2:-}" = all ]; then
    if [ -d "$CMU/.git" ]; then echo "  the mirror is already cloned: $CMU"
    else
      T="$CMU.clone"; rm -rf "$T"
      echo "→ cloning every clip (shallow) to the drive"
      git clone -q --depth 1 "$REPO" "$T" && cp -Rn "$CMU/." "$T/" 2>/dev/null; rm -rf "$CMU" && mv "$T" "$CMU"
    fi
  fi
  for f in READMEFIRST.txt cmu-mocap-index-text.txt; do
    [ -s "$CMU/$f" ] || curl -sfL -o "$CMU/$f" "$MIRROR/$f"
  done
  "$PY" -I "$TOOL" index "$CMU/cmu-mocap-index-text.txt" "$WORKS/cmu-index.json" | sed 's/^/  index: /'
  echo "→ the licence, as the release states it"
  sed -n '/^USAGE RIGHTS:/,/NSF EIA-0196217/p' "$CMU/READMEFIRST.txt" | sed 's/^/  /'
  echo "→ the clips the library's tags name"
  for id in $("$PY" -I -c "import sys;sys.path.insert(0,'$ROOT/server/rig');import motion_lib as M;print(' '.join(sorted({'cmu-'+k for v in M.TAGS.values() for k in v})))"); do
    fetch_one "$id"
  done
  echo "  $(find "$CMU/data" -name '*.bvh' 2>/dev/null | wc -l | tr -d ' ') clips on the drive ($(du -sh "$CMU" | cut -f1))"
  exit 0 ;;
--search)
  shift
  [ -s "$WORKS/cmu-index.json" ] || { echo "✗ no index: run ./deploy/motion.sh --fetch"; exit 1; }
  "$PY" -I "$TOOL" search "$WORKS/cmu-index.json" "$@" | sed 's/^/  /'
  exit 0 ;;
--walk)
  shift
  ID=cmu-142_18
  case "${1:-}" in cmu-*) ID=$1; shift ;; esac
  [ -x "$BLENDER" ] || { echo "✗ no Blender at $BLENDER"; exit 1; }
  "$BLENDER" -b --command extension list 2>/dev/null | grep -qi mpfb || { echo "✗ MPFB is not in Blender: run ./deploy/face-rig.sh --render once"; exit 1; }
  fetch_one "$ID"
  rel=$("$PY" -I -c "import sys;sys.path.insert(0,'$ROOT/server/rig');import motion_lib as M;print(M.cmu_path('$ID'))")
  WORK="$WORKS/walk-$(date +%Y%m%d-%H%M%S)"; mkdir -p "$WORK/frames"
  RATE=1.0 SECS=5
  for kv in "$@"; do case "$kv" in rate=*) RATE=${kv#rate=} ;; seconds=*) SECS=${kv#seconds=} ;; esac; done
  echo "→ $ID: the straightest walking stretch of ${SECS} s, rate $RATE"
  "$PY" -I "$TOOL" clip "$CMU/$rel" "$WORK/clip.json" --id "$ID" --walk --seconds "$SECS" --rate "$RATE" | sed 's/^/  /'
  "$PY" -I - "$ROOT/server/rig/walk_elin.json" "$WORK" "$@" <<'EOF'
import json, sys
j = json.load(open(sys.argv[1])); w = sys.argv[2]
j.update(out=w + "/frames/", clip=w + "/clip.json")
for kv in sys.argv[3:]:
    k, v = kv.split("=", 1)
    try: v = json.loads(v)
    except ValueError: pass
    j[k] = v
json.dump(j, open(w + "/job.json", "w"))
EOF
  t0=$(date +%s)
  "$BLENDER" -b -noaudio --python "$ROOT/server/rig/render_walk.py" -- "$WORK/job.json" 2>&1 | grep -E '^MUX|Error|Traceback|line [0-9]' | grep -v '^MUX posed' | sed 's/^MUX /  /' | head -40 > "$WORK/notes.txt"
  cat "$WORK/notes.txt"
  n=$(ls "$WORK/frames" | wc -l | tr -d ' '); echo "  $n frames in $(( $(date +%s) - t0 )) s"
  [ "$n" -gt 0 ] || { echo "✗ no frames"; exit 1; }
  ffmpeg -v error -y -framerate 24 -i "$WORK/frames/f_%04d.png" -c:v libx264 -crf 20 -pix_fmt yuv420p -movflags +faststart "$WORK/walk.mp4"
  ffmpeg -v error -y -i "$WORK/walk.mp4" -vf "select='not(mod(n\,10))',scale=448:-2,tile=4x3" -frames:v 1 "$WORK/sheet.jpg"
  rm -rf "$WORK/frames"
  echo "  $(du -k "$WORK/walk.mp4" | cut -f1) kB → $WORK/walk.mp4"
  echo "B64-BEGIN"; base64 < "$WORK/walk.mp4" | fold -w 160; echo "B64-END"
  echo "SHEET-BEGIN"; base64 < "$WORK/sheet.jpg" | fold -w 160; echo "SHEET-END"
  echo "→ notes again (for the log's tail)"; cat "$WORK/notes.txt"
  exit 0 ;;
*)
  sed -n '2,20p' "$0"; exit 2 ;;
esac
