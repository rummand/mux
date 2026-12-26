"""HunyuanVideo 1.5 (Tencent, 8.3B) for mux, through diffusers on PyTorch's MPS backend — route `video-hunyuan`.

Why this model and runtime, its licence (Tencent Hunyuan Community License), the weights and their pins, what it costs
and what is not yet measured: docs/video-hunyuan.md. In short: text to video and image to video at 480p and 720p,
24 fps, up to 121 frames (5 s), from the diffusers-format repos of `hunyuanvideo-community` (diffusers 0.42.1's
HunyuanVideo15Pipeline and HunyuanVideo15ImageToVideoPipeline). No credible MLX port exists (checked 2026-12-25).

Variants (one transformer in memory at a time; the text encoders and the VAE are shared and stay loaded):
  t2v-480  480p T2V, CFG-distilled (guidance 1, so one pass a step), 50 steps        848x480, 480x848
  t2v-720  720p T2V, the full model (CFG 6, two passes a step), 50 steps             1280x720, 720x1280
  i2v-480  480p I2V, step-distilled (guidance 1), 8 steps (4–12)                     848x480, 480x832
  i2v-720  720p I2V, CFG-distilled (guidance 1), 50 steps — only if deployed          1280x720, 720x1264
A request with image_b64 is image to video; without, text to video. The size picks 480p or 720p.

The job API, the queue, the Mac-wide GPU lock (one video job on this Mac at a time, across every video server), the
AI label and the mp4 writer are video_server.py's; this file is only the model. **The AI label is burned into every
frame of every clip and cannot be turned off** (no `label` gets the default mark; `label: false` is 400). The open
weights have no content filter and none is added; the label, mux's LoRA refusals (likeness, minors, non-consent) and the
tenants' own consent checks are the protections, and stay.

LoRAs (`loras: [{id, scale}]` resolved by mux to files of its library, HunyuanVideo 1.5 family): loaded into the
transformer with PEFT (diffusers' load_lora_adapter) after their names are mapped from Tencent's / ComfyUI's / kohya's
to diffusers'; at most 3, scale 0–2; the same set on the next job is kept, another set replaces it.

Runs in ~/.mux/video-hunyuan-venv (deploy/video-hunyuan.sh) on 127.0.0.1:8341 (launchd com.mux.video-hunyuan).

  POST /v1/videos/generations {model: "video-hunyuan", prompt, negative_prompt?, seed?, seconds (1–5), fps (16–24,
       default 24), size?, image_b64? (the first frame, cropped to fill), steps?, guidance_scale? (t2v-720 only),
       loras?, label?}                                   → 202 {id, status: "queued", model}
  GET  /v1/videos/{id}  → as video_server.py, plus variant, steps and stats {seconds, peak_gb, load_s} once done
  GET  /v1/videos/{id}/content, POST /v1/videos/{id}/cancel → as video_server.py
"""
import gc, importlib, importlib.util, json, os, re, subprocess, sys, time

here = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("video_server", os.path.join(here, "video_server.py"))
vs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vs)

PORT = int(os.environ.get("MUX_HUNYUAN_PORT", "8341"))
MODEL = os.environ.get("MUX_HUNYUAN_MODEL", "hunyuanvideo-1.5")
# One folder per part, each moved whole by cold storage: <ROOT>/hunyuanvideo-1.5-base (the 720p T2V repo: text encoders,
# VAE, the full transformer) and hunyuanvideo-1.5-<variant repo> (a transformer, its scheduler and guider; I2V's image
# encoder)
ROOT = os.path.expanduser(os.environ.get("MUX_HUNYUAN_DIR", "~/.mux/models"))
PREFIX = "hunyuanvideo-1.5-"
DEVICE = os.environ.get("MUX_HUNYUAN_DEVICE", "mps")
# Memory: to load (text encoder 15 GB + a transformer 16.7 GB + VAE, byT5, SigLIP: ~36 GB in bf16, plus the clip's
# activations) macOS must be able to give this much; once loaded, a job needs only RUN_FREE_GB more. Short of it a job
# waits up to WAIT_MEM_S (another video server lets its model go after 10 idle minutes), then fails out_of_memory.
MIN_FREE_GB = float(os.environ.get("MUX_HUNYUAN_MIN_FREE_GB", "48"))
RUN_FREE_GB = float(os.environ.get("MUX_HUNYUAN_RUN_FREE_GB", "12"))
SWITCH_FREE_GB = float(os.environ.get("MUX_HUNYUAN_SWITCH_FREE_GB", "28"))   # another variant: its transformer + the clip
WAIT_MEM_S = float(os.environ.get("MUX_HUNYUAN_WAIT_MEM_S", "900"))
MAX_SWAP_GB = float(os.environ.get("MUX_HUNYUAN_MAX_SWAP_GB", "30"))
MAX_SWAP_GROWTH_GB = float(os.environ.get("MUX_HUNYUAN_MAX_SWAP_GROWTH_GB", "4"))
TIMEOUT_S = float(os.environ.get("MUX_HUNYUAN_TIMEOUT_S", str(6 * 3600)))
# Attention on MPS is computed a slice of queries at a time when the scores would pass this many bytes (a 5 s 480p clip
# is ~50 000 tokens: 16 heads × 50 000² scores is 80 GB in one piece)
ATTN_BUDGET = float(os.environ.get("MUX_HUNYUAN_ATTN_BUDGET_GB", "4")) * 1024**3
VAE_DTYPE = os.environ.get("MUX_HUNYUAN_VAE_DTYPE", "bf16")   # the diffusers example's; "fp32" for a finer decode
MAX_FRAMES = 121   # 5 s at 24 fps: what the model was trained on (its default video_length)
LORA_ROOT = os.path.realpath(os.path.expanduser(os.environ.get("MUX_LORA_DIR", "~/.mux/loras")))

VARIANTS = {
    "t2v-480": {"dir": "480p_t2v_distilled", "kind": "t2v", "steps": 50, "range": (8, 50), "cfg": False,
                "sizes": {"848x480": (848, 480), "480x848": (480, 848)}},
    "t2v-720": {"dir": "base", "kind": "t2v", "steps": 50, "range": (8, 50), "cfg": True,
                "sizes": {"1280x720": (1280, 720), "720x1280": (720, 1280)}},
    "i2v-480": {"dir": "480p_i2v_step_distilled", "kind": "i2v", "steps": 8, "range": (4, 12), "cfg": False,
                "sizes": {"848x480": (848, 480), "480x832": (480, 832)}},
    "i2v-720": {"dir": "720p_i2v_distilled", "kind": "i2v", "steps": 50, "range": (8, 50), "cfg": False,
                "sizes": {"1280x720": (1280, 720), "720x1264": (720, 1264)}},
}
ALIASES = {"480x832": "480x848", "720x1264": "720x1280"}   # a portrait asked as T2V's size gets I2V's bucket, and back
SHARED = ("text_encoder", "text_encoder_2", "tokenizer", "tokenizer_2", "vae")
NAMES = {"video-hunyuan", MODEL}

vs.MODEL, vs.NAMES, vs.DEVICE = MODEL, NAMES, DEVICE
vs.SIZES = {s: wh for v in VARIANTS.values() for s, wh in v["sizes"].items()}


def variant_dir(name):
    return os.path.join(ROOT, PREFIX + VARIANTS[name]["dir"])


def installed(name):
    return os.path.isfile(os.path.join(variant_dir(name), "transformer", "config.json"))


def frames_for(n):
    """HunyuanVideo makes 4k+1 frames (its VAE packs 4 frames to one latent): the fewest that cover n."""
    return n if (n - 1) % 4 == 0 else n + (4 - (n - 1) % 4)


def swap_gb():
    try:
        out = subprocess.run(["sysctl", "-n", "vm.swapusage"], capture_output=True, text=True, timeout=5).stdout
        m = re.search(r"used = ([\d.]+)([MG])", out)
        return float(m.group(1)) / (1024 if m.group(2) == "M" else 1) if m else None
    except Exception:  # noqa: BLE001
        return None


def footprint_gb(pid=None):
    """This process's physical footprint (Activity Monitor's Memory, MPS buffers included)."""
    pid = pid or os.getpid()
    try:
        out = subprocess.run(["footprint", "-p", str(pid), "-f", "bytes", "--noCategories"], capture_output=True, text=True, timeout=10).stdout
        m = re.search(r"Footprint: (\d+) B", out)
        if m:
            return int(m.group(1)) / 1024**3
    except Exception:  # noqa: BLE001
        pass
    try:
        return int(subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True, timeout=5).stdout) / 1024**2
    except Exception:  # noqa: BLE001
        return None


# ── Requests ─────────────────────────────────────────────────────────────────────────────────────────────────────

def read_label(v):
    """The AI label always goes on: no label asked means the default mark; false is refused."""
    if v is False:
        raise vs.BadInput("label cannot be turned off on video-hunyuan: every clip carries the AI label")
    return vs.read_label({} if v is None or v is True else v)


def lora_files(raw):
    """mux's resolved `loras` ([{id, scale, sha256, path}]) → ([(path, scale)], loras_applied). At most 3, scale 0–2,
    files of mux's library only (never a path from anywhere else)."""
    if raw in (None, []):
        return [], []
    if not isinstance(raw, list) or len(raw) > 3:
        raise vs.BadInput("loras: at most 3")
    files, applied = [], []
    for it in raw:
        it = it if isinstance(it, dict) else {}
        path = os.path.realpath(str(it.get("path") or ""))
        if not path.startswith(LORA_ROOT + os.sep) or not path.endswith(".safetensors") or not os.path.isfile(path):
            raise vs.BadInput("loras: a LoRA must be a file of mux's library (send its id to mux, not here)")
        scale = it.get("scale", 1)
        if isinstance(scale, bool) or not isinstance(scale, (int, float)) or not 0 <= scale <= 2:
            raise vs.BadInput("loras: scale from 0 to 2")
        files.append((path, float(scale)))
        applied.append({"id": str(it.get("id") or ""), "scale": float(scale), "sha256": str(it.get("sha256") or "")})
    return files, applied


def pick_variant(size, image):
    """(variant, size) for a request: image → I2V, else T2V; the size says 480p or 720p."""
    kind = "i2v" if image else "t2v"
    names = [n for n, v in VARIANTS.items() if v["kind"] == kind]
    for want in (size, ALIASES.get(size), {v: k for k, v in ALIASES.items()}.get(size)):
        for n in names:
            if want in VARIANTS[n]["sizes"]:
                return n, want
    allowed = sorted({s for n in names for s in VARIANTS[n]["sizes"]})
    raise vs.BadInput(f"size must be one of {', '.join(allowed)} for {'image' if image else 'text'} to video")


def validate(b):
    if not isinstance(b, dict):
        raise vs.BadInput("the body must be a JSON object")
    name = b.get("model", "video-hunyuan")
    if name not in NAMES:
        raise vs.BadInput(f"model must be video-hunyuan (got {str(name)[:40]})")
    prompt = b.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise vs.BadInput("prompt is required")
    if len(prompt) > 4000:
        raise vs.BadInput("prompt is longer than 4000 characters")
    neg = b.get("negative_prompt")
    if neg is not None and not isinstance(neg, str):
        raise vs.BadInput("negative_prompt must be text")
    for unsupported in ("reference_images_b64", "camera", "control"):
        if b.get(unsupported) is not None:
            raise vs.BadInput(f"video-hunyuan does not take {unsupported}: use image_b64 (the first frame)")
    fps = vs.number({"fps": b.get("fps", 24)}, "fps", 16, 24, integer=True)
    seconds = vs.number(b, "seconds", 1, 5)
    n = max(1, round(seconds * fps))
    if frames_for(n) > MAX_FRAMES:
        raise vs.BadInput(f"seconds × fps makes {frames_for(n)} frames; HunyuanVideo 1.5 makes at most {MAX_FRAMES} (5 s at 24 fps)")
    image = b.get("image_b64")
    variant, size = pick_variant(b.get("size", "848x480"), image is not None)
    if not installed(variant):
        raise vs.BadInput(f"{variant} is not installed on this Mac (deploy/video-hunyuan.sh{' --with-i2v-720' if variant == 'i2v-720' else ''})")
    v = VARIANTS[variant]
    steps = b.get("steps", v["steps"])
    lo, hi = v["range"]
    steps = vs.number({"steps": steps}, "steps", lo, hi, integer=True)
    guidance = None
    if b.get("guidance_scale") is not None:
        if not v["cfg"]:
            raise vs.BadInput(f"guidance_scale: {variant} is distilled to run without guidance (only the 720p text-to-video model takes it)")
        guidance = vs.number(b, "guidance_scale", 1, 10)
    seed = b.get("seed")
    if seed is None:
        seed = vs.secrets.randbelow(2**31)
    elif isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 2**31:
        raise vs.BadInput("seed must be a whole number from 0 to 2^31 - 1")
    loras, applied = lora_files(b.get("loras"))
    w, h = v["sizes"][size]
    req = {"prompt": prompt.strip(), "negative_prompt": (neg or "").strip() or None, "seconds": seconds, "fps": fps,
           "size": size, "seed": seed, "frames": n, "variant": variant, "steps": steps, "guidance": guidance,
           "image": vs.first_frame(vs.b64(image, "image_b64"), w, h) if image is not None else None,
           "label": read_label(b.get("label")), "stats": {}, "loras": loras, "loras_applied": applied}
    return req


# ── Attention a slice at a time, and the VAE's conv3d by frames (MPS) ───────────────────────────────────────────────

def chunked_attention(orig, cat, budget=None, applies=lambda q: True):
    """scaled_dot_product_attention in slices of queries when the scores would pass `budget` bytes. Each slice is the
    same sum as the whole (softmax runs over keys, which are never cut), so the result is equal. `cat` joins the slices
    on the query axis (torch.cat); `applies(q)` says whether to slice (only on MPS)."""
    def sdpa(q=None, k=None, v=None, attn_mask=None, dropout_p=0.0, is_causal=False, scale=None, **kw):
        # diffusers calls it with keywords (query=, key=, value=), as torch names them: both spellings are taken
        q = kw.pop("query") if q is None else q
        k = kw.pop("key") if k is None else k
        v = kw.pop("value") if v is None else v
        limit = ATTN_BUDGET if budget is None else budget
        if is_causal or len(q.shape) != 4 or not applies(q):
            return orig(q, k, v, attn_mask=attn_mask, dropout_p=dropout_p, is_causal=is_causal, scale=scale, **kw)
        b, heads, lq, _ = q.shape
        per_row = b * heads * k.shape[-2] * 4   # the scores of one query row, float32 at worst
        rows = max(1, int(limit // per_row))
        if rows >= lq:
            return orig(q, k, v, attn_mask=attn_mask, dropout_p=dropout_p, is_causal=is_causal, scale=scale, **kw)
        outs = []
        for i in range(0, lq, rows):
            m = attn_mask
            if m is not None and len(m.shape) >= 2 and m.shape[-2] == lq:
                m = m[..., i:i + rows, :]
            outs.append(orig(q[:, :, i:i + rows], k, v, attn_mask=m, dropout_p=dropout_p, is_causal=False, scale=scale, **kw))
        return cat(outs, 2)
    sdpa.mux_chunked = True
    return sdpa


def use_chunked_attention():
    import torch
    import torch.nn.functional as F
    if not getattr(F.scaled_dot_product_attention, "mux_chunked", False):
        F.scaled_dot_product_attention = chunked_attention(F.scaled_dot_product_attention, lambda xs, d: torch.cat(xs, dim=d),
                                                           applies=lambda q: q.device.type == "mps")


def conv3d_by_frames(self, x):
    """diffusers' HunyuanVideo15CausalConv3d.forward (replicate pad, then conv3d) as conv2d over the kernel's time taps,
    one output frame at a time: on MPS a conv3d of a video VAE's size holds scratch outside PyTorch's allocator
    (docs/video.md, docs/video-camera.md). The same sums; test_hunyuan_server.py checks it against conv3d where PyTorch
    is installed."""
    import torch
    import torch.nn.functional as F
    conv = self.conv
    if conv.dilation != (1, 1, 1) or conv.groups != 1 or conv.padding not in ((0, 0, 0), "valid"):
        return _CONV3D[0](self, x)
    xp = F.pad(x, self.time_causal_padding, mode=self.pad_mode)
    kt, st = conv.kernel_size[0], conv.stride[0]
    n = (xp.shape[2] - kt) // st + 1
    out = None
    for o in range(n):
        acc = None
        for k in range(kt):
            y = F.conv2d(xp[:, :, o * st + k], conv.weight[:, :, k], None, conv.stride[1:], 0)
            acc = y if acc is None else acc.add_(y)
        if conv.bias is not None:
            acc.add_(conv.bias.view(1, -1, 1, 1))
        if out is None:
            out = acc.new_empty(acc.shape[0], acc.shape[1], n, acc.shape[2], acc.shape[3])
        out[:, :, o] = acc
        del acc
    return out


_CONV3D = []


def use_conv3d_by_frames():
    from diffusers.models.autoencoders import autoencoder_kl_hunyuanvideo15 as ak
    if not _CONV3D:
        _CONV3D.append(ak.HunyuanVideo15CausalConv3d.forward)
        ak.HunyuanVideo15CausalConv3d.forward = conv3d_by_frames


# ── LoRA names: Tencent's / ComfyUI's / kohya's → diffusers' ───────────────────────────────────────────────────────

# Tencent's module names in a double-stream block → diffusers' (diffusers' scripts/convert_hunyuan_video1_5_to_diffusers.py)
_MODULES = {
    "img_mod.linear": "norm1.linear", "txt_mod.linear": "norm1_context.linear",
    "img_attn_q": "attn.to_q", "img_attn_k": "attn.to_k", "img_attn_v": "attn.to_v", "img_attn_proj": "attn.to_out.0",
    "txt_attn_q": "attn.add_q_proj", "txt_attn_k": "attn.add_k_proj", "txt_attn_v": "attn.add_v_proj", "txt_attn_proj": "attn.to_add_out",
    "img_mlp.fc1": "ff.net.0.proj", "img_mlp.fc2": "ff.net.2", "txt_mlp.fc1": "ff_context.net.0.proj", "txt_mlp.fc2": "ff_context.net.2",
}
_KOHYA = {k.replace(".", "_"): v for k, v in _MODULES.items()}
_DIFFUSERS = re.compile(r"^transformer_blocks\.\d+\.(attn\.(to_[qkv]|add_[qkv]_proj|to_out\.0|to_add_out)|ff(_context)?\.net\.(0\.proj|2)|norm1(_context)?\.linear)$")


def lora_module(name):
    """A LoRA's module name (without .lora_A.weight etc.) → diffusers' module name in the transformer, or None."""
    for p in ("base_model.model.", "model.diffusion_model.", "diffusion_model.", "transformer.", "lora_unet_", "lycoris_"):
        if name.startswith(p):
            name = name[len(p):]
    if _DIFFUSERS.match(name):
        return name
    m = re.match(r"^double_blocks[._](\d+)[._](.+)$", name)
    if not m:
        return None
    rest = _MODULES.get(m.group(2)) or _KOHYA.get(m.group(2))
    return f"transformer_blocks.{m.group(1)}.{rest}" if rest else None


def lora_state_dict(sd):
    """A LoRA's tensors → PEFT's names under `transformer.` (lora_A / lora_B), alpha folded into B (× alpha / rank).
    Returns (state dict, modules mapped, tensors skipped: modules diffusers' transformer does not have here)."""
    parts, alphas, skipped = {}, {}, 0
    for key, t in sd.items():
        m = re.match(r"^(.+?)\.(lora_A|lora_B|lora_down|lora_up)(\.default)?\.weight$", key)
        if m:
            parts.setdefault(m.group(1), {})["A" if m.group(2) in ("lora_A", "lora_down") else "B"] = t
        elif key.endswith(".alpha"):
            alphas[key[:-len(".alpha")]] = t
        else:
            skipped += 1   # dora scales, diff biases, norms: not taken
    out, mapped = {}, 0
    for mod, ab in parts.items():
        target = lora_module(mod)
        if target is None or "A" not in ab or "B" not in ab:
            skipped += len(ab)
            continue
        a, b_ = ab["A"], ab["B"]
        if mod in alphas:
            rank = a.shape[0]
            alpha = float(alphas[mod].item() if hasattr(alphas[mod], "item") else alphas[mod])
            b_ = b_ * (alpha / rank)
        out[f"transformer.{target}.lora_A.weight"] = a
        out[f"transformer.{target}.lora_B.weight"] = b_
        mapped += 1
    return out, mapped, skipped


# ── The model ────────────────────────────────────────────────────────────────────────────────────────────────────

class State:
    """What is loaded: the shared components, the current variant's pipeline, and the LoRAs fused into it."""

    def __init__(self):
        self.shared = None
        self.variant = None
        self.pipe = None
        self.loras = ()


def load_pipeline():
    """Nothing heavy here: the job loads what it needs after it has the memory (render)."""
    if not os.path.isdir(os.path.join(ROOT, PREFIX + "base")):
        raise RuntimeError(f"HunyuanVideo 1.5 is missing ({ROOT}/{PREFIX}base): run deploy/video-hunyuan.sh")
    return State()


def _component(path, lib, cls, dtype):
    mod = importlib.import_module(lib)
    klass = getattr(mod, cls)
    if lib == "transformers" and "Tokenizer" in cls:
        return klass.from_pretrained(path)
    return klass.from_pretrained(path, torch_dtype=dtype)


def _index(path):
    with open(os.path.join(path, "model_index.json")) as f:
        return json.load(f)


def load_variant(state, name):
    """Load (or keep) the shared parts and the variant's transformer and pipeline. The previous transformer goes first."""
    import torch
    t0 = time.time()
    bf16 = torch.bfloat16
    if DEVICE == "mps":
        if not torch.backends.mps.is_available():
            raise RuntimeError("PyTorch has no MPS device here (Apple Silicon with macOS 14 or later is needed)")
        use_chunked_attention()
        if os.environ.get("MUX_HUNYUAN_CONV3D", "frames") == "frames":
            use_conv3d_by_frames()   # MUX_HUNYUAN_CONV3D=native keeps diffusers' conv3d
    if state.shared is None:
        base = os.path.join(ROOT, PREFIX + "base")
        idx = _index(base)
        shared = {}
        for c in SHARED:
            lib, cls = idx[c]
            dtype = torch.float32 if c == "vae" and VAE_DTYPE == "fp32" else bf16
            shared[c] = _component(os.path.join(base, c), lib, cls, dtype)
            if hasattr(shared[c], "to") and c != "tokenizer" and c != "tokenizer_2":
                shared[c] = shared[c].to(DEVICE)
        shared["vae"].enable_tiling()
        state.shared = shared
    if state.variant != name:
        drop_variant(state)
        path = variant_dir(name)
        idx = _index(path)
        lib, cls = idx["transformer"]
        transformer = _component(os.path.join(path, "transformer"), lib, cls, bf16).to(DEVICE)
        pipe_cls = getattr(importlib.import_module("diffusers"), idx["_class_name"])
        pipe = pipe_cls.from_pretrained(path, transformer=transformer, torch_dtype=bf16, **state.shared)
        pipe.to(DEVICE)
        pipe.set_progress_bar_config(disable=True)
        state.pipe, state.variant = pipe, name
        print(f"loaded {name} in {time.time() - t0:.0f} s", file=sys.stderr, flush=True)
    return time.time() - t0


def drop_variant(state):
    if state.pipe is None:
        return
    state.pipe, state.variant, state.loras = None, None, ()
    gc.collect()
    try:
        import torch
        if DEVICE == "mps":
            torch.mps.empty_cache()
    except Exception:  # noqa: BLE001
        pass


def apply_loras(state, loras):
    """The job's LoRAs on the transformer: kept when they are the ones already there, else the old ones go and these
    are loaded (names mapped to diffusers'), at their scales."""
    key = tuple(loras)
    if key == state.loras:
        return
    tr = state.pipe.transformer
    if state.loras:
        if [p for p, _ in state.loras] == [p for p, _ in loras]:
            tr.set_adapters([f"mux{i}" for i in range(len(loras))], [s for _, s in loras])
            state.loras = key
            return
        tr.unload_lora()
        state.loras = ()
    if not loras:
        return
    try:
        for i, (path, _scale) in enumerate(loras):
            sd, mapped, skipped = lora_state_dict(load_lora_file(path))
            if not mapped:
                raise vs.BadInput(f"loras: {os.path.basename(path)} has no layer HunyuanVideo 1.5 has")
            tr.load_lora_adapter(sd, adapter_name=f"mux{i}", prefix="transformer")
            print(f"lora {i}: {mapped} layers{f', {skipped} tensors not taken' if skipped else ''}", file=sys.stderr, flush=True)
        tr.set_adapters([f"mux{i}" for i in range(len(loras))], [s for _, s in loras])
    except Exception:
        try:
            tr.unload_lora()   # none half-loaded is left for the next job
        except Exception:  # noqa: BLE001
            pass
        raise
    state.loras = key


def generator(seed):
    import torch
    return torch.Generator(device="cpu").manual_seed(seed)


def make_guider(scale):
    from diffusers.guiders import ClassifierFreeGuidance
    return ClassifierFreeGuidance(guidance_scale=scale)


def load_lora_file(path):
    from safetensors.torch import load_file
    return load_file(path)


def let_go():
    vs._pipe = None
    gc.collect()
    try:
        import torch
        if DEVICE == "mps":
            torch.mps.empty_cache()
    except Exception:  # noqa: BLE001
        pass
    print(f"let go of {MODEL}", file=sys.stderr, flush=True)


def wait_for_memory(need, on_step):
    t = time.time()
    while True:
        have = vs.available_gb()
        if not (need and have is not None and have < need):
            return
        if time.time() - t >= WAIT_MEM_S:
            raise MemoryError(f"only {have:.0f} GB free on this Mac; video-hunyuan wants {need:g} GB: try again when other models have been let go")
        on_step(0, 1000)
        time.sleep(5)


def render(state, req, on_step):
    """One clip: uint8 frames (n, h, w, 3). on_step may raise Cancelled; a clip that pushes the Mac into swap or runs
    past TIMEOUT_S is stopped."""
    import numpy as np
    t0 = time.time()
    variant = req["variant"]
    loaded = state.variant == variant
    if not loaded and state.pipe is not None:
        drop_variant(state)   # the other variant's transformer goes before this one is waited for and loaded
    wait_for_memory(RUN_FREE_GB if loaded else SWITCH_FREE_GB if state.shared is not None else MIN_FREE_GB, on_step)
    swap0 = swap_gb()
    load_s = 0.0 if loaded else load_variant(state, variant)
    apply_loras(state, req.get("loras") or [])
    pipe = state.pipe
    steps, n = req["steps"], req["frames"]
    w, h = VARIANTS[variant]["sizes"][req["size"]]
    peak = [footprint_gb() or 0.0]
    last = [0.0]

    def step_done(i):
        if time.time() - last[0] > 5:
            last[0] = time.time()
            g = footprint_gb()
            if g:
                peak[0] = max(peak[0], g)
            swap = swap_gb()
            if MAX_SWAP_GB and swap is not None and swap0 is not None and swap > MAX_SWAP_GB and swap - swap0 > MAX_SWAP_GROWTH_GB:
                raise MemoryError(f"stopped: this clip pushed the Mac {swap - swap0:.0f} GB further into swap ({swap:.0f} GB, over {MAX_SWAP_GB:g})")
        if time.time() - t0 > TIMEOUT_S:
            raise RuntimeError(f"the clip took over {TIMEOUT_S / 60:g} minutes and was stopped")
        on_step(i, steps + 1)   # the last share is the VAE's decode

    # Progress, cancel and the guards ride on the scheduler's step (the pipeline has no step callback)
    sched = pipe.scheduler
    real_step = type(sched).step
    count = [0]

    def stepped(*a, **kw):
        out = real_step(sched, *a, **kw)
        count[0] += 1
        step_done(count[0])
        return out

    sched.step = stepped
    guider = pipe.guider
    try:
        if req.get("guidance") is not None:
            pipe.guider = make_guider(req["guidance"])
        kw = {"prompt": req["prompt"], "num_frames": frames_for(n), "num_inference_steps": steps,
              "generator": generator(req["seed"]), "output_type": "np"}
        if req.get("negative_prompt"):
            kw["negative_prompt"] = req["negative_prompt"]
        if VARIANTS[variant]["kind"] == "i2v":
            out = pipe(image=req["image"], **kw).frames[0]
        else:
            out = pipe(height=h, width=w, **kw).frames[0]
    finally:
        try:
            del sched.step
        except AttributeError:
            pass
        pipe.guider = guider
    g = footprint_gb()
    if g:
        peak[0] = max(peak[0], g)
    frames = (np.clip(np.asarray(out)[:n], 0, 1) * 255).round().astype("uint8")
    req["stats"].update({"seconds": round(time.time() - t0, 1), "load_s": round(load_s, 1), "peak_gb": round(peak[0], 1)})
    print(f"clip {variant} {frames.shape[2]}x{frames.shape[1]} {frames_for(n)} frames {steps} steps{' loras' if req.get('loras') else ''}"
          f"{' first-frame' if req.get('image') is not None else ''}: {time.time() - t0:.0f} s (load {load_s:.0f} s), peak {peak[0]:.1f} GB",
          file=sys.stderr, flush=True)
    return frames


# A job keeps its variant, steps and stats for its status after the request is dropped
_job_init, _job_view = vs.Job.__init__, vs.Job.view


def _init(self, req):
    _job_init(self, req)
    self.stats, self.variant, self.steps = req.get("stats"), req.get("variant"), req.get("steps")


def _view(self):
    out = _job_view(self)
    out["variant"], out["steps"] = self.variant, self.steps
    if self.status == "succeeded" and self.stats:
        out["stats"] = dict(self.stats)
    return out


vs.Job.__init__, vs.Job.view = _init, _view
vs.validate, vs.load_pipeline, vs.let_go, vs.render = validate, load_pipeline, let_go, render
vs.NEED_GB = MIN_FREE_GB   # mux sees what a first clip waits for (48 GB), not the 72 GB on disk


def start(port=PORT):
    return vs.start(port)


if __name__ == "__main__":
    have = [n for n in VARIANTS if installed(n)]
    print(f"video-hunyuan on 127.0.0.1:{PORT}: {MODEL} ({DEVICE}; {', '.join(have) or 'no variant installed'}), needs {MIN_FREE_GB:g} GB "
          f"free to load, idle {vs.IDLE_MIN:g} min, kept {vs.KEEP_S / 60:g} min", file=sys.stderr, flush=True)
    start().serve_forever()
