"""Speech → ARKit mouth shapes through phonemes (the fallback engine of the lip-sync test, docs/lipsync.md).

Phonemes and their times come from wav2vec2 XLSR-53 fine-tuned on CommonVoice to espeak IPA phonemes
(facebook/wav2vec2-xlsr-53-espeak-cv-ft, Apache-2.0): a CTC model, so each 20 ms frame has a phoneme or a blank, and the
greedy path gives each phoneme where it was heard. It knows every language CommonVoice had (Swedish included), with no
text needed. (Forced alignment of a known text would be tighter; Thread will have the line's text, mux's TTS its words.)

Each phoneme maps to one of 15 visemes, each a mix of ARKit weights (VISEME below), and the mix over time follows
Cohen & Massaro's dominance model of coarticulation: every phoneme pulls the mouth toward its target with a dominance
that falls off from its centre, lips (p b m, f v) strongly and narrowly so they close, vowels widely, so neighbouring
sounds shade each other the way a mouth does. Loudness scales the jaw a little. Shapes lead the sound by `lead` s
(a mouth forms a sound before it is heard).
"""
import json, os

import numpy as np

from face_tracks_lib import ARKIT, IDX, FPS

MODEL = "facebook/wav2vec2-xlsr-53-espeak-cv-ft"

# IPA symbol (first char, after stripping length and stress marks) → viseme
GROUPS = {
    "PP": "pbmɱ", "FF": "fvʋ", "TH": "θð", "DD": "tdɖʈɗ", "kk": "kgɡqɢxɣχʁhɦ", "CH": "ʃʒɕʑʂʐçʝ", "SS": "sz",
    "nn": "nlɲŋɳɭʎɾɽ", "RR": "rɹɻʀ", "aa": "aɑɐæɒ", "E": "eɛəɜɘ", "I": "iɪjɨ", "O": "oɔøœɵ", "U": "uʊʉwɯyʏ",
}
PHON2VIS = {c: v for v, cs in GROUPS.items() for c in cs}

def _lr(**kw):
    out = {}
    for k, v in kw.items():
        if k.endswith("_"):
            out[k[:-1] + "Left"] = v
            out[k[:-1] + "Right"] = v
        else:
            out[k] = v
    return out

VISEME = {
    "sil": {},
    "PP": _lr(jawOpen=0.03, mouthClose=0.35, mouthPress_=0.45, mouthRollLower=0.2, mouthRollUpper=0.15),
    "FF": _lr(jawOpen=0.08, mouthRollLower=0.55, mouthUpperUp_=0.2, mouthFunnel=0.05),
    "TH": _lr(jawOpen=0.14, tongueOut=0.25, mouthStretch_=0.1),
    "DD": _lr(jawOpen=0.18, mouthStretch_=0.15, mouthShrugUpper=0.1),
    "kk": _lr(jawOpen=0.22, mouthStretch_=0.18),
    "CH": _lr(jawOpen=0.12, mouthFunnel=0.45, mouthPucker=0.25, mouthShrugUpper=0.2),
    "SS": _lr(jawOpen=0.06, mouthStretch_=0.35, mouthSmile_=0.15, mouthClose=0.1),
    "nn": _lr(jawOpen=0.13, mouthStretch_=0.1),
    "RR": _lr(jawOpen=0.16, mouthFunnel=0.2, mouthPucker=0.15),
    "aa": _lr(jawOpen=0.55, mouthLowerDown_=0.3, mouthUpperUp_=0.1, mouthStretch_=0.1),
    "E": _lr(jawOpen=0.32, mouthStretch_=0.35, mouthSmile_=0.2, mouthLowerDown_=0.2),
    "I": _lr(jawOpen=0.16, mouthStretch_=0.45, mouthSmile_=0.3),
    "O": _lr(jawOpen=0.35, mouthFunnel=0.55, mouthPucker=0.3, mouthLowerDown_=0.1),
    "U": _lr(jawOpen=0.12, mouthPucker=0.7, mouthFunnel=0.35),
}
# dominance (alpha), fall-off rate (theta, 1/s) — lips and labiodentals must reach their shape
DOM = {"PP": (2.5, 28), "FF": (2.0, 26), "sil": (0.8, 10), "SS": (1.2, 20), "CH": (1.4, 18), "TH": (1.0, 20),
       "aa": (1.0, 12), "E": (1.0, 12), "I": (1.0, 12), "O": (1.2, 12), "U": (1.4, 12)}
for _v in VISEME:
    DOM.setdefault(_v, (0.7, 22))

VEC = {v: np.array([w.get(n, 0.0) for n in ARKIT], np.float32) for v, w in VISEME.items()}


def phonemes(audio, model_dir, device="cpu", log=print):
    """16 kHz audio → [(start_s, end_s, ipa)] from the CTC model's greedy path (20 ms frames)."""
    import torch
    from transformers import Wav2Vec2FeatureExtractor, Wav2Vec2ForCTC
    fe = Wav2Vec2FeatureExtractor.from_pretrained(model_dir)
    model = Wav2Vec2ForCTC.from_pretrained(model_dir).to(device).eval()
    vocab = json.load(open(os.path.join(model_dir, "vocab.json")))
    inv = {i: t for t, i in vocab.items()}
    x = fe(audio, sampling_rate=16000, return_tensors="pt").input_values.to(device)
    with torch.no_grad():
        logits = model(x).logits[0].float().cpu().numpy()
    ids = logits.argmax(-1)
    step = len(audio) / 16000 / len(ids)
    blank = model.config.pad_token_id
    segs, prev = [], None
    for i, k in enumerate(ids):
        if k == blank or inv.get(int(k), "") in ("<pad>", "<s>", "</s>", "<unk>", "|", " "):
            prev = None
            continue
        if k != prev:
            segs.append([i * step, (i + 1) * step, inv[int(k)]])
        else:
            segs[-1][1] = (i + 1) * step
        prev = k
    log(f"  {len(segs)} phonemes from {len(ids)} frames of {step * 1000:.0f} ms")
    return [tuple(s) for s in segs]


def viseme_of(ipa):
    s = ipa.replace("ː", "").replace("ˈ", "").replace("ˌ", "").strip()
    if not s:
        return "sil"
    if s in ("tʃ", "dʒ", "ts", "dz"):
        return "CH" if "ʃ" in s or "ʒ" in s else "SS"
    return PHON2VIS.get(s[0], "nn" if s[0].isalpha() else "sil")


def timeline(segs, seconds):
    """Phoneme segments → viseme events (centre, target, half-width), each phoneme held at least 60 ms; silence where
    a gap between phonemes is over 150 ms (the mouth rests), and at both ends."""
    ev = []
    last_end = 0.0
    for a, b, p in segs:
        if a - last_end > 0.15:
            ev.append(((last_end + a) / 2, "sil", (a - last_end) / 2))
        c = (a + b) / 2
        ev.append((c, viseme_of(p), max(0.03, (b - a) / 2)))
        last_end = b
    ev.append(((last_end + seconds) / 2 + 0.1, "sil", max(0.05, (seconds - last_end) / 2)))
    ev.insert(0, (-0.1, "sil", 0.1))
    return ev


def weights(segs, env, seconds, fps=FPS, lead=0.04):
    """Coarticulated ARKit weights [frames, 52] (Cohen–Massaro): w(t) = Σ D_i(t)·T_i / Σ D_i(t),
    D_i(t) = α_i·exp(−θ_i·|t + lead − c_i|) — so the shape for a sound is on the face `lead` s before it is heard."""
    n = int(np.ceil(seconds * fps))
    t = np.arange(n) / fps + lead
    ev = timeline(segs, seconds)
    num = np.zeros((n, len(ARKIT)), np.float32)
    den = np.full(n, 1e-6, np.float32)
    for c, v, hw in ev:
        a, th = DOM[v]
        d = a * np.exp(-th * np.maximum(0.0, np.abs(t - c) - 0.5 * hw))
        num += d[:, None] * VEC[v][None]
        den += d
    w = num / den[:, None]
    e = np.asarray(env[:n], np.float32) if len(env) >= n else np.pad(env, (0, n - len(env)))
    j = IDX["jawOpen"]
    w[:, j] *= 0.7 + 0.6 * e  # louder → a little wider
    for s in ("browInnerUp",):
        w[:, IDX[s]] = np.maximum(w[:, IDX[s]], 0.12 * np.clip(e - 0.6, 0, 1) / 0.4)
    return np.clip(w, 0, 1)


def run(model_dir, audio, device="cpu", fps=FPS, lead=0.04, log=print):
    from face_tracks_lib import envelope
    segs = phonemes(audio, model_dir, device, log)
    seconds = len(audio) / 16000
    return weights(segs, envelope(audio, 16000, fps), seconds, fps, lead), segs
