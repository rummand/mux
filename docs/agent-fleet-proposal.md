# Proposal: the Hive — a self-driving coding fleet on mux

*30 November 2026 · for the owner · built on the research in [`docs/research/agent-fleet/`](research/agent-fleet/)
(31 notes, 1.6 MB of open-licensed source docs, five researchers, primary sources; what could not be verified is marked
UNVERIFIED there).*

The owner asked for "a Symvibe / Orca setup" on mux, and for anything better and wilder. This is the answer: **mux
becomes the place where a fleet of coding agents lives** — not just the models they call, but the board they take
work from, the hands that run them, the fence around them, the git that lands their work, and the dashboard and phone
where the owner watches and steers. Everything on the Mac Studio, everything on mux's own models, nothing paid.

---

## 1. The short version

| Layer | Choice | Why |
|---|---|---|
| **Models** | mux's `code` and `agent` routes on the Mac (Qwen3.6-35B-A3B today), a fleet tenant with `data_border: own` | Already there; an A3B MoE serves **~6–8 agents at once** on one Mac Studio ([local-coding-models](research/agent-fleet/local-coding-models.md)) |
| **Agents** | **Claude Code** first (works on mux now through `/v1/messages`), OpenCode / Qwen Code / Goose / Aider (chat completions); **Codex** once mux has `/v1/responses` | [agents-on-mux](research/agent-fleet/agents-on-mux.md) |
| **Hands** (runs the agents) | **Orca** — already on the Mac — as a headless `orca serve` LaunchAgent, driven by its `--json` CLI | MIT, ~40 agents, worktrees, orchestration, phone app over Tailscale ([orca](research/agent-fleet/orca.md)) |
| **Brain** (decides what to work on) | **mux Dispatch**: the Symphony spec built into mux — a board (GitHub Issues or Beads) → one agent per ticket → a PR → review → land | Symphony's shape is right but stock Symphony needs Codex; mux already has tenants, keys, metering, a build keeper and Ask mux ([symphony](research/agent-fleet/symphony.md)) |
| **Fence** | Tier A: each agent's own Seatbelt sandbox + one mux-controlled egress proxy. Tier B: one Apple `container` VM per agent for untrusted input | [sandboxes-macos](research/agent-fleet/sandboxes-macos.md) |
| **Protocol** | **ACP** (Agent Client Protocol) between mux and the agents; PTYs only through Orca | structured tool calls, diffs, plans, permission requests, cancel ([protocols](research/agent-fleet/protocols-acp-mcp.md)) |
| **Git** | mux owns commit, push and merge; agents never push; a merge queue lands green work | [fleet-ops](research/agent-fleet/fleet-ops.md) |
| **Eyes** | a **Fleet** page in mux's dashboard, Ask mux ("what is the fleet doing?"), Orca's phone app, push notifications | — |

Three things to build in mux first, in this order: **(1)** the gateway fixes that let agents run well on mux
(§4) — small, and useful today for bloom-dev; **(2)** Orca as the hands, set up by one script (§5); **(3)** mux Dispatch
(§6). The wild parts (§8) come after the fleet has run real work for a week.

---

## 2. What we start from

- **Orca is already installed on the Mac** (the owner's screen, 17 November; mux's CLAUDE.md drives its settings with
  Peekaboo). So "an Orca setup" mostly means: run it headless, point its agents at mux, and give it a brain.
- **mux already has most of a control plane**: tenants with keys, routes, data borders and limits (`max_parallel`,
  per-tenant priority, and since today `daily_usd_budget`); metering of every call; the **build keeper**, which already
  runs the 9 GitHub runners on the Mac and works their failures as cases; **Ask mux** with approvals; **Peekaboo** for
  anything only the screen can do; Tailscale and the Railway gateway.
- **bloom-dev** (set up today) is the first fleet tenant: Bloom's own developer agent and builders, on local models
  only, max 6 in flight. The Hive generalises it.

---

## 3. What we looked at, and the verdict

| Product | What it is | Licence | Verdict for mux |
|---|---|---|---|
| [Orca](research/agent-fleet/orca.md) | Parallel agents in worktrees; desktop + **headless server** + phone | MIT | **Use as the hands.** `orca serve service install`, `--json` CLI, pairing over Tailscale. Yolo flags on by default: switch to Manual |
| [Symvibe](research/agent-fleet/symvibe.md) | Infinite canvas of terminals, one agent each | Closed, $19/mo | **No.** GUI only, no CLI/API/phone; agents stop when it quits; board locks after 15 min offline; voice planner sends the board to Groq |
| [Symphony](research/agent-fleet/symphony.md) (OpenAI) | Board → one agent per ticket → PR → review → land | Apache-2.0 | **Adopt the spec, not the binary.** Its engine is Codex-only; we build the same loop inside mux |
| [Gas City / Gas Town + Beads](research/agent-fleet/gas-town.md) | A Mayor coordinating workers in worktrees, watchdogs, a Bors-style merge queue; Beads = a board in the repo (Dolt) | MIT | **The wild alternative brain**, runnable today with Claude Code → mux. Heavy concept churn; pin versions |
| [Agent of Empires](research/agent-fleet/agent-of-empires.md) | tmux sessions + TUI, CLI, HTTP API, MCP, phone dashboard | MIT | **Plan B for the hands** if Orca disappoints; keep its dashboard off Funnel |
| [cmux](research/agent-fleet/cmux.md) | Terminal + headless daemon, iOS app over Tailscale | GPL-3.0 (server parts BUSL) | Good terminal; not needed with Orca |
| [Happy](research/agent-fleet/happy.md) | Phone client for Claude Code / Codex, self-hostable relay | MIT | **The phone app for mux-routed Claude Code** (Anthropic's Remote Control refuses gateways) |
| [Claude Code Remote Control](research/agent-fleet/claude-code-remote-control.md) | Anthropic's phone/browser control | Closed | **Does not work with mux** (disabled when `ANTHROPIC_BASE_URL` points anywhere else) |
| [Conductor](research/agent-fleet/conductor.md) | Mac app, worktrees, cloud API | Closed | No: GUI only; its API drives cloud workspaces that cannot reach the Mac |
| [Paradev (ex-Superset)](research/agent-fleet/superset.md) | Worktrees, host daemon | MIT, account needed | No: remote access via their paid relay |
| [Crystal → Nimbalyst](research/agent-fleet/crystal.md) | Desktop worktree tool | MIT | No headless mode |
| [Vibe Kanban](research/agent-fleet/vibe-kanban.md) | Kanban of agents | Apache-2.0 | Company shut down April 2026; community-maintained |
| [Claude Squad](research/agent-fleet/claude-squad.md) | tmux TUI | AGPL-3.0 | No API |
| [OpenHands](research/agent-fleet/openhands.md) | Open agent + server, ACP | MIT | A good **second worker** (chat completions → mux) and the base of OpenSymphony |
| [Codex](research/agent-fleet/codex.md) | OpenAI's CLI agent, app-server | Apache-2.0 | **Blocked on mux's missing `/v1/responses`** — the gap that unlocks the most |
| [Claude Code headless](research/agent-fleet/claude-code-headless.md) | `claude -p`, Agent SDK, agent teams | Closed | **The first worker.** Agent teams are interactive-only, so a dispatcher is still needed |
| [Copilot agent, Jules, Devin, Factory](research/agent-fleet/hosted-agents.md) | Hosted agents | Closed | No custom base URL (Factory's `droid exec` excepted); not on the Mac |
| [Terragon](research/agent-fleet/terragon.md), [Sculptor/mngr](research/agent-fleet/sculptor-mngr.md), [ruflo](research/agent-fleet/ruflo.md), [Warp](research/agent-fleet/warp.md), [Omnara](research/agent-fleet/omnara.md), [Codex remote](research/agent-fleet/codex-remote.md) | — | — | Shut down, high-churn, cloud-only or changed product; see each note |

---

## 4. Models and gateway: make agents first-class on mux

**The fleet tenant.** One tenant per fleet (`fleet`, and `bloom-dev` already exists): `data_border: own`, routes
`agent`, `code`, `fast`; `max_parallel` = the slots the fleet may hold; every call tagged `x-mux-priority: background`
so a person talking to Bloom always comes first (mux's slot gate, 27 November).

**Capacity.** Qwen3.6-35B-A3B on the M3 Ultra: ~80 tok/s for one stream, ~120 tok/s across four (≈ 30 tok/s each);
an agent decodes about half its time (the rest is tool runs), so **6–8 agents** feel interactive and 12–16 work as a
night shift. Memory is not the limit (~20 KiB of KV per token: 8 agents × 60k live tokens ≈ 9 GB). Dense 27B models
manage ~2 agents. *Measured by others, not yet here — §9 step 1 measures it on this Mac.*

**Which model.** Keep Qwen3.6-35B-A3B on `agent`/`code`. Benchmark **Qwen3-Coder-Next** (48.5 GB Q4; the only
execution-checked comparison on an M3 Ultra picked it) and Ornith-1.5-35B-A3B on the fleet's own tickets with mux's
experiments autopilot before switching. No open model that fits is on an independent agentic leaderboard; we measure
our own.

**Gateway gaps** ([mux-gaps-for-agents](research/agent-fleet/mux-gaps-for-agents.md), each checked against the code):

| # | Gap | Who needs it | Size |
|---|---|---|---|
| 1 | **`POST /v1/responses`**, stateless, translated to chat completions (streaming + tool calls) | Codex, and every Codex-based orchestrator (Symphony, Gas Town's codex preset) | M |
| 2 | Bytes before the first token: `message_start` + `ping` on `/v1/messages`, keep-alive on chat streams | Claude Code's stall watchdog, Codex's idle timeout (cold prefill on the Mac trips them) | S |
| 3 | Fold mid-conversation `system` messages into the next user turn | Claude Code (Qwen's template rejects them) | S |
| 4 | Real `input_tokens` and cache tokens in the Anthropic stream | Claude Code's context meter and compaction | S |
| 5 | Images inside `tool_result`; say clearly when a server tool (WebSearch) is dropped | Claude Code | S |
| 6 | Read `x-claude-code-session-id`, `-agent-id`, `-request-class` → affinity, agent name, priority; send its side calls to `fast` | metering, one agent = one slot | S |
| 9 | `context_length` on route entries in `/v1/models` | OpenCode, Crush, Copilot model discovery | S |
| 10 | `--kv-unified` and `-c` = slots × window for the fleet model (today each slot gets `-c ÷ --parallel` = **32k**) | every agent (32k is less than a coding agent's system prompt plus a few files) | S |
| 8 | Gemini API surface | Gemini CLI only (its fork Qwen Code already works) | skip |
| 7 | Native Anthropic passthrough | only if the fleet ever uses real Claude | skip |

Claude Code also needs, per agent: `ANTHROPIC_BASE_URL` (no `/v1`), `ANTHROPIC_AUTH_TOKEN` = a mux key,
`ANTHROPIC_API_KEY` empty, `ANTHROPIC_MODEL`/`ANTHROPIC_DEFAULT_*_MODEL`/`CLAUDE_CODE_SUBAGENT_MODEL` = mux routes, and
**`CLAUDE_CODE_MAX_CONTEXT_TOKENS`** (it assumes 1M for names it does not know). Anthropic does not support Claude Code on
non-Claude models: it works, but it is our risk, and `--bare` keeps a fleet run from executing a repo's hooks and
`.mcp.json` servers.

---

## 5. The hands: Orca, headless, on mux

`deploy/fleet-orca.sh` (to write) on the Mac:

1. Pin an Orca version (it ships several a day) and install `orca serve service install --bind <tailscale-ip>
   --pairing-address <tailscale-ip>` as a LaunchAgent beside `com.mux.server`; `ORCA_SERVE_RUNTIME=orcad` so it needs
   no window. Telemetry off (`ORCA_TELEMETRY_DISABLED=1`).
2. Set each agent's environment in Orca's settings (the plist only sets `PATH`): Claude Code, OpenCode, Qwen Code,
   Goose and Aider → mux, each with **its own** mux key of the `fleet` tenant (revoking one key stops one agent).
   Where Orca has no CLI for a setting, Peekaboo sets it (CLAUDE.md allows it).
3. Agent permissions: **Manual**, not Orca's default yolo flags — mux Dispatch decides what an agent may do (§7).
4. `orca pair` for the owner's laptop and phone, over Tailscale only (never `--allow-public`).
5. mux learns Orca: a small adapter (`server/src/fleet/orca.ts`) calls `orca … --json` (`worktree create --agent
   --prompt`, `terminal read|send|wait`, `orchestration worker-start|check`) so Dispatch, Ask mux and the dashboard
   can start, watch and stop agents.

Why Orca and not something new: it is already on the Mac, the owner already uses it, it runs ~40 agents, and its
phone app works over plain Tailscale. Why not *only* Orca: it has no board-driven loop, no budget or egress control,
and no landing — that is the brain's job.

---

## 6. The brain: mux Dispatch (the Symphony spec, inside mux)

**The loop**, after [Symphony's SPEC](research/agent-fleet/sources/symphony/SPEC.md):

```
board (GitHub Issues label `hive`, or Beads in the repo)
  → Dispatch claims a ready ticket            (one at a time per ticket; lease in mux's DB)
  → a workspace: Orca worktree (Tier A) or an Apple container VM (Tier B)
  → an agent with the repo's WORKFLOW.md as its brief, over ACP
  → proof of work: tests run, a workpad comment on the ticket, a PR from mux's git identity
  → review: the owner (or a reviewer agent first, then the owner) on the PR, from the dashboard or the phone
  → land: mux's merge queue (rebase, test on the Mac's runner, fast-forward)
  → the ticket closes; the workspace is recycled
```

- **Policy lives in the repo** (`WORKFLOW.md`, Symphony's idea): which agent, which route, the budget in turns and
  minutes, what "done" means, which paths it may touch. mux reads it; the owner edits it like code.
- **No new database for state**: the board and the workspaces are the truth (Symphony's recovery model); mux keeps
  only leases, runs and metrics, beside its request log.
- **Runners are pluggable**: ACP (Claude Code via `claude-agent-acp`, OpenCode, Goose, Qwen Code natively), Codex
  app-server once `/v1/responses` exists, OpenHands.
- **The build keeper is the CI**: it already runs the Mac's GitHub runners and reads failures; Dispatch hands it the
  "is this PR green" question and gets back a verdict, and a failing landing becomes a case like any other.
- **Board choice**: GitHub Issues first (every repo has them, the build keeper already talks to them). Beads (MIT, from
  Gas Town) when a repo wants its board in-tree.

Alternative, faster to try, wilder, less ours: **Gas City** with its Claude Code preset pointed at mux and Beads as
the board — a self-driving fleet with a Mayor, watchdogs and a merge queue, no mux code at all (§9 step 0).

---

## 7. The fence: sandboxes, egress, secrets, git

From [sandboxes-macos](research/agent-fleet/sandboxes-macos.md) and [fleet-ops](research/agent-fleet/fleet-ops.md):

- **Tier A** (the owner's repos, the owner's tickets): a worktree + the agent's own Seatbelt sandbox (Claude Code
  strict sandbox, or `srt`), all network through **one egress proxy that mux decides**: `srt-proxy` asks an external
  decider before each request — mux answers from the ticket's allow-list and injects credentials on the way out, so
  **no long-lived secret sits in an agent**. Instant start, no memory cost.
- **Tier B** (agent reads issues from others, web pages, third-party code): one **Apple `container`** Linux VM per agent
  (Apache-2.0, macOS 26) on an `--internal` network; its only way out is the same proxy; models only via
  `host.container.internal:7070`. Recycle the VM after each ticket (freed memory is not returned to macOS).
- macOS VMs (Tart, Lume) are capped at two by Apple's licence: only for Apple-platform builds.
- **Rule of Two**: an agent that reads untrusted text gets no secrets and cannot push.
- **mux owns git**: agents write to their worktree; mux commits as its own identity, pushes, opens the PR and lands it.
  The agent never holds a push token.
- **Kill switches**: per-agent key revoke (hardest), tenant pause (`status: paused`), Dispatch stop, Orca stop — all
  from the dashboard and Ask mux.
- **Traces**: Claude Code's OpenTelemetry with `CLAUDE_CODE_PROPAGATE_TRACEPARENT=1` → the same trace id on mux's
  request rows; one view of what an agent did and what each model call cost in time.

---

## 8. The wild parts

Each of these builds on the layers above; none is needed for the first fleet.

1. **mux fixes mux.** The build keeper and the doctor already find problems; Dispatch turns each into a `hive` ticket on
   the mux repo, an agent proposes the fix as a PR, the owner approves from the phone. Handover lines write themselves.
2. **The night shift.** mux's presence already knows when the owner is away from the Mac. Away = Dispatch raises the
   fleet's slots (12–16 agents on background priority); back = it shrinks to 4 and Bloom's live chat gets the GPU.
3. **Race mode.** For a hard ticket, Dispatch starts *N* agents on different models (Qwen3.6, Coder-Next, a dense 27B)
   in parallel worktrees; the first that passes the tests wins, the others are recycled. Every race is a benchmark: mux's
   experiments autopilot learns which model to put first on `code` **from real tickets**, not leaderboards.
4. **Talk to the fleet.** Bloom's voice path (`/v1/realtime`) already runs on the Mac: "Hive, the login page
   flickers on Safari" becomes a ticket, and a spoken summary comes back when the PR is ready.
5. **Hands on the screen.** For work only a GUI can do (an Xcode setting, a native app's dialog), an agent asks for a
   Peekaboo step; it runs only after the owner approves, as Ask mux's `computer_act` does today.
6. **A fleet across machines.** mux already routes to nodes; Dispatch can place a ticket's agent on any mux node with
   an Orca server (SSH targets or Remote Orca Servers), with models wherever mux finds them.
7. **Bloom builds Bloom, as the first customer.** bloom-dev's builders become Hive workers on bloom-for-business's
   board: the same loop, the same fence, metered on their own tenant.

---

## 9. Plan

| Step | What | Where | Done when |
|---|---|---|---|
| 0 | **Try the wild one in an afternoon**: Gas City + Beads, Claude Code preset → mux (a scratch repo, a `fleet` tenant) | Mac | 3 toy tickets land as PRs; we know what mux's gaps cost in practice |
| 1 | **Gateway gaps 2, 3, 4, 6, 9, 10** + a fleet model profile (`--kv-unified`, 6 slots, 128k each, `--cache-ram` 16 GB) + a capacity run (6 Claude Code agents on real tasks, tok/s and turn times from mux's log) | mux code, Mac | Claude Code runs a 1-hour task on mux without a stall or a context error; measured agents-per-Mac in docs |
| 2 | **`/v1/responses`** (gap 1) | mux code | `codex exec` and stock Symphony run through mux |
| 3 | **Orca as the hands**: `deploy/fleet-orca.sh`, `server/src/fleet/orca.ts`, Fleet page (agents, worktrees, tokens, live terminal tail) | Mac + mux | From the phone: start an agent on a repo, watch it, stop it |
| 4 | **Tier A fence**: egress proxy with mux as decider, per-agent keys, mux-owned git | mux code, Mac | An agent cannot reach a host not on its ticket's list, holds no token, cannot push |
| 5 | **mux Dispatch v1**: GitHub Issues label → worktree → agent over ACP → PR → build keeper → merge queue → close | mux code | A week of real tickets on one repo; landed-PR rate and owner minutes per PR measured |
| 6 | **Tier B** (Apple container VMs) for tickets from others | Mac (macOS 26) | A ticket with a prompt-injection test cannot leak or push |
| 7 | **Wild parts** §8, one at a time, owner's choice | — | — |

---

## 10. Risks

- **Local model quality** is the real unknown: agents may wander on a 35B-A3B. Mitigation: race mode, the
  experiments autopilot, and the `smart` route for the hard turns (still local).
- **Claude Code on non-Claude models is unsupported by Anthropic** and its updates can break it; pin versions, keep
  OpenCode/Qwen Code as equal workers through ACP.
- **Orca's churn** (several releases a day, remote server in beta): pin, upgrade deliberately; Agent of Empires is the
  fallback.
- **Prompt injection** from tickets and pages: Tier B, Rule of Two, egress via mux.
- **The Mac is shared** with Bloom's live voice and chat: background priority, `max_parallel`, the night shift.
- **Licences**: everything chosen is MIT or Apache-2.0 (Gas City MIT; Claude Squad AGPL and cmux GPL only as copied
  docs). Closed products were summarised, not copied.

## 11. Decisions for the owner

1. **Board**: GitHub Issues (label `hive`) first, Beads later — or Beads from the start?
2. **First repo** for the fleet: mux itself, bloom-for-business, or a scratch repo?
3. **Step 0 now?** (Gas City on the Mac this week, no mux changes.)
4. **Review**: the owner reviews every PR, or a reviewer agent first and the owner only on what it passes?
5. **Night shift**: may the fleet take more of the Mac when the owner is away?

---

### Sources

All in [`docs/research/agent-fleet/`](research/agent-fleet/): one note per product with its sources and access dates,
and `sources/` with verbatim open-licensed docs (each folder with its LICENSE and a SOURCE.md naming repo, commit and
date): Orca, Superset, Crystal, Nimbalyst, Vibe Kanban, Claude Squad, Symphony (SPEC in full), OpenSymphony,
symphony-cli, Gas Town, Gas City, Beads, OpenHands, Agent of Empires, cmux, Happy, Omnara, ACP, claude-agent-acp, Apple
container, container-use, sandbox-runtime, Codex (sandbox, OTel, provider config), OpenCode, Gemini CLI, Qwen Code,
Aider, Goose, Cline, Kilo Code.
