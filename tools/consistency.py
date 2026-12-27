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
    cand = work / "candidates"
    cand.mkdir(parents=True, exist_ok=True)
    head = recipe["identity"]
    only = set(a.only.split(",")) if a.only else None
    for s in recipe["shots"]:
        if only and s["id"] not in only:
            continue
        for k in range(a.seeds):
            seed = s.get("seed", 100) + k
            path = cand / f"{s['id']}-{seed}.jpg"
            if path.exists():
                continue
            t = time.time()
            data, model = mux.edit(ims, f"{head} {s['prompt']}", s.get("size", "832x1216"), seed, recipe.get("edit_model", "image-edit"), steps=recipe.get("edit_steps"))
            save_jpg(data, path)
            print(f"gen {s['id']} seed {seed}: {time.time() - t:.0f} s ({model})", flush=True)


def cmd_score(a, recipe: dict, work: Path, folder: str = "candidates"):
    sc = scorer(a.models, ensure_ref(recipe, work))
    rows = []
    for p in sorted((work / folder).glob("*.jpg")):
        r = sc(p); r["file"] = p.name; rows.append(r)
        print(f"score {p.name}: {r['score']} (faces {r['faces']}, age {r['age']})", flush=True)
    (work / f"scores-{folder}.json").write_text(json.dumps(rows, indent=1))
    return rows


def cmd_pick(a, recipe: dict, work: Path):
    rows = json.loads((work / "scores-candidates.json").read_text())
    caps = {s["id"]: s["caption"] for s in recipe["shots"]}
    ok = [r for r in rows if r["score"] is not None and r["score"] >= a.bar and (r["age"] or 99) >= 21]
    ok.sort(key=lambda r: -r["score"])
    # one picture per shot first (variety), then the next best
    seen, first, rest = set(), [], []
    for r in ok:
        sid = r["file"].rsplit("-", 1)[0]
        (rest if sid in seen else first).append(r); seen.add(sid)
    picked = (first + rest)[: a.max]
    items = [{"file": r["file"], "score": r["score"], "caption": f"{recipe['trigger']}, {caps[r['file'].rsplit('-', 1)[0]]}"} for r in picked]
    (work / "dataset.json").write_text(json.dumps(items, indent=1))
    sc = [r["score"] for r in picked]
    print(f"picked {len(picked)} of {len(rows)} (bar {a.bar}); score mean {sum(sc) / max(1, len(sc)):.3f}, min {min(sc) if sc else None}", flush=True)


def cmd_train(a, mux: Mux, recipe: dict, work: Path):
    items = json.loads((work / "dataset.json").read_text())
    images = [{"b64": base64.b64encode((work / "candidates" / it["file"]).read_bytes()).decode(), "caption": it["caption"]} for it in items]
    t = recipe["training"]
    body = {"base": t.get("base", "flux2-klein-4b"), "name": recipe["name"], "trigger": recipe["trigger"], "subject": t.get("subject", "fictional"),
            "images": images, "auto_caption": False, "steps": a.steps or t.get("steps", 1200), "rank": t.get("rank", 16),
            "learning_rate": t.get("learning_rate", 1e-4), "resolution": t.get("resolution", 768), "sample_every": t.get("sample_every", 200),
            "sample_prompts": t.get("sample_prompts")}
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
                r = sc(path); r.update(file=path.name, shot=s["id"], seed=seed, slot=k, tries=extra + 1)
                print(f"  score {r['score']} (faces {r['faces']})", flush=True)
                if best is None or (r["score"] or -1) > (best["score"] or -1):
                    best = r
                if r["score"] is not None and r["score"] >= a.bar:
                    break
            rows.append(best)
    (work / f"{a.out}.json").write_text(json.dumps(rows, indent=1))
    ok = [r for r in rows if r["score"] is not None]
    print(f"proof: {len(rows)} pictures, mean {sum(r['score'] for r in ok) / max(1, len(ok)):.3f}, {sum(1 for r in ok if r['score'] >= a.bar)} at or over {a.bar}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["gen", "score", "pick", "train", "prove"])
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--api", default="http://127.0.0.1:7070")
    ap.add_argument("--auth")
    ap.add_argument("--as", dest="as_tenant")
    ap.add_argument("--models", help="InsightFace root (models/buffalo_l)")
    ap.add_argument("--seeds", type=int, default=1)
    ap.add_argument("--only")
    ap.add_argument("--bar", type=float, default=0.45)
    ap.add_argument("--max", type=int, default=32)
    ap.add_argument("--steps", type=int)
    ap.add_argument("--existing")
    ap.add_argument("--detach", action="store_true", help="train: start it and return")
    ap.add_argument("--once", action="store_true", help="train --existing: look once (status, new samples) and return")
    ap.add_argument("--lora")
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("-n", type=int, default=4)
    ap.add_argument("--folder", default="candidates")
    ap.add_argument("--face-ref", action="store_true", help="prove: give the plate shots her face crop as a second picture")
    ap.add_argument("--out", default="proof", help="prove: the folder (and <out>.json) the pictures go in")
    a = ap.parse_args()
    recipe = json.loads(Path(a.recipe).read_text())
    work = Path(a.work); work.mkdir(parents=True, exist_ok=True)
    mux = Mux(a.api, a.auth, a.as_tenant)
    {"gen": lambda: cmd_gen(a, mux, recipe, work), "score": lambda: cmd_score(a, recipe, work, a.folder), "pick": lambda: cmd_pick(a, recipe, work),
     "train": lambda: cmd_train(a, mux, recipe, work), "prove": lambda: cmd_prove(a, mux, recipe, work)}[a.command]()


if __name__ == "__main__":
    main()
