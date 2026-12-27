#!/bin/sh
# Learning motion from video, the better engine (owner, 2026-12-27: learn walks from YouTube by "mapping points onto
# the body", and "we want to read the full body"): RTMW whole-body 2D points (body, feet, hands) lifted to 3D by
# MotionBERT, hands and fingers from RTMW's hand points, the hips' path from perspective. No account, no login, no
# licence gate. docs/motion.md has the method, the licences and what was measured.
#   ./deploy/pose3d.sh --setup        the pose3d venv (~/.mux/motion/pose3d-venv: torch, onnxruntime, rtmlib, OpenCV;
#                                     pip's cache on the drive), MotionBERT's code and 3D-pose weights (Hugging Face,
#                                     pinned) and RTMW + YOLOX (the body fit's copies on the drive, or OpenMMLab's) to the
#                                     drive, copied in to ~/.mux/motion/pose3d; the checks; the scene server reloaded once
#                                     no job runs (POST /v1/scenes/motions/learn takes engine)
#   ./deploy/pose3d.sh --learn-test   our own render of cmu-142_18 from the front and the side with a still camera,
#                                     learned back by both engines and measured against the capture (MEASURE lines);
#                                     a sheet of the truth and the four learned walks on the Performer (SHEET-BEGIN/END)
#   ./deploy/pose3d.sh --yt-pick WORDS  YouTube's first 8 results for WORDS: a minute of each (≤ 480p, no sound) scanned
#                                     for a stretch where one person walks toward the camera, whole and facing it;
#                                     each video deleted after its scan; the best kept in a private file (never printed)
#   ./deploy/pose3d.sh --yt-learn [ENGINE] [N] the picked stretch learned through the scene server's route (the video
#                                     deleted at once), then 5 s full-body on the Performer shaped by ACT_BODY_SHAPE
#                                     (JSON {macros, targets}; never printed); mp4 and sheet back as B64/SHEET blocks
# Downloads go to the external drive (owner's rule). Nothing about a video is logged beyond counts.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MUX_HOME="$HOME/.mux"
BLENDER="${MUX_SCENE_BLENDER:-/Applications/Blender.app/Contents/MacOS/Blender}"
DRIVE="${MUX_COLD_DRIVE:-/Volumes/PortableSSD}"
COLD="$DRIVE/mux-cold"
WORKS="$MUX_HOME/motion"
VENV="$WORKS/pose3d-venv"
MODELS="$WORKS/pose3d"
STORE="$COLD/motion/pose3d"
MB_REPO="walterzhu/MotionBERT"
MB_REV="370a9196aa3c89198b134c82476143b01c0fb32c"
MB_CKPT="checkpoint/pose3d/FT_MB_lite_MB_ft_h36m_global_lite/best_epoch.bin"
MB_SHA="9811155371db4ca5d20f31a36a232d41012e12e1333882888a564d741861148f"
RTMW_URL="https://download.openmmlab.com/mmpose/v1/projects/rtmw/onnx_sdk/rtmw-dw-x-l_simcc-cocktail14_270e-384x288_20231122.zip"
DET_URL="https://download.openmmlab.com/mmpose/v1/projects/rtmposev1/onnx_sdk/yolox_m_8xb8-300e_humanart-c2c7a14a.zip"
RTMW_SHA="bd033156e5104c4f5d2edfe0453e02661e30a2f3da453ec93c8764d561b83054"
DET_SHA="3dea6513388889f0fff4b77bf7a26013600321b9eb9ceb0e9a400a82572f5f23"
PY="$(command -v python3.12 || command -v python3)"
MPY="$WORKS/venv/bin/python"
TOOL="$ROOT/server/rig/motion_tool.py"
PICK="$WORKS/pose3d-pick.json"
[ "$(uname -s)" = Darwin ] || { echo "Run this on the Mac."; exit 2; }
drive_online() { [ -d "$COLD" ] && [ "$(stat -f %d "$DRIVE")" != "$(stat -f %d /)" ]; }
sha() { shasum -a 256 "$1" | cut -d' ' -f1; }
js() { node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);$1})"; }
reload_scene() {   # the scene server, reloaded with this tree once no job runs (as motion.sh does)
  i=0
  until curl -sf "http://127.0.0.1:8319/v1/models" 2>/dev/null | js 'process.exit(j.data[0].loaded?1:0)'; do
    curl -sf -o /dev/null "http://127.0.0.1:8319/health" || break
    i=$((i + 1)); [ $i -lt 600 ] || { echo "  a job still runs after 10 minutes: reloading anyway"; break; }; sleep 1
  done
  "$ROOT/deploy/scene-render.sh" --no-test 2>&1 | tail -1 | sed 's/^/  /'
}
render() {  # render CLIP OUTDIR [k=v…]: render_walk.py (Eevee) with Elin's shape (or ACT_BODY_SHAPE) → OUTDIR/walk.mp4
  clip=$1 out=$2; shift 2
  mkdir -p "$out/frames"
  "$PY" -I - "$ROOT/server/rig/walk_elin.json" "$out" "$clip" "$@" <<'EOF'
import json, os, sys
j = json.load(open(sys.argv[1])); w = sys.argv[2]
j.update(out=w + "/frames/", clip=sys.argv[3])
shape = os.environ.get("ACT_BODY_SHAPE")
if shape:
    sh = json.loads(shape); j["macros"] = sh.get("macros", j["macros"]); j["targets"] = sh.get("targets", {})
for kv in sys.argv[4:]:
    k, v = kv.split("=", 1)
    try: v = json.loads(v)
    except ValueError: pass
    j[k] = v
json.dump(j, open(w + "/job.json", "w"))
EOF
  "$BLENDER" -b -noaudio --python "$ROOT/server/rig/render_walk.py" -- "$out/job.json" 2>&1 | grep -E '^MUX clip|Error|Traceback' | sed 's/^MUX /    /' | head -4
  ffmpeg -v error -y -framerate 24 -i "$out/frames/f_%04d.png" -c:v libx264 -crf 20 -pix_fmt yuv420p -movflags +faststart "$out/walk.mp4"
  rm -rf "$out/frames"
}
learn() {  # learn VIDEO ENGINE OUT.json: learn_motion.py on a copy of the video (it deletes what it reads)
  T=$(mktemp -d "$WORKS/pose3d-learn.XXXXXX"); cp "$1" "$T/video.mp4"
  printf '{"out":"%s/clip.json","model":"%s","max_seconds":30,"fps":24,"kind":"video","video":"%s/video.mp4","engine":"%s","pose3d":{"python":"%s","models":"%s"}}' \
    "$T" "$WORKS/models/pose_landmarker_heavy.task" "$T" "$2" "$VENV/bin/python" "$MODELS" > "$T/job.json"
  t0=$(date +%s)
  "$MPY" -I "$ROOT/server/rig/learn_motion.py" "$T/job.json" 2>&1 | grep -E '^MUX (stats|landmarks|joints2d|lifted|readable|error)|Error' | sed 's/^MUX /    /' | tee "$T/log"
  echo "    $(( $(date +%s) - t0 )) s"
  # the source frames the learner cut at the start (a far walker): the measure compares from there
  sed -n 's/^    stats //p' "$T/log" | "$PY" -I -c 'import json,sys;print((json.loads(sys.stdin.read() or "{}").get("cut") or [0])[0])' > "$3.skip" 2>/dev/null || echo 0 > "$3.skip"
  [ -s "$T/clip.json" ] && cp "$T/clip.json" "$3"; rm -rf "$T"
}

case "${1:-}" in
--setup)
  drive_online || { echo "✗ the external drive ($DRIVE) is not connected: every download goes to it"; exit 1; }
  [ -x "$MPY" ] || { echo "✗ the motion venv is missing: run ./deploy/motion.sh --setup first"; exit 1; }
  echo "→ the pose3d venv: torch (BSD-3), onnxruntime (MIT), rtmlib (Apache-2.0), OpenCV (Apache-2.0); pip's cache on the drive"
  [ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
  PIP_CACHE_DIR="$COLD/pip-cache" "$VENV/bin/pip" install -q --upgrade pip >/dev/null
  PIP_CACHE_DIR="$COLD/pip-cache" "$VENV/bin/pip" install -q torch onnxruntime rtmlib opencv-python-headless numpy 2>&1 | grep -v '^\[notice\]' | tail -3
  "$VENV/bin/python" -c "import torch, onnxruntime, rtmlib, cv2; print('  torch', torch.__version__, '· onnxruntime', onnxruntime.__version__, '· opencv', cv2.__version__)"
  echo "→ MotionBERT (Apache-2.0; its 3D-pose weights are trained on Human3.6M) to the drive, pinned"
  for f in LICENSE README.md lib/model/DSTformer.py lib/model/drop.py configs/pose3d/MB_ft_h36m_global_lite.yaml "$MB_CKPT"; do
    out="$STORE/motionbert/$f"; [ "$f" = "$MB_CKPT" ] && out="$STORE/motionbert/best_epoch.bin"
    mkdir -p "$(dirname "$out")"
    if [ ! -s "$out" ]; then
      curl -sfL -o "$out.part" "https://huggingface.co/$MB_REPO/resolve/$MB_REV/$f" && mv "$out.part" "$out" || { rm -f "$out.part"; echo "✗ could not fetch $f"; exit 1; }
    fi
  done
  [ "$(sha "$STORE/motionbert/best_epoch.bin")" = "$MB_SHA" ] || { echo "✗ MotionBERT's weights don't match their SHA-256"; exit 1; }
  grep -m1 -i 'apache license' "$STORE/motionbert/LICENSE" | sed 's/^ */  licence: /'
  echo "→ RTMW-x whole-body and the YOLOX-m person detector (Apache-2.0, OpenMMLab)"
  for name in rtmw det; do
    if [ "$name" = rtmw ]; then url=$RTMW_URL want=$RTMW_SHA; else url=$DET_URL want=$DET_SHA; fi
    base=$(basename "$url" .zip); have="$COLD/body-fit/torch/hub/checkpoints/$base.onnx"
    if [ ! -s "$STORE/$name.onnx" ]; then
      if [ -s "$have" ]; then cp "$have" "$STORE/$name.onnx"
      else
        curl -sfL -o "$STORE/$name.zip" "$url" || { echo "✗ could not fetch $name"; exit 1; }
        d=$(mktemp -d "$STORE/unzip.XXXXXX"); unzip -q -o "$STORE/$name.zip" -d "$d"
        mv "$(find "$d" -name '*.onnx' | head -1)" "$STORE/$name.onnx"; rm -rf "$d" "$STORE/$name.zip"
      fi
    fi
    if [ "$(sha "$STORE/$name.onnx")" = "$want" ]; then echo "  $name.onnx $(du -k "$STORE/$name.onnx" | cut -f1) kB, SHA-256 ok"
    else echo "  $name.onnx: its SHA-256 differs from the one measured when this was written; kept"; fi
  done
  echo "→ copied in for use ($MODELS: the scene server reads nothing from the drive)"
  mkdir -p "$MODELS"; cp -R "$STORE/." "$MODELS/"
  echo "  $(du -sh "$MODELS" | cut -f1)"
  echo "→ the checks without the models"
  "$PY" -I "$ROOT/server/rig/test_pose3d_lib.py" 2>&1 | tail -1 | sed 's/^/  pose3d_lib: /'
  "$PY" -I "$ROOT/server/rig/test_motion_lib.py" 2>&1 | tail -1 | sed 's/^/  motion_lib: /'
  "$PY" -I "$ROOT/server/scene/test_scene_server.py" 2>&1 | tail -1 | sed 's/^/  scene server: /'
  echo "→ MotionBERT loads"
  "$VENV/bin/python" -I -c "import sys; sys.path.insert(0, '$ROOT/server/rig'); import video_pose3d as V; m = V.load_motionbert('$MODELS/motionbert'); print('  ', sum(p.numel() for p in m.parameters()), 'parameters')"
  reload_scene
  curl -s -X POST -H "content-type: application/json" -d '{"video_b64":"AAAA","engine":"x"}' "http://127.0.0.1:8319/v1/scenes/motions/learn" | js 'console.log("  engine check: " + (j.error ? j.error.message.slice(0, 100) : "?"))'
  echo "✓ pose3d: rtmw-motionbert is the default engine of POST /v1/scenes/motions/learn"
  exit 0 ;;
--learn-test)
  [ -x "$VENV/bin/python" ] || { echo "✗ run --setup first"; exit 1; }
  W="$WORKS/pose3d-test-$(date +%Y%m%d-%H%M%S)"; mkdir -p "$W"
  rel=$("$PY" -I -c "import sys;sys.path.insert(0,'$ROOT/server/rig');import motion_lib as M;print(M.cmu_path('cmu-142_18'))")
  "$PY" -I "$TOOL" clip "$WORKS/cmu/$rel" "$W/truth.json" --id cmu-142_18 --walk --seconds 5 | sed 's/^/  /'
  for v in front side; do
    echo "→ our render, $v, a still camera"
    if [ "$v" = side ]; then render "$W/truth.json" "$W/$v" camera=fixed view=side camera_distance=3.8 camera_tilt=0 camera_height=0.95
    else render "$W/truth.json" "$W/$v" camera=fixed camera_distance=3.8 camera_tilt=0 camera_height=0.95; fi
    for e in mediapipe rtmw-motionbert; do
      echo "  learned by $e"
      learn "$W/$v/walk.mp4" "$e" "$W/$v-$e.json"
      [ -s "$W/$v-$e.json" ] && echo "MEASURE $v $e $(cd "$ROOT/server/rig" && "$PY" -I pose3d_measure.py "$W/truth.json" "$W/$v-$e.json" --skip "$(cat "$W/$v-$e.json.skip" 2>/dev/null || echo 0)")"
    done
  done
  echo "→ on the Performer: the truth, then each learned walk (front-view learning first)"
  ROWS=; k=0
  for c in truth front-mediapipe front-rtmw-motionbert side-mediapipe side-rtmw-motionbert; do
    [ -s "$W/$c.json" ] || continue
    render "$W/$c.json" "$W/r-$c" percent=50
    ffmpeg -v error -y -i "$W/r-$c/walk.mp4" -vf "select='not(mod(n\,15))',crop=iw/3:ih:iw/3:0,scale=-2:240,tile=8x1" -frames:v 1 "$W/row-$c.png"
    ROWS="$ROWS -i $W/row-$c.png"; k=$((k + 1))
  done
  ffmpeg -v error -y $ROWS -filter_complex "vstack=inputs=$k" -q:v 3 "$W/sheet.jpg"
  for v in front side; do ffmpeg -v error -y -i "$W/$v/walk.mp4" -vf "select='not(mod(n\,20))',scale=336:-2,tile=6x1" -frames:v 1 "$W/src-$v.jpg"; done
  ffmpeg -v error -y -i "$W/src-front.jpg" -i "$W/src-side.jpg" -filter_complex vstack -q:v 4 "$W/src.jpg"
  echo "SHEET-BEGIN"; base64 < "$W/sheet.jpg" | fold -w 160; echo "SHEET-END"
  echo "SRC-BEGIN"; base64 < "$W/src.jpg" | fold -w 160; echo "SRC-END"
  for c in front-rtmw-motionbert side-rtmw-motionbert; do echo "MP4-$c-BEGIN"; base64 < "$W/r-$c/walk.mp4" | fold -w 160; echo "MP4-$c-END"; done
  for c in truth front-mediapipe front-rtmw-motionbert side-mediapipe side-rtmw-motionbert; do [ -s "$W/$c.json" ] || continue; echo "CLIP-$c-BEGIN"; gzip -c "$W/$c.json" | base64 | fold -w 160; echo "CLIP-$c-END"; done
  exit 0 ;;
--yt-pick)
  shift; [ -x "$VENV/bin/python" ] || { echo "✗ run --setup first"; exit 1; }
  drive_online || { echo "✗ the external drive ($DRIVE) is not connected: every download goes to it"; exit 1; }
  S="$COLD/motion/yt-scan"; rm -rf "$S"; mkdir -p "$S"; chmod 700 "$S"
  "$WORKS/venv/bin/yt-dlp" --flat-playlist -J --no-warnings --ignore-config "ytsearch8:$*" > "$S/search.json"
  "$PY" -I -c "import json;j=json.load(open('$S/search.json'));[print(e['id'], int(e.get('duration') or 0)) for e in j.get('entries') or []]" > "$S/ids.txt"
  rm -f "$S/search.json"
  echo "  $(wc -l < "$S/ids.txt" | tr -d ' ') results"
  BEST=; BS=-1; n=0
  while read -r id dur; do
    n=$((n + 1))
    a=20; [ "$dur" -gt 240 ] && a=$((dur / 5)); b=$((a + 60))
    "$WORKS/venv/bin/yt-dlp" -q --no-warnings --ignore-config -f "bv*[height<=480][ext=mp4]/bv*[height<=480]" --download-sections "*$a-$b" \
      --force-keyframes-at-cuts -o "$S/v.%(ext)s" "https://www.youtube.com/watch?v=$id" >/dev/null 2>&1 </dev/null || { echo "  $n: no download"; rm -f "$S"/v.*; continue; }
    v=$(ls "$S"/v.* 2>/dev/null | head -1); [ -n "$v" ] || { echo "  $n: no video"; continue; }
    R=$("$VENV/bin/python" -I "$ROOT/server/rig/pose3d_scan.py" "$v" "$MODELS" --seconds 5 2>/dev/null </dev/null | tail -1)
    rm -f "$S"/v.*
    echo "  $n: $R"
    sc=$(printf %s "$R" | js 'console.log(j.best ? j.best.score : -1)' 2>/dev/null || echo -1)
    if [ "$(echo "$sc > 0" | bc)" = 1 ]; then
      printf %s "$R" | js "console.log(JSON.stringify({id: '$id', start: $a + j.best.start, end: $a + j.best.end, score: j.best.score}))" >> "$S/found.txt"
      BEST=1
    fi
  done < "$S/ids.txt"
  [ -n "$BEST" ] || { rm -rf "$S"; echo "✗ no stretch with one whole person walking toward the camera"; exit 1; }
  # every video with a stretch joins the private list of picks (one per video, earlier picks kept first)
  ( umask 077; "$PY" -I "$ROOT/server/rig/pose3d_scan.py" --merge-picks "$PICK" "$S/found.txt" )
  rm -rf "$S"
  exit 0 ;;
--yt-learn)
  ENGINE=${2:-rtmw-motionbert}; IDX=${3:-0}
  [ -s "$PICK" ] || { echo "✗ run --yt-pick first"; exit 1; }
  ONE=$("$PY" -I -c "import json;l=json.load(open('$PICK'));l=l if isinstance(l,list) else [l];i=int('$IDX');print(json.dumps(l[i]) if i<len(l) else '')")
  [ -n "$ONE" ] || { echo "✗ no pick $IDX"; exit 1; }
  reload_scene
  W="$WORKS/pose3d-yt-$(date +%Y%m%d-%H%M%S)"; mkdir -p "$W"
  BODY=$(js "console.log(JSON.stringify({youtube_url: 'https://www.youtube.com/watch?v=' + j.id, start: j.start, end: j.end, engine: '$ENGINE', name: 'Runway walk $IDX (learned, $ENGINE)'}))" <<EOF
$ONE
EOF
)
  JOB=$(curl -s -X POST -H "content-type: application/json" -d "$BODY" "http://127.0.0.1:8319/v1/scenes/motions/learn" | js 'console.log(j.id || ("ERR " + JSON.stringify(j.error)))')
  case "$JOB" in ERR*) echo "✗ $JOB"; exit 1 ;; esac
  echo "→ learning ($ENGINE)"
  i=0; while :; do
    ST=$(curl -s "http://127.0.0.1:8319/v1/scenes/motions/learn/$JOB")
    s=$(printf %s "$ST" | js 'console.log(j.status)')
    case "$s" in succeeded|failed|cancelled) break ;; esac
    i=$((i + 1)); [ $i -lt 600 ] || { echo "✗ still $s after 10 minutes"; exit 1; }; sleep 1
  done
  printf %s "$ST" | js 'console.log("  " + j.status + " · engine " + j.engine + " · " + JSON.stringify(j.stats || j.error))'
  [ "$s" = succeeded ] || exit 1
  MID=$(printf %s "$ST" | js 'console.log(j.stats.motion_id)')
  curl -s "http://127.0.0.1:8319/v1/scenes/motions/$MID" > "$W/clip.json"
  "$PY" -I -c "import json;c=json.load(open('$W/clip.json'));print('  clip:', c.get('frames'), 'frames', c.get('error', ''))"
  # the walk starts 3.5 m further down the room (the sofa and table at its far end stay small behind her) and on the
  # room's middle line (a walk that drifts sideways keeps clear of the curtains by the glass); the path is printed
  "$PY" -I -c "
import json; p='$W/clip.json'; c=json.load(open(p))
h=c['hips']; mx=sum(q[0] for q in h)/len(h); st=max(1, c['fps']//2)
print('  path (m, every 0.5 s):', [(round(q[0]-h[0][0],2), round(q[1]-h[0][1],2)) for q in h[::st]])
c['hips']=[[q[0] - mx, q[1] - 3.5, q[2]] for q in h]
c['feet']={k: [[q[0] - mx, q[1] - 3.5, q[2]] for q in v] for k, v in c['feet'].items()}
json.dump(c, open(p, 'w'))"
  echo "→ 5 s full-body on the Performer"
  render "$W/clip.json" "$W/r" seconds=5
  ffmpeg -v error -y -i "$W/r/walk.mp4" -vf "select='not(mod(n\,10))',scale=448:-2,tile=4x3" -frames:v 1 "$W/sheet.jpg"
  echo "B64-BEGIN"; base64 < "$W/r/walk.mp4" | fold -w 160; echo "B64-END"
  echo "SHEET-BEGIN"; base64 < "$W/sheet.jpg" | fold -w 160; echo "SHEET-END"
  exit 0 ;;
*)
  sed -n '2,21p' "$0"; exit 2 ;;
esac
