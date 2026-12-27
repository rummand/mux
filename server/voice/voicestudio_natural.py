"""Elin's voice, round 3: natural, not read (owner, 2026-12-27: "The two first are a bit like reading from a book,
OmniVoice is not natural!"). Run by deploy/voicestudio.sh --natural; docs/voicestudio.md, "Elin's voice: natural, not
read". Speaker 188 (NST, CC0) stays the only real voice: her references give the timbre; prosody comes from spoken
lines, a livelier prompt from her own session, or a voice designed from words alone (Qwen3-TTS VoiceDesign, VoxCPM2
design) converted to her timbre with Seed-VC. No pitch or formant change on her voice; every take is AudioSeal-marked.

  python voicestudio_natural.py refs   WORK BENCH_JSON NAT_JSON         her references (bench's three + "lively")
  python voicestudio_natural.py plan   WORK NAT_JSON MODELS STAGE       STAGE a: direct takes and designed sources;
                                                                        vc: Seed-VC of the sources; c: VoxCPM2 with a
                                                                        converted chatty prompt in her timbre
  python voicestudio_natural.py vc     WORK PLAN_JSON SEEDVC_SRC        (Seed-VC's own venv) convert to her timbre
  python voicestudio_natural.py finish WORK BACKEND                     mark what isn't marked, check, print every take

The mlx/vs stages are voicestudio_bench.py's (BENCH_KEEP=1 keeps their takes for the next stage). env BENCH_ONLY (config
ids, comma-separated), BENCH_SEEDS (default 2701,42), BENCH_PARAMS ({config: {param: value}}).
"""
import glob
import json
import os
import subprocess
import sys
import time

import numpy as np
import soundfile as sf

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import voicestudio_bench as B  # noqa: E402


# -- references -------------------------------------------------------------------------------------------------------

def _lufs(path):
    e = subprocess.run(["ffmpeg", "-hide_banner", "-i", path, "-af", "loudnorm=print_format=json", "-f", "null", "-"],
                       capture_output=True, text=True).stderr
    return float(json.loads(e[e.rindex("{"):])["input_i"])


def refs(work, bench_json, nat_json):
    import librosa
    spec = json.load(open(bench_json, encoding="utf-8"))["refs"]
    nat = json.load(open(nat_json, encoding="utf-8"))
    pool = dict(nat["lively_pool"])
    want = {p[0] for r in spec.values() for p in r["parts"]} | set(pool)
    tmp = B.fetch(work, want)
    out = {}
    for name, r in spec.items():
        out[name] = {"wav": B.build(work, tmp, name, r), "text": r["text"]}
    # lively: the pool's sentences by how much her pitch moves (semitone spread of the voiced frames), exclamations
    # first among equals; the top ones up to ~14 s, each cut and levelled as build188 did the others
    scored = []
    for f, text in pool.items():
        a, sr = sf.read(os.path.join(tmp, f), dtype="float32")
        a = a - a.mean()
        y, (i0, i1) = librosa.effects.trim(a, top_db=35, frame_length=1024, hop_length=256)
        f0, vf, _ = librosa.pyin(y, fmin=70, fmax=500, sr=sr, frame_length=1024, hop_length=160)
        v = f0[vf & ~np.isnan(f0)]
        st = 12 * np.log2(v / np.median(v)) if len(v) else np.zeros(1)
        spread = float(np.percentile(st, 95) - np.percentile(st, 5))
        score = float(np.std(st)) + (0.5 if text.rstrip().endswith("!") else 0)
        fr = librosa.util.frame(y, frame_length=480, hop_length=160)
        e = np.sqrt((fr ** 2).mean(0))
        act = float(np.sqrt(np.mean(e[e > np.percentile(e, 50)] ** 2)))
        scored.append((score, f, text, int(i0), int(i1), 0.1 / act, len(y) / sr, spread))
    scored.sort(reverse=True)
    for s in scored:
        print(f"  lively? {s[1][-14:-6]} score {s[0]:.2f} spread {s[7]:.1f} st {s[6]:.1f} s")
    pick, t = [], 0.15
    for s in scored:
        if t + s[6] > 15 or len(pick) >= 4:
            continue
        pick.append(s)
        t += s[6] + 0.3
    r = {"gain_db": 0.0, "parts": [[s[1], s[3], s[4], s[5]] for s in pick]}
    w = B.build(work, tmp, "lively-raw", r)
    a, sr = sf.read(w, dtype="float32")
    g = min(-20 - _lufs(w), 20 * np.log10(0.89 / np.abs(a).max()))
    r["gain_db"] = float(g)
    os.remove(w)
    out["lively"] = {"wav": B.build(work, tmp, "lively", r), "text": " ".join(s[2] for s in pick)}
    print("LIVELY_SPEC " + json.dumps({"text": out["lively"]["text"], **r}, ensure_ascii=False))
    for base in want:
        os.remove(os.path.join(tmp, base))
    os.rmdir(tmp)
    json.dump(out, open(os.path.join(work, "refs.json"), "w", encoding="utf-8"), ensure_ascii=False)


# -- plans --------------------------------------------------------------------------------------------------------------
VOX, QD = "VoxCPM2-bf16", "Qwen3-TTS-12Hz-1.7B-VoiceDesign-bf16"


def configs(nat):
    d = nat["design"]
    return {
        # her voice directly, conversational lines
        "nat-vox-comb-long": ("mlx", "voxcpm2", VOX, "combined", "long", {"prompt_ref": "short"}),
        "nat-vox-comb-lively": ("mlx", "voxcpm2", VOX, "combined", "long", {"prompt_ref": "lively"}),
        "nat-vox-comb-lively-cfg15": ("mlx", "voxcpm2", VOX, "combined", "long", {"prompt_ref": "lively", "cfg_value": 1.5}),
        "nat-vox-ref-long-instr": ("mlx", "voxcpm2", VOX, "ref", "long", {"instruct": d["voxcpm_clone"]}),
        "nat-cosy-instr-mid": ("vs", "cosyvoice", None, "zs", "mid",
                               {"instruct": "Speak in a relaxed, chatty and smiling way, like talking to a friend."}),
        "nat-idx-emo-short": ("vs", "indextts2", None, "zs", "short",
                              {"emo_text": "happy, relaxed and chatty, smiling while talking to a friend", "emo_alpha": 0.6}),
        # designed voices (no one's clip) whose prosody is converted to her timbre afterwards
        "src-qwen": ("mlx", "qwen3-design", QD, "design", None, {"instruct": d["qwen"], "temperature": 0.9}),
        "src-vox": ("mlx", "voxcpm2", VOX, "design", None, {"instruct": d["voxcpm"]}),
    }


def plan(work, nat_json, models, stage):
    nat = json.load(open(nat_json, encoding="utf-8"))
    seeds = [int(x) for x in (os.environ.get("BENCH_SEEDS") or "2701,42").split(",")]
    only = [x for x in os.environ.get("BENCH_ONLY", "").split(",") if x]
    extra = json.loads(os.environ.get("BENCH_PARAMS") or "{}")
    R = json.load(open(os.path.join(work, "refs.json"), encoding="utf-8"))
    lines = dict(nat["lines"], n0=nat["prompt_line"])
    out = {"mlx": [], "vs": [], "vc": []}
    if stage == "a":
        for cid, (runner, eng, folder, mode, ref, params) in configs(nat).items():
            # sources come along whenever the conversion or the hybrid is asked for
            if only and cid not in only and not (cid.startswith("src-") and any(o.startswith(("vc", "hyb")) for o in only)):
                continue
            params = {**params, **extra.get(cid, {})}
            for line in (["n0", "n1", "n2"] if cid.startswith("src-") else ["n1", "n2"]):
                for seed in seeds:
                    out[runner].append({"id": f"{cid}-{line}-s{seed}", "config": cid, "engine": eng, "mode": mode,
                                        "ref": ref, "seed": seed, "line": line, "params": params,
                                        "source": cid.startswith("src-"),
                                        "model": os.path.join(models, folder) if folder else None})
    elif stage == "vc":
        # Seed-VC v1: the 22 kHz speech model (no F0 input), and the 44 kHz model fed the source's own pitch contour,
        # moved to her median (the designed voice is moved; her voice is never shifted). Target: her mid reference.
        for src in sorted(glob.glob(os.path.join(work, "src-*.wav"))):
            sid = os.path.basename(src)[4:-4]  # qwen-n1-s2701
            for vid, f0 in (("vc22", False), ("vc44", True)):
                out["vc"].append({"id": f"{vid}-{sid}", "source": src, "target": R["mid"]["wav"], "f0": f0,
                                  "steps": 30, "cfg": 0.7, **extra.get(vid, {})})
    elif stage == "c":
        # VoxCPM2 combined: her long reference for the timbre, and the converted chatty prompt (her timbre, the
        # designed voice's English prosody) to continue from
        for p in sorted(glob.glob(os.path.join(work, f"vc*-n0-s{seeds[0]}.wav"))):
            pid = os.path.basename(p)[:-4]  # vc44-qwen-n0-s2701
            R[f"p-{pid}"] = {"wav": p, "text": nat["prompt_line"]}
            cid = "hyb-" + pid.replace("-n0", "")
            if only and cid not in only and "hyb" not in only:
                continue
            for line in ("n1", "n2"):
                for seed in seeds[:1]:
                    out["mlx"].append({"id": f"{cid}-{line}-s{seed}", "config": cid, "engine": "voxcpm2",
                                       "mode": "combined", "ref": "long", "seed": seed, "line": line,
                                       "params": {"prompt_ref": f"p-{pid}", **extra.get(cid, {})},
                                       "model": os.path.join(models, VOX)})
    for runner, takes in out.items():
        json.dump({"refs": R, "lines": lines, "takes": takes},
                  open(os.path.join(work, f"plan-{runner}.json"), "w", encoding="utf-8"), ensure_ascii=False)
        print(f"  plan-{runner} ({stage}): {len(takes)} takes")


# -- Seed-VC (Plachtaa/seed-vc, GPL-3.0), in its own venv ------------------------------------------------------------------

def vc(work, plan_path, seedvc_src):
    sys.path.insert(0, seedvc_src)
    os.chdir(seedvc_src)  # its hf_utils caches into ./checkpoints (a link to the drive)
    import torch
    from seed_vc_wrapper import SeedVCWrapper
    takes = json.load(open(plan_path, encoding="utf-8"))["takes"]
    if not takes:
        return
    t0 = time.time()
    w = SeedVCWrapper()
    print(f"  Seed-VC loaded in {time.time() - t0:.0f} s on {w.device}", flush=True)
    for t in takes:
        try:
            t1 = time.time()
            g = w.convert_voice(t["source"], t["target"], diffusion_steps=t["steps"], length_adjust=1.0,
                                inference_cfg_rate=t["cfg"], f0_condition=t["f0"], auto_f0_adjust=t["f0"],
                                pitch_shift=0, stream_output=False)
            a = None
            try:
                while True:
                    next(g)
            except StopIteration as e:
                a = e.value
            if a is None or not len(a):
                raise RuntimeError("no audio")
            sr = 44100 if t["f0"] else 22050
            out = os.path.join(work, f"{t['id']}.wav")
            a = np.asarray(a, dtype=np.float32).reshape(-1)
            sf.write(out, np.clip(a, -1, 1), sr, subtype="PCM_16")
            print("RESULT " + json.dumps({"id": t["id"], "wall_s": round(time.time() - t1, 1),
                                          "raw_peak": round(float(np.abs(a).max()), 3), **B.basic(out)}), flush=True)
        except Exception as e:  # noqa: BLE001 - reported, the next take runs
            print("RESULT " + json.dumps({"id": t["id"], "error": f"{type(e).__name__}: {str(e)[:400]}"}), flush=True)
        if torch.backends.mps.is_available():
            torch.mps.empty_cache()


# -- finish: every take marked, checked, printed ----------------------------------------------------------------------------

def finish(work, backend_dir):
    if backend_dir not in sys.path:
        sys.path.insert(0, backend_dir)
    import torch
    from services.watermark import detect_watermark, embed_watermark
    for path in sorted(glob.glob(os.path.join(work, "*.wav"))):
        tid = os.path.basename(path)[:-4]
        if tid.startswith("ref-"):
            continue
        a, sr = sf.read(path, dtype="float32")
        d = detect_watermark(torch.from_numpy(a).unsqueeze(0), sr)
        added = False
        if not d.get("is_watermarked"):
            m = embed_watermark(torch.from_numpy(a).unsqueeze(0), sr, force=True)
            sf.write(path, m.squeeze(0).numpy(), sr, subtype="PCM_16")
            d = detect_watermark(torch.from_numpy(sf.read(path, dtype="float32")[0]).unsqueeze(0), sr)
            added = True
        os.environ.pop("BENCH_KEEP", None)
        B.say({"id": tid, "final": True, **B.basic(path), "watermark_added": added,
               "watermark": {k: d.get(k) for k in ("is_watermarked", "confidence")}}, path)


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "refs":
        refs(*sys.argv[2:5])
    elif cmd == "plan":
        plan(*sys.argv[2:6])
    elif cmd == "vc":
        vc(*sys.argv[2:5])
    elif cmd == "finish":
        finish(*sys.argv[2:4])
    else:
        sys.exit("refs | plan | vc | finish")
