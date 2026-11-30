# Operating an agent fleet on one Mac: git, observability, cost, approvals, security

Companion to `sandboxes-macos.md` (where agents run) and `protocols-acp-mcp.md` (how mux drives them). Written
2026-11-17 (checked 2026-11-30). **UNVERIFIED** marks claims not confirmed from a primary source.

## 1. Git workflow for parallel agents

### Worktrees vs clones vs container branches

| Approach | What it is | Pros | Cons | Who uses it |
|---|---|---|---|---|
| **git worktree per agent** | `git worktree add <dir> -b agent/<id>`: a separate checkout that shares one `.git` | Instant, saves disk, all branches visible to the host at once | Shared `.git`: hooks, config and `index.lock` collisions. The worktree's `.git` is a *file* pointing at `<main>/.git/worktrees/<id>`, which breaks inside a VM unless that path is mounted. One branch can't be checked out twice. Gitignored files (`.env`) are missing | Claude Code `--worktree` (under `.claude/worktrees/<name>/`, branch `worktree-<name>`), Claude Squad, Superset, Orca, Crystal, Vibe Kanban, Agent of Empires, Gas Town |
| **full clone per agent** (`git clone --reference <main> --dissociate`, or `--shared`) | An independent repo | Fully self-contained, mounts cleanly into a container or VM. An agent can't touch other agents' refs | More disk (small with `--reference`), and fetch/push go through a remote or the host repo | container-use (keeps its own repo copy per environment) |
| **container + branch** (container-use) | A Dagger container plus a dedicated git branch per "environment" | Files *and* processes isolated. `cu diff/log/merge/apply` verbs | Experimental, Docker-family runtime | dagger/container-use |

**Recommendation for mux:** a **clone per agent** (with `--reference` to the owner's checkout) for agents in VMs
(Tier B). A **worktree per agent** for agents in Seatbelt on the host (Tier A). Either way, **mux owns the branch name
(`fleet/<task-id>`), and mux does the push and the merge.** Codex already keeps `.git` read-only in workspace-write
mode, so the host commits on the agent's behalf. Copy that model for every agent: the agent edits files, and the
supervisor commits, pushes and opens the PR.

Claude Code details worth copying (code.claude.com/docs/en/worktrees, fetched 2026-11-17):
- `.worktreeinclude` (gitignore syntax) copies gitignored files such as `.env` into new worktrees. For a fleet, copy
  *placeholders*, never real secrets (see §5).
- Isolation checks: while a session is in a worktree, Claude Code blocks edits to the main checkout, commands whose cwd
  is the main checkout, `git -C`/`GIT_DIR` redirects into it, and command shapes it can't parse. It does **not** track
  `cp` or shell redirects into the main checkout. That gap is why the OS sandbox still matters.
- Worktrees made for subagents and background sessions are locked (`git worktree lock`) and swept after
  `cleanupPeriodDays`. Kept work survives.
- `worktree.baseRef: "fresh"` (from `origin/HEAD`) or `"head"`. `claude --worktree "#1234"` starts from a PR head.
- `WorktreeCreate`/`WorktreeRemove` hooks replace the git logic entirely. mux can use them to place worktrees and
  attach a container.

### Merging: diff review, queues, conflicts

- **Review first.** Every good tool puts a diff view in front of the human before merge. Superset and Orca have diff
  panes per worktree. Agent of Empires has "a diff viewer". container-use has `container-use diff <env>`. Vibe Kanban
  shows a conflict indicator and Rebase/Merge/PR actions per workspace (its "Merge" pulls *target into* the working
  branch). mux's dashboard should show, per task: the diff against base, test results, the agent's own summary, and
  the cost.
- **Merge queue.** When many agents finish against the same `main`, merge through a queue that tests the *combined*
  result. Gas Town's "Refinery" is "a Bors-style merge queue": it batches merge requests, runs verification gates on
  the merged stack, merges the batch if green, and if red bisects to isolate the failing MR. "Polecats never push
  directly to main" (steveyegge/gastown README @ 2026-11-12). GitHub's merge queue does the same server-side for
  protected branches. For mux, whose `main` "moves by fast-forward only": a local queue that rebases each agent branch
  onto the current `main`, runs `npm test`, then `git merge --ff-only`. On failure, return the task to the agent with
  the log.
- **Conflicts.** Avoid them by scoping tasks to disjoint files (Gas Town and Vibe Kanban both have planners that split
  work). Superset's README is explicit: worktrees "separate working files; they do not sandbox processes or prevent
  merge conflicts". On conflict, either (a) send the conflicted rebase back to the *same* agent session ("rebase onto
  main and resolve", which keeps its context), or (b) mark the task for a human. Never auto-resolve with `-X ours/theirs`.
- **Ports and dev servers.** Superset detects ports per workspace, and Superset and Orca give each worktree its own
  preview. In containers each VM has its own IP, so there are no port clashes.

## 2. Observability: tracing agent runs

### What the agents emit

- **Claude Code** (code.claude.com/docs/en/monitoring-usage, 2026-11-17): `CLAUDE_CODE_ENABLE_TELEMETRY=1`, with
  `OTEL_METRICS_EXPORTER` / `OTEL_LOGS_EXPORTER` / `OTEL_TRACES_EXPORTER` = `otlp`, and `OTEL_EXPORTER_OTLP_ENDPOINT`
  plus `_PROTOCOL` (grpc, http/json, http/protobuf).
  - Metrics: `claude_code.cost.usage` (USD), `claude_code.token.usage` (`type`: input/output/cacheRead/cacheCreation),
    `session.count`, `lines_of_code.count`, `commit.count`, `pull_request.count`, `code_edit_tool.decision`,
    `active_time.total`.
  - Events: `user_prompt`, `api_request` (with `cost_usd`, tokens, `duration_ms`), `api_error`, `tool_result`,
    `tool_decision` (accept/reject and source).
  - **Traces are beta:** `CLAUDE_CODE_ENHANCED_TELEMETRY_BETA=1`. Spans: `claude_code.interaction`, `.llm_request`,
    `.tool`, `.tool.blocked_on_user`, `.tool.execution`.
  - `TRACEPARENT` is passed to Bash subprocesses. `CLAUDE_CODE_PROPAGATE_TRACEPARENT=1` sends `traceparent` to a custom
    `ANTHROPIC_BASE_URL`, i.e. **to mux**, so mux's request records can join Claude Code's trace.
  - Content is redacted by default (`OTEL_LOG_USER_PROMPTS`, `OTEL_LOG_TOOL_DETAILS`, `OTEL_LOG_TOOL_CONTENT`,
    `OTEL_LOG_RAW_API_BODIES` are all off).
  - Tag each agent with `OTEL_RESOURCE_ATTRIBUTES=fleet.agent=agent-03,fleet.task=42`.
- **Codex** (`codex-rs/otel/README.md` @ 59ac39a): an `[otel]` table, e.g.
  `exporter = { otlp-http = { endpoint = "…/v1/logs", protocol = "json" } }`. The default is `none`. Opt-ins:
  `log_user_prompt`, `log_agent_responses` (events `codex.agent_response`, capped at 64 KiB, carrying
  `parent.conversation.id` lineage for subagents), `log_guardian_assessments`, and `codex.skill_invocation` events.
  The app-server README has a "Managed OpenTelemetry configuration" section.
- **Headless JSON:** `claude -p --output-format json` returns `total_cost_usd` and a per-model breakdown.
  `stream-json` gives every event, including `system/api_retry` and `permission_denied`.
- **ACP:** `usage_update` (context use and cumulative cost) and tool-call status per session (see the protocols doc).

### Where to send it

| Backend | Licence | Notes |
|---|---|---|
| **mux itself** | ours | Already records every LLM call (`cost_usd`, `x-mux-trace-id`, `x-mux-agent`). Setting the agent's base URL to mux gives exact token and cost accounting **independent of what the agent reports**. Add an OTLP/HTTP receiver to mux (`/v1/traces`, `/v1/logs`, `/v1/metrics`) to store Claude/Codex events next to the calls |
| Langfuse | MIT outside `ee/` dirs. LICENSE now reads "Copyright (c) 2023-2026 ClickHouse, Inc." | Self-hostable. OTLP/HTTP at `/api/public/otel` takes **traces only** (no logs or metrics), so Claude Code needs the beta traces turned on (UNVERIFIED end to end) |
| Arize Phoenix | **Elastic License 2.0** (source-available) | OTel/OpenInference native, self-hostable. ELv2 forbids offering it as a managed service, which does not affect internal use |
| Laminar (lmnr) | Apache-2.0 | OTel-based agent tracing, self-hostable |
| Plain OTel Collector → Prometheus/Grafana/Loki | Apache-2.0 / AGPL (Grafana) | Simplest for metrics such as `claude_code.cost.usage` |

**Recommendation:** run an OTel Collector on the Mac (launchd), with every agent exporting to it. Fan out metrics to
Prometheus, logs and events to mux's DB, and traces to Langfuse or Phoenix if a trace UI is wanted. Make mux's
`x-mux-trace-id` equal to the fleet task id (Claude Code: `ANTHROPIC_CUSTOM_HEADERS` (UNVERIFIED for this use) or the
`traceparent` propagation above), so one task id joins ACP events, OTel spans and LLM calls.

## 3. Cost and token accounting, and kill switches

- **Hard money limits live in mux.** mux's per-tenant monthly USD budget, token budget, RPM/TPM and `max_parallel`
  already apply to whoever holds the key. Give **each agent (or each task) its own mux key or tenant** with a budget.
  Then a runaway agent hits 429/budget errors at the gateway, whatever its own settings say. Local models cost
  "0 USD" but use Mac capacity, so cap `max_parallel` per agent so 16 agents don't starve the owner's SaaS tenants.
- **Per-run limits in the agent:** Claude Code `--max-budget-usd` (stops the run and its background work when it is
  reached), `--max-turns` (UNVERIFIED in the current CLI reference), `--permission-prompts none` for unattended runs.
  Codex: `codex exec` with turn limits (UNVERIFIED).
- **Kill switch, in increasing force:** ACP `session/cancel` → SIGINT (Claude Code ends the turn cleanly) → SIGTERM
  (Claude exits 143 and kills its Bash process tree, then runs `SessionEnd` hooks) → `container stop` / `kill -9` →
  **revoke the agent's mux key** (cuts the model off instantly, even for a process mux doesn't control) → close the
  egress proxy for that agent (srt `--control-fd` can swap the policy live).
- **A fleet-wide stop button** in mux: disable all `fleet-*` keys, cancel all ACP sessions, and stop all agent
  containers. Test it regularly.

## 4. Human approval points

- **Where:** (1) before a task starts (the task text and scope); (2) **tool permissions** the agent can't settle by
  policy (ACP `session/request_permission`; Claude `--permission-prompt-tool` or SDK `canUseTool`; Codex app-server
  `requestApproval`, including Codex's managed `prompt-user` command checkpoints, which "cannot be satisfied by session
  or persistent approvals"); (3) **egress to a new domain** (the srt-proxy decider can hold the request and ask); (4)
  **merge to main** (always human, or a green merge queue for low-risk repos); (5) anything that touches secrets,
  money, deploys (`railway up`, `launchctl kickstart`) or messages to the outside world.
- **How:** a queue in mux's dashboard plus a phone push, as the owner already uses for Ask mux's `computer_act`
  approvals. Each request shows the full command or path (the ACP spec says to show them in full, and the agent's
  `title` is untrusted), the agent, the task and a diff. The default on timeout is **reject**.
- **Policy before people:** auto-allow reads and edits inside the worktree, and tests and builds from an allow-list.
  Auto-deny writes outside the worktree, `git push`, credential paths and new domains in unattended mode. Ask only for
  the rest. Claude's `auto` permission mode (classifier) and Codex's Guardian review sit in between. Log every
  decision (`claude_code.tool_decision`, `codex.guardian_assessment`).

## 5. Security: secrets, egress, prompt injection

### Secrets

- **No long-lived secrets inside an agent's sandbox or VM.** The agent gets: (a) a **mux key scoped to that agent**
  (revocable, budgeted) as its only model credential. The owner's Anthropic/OpenAI keys stay in mux, which already
  holds them in `~/.mux/*.env`. (b) No GitHub token: mux pushes and opens PRs. If an agent must call an API, the
  **egress proxy injects the header**. srt-proxy's decider can "set headers on allow". Claude Code's `mask` mode gives
  the sandbox a placeholder and substitutes the real value only for `injectHosts` (needs `tlsTerminate`). Docker
  Sandboxes injects credentials "from outside the microVM boundary".
- Never copy `.env` via `.worktreeinclude` into agent worktrees. Deny reads of `~/.ssh`, `~/.aws`, `~/.mux`,
  `~/.gbrain`, `~/.config/gh`, and the keychain. Never forward `SSH_AUTH_SOCK` (Apple `container --ssh` and
  `container machine` both do).
- Claude Code: `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB` strips env vars from subprocesses. `permissions.blockReadsOutsideWorkingDirectories`
  blocks reads outside the working directories.

### Egress

- Default deny. Allow per task: the git host, package registries, mux. Everything goes through one proxy that mux
  controls (srt-proxy with a mux decider, or Codex's network proxy). Agents in VMs sit on `--internal` networks, so
  the proxy is the only way out. The Seatbelt layer only allows the proxy port.
- Know the gaps: proxies don't see UDP, HTTP/3 or ICMP (Claude Code docs). Without TLS termination the proxy sees only
  hostnames, so domain fronting through allowed CDNs is possible. Allow-listing `github.com` also allows pushing
  *anywhere on github.com*, so prefer path-level rules via TLS termination for git hosts, or let only mux push.

### Prompt injection (agents that read issues, PRs, web pages, dependency code)

- **Meta's "Agents Rule of Two"** (ai.meta.com, 2025-10-31): in one session an agent should have no more than two of
  [A] processing untrusted input, [B] access to sensitive systems or private data, [C] the ability to change state or
  communicate externally. If all three are needed, it must not act autonomously (human approval, or a fresh context).
  Apply it per task class:
  - *Issue triage / web research* ([A]): read-only, no secrets, egress only to the issue tracker or search via mux
    `/v1/search` and `/v1/read`, no push. Output is a *text plan* that a human or a second, clean agent turns into
    code.
  - *Implementation* ([B]+[C] on its own worktree): gets the task text only after the planner or a human has reviewed
    it, and has no general web access.
- Treat everything an agent reads as data. Mark it in prompts as fenced, quoted content. Never let tool output pick a
  *tool* or a *domain* (no "visit this URL" from issue text without the decider asking).
- Keep the blast radius small: VM sandbox, no secrets, egress allow-list, the supervisor owns git, a human merges.
  Those hold even when the injection succeeds. Detection classifiers (Claude `auto` mode, Codex Guardian) are a
  second layer, never the only one.
- Hooks, MCP servers and repo-level config are code execution. Claude Code `-p` without `--bare` "runs the hooks in a
  project's `.claude/settings.json` and connects the servers in its `.mcp.json`, even in a folder you've never
  trusted". **Run fleet agents with `--bare`** (or managed settings) on repos the owner didn't write. Claude Code's
  worktree creation already refuses to run a repo's own git filter drivers for the same reason.

## Sources

- Claude Code docs, fetched 2026-11-17: <https://code.claude.com/docs/en/worktrees>,
  <https://code.claude.com/docs/en/common-workflows>, <https://code.claude.com/docs/en/headless>,
  <https://code.claude.com/docs/en/monitoring-usage>, <https://code.claude.com/docs/en/sandboxing>.
- openai/codex @ 59ac39a: `codex-rs/otel/README.md`, `codex-rs/app-server/README.md`, `codex-rs/core/README.md`,
  `codex-rs/network-proxy/README.md`.
- anthropic-experimental/sandbox-runtime @ 0bbebed: `docs/srt-proxy.md`.
- steveyegge/gastown README (2026-11-12); superset-sh/superset README (2026-11-17); stablyai/orca README (2026-11-17);
  njbrake/agent-of-empires README (2026-11-17); BloopAI/vibe-kanban docs (2026-11-15); smtg-ai/claude-squad README
  (2026-11-13); stravu/crystal README (2026-02-26); dagger/container-use docs (2026-08-12).
- Meta, "Agents Rule of Two" <https://ai.meta.com/blog/practical-ai-agent-security/> (2025-10-31).
- Licences read from raw LICENSE files: langfuse/langfuse (MIT + ee, © ClickHouse), Arize-ai/phoenix (ELv2),
  lmnr-ai/lmnr (Apache-2.0).
- Langfuse OTel endpoint (traces only): <https://langfuse.com/integrations/native/opentelemetry> (via search, not
  fetched: UNVERIFIED in detail); Claude Code↔Langfuse gap: langfuse discussion #9242.
