"""Does our render line up with a made-real plate from the same camera? (numpy + Pillow only.)

The made-real plates (Thread's PAVILION.md, "The room made real") were drawn by an image model over Thread's render of
each camera, so the room's walls, glass frames, doorway and furniture sit where the set has them. A render of ours from
the same camera must put its edges on the plate's: this draws our edges in red over the plate (as Thread's
room/verify_plate.py `*-edges.jpg`) and measures edge recall, the share of our edges with a plate edge within `tol` px.

    python3 plate_check.py RENDER.png PLATE.png OUT.jpg [--tol 3] [--mask MASK.png] [--crop-label]

A mask (white = leave out, e.g. a person in the still the plate came with, or the AI label) keeps those pixels out of
both edge maps.
"""
import sys
import numpy as np
from PIL import Image, ImageDraw, ImageFilter


def gray(im):
    a = np.asarray(im.convert("RGB"), dtype=np.float32) / 255.0
    return a @ np.array([0.299, 0.587, 0.114], np.float32)


def edges(im, keep=0.08, blur=1.2):
    """A thin binary edge map: Sobel magnitude on a lightly blurred grey image, its strongest `keep` share, thinned
    by keeping local maxima across the gradient."""
    g = gray(im.filter(ImageFilter.GaussianBlur(blur)))
    gx = np.zeros_like(g); gy = np.zeros_like(g)
    gx[1:-1, 1:-1] = (g[:-2, 2:] + 2 * g[1:-1, 2:] + g[2:, 2:]) - (g[:-2, :-2] + 2 * g[1:-1, :-2] + g[2:, :-2])
    gy[1:-1, 1:-1] = (g[2:, :-2] + 2 * g[2:, 1:-1] + g[2:, 2:]) - (g[:-2, :-2] + 2 * g[:-2, 1:-1] + g[:-2, 2:])
    mag = np.hypot(gx, gy)
    # non-maximum suppression along the nearer of horizontal / vertical
    horiz = np.abs(gx) >= np.abs(gy)
    l = np.roll(mag, 1, 1); r = np.roll(mag, -1, 1); u = np.roll(mag, 1, 0); d = np.roll(mag, -1, 0)
    nms = np.where(horiz, (mag >= l) & (mag >= r), (mag >= u) & (mag >= d))
    t = np.quantile(mag, 1 - keep)
    return nms & (mag > max(t, 1e-3))


def dilate(b, r):
    out = b.copy()
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            if dx * dx + dy * dy <= r * r:
                out |= np.roll(np.roll(b, dy, 0), dx, 1)
    return out


def recall(ours, theirs, tol=3):
    """Share of our edge pixels with one of theirs within tol px."""
    n = ours.sum()
    return float((ours & dilate(theirs, tol)).sum() / n) if n else 0.0


def check(render, plate, tol=3, mask=None):
    """(recall, overlay image): our edges red over the plate (darkened), theirs in faint cyan."""
    plate = plate.convert("RGB").resize(render.size, Image.LANCZOS)
    a, b = edges(render), edges(plate)
    if mask is not None:
        m = np.asarray(mask.convert("L").resize(render.size)) > 127
        a &= ~m; b &= ~m
    rc = recall(a, b, tol)
    base = (np.asarray(plate, dtype=np.float32) * 0.55).astype(np.uint8)
    base[b] = (base[b] * 0.4 + np.array([0, 150, 160]) * 0.6).astype(np.uint8)
    base[dilate(a, 1)] = (255, 40, 30)
    out = Image.fromarray(base)
    ImageDraw.Draw(out).text((12, 10), "our edges red, plate edges cyan; recall %.2f at %d px" % (rc, tol), fill=(255, 255, 255))
    return rc, out


def warp(im, sx, sy, tx, ty):
    """The image scaled about its centre by (sx, sy) and moved by (tx, ty) px, same size."""
    w, h = im.size
    cx, cy = w / 2, h / 2
    # output (u, v) samples input ((u - cx - tx) / sx + cx, (v - cy - ty) / sy + cy)
    return im.transform((w, h), Image.AFFINE, (1 / sx, 0, cx - (cx + tx) / sx, 0, 1 / sy, cy - (cy + ty) / sy), Image.BILINEAR)


def fit_affine(render, plate, mask=None, tol=2):
    """The scale and shift that put the plate's edges on the render's (Thread's align_plate.py AFFINE=1, by search):
    {sx, sy, tx, ty (full-size px), recall_before, recall_after}. Searched at a quarter size, then refined at half."""
    def at(k):
        r = render.convert("RGB").resize((render.width // k, render.height // k), Image.LANCZOS)
        p = plate.convert("RGB").resize(r.size, Image.LANCZOS)
        m = None if mask is None else np.asarray(mask.convert("L").resize(r.size)) > 127
        a = edges(r)
        if m is not None: a &= ~m
        return r, p, a, m
    best = None
    r4, p4, a4, m4 = at(4)
    def score(p, a, m, sx, sy, tx, ty, t):
        b = edges(warp(p, sx, sy, tx, ty))
        if m is not None: b &= ~m
        return recall(a, b, t)
    for s in np.arange(0.90, 1.101, 0.02):
        for tx in range(-12, 13, 2):
            for ty in range(-12, 13, 2):
                v = score(p4, a4, m4, s, s, tx, ty, 1)
                if best is None or v > best[0]: best = (v, s, s, tx * 4, ty * 4)
    r2, p2, a2, m2 = at(2)
    _, sx, sy, tx, ty = best
    best2 = (score(p2, a2, m2, sx, sy, tx / 2, ty / 2, tol), sx, sy, tx, ty)
    for dsx in (-0.02, -0.01, 0, 0.01, 0.02):
        for dsy in (-0.02, -0.01, 0, 0.01, 0.02):
            for dtx in (-4, -2, 0, 2, 4):
                for dty in (-4, -2, 0, 2, 4):
                    c = (sx + dsx, sy + dsy, tx + dtx, ty + dty)
                    v = score(p2, a2, m2, c[0], c[1], c[2] / 2, c[3] / 2, tol)
                    if v > best2[0]: best2 = (v, *c)
    before = score(p2, a2, m2, 1, 1, 0, 0, tol)
    return {"sx": round(float(best2[1]), 3), "sy": round(float(best2[2]), 3), "tx": int(best2[3]), "ty": int(best2[4]),
            "recall_before": round(before, 3), "recall_after": round(best2[0], 3)}


def label_mask(size, box=(0.80, 0.89, 1.0, 1.0)):
    """The burned-in AI label's corner (bottom right on Thread's stills) as a mask."""
    m = Image.new("L", size, 0)
    w, h = size
    ImageDraw.Draw(m).rectangle([int(box[0] * w), int(box[1] * h), w, h], fill=255)
    return m


if __name__ == "__main__":
    a = sys.argv[1:]
    tol = int(a[a.index("--tol") + 1]) if "--tol" in a else 3
    r, p = Image.open(a[0]), Image.open(a[1])
    m = Image.open(a[a.index("--mask") + 1]) if "--mask" in a else None
    if "--crop-label" in a:
        lm = label_mask(r.size)
        m = lm if m is None else Image.fromarray(np.maximum(np.asarray(m.convert("L").resize(r.size)), np.asarray(lm)))
    rc, out = check(r, p, tol, m)
    out.save(a[2], quality=90)
    print("recall %.3f" % rc)
