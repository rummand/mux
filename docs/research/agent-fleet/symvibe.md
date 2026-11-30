# Symvibe

| | |
|---|---|
| Name | Symvibe (formerly Hypervibe; builds up to 1.0.41 still show the old name) |
| URL | https://www.symvibe.com/ |
| Maker | Lucio Sianca, LLC (Delaware), trading as Symvibe (from the Terms page) |
| Licence | Proprietary, closed source. "Personal, non-exclusive, non-transferable license" for one person on devices they own or control, while they hold Symvibe Pro. Reverse engineering and redistribution prohibited. Terms version 2026-11-14.3 |
| Version / date | 1.1.1 (Build 37), 2026-11-14 (changelog). First public build 1.0.0 (Build 12), 2026-10-01 |
| Platforms | macOS 14+, Apple Silicon only. Direct DMG download, not the Mac App Store |
| Price | Symvibe Pro USD 19/month or USD 190/year; 7-day free trial (payment method required); one full refund within 14 days. Paddle is merchant of record. Agent subscriptions are billed separately by their vendors |
| Accessed | 2026-11-17 (site, docs, changelog, terms) |

Nothing from Symvibe is copied verbatim into this repo: it is closed source and its docs carry no open licence.

## What it is

A native macOS app that puts coding-agent CLIs on an infinite, pan-and-zoom board. Each tile ("console") is a real
pseudo-terminal running the unmodified CLI (Claude Code, Codex, Gemini CLI, OpenCode, Grok, Aider, Amp, Goose, Cursor
CLI, Copilot CLI, Kimi CLI and others; the site says the catalog has 34 CLIs) or a plain shell. Around the terminals the
board holds notes, kanban, calendar, ink, files, a git card (commit/push/pull, merges and PRs since 1.1.0), and web tiles
with live localhost previews and a Web Inspector.

On top of the board it adds orchestration:

- **Mission map / live status**: each console shown as working, resting or needing you.
- **Orders and teams** (1.1.0, 2026-11-12): a planner turns a typed or spoken order into agents; teams have roles,
  agents can start, direct and stop other agents, each agent can get its own git worktree. The composer launches up to
  12 consoles at once.
- **Loops**: re-trigger a console on schedule, idle or output, with goal-based stopping.
- **Voice**: push-to-talk; dictation transcribed on the Mac (speech model downloaded once from Hugging Face); a
  cloud "planner" interprets commands and replies aloud. 10,000 credits/month cover the planner and spoken replies.
- **Studios**: generate documents (PDF), diagrams (PNG/.excalidraw), a code browser and a markdown vault from a repo,
  by prompting one of your CLIs.
- **Profiles**: several accounts per CLI for Claude Code and Codex.
- **Usage analytics** per CLI, per-repo and global "project memory".

## Architecture

From the docs (no source available):

- Native macOS app. Consoles are PTYs spawned by the app in the repo's folder; the CLI is looked up on `PATH`, or a
  path set in Settings > Agents. If missing, the console opens the login shell instead.
- **Processes live and die with the app.** "No agent keeps running after the app is gone." Quitting asks, then
  signals every console; a watchdog kills consoles after a crash or force-quit (except programs an agent deliberately
  detached, such as a background server). On reopen, each console restarts its CLI in the same folder with scrollback
  gone; Claude Code and Codex resume their own conversation via the CLI's native resume, Gemini and OpenCode the
  latest conversation in the folder, others start fresh.
- **Status hooks** (opt-in, "Report status from the agent itself"): Symvibe writes an entry into `~/.claude/settings.json`
  and `~/.codex/hooks.json` (or the dirs named by `CLAUDE_CONFIG_DIR` / `CODEX_HOME`, and each saved profile), installs
  `~/.hypervibe/agent-hooks/hypervibe-hook.sh`, and receives events over a local socket. Backups
  `*.hypervibe-backup` are written before the first edit. Only Claude Code and Codex get hook-based status; others are
  inferred from terminal output.
- **Profiles**: each profile is a config folder under `~/Library/Application Support/Hypervibe/Profiles`, selected with
  `CLAUDE_CONFIG_DIR` (Claude Code) or `CODEX_HOME` (Codex). Creating one copies `.credentials.json`, `settings.json`,
  `CLAUDE.md` and `~/.claude.json` (Claude), or `auth.json` and `config.toml` (Codex). Known limit: Claude Code on macOS
  may keep its sign-in in the Keychain, which profiles cannot fully separate.
- **State**: on disk as versioned JSON.
- **Network** (per the site's privacy summary): sign-in via Firebase Authentication; planner commands plus a board
  snapshot go to Groq; text of spoken replies goes to Inworld; subscription and update checks; signed in-app updates.
  Repos and microphone audio stay on the Mac.
- **Licence check**: the board works offline for up to 15 minutes, then locks until subscription verification succeeds.

## Agents and models (incl. custom base URL)

Symvibe has no model or provider setting of its own for the agents. Each console runs the vendor CLI under whatever
sign-in or API key that CLI already has ("Symvibe adds no API key and no wrapper"). So pointing agents at mux is done in
the CLIs' own config, and Symvibe should not interfere:

- Claude Code: `env` block in `~/.claude/settings.json` (or the profile's copy), e.g.
  `"ANTHROPIC_BASE_URL": "http://127.0.0.1:7070"` plus an auth token. Because profiles copy `settings.json`, a
  dedicated "mux" profile is a natural place for this.
- Codex: a `[model_providers.mux]` entry with `base_url = "http://127.0.0.1:7070/v1"` in `config.toml` (per profile
  via `CODEX_HOME`).
- Custom agents: Settings > Agents > Your agents takes a name and an executable plus space-split arguments (no quoting);
  for anything more, point it at a wrapper script, which can export `OPENAI_BASE_URL` etc. Stored in
  `custom-agents.json` in the app's data folder. The docs do not describe per-console environment variables
  (UNVERIFIED whether the app passes through a launchd/GUI environment or a login-shell one).

The **voice planner** always uses Symvibe's cloud (Groq) and cannot be pointed at mux.

## Headless / remote / API surface

None found. The site, docs index and changelog (1.0.0 to 1.1.1) mention no CLI, API, URL scheme, MCP server, web UI or
phone app. The site FAQ says there is no phone app (you can email yourself a link to open on the Mac). Hook events
"stay on your Mac". It is a GUI app that must be open, signed in, and online at least every 15 minutes.

## Install on macOS

1. Download the DMG from https://www.symvibe.com/download (account at /account; trial needs a payment method).
2. Drag to Applications; sign in.
3. Install and log in to each agent CLI you want (`claude`, `codex`, `gemini`, ...), or set their paths in
   Settings > Agents.
4. Optional: turn on "Report status from the agent itself" (writes hooks into `~/.claude` / `~/.codex`).

## Strengths

- The most visual of the tools reviewed: a spatial board where many agents, previews, notes and git live together.
- Runs the real CLIs unmodified, so every CLI feature (and every provider setting, including a custom base URL) still
  works; nothing is re-implemented.
- Fast-moving: 1.0.0 on 2026-10-01, agent teams with per-agent worktrees by 1.1.0 on 2026-11-12.
- Clear, honest docs about what is written to disk and what leaves the machine.

## Weaknesses and risks

- **Closed source, single small vendor** (one LLC, product ~2 months old at 1.1.1). No source to audit; a rename has
  already happened.
- **No remote or headless mode**: you cannot supervise it from a phone or browser, and agents die when the app quits
  or the GUI session ends. On a Mac Studio reached over Tailscale you would need Screen Sharing/VNC to see it.
- **Subscription lock**: board locks after 15 minutes without reaching the licence server.
- **Data to third parties**: planner sends a board snapshot to Groq; spoken replies to Inworld; sign-in via Firebase.
  Not acceptable for confidential code if you use voice/planner.
- **Edits your agent configs** (hooks into `~/.claude/settings.json`, `~/.codex/hooks.json`) when status reporting is on.
- Apple Silicon and macOS 14+ only. Per-person licence, so not shareable with collaborators.
- No published security policy or audit (UNVERIFIED: none found).

## Fit for mux

Symvibe is a good **desk-side cockpit** on the Mac Studio's own screen, and it can drive agents that already point at
mux (set in each CLI's config or a dedicated profile). It cannot be the fleet host behind mux's launchd service,
because it has no headless mode, no API, and no remote client; agents stop when the GUI app stops. For "supervised from
anywhere" pair it with something that has a remote surface (cmux iOS, Agent of Empires `aoe serve`, Happy), or use one of
those instead. Do not route mux secrets through the voice planner. If it is installed anyway, an agent on the Mac can
reach it only through the GUI (Peekaboo, per CLAUDE.md), which needs an unlocked screen.

## Sources

- https://www.symvibe.com/ (home, features, FAQ, pricing)
- https://www.symvibe.com/tour
- https://www.symvibe.com/changelog
- https://www.symvibe.com/terms
- https://www.symvibe.com/docs
- https://www.symvibe.com/docs/consoles
- https://www.symvibe.com/docs/custom-agents
- https://www.symvibe.com/docs/live-status
- https://www.symvibe.com/docs/resume
- https://www.symvibe.com/docs/profiles
- https://www.symvibe.com/privacy (referenced; summarised from the home page's privacy section, not read in full)
- https://www.producthunt.com/products/hypervibe-2 (third-party listing, confirms former name)
