#!/bin/sh
# Delete FastH3 Omni 8-step (fasth3-omni-8step, ~61 GB) from this Mac: stop its server
# (com.mux.video-h3), take its route video-h3 and its model out of mux, and delete its weights on the
# external drive and the internal disk (the shared venv and Shuttrr home stay). Owner, 2026-12-27: "Delete
# fasth3-omni-8step (61 GB" (with V2 gone, room on the drive for H3-Tiny). Last used 25-26 Dec. Not asked (y/N): the owner
# named it. Run it again at any time: what is gone stays gone. video-h3.sh would install it again from scratch;
# h3-compare.sh lists it and skips nothing: drop its row if it is run again.
# mux-lane: download
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
ID=fasth3-omni-8step
NAME=fasth3-omni-8step-v1-mlx-4bit-lowmem
LABEL=com.mux.video-h3
echo "Drive before: $(drive_online && free_gb "$DRIVE" || echo '?') GB free; internal: $(free_gb "$M") GB free"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null && echo "  server $LABEL stopped" || echo "  server $LABEL was not running"
rm -f "$HOME/Library/LaunchAgents/$LABEL.plist"
api DELETE /routes/video-h3 >/dev/null 2>&1 && echo "  route video-h3 deleted" || echo "  route video-h3 was not in mux"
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
echo "✓ FastH3 Omni deleted. Drive: $(drive_online && free_gb "$DRIVE" || echo '?') GB free; internal: $(free_gb "$M") GB free"
