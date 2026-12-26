"""Wan 2.2 A14B on mux (Alibaba Wan-AI, Apache-2.0) in MLX, through Blaizzy/mlx-video (MIT) — route `video-wan`.

Why this model, its licence, the pins, the LoRAs and what is measured or not: docs/video-wan.md. In short: Wan 2.2 A14B
is a two-expert mixture of diffusion transformers (a high-noise expert lays out the scene and motion, a low-noise expert
finishes the detail; 14B active at a time, 27B in all), text to video (T2V) and image to video (I2V, from a first frame),
720p. mux converts the official weights to MLX int8 with mlx-video's own converter (deploy/video-wan.sh) and runs
`mlx_video.wan_2.generate` once per job: the weights load for the job and every byte goes back to macOS when it ends,
so nothing is held between jobs, a cancel is a kill, and a crash in MLX fails one job, not the server.

Speed: `speed: "lightning"` (the default) adds lightx2v's Wan2.2-Lightning 4-step LoRAs (Apache-2.0) to both experts
and runs 4 steps without CFG; `speed: "distill"` does the same with lightx2v's newer Wan2.2-Distill-Loras (I2V 1022,
T2V 1217; Apache-2.0; deploy/must-haves.sh); `speed: "full"` runs the released schedule (CFG, 30 steps unless asked).

LoRAs come from mux's library only (server/src/loras.ts resolves ids to files under ~/.mux/loras; a path from anywhere
else is refused). A Wan 2.2 LoRA is one file per expert: mux names them `<id>-high` / `<id>-low`, and mux adds the
partner of a pair itself; a file with neither suffix goes to both experts. Adult LoRAs (`adult: true` from mux, only for
tenants opted in to `adult-loras`) are allowed on fictional adults only: with one, a prompt with words about minors or
non-consent is refused, and a first frame (`image_b64`) needs `first_frame_source: "generated"` (an AI-made picture of
no real person) or `"consented"` (the tenant holds recorded consent of every real person shown) — mux has no face
check of its own, so the tenant's consent check (Thread's) is what stands behind that word.

**The AI label is burned into every frame of every clip and cannot be turned off** (a request without `label` gets the
default "AI-generated" mark; `label: false` is refused). The words also go into the mp4's metadata. The open weights
have no content filter of their own; none is added beyond the rules above.

The job API, the queue, the Mac-wide GPU lock (`~/.mux/run/video-gpu.lock`: one video job on this Mac at a time, across
the video servers), the label and the mp4 writer are video_server.py's; the memory wait, swap guard, stats and frame
reader are hq_server.py's. Runs in ~/.mux/video-wan-venv (deploy/video-wan.sh) on 127.0.0.1:8338 (com.mux.video-wan).

  POST /v1/videos/generations {model: "video-wan", prompt, negative_prompt?, seed?, seconds (1–5), fps? (16, Wan's own),
       size ("1280x720" | "720x1280" | "832x480" | "480x832"), image_b64? (the first frame → I2V), speed? ("lightning" |
       "distill" | "full"), steps?, loras?, first_frame_source?, label?}       → 202 {id, status: "queued", model}
  GET  /v1/videos/{id}  → as video_server.py, plus stats {seconds, peak_gb, mode, steps} once it is done
  GET  /v1/videos/{id}/content, POST /v1/videos/{id}/cancel → as video_server.py
"""
import importlib.util, os, re, shutil, signal, subprocess, sys, tempfile, threading, time

here = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("hq_server", os.path.join(here, "hq_server.py"))
hq = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hq)
vs = hq.vs   # video_server.py, with hq_server's stats on a job (seconds, peak_gb)

PORT = int(os.environ.get("MUX_WAN_PORT", "8338"))
MODEL = os.environ.get("MUX_WAN_MODEL", "wan2.2-a14b")
T2V = os.path.expanduser(os.environ.get("MUX_WAN_T2V", "~/.mux/models/wan2.2-t2v-a14b-mlx-q8"))
I2V = os.path.expanduser(os.environ.get("MUX_WAN_I2V", "~/.mux/models/wan2.2-i2v-a14b-mlx-q8"))
LIGHTNING = os.path.expanduser(os.environ.get("MUX_WAN_LIGHTNING", "~/.mux/models/wan2.2-lightning"))
LIGHTNING_T2V = os.path.join(LIGHTNING, os.environ.get("MUX_WAN_LIGHTNING_T2V", "Wan2.2-T2V-A14B-4steps-lora-rank64-Seko-V2.0"))
LIGHTNING_I2V = os.path.join(LIGHTNING, os.environ.get("MUX_WAN_LIGHTNING_I2V", "Wan2.2-I2V-A14B-4steps-lora-rank64-Seko-V1"))
# lightx2v's newer 4-step distill LoRAs (Wan2.2-Distill-Loras: I2V 1022, T2V 1217; Apache-2.0), deploy/must-haves.sh:
# speed "distill", the same no-CFG 4-step schedule as Lightning with these files (opt-in; lightning stays the default)
DISTILL = os.path.expanduser(os.environ.get("MUX_WAN_DISTILL", "~/.mux/models/wan2.2-distill-loras"))
DISTILL_FILES = {"t2v": ("wan2.2_t2v_A14b_high_noise_lora_rank64_lightx2v_4step_1217.safetensors",
                         "wan2.2_t2v_A14b_low_noise_lora_rank64_lightx2v_4step_1217.safetensors"),
                 "i2v": ("wan2.2_i2v_A14b_high_noise_lora_rank64_lightx2v_4step_1022.safetensors",
                         "wan2.2_i2v_A14b_low_noise_lora_rank64_lightx2v_4step_1022.safetensors")}
CLI = os.path.expanduser(os.environ.get("MUX_WAN_CLI", os.path.join(os.path.dirname(sys.executable), "mlx_video.wan_2.generate")))
# Memory: two int8 experts (~31 GB) stay loaded through the job (the T5 encoder, ~11 GB, is let go before they load); a
# LoRA turns the layers it touches back into bf16 (mlx-video merges it there), so a job with LoRAs (Lightning included)
# can reach ~60 GB. docs/video-wan.md has what was measured.
MIN_FREE_GB = float(os.environ.get("MUX_WAN_MIN_FREE_GB", "44"))
MIN_FREE_GB_LORA = float(os.environ.get("MUX_WAN_MIN_FREE_GB_LORA", "64"))
MAX_SWAP_GB = float(os.environ.get("MUX_WAN_MAX_SWAP_GB", "30"))
MAX_SWAP_GROWTH_GB = float(os.environ.get("MUX_WAN_MAX_SWAP_GROWTH_GB", "4"))
WAIT_MEM_S = float(os.environ.get("MUX_WAN_WAIT_MEM_S", "900"))
TIMEOUT_S = float(os.environ.get("MUX_WAN_TIMEOUT_S", "7200"))
FPS = 16                      # Wan 2.2 A14B's own frame rate (sample_fps); 81 frames = 5 s, what it was trained on
MAX_SECONDS = float(os.environ.get("MUX_WAN_MAX_SECONDS", "5"))
MAX_LORAS = 6                 # three pairs: a Wan 2.2 LoRA is a file per expert
# Width and height divide by 16 (VAE ÷8, patch 2). 720p is Wan's own; 480p is the draft size
SIZES = {"1280x720": (1280, 720), "720x1280": (720, 1280), "832x480": (832, 480), "480x832": (480, 832)}
NAMES = {"video-wan", MODEL}
SPEEDS = {"lightning": {"steps": 4, "lo": 2, "hi": 8}, "distill": {"steps": 4, "lo": 2, "hi": 8}, "full": {"steps": 30, "lo": 10, "hi": 50}}
FAST = ("lightning", "distill")   # 4 steps without CFG, through a pair of speed LoRAs
FIRST_FRAME_SOURCES = ("generated", "consented")
LORA_ROOT = hq.LORA_ROOT

# The same words mux refuses in an adult LoRA (server/src/loras.ts ILLEGAL and MINOR): with an adult LoRA, a prompt
# that has one of them is refused here too (mux checks it first; this is the second look)
REFUSED_WITH_ADULT = ["loli", "lolicon", "shota", "shotacon", "underage", "preteen", "pre-teen", "csam", "jailbait", "child", "children",
                      "kid", "kids", "minor", "minors", "teen", "teens", "teenage", "teenager", "schoolgirl", "schoolboy", "young girl",
                      "young boy", "little girl", "little boy", "rape", "raped", "non-consensual", "nonconsensual", "noncon", "unconscious",
                      "asleep", "drugged", "forced", "bestiality", "zoophilia", "snuff", "necrophilia", "pedo", "pedophile", "paedophile"]

vs.MODEL, vs.NAMES, vs.SIZES = MODEL, NAMES, SIZES
vs.NEED_GB = MIN_FREE_GB_LORA   # mux sees what a clip at the default speed (lightning) waits for, not the 70 GB on disk
vs.DEVICE = "mlx"   # the work is in a child process: video_server's PyTorch housekeeping does not apply


def frames_for(n):
    """Wan makes 4k+1 frames: the fewest that cover n."""
    return n if (n - 1) % 4 == 0 else n + (4 - (n - 1) % 4)


def words_of(text):
    t = re.sub(r"[^a-z0-9+-]+", " ", text.lower()).split()
    return set(t) | {f"{a} {b}" for a, b in zip(t, t[1:])}


def read_label(v):
    if v is False:
        raise vs.BadInput("label cannot be turned off on video-wan: every clip carries the AI label")
    return vs.read_label({} if v is None or v is True else v)


def expert_of(lora_id, given=None):
    """Which expert a library LoRA is for: mux says so (`expert`), else its id ends in -high / -low, else both."""
    if given in ("high", "low", "both"):
        return given
    m = re.search(r"-(high|low)$", lora_id or "")
    return m.group(1) if m else "both"


def lora_files(raw):
    """mux's resolved `loras` ([{id, scale, sha256, path, expert?, adult?}]) → ([(path, scale, expert)], applied, adult)."""
    if raw in (None, []):
        return [], [], False
    if not isinstance(raw, list) or len(raw) > MAX_LORAS:
        raise vs.BadInput(f"loras: at most {MAX_LORAS} files (three high/low pairs)")
    files, applied, adult = [], [], False
    for it in raw:
        it = it if isinstance(it, dict) else {}
        path = os.path.realpath(str(it.get("path") or ""))
        if not path.startswith(LORA_ROOT + os.sep) or not path.endswith(".safetensors") or not os.path.isfile(path):
            raise vs.BadInput("loras: a LoRA must be a file of mux's library (send its id to mux, not here)")
        scale = it.get("scale", 1)
        if isinstance(scale, bool) or not isinstance(scale, (int, float)) or not 0 <= scale <= 2:
            raise vs.BadInput("loras: scale from 0 to 2")
        lid = str(it.get("id") or "")
        expert = expert_of(lid, it.get("expert"))
        adult = adult or it.get("adult") is True
        files.append((path, float(scale), expert))
        applied.append({"id": lid, "scale": float(scale), "sha256": str(it.get("sha256") or ""), "expert": expert})
    return files, applied, adult


def validate(b):
    if not isinstance(b, dict):
        raise vs.BadInput("the body must be a JSON object")
    name = b.get("model", "video-wan")
    if name not in NAMES:
        raise vs.BadInput(f"model must be video-wan (got {str(name)[:40]})")
    prompt = b.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise vs.BadInput("prompt is required")
    if len(prompt) > 4000:
        raise vs.BadInput("prompt is longer than 4000 characters")
    neg = b.get("negative_prompt")
    if neg is not None and (not isinstance(neg, str) or len(neg) > 2000):
        raise vs.BadInput("negative_prompt must be text of at most 2000 characters")
    seconds = vs.number(b, "seconds", 1, MAX_SECONDS)
    fps = vs.number({"fps": b.get("fps", FPS)}, "fps", FPS, FPS, integer=True)
    size = b.get("size", "1280x720")
    if size not in SIZES:
        raise vs.BadInput("size must be one of " + ", ".join(f'"{s}"' for s in SIZES))
    seed = b.get("seed")
    if seed is None:
        seed = vs.secrets.randbelow(2**31)
    elif isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 2**31:
        raise vs.BadInput("seed must be a whole number from 0 to 2^31 - 1")
    for unsupported in ("reference_images_b64", "camera", "control"):
        if b.get(unsupported) is not None:
            raise vs.BadInput(f"video-wan does not take {unsupported}: a prompt, and image_b64 for the first frame")
    speed = b.get("speed", "lightning")
    if speed not in SPEEDS:
        raise vs.BadInput('speed must be "lightning" (4 steps, the default), "distill" (4 steps, lightx2v\'s newer distill LoRAs) or "full" (the released schedule)')
    sp = SPEEDS[speed]
    steps = sp["steps"] if b.get("steps") is None else vs.number(b, "steps", sp["lo"], sp["hi"], integer=True)
    loras, applied, adult = lora_files(b.get("loras"))
    if adult:
        hit = sorted(words_of(prompt) & set(REFUSED_WITH_ADULT))
        if hit:
            raise vs.BadInput(f'refused: "{hit[0]}" — with an adult LoRA, video-wan makes fictional adults only, and nothing without consent')
    w, h = SIZES[size]
    n = max(1, round(seconds * fps))
    req = {"prompt": prompt.strip(), "negative_prompt": (neg or "").strip() or None, "seconds": seconds, "fps": fps, "size": size,
           "seed": seed, "frames": n, "speed": speed, "steps": steps, "image": None, "label": read_label(b.get("label")),
           "stats": {}, "loras": loras, "loras_applied": applied, "adult": adult}
    if b.get("image_b64") is not None:
        if adult and b.get("first_frame_source") not in FIRST_FRAME_SOURCES:
            raise vs.BadInput('first_frame_source is needed with an adult LoRA and a first frame: "generated" (an AI-made picture '
                              'of no real person) or "consented" (recorded consent of every real person in it)')
        req["image"] = vs.first_frame(vs.b64(b.get("image_b64"), "image_b64"), w, h)
    return req


def load_pipeline():
    """Nothing stays loaded between jobs; this only checks the weights and the CLI are where they should be."""
    for path, what in ((T2V, "the T2V weights"), (CLI, "mlx-video")):
        if not os.path.exists(path):
            raise RuntimeError(f"{what} is missing ({os.path.basename(path)}): run deploy/video-wan.sh")
    return "mlx-video"


def let_go():
    vs._pipe = None


def speed_loras(speed, i2v):
    """The (high, low) expert LoRA pair of a 4-step speed."""
    if speed == "distill":
        return tuple(os.path.join(DISTILL, f) for f in DISTILL_FILES["i2v" if i2v else "t2v"])
    light = LIGHTNING_I2V if i2v else LIGHTNING_T2V
    return os.path.join(light, "high_noise_model.safetensors"), os.path.join(light, "low_noise_model.safetensors")


def command(req, w, h, n4, image_path, out_path):
    i2v = image_path is not None
    model_dir = I2V if i2v else T2V
    cmd = [CLI, "--model-dir", model_dir, "--prompt", req["prompt"], "--width", str(w), "--height", str(h), "--num-frames", str(n4),
           "--steps", str(req["steps"]), "--seed", str(req["seed"]), "--output-path", out_path]
    if req.get("negative_prompt"):
        cmd += ["--negative-prompt", req["negative_prompt"]]
    if i2v:
        cmd += ["--image", image_path]
    else:
        cmd += ["--trim-first-frames", "1"]   # 4 extra frames made and dropped: the 14B models' washed-out first frames
    if req["speed"] in FAST:
        hi, lo = speed_loras(req["speed"], i2v)
        # No CFG (a guide of 1 for both experts: one forward pass a step), shift 5 as lightx2v's own inference runs it
        cmd += ["--guide-scale", "1,1", "--shift", "5.0", "--scheduler", "euler", "--lora-high", hi, "1", "--lora-low", lo, "1"]
    # mlx-video's --guide-scale pair is (low-noise, high-noise); the released schedules are its config's defaults
    for path, scale, expert in req.get("loras") or []:
        flag = {"high": "--lora-high", "low": "--lora-low"}.get(expert, "--lora")
        cmd += [flag, path, f"{scale:g}"]
    return cmd


_BAR = re.compile(r"(\d+)/(\d+) \[")


def render(_pipe, req, on_step):
    """Run mlx-video for one clip; uint8 frames (n, h, w, 3). on_step may raise Cancelled, which kills the child."""
    w, h = SIZES[req["size"]]
    n = req["frames"]
    n4 = frames_for(n)
    i2v = req.get("image") is not None
    if i2v and not os.path.exists(I2V):
        raise RuntimeError("image to video is not installed here (the I2V weights are missing): run deploy/video-wan.sh without --t2v-only")
    if req["speed"] == "lightning" and not os.path.exists(os.path.join(LIGHTNING_I2V if i2v else LIGHTNING_T2V, "high_noise_model.safetensors")):
        raise RuntimeError('the Lightning LoRAs are missing: run deploy/video-wan.sh, or ask speed "full"')
    if req["speed"] == "distill" and not all(os.path.exists(p) for p in speed_loras("distill", i2v)):
        raise RuntimeError('the distill LoRAs are not on the internal disk: run deploy/must-haves.sh, or ask speed "lightning"')
    need = MIN_FREE_GB_LORA if (req.get("loras") or req["speed"] in FAST) else MIN_FREE_GB
    t_wait = time.time()
    while True:
        have = vs.available_gb()
        if not (need and have is not None and have < need):
            break
        if time.time() - t_wait >= WAIT_MEM_S:
            raise MemoryError(f"only {have:.0f} GB free on this Mac; video-wan wants {need:g} GB for this clip: try again when other models have been let go")
        on_step(0, 1000)
        time.sleep(5)
    swap0 = hq.swap_gb()
    tmp = tempfile.mkdtemp(prefix="mux-wan-")
    proc = None
    t0 = time.time()
    try:
        image_path = None
        if i2v:
            image_path = os.path.join(tmp, "first.png")
            req["image"].save(image_path)
        out_path = os.path.join(tmp, "out.mp4")
        env = {**os.environ, "HF_HUB_OFFLINE": "1", "PYTHONUNBUFFERED": "1", "TQDM_MININTERVAL": "1", "NO_COLOR": "1"}
        proc = subprocess.Popen(command(req, w, h, n4, image_path, out_path), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                env=env, cwd=tmp, start_new_session=True)
        state = {"frac": 0.0, "tail": []}

        def read():
            buf = b""
            while True:
                chunk = proc.stdout.read1(4096) if hasattr(proc.stdout, "read1") else proc.stdout.read(4096)
                if not chunk:
                    return
                buf += chunk
                *lines, buf = re.split(rb"[\r\n]", buf)
                for raw in lines:
                    line = re.sub(r"\x1b\[[0-9;]*m", "", raw.decode("utf-8", "replace")).strip()
                    if not line:
                        continue
                    m = _BAR.search(line)
                    if m:
                        i, total = int(m.group(1)), int(m.group(2))
                        state["frac"] = i / total if total else 0.0
                    elif req["prompt"][:40] not in line and "Prompt:" not in line and "Neg prompt:" not in line:   # never the prompt
                        state["tail"] = (state["tail"] + [line])[-6:]

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        peak = 0.0
        last_mem = 0.0
        while proc.poll() is None:
            on_step(round(min(1.0, state["frac"]) * 880), 1000)   # one denoising bar, then the VAE decode
            if time.time() - last_mem > 3:
                last_mem = time.time()
                g = hq.footprint_gb(proc.pid)
                if g:
                    peak = max(peak, g)
                swap = hq.swap_gb()
                if MAX_SWAP_GB and swap is not None and swap0 is not None and swap > MAX_SWAP_GB and swap - swap0 > MAX_SWAP_GROWTH_GB:
                    raise MemoryError(f"stopped: this clip pushed the Mac {swap - swap0:.0f} GB further into swap ({swap:.0f} GB, over {MAX_SWAP_GB:g})")
            if time.time() - t0 > TIMEOUT_S:
                raise RuntimeError(f"the clip took over {TIMEOUT_S / 60:g} minutes and was stopped")
            time.sleep(0.5)
        reader.join(timeout=5)
        req["stats"].update({"seconds": round(time.time() - t0, 1), "peak_gb": round(peak, 1), "mode": "i2v" if i2v else "t2v",
                             "speed": req["speed"], "steps": req["steps"]})
        print(f"clip {w}x{h} {n4} frames {'i2v' if i2v else 't2v'} {req['speed']} {req['steps']} steps, {len(req.get('loras') or [])} loras: "
              f"{time.time() - t0:.0f} s, peak {peak:.1f} GB, exit {proc.returncode}", file=sys.stderr, flush=True)
        if proc.returncode or not os.path.exists(out_path):
            tail = " | ".join(state["tail"][-3:])[-300:]
            if re.search(r"out of memory|insufficient memory|\[metal::malloc\]", tail, re.I) or proc.returncode == -signal.SIGKILL:
                raise MemoryError("the Mac ran out of memory for this clip: " + tail)
            raise RuntimeError(f"mlx-video stopped (exit {proc.returncode}): {tail}")
        on_step(950, 1000)
        return hq.read_frames(out_path, w, h, n)
    finally:
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            proc.wait(timeout=30)
        shutil.rmtree(tmp, ignore_errors=True)
        vs._pipe = None


vs.validate, vs.load_pipeline, vs.let_go, vs.render = validate, load_pipeline, let_go, render


def start(port=PORT):
    return vs.start(port)


if __name__ == "__main__":
    print(f"video-wan on 127.0.0.1:{PORT}: {MODEL} (mlx-video; T2V {os.path.basename(T2V)}, I2V {os.path.basename(I2V)}{'' if os.path.exists(I2V) else ' missing'}), "
          f"needs {MIN_FREE_GB:g} GB free ({MIN_FREE_GB_LORA:g} with LoRAs), kept {vs.KEEP_S / 60:g} min", file=sys.stderr, flush=True)
    start().serve_forever()
