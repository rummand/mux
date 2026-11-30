#!/bin/sh
# Bloom-dev: Bloom's own developer agent and its builders, on mux only (bloom-for-business #165, #174; the owner,
# 30 November 2026: "Task mux to do what you need from that repo, mux can do everything itself"). Safe to run again.
#   ./deploy/bloom-dev.sh
# On the Railway gateway (it keeps its own tenants): the tenant `bloom-dev`, apart from Bloom's customer tenant —
#   no bodies logged; routes interactive, agent and code; default agent; local first (the routes decide, Claude only
#   where a route lists it); a hard cap on paid models of 400 kr a day and 6,000 kr a month (DKK_PER_USD, default 6.5,
#   turns them into mux's USD budgets; the Mac's own models cost nothing).
# A key for it (kept if the one in ~/.mux/bloom-dev.key still works through Railway, else a new one): written to
#   ~/.mux/bloom-dev.key (mode 600) for bloom's builder host, and set as BLOOM_DEV_MUX_API_KEY on Railway's
#   bloom-for-business service (which redeploys Bloom). The key is never printed.
# Then one request through Railway with it, and what each route's models cost per 1,000 tokens.
# Reads ~/.mux/railway.env (MUX_GATEWAY_URL, MUX_GATEWAY_ADMIN_TOKEN); the railway CLI must be logged in.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MUX_HOME="$HOME/.mux"
KEY_FILE="$MUX_HOME/bloom-dev.key"
DAY_KR=${BLOOM_DEV_DAY_KR:-400}
MONTH_KR=${BLOOM_DEV_MONTH_KR:-6000}
DKK_PER_USD=${DKK_PER_USD:-6.5}
MUX_PROJECT=a5bf89be-0ec9-4d3d-afcc-40226c2a86f4
BLOOM_PROJECT=cdd86140-22a5-488a-ab80-2b986e0b310b
BLOOM_ENV=3ab0a8a2-0679-4271-80f0-f1b39f9ab99a
BLOOM_SERVICE=8c1e42d4-eef7-4d35-aab5-18214a4c7840
PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
. "$MUX_HOME/railway.env"
GW="${MUX_GATEWAY_URL:-https://mux-production-0b55.up.railway.app}"
gw() { curl -sf -X "$1" -H "Authorization: Bearer $MUX_GATEWAY_ADMIN_TOKEN" -H "content-type: application/json" ${3:+-d "$3"} "$GW/api/admin$2"; }
js() { node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const d=JSON.parse(s);$1})"; }
fail() { echo "✗ $*"; exit 1; }
cd "$ROOT"

DAY_USD=$(node -e "console.log(Math.floor($DAY_KR / $DKK_PER_USD * 100) / 100)")
MONTH_USD=$(node -e "console.log(Math.floor($MONTH_KR / $DKK_PER_USD * 100) / 100)")
TENANT=$(node -e '
  console.log(JSON.stringify({ name: "Bloom dev (Bloom builds Bloom)", description: "Bloom-dev and its builders (bloom-for-business #165, #174). Not the customer tenant.",
    status: "active", log_bodies: false, default_route: "agent", allowed: ["interactive", "agent", "code"], data_border: "any",
    daily_usd_budget: Number(process.argv[1]), monthly_usd_budget: Number(process.argv[2]) }))' "$DAY_USD" "$MONTH_USD")

echo "── the gateway runs a mux with daily budgets?"
gw PUT /tenants/bloom-dev "$TENANT" >/dev/null || fail "saving the tenant bloom-dev on $GW"
HAS_DAILY=$(gw GET /tenants/bloom-dev | js 'console.log(d.daily_usd_budget === undefined ? "no" : "yes")')
if [ "$HAS_DAILY" = no ]; then
  echo "  no: deploying origin/main to Railway's mux first (railway up from a clean worktree)"
  git fetch -q origin main
  WT=$(mktemp -d /tmp/mux-deploy.XXXXXX) && rmdir "$WT"
  git worktree add --detach "$WT" origin/main >/dev/null
  (cd "$WT" && railway up --detach -p "$MUX_PROJECT" -e production -s mux) || { git worktree remove --force "$WT"; fail "railway up of mux"; }
  git worktree remove --force "$WT"
  i=0; until [ "$(gw PUT /tenants/bloom-dev "$TENANT" >/dev/null 2>&1 && gw GET /tenants/bloom-dev | js 'console.log(d.daily_usd_budget === undefined ? "no" : "yes")' 2>/dev/null)" = yes ]; do
    i=$((i + 10)); [ $i -lt 900 ] || fail "the gateway still has no daily budgets after 15 minutes"; sleep 10; done
fi
gw GET /tenants/bloom-dev | js 'console.log("✓ tenant bloom-dev: routes " + d.allowed.join(", ") + "; default " + d.default_route + "; bodies " + (d.log_bodies ? "LOGGED" : "not logged") + "; cap $" + d.daily_usd_budget + " a day, $" + d.monthly_usd_budget + " a month")'
echo "  (= $DAY_KR kr and $MONTH_KR kr at $DKK_PER_USD kr per USD; set DKK_PER_USD to the day's rate and run again to adjust)"

echo "── routes on the gateway"
gw GET /routes | js 'for (const n of ["interactive","agent","code"]) { const r = d.find((x) => x.name === n); console.log("  " + n + ": " + (r ? (r.candidates.join(" → ") || "every chat model (none listed)") : "MISSING")) }'

echo "── the key"
works() { [ -s "$KEY_FILE" ] && [ "$(curl -s -o /dev/null -w '%{http_code}' -H "Authorization: Bearer $(cat "$KEY_FILE")" "$GW/v1/models")" = 200 ]; }
if works; then
  echo "  ~/.mux/bloom-dev.key still works through Railway: kept"
else
  KEYJSON=$(gw POST /tenants/bloom-dev/keys '{"name":"bloom-dev builders"}') || fail "making the key"
  umask 077
  printf %s "$KEYJSON" | js 'process.stdout.write(d.key + "\n")' > "$KEY_FILE"
  chmod 600 "$KEY_FILE"
  KEYJSON=""
  works || fail "the new key does not answer through $GW"
  echo "✓ a new key in ~/.mux/bloom-dev.key (mode 600)"
fi

echo "── BLOOM_DEV_MUX_API_KEY on Railway's bloom-for-business"
LINK=$(mktemp -d /tmp/bloom-link.XXXXXX)
( cd "$LINK" && railway link -p "$BLOOM_PROJECT" -e "$BLOOM_ENV" -s "$BLOOM_SERVICE" >/dev/null \
  && if railway variables --kv -s "$BLOOM_SERVICE" -e "$BLOOM_ENV" 2>/dev/null | grep -qx "BLOOM_DEV_MUX_API_KEY=$(cat "$KEY_FILE")"; then
       echo "  already set to this key"
     else
       railway variables -s "$BLOOM_SERVICE" -e "$BLOOM_ENV" --set "BLOOM_DEV_MUX_API_KEY=$(cat "$KEY_FILE")" >/dev/null && echo "✓ set; Railway redeploys bloom-for-business"
     fi ) || echo "✗ could not set it on Railway (the key stays on this Mac only): set BLOOM_DEV_MUX_API_KEY from ~/.mux/bloom-dev.key by hand"
rm -rf "$LINK"

echo "── one request through Railway as bloom-dev"
curl -s -m 180 -D /tmp/bloom-dev.h -o /tmp/bloom-dev.json -H "Authorization: Bearer $(cat "$KEY_FILE")" -H "content-type: application/json" \
  "$GW/v1/chat/completions" -d '{"model":"agent","max_tokens":12,"messages":[{"role":"user","content":"Reply with OK."}]}' >/dev/null || true
grep -i -E '^HTTP|^x-mux-(model|route)' /tmp/bloom-dev.h | tr -d '\r' | sed 's/^/  /'
rm -f /tmp/bloom-dev.h /tmp/bloom-dev.json

echo "── what bloom-dev's routes cost (USD per 1,000 tokens, input / output)"
gw GET /routes > /tmp/bloom-dev-routes.json
gw GET /models | node -e '
  const fs = require("fs"); const routes = JSON.parse(fs.readFileSync(process.argv[1], "utf8")); let s = ""; process.stdin.on("data", (d) => s += d).on("end", () => {
    const models = JSON.parse(s); const chat = models.filter((m) => m.kind === "chat" && m.enabled);
    for (const n of ["interactive", "agent", "code"]) {
      const r = routes.find((x) => x.name === n); const ids = r && r.candidates.length ? r.candidates : chat.map((m) => m.id);
      console.log("  " + n);
      for (const id of ids) { const m = models.find((x) => x.id === id); if (m) console.log("    " + id.padEnd(44) + " " + (m.cost_in / 1000).toFixed(4) + " / " + (m.cost_out / 1000).toFixed(4) + (m.cost_in || m.cost_out ? "" : "  (free: our machine)")); }
    }
  })' /tmp/bloom-dev-routes.json
rm -f /tmp/bloom-dev-routes.json
echo "✓ bloom-dev ready: key in ~/.mux/bloom-dev.key and BLOOM_DEV_MUX_API_KEY on Railway; base URL $GW"
