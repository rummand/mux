# VoiceStudio on the Mac Studio (local voice backend test) and Elin's voice

Owner said yes on 2026-12-27: run VoiceStudio (github.com/debpalash/VoiceStudio, the **AGPL-3.0 open-source edition
only, never the closed Pro build**) on the Mac Studio as a voice backend behind mux, and design a voice for Elin (a
fictional character) with Qwen3-TTS VoiceDesign. This step is a **local-only test**: no mux model, no route, no tenant,
no launchd agent, no Railway. Whether and how it becomes a mux route is for the Thread proposal to decide.

Script: `deploy/voicestudio.sh` (`--install`, `--test`). Test client: `server/voice/voicestudio_elin.py`.

## Vetting (before anything ran)

| What | Finding |
| --- | --- |
| Pinned | tag **v0.6.3**, commit `ff6506738292e7e176636712f827606db72f66bd` (2026-12-24). The script clones that tag and refuses any other commit. |
| Licence | `LICENSE` is the verbatim GNU AGPL-3.0; `LICENSE-NOTICE.md` says AGPL-3.0-only, the bundled `omnivoice/` package Apache-2.0, model weights keep their own terms. The paid "Pro" is a separate closed build with an account; nothing in the open-source backend asks for an account or a licence key. We run it unmodified and serve it to nobody, so AGPL's network clause asks nothing of us yet; if mux ever exposes a *modified* VoiceStudio to others, we must offer that source. |
| Entry point | `backend/main.py` (FastAPI + uvicorn). Binds `OMNIVOICE_BIND_HOST`, default **127.0.0.1**; port `OMNIVOICE_PORT` (default 3900; we use **8352**). Loopback callers need no key; `OMNIVOICE_API_KEY` only gates non-loopback callers, so none is set. LAN share and Tailscale Serve start only if `prefs.json` says `auto_enable_* = true` (a fresh data dir has neither). The MCP server mounts on the same loopback app. |
| Dependencies | `pyproject.toml` + `uv.lock` (installed `uv sync --locked --no-dev`): torch 2.10, transformers ≥ 5.25, mlx 0.32.4, **mlx-audio 0.5.0**, whisperx, pyannote, demucs, litellm, audioseal … all from PyPI with locked hashes, plus one wheel from GitHub (KittenTTS 0.8.1 release, sha256-pinned in the lock). uv fetches CPython 3.11 from Astral's python-build-standalone if the Mac has none. Big (several GB), but nothing from an unknown host. |
| Telemetry | Product analytics (Supermetry, `config/analytics.json`) is **off unless the user opts in** (pref `analytics_enabled` defaults false) and has a hard kill switch `OMNIVOICE_ANALYTICS_DISABLED=1`. Automatic error reports: separate consent, off by default, kill switch `OMNIVOICE_DIAGNOSTICS_DISABLED=1`. ONNX Runtime's Microsoft telemetry is switched off by the backend itself (`ORT_DISABLE_TELEMETRY=1`; 0.5.1–0.6.1 forgot it on macOS, 0.6.3 is fixed). LiteLLM telemetry off. We set every kill switch anyway, plus `SUPERMETRY_SITE_ID=` (empty: no destination), `HF_HUB_DISABLE_TELEMETRY=1`, `DO_NOT_TRACK=1`. |
| Other network | Model downloads go to Hugging Face. By default VoiceStudio *races* huggingface.co against the community mirror `hf-mirror.com` and may pick the mirror; we pin `OMNIVOICE_HF_ENDPOINT_MODE=manual` + `HF_ENDPOINT=https://huggingface.co`. The gallery of demo previews (GitHub releases) fetches only after the user says yes in the UI. Cloud sync (`appapi.voicestudio.sh`) only after an optional sign-in. Paid LLM/translation providers only if a key is configured (none). AudioSeal's watermark model is fetched once from huggingface.co/facebook/audioseal via torch.hub. |
| Downloads by the test | Only what we ask for: Qwen3-TTS VoiceDesign weights (by `hf download`, pinned revision) and AudioSeal. Generation never downloads a TTS model (the mlx-audio engine loads from a local snapshot only). |

Verdict: nothing risky found that cannot be switched off; installed.

## What is installed where

| Thing | Where |
| --- | --- |
| VoiceStudio code (v0.6.3, unmodified) | `~/.mux/voicestudio/src` |
| Its Python environment | `~/.mux/voicestudio/venv` (internal disk) |
| Data dir (SQLite, takes, prefs) | `~/.mux/voicestudio/data` |
| Logs | `~/.mux/logs/voicestudio/` |
| Weights: Qwen3-TTS 1.7B VoiceDesign bf16 (MLX) | `/Volumes/PortableSSD/mux-cold/voicestudio/models/Qwen3-TTS-12Hz-1.7B-VoiceDesign-bf16` |
| Caches (HF_HOME, TORCH_HOME incl. AudioSeal, VoiceStudio cache) | `/Volumes/PortableSSD/mux-cold/voicestudio/{hf,torch,cache,xdg}` |

It runs **on demand** inside `--test` (started, used, stopped), not as a launchd agent: a launchd agent's first read of
the external drive can wait on macOS's privacy prompt (see the motion note in `docs/handover.md`), and nothing should
call it yet. The weights are not registered with mux's cold storage (they are not a mux model); they live on the drive.

## Licences of the engines and models

VoiceStudio's own records are `backend/config/model_licenses.json`. What matters here:

| Engine / model | Licence | Used now? |
| --- | --- | --- |
| VoiceStudio app | AGPL-3.0-only | yes |
| Qwen3-TTS 12Hz 1.7B VoiceDesign (Qwen team, Alibaba) — mlx-community bf16 conversion | Apache-2.0 | **yes** (Elin) |
| Qwen3-TTS 12Hz 1.7B / 0.6B Base (cloning) | Apache-2.0 | no |
| AudioSeal (Meta) watermark | MIT | yes, marks every take |
| mlx-audio (Blaizzy) | MIT | yes (the engine) |
| OmniVoice (k2-fsa), VoiceStudio's default | code Apache-2.0; **weights CC BY-NC**; its audio tokenizer carries Boson Higgs Audio 2 and Meta Llama 3 community terms | no (not downloaded) |
| IndexTTS 2.5 (bilibili) | "other" (bilibili IndexTTS licence; read before use) | no |
| CosyVoice 3 0.5B (FunAudioLLM) | Apache-2.0 | no |
| VoxCPM2 (OpenBMB) | Apache-2.0 | no |
| Kokoro 82M | Apache-2.0 | no (mux already serves it via Nexus) |
| Fish Audio Drama 3 | Fish Audio Community License | no |

Under the owner's rule (research, not commercial, the world) all of these may be used; credit lines stay with them.

## Elin's voice

Filled in after the test run (below).

## AI-speech labelling (proposal, not built)

Filled in after the test run (below).
