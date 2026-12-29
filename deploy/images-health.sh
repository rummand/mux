#!/bin/sh
# The image server's state on this Mac: its /health and models, launchd's view of it, the end of its log.
#   ./deploy/images-health.sh            only report
#   ./deploy/images-health.sh --restart  restart it when idle (launchctl kickstart -k com.mux.images), then report
# mux-lane: light
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
U="gui/$(id -u)"
if [ "${1:-}" = "--restart" ]; then
  i=0; while curl -sf -m 5 http://127.0.0.1:8312/health | js 'process.exit(j.busy?0:1)' 2>/dev/null; do i=$((i+1)); [ $i -lt 120 ] || break; sleep 5; done
  launchctl kickstart -k "$U/com.mux.images" && echo "→ restarted com.mux.images"
  i=0; until curl -sf -m 5 -o /dev/null http://127.0.0.1:8312/health; do i=$((i+1)); [ $i -lt 60 ] || { echo "✗ it did not come back"; break; }; sleep 2; done
fi
echo "→ /health"; curl -s -m 10 http://127.0.0.1:8312/health | head -c 1500; echo
echo "→ /v1/models"; curl -s -m 10 http://127.0.0.1:8312/v1/models | head -c 1500; echo
echo "→ launchd"; launchctl print "$U/com.mux.images" 2>/dev/null | grep -E "state|pid|last exit" | head -5
for f in "$MUX_HOME/logs/images.err.log" "$MUX_HOME/logs/images.log"; do [ -f "$f" ] && { echo "→ $f"; tail -25 "$f" | cut -c1-240; }; done
echo "→ free memory"; vm_stat | head -4
