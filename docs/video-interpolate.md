# video-interpolate — RIFE 4.25 frame interpolation (MLX)

Route `video-interpolate` → model `rife-4.25`, opt-in (`+video-interpolate`), no fallback. A must-have from
`docs/research/2026-12-25-loras-encoders.html` (owner, 2026-12-25: *"Yes add the must-haves to the queue"*). It turns
a 16 fps Wan clip or a 24 fps LTX/H3 clip into 48 or 60 fps. Installed by `./deploy/must-haves.sh [--railway]`.

## API

    POST /v1/videos/interpolate
    {model: "video-interpolate", video_b64 | video_url | source_video_id, fps? | factor?, scale?, label?}

- The clip: `video_b64` (mp4/mov), or `video_url` (public web only), or `source_video_id` (the tenant's own mux video,
  for example a Wan clip, by its id, as for `video-upscale`). Up to 361 frames, 64 to 3840 px a side.
- `fps` from 24 to 120, or `factor` 2, 2.5, 3 or 4 (default: 2x the clip's own). The result is at most 4x the clip's own
  rate and at most 1,200 frames (300 above 2048 px on the long side).
- `scale`: RIFE's flow scale, 1.0 (0.5 above 2048 px; 0.25 is offered for 4K).
- `label`: as on every video route, except that `false` is refused. The clip is a new encode of AI video, so the AI
  label is burned into every frame again, and the mp4 carries the label metadata.
- 202 with an id, then `GET /v1/videos/{id}` (stats: fps, input fps, frames, seconds), `/content`, `/cancel`.
- The clip's sound is copied over unchanged.

Every output frame sits at time k/fps. It is the source frame when one falls there, else RIFE's frame between the two
around it at that fraction. So 24 → 60 fps (2.5x) is as even as 24 → 48 (`rife_worker.plan`).

## How it runs

- `server/video/interpolate_server.py` on 127.0.0.1:8342 (launchd `com.mux.video-interpolate`). It uses video_server's
  job API, queue, Mac-wide video GPU lock and label.
- Each job runs `server/video/rife_worker.py` as a child in `~/.mux/video-interpolate-venv`. The model loads per job,
  a cancel kills the child, and a crash fails one job.
- Code: xocialize/rife-mlx @764b89be (v0.1.0) from GitHub; it is not on PyPI.
- Weights: mlx-community/RIFE-4.25 @6b650eaa, `model.safetensors` (23 MB, SHA-256 40bd5bdc…) and `config.json`, in
  `~/.mux/models/rife-4.25`. They are downloaded to the external drive and come in on first use.
- Tests: `python3 server/video/test_interpolate_server.py` (a stand-in worker) and
  `server/test/video-interpolate.test.ts` (the gateway).

## Licence

MIT for all three: hzwer's Practical-RIFE 4.25 (the model), xocialize/rife-mlx (the MLX port) and mlx-community/RIFE-4.25
(the converted weights). Credit: Huang et al., "Real-Time Intermediate Flow Estimation for Video Frame Interpolation"
(ECCV 2022).

## Not measured

Time and memory on the Mac. RIFE is small (23 MB), and upstream says it takes seconds for a short clip; at 4K each frame
is held for the label (~25 MB a frame), hence the 300-frame cap there.
