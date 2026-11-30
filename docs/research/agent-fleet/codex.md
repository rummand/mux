# OpenAI Codex: `codex exec`, app-server, cloud

| | |
|---|---|
| Name | Codex CLI / app-server (OpenAI) |
| URL | https://github.com/openai/codex ; docs moved to https://learn.chatgpt.com/docs/ (from developers.openai.com/codex) |
| Licence | Apache-2.0 (CLI and app-server source). Codex cloud is a hosted ChatGPT feature (proprietary). |
| Version / date | Source head `59ac39a` (2026-11-17) |
| Accessed | 2026-11-17 / 2026-11-30 |
| Verbatim copies | none (another researcher holds the Codex clone; this note only covers fleet-relevant surfaces) |

## What it is

OpenAI's coding agent. Three surfaces relevant to a fleet:

1. **`codex exec`** — non-interactive run for scripts/CI ("Non-interactive mode" docs).
2. **`codex app-server`** — JSON-RPC 2.0 server (stdio JSONL by default; `--listen ws://IP:PORT` or `unix://`, both
   "experimental and unsupported") that powers the IDE extension. Methods: `initialize`, `thread/start|resume|fork`,
   `turn/start|steer|interrupt`, streamed item notifications, `turn/completed`, server-initiated approval requests
   (`item/commandExecution/requestApproval`, `item/permissions/requestApproval`, `mcpServer/elicitation/request`).
   OpenAI's docs say to use the Codex SDK rather than app-server for CI automation. Symphony is built on app-server.
3. **Codex cloud** — tasks run in OpenAI-hosted containers from ChatGPT/GitHub; returns diffs/PRs. Not self-hostable.

## Agents and models (incl. custom base URL)

Custom providers via `[model_providers.<id>]` in `~/.codex/config.toml` (not project config): `base_url`, `env_key`
or `auth` command, `wire_api`, headers, retries. Built-in IDs `openai`, `ollama`, `lmstudio`, `amazon-bedrock`, `gcp`;
`--oss` / `oss_provider` for local Ollama/LM Studio.

**Key fact for mux:** in the source, `codex-rs/model-provider-info/src/lib.rs` defines `enum WireApi { Responses }` —
the Responses API (`/v1/responses`) is the only wire protocol. mux serves `/v1/chat/completions` and `/v1/messages` but
not `/v1/responses`, so **Codex cannot use mux today**. Adding a Responses endpoint (streaming SSE events, function/tool
calls, reasoning items) to mux would unlock Codex and every Codex-based orchestrator.

## Self-host on a Mac

CLI and app-server run locally (macOS Seatbelt sandbox for `workspace-write`). Auth: ChatGPT login or API key.

## Strengths / weaknesses

- + Open source, strong sandbox/approval model, a real streaming protocol designed for orchestration (threads, turns,
  steer, interrupt, approvals), first-class in Symphony.
- − Responses-API-only; app-server protocol evolves fast and parts are `experimentalApi`-gated; WebSocket transport
  unsupported.

## Fit for mux

Worth supporting by adding `/v1/responses` to mux. Until then use Codex with OpenAI models directly, or prefer Claude
Code / OpenHands as mux-routed workers.

## Sources

- https://github.com/openai/codex @ `59ac39a` (`codex-rs/model-provider-info/src/lib.rs`, `codex-rs/app-server/README.md`, `codex-rs/responses-api-proxy/README.md`, `docs/exec.md`)
- https://learn.chatgpt.com/docs/app-server
- https://learn.chatgpt.com/docs/config-file/config-advanced
