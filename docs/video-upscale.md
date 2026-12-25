# video-upscale: Kandinsky VSR 2.0 on the Mac

Owner, 2026-12-25, for crisp clips on the iPhone: *"An upscale to 1408×2560 with Kandinsky VSR"*.

Model `kandinsky-vsr-2`, route `video-upscale` (kind `video`), **opt-in**: a tenant reaches it only when its `allowed`
list names `+video-upscale`. **No fallback**: the route lists this model alone, so a busy upscaler means waiting, never
another model's answer. It never answers the plain `video` route (opt-in models answer only on a route that lists them).

## What it is

[Kandinsky 6.0 Video Super-Resolution 2.0](https://huggingface.co/kandinskylab/Kandinsky-6.0-VSR-2.0-distilled2steps-Diffusers)
(kandinskylab), the 2-step distilled Diffusers bundle: a 1.41B SR DiT distilled with π-Flow DX to 2 model evaluations
per tile, the KVAE video VAE (1.74B) and an x2 / x4 latent-upscaler bank (3.65B). It upscales a clip by x2 or x4 with
tiled diffusion in the VAE's latent space. VSR 2.0 changes only the DiT weights and the sampler shift (3.5 → 5) from
VSR 1.0; its card says it gives more natural detail and a cleaner x4.

mux runs it through **Shuttrr** (sarthakrawool/shuttrr @ `22a8b6c`, MIT, the same pin and venv as `video-singularity`
and `video-h3`): Shuttrr's MLX port of the diffusers pipeline (`shutter/families/kandinsky_vsr`, adapter
`kandinsky-vsr`). The four models run one after another, so the peak is the biggest stage plus its working memory, not
their sum; Shuttrr picks a memory plan per clip from what macOS can give right now (full → lean: the DiT in 8-bit →
tight: 8-bit and the decoder in small pieces, about 1.6x slower decode) and refuses, in a sentence, a clip that cannot
fit even tight. Dense attention (diffusers' order), the canvas decode. Output H.264 crf 14, the source's audio copied.

- Weights: revision `97dec7ebe8b617aecbaac1938d265c7b6cdb35a3` (Shuttrr's `KANDINSKY_VSR` pin), 16.3 GB (17.45 GB
  decimal), every file's SHA-256 checked against Shuttrr's list; the promo `assets/` are not fetched. In
  `~/.mux/models/kandinsky-6.0-vsr-2.0-distilled2steps`, a cold-storage folder of its own.
- Shuttrr's measurement (its catalogue): 1024x1536 output, 121 frames, 490 s on an M5 Max; up to 361 frames (15 s at
  24 fps), trained on 5 s clips; the clip is cut to 1 + 4k frames (the VAE's stride).

## Licence

**MIT** (the HF card's `license: mit`, read at the pinned revision on 2026-12-25; README SHA-256 `f13f2684…969e`
matches Shuttrr's pin). Copyright (c) 2026 kandinskylab. The terms: keep the copyright and permission notice with copies
of the weights or code; no warranty. Nothing restricts use of the outputs. The card's README is kept beside the
weights. Shuttrr's MLX port (MIT, kandinskylab's code; diffusers parts Apache-2.0, The Kandinsky Team and The HuggingFace
Team) says so in `shutter/families/kandinsky_vsr/NOTICE.md`. Cite: Team Kandinsky, *Kandinsky 6.0 Video: Foundation
Models for Synchronized Video and Audio Generation*, arXiv:2610.05608 (2026).

## How it runs

`server/video/upscale_server.py` on 127.0.0.1:8335, launchd `com.mux.video-upscale`, in `~/.mux/singularity-venv`.
The job API, queue, AI label and the governor's `/health` and `/admin/unload` are `video_server.py`'s. Per job:

- the **Mac-wide video GPU lock** (`~/.mux/run/video-gpu.lock`): never beside an H3 or another video take;
- it waits (queued, up to 15 min) until macOS can hand out 16 GB (`MUX_UPSCALE_MIN_FREE_GB`), and stops a job that
  pushes swap over 40 GB and 4 GB past where it started;
- one Shuttrr worker (`python -m shutter.worker`) per job: weights load for the job and are gone when it ends; cancel
  kills it; nothing is held between jobs;
- without a `label` Shuttrr's own mp4 comes back as it is; with one, every frame is marked, the words go in the mp4's
  metadata, and the audio is put back.

Memory governor: registered with `size_bytes` 16 GB (Shuttrr's own model puts 121 frames of 704x1280 x2 at about
13 GB), so mux's governor makes room before a job and never unloads mid-job. Cold storage knows its folder; status:
`GET /v1/models/video-upscale/status` (or `kandinsky-vsr-2`), as every model.

## API

```
POST /v1/videos/upscale
  {model: "video-upscale", video_b64 | video_url | source_video_id, factor: 2 | 4 (default 2), seed?, label?}
→ 202 {id, object: "video", status: "queued", model}
GET  /v1/videos/{id}           {status, progress, size (the output's), factor, stats once done:
                                {seconds, peak_gb, input_size, output_size, frames, memory_plan, precision}}
GET  /v1/videos/{id}/content   video/mp4
POST /v1/videos/{id}/cancel
```

- **One source**: `video_b64` (an mp4/mov as base64, data: URL prefix allowed), `video_url` (fetched by mux's
  gateway, public web only: every redirect checked again, private and local addresses refused, at most 140 MB), or
  `source_video_id`: a mux video **of the same tenant** (e.g. the H3 clip it just made) — no re-upload. Through Railway,
  when the source and the upscaler are both on the Mac, only the Mac's id for the clip goes down and the Mac reads it
  itself; otherwise the gateway reads the clip and sends it on.
- **Limits** (400 with the numbers): at most **361 frames**; the output at most **2560 on its long side** (x2 takes up
  to 1280, x4 up to 640 on the long side); at least 64 pixels a side. A source that is not done yet is a 409.
- **Sound**: the source's audio is kept. **No AI mark** unless `label` (as on every mux video route).
- `POST /v1/videos/generations` with `model: video-upscale` is a 400 that points here; `/v1/videos/upscale` with any
  other model is a 400 too.

Through Railway: the gateway (`server/src/router/video.ts`, `createUpscale`) forwards `POST {node}/v1/videos/upscale`
to the Mac's mux, which forwards it to :8335; the ids are mux's own at each hop, per tenant (`video_jobs`).
`deploy/video-upscale.sh --railway` checks that Railway's build has the `video-upscale` feature, adds
`+kandinsky-vsr-2` to this Mac's `gateway-railway` tenant, points Railway's route at `mac-studio/kandinsky-vsr-2` and
gives `+video-upscale` to the tenants in `H3_TENANTS` (default `thread`).

## The iPhone chain

1. `POST /v1/videos/generations {model: "video-h3", size: "352x640", x2: true, …}` → FastH3 Omni, 704x1280.
2. When it has succeeded: `POST /v1/videos/upscale {model: "video-upscale", source_video_id: <that id>, factor: 2}`.
3. `GET /v1/videos/{id}/content` → **1408x2560**, H.264 crf 14, the H3 soundtrack kept. Save it to Photos.

The iPhone's own screen is 1320x2868 (16 Pro Max) or 1179x2556 (16): 1408x2560 is at or above it, and Photos plays
it as is.

## Install

On the Mac (through mux-ops: `run_deploy video-upscale.sh --railway`, once this is on main):

```
./deploy/video-upscale.sh --railway
```

It installs Shuttrr at the pin (shared venv), makes room with cold storage if the internal disk has under ~42 GB free,
fetches and checks the weights, writes `~/.mux/shuttrr-upscale-home/config.json`, runs the stand-in test, starts
`com.mux.video-upscale`, rebuilds and restarts this Mac's mux if it does not know `/v1/videos/upscale` yet (waiting for
no request in flight), registers model, route and folder, opens it on Railway, then upscales the newest
`~/.mux/logs/video-h3*-test-portrait*.mp4` (704x1280) x2 and prints the time, peak and the size and sound of
`~/.mux/logs/video-upscale-test-portrait.mp4`.

## Measured

Not yet. To take on the Mac Studio, and write here:

| Clip | Frames | Output | Seconds | Peak GB | Memory plan |
|---|---|---|---|---|---|
| H3 portrait test (704x1280) x2 | | 1408x2560 | | | |
| the same, 4 s | | | | | |

Also look at the clip side by side with the 704x1280 source on the iPhone (faces, hair, text), and note whether x2 of
a 4 s clip fits beside the chat models without a wait.

## Tests

- `server/video/test_upscale_server.py`: the server with a stand-in Shuttrr worker (ffmpeg scales the clip): the run
  request, sizes, sound kept, the label in every frame, every 400, out-of-memory in Shuttrr's words, cancel (running
  and queued), the input clip deleted.
- `server/test/video-upscale.test.ts`: the gateway: `video_b64`, `source_video_id` (own clips only), opt-in, the
  wrong path, `video_url` netGuard (redirects, private addresses, size), and Railway → the Mac with the source passed
  by its id.

## FlashVSR v1.1: downloaded for later (nice-to-haves, 2026-12-25)

`mlx-community/FlashVSR-v1.1-bf16` @1466bf43 (Apache-2.0, 3.5 GB) is on the drive as `flashvsr-v1.1-bf16`, kept as
`kandinsky-vsr-2+later`. It is a one-step streaming video SR built on Wan 1.3B, which could be a faster companion to
Kandinsky VSR. Which MLX runner loads these files is unverified, so it is not wired.
