#!/usr/bin/env python3
"""
A character and a set kept the same from shot to shot (docs/consistency.md), through mux's own routes only:

  gen    a training set from one reference: image-edit (FLUX.2 klein) with the reference's face crop as the image,
         one picture per shot in the recipe (framings, light, expressions, clothes, backgrounds), seeds fixed
  score  each picture's face against the reference (server/identity/face_score.py, InsightFace ArcFace)
  pick   the pictures at or over the bar, best first, at most N, with the recipe's captions → dataset.json
  train  POST /v1/loras/trainings with the picked set (docs/lora-training.md); follows it to the end
  prove  the recipe's proof shots with the LoRA: text to image for most, image-edit from the set's own made-real plate
         for the pavilion (so the house, its glass and its furniture are the plate's, exactly), each scored; a shot
         under the bar is made again with the next seed (twice at most)
  sheet  old (the lookbook) beside new, with the scores, AI label kept

The API is mux's (the Mac's own 127.0.0.1, or Railway): `--api URL` and the key in `--auth FILE` (a curl header file,
`Authorization: Bearer …`) or `$MUX_KEY`; `--as TENANT` adds x-mux-lora-tenant (a gateway's key speaking for a caller).
Nothing of a picture is printed; prompts are the recipe's own.
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

HERE = Path(__file__).resolve().parent


# ── mux ────────────────────────────────────────────────────────────────────────────────────────────────────────────

class Mux:
    def __init__(self, api: str, auth: str | None, as_tenant: str | None):
        self.api = api.rstrip("/")
        self.h = {}
        if auth:
            for line in Path(auth).read_text().splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    self.h[k.strip()] = v.strip()
        elif os.environ.get("MUX_KEY"):
            self.h["Authorization"] = f"Bearer {os.environ['MUX_KEY']}"
        if as_tenant:
            self.h["x-mux-lora-tenant"] = as_tenant

    def call(self, method: str, path: str, body: bytes | None = None, ctype: str = "application/json", timeout: int = 900, retries: int = 40):
        for attempt in range(retries):
            req = urllib.request.Request(self.api + path, data=body, method=method, headers={**self.h, **({"content-type": ctype} if body is not None else {})})
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    data = r.read()
                    return json.loads(data) if r.headers.get("content-type", "").startswith("application/json") else data
            except urllib.error.HTTPError as e:
                text = e.read().decode("utf8", "replace")[:300]
                if e.code in (429, 502, 503, 504) and attempt < retries - 1:
                    print(f"  {e.code}, waiting 30 s ({text[:120]})", flush=True)
                    time.sleep(30)
                    continue
                raise SystemExit(f"{method} {path}: {e.code} {text}")
            except (urllib.error.URLError, TimeoutError) as e:
                if attempt < retries - 1:
                    print(f"  {type(e).__name__}, waiting 30 s", flush=True)
                    time.sleep(30)
                    continue
                raise

    def edit(self, images: list[bytes], prompt: str, size: str, seed: int, model: str, loras=None, steps: int | None = None) -> tuple[bytes, str]:
        b = uuid.uuid4().hex
        parts = []
        def field(k, v):
            parts.append(f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
        for k, v in [("model", model), ("prompt", prompt), ("size", size), ("seed", str(seed))] + ([("steps", str(steps))] if steps else []) + ([("loras", json.dumps(loras))] if loras else []):
            field(k, v)
        for i, im in enumerate(images):
            parts.append(f"--{b}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"i{i}.png\"\r\nContent-Type: image/png\r\n\r\n".encode() + im + b"\r\n")
        parts.append(f"--{b}--\r\n".encode())
        j = self.call("POST", "/v1/images/edits", b"".join(parts), f"multipart/form-data; boundary={b}")
        return base64.b64decode(j["data"][0]["b64_json"]), j.get("model", "")

    def generate(self, prompt: str, size: str, seed: int, model: str, loras=None, steps: int | None = None) -> tuple[bytes, str]:
        body = {"model": model, "prompt": prompt, "size": size, "seed": seed, **({"steps": steps} if steps else {}), **({"loras": loras} if loras else {})}
        j = self.call("POST", "/v1/images/generations", json.dumps(body).encode())
        return base64.b64decode(j["data"][0]["b64_json"]), j.get("model", "")


def fetch(url_or_path: str) -> Image.Image:
    if url_or_path.startswith("https://"):
        with urllib.request.urlopen(url_or_path, timeout=60) as r:
            return Image.open(io.BytesIO(r.read())).convert("RGB")
    return Image.open(url_or_path).convert("RGB")


def png(im: Image.Image) -> bytes:
    b = io.BytesIO(); im.save(b, "PNG"); return b.getvalue()


def save_jpg(data: bytes, path: Path, max_side: int = 1216):
    im = Image.open(io.BytesIO(data)).convert("RGB")
    im.thumbnail((max_side, max_side))
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path, quality=93)


def no_label(im: Image.Image) -> Image.Image:
    """A plate or still from Thread carries its burned-in AI label at the bottom right: cut that strip off before it is
    an input, so a model never copies a label into a picture that gets its own."""
    w, h = im.size
    return im.crop((0, 0, w, int(h * 0.88)))


def refs(recipe: dict) -> list[Image.Image]:
    out = []
    for r in recipe["refs"]:
        im = fetch(r["src"])
        if r.get("crop"):
            im = im.crop(tuple(r["crop"]))
        if r.get("scale"):
            im = im.resize((int(im.width * r["scale"]), int(im.height * r["scale"])), Image.LANCZOS)
        out.append(im)
    return out


# ── face scores ────────────────────────────────────────────────────────────────────────────────────────────────────

_app = None
def scorer(models: str, ref_paths: list[str]):
    global _app
    sys.path.insert(0, str(HERE.parent / "server" / "identity"))
    import face_score  # noqa: E402
    if _app is None:
        _app = face_score.load_app(models)
    ref = face_score.reference(_app, ref_paths)
    return lambda p: face_score.score(_app, ref, str(p))


def ensure_ref(recipe: dict, work: Path) -> list[str]:
    """The identity reference for scoring: the recipe's `score_refs` (default the first ref, uncropped)."""
    paths = []
    for i, src in enumerate(recipe.get("score_refs") or [recipe["refs"][0]["src"]]):
        p = work / f"score-ref-{i}.jpg"
        if not p.exists():
            fetch(src).save(p, quality=95)
        paths.append(str(p))
    return paths


# ── commands ───────────────────────────────────────────────────────────────────────────────────────────────────────

def cmd_gen(a, mux: Mux, recipe: dict, work: Path):
    ims = [png(im) for im in refs(recipe)]
    # a body reference (the owner's pick of her build): image 2 for the shots that say "body"
    body = png(fetch(recipe["body_ref"]["src"])) if recipe.get("body_ref") else None
    cand = work / "candidates"
    cand.mkdir(parents=True, exist_ok=True)
    head = recipe["identity"]
    only = set(a.only.split(",")) if a.only else None
    for s in recipe["shots"]:
        if only and s["id"] not in only:
            continue
        for k in range(a.seed_from, a.seed_from + a.seeds):
            seed = s.get("seed", 100) + k
            path = cand / f"{s['id']}-{seed}.jpg"
            if path.exists():
                continue
            t = time.time()
            if s.get("body") and body:
                bw = recipe.get("body_words", "")
                prompt = f"{recipe['body_ref']['words']} {head} " + (f"{bw} " if bw and bw not in s["prompt"] else "") + s["prompt"]
                data, model = mux.edit(ims + [body], prompt, s.get("size", "832x1216"), seed, recipe.get("edit_model", "image-edit"), steps=recipe.get("edit_steps"))
            else:
                data, model = mux.edit(ims, f"{head} {s['prompt']}", s.get("size", "832x1216"), seed, recipe.get("edit_model", "image-edit"), steps=recipe.get("edit_steps"))
            save_jpg(data, path)
            print(f"gen {s['id']} seed {seed}: {time.time() - t:.0f} s ({model})", flush=True)


def cmd_score(a, recipe: dict, work: Path, folder: str = "candidates"):
    sc = scorer(a.models, ensure_ref(recipe, work))
    out = work / f"scores-{folder}.json"
    # a picture already scored and not changed since keeps its row
    known = {r["file"]: r for r in json.loads(out.read_text())} if out.exists() else {}
    rows = []
    for p in sorted((work / folder).glob("*.jpg")):
        k = known.get(p.name)
        if k and k.get("mtime") == p.stat().st_mtime:
            rows.append(k); continue
        r = sc(p); r["file"] = p.name; r["mtime"] = p.stat().st_mtime; rows.append(r)
        print(f"score {p.name}: {r['score']} (faces {r['faces']}, age {r['age']})", flush=True)
    (work / f"scores-{folder}.json").write_text(json.dumps(rows, indent=1))
    return rows


def _thumb(path: Path):
    import numpy as np
    im = ImageOps.exif_transpose(Image.open(path)).convert("L").resize((24, 36))
    v = np.asarray(im, dtype=np.float32).ravel()
    v = v - v.mean()
    return v / (float((v ** 2).sum()) ** 0.5 + 1e-6)


def cmd_pick(a, recipe: dict, work: Path):
    """One picture per shot (two seeds of one shot are near-duplicates), the freshest generation (the last seed: the
    recipe's newest identity words) when it passes the bar, else the shot's best; then any two whole pictures more alike
    than --dup (a coarse grey thumbnail's cosine) keep only the higher score."""
    import numpy as np
    rows = json.loads((work / "scores-candidates.json").read_text())
    shots = {s["id"]: s for s in recipe["shots"]}
    # pictures (or whole shots) left out by eye, one a line: a build that differs, a copy of a reference
    reject = set((work / "reject.txt").read_text().split()) if (work / "reject.txt").exists() else set()
    # her age, from two measures (InsightFace genderage, and a vision model's median judgement in ages.json): within
    # the band by both, never under the floor
    ages = json.loads(Path(a.ages).read_text()) if a.ages else {}
    def age_ok(r):
        v = (ages.get(r["file"]) or {}).get("vision_median")
        if a.ages and v is None:
            return False
        return (r["age"] or 99) >= a.min_age and (r["age"] or 0) <= a.max_age_insight and (v is None or a.min_age <= v <= a.max_age_vision)
    ok = [r for r in rows if r["score"] is not None and r["score"] >= a.bar and age_ok(r)
          and r["file"] not in reject and r["file"].rsplit("-", 1)[0] not in reject]
    per = {}
    for r in ok:
        sid, seed = r["file"].rsplit("-", 1)[0], int(r["file"].rsplit("-", 1)[1].split(".")[0])
        r["k"] = seed - shots[sid].get("seed", 100)
        per.setdefault(sid, []).append(r)
    chosen = []
    for sid, rs in per.items():
        fresh = [r for r in rs if r["k"] == max(x["k"] for x in rs)] if a.prefer_last else []
        chosen.append(max(fresh or rs, key=lambda r: r["score"]))
    chosen.sort(key=lambda r: -r["score"])
    kept, vecs = [], []
    for r in chosen:
        v = _thumb(work / "candidates" / r["file"])
        sim = max((float(np.dot(v, w)) for w in vecs), default=0)
        if sim > a.dup:
            print(f"  near-duplicate left out: {r['file']} ({sim:.2f})", flush=True)
            continue
        kept.append(r); vecs.append(v)
    if a.second:
        # a second picture of a shot only when it is clearly another picture (its thumbnail far from every kept one)
        taken = {r["file"] for r in kept}
        for r in sorted((r for rs in per.values() for r in rs if r["file"] not in taken), key=lambda r: -r["score"]):
            v = _thumb(work / "candidates" / r["file"])
            if max(float(np.dot(v, w)) for w in vecs) < a.second:
                kept.append(r); vecs.append(v); taken.add(r["file"])
    picked = kept[: a.max]
    freckles = set((work / "freckles.txt").read_text().split()) if (work / "freckles.txt").exists() else set()
    items = [{"file": r["file"], "score": r["score"], "age": r["age"],
              "caption": f"{recipe['trigger']}, " + (f"{recipe['caption_prefix']}, " if recipe.get("caption_prefix") else "") + f"{shots[r['file'].rsplit('-', 1)[0]]['caption']}" + (", light freckles" if r["file"] in freckles else "")} for r in picked]
    (work / "dataset.json").write_text(json.dumps(items, indent=1))
    sc = [r["score"] for r in picked]
    print(f"picked {len(picked)} of {len(rows)} (bar {a.bar}, {len(per)} shots pass); score mean {sum(sc) / max(1, len(sc)):.3f}, min {min(sc) if sc else None}", flush=True)


def cmd_fix(a, mux: Mux, recipe: dict, work: Path):
    """Candidates whose face is under 160 px: the face made again close up and laid back (face_fix); kept only when
    it scores higher. Not with her face crop: image-edit copies a reference face onto the picture (2026-12-27: side
    views got the canonical frontal face, ghosted, +0.35), which is no likeness. Without the LoRA it rarely helps."""
    sc = scorer(a.models, ensure_ref(recipe, work))
    face = None
    rows = json.loads((work / "scores-candidates.json").read_text())
    only = set(a.only.split(",")) if a.only else None
    for r in rows:
        if only and r["file"].rsplit("-", 1)[0] not in only:
            continue
        p = work / "candidates" / r["file"]
        raw = p.with_name(p.stem + ".raw.jpeg")
        if not r.get("box") or (r["box"][2] - r["box"][0]) >= 160 or raw.exists() or r["score"] is None or r["score"] >= a.bar:
            continue
        Image.open(p).save(raw, quality=95)
        face_fix(mux, recipe, p, r["box"], None, 11, face)
        n = sc(p)
        if (n["score"] or -1) <= r["score"]:
            Image.open(raw).save(p, quality=93)
            print(f"fix {r['file']}: {r['score']} → {n['score']}, kept as it was", flush=True)
        else:
            print(f"fix {r['file']}: {r['score']} → {n['score']}", flush=True)
            r.update(score=n["score"], age=n["age"], box=n["box"], fixed=True)
        (work / "scores-candidates.json").write_text(json.dumps(rows, indent=1))

def cmd_train(a, mux: Mux, recipe: dict, work: Path):
    items = json.loads((work / "dataset.json").read_text())
    images = [{"b64": base64.b64encode((work / "candidates" / it["file"]).read_bytes()).decode(), "caption": it["caption"]} for it in items]
    t = recipe["training"]
    # The recipe's settings go through as written; a setting it leaves out takes mux's default for that base (on a
    # Base: 2000 steps, rank 32, 1024 px, a checkpoint and samples every 250, samples at 50 steps CFG 4).
    body = {"base": t.get("base", "flux2-klein-base-4b"), "name": recipe["name"], "trigger": recipe["trigger"], "subject": t.get("subject", "fictional"),
            "images": images, "auto_caption": False}
    for k in ("steps", "rank", "learning_rate", "resolution", "sample_every", "checkpoint_every", "sample_steps", "sample_guidance", "sample_prompts"):
        if k == "steps" and a.steps:
            body[k] = a.steps
        elif t.get(k) is not None:
            body[k] = t[k]
    if a.existing:
        tid = a.existing
    else:
        j = mux.call("POST", "/v1/loras/trainings", json.dumps(body).encode(), timeout=600, retries=3)
        tid = j["id"]
        print(f"training {tid}: {j['images']} pictures, {j['steps']} steps", flush=True)
    (work / "training.txt").write_text(tid)
    if a.detach:
        return None
    last = None
    while True:
        j = mux.call("GET", f"/v1/loras/trainings/{tid}")
        line = f"{j['status']} step {j['step']}/{j['steps']} {j['progress']:.2f} loss {j['loss'][-1]['loss'] if j['loss'] else '-'} eta {j['eta_s']} {j.get('waiting_for') or ''}"
        if line != last:
            print(line, flush=True); last = line
        for s in j["samples"]:
            p = work / "samples" / s["url"].rsplit("/", 1)[1]
            if not p.exists():
                p.parent.mkdir(exist_ok=True)
                p.write_bytes(mux.call("GET", s["url"]))
        if a.once and j["status"] not in ("succeeded", "failed", "cancelled"):
            return j
        if j["status"] in ("succeeded", "failed", "cancelled"):
            (work / "training.json").write_text(json.dumps(j, indent=1))
            if j["status"] != "succeeded":
                raise SystemExit(f"training {j['status']}: {j['error']}")
            print(f"LoRA {j['lora_id']}", flush=True)
            return j
        time.sleep(20)


def face_fix(mux: Mux, recipe: dict, path: Path, box, loras, seed: int, face_png: bytes | None):
    """A face smaller than ~160 px is too small for any model to draw a likeness into. Cut a square around it, make
    that square again at 768 px with the LoRA (image-edit: the crop as the picture, so the pose, light and hair stay),
    and lay it back with a soft edge. The rest of the picture is untouched."""
    from PIL import ImageFilter
    im = Image.open(path).convert("RGB")
    x0, y0, x1, y1 = box
    cx, cy, side = (x0 + x1) / 2, (y0 + y1) / 2, max(x1 - x0, y1 - y0) * 2.4
    l, t = int(max(0, cx - side / 2)), int(max(0, cy - side / 2 - side * 0.05))
    r, b = int(min(im.width, l + side)), int(min(im.height, t + side))
    crop = im.crop((l, t, r, b)).resize((768, 768), Image.LANCZOS)
    prompt = (f"Keep this photograph exactly: the same framing, crop, pose, head size and position, hair, clothes, background, "
              f"light and colour. Only her face becomes sharp and detailed: she is {recipe['trigger']}. A real photograph, real "
              "skin texture, unretouched. No text.")
    ims = [png(crop)] + ([face_png] if face_png else [])
    if face_png:
        prompt += " Her face is exactly the woman's in the second picture."
    data, _ = mux.edit(ims, prompt, "768x768", seed, recipe.get("edit_model", "image-edit"), loras, steps=recipe.get("proof_steps"))
    new = Image.open(io.BytesIO(data)).convert("RGB").resize((r - l, b - t), Image.LANCZOS)
    # only the face and a little around it is laid back (an ellipse over the face box, feathered), so a background the
    # edit moved never shows
    fx0, fy0, fx1, fy1 = x0 - l, y0 - t, x1 - l, y1 - t
    fw, fh = fx1 - fx0, fy1 - fy0
    mask = Image.new("L", new.size, 0)
    ImageDraw.Draw(mask).ellipse((fx0 - fw * 0.25, fy0 - fh * 0.35, fx1 + fw * 0.25, fy1 + fh * 0.2), fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(max(2, fw * 0.15)))
    im.paste(new, (l, t), mask)
    im.save(path, quality=93)


def cmd_prove(a, mux: Mux, recipe: dict, work: Path):
    lora_id = a.lora or json.loads((work / "training.json").read_text())["lora_id"]
    sc = scorer(a.models, ensure_ref(recipe, work))
    plates = {k: png(no_label(fetch(v))) for k, v in recipe.get("plates", {}).items()}
    face = png(refs(recipe)[0]) if a.face_ref else None
    out = work / a.out
    out.mkdir(exist_ok=True)
    rows = []
    only = set(a.only.split(",")) if a.only else None
    for s in recipe["proof"]:
        if only and s["id"] not in only:
            continue
        for k in range(a.n):
            best = None
            for extra in range(3):   # the shot again with the next seed when under the bar, twice at most
                seed = s.get("seed", 500) + k + 100 * extra
                path = out / f"{s['id']}-{seed}.jpg"
                t = time.time()
                if not path.exists():
                    loras = None if lora_id == "none" else [{"id": lora_id, "scale": s.get("lora_scale", a.scale)}]
                    if s.get("plate"):
                        # the plate first (the set, exactly); with --face-ref her face crop second, the prompt saying so
                        ims = [plates[s["plate"]]] + ([face] if face else [])
                        prompt = s["prompt"] + (" Her face is exactly the woman's in the second picture." if face else "")
                        data, model = mux.edit(ims, prompt, s.get("size", "1344x768"), seed, recipe.get("edit_model", "image-edit"), loras, steps=recipe.get("proof_steps"))
                    else:
                        data, model = mux.generate(s["prompt"], s.get("size", "832x1216"), seed, recipe.get("gen_model", "image"), loras, steps=recipe.get("proof_steps"))
                    save_jpg(data, path, 1344)
                    print(f"prove {s['id']} seed {seed}: {time.time() - t:.0f} s ({model})", flush=True)
                r = sc(path)
                if a.face_fix and r["box"] and (r["box"][2] - r["box"][0]) < 160 and not path.with_suffix(".fixed").exists():
                    loras = None if lora_id == "none" else [{"id": lora_id, "scale": s.get("lora_scale", a.scale)}]
                    before = r["score"]
                    Image.open(path).save(path.with_name(path.stem + ".raw.jpeg"), quality=93)
                    # never with her face crop beside it: given a reference face, image-edit pastes it (a ghosted copy
                    # that scores high and is no likeness); only the LoRA carries who she is
                    face_fix(mux, recipe, path, r["box"], loras, seed, None)
                    path.with_suffix(".fixed").write_text("")
                    r = sc(path); r["before_fix"] = before
                    if (r["score"] or -1) < (before or -1):   # the fix made her less herself: keep the picture as it came
                        raw = path.with_name(path.stem + ".raw.jpeg")
                        Image.open(raw).save(path, quality=93)
                        r = sc(path); r["before_fix"] = before; r["fix_kept"] = False
                    print(f"  face fixed: {before} → {r['score']}", flush=True)
                r.update(file=path.name, shot=s["id"], seed=seed, slot=k, tries=extra + 1)
                print(f"  score {r['score']} (faces {r['faces']})", flush=True)
                if best is None or (r["score"] or -1) > (best["score"] or -1):
                    best = r
                if r["score"] is not None and r["score"] >= a.bar:
                    break
            rows.append(best)
    (work / f"{a.out}.json").write_text(json.dumps(rows, indent=1))
    ok = [r for r in rows if r["score"] is not None]
    print(f"proof: {len(rows)} pictures, mean {sum(r['score'] for r in ok) / max(1, len(ok)):.3f}, {sum(1 for r in ok if r['score'] >= a.bar)} at or over {a.bar}", flush=True)


def _font(size: int):
    for f in ("/System/Library/Fonts/Helvetica.ttc", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        if Path(f).exists():
            return ImageFont.truetype(f, size)
    return ImageFont.load_default()


def ai_label(im: Image.Image) -> Image.Image:
    """The AI label every picture made here carries (Thread's rule): a dark pill, bottom right."""
    d = ImageDraw.Draw(im)
    f = _font(min(28, max(12, im.height // 40)))
    text = "AI-generated"
    w = d.textlength(text, font=f)
    pad = f.size // 2
    x1, y1 = im.width - pad, im.height - pad
    d.rounded_rectangle((x1 - w - 2 * pad, y1 - f.size - pad * 1.4, x1, y1), radius=f.size, fill=(20, 20, 20))
    d.text((x1 - w - pad, y1 - f.size - pad * 0.8), text, font=f, fill=(255, 255, 255))
    return im


def cmd_sheet(a, recipe: dict, work: Path):
    """Old beside new: per proof shot, the lookbook's pictures (every model, its score) and the new ones (their score)."""
    old = Path(a.old)
    sc = scorer(a.models, ensure_ref(recipe, work))
    rows = json.loads((work / f"{a.out}.json").read_text())
    H = 300
    f, fb = _font(18), _font(22)
    lines = []
    for s in recipe["proof"]:
        olds = []
        for key in ("flux3", "qwen", "klein4b", "chroma"):
            p = next(iter(sorted(old.glob(f"{s['old']}*/{key}-1.png"))), None) if s.get('old') else None
            if p:
                olds.append((key, p, sc(p)["score"]))
        news = [r for r in rows if r["shot"] == s["id"]]
        lines.append((s, olds, news))
    def tile(p, label):
        im = ImageOps.exif_transpose(Image.open(p)).convert("RGB")
        im = ai_label(im.resize((int(im.width * H / im.height), H), Image.LANCZOS))
        out = Image.new("RGB", (im.width, H + 30), (250, 248, 244))
        out.paste(im, (0, 0))
        ImageDraw.Draw(out).text((6, H + 5), label, font=f, fill=(30, 30, 30))
        return out
    rendered = []
    for s, olds, news in lines:
        ts = [tile(p, f"{k} {sc_:.2f}" if sc_ is not None else f"{k} no face") for k, p, sc_ in olds]
        gap = Image.new("RGB", (24, H + 30), (250, 248, 244))
        ns = [tile(work / a.out / r["file"], f"new {r['score']:.2f}" if r["score"] is not None else "new no face") for r in news]
        row = ts + [gap] + ns
        W = sum(t.width for t in row) + 6 * len(row)
        img = Image.new("RGB", (W, H + 30 + 34), (250, 248, 244))
        ImageDraw.Draw(img).text((6, 4), f"{s['id']}   old (lookbook, 4 models) | new ({'image-edit, her face crop' if a.lora == 'none' else 'LoRA'}{' + the set plate' if s.get('plate') else ''})", font=fb, fill=(10, 10, 10))
        x = 0
        for t in row:
            img.paste(t, (x, 34)); x += t.width + 6
        rendered.append(img)
    W = max(r.width for r in rendered)
    sheet = Image.new("RGB", (W, sum(r.height for r in rendered) + 60), (250, 248, 244))
    ImageDraw.Draw(sheet).text((6, 14), f"{recipe['name']}: face score against her reference (ArcFace cosine; ≥ {a.bar} = the same woman)", font=fb, fill=(10, 10, 10))
    y = 60
    for r in rendered:
        sheet.paste(r, (0, y)); y += r.height
    ai_label(sheet)
    dest = Path(a.dest) if a.dest else work / f"{a.out}-sheet.jpg"
    sheet.save(dest, quality=88)
    print(f"sheet: {dest} ({sheet.width}x{sheet.height})", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["gen", "score", "fix", "pick", "train", "prove", "sheet"])
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--api", default="http://127.0.0.1:7070")
    ap.add_argument("--auth")
    ap.add_argument("--as", dest="as_tenant")
    ap.add_argument("--models", help="InsightFace root (models/buffalo_l)")
    ap.add_argument("--seeds", type=int, default=1)
    ap.add_argument("--seed-from", type=int, default=0, help="gen: first seed offset (new seeds beside the ones made)")
    ap.add_argument("--only")
    ap.add_argument("--bar", type=float, default=0.45)
    ap.add_argument("--max", type=int, default=45)
    ap.add_argument("--dup", type=float, default=0.9, help="pick: two pictures more alike than this keep one")
    ap.add_argument("--ages", help="pick: ages.json ({file: {vision_median}}) from a vision model")
    ap.add_argument("--max-age-vision", type=float, default=28)
    ap.add_argument("--max-age-insight", type=float, default=99)
    ap.add_argument("--second", type=float, default=0, help="pick: also a shot's second picture when every kept one is less alike than this")
    ap.add_argument("--prefer-last", action="store_true", help="pick: a shot's last seed when it passes (the newest identity words)")
    ap.add_argument("--min-age", type=float, default=24, help="pick: leave out a picture whose estimated age is under this (the trainer refuses under 21; a margin)")
    ap.add_argument("--steps", type=int)
    ap.add_argument("--existing")
    ap.add_argument("--detach", action="store_true", help="train: start it and return")
    ap.add_argument("--once", action="store_true", help="train --existing: look once (status, new samples) and return")
    ap.add_argument("--lora")
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("-n", type=int, default=4)
    ap.add_argument("--folder", default="candidates")
    ap.add_argument("--old", help="sheet: the lookbook's folder (shot-NN/<model>-1.png)")
    ap.add_argument("--dest", help="sheet: where the sheet goes")
    ap.add_argument("--face-fix", action="store_true", help="prove: a face under 160 px is made again close up with the LoRA and laid back")
    ap.add_argument("--face-ref", action="store_true", help="prove: give the plate shots her face crop as a second picture (the face fix never gets it)")
    ap.add_argument("--out", default="proof", help="prove: the folder (and <out>.json) the pictures go in")
    a = ap.parse_args()
    recipe = json.loads(Path(a.recipe).read_text())
    work = Path(a.work); work.mkdir(parents=True, exist_ok=True)
    mux = Mux(a.api, a.auth, a.as_tenant)
    {"gen": lambda: cmd_gen(a, mux, recipe, work), "score": lambda: cmd_score(a, recipe, work, a.folder), "pick": lambda: cmd_pick(a, recipe, work),
     "train": lambda: cmd_train(a, mux, recipe, work), "prove": lambda: cmd_prove(a, mux, recipe, work), "sheet": lambda: cmd_sheet(a, recipe, work), "fix": lambda: cmd_fix(a, mux, recipe, work)}[a.command]()


if __name__ == "__main__":
    main()
