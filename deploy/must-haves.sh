#!/bin/sh
# The must-have LoRAs and encoders beside mux's video and image models (owner, 2026-12-25: "Yes add the must-haves to
# the queue"; the list and why: docs/research/2026-12-25-loras-encoders.html; what each one does here: docs/must-haves.md).
# Every file is pinned (deploy/addons/must.pins: repo, commit, SHA-256 or git blob), downloaded to the external drive
# (h3_fetch: "we download to the external drive always"), checked, and registered with cold storage under the model that
# uses it, so it comes in with that model and goes out with it. Run it again at any time: what is there is kept.
#
#   ./deploy/must-haves.sh              gates first (stops with the URLs to accept), then the downloads, the checks and
#                                       the folders; then:
#       video-hq-25 (LTX-2.5)  detail: true (DFR with the Pixel-Spatial-Upscaler IC-LoRA, up to 3840x2176), fps_x2
#                              (the temporal x2 upsampler) and decoder: "diffusion" — opt-in fields, nothing else changes
#       video-hq (LTX-2.3)     the text encoder → Gemma 3 12B QAT 4-bit, after one 2 s test clip with it; if the clip
#                              fails, back to the old encoder at once (--gemma plain switches back any time, no restart)
#       video-wan              speed "distill" (LightX2V's 1022/1217 4-step LoRAs) beside "lightning"
#       image-qwen             fast: true (Lightning v2-RL, 4 steps)
#       video-interpolate      a new route: RIFE 4.25 in MLX, 16/24 fps → 48/60 fps (POST /v1/videos/interpolate)
#     and restarts com.mux.video-hq, video-hq-25, video-wan and images when idle (a busy one is left; run again later).
#     Download only, for later (their docs say how to wire them): the H3 Ref2V 4-step adapter, LTX-2.3's temporal x2 and
#     spatial x1.5 upscalers (ltx-2-mlx v0.18.0 has no flag for them), SeedVR2 3B/7B (stills).
#   ./deploy/must-haves.sh --skip-gated install what is open now and leave the gated repos (run again once accepted)
#   ./deploy/must-haves.sh --no-test    the same without the Gemma test clip (the encoder choice is left as it is)
#   ./deploy/must-haves.sh --gemma qat|plain|8bit|bf16   choose LTX-2.3's text encoder (with a test clip unless
#                                       --no-test; 8bit and bf16 are deploy/nice-to-haves.sh's downloads)
#   ./deploy/must-haves.sh --railway    also Railway's mux: route video-interpolate → mac-studio/rife-4.25 for the tenants
#                                       in H3_TENANTS (default: thread). The other changes are fields on routes Railway
#                                       already has.
# Keys and tokens are never printed: the Hub's token reaches curl on its standard input only.
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
. "$(dirname "$0")/h3/addons.sh"
PINS="$ROOT/deploy/addons/must.pins"
TEST=1 RAILWAY= GEMMA_WANT=qat GEMMA_SET= SKIP=
while [ $# -gt 0 ]; do
  case "$1" in
    --no-test) TEST= ;;
    --railway) RAILWAY=1 ;;
    --skip-gated) SKIP=1 ;;
    --gemma) [ $# -ge 2 ] || { echo "--gemma needs qat, plain, 8bit or bf16"; exit 2; }; GEMMA_WANT=$2; GEMMA_SET=1; shift ;;
    *) echo "unknown flag $1"; exit 2 ;;
  esac
  shift
done
case "$GEMMA_WANT" in qat|plain|8bit|bf16) ;; *) echo "--gemma takes qat, plain, 8bit or bf16"; exit 2 ;; esac

# 2. Layout-To-Render: video-hq-25.sh's own (confirmed here, not fetched twice)
L2R="$M/ltx-2.5-ic-lora-layout-to-render/ltx-2.5-22b-ic-lora-layout-to-render-1.0.safetensors"
if [ -f "$L2R" ] || [ -f "$COLD/ltx-2.5-ic-lora-layout-to-render/$(basename "$L2R")" ]; then
  echo "✓ Layout-To-Render IC-LoRA: video-hq-25.sh installed it"
else
  echo "  Layout-To-Render IC-LoRA is not here: ./deploy/video-hq-25.sh installs it (with the LTX-2.5 gate accepted)"
fi
# 3. Wan's Seko Lightning pair: video-wan.sh's own (speed lightning); the Distill LoRAs are added below
echo "→ gate check: can this Mac's Hugging Face token read every pinned repo?"
addon_gates "$PINS"
if [ -n "$ADDON_GATED" ]; then
  addon_say_gated
  [ -n "$SKIP" ] || { echo "  (or run with --skip-gated to install the rest now)"; rm -f "$ADDON_RESOLVED"; exit 3; }
  echo "  --skip-gated: going on without them (what needs them answers 400 until this runs again with the gates accepted)"
else
  echo "  ✓ every repo is open to this token"
fi
echo "→ downloads to the external drive ($(drive_online && free_gb "$DRIVE" || echo '?') GB free there; about 45 GB in all)"
addon_install
rm -f "$ADDON_RESOLVED"
echo "→ cold storage: the add-on folders under their models"
addon_register

# RIFE 4.25: its own small venv (rife-mlx from GitHub at a pinned commit: it is not on PyPI) and agent
RIFE_REPO=https://github.com/xocialize/rife-mlx.git
RIFE_REV=764b89be56497fb26243d1de75f2957f3889e5d3   # v0.1.0, MIT
IVENV="$MUX_HOME/video-interpolate-venv"
IPORT=8342
echo "→ video-interpolate: rife-mlx @ $(printf '%.8s' "$RIFE_REV") in $IVENV, launchd com.mux.video-interpolate on :$IPORT"
if [ ! -f "$IVENV/.rife-$RIFE_REV" ]; then
  [ -x "$IVENV/bin/python" ] || /opt/homebrew/bin/python3 -m venv "$IVENV" 2>/dev/null || python3 -m venv "$IVENV"
  "$IVENV/bin/pip" install -q --upgrade pip
  "$IVENV/bin/pip" install -q "rife-mlx @ git+$RIFE_REPO@$RIFE_REV" numpy pillow
  touch "$IVENV/.rife-$RIFE_REV"
fi
h3_agent com.mux.video-interpolate "$IPORT" "$MUX_HOME/logs/video-interpolate.log" "$IVENV/bin/python" "$ROOT/server/video/interpolate_server.py" -- \
  MUX_INTERP_PORT=$IPORT MUX_INTERP_PYTHON="$IVENV/bin/python" MUX_INTERP_WEIGHTS="$M/rife-4.25" MUX_VIDEO_GPU_LOCK="$MUX_HOME/video-gpu.lock"
h3_register rife-4.25 "$IPORT" video-interpolate "RIFE 4.25 frame interpolation (MLX)" 23000000 \
  "RIFE 4.25 (hzwer/Practical-RIFE, MIT) in MLX (xocialize/rife-mlx, MIT; weights mlx-community/RIFE-4.25, MIT): a clip to 48/60 fps, its sound kept, the AI label burned in. POST /v1/videos/interpolate. docs/video-interpolate.md" \
  "Frame interpolation on the Mac (RIFE 4.25, MLX): a clip (video_b64, video_url or source_video_id) to a higher frame rate (fps 24-120 or factor 2/2.5/3/4), its sound kept, the AI label burned in. POST /v1/videos/interpolate. Opt-in (+video-interpolate); no fallback. docs/video-interpolate.md"
h3_folders rife-4.25 "$M/rife-4.25"

# This Mac's mux must know POST /v1/videos/interpolate (Railway passes requests on to it)
feature() { curl -sf "$1/health" | js 'process.exit((j.features||[]).includes("video-interpolate")?0:1)'; }
if ! feature "http://127.0.0.1:${MUX_PORT:-7070}"; then
  echo "→ mux on this Mac: build with /v1/videos/interpolate, then restart with no request in flight"
  (cd "$ROOT" && npm run build -w server >/dev/null) || { echo "✗ npm run build"; exit 1; }
  i=0
  until api GET /system | js 'process.exit(Object.values(j.inflight||{}).reduce((a,b)=>a+b,0)?1:0)'; do
    i=$((i + 1)); [ $i -lt 300 ] || { echo "  still busy after 5 minutes: restarting anyway"; break; }; sleep 1
  done
  launchctl kickstart -k "gui/$(id -u)/com.mux.server"
  i=0; until feature "http://127.0.0.1:${MUX_PORT:-7070}" 2>/dev/null; do
    i=$((i + 1)); [ $i -lt 60 ] || { echo "✗ mux did not come back with video-interpolate (is this tree on main?)"; exit 1; }; sleep 2
  done
  echo "  mux is back, with /v1/videos/interpolate"
fi

# The servers whose code learnt the new fields: restarted when idle (their add-ons default to the folders above)
echo "→ restarts (idle servers only)"
addon_idle_restart com.mux.video-hq-25 8340
addon_idle_restart com.mux.video-wan 8338
addon_idle_restart com.mux.images 8312
addon_idle_restart com.mux.video-hq 8330

# LTX-2.3's text encoder: the choice file hq_server.py reads per job; the old encoder stays registered and on disk
CHOICE="$MUX_HOME/video-hq-gemma"
case "$GEMMA_WANT" in
  qat) GDIR="$M/gemma-3-12b-it-qat-4bit-mlx" ;;
  plain) GDIR="$M/gemma-3-12b-it-4bit-mlx" ;;
  8bit) GDIR="$M/gemma-3-12b-it-8bit-mlx" ;;
  bf16) GDIR="$M/gemma-3-12b-it-qat-bf16" ;;
esac
PREV=$(cat "$CHOICE" 2>/dev/null || echo "$M/gemma-3-12b-it-4bit-mlx")
if [ "$GEMMA_WANT" = 8bit ] || [ "$GEMMA_WANT" = bf16 ]; then
  [ -d "$GDIR" ] || [ -d "$COLD/$(basename "$GDIR")" ] || { echo "✗ $(basename "$GDIR") is not downloaded: ./deploy/nice-to-haves.sh first"; exit 1; }
  # a chosen encoder comes in with LTX-2.3 from now on (it was kept on the drive "for later")
  grep -qxF "$GDIR" "$MUX_HOME/folders-extra/ltx-2.3-22b" 2>/dev/null || echo "$GDIR" >> "$MUX_HOME/folders-extra/ltx-2.3-22b"
  # shellcheck disable=SC2046
  h3_folders ltx-2.3-22b $(api GET /storage | js 'for (const f of j.folders.filter(f=>f.models.includes("ltx-2.3-22b"))) console.log(f.path)')
fi
if [ -z "$TEST" ]; then
  if [ -n "$GEMMA_SET" ]; then echo "$GDIR" > "$CHOICE"; echo "  LTX-2.3's text encoder: $(basename "$GDIR") (not tested: --no-test; switch back with --gemma plain)"
  else echo "  LTX-2.3's text encoder: $(basename "$PREV") (left as it is: --no-test)"; fi
elif [ "$(cat "$CHOICE" 2>/dev/null)" = "$GDIR" ] && [ -f "$MUX_HOME/logs/video-hq-gemma-ok-$(basename "$GDIR")" ]; then
  echo "✓ LTX-2.3's text encoder is $(basename "$GDIR"), tested before"
else
  echo "→ LTX-2.3 with $(basename "$GDIR"): one 2 s 768x448 test clip (room on the internal disk, the folders in)"
  h3_room 60
  h3_in ltx-2.3-22b "$M/ltx-2.3-mlx-q8"
  n=0; until [ -f "$GDIR/config.json" ]; do n=$((n + 1)); [ $n -lt 180 ] || { echo "✗ $(basename "$GDIR") did not come in"; exit 1; }; sleep 10; done
  echo "$GDIR" > "$CHOICE"
  id=$(curl -sf -H "content-type: application/json" -d '{"model":"ltx-2.3-22b","prompt":"A red kettle on a wooden table by a window, steam rising slowly, soft morning light, a static shot","size":"768x448","seconds":2,"seed":5}' \
    "http://127.0.0.1:8330/v1/videos/generations" | js 'console.log(j.id)') || id=
  S=failed; t0=$(date +%s)
  while [ -n "$id" ]; do
    S=$(curl -sf "http://127.0.0.1:8330/v1/videos/$id" | js 'console.log(j.status+(j.error?" "+j.error.message:"")+(j.stats?" — "+Object.entries(j.stats).map(([k,v])=>k+" "+v).join(", "):""))') || S=failed
    case "$S" in succeeded*|failed*|cancelled*) break ;; esac
    [ $(( $(date +%s) - t0 )) -lt 3600 ] || { S="failed: not done after an hour"; break; }
    sleep 15
  done
  case "$S" in
    succeeded*"text_encoder $(basename "$GDIR")"*)
      touch "$MUX_HOME/logs/video-hq-gemma-ok-$(basename "$GDIR")"
      echo "  ✓ LTX-2.3 made its clip with $(basename "$GDIR"): $S"
      echo "    (the old encoder stays on disk and registered; switch back with: $0 --gemma plain)" ;;
    *)
      echo "$PREV" > "$CHOICE"
      echo "✗ the test clip with $(basename "$GDIR") did not work ($S): LTX-2.3 is back on $(basename "$PREV")"
      exit 1 ;;
  esac
fi

if [ -n "$RAILWAY" ]; then
  echo "→ Railway mux"
  # shellcheck disable=SC1091
  . "$MUX_HOME/railway.env"
  GW="${MUX_GATEWAY_URL:-https://mux-production-0b55.up.railway.app}"
  if ! feature "$GW"; then
    # Railway's mux is deployed with `railway up`, not from GitHub: upload a clean worktree of origin/main
    echo "  Railway's mux does not know video-interpolate yet: railway up of origin/main"
    git -C "$ROOT" fetch -q origin main
    WT=$(mktemp -d /tmp/mux-deploy.XXXXXX) && rmdir "$WT"
    git -C "$ROOT" worktree add --detach "$WT" origin/main >/dev/null
    (cd "$WT" && railway up --detach -p a5bf89be-0ec9-4d3d-afcc-40226c2a86f4 -e production -s mux) || { git -C "$ROOT" worktree remove --force "$WT"; echo "✗ railway up"; exit 1; }
    git -C "$ROOT" worktree remove --force "$WT"
    i=0; until feature "$GW" 2>/dev/null; do i=$((i + 10)); [ $i -lt 900 ] || { echo "✗ Railway's mux still lacks video-interpolate after 15 min (is this on main?)"; exit 1; }; sleep 10; done
    echo "  ✓ Railway's mux knows video-interpolate"
  fi
  h3_railway rife-4.25 video-interpolate "Frame interpolation on the Mac (RIFE 4.25, MLX): a clip (video_b64, video_url or source_video_id) to a higher frame rate (fps 24-120 or factor 2/2.5/3/4), its sound kept, the AI label burned in. POST /v1/videos/interpolate. Opt-in (+video-interpolate); no fallback. docs/video-interpolate.md"
fi

echo "✓ must-haves in place. Try: detail: true on video-hq-25, speed \"distill\" on video-wan, fast: true on image-qwen,"
echo "  POST /v1/videos/interpolate. Download only for now: docs/must-haves.md. The nice-to-haves: ./deploy/nice-to-haves.sh"
