# High-quality video on mux: `video-hq` (2026-12-18)

Thread's homepage needed a believable clip of Elin (an invented adult model) walking outside the pavilion. Wan2.1-VACE
1.3B (`video-depth`) made a 480p clip the owner dropped: the meadow too green and even, the tote lost, her face small and
soft. This route is the stronger model next to it. Like every video route it is an async job on this Mac, and **the AI
label is burned into every frame of every clip; it cannot be turned off.**

## The choice: LTX-2.3 22B (distilled, int8) in MLX through `ltx-2-mlx`

| | |
|---|---|
| Model | Lightricks **LTX-2.3** 22B audio-video DiT, the distilled 1.1 transformer, int8, as converted for MLX by dgrauet: [`dgrauet/ltx-2.3-mlx-q8`](https://huggingface.co/dgrauet/ltx-2.3-mlx-q8) @ `69f8f11996b7b2ee54e82d0db7a5acad14b8685d` (only what the distilled pipeline reads: `transformer-distilled-1.1`, `connector`, VAEs, x2 upscaler, audio VAE, vocoder, configs) |
| Text encoder | Gemma 3 12B IT, 4-bit MLX: [`mlx-community/gemma-3-12b-it-4bit`](https://huggingface.co/mlx-community/gemma-3-12b-it-4bit) @ `86cc6a8dedbc456dd0e4af01a9d09f396f77e558` |
| Control | [`Lightricks/LTX-2.3-22b-IC-LoRA-Union-Control`](https://huggingface.co/Lightricks/LTX-2.3-22b-IC-LoRA-Union-Control) @ `20a580c8606c06a0988d40375a61309e0fe5893d` (`…-ref0.5.safetensors`): one IC-LoRA for depth, pose and edge passes |
| Runtime | [dgrauet/ltx-2-mlx](https://github.com/dgrauet/ltx-2-mlx) **v0.18.0** (`b82b97e3`, MIT), its own `uv.lock` (MLX 0.32.2), in `~/.mux/video-hq-venv`; source in `~/.mux/ltx-2-mlx` |
| Pipelines | no control: `generate --distilled` (8 steps at half size, latent ×2 upscale, 3 steps at full size, euler; no CFG); with control: `ic-lora` (the same two stages with the IC-LoRA in stage 1). Audio is made by the model but not decoded (`--no-audio`) |
| Disk | **~37 GB**: pack 28 GB, Gemma 7.5 GB, IC-LoRA 0.6 GB (the full pack is 87 GB: three transformers and the dev model's LoRAs, not fetched) |
| Service | `server/video/hq_server.py` on 127.0.0.1:8330, launchd `com.mux.video-hq`; one `ltx-2-mlx` child process per job, so nothing is held between jobs and a cancel is a kill |
| mux | model `ltx-2.3-22b` (kind `video`, **opt-in**: `caps.optIn`), route `video-hq` lists only it. No tenant has it; nothing on Railway |

### Why LTX, and why 2.3 rather than 2.5

The research (Thread `docs/research/reports/Photoreal open models for mux.md`) named **LTX-2.5** and **Hyperflow H3
Flash**. Checked upstream on 2026-12-18:

- **Mac support that works.** `ltx-2-mlx` is a pure-MLX port with tagged releases (v0.18.0), a pipeline maturity table
  (distilled, two-stage and IC-LoRA are "Stable", bit-exact with upstream) and packs for LTX-2.3 and 2.5. Hyperflow H3
  Flash's official runtime is PyTorch + CUDA + Triton; its MLX builds are community repos with no Mac timing, and the
  full MiniMax H3 MLX port is reported at ~8.8 min per denoising step on an M3 Ultra.
- **Image to video, so she stays herself.** LTX takes a first frame (and more anchor frames) on every pipeline. H3 Flash
  has a first/last-frame variant (fl2va) and a reference variant, but only through the unproven ports.
- **Depth or pose control, so she follows the Sets take.** LTX has IC-LoRAs for exactly this: Union-Control (depth,
  pose, edges) on 2.3, and on 2.5 **Layout-To-Render**, trained to turn a grey 3D viewport animation plus a styled first
  frame into the finished shot — Sets' job. H3 has no control input.
- **720p and up.** LTX's distilled pipeline renders at the target size (here up to 1344×768); H3's open release stops at
  768p.
- **Time per clip.** Distilled LTX is 8 + 3 steps; measured below. H3 Flash is an estimate of 20–25 min per 5 s.

**Why 2.3 and not 2.5:** every LTX-2.5 repo is gated on Hugging Face — `dgrauet/ltx-2.5-mlx-q8`/`-q4` and Lightricks'
2.5 IC-LoRAs including Layout-To-Render answer 403 to the owner's token. Their gate says: *"When you click 'Agree and
Access', Hugging Face will share with us your contact details … we may process and use them for marketing and targeted
ads."* That is the owner's account and contact details, so it is his click, not an agent's. LTX-2.3 and its Union-Control
IC-LoRA are not gated and share the same licence, port and server. **To move to 2.5** (owner): accept the gate on
`dgrauet/ltx-2.5-mlx-q8` and `Lightricks/LTX-2.5-22b-IC-LoRA-Layout-To-Render` with the account whose token is on this
Mac, then fetch the 2.5 pack's distilled parts (~45 GB of the 75 GB pack: skip `transformer-dev` and the distilled LoRA)
and point `MUX_HQ_PACK` at it; the port detects 2.5 from the pack, and Layout-To-Render goes where the Union-Control LoRA
is. The server's API does not change.

> **2026-12-25:** LTX-2.5 is now its own route, `video-hq-25` (the same server as a second agent): `docs/video-hq-25.md`.

## Licences (read 2026-12-18)

- **LTX-2.3 weights and the IC-LoRA: LTX-2.x Community License Agreement** (dated 2026-08-11, amended 2026-11-11;
  [LICENSE-2_x](https://github.com/Lightricks/LTX-2/blob/main/LICENSE-2_x); a copy is in the pack's `LICENSE`).
  - Worldwide, royalty-free, for any purpose, **including hosting for third parties** (SaaS) — but entities with
    **annual revenue of USD 10 000 000 or more** need a paid commercial licence for anything beyond non-commercial
    research and testing. knitlabs is far below it; watch it.
  - **Attachment A** (use restrictions, plus Lightricks' Acceptable Use Policy by reference) must be passed on in any
    terms under which we let others use it. Among them: no impersonation or deepfakes **without consent** (7), **content
    must be disclosed as machine-generated** (5), nothing that harms minors (2), no disinformation (3), no harassment (6,
    16), no circumventing watermarks, provenance or disclosure features (19), and no product that **directly competes with
    Lightricks' commercial offerings** without a separate licence (20) — keep in mind if Thread ever sells video
    generation as such.
  - **Section 6, AI regulations:** keep every disclosure, metadata, watermark or provenance feature; comply with the EU AI
    Act and California's AI Transparency Act. Our burned-in label and mp4 metadata are that disclosure.
  - Outputs: Lightricks claims no rights in them (Section 5); we are accountable for them.
  - Derivatives (fine-tunes, models trained on outputs) stay under this licence, with a copy of it; modified files say so.
  - Lightricks may update the model or restrict use that breaks the licence; New York law.
- **Gemma 3 12B: Gemma Terms of Use** with Google's prohibited-use policy (used here only as the text encoder).
- **ltx-2-mlx: MIT** (keep its copyright notice). **MLX: MIT.**
- Under the owner's standing rule (research, not commercial, the world as our location) all of this may be served. If a
  tenant starts charging for output from it, raise the USD 10 M threshold and Attachment A item 20 with the owner first.
- **Adult LoRAs on LTX-2.3 (2026-12-25).** Lightricks' Acceptable Use Policy (referenced by Attachment A) **bars
  sexually explicit output**. Told so, the owner decided on 2026-12-25: *"We don't care we are in development mode."* So
  family `ltx2` takes adult LoRAs behind mux's one adult gate (docs/loras.md: admin-added only, seen and used only by
  tenants with `+adult-loras`, the Mac naming each Railway tenant), and the built-in set `ltx-adult` holds
  **DR34ML4Y v3 for LTX-2.3** (`ltx-dr34ml4y`; Civitai model 1811313, version 3082662 "DR34ML4Y_LT3X_v3", base model
  LTXV 2.3, 1.85 GB, SHA-256 `79aa47aafc9079dfac59bf1ddef722bc1878f775e19887e67c534d7615347efc`; by c0ur4ge and ERA5ER
  (DR34MSC4PE); Civitai licence: derivatives not allowed (we publish none), credit not required, commercial use: rent on
  Civitai only; poi false, minor false; tags wan, nsfw, pov, oral, concept, sex and act names; trigger words
  `m15510n4ry`, `bl0wj0b`, `d0ubl3_bj`, `d0gg1e`, `c0wg1rl`, `r3v3rs3_c0wg1rl`). Fetched with the owner's Civitai key
  (`~/.mux/civitai.env`): `POST /api/admin/loras/builtins?set=ltx-adult`. **Not verified:** its tensor names were not
  read here (Civitai's download needs the key); mux checks them on fetch and refuses the file (`family_unsupported`) if
  they are not LTX-2.3's. Refusals for illegal content, minors, real people and non-consent, and the burned-in AI label,
  are unchanged. **Raise the AUP with the owner again before any public or paid use.**

## The API

```
POST /v1/videos/generations  {model: "video-hq", prompt, seed?, seconds (1–10), fps? (12–30, default 24 — LTX's own),
                              size? ("768x448" draft | "1280x704" default | "1344x768" | "704x1280" | "768x1344"),
                              image_b64? (the first frame, cropped to fill),
                              control?: {type: "depth" | "pose" | "edges", video_b64: mp4, strength? 0–1 (default 1)},
                              label?: {text?, position?, metadata?}}            → 202 {id, status: "queued", model}
GET  /v1/videos/{id}         → {id, status, progress, model, error?, seconds, size, fps, label_burned,
                                stats?: {seconds, peak_gb} once succeeded}
GET  /v1/videos/{id}/content → video/mp4 (H.264, yuv420p, no audio), kept 1 hour
POST /v1/videos/{id}/cancel  → {id, status}   (kills the ltx-2-mlx process at once)
```

- **The label is always on.** No `label` means the default mark ("AI-generated", bottom right); `label: false` is 400.
  It is video_server.py's mark and code (Thread's `aiLabel.ts` look), composited after decoding into every frame, with
  the words in the mp4's `comment` and `description`; `label_burned: true` only when the mark was counted into every
  encoded frame.
- Frames: LTX makes 8k+1 frames; the clip is cut to `seconds × fps`. Width and height divide by 64 (half size for
  stage 1, then ×2).
- A control video is cropped to fill the size, resampled to the clip's fps and held on its last frame to the length
  (ffmpeg), then given to the Union-Control IC-LoRA. Depth as depth estimators draw it (near bright), DWPose skeletons, or
  edges.
- No `negative_prompt` (distilled, no CFG: it is ignored), no `reference_images_b64`, no `camera` (400 for those two).
- `loras: [{id, scale}]` (2026-12-23, `docs/loras.md`): up to 3 LTX-2.3 LoRAs from mux's library, given to ltx-2-mlx as
  `--lora <file> <scale>` on `generate --distilled`, or after the Union-Control IC-LoRA on `ic-lora` (both at once); the
  job carries `loras_applied`. Built in: Lightricks' seven LTX-2 19B camera LoRAs (`ltx-camera-dolly-in` …
  `ltx-camera-static`), a trial on LTX-2.3 (owner, 2026-12-23).
- Memory: a job starts only with **32 GB free** on macOS (`MUX_HQ_MIN_FREE_GB`); short of it, it **waits up to 15
  minutes** (`MUX_HQ_WAIT_MEM_S`; Wan lets its model go 10 idle minutes after a job), then fails `out_of_memory` in
  words. Swap already used is no reason to wait (macOS keeps pages there long after RAM is free again), but a clip that
  takes swap over **30 GB** (`MUX_HQ_MAX_SWAP_GB`) and **4 GB** past where it started (`MUX_HQ_MAX_SWAP_GROWTH_GB`) is
  stopped, `out_of_memory`. `MUX_HQ_LOW_RAM=1` streams the transformer's blocks from disk (slower, ~10 GB less).
- One video job on the Mac at a time, across `video`, `video-camera`, `video-subject` and `video-hq`
  (`~/.mux/run/video-gpu.lock`); a queue of 6 here (429 beyond). Prompts and media are never logged; the log line per
  clip is its size, frames, time, peak memory and exit code.

## Measured on this Mac (M3 Ultra, 96 GB)

All on a busy Mac: other agents' Wan, FLUX 3 and Chroma jobs, qwen3.6 and Record's speech model loaded, swap 18–40 GB
through the runs (none of it from these clips). One clip at a time, `--low-ram` (the default), times with the load.

| Clip | Time | Peak (process footprint) | Swap during the clip |
|---|---|---|---|
| text to video, 2 s, 768×448, 24 fps (49 frames), seed 7 — the deploy's bicycle | **89 s** | **14.8 GB** | flat (35.8 GB before and after) |
| image to video, 4 s, 1344×768, 24 fps (97 frames), first frame — Elin, seed 702 | **420 s** | **18.8 GB** | no growth |
| the same, seed 11 (revised prompt) | **381 s** | **23.5 GB** | no growth |
| the same, seed 23 (revised prompt) — kept for the 4 s clip | **261 s** | **22.0 GB** | no growth |
| **10 s**, 1280×704, 24 fps (241 frames), first frame + **edges control** (Union-Control) — Elin along the pavilion, seed 1 | **1161 s** | **24.5 GB** | no growth (8 → 12 GB, other work) |
| the same, seed 2 (prompt naming each piece's look) — **kept** | **1071 s** | **29.9 GB** | no growth |

- About **4½–7 minutes for a 4 s clip at 1344×768** (the spread is the other jobs sharing the GPU), against Wan VACE 1.3B's ~5 min for a 2 s clip at 832×480 on this Mac.
- **Without `--low-ram`** the first try was stopped by the swap guard 18 s in (31 → 38 GB while the 28 GB of weights
  loaded, with ~32 GB free): on this Mac, with its other residents, streaming the transformer's blocks from the SSD is
  the default, and it costs little (the step time is the attention, not the weight reads).
- The label was in every frame of every clip (`label_burned: true`, the pill seen in the frames, the words in the mp4's
  comment).

- **10 s in one pass** (2026-12-18): 241 frames at 1280×704 with a control video fit in one `--low-ram` pass, ~18–19
  minutes, peak 24–30 GB, so `seconds` now goes to 10 (no chaining, no seams).

### A take from Thread's Sets as the control (the 10 s walk, 2026-12-18)

The owner asked for the house and furniture 1:1. The control that held them was **edges**, not depth: Sets' depth pass
draws the glass as a solid plane, so the room behind it is nearly flat in depth, while Sets' **outline pass** (white
edges on black, what Union-Control reads as canny) draws the frames, the corten panels, the doors and every piece of
furniture through the glass. The stand-in was masked out of the edges (Sets' ids pass) so the blocky mannequin's outline
did not shape her; her look and stride come from the first frame (FLUX 3 Klein on `image-edit-hq`, from a Blender render
of the take's first frame, checked line for line against the outline) and the prompt. With the prompt naming each
piece's look (white opal globe, one oak lounge chair, olive tree with silvery leaves), the window mullions, panels, doors,
ceiling lights, rug, sofa, round table, sideboard with the branches vase, lamp, chair and the olive tree in terracotta
sat on the set's lines at 0, 2.5, 5, 7.5 and 10 s. Colours are the model's (the sand sofa came out light grey).

### What it does well and badly (Elin, the homepage walk)

Seen frame by frame (Thread `app/scripts/homepage-journey/CREDITS.md` for the sources):

- **Good:** the first frame's look holds — the corten, the glass and its reflections, the golden side light, the meadow
  with its seed heads and white flowers; her face stays hers at 1344×768 (sharp, the same features through the clip),
  the black floor-length dress, the cognac belt and brass buckle, the gold chain; the skirt moves with the stride and
  the gait reads as a walk, with a slow camera drift back.
- **Weak:** the clip is 4 s and silent (audio not decoded); and the **tote**. On seed 702 it vanished behind her for half the clip and came back in her *other* hand; with
  the prompt saying it stays in her right hand and in view, seed 11 kept it in the right hand, partly hidden by the
  skirt mid-stride, and seed 23 (kept) shows it in her right hand in every frame. Small props at the edge of the body are where LTX-2.3 morphs; pick seeds by looking.
- No depth control was used for this clip: the grey Sets take was shot from inside the glass (camera A), not from the
  meadow where the out-702 still stands. With a take from the same camera, `control: {type: "depth"}` would hold her
  path; Layout-To-Render on 2.5 is the better tool for that.

## Running it

```sh
./deploy/video-hq.sh            # venv, weights (pinned), launchd com.mux.video-hq on :8330, model + route (opt-in), a 2 s clip
./deploy/video-hq.sh --no-test  # the same, no clip
~/.mux/video-hq-venv/bin/python server/video/test_hq_server.py   # the server with a stand-in ltx-2-mlx
```

To let a tenant use it, add `"+video-hq"` to its `allowed` (opt-in: "all routes" does not include it). It is not on
Railway; Thread does not have it yet — the owner sees the first clip first.

## The text encoder: Gemma 3 QAT 4-bit, with a switch back (must-haves, 2026-12-25)

`./deploy/must-haves.sh` downloads `mlx-community/gemma-3-12b-it-qat-4bit` @66fc51ef (8.1 GB; Gemma Terms of Use) to
the drive, registers it under `ltx-2.3-22b`, and makes one 2 s 768x448 test clip with it. The QAT checkpoint is the
one Lightricks' reference pipeline is quantised from.

- When the clip succeeds with that encoder (its stats name it as `text_encoder`), LTX-2.3 keeps it.
- When the clip fails, LTX-2.3 goes back to the old encoder at once.

The choice is the folder named in `~/.mux/video-hq-gemma` (`MUX_HQ_GEMMA_CHOICE`). `hq_server.py` reads it for every
job, so a switch needs no restart:

- `./deploy/must-haves.sh --gemma plain` switches back to `gemma-3-12b-it-4bit-mlx`, video-hq.sh's own. That one stays
  installed and registered.
- `--gemma 8bit` (mlx-community/gemma-3-12b-it-8bit @e7a87a6f, 14.5 GB) and `--gemma bf16` (Lightricks/
  gemma-3-12b-it-qat-q4_0-unquantized @d62fe4f1, 24.4 GB) choose the nice-to-have encoders. Each is tested the same
  way. Whether ltx-2-mlx loads an HF bf16 Gemma folder is unverified.
- When the chosen folder is not on the internal disk, the job uses the old one and says so in the log.

LTX-2.3's temporal x2 and spatial x1.5 latent upscalers are downloaded but not wired. They are from Lightricks/LTX-2.3
@c1521179, not gated, under the LTX-2 Community License, and kept as `ltx-2.3-22b+later`. ltx-2-mlx v0.18.0 has no
flag to choose them on 2.3; DFR's `--temporal-upscalings` is 2.5's. They become a flag when the 2.3 checkout moves to
a release that takes them.

The nice-to-have IC-LoRAs (Pixel-Spatial-Upscaler x2/x4, In-Outpainting, Relight, HDR, Motion-Track-Control) and
Civitai's Crisp Enhance (vrgamedevgirl; no derivatives) are on the drive for later: `docs/must-haves.md`.
