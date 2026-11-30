# OpenAI Symphony

| | |
|---|---|
| Name | Symphony (OpenAI) |
| URL | https://github.com/openai/symphony |
| Licence | Apache-2.0 (`LICENSE`, `NOTICE`: "Copyright 2025 OpenAI") |
| Version / date | Spec "Draft v1 (language-agnostic)". Elixir reference implementation tags `v0.0.1` (2026-07-17), `v0.0.2` (2026-07-24), `v0.0.3` (2026-09-15), plus a rolling `nightly` prerelease. Head read: `be10a1b79df723d6d7612b5651c8522704dafb2e` (2026-09-15). Repo history starts 2026-03-04; public announcement 2026-04-27. |
| Accessed | 2026-11-17 (repo cloned), notes written 2026-11-30 |
| Verbatim copies | `sources/symphony/` (SPEC.md, README.md, elixir/README.md, elixir/WORKFLOW.md, LICENSE, NOTICE) |

## What it is

Symphony is a long-running daemon that treats an issue tracker as the control plane for coding agents. It polls
the tracker, and every issue in an "active" state gets its own workspace directory and its own Codex agent session.
The agent works the ticket, writes progress back to the ticket, opens a PR and moves the ticket to a hand-off state
such as `Human Review`. A human reviews; when they move the ticket to `Merging`, the agent lands the PR. In OpenAI's
words (README): "Symphony turns project work into isolated, autonomous implementation runs, allowing teams to manage
work instead of supervising coding agents."

It ships as two things:

1. `SPEC.md` (92 KB): a language-neutral spec written so that you can tell a coding agent "Implement Symphony
   according to the following spec" in any language. This is the primary product.
2. `elixir/`: an "experimental reference implementation" in Elixir/OTP. The README warns: "Symphony Elixir is
   prototype software intended for evaluation only and is presented as-is. We recommend implementing your own hardened
   version based on `SPEC.md`." The top README calls the project "a low-key engineering preview for testing in
   trusted environments".

OpenAI's announcement (2026-04-27) reports some internal teams saw landed PRs rise ~500% in three weeks (OpenAI's
claim, not independently verified).

## Architecture

From `SPEC.md` §3 and §7–§9 (read in full):

**Components.** Workflow Loader (reads `WORKFLOW.md`) → Config Layer (typed getters, `$VAR` indirection, defaults)
→ Issue Tracker Adapter → Orchestrator (single authority over in-memory state) → Workspace Manager → Agent Runner
(launches the coding agent) → optional Status Surface → Logging.

**Policy lives in the repo.** `WORKFLOW.md` = YAML front matter (config) + Markdown body (the per-issue prompt,
rendered with a strict Liquid-compatible template: `{{ issue.identifier }}`, `{{ issue.title }}`,
`{{ issue.description }}`, `{{ attempt }}` …; unknown variables fail rendering). Front-matter keys: `tracker`,
`polling`, `workspace`, `hooks`, `agent`, `codex` (+ extension keys such as `worker`, `server`). The file is
hot-reloaded; on a bad reload the service keeps the last good config.

**Poll tick** (default every 30 s; the shipped WORKFLOW.md uses 5 s): 1) reconcile running issues (stall detection,
re-read tracker state, stop runs whose issue went terminal or inactive), 2) validate config, 3) fetch candidates in
`active_states`, 4) sort by priority (1–4 first), then oldest `created_at`, then identifier, 5) dispatch while slots
remain. Eligibility: has id/identifier/title/state, in an active state, adapter says `dispatchable` (e.g. Linear: a
`Todo` issue with an unresolved blocker is not dispatchable), carries every `required_labels` label, not already
running or claimed, global and per-state concurrency slots free.

**Orchestration state machine** (internal claim state, not tracker state): `Unclaimed → Claimed → Running |
RetryQueued → Released`. A run attempt passes `PreparingWorkspace → BuildingPrompt → LaunchingAgentProcess →
InitializingSession → StreamingTurn → Finishing` and ends `Succeeded | Failed | TimedOut | Stalled |
CanceledByReconciliation`.

**Multi-turn and continuation.** Inside one worker, after each turn completes the worker re-reads the issue; if it is
still active it starts another turn on the same live Codex thread (only continuation guidance, not the full prompt),
up to `agent.max_turns` (default 20). After a clean exit the orchestrator schedules a 1 s continuation retry to see if
the issue still needs work.

**Retries.** Failure retries back off `min(10000 * 2^(attempt-1), max_retry_backoff_ms)` (cap default 5 min). Stall
detection kills a worker after `codex.stall_timeout_ms` (default 5 min) with no agent events and queues a retry.
`turn_timeout_ms` (default 1 h) is a *silence* timeout, not a total cap.

**No database.** Restart recovery is "tracker-driven and filesystem-driven": in-memory scheduler state is lost on
restart; the tracker and the per-issue workspace directories are the durable state. At startup, workspaces of issues
already terminal are removed.

**Workspaces.** `<workspace.root>/<sanitized issue identifier>`, preserved across runs of the same issue. The
coding-agent cwd MUST be that directory and MUST stay under the root. Population is via hooks — shell scripts in
`WORKFLOW.md`: `after_create` (e.g. `git clone --depth 1 … .`), `before_run`, `after_run`, `before_remove`, each with a
timeout (default 60 s). Hooks are "fully trusted configuration".

**Concurrency.** `agent.max_concurrent_agents` (default 10) plus `max_concurrent_agents_by_state` (e.g. at most 2 in
`Merging`).

**Remote workers.** Appendix A (optional extension, implemented in Elixir): `worker.ssh_hosts` + per-host caps. The
orchestrator stays central; the Codex app-server is launched over SSH stdio on the worker host and the workspace
lives there. Elixir's `make e2e` tests this against two Docker SSH workers.

**Observability.** Structured logs required. Optional HTTP extension: Phoenix LiveView dashboard at `/` and JSON at
`/api/v1/state`, `/api/v1/<issue_identifier>`, `POST /api/v1/refresh` (`--port` flag). Token accounting and rate
limits are tracked per session from app-server events.

### Proof of work and review

Symphony core does *not* write to the tracker or GitHub itself (spec §1: "Symphony is a scheduler/runner and tracker
reader"). All tracker writes, PRs and proof of work are done by the agent, driven by the `WORKFLOW.md` prompt and
repo skills. The shipped workflow (OpenAI's own, for the Symphony repo) defines the loop:

- Linear states `Todo → In Progress → Human Review → Merging → Done`, plus `Rework` (needs custom statuses
  "Rework", "Human Review", "Merging" added in Linear).
- One persistent `## Codex Workpad` comment per ticket is the single source of truth: environment stamp
  (`host:/abs/workdir@sha`), hierarchical plan, acceptance criteria, validation checklist, reproduction evidence.
- Before `Human Review`: PR attached, CI green, a "PR feedback sweep" over all top-level and inline review comments
  (each either fixed or answered with justified pushback).
- `Merging` → the agent runs the repo's `land` skill (`.codex/skills/land/SKILL.md`), never `gh pr merge` directly.
- Out-of-scope discoveries become new Backlog issues linked to the current one.
- Repo skills shipped: `commit`, `push`, `pull`, `land`, `linear`, `debug`, `release`.

The demo video's "proof of work" (CI status, PR review feedback, complexity analysis, walkthrough videos) is thus
prompt-and-skill policy, not engine features.

### Tracker integrations (verified in the Elixir code)

`lib/symphony_elixir/{linear,github,jira,asana,gitlab}/` + an in-memory tracker for tests:

| `tracker.kind` | Scope | Agent tool advertised | Auth env |
|---|---|---|---|
| `linear` | `project_slug`, optional `assignee` | `linear_graphql` | `LINEAR_API_KEY` |
| `github` | `repo: owner/name`; issues only, PRs ignored; ids `GH-<n>` | `github_api` (REST) | `GITHUB_TOKEN` |
| `jira` | Jira Cloud `project_key` | `jira_rest` | `JIRA_BASE_URL`, `JIRA_EMAIL`, `JIRA_API_TOKEN` |
| `asana` | `project_gid`; sections act as states | `asana_api` | `ASANA_PAT` |
| `gitlab` | `project_path`; ids `GL-<iid>` | `gitlab_api` | `GITLAB_PAT` |

The security idea: the tracker token stays in the Symphony host process. The agent gets a *tool* (`linear_graphql`
etc.) that Symphony executes host-side, and Symphony strips the declared token env vars from the Codex child. Caveat
written in the README: the tool "can access whatever the configured Linear token can access" — `project_slug`
scopes the scheduler's reads, not raw tool calls.

## Agents and models (incl. custom base URL)

The spec is written against the **Codex app-server protocol**: `codex.command` (default `codex app-server`) is run
via `bash -lc` in the workspace and must "speak a compatible app-server protocol over stdio". The Elixir client
(`lib/symphony_elixir/codex/app_server.ex`) sends `initialize`, `thread/start`, `turn/start` JSON-RPC over stdio and
consumes streamed item events. Approval policy and sandbox are Codex pass-through values; Elixir defaults to a
`reject` approval policy and `workspace-write` sandbox rooted at the issue workspace; OpenAI's own WORKFLOW.md runs
`approval_policy: never`, `workspace-write`, `networkAccess: true`, model `gpt-5.5`, `model_reasoning_effort=xhigh`.
If Codex asks for operator input/approval/MCP elicitation, Elixir marks the issue "blocked" in memory (cleared on
restart).

**Pointing it at mux.** Two routes:

1. *Codex → mux.* `codex.command` can carry Codex config overrides, e.g.
   `codex -c model_provider=mux -c 'model_providers.mux={name="mux",base_url="http://127.0.0.1:7070/v1",env_key="MUX_KEY",wire_api="responses"}' -c model=<alias> app-server`
   (or the same in `~/.codex/config.toml`). **Blocker found:** in the current Codex source
   (`codex-rs/model-provider-info/src/lib.rs`, openai/codex @ `59ac39a`, 2026-11-17) `enum WireApi` has a single
   variant, `Responses` (`/v1/responses`). Chat Completions is gone. mux today serves `/v1/chat/completions`,
   `/v1/messages`, `/v1/embeddings`, audio — **not `/v1/responses`** (`server/src/api/gateway.ts`). So Codex, and
   therefore stock Symphony, cannot use mux until mux implements the Responses API (including streaming events and
   tool calls). Codex's built-in `--oss` providers (`ollama`, `lmstudio`) are an alternative for purely local models
   but would bypass mux's metering.
2. *Different agent behind the same protocol.* Anything that speaks the Codex app-server protocol on stdio works.
   The community ports below already swap in Claude Code, OpenHands or ACP agents, and Claude Code can be pointed at
   mux's `/v1/messages` with `ANTHROPIC_BASE_URL`.

## Headless / remote / API surface

- Daemon CLI: `./bin/symphony ./WORKFLOW.md [--port N] [--logs-root DIR]`.
- Burrito single-file binaries for `macos_arm64`, `macos_x86_64`, `linux_arm64`, `linux_x86_64` (embed Erlang/OTP +
  Elixir; still need `codex`, `git`, tracker credentials on the box).
- HTTP: LiveView dashboard + `/api/v1/state`, `/api/v1/<id>`, `POST /api/v1/refresh`. No write API for creating work:
  you create work by creating tickets.
- SSH worker pool (Appendix A).

## Self-host on a Mac

Yes, directly. Download `symphony-v0.0.3-macos_arm64` (or build with `mise install && mix setup && mix build`),
install Codex CLI (logged in with ChatGPT or an API key), create a Linear project with the custom statuses (or use
GitHub Issues with `open`/`closed`), copy and edit `WORKFLOW.md` (`hooks.after_create: git clone …`,
`workspace.root: ~/code/symphony-workspaces`), export `LINEAR_API_KEY`/`GITHUB_TOKEN`, run it under `launchd`. Each
workspace is a full clone, so disk use scales with concurrent issues. Codex's sandbox on macOS is Seatbelt
(`workspace-write`); Symphony's spec recommends a dedicated OS user and a dedicated volume for the workspace root.

Pricing: Symphony is free; cost is the Codex usage (ChatGPT plan limits or API tokens) — or zero marginal cost if a
Responses-compatible local endpoint is supplied.

## Community ports

| Port | Licence | Version / date | Agent runtime | Trackers | Notes |
|---|---|---|---|---|---|
| **OpenSymphony** — github.com/kumanday/OpenSymphony, crate `opensymphony` | MIT | tag `v3.0.0`; head `eec821a` 2026-11-08 | OpenHands agent-server (WebSocket + REST), local Codex app-server, or any ACP v1 stdio agent | Linear (GraphQL only) | Rust. Hierarchy-aware scheduling (parents wait for sub-issues), multi-repo routing, desktop task-graph dashboard, tree-sitter code graph, "operational knowledge graph" memory. OpenHands path takes an OpenAI-compatible/LiteLLM base URL → can use mux `/v1/chat/completions` directly. Most capable port found. |
| **symphony-cli** — github.com/broomva/symphony, crate `symphony-cli` | Apache-2.0 (NOTICE: independent, not affiliated with OpenAI) | crates.io 0.1.0 (14 downloads per ecosyste.ms); workspace `0.2.0` in repo; head `7ac6f3c` 2026-07-13 | Any CLI command (`codex.command: "claude --dangerously-skip-permissions"`) — not the app-server protocol | Linear, GitHub, **local Markdown files** | Rust. Markdown tracker means no SaaS at all: a directory of `.md` issues is the board. Small, early, low adoption. |

Others exist (search turns up many "implement Symphony" repos); none checked beyond these two. Verbatim READMEs and
licences of both ports are in `sources/opensymphony/` and `sources/symphony-cli/`.

## Strengths

- The cleanest *design* in this space: tracker is the UI, repo-owned `WORKFLOW.md` is the policy, the daemon is
  small and stateless, the spec is portable and explicit about failure modes (stall, retry, reconciliation, restart).
- Credential isolation for tracker access (host-side tools, env stripping) is well thought through.
- Five tracker adapters already, plus SSH worker pool, plus macOS arm64 binaries.
- Apache-2.0; we may fork, port or embed it in mux.

## Weaknesses and risks

- "Engineering preview", "prototype", "evaluation only". v0.0.x. Few releases (3 tags in 4 months).
- Hard-wired to the Codex app-server protocol, and Codex now speaks only the Responses API → no mux routing today.
- High-trust defaults in OpenAI's own workflow (`approval_policy: never`, network on, `shell_environment_policy.inherit=all`):
  prompt injection via ticket text or repo content can run arbitrary commands on the host. Spec §15.5 says so
  explicitly.
- Agent tools inherit the full scope of the tracker token.
- No durable state: blocked/retry bookkeeping is lost on restart (by design).
- Value depends on "harness engineering" in the target repo (good tests, CI, skills); on a repo without them, agents
  produce PRs that are hard to verify.

## Fit for mux

Best-fit design for "a self-driving fleet on the Mac": Symphony's model (board → one agent per ticket → PR →
human review → land) is exactly the wanted shape, and it runs on one Mac. Concrete paths, cheapest first:

1. Run stock Symphony (Codex, OpenAI-hosted models) against GitHub Issues of the mux repo to learn the workflow.
   No mux changes. Cost: Codex/ChatGPT usage.
2. Add `POST /v1/responses` (streaming, tool calls, `previous_response_id` not required by Codex) to mux's gateway.
   Then Codex — and every Codex-based orchestrator (Symphony, Gas Town's `codex` preset, OpenSymphony's Codex path) —
   can route through mux to local models with metering. This is the single highest-leverage gateway change found in
   this research.
3. Or run OpenSymphony with the OpenHands runtime pointed at mux's `/v1/chat/completions`, or with an ACP agent
   (Claude Code via ACP → `ANTHROPIC_BASE_URL=http://127.0.0.1:7070`).
4. Longer term: implement the spec inside mux (TypeScript, the gateway already has tenants, keys and metering) with a
   pluggable agent runner (Codex app-server, `claude -p --output-format stream-json`, ACP).

## Sources

- Repo, SPEC.md, README.md, elixir/README.md, elixir/WORKFLOW.md, elixir/lib/** — https://github.com/openai/symphony @ `be10a1b` (read locally)
- Tags via `git ls-remote` (v0.0.1, v0.0.2, v0.0.3, nightly)
- OpenAI announcement — https://openai.com/index/open-source-codex-orchestration-symphony/ (2026-04-27; dates and the 500% figure from search snippets and Help Net Security https://www.helpnetsecurity.com/2026/04/28/openai-symphony-codex-orchestration-linear/)
- Codex app-server docs — https://learn.chatgpt.com/docs/app-server (moved from developers.openai.com/codex/app-server)
- Codex `WireApi` — https://github.com/openai/codex/blob/main/codex-rs/model-provider-info/src/lib.rs @ `59ac39a`
- OpenSymphony — https://github.com/kumanday/OpenSymphony @ `eec821a`; https://docs.rs/crate/opensymphony
- symphony-cli — https://github.com/broomva/symphony @ `7ac6f3c`; https://docs.rs/symphony-cli ; https://packages.ecosyste.ms/registries/crates.io/packages/symphony-cli
- UNVERIFIED: the "15,000 stars" figure from one news outlet; star counts could not be read (GitHub API not available to this session).
