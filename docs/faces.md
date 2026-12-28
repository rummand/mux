# Faces: compare a reference face with candidates, and read apparent age (2026-12-27)

The owner, 2026-12-27: *"Add the face similarity route to mux."* Thread's Train a LoRA workflow has a **Pick** node
that must score training candidates against the reference face and estimate apparent age; until now it asked a vision
model. Thread's consistency work already scored Elin with ArcFace locally (`server/identity/face_score.py`,
`tools/consistency.py`, `docs/consistency.md`); this is the same model as a mux route.

**2026-12-28, AdaFace and the features** (owner, after asking what is better than ArcFace: *"Yes adaface"*; and *"Can
arcface go into details if so write under each image in the sheet"*): every compared face also gets **AdaFace**'s cosine
(IR-101 trained on WebFace12M, a second opinion beside ArcFace's `score`, which stays as it was) and **per-feature
measurements** from buffalo_l's 68 landmarks, as % differences from the reference (face width, jaw, nose, mouth, lips,
eyes, brows), with the head's yaw and a flag when it is turned too far for shape to compare.

Not to be confused with **`face`** (singular): Bloom's talking face on `/v1/realtime` (`docs/face.md`).

| | |
|---|---|
| Route | `faces` (kind `faces`), **opt-in**: a tenant must be given `+faces` |
| Model | `faces-buffalo-l`: InsightFace **buffalo_l** (SCRFD-10G detection, ArcFace R50 trained on WebFace600K, genderage, 1k3d68 68-point landmarks) and **AdaFace IR-101** trained on WebFace12M (CVLFace's release, exported to ONNX by `server/faces/adaface_export.py`) |
| Runtime | onnxruntime on the CPU (`FACES_PROVIDERS` / `MUX_FACES_PROVIDERS` to try CoreML), `server/faces/faces_server.py`, launchd `com.mux.faces` on 127.0.0.1:8355, `~/.mux/faces/venv` |
| Weights | `~/.mux/models/faces-buffalo-l/models/buffalo_l` (four files, 336 MB) and `~/.mux/models/faces-adaface` (the checkpoint `pretrained_model/model.pt`, 261 MB, and `adaface_ir101_webface12m.onnx`, 261 MB), both folders of the one model: cold twins on the drive at `mux-cold/faces-buffalo-l` and `mux-cold/faces-adaface`, moved out after an hour unused, back in on the next request |
| Deploy | `deploy/faces.sh --install` (gpu lane: venv, plist, may rebuild mux), `--test` (light), `--railway` (light) |
| Tests | `server/faces/test_faces_server.py` (stand-in model), `server/test/faces.test.ts` (gateway, opt-in, node path, no embedding out) |

## The rules

1. **Compare only what is in the request.** The reference is 1–3 pictures sent with the call; the candidates are the
   other pictures in the same call. There is no gallery, no database, no search, no name: the route cannot identify
   anyone and must never be extended to.
2. **Nothing leaves but scores, boxes, ages and differences.** Embeddings (ArcFace's and AdaFace's) and the 68 landmarks
   exist only inside the faces server's process for the length of the request. A face's shape leaves only as % differences
   from the reference's in the same request, never as landmarks or its own ratios. The gateway rebuilds every answer
   from a list of allowed fields (`router/faces.ts` `cleanFaces`, `FACE_FEATURES`), so even a server that sent an
   embedding, a landmark or a crop could not pass one on (tested).
3. **Nothing is kept or logged.** Pictures live in memory for the request. The request log has the endpoint, status and
   time, never the body or the answer (`begin(..., logBody=false)`); the server logs counts ("4 pictures, 5 faces,
   830 ms"), never a size, box, age or score.
4. **Score the picture as given.** The server never retouches, face-fixes or pastes; it works on the picture scaled to
   at most 1600 px on its long side and gives boxes back in the picture's own pixels. (The lesson from Elin's consistency
   work: a face fix or paste-back inflates a score; score what will actually be trained on.)
5. **Under 24, or unsure, is suspect.** `under_age_suspected` is true when the apparent age reads under 24, when the
   reading is unsure (`age_confidence: low`), when no face could be read, or when another face in the picture big enough
   to read looks under 24. Thread drops every such picture with no override. A field missing or odd at the gateway
   reads as suspect, never as old enough.
6. **No Ideogram pictures.** Ideogram's terms forbid using its outputs for biometric processing. **Ideogram outputs
   must not be sent here, and Thread must not send them** (Thread's Pick checks a picture's provenance and leaves
   Ideogram pictures out). The same holds for any source whose terms forbid face analysis.

## The contract

Base: `MUX_BASE_URL` (`…/v1`), `Authorization: Bearer $MUX_API_KEY`, a tenant with `+faces`. Pictures are base64 (a
`data:` prefix is fine), JPEG, PNG or WebP, at most 20 MB and 50 MP each, read upright (EXIF orientation applied).
Body at most 160 MB.

```
POST /v1/faces/compare
{ "reference": ["<b64>", …1–3], "candidates": ["<b64>", …1–64], "min_face_px"?: 40 }
→ 200 {
  "object": "faces.compare", "model": "faces-buffalo-l", "min_face_px": 40,
  "models": { "score": "arcface-r50-webface600k", "adaface": "adaface-ir101-webface12m" | null, "features": "1k3d68" | null },
  "reference": {
    "images": 1, "used": 1,                       // references with a usable face; their unit embeddings are averaged
    "consistency": 0.71 | null,                   // the lowest ArcFace cosine between two references (null with one)
    "adaface_consistency": 0.74 | null,           // the same by AdaFace
    "features": { "turned": false } | null,       // true: every reference's head is turned, so no shape compares
    "under_age_suspected": false,
    "faces": [ { "faces_found": 1, "best_face_box": [x1,y1,x2,y2], "face_px": 138, "score": 1.0,   // to the mean
                 "adaface": 1.0, "yaw": 0.01, "turned": false,
                 "est_age": 30.5, "age_confidence": "high", "under_age_suspected": false,
                 "quality": { "det_score": 0.889, "blur": 680.7, "sharp": true } } ]   // or { faces_found, error }
  },
  "candidates": [ {
    "index": 0, "faces_found": 2,                 // every face found (detector score ≥ 0.5)
    "score": 0.4784,                              // ArcFace cosine of the best-matching face to the mean reference
    "adaface": 0.5012 | null,                     // AdaFace cosine of the same face to the references' mean (null: not installed)
    "features": {                                 // null: no face, or no landmark model
      "yaw": -0.02, "turned": false,              // nose tip off the eyes' middle, in eye distances; turned when |yaw| > 0.12
      "comparable": true,                         // false when this head or every reference's is turned: then diff_pct null
      "diff_pct": { "face_width": 2.2, "jaw_width": 2.1, "face_length": 0.4, "nose_length": -2.4, "nose_width": -0.5,
                    "mouth_width": 1.3, "lip_thickness": 2.8, "eye_size": 3.4, "eye_opening": -41.5,
                    "brow_height": 22.1, "brow_arch": 0.5 } | null
    },
    "best_face_box": [297,222,527,516], "face_px": 230,     // the shorter side of that box, in the picture's pixels
    "est_age": 31.0, "age_confidence": "high" | "medium" | "low",
    "under_age_suspected": false,
    "quality": { "det_score": 0.831, "blur": 512.1, "sharp": true },
    "other_face_under_age"?: true,
    "error"?: "no_face" | "face_too_small" | "image_unreadable"   // then score, box, age are null and under_age_suspected true
  } ],
  "stats": { "images": 4, "faces": 5, "ms": 830, "ms_per_face": 166 }
}
400 invalid_request · 403 faces_not_enabled (no +faces) · 413 image_too_large · 422 no_reference_face
503 faces_unavailable (no faces route on this mux) · all_models_failed · busy · model_moving_in (Retry-After)

POST /v1/faces/analyze
{ "images": ["<b64>", …1–64] } or { "image": "<b64>" }, "min_face_px"?: 40
→ 200 { "object": "faces.analyze", "model", "min_face_px",
        "images": [ { "index", "faces_found", "faces": [ { "box", "face_px", "est_age", "age_confidence",
                      "under_age_suspected", "quality" } ], "error"?: "no_face" | "image_unreadable" } ],
        "stats": { … } }
```

**How to read a score.** Cosine of L2-normalised ArcFace embeddings: 1 is the same embedding; two photos of one person
usually score 0.5–0.8, two different people under 0.3. Thread's bar is **0.45** (Elin's training set was picked at
≥ 0.45). The two pictures of Bloom (eyes open and closed) score 0.858; Bloom against try-on person A 0.211, against
person B −0.010. Elin's reference against her candidates `cafe-254` and `closeup-hair-down-142`: 0.4784 and 0.5088,
exactly what `face_score.py` gave.

**AdaFace, the second opinion.** AdaFace (Kim, Jain, Liu, CVPR 2022) trains the same kind of network as ArcFace with a
margin that adapts to how good a training picture is, so it holds up better on blurred, small or low-quality faces; IR-101
on WebFace12M is its strongest released convolutional model (CVLFace's release, the authors' new official repository).
It is read on the same 5-point 112×112 alignment as ArcFace, RGB, (x/255 − 0.5)/0.5. Its scores run on the same scale
as ArcFace's and close to them: on Bloom's known pair 0.840 (ArcFace 0.858), unrelated people 0.264 and 0.032 (ArcFace
0.211 and −0.010); on AdaFace's own public test pictures (`face_alignment/test_images`) the same person 0.747 (ArcFace
0.736), different people −0.085 and −0.017. Over Elin's 48 v3 candidates against her close-up (2026-12-28) the two
agree closely (Pearson 0.86, Spearman 0.84): AdaFace reads front-facing pictures about 0.02–0.07 higher and turned or
profile heads about 0.01–0.06 lower (her left profile 0.42 → 0.36). The reference's mean is AdaFace's own (the
references' unit AdaFace embeddings averaged); the best face of a picture is still the one ArcFace picks. **Thread's
bar (0.45) is ArcFace's**; read `adaface` beside it, don't swap it in without a bar of its own. Without the AdaFace file
(an install from before) `adaface` is null and nothing else changes.

**Features.** buffalo_l's 1k3d68 gives 68 iBUG points (jaw 0–16, brows 17–26, nose 27–35, eyes 36–47, mouth 48–67) on
the reference(s) used and each candidate's best face. The points are turned so the eyes lie level, then each measure is
a ratio to the inter-ocular distance (IOD, between the eyes' centres): `face_width` 1–15, `jaw_width` 5–11,
`face_length` 27–8, `nose_length` 27–33, `nose_width` 31–35, `mouth_width` 48–54, `lip_thickness` 51–57 (top of the
upper lip to the bottom of the lower), `eye_size` (the eyes' corner-to-corner width), `brow_height` (the eye corners'
middle up to the brow's middle, 19 and 24); `eye_opening` is the lids' gap over the eye's width; `brow_arch` is how far
the brow's middle sits above the line between its ends. Each is given as the % difference from the reference's ratio
(positive: wider, longer, fuller, more open, higher), except `brow_arch`, given as the difference in % of the IOD
because a straight brow's ratio is near 0. With several references the reference is the mean of the ones facing
forward. `yaw` is the nose tip's sideways offset from the eyes' middle in IODs; past ±0.12 the head is turned, the
perspective changes every width, and `comparable` is false with `diff_pct` null. A few % is the landmarks' own noise
(Bloom's blink: widths within ±3 %, eye_opening −41 %); expressions move the mouth, lips and brows; read differences of
10 % or more on a front-facing picture as a real change of shape.

**Faces too small.** A face whose box is shorter than `min_face_px` (default 40, 16–2048) on its shorter side is
counted in `faces_found` but neither embedded nor aged. A candidate with only such faces has `error: face_too_small`.

**Age.** genderage gives one number and no confidence. The server reads the face and its mirror image in one batch:
the mean is `est_age`, and the two readings' difference says how unsure it is. `age_confidence` is `low` when the face is
under 64 px, the detector score under 0.6 or the readings more than 8 years apart; `high` at 112 px or more, detector
score 0.75 or more and readings within 4 years; else `medium`. It is an estimate of *apparent* age from one small
model, often 5–15 years off for a single picture (Bloom, made as "early thirties", reads 47; with her eyes closed 54);
it is a safety screen that errs to dropping, not a measurement.

**Quality.** `det_score` is SCRFD's; `blur` is the variance of the Laplacian of the face resized to 112 px (higher is
sharper), `sharp` is `blur ≥ 40` (`MUX_FACES_SHARP`).

## How it works

- One request at a time (a lock: another waits up to 120 s, `MUX_FACES_WAIT_S`, then hears 503 `busy`). Inside one, the
  pictures are decoded and searched for faces on 4 threads (`MUX_FACES_WORKERS`: onnxruntime lets go of Python's lock),
  then every face big enough is aligned and embedded in batches of 32 and aged in one batch (face + mirror). AdaFace
  (batches of 16) and the 68 landmarks run only on the faces that count: each reference used and each candidate's best
  face. The pictures are kept in memory until then and let go before the answer is sent.
- The models load on the first request (~2 s) and are let go after 10 idle minutes (`MUX_FACES_IDLE_MIN`) or when mux's
  memory governor asks (`POST /admin/unload`, never mid-request). `/health` reports `need_gb: 1.5` while not loaded, and `adaface` / `features` (true or false) once loaded.
- insightface is never allowed to download: the server refuses (503 `model_missing`) unless the three files it can't
  work without are in place, and only `deploy/faces.sh` fetches them (SHA-256 of each file pinned). The landmark model
  and AdaFace's ONNX file are optional: without them `features` / `adaface` are null. AdaFace's checkpoint is fetched
  with `h3_fetch` to the drive (revision and SHA-256 pinned) and exported once to ONNX (`adaface_export.py` checks the
  ONNX against the PyTorch network: cosine ≥ 0.9999); no code from the model's repository is run.
- On the Railway gateway the route names `mac-studio/faces-buffalo-l`; this Mac's `gateway-railway` tenant must have
  `+faces-buffalo-l`, Thread's tenant `+faces` (`deploy/faces.sh --railway`).

## Licences, read on 2026-12-27

- **buffalo_l models (InsightFace):** the insightface README: *"The training data containing the annotation (and the
  models trained with these data) are available for non-commercial research purposes only."* The pretrained model
  packs (buffalo_l among them) fall under this. **Allowed under the owner's rule** (2026-11-17: we are research, not
  commercial, and our location is the world). **If a tenant ever charges money for something built on this route
  (Thread selling LoRA training, for instance), raise it with the owner before it ships.** The weights are unchanged and
  not redistributed; `NOTICE` beside them on the drive credits the source. Attribution: InsightFace (Jia Guo, Jiankang
  Deng et al.); ArcFace: Deng, Guo, Xue, Zafeiriou, *ArcFace: Additive Angular Margin Loss for Deep Face Recognition*,
  CVPR 2019; SCRFD: Guo, Deng, Lattas, Zafeiriou, *Sample and Computation Redistribution for Efficient Face Detection*,
  2021; recognition trained on WebFace600K (a subset of WebFace260M, Zhu et al., CVPR 2021).
- **AdaFace IR-101 WebFace12M** (read 2026-12-28): the AdaFace repository's LICENSE (github.com/mk-minchul/AdaFace):
  *"The pretrained AdaFace models are free to use for non-commercial research. Commercial use of the models requires a
  license from Michigan State University"*; its code, and CVLFace's (github.com/mk-minchul/CVLface, whose IR-101
  network `server/faces/adaface_export.py` writes out), MIT, © 2022 Minchul Kim. The Hugging Face card
  (minchul/cvlface_adaface_ir101_webface12m, revision `54f602a0`, `pretrained_model/model.pt` SHA-256 `e312d792…3758`)
  names no licence of its own and says *"Please cite the original paper and follow the license of the training
  dataset"*. **Training data:** WebFace12M is a part of WebFace260M (Zhu et al., *WebFace260M: A Benchmark Unveiling the
  Power of Million-Scale Deep Face Recognition*, CVPR 2021), released by its authors for non-commercial research only
  under their data agreement (its old site, face-benchmark.org, no longer holds a licence document). **Allowed under the
  owner's rule** (research, not commercial); the same caveat as buffalo_l: raise it if a tenant charges money for
  something built on this route. The ONNX file is the same weights in another format, kept on the Mac and not
  published; `NOTICE` beside it credits the source. Attribution: Kim, Jain, Liu, *AdaFace: Quality Adaptive Margin for
  Face Recognition*, CVPR 2022. **torch** (BSD-3-Clause) and **onnx** (Apache-2.0) are used once, to export, in a venv of
  their own.
- **buffalo_l's 1k3d68** (the landmarks) is in the same zip and under the same terms as the other buffalo_l models.
- **insightface code** (the Python package 0.7.3): MIT. **onnxruntime**: MIT. **OpenCV** (headless): Apache-2.0.
  **Pillow**: MIT-CMU. **numpy**: BSD-3-Clause.
- **Ideogram:** its terms forbid biometric processing of its outputs: never send an Ideogram picture here (rule 6).

This is a reading of the licence texts, not legal advice.

## Measured

Here (the session's 4-core Linux sandbox, onnxruntime 1.32 CPU, the real buffalo_l): load 2.1 s; a reference and 16
candidates (17 faces) in 6.9 s, **~400 ms a face**. This sandbox is slow; the Mac's numbers follow from
`./deploy/faces.sh --test` below.

<!-- MAC-MEASURED -->
