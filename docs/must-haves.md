# Must-haves and nice-to-haves: the LoRAs, encoders and upscalers beside mux's models

Owner, 2026-12-25: *"Yes add the must-haves to the queue"*, then *"And nice to haves"*. The list, with why each one
and its sources: `docs/research/2026-12-25-loras-encoders.html`. Every file is pinned (repo, commit, SHA-256 or git blob
id, read from the Hugging Face and Civitai APIs on 2026-12-25) in `deploy/addons/must.pins` and `nice.pins`.

- `./deploy/must-haves.sh [--railway] [--no-test] [--gemma qat|plain|8bit|bf16]` — about 45 GB. Downloads, checks,
  registers, wires the opt-in fields below, adds the `video-interpolate` route, restarts the affected servers when idle.
- `./deploy/nice-to-haves.sh [MODEL…] [--skip-gated]` — about 150 GB. Download only.

Both download to the external drive (`h3_fetch`, the owner's rule) and check every file. Gated repos are checked first;
a closed gate stops the run with the URLs to accept. Lightricks' LTX-2.5 and LTX-2.3 IC-LoRA repos are gated, and the
Hub shows their SHA-256 only to an account that accepted the gate. The script reads it at the pinned commit with the
Mac's token, and checks the download against it. The Hub's and Civitai's tokens go to curl on its standard input; they
are never in a command line or printed. Civitai downloads need `CIVITAI_TOKEN` in `~/.mux/civitai.env`.

**Cold storage.** A folder a model uses is registered under that model (`h3_folders`), and kept in its list when the
model's own deploy runs again (`~/.mux/folders-extra/<model>`, merged by `h3_folders` and `deploy/cold-storage.sh`). It
comes in with the model and goes out with it. A file downloaded *for later* is registered as `<model>+later`, so it
stays on the drive and does not come in with every request (a 24 GB encoder nobody uses would take room each time).

**Protections.** No adult LoRAs here (the Wan and Hunyuan installers carry those, with their own gates). The AI label
is burned into every video, including `video-interpolate`'s, where it cannot be turned off. Consent and
illegal-content handling are unchanged.

## Must-haves

| # | What | For | Wired | Licence |
|---|------|-----|-------|---------|
| 1 | LTX-2.5 Pixel-Spatial-Upscaler x2 IC-LoRA (DFR detailing) | video-hq-25 | `detail: true`, up to 3840x2176; `fps_x2`, `decoder` | LTX-2.x Community License (gated) |
| 1b | LTX-2.5 temporal x2 latent upsampler (mlx-community/ltx-2.5-mlx) | video-hq-25 | `fps_x2: true` with detail | LTX-2.x Community License |
| 2 | LTX-2.5 Layout-To-Render IC-LoRA | video-hq-25 | `video-hq-25.sh`'s own; confirmed, not fetched twice | LTX-2.x Community License (gated) |
| 3 | Wan 2.2 LightX2V 4-step distill LoRAs (I2V 1022, T2V 1217) | video-wan | `speed: "distill"` | Apache-2.0 |
| 4 | MiniMax H3 Ref2V 4-step adapter v0.1 (lightx2v) | video-h3-base | download only: `docs/video-h3-base.md` | MiniMax H3 Community License |
| 5 | Qwen-Image 2.1 Lightning v2-RL 4-step LoRA | image-qwen | `fast: true` | Qwen Research License |
| 6 | Gemma 3 12B QAT 4-bit (MLX) | video-hq (LTX-2.3) | the text encoder after a test clip; `--gemma plain` switches back | Gemma Terms of Use |
| 7 | LTX-2.3 temporal x2 and spatial x1.5 upscalers | video-hq | download only (ltx-2-mlx v0.18.0 has no flag) | LTX-2 Community License |
| 8 | RIFE 4.25 (MLX) | new route `video-interpolate` | `POST /v1/videos/interpolate` | MIT (rife-mlx and the weights) |
| 9 | SeedVR2 3B and 7B (numz/SeedVR2_comfyUI fp16, as mflux 0.24 loads them) | stills | download only (below) | Apache-2.0 |

Wan's Seko Lightning pair (a nice-to-have) is `video-wan.sh`'s own `speed: "lightning"`, so it is not fetched again.

**SeedVR2, how it would be wired.** mflux 0.24 has `mflux-upscale-seedvr2` (`--model seedvr2-3b|seedvr2-7b`), which
reads `seedvr2_ema_{3b,7b}_fp16.safetensors` and `ema_vae_fp16.safetensors`. These are the files in
`~/.mux/models/seedvr2-mflux`. A `POST /v1/images/upscale` on the image server would run it in the images venv on one
picture, holding the GPU lock like any image, with an opt-in route `image-upscale`. The 3B one for a 4K still is the
start. Its memory and time are not measured.

## Nice-to-haves (download only)

| Model (doc) | Files | Licence | How it would be wired |
|---|---|---|---|
| ltx-2.5-22b (video-hq-25.md) | IC-LoRAs Refine-Details, Ingredients, Restore, SDR-To-HDR (+scene emb), Deblur, Decompression, Alpha-Gen; LoRA Slow-Motion-Control | LTX-2.x Community (gated) | `control.type` values for each IC-LoRA (`ltx-2-mlx ic-lora`), `hdr-ic-lora` for HDR, `--lora` for slow motion |
| ltx-2.5-22b | Civitai: Better Human Motion, Natural Face & Speech (AdaptiveVision) | Civitai: Image/RentCivit/Rent, no derivatives | `--lora` on the distilled command, once tested |
| ltx-2.5-22b | Gemma 4 12B text tower in bf16 (23.8 GB) | Gemma Terms / LTX-2.x Community | ltx-2-mlx reads the pack's `gemma4-12b-ltx-v1/`; a second pack folder with that subfolder linked to the bf16 one, chosen by a flag |
| ltx-2.3-22b (video-hq.md) | Gemma 3 12B 8-bit; Lightricks' Gemma 3 QAT bf16 | Gemma Terms of Use | `./deploy/must-haves.sh --gemma 8bit` or `bf16` (a test clip; back to the old one if it fails; bf16 loading is unverified) |
| ltx-2.3-22b | IC-LoRAs Pixel-Spatial-Upscaler x2/x4, In-Outpainting, Relight, HDR (+scene emb), Motion-Track-Control; Civitai: Crisp Enhance (vrgamedevgirl) | LTX-2 Community (gated "auto" except Motion-Track); Civitai: no derivatives | more `control.type` values, as Union-Control is today |
| wan2.2-a14b (video-wan.md) | LightX2V I2V slow-motion fix; Wan2.2-Fun reward LoRAs (MPS); orbit-shot camera LoRA | Apache-2.0 | add them to the LoRA library (family `wan22`, high/low pairs); the reward LoRAs were trained on Fun-InP (unverified on base) |
| hunyuanvideo-1.5 | LightX2V 4-step T2V LoRA (ComfyUI keys); Tencent's 720p SR distilled transformer and upsampler (33.4 GB) | Tencent Hunyuan Community (excludes the EU: allowed by the owner's rule) | diffusers' loader mapping for the LoRA and an SR pipeline for 1.5 are unverified; `docs/video-hunyuan.md` on its branch |
| minimax-h3-base-ref2va (video-h3-base.md) | Turbo-Fusion 4-step lite r32; the H3 prompt rewriter (Qwen3.5-9B, 19.3 GB) | MiniMax H3 Community; the rewriter's card states none (its LICENSE file is fetched) | the adapter: as the v0.1 one, when mere.run pins it; the rewriter: `mlx_lm.convert`, then an LLM route |
| minimax-h3-singularity-v2 (video-singularity.md) | X2 Detail VAE | community ("other"; its LICENSE/NOTICE fetched) | Shuttrr's optional 2x decoder: 1280x704 |
| flux2-klein-4b-q4 (image-edit.md) | try-on and consistency-edit LoRAs (xocialize); Civitai Real Skin (Felldude) | Apache-2.0; Civitai: Image/RentCivit, no derivatives | add to the LoRA library (family flux2) |
| flux3-image-klein-q8 (image-edit.md) | SimpleTuner photo-aesthetics, checkpoint 38000 | FLUX Kommunity terms ("other") | LoRA library (family flux3) |
| qwen-image-2.1-q8 (qwen-image.md) | Civitai Lenovo UltraReal (Danrisi) | Civitai: Rent/Sell, credit, no derivatives | Qwen takes only its fast LoRA today; a library family `qwen21` would open it |
| chroma1-hd (chroma.md) | Civitai Lenovo UltraReal for Chroma (a realism LoRA, not an adult one) | as above | stable-diffusion.cpp `--lora-model-dir`, as the Flash LoRA |
| kandinsky-vsr-2 (video-upscale.md) | FlashVSR v1.1 in MLX bf16 | Apache-2.0 | which MLX runner loads these files is unverified |

Left out on purpose: Civitai's "LMS – A Little More Sharpness" (Civitai marks the model nsfw), every adult LoRA, the
community stage-1/2 distill LoRAs and camera LoRAs (marked skip in the research).

## Unverified

Nothing here has run on the Mac yet: no download, no clip, no picture. Memory and time for every wired item are
unmeasured. The gated SHA-256s are read on the Mac. Whether mflux bakes the Lightning LoRA onto the pre-quantised 8-bit
Qwen weights, and whether ltx-2-mlx's DFR runs at 3840x2176 in 96 GB, is first seen there.
