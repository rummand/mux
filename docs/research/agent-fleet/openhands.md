# OpenHands (Agent Canvas, Agent Server, CLI)

| | |
|---|---|
| Name | OpenHands — main repo now ships **Agent Canvas** (`@openhands/agent-canvas`); agent runtime in **software-agent-sdk** (`openhands-agent-server`); terminal **OpenHands CLI** |
| URLs | https://github.com/OpenHands/OpenHands (cloned via the old All-Hands-AI/OpenHands URL), https://github.com/OpenHands/software-agent-sdk, https://github.com/OpenHands/OpenHands-CLI |
| Licence | MIT for all three (LICENSE files read: "Copyright © 2025 OpenHands contributors"; SDK "Copyright (c) 2026"; CLI "Copyright (c) 2025 All Hands AI"). OpenHands Cloud / Enterprise are commercial services. |
| Version / date | Agent Canvas `1.41.0` (package.json), head `5ed4ffa` 2026-11-16. Canvas needs Agent Server image ≥ `1.57.0-python`. |
| Accessed | 2026-11-17 / 2026-11-30 |
| Verbatim copies | `sources/openhands/` (README, docs/architecture.md, docs/SELF_HOSTING.md, docs/ACP_AGENTS.md, LICENSE) |

## What it is

The open-source autonomous coding agent formerly called OpenDevin. In 2026 the main repo was reorganised: it now
holds **Agent Canvas**, "the self-hosted developer control center for coding agents and automations", a React UI +
launcher that talks to one or more **OpenHands Agent Servers**. It runs the OpenHands agent out of the box and also
Claude Code, Codex, Gemini CLI, Pi, OpenCode or "any ACP-compatible agent". It adds an **Automation Server** for
scheduled or webhook-triggered runs (Slack, GitHub, Linear, Notion, Datadog), e.g. "automatically decomposing GitHub
issues into tasks".

## Architecture

- **Agent Canvas** (frontend + ingress): conversations, terminal, browser, files, settings, automations; can switch
  between several backends (local, Docker, VM, OpenHands Cloud). Not responsible for executing actions or isolation.
- **Agent Server** (Python, from software-agent-sdk): runs agent conversations, exposes REST + WebSocket, executes
  tools in its workspace. Can run directly on the host ("the agent will have full access to your filesystem") or in
  Docker (projects mounted at `/projects`, uid 10001) or on a VM.
- **Automation Server**: cron/webhook triggers that start agent runs.
- **ACP agents**: third-party CLIs wrapped through the Agent Client Protocol, with per-conversation isolation when
  containerised.
- Results come back as conversation transcripts, file changes in the workspace, and whatever the agent does with
  git/GitHub (PRs via its GitHub integration/tools). The OpenHands GitHub resolver (label an issue → PR) existed in
  earlier releases; its current form in the 2026 layout was not checked (UNVERIFIED).

## Agents and models (incl. custom base URL)

The native OpenHands agent uses LiteLLM-style settings: model, API key, **Base URL**. Docs in the repo show
`OH_LLM__BASE_URL=http://localhost:4000` for the Agent Server and a Base URL field per backend in Canvas
(docs/DefenseClaw.md). The CLI reads `LLM_MODEL`, `LLM_API_KEY`, `LLM_BASE_URL` when run with
`--override-with-envs`. So `http://127.0.0.1:7070/v1` (OpenAI chat completions) works without mux changes. ACP agents
(Claude Code, Codex) use their own credentials/base URLs.

## Headless / remote / API surface

- CLI: `uv tool install openhands`; `openhands --headless -t "task"` / `-f instructions.md` / `--json`.
- Agent Server REST + WebSocket API (what Canvas and OpenSymphony use).
- Python SDK (software-agent-sdk) to build your own orchestrator.
- `agent-canvas --backend-only` to run server + automations without UI.

## Self-host on a Mac

Yes: `npm install -g @openhands/agent-canvas && agent-canvas` (Node 24, `uv`), or the Docker sandbox path with
Docker Desktop. README explicitly mentions running on "a dedicated computer like a Mac Mini". Host mode gives the agent
full filesystem access — use Docker or a separate user.

## Strengths

- MIT, mature (years of development, large community), model-agnostic with a first-class base URL.
- Has a real server API, so an external dispatcher (Symphony port, mux) can start and watch runs.
- OpenSymphony (see `symphony.md`) already uses it as the agent runtime behind a Symphony-style Linear dispatcher.
- Automations give a built-in "event → agent run" path.

## Weaknesses and risks

- Big architectural churn in 2026 (repo became Agent Canvas; agent moved to the SDK repo); docs and older guides
  conflict.
- Python + Node + Docker stack; heavier than a single binary.
- Agent quality on open local models is lower than Claude/Codex on frontier models; long-horizon tasks need strong
  models.
- Not itself a "board → fleet" dispatcher: you get automations, not Symphony-style per-ticket reconciliation.

## Fit for mux

Best open-source *agent runtime* to put behind a dispatcher when the model must be a local model through mux's
`/v1/chat/completions` — no gateway changes needed. Pair with OpenSymphony (Linear) or a mux-native dispatcher.

## Sources

- https://github.com/OpenHands/OpenHands @ `5ed4ffa` (README, docs/architecture.md, docs/SELF_HOSTING.md, docs/ACP_AGENTS.md, docs/DefenseClaw.md, package.json, LICENSE; read locally)
- https://raw.githubusercontent.com/OpenHands/software-agent-sdk/main/LICENSE
- https://raw.githubusercontent.com/OpenHands/OpenHands-CLI/main/README.md (headless flags, LLM env vars)
- https://docs.openhands.dev/openhands/usage/agent-canvas/backends
