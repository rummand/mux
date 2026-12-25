# video-h3-base: the full base MiniMax H3 Ref2VA on the Mac

Owner, 2026-12-25: *"We want to download a full h3 base"*.

Model `minimax-h3-base-ref2va`, route `video-h3-base` (kind `video`), **opt-in** (`+video-h3-base`), **no fallback**.
On Railway for `thread` with `./deploy/video-h3-base.sh --railway` (others: `H3_TENANTS='thread <tenant>'`). The H3
family table and the shared prompt format are in [video-h3.md](video-h3.md).

## What it is

- **The model:** MiniMax's own H3 Ref2VA transformer (`MiniMaxAI/MiniMax-H3`, partition `Ref2VA`): the released model,
  **not pruned, not distilled**, CFG-distilled only (one model call per step), on its released flow schedule (shifts
  12/3; mere.run picks 9, 16 or 21 points from the clip's size, ≤ 12 with `maximum`). Every community H3 on mux
  (Singularity V2, V3) and FastVideo's Omni start from it; this is the reference the others are judged against.
- **The build:** `Sawfwair/MiniMax-H3-Ref2VA-MLX-8bit` @ `61dc387…` (70.9 GB, 14 files, `SHA256SUMS` in the repo): the
  transformer converted by mere.run's `convert_minimax_h3_convrot.py` from `Comfy-Org/MiniMax-H3@fd70b39`'s
  `minimax_h3_ref2va_int8_convrot.safetensors` (each of the 250 int8 matrices' ConvRot rotation undone, then MLX affine
  int8/group-64, 285 tensors kept dense; 36.0 GB, SHA-256 `234f22f6…`), the Qwen3-VL text
  encoder in MLX int8, the video VAE fp16, the audio VAE fp32, and a 31-point **AdaLN cache** (873.8 MB) bound to the
  transformer's SHA-256. Eight-bit is the lowest Ref2VA precision its maker publishes ("lower precision did not meet the
  visual quality bar").
- **The runtime:** mere.run (`sawfwair/mere-run` @ `8fbe433`, Apache-2.0), native Swift/MLX, built from source on the
  Mac (`deploy/h3/mere-run.sh`) into `~/.mux/mere-run/bin/mere.run`. It is the engine that made and validated this
  package. Run per job as `mere.run video generate --model-root <folder> --reference image:<p>… --num-frames N --width W
  --height H --seed S --h3-acceleration maximum --progress-json --output out.mp4 -- "<prompt>"`.
- **The server:** `server/video/h3_base_server.py` (the job API, queue, GPU lock, label and soundtrack handling of
  `singularity_server.py`; only the engine differs). Progress comes from mere.run's `--progress-json` lines (the denoise
  steps are 12–90 % of a job). One file serves `video-h3-v3` too, from its own launchd agent.

## Pinned

| What | Where | Pin |
| --- | --- | --- |
| Engine | `~/.mux/src/mere-run` → `~/.mux/mere-run/bin/mere.run` (+ its MLX bundle beside it) | `8fbe433ebcb1b825ecc94e45af52e1b8602b8dc3` |
| Weights | `~/.mux/models/minimax-h3-ref2va-mlx-8bit` (70.9 GB) | `61dc387ef1a7166425cdacd63c2340598dcc364f`, `SHA256SUMS` checked |
| Original (with `--original`) | `/Volumes/PortableSSD/mux-cold/archive/minimax-h3-official-ref2va-bf16` (~144 GB) | `MiniMaxAI/MiniMax-H3@ec19cc6` `Ref2VA/` (not run, not registered) |
| Service | `com.mux.video-h3-base` on 127.0.0.1:8333, log `~/.mux/logs/video-h3-base.log` | |

`./deploy/video-h3-base.sh [--railway] [--original] [--no-test]`: builds mere.run (Xcode with its Metal toolchain, Git
LFS; ~15–30 min the first time), makes room with cold storage if the internal disk has under 96 GB free, fetches and
checks the weights, installs the service, registers model, route and cold-storage folder, then a **22-frame 256×160
smoke** straight from mere.run (proves the engine reads the folder) and **one 4 s 512×320 clip** through the server.
`--original` also puts MiniMax's official BF16 Ref2VA on the drive as an archive (gated on the Hub: accept the licence
there and `hf auth login` once if it refuses).

## Licence

The same **MiniMax H3 Community License Agreement** as every H3 (`LICENSE` SHA-256 `59b99642…`, identical to FastH3
Omni's and Singularity V3's); terms written in full in [video-h3.md § Licence](video-h3.md#licence-read-in-full-2026-12-25-license-sha-256-59b99642-the-same-text-as-every-h3-repo).
In short: not licensed in the EU, UK, South Korea or USA (the owner's rule: that does not rule it out); outputs may not
improve other AI models; keep `LICENSE`, `NOTICE` and `MODIFICATIONS.md` with any copy; "MiniMax H3" on a commercial
product's UI; machine-generated content disclosed where published; the Acceptable Use Policy binds users. The package's
`MODIFICATIONS.md` records Sawfwair's changes (conversion only: "No transformer weights were trained, fine-tuned,
distilled, merged, or pruned"). mere.run is Apache-2.0; the Qwen3-VL encoder architecture Apache-2.0.

## API (`server/video/h3_base_server.py` as `video-h3-base`, :8333)

```
POST /v1/videos/generations {model: "video-h3-base", prompt, reference_images_b64: [1–9 pictures], seed?, seconds (1–10),
     size ("512x320" | "320x512" | "256x160" | "160x256" | "864x480" | "480x864"), audio?, label?,
     acceleration? ("quality" | "balanced" | "maximum", default maximum)}
GET  /v1/videos/{id}  (stats {seconds, peak_gb, acceleration}), /v1/videos/{id}/content, POST /v1/videos/{id}/cancel
```

- `acceleration`: `quality` runs every block on the exact trajectory (slowest); `balanced` and `maximum` add mere.run's
  sparse attention and guarded step reuse at long sequences (`maximum` is what mere.run's own receipt used).
- No `x2`, `steps` or `face_fix` (400): the base runs its released schedule at the size asked.
- Memory: a job waits up to 15 min for **60 GB free** (an estimate: 36 GB transformer + 28 GB int8 text encoder, loaded
  in turn; replace it with the measured peak). Swap growth over 6 GB past 40 GB stops it. Time limit 3 hours. Shares the
  Mac-wide video GPU lock.

## Expected times

Upstream receipt (mere.run, M4 Max 128 GB, `maximum`): **512×320, 124 frames (5.2 s): 1,724 s** (29 min), coherent,
with intelligible synchronized dialogue; a 256×160, 22-frame smoke before it was coherent too. On this Mac (M3 Ultra,
96 GB) expect roughly 15–30 min for the 4 s 512×320 test (107 frames), a few minutes for the smoke, and hours for 8 s at
864×480 (the cost grows faster than the pixel count). It is the slow, careful reference, not the everyday route.

## The comparison

`./deploy/h3-compare.sh` runs the same goblet squat (H3's prompt format, one FLUX.2 klein reference, seed 7, 4 s,
portrait) on every H3 route that is installed: Singularity V2, FastH3 Omni, the base and V3, and puts them side by side.
What to look for and the per-route times: [video-h3.md § Comparing the H3 routes](video-h3.md#comparing-the-h3-routes).

## What to measure

- The smoke and the 4 s clip: wall time, `peak_gb`, swap; look at the clip and listen.
- `quality` against `maximum` on the same clip: time, and whether the picture changes.
- 8 s portrait (the length that broke V2).

## Measured

On this Mac: not yet run.

## The LightX2V Ref2V 4-step adapter: downloaded, not wired (must-haves, 2026-12-25)

`./deploy/must-haves.sh` puts `lightx2v/Minimax-h3-Turbo` @ff0edf44 on the drive as `minimax-h3-turbo`:

- `minimax_h3_ref2v_turbo_4step_v0.1_bf16.safetensors` (1.38 GB, SHA-256 9e642fc8…), with its LICENSE and NOTICE
- MiniMax H3 Community License
- kept as `minimax-h3-base-ref2va+later`, so it does not come in with the base

**How to wire it later.** mere.run pins this adapter as `minimax-h3-lightx2v-ref2v-4step-v0.1`.

1. Run `mere.run adapter pull minimax-h3-lightx2v-ref2v-4step-v0.1`, or point it at this file.
2. Run `mere.run video generate … --h3-adapter minimax-h3-lightx2v-ref2v-4step-v0.1` with 4 steps.

In `h3_base_server.py` that would be an opt-in `speed: "turbo"` adding those two arguments. Test it against the full
schedule's clip first; on V3 it is untested.

For later, also on the drive:

- `lightx2v/Minimax-H3-Turbo-Fusion` @660ce29d: the 4-step lite r32 adapter. mere.run does not pin it yet.
- `lightx2v/MiniMax-H3-Prompt-Rewriter-Qwen3.5-9B-Ref2VA` @4b602d00 (19.3 GB). It rewrites short prompts into H3's
  structured format. The card states no licence; the repo's LICENSE file is fetched beside it and should be read before
  serving. It needs `mlx_lm.convert` before mux's LLM side can run it, as a route such as `h3-prompt`.
