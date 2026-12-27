#!/bin/sh
# Delete the H3 base weights (minimax-h3-ref2va-mlx-8bit, ~78 GB) from the external drive and the internal disk.
# Owner, 2026-12-26: "Yes delete the H3 base" (room on the drive for Wan 2.2 I2V). They were downloaded with
# video-h3-base.sh --download-only and never installed: no agent, model or route uses them. Singularity V3 (on hold)
# names this folder as its base, so video-h3-v3.sh would download it again. Its add-ons (H3 Turbo, the prompt
# rewriter, Turbo fusion) are kept. Run it again at any time: what is gone stays gone.
# mux-lane: download
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
NAME=minimax-h3-ref2va-mlx-8bit
gone=0
for d in "$COLD/$NAME" "$COLD/$NAME.partial" "$M/$NAME" "$M/$NAME.partial"; do
  [ -e "$d" ] || continue
  echo "→ deleting $d ($(du -sh "$d" | awk '{print $1}'))"
  rm -rf "$d"; gone=1
done
[ "$gone" = 1 ] || echo "  $NAME is on neither disk: nothing to delete"
api POST /storage/tick '{}' >/dev/null || true
echo "✓ H3 base deleted. Drive: $(drive_online && free_gb "$DRIVE" || echo '?') GB free; internal: $(free_gb "$M") GB free"
