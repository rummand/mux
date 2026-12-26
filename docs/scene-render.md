# Scene renders on mux (2026-12-16)

Thread's Sets builds a set out of grey parts named by material slot. This route is the hidden builder behind it:
Thread sends the set as a GLB with its cameras, a sky and a few words of dressing; Blender 5.3.1, headless on the Mac
Studio, gives every surface a real material, lays a ground to the horizon, puts the sun where Thread puts it, scatters
CC0 plants where the ground is open, and renders each camera with Cycles on the Metal GPU: a colour picture and an exact
16-bit depth. There is no model here and nothing is generated: the realism is the path tracer's and the photographed
textures'. Owner's bar: *more real than real*.

- Route and kind `scene-render`; mux model `blender` (on the Railway gateway `mac-studio/blender`).
- The same server also renders Thread's Performer takes as grey clips (`POST /v1/scenes/performances`, Eevee, MPFB's
  MakeHuman with ARKit face units), in the same queue: `docs/performer-render.md`.
- Server: `server/scene/scene_server.py`, launchd `com.mux.scene-render`, 127.0.0.1:**8319** (8312–8317 are images,
  video, measure, video-camera, backdrop, video-subject; 8318 and 8320–8327 are taken by other services).
- One Blender process per render (`Blender -b --factory-startup --python server/scene/render_scene.py -- job.json`), so
  nothing stays in memory between renders. A GUI Blender (the MCP add-on's, :9876) is a different process, never touched.

## The contract (Thread is built against it)

```
POST /v1/scenes/renders   (model "scene-render", optional: the route is the default)
{ glb_b64,                                  // the set: one node per part; materials named by slot; extras.thread = {kind, name, words, material?: {base, roughness, metal, words}, slots?: {<slot>: {base, roughness, metal, words}}}
  cameras: [{ id, pos: [x,y,z], quat: [x,y,z,w], focalMm, sensorMm: [w,h] }],   // Sets: metres, y up, a camera with no turn looks down −z
  size: "1600x900",                         // 64–4096 a side, ≤ 9.4 MP
  sky: { preset: "noon"|"morning"|"golden"|"dusk"|"night"|"overcast", time?: "HH:MM", sunAzimuth?, sunElevation?, north? },
  dress: { ground?: "earth"|"grass"|"gravel"|"asphalt"|"none", look?: "words", interiorLight?: 0..10,
           vegetation?: 0..1 | { amount?: 0..1, seed?, keepClear?: [[x,y,z] | {pos, quat?, focalMm?, sensorMm?}], flowers?: 0..1, reach?: 4..60 } },
  quality: "draft" | "final",               // 32 or 256 samples (adaptive), denoised (OpenImageDenoise on the GPU)
  passes: ["colour", "depth"],
  exposure?: -10..10 }                      // one EV for every camera (a take's frames as stills); without it each camera is metered
→ 202 { id, status: "queued", model: "scene-render" }
GET  /v1/scenes/renders/{id}               → { id, status, progress 0..1, cameras, passes, error?, stats?: { seconds, peak_gb, samples, quality, size, triangles, device, plants, sky, cameras: [{id, colour_s, depth_s, exposure, depth_min_m, depth_max_m, covered}] } }
GET  /v1/scenes/renders/{id}/colour?camera=<id>  → image/png (8-bit sRGB)
GET  /v1/scenes/renders/{id}/depth?camera=<id>   → image/png 16-bit grey, Z-depth in mm (0 none, 65535 = 65.535 m or more)
POST /v1/scenes/renders/{id}/cancel → { id, status }
```

- `camera=` may be left out when the render has one camera; a camera it does not have is 404, no camera with several
  is 400, a picture of a render not done yet is 409.
- Busy (the Mac lacks the memory, or 4 renders already wait) is 503 `all_models_failed` from mux, saying why in words
  (the server's own answer is 429 `busy`/`queue_full`). Results are kept one hour, then 404.
- `extras.thread` may also be the older export's `thread: "part"` with `kind` beside it; both are read.
- **Per-slot materials** (2026-12-18, Thread's `setMaterial` with `slot`): `extras.thread.slots` gives one slot its own
  material, over the part's (a house's `trim` in corten, its `lining` and `soffit` in light oak; a kit piece's slot
  words, "oiled oak"). A material whose words say corten keeps the corten shader (its base colour is the swatch). **A kit
  piece's mesh** carries extras of its own (`kind: "kit"`): it is now dressed by its part's `material` and `slots`
  (before, no kit piece's material reached Blender). Library additions: `travertine`, `boucle`, `linen`.
- **Thread's viewport ground plate** is marked `extras.thread.role: "ground"` (the string form `thread: "ground"` reads
  the same); `kind: "ground"` with no other role is read as the plate too (Sets' render export sent only that until
  2026-12-17, and the plate stayed under mux's ground as pale rock). A set's own terrain, roads and buildings are parts
  with their own kind (`terrain`, `road`, ...) and are always kept and dressed, whatever they are named.
- Extras the contract does not name: `sky.north` (degrees, where north points from −z, as the set document's `north`)
  and `seed` (Cycles' noise seed, default 0).
- `dress.interiorLight` (2026-12-17): how bright the rooms are lit when the lights are on, times the default (1; 0 none).
  A glass house at golden hour wants about 4–6 to glow warm through the glass. Left out, nothing changes.
- `dress.vegetation` as an object (2026-12-17) fixes where the plants grow, for a film rendered in batches (16 cameras
  a render): see *A film in batches: one meadow* below. A number is read as before.

## Cameras, sun and depth: Sets in Blender's terms (`server/scene/scene_lib.py`, tested)

- A Sets point (x, y, z) is Blender's (x, −z, y): a turn of +90° about x, the same Blender's glTF importer makes, so the
  set and the cameras agree. A camera's own axes are the same in both (looks down −z, +y up), so its Blender rotation
  is that turn times its quat. Tested for any turn: forward, up and right map as points do.
- Lens: Thread's `frameMm` — the part of the sensor the picture uses (full height when the sensor is wider than the
  picture, else full width) — becomes Blender's sensor with `sensor_fit = VERTICAL`, so the field of view is Thread's
  `fovY` exactly. No principal-point shift (the contract has none).
- Sun: Thread's clock (`sky.ts` `sunOf`: up at 04:30 ENE, 60° at noon in the south, down at 19:30), or the request's
  azimuth/elevation. Blender's sky `sun_rotation` is the azimuth clockwise from north = +y (measured on the Mac: 0°
  lights +y, 90° lights +x).
- Depth: a second pass with every surface replaced by Camera Data's *View Z Depth* as emission (distance along the
  camera's axis, as Thread's takes measure it, not along the ray), one sample at each pixel's centre (pixel filter
  0.01, no denoise), written as float EXR and converted to millimetres. Glass (glazing, see-through slots) lets the ray
  on to what is behind, as Thread's passes do; leaf cut-outs keep their holes (their alpha); the sky is 0.
  **Proven exact:** the house's side camera over flat ground, every pixel against the analytic depth of its row: worst
  error 0.5 mm (the rounding). Found on the way: a single 40 km ground quad cost up to 3 mm (float precision where a ray
  meets a huge triangle); the ground is now a grid with 20 m cells near the set.

## The dressing (`server/scene/materials.py` + `render_scene.py`)

How a surface gets its material, in order (each step overrides the one before):

1. **Its slot** — the GLB material's name (`door~0.2`, an OBJ's `door_0_2`, Blender's `.001` come back to the slot). A
   name that is no slot is read as material words (the kit's slots are words: "oiled oak", "galvanised steel").
2. **The part's kind** where that changes the default (a house's roof slot is its black steel edge; a building's glass
   is a curtain wall with no rooms behind it), and a weathered-plate house (it has `rust`/`patina` slots) is corten.
3. **The part's words** (`extras.thread.words`): phrases naming a slot go to it ("slate roof", "white window frames");
   the rest go to the main surfaces (wall, cladding, box, sign). Glazing, glass, lamps, stand-ins, water and markings
   are never re-dressed by part words, and glass words never make an opaque wall see-through ("glass walls").
4. **`extras.thread.material`**: its words, then its numbers (`base` as `#rrggbb` or 0–1 sRGB, `roughness`, `metal`).

Words: material nouns pick the material (~120 of them: brick, render, oak, walnut, corten, galvanised, slate, tarmac,
canvas, …), colour words tint (45 colours with light/pale/dark/deep), finish words set roughness (polished, satin,
matte, brushed, oiled, weathered, wet, …), and weathered/dirty/aged add grime.

| slot | material | slot | material |
|---|---|---|---|
| wall | plaster (render) | roof | membrane; house: black steel |
| glass | curtain wall (lit panes at dusk) | window | aluminium frame |
| glazing | thin clear glass (see-through) | base | concrete |
| road, asphalt | asphalt (photo texture, cracks) | pavement | concrete slabs |
| kerb | granite | marking | road paint |
| terrain, ground | grass, rock on slopes | grass | grass |
| water | deep water, wave bump | quay | stone |
| floor | oak; room: concrete | ceiling | plaster |
| cladding | timber boards; weathered plate: corten | lining | oak |
| trim, frame, soffit, gutter, chassis | black steel | door | painted wood; weathered plate: corten |
| deck, steps | decking | wheel | rubber |
| lamp | warm emission (dimmed by day) | rust, patina | corten, lighter / darker |
| standin* | matte grey mannequin | sign, box | painted metal, neutral |

Every material: a photographed CC0 texture set where one fits (colour, roughness, height), box-projected in metres from
object coordinates so Thread's meshes need no UVs; a procedural stand-in when the texture is not on the Mac (brick,
planks, tiles, corrugation, rust, noise); grime and colour drift over world metres so nothing a camera sees is one flat
colour; a bevelled edge highlight in `final`. Glass is thin architectural glass (no refraction offset, Fresnel
reflection); water is dark, clear and rippled; stand-ins are matte grey mannequins, so a person reads as a person and
never as anyone.

**Sky and light.** Noon, morning, golden and dusk: Blender 5's physical *multiple scattering* sky with its sun disc (low
noise at 32 samples on the measured sets). Overcast and night: CC0 HDRIs (a pure overcast sky; a clear night sky) with
the moon as a cool sun lamp, opposite the sun and at least 25° up, as Thread's viewport has it. Golden, dusk and night
turn the lights on: warm point lights inside houses and rooms (one per 3.5 m of length), lamps at full strength,
buildings' curtain walls with lit panes. Thread's own lamps (KHR_lights_punctual) keep their power. **Exposure is metered
per camera**, as a camera does: a 192-pixel pre-render in scene light, centre-weighted log-average luminance to middle
grey, ignoring the brightest 2 %, then the preset's bias (golden −0.35 EV, dusk −1.1, night −2, overcast +0.25). AgX
with Medium High Contrast. The far ground fades to the horizon's colour with distance, as air does.

**Ground** (`dress.ground`): a grid to the horizon (20 km), 4 mm under the set's own surfaces; Thread's viewport ground
plate (role or kind `"ground"`, above) is removed; the set's terrain parts stay (`none` keeps the plate and adds nothing). Grass is Poly Haven's leafy grass with its colour pulled to a
living green (every grass set there is dry); `look: "dry"`/`"autumn"` keeps it dry.

**Plants** (`dress.vegetation` 0..1): trees (3.4–5 m), shrubs (1–2 m) and, with grass or terrain, ground cover (tufts
and low plants, up to 18 a square metre within 16 m of each camera). Each one is placed by a ray down onto the ground:
only open ground takes a plant (the added ground, or terrain, grass or earth slots — never a road, roof, deck or
water), clear of every part's footprint, never between a camera and the set (trees), never in the first metres in
front of a lens. They are instances from a prepared library through Geometry Nodes (one object per group, however many
plants). At 0.5 the street had 163 trees, 748 shrubs and 10,733 tufts.

**A film in batches: one meadow** (`dress.vegetation` as an object, 2026-12-17). A number scatters from the request's
cameras (where they look, a ring of tufts round each), so a film's batches of 16 frames would each grow a different
meadow and the film would flicker. With `seed`, where every plant grows depends on the set, the seed and `keepClear`
only, never on the request's cameras or its Cycles `seed`: every batch builds the identical scatter (`scene_lib.plant_spec`,
tested). `keepClear` is every camera of the whole film (up to 2,000; a camera as in `cameras`, or a point `[x,y,z]` kept
clear by distance only): no tree stands between any of them and the set, and shrubs and tufts keep their first metres
in front of each lens clear (with a fixed scatter each plant checks the cameras within 8 m of it). The ground cover
fills the 1 m cells within `reach` metres (default 16) of any kept-clear point (round the set when there are none), up
to 18 a square metre at `amount` 1 (at most 80,000). `flowers` (0..1, only when asked for) adds wildflowers among it,
dandelions and celandine, `flowers × ½` as many as the tufts. The request's cameras must be among `keepClear` for
the clearance to hold for them. Thread's homepage fly-by (240 frames, 15 renders): amount 0.6, seed 7, reach 28,
flowers 0.35 grew 47 trees, 215 shrubs, 45,370 tufts and 7,939 flowers in every batch; a 4-camera draft of it at
640 × 360 took 15 s, peak 10.6 GB.

**Look words** (`dress.look`): wet/rain (roads, paving and ground near-mirror with a clear coat), mist/fog/haze (a
volume over the set), dry/autumn (grass left dry), snow (the ground snow), lights on / lights off. Other words are
ignored (said here so Thread can show it).

## Assets and licences (read 2026-12-16)

- **Blender 5.3.1** — GPL-2.0-or-later. Run as a program; mux does not link it or ship it. What Blender renders is not
  covered by the GPL: the pictures are ours. Cycles is Apache-2.0.
- **Poly Haven assets — CC0 1.0 Universal** (polyhaven.com/license): public domain, no conditions, commercial use and
  changes allowed, no attribution required. Credited anyway, below. Fetched once by `server/scene/fetch_assets.py` into
  `~/.mux/scene-assets` (380 MB, plus `plants.blend` 567 MB made from them by `prepare_plants.py`, written beside it
  and swapped in whole so a render reading it never sees half a file), each asset pinned
  by Poly Haven's `files_hash` (a changed asset is not taken without `--update`), every file checked against Poly
  Haven's MD5, a 2 GB cap and 15 GB of disk kept free. No cloud model is ever called.

| asset | kind | used for | by | pinned `files_hash` |
|---|---|---|---|---|
| red_brick_03 | texture 2k | brick | Rob Tuytel | `aafb7cb55b99` |
| concrete_floor_02 | texture 2k | concrete | Rob Tuytel | `b047f5c1c115` |
| asphalt_02 | texture 2k | asphalt | Rob Tuytel | `2839a331f389` |
| white_plaster_02 | texture 2k | plaster | Rob Tuytel | `508068441dd2` |
| oak_veneer_01 | texture 2k | oak | Jenelle van Heerden | `a443b579da00` |
| wood_floor_deck | texture 2k | decking | Dimitrios Savva | `3e27c4f1228d` |
| weathered_planks | texture 2k | timber boards | Dario Barresi, Dimitrios Savva | `d1e9bc9a7a2b` |
| leafy_grass | texture 2k | grass ground | Charlotte Baglioni | `90fd49a21ddf` |
| brown_mud_dry | texture 2k | earth ground | Rob Tuytel | `bc73d5f8aa2c` |
| sandy_gravel_02 | texture 2k | gravel | Dario Barresi | `d8350a4c74bb` |
| concrete_pavement | texture 2k | pavement | Charlotte Baglioni | `13659c72c131` |
| granite_tile | texture 2k | granite (kerbs, stone) | Charlotte Baglioni | `e9721ed5c35b` |
| roof_slates_02 | texture 2k | slate roof | Rob Tuytel | `747e15373011` |
| clay_roof_tiles_02 | texture 2k | clay tile roof | Amal Kumar | `a9f30dc8f73f` |
| corrugated_iron | texture 2k | corrugated metal | Jenelle van Heerden, Dimitrios Savva | `32412884f452` |
| rust_coarse_01 | texture 2k | corten and rust | Dimitrios Savva, Rico Cilliers | `c20faac0db66` |
| cobblestone_floor_04 | texture 2k | cobbles | Rob Tuytel | `6e3f61fcc650` |
| rocks_ground_02 | texture 2k | rock on steep terrain | Rob Tuytel | `46c727637c50` |
| island_tree_01 | model 1k | trees | Rob Tuytel, Rico Cilliers | `8ae1db629c59` |
| island_tree_02 | model 1k | trees | Rob Tuytel, Rico Cilliers | `3a84f533aea7` |
| tree_small_02 | model 1k | trees | Rico Cilliers | `037f0625ac1e` |
| shrub_01 | model 1k | ground cover | Rico Cilliers | `b962e00abd51` |
| shrub_02 | model 1k | shrubs | Rico Cilliers | `b8a0252030e2` |
| shrub_03 | model 1k | ground cover | Rico Cilliers | `54def63266ae` |
| shrub_04 | model 1k | ground cover | Rico Cilliers | `e2ec49df49d4` |
| grass_medium_01 | model 1k | ground cover (tufts) | Rob Tuytel, Rico Cilliers | `3566804217f7` |
| grass_bermuda_01 | model 1k | fetched, not used yet (tufts too small to read) | Rico Cilliers | `323cb789e567` |
| dandelion_01 | model 1k | wildflowers (`flowers`) | Rob Tuytel, Rico Cilliers | `1aaae5d9ce75` |
| celandine_01 | model 1k | wildflowers (`flowers`) | Rob Tuytel, Rico Cilliers | `52e824a80f90` |
| overcast_soil_puresky | HDRI 4k | overcast sky | Jarod Guest, Sergej Majboroda | `9033f81c52e2` |
| rogland_clear_night | HDRI 4k | night sky | Greg Zaal | `ade06803bec7` |

Without the assets everything still renders: procedural materials and plain procedural trees.

## Memory and the busy answer

Cycles on Metal sizes its path states for all 60 GPU cores: **10.3 GB for a lit cube** before any scene. The server
runs Blender with `CYCLES_CONCURRENT_STATES_FACTOR=0.25` (`MUX_SCENE_STATES_FACTOR`): the house final went from
13.4 GB to 6.2 GB at the same speed (13.0 → 12.4 s); 0.5 gave 7.6 GB. While Blender runs, the server reads its
physical footprint (`proc_pid_rusage` `ri_phys_footprint`: what Activity Monitor shows, Metal's buffers included) every
half second: that is `stats.peak_gb`, and past `MUX_SCENE_MAX_GB` (40) the render is stopped as `out_of_memory`. A
render starts only with `MUX_SCENE_NEED_GB` (8) free; when the Mac lacks it the answer is 429 busy (mux: 503 in words),
and `/v1/models` says `need_gb` so mux's `roomForService` unloads idle models first. A render with no word from
Blender for 5 minutes, or over an hour, is stopped. Cancel stops Blender at once (its process group: TERM, then KILL).

## Measured on the Mac (M3 Ultra, 96 GB, 60-core GPU; 2026-12-16)

Blender 5.3.1, 1600 × 900, golden hour (18:45), times through the scene server from POST to done, warm (the very
first render on a Mac also compiles Cycles' Metal kernels once: 54 s; cached after).

| set | cameras | quality | seconds | peak GB | notes |
|---|---|---|---|---|---|
| house, 3,852 triangles (Thread's pavilion), earth | 2 | draft (32) | **4.0** | **6.1** | |
| house | 2 | final (256) | **12.6** | **6.0** | |
| house + vegetation 0.5, grass (35 trees, 160 shrubs, 7,238 tufts) | 1 (800 × 450) | draft | 5.5 | 10.8 | |
| street, 198,834 triangles, grass, vegetation 0.5 (163 trees, 748 shrubs, 10,733 tufts) | 3 | draft | 134.4 | 24.8 | before the plant library: ~106 s of it setup |
| street | 3 | final | 148.0 | 24.0 | before the plant library |
| street, again with the plant library | 3 | draft, final | not measured yet | | swap stayed at 31.7 GB (over the 30 GB rule) for 40 min: `./deploy/scene-render.sh --measure` |

Per camera on the street, colour took 2.4–4.4 s draft and 8.8–14.2 s final at 1600 × 900, depth 4–7 s; the rest was
the set's import and dressing. That setup (~106 s) and the 24.8 GB peak came from importing the multi-million-polygon
plant glTFs on every render and making 11,000 objects; `prepare_plants.py` (once) and Geometry Nodes instancing replace
both — on the house with plants the render fell from 13.5 s to 5.5 s. The street with them is the next measurement.

Pictures (on the Mac): `~/.mux/scene-render/out/house-{draft,final}/colour-{side,corner}.png`,
`~/.mux/scene-render/out/street-{draft,final}/colour-{street,window,meadow}.png`, with their `depth-*.png`.

## What is proven and what is not

Proven on the Mac:
- The whole path: GLB → Blender headless → dressed → Cycles on Metal → colour and 16-bit depth, per camera, through
  the server; cancel, busy, expiry and clean-up (stub tests and real runs).
- Depth exact to the millimetre against geometry; Sets cameras land where the prototype's camera was (the owner's
  side photo of the house, re-rendered from the contract's camera).
- Golden, noon and morning look right by eye: warm low sun and long shadows, a believable sky, glass reflecting the sky
  and the buildings opposite, corten, oak, asphalt with cracks, brick and render.

Not proven yet:
- **The street re-measured with the plant library**, and the fix that lets plants grow on undulating terrain (the
  street's meadow had counted as an obstacle to itself; found on the old run's meadow camera, fixed after it).
- **A GLB exported by Thread itself** (its `exportSet.ts` with `extras.thread = {kind, name, words}`): the house came
  from Thread's OBJ and the street was made here in Thread's terms. The first real export should be rendered and looked
  at; the slot names and extras it writes are what this reads.
- Dusk, night and overcast by eye on a real set (they run; the exposure biases are first guesses), and practical lamps'
  brightness from Thread's lumens (the glTF importer's watts).
- Very large sets (a district, millions of triangles), and sets with Thread's backdrop dome inside (kept, unlit, as
  imported).
- Wet, mist and snow looks (written, not looked at).

## Running it

```sh
# Mac, after the branch is merged and mux rebuilt (npm run build && launchctl kickstart -k gui/$(id -u)/com.mux.server):
./deploy/scene-render.sh             # Blender check, assets once, agent, model + route, a test render of the house
./deploy/scene-render.sh --measure   # the table above: house and street, draft and final
./deploy/scene-render.sh --railway   # Railway mux from origin/main, scene-render allowed for `thread`
```

Tests without Blender: `python3 server/scene/test_scene_lib.py` (request, cameras, sun, depth PNG, material library),
`python3 server/scene/test_scene_server.py` (the job API with a stub Blender), `server/test/scene.test.ts` (mux's
gateway, the node path, busy and memory). A real render: `python3 server/scene/try_scene.py --glb … --set house|street`.
