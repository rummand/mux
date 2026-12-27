# Face swap on stills

Owner, 2026-12-27: *"Don't we have a face swap model? If not, get the best"*, then *"on mux and a template in Thread"*.
mux had none for stills (docs/identity.md: PuLID-FLUX, VACE and the rest make a face from a reference; none swaps one
into a finished picture). The first job is Elin's: the face from her picture #7 onto the lingerie front the owner picked.

## What it is

- `server/faceswap/faceswap_server.py`: a small HTTP server on 127.0.0.1:8343 (launchd `com.mux.faceswap`), models
  loaded on the first request and let go after 15 idle minutes. ONNX Runtime with CoreML where it takes the graph, else
  the CPU. One swap at a time.
- Faces: InsightFace buffalo_l, the SCRFD 10G detector and the ArcFace w600k_r50 recogniser (the source's identity).
- Swappers: **HyperSwap 1a / 1b / 1c** (FaceFusion, 256 px; the default `hyperswap_1a`) and **inswapper_128**
  (InsightFace) as the fallback. HyperSwap takes the source's normed ArcFace embedding and the target face aligned to the
  arcface_128 template, and returns a face and its own mask; the server pastes it back under that mask, feathered.
- Restorer: **GFPGAN 1.4**, blended over the swapped face at `restore` (0 = off).
- mux: the model `faceswap` (kind `faceswap`, **opt-in**) on the route `face-swap`, no fallback. A tenant needs
  `+face-swap` named outright. `deploy/faceswap.sh` installs it; `--railway` gives Railway the route and `thread`
  `+face-swap`, once the owner has deployed a gateway with `/v1/faces/swap`.
- Images are never written to disk or logged: the server logs one line per request (model, size, face counts, time) and
  the gateway logs no body for this endpoint.

## API

`POST /v1/faces/swap` (JSON), `Authorization: Bearer <tenant key>`:

```json
{ "source": "<base64 image: the face to put in>", "target": "<base64 image: the picture to change>",
  "model": "hyperswap_1a", "restore": 0.0, "face_index": 0 }
```

`model`: `hyperswap_1a` (default) | `hyperswap_1b` | `hyperswap_1c` | `inswapper`. `restore`: 0..1. `face_index`: faces in
the target largest first, 0 by default, -1 for every face. Images up to 12 MB and 4096 px a side; a `data:` prefix is
accepted. The answer:

```json
{ "image": "<base64 PNG>", "faces_found": 1, "swapped": 1, "model": "hyperswap_1a", "restore": 0.0,
  "timing": { "total_ms": 4482, "detect_ms": 1984, "swap_ms": 2498, "restore_ms": 0 } }
```

Errors are `{"error": {"type", "message"}}`: 400 `invalid_request`, 403 `permission_denied` (no `+face-swap`), 413
`too_large`, 422 `no_face` (says source or target), 503 when the server is loading, moving in from the drive or down.

## Measured (2026-12-27, Elin's #7 face onto lingerie-front-715, ArcFace cosine against #7)

| | ArcFace vs #7 | InsightFace age |
|---|---|---|
| 715 as generated | 0.474 | 32 |
| FLUX.2 klein face-only edit, best of 4 | 0.544 | 28 |
| hyperswap_1a | 0.873 | 26 |
| hyperswap_1b | 0.879 | 26 |
| hyperswap_1c | 0.886 | 25 |
| hyperswap_1c through the server | 0.883 | 26 |
| hyperswap_1c + GFPGAN at 0.3 | 0.879 | 25 |

On a CPU in Claude's sandbox: 4.5 s a swap (2.0 s finding faces, 2.5 s the swap), GFPGAN 2.2 s more. The Mac's numbers
go here after the first run of `deploy/faceswap.sh`.

## Licences (read 2026-12-27; all allowed under the owner's research rule, attribution kept)

- **HyperSwap 1a/1b/1c**: FaceFusion (Henry Ruhs), 2025. Licence **ResearchRAIL-MS** (facefusion/facefusion-labs
  `hyperswap/LICENSE.md`, which holds only the licence's name and the copyright line; FaceFusion's model list tags it
  `ResearchRAIL`). A Research RAIL licence for the model and its source: research use, not commercial, with the RAIL
  family's use restrictions (no impersonation or deception of real people, no harassment, no illegal content), which
  pass on to anything derived. Trained on VGGFace2 (research only). Weights: huggingface.co/facefusion/models-3.3.0
  @ 6271ab1c, SHA-256 pinned in the deploy script.
- **inswapper_128**: InsightFace (deepinsight). Non-commercial research use only (FaceFusion tags it
  `Non-Commercial`). huggingface.co/facefusion/models-3.0.0 @ 728b9659.
- **InsightFace buffalo_l** (SCRFD, ArcFace w600k_r50): models non-commercial research only; the insightface code is
  MIT. github.com/deepinsight/insightface release v0.7.
- **GFPGAN 1.4**: TencentARC, Apache-2.0 (the ONNX export from facefusion/models-3.0.0 @ 728b9659).
- **FaceFusion's code** is OpenRAIL-AS; none of it is copied here. The server is mux's own; FaceFusion's
  `face_swapper/core.py` was read for the models' input conventions (templates, normalisation, the normed embedding).
- Better than HyperSwap for stills? FaceFusion's list also has **AlphaFace 256** (2026, non-commercial), not yet
  compared here; the next candidate if HyperSwap falls short.

If a tenant ever charges money for output from these models, the owner is asked first (CLAUDE.md).

## Rules

Faces of fictional people (Elin, Bloom) or of people who consented. Thread keeps its consent, AI-label and
illegal-content protections on every output; this route is opt-in and no tenant has it until the owner says so.
