"""Elin's voice, round 2: the owner's pick (NST Swedish speaker 188) cloned by every cross-lingual engine VoiceStudio
offers on this Mac, unchanged (no pitch or formant change). Run by deploy/voicestudio.sh --bench; docs/voicestudio.md,
"Elin's voice: NST speaker 188, every engine".

  python voicestudio_bench.py refs  WORK DATA_JSON          fetch her sentences, build the references
  python voicestudio_bench.py plan  WORK DATA_JSON MODELS   write plan-mlx.json and plan-vs.json (env BENCH_ONLY:
                                                            config ids to keep, comma-separated; BENCH_SEEDS)
  python voicestudio_bench.py mlx   WORK PLAN_JSON BACKEND  engines inside VoiceStudio's mlx-audio (in-process)
  python voicestudio_bench.py vs    WORK PLAN_JSON BASE_URL engines VoiceStudio runs as sidecars, through /generate

refs: streams the NST Swedish ASR tarball (Språkbanken, National Library of Norway, CC0) from nb.no and keeps only the
named files of one session (speaker 188's read sentences), then stops reading. DATA_JSON (elin-sv188.json) says, per reference, each
file's cut (start/end sample), its gain, and the whole clip's gain: the references are built here exactly as they were
built off the Mac (so the clip the engines hear is the one that was checked), written as ref-<name>.wav (16 kHz) and
their md5 printed. No metadata of the speaker is fetched or kept; the extracted files are deleted at once.

mlx / vs: PLAN_JSON = {"refs": {"short": {"wav":…, "text":…}, …}, "lines": {"l1": "…", …}, "takes": [{"id", "engine",
"model", "mode", "ref", "seed", "line", "params"}…]}. Every take is watermarked with VoiceStudio's own AudioSeal embed
(the in-process takes here; /generate marks its own) and checked with its detector, then printed: one `RESULT {...}` line per take, then the take as FLAC base64 between `B64 <id>` and `END <id>`
(and its file deleted). Never the reference audio or its transcript.
"""
import hashlib
import io
import json
import os
import sys
import tarfile
import time
import urllib.error
import urllib.request
import uuid

import numpy as np
import soundfile as sf

NST_TAR = "https://www.nb.no/sbfil/talegjenkjenning/16kHz_2020/se_2020/lydfiler_16_1.tar.gz"


def say(obj, wav=None):
    """One RESULT line; with wav, the take follows at once as FLAC base64 (a cancelled job keeps what it made).
    With env BENCH_KEEP=1 the take stays on disk and is not printed (a later stage uses it: voicestudio_natural.py)."""
    print("RESULT " + json.dumps(obj, default=float), flush=True)
    if wav and os.path.exists(wav) and not os.environ.get("BENCH_KEEP"):
        import base64
        a, sr = sf.read(wav, dtype="int16")
        buf = io.BytesIO()
        sf.write(buf, a, sr, format="FLAC")
        b = base64.b64encode(buf.getvalue()).decode()
        tid = os.path.basename(wav)[:-4]
        print(f"B64 {tid}\n" + "\n".join(b[i:i + 76] for i in range(0, len(b), 76)) + f"\nEND {tid}", flush=True)
        os.remove(wav)


# -- references --------------------------------------------------------------------------------------------------------

def fetch(work, want):
    """Stream the NST tarball and keep only the named files of one session (deleted by the caller); returns the folder."""
    session = {w.rsplit("_", 1)[0] for w in want}
    assert len(session) == 1, "one session only"
    session = session.pop()
    tmp = os.path.join(work, "nst")
    os.makedirs(tmp, exist_ok=True)
    t0, got, read = time.time(), set(), 0
    req = urllib.request.Request(NST_TAR, headers={"user-agent": "mux-voicestudio"})
    with urllib.request.urlopen(req, timeout=120) as r, tarfile.open(fileobj=r, mode="r|gz") as t:
        seen = False
        for m in t:
            base = os.path.basename(m.name)
            if session in m.name:
                seen = True
                if m.isfile() and base in want:
                    open(os.path.join(tmp, base), "wb").write(t.extractfile(m).read())
                    got.add(base)
            elif seen or got == want:
                break
            read += 1
    print(f"  NST: {len(got)}/{len(want)} files of one session, {read} archive entries passed, {time.time() - t0:.0f} s")
    if got != want:
        sys.exit("✗ not all files found")
    return tmp


def build(work, tmp, name, r):
    """One reference from its cuts and gains (r = {"parts": [[file, i0, i1, gain]…], "gain_db"}): ref-<name>.wav."""
    pieces, sr0 = [], None
    for base, i0, i1, gain in r["parts"]:
        a, sr = sf.read(os.path.join(tmp, base), dtype="float32")
        sr0 = sr0 or sr
        a = a - a.mean()
        a = a[i0:i1].copy()
        f = int(sr * .01)
        a[:f] *= np.linspace(0, 1, f)
        a[-f:] *= np.linspace(1, 0, f)
        pieces += [a * np.float32(gain), np.zeros(int(sr * .3), np.float32)]
    full = np.concatenate([np.zeros(int(sr0 * .15), np.float32)] + pieces)
    full = full * np.float32(10 ** (r["gain_db"] / 20))
    out = os.path.join(work, f"ref-{name}.wav")
    sf.write(out, full, sr0, subtype="PCM_16")
    md5 = hashlib.md5(open(out, "rb").read()).hexdigest()
    print(f"  ref-{name}.wav: {len(full) / sr0:.1f} s, {sr0} Hz, peak {np.abs(full).max():.2f}, md5 {md5}")
    return out


def refs(work, data_path):
    spec = json.load(open(data_path, encoding="utf-8"))["refs"]
    want = {p[0] for r in spec.values() for p in r["parts"]}
    tmp = fetch(work, want)
    for name, r in spec.items():
        build(work, tmp, name, r)
    for base in want:
        os.remove(os.path.join(tmp, base))
    os.rmdir(tmp)


# -- the plan ---------------------------------------------------------------------------------------------------------
# id: (runner, engine, model folder under MODELS or None, mode, ref, params). Cross-lingual cloning only; the English
# line is said in her voice as the engine hears it, nothing changed afterwards.
CONFIGS = {
    "qwen-icl-short": ("mlx", "qwen3-base", "Qwen3-TTS-12Hz-1.7B-Base-bf16", "icl", "short", {}),
    "qwen-icl-long": ("mlx", "qwen3-base", "Qwen3-TTS-12Hz-1.7B-Base-bf16", "icl", "long", {}),
    "qwen-xvec-short": ("mlx", "qwen3-base", "Qwen3-TTS-12Hz-1.7B-Base-bf16", "xvec", "short", {}),
    "qwen-xvec-long": ("mlx", "qwen3-base", "Qwen3-TTS-12Hz-1.7B-Base-bf16", "xvec", "long", {}),
    "voxcpm-ref-short": ("mlx", "voxcpm2", "VoxCPM2-bf16", "ref", "short", {}),
    "voxcpm-comb-short": ("mlx", "voxcpm2", "VoxCPM2-bf16", "combined", "short", {}),
    "voxcpm-ref-long": ("mlx", "voxcpm2", "VoxCPM2-bf16", "ref", "long", {}),
    "omni-short": ("mlx", "omnivoice", "OmniVoice-bf16", "icl", "short", {"ref_max_s": 15.0}),
    "omni-mid": ("mlx", "omnivoice", "OmniVoice-bf16", "icl", "mid", {"ref_max_s": 26.0}),
    "qwen-icl-mid": ("mlx", "qwen3-base", "Qwen3-TTS-12Hz-1.7B-Base-bf16", "icl", "mid", {}),
    "voxcpm-ref-mid": ("mlx", "voxcpm2", "VoxCPM2-bf16", "ref", "mid", {}),
    "voxcpm-comb-long": ("mlx", "voxcpm2", "VoxCPM2-bf16", "combined", "long", {"prompt_ref": "short"}),
    "voxcpm-comb-mid": ("mlx", "voxcpm2", "VoxCPM2-bf16", "combined", "mid", {"prompt_ref": "short"}),
    "cbx-short": ("mlx", "chatterbox-mtl", "chatterbox-multilingual-v3", "ref", "short",
                  {"exaggeration": 0.5, "cfg_weight": 0.5}),
    "cbx-short-cfg3": ("mlx", "chatterbox-mtl", "chatterbox-multilingual-v3", "ref", "short",
                       {"exaggeration": 0.5, "cfg_weight": 0.3}),
    "cosy-zs-short": ("vs", "cosyvoice", None, "zs", "short", {}),
    "cosy-zs-long": ("vs", "cosyvoice", None, "zs", "long", {}),
    "cosy-zs-mid": ("vs", "cosyvoice", None, "zs", "mid", {}),
    "cosy-cross-short": ("vs", "cosyvoice", None, "cross", "short", {}),
    "idx-short": ("vs", "indextts2", None, "zs", "short", {}),
}


def plan(work, data_path, models):
    data = json.load(open(data_path, encoding="utf-8"))
    seeds = [int(x) for x in (os.environ.get("BENCH_SEEDS") or "2701,11,42").split(",")]
    # BENCH_ONLY: "id" or "id:7/99" (that config with its own seeds)
    only = {}
    for c in (x for x in os.environ.get("BENCH_ONLY", "").split(",") if x):
        cid, _, ss = c.partition(":")
        only[cid] = [int(x) for x in ss.split("/")] if ss else seeds
    extra = json.loads(os.environ.get("BENCH_PARAMS") or "{}")  # {config id: {param: value}} for a pace re-run
    refs_ = {n: {"wav": os.path.join(work, f"ref-{n}.wav"), "text": r["text"]} for n, r in data["refs"].items()}
    out = {"mlx": [], "vs": []}
    for cid, (runner, eng, folder, mode, ref, params) in CONFIGS.items():
        if only and cid not in only:
            continue
        cs = only.get(cid, seeds)
        params = {**params, **extra.get(cid, {})}
        tag = cid + "".join(f"-{k}{v}" for k, v in extra.get(cid, {}).items())
        for line in data["lines"]:
            for seed in (cs if line == "l1" else cs[:1]):
                out[runner].append({"id": f"{tag}-{line}-s{seed}", "config": cid, "engine": eng, "mode": mode,
                                    "ref": ref, "seed": seed, "line": line, "params": params,
                                    "model": os.path.join(models, folder) if folder else None})
    for runner, takes in out.items():
        json.dump({"refs": refs_, "lines": data["lines"], "takes": takes},
                  open(os.path.join(work, f"plan-{runner}.json"), "w", encoding="utf-8"))
        print(f"  plan-{runner}: {len(takes)} takes")


# -- shared ------------------------------------------------------------------------------------------------------------

def watermark(path, backend_dir, mark=True):
    """VoiceStudio's own AudioSeal: embed (in-process takes) and detect."""
    if backend_dir not in sys.path:
        sys.path.insert(0, backend_dir)
    import torch
    from services.watermark import detect_watermark, embed_watermark
    a, sr = sf.read(path, dtype="float32")
    w = torch.from_numpy(a).unsqueeze(0)
    if mark:
        m = embed_watermark(w, sr)
        if m is not w:
            a = m.squeeze(0).numpy()
            sf.write(path, a, sr, subtype="PCM_16")
            w = torch.from_numpy(sf.read(path, dtype="float32")[0]).unsqueeze(0)
    d = detect_watermark(w, sr)
    return {k: d.get(k) for k in ("is_watermarked", "confidence")}


def basic(path):
    a, sr = sf.read(path, dtype="float32")
    return {"sr": sr, "seconds": round(len(a) / sr, 2), "peak": round(float(np.abs(a).max()), 3),
            "clipped": float((np.abs(a) >= 0.999).mean())}


# -- mlx-audio engines (in VoiceStudio's venv) --------------------------------------------------------------------------

def mlx(work, plan_path, backend_dir):
    import mlx.core as mx
    from mlx_audio.tts.utils import load_model
    plan = json.load(open(plan_path, encoding="utf-8"))
    R, L = plan["refs"], plan["lines"]
    by_model = {}
    for t in plan["takes"]:
        by_model.setdefault(t["model"], []).append(t)
    for model_dir, takes in by_model.items():
        t0 = time.time()
        try:
            model = load_model(model_dir)
        except Exception as e:  # noqa: BLE001 - reported, the next engine runs
            for t in takes:
                say({"id": t["id"], "error": f"load: {type(e).__name__}: {str(e)[:300]}"})
            continue
        sr = int(getattr(model, "sample_rate", 24000))
        print(f"  loaded {os.path.basename(model_dir)} in {time.time() - t0:.0f} s, {sr} Hz", flush=True)
        for t in takes:
            ref = R[t["ref"]] if t.get("ref") else None
            p = dict(t.get("params") or {})
            kw = {"text": L[t["line"]]}
            eng, mode = t["engine"], t["mode"]
            try:
                if eng == "qwen3-base":
                    import librosa
                    a, _ = librosa.load(ref["wav"], sr=24000, mono=True)
                    kw.update(ref_audio=mx.array(a), lang_code="english")
                    if mode == "icl":
                        kw["ref_text"] = ref["text"]
                elif eng == "qwen3-design":  # a designed voice from words alone (no one's clip)
                    kw.update(instruct=p.pop("instruct"), lang_code="english")
                elif eng == "voxcpm2" and mode == "design":  # likewise, VoxCPM2's voice design
                    kw["instruct"] = p.pop("instruct")
                elif eng == "voxcpm2":
                    kw["ref_audio"] = ref["wav"]
                    if mode == "combined":  # the clip as reference, and a prompt clip (+ its words) to continue from
                        pr = R[p.pop("prompt_ref", t["ref"])]
                        kw.update(prompt_audio=pr["wav"], prompt_text=pr["text"])
                elif eng == "omnivoice":
                    kw.update(ref_audio=ref["wav"], ref_text=ref["text"], language="en",
                              ref_audio_max_duration_s=p.pop("ref_max_s", 15.0))
                elif eng == "chatterbox-mtl":
                    import librosa
                    a, _ = librosa.load(ref["wav"], sr=24000, mono=True)
                    kw.update(audio_prompt=mx.array(a), audio_prompt_sr=24000, lang_code="en", verbose=False)
                kw.update(p)
                mx.random.seed(int(t["seed"]))
                np.random.seed(int(t["seed"]))
                t1 = time.time()
                pieces, rate = [], sr
                for res in model.generate(**kw):
                    pieces.append(np.asarray(res.audio, dtype=np.float32).reshape(-1))
                    rate = int(getattr(res, "sample_rate", sr) or sr)
                a = np.concatenate(pieces) if pieces else np.zeros(0, np.float32)
                if not len(a):
                    raise RuntimeError("no audio")
                out = os.path.join(work, f"{t['id']}.wav")
                sf.write(out, np.clip(a, -1, 1), rate, subtype="PCM_16")
                r = {"id": t["id"], "wall_s": round(time.time() - t1, 1), "raw_peak": round(float(np.abs(a).max()), 3)}
                r.update(basic(out))
                # a designed source voice is converted later and marked after that; every other take is marked now
                r["watermark"] = watermark(out, backend_dir, mark=not t.get("source"))
                say(r, out)
            except Exception as e:  # noqa: BLE001
                say({"id": t["id"], "error": f"{type(e).__name__}: {str(e)[:400]}"})
            mx.clear_cache()
        del model
        mx.clear_cache()


# -- engines VoiceStudio runs as sidecars, through its own /generate ------------------------------------------------------

def form(fields, files):
    b = uuid.uuid4().hex
    parts = [f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode() for k, v in fields.items()]
    for k, (fname, data) in files.items():
        parts.append(f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"; filename=\"{fname}\"\r\n"
                     f"Content-Type: audio/wav\r\n\r\n".encode() + data + b"\r\n")
    return b"".join(parts) + f"--{b}--\r\n".encode(), f"multipart/form-data; boundary={b}"


def post(url, fields, files, timeout=3600):
    body, ctype = form(fields, files)
    req = urllib.request.Request(url, data=body, headers={"content-type": ctype}, method="POST")
    t = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read(), time.time() - t, r.status
    except urllib.error.HTTPError as e:
        return e.read(), time.time() - t, e.code


def vs(work, plan_path, base, backend_dir):
    plan = json.load(open(plan_path, encoding="utf-8"))
    R, L = plan["refs"], plan["lines"]
    for t in plan["takes"]:
        ref = R[t["ref"]]
        fields = {"text": L[t["line"]], "language": "en", "seed": str(t["seed"]), "effect_preset": "raw",
                  "wav_bits": "16", "max_chunk_chars": "0", "denoise": "false", "engine": t["engine"],
                  "postprocess_output": "false"}
        if t["mode"] != "cross":
            fields["ref_text"] = ref["text"]
        fields.update({k: str(v) for k, v in (t.get("params") or {}).items()})
        wav, secs, code = post(base + "/generate", fields, {"ref_audio": ("ref.wav", open(ref["wav"], "rb").read())})
        if code != 200:
            say({"id": t["id"], "http": code, "error": wav[:400].decode("utf-8", "replace")})
            continue
        out = os.path.join(work, f"{t['id']}.wav")
        a, sr = sf.read(io.BytesIO(wav), dtype="float32")
        sf.write(out, a, sr, subtype="PCM_16")
        r = {"id": t["id"], "wall_s": round(secs, 1)}
        r.update(basic(out))
        r["watermark"] = watermark(out, backend_dir, mark=False)
        if not r["watermark"].get("is_watermarked"):
            r["watermark_added"] = watermark(out, backend_dir, mark=True)
        say(r, out)


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "refs":
        refs(sys.argv[2], sys.argv[3])
    elif cmd == "plan":
        plan(sys.argv[2], sys.argv[3], sys.argv[4])
    elif cmd == "mlx":
        mlx(sys.argv[2], sys.argv[3], sys.argv[4])
    elif cmd == "vs":
        vs(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5])
    else:
        sys.exit("refs | plan | mlx | vs")
