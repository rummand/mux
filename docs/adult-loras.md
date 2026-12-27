# Adult LoRAs for FLUX.2 [klein] 4B (2026-12-27)

The owner, 2026-12-27, for Elin (a fully fictional adult character, 24; *"Elin is entirely fictional"*): *"an adult
LoRA for klein, run alongside her own LoRA"*. Klein 4B is the image model on the routes `image` and `image-edit`, and
the base Elin's character LoRA is trained on (docs/lora-training.md). This adds a built-in set of adult LoRAs for it,
opt-in, used by the owner directly on this Mac. The other families' adult LoRAs are in docs/loras.md.

**In short:** set **`klein-adult`**: **`klein-party-time`** (Party Time v2.1, female nudity, default strength 0.8) and
**`klein-nsfw-fixes`** (Klein Fixes NSFW 4B, anatomy, default 0.6). Shared to the tenant **`owner`** only, which must
also name `+adult-loras`. Run `./deploy/klein-adult.sh --install`, then `--test`.

## Choosing: what was looked at (Civitai and Hugging Face, 2026-12-27)

A FLUX.2 klein 9B or [dev] LoRA does not load on 4B (4096 wide against 3072; mux refuses it as `family_unsupported`),
so only files made for **klein 4B** count. Civitai's `baseModels=Flux.2 Klein 4B` and `Flux.2 Klein 4B-base`, all
sorts, nsfw on (182 LoRAs), and Hugging Face's search: every Hugging Face klein NSFW LoRA found is 9B. The best-known
nudity LoRAs (SNOFS, UNCHAINED, FLUX 4 PLAY, Realistic Nudes) have klein **9B** versions only.

| Candidate (Civitai) | 4B version | Size | What | Licence (Civitai's) | Verdict |
|---|---|---|---|---|---|
| **Party Time — Female Nudity** (whoforscuba, model 2458332) | v2.1_klein4B, version 3373883, 2026-10-01 | 353 MB, rank 128 | General female nudity, natural photoreal "girl-next-door" bodies; 800 captioned images, ai-toolkit, trained on klein 4B base, works on distilled. No trigger word | Commercial: Image, RentCivit, Rent, Sell, SellMerge; derivatives allowed; no credit required; other licence allowed | **Chosen** (main): made for 4B, newest and most worked-on (v1 → v2.0 → v2.1), a comparison of 20 nudity LoRAs by its author, the most open licence, its header read and checked (below) |
| **Klein Fixes (NSFW)** (Felldude, model 2482439) | "4B", version 2802658, 2026-03-25 | 176 MB | Anatomical accuracy for women: breast size and shape, vulva, pubic hair | Commercial: Image, RentCivit; derivatives **not** allowed; no credit required | **Chosen** (second, to stack at 0.4–0.7 when anatomy comes out wrong); 242 👍, 0 👎 |
| NippleDiffusion (Skullkid, 2331032) | General [4B] v2, version 2633618 | 88 MB | Breasts and areolas only | Open (as Party Time's) | Not chosen: breasts only; its newer versions are 9B |
| Excellent Full Nude (sarcastictofu, 2432232) | version 2734784 | 88 MB | Full nude studio photos, trigger `Excellent_Full_Nude` | Derivatives not allowed; **credit required** | Runner-up: narrower (posed studio shoots), one version |
| "Perfect" Average Females (Felldude, 1778048) | Klein_4b, version 2728682 | 176 MB | Average, imperfect bodies | Derivatives not allowed | Not chosen: its triggers are "ugly", "skin blemish" |
| Basic nude / Breasts Nipples (terpentinas) | 4B / 4B-base | 47–88 MB | Experimental; "bigger unnatural breasts" by its author | Open | Not chosen: experimental, weak |
| Remove Clothing Censors (Felldude, 730405) | Klien4B | 176 MB | Nudity without the word nude | Derivatives not allowed | Not chosen: Party Time does this |
| **Rejected outright:** "Skinny (18+)" (tags tiny, petite, small), every character LoRA of a named person, every sex-act LoRA (the brief is nudity) | | | | | |

The rules every pick passed: Civitai `poi: false` (not a real person) and `minor: false`; no tag, title, trigger or
description words about a real or famous person, minors or "young" styling; trained on many invented or anonymous
bodies, not one person; nothing about non-consent. Not verified: the training images themselves (neither maker
publishes them). Party Time's description uses the words "girl" and "college girl" for adults; its Civitai flags and
tags carry nothing minor-coded, and mux refuses such words in a prompt with an adult LoRA anyway.

**Read from Party Time's file** (header only, by range request, 2026-12-27): BFL names (`diffusion_model.double_blocks.N.img_attn.qkv.lora_A` …),
5 double and 20 single blocks, 3072 wide, MLP 18432, `ss_base_model_version: flux2_klein_4b`, ai-toolkit 0.13.20, 18,000
steps, rank 128. mux tells it as family `flux2`. Klein Fixes' file asks for a sign-in to read: mux reads its header with
the Civitai key when it fetches it, and refuses it if it is not klein 4B.

## Licences

- **Party Time v2.1** — Civitai model licence (whoforscuba): commercial use Image, RentCivit, Rent, Sell, SellMerge;
  derivatives allowed; credit not required (credited anyway, `credit` on the LoRA); a different licence allowed.
- **Klein Fixes (NSFW) 4B** — Civitai model licence (Felldude): commercial use Image, RentCivit; derivatives **not**
  allowed (mux publishes no changed weights); credit not required (credited anyway).
- Both are used with **FLUX.2 [klein] 4B** (Black Forest Labs, Apache-2.0) and mflux-community's q4 weights (Apache-2.0).
- Under the owner's standing rule (research, not commercial, the world) all of this may be used. If a tenant ever
  charges for pictures made with them, raise it with the owner first.

## How it is gated

- **Family:** `flux2` now takes adult LoRAs (`LORA_FAMILIES.flux2.adult`, `server/src/loras.ts`); only the admin adds
  one, a tenant's own adult LoRA is still refused (`adult`).
- **Who:** the set is shared to the tenant **`owner`** only (`KLEIN_ADULT_TENANTS`, the LoRAs' `tenants`), and that
  tenant must also name **`+adult-loras`** (opt-in; "everything" does not include it). Another tenant with
  `+adult-loras` (e.g. one opted in for Wan) does not see them. **Thread stays off:** the Railway gateway never sends
  the adult header on an image route, and the set is not shared to `gateway-railway:*` anyway. `deploy/klein-adult.sh
  --install` makes the tenant `owner` (`image`, `image-edit`, `+adult-loras`) if it is missing, **without a key**: the
  owner makes one on its Tenant page in mux's web app.
- **With an adult LoRA on a request** (the same rules as the video routes):
  1. **The AI label is burned in** on every picture (Thread's pill in the bottom-right corner, and `AI-generated: true`
     in the PNG's text), `label_burned: true` in the answer. It cannot be turned off (`server/images/image_server.py`).
  2. **Fictional adults only, nothing without consent:** a prompt with words about minors (child, kid, teen, teenager,
     schoolgirl, young girl, loli, underage, …) or non-consent (rape, asleep, unconscious, drugged, forced, …) is
     refused `refused_content` before anything is made (`screenAdultPrompt`; images now pass the prompt too).
  3. **An edit needs `image_source`:** `"generated"` (the input is an AI-made picture of no real person, e.g. one of
     Elin's) or `"consented"` (every real person in it gave recorded consent). Without it: 400 `refused_content`. mux
     has no person check of its own; this word is the caller's. Never an "undress" of a photo of a real person.
- Refused for every LoRA as before: a real person's likeness (`likeness`, Civitai's `poi`), illegal content, minors.

## Using it, with Elin's LoRA

`POST /v1/images/generations` (or `/v1/images/edits` with `image_source`), with the tenant `owner`'s key:

```json
{ "model": "image", "size": "768x1024", "seed": 42,
  "prompt": "elinthread woman, a 24-year-old fictional adult woman, nude, standing by a window, soft daylight, photo",
  "loras": [ { "id": "<Elin's LoRA id>", "scale": 1.0 },
             { "id": "klein-party-time", "scale": 0.8 },
             { "id": "klein-nsfw-fixes", "scale": 0.5 } ] }
```

- Up to **3 LoRAs**, each with its own **strength `scale` 0–2** (none given: the LoRA's `default_scale`). mflux bakes
  them into the weights at load (one pipeline per LoRA set; another set reloads klein, seconds). The answer's
  `loras_applied` says which ran at what scale, with their SHA-256.
- Start with Elin at 1.0 and Party Time at 0.7–0.8; lower Party Time if her face drifts (two LoRAs pull on the same
  layers) or if nudity leaks into clothed parts; add Fixes at 0.4–0.6 only when anatomy is off.
- **Elin's LoRA must be visible to the tenant `owner`.** A LoRA trained through Thread belongs to
  `gateway-railway:thread`; share it with the admin token, keeping Thread's use: `PATCH /api/admin/loras/<id>
  {"owner_tenant": null, "tenants": ["gateway-railway:thread", "owner"]}`. A LoRA trained with the `owner` key is
  already the owner's.
- Its trigger word (e.g. `elinthread woman`) goes in the prompt; Party Time has none (say nude / naked / topless).

## Running it

```sh
./deploy/klein-adult.sh --install   # gpu lane: build and restart mux and the image server when idle, tenant owner, fetch the set
./deploy/klein-adult.sh --test      # light lane: four pictures through a temporary tenant + the refusals; removes what it made
./deploy/klein-adult.sh --check     # light lane: report
cd server && node --import tsx --import ./test/setup.ts --test test/loras-klein-adult.test.ts
python3 server/images/test_image_loras.py
```

The files go to `~/.mux/loras/flux2/`, which is a link to the external drive (`deploy/adult-loras.sh` moved the
library there, by the drive rule). The pins (Civitai version and SHA-256) are in `BUILTIN_LORAS`, as for the other
adult sets; `deploy/addons/*.pins` carry no adult LoRAs.

| id | Civitai version | File | Size | SHA-256 |
|---|---|---|---|---|
| `klein-party-time` | 3373883 (model 2458332) | `party_time_v2.1_klein4b.safetensors` | 369,644,360 B | `3a281e338b72e5219d6ffcea6ca8700d436ecb83abbd9c1124814a622f68fa51` |
| `klein-nsfw-fixes` | 2802658 (model 2482439) | `FLUX_NSFW_Fix.safetensors` | 184,832,184 B | `fd8b9455ad344ed6c8017dbc9eefd34a4851a33e7bbb0c8d2d9a4c3632ba0320` |

## Measured on this Mac

- 2026-12-27, `--install` (job 20261227-770b11, gpu lane, waited for the image server to finish another agent's work
  before restarting it): mux rebuilt at 80b24c8; tenant `owner` made (`image`, `image-edit`, `+adult-loras`, no key);
  both LoRAs fetched with the Civitai key and **ready**: `klein-party-time` 353 MB, `klein-nsfw-fixes` 176 MB, both told
  as family `flux2` (so Klein Fixes' header is klein 4B too) and `adult: true`; files on the drive
  (`~/.mux/loras → /Volumes/PortableSSD/mux-cold/loras`). Only `owner` has `+adult-loras`.
- **Not yet run:** `--test` (the first pictures, time with the LoRAs baked into the q4 weights, the label on the
  picture, the two refusals on the Mac). The code paths are covered by `test/loras-klein-adult.test.ts` and
  `test_image_loras.py` (stand-in servers), not by a picture.
