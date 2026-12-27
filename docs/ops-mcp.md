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
| `mac_status` | main on the Mac (behind/ahead of origin), free disk (internal, the cold-storage drive), memory (`available`: what the gpu floor reads), the loaded models, the newest running job (`job`) and each lane's job (`lanes`) |
| `list_deploy_scripts` | `deploy/*.sh` on the Mac's main, each with its header comment and its lane (`lane`, `lane_modes`, `min_free_gb`) |
| `run_deploy {script, args?, env?, min_free_gb?}` | `deploy/<script>` as on origin/main, with the args and env, in the background, in its lane (below) |
| `job_status {id?, lines?}` | state (`running`, `succeeded`, `failed`, `cancelled`, `lost`), exit code, last lines of the log |
| `job_log {id, offset?}` | the log in order, 64 kB at a time |
| `list_jobs`, `cancel_job {id}` | recent jobs, each with its `lane` and `tree` (`main` or `worktree`); stop one (its whole process group) |
| `storage_status` | free GB on the internal disk and the drive, every model folder (where, size, last use), moves under way, what the policy would send next |
| `make_room {free_gb, min_idle_h?, dry_run?}` | idle folders to the drive, least recently used first, until `free_gb` would be free above the disk reserve |
| `move_model {model, to: drive\|internal}` | one model's folders out or in, now |

Making room (owner, 2026-12-25, after FastH3 Omni left about 28 GB free and the H3 base needs 71 GB): `make_room
{free_gb: 80}` sends idle folders to the external drive with the cold storage's own rules (`docs/cold-storage.md`):
never a model kept internal (`coldKeepInternal`), pinned, loaded or with a request in flight, nor one used in the last
`min_idle_h` hours (default 1); each copy is checked before the internal one is deleted, at about 400 MB/s. A model
on the drive comes back by itself when a request asks for it. It answers what it queued and whether that is enough
(`short_gb` when it is not); `storage_status` follows the moves.

So the flow is: commit the script, push to main, `run_deploy`, `job_status` until it ends, read the log if it failed,
fix, push, run again. Nothing to paste.

## Lanes: jobs side by side

2026-12-27: about ten sessions share the Mac, and one 40-minute model download held every quick job (a gateway deploy,
a reload, a render) behind it. Jobs now run in lanes, one job per lane, the lanes side by side:

| Lane | For | Runs in |
|---|---|---|
| `download` | network- and disk-bound fetches to the drive (`h3_fetch`, SHA checks, deletes on the drive); nothing built, loaded or restarted | a worktree of its own |
| `gpu` | installs, renders, model tests, builds and restarts of mux or a model server; **the default** for a script that says nothing | the Mac's tree, after `git pull --ff-only` |
| `light` | quick jobs that leave the Mac's tree and servers alone (a Railway deploy, a status, a log) | a worktree of its own |
| `exclusive` | runs alone (a restart of the Mac): starts only with no job running, and nothing starts beside it | the Mac's tree |

A script declares its lane in its header comment, per flag when a mode is lighter than the rest:

```sh
# mux-lane: download
# mux-lane: gpu; --download-only=download, --search=light   (a note in brackets is not read)
# mux-min-free-gb: 40                                        (the gpu floor for this script, if higher)
```

A flag's lane counts only when every flag given has one (the heaviest wins), so `video-magi2.sh --download-only` is a
download and `video-magi2.sh --download-only --railway` stays gpu. One script never runs twice at once, in any lanes.

**Why two places.** launchd's model servers and mux itself run from the Mac's tree (`~/mux`): an install writes plists
that point into it, and a build and restart must land there. So gpu and exclusive jobs run there, one at a time, and
only they pull it: a pull never moves files under a running job. download and light jobs run in a detached worktree of
origin/main (`~/.mux/ops/wt/<job>`) and never touch the Mac's tree; the job removes its worktree when it ends, and a
cancelled or killed job's worktree is swept at the next start. They run the script as it is on origin/main even when
the Mac's tree is behind (or does not fast-forward); `mac_status` says how far behind.

**Memory floor.** A gpu job starts only with at least 16 GB free (macOS's own figure, `memory_gb.available`;
`MUX_OPS_GPU_MIN_FREE_GB` in `~/.mux/mux.env` changes it), or the script's `# mux-min-free-gb`. Below it the job is
refused with the numbers. `min_free_gb` on `run_deploy` replaces the floor for one job (0 skips it, for a script that
frees memory itself, like `--free-memory`).

**A busy lane** answers 409 naming the job in it. Wait for it (`job_status`); don't cancel someone else's job unless
it is plainly stuck. A restart of mux (`deploy/mux-update.sh`, `cold-storage.sh`, …) leaves running jobs alone and picks
them up again.

## The limits

- Only `deploy/*.sh` as tracked on origin/main. A gpu or exclusive job runs after a fast-forward pull of the Mac's
  tree; if it does not fast-forward, nothing runs. No shell: the script gets the args as given.
- One job per lane (above). A job runs in a process group of its own, so it outlives a restart of mux (a deploy script may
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
