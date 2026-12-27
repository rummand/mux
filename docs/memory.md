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

## Video yield: the chat model steps aside for a big video job

Owner, 2026-12-26: when a big video job arrives, mux switches the chat model off and back on after the job, so the video
servers get the memory they need. Wan 2.2 (64 GB free for a clip) and HunyuanVideo 1.5 (48 GB) refused clips because
qwen3.6-35b-a3b (~29–33 GB, pinned) kept being loaded back by chat requests. Code: `server/src/runtime/videoYield.ts`,
wired in `runtime/manager.ts` (`roomForService`) and `router/video.ts` (the job path). Test: `test/video-yield.test.ts`.

- **When:** a video job (kinds `video`, `video-camera`, `video-subject`) for a model server on this Mac whose need
  (`need_gb` from its `/v1/models`, else its `size_bytes` when nothing is loaded) is at least `videoYieldMinGb` (40) and
  does not fit beside the models in `videoYieldModels` (`["qwen3.6-35b-a3b"]`): free memory is short of the need plus
  the margin plus what those models would take if a chat request loaded them back.
- **What:** each such model is written to the `video_yield` table, then switched off (`enabled: false`: its routes use
  their next candidate, the healer and the pinned warm-up leave it alone, nothing loads it back), its requests in flight
  are waited for (`videoYieldDrainS`, 60 s; none new start), and it is unloaded, pinned or not. A model still busy after
  the wait is unloaded anyway (`videoYieldForce`, on: owner, 2026-12-27, *"Yes, Qwen gives way"*); its requests still
  running end with an error and their callers retry or take the route's next model. With `videoYieldForce: false` it is
  switched on again and kept instead (the behaviour before 2026-12-27, when a busy Qwen 35B kept LTX-2.5 from ever
  running). While it is off, it stays on its routes: a request that reaches it hears **503 `video_yield`** (Retry-After
  60) at once and goes to the route's next model, saying so in `x-mux-fallback-from` / `x-mux-fallback-reason`; its
  status says `wait.reason: "video_yield"`. It stays on the internal disk (`coldKeepInternal`), only not in memory. Then the freed memory is waited for
  (`videoYieldWaitS`, 30 s: macOS shows it late, and the video servers check `vm_stat` themselves) and the governor's
  usual room check runs before the job is forwarded. Refused even so: the hold ends at once and the model comes back.
- **Back on:** the hold lasts while its job runs (its status is asked every 15 s); when the job succeeds, fails, is
  cancelled or is gone, or was never accepted, or after `videoYieldMaxMin` (180), it ends. When no hold is left, the idle
  video server is asked to let go (`POST /admin/unload`), and each yielded model is switched on and loaded again if it was
  loaded (or is pinned). Several big jobs share one yield.
- **Crash or restart:** mux's start switches on every model in `video_yield` before the pinned models are warmed.
- **The owner's word stands:** a model the owner switched off is never touched. Setting `enabled` on a yielded model by
  hand during a hold (`PATCH /api/admin/models/<id>`, as `--free-memory` in `video-wan.sh` / `video-hunyuan.sh` does)
  takes it out of the yield: mux does not switch it on afterwards; the script's own exit does. `--free-memory` keeps working.
- **Seen in** `GET /api/admin/memory` → `videoYield`: the settings, `yielded` (model, since, for which video model, whether
  it was loaded), `holds` (per job) and the last steps; each switch-off and switch-on is also in `decisions`.
- **The video servers say their need:** `wan_server.py` reports `need_gb` 64 (`MUX_WAN_MIN_FREE_GB_LORA`, a clip at the
  default lightning speed) and `hunyuan_server.py` 48 (`MUX_HUNYUAN_MIN_FREE_GB`) while nothing is loaded, so mux plans
  with their own check rather than the 70/72 GB on disk (each needs its server restarted to say it).

```sh
# off: no model yields; or another list, a higher threshold
curl -s -X PATCH -H "authorization: Bearer $T" -H 'content-type: application/json' localhost:7070/api/admin/settings -d '{"videoYieldModels": []}'
curl -s -X PATCH -H "authorization: Bearer $T" -H 'content-type: application/json' localhost:7070/api/admin/settings -d '{"videoYieldModels": ["qwen3.6-35b-a3b"], "videoYieldMinGb": 40}'
curl -s -H "authorization: Bearer $T" localhost:7070/api/admin/memory | jq .videoYield
```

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
