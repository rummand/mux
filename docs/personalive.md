# PersonaLive on mux: portrait animation (Thread Lab, 2026-12-27)

The owner, about Thread's Lab: *"I think stage flow, persona live, and poly layout. Put them into thread and make an
area called thread experiments or thread lab... Could be there's running services in the background, but it's
something that we have live in the interface."* This is the PersonaLive half of mux's side: route `lab-portrait`,
contract in [`lab.md`](lab.md).

## What runs

| Piece | Source | Licence |
|---|---|---|
| **PersonaLive** (Zhiyuan Li, Chi-Man Pun, Chen Fang, Jue Wang, Xiaodong Cun; *PersonaLive! Expressive Portrait Image Animation for Live Streaming*, arXiv 2512.11253, CVPR 2026), code | [`GVCLab/PersonaLive`](https://github.com/GVCLab/PersonaLive) @ `e82e4eeb11601abab2751479f22cee4facdea762` | Apache-2.0 (`LICENSE`) |
| PersonaLive weights: denoising UNet 4.93 GB, reference UNet 3.44 GB, temporal module 1.82 GB, motion encoder 247 MB, motion extractor 113 MB, pose guider 4.4 MB | [`huaichang/PersonaLive`](https://huggingface.co/huaichang/PersonaLive) @ `b247581c0361b8bee0aa7232eea6e3fdd6e38e60` | **Academic research only** (README, *Disclaimer*); the model card's tag says apache-2.0. We follow the stricter one. |
| Base: SD Image Variations (UNet config and weights, CLIP ViT-L/14 image encoder) | [`fusing/sd-image-variations-diffusers`](https://huggingface.co/fusing/sd-image-variations-diffusers) @ `4ff37f5862b207ff400a343efcdb349de2007e8b`, the Hugging Face team's diffusers copy of Lambda Labs' model. PersonaLive names `lambdalabs/sd-image-variations-diffusers`, which answers **401 on Hugging Face as of 2026-12-27** (gone or made private) | CreativeML OpenRAIL-M (Lambda Labs' release; the copy has no card of its own). Its use restrictions (no harm, no impersonation without consent, no deceiving people that output is human-made, …) are met by the Lab's consent and label rules below. |
| VAE | [`stabilityai/sd-vae-ft-mse`](https://huggingface.co/stabilityai/sd-vae-ft-mse) @ `31f26fdeee1355a5c34592e401dd41e45d25a493` | MIT |
| Face detector | OpenCV Zoo YuNet `face_detection_yunet_2023mar.onnx` (232 589 bytes, SHA-256 `8f2383e4…52fa4`) | Apache-2.0 |
| Age check | this Mac's own `vision` route (Qwen3.6 35B-A3B, already served), tenant `lab-checks` (route vision only, `log_bodies: false`) | as served ([`decisions.md`](decisions.md)) |

The owner's standing rule (2026-11-17: *"we are not commercial, we are research, and our location is the world"*)
allows the academic-only weights. **If Thread ever charges for portraits, raise it with the owner first**: PersonaLive's
weights would not allow it. Attribution: the `NOTICE` beside the weights and this page.

## The port to the Mac

`server/lab/portrait_server.py` (venv `~/.mux/lab-personalive-venv`: Python 3.12, PyTorch 2.7.1, diffusers 0.27.0,
transformers 4.36.2 as PersonaLive pins; 127.0.0.1:8337, launchd `com.mux.lab-portrait`) runs PersonaLive's own
streaming wrapper (`src/wrapper.py`, the one its webcam demo runs: the reference fused once, then four driving frames
in, four frames out, four DDIM steps over a temporal window of four). Nothing in PersonaLive's files is changed:

- **No TensorRT** (its `--acceleration tensorrt` path is never taken) and **no xFormers**: the wrapper's
  `enable_xformers_memory_efficient_attention()` fails and is caught; diffusers' PyTorch attention (SDPA) runs instead.
- **Device `mps`, fp16** (the wrapper's own `device` argument and `dtype: fp16`), `PYTORCH_ENABLE_MPS_FALLBACK=1`.
- **No decord** (no macOS wheels): the driving video is cut and resampled with ffmpeg.
- PyTorch ≥ 2.6 loads with `weights_only=True`; the pinned `.pth`/`.bin` files are read with `weights_only=False`
  while the model loads, as their authors wrote them.
- ARKit tracks (`driving.take`) become a driving video first: the scene server renders the grey Performer's face
  (`/v1/scenes/performances`, framing `face`, draft), and that video drives the portrait.

### What a job does (in order)

1. **Consent** (in mux, before the Mac): `subject` is required, `"fictional"` or `{consent_id}`; mux logs every
   accepted or refused request to `lab_consent` (time, tenant, job, the consent id, the portrait's SHA-256, never the
   picture), readable at `GET /api/admin/lab/consent`.
2. **One face**: YuNet must find exactly one face at score ≥ 0.8 (422 `no_face`).
3. **Adults only**: the face crop goes to the `vision` route; the person must read as an adult with a lower bound ≥ 18
   and the model sure; under 18 **or unsure** is 422 `age_check`. With no key or the route down, refused (never skipped).
4. The portrait is cut to a 512² square around the face; the driving frames to squares around their face.
5. PersonaLive, four frames at a time.
6. **The AI label** (video_server's `Labeller`, the same as every video server) is burned into every frame and written
   into the mp4's metadata; `label: false` is refused (400). `label_burned: true` only once every frame carries it.

## Measured

**Not measured yet.** Installed on the Mac on 2026-12-27 (`--setup`, job 20261227-6eaedb: weights 9.8 GB on the
external drive, 60 server checks passed, `com.mux.lab-portrait` on :8337, route `lab-portrait` → `personalive`, opt-in).
`./deploy/lab-personalive.sh --measure` (FLUX portrait of a fictional person, a Performer take, fps, latency, memory and
a clip) is held until Elin's LoRA training has finished on the gpu lane.

## Live mode

Off (`PORTRAIT_LIVE.available: false` in `server/src/router/lab.ts`) until `--measure` shows ≥ 10 fps; the published
figure is ~15 fps at 512² on an H100, and MPS fp16 at 4 steps is expected to be well below that.

## EditaLive (report only, not installed)

*EditaLive! Unified Character Video Editing for Live Streaming* (arXiv 2608.27123, August 2026, from PersonaLive's first
author; project page huai-chang.github.io/EditaLive): Wan-Animate made causal and streaming, distilled to a **two-step**
sampler (timesteps 1000, 250) with sparse attention, trained as LoRA adapters (rank 128) on self-attention and FFN. The
paper reports a ~17B DiT, **14.5 fps at 384×672 on one H100** (16.4 with Flash-VAED), 0.83 s between chunks. As of
2026-12-27 the paper names no code or weights release and no licence.

On this Mac: the base (Wan2.2-Animate-14B, bf16 ≈ 34 GB of DiT plus umT5, CLIP and the Wan VAE) fits in 103 GB, and
mux already runs Wan-family video ([`video-wan.md`](video-wan.md)). Speed is the problem: by mux's own Wan 2.2 14B numbers on this Mac (2 s at 832×480 with four Lightning steps in a few
minutes, most of it the denoising; [`video-wan.md`](video-wan.md)), a two-step 14B DiT at 384×672 would run **well
under 1 fps**, against the paper's 14.5 on an H100. Usable offline (a 10 s clip in roughly 5–15 minutes), **never live**
here. Judgement: **feasible only as an offline quality tier, and only once weights are released; not a live path on this
Mac.** Nothing installed.

## Flaws

- Unmeasured on this Mac: speed, memory and quality are unknown until `--measure` runs.
- The base is the `fusing/sd-image-variations-diffusers` mirror (the lambdalabs repo answers 401), pinned by commit.
- Checkpoints are pickles: `torch.load` runs with `weights_only=False` while they load (the files are pinned by name
  from the PersonaLive release).
- Live mode is reserved in the contract but off.
