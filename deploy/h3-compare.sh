#!/bin/sh
# The same goblet squat on every installed H3 route, side by side: Singularity V2 (video-singularity), FastH3 Omni
# (video-h3), the base Ref2VA (video-h3-base), Singularity V3 (video-h3-v3). One FLUX.2 klein reference, H3's own
# structured prompt (deploy/h3/lib.sh H3_SQUAT_PROMPT), seed 7, 4 s, portrait. Straight from each server, one after
# another (the Mac-wide video GPU lock runs one at a time). docs/video-h3.md § Comparing the H3 routes.
#   ./deploy/h3-compare.sh            all four (the base and V3 take ~30 min each)
#   ./deploy/h3-compare.sh fast       V2 and Omni only
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
h3_reference
OUT="$MUX_HOME/logs/h3-compare-$(date +%Y%m%d-%H%M)"
mkdir -p "$OUT"
cp "$REF" "$OUT/reference.png"
printf '%s\n' "$H3_SQUAT_PROMPT" > "$OUT/prompt.txt"
ROWS="8331 video-singularity 480x864 {}
8332 video-h3 352x640 {\"x2\":true}"
[ "${1:-}" = fast ] || ROWS="$ROWS
8333 video-h3-base 320x512 {}
8334 video-h3-v3 320x512 {}"
echo "$ROWS" | while read -r port route size extra; do
  curl -sf -o /dev/null "http://127.0.0.1:$port/health" || { echo "  $route: not installed (:$port), skipped"; continue; }
  echo "→ $route at $size"
  if ! h3_clip "$port" "$route" "$size" 4 "h3-compare-$route" "$extra" > "$OUT/$route.txt"; then cat "$OUT/$route.txt"; continue; fi
  tail -2 "$OUT/$route.txt"
  mv "$MUX_HOME/logs/h3-compare-$route.mp4" "$OUT/$route.mp4"
done
set -- "$OUT"/video-*.mp4
if [ -e "$1" ] && [ $# -gt 1 ]; then
  # one row at the same height, each clip labelled with its route; the first clip's sound
  inputs="" filters="" i=0
  for f in "$@"; do
    inputs="$inputs -i $f"
    name=$(basename "$f" .mp4)
    filters="$filters[$i:v]scale=-2:640,drawtext=fontfile=/System/Library/Fonts/Helvetica.ttc:text='$name':x=10:y=10:fontsize=22:fontcolor=white:box=1:boxcolor=black@0.5[v$i];"
    i=$((i + 1))
  done
  stack=""; j=0; while [ $j -lt $i ]; do stack="$stack[v$j]"; j=$((j + 1)); done
  # shellcheck disable=SC2086
  ffmpeg -v error -y $inputs -filter_complex "${filters}${stack}hstack=inputs=$i,pad=ceil(iw/2)*2:ceil(ih/2)*2[v]" -map "[v]" -map 0:a? -shortest -c:v libx264 -crf 18 -pix_fmt yuv420p -c:a aac "$OUT/side-by-side.mp4"
  echo "✓ $OUT/side-by-side.mp4"
fi
echo "  clips, prompt, reference and each route's times (<route>.txt) in $OUT"
