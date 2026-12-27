"""Acted shots on the Performer's skeleton, hand-keyed and solved here, standard library only (Blender runs it too).

The owner, 2026-12-27: "Make a try-on haul with Elin in the house, sitting on the sofa... talking about a dress...
putting the dress on... catwalk... only render the paper model." A capture library has walks; it has no one sitting on
a sofa talking about a dress. So a shot here is a few key poses in the body's own space (where the hips are, where each
hand is and which way its palm faces, where the head looks), splined through, solved per frame with two-bone IK on the
target skeleton, and then given the same `humanize` every capture gets (docs/motion.md: more human than human), plus
small seeded drift so nothing is ever still. The face talks from `talk_face`, a seeded speech rhythm of ARKit shapes.

Space: Blender's world, as motion_lib's target space: z up, she faces -y, her left is +x, metres.
"""
import math, random

from motion_lib import (Target, _fill, _palm, add_head, humanize, qarc, qaxis, qconj, qfrommat, qmul, qnorm, qrot,
                        qslerp, two_bone, vadd, vcross, vdot, vlen, vnorm, vscale, vsub, ELBOW_MAX, KNEE_MAX)

SEAT_H = 0.45            # the sofa's seat, its top, metres
SEAT_SINK = 0.025        # how far a cushion gives under her
FINGERS = ("index", "middle", "ring", "pinky", "thumb")


# ── splines and drift ───────────────────────────────────────────────────────────────────────────────────────────────
def _lerp(a, b, u):
    return tuple(x + (y - x) * u for x, y in zip(a, b)) if isinstance(a, tuple) else a + (b - a) * u


def spline(keys, t):
    """keys [(time, value[, "hold"])] (value a number or a tuple) → the value at t: a cubic through every key (Catmull-Rom
    tangents for uneven times; zero at the ends and at a "hold"), held flat before the first and after the last."""
    if t <= keys[0][0]:
        return keys[0][1]
    if t >= keys[-1][0]:
        return keys[-1][1]
    i = max(j for j in range(len(keys) - 1) if keys[j][0] <= t)
    (t0, p0, *f0), (t1, p1, *f1) = keys[i], keys[i + 1]
    h = t1 - t0
    u = (t - t0) / h

    def tangent(j, flag):
        if flag or j == 0 or j == len(keys) - 1:
            return None
        ta, pa = keys[j - 1][0], keys[j - 1][1]
        tb, pb = keys[j + 1][0], keys[j + 1][1]
        if isinstance(pa, tuple):
            return tuple((y - x) / (tb - ta) for x, y in zip(pa, pb))
        return (pb - pa) / (tb - ta)
    m0, m1 = tangent(i, bool(f0)), tangent(i + 1, bool(f1))
    h00, h10, h01, h11 = 2 * u ** 3 - 3 * u ** 2 + 1, u ** 3 - 2 * u ** 2 + u, -2 * u ** 3 + 3 * u ** 2, u ** 3 - u ** 2
    if isinstance(p0, tuple):
        z = tuple(0.0 for _ in p0)
        m0, m1 = m0 or z, m1 or z
        return tuple(h00 * a + h10 * h * c + h01 * b + h11 * h * d for a, b, c, d in zip(p0, p1, m0, m1))
    return h00 * p0 + h10 * h * (m0 or 0.0) + h01 * p1 + h11 * h * (m1 or 0.0)


class Drift:
    """Smooth seeded noise in -1..1 (value noise, eased), `rate` changes a second: the body never quite still."""

    def __init__(self, seed, rate):
        r = random.Random(seed)
        self.v = [r.uniform(-1, 1) for _ in range(512)]
        self.rate = rate

    def __call__(self, t):
        x = t * self.rate
        i = int(math.floor(x))
        u = x - i
        u = u * u * (3 - 2 * u)
        return self.v[i % 512] * (1 - u) + self.v[(i + 1) % 512] * u


# ── posing one frame ────────────────────────────────────────────────────────────────────────────────────────────────
def body_q(yaw=0.0, pitch=0.0, roll=0.0):
    """A turn in her own frame: yaw + to her left, pitch + leaning back (chin up), roll + toward her right shoulder."""
    return qnorm(qmul(qmul(qaxis((0, 0, 1), yaw), qaxis((1, 0, 0), -pitch)), qaxis((0, 1, 0), roll)))


def frame_q(d0, n0, d1, n1):
    """The rotation taking the frame (direction d0, normal n0) onto (d1, n1); the normals are squared to the directions."""
    def basis(d, n):
        d = vnorm(d)
        n = vnorm(vsub(n, vscale(d, vdot(n, d))))
        return d, n, vcross(d, n)
    a, b = basis(d0, n0), basis(d1, n1)
    m = [[sum(b[k][i] * a[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
    return qfrommat(m)


def _twist(q, axis):
    """The angle (degrees) of q's twist about a unit axis (swing-twist)."""
    return math.degrees(2 * math.atan2(vdot(q[1:], axis), q[0]))


def _refill(t, W, keep):
    """Every bone not in `keep` takes its rest pose under its parent again (after a parent moved)."""
    for n in t.order:
        if n in keep:
            continue
        p = t.rest[n]["parent"]
        if p is not None:
            W[n] = qmul(W[p], qmul(qconj(t.R[p]), t.R[n]))


def solve(t, P):
    """One frame from a pose P → ({bone: world rotation}, pelvis head). P holds:
      hips (x, y, z): the middle of the two hip joints; pelvis (yaw, pitch, roll); spine (yaw, pitch, roll), shared
      over spine_01..03; look (x, y, z) a point the head turns to, plus head (yaw, pitch, roll) on top;
      feet {l, r: (x, y[, z])} ankles (z defaults to standing ankle height), foot_yaw {l, r}, knee (x, y, z) pole;
      hands {l, r: {at, dir, palm, elbow}}: palm centre, the hand's direction, its palm's facing, an elbow pole."""
    W = {}
    keep = set()
    Cp = body_q(*P.get("pelvis", (0, 0, 0)))
    W["pelvis"] = qmul(Cp, t.R["pelvis"])
    keep.add("pelvis")
    sy, sp, sr = P.get("spine", (0, 0, 0))
    C = Cp
    for b, k in (("spine_01", 0.3), ("spine_02", 0.35), ("spine_03", 0.35)):
        C = qmul(C, body_q(k * sy, k * sp, k * sr))
        W[b] = qmul(C, t.R[b])
        keep.add(b)
    _fill(t, W)
    # where the pelvis's head goes so the hip joints' middle lands on P["hips"]
    off = vsub(t.hipmid, t.head["pelvis"])
    pelvis_head = vsub(P["hips"], qrot(Cp, off))
    H = t.fk(W, pelvis_head)
    # the head turns to the look point (yaw and pitch in the chest's frame), shared with the neck, plus any turn on top
    hy, hp, hr = P.get("head", (0, 0, 0))
    if P.get("look") is not None:
        eye = vadd(H["head"], qrot(C, (0.0, -0.09, 0.07)))
        f = qrot(qconj(C), vsub(P["look"], eye))
        hy += math.degrees(math.atan2(f[0], -f[1]))
        hp += math.degrees(math.atan2(f[2], math.hypot(f[0], f[1])))
    hy, hp, hr = max(-65, min(65, hy)), max(-40, min(32, hp)), max(-20, min(20, hr))
    W["neck_01"] = qmul(qmul(C, body_q(0.4 * hy, 0.4 * hp, 0.4 * hr)), t.R["neck_01"])
    W["head"] = qmul(qmul(C, body_q(hy, hp, hr)), t.R["head"])
    keep |= {"neck_01", "head"}
    _refill(t, W, keep)
    H = t.fk(W, pelvis_head)
    # legs: ankles to their targets, knees toward the pole, feet flat and turned
    fwd = qrot(Cp, (0, -1, 0))
    for s in "lr":
        th, ca, fo = f"thigh_{s}", f"calf_{s}", f"foot_{s}"
        ft = P["feet"][s]
        target = (ft[0], ft[1], ft[2] if len(ft) > 2 else t.head[fo][2])
        a = vlen(vsub(t.head[ca], t.head[th]))
        b = vlen(vsub(t.head[fo], t.head[ca]))
        pole = P.get("knee") or vadd(fwd, (0, 0, 0.1))
        knee, ankle = two_bone(H[th], H[ca], H[fo], target, a, b, pole, KNEE_MAX)
        W[th] = qnorm(qmul(qarc(vsub(H[ca], H[th]), vsub(knee, H[th])), W[th]))
        _refill(t, W, keep | {th})
        H = t.fk(W, pelvis_head)
        W[ca] = qnorm(qmul(qarc(vsub(H[fo], H[ca]), vsub(ankle, H[ca])), W[ca]))
        yaw = P.get("foot_yaw", {}).get(s, 0.0) + (P.get("pelvis", (0, 0, 0))[0] if P.get("feet_follow") else 0.0)
        W[fo] = qmul(qaxis((0, 0, 1), yaw), qmul(qaxis((1, 0, 0), -P.get("toe", {}).get(s, 0.0)), t.R[fo]))
        keep |= {th, ca, fo}
        _refill(t, W, keep)
        H = t.fk(W, pelvis_head)
    # arms: the palm centre to its point, the elbow toward its pole, the hand turned, half the hand's twist in the forearm
    for s, sign in (("l", 1), ("r", -1)):
        hs = P.get("hands", {}).get(s)
        if not hs:
            continue
        ua, la, ha = f"upperarm_{s}", f"lowerarm_{s}", f"hand_{s}"
        d = vnorm(hs["dir"])
        n = vnorm(hs["palm"])
        n = vnorm(vsub(n, vscale(d, vdot(n, d))))
        lp = 0.5 * vlen(vsub(t.head[f"middle_01_{s}"], t.head[ha]))
        wrist = vsub(hs["at"], vscale(d, lp))
        a = vlen(vsub(t.head[la], t.head[ua]))
        b = vlen(vsub(t.head[ha], t.head[la]))
        pole = hs.get("elbow") or qrot(C, (sign * 0.6, 0.5, -1.0))
        elbow, reached = two_bone(H[ua], H[la], H[ha], wrist, a, b, pole, ELBOW_MAX)
        W[ua] = qnorm(qmul(qarc(vsub(H[la], H[ua]), vsub(elbow, H[ua])), W[ua]))
        _refill(t, W, keep | {ua})
        H = t.fk(W, pelvis_head)
        W[la] = qnorm(qmul(qarc(vsub(H[ha], H[la]), vsub(reached, H[la])), W[la]))
        _refill(t, W, keep | {ua, la})
        Rrest = {k: t.R[k] for k in t.R}
        d0, n0 = _palm(t, Rrest, s)
        Wh = qmul(frame_q(d0, n0, d, n), t.R[ha])
        default = qmul(W[la], qmul(qconj(t.R[la]), t.R[ha]))
        fa = vnorm(vsub(reached, elbow))
        tw = _twist(qmul(Wh, qconj(default)), fa)
        W[la] = qnorm(qmul(qaxis(fa, 0.5 * tw), W[la]))
        W[ha] = Wh
        keep |= {ua, la, ha}
        _refill(t, W, keep)
        H = t.fk(W, pelvis_head)
    return W, pelvis_head


# ── hands ───────────────────────────────────────────────────────────────────────────────────────────────────────────
# each finger's three joints, degrees of curl toward the palm (thumb: its own curl axis)
HAND_SHAPES = {
    "open": {"index": (2, 3, 2), "middle": (3, 3, 2), "ring": (4, 4, 2), "pinky": (5, 5, 3), "thumb": (0, 0, 0)},
    "touch": {"index": (6, 8, 5), "middle": (8, 10, 6), "ring": (10, 12, 7), "pinky": (12, 14, 8), "thumb": (4, 4, 2)},
    "point": {"index": (2, 2, 1), "middle": (55, 75, 40), "ring": (62, 78, 42), "pinky": (66, 78, 44), "thumb": (22, 26, 12)},
    "grip": {"index": (48, 62, 38), "middle": (55, 68, 40), "ring": (58, 68, 40), "pinky": (60, 70, 40), "thumb": (24, 22, 14)},
    "pinch": {"index": (38, 48, 30), "middle": (30, 42, 26), "ring": (34, 44, 26), "pinky": (38, 46, 28), "thumb": (30, 26, 18)},
}


def hand_shape(t, W, side, shape, w=1.0):
    """The fingers toward a named shape (HAND_SHAPES), blended by w over whatever they were (humanize's relaxed curl)."""
    if not shape or shape == "relax" or w <= 0:
        return
    sh = HAND_SHAPES[shape]
    for n in t.order:
        parts = n.split("_")
        if len(parts) != 3 or parts[2] != side or parts[0] not in sh:
            continue
        k = int(parts[1]) - 1
        p = t.rest[n]["parent"]
        rel = qmul(qconj(t.R[p]), t.R[n])
        axis_rest = qrot(t.R[n], (1, 0, 0))
        want = qmul(rel, qmul(qconj(t.R[n]), qmul(qaxis(axis_rest, sh[parts[0]][k]), t.R[n])))
        have = qmul(qconj(W[p]), W[n])
        W[n] = qnorm(qmul(W[p], qslerp(have, want, min(1.0, w))))


# ── the talking face ────────────────────────────────────────────────────────────────────────────────────────────────
# a syllable's mouth: (jawOpen, mouthClose, mouthFunnel, mouthPucker, stretch, lowerDown, upperUp, press, rollLower)
VISEMES = {
    "a": (0.42, 0.0, 0.0, 0.0, 0.05, 0.25, 0.08, 0.0, 0.0),    # open vowels
    "e": (0.22, 0.0, 0.0, 0.0, 0.28, 0.12, 0.10, 0.0, 0.0),    # e, i
    "o": (0.24, 0.0, 0.38, 0.22, 0.0, 0.05, 0.0, 0.0, 0.0),    # o
    "u": (0.12, 0.0, 0.25, 0.48, 0.0, 0.0, 0.0, 0.0, 0.0),     # u, w
    "m": (0.04, 0.42, 0.0, 0.0, 0.0, 0.0, 0.0, 0.32, 0.0),     # m, b, p
    "f": (0.10, 0.0, 0.0, 0.0, 0.08, 0.0, 0.18, 0.0, 0.30),    # f, v
    "s": (0.10, 0.0, 0.0, 0.0, 0.20, 0.05, 0.05, 0.0, 0.0),    # s, t, d, n
}
V_UNITS = ("jawOpen", "mouthClose", "mouthFunnel", "mouthPucker", "mouthStretch", "mouthLowerDown", "mouthUpperUp",
           "mouthPress", "mouthRollLower")
V_MIX = ("a", "a", "e", "e", "e", "o", "u", "m", "f", "s", "s", "s")   # roughly how often each comes up in speech


def talk_face(seconds, fps, seed=0, speech=(), looks=(), smile=0.22, blink_every=(2.6, 4.2)):
    """A talking face, deterministic for a seed: {frame (from 1): {ARKit unit: weight}} and {frame: [yaw, pitch, roll]}
    head motion to add. `speech` is [(start s, end s)] phrases (syllables ~4.5 a second, a stress or two each: a brow lift
    and a small nod); between phrases the mouth rests in a smile; blinks every 2.6–4.2 s and often at a phrase's end;
    `looks` [(start, end, down 0..1)] turn the eyes down (at the dress). Every amount stays inside natural speech."""
    rng = random.Random(seed)
    n = int(round(seconds * fps))
    units = {}

    def add(u, f, v):
        units.setdefault(u, [0.0] * n)[f] += v
    sylls, stresses = [], []
    for a, b in speech:
        t = a
        while t < b - 0.08:
            d = rng.uniform(0.15, 0.27)
            v = VISEMES[rng.choice(V_MIX)]
            amp = rng.uniform(0.75, 1.05)
            sylls.append((t, min(d, b - t), v, amp))
            t += d
        for _ in range(1 + (b - a > 1.6)):
            stresses.append(rng.uniform(a + 0.1, max(a + 0.15, b - 0.3)))
    for t0, d, v, amp in sylls:
        stress = any(abs(t0 - s) < 0.14 for s in stresses)
        k = amp * (1.3 if stress else 1.0)
        for f in range(max(0, int((t0 - 0.06) * fps)), min(n, int((t0 + d + 0.1) * fps) + 1)):
            u = ((f / fps) - (t0 - 0.06)) / (d + 0.16)
            if 0 <= u <= 1:
                w = math.sin(math.pi * u) ** 1.5 * k
                for name, val in zip(V_UNITS, v):
                    if not val:
                        continue
                    if name in ("mouthStretch", "mouthLowerDown", "mouthUpperUp", "mouthPress"):
                        add(name + "Left", f, val * w * rng.uniform(0.92, 1.0))
                        add(name + "Right", f, val * w * rng.uniform(0.92, 1.0))
                    else:
                        add(name, f, val * w)
    talking = [any(a - 0.05 <= f / fps <= b + 0.05 for a, b in speech) for f in range(n)]
    sm = Drift(seed + 11, 0.7)
    for f in range(n):
        t = f / fps
        base = smile * (0.75 if talking[f] else 1.25) * (1 + 0.15 * sm(t))
        add("mouthSmileLeft", f, base * 1.06)
        add("mouthSmileRight", f, base)
        add("cheekSquintLeft", f, 0.35 * base)
        add("cheekSquintRight", f, 0.3 * base)
    for s in stresses:                                     # brows lift on a stress
        for f in range(max(0, int((s - 0.2) * fps)), min(n, int((s + 0.45) * fps))):
            u = (f / fps - (s - 0.2)) / 0.65
            w = math.sin(math.pi * u) * rng.uniform(0.85, 1.0)
            add("browInnerUp", f, 0.28 * w)
            add("browOuterUpLeft", f, 0.22 * w)
            add("browOuterUpRight", f, 0.2 * w)
    for a, b, down in looks:
        for f in range(n):
            t = f / fps
            w = max(0.0, min(1.0, (t - a) / 0.15, (b - t) / 0.15))
            if w > 0:
                for side in ("Left", "Right"):
                    add("eyeLookDown" + side, f, 0.55 * down * w)
                    add("eyeBlink" + side, f, 0.18 * down * w)   # eyelids follow a look down
    t = rng.uniform(0.4, 1.0)
    ends = [b for _, b in speech]
    blinks = []
    while t < seconds - 0.15:
        e = next((x for x in ends if t - 0.6 < x < t + 0.3), None)
        tb = e + 0.05 if e is not None and rng.random() < 0.6 else t
        blinks.append(tb)
        t = tb + rng.uniform(*blink_every)
    for tb in blinks:
        for f in range(max(0, int((tb - 0.06) * fps)), min(n, int((tb + 0.2) * fps) + 1)):
            u = (f / fps - tb)
            w = max(0.0, 1 - abs(u - 0.03) / 0.11) if u < 0.14 else 0.0
            for side in ("Left", "Right"):
                add("eyeBlink" + side, f, min(1.0, w * 1.1))
    keys = {}
    for f in range(n):
        keys[f + 1] = {u: round(min(1.0, max(0.0, v[f])), 4) for u, v in units.items() if v[f] > 0.002}
    # head: slow drift while she talks, a small nod on each stress
    hy, hp, hr = Drift(seed + 21, 0.35), Drift(seed + 22, 0.5), Drift(seed + 23, 0.3)
    head = {}
    for f in range(n):
        t = f / fps
        live = 1.0 if talking[f] else 0.5
        nod = sum(-3.5 * math.sin(math.pi * (t - s) / 0.42) for s in stresses if 0 <= t - s <= 0.42)
        head[f + 1] = [round(2.6 * live * hy(t), 3), round(1.6 * live * hp(t) + nod, 3), round(1.8 * live * hr(t), 3)]
    return keys, head, {"syllables": len(sylls), "stresses": len(stresses), "blinks": len(blinks)}


# ── the room and the sitting pose ───────────────────────────────────────────────────────────────────────────────────
def measures(t):
    """What a shot needs to know about this body."""
    hz = t.hipmid[2]
    a = vlen(vsub(t.head["calf_l"], t.head["thigh_l"]))
    b = vlen(vsub(t.head["foot_l"], t.head["calf_l"]))
    return {"hip_z": hz, "thigh": a, "calf": b, "ankle_z": t.ankle_h, "hip_w": abs(t.head["thigh_l"][0] - t.head["thigh_r"][0]),
            "shoulder_z": t.head["upperarm_l"][2], "head_z": t.head["head"][2], "leg": t.leg,
            "sit_hip": SEAT_H - SEAT_SINK + 0.1 * t.leg}


def sit_pose(t, lean=6.0):
    """Sitting relaxed on a seat SEAT_H high, hips at (0, 0): the hip joints 0.1 leg above the cushion as it gives, the
    pelvis rolled back, the chest near upright, knees a touch together, feet flat on the floor a little ahead of the
    knees. Returns the pose P (no hands) and the sofa it needs {seat_h, front_y, back_y}."""
    m = measures(t)
    hz = m["sit_hip"]
    kz = m["ankle_z"] + m["calf"] * 0.985
    reach = math.sqrt(max(0.0, m["thigh"] ** 2 - (kz - hz) ** 2))
    ay = -(reach + 0.07)
    P = {"hips": (0.0, 0.0, hz), "pelvis": (0.0, 14.0, 0.0), "spine": (0.0, -14.0 + lean, 0.0),
         "feet": {"l": (0.085, ay), "r": (-0.085, ay)}, "foot_yaw": {"l": 6.0, "r": -6.0},
         "knee": (0.0, -1.0, 0.25), "look": (0.0, -3.0, 1.05)}
    W, ph = solve(t, P)
    H = t.fk(W, ph)
    back = max(H["spine_02"][1] + 0.11, H["spine_03"][1] + 0.12, 0.13)
    return P, {"seat_h": SEAT_H, "front_y": -0.33, "back_y": back}


def haul_room(t):
    """The pavilion stand-in for the haul, in room metres (x across, glass at +1.8, the oak wall at -1.8; y back to
    front, the camera's side negative): the sofa (from the sitting pose on this body), the low table by the glass,
    where she sits and where her catwalk starts."""
    _, sofa = sit_pose(t)
    sit = (-0.55, 2.0)
    return {"sofa": {"x0": sit[0] - 1.3, "x1": sit[0] + 0.5, "front": sit[1] + sofa["front_y"],
                     "back": sit[1] + sofa["back_y"], "seat_h": sofa["seat_h"]},
            "table": {"x": 0.95, "y": 1.55, "w": 0.55, "d": 0.55, "h": 0.42},
            "sit": sit, "walk_start": (0.25, sit[1] - 0.75)}


# ── the haul's shots ────────────────────────────────────────────────────────────────────────────────────────────────
def _H(at, dir, palm, shape="relax", elbow=None):
    return {"at": at, "dir": dir, "palm": palm, "shape": shape, "elbow": elbow}


def _hands_at(keys, t):
    """Each hand's spec at t from its keys [(time, spec[, "hold"])]: positions splined, directions splined then
    normalised (evaluated 0.07 s late so the hand follows the arm), the shape from the nearest key, blended in 0.25 s."""
    out = {}
    for s, ks in keys.items():
        if not ks:
            continue
        def tr(field, lag=0.0):
            return spline([(k[0], tuple(k[1][field]), *k[2:]) for k in ks], t - lag)
        sh_prev = max((k for k in ks if k[0] <= t), key=lambda k: k[0], default=ks[0])
        sh_next = min((k for k in ks if k[0] > t), key=lambda k: k[0], default=None)
        shape, w = sh_prev[1]["shape"], 1.0
        if sh_next is not None and sh_next[1]["shape"] != shape and sh_next[0] - t < 0.25:
            shape, w = sh_next[1]["shape"], 1 - (sh_next[0] - t) / 0.25
            out[s + "_from"] = sh_prev[1]["shape"]
        elbows = [k for k in ks if k[1].get("elbow")]
        out[s] = {"at": tr("at"), "dir": tr("dir", 0.07), "palm": tr("palm", 0.07), "shape": shape, "w": w,
                  "elbow": spline([(k[0], tuple(k[1]["elbow"])) for k in elbows], t) if elbows else None}
    return out


def _sitting(t, P0, at_t, extra, hands, seed, live=1.0):
    """A pose at time at_t: the base pose, splined extras (spine, pelvis, head, look, hips), the hands, seeded drift."""
    P = dict(P0)
    for k, ks in extra.items():
        P[k] = spline(ks, at_t)
    hs = _hands_at(hands, at_t)
    dr = [Drift(seed + i, r) for i, r in enumerate((0.45, 0.4, 0.35, 0.6, 0.55, 0.5, 0.5))]
    x, y, z = P["hips"]
    P["hips"] = (x + 0.004 * live * dr[0](at_t), y + 0.004 * live * dr[1](at_t), z)
    sy, sp, sr = P.get("spine", (0, 0, 0))
    P["spine"] = (sy + 1.2 * live * dr[2](at_t), sp + 0.8 * live * dr[3](at_t), sr + 0.8 * live * dr[4](at_t))
    P["hands"] = {}
    for s in "lr":
        if s in hs:
            h = dict(hs[s])
            j = 0.004 * live
            h["at"] = vadd(h["at"], (j * dr[5](at_t + (s == "r") * 7), j * dr[6](at_t + (s == "r") * 3),
                                     j * dr[5](at_t + 13 + (s == "r") * 5)))
            P["hands"][s] = h
    return P, hs


def _finish(t, frames_P, fps, seed, notes, human_amounts=None):
    """Poses → frames: solved, humanized (breath, shoulders, uneven sides, relaxed hands; the head left as keyed), then
    each hand's shape over humanize's curl."""
    frames = []
    for P, _ in frames_P:
        W, ph = solve(t, P)
        frames.append({"rot": W, "pelvis": ph})
    amounts = {"head_level": 0.0, "head_counter": 0.0, "finger_lag": 0.15, **(human_amounts or {})}
    humanize(t, frames, fps, notes, seed=seed, amounts=amounts)
    for fr, (_, hs) in zip(frames, frames_P):
        for s in "lr":
            if s in hs:
                if s + "_from" in hs and hs[s]["w"] < 1:
                    hand_shape(t, fr["rot"], s, hs[s + "_from"], 1.0)
                hand_shape(t, fr["rot"], s, hs[s]["shape"], hs[s]["w"])
    return frames


def _cam(keys, fps, n):
    """Camera keys [(time, (x, y, z), look (x, y, z), lens)] → per frame [loc, look, lens], splined."""
    out = []
    for f in range(n):
        tt = f / fps
        out.append([spline([(k[0], k[1]) for k in keys], tt), spline([(k[0], k[2]) for k in keys], tt),
                    spline([(k[0], float(k[3])) for k in keys], tt)])
    return out


def shot_sit_talk(t, fps=24, seconds=7.0, seed=0):
    """Shot 1: on the sofa, the dress on its hanger in her left hand draped over her lap, talking to the camera about
    it: an open palm, pointing at it, feeling the fabric, a hand to her chest; looks down at it and back."""
    m = measures(t)
    P0, sofa = sit_pose(t)
    hz, sz = P0["hips"][2], P0["hips"][2] + (m["shoulder_z"] - m["hip_z"]) * 0.97
    lap = (0.0, -0.24, hz + 0.115)                      # on top of the thighs, over the dress
    cam_look = (0.0, -2.6, sz + 0.05)
    hold = _H((0.075, -0.30, sz - 0.12), (-0.25, -0.15, 1.0), (-1.0, -0.2, 0.0), "grip", (0.8, 0.3, -1.0))
    hold_up = _H((0.07, -0.33, sz - 0.04), (-0.25, -0.2, 1.0), (-1.0, -0.2, 0.0), "grip", (0.8, 0.3, -1.0))
    rest_r = _H((-0.13, -0.27, hz + 0.115), (0.15, -1.0, -0.25), (0.0, 0.1, -1.0), "touch")
    palm_up = _H((-0.2, -0.42, hz + 0.27), (-0.15, -1.0, 0.35), (0.1, -0.35, 1.0), "open")
    palm_up2 = _H((-0.22, -0.44, hz + 0.3), (-0.25, -1.0, 0.25), (0.2, -0.45, 1.0), "open")
    point = _H((-0.07, -0.42, hz + 0.24), (0.35, -0.55, -0.75), (0.75, 0.0, -0.3), "point")
    touch = _H((-0.03, -0.27, lap[2] + 0.02), (0.3, -1.0, -0.15), (0.0, 0.1, -1.0), "touch")
    touch2 = _H((0.0, -0.29, lap[2] + 0.015), (0.35, -1.0, -0.15), (0.0, 0.1, -1.0), "touch")
    chest = _H((-0.03, -0.17, sz - 0.12), (0.7, -0.15, 0.7), (0.15, 1.0, 0.0), "open")
    hands = {
        "l": [(0.0, hold), (2.5, hold, "hold"), (3.1, hold_up), (4.4, hold_up), (5.2, hold), (7.0, hold)],
        "r": [(0.0, rest_r), (1.0, rest_r, "hold"), (1.45, palm_up), (2.0, palm_up2), (2.45, point), (3.2, point, "hold"),
              (3.75, touch, "hold"), (4.15, touch2), (4.55, touch, "hold"), (5.3, chest), (6.2, chest, "hold"),
              (6.8, rest_r)],
    }
    down = (0.0, -0.3, hz + 0.05)
    extra = {"look": [(0.0, cam_look), (2.45, cam_look), (2.8, down), (3.35, down), (3.65, cam_look), (3.85, down),
                      (4.6, down), (4.95, cam_look), (7.0, cam_look)],
             "spine": [(0.0, P0["spine"]), (2.5, P0["spine"]), (3.1, (3.0, P0["spine"][1] - 5, 0.0)),
                       (4.6, (2.0, P0["spine"][1] - 6, 0.0)), (5.6, (0.0, P0["spine"][1] + 1, 1.5)), (7.0, P0["spine"])]}
    speech = [(0.35, 2.3), (2.6, 3.3), (3.75, 5.0), (5.35, 6.7)]
    looks = [(2.75, 3.45, 1.0), (3.85, 4.7, 1.0)]
    n = int(round(seconds * fps))
    keys, head, talk = talk_face(seconds, fps, seed, speech=speech, looks=looks)
    seq = [_sitting(t, P0, f / fps, extra, hands, seed) for f in range(n)]
    notes = {}
    frames = _finish(t, seq, fps, seed, notes)
    cam = _cam([(0.0, (0.08, -2.75, sz - 0.02), (0.0, 0.0, hz + 0.36), 50), (seconds, (0.0, -2.62, sz - 0.02),
                                                                         (0.0, 0.0, hz + 0.36), 50)], fps, n)
    return {"frames": frames, "keys": keys, "head": head, "camera": cam, "sofa": sofa, "origin": "sit",
            "dress": "held", "outfit": "casual", "notes": {**notes, "talk": talk}}


def _standing(t, x=0.0, y=0.0, turn=0.0):
    m = measures(t)
    return {"hips": (x, y, m["hip_z"] - 0.004), "pelvis": (turn, 1.0, 0.0), "spine": (0.0, -1.0, 0.0),
            "feet": {"l": (x + 0.1, y - 0.02), "r": (x - 0.1, y + 0.03)}, "foot_yaw": {"l": 8.0, "r": -12.0},
            "look": (0.0, -3.0, m["head_z"] - 0.05)}


def shot_stand_hold(t, fps=24, seconds=4.6, seed=0):
    """Shot 2: she stands up from the sofa, holds the dress up against herself on its hanger, looks down at it,
    smooths it down her front and turns side to side to see it."""
    m = measures(t)
    P0, sofa = sit_pose(t)
    fy = P0["feet"]["l"][1]
    S = _standing(t, 0.0, fy + 0.04)
    hz, sz = m["hip_z"], m["shoulder_z"]
    sit_hold = _H((0.075, -0.30, P0["hips"][2] + (sz - hz) * 0.97 - 0.12), (-0.25, -0.15, 1.0), (-1.0, -0.2, 0.0), "grip",
                  (0.8, 0.3, -1.0))
    y0 = S["hips"][1]
    neck = _H((0.03, y0 - 0.21, sz - 0.07), (-0.35, -0.2, 1.0), (-1.0, -0.15, 0.0), "grip", (0.9, 0.2, -1.0))
    knee_push = _H((-0.12, fy + 0.14, P0["hips"][2] + 0.1), (0.1, -1.0, -0.4), (0.0, 0.2, -1.0), "touch")
    waist = _H((-0.05, y0 - 0.16, hz + 0.12), (0.8, -0.3, -0.3), (0.0, 1.0, 0.0), "touch", (-1.0, 0.4, -0.6))
    hip = _H((-0.06, y0 - 0.17, hz - 0.08), (0.7, -0.3, -0.55), (0.0, 1.0, 0.0), "touch", (-1.0, 0.4, -0.6))
    side = _H((-0.2, y0 - 0.02, hz - 0.12), (0.0, -0.2, -1.0), (1.0, 0.0, 0.0), "relax")
    hands = {"l": [(0.0, sit_hold), (0.9, sit_hold), (1.5, neck), (4.6, neck)],
             "r": [(0.0, knee_push), (0.35, knee_push, "hold"), (1.1, side), (1.55, waist), (1.95, waist, "hold"),
                   (2.55, hip, "hold"), (2.9, waist), (3.3, side), (4.6, side)]}
    lean = (0.0, -32.0, 0.0)
    extra = {"hips": [(0.0, P0["hips"]), (0.35, (0.0, P0["hips"][1] - 0.1, P0["hips"][2] + 0.01)),
                      (0.75, (0.0, fy * 0.75, P0["hips"][2] + 0.17)), (1.25, S["hips"], "hold"), (4.6, S["hips"])],
             "pelvis": [(0.0, P0["pelvis"]), (0.4, (0.0, -8.0, 0.0)), (0.8, (0.0, -6.0, 0.0)), (1.3, S["pelvis"]),
                        (2.9, S["pelvis"]), (3.35, (22.0, 1.0, -2.0)), (3.85, (-18.0, 1.0, 2.0)), (4.35, (2.0, 1.0, 0.0)),
                        (4.6, (0.0, 1.0, 0.0))],
             "spine": [(0.0, P0["spine"]), (0.4, lean), (0.8, (0.0, -18.0, 0.0)), (1.3, S["spine"]),
                       (1.95, (0.0, -6.0, 0.0)), (2.6, (0.0, -9.0, 0.0)), (2.9, S["spine"]), (3.35, (8.0, -2.0, 0.0)),
                       (3.85, (-7.0, -2.0, 0.0)), (4.6, S["spine"])],
             "feet": [(0.0, P0["feet"]), (0.3, {"l": (0.09, fy + 0.07), "r": (-0.09, fy + 0.09)}),
                      (1.0, {"l": (0.09, fy + 0.07), "r": (-0.09, fy + 0.09)}),
                      (1.35, S["feet"]), (4.6, S["feet"])],
             "look": [(0.0, (0.0, -3.0, 1.0)), (1.2, (0.0, -3.0, m["head_z"] - 0.05)), (1.75, (0.0, y0 - 0.4, hz - 0.1)),
                      (2.9, (0.0, y0 - 0.4, hz - 0.15)), (3.35, (0.3, y0 - 0.5, hz - 0.2)), (3.85, (-0.3, y0 - 0.5, hz - 0.2)),
                      (4.35, (0.0, -3.0, m["head_z"] - 0.05)), (4.6, (0.0, -3.0, m["head_z"] - 0.05))]}
    n = int(round(seconds * fps))
    seq = []
    for f in range(n):
        tt = f / fps
        P = dict(S)
        P["knee"] = spline([(0.0, (0.0, -1.0, 0.25)), (1.3, (0.0, -1.0, 0.0))], tt)
        P["feet"] = _feet_at(extra["feet"], tt)
        P["foot_yaw"] = {"l": spline([(0.0, 6.0), (1.35, 8.0)], tt), "r": spline([(0.0, -6.0), (1.35, -12.0)], tt)}
        ex = {k: v for k, v in extra.items() if k != "feet"}
        seq.append(_sitting(t, P, tt, ex, hands, seed, live=0.6))
    speech = [(2.0, 2.7), (3.9, 4.45)]
    keys, head, talk = talk_face(seconds, fps, seed + 1, speech=speech, looks=[(1.7, 2.95, 0.9)], smile=0.3)
    notes = {}
    frames = _finish(t, seq, fps, seed + 1, notes)
    cam = _cam([(0.0, (0.0, -3.1, 0.95), (0.0, fy, 0.82), 50), (0.5, (0.0, -3.1, 0.95), (0.0, fy, 0.85), 50),
                (1.4, (0.0, -3.15, 1.12), (0.0, fy, 1.08), 50), (seconds, (0.05, -3.1, 1.12), (0.0, fy, 1.08), 50)], fps, n)
    return {"frames": frames, "keys": keys, "head": head, "camera": cam, "sofa": sofa, "origin": "sit",
            "dress": "held", "outfit": "casual", "notes": {**notes, "talk": talk}}


def _feet_at(keys, t):
    return {s: spline([(k[0], tuple(k[1][s])) for k in keys], t) for s in "lr"}


def shot_wear_turn(t, fps=24, seconds=4.0, seed=0):
    """Shot 3: in the dress, in front of the sofa: both hands set the waist and belt, a turn of the hips one way and
    the other so the skirt swings, then a hand on her hip and a smile to the camera; the camera eases back."""
    m = measures(t)
    P0, sofa = sit_pose(t)
    fy = P0["feet"]["l"][1]
    S = _standing(t, 0.0, fy + 0.04)
    hz, y0 = m["hip_z"], S["hips"][1]
    wz = hz + 0.21
    belt_l = _H((0.17, y0 - 0.06, wz), (-0.5, -0.55, -0.6), (-1.0, 0.25, 0.0), "pinch", (1.0, 0.5, -0.4))
    belt_r = _H((-0.17, y0 - 0.06, wz), (0.5, -0.55, -0.6), (1.0, 0.25, 0.0), "pinch", (-1.0, 0.5, -0.4))
    belt_l2 = _H((0.165, y0 - 0.07, wz - 0.03), (-0.5, -0.55, -0.65), (-1.0, 0.25, 0.0), "pinch", (1.0, 0.5, -0.4))
    belt_r2 = _H((-0.165, y0 - 0.07, wz - 0.03), (0.5, -0.55, -0.65), (1.0, 0.25, 0.0), "pinch", (-1.0, 0.5, -0.4))
    out_l = _H((0.3, y0 - 0.05, hz - 0.1), (0.35, -0.25, -1.0), (-1.0, 0.0, 0.3), "open")
    out_r = _H((-0.3, y0 - 0.05, hz - 0.1), (-0.35, -0.25, -1.0), (1.0, 0.0, 0.3), "open")
    on_hip = _H((0.2, y0 + 0.02, hz + 0.08), (-0.75, 0.1, -0.6), (-0.6, 0.0, 0.3), "touch", (1.0, 0.6, 0.0))
    hang_r = _H((-0.2, y0 - 0.01, hz - 0.13), (0.05, -0.15, -1.0), (1.0, 0.0, 0.0), "relax")
    hands = {"l": [(0.0, belt_l), (0.45, belt_l2), (0.85, belt_l, "hold"), (1.3, out_l), (2.6, out_l), (3.1, on_hip, "hold"),
                   (4.0, on_hip)],
             "r": [(0.0, belt_r), (0.45, belt_r2), (0.85, belt_r, "hold"), (1.3, out_r), (2.6, out_r), (3.1, hang_r),
                   (4.0, hang_r)]}
    extra = {"pelvis": [(0.0, S["pelvis"]), (1.1, S["pelvis"]), (1.65, (38.0, 1.0, -3.0)), (2.25, (-30.0, 1.0, 3.0)),
                        (2.8, (4.0, 1.0, -1.0)), (3.2, (-6.0, 1.0, -4.0)), (4.0, (-6.0, 1.0, -4.0))],
             "spine": [(0.0, (0.0, -9.0, 0.0)), (0.85, (0.0, -8.0, 0.0)), (1.2, S["spine"]), (1.7, (10.0, -1.0, 0.0)),
                       (2.3, (-9.0, -1.0, 0.0)), (2.8, S["spine"]), (3.3, (4.0, 0.0, 3.0)), (4.0, (4.0, 0.0, 3.0))],
             "hips": [(0.0, S["hips"]), (1.1, S["hips"]), (1.7, vadd(S["hips"], (0.02, 0.0, -0.01))),
                      (2.3, vadd(S["hips"], (-0.02, 0.0, -0.01))), (2.8, S["hips"]), (3.3, vadd(S["hips"], (0.035, 0.0, 0.0))),
                      (4.0, vadd(S["hips"], (0.035, 0.0, 0.0)))],
             "look": [(0.0, (0.0, y0 - 0.4, hz)), (0.9, (0.0, y0 - 0.4, hz)), (1.3, (0.0, -3.0, m["head_z"])),
                      (4.0, (0.0, -3.0, m["head_z"]))],
             "head": [(0.0, (0, 0, 0)), (3.0, (0, 0, 0)), (3.4, (0.0, 0.0, -5.0)), (4.0, (0.0, 0.0, -5.0))]}
    n = int(round(seconds * fps))
    seq = []
    for f in range(n):
        tt = f / fps
        P = dict(S)
        # the feet stay planted; the weight moves to the foot she turns over
        seq.append(_sitting(t, P, tt, extra, hands, seed, live=0.6))
    speech = [(3.2, 3.9)]
    keys, head, talk = talk_face(seconds, fps, seed + 2, speech=speech, looks=[(0.0, 0.95, 0.9)], smile=0.42)
    notes = {}
    frames = _finish(t, seq, fps, seed + 2, notes)
    cam = _cam([(0.0, (0.0, fy - 2.75, 1.3), (0.0, fy, 1.18), 50), (1.0, (0.0, fy - 2.8, 1.25), (0.0, fy, 1.12), 50),
                (3.2, (0.0, fy - 4.1, 1.0), (0.0, fy, 0.86), 50), (seconds, (0.0, fy - 4.2, 1.0), (0.0, fy, 0.86), 50)],
               fps, n)
    return {"frames": frames, "keys": keys, "head": head, "camera": cam, "sofa": sofa, "origin": "sit",
            "dress": "worn", "outfit": None, "notes": {**notes, "talk": talk}}


SHOTS = {"haul-sit-talk": shot_sit_talk, "haul-stand-hold": shot_stand_hold, "haul-wear-turn": shot_wear_turn}


def shot(name, rest, fps=24, seed=0):
    """A named shot on a target skeleton → {frames, keys, head, camera, sofa, origin, dress, outfit, notes}, plus the
    Target. Deterministic for a seed."""
    if name not in SHOTS:
        raise ValueError(f"no shot {name}: " + ", ".join(SHOTS))
    t = Target(rest)
    out = SHOTS[name](t, fps=fps, seed=seed)
    out["target"] = t
    return out
