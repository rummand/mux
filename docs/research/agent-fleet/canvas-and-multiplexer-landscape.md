# Many agents on one screen: the rest of the landscape (Nov 2026)

Accessed 2026-11-17 to 2026-11-30. Short notes on tools in the "canvas / terminal multiplexer for agents" and "remote
supervision" categories that did not get a full page. Items marked UNVERIFIED come from search results or third-party
listings, not from the product's own site or repo.

## Canvas-style apps (Symvibe's direct competitors)

| Tool | What | Licence | Notes |
|---|---|---|---|
| **Symvibe** | Native macOS infinite board of agent terminals | Proprietary | Full page: `symvibe.md` |
| **Maestri** | Native macOS (Swift) infinite canvas for coding agents | UNVERIFIED (closed) | Setapp listing shows v0.26.2, macOS 26.2+; Product Hunt reviews mention lost work and high RAM. maestri.app currently a placeholder. UNVERIFIED |
| **TermCanvas** (blueberrycongee/termcanvas) | Open-source canvas of terminals for Claude Code, Codex, Kimi, Gemini, OpenCode; macOS/Linux/Windows | UNVERIFIED | From README via jsDelivr search result |
| **OpenCove** (DeadWaveWave/opencove) | Electron canvas for Claude Code, Codex, terminals, tasks, notes | MIT per search result, UNVERIFIED | macOS builds not signed/notarized |
| **Cate** (0-AI-UG/cate) | Electron "IDE on freeform space": editors, terminals, browsers, agents | UNVERIFIED | Homebrew install |
| **AgentGrid** | Canvas workspace of terminals, browsers, notes, git | UNVERIFIED | Product Hunt only |

None of these advertises a headless/remote mode; all are desk-side GUIs.

## Terminal multiplexers and session managers

| Tool | Remote / headless | Page |
|---|---|---|
| **cmux** (Ghostty-based, GPL) | CLI + socket API, `cmux-tui` headless daemon, iOS beta | `cmux.md` |
| **Agent of Empires** (tmux, MIT) | Web dashboard + PWA push, HTTP API, MCP | `agent-of-empires.md` |
| **Warp** | Agent panel locally; Oz for cloud agents | `warp.md` |
| **tmux** itself | Persistent sessions over SSH; the substrate AoE and others build on | — |
| **Zellij** | cmux has a `docs/local-zellij.md` integration note; no Zellij-native agent manager found worth a page (UNVERIFIED gap) | — |
| claude-squad, Crystal, Superset, vibe-kanban, Orca, Symphony | Covered by other researchers in this directory | — |

## Remote / mobile supervision

| Tool | Works with mux base URL? | Page |
|---|---|---|
| **Happy** (MIT, self-hostable relay) | Yes (`--claude-env ANTHROPIC_BASE_URL=…`) | `happy.md` |
| **Claude Code Remote Control** | **No** — disabled when `ANTHROPIC_BASE_URL` is not api.anthropic.com | `claude-code-remote-control.md` |
| **Codex in ChatGPT mobile** | UNVERIFIED | `codex-remote.md` |
| **cmux iOS** | Yes (it is a terminal) | `cmux.md` |
| **AoE web dashboard** | Yes (env injection) | `agent-of-empires.md` |
| **Omnara** (pivoted to managed agent platform) | Yes (custom provider configs) | `omnara.md` |

## Sources

- https://www.producthunt.com/products/maestri · https://setapp.com/de/apps/maestri · https://www.maestri.app/
- https://cdn.jsdelivr.net/gh/blueberrycongee/termcanvas@main/README.md
- https://github.com/Jevari/opencove · https://raw.githubusercontent.com/DeadWaveWave/opencove/main/README.md
- https://github.com/0-AI-UG/cate
- https://www.producthunt.com/p/agentgrid
- https://www.producthunt.com/products/maestri/alternatives
