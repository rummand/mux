# HunyuanVideo 1.5 on mux — route `video-hunyuan` (2026-12-25)

The owner, 2026-12-25: *"Download latest LTX and two other super models for Mac also uncensored for porn"*, then *"ADD
these Wan and Hunyuan have community adult add-ons."* This is the Hunyuan one: Tencent's **HunyuanVideo 1.5** (8.3B
parameters, released 2025-11-21), text to video and image to video, with community adult LoRAs that are off unless a
tenant is opted in. **Built and tested with stand-ins only; nothing has run on the Mac yet** — the owner runs
`./deploy/video-hunyuan.sh --railway` (through the ops MCP) for the first real clip.

## What runs

- **Runtime: diffusers 0.42.1 on PyTorch 2.14.1 (MPS)**, `HunyuanVideo15Pipeline` / `HunyuanVideo15ImageToVideoPipeline`,
  in `~/.mux/video-hunyuan-venv` (pins in `deploy/video-hunyuan.sh`, plus peft 0.22.0 for LoRAs). No credible MLX port
  exists (checked 2026-12-25: `PocketAiHub/HunyuanVideo-1.5-Distilled-MLX` is gated, T2V only, no downloads;
  `fredriklindstrom/hunyuanvideo-1.5-mlx` is code with no users).
- **Server:** `server/video/hunyuan_server.py` on `127.0.0.1:8341`, launchd `com.mux.video-hunyuan`; the job API, queue,
  Mac-wide GPU lock (`~/.mux/run/video-gpu.lock`), AI label and mp4 writer are `video_server.py`'s, as for `video-hq`.
- **Model** `hunyuanvideo-1.5` (kind video, opt-in, no fallback), **route** `video-hunyuan`, LoRA family `hunyuan15`.
- On MPS the server computes attention in slices of queries when the scores would pass 4 GB (a 5 s 480p clip is ~50 000
  tokens; whole, its scores would be 80 GB), and the VAE's causal conv3d as conv2d per frame (`MUX_HUNYUAN_CONV3D=native`
  turns it off); both are the same sums, checked against PyTorch's own in the venv by the deploy. VAE tiling is on.

| Variant | Weights | When | Default |
|---|---|---|---|
| `t2v-480` | 480p T2V **CFG-distilled** (one pass a step) | text, 848x480 / 480x848 | 50 steps |
| `t2v-720` | 720p T2V, the full model (CFG 6, two passes a step) | text, 1280x720 / 720x1280; the adult LoRAs' home | 50 steps, `guidance_scale` 1–10 |
| `i2v-480` | 480p I2V **step-distilled** (meanflow) | `image_b64`, 848x480 / 480x832 | 8 steps (4–12) |
| `i2v-720` | 720p I2V CFG-distilled — only with `--with-i2v-720` | `image_b64`, 1280x720 / 720x1264 | 50 steps |

The text encoders (Qwen2.5-VL-7B's language model and ByT5) and the VAE are shared from the base folder and stay loaded;
one variant's transformer is in memory at a time. Tencent's super-resolution models (480→720, 720→1080) are not in
diffusers and are not built: for a bigger clip use the `video-upscale` route.

## Pins (Hugging Face, read 2026-12-25)

All from `hunyuanvideo-community/HunyuanVideo-1.5-Diffusers-<name>` (diffusers-format copies of Tencent's weights,
licence "other" = Tencent Hunyuan Community). Every LFS file is checked against the Hub's SHA-256 at the revision
(`deploy/hunyuan/<name>.sha256`).

| Folder (`~/.mux/models/…`, downloaded to the drive) | Repo suffix @ revision | Files taken | Size |
|---|---|---|---|
| `hunyuanvideo-1.5-base` | `720p_t2v` @ `f4dbc4a1efa4ac8ea56680cdf79d9f455105e814` | all | 53.4 GB → ~37 GB (transformer stored in bf16) |
| `hunyuanvideo-1.5-480p_t2v_distilled` | `480p_t2v_distilled` @ `1abb14f06518f37448dcf3a6917dd086dd7045c7` | transformer, scheduler, guider | 33.3 → ~16.7 GB |
| `hunyuanvideo-1.5-480p_i2v_step_distilled` | `480p_i2v_step_distilled` @ `854c04a4c8a53d990b418c7478f0802c0fc8c726` | transformer (bf16), scheduler, guider, image encoder | ~17.5 GB |
| `hunyuanvideo-1.5-720p_i2v_distilled` (optional) | `720p_i2v_distilled` @ `a1d10cf3af7978bf090b0ab3d8cd79b143444e23` | as above | 33.3 → ~17.5 GB |
| LICENSE / Notice in each | `tencent/HunyuanVideo-1.5` @ `9b49404b3f5df2a8f0b31df27a0c7ab872e7b038` | `LICENSE*`, `NOTICE*` | — |

**Disk:** ~71 GB for the three default folders (~89 GB with 720p I2V), all on the external drive until used (owner's
rule); cold storage brings them in on the first request and sends them out after an hour unused.
**Modified files:** the float32 transformers are stored in bfloat16 (`deploy/hunyuan/to-bf16.py`): each weight rounded,
nothing else changed; the server loads bf16 either way. Each folder's `MODIFICATIONS.md` says so (the licence asks that
modified files carry a notice); `SOURCE.mux` names the repo and revision.

## Licence: Tencent Hunyuan Community License Agreement (HunyuanVideo 1.5, release date November 21, 2025)

Read from `LICENSE` at the pinned Tencent revision. **Owner's rule (2026-11-17): a territory exclusion does not rule a
model out; we are research, our location is the world.** Recorded here as the licence says it:

- **Territory:** worldwide **excluding the European Union, the United Kingdom and South Korea** (§1 "Territory"; §5(c):
  no use outside the Territory). Recorded, not acted on, by the owner's rule.
- Non-exclusive, non-transferable, royalty-free licence to use, reproduce, distribute, create derivatives of the Works.
- **Distribution** (of the weights or a derivative): give the recipient the agreement, the Acceptable Use Policy and
  the Notice text *"Tencent Hunyuan is licensed under the Tencent Hunyuan Community License Agreement, Copyright © 2025
  Tencent. All Rights Reserved. The trademark rights of "Tencent Hunyuan" are owned by Tencent or its affiliate."*;
  modified files carry a prominent notice that they were changed. Tencent encourages marking a product "Powered by
  Tencent Hunyuan". mux does not publish the weights; the bf16 copies stay on the Mac with their notice.
- **Above 100 million monthly active users** (of the licensee's products) a licence must be requested from Tencent.
- **§5(a)** the use restrictions and the Acceptable Use Policy must be passed on in any agreement that lets others use
  the model (Thread's terms carry its own content rules; the AUP's points are listed below). **§5(b)** outputs may not
  be used to improve any other AI model (except Hunyuan's or derivatives).
- Tencent claims no rights in the outputs; the user is responsible for them. Governed by Hong Kong law.
- **Acceptable Use Policy** (Nov 5, 2024), among others: no harm to minors (6); identify machine-generated content
  placed publicly (12) — mux burns the AI label into every frame; no impersonation without consent (13); no
  circumventing the model's safety guardrails (5); respect the social ethics of other regions (15). Adult content
  between invented adults is not one of the listed prohibitions; content depicting real people without consent, minors,
  or non-consent is, and mux refuses LoRAs for those.

## Adult LoRAs (community, opt-in)

The open weights have no content filter and mux adds none. What protects: the AI label (always on, cannot be turned
off), mux's LoRA refusals (a real person, minors, non-consent: never, opted in or not), and the tenants' own consent
and illegal-content checks (unchanged).

**Search (2026-12-25):** Hugging Face has no adult LoRA for HunyuanVideo **1.5**; every "Hunyuan NSFW" LoRA there is for
HunyuanVideo 1.0, a different architecture (3072 wide, single blocks) that 1.5 cannot load. On Civitai the credible
set is **MrReclusive666's "HyV 1.5"** LoRAs, trained on 1.5 720p T2V FP16. Civitai answers 401 to a download without an
account key, so **owner: put `CIVITAI_TOKEN=<your Civitai API key>` in `~/.mux/civitai.env` (chmod 600)**; mux reads it
there on each use (never logged, never in the repo) and sends it only to civitai.com. They are the built-in set
`hunyuan-adult`: `POST /api/admin/loras/builtins?set=hunyuan-adult` (one gate and one selector for every family:
docs/loras.md).

| id | Civitai | SHA-256 (Civitai's, read 2026-12-25) | Size |
|---|---|---|---|
| `hv15-nsfw-core` | HyV 1.5 NSFW Core v0.5 — model 2243295, version 2525374 | `519da4d4c247e28b28e174f18d5b0a0d2e6a63699e70faf167f5f8af239ac2e2` | 837 MB |
| `hv15-nsfw-refiner` | HyV 1.5 NSFW Refiner v0.5 — model 2243295, version 2525402 | `cf955c68ac8442dbda6063c2a86b1725f79d04697597560f225f3df933af38af` | 419 MB |
| `hv15-male-anatomy` | HyV 1.5 Male Enhancement v0.5 — model 2204203, version 2481792 | `e1d1dba0d63b5cfc80d39dcbac94185932e188dca934d46b53338488fb7a2caf` | 419 MB |

**Why each passed** (cards, tags, trained words and example prompts read on 2026-12-25): general adult anatomy and sex-act
motion for invented people; Civitai's `poi` (real person) is false and its `minor` flag is false on both models; tags
are *porn, hunyuan video 1.5, sex, nsfw, concept* and *penis, male anatomy*; trained words are act names
(`cowgirl-sex`, `blowjob-sex`, …); the example prompts state adult ages (18, 20, 30); no non-consent or violence theme
and no named person. One example prompt says "young woman, petite, skinny" with a stated age of 20 — noted, not a
minor; mux's own refusals still block any request text or LoRA tag that is minor-coded. Not built in: the set's Oral
(version 2525415) and POV (2535598) LoRAs, which pass the same reading — three is the per-request maximum.
**Licence and credit:** Civitai permissions on both models: commercial use Image, RentCivit, Rent, Sell, SellMerge;
derivatives allowed; credit not required — credited anyway: **MrReclusive666 (civitai.com/models/2243295,
civitai.com/models/2204203)**. They are used with the base model's Tencent licence above.
**Use:** the author trained them on 720p T2V and says they work poorly on the distilled models, and wants CFG ≥ 2 and
≥ 24 steps; their recommended strength is 0.25 each. So: `size: "1280x720"` (the full model), `guidance_scale` ≥ 2,
`steps` ≥ 24, `loras: [{"id": "hv15-nsfw-core", "scale": 0.25}, {"id": "hv15-nsfw-refiner", "scale": 0.25}]`. They are
v0.5 ("work in progress").

**Who may use them:** nobody by default. A tenant needs `+adult-loras` (and `+video-hunyuan`); a Railway tenant needs
`+adult-loras` on Railway **and** `+adult-loras:<tenant>` on this Mac's `gateway-railway` (the Mac decides; a header
alone never opens them; the older blanket `+adult-loras` on gateway-railway still passes every Railway tenant Railway
opted in). Only the admin adds an adult LoRA. `./deploy/video-hunyuan.sh --railway` opens them for **thread only** and says so in its log.
A tenant not opted in neither sees nor uses them (`lora_not_found`), and cannot add an adult LoRA of its own (`adult`).

## API

`POST /v1/videos/generations` (mux, tenant with `+video-hunyuan`):

```json
{"model": "video-hunyuan", "prompt": "…", "negative_prompt": "…", "seconds": 2, "fps": 24, "size": "848x480",
 "image_b64": "<first frame, optional: image to video>", "steps": 8, "guidance_scale": 6, "seed": 7,
 "loras": [{"id": "hv15-nsfw-core", "scale": 0.25}], "label": {"text": "AI-generated", "position": "bottom-right"}}
```

- `seconds` 1–5, `fps` 16–24 (24 native; the model makes 4k+1 frames, at most 121 = 5 s at 24 fps, cut to seconds × fps).
- `size` picks the variant with `image_b64` present or not (table above); `480x848` with an image is made at 480x832.
- `steps` per variant's range; `guidance_scale` only on `t2v-720` (the distilled ones run without guidance).
- `label`: always burned in; `false` is **400** (at mux and at the server). No `reference_images_b64`, `camera` or `control`.
- Then `GET /v1/videos/{id}` (status, progress, `variant`, `steps`, `stats {seconds, load_s, peak_gb}`, `label_burned`,
  `loras_applied`), `GET /v1/videos/{id}/content` (mp4), `POST /v1/videos/{id}/cancel`.
- Guards: waits up to 15 min for 48 GB free to load (28 GB to switch variants, 12 GB when loaded), else
  `out_of_memory`; a clip that pushes the Mac more than 4 GB further into swap past 30 GB is stopped; 6 h time limit.

## Estimated times (not measured)

From Wan 2.2's measured ~10 TFLOPS effective on this Mac's MPS: one transformer pass ≈ 57 s for 2 s at 480p, ≈ 190 s
for 5 s at 480p, ≈ 175 s for 2 s at 720p. Plus ~2–4 min to load from the internal disk.

| Clip | Steps × passes | Estimate |
|---|---|---|
| I2V 480p step-distilled, 2 s / 5 s | 8 × 1 | ~10 min / ~25 min |
| T2V 480p CFG-distilled, 2 s / 5 s | 50 × 1 | ~48 min / ~2.6 h |
| T2V 720p full (adult LoRAs), 2 s, 24 steps, CFG | 24 × 2 | ~2.3 h |
| T2V 720p full, 2 s, 50 steps, CFG | 50 × 2 | ~5 h (past the 6 h limit at 5 s) |

## Not verified (stand-ins only)

- Nothing has run on the Mac: the real pictures, times, peak memory, whether diffusers' HunyuanVideo 1.5 runs on MPS
  without an op falling back to the CPU (the agent sets `PYTORCH_ENABLE_MPS_FALLBACK=1`), and the bf16 conversion.
- The LoRA name mapping (Tencent / ComfyUI / kohya → diffusers) is tested on names only; MrReclusive666's files were not
  downloaded here (Civitai needs the key), so their exact key format is not seen; a file that maps to nothing fails the
  job with words. The adult LoRAs' SHA-256s are Civitai's published ones.
- The time estimates above; the 6 h limit may stop a 5 s 720p clip.
- The deploy's `sh -n` / `bash -n` pass; it has not run.

## Running it

`./deploy/video-hunyuan.sh --railway` (via the ops MCP): venv, downloads to the drive (SHA-checked, bf16), the stand-in
tests in the venv (with PyTorch: sliced attention and conv3d-by-frames against PyTorch's), the server, model, route,
cold-storage folders, the adult LoRAs if `~/.mux/civitai.env` has the key, Railway's route and thread's opt-ins, then
one 2 s 480p image-to-video test clip (brought in from the drive first). `--no-test` skips the clip; `--with-i2v-720`
adds the 720p I2V weights. Record the measured time and peak here.
