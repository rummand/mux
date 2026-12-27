#!/bin/sh
# Delete MiniMax H3 Singularity V2 (minimax-h3-singularity-v2, ~50 GB) from this Mac: stop its server
# (com.mux.video-singularity), take its route video-singularity and its model out of mux, and delete its weights on the
# external drive and the internal disk (its venv and Shuttrr home stay: MAGI-2, H3 and the upscaler share them). Owner, 2026-12-27: "Delete
# minimax-h3-singularity-v2 (50 GB)" (room on the drive for H3-Tiny). Last used 25-26 Dec. Not asked (y/N): the owner
# named it. Run it again at any time: what is gone stays gone. video-singularity.sh would install it again from scratch;
# training-film.sh names it and now fails until another H3 model is chosen there.
# mux-lane: download
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
ID=minimax-h3-singularity-v2
NAME=minimax-h3-singularity-v2-ref2va-mlx-8bit
LABEL=com.mux.video-singularity
echo "Drive before: $(drive_online && free_gb "$DRIVE" || echo '?') GB free; internal: $(free_gb "$M") GB free"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null && echo "  server $LABEL stopped" || echo "  server $LABEL was not running"
rm -f "$HOME/Library/LaunchAgents/$LABEL.plist"
api DELETE /routes/video-singularity >/dev/null 2>&1 && echo "  route video-singularity deleted" || echo "  route video-singularity was not in mux"
api DELETE "/models/$ID" >/dev/null 2>&1 && echo "  model $ID deleted from mux" || echo "  model $ID was not in mux"
gone=0
for d in "$COLD/$NAME" "$COLD/$NAME.partial" "$M/$NAME" "$M/$NAME.partial"; do
  [ -e "$d" ] || continue
  echo "→ deleting $d ($(du -sh "$d" | awk '{print $1}'))"
  rm -rf "$d"; gone=1
done
[ "$gone" = 1 ] || echo "  no files of $ID left on either disk"
api POST /storage/tick '{}' >/dev/null || true
echo "  Gateway: $ID leaves Railway's list on its next sync."
echo "✓ Singularity V2 deleted. Drive: $(drive_online && free_gb "$DRIVE" || echo '?') GB free; internal: $(free_gb "$M") GB free"
