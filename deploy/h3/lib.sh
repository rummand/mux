# Shared steps of the H3 deploy scripts (deploy/video-h3.sh, video-h3-base.sh, video-h3-v3.sh). Sourced, not run.
# Keys and tokens are never printed.

h3_setup() {
  ROOT="$(cd "$(dirname "$0")/.." && pwd)"
  MUX_HOME="$HOME/.mux"
  AGENTS="$HOME/Library/LaunchAgents"
  M="$MUX_HOME/models"
  DRIVE="${MUX_COLD_DRIVE:-/Volumes/PortableSSD}"
  COLD="$DRIVE/mux-cold"
  [ "$(uname -s)" = Darwin ] && [ "$(uname -m)" = arm64 ] || { echo "Run this on the Mac (Apple Silicon)."; exit 2; }
  command -v ffmpeg >/dev/null || { echo "ffmpeg is needed (brew install ffmpeg)"; exit 1; }
  command -v hf >/dev/null || { echo "the Hub CLI is needed (brew install huggingface-cli)"; exit 1; }
  # shellcheck disable=SC1091
  . "$MUX_HOME/mux.env"
  MUX="http://127.0.0.1:${MUX_PORT:-7070}/api/admin"
  mkdir -p "$MUX_HOME/logs" "$M" "$MUX_HOME/src" "$AGENTS"
}
api() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$MUX$2"; }
js() { node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);$1})"; }
free_gb() { df -g "$1" | awk 'NR == 2 { print $4 }'; }
drive_online() { [ -d "$COLD" ] && [ "$(stat -f %d "$DRIVE")" != "$(stat -f %d /)" ]; }

# h3_room GB: make the internal disk have GB free, with cold storage: first its own look (POST /storage/tick), then
# the folders its plan would send out now (idle ones), one at a time, waiting for each. Says what it does. Never sends
# out a model used in the last day: if that is not enough it stops and says what is on the disk.
h3_room() {
  need=$1
  have=$(free_gb "$M")
  [ "$have" -lt "$need" ] || { echo "  internal disk: $have GB free, $need GB needed"; return 0; }
  echo "  internal disk: $have GB free, $need GB needed: asking cold storage for room"
  drive_online || { echo "✗ the cold storage drive ($DRIVE) is not connected"; return 1; }
  api POST /storage/tick >/dev/null || true
  for _ in $(seq 1 40); do
    have=$(free_gb "$M")
    [ "$have" -lt "$need" ] || { echo "  internal disk: $have GB free"; return 0; }
    moving=$(api GET /storage | js 'console.log(j.moving.filter(m=>m.dir==="out").length)')
    if [ "$moving" = 0 ]; then
      next=$(api GET /storage | js 'const p=j.plan.out[0];if(p){const f=j.folders.find(f=>f.path===p.path);console.log((f&&f.models[0]||"")+"\t"+p.path.split("/").pop()+"\t"+p.gb.toFixed(0)+"\t"+p.why)}')
      [ -n "$next" ] || break
      id=$(printf '%s' "$next" | cut -f1)
      echo "  → sending out $(printf '%s' "$next" | cut -f2) ($(printf '%s' "$next" | cut -f3) GB, $(printf '%s' "$next" | cut -f4)) for $id"
      api POST "/storage/models/$id/out" '{}' >/dev/null || { echo "  (cold storage refused $id)"; break; }
    fi
    sleep 15
  done
  have=$(free_gb "$M")
  [ "$have" -lt "$need" ] || return 0
  echo "✗ only $have GB free on the internal disk and nothing idle left to send out. Biggest folders now:"
  api GET /storage | js 'for (const f of j.folders.filter(f=>f.state==="internal").sort((a,b)=>b.bytes-a.bytes).slice(0,8)) console.log("    "+(f.bytes/1024**3).toFixed(0)+" GB  "+f.path.split("/").pop()+"  ("+f.models.join(", ")+")")'
  echo "  Send one out with: curl -X POST -H \"Authorization: Bearer \$MUX_ADMIN_TOKEN\" http://127.0.0.1:7070/api/admin/storage/models/<model>/out"
  return 1
}

# h3_hf_fetch REPO REV DIR [hf download args…]: the pinned revision into DIR (resumes; files already there are kept)
# h3_fetch REPO REV DIR [hf args…]: owner, 2026-12-25: "we download to the external drive always". A model's folder
# DIR (on the internal disk, where its server reads it) is downloaded to the drive's cold folder of the same name
# instead; mux then knows it as "external" (h3_folders) and copies it in on its first request (or h3_in). A DIR that is
# already on the internal disk (an earlier, unfinished download) is finished in place. Sets FETCHED to where it went.
h3_fetch() {
  repo=$1 rev=$2 dir=$3; shift 3
  if [ -d "$dir" ] && ! ls "$dir"/.mux-sha-ok-* >/dev/null 2>&1 && [ ! -e "$COLD/$(basename "$dir")" ] && drive_online; then
    # an unfinished download on the internal disk (from before the rule): moved to the drive and finished there
    echo "  moving an unfinished download to the external drive: $dir ($(du -sh "$dir" | awk '{print $1}'))"
    mv "$dir" "$COLD/$(basename "$dir")"
  fi
  if [ -d "$dir" ]; then
    FETCHED="$dir"; echo "  already on the internal disk, finished in place: $dir"
  else
    drive_online || { echo "✗ the external drive ($DRIVE) is not connected: every download goes to it"; exit 1; }
    FETCHED="$COLD/$(basename "$dir")"
    echo "  downloading to the external drive: $FETCHED ($(free_gb "$DRIVE") GB free there)"
  fi
  hf download "$repo" --revision "$rev" --local-dir "$FETCHED" "$@" >/dev/null
}

# h3_in MODEL DIR: bring a model's folders in from the drive (for a test) and wait until DIR is on the internal disk
h3_in() {
  [ -d "$2" ] && return 0
  echo "  bringing $1 in from the external drive for the test"
  api POST "/storage/models/$1/in" '{}' >/dev/null || { echo "✗ cold storage refused to bring $1 in"; exit 1; }
  n=0; until [ -d "$2" ]; do n=$((n + 1)); [ $n -lt 360 ] || { echo "✗ $1 did not come in within an hour"; exit 1; }; sleep 10; done
  echo "  in: $2"
}

h3_hf_fetch() {
  repo=$1 rev=$2 dir=$3; shift 3
  hf download "$repo" --revision "$rev" --local-dir "$dir" "$@" >/dev/null
}

# h3_sha_check DIR SUMS_FILE: every "sha256  path" line checked once (a stamp in DIR remembers a passed check)
h3_sha_check() {
  dir=$1 sums=$2
  stamp="$dir/.mux-sha-ok-$(shasum -a 256 "$sums" | cut -c1-16)"
  [ -f "$stamp" ] && { echo "  SHA-256 checked before ($(basename "$stamp"))"; return 0; }
  echo "  checking SHA-256 of every file (minutes for tens of GB)"
  (cd "$dir" && shasum -a 256 -c "$sums" --quiet) || { echo "✗ a file does not match its SHA-256: delete it and run again"; return 1; }
  touch "$stamp"
  echo "  ✓ every file matches"
}

# h3_folders MODEL PATH…: tell cold storage which folders hold MODEL (it moves them whole, shared ones only when no
# model that needs them is wanted). The add-on folders deploy/must-haves.sh and nice-to-haves.sh registered for MODEL
# ($MUX_HOME/folders-extra/MODEL, one path a line) are kept in the list, so a model's own deploy does not drop them.
h3_folders() {
  model=$1; shift
  if [ -f "$MUX_HOME/folders-extra/$model" ]; then
    while IFS= read -r x; do
      case "$x" in ''|'#'*) continue ;; esac
      case " $* " in *" $x "*) ;; *) set -- "$@" "$x" ;; esac
    done < "$MUX_HOME/folders-extra/$model"
  fi
  paths=""; for p in "$@"; do paths="$paths${paths:+,}\"$p\""; done
  api PUT /storage/folders "{\"model\":\"$model\",\"paths\":[$paths]}" >/dev/null && echo "  cold storage: $model is $(for p in "$@"; do printf '%s ' "$(basename "$p")"; done)"
}

# h3_agent LABEL PORT LOG PROGRAM… -- KEY=VALUE…: write the launchd agent, (re)load it, wait for /health
h3_agent() {
  label=$1 port=$2 log=$3; shift 3
  args=""; while [ $# -gt 0 ] && [ "$1" != -- ]; do args="$args<string>$1</string>"; shift; done
  [ "${1:-}" = -- ] && shift
  envs=""; for kv in "$@"; do envs="$envs    <key>${kv%%=*}</key><string>${kv#*=}</string>
"; done
  cat > "$AGENTS/$label.plist" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$label</string>
  <key>ProgramArguments</key><array>$args</array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>ProcessType</key><string>Interactive</string>
  <key>WorkingDirectory</key><string>$MUX_HOME</string>
  <key>StandardOutPath</key><string>$log</string>
  <key>StandardErrorPath</key><string>$log</string>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
    <key>HF_HUB_OFFLINE</key><string>1</string>
$envs  </dict>
</dict></plist>
PL
  launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
  sleep 1
  launchctl bootstrap "gui/$(id -u)" "$AGENTS/$label.plist" 2>/dev/null || { sleep 3; launchctl bootstrap "gui/$(id -u)" "$AGENTS/$label.plist"; }
  for _ in $(seq 1 30); do curl -sf -o /dev/null "http://127.0.0.1:$port/health" && break; sleep 1; done
  curl -sf -o /dev/null "http://127.0.0.1:$port/health" || { echo "✗ $label is not up: see $log"; exit 1; }
  echo "  $label on :$port"
}

# h3_register MODEL PORT ROUTE DISPLAY SIZE_BYTES NOTES DESCRIPTION: the opt-in model and its route (this model only:
# no fallback, so a busy H3 never turns into another model's error)
h3_register() {
  model=$1 port=$2 route=$3 display=$4 bytes=$5 notes=$6 desc=$7
  body=$(node -e 'const [id,port,disp,bytes,notes]=process.argv.slice(1);console.log(JSON.stringify({id,display_name:disp,kind:"video",backend:"external",base_url:"http://127.0.0.1:"+port+"/v1",upstream_model:id,size_bytes:Number(bytes),caps:{quality:8,speed:2,optIn:true},notes}))' "$model" "$port" "$display" "$bytes" "$notes")
  api POST /models "$body" >/dev/null 2>&1 || api PATCH "/models/$model" "$body" >/dev/null
  api PUT "/routes/$route" "$(node -e 'console.log(JSON.stringify({kind:"video",strategy:"priority",candidates:[process.argv[1]],description:process.argv[2]}))' "$model" "$desc")" >/dev/null
  api GET /routes | js 'const r=j.find(r=>r.name==="'"$route"'");if(!r||r.candidates.length!==1||r.candidates[0]!=="'"$model"'")throw new Error("route '"$route"' is not '"$model"' alone");'
  api GET /models | js 'const m=j.find(m=>m.id==="'"$model"'");if(!m||!m.caps||m.caps.optIn!==true)throw new Error("'"$model"' is not opt-in here");console.log("  "+m.id+": opt-in, route '"$route"' (no fallback)")'
}

# h3_railway MODEL ROUTE DESCRIPTION: Railway's route → mac-studio/MODEL (no fallback), this Mac's gateway-railway
# may use the opt-in model, and each tenant in H3_TENANTS (default: thread) gets +ROUTE
h3_railway() {
  model=$1 route=$2 desc=$3
  # shellcheck disable=SC1091
  . "$MUX_HOME/railway.env"
  GW="${MUX_GATEWAY_URL:-https://mux-production-0b55.up.railway.app}"
  gw() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_GATEWAY_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$GW/api/admin$2"; }
  curl -sf "$GW/health" | js 'process.exit((j.features||[]).includes("opt-in")?0:1)' || { echo "✗ Railway's mux has no opt-in models: deploy main there first"; exit 1; }
  T=$(api GET /tenants | js 'const t=j.find(t=>t.id==="gateway-railway");if(!t)throw new Error("no tenant gateway-railway here");if(!t.allowed.includes("+'"$model"'"))console.log(JSON.stringify({allowed:[...t.allowed,"+'"$model"'"]}))')
  if [ -n "$T" ]; then api PUT /tenants/gateway-railway "$T" >/dev/null; echo "  this Mac: gateway-railway may use $model"; fi
  i=0; until gw GET /models | js 'process.exit(j.some(m=>m.id==="mac-studio/'"$model"'"&&m.enabled&&m.caps&&m.caps.optIn===true)?0:1)' 2>/dev/null; do i=$((i + 5)); [ $i -lt 180 ] || { echo "✗ the gateway has not synced mac-studio/$model (with optIn) yet: run again in a minute"; exit 1; }; sleep 5; done
  gw PUT "/routes/$route" "$(node -e 'console.log(JSON.stringify({kind:"video",strategy:"priority",candidates:["mac-studio/"+process.argv[1]],description:process.argv[2]}))' "$model" "$desc")" >/dev/null
  for tenant in ${H3_TENANTS:-thread}; do
    T=$(gw GET /tenants | js 'const t=j.find(t=>t.id==="'"$tenant"'");if(!t){console.error("  (no tenant '"$tenant"' on Railway: skipped)");return}if(!t.allowed.includes("+'"$route"'"))console.log(JSON.stringify({allowed:[...t.allowed,"+'"$route"'"]}))')
    if [ -n "$T" ]; then gw PUT "/tenants/$tenant" "$T" >/dev/null; fi
    echo "  Railway: $tenant may use $route"
  done
  echo "  ✓ Railway mux: route $route → mac-studio/$model. Other tenants: H3_TENANTS='thread <tenant>' $0 --railway"
}

# h3_reference: one FLUX.2 klein picture of a made-up woman in training clothes (mux's image server, :8312)
h3_reference() {
  REF="$MUX_HOME/logs/h3-reference.png"
  [ -f "$REF" ] && return 0
  echo "→ a reference picture from mux's image server (FLUX.2 klein, :8312)"
  curl -sf -H "content-type: application/json" \
    -d '{"model":"flux2-klein-4b-q4","prompt":"A full-body photo of a fit woman in her thirties with a dark ponytail, wearing a grey t-shirt, black leggings and white trainers, holding a 12 kg kettlebell at her chest, standing in a bright gym with a plain wall, natural light","size":"768x1024","seed":11}' \
    "http://127.0.0.1:8312/v1/images/generations" | node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>require("fs").writeFileSync(process.argv[1],Buffer.from(JSON.parse(s).data[0].b64_json,"base64")))' "$REF"
  [ -s "$REF" ] || { echo "✗ no reference picture"; exit 1; }
}

# H3's own prompt format (MiniMax's reference prompt guide; the Singularity V3 and base cards): a goblet squat, the
# comparison prompt for every H3 route (docs/video-h3.md)
H3_SQUAT_PROMPT='subject_definitions:
<Subject 1> is the woman in <Picture 1>, with a dark ponytail, a grey t-shirt, black leggings and white trainers, holding a kettlebell at her chest.

summary:
[reference generation] In a bright gym, <Subject 1> does two slow goblet squats facing the camera, with no spoken dialogue.

retention_analysis:
<Subject 1> (appears in [Shot 1]): fully_preserved - her face, ponytail, grey t-shirt, black leggings, white trainers and kettlebell from <Picture 1> are retained.

detailed_description:
The target video uses a realistic, naturally lit fitness-video style with a static camera.
[Shot 1] A static full-body shot frames <Subject 1> in the middle of a bright gym with a plain wall. Holding the kettlebell at her chest with both hands, she sits down slowly between her feet, knees tracking over her toes and back straight, pauses at the bottom, and stands back up; then she does it once more at the same calm pace.

overall_soundscape:
A quiet gym room tone, her calm breathing and soft footsteps on a rubber floor.

non_diegetic_music:
No background music.'

# h3_clip PORT ROUTE SIZE SECONDS NAME [EXTRA_JSON]: one test clip from the reference, straight from the server; prints
# the time, peak memory and what came out
h3_clip() {
  port=$1 route=$2 size=$3 secs=$4 name=$5 extra=${6:-"{}"}
  out="$MUX_HOME/logs/$name.mp4"
  body="$MUX_HOME/logs/$name.json"
  rm -f "$out"
  node -e 'const fs=require("fs");const [ref,b,route,size,secs,prompt,extra]=process.argv.slice(1);fs.writeFileSync(b,JSON.stringify({model:route,prompt,seconds:Number(secs),size,seed:7,reference_images_b64:[fs.readFileSync(ref).toString("base64")],...JSON.parse(extra)}))' \
    "$REF" "$body" "$route" "$size" "$secs" "$H3_SQUAT_PROMPT" "$extra"
  id=$(curl -sf -H "content-type: application/json" --data-binary "@$body" "http://127.0.0.1:$port/v1/videos/generations" | js 'console.log(j.id)')
  rm -f "$body"
  t0=$(date +%s)
  while :; do
    S=$(curl -sf "http://127.0.0.1:$port/v1/videos/$id" | js 'console.log(j.status+" "+Math.round(j.progress*100)+"%"+(j.error?" "+j.error.message:"")+(j.stats?" — "+Object.entries(j.stats).map(([k,v])=>k+" "+v).join(", "):""))')
    case "$S" in
      succeeded*) echo "  $name: $S"; break ;;
      failed*|cancelled*) echo "✗ $name: $S"; return 1 ;;
    esac
    [ $(( $(date +%s) - t0 )) -lt 14400 ] || { echo "✗ $name: not done after 4 hours ($S)"; return 1; }
    printf '  %s: %s, %s s\n' "$name" "$S" "$(( $(date +%s) - t0 ))"
    sleep 30
  done
  curl -sf -o "$out" "http://127.0.0.1:$port/v1/videos/$id/content"
  echo "  wrote $out ($(ffprobe -v error -select_streams v:0 -show_entries stream=width,height -of csv=p=0 "$out" | tr , x)) in $(( $(date +%s) - t0 )) s"
}
