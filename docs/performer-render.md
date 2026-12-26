# Performer renders on mux (2026-12-26)

Thread's Character and performance (proposal approved by the owner, *"Go"*; phase 0 in `docs/video-hq-25.md`, section
*Performance transfer with Layout-To-Render*) poses a grey Performer with control points and keys them on a timeline.
This route renders such a take as a real Blender clip: MPFB's MakeHuman human with the faceunits01 pack's 52 ARKit face
units, every frame keyed from Thread's tracks, the head turned and the eyes aimed, Eevee in the clay look the owner
liked on 2026-12-26. The clip is the layout clip for `video-hq-25`'s Layout-To-Render (Act it), and something to watch
on its own. Nothing is generated here.

- Served by the scene server (`server/scene/scene_server.py`, launchd `com.mux.scene-render`, 127.0.0.1:8319) next to
  scene renders, on the same route and kind `scene-render` and model `blender` (Railway: `mac-studio/blender`).
- One Blender process per take: `Blender -b -noaudio --python server/rig/render_performance.py -- job.json`, **without**
  `--factory-startup`, because MPFB is a user extension and its packs live in its user data. Then ffmpeg makes the mp4.
- The take's checks, the sampler, gaze, the head's turn and the gain are in `server/rig/performance_lib.py` (standard
  library only; tested without Blender by `server/rig/test_performance_lib.py`).

## Why the scene server and not a server of its own

- **One Blender at a time on the Mac.** A scene render (Cycles on Metal, up to ~13 GB) and a take (Eevee on the GPU)
  would fight for the same GPU and memory; one queue with one worker keeps them in turn, with one memory gate.
- **The same safety, not a copy of it**: the queue, the memory gate (`MUX_PERF_NEED_GB`, default 6, for a take; 429 busy
  in words), the footprint watch and cap (`MUX_SCENE_MAX_GB`), stall (`MUX_SCENE_STALL_S`) and timeout, cancel
  (SIGTERM, then SIGKILL, on the process group), expiry after `MUX_SCENE_KEEP_S` (1 hour, then 404), no logging of
  content. The Blender runner is one function (`blender()`) for both kinds.
- **No new route, model, agent or tenant grant.** The gateway's scene-render code (`server/src/router/scene.ts`) sends
  `/v1/scenes/performances` the same way as `/v1/scenes/renders`, through the Railway gateway to the Mac node and on to
  the scene server, each with its own id; `thread` already has `scene-render`. A job is either kind: a render's id is
  `scene_…`, a take's `perf_…`, and neither answers on the other's path.

## The contract (Thread builds against it)

```
POST /v1/scenes/performances      (model "scene-render", optional: the route is the default)
{ take: {
    fps: 24,                       // whole number, 12–30 (default 24)
    seconds: 5,                    // 1–10
    tracks: {                      // any of these controls, each a list of keys in time order
      <ARKit name>: [[t, w, ease?], ...],   // the 52 names in server/rig/arkit52.txt, w 0..1
      "head.yaw" | "head.pitch" | "head.roll": [[t, degrees, ease?], ...],   // −45..45
      "gaze.x" | "gaze.y": [[t, v, ease?], ...]                             // −1..1
    } },
  size: "768x1344",                // default; width and height multiples of 64, 256–2048
  framing: "head-and-shoulders",   // default (the render the owner liked) | "face" (closer)
  quality: "final" }               // default (Eevee 64 samples) | "draft" (16)
→ 202 { id: "perf_…", object: "scene.performance", status: "queued", model: "scene-render" }
GET  /v1/scenes/performances/{id}        → { id, object, status, progress 0..1, error?, stats?: { seconds, blender_seconds,
                                             encode_seconds, peak_gb, frames, fps, size, framing, quality, bytes } }
GET  /v1/scenes/performances/{id}/video  → video/mp4 (H.264, yuv420p, crf 18, faststart); 409 until it has succeeded
POST /v1/scenes/performances/{id}/cancel → { id, status }
```

- **400s name the field**: `take is required`, `take.seconds must be from 1 to 10`, `take.fps must be a whole number
  from 12 to 30`, `take.tracks.smile is not a control: …`, `take.tracks.jawOpen[2] value must be from 0 to 1 (got 1.2)`,
  `take.tracks.head.yaw[0] value must be degrees from -45 to 45`, `… time must be from 0 to the take's seconds`, `… time
  must come after the key before it`, `… ease must be one of linear, easeIn, easeOut, easeInOut, hold`, `size: the
  width must be a multiple of 64 from 256 to 2048`, `framing must be one of …`, `quality must be one of …`. At most 600
  keys a track and 20 000 in all; the body at most 8 MB (413).
- **Sampling** (`performance_lib.sample`): every frame i is at i / fps seconds and every control the take moves is keyed
  on every Blender frame (from 1). Before a track's first key it holds the first value, after its last the last. The
  ease on a key shapes the way **from that key to the next**: `linear`; `easeIn` u²; `easeOut` u(2−u); `easeInOut`
  2u² then 1−2(1−u)²; `hold` keeps the value until the next key. A key without an ease is linear.
- **Directions**, as the camera sees the Performer (which faces the camera): `head.yaw` + turns the face to the
  character's left (the picture's right); `head.pitch` + lifts the chin; `head.roll` + tilts the top of the head to the
  character's left (the picture's right). `gaze.x` + turns both eyes to the character's left (eyeLookOutLeft and
  eyeLookInRight), − to its right (eyeLookInLeft, eyeLookOutRight); `gaze.y` + up (eyeLookUp*), − down (eyeLookDown*).
  An eyeLook* track of its own is kept where it is higher than the gaze's. Thread maps its gizmo and look-at target to
  these.
- **The gain** (`performance_lib.shape_value`, the one place): MakeHuman's face units are gentler than a phone's ARKit,
  so a weight w becomes the shape key's value **min(2, 1.6·w)**, and **tongueOut min(3, 3·w)** (at 1 it stays in the
  mouth). **Thread's browser Performer must use the same mapping** on the GLB's morph targets (`face-rig.sh --export`
  is the same head), or its preview and this clip disagree.
- **Head turns**: a two-bone armature of our own (`mux_body` still, `mux_head` about a pivot in the neck 16.5 % of the
  body's height under the top of the head), with the neck's vertices weighted smoothly between them by height (none
  below 19 %, all above 14 %), on the body and every proxy (eyes, teeth, tongue, brows, lashes), keyed every frame:
  R = Rz(yaw) · Rx(−pitch) · Ry(roll). Chosen over MPFB's default rig (a ~160-bone MakeHuman skeleton whose weights
  would also have to be bound to each proxy) because it is a few dozen lines, needs no rigging step, keeps the shoulders
  still and leaves the face units alone (shape keys come before the armature). It does not bend the spine; a full-body
  Performer will need MPFB's rig.
- Nothing of a take is logged: not its tracks, not its values. The keys live in the job's `job.json`, deleted when
  Blender ends; the frames are deleted once the mp4 is made; the mp4 is kept 1 hour.

## Measured on the Mac

The test take (`server/rig/try_performance.py`'s default: 5 s at 24 fps, 768×1344, head and shoulders, final; a snarl,
the tongue out, a blink, a look and a 25° head turn to the left, a nod) through this Mac's mux, by
`./deploy/performer-render.sh`:

| | |
|---|---|
| Time (Blender + ffmpeg) | *to be filled from the first `performer-render.sh` run* |
| Peak memory (Blender's footprint) | *to be filled* |
| Clip | 120 frames, 768×1344 |

Phase 0's `face-rig.sh --render` (the same human and look, 120 frames at 768×1344, no head) took about 2 minutes.

## Licences

| What | Licence | How it is used |
|---|---|---|
| [Blender](https://www.blender.org) 5.3 | GPL-2.0-or-later | a tool, run headless; its output is ours |
| [MPFB 2](https://static.makehumancommunity.org/mpfb.html) (MakeHuman for Blender, extensions.blender.org) | GPL-3.0 (code) | a tool inside Blender; its code is not shipped |
| [MakeHuman system assets](https://files.makehumancommunity.org/asset_packs/makehuman_system_assets/) (base mesh, eyes, brows, lashes, teeth, tongue) | CC0 1.0 | the Performer's body and parts |
| [faceunits01](https://files.makehumancommunity.org/functional/faceunits01.zip), by Mika Suominen | CC0 1.0 | the 52 ARKit face units |
| ffmpeg (Homebrew) with libx264 | GPL | a tool; the encoded clip is ours |

CC0 asks nothing; Mika Suominen is credited here anyway. Installed by `deploy/face-rig.sh --render` (MPFB from
extensions.blender.org, the packs downloaded to the external drive and unzipped into MPFB's user data).

## Deploy

```
./deploy/performer-render.sh             # checks, mux build + restart, scene server reload, the 5 s test take (time, peak GB, a small copy as base64)
./deploy/performer-render.sh --railway   # the same, then Railway mux from origin/main
```

Needs `./deploy/face-rig.sh --render` to have run once (MPFB and the packs; done on 2026-12-26) and
`./deploy/scene-render.sh` (the agent, the model and the route; done on 2026-12-16).
