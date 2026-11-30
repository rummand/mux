# Crystal → Nimbalyst (Stravu)

| | |
|---|---|
| Products | **Crystal** (deprecated) and its successor **Nimbalyst** |
| URLs | https://github.com/stravu/crystal · https://nimbalyst.com · https://github.com/Nimbalyst/nimbalyst |
| Licence | Crystal: MIT (Copyright (c) 2024 Stravu). Nimbalyst: MIT (Copyright (c) 2024-2026 Nimbalyst Inc.); the collaboration sync server (`wss://sync.nimbalyst.com`) is a separate, non-included project (`LICENSING.md`). |
| Version / date | Crystal 0.3.5, last commit 2026-02-26, README: "Deprecated: February 2026". Nimbalyst 0.84.5, 2026-11-27 (`CHANGELOG.md`, commit `ba5517c`, 2026-11-29). |
| Platforms | Nimbalyst: macOS, Windows, Linux (Electron); iOS (SwiftUI) and Android companion. |
| Price | Nimbalyst app free; Teams / Wiki Teams paid, free during beta. |
| Maturity | Nimbalyst 2.1k stars, 352 forks, 7,011 commits, 740 open issues (GitHub page, 2026-11-30). |
| Accessed | 2026-11-17 (Crystal clone), 2026-11-30 (Nimbalyst) |

## What it is

Crystal was an Electron app that ran several Claude Code / Codex sessions in git worktrees. Its README now just
redirects to Nimbalyst: "You can continue using Crystal, but we recommend moving to Nimbalyst." Do not adopt Crystal.

Nimbalyst is a broader "visual workspace" on top of Claude Code and Codex: agent sessions, worktree sessions, red/green
diffs, Markdown/Monaco/spreadsheet/Excalidraw/mockup editors, task trackers, a wiki, extensions, voice, mobile app.

## Architecture

- Agents are driven through SDKs/protocols, not raw terminals (`docs/AI_PROVIDER_TYPES.md`): Claude via
  `@anthropic-ai/claude-agent-sdk` (`claude-code` provider, UI "Claude Agent"), optional Claude Code CLI; Codex via the
  Codex app-server over stdio (ACP variant experimental); OpenCode via its local server/SDK; Copilot, Grok, Cursor via
  ACP/NDJSON. Chat-only providers: Anthropic, OpenAI, LM Studio.
- Worktrees: SQLite tables `worktrees` and `ai_sessions.worktree_id`; one worktree can host several sessions (`docs/WORKTREES.md`).
- Local-first files (Markdown/JSON/CSV in the repo); sync server for Teams.

## Agents and models (custom base URL)

- Keys are entered in **Settings > Application**; Nimbalyst "never reads those keys from environment variables".
- Claude: an "observation proxy" sits on the CLI's `ANTHROPIC_BASE_URL`; its upstream is the explicit Nimbalyst setting,
  else a **loopback** `ANTHROPIC_BASE_URL` from Claude's settings `env`, else Anthropic. "Non-loopback URLs are never
  followed." So `ANTHROPIC_BASE_URL=http://127.0.0.1:7070` in `~/.claude/settings.json` `env` should route to mux;
  a remote mux URL would not be followed from that file. Custom models via Claude settings `modelPicker.options`
  (ids `claude-code:custom/<model>`).
- LM Studio chat provider takes a server URL (any OpenAI-compatible URL? UNVERIFIED) — e.g. `http://127.0.0.1:7070/v1`.
- OpenCode: providers come from `opencode.json`, so mux can be added there.

## Headless / remote / API surface

Desktop GUI plus a `nim` CLI for task management and a mobile app (docs: `/docs/task-management/nim-cli/`,
`/docs/mobile/mobile-app/`). How the mobile app reaches the desktop (relay vs direct) and any headless/server mode:
UNVERIFIED — none documented in what I read.

## Install on macOS

DMG from https://nimbalyst.com/download/.

## Strengths

MIT, very active, explicit support for a loopback custom Anthropic base URL, rich document/visual tooling.

## Weaknesses and risks

GUI-first, no documented headless server; scope is wide (editors, wiki, teams) rather than fleet orchestration;
Teams data goes through their sync server.

## Fit for mux

A good desk tool for the owner on the Mac with Claude routed to mux through the loopback rule, but not a fleet runtime
mux can host or drive over the network. Low fit for the "mux hosts a fleet" goal.

## Sources

- https://github.com/stravu/crystal (README, LICENSE, `docs/`), commit `1e18e0bc981225f75b5226f82a300fa741970c6f`
- https://github.com/Nimbalyst/nimbalyst (README, LICENSE, LICENSING.md, CHANGELOG.md, `docs/AI_PROVIDER_TYPES.md`, `docs/WORKTREES.md`), commit `ba5517c05cf1bf37a6729156f2935221600b9097`
- https://nimbalyst.com/docs/ · https://nimbalyst.com/docs/setup-nimbalyst/ai-provider-setup-and-notifications/
- Verbatim copies: `sources/crystal/`, `sources/nimbalyst/`
