#!/bin/sh
# LoRAs on this Mac (docs/loras.md): the library in ~/.mux/loras, the built-in camera LoRAs for video-hq, mux and the
# image and video-hq servers restarted on the new code, then one image with a test LoRA and one 2 s video-hq clip with
# ltx-camera-dolly-in, with their times and peak memory.
#   ./deploy/loras.sh            all of it
#   ./deploy/loras.sh --no-test  without the image and the clip
# Run it from a tree on main that has the LoRA code (git pull --ff-only first). Nothing is restarted while it works:
# each server is restarted only once it says it has no job. Keys and tokens are never printed.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MUX_HOME="$HOME/.mux"
LIB="$MUX_HOME/loras"
TEST=1
for a in "$@"; do case "$a" in --no-test) TEST= ;; *) echo "unknown flag $a"; exit 2 ;; esac; done
[ "$(uname -s)" = Darwin ] && [ "$(uname -m)" = arm64 ] || { echo "Run this on the Mac (Apple Silicon)."; exit 2; }
. "$MUX_HOME/mux.env"
LOCAL="http://127.0.0.1:${MUX_PORT:-7070}"
api() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$LOCAL/api/admin$2"; }
js() { node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);$1})"; }
U="gui/$(id -u)"

# Built-in LoRAs: id | kind | Hugging Face repo | pinned revision | file | SHA-256 | licence | credit.
# Lightricks has published no camera-control LoRA for LTX-2.3 (checked on Hugging Face 2026-12-23: its seven camera
# LoRAs — dolly in/out/left/right, jib up/down, static — are for LTX-2 19B, `Lightricks/LTX-2-19b-LoRA-Camera-Control-*`).
# So, as agreed, no camera id is registered and Thread falls back to the prompt. When Lightricks publishes LTX-2.3 ones,
# add a line per move here (ids ltx-camera-dolly-in, -dolly-out, -dolly-left, -dolly-right, -jib-up, -jib-down, -static)
# and run this again. docs/loras.md lists the 19B ones with their pins and why they are not used.
BUILTINS=""

echo "→ the library: $LIB/{flux2,flux3,ltx2}"
mkdir -p "$LIB/flux2" "$LIB/flux3" "$LIB/ltx2" "$LIB/tmp"
rm -f "$LIB"/tmp/*.part 2>/dev/null || true

echo "→ mux: build, then restart when idle"
(cd "$ROOT" && npm run build >/dev/null) || { echo "✗ npm run build"; exit 1; }
idle() {   # a model server on this port with no job in hand (its /health says jobs 0 and not busy), or not running
  curl -sf -m 5 "http://127.0.0.1:$1/health" 2>/dev/null | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const d=(JSON.parse(s).data)||[];process.exit(d.some(m=>m.jobs>0||m.busy)?1:0)})" || ! curl -sf -m 5 -o /dev/null "http://127.0.0.1:$1/health"
}
wait_idle() {
  i=0; until idle "$1"; do [ $i = 0 ] && echo "  $2 has a job: waiting for it"; i=$((i + 1)); [ $i -lt 360 ] || { echo "✗ $2 still busy after 30 minutes"; exit 1; }; sleep 5; done
}
wait_idle 8312 "the image server"
wait_idle 8330 "the video-hq server"
launchctl kickstart -k "$U/com.mux.server"
i=0; until curl -sf "$LOCAL/health" 2>/dev/null | grep -q '"loras"'; do i=$((i + 1)); [ $i -lt 60 ] || { echo "✗ mux did not come back with LoRAs (is this tree on main with the LoRA code?)"; exit 1; }; sleep 3; done
echo "  mux is back, with LoRAs"
for svc in com.mux.images com.mux.video-hq; do
  if launchctl print "$U/$svc" >/dev/null 2>&1; then launchctl kickstart -k "$U/$svc"; echo "  restarted $svc (it reads loras now)"; fi
done
sleep 5

echo "→ built-in LoRAs (pinned, SHA-256 checked by mux as they land)"
if [ -z "$BUILTINS" ]; then
  echo "  none: Lightricks has no LTX-2.3 camera LoRA yet (docs/loras.md); Thread falls back to the prompt for camera moves"
fi
echo "$BUILTINS" | while IFS='|' read -r id kind repo rev file sha licence credit; do
  [ -n "$id" ] || continue
  body=$(node -e 'const [id,kind,repo,rev,file,sha,licence,credit]=process.argv.slice(1);console.log(JSON.stringify({id,kind,url:`https://huggingface.co/${repo}/resolve/${rev}/${file}`,sha256:sha,licence,credit,name:id}))' "$id" "$kind" "$repo" "$rev" "$file" "$sha" "$licence" "$credit")
  have=$(api GET /loras | js "const l=j.data.find(x=>x.id==='$id');console.log(l&&l.status==='ready'&&l.sha256==='$sha'?'yes':'no')")
  [ "$have" = yes ] && { echo "  $id: already here"; continue; }
  api POST /loras "$body" >/dev/null || { echo "✗ $id: mux refused it"; exit 1; }
  for i in $(seq 1 360); do
    st=$(api GET /loras | js "const l=j.data.find(x=>x.id==='$id');console.log(l?l.status+(l.error?' '+l.error:''):'gone')")
    case "$st" in ready*) echo "  $id: ready"; break ;; fetching*) sleep 5 ;; *) echo "✗ $id: $st"; exit 1 ;; esac
  done
done

[ -n "$TEST" ] || { echo "✓ LoRAs: library in $LIB, mux and the model servers on the new code (no test)"; exit 0; }

echo "→ a test tenant (loras-test: image and +video-hq) with a key of its own, removed at the end"
api PUT /tenants/loras-test '{"name":"LoRA test (deploy/loras.sh)","allowed":["image","+video-hq"]}' >/dev/null
KEY=$(api POST /tenants/loras-test/keys '{"name":"deploy/loras.sh"}' | js 'console.log(j.key)')
cleanup() { api DELETE /loras/pixel-art-test >/dev/null 2>&1 || true; api DELETE /tenants/loras-test >/dev/null 2>&1 || true; }
trap cleanup EXIT
v1() { curl -sS -H "Authorization: Bearer $KEY" -H "content-type: application/json" ${3:+-d "$3"} -X "$1" "$LOCAL/v1$2"; }

# The test LoRA: Limbicnation/pixel-art-lora (Apache-2.0), FLUX.2 klein 4B, pinned and hash-checked; for loras-test only
echo "→ the test LoRA pixel-art-test (Limbicnation/pixel-art-lora @ 0ac8e5c, Apache-2.0, 310 MB)"
api DELETE /loras/pixel-art-test >/dev/null 2>&1 || true
api POST /loras '{"id":"pixel-art-test","name":"Pixel art (test)","kind":"style","url":"https://huggingface.co/Limbicnation/pixel-art-lora/resolve/0ac8e5c3400af68228811edc324721e25fc26777/pytorch_lora_weights.safetensors","sha256":"72ac6e652196cd9f450d4d3256d197978d3fa690e22dc21361d3bd4fb4e8250e","licence":"Apache-2.0","credit":"Limbicnation (huggingface.co/Limbicnation/pixel-art-lora)","trigger_words":["pixel art"],"tenants":["loras-test"]}' >/dev/null
for i in $(seq 1 240); do
  st=$(api GET /loras | js "const l=j.data.find(x=>x.id==='pixel-art-test');console.log(l?l.status+(l.error?' '+l.error:''):'gone')")
  case "$st" in ready*) echo "  ready"; break ;; fetching*) sleep 3 ;; *) echo "✗ pixel-art-test: $st"; exit 1 ;; esac
done

echo "→ one image with it (route image, 1024x1024)"
T0=$(date +%s)
v1 POST /images/generations '{"model":"image","prompt":"pixel art, a small red fox in a snowy forest, game sprite","size":"1024x1024","seed":3,"loras":[{"id":"pixel-art-test","scale":1}]}' > "$MUX_HOME/logs/loras-test-image.json"
node -e 'const j=require(process.argv[1]);if(!j.data){console.log("✗ "+JSON.stringify(j.error));process.exit(1)}require("fs").writeFileSync(process.argv[2],Buffer.from(j.data[0].b64_json,"base64"));console.log("  loras_applied "+JSON.stringify(j.loras_applied))' "$MUX_HOME/logs/loras-test-image.json" "$MUX_HOME/logs/loras-test.png"
echo "  $(( $(date +%s) - T0 )) s; wrote $MUX_HOME/logs/loras-test.png"
grep "request done" "$MUX_HOME/logs/images.log" 2>/dev/null | tail -1 | sed 's/^/  image server: /' || true

echo "→ one 2 s video-hq clip with ltx-camera-dolly-in (768x448)"
HAS=$(v1 GET /loras | js 'console.log(j.data.some(l=>l.id==="ltx-camera-dolly-in"&&l.status==="ready")?"yes":"no")')
if [ "$HAS" != yes ]; then
  echo "  skipped: ltx-camera-dolly-in is not in the library (no LTX-2.3 camera LoRA from Lightricks yet; docs/loras.md)"
else
  ID=$(v1 POST /videos/generations '{"model":"video-hq","prompt":"A long hallway with tall windows, the camera moves forward toward the door at the end","seconds":2,"size":"768x448","seed":7,"loras":[{"id":"ltx-camera-dolly-in","scale":1}]}' | js 'if(!j.id){console.error(JSON.stringify(j));process.exit(1)}console.log(j.id)')
  T0=$(date +%s)
  while :; do
    S=$(v1 GET "/videos/$ID" | js 'console.log(j.status+" "+Math.round((j.progress||0)*100)+"%"+(j.error?" "+j.error.message:"")+(j.stats?" "+j.stats.seconds+" s, peak "+j.stats.peak_gb+" GB":"")+(j.loras_applied?" loras_applied "+JSON.stringify(j.loras_applied):""))')
    case "$S" in succeeded*) echo "  $S"; break ;; failed*|cancelled*) echo "✗ clip: $S (see $MUX_HOME/logs/video-hq.log)"; exit 1 ;; esac
    [ $(( $(date +%s) - T0 )) -lt 3600 ] || { echo "✗ clip: not done after an hour ($S)"; exit 1; }
    sleep 15
  done
  curl -sf -H "Authorization: Bearer $KEY" -o "$MUX_HOME/logs/loras-test-dolly-in.mp4" "$LOCAL/v1/videos/$ID/content"
  echo "  $(( $(date +%s) - T0 )) s; wrote $MUX_HOME/logs/loras-test-dolly-in.mp4"
fi
echo "✓ LoRAs on this Mac — record the times and peaks above in docs/loras.md"
