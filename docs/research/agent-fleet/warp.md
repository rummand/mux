# Warp (agents, Agent Management Panel, Oz)

| | |
|---|---|
| Name | Warp (Denver Technologies, Inc.) — terminal/"agentic development environment"; Oz cloud agent platform |
| URL | https://www.warp.dev/ · https://github.com/warpdotdev/warp · https://docs.warp.dev/ |
| Licence | Client open-sourced 2026 under **AGPL-3.0** (`LICENSE-AGPL` read, © 2020-2026 Denver Technologies); UI framework (warpui) MIT per press; cloud services (Oz, Factories) closed |
| Version / date | Rolling builds; repo tags like `v0.2026.06.09.19.54.dev_00`; open-sourcing announced Apr/May 2026 (sources differ: 28 Apr vs 7 May) |
| Platforms | macOS, Linux, Windows |
| Price | Free; Build $20/mo; Max $200/mo; Business $50/user/mo; Enterprise custom. BYO API key or custom endpoint free of Warp credits for individuals/orgs ≤10 people. Factories: per-agent-hour fee ($3–3.50) |
| Accessed | 2026-11-30 |

## What it is

A GPU-rendered terminal with its own agent ("Warp Agent") that also hosts third-party CLI agents (Claude Code, Codex,
OpenCode, Gemini CLI, Amp, Pi, Droid). For many agents: tabs/panes with vertical tabs showing agent, branch and status,
attention notifications (Claude Code via plugin, Codex and OpenCode automatic), an **Agent Management Panel** listing
all running/waiting/finished agents, a Code Review panel, git worktrees. **Oz** runs agents in the cloud (`/orchestrate`,
Oz CLI, web app, API), up to 100 concurrent cloud agents; it can be self-hosted (Docker/Kubernetes) per Warp's docs.

## Agents and models (incl. custom base URL)

Warp's own agent: Settings → AI accepts your OpenAI/Anthropic/Google key or an **OpenAI-compatible endpoint** (OpenRouter,
LiteLLM, internal gateway, self-hosted inference) — so mux's `/v1` should work for Warp Agent (UNVERIFIED in practice;
Warp's agent features still depend on Warp's cloud and login). Third-party CLIs in Warp read their own env as usual.

## Headless / remote / API surface

Oz CLI, web app and Platform API for cloud agents. Phone access is claimed by a Product Hunt listing (web console from a
phone) — UNVERIFIED in official docs. The local terminal itself has no headless/remote mode for supervising local agents.

## Strengths / weaknesses

- + Polished UI, agent panel, BYO endpoint, AGPL client.
- − Agent features need Warp login and cloud; remote supervision is for **cloud** agents, not agents on the Mac;
  AGPL client but closed services; credit-based pricing.

## Fit for mux

A nicer local terminal for the desk, and Warp Agent can use mux as a custom endpoint, but it does not solve "fleet on
the Mac, supervised from anywhere". Low priority.

## Sources

- https://www.warp.dev/pricing
- https://docs.warp.dev/guides/agent-workflows/how-to-run-multiple-ai-coding-agents/
- https://www.warp.dev/blog/warp-is-now-open-source
- https://www.warp.dev/blog/bring-your-own-inference-to-warp
- https://www.warp.dev/newsroom/2026/2/10/warp-launches-oz-the-orchestration-platform-for-cloud-coding-agents
- https://raw.githubusercontent.com/warpdotdev/warp/master/LICENSE-AGPL
- https://www.helpnetsecurity.com/2026/04/30/warp-open-source-client/ (third-party)
- https://www.producthunt.com/p/warp/oz-by-warp (third-party)
