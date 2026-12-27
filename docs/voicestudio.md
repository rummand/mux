# VoiceStudio on the Mac Studio (local voice backend test) and Elin's voice

Owner said yes on 2026-12-27: run VoiceStudio (github.com/debpalash/VoiceStudio, the **AGPL-3.0 open-source edition
only, never the closed Pro build**) on the Mac Studio as a voice backend behind mux, and design a voice for Elin (a
fictional character) with Qwen3-TTS VoiceDesign. This step is a **local-only test**: no mux model, no route, no tenant,
no launchd agent, no Railway. Whether and how it becomes a mux route is for the Thread proposal to decide.

Script: `deploy/voicestudio.sh` (`--install`, `--test`, `--put-ref`, `--clone`, `--bench-install`, `--bench`). Clients: `server/voice/voicestudio_elin.py` (designed voices), `server/voice/voicestudio_clone.py` (cloned voices), `server/voice/voicestudio_bench.py` + `elin-sv188.json` (every engine on the owner's pick).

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
| OmniVoice (k2-fsa), VoiceStudio's default — mlx-community bf16 conversion (`8fb0b75`) | code Apache-2.0; **weights CC BY-NC** (README: "due to constraints from its training data (e.g., Emilia)"); its audio tokenizer carries Boson Higgs Audio 2 and Meta Llama 3 community terms. Allowed under the owner's research rule; if output is ever sold, ask the owner first | **yes** (bench; best-2) |
| IndexTTS 2.5 (bilibili), VoiceStudio's installer (source `bf2e967`, weights `d0aa86e`) | **bilibili Model Use License Agreement** (read 2026-12-27): worldwide, non-exclusive, royalty-free; a separate licence only above 100 M monthly users or RMB 1 bn revenue (§2.2); keep notices and a copy of the agreement with every copy (§3.4b); outputs may not train other models except IndexTTS itself or non-commercial models (§3.4c); a published derivative carries the disclaimer of §4.1a; no high-risk use (§4.2); BigVGAN v2 (NVIDIA, MIT) and w2v-BERT 2.0 (Meta, MIT) inside | installed on the drive; **not run** (VoiceStudio wants its terms accepted locally first; see below) |
| Fun-CosyVoice3 0.5B-2512 (FunAudioLLM), VoiceStudio's installer (source `074ca6d`, weights `29e01c4`) | Apache-2.0 | **yes** (bench) |
| VoxCPM2 (OpenBMB) — mlx-community bf16 conversion (`a7fb80d`) | Apache-2.0 | **yes** (bench; **best-1**) |
| Chatterbox Multilingual V3 (Resemble AI) — mlx-community conversion (`0356577`) + S3TokenizerV2 (`e0c9886`) | MIT | yes (bench) |
| SpeechBrain ECAPA-TDNN `spkrec-ecapa-voxceleb` (measuring only, off the Mac) | Apache-2.0 | yes (similarity) |
| faster-whisper `medium.en` (Systran CTranslate2 of OpenAI Whisper; measuring only) | MIT | yes (word error rate) |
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

## Elin's voice: NST speaker 188, every engine (2026-12-27)

Owner picked `sv-nst-f188` and said: *"Swedish original needs to sound exactly the same in English."* So: **no pitch or
formant change**, the clone as the engine makes it, her Swedish accent carried as far as the engine carries it. Every
take keeps VoiceStudio's AudioSeal mark (checked on every take, and again on the MP3s).

### References

From the same NST session (`se15x188-11081999-1453`, read sentences only, flags clean), streamed from nb.no until that
session's folder had passed (≈450 MB read, nothing else kept; only file name, transcript and quality flags read from
the metadata, never her personal fields). Each sentence: mean removed, trimmed (35 dB), 10 ms fades, levelled to the
same active level; joined with 0.3 s pauses; the whole to −20 LUFS (peak ≤ 0.89, no clipping); **16 kHz kept** (the
source rate). The cuts and gains are in `server/voice/elin-sv188.json`, and `--bench` rebuilds the clips on the Mac
from nb.no bit for bit (md5 checked: short `637fe8d1…`, mid `33bbfc30…`, long `cd250274…`).

| Reference | Sentences | Length |
| --- | --- | --- |
| short ("best") | 3, chosen by speaker-embedding closeness to her held-out centroid and SNR | 12.0 s |
| mid | short + 3 more | 24.4 s |
| long | 9 | 46.5 s |

**Held out** for measuring: 12 other sentences of hers (50.8 s), never in any reference. **Ceiling**: one of her own
real Swedish sentences against the centroid of the other eleven: cosine **0.90** mean (0.87 min); two of her sentences
against each other: 0.83 mean. Her own prosody (held-out, pYIN): median pitch **190 Hz**, p10–p90 170–247 Hz (7.0
semitones); articulation rate **5.0 syllables/s** (pauses ≥ 150 ms left out; 4.9 with them), 2.7 Swedish words/s.

Bandwidth extension (16 → 24/48 kHz) was **not run**: VoiceStudio has none, and the similarity measure (ECAPA works at
16 kHz) cannot see the band above 8 kHz, so no measured gain was possible; see "what limits similarity".

### Engines and modes (jobs 20261227-be9790 and 20261227-432cc6; 3–5 seeds each on line 1, one on line 2)

Line 1: "Okay, so this is the one I've been waiting for. Feel this fabric — it's so soft. Let me try it on." Line 2:
"I wasn't sure about the color at first, but in this light it looks almost like the sea back home. Do you think it's
too long? Maybe if I roll the sleeves up a little, it would work with my boots."

- Qwen3-TTS 1.7B Base (mlx-audio): ICL (clip + its transcript) and x-vector only (clip, no transcript), each reference.
- VoxCPM2 (mlx-audio, 48 kHz): reference mode; *combined* mode (a reference clip plus a prompt clip with its words to
  continue from), with the short clip as the prompt and the short, mid or long clip as the reference.
- OmniVoice (mlx-audio): clip + transcript, short and mid.
- Chatterbox Multilingual V3 (mlx-audio, `lang_code=en`, exaggeration 0.5, cfg 0.5 and 0.3; it reads ≤ 10 s of the clip).
- CosyVoice 3 (VoiceStudio's sidecar via `/generate`, `effect_preset=raw`, no denoise): zero-shot (clip + transcript)
  short/mid/long, and cross-lingual (clip only).
- IndexTTS 2.5: installed by VoiceStudio's installer, but `/generate` answered 403 `model_licence_required` (VoiceStudio
  wants its terms accepted in Model Catalogue). Accepting them from the script was refused by the agent's permission
  system, so it was **not measured**. To include it: accept the IndexTTS 2.5 terms in VoiceStudio's Model Catalogue on the
  Mac (terms summarised above), then `BENCH_ONLY=idx-short ./deploy/voicestudio.sh --bench`.

The mlx-audio engines run in VoiceStudio's locked venv (mlx-audio 0.5.0) in-process, so modes `/generate` does not offer
(x-vector, VoxCPM2's combined mode) could be tried; each such take is marked with VoiceStudio's own `embed_watermark`.

### Results (sorted by similarity; sim = ECAPA cosine to her held-out centroid, ceiling 0.90)

| config | takes | sim (mean) | min–max | intellig. | f0 med | f0 range st | syl/s | >8 kHz dB | peak | clip | wm |
| voxcpm-comb-long | 4 | 0.859 | 0.85–0.87 | 100.0% | 209 | 7.0 | 4.17 | -17 | 0.99 | 0.0e+00 | yes |
| cosy-zs-mid | 4 | 0.856 | 0.85–0.86 | 86.1% | 201 | 6.6 | 5.70 | -32 | 1.00 | 1.5e-05 | yes |
| omni-mid | 4 | 0.828 | 0.79–0.85 | 95.7% | 221 | 9.4 | 4.37 | -36 | 0.80 | 0.0e+00 | yes |
| voxcpm-comb-mid | 4 | 0.826 | 0.79–0.86 | 99.4% | 206 | 6.3 | 4.34 | -17 | 0.99 | 0.0e+00 | yes |
| voxcpm-comb-short | 7 | 0.822 | 0.80–0.85 | 99.7% | 211 | 8.1 | 4.18 | -18 | 0.99 | 0.0e+00 | yes |
| voxcpm-ref-long | 7 | 0.817 | 0.77–0.87 | 97.9% | 204 | 6.9 | 4.69 | -17 | 1.00 | 4.2e-06 | yes |
| omni-short | 7 | 0.813 | 0.76–0.85 | 100.0% | 218 | 12.5 | 4.47 | -36 | 0.95 | 0.0e+00 | yes |
| qwen-icl-long | 4 | 0.806 | 0.74–0.85 | 100.0% | 199 | 7.5 | 4.47 | -31 | 0.68 | 0.0e+00 | yes |
| cosy-zs-short | 7 | 0.805 | 0.72–0.85 | 97.9% | 205 | 7.8 | 4.68 | -32 | 1.00 | 4.3e-06 | yes |
| qwen-icl-mid | 4 | 0.782 | 0.71–0.84 | 98.2% | 188 | 5.6 | 4.86 | -34 | 0.83 | 0.0e+00 | yes |
| voxcpm-ref-mid | 4 | 0.778 | 0.70–0.82 | 100.0% | 204 | 7.5 | 4.73 | -15 | 1.00 | 6.5e-06 | yes |
| cbx-short-cfg3 | 4 | 0.719 | 0.67–0.77 | 98.8% | 210 | 7.7 | 5.05 | -40 | 0.99 | 0.0e+00 | yes |
| voxcpm-ref-short | 4 | 0.674 | 0.61–0.74 | 99.4% | 206 | 5.8 | 4.39 | -15 | 0.93 | 0.0e+00 | yes |
| cbx-short | 4 | 0.668 | 0.63–0.72 | 100.0% | 217 | 8.0 | 5.70 | -38 | 0.91 | 0.0e+00 | yes |
| cosy-zs-long | 4 | 0.645 | 0.61–0.68 | 98.2% | 184 | 19.4 | 3.42 | -34 | 1.00 | 5.2e-06 | yes |
| qwen-xvec-long | 4 | 0.633 | 0.52–0.73 | 100.0% | 194 | 6.6 | 4.12 | -64 | 0.87 | 0.0e+00 | yes |
| cosy-cross-short | 4 | 0.626 | 0.57–0.66 | 97.0% | 205 | 12.8 | 3.95 | -33 | 1.00 | 5.2e-06 | yes |
| qwen-xvec-short | 4 | 0.571 | 0.49–0.68 | 100.0% | 199 | 8.6 | 4.59 | -65 | 0.85 | 0.0e+00 | yes |
| qwen-icl-short | 4 | 0.423 | 0.05–0.84 | 99.4% | 194 | 6.9 | 4.94 | -70 | 0.85 | 0.0e+00 | yes |

Intelligibility = 1 − word error rate (faster-whisper medium.en, case and punctuation ignored, "ok" = "okay"). syl/s =
articulation rate (her 5.0). ">8 kHz dB" = share of energy above 8 kHz (her source has none).

### Choice

1. **VoxCPM2, combined mode, long reference + short prompt** (`voxcpm-comb-long`): highest mean similarity **0.859**
   (0.85–0.87 over 4 takes, the steadiest), 100 % intelligible, pitch 192–221 Hz, 7.0 semitones of range like hers,
   3.9–4.4 syl/s, full band at 48 kHz. Take: seed 2701 (line 1 0.853 at 192 Hz, her pitch; line 2 0.872).
2. **OmniVoice, mid reference** (`omni-mid`): 0.828 mean, 95.7 % intelligible (one line-2 take dropped a sentence); take
   seed 42 (0.854, every word, 202 Hz). Weights CC BY-NC (fine under the research rule).

CosyVoice 3 with the mid reference reached the same similarity (0.856) but failed the 95 % bar (86 %: it dropped "Okay"
and a sentence, and rushed line 2 to 8 syl/s); with the 46 s clip it fell to 0.65 (CosyVoice wants prompts under ~30 s).
Qwen3 Base was best with the long clip (0.81); with the 12 s clip it was unstable (one seed collapsed to another voice,
0.05) and x-vector mode was far off (0.57–0.63). Chatterbox: 0.67–0.72.

**Pace:** the chosen clones are not faster than her. By syllables, her read Swedish is 5.0 syl/s; the configurations'
medians are 4.1–4.9 syl/s, except CosyVoice-mid and Chatterbox (5.1–5.7); the earlier "brisk 3.9 words/s" came from counting English words, which are shorter than
Swedish ones. No speed change was made.

### What limits similarity

- **Cross-language.** The ceiling (0.90) is Swedish against Swedish; the clones speak English, and speaker embeddings
  carry some language. The best clone (0.86–0.87) is close to that ceiling.
- **The 16 kHz, 1999 head-worn source.** Nothing above 8 kHz: the engines that copy the clip's spectrum (Qwen, CosyVoice,
  OmniVoice, Chatterbox) give dull tops (−31 to −40 dB above 8 kHz; Qwen x-vector −64), VoxCPM2 makes its own top band
  (−17 dB). The similarity measure works at 16 kHz and cannot judge that band; the ear can.
- **Read speech.** Her clips are read-aloud dictation sentences; the clones inherit that reading prosody.
- **Seeds.** Single takes vary ±0.05; pick takes by measurement, as here.
- **Accent** was not measured (no accent classifier); judge by ear.

Files (agent scratchpad): `best-1-voxcpm2.mp3`, `best-1-voxcpm2-line2.mp3`, `best-2-omnivoice.mp3`,
`original-sv188-swedish.mp3` (the 12 s reference, her real voice, not watermarked). MP3s 192 kb/s at about −18 LUFS by a
plain gain, peak ≤ 0.94, no clipping, AudioSeal detected 1.00 on each clone MP3.

## AI-speech labelling (proposal, not built)

Filled in after the test run (below).
