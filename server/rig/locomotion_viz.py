# A top-down trace of a walk over the room's outline, as a PNG, with no libraries (docs/locomotion.md): the walls, the
# partition and the glass side, the hips' path, every footprint while planted (left blue, right orange), the turns.
# Usage: python3 locomotion_viz.py clip.json out.png [room.json]   (room: {"x": [x0, x1], "y": [y0, y1], "walls": [...],
# "glass": "y1"}; the default is Thread's pavilion: 12 × 3.2 m, the bathroom partition at x -3.8, glass along +y)
import json
import struct
import sys
import zlib

PAVILION = {"x": [-6.0, 6.0], "y": [-1.6, 1.6], "walls": [[[-3.8, -1.6], [-3.8, 1.6]]],
            "glass": "y1"}


class Canvas:
    def __init__(self, w, h, bg=(250, 250, 248)):
        self.w, self.h = w, h
        self.px = bytearray(bytes(bg) * (w * h))

    def dot(self, x, y, c, r=1):
        x, y = int(round(x)), int(round(y))
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                if dx * dx + dy * dy <= r * r + r:
                    X, Y = x + dx, y + dy
                    if 0 <= X < self.w and 0 <= Y < self.h:
                        i = 3 * (Y * self.w + X)
                        self.px[i:i + 3] = bytes(c)

    def line(self, a, b, c, r=1):
        n = int(max(abs(b[0] - a[0]), abs(b[1] - a[1]))) + 1
        for k in range(n + 1):
            u = k / n
            self.dot(a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u, c, r)

    def png(self, path):
        raw = b"".join(b"\x00" + bytes(self.px[3 * y * self.w:3 * (y + 1) * self.w]) for y in range(self.h))
        chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)  # noqa: E731
        with open(path, "wb") as fh:
            fh.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", self.w, self.h, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def draw(clip, out, room=None, ppm=110, feet=None):
    """`feet` {heel_l: [[x, y, z]…], …} (e.g. the retargeted body's ankles and toes) replaces the clip's own."""
    room = room or PAVILION
    (x0, x1), (y0, y1) = room["x"], room["y"]
    pad = 30
    W, H = int((x1 - x0) * ppm) + 2 * pad, int((y1 - y0) * ppm) + 2 * pad
    cv = Canvas(W, H)
    P = lambda p: (pad + (p[0] - x0) * ppm, pad + (y1 - p[1]) * ppm)  # noqa: E731   (+y up the picture: glass at the top)
    # a 1 m grid
    for gx in range(int(x0), int(x1) + 1):
        cv.line(P((gx, y0)), P((gx, y1)), (226, 226, 222), 0)
    for gy in range(int(y0), int(y1) + 1):
        cv.line(P((x0, gy)), P((x1, gy)), (226, 226, 222), 0)
    ink, glass = (40, 40, 40), (90, 160, 210)
    cv.line(P((x0, y0)), P((x1, y0)), glass if room.get("glass") == "y0" else ink, 2)
    cv.line(P((x0, y1)), P((x1, y1)), glass if room.get("glass") == "y1" else ink, 2)
    cv.line(P((x0, y0)), P((x0, y1)), ink, 2)
    cv.line(P((x1, y0)), P((x1, y1)), ink, 2)
    for a, b in room.get("walls", []):
        cv.line(P(a), P(b), ink, 2)
    hp = clip["hips"]
    for a, b in zip(hp, hp[1:]):
        cv.line(P(a), P(b), (150, 150, 150), 0)
    fs = feet or clip["feet"]
    col = {"l": (40, 90, 200), "r": (230, 120, 30)}
    for s in "lr":
        for kind in ("heel", "toe"):
            flags = clip["contacts"].get(f"{kind}_{s}", "")
            for i, p in enumerate(fs[f"{kind}_{s}"]):
                if i < len(flags) and flags[i] == "1":
                    cv.dot(*P(p), col[s], 2 if kind == "heel" else 1)
    for t in (clip.get("walk") or {}).get("turns", []):
        cx, cy = P(t["at"])
        for k in range(40):
            import math
            a = 2 * math.pi * k / 40
            cv.dot(cx + 14 * math.cos(a), cy + 14 * math.sin(a), (200, 40, 40), 0)
    cv.dot(*P(hp[0]), (20, 160, 60), 5)
    cv.png(out)
    return out


if __name__ == "__main__":
    # locomotion_viz.py CLIP.json OUT.png [ROOM.json] [--feet BODY_FEET.json]   (render_path writes body_feet.json: the
    # retargeted body's ankles and toe joints, which is what her feet did on screen)
    args = sys.argv[1:]
    feet = None
    if "--feet" in args:
        k = args.index("--feet")
        feet = json.load(open(args[k + 1]))["feet"]
        args = args[:k] + args[k + 2:]
    c = json.load(open(args[0]))
    room = json.load(open(args[2])) if len(args) > 2 else None
    print(draw(c, args[1], room, feet=feet))
