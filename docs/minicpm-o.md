# MiniCPM-o 4.5 on the Mac (duplex trial, `minicpm-o-4.5`)

**What:** `openbmb/MiniCPM-o-4_5`, a 9B end-to-end omni model (SigLip2, Whisper-medium, CosyVoice2, Qwen3-8B) with a
full-duplex mode: it hears and speaks at once and decides about once a second whether to speak. Speech in English
and Chinese; voice cloning from a reference clip. Assistant-tuned (unlike Haru). Tool use is not stated.

**Licences (read 2026-11-27):**
- Weights and code: **Apache-2.0** (the model card: "The MiniCPM-o/V model weights and code are open-sourced under
  the Apache-2.0 license"; front matter `license: apache-2.0`; the GGUF card the same; OpenBMB/MiniCPM-V `LICENSE` is
  Apache-2.0). The card adds a statement that OpenBMB is not liable for generated content.
- `llama.cpp-omni` (tc-mb, the C++ engine): **MIT** ("Copyright (c) 2023-2026 The ggml authors").
- The demo worker (OpenBMB/MiniCPM-o-Demo, branch `Comni`): **no licence file found** (LICENSE and LICENSE.md 404 on
  that branch and on main). Under the owner's research rule it runs here unmodified, is not redistributed, and is
  credited; if it is ever shipped or changed, ask OpenBMB for its terms first.

## On mux

- `./deploy/minicpm-o.sh`: builds llama.cpp-omni (`app/comni-1.0` @ 89caceb, Metal; `feat/web-demo` is gone) in `~/.mux/minicpm-o`, downloads the GGUF
  set (LLM Q4_K_M + audio, vision, TTS, Token2Wav; ~8.3 GB), clones the Comni demo and runs its `install.sh` (a
  Python 3.10+ venv with PyTorch), writes its `config.json` for the C++ backend, and runs
  `server/realtime/minicpm_o_server.py` as `com.mux.minicpm-o` on 127.0.0.1:8322; model `minicpm-o-4.5` (kind
  `realtime`) on the route `realtime`. `--measure` then measures 5 English turns.
- The wrapper speaks mux's engine protocol on `/duplex` and drives the Comni worker's `/ws/duplex` (`prepare` →
  `prepared`; `audio_chunk` with 1 s of float32 16 kHz; `result` / `audio_only` with float32 audio back). It starts
  the worker (which spawns `llama-omni-server`) on the first session and stops it after 15 idle minutes.
- A session: `{"type":"session.start","model":"minicpm-o-4.5","instructions":"…"}`. No tools; no forced text.
- **Enabled again (2026-12-05;** owner: *"secure that MUX have all these models installed so we can make them work"*).
  `deploy/speed.sh` had stopped it on 27 November; every run of `./deploy/minicpm-o.sh` now enables the launchd agent
  and the model again, `speed.sh` leaves it alone, and the healer restarts `com.mux.minicpm-o` when its `/health`
  misses twice. `GET /v1/realtime/models` says whether it is ready and why not (docs/realtime.md); until a measurement
  on the Mac says it speaks, it is listed `ready: false` with 27 November's result as its `why`.
- **What it did, per turn:** the wrapper counts the worker's results (`listen`, `speak`, `speak_audio`,
  `audio_chunks`) and sends them to mux as `stats`; a turn with no voice within 8 s is reported to the caller as
  `model_silent` with those counts ("chose LISTEN 9 times and SPEAK 0 times this turn").

## The next step: the system prompt and a reference voice (2026-12-05)

27 November's open question was whether MiniCPM-o needs the demo's `prefix_system_prompt` and a reference voice
(`ref_audio_path`) to answer. What was read today:

- **The model card** (huggingface.co/openbmb/MiniCPM-o-4_5, its duplex example): `model.prepare(prefix_system_prompt=
  "Streaming Omni Conversation.", ref_audio=ref_audio, prompt_wav_path=ref_audio_path)`, the clip at 16 kHz mono.
- **The demo's worker** (OpenBMB/MiniCPM-o-Demo @ 9af4308, `worker.py`, `/ws/duplex`): `prepare` takes
  `system_prompt` (also its `system_content` for the C++ backend), `ref_audio_path` or `ref_audio_base64` (the LLM's
  reference and, unless `tts_ref_audio_base64` differs, the vocoder's), and `config` (its `DuplexConfig`: an empty one
  keeps the defaults). With **no** reference it picks one by the prompt's language: `assets/ref_audio/ref_en_dlc_1.wav`
  for an English prompt. So the 27 November run most likely had a reference voice already (that clip, if it was in the
  checkout; it is at 9af4308) and had Bloom's instructions as its **whole** system prompt, without the card's prefix.

So the wrapper now sets both, by a flag (the default for every session) or per session (`session.start
engine_options`, which `deploy/duplex-speaks.mjs` uses to try them in one run):

| Option | Values | Default |
| --- | --- | --- |
| `prompt` (`--prompt-mode`, deploy `--prompt=`) | `prefix` (the card's prefix alone) · `prefix+instructions` (the prefix, a newline, Bloom's instructions) · `instructions` (as on 27 November) | `prefix+instructions` |
| `prefix` (`--prefix`) | the prefix text | `Streaming Omni Conversation.` |
| `ref_audio` (`--ref-audio`, deploy `--ref-audio=`) | `bloom` (Kokoro af_heart at 16 kHz mono, made by `deploy/minicpm-o.sh` as `~/.mux/minicpm-o/voice-en-16k.wav`) · `demo` (the demo's `ref_en_dlc_1.wav`, named explicitly) · `none` (the worker picks) · a WAV path | `bloom` (falls back to `none`, logged, when the clip is missing) |
| `config` | the demo's `DuplexConfig` fields as they are (e.g. `{"length_penalty": 1.1}`) | `{}` |

**Measure it** on the Mac: `./deploy/minicpm-o.sh --speaks` runs `deploy/duplex-speaks.mjs`: 3 spoken questions
(Kokoro) for each setup `prefix:bloom`, `prefix:demo`, `prefix+instructions:bloom`, `instructions:none` (the last
is 27 November's), a line per turn (SPEAKS with how much voice and its words, or SILENT with the LISTEN/SPEAK counts),
a verdict per setup, and the best one saved to mux (`settings.realtimeMeasured`), which turns the listing's `ready` on
only if it spoke. **Not measured yet**: until then nothing here says MiniCPM-o speaks. If a setup speaks, make it the
default with `./deploy/minicpm-o.sh --prompt=… --ref-audio=…`; if none does, what is left is the CookBook's "M1/M2/M3
lack the bandwidth" (on 27 November the chunks took ~120 ms of 1000, so speed does not look like the cause) or the
sampling (`config`).

The demo's `ref_en_dlc_1.wav` comes with the demo (no licence file): used only for the `demo` setup in a measurement,
never as Bloom's voice. Bloom's clip is Kokoro's af_heart (Apache-2.0), made by mux.

## Memory and speed

- **Memory:** the CookBook gives ~8.3 GB of files and **~10 GB at runtime** (KV cache and buffers) for Q4_K_M;
  llama.cpp-omni's README gives ~8.5 GB of unified memory on Apple Silicon. mux's memory floor holds a session until
  **14 GB** are free (`--need-gb`; the wrapper's `/v1/models` says so while unloaded), unloading idle models first.
- **Speed: unproven on this Mac.** The CookBook's table: duplex minimum *M4 Pro, 36 GB*, recommended *M4 Max, 64 GB*,
  and "M1/M2/M3 chips lack the bandwidth and compute power needed for real-time duplex streaming". The Mac Studio is
  an M3 Ultra (more bandwidth than an M4 Max, older GPU cores): whether it keeps up is the first thing to measure. The
  worker logs each 1 s chunk's wall time (`SPEAK/LISTEN wall=… ms`): real time needs it under 1000 ms.
- Vendor first-audio on an M4 Max: < 650 ms (llama.cpp-omni's README).

## Unverified

- The output sample rate is taken as 24 kHz (the card's duplex example writes 24 kHz); check the first take.
- The Comni worker's `/ws/duplex` messages were read from its `worker.py` on 27 November; the branch moves.
- **Tried on the Mac, 2026-11-27: no speech came out.** First run: `deploy/minicpm-o.sh` wrote the worker's
  config with its `node -e` arguments off by one (`process.argv` has no script path under `-e`), so the worker port
  was empty and the worker crashed at start (`service.worker_base_port: Input should be a valid integer`); its
  "measurement" heard nothing and is not a result. Fixed. Second run: the worker and llama.cpp-omni start (LLM, TTS,
  Token2Wav load), but every turn timed out (5 of 5): the TTS step writes `wav_0.wav`… while the merge looks for
  `tts_output_chunk_N.wav` ("no valid WAV files to merge"), and Token2Wav runs from `./tools/omni/pyt2w/token2wav`,
  which may not be in this checkout. The branch `feat/web-demo` and the Comni worker do not fit together as installed;
  next: read llama.cpp-omni's TTS output naming at the pinned commit.
- **Later the same day: the names were not the cause.** The demo reads `wav_N.wav` itself (the "merge" warning is a C++
  path it does not use). The worker hung on its first chunk: llama.cpp-omni's `/v1/stream/decode` never ended its
  stream after the spoken greeting, so every later chunk queued and was dropped (`processed=0`, 357 dropped). Cause:
  the script fetched `feat/web-demo` (gone upstream) with `a && b`, which `set -e` does not stop on, and built
  `master` (49dc920) instead. Now pinned: llama.cpp-omni `app/comni-1.0` @ 89caceb (the demo's partner of the same
  weeks; its server target is `llama-server`), the demo `Comni` @ 9af4308, and a failed fetch stops the script.
- **Measured with that (5 turns): real time, but no answer.** Each 1 s chunk takes ~120 ms (prefill ~30 ms), nothing is
  dropped; but the model chose LISTEN 488 times and SPEAK 6, and its SPEAK steps made no audio (`llm=0`, `tts_tokens=0`;
  one said " Two."). The audio is right (16 kHz float32 in 1 s chunks, as the demo's API says) and an empty `config`
  takes the defaults (`generate_audio: true`). Not yet known: whether it needs the demo's `prefix_system_prompt` and a
  reference voice (`ref_audio_path`) to answer, or the CookBook's "M1/M2/M3 lack the bandwidth" shows here as silence.
- Nothing ran before 27 November: no Metal, no worker. The wrapper compiles; its protocol is the one the Haru wrapper proved
  through mux against a fake model.
