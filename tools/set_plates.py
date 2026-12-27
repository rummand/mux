#!/usr/bin/env python3
"""
A set the same in every shot (docs/consistency.md "The pavilion"): the set itself rendered from fixed cameras, each
render made real once, checked against the render's own edges, and one plate per camera kept. Every shot from that
camera starts from its plate, never from words about the house.

  render  POST /v1/scenes/renders (Blender on the Mac): the set's GLB (Thread's render export), the cameras of the
          spec, the sky and dressing; colour and 16-bit depth per camera → <work>/render-<cam>-{colour,depth}.png
  real    each render made real with image-edit (FLUX 3 Klein, image-edit-hq; the render is image 1 and the prompt says
          it must overlay it exactly), several seeds; each scored by edge recall at 3 px against the render (the
          render's strong edges, Sobel, found near the plate's) and drawn as an edge sheet (the render's edges in red
          over the plate); the best seed is the camera's plate → <work>/plate-<cam>.jpg
  sheet   render | plate (edges) | the shot made from it, per camera, scores under each

The spec (JSON): {glb, size, sky, dress, quality, exposure?, cameras: [{id, pos: [x,y,z], at: [x,y,z], focalMm, words}]}
in the set's world frame (metres, y up; Sets' camera convention: no turn looks down −z). `words` describe what that
camera sees, for the plate's prompt.
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import math
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

sys.path.insert(0, str(Path(__file__).resolve().parent))
from consistency import Mux, ai_label, png, _font  # noqa: E402


def look_quat(pos, at):
    """Sets' camera quaternion [x, y, z, w] that looks from pos towards at, level horizon (yaw about y, then pitch)."""
    d = np.array(at, float) - np.array(pos, float)
    yaw = math.atan2(-d[0], -d[2])                       # no turn looks down −z
    pitch = math.atan2(d[1], math.hypot(d[0], d[2]))     # positive looks up
    qy = np.array([0, math.sin(yaw / 2), 0, math.cos(yaw / 2)])
    qp = np.array([math.sin(pitch / 2), 0, 0, math.cos(pitch / 2)])
    x1, y1, z1, w1 = qy
    x2, y2, z2, w2 = qp
    q = [w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2, w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
         w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2, w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2]
    return [round(v, 6) for v in q]


def cameras(spec):
    w, h = (int(v) for v in spec["size"].split("x"))
    return [{"id": c["id"], "pos": c["pos"], "quat": look_quat(c["pos"], c["at"]), "focalMm": c["focalMm"], "sensorMm": [36, round(36 * h / w, 3)]}
            for c in spec["cameras"]]


def cmd_render(a, mux: Mux, spec, work: Path):
    glb = Path(spec["glb"]).read_bytes()
    body = {"model": "scene-render", "glb_b64": base64.b64encode(glb).decode(), "cameras": cameras(spec), "size": spec["size"],
            "sky": spec["sky"], "dress": spec.get("dress", {}), "quality": spec.get("quality", "final"), "passes": ["colour", "depth"]}
    if "exposure" in spec:
        body["exposure"] = spec["exposure"]
    j = mux.call("POST", "/v1/scenes/renders", json.dumps(body).encode(), retries=60)
    rid = j["id"]
    print(f"render {rid}: {len(body['cameras'])} cameras, {spec['size']}, {body['quality']}", flush=True)
    last = None
    while True:
        j = mux.call("GET", f"/v1/scenes/renders/{rid}")
        line = f"{j['status']} {j.get('progress', 0):.2f}"
        if line != last:
            print(line, flush=True); last = line
        if j["status"] in ("succeeded", "completed", "failed", "cancelled"):
            break
        time.sleep(15)
    if j["status"] not in ("succeeded", "completed"):
        raise SystemExit(f"render {j['status']}: {j.get('error')}")
    (work / "render.json").write_text(json.dumps({"id": rid, "stats": j.get("stats"), "cameras": body["cameras"]}, indent=1))
    for c in body["cameras"]:
        for p in ("colour", "depth"):
            (work / f"render-{c['id']}-{p}.png").write_bytes(mux.call("GET", f"/v1/scenes/renders/{rid}/{p}?camera={c['id']}"))
    print(f"rendered in {(j.get('stats') or {}).get('seconds')} s", flush=True)


def edges(im: Image.Image, q=92):
    g = np.asarray(im.convert("L").filter(ImageFilter.GaussianBlur(1.2)), dtype=np.float32)
    mag = np.hypot(np.abs(np.diff(g, axis=1, prepend=g[:, :1])), np.abs(np.diff(g, axis=0, prepend=g[:1])))
    return mag > np.percentile(mag, q)


def near(e, r=3):
    return np.asarray(Image.fromarray((e * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(2 * r + 1))) > 0


def edge_check(render: Image.Image, plate: Image.Image, mask=None):
    """Edge recall and precision at 3 px (PAVILION.md's verify_plate), and the edge sheet. `mask` limits it (the house)."""
    W, H = plate.size
    render = render.resize((W, H), Image.LANCZOS)
    er, ep = edges(render), edges(plate)
    if mask is not None:
        er, ep = er & mask, ep & mask
    recall = float((er & near(ep)).sum() / max(1, er.sum()))
    precision = float((ep & near(er)).sum() / max(1, ep.sum()))
    v = np.asarray(plate.convert("RGB")).copy()
    v[er] = [255, 40, 40]
    return round(recall, 3), round(precision, 3), Image.fromarray(v)


def house_mask(depth_path: Path, size, max_m: float):
    """The pixels nearer than max_m (the house and what stands by it, not the far meadow and sky)."""
    d = np.asarray(Image.open(depth_path), dtype=np.float32) / 1000.0
    m = (d > 0) & (d < max_m)
    m = np.asarray(Image.fromarray((m * 255).astype(np.uint8)).resize(size, Image.NEAREST).filter(ImageFilter.MaxFilter(9))) > 0
    return m


def cmd_real(a, mux: Mux, spec, work: Path):
    rows = json.loads((work / "plates.json").read_text()) if (work / "plates.json").exists() else {}
    only = set(a.only.split(",")) if a.only else None
    for c in spec["cameras"]:
        if only and c["id"] not in only:
            continue
        render = Image.open(work / f"render-{c['id']}-colour.png").convert("RGB")
        mask = house_mask(work / f"render-{c['id']}-depth.png", render.size, c.get("house_m", 40))
        prompt = spec["plate_prompt"].format(words=c["words"], focal=c["focalMm"])
        tries = rows.get(c["id"], {}).get("tries", [])
        for k in range(a.seeds):
            seed = c.get("seed", 70) + k
            out = work / f"real-{c['id']}-{seed}.jpg"
            if not out.exists():
                t = time.time()
                data, model = mux.edit([png(render)], prompt, spec["size"], seed, a.model, steps=a.steps)
                Image.open(io.BytesIO(data)).convert("RGB").save(out, quality=93)
                print(f"real {c['id']} seed {seed}: {time.time() - t:.0f} s ({model})", flush=True)
                tries = [x for x in tries if x["seed"] != seed] + [{"seed": seed, "model": model}]
            plate = Image.open(out).convert("RGB")
            rec, prec, sheet = edge_check(render, plate, mask)
            sheet.save(work / f"real-{c['id']}-{seed}-edges.jpg", quality=85)
            for x in tries:
                if x["seed"] == seed:
                    x.update(recall=rec, precision=prec)
            print(f"  {c['id']} seed {seed}: edge recall {rec}, precision {prec}", flush=True)
        best = max((x for x in tries if "recall" in x), key=lambda x: x["recall"])
        Image.open(work / f"real-{c['id']}-{best['seed']}.jpg").save(work / f"plate-{c['id']}.jpg", quality=95)
        rows[c["id"]] = {"tries": tries, "plate": f"plate-{c['id']}.jpg", "seed": best["seed"], "recall": best["recall"], "precision": best["precision"], "model": best.get("model")}
        print(f"plate {c['id']}: seed {best['seed']}, edge recall {best['recall']}", flush=True)
        (work / "plates.json").write_text(json.dumps(rows, indent=1))


def cmd_sheet(a, spec, work: Path):
    rows = json.loads((work / "plates.json").read_text())
    finals = json.loads(Path(a.finals).read_text()) if a.finals else {}
    H = 330
    f, fb = _font(18), _font(22)
    blocks = []
    for c in spec["cameras"]:
        r = rows.get(c["id"])
        if not r:
            continue
        cells = [(work / f"render-{c['id']}-colour.png", "render (Blender, the set)"),
                 (work / f"real-{c['id']}-{r['seed']}-edges.jpg", f"made-real plate, seed {r['seed']}: edge recall {r['recall']} (render's edges in red)")]
        for fp, label in finals.get(c["id"], []):
            cells.append((Path(fp), label))
        ims = []
        for p, label in cells:
            im = Image.open(p).convert("RGB")
            im = ai_label(im.resize((int(im.width * H / im.height), H), Image.LANCZOS)) if "render" not in label else im.resize((int(im.width * H / im.height), H), Image.LANCZOS)
            t = Image.new("RGB", (im.width, H + 28), (250, 248, 244)); t.paste(im, (0, 0))
            ImageDraw.Draw(t).text((6, H + 4), label, font=f, fill=(30, 30, 30))
            ims.append(t)
        W = sum(i.width for i in ims) + 8 * len(ims)
        b = Image.new("RGB", (W, H + 28 + 34), (250, 248, 244))
        ImageDraw.Draw(b).text((6, 6), f"camera {c['id']}: {c.get('title', '')}", font=fb, fill=(10, 10, 10))
        x = 0
        for i in ims:
            b.paste(i, (x, 34)); x += i.width + 8
        blocks.append(b)
    for p in a.extra or []:
        im = Image.open(p).convert("RGB")
        blocks.append(im)
    W = max(b.width for b in blocks)
    sheet = Image.new("RGB", (W, sum(b.height for b in blocks) + 50), (250, 248, 244))
    ImageDraw.Draw(sheet).text((6, 12), a.title, font=fb, fill=(10, 10, 10))
    y = 50
    for b in blocks:
        sheet.paste(b, (0, y)); y += b.height
    ai_label(sheet)
    sheet.save(a.dest, quality=86)
    print(f"sheet: {a.dest} ({sheet.width}x{sheet.height})", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["cameras", "render", "real", "sheet"])
    ap.add_argument("--spec", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--api", default="http://127.0.0.1:7070")
    ap.add_argument("--auth")
    ap.add_argument("--as", dest="as_tenant")
    ap.add_argument("--only")
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--model", default="image-edit-hq")
    ap.add_argument("--steps", type=int, default=8)
    ap.add_argument("--finals", help="sheet: JSON {camera: [[file, label], …]}")
    ap.add_argument("--extra", nargs="*", help="sheet: pictures appended below (e.g. the interiors' sheet)")
    ap.add_argument("--title", default="The pavilion from outside: render | made-real plate | the shot")
    ap.add_argument("--dest")
    a = ap.parse_args()
    spec = json.loads(Path(a.spec).read_text())
    work = Path(a.work); work.mkdir(parents=True, exist_ok=True)
    mux = Mux(a.api, a.auth, a.as_tenant)
    if a.command == "cameras":
        print(json.dumps(cameras(spec), indent=1))
    elif a.command == "render":
        cmd_render(a, mux, spec, work)
    elif a.command == "real":
        cmd_real(a, mux, spec, work)
    else:
        cmd_sheet(a, spec, work)


if __name__ == "__main__":
    main()
