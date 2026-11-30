# Omnara

| | |
|---|---|
| Name | Omnara (Omnara, Inc., YC S25) |
| URL | https://www.omnara.com/ · https://docs.omnara.com/ · https://github.com/omnara-ai/omnara |
| Licence | **Apache-2.0** (`LICENSE` read) for the repo (Go control plane, frontend, docs) |
| Version / date | Repo tags are SDK tags, latest `sdk-v0.1.54` (`@omnara/sdk` 0.1.54 on npm, modified 2026-11-26). Docs changelog latest entry 2026-10-29. Clone at commit `42bdc8cc` (2026-11-16). `omnarad` machine daemon ≥ 0.2.6 referenced |
| Platforms | Control plane: Docker Compose / any Linux host (PostgreSQL 18+, Redis/Valkey). Machine daemon `omnarad`: macOS/Linux (installer script). Web dashboard; CLI via `npx omnara` (Node 22+) |
| Price | Self-host free (Apache-2.0). Omnara Cloud at app.omnara.com — current prices UNVERIFIED (older README listed Pro $9/mo for the earlier mobile product) |
| Accessed | 2026-11-17 (repo), 2026-11-30 (npm) |

## What it is — and how it changed

Omnara launched (Aug 2025, Launch HN) as "run Claude Code and Codex from anywhere": a wrapper CLI (`pip install omnara`)
plus web and mobile apps to watch and steer the agents on your laptop. **By Nov 2026 the open-source repo is a different
product**: "the open-source managed agent platform … self-hostable alternative to Claude Managed Agents and OpenAI's
Agents API." Agents are defined in YAML (instruction, model, tools, machine sources), live in the control plane as event
logs, and run tools on "machines" (BYO computers running `omnarad`, or on-demand sandboxes from Daytona, E2B, Modal,
Unikraft and others). Integrations: Slack, Discord, GitHub, webhooks, MCP (`https://app.omnara.com/mcp`).

The App Store app "Omnara: Claude & Codex Mobile" is still listed; whether the old Claude Code/Codex mobile wrapper is
still maintained is UNVERIFIED (a third-party comparison from July 2026 says the early Apache version is no longer
maintained and the product of record is remote.omnara.com).

## Architecture

- Go services (API, workers, gateway) + Postgres 18 + Redis; web frontend. `docker compose -f compose.yaml --profile app up -d`
  then http://localhost:8000.
- `omnarad` on each machine connects **outbound** to the control plane (no inbound ports). Agents survive machine
  disconnects; tool calls on an offline machine fail retryably.
- Omnara's own agent loop calls the model (it is not running Claude Code/Codex CLIs as the agent in the new product).

## Agents and models (incl. custom base URL)

Model providers are org-level configs with `api_format` ∈ {`openai-responses`, `openai-chat-completions`,
`anthropic-messages`}, `base_url`, `endpoint_path`, auth kind. Presets for openai/anthropic/openrouter; "for a proxy,
local vLLM server, or another compatible endpoint, set the API format, base URL, endpoint path, and authentication
method yourself." The catalog probe may fail without failing creation, which allows private endpoints. So mux works as
`base_url: http://<mac>:7070/v1` with `openai-chat-completions`, or `anthropic-messages` against `/v1/messages`
(reachability from the control plane host is the only requirement).

## Headless / remote / API surface

Fully API-first: REST API (OpenAPI in `docs/api-reference/openapi.yaml`), TypeScript SDK, CLI (`npx omnara agents
launch|chat`, `machines create-local`), MCP server, web dashboard, Slack/Discord/GitHub, event webhooks. Rate limits
100k reads / 50k writes per hour (cloud).

## Install on macOS

Self-host the control plane with Docker (OrbStack/Docker Desktop) on the Mac, then
`npx omnara machines create-local --display-name mac-studio` to register the Mac as a BYO machine (installs `omnarad`
via `curl -fsSL https://api.omnara.com/install/omnarad.sh | sh` — point it at your own control plane, details in
`docs/machines/connect.mdx`).

## Strengths

- Apache-2.0, self-hostable end to end, with API, SDK, CLI, MCP and webhooks — the most programmable option here.
- Native support for custom OpenAI- and Anthropic-compatible endpoints, i.e. mux.
- Outbound-only machine daemon fits a Tailscale/NAT'd Mac.

## Weaknesses and risks

- It is no longer the "watch my Claude Code from my phone" tool; it replaces Claude Code/Codex with its own agent
  runtime. Pivot risk is demonstrated.
- Heavier stack (Postgres 18, Redis, several services).
- No native phone app for the new product (web dashboard only, UNVERIFIED on mobile usability).
- Cloud sends a hashed org safety identifier to providers (self-host only when `OMNARA_SAFETY_IDENTIFIER_KEY` set).

## Fit for mux

Good fit if the owner wants **mux-native agents defined by API** (agent configs pointing at mux, running on the Mac via
`omnarad`), less so for supervising stock Claude Code/Codex CLIs. Worth a trial as the programmable layer; not as the
canvas or the phone client.

## Sources

- https://github.com/omnara-ai/omnara (README.md, LICENSE, docs/: introduction, quickstart, changelog, machines/, organization/model-providers.mdx, self-hosting/, api-reference/openapi.yaml)
- https://docs.omnara.com/
- https://www.npmjs.com/package/@omnara/sdk (via `npm view`)
- https://apps.apple.com/app/id6748426727
- https://seawork.ai/en/blogs/omnara-vs-happy-vs-seawork/ (third-party, July 2026)
- https://hn.svelte.dev/item/44878650 (Show HN mirror)
- Verbatim docs copy: `sources/omnara/` (Apache-2.0)
