#!/bin/sh
# mux-lane: light
# No cloud fallbacks (owner, 2026-12-27: "Yes remove the cloud fallbacks", after mux's vision route answered three
# requests from a cloud Gemini free tier; the rule is "everything hosted on mux"). On this Mac and on the Railway
# gateway: freeRescue off (free cloud tiers no longer rescue a route whose own models fail), and every route loses
# the candidates that are cloud models (a model on a provider that is not a mux node). Cloud providers are left
# configured; nothing reaches them unless a caller names that model. Prints route names and counts only.
#   ./deploy/no-cloud.sh          apply on both, then show what is left
#   ./deploy/no-cloud.sh --check  only show cloud candidates and the freeRescue setting
set -eu
MUX_HOME="$HOME/.mux"
. "$MUX_HOME/mux.env"
CHECK=; [ "${1:-}" = --check ] && CHECK=1
JS() { node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);$1})"; }
run() { # NAME CALL
  NAME=$1; C=$2
  echo "→ $NAME"
  S=$($C GET /settings); echo "  freeRescue: $(echo "$S" | JS 'console.log(j.freeRescue)')"
  P=$($C GET /providers); M=$($C GET /models); R=$($C GET /routes)
  PLAN=$(printf '%s\n%s\n%s' "$P" "$M" "$R" | node -e "
    let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{
      const [p,m,r]=s.split('\n').map(x=>JSON.parse(x));
      const L=(x,k)=>Array.isArray(x)?x:(x[k]||x.items||[]);
      const prov=Object.fromEntries(L(p,'providers').map(x=>[x.id,x.kind]));
      const models=Object.fromEntries(L(m,'models').map(x=>[x.id,x]));
      const cloud=id=>{const x=models[id];if(!x)return false;if(x.backend==='external')return true;return !!x.provider_id&&prov[x.provider_id]!=='mux';};
      for(const rt of L(r,'routes')){const c=rt.candidates||[];const bad=c.filter(cloud);if(bad.length)console.log(rt.name+'\t'+JSON.stringify(c.filter(x=>!cloud(x)))+'\t'+bad.length);}
    })")
  if [ -z "$PLAN" ]; then echo "  no route lists a cloud model"; else
    echo "$PLAN" | while IFS="$(printf '\t')" read -r rn keep n; do
      echo "  $rn: $n cloud candidate(s)"
      if [ -z "$CHECK" ]; then
        if [ "$keep" = "[]" ]; then echo "    ! only cloud models: left as is, needs a model on mux"; else
          $C PUT "/routes/$rn" "{\"candidates\":$keep}" >/dev/null && echo "    removed"; fi
      fi
    done
  fi
  if [ -z "$CHECK" ]; then $C PATCH /settings '{"freeRescue":false}' >/dev/null && echo "  freeRescue → false"; fi
}
mac() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "http://127.0.0.1:${MUX_PORT:-7070}/api/admin$2"; }
run "this Mac" mac
. "$MUX_HOME/railway.env"
gw() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_GATEWAY_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$MUX_GATEWAY_URL/api/admin$2"; }
run "Railway gateway" gw
echo "✓ done"
