#!/bin/sh
# DR34ML4Y ready on mux (owner, 2026-12-26: "Let's have DR34ML4Y ready"): fetch the built-in adult LoRA sets
#   ltx-adult  DR34ML4Y v3 for LTX-2.3 (video-hq; not LTX-2.5)        docs/video-hq.md
#   wan-adult  DR34ML4Y v2 high/low + WAN General NSFW high/low (video-wan)  docs/video-wan.md
# with the owner's Civitai key (~/.mux/civitai.env, never printed), and say each one's state. LoRA files live under
# ~/.mux/loras; by the drive rule (owner, 2026-12-25: "we download to the external drive always") that folder is moved
# to the external drive once and linked back (one folder, so mux's rename from loras/tmp stays on one disk).
# Nothing here changes who may use them: adult LoRAs stay behind +adult-loras (docs/loras.md), off for every tenant
# unless the owner turns it on. Fictional adults only; the refusals and the burned-in AI label are unchanged.
#   ./deploy/adult-loras.sh            fetch both sets
#   ./deploy/adult-loras.sh --check    only report
set -eu
. "$(dirname "$0")/h3/lib.sh"
h3_setup
CHECK=""; [ "${1:-}" = "--check" ] && CHECK=1

say_loras() {
  api GET /loras | js 'for (const l of j.data.filter(l=>/dr34ml4y|general-nsfw/.test(l.id))) console.log("  "+l.id+": "+l.status+(l.error?" ("+l.error+")":"")+(l.status==="ready"?" · "+l.family+" · adult "+l.adult+" · "+Math.round((l.size||0)/1048576)+" MB":""))' || echo "  (mux did not list its LoRAs)"
}

echo "→ Civitai key"
# a key handed in through the job's env (run_deploy env, masked in the log) is saved once, never printed
if [ -n "${CIVITAI_TOKEN_NEW:-}" ]; then
  printf '%s' "$CIVITAI_TOKEN_NEW" | grep -Eq '^[A-Za-z0-9]{20,80}$' || { echo "  ✗ the key handed in doesn't look like a Civitai key"; exit 1; }
  umask 077; printf 'CIVITAI_TOKEN=%s\n' "$CIVITAI_TOKEN_NEW" > "$MUX_HOME/civitai.env"; chmod 600 "$MUX_HOME/civitai.env"
  ok=$(curl -s -o /dev/null -w '%{http_code}' -H "Authorization: Bearer $CIVITAI_TOKEN_NEW" "https://civitai.com/api/v1/me" || true)
  echo "  saved to $MUX_HOME/civitai.env (600); Civitai answered $ok to it"
  unset CIVITAI_TOKEN_NEW
fi
if grep -qs '^CIVITAI_TOKEN=.' "$MUX_HOME/civitai.env" "$MUX_HOME/mux.env"; then echo "  present (not shown)"
else echo "  ✗ none: put CIVITAI_TOKEN=<your Civitai API key> in $MUX_HOME/civitai.env (chmod 600) and run again"; CHECK=1; fi

echo "→ where LoRA files live"
L="$MUX_HOME/loras"
if [ -L "$L" ]; then echo "  $L → $(readlink "$L")"
elif [ -z "$CHECK" ] && [ -d "$COLD" ]; then
  busy=$(api GET /loras | js 'console.log(j.data.filter(l=>l.status==="fetching").length)' || echo 1)
  if [ "$busy" = 0 ]; then
    mkdir -p "$COLD/loras"
    [ -d "$L" ] && rsync -a "$L/" "$COLD/loras/" && mv "$L" "$L.internal-old"
    ln -s "$COLD/loras" "$L"
    echo "  moved to the drive: $L → $COLD/loras"
    [ -d "$L.internal-old" ] && rm -rf "$L.internal-old"
  else echo "  a LoRA is still downloading: left on the internal disk this time"; fi
else echo "  $L (internal; $( [ -d "$COLD" ] && echo "moved on a run with the key" || echo "the drive is not mounted"))"; fi

if [ -z "$CHECK" ]; then
  for set in ltx-adult wan-adult; do
    echo "→ fetch $set"
    ans=$(curl -s -X POST -H "Authorization: Bearer $MUX_ADMIN_TOKEN" -H "content-type: application/json" -d "{\"set\":\"$set\"}" -w '\n%{http_code}' "$MUX/loras/builtins")
    code=$(printf '%s' "$ans" | tail -1); body=$(printf '%s' "$ans" | sed '$d')
    if [ "$code" = 202 ] || [ "$code" = 200 ]; then printf '%s' "$body" | js 'for (const x of j.data||[]) console.log("  "+x.id+": "+x.status)'
    else echo "  ✗ mux answered $code: $(printf '%s' "$body" | head -c 400)"; fi
  done
  echo "→ waiting for the downloads (up to 40 min)"
  for _ in $(seq 1 240); do
    left=$(api GET /loras | js 'console.log(j.data.filter(l=>/dr34ml4y|general-nsfw/.test(l.id)&&l.status==="fetching").length)' || echo 0)
    [ "$left" = 0 ] && break; sleep 10
  done
fi

echo "→ the adult LoRAs"
say_loras
echo "→ models they need"
api GET /models | js 'for (const m of (j.data||j).filter(m=>/^(ltx-2\.3|wan2\.2|video-hq$)/i.test(m.id)||/ltx-2\.3|wan 2\.2/i.test(m.name||""))) console.log("  "+m.id+": "+(m.status||m.state||"")+(m.enabled===false?" (disabled)":""))' || true
echo "→ who may use them: tenants with +adult-loras (unchanged here)"
api GET /tenants | js 'const t=(j.data||j).filter(t=>(t.routes||[]).includes("+adult-loras")||t.adult_loras);console.log(t.length?t.map(t=>"  "+t.id).join("\n"):"  none")' || echo "  (could not list tenants)"
