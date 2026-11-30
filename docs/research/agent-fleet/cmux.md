# cmux

| | |
|---|---|
| Name | cmux (Manaflow, Inc.) |
| URL | https://cmux.com/ · https://github.com/manaflow-ai/cmux |
| Licence | Read from `LICENSE`: macOS app, iOS app, CLI and `cmux-tui` are **GPL-3.0-or-later**. Server parts (`web/`, `workers/*`, `services/iroh-relay-minter/`, `cmux-tui/relays/cloudflare-do/`) are **BUSL-1.1** (commercial licence needed for production use, including self-hosting). CLA required for contributions (`CLA.md`) |
| Version / date | macOS app 0.65.2 (2026-10-14, `CHANGELOG.md`; hotfix tags v0.65.2.1, v0.65.2.2 exist); `cmux-tui` tags up to cmux-tui-v0.9.11. Tags `v1.36.0`..`v1.38.1` also exist on the repo; which component they version is UNVERIFIED. Clone at commit `94d612f2` (2026-11-16) |
| Platforms | macOS app (native Swift/AppKit on libghostty); iOS app in beta (TestFlight "cmux BETA"); `cmux-tui` (Rust) on Unix incl. Linux |
| Price | Free tier (open-source terminal, local agents with your own keys). Pro $50/mo ($40/mo yearly) adds Cloud VMs and the iOS app; Max $200/mo; Team $60/user/mo; Enterprise custom (cmux.com/pricing, two page variants seen, one with a $15 "Plus") |
| Accessed | 2026-11-17 (repo), 2026-11-30 (pricing, iOS docs) |

## What it is

A Ghostty-based macOS terminal built for running many coding agents at once. It adds vertical tabs/workspaces with a
sidebar (git branch, PR status, cwd, listening ports, last notification), **notification rings** when an agent needs
input (OSC 9/99/777 sequences plus `cmux notify` wired into agent hooks), splits, a scriptable in-app browser (port of
agent-browser), `cmux claude-teams` (Claude Code teammates as native splits), SSH workspaces (`cmux ssh user@host`), and
a CLI + Unix-socket API to drive everything. The README calls it "a primitive, not a solution": any terminal agent works
(Claude Code, Codex, OpenCode, Gemini CLI, Aider, Goose, Amp, Cursor Agent, ...). Paid tiers add cmux Cloud VMs.

## Architecture

- **macOS app**: Swift/AppKit, renders with libghostty, reads your Ghostty config. Local control socket (modes and
  permissions in `CmuxSettings/SocketControlMode`; `allowAll` makes it world-accessible — avoid).
- **Agent hooks**: `cmux hooks setup [agent]` installs resume/status hooks for Claude Code (via a cmux Claude wrapper),
  Codex, Grok, OpenCode, Pi, Amp, Cursor CLI, Gemini, Rovo Dev, Copilot, CodeBuddy, Factory, Qoder. Session mappings live
  in `~/.cmuxterm/`. Secrets and API keys are dropped before a resume binding is stored.
- **Restart behaviour**: layout and agent conversations are restored via each agent's resume; live process state is
  not checkpointed (tmux, vim, shells reopen as plain terminals).
- **`cmux-tui`** (Rust, in the same repo): a tmux-like multiplexer with a **headless daemon**:
  `cmux-tui server start --session agents` (sockets at `$TMPDIR/cmux-tui-<uid>/<session>.sock`), `attach`,
  `machine-agent`. Remote access: Iroh, WebSocket (`--remote-ws 127.0.0.1:8443`, TLS via reverse proxy), or plain HTTP
  workspace API on loopback only (`--remote-http 127.0.0.1:8765`, bearer token in an owner-only file). Network clients
  enrol per device (`cmux-tui remote enroll create`, 5-minute single-device invite) and talk inside an end-to-end Noise
  session; revocable per device. `npx cmux server start --session dev --iroh` is the npm form.
- **iOS**: pairs with the Mac app (Settings > Mobile > "Enable iOS pairing", off by default). Auto-Connect (same cmux
  account), "Tailscale Only" (pair by code over the tailnet), or bring-your-own networking. Docs say terminal traffic is
  direct, not relayed; forwarded notification text goes via cmux servers and APNs unless "Hide content" is on. The Mac
  must stay awake with a workspace open.
- `docs/multi-machine-sessions.md` (draft, Oct 2026) designs "start Claude in ~/src/api on <machine>" across a user's
  own machines over Tailscale without opening ports — not shipped as of the clone.

## Agents and models (incl. custom base URL)

cmux is a terminal; it does not choose models. Agents read their normal env and config, so mux works the usual way:
`ANTHROPIC_BASE_URL=http://127.0.0.1:7070` for Claude Code, a Codex `model_providers` entry with
`base_url = "http://127.0.0.1:7070/v1"`, `OPENAI_BASE_URL` for OpenAI-compatible CLIs. Set them in the shell profile,
`~/.claude/settings.json` `env`, or per workspace command. Nothing in cmux blocks this.

## Headless / remote / API surface

The strongest of the terminal-style tools:

- `cmux` CLI and socket API (create workspaces/tabs/splits, send keys, open URLs, browser automation; `docs/cli-contract.md`).
- `cmux-tui server start` — durable headless sessions a launchd job could own, with authenticated remote clients.
- iOS app (beta, Pro/Founder's Edition) to attach to terminals and type from the phone, with push notifications.
- `cmux ssh` to drive agents on another host from the Mac app.

## Install on macOS

```sh
brew tap manaflow-ai/cmux
brew install --cask cmux
cmux hooks setup        # after installing the agent CLIs
```

(Or the DMG from cmux.com.) For headless use build or `npx cmux` the `cmux-tui` server.

## Strengths

- Open source (GPL) client with a real headless daemon, per-device auth, Noise encryption, and a loopback-only plain
  HTTP API — the right shape for a launchd service on the Mac Studio reached over Tailscale.
- Very active (CHANGELOG with dozens of entries per release; daily commits).
- Native notifications and resume for ~13 agents; works with any CLI agent and any base URL.
- iOS client with a Tailscale-only pairing mode.

## Weaknesses and risks

- Mixed licensing: self-hosting the BUSL server pieces (relay, presence, web) needs a commercial licence; GPL for the
  rest. Owner is non-commercial/research, but the relay is not needed if pairing over Tailscale.
- iOS app is beta/TestFlight and tied to a paid tier and a cmux account.
- Fast churn: version scheme unclear (0.65.x app vs v1.3x tags), large surface (cloud VMs, billing) mixed into the repo.
- A device enrolled to the daemon "can run arbitrary commands as that user" — workspaces are not isolation.
- Socket `allowAll` mode and plaintext `--remote-ws-insecure-bind` are footguns.

## Fit for mux

Good fit. On the Mac Studio: run `cmux-tui server start --session agents` under launchd (or the GUI app when someone is
at the desk), set agent env to mux's base URLs, and reach it over Tailscale with the cmux iOS app ("Tailscale Only") or
an enrolled `cmux-tui` client. Keep HTTP/WS listeners on loopback and front them with Tailscale Serve (tailnet-only), not
a public bind. Verify on the Mac that `cmux-tui` under launchd can reach agents' credentials (see the Keychain caveat in
`happy.md`).

## Sources

- https://github.com/manaflow-ai/cmux (README.md, LICENSE, CHANGELOG.md, docs/, cmux-tui/README.md, cmux-tui/docs/remote.md)
- https://cmux.com/docs/ios
- https://cmux.com/pricing
- https://cmux.com/docs/ssh (linked from README, not read)
- https://betterstack.com/community/guides/ai/cmux-terminal.md (third-party, search result only)
- Verbatim docs copy: `sources/cmux/` (GPL-3.0-or-later)
