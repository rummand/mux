# Gas Town, Gas City and Beads (Steve Yegge / gastownhall)

| | |
|---|---|
| Names | Gas Town (`gt`), Gas City (`gc`), Beads (`bd`) |
| URLs | https://github.com/gastownhall/gastown (same repo as github.com/steveyegge/gastown — identical HEAD), https://github.com/gastownhall/gascity, https://github.com/gastownhall/beads (formerly steveyegge/beads) |
| Licences | All MIT. Gas Town: "Copyright (c) 2025 Steve Yegge". Beads: "Copyright (c) 2025 Beads Contributors". Gas City: "Copyright (c) 2026 Gas City Contributors", "stewarded by Gas City, Inc." |
| Versions | Gas Town: latest stable `v1.2.1` (2026-06-06, CHANGELOG), prereleases up to `v1.4.0-rc.2`; head `94cc822` 2026-11-12. Gas City: `v1.5.1`; head `7f09206` 2026-11-30. Beads: head `8cdfa79` 2026-11-13 (clone); requires `bd` ≥ 0.57.0 for Gas Town. |
| Accessed | 2026-11-17 / 2026-11-30 |
| Verbatim copies | `sources/gas-town/` (Gas Town README, LICENSE), `sources/gas-city/` (README, LICENSE), `sources/beads/` (README, LICENSE) |

They exist as described. Gas Town was released by Yegge at the start of January 2026; Beads (his agent issue
tracker) predates it (2025). In 2026 the projects moved to the `gastownhall` GitHub org, and **Gas City** appeared as
the successor: Yegge's essays frame Gas Town as "the cell", Gas City as "the SDK" and the "Wasteland" as the
federation layer (UNVERIFIED wording: from a mirror of his essay listings and a third-party wiki; Gas City's own README
confirms the product and has a "Coming from Gas Town?" migration guide). Gas Town is still committed to (Nov 2026)
but its last stable release is June; treat Gas City as the active line.

## What it is

**Beads** — "Distributed graph issue tracker for AI agents, powered by Dolt." A CLI (`bd`) that stores issues
("beads", ids like `gt-abc12`) with dependency edges in a Dolt (versioned SQL) database inside the repo. Agents use
`bd ready` (claimable, unblocked work), `bd update <id> --claim`, `bd close <id>`, `bd prime` (context), `bd
remember`. `bd dolt push/pull` syncs across machines and agents. `bd setup claude|codex|factory|cursor|mux|…` writes
agent instructions/hooks. (Name clash: Beads' `mux` integration targets **Coder's "Mux"** agent app, not this repo.)

**Gas Town** — "Multi-agent orchestration system for Claude Code, GitHub Copilot, and other AI agents with
persistent work tracking". A Go CLI + daemon that runs a whole "town" of agents in tmux sessions on one machine,
claiming to "scale comfortably to 20-30 agents".

**Gas City** — "The open-source platform for building software factories from teams of coding agents." You hand it
work; it breaks the work into beads, fans ready ones out to agents in parallel, gates each step on review, retries
failures, and shows a dashboard. Work recipes are **formulas** (`mol-do-work`, `build-basic`: plan → review →
implement in parallel → code review → open PR).

## Architecture

Gas Town (README, read in full):

- **Town** (`~/gt/`) holds everything; **Rigs** wrap one git repo each; **Crew** is your own clone.
- **Mayor**: a Claude Code instance that coordinates ("just tell the Mayor what you want").
- **Polecats**: worker agents with persistent identity, ephemeral sessions, each in a git worktree (**Hook**) that
  survives crashes.
- **Convoys** bundle beads assigned to agents; `gt sling <bead> <rig>` dispatches.
- **Witness** (per-rig lifecycle: stuck-agent detection, recovery), **Deacon** (background patrol), **Dogs**
  (maintenance) = three-tier watchdog.
- **Refinery**: per-rig merge queue; `gt done` → batches MRs, runs verification gates, Bors-style bisecting merge to
  main; failures re-dispatched.
- **Scheduler**: `scheduler.max_polecats` caps concurrent dispatch to avoid rate limits.
- **Escalation** (`gt escalate`, P0–P2), **Seance** (query predecessor sessions from `.events.jsonl`), **Molecules**
  (TOML formulas as step graphs), mail/nudge between agents.
- **Wasteland**: federation of towns via DoltHub (post/claim work, reputation "stamps").
- Optional sandboxing: `gt-proxy-server`/`gt-proxy-client` let a polecat in a container (e.g. Daytona) call `gt`/`bd`
  and push git over mTLS without host filesystem or credentials.
- Dependencies: git, Go 1.26 (source), Dolt ≥ 2.6.0, `bd`, sqlite3, ICU, tmux ≥ 3.0.

Gas City: `gc init ~/my-city --default-provider claude|codex|gemini` starts a supervisor service (launchd on macOS),
dashboard at `http://127.0.0.1:8372/`; `gc rig add <repo>`; `gc sling <rig>/<provider> "<task>" --on <formula>`.
Runtimes: tmux, subprocess, ACP, Kubernetes. "Orders" run formulas on a schedule or on events; "Packs" bundle
agents/formulas/orders.

## Agents and models (incl. custom base URL)

Gas Town built-in presets: `claude` (default), `gemini`, `codex`, `kiro`, `cursor`, `auggie`, `amp`, `opencode`,
`copilot`, `pi`, `omp`, per rig in `settings/config.json` (`runtime.provider/command/args`) and per sling
(`--agent`). It drives the agents' own CLIs, so model routing is whatever the CLI supports:

- Claude Code → mux: set `ANTHROPIC_BASE_URL=http://127.0.0.1:7070` + a mux key. Gas Town already does exactly this
  for its `groq-compound` preset (`internal/config/cost_tier.go`: "The claude CLI is used as the SDK transport — it is
  redirected … by overriding two Anthropic SDK env vars: ANTHROPIC_BASE_URL … ANTHROPIC_API_KEY"), so a `mux` preset
  is a small config change.
- Codex → mux: blocked until mux serves `/v1/responses` (see `codex.md`).
- opencode / pi → OpenAI-compatible base URL (per those tools' own config; not checked here).

Gas City: providers `claude`, `codex`, `gemini` and ACP agents; same base-URL story.

## Headless / remote / API surface

CLI first (`gt …`, `gc …`, `bd …`), tmux sessions you can attach to, a TUI feed (`gt feed`), a local web dashboard
(Gas Town `DASHBOARD_PORT`, Gas City :8372), Docker Compose image for Gas Town, a Beads MCP server (`beads-mcp` on
PyPI). No hosted service required; Kilo sells a hosted Gas Town ("Gas Town by Kilo", SD Times) — not evaluated.

## Self-host on a Mac

Designed for it: `brew install gastown` (installs `gt`, `bd`, `dolt`) or `brew install gascity`; then `gt install
~/gt --shell --git && gt up`. README warns against `go install` on macOS (unsigned binary killed by Gatekeeper).
Everything runs locally under tmux; no cloud dependency except the model APIs.

## Strengths

- The most complete *local* fleet system found: watchdogs, merge queue, escalation, crash-durable state, multi-agent
  mail, formulas, cost-tier routing, many agent CLIs.
- Beads is useful on its own as a repo-local, git/Dolt-synced task board that agents (and mux tooling) can read and
  write without a SaaS tracker.
- MIT throughout; Homebrew on macOS.

## Weaknesses and risks

- Complexity and churn: dozens of concepts (Mayor, Polecats, Witness, Deacon, Dogs, Refinery, Convoys, Molecules,
  Wisps, Seance, Wasteland), Dolt storage format bumps (Dolt 2.6.0 now minimum, older binaries may not read data),
  frequent breaking changes. Gas Town is effectively being superseded by Gas City.
- Agents run with autonomous flags (`--yolo`, `--trust-all-tools`, Claude hooks) on the host by default; isolation
  is opt-in.
- Token burn: 20–30 concurrent agents on paid APIs is expensive; on local models via mux, throughput of the Mac is
  the limit.
- A third-party August 2026 page says Yegge reported his own Gas Town workflow failing and moving to a private
  harness — UNVERIFIED, not found in a primary source.

## Fit for mux

Strong candidate for the "wild" option. Gas City (or Gas Town) + Claude Code presets with `ANTHROPIC_BASE_URL` →
mux gives a self-driving local fleet today without mux changes, metered through mux's `/v1/messages`. Beads can be the
board (no Linear/GitHub needed) or sit next to GitHub Issues. Watch the Dolt dependency and the pace of change; pin
versions.

## Sources

- https://github.com/gastownhall/gastown @ `94cc822` (README, CHANGELOG, docs/proxy-server.md, internal/config/cost_tier.go; read locally)
- https://github.com/gastownhall/gascity @ `7f09206` (README; tags via `git ls-remote`)
- https://github.com/gastownhall/beads (clone of steveyegge/beads @ `8cdfa79`; README, docs/getting-started/ide-setup.md)
- Gas City docs — https://docs.gascity.com ; Beads docs — https://beads.gascity.com/
- SD Times on Kilo's hosted Gas Town — https://sdtimes.com/softwaredev/gas-town-by-kilo-multi-agent-orchestrator-now-available/
- The New Stack — https://thenewstack.io/steve-yegges-ai-agent-orchestration-project-gas-town-comes-to-the-cloud-and-brings-the-wasteland-with-it/
- Successor framing (UNVERIFIED secondary): https://ericfode.github.io/agent-harness-wiki/entities/gas-city , https://yegge-ai.pages.dev/listings/welcome-to-the-wasteland-a-thousand-gas-towns
