#!/bin/sh
# Body routes on this Mac (Thread's body sculpt and fit): POST /v1/scenes/bodies/fit (MakeHuman's dials fitted to 1-4
# photos in the body-fit venv) and POST /v1/scenes/bodies (a shaped body GLB with live morphs and the joint offsets of
# the length morphs), served by the scene server (com.mux.scene-render, :8319) on the route scene-render. docs/body-fit.md.
#   ./deploy/body-routes.sh            check the venv and MPFB; run the checks without Blender; build and restart mux on
#                                      this tree when no request is in flight; reload the scene server when no job runs
#                                      (deploy/scene-render.sh --no-test); then, through this Mac's mux: the age floor
#                                      (422), the default body GLB, the body in $BODY_BUILD (JSON) if given, and a fit to
#                                      the photo in B64_00..B64_19 (JPEG base64, joined) if given. The photo is written
#                                      to a private temp file, sent, and deleted; no photo is printed or kept.
#                                      Each GLB is printed gzipped as base64 between GLB-BEGIN <name> / GLB-END.
#   ./deploy/body-routes.sh --no-test  the same without the route check
# No Railway: the gateway there gets these routes when the owner decides. Keys and tokens are never printed.
# mux-lane: gpu (it restarts mux and reloads the scene server, so never beside a render)
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MUX_HOME="$HOME/.mux"
TEST=1
for a in "$@"; do case "$a" in --no-test) TEST= ;; *) echo "unknown flag $a"; exit 2 ;; esac; done
[ "$(uname -s)" = Darwin ] || { echo "Run this on the Mac."; exit 2; }
. "$MUX_HOME/mux.env"
MUX="http://127.0.0.1:${MUX_PORT:-7070}"
U="gui/$(id -u)"
api() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$MUX/api/admin$2"; }
js() { node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);$1})"; }
PY="$(command -v python3.12 || command -v python3)"

echo "→ the body-fit venv and MPFB"
[ -x "$MUX_HOME/body-fit-venv/bin/python" ] || { echo "✗ no body-fit venv: run ./deploy/body-fit.sh --setup"; exit 1; }
ls -d "$HOME/Library/Application Support/Blender/"*/extensions/blender_org/mpfb/data >/dev/null 2>&1 || { echo "✗ MPFB is not installed: run ./deploy/face-rig.sh"; exit 1; }
echo "  ok"

echo "→ the checks without Blender"
"$PY" -I "$ROOT/server/rig/test_body_fit.py" 2>&1 | tail -1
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

echo "→ the scene server, reloaded with this tree once no job runs"
i=0
until curl -sf "http://127.0.0.1:8319/v1/models" 2>/dev/null | js 'process.exit(j.data[0].loaded?1:0)'; do
  curl -sf -o /dev/null "http://127.0.0.1:8319/health" || break  # not running: scene-render.sh starts it
  i=$((i + 1)); [ $i -lt 600 ] || { echo "✗ a job still runs after 10 minutes: not reloading the scene server"; exit 1; }; sleep 1
done
"$ROOT/deploy/scene-render.sh" --no-test || { echo "✗ deploy/scene-render.sh failed: see above"; exit 1; }

if [ -n "$TEST" ]; then
  echo "→ the routes through this Mac's mux"
  api PUT /tenants/scene-check '{"name":"scene check (deploy/scene-render.sh)","status":"active","default_route":"auto"}' >/dev/null
  KEYJSON=$(api POST /tenants/scene-check/keys '{"name":"body-routes.sh","expiresInDays":1}')
  KEY_ID=$(printf %s "$KEYJSON" | js 'console.log(j.record.id)')
  KEYFILE=$(mktemp "$MUX_HOME/.body-key.XXXXXX"); chmod 600 "$KEYFILE"
  printf %s "$KEYJSON" | js 'process.stdout.write(j.key)' > "$KEYFILE"
  OUT="$MUX_HOME/logs/body-routes-test"; mkdir -p "$OUT"
  PHOTO=
  if [ -n "${B64_00:-}" ]; then
    PHOTO=$(mktemp "$MUX_HOME/.body-photo.XXXXXX"); chmod 600 "$PHOTO"
    for n in 00 01 02 03 04 05 06 07 08 09 10 11 12 13 14 15 16 17 18 19; do eval "printf %s \"\${B64_$n:-}\""; done | base64 -D > "$PHOTO"
  fi
  OK=1
  "$PY" -I "$ROOT/server/rig/try_body_routes.py" --base "$MUX/v1" --key-file "$KEYFILE" --out "$OUT" \
    ${BODY_BUILD:+--build "$BODY_BUILD"} ${PHOTO:+--photo "$PHOTO"} || OK=
  rm -f "$KEYFILE"; [ -n "$PHOTO" ] && rm -f "$PHOTO"; api DELETE "/keys/$KEY_ID" >/dev/null || true
  for f in "$OUT"/*.glb; do
    [ -s "$f" ] || continue
    echo "GLB-BEGIN $(basename "$f") $(shasum -a 256 "$f" | cut -c1-16)"; gzip -9c "$f" | base64 | fold -w 160; echo "GLB-END"
  done
  [ -n "$OK" ] || { echo "✗ the route check did not pass: see above and $MUX_HOME/logs/scene-render.log"; exit 1; }
fi
echo "✓ body-routes: /v1/scenes/bodies/fit and /v1/scenes/bodies on this Mac's mux (route scene-render, :8319)"
