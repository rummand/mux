# Faces: compare a reference face with candidates, and read apparent age (2026-12-27)

The owner, 2026-12-27: *"Add the face similarity route to mux."* Thread's Train a LoRA workflow has a **Pick** node
that must score training candidates against the reference face and estimate apparent age; until now it asked a vision
model. Thread's consistency work already scored Elin with ArcFace locally (`server/identity/face_score.py`,
`tools/consistency.py`, `docs/consistency.md`); this is the same model as a mux route.

Not to be confused with **`face`** (singular): Bloom's talking face on `/v1/realtime` (`docs/face.md`).

| | |
|---|---|
| Route | `faces` (kind `faces`), **opt-in**: a tenant must be given `+faces` |
| Model | `faces-buffalo-l`: InsightFace **buffalo_l** (SCRFD-10G detection, ArcFace R50 trained on WebFace600K, genderage) |
| Runtime | onnxruntime on the CPU (`FACES_PROVIDERS` / `MUX_FACES_PROVIDERS` to try CoreML), `server/faces/faces_server.py`, launchd `com.mux.faces` on 127.0.0.1:8355, `~/.mux/faces/venv` |
| Weights | `~/.mux/models/faces-buffalo-l/models/buffalo_l` (three files, 193 MB), cold twin on the drive at `mux-cold/faces-buffalo-l`: moves out after an hour unused, back in (~1 s) on the next request |
| Deploy | `deploy/faces.sh --install` (gpu lane: venv, plist, may rebuild mux), `--test` (light), `--railway` (light) |
| Tests | `server/faces/test_faces_server.py` (stand-in model), `server/test/faces.test.ts` (gateway, opt-in, node path, no embedding out) |

## The rules

1. **Compare only what is in the request.** The reference is 1–3 pictures sent with the call; the candidates are the
   other pictures in the same call. There is no gallery, no database, no search, no name: the route cannot identify
   anyone and must never be extended to.
2. **Nothing leaves but scores, boxes and ages.** Embeddings exist only inside the faces server's process for the
   length of the request. The gateway rebuilds every answer from a list of allowed fields (`router/faces.ts`
   `cleanFaces`), so even a server that sent an embedding or a crop could not pass one on (tested).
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
  "reference": {
    "images": 1, "used": 1,                       // references with a usable face; their unit embeddings are averaged
    "consistency": 0.71 | null,                   // the lowest cosine between two references (null with one)
    "under_age_suspected": false,
    "faces": [ { "faces_found": 1, "best_face_box": [x1,y1,x2,y2], "face_px": 138, "score": 1.0,   // to the mean
                 "est_age": 30.5, "age_confidence": "high", "under_age_suspected": false,
                 "quality": { "det_score": 0.889, "blur": 680.7, "sharp": true } } ]   // or { faces_found, error }
  },
  "candidates": [ {
    "index": 0, "faces_found": 2,                 // every face found (detector score ≥ 0.5)
    "score": 0.4784,                              // ArcFace cosine of the best-matching face to the mean reference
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
  then every face big enough is aligned and embedded in batches of 32 and aged in one batch (face + mirror).
- The models load on the first request (~2 s) and are let go after 10 idle minutes (`MUX_FACES_IDLE_MIN`) or when mux's
  memory governor asks (`POST /admin/unload`, never mid-request). `/health` reports `need_gb: 1` while not loaded.
- insightface is never allowed to download: the server refuses (503 `model_missing`) unless the three files are in
  place, and only `deploy/faces.sh` fetches them (SHA-256 of each file pinned).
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
- **insightface code** (the Python package 0.7.3): MIT. **onnxruntime**: MIT. **OpenCV** (headless): Apache-2.0.
  **Pillow**: MIT-CMU. **numpy**: BSD-3-Clause.
- **Ideogram:** its terms forbid biometric processing of its outputs: never send an Ideogram picture here (rule 6).

This is a reading of the licence texts, not legal advice.

## Measured

Here (the session's 4-core Linux sandbox, onnxruntime 1.32 CPU, the real buffalo_l): load 2.1 s; a reference and 16
candidates (17 faces) in 6.9 s, **~400 ms a face**. This sandbox is slow; the Mac's numbers follow from
`./deploy/faces.sh --test` below.

<!-- MAC-MEASURED -->
