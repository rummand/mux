# Claude Code Remote Control (and Claude Code on the web)

| | |
|---|---|
| Name | Claude Code Remote Control (`claude remote-control`, `claude --remote-control`, `/remote-control`) |
| URL | https://code.claude.com/docs/en/remote-control |
| Licence | Claude Code is proprietary (Anthropic Commercial Terms / consumer terms). Docs not openly licensed: nothing copied verbatim |
| Version / date | Feature present across Claude Code v2.1.2xx–v2.1.32x per the docs' version notes (latest referenced: v2.1.324) |
| Platforms | Any OS that runs Claude Code; clients: claude.ai/code in a browser, Claude iOS/Android apps, Claude Desktop |
| Price | Included in Pro, Max, Ultra, Team, Enterprise. **API keys are not supported** |
| Accessed | 2026-11-30 |

## What it is

Anthropic's official way to watch and steer a Claude Code session running on your own machine from a phone or browser.
Claude keeps running locally (filesystem, MCP servers, tools stay local); the conversation, subagents and workflows sync
to claude.ai/code and the Claude app. Attach photos/files from the phone; approve permission prompts remotely.

## Architecture

- The local `claude` process makes **outbound HTTPS only**, registers with the Anthropic API and polls; no inbound ports.
- **Server mode** `claude remote-control` serves many sessions from one process: `--spawn same-dir|worktree|session`,
  `--capacity N` (default 32), session resume for ~4 hours after stop (`--continue`, `--session-id`).
- Interactive mode `claude --remote-control` / `/rc`; can be set to auto-connect for all sessions in `/config`.
- Server mode exits after ~10 minutes without network; the process must keep running (docs suggest tmux/screen on remote
  hosts).

## Agents and models (incl. custom base URL)

Claude Code only. **Not available when `ANTHROPIC_BASE_URL` points at a host other than api.anthropic.com** ("such as an
LLM gateway or proxy. Unset the variable to use Remote Control"), nor with Bedrock/Vertex/Foundry, an enterprise Claude
apps gateway, `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` or `CLAUDE_CODE_DISABLE_FEATURE_FLAGS`. Requires a claude.ai
subscription login.

## Headless / remote / API surface

Server mode is effectively headless (a terminal process; first run needs an interactive "Enable Remote Control? (y/n)"
and workspace-trust confirmation — non-TTY runs fail with `Workspace not trusted`). Clients are Anthropic's web and
mobile apps; no third-party API. Can be disabled with `disableRemoteControl`. ZDR/HIPAA orgs cannot use it.

## Install on macOS

`claude` (installed and logged in with a subscription) → `cd repo && claude remote-control` → scan the QR code.

## Strengths

- Official, polished, free with a subscription; many concurrent sessions per server; worktree spawning.
- No ports, works through NAT; reconnects after sleep.

## Weaknesses and risks

- **Incompatible with mux**: sessions whose model traffic goes to mux (`ANTHROPIC_BASE_URL`) cannot use it.
- Claude Code only; subscription login required (Keychain access under launchd is a known pain, see `happy.md`).
- Session content transits Anthropic's servers.

## Fit for mux

Useful only for agents that use the owner's Anthropic subscription directly, not for agents routed through mux. For
mux-routed Claude Code, use Happy, cmux iOS or AoE's dashboard instead.

## Sources

- https://code.claude.com/docs/en/remote-control
- https://code.claude.com/docs/en/llm-gateway (linked from the requirements)
