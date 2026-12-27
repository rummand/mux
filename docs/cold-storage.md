# Cold storage and waiting: the external drive, and what a tenant sees

Owner, 2026-12-23: *"Mux have now an external harddrive, use it for cold storage of models and we hotswap them in when
a tenant is requesting them. We need to expose something for the tenant app, so it can see the status of the swap;
also colliding tenants need to know that another tenant is currently using mux, so it needs to wait."*

Code: `server/src/storage.ts` (the folders and their moves), `server/src/activity.ts` (who is using what, why a request
waits), `server/src/api/status.ts` (what a tenant polls); `runtime/manager.ts` `acquire` calls both. Set up on the Mac
with `./deploy/cold-storage.sh`. Tests: `server/test/cold-storage.test.ts`.

## The drive

`/Volumes/PortableSSD`: 1 TB APFS, USB, connected 2026-12-23. Writes about 445 MB/s measured, so a 28 GB model moves
in about a minute. mux keeps its copies in `/Volumes/PortableSSD/mux-cold/<folder>`
(setting `coldStorageDir`); Spotlight is told not to index the drive. mux never writes there unless the drive is
mounted: an unmounted `/Volumes/PortableSSD` would be a folder on the internal disk, and mux checks the device.

## What moves

A model's weights are one or more folders directly under `~/.mux/models`. A folder moves whole, and comes back to the
same path, so nothing that reads it changes: not a llama-server's `-m`, not a launchd model server's plist.

- **Models mux runs itself** (llama.cpp, MLX): their folder is found from their `path`. Symlinked imports
  (`~/.mux/models/imported/*` pointing into `~/.nexus`) are not under the models folder and never move.
- **Launchd model servers** (images, video, video-hq, singularity, measure, ideogram, chroma, face, faces, whisper): only
  their plist knows their folders, so `deploy/cold-storage.sh` tells mux (`PUT /api/admin/storage/folders`). A
  folder two models share (`wan2.1-vace-1.3b-diffusers`: the VACE model and the camera model's text encoder) goes out
  only when neither is wanted, and comes in for either.
- **Never moved:** the shared caches (`hf`, `torch`, `imported`); models in `coldKeepInternal` (the deploy sets the
  ones used every day and the voice: Qwen3.6, bge-m3, Arch-Router, Qwen3.5-0.8B, Laya, klein 4B, Whisper, MuseTalk,
  MiniCPM-o); pinned models; a model loaded or with a request in flight.

## Downloads go to the drive

Owner, 2026-12-25: *"And we download to the external drive always"*. A deploy script downloads a model's folder into
the drive's cold folder of the same name (`h3_fetch` in `deploy/h3/lib.sh`), registers it, and mux knows it as external:
it comes in on the model's first request (or `h3_in` for a deploy's own test) and goes out again an hour after its last
use, which is then only a delete, as the drive keeps its checked copy.

## When

Every 5 minutes (`coldStorageAuto`), one folder at a time:

- a folder none of whose models was asked for in **1 hour** (`coldAfterH`; owner, 2026-12-25: *"All models that are
  not in use reside on the external drive"*; it was 7 days) goes out, least recently used first.
  A model added recently counts as used then;
- below **100 GB free** on the internal disk (`coldMinFreeGb`), folders idle **24 hours** (`coldPressureIdleH`) go too;
- a folder coming in that does not fit (above the 25 GB `diskReserveGb`) first pushes out folders that already have a
  checked copy on the drive (a delete only), least recently used first, none used in the last hour.

Going out: the folder is copied to the drive, every file's size and modification time checked against the original,
and only then deleted from the internal disk. The drive keeps its copy when a folder comes back, so the next time it
goes out is only a delete (after the same check). A request for a model whose folder is still being copied out stops
the copy; the folder never left.

Coming in: copied from the drive to `<folder>.partial-in`, checked the same way, renamed into place. Moves in go before
moves out, and a copy out under way stops for one.

## What a request sees

`acquire` brings a model's folders in before anything else:

- a move expected to take **20 s or less** (`coldWaitInlineS`) is waited for, and the request goes on;
- a longer one answers at once **503 `model_moving_in`** with `Retry-After` and, in the body, `error.wait`:

```json
{ "error": { "message": "ltx-2.3-22b is coming in from the external drive (35.9 GB, ~90 s left); ask again then, or follow /v1/models/video-hq/status",
  "type": "all_models_failed", "code": 503,
  "wait": { "reason": "moving_in", "model": "ltx-2.3-22b", "retry_after_s": 90, "progress": 0.12, "status_url": "/v1/models/video-hq/status" } } }
```

- the drive not connected: **503 `storage_offline`**, `wait.reason: "storage_offline"`;
- a move that stops moving forward (no byte, no phase) for **3 minutes** (`MUX_COLD_STALL_MS`) is given up in words
  (2026-12-27): every request for it answers **503 `storage_error`** with the reason ("… stopped coming in from the
  external drive: no progress for 3 min while copying (12.0 of 41.9 GB); the drive may have stopped answering"), the
  status says `storage.state: "stuck"` with `error` and `wait.reason: "storage_error"`, and the folder keeps the reason
  until a later move in succeeds. A request never waits "moving in, 0 %" for ever;
- on a route, the router moves on to its next model while one comes in, as for any model that cannot take the request
  now; `wait` is only there when none could;
- refused for want of memory or a slot (`memory_busy`, `memory_budget`, `queue_timeout`) while another tenant's
  requests run on the model: `wait.reason: "other_tenant"` with `others` (how many requests, never whose).

A video job that is accepted but sits **queued at 0 %** is not cold storage: the video servers run one job at a time
across the Mac (`~/.mux/run/video-gpu.lock`). Since 2026-12-27 such a job says whom it waits for in its status
(`waiting: "waiting for the Mac's video GPU, held by magi-2-preview's job video_… (pid …) for 41 min"`, from the holder's
`<lock>.holder` record) and fails as **`gpu_busy`** with the holder named after `MUX_VIDEO_LOCK_WAIT_S` (20 min).
`./deploy/cold-diagnose.sh [model …]` prints both sides on the Mac: the folders and moves, and who holds the lock.

`error.type` stays what it was (`all_models_failed` on a route) so a caller keyed on it keeps working; `error.wait` is
the new part. The Railway gateway keeps a node's `wait` and Retry-After in its own reply.

## What a tenant app polls

`GET /v1/models/{route or model}/status` (the same key; the name as the app asks for it):

```json
{ "object": "route.status", "id": "video-hq", "kind": "video", "ready": false, "serves_now": null,
  "wait": { "reason": "moving_in", "progress": 0.41, "retry_after_s": 53 },
  "models": [ { "id": "ltx-2.3-22b", "kind": "video", "ready": false,
    "storage": { "state": "moving_in", "bytes": 38540000000, "folders": 3, "progress": 0.41, "done_bytes": 15800000000, "eta_s": 53 },
    "runtime": { "state": "unloaded", "busy": false, "queued": 0, "inflight": 0 },
    "usage": { "yours": 0, "others": 0 },
    "wait": { "reason": "moving_in", "progress": 0.41, "retry_after_s": 53 } } ] }
```

- `storage.state`: `internal` (ready to load), `moving_in` (with `progress` 0–1, `done_bytes`, `eta_s`), `external`
  (on the drive; a request brings it in, `eta_s` how long that takes), `unavailable` (on the drive, which is not
  connected), `moving_out` (still usable: a request stops the move).
- `runtime.state`: `loaded`, `loading`, `unloaded` (it loads on the first request), or `remote` (a cloud API). A model
  server also says `busy` (it runs one job at a time) and `queued` (jobs waiting behind it); a llama-server its
  `slots` and `inflight`.
- `usage`: requests in flight now, the caller's own (`yours`) and everyone else's (`others`). Who the others are is
  never said.
- `ready`: it can take a request now without waiting on the drive, a load or another tenant; else `wait.reason` is one
  of `moving_in`, `external`, `storage_offline`, `loading`, `other_tenant`, with `retry_after_s`.
- A route is `ready` when one of its models is (`serves_now` names it): the router falls back to it.

`GET /v1/status[?kind=video]`: every route and model the key may use, each as above. On Railway, a Mac model's
status is asked of the Mac, and `usage.others` adds the Mac's other callers to Railway's other tenants.

An app waiting for a swap polls the `status_url` every few seconds (or after `retry_after_s`) and sends its request
when `ready` is true.

## The admin's view

- `GET /api/admin/storage`: the drive, the internal disk's free space, every known folder (state, size, last use,
  error), the moves under way, what the policy would send out next and why, and the requests in flight per model.
- `PUT /api/admin/storage/folders {model, paths}`: a launchd model server's folders.
- `POST /api/admin/storage/models/{id}/in|out`: move one now.
- `POST /api/admin/storage/tick`: one look now (the 5-minute loop's).

## Measured (2026-12-23, on the Mac)

- First run of `deploy/cold-storage.sh`: 30 folders known (267 GB); the internal disk had 44 GB free, so the plan sent
  out everything idle over 24 hours (~120 GB: Inkling, Qwen2.5-Omni, MapAnything, LTX-2.3 with its Gemma encoder,
  Qwen-Image 2.1, Chroma, Ideogram 4.6, lingbot, depth-pro), one folder every 5 minutes, LRU first.
- Inkling 2 Mini (17 GB) out by hand: copied, checked and deleted in under 2 minutes.
- Asked for by a tenant while on the drive: the request was answered at once by the model's fallback
  (`ovh/Qwen3.8-27B`) and Inkling came back in **~40 s** (~430 MB/s off the drive); its status went `moving_in`
  14 % → 90 % with an ETA that counted down accurately (38 s → 5 s), then `ready: true`, `storage.state: internal`.
- Through Railway with Still's key, `GET /v1/models/video-singularity/status` gave the Mac's own state (54 GB
  internal, unloaded, idle, ready).

## Add-on folders (folders-extra)

`h3_folders MODEL PATHS` replaces the model's folder list. So that a model's own deploy (for example `video-wan.sh`)
does not drop the add-ons `deploy/must-haves.sh` registered for it, the add-on folders are also listed in
`~/.mux/folders-extra/<model>`, one path a line. `h3_folders` and `deploy/cold-storage.sh` merge that list in.

Files downloaded only for later are registered as `<model>+later`. They stay on the drive and do not come in with
`<model>` (`docs/must-haves.md`).
