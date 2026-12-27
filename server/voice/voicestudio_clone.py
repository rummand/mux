"""Elin's cloned candidates through a local VoiceStudio backend (deploy/voicestudio.sh --clone).

Qwen3-TTS 1.7B Base (mlx-audio inside VoiceStudio) clones each reference (anonymous speakers from open speech corpora
recorded for speech technology, CC0; see docs/voicestudio.md) and speaks Elin's English line with it, so the English
carries the speaker's Swedish or Norwegian accent. Then a small change makes it a new voice, not a copy: pitch by a
few semitones and the formants (timbre) by a few per cent, with ffmpeg's rubberband (pitch, formants kept) after an
asetrate/atempo pair (formants and pitch moved together, length kept). VoiceStudio watermarks every take with
AudioSeal; the changed take is marked again with VoiceStudio's own embed_watermark (the same 16-bit message), and both
are checked with /watermark/detect.

  python voicestudio_clone.py BASE_URL WORK_DIR MANIFEST_JSON BACKEND_DIR

MANIFEST_JSON: [{"name": ..., "ref": wav path, "ref_text": ..., "semitones": float, "formant": float}, ...]
Prints `RESULT {...}` lines; never the reference audio or its transcript. Writes elin-clone-<name>-raw.wav and
elin-clone-<name>.wav into WORK_DIR.
"""
import io
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid

import numpy as np
import soundfile as sf

LINE = "Okay, so this is the one I've been waiting for. Feel this fabric \u2014 it's so soft. Let me try it on."
SEED = 2701


def form(fields, files):
    b = uuid.uuid4().hex
    parts = [f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode() for k, v in fields.items()]
    for k, (fname, data) in files.items():
        parts.append(f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"; filename=\"{fname}\"\r\n"
                     f"Content-Type: audio/wav\r\n\r\n".encode() + data + b"\r\n")
    return b"".join(parts) + f"--{b}--\r\n".encode(), f"multipart/form-data; boundary={b}"


def post(url, fields, files, timeout=1800):
    body, ctype = form(fields, files)
    req = urllib.request.Request(url, data=body, headers={"content-type": ctype}, method="POST")
    t = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read(), dict(r.headers), time.time() - t, r.status
    except urllib.error.HTTPError as e:
        return e.read(), dict(e.headers), time.time() - t, e.code


def check(a, sr, words):
    dur = len(a) / sr
    rms = float(np.sqrt((a ** 2).mean())) if len(a) else 0.0
    # voiced share and median pitch (autocorrelation on 40 ms frames above the take's median level)
    hop, win = int(sr * 0.01), int(sr * 0.04)
    f0s = []
    lv = [float(np.sqrt((a[s:s + win] ** 2).mean())) for s in range(0, len(a) - win, hop)]
    gate = np.median(lv) if lv else 0
    for i, s in enumerate(range(0, len(a) - win, hop)):
        if lv[i] < gate:
            continue
        x = a[s:s + win] - a[s:s + win].mean()
        c = np.correlate(x, x, "full")[win - 1:]
        lo, hi = int(sr / 400), int(sr / 75)
        k = lo + int(np.argmax(c[lo:hi]))
        if c[0] > 0 and c[k] / c[0] > 0.5:
            f0s.append(sr / k)
    return {"seconds": round(dur, 2), "peak": round(float(np.abs(a).max()), 3) if len(a) else 0,
            "clipped_share": float((np.abs(a) >= 0.999).mean()) if len(a) else 0,
            "rms_dbfs": round(20 * np.log10(rms + 1e-9), 1), "words_per_s": round(words / dur, 2) if dur else None,
            "median_f0_hz": round(float(np.median(f0s)), 1) if f0s else None}


def modify(src, dst, semitones, formant):
    """Pitch by `semitones`, formants by `formant` (ratio), length kept."""
    p = 2 ** (semitones / 12.0)
    sr = sf.info(src).samplerate
    chain = (f"asetrate={round(sr * formant)},aresample={sr},atempo={1 / formant:.6f},"
             f"rubberband=pitch={p / formant:.6f}:formant=preserved:pitchq=quality")
    r = subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", src, "-af", chain, "-ar", str(sr), "-ac", "1",
                        "-c:a", "pcm_s16le", dst], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg: " + r.stderr.strip()[:300])
    return chain


def remark(path, backend_dir):
    """Mark the changed take again with VoiceStudio's own AudioSeal embed (force=True; same message)."""
    sys.path.insert(0, backend_dir)
    import torch  # noqa: E402
    from services.watermark import embed_watermark  # noqa: E402
    a, sr = sf.read(path, dtype="float32")
    w = torch.from_numpy(a).unsqueeze(0)
    m = embed_watermark(w, sr, force=True)
    if m is w:
        return False
    sf.write(path, m.squeeze(0).numpy(), sr, subtype="PCM_16")
    return True


def detect(base, path):
    data = open(path, "rb").read()
    body, _, _, code = post(base + "/watermark/detect", {}, {"file": ("take.wav", data)}, timeout=300)
    try:
        j = json.loads(body)
    except ValueError:
        return {"http": code}
    return {k: j.get(k) for k in ("is_watermarked", "confidence", "is_omnivoice")} | {"http": code}


def main():
    base, work, manifest, backend_dir = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
    voices = json.load(open(manifest, encoding="utf-8"))
    words = len(LINE.split())
    for v in voices:
        name = v["name"]
        ref = open(v["ref"], "rb").read()
        ra, rsr = sf.read(io.BytesIO(ref), dtype="float32")
        fields = {"text": LINE, "language": "en", "ref_text": v["ref_text"], "seed": str(SEED), "effect_preset": "raw",
                  "wav_bits": "16", "max_chunk_chars": "0", "denoise": "false"}
        wav, hdr, secs, code = post(base + "/generate", fields, {"ref_audio": (f"{name}.wav", ref)})
        if code != 200:
            print("RESULT " + json.dumps({"voice": name, "http": code, "error": wav[:400].decode("utf-8", "replace")}), flush=True)
            continue
        raw = f"{work}/elin-clone-{name}-raw.wav"
        open(raw, "wb").write(wav)
        a, sr = sf.read(raw, dtype="float32")
        out = {"voice": name, "seed": SEED, "ref_seconds": round(len(ra) / rsr, 1), "ref_f0_hz": check(ra, rsr, 1)["median_f0_hz"],
               "wall_s": round(secs, 1), "raw": check(a, sr, words), "raw_watermark": detect(base, raw)}
        mod = f"{work}/elin-clone-{name}.wav"
        if float(v["semitones"]) == 0 and float(v["formant"]) == 1:
            out["mod"] = "none asked (raw only)"
            print("RESULT " + json.dumps(out), flush=True)
            continue
        try:
            out["mod_chain"] = modify(raw, mod, float(v["semitones"]), float(v["formant"]))
            out["semitones"], out["formant"] = float(v["semitones"]), float(v["formant"])
            b, _ = sf.read(mod, dtype="float32")
            out["mod"] = check(b, sr, words)
            out["mod_watermark_before_remark"] = detect(base, mod)
            try:
                out["remarked"] = remark(mod, backend_dir)
            except Exception as e:  # noqa: BLE001 - reported, the take is kept
                out["remarked"] = f"failed: {type(e).__name__}: {str(e)[:200]}"
            out["mod_watermark"] = detect(base, mod)
        except Exception as e:  # noqa: BLE001
            out["mod_error"] = f"{type(e).__name__}: {str(e)[:300]}"
        print("RESULT " + json.dumps(out), flush=True)


if __name__ == "__main__":
    main()
