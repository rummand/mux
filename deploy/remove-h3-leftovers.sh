#!/bin/sh
# Delete the H3 add-ons whose models are gone (~25 GB): the H3 prompt rewriter (Qwen3.5-9B, 18 GB), H3 Turbo and Turbo
# fusion (the base's 4-step LoRAs) and the X2 detail VAE (Singularity V2's). The H3 base went on 2026-12-26 and V2 on
# 2026-12-27. Owner, 2026-12-27, asked what else could go: "Old H3 leftovers (~25 GB)". Their pins are out of
# must.pins/nice.pins, so must-haves.sh and nice-to-haves.sh won't fetch them again. Run it again at any time.
# mux-lane: download
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
echo "Drive before: $(drive_online && free_gb "$DRIVE" || echo '?') GB free"
gone=0
for n in minimax-h3-prompt-rewriter minimax-h3-turbo minimax-h3-turbo-fusion minimax-h3-x2-detail-vae; do
  for d in "$COLD/$n" "$COLD/$n.partial" "$M/$n" "$M/$n.partial"; do
    [ -e "$d" ] || continue
    echo "→ deleting $d ($(du -sh "$d" | awk '{print $1}'))"
    rm -rf "$d"; gone=1
  done
done
[ "$gone" = 1 ] || echo "  nothing left to delete"
api POST /storage/tick '{}' >/dev/null || true
echo "✓ H3 leftovers deleted. Drive: $(drive_online && free_gb "$DRIVE" || echo '?') GB free"
