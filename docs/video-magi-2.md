# video-magi-2: MAGI-2 preview (Sand AI) on the Mac

Owner, 2026-12-27: *"Download magi2 to mux"*, and about H3-Tiny and MAGI-2: *"Also install on mux and expose in Thread"*.

Model `magi-2-preview`, route `video-magi-2` (kind `video`), **opt-in** (`+video-magi-2`), **no fallback**. On Railway
for `thread` with `./deploy/video-magi2.sh --railway`.

## What it is

- **The model:** Sand AI's **MAGI-2 preview** (`sand-ai/MAGI-2-preview` @ `2dea51b6`, released 2026-08-05, not gated,
  306.7 GB). Its card: *"a 114B-parameter unified audio-video generation model that activates just 6B parameters per
  token. Built on MagiMoE"*; upstream wants *"NVIDIA Hopper GPUs, 8 of them"*. Text-to-video (and image-to-video
  upstream) with its own sound, 10 s clips, a refiner to 1080p.
- **The build mux runs:** `SarthakRawool/MAGI-2-preview-MLX-LowMem` @ `30ac98b` (116 files, 124.7 GB), made for
  Shuttrr: the transformer from `colinb83/MAGI-2-preview-NVFP4` (MoE experts NVFP4, the rest bf16, one file per layer;
  the README calls it "40 layers, 30B parameters"), the Qwen3.5-27B text encoder as Sand AI ships it (first 62 layers,
  one file per layer so a Mac can stream it), the Wan2.2 video VAE decoder and the Stable Audio Open 1.0 audio VAE
  decoder. Its NOTICE: *"It is not an official Sand AI, Stability AI or Alibaba release and no endorsement is implied."*
  It is the only MLX build; Sand AI's own code needs CUDA.
- **The runtime:** Shuttrr (`sarthakrawool/shuttrr` @ `22a8b6c`, MIT, the pin video-h3 already uses), adapter `magi2`,
  catalog id `magi2-preview`; every weight file's SHA-256 is pinned in Shuttrr's `pinned_files.MAGI2_PREVIEW` (107
  files; the 9 small text files have none on the Hub) and checked by the deploy.
- **What it makes:** text to video only in this build, **10 s at 12.5 fps (125 frames) with 44.1 kHz stereo sound**;
  width and height multiples of 16 from 128 to 1088; Shuttrr's recommendation 448×256, 50 steps, stream residency,
  shift 7, video guidance 5, audio guidance 7 (30 steps "looked rough").
- **The server:** `server/video/magi2_server.py`, a thin layer on `singularity_server.py` (one Shuttrr worker per job,
  the job API, GPU lock, label burn-in and soundtrack of every mux video route): it fixes the clip to 10 s, takes any
  size Shuttrr's adapter accepts (default 448×256), steps 20–100 (default 30, measured below), the two guidances and a negative prompt,
  and refuses pictures, control, camera and x2 (*"takes a prompt only"*).

## Training data: the Seedance claim

A post the owner saw says MAGI-2 was trained on Seedance outputs. What is checked: Sand AI's model card and its blog
post (sand.ai/blog/magi-2-preview) name **no** training data sources and say nothing about Seedance or any other
vendor's outputs; a web search (2026-12-27) found comparisons (kapwing.com/resources/magi-2-vs-seedance-2-5/,
nerdbot.com/2026/11/27/magi-2-vs-seedance-2-5-benchmarks-cost-2026/) but no source for the claim. Written down as an
**unverified claim**; under the owner's rule it does not drop the model. If it is true, ByteDance's terms for
Seedance outputs would bind whoever made them, not mux's use of Apache-2.0 weights; it is noted so the owner knows.

## Licence (read 2026-12-27)

- **MAGI-2 preview: Apache-2.0** (card `license: apache-2.0`, *"Apache 2.0. See LICENSE."*; the MLX build's `LICENSE` is
  the Apache-2.0 text). Keep the licence and NOTICE with any copy; state changes.
- **The audio decoder (`audio_vae/`): Stability AI Community License.** The NOTICE: *"Stable Audio Open 1.0 audio VAE
  decoder … licensed under the Stability AI Community License (terms: https://stability.ai/license): free for research,
  personal and non-commercial use; commercial use requires under USD 1M annual revenue, above that a paid Stability
  Enterprise License is required. MODIFIED: the weight-norm layers were folded into plain weights"*, and *"any copy of
  this repository must keep this NOTICE, and must keep the Stability terms for the audio decoder."* The repo's licence
  tag is `apache-2.0-with-stability-ai-community-license`. Under the owner's rule (research, not commercial) it is fine;
  if a tenant charges for MAGI-2 clips, raise it with the owner first (CLAUDE.md).
- Text encoder (Qwen3.5-27B) and the Wan2.2 VAE: Apache-2.0. Shuttrr: MIT. mux keeps `LICENSE`, `NOTICE` and
  `shuttrr.json` in the weights folder (the deploy checks they are there).

## Pinned

| What | Where | Pin |
| --- | --- | --- |
| Weights | `~/.mux/models/magi-2-preview-mlx-lowmem` (124.7 GB; on the external drive when cold) | `SarthakRawool/MAGI-2-preview-MLX-LowMem@30ac98b02cedeb971a6e5e7bc942f6d9e5efee06`, SHA-256 from Shuttrr's pins |
| Engine | `~/.mux/src/shuttrr`, venv `~/.mux/singularity-venv` | `22a8b6c0a2577c2caa465790b948eb7c74da76d6` |
| Shuttrr config | `~/.mux/shuttrr-magi2-home/config.json` (this model only) | written by the deploy |
| Service | `com.mux.video-magi-2` on 127.0.0.1:8348, log `~/.mux/logs/video-magi-2.log` | |

`./deploy/video-magi2.sh [--download-only] [--railway] [--no-test]`; `TEST_SIZE`, `TEST_STEPS` for the test clip.

## API (`server/video/magi2_server.py` as `video-magi-2`, :8348)

```
POST /v1/videos/generations {model: "video-magi-2", prompt, seconds: 10, size? ("WxH", multiples of 16, 128–1088;
     default 448x256), steps? (20–100, default 30), video_guidance? (5), audio_guidance? (7), negative_prompt?, seed?,
     audio? (default true), label?}
```

## Measured

Upstream (M5 Max 64 GB): 256×448, 30 steps: 12.4 min, peak 7.4 GB (stream residency).

On this Mac (M3 Ultra, 2026-12-27, job 20261227-60cf28, Shuttrr @22a8b6c, weights brought in from the drive with `h3_in`):

| clip | steps | seconds (server's `stats.seconds`) | peak | out |
|---|---|---|---|---|
| 10 s, 448×256, 12.5 fps, seed 7, the glass-pavilion prompt | 30 | **3182 s (53 min)**, load included | **9.3 GB** | h264 448×256 + AAC 44.1 kHz stereo |
| 10 s, 896×512, seed 7 | 50 | cancelled at 11 % after 1442 s (~1 % per 5 min, ~7 h whole) | — | — |

There is no separate load time: Shuttrr streams one transformer layer at a time from the SSD on every step, so loading is
spread over the run (the first 8 % in the first minute is the text encoder and setup). This Mac is ~4× slower than the
upstream M5 Max figure at the same size and steps: it shared its memory with the everyday LLMs (9–10 GB free while it ran),
so the stream re-read layers from the internal SSD. The job also waited 12 min in the GPU queue behind another model.
Thread's estimate (`secondsPerSecond` in `app/shared/muxVideo.mjs`) should be 320 s per second of clip at 448×256, not the
480 it guessed for 896×512; at 896×512 a clip is an overnight job. Read the clip back with `./deploy/video-magi2.sh
--print-clip`.

The 448×256 clip, judged by eye (four frames and the sound): one woman throughout, her face, hair and linen dress
stable for the whole 10 s; the glass pavilion, its mullions and the long shadows on the floor are coherent, and the
camera tracks beside her as asked. The grade runs very orange (golden hour pushed hard). The sound is there but quiet:
mean −48 dB, peak −27 dB. The burned-in "AI-generated" label is on every frame (`label: {}`). At 30 steps it doesn't
look rough, so the server's defaults are now 448×256 and 30 steps (they were 896×512 and 50, which would hit the
3 h job limit). Clip: 1 083 336 bytes, sha256 d3c43733…f4b3a5.
