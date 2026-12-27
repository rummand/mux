# Body fit and shaped bodies (Thread's body sculpt and fit)

Thread's proposal "Body sculpting and fitting from reference images" (26 December 2026; owner: *"Build the proposal"*).
mux's side: fit MakeHuman's dials to one to four photos of a character, and export the Performer body shaped by those
dials with live morphs for Thread's Body panel. Every body is an adult: MakeHuman's age dial has a hard floor at
0.34375 (18 years), refused, never clamped.

## What runs where

| Piece | File | Runs in |
|---|---|---|
| MakeHuman as numpy: base mesh, macro and measurement targets, joint cubes, skinning, tape measures | `server/rig/body_model.py` | any Python with numpy |
| Check of that against MPFB in Blender | `server/rig/check_body_model.py`, `deploy/body-fit.sh --check` | Blender 5.3 + MPFB 2 |
| Outline and joints of the person in each photo | `server/rig/body_detect.py` | `~/.mux/body-fit-venv` |
| Dial search, overlays, measurements | `server/rig/fit_body.py` | `~/.mux/body-fit-venv` |
| Shaped body GLB with live morphs | `server/rig/export_body.py`, `deploy/face-rig.sh --export-body` | Blender 5.3 + MPFB 2 |
| Contract checks for the routes | `server/rig/body_fit_lib.py` | the scene server (phase 2) |
| Tests (no Blender) | `server/rig/test_body_fit.py` | `python3 server/rig/test_body_fit.py` |

`body_model.py` reads MakeHuman's own CC0 data where MPFB keeps it on the Mac
(`~/Library/Application Support/Blender/5.3/extensions/blender_org/mpfb/data`, or `$MPFB_DATA`) and contains no MPFB
code: the macro interpolation is written from MakeHuman's data file `macrodetails/macro.json`. `--check` compares it
with MPFB on the Mac: the target stack is identical (weight difference 0.0000) and vertices and joints agree to
0.08 mm on three bodies (2026-12-26). The search runs on it because a shape costs ~1 ms in numpy against seconds per
human in Blender.

## Method (phase 0)

1. **Outline**: BiRefNet (general) through rembg, the biggest blob kept.
2. **Joints**: RTMW whole-body (COCO-WholeBody, 133 points; the 23 body and feet points are used) with a YOLOX person
   detector, through rtmlib on onnxruntime. A point counts when its score is above 3 (RTMW's scores are not 0..1) and
   it is not on the frame's edge (a waist-up still invents knees at the bottom edge).
3. **Pose**: the rig (game_engine skeleton) is posed like the photo: upper and lower arms, thighs, calves and the
   spine aim along the photo's 2-D limb directions; depth from foreshortening, capped per limb (35 % of the bone for
   upper arms, 45 % for legs, free for forearms) so a limb can't hide a wrong length by tilting away. The whole body is
   turned by a yaw found per photo by a scan (a prior from the face: the nose against the ears' midpoint, ±25°).
4. **Camera**: weak perspective (scale and shift) solved by weighted least squares from the joints. Detector hips sit
   outside the rig's hip joints, so hip x counts 0.3; ears and toes are loose landmarks.
5. **Outline score, clothes aware**: above the photo's hip line, intersection over union of the rig's projected
   outline (all body triangles rasterised with OpenCV) and the photo's; below it (a long dress), only the share of rig
   pixels outside the photo's outline counts: the legs must fit inside the skirt, the skirt's width says nothing.
6. **Search**: Nelder–Mead in a logistic map of the bounds, first the 8 macros from two starts (the hinted body and
   MakeHuman's neutral one; the landscape is flat with more than one valley), then macros and 8 measurement targets
   together, the yaws again, and a polish. Loss per photo: (joint error / 1.2 % of height)² + (1 − IoU) / 0.04 +
   outside / 0.04, photos weighted (main still 1.0); priors keep age near `age_years`, bust dials near the start (a
   shirt hides them) and targets near 0.
7. **Height** can't be seen in a photo (the scale is free): it comes from `hints.height_cm` as a strong prior.
   **Age** is a prior from `hints.age_years` (default 25), bounded below at 18; a fit that lands at the floor is refused.
8. **Measurements** on the rest-pose (A-pose) body: height = crown to sole; shoulders = breadth of the non-arm
   vertices at the shoulder joints' height (skin weight decides what is arm); chest = largest girth between 62 and 86 %
   of the way from the hip joints to the shoulder joints; waist = smallest girth between 25 and 55 %; hips = largest
   girth from 18 % below the hip joints to 12 % above (thighs included, as a tape would go); inseam = crotch to floor.
   A girth is the perimeter of the convex hull of a 1.2 cm slab (a tape bridges hollows). Thread's own readings use
   other definitions; see the cross-check below.

## The gate: Elin from her three stills (2026-12-26, on the Mac)

Elin is an invented adult character of Thread's. Stills: the walk toward the camera (full body, long black dress, the
main one), the meadow walk (three-quarter, full body) and the window (waist up, turned). Crops of 375×640, 334×520 and
529×600 went to the Mac's inbox as JPEG through the job environment and were deleted when the job ended. Hints:
height 176 cm, age 25, European, the hand-shaped catwalk body (`walk_elin.json`) as the first start; weights walk 1.0,
meadow 0.7, window 0.4.

| Still | Yaw | IoU above hips (start → fit) | IoU whole | Joints, % of height (px) | Rig outside the skirt |
|---|---|---|---|---|---|
| walk | −12° | 0.919 → **0.926** | 0.73 | 1.15 → **0.97** % (5.6 px) | 0.6 % |
| meadow | −24° | 0.864 → **0.884** | 0.65 | 1.54 → **1.43** % (6.4 px) | 4.2 % |
| window | +32° | 0.809 → **0.827** | 0.83 | 0.90 → **0.88** % (12.8 px; 10 joints) | — |

Search: 2,199 evaluations in 97 s. Detection: models load in 49 s, then 7–11 s a photo (BiRefNet on CPU).

**Elin's fitted dials**: gender 0.003, age 0.51 (26 years), muscle 0.578, weight 0.608, height 0.622, proportions
0.613, cupsize 0.484, firmness 0.66, European 1.0; targets shoulders −0.013, waist +0.028, hips +0.007, upper leg
length +0.03, lower leg length −0.081, upper arm length −0.018, lower arm length +0.025, neck height +0.025.

**Measurements**: height 175.9 cm (the hint), shoulders 38.1, chest 93.0, waist 66.9, hips 101.5, inseam 83.5 cm.

**Honest reading.** Above the hips the rig's outline matches 0.93 / 0.88 / 0.83 and the joints sit within 1–1.4 % of
her height (about 2 cm). That is close for proportions: shoulders, arm and leg lengths, torso, the belted waist. It
does not see her body under the dress: hips (101.5) and inseam rest on the joints and the "legs inside the skirt"
rule, and chest and waist include the shirt's ease, so they read a little large. The dial landscape is flat: the
search moved the hand-shaped body only a little (the IoU gained 0.01–0.02), and from MakeHuman's neutral start it
ended at a higher loss (9.44 against 9.07), which is why it starts from two places and keeps the better. Runs from different starts (here and on a development copy) land on different dials, muscle 0.37–0.58 and proportions 0.61–0.84, but on the same measurements within about 2 cm: the photos pin the proportions, not which dial makes them. The IoU of
the whole outline (0.65–0.73) is low because of the skirt and the bag, by design. Pinholes in the rig's outline are
sub-pixel triangles at the working size (320 px) and are closed before scoring. One finding: the hand-shaped catwalk
body (`walk_elin.json`, height dial 0.78) is **199.8 cm** tall; at 176 cm the height dial is 0.622.

Overlays (kept out of the repo, the photos are Thread's): the photo with the rig's outline (yellow), the photo's
joints (red) and the rig's (yellow) joined by a white line, and the hip line; the side-by-side puts a clay render of
the fitted rig from the photo's camera beside the photo.

## Shaped body GLB (phase 1): `face-rig.sh --export-body`

`./deploy/face-rig.sh --export-body job.json`, or the job as the env `BODY_JOB`: `{macros?, targets?, dials?}`
(`dials` defaults to true when macros or targets are given; `BODY_NO_B64=1` skips the base64 copy in the log). Without
a job it exports the plain body as before. The GLB keeps the game_engine skeleton (53 bones), the skin weights and the
52 ARKit face units, and adds, on **every mesh** (body, eyes, brows, lashes, teeth, tongue; proxies follow by their own
mhclo binding, checked to 0.000 mm against MPFB's placement):

- `dial:<name>`: the shape with that dial at its top (1.0), as a delta from the exported body;
  `dial:<name>:min`: the shape at its bottom (0.0). Names as Thread uses them: `sex`, `age`, `height`, `weight`,
  `muscle`, `proportions`, `bustSize`, `firmness` (MakeHuman's gender, age, height, weight, muscle, proportions,
  cupsize, firmness).
- **`dial:age:min` is the 18-year body (age 0.34375), not age 0**: nothing in the file makes a child. Thread drives it
  with weight (0.5 − age) / (0.5 − 0.34375) between 18 and 25 years.
- `dial:african|asian|european`: the mix all that way; `…:min`: the mix without it (the others keep their ratio).
- `target:<handle>` (+1) and `target:<handle>:min` (−1) for `shoulders`, `chest`, `waist`, `hips`, `thighs`, `calves`,
  `upperArms`, `neck`: MakeHuman's measurement targets (`measure-shoulder-dist`, `measure-bust-circ`,
  `measure-waist-circ`, `measure-hips-circ`, `measure-thigh-circ`, `measure-calf-circ`, `measure-upperarm-circ`,
  `measure-neck-circ`).
- **Lengths** (2026-12-27): `target:upperLegLength`, `target:lowerLegLength`, `target:upperArmLength`,
  `target:lowerArmLength`, `target:neckHeight`, each +1 and `:min` −1 (`measure-upperleg-height`,
  `measure-lowerleg-height`, `measure-upperarm-length`, `measure-lowerarm-length`, `measure-neck-height`). With them all
  8 of the fit's targets (`FIT_TARGETS`) and the 8 handles are live: 48 morphs on every mesh.

### Joint offsets: `mux.joint_deltas` (scene extras)

A length morph (and `dial:height`, `dial:age`, `dial:proportions`, …) changes bone lengths, so the skeleton must move
with it. The GLB's default scene carries, per morph, where each bone's **head** goes at morph weight 1:

```json
"scenes": [{ "nodes": [...], "extras": {
  "mux.joint_deltas": {
    "target:upperLegLength": { "calf_l": [dx, dy, dz], "calf_r": [...], "foot_l": [...], ... },
    "target:upperLegLength:min": { ... },
    "dial:height": { ... }, ...
  },
  "mux.joint_deltas_info": { "space": "glTF (y up, metres)", "of": "bone heads, rest pose",
                             "per": "morph weight 1 (linear between)", "omitted": "bones that move under 0.05 mm", "bones": 53 }
}}]
```

- Every morph in the file has an entry (dials, races, girths and lengths); a bone that moves less than 0.05 mm is left
  out (read a missing bone as [0, 0, 0]). Bone names are the skin's joint names (the game_engine rig's 53 bones).
- Values are offsets in the GLB's own space (metres, y up, the same frame as the mesh and the rest-pose joints), not
  in each bone's local frame. A joint is a mean of MakeHuman vertices, so it is **exactly linear** in the morph
  weight and offsets add across morphs: rest head of bone b = file head + Σ wᵢ · deltaᵢ[b]. Thread sets the bones'
  rest positions from that, recomputes the inverse bind matrices and rebinds, as it does for the dials.
- Tails are the children's heads (the leaf bones' tails move with their heads' bone).
- The length morphs move the feet too (the mesh's origin is MakeHuman's, near the hips): `target:lowerLegLength` puts
  the feet lower, and `Root`'s offset says by how much; re-ground with it if the body should stand on the floor.
- Checked in Blender at export: with each length morph (and `dial:height`) at 1, MPFB's own rig fitting
  (`RigService.refit_existing_armature` on the shaped mesh) puts every bone head where the offsets say; the deploy
  log prints the largest difference per morph (`joint check …`). Measured on the Mac (2026-12-27, the default body and
  Elin's): every bone head within **0.01 mm** for all five length morphs and `dial:height`, while the morphs move the
  bones by up to 10.4 cm (`target:upperLegLength`: calves, feet and balls −103.7 mm in y and ±25.9 mm in x, `Root`
  −93.3 mm), 4.9 cm (`target:upperArmLength`: the hands and fingers), 6.5 cm (`target:lowerArmLength`) and 3.0 cm
  (`target:neckHeight`: the head only).
- Re-exported 2026-12-27: default body 7,176,024 bytes (3.3 MB gzipped), Elin's 7,184,580 bytes; 48 morphs on each of
  the 6 meshes; the joint table is 41 kB of JSON in the GLB's JSON chunk.

### The weight dial's range

Thread measured `dial:weight`'s largest single-vertex move at 2.1 cm. `check_body_model.py` checks a weight 1.0 body
from the numpy model against MPFB's at weight 1.0 (and 0.0): the same target stack, vertices within 0.04 mm. MPFB's own
largest move from the default body is **2.12 cm** at weight 1.0 (a belly vertex; mean 0.15 cm, 95th percentile 0.88
cm) and 1.97 cm at 0.0, exactly what the numpy model gives. So 2.1 cm is MakeHuman's own range for the weight dial at a
middle muscle: it changes the waist from 64.1 to 73.0 cm and the hips from 93.9 to 100.8 cm (62.2 and 87.7 at 0.0), not
more. A heavier body needs the girth handles (`target:waist`, `target:hips`, …) or muscle with weight.

A morph is the exact MakeHuman shape at its end; between, it is linear. MakeHuman's macros are piecewise linear with
cross terms (the weight targets differ by sex and age), so moving two dials at once is a close approximation, and
re-exporting with the chosen dials gives the exact body. The bones in the file sit at the exported body's joints;
Thread moves them to the shaped joints and rebinds.

Measured on the Mac (2026-12-26, default body, `{"dials": true}`): 38 morphs on each of the 6 meshes (body 13,380
vertices: 52 ARKit + 38), **6.4 MB GLB, 3.2 MB gzipped**; the whole job took 7.6 s. Default-body measurements by the definitions above:
height 165.9, shoulders 36.0, chest 91.1, waist 64.1, hips 93.9, inseam 78.0 cm. Thread's readings of the same body:
165.9, 41.9, 88.7, 69.4, 94.5, 77.1: height agrees; shoulders differ by definition (Thread's includes the deltoids;
here arm-weighted vertices are left out, closer to the bony breadth); chest/waist are taken at different heights (here
the largest bust girth and the narrowest waist); hips and inseam agree within 1 cm.

## Routes for Thread (phase 2, built 2026-12-27)

On the scene server (`server/scene/scene_server.py`, jobs `bodyfit` and `body` in the same queue, memory gate and
watchdog as renders), routed by the gateway on `scene-render` like performances: no new model or tenant grant; a
tenant with `scene-render` may call them. Every call needs the tenant's mux key; a job id is the caller's own (another
tenant gets 404). Not on Railway yet (the owner decides); on the Mac's mux after `deploy/body-routes.sh`, which has
**not run yet** (2026-12-27: its restart of mux and the scene server was held back for the owner's go-ahead), so the
routes are checked by the tests below and not yet on the Mac.

```
POST /v1/scenes/bodies/fit
  {images_b64: [1..4 photos, JPEG/PNG/WebP, 1 kB..6 MB each, "data:" prefix allowed],
   hints?: {height_cm: 120..230, age_years: 18..90, macros?: {dials, Thread's or MakeHuman's names},
            weights?: {"0": 1.0, "1": 0.7, ...} (photo index → 0..1), iters?: 50..800 (default 500)},
   overlays?: false}
  → 202 {id: "bodyfit_<24 hex>", object: "scene.body_fit", status: "queued", model: "scene-render"}
GET  /v1/scenes/bodies/fit/{id}
  → {id, object, status: queued|running|succeeded|failed|cancelled, progress 0..1, created_at,
     error?: {type, message}, stats?: {seconds, detect_seconds, fit_seconds, peak_gb, photos, found, evaluations},
     result?: {macros: {gender, age, muscle, weight, height, proportions, cupsize, firmness, race: {african, asian, caucasian}},
               thread: {sex, age, height, weight, muscle, proportions, bustSize, firmness, african, asian, european},
               targets: {shoulders, waist, hips, upperLegLength, lowerLegLength, upperArmLength, lowerArmLength, neckHeight},
               age_years, measurements: {height_cm, shoulder_cm, chest_cm, waist_cm, hips_cm, inseam_cm}, start_measurements,
               photos: [{photo, yaw_deg, iou_upper, iou_whole, outside_lower, joint_err_pct_height, joint_err_px, joints_used, start}],
               overlays: [{photo, view: "overlay"|"side"}]}}
GET  /v1/scenes/bodies/fit/{id}/overlay?photo=<0..3>&view=overlay|side → image/jpeg   (only with overlays: true)
POST /v1/scenes/bodies/fit/{id}/cancel → {id, status}

POST /v1/scenes/bodies  {macros?: {...}, targets?: {any of the 13 targets, -1..1}, dials?: true}
  → 202 {id: "body_<24 hex>", object: "scene.body", status: "queued", model: "scene-render"}
GET  /v1/scenes/bodies/{id}
  → {..., stats?: {seconds, peak_gb, bytes, morphs, joint_checks: [..]},
     result?: {measurements, morphs: ["dial:sex", ...], bones: [53 names], bytes}}
GET  /v1/scenes/bodies/{id}/glb → model/gltf-binary (the GLB above: skin, ARKit units, 48 morphs, mux.joint_deltas)
POST /v1/scenes/bodies/{id}/cancel → {id, status}
```

- `macros` takes Thread's names (`sex`, `bustSize`, `african`/`asian`/`european` at the top level) or MakeHuman's
  (`gender`, `cupsize`, `race: {…}`), or a mix; a dial named both ways is a 400. A fit's `result.macros` can be sent to
  `POST /v1/scenes/bodies` as it is, with `result.targets`.
- **Adults only**: 422 `age_floor` when `hints.age_years` is under 18 or a macro `age` is under 0.34375, checked by the
  gateway and again by the scene server, never clamped; a fit that lands at the floor ends `failed` with error type
  `age_floor` and no result.
- Errors: 400 bad input (the reason in words), 401 no key, 404 not yours / expired, 409 not ready, 413 too big (fit
  34 MB, body 64 kB), 429 busy / queue full, 503 `backend_missing` (no venv, MPFB or Blender) or `all_models_failed`
  (the Mac away). Jobs and files are kept 1 hour after they end.
- **Photos**: the gateway passes them on untouched and never logs a request body of these routes (only the call's
  record: endpoint `scene.body.fit` / `scene.body`, status, times). On the Mac they are written only to the job's own
  folder (mode 700), the originals deleted as soon as detection has read them, and every working copy (photo, outline,
  joints) when the fit ends, whatever the outcome (success, failure, cancel). Overlays are drawn only when asked
  (`overlays: true`) and are deleted with the job after an hour. The scene server logs only a job id and an error's
  type. Consent for a real person's photos is Thread's check (Studio Cast) before it calls.
- Tests: `server/scene/test_scene_server.py` (`Bodies`: the fit, overlays, the floor, failures and cancel deleting the
  photos, bad input, the GLB with Thread's names) and `server/test/scene.test.ts` (gateway through a node: tenant
  isolation, 401/403, the floor before the Mac is woken, 413, nothing of a photo in the request log).

## Installed on the Mac, and licences

| What | Where | Licence |
|---|---|---|
| MPFB 2 (MakeHuman for Blender), already installed | Blender's extensions | code GPL-3.0 (used as a tool; no MPFB code in this repo) |
| MakeHuman base mesh hm08, targets, rigs, weights, proxies (system assets) | MPFB's data, `makehuman_system_assets_cc0.zip` | CC0 1.0 |
| `~/.mux/body-fit-venv` (Python 3.12): onnxruntime 1.32 (MIT), rembg 2.0.98 (MIT), rtmlib 0.0.16 (Apache-2.0), OpenCV (Apache-2.0), numpy (BSD), Pillow (MIT-CMU) | `--setup` | as listed |
| BiRefNet general (ONNX from rembg's release) | `/Volumes/PortableSSD/mux-cold/body-fit/u2net` | MIT (BiRefNet, Zheng Peng et al.; credit kept) |
| RTMW-x whole-body 384×288 (`rtmw-dw-x-l_simcc-cocktail14`) | `/Volumes/PortableSSD/mux-cold/body-fit/torch` | Apache-2.0 (OpenMMLab MMPose). Trained on 14 public datasets (COCO-WholeBody, Halpe, UBody, …); some of those datasets are research-only, which the owner's rule allows |
| YOLOX-m person detector (HumanArt) | same | Apache-2.0 (OpenMMLab); the HumanArt dataset's own terms are research use, allowed under the owner's rule |

Weights download to the drive (owner's rule) on the first `--fit`: about 90 MB (YOLOX), 204 MB (RTMW) and the BiRefNet
ONNX. Nothing is served to a tenant yet, so no tenant charges for any of it.

## Running it

```sh
./deploy/body-fit.sh --setup                  # once: the venv
./deploy/body-fit.sh --check                  # numpy MakeHuman against MPFB
B64_00..B64_19=<jpeg base64> ./deploy/body-fit.sh --put walk     # one photo into ~/.mux/body-fit/inbox
BODYFIT_HINTS='{"height_cm":176,"age_years":25}' ./deploy/body-fit.sh --fit   # fit, print overlays, delete photos
BODY_JOB='{"macros":{...},"targets":{...}}' ./deploy/face-rig.sh --export-body
./deploy/body-routes.sh                       # build + restart mux and the scene server when idle, then check the routes
```
