"""The lip-sync test's steps (deploy/lipsync.sh runs them on the Mac; docs/lipsync.md).

    lipsync_test.py tracks --engine a2f|visemes|lam --audio A --out DIR [engine paths]
        one engine: audio → DIR/<engine>.json (52 ARKit weights at 30 fps) and a `TRACKS` line (time, lag, correlation)
    lipsync_test.py take --weights W.json --audio A --out take.json [--seconds S] [--body-shape-env NAME]
                         [--motion ID --start S] [--framing head-and-shoulders] [--size 768x1344]
        the weights + blinks (when the engine has none), head and gaze → a POST /v1/scenes/performances body
    lipsync_test.py sheet --out sheet.jpg --row LABEL=VIDEO[=MEASURE.json] …
        a contact sheet: a row of frames per video, with its mouth-vs-voice plot when a measurement is given
"""
import argparse, json, os, sys, time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import face_tracks_lib as F

BLINKS_OWN = {"a2f", "lam"}  # engines whose output already blinks


def cmd_tracks(a):
    audio = F.read_audio(a.audio)
    t0 = time.time()
    extra = {}
    if a.engine == "a2f":
        import a2f_onnx
        W, names, st = a2f_onnx.run(a.a2f, audio, identity=a.identity, seed=a.seed)
        W = F.by_name(names, W)
    elif a.engine == "visemes":
        import visemes
        W, segs = visemes.run(a.w2v, audio, device=a.device, lead=a.lead)
        st = {"phonemes": len(segs)}
        extra["phonemes"] = [[round(s, 3), round(e, 3), p] for s, e, p in segs]
    elif a.engine == "lam":
        import lam_a2e
        W, names, st = lam_a2e.run(a.lam_repo, a.lam_weight, audio, device=a.device)
        W = F.by_name(names, W)
    else:
        raise SystemExit(f"unknown engine {a.engine}")
    wall = time.time() - t0
    env = F.speech_envelope(audio, 16000)
    lag_ms, corr = F.lag(env, F.mouth_open(W))
    st.update({"wall_s": round(wall, 2), "lag_ms": lag_ms, "corr": corr, "audio_s": round(len(audio) / 16000, 2),
               "rt_factor": round(wall / (len(audio) / 16000), 2)})
    os.makedirs(a.out, exist_ok=True)
    F.save_weights(os.path.join(a.out, f"{a.engine}.json"), W, engine=a.engine, extra={"stats": st, **extra})
    top = sorted(((float(W[:, i].max()), n) for i, n in enumerate(F.ARKIT)), reverse=True)[:6]
    print(f"TRACKS {a.engine}: {json.dumps(st)}")
    print(f"  strongest: " + ", ".join(f"{n} {v:.2f}" for v, n in top))


def cmd_take(a):
    W, meta = F.load_weights(a.weights)
    audio = F.read_audio(a.audio)
    seconds = a.seconds or min(10.0, round(len(audio) / 16000 + 0.15, 2))
    env = F.speech_envelope(audio, 16000)
    w, head, gaze = F.finish(W, env, add_blinks=meta.get("engine") not in BLINKS_OWN, seed=a.seed)
    # ARKit's mouthClose closes the lips over an open jaw; above jawOpen it pushes them through each other
    w[:, F.IDX["mouthClose"]] = np.minimum(w[:, F.IDX["mouthClose"]], w[:, F.IDX["jawOpen"]])
    n = int(round(seconds * F.FPS)) + 1
    if len(w) < n:  # hold the last pose (closed mouth) to the end of the take
        pad = n - len(w)
        w = np.vstack([w, np.repeat(w[-1:] * 0, pad, 0)])
        head = np.vstack([head, np.repeat(head[-1:], pad, 0)])
        gaze = np.vstack([gaze, np.repeat(gaze[-1:], pad, 0)])
    take = {"fps": F.FPS, "seconds": seconds, "tracks": F.to_take(w, head, gaze, seconds)}
    if a.motion:
        take["body"] = {"motion": a.motion, "on_spot": True, **({"start": a.start} if a.start is not None else {})}
        if a.body_shape_env and os.environ.get(a.body_shape_env):
            take["body_shape"] = json.loads(os.environ[a.body_shape_env])
    body = {"take": take, "size": a.size, "framing": a.framing, "quality": a.quality}
    json.dump(body, open(a.out, "w"))
    keys = sum(len(v) for v in take["tracks"].values())
    print(f"TAKE {os.path.basename(a.out)}: {seconds} s at {F.FPS} fps, {len(take['tracks'])} tracks, {keys} keys"
          f"{', body ' + a.motion if a.motion else ''}{', shaped' if 'body_shape' in take else ''}")


def cmd_sheet(a):
    import subprocess, tempfile
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from PIL import Image, ImageDraw
    rows = []
    for spec in a.row:
        parts = spec.split("=")
        label, video = parts[0], parts[1]
        meas = json.load(open(parts[2])) if len(parts) > 2 and os.path.exists(parts[2]) else None
        if meas and meas.get("lag_ms") is None:
            meas = None
        d = tempfile.mkdtemp()
        dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", video],
                                   capture_output=True, text=True).stdout.strip() or 5)
        frames = []
        for i in range(a.n):
            t = (i + 0.5) * dur / a.n
            p = os.path.join(d, f"{i}.png")
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.3f}", "-i", video, "-frames:v", "1",
                            "-vf", f"scale=-2:{a.h}", p], check=True)
            frames.append(Image.open(p).convert("RGB"))
        wsum = sum(f.width for f in frames)
        row = Image.new("RGB", (wsum, a.h + 34), (18, 18, 22))
        x = 0
        for f in frames:
            row.paste(f, (x, 34))
            x += f.width
        dr = ImageDraw.Draw(row)
        txt = label + (f"   mouth vs voice: lag {meas['lag_ms']} ms, r = {meas['corr']}" if meas else "")
        dr.text((10, 10), txt, fill=(235, 235, 240))
        if meas:
            fig, ax = plt.subplots(figsize=(wsum / 100, 1.6), dpi=100)
            t = np.arange(len(meas["mouth"])) / meas["fps"]
            m = np.asarray(meas["mouth"])
            m = (m - m.min()) / (m.max() - m.min() + 1e-9)
            ax.plot(np.arange(len(meas["env"])) / meas["fps"], meas["env"], color="#8a8a9a", lw=1, label="voice 300–4000 Hz")
            ax.plot(t, m, color="#a993ff", lw=1.6, label="mouth opening")
            ax.set_xlim(0, max(t[-1], 0.1)); ax.set_yticks([]); ax.legend(loc="upper right", fontsize=7, frameon=False)
            ax.set_facecolor("#121216"); fig.patch.set_facecolor("#121216"); ax.tick_params(colors="#bbbbc8", labelsize=7)
            for s in ax.spines.values():
                s.set_color("#2a2a35")
            fig.tight_layout(pad=0.3)
            p = os.path.join(d, "plot.png")
            fig.savefig(p); plt.close(fig)
            pl = Image.open(p).convert("RGB").resize((wsum, 160))
            r2 = Image.new("RGB", (wsum, row.height + 160), (18, 18, 22))
            r2.paste(row, (0, 0)); r2.paste(pl, (0, row.height))
            row = r2
        rows.append(row)
    W = max(r.width for r in rows)
    sheet = Image.new("RGB", (W, sum(r.height for r in rows) + 8 * len(rows)), (10, 10, 12))
    y = 0
    for r in rows:
        sheet.paste(r, (0, y)); y += r.height + 8
    sheet.save(a.out, quality=88)
    print(f"SHEET {a.out}: {len(rows)} rows, {sheet.width}x{sheet.height}")


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    t = sp.add_parser("tracks")
    t.add_argument("--engine", required=True)
    t.add_argument("--audio", required=True)
    t.add_argument("--out", required=True)
    t.add_argument("--a2f")
    t.add_argument("--identity", default="Claire")
    t.add_argument("--w2v")
    t.add_argument("--lam-repo")
    t.add_argument("--lam-weight")
    t.add_argument("--device", default="mps")
    t.add_argument("--lead", type=float, default=0.04)
    t.add_argument("--seed", type=int, default=0)
    k = sp.add_parser("take")
    k.add_argument("--weights", required=True)
    k.add_argument("--audio", required=True)
    k.add_argument("--out", required=True)
    k.add_argument("--seconds", type=float)
    k.add_argument("--motion")
    k.add_argument("--start", type=float)
    k.add_argument("--body-shape-env")
    k.add_argument("--framing", default="head-and-shoulders")
    k.add_argument("--size", default="768x1344")
    k.add_argument("--quality", default="final")
    k.add_argument("--seed", type=int, default=7)
    s = sp.add_parser("sheet")
    s.add_argument("--out", required=True)
    s.add_argument("--row", action="append", required=True)
    s.add_argument("--n", type=int, default=6)
    s.add_argument("--h", type=int, default=300)
    a = ap.parse_args()
    {"tracks": cmd_tracks, "take": cmd_take, "sheet": cmd_sheet}[a.cmd](a)


if __name__ == "__main__":
    main()
