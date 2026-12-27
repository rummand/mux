#!/bin/sh
# mux itself updated on this Mac: build the server (and the web app) in the Mac's tree, then restart com.mux.server at
# a moment with no request in flight, and wait for it to answer again. Running ops jobs are not stopped: each runs in a
# process group of its own and mux picks them up after the restart (their exit codes are written beside their logs).
#   ./deploy/mux-update.sh            build both, restart, check
#   ./deploy/mux-update.sh --server   only the server's build (faster; for a change under server/ alone)
# Nothing is downloaded and no model is unloaded. Keys and tokens are never printed.
# mux-lane: gpu
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MUX_HOME="$HOME/.mux"
ONLY=
for a in "$@"; do case "$a" in --server) ONLY=server ;; *) echo "unknown flag $a"; exit 2 ;; esac; done
[ "$(uname -s)" = Darwin ] || { echo "Run this on the Mac."; exit 2; }
# shellcheck disable=SC1091
. "$MUX_HOME/mux.env"
LOCAL="http://127.0.0.1:${MUX_PORT:-7070}"
api() { curl -sf -H "Authorization: Bearer $MUX_ADMIN_TOKEN" "$LOCAL/api/admin$1"; }
U="gui/$(id -u)"

echo "→ build at $(git -C "$ROOT" rev-parse --short HEAD)"
if [ "$ONLY" = server ]; then (cd "$ROOT" && npm run build -w server >/dev/null) || { echo "✗ npm run build -w server"; exit 1; }
else (cd "$ROOT" && npm run build >/dev/null) || { echo "✗ npm run build"; exit 1; }; fi

echo "→ restart with no request in flight"
i=0
until api /system | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const n=Object.values(JSON.parse(s).inflight||{}).reduce((a,b)=>a+b,0);process.exit(n?1:0)})"; do
  i=$((i + 1)); [ $i -lt 300 ] || { echo "  still busy after 5 minutes: restarting anyway"; break; }; sleep 1
done
launchctl kickstart -k "$U/com.mux.server"
i=0; until api /ops/mac >/dev/null 2>&1; do i=$((i + 1)); [ $i -lt 90 ] || { echo "✗ mux did not come back within 3 minutes"; exit 1; }; sleep 2; done
api /ops/mac | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);console.log('  mux is back at '+j.main.head+(j.lanes?'; lanes: '+Object.entries(j.lanes).map(([l,x])=>l+' '+(x?x.script:'free')).join(', '):' (no lanes in this build)'))})"
echo "✓ mux updated"
