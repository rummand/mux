#!/bin/sh
# rea-video on this Mac (JuneYaooo/rea-video, Apache-2.0, pinned): shot-level breakdown of a video — cuts, camera
# motion, shot size and camera height, composition, light (key direction, ratio, softness, colour temperature), grade,
# OCR text tracks, beats, pacing — written as a VIDEO.md package. Used to learn real camera work from reference
# videos (first: try-on hauls, for Elin's haul in Thread's pavilion). docs/rea-video.md has the method and licences.
#   ./deploy/rea-video.sh --setup      clone at the pinned commit (~/.mux/rea-video/src), its own venv
#                                      (~/.mux/rea-video/venv, pip's cache on the drive), the audio-separation models
#                                      (UVR MDX-Net, BandIt v2) fetched to the drive and checked by SHA-256, then a
#                                      decompose of a synthetic clip (ffmpeg testsrc) with no network model at all
#   ./deploy/rea-video.sh --pick       three try-on hauls from YouTube search, 2–10 min each, one per query
#                                      (sit-and-talk, mirror and turn, ends in a walk); kept in a private file, never
#                                      printed (only durations)
#   ./deploy/rea-video.sh --run N [--no-vlm]  pick N downloaded (≤ 720p) to the drive, decomposed, the video deleted;
#                                      the VIDEO.md package back as PKG-BEGIN/END (tar.gz, base64). With the vision
#                                      route: REA_VLM_* point at this Mac's mux (model "vision", frames only, no probe)
#                                      with a one-day key on tenant lan, revoked at the end; only if lan may use
#                                      vision and does not log bodies, otherwise tools only
#   ./deploy/rea-video.sh --frames N   a downsized contact sheet of pick N's shots (first frames, 320 px) and the
#                                      storyboard back as SHEET-BEGIN/END and BOARD-BEGIN/END, for reading by eye
#   ./deploy/rea-video.sh --batch N…   --run N then --frames N for each, in one job
#   ./deploy/rea-video.sh --clean      every work folder, frame and the picks file deleted
# No Gemini, no capsule-cinema, no agent CLI readers: their keys and switches are cleared before every run.
# mux-lane: gpu; --pick=light; --run=light; --batch=light; --frames=light; --clean=light (only --setup installs; the rest is CPU work in its own venv plus calls to the resident vision model, nothing built, loaded or restarted)
# Nothing about a video (id, title, channel) is printed; downloads and work go to the external drive (owner's rule).
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MUX_HOME="$HOME/.mux"
DRIVE="${MUX_COLD_DRIVE:-/Volumes/PortableSSD}"
COLD="$DRIVE/mux-cold"
HOMEDIR="$MUX_HOME/rea-video"
SRC="$HOMEDIR/src"
VENV="$HOMEDIR/venv"
STORE="$COLD/rea-video"
WORK="$STORE/work"
PICKS="$HOMEDIR/picks.json"
YTDLP="$MUX_HOME/motion/venv/bin/yt-dlp"
REPO="https://github.com/JuneYaooo/rea-video.git"
REV="497b363cda6e92234b2091bad30cea6330e32078"
PY="$(command -v python3.12 || command -v python3)"
[ "$(uname -s)" = Darwin ] || { echo "Run this on the Mac."; exit 2; }
command -v ffmpeg >/dev/null || { echo "✗ ffmpeg is needed (brew install ffmpeg)"; exit 1; }
drive_online() { [ -d "$COLD" ] && [ "$(stat -f %d "$DRIVE")" != "$(stat -f %d /)" ]; }
js() { node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);$1})"; }
drive_online || { echo "✗ the external drive ($DRIVE) is not connected: models, caches and videos go to it"; exit 1; }
mkdir -p "$HOMEDIR" "$STORE/models" "$STORE/pip-cache" "$STORE/vlm-cache" "$WORK"
chmod 700 "$HOMEDIR" "$WORK"

# Everything rea-video reads from the environment, set here and nowhere else.
unset GEMINI_API_KEY GOOGLE_API_KEY REA_GEMINI_MODEL REA_GEMINI_BASE_URL REA_VLM_READER REA_VLM_VIDEO_READER \
  REA_VLM_WHOLE_READER CAPSULE_CINEMA_ROOT REA_VLM_BASE_URL REA_VLM_API_KEY REA_VLM_MODEL 2>/dev/null || true
export REA_VIDEO_MODELS="$STORE/models" REA_VIDEO_HOME="$HOMEDIR/home" REA_VLM_CACHE_DIR="$STORE/vlm-cache"
export REA_VLM_PROBE=0 REA_VLM_MEDIA=frames REA_VIDEO_THREADS="${REA_VIDEO_THREADS:-4}" REA_VIDEO_LANG=en
export PIP_CACHE_DIR="$STORE/pip-cache" XDG_CACHE_HOME="$STORE/cache" PYTHONNOUSERSITE=1
RV="$VENV/bin/rea-video"

case "${1:-}" in
--setup)
  echo "→ source at $REV"
  [ -d "$SRC/.git" ] || git clone -q "$REPO" "$SRC"
  git -C "$SRC" fetch -q origin
  git -C "$SRC" -c advice.detachedHead=false checkout -q "$REV"
  [ "$(git -C "$SRC" rev-parse HEAD)" = "$REV" ] || { echo "✗ not at the pinned commit"; exit 1; }
  git -C "$SRC" status --porcelain | grep -q . && { echo "✗ the checkout has local changes"; exit 1; }
  echo "  $(git -C "$SRC" log -1 --format='%h %ad' --date=short)"
  echo "→ venv"
  [ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
  "$VENV/bin/pip" install -q --upgrade pip 2>&1 | grep -v '^\[notice\]' | tail -2 || true
  "$VENV/bin/pip" install -q -e "$SRC[ocr]" 2>&1 | grep -v '^\[notice\]' | tail -3 || true
  # rapidocr-onnxruntime pulls opencv-python, which shares cv2/ with the headless build (the project's own fix)
  "$VENV/bin/pip" uninstall -q -y opencv-python 2>/dev/null || true
  "$VENV/bin/pip" install -q --force-reinstall --no-deps "opencv-python-headless>=4.8,<5" 2>&1 | grep -v '^\[notice\]' | tail -2 || true
  "$VENV/bin/python" -I -c "import cv2, onnxruntime, numpy, videomd, rea_video; print('  opencv', cv2.__version__, '· onnxruntime', onnxruntime.__version__, '· numpy', numpy.__version__)"
  "$VENV/bin/python" -I -c "import rapidocr_onnxruntime" 2>/dev/null && echo "  OCR: rapidocr-onnxruntime (models in the wheel)" || echo "  OCR: not importable"
  echo "→ the audio-separation models, to the drive, checked by SHA-256"
  "$VENV/bin/python" -I -c "
from rea_video import stems, effects
for m in (stems, effects):
    p = m.ensure_model(); print('  ', p.name, round(p.stat().st_size / 1e6), 'MB ok')"
  echo "→ a decompose of a synthetic 8 s clip, tools only"
  T="$WORK/selftest"; rm -rf "$T"; mkdir -p "$T"
  ffmpeg -v error -f lavfi -i "testsrc2=size=640x360:rate=30:duration=4" -f lavfi -i "smptebars=size=640x360:rate=30:duration=4" \
    -f lavfi -i "sine=frequency=440:duration=8" -filter_complex "[0:v][1:v]concat=n=2:v=1:a=0[v]" -map "[v]" -map 2:a \
    -c:v libx264 -pix_fmt yuv420p -c:a aac -shortest "$T/clip.mp4"
  "$RV" decompose "$T/clip.mp4" -o "$T/out" --lang en --no-vlm --no-moments >"$T/log.txt" 2>&1 || { tail -20 "$T/log.txt"; exit 1; }
  "$RV" summary "$T/out/breakdown.json" 2>/dev/null | head -6 | sed 's/^/  /'
  "$RV" videomd "$T/out" --check 2>&1 | tail -2 | sed 's/^/  /'
  rm -rf "$T"
  echo "✓ rea-video $REV in $VENV; models in $REA_VIDEO_MODELS"
  exit 0 ;;
--pick)
  [ -x "$YTDLP" ] || { echo "✗ no yt-dlp in the motion venv: run ./deploy/motion.sh --setup"; exit 1; }
  S="$WORK/search"; rm -rf "$S"; mkdir -p "$S"
  : > "$S/picks.jsonl"
  for q in "dress try on haul sitting talking natural light" "dress try on haul mirror twirl" "dress try on haul runway walk"; do
    "$YTDLP" --flat-playlist -J --no-warnings --ignore-config "ytsearch15:$q" > "$S/search.json" 2>/dev/null </dev/null || { echo "  a search failed"; continue; }
    "$PY" -I - "$S/search.json" "$S/picks.jsonl" "$q" <<'EOF'
import json, sys
j = json.load(open(sys.argv[1])); have = [json.loads(l)["id"] for l in open(sys.argv[2]) if l.strip()]
for e in j.get("entries") or []:
    d = int(e.get("duration") or 0); u = (e.get("url") or "")
    if 120 <= d <= 600 and e.get("id") not in have and "/shorts/" not in u and not e.get("live_status") in ("is_live", "is_upcoming"):
        open(sys.argv[2], "a").write(json.dumps({"id": e["id"], "duration": d, "query": sys.argv[3]}) + "\n")
        print(f"  {len(have) + 1}: {d // 60}:{d % 60:02d} ({sys.argv[3].split(' haul ')[1]})"); break
else:
    print("  none of 2–10 min for this query")
EOF
    rm -f "$S/search.json"
  done
  ( umask 077; "$PY" -I -c "import json,sys;print(json.dumps([json.loads(l) for l in open(sys.argv[1]) if l.strip()]))" "$S/picks.jsonl" > "$PICKS" )
  rm -rf "$S"
  echo "  $(js 'console.log(j.length)' < "$PICKS") picked (kept in a private file)"
  exit 0 ;;
--run)
  N=${2:?"--run N"}; VLM=1; [ "${3:-}" = --no-vlm ] && VLM=
  [ -x "$RV" ] || { echo "✗ run --setup first"; exit 1; }
  [ -s "$PICKS" ] || { echo "✗ run --pick first"; exit 1; }
  ID=$(js "const p=j[$N-1]; if(!p) process.exit(3); console.log(p.id)" < "$PICKS") || { echo "✗ no pick $N"; exit 1; }
  W="$WORK/$N"; rm -rf "$W"; mkdir -p "$W"; chmod 700 "$W"
  echo "→ download (≤ 720p)"
  # with sound first (beats, pacing); then the video alone, the form the pose work downloads reliably
  for F in "bv*[height<=720][ext=mp4]+ba[ext=m4a]/b[height<=720][ext=mp4]/bv*[height<=720]+ba/b[height<=720]" \
           "bv*[height<=720][ext=mp4]/bv*[height<=720]"; do
    "$YTDLP" -q --no-warnings --ignore-config --no-playlist --no-write-info-json -f "$F" --merge-output-format mp4 \
      -o "$W/v.%(ext)s" "https://www.youtube.com/watch?v=$ID" >"$W/dl.txt" 2>&1 </dev/null && break
    # the reason, with the video's id and any address cut out
    tail -2 "$W/dl.txt" | sed -e "s/$ID/<id>/g" -e 's#https\{0,1\}://[^ ]*#<url>#g' | cut -c1-200 | sed 's/^/  yt-dlp: /'
    rm -f "$W"/v.*
  done
  rm -f "$W/dl.txt"
  ls "$W"/v.* >/dev/null 2>&1 || { echo "✗ no download"; rm -rf "$W"; exit 1; }
  V=$(ls "$W"/v.* 2>/dev/null | head -1); [ -n "$V" ] || { echo "✗ no video"; exit 1; }
  ffprobe -v error -select_streams v:0 -show_entries stream=width,height,r_frame_rate -show_entries format=duration -of csv=p=0 "$V" | tr '\n' ' ' | sed 's/^/  /'; echo
  KEY_ID=
  if [ -n "$VLM" ]; then
    . "$MUX_HOME/mux.env"
    MUX="http://127.0.0.1:${MUX_PORT:-7070}"
    api() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$MUX/api/admin$2"; }
    OK=$(api GET /tenants/lan 2>/dev/null | js 'const t=j.tenant||j; const a=t.allowed||[]; const plain=a.filter(x=>!x.startsWith("+")); console.log(t.status==="active" && !t.log_bodies && (plain.length===0 || plain.includes("vision")) ? "yes" : "no")' 2>/dev/null || echo no)
    if [ "$OK" = yes ]; then
      KEYJSON=$(api POST /tenants/lan/keys '{"name":"rea-video.sh (one day)","expiresInDays":1}')
      KEY_ID=$(printf %s "$KEYJSON" | js 'console.log(j.record.id)')
      export REA_VLM_API_KEY="$(printf %s "$KEYJSON" | js 'process.stdout.write(j.key)')"; KEYJSON=
      export REA_VLM_BASE_URL="$MUX/v1" REA_VLM_MODEL=vision REA_VLM_MAX_TOKENS=8000 REA_VLM_TIMEOUT=300
      trap 'api DELETE "/keys/$KEY_ID" >/dev/null 2>&1 || true' EXIT
      echo "  vision: this Mac's mux, route vision, a one-day key (revoked at the end)"
    else
      VLM=; echo "  vision: tenant lan can't be used for it (missing, inactive, logs bodies or no vision): tools only"
    fi
  fi
  echo "→ decompose$( [ -n "$VLM" ] && echo ' with vision' || echo ', tools only')"
  set +e
  "$RV" decompose "$V" -o "$W/out" --lang en --no-moments --workers 2 --max-vlm-shots 40 \
    $( [ -n "$VLM" ] && echo --vlm || echo --no-vlm ) > "$W/log.txt" 2>&1
  RC=$?
  set -e
  rm -f "$W"/v.*
  echo "  the source video is deleted (exit $RC)"
  grep -iE "warn|error|VLM" "$W/log.txt" | grep -vE "https?://" | tail -12 | cut -c1-200 | sed 's/^/  log: /'
  [ "$RC" = 0 ] && [ -s "$W/out/VIDEO.md" ] || { echo "✗ decompose failed"; exit 1; }
  "$RV" summary "$W/out/breakdown.json" 2>/dev/null | head -4 | cut -c1-200 | sed 's/^/  /'
  rm -rf "$W/out/stems" "$W/out/sfx" "$W/out/packaging/stickers"
  ( cd "$W/out" && COPYFILE_DISABLE=1 tar --exclude='*.jpg' --exclude='*.png' --exclude='*.mp4' --exclude='*.wav' --exclude='*.webp' --exclude='*.gif' -czf "$W/pkg.tgz" VIDEO.md video breakdown.json 2>/dev/null )
  echo "PKG-BEGIN $(wc -c < "$W/pkg.tgz" | tr -d ' ')"; base64 < "$W/pkg.tgz" | fold -w 160; echo "PKG-END"
  rm -f "$W/pkg.tgz"
  exit 0 ;;
--frames)
  N=${2:?"--frames N"}; W="$WORK/$N/out"
  [ -d "$W/shots" ] || { echo "✗ no breakdown for $N: --run $N first"; exit 1; }
  "$VENV/bin/python" -I - "$W" "$WORK/$N/sheet.jpg" "$WORK/$N/board.jpg" <<'EOF'
import json, sys
from pathlib import Path
from PIL import Image, ImageDraw
out = Path(sys.argv[1]); b = json.load(open(out / "breakdown.json"))
shots = b.get("shots") or []
cells = []
for i, s in enumerate(shots[:60]):
    f = out / ((s.get("assets") or {}).get("first_frame") or "")
    if f.is_file():
        im = Image.open(f).convert("RGB"); im.thumbnail((320, 320)); cells.append((i + 1, im))
if cells:
    w = max(c[1].width for c in cells); h = max(c[1].height for c in cells); cols = 6 if w < h else 4
    rows = (len(cells) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * w, rows * h), "black"); d = ImageDraw.Draw(sheet)
    for k, (n, im) in enumerate(cells):
        x, y = (k % cols) * w, (k // cols) * h; sheet.paste(im, (x, y)); d.rectangle([x, y, x + 34, y + 18], fill="black"); d.text((x + 4, y + 3), f"#{n}", fill="white")
    sheet.save(sys.argv[2], quality=72)
sb = out / "storyboard.jpg"
if sb.is_file():
    im = Image.open(sb).convert("RGB"); im.thumbnail((1600, 4000)); im.save(sys.argv[3], quality=72)
print(f"  {len(cells)} shots on the sheet")
EOF
  [ -s "$WORK/$N/sheet.jpg" ] && { echo "SHEET-BEGIN"; base64 < "$WORK/$N/sheet.jpg" | fold -w 160; echo "SHEET-END"; }
  [ -s "$WORK/$N/board.jpg" ] && { echo "BOARD-BEGIN"; base64 < "$WORK/$N/board.jpg" | fold -w 160; echo "BOARD-END"; }
  rm -f "$WORK/$N/sheet.jpg" "$WORK/$N/board.jpg"
  exit 0 ;;
--batch)
  # several picks in one job (the Mac runs one job at a time and others queue): --run then --frames for each
  shift; RC=0
  for N in "$@"; do "$0" --run "$N" || RC=1; "$0" --frames "$N" || RC=1; done
  exit $RC ;;
--clean)
  rm -rf "$WORK" "$PICKS"
  echo "✓ work folders, frames and picks deleted"
  exit 0 ;;
*) sed -n '2,25p' "$0"; exit 2 ;;
esac
