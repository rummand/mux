#!/bin/sh
# Lip-sync for Elin, a test on this Mac only (no mux route, no Thread UI): the proposal "Voice and lip-sync for
# Characters" (Thread docs/proposals/2026-12-27-voice-lipsync.html) asked what lip-sync needs on mux. docs/lipsync.md
# has the method, the licences and what was measured.
#   ./deploy/lipsync.sh --put NAME PART TOTAL  part PART of TOTAL of an input file (base64 split over env B64_00..B64_19;
#                                     the last part checks env SHA, the file's sha256) into ~/.mux/lipsync/inbox/NAME;
#                                     prints byte counts only. NAME: line.mp3 (the spoken line), clip.mp4 (a face clip)
#   ./deploy/lipsync.sh --setup       the venv (~/.mux/lipsync/venv: torch, onnxruntime, insightface, diffusers…; pip's
#                                     cache on the drive) and, to the external drive, pinned: NVIDIA Audio2Face-3D v3.0
#                                     (the network and Claire's files), wav2vec2 XLSR-53 espeak phonemes, LAM-A2E (code
#                                     and weights), insightface buffalo_l, LatentSync's code; the checks (about 3 GB)
#   ./deploy/lipsync.sh --setup-ls    LatentSync 1.6's UNet and whisper-tiny, sd-vae-ft-mse to the drive (about 5.5 GB;
#                                     refused under 8 GB free there)
#   ./deploy/lipsync.sh --run         the line → ARKit tracks by the three engines (a2f, visemes, lam; time, peak memory,
#                                     mouth-vs-voice lag), each as a 5–6 s head-and-shoulders Performer take of Elin
#                                     (her body shape from env ACT_BODY_SHAPE, never printed; a talking capture on the
#                                     spot) through the scene server, the audio muxed in, the rendered mouth measured;
#                                     then LatentSync 1.6 over the face clip with the line (env LS_STEPS, LS_FP16=1,
#                                     LS_DEEPCACHE=0) — or, while it is not on the drive (or with WITH_MT=1), MuseTalk 1.5
#                                     on MLX (Bloom's face, already installed) frame by frame — measured before and
#                                     after; a sheet. Files come back base64
#                                     (<NAME>-BEGIN/END). env ENGINES (default "a2f visemes lam"), SKIP_LS=1, ONLY_LS=1, KEEP_INPUTS=1
# Nothing loaded is unloaded and nothing is restarted. Inputs are deleted when --run ends; nothing of them is logged.
# mux-lane: gpu; --put=light, --setup=download, --setup-ls=download
# mux-min-free-gb: 24
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
W="$MUX_HOME/lipsync"
INBOX="$W/inbox"
VENV="$W/venv"
PY="$VENV/bin/python"
SYS_PY="$(command -v python3.12 || command -v python3)"
L="$ROOT/server/lipsync"
mkdir -p "$W" "$INBOX"
chmod 700 "$W" "$INBOX"

# pinned sources (2026-12-27)
A2F_REPO=nvidia/Audio2Face-3D-v3.0;            A2F_REV=b74132732fd9a9d29b237bec193ded64c9745e91
W2V_REPO=facebook/wav2vec2-xlsr-53-espeak-cv-ft; W2V_REV=2c733782da5604684829819a5eb744c193fe9398
LAM_HF=3DAIGC/LAM_audio2exp;                    LAM_HF_REV=0fe5f4dbb283ec7d9c01688681e6e4b6ac314858
LAM_GIT=https://github.com/aigc3d/LAM_Audio2Expression; LAM_SHA=02a703c3ea7d8e360eb43098eca85ee98a083529
LS_HF=ByteDance/LatentSync-1.6;                  LS_HF_REV=c42c7e6c8e9c213626389fa7d9a3c444b8536353
LS_GIT=https://github.com/bytedance/LatentSync;  LS_SHA=a229c3948406bc2cf6eaf4873e662e70c6a04746
VAE_REPO=stabilityai/sd-vae-ft-mse;              VAE_REV=31f26fdeee1355a5c34592e401dd41e45d25a493
BUFFALO_URL=https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip
A2F_ONNX_SHA=db47c2701ca849de443c9e9f25657210f829a74fc458ee6fed603a8a501253a8

A2F="$COLD/lipsync-a2f-3d-v3"; W2V="$COLD/lipsync-w2v-espeak"; LAMW="$COLD/lipsync-lam-a2e"; LSW="$COLD/lipsync-latentsync-1.6"
VAE="$COLD/lipsync-sd-vae-ft-mse"; IFACE="$COLD/lipsync-insightface"; SRC="$COLD/lipsync-src"

case "${1:-}" in
--put)
  [ $# -eq 4 ] || { echo "--put NAME PART TOTAL"; exit 2; }
  NAME=$2 PART=$3 TOTAL=$4
  case "$NAME" in line.mp3|line.wav|clip.mp4) ;; *) echo "NAME must be line.mp3, line.wav or clip.mp4"; exit 2 ;; esac
  out="$INBOX/$NAME.part$PART"
  : > "$out.b64"
  for i in 00 01 02 03 04 05 06 07 08 09 10 11 12 13 14 15 16 17 18 19; do
    eval "v=\${B64_$i:-}"
    [ -n "$v" ] && printf %s "$v" >> "$out.b64"
  done
  base64 -D -i "$out.b64" -o "$out" && rm -f "$out.b64"
  echo "  part $PART/$TOTAL of $NAME: $(wc -c < "$out" | tr -d ' ') bytes"
  if [ "$PART" = "$TOTAL" ]; then
    : > "$INBOX/$NAME"
    for p in $(seq 1 "$TOTAL"); do
      [ -f "$INBOX/$NAME.part$p" ] || { echo "✗ part $p of $NAME is missing"; exit 1; }
      cat "$INBOX/$NAME.part$p" >> "$INBOX/$NAME"
    done
    rm -f "$INBOX/$NAME".part*
    got=$(shasum -a 256 "$INBOX/$NAME" | cut -d' ' -f1)
    [ "$got" = "${SHA:-}" ] || { rm -f "$INBOX/$NAME"; echo "✗ $NAME does not match its sha256: deleted"; exit 1; }
    echo "  $NAME complete: $(wc -c < "$INBOX/$NAME" | tr -d ' ') bytes, sha256 matches"
  fi
  exit 0 ;;

--setup)
  drive_online || { echo "✗ the external drive ($DRIVE) is not connected: every download goes to it"; exit 1; }
  echo "→ free: internal $(free_gb "$M") GB, drive $(free_gb "$DRIVE") GB (about 3 GB needed on the drive)"
  [ "$(free_gb "$DRIVE")" -ge 5 ] || { echo "✗ under 5 GB free on the drive"; exit 1; }
  echo "→ the venv: torch (BSD-3), onnxruntime (MIT), insightface (MIT code), diffusers/transformers (Apache-2.0)"
  [ -x "$PY" ] || "$SYS_PY" -m venv "$VENV"
  export PIP_CACHE_DIR="$COLD/pip-cache"
  "$PY" -m pip install -q --upgrade pip >/dev/null
  "$PY" -m pip install -q torch torchvision torchaudio "numpy<2.3" scipy onnxruntime librosa soundfile \
    "transformers==4.48.0" "diffusers==0.32.2" "accelerate>=0.26" "huggingface-hub<1" einops omegaconf \
    opencv-python-headless kornia python_speech_features imageio imageio-ffmpeg matplotlib pillow \
    DeepCache tiktoken more-itertools numba addict yapf insightface 2>&1 | grep -v '^\[notice\]' | tail -5
  "$PY" -c "import torch, onnxruntime, insightface, diffusers, transformers; print('  torch', torch.__version__, 'mps', torch.backends.mps.is_available(), '| onnxruntime', onnxruntime.__version__, '| insightface', insightface.__version__, '| diffusers', diffusers.__version__, '| transformers', transformers.__version__)"

  echo "→ Audio2Face-3D v3.0 (NVIDIA Open Model License): the network and Claire's files"
  h3_fetch "$A2F_REPO" "$A2F_REV" "$M/lipsync-a2f-3d-v3" network.onnx network_info.json model.json README.md \
    model_config_Claire.json model_data_Claire.npz bs_skin_Claire.npz bs_skin_config_Claire.json bs_tongue_Claire.npz \
    bs_tongue_config_Claire.json
  echo "  $(du -sh "$A2F" | cut -f1) in $A2F"
  [ "$(shasum -a 256 "$A2F/network.onnx" | cut -d' ' -f1)" = "$A2F_ONNX_SHA" ] || { echo "✗ network.onnx does not match its SHA-256"; exit 1; }
  echo "  network.onnx SHA-256 matches"
  echo "→ wav2vec2 XLSR-53 espeak phonemes (Apache-2.0)"
  h3_fetch "$W2V_REPO" "$W2V_REV" "$M/lipsync-w2v-espeak"
  echo "  $(du -sh "$W2V" | cut -f1)"
  echo "→ LAM-A2E weights (Apache-2.0) and code"
  h3_fetch "$LAM_HF" "$LAM_HF_REV" "$M/lipsync-lam-a2e"
  [ -f "$LAMW/pretrained_models/lam_audio2exp_streaming.tar" ] || (cd "$LAMW" && tar -xf LAM_audio2exp_streaming.tar)
  mkdir -p "$SRC"
  for pair in "lam-a2e $LAM_GIT $LAM_SHA" "latentsync $LS_GIT $LS_SHA"; do
    set -- $pair
    if [ ! -d "$SRC/$1/.git" ]; then git clone -q "$2" "$SRC/$1"; fi
    git -C "$SRC/$1" fetch -q origin "$3" 2>/dev/null || true
    git -C "$SRC/$1" checkout -q "$3"
    echo "  $1 at $(git -C "$SRC/$1" rev-parse --short HEAD) ($(head -1 "$SRC/$1/LICENSE" | sed 's/^ *//'))"
  done
  echo "→ insightface buffalo_l (models: non-commercial research only — allowed under the owner's rule)"
  mkdir -p "$IFACE/models"
  if [ ! -f "$IFACE/models/buffalo_l/det_10g.onnx" ]; then
    curl -sfL -m 600 -o "$IFACE/buffalo_l.zip" "$BUFFALO_URL" && (cd "$IFACE/models" && mkdir -p buffalo_l && cd buffalo_l && unzip -qo "$IFACE/buffalo_l.zip") && rm -f "$IFACE/buffalo_l.zip"
  fi
  ls "$IFACE/models/buffalo_l" | tr '\n' ' ' | sed 's/^/  /'; echo
  echo "→ the checks without a model"
  "$PY" "$L/test_lipsync.py" 2>&1 | tail -1
  echo "  drive now: $(free_gb "$DRIVE") GB free"
  echo "✓ lipsync setup"
  exit 0 ;;

--setup-ls)
  drive_online || { echo "✗ the external drive ($DRIVE) is not connected: every download goes to it"; exit 1; }
  echo "→ free: drive $(free_gb "$DRIVE") GB (about 5.5 GB needed)"
  [ "$(free_gb "$DRIVE")" -ge 8 ] || { echo "✗ under 8 GB free on the drive: LatentSync's 5 GB UNet would leave it nearly full"; exit 1; }
  echo "→ LatentSync 1.6 (CreativeML OpenRAIL++): the UNet and whisper-tiny"
  h3_fetch "$LS_HF" "$LS_HF_REV" "$M/lipsync-latentsync-1.6" latentsync_unet.pt whisper/tiny.pt README.md config.json
  echo "  $(du -sh "$LSW" | cut -f1)"
  echo "→ sd-vae-ft-mse (MIT)"
  h3_fetch "$VAE_REPO" "$VAE_REV" "$M/lipsync-sd-vae-ft-mse" config.json diffusion_pytorch_model.safetensors
  mkdir -p "$LSW/auxiliary/models"; [ -e "$LSW/auxiliary/models/buffalo_l" ] || ln -s "$IFACE/models/buffalo_l" "$LSW/auxiliary/models/buffalo_l"
  echo "  drive now: $(free_gb "$DRIVE") GB free"
  echo "✓ lipsync LatentSync setup"
  exit 0 ;;

--run) ;;
*) echo "usage: --put NAME PART TOTAL | --setup | --setup-ls | --run"; exit 2 ;;
esac

# ── --run ────────────────────────────────────────────────────────────────────────────────────────────────────────
[ -x "$PY" ] || { echo "✗ run ./deploy/lipsync.sh --setup first"; exit 1; }
LINE="$INBOX/line.mp3"; [ -f "$LINE" ] || LINE="$INBOX/line.wav"
[ -f "$LINE" ] || { echo "✗ no line in $INBOX: --put line.mp3 first"; exit 1; }
OUT="$W/out-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$OUT"
cleanup() { [ -n "${KEEP_INPUTS:-}" ] || rm -f "$INBOX/line.mp3" "$INBOX/line.wav" "$INBOX/clip.mp4"; }
trap cleanup EXIT
ffmpeg -v error -y -i "$LINE" -ac 1 -ar 16000 "$OUT/line.wav"
ffmpeg -v error -y -i "$LINE" -ac 1 -ar 48000 -c:a pcm_s16le "$OUT/line48.wav"
DUR=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$OUT/line.wav")
echo "→ the line: ${DUR} s; memory free now $(vm_stat | awk '/Pages free/ {gsub(/\./,"",$3); printf "%.1f GB", $3*16384/1e9}')"
peak() { awk '/maximum resident set size/ {printf "%.2f GB", $1/1e9}' "$1"; }
b64() { echo "$1-BEGIN"; base64 -i "$2" | fold -w 160; echo "$1-END"; }
ENGINES="${ENGINES:-a2f visemes lam}"

if [ -z "${ONLY_LS:-}" ]; then
  echo "→ audio → ARKit tracks"
  for e in $ENGINES; do
    case "$e" in
      a2f) args="--a2f $A2F" ;;
      visemes) args="--w2v $W2V --device mps" ;;
      lam) args="--lam-repo $SRC/lam-a2e --lam-weight $LAMW/pretrained_models/lam_audio2exp_streaming.tar --device mps" ;;
    esac
    if /usr/bin/time -l "$PY" "$L/lipsync_test.py" tracks --engine "$e" --audio "$OUT/line.wav" --out "$OUT" $args \
        > "$OUT/$e.log" 2> "$OUT/$e.time"; then
      grep -v '^  onnx' "$OUT/$e.log" | sed 's/^/  /'
      echo "    peak memory (RSS): $(peak "$OUT/$e.time")"
    else
      echo "  ✗ $e failed:"; tail -15 "$OUT/$e.log" "$OUT/$e.time" | sed 's/^/    /'
    fi
  done

  echo "→ Elin's talking capture for the takes (cmu-18_08, 'conversation - explain with hand gestures')"
  "$ROOT/deploy/motion.sh" --fetch cmu-18_08 2>&1 | grep -E 'cmu-18_08|✗' | sed 's/^/  /' || true
  curl -sf -o /dev/null "http://127.0.0.1:8319/health" || { echo "✗ the scene server is not running (deploy/scene-render.sh)"; exit 1; }
  for e in $ENGINES; do
    [ -f "$OUT/$e.json" ] || continue
    echo "→ the $e take: head and shoulders, 768x1344, final"
    "$PY" "$L/lipsync_test.py" take --weights "$OUT/$e.json" --audio "$OUT/line.wav" --out "$OUT/take-$e.json" \
      --motion cmu-18_08 --start 3 --body-shape-env ACT_BODY_SHAPE | sed 's/^/  /'
    if ! "$SYS_PY" -I "$ROOT/server/rig/try_performance.py" --base http://127.0.0.1:8319/v1 --take "$OUT/take-$e.json" \
        --out "$OUT/r-$e" 2>&1 | sed 's/^/  /'; then :; fi
    if [ ! -s "$OUT/r-$e/performer.mp4" ]; then
      echo "  the body take did not render: the head-only Performer instead"
      "$PY" "$L/lipsync_test.py" take --weights "$OUT/$e.json" --audio "$OUT/line.wav" --out "$OUT/take-$e.json" | sed 's/^/  /'
      "$SYS_PY" -I "$ROOT/server/rig/try_performance.py" --base http://127.0.0.1:8319/v1 --take "$OUT/take-$e.json" \
        --out "$OUT/r-$e" 2>&1 | sed 's/^/  /' || true
    fi
    [ -s "$OUT/r-$e/performer.mp4" ] || { echo "  ✗ no render for $e"; continue; }
    ffmpeg -v error -y -i "$OUT/r-$e/performer.mp4" -i "$OUT/line48.wav" -map 0:v -map 1:a -c:v copy -c:a aac -b:a 160k \
      -metadata comment="AI-generated: synthetic voice and animation (mux lip-sync test)" "$OUT/rig-$e.mp4"
    "$PY" "$L/video_mouth.py" --video "$OUT/rig-$e.mp4" --audio "$OUT/line.wav" --models "$IFACE" --json "$OUT/m-rig-$e.json" | sed 's/^/  /'
  done
fi

MT_PY="$MUX_HOME/face-venv/bin/python"; MT_W="$MUX_HOME/models/musetalk-1.5-mlx-q8"
if [ -z "${SKIP_LS:-}" ] && [ -f "$INBOX/clip.mp4" ] && [ ! -f "$LSW/latentsync_unet.pt" ]; then
  echo "→ LatentSync 1.6 is not on the drive (./deploy/lipsync.sh --setup-ls): MuseTalk 1.5 (MLX, Bloom's face) instead"
fi
if [ -z "${SKIP_LS:-}" ] && [ -f "$INBOX/clip.mp4" ] && { [ ! -f "$LSW/latentsync_unet.pt" ] || [ -n "${WITH_MT:-}" ]; }; then
  if [ -x "$MT_PY" ] && [ -d "$MT_W" ]; then
    echo "→ MuseTalk 1.5 (MLX q8) over the face clip with the line"
    cp "$INBOX/clip.mp4" "$OUT/clip.mp4"
    [ -f "$OUT/m-clip.json" ] || "$PY" "$L/video_mouth.py" --video "$OUT/clip.mp4" --audio "$OUT/line.wav" --models "$IFACE" --json "$OUT/m-clip.json" | sed 's/^/  before (the clip as made, against the line): /'
    if /usr/bin/time -l "$MT_PY" -I "$L/musetalk_video.py" --weights "$MT_W" --video "$OUT/clip.mp4" --audio "$OUT/line.wav" \
        --out "$OUT/mt-raw.mp4" > "$OUT/mt.log" 2> "$OUT/mt.time"; then
      grep '^MT ' "$OUT/mt.log" | sed 's/^/  /'
      echo "  peak memory (RSS): $(peak "$OUT/mt.time")"
      ffmpeg -v error -y -i "$OUT/mt-raw.mp4" -i "$OUT/line48.wav" -map 0:v -map 1:a -c:v copy -c:a aac -b:a 160k -shortest \
        -metadata comment="AI-generated: synthetic person, voice and lip-sync (mux lip-sync test)" "$OUT/mt-elin.mp4"
      "$PY" "$L/video_mouth.py" --video "$OUT/mt-elin.mp4" --audio "$OUT/line.wav" --models "$IFACE" --json "$OUT/m-mt.json" | sed 's/^/  after: /'
    else
      echo "  ✗ MuseTalk failed:"; tail -25 "$OUT/mt.log" "$OUT/mt.time" | sed 's/^/    /'
    fi
  else
    echo "  ✗ MuseTalk is not installed (deploy/face.sh)"
  fi
fi
if [ -z "${SKIP_LS:-}" ] && [ -f "$INBOX/clip.mp4" ] && [ -f "$LSW/latentsync_unet.pt" ]; then
  echo "→ LatentSync 1.6 over the face clip with the line"
  cp "$INBOX/clip.mp4" "$OUT/clip.mp4"
  "$PY" "$L/video_mouth.py" --video "$OUT/clip.mp4" --audio "$OUT/line.wav" --models "$IFACE" --json "$OUT/m-clip.json" | sed 's/^/  before (the clip as made, against the line): /'
  LSARGS="--steps ${LS_STEPS:-20} --guidance 1.5"
  [ -n "${LS_FP16:-}" ] && LSARGS="$LSARGS --fp16"
  [ "${LS_DEEPCACHE:-1}" = 1 ] && LSARGS="$LSARGS --deepcache"
  if /usr/bin/time -l "$PY" "$L/latentsync_run.py" --repo "$SRC/latentsync" --ckpt "$LSW" --vae "$VAE" \
      --video "$OUT/clip.mp4" --audio "$OUT/line.wav" --out "$OUT/ls-raw.mp4" $LSARGS > "$OUT/ls.log" 2> "$OUT/ls.time"; then
    grep '^LS ' "$OUT/ls.log" | sed 's/^/  /'
    echo "  peak memory (RSS): $(peak "$OUT/ls.time")"
    # the line at full quality, and the AI label in the file's metadata (the picture keeps the clip's own label)
    ffmpeg -v error -y -i "$OUT/ls-raw.mp4" -i "$OUT/line48.wav" -map 0:v -map 1:a -c:v copy -c:a aac -b:a 160k \
      -metadata comment="AI-generated: synthetic person, voice and lip-sync (mux lip-sync test)" "$OUT/ls-elin.mp4"
    "$PY" "$L/video_mouth.py" --video "$OUT/ls-elin.mp4" --audio "$OUT/line.wav" --models "$IFACE" --json "$OUT/m-ls.json" | sed 's/^/  after: /'
  else
    echo "  ✗ LatentSync failed:"; tail -30 "$OUT/ls.log" | sed 's/^/    /'; tail -5 "$OUT/ls.time" | sed 's/^/    /'
  fi
fi

echo "→ the sheet"
ROWS=""
for e in $ENGINES; do [ -f "$OUT/rig-$e.mp4" ] && ROWS="$ROWS --row rig-$e=$OUT/rig-$e.mp4=$OUT/m-rig-$e.json"; done
[ -f "$OUT/clip.mp4" ] && ROWS="$ROWS --row clip-before=$OUT/clip.mp4=$OUT/m-clip.json"
[ -f "$OUT/ls-elin.mp4" ] && ROWS="$ROWS --row latentsync-1.6=$OUT/ls-elin.mp4=$OUT/m-ls.json"
[ -f "$OUT/mt-elin.mp4" ] && ROWS="$ROWS --row musetalk-1.5=$OUT/mt-elin.mp4=$OUT/m-mt.json"
[ -n "$ROWS" ] && "$PY" "$L/lipsync_test.py" sheet --out "$OUT/sheet.jpg" $ROWS | sed 's/^/  /'

echo "→ files back"
for e in $ENGINES; do
  [ -f "$OUT/rig-$e.mp4" ] && b64 "RIG-$(echo "$e" | tr a-z A-Z)" "$OUT/rig-$e.mp4"
  [ -f "$OUT/$e.json" ] && { gzip -c "$OUT/$e.json" > "$OUT/$e.json.gz"; b64 "TRACKS-$(echo "$e" | tr a-z A-Z)" "$OUT/$e.json.gz"; }
done
[ -f "$OUT/ls-elin.mp4" ] && b64 LS "$OUT/ls-elin.mp4"
[ -f "$OUT/mt-elin.mp4" ] && b64 MT "$OUT/mt-elin.mp4"
[ -f "$OUT/sheet.jpg" ] && b64 SHEET "$OUT/sheet.jpg"
for f in "$OUT"/m-*.json; do [ -f "$f" ] && b64 "M-$(basename "$f" .json | tr a-z A-Z)" "$f"; done
rm -f "$OUT/clip.mp4" "$OUT/line.wav" "$OUT/line48.wav"
echo "✓ lipsync run: $OUT"
