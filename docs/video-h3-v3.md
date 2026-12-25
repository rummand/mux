# video-h3-v3: MiniMax H3 Singularity V3 on the Mac

Owner, 2026-12-25: *"Add Singularity V3 too"*.

Model `minimax-h3-singularity-v3`, route `video-h3-v3` (kind `video`), **opt-in** (`+video-h3-v3`), **no fallback**.
On Railway for `thread` with `./deploy/video-h3-v3.sh --railway`. `video-singularity` (V2) stays as it is. The H3
family table and the prompt format: [video-h3.md](video-h3.md).

## What it is

`DataifyResearch/Minimax-h3_Singularity_V3` @ `6a071b1…`, by AIGC-Singularity (AIGC特异点) and the Dataify team: a
**fine-tune of the full base H3 Ref2VA with layers of FL2VA merged in**. Unlike V2 (`video-singularity`: pruned, int8,
a 4-step distill) it is **not distilled**: it runs the base's released schedule, at the base's speed. Published for
ComfyUI in three files: bf16 (66.3 GB), int8 ConvRot (34.0 GB) and a pruned int8 (21.0 GB). mux uses the **unpruned
int8** (`Minimax-h3_Singularity_ref2va_v3_int8.safetensors`, SHA-256 `ad57a3e7…`).

### From its card: training and merge

- **Gaussian-blurred references in training**, so the model draws sharp detail from soft or low-resolution references
  (relying more on silhouette, composition, prompt and time).
- **Selective merge of FL2VA into Ref2VA**: blocks 0–24 from Ref2VA; in blocks 25–49 `attn.qkv_proj`, `attn.out_proj`,
  `mlp.fc1` and `mlp.fc2` from FL2VA; `q_norm`, `k_norm`, `token_refiner` and everything else from Ref2VA. The quantized
  checkpoints were merged "via raw tensor byte transfer without re-quantization".
- **Layer-wise QKV tuning** of general-concept, combat/motion and HDR/image-quality weights (Q, K, V and output
  projections tuned separately; HDR gains on mid-to-deep V, output and modulation).
- Trained with AI-Toolkit (contrastive guidance, a training adapter), shift then linear timestep schedule; data with
  1–9 reference images and 1–3 reference audio clips, up to 21 shots per clip; realistic, costume drama, xianxia, 3D
  and 2D anime; combat, dialogue, magic effects.
- Use: name the visual style, describe single shots continuously and multi-shot clips shot by shot with cut times,
  keep characters' labels, looks, places and actions apart. Every example on the card uses H3's structured prompt.

### Its own evaluation (on its card; judged by Gemini, 6 pairs against the base Ref2VA, 1–5 on 6 equal dimensions)

| | Base Ref2VA | Singularity V3 |
| --- | ---: | ---: |
| Overall mean / 5 | 3.06 | **3.22** |
| Cases won / tied / lost | | **4 / 2 / 0** |
| Reference consistency | **3.42** | 3.00 |
| Prompt following | 2.92 | **3.17** |
| Motion quality and dynamics | 2.92 | **3.50** |
| Physical structure and temporal stability | **3.08** | 2.75 |
| Aesthetics and visual quality | 3.00 | **3.50** |
| Audio quality and AV sync | 3.00 | **3.42** |

The **baseline was better on fine reference detail** (garment patterns, weapon geometry, landmarks, props across shots)
**and temporal stability**: exactly what the owner's training film needs (equipment held right, no lattice). So the base
and V3 are both on mux, to be judged side by side on our own prompt, not on the card's.

## How mux runs it

ComfyUI's int8 ConvRot is not something mere.run reads, so `deploy/video-h3-v3.sh` converts it with **mere.run's own
converter** (`scripts/model-conversion/convert_minimax_h3_convrot.py`, the one that made the base package), through
`deploy/h3/convert-singularity-v3.py`, which swaps its source pins for V3's and adapts V3's file:

- **ConvRot metadata checked** (by range reads of the header on the Hub, 2026-12-25): 1035 tensors; 250 int8 weights
  each with a `weight_scale` and a `.comfy_quant` record `{"format": "int8_tensorwise", "convrot": true,
  "convrot_groupsize": 64}` (one record read; the converter reads every tensor's record and undoes the group size
  it names, so a mix is handled). After dropping ComfyUI's `model.diffusion_model.`
  prefix, the names, shapes and dtypes are **exactly Comfy-Org's base int8 ConvRot**, except six dense tensors V3 keeps
  in bf16 (patch projections, the final layer's outputs, the time embedder), which the wrapper casts to f32 as the base
  stores them (exact).
- Output: MLX affine int8/group-64 `transformer.safetensors` (~36 GB) and its receipt `transformer.conversion.json`
  (V3's repo, revision, hash). The wrapper then compares every tensor's name, dtype and shape with the base package's
  transformer and stops on any difference. Tested here on a synthetic ConvRot file: the V3 path (prefixed, bf16) gave
  bit-identical tensors to the converter's direct path, and the real pin refuses a wrong file by its size.
- **Everything else from the base package**, by symlink (V3 changed only the transformer): `config.json`, the text
  encoder, the tokenizer files, the video and audio VAEs. V3's folder keeps V3's `LICENSE`, `NOTICE`, card
  (`README.singularity-v3.md`) and a `MODIFICATIONS.md` saying what mux changed. Cold storage knows V3 as both folders
  (a shared folder goes out only when neither model is wanted).
- **AdaLN cache:** the base's `adaln_cache.safetensors` is bound to the base transformer's hash and V3 changes the
  modulation weights, so it is **not** used. The converted file keeps every AdaLN weight, so mere.run computes AdaLN live
  by default; the deploy then runs `mere.run model optimize` on V3's folder to build V3's own cache pack (bound to a
  fixed identity the wrapper writes into the file, V3's source hash, so it survives a trip to the drive). If that step
  fails, V3 runs live: the same picture, somewhat slower.
- **Unchecked:** the card says the FL2VA layers were merged "via raw tensor byte transfer without re-quantization".
  That is sound only if FL2VA's int8 file used the same ConvRot rotation as Ref2VA's (the converter undoes the rotation
  each record names, so the records must be true for the transferred bytes). The smoke clip is the test.
- **The runtime and server** are the base's: mere.run @ `8fbe433`, `server/video/h3_base_server.py` on :8334
  (`com.mux.video-h3-v3`), the same API, sizes, `acceleration`, limits and lock as [video-h3-base.md](video-h3-base.md).

`./deploy/video-h3-v3.sh [--railway] [--no-test]` needs the base installed first. It downloads the 34 GB file (onto
the drive when the internal disk cannot hold it and the 36 GB result), checks its SHA-256, converts (CPU; the converter
holds the whole output in memory, so it asks for 45 GB available; tens of minutes), checks, assembles, builds the
cache, runs a 22-frame 256×160 smoke straight from mere.run, installs, registers, and makes one 4 s 512×320 clip.

## Licence

The **MiniMax H3 Community License Agreement** (V3's `LICENSE` SHA-256 `59b99642…`, the same text as the base's and
Omni's): terms in full in [video-h3.md § Licence](video-h3.md#licence-read-in-full-2026-12-25-license-sha-256-59b99642-the-same-text-as-every-h3-repo).
V3's card: *"Use and redistribution of these weights are subject to the territorial and use restrictions in the MiniMax
H3 Community License Agreement, including its Acceptable Use Policy."* The converted weights are a modified MiniMax H3
work: they keep `LICENSE`, `NOTICE` and the `MODIFICATIONS.md`, and are not published by mux. Credit: AIGC-Singularity
and the Dataify team; MiniMax; mere.run (Apache-2.0) for the converter and runtime.

## What to measure

- The conversion: time, peak memory, the header check; the cache build (or why it failed).
- The smoke and the 4 s clip: time, `peak_gb`; against the base on the same prompt (`./deploy/h3-compare.sh`).
- The card's weak spots on our prompt: the kettlebell's shape held, the clothes from the reference, no flicker.

## Measured

On this Mac: not yet run.
