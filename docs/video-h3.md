# video-h3: FastH3 Omni 8-Step V1 on the Mac

Owner, 2026-12-25: *"What the fuck is wrong with h3 we need to get it fixed or download a try another h3 version"*.

Model `fasth3-omni-8step`, route `video-h3` (kind `video`), **opt-in**: a tenant reaches it only when its `allowed`
list names `+video-h3`. **No fallback candidate**: when H3 is busy or out on the drive the caller waits for H3 (with
`GET /v1/models/video-h3/status` saying why), never gets another model's answer. Opened on Railway to `thread` by
`./deploy/video-h3.sh --railway` (others: `H3_TENANTS='thread <tenant>' ./deploy/video-h3.sh --railway`).

The H3 family on mux now (one comparison plan for all four: [below](#comparing-the-h3-routes)):

| Route | Model | What | Steps | Engine | Doc |
| --- | --- | --- | --- | --- | --- |
| `video-singularity` | `minimax-h3-singularity-v2` | WAS's pruned int8 community fine-tune | 4 (distilled) | Shuttrr | `video-singularity.md` |
| `video-h3` | `fasth3-omni-8step` | FastVideo's own 8-step Ref2VA distill | 8 (distilled) | Shuttrr | this file |
| `video-h3-base` | `minimax-h3-base-ref2va` | MiniMax's full base Ref2VA, int8 | released schedule (9–21 points) | mere.run | `video-h3-base.md` |
| `video-h3-v3` | `minimax-h3-singularity-v3` | Singularity V3: base Ref2VA fine-tune + FL2VA merge | released schedule | mere.run | `video-h3-v3.md` |
| `video-h3-tiny` | `minimax-h3-tiny-17b-fewstep` | H3-Tiny: base Ref2VA pruned to 17B (42 blocks), MeanFlow few-step | 6 (distilled) | mere.run (+ a 42-block patch) | `video-h3-tiny.md` |

## Why it was added

Singularity V2 (`video-singularity`) is a community fine-tune, pruned and int8, run at 4 steps with dense attention,
and its MLX build was only checked upstream at 320×320. The owner's training film (`deploy/training-film.sh`, made
through Railway) gave:

- 480×864, 8 s, two references: a **criss-cross lattice** over the torso and arms, and a doubled outline;
- 864×480, 8 s: **white blotches** and a cartoon outline;
- 864×480, 4 s: clean;
- 480×864, 4 s, one reference: a **white haze** around the head.

So the faults grow with clip length and size, on a model that was never checked there. FastH3 Omni is FastVideo's own
distill (not a community prune), trained for 8 steps with its own schedule (PDD), goes through the same Shuttrr adapter
and request contract, has the x2 detail decoder (640×352 drawn at 1280×704), and was picture-checked upstream at
352×640 with 124 frames. A second thought from the same film: its prompts were plain sentences, and **H3 is trained on
a structured prompt format** (below) — part of the fault may be ours.

## What it is

- **The model:** FastVideo's `FastVideo/FastVideo-FastH3-Omni-8-Step-V1` (the `transformer_ref` checkpoint: MiniMax
  H3's Ref2VA transformer distilled to 8 forwards, video-sparse attention). It makes a clip **with its own soundtrack** of
  the people or things in 1–9 reference pictures, doing what the prompt says. 24 fps, clips of 17n+5 frames.
- **The build mux runs:** `SarthakRawool/FastH3-Omni-8-Step-V1-MLX-4bit-LowMem` @ `aeb9cad…` (60.6 GB): the transformer
  in MLX 4-bit (group 64; modulation, gate and text embedder 8-bit), MiniMax H3's Qwen3-VL-32B text encoder (q4_k_m,
  50 layers), vision tower, video and audio VAEs and the `MiniMax-H3-X2-Detail-v1` 2x detail decoder, unmodified.
- **The runtime:** Shuttrr (`sarthakrawool/shuttrr` @ `22a8b6c`, MIT), the same engine and venv as `video-singularity`,
  its `fasth3` adapter (`shutter/adapters/fasth3.py`, Ref2VA in `families/fasth3/ref2va.py`), through the worker
  protocol, one worker per job.
- **The server:** `server/video/singularity_server.py`, unforked, set up by environment in the launchd agent
  (`MUX_SINGULARITY_ROUTE=video-h3`, `_SHUTTER_MODEL=fasth3-omni-8step-4bit`, `_STEPS=8`, `_X2=auto`, `_SIZES=640x352,352x640`,
  …; the file's docstring lists them). With none of the new variables set it behaves exactly as before for Singularity
  (`test_singularity_server.py` unchanged apart from its stand-in drawing 2x when asked).

## Pinned

| What | Where | Pin |
| --- | --- | --- |
| Engine | `~/.mux/src/shuttrr`, venv `~/.mux/singularity-venv` | `22a8b6c0a2577c2caa465790b948eb7c74da76d6` |
| Weights | `~/.mux/models/fasth3-omni-8step-v1-mlx-4bit-lowmem` (60.6 GB) | `aeb9cadcaff87a2781fdbc6ff9c34919c84c6b07`, every file's SHA-256 from Shuttrr's `pinned_files.FASTH3_OMNI` |
| Shuttrr config | `~/.mux/shuttrr-h3-home/config.json` (this model only) | written by the deploy |
| Service | `com.mux.video-h3` on 127.0.0.1:8332, log `~/.mux/logs/video-h3.log` | |

Install or update: `./deploy/video-h3.sh [--railway] [--no-test]`. When the internal disk is short it asks cold storage
for room first (`POST /api/admin/storage/tick`, then sends out the idle folders its plan names, one at a time, saying
each), and stops with the biggest folders listed when nothing idle is left. Cold storage knows the weights folder.

## Licence (read in full 2026-12-25, `LICENSE` SHA-256 `59b99642…`, the same text as every H3 repo)

**MiniMax H3 Community License Agreement** (release/licence date 2026-08-02; licensor Nanonoble Pte. Ltd.), with its
Acceptable Use Policy (Exhibit A):

- **Territory:** the rights apply only in the "Applicable Territory": worldwide **excluding the EU, the UK, the Republic
  of Korea and the USA** (§I.3, I.5, II, V.4; AUP 1). Under the owner's standing rule (CLAUDE.md, 2026-11-17: *"our
  location is the world"*) a territory exclusion does not rule a model out; it is written here so the owner knows.
- **Outputs may not be used to improve any other AI model** (other than H3 and its derivatives) (§V.3).
- **Keep `LICENSE` and `NOTICE`** with any copy given to others, mark modified files, and ship a NOTICE saying "MiniMax
  H3 is licensed under the MiniMax H3 Community License Agreement, Copyright © 2026 MiniMax. All Rights Reserved."
  (§III.1, III.2, III.4). Hosted services (an API like mux) are exempt from the NOTICE file, not from the rest.
- **Show "MiniMax H3"** on the UI of a commercial product or service that uses it (§IV.2); over USD 20 M yearly revenue
  needs MiniMax's written authorisation (§IV.1). "Powered by MiniMax H3", an AI identifier in files and a public write-up
  are only encouraged (§III.3).
- **Downstream:** before giving others access, bind them to terms at least as protective as §V and the AUP and tell
  them (§V.2); a service that lets third parties generate must keep reasonable safeguards and a way to report misuse,
  and act on reports (§V.5).
- **AUP highlights:** no use against minors, impersonation without consent, defamation, election disinformation,
  military use or high-risk automated decisions; outputs put in a **public environment must clearly say they are
  machine-generated** (item 12).
- MiniMax claims no rights in outputs; the user is responsible for them (§VI.4). Hong Kong law and courts (§IX). Suing
  over the Materials or Outputs ends the licence (§VI.3).
- The text encoder's architecture (Qwen3-VL-32B) is Apache-2.0. FastH3 is FastVideo's derivative; this build is a
  modified MiniMax H3 Work by Shuttrr's author (its NOTICE lists every change). Shuttrr's code is MIT.

mux keeps `LICENSE` and `NOTICE` in the weights folder. If a tenant starts charging for clips from it, raise it with the
owner first (CLAUDE.md).

## API (`server/video/singularity_server.py` as `video-h3`, :8332)

```
POST /v1/videos/generations {model: "video-h3", prompt, reference_images_b64: [1–9 pictures], seed?, seconds (1–10),
     size ("640x352" | "352x640", or the doubled "1280x704" | "704x1280"), x2? (true/false), audio? (default true), label?}
GET  /v1/videos/{id}  → as every mux video route, plus stats {seconds, peak_gb, x2, output_size} once it is done
GET  /v1/videos/{id}/content, POST /v1/videos/{id}/cancel
```

- `size` is the generation size. **x2** (the 2x detail decoder) is on when the Mac has room: at the job's start macOS
  must be able to hand out 24 GB (the job's own floor) plus 8 GB for the decoder; otherwise the clip comes out at the
  generation size, and `stats.x2` says which. `x2: true` forces it, `x2: false` leaves it out; asking for the doubled
  size (`1280x704`) is the same as `640x352` with `x2: true`. Upstream's measured default is exactly this: 352×640
  drawn 2x to 704×1280. 864×480 and 480×864 are refused: never checked on Omni, and at native 704×1280 upstream ran
  out of memory on a 64 GB Mac.
- **8 steps**: FastH3 Omni runs exactly one forward per trained PDD block; Shuttrr ignores any other count.
- **face_fix is off.** Shuttrr's face refine (`facerefine.py`) reads `dmd_denoising_steps` from the model's inference
  contract and indexes its 8th rung. Singularity's contract has 4 rungs (index 7 is out of range: the fault already
  seen); **Omni's contract has no `dmd_denoising_steps` at all** (it is a PDD contract: `pdd_step_indices`), so the
  refine would fail with a missing key once a face is found, after the whole denoise. Read from Shuttrr @ 22a8b6c and
  the repo's `fastvideo_inference.json`; not run. The switch is there (`MUX_SINGULARITY_FACE_FIX`) for a Shuttrr that
  handles PDD contracts.
- No AI mark by default (the owner's rule since 2026-12-22, as `video-singularity`); `label` puts it in every frame (at
  the doubled size when x2 ran) and in the mp4's metadata. The soundtrack is kept (`audio: false` drops it).
- Memory: a job waits up to 15 min for 24 GB free (upstream peak 16.5 GB at 352×640×124 with x2 on a 64 GB M5 Max); a
  clip that pushes swap past 40 GB and 4 GB past its start is stopped. Shuttrr's `fast` mode picks the memory step. It
  shares the Mac-wide video GPU lock (`~/.mux/run/video-gpu.lock`): one video job on this Mac at a time.

## H3's prompt format (every H3 route)

H3 was trained on structured prompts in six sections (MiniMax's reference prompt guide, `docs/VIDEO_PROMPT_WRITING_GUIDE_ref_en.md`
in `MiniMaxAI/MiniMax-H3`; every example on the Singularity V3 card; mere.run's `handbook-minimax-h3-ref.md`). Plain
sentences may be part of why the training film's clips looked bad. Write:

```
subject_definitions:
<Subject 1> is the woman in <Picture 1>, with a dark ponytail, a grey t-shirt, black leggings and white trainers, holding a kettlebell at her chest.

summary:
[reference generation] In a bright gym, <Subject 1> does two slow goblet squats facing the camera, with no spoken dialogue.

retention_analysis:
<Subject 1> (appears in [Shot 1]): fully_preserved - her face, ponytail, clothes and kettlebell from <Picture 1> are retained.

detailed_description:
The target video uses a realistic, naturally lit fitness-video style with a static camera.
[Shot 1] A static full-body shot frames <Subject 1> … she sits down slowly between her feet … and stands back up.

overall_soundscape:
A quiet gym room tone, her calm breathing and soft footsteps on a rubber floor.

non_diegetic_music:
No background music.
```

- `<Picture N>` is the N-th reference in `reference_images_b64`, in order; each subject gets one role.
- Multi-shot clips: `[Shot 2] At 00:03.333, …` with the cut's time. Spoken lines: `<Subject 1> (S1) … <d>[English] words</d>`.
- Name the visual style explicitly; descriptions in English (dialogue may be any language).

## Comparing the H3 routes

One test on all four routes, with the same reference picture (`deploy/h3/lib.sh` `h3_reference`: a made-up woman from
FLUX.2 klein, seed 11), the same goblet-squat prompt in H3's format (`H3_SQUAT_PROMPT` in the same file), seed 7, 4 s,
portrait. Each deploy script makes its own clips from them (`~/.mux/logs/<route>-test-*.mp4`); for the side-by-side:

| Route | Size | Expected time on this Mac (M3 Ultra, 96 GB) | Basis |
| --- | --- | --- | --- |
| `video-singularity` | 480×864 | ~3–6 min | 98 s for 2 s at 640×352 here |
| `video-h3` | 352×640 → 704×1280 | ~4–6 min | 228–272 s for 5.2 s on an M5 Max |
| `video-h3-base` | 320×512 | ~25–35 min | 1,724 s for 5.2 s at 512×320 on an M4 Max |
| `video-h3-v3` | 320×512 | as the base | same architecture and engine |

Look for: the criss-cross lattice and doubled outline (V2's 8 s portrait), white blotches or haze, the face and
clothes held to the reference, the squat itself (knees over toes, back straight, standing up again), the sound.

## What to measure (fill in after `./deploy/video-h3.sh`)

- Both test clips: wall time (model load included), `peak_gb`, `x2`, swap before/after; look at them.
- An 8 s portrait clip, one and two references: the case that broke V2.
- The x2 decode's own cost: the same clip with `x2: false`.
- Whether auto x2 turns itself off on a busy Mac (chat models loaded).

## Measured

Upstream (SarthakRawool, Mac Studio M5 Max 64 GB, 352×640 drawn 2x, 124 frames, seed 7): VSA kernel (the shipped
default) 30.8 s/step, 272 s, peak 16.5 GB, swap flat; dense attention 228 s.

On this Mac: not yet run (`./deploy/video-h3.sh` makes the first two clips).

## Fallbacks: a note

Wan VACE was added on the Mac as a fallback candidate of `video-singularity` (not in this repo's deploy scripts). When
H3 is busy or coming in from the drive the router then sends an H3 request to Wan, which refuses it in its own words
("fps must be a whole number"): the caller sees a confusing Wan error instead of "H3 is busy, wait". `video-h3`,
`video-h3-base` and `video-h3-v3` have no fallback. `video-singularity`'s candidates are left as they are for now; the
owner decides (handover, *Waiting on the owner*).
