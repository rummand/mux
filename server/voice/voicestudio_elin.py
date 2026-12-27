"""Elin's voice candidates through a local VoiceStudio backend (deploy/voicestudio.sh --test).

Qwen3-TTS 1.7B VoiceDesign (mlx-audio inside VoiceStudio) builds a voice from a written description only; no
reference audio of anyone. Each candidate speaks the same try-on line with a fixed seed, so a chosen voice can be
made again from its description + seed. Measures each take (wall time, seconds per second of audio, the server's
peak memory) and checks the audio (clipping, length against the words, repeated stretches = looping). Prints JSON
lines `RESULT {...}` and puts the WAVs in OUT. Stdlib + numpy + soundfile (VoiceStudio's own venv).

  python voicestudio_elin.py BASE_URL OUT_DIR SERVER_PID
"""
import io
import json
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid

import numpy as np
import soundfile as sf

LINE = "Okay, so this is the one I've been waiting for. Feel this fabric \u2014 it's so soft. Let me try it on."
DANISH = "Den her kjole er s\u00e5 bl\u00f8d."
VOICES = {
    "A": (1201, "A warm, relaxed young woman in her mid-twenties speaking English with a light Scandinavian accent. "
                "Soft, low-mid pitch, calm and friendly, with a smile in her voice. Natural, conversational pace."),
    "B": (1202, "A bright, upbeat young woman in her mid-twenties speaking English with a light Scandinavian accent. "
                "Lively and excited, slightly higher pitch, quick energetic pace, smiling as she talks, like she is "
                "showing new clothes to her friends on camera."),
    "C": (1203, "A young woman in her mid-twenties speaking English with a light Scandinavian accent, close to the "
                "microphone. Breathy, soft and intimate, slow relaxed pace, low-mid pitch, gentle and warm, almost "
                "a whisper but clearly voiced."),
}


def tree_pids(pid):
    out = subprocess.run(["ps", "-A", "-o", "pid=,ppid="], capture_output=True, text=True).stdout
    kids = {}
    for line in out.split("\n"):
        p = line.split()
        if len(p) == 2:
            kids.setdefault(int(p[1]), []).append(int(p[0]))
    seen, todo = [], [pid]
    while todo:
        x = todo.pop()
        seen.append(x)
        todo += kids.get(x, [])
    return seen


def footprint_gb(pids):
    """macOS phys_footprint of the process tree (counts Metal/unified memory, which RSS misses)."""
    total = 0.0
    for p in pids:
        r = subprocess.run(["/usr/bin/footprint", "-p", str(p)], capture_output=True, text=True)
        m = re.search(r"Footprint:\s*([\d.]+)\s*([KMG])B", r.stdout)
        if m:
            total += float(m.group(1)) * {"K": 1 / 1048576, "M": 1 / 1024, "G": 1}[m.group(2)]
    return total


class Peak(threading.Thread):
    def __init__(self, pid):
        super().__init__(daemon=True)
        self.pid, self.peak, self.stop = pid, 0.0, False

    def run(self):
        while not self.stop:
            try:
                self.peak = max(self.peak, footprint_gb(tree_pids(self.pid)))
            except Exception:
                pass
            time.sleep(1.0)


def form(fields):
    b = uuid.uuid4().hex
    body = b"".join(f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode() for k, v in fields.items())
    return body + f"--{b}--\r\n".encode(), f"multipart/form-data; boundary={b}"


def generate(base, text, instruct, seed, language):
    fields = {"text": text, "instruct": instruct, "seed": str(seed), "effect_preset": "raw", "wav_bits": "16",
              "max_chunk_chars": "0"}
    if language:
        fields["language"] = language
    body, ctype = form(fields)
    req = urllib.request.Request(base + "/generate", data=body, headers={"content-type": ctype}, method="POST")
    t = time.time()
    try:
        with urllib.request.urlopen(req, timeout=1800) as r:
            return r.read(), dict(r.headers), time.time() - t, r.status
    except urllib.error.HTTPError as e:
        return e.read(), dict(e.headers), time.time() - t, e.code


def check(wav, words):
    a, sr = sf.read(io.BytesIO(wav), dtype="float32")
    if a.ndim > 1:
        a = a.mean(axis=1)
    dur = len(a) / sr
    peak = float(np.abs(a).max()) if len(a) else 0.0
    clipped = float((np.abs(a) >= 0.999).mean()) if len(a) else 0.0
    # looping: 1 s windows of the magnitude spectrum, cosine between windows at least 1.5 s apart
    hop, win = int(sr * 0.25), int(sr * 1.0)
    frames = []
    for s in range(0, max(0, len(a) - win), hop):
        x = a[s:s + win]
        if np.sqrt((x ** 2).mean()) < 0.01:
            continue  # silence repeats trivially
        spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))[: win // 4]
        frames.append((s / sr, np.log1p(spec)))
    rep = 0.0
    for i, (ti, fi) in enumerate(frames):
        for tj, fj in frames[i + 1:]:
            if tj - ti >= 1.5:
                rep = max(rep, float(fi @ fj / (np.linalg.norm(fi) * np.linalg.norm(fj) + 1e-9)))
    rms = float(np.sqrt((a ** 2).mean())) if len(a) else 0.0
    return {"sr": sr, "seconds": round(dur, 2), "peak": round(peak, 3), "clipped_share": clipped,
            "rms_dbfs": round(20 * np.log10(rms + 1e-9), 1), "words_per_s": round(words / dur, 2) if dur else None,
            "max_repeat_cosine": round(rep, 3)}, a


def main():
    base, out, pid = sys.argv[1], sys.argv[2], int(sys.argv[3])
    pk = Peak(pid)
    pk.start()
    words = len(LINE.split())
    results = {}
    for name, (seed, design) in VOICES.items():
        wav, hdr, secs, code = generate(base, LINE, design, seed, "en")
        if code != 200:
            print("RESULT " + json.dumps({"voice": name, "http": code, "error": wav[:400].decode("utf-8", "replace")}), flush=True)
            continue
        q, a = check(wav, words)
        open(f"{out}/elin-{name}.wav", "wb").write(wav)
        results[name] = a
        print("RESULT " + json.dumps({"voice": name, "seed": seed, "design": design, "text": LINE, "wall_s": round(secs, 1),
                                      "gen_time_header": hdr.get("X-Gen-Time") or hdr.get("x-gen-time"),
                                      "seed_header": hdr.get("X-Seed") or hdr.get("x-seed"),
                                      "s_per_s_audio": round(secs / q["seconds"], 2) if q["seconds"] else None,
                                      **q, "peak_footprint_gb_so_far": round(pk.peak, 1)}), flush=True)
    # the same design + seed again: is a voice reproducible?
    if "A" in results:
        seed, design = VOICES["A"]
        wav, hdr, secs, code = generate(base, LINE, design, seed, "en")
        if code == 200:
            q, a2 = check(wav, words)
            a1 = results["A"]
            n = min(len(a1), len(a2))
            corr = float(np.corrcoef(a1[:n], a2[:n])[0, 1]) if n else 0.0
            print("RESULT " + json.dumps({"repeat": "A", "wall_s": round(secs, 1), "same_length": len(a1) == len(a2),
                                          "sample_correlation": round(corr, 4), "seconds": q["seconds"]}), flush=True)
    # Danish: Qwen3-TTS lists 10 languages and Danish is not one; ask with "da" (expect a refusal), then auto
    seed, design = VOICES["A"]
    for lang, tag in (("da", "da"), (None, "auto")):
        wav, hdr, secs, code = generate(base, DANISH, design, seed, lang)
        if code == 200:
            q, _ = check(wav, len(DANISH.split()))
            open(f"{out}/elin-A-da-{tag}.wav", "wb").write(wav)
            print("RESULT " + json.dumps({"danish": tag, "wall_s": round(secs, 1), **q}), flush=True)
        else:
            print("RESULT " + json.dumps({"danish": tag, "http": code, "error": wav[:300].decode("utf-8", "replace")}), flush=True)
    pk.stop = True
    time.sleep(1.2)
    print("RESULT " + json.dumps({"peak_footprint_gb": round(pk.peak, 1)}), flush=True)


if __name__ == "__main__":
    main()
