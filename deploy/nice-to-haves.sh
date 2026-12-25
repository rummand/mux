#!/bin/sh
# The nice-to-have LoRAs, encoders and upscalers (owner, 2026-12-25: "And nice to haves"; the list:
# docs/research/2026-12-25-loras-encoders.html; what each is for and how it would be wired: docs/must-haves.md and each
# model's doc). Download only: every file pinned in deploy/addons/nice.pins, downloaded to the external drive (h3_fetch),
# checked (SHA-256 or git blob), and registered with cold storage as "<model>+later", so it stays on the drive and does
# not come in with every request to the model. Nothing a tenant can ask changes, and no server restarts. About 150 GB.
# No adult LoRAs: the Wan and Hunyuan installers carry those. Run deploy/must-haves.sh first; run this again at any time.
#
#   ./deploy/nice-to-haves.sh                   everything in nice.pins (gated repos first: stops with the URLs to accept)
#   ./deploy/nice-to-haves.sh MODEL…            only the lines for those models, e.g. ltx-2.3-22b+later wan2.2-a14b+later
#   ./deploy/nice-to-haves.sh --skip-gated      the rest when some gates are not accepted yet (says which were skipped)
# One wiring is a switch away: LTX-2.3's text encoder in 8-bit or Lightricks' bf16 —
#   ./deploy/must-haves.sh --gemma 8bit   (or bf16), with a test clip and the switch back if it fails.
# Keys and tokens are never printed: the Hub's and Civitai's (~/.mux/civitai.env) reach curl on its standard input only.
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
. "$(dirname "$0")/h3/addons.sh"
PINS="$ROOT/deploy/addons/nice.pins"
SKIP=
MODELS=""
while [ $# -gt 0 ]; do
  case "$1" in
    --skip-gated) SKIP=1 ;;
    -*) echo "unknown flag $1"; exit 2 ;;
    *) MODELS="$MODELS $1" ;;
  esac
  shift
done

echo "→ gate check: can this Mac's Hugging Face token read every pinned repo?"
# shellcheck disable=SC2086
addon_gates "$PINS" $MODELS
if [ -n "$ADDON_GATED" ]; then
  addon_say_gated
  [ -n "$SKIP" ] || { echo "  (or run with --skip-gated to fetch the rest now)"; rm -f "$ADDON_RESOLVED"; exit 3; }
  echo "  --skip-gated: going on without them"
fi
[ -s "$ADDON_RESOLVED" ] || { echo "nothing to fetch"; exit 0; }
drive_online || { echo "✗ the external drive ($DRIVE) is not connected: every download goes to it"; exit 1; }
echo "→ downloads to the external drive ($(free_gb "$DRIVE") GB free there)"
addon_install
rm -f "$ADDON_RESOLVED"
echo "→ cold storage: the folders, kept on the drive for later"
addon_register
[ -z "${ADDON_WAITING:-}" ] || echo "  waiting for CIVITAI_TOKEN: ${ADDON_WAITING}(run this again once it is in ~/.mux/civitai.env)"
echo "✓ nice-to-haves on the external drive ($(free_gb "$DRIVE") GB free there). How each would be wired: docs/must-haves.md"
