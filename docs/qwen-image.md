# Qwen-Image-2.1 on mux: routes `image-qwen` and `image-edit-qwen` (2026-12-18)

The owner's go (2026-12-18, via the coordinator): try Qwen-Image-2.1, the Qwen team's 7.1B text-to-image and
reference-editing model, against FLUX 3 Image Klein (`image-edit-hq`, `docs/image-edit.md`) for Thread, and add it to
Thread only if it is not clearly worse. The bar is the owner's: **"more real than real"**.

**In short:** model **`qwen-image-2.1-q8`** (Osaurus's 8-bit mflux export, 17 GB on disk), a third model of the image
server (`server/images/image_server.py`, one model in memory at a time), on the routes **`image-qwen`** (text to image)
and **`image-edit-qwen`** (edits, up to 10 references). Licence: **Qwen Research License Agreement** — research and
evaluation only, which is what we are (CLAUDE.md); the licence never rules a model out.

**Verdict (2026-12-18):** on photorealism Qwen-Image-2.1 is **as good as FLUX 3, not worse**: better on the
interior (a photograph where FLUX 3 looks rendered) and on lettering (every sign spelled right; FLUX 3 wrote "MARGOOY"
on a side fascia), a little behind on portrait skin detail and the packshot's glaze. But at its own 40 steps it takes
**357–487 s an image and peaks at 28.5 GB** against FLUX 3's **49–96 s and 12.4 GB**, and each run pushed this busy
Mac's swap up by ~18 GB. That is past Railway's 5-minute request limit, so (owner, 2026-12-18: *"run it as a background job"*) **it runs
as an async job**: `POST /v1/images/jobs` answers 202 with an id at once, and the caller polls (below). Thread has it as
the rows *Qwen-Image 2.1* and *Qwen-Image 2.1 Edit* through that job API.

## Licence, read on 2026-12-17 and again on 2026-12-18

`LICENSE` of `Qwen/Qwen-Image-2.1` at `d26bb612`, SHA-256 `8dc973f0…b28d`, "Qwen RESEARCH LICENSE AGREEMENT", release
date 20 September 2026; the Osaurus export carries the same file (checked by `deploy/qwen-image.sh`). A reading, not
legal advice:

- **Grant (§2):** non-exclusive, worldwide, royalty-free licence to use, reproduce, distribute, modify and make
  derivatives **for non-commercial purposes only**, defined (§1(i)) as **research or evaluation**. Commercial use needs
  a separate licence (model-business@notice.qwencloud.com). Under the owner's rule we are research; if Thread ever
  charges money for something made with it, raise it with the owner first.
- **Redistribution (§3):** give recipients the Agreement; mark modified files; keep the notice *"Qwen is licensed under
  the Qwen RESEARCH LICENSE AGREEMENT, Copyright (c) 2026 Hangzhou Tongyi Laboratory Technology Co., Ltd. All Rights
  Reserved."* in a NOTICE file. mux distributes no weights; `deploy/qwen-image.sh` writes that NOTICE beside them anyway
  and says the weights were re-saved and quantised by Osaurus.
- **Use (§4):** follow export-control law; a model trained or improved with Qwen or its outputs and made available
  must say "Built with Qwen" / "Improved using Qwen"; "Qwen" may not be the primary name of a derivative.
- **Outputs:** the licence places no restriction on generated images as such; the Osaurus card quotes the Qwen team:
  "Outputs are not part of the licensed Materials."
- **Other:** no trademark licence (§5b); suing Qwen over the Materials ends the licence (§5c); as-is, no warranty, and
  we indemnify them against third-party claims from our use (§6); governed by the laws of China, Hangzhou courts (§8).

The Osaurus export (`OsaurusAI/Qwen-Image-2.1-mflux-8bit` @ `34a97012`): transformer and the Qwen3-VL text and vision
encoder at MLX affine 8-bit (group 64), VAE fp32, no fine-tuning; "not an official Qwen release". All 11 weight files
are SHA-256 pinned in `deploy/qwen-image.sh`.

## How it is served

`deploy/qwen-image.sh` checks mflux has `QwenImage21Edit` (0.24.0 does), fetches and checks the weights and licence,
writes the NOTICE, and runs `deploy/images.sh --q4 --keep`, which adds `MUX_IMAGE_QWEN_*` to `com.mux.images` (restarted
only when no image is being made) and registers the model and its two routes (Qwen only: a try of this model never
gets another model's picture). mflux's Qwen edit pipeline also does text to image, so one pipeline serves both routes.
Sides are multiples of 32; 40 steps by default; references are resized to 1024² (`MUX_IMAGE_QWEN_REF_RES`). Loading
needs `MUX_IMAGE_QWEN_MIN_FREE_GB` (30) free; a Qwen request while another image is being made is a 503 at once, in
words. The server drops Qwen's vision and text caches after every request, so no picture or prompt outlives it.

## As an async job (2026-12-18)

Through Railway a request is cut at 5 minutes, and Qwen takes 6–8, so Qwen's routes are used as jobs, the way video
and backdrops are (`server/src/router/image-jobs.ts`, `server/images/image_server.py`):

```
POST /v1/images/jobs           {model: "image-qwen" | "image-edit-qwen", prompt, size?, seed?, steps?, images?: [base64, ≤ 10]}
  → 202 {id: "imgjob_…", object: "image.job", status: "queued", progress: 0, step: 0, steps: 40, model}
GET  /v1/images/jobs/{id}      → {status: queued | in_progress | completed | failed | cancelled, progress 0–1, step, steps, seconds, error?}
GET  /v1/images/jobs/{id}/content → {created, model, data: [{b64_json}]}   (409 until completed)
POST /v1/images/jobs/{id}/cancel  → stops it between two steps
```

- The image server takes jobs for Qwen only (any other model is a 400) and one image at a time: a job while another
  image is on the GPU, or with under 30 GB free to load Qwen, is a **503 at once, in words** (mux: `all_models_failed`),
  so the caller waits and asks again rather than queueing blind. Progress is real: an mflux in-loop callback counts the
  denoising steps, and a cancel stops the job at the next step.
- Each mux in the way (Railway, then the Mac) gives its own id and remembers the tenant, the model and the upstream id:
  a tenant sees only its own jobs (`server/test/image-jobs.test.ts`). Finished jobs are kept an hour. Prompts and
  pictures are never logged; the image server's log says only the id, status, steps and seconds.
- Railway's `/health` lists `image-jobs` once it runs this mux; `./deploy/qwen-image.sh --railway` waits for that.
- **Proven live (2026-12-18):** one job from Thread's own provider (`createMuxProvider` → `runQwenJob`) with Thread's key
  through Railway → the Mac: a corner bookshop at dusk, 1024², seed 11, 40 steps. Submitted in 1 s, first step at 22 s
  (the model loading), made at 348 s, **351 s end to end** (the image server: 344 s): past Railway's 5-minute cut, and
  it came through because nothing waited on one request. `x-mux` model `mac-studio/qwen-image-2.1-q8`. Both signs were
  spelled exactly ("THE PAPER LANTERN", "OPEN UNTIL LATE"); a photograph. Started with 32 GB free and swap 24.6 GB.
- Qwen's routes are not opt-in, so `thread` (allowed `["+image-adult"]`: `+` entries only add) reaches them once
  Railway has them; nothing is added to its list.

## Qwen-Image-2.1 against FLUX 3 Image Klein (2026-12-18)

**Setup:** M3 Ultra 96 GB, mflux 0.24.0. The same four prompts to both, **1024×1024, seed 11**, each model at its own
default steps (Qwen 40, FLUX 3 16), one job at a time, each in a fresh image server on a free port
(`tools/image_measure.py`; the live `com.mux.images` untouched), started only with swap under 30 GB and 30 GB free
(20 for FLUX 3). The Mac was busy throughout: video (26 GB), the Record app's speech model (19–20 GB) and qwen3.6
(14–20 GB) resident, other agents rendering. Time includes the load (1–2 s from the page cache). Peak is the process's
lifetime footprint; MLX peak is mlx's own. Pictures: `~/.mux/logs/qwen-vs-flux3/`; the sheet side by side was saved
for the owner as `qwen-vs-flux3.jpg`.

Prompts (synthetic people only): an editorial head-and-shoulders portrait of an invented woman in her early thirties
(freckles, grey-green eyes, charcoal turtleneck, window light from the left, 85 mm); a packshot of a matte sage-green
mug on a wood coaster on white; a Scandinavian living room in late sun (24 mm); a corner bakery at dusk whose sign
reads "MARGOT BAKERY" and whose pavement board reads "FRESH BREAD DAILY" (35 mm).

| Prompt | Qwen-Image-2.1 Q8, 40 steps | FLUX 3 Image Klein Q8, 16 steps |
|---|---|---|
| portrait | **487 s**, peak 28.2 GB (MLX 28.5), swap 20.0 → 38.2 GB | **96 s**, peak 12.4 GB (MLX 9.8) |
| packshot | **480 s**, 27.5 GB, swap 20.8 → 40.5 GB | **78 s**, 12.4 GB |
| interior | **416 s**, 28.2 GB, swap 16.5 → 34.6 GB | **49 s**, 12.4 GB |
| street with text | **357 s**, 28.2 GB | **92 s**, 12.5 GB |

About 9–12 s a step for Qwen and 3–6 s for FLUX 3 on this Mac today: Qwen is **4–8× slower an image** (2.5× the steps
and ~2× a step) and needs **2.3× the memory**. Its 30 GB free-memory floor (`MUX_IMAGE_QWEN_MIN_FREE_GB`) matches the
measured 28.5 GB peak.

**What the pictures show (looked at, each at full size):**

- **Portrait:** both read as photographs of a real person. Qwen follows the brief better (light from a window on the
  left, an editorial three-quarter framing, loose strands and real knit texture). FLUX 3 has the finer skin (pores,
  freckles across the nose) but flat front light. Both made her look nearer 40 than early 30s. Even.
- **Packshot:** both added a chip to the rim (the prompt's "chip-free" was read as "chip": the prompt's fault). FLUX
  3's is the better product shot: speckled stoneware glaze, a finished walnut coaster, a clean reflection. Qwen's mug
  is flatter matte on a bark-edged slice. FLUX 3, slightly.
- **Interior:** Qwen's is a photograph (linen weave, oak grain, sun patches on the wall, a street seen through the
  window). FLUX 3's is pleasant but reads as a 3D render: too clean, warm CG light, a generic print on the wall.
  **Qwen.**
- **Street with text:** both convincing dusk street photos with wet cobbles. Qwen spelled everything right (MARGOT
  BAKERY across the corner fascia, FRESH BREAD DAILY on the board). FLUX 3's main sign and board are right, but a side
  fascia says **"MARGOOY"**, and its cobbles are a touch over-glossy. **Qwen.**

On "more real than real", Qwen is the more photographic model on scenes and the more reliable with words, and FLUX 3
is at least its equal on people and products, at a fifth of the time.

## Proven and not proven

| | Status |
|---|---|
| Weights pinned (11 files) and the licence file checked by SHA-256 | **Proven** (`deploy/qwen-image.sh`) |
| Model choice, busy 503, memory refusal, caches dropped, sides ×32 | **Proven** without weights (`server/images/test_image_qwen.py`) |
| Routes reach Qwen by name; its busy 503 is passed on, never swapped for another model | **Proven** (`server/test/images.test.ts`) |
| Text to image on the real weights, 1024², 40 steps | **Proven** (four pictures above) |
| Edits from references on the real weights | **Not run** |
| On the live image server (`./deploy/qwen-image.sh`: restarts `com.mux.images` when idle) | **Not run**: the comparison used separate processes |
| Async jobs: progress, cancel, one at a time, 503 in words, tenant isolation | **Proven** with stand-ins (`test_image_qwen.py`, `image-jobs.test.ts`) |
| A real job from Thread through Railway, past the 5-minute cut | **Proven** (351 s, above) |

`./deploy/qwen-image.sh --railway` adds `image-qwen` and `image-edit-qwen` to the `thread` tenant only when its allowed
list restricts (has plain entries): `"+name"` entries only add, so a plain name beside thread's `"+image-adult"` would
have cut thread down to the two Qwen routes (fixed 2026-12-18 before it was ever run).

`tools/image_measure.py` takes a free port from the OS for each run: its first version used :8322, which is
`com.mux.minicpm-o`'s realtime server, whose `/health` answered "ok" and which dropped the image request.

## Fast mode: Lightning v2-RL, 4 steps (must-haves, 2026-12-25)

`fast: true` on `/v1/images/generations`, `/v1/images/edits` or `/v1/images/jobs` bakes lightx2v's Qwen-Image 2.1
Lightning v2-RL 4-step LoRA into the pipeline and runs 4 steps. With `steps` you can ask 1–8.

- The LoRA is `qwen_image_21_lightning_v2_rl_4steps_lora_rank64.safetensors` from
  lightx2v/Qwen-Image-2.1-Lightning-v2-RL @682b2529 (0.69 GB, SHA-256 02363ec9…). Licence: Qwen Research License.
- `./deploy/must-haves.sh` puts it in `~/.mux/models/qwen-image-2.1-lightning-v2-rl`, registered under
  `qwen-image-2.1-q8`. `MUX_IMAGE_QWEN_FAST_LORA` overrides the path.
- mflux 0.24's `QwenImage21Edit` takes `lora_paths` and `lora_scales`. A switch between fast and full loads the
  pipeline again.
- It is the only LoRA Qwen takes; `loras` is still refused. Without the file, `fast` is refused in words.
- The research expects about 10x (357–487 s an image → under Railway's 5 minutes).
- **Unverified:** whether mflux applies this LoRA's keys to the pre-quantised 8-bit weights, and how it looks. Both are
  seen on the Mac's first request.

Civitai's Lenovo UltraReal for Qwen 2.1 (Danrisi; Rent/Sell, credit required, no derivatives) is on the drive for
later, kept as `qwen-image-2.1-q8+later`.
