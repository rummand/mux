#!/bin/sh
# Ideogram 4.6 Dev on this Mac, for the owner only (docs/ideogram.md): Ideogram's 9.3B model in its fp8 build through
# Ideogram's own code (PyTorch on MPS), as async image jobs on 127.0.0.1:8320 (launchd com.mux.ideogram).
# Licence: Ideogram Non-Commercial Model Agreement. Serving it to third parties needs Ideogram's written agreement, so
# its model is opt-in (caps.optIn) and only a tenant that names its routes reaches it: this script names them for
# `thread`, whose server lets only its instance owner run them.
#   ./deploy/ideogram.sh            the code, venv and weights must be there (docs/ideogram.md, What is installed); the
#                                   tests, com.mux.ideogram, the model ideogram-4.6-dev-fp8 and the routes image-ideogram
#                                   and image-edit-ideogram on this Mac's mux, then one test picture (~3.5 min cold)
#   ./deploy/ideogram.sh --no-test  the same without the test picture
#   ./deploy/ideogram.sh --railway  after that, the routes on Railway mux, named for thread (opt-in); callers go through
#                                   POST /v1/images/jobs
# Keys are never printed.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MUX_HOME="$HOME/.mux"
VENV="$MUX_HOME/ideogram46-venv"
SRC="$MUX_HOME/src/ideogram4.6"
WEIGHTS="$MUX_HOME/models/ideogram-4.6-dev-fp8"
PORT=8320
LABEL=com.mux.ideogram
MODEL_ID=ideogram-4.6-dev-fp8
# Ideogram's code at the commit that was read, and the licence file that was read (2026-12-18)
CODE_REV=8d4685d
LICENSE_SHA=e964eeed3f883008
TEST=1 RAILWAY=
for a in "$@"; do case "$a" in --no-test) TEST= ;; --railway) RAILWAY=1 ;; *) echo "unknown flag $a"; exit 2 ;; esac; done
[ "$(uname -s)" = Darwin ] && [ "$(uname -m)" = arm64 ] || { echo "Run this on the Mac (Apple Silicon)."; exit 2; }
. "$MUX_HOME/mux.env"
js() { c="$1"; shift; node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);$c})" -- "$@"; }

echo "→ Ideogram's code ($SRC @ $CODE_REV) and its venv"
[ -x "$VENV/bin/python" ] || { echo "✗ no $VENV (docs/ideogram.md, What is installed)"; exit 1; }
[ "$(git -C "$SRC" rev-parse --short=7 HEAD)" = "$CODE_REV" ] || { echo "✗ $SRC is not at $CODE_REV: read the new code before serving it"; exit 1; }
grep -q "mux (2026-12-18): Apple's MPS has no float64" "$SRC/src/ideogram4/scheduler.py" \
  || { echo "✗ the MPS patch is missing from $SRC/src/ideogram4/scheduler.py (docs/ideogram.md, First run)"; exit 1; }
"$VENV/bin/python" -c "import torch, ideogram4; assert torch.backends.mps.is_available()" || { echo "✗ ideogram4 or torch with MPS missing in $VENV"; exit 1; }

echo "→ weights and licence in $WEIGHTS"
[ -f "$WEIGHTS/model_index.json" ] || { echo "✗ no weights in $WEIGHTS (hf download ideogram-ai/Ideogram-4.6-dev-fp8 after accepting the gate)"; exit 1; }
LIC="$WEIGHTS/model_licenses/LICENSE-IDEOGRAM-4-6-NON-COMMERCIAL"
[ -f "$LIC" ] && shasum -a 256 "$LIC" | grep -q "^$LICENSE_SHA" \
  || { echo "✗ $LIC is not the licence that was read (SHA-256 differs or missing): read it again before serving"; exit 1; }

echo "→ tests"
"$VENV/bin/python" "$ROOT/server/images/test_ideogram_server.py" >/dev/null

echo "→ $LABEL on :$PORT"
mkdir -p "$MUX_HOME/logs" "$HOME/Library/LaunchAgents"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
 <key>Label</key><string>$LABEL</string>
 <key>ProgramArguments</key><array>
  <string>$VENV/bin/python</string>
  <string>$ROOT/server/images/ideogram_server.py</string>
 </array>
 <key>RunAtLoad</key><true/><key>KeepAlive</key><true/>
 <key>StandardOutPath</key><string>$MUX_HOME/logs/ideogram.log</string>
 <key>StandardErrorPath</key><string>$MUX_HOME/logs/ideogram.log</string>
 <key>EnvironmentVariables</key><dict>
  <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
  <key>MUX_IDEOGRAM_PORT</key><string>$PORT</string>
  <key>MUX_IDEOGRAM_WEIGHTS</key><string>$WEIGHTS</string>
  <key>MUX_IDEOGRAM_IDLE_MIN</key><string>10</string>
  <key>HF_HUB_OFFLINE</key><string>1</string>
  <key>PYTORCH_ENABLE_MPS_FALLBACK</key><string>1</string>
 </dict>
</dict></plist>
PL
plutil -lint "$PLIST" >/dev/null
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
i=0; until curl -fsS "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; do i=$((i + 1)); [ $i -lt 30 ] || { echo "✗ $LABEL did not start: see $MUX_HOME/logs/ideogram.log"; exit 1; }; sleep 2; done

echo "→ model $MODEL_ID and routes image-ideogram, image-edit-ideogram on this Mac's mux (opt-in)"
MUX="http://127.0.0.1:${MUX_PORT:-7070}/api/admin"
adm() { curl -fsS -X "$1" -H "Authorization: Bearer $MUX_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$MUX$2"; }
MODEL_JSON='{"id":"'$MODEL_ID'","display_name":"Ideogram 4.6 Dev fp8 (owner only)","kind":"image","backend":"external","base_url":"http://127.0.0.1:'$PORT'/v1","upstream_model":"'$MODEL_ID'","caps":{"quality":9,"speed":3,"optIn":true},"notes":"Ideogram code + fp8 weights, PyTorch on MPS, async jobs only; Ideogram Non-Commercial Model Agreement: owner only, never a service for others (docs/ideogram.md). ~1 min a picture warm, ~3.5 cold, peak 43 GB; idle-unloaded."}'
adm POST /models "$MODEL_JSON" >/dev/null 2>&1 || adm PATCH "/models/$MODEL_ID" "$MODEL_JSON" >/dev/null
adm PUT /routes/image-ideogram '{"kind":"image","strategy":"priority","description":"Ideogram 4.6 Dev, owner only (opt-in): POST /v1/images/jobs","candidates":["'$MODEL_ID'"]}' >/dev/null
adm PUT /routes/image-edit-ideogram '{"kind":"image","strategy":"priority","description":"Ideogram 4.6 Dev edits from up to 4 references, owner only (opt-in): POST /v1/images/jobs with images","candidates":["'$MODEL_ID'"]}' >/dev/null
# "+name" adds an opt-in route for a tenant without restricting the rest (tenants.ts mayUse)
name_routes() {
  js 'for (const t of j) if (t.id === "thread") { const add = ["+image-ideogram", "+image-edit-ideogram"].filter((r) => !t.allowed.includes(r)); if (add.length) console.log(JSON.stringify({ allowed: [...t.allowed, ...add] })) }'
}
T=$(adm GET /tenants | name_routes)
if [ -n "$T" ]; then adm PUT /tenants/thread "$T" >/dev/null; echo "  thread: +image-ideogram, +image-edit-ideogram"; fi

if [ -n "$TEST" ]; then
  echo "→ one test picture, 1024x1024 (the first loads the model: ~3.5 min)"
  OUT="$MUX_HOME/logs/ideogram-test.png"
  JOB=$(curl -fsS "http://127.0.0.1:$PORT/v1/images/jobs" -H "content-type: application/json" \
    -d '{"model":"image-ideogram","prompt":"A full-bleed riso print poster that says OPEN STUDIO in bold letters","size":"1024x1024","seed":7}' | js 'console.log(j.id)')
  i=0; while :; do
    ST=$(curl -fsS "http://127.0.0.1:$PORT/v1/images/jobs/$JOB" | js 'console.log(j.status)')
    case "$ST" in completed) break ;; failed|cancelled) echo "✗ test job $ST: see $MUX_HOME/logs/ideogram.log"; exit 1 ;; esac
    i=$((i + 5)); [ $i -lt 600 ] || { echo "✗ test job still $ST after 10 min"; exit 1; }; sleep 5
  done
  curl -fsS "http://127.0.0.1:$PORT/v1/images/jobs/$JOB/content" | js 'require("fs").writeFileSync(process.argv[1], Buffer.from(j.data[0].b64_json, "base64"))' "$OUT"
  echo "  ✓ $OUT"
fi

if [ -n "$RAILWAY" ]; then
  echo "→ Railway mux: routes image-ideogram and image-edit-ideogram → mac-studio/$MODEL_ID, named for thread"
  . "$MUX_HOME/railway.env"
  GW="${MUX_GATEWAY_URL:-https://mux-production-0b55.up.railway.app}"
  gw() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_GATEWAY_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$GW/api/admin$2"; }
  curl -sf "$GW/health" | js 'process.exit((j.features||[]).includes("image-jobs")?0:1)' \
    || { echo "✗ Railway's mux has no image jobs: deploy main there first"; exit 1; }
  # Railway reaches this Mac as tenant gateway-railway, which must name the opt-in model too (as for Chroma)
  T=$(adm GET /tenants | js 'const t=j.find(t=>t.id==="gateway-railway");if(!t)throw new Error("no tenant gateway-railway here");if(!t.allowed.includes("+'$MODEL_ID'"))console.log(JSON.stringify({allowed:[...t.allowed,"+'$MODEL_ID'"]}))')
  if [ -n "$T" ]; then adm PUT /tenants/gateway-railway "$T" >/dev/null; echo "  this Mac: gateway-railway may use $MODEL_ID"; fi
  i=0; until gw GET /models | js 'process.exit(j.some(m=>m.id==="mac-studio/'$MODEL_ID'"&&m.enabled&&m.caps&&m.caps.optIn===true)?0:1)' 2>/dev/null; do i=$((i + 5)); [ $i -lt 180 ] || { echo "✗ the gateway has not synced mac-studio/$MODEL_ID (with optIn) yet: run again in a minute"; exit 1; }; sleep 5; done
  gw PUT /routes/image-ideogram '{"kind":"image","strategy":"priority","description":"Ideogram 4.6 Dev, owner only (opt-in): POST /v1/images/jobs","candidates":["mac-studio/'$MODEL_ID'"]}' >/dev/null
  gw PUT /routes/image-edit-ideogram '{"kind":"image","strategy":"priority","description":"Ideogram 4.6 Dev edits, owner only (opt-in): POST /v1/images/jobs with images","candidates":["mac-studio/'$MODEL_ID'"]}' >/dev/null
  T=$(gw GET /tenants | name_routes)
  if [ -n "$T" ]; then gw PUT /tenants/thread "$T" >/dev/null; echo "  thread: +image-ideogram, +image-edit-ideogram"; fi
  echo "  ✓ Railway mux: routes image-ideogram, image-edit-ideogram"
fi
echo "✓ Ideogram 4.6 Dev: $MODEL_ID on :$PORT — image-ideogram / image-edit-ideogram as async jobs (POST /v1/images/jobs), owner only"
