# Superset → Paradev

| | |
|---|---|
| Product | Paradev (formerly Superset; CLI still `superset`). Unrelated to Apache Superset. |
| URL | https://paradev.com · https://docs.paradev.com · https://github.com/paradevai/paradev (old `superset-sh/superset` redirects) |
| Licence | MIT (`LICENSE.md`, Copyright (c) 2025-2026 Superset Inc.). Contributions under a CLA (`CLA.md`). The hosted relay/cloud is a service; its code is in the monorepo (`apps/relay`, `apps/api`…) but the plan gating is server-side. |
| Version / date | desktop + CLI 2.0.9 at commit `d1a5266` (2026-11-17). Release tag/date: UNVERIFIED (releases list not readable). |
| Platforms | macOS arm64/x64 (primary); Linux x64 AppImage (experimental); no Windows. iPhone/iPad app (iOS 26+, Pro plan). |
| Price | Free (1 user, local workspaces, desktop, CLI) · Pro $20/user/mo (remote access, automations, mobile) · Team $60 (cloud workspaces) · Ultra $200 · Enterprise. |
| Maturity | 17.0k stars, 1.5k forks, 6,029 commits, 575 open issues (GitHub page, 2026-11-30) |
| Accessed | 2026-11-17 (clone), 2026-11-30 (web) |

## What it is

Electron desktop app that gives each task a git worktree, branch and terminals, and runs CLI agents in them; Changes
pane, PR pane, in-app browser with per-workspace port detection, agent status in the sidebar, setup/teardown scripts,
terminal presets, `superset:*` skills preloaded into agents. "Paradev is not a coding agent itself … does not proxy model calls."

## Architecture

- **Host server**: `superset start` runs a headless HTTP daemon that the desktop app and CLI talk to; it owns workspaces,
  ports and agent runs on that machine. `--daemon` backgrounds it and writes `~/.paradev/host/<organizationId>/manifest.json`;
  binds `127.0.0.1` only. CLI shim at `~/.paradev/bin/superset`. Separate terminal daemon (a systemd unit must use
  `KillMode=process` or agents die on restart).
- Requires a Paradev account: `superset auth login`, or `SUPERSET_API_KEY=sk_live_…` for headless hosts.
- **Remote access** goes through **Paradev Relay** (their cloud) and is a Pro feature; hosts register under an organization.
- Hosts over SSH: `superset hosts add` from Settings → Hosts.

## Agents and models (custom base URL)

Claude Code, Codex, OpenCode, Gemini CLI, Cursor Agent, Amp, Copilot, Grok, Devin, Pi and others ("any CLI agent").
Provider env vars per workspace in **Settings > Env** or the shell profile (docs `providers.mdx`):

```bash
ANTHROPIC_BASE_URL=http://127.0.0.1:7070    # their examples: https://openrouter.ai/api, https://ai-gateway.vercel.sh
ANTHROPIC_AUTH_TOKEN=mux-sk-…
ANTHROPIC_API_KEY=                          # empty, so Claude Code does not log in to Anthropic directly
```

The chat interface has its own "Use API key" dialog taking the same `VAR=value` lines. Codex reads its own config
(and needs `/v1/responses`, which mux lacks).

## Headless / remote / API surface

- CLI (free): workspaces, agent launch, terminal read, automations (`docs/cli/cli-reference.mdx`); also an SDK and an MCP server.
- `superset start --daemon [--auto-update] [--org <id>]`, `superset status`, `superset hosts list`; systemd unit given
  in the docs. A launchd recipe is not documented (UNVERIFIED).
- Remote from laptop/phone: only via Paradev Relay + Pro plan.

## Install on macOS

DMG from https://github.com/paradevai/paradev/releases/latest (`Superset-arm64.dmg`). Needs `git`; `gh` optional.
Headless: standalone CLI installer from https://docs.paradev.com/cli/getting-started, then `superset auth login && superset start --daemon`.

## Strengths

- MIT, clean host-server split, documented custom-provider env vars, CLI usable on the free tier.

## Weaknesses and risks

- Account sign-in for the host server; remote access and mobile are paid and go through their relay (their own docs
  warn that exposing your workstation through the relay exposes everything the host reaches).
- Rename churn (Superset → Paradev); no Windows.

## Fit for mux

Workable: run `superset start --daemon` on the Mac and point agents at mux via Settings > Env. But reaching it from
elsewhere depends on Paradev's relay and a Pro subscription, and every host is tied to a Paradev account. Orca covers the
same ground with a self-contained Tailscale pairing and no account, so Paradev is the second choice.

## Sources

- https://github.com/superset-sh/superset (→ https://github.com/paradevai/paradev), commit `d1a5266ab06a13c2dfa83c9296ab9b5e1a5d154b`: README.md, LICENSE.md, `apps/docs/content/docs/{providers,remote-access,cli/host-server,cli/getting-started,automations,cloud-workspaces,usage}.mdx`, `apps/desktop/package.json`
- https://paradev.com/pricing · https://docs.paradev.com
- https://github.com/paradevai/paradev (stats, 2026-11-30)
- Verbatim copies: `sources/superset/`
