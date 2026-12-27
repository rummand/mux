#!/bin/sh
# mux-lane: gpu; --search=light
# Learned movement for Thread's Character Studio (owner, 2026-12-26: "1, CMU and 2 and find and learn from YouTube
# videos, all part of something you can do in the Character Studio in Thread"). docs/motion.md has the long form:
# sources, licences, the retarget and what was measured.
#   ./deploy/motion.sh --fetch [all|ID…] the CMU Graphics Lab Motion Capture Database in Bruce Hahne's BVH release
#                                        (the una-dinosauria/cmu-mocap mirror) to the external drive: its index and
#                                        READMEFIRST, and the clips the library's tags name; `all` clones every clip
#                                        (about 1 GB, shallow); prints the licence lines and the index's size
#   ./deploy/motion.sh --fetch-styles     professional walks to the drive and the library: Bandai Namco Research's
#                                        (CC BY-NC 4.0) and 100STYLE's (CC BY 4.0), the files motion_lib.STYLED names
#   ./deploy/motion.sh --walks ID[@rate][:k=v,…]…  each walk 5 s full-body on the Performer (ACT_BODY_SHAPE shapes her), every
#                                        mp4 back as W<n>-BEGIN/END and one comparison sheet (a row a walk)
#   ./deploy/motion.sh --search WORDS    the library's best matches for a few words (e.g. catwalk)
#   ./deploy/motion.sh --walk [ID] [k=v…]  a CMU clip (default cmu-142_18) retargeted onto the Performer's MakeHuman
#                                        body (walk_elin.json's macros) walking toward the dolly camera through the
#                                        grey pavilion room, Eevee clay, 1344x768; the mp4 and a contact sheet come
#                                        back base64 in the log (B64-BEGIN/B64-END, SHEET-BEGIN/SHEET-END); k=v sets a
#                                        job key (rate=1.2, seconds=5, view=side, samples=16, lens=35)
#   ./deploy/motion.sh --setup [--railway]  learning from video: the motion venv (~/.mux/motion/venv: MediaPipe, yt-dlp;
#                                        pip's cache on the drive), MediaPipe's pose model to the drive; the checks
#                                        without Blender; mux built and restarted with no request in flight and the
#                                        scene server reloaded once no job runs (the /v1/scenes/motions routes); then
#                                        a test: the newest --walk render learned back into a clip (counts and a side
#                                        by side sheet in the log). --railway: then Railway mux (deploy/scene-render.sh)
#   ./deploy/motion.sh --act [fixture=NAME] [k=v…]  a full-body acting take through this Mac's mux (POST /v1/scenes/
#                                        performances): server/rig/fixtures/NAME.json (default act_catwalk_smile, cmu-142_18
#                                        at 1.25 smiling; act_walk003_smile is bandai-2-walk-feminine-003 at 1.0, a soft
#                                        smile), a glance away and back to the camera, shaped by the env ACT_BODY_SHAPE (JSON
#                                        {macros, targets}; never printed) if set; k=v sets framing=, size=, quality=,
#                                        seconds=, motion=, rate=; reloads the scene server first (when no job runs); the mp4 and a
#                                        contact sheet come back base64 like --walk
#   ./deploy/motion.sh --film [seed=N]   the try-on haul in clay: three hand-keyed shots (film_lib) and the catwalk in the
#                                        dress, shaped by ACT_BODY_SHAPE, joined; the film as B64, each shot's sheet as W<n>
#   ./deploy/motion.sh --real [catwalk|haul] [samples=N] [seed=N]  takes in Thread's real pavilion (its geometry, camera A,
#                                        golden hour), Cycles with depth of field, motion blur and a held camera, shaded and
#                                        paper looks; catwalk keeps the shaded take's passes for ai_pass.py; haul adds the
#                                        three shots about the real sofa (docs/motion.md, "The real room")
#   ./deploy/motion.sh --youtube WORDS   YouTube's search for a few words through the venv's yt-dlp (no download)
# Downloads go to the external drive (owner's rule); converted clips and renders under ~/.mux/motion. Nothing about a
# clip or a video is logged beyond counts. --walk, --fetch and --search never unload or restart anything.
# mux-lane: gpu; --fetch=download, --fetch-styles=download, --search=light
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

LIB="$WORKS/cmu"   # what the scene server serves: copied in from the drive (a launchd agent can't read the drive unasked)
fetch_one() {  # fetch_one cmu-142_18 → the BVH on the drive (if missing), and a copy in the library
  rel=$("$PY" -I -c "import sys;sys.path.insert(0,'$ROOT/server/rig');import motion_lib as M;print(M.cmu_path('$1'))")
  f="$CMU/$rel"
  if [ ! -s "$f" ]; then
    drive_online || { echo "✗ the external drive ($DRIVE) is not connected: every download goes to it"; exit 1; }
    mkdir -p "$(dirname "$f")"
    curl -sfL -m 120 -o "$f.part" "$MIRROR/$rel" && mv "$f.part" "$f" || { rm -f "$f.part"; echo "✗ could not fetch $1"; exit 1; }
  fi
  [ -s "$LIB/$rel" ] || { mkdir -p "$(dirname "$LIB/$rel")"; cp "$f" "$LIB/$rel"; }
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
  shift
  if [ "${1:-}" = all ]; then
    echo "→ every clip copied into the library ($LIB)"
    mkdir -p "$LIB"; cp -Rn "$CMU/data" "$LIB/" 2>/dev/null || true
  else
    for id in "$@"; do case "$id" in cmu-*) fetch_one "$id"; echo "  $id in the library" ;; esac; done
  fi
  echo "→ the licence, as the release states it"
  sed -n '/^USAGE RIGHTS:/,/NSF EIA-0196217/p' "$CMU/READMEFIRST.txt" | sed 's/^/  /'
  echo "→ the clips the library's tags name"
  for id in $("$PY" -I -c "import sys;sys.path.insert(0,'$ROOT/server/rig');import motion_lib as M;print(' '.join(sorted({'cmu-'+k for v in M.TAGS.values() for k in v if k[0].isdigit()})))"); do
    fetch_one "$id"
  done
  echo "  $(find "$CMU/data" -name '*.bvh' 2>/dev/null | wc -l | tr -d ' ') clips on the drive ($(du -sh "$CMU" | cut -f1)); $(find "$LIB" -name '*.bvh' 2>/dev/null | wc -l | tr -d ' ') in the library ($(du -sh "$LIB" | cut -f1))"
  exit 0 ;;
--fetch-styles)
  # professional walks: Bandai Namco's (file by file from GitHub) and 100STYLE's (its zip, once) to the drive, then
  # the files motion_lib.STYLED names copied into the library ($WORKS/library) for the scene server
  drive_online || { echo "✗ the external drive ($DRIVE) is not connected: every download goes to it"; exit 1; }
  BN="$COLD/motion/bandai-namco"; ST="$COLD/motion/100style"; mkdir -p "$BN" "$ST"
  BNRAW="https://raw.githubusercontent.com/BandaiNamcoResearchInc/Bandai-Namco-Research-Motiondataset/master"
  echo "→ Bandai Namco Research Motion Dataset (CC BY-NC 4.0) to the drive"
  for f in README.md dataset/Bandai-Namco-Research-Motiondataset-1/LICENSE dataset/Bandai-Namco-Research-Motiondataset-2/LICENSE $("$PY" -I "$TOOL" styled-files bandai | sed 's|^|dataset/|'); do
    out="$BN/${f#dataset/}"; mkdir -p "$(dirname "$out")"
    [ -s "$out" ] || curl -sfL -o "$out" "$BNRAW/$f" || { echo "✗ could not fetch $f"; exit 1; }
  done
  head -1 "$BN/Bandai-Namco-Research-Motiondataset-1/LICENSE" | sed 's/^/  licence: /'
  echo "→ 100STYLE (CC BY 4.0, zenodo.org/records/8127870) to the drive: the zip once (1.4 GB)"
  if [ ! -s "$ST/100STYLE.zip" ]; then
    curl -sfL -o "$ST/100STYLE.zip.part" "https://zenodo.org/api/records/8127870/files/100STYLE.zip/content" && mv "$ST/100STYLE.zip.part" "$ST/100STYLE.zip" || { echo "✗ could not fetch 100STYLE"; exit 1; }
  fi
  ( cd "$ST" && unzip -q -o 100STYLE.zip "100STYLE/Dataset_List.csv" "100STYLE/Frame_Cuts.csv" $("$PY" -I "$TOOL" styled-files 100style) )
  echo "  $(du -sh "$ST/100STYLE.zip" | cut -f1) zip; $(find "$ST/100STYLE" -name '*.bvh' | wc -l | tr -d ' ') walks unpacked"
  echo "→ copied into the library ($WORKS/library)"
  mkdir -p "$WORKS/library/bandai-namco" "$WORKS/library/100style"
  cp -R "$BN/." "$WORKS/library/bandai-namco/"; cp -R "$ST/100STYLE" "$WORKS/library/100style/"
  echo "  $(find "$WORKS/library" -name '*.bvh' | wc -l | tr -d ' ') styled walks in the library"
  exit 0 ;;
--walks)
  # ./deploy/motion.sh --walks ID[@rate] …: each walk on the Performer (shaped by ACT_BODY_SHAPE, JSON {macros, targets},
  # never printed), 5 s full-body in the room; every mp4 back as W<n>-BEGIN/END and one sheet (a row a walk) as SHEET
  shift
  [ -x "$BLENDER" ] || { echo "✗ no Blender at $BLENDER"; exit 1; }
  ALL="$WORKS/walks-$(date +%Y%m%d-%H%M%S)"; mkdir -p "$ALL"; i=0; ROWS=
  for arg in "$@"; do
    i=$((i + 1)); KV=""; case "$arg" in *:*) KV=${arg#*:}; arg=${arg%%:*} ;; esac   # ID@rate:view=side,…
    ID=${arg%@*}; RATE=1.0; case "$arg" in *@*) RATE=${arg#*@} ;; esac
    WORK="$ALL/$i"; mkdir -p "$WORK/frames"
    echo "→ $i: $ID at rate $RATE"
    case "$ID" in
      cmu-*) fetch_one "$ID" >/dev/null; rel=$("$PY" -I -c "import sys;sys.path.insert(0,'$ROOT/server/rig');import motion_lib as M;print(M.cmu_path('$ID'))")
             "$PY" -I "$TOOL" clip "$CMU/$rel" "$WORK/clip.json" --id "$ID" --walk --seconds 5 --rate "$RATE" | sed 's/^/  /' ;;
      *) "$PY" -I "$TOOL" styled "$WORKS/library" "$ID" "$WORK/clip.json" --walk --seconds 5 --rate "$RATE" | sed 's/^/  /' ;;
    esac
    "$PY" -I - "$ROOT/server/rig/walk_elin.json" "$WORK" "$KV" <<'EOF'
import json, os, sys
j = json.load(open(sys.argv[1])); w = sys.argv[2]
j.update(out=w + "/frames/", clip=w + "/clip.json")
for kv in filter(None, sys.argv[3].split(",")):
    k, v = kv.split("=", 1)
    try: v = json.loads(v)
    except ValueError: pass
    j[k] = v
shape = os.environ.get("ACT_BODY_SHAPE")
if shape:
    sh = json.loads(shape); j["macros"] = sh.get("macros", j["macros"]); j["targets"] = sh.get("targets", {})
json.dump(j, open(w + "/job.json", "w"))
EOF
    "$BLENDER" -b -noaudio --python "$ROOT/server/rig/render_walk.py" -- "$WORK/job.json" 2>&1 | grep -E '^MUX (clip|arms|human)|Error|Traceback' | sed 's/^MUX /  /' | head -8
    n=$(ls "$WORK/frames" | wc -l | tr -d ' '); [ "$n" -gt 0 ] || { echo "✗ no frames for $ID"; continue; }
    ffmpeg -v error -y -framerate 24 -i "$WORK/frames/f_%04d.png" -c:v libx264 -crf 20 -pix_fmt yuv420p -movflags +faststart "$WORK/walk.mp4"
    ffmpeg -v error -y -i "$WORK/walk.mp4" -vf "select='not(mod(n\,15))',crop=iw/3:ih:iw/3:0,scale=-2:300,tile=8x1" -frames:v 1 "$WORK/row.png"
    rm -rf "$WORK/frames"; ROWS="$ROWS -i $WORK/row.png"
  done
  k=$(echo "$ROWS" | grep -o -- '-i' | wc -l | tr -d ' ')
  if [ "$k" -gt 1 ]; then ffmpeg -v error -y $ROWS -filter_complex "vstack=inputs=$k" -q:v 3 "$ALL/sheet.jpg"; else cp "$ALL"/*/row.png "$ALL/sheet.jpg"; fi
  j=0; for arg in "$@"; do j=$((j + 1)); [ -s "$ALL/$j/walk.mp4" ] || continue
    echo "W$j-BEGIN"; base64 < "$ALL/$j/walk.mp4" | fold -w 160; echo "W$j-END"; done
  echo "SHEET-BEGIN"; base64 < "$ALL/sheet.jpg" | fold -w 160; echo "SHEET-END"
  exit 0 ;;
--film)
  # ./deploy/motion.sh --film [seed=N]: the try-on haul (owner, 2026-12-27), clay only: three hand-keyed shots
  # (server/rig/film_lib.py: on the sofa talking about the dress, standing with it held against her, wearing it) and the
  # catwalk in it (bandai-2-walk-feminine-003), each rendered by render_walk.py on the Performer shaped by
  # ACT_BODY_SHAPE (never printed), joined with plain cuts; the film back as B64, each shot's sheet as W<n>
  shift
  [ -x "$BLENDER" ] || { echo "✗ no Blender at $BLENDER"; exit 1; }
  SEED=0; for kv in "$@"; do case "$kv" in seed=*) SEED=${kv#seed=} ;; esac; done
  ALL="$WORKS/film-$(date +%Y%m%d-%H%M%S)"; mkdir -p "$ALL"; LIST="$ALL/list.txt"; : > "$LIST"
  "$PY" -I "$TOOL" styled "$WORKS/library" bandai-2-walk-feminine-003 "$ALL/walk.json" --walk --seconds 5 --rate 1.0 | sed 's/^/  /'
  i=0
  for SHOT in haul-sit-talk haul-stand-hold haul-wear-turn haul-catwalk; do
    i=$((i + 1)); WORK="$ALL/$i"; mkdir -p "$WORK/frames"
    "$PY" -I - "$ROOT/server/rig/walk_elin.json" "$WORK" "$SHOT" "$SEED" "$ALL/walk.json" "$ROOT/server/rig" <<'PYEOF'
import json, os, sys
j = json.load(open(sys.argv[1])); w, shot, seed = sys.argv[2], sys.argv[3], int(sys.argv[4])
sys.path.insert(0, sys.argv[6]); import film_lib as FL
j.update(out=w + "/frames/", seed=seed, size="1344x768", fps=24, hair=["bun", "ponytail"])
if shot == "haul-catwalk":      # the catwalk in the dress, from in front of the sofa toward the camera
    keys, head, _ = FL.talk_face(5.0, 24, seed + 3, speech=[], smile=0.4)
    j.update(clip=sys.argv[5], room="haul", dress="worn", seconds=5, keys={str(k): v for k, v in keys.items()},
             head={str(k): v for k, v in head.items()})
else:
    j.update(shot=shot)
shape = os.environ.get("ACT_BODY_SHAPE")
if shape:
    sh = json.loads(shape); j["macros"] = sh.get("macros", j["macros"]); j["targets"] = sh.get("targets", {})
json.dump(j, open(w + "/job.json", "w"))
PYEOF
    echo "→ $i: $SHOT"; t0=$(date +%s)
    "$BLENDER" -b -noaudio --python "$ROOT/server/rig/render_walk.py" -- "$WORK/job.json" 2>&1 \
      | grep -E '^MUX (shot|clip|arms|human|outfit|dress|cloth|face)|Error|Traceback|line [0-9]' | sed 's/^MUX /  /' | head -14
    n=$(ls "$WORK/frames" | wc -l | tr -d ' '); echo "  $n frames in $(( $(date +%s) - t0 )) s"
    [ "$n" -gt 0 ] || { echo "✗ no frames for $SHOT"; exit 1; }
    ffmpeg -v error -y -framerate 24 -i "$WORK/frames/f_%04d.png" -c:v libx264 -crf 19 -pix_fmt yuv420p -movflags +faststart "$WORK/shot.mp4"
    ffmpeg -v error -y -i "$WORK/shot.mp4" -vf "select='not(mod(n\,12))',scale=448:-2,tile=4x4" -frames:v 1 "$WORK/sheet.jpg"
    rm -rf "$WORK/frames"; echo "file '$WORK/shot.mp4'" >> "$LIST"
  done
  ffmpeg -v error -y -f concat -safe 0 -i "$LIST" -c copy -movflags +faststart "$ALL/haul-clay.mp4"
  echo "  film: $(du -k "$ALL/haul-clay.mp4" | cut -f1) kB, $(ffprobe -v error -show_entries format=duration -of csv=p=0 "$ALL/haul-clay.mp4") s"
  for j in 1 2 3 4; do echo "  shot $j: $(ffprobe -v error -count_frames -select_streams v -show_entries stream=nb_read_frames -of csv=p=0 "$ALL/$j/shot.mp4") frames"; done
  echo "B64-BEGIN"; base64 < "$ALL/haul-clay.mp4" | fold -w 160; echo "B64-END"
  for j in 1 2 3 4; do echo "W$j-BEGIN"; base64 < "$ALL/$j/sheet.jpg" | fold -w 160; echo "W$j-END"; done
  exit 0 ;;
--real)
  # ./deploy/motion.sh --real [catwalk|haul] [samples=N] [seed=N] [seconds=N] [only=paper|wide] [anyway=1] (owner, 2026-12-27: "how do we get the
  # videos to be like the real world, and you to respect the interior of the house?", "we need to do 3d paper model,
  # make that look real", and of the first take: "respect the house... start from way back and go up, turn around and
  # go back again... the house is not infinity long"). Takes in Thread's own pavilion (server/rig/pavilion_scene.py:
  # its geometry, the bible's materials with Poly Haven's CC0 photographs, golden-hour sky), Cycles on the GPU with
  # depth of field, motion blur and a held camera's drift, in two looks: shaded (skin, hair, the long black shirt dress
  # with a belt, cloth) and paper (white card).
  # catwalk: bandai-2-walk-feminine-003 back and forth on the aisle the set leaves her (server/rig/walk_path.py: from
  # the partition to short of the glass end, 0.6 m clear of every wall and piece of furniture, a turn at each end),
  # followed by two cameras cut by distance (wide), and a medium shot from the glass end. Every take is read back
  # before it renders (server/scene/scene_checks.py) and refused if a check fails; checks.json beside it says why.
  # haul: the haul's three shots about the real sofa's seat, in both looks, joined with the catwalk of the same look.
  # Videos back as B64 (shaded wide) and W<n>.
  shift
  [ -x "$BLENDER" ] || { echo "✗ no Blender at $BLENDER"; exit 1; }
  WHAT=catwalk; SEED=0; SAMPLES=""; SECS=16; case "${1:-}" in catwalk|haul) WHAT=$1; shift ;; esac
  ONLY=""   # only=paper: the paper wide take alone (a first look; the passes and the medium shot wait)
  for kv in "$@"; do case "$kv" in seed=*) SEED=${kv#seed=} ;; samples=*) SAMPLES=${kv#samples=} ;; seconds=*) SECS=${kv#seconds=} ;; only=*) ONLY=${kv#only=} ;; anyway=1) export REAL_ANYWAY=1 ;; esac; done
  if [ "$WHAT" = catwalk ]; then ALL="$WORKS/real-$(date +%Y%m%d-%H%M%S)"; mkdir -p "$ALL"; ln -sfn "$ALL" "$WORKS/real-latest"
  else ALL="$(readlink "$WORKS/real-latest" 2>/dev/null || true)"; [ -n "$ALL" ] && [ -f "$ALL/shaded/take.mp4" ] || { echo "✗ run --real catwalk first"; exit 1; }; fi
  # the walk's and the turn's captures (Bandai Namco, CC BY-NC 4.0) and Poly Haven's photographs (CC0), to the drive once
  ASSETS="$COLD/pavilion-assets"
  if drive_online; then
    BN="$COLD/motion/bandai-namco"; BNRAW="https://raw.githubusercontent.com/BandaiNamcoResearchInc/Bandai-Namco-Research-Motiondataset/master"
    for f in $("$PY" -I "$TOOL" styled-files bandai); do
      out="$BN/$f"; mkdir -p "$(dirname "$out")" "$(dirname "$WORKS/library/bandai-namco/$f")"
      [ -s "$out" ] || curl -sfL -o "$out" "$BNRAW/dataset/$f" || { echo "✗ could not fetch $f"; exit 1; }
      [ -s "$WORKS/library/bandai-namco/$f" ] || cp "$out" "$WORKS/library/bandai-namco/$f"
    done
    "$PY" -I "$ROOT/server/scene/fetch_assets.py" --dir "$ASSETS" --manifest "$ROOT/server/rig/fixtures/pavilion_assets.json" --max-gb 0.5 2>&1 | tail -3 | sed 's/^/  /'
  else
    echo "  the external drive is not connected: no new downloads (the room falls back to plain colours where a photograph is missing)"
  fi
  "$PY" -I "$TOOL" styled "$WORKS/library" bandai-2-walk-feminine-003 "$ALL/walk.json" --walk --seconds 5 --rate 0.9 | sed 's/^/  /'
  "$PY" -I "$TOOL" styled "$WORKS/library" bandai-2-turn-right-feminine-001 "$ALL/turn.json" --seconds 9 --rate 0.9 | sed 's/^/  /'
  # the path's walk: locomotion.py's motion matching over Bandai Namco's feminine walks and turns (CC BY-NC 4.0) and
  # CMU subject 69 (free for any use, credited), its database built once here from the drive's copies (the same files
  # and places deploy/locomotion.sh --fetch uses; a few MB). Without it the provisional turn runs, and says so.
  LDB="$MUX_HOME/motion/locomotion/db-feminine.json"
  if [ ! -s "$LDB" ]; then
    LDB="$WORKS/locomotion/db-feminine.json"; LSRC="$WORKS/locomotion/src"
    if [ ! -s "$LDB" ] && drive_online; then
      D2="Bandai-Namco-Research-Motiondataset-2"; LDRV="$COLD/motion/locomotion"
      CMURAW="https://raw.githubusercontent.com/una-dinosauria/cmu-mocap/master/data/069"
      mkdir -p "$LSRC/bandai-2" "$LSRC/cmu" "$BN/$D2/data" "$LDRV/cmu"
      for rel in $("$PY" -I -c "import sys;sys.path.insert(0,'$ROOT/server/rig');import locomotion as L;s=L.STYLES['feminine'];print(' '.join(sorted({s['rest']}|set(s['walk'])|set(s['turn']))))"); do
        f=${rel#bandai-2/}
        [ -s "$BN/$D2/data/$f" ] || curl -sfL -m 120 -o "$BN/$D2/data/$f" "$BNRAW/dataset/$D2/data/$f" || { echo "  ✗ could not fetch $f"; rm -f "$BN/$D2/data/$f"; }
        [ -s "$BN/$D2/data/$f" ] && ln -sfn "$BN/$D2/data/$f" "$LSRC/bandai-2/$f"
      done
      for t in 06 07 08 09 10 11 12 13 14 15; do
        [ -s "$LDRV/cmu/69_$t.bvh" ] || curl -sfL -m 120 -o "$LDRV/cmu/69_$t.bvh" "$CMURAW/69_$t.bvh" || rm -f "$LDRV/cmu/69_$t.bvh"
        [ -s "$LDRV/cmu/69_$t.bvh" ] && ln -sfn "$LDRV/cmu/69_$t.bvh" "$LSRC/cmu/69_$t.bvh"
      done
      echo "  locomotion sources: $(ls "$LSRC/bandai-2" | grep -c bvh) Bandai Namco + $(ls "$LSRC/cmu" | grep -c bvh) CMU takes"
      "$PY" -I - "$ROOT/server/rig" "$LSRC" "$LDB" <<'EOF2'
import sys
sys.path.insert(0, sys.argv[1])
import locomotion as LM
db = LM.build_db(sys.argv[2], "feminine")
LM.save_db(db, sys.argv[3])
print("  locomotion database: %d frames from %d takes" % (len(db["frames"]), len(db["takes"])))
EOF2
    fi
  fi
  export REAL_LDB="$LDB"
  render() {  # render NAME LOOK SHOT|wide|medium : one take into $ALL/NAME/frames, its mp4 at $ALL/NAME/take.mp4
    NAME=$1; LOOK=$2; SHOT=$3; WORK="$ALL/$NAME"; mkdir -p "$WORK/frames"
    "$PY" -I - "$ROOT/server/rig/walk_elin.json" "$WORK" "$LOOK" "$SHOT" "$SEED" "$ALL" "$ROOT/server/rig" "$SAMPLES" "$SECS" "$ASSETS/index.json" <<'PYEOF'
import json, os, sys
j = json.load(open(sys.argv[1])); w, look, shot, seed, al = sys.argv[2], sys.argv[3], sys.argv[4], int(sys.argv[5]), sys.argv[6]
secs = float(sys.argv[9])
sys.path.insert(0, sys.argv[7]); import film_lib as FL
j.update(out=w + "/frames/", seed=seed, size="1344x768", fps=24, hair=["bun", "ponytail"], room="pavilion", look=look,
         samples=int(sys.argv[8] or (64 if look == "shaded" else 48)), passes=(look == "shaded" and shot == "wide"),
         assets=sys.argv[10] if os.path.exists(sys.argv[10]) else None)
if shot in ("wide", "medium"):   # back and forth in the room, in the dress
    keys, head, _ = FL.talk_face(secs, 24, seed + 3, speech=[], smile=0.4)
    db = os.environ.get("REAL_LDB", "")                  # the matching database (above)
    eng = "locomotion" if db and os.path.exists(db) else "provisional"
    print("  path engine", eng, db if eng == "locomotion" else "(no matching database)")
    j.update(clip=al + "/walk.json", path={"turn": al + "/turn.json", "seconds": secs, "engine": eng, "db": db or None},
             dress="worn", seconds=secs,
             keys={str(k): v for k, v in keys.items()}, head={str(k): v for k, v in head.items()})
    if shot == "medium":         # camera A alone, framing her from the knees up while she is far enough from it
        j.update(cams=[{"name": "A", "pos": [5.3, 1.6, -1.0], "third": -1 / 6, "frame_m": 1.05}], frames=[30, 150])
else:
    j.update(shot=shot)
if os.environ.get("REAL_ANYWAY"):   # anyway=1: render past a failed check, for a look only (checks.json says what failed)
    j["render_anyway"] = True
shape = os.environ.get("ACT_BODY_SHAPE")
if shape:
    sh = json.loads(shape); j["macros"] = sh.get("macros", j["macros"]); j["targets"] = sh.get("targets", {})
json.dump(j, open(w + "/job.json", "w"))
PYEOF
    echo "→ $NAME"; t0=$(date +%s)
    "$BLENDER" -b -noaudio --python "$ROOT/server/rig/render_walk.py" -- "$WORK/job.json" > "$WORK/blender.log" 2>&1
    grep -E '^MUX (shot|clip|look|assets|path|knees|floor|pavilion|dress|cloth|check|passes|gpu)|Error|Traceback|CheckFailed|line [0-9]' "$WORK/blender.log" \
      | sed 's/^MUX /  /' | cut -c1-400 | head -30
    n=$(ls "$WORK/frames" | grep -c '^f_' || true); echo "  $n frames in $(( $(date +%s) - t0 )) s"
    [ -f "$WORK/frames/checks.json" ] && { echo "CHECKS-$NAME-BEGIN"; cat "$WORK/frames/checks.json" | cut -c1-2000; echo "CHECKS-$NAME-END"; }
    [ "$n" -gt 0 ] || { echo "✗ no frames for $NAME (a check refused it, or Blender failed: $WORK/blender.log)"; tail -5 "$WORK/blender.log" | cut -c1-400; exit 1; }
    ffmpeg -v error -y -framerate 24 -i "$WORK/frames/f_%04d.png" -c:v libx264 -crf 18 -pix_fmt yuv420p -movflags +faststart "$WORK/take.mp4"
  }
  if [ "$WHAT" = catwalk ] && [ "$ONLY" = paper ]; then
    render paper paper wide
    ffmpeg -v error -y -i "$ALL/paper/take.mp4" -vf "select='not(mod(n\,48))',scale=448:-2,tile=4x2" -frames:v 1 "$ALL/sheet.jpg"
    echo "B64-BEGIN"; base64 < "$ALL/paper/take.mp4" | fold -w 160; echo "B64-END"
    echo "SHEET-BEGIN"; base64 < "$ALL/sheet.jpg" | fold -w 160; echo "SHEET-END"
    echo "W1-BEGIN"; base64 < "$ALL/paper/frames/checks.json" | fold -w 160; echo "W1-END"
  elif [ "$WHAT" = catwalk ]; then
    render paper paper wide; render shaded shaded wide
    [ "$ONLY" = wide ] || { render medium shaded medium; render medium-paper paper medium; }   # only=wide: the two wide looks
    F="$ALL/shaded/frames"
    for P in mask shadow; do   # the passes' alpha as grey video (the frames stay on the Mac for ai_pass.py)
      ffmpeg -v error -y -framerate 24 -i "$F/${P}_%04d.png" -vf "alphaextract,format=gray" -c:v libx264 -crf 8 -pix_fmt yuv420p "$ALL/$P.mp4"
    done
    ffmpeg -v error -y -i "$ALL/shaded/take.mp4" -i "$ALL/paper/take.mp4" -filter_complex \
      "[0:v]select='not(mod(n\,48))',scale=448:-2,tile=4x2[a];[1:v]select='not(mod(n\,48))',scale=448:-2,tile=4x2[b];[a][b]vstack" -frames:v 1 "$ALL/sheet.jpg"
    echo "  take kept for the AI pass: $F (f_, mask_, shadow_, room.png, camera.json)"
    echo "B64-BEGIN"; base64 < "$ALL/shaded/take.mp4" | fold -w 160; echo "B64-END"
    echo "SHEET-BEGIN"; base64 < "$ALL/sheet.jpg" | fold -w 160; echo "SHEET-END"
    i=0; for X in "$ALL/paper/take.mp4" "$ALL/mask.mp4" "$ALL/shadow.mp4" "$F/room.png" "$F/camera.json" "$ALL/medium/take.mp4" "$ALL/medium-paper/take.mp4" "$F/checks.json"; do
      i=$((i + 1)); [ -s "$X" ] || continue; echo "W$i-BEGIN"; base64 < "$X" | fold -w 160; echo "W$i-END"; done
  else
    for LOOK in shaded paper; do
      LIST="$ALL/haul-$LOOK.txt"; : > "$LIST"
      for SHOT in haul-sit-talk haul-stand-hold haul-wear-turn; do
        render "$SHOT-$LOOK" "$LOOK" "$SHOT"; rm -rf "$ALL/$SHOT-$LOOK/frames"; echo "file '$ALL/$SHOT-$LOOK/take.mp4'" >> "$LIST"
      done
      echo "file '$ALL/$LOOK/take.mp4'" >> "$LIST"
      ffmpeg -v error -y -f concat -safe 0 -i "$LIST" -c copy -movflags +faststart "$ALL/haul-$LOOK.mp4"
      echo "  haul $LOOK: $(ffprobe -v error -show_entries format=duration -of csv=p=0 "$ALL/haul-$LOOK.mp4") s"
    done
    echo "B64-BEGIN"; base64 < "$ALL/haul-shaded.mp4" | fold -w 160; echo "B64-END"
    echo "W1-BEGIN"; base64 < "$ALL/haul-paper.mp4" | fold -w 160; echo "W1-END"
  fi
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
  "$BLENDER" -b -noaudio --python "$ROOT/server/rig/render_walk.py" -- "$WORK/job.json" 2>&1 | grep -E '^MUX|Error|Traceback|line [0-9]' | grep -v '^MUX posed\|^MUX frame' | sed 's/^MUX /  /' | head -40 > "$WORK/notes.txt"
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
--setup)
  RAILWAY=; [ "${2:-}" = --railway ] && RAILWAY=1
  [ "$(uname -s)" = Darwin ] || { echo "Run this on the Mac."; exit 2; }
  drive_online || { echo "✗ the external drive ($DRIVE) is not connected: every download goes to it"; exit 1; }
  VENV="$WORKS/venv"
  MODEL="$COLD/motion/models/pose_landmarker_heavy.task"
  echo "→ the motion venv: MediaPipe (Apache-2.0), yt-dlp (Unlicense); pip's cache on the drive"
  [ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
  PIP_CACHE_DIR="$COLD/pip-cache" "$VENV/bin/pip" install -q --upgrade pip >/dev/null
  PIP_CACHE_DIR="$COLD/pip-cache" "$VENV/bin/pip" install -q --upgrade "mediapipe>=0.10.14" "yt-dlp" 2>&1 | grep -v '^\[notice\]' | tail -3
  "$VENV/bin/python" -c "import mediapipe, cv2, yt_dlp.version as v; print('  mediapipe', mediapipe.__version__, '· opencv', cv2.__version__, '· yt-dlp', v.__version__)"
  echo "→ MediaPipe's Pose Landmarker (heavy, float16; Apache-2.0) to the drive"
  if [ ! -s "$MODEL" ]; then
    mkdir -p "$(dirname "$MODEL")"
    curl -sfL -o "$MODEL.part" "https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_heavy/float16/latest/pose_landmarker_heavy.task" && mv "$MODEL.part" "$MODEL" || { rm -f "$MODEL.part"; echo "✗ could not fetch the pose model"; exit 1; }
  fi
  echo "  $(du -k "$MODEL" | cut -f1) kB · sha256 $(shasum -a 256 "$MODEL" | cut -c1-16)…; copied in for use ($WORKS/models)"
  mkdir -p "$WORKS/models"; cmp -s "$MODEL" "$WORKS/models/pose_landmarker_heavy.task" || cp "$MODEL" "$WORKS/models/pose_landmarker_heavy.task"
  echo "→ CMU's tagged clips into the library ($LIB)"
  for id in $("$PY" -I -c "import sys;sys.path.insert(0,'$ROOT/server/rig');import motion_lib as M;print(' '.join(sorted({'cmu-'+k for v in M.TAGS.values() for k in v if k[0].isdigit()})))"); do
    fetch_one "$id"
  done
  echo "  $(find "$LIB" -name '*.bvh' | wc -l | tr -d ' ') clips"
  echo "→ the checks without Blender"
  "$PY" -I "$ROOT/server/rig/test_motion_lib.py" 2>&1 | tail -1 | sed 's/^/  motion_lib: /'
  "$PY" -I "$ROOT/server/rig/test_performance_lib.py" 2>&1 | tail -1 | sed 's/^/  performance_lib: /'
  "$PY" -I "$ROOT/server/scene/test_scene_server.py" 2>&1 | tail -1 | sed 's/^/  scene server: /'
  . "$MUX_HOME/mux.env"
  MUX="http://127.0.0.1:${MUX_PORT:-7070}"
  U="gui/$(id -u)"
  api() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$MUX/api/admin$2"; }
  js() { node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);$1})"; }
  echo "→ mux: build, then restart with no request in flight"
  (cd "$ROOT" && npm run build >/dev/null) || { echo "✗ npm run build"; exit 1; }
  i=0
  until api GET /system | js 'const n=Object.values(j.inflight||{}).reduce((a,b)=>a+b,0);process.exit(n?1:0)'; do
    i=$((i + 1)); [ $i -lt 300 ] || { echo "  still busy after 5 minutes: restarting anyway"; break; }; sleep 1
  done
  launchctl kickstart -k "$U/com.mux.server"
  i=0; until api GET /routes >/dev/null 2>&1; do i=$((i + 1)); [ $i -lt 60 ] || { echo "✗ mux did not come back"; exit 1; }; sleep 2; done
  echo "  mux is back"
  echo "→ the scene server, reloaded with this tree once no job runs"
  i=0
  until curl -sf "http://127.0.0.1:8319/v1/models" 2>/dev/null | js 'process.exit(j.data[0].loaded?1:0)'; do
    curl -sf -o /dev/null "http://127.0.0.1:8319/health" || break
    i=$((i + 1)); [ $i -lt 600 ] || { echo "  a job still runs after 10 minutes: reloading anyway"; break; }; sleep 1
  done
  "$ROOT/deploy/scene-render.sh" --no-test $( [ -n "$RAILWAY" ] && echo --railway ) 2>&1 | tail -4 | sed 's/^/  /'
  echo "→ the library through the scene server"
  curl -sf -m 30 "http://127.0.0.1:8319/v1/scenes/motions?q=catwalk&limit=5" | js 'if (j.error) console.log("  ✗ " + j.error.message); else for (const e of j.data) console.log("  " + e.id + "  " + e.title)'
  curl -s -m 60 "http://127.0.0.1:8319/v1/scenes/motions/cmu-142_18?walk=1&seconds=5" | js 'console.log(j.error ? "  ✗ " + j.error.message : "  cmu-142_18 walk: " + j.frames + " frames at " + j.fps + " fps, window " + JSON.stringify(j.source.window_s))'
  echo "→ a test: the newest --walk render learned back (MediaPipe on our own render; no outside video)"
  W=$(ls -dt "$WORKS"/walk-*/walk.mp4 2>/dev/null | head -1)
  if [ -n "$W" ]; then
    T="$WORKS/learn-test"; rm -rf "$T"; mkdir -p "$T"; cp "$W" "$T/video.mp4"
    t0=$(date +%s)
    printf '{"out":"%s/clip.json","model":"%s","max_seconds":30,"fps":24,"kind":"video","video":"%s/video.mp4"}' "$T" "$WORKS/models/pose_landmarker_heavy.task" "$T" > "$T/job.json"
    "$VENV/bin/python" -I "$ROOT/server/rig/learn_motion.py" "$T/job.json" 2>&1 | grep -v '^MUX frame' | sed 's/^MUX /  /' | tail -8
    echo "  $(( $(date +%s) - t0 )) s; $( [ -e "$T/video.mp4" ] && echo '✗ the video is still there' || echo 'the video is gone')"
    [ -s "$T/clip.json" ] && "$PY" -I "$TOOL" info "$T/clip.json" | sed 's/^/  learned: /'
  else
    echo "  no --walk render yet: skipped"
  fi
  echo "→ YouTube's search (no download)"
  curl -s -m 60 -X POST -H "content-type: application/json" -d '{"q":"runway catwalk","limit":3}' "http://127.0.0.1:8319/v1/scenes/motions/youtube-search" | "$PY" -I -c "import json,sys;j=json.load(sys.stdin);print('  ' + str(len(j.get('data') or [])) + ' results' if 'data' in j else '  ✗ ' + str(j.get('error')))"
  echo "✓ motions: /v1/scenes/motions on this Mac's mux (route scene-render, the scene server on :8319)"
  exit 0 ;;
--act)
  shift
  [ "$(uname -s)" = Darwin ] || { echo "Run this on the Mac."; exit 2; }
  . "$MUX_HOME/mux.env"
  MUX="http://127.0.0.1:${MUX_PORT:-7070}"
  api() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$MUX/api/admin$2"; }
  js() { node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);$1})"; }
  echo "→ the scene server, reloaded with this tree once no job runs (the take's checks live in it)"
  i=0
  until curl -sf "http://127.0.0.1:8319/v1/models" 2>/dev/null | js 'process.exit(j.data[0].loaded?1:0)'; do
    curl -sf -o /dev/null "http://127.0.0.1:8319/health" || break
    i=$((i + 1)); [ $i -lt 600 ] || { echo "  a job still runs after 10 minutes: reloading anyway"; break; }; sleep 1
  done
  "$ROOT/deploy/scene-render.sh" --no-test 2>&1 | tail -1 | sed 's/^/  /'
  echo "→ the take"
  T="$WORKS/act-$(date +%Y%m%d-%H%M%S)"; mkdir -p "$T"
  FIX=act_catwalk_smile
  case "${1:-}" in fixture=*) FIX="${1#fixture=}"; shift ;; esac
  case "$FIX" in *[!a-z0-9_]*) echo "✗ fixture names are a-z, 0-9 and _"; exit 2 ;; esac
  "$PY" -I "$ROOT/server/rig/act_take.py" make "$ROOT/server/rig/fixtures/$FIX.json" "$T/take.json" "$@"
  api PUT /tenants/scene-check '{"name":"scene check (deploy/scene-render.sh)","status":"active","default_route":"auto"}' >/dev/null
  KEYJSON=$(api POST /tenants/scene-check/keys '{"name":"motion.sh --act","expiresInDays":1}')
  KEY_ID=$(printf %s "$KEYJSON" | js 'console.log(j.record.id)')
  KEYFILE=$(mktemp "$MUX_HOME/.act-key.XXXXXX"); chmod 600 "$KEYFILE"
  printf %s "$KEYJSON" | js 'process.stdout.write(j.key)' > "$KEYFILE"
  t0=$(date +%s); OK=1
  "$PY" -I "$ROOT/server/rig/act_take.py" run "$MUX/v1" "$KEYFILE" "$T" || OK=
  rm -f "$KEYFILE"; api DELETE "/keys/$KEY_ID" >/dev/null || true
  rm -f "$T/take.json"
  [ -n "$OK" ] || { echo "✗ the acting take did not render: see above"; tail -5 "$MUX_HOME/logs/scene-render.log" | sed 's/^/  log: /'; exit 1; }
  echo "  $(( $(date +%s) - t0 )) s; $(du -k "$T/act.mp4" | cut -f1) kB; swap now: $(sysctl -n vm.swapusage | awk '{print $6}')"
  ffmpeg -v error -y -i "$T/act.mp4" -vf "select='not(mod(n\,10))',scale=448:-2,tile=4x3" -frames:v 1 "$T/sheet.jpg"
  echo "B64-BEGIN"; base64 < "$T/act.mp4" | fold -w 160; echo "B64-END"
  echo "SHEET-BEGIN"; base64 < "$T/sheet.jpg" | fold -w 160; echo "SHEET-END"
  exit 0 ;;
--youtube)
  shift
  "$WORKS/venv/bin/yt-dlp" --flat-playlist -J --no-warnings --ignore-config "ytsearch8:$*" | "$PY" -I -c "import json,sys;j=json.load(sys.stdin);print('  ' + str(len(j.get('entries') or [])) + ' results')"
  exit 0 ;;
*)
  sed -n '2,40p' "$0"; exit 2 ;;
esac
