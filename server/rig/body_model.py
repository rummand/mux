# The Performer's body as plain numpy, for fitting it to photos fast (docs/body-fit.md). It reads MakeHuman's own CC0
# data as MPFB ships it (base mesh hm08, macro and region targets, the game_engine rig's joint cubes and skin weights)
# and rebuilds what MPFB does in Blender: vertices = base + the weighted targets that the macro dials select; joints =
# the mean of each joint cube; a pose by forward kinematics and linear blend skinning. No Blender, no MPFB code: the
# macro interpolation is written here from MakeHuman's data file (macrodetails/macro.json), and deploy/body-fit.sh checks
# it against MPFB's own target stack on the Mac. Units: MakeHuman's decimetres, y up, z toward the front.
import gzip, json, math, os
import numpy as np

AGE_FLOOR = 0.34375          # MakeHuman age dial for 18 years (0.1875 = 11 y, 0.5 = 25 y): the hard floor
MACROS = ("gender", "age", "muscle", "weight", "height", "proportions", "cupsize", "firmness")
RACES = ("african", "asian", "caucasian")

# Region targets: name -> (decr target, incr target); a value v in [-1, 1] puts |v| on one of them. MakeHuman's own
# measurement targets, each made to move one tape measure. The first eight are Thread's body handles (named as Thread
# names them); the length ones are what the fit adjusts besides the girths.
TARGETS = {
    "shoulders": ("torso/measure-shoulder-dist-decr", "torso/measure-shoulder-dist-incr"),
    "chest": ("torso/measure-bust-circ-decr", "torso/measure-bust-circ-incr"),
    "waist": ("torso/measure-waist-circ-decr", "torso/measure-waist-circ-incr"),
    "hips": ("torso/measure-hips-circ-decr", "torso/measure-hips-circ-incr"),
    "thighs": ("legs/measure-thigh-circ-decr", "legs/measure-thigh-circ-incr"),
    "calves": ("legs/measure-calf-circ-decr", "legs/measure-calf-circ-incr"),
    "upperArms": ("arms/measure-upperarm-circ-decr", "arms/measure-upperarm-circ-incr"),
    "neck": ("neck/measure-neck-circ-decr", "neck/measure-neck-circ-incr"),
    "upperLegLength": ("legs/measure-upperleg-height-decr", "legs/measure-upperleg-height-incr"),
    "lowerLegLength": ("legs/measure-lowerleg-height-decr", "legs/measure-lowerleg-height-incr"),
    "upperArmLength": ("arms/measure-upperarm-length-decr", "arms/measure-upperarm-length-incr"),
    "lowerArmLength": ("arms/measure-lowerarm-length-decr", "arms/measure-lowerarm-length-incr"),
    "neckHeight": ("neck/measure-neck-height-decr", "neck/measure-neck-height-incr"),
}
HANDLES = ("shoulders", "chest", "waist", "hips", "thighs", "calves", "upperArms", "neck")
# what the photo fit searches besides the macros (girths under clothes are left to the macros and the handles)
FIT_TARGETS = ("shoulders", "waist", "hips", "upperLegLength", "lowerLegLength", "upperArmLength", "lowerArmLength", "neckHeight")
# Thread's dial names -> MakeHuman's macro names
THREAD_DIALS = {"sex": "gender", "age": "age", "height": "height", "weight": "weight", "muscle": "muscle",
                "proportions": "proportions", "bustSize": "cupsize", "firmness": "firmness"}
THREAD_RACES = {"african": "african", "asian": "asian", "european": "caucasian"}


class AgeFloorError(ValueError):
    """A body under 18 was asked for or came out of a fit. Refused, never clamped quietly."""


def age_years(a):
    """MakeHuman's age dial in years (0 -> 1, 0.1875 -> 11, 0.5 -> 25, 1 -> 90), piecewise linear."""
    if a < 0.1875: return 1 + a / 0.1875 * 10
    if a < 0.5: return 11 + (a - 0.1875) / 0.3125 * 14
    return 25 + (a - 0.5) / 0.5 * 65


def age_dial(years):
    if years < 11: return (years - 1) / 10 * 0.1875
    if years < 25: return 0.1875 + (years - 11) / 14 * 0.3125
    return 0.5 + (years - 25) / 65 * 0.5


def clean_macros(m, *, refuse_young=True):
    """Fill defaults, clamp the dials to 0..1, and refuse an age under 18 (never clamped up)."""
    out = {"gender": 0.5, "age": 0.5, "muscle": 0.5, "weight": 0.5, "height": 0.5, "proportions": 0.5,
           "cupsize": 0.5, "firmness": 0.5, "race": {"african": 1 / 3, "asian": 1 / 3, "caucasian": 1 / 3}}
    for k, v in (m or {}).items():
        if k == "race":
            if not isinstance(v, dict): raise ValueError("race: an object of african/asian/caucasian")
            r = {x: max(0.0, float(v.get(x, 0))) for x in RACES}
            s = sum(r.values())
            if s <= 0: raise ValueError("race: the weights sum to 0")
            out["race"] = {x: r[x] / s for x in RACES}
        elif k in MACROS:
            f = float(v)
            if not math.isfinite(f): raise ValueError(f"{k}: not a number")
            out[k] = min(1.0, max(0.0, f))
        else:
            raise ValueError(f"unknown dial {k}")
    if refuse_young and out["age"] < AGE_FLOOR - 1e-9:
        raise AgeFloorError(f"age {out['age']:.3f} is under 18 years ({AGE_FLOOR}); refused")
    return out


def clean_targets(t):
    out = {}
    for k, v in (t or {}).items():
        if k not in TARGETS: raise ValueError(f"unknown target {k}")
        f = float(v)
        if not math.isfinite(f): raise ValueError(f"{k}: not a number")
        out[k] = min(1.0, max(-1.0, f))
    return out


def interpolate(parts, value):
    """One macro's components [(label, weight)] from macro.json's parts (MakeHuman's own breakpoints)."""
    out = []
    for p in parts:
        lo, hi = p["lowest"], p["highest"]
        if lo < value < hi:
            u = (value - lo) / (hi - lo)
            if p.get("low"): out.append((p["low"], round(1 - u, 4)))
            if p.get("high"): out.append((p["high"], round(u, 4)))
    return out


def macro_stack(md, cfg, cutoff=0.01):
    """The targets the macro dials select, with weights: [(path under targets/, weight)]."""
    c = {k: interpolate(cfg["macrotargets"][k]["parts"], md[k]) for k in MACROS}
    out = []
    for race, rw in md["race"].items():
        if rw <= 0.0001: continue
        for a, aw in c["age"]:
            for g, gw in c["gender"]:
                if g != "universal" and rw * gw * aw > cutoff: out.append((f"macrodetails/{race}-{g}-{a}", rw * gw * aw))
    for g, gw in c["gender"]:
        for a, aw in c["age"]:
            for mu, mw in c["muscle"]:
                for we, ww in c["weight"]:
                    base = gw * aw * mw * ww
                    if base > cutoff: out.append((f"macrodetails/universal-{g}-{a}-{mu}-{we}", base))
                    for h, hw in c["height"]:
                        if base * hw > cutoff: out.append((f"macrodetails/height/{g}-{a}-{mu}-{we}-{h}", base * hw))
                    for p, pw in c["proportions"]:
                        if base * pw > cutoff and a != "baby": out.append((f"macrodetails/proportions/{g}-{a}-{mu}-{we}-{p}", base * pw))
                    if g == "female":
                        for cu, cw in c["cupsize"]:
                            for fi, fw in c["firmness"]:
                                w = aw * mw * ww * cw * fw          # breast targets carry no gender weight (MakeHuman's rule)
                                name = f"breast/{g}-{a}-{mu}-{we}-{cu}-{fi}"
                                if w > cutoff and "averagecup-averagefirmness" not in name and a != "baby": out.append((name, w))
    return out


def target_stack(targets):
    out = []
    for k, v in targets.items():
        if abs(v) < 1e-4: continue
        out.append((TARGETS[k][1] if v > 0 else TARGETS[k][0], abs(v)))
    return out


def ranges(spec):
    """'[[a, b], [c, d]]' (MPFB's inclusive vertex ranges, a JSON string or list) -> index array."""
    r = json.loads(spec) if isinstance(spec, str) else spec
    return np.concatenate([np.arange(a, b + 1) for a, b in r]) if r else np.zeros(0, int)


def rot_between(a, b):
    """The smallest rotation taking unit vector a to unit vector b (3x3)."""
    a = a / np.linalg.norm(a); b = b / np.linalg.norm(b)
    v = np.cross(a, b); c = float(np.dot(a, b)); s = np.linalg.norm(v)
    if s < 1e-9:
        if c > 0: return np.eye(3)
        p = np.array([1.0, 0, 0]) if abs(a[0]) < 0.9 else np.array([0, 1.0, 0])
        v = np.cross(a, p); v /= np.linalg.norm(v)
        return 2 * np.outer(v, v) - np.eye(3)
    K = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + K + K @ K * ((1 - c) / (s * s))


def rot_y(deg):
    t = math.radians(deg); c, s = math.cos(t), math.sin(t)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def find_data(start=None):
    """MPFB's data folder (targets/, 3dobjs/, rigs/): $MPFB_DATA, or under Blender's extensions on a Mac."""
    cands = [start, os.environ.get("MPFB_DATA")]
    home = os.path.expanduser("~")
    for v in ("5.3", "5.2", "5.1", "5.0", "4.5", "4.4"):
        cands.append(os.path.join(home, "Library/Application Support/Blender", v, "extensions/blender_org/mpfb/data"))
    for c in cands:
        if c and os.path.isfile(os.path.join(c, "3dobjs", "base.obj")): return c
    raise FileNotFoundError("MPFB data not found (set MPFB_DATA)")


class Body:
    def __init__(self, data_dir=None, rig="game_engine"):
        self.data = find_data(data_dir)
        V, faces, fgroup = [], [], []
        g = None
        with open(os.path.join(self.data, "3dobjs", "base.obj")) as f:
            for line in f:
                if line.startswith("v "): V.append([float(x) for x in line.split()[1:4]])
                elif line.startswith("g "): g = line.split()[1]
                elif line.startswith("f "):
                    faces.append([int(x.split("/")[0]) - 1 for x in line.split()[1:]]); fgroup.append(g)
        self.base = np.asarray(V, np.float32)
        body_faces = [f for f, gg in zip(faces, fgroup) if gg == "body"]
        q = np.asarray([f if len(f) == 4 else f + [f[-1]] for f in body_faces], np.int32)
        self.tris = np.concatenate([q[:, [0, 1, 2]], q[:, [0, 2, 3]]])
        self.tris = self.tris[(self.tris[:, 0] != self.tris[:, 1]) & (self.tris[:, 1] != self.tris[:, 2]) & (self.tris[:, 0] != self.tris[:, 2])]
        self.groups = {k: ranges(v) for k, v in json.load(open(os.path.join(self.data, "mesh_metadata", "basemesh_vertex_groups.json"))).items()}
        self.body = self.groups["body"]
        self.nb = int(self.body.max()) + 1
        self.cfg = json.load(open(os.path.join(self.data, "targets", "macrodetails", "macro.json")))
        self.rig = json.load(open(os.path.join(self.data, "rigs", "standard", f"rig.{rig}.json")))
        wj = json.load(open(os.path.join(self.data, "rigs", "standard", f"weights.{rig}.json")))["weights"]
        self.bones = list(self.rig)
        order, seen = [], set()
        while len(order) < len(self.bones):
            for b in self.bones:
                p = self.rig[b]["parent"]
                if b not in seen and (not p or p in seen): order.append(b); seen.add(b)
        self.order = order
        self.bi = {b: i for i, b in enumerate(self.bones)}
        W = np.zeros((self.nb, len(self.bones)), np.float32)
        for b, lst in wj.items():
            if b not in self.bi: continue
            for vi, w in lst:
                if vi < self.nb: W[vi, self.bi[b]] = w
        s = W.sum(1)
        W[s < 1e-6, self.bi[self.order[0]]] = 1.0
        self.W = W / W.sum(1, keepdims=True)
        self._cache = {}
        arm = [self.bi[b] for b in self.bones if any(k in b for k in ("upperarm", "lowerarm", "hand", "thumb", "index", "middle", "ring", "pinky"))]
        self.arm_vert = self.W[:, arm].sum(1) > 0.5
        leg = [self.bi[b] for b in self.bones if any(k in b for k in ("calf", "foot", "ball"))]
        self.lowleg_vert = self.W[:, leg].sum(1) > 0.5
        self.head_vert = self.W[:, [self.bi["head"]]].sum(1) > 0.5
        self.landmarks = None

    # --- shape ---------------------------------------------------------------------------------------------------------
    def target(self, name):
        d = self._cache.get(name)
        if d is None:
            d = np.zeros_like(self.base)
            p = os.path.join(self.data, "targets", name + ".target.gz")
            with gzip.open(p, "rt") as f:
                rows = [ln.split() for ln in f if ln[:1].isdigit()]
            if rows:
                a = np.asarray(rows, np.float64)
                d[a[:, 0].astype(int)] = a[:, 1:4]
            self._cache[name] = d
        return d

    def shape(self, macros, targets=None, *, refuse_young=True):
        md = clean_macros(macros, refuse_young=refuse_young)
        V = self.base.astype(np.float32).copy()
        for name, w in macro_stack(md, self.cfg) + target_stack(clean_targets(targets)):
            V += np.float32(w) * self.target(name)
        return V

    # --- skeleton ------------------------------------------------------------------------------------------------------
    def _point(self, spec, V):
        if spec["strategy"] == "CUBE": return V[self.groups[spec["cube_name"]]].mean(0)
        if spec["strategy"] == "MEAN": return V[np.asarray(spec["vertex_indices"])].mean(0)
        raise ValueError(spec["strategy"])

    def joints(self, V):
        """Rest heads and tails of every bone, from the joint cubes of this shape: {bone: (head, tail)}."""
        return {b: (self._point(self.rig[b]["head"], V), self._point(self.rig[b]["tail"], V)) for b in self.bones}

    def _landmarks(self, V):
        """Surface points the photo's detector names that are not joints (nose tip, ears, toe tips), found once."""
        if self.landmarks is None:
            b = V[:self.nb]; hv = np.where(self.head_vert)[0]
            eye = (V[self.groups["joint-l-eye"]].mean(0) + V[self.groups["joint-r-eye"]].mean(0)) / 2
            near = hv[np.abs(b[hv, 0]) < 0.08]
            nose = near[np.argmax(b[near, 2] - 3 * np.abs(b[near, 1] - (eye[1] - 0.35)))]
            band = hv[np.abs(b[hv, 1] - (eye[1] - 0.15)) < 0.12]
            le = band[np.argmax(b[band, 0])]; re = band[np.argmin(b[band, 0])]
            top = hv[np.argmax(b[hv, 1])]
            feet = np.where(self.lowleg_vert)[0]
            lt = feet[b[feet, 0] > 0]; rt = feet[b[feet, 0] < 0]
            ltoe = lt[np.argmax(b[lt, 2] - 2 * b[lt, 1])]; rtoe = rt[np.argmax(b[rt, 2] - 2 * b[rt, 1])]
            lh = lt[np.argmin(b[lt, 2] + 2 * b[lt, 1])]; rh = rt[np.argmin(b[rt, 2] + 2 * b[rt, 1])]
            eyes = {}
            for s in "lr":
                c = V[self.groups[f"joint-{s}-eye"]].mean(0)
                eyes[s + "eye"] = int(np.argmin(np.linalg.norm(b - c, axis=1)))
            self.landmarks = {**eyes, "nose": nose, "lear": le, "rear": re, "top": top, "ltoe": ltoe, "rtoe": rtoe, "lheel": lh, "rheel": rh}
        return self.landmarks

    def pose(self, V, J, aims=None, yaw=0.0):
        """Pose the shape: aims {bone: world direction of its head->tail} (others follow their parent), then turn the
        whole body by yaw degrees about the vertical. Returns (posed body vertices, {bone: posed head, tail}, R, P)."""
        aims = aims or {}
        R, P = {}, {}
        for b in self.order:
            h, t = J[b]; p = self.rig[b]["parent"]
            Rp = R[p] if p else np.eye(3)
            P[b] = (P[p] + Rp @ (h - J[p][0])) if p else h.copy()
            if b in aims and np.linalg.norm(t - h) > 1e-6:
                cur = Rp @ (t - h)
                R[b] = rot_between(cur, np.asarray(aims[b], float)) @ Rp
            else:
                R[b] = Rp
        Y = rot_y(yaw); root = J[self.order[0]][0]
        Rs = np.stack([Y @ R[b] for b in self.bones]).astype(np.float32)
        Ps = np.stack([root + Y @ (P[b] - root) for b in self.bones]).astype(np.float32)
        Hs = np.stack([J[b][0] for b in self.bones]).astype(np.float32)
        T = Ps - np.einsum("bij,bj->bi", Rs, Hs)
        M = (self.W @ Rs.reshape(len(self.bones), 9)).reshape(-1, 3, 3)
        X = np.einsum("nij,nj->ni", M, V[:self.nb]) + self.W @ T
        heads = {b: Ps[i] for i, b in enumerate(self.bones)}
        tails = {b: Ps[i] + Rs[i] @ (J[b][1] - J[b][0]) for i, b in enumerate(self.bones)}
        return X, heads, tails

    # --- measurements --------------------------------------------------------------------------------------------------
    def measure(self, V):
        """Tape measurements of a rest-pose shape in cm: height, shoulder breadth, chest, waist and hip girths, inseam."""
        return measure(V[:self.nb], self.arm_vert, self.joints(V))


def iou(a, b):
    """Intersection over union of two boolean masks (0 when both are empty)."""
    a = np.asarray(a, bool); b = np.asarray(b, bool)
    u = np.logical_or(a, b).sum()
    return float(np.logical_and(a, b).sum() / u) if u else 0.0


def cross2(a, b):
    return a[0] * b[1] - a[1] * b[0]


def hull_perimeter(pts):
    """Perimeter of the convex hull of 2-D points (a tape measure goes round the hull, not into hollows)."""
    p = np.unique(np.round(np.asarray(pts, float), 6), axis=0)
    if len(p) < 3: return 0.0
    p = p[np.lexsort((p[:, 1], p[:, 0]))]
    def half(seq):
        h = []
        for q in seq:
            while len(h) >= 2 and cross2(h[-1] - h[-2], q - h[-2]) <= 0: h.pop()
            h.append(q)
        return h
    lo = half(p); up = half(p[::-1])
    hull = np.array(lo[:-1] + up[:-1])
    return float(np.linalg.norm(hull - np.roll(hull, -1, 0), axis=1).sum())


def girth(B, keep, y, slab=0.06):
    s = keep & (np.abs(B[:, 1] - y) < slab)
    return hull_perimeter(B[s][:, [0, 2]]) if s.sum() >= 3 else 0.0


def measure(B, arm_vert, J, scan=24):
    """B: body vertices (decimetres, y up). Heights are found by scanning bands between the joints, like a tailor."""
    floor, top = float(B[:, 1].min()), float(B[:, 1].max())
    torso = ~arm_vert
    sh = (J["upperarm_l"][0] + J["upperarm_r"][0]) / 2
    hip = (J["thigh_l"][0] + J["thigh_r"][0]) / 2
    waist_lo, chest_hi = float(hip[1]), float(sh[1])
    span = chest_hi - waist_lo
    ys = lambda a, b: np.linspace(waist_lo + a * span, waist_lo + b * span, scan)
    chest = max(girth(B, torso, y) for y in ys(0.62, 0.86))
    waist = min(girth(B, torso, y) for y in ys(0.25, 0.55))
    hips = max(girth(B, torso & (B[:, 1] < waist_lo + 0.3 * span), y) for y in np.linspace(waist_lo - 0.18 * span, waist_lo + 0.12 * span, scan))
    s = np.abs(B[:, 1] - sh[1]) < 0.15
    shoulder = float(np.ptp(B[s & torso][:, 0])) if (s & torso).sum() else 0.0
    mid = (np.abs(B[:, 0]) < 0.06) & (B[:, 1] < hip[1]) & (B[:, 1] > (J["calf_l"][0][1]))
    crotch = float(B[mid][:, 1].min()) if mid.sum() else float(hip[1])
    cm = lambda d: round(10 * d, 1)
    return {"height_cm": cm(top - floor), "shoulder_cm": cm(shoulder), "chest_cm": cm(chest), "waist_cm": cm(waist),
            "hips_cm": cm(hips), "inseam_cm": cm(crotch - floor)}
