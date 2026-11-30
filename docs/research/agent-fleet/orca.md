# Orca

| | |
|---|---|
| Product | Orca, "The AI Orchestrator for 100x builders" (repo description: "Orca lets you run a fleet of bots with your own subscription") |
| Vendor | stablyai (copyright holder in LICENSE: Lovecast Inc.) |
| URL | https://orca.dev · https://github.com/stablyai/orca |
| Licence | MIT (read from `LICENSE`, commit `8cb3a9d`). Covers the desktop app, CLI, mobile app source and the relay in `cloud/`. Production relay/push deployment config lives in a private repo (`stablyai/orca-cloud`). |
| Version / date | `package.json` 1.4.214 at commit `8cb3a9d` (2026-11-17). GitHub releases page on 2026-11-30 shows v1.4.284 (30 Nov 2026); several releases a day. |
| Platforms | macOS (arm64 + x64 DMG, Homebrew cask), Windows, Linux (AppImage, .deb, AUR, server-only tarball). iOS and Android companion apps. |
| Price | Free. No paid tier found in the docs. Cloud VMs are "bring your own provider"; Orca does not sell hosting. |
| Accessed | 2026-11-17 (clone), re-checked 2026-11-30 |

## What it is

An Electron desktop app (plus a headless server mode) that runs many CLI coding agents side by side, each in its own
git worktree, with terminals, a chat UI, a diff reviewer, a built-in browser, GitHub/GitLab/Bitbucket/Linear/Jira
task lists, and a CLI (`orca`) that both people and agents use to create worktrees, start workers and message them.
It is the most featureful and the most active of the worktree ADEs: 146k stars, 9.4k forks, 26.6k commits,
"5k+" open issues and 4.6k open PRs on the GitHub page (2026-11-30).

## Architecture

- **Process model.** Electron main process owns projects, worktrees and a PTY terminal host; the renderer is React.
  A separate Node runtime, **orcad**, can serve everything without a window (`orca serve`). On a packaged macOS app,
  `orca serve` uses the Electron app's server by default (needs a logged-in GUI session); `ORCA_SERVE_RUNTIME=orcad`
  forces the window-less Node server, which is what a Mac reached only over SSH needs.
- **Worktrees.** One `git worktree` + branch per workspace. Repo-level config in `orca.yaml` (setup/archive scripts,
  issue-command template, `environmentRecipes` for per-workspace VMs); local overrides under `.orca/`.
- **Agents.** Each agent is a process in a terminal ("the agent combobox just launches a process in a terminal").
  Deep integrations (Claude Code, Codex, Cursor, Antigravity, Pi, Droid, ZCode…) add hooks, status, usage tracking
  and account switching. Hooks talk back to the app through `{userData}/agent-hooks/endpoint.env`.
- **Orchestration.** `orca orchestration` keeps runs, tasks (`pending/ready/dispatched/completed/failed/blocked`),
  dispatches and mailboxes; a coordinator agent splits work and starts workers in child worktrees
  (`orca orchestration worker-start --task <id> --worktree new-child --agent codex`).
- **Remote.** Four "ways to run": local; SSH targets (agents + `git worktree` on the remote host, UI local);
  **Remote Orca Server** (a machine runs the whole runtime, clients pair to it); per-workspace Cloud VMs from a recipe
  (Vercel Sandbox, Fly, Modal, Docker, SSH — your account).
- **Mobile.** Phones pair either directly (LAN/Tailscale, default port **6768**) or through **Orca Relay**
  (`relay.onorca.dev`, regional cells `*.relay.onorca.dev`, sign-in at `login.onorca.dev`). Relay code is in `cloud/`
  (MIT); hosts authenticate with an X25519 key. Push goes through Orca's APNs/FCM gateway.
- **Storage.** Settings and state in the Electron user-data dir (overridable with `ORCA_USER_DATA_PATH`),
  keybindings in `~/.orca/keybindings.json`, hooks in `~/.orca/agent-hooks`. Exact layout of the data dir: UNVERIFIED.
- **Telemetry.** Anonymous product telemetry in packaged builds; off with `DO_NOT_TRACK=1` or
  `ORCA_TELEMETRY_DISABLED=1`.

## Agents and models

Supported out of the box (docs `agents/supported.mdx`): Claude Code (+ Claude Agent Teams), Codex, Grok, GitHub Copilot
CLI, OpenCode, Pi, OMP, Prime Agent, Gemini, Antigravity, Ante, **Aider**, Goose, Amp, Kilocode, Kiro, Crush, Auggie,
Autohand, Cline, CodeBuddy, Codebuff, Freebuff, Command Code, Muse, DeepSeek Harness, ZCode, Continue, Cursor CLI,
Devin, Droid, Kimi, Mistral Vibe, MiniMax, Qwen Code, Rovo Dev, Hermes, OpenClaw, Trae — "+ any CLI agent".

Model choice: Orca does not proxy model calls. Each agent uses its own config/login. Per-launch overrides:
`orca orchestration worker-start … --agent claude --model <id> --effort high` (opaque model IDs for Claude, Codex,
Cursor, Antigravity, Grok, Muse, Pi). Accounts: `orca account add --agent claude|codex`, `orca account select`.

**Custom base URL (mux).** Orca has no provider setting of its own; you point the agent at mux:
- **Settings → Agents → <agent> → arguments / environment** holds per-agent launch args and env vars (docs:
  "edit that agent's default arguments or environment in Settings"). Put `ANTHROPIC_BASE_URL` etc. there.
- Claude Code → mux: `ANTHROPIC_BASE_URL=http://127.0.0.1:7070` (no `/v1`; Claude Code appends `/v1/messages`),
  `ANTHROPIC_AUTH_TOKEN=mux-sk-…`, `ANTHROPIC_API_KEY=` (empty), plus `ANTHROPIC_MODEL` /
  `ANTHROPIC_DEFAULT_*_MODEL` set to mux route names. Orca's own source lists `ANTHROPIC_BASE_URL` among the env
  vars it recognises for usage accounting (`src/main/runtime/agent-session/installation/usage-limit-account-usage.ts`).
- OpenCode / Aider / Goose / Crush / Qwen Code take an OpenAI-compatible base URL in their own config →
  `http://127.0.0.1:7070/v1`.
- **Codex: needs `/v1/responses`.** Current Codex rejects `wire_api = "chat"` (`codex-rs/model-provider-info/src/lib.rs`:
  `"chat" => Err(CHAT_WIRE_API_REMOVED_ERROR)`, checked on openai/codex `59ac39a`, 2026-11-17). mux's README lists
  `/v1/chat/completions` and `/v1/messages` but no `/v1/responses`, so Codex cannot use mux until mux adds a
  Responses endpoint.
- The `orca serve service install` LaunchAgent sets only `PATH` and `ORCA_USER_DATA_PATH` in its environment
  (`src/cli/runtime/serve/supervision/serve-service-unit.ts`), so provider env must come from Orca's per-agent
  settings, not from launchd.

Permissions: by default Orca pre-fills each agent's bypass flag for new launches (`--dangerously-skip-permissions`,
`--dangerously-bypass-approvals-and-sandbox`, `--yolo`…). Switch to **Manual** in Settings → Agents → Agent
Permissions. The docs say plainly: "A worktree is an isolated checkout, not a security sandbox."

## Headless / remote / API surface

- **`orca serve`** — headless runtime. Flags: `--pairing-address <ip|host>`, `--bind <ip>`, `--port 6768`,
  `--mobile-pairing`, `--allow-public` / `--refuse-public`, `--supervise`, `--recipe-json`. Refuses public client
  addresses by default. Prints a pairing URL; one revocable token per paired client.
- **`orca serve service install [--port] [--bind] [--pairing-address] [--allow-public|--refuse-public] [--command] [--dry-run]`**, `status`, `uninstall` — runs `orca serve --supervise --no-pairing`; on macOS writes
  `~/Library/LaunchAgents/<label>.plist` and runs `launchctl bootstrap gui/<uid>`; logs to
  `~/Library/Logs/Orca/<label>.log`; crash-loop brake. On Linux a systemd user unit `orca-serve.service`.
- **`orca pair [--mobile] --address <ip>`** — new pairing without restarting.
- **CLI** (`orca`, `orca-ide` on Linux), all with `--json`: `orca status`, `orca worktree create --repo id:<id>
  --name <n> --agent claude --prompt "…" --setup run|skip|inherit`, `orca worktree ps|rm|set`, `orca terminal
  list|read|send --text … --enter|wait --for tui-idle|create --command …`, `orca agent installed|list|show|read`,
  `orca orchestration run-create|task-create|worker-start|check|send`, `orca automations create --trigger daily
  --time 09:00 --prompt … --provider codex --repo id:<id>`, `orca account add|select|rm`, `orca skills install
  --skill orca-cli --skill orchestration`.
- **Clients**: another Orca desktop, a browser client served by the desktop app, iOS/Android apps.
- **MCP / skills**: agent skills (`npx skills add https://github.com/stablyai/orca --skill orca-cli`); docs page
  "Skills registry & MCP" (`cli/skills.mdx`).
- **HTTP API**: the CLI talks to the runtime; a documented public REST API was not found. UNVERIFIED whether the
  runtime protocol is stable enough to call directly.

## Install on macOS

```bash
brew install --cask stablyai/orca/orca      # never bare `orca` (that is Plotly's cask)
# register the CLI: Settings → General → Orca CLI, then
orca status --json
# headless on the Mac Studio, reachable over Tailscale:
ORCA_SERVE_RUNTIME=orcad orca serve --pairing-address <tailscale-ip>      # foreground test
orca serve service install --port 6768 --bind <tailscale-ip> --pairing-address <tailscale-ip>   # LaunchAgent; runs `orca serve --supervise --no-pairing`
orca pair --address <tailscale-ip>                                        # pairing link (the service never logs one)
orca account add --agent claude                                           # agent logins live on the server
```

Install and log in each agent CLI (`claude`, `codex`, `opencode`…) on the Mac itself; logins on a laptop do not carry over.

## Strengths

- Covers the whole loop mux needs: parallel worktrees, many agents, orchestration with a coordinator, automations,
  review, and a headless server with a LaunchAgent installer and Tailscale-friendly pairing.
- MIT, including the relay; per-agent env/args make mux a drop-in model backend for Claude Code and OpenAI-compatible agents.
- Agent-facing CLI with `--json` everywhere: mux (or an agent) can script it.
- Mobile app works over plain Tailscale without Orca's cloud.

## Weaknesses and risks

- Release churn: 1.4.214 → 1.4.284 in under two weeks; "Remote Orca Servers are beta". Pin a version on the Mac.
- Very large surface (Electron + Chromium browser panes + mobile + relay + computer use) and a huge open issue/PR backlog.
- Yolo flags are on by default; agents run as the Mac user with full file and network access. No sandbox unless you
  use a per-workspace VM/Docker recipe.
- Pairing URL is a bearer credential; the docs say never to expose the port publicly.
- On macOS the default `orca serve` needs a GUI login; use `ORCA_SERVE_RUNTIME=orcad` for a truly headless host
  (no in-app updater then).
- Telemetry on by default.

## Fit for mux

Best candidate to *be* the fleet runtime on the Mac Studio, with mux as its model backend:

1. Run Orca as its own LaunchAgent next to `com.mux.server` (`orca serve service install --bind <tailscale-ip>`), bound to
   the Tailscale IP; the owner pairs laptop/phone with `orca pair`. The generated plist does not set
   `ORCA_SERVE_RUNTIME`, so on a packaged Mac app it uses the desktop app's server and needs the owner's GUI session
   logged in (as mux's own LaunchAgents do); for orcad, add `ORCA_SERVE_RUNTIME=orcad` to the plist by hand (UNVERIFIED
   that a reinstall keeps it — reinstalling rewrites the unit).
2. In Settings → Agents, give Claude Code `ANTHROPIC_BASE_URL=http://127.0.0.1:7070`, `ANTHROPIC_AUTH_TOKEN=<a mux
   key for a "fleet" tenant>`, and model names mapped to mux routes (`code`, `agent`…). Give OpenCode/Aider/Goose
   `http://127.0.0.1:7070/v1`. Use mux's per-key RPM/TPM and "max parallel" to cap the fleet.
3. mux can drive Orca from its own code with the CLI (`orca worktree create --agent … --prompt …`,
   `orca agent read`, `orca orchestration …`), since there is no documented REST API.
4. Gap to close in mux: `/v1/responses` for Codex.

## Sources

- https://github.com/stablyai/orca (README, LICENSE, `docs/site/content/docs/**`, `cloud/README.md`, `src/cli/server/serve-service.ts`, `src/cli/runtime/serve/supervision/serve-service-unit.ts`), commit `8cb3a9dc6f5e14ca4bde7b36ed920c0ab446ead9`
- https://github.com/stablyai/orca/releases (2026-11-30)
- https://orca.dev/docs/ways-to-run · https://orca.dev/docs/remote-servers · https://orca.dev/docs/cli/overview · https://orca.dev/docs/cli/reference · https://orca.dev/docs/cli/orchestration · https://orca.dev/docs/agents/supported · https://orca.dev/docs/mobile · https://orca.dev/docs/telemetry
- https://github.com/openai/codex `codex-rs/model-provider-info/src/lib.rs` (commit `59ac39a`)
- Verbatim copies: `sources/orca/`
