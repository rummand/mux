# Motions: learned movement for Thread's Character Studio

The owner, 2026-12-26, after a hand-made procedural catwalk: *"that's the worst catwalk I have ever seen, how would you
learn the movements?"*, then *"1, CMU and 2 and find and learn from YouTube videos, all part of something you can do in
the Character Studio in Thread."*

So the Performer moves the way people really move:

1. **CMU motion capture**. A searchable library of real captured movement, retargeted onto the Performer's
   MakeHuman body.
2. **Video → motion**. The 3D pose of the one person in a video, read frame by frame and turned into the same kind of
   clip.
3. **YouTube**. Search YouTube, pick a few seconds of a video, and learn the movement from it. The video is deleted
   at once, and only the movement is kept.

## The standard: more human than human

The owner, 2026-12-27: *"remember more human than human, that's our motto. She needs to look human, not a robot."*
This is the standard for every movement the Performer makes, from any source (CMU, Bandai, 100STYLE, a video, a
take). A clip is not done because it is correct; it is done when a person watching would take it for a real person
moving. So every retarget runs `humanize` (on by default) on top of the capture, with amounts small enough never to
read as an added wobble, and every render is judged by that question with what still looks artificial written down.

All three run on the Mac, served by the scene server (`server/scene/scene_server.py`, :8319, route `scene-render`) and
passed through by mux's gateway (`server/src/router/scene.ts`).

## Files

| | |
|-|-|
| `server/rig/motion_lib.py` | Standard library only. Covers BVH parsing and FK, the clip format `mux.motion/1`, CMU's bone map and units, contacts, the walk window, the retarget onto the game_engine skeleton (joint limits, clean feet, clear arms, knee and elbow limits), landmarks → clip, and the library search. |
| `server/rig/motion_tool.py` | CLI: `index`, `search`, `clip` (a CMU BVH → clip; `--walk`, `--rate`), `learn` (landmarks → clip), `info`. |
| `server/rig/render_walk.py` | Blender: the Performer in the grey pavilion room. `job.clip` replaces the procedural walk, and a dolly camera follows the hips. `view: side` gives a check view. |
| `server/rig/video_pose.py` | Video → MediaPipe world landmarks per frame. Runs in the motion venv. |
| `server/rig/learn_motion.py` | Video or YouTube segment → clip, in the motion venv. Downloads, reads landmarks, deletes the video, builds the clip. |
| `server/scene/motions.py` | The library (CMU index plus learned clips), request checks, YouTube search. |
| `deploy/motion.sh` | `--fetch [all]`, `--search`, `--walk [ID] [k=v…]`, `--setup [--railway]`, `--youtube WORDS`. |
| tests | `server/rig/test_motion_lib.py` (43, no Blender), `server/scene/test_scene_server.py` (the Motions class), `server/test/scene.test.ts` (gateway → node → scene server). |

## The contract

All calls use a mux key with the route `scene-render` (Thread already has it). Every 400 names the field that is wrong.

```
GET  /v1/scenes/motions?q=catwalk&limit=20
     → {object: "list", data: [{id: "cmu-137_38", title: "Sexy Lady Walk", source: {kind: "cmu", subject, about}}, …]}
       learned clips: {id: "learned-<16 hex>", title, source: {kind: "video"|"youtube", method: "landmarks", found, of}, created_at}
GET  /v1/scenes/motions/{id}?walk=1&seconds=5&fps=24&rate=1.2      (or start=&end= seconds into the capture)
     → a mux.motion/1 clip (below). walk=1 picks the straightest walking stretch and turns it to walk toward −y.
POST /v1/scenes/motions/learn {video_b64} | {youtube_url, start, end}   (+ name?, fps? 12–60)
     video: mp4/mov/webm, ≤ 48 MB, only its first 30 s are read; youtube: watch, youtu.be or shorts addresses only,
     end − start from 1 to 30 s → 202 {id: "motion_<24 hex>", object: "scene.motion_learn", status: "queued"}
GET  /v1/scenes/motions/learn/{id} → {id, status, progress, error?, stats?: {motion_id, frames, fps, found, of, metres, seconds, peak_gb}}
POST /v1/scenes/motions/learn/{id}/cancel → {id, status}
POST /v1/scenes/motions/youtube-search {q, limit? 1–20 (default 8)}
     → {object: "list", data: [{id, title, channel, duration, url, thumbnail}]}
POST /v1/scenes/performances {take: {fps, seconds, tracks?, body: {motion: id, start?, rate? 0.5–2, on_spot?} | {clip},
     body_shape?: {macros, targets}}, size?, framing?, quality?}
     → the existing performance job. With a body, the whole Performer plays the motion in the room (render_walk.py), with
       the face tracks on her face; framing "full-body" (default), "medium", "head-and-shoulders" or "face"; default size
       1344x768. docs/performer-render.md has the full contract.
```

Some limits:

- A take carries face tracks and a body together, plus a body shape (since 2026-12-27; `docs/performer-render.md`,
  "Full-body acting takes").
- A learned clip is kept in `~/.mux/motion/learned` until someone deletes it.
- Learning is a job like the others: one at a time, in the same queue, with the memory gate (`MUX_MOTION_NEED_GB`,
  3), cancel and the watchdog.
- Errors:
  - 503 `backend_missing` when the venv or pose model is not installed, or the drive is not connected.
  - 502 `upstream_error` when YouTube's search fails.
  - 413 for a body over 70 MB.

**The clip, `mux.motion/1`**:

| Field | What it holds |
|-|-|
| `fps`, `frames` | Frame rate and frame count. |
| `leg_m` | The source's hip-to-ankle length. |
| `hips` | Per frame, the midpoint of the hip joints in metres, on Blender's world axes: z up, the character starts facing −y, and its left is +x. The floor is z = 0. |
| `rot` | 22 bones, each a per-frame world quaternion `[w, x, y, z]` from the canonical rest pose (limbs along ±x for arms and −z for legs; pelvis, spine, neck, head and feet upright as in rest). |
| `feet` | Heel and toe positions per side. |
| `contacts` | Strings of 0/1 per heel and toe. |
| `ankle_h` | Ankle height. |
| `id`, `source` | Where the clip came from. CMU clips carry the credit line. |

Any skeleton can be driven from this format; `motion_lib.retarget` drives the MakeHuman game_engine one.

## Sources and licences

| What | Licence | Kept beside it / attribution |
|-|-|-|
| CMU Graphics Lab Motion Capture Database, in Bruce Hahne's 2010 MotionBuilder-friendly BVH release, from the `una-dinosauria/cmu-mocap` mirror | READMEFIRST: *"CMU places no restrictions on the use of the original dataset… free for use in research and commercial projects worldwide"*; Bruce adds none. | Credit line, carried in every CMU clip's `source.credit`: *"The data used in this project was obtained from mocap.cs.cmu.edu. The database was created with funding from NSF EIA-0196217."* |
| Bandai Namco Research Motion Dataset 1 and 2 (Bandai Namco Research Inc., 2022; three professional actors in Bandai Namco's capture studio, 30 fps BVH) | CC BY-NC 4.0 (the LICENSE in each dataset folder): share and adapt with credit, non-commercial only. Allowed by the owner's rule (research, not commercial). | Drive: `mux-cold/motion/bandai-namco/` with both LICENSE files and the README; credit in every clip's `source.credit` and in `motion_lib.BANDAI_CREDIT`, citing Kobayashi et al. 2023, "Motion Capture Dataset for Practical Use of AI-based Motion Editing and Stylization". If a tenant charges for output from it, raise it with the owner first. |
| 100STYLE (Ian Mason, Sebastian Starke, Taku Komura, 2022; one performer, 100 locomotion styles, 60 fps BVH) | CC BY 4.0 (Zenodo record 8127870): any use with credit | Drive: `mux-cold/motion/100style/100STYLE.zip` (the whole release) plus the unpacked walks; credit in `motion_lib.STYLE100_CREDIT` and every clip's `source.credit`. |
| MediaPipe (Pose Landmarker heavy, float16) | Apache-2.0 (code and model card) | `~/.mux/motion/venv`; the model is on the drive at `mux-cold/motion/models/` |
| yt-dlp | Unlicense (public domain) | venv |
| OpenCV (through MediaPipe) | Apache-2.0 | venv |
| MakeHuman system assets, MPFB | CC0 assets; MPFB is GPL-3.0 | Already on the Mac (face-rig.sh) |
| Blender | GPL-3.0 | |

**YouTube.** YouTube's Terms of Service restrict downloading videos except where YouTube offers a download.

- The owner chose this for research (CLAUDE.md: *"we are not commercial, we are research"*).
- What is kept from a video is only movement: the joints' rotations and the hips' path, as numbers. The video is
  deleted as soon as the landmarks are read, and on any failure too.
- A learned clip keeps the name the caller gave it, the kind of source and the counts. It does not keep the video's
  address, title, channel, any picture or anyone's face.
- Identities are never kept or rendered: the Performer's own body plays the movement.
- Only the chosen seconds are downloaded, at 720p or less, with no sound, into the job's folder. The scene server and
  learn_motion.py log counts only.
- If Thread ever charges for something built on this, raise it with the owner first.

## Runway walks from professional capture (2026-12-27)

The owner turned down CMU 142_18 twice ("this catwalk is so fucked up"). It is an amateur capture with a hammy strut.
The library now also holds walks by professional actors, all in `motion_lib.STYLED`:

- **Bandai Namco Research Motion Dataset** (dataset 1 and 2). Three professional actors, 30 fps. The walk takes are
  straight, about 7–9 s.
- **100STYLE**. One performer, 100 styles at 60 fps. The forward-walking stretch of each style comes from
  `Frame_Cuts.csv`.

They get onto the Mac with `./deploy/motion.sh --fetch-styles`, which downloads to the drive and copies into
`~/.mux/motion/library`. The scene server serves them by id like CMU clips (`?walk=1&seconds=&rate=`), and they go into
a take as `take.body.motion`.

- **Bandai's BVH has no rest pose at zero.** Every bone lies along +x, and the root motion sits on `Hips` under a still
  `joint_Root`. The importer therefore takes the rest from the take's mean pose (`motion_lib.mean_rest`: each joint's
  local rotation averaged), turns that rest to face −y, and reads `Hips`' own translation channels. The cost is that a
  walk's average forward lean becomes upright.
- 100STYLE has a T-pose at zero facing +z, like CMU.

**Ranked by eye** on Elin's fitted body, 5 s full-body in the room. Command: `motion.sh --walks …`. Sheet and mp4s from
job 20261227-2ecb68.

| # | Walk | Rate | Pace | Verdict |
|-|-|-|-|-|
| 1 | `bandai-2-walk-feminine-003` | 1.0 | 1.20 m/s | The best. Feet land one in front of the other on a line, the head is level, the shoulders still, and the arms swing close. The hands carry a slight feminine flick, softer than a runway's straight arm. |
| 2 | `bandai-2-walk-feminine-010` | 1.0 | 1.24 m/s | Like 1. One arm flicks out wider now and then. |
| 3 | `bandai-2-walk-feminine-019` | 1.0 | 1.36 m/s | Faster, with a longer stride. The feet are a little wider and the arms a little away from the body. |
| 4 | `bandai-1-walk-feminine-002` | 1.05 | 1.23 m/s | Theatrical: big arm swings with wrist flicks. Not runway. |
| 5 | `100style-proud` | 1.15 | 0.74 m/s | Its stretch starts in a turn, the performer's build is male, and the arms march. No. |
| 6 | `100style-strutting` | 1.3 | 0.79 m/s | A swagger with a wide stance, and it starts in a turn. No. |
| 7 | `100style-crossover` | 1.5 | 0.66 m/s | Head down, an exaggerated scissor step. No. |
| – | `cmu-142_18` (baseline) | 1.25 | 0.77 m/s | The rejected one. |

**Arms (fixed the same day).** The owner: *"the arms are still fucked, we want to read the full body."* In every walk
the arms hung out from the body with bent elbows and flicked wrists.

- The cause was not the rest pose. A clip's limbs are matched by direction, and the test checks that to 0.01°.
- The source itself holds its arms that way. Bandai's skeleton has 20 cm shoulders, and its feminine walk carries the
  upper arm 11–13° out, the forearm ~35° further out and the elbow ~40° bent on average. Copied by direction onto
  Elin's broader shoulders, the hands swing well away from her body.
- `relax_arms` now works per side over the whole take, keeping each frame's swing:
  - the mean upper-arm angle out from the chest comes in to 5°;
  - the forearm's carrying angle comes in to 6°;
  - the mean elbow bend eases to 16°, never past nearly straight;
  - the wrist goes halfway back to straight.
- An arm already closer in is left as it is (tested: an arms-down pose lands arms-down within 1°). `clear_arms` still
  keeps the hands out of the hips.
- `toes_above_floor` turns a toe up wherever it would go below its standing height, so no sole shows through the floor.
- Rendered again on the Mac (job 20261227-e8856f): walks 1–3 plus a side view of #1. The arms now hang beside the
  thighs and swing from the shoulder with a slight elbow bend. The back swing still turns the palm back a little.
- The dark toes in the front view are not the floor cutting the foot. The side view shows every foot on the floor. They
  are the sole of the landing foot, toes up at heel strike, facing the camera and in shadow.

**The palm and the human detail (2026-12-27).** The owner approved the arms and asked for the palm and for the motto
above. Two steps in `motion_lib.retarget`, both on for every source:

- `palm_to_thigh` keeps the palm facing the thigh through the swing. Bandai's walk turns the palm 18–35° off facing
  the thigh (back on the back swing); the forearm's twist is now kept at 30% and never past 18°, turned about the
  forearm so the hand stays where it was (half the turn in the forearm, all of it in the hand). Measured on
  feminine-003: −8° to +9° through the whole take. Tested: under 25° in every frame.
- `humanize(seed)`, deterministic for a seed, amounts in `HUMAN`:
  - soft knees: where a knee would be straighter than 5° the hips sink a little and both legs bend to the same ankles;
  - the clavicle follows the arm's swing (10% of it forward, 5% as a drop), and one shoulder sits a touch lower;
  - breathing at 14 a minute: the chest lifts up to 0.7°, the shoulders 0.5° on the in-breath;
  - the head steadies: its pitch and roll halved toward level, and it turns 12% against the hips' turn;
  - one arm hangs up to 1.2° further out than the other, so the sides never mirror;
  - relaxed hands: the fingers curl in a cascade (index 9°, middle 13°, ring 16°, pinky 19° a joint, each ±2.5° per
    hand), the thumb 7°, and they trail the wrist's swing by up to 6°.
- Tested: bones move under 6° (pelvis, spine, legs, feet) or 9° (head, arms, clavicle) from the plain retarget, the
  hips under 3 cm, every knee bent at least ~5°, the same seed gives the same take and the hands differ.

- Rendered on the Mac on Elin's fitted body: feminine-003 front and side (job 20261227-a0900e, the palm turned back up
  to 16.8°), and the acting take through mux (job 20261227-3af95c: `--act fixture=act_walk003_smile`, 5 s full-body
  1344x768, 41 s to render). The palm now stays toward the thigh on the back swing and the fingers curl; breathing,
  the shoulder roll and the head's steadying are too small to see at full-body size, by design. Still artificial: the
  untextured, hairless mannequin (a render matter, not motion), a walking stride rather than a runway one, the arm
  swing a little small and even, and the feet landing flat-toed.

None of these is a true runway walk. A runway walk has a longer, more deliberate stride, a hip swing that comes from
the step, and arms hanging straighter. The Bandai feminine walks are the nearest: natural, and done by professionals.
Search for "catwalk", "runway" or "model walk" now lists the top four first, then CMU's.

## Video → motion: what was weighed

| Model | Code / weights | Body model | Notes |
|-|-|-|-|
| **MediaPipe Pose Landmarker** (shipped) | Apache-2.0 | none (33 landmarks, metric, about the hips) | Runs on CPU in the venv: 120 frames in about 9 s here. Depth along the camera axis is weak (below). |
| GVHMR (zju3dv, 2024) | "GVHMR Project Registration License": research and personal use free; an organization's project needs a free registration (a form) before work starts; general motion capture and entertainment animation are not licensed commercially | SMPL / SMPL-X | Best candidate: world-grounded, gravity-aware, and a static-camera mode that needs no SLAM. **Needs the owner**: the registration form, and the SMPL/SMPL-X downloads (gated behind an MPI login, non-commercial research licence). |
| WHAM (2023) | MIT code; weights need SMPL | SMPL | World-grounded, uses DPVO/SLAM for a moving camera. Same SMPL gate. |
| TRAM (2024) | MIT code | SMPL | DROID-SLAM camera plus VIMO. Heavier (CUDA-first). Same SMPL gate. |
| PromptHMR (2025) | Non-commercial scientific research only | SMPL-X | Allowed under the owner's rule. Newest; CUDA-first. |
| 4D-Humans / HMR2.0 | MIT code | SMPL | Per-frame camera-frame meshes, no world trajectory. A building block of GVHMR. |
| SMPLer-X | S-Lab License 1.0, non-commercial | SMPL-X | Whole-body per frame, no world trajectory. |

SMPL and SMPL-X are non-commercial research licences from MPI-IS, which the owner's rule allows. Their files are
behind a registration and login at smpl.is.tue.mpg.de / smpl-x.is.tue.mpg.de, so only the owner can fetch them.

Plan: ship the MediaPipe baseline now, and do GVHMR next once the owner has registered and downloaded SMPL-X.
GVHMR's output (SMPL joint rotations plus a world root) maps onto `mux.motion/1` the same way CMU does, through a
bone map, with no new format.

## Method

**CMU → the Performer** (`motion_lib.retarget`):

- **Bone map.** Each canonical bone is a CMU segment. spine_03 uses CMU's Neck and the hand uses FingerBase, because
  there the rotation joint must match the segment.
- **Rest pose.** The source rest is the all-zero BVH pose. Bruce's frame 0 T-pose bends the neck and head (16° and
  more), so it is skipped.
- **Rotations.** World rotations are taken from that rest, `W_b = Q_b(f) · C_b · R_rest_b`. C_b is the shortest arc
  from the target's rest direction to the canonical one, and is used for limbs only. Pelvis, spine, neck, head and
  feet use rest-relative deltas, because both skeletons stand upright with flat feet.
- **Root motion.** Kept, scaled by target leg ÷ source leg (≈ 1.23).
- **Joint limits.** From Thread's Performer (`anatomy.ts`): spine, neck and head Euler YXZ with the same soft clamp;
  knee ≤ 140° and elbow ≤ 150°; a knee bent backwards is straightened.
- **Clear arms.** Elin is long in the torso and CMU's subjects are broad in the shoulder, so the upper arm turns out
  when the wrist or forearm comes in front of the hips.
- **Clean feet.** Heel and toe anchors are set where they land, the correction is eased over 4 frames, and two-bone IK
  works in the knee's own plane with the foot keeping its rotation. The floor holds the ball at ball height, and the
  ankle at ankle height while the heel is down.
- **Fingers.** A light curl of 12°.
- **Walk window.** The straightest window (heading bend ≤ 25°, speed ≥ 0.5 m/s), less 0.01 × how far the face looks
  away from where it walks.

**Video → clip** (`motion_lib.clip_from_landmarks`):

- MediaPipe's world landmarks are converted to canonical axes and smoothed over about 1/15 s; gaps are filled from the
  nearest frame.
- A clip is refused when a person is found in under 60 % of the frames.
- Limbs are matched by direction, carrying the parent's twist.
- Pelvis, chest and head take frames from the hip and shoulder lines and the ears. The spine shares the chest's turn
  over its three bones.
- Feet run heel → toe.
- The hips' path is walked from the standing foot (world landmarks have no path of their own).
- The result then goes through the same retarget as CMU.

## Measured

On the Mac, `motion.sh --walk cmu-142_18` ("Sexy", subject 142 stylized walks; window 1.8–6.8 s):

- 120 frames at 1344x768, Eevee.
- Scale 1.231.
- Foot slide: 9.5 cm removed, 3.4 cm worst after (toe-only phases).
- 49 frames lifted off the floor.
- 210 joint values held by the limits.

Locally (pip bpy, Workbench) the other candidates were:

| Clip | Verdict |
|-|-|
| 91_30 "SexyWalk" (16.4–21.4 s) | Good, with more hip sway. |
| 137_38 "Sexy Lady Walk" | The hands go to the hips. |
| 137_24 "Graceful Lady" | A hand on the chest; not a catwalk. |

Speeds:

- CMU's stylized walks are slow: 0.53–0.64 m/s at 84 steps/min, against 1.27 m/s at 122 for 35_01's normal walk.
  `rate=1.2–1.3` brings a runway pace.

Video baseline, checked against our own renders of the CMU walk, where the true motion is known:

- 120/120 frames with a person, about 9 s on CPU.
- **Seen from the side**: the walk comes back recognisably. Steps, knee bend and travel are all there (2.3 m learned
  vs about 3 m true). The arms and hands are noisy: the elbows swing out and one hand goes to the hip.
- **Seen from the front** (walking toward the camera): the travel is lost (0.2 m learned vs 3 m true). Thigh swing
  forward and back comes back at about a third of its real size, so the legs barely step. MediaPipe's world landmarks
  are weak along the camera's axis.
- Rebuilding depth from bone length (`depth_fix`) made it worse in the tests, because the model often has the wrong
  sign for depth. It is off by default.

## Honest quality notes

- **CMU on the Performer is a real walk.** Heel strike, knee bend, toe-off, arms swinging by the sides, one foot in
  front of the other on 142_18. Leftovers:
  - Wrists a little cocked.
  - A slight backward lean at the start of some windows (it comes from the capture).
  - 3–4 cm of toe travel in toe-only phases.
- **The MediaPipe baseline is a draft, not a catwalk.**
  - It is usable from a side or three-quarter view of a person walking across the frame.
  - From the front, the steps and travel collapse.
  - Arms are noisy in every view.
  - Real quality from video needs a world-grounded SMPL model (GVHMR), which waits on the owner's two registrations.
- A learned clip is only as good as its video: one person, the whole body in frame, a camera that doesn't move much.
  Everything else is untested.

## On the Mac

- `./deploy/motion.sh --fetch [ID…|all]` downloads the CMU index and the tagged clips to the drive (done 2026-12-26:
  2,435 entries, 109 subjects, 13 clips, 17 MB), and copies them into the library the scene server serves
  (`~/.mux/motion/cmu`). `--fetch cmu-35_01` adds one clip. `--fetch all` clones every clip to the drive (about 1 GB)
  and copies them all in.
- The scene server reads nothing from the drive. A launchd agent's first read of a removable volume waits on macOS's
  privacy prompt, and the first `--setup` run hung there on a GET of a clip. The library and the pose model (30 MB) are
  therefore copies, brought in the way `h3_in` brings a model in. A clip that is in the index but not copied in answers
  503, naming the `--fetch` command.
- `./deploy/motion.sh --setup` installs the video side:
  - It builds the venv and puts the pose model on the drive.
  - It runs the checks.
  - It restarts mux once no request is in flight, and reloads the scene server once no job runs.
  - It learns our own render back as a test and runs a YouTube search.
  - With `--railway`, Railway's gateway follows (needed before Thread can call the new routes from outside).
