# MOSS Image checkpoints on mux: route `image-moss` (2026-12-26)

The owner, 2026-12-26, with a screenshot of Dirty-Moss on Civitai: *"Download"*, then *"Yes set it up"*.

**In short:** models **`dirty-moss-v3`**, **`juggernaut-moss-v1`** and **`juggernaut-moss-turbo-v1`**, route
**`image-moss`** (Dirty-Moss), text to image on `POST /v1/images/generations` and image-to-image / inpainting on
`POST /v1/images/edits`. Each is a whole MOSS Image checkpoint (bf16) sharing Qwen3.5 9B (Q8_0) as its text encoder,
MOSS's tokenizer and the FLUX.2 VAE, run by **stable-diffusion.cpp** behind `server/images/moss_server.py` (launchd
`com.mux.moss`, 127.0.0.1:8346; sd-server on :8347). **The AI label is burned into every image and cannot be turned
off.** **Opt-in only**, like Chroma (`docs/chroma.md`): no tenant reaches them unless its `allowed` names them
(`+image-moss`, or `+dirty-moss-v3` and so on).

## The parts and their licences (read 2026-12-26)

| Part | Source (pinned) | Licence |
|---|---|---|
| MOSS Image (OpenMOSS team): 5B diffusion transformer | the base the checkpoints are fine-tuned from; not downloaded itself | Apache-2.0 (`OpenMOSS-Team/MOSS-Image-Base` card) |
| Dirty-Moss V3 (Sateluco), photographic realism | Civitai model 3015644, version 3511181, `Dirty-MossV3.safetensors` (bf16, 10.2 GB, SHA-256 `A8B8B41D…D219`) | Civitai's permissions: image use, renting and selling allowed |
| Juggernaut Moss V1 (KandooAI), full fine-tune of MOSS Image Base | Civitai 3042282, version 3458135, `juggernaut_moss_v1_bf16.safetensors` (9.9 GB, `99F2920A…BE2B`) | as above |
| Juggernaut Moss Turbo V1 beta (KandooAI), DMD2 | Civitai 3042282, version 3473809, `juggernaut_moss_turbo_v1_bf16.safetensors` (9.9 GB, `BC004C55…F004`) | as above |
| Text encoder: Qwen3.5 9B, Q8_0 GGUF | `unsloth/Qwen3.5-9B-GGUF` @ `3885219b`, `Qwen3.5-9B-Q8_0.gguf` (9.5 GB, `80962657…6ae4`) | Apache-2.0 |
| Tokenizer (Qwen3.5's vocabulary; sd.cpp needs it passed) | `OpenMOSS-Team/MOSS-Image-Base` @ `85975793`, `tokenizer/tokenizer.json` (`06b95093…e523`) | Apache-2.0 |
| VAE: FLUX.2 | `Comfy-Org/MOSS-Image` @ `2929efe3`, `vae/flux2-vae.safetensors` (336 MB, `868fe7b3…6ce8f3`) | Apache-2.0 (the repo's card) |
| stable-diffusion.cpp (leejet) | release `master-1307-0a45f1e`, macOS arm64 zip (`01c76ce5…3b11`, GitHub's digest) in `~/.mux/sdcpp-moss` | MIT |

Chroma keeps its own older sd.cpp build (`~/.mux/sdcpp`); MOSS needs one from 2026-12 or later. `deploy/moss.sh` writes
a `NOTICE` crediting each source beside the weights. Civitai also offers each checkpoint as `int8_convrot` (5.3 GB)
and GGUF; the bf16 files are the creators' originals and fit easily on this Mac.

## How it is served

- **One front, three checkpoints.** The request's `model` picks the checkpoint (the route, or any other name, gives
  Dirty-Moss). sd-server holds one checkpoint at a time; asking for another restarts it with that one (the encoder is
  read again, some seconds). Everything else is `chroma_server.py`'s, which `moss_server.py` loads and configures:
  one image at a time (503 `busy`, in words), sd-server started only with **28 GB** free (`MUX_MOSS_MIN_FREE_GB`;
  503 `memory_busy`) and stopped after 10 idle minutes, `need_gb: 24` while not loaded (mux's roomForService),
  `POST /admin/unload` for the memory governor, no prompt in a log or a file.
- **Each checkpoint with its creator's settings** (overridable per request with `steps` and `guidance_scale`):

  | Model | Steps | CFG | Sampler / scheduler | Default size |
  |---|---|---|---|---|
  | `dirty-moss-v3` | 25 | 2.5 | er_sde / simple | 1152x1440 |
  | `juggernaut-moss-v1` | 30 | 3 | euler / simple | 1024x1024 |
  | `juggernaut-moss-turbo-v1` | 6 | 1 | euler_a / simple | 1024x1024 |

  Flow shift is sd.cpp's default for MOSS (5), which the creators use. Negative prompt: empty by default.
- **Cold storage:** every download goes to the external drive. Each model's folders are the shared one
  (`moss-image-sdcpp`, 9.9 GB) and its own (~10 GB); mux brings them in on the model's first request and sends them
  out after an hour unused.

## Using it

```
POST $MUX_BASE_URL/v1/images/generations        (the tenant must allow +image-moss, or the model by name)
{ "model": "image-moss" | "dirty-moss-v3" | "juggernaut-moss-v1" | "juggernaut-moss-turbo-v1",
  "prompt": "…",                     ≤ 4000 characters; prompt weights as (phrase:1.2)
  "size": "1152x1440",               each side 256–2048, a multiple of 16, ≤ ~3 MP; default: the model's (above)
  "steps": 25, "guidance_scale": 2.5, "negative_prompt": "", "seed": 11, "n": 1,
  "label": { "text", "position", "metadata" } }      optional words/corner; never off
→ { "model": "dirty-moss-v3", "label_burned": true, "seed", "data": [{ "b64_json" }], "stats": { "seconds", "steps", … } }
```

Edits take the same multipart form as Chroma's (`image`, `strength`, optional `mask`, `model`).

## Proven and not proven

| | Status |
|---|---|
| The front: the checkpoint by model, its settings, the restart on a change, the label, refusals | **Proven** with a stand-in sd-server (`server/images/test_moss_server.py`) |
| Pinned files | SHA-256 checked by `deploy/moss.sh` against Civitai's and the Hub's records |
| Real images on this Mac | **Proven** 2026-12-26 (below) |

## Measurements (2026-12-26, M3 Ultra; sd-server's lifetime peak, Metal included)

| Run | Steps | CFG | Time | Peak |
|---|---|---|---|---|
| Dirty-Moss, 512x640 (deploy test, a mossy wall; cold load included) | 12 | 2.5 | **32 s** | 22.2 GB |
| Juggernaut Moss Turbo, 1024x1280 (a woman in a raincoat on a Copenhagen street; checkpoint switch included) | 6 | 1 | **37 s** | 22.1 GB |
| Dirty-Moss at its own settings, 1152x1440 (a bearded man at a kitchen table, flash) | 25 | 2.5 | **271 s** (~10.8 s a step) | 22.1 GB |

Looked at: Dirty-Moss reads as a real amateur photograph (a 2000s compact camera: blown window, flat flash, wool
texture, a used cup), as its creator promises; the 512 wall is film-like and natural. Juggernaut Turbo gives a clean
editorial street photo in 6 steps (believable face and hands, bicycles right, wet cobbles, bokeh). **Through Railway**
(a 5-minute cut), Dirty-Moss at 25 steps and 1152x1440 is too close to the limit: ask fewer steps or a smaller size,
or use `juggernaut-moss-turbo-v1`.

## Running it

```sh
cd ~/_code/mux/mux && git pull --ff-only
./deploy/moss.sh              # sd.cpp, shared parts and checkpoints (to the drive), com.mux.moss, models + route, a test image
./deploy/moss.sh --no-test    # the same without the test image
./deploy/moss.sh --railway    # + route image-moss on Railway, gateway-railway may use the three; MOSS_TENANTS="thread" to open it
```

Remove: `launchctl bootout gui/$(id -u)/com.mux.moss`, delete the three models and route `image-moss` (here and on
Railway), and the folders `moss-image-sdcpp`, `dirty-moss-v3`, `juggernaut-moss-v1`, `juggernaut-moss-turbo-v1` (in
`~/.mux/models` or on the drive's `mux-cold`), and `~/.mux/sdcpp-moss`.
