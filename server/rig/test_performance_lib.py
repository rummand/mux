"""performance_lib: the take's checks, the sampler, gaze, the head's turn and the gain. No Blender.

Run: python3 server/rig/test_performance_lib.py   (standard library only)
"""
import math, os, sys, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import performance_lib as PL  # noqa: E402


def ask(tracks=None, **kw):
    b = {"take": {"fps": 24, "seconds": 5, "tracks": tracks if tracks is not None else {"jawOpen": [[0, 0], [2.5, 1], [5, 0]]}}}
    b.update(kw)
    return b


class Validate(unittest.TestCase):
    def test_defaults(self):
        r = PL.validate(ask())
        self.assertEqual((r["fps"], r["seconds"], r["frames"]), (24, 5.0, 120))
        self.assertEqual(r["size"], [768, 1344])
        self.assertEqual((r["framing"], r["quality"]), ("head-and-shoulders", "final"))
        self.assertEqual(r["tracks"]["jawOpen"], [(0.0, 0.0, "linear"), (2.5, 1.0, "linear"), (5.0, 0.0, "linear")])

    def test_every_control_is_accepted(self):
        self.assertEqual(len(PL.ARKIT), 52)
        tracks = {n: [[0, 0.5 if n in PL.ARKIT else 10 if n in PL.HEAD else -0.5, "hold"]] for n in PL.CONTROLS}
        r = PL.validate(ask(tracks, size="1088x1920", framing="face", quality="draft"))
        self.assertEqual(len(r["tracks"]), 57)
        self.assertEqual((r["size"], r["framing"], r["quality"]), ([1088, 1920], "face", "draft"))

    def test_bad_requests_name_the_field(self):
        cases = [
            ([], "the body"),
            ({}, "take is required"),
            ({"take": {"fps": 24}}, "take.seconds is required"),
            ({"take": {"fps": 24, "seconds": 0.5}}, "take.seconds must be from 1 to 10"),
            ({"take": {"fps": 24, "seconds": 11}}, "take.seconds must be from 1 to 10"),
            ({"take": {"fps": 60, "seconds": 2}}, "take.fps"),
            ({"take": {"fps": 24.5, "seconds": 2}}, "take.fps"),
            ({"take": {"fps": True, "seconds": 2}}, "take.fps"),
            ({"take": {"seconds": 2, "tracks": []}}, "take.tracks must be an object"),
            (ask({"jawOpenWide": [[0, 1]]}), "take.tracks.jawOpenWide is not a control"),
            (ask({"jawOpen": []}), "take.tracks.jawOpen must be a list"),
            (ask({"jawOpen": [[0]]}), "take.tracks.jawOpen[0] must be"),
            (ask({"jawOpen": [[0, 1.2]]}), "take.tracks.jawOpen[0] value must be from 0 to 1"),
            (ask({"jawOpen": [[0, -0.1]]}), "take.tracks.jawOpen[0] value must be from 0 to 1"),
            (ask({"jawOpen": [[0, "1"]]}), "take.tracks.jawOpen[0] value must be a number"),
            (ask({"jawOpen": [[0, float("nan")]]}), "take.tracks.jawOpen[0] value must be a number"),
            (ask({"head.yaw": [[0, 46]]}), "take.tracks.head.yaw[0] value must be degrees from -45 to 45"),
            (ask({"head.roll": [[0, -45.5]]}), "take.tracks.head.roll[0] value"),
            (ask({"gaze.x": [[0, 1.5]]}), "take.tracks.gaze.x[0] value must be from -1 to 1"),
            (ask({"jawOpen": [[6, 0]]}), "take.tracks.jawOpen[0] time must be from 0 to the take's seconds (5)"),
            (ask({"jawOpen": [[-1, 0]]}), "take.tracks.jawOpen[0] time"),
            (ask({"jawOpen": [[1, 0], [1, 1]]}), "take.tracks.jawOpen[1] time must come after"),
            (ask({"jawOpen": [[0, 0, "bounce"]]}), "take.tracks.jawOpen[0] ease must be one of"),
            (ask({"jawOpen": [[i / 200, 0] for i in range(601)]}), "at most 600 keys"),
            (ask(size="770x1344"), "size: the width must be a multiple of 64"),
            (ask(size="768x4096"), "size: the height"),
            (ask(size="big"), "size must be"),
            (ask(framing="waist"), "framing must be one of"),
            (ask(framing="full-body"), "full-body goes with take.body"),
            (ask(framing="medium"), "medium goes with take.body"),
            (ask({"spineBend": [[0, 5]]}), "take.tracks.spineBend is one of Thread's body keys"),
            (ask(quality="ultra"), "quality must be one of"),
        ]
        for body, words in cases:
            with self.subTest(words=words):
                with self.assertRaises(PL.BadInput) as c:
                    PL.validate(body)
                self.assertIn(words, str(c.exception))


class Sampler(unittest.TestCase):
    K = [(0.0, 0.0, "linear"), (1.0, 1.0, "linear")]

    def test_eases(self):
        self.assertEqual([PL.ease("linear", u) for u in (0, 0.25, 1)], [0, 0.25, 1])
        self.assertAlmostEqual(PL.ease("easeIn", 0.5), 0.25)
        self.assertAlmostEqual(PL.ease("easeOut", 0.5), 0.75)
        self.assertAlmostEqual(PL.ease("easeInOut", 0.25), 0.125)
        self.assertAlmostEqual(PL.ease("easeInOut", 0.5), 0.5)
        self.assertAlmostEqual(PL.ease("easeInOut", 0.75), 0.875)
        self.assertEqual(PL.ease("hold", 0.99), 0)
        for e in PL.EASES[:-1]:
            self.assertAlmostEqual(PL.ease(e, 0), 0)
            self.assertAlmostEqual(PL.ease(e, 1), 1)
            vals = [PL.ease(e, i / 20) for i in range(21)]
            self.assertEqual(vals, sorted(vals), f"{e} never goes back")

    def test_before_between_after(self):
        k = [(1.0, 0.2, "linear"), (2.0, 0.6, "easeIn"), (3.0, 1.0, "hold"), (4.0, 0.0, "linear")]
        self.assertEqual(PL.sample(k, 0), 0.2)
        self.assertAlmostEqual(PL.sample(k, 1.5), 0.4)
        self.assertAlmostEqual(PL.sample(k, 2.5), 0.6 + 0.4 * 0.25)
        self.assertEqual(PL.sample(k, 3.5), 1.0, "hold keeps the value until the next key")
        self.assertEqual(PL.sample(k, 4), 0.0)
        self.assertEqual(PL.sample(k, 9), 0.0)
        self.assertEqual(PL.sample([(2.0, 0.7, "linear")], 0), 0.7)

    def test_frames_key_every_frame(self):
        r = PL.validate({"take": {"fps": 12, "seconds": 2, "tracks": {"jawOpen": [[0, 0], [1, 1]], "tongueOut": [[0.5, 1, "hold"]]}}})
        face, head = PL.frames(r)
        self.assertEqual(len(face), 24)
        self.assertIsNone(head)
        self.assertEqual(face[0], {"jawOpen": 0.0, "tongueOut": 1.0})
        self.assertAlmostEqual(face[6]["jawOpen"], 0.5)
        self.assertEqual(face[23]["jawOpen"], 1.0)
        spec = PL.job_spec(r, "/out")
        self.assertEqual(sorted(spec["keys"], key=int), [str(i) for i in range(1, 25)], "Blender frames from 1")
        self.assertEqual((spec["frames"], spec["fps"], spec["size"], spec["blend"], spec["out"]), (24, 12, "768x1344", False, "/out"))
        self.assertNotIn("head", spec)
        self.assertEqual((spec["span"], spec["samples"]), (0.2, 64))

    def test_gaze_and_head(self):
        r = PL.validate({"take": {"fps": 24, "seconds": 1, "tracks": {
            "gaze.x": [[0, 1], [1, -1]], "gaze.y": [[0, -0.5]], "eyeLookUpLeft": [[0, 0.3]], "head.yaw": [[0, 0], [1, 30]], "head.roll": [[0, -10]]}}})
        face, head = PL.frames(r)
        f0 = face[0]
        self.assertEqual(len(f0), 8, "every eyeLook unit is keyed when gaze moves")
        self.assertEqual((f0["eyeLookOutLeft"], f0["eyeLookInRight"], f0["eyeLookInLeft"], f0["eyeLookOutRight"]), (1, 1, 0, 0))
        self.assertEqual((f0["eyeLookDownLeft"], f0["eyeLookDownRight"], f0["eyeLookUpRight"]), (0.5, 0.5, 0))
        self.assertEqual(f0["eyeLookUpLeft"], 0.3, "an eyeLook track of its own is kept where gaze is lower")
        self.assertGreater(face[-1]["eyeLookInLeft"], 0.9)
        self.assertEqual(head[0], [0.0, 0.0, -10.0])
        self.assertAlmostEqual(head[12][0], 15.0)
        spec = PL.job_spec(r, "/o")
        self.assertEqual(spec["head"]["1"], [0.0, 0.0, -10.0])


class Directions(unittest.TestCase):
    def apply(self, m, v):
        return [sum(m[i][k] * v[k] for k in range(3)) for i in range(3)]

    def test_head_turns_as_the_contract_says(self):
        face = [0, -1, 0]  # the Performer faces -Y; its left is +X; up is +Z
        self.assertGreater(self.apply(PL.head_matrix(30, 0, 0), face)[0], 0.4, "yaw + turns to its left")
        self.assertGreater(self.apply(PL.head_matrix(0, 30, 0), face)[2], 0.4, "pitch + looks up")
        self.assertGreater(self.apply(PL.head_matrix(0, 0, 30), [0, 0, 1])[0], 0.4, "roll + tilts the top to its left")
        m = PL.head_matrix(20, -15, 40)
        for i in range(3):  # a rotation
            for j in range(3):
                self.assertAlmostEqual(sum(m[i][k] * m[j][k] for k in range(3)), 1.0 if i == j else 0.0)

    def test_neck_weight(self):
        top, h = 1.7, 1.7
        self.assertEqual(PL.neck_weight(top, top, h), 1)
        self.assertEqual(PL.neck_weight(top - 0.14 * h, top, h), 1)
        self.assertEqual(PL.neck_weight(top - 0.3 * h, top, h), 0)
        mid = PL.neck_weight(top - 0.165 * h, top, h)
        self.assertTrue(0.3 < mid < 0.7)


class Gain(unittest.TestCase):
    def test_the_mapping_thread_matches(self):
        self.assertAlmostEqual(PL.shape_value("jawOpen", 0.5), 0.8)
        self.assertEqual(PL.shape_value("jawOpen", 1), 1.6)
        self.assertEqual(PL.shape_value("jawOpen", 1, gain=3), 2.0, "capped at the slider's top")
        self.assertEqual(PL.shape_value("tongueOut", 0.5), 1.5)
        self.assertEqual(PL.shape_value("tongueOut", 1), 3.0)
        self.assertEqual((PL.slider_top("jawOpen"), PL.slider_top("tongueOut")), (2.0, 3.0))
        self.assertTrue(math.isclose(PL.GAIN, 1.6))


class Body(unittest.TestCase):
    def take(self, **kw):
        t = {"fps": 24, "seconds": 2, "body": {"motion": "cmu-142_18", "rate": 1.25},
             "tracks": {"mouthSmileLeft": [[0, 0.2], [2, 0.8]], "head.yaw": [[0, 0], [2, -10]]}}
        t.update(kw)
        return {"take": t}

    def test_face_and_body_together(self):
        r = PL.validate(self.take(body_shape={"macros": {"gender": 0, "age": 0.51, "race": {"caucasian": 2}}, "targets": {"neckHeight": 0.02}}))
        self.assertEqual((r["framing"], r["size"]), ("full-body", [1344, 768]))
        self.assertEqual(r["body"], {"motion": "cmu-142_18", "rate": 1.25, "on_spot": False})
        self.assertEqual(r["body_shape"]["macros"]["race"], {"african": 0.0, "asian": 0.0, "caucasian": 1.0})
        spec = PL.body_job_spec(r, "/tmp/x", {"frames": 48})
        self.assertEqual((len(spec["keys"]), len(spec["head"])), (48, 48))
        self.assertAlmostEqual(spec["head"]["48"][0], -10 * 47 / 48, places=3)   # frame i is at (i - 1) / fps
        self.assertEqual((spec["macros"]["gender"], spec["targets"]), (0.0, {"neckHeight": 0.02}))
        self.assertEqual((spec["lens"], spec["camera_distance"]), (35, 4.0))
        for fr in ("medium", "head-and-shoulders", "face"):
            spec = PL.body_job_spec(PL.validate({**self.take(), "framing": fr}), "/tmp/x", {})
            self.assertIn(spec["aim"], ("spine_03", "neck_01", "head"))
        spec = PL.body_job_spec(PL.validate(self.take(tracks={})), "/tmp/x", {})
        self.assertNotIn("keys", spec)
        self.assertEqual((spec["macros"], spec["targets"]), ({}, {}), "no shape: the default body")

    def test_shape_checks(self):
        for shape, words in (({"macros": {"age": 0.3}}, "under 18"), ({"macros": {"height": 1.2}}, "macros.height must be from 0 to 1"),
                             ({"macros": {"tall": 1}}, "macros.tall is not a dial"), ({"targets": {"hips": 2}}, "targets.hips must be from -1 to 1"),
                             ({"targets": {"shoulder": 0.1}}, "targets.shoulder is not a target"), ({"pose": {}}, "body_shape.pose"),
                             ({"macros": {"race": {"martian": 1}}}, "macros.race")):
            with self.assertRaises(PL.BadInput) as c:
                PL.validate(self.take(body_shape=shape))
            self.assertIn(words, str(c.exception))

    def test_names_match_body_model(self):
        try:
            import body_model as BM
        except ImportError:
            self.skipTest("numpy is not here")
        self.assertEqual(PL.SHAPE_MACROS, BM.MACROS)
        self.assertEqual(PL.SHAPE_RACES, BM.RACES)
        self.assertEqual(set(PL.SHAPE_TARGETS), set(BM.TARGETS))
        self.assertEqual(PL.AGE_FLOOR, BM.AGE_FLOOR)


if __name__ == "__main__":
    unittest.main()
