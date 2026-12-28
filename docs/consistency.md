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

## Elin's training set, 2026-12-27 (the night run)

The owner's rules for her set: age 24 in every picture, the face of image 7 (`pavilion-glass-269`), her body spec (slim
runner's build, 174 cm, 84/63/90, flat firm tummy without abs, her own bottom), the hands of image 7 as redrawn to the
owner's look (long, slender, tapering fingers, short nails), **no jewellery in any picture**, no near-duplicates; *when
in doubt, leave it out*. What was done, in order:

1. **Pool**: candidates with ArcFace ≥ 0.45 against image 7 and an InsightFace age of 24–31 (46 of 240), one or two per
   shot, checked by eye at full size (head, ears, neck, both hands; MediaPipe Pose finds the hands).
2. **Jewellery off**: the head-to-chest crop, upscaled to ~1024 px, is edited ("remove all jewellery…"); only the pixels
   that changed (blurred difference over a threshold, outside the inner face, small blobs) go back, feathered; every
   pixel outside the crop is the original's. Studs the edit kept were inpainted by hand (a few pixels each).
3. **Hands**: each visible hand's crop (hand, wrist, forearm, context) is upscaled 4× to ~1024 px, the old hand blurred
   so the model draws a new one, and klein's edit route draws it to the hand-reference words; only hand and wrist come
   back, colour-matched; outside the crop nothing changes. Two seeds per hand; a redraw that looked worse than the
   original hand was not used. At the picture's own size the model has no room for long fingers: that is why A–D (the
   first try, at 1×) came out stubby.
4. **Ages**: the vision check now runs at temperature 0 (3 question wordings × 2 face crops = 6 reads, deterministic:
   the same picture twice gives the same answers). It answers 25 for nearly every face, a 40-year-old included, so it
   cannot tell young from old; InsightFace (24–31) and the eye decide. The earlier sampled reads (temperature 0.7) were
   noisy but did hit 22 on some faces, and that was taken as doubt.
5. **Close-ups**: none survived. New head-and-shoulder shots edited from image 7 (12) all look 40 or older; the
   regenerated drifted close-ups read 35–70 on InsightFace. The set is full and three-quarter length.
6. **The set**: 16 pictures (one lingerie view, the back, with image 7's face by HyperSwap), captions describing
   everything but her identity, trained as `lt_9118b6974532` (rank 16, 1200 steps, lr 1e-4, 768 px) → LoRA `lora_cb8cbf2023455234`.
7. **The test** (8 new settings, scale 1.0): ArcFace vs image 7 averages 0.35 (0.22 without the LoRA); 5 of 8 pass the age
   rule. The two close-ups and one half-length read 32–36 on InsightFace, with smooth skin and no freckles: a set without
   close-ups teaches a face only at a distance. Next set: add close-ups that read 24, then retrain.
8. **v2** (`lt_401aeec83b81` → `lora_0bfd028d5f2b91cb`): the 16 plus 6 close-ups cropped from her own approved pictures
   (face ≥ 0.50, Lanczos upscale only, no restorer), rank 24, 1500 steps. Face vs image 7 averages 0.45 at scale 1.0–1.2
   (v1 0.35); the close-up café portrait now reads 29. Recommended over v1: scale 1.2 for portraits, 1.0 for full length.
   Still smooth skin and no freckles; a laugh ages her.

Licences of what was used: FLUX.2 [klein] 4B (Apache-2.0), InsightFace buffalo_l models (non-commercial research; the
owner's rule allows it), HyperSwap 1c (ResearchRAIL-MS), GFPGAN 1.4 (Apache-2.0), MediaPipe Pose Landmarker (Apache-2.0),
Qwen 3.6 35B-A3B (the vision ages; Apache-2.0), mflux 0.24.0 (MIT). Elin's pictures and LoRA weights stay on the Mac and
in the owner's scratch space; none are committed here.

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
