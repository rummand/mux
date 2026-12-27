"""Checks for the lip-sync test's pieces without any model (numpy and scipy only): python3 server/lipsync/test_lipsync.py"""
import json, os, sys, unittest

import numpy as np

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
sys.path.insert(0, os.path.join(here, "..", "rig"))
import face_tracks_lib as F
import a2f_onnx as A
import visemes as V
import performance_lib as P


class Lag(unittest.TestCase):
    def test_sign_and_size(self):
        rng = np.random.default_rng(1)
        env = np.convolve(rng.random(200), np.ones(4) / 4, "same")
        for shift in (-2, 0, 3):
            mouth = np.roll(env, shift)  # positive shift: the mouth comes later
            ms, c = F.lag(env, mouth)
            self.assertAlmostEqual(ms, shift * 1000 / 30, delta=12)
            self.assertGreater(c, 0.9)


class Visemes(unittest.TestCase):
    def test_mapping(self):
        self.assertEqual(V.viseme_of("p"), "PP")
        self.assertEqual(V.viseme_of("mː"), "PP")
        self.assertEqual(V.viseme_of("ɑː"), "aa")
        self.assertEqual(V.viseme_of("ʂ"), "CH")
        self.assertEqual(V.viseme_of("ʉ"), "U")
        self.assertEqual(V.viseme_of("tʃ"), "CH")

    def test_lips_close_on_m_and_open_on_a(self):
        segs = [(0.30, 0.40, "m"), (0.40, 0.60, "a"), (0.60, 0.70, "m")]
        env = np.ones(40, np.float32) * 0.5
        w = V.weights(segs, env, 1.2, lead=0.0)
        f = lambda t: int(t * 30)
        jaw, press = F.IDX["jawOpen"], F.IDX["mouthPressLeft"]
        self.assertGreater(w[f(0.5), jaw], 0.3)
        self.assertLess(w[f(0.35), jaw], w[f(0.5), jaw] / 2)
        self.assertGreater(w[f(0.35), press], 0.2)
        self.assertLess(w[f(1.1), jaw], 0.05)  # rest after the line

    def test_lead_moves_shapes_earlier(self):
        segs = [(0.50, 0.70, "a")]
        env = np.ones(40, np.float32)
        a0 = V.weights(segs, env, 1.2, lead=0.0)[:, F.IDX["jawOpen"]]
        a1 = V.weights(segs, env, 1.2, lead=0.1)[:, F.IDX["jawOpen"]]
        self.assertLess(np.argmax(a1), np.argmax(a0))


class Solver(unittest.TestCase):
    def test_box_qp_matches_bounds_and_optimum(self):
        rng = np.random.default_rng(3)
        M = rng.standard_normal((30, 8))
        A_ = M.T @ M + 0.1 * np.eye(8)
        x_true = np.array([0.2, 0.0, 1.0, 0.5, 0.0, 0.9, 0.3, 0.0])
        b = A_ @ x_true
        x = A.qp_box(A_, b, np.zeros(8), np.ones(8))
        self.assertTrue(np.allclose(x, x_true, atol=1e-6))
        x2 = A.qp_box(A_, A_ @ (x_true * 3 - 1), np.zeros(8), np.ones(8))
        self.assertTrue((x2 >= -1e-9).all() and (x2 <= 1 + 1e-9).all())

    def test_smoother_passes_through_at_zero(self):
        s = A.Smoother(0.0)
        v = np.arange(5.0)
        self.assertTrue(np.allclose(s(v, 1 / 60), v))


class Take(unittest.TestCase):
    def test_take_is_a_valid_performance(self):
        n = 160
        w = np.zeros((n, 52), np.float32)
        w[:, F.IDX["jawOpen"]] = 0.5 + 0.4 * np.sin(np.arange(n) / 3)
        env = np.abs(np.sin(np.arange(n) / 3)).astype(np.float32)
        w2, head, gaze = F.finish(w, env)
        tracks = F.to_take(w2, head, gaze, 5.0)
        body = {"take": {"fps": 30, "seconds": 5.0, "tracks": tracks}, "framing": "head-and-shoulders"}
        r = P.validate(body)
        self.assertEqual(r["frames"], 150)
        self.assertIn("eyeBlinkLeft", tracks)
        self.assertLessEqual(sum(len(v) for v in tracks.values()), 20000)
        # thinning keeps the curve: sampled back within 0.01
        jaw = [P.sample([(t, v, "linear") for t, v in tracks["jawOpen"]], i / 30) for i in range(150)]
        self.assertLess(np.max(np.abs(np.array(jaw) - np.clip(w2[:150, F.IDX["jawOpen"]], 0, 1))), 0.01)


if __name__ == "__main__":
    unittest.main(verbosity=1)
