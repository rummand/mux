# Shared steps of Thread Lab's deploy scripts (deploy/lab-polylayout.sh, deploy/lab-personalive.sh). Sourced after
# deploy/h3/lib.sh's h3_setup (ROOT, MUX_HOME, M, COLD, api, js). Keys and tokens are never printed. docs/lab.md.

# lab_mux: mux on this Mac knows the kind "lab" (this change built and running); builds and restarts it when not, with
# no request in flight
lab_mux() {
  if api GET /routes | js 'process.exit(j.some(r=>r.name==="lab-portrait"&&r.kind==="lab")?0:1)' 2>/dev/null; then return 0; fi
  echo "→ mux on this Mac has no Lab routes: build and restart it (no request in flight)"
  (cd "$ROOT" && npm ci --no-audit --no-fund >/dev/null 2>&1 && npm run build >/dev/null) || { echo "✗ npm ci / npm run build failed"; exit 1; }
  i=0
  until api GET /system | js 'const n=Object.values(j.inflight||{}).reduce((a,b)=>a+b,0);process.exit(n?1:0)'; do
    i=$((i + 1)); [ $i -lt 300 ] || { echo "  still busy after 5 minutes: restarting anyway"; break; }; sleep 1
  done
  launchctl kickstart -k "gui/$(id -u)/com.mux.server"
  i=0; until api GET /routes >/dev/null 2>&1; do i=$((i + 1)); [ $i -lt 90 ] || { echo "✗ mux did not come back"; exit 1; }; sleep 2; done
  api GET /routes | js 'process.exit(j.some(r=>r.name==="lab-portrait"&&r.kind==="lab")?0:1)' || { echo "✗ mux restarted without the Lab routes"; exit 1; }
  echo "  mux: Lab routes there"
}

# lab_register MODEL PORT ROUTE DISPLAY SIZE_BYTES NOTES: the opt-in model of kind lab and its route (this model alone)
lab_register() {
  model=$1 port=$2 route=$3 display=$4 bytes=$5 notes=$6
  body=$(node -e 'const [id,port,disp,bytes,notes]=process.argv.slice(1);console.log(JSON.stringify({id,display_name:disp,kind:"lab",backend:"external",base_url:"http://127.0.0.1:"+port+"/v1",upstream_model:id,size_bytes:Number(bytes),caps:{quality:5,speed:2,optIn:true},notes}))' "$model" "$port" "$display" "$bytes" "$notes")
  api POST /models "$body" >/dev/null 2>&1 || api PATCH "/models/$model" "$body" >/dev/null
  api PUT "/routes/$route" "{\"kind\":\"lab\",\"strategy\":\"priority\",\"candidates\":[\"$model\"]}" >/dev/null
  api GET /routes | js 'const r=j.find(r=>r.name==="'"$route"'");if(!r||r.candidates.join()!=="'"$model"'")throw new Error("route '"$route"' is not '"$model"' alone");console.log("  route '"$route"' → '"$model"' (opt-in, no fallback)")'
}

# lab_railway MODEL ROUTE: Railway's route → mac-studio/MODEL, this Mac's gateway-railway may use the model, and each
# tenant in LAB_TENANTS (default thread) gets +ROUTE. Needs Railway's mux deployed with the Lab routes (the owner's go).
lab_railway() {
  model=$1 route=$2
  # shellcheck disable=SC1091
  . "$MUX_HOME/railway.env"
  GW="${MUX_GATEWAY_URL:-https://mux-production-0b55.up.railway.app}"
  gw() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_GATEWAY_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$GW/api/admin$2"; }
  gw GET /routes | js 'process.exit(j.some(r=>r.name==="'"$route"'"&&r.kind==="lab")?0:1)' || { echo "✗ Railway's mux has no route $route: deploy main there first (the owner's go)"; exit 1; }
  T=$(api GET /tenants | js 'const t=j.find(t=>t.id==="gateway-railway");if(!t)throw new Error("no tenant gateway-railway here");if(!t.allowed.includes("+'"$model"'"))console.log(JSON.stringify({allowed:[...t.allowed,"+'"$model"'"]}))')
  if [ -n "$T" ]; then api PUT /tenants/gateway-railway "$T" >/dev/null; echo "  this Mac: gateway-railway may use $model"; fi
  i=0; until gw GET /models | js 'process.exit(j.some(m=>m.id==="mac-studio/'"$model"'"&&m.enabled&&m.caps&&m.caps.optIn===true)?0:1)' 2>/dev/null; do i=$((i + 5)); [ $i -lt 180 ] || { echo "✗ the gateway has not synced mac-studio/$model yet: run again in a minute"; exit 1; }; sleep 5; done
  gw PUT "/routes/$route" "{\"kind\":\"lab\",\"strategy\":\"priority\",\"candidates\":[\"mac-studio/$model\"]}" >/dev/null
  for tenant in ${LAB_TENANTS:-thread}; do
    T=$(gw GET /tenants | js 'const t=j.find(t=>t.id==="'"$tenant"'");if(!t){console.error("  (no tenant '"$tenant"' on Railway)");return}if(!t.allowed.includes("+'"$route"'"))console.log(JSON.stringify({allowed:[...t.allowed,"+'"$route"'"]}))')
    if [ -n "$T" ]; then gw PUT "/tenants/$tenant" "$T" >/dev/null; fi
    echo "  Railway: $tenant may use $route"
  done
}

# lab_pip VENV ARGS…: pip with its cache on the external drive (downloads go to the drive)
lab_pip() {
  v=$1; shift
  PIP_CACHE_DIR="$COLD/pip-cache" "$v/bin/pip" install -q --disable-pip-version-check "$@"
}

# lab_url_fetch URL SHA256 DIR NAME: one file into DIR on the external drive (DIR's cold twin), checked by SHA-256
lab_url_fetch() {
  url=$1 sum=$2 dir=$3 name=$4
  if [ -f "$dir/$name" ]; then dest="$dir"; else drive_online || { echo "✗ the external drive is not connected"; exit 1; }; dest="$COLD/$(basename "$dir")"; fi
  mkdir -p "$dest"
  [ -f "$dest/$name" ] && [ "$(shasum -a 256 "$dest/$name" | cut -d' ' -f1)" = "$sum" ] && return 0
  curl -sfL -o "$dest/$name.part" "$url" || { echo "✗ could not download $name"; exit 1; }
  [ "$(shasum -a 256 "$dest/$name.part" | cut -d' ' -f1)" = "$sum" ] || { rm -f "$dest/$name.part"; echo "✗ $name is not the pinned file (SHA-256)"; exit 1; }
  mv "$dest/$name.part" "$dest/$name"
}
