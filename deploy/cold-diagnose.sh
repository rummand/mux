#!/bin/bash
# deploy/cold-diagnose.sh [model ...]: read-only look at why a model's move in from the external drive is stuck. For
# each model (default: ltx-2.5-22b and wan2.1-vace-1.3b) its folders as mux records them (state, error) and where their
# files really are (internal, the drive, a .partial-in left by a broken copy); mux's storage events and log lines; any
# "Operation not permitted" the server logged; who the server process is and whether it can reach the drive (the ops
# jobs are its children, so a probe written here is written with the server's own macOS permissions); disk and memory.
# Changes nothing except a 1-byte probe file it writes and deletes on the drive. No keys, no request bodies.
set -u
MUX_HOME="${MUX_HOME:-$HOME/.mux}"
M="$MUX_HOME/models"
DB="$MUX_HOME/mux.db"
LOG="$MUX_HOME/logs/mux.log"
MODELS=("$@"); [ ${#MODELS[@]} -gt 0 ] || MODELS=(ltx-2.5-22b wan2.1-vace-1.3b)
for x in "${MODELS[@]}"; do case "$x" in *[!A-Za-z0-9._+-]*) echo "✗ a model id is letters, digits, . _ + - only"; exit 1;; esac; done
q() { sqlite3 -readonly -separator ' | ' "$DB" "$1" 2>&1; }
COLD="$(q "SELECT json_extract(value,'\$') FROM settings WHERE key='coldStorageDir'" | tr -d '"')"
[ -n "$COLD" ] || COLD=/Volumes/PortableSSD/mux-cold
echo "→ cold storage folder: $COLD"

echo; echo "→ the models' folders (mux's record, then the disks)"
for id in "${MODELS[@]}"; do
  echo "  [$id]"
  q "SELECT path, state, cold_copy, ROUND(bytes/1073741824.0,1)||' GB', datetime(last_used/1000,'unixepoch'), datetime(moved_at/1000,'unixepoch'), COALESCE(error,'-') FROM cold_folders WHERE models LIKE '%\"$id\"%'" | while IFS= read -r line; do
    echo "    db: $line"
    p="${line%% | *}"; b="$(basename "$p")"
    for d in "$p" "$p.partial-in" "$COLD/$b" "$COLD/$b.partial"; do
      [ -e "$d" ] && echo "      $(du -sh "$d" 2>/dev/null | cut -f1)	$(find "$d" -type f 2>/dev/null | wc -l | tr -d ' ') files	$d (changed $(date -r "$d" '+%m-%d %H:%M'))"
    done
  done
done
echo "  leftovers of broken copies anywhere:"
ls -d "$M"/*.partial-in "$COLD"/*.partial 2>/dev/null | sed 's/^/    /' || true

echo; echo "→ storage events (last 36 h, newest last)"
q "SELECT datetime(ts/1000,'unixepoch'), level, message FROM events WHERE source='storage' AND ts > (strftime('%s','now')-129600)*1000 ORDER BY ts" | tail -60 | cut -c1-300

echo; echo "→ events naming the models (last 36 h)"
for id in "${MODELS[@]}"; do
  b="${id%%-22b}"; q "SELECT datetime(ts/1000,'unixepoch'), level, source, message FROM events WHERE (message LIKE '%$id%' OR message LIKE '%$b%') AND ts > (strftime('%s','now')-129600)*1000 ORDER BY ts" | tail -25 | cut -c1-300
done

echo; echo "→ requests for the models today (status, error type, error)"
for id in "${MODELS[@]}"; do
  q "SELECT datetime(ts/1000,'unixepoch'), tenant_id, endpoint, status, COALESCE(error_type,'-'), substr(COALESCE(error,'-'),1,220) FROM requests WHERE model_id LIKE '%$id%' AND ts > (strftime('%s','now')-86400)*1000 ORDER BY ts" | tail -20
done

echo; echo "→ mux.log: moving in/out, the drive, permissions"
if [ -f "$LOG" ]; then
  grep -nE '\[storage\]|external drive|came in|coming in|could not come in|partial-in|Operation not permitted|EPERM|EACCES|mux-cold|PortableSSD' "$LOG" | tail -60 | cut -c1-300
  echo "  server starts in the log (a restart drops a move in progress):"
  grep -nE 'listening on|mux .* listening|Server listening' "$LOG" | tail -8 | cut -c1-200
else echo "  no $LOG"; fi

echo; echo "→ the server process"
PID="$(pgrep -f 'server/dist/index.js' | head -1)"; [ -n "$PID" ] || PID="$(launchctl print "gui/$(id -u)/com.mux.server" 2>/dev/null | awk '/pid =/ {print $3; exit}')"
if [ -n "$PID" ]; then
  ps -o pid,ppid,etime,rss,command -p "$PID" | cut -c1-200
  echo "  node binary: $(ps -o comm= -p "$PID")"
  echo "  this job's parent chain: $(ps -o ppid= -p $$ | xargs) → $(ps -o ppid= -p "$(ps -o ppid= -p $$ | xargs)" 2>/dev/null | xargs) (server pid $PID)"
  echo "  open files on the drive:"; lsof -p "$PID" 2>/dev/null | grep -E 'PortableSSD|mux-cold|partial' | head -10 | cut -c1-200 || true
fi
launchctl print "gui/$(id -u)/com.mux.server" 2>/dev/null | grep -E 'state =|last exit|runs =' | sed 's/^/  /'

echo; echo "→ can this process (the server's child) read and write the drive?"
PROBE="$COLD/.cold-diagnose-$$"
if printf x > "$PROBE" 2>/tmp/cold-diag-err.$$; then echo "  write ok"; cat "$PROBE" >/dev/null && echo "  read ok"; rm -f "$PROBE"; else echo "  ✗ write failed: $(cat /tmp/cold-diag-err.$$)"; fi
rm -f /tmp/cold-diag-err.$$
f="$(find "$COLD" -maxdepth 3 -type f -size +1M 2>/dev/null | head -1)"
[ -n "$f" ] && { if dd if="$f" of=/dev/null bs=1m count=64 2>/dev/null; then echo "  read 64 MB of $(basename "$f") ok"; else echo "  ✗ could not read $f"; fi; }

echo; echo "→ the Mac-wide video lock (~/.mux/run/video-gpu.lock: one video job at a time; a job waits queued at 0 % while another holds it)"
L="$MUX_HOME/run/video-gpu.lock"
if [ -e "$L" ]; then
  lsof "$L" 2>/dev/null | awk 'NR>1 {print $2}' | sort -u | while read -r p; do
    echo "  open by: $(ps -o pid=,etime=,rss=,command= -p "$p" | cut -c1-200)"
  done
  python3 - "$L" <<'PY'
import fcntl, os, sys
fd = os.open(sys.argv[1], os.O_RDWR)
try:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB); fcntl.flock(fd, fcntl.LOCK_UN); print("  free: nobody holds it")
except BlockingIOError:
    print("  HELD by one of the processes above")
PY
else echo "  no lock file"; fi
echo "  video servers' jobs:"
for port in $(lsof -nP -iTCP:8200-8399 -sTCP:LISTEN 2>/dev/null | awk 'NR>1 {sub(/.*:/,"",$9); print $9}' | sort -un); do
  h="$(curl -s -m 3 "http://127.0.0.1:$port/health" 2>/dev/null)" || continue
  echo "$h" | python3 -c 'import json,sys
try: j=json.load(sys.stdin)
except Exception: sys.exit()
for m in j.get("models") or j.get("data") or []:
    if isinstance(m,dict) and ("jobs" in m or "queued" in m or "running" in m):
        print("   ", sys.argv[1], m.get("id"), {k:m.get(k) for k in ("loaded","busy","jobs","queued","running","need_gb") if k in m})' "$port"
done

echo; echo "→ disks and memory"
df -h "$M" "$COLD" 2>/dev/null | sed 's/^/  /'
mount | grep -i PortableSSD | sed 's/^/  /'
vm_stat | awk '/page size of/ {ps=$8} /Pages free/ {f=$3} /Pages inactive/ {i=$3} /Pages speculative/ {s=$3} END {printf "  memory: %.1f GB free, %.1f GB inactive, %.1f GB speculative\n", f*ps/1e9, i*ps/1e9, s*ps/1e9}'
memory_pressure 2>/dev/null | tail -1 | sed 's/^/  /'
