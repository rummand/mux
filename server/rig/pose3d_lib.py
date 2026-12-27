"""Video → 3D body motion, the "rtmw-motionbert" engine's arithmetic (docs/motion.md, "Video → motion"). Standard
library only, so its tests run anywhere; the models live in video_pose3d.py, which runs in the pose3d venv.

The pipeline:
1. RTMW whole-body 2D joints per frame (COCO-WholeBody, 133 points), keeping one person (`pick_box`).
2. COCO → Human3.6M's 17 joints (`coco_to_h36m`), the order MotionBERT reads, and the feet's heels and big toes.
3. MotionBERT lifts 243-frame windows to 3D (`windows`, `mb_input`). Its output follows the picture: x and y are the
   2D joints in its units (half the picture's short side), z is depth in the same units.
4. `landmarks_from_lift`: per-frame metric scale from the leg's length (a person's legs don't change length, so the
   leg's size in the picture says how far away they are), "up" from the legs, the root path from perspective (the hips'
   place in the picture and their distance), the focal length fitted so a standing foot stays put, then 33 MediaPipe-
   style points per frame so motion_lib.clip_from_landmarks turns them into a clip like any other.
5. `apply_root` puts the path on the clip in place of the one clip_from_landmarks walks from the feet, when the
   perspective path is the better one (`choose_root`).

Axes here are the picture's, as MediaPipe's world landmarks: x to the picture's right, y down, z away from the camera.
"""
import math

import motion_lib as ML

# COCO-WholeBody's first 23 points (body 17, feet 6)
COCO = {"nose": 0, "eye_l": 1, "eye_r": 2, "ear_l": 3, "ear_r": 4, "shoulder_l": 5, "shoulder_r": 6, "elbow_l": 7, "elbow_r": 8,
        "wrist_l": 9, "wrist_r": 10, "hip_l": 11, "hip_r": 12, "knee_l": 13, "knee_r": 14, "ankle_l": 15, "ankle_r": 16,
        "bigtoe_l": 17, "smalltoe_l": 18, "heel_l": 19, "bigtoe_r": 20, "smalltoe_r": 21, "heel_r": 22}
HAND0 = {"l": 91, "r": 112}      # COCO-WholeBody's 21 points per hand start here: 0 wrist, thumb 1-4, index 5-8, middle
FINGERS = {"index": (5, 6, 7, 8), "middle": (9, 10, 11, 12), "ring": (13, 14, 15, 16), "pinky": (17, 18, 19, 20)}
# Human3.6M's 17 joints in MotionBERT's order
H36M = ("root", "hip_r", "knee_r", "ankle_r", "hip_l", "knee_l", "ankle_l", "spine", "thorax", "nose", "head",
        "shoulder_l", "elbow_l", "wrist_l", "shoulder_r", "elbow_r", "wrist_r")
J = {n: i for i, n in enumerate(H36M)}
FLIP = (0, 4, 5, 6, 1, 2, 3, 7, 8, 9, 10, 14, 15, 16, 11, 12, 13)   # H36M index → its mirror
MB_LEN = 243


def _mid(a, b):
    return [(a[i] + b[i]) / 2 for i in range(len(a))]


def coco_to_h36m(kp, sc):
    """COCO(-WholeBody) 2D points [[x, y], …] and scores → 17 × [x, y, score] in H36M order. The root is the hips'
    middle, the thorax the shoulders', the spine halfway between (as MotionBERT's own Halpe mapping); the head's top,
    which COCO lacks, is above the ears by half the thorax→ears distance."""
    P = {n: (float(kp[i][0]), float(kp[i][1]), float(sc[i])) for n, i in COCO.items() if i < len(kp)}
    root = _mid(P["hip_l"], P["hip_r"])
    thorax = _mid(P["shoulder_l"], P["shoulder_r"])
    ears = _mid(P["ear_l"], P["ear_r"])
    head = [ears[0] + 0.5 * (ears[0] - thorax[0]), ears[1] + 0.5 * (ears[1] - thorax[1]), min(ears[2], thorax[2])]
    spine = _mid(root, thorax)
    root[2] = min(P["hip_l"][2], P["hip_r"][2])
    thorax[2] = min(P["shoulder_l"][2], P["shoulder_r"][2])
    spine[2] = min(root[2], thorax[2])
    out = {"root": root, "thorax": thorax, "head": head, "spine": spine}
    for n in H36M:
        if n not in out:
            out[n] = list(P[n])
    return [out[n] for n in H36M]


def feet2d(kp, sc):
    """The heels and big toes in the picture: {heel_l: [x, y, score], toe_l, heel_r, toe_r}."""
    return {f"{k}_{s}": [float(kp[COCO[f'{c}_{s}']][0]), float(kp[COCO[f'{c}_{s}']][1]), float(sc[COCO[f'{c}_{s}']])]
            for s in "lr" for k, c in (("heel", "heel"), ("toe", "bigtoe"))}


def parts2d(kp, sc):
    """What the body's 17 points leave out, for the hands, fingers and head: the feet (`feet2d`), both hands' 21 points
    [x, y, score] and the ears."""
    out = feet2d(kp, sc)
    for s in "lr":
        h0 = HAND0[s]
        out[f"hand_{s}"] = [[float(kp[h0 + i][0]), float(kp[h0 + i][1]), float(sc[h0 + i])] for i in range(21)] if len(kp) >= h0 + 21 else None
        out[f"ear_{s}"] = [float(kp[COCO[f"ear_{s}"]][0]), float(kp[COCO[f"ear_{s}"]][1]), float(sc[COCO[f"ear_{s}"]])]
    return out


def _chord_ratio(deg):
    """A finger's tip-to-knuckle distance ÷ its length when each of its three joints bends `deg` (equal phalanges)."""
    x = y = 0.0
    a = 0.0
    for _ in range(3):
        x += math.cos(a)
        y += math.sin(a)
        a += math.radians(deg)
    return math.hypot(x, y) / 3


_RATIO = [(d, _chord_ratio(d)) for d in range(0, 91, 2)]


def finger_curl_deg(hand, min_score=2.0, min_px=10.0):
    """The hand's 21 points in the picture → each finger joint's mean bend in degrees (0 = straight), from how short
    each finger's tip-to-knuckle chord is against its length; None when the hand is unclear or too small to read."""
    if not hand:
        return None
    pts = [hand[i] for f in FINGERS.values() for i in f]
    if sum(p[2] for p in pts) / len(pts) < min_score:
        return None
    d2 = lambda a, b: math.hypot(a[0] - b[0], a[1] - b[1])  # noqa: E731
    if d2(hand[0], hand[9]) < min_px:
        return None
    bends = []
    for m, p, d, t in FINGERS.values():
        L = d2(hand[m], hand[p]) + d2(hand[p], hand[d]) + d2(hand[d], hand[t])
        if L <= 1e-6:
            continue
        r = min(1.0, d2(hand[m], hand[t]) / L)
        bends.append(min(_RATIO, key=lambda e: abs(e[1] - r))[0])
    return sum(bends) / len(bends) if bends else None


def curl_track(per_frame, default=12.0, k=3):
    """Per-frame curls (None where unread) → a smooth track, the gaps from their neighbours, `default` with none."""
    good = [i for i, c in enumerate(per_frame) if c is not None]
    if not good:
        return [default] * len(per_frame)
    filled = [per_frame[i] if per_frame[i] is not None else per_frame[min(good, key=lambda g: abs(g - i))] for i in range(len(per_frame))]
    return [round(max(0.0, min(85.0, c)), 1) for c in running(filled, k)]


def iou(a, b):
    """Two boxes [x0, y0, x1, y1] → intersection over union."""
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0.0


def pick_box(boxes, prev, size):
    """The walker's box among this frame's person boxes: the one that overlaps the last frame's most (IoU ≥ 0.2), else
    the one nearest it if it is close (under half its height away); with none before, the biggest box weighted toward
    the picture's centre. None when nothing fits (the walker left or is hidden)."""
    boxes = [list(map(float, b[:4])) for b in boxes if (b[2] - b[0]) > 4 and (b[3] - b[1]) > 8]
    if not boxes:
        return None
    w, h = size
    if prev is None:
        def score(b):
            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            off = math.hypot((cx - w / 2) / w, (cy - h / 2) / h)
            return (b[2] - b[0]) * (b[3] - b[1]) * (1.0 - min(0.8, off))
        return max(boxes, key=score)
    best = max(boxes, key=lambda b: iou(b, prev))
    if iou(best, prev) >= 0.2:
        return best
    pc = ((prev[0] + prev[2]) / 2, (prev[1] + prev[3]) / 2)
    near = min(boxes, key=lambda b: math.hypot((b[0] + b[2]) / 2 - pc[0], (b[1] + b[3]) / 2 - pc[1]))
    d = math.hypot((near[0] + near[2]) / 2 - pc[0], (near[1] + near[3]) / 2 - pc[1])
    return near if d < 0.5 * (prev[3] - prev[1]) else None


def fill_gaps(seq):
    """Frames with no person (None) take the nearest frame that has one; the share found is returned too."""
    good = [i for i, f in enumerate(seq) if f is not None]
    if not good:
        return seq, 0.0
    out = [seq[i] if seq[i] is not None else seq[min(good, key=lambda g: abs(g - i))] for i in range(len(seq))]
    return out, len(good) / len(seq)


def score_to_conf(s, full=0.6):
    """RTMW's scores (not 0..1; a clear joint scores 0.6 and up on our renders) → MotionBERT's 0..1 confidence."""
    return max(0.0, min(1.0, s / full))


def mb_input(seq17, size, full=0.6):
    """17 × [x, y, score] per frame (pixels) → MotionBERT's input: x, y about the picture's centre in units of half the
    short side (its "pixel" mode, which keeps the person's size, so the depth path survives), confidence 0..1."""
    w, h = size
    u = min(w, h) / 2.0
    return [[[(p[0] - w / 2) / u, (p[1] - h / 2) / u, score_to_conf(p[2], full)] for p in f] for f in seq17]


def windows(n, length=MB_LEN, overlap=60):
    """Windows [a, b) of at most `length` frames covering 0..n, overlapping by `overlap`, and per window the weight of
    each of its frames (ramps over the overlaps, so stitched windows cross-fade)."""
    if n <= length:
        return [(0, n, [1.0] * n)]
    step = length - overlap
    starts = list(range(0, n - length, step)) + [n - length]
    out = []
    for k, a in enumerate(starts):
        b = a + length
        wts = []
        for i in range(a, b):
            w = 1.0
            if k > 0 and i < starts[k - 1] + length:            # overlap with the previous window: ramp in
                lo, hi = a, starts[k - 1] + length
                w = min(w, (i - lo + 1) / (hi - lo + 1))
            if k + 1 < len(starts) and i >= starts[k + 1]:      # overlap with the next: ramp out
                lo, hi = starts[k + 1], b
                w = min(w, (hi - i) / (hi - lo + 1))
            wts.append(w)
        out.append((a, b, wts))
    return out


def stitch(parts, n):
    """[(a, b, weights, frames)] → n frames, each the weighted mean of the windows that cover it."""
    acc = [None] * n
    tot = [0.0] * n
    for a, b, wts, fr in parts:
        for i in range(a, b):
            w = wts[i - a]
            p = fr[i - a]
            if acc[i] is None:
                acc[i] = [[0.0, 0.0, 0.0] for _ in p]
            for j, q in enumerate(p):
                for c in range(3):
                    acc[i][j][c] += w * q[c]
            tot[i] += w
    return [[[c / tot[i] for c in q] for q in acc[i]] for i in range(n)]


# ── From the lifted 3D joints to metric landmarks and a root path ─────────────────────────────────────────────────

def running(xs, k, how="mean"):
    out = []
    for i in range(len(xs)):
        win = sorted(xs[max(0, i - k):i + k + 1]) if how == "median" else xs[max(0, i - k):i + k + 1]
        out.append(win[len(win) // 2] if how == "median" else sum(win) / len(win))
    return out


def leg_len(f):
    """The mean of both legs' hip→knee→ankle length in one frame of 17 H36M points."""
    v = lambda a, b: ML.vlen(ML.vsub(f[J[a]], f[J[b]]))  # noqa: E731
    return (v("hip_l", "knee_l") + v("knee_l", "ankle_l") + v("hip_r", "knee_r") + v("knee_r", "ankle_r")) / 2


def stance_phases(ankle_h, min_len=3, hyst=0.02):
    """Which ankle stands, per frame (the lower, changing only when the other is lower by `hyst` metres), as runs:
    [(side, a, b)] with b exclusive: whole stances (not cut by the clip's ends), each cut to its middle half, those
    shorter than `min_len` dropped."""
    n = len(ankle_h["l"])
    if not n:
        return []
    stand = "l" if ankle_h["l"][0] <= ankle_h["r"][0] else "r"
    side = []
    for i in range(n):
        o = "r" if stand == "l" else "l"
        if ankle_h[o][i] < ankle_h[stand][i] - hyst:
            stand = o
        side.append(stand)
    runs, a = [], 0
    for i in range(1, n + 1):
        if i == n or side[i] != side[a]:
            # whole stances only (one cut by the clip's start or end would count as a step), and only the run's
            # middle: at its ends the other foot is landing or the standing one already lifting
            q = (i - a) // 4
            if a > 0 and i < n and i - a - 2 * q >= min_len:
                runs.append((side[a], a + q, i - q))
            a = i
    return runs


def fit_focal(inv_k, ank_z, phases, size, default_fov=50.0):
    """The focal length (pixels) that keeps a standing foot still along the camera's axis. The hips' distance is
    f/k(t), with k the person's pixels per metre, so a standing ankle's depth is f·(1/k) + its depth about the hips;
    across each stance that should not change, which is linear in f. Returns (f, how): "fit" when the person's
    distance changes enough (≥ 12 %) to measure it, else the focal length of a `default_fov`° lens ("default")."""
    w, _h = size
    f0 = 0.5 * w / math.tan(math.radians(default_fov) / 2)
    lo, hi = min(inv_k), max(inv_k)
    if lo <= 0 or hi / lo < 1.12:
        return f0, "default"
    num = den = 0.0
    for s, a, b in phases:
        b = b - 1
        d_inv = inv_k[b] - inv_k[a]
        d_z = ank_z[s][b] - ank_z[s][a]
        num += d_inv * d_z
        den += d_inv * d_inv
    if den <= 0:
        return f0, "default"
    f = -num / den
    if not 0.4 * w <= f <= 10 * w:
        return f0, "default"
    return f, "fit"


STEP_OF_LEG = 0.70   # a walking step ÷ the leg (hip to ankle): CMU's normal walk 35_01 and stylized 142_18 both 0.70


def focal_from_steps(inv_k, cam_xy, phases, size, leg_m, default_fov=50.0, step_of_leg=STEP_OF_LEG):
    """The focal length (pixels) from the walk itself: between the first and the last standing phase the walker took
    len(phases) - 1 steps, each about `step_of_leg` legs long, so the hips went that far. Across the picture that
    distance is (x, y) / k, whatever the lens; along it, f · Δ(1/k). Returns (f, how): "steps" when the person's
    distance changes enough (≥ 12 %) and the steps say more than the sideways travel, else a `default_fov`° lens
    ("default"). The lifted legs can't tell it: MotionBERT gives a leg swinging toward the camera about half its depth
    (measured on our own renders, docs/motion.md), so a standing foot's depth fit comes out half the focal length."""
    w, _h = size
    f0 = 0.5 * w / math.tan(math.radians(default_fov) / 2)
    if len(phases) < 3:
        return f0, "default"
    a = (phases[0][1] + phases[0][2]) // 2
    b = (phases[-1][1] + phases[-1][2]) // 2
    lo, hi = min(inv_k[a], inv_k[b]), max(inv_k[a], inv_k[b])
    if lo <= 0 or hi / lo < 1.12:
        return f0, "default"
    D = (len(phases) - 1) * step_of_leg * leg_m
    dxy2 = (cam_xy[b][0] - cam_xy[a][0]) ** 2 + (cam_xy[b][1] - cam_xy[a][1]) ** 2
    if D * D <= dxy2:
        return f0, "default"
    f = math.sqrt(D * D - dxy2) / (hi - lo)
    if not 0.4 * w <= f <= 15 * w:
        return f0, "default"
    return f, "steps"


LEG_CHAINS = (("hip_l", "knee_l"), ("knee_l", "ankle_l"), ("hip_r", "knee_r"), ("knee_r", "ankle_r"))


def fix_limb_depth(rel, chains=LEG_CHAINS, q=0.9):
    """Each bone keeps its length along the camera's axis: MotionBERT keeps a leg's direction across the picture and
    the sign of its depth but gives about half the depth (a leg swinging toward the camera looks shorter in the
    picture than its length says). The bone's length is its `q`-quantile over the clip; its depth is rebuilt from that
    and its picture-plane part, with the model's sign. In place, parents first."""
    n = len(rel)
    for a, b in chains:
        ia, ib = J[a], J[b]
        lens = sorted(ML.vlen(ML.vsub(f[ib], f[ia])) for f in rel)
        L = lens[min(n - 1, int(q * n))]
        for f in rel:
            d = ML.vsub(f[ib], f[ia])
            xy = d[0] * d[0] + d[1] * d[1]
            dz = math.copysign(math.sqrt(L * L - xy), d[2]) if xy < L * L else d[2]
            moved = ML.vsub((f[ia][0] + d[0], f[ia][1] + d[1], f[ia][2] + dz), f[ib])
            # what hangs below the bone (the ankle below the knee) moves with its end
            f[ib] = ML.vadd(f[ib], moved)
            if b.startswith("knee"):
                ank = J["ankle_" + b[-1]]
                f[ank] = ML.vadd(f[ank], moved)
    return rel


def _up_rot(up):
    """The rotation turning `up` (picture axes) to straight up, (0, -1, 0)."""
    return ML.qarc(ML.vnorm(up), (0.0, -1.0, 0.0))


def landmarks_from_lift(pose3d, kp2d, feet, size, fps, leg_m=0.85, focal=None, depth_fix=None):
    """MotionBERT's 3D joints (T × 17 × 3, its units), the 2D joints (T × 17 × [x, y, score], pixels) and the other
    parts (T × `parts2d`: feet, hands, ears) → {frames: T × 33 MediaPipe-style world points in metres about the hips
    (x right, y down, z away, turned so the person stands upright), root: T × [x, y, z] the hips' path in the same axes
    (from perspective), stance: the standing phases, focal, focal_how, slide: how far standing feet slide along that
    path ÷ how far the hips travel, leg_px: the leg's mean length in pixels, curl: {l, r} each finger joint's bend in
    degrees per frame}."""
    n = len(pose3d)
    w, h = size
    U = min(w, h) / 2.0
    legs = running(running([leg_len(f) for f in pose3d], max(2, int(fps * 0.25)), "median"), max(2, int(fps * 0.5)))
    s = [leg_m / max(1e-6, L) for L in legs]                                   # metres per model unit
    k = [L * U / leg_m for L in legs]                                           # pixels per metre at the hips
    rel = [[ML.vscale(ML.vsub(p, f[0]), s[i]) for p in f] for i, f in enumerate(pose3d)]
    if depth_fix is None:
        import os
        depth_fix = os.environ.get("MUX_POSE3D_DEPTH_FIX") == "1"
    if depth_fix:
        fix_limb_depth(rel)
    # up: the legs' mean over the clip, from the ankles' middle to the hips (a walk's feet are as far ahead as behind)
    up = (0.0, 0.0, 0.0)
    for f in rel:
        up = ML.vadd(up, ML.vnorm(ML.vsub(f[J["root"]], _mid(f[J["ankle_l"]], f[J["ankle_r"]]))))
    q = _up_rot(up if ML.vlen(up) > 1e-6 else (0, -1, 0))
    relU = [[ML.qrot(q, p) for p in f] for f in rel]
    ank_h = {sd: [-f[J[f"ankle_{sd}"]][1] for f in relU] for sd in "lr"}
    phases = stance_phases(ank_h)
    # the root's path by perspective: across the picture from where the hips are, along it from their distance
    root2 = running([kp2d[i][J["root"]][0] for i in range(n)], 1)
    root2y = running([kp2d[i][J["root"]][1] for i in range(n)], 1)
    inv_k = [1.0 / x for x in k]
    ank_z = {sd: [f[J[f"ankle_{sd}"]][2] for f in rel] for sd in "lr"}
    cam_xy = [((root2[i] - w / 2) * inv_k[i], (root2y[i] - h / 2) * inv_k[i]) for i in range(n)]
    f_fit, fit_how = fit_focal(inv_k, ank_z, phases, size)
    if focal:
        f_px, how = float(focal), "given"
    else:
        f_px, how = focal_from_steps(inv_k, cam_xy, phases, size, leg_m)
    # the path in the camera's axes: a level camera (the floor's normal is the picture's up); the body alone is turned
    # upright by q (MotionBERT leans a far, level-seen body back)
    cam = [(cam_xy[i][0], cam_xy[i][1], f_px * inv_k[i]) for i in range(n)]
    root = [ML.vsub(c, cam[0]) for c in cam]
    # how far each standing ankle slides along this path, against how far the hips go
    slide = travel = 0.0
    for sd, a, b in phases:
        b = b - 1
        pa = ML.vadd(root[a], relU[a][J[f"ankle_{sd}"]])
        pb = ML.vadd(root[b], relU[b][J[f"ankle_{sd}"]])
        slide += math.hypot(pb[0] - pa[0], pb[2] - pa[2])
        travel += math.hypot(root[b][0] - root[a][0], root[b][2] - root[a][2])
    steps = max(0, len(phases) - 1)
    span = (phases[-1][1] + phases[-1][2]) / 2 - (phases[0][1] + phases[0][2]) / 2 if steps else 0
    speed = steps * STEP_OF_LEG * leg_m / (span / fps) if span > 0 else 0.0
    frames = [mp_points(relU[i], feet[i] if feet else None, k[i], q, leg_m) for i in range(n)]
    curl = {sd: curl_track([finger_curl_deg(feet[i].get(f"hand_{sd}")) if feet and feet[i] else None for i in range(n)]) for sd in "lr"}
    return {"frames": frames, "root": root, "curl": curl, "stance": phases, "focal": f_px, "focal_how": how,
            "focal_fit": round(f_fit, 1) if fit_how == "fit" else None, "steps": steps, "step_speed": round(speed, 3),
            "slide": round(slide / travel, 3) if travel > 1e-6 else None, "leg_px": sum(L * U for L in legs) / n,
            "up_tilt_deg": round(ML.qangle(q), 1)}


def _depth_pick(v, length, prefer):
    """A bone seen in the picture as `v` (metres, upright picture axes, its depth unknown) with this real `length`: its
    depth from the length, on the side nearer `prefer` (a direction); None when the picture says it is longer."""
    a2 = v[0] * v[0] + v[1] * v[1]
    if a2 >= length * length:
        return None
    dz = math.sqrt(length * length - a2)
    c1, c2 = (v[0], v[1], dz), (v[0], v[1], -dz)
    return ML.vnorm(c1 if ML.vdot(c1, prefer) >= ML.vdot(c2, prefer) else c2)


def _px_to_m(a, b, k, q):
    return ML.qrot(q, ((b[0] - a[0]) / k, (b[1] - a[1]) / k, 0.0))


def mp_points(f, ft, k, q, leg_m):
    """17 metric H36M points (upright, picture axes) → MediaPipe's 33 (motion_lib.MP names the ones it reads).
    - Ears: from RTMW's ears in the picture when both are clear (their depth from the head's width, on the side that
      keeps the nose in front, so the head's turn is read from the face), else from the head's frame (top, nose).
    - Hands: the knuckles of the index and little fingers from RTMW's hand points (depth from the hand's length, on the
      side nearer the forearm), so the wrist bends as seen; else the forearm extended.
    - Heels and toes: the feet's direction in the picture (RTMW's heel and big toe) with their depth from the foot's
      length, pointing the way the body faces.
    Unread points are the nose."""
    P = {n: f[J[n]] for n in H36M}
    UP = (0.0, -1.0, 0.0)
    left = ML.vsub(P["hip_l"], P["hip_r"])
    fwd = ML.vcross(left, UP)                         # facing the camera: left = +x, up = -y → forward = -z
    fwd = ML.vnorm((fwd[0], 0.0, fwd[2])) if math.hypot(fwd[0], fwd[2]) > 1e-6 else (0.0, 0.0, -1.0)
    up_h = ML.vnorm(ML.vsub(P["head"], P["thorax"]))
    nose_off = ML.vsub(P["nose"], _mid(P["head"], P["thorax"]))
    fwd_h = ML.vsub(nose_off, ML.vscale(up_h, ML.vdot(nose_off, up_h)))
    fwd_h = ML.vnorm(fwd_h) if ML.vlen(fwd_h) > 1e-6 else fwd
    left_h = ML.vnorm(ML.vcross(up_h, fwd_h))
    sc = leg_m / 0.85
    if ft and ft.get("ear_l") and min(ft["ear_l"][2], ft["ear_r"][2]) > 3.0:
        v = _px_to_m(ft["ear_r"], ft["ear_l"], k, q)
        d = _depth_pick(v, 0.15 * sc, left_h)
        if d is not None:
            # keep it across the head's own up, and the nose in front (left × up = forward)
            d = ML.vnorm(ML.vsub(d, ML.vscale(up_h, ML.vdot(d, up_h))))
            if ML.vdot(ML.vcross(d, up_h), fwd_h) > 0:
                left_h = d
    ear_mid = ML.vadd(P["thorax"], ML.vscale(ML.vsub(P["head"], P["thorax"]), 0.6))
    pts = {"nose": P["nose"], "ear_l": ML.vadd(ear_mid, ML.vscale(left_h, 0.075 * sc)),
           "ear_r": ML.vsub(ear_mid, ML.vscale(left_h, 0.075 * sc))}
    for sd in "lr":
        for n in ("shoulder", "elbow", "wrist", "hip", "knee", "ankle"):
            pts[f"{n}_{sd}"] = P[f"{n}_{sd}"]
        fa = ML.vnorm(ML.vsub(P[f"wrist_{sd}"], P[f"elbow_{sd}"]))
        hand = ML.vadd(P[f"wrist_{sd}"], ML.vscale(fa, 0.08 * sc))
        pts[f"index_{sd}"] = pts[f"pinky_{sd}"] = hand
        hp = ft.get(f"hand_{sd}") if ft else None
        if hp and min(hp[0][2], hp[5][2], hp[17][2]) > 2.0:
            got = {}
            for name, i in (("index", 5), ("pinky", 17)):
                d = _depth_pick(_px_to_m(hp[0], hp[i], k, q), 0.085 * sc, fa)
                if d is not None and ML.vdot(d, fa) > -0.2:          # a wrist bent back past 100° is a misread
                    got[name] = ML.vadd(P[f"wrist_{sd}"], ML.vscale(d, 0.085 * sc))
            if len(got) == 2:
                pts[f"index_{sd}"], pts[f"pinky_{sd}"] = got["index"], got["pinky"]
        Lf = 0.24 * leg_m
        d = fwd
        if ft and min(ft[f"heel_{sd}"][2], ft[f"toe_{sd}"][2]) > 3.0:
            dd = _depth_pick(_px_to_m(ft[f"heel_{sd}"], ft[f"toe_{sd}"], k, q), Lf, fwd)
            if dd is not None:
                d = dd
        heel = ML.vadd(ML.vadd(P[f"ankle_{sd}"], ML.vscale(UP, -0.07 * sc)), ML.vscale(d, -0.045 * sc))
        pts[f"heel_{sd}"] = heel
        pts[f"toe_{sd}"] = ML.vadd(heel, ML.vscale(d, Lf))
    out = [[round(c, 4) for c in pts["nose"]] for _ in range(33)]
    for name, i in ML.MP.items():
        out[i] = [round(c, 4) for c in pts[name]]
    return out


# ── The root path onto a clip ─────────────────────────────────────────────────────────────────────────────────────

def resample(path, src_fps, fps, n):
    """A per-source-frame path → n frames at `fps` (linear)."""
    m = len(path)
    out = []
    for f in range(n):
        x = f / fps * src_fps
        i = min(int(x), m - 1)
        j = min(i + 1, m - 1)
        out.append(ML.vlerp(path[i], path[j], x - i))
    return out


def apply_root(clip, root_mp, src_fps):
    """Replace the clip's hips path across the floor with `root_mp` (picture axes, metres, per source frame; turned
    to the clip's canonical axes like motion_lib.mp_to_canon), smoothed over 1/6 s; the feet move with the hips, then
    the floor and the contacts are worked out again."""
    n, fps = clip["frames"], clip["fps"]
    path = [ML.mp_to_canon(p) for p in resample(root_mp, src_fps, fps, n)]
    path = ML.smooth_track(path, max(1, fps // 12))
    o = path[0]
    old = clip["hips"]
    new = [(p[0] - o[0], p[1] - o[1], h[2]) for p, h in zip(path, old)]
    clip["feet"] = {k: [ML.vadd(q, (nw[0] - od[0], nw[1] - od[1], 0.0)) for q, nw, od in zip(ps, new, old)] for k, ps in clip["feet"].items()}
    clip["hips"] = new
    ML.ground(clip)
    clip["contacts"] = ML.contacts(clip)
    return clip


def apply_curl(clip, curl, src_fps):
    """The hands' finger curl (degrees per source frame, per side) onto the clip as its optional `curl` field."""
    n, fps = clip["frames"], clip["fps"]
    clip["curl"] = {sd: [round(p[0], 1) for p in resample([(c, 0.0, 0.0) for c in curl[sd]], src_fps, fps, n)] for sd in "lr"}
    return clip


def choose_root(lift):
    """Which hips path a clip keeps:
    - "perspective": the hips' place and distance in the picture, when they travel at least half as far as the steps
      say (a still camera);
    - "steps": a straight walk the way the body faces at the steps' pace (len(stance) - 1 steps of STEP_OF_LEG legs),
      when the camera kept the walker the same size in the picture (zooming or following) so perspective can't see it;
    - "contacts": motion_lib walks the hips from the standing foot, when there are too few steps to count."""
    root, st, sp = lift.get("root"), lift.get("stance") or [], lift.get("step_speed") or 0
    if len(st) < 3 or not root or sp <= 0:
        return "contacts"
    a = (st[0][1] + st[0][2]) // 2
    b = (st[-1][1] + st[-1][2]) // 2
    seen = math.hypot(root[b][0] - root[a][0], root[b][2] - root[a][2])
    return "perspective" if seen >= 0.5 * (len(st) - 1) * STEP_OF_LEG * 0.85 else "steps"


def apply_steps(clip, speed):
    """A straight walk at `speed` m/s the way the pelvis faces on average (the clip's own sway and bob kept)."""
    n, fps = clip["frames"], clip["fps"]
    fx = fy = 0.0
    for q in clip["rot"]["pelvis"]:
        v = ML.qrot(q, ML.FWD)
        fx += v[0]
        fy += v[1]
    d = math.hypot(fx, fy) or 1.0
    fx, fy = fx / d, fy / d
    old = clip["hips"]
    new = [(fx * speed * f / fps, fy * speed * f / fps, h[2]) for f, h in enumerate(old)]
    clip["feet"] = {k: [ML.vadd(q, (nw[0] - od[0], nw[1] - od[1], 0.0)) for q, nw, od in zip(ps, new, old)] for k, ps in clip["feet"].items()}
    clip["hips"] = new
    ML.ground(clip)
    clip["contacts"] = ML.contacts(clip)
    return clip


def travel_m(clip):
    hp = clip["hips"]
    return math.hypot(hp[-1][0] - hp[0][0], hp[-1][1] - hp[0][1])
