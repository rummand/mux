#!/bin/sh
# Remove Haru-4B from this Mac, and Record's Danish training sets (owner, 2026-12-23: "Delete the heru model ... and
# records danish training sets"). Run on the Mac:  ./deploy/remove-haru-and-record-sets.sh
#
# Haru:   stops and removes com.mux.haru, deletes the model haru-4b from mux and from the route realtime (MiniCPM-o and
#         the cascade stay), and deletes ~/.mux/haru-venv, ~/.mux/haru and the weights in the Hugging Face cache.
# Record: deletes the Danish speech corpus ~/.record/corpus/nst-da and the data sets left in ~/.record/training
#         (the src_seed_* sets went on 2026-12-22). Record's models, bench and vocab in ~/.record/training are kept,
#         and so is everything else in ~/.record. com.record.training stays paused (booted out on 2026-12-22).
# Every deletion is listed with its size first and asked for (y/N). Nothing is moved to the Bin: deleted is gone.
set -eu
[ "$(uname -s)" = Darwin ] || { echo "Run this on the Mac."; exit 2; }
MUX_HOME="$HOME/.mux"
AGENTS="$HOME/Library/LaunchAgents"
. "$MUX_HOME/mux.env"
MUX="http://127.0.0.1:${MUX_PORT:-7070}/api/admin"
api() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$MUX$2"; }
js() { node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);$1})"; }
ask() { printf '%s [y/N] ' "$1"; read -r a; [ "$a" = y ] || [ "$a" = Y ]; }
size() { du -sh "$@" 2>/dev/null | sort -h; }
T=$(mktemp -d /tmp/mux-remove.XXXXXX); trap 'rm -rf "$T"' EXIT
echo "Free before: $(df -h "$HOME" | awk 'NR == 2 { print $4 }')"

echo; echo "== Haru-4B"
HARU="$MUX_HOME/haru-venv $MUX_HOME/haru $HOME/.cache/huggingface/hub/models--higurashi-ai--Haru-4B"
# shellcheck disable=SC2086
size $HARU
if ask "Stop Haru, take it out of mux and delete these?"; then
  launchctl bootout "gui/$(id -u)/com.mux.haru" 2>/dev/null || true
  rm -f "$AGENTS/com.mux.haru.plist"
  api GET /routes | js 'const r=j.find(x=>x.name==="realtime"); if(r) console.log(JSON.stringify({kind:r.kind,strategy:r.strategy,description:r.description,candidates:r.candidates.filter(c=>c!=="haru-4b")}))' > "$T/route.json"
  if [ -s "$T/route.json" ]; then api PUT /routes/realtime "$(cat "$T/route.json")" > /dev/null && echo "  route realtime: haru-4b taken out"; fi
  api DELETE /models/haru-4b > /dev/null && echo "  model haru-4b deleted from mux" || echo "  model haru-4b was not in mux"
  # shellcheck disable=SC2086
  rm -rf $HARU && echo "  files deleted"
  echo "  Gateway: haru-4b leaves Railway's list on its next sync. A tenant that names it in 'allowed' keeps the name; harmless."
fi

echo; echo "== Record's Danish training sets"
SETS=""
[ -d "$HOME/.record/corpus/nst-da" ] && SETS="$HOME/.record/corpus/nst-da"
if [ -d "$HOME/.record/training" ]; then
  for d in "$HOME/.record/training"/*; do
    case "$(basename "$d")" in models|bench|vocab|*.json|*.txt|*.md) ;; *) [ -e "$d" ] && SETS="$SETS $d" ;; esac
  done
  echo "  kept in ~/.record/training: $(ls "$HOME/.record/training" | grep -E '^(models|bench|vocab)$|\.(json|txt|md)$' | tr '\n' ' ')"
fi
if [ -z "$SETS" ]; then echo "  none left"; else
  # shellcheck disable=SC2086
  size $SETS
  if ask "Delete these sets?"; then
    # shellcheck disable=SC2086
    rm -rf $SETS && echo "  deleted"
  fi
fi

echo; echo "Free after: $(df -h "$HOME" | awk 'NR == 2 { print $4 }')"
