# Conductor

| | |
|---|---|
| Product | Conductor — "Run parallel coding agents on your Mac" |
| URL | https://conductor.build · docs https://www.conductor.build/docs/ (docs.conductor.build redirects there) |
| Licence | Proprietary / closed source. No public source repo found; Conductor's own agent-skill file lists its licence as "Proprietary". Nothing copied verbatim. |
| Version / date | 0.101.0, 2026-11-25 ("Multi-repo workspaces"), from https://www.conductor.build/changelog |
| Platforms | macOS only ("Conductor always runs on your Mac"). Cloud workspaces run in Linux sandboxes hosted on Vercel. |
| Price | Local app free ("focused on making Conductor an amazing free tool"; plans to charge for collaboration). Cloud pricing: UNVERIFIED (pricing page lists no prices). |
| Accessed | 2026-11-30 |

## What it is

Native Mac app: each task gets a "workspace" = git worktree + branch + terminal + diff + checks; review, open PR,
merge, archive. Agents: Claude Code, Codex, Cursor, OpenCode. Since 0.78.0 (2026-07-30) "Conductor Cloud" runs
workspaces in cloud sandboxes; 0.77.0 (2026-07-23) added an API; 0.82.0 (2026-08-20) an MCP server; 0.95.0
(2026-11-16) "Agents that manage your local workspaces".

## Architecture

- Files at `~/Library/Application Support/com.conductor.app` (app data, chat history) and `~/conductor`
  (workspace directories, each named after a city) — from the FAQ.
- Local agents "run directly on your system without sandboxing" with your user's permissions; uses the auth tokens
  already on the machine for Claude Code, Codex, Cursor, OpenCode.
- Cloud workspaces: isolated Linux sandboxes on Vercel; repo files and session data stored by Conductor and synced
  to the Mac.

## Agents and models (custom base URL)

Provider settings are env vars in **Settings → Environment** (https://www.conductor.build/docs/guides/providers):

```bash
ANTHROPIC_BASE_URL=https://openrouter.ai/api      # for mux: http://127.0.0.1:7070
ANTHROPIC_AUTH_TOKEN=<key>                         # for mux: a mux-sk-… key
# ANTHROPIC_API_KEY must NOT hold an Anthropic key, or Claude Code bypasses the gateway
OPENAI_BASE_URL=https://ai-gateway.vercel.sh/codex/v1   # Codex; only Vercel is documented
```

Bedrock/Vertex via `CLAUDE_CODE_USE_BEDROCK=1` etc. (since 0.13.6, 2025-09-30). Codex against mux needs a
`/v1/responses` endpoint, which mux does not have (see orca.md). Whether local env vars reach cloud workspaces: UNVERIFIED
(a cloud sandbox cannot reach `127.0.0.1` on the Mac anyway).

## Headless / remote / API surface

- REST API `https://api.conductor.build/v0` (beta, OpenAPI at `/v0/openapi.json`), Bearer API key from
  app.conductor.build. Endpoints: projects, `POST /v0/workspaces` (`{"projectId","name","agent":"codex","model":…}`),
  sessions and `POST /v0/sessions/{id}/messages`, status/cancel, `POST /v0/sql` over transcripts, routines with webhook URLs.
  The API doc says every endpoint works with **cloud** workspaces; local-workspace control through it: UNVERIFIED.
- `conductor` CLI (`conductor routine create|list|rotate-secret`, `conductor message create --session … --attach …`),
  reads `CONDUCTOR_API_KEY`. MCP server for cloud workspaces.
- No documented headless/daemon mode for the Mac app, no LAN/Tailscale server mode, no self-hosting.

## Install on macOS

Download the DMG from https://conductor.build. Homebrew cask: UNVERIFIED.

## Strengths

- Polished, Mac-native, very fast release cadence (0.97 → 0.101 in a week); clear custom-provider docs.
- Real REST API + webhooks for routines.

## Weaknesses and risks

- Closed source, Mac GUI only; remote control goes through Conductor's cloud, not a local server.
- No sandbox for local agents.
- API/cloud mean code and transcripts on Conductor/Vercel infrastructure for cloud workspaces.

## Fit for mux

Usable by the owner sitting at the Mac (point its Claude Code at mux through Settings → Environment), but not as a
service mux hosts: there is no headless mode, and its API controls cloud workspaces that cannot reach mux on
`127.0.0.1`. A cloud workspace could reach mux only through mux's public Railway/Funnel route with a mux key — possible,
but it moves the code off the Mac. Low fit.

## Sources

- https://www.conductor.build/docs/ · https://www.conductor.build/docs/api · https://www.conductor.build/docs/guides/providers
- https://www.conductor.build/docs/faq · https://www.conductor.build/docs/reference/security-and-permissions
- https://www.conductor.build/changelog · https://www.conductor.build/pricing
- https://conductor.build/changelog/0.13.6-run-on-bedrock-vertex-or-custom-provider
