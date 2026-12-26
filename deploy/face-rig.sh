#!/bin/sh
# A real Blender face rig for Thread's Performer (Character and performance proposal, phase 0; owner 2026-12-26:
# "thought u used blender"). MPFB 2 (MakeHuman for Blender; code GPL-3.0, MakeHuman assets CC0) installed into the
# Mac's Blender from extensions.blender.org, then probed headless.
#   ./deploy/face-rig.sh --probe     install MPFB if missing and print what it offers headless
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BLENDER="${MUX_SCENE_BLENDER:-/Applications/Blender.app/Contents/MacOS/Blender}"
[ -x "$BLENDER" ] || { echo "✗ no Blender at $BLENDER"; exit 1; }
"$BLENDER" -b --version 2>/dev/null | head -1 | sed 's/^/  /'
echo "→ MPFB in Blender's extensions"
if ! "$BLENDER" -b --command extension list 2>/dev/null | grep -qi mpfb; then
  "$BLENDER" -b --online-mode --command extension sync 2>&1 | tail -2 | sed 's/^/  /' || true
  "$BLENDER" -b --online-mode --command extension install --enable mpfb 2>&1 | tail -4 | sed 's/^/  /' || true
fi
"$BLENDER" -b --command extension list 2>/dev/null | grep -i -A2 mpfb | sed 's/^/  /' || echo "  ✗ MPFB not installed"
echo "→ probe"
"$BLENDER" -b --online-mode --python "$ROOT/server/rig/probe_mpfb.py" 2>&1 | grep -E '^MUX|Error|Traceback' | sed 's/^MUX /  /' | head -80
