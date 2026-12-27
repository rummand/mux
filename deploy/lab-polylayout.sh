#!/bin/sh
# Thread Lab's rooms from photos on this Mac, route `lab-polylayout`: MapAnything (Apache build, metric cameras) then
# PolyLayout (ECCV 2026, ghanning/PolyLayout, Apache-2.0; ScanNet++ fine-tuned weights) on PyTorch MPS,
# server/lab/polylayout_server.py on 127.0.0.1:8336 (launchd com.mux.lab-polylayout). Contract: docs/lab.md; licences,
# what was changed for the Mac and what was measured: docs/polylayout.md.
#   ./deploy/lab-polylayout.sh             (--setup) code at the pinned commit, its venv (~/.mux/lab-polylayout-venv), the
#                                          weights to the external drive (PolyLayout 313 MB from the authors' Google
#                                          Drive, SHA-256 pinned; MapAnything Apache 4.9 GB, shared with the measure
#                                          server), the tests, the agent, mux's Lab routes and the opt-in model
#   ./deploy/lab-polylayout.sh --test      Thread's pavilion photographed from inside (Blender, 16 views: the living room
#                                          and the bathroom), its rooms measured by rays on the set's own mesh; PolyLayout
#                                          on the known cameras (MPS, then CPU), then the whole job (MapAnything's
#                                          cameras), then once through the server; sizes against the set, previews back
#                                          as base64 between JPG-…-BEGIN/END
#   ./deploy/lab-polylayout.sh --railway   Railway's lab-polylayout → mac-studio/polylayout, +lab-polylayout for thread
#                                          (needs Railway's mux deployed with the Lab: the owner's go)
# mux-lane: gpu; --railway=light
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
. "$ROOT/deploy/lab/lib.sh"
MODE=${1:---setup}
PORT=8336
MODEL_ID=polylayout
VENV="$MUX_HOME/lab-polylayout-venv"
CODE="$MUX_HOME/lab/polylayout"
CODE_REPO=https://github.com/ghanning/PolyLayout.git
CODE_REV=229648ab0ead61a97b4522c042354c6dd30d0cdd
MOGE_PIN="moge @ git+https://github.com/microsoft/MoGe.git@07444410f1e33f402353b99d6ccd26bd31e469e8"   # PolyLayout's own pin
UTILS3D_PIN="utils3d @ git+https://github.com/EasternJournalist/utils3d.git@3fab839f0be9931dac7c8488eb0e1600c236e183"
MAPANYTHING_COMMIT=3d10cf7a3016fc0f9bb13a071ee66c47b10be0d9   # as deploy/measure.sh
MAPANYTHING_REPO=facebook/map-anything-apache
MAPANYTHING_REV=00f9c245bbcb60522d1ed7f9e9d88462c6e3f38a
MA="$M/map-anything-apache"
W="$M/polylayout"
CKPT="$W/polylayout_scannetpp_fine_tuned/checkpoint_best.tar"
GDRIVE_ID=1rfrVKP9vVkcl0oyfdP0-AdNDqnH6yEU1                   # README: "Pretrained weights", polylayout_scannetpp_fine_tuned
GDRIVE_SHA=5e139b59054b67145dfa678e8df582f6d230ccf93986601084d32ac53eb2c593
LOG="$MUX_HOME/logs/lab-polylayout.log"
BLENDER="${MUX_SCENE_BLENDER:-/Applications/Blender.app/Contents/MacOS/Blender}"

agent() {
  h3_agent com.mux.lab-polylayout "$PORT" "$LOG" "$VENV/bin/python" "$ROOT/server/lab/polylayout_server.py" -- \
    MUX_POLYLAYOUT_PORT=$PORT MUX_POLYLAYOUT_MODEL=$MODEL_ID MUX_POLYLAYOUT_CODE="$CODE" MUX_POLYLAYOUT_CKPT="$CKPT" \
    MUX_POLYLAYOUT_RECON_PATH="$MA" PYTORCH_ENABLE_MPS_FALLBACK=1
}

if [ "$MODE" = --setup ]; then
  echo "→ PolyLayout's code at ${CODE_REV%"${CODE_REV#???????}"} ($CODE)"
  mkdir -p "$(dirname "$CODE")"
  [ -d "$CODE/.git" ] || git clone -q --filter=blob:none "$CODE_REPO" "$CODE"
  git -C "$CODE" fetch -q origin "$CODE_REV" 2>/dev/null || true
  git -C "$CODE" checkout -q "$CODE_REV"

  echo "→ venv $VENV (PyTorch for MPS as the measure server's, MapAnything, MoGe's modules, no DeepLSD)"
  PY="$(command -v python3.12 || command -v python3.11)"
  [ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
  lab_pip "$VENV" --upgrade pip
  lab_pip "$VENV" "torch==2.14.1" torchvision pillow-heif matplotlib scipy omegaconf shapely mapbox-earcut plyfile gdown \
    "mapanything @ git+https://github.com/facebookresearch/map-anything@$MAPANYTHING_COMMIT" "$UTILS3D_PIN"
  lab_pip "$VENV" --no-deps "$MOGE_PIN"
  "$VENV/bin/python" -c 'import torch, mapanything, moge.model.modules, shapely, mapbox_earcut, cv2; assert torch.backends.mps.is_available(), "no MPS"; assert hasattr(cv2, "createLineSegmentDetector"); print("  torch", torch.__version__, "cv2", cv2.__version__, "MPS ok")'
  PYTHONPATH="$CODE" "$VENV/bin/python" -c 'import pixloc.pixlib.models.layout_refiner, pixloc.pixlib.models.dinov2, pixloc.pixlib.models.multi_room_optimizer; print("  PolyLayout imports")' 2>&1 | grep -v SyntaxWarning | grep -v 'lambda_ is 0'

  echo "→ weights to the external drive"
  if [ -d "$MA" ] || [ -d "$COLD/map-anything-apache" ]; then
    echo "  MapAnything Apache: already here (the measure server's)"
  else
    h3_fetch "$MAPANYTHING_REPO" "$MAPANYTHING_REV" "$MA" --include config.json model.safetensors README.md
  fi
  if [ -f "$CKPT" ] || [ -f "$COLD/polylayout/polylayout_scannetpp_fine_tuned/checkpoint_best.tar" ]; then
    echo "  PolyLayout: already here"
  else
    drive_online || { echo "✗ the external drive is not connected: every download goes to it"; exit 1; }
    D="$COLD/polylayout"; mkdir -p "$D"
    echo "  PolyLayout's ScanNet++ fine-tuned weights from the authors' Google Drive → $D"
    "$VENV/bin/gdown" -q "$GDRIVE_ID" -O "$D/weights.zip.part" || { echo "✗ Google Drive refused the download (quota?): try later"; exit 1; }
    [ "$(shasum -a 256 "$D/weights.zip.part" | cut -d' ' -f1)" = "$GDRIVE_SHA" ] || { rm -f "$D/weights.zip.part"; echo "✗ the weights are not the pinned file (SHA-256)"; exit 1; }
    (cd "$D" && unzip -q -o weights.zip.part && rm weights.zip.part)
    cp "$CODE/LICENSE" "$D/LICENSE"
    printf '%s\n' "PolyLayout (Gustav Hanning et al., ECCV 2026) weights polylayout_scannetpp_fine_tuned, from the authors' Google Drive" \
      "(id $GDRIVE_ID, zip SHA-256 $GDRIVE_SHA), https://github.com/ghanning/PolyLayout @ $CODE_REV, Apache-2.0. Unchanged." \
      "Trained on ScanNet++ (its own terms of use apply to the data, not to this checkpoint's use). Served by mux's server/lab/polylayout_server.py." > "$D/NOTICE"
  fi
  [ -d "$W" ] && WD="$W" || WD="$COLD/polylayout"
  echo "  polylayout: $(du -sh "$WD" | awk '{print $1}')"
  h3_folders "$MODEL_ID" "$W" "$MA"

  echo "→ tests without the weights"
  MUX_POLYLAYOUT_CODE="$CODE" "$VENV/bin/python" "$ROOT/server/lab/test_polylayout_server.py" 2>&1 | tail -1 | sed 's/^/  /'

  echo "→ launchd agent"
  agent
  lab_mux
  NOTES="PolyLayout (ECCV 2026, ghanning/PolyLayout @ ${CODE_REV%"${CODE_REV#???????}"}, Apache-2.0; ScanNet++ fine-tuned) after MapAnything Apache's metric cameras, on PyTorch MPS: 3-30 photos of a home become Manhattan floor plans in metres with floor and ceiling heights and the cameras' poses. server/lab/polylayout_server.py, com.mux.lab-polylayout, docs/polylayout.md."
  lab_register "$MODEL_ID" "$PORT" lab-polylayout "PolyLayout (Thread Lab rooms)" $((5600 * 1024 * 1024)) "$NOTES"
  echo "✓ lab-polylayout on :$PORT (opt-in). Next: ./deploy/lab-polylayout.sh --test"
  exit 0
fi

if [ "$MODE" = --test ]; then
  OUT="$MUX_HOME/logs/lab-polylayout-test"; mkdir -p "$OUT"
  h3_in "$MODEL_ID" "$W"          # h3_in waits for a folder, not a file
  [ -f "$CKPT" ] || { echo "✗ no checkpoint at $CKPT"; exit 1; }
  n=0; until [ -d "$MA" ]; do n=$((n + 1)); [ $n -lt 360 ] || { echo "✗ MapAnything did not come in"; exit 1; }; sleep 10; done
  V="$OUT/views"
  if [ ! -f "$V/views.json" ]; then
    [ -x "$BLENDER" ] || { echo "✗ no Blender at $BLENDER"; exit 1; }
    echo "→ Thread's pavilion from inside (Blender, Cycles on Metal)"
    "$BLENDER" -b -noaudio --python "$ROOT/server/lab/pavilion_views.py" -- "$V" 48 2>&1 | grep -E '^MUX (extents|truth|gpu)|Error|Traceback' | sed 's/^MUX /  /'
    [ -f "$V/views.json" ] || { echo "✗ the views were not made"; exit 1; }
  fi
  ROOMS=$(node -e 'const v=require(process.argv[1]);console.log(v.rooms.map(r=>r.join(",")).join("/"))' "$V/views.json")
  echo "  rooms: $ROOMS"
  export MUX_POLYLAYOUT_CODE="$CODE" MUX_POLYLAYOUT_CKPT="$CKPT" MUX_POLYLAYOUT_RECON_PATH="$MA" PYTORCH_ENABLE_MPS_FALLBACK=1
  launchctl bootout "gui/$(id -u)/com.mux.lab-polylayout" 2>/dev/null || true
  if [ -z "${SKIP_POSED:-}" ]; then
  for dev in cpu mps; do
    echo "→ PolyLayout alone on the set's own cameras ($dev)"
    MUX_POLYLAYOUT_LAYOUT_DEVICE=$dev /usr/bin/time -l "$VENV/bin/python" "$ROOT/server/lab/polylayout_server.py" --try-posed "$V/views.json" --out "$OUT/posed-$dev" \
      > "$OUT/posed-$dev.log" 2>&1 || { tail -30 "$OUT/posed-$dev.log"; echo "  ✗ PolyLayout on $dev failed"; }
    grep -E '^MUX|maximum resident|Error' "$OUT/posed-$dev.log" | sed 's/^/  /' | cut -c1-300
  done
  fi
  # shellcheck disable=SC2046
  run_job() {   # NAME EXTRA-ARGS…: MapAnything's cameras, then PolyLayout
    name=$1; shift
    echo "→ the whole job ($name)"
    /usr/bin/time -l "$VENV/bin/python" "$ROOT/server/lab/polylayout_server.py" --try "$@" --out "$OUT/$name" > "$OUT/$name.log" 2>&1 \
      || { tail -30 "$OUT/$name.log"; echo "  ✗ $name failed"; }
    grep -E '^MUX|maximum resident|Error' "$OUT/$name.log" | sed 's/^/  /' | cut -c1-300
  }
  LIV=$(node -e 'const v=require(process.argv[1]);console.log(v.rooms[0].map(i=>process.argv[2]+"/view-"+String(i).padStart(2,"0")+".png").join(" "))' "$V/views.json" "$V")
  # shellcheck disable=SC2086
  run_job job $(ls "$V"/view-*.png) --rooms "$ROOMS"
  # shellcheck disable=SC2086
  run_job job-focal $(ls "$V"/view-*.png) --rooms "$ROOMS" --intrinsics-from "$V/views.json"
  printf '%s\n' "$(node -e 'const v=require(process.argv[1]);const c=v.rooms[0].map(i=>v.cameras[i]);console.log(JSON.stringify({rooms:[c.map((_,k)=>k)],cameras:c,truth:[v.truth[0]]}))' "$V/views.json")" > "$OUT/living.json"
  # shellcheck disable=SC2086
  run_job living-focal $LIV --intrinsics-from "$OUT/living.json"
  echo "→ the sizes against the set"
  node -e '
    const fs=require("fs"), v=require(process.argv[1]);
    const line=(f)=>{try{const l=fs.readFileSync(f,"utf8").split("\n").find(x=>x.startsWith("MUX "));return l&&JSON.parse(l.slice(l.indexOf("{")))}catch(e){return null}};
    for (const [name,f] of process.argv.slice(2).map(f=>[f.split("/").pop().replace(".log",""),f])) {
      const r=line(f); if(!r){console.log("  "+name+": no result");continue}
      r.rooms.forEach((room,i)=>{const t=v.truth[i];const got=[room.bbox.width_m,room.bbox.depth_m].sort((a,b)=>b-a),want=[t.width_m,t.depth_m].sort((a,b)=>b-a);
        const pc=(a,b)=>((a-b)/b*100).toFixed(1)+"%";
        console.log(`  ${name} · ${t.name}: ${got[0].toFixed(2)} × ${got[1].toFixed(2)} × ${room.height_m.toFixed(2)} m (set ${want[0].toFixed(2)} × ${want[1].toFixed(2)} × ${t.height_m.toFixed(2)}: ${pc(got[0],want[0])}, ${pc(got[1],want[1])}, ${pc(room.height_m,t.height_m)}) · ${room.polygon.length} corners`)});
      if (r.confidence!==undefined) console.log("  "+name+" confidence "+r.confidence+" · "+r.scale_note);
    }' "$V/views.json" "$OUT/posed-cpu.log" "$OUT/posed-mps.log" "$OUT/job.log" "$OUT/job-focal.log" "$OUT/living-focal.log"
  agent
  echo "→ once through the server (:$PORT), the living room's photos"
  node -e '
    const fs=require("fs"),v=require(process.argv[1]),dir=process.argv[2],port=process.argv[3];
    const photos=v.rooms[0].map(i=>fs.readFileSync(`${dir}/view-${String(i).padStart(2,"0")}.png`).toString("base64"));
    (async()=>{const t=Date.now();
      let r=await fetch(`http://127.0.0.1:${port}/v1/lab/polylayout`,{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({images_b64:photos})});
      let j=await r.json(); if(r.status!==202){console.log("  ✗",r.status,JSON.stringify(j));process.exit(1)}
      for(;;){await new Promise(s=>setTimeout(s,2000));j=await (await fetch(`http://127.0.0.1:${port}/v1/lab/polylayout/${j.id}`)).json();if(!["queued","running"].includes(j.status))break}
      if(j.status!=="succeeded"){console.log("  ✗",JSON.stringify(j.error));process.exit(1)}
      const p=await fetch(`http://127.0.0.1:${port}/v1/lab/polylayout/${j.id}/preview?photo=0`);
      fs.writeFileSync(dir+"/../server-preview-0.png",Buffer.from(await p.arrayBuffer()));
      const room=j.result.rooms[0];console.log(`  server: ${j.status} in ${((Date.now()-t)/1000).toFixed(0)} s · ${room.bbox.width_m} × ${room.bbox.depth_m} × ${room.height_m} m · confidence ${j.result.confidence} · stats ${JSON.stringify(j.result.stats)}`)})()' "$V/views.json" "$V" "$PORT" || true
  for f in "$V/view-00.png" "$OUT/posed-mps/posed-preview-00.png" "$OUT/posed-mps/posed-preview-03.png" "$OUT/job-focal/preview-00.png" "$OUT/job-focal/preview-05.png" \
           "$OUT/job-focal/preview-$(node -e 'console.log(String(require(process.argv[1]).rooms[1][0]).padStart(2,"0"))' "$V/views.json").png"; do
    [ -f "$f" ] || continue
    n=$(basename "$(dirname "$f")")-$(basename "$f" .png)
    sips -s format jpeg -s formatOptions 70 -Z 720 "$f" --out "$OUT/$n.jpg" >/dev/null 2>&1 || continue
    echo "JPG-$n-BEGIN"; base64 < "$OUT/$n.jpg" | fold -w 160; echo "JPG-$n-END"
  done
  for j in job job-focal living-focal; do [ -f "$OUT/$j/layout.json" ] && { echo "JSON-$j-BEGIN"; cat "$OUT/$j/layout.json"; echo; echo "JSON-$j-END"; }; done
  tail -5 "$LOG" | sed 's/^/  server: /'
  exit 0
fi

if [ "$MODE" = --railway ]; then
  lab_railway "$MODEL_ID" lab-polylayout
  exit 0
fi
echo "usage: $0 [--setup | --test | --railway]"; exit 2
