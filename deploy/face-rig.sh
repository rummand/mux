#!/bin/sh
# A real Blender face rig for Thread's Performer (Character and performance proposal, phase 0; owner 2026-12-26:
# "thought u used blender"). MPFB 2 (MakeHuman for Blender; code GPL-3.0, MakeHuman assets CC0) installed into the
# Mac's Blender from extensions.blender.org, then probed headless.
#   ./deploy/face-rig.sh --probe     install MPFB if missing and print what it offers headless
#   ./deploy/face-rig.sh --render [job.json]   render a performance (default server/rig/snarl_tongue.json) grey, as an mp4
#                                     and print it base64 between B64-BEGIN/B64-END so it can be fetched from the log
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
if [ "${1:-}" = "--render" ]; then
  JOB="${2:-$ROOT/server/rig/snarl_tongue.json}"
  # MakeHuman asset packs: system assets (CC0) and faceunits01 (ARKit face units); downloaded to the drive (owner's rule)
  PK="/Volumes/PortableSSD/mux-cold/makehuman-packs"; [ -d /Volumes/PortableSSD ] || PK="$HOME/.mux/makehuman-packs"
  mkdir -p "$PK"
  for u in https://files.makehumancommunity.org/asset_packs/makehuman_system_assets/makehuman_system_assets_cc0.zip https://files.makehumancommunity.org/functional/faceunits01.zip; do
    f="$PK/$(basename "$u")"; [ -s "$f" ] || { curl -sfL -o "$f.part" "$u" && mv "$f.part" "$f"; }
    echo "  pack $(basename "$f"): $(du -h "$f" | cut -f1)"
  done
  unzip -l "$PK/faceunits01.zip" | grep -i -E "licen|readme" | sed 's/^/  /' || true
  unzip -p "$PK/faceunits01.zip" '*LICENSE*' '*license*' 2>/dev/null | head -5 | sed 's/^/  licence: /' || true
  # MPFB 2 of 2026-10-10 has no pack installer in its services: a pack is a zip of asset folders (eyes/, teeth/,
  # targets/...), unzipped into MPFB's user data. A zip with one wrapper folder is unzipped from inside it.
  UD="$HOME/Library/Application Support/Blender/5.3/extensions/.user/blender_org/mpfb/data"; mkdir -p "$UD"
  for z in "$PK/makehuman_system_assets_cc0.zip" "$PK/faceunits01.zip"; do
    tops=$(unzip -Z1 "$z" | cut -d/ -f1 | sort -u | tr '\n' ' ')
    echo "  $(basename "$z") top folders: $tops"
    if [ "$(echo "$tops" | wc -w)" -eq 1 ] && ! echo "$tops" | grep -qE '^(eyes|teeth|tongue|targets|eyebrows|eyelashes|skins|hair|clothes|proxymeshes) $'; then
      T=$(mktemp -d); unzip -q -o "$z" -d "$T"; cp -R "$T/$(echo $tops)/." "$UD/"; rm -rf "$T"
    else unzip -q -o "$z" -d "$UD"; fi
  done
  for d in eyes eyebrows eyelashes teeth tongue targets; do echo "  user data $d: $(find "$UD/$d" -type f 2>/dev/null | wc -l | tr -d ' ') files"; done
  WORK="$HOME/.mux/rig/$(date +%Y%m%d-%H%M%S)"; mkdir -p "$WORK"
  MARK="$HOME/.mux/rig/.packs-installed"
  # always offered; the render installs a pack only when MPFB doesn't already see it
  PACKS="[]"
  python3 -c "import json,sys;j=json.load(open('$JOB'));j['out']='$WORK';j['packs']=$PACKS;json.dump(j,open('$WORK/job.json','w'))"
  echo "→ render in Blender (MPFB human, ARKit face units, clay)"
  t0=$(date +%s)
  "$BLENDER" -b --python "$ROOT/server/rig/render_performance.py" -- "$WORK/job.json" 2>&1 | grep -E '^MUX|Error|Traceback|line [0-9]' | sed 's/^MUX /  /' | head -80 > "$WORK/notes.txt"; cat "$WORK/notes.txt"
  ls "$WORK"/f_*.png >/dev/null 2>&1 || { echo "✗ no frames"; exit 1; }
  touch "$MARK"
  FPS=$(python3 -c "import json;print(json.load(open('$WORK/job.json')).get('fps',24))")
  ffmpeg -v error -y -framerate "$FPS" -pattern_type glob -i "$WORK/f_*.png" -c:v libx264 -crf 20 -pix_fmt yuv420p "$WORK/performer.mp4"
  echo "  rendered in $(( $(date +%s) - t0 )) s: $WORK/performer.mp4 ($(du -h "$WORK/performer.mp4" | cut -f1))"
  # a small copy for the log (the ops log returns its last 400 lines): 384 px wide; the full one stays in $WORK
  ffmpeg -v error -y -i "$WORK/performer.mp4" -vf scale=384:-2 -c:v libx264 -crf 30 -pix_fmt yuv420p "$WORK/small.mp4"
  echo "B64-BEGIN"; base64 -i "$WORK/small.mp4" | fold -w 160; echo "B64-END"
  echo "→ notes again (after the clip, for the log's tail)"
  for d in eyes eyebrows eyelashes teeth tongue targets; do echo "  user data $d: $(find "$UD/$d" -type f 2>/dev/null | wc -l | tr -d ' ') files"; done
  find "$UD/targets" -maxdepth 2 -type d 2>/dev/null | sed "s|$UD/||" | head -12 | sed 's/^/  dir /'
  cat "$WORK/notes.txt"
  exit 0
fi
if [ "${1:-}" = "--walk" ]; then
  # a catwalk on the Performer's body through a grey stand-in for the pavilion (server/rig/render_walk.py); the clip
  # comes back as base64 in the log for job_log
  JOB_IN="${2:-$ROOT/server/rig/walk_elin.json}"
  WORK="$HOME/.mux/rig/walk-$(date +%Y%m%d-%H%M%S)"; mkdir -p "$WORK/frames"
  node -e 'const j=JSON.parse(require("fs").readFileSync(process.argv[1]));j.out=process.argv[2];require("fs").writeFileSync(process.argv[3],JSON.stringify(j))' "$JOB_IN" "$WORK/frames" "$WORK/job.json"
  t0=$(date +%s)
  "$BLENDER" -b --python "$ROOT/server/rig/render_walk.py" -- "$WORK/job.json" 2>&1 | grep -E '^MUX|Error|Traceback|line [0-9]' | sed 's/^MUX /  /' | head -60
  n=$(ls "$WORK/frames" | wc -l | tr -d ' '); echo "  $n frames in $(( $(date +%s) - t0 )) s"
  [ "$n" -gt 0 ] || { echo "✗ no frames"; exit 1; }
  ffmpeg -v error -y -framerate 24 -i "$WORK/frames/f_%04d.png" -c:v libx264 -crf 20 -pix_fmt yuv420p "$WORK/walk.mp4"
  echo "  $(du -k "$WORK/walk.mp4" | cut -f1) kB → $WORK/walk.mp4"
  echo "B64-BEGIN"; base64 < "$WORK/walk.mp4" | fold -w 160; echo "B64-END"
  exit 0
fi
if [ "${1:-}" = "--export-body" ]; then
  # the whole human with MPFB's game_engine skeleton for Thread's Performer (joint limits are Thread's), plus its bone
  # list and rest positions; gzip+base64 in the log for job_log
  # a shaped body: ./deploy/face-rig.sh --export-body job.json, or the job as the env BODY_JOB (JSON {macros, targets,
  # dials}); it adds the live dial:/target: morphs on every mesh (server/rig/export_body.py, docs/body-fit.md)
  OUT="$HOME/.mux/rig/performer-body.glb"; mkdir -p "$(dirname "$OUT")"
  ARG="${2:-game_engine}"
  if [ -n "${BODY_JOB:-}" ]; then ARG="$(dirname "$OUT")/body-job.json"; printf '%s' "$BODY_JOB" > "$ARG"; fi
  "$BLENDER" -b --python "$ROOT/server/rig/export_body.py" -- "$OUT" "$ARG" 2>&1 | grep -E '^MUX|Error|Traceback|line [0-9]' | grep -v '^MUX bone ' | sed 's/^MUX /  /' | head -200
  [ -s "$OUT" ] || { echo "✗ no glb"; exit 1; }
  echo "  sha256 $(shasum -a 256 "$OUT" | cut -d' ' -f1)  $(du -k "$OUT" | cut -f1) kB, gzip $(gzip -9 -c "$OUT" | wc -c | tr -d ' ') bytes"
  [ "${BODY_NO_B64:-}" = 1 ] && exit 0
  echo "B64GZ-BEGIN"; gzip -9 -c "$OUT" | base64 | fold -w 160; echo "B64GZ-END"
  exit 0
fi
if [ "${1:-}" = "--export" ]; then
  # the Performer's head for Thread (same mesh and ARKit keys as --render), gzip+base64 in the log; read it whole
  # with the ops tool job_log (64 kB at a time)
  PK="/Volumes/PortableSSD/mux-cold/makehuman-packs"; [ -d /Volumes/PortableSSD ] || PK="$HOME/.mux/makehuman-packs"
  echo "→ faceunits01 licence and readme"
  unzip -Z1 "$PK/faceunits01.zip" | grep -i -v '\.target$' | head -10 | sed 's/^/  file: /'
  for f in $(unzip -Z1 "$PK/faceunits01.zip" | grep -i -E 'licen|readme|\.json$' | head -4); do unzip -p "$PK/faceunits01.zip" "$f" | head -c 600 | sed "s|^|  $f: |"; echo; done
  OUT="$HOME/.mux/rig/performer-head.glb"; mkdir -p "$(dirname "$OUT")"
  "$BLENDER" -b --python "$ROOT/server/rig/export_head.py" -- "$OUT" "${2:-0.24}" 2>&1 | grep -E '^MUX|Error|Traceback|line [0-9]' | sed 's/^MUX /  /' | head -40
  [ -s "$OUT" ] || { echo "✗ no glb"; exit 1; }
  echo "  sha256 $(shasum -a 256 "$OUT" | cut -d' ' -f1)"
  echo "B64GZ-BEGIN"; gzip -9 -c "$OUT" | base64 | fold -w 160; echo "B64GZ-END"
  exit 0
fi
echo "→ probe"
"$BLENDER" -b --online-mode --python "$ROOT/server/rig/probe_mpfb.py" 2>&1 | grep -E '^MUX|Error|Traceback' | sed 's/^MUX /  /' | head -80
