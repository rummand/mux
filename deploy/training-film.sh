#!/usr/bin/env bash
# A training film from a printed workout sheet, made on this Mac with MiniMax H3 (Singularity V2, route
# video-singularity) and a FLUX.2 klein reference picture (owner, 2026-12-25, with a photo of a Monday strength sheet:
# "Make one training movie with h3").
#
#   ./deploy/training-film.sh            the whole film (about an hour: five 8 s clips on H3, one at a time)
#   ./deploy/training-film.sh --fresh    make the reference picture and every clip again
#   ./deploy/training-film.sh --cut      only cut the film again from the clips already made
#
# Out: ~/.mux/films/training-monday/training-monday.mp4 (1080x1920, for a phone). Clips already made are kept,
# so a second run only makes what is missing and cuts the film again.
#
# The person is a made-up woman from FLUX.2 klein, never a real one. The film ends with a card that says it is
# AI-made with MiniMax H3 (the H3 licence's use policy asks for that disclosure where a clip is shown publicly).
set -euo pipefail
cd "$(dirname "$0")/.."
MUX_HOME="${MUX_HOME:-$HOME/.mux}"
[ "${1:-}" = "--cut" ] || . "$MUX_HOME/mux.env"
LOCAL="http://127.0.0.1:${MUX_PORT:-7070}"
H3="http://127.0.0.1:8331"
IMG="http://127.0.0.1:8312"
H3_MODEL="minimax-h3-singularity-v2"
OUT="$MUX_HOME/films/training-monday"
FRESH=""; CUT=""; [ "${1:-}" = "--fresh" ] && FRESH=1; [ "${1:-}" = "--cut" ] && CUT=1
mkdir -p "$OUT"
command -v ffmpeg >/dev/null || { echo "✗ ffmpeg is needed (brew install ffmpeg)"; exit 1; }
FONT_B="${FONT_B:-/System/Library/Fonts/Supplemental/Arial Bold.ttf}"
FONT="${FONT:-/System/Library/Fonts/Supplemental/Arial.ttf}"
[ -f "$FONT_B" ] && [ -f "$FONT" ] || { echo "✗ Arial is missing from /System/Library/Fonts/Supplemental"; exit 1; }
admin() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$LOCAL/api/admin$2"; }
js() { node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>{const j=JSON.parse(s);'"$1"'})'; }

NAMES=("Goblet squat" "Glute bridge" "Split squat" "Stående lægløft" "Stående hofteabduktion")
REPS=("2 × 8–12" "2 × 10–15" "2 × 8–10 pr. ben" "2 × 12–15" "2 × 12 pr. side")
CUES=("Hold vægten ved brystet. Sæt dig ned mellem fødderne – knæ følger tæerne."
      "Lig på ryggen. Løft hoften med ballerne uden at svaje i lænden."
      "Stå i splitstilling. Sænk bageste knæ roligt mod gulvet."
      "Løft hælene langsomt. Hold balancen ved en væg om nødvendigt."
      "Før benet ud til siden med stabil hofte. Tilføj evt. elastik.")
if [ -z "$CUT" ]; then
# ── 1. H3's weights on the internal disk (cold storage may have sent them to the drive) ──
state() { admin GET /storage | js 'const f=j.folders.filter(f=>f.models.includes("'"$1"'"));console.log(f.length?(f.every(x=>x.state==="internal")?"internal":"external"):"unknown")'; }
S=$(state "$H3_MODEL" || echo unknown)
if [ "$S" = "external" ]; then
  echo "→ H3 is on the drive: moving it in (54 GB, a few minutes)"
  admin POST "/storage/models/$H3_MODEL/in" '{}' >/dev/null || true
  T0=$(date +%s)
  until [ "$(state "$H3_MODEL")" = "internal" ]; do
    [ $(( $(date +%s) - T0 )) -lt 1800 ] || { echo "✗ H3 still not in after 30 min (GET /api/admin/storage)"; exit 1; }
    printf '  moving in, %s s\n' "$(( $(date +%s) - T0 ))"; sleep 15
  done
fi
echo "✓ H3 is on the internal disk ($S)"
curl -sf "$H3/v1/models" >/dev/null || { echo "✗ H3's server isn't answering on :8331 (launchctl kickstart -k gui/$(id -u)/com.mux.video-singularity)"; exit 1; }

# ── 2. One reference picture: the same woman in every clip ──
REF="$OUT/reference.png"
if [ -n "$FRESH" ] || [ ! -f "$REF" ]; then
  echo "→ the reference picture (FLUX.2 klein)"
  curl -sf -H "content-type: application/json" \
    -d '{"model":"flux2-klein-4b-q4","prompt":"A full-body photo of a fit woman in her thirties with her hair in a ponytail, dark green leggings and a black training top, training shoes, standing on a grey yoga mat in a bright Scandinavian living room with a light wooden floor and a white wall, a kettlebell and two dumbbells beside the mat, soft daylight, vertical frame, whole body visible","size":"768x1024","seed":11}' \
    "$IMG/v1/images/generations" | js 'require("fs").writeFileSync("'"$REF"'",Buffer.from(j.data[0].b64_json,"base64"))'
fi
echo "✓ reference: $REF"

# ── 3. The clips: one per exercise, 8 s, portrait, no sound ──
PROMPTS=(
  "The same woman holds the kettlebell at her chest with both hands and does slow, controlled goblet squats: she sits down between her feet with her back straight and her knees tracking over her toes, pauses at the bottom, then stands up tall. Her whole body is in frame, seen from the front at a slight angle. The camera does not move. Calm, steady training pace."
  "The same woman lies on her back on the yoga mat with her knees bent and her feet flat, arms by her sides, and slowly lifts her hips into a glute bridge, squeezing her glutes until her body is a straight line from shoulders to knees without arching her lower back, holds for a moment, then lowers slowly. Seen from the side, her whole body in frame. The camera does not move."
  "The same woman stands in a long split stance on the mat, one foot forward and one back, torso upright, and slowly lowers her back knee towards the floor with her front knee over her ankle, then rises again, several controlled repetitions. Seen from the side, her whole body in frame. The camera does not move."
  "The same woman stands tall on the mat holding a dumbbell in each hand at her sides and slowly rises onto the balls of her feet, holds at the top, then lowers her heels with control, several repetitions. Seen from the side, her whole body in frame, the feet clearly visible. The camera does not move."
  "The same woman stands tall on the mat with her hands on her hips and slowly lifts one straight leg out to the side, keeping her hips level and her torso still, then brings it back with control, several repetitions. Seen from the front, her whole body in frame. The camera does not move."
)
REF_B64="$OUT/reference.b64"; base64 < "$REF" | tr -d '\n' > "$REF_B64"
for i in 0 1 2 3 4; do
  CLIP="$OUT/clip-$((i+1)).mp4"
  if [ -z "$FRESH" ] && [ -s "$CLIP" ]; then echo "✓ clip $((i+1)) already made"; continue; fi
  echo "→ clip $((i+1))/5: ${NAMES[$i]} (H3, 8 s at 480x864: about 10–15 min)"
  BODY="$OUT/body.json"
  node -e 'const fs=require("fs");fs.writeFileSync(process.argv[1],JSON.stringify({model:"video-singularity",prompt:process.argv[2],seconds:8,size:"480x864",seed:100+Number(process.argv[4]),audio:false,reference_images_b64:[fs.readFileSync(process.argv[3],"utf8")]}))' "$BODY" "${PROMPTS[$i]}" "$REF_B64" "$i"
  ID=$(curl -sf -H "content-type: application/json" --data-binary "@$BODY" "$H3/v1/videos/generations" | js 'console.log(j.id)')
  rm -f "$BODY"
  T0=$(date +%s)
  while :; do
    S=$(curl -sf "$H3/v1/videos/$ID" | js 'console.log(j.status+" "+Math.round((j.progress||0)*100)+"%"+(j.error?" "+j.error.message:""))')
    case "$S" in
      succeeded*) break ;;
      failed*|cancelled*) echo "✗ clip $((i+1)): $S (see $MUX_HOME/logs/video-singularity.log); run again to retry"; exit 1 ;;
    esac
    [ $(( $(date +%s) - T0 )) -lt 3600 ] || { echo "✗ clip $((i+1)) not done after an hour ($S)"; exit 1; }
    printf '  %s, %s s\n' "$S" "$(( $(date +%s) - T0 ))"; sleep 20
  done
  curl -sf -o "$CLIP" "$H3/v1/videos/$ID/content"
  echo "  ✓ clip $((i+1)) in $(( $(date +%s) - T0 )) s"
done
rm -f "$REF_B64"
fi

# ── 4. Cards and captions, cut into one film (1080x1920, 30 fps, silent) ──
echo "→ cutting the film"
SEG="$OUT/seg"; rm -rf "$SEG"; mkdir -p "$SEG"
GREEN="0x1f2d27"; ENC=(-c:v libx264 -pix_fmt yuv420p -r 30 -preset medium -crf 18 -an)
txt() { printf '%s' "$2" > "$SEG/$1.txt"; echo "$SEG/$1.txt"; }
card() { # name seconds then pairs of: textfile size y font
  local name=$1 secs=$2; shift 2; local f="fade=in:0:12,fade=out:st=$(awk "BEGIN{print $secs-0.4}"):d=0.4"
  local draws=""
  while [ $# -gt 0 ]; do draws+="drawtext=fontfile='$4':textfile='$1':fontsize=$2:fontcolor=white:x=(w-text_w)/2:y=$3,"; shift 4; done
  ffmpeg -v error -y -f lavfi -i "color=c=$GREEN:s=1080x1920:d=$secs:r=30" -vf "${draws}$f" "${ENC[@]}" "$SEG/$name.mp4"
}
card 00-title 4 \
  "$(txt t1 'MANDAG')" 110 760 "$FONT_B" \
  "$(txt t2 'Baller, forlår & lægge')" 56 900 "$FONT" \
  "$(txt t3 '5–7 km roligt tempo · styrke ca. 25–40 min')" 40 990 "$FONT"
for i in 0 1 2 3 4; do
  n=$((i+1))
  N=$(txt "n$n" "${NAMES[$i]}"); R=$(txt "r$n" "${REPS[$i]}"); C=$(txt "c$n" "$(printf '%s' "${CUES[$i]}" | fold -s -w 34)")
  K=$(txt "k$n" "$n / 5")
  ffmpeg -v error -y -i "$OUT/clip-$n.mp4" -vf "scale=1080:1920:flags=lanczos,setsar=1,\
drawbox=x=0:y=0:w=iw:h=330:color=black@0.45:t=fill,\
drawtext=fontfile='$FONT':textfile='$K':fontsize=38:fontcolor=white@0.8:x=60:y=70,\
drawtext=fontfile='$FONT_B':textfile='$N':fontsize=76:fontcolor=white:x=60:y=130,\
drawtext=fontfile='$FONT_B':textfile='$R':fontsize=52:fontcolor=0xe9b07a:x=60:y=230,\
drawbox=x=0:y=ih-360:w=iw:h=360:color=black@0.45:t=fill,\
drawtext=fontfile='$FONT':textfile='$C':fontsize=46:line_spacing=14:fontcolor=white:x=60:y=h-310,\
fade=in:0:9" "${ENC[@]}" "$SEG/$(printf '%02d' $n)-ex.mp4"
done
card 90-end 5 \
  "$(txt e1 'Husk')" 80 700 "$FONT_B" \
  "$(txt e2 "$(printf 'Rolig teknik før tung vægt.\nNotér belastningen, og tilpas\nturen efter dagsformen.')")" 50 840 "$FONT" \
  "$(txt e3 'Lavet med AI · MiniMax H3 (Singularity V2) på mux')" 30 1720 "$FONT"
ls "$SEG"/*.mp4 | sort | sed "s/.*/file '&'/" > "$SEG/list.txt"
FILM="$OUT/training-monday.mp4"
ffmpeg -v error -y -f concat -safe 0 -i "$SEG/list.txt" -c copy -movflags +faststart "$FILM"
ffmpeg -v error -y -ss 6 -i "$FILM" -frames:v 1 "$OUT/poster.jpg"
echo "✓ the film: $FILM ($(ffprobe -v error -show_entries format=duration -of csv=p=0 "$FILM" | cut -d. -f1) s)"
echo "  open it: open \"$FILM\""
