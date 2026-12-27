"""pose3d_lib without the models: the joint mapping, MotionBERT's windows, the root path from perspective on a synthetic
walk toward the camera and across it, the scale, the hands' curl and the clip it all becomes.

  python3 -I server/rig/test_pose3d_lib.py
"""
import math, os, sys, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import motion_lib as ML  # noqa: E402
import pose3d_lib as P3  # noqa: E402

W, H, F = 1344, 768, 1300.0       # the picture and a 35 mm lens on it, in pixels


def walker(n=150, fps=30, speed=1.2, toward=True, z0=8.0, x0=0.0):
    """A synthetic walk in camera axes (x right, y down, z away), H36M joints in metres: legs 0.45 + 0.45 m, a step
    of 0.6 m, each foot planted for 60 % of the cycle where it landed (the floor at y = 1.0, the camera 1 m up)."""
    period = 2 * 0.6 / speed               # one cycle: two steps
    d = (0.0, 0.0, -1.0) if toward else (1.0, 0.0, 0.0)     # where the walker goes
    lat = (1.0, 0.0, 0.0) if toward else (0.0, 0.0, -1.0)   # their left (facing the camera / seen from their left)
    reach = speed * 0.6 * period / 2       # a planted foot runs from this far ahead of the hips to this far behind
    out = []
    for i in range(n):
        t = i / fps
        s = speed * t
        base = (x0, 1.0, z0)
        root = ML.vadd(ML.vadd(base, ML.vscale(d, s)), (0.0, -0.80, 0.0))
        J = {"root": root}
        for side, sg, off in (("l", 1, 0.0), ("r", -1, 0.5)):
            hip = ML.vadd(root, ML.vscale(lat, 0.1 * sg))
            u = t / period + off
            cyc, ph = math.floor(u), u - math.floor(u)
            land_at = lambda c: speed * (c - off) * period + reach  # noqa: E731
            if ph < 0.6:
                along, lift = land_at(cyc), 0.0
            else:
                w = (ph - 0.6) / 0.4
                along, lift = land_at(cyc) + (land_at(cyc + 1) - land_at(cyc)) * w, 0.08 * math.sin(math.pi * w)
            foot = ML.vadd(ML.vadd(ML.vadd(base, ML.vscale(d, along)), (0.0, -0.08 - lift, 0.0)), ML.vscale(lat, 0.1 * sg))
            v = ML.vsub(foot, hip)
            L = min(0.899, ML.vlen(v))
            foot = ML.vadd(hip, ML.vscale(ML.vnorm(v), L))
            h = math.sqrt(max(0.0, 0.45 ** 2 - (L / 2) ** 2))
            vn = ML.vnorm(v)
            fw = ML.vnorm(ML.vsub(d, ML.vscale(vn, ML.vdot(d, vn))))
            J[f"hip_{side}"], J[f"knee_{side}"], J[f"ankle_{side}"] = hip, ML.vadd(ML.vadd(hip, ML.vscale(v, L / ML.vlen(v) / 2 if ML.vlen(v) else 0.5)), ML.vscale(fw, h)), foot
        up = (0.0, -1.0, 0.0)
        J["thorax"] = ML.vadd(root, ML.vscale(up, 0.5))
        J["spine"] = ML.vadd(root, ML.vscale(up, 0.25))
        J["head"] = ML.vadd(root, ML.vscale(up, 0.78))
        J["nose"] = ML.vadd(ML.vadd(root, ML.vscale(up, 0.65)), ML.vscale(d, 0.1))
        for side, sg in (("l", 1), ("r", -1)):
            sh = ML.vadd(J["thorax"], ML.vscale(lat, 0.18 * sg))
            J[f"shoulder_{side}"] = sh
            J[f"elbow_{side}"] = ML.vadd(sh, (0.0, 0.28, 0.0))
            J[f"wrist_{side}"] = ML.vadd(sh, (0.0, 0.53, 0.0))
        out.append([J[nm] for nm in P3.H36M])
    return out, [None] * n


def project(pose, k_override=None):
    """Camera points → 2D pixels with a score, and MotionBERT-like output: x, y the 2D in its units, z depth about the
    first frame's root scaled like x and y at the hips' distance."""
    U = min(W, H) / 2
    kp2d, mb = [], []
    for f in pose:
        Z = f[0][2]
        kp2d.append([[W / 2 + F * p[0] / p[2], H / 2 + F * p[1] / p[2], 5.0] for p in f])
        s = F / Z / U
        mb.append([[(F * p[0] / p[2]) / U, (F * p[1] / p[2]) / U, (p[2] - Z) * s] for p in f])
    return kp2d, mb


class Mapping(unittest.TestCase):
    def test_coco_to_h36m(self):
        kp = [[0.0, 0.0] for _ in range(133)]
        sc = [5.0] * 133
        C = P3.COCO
        kp[C["hip_l"]], kp[C["hip_r"]] = [110, 300], [90, 300]
        kp[C["shoulder_l"]], kp[C["shoulder_r"]] = [120, 200], [80, 200]
        kp[C["ear_l"]], kp[C["ear_r"]] = [106, 160], [94, 160]
        kp[C["nose"]] = [100, 165]
        kp[C["ankle_l"]] = [111, 480]
        out = P3.coco_to_h36m(kp, sc)
        self.assertEqual(len(out), 17)
        self.assertEqual(out[P3.J["root"]][:2], [100, 300])
        self.assertEqual(out[P3.J["thorax"]][:2], [100, 200])
        self.assertEqual(out[P3.J["spine"]][:2], [100, 250])
        self.assertLess(out[P3.J["head"]][1], 160, "the head's top is above the ears")
        self.assertEqual(out[P3.J["ankle_l"]][:2], [111, 480])
        self.assertEqual(out[P3.J["hip_r"]][:2], [90, 300])

    def test_flip_swaps_sides(self):
        for i, j in enumerate(P3.FLIP):
            self.assertEqual(P3.FLIP[j], i)
            a, b = P3.H36M[i], P3.H36M[j]
            self.assertEqual(a.replace("_l", "_r") if a.endswith("_l") else a.replace("_r", "_l"), b)

    def test_windows_cover_and_crossfade(self):
        self.assertEqual(P3.windows(100), [(0, 100, [1.0] * 100)])
        ws = P3.windows(600)
        self.assertTrue(all(b - a == 243 for a, b, _ in ws))
        self.assertEqual((ws[0][0], ws[-1][1]), (0, 600))
        cover = [0.0] * 600
        for a, b, w in ws:
            for i in range(a, b):
                cover[i] += w[i - a]
        self.assertTrue(all(c > 0 for c in cover))
        parts = [(a, b, w, [[[1.0, 2.0, 3.0]]] * (b - a)) for a, b, w in ws]
        st = P3.stitch(parts, 600)
        self.assertTrue(all(abs(f[0][1] - 2.0) < 1e-9 for f in st))

    def test_pick_box_follows_the_walker(self):
        a = [100, 100, 200, 500]
        other = [600, 120, 700, 480]
        self.assertEqual(P3.pick_box([other, a], None, (1344, 768)), other, "first: the biggest nearer the centre")
        self.assertEqual(P3.pick_box([other, [105, 102, 205, 505]], a, (1344, 768)), [105, 102, 205, 505])
        self.assertIsNone(P3.pick_box([other], a, (1344, 768)), "the walker gone: not someone else")


class Root(unittest.TestCase):
    def test_toward_the_camera(self):
        pose, feet = walker(toward=True)
        kp2d, mb = project(pose)
        L = P3.landmarks_from_lift(mb, kp2d, feet, (W, H), 30, leg_m=0.9)
        true_travel = 1.2 * 149 / 30
        r = L["root"]
        travel = math.hypot(r[-1][0] - r[0][0], r[-1][2] - r[0][2])
        self.assertEqual(L["focal_how"], "steps")
        # the synthetic step is 0.667 legs against the prior's 0.70 (5 %), and stances are counted to the frame
        self.assertLess(abs(L["focal"] - F) / F, 0.12, L["focal"])
        raw = P3.landmarks_from_lift(mb, kp2d, feet, (W, H), 30, leg_m=0.9, knee_fix=False)
        self.assertLess(abs(raw["focal_fit"] - F) / F, 0.1, "with true depths the standing foot's fit agrees")
        self.assertLess(abs(travel - true_travel) / true_travel, 0.1, (travel, true_travel))
        self.assertLess(r[-1][2], r[0][2], "toward the camera: depth falls")
        self.assertLess(L["slide"], 0.2)
        self.assertEqual(P3.choose_root(L), "perspective")
        zoomed = dict(L, root=[(0.0, 0.0, 0.0)] * len(L["root"]))       # a camera that kept her the same size
        self.assertEqual(P3.choose_root(zoomed), "steps")
        n = len(L["root"])
        back = dict(L, root=[(0.0, 0.0, 3.0 * math.sin(math.pi * i / (n - 1)) + 2.0 * i / (n - 1)) for i in range(n)])
        self.assertEqual(P3.choose_root(back), "steps", "a path that doubles back is a zoom")
        self.assertLess(abs(L["up_tilt_deg"]), 3)

    def test_steps_from_the_picture_when_the_lift_keeps_both_feet_down(self):
        pose, feet = walker(toward=True)
        kp2d, mb = project(pose)
        flat = []
        for f in mb:
            g = [list(p) for p in f]
            y = (g[P3.J["ankle_l"]][1] + g[P3.J["ankle_r"]][1]) / 2      # the lift's ankles level: no stance to read
            g[P3.J["ankle_l"]][1] = g[P3.J["ankle_r"]][1] = y
            flat.append(g)
        L = P3.landmarks_from_lift(flat, kp2d, feet, (W, H), 30, leg_m=0.9)
        self.assertGreaterEqual(L["steps"], 3)
        level = [[list(p) for p in f] for f in kp2d]                    # a camera at the feet's height: level in 2D too
        for g in level:
            v = (g[P3.J["ankle_l"]][1] + g[P3.J["ankle_r"]][1]) / 2
            g[P3.J["ankle_l"]][1] = g[P3.J["ankle_r"]][1] = v
        L = P3.landmarks_from_lift(flat, level, feet, (W, H), 30, leg_m=0.9)
        self.assertGreaterEqual(L["steps"], 3, "which foot is ahead still counts the steps")

    def test_across_the_picture_needs_no_focal(self):
        pose, feet = walker(toward=False, z0=6.0, x0=-2.5, n=120)
        kp2d, mb = project(pose)
        L = P3.landmarks_from_lift(mb, kp2d, feet, (W, H), 30, leg_m=0.9)
        r = L["root"]
        self.assertEqual(L["focal_how"], "default")
        true_travel = 1.2 * 119 / 30
        self.assertLess(abs((r[-1][0] - r[0][0]) - true_travel) / true_travel, 0.06)
        self.assertLess(abs(r[-1][2] - r[0][2]), 0.3)

    def test_scale_from_the_leg(self):
        pose, feet = walker(toward=True, n=60)
        kp2d, mb = project(pose)
        for leg in (0.8, 0.9, 1.0):
            L = P3.landmarks_from_lift(mb, kp2d, feet, (W, H), 30, leg_m=leg)
            f = L["frames"][30]
            hip, knee, ank = (f[ML.MP[n]] for n in ("hip_l", "knee_l", "ankle_l"))
            self.assertAlmostEqual(ML.vlen(ML.vsub(knee, hip)) + ML.vlen(ML.vsub(ank, knee)), leg, delta=0.04)

    def test_into_a_clip_with_the_perspective_path(self):
        pose, feet = walker(toward=True)
        kp2d, mb = project(pose)
        L = P3.landmarks_from_lift(mb, kp2d, feet, (W, H), 30, leg_m=0.9)
        c = ML.clip_from_landmarks(L["frames"], 30, fps=24)
        P3.apply_root(c, L["root"], 30)
        self.assertLess(abs(P3.travel_m(c) - 1.2 * 149 / 30) / (1.2 * 149 / 30), 0.12)
        self.assertTrue(any("1" in v for v in c["contacts"].values()))
        P3.apply_curl(c, {"l": [30.0] * 150, "r": [10.0] * 150}, 30)
        ML.check_clip(ML.pack(c))
        self.assertEqual(len(c["curl"]["l"]), c["frames"])
        self.assertEqual(ML.cut(c, 2, 10)["curl"]["r"], [10.0] * 8)
        P3.apply_steps(c, 1.0)
        self.assertAlmostEqual(P3.travel_m(c), (c["frames"] - 1) / c["fps"], delta=0.01)
        self.assertLess(c["hips"][-1][1], 0, "toward the camera: facing and walking -y")


class Hands(unittest.TestCase):
    def hand(self, deg):
        """A hand in the picture, fingers bent `deg` at each joint (flat to the camera)."""
        pts = [[0.0, 0.0, 5.0] for _ in range(21)]
        for k, (m, p, d, t) in enumerate(P3.FINGERS.values()):
            x, y, a = -15 + 10 * k, -60.0, -math.pi / 2
            pts[m] = [x, y, 5.0]
            for j in (p, d, t):
                x += 20 * math.cos(a)
                y += 20 * math.sin(a)
                a += math.radians(deg)
                pts[j] = [x, y, 5.0]
        return pts

    def test_curl_reads_the_bend(self):
        for deg in (0, 20, 45, 70):
            self.assertAlmostEqual(P3.finger_curl_deg(self.hand(deg)), deg, delta=3)
        weak = [[x, y, 0.5] for x, y, _ in self.hand(30)]
        self.assertIsNone(P3.finger_curl_deg(weak))
        self.assertEqual(P3.curl_track([None, None]), [12.0, 12.0])
        self.assertEqual(P3.curl_track([None, 40.0, None], k=0), [40.0, 40.0, 40.0])

    def test_a_clip_curl_is_checked(self):
        pose, feet = walker(n=40)
        kp2d, mb = project(pose)
        L = P3.landmarks_from_lift(mb, kp2d, feet, (W, H), 30, leg_m=0.9)
        c = ML.pack(ML.clip_from_landmarks(L["frames"], 30, fps=24))
        c["curl"] = {"l": [10.0] * c["frames"], "r": [100.0] * c["frames"]}
        with self.assertRaises(ML.BadInput):
            ML.check_clip(c)
        c["curl"]["r"] = [5.0]
        with self.assertRaises(ML.BadInput):
            ML.check_clip(c)



class Readable(unittest.TestCase):
    def test_score_scale_is_rtmws(self):
        self.assertEqual(P3.score_to_conf(5.0), 1.0)
        self.assertAlmostEqual(P3.score_to_conf(1.0), 0.2)

    def test_far_frames_are_cut_at_the_ends(self):
        def person(tall, score=5.0):
            return [[0.0, H / 2 - tall * H / 2 + j * tall * H / 16, score] for j in range(17)]
        seq = [person(0.3)] * 20 + [person(0.6)] * 60 + [person(0.6, 0.5)] * 5 + [person(0.7)] * 40 + [None] * 3
        ok = P3.readable(seq, (W, H))
        self.assertEqual(ok[:20], [False] * 20)
        self.assertFalse(any(ok[80:85]), "unclear frames inside")
        self.assertEqual(P3.keep_span(ok, 30), (20, 125))
        self.assertEqual(P3.keep_span(ok[:30], 30), (0, 30), "never below two seconds")


class WalkLegs(unittest.TestCase):
    def test_hampel_takes_out_a_spike(self):
        xs = [0.1 * math.sin(i / 5) for i in range(40)]
        xs[17] += 0.5
        out, hit = P3.hampel(xs)
        self.assertEqual(hit, 1)
        self.assertLess(abs(out[17] - xs[16]), 0.05)

    def _frames(self):
        pose, feet = walker(toward=True)
        kp2d, mb = project(pose)
        return P3.landmarks_from_lift(mb, kp2d, feet, (W, H), 30, leg_m=0.9, walk_filter=False)["frames"]

    @staticmethod
    def _knee(f, s):
        hip, knee, ank = (f[ML.MP[f"{n}_{s}"]] for n in ("hip", "knee", "ankle"))
        a, b = ML.vnorm(ML.vsub(knee, hip)), ML.vnorm(ML.vsub(ank, knee))
        return math.degrees(math.acos(max(-1, min(1, ML.vdot(a, b)))))

    def test_a_walk_in_range_is_left_alone(self):
        fr = self._frames()
        before = [[list(p) for p in f] for f in fr]
        got = P3.walk_legs(fr, knee_max=100, flex_max=80, ext_max=80, lift_max=1.0, abd_max=80, add_max=80)   # crouched
        self.assertEqual(got["knee_held"], 0)
        self.assertEqual(got["hip_held"], 0)
        worst = max(ML.vlen(ML.vsub(a, b)) for fa, fb in zip(before, fr) for a, b in zip(fa, fb))
        self.assertLess(worst, 0.02)

    def test_a_kick_is_folded_back_and_a_spike_cleared(self):
        fr = self._frames()
        i = 70
        f = fr[i]
        knee = tuple(f[ML.MP["knee_r"]])
        # the lower leg kicked up behind to the knee's height (a misread back foot), for one frame
        for nm in ("ankle_r", "heel_r", "toe_r"):
            p = f[ML.MP[nm]]
            f[ML.MP[nm]] = [p[0], knee[1], knee[2] + (knee[1] - p[1]) + 0.05]
        got = P3.walk_legs(fr)
        self.assertGreater(got["spikes"], 0)
        for g in fr:
            for s in "lr":
                self.assertLessEqual(self._knee(g, s), P3.WALK_KNEE_MAX + 0.5)
        self.assertGreater(fr[i][ML.MP["ankle_r"]][1] - fr[i][ML.MP["knee_r"]][1], 0.15, "the foot back below the knee")

    def test_a_raised_foot_is_let_down(self):
        fr = self._frames()
        for g in fr[40:80]:                                  # a high step held for over a second: knee up, foot up
            hip = g[ML.MP["hip_r"]]
            g[ML.MP["knee_r"]] = [hip[0], hip[1] + 0.33, hip[2] - 0.25]
            for nm, dy in (("ankle_r", 0.45), ("heel_r", 0.48), ("toe_r", 0.49)):
                g[ML.MP[nm]] = [hip[0], hip[1] + dy, hip[2] - 0.1 + (0.12 if nm == "toe_r" else 0)]
        got = P3.walk_legs(fr, knee_max=100, flex_max=80, ext_max=80)
        self.assertGreater(got["lift_held"], 30)
        for g in fr[40:80]:
            rise = g[ML.MP["ankle_l"]][1] - g[ML.MP["ankle_r"]][1]
            self.assertLess(rise, 0.2 * 0.9 + 0.03)

    def test_a_leg_flung_out_comes_back_in(self):
        fr = self._frames()
        for g in fr[40:80]:
            hip, knee = g[ML.MP["hip_r"]], g[ML.MP["knee_r"]]
            L = ML.vlen(ML.vsub(knee, hip))
            d = [-0.5 * L, 0.866 * L, 0.0]                   # her right thigh 30° out to the side (x right, y down)
            new = [hip[i] + d[i] for i in range(3)]
            mv = [new[i] - knee[i] for i in range(3)]
            for nm in ("knee_r", "ankle_r", "heel_r", "toe_r"):
                g[ML.MP[nm]] = [g[ML.MP[nm]][i] + mv[i] for i in range(3)]
        got = P3.walk_legs(fr, knee_max=100, flex_max=80, ext_max=80, lift_max=1.0)
        self.assertGreater(got["side_held"], 30)
        for g in fr[40:80]:
            th = ML.vsub(g[ML.MP["knee_r"]], g[ML.MP["hip_r"]])
            self.assertLess(math.degrees(math.atan2(-th[0], th[1])), P3.WALK_ABD_MAX + 3)

    def test_knee_and_hip_are_held(self):
        fr = self._frames()
        for g in fr[40:80]:                                  # a long high-knee stretch (not a spike): held, not cleared
            hip, knee = g[ML.MP["hip_l"]], g[ML.MP["knee_l"]]
            L = ML.vlen(ML.vsub(knee, hip))
            g[ML.MP["knee_l"]] = [hip[0], hip[1] + 0.3 * L, hip[2] - 0.95 * L]   # thigh ~72° forward (toward the camera)
        got = P3.walk_legs(fr)
        self.assertGreater(got["hip_held"], 30)
        for g in fr[40:80]:
            hip, knee = g[ML.MP["hip_l"]], g[ML.MP["knee_l"]]
            th = ML.vsub(knee, hip)
            self.assertLess(math.degrees(math.atan2(-th[2], th[1])), P3.WALK_HIP_FLEX_MAX + 6)

if __name__ == "__main__":
    unittest.main()
