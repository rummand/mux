# Vibe Kanban

| | |
|---|---|
| Product | Vibe Kanban — kanban board + workspaces where coding agents run |
| URL | https://github.com/BloopAI/vibe-kanban · https://vibekanban.com/docs |
| Licence | Apache-2.0 (`LICENSE`) |
| Version / date | 0.1.46 (`package.json`, `npx-cli/package.json`), last commit 2026-11-15 (`3f095f0`) |
| Status | **Sunsetting.** Bloop (the company) is closing; announced 2026-04-10. Hosted services (cloud kanban, orgs, remote relay) ended after 30 days; "local workspaces will continue to function"; project to be "open source and community maintained". |
| Platforms | macOS, Linux, Windows (Rust server + web UI; Tauri desktop crate exists) |
| Price | Free (subscriptions terminated and refunded) |
| Maturity | 28.9k stars, 3.1k forks, 2,104 commits, 377 open issues (2026-11-30) |
| Accessed | 2026-11-17 (clone), 2026-11-30 (web) |

## What it is / architecture

`npx vibe-kanban` starts a Rust (axum) server with SQLite and a React web UI on `HOST` (default `127.0.0.1`) and `PORT`
(auto). Each workspace = git worktree (`crates/worktree-manager`) + terminal + dev server; agents are spawned by
`crates/executors` (some via ACP). Built-in MCP server (`crates/mcp`, `MCP_HOST`/`MCP_PORT`). Relay/tunnel crates for
the (now ended) cloud remote access.

## Agents and models

Claude Code, Codex, Gemini CLI, GitHub Copilot, Amp, Cursor, OpenCode, Droid, CCR (Claude Code Router), Qwen Code.
Variants in `profiles.json` (Settings → Agents), e.g. `{"executors":{"CLAUDE_CODE":{"ROUTER":{"CLAUDE_CODE":{"claude_code_router":true}}}}}`.
Executor configs have an `env` map (`crates/executors/src/command.rs`: `pub env: Option<HashMap<String,String>>`), so
`ANTHROPIC_BASE_URL=http://127.0.0.1:7070` can be set per variant (exact JSON key placement: UNVERIFIED, not in the docs).

## Headless / remote / API

Headless by design (a web server). Env: `HOST=0.0.0.0` / Tailscale IP, `PORT`, `VK_ALLOWED_ORIGINS` for reverse proxies,
`DISABLE_WORKTREE_CLEANUP`. REST API is internal (undocumented); MCP server lets agents create/update tasks. The docs'
"Remote Access" flow pairs via `cloud.vibekanban.com`, which is part of the shut-down hosted service.

## Install on macOS

```bash
HOST=127.0.0.1 PORT=7171 npx vibe-kanban
```

## Strengths / weaknesses

Apache-2.0, a web UI (no Electron needed), per-variant env, MCP. But the company is gone; maintenance is "community";
no auth on the local server (put it behind Tailscale/Caddy only); analytics via PostHog unless built without keys.

## Fit for mux

Technically the easiest to host as a launchd web service, but adopting an unmaintained product for a new fleet is a poor
bet. Worth reading as reference architecture (Rust executors, worktree manager, MCP task server). Low fit.

## Sources

- https://github.com/BloopAI/vibe-kanban (README.md, LICENSE, `docs/**`, `crates/executors/src/command.rs`), commit `3f095f0186f6e68d67143d38b02da2238f6524d8`
- https://www.vibekanban.com/blog/shutdown
- Verbatim copies: `sources/vibe-kanban/`
