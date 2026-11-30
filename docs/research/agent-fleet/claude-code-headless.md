# Claude Code: headless (`claude -p`), Agent SDK, subagents, agent teams

| | |
|---|---|
| Name | Claude Code (Anthropic) |
| URL | https://code.claude.com/docs |
| Licence | Proprietary (Anthropic commercial terms). Nothing copied verbatim. |
| Version / date | Docs read 2026-11-30 reference Claude Code up to v2.1.317. |
| Accessed | 2026-11-30 |

## What it is

Anthropic's coding agent CLI. For a fleet, four parts matter:

1. **Headless / Agent SDK CLI** — `claude -p "<task>"` runs non-interactively; same loop is available as Python and
   TypeScript Agent SDK packages.
2. **Subagents** — helper agents spawned inside one session (own context, result returns to caller).
3. **Agent teams** — experimental: one lead session spawns several full Claude Code "teammates" with a shared task
   list and mailboxes.
4. **Claude Code on the web / `--cloud`** — Anthropic-hosted sessions (not evaluated here; not self-hostable).

## Architecture

**Headless.** `claude -p` exits 0/non-zero; `--output-format json|stream-json` (with `--verbose
--include-partial-messages`) gives events, `session_id`, `total_cost_usd`; `--json-schema` for structured output;
`--resume <session_id>` / `--continue` for multi-turn; `--allowedTools`, `--permission-mode auto|dontAsk|acceptEdits`,
`--permission-prompts none` (v2.1.259+) for unattended runs (anything that would prompt is denied); `--bare` skips
CLAUDE.md, hooks, plugins, MCP auto-discovery ("will become the default for `-p`"); `--max-budget-usd`; SIGTERM →
exit 143. Retryable API errors are emitted as `system/api_retry` events.

**Agent teams** (docs page read in full). Enable with `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1`. A lead spawns
teammates (in-process, or split panes in tmux/iTerm2). Team config at `~/.claude/teams/{team}/config.json`, mailbox per
agent at `~/.claude/teams/{team}/inboxes/{agent}.json`, task list at `~/.claude/tasks/{team}/` (pending / in progress /
completed, dependencies, self-claim with file locking). Hooks `TeammateIdle`, `TaskCreated`, `TaskCompleted` can
enforce quality gates (exit 2 = reject with feedback). Limits: experimental; **teammates are not spawned in `-p` /
Agent SDK sessions**; one team per session; no nested teams; no resume of in-process teammates; task status can lag;
teammates inherit the lead's permission mode (including bypass); docs recommend 3–5 teammates and warn token use scales
linearly. Same-file edits overwrite each other — no worktree isolation by default.

So Claude Code's own multi-agent features are *interactive, single-session* tools, not a board-driven daemon. A fleet
needs an external dispatcher that starts many `claude -p` processes, each in its own git worktree.

## Agents and models (incl. custom base URL)

`ANTHROPIC_BASE_URL` points Claude Code at any gateway exposing the Anthropic Messages format (`/v1/messages`); a
gateway credential via `ANTHROPIC_AUTH_TOKEN`/`ANTHROPIC_API_KEY` or `apiKeyHelper`. mux already serves
`/v1/messages` and `/v1/messages/count_tokens`, so `ANTHROPIC_BASE_URL=http://127.0.0.1:7070` works. Caveats from the
gateway docs: "Anthropic … doesn't support routing Claude Code to non-Claude models through any gateway" (it works in
practice, but tool-use quality and features depend on the model and on mux forwarding headers like `anthropic-beta`);
setting only the base URL without a gateway credential keeps using the claude.ai subscription login; with a gateway
credential, subscription limits no longer apply and billing goes to whoever owns the upstream key. Bare mode does not
read OAuth/keychain — needs an API key or `apiKeyHelper`.

## Headless / remote / API surface

CLI (`-p`), Agent SDK (Python/TS) with `canUseTool` callbacks, hooks, MCP; GitHub Actions and GitLab CI integrations;
cross-session messaging; cloud sessions (Anthropic-hosted).

## Self-host on a Mac

The CLI runs locally on macOS; any number of processes, each in its own worktree. Model calls go to Anthropic or to a
gateway (mux).

## Pricing

Per-token API billing, or claude.ai Pro/Max subscription limits (subscription logins are for interactive personal use;
automated fleets on a subscription risk hitting limits — check current terms). Zero marginal API cost when routed to
local models through mux.

## Strengths

- Strongest agent harness when paired with Claude models; rich headless surface (stream-json, budgets, permission
  modes, structured output).
- Works with mux today via `/v1/messages`.
- Used as the default worker by Gas Town/Gas City, Sculptor, Terragon, symphony-cli, OpenHands ACP, Ruflo.

## Weaknesses and risks

- No built-in task-board dispatcher; agent teams are experimental and interactive-only.
- Proprietary; behaviour changes frequently (docs cite many version gates).
- Running non-Claude models through it is unsupported by Anthropic.
- Unattended `-p` without `--bare` runs project hooks and MCP servers from untrusted repos with no trust prompt.

## Fit for mux

The best *worker* for a mux-run fleet today: start `claude --bare -p … --output-format stream-json --permission-mode
auto --permission-prompts none` per ticket in a worktree, with `ANTHROPIC_BASE_URL` → mux. The dispatcher has to come
from elsewhere (Gas City, symphony-cli, OpenSymphony ACP, or mux itself).

## Sources

- https://code.claude.com/docs/en/headless.md
- https://code.claude.com/docs/en/agent-teams.md
- https://code.claude.com/docs/en/llm-gateway.md
- mux gateway routes: `server/src/api/gateway.ts` (`/v1/messages`, `/v1/messages/count_tokens`)
