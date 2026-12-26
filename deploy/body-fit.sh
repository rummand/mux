#!/bin/sh
# Body fitting from reference images (Thread's "Body sculpting and fitting" proposal, phase 0; owner 2026-12-26: "Build
# the proposal"). Outline (segmentation) and joints (pose) of a person in a photo, then a search over MakeHuman's dials
# in the Mac's Blender (MPFB 2) until the rig's projected outline and bone lengths match. Method, licences, results:
# docs/body-fit.md. Photos live only in a work folder under ~/.mux/body-fit and are deleted after the fit; nothing
# about them is logged except sizes and scores.
#   ./deploy/body-fit.sh --probe            read-only: what Python, packages and models this Mac already has
#   ./deploy/body-fit.sh --put <name>       store one photo (JPEG, base64 split over env B64_00..B64_19) in the inbox
#   ./deploy/body-fit.sh --fit [hints.json] fit every photo in the inbox, print overlays (base64) and measurements,
#                                           then delete the photos
#   ./deploy/body-fit.sh --setup            make ~/.mux/body-fit-venv (segmentation + pose), weights on the drive
#   ./deploy/body-fit.sh --check [macros]   check server/rig/body_model.py (numpy) against MPFB in Blender
# --fit takes hints as the env BODYFIT_HINTS (JSON: height_cm, age_years, macros, weights per photo, iters).
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BLENDER="${MUX_SCENE_BLENDER:-/Applications/Blender.app/Contents/MacOS/Blender}"
BF="$HOME/.mux/body-fit"; INBOX="$BF/inbox"; VENV="$HOME/.mux/body-fit-venv"
COLD="/Volumes/PortableSSD/mux-cold"; [ -d "$COLD" ] || COLD="$HOME/.mux/cold-fallback"
W="$COLD/body-fit"
mode="${1:---probe}"

if [ "$mode" = "--probe" ]; then
  echo "→ pythons"
  for p in python3 python3.12 python3.11 python3.13 /opt/homebrew/bin/python3; do command -v "$p" >/dev/null 2>&1 && echo "  $p: $("$p" -V 2>&1)"; done
  echo "→ venvs under ~/.mux and the packages that matter"
  for v in "$HOME"/.mux/*venv*; do
    [ -x "$v/bin/python" ] || continue
    pk=$("$v/bin/python" -m pip list 2>/dev/null | grep -i -E '^(torch|torchvision|onnxruntime|mediapipe|rembg|opencv|transformers|timm|scipy|cma|scikit-image|ultralytics|kornia|segment|sam2|rtmlib|mmpose|controlnet|numpy|pillow|einops|huggingface)' | awk '{printf "%s=%s ", $1, $2}')
    echo "  $(basename "$v"): $("$v/bin/python" -V 2>&1) $pk"
  done
  echo "→ Blender's Python"
  "$BLENDER" -b --python-expr "import sys;print('MUXPY', sys.version.split()[0]);
import importlib
for m in ('numpy','scipy','cv2','PIL'):
  try: importlib.import_module(m); print('MUXPY has', m)
  except Exception as e: print('MUXPY no', m)" 2>/dev/null | grep MUXPY | sed 's/^MUXPY /  /'
  echo "→ weights that may already be here (hugging face caches, drive)"
  for d in "$HOME/.cache/huggingface/hub" "$HOME"/.mux/hf* "$COLD"/hf* "$COLD"/huggingface* "$HOME/.u2net" "$COLD"; do
    [ -d "$d" ] && ls "$d" 2>/dev/null | grep -i -E 'birefnet|rmbg|u2net|sam|dwpose|rtmpose|vitpose|sapiens|mediapipe|pose|matting|segment|depth' | sed "s|^|  $d: |" | head -20
  done
  ls "$HOME/.u2net" 2>/dev/null | sed 's/^/  u2net: /' || true
  echo "→ the inbox"; ls -la "$INBOX" 2>/dev/null | sed 's/^/  /' || echo "  (none)"
  exit 0
fi

if [ "$mode" = "--put" ]; then
  name="${2:?name}"; case "$name" in *[!a-z0-9_-]*) echo "✗ name: a-z 0-9 _ -"; exit 2;; esac
  mkdir -p "$INBOX"; chmod 700 "$BF" "$INBOX"
  python3 - "$INBOX/$name.jpg" <<'PY'
import os, sys, base64
s = "".join(os.environ.get(f"B64_{i:02d}", "") for i in range(20))
b = base64.b64decode(s)
assert b[:2] == b"\xff\xd8", "not a JPEG"
open(sys.argv[1], "wb").write(b); print(f"  stored {os.path.basename(sys.argv[1])}: {len(b)} bytes")
PY
  ls "$INBOX" | sed 's/^/  inbox: /'
  exit 0
fi

if [ "$mode" = "--setup" ]; then
  PY="$(command -v python3.12 || command -v python3.11 || command -v python3)"
  [ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
  "$VENV/bin/python" -m pip install -q --upgrade pip
  # rtmlib (Apache-2.0): RTMPose/DWPose whole-body joints on onnxruntime, no torch; rembg (MIT) with BiRefNet (MIT)
  "$VENV/bin/python" -m pip install -q onnxruntime rtmlib "rembg[cpu]" opencv-python-headless pillow numpy 2>&1 | tail -3
  "$VENV/bin/python" -m pip list 2>/dev/null | grep -i -E '^(onnxruntime|rtmlib|rembg|opencv|numpy|pillow) ' | sed 's/^/  /'
  mkdir -p "$W/u2net" "$W/rtmlib"
  exit 0
fi

if [ "$mode" = "--check" ]; then
  "$BLENDER" -b --python "$ROOT/server/rig/check_body_model.py" -- "${2:-}" 2>&1 | grep -E '^MUX|Error|Traceback|line [0-9]' | sed 's/^MUX /  /' | head -60
  exit 0
fi

if [ "$mode" = "--fit" ]; then
  [ -x "$VENV/bin/python" ] || { echo "✗ no $VENV: run --setup"; exit 1; }
  ls "$INBOX"/*.jpg >/dev/null 2>&1 || { echo "✗ the inbox is empty"; exit 1; }
  RUN="$BF/run-$(date +%Y%m%d-%H%M%S)"; mkdir -p "$RUN"; chmod 700 "$RUN"
  # the photos, their outlines and the overlays go when the job ends, whatever happens; result.json (dials, numbers) stays
  trap 'rm -rf "$INBOX"; find "$RUN" -type f ! -name result.json -delete; echo "  photos deleted"' EXIT
  if [ -n "${BODYFIT_HINTS:-}" ]; then printf '%s' "$BODYFIT_HINTS" > "$RUN/hints.in"; else echo '{}' > "$RUN/hints.in"; fi
  MPFB_DATA="$(ls -d "$HOME/Library/Application Support/Blender/"*/extensions/blender_org/mpfb/data 2>/dev/null | tail -1)"; export MPFB_DATA
  echo "  MakeHuman data: ${MPFB_DATA:-not found}"
  echo "→ outline and joints (segmentation + pose)"
  U2NET_HOME="$W/u2net" TORCH_HOME="$W/torch" "$VENV/bin/python" "$ROOT/server/rig/body_detect.py" "$INBOX" "$RUN" 2>&1 | grep -E '^MUX|Error|Traceback|line [0-9]' | sed 's/^MUX /  /'
  echo "→ dial search (numpy MakeHuman, checked against MPFB by --check)"
  t0=$(date +%s)
  "$VENV/bin/python" "$ROOT/server/rig/fit_body.py" "$RUN" "$RUN/hints.in" 2>&1 | grep -E '^MUX|Error|Traceback|line [0-9]' | sed 's/^MUX /  /' | head -300
  echo "  fit in $(( $(date +%s) - t0 )) s"
  for f in "$RUN"/*_overlay.jpg "$RUN"/*_side.jpg; do
    [ -s "$f" ] || continue
    echo "IMG-BEGIN $(basename "$f")"; base64 < "$f" | fold -w 160; echo "IMG-END"
  done
  [ -s "$RUN/result.json" ] && { echo "RESULT-BEGIN"; cat "$RUN/result.json"; echo; echo "RESULT-END"; }
  exit 0
fi
echo "unknown mode $mode"; exit 2
