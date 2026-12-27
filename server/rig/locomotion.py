# Walking a given path: motion matching over professional captures (docs/locomotion.md).
#
# The owner, 2026-12-27, on the hand-made and video-learned walks: "Really need to figure out a library for this", and
# "respect the house... you can start from way back and go up, and you can turn around and go back again." So a walk is
# no longer one capture played straight: walk_path() makes the Performer walk a path of waypoints inside a room,
# slowing down, turning around and walking back, by motion matching (Clavet, "Motion Matching", GDC 2016; Holden et al.
# "Learned Motion Matching", SIGGRAPH 2020; the feature set, the search and the inertialized transitions follow Daniel
# Holden's MIT-licensed reference implementation, orangeduck/Motion-Matching, re-written here in Python). Every frame
# she plays is a frame a person really moved through: the walk is Bandai Namco's feminine walk, the 90° turns their
# feminine turns, the slowing down and turning around CMU subject 69's "walk, turn around (repeated)".
#
# Standard library (numpy is used for the search when it is there, the same answer either way). Builds on motion_lib
# (the clip format mux.motion/1, BVH, contacts); the result goes through motion_lib.retarget like any clip.
import json
import math
import os

try:
    import numpy as _np
except Exception:   # Blender and the motion venvs have numpy; the scene server's system python may not
    _np = None

import motion_lib as M

FPS = 30                    # the database's frame rate (Bandai's own; CMU's 120 is resampled)
LEG = 0.85                  # the database's leg (hip to ankle), metres: every take is scaled to it
FUT = (10, 20, 30)          # the future trajectory the search compares: a third, two thirds and one second ahead
WEIGHTS = {"traj_pos": 1.0, "traj_dir": 1.5, "feet_pos": 0.75, "feet_vel": 1.0, "hip_vel": 1.0}
GROUPS = (("traj_pos", 0, 6), ("traj_dir", 6, 12), ("feet_pos", 12, 18), ("feet_vel", 18, 24), ("hip_vel", 24, 27))
SEARCH_EVERY = 4            # frames between searches (orangeduck: 0.1 s)
BLEND_S = 0.3               # an inertialized transition fades its offset out over this long
FEET = ("heel_l", "toe_l", "heel_r", "toe_r")

# Sources: where each take lives under the locomotion source folder (deploy/locomotion.sh fetches them), and what it is.
CMU_TURNS = ["69_06", "69_07", "69_08", "69_09", "69_10", "69_11", "69_12", "69_13", "69_14", "69_15"]
STYLES = {
    "feminine": {"rest": "bandai-2/dataset-2_walk_feminine_003.bvh",
                 "walk": ["bandai-2/dataset-2_walk_feminine_%03d.bvh" % i for i in range(1, 13)],
                 "turn": ["bandai-2/dataset-2_walk-turn-%s_feminine_%03d.bvh" % (s, i) for s in ("left", "right") for i in range(1, 9)]},
    "normal": {"rest": "bandai-2/dataset-2_walk_normal_003.bvh",
               "walk": ["bandai-2/dataset-2_walk_normal_%03d.bvh" % i for i in range(1, 13)],
               "turn": ["bandai-2/dataset-2_walk-turn-%s_normal_%03d.bvh" % (s, i) for s in ("left", "right") for i in range(1, 9)]},
}
CROSS_BIAS = 0.6            # the cost a frame from CMU's turning-around takes pays (so the style's own walk leads)
ARM_HANG_DEG = 8.0          # her arms hang at most this far out on average, and at least ARM_MIN_DEG: closer, MakeHuman's
ARM_MIN_DEG = 7.0           # armpit skin presses into the chest by about 1 cm (scene_checks, on Elin's body)
SPEED = {"feminine": 1.15, "normal": 1.2}   # m/s the style walks at by default (Bandai's feminine walk: 1.1–1.3)

CREDITS = [M.BANDAI_CREDIT, M.CMU_CREDIT,
           "Motion matching after Daniel Holden's orangeduck/Motion-Matching (MIT, (c) 2021 Daniel Holden)."]


# ── small helpers ───────────────────────────────────────────────────────────────────────────────────────────────

def _yaw_of(q):
    """The yaw (about z, 0 = facing -y, + = turning to her left) of a bone that faces -y at rest."""
    f = M.qrot(tuple(q), M.FWD)
    return math.atan2(f[0], -f[1])


def _wrap(a):
    return (a + math.pi) % (2 * math.pi) - math.pi


def _rot2(v, a):
    c, s = math.cos(a), math.sin(a)
    return (c * v[0] - s * v[1], s * v[0] + c * v[1])


def _gauss(vals, sigma):
    """Gaussian smoothing of a list of numbers (edge-normalised)."""
    n, r = len(vals), int(3 * sigma)
    w = [math.exp(-0.5 * (k / sigma) ** 2) for k in range(-r, r + 1)]
    out = []
    for i in range(n):
        acc = tot = 0.0
        for k in range(-r, r + 1):
            j = i + k
            if 0 <= j < n:
                acc += w[k + r] * vals[j]
                tot += w[k + r]
        out.append(acc / tot)
    return out


def _gauss_lin(vals, sigma):
    """Gaussian smoothing that keeps a straight line straight at the ends (odd reflection: the ends are extended along
    their own slope), so a take's root isn't pulled inward at its first and last frames."""
    n, r = len(vals), int(3 * sigma)
    if n < 3:
        return list(vals)
    r = min(r, n - 1)
    pad = [2 * vals[0] - vals[k] for k in range(r, 0, -1)] + list(vals) + [2 * vals[-1] - vals[n - 1 - k] for k in range(1, r + 1)]
    return _gauss(pad, sigma)[r:r + n]


def _unwrap(a):
    out = [a[0]]
    for x in a[1:]:
        out.append(out[-1] + _wrap(x - out[-1]))
    return out


def mirror(clip):
    """The clip mirrored left for right (x → -x): a turn to the left becomes a turn to the right."""
    sw = lambda k: k[:-2] + ("_r" if k.endswith("_l") else "_l") if k[-2:] in ("_l", "_r") else k  # noqa: E731
    mq = lambda q: [q[0], q[1], -q[2], -q[3]]  # noqa: E731
    mp = lambda p: [-p[0], p[1], p[2]]  # noqa: E731
    out = dict(clip)
    out["hips"] = [mp(p) for p in clip["hips"]]
    out["rot"] = {sw(k): [mq(q) for q in v] for k, v in clip["rot"].items()}
    out["feet"] = {sw(k): [mp(p) for p in v] for k, v in clip["feet"].items()}
    out["contacts"] = {sw(k): v for k, v in clip.get("contacts", {}).items()}
    return out


def _scale(clip, s):
    out = dict(clip)
    out["hips"] = [[x * s for x in p] for p in clip["hips"]]
    out["feet"] = {k: [[x * s for x in p] for p in v] for k, v in clip["feet"].items()}
    out["leg_m"] = clip["leg_m"] * s
    out["ankle_h"] = clip.get("ankle_h", 0.08) * s
    return out


# ── the database ────────────────────────────────────────────────────────────────────────────────────────────────

def turn_windows(clip, slow=0.35, pad=60):
    """Where a take slows down to turn: frames within `pad` of a speed minimum under `slow` m/s, merged."""
    hp, fps = clip["hips"], clip["fps"]
    xs = _gauss([p[0] for p in hp], 6)
    ys = _gauss([p[1] for p in hp], 6)
    n = len(hp)
    sp = [math.hypot(xs[min(n - 1, i + 1)] - xs[max(0, i - 1)], ys[min(n - 1, i + 1)] - ys[max(0, i - 1)]) * fps / 2 for i in range(n)]
    sp = _gauss(sp, 4)
    mins = [i for i in range(1, n - 1) if sp[i] < slow and sp[i] <= sp[i - 1] and sp[i] <= sp[i + 1]]
    wins = []
    for i in mins:
        a, b = max(0, i - pad), min(n, i + pad)
        if wins and a <= wins[-1][1]:
            wins[-1] = (wins[-1][0], b)
        else:
            wins.append((a, b))
    return wins


def load_takes(src, style="feminine", fps=FPS):
    """The style's takes as clips at `fps`, each scaled to LEG: (id, clip, kind) with kind "walk", "turn" (Bandai's 90°
    turns) or "around" (a CMU stretch that slows down and turns around; mirrored copies too)."""
    st = STYLES[style]
    rest_b = M.parse_bvh(open(os.path.join(src, st["rest"])).read())
    rest = M.mean_rest(rest_b)
    out = []
    for kind in ("walk", "turn"):
        for rel in st[kind]:
            p = os.path.join(src, rel)
            if not os.path.exists(p):
                continue
            b = M.parse_bvh(open(p).read())
            c = M.clip_from_bvh(b, mapping=M.BANDAI_MAP, unit_m=0.01, fps=fps, skip_first=False, rest_pose=rest)
            out.append((os.path.basename(rel)[:-4], _scale(c, LEG / c["leg_m"]), kind))
    for t in CMU_TURNS:
        p = os.path.join(src, "cmu", t + ".bvh")
        if not os.path.exists(p):
            continue
        c = M.clip_from_bvh(M.parse_bvh(open(p).read()), fps=fps)
        c = _scale(c, LEG / c["leg_m"])
        for k, (a, b) in enumerate(turn_windows(c)):
            if b - a < 45:
                continue
            seg = M.cut(c, a, b)
            out.append((f"cmu-{t}-{k}", seg, "around"))
            out.append((f"cmu-{t}-{k}-m", mirror(seg), "around"))
    if not out:
        raise M.BadInput(f"no takes for style {style!r} under {src}")
    return out


HEAD_KEEP = 0.35            # of a turning-around take's head pitch, what is kept (CMU 69 watches the floor as he turns)


def _take_arrays(clip, level_head=False):
    """One take's per-frame pose in its own root frame: root (x, y), yaw, the hips, every bone and the feet local.
    `level_head` brings the head's pitch most of the way to level (the neck takes 40 % of the change)."""
    n = clip["frames"]
    hp = clip["hips"]
    rx = _gauss_lin([p[0] for p in hp], 8)
    ry = _gauss_lin([p[1] for p in hp], 8)
    rot = clip["rot"]
    yaw_p = _unwrap([_yaw_of(rot["pelvis"][i]) for i in range(n)])
    yaw_c = _unwrap([_yaw_of(rot["spine_03"][i]) for i in range(n)])
    yaw = _gauss_lin([0.5 * (a + b + 2 * math.pi * round((a - b) / (2 * math.pi))) for a, b in zip(yaw_p, yaw_c)], 8)
    frames = []
    for i in range(n):
        y = yaw[i]
        qi = M.qaxis(M.UP, -math.degrees(y))
        loc = lambda p: list(_rot2((p[0] - rx[i], p[1] - ry[i]), -y)) + [p[2]]  # noqa: E731
        R = [M.qnorm(M.qmul(qi, tuple(rot[b][i]))) for b in M.CANON]
        if level_head:
            ih, iN = M.CANON.index("head"), M.CANON.index("neck_01")
            fh = M.qrot(R[ih], M.FWD)
            pitch = math.degrees(math.asin(max(-1.0, min(1.0, fh[2]))))
            c = (HEAD_KEEP - 1.0) * pitch          # degrees of "chin up" to add
            R[iN] = M.qnorm(M.qmul(M.qaxis((1, 0, 0), -0.4 * c), R[iN]))
            R[ih] = M.qnorm(M.qmul(M.qaxis((1, 0, 0), -c), R[ih]))
        frames.append({"root": (rx[i], ry[i]), "yaw": y, "hips": loc(hp[i]),
                       "rot": [list(q) for q in R],
                       "feet": [loc(clip["feet"][k][i]) for k in FEET]})
    return frames


def build_db(src, style="feminine"):
    """The matching database for a style: every frame's pose, its root motion and its features (unnormalised)."""
    takes = load_takes(src, style)
    T, frames, feats, ranges = [], [], [], []
    for tid, clip, kind in takes:
        fr = _take_arrays(clip, level_head=(kind == "around"))
        n, a = len(fr), len(frames)
        for i in range(n):
            f = fr[i]
            j0 = max(1, i) if i == 0 else i
            prev, cur = fr[j0 - 1], fr[j0]
            d = _rot2((cur["root"][0] - prev["root"][0], cur["root"][1] - prev["root"][1]), -prev["yaw"])
            dyaw = cur["yaw"] - prev["yaw"]
            # features
            v = []
            for k in FUT:
                g = fr[min(n - 1, i + k)]
                v += list(_rot2((g["root"][0] - f["root"][0], g["root"][1] - f["root"][1]), -f["yaw"]))
            for k in FUT:
                g = fr[min(n - 1, i + k)]
                dy = g["yaw"] - f["yaw"]
                v += [math.sin(dy), -math.cos(dy)]
            v += f["feet"][0] + f["feet"][2]
            pn, nn = fr[max(0, i - 1)], fr[min(n - 1, i + 1)]
            dt = (min(n - 1, i + 1) - max(0, i - 1)) / FPS

            def vel(sel):
                # a point's velocity in frame i's root frame (both neighbours taken to world, differenced, back)
                w1 = _rot2(sel(nn)[:2], nn["yaw"]); w0 = _rot2(sel(pn)[:2], pn["yaw"])  # noqa: E702
                wx = (w1[0] + nn["root"][0] - w0[0] - pn["root"][0]) / dt
                wy = (w1[1] + nn["root"][1] - w0[1] - pn["root"][1]) / dt
                lv = _rot2((wx, wy), -f["yaw"])
                return [lv[0], lv[1], (sel(nn)[2] - sel(pn)[2]) / dt]
            v += vel(lambda g: g["feet"][0]) + vel(lambda g: g["feet"][2])
            v += vel(lambda g: g["hips"])
            frames.append({"hips": f["hips"], "rot": f["rot"], "feet": f["feet"], "d": list(d), "dyaw": dyaw})
            feats.append(v)
        ranges.append((a, a + n))
        T.append({"id": tid, "kind": kind, "start": a, "end": a + n})
    std = []
    for name, a, b in GROUPS:
        vals = [x for v in feats for x in v[a:b]]
        mu = sum(vals) / len(vals)
        s = math.sqrt(sum((x - mu) ** 2 for x in vals) / len(vals)) or 1.0
        std += [s] * (b - a)
    return {"format": "mux.locomotion-db/1", "style": style, "fps": FPS, "leg_m": LEG,
            "ankle_h": round(sum(c.get("ankle_h", 0.08) for _, c, _ in takes) / len(takes), 4),
            "takes": T, "frames": frames, "features": feats, "std": std}


def save_db(db, path):
    r = lambda xs: [round(x, 5) for x in xs]  # noqa: E731
    out = dict(db)
    out["frames"] = [{"hips": r(f["hips"]), "rot": [r(q) for q in f["rot"]], "feet": [r(p) for p in f["feet"]],
                      "d": r(f["d"]), "dyaw": round(f["dyaw"], 6)} for f in db["frames"]]
    out["features"] = [r(v) for v in db["features"]]
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(out, fh, separators=(",", ":"))
    os.replace(tmp, path)


_CACHE = {}


def load_db(path):
    if path in _CACHE:
        return _CACHE[path]
    db = json.load(open(path))
    if db.get("format") != "mux.locomotion-db/1":
        raise M.BadInput(f"{path} is not a locomotion database")
    _prepare(db)
    _CACHE[path] = db
    return db


def _prepare(db):
    """Normalised, weighted features; which frames may be jumped to (a second of future left in the take); the bias."""
    w = []
    for name, a, b in GROUPS:
        w += [WEIGHTS[name]] * (b - a)
    db["_w"] = w
    n = len(db["features"])
    take_of = [0] * n
    ok = [False] * n
    bias = [0.0] * n
    for ti, t in enumerate(db["takes"]):
        for i in range(t["start"], t["end"]):
            take_of[i] = ti
            ok[i] = i < t["end"] - FUT[-1] - 2
            bias[i] = CROSS_BIAS if t["kind"] == "around" else 0.0
    db["_take"], db["_ok"], db["_bias"] = take_of, ok, bias
    norm = [[(x / s) * wi for x, s, wi in zip(v, db["std"], w)] for v in db["features"]]
    if _np is not None:
        F = _np.array(norm, dtype=_np.float64)
        db["_F"] = F
        db["_mask"] = _np.where(_np.array(ok), _np.array(bias), _np.inf)
    db["_norm"] = norm


def cost_at(db, q, i, scale=1.0):
    """The query's cost at frame i (what staying on the current take costs)."""
    w, std = db["_w"], db["std"]
    c = db["_bias"][i]
    for k, (x, s, wi, a) in enumerate(zip(q, std, w, db["_norm"][i])):
        v = (x / s) * wi / (1.0 if 6 <= k < 12 else scale)
        c += (a - v) ** 2
    return c


HYST = 0.4                  # a jump must beat staying on the current take by this much (fewer, better transitions)


def search(db, q, scale=1.0, exclude_take=None):
    """The best frame for the query (unnormalised, in metres of the walker: scale = her leg / the database's)."""
    w, std = db["_w"], db["std"]
    # positions and velocities are lengths: a taller walker's are longer by `scale`; directions are unitless
    qn = [v / scale if not (6 <= k < 12) else v for k, v in enumerate([(x / s) * wi for x, s, wi in zip(q, std, w)])]
    if _np is not None:
        c = ((db["_F"] - _np.array(qn)) ** 2).sum(axis=1) + db["_mask"]
        i = int(_np.argmin(c))
        return i, float(c[i])
    best, bi = math.inf, -1
    for i, v in enumerate(db["_norm"]):
        if not db["_ok"][i]:
            continue
        c = db["_bias"][i]
        for a, b in zip(v, qn):
            c += (a - b) * (a - b)
            if c >= best:
                break
        if c < best:
            best, bi = c, i
    return bi, best


# ── the course: the waypoints as a walker would take them ──────────────────────────────────────────────────────

class Course:
    """A walker's intent along waypoints: walk each leg at `speed`, slow down into a turn-around (a waypoint where the
    path doubles back by more than 120°), turn on the spot, walk on; round a corner without stopping. State: the leg,
    position, velocity, facing, phase."""
    DECEL = 0.9          # m/s² into a turn-around
    TURN_RATE = math.radians(200)   # how fast the intent turns around (the capture decides how she actually does)
    VEL_HL = 0.3         # velocity half-life, s
    YAW_HL = 0.15

    def __init__(self, pts, speed, turns=None):
        self.pts = [tuple(p) for p in pts]
        self.speed = speed
        self.turns = turns if turns is not None else {}
        self.k, self.pos = 0, self.pts[0]
        d = self.dir(0)
        self.yaw = math.atan2(d[0], -d[1])
        self.vel = (0.0, 0.0)
        self.phase, self.done, self.turn_t = "walk", False, 0.0

    def copy(self):
        c = Course.__new__(Course)
        c.__dict__.update(self.__dict__)
        return c

    def dir(self, k):
        a, b = self.pts[k], self.pts[k + 1]
        L = math.hypot(b[0] - a[0], b[1] - a[1]) or 1.0
        return ((b[0] - a[0]) / L, (b[1] - a[1]) / L)

    def kind(self, k):
        """What the end of leg k is: "end", "around" (doubles back) or "corner"."""
        if k + 2 >= len(self.pts):
            return "end"
        d0, d1 = self.dir(k), self.dir(k + 1)
        return "around" if d0[0] * d1[0] + d0[1] * d1[1] < math.cos(math.radians(120)) else "corner"

    AIM_IN = 0.45        # the intent turns around this far before the waypoint: she carries on about a step past it

    def to_end(self):
        d, b = self.dir(self.k), self.pts[self.k + 1]
        dist = (b[0] - self.pos[0]) * d[0] + (b[1] - self.pos[1]) * d[1]
        return dist - (self.AIM_IN if self.kind(self.k) == "around" else 0.0)

    def step(self, dt):
        if self.done:
            self.vel = (0.0, 0.0)
            return
        d = self.dir(self.k)
        kind = self.kind(self.k)
        if self.phase == "turn":
            self.vel = tuple(v * math.exp(-math.log(2) * dt / 0.15) for v in self.vel)
            nd = self.dir(self.k + 1)
            target = math.atan2(nd[0], -nd[1])
            sign = self.turns.get(self.k, 1)
            left = _wrap(target - self.yaw)
            if sign > 0 and left < 0:
                left += 2 * math.pi
            if sign < 0 and left > 0:
                left -= 2 * math.pi
            stepv = sign * self.TURN_RATE * dt
            self.turn_t += dt
            if abs(left) < math.radians(30):
                self.phase, self.k = "walk", self.k + 1
            else:
                self.yaw = self.yaw + (stepv if abs(stepv) < abs(left) else left)
        else:
            dist = self.to_end()
            v_end = 0.0 if kind in ("around", "end") else self.speed * 0.8
            v = min(self.speed, math.sqrt(max(0.0, v_end * v_end + 2 * self.DECEL * max(0.0, dist))))
            if kind in ("around", "end") and dist < 0.5:
                v = max(v, 0.25 * dist / 0.5) if dist > 0.03 else 0.0
            a = 1 - math.exp(-math.log(2) * dt / self.VEL_HL)
            self.vel = (self.vel[0] + (v * d[0] - self.vel[0]) * a, self.vel[1] + (v * d[1] - self.vel[1]) * a)
            target = math.atan2(d[0], -d[1])
            self.yaw += _wrap(target - self.yaw) * (1 - math.exp(-math.log(2) * dt / self.YAW_HL))
            if kind == "corner" and dist < 0.5:
                self.k += 1
            elif kind == "around" and (dist < 0.06 or (dist < 0.35 and math.hypot(*self.vel) < 0.12)):
                self.phase, self.turn_t = "turn", 0.0
            elif kind == "end" and dist < 0.03:
                self.done = True
        self.pos = (self.pos[0] + self.vel[0] * dt, self.pos[1] + self.vel[1] * dt)


# ── walking the path ────────────────────────────────────────────────────────────────────────────────────────────

def _course_points(waypoints, seconds, speed, loop):
    pts = [tuple(float(x) for x in p[:2]) for p in waypoints]
    if len(pts) < 2:
        raise M.BadInput("waypoints must hold at least two points [x, y]")
    for a, b in zip(pts, pts[1:]):
        if math.hypot(b[0] - a[0], b[1] - a[1]) < 0.5:
            raise M.BadInput("waypoints must be at least 0.5 m apart")
    if loop and seconds:
        # back and forth along the waypoints until the time is surely used up
        length = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))
        need = seconds * speed * 1.3 + 2
        seq, fwd = list(pts), list(pts)
        while length * (len(seq) - 1) / max(1, len(pts) - 1) < need and len(seq) < 400:
            fwd = fwd[::-1]
            seq += fwd[1:]
        pts = seq
    return pts


def walk_path(waypoints, style="feminine", speed=None, seconds=None, fps=FPS, leg_m=LEG, turn="auto", loop=True,
              db=None, db_path=None, seed=0, trace=None):
    """A mux.motion/1 clip of a walker following `waypoints` ([x, y] on the floor, metres, Blender's axes: z up; the
    clip's own frame, so the room's coordinates when the clip is played unmoved). She starts at the first waypoint
    facing the second, walks at `speed` m/s (default: the style's), slows down into each turn-around, turns on the spot
    and walks back; with `loop` and `seconds` the waypoints are walked back and forth until `seconds` are filled,
    otherwise she walks them once and the clip ends where she stops. `leg_m` is the walker's leg (hip to ankle): her
    root moves in true metres when the clip is retargeted onto a body with that leg. `turn` "left", "right" or "auto"
    (the side the captures turn best toward, chosen per turn). The clip's `walk` field holds what was measured."""
    if db is None:
        db = load_db(db_path or default_db_path(style))
    elif "_ok" not in db:                 # a database built in this process (build_db), not loaded
        _prepare(db)
    if style not in STYLES:
        raise M.BadInput("style must be one of " + ", ".join(STYLES))
    speed = float(speed or SPEED.get(style, 1.15))
    if not 0.6 <= speed <= 1.6:
        raise M.BadInput("speed must be from 0.6 to 1.6 m/s (a walk)")
    if seconds is not None and not 1 <= float(seconds) <= 120:
        raise M.BadInput("seconds must be from 1 to 120")
    if not 0.4 <= leg_m <= 1.4:
        raise M.BadInput("leg_m must be from 0.4 to 1.4")
    if turn not in ("auto", "left", "right"):
        raise M.BadInput("turn must be auto, left or right")
    scale = leg_m / db["leg_m"]
    pts = _course_points(waypoints, seconds, speed, loop)
    course = Course(pts, speed)
    dt = 1.0 / FPS
    limit = int(round(float(seconds) * FPS)) if seconds else int(FPS * (sum(
        math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:])) / speed * 1.6 + 6 * len(pts) + 4))
    frames, nb = db["frames"], len(M.CANON)

    # the walker: where her root is and which way it faces; the frame of the database she plays
    P, Y = course.pos, course.yaw

    def query(cur, crs):
        f = db["features"][cur]
        q = []
        fut = []
        c = crs.copy()
        for k in range(1, FUT[-1] + 1):
            c.step(dt)
            if k in FUT:
                fut.append((c.pos, c.yaw))
        # where she should be, from where the intent is now; a third of the gap to her carried along (not all of it:
        # an intent running ahead would make her hurry)
        gx, gy = (crs.pos[0] - P[0]) * 0.3, (crs.pos[1] - P[1]) * 0.3
        for pos, _ in fut:
            q += list(_rot2((pos[0] - crs.pos[0] + gx, pos[1] - crs.pos[1] + gy), -Y))
        for _, yw in fut:
            q += [math.sin(yw - Y), -math.cos(yw - Y)]
        # the pose part: the frame playing now, in the walker's size
        return q + [x * scale for x in f[12:]]

    # the first frame: the best match for walking off along the first leg from standing still in the start
    def first_query():
        q = []
        for k in FUT:
            q += [0.0, -speed * k * dt * 0.8]
        for k in FUT:
            q += [0.0, -1.0]
        return q

    feat0 = first_query()
    # pose part from the mean of walk frames: pick by trajectory only (pose weights off for the first search)
    best, bc = -1, math.inf
    for i, v in enumerate(db["features"]):
        if not db["_ok"][i] or db["_bias"][i] > 0:
            continue
        c = sum((a * scale - b) ** 2 / (s * scale) ** 2 for a, b, s in zip(v[:6], feat0[:6], db["std"][:6]))
        c += sum((a - b) ** 2 / s ** 2 * 2.25 for a, b, s in zip(v[6:12], feat0[6:12], db["std"][6:12]))
        if c < bc:
            best, bc = i, c
    cur = best
    off_rot = [(1.0, 0.0, 0.0, 0.0)] * nb
    off_hips, off_feet = [0.0, 0.0, 0.0], [[0.0, 0.0, 0.0] for _ in FEET]
    since = BLEND_S
    out_hips, out_rot, out_feet = [], {b: [] for b in M.CANON}, {k: [] for k in FEET}
    used, transitions, turn_log = {}, 0, []
    last_search = -SEARCH_EVERY
    chosen = {}

    def pose(i, w):
        fr = frames[i]
        rot = [M.qnorm(M.qmul(M.qslerp((1.0, 0.0, 0.0, 0.0), off_rot[b], w), tuple(fr["rot"][b]))) for b in range(nb)]
        hips = [fr["hips"][k] * scale + off_hips[k] * w for k in range(3)]
        feet = [[fr["feet"][j][k] * scale + off_feet[j][k] * w for k in range(3)] for j in range(len(FEET))]
        return rot, hips, feet

    def blend_w(t):
        return 0.5 * (1 + math.cos(math.pi * min(1.0, t / BLEND_S))) if t < BLEND_S else 0.0

    for f in range(limit):
        ti = db["_take"][cur]
        end = db["takes"][ti]["end"]
        # a turn-around coming up: choose its side once (auto: the side the database matches better)
        k = course.k
        if course.kind(k) == "around" and k not in chosen and course.to_end() < 2.2:
            if turn == "auto":
                costs = {}
                for sgn in (1, -1):
                    c2 = course.copy()
                    c2.turns = dict(course.turns)
                    c2.turns[k] = sgn
                    for _ in range(int(FPS * 1.2)):
                        c2.step(dt)
                    _, costs[sgn] = search(db, query(cur, c2), scale)
                sgn = min(costs, key=costs.get)
            else:
                sgn = 1 if turn == "left" else -1
            course.turns[k] = chosen[k] = sgn
        if f - last_search >= SEARCH_EVERY or cur + 1 >= end - 1:
            last_search = f
            qq = query(cur, course)
            b, c = search(db, qq, scale)
            same = db["_take"][b] == ti and 0 <= b - cur <= 6
            nxt0 = cur + 1
            # staying costs what the frame playing now costs (the query's pose part is that frame's own)
            cont = cost_at(db, qq, cur, scale) if nxt0 < end - 1 and db["_ok"][cur] else math.inf
            if not same and c > cont - HYST:
                same = True
            if os.environ.get("MUX_LOCO_DEBUG"):
                print("search f=%d cur=%d best=%d c=%.2f cont=%.2f %s %s" % (f, cur, b, c, cont, "stay" if same else "JUMP",
                      db["takes"][db["_take"][b]]["id"]))
            if not same and b >= 0:
                w = blend_w(since + dt)
                nxt = min(cur + 1, end - 1)
                src = pose(nxt, w)
                dst = frames[b]
                off_rot = [M.qnorm(M.qmul(src[0][j], M.qconj(tuple(dst["rot"][j])))) for j in range(nb)]
                off_hips = [src[1][k2] - dst["hips"][k2] * scale for k2 in range(3)]
                off_feet = [[src[2][j][k2] - dst["feet"][j][k2] * scale for k2 in range(3)] for j in range(len(FEET))]
                since = 0.0
                cur = b
                transitions += 1
            else:
                cur = min(cur + 1, end - 1)
                since += dt
        else:
            cur = min(cur + 1, end - 1)
            since += dt
        used[db["takes"][db["_take"][cur]]["id"]] = used.get(db["takes"][db["_take"][cur]]["id"], 0) + 1
        # the root moves as the capture's did
        fr = frames[cur]
        d = _rot2((fr["d"][0] * scale, fr["d"][1] * scale), Y)
        P = (P[0] + d[0], P[1] + d[1])
        Y = Y + fr["dyaw"]
        course.step(dt)
        # keep her on the line of the leg she walks (a gentle pull across it) and the intent beside her
        a, b2 = course.pts[course.k], course.pts[min(course.k + 1, len(course.pts) - 1)]
        ld = course.dir(min(course.k, len(course.pts) - 2))
        across = (P[0] - a[0]) * -ld[1] + (P[1] - a[1]) * ld[0]
        pull = -across * (1 - math.exp(-math.log(2) * dt / 0.5))
        cap = 0.08 * dt
        pull = max(-cap, min(cap, pull))
        P = (P[0] + pull * -ld[1], P[1] + pull * ld[0])
        # never past a turn-around (or the last) waypoint: pulled back along the leg (the feet are re-planted later)
        k_ = min(course.k, len(course.pts) - 2)
        if course.kind(k_) in ("around", "end") or course.phase == "turn":
            e_ = course.pts[k_ + 1]
            past = (P[0] - e_[0]) * ld[0] + (P[1] - e_[1]) * ld[1] + 0.08   # her hips sway a few cm past the root
            if past > 0:
                back = min(past, 0.12 * dt + past * (1 - math.exp(-math.log(2) * dt / 0.3)))
                P = (P[0] - back * ld[0], P[1] - back * ld[1])
        if course.phase == "walk":
            e = _wrap(course.yaw - Y)
            Y += max(-math.radians(8) * dt, min(math.radians(8) * dt, e * (1 - math.exp(-math.log(2) * dt / 0.6))))
        g = math.hypot(course.pos[0] - P[0], course.pos[1] - P[1])
        if g > 0.35:
            course.pos = (P[0] + (course.pos[0] - P[0]) * 0.35 / g, P[1] + (course.pos[1] - P[1]) * 0.35 / g)
        turn_log.append(course.phase)
        if trace is not None:
            trace.append((db["takes"][db["_take"][cur]]["id"], cur, round(since, 3), course.phase))
        # the pose, with the transition's offset fading out
        rot, hips, feet = pose(cur, blend_w(since))
        qy = M.qaxis(M.UP, math.degrees(Y))
        for j, bname in enumerate(M.CANON):
            out_rot[bname].append(list(M.qnorm(M.qmul(qy, rot[j]))))
        h2 = _rot2(hips[:2], Y)
        out_hips.append([P[0] + h2[0], P[1] + h2[1], hips[2]])
        for j, kname in enumerate(FEET):
            p2 = _rot2(feet[j][:2], Y)
            out_feet[kname].append([P[0] + p2[0], P[1] + p2[1], feet[j][2]])
        if course.done and not seconds:
            break
    n = len(out_hips)
    clip = {"format": M.FORMAT, "fps": FPS, "frames": n, "leg_m": round(leg_m, 4), "hips": out_hips, "rot": out_rot,
            "feet": out_feet, "ankle_h": round(db["ankle_h"] * scale, 4),
            "id": "walk-path-%s-%d" % (style, abs(hash((tuple(map(tuple, pts)), speed, seconds, seed))) % 10 ** 8),
            "title": f"Walk a path ({style})",
            "source": {"kind": "walk_path", "style": style, "method": "motion matching", "credit": " | ".join(CREDITS),
                       "takes": sorted(used, key=used.get, reverse=True)[:12]}}
    # onto the path: the matched walk drifts up to ~20 cm off the line where takes join; the whole body (hips and feet
    # together) is moved back by its slow drift (smoothed over ±0.35 s, so the hips' own sway with each step stays)
    wp = [tuple(float(x) for x in p[:2]) for p in waypoints]
    onto = _onto_path(clip, wp)
    # planted means planted: lower and slower than motion_lib's default (4.5 cm, 35 cm/s), which also counts a heel
    # rising off the floor; these are the frames clean_feet holds still and puts on the floor
    clip["contacts"] = planted_flags(clip)
    clip["plant_feet"] = True            # retarget: planted feet on the floor, heels never under it
    clip["arm_hang_deg"] = ARM_HANG_DEG
    clip["arm_min_deg"] = ARM_MIN_DEG
    clip["thigh_gap"] = 0.9              # retarget.thighs_apart: her inner thighs never closer than 90% of standing
    clip["hip_flesh"] = 0.095            # clear_arms: room for Elin's hips, so a hand swinging in a turn misses the thigh
    clip["walk"] = walk_stats(clip, pts[:], turns=turn_log)
    clip["walk"].update({"transitions": transitions, "speed_asked": speed, "waypoints": [list(p) for p in waypoints]})
    clip["walk"].update(onto)
    if fps != FPS:
        clip = resample(clip, fps)
    return clip


def _off_path(p, wp):
    """(dx, dy) from the nearest point of the polyline wp to p."""
    best = None
    for a, b in zip(wp, wp[1:]):
        ab = (b[0] - a[0], b[1] - a[1])
        L2 = ab[0] ** 2 + ab[1] ** 2 or 1e-9
        u = max(0.0, min(1.0, ((p[0] - a[0]) * ab[0] + (p[1] - a[1]) * ab[1]) / L2))
        d = (p[0] - a[0] - u * ab[0], p[1] - a[1] - u * ab[1])
        if best is None or d[0] ** 2 + d[1] ** 2 < best[0] ** 2 + best[1] ** 2:
            best = d
    return best if best is not None else (0.0, 0.0)


def _onto_path(clip, wp, sigma_s=0.35):
    """Move the walk (hips and every foot point, the same amount) back onto the path by its slow drift: the hips'
    offset from the nearest point of the path, smoothed over ±sigma_s, is taken off every frame. A smooth shift moves a
    planted foot by a few cm/s at most, which clean_feet holds still. → how far off the path the hips are before/after."""
    n = clip["frames"]
    if n < 3 or len(wp) < 2:
        return {}
    hp = clip["hips"]
    off = [_off_path(p, wp) for p in hp]
    k = max(1, int(sigma_s * clip["fps"]))
    cx, cy = _gauss_lin([o[0] for o in off], k), _gauss_lin([o[1] for o in off], k)
    before = max(math.hypot(*o) for o in off)
    for i in range(n):
        hp[i] = [hp[i][0] - cx[i], hp[i][1] - cy[i], hp[i][2]]
        for key in clip["feet"]:
            q = clip["feet"][key][i]
            clip["feet"][key][i] = [q[0] - cx[i], q[1] - cy[i], q[2]]
    after = [math.hypot(*_off_path(p, wp)) for p in hp]
    slow = _gauss_lin([_off_path(p, wp)[0] for p in hp], k), _gauss_lin([_off_path(p, wp)[1] for p in hp], k)
    return {"off_path_before_m": round(before, 3), "off_path_max_m": round(max(after), 3),
            "off_path_drift_m": round(max(math.hypot(a, b) for a, b in zip(*slow)), 3),
            "shift_speed_max_cm_s": round(100 * max(math.hypot(cx[i + 1] - cx[i], cy[i + 1] - cy[i]) * clip["fps"]
                                                   for i in range(n - 1)), 1)}


def resample(clip, fps):
    """The clip at another frame rate (slerp for bones, lerp for points); contacts read again."""
    n0, f0 = clip["frames"], clip["fps"]
    n = max(2, int(math.floor((n0 - 1) * fps / f0)) + 1)
    out = dict(clip)

    def at(seq, t, rot=False):
        x = t * f0 / fps
        i = min(int(x), n0 - 2)
        u = x - i
        return list(M.qslerp(tuple(seq[i]), tuple(seq[i + 1]), u)) if rot else list(M.vlerp(seq[i], seq[i + 1], u))
    out["fps"], out["frames"] = fps, n
    out["hips"] = [at(clip["hips"], t) for t in range(n)]
    out["rot"] = {k: [at(v, t, True) for t in range(n)] for k, v in clip["rot"].items()}
    out["feet"] = {k: [at(v, t) for t in range(n)] for k, v in clip["feet"].items()}
    out["contacts"] = planted_flags(out)
    return out


# ── measuring a walk ────────────────────────────────────────────────────────────────────────────────────────────

def planted_speed(clip, positions=None):
    """How fast each foot moves across the floor while the clip says it is down: {heel_l: worst cm/s, ...} and the
    share of planted frames over 3 cm/s. `positions` {heel_l: [[x, y, z]…], …} replaces the clip's own (e.g. the
    retargeted body's ankles and toes, measured after clean_feet)."""
    fps = clip["fps"]
    pos = positions or clip["feet"]
    worst, over, total = {}, 0, 0
    for k in FEET:
        flags = clip["contacts"].get(k, "")
        ps = pos[k]
        w = 0.0
        for r0, r1 in M._runs([int(c) for c in flags]):
            for i in range(r0 + 1, r1 - 1):   # central differences inside the contact
                v = math.hypot(ps[i + 1][0] - ps[i - 1][0], ps[i + 1][1] - ps[i - 1][1]) * fps / 2 * 100
                w = max(w, v)
                total += 1
                over += v > 3.0
        worst[k] = round(w, 2)
    return {"worst_cm_s": worst, "over_3cm_s": over, "planted_frames": total}


def planted_flags(clip, height=0.03, speed=0.3):
    """Which frames each heel and toe is planted: within `height` (scaled by the leg) of the height that point stands
    at, and slower than `speed` m/s across the floor. The standing height is each point's own (its 10th percentile):
    the sources' heel points sit at different heights per side (Bandai's right heel ~2 cm over its left), so one height
    for both would never plant the right heel."""
    fps, n = clip["fps"], clip["frames"]
    h = height * clip.get("leg_m", 0.85) / 0.85
    out = {}
    for k, ps in clip["feet"].items():
        base = sorted(p[2] for p in ps)[int(0.1 * len(ps))]
        flags = []
        for i, p in enumerate(ps):
            a, b = ps[max(0, i - 1)], ps[min(n - 1, i + 1)]
            dt = (min(n - 1, i + 1) - max(0, i - 1)) / fps or 1
            v = math.hypot(b[0] - a[0], b[1] - a[1]) / dt
            flags.append(1 if p[2] - base < h and v < speed else 0)
        out[k] = "".join(str(x) for x in M.tidy(flags))
    return out


def walk_stats(clip, pts=None, turns=None):
    """Speed, steps and turns of a walk clip: step length (heel strike to the other foot's heel strike, along the
    floor), cadence, each turn-around's duration (from slowing under 70 % of the walking speed to back over it)."""
    fps, hp, n = clip["fps"], clip["hips"], clip["frames"]
    xs, ys = _gauss([p[0] for p in hp], 6), _gauss([p[1] for p in hp], 6)
    sp = [math.hypot(xs[min(n - 1, i + 1)] - xs[max(0, i - 1)], ys[min(n - 1, i + 1)] - ys[max(0, i - 1)]) * fps / 2 for i in range(n)]
    cruise = sorted(sp)[int(0.8 * n)] if n else 0
    strikes = []
    for s in "lr":      # a foot lands when its heel or toe first goes down (a catwalk step may land toe-first)
        hc, tc = clip["contacts"]["heel_" + s], clip["contacts"]["toe_" + s]
        c = "".join("1" if a == "1" or b == "1" else "0" for a, b in zip(hc, tc))
        for i in range(1, n):
            if c[i] == "1" and c[i - 1] == "0":
                strikes.append((i, s, clip["feet"]["heel_" + s][i]))
    strikes.sort()
    steps = [math.hypot(b[2][0] - a[2][0], b[2][1] - a[2][1]) for a, b in zip(strikes, strikes[1:]) if a[1] != b[1]
             and sp[a[0]] > 0.7 * cruise and sp[b[0]] > 0.7 * cruise]
    turns_out, i = [], 0
    while i < n:
        if sp[i] < 0.7 * cruise and 0 < i:
            j = i
            while j < n and sp[j] < 0.7 * cruise:
                j += 1
            if j < n and i > 0:
                hd0 = math.atan2(xs[max(0, i - 3)] - xs[max(0, i - 9)], ys[max(0, i - 3)] - ys[max(0, i - 9)])
                hd1 = math.atan2(xs[min(n - 1, j + 9)] - xs[min(n - 1, j + 3)], ys[min(n - 1, j + 9)] - ys[min(n - 1, j + 3)])
                ang = abs(math.degrees(_wrap(hd1 - hd0)))
                if ang > 90 and i > fps // 2:     # (not the first half second: she starts already walking)
                    turns_out.append({"start_s": round(i / fps, 2), "seconds": round((j - i) / fps, 2), "degrees": round(ang),
                                      "at": [round(xs[(i + j) // 2], 2), round(ys[(i + j) // 2], 2)],
                                      "slowest_m_s": round(min(sp[i:j]), 2)})
            i = j
        i += 1
    xsr = [p[0] for p in hp]
    ysr = [p[1] for p in hp]
    return {"seconds": round(n / fps, 2), "walking_m_s": round(cruise, 2),
            "step_m": round(sorted(steps)[len(steps) // 2], 3) if steps else None,
            "steps": len(strikes), "cadence_per_min": round(len(strikes) / (n / fps) * 60) if n else 0,
            "turns": turns_out, "x_range": [round(min(xsr), 2), round(max(xsr), 2)],
            "y_range": [round(min(ysr), 2), round(max(ysr), 2)], "planted": planted_speed(clip)}


def default_db_path(style):
    return os.path.join(os.environ.get("MUX_LOCOMOTION_DIR", os.path.expanduser("~/.mux/motion/locomotion")), f"db-{style}.json")
