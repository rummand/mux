# Hosted background agents: Jules, Devin, Factory

Closed products; nothing copied verbatim. Accessed 2026-11-30. Pricing figures from third-party sources are marked.

## Google Jules

| | |
|---|---|
| URL | https://jules.google ; API announcement https://blog.google/innovation-and-ai/models-and-research/google-labs/jules-tools-jules-api/ |
| Licence | Proprietary (Google). |
| Status | Out of beta Aug 2025; Jules Tools CLI and Jules API (alpha, `jules.googleapis.com/v1alpha`, UNVERIFIED path) Oct 2025. |

Asynchronous agent that clones a GitHub repo into a Google cloud VM, plans, edits, and returns a PR/diff. Start tasks
from the web UI, the `jules` CLI ("Jules Tools"), the REST API, or by adding the label `jules` to a GitHub issue
(Jules GitHub App required). Model: Google's Gemini models only; no custom base URL → cannot use mux. Not
self-hostable. Limits/pricing (UNVERIFIED, sources disagree): free 15 tasks/day, 3 concurrent; Google AI Pro ~100/day,
15 concurrent; Ultra ~300/day, 60 concurrent. **Fit:** cheap parallel PR generation from issue labels using Google's
models; no mux integration.

## Cognition Devin

| | |
|---|---|
| URL | https://devin.ai ; docs https://docs.devin.ai |
| Licence | Proprietary SaaS. |
| Status | Mature commercial product; 2026 self-serve plans Free / Pro ~$20/mo / Max ~$200/mo with quotas, ACUs on Enterprise (UNVERIFIED, third-party pricing guides; Cognition announced the switch from per-ACU in April 2026 per Lindy). |

Cloud VMs per session, Slack/Linear/Jira/GitHub integrations, playbooks, REST API (v3) to create and monitor
sessions. Linear: assign a ticket to Devin (default playbook), add a playbook label, or @mention Devin (docs
docs.devin.ai/integrations/linear). Results: PRs plus session logs. Models are Cognition's choice; no custom base URL;
enterprise VPC deployment exists (UNVERIFIED details). **Fit:** a turnkey "assign tickets to an agent" service; cannot run
on the Mac or use mux.

## Factory (Droids)

| | |
|---|---|
| URL | https://factory.ai ; docs moved to https://docs.factory.com |
| Licence | Proprietary (CLI and platform). |

Droid CLI + web platform. **`droid exec`** is a headless mode "designed for automation workflows" (CI, scripts).
Integrations with GitHub, Linear, Jira, Slack on the platform side. **Custom models (BYOK)** in
`~/.factory/settings.json` → `customModels[]` with `model`, `provider` (`anthropic`, `openai`,
`generic-chat-completion-api`, `bedrock-converse`), `baseUrl`, `apiKey` (`${VAR}` allowed). The
`generic-chat-completion-api` provider targets OpenAI Chat Completions ("OpenRouter, Fireworks, Together AI, Ollama,
vLLM…"), so **`baseUrl: http://127.0.0.1:7070/v1` → mux works** for the CLI; custom models are CLI-only (not in Factory's
web/mobile) and keys stay local. Factory says only official Anthropic/OpenAI models are "fully tested". Pricing: Factory
subscription tokens for Factory-hosted models (not checked). **Fit:** the one closed agent CLI here that can be
pointed at mux's chat-completions endpoint and run headless on the Mac; still needs a dispatcher. Beads has `bd setup
factory`.

## Sources

- Jules: https://blog.google/innovation-and-ai/models-and-research/google-labs/jules-tools-jules-api/ ; https://jules.google/docs/changelog ; https://techcrunch.com/2025/10/02/googles-jules-enters-developers-toolchains-as-ai-coding-agent-competition-heats-up ; pricing (UNVERIFIED) https://www.morphllm.com/comparisons/jules-google-coding-agent
- Devin: https://docs.devin.ai/integrations/linear.md ; https://docs.devin.ai/admin/billing/usage ; pricing (UNVERIFIED) https://www.lindy.ai/blog/devin-pricing , https://usagebar.com/blog/devin-pricing-and-rate-limits
- Factory: https://docs.factory.com/cli/byok/overview.md ; https://docs.factory.ai/cli/droid-exec/overview
