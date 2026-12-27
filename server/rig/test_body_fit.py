"""Body fit: dials and the age floor, the macro stack, measurements, masks and the route contract. No Blender.

Run: python3 server/rig/test_body_fit.py   (numpy; with MPFB_DATA set, also checks the real MakeHuman body;
with OpenCV, the rasteriser)
"""
import base64, importlib.util, math, os, sys, unittest
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import body_model as bm  # noqa: E402
import body_fit_lib as BL  # noqa: E402

# MakeHuman's breakpoints, written out for the test (the real ones come from macrodetails/macro.json)
P = lambda *segs: {"parts": [{"lowest": a, "highest": b, "low": lo, "high": hi} for a, b, lo, hi in segs]}
CFG = {"macrotargets": {
    "gender": P((-0.01, 1.01, "female", "male")),
    "age": P((-0.01, 0.1874998, "baby", "child"), (0.1874999, 0.49998, "child", "young"), (0.49999, 1.01, "young", "old")),
    "muscle": P((-0.01, 0.49998, "minmuscle", "averagemuscle"), (0.49999, 1.01, "averagemuscle", "maxmuscle")),
    "weight": P((-0.01, 0.49998, "minweight", "averageweight"), (0.49999, 1.01, "averageweight", "maxweight")),
    "height": P((-0.01, 0.49998, "minheight", None), (0.49999, 1.01, None, "maxheight")),
    "proportions": P((-0.01, 0.49998, "uncommonproportions", None), (0.49999, 1.01, None, "idealproportions")),
    "cupsize": P((-0.01, 0.49998, "mincup", "averagecup"), (0.49999, 1.01, "averagecup", "maxcup")),
    "firmness": P((-0.01, 0.49998, "minfirmness", "averagefirmness"), (0.49999, 1.01, "averagefirmness", "maxfirmness")),
}}


def jpeg(n=4000):
    return base64.b64encode(b"\xff\xd8\xff\xe0" + b"\0" * n).decode()


class Age(unittest.TestCase):
    def test_floor_is_18_years(self):
        self.assertAlmostEqual(bm.age_dial(18), bm.AGE_FLOOR, places=6)
        self.assertAlmostEqual(bm.age_years(bm.AGE_FLOOR), 18.0, places=6)
        for y in (18, 25, 40, 90): self.assertAlmostEqual(bm.age_years(bm.age_dial(y)), y, places=6)
        self.assertAlmostEqual(bm.age_dial(25), 0.5)

    def test_under_18_is_refused_not_clamped(self):
        with self.assertRaises(bm.AgeFloorError): bm.clean_macros({"age": 0.3})
        with self.assertRaises(bm.AgeFloorError): bm.clean_macros({"age": -1})
        self.assertEqual(bm.clean_macros({"age": bm.AGE_FLOOR})["age"], bm.AGE_FLOOR)
        self.assertEqual(bm.clean_macros({"age": 0.2}, refuse_young=False)["age"], 0.2)   # internal only

    def test_dials_clamp_and_fill(self):
        m = bm.clean_macros({"gender": 2, "weight": -1, "race": {"caucasian": 2, "asian": 2}})
        self.assertEqual((m["gender"], m["weight"], m["height"]), (1.0, 0.0, 0.5))
        self.assertEqual(m["race"], {"african": 0.0, "asian": 0.5, "caucasian": 0.5})
        for bad in ({"wings": 1}, {"gender": float("nan")}, {"race": {"african": 0}}, {"race": 3}):
            with self.assertRaises(ValueError): bm.clean_macros(bad)

    def test_targets(self):
        self.assertEqual(bm.clean_targets({"waist": 3, "hips": -2}), {"waist": 1.0, "hips": -1.0})
        with self.assertRaises(ValueError): bm.clean_targets({"tail": 1})
        s = dict(bm.target_stack({"waist": 0.4, "hips": -0.25, "neck": 0}))
        self.assertEqual(s, {"torso/measure-waist-circ-incr": 0.4, "torso/measure-hips-circ-decr": 0.25})
        for h in bm.HANDLES: self.assertIn(h, bm.TARGETS)


class Stack(unittest.TestCase):
    def test_interpolate(self):
        self.assertEqual(bm.interpolate(CFG["macrotargets"]["age"]["parts"], 0.75), [("young", 0.5098), ("old", 0.4902)])   # MakeHuman pads the ends to -0.01 and 1.01
        self.assertEqual(bm.interpolate(CFG["macrotargets"]["height"]["parts"], 0.25), [("minheight", 0.4902)])

    def test_adult_female_stack(self):
        md = bm.clean_macros({"gender": 0, "age": 0.75, "height": 0.75, "race": {"caucasian": 1}})
        st = dict(bm.macro_stack(md, CFG))
        self.assertFalse(any("child" in k or "baby" in k for k in st))
        self.assertAlmostEqual(st["macrodetails/caucasian-female-young"], 0.5098 * 0.9902, places=3)
        self.assertIn("macrodetails/height/female-old-averagemuscle-averageweight-maxheight", st)
        self.assertFalse(any("averagecup-averagefirmness" in k for k in st))   # MakeHuman has no such target

    def test_floor_mixes_child_and_young(self):
        md = bm.clean_macros({"age": bm.AGE_FLOOR, "race": {"african": 1}})
        ages = {k.split("-")[2] for k in dict(bm.macro_stack(md, CFG)) if k.startswith("macrodetails/african")}
        self.assertEqual(ages, {"child", "young"})     # an 18-year-old is half way between (MakeHuman's own model)


class Geometry(unittest.TestCase):
    def test_hull_perimeter(self):
        sq = np.array([[0, 0], [1, 0], [1, 1], [0, 1], [0.5, 0.5], [0.2, 0.7]])
        self.assertAlmostEqual(bm.hull_perimeter(sq), 4.0)
        t = np.linspace(0, 2 * math.pi, 400, endpoint=False)
        self.assertAlmostEqual(bm.hull_perimeter(np.stack([np.cos(t), np.sin(t)], 1)), 2 * math.pi, places=3)
        self.assertEqual(bm.hull_perimeter([[0, 0], [1, 1]]), 0.0)

    def test_girth_of_a_cylinder(self):
        t = np.linspace(0, 2 * math.pi, 200, endpoint=False)
        ring = lambda y, r: np.stack([r * np.cos(t), np.full_like(t, y), r * np.sin(t)], 1)
        B = np.concatenate([ring(y, 1.0 + 0.1 * y) for y in np.linspace(0, 5, 51)])
        g = bm.girth(B, np.ones(len(B), bool), 2.0, slab=0.04)
        self.assertAlmostEqual(g, 2 * math.pi * 1.2, places=2)

    def test_iou(self):
        a = np.zeros((10, 10), bool); b = a.copy()
        self.assertEqual(bm.iou(a, b), 0.0)
        a[:5] = True; b[:, :5] = True
        self.assertAlmostEqual(bm.iou(a, b), 25 / 75)
        self.assertEqual(bm.iou(a, a), 1.0)

    def test_rot_between(self):
        for a, b in (([1, 0, 0], [0, 1, 0]), ([0, 0, 1], [0, 0, -1]), ([1, 2, 3], [1, 2, 3]), ([0.2, -1, 0.1], [0, -1, 0])):
            a = np.array(a, float); b = np.array(b, float)
            R = bm.rot_between(a, b)
            np.testing.assert_allclose(R @ (a / np.linalg.norm(a)), b / np.linalg.norm(b), atol=1e-9)
            np.testing.assert_allclose(R @ R.T, np.eye(3), atol=1e-9)

    @unittest.skipUnless(importlib.util.find_spec("cv2"), "needs OpenCV")
    def test_raster_square(self):
        import fit_body as FB
        uv = np.array([[2, 2], [8, 2], [8, 8], [2, 8]], float)
        m = FB.raster((12, 12), uv, np.array([[0, 1, 2], [0, 2, 3]]))
        self.assertTrue(30 <= m.sum() <= 49)


class Contract(unittest.TestCase):
    def test_fit_ok(self):
        r = BL.validate_fit({"images_b64": [jpeg(), "data:image/jpeg;base64," + jpeg()], "hints": {"height_cm": 176, "age_years": 25}})
        self.assertEqual([k for k, _ in r["images"]], ["jpg", "jpg"])
        self.assertEqual(r["hints"], {"height_cm": 176.0, "age_years": 25.0})

    def test_fit_refuses(self):
        bad = [{}, {"images_b64": []}, {"images_b64": [jpeg()] * 5}, {"images_b64": ["!!"]}, {"images_b64": [jpeg(10)]},
               {"images_b64": [base64.b64encode(b"GIF89a" + b"\0" * 3000).decode()]}, {"images_b64": [jpeg()], "x": 1},
               {"images_b64": [jpeg()], "hints": {"height_cm": 300}}, {"images_b64": [jpeg()], "hints": {"shoe": 1}}]
        for b in bad:
            with self.assertRaises(ValueError, msg=str(b)[:60]): BL.validate_fit(b)

    def test_fit_age_floor(self):
        with self.assertRaises(BL.AgeFloorError): BL.validate_fit({"images_b64": [jpeg()], "hints": {"age_years": 16}})
        with self.assertRaises(BL.AgeFloorError): BL.validate_fit({"images_b64": [jpeg()], "hints": {"macros": {"age": 0.2}}})

    def test_build(self):
        r = BL.validate_build({"macros": {"gender": 0}, "targets": {"waist": -0.3}})
        self.assertEqual((r["macros"]["gender"], r["targets"], r["dials"]), (0.0, {"waist": -0.3}, True))
        with self.assertRaises(BL.AgeFloorError): BL.validate_build({"macros": {"age": 0.1}})
        with self.assertRaises(ValueError): BL.validate_build({"dials": "yes"})

    def test_thread_names(self):
        r = BL.validate_build({"macros": {"sex": 0.1, "bustSize": 0.7, "european": 1, "weight": 0.6}, "targets": {"upperLegLength": 0.2}})
        self.assertEqual((r["macros"]["gender"], r["macros"]["cupsize"], r["macros"]["weight"]), (0.1, 0.7, 0.6))
        self.assertEqual(r["macros"]["race"], {"african": 0.0, "asian": 0.0, "caucasian": 1.0})
        self.assertEqual(r["targets"], {"upperLegLength": 0.2})
        self.assertEqual(bm.to_thread(r["macros"])["european"], 1.0)
        self.assertEqual(bm.to_thread(r["macros"])["sex"], 0.1)
        for bad in ({"sex": 0.1, "gender": 0.2}, {"european": 1, "race": {"asian": 1}}):
            with self.assertRaises(ValueError): BL.validate_build({"macros": bad})

    def test_fit_overlays_and_weights(self):
        r = BL.validate_fit({"images_b64": [jpeg(), jpeg()], "hints": {"weights": {"1": 0.5}}, "overlays": True})
        self.assertEqual((r["overlays"], r["hints"]["weights"]), (True, {"1": 0.5}))
        for b in ({"images_b64": [jpeg()], "hints": {"weights": {"1": 0.5}}}, {"images_b64": [jpeg()], "overlays": "yes"},
                  {"images_b64": [jpeg()], "hints": {"weights": {"walk": 1}}}):
            with self.assertRaises(ValueError, msg=str(b)[:80]): BL.validate_fit(b)

    def test_length_targets_are_known(self):
        for n in bm.LENGTH_TARGETS: self.assertIn(n, bm.TARGETS)
        self.assertTrue(set(bm.FIT_TARGETS) <= set(bm.TARGETS))


@unittest.skipUnless(os.environ.get("MPFB_DATA"), "set MPFB_DATA to MPFB's data folder")
class RealBody(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.b = bm.Body()

    def test_default_body(self):
        m = self.b.measure(self.b.shape({}))
        self.assertAlmostEqual(m["height_cm"], 165.9, delta=0.2)
        for k in ("shoulder_cm", "chest_cm", "waist_cm", "hips_cm", "inseam_cm"): self.assertGreater(m[k], 30)

    def test_height_dial_grows_the_body(self):
        lo = self.b.measure(self.b.shape({"height": 0.2}))["height_cm"]; hi = self.b.measure(self.b.shape({"height": 0.8}))["height_cm"]
        self.assertGreater(hi, lo + 20)

    def test_pose_keeps_bone_lengths(self):
        V = self.b.shape({}); J = self.b.joints(V)
        X, heads, tails = self.b.pose(V, J, {"upperarm_l": [0.1, -1, 0], "thigh_r": [0, -1, 0.4]}, yaw=30)
        for bone in ("upperarm_l", "thigh_r", "lowerarm_l"):
            self.assertAlmostEqual(np.linalg.norm(tails[bone] - heads[bone]), np.linalg.norm(J[bone][1] - J[bone][0]), places=4)
        self.assertEqual(X.shape, (self.b.nb, 3))


if __name__ == "__main__":
    unittest.main(verbosity=1)
