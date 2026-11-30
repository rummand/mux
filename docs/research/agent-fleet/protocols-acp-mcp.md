# Protocols for driving a coding-agent fleet: ACP, MCP, A2A, and the alternatives

How a host like mux can start, prompt, watch, approve and stop many different coding agents (Claude Code, Codex, Gemini
CLI, OpenCode, Goose, Qwen Code…) through one interface. Written 2026-11-17 (checked 2026-11-30) from the ACP repo
`agentclientprotocol/agent-client-protocol` @ `4aab69b` (2026-11-16, release 1.18.0 of 2026-11-14; docs copied under
`sources/acp/`) and the agents' own repos. **UNVERIFIED** marks claims not confirmed from a primary source.

## The short answer

- **ACP (Agent Client Protocol)** is the one protocol most coding agents now speak for *being driven*. It is JSON-RPC
  2.0 over the agent's stdio and was modelled on LSP. The client launches the agent as a subprocess, sends
  `initialize` → `session/new` → `session/prompt`, and receives a stream of `session/update` notifications (message
  chunks, tool calls with diffs, plans, usage/cost). It also answers `session/request_permission`. That is exactly a
  fleet supervisor's job. Apache-2.0, governed in its own GitHub org (no longer only Zed).
- **Who speaks it (from the ACP repo's agent list, 2026-11-16):** natively Gemini CLI (`--acp`, formerly
  `--experimental-acp`), OpenCode, Goose (`goose acp`), Qwen Code, Cursor CLI, GitHub Copilot CLI (public preview since
  2026-01-28), Kiro CLI, Junie, Cline, OpenHands, Factory Droid, Augment, Mistral Vibe, Kimi CLI, Docker cagent and
  ~40 more. **Through adapters:** Claude Code / Claude Agent SDK via `@agentclientprotocol/claude-agent-acp` (v0.113,
  formerly `zed-industries/claude-code-acp`), Codex CLI via `agentclientprotocol/codex-acp` (v2.12), Pi via `pi-acp`,
  Amp via `amp-acp`.
- **MCP** is the agent → tools side. ACP passes the host's MCP servers to the agent in `session/new`. A host that wants
  to give agents its own tools (mux search/read, the fleet's task board, "ask the supervisor") exposes them as an MCP
  server.
- **A2A** (Linux Foundation, Apache-2.0) is for delegating a *whole task* to an independent, often remote agent that
  works alone and returns artifacts. That makes it a poor fit for supervising a local coding agent turn by turn. Use
  it only if mux someday hands tasks to agents run by others.
- **Driving PTYs (tmux and the like)** is the universal fallback, and what most fleet UIs do today (Claude Squad, Agent
  of Empires, Superset, Orca terminals). It works with any agent but gives you only bytes: no structured permission
  requests, tool calls, diffs or cost. ACP gives you all of those. Use a PTY only when a human wants to attach live
  to an agent's TUI.
- **mux recommendation:** make mux an **ACP client** (one `AgentConnection` per agent process, stdio, v1 protocol;
  v2 is still a draft), with an MCP server for fleet tools, and point each agent's *model traffic* at mux's
  `/v1/messages` and `/v1/chat/completions` (and a future `/v1/responses` for Codex). Then mux sees both the control
  plane (ACP) and the data plane (LLM calls, already metered per `x-mux-trace-id`).

## ACP in detail

### Transport and lifecycle (v1, stable)

From `docs/protocol/v1/overview.mdx`, `transports.mdx`, `initialization.mdx`, `prompt-turn.mdx`:

- **stdio**: the client launches the agent as a subprocess. Newline-delimited JSON-RPC messages travel on
  stdin/stdout. stderr is free for logs. "Agents and clients SHOULD support stdio". Custom transports are allowed. A
  Streamable-HTTP / WebSocket remote transport is an RFD (`rfds/streamable-http-websocket-transport.mdx`), not yet
  standard. So today a remote mux reaches an agent by running the agent next to mux (on the Mac) and talking stdio.
  Railway would drive it through the Mac node, the same way mux already manages llama-servers.
- **Agent methods:** `initialize`, `authenticate`, `session/new`, `session/prompt`. Optional: `session/load`,
  `session/set_mode`, `logout`, plus newer `session/list`, `session/resume`, `session/close`, `session/delete`,
  `session/set_config_option` (model, effort, speed…). Notification: `session/cancel`.
- **Client methods (the host implements these):** `session/request_permission` (**baseline, required**). Optional,
  behind capabilities: `fs/read_text_file`, `fs/write_text_file` (the agent edits through the host, so the host can
  see unsaved buffers or veto writes), `terminal/create|output|wait_for_exit|kill|release` (the agent runs commands
  *in the host's terminals*, so the host decides where and how they run, e.g. inside a container), and
  `elicitation/create` (structured questions to the user).
- **Updates the agent streams** (`session/update`): `user_message_chunk`, `agent_message_chunk`,
  `agent_thought_chunk`, `tool_call` / `tool_call_update` (kind read/edit/execute/fetch…, status, locations, content
  including **diffs**), `plan` (todo list), `available_commands_update` (slash commands), `current_mode_update`,
  `config_option_update`, `session_info_update`, and **`usage_update`** (context-window use and cumulative cost).
- **Permission options** carry a `kind`: `allow_once`, `allow_always`, `reject_once`, `reject_always`. The spec says
  clients SHOULD show commands and paths in full and treat `title` as agent-authored text. That matters for prompt
  injection: the title is not trustworthy.
- **Cancellation:** `session/cancel`. The agent must stop, reply to pending requests and end the turn with stop reason
  `cancelled`. Plus `$/cancel_request` for individual requests. Killing the subprocess is the hard stop.

### v2 (draft) and what changes

`docs/protocol/v2/migration.mdx`: v2 is "a consolidation release" and "still labeled draft". The changes: the
`session/prompt` response only *acknowledges*, and progress and the stop reason arrive as `state_update`
(`running` / `idle` / `requires_action`). Updates become upserts by id. **Client fs/ and terminal/ methods are
removed**: a host that wants its own tools must expose them as MCP. Modes become config options. `session/load` is
replaced by `session/resume` with `replayFrom`, and `session/list` and `session/close` become required. Background
work and subagents are added (1.15–1.18 unstable). Advice from the spec: negotiate per connection and keep v1.
**For mux: implement v1 now and design the session model like v2** (state machine idle/running/requires_action,
upsert by id), because that is also what a fleet dashboard needs.

### RFDs that matter to mux

- **`rfds/custom-llm-endpoint.mdx` "Configurable LLM Providers"**: `providers/list`, `providers/set` and
  `providers/disable`, so a *client routes the agent's LLM traffic through its own gateway*. The motivation names
  "Enterprise deployments… internal gateways for compliance, logging, and cost controls" and "Self-hosted models".
  This is mux's exact use. Until it ships, set base URLs per agent with env vars (`ANTHROPIC_BASE_URL`,
  `OPENAI_BASE_URL`, Codex `model_providers`, OpenCode/Goose provider config).
- **`rfds/proxy-chains.mdx`** (`proxy/initialize`, `proxy/successor`, unstable in 1.15): an ACP proxy sits between
  client and agent and can rewrite or observe traffic. mux could be such a proxy for an editor's agent session.
- **`rfds/mcp-over-acp.mdx`**: the host's MCP tools travel over the ACP connection itself, with no separate server
  process.
- **`rfds/session-usage.mdx`, `end-turn-token-usage.mdx`**: token and cost reporting per turn.
- **ACP Registry** (`agentclientprotocol/registry`): a curated list of agents (with auth support) that a client can
  install. mux could offer "add agent" from it.

### What a host (mux) must implement to drive agents over ACP

1. **Process supervisor:** spawn `claude-agent-acp`, `codex-acp`, `gemini --acp`, `opencode acp`, `goose acp`,
   `qwen --acp` … each in its worktree, optionally under `srt` or inside an Apple `container` VM
   (`container exec -i agent-03 gemini --acp` works as an stdio pipe). Keep env minimal (base URL → mux, a per-agent
   mux key, `x-mux-trace-id` via env if the agent forwards headers).
2. **JSON-RPC peer** over stdio (the official TypeScript library `@agentclientprotocol/sdk`, also Rust, Python,
   Kotlin and Java; see `docs/libraries/`). mux's server is TypeScript, so use the TS SDK,
   `npm install @agentclientprotocol/sdk` (`docs/libraries/typescript.mdx`).
3. **`session/request_permission` → a human approval queue** on the dashboard (and push to the phone), with policy
   rules that auto-answer (e.g. allow `read` kinds, ask for `execute` outside an allow-list, always ask for network
   fetches to unknown hosts). A timeout answers with reject.
4. **Store the update stream** per session (messages, tool calls, diffs, plans, usage) in mux's DB and link it to the
   LLM-call trace of the same run. This becomes the "Agents" page, live.
5. **Optional fs/terminal capabilities:** offering `terminal/*` lets mux run every agent command in the agent's
   container, which is useful when the agent itself runs on the host. Remember v2 drops these.
6. **An MCP server for fleet tools** handed to every session in `session/new.mcpServers`: `fleet.claim_task`,
   `fleet.report`, `fleet.ask_human`, `mux.search`, `mux.read`.
7. **Cancel and kill:** `session/cancel` first, then SIGINT, then SIGTERM or `container stop`.

### Agent entry points (as checked)

| Agent | ACP entry | Source |
|---|---|---|
| Claude Code (Agent SDK) | `npx @agentclientprotocol/claude-agent-acp` (adapter, Apache-2.0, v0.113.0). Supports permission requests, diffs, plans, terminals, client MCP servers, subagent transcripts | repo README @ 0073280 |
| Codex CLI | `codex-acp` adapter (agentclientprotocol/codex-acp v2.12.1). Codex's own **app-server** (JSON-RPC: `thread/*`, `item/commandExecution/requestApproval`…) is the richer native API used by OpenAI's IDE extension | ACP agents list; codex-rs/app-server/README.md |
| Gemini CLI | `gemini --acp` (11 hits in source/docs; `--experimental-acp` remains as the older flag) | google-gemini/gemini-cli clone |
| OpenCode | `opencode acp` | anomalyco/opencode source (packages/) |
| Goose | `goose acp` ("automatically invoked by ACP-compatible clients") | block/goose docs/guides/goose-cli-commands.md |
| Qwen Code | `qwen --acp` (older `--experimental-acp`); `acpx` lets other agents delegate to it | QwenLM/qwen-code README |
| Copilot CLI, Cursor CLI, Kiro, Junie, Cline, OpenHands, Mistral Vibe, Kimi | native | ACP `docs/get-started/agents.mdx` |

### ACP vs driving terminals (PTYs) vs vendor SDKs

| | ACP | PTY / tmux | Vendor headless (`claude -p --output-format stream-json`, `codex exec --json`, Codex app-server) |
|---|---|---|---|
| Works with | ~50 agents, some through adapters | anything with a TUI | one vendor each |
| Structured events | messages, tool calls, diffs, plans, usage, permissions | none (screen-scrape) | rich, but a different schema per vendor |
| Human approval | `session/request_permission` round-trip | type "y" into the TUI | Claude: `--permission-prompt-tool` (MCP) or SDK `canUseTool`. Codex app-server: `requestApproval` |
| Multi-turn | sessions, resume, list | the TUI's own | `--resume <id>` / threads |
| Live human takeover | not really (a client UI is needed) | `tmux attach` | `claude --resume` in a terminal |
| Cost | `usage_update` (if the agent reports it) | none | Claude `total_cost_usd`; Codex OTel |

Practical blend: **ACP as the control plane for every agent.** Keep a tmux/PTY "attach" for humans who want to watch a
TUI (the PTY runs the *same* agent session resumed, e.g. `claude --resume <id>`). Use vendor-specific APIs only where
ACP adapters lag (e.g. Codex app-server's human-command checkpoints).

## MCP (agent → tools)

- Spec revisions are dated (`2025-06-18`, `2025-11-25`; a `2026-07-28` revision is referenced as a feature flag
  `mcp_2026_07_28` in Codex's app-server README, so its contents are UNVERIFIED here). The transports are stdio and
  Streamable HTTP, with OAuth for remote servers, elicitation, structured tool output, and long-running "tasks".
- In a fleet, MCP carries: (1) the host's fleet tools; (2) third-party tools (GitHub, issue trackers). These are the
  **prompt-injection entry points**, so put them behind the egress proxy and give them read-only scopes. (3)
  container-use's environment tools.
- Claude Code runs local MCP servers **outside** its sandbox. Wrap them with `srt` (the sandbox-runtime README shows
  exactly this for `.mcp.json`).

## A2A (agent → agent)

`a2aproject/A2A` (Apache-2.0, Linux Foundation). Agents publish an **Agent Card** (skills, endpoint, auth), and clients
send **tasks** that run to completion with streaming status and **artifacts**. ACP's own "related protocols" page says:
"Use ACP when a program drives an Agent and stays involved during each turn. Use A2A when an agent hands a task to
another agent, often one run by a different party." IBM's older "Agent Communication Protocol" (also "ACP") merged
into A2A and was archived in August 2025. Don't confuse the two. For mux: A2A could be the *outer* face ("submit a
task to the Mac Studio fleet" from Railway or another org), with ACP inside.

## How mux could drive different agents through one protocol

```
owner (phone / dashboard over Tailscale)  ──►  mux (Mac, launchd)  ── fleet supervisor
                                                 │  ACP client (stdio) ×N
                                                 ├──► claude-agent-acp ─► Claude Code SDK ─┐
                                                 ├──► codex-acp ────────► Codex ───────────┤  model calls
                                                 ├──► gemini --acp / opencode acp / goose ─┤  → mux /v1/* (metered,
                                                 │        (each in a worktree, under srt   │     x-mux-trace-id = session)
                                                 │         or inside an Apple container VM)┘
                                                 ├── MCP server: fleet.* + mux.search/read
                                                 └── egress decider for srt-proxy (per-agent allow-lists)
```

- One **session record** per ACP session: agent kind, worktree or branch, sandbox tier, trace id, status
  (idle/running/requires_action), budget, owner approvals.
- **Railway gateway**: holds the queue and the UI and forwards to the Mac node's admin API (as for models today).
  ACP never leaves the Mac.

## Sources

- agentclientprotocol/agent-client-protocol @ 4aab69b: `docs/protocol/v1/*.mdx`, `docs/protocol/v2/migration.mdx`,
  `docs/get-started/{agents,architecture,related-protocols,registry}.mdx`, `docs/rfds/*.mdx`, `CHANGELOG.md`.
  Copied verbatim under `sources/acp/`.
- zed-industries/claude-code-acp (now `@agentclientprotocol/claude-agent-acp`) @ 0073280: README.md. Tags via
  ls-remote (v0.113.0).
- agentclientprotocol/codex-acp: tags v2.12.1 (ls-remote). README not read (UNVERIFIED beyond the agent list).
- openai/codex @ 59ac39a: codex-rs/app-server/README.md.
- google-gemini/gemini-cli, block/goose, QwenLM/qwen-code clones in the research scratchpad (2026-11-17).
- Claude Code headless: <https://code.claude.com/docs/en/headless> (`--output-format stream-json`,
  `--permission-prompts none`, `--max-budget-usd`, `total_cost_usd`).
- A2A: `a2aproject/A2A` LICENSE (Apache-2.0). <https://a2a-protocol.org>.
