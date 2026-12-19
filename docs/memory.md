# Memory: the hot/cold governor

The owner (2026-12-19): *"We need a strategy for swapping things out when they're not being used. When a model is not
being used or hasn't been used for some time, it pauses. If requests come for that model, we swap models in and out in a
cold/hot setup."* That day the Mac's swap reached 38–40 GB of 40 and image generation for Thread's agents stalled for an
hour. The biggest holders were `com.record.speech-da` (32 GB, not mux's), the Assistant planner qwen3.6-35b-a3b on :8200
(19 GB, pinned) and the image server :8312 (13 GB with FLUX 3 Image Klein loaded).

Code: `server/src/runtime/governor.ts` (the policy, no I/O), `server/src/runtime/manager.ts` (backends, the meter, the
unloads, `GET /api/admin/memory`), `server/mux_governed.py` (what every Python model server says and does). Why it lives
in the gateway: `docs/decisions.md`, 2026-12-19.

## What it governs

| Backend | How mux sees it | How it is unloaded |
|---|---|---|
| llama-servers mux starts (qwen3.6, qwen3.8, inkling, arch-router, bge-m3, …) | its own process table | the process stops; the next request starts it (as always) |
| image server :8312 (FLUX 3 Klein, FLUX.2 klein, Qwen-Image 2.1: one in memory) | `GET /v1/models` | `POST /admin/unload`, in-process |
| ideogram :8320, chroma :8328, video :8313 (and video-subject, video-hq :8330), video-camera :8315, backdrop :8316, measure :8314 | `GET /v1/models` | `POST /admin/unload`, in-process |
| face, minicpm-o, haru (realtime), hear, whisper, tts, scene-render, convert | `GET /v1/models` where they have one | not unloaded by mux: no `/admin/unload` (realtime: voice must stay up; scene-render runs one Blender per render and holds nothing between) |
| anything not mux's (`com.record.*`, the VM, apps) | only as less free memory | never |

Every Python server with weights answers `GET /health` / `GET /v1/models` with, per model: `loaded`, `busy`,
`need_gb` (while not loaded), `last_used` (epoch s), `jobs` (accepted, not ended), `can_unload`; and
`POST /admin/unload` → 200 `{unloaded}`, or 409 `{busy: true, reason}` when a job is queued or running or its GPU lock is
held. The server keeps running and answering /health. Its own idle let-go (`MUX_*_IDLE_MIN`, 10 min) stays as a backstop.
The image and ideogram job views also say `phase`: `queued`, `warming` (its model is loading), `running`, or the end.

llama-server 0.8.0 (build 11960) has `--sleep-idle-seconds` (in-process sleep). It is **not** used: a sleeping
llama-server wakes and reloads on its own when a request comes, outside mux's memory check, so mux could not make room
first. mux keeps stopping and starting llama-servers, which it already accounts for.

## Classes and how to set them

The class comes from the model's own row (Models page, or `PATCH /api/admin/models/<id>`), so there is one place:

| Class | Set by | Idle unload | Unloaded to make room |
|---|---|---|---|
| **pinned** | `{"pinned": true}` | never | never |
| **warm** | `{"keep_alive_min": 0}` (not pinned) | never | yes, after cold ones |
| **cold** (default) | `{"keep_alive_min": n}` or nothing (`keepAliveMin`, 10 min, for llama-servers; `governorServiceIdleMin`, 10 min, for model servers) | after its idle time | yes, first |

A model server with several models (the image server) takes the class of the model it holds now.

**Owner, 2026-12-19:** pin the Assistant planner (`qwen3.6-35b-a3b`, Thread's customer Assistant, always hot); every
other model unloads after **10 idle minutes**; a per-model override stays possible.

```sh
T=$(grep MUX_ADMIN_TOKEN ~/.mux/mux.env | cut -d= -f2)
# pin / unpin
curl -s -X PATCH -H "authorization: Bearer $T" -H 'content-type: application/json' localhost:7070/api/admin/models/qwen3.6-35b-a3b -d '{"pinned": true}'
curl -s -X PATCH -H "authorization: Bearer $T" -H 'content-type: application/json' localhost:7070/api/admin/models/qwen3.6-35b-a3b -d '{"pinned": false}'
# warm (kept while memory allows), or a longer idle time for one model
curl -s -X PATCH -H "authorization: Bearer $T" -H 'content-type: application/json' localhost:7070/api/admin/models/flux3-image-klein-q8 -d '{"keep_alive_min": 0}'
curl -s -X PATCH -H "authorization: Bearer $T" -H 'content-type: application/json' localhost:7070/api/admin/models/flux3-image-klein-q8 -d '{"keep_alive_min": 30}'
# what it sees and did
curl -s -H "authorization: Bearer $T" localhost:7070/api/admin/memory | jq
# unload one now (never pinned, never busy)
curl -s -X POST -H "authorization: Bearer $T" localhost:7070/api/admin/memory/unload/service:8312
```

## The rules

- **Never unloaded:** pinned; busy (a request in flight through mux, a job queued or running, the server's lock held);
  loading; a server without `/admin/unload`.
- **No thrash:** nothing hot for less than `governorMinHotSec` (120 s) goes to make room; a model loaded
  `governorMaxLoadsPerHour` (6) times in the last hour is kept hot, for idleness and for room, and the decision says so.
- **Idle pause:** every 30 s, each cold-class backend idle past its time is unloaded (llama: process stopped; model
  server: `POST /admin/unload`).
- **Swap in on demand:** a request for a model that needs memory (`need_gb`, else its size) is checked first. When free
  memory is short of its need plus the margin (`memoryHeadroomGb`, 10 GB), idle backends go, cold before warm, least
  recently used first, one at a time, measuring again after each (macOS shows freed memory late; it waits up to 15 s).
- **Clear refusal:** if even that cannot fit, nothing is unloaded and the caller gets **503** `memory_busy` (inside
  `all_models_failed` on a route), a reason in words — what it needs, what is free, what is kept and why — and a
  **Retry-After**: the time until a just-loaded model may go, 60 s when something is busy, else 300 s. Async job APIs
  (`/v1/images/jobs`, `/v1/videos`) refuse at submit the same way; an accepted job shows `queued` / `in_progress`, with
  `phase: warming` while its model loads.

## Modes and the meter (settings, `PATCH /api/admin/settings`)

| Setting | Default | |
|---|---|---|
| `governorMode` | `idle` | `observe`: model servers only watched (would-unloads logged); `idle`: model servers also unloaded past their idle time; `swap`: besides, idle model servers are unloaded to make room for another model (including the image server's other model when you ask for Qwen-Image). llama-servers are unloaded for idleness and room in every mode, as before. |
| `governorMeter` | `macos` | `macos`: memory_pressure's free figure (what mux always used); `pages`: free + speculative + purgeable + file-backed inactive pages only (nothing that must be compressed or swapped first). |
| `governorMinHotSec` | 120 | |
| `governorMaxLoadsPerHour` | 6 | 0: no limit |
| `governorServiceIdleMin` | 10 | model servers' idle time when the model sets no `keep_alive_min` |
| `keepAliveMin` | 10 | llama-servers' idle time when the model sets none (was 20) |
| `memoryHeadroomGb` | 10 | the margin; in `swap` mode it doubles while swap is ≥ 90% full |

The meters disagree when swap is full: on 2026-12-19 08:30 macOS said 57% free (≈54 GB) with 38.6 of 39 GB swap
used, while free + reclaimable file pages came to ≈30 GB. `pages` is the honest one for deciding a 30 GB load; it is
the owner's call to switch it on with `swap`.

## Roll-out (2026-12-19)

1. Code on `main` (529427d), built on the Mac. Model servers restarted one by one, each only while its /health said
   nothing loaded or busy and mux had no job of its in the last hour: ideogram, chroma, video, video-camera, video-hq,
   measure (08:47; all answer `/admin/unload` and the new /health fields). backdrop and video-subject are not running.
2. **Done 10:58–10:59** (after waiting for an idle moment): `com.mux.server` (the governor itself, `GET /api/admin/memory`, the 10 min default) and `com.mux.images`.
   Neither was idle once from 08:47 to 09:48: Railway kept 3 image requests in flight and bloom-quality one on qwen3.6
   the whole time, and mux is never restarted with a request in flight. Restart each when idle:
   `launchctl kickstart -k gui/$(id -u)/com.mux.server` (with `inflight` all 0 in `GET /api/admin/system`), then
   `com.mux.images` (its /v1/models not busy, no image job in the last 10 min). Restarting mux also reloads qwen3.6.
3. The mode on restart: `governorMode: idle`, `governorMeter: macos`. Built, off: `swap` and `pages`. To switch on:
   `PATCH /api/admin/settings {"governorMode": "swap", "governorMeter": "pages"}`; back:
   `{"governorMode": "idle", "governorMeter": "macos"}`. No restart needed.

## For Thread (not changed here)

Thread's providers (`app/server/providers/mux*.mjs`, `setEngines/mux.mjs`) treat any 503 as "the Mac is busy, nothing
charged", which stays right. Thread would gain from:
- honouring `Retry-After` on a 503 (`memory_busy` / `all_models_failed`): retry once after it, or tell the person "in
  about N min", instead of a flat "try again in a few minutes";
- showing `phase: "warming"` from an image job's status as "loading <model> on the Mac" (Qwen's step 0 already reads so).
Railway's mux passes a node's `Retry-After` on from its next deploy (`railway up`); until then Thread gets it only from
the Mac directly.
