# Consistency: one character, one set, every shot

Thread's Elin looked like a different woman on each model (the lookbook of 2026-12-26), and the pavilion's house, garden
and furniture changed from shot to shot. This is how mux keeps both the same.

## Measuring it: the face score

`server/identity/face_score.py` gives a picture's face a score against a reference face: the cosine similarity of
ArcFace embeddings (InsightFace `buffalo_l`: SCRFD-10G detection, ArcFace R50 trained on WebFace600K, genderage), on the
CPU with onnxruntime. 1 is the same embedding; two photographs of one real person usually score 0.5–0.8, two
different people under 0.3. Licence: InsightFace's code is MIT; the `buffalo_l` models are for non-commercial research
only, which the owner's rule allows. `buffalo_l.zip` sha256 `80ffe37d8a5940d59a7384c201a2a38d4741f2f3c51eef46ebb28218a7b0ca2f`,
on the drive at `mux-cold/lora-training-insightface` (`./deploy/lora-training.sh --setup`).

Baseline (2026-12-27): the lookbook's first picture of each shot against Elin's canonical still (`elin-window`):

| model | pictures | mean | median | best | worst |
|---|---|---|---|---|---|
| Qwen-Image | 16 | 0.277 | 0.295 | 0.404 | 0.133 |
| FLUX 3 Klein | 20 | 0.225 | 0.220 | 0.387 | 0.087 |
| FLUX.2 klein 4B | 20 | 0.219 | 0.218 | 0.372 | 0.088 |
| Chroma | 20 | 0.095 | 0.072 | 0.256 | −0.049 |

So no model drew the same woman: every mean is in "different people" territory. Her other canonical still
(`elin-pavilion-walk`, a small face) scores 0.41. image-edit from her face crop gets 0.34–0.54 a picture; that is the
training set's raw material, and the bar for keeping a picture in it is 0.45.

## Elin: a LoRA trained on mux

Elin is invented (FLUX.2 klein text to image, seed 614, 2026-12-17; Thread's `homepage-pictures/CREDITS.md`): no real
person's photographs went in, so `subject: "fictional"` is right and no consent is needed.

1. **The set.** `tools/consistency.py gen` with `deploy/consistency/elin.json`: 32 shots (framings from close-up to full
   length, front, three-quarter and profile, light, weather, clothes, hair, settings), each made with image-edit from
   her face crop, two seeds each.
2. **The pick.** `score` and `pick`: pictures at or over the bar and estimated 21 or older, one per shot first, at
   most 32, each captioned `elinthread woman, <what the shot is>`.
3. **The training.** `train`: `POST /v1/loras/trainings` (docs/lora-training.md), FLUX.2 klein 4B, rank 16, 1200 steps
   at 768 px, learning rate 1e-4. The LoRA is the thread tenant's own and private; its weights live on the Mac's drive
   (`~/.mux/loras` → `mux-cold/loras`) and are never published.
4. **The proof.** `prove`: 8 lookbook shots × 4 pictures with the LoRA, each scored; a picture under the bar is made
   again with the next seed, twice at most.

All four run with `./deploy/lora-training.sh --elin` (as `gateway-railway` speaking for thread, with a one-day key that is
revoked at the end), and the proof alone with `--prove`.

## The pavilion: the real set as the picture to edit

A house drawn from words is a new house every time. The pavilion's shots start from a picture of the set itself and
edit only the person into it (image-edit with the plate as its image; a plate's burned-in AI label is cut off first, and
the new picture gets its own). The plates are Thread's own made-real stills of the set: the exterior from the meadow,
the living room (oak, glass, sofa, travertine table, sideboard) and the window. Where a shot needs a camera no still has,
the plate is a render of the set from that camera (`POST /v1/scenes/renders`, colour and depth) made real once and
reused. A style LoRA (`threadpavilion`) is the fallback for wide variety; the plate is what keeps the furniture where it is.

## Limits

- Qwen-Image and FLUX 3 can't be trained on mux yet (mflux 0.24 has no trainer for them), so Elin's LoRA is FLUX.2 klein 4B
  only and the other models stay inconsistent until they can be.
- The face score is one model's opinion of identity; age and face checks are estimates.
- image-edit-hq falls back to klein when the Mac is short of memory for FLUX 3.
