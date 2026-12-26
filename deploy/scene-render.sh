#!/bin/sh
# Scene renders on this Mac, as a mux model: Thread's set (a GLB) dressed with PBR materials, a ground, a sky and CC0
# plants and rendered with Blender's Cycles on the Metal GPU, a colour picture and an exact depth per camera. The hidden
# builder behind Thread's Sets. Why, the contract, the material library, the asset licences and what is measured:
# docs/scene-render.md.
#   ./deploy/scene-render.sh            check Blender, fetch the CC0 assets once (Poly Haven, ~375 MB, pinned), (re)load
#                                       the agent, register the model and route, then render the test house (draft)
#                                       through this Mac's mux and print the time and memory it took
#   ./deploy/scene-render.sh --no-test  the same without the test render
#   ./deploy/scene-render.sh --measure  after that, the numbers for docs/scene-render.md: the house and a ~200k-triangle
#                                       street, draft and final, into ~/.mux/logs/scene-render-measure/
#   ./deploy/scene-render.sh --railway  after that, Railway mux from a clean worktree of origin/main (the route
#                                       scene-render needs the new gateway), and scene-render allowed for `thread`
# server/scene/scene_server.py runs on 127.0.0.1:8319 (com.mux.scene-render) with the system's python3 (standard
# library only); each render is its own headless Blender (`Blender -b --factory-startup`), so nothing is held between
# renders. A GUI Blender (e.g. with its MCP add-on on :9876) is a different process and is never touched. It becomes the
# model `blender` on the route `scene-render`; a gateway that has this Mac as a node gets it as mac-studio/blender.
# Nothing loaded is unloaded by this script. Keys and tokens are never printed.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MUX_HOME="$HOME/.mux"
AGENTS="$HOME/Library/LaunchAgents"
PORT=8319
MODEL_ID=blender
BLENDER="${MUX_SCENE_BLENDER:-/Applications/Blender.app/Contents/MacOS/Blender}"
ASSETS="$MUX_HOME/scene-assets"
WORK="$MUX_HOME/scene-render"
TEST=1 MEASURE= RAILWAY=
for a in "$@"; do case "$a" in --no-test) TEST= ;; --measure) MEASURE=1 ;; --railway) RAILWAY=1 ;; *) echo "unknown flag $a"; exit 2 ;; esac; done
[ "$(uname -s)" = Darwin ] || { echo "Run this on the Mac."; exit 2; }
[ "$(uname -m)" = arm64 ] || { echo "Apple Silicon is needed (Cycles on Metal)."; exit 2; }
. "$MUX_HOME/mux.env"
MUX="http://127.0.0.1:${MUX_PORT:-7070}"
mkdir -p "$MUX_HOME/logs" "$AGENTS" "$WORK/jobs" "$WORK/test"
api() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$MUX/api/admin$2"; }
js() { node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);$1})"; }

echo "→ Blender"
[ -x "$BLENDER" ] || { echo "✗ no Blender at $BLENDER: install Blender 5.3 (blender.org, GPL-2.0-or-later) into /Applications"; exit 1; }
VER=$("$BLENDER" -b --factory-startup --version 2>/dev/null | awk '/^Blender/ { print $2; exit }')
case "$VER" in 5.*) echo "  Blender $VER (Cycles, Metal)" ;; *) echo "✗ Blender $VER: this was written against 5.3 (the sky model, the Principled BSDF's inputs); install 5.3"; exit 1 ;; esac
PY="$(command -v python3.12 || command -v python3)"
"$PY" -I -c 'import sys; assert sys.version_info >= (3, 9)' || { echo "✗ python3 3.9 or newer is needed"; exit 1; }

echo "→ CC0 assets (Poly Haven: textures, plants, two skies) into $ASSETS, once"
"$PY" -I "$ROOT/server/scene/fetch_assets.py" --dir "$ASSETS" --max-gb 2 --floor-gb 15
if [ ! -f "$ASSETS/plants.blend" ] || [ "$ASSETS/index.json" -nt "$ASSETS/plants.blend" ] || [ "$ROOT/server/scene/prepare_plants.py" -nt "$ASSETS/plants.blend" ]; then
  echo "  the plants made ready to scatter (plants.blend, ~560 MB, once)"
  "$BLENDER" -b --factory-startup --python "$ROOT/server/scene/prepare_plants.py" -- "$ASSETS" 2>/dev/null | grep '^MUX' | sed 's/^MUX /  /'
fi

echo "→ the checks without Blender"
"$PY" -I "$ROOT/server/scene/test_scene_lib.py" 2>&1 | tail -1
"$PY" -I "$ROOT/server/scene/test_scene_server.py" 2>&1 | tail -1

echo "→ launchd agent com.mux.scene-render on :$PORT"
cat > "$AGENTS/com.mux.scene-render.plist" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.mux.scene-render</string>
  <key>ProgramArguments</key><array><string>$PY</string><string>-I</string><string>$ROOT/server/scene/scene_server.py</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardOutPath</key><string>$MUX_HOME/logs/scene-render.log</string>
  <key>StandardErrorPath</key><string>$MUX_HOME/logs/scene-render.log</string>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
    <key>MUX_SCENE_PORT</key><string>$PORT</string>
    <key>MUX_SCENE_MODEL</key><string>$MODEL_ID</string>
    <key>MUX_SCENE_BLENDER</key><string>$BLENDER</string>
    <key>MUX_SCENE_ASSETS</key><string>$ASSETS</string>
    <key>MUX_SCENE_WORK</key><string>$WORK/jobs</string>
  </dict>
</dict></plist>
PL
launchctl bootout "gui/$(id -u)/com.mux.scene-render" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$AGENTS/com.mux.scene-render.plist"
for i in $(seq 1 20); do curl -sf -o /dev/null "http://127.0.0.1:$PORT/health" && break; sleep 1; done
curl -sf -o /dev/null "http://127.0.0.1:$PORT/health" || { echo "✗ the scene server is not up: see $MUX_HOME/logs/scene-render.log"; exit 1; }

echo "→ model $MODEL_ID and route scene-render in mux"
api GET /routes | js 'process.exit(j.some(r=>r.name==="scene-render"&&r.kind==="scene-render")?0:1)' \
  || { echo "✗ this mux has no route scene-render of kind scene-render: npm run build and restart mux (com.mux.server) on this branch first"; exit 1; }
NOTES="Blender $VER (GPL-2.0-or-later; its output is ours) headless, Cycles on Metal: Thread's set (GLB) dressed with PBR materials from its slots and words, a ground, a physical sky (or a CC0 HDRI for overcast and night), CC0 plants (Poly Haven, CC0 1.0), rendered per camera: colour PNG and 16-bit Z-depth in mm. Async jobs, server/scene/scene_server.py, com.mux.scene-render; one Blender per render (nothing held between), ~6 GB peak for a house, refused with 429 busy when the Mac lacks 8 GB; presence applies (docs/scene-render.md)."
# size_bytes is what a render needs free (measured peaks: docs/scene-render.md): mux lets idle models go to make that
# room first, and the server's /v1/models need_gb says the same while it is idle (runtime/manager.ts roomForService)
MODEL=$(node -e 'console.log(JSON.stringify({id:process.argv[1],display_name:"Blender Cycles (scene render)",kind:"scene-render",backend:"external",base_url:"http://127.0.0.1:"+process.argv[2]+"/v1",upstream_model:process.argv[1],size_bytes:8*1024**3,caps:{quality:8,speed:4},notes:process.argv[3]}))' "$MODEL_ID" "$PORT" "$NOTES")
api POST /models "$MODEL" >/dev/null 2>&1 || api PATCH "/models/$MODEL_ID" "$MODEL" >/dev/null
api PUT /routes/scene-render '{"kind":"scene-render","strategy":"priority","candidates":["'$MODEL_ID'"]}' >/dev/null

echo "→ the test sets (Thread's house from its OBJ if this Mac has it; a ~200k-triangle street made in Thread's terms)"
HOUSE_OBJ="$HOME/_code/tools/blender-thread/out/house.obj"
"$BLENDER" -b --factory-startup --python "$ROOT/server/scene/make_test_sets.py" -- "$WORK/test" $( [ -f "$HOUSE_OBJ" ] && echo "$HOUSE_OBJ" ) 2>/dev/null | grep '^MUX' | sed 's/^MUX /  /'

with_key() { # run "$@" with KEYFILE set to a one-day key of a check tenant on this Mac's mux; the key never printed
  api PUT /tenants/scene-check '{"name":"scene check (deploy/scene-render.sh)","status":"active","default_route":"auto"}' >/dev/null
  KEYJSON=$(api POST /tenants/scene-check/keys '{"name":"scene-render.sh","expiresInDays":1}')
  KEY_ID=$(printf %s "$KEYJSON" | js 'console.log(j.record.id)')
  KEYFILE=$(mktemp "$MUX_HOME/.scene-key.XXXXXX")
  chmod 600 "$KEYFILE"
  printf %s "$KEYJSON" | js 'process.stdout.write(j.key)' > "$KEYFILE"
  OK=1
  "$@" || OK=
  rm -f "$KEYFILE"
  api DELETE "/keys/$KEY_ID" >/dev/null || true
  [ -n "$OK" ]
}
try() { "$PY" -I "$ROOT/server/scene/try_scene.py" --base "$MUX/v1" --key-file "$KEYFILE" "$@"; }

if [ -n "$TEST" ] && [ -f "$WORK/test/house.glb" ]; then
  echo "→ a test render through this Mac's mux: the house, golden hour, draft, two cameras (the first render compiles Cycles' Metal kernels: a minute)"
  with_key try --glb "$WORK/test/house.glb" --set house --quality draft --sky golden --out "$MUX_HOME/logs/scene-render-test" \
    || { echo "✗ the test render did not pass: see above and $MUX_HOME/logs/scene-render.log"; exit 1; }
fi
if [ -n "$MEASURE" ]; then
  echo "→ the numbers for docs/scene-render.md (swap now: $(sysctl -n vm.swapusage | awk '{print $6}'))"
  M="$MUX_HOME/logs/scene-render-measure"
  measure() {
    [ ! -f "$WORK/test/house.glb" ] || for q in draft final; do try --glb "$WORK/test/house.glb" --set house --quality $q --sky golden --out "$M/house-$q"; done
    for q in draft final; do try --glb "$WORK/test/street.glb" --set street --quality $q --sky golden --ground grass --vegetation 0.5 --out "$M/street-$q"; done
  }
  with_key measure || { echo "✗ a measured render failed: see above"; exit 1; }
  echo "  pictures and stats in $M — put the seconds and GB in docs/scene-render.md (Measured on the Mac)"
fi

if [ -n "$RAILWAY" ]; then
  echo "→ Railway mux: deploy origin/main (it must have this change merged), allow scene-render for thread"
  . "$MUX_HOME/railway.env"
  GW="${MUX_GATEWAY_URL:-https://mux-production-0b55.up.railway.app}"
  gw() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_GATEWAY_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$GW/api/admin$2"; }
  git -C "$ROOT" fetch -q origin main
  git -C "$ROOT" cat-file -e origin/main:server/scene/scene_server.py 2>/dev/null || { echo "✗ origin/main has no scene server yet: merge the branch scene-render first"; exit 1; }
  WT=$(mktemp -d /tmp/mux-deploy.XXXXXX) && rmdir "$WT"
  git -C "$ROOT" worktree add --detach "$WT" origin/main >/dev/null
  (cd "$WT" && railway up --detach -p a5bf89be-0ec9-4d3d-afcc-40226c2a86f4 -e production -s mux) || { git -C "$ROOT" worktree remove --force "$WT"; echo "✗ railway up"; exit 1; }
  git -C "$ROOT" worktree remove --force "$WT"
  i=0; until gw GET /routes | js 'process.exit(j.some(r=>r.name==="scene-render")?0:1)' 2>/dev/null; do i=$((i + 10)); [ $i -lt 900 ] || { echo "✗ the gateway has no route scene-render after 15 min"; exit 1; }; sleep 10; done
  i=0; until gw GET /models | js 'process.exit(j.some(m=>m.id==="mac-studio/'$MODEL_ID'"&&m.enabled)?0:1)' 2>/dev/null; do i=$((i + 5)); [ $i -lt 180 ] || { echo "✗ the gateway has not synced mac-studio/$MODEL_ID"; exit 1; }; sleep 5; done
  gw GET /tenants | js 'for (const t of j) if (t.id === "thread" && t.allowed.some((x) => !x.startsWith("+")) && !t.allowed.includes("scene-render")) console.log(JSON.stringify({ allowed: [...t.allowed, "scene-render"] }))' > "$MUX_HOME/logs/scene-render-tenant.json"
  [ -s "$MUX_HOME/logs/scene-render-tenant.json" ] && gw PUT /tenants/thread "$(cat "$MUX_HOME/logs/scene-render-tenant.json")" >/dev/null && echo "  thread: scene-render allowed"
  echo "  ✓ Railway mux: route scene-render → mac-studio/$MODEL_ID"
fi
echo "✓ scene-render: $MODEL_ID on :$PORT — POST /v1/scenes/renders on mux (route scene-render)"
