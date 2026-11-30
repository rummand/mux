# Codex remote connections (ChatGPT mobile → Codex app) and Codex cloud

| | |
|---|---|
| Name | Codex in the ChatGPT mobile app ("Work with Codex from anywhere"), Codex remote connections (SSH hosts) |
| URL | https://openai.com/index/work-with-codex-from-anywhere/ · https://learn.chatgpt.com/docs/remote-connections (moved from developers.openai.com/codex/remote-connections) |
| Licence | Codex app and ChatGPT are proprietary. (The Codex CLI itself is Apache-2.0, github.com/openai/codex — covered by another researcher.) Nothing copied verbatim |
| Version / date | Mobile preview announced 2026-05-14 |
| Platforms | Host: Codex app on macOS (Windows "coming soon" at announcement). Clients: ChatGPT iOS/Android |
| Price | All ChatGPT plans incl. Free and Go (preview). Programmatic access tokens only on Business/Enterprise |
| Accessed | 2026-11-30 |

## What it is

The Codex desktop app on the Mac acts as a host; you enable remote access, scan a QR code with the ChatGPT phone app, and
from the phone you can follow threads, review diffs/screenshots/terminal output, approve commands, change models and start
new tasks. Files and credentials stay on the host. The Codex app can also drive **SSH hosts**: it starts the remote Codex
app-server over SSH (host alias in `~/.ssh/config`, `codex` on the remote login-shell PATH; Settings > Connections).

Codex **cloud** tasks (agents running in OpenAI's sandboxes) are a separate thing and do not run on the owner's Mac.

## Architecture

OpenAI relay keeps paired machines reachable without exposing them; host must be awake, online, the **desktop app
running**, signed in to the same ChatGPT account/workspace. Setup cannot be done from the CLI or IDE extension. Docs warn
not to expose app-server transports directly on shared/public networks; use a VPN or mesh (e.g. Tailscale).

## Agents and models (incl. custom base URL)

Codex only. Whether remote control works when the host's Codex uses a custom `model_provider` / `base_url` (mux) is
**UNVERIFIED** — neither page says. Sign-in with ChatGPT is required for the relay regardless.

## Headless / remote / API surface

Needs the GUI Codex app running; not headless. The Codex CLI's `app-server` and `codex exec` are scriptable (see the
Codex CLI research), but the phone relay is tied to the desktop app.

## Strengths / weaknesses

- + Official, free across plans, good mobile UX, approvals from phone.
- − GUI app must stay open; ChatGPT account required; traffic via OpenAI relay; Codex-only; mux compatibility unknown.

## Fit for mux

Test on the Mac: Codex app with `config.toml` provider pointing at mux, then pair the phone. If it works, it is a free
phone client for mux-routed Codex agents; if not, use Happy (`happy codex`) or AoE/cmux.

## Sources

- https://openai.com/index/work-with-codex-from-anywhere/
- https://learn.chatgpt.com/docs/remote-connections.md
