# Ideogram 4.6 Dev on mux (2026-12-18): for the owner only

Ideogram 4.6 Dev is a 9.3B image model for text to image and precise edits, with readable text in pictures. Ideogram
published its weights on Hugging Face on 9–10 December 2026. The owner asked for it on mux and decided it is **for the
owner only** (owner, 2026-12-18: "Only for the owner me we will use it"). It is never offered to Thread's customers.

## What is installed

| Piece | Where | Licence |
|---|---|---|
| Code (`ideogram4` 0.1.0, `run_inference.py`) | `~/.mux/src/ideogram4.6` (github `ideogram-oss/ideogram4.6` @ `8d4685d`) | Apache-2.0 |
| Python runtime | `~/.mux/ideogram46-venv` (Python 3.12, torch 2.16 with MPS, transformers 5.27, accelerate, peft, bitsandbytes) | — |
| Weights, fp8 (21.2 GB) | `~/.mux/models/ideogram-4.6-dev-fp8` (Hugging Face `ideogram-ai/Ideogram-4.6-dev-fp8`, gated) | Ideogram Non-Commercial Model Agreement |

The fp8 build was picked over bf16 (38 GB) for the disk: the Mac had 56 GB free, and bf16 would have left 17 GB.
The nf4 build runs only on CUDA and ROCm, not on the Mac. fp8 isn't in Diffusers; it runs through Ideogram's own
runner (`run_inference.py --weights-repo …`). The magic prompt runs locally from its LoRA in the same repo; its hosted
option (OpenRouter) is never used, so nothing leaves the Mac.

## The licence, read from the file

`model_licenses/LICENSE-IDEOGRAM-4-6-NON-COMMERCIAL` in the weights repo, 3,241 words, SHA-256 `e964eeed3f883008…`,
read 2026-12-18. A reading, not legal advice.

- **Allowed:** non-commercial use (personal research and experiments, and a company's testing, evaluation and R&D in a
  non-production environment), and commercial use while the licensee and its affiliates together earn under US$1M a
  year (60 days' grace after crossing it).
- **Not allowed without a separate written agreement with Ideogram:** running a "Model Service", meaning the model's
  functionality offered to third parties through an API, SDK, endpoint, hosting or marketplace, or white-label resale;
  charging for access to a copy of the weights; and routing use through a smaller company to stay under the revenue cap.
  End users who only use a product through its own interface, with no copy of the model and no programmatic access,
  don't make it a Model Service.
- **Never:** military or surveillance use, biometric processing, anything that violates people's rights (including
  publicity rights), unlawful content (including CSAM and non-consensual intimate images), privacy-law breaches, or
  automated decisions in high-risk areas. Ideogram's Acceptable Use Policy (ideogram.ai/legal/usage-policy) is part of
  the agreement.
- **Must:** label outputs as AI-generated where the law requires it (Thread and mux label every picture anyway), and
  never remove or weaken Ideogram's own filters or watermarks.
- **If a copy of the weights or a fine-tune is ever shared:** the same or stricter terms, a copy of the agreement, a
  NOTICE file with Ideogram's attribution line (in the licence, section 3), a note on every modified file, and no claim
  that Ideogram endorses it. Nobody plans to share the weights.
- Ideogram may end the licence at any time with notice. New York law governs.

## Why owner-only

Thread is going commercial (Thread handover, 2026-12-18). Serving this model to Thread's customers through the API,
MCP or a hosted route could make Thread a Model Service, which needs Ideogram's agreement. The owner's own use is
inside the licence. So: a mux route for the owner's gateway key, and in Thread a node only the instance owner sees and
runs (403 for anyone else, like Claude on the owner's Mac). Opening it to anyone else waits on a written agreement.

## First run on the Mac (2026-12-18)

1024 × 1024, seed 7, the Turbo preset (12 steps), magic prompt off, `--device mps`: **216 s in all, about 2½ min of it
loading**, peak memory footprint **43 GB**. A poster with two lines of text came out with both lines spelled exactly.
It framed the poster as a mockup on a checkerboard: ask for "full-bleed" when the picture should fill the frame.

**One local patch** (marked in the file): `src/ideogram4/scheduler.py` computed the schedule in float64 on the
caller's device, and Apple's MPS has no float64; it now computes on the CPU and hands the result back (same numbers:
0.185017 on both). The clone is installed editable (`uv pip install -e .`), so the patch is what runs.

**Safety screening:** the runner's own prompt screening is Hive, a hosted service; it is off (no cloud vendors on mux).
The route takes the owner's calls through Thread, whose illegal-content checks, output checks and AI label apply.

## How it is served (2026-12-18)

| Piece | What |
|---|---|
| Server | `server/images/ideogram_server.py`, launchd `com.mux.ideogram` on 127.0.0.1:8320, the venv above, log `~/.mux/logs/ideogram.log` |
| Model | `ideogram-4.6-dev-fp8`, backend `external`, **`caps.optIn`**: no tenant reaches it unless its `allowed` names it |
| Routes | `image-ideogram` (text to image) and `image-edit-ideogram` (up to 4 references, the first is the picture edited), here and on Railway (`mac-studio/ideogram-4.6-dev-fp8`) |
| Who | `thread` has `+image-ideogram`, `+image-edit-ideogram` on Railway; this Mac's `gateway-railway` has `+ideogram-4.6-dev-fp8`. Thread's server runs it for its instance owner only. |
| Deploy | `./deploy/ideogram.sh` (checks the code commit, the MPS patch and the licence's SHA-256, runs the tests, starts the service, registers model and routes, one test picture); `--no-test`; `--railway` for the gateway |

Async jobs only (`POST /v1/images/jobs`, as Qwen-Image): a picture is ~1 min warm and ~3½ cold, and a cold one is close
to Railway's 5-minute cut. Body: `{model, prompt, size: "WxH" (multiples of 16, 256–4096 a side, ≤16 MP, ≤6:1), seed,
images: [base64, up to 4], magic_prompt: true}`. One job at a time (a second is a 503 at once); it needs 40 GB free to
load (`MUX_IDEOGRAM_NEED_GB`) and 8 GB once loaded, else a 503 in words; let go after 10 idle minutes. Steps are
counted by a forward hook on the transformer (Ideogram's pipeline has no callback), which also stops a cancelled job
between two steps; the job is `in_progress` at step 0 while the model loads. The magic prompt, when asked, runs locally
from the LoRA in the weights folder. Prompts and pictures are never logged or written to disk.

**Proven live** (2026-12-18): Thread's key through Railway to the Mac, a 1024×1280 travel poster ("FAROE ISLANDS",
"NORTH ATLANTIC"), seed 11, **267 s from cold** (about 155 s of it loading), both lines spelled exactly.
Tests: `python3 server/images/test_ideogram_server.py` (stand-ins for torch and ideogram4).
