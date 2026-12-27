#!/usr/bin/env bash
# deploy/log-tail.sh <name> [lines]: the last lines of ~/.mux/logs/<name>.log (default 60), plus what runs that the log
# belongs to (e.g. a build's swift/clang processes). Read only; the operations MCP masks secrets in what it prints.
# Example: ./deploy/log-tail.sh mere-run-build 80
# mux-lane: light
set -euo pipefail
MUX_HOME="${MUX_HOME:-$HOME/.mux}"
NAME="${1:?usage: log-tail.sh <name> [lines]: a log in $MUX_HOME/logs, without .log}"
LINES="${2:-60}"
case "$NAME" in *[!A-Za-z0-9._-]*|.*) echo "✗ a log name is letters, digits, . _ - only"; exit 1;; esac
case "$LINES" in *[!0-9]*|'') echo "✗ lines is a number"; exit 1;; esac
[ "$LINES" -le 400 ] || LINES=400
F="$MUX_HOME/logs/$NAME.log"
[ -f "$F" ] || { echo "✗ no $F; logs there:"; ls -t "$MUX_HOME/logs" | head -30; exit 1; }
echo "→ $F: $(wc -l < "$F" | tr -d ' ') lines, changed $(date -r "$F" '+%Y-%m-%d %H:%M:%S')"
tail -n "$LINES" "$F"
echo "→ build processes now:"
ps -Ao pid,etime,%cpu,rss,command | grep -E 'swift-(build|frontend)|clang|xcodebuild|metal|install-local' | grep -v grep | cut -c1-200 | head -20 || true
echo "→ memory: $(vm_stat | awk '/Pages free/ {f=$3} /Pages inactive/ {i=$3} END {printf "%.1f GB free+inactive", (f+i)*16384/1e9}')"
