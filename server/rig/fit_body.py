# Fit the Performer's MakeHuman dials to photos (Thread's body sculpt and fit proposal; docs/body-fit.md). Reads what
# body_detect.py wrote (photo, outline mask, COCO-WholeBody joints), poses the rig like the photo (limb directions
# from the joints, the body turned by a per-photo yaw), projects it with a weak-perspective camera solved from the
# joints, and searches the dials (Nelder-Mead, bounded through a logistic map) until the rig's joints and outline match.
# Clothes: the outline counts in full above the hips; below them (a long dress) only rig pixels outside the outline
# count, so the legs must fit inside the skirt but the skirt's width says nothing. Height can't be seen in a photo (the
# scale is free), so it comes from hints.height_cm; age is a prior from hints.age_years and has a hard floor at 18.
# Usage: python fit_body.py <run dir> [hints.json]    writes <name>_overlay.jpg, <name>_side.jpg and result.json
import json, math, os, sys, time, glob
import numpy as np
import cv2

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import body_model as bm  # noqa: E402

def say(*a):
    print("MUX", *a, flush=True)

# COCO-WholeBody body and feet points -> the rig point that matches (bone head, or a surface landmark)
COCO = {0: ("lm", "nose"), 1: ("lm", "leye"), 2: ("lm", "reye"), 3: ("lm", "lear"), 4: ("lm", "rear"),
        5: ("head", "upperarm_l"), 6: ("head", "upperarm_r"), 7: ("head", "lowerarm_l"), 8: ("head", "lowerarm_r"),
        9: ("head", "hand_l"), 10: ("head", "hand_r"), 11: ("head", "thigh_l"), 12: ("head", "thigh_r"),
        13: ("head", "calf_l"), 14: ("head", "calf_r"), 15: ("head", "foot_l"), 16: ("head", "foot_r"),
        17: ("lm", "ltoe"), 19: ("lm", "lheel"), 20: ("lm", "rtoe"), 22: ("lm", "rheel")}
# how much each point is trusted, per axis (x, y): a detector's hip sits outside the rig's hip joint, ears and toes
# are loose landmarks
TRUST = {0: (0.5, 0.5), 1: (0.6, 0.6), 2: (0.6, 0.6), 3: (0.2, 0.3), 4: (0.2, 0.3), 11: (0.3, 1.0), 12: (0.3, 1.0),
         17: (0.3, 0.5), 20: (0.3, 0.5), 19: (0.3, 0.5), 22: (0.3, 0.5)}
LIMBS = [("upperarm", 5, 7, 6, 8, 0.35), ("lowerarm", 7, 9, 8, 10, 1.0), ("thigh", 11, 13, 12, 14, 0.45), ("calf", 13, 15, 14, 16, 0.45)]
WORK_H = 320                     # silhouettes are compared at this height


def logistic(z): return 1 / (1 + np.exp(-z))


def nelder_mead(f, x0, step=0.6, iters=600, tol=1e-6):
    n = len(x0); pts = [np.asarray(x0, float)]
    for i in range(n):
        p = pts[0].copy(); p[i] += step; pts.append(p)
    vals = [f(p) for p in pts]
    for it in range(iters):
        o = np.argsort(vals); pts = [pts[i] for i in o]; vals = [vals[i] for i in o]
        if abs(vals[-1] - vals[0]) < tol * (1 + abs(vals[0])) and it > 2 * n: break
        c = np.mean(pts[:-1], 0)
        xr = c + (c - pts[-1]); fr = f(xr)
        if fr < vals[0]:
            xe = c + 2 * (c - pts[-1]); fe = f(xe)
            pts[-1], vals[-1] = (xe, fe) if fe < fr else (xr, fr)
        elif fr < vals[-2]:
            pts[-1], vals[-1] = xr, fr
        else:
            xc = c + 0.5 * (pts[-1] - c); fc = f(xc)
            if fc < vals[-1]: pts[-1], vals[-1] = xc, fc
            else:
                pts = [pts[0]] + [pts[0] + 0.5 * (p - pts[0]) for p in pts[1:]]; vals = [vals[0]] + [f(p) for p in pts[1:]]
    i = int(np.argmin(vals)); return pts[i], vals[i], it


def raster(shape, uv, tris):
    m = np.zeros(shape, np.uint8)
    pts = np.round(uv[tris] * 4).astype(np.int32).reshape(-1, 3, 1, 2)
    cv2.fillPoly(m, list(pts), 1, lineType=cv2.LINE_8, shift=2)
    return cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))   # sub-pixel triangles leave pinholes


class Photo:
    def __init__(self, run, name, weight):
        d = json.load(open(os.path.join(run, name + ".json")))
        self.name, self.weight = name, weight
        self.img = cv2.imread(os.path.join(run, name + ".jpg"))
        self.W, self.H = d["size"]
        kp = np.asarray(d["keypoints"], float)[:23]; sc = np.asarray(d["scores"], float)[:23]
        edge = 0.02 * max(self.W, self.H)
        inside = (kp[:, 0] > edge) & (kp[:, 0] < self.W - edge) & (kp[:, 1] > edge) & (kp[:, 1] < self.H - edge)
        self.kp, self.sc = kp, sc
        self.ok = (sc > 3.0) & inside              # rtmw's scores are not 0..1; ~3 and up is a joint it actually sees
        self.f = WORK_H / self.H
        m = cv2.imread(os.path.join(run, name + "_mask.png"), 0)
        self.mask = cv2.resize(m, (round(self.W * self.f), WORK_H), interpolation=cv2.INTER_AREA) > 127
        hips = [i for i in (11, 12) if self.ok[i]]
        self.hip_v = float(np.mean(kp[hips, 1])) if hips else float(self.H)
        self.band = int(round(self.hip_v * self.f))
        self.yaw, self.s = 0.0, None
        # a first guess of how far the body is turned, from the face: the nose against the midpoint of the ears
        self.yaw_face = None
        if sc[0] > 3 and sc[3] > 3 and sc[4] > 3 and abs(kp[3, 0] - kp[4, 0]) > 1:
            r = (kp[0, 0] - (kp[3, 0] + kp[4, 0]) / 2) / (abs(kp[3, 0] - kp[4, 0]) / 2)
            self.yaw_face = math.degrees(math.asin(max(-1.0, min(1.0, r))))

    def limb_aims(self, J, yaw, s):
        """World directions for the limbs, from the photo's 2-D joints; depth from foreshortening, capped per limb."""
        aims = {}
        Yi = bm.rot_y(-yaw)
        for name, a, b, a2, b2, cap in LIMBS:
            for side, (i, j) in (("l", (a, b)), ("r", (a2, b2))):
                if not (self.ok[i] and self.ok[j]): continue
                bone = f"{name}_{side}"
                d = self.kp[j] - self.kp[i]; l = float(np.hypot(*d))
                L = s * float(np.linalg.norm(J[bone][1] - J[bone][0]))
                dz = min(math.sqrt(max(L * L - l * l, 0.0)), cap * L)
                aims[bone] = Yi @ np.array([d[0], -d[1], dz])
        if self.ok[5] and self.ok[6] and self.ok[11] and self.ok[12]:
            d = (self.kp[5] + self.kp[6]) / 2 - (self.kp[11] + self.kp[12]) / 2
            sp = Yi @ np.array([d[0], -d[1], 0.0])
            for bone in ("spine_01", "spine_02", "spine_03"): aims[bone] = sp
        return aims


class Fit:
    def __init__(self, body, photos, hints):
        self.b, self.photos, self.h = body, photos, hints
        self.age0 = bm.age_dial(float(hints.get("age_years", 25)))
        if self.age0 < bm.AGE_FLOOR: raise bm.AgeFloorError("hints.age_years is under 18; refused")
        self.start = bm.clean_macros(hints.get("macros") or {})
        if "age_years" in hints: self.start["age"] = self.age0
        self.race = self.start["race"]
        self.height = hints.get("height_cm")
        self.keys = list(bm.MACROS) + list(bm.FIT_TARGETS)
        self.lo = np.array([0, bm.AGE_FLOOR, 0, 0, 0, 0, 0, 0] + [-0.6] * len(bm.FIT_TARGETS), float)
        self.hi = np.array([1, 1, 1, 1, 1, 1, 1, 1] + [0.6] * len(bm.FIT_TARGETS), float)
        self.evals = 0

    def to_dials(self, z):
        v = self.lo + (self.hi - self.lo) * logistic(z)
        m = {k: float(x) for k, x in zip(bm.MACROS, v[:8])}; m["race"] = self.race
        t = {k: float(x) for k, x in zip(bm.FIT_TARGETS, v[8:])}
        return m, t

    def to_z(self, m, t):
        v = np.array([m[k] for k in bm.MACROS] + [t.get(k, 0.0) for k in bm.FIT_TARGETS], float)
        u = np.clip((v - self.lo) / (self.hi - self.lo), 1e-3, 1 - 1e-3)
        return np.log(u / (1 - u))

    def project(self, ph, V, J, yaw):
        """Pose like the photo, solve scale and shift from the joints (twice: the depth of a limb needs the scale)."""
        s = ph.s or (ph.H * 0.85 / (V[:, 1].max() - V[:, 1].min()))
        for _ in range(2):
            X, heads, _ = self.b.pose(V, J, ph.limb_aims(J, yaw, s), yaw)
            P, Q, Wt = self.pairs(ph, V, X, heads, J, yaw)
            sw = Wt.sum(0)
            pm = (P * Wt).sum(0) / sw; qm = (Q * Wt).sum(0) / sw
            s = float(((P - pm) * (Q - qm) * Wt).sum() / ((P - pm) ** 2 * Wt).sum())
            t = qm - s * pm
        return X, heads, s, t, P, Q, Wt

    def pairs(self, ph, V, X, heads, J, yaw):
        lm = self.b._landmarks(V)
        P, Q, Wt = [], [], []
        for i, (kind, ref) in COCO.items():
            if not ph.ok[i]: continue
            if kind == "head": p = heads[ref]
            else: p = X[lm[ref]]
            P.append([p[0], -p[1]]); Q.append(ph.kp[i])
            tr = TRUST.get(i, (1.0, 1.0)); c = min(1.0, (ph.sc[i] - 2.0) / 3.0)
            Wt.append([tr[0] * c, tr[1] * c])
        return np.asarray(P), np.asarray(Q), np.asarray(Wt)

    def score_photo(self, ph, V, J, yaw, keep=False):
        X, heads, s, t, P, Q, Wt = self.project(ph, V, J, yaw)
        Hdm = float(V[:self.b.nb, 1].max() - V[:self.b.nb, 1].min())
        r = (s * P + t - Q)
        je = math.sqrt(float((r ** 2 * Wt).sum() / Wt.sum())) / (s * Hdm)
        uv = np.stack([s * X[:, 0] + t[0], -s * X[:, 1] + t[1]], 1) * ph.f
        rig = raster(ph.mask.shape, uv, self.b.tris) > 0
        up = slice(0, max(1, ph.band))
        iu = bm.iou(rig[up], ph.mask[up])
        lo = rig[ph.band:]
        out = float((lo & ~ph.mask[ph.band:]).sum() / max(1, lo.sum())) if lo.any() else 0.0
        loss = (je / 0.012) ** 2 + (1 - iu) / 0.04 + out / 0.04
        res = {"loss": loss, "joint_err": je, "joint_err_px": je * s * Hdm, "iou_upper": iu, "outside_lower": out, "scale": s}
        if keep:
            res.update(X=X, heads=heads, s=s, t=t, P=P, Q=Q, Wt=Wt, uv=uv, rig=rig, iou_all=bm.iou(rig, ph.mask))
        return res

    def loss(self, z):
        self.evals += 1
        m, t = self.to_dials(z)
        V = self.b.shape(m, t)
        J = self.b.joints(V)
        total = 0.0
        for ph in self.photos:
            total += ph.weight * self.score_photo(ph, V, J, ph.yaw)["loss"]
        H = float(V[:self.b.nb, 1].max() - V[:self.b.nb, 1].min()) * 10
        if self.height: total += ((H - float(self.height)) / 1.5) ** 2
        total += 0.5 * ((m["age"] - self.age0) / 0.08) ** 2
        total += 0.3 * (((m["cupsize"] - self.start["cupsize"]) / 0.3) ** 2 + ((m["firmness"] - self.start["firmness"]) / 0.3) ** 2)
        for k in ("gender", "muscle", "weight", "proportions"): total += 0.05 * ((m[k] - self.start[k]) / 0.5) ** 2
        for k, v in t.items(): total += 0.4 * (v / 0.3) ** 2
        return total

    def find_yaws(self, m, t):
        V = self.b.shape(m, t); J = self.b.joints(V)
        for ph in self.photos:
            best = None
            for yaw in range(-70, 71, 10):
                r = self.score_photo(ph, V, J, float(yaw)); r["loss"] += self.yaw_prior(ph, yaw)
                if best is None or r["loss"] < best[0]: best = (r["loss"], yaw, r["scale"])
            y0 = best[1]
            for yaw in np.arange(y0 - 8, y0 + 9, 2.0):
                r = self.score_photo(ph, V, J, float(yaw)); r["loss"] += self.yaw_prior(ph, yaw)
                if r["loss"] < best[0]: best = (r["loss"], float(yaw), r["scale"])
            ph.yaw, ph.s = float(best[1]), best[2]
            say(f"{ph.name}: body turned {ph.yaw:+.0f} degrees (the face says {ph.yaw_face if ph.yaw_face is None else round(ph.yaw_face)})")

    @staticmethod
    def yaw_prior(ph, yaw):
        return 0.0 if ph.yaw_face is None else ((yaw - ph.yaw_face) / 25.0) ** 2


def shade(img_shape, uv, X, tris, yaw, bg=(60, 60, 64)):
    """A grey clay render of the posed rig from the photo's camera (painter's order, lambert)."""
    out = np.zeros((*img_shape, 3), np.uint8); out[:] = bg
    A, B, C = X[tris[:, 0]], X[tris[:, 1]], X[tris[:, 2]]
    n = np.cross(B - A, C - A); n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-12
    light = np.array([0.35, 0.45, 0.82]); light /= np.linalg.norm(light)
    lam = np.clip(n @ light, 0, 1) * 0.75 + 0.2
    zc = (A[:, 2] + B[:, 2] + C[:, 2]) / 3
    front = n[:, 2] > -0.05
    pts = np.round(uv[tris] * 4).astype(np.int32)
    for i in np.argsort(zc):
        if not front[i]: continue
        g = int(200 * lam[i]); cv2.fillConvexPoly(out, pts[i].reshape(-1, 1, 2), (g, g, g), lineType=cv2.LINE_AA, shift=2)
    return out


def draw(ph, r, run, b):
    img = ph.img.copy()
    rig = raster((ph.H, ph.W), r["uv"] / ph.f, b.tris) * 255          # full resolution for the picture
    cs, _ = cv2.findContours(rig, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    tint = img.copy(); tint[rig > 0] = (0.55 * tint[rig > 0] + 0.45 * np.array([255, 200, 60])).astype(np.uint8)
    img = cv2.addWeighted(tint, 0.6, img, 0.4, 0)
    cv2.drawContours(img, cs, -1, (255, 230, 0), 2, cv2.LINE_AA)
    cv2.line(img, (0, int(ph.hip_v)), (ph.W, int(ph.hip_v)), (180, 180, 180), 1, cv2.LINE_AA)
    pred = r["s"] * r["P"] + r["t"]
    for p, q in zip(pred, r["Q"]):
        cv2.line(img, tuple(int(v) for v in q), tuple(int(v) for v in p), (255, 255, 255), 1, cv2.LINE_AA)
        cv2.circle(img, tuple(int(v) for v in q), 4, (40, 40, 255), -1, cv2.LINE_AA)
        cv2.circle(img, tuple(int(v) for v in p), 3, (0, 255, 255), -1, cv2.LINE_AA)
    txt = f"IoU above hips {r['iou_upper']:.2f}  joints {100 * r['joint_err']:.1f}% of height"
    cv2.putText(img, txt, (8, ph.H - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 0), 3, cv2.LINE_AA)
    cv2.putText(img, txt, (8, ph.H - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1, cv2.LINE_AA)
    cv2.imwrite(os.path.join(run, ph.name + "_overlay.jpg"), img, [cv2.IMWRITE_JPEG_QUALITY, 82])
    uvf = r["uv"] / ph.f
    clay = shade((ph.H, ph.W), uvf, r["X"] * np.array([1, 1, 1]), b.tris, ph.yaw)
    side = np.hstack([ph.img, clay])
    cv2.imwrite(os.path.join(run, ph.name + "_side.jpg"), side, [cv2.IMWRITE_JPEG_QUALITY, 80])


def main():
    run = sys.argv[1]
    hints = json.load(open(sys.argv[2])) if len(sys.argv) > 2 and sys.argv[2] else {}
    weights = hints.get("weights", {})
    b = bm.Body()
    names = sorted(os.path.splitext(os.path.basename(p))[0] for p in glob.glob(os.path.join(run, "*.json")) if not p.endswith("result.json"))
    photos = [Photo(run, n, float(weights.get(n, 1.0))) for n in names]
    for ph in photos: say(f"{ph.name}: {ph.W}x{ph.H}, joints used {int(ph.ok.sum())}/23, weight {ph.weight}")
    fit = Fit(b, photos, hints)
    t0 = time.time()
    m0, t0d = dict(fit.start), {}
    fit.find_yaws(m0, t0d)
    V0 = b.shape(m0); J0 = b.joints(V0)
    before = {ph.name: fit.score_photo(ph, V0, J0, ph.yaw) for ph in photos}
    z0 = fit.to_z(m0, t0d)
    # macros first, then all together (targets join), then the yaws again and a last polish
    # from the hinted body and from MakeHuman's neutral one (the dial landscape is flat and has more than one valley)
    starts = [m0, bm.clean_macros({"race": fit.race, "age": fit.start["age"]})]
    best = None
    for k, ms in enumerate(starts):
        zs = fit.to_z(ms, t0d)
        zm, fm, _ = nelder_mead(lambda zz: fit.loss(np.concatenate([zz, z0[8:]])), zs[:8], step=0.8, iters=int(hints.get("iters", 500)))
        say(f"start {k + 1}: loss {fm:.2f}")
        say("stage", f"start{k + 1}")
        if best is None or fm < best[1]: best = (zm, fm)
    zm, fm = best
    z1 = np.concatenate([zm, z0[8:]])
    z2, f2, it2 = nelder_mead(fit.loss, z1, step=0.5, iters=int(hints.get("iters", 500)) * 2)
    m, t = fit.to_dials(z2)
    say("stage", "targets")
    fit.find_yaws(m, t)
    z3, f3, it3 = nelder_mead(fit.loss, z2, step=0.2, iters=int(hints.get("iters", 500)))
    m, t = fit.to_dials(z3)
    say(f"search: {fit.evals} evaluations in {time.time() - t0:.0f} s (loss {fm:.2f} -> {f2:.2f} -> {f3:.2f})")
    if m["age"] < bm.AGE_FLOOR + 0.005:
        say("REFUSED: the fit wants an age at or under 18 years")
        json.dump({"refused": "age under 18"}, open(os.path.join(run, "result.json"), "w")); say("done"); return
    V = b.shape(m, t); J = b.joints(V)
    meas = b.measure(V); meas0 = b.measure(V0)
    per = {}
    for ph in photos:
        r = fit.score_photo(ph, V, J, ph.yaw, keep=True)
        if hints.get("overlays", True): draw(ph, r, run, b)
        bf = before[ph.name]
        per[ph.name] = {"yaw_deg": ph.yaw, "iou_upper": round(r["iou_upper"], 3), "iou_whole": round(r["iou_all"], 3),
                        "outside_lower": round(r["outside_lower"], 3), "joint_err_pct_height": round(100 * r["joint_err"], 2),
                        "joint_err_px": round(r["joint_err_px"], 1), "joints_used": int(ph.ok.sum()),
                        "start": {"iou_upper": round(bf["iou_upper"], 3), "joint_err_pct_height": round(100 * bf["joint_err"], 2),
                                  "outside_lower": round(bf["outside_lower"], 3)}}
        say(f"{ph.name}: IoU above hips {bf['iou_upper']:.3f} -> {r['iou_upper']:.3f} (whole {r['iou_all']:.3f}), "
            f"joints {100 * bf['joint_err']:.2f}% -> {100 * r['joint_err']:.2f}% of height ({r['joint_err_px']:.1f} px), "
            f"rig outside the outline below the hips {bf['outside_lower']:.3f} -> {r['outside_lower']:.3f}")
    macros = {k: round(v, 3) for k, v in m.items() if k != "race"}; macros["race"] = {k: round(v, 3) for k, v in m["race"].items()}
    res = {"macros": macros, "thread": bm.to_thread(m), "targets": {k: round(v, 3) for k, v in t.items()}, "age_years": round(bm.age_years(m["age"]), 1),
           "measurements": meas, "start_measurements": meas0, "start_macros": {k: v for k, v in fit.start.items()},
           "photos": per, "evaluations": fit.evals, "seconds": round(time.time() - t0, 1), "hints": {k: v for k, v in hints.items() if k not in ("weights", "overlays")}}
    json.dump(res, open(os.path.join(run, "result.json"), "w"), indent=1)
    say("dials", json.dumps(res["macros"]), json.dumps(res["targets"]))
    say("measurements", json.dumps(meas), "start", json.dumps(meas0))
    say("done")


if __name__ == "__main__":
    main()
