# LoRAs on mux (2026-12-23)

The owner said "Go" on 2026-12-23 to phases 1 and 2 of Thread's proposal (`docs/proposals/2026-12-23-loras.html` in
Thread): a LoRA library on mux, LoRAs on FLUX.2 klein images (phase 1) and LTX-2.3 camera LoRAs on `video-hq` (phase 2).
Phases 3–5 are not built. **Everything here is tested with stand-ins only; nothing has run on the Mac yet** — the
owner runs `./deploy/loras.sh` for the first real image and clip.

## The library

- Files: `~/.mux/loras/<family>/<id>.safetensors`; rows in mux's database (`loras`, `server/src/loras.ts`).
- **Safetensors only, header only.** mux reads the 8-byte length and the JSON header (≤ 100 MB, every tensor's dtype,
  shape and offsets checked against the file) and nothing else: no pickle, no code, nothing executed. At most **2.5 GB** (raised from 2 GB on 2026-12-23 for Lightricks' 2.2 GB jib and static LoRAs).
  The **SHA-256** is computed while the file is written, stored, and checked again before a request uses the file (once
  per size and mtime: a file changed on disk is hashed again and refused, `lora_corrupt`).
- Sources: **huggingface.co** and **civitai.com**, https only, or an upload. Downloads redirect to the sites' own storage,
  so each hop is checked: Hugging Face's hops stay on `*.huggingface.co` / `*.hf.co` (CDN, Xet bridge); Civitai's on
  `*.civitai.com` and its delivery bucket (`*.r2.cloudflarestorage.com`). A token goes only to its own site:
  `HF_TOKEN` (already in mux's env, for gated repos) to huggingface.co, `CIVITAI_TOKEN` (optional, put it in
  `~/.mux/mux.env`; never in the repo) to civitai.com. Hugging Face fetches are pinned to the commit the revision named
  at the time (`revision` is the commit sha) and checked against the file's LFS SHA-256 when the Hub gives one.
- Ownership: a LoRA a tenant added is that tenant's; others neither see, use nor delete it (404, never "exists").
  Built-ins and the admin's are shared (`owner_tenant: null`), optionally to some tenants only (`tenants`). The Railway
  gateway is one tenant on the Mac (`gateway-railway`); it names its caller in `x-mux-lora-tenant`, and the Mac keeps
  each of its tenants apart (`gateway-railway:thread`). The header counts only from a `gateway-…` tenant (made by
  joining a node) and the gateway always writes it itself.
- A tenant sees a LoRA only on routes its `allowed` list opens (as for everything else on mux): a camera LoRA needs
  `+video-hq`.

### Which model a LoRA is for

From the header's tensor names and shapes and its metadata, checked against published LoRAs through the Hugging Face API
on 2026-12-23 (headers only, by range request):

| Family | Tell | Checked on |
|---|---|---|
| `flux2` — FLUX.2 [klein] 4B → routes `image`, `image-edit` | double blocks (`double_blocks` / `transformer_blocks`) ≤ 5, single blocks ≤ 20, q/k/v input 3072 wide, and something only FLUX.2 has: `to_qkv_mlp_proj`, `double_stream_modulation_*`, an MLP 18432 wide, a 7680-wide text input, or metadata naming flux2/klein | `Limbicnation/pixel-art-lora` (diffusers and ComfyUI files), `kphil01/flux.2-klein-4b-sim-to-real` (ai-toolkit, BFL names, `ss_base_model_version: flux2_klein_4b`), `rhinoc/xpixel-flux2` |
| `flux2-9b` — FLUX.2 [klein] 9B → routes `image-9b`, `image-edit-9b` (2026-12-28, for LoRAs trained on the klein Base 9B, docs/lora-training.md) | as `flux2`, but 4096 wide, ≤ 8 double and ≤ 24 single blocks, an MLP 24576 wide or a 12288-wide text input | mux's own Base 9B trainings; shaped after `dx8152/Flux2-Klein-9B-Consistency` |
| `flux3` — FLUX 3 Image Klein → route `image-edit-hq` | `mode_blocks.*` / `content_mode_blocks.*` / `txt_mode_blocks.*`, ≤ 28 single blocks, 3072 wide, or metadata naming flux3 | `liseolb9-eng/web2n-flux3-klein-lora`, `SimpleTuner/flux-3-klein-image-photo-aesthetics-distilled-assisted-1024` |
| `ltx2` — LTX-2.3 → route `video-hq` | `transformer_blocks.N.attn1/attn2…` (48 blocks, 4096 wide); `model_version` 2.3.x when the metadata gives one, another version refused | `Lightricks/LTX-2.3-22b-IC-LoRA-Union-Control` (`model_version: 2.3.0`) |
| `hunyuan15` — HunyuanVideo 1.5 → route `video-hunyuan` (2026-12-25) | Tencent's / ComfyUI's / musubi's `double_blocks.N.img_attn_q` … `txt_mlp.fc2` (or kohya's `lora_unet_double_blocks_N_…`), or diffusers' `transformer_blocks.N.attn.add_q_proj` … with no single blocks; ≤ 54 blocks, 2048 wide | shaped after MrReclusive666's HyV 1.5 LoRAs (Civitai; stand-ins only, docs/video-hunyuan.md) |
| `wan22` — Wan 2.2 A14B → route `video-wan` (2026-12-25) | `blocks.N.self_attn\|cross_attn.q\|k\|v\|o`, `blocks.N.ffn.0\|2`, 5120 wide, ≤ 40 blocks; kohya names refused (mlx-video would not apply them). A file per expert, `<id>-high` / `<id>-low`, the partner added by mux | `lightx2v/Wan2.2-Lightning`, `lopi999/Wan2.2-I2V_General-NSFW-LoRA` (docs/video-wan.md) |

Refused as `family_unsupported`: FLUX.1 (19/38 blocks, MLP 12288), FLUX.2 dev (6144 wide), LTX versions other than 2.3, SD/SDXL text-encoder LoRAs, anything else.
**A limit of a header-only check:** Lightricks' LTX-2 19B LoRAs have the same names and shapes as LTX-2.3's and no
`model_version`, so they pass as `ltx2`; nothing in the file tells them apart.

### Refusals

By the name, trigger words, file name, the source's tags and titles, and the file's metadata (titles, the kohya training
tags `ss_tag_frequency`): a real person (`likeness`: "celebrity", "lookalike", "deepfake", "actress", … and Civitai's own
`poi` flag), illegal content (`refused_content`: words about minors in sexual content, non-consent, …), and adult content
(`adult`: "nsfw", "nude", …, Hugging Face's `not-for-all-audiences`, Civitai's `nsfw` / R and above). Words are matched whole ("Essex" is not "sex"). A Civitai LoRA whose model data cannot be read is refused,
since its flags cannot be checked. Words cannot catch a LoRA that is only a person's name: that is also the tenants' rule
(LTX's Attachment A, no impersonation without consent), and Thread's consent protections stay as they are.

### Adult LoRAs (2026-12-25; one gate for every family that takes them)

Owner, 2026-12-25: *"ADD these Wan and Hunyuan have community adult add-ons"*; and for LTX: *"We don't care we are in
development mode."*

- **Families that take them** (`LORA_FAMILIES[…].adult`): `wan22` (video-wan, docs/video-wan.md), `hunyuan15`
  (video-hunyuan, docs/video-hunyuan.md), `ltx2` (video-hq, docs/video-hq.md) and, since 2026-12-27, `flux2` (FLUX.2
  klein 4B on image / image-edit: shared to the tenant `owner` only, the AI label burned in, an edit needs
  `image_source`; docs/adult-loras.md). For any other family an adult LoRA is refused as `adult`, as before.
- **Only the admin adds one** (`adult: true`); a tenant's own adult LoRA is refused (`adult`). Illegal content, minors,
  a real person and non-consent are refused exactly as before, adult or not; with an adult LoRA on a request, a prompt
  about minors or non-consent is refused too (`refused_content`). The AI label stays burned in on every video route.
- **Who sees and uses them — the Mac decides:** a tenant with `+adult-loras` (default off). A Railway tenant needs
  `+adult-loras` on Railway (the gateway then sends `x-mux-lora-adult: 1`) **and** this Mac's `gateway-railway` must name
  it, `+adult-loras:<tenant>` (or the older blanket `+adult-loras`, which passes on every Railway tenant Railway opted
  in). The header alone never opens them. Not opted in: the LoRA is not seen and not usable (`lora_not_found`).
- **Built-in sets**, one selector: `POST /api/admin/loras/builtins?set=<set>` or a JSON body `{"set": "<set>"}`:
  `ltx-camera` (default; `camera` too), `wan-adult`, `hunyuan-adult`, `ltx-adult`, `klein-adult`. Each pinned by SHA-256. Civitai's
  downloads need a key: owner, put `CIVITAI_TOKEN=<key>` in `~/.mux/civitai.env` (chmod 600); mux reads it on each use,
  never logs it, sends it only to civitai.com; without it a Civitai built-in answers `needs_civitai_token`.

| Set | LoRAs | Source |
|---|---|---|
| `wan-adult` | `wan-general-nsfw-high/-low`, `wan-dr34ml4y-high/-low` | docs/video-wan.md |
| `hunyuan-adult` | `hv15-nsfw-core`, `hv15-nsfw-refiner`, `hv15-male-anatomy` (MrReclusive666, Civitai) | docs/video-hunyuan.md |
| `ltx-adult` | `ltx-dr34ml4y` (DR34ML4Y v3 for LTX-2.3, Civitai version 3082662, SHA-256 `79aa47aa…347efc`) | docs/video-hq.md |
| `klein-adult` | `klein-party-time` (Party Time v2.1 klein 4B), `klein-nsfw-fixes` (Klein Fixes NSFW 4B); tenant `owner` only | docs/adult-loras.md |

**LTX's licence:** Lightricks' Acceptable Use Policy (part of the LTX-2 Community License) bars sexually explicit
output. The owner decided on 2026-12-25 to allow adult LoRAs on LTX-2.3 anyway — *"We don't care we are in development
mode."* Recorded here and in docs/video-hq.md: **raise it with the owner again before any public or paid use.**

## The API (the contract with Thread)

```
GET    /v1/loras            → {data: Lora[]}  this key's LoRAs and the shared ones on its routes
GET    /v1/loras/{id}       → Lora            (status "fetching" | "ready" | "failed", error when failed)
POST   /v1/loras            JSON {url, file?, revision?, name?, licence?, credit?, trigger_words?, default_scale?, kind?}
                            → 202 {id, status: "fetching"};  multipart with `file` (+ the same fields) → 201 Lora
DELETE /v1/loras/{id}       → 204 (the tenant that added it; a shared one: 403)
/api/admin/loras            GET, POST (also `id`, `sha256` to pin, `tenants`), PATCH /{id} {owner_tenant, tenants, name,
                            licence, credit, kind, default_scale, trigger_words}, DELETE /{id}
Lora = {id, name, family, routes, kind, licence, credit, source_url, revision?, trigger_words, default_scale, size_bytes,
        sha256, owner_tenant, added_at, status, error?, notes}
POST /api/admin/loras/builtins → 202 {data: [{id, status}]}  fetch the built-in camera LoRAs that are missing
```

On a request — `/v1/images/generations` (JSON), `/v1/images/edits` (a multipart field `loras` holding the JSON) and
`/v1/videos/generations`: `loras: [{id, scale}]`, at most 3, scale 0–2 (none: the LoRA's `default_scale`).

- One family per request, and it must match the route's models: the route's candidates are narrowed to that family;
  none left → 400 `lora_family_mismatch` (never dropped). Unknown or not this key's → 400 `lora_not_found`. More than 3
  or a scale out of range → 400 `invalid_request`.
- Image answers and the video job (on create and on every status) carry `loras_applied: [{id, scale, sha256}]`, written
  by the model server that applied them.
- `/v1/images/jobs` (Qwen-Image-2.1) takes no LoRAs: 400 rather than dropping them.
- Other errors: `not_safetensors`, `too_large`, `family_unsupported`, `likeness`, `refused_content`, `adult`,
  `source_refused` (a host or a redirect outside the two sites), `fetch_failed`, `sha256_mismatch`, `lora_corrupt`,
  `lora_in_use` (a delete while a request holds it).
- Every Lora also carries `notes` (the camera built-ins: trained for LTX-2 19B, a trial on LTX-2.3).

### Through Railway

The gateway has no library: `/v1/loras` (and `/api/admin/loras`) go to the node (`MUX_LORA_NODE`, else the first mux node
online) as `gateway-railway` with `x-mux-lora-tenant: <caller>`, an upload is **streamed** through (never held), and the
list is narrowed again to the caller's own routes. On a generation the gateway checks the field's shape, keeps only the
route's node models that take LoRAs, and sends the ids on; the Mac resolves them. A node's `lora_family_mismatch`
makes the gateway try the route's next model (so `image-edit-hq` with a FLUX.2 LoRA lands on its klein fallback).

## Engines

### Phase 1: mflux 0.24.0 — FLUX.2 klein 4B (`image`, `image-edit`) and FLUX 3 Image Klein (`image-edit-hq`)

Read in mflux 0.24.0's source: `Flux2Klein`, `Flux2KleinEdit` and `Flux3Klein*` take `lora_paths`, `lora_scales` and
`bake_lora=True` in their constructors (`Flux2Initializer._apply_lora` / `Flux3Initializer._apply_lora` →
`LoRALoader.load_and_apply_lora`), with mappings for diffusers, BFL/ComfyUI, kohya and LyCORIS LoKr names. The LoRAs
are **baked into the weights at load**, so `server/images/image_server.py` keeps one pipeline per (model, kind, LoRA
set): another set of LoRAs, or none after some, reloads the pipeline (seconds for klein 4B; FLUX 3 more). It takes
only files under `~/.mux/loras` (`MUX_LORA_DIR`) as mux resolved them; a path from anywhere else is refused.
Qwen-Image-2.1 takes none. Untested on the Mac: the load time with LoRAs, and mflux's bake on the pre-quantised q4
klein (`deploy/images.sh --q4`) and the q8 FLUX 3 weights.

### Phase 2: LTX-2.3 on `video-hq` (ltx-2-mlx v0.18.0)

Read in ltx-2-mlx v0.18.0 (`b82b97e3`): `--lora PATH STRENGTH` is repeatable on `generate` (all modes, `--distilled`
included: `_pending_loras`, fused into the transformer, or streamed per block with `--low-ram`) and on `ic-lora` (the
task LoRAs, fused or streamed together; their deltas add). So a camera LoRA and the Union-Control IC-LoRA run **at
once**: `hq_server.py` puts the IC-LoRA first (ltx-2-mlx reads the reference downscale factor from the LoRAs' metadata;
a camera LoRA has none) and the LoRAs after it; without control, `generate --distilled … --lora <file> <scale>`.
Untested on the Mac: the time and memory a LoRA adds (each one is ~0.3 GB at rank 32 and streamed with the blocks).

### The camera LoRAs: Lightricks' LTX-2 19B ones, a trial on LTX-2.3

Looked for on Hugging Face on 2026-12-23 (`author=Lightricks`): Lightricks' **LTX-2.3** LoRAs are IC-LoRAs (Union-Control,
Motion-Track, In/Outpainting, …) and Cinemagraph / Foley — **no camera-control LoRA**. Its camera LoRAs are for
**LTX-2 19B**. The owner said on 2026-12-23 *"Yes try the LTX-2 camera LoRAs"*: all seven are built in under the
contract's ids, **as a trial**. Their tensors have the same names and shapes as LTX-2.3's (48 blocks, 4096 wide, read
from their headers), so ltx-2-mlx loads them; how well the moves come through on 2.3 is what `deploy/loras.sh`'s clips
are for. Each one's `notes` says so; `kind: camera`, `family: ltx2`, `routes: ["video-hq"]`, shared with every tenant
allowed `+video-hq`. The list is `BUILTIN_LORAS` in `server/src/loras.ts`; `POST /api/admin/loras/builtins` fetches the
missing ones, each pinned to its commit and refused unless its SHA-256 is the one below.

| id | Repo (`Lightricks/…`) @ revision | Size | SHA-256 |
|---|---|---|---|
| `ltx-camera-dolly-in` | `LTX-2-19b-LoRA-Camera-Control-Dolly-In` @ `da9310669a50dd6224149eab903e0ce586936fc4` | 327 MB | `0da937d528ea619c95859ad0c5cab012c7213fe058b7cb289e2a513ec351f237` |
| `ltx-camera-dolly-out` | `…-Dolly-Out` @ `5e5fba47ca3c7aa7e8058490cfdbe3b67a115049` | 327 MB | `554c30e64fa57b6c98e059f1b3ccabc50ad85195aab0911aed317b714f8d644d` |
| `ltx-camera-dolly-left` | `…-Dolly-Left` @ `9259da7cb8283cf416eb8f79df55a434b0f9618b` | 327 MB | `fdd28ee1a53e5413d74b90064c7ec0fe98b78457b5da06c0c9c4ea5810d1f5f6` |
| `ltx-camera-dolly-right` | `…-Dolly-Right` @ `4494707e3b7f67fc574792b09aeb0a26a372823e` | 327 MB | `ee1a3a34dc21c6b61a4c5775756dd0fab8700e06dd35658c852c0127202aa5dd` |
| `ltx-camera-jib-up` | `…-Jib-Up` @ `e3d0e1565a6cc8a02424868edc935411013ae5ce` | 2.2 GB | `c4e8bd628238caf20079515ba2bce5770fa1108e6ed8c1d403a3179a68dce77f` |
| `ltx-camera-jib-down` | `…-Jib-Down` @ `65341c5c5e3722e73a413ddadde71b0202ed785f` | 2.2 GB | `5a2f72b231841f998a46b949271fa0bcec21012d4238a53e7eb4762bc828bee3` |
| `ltx-camera-static` | `…-Static` @ `502972f4be629c6067a5f520371fa893c8756a56` | 2.2 GB | `6b79aad7ecdd60aef07f39177d1ac225a6608806086af94848436fec432e2d0d` |

Files: `ltx-2-19b-lora-camera-control-<move>.safetensors`; 7.6 GB together in `~/.mux/loras/ltx2/`. Lightricks' card
advises describing the *destination* of the move in the prompt. Community LTX-2.3 camera LoRAs exist
(`elismasilva/LTX-2.3-LoRa-Camera-Controls`, `Muapi/camera-controls-ltx-2.3`) but are not Lightricks' and are not used.
If Lightricks publishes LTX-2.3 camera LoRAs, they replace these under the same ids (change `BUILTIN_LORAS`).

**The check** (`./deploy/loras.sh`): a first frame made like Thread's approved frames (route `image`, a sunlit museum
hall, 1344×768), then four 2 s clips from it at 768×448, seed 7: no LoRA, dolly-in, jib-up, static. Times and peaks are
printed; the clips go to `~/.mux/logs/loras-camera/` with `none-vs-dolly-in.mp4` (side by side) and `grid.mp4`
(none | dolly-in / jib-up | static) for the owner to judge.

## Licences and credit

- **Every LoRA keeps its own licence and credit beside it** (`licence`, `credit`, `source_url`, `revision`): from the
  Hub's card (`license` / `license_name`) or Civitai's model permissions when the caller gives none, else the safetensors'
  own `license` metadata. Under the owner's standing rule (research, not commercial, the world) a non-commercial or
  research licence does not keep a LoRA out; it is written down, and attribution and share-alike are kept. If a tenant
  starts charging for output made with a non-commercial LoRA, raise it with the owner first.
- A LoRA applied to a model is used with the base model's licence as well: FLUX.2 klein 4B (Apache-2.0), FLUX 3 Image
  Klein (FLUX Kommunity License v1.0), LTX-2.3 (LTX-2.x Community License, Attachment A — docs/video-hq.md).
- **Lightricks' camera LoRAs** (the seven built-ins): **LTX-2 Community License Agreement** (dated 2026-01-05, in each
  file's `license` metadata; github.com/Lightricks/LTX-2/blob/main/LICENSE-2): free for entities under USD 10 M annual
  revenue, Attachment A's use restrictions passed on to tenants (no deepfakes without consent, disclose AI output, …),
  AI disclosures kept. Credit: Lightricks, with the repo, on every one (`credit`).
- **The deploy test LoRA**: `Limbicnation/pixel-art-lora` @ `0ac8e5c3400a` (`pytorch_lora_weights.safetensors`, 310 MB,
  SHA-256 `72ac6e652196cd9f450d4d3256d197978d3fa690e22dc21361d3bd4fb4e8250e`), **Apache-2.0**, credit Limbicnation. Added
  for the test tenant only and deleted at the end of `deploy/loras.sh`.
- mflux: MIT. ltx-2-mlx: MIT.

## Running it

```sh
git pull --ff-only && npm ci && ./deploy/loras.sh   # library, build, restarts when idle, the seven camera LoRAs, a test image, four camera clips
./deploy/loras.sh --no-test
cd server && node --import tsx --import ./test/setup.ts --test test/loras.test.ts test/loras-gateway.test.ts
python3 server/images/test_image_loras.py && python3 server/video/test_hq_server.py
```

Railway runs the same code (it deploys `main`); it needs no variable (`MUX_LORA_NODE` only to pick a node by name).

## Measured on this Mac

Not yet: the owner's first `./deploy/loras.sh` run prints the image's time and the image server's peak, and each camera clip's time and peak; record them here, with the
owner's verdict on each move.
