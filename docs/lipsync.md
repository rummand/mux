# Lip-sync for Elin: a test on the Mac (2026-12-27)

Thread's proposal *Voice and lip-sync for Characters (Act it)* (`thread/docs/proposals/2026-12-27-voice-lipsync.html`)
asks what lip-sync needs on mux. The owner: *"Can we lipsync, and also make a voice for Elin... what would we need to
install, that also is and will be a part of Thread Act."* This is a **test only**: no mux route, no Thread UI. It proves
two paths on the Mac Studio with Elin's cloned voice:

1. **Audio → face tracks** (the rig path): a speech file becomes the 52 ARKit blendshape tracks at 30 fps, which the
   Performer render (`POST /v1/scenes/performances`, `docs/performer-render.md`) already plays.
2. **A lip-sync pass on a finished clip**: LatentSync 1.6 redraws the mouth of a generated clip to the line.

Code: `server/lipsync/` (engines, the take builder, the measurements, a test without models), `deploy/lipsync.sh`
(`--put`, `--setup`, `--run`). Inputs are sent in base64 over the operations MCP and deleted when the run ends.

## Engines for audio → ARKit tracks

| Engine | What it is | Runs on the Mac? | Licence |
| --- | --- | --- | --- |
| **NVIDIA Audio2Face-3D v3.0** (`a2f_onnx.py`) | Diffusion model (HuBERT-style audio encoder, 180 M parameters) that predicts the skin, tongue, jaw and eyes of three NVIDIA actors (Claire, James, Mark) at 60 fps; the SDK solves ARKit weights from the skin | **Yes, without CUDA**: the released `network.onnx` runs in onnxruntime on the CPU, and the SDK's window/GRU loop, skin smoothing and bounded-least-squares ARKit solve are ported to numpy/scipy from the SDK's MIT source. The SDK itself (C++, CUDA 12.8 + TensorRT) does not build on macOS | Weights: **NVIDIA Open Model License** (commercial use allowed, derivatives allowed; notice "Licensed by NVIDIA Corporation under the NVIDIA Open Model License" when distributing the model; rights end if its guardrails are bypassed; export laws). SDK: MIT. Training framework: Apache-2.0 |
| **Visemes from phonemes** (`visemes.py`) | wav2vec2 XLSR-53 fine-tuned to espeak IPA phonemes (CTC: each phoneme with its time, any CommonVoice language, no text needed) → 15 visemes, each a mix of ARKit weights, blended by Cohen–Massaro dominance coarticulation; lips (p b m, f v) close firmly, vowels shade their neighbours; shapes lead the sound by 40 ms; blinks, head motion and glances added | Yes (PyTorch on MPS) | `facebook/wav2vec2-xlsr-53-espeak-cv-ft`: **Apache-2.0**. The mapping and coarticulation are ours |
| **LAM-A2E** (`lam_a2e.py`, Alibaba 3DAIGC) | wav2vec2-base encoder + identity-conditioned decoder → 52 ARKit weights at 30 fps (ARKit adapted to FLAME's topology by hand), with its own smoothing, symmetry and blinks | Yes: built directly on MPS (their inference hard-codes `.cuda()`); weights loaded tensors-only | Code and weights **Apache-2.0** (repo LICENSE, model card) |

Searched and not used: EmoTalk (52 ARKit, but CC BY-NC and CUDA-trained 3D-ETF; LAM-A2E covers the same ground under
Apache-2.0), UniTalker and FaceFormer (vertex outputs for FLAME/BIWI meshes, not ARKit, so they'd need our own solve),
NeuroSync (gated, its own non-standard licence).

## Video lip-sync

| Model | Used | Licence |
| --- | --- | --- |
| **LatentSync 1.6** (ByteDance), 512 px latent diffusion with whisper-tiny audio features | Yes: `latentsync_run.py` keeps their pipeline and changes only what assumes CUDA: insightface's detector on the CPU provider, the pipeline on MPS, a stub for `decord` (no macOS arm64 wheel; inference reads with OpenCV), the VAE from a local folder | Code Apache-2.0; weights **CreativeML OpenRAIL++** (use restrictions; keep the licence with the weights; outputs ours, responsibility ours) |
| insightface buffalo_l (SCRFD + 2d106 landmarks) | Face detection for LatentSync and the mouth measurement | Code MIT; models **non-commercial research only** (allowed under the owner's rule) |
| sd-vae-ft-mse | LatentSync's VAE | MIT |
| MuseTalk 1.5 | Already on mux for Bloom's realtime face (`docs/face.md`, MIT); 256 px, so LatentSync's 512 px was tried for finished clips | MIT |

## How lip-sync is measured

The voice's amplitude envelope (RMS of 300–4000 Hz per video frame) against the mouth's opening per frame, by Pearson
correlation at lags of ±300 ms, refined between frames (`face_tracks_lib.lag`). Tracks: opening = jawOpen + a little
of the lips parting. Videos (`video_mouth.py`): height of the 20 mouth landmarks over the distance between the eyes.
A real mouth leads its sound by 0–2 frames, so about −30..0 ms is natural; positive is late.

## Where it stands (2026-12-27)

**Installed on the Mac** (`./deploy/lipsync.sh --setup`, job 20261227-265841, succeeded): the venv (torch 2.16 with
MPS, onnxruntime 1.32, insightface 2.2, diffusers 0.32.2, transformers 4.48.0); on the drive Audio2Face-3D v3.0 (708 MB,
`network.onnx` SHA-256 checked), wav2vec2 XLSR-53 espeak (1.2 GB), LAM-A2E weights and code (02a703c), LatentSync's code
(a229c39), insightface buffalo_l; the model-free checks pass. Elin's line and the face clip are in
`~/.mux/lipsync/inbox` (sha256 checked).

**Not run yet:** `--run` (the tracks, the three Performer takes, the clip pass). Starting the job was blocked by the
agent's permission system, so nothing has been rendered on the Mac.

**LatentSync 1.6 is not downloaded:** the drive has 2 GB free, and its UNet is 5 GB. `--setup-ls` fetches it once the
drive has 8 GB free. Until then `--run` runs the clip pass with **MuseTalk 1.5 on MLX** (Bloom's face, already on the
Mac's internal disk), frame by frame over the moving clip (`server/lipsync/musetalk_video.py`).

**Measured off the Mac** (Linux, 4 CPU cores, onnxruntime CPU): Audio2Face-3D v3.0 on Elin's 5.6 s line: 13 one-second
windows at 4.4 s each, the ARKit solve 19 s for 336 frames (60 fps), 93 s in all, peak RSS about 1.6 GB. Strongest
weights: jawOpen 0.42, mouthPucker 0.67, mouthFunnel 0.59, mouthClose 0.79 (capped at jawOpen in the take, or MakeHuman's
lips pass through each other). Mouth vs voice: **−8 ms** (the mouth 8 ms ahead of the sound, inside the natural
−30..0 ms), r = 0.40. The take it makes validates against the Performer's schema (172 frames, 39 tracks, 2,447 keys).

## What remains

1. `./deploy/lipsync.sh --run` with env `ACT_BODY_SHAPE` (Elin's macros and targets) and `KEEP_INPUTS=1`: the three
   engines' tracks with time, peak memory and lag; three 5.7 s head-and-shoulders takes of Elin with the line muxed in;
   the clip pass; a sheet.
2. With 8 GB free on the drive: `--setup-ls`, then `--run` with `ONLY_LS=1` for LatentSync 1.6.
