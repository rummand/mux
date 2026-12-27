#!/bin/bash
# deploy/restart-mux.sh [--video]: build mux on this tree (main) and restart it at a moment with no request in flight (up
# to 5 minutes' wait, then anyway), so a change to server/src takes effect. With --video, also restart each idle video and
# lab model server (launchd agents running server/video/ or server/lab/) so a change to video_server.py or lab_jobs.py
# takes effect: one with a job queued or running is left alone and named. No keys printed.
set -u
VIDEO=false
for a in "$@"; do case "$a" in --video) VIDEO=true ;; *) echo "unknown flag $a"; exit 2 ;; esac; done
[ "$(uname -s)" = Darwin ] || { echo "Run this on the Mac."; exit 2; }
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
. "$HOME/.mux/mux.env"
LOCAL="http://127.0.0.1:${MUX_PORT:-7070}"
api() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_ADMIN_TOKEN" "$LOCAL/api/admin$2"; }
U="gui/$(id -u)"

echo "→ build mux at $(git -C "$ROOT" rev-parse --short HEAD)"
(cd "$ROOT" && npm run build >/dev/null) || { echo "✗ npm run build"; exit 1; }
echo "→ restart mux when no request is in flight"
i=0
until api GET /system | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const n=Object.values(JSON.parse(s).inflight||{}).reduce((a,b)=>a+b,0);process.exit(n?1:0)})"; do
  i=$((i + 1)); [ $i -lt 300 ] || { echo "  still busy after 5 minutes: restarting anyway"; break; }; sleep 1
done
launchctl kickstart -k "$U/com.mux.server"
i=0; until curl -sf -o /dev/null "$LOCAL/health"; do i=$((i + 1)); [ $i -lt 90 ] || { echo "✗ mux did not come back in 3 minutes"; exit 1; }; sleep 2; done
echo "  mux is back"

$VIDEO || exit 0
echo "→ the video and lab model servers"
for plist in "$HOME"/Library/LaunchAgents/com.mux.*.plist; do
  label="$(basename "$plist" .plist)"
  grep -qE 'server/(video|lab)/' "$plist" || continue
  pid="$(launchctl print "$U/$label" 2>/dev/null | awk '/^\tpid =/ {print $3; exit}')"
  [ -n "$pid" ] || { echo "  $label: not running, left as it is"; continue; }
  port="$(lsof -nP -a -p "$pid" -iTCP -sTCP:LISTEN 2>/dev/null | awk 'NR>1 {sub(/.*:/,"",$9); print $9; exit}')"
  jobs="$(curl -s -m 5 "http://127.0.0.1:$port/health" | python3 -c 'import json,sys
try: j=json.load(sys.stdin)
except Exception: print("?"); sys.exit()
ms=j.get("models") or j.get("data") or []
print(sum(int(m.get("jobs") or 0) for m in ms if isinstance(m,dict)))' 2>/dev/null)"
  if [ "$jobs" = "0" ]; then launchctl kickstart -k "$U/$label" && echo "  $label (:$port): restarted"
  else echo "  $label (:$port): $jobs job(s) queued or running (or no answer), left alone; run again later"; fi
done
