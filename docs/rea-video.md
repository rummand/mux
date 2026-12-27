# rea-video: learning camera work from reference videos

The owner, 2026-12-27: *"Install rea-video and break down three haul videos."* The point is to learn real camera work
(shot sizes, camera height, composition, moves, light, grade, pacing, cuts) from real videos and turn it into shot
briefs that a Blender camera can be built from (first: Elin's try-on haul in Thread's pavilion).

rea-video (`JuneYaooo/rea-video`) breaks a video down shot by shot. Deterministic tools measure what can be measured
(cuts, camera motion, OCR text tracks, beats, framing, light from pixels); a vision model, if one is set, adds what
has to be seen (shot intent, performance, where the light comes from). It writes a `VIDEO.md` package (the
`videomd` format) beside a `breakdown.json` and an HTML report.

## Install and pin

`deploy/rea-video.sh --setup` on the Mac:

| | |
|-|-|
| Source | `https://github.com/JuneYaooo/rea-video` at **497b363cda6e92234b2091bad30cea6330e32078** (2026-12-26), in `~/.mux/rea-video/src`; the script refuses a checkout that is not at the pin or has local changes |
| venv | `~/.mux/rea-video/venv` (Python 3.12), `pip install -e ".[ocr]"`, then `opencv-python` removed and `opencv-python-headless` put back (rapidocr pulls the GUI build into the same `cv2/`; the project's own fix). Installed: opencv 4.14.0, onnxruntime 1.32.0, numpy 2.5.5, videomd 1.2.0, rapidocr-onnxruntime |
| Models and caches | on the drive: `REA_VIDEO_MODELS=/Volumes/PortableSSD/mux-cold/rea-video/models`, `REA_VLM_CACHE_DIR`, pip's cache, `XDG_CACHE_HOME` under `mux-cold/rea-video`; memory and prefs in `~/.mux/rea-video/home` (`REA_VIDEO_HOME`) |
| Work | `mux-cold/rea-video/work/<n>` (mode 700). Source videos are deleted as soon as the breakdown ends; `--clean` deletes the rest |
| Self-test | a decompose of a synthetic 8 s ffmpeg clip with no vision model, and `videomd --check` on its package |

Not installed: the `[asr]` extra (SenseVoice speech recognition and speaker split; a haul's words are not needed for
camera work, and leaving it out keeps what people say out of the breakdown).

## What it can reach on the network (read at the pin)

Read in the source (`grep` for urllib, requests, http, socket, sentry, posthog, pypi, update): **no telemetry, no
analytics, no update check.** What does go out:

| Where | When | What the script does |
|---|---|---|
| Model downloads, each checked by SHA-256 before use (`util.fetch`): UVR MDX-Net Inst HQ 3 (`github.com/TRvlvr/model_repo` releases), BandIt v2 (`github.com/xuankhanh/MediaDownloader` releases, a third party's mirror of the authors' weights) | first decompose | fetched once in `--setup`, to the drive |
| YuNet face detector (`opencv/opencv_zoo` at a pinned commit), MediaPipe face landmarker (`storage.googleapis.com`), RapidOCR language models (`modelscope.cn`, only for `--ocr-lang en/ja/ko`), Depth-Anything (Hugging Face, only `drive --depth`), sherpa-onnx speech models (only with `[asr]`) | only when that step runs | default OCR (models in the wheel); no `--ocr-lang`, no `drive`, no `[asr]` |
| Gemini (`generativelanguage.googleapis.com`) | only with `GEMINI_API_KEY`/`GOOGLE_API_KEY` | both unset before every run |
| Any OpenAI-style endpoint (`REA_VLM_BASE_URL`) | only with `--vlm` and the three `REA_VLM_*` set | this Mac's own mux (`http://127.0.0.1:7070/v1`, model `vision`) |
| The model probe: a 4-second test clip sent to the VLM on first use | first `--vlm` call per model | off: `REA_VLM_PROBE=0` |
| Agent CLIs as readers (`claude`, `codex`, `agy`, which use their own sign-ins and vendors) | only with `REA_VLM_READER` / `REA_VLM_VIDEO_READER` / `REA_VLM_WHOLE_READER` | all three unset |
| capsule-cinema (paid remake generation) | only `remake-run`, `assemble`, `capsule-draft` | never called; `CAPSULE_CINEMA_ROOT` unset |
| `pdf` | local Chrome | not used |

The HTML report loads nothing from outside (no fonts, scripts or CDNs).

## Licences

| | Licence | Terms we keep |
|-|-|-|
| rea-video | Apache-2.0 (`LICENSE`, `NOTICE`: "Copyright 2026 JuneYaooo") | keep the notice with any copy we pass on |
| videomd 1.2.0 | Apache-2.0 | — |
| UVR MDX-Net Inst HQ 3 (vocals/music split) | from the UVR project's public model repo; the weights carry no separate licence file there (UVR itself is MIT) | credit the UVR project |
| **BandIt v2** multilingual (dialogue/music/effects split; Watcharasupat, Wu, Orife, arXiv 2407.07275) | **CC BY-SA 4.0** (weights) | credit the authors and the paper; anything derived from the weights that we publish stays CC BY-SA 4.0. Its output here is only an effects track used to time sound cues, never published |
| RapidOCR / PP-OCR models (in the wheel) | Apache-2.0 | — |
| YuNet (OpenCV zoo) | MIT | — |
| qwen3.6-35b-a3b (route `vision`, mux's) | Apache-2.0 (catalog `license: apache-2.0`; unsloth GGUF Q4_K_M with its F16 vision projector) | — |

## Commands

```sh
./deploy/rea-video.sh --setup          # install, fetch the separation models, self-test
./deploy/rea-video.sh --pick           # three try-on hauls (2–10 min) from YouTube search; private file, durations only
./deploy/rea-video.sh --run N          # download pick N (≤ 720p) to the drive, decompose, delete the video,
                                       # print the package as PKG-BEGIN/END (tar.gz, base64: VIDEO.md, video/, breakdown.json)
./deploy/rea-video.sh --run N --no-vlm # tools only
./deploy/rea-video.sh --frames N       # a downsized contact sheet (first frame of each shot, 320 px) and the storyboard
./deploy/rea-video.sh --batch N…       # --run then --frames for each; prefer one video per job on the shared Mac
./deploy/rea-video.sh --clean          # delete every work folder, frame and the picks file
```

`--run` with vision: a one-day key is made on tenant `lan` (only if `lan` is active, may use route `vision` and has
`log_bodies` off, so no picture is kept in mux's logs), passed in the environment only, and revoked when the run ends.
Frames only (`REA_VLM_MEDIA=frames`): llama-server takes pictures, not clips. Two workers, at most 40 vision calls.

Inside the run (rea-video's own words in `docs/en/cli.md`):

```sh
rea-video decompose v.mp4 -o out --lang en --no-moments --workers 2 --max-vlm-shots 40 --vlm   # or --no-vlm
rea-video summary out/breakdown.json
```

The other route, with no vision model: `rea-video survey` / `review` write image tasks (`review_tasks.json`) for an
agent that can see, which answers in `review_answers.json`; `rea-video apply-review out --by <name>` merges them.

## Method for a shot brief

1. Pick references by style, not by person. Only durations are printed; the picks file is private (mode 600) and
   deleted by `--clean`.
2. `--run N` for each; read `VIDEO.md` and `video/*.md` (shot list with size, camera height, motion, light, colour,
   cuts and pacing).
3. `--frames N` to check by eye what the measurements say (light direction, shot size, eye line), then delete.
4. What rea-video does **not** give: focal length and 3D camera positions. Estimate them:
   - **focal length** from shot size and the perspective: the subject's height share of the frame against how much
     of the room shows behind her and how fast the background grows when she moves toward the lens (phone main camera
     ≈ 24–26 mm full-frame equivalent; a face that fills the frame with no nose distortion is ≥ 50 mm or cropped);
   - **distance** from the subject's height share: a person of height H framed at share s on focal length f is at
     d ≈ f · H / (v · s), where v is the sensor's vertical size: a Blender camera with a 36 mm sensor width (fit
     horizontal) renders 16:9 with v = 20.25 mm and 1344 × 768 with v = 20.57 mm (a phone's "26 mm" is a 36 × 24 mm
     equivalent, v = 24 mm for 3:2). Example: H 1.72 m, s 0.67, 35 mm at 1344 × 768 → 4.4 m;
   - **height** from where the horizon falls and how verticals converge (level verticals = lens near the subject's
     mid-height; floor showing a lot = above eye line).
5. Write the brief; delete frames and work (`--clean`).

## Lanes

`--setup` runs in the gpu lane (it installs). Every other mode is light: CPU work in its own venv plus calls to the
vision model that is already loaded. Nothing is built, loaded or restarted. A run holds the light lane for 25–70
minutes, so queue **one video per job** (`--run N`, then `--frames N`) so that other light work can get in between.

## First use (2026-12-27): three try-on hauls for Elin's shot brief

- **Downloads:** YouTube refused the audio stream for two of the three (HTTP 403). `--run` falls back to the video
  alone, which loses the beats and sound analysis for those. yt-dlp's reason is printed with the id and addresses cut
  out.
- **Time:** about 25 minutes for a 9-minute video when the vision model is free, and 70 minutes when it is busy with
  other tenants. Its calls then time out at `REA_VLM_TIMEOUT=300`: one video got 4 of 11 shots read, and the
  whole-video pass failed on two of the three. rea-video carries on with the tools' readings.
- **What was useful:** `video/look.md` (framing, camera, light, grade, cuts per minute) and the per-shot
  `aspects.framing.measured` in `breakdown.json` (face height share, face centre, headroom), `aspects.lighting`
  (key side, ratio, warmth, background blur) and `aspects.camera` (support, motion, shake). The contact sheet from
  `--frames` settled what the numbers could not: whether a shot is standing or sitting, the lens feel, and a vertical
  video placed in a 16:9 frame.
- **What misled:** the live-action-versus-AI verdict (YouTube's compression hides sensor noise, so real footage
  reads as "AI 96 %"). Ignore it for camera work. The cut detector also misses jump cuts within one set-up.
- The brief itself stays with Thread's work, not here. Its method (estimating focal length and distance from
  framing) is under "Method for a shot brief" above.
