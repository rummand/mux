# Happy (Happy Coder)

| | |
|---|---|
| Name | Happy (happy.engineering), by slopus |
| URL | https://happy.engineering/ · https://github.com/slopus/happy · desktop: https://github.com/slopus/happy-desktop |
| Licence | **MIT** (`LICENSE`, © 2026 Happy Coder Contributors). happy-desktop and happy-agent are also MIT (LICENSE files read). Note `packages/happy-server` is described as private in the self-host package README, but it is in the MIT repo |
| Version / date | CLI `happy` on npm 1.2.7 (npm modified 2026-11-25); repo package 1.2.6 at clone `1d6d88c5` (2026-11-16); `happy-server-self-host` 1.1.11 |
| Platforms | CLI: macOS/Linux/Windows (Node). Apps: iOS, Android, web (app.happy.engineering), desktop (macOS/Windows/Linux) |
| Price | Free and open source; paid voice (20 free minutes, then "pro", enforced in the phone app via RevenueCat; 2 h/30 days hard cap) |
| Accessed | 2026-11-17 (repo), 2026-11-30 (npm, desktop licence) |

## What it is

A mobile/web/desktop client for coding agents running on your own machine. You start sessions with `happy` (Claude
Code) or `happy codex` / `happy agy` (Antigravity/Gemini) / `happy acp <agent>` (any ACP agent, e.g. OpenCode) instead
of the bare CLI. The session streams, end-to-end encrypted, through a relay server to the phone, where you read, type,
approve permissions and get push notifications. Sessions can be shared with another person ("multiplayer"). The newer
desktop app + "Happy Harness/Agent" runtime adds multi-model sessions and teams.

## Architecture

- **happy-cli** wraps Claude Code (via the Claude Agent SDK) and Codex; a **daemon** (`happy daemon start`, auto-started
  by `happy`) keeps machine state and can **spawn new sessions from the phone** while you are away.
- **happy-server** (Fastify + Socket.IO, Postgres, Redis, S3; Rust port `happy-server-rs` in the Docker image) relays
  encrypted blobs. Default relay is Happy's hosted one; **self-host** with `npm i -g happy happy-server-self-host &&
  happy server` (embedded PGlite, local files, no Postgres/Redis/S3) — it writes `settings.serverUrl` so the CLI uses it;
  or set `HAPPY_SERVER_URL`.
- Push via a Cloudflare Worker to APNs/FCM (`happy-push-server`).
- Encryption: client-side encryption of session content (docs/encryption.md); server sees metadata.
- App analytics via PostHog, opt-out in Settings (PRIVACY.md).

## Agents and models (incl. custom base URL)

Explicitly supported: `happy --claude-env ANTHROPIC_BASE_URL=http://127.0.0.1:3456` "Use a custom API endpoint (e.g.,
claude-code-router)". So for mux: `happy --claude-env ANTHROPIC_BASE_URL=http://127.0.0.1:7070`. Codex reads its own
`config.toml` providers. ACP agents (OpenCode etc.) keep their own config. `happy connect` stores vendor API keys.

## Headless / remote / API surface

- Remote: phone/web/desktop clients through the relay (hosted or self-hosted); daemon spawns sessions remotely.
- CLI: `happy`, `happy daemon`, `happy notify` (push from scripts), `happy doctor`.
- HTTP/WebSocket API documented in `docs/api.md`, `docs/protocol.md` (for the relay; not a stable public automation API).
- **launchd caveat (from packages/happy-cli/README.md)**: the maintainers advise *against* a launchd LaunchAgent for the
  daemon on macOS, because it runs detached from the GUI login session and the bundled `claude-agent-sdk` cannot reach
  the Keychain ("Failed to authenticate. API Error: 401"). Workaround: export `CLAUDE_CODE_OAUTH_TOKEN` from
  `~/.claude/.credentials.json` yourself — or, for mux, use an API token for mux via `ANTHROPIC_BASE_URL` +
  `ANTHROPIC_AUTH_TOKEN`, which avoids the Keychain entirely (UNVERIFIED on the Mac).

## Install on macOS

```sh
npm install -g happy
happy                       # shows a QR code; scan with the Happy app
# optional self-hosted relay on the Mac:
npm install -g happy-server-self-host && happy server
```

## Strengths

- MIT across CLI, server, apps and desktop; self-hostable relay — the whole remote path can live on the Mac/tailnet.
- Native iOS/Android apps with push and E2E encryption; popular (App Store 4.9 from 1,000+ ratings per README badge).
- Explicit custom-endpoint flag for Claude; ACP support for other agents.
- Daemon can start sessions from the phone.

## Weaknesses and risks

- Wraps the agents (Agent SDK, not the stock TUI), so behaviour can lag Claude Code / Codex releases.
- Keychain problem under launchd (above).
- The hosted relay is a third party (metadata visible; content encrypted); self-hosting fixes this.
- PostHog analytics in the apps (opt-out). Voice uses ElevenLabs.
- Product direction is moving to the desktop app/Harness; the "original CLI" is now the legacy path.

## Fit for mux

Strong fit for phone supervision of agents on the Mac: run a self-hosted Happy relay on the Mac Studio (reachable over
Tailscale), start agents with `happy --claude-env ANTHROPIC_BASE_URL=http://127.0.0.1:7070`, steer from the phone. Run the
daemon from a GUI-session login item or shell init rather than a LaunchDaemon, or give it a mux token so it never needs
the Keychain. Unlike Claude Code Remote Control, it works when Claude Code points at a gateway.

## Sources

- https://github.com/slopus/happy (README.md, LICENSE, PRIVACY.md, docs/, packages/happy-cli/README.md, packages/happy-cli/src/index.ts help text, packages/happy-server-self-host/README.md)
- https://raw.githubusercontent.com/slopus/happy-desktop/HEAD/LICENSE
- https://raw.githubusercontent.com/slopus/happy-agent/HEAD/LICENSE
- https://www.npmjs.com/package/happy (via `npm view`)
- https://happy.engineering/
- https://apps.apple.com/us/app/happy-codex-claude-code-app/id6748571505
- Verbatim docs copy: `sources/happy/` (MIT)
