# LTX-2.5 on mux: `video-hq-25` (2026-12-25)

Owner, 2026-12-25: *"Download latest LTX and two other super models for Mac"*. LTX-2.5 22B is Lightricks' newest open
video model (August 2026; its weights and IC-LoRAs on the Hub since 2026-11-26). mux already ran LTX-2.3 on `video-hq`
(`docs/video-hq.md`); this adds 2.5 beside it. Like every video route it is an async job on this Mac, and **the AI label
is burned into every frame of every clip; it cannot be turned off** (`label: false` is 400).

| | |
|---|---|
| Model | Lightricks **LTX-2.5** 22B audio-video DiT, distilled, int8 for MLX by dgrauet: [`dgrauet/ltx-2.5-mlx-q8`](https://huggingface.co/dgrauet/ltx-2.5-mlx-q8) @ `746ca9aacb697d2c739f544d68b584214dedcc75` — only what the distilled and IC-LoRA pipelines read (22 files, 45.0 GB: `transformer-distilled` 20.6, the pack's own **Gemma 4 12B** text encoder 16.0, connector 4.0, conv and AV VAEs 2.9, x2 spatial upscaler 1.0, audio VAE, vocoder, DurationHead, tokenizer, configs, LICENSE). Not fetched: `transformer-dev` (20.6), the distilled LoRA (8.9), the temporal upscaler (0.3) |
| Control | [`Lightricks/LTX-2.5-22b-IC-LoRA-Layout-To-Render`](https://huggingface.co/Lightricks/LTX-2.5-22b-IC-LoRA-Layout-To-Render) @ `892901ee494ccc0b19b0928c68c12c230fa3a06b` (1.3 GB): a grey 3D viewport clip (clay render or blocking playblast from Blender/Unreal/Sets) gives camera, motion and placement; a picture gives the look. **There is no Union-Control (depth/pose/edges) for 2.5** — Lightricks' 2.5 IC-LoRAs are Layout-To-Render, Ingredients, Refine-Details, Pixel-Spatial-Upscaler, Restore, Deblur, Decompression, Colorization, Day-To-Night, Clean-Plate, Alpha-Gen, SDR-To-HDR, Water-Simulation; depth/pose/edges stay on `video-hq` |
| Runtime | [dgrauet/ltx-2-mlx](https://github.com/dgrauet/ltx-2-mlx) **v0.19.1** (`2676343f`, 2026-12-24, MIT), its `uv.lock` (MLX 0.32.2), `~/.mux/video-hq-25-venv`, source `~/.mux/src/ltx-2-mlx-0.19.1`. v0.19 is needed for 2.5's IC-LoRA path (`--stage-2-ic-lora`, the 2.5 upsampler in ic-lora stage 2, the `--low-ram` stage-2 fix) |
| Pipelines | `generate --distilled --no-audio` (8 steps at half size, ×2 latent upscale, 3 at full size; euler-ancestral on 2.5, no CFG); with layout: `ic-lora --lora L2R 1.0 --stage-2-ic-lora --image look.png -1 1.0 --video-conditioning layout.mp4 1.0` (its card's recipe). `--frames` is always given (2.5 would otherwise guess a length from the prompt). `--low-ram` on |
| Service | the same `server/video/hq_server.py` as `video-hq`, a second launchd agent `com.mux.video-hq-25` on 127.0.0.1:**8340** with `MUX_HQ_LTX=2.5` (port 8340: not used on main or `video-wan` (8338) on 2026-12-25; check the Hunyuan branch at merge) |
| mux | model `ltx-2.5-22b` (kind `video`, **opt-in**), route `video-hq-25` lists only it (no fallback). `--railway`: Railway's route → `mac-studio/ltx-2.5-22b`, tenant `thread` gets `+video-hq-25` (`H3_TENANTS` for more) |
| Disk | 45.0 GB pack + 1.3 GB Layout-To-Render + ~2 GB venv. Downloaded **to the external drive** (owner's rule, `h3_fetch`: `mux-cold/ltx-2.5-mlx-q8`, `mux-cold/ltx-2.5-ic-lora-layout-to-render`) and checked there; cold storage knows `ltx-2.5-22b` by those two folders, copies them in on the first request (503 `model_moving_in` with a status URL meanwhile, a few minutes for 46 GB) or for the test clip (`h3_room`, `h3_in`), and sends them out again after 1 h unused. The venv stays internal |

## Why a second agent and not a second model in the running server

- `video-hq` stays byte for byte what it is: its checkout (v0.18.0), venv, pack, Union-Control and LoRAs. Moving it to
  v0.19 would change its outputs (0.19 changed image-guide placement, LoRA application below 8 bits, the AdaLN path) with
  no clip measured, and Thread uses it today.
- 2.5 needs ltx-2-mlx v0.19.1 and different flags (no `--gemma`, layout's `--stage-2-ic-lora`, other control types and
  sizes). One process per job either way: the agent holds nothing between jobs, so the second agent is only an idle Python HTTP server between jobs.
- A separate route keeps opt-in and LoRA families clean: mux's LTX-2.3 LoRAs are tied to `video-hq`
  (`server/src/loras.ts`), so `video-hq-25` refuses `loras` (400 here, `lora_family_mismatch` in mux).
- Both agents take the Mac-wide video GPU lock (`~/.mux/run/video-gpu.lock`): one video job at a time across every
  video server, as before.

## The API (as `video-hq`, with these differences)

```
POST /v1/videos/generations  {model: "video-hq-25", prompt, seed?, seconds (1–10), fps? (12–30, default 24),
     size? ("768x448" | "1280x704" default | "1344x768" | "704x1280" | "768x1344" | "1920x1088" | "1088x1920"; the
            last two ≤ 5 s), image_b64? (the first frame, cropped to fill),
     control?: {type: "layout", video_b64: mp4 (the grey viewport clip), strength? 0–1} (needs image_b64: the look),
     label?: {text?, position?, metadata?}}                                    → 202 {id, status, model}
GET /v1/videos/{id} · /content · POST /cancel — as video-hq (stats {seconds, peak_gb})
```

- **Portrait**: 704x1280, 768x1344 and 1088x1920. Width and height divide by 64.
- **Layout**: don't give the grey frame as the look (a grey look gives a grey clip — its card). Prompt one or two
  sentences describing the finished shot; don't write "clay", "3D" or "Unreal". Its known good size is 1920x1088.
- 400s: `label: false`; `control.type` depth/pose/edges (pointing to `video-hq`); `loras`; layout without `image_b64`;
  layout when the IC-LoRA isn't installed (gate not accepted); 1080p longer than `MUX_HQ_MAX_SECONDS_1080` (5).
- Memory: 32 GB free to start (`MUX_HQ_MIN_FREE_GB`; Gemma 4 12B int8 loads first, 16 GB), the same swap guard.

### Performance transfer with Layout-To-Render (2026-12-26, Thread's Character and performance proposal, phase 0)

A grey clay head clip (itself made on `video-hq-25`: 5 s, 768×1344, 371 s, 23.3 GB peak) as `control: {type: "layout"}`,
and a fictional portrait made on `image-qwen` as `image_b64`. Prompt: the finished shot in two sentences, no "clay".
**5 s at 768×1344 in 771 s, 40.5 GB peak.** The character follows the clay frame by frame: snarl with a wrinkled nose
and bared teeth, tongue out, back to neutral, head still. The face is like the portrait but not the same person: hair,
earrings, top and light hold; the face drifts. Next: a Character reference sheet and higher `strength` on the look, and
the Performer's own render (Thread, phase 1) in place of a generated clay clip.

**With a real Blender rig (same day):** `deploy/face-rig.sh --render` (MPFB's MakeHuman head with the CC0 faceunits01
ARKit units, keyed snarl → tongue out → neutral, Eevee on the Mac in ~2 min) as the layout clip, the same portrait and
prompt: **5 s at 768×1344 in 833 s, 42.4 GB peak, and the face holds**: she stays the woman in the portrait, with the
snarl, the tongue out and the return to neutral where the rig has them. The generated clay clip's face drift came from
the clip, not the model. The tongue comes out longer than the rig's.

## 4K and "how big" (checked upstream 2026-12-25)

- Native 1080p works on 2.5: upstream measured `--distilled` I2V **1088×1920×121 (5 s) at 53 GB peak, 15–19 min** on a
  64 GB M1 Max without `--low-ram` (`docs/reference/metal-and-runtime.md` of ltx-2-mlx). Layout-To-Render with
  `--stage-2-ic-lora` peaked at 51 GB at 1280×704×121 on a 64 GB M5 Max and went over 64 GB at 241 frames. The M3 Ultra
  (96 GB, `--low-ram`) should fit 5 s at 1080p; 10 s at 1080p is unmeasured, so it is capped at 5 s until measured.
- **Native 4K is not offered**: ltx-2-mlx's modality tiling (`--tile-spatial`) is said to unblock "HD/4K" on Mac
  Studios but has no 2.5 measurement, and `ic-lora` refuses tiling. For a bigger clip: 1088x1920 here, then
  `video-upscale` (Kandinsky VSR 2.0, output ≤ 2560 on the long side, `docs/video-upscale.md`). `generate --dfr` (2.5's
  detailing IC-LoRA, Pixel-Spatial-Upscaler, gated too) is the other upstream way to more detail; not wired here.

## Gated repos, and the mirror flag

Every LTX-2.5 repo (Lightricks' and dgrauet's MLX packs) is gated: *"When you click 'Agree and Access', Hugging Face
will share with us your contact details … we may process and use them for marketing and targeted ads."* The pack's
config files answer 401 without a token. The deploy asks first (`hf download` of one small gated file with the Mac's
token) and, if refused, stops (exit 3) naming the two URLs to accept with the account whose token is on the Mac. That
click is the owner's.

`--mirror OWNER/REPO@<commit>` takes the pack from a named community re-upload **only when the official repo is closed
to the token**, prints that it is unofficial, and checks every one of the 22 files against the official pack's SHA-256
(LFS files) or git blob id (small files) at the pin; one that differs stops the run, and `SOURCE-MIRROR.txt` in the pack
says where it came from. Seen byte-identical on 2026-12-25 (all 22 files; only their README differs):
`reverie-studio/ltx-2.5-mlx-q8-distilled@c68a2eba7556c60b605962f374debe43e88fb4e9` and
`eslidiingz/ltx-2.5-mlx-q8@0e4743a6eef811ddbfcb51421c6b40a9e93ebd10`. `samttran/ltx-2.5-mlx-q8-distilled` lacks the AV
VAEs; `MrMofer/ltx-2.5-mlx-q8`, `mlx-community/ltx-2.5-mlx` (bf16, xocialize's layout) and `Mrbizarro/ltx-2.5-mlx-q8` are
other conversions or layouts and fail the check. Layout-To-Render has no checked mirror: without its gate there is no
layout control (the rest works).

## Licences (read 2026-12-25)

- **LTX-2.5 weights, the MLX pack and Layout-To-Render: LTX-2.x Community License Agreement**, licence date
  **2026-08-11** (the pack's `LICENSE`, 34 441 bytes, git blob `aa1e32a7`; upstream
  [LICENSE-2_x](https://github.com/Lightricks/LTX-2/blob/main/LICENSE-2_x)). The same agreement as LTX-2.3's in
  `docs/video-hq.md`:
  - Worldwide, royalty-free, any purpose, including hosting for others and sublicensing, subject to Attachment A —
    **except that entities with annual revenue of USD 10 000 000 or more** need a paid Commercial Use Agreement for
    anything beyond non-commercial research/testing (2.1, 2.2). knitlabs is far below it.
  - **Attachment A** (pass it on in any terms under which others use it): nothing unlawful (1), nothing that exploits or
    harms minors (2), no disinformation (3), no PII to harm (4), **output must be disclosed as machine-generated** (5),
    no defamation or harassment (6, 16), **no impersonation or deepfakes without consent** (7), no automated legal
    decisions, discrimination, exploiting vulnerabilities (8–11, 15), no medical advice (12), no justice/immigration
    profiling (13), no malware (14), no military use (17), no training competing models commercially (18), **no
    circumventing technical limitations, safety features, content filters, watermarking or provenance** (19), no
    product that directly competes with Lightricks without a separate licence (20).
  - **Lightricks' Acceptable Use Policy is incorporated by reference** (the version in force when used; snapshot of
    2026-08-12 read). Besides CSAM, sexual violence and non-consensual imagery, it says **"Do Not Generate Sexually
    Explicit Content"** (depicting sex acts, fetish content) and bars outputs in applications involving unlawful
    pornography or deepfakes. So sexually explicit output from LTX-2.5 breaks its licence, whatever mux does; mux adds no
    content filter of its own and removes none (owner's rules: the licence is written down, the model is not dropped).
  - Section 6: keep every disclosure, metadata, watermark or provenance feature; comply with the EU AI Act and
    California's AI Transparency Act. Our burned-in label and the mp4's metadata are that disclosure.
  - Outputs: Lightricks claims none (5). Derivatives keep this licence and a copy of it. New York law, arbitration.
- **Gemma 4 12B** (inside the pack as the text encoder): Gemma terms with Google's prohibited-use policy.
- **ltx-2-mlx: MIT** (keep its notice). **MLX: MIT.**
- Under the owner's standing rule (research, not commercial, the world) this may be served. If a tenant starts charging
  for its output, raise the USD 10 M threshold and items 18 and 20 with the owner first.

## Running it

```sh
./deploy/video-hq-25.sh --railway   # gate check, v0.19.1 venv, 46 GB pinned to the external drive and checked there,
                                    # agent, model + route (opt-in), Railway for thread, then room, the folders in and
                                    # a 2 s 768x1344 test clip (out again after 1 h unused)
./deploy/video-hq-25.sh --no-test   # no clip (the weights stay on the drive)
python3 server/video/test_hq_server.py   # both servers (2.3 and 2.5) with a stand-in ltx-2-mlx
```

## Measured on this Mac

- 2026-12-25, install test: a 2 s portrait clip at 768x1344, 24 fps (distilled, 8-bit pack, label burned) took
  **116 s on the server (121 s end to end), peak 17.6 GB**, with the model brought in from the external drive first.
  Clip: `~/.mux/logs/video-hq-25-test-portrait.mp4` on the Mac. 1080p and detail (DFR) are still unmeasured.
- 2026-12-26, through Railway as thread: a **5 s** goblet-squat clip at 768x1344, 24 fps, from a FLUX.2 klein first frame
  (the training film's made-up woman), took **300 s at 24.7 GB peak**, after ~3 min bringing the 43 GB in from the drive
  (the first request answered 503 `moving_in` with `retry_after_s`). The squat itself is clean and the body stays
  whole; the kettlebell stayed on the floor and she held a small weight instead.

## Detail (DFR), 48 fps and the diffusion decoder (must-haves, 2026-12-25)

These are opt-in fields that `./deploy/must-haves.sh` makes available (`docs/must-haves.md`). Requests without them run
as before.

- `detail: true` runs ltx-2-mlx's `generate --dfr` with Lightricks' Pixel-Spatial-Upscaler x2 IC-LoRA as the detailing
  LoRA (`--detailing-lora`): keyframes, then a full-resolution detailing pass.
  - The file is `ltx-2.5-22b-ic-lora-pixel-spatial-upscaler-x2-1.0.safetensors` from
    Lightricks/LTX-2.5-22b-IC-LoRA-Pixel-Spatial-Upscaler @0d85601a, gated. Its SHA-256 is read from the Hub with the
    Mac's token. It lives in `~/.mux/models/ltx-2.5-ic-lora-pixel-spatial-upscaler`.
  - Sizes 2560x1408, 1408x2560, 3840x2176 and 2176x3840 are open only with `detail`. They use `--spatial-upscalings 2`,
    which ltx-2-mlx v0.19.1 supports with sides that divide by 128. Clips at these sizes are at most 3 s.
  - A detail job may take up to 4 hours.
- `fps_x2: true` (with `detail`) adds `--temporal-upscalings 1` and the temporal x2 latent upsampler. The output is 48
  fps from a 24 fps clip, and at most 5 s long.
  - The upsampler is `temporal_upscaler_x2_v1_0.safetensors` with its config, from mlx-community/ltx-2.5-mlx @891eef81
    (ungated). It is the same config blob as dgrauet's pack, which video-hq-25.sh does not fetch. It lives in
    `~/.mux/models/ltx-2.5-temporal-upscaler`.
- `decoder: "diffusion"` uses the pack's `vae_decoder_av` (`--video-decoder diffusion`). It is sharper and slower, and
  already in the pinned pack.
- `detail` and `decoder` cannot be combined with `control` (Layout-To-Render). If a file is missing, the request is
  refused in words that name `deploy/must-haves.sh`.
- Licence: LTX-2.x Community License, with Lightricks' Acceptable Use Policy (no sexually explicit output). It is passed
  on to tenants as for the base model.
- **Memory and time are not measured.** Upstream says DFR is Lightricks' production path to 1080p–4K. Whether 3840x2176
  fits in 96 GB is first seen on the Mac.
- `MUX_HQ_DETAIL_LORA` and `MUX_HQ_TEMPORAL_UPSAMPLER` override the paths.

Downloaded for later by `./deploy/nice-to-haves.sh` (kept on the drive as `ltx-2.5-22b+later`):

- The IC-LoRAs Refine-Details, Ingredients, Restore, SDR-To-HDR (with its scene embedding), Deblur, Decompression and
  Alpha-Gen, and the LoRA Slow-Motion-Control. All are gated and under the LTX-2.x Community License.
- Civitai's Better Human Motion and Natural Face & Speech (AdaptiveVision: Image/RentCivit/Rent, no derivatives).
- The Gemma 4 text tower in bf16.

How they would be wired is in `docs/must-haves.md`: more `control.type` values and `--lora`. The bf16 encoder would
need a second pack folder whose `gemma4-12b-ltx-v1/` is the bf16 one.
