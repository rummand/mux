# Terragon (shut down; open-source snapshot)

| | |
|---|---|
| URL | https://github.com/terragon-labs/terragon-oss |
| Licence | Apache-2.0 (LICENSE on main); trademarks reserved (`TRADEMARKS.md`) |
| Status | Service shut down: announced 2026-01-16, ended 2026-02-09 (third-party; the README itself says it is a snapshot "at the time of shutdown", dated 2026-01-16, "provided as-is, with no guarantees of maintenance, support, or completeness"). |
| Accessed | 2026-11-30 |

## What it is

A hosted "delegate work to coding agents in the cloud" platform: each task gets an isolated sandbox container with its
own repo copy; agents (Claude Code, Codex, Amp, Gemini) are checkpointed and push commits/PRs to GitHub; Slack and
GitHub triggers; "Automations" for recurring/event tasks; `terry` CLI for local hand-off; MCP server.

## Architecture / self-host

Monorepo: Next.js app (`apps/www`), WebSocket broadcast service, docs site. Needs Node 20+, pnpm, Docker (Postgres,
Redis), a GitHub App, a sandbox provider account (cloud sandboxes), R2 storage, AI provider keys, Stripe CLI, and a
public tunnel so sandboxes can call back. Agents run in the *cloud sandbox provider*, not on the Mac.

## Fit for mux

Reference code only. Useful to read for a cloud-sandbox orchestrator design (checkpointing, PR flow, Slack triggers);
too much SaaS plumbing to adopt, unmaintained, and its sandboxes are remote. A cautionary data point: a funded company
in exactly this niche closed after the model vendors shipped their own background agents.

## Sources

- https://raw.githubusercontent.com/terragon-labs/terragon-oss/main/README.md ; .../LICENSE
- Shutdown dates (secondary): https://vibed-lab-agents.pages.dev/agent/terragon-labs-terragon-oss , https://bra1ndump-website.pages.dev/blog/research/agent-teams/business-models-and-setups
