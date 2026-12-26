#!/bin/sh
# Performer renders on this Mac (Thread's Character and performance): a take of the grey Performer (MPFB's MakeHuman
# human with the CC0 faceunits01 ARKit face units, keyed every frame, the head turned on a neck armature) rendered by
# Blender's Eevee in clay as an mp4. Served by the scene server (com.mux.scene-render, :8319) next to scene renders, on
# the route scene-render: POST /v1/scenes/performances. Contract, licences and measurements: docs/performer-render.md.
#   ./deploy/performer-render.sh            check Blender, MPFB, the MakeHuman packs and ffmpeg; run the checks without
#                                           Blender; build and restart mux on this tree (when no request is in flight);
#                                           reload the scene server (deploy/scene-render.sh --no-test); then render the
#                                           5 s test take through this Mac's mux and print its time and peak memory, and
#                                           a 384-px copy as base64 between B64-BEGIN/B64-END
#   ./deploy/performer-render.sh --no-test  the same without the test render
#   ./deploy/performer-render.sh --railway  after that, Railway mux from origin/main (deploy/scene-render.sh --railway:
#                                           the gateway needs the new routes; `thread` already has scene-render)
# Nothing loaded is unloaded. Keys and tokens are never printed.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MUX_HOME="$HOME/.mux"
BLENDER="${MUX_SCENE_BLENDER:-/Applications/Blender.app/Contents/MacOS/Blender}"
TEST=1 RAILWAY=
for a in "$@"; do case "$a" in --no-test) TEST= ;; --railway) RAILWAY=1 ;; *) echo "unknown flag $a"; exit 2 ;; esac; done
[ "$(uname -s)" = Darwin ] || { echo "Run this on the Mac."; exit 2; }
. "$MUX_HOME/mux.env"
MUX="http://127.0.0.1:${MUX_PORT:-7070}"
U="gui/$(id -u)"
api() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$MUX/api/admin$2"; }
js() { node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);$1})"; }
PY="$(command -v python3.12 || command -v python3)"

echo "→ Blender, MPFB, the MakeHuman packs, ffmpeg"
[ -x "$BLENDER" ] || { echo "✗ no Blender at $BLENDER"; exit 1; }
"$BLENDER" -b --version 2>/dev/null | head -1 | sed 's/^/  /'
"$BLENDER" -b --command extension list 2>/dev/null | grep -qi mpfb || { echo "✗ MPFB is not installed in Blender: run ./deploy/face-rig.sh --render once"; exit 1; }
UD="$HOME/Library/Application Support/Blender/5.3/extensions/.user/blender_org/mpfb/data"
for d in eyes eyebrows eyelashes teeth tongue targets; do
  n=$(find "$UD/$d" -type f 2>/dev/null | wc -l | tr -d ' ')
  echo "  MPFB user data $d: $n files"
  [ "$n" -gt 0 ] || { echo "✗ the MakeHuman packs are not in MPFB's user data: run ./deploy/face-rig.sh --render once"; exit 1; }
done
FFMPEG="$(command -v ffmpeg || echo /opt/homebrew/bin/ffmpeg)"
[ -x "$FFMPEG" ] || { echo "✗ no ffmpeg (brew install ffmpeg)"; exit 1; }
echo "  ffmpeg: $("$FFMPEG" -version | head -1 | cut -d' ' -f1-3)"

echo "→ the checks without Blender"
"$PY" -I "$ROOT/server/rig/test_performance_lib.py" 2>&1 | tail -1
"$PY" -I "$ROOT/server/scene/test_scene_server.py" 2>&1 | tail -1

echo "→ mux: build, then restart with no request in flight"
(cd "$ROOT" && npm run build >/dev/null) || { echo "✗ npm run build"; exit 1; }
i=0
until api GET /system | js 'const n=Object.values(j.inflight||{}).reduce((a,b)=>a+b,0);process.exit(n?1:0)'; do
  i=$((i + 1)); [ $i -lt 300 ] || { echo "  still busy after 5 minutes: restarting anyway"; break; }; sleep 1
done
launchctl kickstart -k "$U/com.mux.server"
i=0; until api GET /routes >/dev/null 2>&1; do i=$((i + 1)); [ $i -lt 60 ] || { echo "✗ mux did not come back"; exit 1; }; sleep 2; done
echo "  mux is back"

echo "→ the scene server, reloaded with this tree once no render runs"
i=0
until curl -sf "http://127.0.0.1:8319/v1/models" 2>/dev/null | js 'process.exit(j.data[0].loaded?1:0)'; do
  curl -sf -o /dev/null "http://127.0.0.1:8319/health" || break  # not running: scene-render.sh starts it
  i=$((i + 1)); [ $i -lt 600 ] || { echo "  a render still runs after 10 minutes: reloading anyway"; break; }; sleep 1
done
"$ROOT/deploy/scene-render.sh" --no-test $( [ -n "$RAILWAY" ] && echo --railway ) || { echo "✗ deploy/scene-render.sh failed: see above"; exit 1; }

if [ -n "$TEST" ]; then
  echo "→ a test render through this Mac's mux: 5 s at 24 fps, 768x1344, head and shoulders, final (snarl, tongue, a look and a turn)"
  api PUT /tenants/scene-check '{"name":"scene check (deploy/scene-render.sh)","status":"active","default_route":"auto"}' >/dev/null
  KEYJSON=$(api POST /tenants/scene-check/keys '{"name":"performer-render.sh","expiresInDays":1}')
  KEY_ID=$(printf %s "$KEYJSON" | js 'console.log(j.record.id)')
  KEYFILE=$(mktemp "$MUX_HOME/.perf-key.XXXXXX"); chmod 600 "$KEYFILE"
  printf %s "$KEYJSON" | js 'process.stdout.write(j.key)' > "$KEYFILE"
  OUT="$MUX_HOME/logs/performer-render-test"
  OK=1
  "$PY" -I "$ROOT/server/rig/try_performance.py" --base "$MUX/v1" --key-file "$KEYFILE" --out "$OUT" || OK=
  rm -f "$KEYFILE"; api DELETE "/keys/$KEY_ID" >/dev/null || true
  [ -n "$OK" ] || { echo "✗ the test render did not pass: see above and $MUX_HOME/logs/scene-render.log"; exit 1; }
  echo "  swap now: $(sysctl -n vm.swapusage | awk '{print $6}')"
  # a small copy for the log (the ops log returns its last 400 lines): 384 px wide, and the middle frame as a PNG
  "$FFMPEG" -v error -y -i "$OUT/performer.mp4" -vf scale=384:-2 -c:v libx264 -crf 30 -pix_fmt yuv420p "$OUT/small.mp4"
  "$FFMPEG" -v error -y -ss 3.7 -i "$OUT/performer.mp4" -frames:v 1 "$OUT/frame-3.7s.png"
  echo "B64-BEGIN"; base64 -i "$OUT/small.mp4" | fold -w 160; echo "B64-END"
  cat "$OUT/stats.json" | tr -d '\n' | sed 's/^/  stats: /'; echo
fi
echo "✓ performer-render: POST /v1/scenes/performances on mux (route scene-render, model blender on :8319)"
