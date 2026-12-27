# Training LoRAs on mux (2026-12-27)

Owner, 2026-12-27, after Elin looked different from model to model: *"Setup so we have a template where we can generate
Lora's."* A tenant sends 10–60 pictures of one character, style or object; the Mac trains a LoRA on them, one training
at a time, and the finished LoRA goes into mux's LoRA library (`docs/loras.md`), private to the tenant that trained it.
The first base is **FLUX.2 [klein] 4B** (routes `image`, `image-edit`); the trainer is **mflux 0.24.0's `mflux-train`**
(MIT, MLX). Elin (Thread's invented model) was the first LoRA trained this way (docs/consistency.md).

**This file is the contract with Thread.** A copy for the Thread agent is in the coordinator's scratchpad
(`lora/contract.md`); this file wins where they differ.

## The API

```
GET    /v1/loras/trainings/bases          → {data: Base[]}          what can be trained now, with the defaults
POST   /v1/loras/trainings                JSON (below)               → 202 Training (status "queued")
GET    /v1/loras/trainings                → {object: "list", data: Training[]}   this key's trainings, newest first
GET    /v1/loras/trainings/{id}           → Training
GET    /v1/loras/trainings/{id}/samples/{file}   → image/jpeg       a sample picture (the urls in Training.samples)
POST   /v1/loras/trainings/{id}/cancel    → Training (status "cancelled"; a finished one: 409 training_finished)
GET    /v1/loras, GET /v1/loras/{id}, DELETE /v1/loras/{id}          the finished LoRA, as any other (docs/loras.md)
```

Every path takes the tenant's key (`Authorization: Bearer mux-sk-…`). Through Railway the gateway passes them on to the
Mac as `gateway-railway` with `x-mux-lora-tenant: <caller>`, like `/v1/loras` (the body is streamed, never held).

### POST /v1/loras/trainings

```jsonc
{
  "base": "flux2-klein-4b",            // GET …/bases; anything else: 400 base_unsupported
  "name": "Elin",                      // 1–80 characters; the LoRA's name
  "trigger": "elinthread woman",       // 2–60 characters: put in front of every caption, and the word to use in prompts
  "subject": "fictional",              // "fictional" | "style" | "object" | {"consent_id": "…"}   (required)
  "images": [                          // 10–60, PNG, JPEG or WebP, each ≤ 10 MB decoded and ≥ 512 px on its short side
    { "b64": "<base64>", "caption": "three-quarter portrait, soft window light, cream knit" },
    { "b64": "<base64>" }              // no caption: auto_caption writes one, else the trigger alone
  ],
  "auto_caption": true,                // default true: missing captions are written by mux's own `vision` route on the Mac
  "steps": 1200,                       // optional, 200–4000 (default 1200)
  "rank": 16,                          // optional, 4–64 (default 16)
  "learning_rate": 0.0001,             // optional, 0.00001–0.001 (default 0.0001)
  "resolution": 768,                   // optional, 512 | 768 | 1024: the longest side pictures are trained at (default 768)
  "sample_every": 200,                 // optional, 50–1000 steps (default 200); a sample set is made at each, and at the end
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
  "params": { "rank": 16, "learning_rate": 0.0001, "resolution": 768, "sample_every": 200 },
  "loss": [ { "step": 10, "loss": 0.412 }, … ],         // the last 300 points
  "samples": [ { "step": 400, "index": 0, "prompt": "…", "url": "/v1/loras/trainings/lt_…/samples/s000400-0.jpg" } ],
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
{ "id": "flux2-klein-4b", "name": "FLUX.2 [klein] 4B", "family": "flux2", "routes": ["image", "image-edit"],
  "licence": "Apache-2.0", "trainer": "mflux 0.24.0 (MIT)",
  "defaults": { "steps": 1200, "rank": 16, "learning_rate": 0.0001, "resolution": 768, "sample_every": 200 },
  "seconds_per_step": 2.6 }        // measured on this Mac at 768 px; null until measured
```

**Qwen-Image is not trainable yet**: mflux 0.24.0 has training adapters for FLUX.2 klein, Z-Image, ERNIE Image and
Krea 2 only, and mux's `/v1/images/jobs` (Qwen-Image 2.1) takes no LoRAs today. `base: "qwen-image"` answers 400
`base_unsupported` naming what is trainable.

## The rules

- **Who may train**: a tenant whose `allowed` list lets it use `lora-training` (not opt-in: a tenant with no restricting
  list may) **and** the base's first route (`image` for klein). Otherwise 403 `route_not_allowed`. On the Mac,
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
  `trigger_words: [trigger]`; `notes` names the training id, the subject and the consent id if any; `source_url` is
  `mux:training/<id>`. It is used like any LoRA: `loras: [{id, scale}]` on `image` / `image-edit`.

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
| 409 | `training_finished` | cancel after the end |
| 413 | `too_large` | a body over 400 MB |
| 429 | `queue_full` | 5 queued for this tenant, or 20 in all |
| — (status `failed`) | `minor_suspected`, `faces_missing`, `trainer_unavailable`, `training_failed`, `register_failed`, `lost` | in `Training.error` |

## On the Mac

- Trainer venv: `~/.mux/lora-training/venv` (mflux 0.24.0, insightface, onnxruntime), set up by
  `./deploy/lora-training.sh --setup` (download lane). Base weights: the image server's own
  `~/.mux/models/flux2-klein-4b-mflux-q4` (pre-quantised to 4 bits: mflux trains LoRA layers over its `QuantizedLinear`).
- Worker: `server/loras/train_lora.py`, started by mux in a process group of its own (it outlives a restart of mux; mux
  picks it up again from `progress.jsonl` in the job's folder).
- Code: `server/src/lora-training.ts` (jobs, queue, rules), `server/src/api/lora-training.ts` (routes, the gateway's pass-on).
  Tests: `server/test/lora-training.test.ts`.

## Licences

- mflux 0.24.0: MIT. FLUX.2 [klein] 4B: Apache-2.0 (the LoRA is used with it). mflux-community's q4 weights: Apache-2.0.
- InsightFace code: MIT; its `buffalo_l` models (SCRFD detector, `genderage`, ArcFace `w600k_r50`): **non-commercial
  research only** (insightface README). Allowed under the owner's rule (we are research, not commercial); raise it with
  the owner before Thread charges for anything that depends on them.
- The `vision` route's model writes the captions (its own licence: `docs/` for that model).
