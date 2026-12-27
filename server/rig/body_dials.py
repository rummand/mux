"""MakeHuman's dials as Thread and mux name them, the adult floor and the checks on them. Standard library only, so the
scene server (system python, no numpy) can check a body request before any work starts (docs/body-fit.md)."""
import math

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
# the targets that change bone lengths (the GLB carries their joint offsets as well)
LENGTH_TARGETS = ("upperLegLength", "lowerLegLength", "upperArmLength", "lowerArmLength", "neckHeight")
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


def from_thread(m):
    """Macros as Thread names them ({sex, age, height, weight, muscle, proportions, bustSize, firmness, african, asian,
    european}) or as MakeHuman does (gender, cupsize, race: {...}), or a mix -> MakeHuman's names. A dial named both ways
    is refused."""
    if m is None: return {}
    if not isinstance(m, dict): raise ValueError("macros: an object")
    out, race = {}, {}
    for k, v in m.items():
        if k in THREAD_RACES:
            race[THREAD_RACES[k]] = v
            continue
        mk = THREAD_DIALS.get(k, k)
        if mk in out: raise ValueError(f"macros: {k} is named twice")
        out[mk] = v
    if race:
        if "race" in out: raise ValueError("macros: race and african/asian/european together")
        out["race"] = race
    return out


def to_thread(md):
    """MakeHuman's macros -> Thread's dial names (rounded to 3 places)."""
    out = {tn: round(float(md[mk]), 3) for tn, mk in THREAD_DIALS.items() if mk in md}
    for tn, rk in THREAD_RACES.items():
        if "race" in md: out[tn] = round(float(md["race"].get(rk, 0.0)), 3)
    return out
