#!/bin/sh
# LoRAs on this Mac (docs/loras.md): the library in ~/.mux/loras, the built-in camera LoRAs for video-hq, mux and the
# image and video-hq servers restarted on the new code, Lightricks' seven camera LoRAs (LTX-2 19B, a trial on LTX-2.3),
# then one image with a test LoRA, and four 2 s video-hq clips from one first frame (none, dolly-in, jib-up, static) with
# their times and peak memory, side by side in ~/.mux/logs/loras-camera/ for the owner to judge.
#   ./deploy/loras.sh            all of it
#   ./deploy/loras.sh --no-test  without the test image and the camera clips (the LoRAs are still fetched)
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

echo "→ built-in camera LoRAs: Lightricks' seven LTX-2 19B camera LoRAs, a trial on LTX-2.3 (owner, 2026-12-23)"
echo "  pinned to a commit, SHA-256 checked by mux as they land (4 × 0.3 GB, 3 × 2.2 GB; LTX-2 Community License, credit Lightricks)"
api POST /loras/builtins >/dev/null || { echo "✗ mux refused the built-ins"; exit 1; }
for i in $(seq 1 720); do
  st=$(api GET /loras | js 'const c=j.data.filter(l=>l.id.startsWith("ltx-camera-"));const f=c.filter(l=>l.status==="failed");if(f.length){console.log("failed "+f.map(l=>l.id+": "+l.error).join("; "));return}console.log(c.length===7&&c.every(l=>l.status==="ready")?"ready":"fetching "+c.filter(l=>l.status==="ready").length+"/7")')
  case "$st" in ready) echo "  all seven ready"; break ;; failed*) echo "✗ $st"; exit 1 ;; *) [ $((i % 12)) = 1 ] && echo "  $st"; sleep 5 ;; esac
done
[ "$st" = ready ] || { echo "✗ the camera LoRAs did not arrive in an hour"; exit 1; }

[ -z "$TEST" ] || command -v ffmpeg >/dev/null || { echo "ffmpeg is needed for the side-by-side clips (brew install ffmpeg)"; exit 1; }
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

# The camera check: a first frame made like Thread's approved frames (route image, no LoRA), then the same 2 s clip from
# it without a LoRA, with dolly-in, with jib-up and with static: same frame, prompt and seed, so only the LoRA differs
OUT="$MUX_HOME/logs/loras-camera"
mkdir -p "$OUT"
echo "→ the first frame (route image, 1344x768) for the camera clips"
v1 POST /images/generations '{"model":"image","prompt":"A sunlit museum hall with tall arched windows, a marble bench in the middle, a doorway at the far end, photograph, eye level","size":"1344x768","seed":11}' > "$OUT/frame.json"
node -e 'const j=require(process.argv[1]);if(!j.data){console.log("✗ "+JSON.stringify(j.error));process.exit(1)}require("fs").writeFileSync(process.argv[2],Buffer.from(j.data[0].b64_json,"base64"))' "$OUT/frame.json" "$OUT/frame.png"
FRAME_FILE="$OUT/frame.json"
clip() {   # clip <name> <lora id or ""> <prompt>
  body=$(node -e 'const [f,id,prompt]=process.argv.slice(1);const img=require(f).data[0].b64_json;console.log(JSON.stringify({model:"video-hq",prompt,seconds:2,size:"768x448",seed:7,image_b64:img,...(id?{loras:[{id,scale:1}]}:{})}))' "$FRAME_FILE" "$2" "$3")
  ID=$(printf '%s' "$body" | curl -sS -H "Authorization: Bearer $KEY" -H "content-type: application/json" --data-binary @- "$LOCAL/v1/videos/generations" | js 'if(!j.id){console.error(JSON.stringify(j));process.exit(1)}console.log(j.id)')
  T0=$(date +%s)
  while :; do
    S=$(v1 GET "/videos/$ID" | js 'console.log(j.status+(j.error?" "+j.error.message:"")+(j.stats?" — "+j.stats.seconds+" s, peak "+j.stats.peak_gb+" GB":"")+(j.loras_applied?" — loras_applied "+j.loras_applied.map(l=>l.id).join(","):""))')
    case "$S" in succeeded*) break ;; failed*|cancelled*) echo "✗ $1: $S (see $MUX_HOME/logs/video-hq.log)"; exit 1 ;; esac
    [ $(( $(date +%s) - T0 )) -lt 3600 ] || { echo "✗ $1: not done after an hour"; exit 1; }
    sleep 10
  done
  curl -sf -H "Authorization: Bearer $KEY" -o "$OUT/$1.mp4" "$LOCAL/v1/videos/$ID/content"
  echo "  $1: $S (wall $(( $(date +%s) - T0 )) s)"
}
echo "→ four 2 s video-hq clips from that frame (768x448, seed 7): none, dolly-in, jib-up, static"
clip none "" "A sunlit museum hall with tall arched windows and a marble bench, quiet, natural light"
clip dolly-in ltx-camera-dolly-in "The camera dollies in toward the doorway at the far end of the sunlit museum hall, past the marble bench"
clip jib-up ltx-camera-jib-up "The camera rises up on a jib to the tops of the tall arched windows of the sunlit museum hall"
clip static ltx-camera-static "A sunlit museum hall with tall arched windows and a marble bench, the camera holds still"
echo "→ side by side"
ffmpeg -v error -y -i "$OUT/none.mp4" -i "$OUT/dolly-in.mp4" -filter_complex hstack=inputs=2 "$OUT/none-vs-dolly-in.mp4"
ffmpeg -v error -y -i "$OUT/none.mp4" -i "$OUT/dolly-in.mp4" -i "$OUT/jib-up.mp4" -i "$OUT/static.mp4" \
  -filter_complex "[0][1]hstack=inputs=2[top];[2][3]hstack=inputs=2[bottom];[top][bottom]vstack=inputs=2" "$OUT/grid.mp4"
echo "  $OUT: none-vs-dolly-in.mp4 (left none, right dolly-in), grid.mp4 (none | dolly-in / jib-up | static), each clip alone, frame.png"
echo "  Judge whether each move happens; these are LTX-2 19B LoRAs on LTX-2.3, a trial."
echo "✓ LoRAs on this Mac — record the times and peaks above in docs/loras.md"
