"""A learned clip against the clip it was learned from (our own render of a capture, where the true motion is known):
how far it travels, its stride, its knee bend and each joint's angle error. Standard library only.

  python pose3d_measure.py <truth clip.json> <learned clip.json>

Prints one JSON line. Lengths are in the truth's scale: a learned clip's lengths are taken by its own leg (leg_m) and
given back at the truth's, because retargeting scales a clip's root by the target's leg ÷ the clip's leg.
"""
import json, math, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import motion_lib as ML  # noqa: E402

BONES = ("pelvis", "spine_03", "head", "thigh_l", "calf_l", "foot_l", "thigh_r", "calf_r", "foot_r",
         "upperarm_l", "lowerarm_l", "hand_l", "upperarm_r", "lowerarm_r", "hand_r")
ARMS = {"shoulder": "upperarm", "elbow": "lowerarm", "wrist": "hand"}   # the joint ← the bone it turns


def travel(c):
    hp = c["hips"]
    return math.hypot(hp[-1][0] - hp[0][0], hp[-1][1] - hp[0][1])


def strides(c):
    """Distances between one foot's successive landings (the heel's contact starting), both feet, in metres."""
    out = []
    for s in "lr":
        on = c["contacts"][f"heel_{s}"]
        lands = [i for i in range(1, len(on)) if on[i] == "1" and on[i - 1] == "0"]
        if on and on[0] == "1":
            lands = [0] + lands
        ps = c["feet"][f"heel_{s}"]
        for a, b in zip(lands, lands[1:]):
            out.append(math.hypot(ps[b][0] - ps[a][0], ps[b][1] - ps[a][1]))
    return out


def knee(c, s, f):
    """The knee's bend in degrees (0 = straight) at frame f."""
    t = ML.qrot(c["rot"][f"thigh_{s}"][f], ML.CANON_DIR[f"thigh_{s}"])
    k = ML.qrot(c["rot"][f"calf_{s}"][f], ML.CANON_DIR[f"calf_{s}"])
    return math.degrees(math.acos(max(-1.0, min(1.0, ML.vdot(ML.vnorm(t), ML.vnorm(k))))))


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(p * len(xs)))]


def knee_range(c):
    out = []
    for s in "lr":
        ks = [knee(c, s, f) for f in range(c["frames"])]
        out.append(pct(ks, 0.95) - pct(ks, 0.05))
    return sum(out) / 2


def local(c, b, f):
    """A bone's rotation in its parent's frame (the pelvis: with the walk's heading taken out)."""
    q = c["rot"][b][f]
    p = ML.CANON_PARENT[b]
    if p is None:
        return q
    return ML.qmul(ML.qconj(c["rot"][p][f]), q)


def joint_errors(a, b, lag_max=4):
    """Mean angle (degrees) between the two clips' local bone rotations, per bone, at the time shift that fits best."""
    n = min(a["frames"], b["frames"])
    best = None
    for lag in range(-lag_max, lag_max + 1):
        errs = {}
        for bone in BONES:
            e = [ML.qangle(ML.qmul(ML.qconj(local(a, bone, f)), local(b, bone, f + lag)))
                 for f in range(max(0, -lag), min(n, b["frames"] - lag))]
            errs[bone] = sum(e) / len(e)
        tot = sum(errs.values()) / len(errs)
        if best is None or tot < best[0]:
            best = (tot, lag, errs)
    return best


def direction_errors(a, b, lag, bones=("upperarm", "lowerarm", "hand", "thigh", "calf")):
    """Mean angle (degrees) between where each limb points in the two clips (world directions, both walking toward
    -y), both sides averaged: what the eye sees of an arm or a leg, whatever its parent did."""
    n = min(a["frames"], b["frames"] - lag) if lag >= 0 else min(a["frames"] + lag, b["frames"])
    out = {}
    for bone in bones:
        e = []
        for s in "lr":
            nm = f"{bone}_{s}"
            for f in range(max(0, -lag), n):
                da = ML.qrot(a["rot"][nm][f], ML.CANON_DIR[nm])
                db = ML.qrot(b["rot"][nm][f + lag], ML.CANON_DIR[nm])
                e.append(math.degrees(math.acos(max(-1.0, min(1.0, ML.vdot(ML.vnorm(da), ML.vnorm(db)))))))
        out[bone] = round(sum(e) / len(e), 1)
    return out


def measure(truth, learned):
    k = truth["leg_m"] / learned["leg_m"]
    st_t, st_l = strides(truth), strides(learned)
    tot, lag, errs = joint_errors(truth, learned)
    deg = lambda r: round(r, 1)  # noqa: E731  (qangle is in degrees)
    return {"travel_true_m": round(travel(truth), 2), "travel_learned_m": round(travel(learned) * k, 2),
            "travel_ratio": round(travel(learned) * k / travel(truth), 2) if travel(truth) else None,
            "stride_true_m": round(sum(st_t) / len(st_t), 2) if st_t else None,
            "stride_learned_m": round(k * sum(st_l) / len(st_l), 2) if st_l else None,
            "knee_range_true_deg": round(knee_range(truth), 1), "knee_range_learned_deg": round(knee_range(learned), 1),
            "joint_error_deg": deg(tot), "lag_frames": lag,
            "arms_deg": {j: deg((errs[b + "_l"] + errs[b + "_r"]) / 2) for j, b in ARMS.items()},
            "limb_direction_deg": direction_errors(truth, learned, lag),
            "per_joint_deg": {b: deg(e) for b, e in errs.items()}}


if __name__ == "__main__":
    truth = json.load(open(sys.argv[1]))
    if "--skip" in sys.argv:     # the learner cut this many source frames at the start: compare from there
        k = int(sys.argv[sys.argv.index("--skip") + 1])
        if k:
            truth = ML.cut(truth, k, truth["frames"])
    print(json.dumps(measure(truth, json.load(open(sys.argv[2])))))
