# Krea 2 on mux (2026-12-30): Turbo served, Raw kept cold

The owner, 2026-12-30: *"Kan we download and use Krea 2 raw and turbo and use it on the mac? ... Aka mux"*.

**In short:** model **`krea-2-turbo`**, route **`image-krea`** (opt-in: a tenant needs `+image-krea`), text to image
on `POST /v1/images/generations` (sync) or `POST /v1/images/jobs` (async, the way through Railway). Krea 2 Turbo on
**MLX through mflux 0.25, quantised to 4 bits as it loads** (8 bits drew all-black pictures on the Mac) (diffusers' `Krea2Pipeline` on PyTorch MPS is the second
engine, for comparison), behind `server/images/krea_server.py` (launchd `com.mux.krea`, 127.0.0.1:8358). Default 1024×1024 (2048² takes over 6 minutes on the Mac, past mux's 5-minute wait; ask for it by `size`), 8 steps, CFG off, as Krea's card says. **A content filter and the
AI label are on every picture and can't be turned off** (the licence asks for the first; mux's rule and the licence
§4.3 for the second). **Krea 2 Raw** is downloaded to the external drive and kept there for fine-tuning; nothing
serves it. Installed by `deploy/krea.sh`.

**Measured on the Mac (2026-12-31), 1024², 8 steps, one fresh process each:** mflux 4-bit 64 s (25.5 GB peak, served), mflux bf16 64 s (41.6 GB), diffusers bf16 62 s (+27 s load, 43.4 GB); mflux 8-bit gave a black picture. 2048² with mflux 8-bit: ~46 s a step.

## What Krea 2 is (read on the Hub, the card and Krea's GitHub, 2026-12-30)

- Krea.ai's open-weight text-to-image model, released 2026-06-22: a 12B flow-matching single-stream MMDiT with
  grouped-query attention, read by **Qwen3-VL-4B** (12 hidden layers tapped), decoded by the **Qwen-Image VAE**.
- **Turbo** (`krea/Krea-2-Turbo` @ `98e0fe11`): the few-step distilled (TDM) checkpoint. The card: *"run with 8 steps
  and CFG disabled. The model can generate images from 1k ~ 2k resolution."* Timestep shift fixed at μ = 1.15
  (diffusers reads it from the checkpoint's `is_distilled`).
- **Raw** (`krea/Krea-2-Raw` @ `6b0ece7f`): the undistilled base. The card: *"its not recommended for inference use.
  Its a good base for finetuning or post-training"*; 52 steps CFG 3.5 at up to 1K if run. Krea recommends training
  LoRAs on Raw and using them on Turbo (diffusers has a Krea 2 LoRA DreamBooth trainer and `Krea2LoraLoaderMixin`;
  Ostris AI Toolkit and musubi-tuner also train it).
- **Sizes on the Hub** (the search before this session said "Turbo ~13 GB in FP8": there is no official FP8; the 13 GB
  were a community quantisation). Each repo holds the diffusers layout *and* a 26.3 GB single-file copy of the same
  transformer (`turbo.safetensors` / `raw.safetensors`, for ComfyUI). `deploy/krea.sh` takes the diffusers layout
  only: transformer 26.3 GB (3 shards, bf16) + text encoder 8.9 GB + VAE 0.5 GB + tokenizer = **~35.7 GB per model**.
  The text encoder, tokenizer and VAE are byte-identical in the two repos.
- **Gated:** both repos ask for name, email, company and a tick for the licence, then grant access automatically.

## The licence, read from the file

`LICENSE.pdf` in both repos (the same file; SHA-256 `b82a2805…ba74`, 137,711 bytes; Krea's jsDelivr copy is identical):
**Krea 2 Community License Agreement v.1, 2026-06-22**, Krea.ai, Inc., Delaware law. With Krea's **Acceptable Use
Policy** (krea.ai/krea-2-use-policy, modified 2026-11-18), which the agreement incorporates. A reading, not legal advice.

- **Grant (§2.1):** worldwide, royalty-free, revocable licence to use, copy, modify, make derivatives (fine-tunes,
  LoRAs, merges) and generate outputs. No territory excluded.
- **Commercial use (§2.3):** allowed only while the licensee and affiliates earn **under US$1M a year** (trailing 12
  months, all revenue); above it an enterprise licence (opensource@krea.ai). We are research (the owner's standing
  rule); **if a tenant (Thread) starts charging for Krea 2 output, raise it with the owner first** — then the US$1M
  threshold is the test.
- **Content filters (§4.2): required.** "Reasonable and appropriate" measures to detect, prevent and mitigate
  prohibited, harmful or unlawful content in our deployment; examples named: Falconsai/nsfw_image_detection, NudeNet,
  CompVis safety checker, Hive, Azure. Indemnity (§8) covers failing to have them. → mux's filter, below.
- **AI disclosure (§4.3):** where law or platform policy requires it. → the AI label on every picture.
- **No circumventing** safety, usage restrictions, provenance or watermarks (§4.1(c), AUP 8).
- **Acceptable Use Policy — never:** CSAM; non-consensual intimate imagery, including deepfakes of real people;
  impersonation or election deception; violating IP, publicity, personality or digital-replica rights; military use;
  mass surveillance; fraud, harassment, defamation, unlawful or obscene content, incitement; spam, fake reviews,
  passing outputs off as human-made; breaking privacy law.
- **If we ever distribute the model or a derivative, or a product that contains it (§3):** a copy of the agreement
  binding the recipient; **"Krea" at the start of the model's name**; a NOTICE with *"Krea 2 is licensed under the
  Krea 2 Community License Agreement. For more information, visit https://krea.ai/krea-2-licensing."*; a fine-tune's
  notice says it was modified; never presented as an official Krea product. mux distributes no weights; the model is
  named `krea-2-turbo`, and the NOTICE is beside the weights anyway.
- **Outputs are ours (§5.3)**; Krea owns the model. Krea may end the licence on 30 days' notice (§9.2); a breach ends
  it at once (§9.1); suing anyone over the model ends it (§9.3); on termination the weights are destroyed (§9.4).

`deploy/krea.sh` refuses to go on if the LICENSE.pdf it downloads is not this file, and writes `NOTICE` (the §3.1(c)
line, the source, "unchanged", the filter, "not an official Krea product") beside each model's weights.

## How it is served

- **Runtime.** Checked on 2026-12-30 by reading the packages, not guessed:

  | Runtime | Krea 2? | Verdict |
  |---|---|---|
  | **mflux 0.25.0** (MLX; PyPI, 2026-12) | **Yes**: `mflux/models/krea2` — Turbo text to image, img2img, LoRAs (Krea's official style LoRAs, ai-toolkit, diffusers/PEFT, Comfy keys), 8/4-bit quantisation, a depth ControlNet, and **LoRA training on Raw** (`mflux-train`, QLoRA over 8-bit). Reads the diffusers layout (`transformer/` shards) or the single file | **Chosen.** mux's image engine already (the image server runs mflux 0.24.0); MLX is native on the M3 Ultra; 8-bit halves the memory |
  | diffusers 0.44.0 (PyTorch MPS) | Yes: `Krea2Pipeline` (since 0.39.0), handles MPS itself (no float64; latents' dtype) | The second engine (`MUX_KREA_ENGINE=diffusers`): Krea's reference path, bf16 only on MPS (~36 GB) |
  | stable-diffusion.cpp (Metal, GGUF) | Yes, on its main branch (`docs/models/krea2.md`, `src/model/diffusion/krea2.hpp`, Turbo and Raw recipes; mux runs it for Chroma and MOSS) | Not tried here: a third engine to measure if MLX disappoints (its GGUF quants and sd-server are how Chroma runs) |
  | ComfyUI, SGLang | Yes, per Krea's README | CUDA-first; not tried |

  Both engines live in `~/.mux/krea-venv` (Python 3.12: mflux 0.25.0 with its MLX 0.32, torch 2.16, diffusers 0.44.0,
  transformers 5.24.1, accelerate 1.16.0), apart from the image server's venv, which stays on mflux 0.24.0 so klein,
  FLUX 3 and Qwen-Image are not touched. mflux's Turbo defaults: 8 steps, guidance 1.0 (= off), its `er_sde` sampler.
  `MUX_KREA_QUANTIZE` 8 (default), 4, or 0 for bf16. A pre-quantised copy (`mflux-save -q 8`) would load faster and skip
  the bf16 read; not made yet (it would be a modified copy: its NOTICE must say so, §3.2).
- **Memory:** bf16 weights are ~36 GB, 8-bit about half, plus a 2K picture's work. Loading needs **30 GB free** at
  8 bits, **44 GB** for bf16 or diffusers (`MUX_KREA_NEED_GB`; 503 `memory_busy` in words otherwise); `need_gb` tells
  mux's governor so idle chat models go first. MLX's buffer cache is capped at 2 GB. Let go after 10 idle minutes
  (`MUX_KREA_IDLE_MIN`) or at `POST /admin/unload`.
- **One picture at a time**; another request is a 503 `busy` at once (mux passes it on; callers retry).
- **Content filter, both ends, always on:** the prompt (and negative prompt) is screened with the word lists of
  mux's adult-LoRA screen (`server/src/loras.ts`) — words for content mux never makes, or sexual words beside words
  about minors or a real person, are **400 `refused_content`** before anything runs — and every picture is read by
  **Falconsai/nsfw_image_detection** (ViT, Apache-2.0, `@96cb0d03`, 343 MB, on the CPU, in Turbo's folder under
  `safety/`). A picture scoring over 0.5 NSFW (`MUX_KREA_NSFW_MAX`) is **withheld: 422 `content_filtered`**; the
  answer's `stats.nsfw_scores` shows the score of what was sent. So **Krea 2 is not an adult route** on mux; Chroma
  and MOSS are. The filter has no switch in the request.
- **The AI label:** Thread's mark burned into a corner (the video servers' `label_mark`, as Chroma and MOSS) and PNG
  text chunks `AI-generated: true`, `Description`, `Software`; `label: {text, position, metadata}` changes the words
  or corner; `label: false` is 400. The answer says `label_burned: true`.
- **No prompt or picture is logged or written to disk.** The log says sizes, steps, seconds and peak memory.
- **Raw for fine-tuning:** mflux 0.25 trains Krea 2 LoRAs on Raw (`mflux-train` with `"model": "krea-2-raw"`, QLoRA
  over 8-bit; its README has a config) and runs them on Turbo, Krea's recommended way. Wiring that into mux's LoRA
  training (`docs/lora-training.md`, `POST /v1/loras/trainings`) and LoRAs on `image-krea` is the next step, not built.
- **Cold storage:** Turbo's folder (`~/.mux/models/krea-2-turbo`, filter included) is the model's one folder; it lives
  on the drive and comes in on the first request (a 503 `model_moving_in` meanwhile), and goes out after an hour
  unused. Raw's folder stays in `/Volumes/PortableSSD/mux-cold/krea-2-raw` and is never brought in.

## Using it

```
POST $MUX_BASE_URL/v1/images/generations      (the tenant must allow +image-krea)
{ "model": "image-krea", "prompt": "A small dark cat walking down an abandoned street at dawn, 35mm film",
  "size": "2048x2048", "seed": 7 }
→ { "created": …, "model": "krea-2-turbo", "data": [{ "b64_json": "…" }], "label_burned": true, "seed": 7,
    "stats": { "seconds", "load_seconds", "generate_seconds", "steps": 8, "size", "peak_gb", "nsfw_scores" } }
```

Optional: `size` (each side 512–2048, a multiple of 32), `steps` (default 8), `guidance_scale` (default 0, i.e. off),
`negative_prompt` (only used with guidance), `label`; one picture a request. Text to image only (`/v1/images/edits` is 400).
Through Railway: the same body to `POST /v1/images/jobs`, then `GET /v1/images/jobs/{id}` until `completed`, then
`GET /v1/images/jobs/{id}/content` (a cold start can pass Railway's 5-minute cut).

## Speed

To be filled from the Mac. `./deploy/krea.sh` measures the served engine (mflux 8-bit) through the Mac's mux;
`./deploy/krea.sh --no-test --measure` the three engines straight from a fresh server each. 8 steps, seed 7, one cat
prompt; pictures in `~/.mux/logs/krea-*.png`.

| Engine | 2048² cold (load + 8 steps) | 2048² warm | 1024² warm | Peak |
|---|---|---|---|---|
| mflux 8-bit (served), through mux | — | — | — | — |
| mflux 8-bit | — | — | — | — |
| mflux bf16 | — | — | — | — |
| diffusers bf16 | — | — | — | — |

## Waiting on

1. **The owner:** accept the licence on https://huggingface.co/krea/Krea-2-Turbo and
   https://huggingface.co/krea/Krea-2-Raw with the account this Mac's `hf` is logged in as.
2. **On the Mac:** `./deploy/krea.sh --download-only` and `./deploy/krea.sh --raw` (download lane, ~36 GB each to the
   drive), then `./deploy/krea.sh` (the venv, the agent, model and route, the measure through mux), then
   `./deploy/krea.sh --no-test --measure` (the engines side by side). Put the numbers above; if diffusers or bf16 wins
   clearly, set `MUX_KREA_ENGINE` / `MUX_KREA_QUANTIZE` in the agent (`deploy/krea.sh`, the `h3_agent` line).
3. Railway, when a tenant there should have it: `KREA_TENANTS="owner" ./deploy/krea.sh --railway`.
