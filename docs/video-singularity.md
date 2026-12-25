# video-singularity: MiniMax H3 Singularity V2 Ref2VA on the Mac

Owner, 2026-12-22, with a screenshot of `WarmBloodAban/Minimax-h3_Singularity` and its file
`Minimax-h3_Singularity_ref2va_v2_pruned_int8.safetensors` marked: *"Please install the video model … that is marked
with red."*

Model `minimax-h3-singularity-v2`, route `video-singularity` (kind `video`), **opt-in**: a tenant reaches it only when its
`allowed` list names `+video-singularity`. Opened to **Thread on Railway** (owner, 2026-12-22: *"Yes go"*;
`./deploy/video-singularity.sh --railway`): Railway's route points at `mac-studio/minimax-h3-singularity-v2`, and this
Mac's `gateway-railway` tenant names the model.

## What it is

- **The model:** "Singularity V2", a community fine-tune of MiniMax H3's reference-to-audio-video model (Ref2VA) by
  WarmBloodAban / WAS, pruned and int8, published for ComfyUI (Apache-2.0 on the fine-tune's card; the base weights
  stay under MiniMax's licence, below). It makes a short clip **with its own soundtrack** of the people or things in
  1–9 reference pictures, doing what the prompt says. 4 distilled steps, 24 fps, clips of 17n+5 frames (up to 15 s
  upstream; mux takes 1–10 s), sizes up to 864×480 (1280×704 with the optional 2× detail decoder, not installed).
- **Why not the marked file itself:** it is the transformer alone in ComfyUI's ConvRot int8 layout (21 GB). It needs
  MiniMax H3's text encoder, vision tower and VAEs beside it, and ComfyUI's int8 path is written for CUDA. The same
  checkpoint has been converted to MLX by SarthakRawool (`SarthakRawool/MiniMax-H3-Singularity-V2-Ref2VA-MLX-8bit`,
  Shuttrr's `convert_singularity.py`: un-rotated and repacked as MLX affine int8, group 64), with everything it needs.
  That is what mux runs.
- **The runtime:** Shuttrr's engine (`sarthakrawool/shuttrr`, MIT; its `fasth3` family and `singularity-v2-ref2va`
  adapter), driven through its worker protocol (`python -m shutter.worker`, JSON lines). One worker per job: nothing is
  held between jobs, a cancel is a kill.

## Pinned

| What | Where | Pin |
| --- | --- | --- |
| Engine | `~/.mux/src/shuttrr`, venv `~/.mux/singularity-venv` | `22a8b6c0a2577c2caa465790b948eb7c74da76d6` |
| Weights (x2/ left out) | `~/.mux/models/minimax-h3-singularity-v2-ref2va-mlx-8bit` (~54 GB) | `ace213d31be0a4e31f9d2539c83e979f3b37aad1` |
| Shuttrr config | `~/.mux/shuttrr-home/config.json` (this model only) | written by the deploy |

Install, re-install or update: `./deploy/video-singularity.sh` (`--ref picture.png` for its test clip, `--no-test`).

## Licence (read 2026-12-22)

The weights are under the **MiniMax H3 Community License Agreement** (`LICENSE` and `NOTICE` in the weights folder):

- Use, change and redistribution only inside the "Applicable Territory", which **excludes the EU, the UK, South Korea
  and the USA**. Under the owner's standing rule (CLAUDE.md, 2026-11-17: *"our location is the world"*) a territory
  exclusion does not rule a model out; it is written here so the owner knows.
- `LICENSE` and `NOTICE` stay with any copy; changed files are marked.
- Products that use it commercially show "MiniMax H3"; above USD 20 M yearly revenue MiniMax's own authorisation.
- **Outputs may not be used to train or improve other AI models.**
- Shuttrr's code is MIT; the MLX repack's own files Apache-2.0 (its NOTICE).

If a tenant starts charging for clips from it, raise it with the owner first (CLAUDE.md).

## API (`server/video/singularity_server.py`, :8331, launchd `com.mux.video-singularity`)

```
POST /v1/videos/generations {model: "video-singularity", prompt, reference_images_b64: [1–9 pictures], seed?,
     seconds (1–10), size ("640x352" | "864x480" | "352x640" | "480x864"), audio? (default true), label?}
GET  /v1/videos/{id}, /v1/videos/{id}/content, POST /v1/videos/{id}/cancel   (as every mux video route)
```

- The clip is the 17n+5 frames that cover `seconds` (2 s → 56 asked, 2.3 s), not trimmed to `seconds`.
- **No AI mark in the clip by default** (owner, 2026-12-22, from Still's side: *"you don't brand anything in there or
  do anything where you can see it's AI"*). A request that sends `label` (as on mux's other video routes) gets the mark
  in every frame and the words in the mp4's metadata; without it there is neither. The model's soundtrack is kept as
  AAC (`audio: false` drops it).
- **What the licence says about it** (read 2026-12-22): an AI-generation identifier in files is only *encouraged*
  (§III.3b), as is "Powered by MiniMax H3" (§III.3a). Two terms do bind whoever publishes the clips: the Acceptable Use
  Policy's item 12 forbids putting outputs "in or to any public environment … without clearly and prominently
  disclosing that such … content is machine-generated", and §IV.2 asks a commercial product to show "MiniMax H3" in its
  UI. Neither needs a mark in the pixels: a caption, post text or the product's own page does it. The owner took
  responsibility for the licence (2026-12-22); the EU AI Act's deepfake disclosure (Art. 50(4)) falls on whoever
  publishes realistic generated people.
- Memory: a job waits up to 15 min for 26 GB free; a clip that pushes swap past 40 GB and 4 GB past its start is
  stopped. Shuttrr's `fast` mode picks the memory step that fits. It shares the Mac-wide video GPU lock.
- Tests without weights: `~/.mux/singularity-venv/bin/python server/video/test_singularity_server.py` (a stand-in
  worker that speaks the protocol).

## Measured

Upstream (SarthakRawool, 64 GB M5 Max): 320×320, 22 frames, 4 steps: 24.3 s, peak 22.2 GiB.

On this Mac (M3 Ultra, 96 GB), 2026-12-22, `./deploy/video-singularity.sh` (busy Mac: swap at 34 GB from before, chat
models loaded): one FLUX.2 klein reference picture (a synthetic woman in a green raincoat on a street), 640×352,
2 s asked → 55 frames, seed 7: **98 s for the job (model load included), peak 21.7 GB, no swap growth**. Her face and
coat held, taxis passed behind her, a soundtrack (mean −21 dB) came with it, the AI label in every frame (it was on by default then). Clip:
`~/.mux/logs/video-singularity-test.mp4`.

Found on the way (fixed in the deploy and server):
- Shuttrr's pyproject leaves out each model's packages; the deploy installs this model's catalog `needs` (`tokenizers`),
  pinned below 1.0 (1.0 dropped `Tokenizer.encode`, which Shuttrr calls).
- Shuttrr's face-fix pass (on by default on big Macs) indexes the 8-step schedule and fails on this 4-step model, after
  denoising; mux sends `face_fix: "off"`.

Through Railway with Thread's key, 2026-12-22: 2 s at 640×352 from the same reference, **103 s** queued to done,
video + soundtrack, `label_burned: true`.

## X2 Detail decoder: downloaded for later (nice-to-haves, 2026-12-25)

`./deploy/nice-to-haves.sh` puts `speach1sdef178/MiniMax-H3-X2-Detail-VAE` @d2df321f on the drive as
`minimax-h3-x2-detail-vae`:

- `MiniMax-H3-X2-Detail-v1.safetensors`, SHA-256 2296840f…
- its LICENSE and NOTICE; the card says "other", so read them before serving
- kept as `minimax-h3-singularity-v2+later`

Shuttrr lists a 2x detail decoder as optional, which could take video-singularity to 1280x704. Wiring it means pointing
Shuttrr's decoder option at this file, then a test clip. Not done.
