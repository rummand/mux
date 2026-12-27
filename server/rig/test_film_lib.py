"""film_lib: the sitting solve, the hands reaching, the talking face, the haul's shots. No Blender."""
import json, math, os, sys, unittest

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import film_lib as F  # noqa: E402
import motion_lib as M  # noqa: E402

REST = json.load(open(os.path.join(here, "fixtures", "performer_rest.json")))


class Sit(unittest.TestCase):
    def test_she_sits_on_the_seat_with_her_feet_on_the_floor(self):
        t = M.Target(REST)
        P, sofa = F.sit_pose(t)
        W, ph = F.solve(t, P)
        H = t.fk(W, ph)
        for s in "lr":
            hip, knee, ankle = H["thigh_" + s], H["calf_" + s], H["foot_" + s]
            self.assertAlmostEqual(ankle[2], t.head["foot_" + s][2], places=3)      # feet flat on the floor
            self.assertLess(ankle[1], sofa["front_y"] - 0.1)                       # ahead of the seat
            self.assertLess(knee[1], sofa["front_y"])                              # knees past its edge
            for k in range(11):                                                    # the thigh rests on, not in, it
                p = M.vlerp(hip, knee, k / 10)
                if p[1] > sofa["front_y"]:
                    self.assertGreater(p[2] - 0.075, F.SEAT_H - F.SEAT_SINK - 0.03)
            bend = math.degrees(math.acos(M.vdot(M.vnorm(M.vsub(knee, hip)), M.vnorm(M.vsub(ankle, knee)))))
            self.assertTrue(60 < bend < 110, bend)
        self.assertGreater(min(H["thigh_l"][2], H["thigh_r"][2]), F.SEAT_H)
        self.assertGreater(sofa["back_y"], H["spine_03"][1])                       # the back cushion behind her


class Reach(unittest.TestCase):
    def test_hands_reach_their_point_and_turn_their_palms(self):
        t = M.Target(REST)
        P, _ = F.sit_pose(t)
        P["hands"] = {"l": F._H((0.1, -0.3, 1.0), (0, -0.3, 1), (-1, 0, 0)), "r": F._H((-0.2, -0.42, 0.85), (-0.15, -1, 0.35), (0.1, -0.35, 1))}
        W, ph = F.solve(t, P)
        for s in "lr":
            d, n = M._palm(t, W, s)
            hs = P["hands"][s]
            lp = 0.5 * M.vlen(M.vsub(t.head["middle_01_" + s], t.head["hand_" + s]))
            at = M.vadd(t.fk(W, ph)["hand_" + s], M.vscale(d, lp))
            self.assertLess(M.vlen(M.vsub(at, hs["at"])), 0.01, s)
            self.assertLess(math.degrees(math.acos(min(1, M.vdot(d, M.vnorm(hs["dir"]))))), 3, s)
            want = M.vnorm(M.vsub(hs["palm"], M.vscale(M.vnorm(hs["dir"]), M.vdot(hs["palm"], M.vnorm(hs["dir"])))))
            self.assertLess(math.degrees(math.acos(min(1, M.vdot(n, want)))), 5, s)

    def test_a_pointing_hand_has_its_index_straight_and_the_others_curled(self):
        t = M.Target(REST)
        W = M._fill(t, {})
        F.hand_shape(t, W, "r", "point")
        def bend(a, b):   # the joint's turn from its rest
            rest = M.qmul(M.qconj(t.R[a]), t.R[b])
            return M.qangle(M.qmul(M.qconj(rest), M.qmul(M.qconj(W[a]), W[b])))
        self.assertLess(bend("index_01_r", "index_02_r"), 10)
        self.assertGreater(bend("middle_01_r", "middle_02_r"), 50)


class Talk(unittest.TestCase):
    def test_the_face_talks_in_a_rhythm_deterministic_for_a_seed(self):
        a = F.talk_face(6, 24, 3, speech=[(0.4, 2.4), (3.0, 5.2)])
        b = F.talk_face(6, 24, 3, speech=[(0.4, 2.4), (3.0, 5.2)])
        c = F.talk_face(6, 24, 4, speech=[(0.4, 2.4), (3.0, 5.2)])
        self.assertEqual(a, b)
        self.assertNotEqual(a[0], c[0])
        keys, head, info = a
        jaw = [keys[f].get("jawOpen", 0) for f in range(1, 145)]
        self.assertLess(max(jaw), 0.65)
        self.assertGreater(max(jaw[12:58]), 0.25)                     # the mouth opens while she talks
        self.assertLess(max(jaw[62:70]), 0.05)                        # and rests in the pause
        opens = sum(1 for i in range(12, 58) if jaw[i] > jaw[i - 1] and jaw[i] >= jaw[i + 1] and jaw[i] > 0.1)
        self.assertTrue(4 <= opens <= 14, opens)                      # syllables, not a flap
        self.assertTrue(all(0 <= v <= 1 for k in keys.values() for v in k.values()))
        self.assertTrue(1 <= info["blinks"] <= 3, info)
        self.assertTrue(all(abs(v) < 8 for h in head.values() for v in h))


class Shots(unittest.TestCase):
    def test_every_shot_solves_on_the_floor_and_repeats_for_a_seed(self):
        for name in F.SHOTS:
            a = F.shot(name, REST, seed=1)
            b = F.shot(name, REST, seed=1)
            t = a["target"]
            self.assertEqual(a["frames"][10]["rot"]["hand_r"], b["frames"][10]["rot"]["hand_r"], name)
            self.assertEqual(len(a["camera"]), len(a["frames"]))
            for fr in a["frames"]:
                H = t.fk(fr["rot"], fr["pelvis"])
                for s in "lr":
                    self.assertGreater(H["foot_" + s][2], t.ankle_h - 0.01, name)
                    self.assertGreater(H["ball_" + s][2], t.ball_h - 0.02, name)


if __name__ == "__main__":
    unittest.main()
