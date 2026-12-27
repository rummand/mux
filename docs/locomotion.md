# Locomotion: walking a given path inside a room

The owner, 2026-12-27, on the hand-made and video-learned walkthroughs: *"Really need to figure out a library for this.
What you're doing is so messed up... respect the house... you can start from way back and go up, and you can turn around
and go back again. The house is not infinity long."* `walk_path` makes a walk that follows waypoints inside a bounded
room: it walks each leg, slows, turns around and walks back, for as long as asked.

- Code: `server/rig/locomotion.py` (`walk_path`, the database, the controller, the measures), `server/rig/locomotion_viz.py`
  (the top-down trace), `server/rig/render_path.py` (Blender: the walk on the Performer in a plain room, checked, then
  rendered), `server/scene/scene_checks.py` (the shared read-back checks, below).
- On the Mac: `./deploy/locomotion.sh --fetch`, `--build`, `--test`, `--prove [12|34|both]`.
- Tests: `server/rig/test_locomotion.py`, `server/scene/test_scene_checks.py`.

## What was weighed (2026-12-27)

What we wanted: a path or waypoints in, real turns, joint rotations out (mux.motion/1, then BVH or the Performer), no
SMPL body model behind a registration wall, and it must run on the Mac Studio (M3 Ultra, Apple Silicon: MPS, CPU or
MLX, no CUDA).

| Method | Takes a path? | Turns | Output | Runs on the Mac? | Code licence | Data / weights licence |
|-|-|-|-|-|-|-|
| **Motion matching** (Clavet 2016; Holden's `orangeduck/Motion-Matching`) | yes: a future trajectory every few frames | as good as the database's turns | the database's own skeleton, rotations | yes, CPU, any language | MIT, © 2021 Daniel Holden | his demo uses LaFAN1 (CC BY-NC-ND 4.0, see below); **we use Bandai Namco + CMU** |
| Learned Motion Matching (Holden et al. 2020) | yes | same | rotations | yes (small nets) | MIT (same repo) | trained on LaFAN1: same ND problem |
| CAMDM (Chen et al., SIGGRAPH 2024; `AIGAnimation/CAMDM`) | yes: trajectory + style, autoregressive diffusion | good | rotations (Mixamo skeleton) | the README says it runs on Apple Silicon MacBooks | Apache-2.0 (Python), GPL-3.0 (Unity part) | trained on 100STYLE (CC BY 4.0): one male performer, no feminine style; the pretrained model ships only inside a Windows Unity build (ONNX) |
| OmniControl (Xie et al., ICLR 2024; `neu-vi/OmniControl`) | yes: any joint's positions over time | yes | joint positions (HumanML3D's 22 joints), rotations need IK | slow on MPS (diffusion, 1000 steps) | MIT, © 2022 Yiming Xie | needs HumanML3D (built from AMASS, registration) and SMPL for its text side |
| GMD (Karunratanakul et al., ICCV 2023; `korrawe/guided-motion-diffusion`) | yes: root trajectory / keyframes | yes | joint positions | slow on MPS | MIT | HumanML3D/AMASS, SMPL scripts |
| MaskedMimic / ProtoMotions (NVIDIA) | yes: physics controller tracks a path | the best of these (simulated) | a simulated SMPL humanoid | **no**: Isaac Gym / Isaac Lab need an NVIDIA GPU | not read (the LICENSE fetch failed) | AMASS + SMPL |
| HY-Motion 1.0 (Tencent, 2025-12) | **no**: text in | — | SMPL-H | heavy (billion-parameter DiT, CUDA) | Tencent HY-Motion community licence: excludes the EU, UK and South Korea (allowed by the owner's rule) | same |
| MoMask (Guo et al., CVPR 2024) | no: text in | — | positions | MPS possible | MIT, © 2023 Chuan Guo | HumanML3D/AMASS, SMPL |
| PriorMDM (Shafir et al., ICLR 2024) | partly (root control fine-tune) | weak | positions | slow | MIT, © 2022 Guy Tevet | HumanML3D/AMASS, SMPL |
| 2025 leads: UniMoGen (arXiv 2505.21837), MotionPersona (arXiv 2506.00173) | yes | — | — | — | no code seen; MotionPersona's "will be available" | — |

**LaFAN1's ND.** CC BY-NC-ND 4.0 lets us use it non-commercially (the owner's rule covers NC) but forbids *sharing
adapted material*: a motion-matched walk built from LaFAN1 frames, retargeted onto Elin and rendered into a film we show,
is adapted material shared. The owner's rule waives non-commercial, research-only and territory limits, not
no-derivatives, so LaFAN1, and Learned Motion Matching's LaFAN1 weights, stay out. This is the owner's call if they want
it otherwise.

**Choice: motion matching, our own implementation, over Bandai Namco's feminine walks and turns and CMU subject 69's
turn-arounds.** It takes the path directly, its output is real capture (no diffusion artefacts, no SMPL), it runs on the
CPU in about a second for 12 s of walking, and its data's licences allow a shared film with credit. Its quality is
bounded by its database: Bandai's walk-turns are 90° turns at a steady pace, so the turn-arounds come from CMU 69 (a man
walking and turning around, repeatedly), levelled and down-weighted so the feminine walk leads everywhere else.

**Fallback: OmniControl** (MIT): give it the same path as the pelvis's positions; it needs HumanML3D's statistics and
its checkpoint, gives positions only (IK to rotations through `pose3d_lib`), and is slow on MPS. Not installed yet.

## Licences of what is used

- **Bandai Namco Research Motion Dataset** (dataset-2: `walk_feminine` 1–12, `walk-turn-left/right_feminine` 1–8, and
  the `normal` set): CC BY-NC 4.0. Non-commercial, derivatives allowed, credit required: "Bandai Namco Research Motion
  Dataset (Bandai Namco Research Inc., 2022), github.com/BandaiNamcoResearchInc/Bandai-Namco-Research-Motiondataset;
  Kobayashi et al., 2023". Its LICENSE is copied beside the takes on the drive and in `~/.mux/motion/locomotion/src`.
- **CMU Graphics Lab Motion Capture Database**, subject 69 (69_06–69_15, "walk and turn (repeated)", "walk, turn in
  place"), BVH by B. Hahne (cgspeed): free for any use; credit "The data used in this project was obtained from
  mocap.cs.cmu.edu. The database was created with funding from NSF EIA-0196217."
- **orangeduck/Motion-Matching** (the method, re-implemented in Python, no code copied): MIT, © 2021 Daniel Holden.

Every `walk_path` clip carries these credits in `source.credit`. A film that uses one is non-commercial (Bandai's NC):
if Thread charges for it, raise it with the owner first.

## How walk_path works

`walk_path(waypoints, style="feminine", speed=None, seconds=None, fps=30, leg_m=0.85, turn="auto", loop=True)` → a
mux.motion/1 clip in room metres (Blender axes: x along the room, y across, z up). Make it with the target body's own
leg (`leg_m=Target(rest).leg`), because `retarget` scales the root by leg ratio; `render_path` does, and fails a clip
made for another leg.

- **Database** (`build_db`): every frame of every take, in its own root frame, with a 27-number feature: the root's
  future positions and facings at +10/20/30 frames, both heels' positions and velocities, the hips' velocity; each group
  normalised and weighted. CMU frames pay a cost of 0.6, so the feminine walk wins wherever it can.
- **Controller** (`Course`): an intent walks the path at the asked speed, slows at 0.9 m/s² into a turn-around (a
  waypoint where the path doubles back by more than 120°), turns at 200°/s starting 0.45 m before the point, rounds
  ordinary corners within 0.5 m, and pulls her back to the line (8 cm/s at most). With `loop` and `seconds` it walks the
  waypoints back and forth until the time is used.
- **Search** every 4 frames: the best frame for the query; staying costs the current frame's own cost and a jump must
  win by 0.4 (otherwise the walk chatters between takes). A jump is blended out over 0.3 s (inertialization).
- **Onto the path** (`_onto_path`): the matched walk drifts up to 16–20 cm off the line where takes join; the whole
  walk (hips and feet together) is moved back by its slow drift, smoothed over ±0.35 s so the hips' sway with each step
  stays. The shift moves a planted foot by at most ~10–15 cm/s, which clean_feet holds still. The clip's `walk` reports
  `off_path_before_m`, `off_path_max_m` (target ≤ 0.05) and `shift_speed_max_cm_s`.
- **The clip** asks `retarget` to plant (`plant_feet`), and carries `arm_hang_deg`/`arm_min_deg`, `thigh_gap` and
  `hip_flesh` for this body (below). Its `walk` holds the measures.

### What retarget does for a walk_path clip (motion_lib)

The steps exist for any clip but only `walk_path`'s ask for them; every other clip retargets as before.

- `planted_flags`: a heel or toe is planted within 3 cm of the height *that point* stands at and under 0.3 m/s.
- `_drop_for_reach`: where a heel-planted ankle is out of the leg's reach, the hips go down that much (smoothed; about
  1–2 cm on Elin).
- `clean_feet` with `plant_feet`: a planted foot is held where it landed, flat when the whole foot is down, its sole's
  lowest point exactly on the floor (the body's own sole: render_path reads every foot vertex within 4 cm of the floor
  with its skin weights over calf, foot and toes), and a toe-only foot out of reach turns heel-up about the toe joint
  until the ankle reaches. The knee's IK pole always points forward (`_knee_forward`): a source knee a few degrees past
  straight had made the solve bend it backwards.
- `thighs_apart`: where the inner thighs come closer than 90 % of their standing gap (a crossing step, a pivot), the leg
  in the air turns out just enough, held through each contact; a second pass after clean_feet turns only a leg in the
  air (a pivot pins the standing foot while the hips turn and brings the thighs together).
- `relax_arms(hang_min=7°)`, `clear_arms(flesh=0.095)`: the arms hang at least 7° out (MakeHuman's armpit pressed 1 cm
  into the chest closer in) and hands miss her hips.
- `floor_last`: after the joint limits and humanize, any sole point under the floor lifts its leg.

## The read-back rule (owner, 2026-12-27)

*"Check every step and read it back. After each scene change, re-read the scene and check it: the room's size, her path
inside the walls, the camera framing her at two-thirds of the frame height. Then render. The endless corridor would have
been caught that way."* and *"Mesh-quality checks on Elin's body and dress before rendering: no surfaces cutting through
each other, and feet on the floor."* `render_path.py` reads the built scene back through `server/scene/scene_checks.py`
and renders nothing if a check fails (`render_anyway: true` overrides, for a look at a failure only). docs/motion.md has
the rule for every renderer.

## Measured (local, Elin's macros, 2026-12-27)

Path x −3.2 → 5.0 at y −0.3 (the pavilion's plan z 0.3) in a 12 × 3.2 × 2.7 m room, partition at x −3.8.

| | 12 s | 34 s (back and forth twice) |
|-|-|-|
| walking speed | 1.24 m/s | 1.25 m/s |
| step length (heel strike to the other foot's) | 0.71 m | 0.70 m |
| cadence | 105 / min | 102 / min |
| turn-arounds | 1: 1.63 s, 178° | 4: 1.70, 1.80, 1.73, 2.00 s; 171–179° |
| x range of the hips | −3.18 … 4.96 | −3.18 … 4.96 (0.62 m clear of the partition) |
| off the line (hips, every frame) | 0.16 m before `_onto_path`, 0.032 m after | 0.16 → 0.032 m |
| pavilion aisle (x −2.96 → 3.59, 20 s, two turns) | 0.086 → 0.035 m off the line; all checks ok | |
| planted foot speed after retarget (worst; frames over 3 cm/s) | heel 1.9, toe 2.0 cm/s; 0 of 253 | heel 0.5, toe 3.9 cm/s; 1 of 804 |
| soles while planted | −0.03 … +0.86 cm | −0.15 … +0.86 cm |
| scene checks | room, path, framing (0.62–0.69), feet, intersections: all ok | all ok (framing 0.61–0.68 on 68 frames) |

Before the planting work the same walk failed the checks: soles 2.4 cm through the floor and 5.8 cm above it while
planted, the armpit cut 1.0–1.5 cm into the chest and the inner thighs 1.8 cm into each other.

## Flaws left

- The turn-arounds are a man's (CMU 69), levelled and blended in; they read as a practical pivot, not a model's turn.
  Bandai has no 180° turn. A feminine turn-around take would fix it at the source.
- In a pivot the leg in the air can swing out up to ~18° to clear the standing thigh; it reads as a wide step.
- Most toe-offs are heel-up toe-only contacts; the right heel of the Bandai takes plants less often than the left.
- The skin creases at MakeHuman's shoulder (within 8 faces) are reported, not failed: a property of the mesh, not of
  the pose.
- OmniControl, the fallback, is not installed.
