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

## Read the scene back before rendering (owner, 2026-12-27)

*"Check every step and read it back. After each scene change, re-read the scene and check it: the room's size, her path
inside the walls, the camera framing her at two-thirds of the frame height. Then render. The endless corridor would have
been caught that way."* and *"Mesh-quality checks on Elin's body and dress before rendering: no surfaces cutting
through each other, and feet on the floor."* Every renderer, after building or changing a scene and before rendering,
reads the scene back from Blender and checks it with `server/scene/scene_checks.py`, and fails loudly (no frames) if a
check fails:

- `read_room` / `check_room`: the room's bounds as built (floor, ceiling, four walls) against what it should be (the
  pavilion: 12 × 3.2 × 2.7 m); a missing wall reads as "open: an endless room".
- `check_path`: her hips' path inside the walls with 0.6 m clear of every wall and partition, and nothing beyond them.
- `read_framing` / `check_framing`: on sampled frames, her height in the frame (her mesh projected through the camera)
  within 60–70 % of the frame's height.
- `read_soles` / `check_feet`: the lowest vertex of each foot (vertices weighted mostly to a foot or its toes) never under
  the floor by more than 1 cm, and within 1 cm of it while the foot is planted.
- `read_intersections` / `check_intersections`: no triangle of the body (or the dress, or between them) through another
  by more than 1 cm, less what already overlaps at rest; folds of the skin within 8 faces of each other are reported as
  creases, not failed; a cut names the two parts (`thigh_r against thigh_l`).

`server/rig/render_path.py` (walk_path, docs/locomotion.md) is the first renderer that runs all of them; a renderer that
builds a scene adds them before its first render. `render_anyway: true` renders past a failure, for a look only.

All three run on the Mac, served by the scene server (`server/scene/scene_server.py`, :8319, route `scene-render`) and
passed through by mux's gateway (`server/src/router/scene.ts`).

## Files

| | |
|-|-|
| `server/rig/motion_lib.py` | Standard library only. Covers BVH parsing and FK, the clip format `mux.motion/1`, CMU's bone map and units, contacts, the walk window, the retarget onto the game_engine skeleton (joint limits, clean feet, clear arms, knee and elbow limits), landmarks → clip, and the library search. |
| `server/rig/motion_tool.py` | CLI: `index`, `search`, `clip` (a CMU BVH → clip; `--walk`, `--rate`), `learn` (landmarks → clip), `info`. |
| `server/rig/render_walk.py` | Blender: the Performer in the grey pavilion room. `job.clip` replaces the procedural walk, and a dolly camera follows the hips. `view: side` gives a check view. |
| `server/rig/walk_path.py` | Standard library only: the room and its furniture from Thread's pavilion export, the longest aisle 0.6 m clear at both ends (`plan`), the provisional 180° turn from a Bandai quarter turn (`turn180`), and the back-and-forth clip that reaches each waypoint (`follow`). |
| `server/scene/scene_checks.py` | The checks every render passes before it renders (the owner's standing rule, "Takes in the real pavilion" below): room size, nothing beyond the walls, the path's clearances, framing, feet on the floor, cloth through the body. Pure checks plus the Blender readers that feed them. |
| `server/rig/video_pose.py` | Video → MediaPipe world landmarks per frame. Runs in the motion venv. |
| `server/rig/video_pose3d.py` | Video → the walker's 3D joints by the `rtmw-motionbert` engine (RTMW whole-body 2D with YOLOX, lifted by MotionBERT), the hips' path, the hands. Runs in the pose3d venv. |
| `server/rig/pose3d_lib.py` | Standard library only: COCO-WholeBody → Human3.6M, person tracking, MotionBERT's windows, metric scale from the leg, the root path from perspective, the lens from the steps, hands, ears, feet, finger curl, and putting the path and curl on a clip. |
| `server/rig/pose3d_measure.py` | A learned clip against the truth it was learned from: travel, stride, knee range, per-joint and per-limb angle errors. |
| `server/rig/pose3d_scan.py` | Where in a video one whole person walks toward the camera (for `--yt-pick`). |
| `server/rig/learn_motion.py` | Video or YouTube segment → clip, in the motion venv. Downloads, reads landmarks, deletes the video, builds the clip. |
| `server/scene/motions.py` | The library (CMU index plus learned clips), request checks, YouTube search. |
| `deploy/motion.sh` | `--fetch [all]`, `--search`, `--walk [ID] [k=v…]`, `--setup [--railway]`, `--youtube WORDS`. |
| `deploy/pose3d.sh` | `--setup` (the engine), `--learn-test` (both engines on our own renders, measured), `--yt-pick WORDS`, `--yt-learn [ENGINE]`. |
| tests | `server/rig/test_pose3d_lib.py` (11, no models: mapping, windows, tracking, the root path on synthetic walks toward and across the camera, scale, hands), `server/rig/test_motion_lib.py` (47, no Blender), `server/rig/test_walk_path.py` (6), `server/scene/test_scene_checks.py` (14), `server/scene/test_scene_server.py` (the Motions class), `server/test/scene.test.ts` (gateway → node → scene server). |

## The contract

All calls use a mux key with the route `scene-render` (Thread already has it). Every 400 names the field that is wrong.

```
GET  /v1/scenes/motions?q=catwalk&limit=20
     → {object: "list", data: [{id: "cmu-137_38", title: "Sexy Lady Walk", source: {kind: "cmu", subject, about}}, …]}
       learned clips: {id: "learned-<16 hex>", title, source: {kind: "video"|"youtube", method: "landmarks", found, of}, created_at}
GET  /v1/scenes/motions/{id}?walk=1&seconds=5&fps=24&rate=1.2      (or start=&end= seconds into the capture)
     → a mux.motion/1 clip (below). walk=1 picks the straightest walking stretch and turns it to walk toward −y.
POST /v1/scenes/motions/learn {video_b64} | {youtube_url, start, end}   (+ name?, fps? 12–60, engine?)
     video: mp4/mov/webm, ≤ 48 MB, only its first 30 s are read; youtube: watch, youtu.be or shorts addresses only,
     end − start from 1 to 30 s → 202 {id: "motion_<24 hex>", object: "scene.motion_learn", status: "queued"}
     engine: "rtmw-motionbert" (the default once deploy/pose3d.sh --setup has run) or "mediapipe"
GET  /v1/scenes/motions/learn/{id} → {id, status, progress, engine, error?, stats?: {motion_id, engine, frames, fps, found, of,
     metres, seconds, peak_gb, root?: "perspective" | "steps" | "contacts", focal?: "steps" | "default", steps?}}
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
| MotionBERT (Zhu et al., ICCV 2023; `walterzhu/MotionBERT` on Hugging Face, the authors' own upload, pinned at 370a919): the code (`lib/model/DSTformer.py`, `drop.py`) and the 3D-pose checkpoint `FT_MB_lite_MB_ft_h36m_global_lite` (61 MB, SHA-256 9811155…) | Apache-2.0 for the repository; the weights carry no separate licence (the Hugging Face card names none and the repository's LICENSE covers its files). **Training data**: pretrained on Human3.6M, AMASS, PoseTrack and InstaVariety, finetuned on Human3.6M. Human3.6M's licence is academic, non-commercial research only (a registration at vision.imar.ro); AMASS is non-commercial research. Weights trained on them are allowed under the owner's rule (research, not commercial); no account was needed here, because the weights themselves are published openly. If a tenant charges for output from it, raise it with the owner first. | Drive: `mux-cold/motion/pose3d/motionbert/` with LICENSE and README; copied to `~/.mux/motion/pose3d`. Cite: W. Zhu, X. Ma, Z. Liu, L. Liu, W. Wu, Y. Wang, "MotionBERT: A Unified Perspective on Learning Human Motion Representations", ICCV 2023. |
| RTMW-x whole-body 384×288 (`rtmw-dw-x-l_simcc-cocktail14`) and YOLOX-m person detector (`yolox_m_8xb8-300e_humanart`), ONNX from OpenMMLab | Apache-2.0 (MMPose / MMDetection). RTMW was trained on 14 public datasets (COCO-WholeBody, Halpe, UBody, …), some research-only; YOLOX-m on Human-Art. Allowed under the owner's rule. | The body fit's copies on the drive (`mux-cold/body-fit/torch`), copied to `mux-cold/motion/pose3d/` and `~/.mux/motion/pose3d` (SHA-256 checked in `deploy/pose3d.sh`). |
| rtmlib (Tau-J/rtmlib), onnxruntime, PyTorch | Apache-2.0; MIT; BSD-3-Clause | `~/.mux/motion/pose3d-venv` |
| yt-dlp | Unlicense (public domain) | venv |
| OpenCV (through MediaPipe) | Apache-2.0 | venv |
| Poly Haven textures and HDRI (eight assets, `server/rig/fixtures/pavilion_assets.json`: authors in "Takes in the real pavilion") | CC0 1.0 (polyhaven.com/license): no conditions; credited anyway | Drive: `mux-cold/pavilion-assets/` with `index.json` (each file's MD5, pinned by Poly Haven's files hash) |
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

## The try-on haul (2026-12-27)

The owner: *"Make a try-on haul with Elin in the house, sitting on the sofa... talking about a dress... putting the
dress on... catwalk... only render the paper model."* `./deploy/motion.sh --film` renders it in clay (no LTX), on Elin's
fitted body (`ACT_BODY_SHAPE`), four shots joined with plain cuts. She is clothed throughout: a T-shirt and jeans
until the cut, then the dress; the change is the cut.

| Shot | What | How |
|-|-|-|
| 1, 7 s | On the sofa, the dress on its hanger draped over her lap, talking to the camera: an open palm, pointing at it, feeling the fabric, a hand to her chest; looks down at it and back | `film_lib.shot_sit_talk`, medium, 50 mm |
| 2, 4.6 s | Stands up, holds the dress against herself, looks down, smooths it, turns side to side | `shot_stand_hold`, the camera tilts up with her |
| 3, 4 s | Wearing it: sets the belt, a turn of the hips each way so the skirt swings, a hand on her hip and a smile | `shot_wear_turn`, the camera eases back from medium to full |
| 4, 5 s | The catwalk in the dress toward the camera | bandai-2-walk-feminine-003 with humanize, the dolly |

- **No capture for sitting and talking.** The capture libraries here hold walks and a few gestures, nobody seated with
  a dress. So shots 1–3 are hand-keyed in `server/rig/film_lib.py`. Each shot is a set of key poses in the body's own
  space:
  - where the hips are, how the pelvis and spine turn;
  - where each palm is, which way the hand points and the palm faces, the elbow's side;
  - where the head looks.
- **From keys to frames.** The keys are splined (Catmull-Rom; a contact key holds) and solved per frame with two-bone
  IK on her skeleton. Half the hand's twist goes into the forearm. The hand turns 0.07 s after the arm. Seeded drift
  keeps nothing quite still. Then the same `humanize` every capture gets runs (breathing, shoulders, uneven sides,
  relaxed fingers), with the head left as keyed.
- **Hands.** The hand shapes are open, touch, point, grip and pinch, blended over the relaxed curl.
- **Sitting.** `sit_pose` puts the hip joints 0.1 of the leg above a 45 cm seat as its cushion gives 2.5 cm, the
  pelvis rolled back 14°, the feet flat on the floor ahead of the knees. The sofa is built from the pose, so her back
  meets the back cushion. Tested: the thighs rest on the seat and not in it, the knees are past its edge, and the knees
  bend 60–110°.
- **Talking.** `talk_face(seconds, fps, seed, speech, looks)` is a seeded speech rhythm, built from ARKit shapes:
  - syllables about 4.5 a second, each a viseme (open, e, o, u, m/b/p, f/v, s/t), rising and falling;
  - a stress or two a phrase, each with a brow lift and a small nod;
  - between phrases the mouth rests in a smile;
  - blinks every 2.6–4.2 s, often at a phrase's end;
  - the eyes and lids go down when she looks at the dress.
  Tested: deterministic for a seed, the mouth opens in syllables while she talks and rests in the pauses. There is no
  sound: the words are rhythm, not lip-sync to a voice.
- **The dress.** MakeHuman's CC0 system assets have no dress (casual suits, an elegant suit with a skirt, a sports
  suit), so `server/rig/haul_scene.py` builds one on her body:
  - the bodice is the base mesh's own tights helper over the torso (sleeveless, fitting any shape);
  - the skirt is an A-line, ring by ring, from the waist to 8 cm under the knee;
  - a dark belt band sits at the waist.
  Worn, the bodice is skinned like the body and the skirt to the pelvis, and a cloth simulation pinned at the waist
  swings it against her legs. Held, the same dress is flattened and hangs from a hanger in her left hand. Its skirt is
  sewn to the bodice by cloth sewing springs, and it drapes during a 36-frame pre-roll that is never shown.
- **Outfit.** For shots 1–2 she wears MakeHuman's `female_casualsuit01` (a T-shirt and jeans) from the system assets
  pack (CC0, makehumancommunity.org; credit kept here). Everything renders as clay.
- **Rendered on the Mac** (job 20261227-a33943, Eevee): 20.6 s, 494 frames, shots of 168, 110, 96 and 120 frames,
  rendered in 137, 110, 117 and 78 s.
  Judged against the motto:
  - **Hands and gestures.** These read best. The open palm, the point and the hand to the chest look meant.
  - **Sitting.** She sits on the seat and not in it.
  - **The dress.** Worn, the skirt swings on the turn and on the walk, and it reads as a dress.
  - **The talking face.** It moves in syllables. With no voice it reads as murmuring, not speech.
  - **The held dress.** It hangs as a column, gathered at its seam, more a bag than a dress. It doesn't lie across
    her lap, and the hand feeling the fabric touches it rather than lifting it.
  - **Hand-keyed motion.** Standing up and turning are smooth but evenly timed, missing the small weight shifts a
    capture has. The arms in the turn go out a little "ta-da".
  - **The model.** She is a bald clay mannequin from the front.

## Takes in the real pavilion, back and forth (2026-12-27)

The owner, of the first take down the room: *"completely fucked up. Look at the body, look at the composition... respect
the house. The house has dimensions you can find in the setup... start from way back and go up, and you can turn around
and go back again... The house is not infinity long."* Then, as a standing rule for every render: *"Check every step and
read it back. After each scene change, re-read the scene and check it: the room's size, her path inside the walls, the
camera framing her at two-thirds of the frame height. Then render. The endless corridor would have been caught that
way."* and *"Mesh-quality checks on Elin's body and dress before rendering: no surfaces cutting through each other, and
feet on the floor."*

### The read-back rule in the real pavilion

The rule and the shared module are above ("Read the scene back before rendering"); the locomotion work wrote
`server/scene/scene_checks.py` first and the pavilion takes reuse it. Thread's pavilion is a shell with glass, curtains
and furniture rather than named floor and wall boxes, so `render_walk.py` adds readers and checks for it to the same
module (`read_room_rays`, `read_boxes`, `read_extent`, `read_lowest`, `check_inside`, `check_waypoints`,
`check_sideways`, tested in `test_scene_checks.py`'s `RealPavilion`). It runs them after the scene is built and the cloth
is solved, writes `checks.json` (what was measured and every failure) beside the frames, prints `MUX check <name>
ok|FAILED`, and raises `SceneCheckFailed` instead of rendering (`checks_report_only: true` renders anyway for a
diagnosis; `checks_only: true` stops after the checks).

| Check | Read from the built scene | Pass |
|-|-|-|
| `room` | `read_room_rays`: rays to the shell's inner faces, going on through glass, curtains and furniture (along from the bathroom to the glass end, across, floor to ceiling) | 11.70 × 2.90 × 2.70 m inside (12 × 3.2 × 2.7 m outside, walls 0.15 m), ±3 cm; a ray that finds no wall is "open: an endless room" |
| `inside` | `read_boxes`: every mesh's box and every camera, in the room's frame | inside the walls, except the shell itself and the flat meadow under it |
| `waypoints` | the plan's waypoints against walls, partition and furniture | ≥ 0.6 m |
| `path` | her pelvis on every frame | inside the living room ≥ 0.45 m from its walls and the partition (`check_path`; she sways along the line, the waypoints carry the 0.6 m), and ≥ 0.25 m from any piece of furniture |
| `framing` | `read_extent` through the camera in use, every 12th frame | her height 60–70 % of the frame and all of her in it; a medium shot, her head's top at 80–97 % |
| `feet` | `read_soles` on every frame | `check_feet`: planted soles within 1 cm of the floor, none through it |
| `intersections` | `read_intersections` over the body, the dress and the belt, every second | `check_intersections`: nothing through anything by more than 1 cm past what overlaps at rest |

**Where the checks stand (local, 16 s, 2026-12-27).** The path is the locomotion agent's `walk_path` (motion
matching, its own turn-arounds) on the set's waypoints: hips 0.81–0.89 against the line at 0.85 (≤ 4 cm off), 0.30 m
from the coffee table at the closest, two turns of 177° and 175°. With it room, inside, waypoints, path, framing and
feet pass, and the body alone passes `intersections` (its armpit meets the chest by 0.8 cm at most). The calves no
longer cross: the provisional turn's pivot did that, the matched turns don't. Fixed in the dress on the way:

- **The waist.** The skirt's top rings and the belt now take the waist skin's own bone weights (the four nearest skin
  vertices), so the waist's twist in a turn no longer carries the bodice out through the skirt and the belt. The belt
  sits 12 mm outside the skirt. The bodice's lowest band lies 3 mm off the skin, inside the skirt's top.
- **The skirt.** It is a heavier shirting (bending 2.0, mass 0.3) with self-collision on, so it makes wide soft folds,
  not sharp ones that cross. A turn's stride had folded it through itself by 2–4 cm.
- **The rest baseline.** It is read before the cloth is solved (`read_rest_pairs`).

**Still failing: the shirt under the arm.** The sleeve's inside meets the bodice's side 1.0–1.6 cm deep, at chest
height on most sampled frames. Neither the arm's angle (12°, 17°) nor the shirt's distance from the skin there (8 mm,
then 1 mm) changed it. So it isn't the offset, and its cause is open. A frame at the start also has a calf through the
hem (2.1 cm) while the skirt settles. A take renders past these only with `anyway=1` (`render_anyway`), with
`checks.json` beside it.

### The path from the set

`server/rig/walk_path.py` reads the room from `fixtures/pavilion.json` (Thread's export): the inner walls, the bathroom
partition (its vertices, not a constant) and every piece of furniture's footprint (the rug excluded, it is walked on).
`plan()` searches the lines along the room for the longest run whose two ends are 0.6 m clear of everything and whose
whole length keeps her centre at least 0.3 m from anything; the far end stops short of the glass by at least 1 m. In
Thread's pavilion that is the aisle by the long glass, house z −0.85, from x −2.96 (0.6 m past the partition's
doorway) to x 3.59: 6.55 m, both ends exactly 0.6 m from the glass wall, the tightest point 0.33 m from the coffee
table's edge. The far end is 2.26 m short of the glass, not 1 m: the armchair (x 4.0–4.8), the tree and the curtains
leave no 0.6 m clearance nearer.

`follow()` walks it: the walk (bandai-2-walk-feminine-003 at 0.9) looped at its left heel strikes, its strides stretched
by up to ±15 % so each turn's far point lands on its waypoint, a 180° turn at each end, and back, for as long as the
take lasts. The turn is provisional (the locomotion work's motion-matching walk is the other engine, below):
bandai-2-turn-right-feminine-001's quarter turn (81° captured), its rotation amplified to 180° along the captured
turn's own timing, each planted foot pivoting where it stands, the steps shortened to 45 % at the apex and rebuilt so
she comes back 8 cm beside her way in. It takes 2.7 s (65 frames), 1.09 m deep, slowing from 1.13 m/s to 0.09 m/s
at the apex. A step that crosses past her midline is moved back to it (`cross_limit`), and the retarget keeps the
knees ≥ 13 cm apart (`knees_apart`, at most 3.5 cm moved) and the hands 5 cm further out from the hips than bare
skin needs (`skirt`, for the long skirt's flare), so they ride over the skirt. The feet go where the path puts them through the clip's `foot_shift`, which `clean_feet`
adds to each contact's anchor. A turning Bandai capture takes its rest pose from a straight walk by the same actor
(`rest_from`): the dataset's mean pose over a turning take twisted the pelvis 94° against the legs.

**The other engine, `path.engine: "locomotion"`.** The same waypoints go to `locomotion.walk_path` (motion matching,
docs/locomotion.md) with this body's leg; its database is the one `deploy/locomotion.sh --build` makes on the Mac. Run
locally on the pavilion's aisle for 16 s at 24 fps (database built from the same Bandai and CMU 69 takes): 1.30 m/s, a
0.77 m step, two turn-arounds (1.63 s, 180°; 2.0 s, 171°), the hips from x −2.93 to 3.58, but off the line by up to
20 cm into the room (y 0.65–0.90 against the line's 0.85), which brings her hips 0.16 m from the coffee table's edge
(0.22 m with the line moved 6 cm toward the glass). The `path` check (≥ 0.25 m from furniture) refuses that, so the
pavilion takes use the provisional engine until the walk holds its line within about 10 cm in a 0.9 m aisle.

### The cameras

Two cameras stand in the room and follow her (`pavilion_scene.follow_cameras`): A in the glass end's aisle looking down
the room, B by the partition looking toward the glass end, each 1.3 m above the floor. Each pans to keep her on its
third (shifted a sixth of the frame) and zooms so her height is 65 % of the frame, its lens smoothed; a held camera's
drift goes on top. The edit cuts to the camera farther from her when the one in use would need a lens wider than
22 mm (in a 12 m room no camera can hold her at two thirds of a 24 mm frame from closer than about 3 m), at least
1.5 s apart, with timeline markers bound to cameras. The medium shot is camera A alone framing 1.05 m of her (knees
up) while she walks toward it. The depth of field focuses on her chest (f/2.8).

### Materials

Poly Haven's CC0 photographs on Thread's geometry, matched to the bible's materials (`fixtures/pavilion_assets.json`,
fetched by `server/scene/fetch_assets.py` with pinned file hashes to the drive's `mux-cold/pavilion-assets/`; tinted
toward the bible's colours, box-projected at their real size). The sky is the grasslands_sunset HDRI turned so its sun
sits where Thread's sun is, clamped so the sun lamp lights the room.

| Thread's material | Poly Haven asset | Author | Licence |
|-|-|-|-|
| floor (oak) | oak_wood_planks | Dimitrios Savva | CC0 |
| lining, soffit, door, light oak (walls inside, joinery) | oak_veneer_01 | Jenelle van Heerden | CC0 |
| cladding, trim (corten) | rust_coarse_01 | Dimitrios Savva & Rico Cilliers | CC0 |
| frame, gutter (black steel) | blue_metal_plate (its detail, on black) | Rob Tuytel | CC0 |
| linen (curtains, sofa) | rough_linen | colormass & Rico Cilliers | CC0 |
| base (concrete foundation) | concrete_floor_02 | Rob Tuytel | CC0 |
| ground | leafy_grass | Charlotte Baglioni | CC0 |
| sky | grasslands_sunset (2k HDRI) | Dimitrios Savva & Jarod Guest | CC0 |

Poly Haven (polyhaven.com) asks for no attribution under CC0; it is given here anyway. The walk and the turn are
Bandai Namco Research Motion Dataset captures (CC BY-NC 4.0, `motion_lib.BANDAI_CREDIT`); the body, skin, hair,
brows and lashes are MakeHuman's CC0 assets.

### Running it

`./deploy/motion.sh --real catwalk [seconds=16] [samples=N] [seed=N]`: fetches what is missing to the drive (the turn
capture, the photographs), builds the walk and the turn, and renders four takes, each checked first: wide shaded and
paper (both cameras, 16 s), medium shaded and paper (frames 30–150). The shaded wide take keeps its passes (mask_,
shadow_, room.png, camera.json with each frame's camera, lens and the cuts). `--real haul` joins the haul's three
shots on the real sofa with the catwalk of the same look.

### The AI pass (not run)

For a take with follow cameras no still plate can be the room (the made-real plate is camera A's view of 19 Dec, held;
these cameras pan and zoom), so `ai_pass.py` uses the take's own render as the room:

```
python3 server/rig/ai_pass.py prepare TAKE - WORK        # layout.mp4 (the shaded take), first.png, request.json
python3 server/rig/ai_pass.py run BASE KEYFILE WORK      # video-hq-25 Layout-To-Render on mux; kept only with the AI label burned in
python3 server/rig/ai_pass.py comp TAKE WORK OUT.mp4     # our room on every frame, only her pixels (inside mask_) from the model
python3 server/rig/ai_pass.py comp TAKE WORK render OUT.mp4   # the same with our own frames: the preview before the model runs
```

TAKE is `~/.mux/motion/works/real-latest/shaded/frames`. A take from camera A held (the earlier catwalk mode,
`plate_check.py`) still uses the made-real plate as before.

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

| **RTMW + MotionBERT** (`rtmw-motionbert`, shipped 2026-12-27, the default) | Apache-2.0 code and weights; weights trained on research-only datasets (Sources and licences) | none (Human3.6M's 17 joints plus RTMW's 133 whole-body points) | No account, no login, no gate. 120 frames in about 20 s on the Mac's CPU (2D 19 s, lifting under 1 s). Below. |
| SAM 3D Body (Meta, 2025) | SAM License; checkpoints on Hugging Face are **gated** (an access request with Meta) | its own MHR body model | Not tried: the weights need the owner's request and approval. |

Plan: ship the MediaPipe baseline now, and do GVHMR next once the owner has registered and downloaded SMPL-X.
GVHMR's output (SMPL joint rotations plus a world root) maps onto `mux.motion/1` the same way CMU does, through a
bone map, with no new format.

## Video → motion, the rtmw-motionbert engine (2026-12-27)

The owner, 2026-12-27: learn walks from YouTube by *"mapping points onto the body"*, and *"we want to read the full
body"* (the arms looked wrong). The MediaPipe draft flattened a walk toward the camera (0.2 m of 3 m). This engine needs
no account and no licence gate; GVHMR and WHAM still wait on the owner's SMPL-X registration.

**Method** (`video_pose3d.py`, the arithmetic in `pose3d_lib.py`):

1. **2D, the whole body.** YOLOX finds people each frame and RTMW reads 133 points on the walker (body 17, feet 6,
   face 68, hands 21 each). One walker is followed by box overlap (IoU ≥ 0.2, else the nearest box within half its
   height); a walker gone for a second is picked afresh (the biggest box, weighted to the centre).
2. **Lifting.** COCO → Human3.6M's 17 joints (root = the hips' middle, thorax = the shoulders', the head's top above
   the ears) in MotionBERT's "pixel" units (half the picture's short side), RTMW's scores as confidence. MotionBERT
   reads 243-frame windows that overlap by 60 and cross-fade, each averaged with its mirror.
3. **Scale.** A leg's length doesn't change, so its size in the picture says how far away the walker is: metres per
   unit from the leg (hip → knee → ankle, median then mean over about a second). Lengths come out in a 0.85 m leg; the
   retarget rescales to the Performer's leg anyway.
4. **Upright.** "Up" for the body is the mean from the ankles' middle to the hips over the clip (a walk's feet are as
   far ahead as behind). MotionBERT leans a far, level-seen body back by 10–20°; this takes it out.
5. **The hips' path, by perspective.** Across the picture, the hips' place ÷ the pixels per metre (no lens needed);
   along the camera's axis, the lens's focal length ÷ the pixels per metre. The lens comes from the walk itself: the
   standing phases are counted (the lower ankle, 2 cm hysteresis, whole stances only, their middle half), and between
   the first and the last the walker took that many steps of 0.70 legs each (CMU's normal walk 35_01 and stylized
   142_18 both step 0.70 legs). A standing foot's own depth would give the lens too, and on synthetic walks it does
   (within 10 %), but MotionBERT gives a leg swinging toward the camera about half its depth, so that fit comes out
   about half: it is logged as `focal_fit` and not used. Seen from the side the lens isn't needed; the default is a
   50° lens.
6. **Which path.** `perspective` when the hips travel at least half as far as the steps say; `steps` (a straight walk
   the way the pelvis faces, at the steps' pace) when the camera kept the walker the same size (a zoom that follows);
   `contacts` (motion_lib walks the hips from the standing foot) with fewer than three stances.
7. **Hands, head, feet: the full body.** The index and little-finger knuckles come from RTMW's hand points (their
   depth from a 8.5 cm hand, on the side nearer the forearm; a wrist bent back past 100° is taken as a misread), so the
   wrist bends as seen. Each finger joint's bend comes from how short each finger's tip-to-knuckle chord is against its
   length (the four fingers' mean, smoothed, 12° where the hand is unclear) and goes into the clip as `curl`. The ears
   come from RTMW's ears when both are clear (depth from a 15 cm head, keeping the nose in front), so the head's turn is
   read from the face; heels and toes from RTMW's heel and big toe, their depth from the foot's length, pointing the way
   the body faces.
7a. **Only what can be read** (added after the first runway take crouched in its opening frames): a frame counts
   when the body from the head's top to the lower ankle fills at least 45 % of the picture's height and its 17 points
   score at least 2 on average (RTMW's scores run about 0–10, a clear joint 5; MotionBERT's confidence is the score
   ÷ 5). Unreadable frames at the start and the end are cut (never below 2 s), those inside are filled from their
   neighbours; `stats.cut` says how many source frames went at each end.
7b. **The legs of a walk** (the same take kicked a back foot up to the knee in four frames): the lower leg's depth is
   rebuilt from its length where the picture shows it shortened by more than 10 %, bending the knee backward (the
   lift gives a lower leg swinging back about half its depth); then on the 33 points, before the clip and its IK,
   each leg joint's offset from its parent is cleared of single-frame spikes (Hampel: ±3 frames, 3 scaled MADs),
   and when the clip is a walk (two or more steps) the thigh's swing in the body's sagittal plane is held to 35°
   forward and 25° back and the knee's bend to 65° (Perry & Burnfield's walking ranges: about 30° and 60–65°); the
   lower leg is folded down about the knee, the foot with it; the thigh's swing out to the side is held to 12° (across,
   15°: a catwalk crosses one foot in front of the other), and an ankle more than 0.2 legs (about 17 cm) above the
   standing one is let down, the knee straightened first, then the hip. `stats.legs {spikes, hip_held, knee_held,
   side_held, lift_held}` counts what was changed. `MUX_POSE3D_KNEE=0` turns the depth rebuild off.
7c. **Steps when the lift keeps both feet down.** Stances are read from the lift's ankle heights (2 cm hysteresis);
   when that finds fewer than three, with 0.8 cm; then from the picture (the lower foot in it stands); then from which
   foot is ahead in the lift (the sign of its depth survives where its size doesn't). `stats.stances` says what each
   reading found. The perspective path is kept only when it goes one way: a path whose way there is more than 1.5 times
   its net travel is a zoom or a cut, and the clip walks at the steps' pace instead.
8. **The clip.** The 33 MediaPipe-style points go through `motion_lib.clip_from_landmarks` like MediaPipe's, then the
   chosen path and the curl are put on, then the same retarget (with the walks agent's relax_arms and humanize; a clip
   with its own curl keeps it instead of humanize's fingers).

**`curl` in `mux.motion/1`** (optional, backward compatible): `{l: [deg…], r: [deg…]}`, each hand's finger-joint bend per
frame (0–90). `check_clip` checks it, `cut` and the scene server's `retime` carry it, and `retarget` bends the fingers by
it. Clips without it play as before.

**Measured** (`./deploy/pose3d.sh --learn-test`, job 20261227-1fb205 on the Mac: cmu-142_18 rendered with Eevee on Elin,
5 s, 1344x768, a still camera 3.8 m past the walk's end (front) or 6.8 m to her left (side), learned back by each engine
and compared with the capture's clip; lengths in the capture's scale; truth: 2.98 m, stride 1.13 m, knee range 74°):

| View | Engine | Travel | Stride | Knee range | Mean joint error | Upper arm / forearm / hand direction | Shoulder / elbow / wrist (local) | Thigh / shin direction |
|-|-|-|-|-|-|-|-|-|
| front | MediaPipe | 0.11 m (4 %) | 0.10 m | 27° | 29.8° | 14.5° / 23.6° / 53.8° | 33.0° / 23.5° / 61.0° | 20.3° / 11.6° |
| front | rtmw-motionbert | **2.64 m (89 %)** | 1.08 m | 53° | 25.0° | 14.9° / 15.4° / 28.9° | 41.1° / 28.1° / 28.4° | 16.6° / 13.7° |
| side | MediaPipe | 1.48 m (50 %; a person in 73 of 120 frames) | 0.90 m | 43° | 32.2° | 18.6° / 33.2° / 68.6° | 40.7° / 50.5° / 51.0° | 15.3° / 21.1° |
| side | rtmw-motionbert | **2.74 m (92 %)** | 1.06 m | 62° | 21.9° | 22.8° / 17.7° / 18.4° | 40.3° / 23.2° / 16.2° | 8.3° / 10.0° |

After the readable-frames cut and the walk-aware legs (job 20261227-808144; compared from the first frame kept: the
front take cuts its first 25 frames, where she is under 45 % of the picture, the side take 6):

| View | Engine | Travel | Stride | Knee range | Mean joint error | Upper arm / forearm / hand direction | Shoulder / elbow / wrist (local) | Thigh / shin direction |
|-|-|-|-|-|-|-|-|-|
| front | rtmw-motionbert | 1.97 m of 2.43 (81 %) | 1.03 of 1.14 m | 40° of 81° | 25.4° | 15.8° / 17.0° / 28.9° | 42.7° / 31.5° / 28.7° | 16.4° / 11.2° |
| side | rtmw-motionbert | 2.69 m of 2.91 (93 %) | 0.71 of 1.13 m | 52° of 77° | 22.5° | 21.8° / 19.3° / 19.5° | 39.4° / 21.6° / 16.1° | 9.2° / 13.3° |

Honest: on our own clean renders the legs filter costs a little (the knees bend less, 40° and 52° against 53° and 62°
before; on the side take the hip was held in 33 frames and 30 frames of a walker at 45 % of the picture were filled);
what it buys is on real video, where it took out the crouch, the kicks and the leg flung out (below). The knee's
depth stays the weak part: the lift gives a lower leg swinging back about half its depth.

- Toward the camera the travel is within 11 % of the truth (the goal was 20 %; MediaPipe got 4 %), from the side within
  8 %. The lens from the steps came out 1,668 px against the true 1,307 px; four steps were counted where the capture
  took about five, and the two errors partly cancel. A walk with steps much shorter or longer than 0.70 legs (a
  shuffle, a lunge) travels as far off as its steps are.
- Hands and wrists: the hand's direction error halves (front 54° → 29°, side 69° → 18°) with RTMW's hand points.
- Knees: 53–62° of the true 74°. MotionBERT's depth for a leg swinging toward the camera is about half the truth;
  rebuilding the legs' depth from bone length (`MUX_POSE3D_DEPTH_FIX=1`) did not help on the front render (knee 48°,
  travel 83 %), so it is off.
- The shoulder's local error (about 40° for both engines) is mostly the clavicle: a learned clavicle runs straight
  from the shoulders' middle to the shoulder, CMU's angles up. The upper arm's direction in the world is within 15–23°.
- **Real runway videos.** Three picks from `--yt-pick` (queries "runway walk front view model", "fashion week runway
  show full", "model catwalk walking towards camera"; three different videos, kept only as a private list on the Mac;
  each video deleted after its scan and again after learning; only counts logged). Rendered on Elin's fitted body with
  relax_arms and humanize, 5 s, the walk centred in the room and started 3.5 m further in so the sofa and table stay
  small behind her.
  - *Pick 1* (job 20261227-8c7582): the first take (job 20261227-81d2cb) crouched in its first frames and kicked a
    foot to knee or hip height in four more. Now: 10 far frames cut, 13 spikes cleared, and in many frames the legs
    held (knee 45, hip 16, side 76, foot let down 46 of 220 leg-frames: the source's crossing legs read poorly); the
    perspective path doubled back by 2 m (a zoom), so she walks at the steps' pace, 4.2 m. No crouch, no kick, no leg
    flung out; crossing catwalk steps, arms by the sides, relaxed hands. Still off: in the first three frames her hips
    face 40° to her right while she walks straight on, and in one her left hand rests on the front of her thigh.
  - *Pick 2* (job 20261227-4212ab): the best. 7 stances, the camera followed her (steps' pace, 5.2 m in 4.7 s); only
    the side limit touched her crossing steps. A model's walk: crossing steps, a steady head, arms swinging close, relaxed hands. Reads human.
  - *Pick 3* (job 20261227-36d6ae): not a walk. Every reading found one stance in 5 s (the feet pass each other
    once): the stretch was a camera closing in on a model nearly standing. She shifts her weight in place (0.5 m); kept
    only as a check that the learner doesn't invent steps. `pose3d_scan.py` should require steps, not only growth.
- The sheet (truth, then each learned walk on Elin): the front-learned walk reads as a walk with the arms swinging by
  the sides; the head now and then rolls to one side for a few frames; the side-learned walk leans and twists more.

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
