#!/bin/sh
# Railway's mux (the gateway) deployed from a clean worktree of origin/main with `railway up` (Railway does not deploy
# from GitHub), then waits until its /health lists $FEATURE (default scenes-motion-body: Thread's motion library,
# performances, body fit and bodies). Run on the Mac through run_deploy. Owner approved the gateway deploy 2026-12-27.
#   ./deploy/gateway.sh [FEATURE]
# mux-lane: light
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MUX_HOME="$HOME/.mux"
FEATURE="${1:-scenes-motion-body}"
[ "$(uname -s)" = Darwin ] || { echo "Run this on the Mac."; exit 2; }
# shellcheck disable=SC1091
. "$MUX_HOME/railway.env"
GW="${MUX_GATEWAY_URL:-https://mux-production-0b55.up.railway.app}"
has() { curl -sf "$GW/health" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>process.exit((JSON.parse(s).features||[]).includes('$FEATURE')?0:1))"; }
git -C "$ROOT" fetch -q origin main
echo "→ Railway's mux: railway up of origin/main ($(git -C "$ROOT" rev-parse --short origin/main))"
WT=$(mktemp -d /tmp/mux-deploy.XXXXXX) && rmdir "$WT"
git -C "$ROOT" worktree add --detach "$WT" origin/main >/dev/null
(cd "$WT" && railway up --detach -p a5bf89be-0ec9-4d3d-afcc-40226c2a86f4 -e production -s mux) || { git -C "$ROOT" worktree remove --force "$WT"; echo "✗ railway up"; exit 1; }
git -C "$ROOT" worktree remove --force "$WT"
i=0; until has 2>/dev/null; do
  i=$((i + 10)); [ $i -lt 900 ] || { echo "✗ Railway's mux still lacks $FEATURE after 15 min"; exit 1; }; sleep 10; done
echo "  ✓ Railway's mux lists $FEATURE"
for p in /v1/scenes/motions; do
  c=$(curl -s -o /dev/null -w '%{http_code}' "$GW$p"); echo "  $p without a key: $c (401 expected: the route exists and asks for a key)"
done
echo "✓ gateway deployed"
