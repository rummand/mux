"""MiniMax H3 Ref2VA on its released schedule, through mere.run's native Swift/MLX engine — routes `video-h3-base` and
`video-h3-v3`.

One file, two models, set from the environment by their deploy scripts (two launchd agents, two ports):

  video-h3-base  the full base Ref2VA (MiniMaxAI/MiniMax-H3, not pruned, not distilled), as Sawfwair's MLX int8
                 package `Sawfwair/MiniMax-H3-Ref2VA-MLX-8bit` (deploy/video-h3-base.sh, docs/video-h3-base.md)
  video-h3-v3    Singularity V3 (DataifyResearch, a fine-tune of the base Ref2VA with FL2VA layers merged in; not
                 distilled either), converted by mux with mere.run's own ConvRot converter and run beside the base's
                 text encoder and VAEs (deploy/video-h3-v3.sh, docs/video-h3-v3.md)

The job API, the queue, the Mac-wide video GPU lock, the no-mark-unless-`label` rule, the soundtrack and the stats are
singularity_server.py's (and so video_server.py's); this file only swaps the engine: each job runs
`mere.run video generate … --model-root <folder> --reference image:… --progress-json` as a child process, reads its
JSON progress lines, and stops it on cancel, on swap growth or after the time limit. Nothing stays loaded between jobs.

Environment (beside singularity_server.py's MUX_SINGULARITY_* ones, which this file sets defaults for):
  MUX_MERE_RUN            the mere.run binary (~/.mux/mere-run/bin/mere.run)
  MUX_MERE_MODELS         mere.run's model store (~/.mux/mere-run/models; mux never pulls into it)
  MUX_H3_ACCELERATION     quality | balanced | maximum (maximum: the lane mere.run measured; a request may ask another)
  MUX_H3_ACCELERATIONS    the ones a request may ask for (all three; H3-Tiny: quality only, its 6 steps skip nothing)
  MUX_H3_POINTS           mere.run's --steps (schedule points) for a model distilled to one schedule (H3-Tiny: 7)

The same file also serves H3-Tiny 17B few-step (route `video-h3-tiny`, deploy/video-h3-tiny.sh, docs/video-h3-tiny.md):
the pruned 42-block transformer converted by mux, with an AdaLN table for its 6-step schedule.

  POST /v1/videos/generations {model: "video-h3-base", prompt, reference_images_b64: [1–9 pictures], seed?,
       seconds (1–10), size ("512x320" | "320x512" | "256x160" | "160x256" | "864x480" | "480x864"), audio?, label?,
       acceleration? ("quality" | "balanced" | "maximum")}
"""
import importlib.util, json, os, re, shutil, signal, subprocess, sys, tempfile, threading, time

here = os.path.dirname(os.path.abspath(__file__))
for k, v in {"MUX_SINGULARITY_PORT": "8333", "MUX_SINGULARITY_MODEL": "minimax-h3-base-ref2va",
             "MUX_SINGULARITY_ROUTE": "video-h3-base", "MUX_SINGULARITY_DIR": "~/.mux/models/minimax-h3-ref2va-mlx-8bit",
             "MUX_SINGULARITY_SIZES": "512x320,320x512,256x160,160x256,864x480,480x864",
             "MUX_SINGULARITY_DEFAULT_SIZE": "512x320", "MUX_SINGULARITY_WHAT": "H3 Base",
             "MUX_SINGULARITY_DEPLOY": "deploy/video-h3-base.sh", "MUX_SINGULARITY_LABEL": "com.mux.video-h3-base",
             # upstream: 512x320, 124 frames took 1,724 s on an M4 Max; a 10 s clip at 864x480 may take hours
             "MUX_SINGULARITY_TIMEOUT_S": "10800",
             # the int8 transformer (36 GB) and the int8 text encoder (28 GB) are the bulk; an estimate until measured
             "MUX_SINGULARITY_MIN_FREE_GB": "60", "MUX_SINGULARITY_MAX_SWAP_GROWTH_GB": "6",
             "MUX_SINGULARITY_X2": "off", "MUX_SINGULARITY_HOME": "~/.mux/mere-run"}.items():
    os.environ.setdefault(k, v)
_spec = importlib.util.spec_from_file_location("singularity_server", os.path.join(here, "singularity_server.py"))
sg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sg)
vs = sg.vs

MERE = os.path.expanduser(os.environ.get("MUX_MERE_RUN", "~/.mux/mere-run/bin/mere.run"))
MERE_MODELS = os.path.expanduser(os.environ.get("MUX_MERE_MODELS", "~/.mux/mere-run/models"))
ACCELERATIONS = tuple(a.strip() for a in os.environ.get("MUX_H3_ACCELERATIONS", "quality,balanced,maximum").split(",") if a.strip())
ACCELERATION = os.environ.get("MUX_H3_ACCELERATION", "maximum")
# A distilled model runs one fixed schedule, the one its AdaLN table was built for (H3-Tiny few-step: 6 evaluations,
# 7 points); unset, mere.run picks its own
POINTS = int(os.environ["MUX_H3_POINTS"]) if os.environ.get("MUX_H3_POINTS") else None
if ACCELERATION not in ACCELERATIONS:
    raise SystemExit(f"MUX_H3_ACCELERATION must be one of {', '.join(ACCELERATIONS)} (got {ACCELERATION})")
# How far each mere.run stage takes the job's progress (0–1): the denoise is nearly all of the time
STAGES = {"loadingModel": (0.0, 0.03), "loadingEncoder": (0.03, 0.05), "encodingText": (0.05, 0.07),
          "encodingReferenceImages": (0.07, 0.09), "loadingTransformer": (0.09, 0.12), "denoising": (0.12, 0.9),
          "loadingVAE": (0.9, 0.91), "decoding": (0.91, 0.98), "saving": (0.98, 1.0)}


def validate(b):
    req = sg.validate(b)
    acc = b.get("acceleration", ACCELERATION)
    if acc not in ACCELERATIONS:
        raise vs.BadInput("acceleration must be one of " + ", ".join(f'"{a}"' for a in ACCELERATIONS))
    for unsupported in ("x2", "steps", "face_fix"):
        if b.get(unsupported) is not None:
            raise vs.BadInput(f"{sg.ROUTE} does not take {unsupported}: it runs H3's released schedule at the size asked")
    req["acceleration"] = acc
    return req


def load_pipeline():
    """Nothing stays loaded between jobs; this checks that the weights and the engine are where they should be."""
    for f in ("config.json", "transformer.safetensors", "text_encoder.safetensors", "video_vae.safetensors"):
        if not os.path.exists(os.path.join(sg.MODEL_DIR, f)):
            raise RuntimeError(f"the {sg.WHAT} weights are missing ({os.path.basename(sg.MODEL_DIR)}/{f}): run {sg.DEPLOY}")
    if not os.access(MERE, os.X_OK):
        raise RuntimeError(f"mere.run is missing ({MERE}): run {sg.DEPLOY}")
    return "mere.run"


def command(req, refs, out_path):
    w, h = sg.SIZES[req["size"]]
    cmd = [MERE, "video", "generate", "--model-root", sg.MODEL_DIR]
    for p in refs:
        cmd += ["--reference", f"image:{p}"]
    if POINTS:
        cmd += ["--steps", str(POINTS)]
    cmd += ["--num-frames", str(req["frames"]), "--width", str(w), "--height", str(h), "--seed", str(req["seed"]),
            "--h3-acceleration", req["acceleration"], "--progress-json", "--output", out_path, "--", req["prompt"]]
    return cmd


def render(_pipe, req, on_step):
    """Run mere.run for one clip; uint8 frames (n, h, w, 3). on_step may raise Cancelled, which kills it."""
    w, h = sg.SIZES[req["size"]]
    n = req["frames"]
    sg.wait_for_memory(on_step)
    swap0 = sg.swap_gb()
    tmp = tempfile.mkdtemp(prefix="mux-h3-mere-")
    proc = None
    t0 = time.time()
    try:
        refs = []
        for i, im in enumerate(req["references"]):
            p = os.path.join(tmp, f"ref{i + 1}.png")
            im.save(p)
            refs.append(p)
        out_path = os.path.join(tmp, "out.mp4")
        os.makedirs(MERE_MODELS, exist_ok=True)
        env = {**os.environ, "MERERUN_MODELS_DIR": MERE_MODELS, "HF_HUB_OFFLINE": "1"}
        proc = subprocess.Popen(command(req, refs, out_path), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, env=env, cwd=tmp, start_new_session=True)
        state = {"progress": 0.0, "stage": "", "tail": []}

        def read_err():
            for raw in proc.stderr:
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                if line.startswith("{"):
                    try:
                        ev = json.loads(line)
                    except ValueError:
                        ev = None
                    if isinstance(ev, dict) and ev.get("event") == "progress":
                        lo, hi = STAGES.get(str(ev.get("stage")), (state["progress"], state["progress"]))
                        total = int(ev.get("total_steps") or 0)
                        part = min(1.0, max(0.0, int(ev.get("step") or 0) / total)) if total > 0 else 0.0
                        state["progress"] = max(state["progress"], lo + (hi - lo) * part)
                        state["stage"] = str(ev.get("stage"))
                        continue
                if req["prompt"][:40] not in line:   # never keep a line that carries the prompt
                    state["tail"] = (state["tail"] + [line])[-6:]

        def drain_out():
            for _ in proc.stdout:
                pass

        for target in (read_err, drain_out):
            threading.Thread(target=target, daemon=True).start()
        peak = 0.0
        last_mem = 0.0
        while proc.poll() is None:
            on_step(round(state["progress"] * 900), 1000)
            if time.time() - last_mem > 3:
                last_mem = time.time()
                g = sg.footprint_gb(proc.pid)
                if g:
                    peak = max(peak, g)
                swap = sg.swap_gb()
                if sg.MAX_SWAP_GB and swap is not None and swap0 is not None and swap > sg.MAX_SWAP_GB and swap - swap0 > sg.MAX_SWAP_GROWTH_GB:
                    raise MemoryError(f"stopped: this clip pushed the Mac {swap - swap0:.0f} GB further into swap ({swap:.0f} GB, over {sg.MAX_SWAP_GB:g})")
            if time.time() - t0 > sg.TIMEOUT_S:
                raise RuntimeError(f"the clip took over {sg.TIMEOUT_S / 60:g} minutes and was stopped")
            time.sleep(0.5)
        time.sleep(0.2)
        ok = proc.returncode == 0 and os.path.exists(out_path) and os.path.getsize(out_path) > 0
        req["stats"].update({"seconds": round(time.time() - t0, 1), "peak_gb": round(peak, 1), "acceleration": req["acceleration"]})
        print(f"clip {w}x{h} {n} frames, {len(refs)} reference(s), {req['acceleration']}: {time.time() - t0:.0f} s, "
              f"peak {peak:.1f} GB, {'done' if ok else 'failed'}", file=sys.stderr, flush=True)
        if not ok:
            words = " | ".join(state["tail"][-3:])[-300:] or f"exit {proc.returncode}"
            if re.search(r"out of memory|insufficient memory|\[metal::malloc\]", words, re.I) or proc.returncode == -signal.SIGKILL:
                raise MemoryError("the Mac ran out of memory for this clip: " + words)
            raise RuntimeError(f"mere.run stopped: {words}")
        on_step(950, 1000)
        req["audio_track"] = sg.read_audio(out_path) if req["audio"] else None
        return sg.read_frames(out_path, w, h, n)
    finally:
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            proc.wait(timeout=30)
        shutil.rmtree(tmp, ignore_errors=True)
        vs._pipe = None


sg.render = render                 # singularity_server's _render (the soundtrack hand-off) calls it
vs.validate, vs.load_pipeline = validate, load_pipeline


def start(port=sg.PORT):
    return vs.start(port)


if __name__ == "__main__":
    print(f"{sg.ROUTE} on 127.0.0.1:{sg.PORT}: {sg.MODEL} (mere.run, {os.path.basename(sg.MODEL_DIR)}), "
          f"needs {sg.MIN_FREE_GB:g} GB free, {ACCELERATION} by default", file=sys.stderr, flush=True)
    start().serve_forever()
