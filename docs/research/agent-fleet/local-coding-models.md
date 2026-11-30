# Local models that can drive coding agents on the Mac Studio, and how many agents it can serve

Research of 2026-11-17 to 2026-11-30, for the agent fleet (`agents-on-mux.md`). Machine: Mac Studio **M3 Ultra, 96 GB**,
819 GB/s (`docs/research-local-llm.md`; bandwidth from zachrattner.com's table). mux's memory budget is 48 GB today
(handover: raising it to ~58–60 GB is pending).

This **adds to** `docs/research-models-2026-11.md` and `server/src/catalog-research-2026-11.ts`, which already hold the
vendor benchmarks for Qwen3.6-35B-A3B (SWE-V 73.4, TB2.0 51.5), Ornith-1.5-35B-A3B (SWE-V 79, TB2.1 67.8), Qwen3.8-27B
(TB2.1 73.0, SWE-Pro 61.7), Qwen3.6-27B (SWE-V 77.2), GLM-4.7-Flash (59.2), Devstral Small 2 (68.0), flint (74.2),
North Mini Code (67.6, secondary), Nanbeige4.3-33B (TB2.1 80.9), Nemotron 3.5 Lightning (70.1), Groot 19B-A3B, LFM2.5 —
not repeated here. New here: independent evidence, models up to 96 GB, KV-cache memory per agent, parallel throughput
on an M3 Ultra, and the recommendation for `code` / `agent`.

## How much to trust the numbers

- **No locally-runnable model is on an independent agentic leaderboard.** Terminal-Bench is now at **4.1**
  (tbench.ai, fetched 2026-11-30); its open-weight entries are all ≥ 300B (Kimi K3.1 Pro 59.7 %, GLM-5.3 41.2 %,
  DeepSeek V4.1 Flash 38.5 %, GLM-5.3-Flash 37.0 %, Qwen3.8-Max 27.0 %, all under Claude Code). Every number for a model
  that fits 96 GB is the **vendor's**, on older suites (SWE-bench Verified, Terminal-Bench 2.0/2.1), with the scaffold
  often unnamed.
- Aider's polyglot leaderboard has not moved since the repo's last commit (2026-05-22); no 2026-H2 models on it.
- The one hands-on, execution-checked comparison on this exact machine (M3 Ultra 96 GB, driven by Claude Code; Edward
  Chalupa, 2026-06-03, echalupa.com) disagrees with the vendor ranking: see below. Treat vendor numbers as a shortlist
  and measure with mux's own bench on the fleet's real tasks.

## Candidates that fit 96 GB

Sizes are the Q4 GGUFs in mux's catalog unless noted. KV per token computed from each model's `config.json` on Hugging
Face (fetched 2026-11-30): f16 K+V × full-attention layers × KV heads × head_dim. The Qwen3.5/3.6/3.8 and Coder-Next
models are hybrid (3 of 4 layers are Gated DeltaNet with a fixed-size state), which is why their KV is tiny.

| Model | Params (active) | Q4 weights | KV / token | KV at 128k | Recurrent state / slot | Licence | Agentic evidence |
|---|---|---|---|---|---|---|---|
| **Qwen3.6-35B-A3B** (mux's `agent` today) | 35B (3B) | 22.1 GB | 10 full layers × 2 × 256 → **20 KiB** | 2.5 GiB | ≈ 60 MiB (30 layers × 32×128×128 f32) | Apache-2.0 | vendor SWE-V 73.4, TB2.0 51.5; on this Mac **dropped** by the hands-on test for losing on coding and general tasks |
| **Ornith-1.5-35B-A3B** | 35B (3B), same arch | ≈ 22 GB | 20 KiB | 2.5 GiB | ≈ 60 MiB | per catalog | vendor SWE-V 79, TB2.1 67.8 (already in catalog); no independent run found |
| **Qwen3-Coder-Next** | 80B (3B), 512 experts / 10 | 48.5 GB (MLX 6-bit ≈ 64 GB wired) | 12 full × 2 × 256 → **24 KiB** | 3 GiB | ≈ 72 MiB | Apache-2.0 | vendor (card, arXiv 2603.00729): SWE-V 70.6, SWE-Multilingual 64.3, SWE-Pro 44.3, TB2.0 36.2. **Independent, this Mac**: 100 % on bugfix/refactor/edit-in-context/JS-bugfix (N=10), 58–60 tok/s gen, ~45 tok/s at 28k input, prefill ≈ 7,500 tok/s (oMLX), chosen as the daily Claude Code model |
| **Qwen3.8-27B** (dense hybrid) | 27B | 16.5 GB | 16 full × 4 × 256 → **64 KiB** | 8 GiB | ≈ 144 MiB | Apache-2.0 | vendor TB2.1 73.0, SWE-Pro 61.7 (catalog). Dense: the hands-on test found Qwen3.6-27B (same shape) ~3× slower than a 122B MoE (17–18 tok/s at 8-bit) |
| **Qwen3.5-122B-A10B** | 122B (10B) | ≈ 64 GB (MLX mxfp4, hands-on) | **UNVERIFIED** (not read) | — | — | Apache-2.0 | vendor SWE-V 72.0, TB2 49.4, BFCL-V4 72.2, TAU2 79.5 (card). Hands-on: 50–52 tok/s, but 69 % edit-in-context, 47 % JS bugfix |
| **gpt-oss-120b** | 117B (5.1B) | 62.8 GB (MXFP4) | 18 full × 8 × 64 → **36 KiB** (+128-token SWA on the other 18) | 4.5 GiB | — | Apache-2.0 | vendor SWE-V 62.4 (OpenAI model card, 2025; **not re-read** this pass). Harmony tool format: needs llama.cpp's gpt-oss parser |
| **GLM-4.7-Flash** | 30B (3B), MLA | 18.3 GB | MLA latent, ≈ 54 KiB (**UNVERIFIED**: depends on llama.cpp's MLA cache layout) | — | — | MIT | vendor SWE-V 59.2, τ² 79.5 (catalog) |

What does not fit: DeepSeek V4.x, GLM-5.3 / 5.3-Flash (321B), Kimi K3 (≥ 594 GB), MiniMax M3, Qwen3.8-Flash-Next
(180B, ~6 shards at Q8). The hands-on test did run "DS4 V4 Flash" at ~80 GB through a custom `ds4-server` (22 tok/s,
~300 tok/s prefill); that build is **UNVERIFIED** and leaves no memory for anything else.

### Why the hands-on result matters

Chalupa's test (Claude Code generating and running a Python harness; one model loaded at a time; executed tests, not
impressions) found: Coder-Next 6-bit 100 % on every coding task and ~20 % faster than the 122B; the 122B unreliable on
JS and in-place edits; dense 27B ~3× slower than the 122B MoE; the previous default **Qwen3.6-35B-A3B-8bit dropped**;
Coder-Next at mxfp8 *regressed* (33 % refactor) vs 6-bit — "test each quantization on your specific tasks". It is one
person's small suite (N=10), June 2026, before Qwen3.8 and Ornith 1.5; but it is the only execution-checked agentic
comparison on this exact machine. mux's `catalog-research-2026-11.ts` recommends demoting Coder-Next on vendor numbers;
this evidence says measure it first.

## Speed with several agents at once (llama.cpp, M3 Ultra)

Primary source: llama.cpp issue #29335 (2026-09-23), the author's re-test with `llama-batched-bench` (master build
11148, `-kvu -fa on -b 2048 -ub 512 -ntg 128`, unique prompts, **32k context per sequence**) on an M3 Ultra:

| Model (Q8_0) | 1 sequence | 2 | 4 | per agent at 4 |
|---|---|---|---|---|
| Qwen3.6-35B-A3B | 79.8 tok/s | 104.1 | 120.0 | 30 |
| Qwen3.5-27B (dense) | 19.6 | 30.8 | 36.1 | 9 |
| Qwen3.8-Flash-Next (180B MoE) | 29.6 | 38.2 | 43.8 | 11 |

Polling `/slots` on a running llama-server agreed within ~2 %. The issue's first numbers ("collapse" to 5 tok/s at 16k
with 8 streams) were the author's measurement error, per ggerganov and the author; do not cite them. mux measured
≈ 80 tok/s single-stream for Qwen3.6-35B-A3B at Q4 (catalog note), consistent with the Q8 figure.

Decode scales sub-linearly (MoE expert reads are shared across a batch only partly): 4 agents get ~1.5× the total of
one. A Q4 build reads fewer bytes per token, so expect somewhat higher numbers than Q8 (**UNVERIFIED** on this Mac).

## How many agents can one Mac Studio serve

### Memory

For mux's `agent` model (Qwen3.6-35B-A3B Q4) with 4–8 agents at a 128k window each, **if** the KV is one shared pool:

| Item | GB |
|---|---|
| Weights (Q4_K_M) + mmproj | ≈ 23 |
| KV, unified pool sized for the agents' *live* tokens: 8 agents × ~60k live tokens × 20 KiB | ≈ 9.4 |
| Recurrent state, 8 slots × 60 MiB | ≈ 0.5 |
| Host prompt cache (`--cache-ram`, mux default 4096 MiB; counted half) | 2–8 |
| Compute buffers (llama.cpp defaults for chat models) | **UNVERIFIED**, ~1–2 |
| **Total** | ≈ 37–45 |

So memory is not what limits an MoE-A3B fleet: 8 agents fit in mux's 48 GB budget with this model alone. With
Coder-Next (48.5 GB Q4 + ~12 GB KV) it is ~62 GB — the budget must go to ~64 GB and nothing else big may be loaded. A
dense 27B (64 KiB/token) costs 3× the KV per agent. gpt-oss-120b (63 GB + 36 KiB/token) leaves room for ~2–3 agents.

**Caution, mux's launch line today:** `server/src/runtime/manager.ts` starts chat models with `-c <ctx> --jinja --parallel <N>` (line 126)
and no `--kv-unified` (a model's `extra_args` can add it; none does today). llama.cpp enables the unified KV only when the slot count is auto ("default: enabled if number of
slots is auto"), and with separate per-slot buffers each slot gets `-c` ÷ `-np` (server README). With
`qwen3.6-35b-a3b` at `ctx 65536, parallel 2` each agent has **32k** — less than Claude Code's or Codex's system prompt
plus a few files. See gap 10 in `mux-gaps-for-agents.md`.

### Throughput

An agent is not decoding all the time: each turn is prefill of what changed (tool output, a file: typically 1–10k
tokens; ~all of the history is a cache hit if the slot kept it), then 100–1,000 output tokens, then a tool run
(tests, builds, greps: seconds to minutes) during which it uses no GPU. Assumptions (**UNVERIFIED**, to be measured
from mux's request log once a fleet runs): a turn = 3k new prompt tokens + 400 output tokens; tool time ≈ turn time.

- 4 agents decoding together at ~30 tok/s each: 400 tokens ≈ 13 s, plus prefill (35B-A3B prefill on M3 Ultra is
  in the thousands of tok/s — Coder-Next measured ≈ 7,500 tok/s on oMLX; llama.cpp figure **UNVERIFIED**) ≈ 1–2 s.
  Turn ≈ 15 s; with tool time, each agent is GPU-active about half the time.
- So **~4 concurrent decoders ≈ 6–8 agents** working at a pace that still feels interactive (~30 tok/s while
  decoding). Beyond ~8 parallel decoders, per-agent speed falls under ~15 tok/s and turns stretch past a minute;
  background/batch agents can go further (12–16) if latency does not matter.
- Dense 27B-class models: ~2 agents. Coder-Next (3B active, similar to 35B-A3B per token, **UNVERIFIED** in llama.cpp
  batching): plan 4–6. gpt-oss-120b: 2–3.
- One heavy agent per Mac is the advice of zachrattner.com for *dense* Qwen3.8-27B ("the workload saturates the GPU");
  the batched-bench numbers say an A3B MoE does much better.

### Prompt caching across agents

- llama.cpp keeps each slot's KV and reuses the longest common prefix of the next request; a request goes to the slot
  whose cached prompt is most similar. Host-RAM prompt cache (`--cache-ram`, default 8192 MiB in the current README; mux
  sets 4096) saves idle slots and restores them (`--cache-idle-slots`, default on). With 8 agents of 60k tokens at
  20 KiB/token (~1.2 GB each), 4 GiB holds only ~3 agents' prefixes: raise it to 12–16 GB for the fleet model.
- Hybrid (DeltaNet) models cannot roll back recurrent state to an arbitrary prefix; llama.cpp keeps per-slot context
  checkpoints (`--ctx-checkpoints`, default 32) to make prefix reuse work. An agent whose history only grows (Claude
  Code's attribution block is stable per conversation since v2.1.181) reuses well; compaction or an edited earlier
  message forces a full re-prefill.
- Agents of the **same kind** share the system prompt + tool definitions prefix (Claude Code: ~tens of thousands of
  tokens, **UNVERIFIED** size). With a unified KV, llama.cpp can serve a new agent's prefix from another slot's cache
  only via the host cache copy, not by sharing KV pages (**UNVERIFIED**; omlx advertises prefix sharing with
  copy-on-write — `docs/research-local-llm.md`).
- mux's affinity (`x-mux-affinity` / trace id / conversation opening) already keeps one run on one model, which is what
  keeps it on a warm slot.

## Recommendation for mux's routes

1. **`agent` and `code` for the fleet: keep Qwen3.6-35B-A3B as the default now, and bench two challengers on the
   fleet's real tasks before switching** — Ornith-1.5-35B-A3B (drop-in: same arch, same memory, best vendor numbers in
   the 3B-active class) and Qwen3-Coder-Next (best independent evidence on this Mac, but 48.5 GB at Q4 — it would be the
   only big model loaded). Measure execution-checked pass rate per agent harness (Claude Code, OpenCode, Qwen Code), not
   chat quality. Do the Q4 vs Q6 check the hands-on test recommends.
2. Launch the fleet model with **`--parallel 6 --kv-unified -c 393216`** (6 × 64k live, or `-c 262144` + per-agent
   window 128k relying on not all being full) and `--cache-ram 16384`; give the agents the per-agent window they really
   have (`agents-on-mux.md`, last section). Raise mux's budget to ~60 GB for it. Values are a starting point
   (**UNVERIFIED** on this Mac): confirm with `llama-batched-bench -npl 1,2,4,6,8` at 32k on the Q4 GGUF.
3. `smart` stays Qwen3.8-27B for single hard tasks (quality per vendor numbers), not for a fleet: dense, 3× the KV.
4. `fast` for agents' background calls (titles, summaries; Claude Code's Haiku slot, Crush's small model): a small model
   already on `fast`, so they do not take slots from the coding model.
5. Do not route a fleet to gpt-oss-120b or a 122B MoE: one or two agents at a time and the whole memory budget.

## Sources

- llama.cpp issue #29335, Metal batching on M3 Ultra, with the `llama-batched-bench` re-test:
  https://github.com/ggml-org/llama.cpp/issues/29335
- llama.cpp server README (`--parallel`, `--kv-unified`, `--cache-ram`, `--ctx-checkpoints`, `/v1/responses`,
  `/v1/messages`, `/v1/messages/count_tokens`): https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md
- Edward Chalupa, "How Claude Code and I picked my local coding model", 2026-06-03:
  https://echalupa.com/blog/local-llm-benchmark-mac-studio-m3-ultra
- Zach Rattner, "Qwen 3.8 on a Mac: local agentic coding on Apple silicon": https://zachrattner.com/projects/ai-mac-cluster/agentic-coding
- Terminal-Bench 4.1 leaderboard: https://www.tbench.ai/leaderboard
- Model cards / configs: https://huggingface.co/Qwen/Qwen3-Coder-Next, https://huggingface.co/Qwen/Qwen3.5-122B-A10B,
  `config.json` of Qwen/Qwen3.6-35B-A3B, Qwen/Qwen3-Coder-Next, Qwen/Qwen3.8-27B, openai/gpt-oss-120b,
  zai-org/GLM-4.7-Flash, ornith-ai/Ornith-1.5-35B-A3B; `chat_template.jinja` of Qwen/Qwen3.6-35B-A3B.
- Secondary, not relied on: willitrunai.com / siliconscore.com M3 Ultra 96 GB pages (auto-generated estimates).
