# VoiceStudio on the Mac Studio (local voice backend test) and Elin's voice

Owner said yes on 2026-12-27: run VoiceStudio (github.com/debpalash/VoiceStudio, the **AGPL-3.0 open-source edition
only, never the closed Pro build**) on the Mac Studio as a voice backend behind mux, and design a voice for Elin (a
fictional character) with Qwen3-TTS VoiceDesign. This step is a **local-only test**: no mux model, no route, no tenant,
no launchd agent, no Railway. Whether and how it becomes a mux route is for the Thread proposal to decide.

Script: `deploy/voicestudio.sh` (`--install`, `--test`, `--put-ref`, `--clone`). Clients: `server/voice/voicestudio_elin.py` (designed voices), `server/voice/voicestudio_clone.py` (cloned voices).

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
| Qwen3-TTS 12Hz 1.7B Base (cloning) — mlx-community bf16 conversion | Apache-2.0 | **yes** (Elin, cloned) |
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

## Elin's voice: cloned from open TTS corpora

Owner, 2026-12-27: none of the designed voices worked; find a speaker of Swedish or Norwegian (or English with that
accent), three different voices, clone one with small changes. **Rule we kept:** no clip of an identifiable real person
taken from the internet (no YouTube, podcasts, actors, interviews). Only speech recorded and released for speech
technology, under an open licence, with anonymous speakers.

### What we looked for, and what exists

- **Recorded for synthesis, open licence:** the NST speech-synthesis databases (Språkbanken, National Library of Norway,
  CC0) are **one professional male voice per language** (NST's own documentation, `nst_taledat_se.pdf` §8.2: *"én
  herrestemme per språk"*; the Norwegian re-release `NST-tts-dataset-documentation.pdf`: *"a male speaker of Eastern
  Norwegian"*). No open Swedish or Norwegian *female* synthesis corpus was found. So the three candidates come from the
  next best: corpora recorded **for speech technology** (recognition, dictation, acoustic-phonetic research) by
  recruited, anonymous informants, released CC0 by Språkbanken.
- Not used: Mozilla Common Voice (CC0, but not studio and its terms forbid identifying speakers; not needed), NVCC
  (CC0, 48 kHz; kept as a spare), Tuva (CC BY, studio; spare), any English-with-accent archive (recorded for linguistics,
  not speech technology).

### The three candidates

| Name | Corpus (URL) | Licence (as the catalogue says it) | Purpose (as the catalogue says it) | Speaker (as the metadata says it) | Clip |
| --- | --- | --- | --- | --- | --- |
| `sv-nst-f188` | NST Swedish ASR Database (16 kHz) – reorganized, nb.no/sprakbanken/en/resource-catalogue/oai-nb-no-sbr-56/ (`lydfiler_16_1.tar.gz`, metadata `metadata_se_csv.zip`) | "Licence: CC Zero (public domain)"; rights holder National Library of Norway | "created by Nordic Language Technology for the development of automatic speech recognition and dictation in Swedish"; "The metadata files are anonymized" | speaker 188, female, 25, region of youth Mellansverige (Central Swedish), session 1999-08-11, Shure head-worn microphone, 16 kHz | 4 read sentences, 17.4 s |
| `no-nbtale-oslo-f15` | NB Tale – Speech Database for Norwegian, nb.no/sprakbanken/en/resource-catalogue/oai-nb-no-sbr-31/ (`shure_1.tar.gz`, `Annotation.zip`) | "Licence: CC Zero (public domain)"; rights holder National Library of Norway | "an acoustic-phonetic speech database for Norwegian … produced by Lingit AS for the National Library of Norway and the Language Bank"; manuscript-read speech | informant p1_g12_f1_5: female, born 1987 (about 26 when recorded, 2013), Oslo (Eastern Norwegian), studio at NTNU Dragvoll, Shure studio microphone, 44.1/48 kHz | 3 read sentences, 18.2 s |
| `no-nbtale-rogaland-f14` | NB Tale, as above | as above | as above | informant p1_g09_f1_4: female, born 1989 (about 24–25), Sandnes (Rogaland, south-west Norwegian), same studio and microphone | 4 read sentences, 16.4 s |

Consent: neither catalogue entry nor the documentation we read states the speakers' consent to *synthesis* in words.
Both were recruited informants recording for speech technology (NB Tale's recording procedure has each informant fill
in a form before recording; NST's sessions are documented per speaker), and the National Library releases the
recordings as public domain with anonymised metadata. That is the strongest consent statement available for female
Swedish/Norwegian voices under an open licence; it is weaker than a corpus recorded for synthesis, and the owner should
know it. We used only read sentences (no spontaneous speech, which in NB Tale is about the speaker's own life), never
the informants' personal fields (NB Tale's informant sheet also holds height, weight and ethnicity: not read, not kept).
Credit line for anything published: *"Voice reference: NST Swedish ASR Database / NB Tale (Språkbanken, National
Library of Norway, CC0)."*

### Method

1. **References** (built off the Mac, in the agent's scratchpad): the corpora's tarballs were streamed and only the
   first 450 MB (NST) / 400 MB (NB Tale) read; speakers in them scored for noise floor, SNR, clipping and pitch; the
   chosen speaker's clean read sentences (flags clean, no fillers) trimmed (35 dB), joined with 0.35 s pauses,
   resampled to 24 kHz mono, loudness-normalised to −20 LUFS (ffmpeg loudnorm). Previews of the original voice in its
   own language: the first one or two sentences, −16 LUFS, cut at 8 s, MP3.
2. **To the Mac:** each clip as Ogg Opus 32 kb/s (about 65 kB) in base64, three `--put-ref` jobs per clip (a job's
   env holds 20 × 2000 characters), sha256-checked on the last part; logs show counts only. `--clone` deletes the clips
   from the inbox as it reads them and the decoded WAVs after the run.
3. **Clone:** VoiceStudio v0.6.3 with mlx-audio on **Qwen3-TTS-12Hz-1.7B-Base** (Qwen team, Alibaba Cloud,
   **Apache-2.0**; mlx-community's bf16 MLX conversion, revision `a6eb4f6`, on the drive), `/generate` with the clip and
   its corpus transcript as `ref_text`, `language=en`, seed 2701, `effect_preset=raw`, no denoise. Qwen3-TTS does not
   list Swedish or Norwegian; the reference only sets the voice, and the English carries what the model keeps of its
   accent.
4. **A new voice, not a copy:** per voice a pitch change of a semitone or two and a formant (timbre) change of a few per
   cent: `asetrate=sr·f, aresample, atempo=1/f` (pitch and formants by f, length kept), then
   `rubberband=pitch=p/f:formant=preserved` (pitch on to p). VoiceStudio's AudioSeal mark is checked on the raw take,
   on the changed take, and the changed take is marked again with VoiceStudio's own `embed_watermark` (same message).

### Results (job 20261227-ea7a80, main at 243ede1, exit 0)

The Mac's Homebrew ffmpeg has no `rubberband` filter, so the job made the **raw** clones and the change (step 4) was
made off the Mac with the same chain (`voicestudio_clone.modify`), the changed take marked again with VoiceStudio
v0.6.3's own `services.watermark.embed_watermark` (AudioSeal, torch 2.10 CPU) and checked with its `detect_watermark`.
Both versions were then levelled toward −18 LUFS with a plain gain (no limiter) and saved as 192 kb/s MP3.

| Voice | Change | Take | Pace | Median pitch raw → changed | Peak / clipping | Watermark |
| --- | --- | --- | --- | --- | --- | --- |
| `sv-nst-f188` | +1 semitone, formants ×1.03 (brighter) | 5.6 s, 2.1 s to make | 3.9 words/s | 195 → 203 Hz (reference 198) | 0.92 / none | raw 1.0; changed 0.0 → re-marked 1.0; after MP3 1.0 |
| `no-nbtale-oslo-f15` | −1 semitone, formants ×0.97 (warmer) | 5.9 s, 5.0 s (incl. model load) | 3.7 words/s | 191 → 179 Hz (reference 220) | 0.92 / none | raw 1.0; changed 0.0 → 1.0; MP3 1.0 |
| `no-nbtale-rogaland-f14` | −1.5 semitones, formants ×0.98 | 6.0 s, 2.3 s | 3.7 words/s | 270 → 247 Hz (reference 253) | 0.85 / none | raw 1.0; changed 0.01 → 1.0; MP3 1.0 |

Each take says the whole line (faster-whisper small, English: "Okay, so this is the one I've been waiting for. Feel
this fabric, it's so soft. Let me try it on."; the raw Rogaland take was heard as "fieldless fabric", its changed take
right). The pace is brisk (3.7–3.9 words a second; relaxed speech is nearer 2.5–3): if the chosen voice should be
calmer, ask for `speed` < 1. **What we learned:** a pitch/formant change removes the AudioSeal mark (confidence 0), so
every changed take must be marked again before it leaves; done here, and any later pipeline must do the same. How much
Swedish or Norwegian accent survives in the English was not measured (no accent classifier); the owner judges by ear.
Spares if none fits: NST speaker 905 (Swedish, Västra sydsverige, 30), NVCC's five women (Norwegian, 48 kHz, CC0).

## AI-speech labelling (proposal, not built)

Filled in after the test run (below).
