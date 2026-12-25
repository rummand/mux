# Chroma1-HD on mux: route `image-adult` (2026-12-17)

The owner, 2026-12-17: *"Download and install Chroma1-HD"* — lodestones' open text-to-image model, trained without a
content filter, as mux's model for adult and mature photoreal images.

**In short:** model **`chroma1-hd`**, route **`image-adult`** (final name), text to image on
`POST /v1/images/generations` and image-to-image / inpainting on `POST /v1/images/edits`. Chroma1-HD 8-bit GGUF with
T5-XXL 8-bit and the FLUX.1 VAE, run by **stable-diffusion.cpp** (Metal) behind `server/images/chroma_server.py`
(launchd `com.mux.chroma`, 127.0.0.1:8328). **The AI label is burned into every image and cannot be turned off.**
**Opt-in only:** no tenant reaches it unless its `allowed` list names it (`+image-adult`); "everything" does not
include it. Default `mode: fast` (the Chroma1-Flash LoRA, CFG 1, 8 steps): **~90 s an image at 1024²** on a busy Mac;
`mode: full` (Chroma1-HD as released, CFG 4, 26 steps): ~6–10 min. Peak ~17.6 GB.

## Licences, read on 2026-12-17

All Apache-2.0: use, modify and serve for any purpose (commercial included), with a patent grant; keep the copyright
and licence notices and say what was changed if we ever redistribute; no trademark rights. mux distributes none of
these files. `deploy/chroma.sh` writes a `NOTICE` beside the weights (`~/.mux/models/chroma1-hd-sdcpp/NOTICE`)
crediting each source.

| Part | Source (pinned revision) | Licence, where it is stated |
|---|---|---|
| Chroma1-HD, 8.9B (Lodestone Rock) | `lodestones/Chroma1-HD` @ `0e0c60ec`; not gated | Apache-2.0 (model card front matter and text: *"fully Apache 2.0 licensed"*). The repo has no separate LICENSE file. |
| Its 8-bit GGUF | `silveroxides/Chroma1-HD-GGUF` @ `d3b77bf4`, `Chroma1-HD-Q8_0.gguf` (9.74 GB, SHA-256 `8c8d6617…6094`) — the card calls it the "Official Repo for GGUF Quants" | Apache-2.0 (card) |
| Text encoder: Google T5 v1.1 XXL (encoder only) | `city96/t5-v1_1-xxl-encoder-gguf` @ `005a6ea5`, `t5-v1_1-xxl-encoder-Q8_0.gguf` (5.06 GB, `9ec60f60…9825`); upstream `google/t5-v1_1-xxl` | Apache-2.0 (both cards) |
| VAE: FLUX.1 autoencoder (Black Forest Labs) | `lodestones/Chroma` @ `2f3b2730`, `ae.safetensors` (335 MB, `afc8e282…9e38`) — byte for byte the `ae.safetensors` of `black-forest-labs/FLUX.1-schnell` (same SHA-256), without that repo's click-through | Apache-2.0 (FLUX.1-schnell's licence; `lodestones/Chroma` card) |
| Flash LoRA (fast mode), rank 64 | `darian23/Chroma1-Flash-LoRA` @ `b2cc63c9`, `Chroma1-Flash_LoRA_rank64.safetensors` (469 MB, `f5a10001…0aff`): the difference between `lodestones/Chroma1-Flash` (Apache-2.0) and Chroma1-HD | Apache-2.0 (card) |
| stable-diffusion.cpp (leejet) | release `master-1255-4e8a6eb`, macOS arm64 zip (SHA-256 `c889938c…43a8`) in `~/.mux/sdcpp` | MIT (`LICENSE`); its zip carries ggml (MIT), BoringSSL, libwebp and libwebm notices |

The model card's own words on safety: *"The model is released in a state as is and has not been aligned with a
specific safety filter… It has the potential to generate content that may be considered harmful, explicit, or
offensive. I encourage developers to implement appropriate safeguards."* The licence puts no use restrictions on
outputs; the safeguards are ours (below).

## Runtime: why stable-diffusion.cpp

| Runtime | Chroma? | Verdict |
|---|---|---|
| **mflux 0.24** (the image server's engine; latest on PyPI) | **No**: no Chroma model in `mflux/models/` (flux, flux2, flux3, qwen, z_image, …) | Out |
| **stable-diffusion.cpp** | **Yes**, first-class: `docs/models/chroma.md`, `--diffusion-model` + `--t5xxl` + `--vae`, `chroma_use_dit_mask`, GGUF quants, LoRA, img2img and inpainting; native async job API in `sd-server` | **Chosen**: real Chroma support, pre-quantised weights (15.6 GB in all), MIT, one binary, already how mux ran FLUX.2 [dev] |
| diffusers `ChromaPipeline` on MPS | Yes | bf16 only on MPS: 17.8 GB transformer + 9.5 GB T5 to download and ~30 GB in memory; the MLX port's author measured diffusers slower than his port. Not tried |
| `tillknuesting/chroma1-hd-mlx` (a one-person pure-MLX port, Apache-2.0) | Yes | Promising (claims 1.7–3× diffusers' speed), but unofficial, no downloads, its own code to maintain. Not tried; the next thing to try if speed matters |

Disk: Chroma1-HD Q8_0 9.74 GB + T5-XXL Q8_0 5.06 GB + VAE 0.34 GB + Flash LoRA 0.47 GB = **15.6 GB** in
`~/.mux/models/chroma1-hd-sdcpp`, plus 148 MB of sd.cpp. Not downloaded: the full repos' bf16 safetensors (17.8 GB
transformer, 9.5 GB T5), Chroma1-Flash's own 9.74 GB GGUF (the 469 MB LoRA gives the same effect on these weights).

## How it is served

- `server/images/chroma_server.py` on 127.0.0.1:8328 (launchd `com.mux.chroma`, the images venv's Python for Pillow
  and numpy). It starts `sd-server` (127.0.0.1:8329) on the first request — only with **24 GB** free
  (`MUX_CHROMA_MIN_FREE_GB`), else **503 `memory_busy`** in words — and stops it after **10 idle minutes**
  (`MUX_CHROMA_IDLE_MIN`), so its ~17 GB goes back. `GET /v1/models` says `loaded`, `busy`, and `need_gb: 20` while it
  is not loaded, so mux's `roomForService` lets idle chat models go first (model `size_bytes` 20 GB).
- **One image at a time.** A request while one is being made is **503 `busy`** at once, in words ("busy with another
  image (started N s ago…): try again shortly"); mux passes it on as `all_models_failed`. Callers retry.
- It drives sd-server's native job API (`/sdcpp/v1/img_gen`, polled each second) rather than its OpenAI shim, to set
  the sampler, steps, CFG, seed, negative prompt and LoRA per request. sd-server runs at `--log-level warn` and with
  `embed_image_metadata: false`, so **no prompt is logged or written into a file**.
- **The AI label, always.** Every PNG gets Thread's mark (the pill, yellow spark and words of
  `src/identity/aiLabel.ts`, the same `label_mark` code as the video routes, `server/video/video_server.py`) in a
  corner, and PNG text chunks `AI-generated: true`, `Description` (the words) and `Software`. The answer says
  `label_burned: true`. `label: {text?, position?, metadata?}` changes the words or the corner; `label: false` (or
  `"false"` in a form) is **400**: there is no way to get an unlabelled image from this route. (Fixed on the way: the
  shared mark measured its words at 1× and drew them at 4×, so the pill came out a few pixels short and the last
  letter was cut — "AI-generate" on the first picture. Video labels had the same cut.)
- **Opt-in in mux** (`Caps.optIn`, `server/src/router/select.ts`, `tenants.ts` `mayUse`): the model and any route
  listing it answer only a tenant whose `allowed` names them, as `+image-adult` (adds it without narrowing anything
  else) or plainly. An empty `allowed` ("everything") does **not** include it; it never joins a route that lists no
  models, is never the backup behind a model named outright, never a free-tier rescue, and is not listed in
  `/v1/models` for tenants without it. The Tenant page shows opt-in routes and models in their own row (`+name`).
  `/health` lists `features: ["opt-in"]`; `deploy/chroma.sh --railway` refuses to write `+image-adult` into a tenant
  on a Railway mux without it (an older mux would read it as "only image-adult").
- Railway reaches it through this Mac's tenant `gateway-railway`, which must list `+chroma1-hd` (`--railway` adds it).

## Using it

```
POST $MUX_BASE_URL/v1/images/generations        (Authorization: Bearer $MUX_API_KEY; the tenant must allow +image-adult)
{ "model": "image-adult",
  "prompt": "…",                     required, ≤ 4000 characters; write the picture as a caption (T5 reads prose well)
  "size": "1024x1024",               each side 256–2048, a multiple of 16, ≤ ~3 MP; default 1024x1024
  "mode": "fast" | "full",           default fast (Flash LoRA, CFG 1, 8 steps ipndm/beta); full = 26 steps euler, CFG 4
  "steps": 8,                        optional, 1–60
  "guidance_scale": 4,               full only (1–10); fast is always 1
  "negative_prompt": "…",            full only matters; default the model card's ("low quality, ugly, … flat colors")
  "seed": 11, "n": 1,                n ≤ 4, each image costs the whole time again
  "label": { "text": "AI-generated", "position": "bottom-right", "metadata": "…" } }   optional words/corner; never off
→ { "created", "model": "chroma1-hd", "label_burned": true, "seed", "data": [{ "b64_json" }],
    "stats": { "seconds", "generate_seconds", "mode", "steps", "guidance_scale", "size", "peak_gb" } }

POST $MUX_BASE_URL/v1/images/edits              multipart: model=image-adult, prompt, image (or image[]: the first is used),
  strength=0.7 (0.05–1: how much is redrawn), mask (optional: OpenAI's convention, transparent = edit; or a grey mask,
  white = edit), size (default: the image's shape at ~1 MP), mode, steps, seed, n, label (JSON text)
```

**Check the answer:** `model` is `chroma1-hd` and `label_burned` is `true`. A name mux does not know for the tenant
(`image-adult` on a mux without that route, or a bare `chroma1-hd`) is not an error: it goes to the tenant's default
image route, which is not Chroma (seen 2026-12-17: thread on Railway, before the route was there, got FLUX.2 klein).
A model named outright that the tenant may not use is 403 (`mac-studio/chroma1-hd` for thread today).

Allow **≥ 3 minutes** for `fast` (a cold load and a busy Mac) and **≥ 15 minutes** for `full`; Railway cuts a request
at 5 minutes, so through Railway use `fast`. Errors: 400 in words (bad field, the label), 503 `busy` or `memory_busy`
(retry), 504 after 30 minutes.

## Measurements (2026-12-17, M3 Ultra 96 GB)

On a busy Mac: another agent was making homepage pictures on `image-edit-hq`/`image` throughout (FLUX.2 klein requests
every ~15 s in the image server's log), qwen3.6 and the voice models were resident, swap 14–20 GB. Read the times as
upper bounds. Peak is sd-server's lifetime peak footprint (Metal buffers included). Safe-for-work prompts only: a
still life and an invented man (prompts in `deploy/chroma.sh --measure`).

| Run (1024², seed 11/21) | Steps | CFG | Time (load included) | Per step | Peak |
|---|---|---|---|---|---|
| still life, full (euler) | 26 | 4 | **577 s** | 24 s (busy), 12–17 s once the other work paused | 17.6 GB |
| still life, full, 6 steps (speed check) | 6 | 4 | 94 s | 14–15 s | 17.6 GB |
| still life, fast (heun/beta, Flash LoRA) | 10 | 1 | 230 s | 21.5 s (heun: two passes a step) | 17.2 GB |
| still life, **fast (ipndm/beta, Flash LoRA)** | 8 | 1 | **88 s** | 11 s | 17.1 GB |
| portrait, **fast (ipndm/beta)** | 8 | 1 | **96 s** | 11–12 s | 17.1 GB |
| portrait, full | 26 | 4 | stopped at step 8 (23 s a step) when the coordinator asked for the Mac's memory back | | |

sd-server starts in ~12 s; the first job reads the weights (~10 s at 1.5–1.8 GB/s). With CFG > 1, sd.cpp batches the
two passes of a step (14–15 s), so `full` costs ~1.3× a `fast` step and over 3× the steps.

**Quality (looked at):** the still life in `full` is clean and painterly-photographic (window light, the jug's glaze,
the cut lemon). `fast` at 10 heun steps is as good and more "photo" (texture on the wood, the napkin's weave, peeling
paint); at 8 ipndm steps it is close, a little grainier. The portrait in `fast` reads as a photograph: curly hair with
grey strands, beard, skin texture, the coat's wool, neon bokeh, a believable street — slightly smooth skin. Prompt
fidelity is good but loose on counts (four pears for three). The label is crisp in the bottom-right corner.

### `--measure` again, 2026-12-18 (the full four)

The same four requests as `./deploy/chroma.sh --measure` (1024², seed 11), one at a time, on a Mac that was busier
still: Wan/LTX video (26 GB), the Record app's speech model (19 GB) and qwen3.6 (14 GB) resident, another agent
downloading LTX-2.3, swap 28–37 GB, free memory swinging between 8 and 29 GB. `chroma.sh` gave up three times at its
test image on `memory_busy` (13–22 GB free against the 24 needed), so the four were sent straight to :8328 with a retry
on 503; the script's test image now waits out a 503 for up to 30 minutes too.

| Run (1024², seed 11) | Steps | CFG | Time (load included) | Peak | Label |
|---|---|---|---|---|---|
| still life, fast (ipndm/beta, Flash LoRA) | 8 | 1 | **111 s** (first request: load included) | 17.1 GB | burned |
| portrait, fast | 8 | 1 | **118 s** | 17.1 GB | burned |
| still life, full (euler) | 26 | 4 | **786 s** (~30 s a step; swap 35 GB) | 17.1 GB | burned |
| portrait, full | 26 | 4 | **782 s** (swap 32 GB) | 17.1 GB | burned |

Looked at: `fast` is the better photograph. The fast portrait reads as a street photo (wiry curls with grey, wool and
knit texture, neon bokeh) though its skin is over-textured (dark freckle-like spots); the full portrait is cleaner but
smooth, glossy and "rendered", the look the owner's *more real than real* is against. The still life in fast keeps its
peeling paint, woven napkin and speckled jug (five pears and a lemon for three pears: counts stay loose). Keep `fast`
as the default; on a contended Mac `full` (13 min) is past Railway's 5-minute cut, so through Railway only `fast` works.

**Through Thread, end to end (2026-12-18):** one safe-for-work picture (a teapot and two cups by a window, 1:1, seed 31)
through Thread's own provider (`server/providers/mux.mjs` runAdult inside `adultLabelled`, as its job path runs it),
with Thread's key against Railway mux → `mac-studio/chroma1-hd`: **96 s** with the model warm, `x-mux-model:
mac-studio/chroma1-hd`, Thread's person check and picture check passed, and the PNG carries both labels: mux's pill and
Thread's "AI-generated" box in the pixels, and the text chunk *"AI generated by Thread · Chroma1-HD on Mux, adult
content"* plus IPTC `trainedAlgorithmicMedia` XMP. Found on the way: Thread's real-person check ran on the `fast` route,
whose qwen3.5-0.8b answered at random (7 of 16 wrong, both ways); Thread now asks `interactive` at temperature 0 (7 of 7
right, every time). `image-adult` is open to `thread` on Railway (`allowed: ["+image-adult"]`).

**Still to measure:** edits (img2img and inpainting) on the real model — tested with a stand-in sd-server only — and
832×1216 portraits.

## Proven and not proven

| | Status |
|---|---|
| Chroma1-HD Q8 runs on this Mac through sd.cpp, text to image, both modes | **Proven** (5 images above) |
| Pinned files | **Proven**: SHA-256 of all four equal the Hub's LFS records; the sd.cpp zip equals GitHub's digest |
| Label always on, words in the PNG, no prompt in the file or the logs | **Proven** on real images and in `server/images/test_chroma_server.py` |
| One at a time / busy 503 / memory 503 / bad input 400 / edits form handling | **Proven** with a stand-in sd-server (`test_chroma_server.py`) |
| Opt-in: no tenant without `+image-adult`; never a backup, a bare-route member or a rescue | **Proven** (`server/test/optin.test.ts`) |
| Edits on the real model | **Not run** |
| Through Railway, from Thread's provider, label burned | **Proven** 2026-12-18 (one safe-for-work picture, above) |

## Before and after Thread uses it

Thread (2026-12-17, via the coordinator) has built a per-workspace **adult-content setting**, on only for the owner's
workspace, and shows the `image-adult` row only there; it refuses the route elsewhere. Thread must keep: consent for
any real person depicted, age-gating, the AI label (mux burns it in regardless), its prompt checks against illegal
content (no minors, no non-consensual imagery of real people — Chroma has no filter of its own), and not charging for
it without asking the owner (Apache-2.0 would allow it; the owner's rule asks first for anything adult). Opening it:
`./deploy/chroma.sh --railway` after Railway runs a mux whose `/health` lists `opt-in`.

## Running it

```sh
cd ~/_code/mux/mux && git pull --ff-only
./deploy/chroma.sh              # sd.cpp, weights (pinned), NOTICE, com.mux.chroma, model + route (opt-in), a test image
./deploy/chroma.sh --no-test    # the same without loading the model
./deploy/chroma.sh --measure    # + a still life and a portrait in both modes (one at a time; skips while swap > 30 GB)
./deploy/chroma.sh --railway    # + route image-adult on Railway, +image-adult for thread, +chroma1-hd for gateway-railway
```

Remove: `launchctl bootout gui/$(id -u)/com.mux.chroma`, delete model `chroma1-hd` and route `image-adult` (here and on
Railway), `rm -rf ~/.mux/models/chroma1-hd-sdcpp ~/.mux/sdcpp`.

## Lenovo UltraReal for Chroma: downloaded for later (nice-to-haves, 2026-12-25)

`./deploy/nice-to-haves.sh` fetches Danrisi's realism LoRA from Civitai: `lenovo_chroma.safetensors`, version 2299345,
SHA-256 df934b1a…

- It is a realism LoRA, not an adult one.
- Licence (Civitai's permissions): Rent/Sell, credit required, no derivatives.
- It is kept as `chroma1-hd+later` and not applied.
- To wire it, put it beside the Flash LoRA for stable-diffusion.cpp (`--lora-model-dir`) as an opt-in field.
