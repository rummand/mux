#!/bin/sh
# Walking a given path inside a room (owner, 2026-12-27: "Really need to figure out a library for this... respect the
# house... you can start from way back and go up, and you can turn around and go back again"). Motion matching
# (server/rig/locomotion.py, after Daniel Holden's orangeduck/Motion-Matching, MIT) over Bandai Namco's feminine walks
# and turns (CC BY-NC 4.0) and CMU subject 69's turn-arounds (free, with credit). docs/locomotion.md has the long form:
# the research, the choice, the licences and what was measured.
#   ./deploy/locomotion.sh --fetch     the takes to the external drive (Bandai Namco dataset-2 feminine and normal walk
#                                      and walk-turn takes with its README and LICENCE; CMU 69_06–69_15 through
#                                      motion.sh's mirror), copied into ~/.mux/motion/locomotion/src
#   ./deploy/locomotion.sh --build     the matching databases (db-feminine.json, db-normal.json) in ~/.mux/motion/locomotion
#   ./deploy/locomotion.sh --test      the unit tests (locomotion, scene checks, motion_lib), the real database's too
#   ./deploy/locomotion.sh --prove [12|34|both] [k=v…]  walk_path on the Performer in a plain 12 × 3.2 × 2.7 m room
#                                      with glass on one side: the pavilion's path (x −3.2 → 5.0 at plan z 0.3), 12 s
#                                      (one turn) and/or 34 s (back and forth twice). The scene is read back and checked
#                                      first (room, path ≥ 0.6 m from the walls, framing 60–70 %, feet on the floor, no
#                                      surface through another; server/scene/scene_checks.py) and nothing renders if a
#                                      check fails. Shaped by the env ACT_BODY_SHAPE (JSON {macros}; never printed), else
#                                      walk_elin.json. The mp4, contact sheet, top-down trace and measure.json come back
#                                      base64 (P<n>-MP4/-SHEET/-TOP/-MEASURE BEGIN/END). k=v sets a job key (engine=,
#                                      samples=, size=, percent=)
#   ./deploy/locomotion.sh --all [12|34|both] [k=v…]  --fetch, --build, --test and --prove in one job
# Downloads go to the external drive (owner's rule); sources, databases and renders under ~/.mux/motion/locomotion.
# Nothing here unloads or restarts a model or the gateway.
# mux-lane: gpu; --fetch=download
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MUX_HOME="$HOME/.mux"
BLENDER="${MUX_SCENE_BLENDER:-/Applications/Blender.app/Contents/MacOS/Blender}"
DRIVE="${MUX_COLD_DRIVE:-/Volumes/PortableSSD}"
COLD="$DRIVE/mux-cold"
HERE="${MUX_LOCOMOTION_DIR:-$MUX_HOME/motion/locomotion}"
SRC="$HERE/src"
DRV="$COLD/motion/locomotion"
BN="$COLD/motion/bandai-namco"            # where motion.sh --fetch-styles keeps Bandai Namco's files
BNRAW="https://raw.githubusercontent.com/BandaiNamcoResearchInc/Bandai-Namco-Research-Motiondataset/master"
CMURAW="https://raw.githubusercontent.com/una-dinosauria/cmu-mocap/master/data/069"
PY="$(command -v python3.12 || command -v python3)"
mkdir -p "$HERE"
drive_online() { [ -d "$COLD" ] && [ "$(stat -f %d "$DRIVE")" != "$(stat -f %d /)" ]; }
get() {  # get URL FILE: once, to the drive
  [ -s "$2" ] && return 0
  mkdir -p "$(dirname "$2")"
  curl -sfL -m 120 -o "$2.part" "$1" && mv "$2.part" "$2" || { rm -f "$2.part"; echo "✗ could not fetch $(basename "$2")"; exit 1; }
}

case "${1:-}" in
--all)
  shift
  sh "$0" --fetch && sh "$0" --build && sh "$0" --test && exec sh "$0" --prove "$@" ;;
--fetch)
  drive_online || { echo "✗ the external drive ($DRIVE) is not connected: every download goes to it"; exit 1; }
  D2="Bandai-Namco-Research-Motiondataset-2"
  echo "→ Bandai Namco Research Motion Dataset 2 (CC BY-NC 4.0): walks and walk-turns, feminine and normal, to the drive"
  get "$BNRAW/README.md" "$BN/README.md"
  get "$BNRAW/dataset/$D2/LICENSE" "$BN/$D2/LICENSE"
  n=0
  for style in feminine normal; do
    for i in 01 02 03 04 05 06 07 08 09 10 11 12; do
      f="dataset-2_walk_${style}_0$i.bvh"; get "$BNRAW/dataset/$D2/data/$f" "$BN/$D2/data/$f"; n=$((n + 1))
    done
    for side in left right; do
      for i in 1 2 3 4 5 6 7 8; do
        f="dataset-2_walk-turn-${side}_${style}_00$i.bvh"; get "$BNRAW/dataset/$D2/data/$f" "$BN/$D2/data/$f"; n=$((n + 1))
      done
    done
  done
  head -1 "$BN/$D2/LICENSE" | sed 's/^/  licence: /'
  echo "  $n Bandai Namco takes on the drive"
  echo "→ CMU Graphics Lab Motion Capture Database, subject 69 (walk and turn, repeated), 69_06–69_15, to the drive"
  for i in 06 07 08 09 10 11 12 13 14 15; do get "$CMURAW/69_$i.bvh" "$DRV/cmu/69_$i.bvh"; done
  echo "  licence: free for any use; credit \"The data used in this project was obtained from mocap.cs.cmu.edu.\""
  echo "→ copied into $SRC"
  mkdir -p "$SRC/bandai-2" "$SRC/cmu"
  cp "$BN/$D2/data/"dataset-2_walk*_feminine_*.bvh "$BN/$D2/data/"dataset-2_walk*_normal_*.bvh "$SRC/bandai-2/"
  cp "$BN/$D2/LICENSE" "$SRC/bandai-2/LICENSE"
  cp "$DRV/cmu/"69_*.bvh "$SRC/cmu/"
  echo "  $(ls "$SRC/bandai-2" | grep -c bvh) + $(ls "$SRC/cmu" | grep -c bvh) takes"
  exit 0 ;;
--build)
  [ -d "$SRC/bandai-2" ] || { echo "✗ no sources: run ./deploy/locomotion.sh --fetch"; exit 1; }
  for style in feminine normal; do
    t0=$(date +%s)
    "$PY" -I - "$ROOT/server/rig" "$SRC" "$HERE/db-$style.json" "$style" <<'EOF'
import sys
sys.path.insert(0, sys.argv[1])
import locomotion as LM
db = LM.build_db(sys.argv[2], sys.argv[4])
LM.save_db(db, sys.argv[3])
kinds = {}
for t in db["takes"]:
    kinds[t["kind"]] = kinds.get(t["kind"], 0) + 1
print("  %s: %d frames from %d takes %s" % (sys.argv[4], len(db["frames"]), len(db["takes"]), kinds))
EOF
    echo "  $(du -h "$HERE/db-$style.json" | cut -f1) in $(( $(date +%s) - t0 )) s → $HERE/db-$style.json"
  done
  exit 0 ;;
--test)
  for t in server/rig/test_locomotion.py server/scene/test_scene_checks.py server/rig/test_motion_lib.py; do
    echo "→ $t"
    MUX_LOCOMOTION_DB="$HERE/db-feminine.json" "$PY" -I "$ROOT/$t" 2>&1 | tail -3 | sed 's/^/  /'
  done
  exit 0 ;;
--prove)
  shift
  WHICH=both; case "${1:-}" in 12|34|both) WHICH=$1; shift ;; esac
  [ -x "$BLENDER" ] || { echo "✗ no Blender at $BLENDER"; exit 1; }
  "$BLENDER" -b --command extension list 2>/dev/null | grep -qi mpfb || { echo "✗ MPFB is not in Blender: run ./deploy/face-rig.sh --render once"; exit 1; }
  [ -s "$HERE/db-feminine.json" ] || { echo "✗ no database: run ./deploy/locomotion.sh --fetch then --build"; exit 1; }
  case $WHICH in 12) RUNS=12 ;; 34) RUNS=34 ;; *) RUNS="12 34" ;; esac
  ALL="$HERE/prove-$(date +%Y%m%d-%H%M%S)"; mkdir -p "$ALL"; k=0
  for secs in $RUNS; do
    k=$((k + 1)); WORK="$ALL/walk-${secs}s"; mkdir -p "$WORK/frames"
    "$PY" -I - "$ROOT/server/rig/walk_elin.json" "$WORK" "$secs" "$HERE/db-feminine.json" "$@" <<'EOF'
import json, os, sys
base, w, secs, db = sys.argv[1:5]
macros = json.load(open(base)).get("macros", {})
shape = os.environ.get("ACT_BODY_SHAPE")
if shape:
    macros = json.loads(shape).get("macros", macros)          # never printed
j = {"out": w + "/frames/", "macros": macros, "engine": "eevee", "size": "1344x768", "fps": 30,
     "walk_path": {"waypoints": [[-3.2, -0.3], [5.0, -0.3]], "seconds": float(secs), "db_path": db}}
for kv in sys.argv[5:]:
    k, v = kv.split("=", 1)
    try: v = json.loads(v)
    except ValueError: pass
    j[k] = v
json.dump(j, open(w + "/job.json", "w"))
print("  job: %s s, engine %s, %d macros%s" % (secs, j["engine"], len(macros), " (from ACT_BODY_SHAPE)" if shape else ""))
EOF
    t0=$(date +%s)
    set +e
    "$BLENDER" -b -noaudio --python "$ROOT/server/rig/render_path.py" -- "$WORK/job.json" > "$WORK/blender.log" 2>&1
    rc=$?
    set -e
    grep -E '^MUX|Error|Traceback|SceneCheckFailed|line [0-9]' "$WORK/blender.log" | grep -v '^MUX frame' | sed 's/^MUX /  /' | cut -c1-600 | head -60 > "$WORK/notes.txt"
    cat "$WORK/notes.txt"
    n=$(ls "$WORK/frames" | grep -c '^f_.*png$' || true)
    echo "  blender exit $rc; $n frames in $(( $(date +%s) - t0 )) s"
    for f in clip.json body_feet.json measure.json; do [ -s "$WORK/frames/$f" ] && mv "$WORK/frames/$f" "$WORK/$f"; done
    [ -s "$WORK/clip.json" ] && "$PY" -I "$ROOT/server/rig/locomotion_viz.py" "$WORK/clip.json" "$WORK/top.png" --feet "$WORK/body_feet.json" >/dev/null
    if [ "$n" -gt 0 ]; then
      ffmpeg -v error -y -framerate 30 -i "$WORK/frames/f_%04d.png" -c:v libx264 -crf 20 -pix_fmt yuv420p -movflags +faststart "$WORK/walk.mp4"
      ffmpeg -v error -y -i "$WORK/walk.mp4" -vf "select='not(mod(n\,$((secs * 30 / 12))))',scale=448:-2,tile=4x3" -frames:v 1 "$WORK/sheet.jpg"
      rm -rf "$WORK/frames"
      echo "  $(du -k "$WORK/walk.mp4" | cut -f1) kB → $WORK/walk.mp4"
    else
      echo "✗ nothing rendered for the ${secs} s walk (a check failed or Blender stopped; notes above)"
    fi
    for part in MP4:walk.mp4 SHEET:sheet.jpg TOP:top.png MEASURE:measure.json; do
      tag=${part%%:*}; f="$WORK/${part#*:}"
      [ -s "$f" ] || continue
      echo "P$k-$tag-BEGIN ${secs}s"; base64 < "$f" | fold -w 160; echo "P$k-$tag-END"
    done
  done
  echo "→ notes again (for the log's tail)"; for f in "$ALL"/*/notes.txt; do echo "  $f"; grep -E 'check|walk_path|planted|exit' "$f" | head -20; done
  exit 0 ;;
*)
  sed -n '2,26p' "$0"; exit 1 ;;
esac
