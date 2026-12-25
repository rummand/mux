# The operations MCP: a coding session deploys on the Mac itself

Owner, 2026-12-25: *"Make the mcp so a coding session can do this"*, about a session that pushed three deploy scripts
(the H3 versions) to main and then asked the owner to paste them on the Mac.

Code: `server/src/ops.ts` (the jobs, the keys, the masking), `server/src/api/mcp.ts` (the MCP server). Tests:
`server/test/ops-mcp.test.ts`.

## What a session can do

`https://mux-production-0b55.up.railway.app/mcp` (or the Mac's own `/mcp` on the tailnet), MCP over Streamable HTTP,
no sessions, with an operations key in `Authorization: Bearer mux-ops-…`. Its tools:

| Tool | What |
|---|---|
| `mac_status` | main on the Mac (behind/ahead of origin), free disk (internal, the cold-storage drive), memory, the loaded models, the running job |
| `list_deploy_scripts` | `deploy/*.sh` on the Mac's main, each with its header comment |
| `run_deploy {script, args?, env?}` | `git pull --ff-only origin main` on the Mac, then `deploy/<script>` with the args and env, in the background |
| `job_status {id?, lines?}` | state (`running`, `succeeded`, `failed`, `cancelled`, `lost`), exit code, last lines of the log |
| `job_log {id, offset?}` | the log in order, 64 kB at a time |
| `list_jobs`, `cancel_job {id}` | recent jobs; stop one (its whole process group) |

So the flow is: commit the script, push to main, `run_deploy`, `job_status` until it ends, read the log if it failed,
fix, push, run again. Nothing to paste.

## The limits

- Only `deploy/*.sh` as tracked on main, after a fast-forward pull. If main does not fast-forward on the Mac, nothing
  runs. No shell: the script gets the args as given.
- One job at a time. A job runs in a process group of its own, so it outlives a restart of mux (a deploy script may
  restart mux); its exit code is written beside its log in `~/.mux/ops/`.
- The env may not set `PATH`, `HOME`, `MUX_*`, `GIT_*`, `DYLD_*`, `LD_*`, `NODE_OPTIONS` and the like.
- Every value in `~/.mux/*.env` and `*.key`, mux's admin token, the providers' keys, and anything shaped like a
  `mux-sk-`, `mux-ops-`, `hf_`, `sk-` or GitHub token is replaced by `[secret]` before the log leaves the Mac.
- Each start, cancel and end is an event on the dashboard (source `ops`), with the key that did it.

**Who holds an operations key can run on the Mac whatever is pushed to main.** That is what the owner asked for, and
it is why it is a key of its own (`mux-ops-…`): a tenant's key (`mux-sk-…`) never opens it. Give one only to a session
you would let do that; it expires (30 days by default); revoke it when the work is done.

## Keys (the owner)

On the gateway (where sessions connect):

```sh
. ~/.mux/railway.env
curl -s -X POST -H "Authorization: Bearer $MUX_GATEWAY_ADMIN_TOKEN" -H 'content-type: application/json' \
  -d '{"name":"thread session","expiresInDays":30}' "$MUX_GATEWAY_URL/api/admin/ops/keys"    # the key, shown once
curl -s -H "Authorization: Bearer $MUX_GATEWAY_ADMIN_TOKEN" "$MUX_GATEWAY_URL/api/admin/ops/keys"   # list
curl -s -X DELETE -H "Authorization: Bearer $MUX_GATEWAY_ADMIN_TOKEN" "$MUX_GATEWAY_URL/api/admin/ops/keys/<id>"
```

## In a session

Claude Code, in the repository's `.mcp.json` (the key itself stays in the session's environment, `MUX_OPS_KEY`):

```json
{ "mcpServers": { "mux-ops": { "type": "http", "url": "https://mux-production-0b55.up.railway.app/mcp",
  "headers": { "Authorization": "Bearer ${MUX_OPS_KEY}" } } } }
```

or once: `claude mcp add --transport http mux-ops https://mux-production-0b55.up.railway.app/mcp --header "Authorization: Bearer $MUX_OPS_KEY"`.
