# Agent of Empires (aoe)

| | |
|---|---|
| Name | Agent of Empires (`aoe`), supported by Mozilla.ai |
| URL | https://www.agent-of-empires.com/ · https://github.com/agent-of-empires/agent-of-empires (was njbrake/agent-of-empires; old URL still resolves) |
| Licence | **MIT** (`LICENSE`, © 2026 Nathan Brake); one file Apache-2.0 (herdr-derived, see THIRD_PARTY_NOTICES.md) |
| Version / date | `CHANGELOG.md` at clone: 1.24.0, 2026-11-15. Repo tags show v1.26.0 by 2026-11-30 (date UNVERIFIED). Clone at commit `61894f09` (2026-11-17) |
| Platforms | Linux and macOS (needs tmux); Windows via WSL2 only |
| Price | Free |
| Accessed | 2026-11-17 (repo), 2026-11-30 (tags) |

## What it is

A session manager for AI coding agents. Each agent runs in its own **tmux** session, so agents keep running when the TUI,
SSH connection or terminal goes away. Around tmux it adds agent-aware status detection (hooks plus pane reading), git
worktrees and multi-repo workspaces, optional sandboxing (Docker, Podman, Apple Containers), diff review, profiles, repo
hooks, custom agent commands, and four surfaces: **TUI, web dashboard (with a phone-friendly "structured" view), CLI and
HTTP API**, plus an MCP server so one agent can drive others.

Supported agents (docs/index.md): Claude Code, OpenCode, Mistral Vibe, Codex CLI, Gemini CLI, Antigravity CLI, Cursor
CLI, Copilot CLI, Pi, Oh My Pi, Factory Droid, Hermes, Kiro CLI, Qwen Code, Kimi Code, Prime Agent; `aoe agents` lists
what is installed. Custom agent commands are allowed.

## Architecture

- Rust binary `aoe`. A **Daemon** owns sessions and serving; TUI, CLI and browser are clients. Terminal sessions are tmux
  sessions you can `tmux attach` to directly; "structured" sessions use persistent ACP workers.
- `aoe serve` starts the web dashboard (localhost by default). `aoe serve --daemon` backgrounds it. The docs have a
  section "Running under systemd or launchd": run foreground `aoe serve` from a service unit with no exposure flags.
- Status hooks are written into the agent's config (gated by a one-time approval, `aoe hooks approve`).
- Opt-in, anonymous telemetry, off by default, honours `DO_NOT_TRACK`.

## Agents and models (incl. custom base URL)

AoE launches the agent CLIs; models come from their config. AoE has explicit env injection:

- Top-level `environment = ["ANTHROPIC_BASE_URL=http://127.0.0.1:7070", "OPENAI_BASE_URL=http://127.0.0.1:7070/v1"]`
  injects into every host session (grammar: `KEY=value`, `KEY=$VAR`, bare `KEY` passthrough), per profile too.
- `sandbox.environment` for containerised sessions (inside a container, `127.0.0.1` is the container, so use the
  Mac's host address for mux).
- `agent_config_dir` per agent sets `CLAUDE_CONFIG_DIR` / `CODEX_HOME` / `OPENCODE_CONFIG_DIR`, so a "mux" config dir
  can hold the base URL settings.
- Values are exported from a mode-0600 launch script, so they stay out of `ps`.

## Headless / remote / API surface

- `aoe serve` web dashboard: `--host 0.0.0.0` for LAN/VPN (plain HTTP peers get 426 unless
  `--dangerously-allow-plaintext-remote`), `--remote` over HTTPS via **Tailscale Funnel** (public internet!) or a
  Cloudflare tunnel, `--read-only` monitoring mode. Token auth by default, optional passphrase, rate-limited auth
  (15-minute lockout).
- **Web push** to iPhone (PWA on Home Screen, iOS 16.4+) for waiting/idle/error/approval/question events; needs a stable
  HTTPS origin (Funnel or named Cloudflare tunnel).
- HTTP API (docs/api.md) and CLI (`aoe add --cmd claude`, `aoe list --json`, ...).
- MCP over Streamable HTTP at `/mcp` on loopback with bearer token (`docs/guides/mcp-control.md`).

## Install on macOS

```sh
brew install aoe            # needs tmux: brew install tmux
aoe                         # TUI
aoe add --cmd claude        # a session running Claude Code
aoe serve                   # web dashboard on localhost
```

## Strengths

- MIT, active (releases every few days in Nov 2026), backed by Mozilla.ai.
- tmux persistence means agents survive client crashes; documented launchd/systemd operation.
- Every surface the owner needs: CLI, HTTP API, MCP, web dashboard usable on a phone, push notifications.
- First-class env injection and per-agent config dirs make pointing a fleet at mux simple.
- Sandboxing with Apple Containers on the Mac.

## Weaknesses and risks

- `--remote` prefers **Tailscale Funnel**, which publishes the dashboard on the public internet (token/passphrase
  protected). For a tailnet-only setup, keep `aoe serve` on loopback and put `tailscale serve` (not funnel) in front;
  AoE refuses Funnel when port 443 already has tailnet-only Serve config. Whether its web push works under a
  tailnet-only `*.ts.net` HTTPS origin is UNVERIFIED (it should: it needs only a stable HTTPS origin).
- Forwarding the host environment (`inherit_host_environment`) widens what agents can read; leave off.
- Large, fast-changing docs (the daemon/serve docs are dense); breaking changes plausible.
- Not a visual canvas; the TUI and dashboard are list/terminal views.

## Fit for mux

The best open-source match for "mux hosts a fleet on the Mac, supervised from anywhere": run `aoe serve` under launchd
on loopback, inject mux base URLs via `environment`, expose with `tailscale serve` to the tailnet, and use the dashboard
PWA on the phone. The MCP endpoint lets a mux-side agent create and steer sessions.

## Sources

- https://github.com/agent-of-empires/agent-of-empires (README.md, LICENSE, CHANGELOG.md, docs/)
- https://www.agent-of-empires.com/docs/ (linked; repo docs read instead)
- Verbatim docs copy: `sources/agent-of-empires/` (MIT)
