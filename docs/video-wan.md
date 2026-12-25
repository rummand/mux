# Wan 2.2 A14B on mux: `video-wan` (2026-12-25)

The owner, 2026-12-25: *"Download latest LTX and two other super models for Mac also uncensored for porn"*, then *"ADD
these Wan and Hunyuan have community adult add-ons."* This route is Wan 2.2 A14B, text to video and image to video, run
natively in MLX on the Mac Studio, with Wan 2.2 LoRAs from mux's library and a small set of community adult LoRAs behind a
per-tenant opt-in. Like every video route it is an async job on this Mac, and **the AI label is burned into every frame
of every clip; it cannot be turned off** (`label: false` is 400).

**Nothing here has run on the Mac yet.** Everything is tested with stand-ins (`server/video/test_wan_server.py`,
`server/test/video-wan.test.ts`); the times and memory below are estimates until `./deploy/video-wan.sh` records them.

## The model and the pins

| | |
|---|---|
| Model | Alibaba Wan-AI **Wan 2.2 A14B**, two experts (high-noise lays out scene and motion, low-noise finishes detail), 14B active, 27B in all. [`Wan-AI/Wan2.2-T2V-A14B`](https://huggingface.co/Wan-AI/Wan2.2-T2V-A14B) @ `c8c270b13ee05bfa474194ac9fb07a5868a97cea` and [`Wan-AI/Wan2.2-I2V-A14B`](https://huggingface.co/Wan-AI/Wan2.2-I2V-A14B) @ `206a9ee1b7bfaaf8f7e4d81335650533490646a3` (126 GB each: experts in fp32, UMT5-XXL encoder, Wan 2.1 VAE); every file's SHA-256 checked against the Hub's LFS records at that revision |
| Runtime | [Blaizzy/mlx-video](https://github.com/Blaizzy/mlx-video) @ `87db56a51758fefb748a359b90a5283bb8ba4837` (main, 2026-05-13; no release tags, version 0.0.1; MIT), its own `uv.lock` (MLX 0.31.1), in `~/.mux/video-wan-venv`, source in `~/.mux/src/mlx-video`; torch 2.16.0 in the same venv, for the converter only (it reads the official `.pth` files) |
| Conversion | mlx-video's own converter, on the Mac, all on the external drive (owner, 2026-12-25: *"we download to the external drive always"*): official (`h3_fetch`) → bf16 → `--quantize-only --bits 8 --group-size 64` into the drive's cold folder named like the served folder, so the internal disk gets nothing until the model is first used. Quantized: every attention Q/K/V/O and FFN layer; embeddings, norms, head, modulation stay bf16; VAE in float32. The official and bf16 copies are deleted from the drive afterwards (`--keep-source` keeps them) |
| Tokenizer | `google/umt5-xxl` @ `66cb9e7e85526fe440a945569e42c72fb6cbc0ad`, tokenizer files only, in the Hub cache with `refs/main` set to that revision (mlx-video loads it by name; the server runs offline) |
| Speed LoRAs | [`lightx2v/Wan2.2-Lightning`](https://huggingface.co/lightx2v/Wan2.2-Lightning) @ `18bccf8884ec0a078eed79785eb4ef13ea16ce1e` (Apache-2.0): `Wan2.2-T2V-A14B-4steps-lora-rank64-Seko-V2.0` and `Wan2.2-I2V-A14B-4steps-lora-rank64-Seko-V1`, high and low (1.23 GB each, SHA-256 pinned in the deploy script). Kept beside the model, not in the LoRA library |
| Service | `server/video/wan_server.py` on 127.0.0.1:**8338**, launchd `com.mux.video-wan`; one `mlx_video.wan_2.generate` child process per job, nothing held between jobs, a cancel is a kill |
| mux | model `wan2.2-a14b` (kind `video`, opt-in), route `video-wan` lists only it (no fallback). LoRA family `wan22` |
| Disk (on the drive, at rest) | T2V int8 ~31 GB + I2V int8 ~31 GB (text encoder and VAE hard-linked between them on the drive) + Lightning 4.9 GB ≈ **~67 GB**. The internal disk gets nothing at install: cold storage knows the three folders as external (`h3_folders`), copies them in on the first request (~79 GB in use, the shared files then two copies) and sends them out after an idle hour. The adult LoRAs (~1.8 GB) sit in mux's LoRA library on the internal disk |
| Disk (drive, during the install) | 126 GB official + 57 GB bf16 + 31 GB int8 per model, one model at a time; the official and bf16 copies deleted after; 20 GB kept free |

Pre-converted MLX copies were looked at and **not used**: `SceneWorks/wan2.2-t2v-a14b-mlx` / `-i2v-` were converted by
SceneWorks' own Rust converter (their key names are not mlx-video's, and the I2V copy has no VAE encoder, which
mlx-video's I2V needs), `Anes1032/Wan2.2-I2V-A14B-mlx-q8` has no T2V twin and no stated converter revision. Converting the
official weights with mlx-video's converter at the pinned commit is the one path whose output the runtime is known to read.

### Why int8, and the memory

- bf16 experts are 28.6 GB each and both stay loaded through a job (mlx-video switches between them every step): ~57 GB
  plus activations. int8 is 15.4 GB each (q4 is 8.4 GB; q8 kept for quality).
- **A LoRA makes the layers it touches bf16 again**: mlx-video dequantizes each targeted layer, merges the LoRA and keeps
  it as bf16 (no per-step cost, no requantization loss). Lightning touches every attention and FFN layer, so a Lightning
  job is close to bf16 in memory (~57 GB of experts). The server asks **44 GB free** for a job without LoRAs and **64 GB**
  with any LoRA (Lightning, the default, included) (`MUX_WAN_MIN_FREE_GB`, `MUX_WAN_MIN_FREE_GB_LORA`), waits up to 15
  minutes for it, and stops a clip that pushes swap past 30 GB and 4 GB past where it started — hq_server's guards.
- The T5 encoder (5.7B, upcast to float32 for the encode) is loaded first and let go before the experts load.
- **The conversion** reads fp32 experts (57 GB each) and writes bf16; its peak was not measured. The script waits for
  72 GB free before converting and 40 GB before quantizing. Run it when the Mac is quiet.

## The API

```
POST /v1/videos/generations {model: "video-wan", prompt, negative_prompt? (≤ 2000), seed?, seconds (1–5), fps? (16 only),
     size? ("1280x720" default | "720x1280" | "832x480" | "480x832"), image_b64? (the first frame → I2V, cropped to fill),
     speed? ("lightning" default: 4 steps, no CFG | "full": the released schedule with CFG, 30 steps),
     steps? (lightning 2–8, full 10–50), loras? [{id, scale}], first_frame_source? ("generated" | "consented"),
     label?: {text?, position?, metadata?}}                                → 202 {id, status: "queued", model}
GET  /v1/videos/{id}         → {id, status, progress, model, error?, seconds, size, fps, label_burned, loras_applied?,
                                stats?: {seconds, peak_gb, mode: t2v|i2v, speed, steps}}
GET  /v1/videos/{id}/content → video/mp4 (H.264, yuv420p, no audio), kept 1 hour
POST /v1/videos/{id}/cancel  → {id, status}
```

- Frames: Wan makes 4k+1; the clip is cut to `seconds × 16`. 81 frames (5 s) is what Wan 2.2 was trained on, so 5 s is
  the cap (`MUX_WAN_MAX_SECONDS`). T2V runs with `--trim-first-frames 1` (4 extra frames made and dropped: the 14B
  models' washed-out first frames); I2V does not (its first frame is the picture).
- Lightning: lightx2v's LoRAs on both experts at 1.0, `--guide-scale 1,1` (no CFG), shift 5, euler, 4 steps. Full:
  mlx-video's config defaults for the released schedule (T2V guide 3.0 low / 4.0 high, shift 12, boundary 0.875; I2V
  3.5 / 3.5, shift 5, boundary 0.900), UniPC, 30 steps unless asked. Note mlx-video's `--guide-scale` pair is
  **(low-noise, high-noise)** in its code, though its README writes "high,low".
- No `control`, `camera` or `reference_images_b64` (400).
- One video job on the Mac at a time across every video server (`~/.mux/run/video-gpu.lock`); a queue of 6 (429
  beyond). Prompts and media are never logged; the log line per clip is its size, frames, mode, steps, LoRA count, time,
  peak memory and exit code.
- `/health` lists `features: [..., "video-wan"]` on a mux that knows the `wan22` LoRA family and the adult-LoRA rule.

### Estimated times (not measured)

Unknown until the deploy's test clips. An order of magnitude from Wan 2.2 A14B on other Apple Silicon reports: with
Lightning, 2 s at 832×480 in a few minutes (most of it loading ~31 GB of experts and merging the LoRAs); 5 s at 1280×720
with Lightning perhaps 10–20 minutes; `full` at 30 steps with CFG is ~15× the denoising work of Lightning — an hour or
more at 720p. Record the real numbers here.

## LoRAs

- Family **`wan22`** (`server/src/loras.ts`): tensors named `blocks.N.self_attn|cross_attn.q|k|v|o` and `blocks.N.ffn.0|2`
  (with or without `diffusion_model.`), `lora_A/lora_B` or `lora_down/lora_up`, 5120 wide, at most 40 blocks — read from
  lightx2v's Lightning and the General NSFW LoRA's headers on 2026-12-25. Wan 2.1 14B LoRAs have the same shapes and pass
  (a trial on 2.2). Refused: 1.3B (1536) and 5B (3072) LoRAs, and **kohya names** (`lora_unet_blocks_0_self_attn_q…`),
  which mlx-video would silently not apply.
- **Experts:** a Wan 2.2 LoRA is a file per expert. mux keeps them as `<id>-high` and `<id>-low`; asking for either half
  brings the other at the same scale (up to six files on a job: three pairs). A file with neither suffix goes to both
  experts (`--lora`), `-high` to `--lora-high`, `-low` to `--lora-low`, after Lightning.
- Paths: only files in mux's library (`~/.mux/loras/wan22/`), resolved and SHA-256-checked by mux; a path from anywhere
  else is 400.

## Adult LoRAs

The open weights have no content filter of their own, and none is added. What is added is a gate and three rules.

**The gate.** An adult LoRA can only be added by the admin (`POST /api/admin/loras {url, adult: true, …}` or the
built-ins below); a tenant's own adult LoRA is still refused (`adult`), as before. A tenant sees or uses an adult LoRA
only if its `allowed` list names **`+adult-loras`** (opt-in: "all routes" does not include it; default off). Through
Railway: the gateway sends `x-mux-lora-adult: 1` only for a caller with `+adult-loras` on Railway, and the Mac believes it
only because its own `gateway-railway` tenant also has `+adult-loras`. `deploy/video-wan.sh --railway` turns this on for
`thread` (and `WAN_ADULT_TENANTS`) and says so in its log.

**The rules**, in mux (`screenAdultPrompt`) and again in the server:

1. **Fictional adults only.** With an adult LoRA, a prompt with words about minors (child, kid, teen, teenager, minor,
   schoolgirl, young girl, loli, underage, …) is refused (`refused_content`).
2. **Nothing without consent.** With an adult LoRA, words for non-consent (rape, non-consensual, asleep, unconscious,
   drugged, forced, …) are refused.
3. **A first frame needs its source.** With an adult LoRA, `image_b64` needs `first_frame_source: "generated"` (an
   AI-made picture of no real person) or `"consented"` (the tenant holds recorded consent of every real person in it).
   mux has no face or person check of its own: **the tenant's consent check (Thread's) is what stands behind that word**,
   as for `image-adult` (docs/chroma.md). An I2V adult LoRA on a photo of a real person without consent is a sexual
   deepfake; Thread must keep its real-person check in front of this route.

Words are a floor, not a guarantee; the tenants keep their own age-gating and prompt checks. The AI label stays on.

### The built-in adult LoRAs (read 2026-12-25)

Chosen by the coordinator's rules: general adult content of fictional adults (anatomy, nudity, sex-act motion); none
trained on a real, identifiable person; nothing minor-coded; no non-consent or violence; Hugging Face first; pinned by
SHA-256. Fetched by `POST /api/admin/loras/builtins?set=wan-adult` (the deploy script does it).

| ids | What | Source and pin | Licence | Credit |
|---|---|---|---|---|
| `wan-general-nsfw-high`, `-low` | **WAN General NSFW** v0.08a for Wan 2.2 I2V-A14B: general sex-act motion and anatomy; trigger `nsfwsks`, strength 0.9 | Hugging Face mirror [`lopi999/Wan2.2-I2V_General-NSFW-LoRA`](https://huggingface.co/lopi999/Wan2.2-I2V_General-NSFW-LoRA) @ `9fe7b18187b02e4bd403f353e5aeea130b471111`: `NSFW-22-H-e8.safetensors` `34e2144d…cda39`, `NSFW-22-L-e8.safetensors` `d6b78374…146db` (613.5 MB each) — the same SHA-256 as Civitai's versions 2073605 / 2083303 | Mirror's card: MIT. Civitai original: derivatives allowed, credit not required, commercial use only by renting on Civitai | **CubeyAI** ([civitai.com/models/1307155](https://civitai.com/models/1307155)); mirrored by lopi999 |
| `wan-dr34ml4y-high`, `-low` | **DR34ML4Y All-In-One NSFW** v2 (Wan 2.2 I2V-A14B): missionary, cowgirl, doggy, blowjob positions; triggers `m15510n4ry`, `bl0wj0b`, `d0ubl3_bj`, `d0gg1e`, `c0wg1rl` | Civitai versions 2553151 (high, `d9931756…c8c68`) and 2553271 (low, `066ee4bf…1601f`), 293 MB each. **Civitai asks for an account key to download**: until the owner puts `CIVITAI_TOKEN=<key>` in `~/.mux/civitai.env` (mux reads it there on each use, else from `mux.env`; never in the repo, never printed), the deploy reports `needs_civitai_token` | Civitai: derivatives not allowed (we publish none), credit not required, commercial use only by renting on Civitai | **c0ur4ge and ERA5ER** (DR34MSC4PE), [civitai.com/models/1811313](https://civitai.com/models/1811313) |

Why each passed: Civitai marks neither as a real person (`poi: false`); their names, tags, trigger words, descriptions and
(for CubeyAI) the Hugging Face dataset names were read for minor-coded and non-consent words and had none; both describe
general positions and anatomy of adults, not a person. Not verified: the training sets themselves (neither publishes
its images); CubeyAI calls v0.08a "experimental … slightly underbaked". Both are trained on **I2V**; on T2V they are a
trial (same tensor names and shapes; CubeyAI's 2.1 card says it "can be loaded as T2V or I2V"). The DR34ML4Y files'
tensor names could not be read without the key: if they are kohya names, mux refuses them as `family_unsupported` in
words rather than run a LoRA that does nothing.

Looked at and **refused**:

- `JERRYNPC/WAN2.2-LORA-NSFW`: no licence, and one file (`WAN2.2-T2V_大S-LOWNOISE`) is named after a real celebrity.
- The_Cook's **NSFW Posing Nude** (Civitai 1648982): its card's own use is *"The clothing suddenly disappears, revealing
  her naked body"* on I2V — an undressing tool for a pictured person.
- `NSFW-API/NSFW_Wan_14b`: a full fine-tune for Wan 2.1 (28 GB checkpoints; its 1.2 GB LoRA is Wan 2.1 T2V), trained on
  posts from ~1,250 subreddits of real people, which cannot be checked for consent.
- Narrow single-act LoRAs (cumshot, deepthroat, facefuck…): the ask was for a small general set.

## Licences

- **Wan 2.2 A14B weights: Apache-2.0** (the model cards). Keep the licence and a NOTICE with modifications: the deploy
  writes `NOTICE.txt` into each converted folder ("converted and quantized" with the source revision). Wan's card adds,
  beside Apache-2.0: Alibaba claims no rights over generated content; users are fully accountable, and use "must not
  involve sharing any content that violates applicable laws, causes harm to individuals or groups, disseminates personal
  information intended for harm, spreads misinformation, or targets vulnerable populations". Credit: Wan Team, Alibaba.
- **mlx-video: MIT** (Prince Canuma; keep its copyright notice). **MLX: MIT.** **torch: BSD-3-Clause** (converter only).
- **Wan2.2-Lightning: Apache-2.0** (lightx2v / ModelTC).
- **UMT5-XXL tokenizer: Apache-2.0** (Google).
- The adult LoRAs: in the table above. Under the owner's standing rule (research, not commercial, the world as our
  location) all of this may be served. **If a tenant starts charging for output made with the Civitai-licensed adult LoRAs
  (commercial use only by renting on Civitai), raise it with the owner first.**

## Running it

```sh
cd ~/mux && git pull --ff-only origin main
./deploy/video-wan.sh --railway   # through the ops MCP: run_deploy video-wan.sh --railway
./deploy/video-wan.sh --t2v-only  # text to video only (half the download and disk)
~/.mux/video-wan-venv/bin/python server/video/test_wan_server.py   # the server with a stand-in mlx-video
```

Needs: the external drive connected (~235 GB free on it during the install), `brew install uv`, the Hub CLI, ffmpeg.
The download is 252 GB (both models) and the conversion tens of minutes per model; then two 2 s test clips, recorded in
`~/.mux/logs/video-wan-test-*.mp4` (the script brings the model in first: `h3_room 85; h3_in`). Cold storage sends it out after an idle hour; a request brings it back.

## Not verified (until the Mac runs it)

- That mlx-video @ `87db56a` converts and runs Wan 2.2 A14B T2V and I2V on this Mac as its README says; the conversion's
  peak memory; the time per clip; peak memory with Lightning (the 64 GB ask is an estimate).
- That Lightning on int8 experts (dequantized per layer to bf16 by mlx-video) looks right at 4 steps with euler / shift 5.
- That the two adult LoRA pairs (I2V-trained) do what they say on T2V; DR34ML4Y's tensor names.
- 1280×720 vs mlx-video's 1280×704 (Wan's official size is 1280×720, divisible by 16: it should be fine).

## Speed "distill": LightX2V's newest 4-step LoRAs (must-haves, 2026-12-25)

`speed: "distill"` uses `lightx2v/Wan2.2-Distill-Loras` @57adea58 (Apache-2.0, 2.6 GB). That is the
`wan2.2_i2v_A14b_{high,low}_noise_lora_rank64_lightx2v_4step_1022` pair for I2V and the `…t2v…_1217` pair for T2V.

- They run as `speed: "lightning"` does: 4 steps, guide 1, shift 5, euler, `--lora-high` / `--lora-low`.
- They are installed by `./deploy/must-haves.sh` into `~/.mux/models/wan2.2-distill-loras` and registered under
  `wan2.2-a14b`. `MUX_WAN_DISTILL` overrides the folder.
- Without them, the request is refused in words that suggest `lightning`. `lightning` (Seko) stays the default.
- Not yet compared on the Mac. The research's reason for adding them is that they are LightX2V's newest.

On the drive for later (`wan2.2-a14b+later`; Apache-2.0):

- rzgar's I2V slow-motion fix.
- alibaba-pai's Wan2.2-Fun reward LoRAs (MPS). They were trained on Fun-InP and are unverified on the base model.
- ostris' orbit-shot camera LoRA.

They would go into the LoRA library as `wan22` pairs (`docs/must-haves.md`).
