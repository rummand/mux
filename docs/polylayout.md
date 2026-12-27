# PolyLayout on mux: rooms from photos (Thread Lab, 2026-12-27)

The owner, about Thread's new Lab on the infinite canvas: *"I think stage flow, persona live, and poly layout. Put them
into thread and make an area called thread experiments or thread lab... Could be there's running services in the
background, but it's something that we have live in the interface. So figure out how we build them and do it."* This
is the PolyLayout half of mux's side: route `lab-polylayout`, contract in [`lab.md`](lab.md).

## What runs

| Step | Model | Where |
|---|---|---|
| Cameras | **MapAnything, Apache build**: code [`facebookresearch/map-anything`](https://github.com/facebookresearch/map-anything) @ `3d10cf7a3016fc0f9bb13a071ee66c47b10be0d9`, weights [`facebook/map-anything-apache`](https://huggingface.co/facebook/map-anything-apache) @ `00f9c245bbcb60522d1ed7f9e9d88462c6e3f38a` (4.9 GB, the same folder as the measure server's, [`measure.md`](measure.md)) | PyTorch MPS, fp32; called through `server/measure/measure_server.py`'s own `recon_infer` |
| Rooms | **PolyLayout** (Gustav Hanning et al., *PolyLayout: Multi-room Manhattan Layout Estimation*, ECCV 2026): code [`ghanning/PolyLayout`](https://github.com/ghanning/PolyLayout) @ `229648ab0ead61a97b4522c042354c6dd30d0cdd` (built on PixLoc), weights `polylayout_scannetpp_fine_tuned` from the authors' Google Drive (id `1rfrVKP9vVkcl0oyfdP0-AdNDqnH6yEU1`, zip 312 756 198 bytes, SHA-256 `5e139b59054b67145dfa678e8df582f6d230ccf93986601084d32ac53eb2c593`, one `checkpoint_best.tar` of 342 657 594 bytes holding the DINOv2 ViT-S/14 backbone, the feature and edge heads and the damping nets) | PyTorch MPS (or CPU), fp32 |
| Line segments | OpenCV's LSD (`cv2.createLineSegmentDetector`), the longest 100 a photo | CPU |
| Feature backbone code | **MoGe**'s modules ([`microsoft/MoGe`](https://github.com/microsoft/MoGe) @ `07444410f1e33f402353b99d6ccd26bd31e469e8`, PolyLayout's own pin) with `utils3d` @ `3fab839f` | imported, no MoGe weights |

`server/lab/polylayout_server.py` (venv `~/.mux/lab-polylayout-venv`, 127.0.0.1:8336, launchd `com.mux.lab-polylayout`)
does: the photos → MapAnything (metric cameras, intrinsics from the request, EXIF or the model) → optional
`known.measurement` rescale → each photo cut to PolyLayout's size (short side 512, all the same) with its K → LSD → one
batch of rooms → PolyLayout's `layout_refiner` with the eval config `eval_polylayout_scannetpp.yaml` (multi-room
optimizer, shared floor and ceiling, vanishing-point pre-optimisation, the camera-hull start, 15 iterations a scale, split
at 1 m) → the contract's rooms (polygon in metres, CCW from above), cameras in Sets' convention, a preview per photo.

### Changed for the Mac, in mux's file, not PolyLayout's

- Device `mps` (`MUX_POLYLAYOUT_LAYOUT_DEVICE=cpu` to run PolyLayout on the CPU; MapAnything stays on MPS).
  `PYTORCH_ENABLE_MPS_FALLBACK=1` for the few linear-algebra calls MPS lacks (`cholesky_solve`).
- MoGe's `DINOv2Encoder.init_weights` is made a no-op: PolyLayout's model init would download DINOv2 from
  dl.fbaipublicfiles.com; the checkpoint holds the fine-tuned backbone, so nothing is fetched.
- The checkpoint is read from its own path (`MUX_POLYLAYOUT_CKPT`), not PixLoc's `outputs/training/`.
- **DeepLSD is replaced by OpenCV's LSD.** DeepLSD needs its own weights and `pytlsd` (C++); its segments feed only the
  vanishing-point cost. LSD gives more short, noisy segments; the longest 100 are kept. This is a deviation from the
  paper's setup and may cost some accuracy in rotation.
- Rooms with fewer photos than the biggest room repeat their own photos to the same count (PolyLayout batches rooms).
- Rooms not given: all photos are one room. PolyLayout's polygons are not convex, but a whole home as one room loses the
  walls between rooms. Thread should send `rooms` (the Lab can ask the user to group photos).

## Licences, read on 2026-12-27

- **PolyLayout**: `LICENSE` in the repo is Apache-2.0 (with PixLoc's, also Apache-2.0); `setup.py` says *"License ::
  OSI Approved :: Apache Software License"*. The README links the weights without separate terms, so they are taken as
  the repo's. A `NOTICE` and the `LICENSE` sit beside the weights on the drive. The checkpoint was trained on ScanNet++
  (and pre-trained on Aria Synthetic Environments); those datasets' own terms cover the data, not this use of the
  checkpoint; we publish no changed weights.
- **MapAnything Apache**: code and the `-apache` weights Apache-2.0 ([`measure.md`](measure.md)).
- **MoGe** (modules only): MIT. **DINOv2** (the backbone architecture, weights inside PolyLayout's checkpoint): Apache-2.0.
- **OpenCV** LSD: Apache-2.0 (OpenCV ≥ 4.5.1 ships LSD again).

Everything here is permissive; nothing is research-only.

## Measured

On the Mac Studio (M3 Ultra, 103 GB), 2026-12-27, `./deploy/lab-polylayout.sh --test`. The photos are Thread's own
pavilion (`server/lab/pavilion_views.py`: the set's geometry and the bible's materials in Blender, Cycles on Metal, golden
hour; 960×640, a 20 mm lens on 36 mm): 8 views of the living room and 8 of the bathroom, from four places a room, each
corner seen from two of them. The set's inside measured by rays on its own mesh: **living room 9.49 × 2.97 × 2.70 m**,
**bathroom 2.20 × 2.90 × 2.70 m**.

| Run | Living room | Bathroom | Time | Memory |
|---|---|---|---|---|
| PolyLayout alone, the set's own cameras, **CPU** | 9.85 × 3.06 × 2.72 (+3.8 %, +2.9 %, +0.7 %), 6 corners | 2.92 × 2.23 × 2.72 (+0.7 %, +1.4 %, +0.7 %) | **18 s** | 13 GB RSS |
| PolyLayout alone, the set's own cameras, MPS | 9.70 × 3.03 × 2.74 (+2.2 %, +2.1 %, +1.4 %) | 2.92 × 2.23 × 2.74 (+0.7 %, +1.4 %, +1.4 %) | 93 s | 7.1 GB on the GPU |
| The whole job: MapAnything (focal lengths guessed), then PolyLayout, both rooms in one call | 8.14 × 3.11 × 2.84 (**−14.3 %**, +4.6 %, +5.2 %) | 4.34 × 2.60 × 2.84 (**+50 %**, +18 %) | 146 s (poses 40 s, layout 106 s on MPS) | 8.9 GB peak |
| Through the server, the living room's 8 photos alone | 8.06 × 3.01 × 2.77 (−15 %, +1 %, +2.6 %) | — | 105 s (poses 28 s, layout 77 s on MPS; MapAnything loads in 23 s) | 7.1 GB |
| The whole job with the set's focal lengths (as EXIF gives a phone photo's) | **9.34 × 2.94 × 2.65 (−1.6 %, −1.1 %, −1.7 %)** | 3.01 × 2.42 × 2.65 (+3.7 %, +10 %, −1.7 %) | 43 s (poses 24 s, layout 19 s on CPU) | 8.1 GB peak, 12.8 GB RSS |
| The living room alone with the set's focal lengths | 9.19 × 2.88 × 2.62 (−3.2 %, −2.9 %, −3.0 %) | — | 35 s (poses 23 s, layout 12 s on CPU) | 7.1 GB peak |

Before the Mac, the plumbing was checked on the CPU in the session with a ray-cast textured box (5 × 4 × 2.7 m, known
cameras): 4.03 × 5.04 × 2.69 m; and two rooms of different photo counts (5 × 4 and 2.2 × 2.9 m): 5.06 × 4.03 × 2.66 and
2.22 × 2.93 × 2.66, the wall between them 0.14 m (0.15 built). A first try where each corner was seen by one camera only
shrank the room by ~30 % while every preview still lined up: PolyLayout fixes a wall by parallax between photos.

What it says: **PolyLayout itself is accurate** (within ~2–4 % of the set, both rooms, floor and ceiling within 1.5 %),
and the error is in the cameras: MapAnything guessed a ~400 px focal length for these renders where the set's is 533 px
(25 % wide), which shortens a long room; and it could not pose the bathroom (plain wood boards on every wall, no
window, nothing for it to match) nor place two rooms that share no view.

With the focal lengths given (as a phone photo's EXIF gives them, and the server reads EXIF itself) the whole job lands
**within 2 % on the living room and 4–10 % on the bare bathroom, in 43 s**. So: photos from a phone (EXIF focal) work;
renders or screenshots without EXIF should pass `intrinsics`, and the confidence says so (0.7 when focal lengths were
guessed). Previews of the run are in the session's `lab/out/poly-test2/`.

## Flaws

- **Focal lengths matter most.** Without EXIF or `intrinsics`, MapAnything's guess can make a room 15 % short. The
  confidence drops to ≤ 0.7 then, and `stats.intrinsics_known` says how many were known.
- **Bare rooms are weak.** The all-wood bathroom with no window came out 10 % deep even with focal lengths; MapAnything
  has little to match on plain walls. `known.ceiling_m` or `known.measurement` pins the scale.
- **Overlap is required.** Each corner must be seen from two places (PolyLayout fixes a wall by parallax). A set of
  photos that each see one corner gives a room ~30 % small with previews that still look right.
- **Room grouping is the caller's.** Without `rooms`, all photos are one room; there is no automatic split.
- **No doors or windows.** `doors` and `windows` are always empty: PolyLayout outputs walls, floor and ceiling only.
- **Line segments come from OpenCV's LSD**, not DeepLSD as in the paper (DeepLSD's weights and build were not worth it on
  macOS); fit scores of 0.3–0.5 on good results suggest some loss.
- **`fit_score` is relative** (mean edge response along the drawn walls), not a metric error; read it as a sanity check.
- PolyLayout on MPS is 5× slower than CPU here (93 s against 18 s) and gives the same rooms; the server uses the CPU.
