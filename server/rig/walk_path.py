"""Walk a path in the real pavilion: the path from the set's own geometry, the motion stitched from captured clips.

The owner (2026-12-27): "respect the house. The house have dimensions you also can find in the setup of the house. So
you can start from way back and go up, and you can turn around and go back again... The house is not infinity long."

room(pav)   the living room's free floor, read from pavilion.json (Thread's own house and kit, pavilion_export.ts):
            inner walls from the house's params, the bathroom partition from the house's geometry, every piece of
            furniture's footprint.
plan(pav)   her aisle: the straight run parallel to the long glass wall whose two ends (the waypoints) each keep
            `clear` (0.6 m) from walls, partition and furniture, and whose line never comes nearer anything than
            `min_line` (half of that). It starts `clear` off the partition and runs toward the glass end as far as the
            far waypoint can keep its clearance and stay `glass_gap` short of the glass. Every clearance is measured
            and returned (`profile`, `tight`), none is assumed.
follow(walk, turn, plan, seconds, scale)
            a mux.motion/1 clip that walks the waypoints back and forth: the walk looped at heel strikes (same foot,
            same phase), a turn at each end whose far point is the waypoint, the walk back. Positions are in the
            take's frame (Blender: x = house x, y = -house z, floor z = 0), divided by `scale` (the target's leg over
            the clip's) so motion_lib.retarget lands them in metres in the room.

The turn is provisional (a path-following motion model is coming): two of Bandai Namco's captured 90 degree turns
(walk-turn, feminine) joined into 180, slowed through the middle (she checks her pace into it and lets it out after),
and squeezed across so she comes back beside her own line: a pivot, not a 1.7 m U. The squeeze moves her hips; her
feet follow by the clip's `foot_shift`, which motion_lib.clean_feet reaches by IK, so the legs take short steps instead
of sliding. The same `foot_shift` keeps the step crossing modest (cross_limit): a heel lands on the midline at most.

Standard library only (Blender's Python and the tests both run it).
"""
import json
import math

import motion_lib as M

HOUSE_FLOOR = 0.30      # Thread's floor top in the house frame (pavilion.json "floor")


# ---------------------------------------------------------------- the set

def _bbox(pos):
    xs, ys, zs = pos[0::3], pos[1::3], pos[2::3]
    return (min(xs), max(xs)), (min(ys), max(ys)), (min(zs), max(zs))


def room(pav):
    """The living room from the export: inner walls, the bathroom partition, the furniture's footprints (anything
    standing more than 5 cm off the floor; a rug is walked on). House frame: x along the room (glass end at +x), z
    across (the long glass wall at -z), y up."""
    p = pav["params"]
    fl = pav.get("floor", HOUSE_FLOOR)
    hx, hz = p["length"] / 2 - p["wall"], p["width"] / 2 - p["wall"]
    house = next(q for q in pav["parts"] if q["name"] == "House")
    P = house["pos"]
    # the partition: the house's own vertices standing in the room, clear of every outer wall
    inner = [P[i] for i in range(0, len(P), 3)
             if -hx + 0.05 < P[i] < hx - 0.05 and abs(P[i + 2]) < hz - 0.1 and fl + 0.3 < P[i + 1] < fl + p["wallHeight"] - 0.3]
    living, bath = (-hx, hx), None
    if inner:
        lo = [x for x in inner if x < 0]
        hi = [x for x in inner if x > 0]
        if len(lo) >= len(hi):
            living, bath = (max(lo), hx), (-hx, min(lo))
        else:
            living, bath = (-hx, min(hi)), (max(hi), hx)
    things = []
    for q in pav["parts"]:
        if q["name"] == "House":
            continue
        (x0, x1), (y0, y1), (z0, z1) = _bbox(q["pos"])
        if y1 - fl < 0.05:
            continue
        things.append({"name": q["name"], "x": (round(x0, 3), round(x1, 3)), "z": (round(z0, 3), round(z1, 3)),
                       "top": round(y1 - fl, 3)})
    return {"length": p["length"], "width": p["width"], "height": p["wallHeight"], "wall": p["wall"],
            "inner_x": (-hx, hx), "living_x": (round(living[0], 3), round(living[1], 3)), "z": (-hz, hz),
            "bathroom_x": bath and (round(bath[0], 3), round(bath[1], 3)), "things": things}


def _gap(x, z, box):
    dx = max(box["x"][0] - x, 0.0, x - box["x"][1])
    dz = max(box["z"][0] - z, 0.0, z - box["z"][1])
    return math.hypot(dx, dz)


def clearance(r, x, z):
    """(metres, what): how far house point (x, z) is from the nearest wall, the partition or a thing."""
    near = [(z - r["z"][0], "glass wall"), (r["z"][1] - z, "back wall"), (x - r["living_x"][0], "bathroom partition"),
            (r["living_x"][1] - x, "glass end")]
    near += [(_gap(x, z, t), t["name"]) for t in r["things"]]
    return min(near)


def plan(pav, clear=0.6, glass_gap=1.0, min_line=None, step=0.01, min_run=3.0):
    """Her aisle (see the module's notes). Raises ValueError if the room has no straight run of `min_run` metres."""
    r = room(pav)
    min_line = clear / 2 if min_line is None else min_line
    best = None
    z = r["z"][0] + clear
    while z <= r["z"][1] - clear + 1e-9:
        # the near waypoint: the first x off the partition with `clear` all round
        x = r["living_x"][0] + clear
        while x < r["living_x"][1] and clearance(r, x, z)[0] < clear - 1e-9:
            x += step
        x0 = x
        # walk on while the line keeps min_line, never nearer the glass than glass_gap
        far, x1 = None, x0
        limit = r["living_x"][1] - max(glass_gap, clear)
        while x1 <= limit + 1e-9 and clearance(r, x1, z)[0] >= min_line - 1e-9:
            if clearance(r, x1, z)[0] >= clear - 1e-9:
                far = x1
            x1 += step
        if far is not None and far - x0 >= min_run:
            xs = [x0 + (far - x0) * k / 200 for k in range(201)]
            worst = min(clearance(r, xx, z) for xx in xs)
            score = (round(far - x0, 1), round(worst[0], 2))
            if best is None or score > best[0]:
                best = (score, z, x0, far, worst)
        z += step
    if best is None:
        raise ValueError(f"no straight run of {min_run} m with {clear} m clear at both ends in this room")
    _, z, x0, x1, worst = best
    xs = [x0 + (x1 - x0) * k / 40 for k in range(41)]
    prof = [(round(xx, 2), round(clearance(r, xx, z)[0], 2), clearance(r, xx, z)[1]) for xx in xs]
    ends = [clearance(r, x0, z), clearance(r, x1, z)]
    return {"room": r, "line_z": round(z, 3), "from_x": round(x0, 3), "to_x": round(x1, 3), "metres": round(x1 - x0, 2),
            "clear_wanted": clear, "min_line": min_line,
            "ends_clear": [{"clear": round(e[0], 3), "by": e[1]} for e in ends],
            "clear_min": round(worst[0], 3), "clear_min_by": worst[1], "profile": prof,
            "tight": [{"x": p[0], "clear": p[1], "by": p[2]} for p in prof if p[1] < clear],
            "waypoints": [[round(x0, 3), round(z, 3)], [round(x1, 3), round(z, 3)]]}


def to_take(x, z):
    """House (x, z) -> the take's floor frame (Blender x, y), the pavilion built with its floor at z = 0."""
    return (x, -z)


def to_house(x, y):
    return (x, -y)


# ---------------------------------------------------------------- clips

def _yaw(q):
    v = M.qrot(q, (0.0, -1.0, 0.0))
    return math.degrees(math.atan2(v[0], -v[1]))


def _unwrap(a):
    out = [a[0]]
    for y in a[1:]:
        out.append(out[-1] + ((y - out[-1] + 180) % 360 - 180))
    return out


def strikes(c, side):
    """Frames where a heel comes down."""
    h = c["contacts"].get(f"heel_{side}", "")
    return [i for i in range(1, len(h)) if h[i] == "1" and h[i - 1] == "0"]


def _zero_shift(n):
    return {s: [(0.0, 0.0)] * n for s in "lr"}


def cut(c, a, b):
    out = M.cut(c, a, b)
    if "foot_shift" in c:
        out["foot_shift"] = {k: v[a:b] for k, v in c["foot_shift"].items()}
    return out


def move(c, deg, about, to):
    """Turn a clip about z by `deg` through the hips of frame `about`, and put those hips (xy) at `to`."""
    q = M.qaxis(M.UP, deg)
    o = c["hips"][about]

    def mv(p):
        v = M.qrot(q, (p[0] - o[0], p[1] - o[1], 0.0))
        return (to[0] + v[0], to[1] + v[1], p[2])
    out = dict(c)
    out["hips"] = [mv(p) for p in c["hips"]]
    out["feet"] = {k: [mv(p) for p in v] for k, v in c["feet"].items()}
    out["rot"] = {k: [M.qmul(q, tuple(r)) for r in v] for k, v in c["rot"].items()}
    if "foot_shift" in c:
        out["foot_shift"] = {k: [tuple(M.qrot(q, (s[0], s[1], 0.0))[:2]) for s in v] for k, v in c["foot_shift"].items()}
    return out


def travel(c, a=0, b=None):
    """The heading (degrees, 0 = toward -y) the hips travel from frame a to b."""
    return M.heading(c, a, b)


def join(a, b, ja, jb, blend=6, turn_to=0.0):
    """a up to frame ja, then b from frame jb (moved so its hips at jb sit on a's at ja, turned by `turn_to` degrees),
    crossfaded over `blend` frames: rotations slerped, hips, feet and foot shifts blended. Contacts are found anew."""
    b = move(b, turn_to, jb, a["hips"][ja][:2])
    na, nb = len(a["hips"]), len(b["hips"])
    blend = max(1, min(blend, na - ja, nb - jb))
    n = ja + nb - jb
    sa = a.get("foot_shift") or _zero_shift(na)
    sb = b.get("foot_shift") or _zero_shift(nb)
    hips, rot, feet, shift = [], {k: [] for k in a["rot"]}, {k: [] for k in a["feet"]}, {"l": [], "r": []}
    for i in range(n):
        if i < ja or i >= ja + blend:
            c, k, ss = (a, i, sa) if i < ja else (b, jb + i - ja, sb)
            hips.append(tuple(c["hips"][k]))
            for nm in rot:
                rot[nm].append(tuple(c["rot"][nm][k]))
            for nm in feet:
                feet[nm].append(tuple(c["feet"][nm][k]))
            for s in "lr":
                shift[s].append(tuple(ss[s][k]))
            continue
        u = (i - ja + 1) / (blend + 1)
        u = u * u * (3 - 2 * u)
        ka, kb = i, jb + i - ja
        hips.append(M.vlerp(a["hips"][ka], b["hips"][kb], u))
        for nm in rot:
            rot[nm].append(M.qslerp(tuple(a["rot"][nm][ka]), tuple(b["rot"][nm][kb]), u))
        for nm in feet:
            feet[nm].append(M.vlerp(a["feet"][nm][ka], b["feet"][nm][kb], u))
        for s in "lr":
            x, y = sa[s][ka], sb[s][kb]
            shift[s].append((x[0] + (y[0] - x[0]) * u, x[1] + (y[1] - x[1]) * u))
    out = {k: v for k, v in a.items() if k not in ("hips", "rot", "feet", "contacts", "foot_shift", "curl")}
    out.update(frames=n, hips=hips, rot=rot, feet=feet, foot_shift=shift)
    out["contacts"] = M.contacts(out)
    return out


def retime(c, rate_at):
    """The clip played at a varying rate: rate_at(i) source frames per output frame at output frame i."""
    n0 = len(c["hips"])
    ts, t, i = [], 0.0, 0
    while t <= n0 - 1 + 1e-9:
        ts.append(min(t, n0 - 1))
        t += rate_at(i)
        i += 1

    def lerp(arr, t):
        k = int(t)
        return M.vlerp(arr[k], arr[min(k + 1, n0 - 1)], t - k)
    out = {k: v for k, v in c.items() if k not in ("hips", "rot", "feet", "contacts", "foot_shift", "curl")}
    out["frames"] = len(ts)
    out["hips"] = [lerp(c["hips"], t) for t in ts]
    out["feet"] = {k: [lerp(v, t) for t in ts] for k, v in c["feet"].items()}
    out["rot"] = {k: [M.qslerp(tuple(v[int(t)]), tuple(v[min(int(t) + 1, n0 - 1)]), t - int(t)) for t in ts]
                  for k, v in c["rot"].items()}
    if "foot_shift" in c:
        out["foot_shift"] = {k: [tuple(lerp([(s[0], s[1], 0.0) for s in v], t)[:2]) for t in ts]
                             for k, v in c["foot_shift"].items()}
    out["contacts"] = M.contacts(out)
    return out


# ---------------------------------------------------------------- the turn

def _ramp(track, g, cx):
    """A track (points, entry frame toward -y) with each frame's step scaled: across (x) by g[i] * cx, along (y) by
    g[i]; heights kept. A planted foot doesn't step, so it stays planted; a swing gets shorter."""
    out = [tuple(track[0])]
    for i in range(1, len(track)):
        d = M.vsub(track[i], track[i - 1])
        o = out[-1]
        out.append((o[0] + d[0] * g[i] * cx, o[1] + d[1] * g[i], track[i][2]))
    return out


def turn180(turn, lateral=0.08, slow=0.45, deg=180.0):
    """Half a turn from a captured quarter turn (see the module's notes): from the heel strike before it turns to the
    same foot's strike after, each frame turned on by as much again as the capture has turned so far (smoothed, so
    the gait's own sway stays), each track's steps turned with it (a planted foot doesn't step: it stays put and
    pivots), then every step scaled by a ramp, 1 at both ends (the walk's pace at the joins) down to `slow` at the
    apex, and across so the way back lands `lateral` beside the way in (signed, in the entry frame: + is her +x).
    Returned entering toward -y at (0, 0). Notes: degrees turned, how deep it reaches past its entry, its frames."""
    yaw = _unwrap([_yaw(q) for q in turn["rot"]["pelvis"]])
    tot = yaw[-1] - yaw[0]
    a = next(i for i in range(len(yaw)) if abs(yaw[i] - yaw[0]) > 0.08 * abs(tot))
    z = next(i for i in range(len(yaw)) if abs(yaw[i] - yaw[0]) > 0.92 * abs(tot))
    side = "l" if strikes(turn, "l") else "r"
    st = strikes(turn, side)
    s0 = max([i for i in st if i <= a] or [st[0]])
    s1 = min([i for i in st if i >= z] or [st[-1]])
    q = cut(turn, s0, s1 + 1)
    q = move(q, -travel(q, 0, min(len(q["hips"]) - 1, 6)), 0, (0.0, 0.0))
    n = len(q["hips"])
    yq = _unwrap([_yaw(r) for r in q["rot"]["pelvis"]])
    k = 6
    ys = [sum(yq[max(0, i - k):i + k + 1]) / len(yq[max(0, i - k):i + k + 1]) for i in range(n)]
    turned = ys[-1] - ys[0]
    gain = deg / abs(turned) - 1.0
    e = [(ys[i] - ys[0]) * gain for i in range(n)]
    e = [x - e[0] for x in e]
    g = [1.0 - (1.0 - slow) * math.sin(math.pi * i / max(1, n - 1)) ** 2 for i in range(n)]
    R = [M.qaxis(M.UP, x) for x in e]

    def steps(track):
        """The track's steps, each turned by that frame's extra turn."""
        return [(0.0, 0.0, 0.0)] + [M.qrot(R[i], M.vsub(track[i], track[i - 1])) for i in range(1, n)]
    dh = steps(q["hips"])
    raw = sum(d[0] * g[i] for i, d in enumerate(dh))
    cx = lateral / raw if abs(raw) > 1e-6 else 0.0

    def build(track, d):
        out = [tuple(track[0])]
        for i in range(1, n):
            o = out[-1]
            out.append((o[0] + d[i][0] * g[i] * cx, o[1] + d[i][1] * g[i], track[i][2]))
        return out
    hips = build(q["hips"], dh)
    feet = {nm: build(v, steps(v)) for nm, v in q["feet"].items()}
    # where retarget's FK would put each heel (the hips plus the turned leg) against where it should be: the shift
    shift = {}
    for x in "lr":
        hn = f"heel_{x}"
        fk = [M.vadd(hips[i], M.qrot(R[i], M.vsub(q["feet"][hn][i], q["hips"][i]))) for i in range(n)]
        shift[x] = [(feet[hn][i][0] - fk[i][0], feet[hn][i][1] - fk[i][1]) for i in range(n)]
    out = {kk: v for kk, v in q.items() if kk not in ("hips", "rot", "feet", "contacts", "foot_shift", "curl")}
    out.update(frames=n, hips=hips, feet=feet, foot_shift=shift,
               rot={nm: [M.qmul(R[i], tuple(v[i])) for i in range(n)] for nm, v in q["rot"].items()})
    out["contacts"] = M.contacts(out)
    depth = -(min(p[1] for p in hips) - hips[0][1])
    return out, {"turned_deg": round(math.copysign(deg, turned), 1), "captured_deg": round(turned, 1),
                 "lateral_m": round(lateral, 3), "depth_m": round(depth, 3), "frames": n, "entry_foot": side,
                 "slowest": slow}


# ---------------------------------------------------------------- the walk along the path

def _walk_long(walk, metres, side="l", blend=6):
    """The walk looped at the same foot's heel strike until it covers `metres` (and a stride more)."""
    out = walk
    first = strikes(walk, side)[0]
    while math.dist(out["hips"][0][:2], out["hips"][-1][:2]) < metres + 1.5:
        st = [i for i in strikes(out, side) if i < len(out["hips"]) - blend - 1]
        out = join(out, walk, st[-1], first, blend)
    return out


def cross_limit(c, margin=0.0, walking=0.45):
    """A catwalk crosses to the midline, not past it: wherever she walks (smoothed speed over `walking` m/s), each
    heel's stance is moved out to `margin` on its own side of her line of travel; a swing takes the shift between the
    stances either side. Adds to foot_shift; returns the worst crossing removed, cm."""
    n, fps = len(c["hips"]), c["fps"]
    k = fps // 2
    sm = []
    for i in range(n):
        a, b = max(0, i - k), min(n, i + k + 1)
        sm.append((sum(c["hips"][j][0] for j in range(a, b)) / (b - a), sum(c["hips"][j][1] for j in range(a, b)) / (b - a)))
    shift = {s: list(v) for s, v in (c.get("foot_shift") or _zero_shift(n)).items()}
    worst = 0.0
    for side, sign in (("l", 1.0), ("r", -1.0)):
        heel = c["contacts"].get(f"heel_{side}", "0" * n)
        add = [None] * n
        for r0, r1 in M._runs([int(x) for x in heel]):
            i = (r0 + r1) // 2
            a, b = max(0, i - 4), min(n - 1, i + 4)
            dx, dy = sm[b][0] - sm[a][0], sm[b][1] - sm[a][1]
            dist = math.hypot(dx, dy)
            if b == a or dist * fps / (b - a) < walking:
                continue
            left = (-dy / dist, dx / dist)       # her left for travel (dx, dy), z up
            p = c["feet"][f"heel_{side}"][i]
            off = ((p[0] + shift[side][i][0] - sm[i][0]) * left[0] + (p[1] + shift[side][i][1] - sm[i][1]) * left[1]) * sign
            need = max(0.0, margin - off)
            worst = max(worst, need)
            for j in range(r0, r1):
                add[j] = (left[0] * need * sign, left[1] * need * sign)
        known = [i for i in range(n) if add[i] is not None]
        if not known:
            continue
        for i in range(n):
            if add[i] is None:
                lo = max((j for j in known if j < i), default=None)
                hi = min((j for j in known if j > i), default=None)
                if lo is None or hi is None:
                    add[i] = (0.0, 0.0)          # into and out of the turns: no shift
                else:
                    u = (i - lo) / (hi - lo)
                    add[i] = (add[lo][0] + (add[hi][0] - add[lo][0]) * u, add[lo][1] + (add[hi][1] - add[lo][1]) * u)
        shift[side] = [(shift[side][i][0] + add[i][0], shift[side][i][1] + add[i][1]) for i in range(n)]
    c["foot_shift"] = shift
    return round(100 * worst, 1)


def ankles_apart(c, gap=0.12, smooth=3):
    """No shins through each other in a turn: wherever the heels (with foot_shift) come closer than `gap` across the
    floor, the foot in the air is moved away from the planted one by the shortfall, eased in and out over `smooth`
    frames; a planted foot is never moved, so nothing slides. Adds to foot_shift; returns the worst shortfall, cm."""
    n = len(c["hips"])
    shift = {s: list(v) for s, v in (c.get("foot_shift") or _zero_shift(n)).items()}
    down = {s: [c["contacts"].get(f"heel_{s}", "0" * n)[i] == "1" or c["contacts"].get(f"toe_{s}", "0" * n)[i] == "1"
                for i in range(n)] for s in "lr"}
    want = {s: [(0.0, 0.0)] * n for s in "lr"}
    worst = 0.0
    for i in range(n):
        pl = [c["feet"]["heel_l"][i][k] + shift["l"][i][k] for k in (0, 1)]
        pr = [c["feet"]["heel_r"][i][k] + shift["r"][i][k] for k in (0, 1)]
        dx, dy = pl[0] - pr[0], pl[1] - pr[1]
        d = math.hypot(dx, dy)
        need = gap - d
        if need <= 0 or (down["l"][i] and down["r"][i]):
            continue
        worst = max(worst, need)
        u = (dx / d, dy / d) if d > 1e-6 else (1.0, 0.0)
        if not down["l"][i] and not down["r"][i]:       # both in the air: half each
            want["l"][i] = (u[0] * need / 2, u[1] * need / 2)
            want["r"][i] = (-u[0] * need / 2, -u[1] * need / 2)
        elif not down["l"][i]:
            want["l"][i] = (u[0] * need, u[1] * need)
        else:
            want["r"][i] = (-u[0] * need, -u[1] * need)
    for s in "lr":
        for i in range(n):
            if down[s][i]:
                continue
            # the largest push near this frame, faded by distance, so the foot moves out and back smoothly
            best = (0.0, 0.0)
            for j in range(max(0, i - smooth), min(n, i + smooth + 1)):
                w = 1.0 - abs(i - j) / (smooth + 1)
                v = (want[s][j][0] * w, want[s][j][1] * w)
                if math.hypot(*v) > math.hypot(*best):
                    best = v
            shift[s][i] = (shift[s][i][0] + best[0], shift[s][i][1] + best[1])
    c["foot_shift"] = shift
    return round(100 * worst, 1)


def stretch(c, start, d, f):
    """From frame `start` on, every step along direction d lengthened by f (across kept): hips and feet each by their
    own steps, so a planted foot stays planted; the feet's extra goes to foot_shift for clean_feet's IK."""
    n = len(c["hips"])
    o = c["hips"][start]

    def sp(p):
        a = (p[0] - o[0]) * d[0] + (p[1] - o[1]) * d[1]
        return (p[0] + (f - 1) * a * d[0], p[1] + (f - 1) * a * d[1], p[2])
    out = dict(c)
    out["hips"] = c["hips"][:start] + [sp(p) for p in c["hips"][start:]]
    out["feet"] = {k: v[:start] + [sp(p) for p in v[start:]] for k, v in c["feet"].items()}
    base = c.get("foot_shift") or _zero_shift(n)
    out["foot_shift"] = {x: base[x][:start] + [
        (base[x][i][0] + (out["feet"][f"heel_{x}"][i][0] - c["feet"][f"heel_{x}"][i][0]) - (out["hips"][i][0] - c["hips"][i][0]),
         base[x][i][1] + (out["feet"][f"heel_{x}"][i][1] - c["feet"][f"heel_{x}"][i][1]) - (out["hips"][i][1] - c["hips"][i][1]))
        for i in range(start, n)] for x in "lr"}
    return out


def follow(walk, turn, pl, seconds, scale=1.0, lateral=0.08, blend=6):
    """Back and forth along the plan's waypoints for `seconds` (see the module's notes). Returns (clip, notes)."""
    fps = walk["fps"]
    want = int(round(seconds * fps))
    ends = [to_take(*w) for w in pl["waypoints"]]
    ends = [(p[0] / scale, p[1] / scale) for p in ends]
    r = pl["room"]
    # turn toward the room, away from the nearer long wall; in the take, house -z (the glass wall) is +y
    glass_near = pl["line_z"] - r["z"][0] < r["z"][1] - pl["line_z"]
    room_dir = (0.0, -1.0) if glass_near else (0.0, 1.0)
    T0, tn = turn180(turn, lateral=lateral / scale)
    notes = {"turn": tn, "legs": [], "seconds": seconds}
    leg_m = math.dist(*ends)
    walk_long = _walk_long(walk, leg_m, "l", blend)
    out, k = None, 0
    while True:
        here, there = ends[k % 2], ends[(k + 1) % 2]
        if out is not None:
            here = tuple(out["hips"][-1][:2])
        d = ((there[0] - here[0]), (there[1] - here[1]))
        L = math.hypot(*d)
        d = (d[0] / L, d[1] / L)
        heading = math.degrees(math.atan2(d[0], -d[1]))
        if out is None:
            jb = 0
            out = move(walk_long, heading - travel(walk_long), 0, here)
            start = 0
        else:
            st = [i for i in strikes(out, "l") if i >= len(out["hips"]) - 3 * blend - 2]
            ja = st[0] if st else len(out["hips"]) - blend - 1
            w = move(walk_long, heading - travel(walk_long), 0, here)
            jb = strikes(w, "l")[0]
            out = join(out, w, ja, jb, blend)
            start = ja
        # the turn: toward the room. In the turn's entry frame (toward -y) her +x is her left; which side is the room?
        left = (-d[1], d[0])
        to_room_is_left = left[0] * room_dir[0] + left[1] * room_dir[1] > 0
        T, tnk = turn180(turn, lateral=(lateral if to_room_is_left else -lateral) / scale)
        entry = 0                                  # turn180 starts on its entry foot's heel strike
        depth = tnk["depth_m"]
        prog = [(p[0] - here[0]) * d[0] + (p[1] - here[1]) * d[1] for p in out["hips"]]
        cands = [i for i in strikes(out, tnk["entry_foot"]) if i > start + fps // 2]
        if not cands:
            break
        # the strike to leave from: the one whose leg, its strides stretched by f (0.85..1.2), puts the turn's far point
        # on the waypoint
        p0 = prog[start]
        need = L - depth - p0
        fits = [(abs(math.log(need / (prog[i] - p0))), i) for i in cands if prog[i] - p0 > 0.5 and need > 0.5]
        if not fits:
            break
        ok = [(e, i) for e, i in fits if 0.85 <= need / (prog[i] - p0) <= 1.2]
        _, j = min(ok or fits)
        f = min(1.2, max(0.85, need / (prog[j] - p0)))
        out = stretch(out, start, d, f)
        prog = [(p[0] - here[0]) * d[0] + (p[1] - here[1]) * d[1] for p in out["hips"]]
        T = move(T, heading - travel(T, 0, min(8, len(T["hips"]) - 1)), entry, out["hips"][j][:2])
        notes["legs"].append({"from": [round(here[0] * scale, 2), round(here[1] * scale, 2)], "strides_x": round(f, 3),
                              "turn_far_m": round((prog[j] + depth) * scale, 2), "leg_m": round(L * scale, 2),
                              "short_by_m": round((L - prog[j] - depth) * scale, 2),
                              "turn": "left" if to_room_is_left else "right"})
        out = join(out, T, j, entry, blend)
        k += 1
        if len(out["hips"]) >= want + fps:
            break
    if len(out["hips"]) < want:      # the walk out of the last turn, for the time that is left
        here, there = tuple(out["hips"][-1][:2]), ends[k % 2]
        d = (there[0] - here[0], there[1] - here[1]); L = math.hypot(*d); d = (d[0] / L, d[1] / L)
        w = move(walk_long, math.degrees(math.atan2(d[0], -d[1])) - travel(walk_long), 0, here)
        st = [i for i in strikes(out, "l") if i >= len(out["hips"]) - 3 * blend - 2]
        out = join(out, w, st[0] if st else len(out["hips"]) - blend - 1, strikes(w, "l")[0], blend)
    out = cut(out, 0, min(want, len(out["hips"])))
    out["contacts"] = M.contacts(out)
    notes["crossing_removed_cm"] = cross_limit(out)
    notes["ankles_apart_cm"] = ankles_apart(out)
    out["frames"] = len(out["hips"])
    out["id"] = f"path:{walk.get('id', 'walk')}+{turn.get('id', 'turn')}"
    out["path"] = {"waypoints": pl["waypoints"], "line_z": pl["line_z"], "scale": scale}
    return json.loads(json.dumps(M.pack(out))), notes   # lists, as check_clip and a file want them
