# video-h3-tiny: H3-Tiny 17B few-step on the Mac

Owner, 2026-12-27 (about the H3-Tiny post): *"Also install on mux and expose in Thread"*.

Model `minimax-h3-tiny-17b-fewstep`, route `video-h3-tiny` (kind `video`), **opt-in** (`+video-h3-tiny`), **no
fallback**. On Railway for `thread` with `./deploy/video-h3-tiny.sh --railway`. The H3 family table and the shared
prompt format are in [video-h3.md](video-h3.md).

## What it is

- **The model:** [H3-Tiny](https://github.com/fuyi25/MiniMax-H3-Tiny) by Haoshuai Fu and Bin Chen, a structured pruning of
  MiniMax H3's Ref2VA transformer: 33B → **17B** (8 of 50 blocks out, the AdaLN projections made rank 8, "no training",
  50 steps) → **17B few-step** (MeanFlow distillation, each step also told where it lands: *6 steps by default, 4 or
  more*) and → 14B (OKD-recovered, narrower FFN). Video with its own soundtrack from 1–9 reference pictures and a prompt.
  The repos hold the transformer only; text encoder, VAEs and processor are MiniMax's.
- **The variant: `H3-Tiny/MiniMax-H3-Tiny-17B-FewStep-Ref2VA-v0.1` @ `83aa809`** (bf16 diffusers, 7 shards, 34.2 GB,
  17.08B parameters; config: 42 blocks, hidden 5376, FFN 14336, `adaln_rank` 8, plus an `r_time_embedder`). Why:
  - mere.run (the Mac's MLX engine for H3) has fused int8 kernels written for FFN width **14336**; the 14B's FFN is
    9792, so it would need a new engine path. Both 17B checkpoints keep 14336.
  - Of the two 17B, the few-step one makes a clip in **6** transformer calls; the pruned one needs ~50 with CFG off.
  - Upstream's code is PyTorch/diffusers with CUDA kernels; on the Mac the H3 engine that works is mere.run.
- **How mux runs it** (`deploy/h3/convert-h3-tiny.py`, tested against H3-Tiny's own modules in
  `deploy/h3/test_convert_h3_tiny.py`):
  - the transformer renamed to mere.run's tensor names (H3-Tiny's own `scripts/convert_comfyui.py` mapping: q/k/v fused,
    SwiGLU halves swapped), the 168 block matrices requantized to **MLX affine int8/group-64** exactly as mere.run's
    converter does, the rest at the dtypes Sawfwair's base package uses (~18 GB);
  - **the AdaLN branch is not shipped; a table is.** mere.run has no MeanFlow interval input, so the converter
    computes, from H3-Tiny's own time embedders and low-rank AdaLN, the modulations of every step of the 6-step
    schedule in float64 (stored bf16): rows video t, audio t and conditioning 0.999, each with its endpoint r (the next
    grid point; r = t for the held conditioning row), exactly H3-Tiny's `row_time_pairs`. The transformer's header says
    `cache_covered_weights_omitted` and names the table's identity, so mere.run can only run it from the table.
    mere.run's grid (`MiniMaxH3Schedule`, shift 12 video / 3 audio) is the same formula as H3-Tiny's `shifted_sigmas`
    (the test checks it), and the server always asks for that grid (`--steps 7` = 7 points = 6 calls). Another step
    count would make mere.run interpolate the table, which is wrong for an interval model: the server allows none.
  - text encoder (Qwen3-VL, MLX int8), tokenizer, video VAE (fp16) and audio VAE (fp32) from
    `Sawfwair/MiniMax-H3-Ref2VA-MLX-8bit` @ `61dc387` (the base package's `SHA256SUMS` checked for each); its 36 GB
    transformer and its AdaLN cache are not downloaded. `config.json` is the base's with `num_layers` 42.
  - mere.run @ `8fbe433` with **one patch** (`deploy/h3/mere-run.sh`, `MERE_PATCH=p1-layers`): its config check accepted
    exactly 50 blocks; it accepts 1–50. Every other check stays. A 50-block model (video-h3-base, -v3) runs as before;
    the patch changes the build stamp, so the next H3 deploy rebuilds mere.run once.
  - no CFG (H3 Ref2VA is CFG-distilled), `--h3-acceleration quality` only: the speed lanes reuse block outputs
    between steps, and a 6-step model has no steps to spare.
- **The server:** `server/video/h3_base_server.py` (the job API, queue, GPU lock, label and soundtrack handling shared
  with video-h3-base/-v3) from its own launchd agent with `MUX_H3_POINTS=7`, `MUX_H3_ACCELERATIONS=quality`.

## Pinned

| What | Where | Pin |
| --- | --- | --- |
| Source transformer | `mux-cold/h3-tiny-17b-fewstep-source` on the drive while it is converted, then deleted | `H3-Tiny/MiniMax-H3-Tiny-17B-FewStep-Ref2VA-v0.1@83aa8091053aeed77de0b94fe1a6450d112de512`, every shard's SHA-256 from the Hub's LFS record |
| Base parts | in the package | `Sawfwair/MiniMax-H3-Ref2VA-MLX-8bit@61dc387ef1a7166425cdacd63c2340598dcc364f`, `SHA256SUMS` |
| Package | `~/.mux/models/minimax-h3-tiny-17b-fewstep-mlx-8bit` (~55 GB; on the drive when cold) | `transformer.conversion.json` holds the output SHA-256s |
| Engine | `~/.mux/mere-run/bin/mere.run` | `8fbe433…` + `p1-layers` |
| Service | `com.mux.video-h3-tiny` on 127.0.0.1:8349, log `~/.mux/logs/video-h3-tiny.log` | |

`./deploy/video-h3-tiny.sh [--railway] [--no-test]`. Every download goes to the external drive (`h3_fetch`); the script
stops before downloading anything if the drive cannot hold the package, the 34 GB source until it is converted, and
cold storage's 30 GB reserve. The conversion runs on the CPU in `uv`'s pinned torch (one bf16 matrix at a time, the
output held until written). Then a 22-frame 256×160 smoke straight from mere.run and one 5 s 1344×768 clip of a
fictional woman walking through a glass pavilion at golden hour, from a reference picture made on the Mac (FLUX.2 klein).

## Licence

- **Weights: MiniMax H3 Community License Agreement.** H3-Tiny's `LICENSE-MiniMax-H3` has SHA-256 `59b99642…`, the same
  text as every H3 repo, read in full in [video-h3.md § Licence](video-h3.md#licence-read-in-full-2026-12-25-license-sha-256-59b99642-the-same-text-as-every-h3-repo).
  Its NOTICE: *"H3-Tiny model weights are Model Derivatives of MiniMax H3 and are distributed under the MiniMax H3
  Community License Agreement (LICENSE-MiniMax-H3). They are pruned and, where noted, distilled from the official
  MiniMax H3 Ref2VA transformer"*; the card: *"Use of the weights must follow that agreement, including its territorial
  scope and acceptable-use policy"* and *"H3-Tiny is an independent project and is not affiliated with or endorsed by
  MiniMax."* In short: not licensed in the EU, UK, South Korea or USA (the owner's rule: that does not rule it out);
  **outputs may not be used to improve other AI models**; keep `LICENSE` and `NOTICE` and mark modified files (the
  package's `MODIFICATIONS.md` says what mux changed, and keeps H3-Tiny's own LICENSE/NOTICE/README beside the base's);
  "MiniMax H3" on a commercial product's UI; machine-generated content disclosed where published (mux's label); the AUP
  binds users. The weights mux makes are a further Model Derivative and are not published.
- **Code:** H3-Tiny's code is Apache-2.0 (mux reuses its key mapping, credited in the converter). mere.run Apache-2.0
  (`mlx_affine_quantize` copied from its converter). Sawfwair's package: the same MiniMax licence, conversion only.

## API (`server/video/h3_base_server.py` as `video-h3-tiny`, :8349)

```
POST /v1/videos/generations {model: "video-h3-tiny", prompt, reference_images_b64: [1–9 pictures], seed?, seconds (1–10),
     size ("864x480" default | "480x864" | "1344x768" | "768x1344" | "512x320" | "320x512" | "256x160" | "160x256"),
     acceleration? ("quality" only), audio? (default true), label?}
```

As video-h3-base otherwise (H3's prompt format, `<Picture N>` tags, 24 fps, 17n+5 frames, the soundtrack in the MP4).
`steps` and other accelerations are refused (400).

## Measured

Not yet: filled in after the first `./deploy/video-h3-tiny.sh` on the Mac (load time, seconds per clip, peak memory, the
two clips judged).
