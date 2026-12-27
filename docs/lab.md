# Thread Lab on mux: PolyLayout and PersonaLive (2026-12-27)

The owner, 2026-12-27, about StageFlow, PersonaLive and PolyLayout: *"Put them into thread and make an area called
thread experiments or thread lab or something where we can test these things out on the infinity canvas … Could be
there's running services in the background, but it's something that we have live in the interface. So figure out how
we build them and do it."* This file is **the contract Thread's Lab is built against**. Two of the three run here on
the Mac Studio (StageFlow is Thread's own):

| Route (mux) | What | Model(s) on the Mac | Server |
|---|---|---|---|
| `lab-polylayout` | 3–30 photos of one home → its rooms as Manhattan polygons in metres, and where each photo was taken | MapAnything (Apache build) for the cameras and the metric scale, then PolyLayout (ECCV 2026) for the rooms | `server/lab/polylayout_server.py`, 127.0.0.1:**8336**, launchd `com.mux.lab-polylayout` |
| `lab-portrait` | one portrait + a driving face (a video, or a Performer take of ARKit tracks) → a talking-head clip, the AI label burned in | PersonaLive (CVPR 2026) on PyTorch MPS | `server/lab/portrait_server.py`, 127.0.0.1:**8337**, launchd `com.mux.lab-portrait` |

Licences, measurements and flaws: `docs/polylayout.md`, `docs/personalive.md`. Both routes are **opt-in**: a tenant
reaches them only when its `allowed` list names them (`+lab-polylayout`, `+lab-portrait`), as `image-adult` is.

Every path below is on mux (`$MUX_BASE_URL`, `Authorization: Bearer $MUX_API_KEY`). A tenant sees only its own jobs.
Errors are mux's usual `{ error: { type, message } }`; the message names the field.

## What is there now: `GET /v1/lab`

```
GET /v1/lab
→ 200 { object: "lab",
        polylayout: { available: bool, why?: "words", model: "lab-polylayout", photos: [3, 30] },
        portrait:   { available: bool, why?: "words", model: "lab-portrait", max_seconds: 10, sizes: ["512x512"],
                      fps: [12, 30],
                      live: { available: bool, why: "words", measured_fps?: number, latency_ms?: number } } }
```

Thread reads it to decide what the Lab shows: a block whose `available` is false shows `why` (the Mac away, the model
not installed, the tenant not allowed). **`portrait.live.available` is false today** (see *Live* below); Thread shows
the live webcam mode only when it is true, and never has to change shape when it turns true.

## PolyLayout: rooms from photos

```
POST /v1/lab/polylayout          (body ≤ 400 MB; model "lab-polylayout", optional: the route is the default)
{ images_b64: [ "<jpeg|png base64>", ... ],    // 3–30 perspective photos of one home (not fisheye, not panoramas),
                                               //   each ≤ 16 MB and ≤ 8192 px a side; order does not matter
  rooms?: [[0, 1, 2], [3, 4, 5, 6], ...],      // optional: which photos show which room (each photo in at most one room;
                                               //   a room needs ≥ 2 photos). Left out: the server groups them itself
  intrinsics?: [ {fx, fy, cx, cy} | null, ...],// optional, per photo, in that photo's pixels (else EXIF, else estimated)
  known?: { ceiling_m?: number,                // optional scale help: the floor-to-ceiling height (1.8–6 m), or
            measurement?: { photo, p1: [x, y], p2: [x, y], metres } }   // one known length between two pixels
}
→ 202 { id: "layout_…", object: "lab.polylayout", status: "queued", model: "lab-polylayout" }

GET /v1/lab/polylayout/{id}
→ 200 { id, object, status: "queued" | "running" | "succeeded" | "failed" | "cancelled",
        progress: 0..1, stage?: "poses" | "layout", error?: { type, message },
        result?: {                                // once succeeded
          units: "m",
          frame: "y up; the floor of the first room at y = floor_y; x and z horizontal; a camera with no turn looks down -z",
          rooms: [ { id: "room_0",
                     polygon: [[x, z], ...],      // the floor outline, counter-clockwise seen from above, metres, no repeat of the first point
                     floor_y, ceiling_y,          // metres
                     height_m, area_m2,
                     bbox: { width_m, depth_m },  // along the room's own Manhattan axes
                     photos: [0, 1, 2],           // the photos that saw it
                     doors: [], windows: [] } ],  // always present; empty: PolyLayout does not find openings (yet)
          cameras: [ { photo: 0,
                       pose: { pos: [x, y, z], quat: [x, y, z, w] },   // Sets' convention (the scene-render contract)
                       focalMm, sensorMm: [w, h], // a 36 mm-wide equivalent, so Sets can place the camera as is
                       fx, fy, cx, cy, width, height } ],              // the photo's own pinhole, in its pixels
          scale_note: "words: where the metres come from and how far to trust them",
          confidence: 0..1,                       // the server's own score: pose agreement × layout fit (see docs/polylayout.md)
          stats: { seconds, poses_s, layout_s, peak_gb, pose_model, layout_model, photos } } }

GET  /v1/lab/polylayout/{id}/preview?photo=N  → image/png: photo N with the rooms' edges drawn over it (409 until done)
POST /v1/lab/polylayout/{id}/cancel           → { id, status }
```

- Thread's set frame and the result's frame are the same (metres, y up, Sets' camera convention), so the rooms can be
  extruded and the cameras dropped into a set without conversion. The origin is near the first photo's camera, on
  the floor.
- **Scale.** MapAnything gives metric cameras (no extra input needed); `known.ceiling_m` or `known.measurement`, when
  given, rescale everything to it. `scale_note` says which was used.
- Results are kept one hour, then 404. Photos are never logged and are deleted when the job ends.

## PersonaLive: a portrait animated by a driving face

```
POST /v1/lab/portrait            (body ≤ 120 MB; model "lab-portrait", optional)
{ portrait_b64: "<jpeg|png base64>",           // one face, an adult; head and shoulders works best; cropped to a square around the face
  subject: "fictional" | { consent_id: "…" },  // REQUIRED. "fictional": an invented person (Thread's own characters,
                                               //   a generated face). A real person only with the consent record's id
                                               //   (1–128 chars, Thread's), which mux logs with the job (see Consent)
  driving: { video_b64: "<mp4|mov|webm base64>" }          // a face video (≤ 60 MB, ≤ 30 s; the first `seconds` are used)
         | { take: { fps, seconds, tracks } },             // or ARKit tracks: rendered first as the grey Performer's face
                                                           //   (the scene server, framing "face"), then used as the driving video
  seconds?: 1..10,                              // default: the driving clip's length, at most 10
  fps?: 12..30,                                 // default 16 (PersonaLive's own); the driving clip is resampled to it
  size?: "512x512",                             // the only size (PersonaLive's)
  seed?: integer,
  label?: { text?, position?, metadata? }       // the AI label is ALWAYS burned into every frame (default "AI-generated",
                                                //   bottom-right) and written in the mp4's metadata; label: false is refused (400)
}
→ 202 { id: "portrait_…", object: "lab.portrait", status: "queued", model: "lab-portrait" }

GET /v1/lab/portrait/{id}
→ 200 { id, object, status, progress: 0..1,
        stage?: "checks" | "driving" | "animating" | "encoding",
        error?: { type, message },
        label_burned: bool,                     // true once every frame carries the label
        stats?: { seconds, frames, fps, size, gen_fps, first_frame_s, peak_gb,
                  age_check: { verdict: "adult", estimate_years, by } } }

GET  /v1/lab/portrait/{id}/video   → video/mp4 (H.264, yuv420p, faststart), label in every frame; 409 until succeeded
POST /v1/lab/portrait/{id}/cancel  → { id, status }
```

Refusals, all before any GPU work, each with its own `type`:

| Status | type | When |
|---|---|---|
| 400 | `invalid_request` | a field is wrong (named), or `label: false` |
| 403 | `consent_required` | `subject` missing, or neither `"fictional"` nor `{consent_id}` |
| 422 | `no_face` | no face, or more than one, in the portrait (or no face in the driving clip's first second) |
| 422 | `age_check` | the portrait's person may be under 18: refused when the estimate is under 18 **or the check is unsure** |
| 503 | `all_models_failed` | the Mac is away, busy (one video job at a time on the Mac) or short of memory, in words |

### Consent and age

- **Consent.** `subject` is required on every portrait job. mux cannot see whether a face is a real person, so
  `"fictional"` is the caller's statement and is logged as such; a real person needs `{consent_id}`. Each job's
  consent use is written to mux's database (`lab_consent`: time, tenant, job id, `fictional` or the consent id, and the
  SHA-256 of the portrait — never the picture). Read it with `GET /api/admin/lab/consent` (admin). Thread keeps the
  consent records themselves and must only send a `consent_id` it holds for that person.
- **Age.** Before anything is animated the portrait goes through two checks on the Mac: exactly one face (MediaPipe's
  face detector), and an age estimate by the Mac's own vision model (mux's `vision` route, local). The job is refused
  (422 `age_check`) when the estimate is under 18, or the model is unsure, or it cannot be asked. Never clamped,
  never skipped; a `fictional` subject is checked too.
- **The AI label** is burned into every frame, from Thread's own mark (the same code as the video servers), and the
  words go into the mp4's metadata. It cannot be turned off.

### Live (webcam driving): not available

The contract keeps a place for it so Thread never changes shape: `GET /v1/lab` → `portrait.live`. It is
`available: false` with the reason and the measured speed (`measured_fps`, `latency_ms`) because **the Mac does not
reach the 10 frames a second the owner set as the bar** (measured numbers: `docs/personalive.md`). If it ever does,
the stream is a WebSocket at `/v1/lab/portrait/live` (first text message `{type: "start", portrait_b64, subject,
label?}`; then binary 512×512 JPEG frames in and labelled JPEG frames out; `{type: "stop"}`), and `live.available`
turns true. Until then the Lab offers "record, then animate": capture the webcam to a clip in the browser and send it
as `driving.video_b64`.

## How a job runs (both routes)

As the scene renders (`docs/scene-render.md`): the gateway (`server/src/router/lab.ts`) gives the caller an id of its
own and remembers, per tenant, which model and upstream id it stands for; on Railway the job goes to the Mac node that
has the model. One job at a time per server, a queue of 4; results kept one hour. The portrait server also takes the
Mac-wide video GPU lock (`~/.mux/run/video-gpu.lock`), so it never runs beside another video job.
