# Training LoRAs on mux (2026-12-27)

Owner, 2026-12-27, after Elin looked different from model to model: *"Setup so we have a template where we can generate
Lora's."* A tenant sends 10–60 pictures of one character, style or object; the Mac trains a LoRA on them, one training
at a time, and the finished LoRA goes into mux's LoRA library (`docs/loras.md`), private to the tenant that trained it.
The trainer is **mflux 0.24.0's `mflux-train`** (MIT, MLX). Three bases:

| base | trains on | LoRA served on (routes) | licence |
|---|---|---|---|
| `flux2-klein-base-4b` **(use this)** | FLUX.2 [klein] **Base** 4B, bf16 (undistilled) | klein 4B distilled q4 (`image`, `image-edit`) | Apache-2.0 |
| `flux2-klein-base-9b` | FLUX.2 [klein] **Base** 9B, bf16 (undistilled) | klein 9B distilled q8 (`image-9b`, `image-edit-9b`) | FLUX Non-Commercial License v2.1 |
| `flux2-klein-4b` (the first, 2026-12-27) | klein 4B distilled, 4-bit | klein 4B distilled q4 (`image`, `image-edit`) | Apache-2.0 |

Elin (Thread's invented model) was the first LoRA trained this way (docs/consistency.md), on `flux2-klein-4b`: her
face came out generic (ArcFace 0.35–0.45 against her reference). Training on a 4-step distilled, 4-bit copy is what BFL
and the trainers advise against, so on 2026-12-28 (owner: "Go") the Base models were added.

## Drawing on the Base 4B: route `image-base` (2026-12-30)

Owner, 2026-12-30: *"Add the model then"*. A LoRA trained on `flux2-klein-base-4b` can also be drawn on the Base itself,
not only on the distilled 4-bit klein 4B: the route **`image-base`** runs the model **`flux2-klein-base-4b`** on the image
server (server/images/image_server.py, the fifth model; one in memory at a time), on this Mac and, as
`mac-studio/flux2-klein-base-4b`, on Railway's gateway (deploy/klein-base-railway.sh).

- **Weights:** the trainer's own bf16 copy, `~/.mux/models/flux-2-klein-base-4b-mflux-bf16` (mflux-community/
  flux-2-klein-base-4b-mflux-bf16 @ 4bd9507, ~16 GB, SHA-256 checked by `lora-training.sh --setup-base`); nothing is
  downloaded twice. Cold storage keeps it on the drive when unused and brings it in on the route's first request
  (the folder is registered under the model's id, the same id the trainer uses).
- **Licence:** FLUX.2 [klein] Base 4B by Black Forest Labs, **Apache-2.0** (BFL's LICENSE.md and a NOTICE beside the
  weights; the bf16 MLX copy is mflux-community's, not an official release). Credit BFL.
- **Defaults:** 50 steps, CFG 4: mflux's own default steps for the Base and what the trainer's Base samples use. A
  request may set `steps` (1–50) and `guidance` or `guidance_scale` (1–10); CFG is a second pass a step against an
  empty negative prompt, so a picture costs about twice a step of the distilled model's. The distilled routes ignore
  `guidance` as before.
- **LoRAs:** the flux2 family (`caps.lora_family: "flux2"`), the same as `image`'s: `{"model": "image-base", "loras":
  [{"id": "lora_…"}]}`.
- **Text to image only:** an edit on the Base is refused (400); edits stay on `image-edit` and `image-edit-9b`.
- **Memory:** bf16, ~16 GB of weights; the server wants 22 GB free before it loads it (`MUX_IMAGE_BASE4B_MIN_FREE_GB`).

## Base: why, and the settings (2026-12-28)

Research read for this (BFL's own training guide, docs.bfl.ai/flux_2/flux2_klein_training; BFL's and Hugging Face's
blog, huggingface.co/blog/black-forest-labs/flux-2-klein-lora; RunComfy's klein 9B high-likeness guide):

- **Train on the Base, not the distilled model.** The distilled klein runs 4 steps without CFG; its weights have been
  squeezed for that, and a LoRA trained on them learns little of a face. A LoRA trained on the Base carries over to the
  distilled model of the same size (the same layers), which is how mux serves it: train on Base 4B, use on klein 4B;
  train on Base 9B, use on klein 9B. mflux supports Base training (`flux2-klein-base-4b`, `flux2-klein-base-9b`) since
  0.16; mux uses mflux-community's bf16 MLX copies (unquantised, `quantize: null`).
- **Resolution ≥ 1024** for a likeness (default 1024; 1280 and 1536 allowed, slower and heavier).
- **Learning rate ~1e-4**, **rank 16–32** (default 32), **1500–3000 steps** (default 2000; up to 6000 allowed).
- **Checkpoints every 250 steps**, kept, and **pick the best by its samples**: a character LoRA often peaks before the
  end and then overcooks. Each checkpoint can be put into the library (`POST …/checkpoints/{step}`).
- **Judge samples on the Base at ~50 steps, CFG ~4**, and also on the distilled model at 4 steps (how mux serves it):
  mux renders both at every sample step, with fixed seeds (7, 8, … per prompt), so steps compare picture for picture.
- 10–60 pictures (BFL: 20–40 varied pictures for a character: close-ups, half-length, full-length, angles, light).
- Timesteps drawn sigmoid (mid-noise, the identity band; mflux's `timestep_type: sigmoid`), AdamW, cosine schedule,
  gradient clipping at 1.0, LoRA on every attention and MLP projection of every double and single block.

Memory and time (estimates until measured; `seconds_per_step` fills in): Base 4B bf16 trains in ~25–35 GB at 1024 px
(the job waits for 36 GB free, `MUX_LORA_TRAIN_BASE_4B_MIN_FREE_GB`); Base 9B bf16 in ~45–60 GB (waits for 64,
`MUX_LORA_TRAIN_BASE_9B_MIN_FREE_GB`). A Base sample at 1024 px, 50 steps with CFG is two passes a step: ~1–2 min on 4B,
~3–4 on 9B; at every 250 steps with 2 prompts that adds 30–90 minutes to a 2000-step training. `sample_steps` (10–60)
trades that against how much the samples say.

**This file is the contract with Thread.** A copy for the Thread agent is in the coordinator's scratchpad
(`lora/contract.md`); this file wins where they differ.

## The API

```
GET    /v1/loras/trainings/bases          → {data: Base[]}          what can be trained now, with the defaults
POST   /v1/loras/trainings                JSON (below)               → 202 Training (status "queued")
GET    /v1/loras/trainings                → {object: "list", data: Training[]}   this key's trainings, newest first
GET    /v1/loras/trainings/{id}           → Training
GET    /v1/loras/trainings/{id}/samples/{file}   → image/jpeg       a sample picture (the urls in Training.samples)
POST   /v1/loras/trainings/{id}/checkpoints/{step}  {default_scale?} → {object: "lora.training.checkpoint", training, step, lora_id, lora}
                                                                     a kept checkpoint into the library as the caller's LoRA
POST   /v1/loras/trainings/{id}/cancel    → Training (status "cancelled"; a finished one: 409 training_finished)
GET    /v1/loras, GET /v1/loras/{id}, DELETE /v1/loras/{id}          the finished LoRA, as any other (docs/loras.md)
```

Every path takes the tenant's key (`Authorization: Bearer mux-sk-…`). Through Railway the gateway passes them on to the
Mac as `gateway-railway` with `x-mux-lora-tenant: <caller>`, like `/v1/loras` (the body is streamed, never held).

### POST /v1/loras/trainings

```jsonc
{
  "base": "flux2-klein-base-4b",       // GET …/bases; anything else: 400 base_unsupported
  "name": "Elin",                      // 1–80 characters; the LoRA's name
  "trigger": "elinthread woman",       // 2–60 characters: put in front of every caption, and the word to use in prompts
  "subject": "fictional",              // "fictional" | "style" | "object" | {"consent_id": "…"}   (required)
  "images": [                          // 10–60, PNG, JPEG or WebP, each ≤ 10 MB decoded and ≥ 512 px on its short side
    { "b64": "<base64>", "caption": "three-quarter portrait, soft window light, cream knit" },
    { "b64": "<base64>" }              // no caption: auto_caption writes one, else the trigger alone
  ],
  "auto_caption": true,                // default true: missing captions are written by mux's own `vision` route on the Mac
  "steps": 2000,                       // optional, 200–6000 (Base default 2000; flux2-klein-4b 1200)
  "rank": 32,                          // optional, 4–64 (Base default 32; flux2-klein-4b 16)
  "learning_rate": 0.0001,             // optional, 0.00001–0.001 (default 0.0001)
  "resolution": 1024,                  // optional, 512 | 768 | 1024 | 1280 | 1536: the longest side trained at (Base default 1024; flux2-klein-4b 768)
  "checkpoint_every": 250,             // optional, 50–1000 steps (Base default 250; flux2-klein-4b 200): the LoRA kept at each, and at the end
  "sample_every": 250,                 // optional, 50–1000 steps (default: checkpoint_every); samples at each, and at the end
  "sample_steps": 50,                  // optional, Base only, 10–60 (default 50): the Base samples' steps
  "sample_guidance": 4,                // optional, Base only, 1–10 (default 4): the Base samples' CFG
  "sample_prompts": ["…"],             // optional, ≤ 4; default two prompts made from the trigger
  "default_scale": 1.0                 // optional, 0–2: the finished LoRA's default scale
}
```

Body: JSON, at most **400 MB**. Captions ≤ 500 characters. The trigger is put in front of a caption that lacks it.

### Training

```jsonc
{
  "id": "lt_3f9c0a1b2c4d",
  "object": "lora.training",
  "name": "Elin", "base": "flux2-klein-4b", "family": "flux2", "trigger": "elinthread woman",
  "subject": { "type": "fictional" },          // or {"type": "consent", "consent_id": "…"}
  "status": "queued",   // queued → checking → captioning → training → registering → succeeded | failed | cancelled
  "queue_position": 0,  // while queued: trainings ahead of this one (0: next); null otherwise
  "waiting_for": null,  // while queued: why it has not started ("the gpu lane: deploy/x.sh", "free memory: 12 of 24 GB")
  "step": 400, "steps": 1200, "progress": 0.33,          // progress 0–1 over the whole job
  "images": 28,
  "params": { "rank": 32, "learning_rate": 0.0001, "resolution": 1024, "sample_every": 250, "checkpoint_every": 250, "sample_steps": 50, "sample_guidance": 4 },
  "loss": [ { "step": 10, "loss": 0.412 }, … ],         // the last 300 points
  "samples": [                                          // per sample step and prompt: on the Base, then on the distilled model
    { "step": 250, "index": 0, "prompt": "…", "model": "base", "steps": 50, "guidance": 4, "seed": 7, "url": "/v1/loras/trainings/lt_…/samples/s000250-b0.jpg" },
    { "step": 250, "index": 0, "prompt": "…", "model": "distilled", "steps": 4, "guidance": 1, "seed": 7, "url": "/v1/loras/trainings/lt_…/samples/s000250-d0.jpg" } ],
  "checkpoints": [                                      // every one kept; lora_id once picked (the last: the training's own LoRA)
    { "step": 250, "size_bytes": 160000000, "lora_id": null, "final": false }, …,
    { "step": 2000, "size_bytes": 160000000, "lora_id": "lora_…", "final": true } ],
  "eta_s": 2100,                                        // while training, from the speed so far
  "lora_id": null,                                      // once succeeded: the LoRA's id (GET /v1/loras/{id})
  "lora": null,                                         // once succeeded: the Lora object (docs/loras.md)
  "error": null,                                        // when failed: {type, message}
  "created_at": 1798370000000, "started_at": null, "ended_at": null
}
```

The sample urls are paths on the server that answered: through Railway they are Railway paths (the gateway passes them
on). Samples carry no AI label: they are previews for the tenant, not for publication (Thread labels what it shows).

### Base

```jsonc
{ "id": "flux2-klein-base-4b", "name": "FLUX.2 [klein] Base 4B", "family": "flux2", "routes": ["image", "image-edit"], "kind": "base",
  "licence": "Apache-2.0", "trainer": "mflux 0.24.0 (MIT)",
  "defaults": { "steps": 2000, "rank": 32, "learning_rate": 0.0001, "resolution": 1024, "sample_every": 250, "checkpoint_every": 250, "sample_steps": 50, "sample_guidance": 4 },
  "seconds_per_step": null,        // null until measured
  "serves_on": "flux2-klein-4b-q4",
  "weights": { "base": "external", "serve": "internal" } }   // on the Mac: internal | external (the drive; brought in for a training) | missing
```

**Qwen-Image is not trainable yet**: mflux 0.24.0 has training adapters for FLUX.2 klein, Z-Image, ERNIE Image and
Krea 2 only, and mux's `/v1/images/jobs` (Qwen-Image 2.1) takes no LoRAs today. `base: "qwen-image"` answers 400
`base_unsupported` naming what is trainable.

### Picking a checkpoint

```
POST /v1/loras/trainings/lt_…/checkpoints/1500        (body optional: {"default_scale": 1.0})
→ 200 { "object": "lora.training.checkpoint", "training": "lt_…", "step": 1500, "lora_id": "lora_…", "lora": { …, "name": "Elin (step 1500)" } }
```

Any kept checkpoint, while the training runs, after it ends, or after a cancel; picking one twice gives the same LoRA
(unless it was deleted: then a new one). The LoRA is the caller's own, like the last one (`source_url`
`mux:training/<id>#step-<n>`), and is used the same way: `loras: [{id, scale}]` on the base's routes. Checkpoints are
kept with the job's folder for 7 days. An unknown step: 404 `checkpoint_not_found` naming the steps there are.

### Starting a Base training (the body Thread sends for a character)

```jsonc
POST /v1/loras/trainings
{ "base": "flux2-klein-base-4b", "name": "Elin", "trigger": "elinthread woman", "subject": "fictional",
  "images": [ … 20–40 varied pictures, ≥ 1024 px on the long side … ],
  "steps": 2500, "rank": 32, "learning_rate": 0.0001, "resolution": 1024,
  "checkpoint_every": 250, "sample_steps": 50, "sample_guidance": 4,
  "sample_prompts": ["a photograph of elinthread woman, close-up portrait, soft window light", "a full-length photograph of elinthread woman walking in a city street"] }
```

Then watch `samples` (Base at 50 steps CFG 4, and klein 4B at 4 steps, the same seeds at every step), pick the step
where the face holds and the pictures are not yet overcooked, `POST …/checkpoints/{step}`, and use that LoRA on
`image` / `image-edit`. For 9B: `"base": "flux2-klein-base-9b"`, and the LoRA on `image-9b` / `image-edit-9b`.

## The rules

- **Who may train**: a tenant whose `allowed` list lets it use `lora-training` (not opt-in: a tenant with no restricting
  list may) **and** the base's first route (`image` for klein 4B, `image-9b` for klein 9B; a base whose route this mux
  does not serve yet is `base_unsupported`). Otherwise 403 `route_not_allowed`. On the Mac,
  `gateway-railway` needs the same, and Railway's own tenant list decides for each caller.
- **Whose it is**: the training and the LoRA are the caller's (as `/v1/loras` keeps them: `gateway-railway:thread`).
  Another tenant gets 404 for both, never "exists". `DELETE /v1/loras/{id}` deletes the LoRA (204).
- **A real person needs consent.** `subject` is required. `{"consent_id": "…"}` says the pictures are of a real person
  who gave consent, recorded by the tenant under that id (mux keeps the id with the training and the LoRA's notes; it
  cannot check the tenant's records: Thread's consent protections stay where they are). `"fictional"` says the person
  is invented (AI-made, no real person's photos); `"style"` and `"object"` say there is no person to recognise. The
  name, trigger and captions are screened as the library screens a LoRA (`docs/loras.md` *Refusals*): words naming a
  real person, a celebrity or a lookalike without a `consent_id` → 400 `consent_required`; words about minors in sexual
  content or non-consent → 400 `refused_content`; adult words → 400 `adult` (adult LoRAs are not trained here, for any
  tenant).
- **No minors.** Before training, every picture's faces are found and their age estimated (InsightFace `buffalo_l`:
  SCRFD and the `genderage` model, on the CPU). A face estimated under **21** — under 18 with a margin for the model's
  error, so an uncertain face is refused too — fails the training with `minor_suspected` (the index of the picture,
  never the picture). `subject: "fictional"` or a consent needs a face in at least half of the pictures, else
  `faces_missing`. Nothing is trained before this check passes.
- **One training at a time**, and it holds the Mac's **gpu lane** while it runs (an ops job in the gpu or exclusive lane
  gets 409 naming the training, and a training waits while one runs; `docs/ops-mcp.md` *Lanes*). It also waits until
  24 GB of memory is free (`MUX_LORA_TRAIN_MIN_FREE_GB`). Queued trainings start in order. A queue of at most 5 per
  tenant and 20 in all (else 429 `queue_full`).
- **Never logged**: no picture, caption or prompt goes into a log, an event or an error; logs carry counts, steps, loss
  and timings. Pictures and captions are kept on the Mac only for the training (`~/.mux/lora-training/<id>/data`) and
  deleted when it ends (succeeded, failed or cancelled); the samples are kept 7 days, then deleted with the folder.
- **The finished LoRA**: `kind` is `character` (fictional or consent), `style` or `other` (object); `licence` says it was
  trained on mux from the tenant's own pictures and names the base's licence (FLUX.2 klein 4B: Apache-2.0);
  `trigger_words: [trigger]`; `notes` names the training id, the base, the subject and the consent id if any;
  `source_url` is `mux:training/<id>`. It is used like any LoRA: `loras: [{id, scale}]` on `image` / `image-edit`
  (family `flux2`), or `image-9b` / `image-edit-9b` (family `flux2-9b`, klein 9B).

## Errors

| HTTP | type | When |
|---|---|---|
| 400 | `invalid_request` | a field out of range, a caption too long, a body that is not JSON |
| 400 | `base_unsupported` | a base mux cannot train (yet) |
| 400 | `too_few_images` / `too_many_images` | fewer than 10, more than 60 |
| 400 | `image_unreadable` | not PNG/JPEG/WebP, over 10 MB, or under 512 px on the short side (with its index) |
| 400 | `consent_required` | no `subject`, or words naming a real person without a `consent_id` |
| 400 | `refused_content`, `adult` | as the LoRA library |
| 403 | `route_not_allowed` | the key may not train, or not on that base's route |
| 404 | `training_not_found` | not this key's |
| 404 | `checkpoint_not_found` | no kept checkpoint at that step |
| 409 | `training_finished` | cancel after the end |
| 413 | `too_large` | a body over 400 MB |
| 429 | `queue_full` | 5 queued for this tenant, or 20 in all |
| — (status `failed`) | `minor_suspected`, `faces_missing`, `trainer_unavailable`, `training_failed`, `register_failed`, `lost` | in `Training.error` |

## On the Mac

- Trainer venv: `~/.mux/lora-training/venv` (mflux 0.24.0, insightface, onnxruntime), set up by
  `./deploy/lora-training.sh --setup` (download lane). Weights of `flux2-klein-4b`: the image server's own
  `~/.mux/models/flux2-klein-4b-mflux-q4` (pre-quantised to 4 bits: mflux trains LoRA layers over its `QuantizedLinear`).
- Base weights: `./deploy/lora-training.sh --setup-base` (download lane; `SETUP_BASE=4b|9b` for one) fetches, pinned to a
  revision and checked file by file by SHA-256 (`deploy/lora-training/*.sha256`), **to the external drive** (h3_fetch):
  `flux-2-klein-base-4b-mflux-bf16` (mflux-community @ 4bd9507, 16.0 GB), `flux-2-klein-base-9b-mflux-bf16`
  (@ d78b4b0, 33.5 GB) and the distilled `flux2-klein-9b-mflux-q8` (@ 9d2042d, 17.9 GB), and tells cold storage their
  folders (ids `flux2-klein-base-4b`, `flux2-klein-base-9b`, `flux2-klein-9b-q8`). A training brings its Base and its
  served model in from the drive (it waits, `waiting_for: "the weights: …"`, while they copy) and keeps them marked as
  used while it runs, so cold storage never sends them out under it; idle an hour after, they go back out.
- klein 9B served: `./deploy/images.sh --q4 --keep` adds `flux2-klein-9b-q8` to the image server (one model in memory
  at a time, as FLUX 3 and Qwen) and the routes `image-9b`, `image-edit-9b` on this Mac, when its weights are on the
  Mac or the drive. Railway has no `image-9b` route yet (a gateway change for the owner).
- Smoke test: `./deploy/lora-training.sh --smoke` (light lane): 10 teapot pictures from the image route, a 200-step
  Base 4B training at 512 px with checkpoints and samples every 100, checkpoint 100 picked, both LoRAs used on `image`.
- Worker: `server/loras/train_lora.py`, started by mux in a process group of its own (it outlives a restart of mux; mux
  picks it up again from `progress.jsonl` in the job's folder).
- Code: `server/src/lora-training.ts` (jobs, queue, rules), `server/src/api/lora-training.ts` (routes, the gateway's pass-on).
  Tests: `server/test/lora-training.test.ts`.

## Licences

- mflux 0.24.0: MIT. FLUX.2 [klein] 4B: Apache-2.0 (the LoRA is used with it). mflux-community's q4 weights: Apache-2.0.
- FLUX.2 [klein] **Base 4B**: Apache-2.0 (BFL's `LICENSE.md` @ a3b4f48, SHA-256 `ca02bc51…af1fe`, git blob `0afa7632`, put beside the
  weights with a NOTICE); mflux-community's bf16 conversion keeps it. A LoRA trained on it may be used and shared under
  Apache-2.0's terms (keep the notice).
- FLUX.2 [klein] **Base 9B** and **klein 9B**: **FLUX Non-Commercial License v2.1** (BFL; the same file as FLUX.2 [dev]'s,
  read 2026-11-17, docs/image-edit.md): use, fine-tune and run for non-commercial purposes only (research, personal);
  no production or commercial use, no use to train a competing model; outputs may be used for anything else;
  distributing the weights or a derivative (a LoRA is one) needs the licence and the notice
  ("This FLUX Model is licensed by Black Forest Labs Inc. under the FLUX Non-Commercial License. Copyright Black Forest
  Labs Inc."); keep BFL's content filters and the disclosure that outputs are AI-made (mux and Thread label them).
  **Allowed under the owner's rule** (2026-11-17: we are research, not commercial). Raise it with the owner before
  Thread charges for anything made with a 9B LoRA. BFL's `LICENSE.md` is gated on Hugging Face: `--setup-base` puts it
  beside the weights when the Mac's Hub login has accepted it, and a NOTICE always.
- InsightFace code: MIT; its `buffalo_l` models (SCRFD detector, `genderage`, ArcFace `w600k_r50`): **non-commercial
  research only** (insightface README). Allowed under the owner's rule (we are research, not commercial); raise it with
  the owner before Thread charges for anything that depends on them.
- The `vision` route's model writes the captions (its own licence: `docs/` for that model).
