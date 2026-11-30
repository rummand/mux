# Coding-agent CLIs on mux's models

Research of 2026-11-17 to 2026-11-30. The question: which terminal coding agents can run on mux's models (a fleet of
them on the Mac Studio, mux as the model gateway), and exactly how to point each one at mux. Every config below was
read in the agent's own repository at the commit named in `sources/<slug>/SOURCE.md`, or in its vendor docs where the
agent is closed (named per section). Anything not read in a primary source is marked **UNVERIFIED**.

mux as the agents see it:

| | Mac Studio | Railway gateway |
|---|---|---|
| OpenAI base URL | `http://127.0.0.1:7070/v1` | `https://mux-production-0b55.up.railway.app/v1` |
| Anthropic base URL | `http://127.0.0.1:7070` | `https://mux-production-0b55.up.railway.app` |
| Key | `mux-sk-…` as `Authorization: Bearer` (also accepted as `x-api-key` or `api-key`, `server/src/api/gateway.ts` `bearer()`) | same |
| Endpoints the agents use | `/v1/chat/completions` (streaming, tools), `/v1/messages` (streaming, tool_use), `/v1/messages/count_tokens` (estimate), `/v1/models` | same |
| Missing | `/v1/responses` (Codex needs it), Gemini's `generateContent` (Gemini CLI needs it) — see `mux-gaps-for-agents.md` | |

Model names: a route (`agent`, `code`, `smart`, `fast`, `auto`) or a model id. Any unknown name (`claude-opus-5-5`,
`gpt-6.1`) goes to the tenant's default route, so an agent that insists on its vendor's model names still works; give the
fleet tenant a default route of `code` or `agent`.

## The table

| Agent | Licence | API shape it needs | How to point it at mux | Headless | Lost off the vendor's API |
|---|---|---|---|---|---|
| **Claude Code** (Anthropic) | Proprietary | Anthropic Messages `/v1/messages` (+ optional `count_tokens`) | `ANTHROPIC_BASE_URL`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_MODEL` + `ANTHROPIC_DEFAULT_{OPUS,SONNET,HAIKU}_MODEL`, `CLAUDE_CODE_SUBAGENT_MODEL`, `CLAUDE_CODE_MAX_CONTEXT_TOKENS` | `claude -p … --output-format json\|stream-json` | WebSearch (server tool), advisor tool, fast mode, prompt caching (unless mux forwards), thinking blocks, 1M context, effort, context management, Anthropic's support (Anthropic "doesn't support routing Claude Code to non-Claude models") |
| **Codex CLI** (OpenAI) | Apache-2.0 | **Responses API only** (`/v1/responses`); `wire_api = "chat"` was removed | `[model_providers.mux]` in `~/.codex/config.toml` with `base_url`, `env_key`, `wire_api = "responses"` | `codex exec --json`, `--output-last-message`, `--output-schema` | **Does not work on mux today** (no `/v1/responses`). Off OpenAI: hosted web search, remote compaction, reasoning summaries/encrypted reasoning, websockets |
| **OpenCode 2** (anomalyco) | MIT | Chat Completions (`@opencode/ai/providers/openai-compatible`), or Responses / Anthropic packages | `providers.mux` in `opencode.jsonc` with `package`, `env`, `settings.baseURL`, `models` (+ `limit`) | `opencode run "…" --format json` | Nothing vendor-bound; models.dev metadata for unknown ids (set `limit`, `capabilities`) |
| **Kilo CLI** (fork of OpenCode) | MIT | Chat Completions (`@ai-sdk/openai-compatible`) | `provider.mux` in `~/.config/kilo/kilo.jsonc`: `npm`, `options.baseURL`, `options.apiKey`, `models` | `kilo run --auto "…"` | Kilo gateway models/credits |
| **Qwen Code** (Alibaba) | Apache-2.0 | Chat Completions (default), Responses (`wireApi: "responses"`), Anthropic, Gemini | `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `OPENAI_MODEL`; or `modelProviders.openai[]` in `~/.qwen/settings.json` | `qwen -p "…" --output-format json\|stream-json` | Qwen OAuth free tier; hosted web search providers need their own keys |
| **Gemini CLI** (Google) | Apache-2.0 | **Gemini API only** (`generateContent`); `GOOGLE_GEMINI_BASE_URL` overrides the host | — (mux has no Gemini-shaped endpoint) | `gemini -p "…" --output-format json` | **Does not work on mux today.** Google Search grounding, code assist login |
| **Crush** (Charm) | FSL-1.1-MIT (source-available, MIT after 2 years) | `completions` (Chat), `responses`, `messages`; local types `llamacpp`, `omlx`, `ollama`, `lmstudio`, `litellm` | `crushrc`: `provider add mux --type completions --base-url … --api-key …` then `model add mux/code …` | `crush run -q "…"`, `-y`/`-yy` yolo | Catwalk catalogue metadata for unknown ids |
| **Aider** | Apache-2.0 | Chat Completions via LiteLLM | `OPENAI_API_BASE`, `OPENAI_API_KEY`, `aider --model openai/code` | `aider --message "…" --yes-always` | Nothing vendor-bound; last commit 2026-05-22 (slow-moving) |
| **Goose** (Block / AAIF) | Apache-2.0 | Chat Completions (`engine: openai`), Anthropic, Ollama | `GOOSE_PROVIDER=openai`, `OPENAI_HOST`, `OPENAI_BASE_PATH=v1/chat/completions`, `OPENAI_API_KEY`, `GOOSE_MODEL`; or `~/.config/goose/custom_providers/mux.json` | `goose run --no-session -t "…" --output-format json\|stream-json` | Nothing vendor-bound |
| **Cline CLI** | Apache-2.0 | Chat Completions (`openai-compatible`) or Anthropic | `cline auth -p openai-compatible -k $MUX_KEY -b <base> -m code` (provider id: **UNVERIFIED** for the CLI; `openai-compatible` is the SDK's id) | `cline --json "…"` (yolo by default with a prompt) | Cline account models |
| **Roo Code** | Apache-2.0 (archived) | — | — | — | **Shut down 2026-05-15**; repo archived. Continuations: Zoo Code (VS Code), Kilo |
| **Copilot CLI** (GitHub) | Proprietary | Chat Completions (`type: openai`, default `wireApi: completions`), Responses, Anthropic | BYOK since 2026-04-10: provider config file (`COPILOT_PROVIDERS_CONFIG` names it), `copilot --model mux/code`; `COPILOT_OFFLINE=true` | `copilot -p` (**UNVERIFIED**) | Copilot-hosted models, Copilot Fusion; needs tool calling + streaming |
| **Factory Droid** | Proprietary | `generic-chat-completion-api` (Chat), `anthropic`, `openai` (Responses) | `customModels` in `~/.factory/settings.json` (`baseUrl`, `apiKey: "${MUX_KEY}"`, `provider`) | `droid exec` (**UNVERIFIED**) | Factory-hosted models |
| **pi** (earendil-works) | MIT | `openai-completions`, `openai-responses`, `anthropic-messages`, `google-generative-ai` | `~/.pi/agent/models.json`: provider with `baseUrl`, `api`, `apiKey`, `models[]` | `pi -p` (**UNVERIFIED**) | — |
| **Amp** (Sourcegraph/Amp) | Proprietary | Amp's own backend | No custom endpoint; model routing only through Vercel AI Gateway key | — | **Cannot use mux** |
| **Cursor CLI** (`cursor-agent`) | Proprietary | Cursor's backend | BYOK explicitly excludes the CLI (OpenAI help article 20001506) | — | **Cannot use mux** |
| **OpenHands** | MIT | LiteLLM (any) | `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL=openai/code` (**UNVERIFIED** for the 2026 CLI; covered in `openhands.md`) | headless mode | — |

Practical reading of the table: **today** mux can drive Claude Code, OpenCode, Kilo, Qwen Code, Crush, Aider, Goose,
Cline, Copilot CLI, Droid and pi. **Codex needs `/v1/responses`** and Gemini CLI needs a Gemini endpoint; Amp and
Cursor CLI cannot be pointed at any gateway.

---

## Claude Code

Licence: proprietary (Anthropic Commercial Terms). Docs read (not copied — closed): code.claude.com
`/docs/en/llm-gateway`, `/docs/en/llm-gateway-protocol`, `/docs/en/model-config` (fetched 2026-11-30).

**API shape.** Anthropic Messages: `POST /v1/messages?beta=true` (path match, not URL), optional
`POST /v1/messages/count_tokens` (without it Claude Code estimates from characters), a `HEAD /api/hello` warm-up probe it
can do without, and `GET /v1/models?limit=1000` only when `CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY=1`. Discovery keeps
only ids containing `claude` or `anthropic`, so mux's routes (`code`, `agent`) never appear there; name them in env vars.

**Config for mux** (`~/.claude/settings.json`, or the same names exported in the shell):

```json
{
  "env": {
    "ANTHROPIC_BASE_URL": "http://127.0.0.1:7070",
    "ANTHROPIC_AUTH_TOKEN": "mux-sk-…",
    "ANTHROPIC_MODEL": "code",
    "ANTHROPIC_DEFAULT_OPUS_MODEL": "smart",
    "ANTHROPIC_DEFAULT_SONNET_MODEL": "code",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL": "fast",
    "CLAUDE_CODE_SUBAGENT_MODEL": "code",
    "CLAUDE_CODE_MAX_CONTEXT_TOKENS": "131072",
    "CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS": "1",
    "CLAUDE_CODE_ATTRIBUTION_HEADER": "0",
    "CLAUDE_CODE_GATEWAY_HINT_HEADERS": "1",
    "DISABLE_PROMPT_CACHING": "1"
  }
}
```

Why each:
- `ANTHROPIC_AUTH_TOKEN` sends `Authorization: Bearer`; `ANTHROPIC_API_KEY` would send `x-api-key` (mux accepts both).
  With a gateway credential set, a saved claude.ai login is not sent.
- `ANTHROPIC_DEFAULT_HAIKU_MODEL` is the model for background work (titles, summaries, classifiers); behind a gateway
  with `ANTHROPIC_AUTH_TOKEN` the background model is otherwise the main model.
- `CLAUDE_CODE_MAX_CONTEXT_TOKENS`: since v2.1.323 Claude Code assumes **1M tokens** for an id it does not recognise
  and compacts only near that — far beyond a local model's window. Set it to the slot context mux really gives (see
  `local-coding-models.md`); it applies on its own to ids that do not start with `claude-`. Alternative:
  `CLAUDE_CODE_DISABLE_UNKNOWN_MODEL_WINDOW_ENFORCEMENT=1` makes it compact only after a recognised "prompt is too long"
  error — mux does not produce Anthropic's wording, so do not rely on that.
- `CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS=1` stops `context_management`, `strict`/`defer_loading` tool fields,
  `output_config.format`/`task_budget` and MCP tool search. mux drops them anyway (it rebuilds the body in
  `api/anthropic.ts` `toOpenAI`), so this mostly keeps the request smaller and honest.
- `CLAUDE_CODE_ATTRIBUTION_HEADER=0`: the attribution block is stable per conversation since v2.1.181, so it does not
  break llama.cpp's prefix cache; turning it off just removes noise from the local model's prompt. Optional.
- `CLAUDE_CODE_GATEWAY_HINT_HEADERS=1` (v2.1.273+): sends `x-claude-code-request-class` (main / subagent / compaction /
  auxiliary), `x-claude-code-agent-type`, `x-claude-code-prompt-id`, `x-claude-code-prev-tool-durations`. Always sent:
  `x-claude-code-session-id`, `x-claude-code-agent-id`, `x-claude-code-parent-agent-id`. mux ignores all of them today
  (gap 6).
- `DISABLE_PROMPT_CACHING=1` only stops `cache_control` markers, which mux drops anyway; llama.cpp's own prefix cache is
  unaffected. Omit it if mux ever forwards to Anthropic natively (gap 7).

Headless: `claude -p "task" --output-format stream-json --permission-mode …`; see `claude-code-headless.md` for the
flags (another researcher's file).

**What is lost on mux's models:**
- **WebSearch** is a server tool (`web_search_*` type, no `input_schema`): mux's `toOpenAI` drops tools without
  `input_schema`, so it silently disappears. **WebFetch** still runs client-side, but Claude Code's domain safety
  check and fast mode call `api.anthropic.com` directly (blocked offline: harmless).
- The **advisor** tool, **adaptive thinking/effort**, **context management**, **1M context**, **interleaved thinking**:
  sent, but mux drops the fields; the model behind is not Claude.
- **Prompt caching** as Anthropic bills it: `cache_control` is dropped; llama.cpp caches prefixes on its own.
- **Mid-conversation `role: "system"` entries**: Claude Code sends them for unrecognised model ids. mux turns
  block-content ones into user messages but passes a string one through as `system`; Qwen3.6's chat template raises
  `System message must be at the beginning.` (read in `Qwen/Qwen3.6-35B-A3B/chat_template.jinja`) → gap 3.
- Claude Code aborts a stream when **no bytes arrive** within its idle watchdog; mux writes nothing (not even
  `message_start`) until the model's first token, so a long cold prefill on the Mac can trip it → gap 2.
- Support: Anthropic "doesn't support routing Claude Code to non-Claude models through any gateway" (llm-gateway page).

## Codex CLI

Licence Apache-2.0. Source: `openai/codex` @ `59ac39a` (2026-11-17), copied into `sources/codex/`.

**API shape: Responses only.** `codex-rs/model-provider-info/src/lib.rs`: `enum WireApi { Responses }`; the value
`"chat"` now fails with *"`wire_api = "chat"` is no longer supported. How to fix: set `wire_api = "responses"`…"*
(discussion openai/codex#7782). The built-in `ollama-chat` provider was removed the same way. Codex parses the
Responses SSE stream: `response.created`, `response.output_item.added/.done`, `response.output_text.delta`,
`response.function_call_arguments.delta`, `response.custom_tool_call_input.delta`, `response.reasoning_*`,
`response.completed`, `response.failed`, `response.incomplete`. Over HTTP it sends `previous_response_id: None` with the
whole input every turn, plus `store`, `include`, `reasoning`, `prompt_cache_key` (`codex-rs/codex-api/src/common.rs`),
so a **stateless** `/v1/responses` translated to chat is enough — exactly what llama.cpp's own `/v1/responses` does
("This endpoint works by converting Responses request into Chat Completions request", llama.cpp server README).

**Config for mux once mux has `/v1/responses`** (`~/.codex/config.toml`; provider fields from
`ModelProviderInfo`):

```toml
model = "code"
model_provider = "mux"
model_context_window = 131072          # config.schema.json: tells Codex the real window
model_auto_compact_token_limit = 110000

[model_providers.mux]
name = "mux"
base_url = "http://127.0.0.1:7070/v1"
env_key = "MUX_API_KEY"                 # export MUX_API_KEY=mux-sk-…
wire_api = "responses"
# http_headers = { "x-mux-agent" = "codex" }
request_max_retries = 4
stream_idle_timeout_ms = 300000
```

One-off: `codex exec -c 'model_providers.mux={name="mux",base_url="http://127.0.0.1:7070/v1",env_key="MUX_API_KEY",wire_api="responses"}' -c model_provider=mux -m code --json "task"`.

**Until mux has `/v1/responses`**, the only route is Codex's `--oss --local-provider ollama|lmstudio` pointed at a
local server that speaks Responses (llama-server has `/v1/responses`), which bypasses mux. Headless: `codex exec`
(`--json` JSONL events, `--output-last-message FILE`, `--output-schema FILE`, `--ephemeral`, `--skip-git-repo-check`).

Lost off OpenAI: hosted web search (`supports_standalone_web_search`), remote compaction, websockets, encrypted
reasoning carry-over, ChatGPT-login features (cloud tasks).

## OpenCode 2

Licence MIT. Source: `anomalyco/opencode` @ `db1d7b9` (2026-11-17); `services/site/src/docs/content/providers.mdx`,
`models.mdx` copied. OpenCode 2 uses `providers` (plural) with `package` + `settings`; V1's
`provider`/`npm`/`options` is the Kilo format below.

```jsonc
// ~/.config/opencode/opencode.jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "model": "mux/code",
  "providers": {
    "mux": {
      "name": "mux",
      "env": ["MUX_API_KEY"],
      "package": "@opencode/ai/providers/openai-compatible",
      "settings": { "baseURL": "http://127.0.0.1:7070/v1" },
      "headers": { "x-mux-agent": "opencode" },
      "compatibility": { "maxTokensField": "max_tokens" },
      "models": {
        "code":  { "name": "mux code",  "limit": { "context": 131072, "output": 16384 }, "capabilities": { "tools": true, "input": ["text", "image"], "output": ["text"] } },
        "agent": { "name": "mux agent", "limit": { "context": 131072, "output": 16384 } },
        "fast":  { "name": "mux fast",  "limit": { "context": 32768,  "output": 4096 } }
      }
    }
  }
}
```

For an unknown model OpenCode assumes a 200,000-token context and 32,000 output: set `limit`. `maxTokensField` is
optional (mux reads both `max_tokens` and `max_completion_tokens`). Reasoning streamed in `reasoning_content` is read
automatically (`compatibility.reasoningField`). Headless: `opencode run "task"` (`--format json`,
`packages/cli/src/run/run.ts`), `--model mux/code`. Nothing vendor-bound is lost.

## Kilo CLI

Licence MIT; "a fork of OpenCode" (README). Source `Kilo-Org/kilocode` @ `d567d2a`; docs copied. Format is OpenCode V1:

```jsonc
// ~/.config/kilo/kilo.jsonc
{
  "provider": {
    "mux": {
      "npm": "@ai-sdk/openai-compatible",
      "name": "mux",
      "options": { "baseURL": "http://127.0.0.1:7070/v1", "apiKey": "{env:MUX_API_KEY}" },
      "models": { "code": { "name": "mux code", "limit": { "context": 131072, "output": 16384 }, "tool_call": true } }
    }
  },
  "model": "mux/code"
}
```

`npm` may also be `@ai-sdk/anthropic` (Messages) or `@ai-sdk/openai` (Responses). Headless: `kilo run --auto "task"`.
The `{env:…}` substitution is OpenCode V1 syntax (**UNVERIFIED** in Kilo's docs; a literal key also works).

## Qwen Code

Licence Apache-2.0. Source `QwenLM/qwen-code` @ `a9744f0` (2026-11-17); `model-providers.md`, `auth.md`, `headless.md`
copied. Simplest:

```bash
export OPENAI_API_KEY=mux-sk-… OPENAI_BASE_URL=http://127.0.0.1:7070/v1 OPENAI_MODEL=code
qwen -p "task" --output-format stream-json --approval-mode yolo   # approval flag name: see headless.md
```

Several models in `~/.qwen/settings.json`:

```json
{
  "env": { "MUX_API_KEY": "mux-sk-…" },
  "modelProviders": {
    "openai": [
      { "id": "code",  "name": "mux code",  "envKey": "MUX_API_KEY", "baseUrl": "http://127.0.0.1:7070/v1" },
      { "id": "agent", "name": "mux agent", "envKey": "MUX_API_KEY", "baseUrl": "http://127.0.0.1:7070/v1" }
    ]
  },
  "security": { "auth": { "selectedType": "openai" } },
  "model": { "name": "code" }
}
```

`wireApi` defaults to `chat-completions` (`responses` optional). Qwen Code is Gemini CLI's fork tuned for Qwen's
tool-call format, so it suits mux's Qwen models best. Lost: Qwen OAuth free tier; web search needs its own provider key.

## Gemini CLI

Licence Apache-2.0. Source `google-gemini/gemini-cli` @ `4fa64e7`. It speaks only the Gemini API through
`@google/genai`; `GOOGLE_GEMINI_BASE_URL` ("Overrides the default base URL for Gemini API requests (when using
gemini-api-key authentication). Must be … HTTPS unless pointing to localhost") changes the host, not the protocol. Its
only local-model feature routes *routing decisions* to a local Gemma through LiteRT-LM. **mux cannot serve it** without
a Gemini-shaped endpoint (`POST /v1beta/models/{model}:streamGenerateContent?alt=sse`, `x-goog-api-key`) — gap 8. Use
Qwen Code (its fork) instead. Headless: `gemini -p … --output-format json|stream-json`.

## Crush

Licence **FSL-1.1-MIT** (Functional Source License: source-available, converts to MIT two years after each release) —
not open source today, so nothing was copied. Source read: `charmbracelet/crush` @ `a6ce533` README. Crush now
configures through a `crushrc` (Bash with builtins; `./.crushrc`, `./crushrc`, `~/.config/crush/crushrc`):

```bash
# ~/.config/crush/crushrc
provider add mux --type completions \
  --base-url "http://127.0.0.1:7070/v1" \
  --api-key "$MUX_API_KEY"
model add mux/code  --name "mux code"  --context-window 131072 --default-max-tokens 16384
model add mux/fast  --name "mux fast"  --context-window 32768  --default-max-tokens 4096
```

Types: `completions` for "non-OpenAI providers that have OpenAI-compatible APIs", `responses` for OpenAI, `messages`
for Anthropic-compatible (so `--type messages --base-url http://127.0.0.1:7070/v1` also works). With an empty model list
it auto-discovers from `/v1/models` (mux's route entries carry no `context_length` — gap 9). Headless:
`crush run -q -m mux/code "task"`, `--small-model`, `-y` / `-yy` to skip permission prompts.

## Aider

Licence Apache-2.0. Source `Aider-AI/aider` @ `5dc9490` (last commit 2026-05-22). LiteLLM underneath:

```bash
export OPENAI_API_BASE=http://127.0.0.1:7070/v1 OPENAI_API_KEY=mux-sk-…
aider --model openai/code --message "task" --yes-always --no-auto-commits
```

Unknown models get LiteLLM defaults; add `.aider.model.settings.yml` / `.aider.model.metadata.json` for edit format and
context (the Aider docs pages for those were not copied). Aider is not a tool-calling agent (it edits by diff formats),
so it is the most tolerant of weak tool-calling.

## Goose

Licence Apache-2.0. Source `block/goose` @ `eb4f412`; `providers.md`, `headless-goose.md`, `goose-cli-commands.md`
copied.

```bash
export GOOSE_PROVIDER=openai GOOSE_MODEL=code
export OPENAI_HOST=http://127.0.0.1:7070 OPENAI_BASE_PATH=v1/chat/completions OPENAI_API_KEY=mux-sk-…
goose run --no-session --with-builtin developer --output-format stream-json -t "task"
```

Or a custom provider `~/.config/goose/custom_providers/mux.json`:
`{"name":"mux","engine":"openai","display_name":"mux","api_key_env":"MUX_API_KEY","base_url":"http://127.0.0.1:7070/v1/chat/completions","models":[{"name":"code","context_limit":131072}],"headers":{"x-mux-agent":"goose"},"supports_streaming":true,"requires_auth":true}`
(note `base_url` is the full chat-completions URL there). A key put in `config.yaml` is ignored.

## Cline CLI

Licence Apache-2.0. Source `cline/cline` @ `146894b`. `cline auth -p <provider> -k <key> -m <model> -b <baseurl>`;
the SDK names the provider `openai-compatible` (`docs/sdk/model-providers.mdx`); the CLI's accepted id for it is
**UNVERIFIED** (run `cline auth` interactively once and read the config it writes). Headless: `cline --json "task"` (a
prompt "Runs in yolo mode by default; pass --auto-approve false (or --act/--plan) to opt out").

## Copilot CLI, Factory Droid, pi (closed or not cloned)

- **Copilot CLI** (proprietary; docs.github.com "Using your own LLM models in GitHub Copilot CLI", fetched
  2026-11-30): BYOK since 2026-04-10. Provider types `openai` (default; Chat Completions, `"wireApi": "completions"`
  default, `"responses"` optional), `azure`, `anthropic`; `maxPromptTokens`/`maxOutputTokens` per model (an unknown model
  "can default to 128,000 prompt tokens"); the model "must support tool calling and streaming"; `COPILOT_PROVIDERS_CONFIG`
  points at the providers file; `copilot --model mux/code`; `COPILOT_OFFLINE=true` keeps GitHub out. The providers file
  path and env-var-only form (`COPILOT_PROVIDER_BASE_URL`, seen in third-party guides) are **UNVERIFIED**.
- **Factory Droid** (proprietary; docs.factory.ai BYOK): `customModels` in `~/.factory/settings.json` with
  `provider: "generic-chat-completion-api"`, `baseUrl: "http://127.0.0.1:7070/v1"`, `apiKey: "${MUX_API_KEY}"`. Its
  `openai` provider uses Responses. Exact field list **UNVERIFIED** (from search summaries).
- **pi** (MIT; `@earendil-works/pi-coding-agent` docs/models.md): `~/.pi/agent/models.json`
  `{"providers":{"mux":{"baseUrl":"http://127.0.0.1:7070/v1","api":"openai-completions","apiKey":"mux-sk-…","models":[{"id":"code"}]}}}`
  (shape **UNVERIFIED** beyond the docs' summary).

## Amp, Cursor CLI: cannot use mux

- **Amp**: model routing only through a Vercel AI Gateway key (ampcode.com manual, model routing); no custom endpoint.
  Third-party proxies (CLIProxyAPI, `AMP_API_URL`) exist but forward to subscriptions, not to a model server.
- **Cursor CLI**: "Cursor doesn't support Bring your own key in … the Cursor CLI" (OpenAI help article 20001506, which
  also says OpenAI plans to wind down its contract with Cursor around 2026-11-12).

## For a fleet on the Mac

- One tenant per fleet (or per agent kind) with `max_parallel` set, and `x-mux-agent` / `x-mux-trace-id` headers where
  the agent can add headers (OpenCode `headers`, Goose `headers`, Codex `http_headers`, Claude Code
  `ANTHROPIC_CUSTOM_HEADERS`). For Claude Code, mux should read `x-claude-code-session-id` itself (gap 6).
- Give every agent the real context window (Claude Code `CLAUDE_CODE_MAX_CONTEXT_TOKENS`, Codex
  `model_context_window`, OpenCode/Kilo `limit.context`, Crush `--context-window`, Goose `context_limit`, Copilot
  `maxPromptTokens`). Agents that assume 128k–1M will overflow a local slot otherwise.
- Which agent: Claude Code and OpenCode have the most complete harnesses that work on mux now; Qwen Code matches the
  Qwen models' tool format; Codex needs gap 1 first.
