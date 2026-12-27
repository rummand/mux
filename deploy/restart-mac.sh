#!/bin/sh
# Restart the Mac Studio, only when mux will come back by itself (owner, 2026-12-26: "Use mux to restart the Mac", to
# clear ~37 GB of swap that stops Wan and HunyuanVideo clips).
#
#   ./deploy/restart-mac.sh          check, then restart in 60 s if it is safe
#   ./deploy/restart-mac.sh --check  only say what would happen
#
# mux and its model servers are launchd agents in the owner's login session, so they start again only after a login.
# The restart goes ahead only if the Mac logs in on its own: automatic login is set and FileVault is off (with FileVault
# on, macOS waits for the password before anything starts). Otherwise it stops and says why: a restart then would leave
# mux down until the owner logs in at the Mac. It also waits for no model job to be running. The restart is the normal
# one (System Events), so an app with unsaved work can still stop it, as it would for a person.
# mux-lane: exclusive; --check=light
set -eu
CHECK=; [ "${1:-}" = "--check" ] && CHECK=1
MUX_HOME="${MUX_HOME:-$HOME/.mux}"

echo "→ will mux come back by itself?"
fv=$(fdesetup status 2>/dev/null || echo "unknown")
auto=$(defaults read /Library/Preferences/com.apple.loginwindow autoLoginUser 2>/dev/null || echo "")
echo "  FileVault: $fv"
echo "  automatic login: ${auto:-off}"
ok=1
case "$fv" in *"FileVault is Off"*) ;; *) ok=; echo "  ✗ FileVault is not off: after a restart the Mac waits at the password screen and nothing of mux starts" ;; esac
[ "$auto" = "$(id -un)" ] || { ok=; echo "  ✗ automatic login is not set to $(id -un): mux's launchd agents start only after a login"; }
pmset -g | grep -q "autorestart *1" && echo "  restarts after a power failure: on" || echo "  restarts after a power failure: off"

echo "→ swap and memory now"
sysctl -n vm.swapusage | sed 's/^/  /'
vm_stat | awk '/page size of/ {ps=$8} /Pages free/ {f=$3} /Pages inactive/ {i=$3} END {printf "  free + inactive: %.0f GB\n", (f+i)*ps/1073741824}'
vm_stat | awk '/page size of/ {ps=$8} /Pages (free|active|inactive|speculative|wired down|purgeable|occupied by compressor)|File-backed pages|Anonymous pages/ {k=$0; sub(/:.*/,"",k); v=$NF; sub(/\./,"",v); printf "  %-32s %6.1f GB\n", k, v*ps/1073741824}' 2>/dev/null
echo "  biggest processes (memory):"
ps -Ao rss,comm | sort -rn | head -12 | awk '{printf "    %5.1f GB  %s\n", $1/1048576, $2}'

if [ -z "$ok" ]; then
  echo "✗ not restarting: mux would stay down until someone logs in at the Mac. Owner: restart it yourself, or turn on"
  echo "  automatic login (System Settings → Users & Groups; needs FileVault off) and run this again."
  exit 3
fi
[ -z "$CHECK" ] || { echo "✓ safe to restart (--check: not restarting)"; exit 0; }

busy=$(curl -sf "http://127.0.0.1:${MUX_PORT:-7070}/api/admin/memory" -H "Authorization: Bearer $(. "$MUX_HOME/mux.env"; printf '%s' "$MUX_ADMIN_TOKEN")" 2>/dev/null | node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>{try{const j=JSON.parse(s);console.log((j.backends||[]).filter(b=>b.busy||b.inflight>0).map(b=>b.name||b.id).join(" "))}catch{console.log("")}})' || true)
[ -z "$busy" ] || { echo "✗ not restarting: busy now: $busy (run again when they finish)"; exit 3; }

echo "→ restarting in 60 s (System Events restart, as from the Apple menu)"
nohup sh -c 'sleep 60; osascript -e "tell application \"System Events\" to restart"' >/dev/null 2>&1 &
echo "✓ restart asked for; mux answers again a few minutes after the login"
