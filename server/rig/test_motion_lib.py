"""Checks of motion_lib without Blender: python3 -I server/rig/test_motion_lib.py

Fixtures: fixtures/performer_rest.json is the Performer's game_engine skeleton at rest (MPFB MakeHuman with Elin's
macros, CC0), fixtures/cmu_35_01_30fps.bvh two seconds of CMU subject 35's walk (every 4th frame, the T-pose kept).
The data used here was obtained from mocap.cs.cmu.edu; the database was created with funding from NSF EIA-0196217.
"""
import json, math, os, sys, unittest

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import motion_lib as M  # noqa: E402

REST = json.load(open(os.path.join(here, "fixtures", "performer_rest.json")))
BVH_TEXT = open(os.path.join(here, "fixtures", "cmu_35_01_30fps.bvh")).read()


def close(a, b, tol=1e-6):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def angle(a, b):
    return math.degrees(math.acos(max(-1.0, min(1.0, M.vdot(M.vnorm(a), M.vnorm(b))))))


TINY = """HIERARCHY
ROOT Hips
{
  OFFSET 0 0 0
  CHANNELS 6 Xposition Yposition Zposition Zrotation Yrotation Xrotation
  JOINT Leg
  {
    OFFSET 1 -2 0
    CHANNELS 3 Zrotation Yrotation Xrotation
    End Site
    {
      OFFSET 0 -3 0
    }
  }
  JOINT Spine
  {
    OFFSET 0 1 0
    CHANNELS 3 Zrotation Yrotation Xrotation
  }
}
MOTION
Frames: 2
Frame Time: 0.5
0 10 0 0 0 0 0 0 0 0 0 0
1 10 0 0 90 0 90 0 0 0 0 0
"""


class Maths(unittest.TestCase):
    def test_arc_takes_a_onto_b(self):
        for a, b in (((1, 0, 0), (0, 1, 0)), ((0, 0, 1), (0, 0, -1)), ((0.3, -0.2, 0.9), (-0.5, 0.1, 0.2))):
            self.assertLess(angle(M.qrot(M.qarc(a, b), a), b), 1e-4)

    def test_euler_yxz_round_trip(self):
        for e in ((10, 20, 30), (-25, 5, -15), (0, -40, 12)):
            q = M.qfrom_euler_yxz(*e)
            self.assertTrue(close(M.qeuler_yxz(q), e, 1e-6), (e, M.qeuler_yxz(q)))

    def test_matrix_to_quaternion(self):
        q = M.qnorm((0.8, 0.1, -0.3, 0.5))
        cols = [M.qrot(q, v) for v in ((1, 0, 0), (0, 1, 0), (0, 0, 1))]
        rows = [[cols[c][r] for c in range(3)] for r in range(3)]
        q2 = M.qfrommat(rows)
        self.assertTrue(close(q, q2, 1e-9) or close(q, tuple(-x for x in q2), 1e-9))

    def test_slerp_ends_and_middle(self):
        a, b = M.qaxis((0, 0, 1), 0), M.qaxis((0, 0, 1), 90)
        self.assertTrue(close(M.qslerp(a, b, 0), a) and close(M.qslerp(a, b, 1), b, 1e-9))
        self.assertAlmostEqual(M.qangle(M.qslerp(a, b, 0.5)), 45, places=6)

    def test_soft_clamp_never_passes_the_stop(self):
        self.assertEqual(M.soft_clamp(5, -8, 26), 5)
        self.assertLess(M.soft_clamp(80, -8, 26), 26)
        self.assertGreaterEqual(M.soft_clamp(-80, -8, 26), -8)
        self.assertLess(M.soft_clamp(25.5, -8, 26), 25.5)


class Bvh(unittest.TestCase):
    def test_parse_and_fk(self):
        b = M.parse_bvh(TINY)
        self.assertEqual(b.names, ["Hips", "Leg", "Spine"])
        self.assertEqual(b.parent, [-1, 0, 0])
        self.assertEqual(b.end[1], (0.0, -3.0, 0.0))
        self.assertEqual(len(b.frames), 2)
        p, r = M.bvh_fk(b, b.frames[0])
        self.assertTrue(close(p[1], (1, 8, 0)))
        # frame 1: the root moved to x = 1 and turned 90° about y; the leg's own 90° about z doesn't move its head
        p, r = M.bvh_fk(b, b.frames[1])
        self.assertTrue(close(p[1], M.vadd((1, 10, 0), M.qrot(M.qaxis((0, 1, 0), 90), (1, -2, 0))), 1e-9))
        self.assertTrue(close(p[1], (1, 8, -1), 1e-9))
        # the leg's end: the root's turn, then the leg's 90° about z on (0, -3, 0)
        end = M.vadd(p[1], M.qrot(r[1], b.end[1]))
        self.assertTrue(close(end, M.vadd((1, 8, -1), M.qrot(M.qmul(M.qaxis((0, 1, 0), 90), M.qaxis((0, 0, 1), 90)), (0, -3, 0))), 1e-9))

    def test_bad_bvh_says_why(self):
        with self.assertRaises(M.BadInput):
            M.parse_bvh("hello")
        with self.assertRaisesRegex(M.BadInput, "missing"):
            M.clip_from_bvh(M.parse_bvh(TINY))

    def test_cmu_unit(self):
        # the CMU leg (femur + tibia) of an adult is 0.7–0.95 m
        b = M.parse_bvh(BVH_TEXT)
        c = M.clip_from_bvh(b, fps=30)
        self.assertTrue(0.7 < c["leg_m"] < 0.95, c["leg_m"])


class Clip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.b = M.parse_bvh(BVH_TEXT)
        cls.clip = M.clip_from_bvh(cls.b, fps=30, meta={"id": "cmu-35_01"})

    def test_shape_and_floor(self):
        c = self.clip
        self.assertEqual(c["frames"], 60)
        self.assertEqual(set(c["rot"]), set(M.CANON))
        toes = sorted(p[2] for k in ("toe_l", "toe_r") for p in c["feet"][k])
        self.assertAlmostEqual(toes[int(len(toes) * 0.02)], 0.0, places=6)
        self.assertTrue(0.7 < c["hips"][0][2] < 1.1)

    def test_rotations_carry_the_source_directions(self):
        """Every direction-matched bone's canonical direction, turned by its clip rotation, is the source's segment."""
        b, c = self.b, self.clip
        for f in (0, 29, 59):
            P, R = M.bvh_fk(b, b.frames[1 + f])
            for bone, (rj, fr, to) in M.CMU_MAP.items():
                if M.CANON_DIR[bone] is None:
                    continue
                src = M.to_canon(M.vsub(M._pt(b, P, R, to), M._pt(b, P, R, fr)))
                self.assertLess(angle(M.qrot(tuple(c["rot"][bone][f]), M.CANON_DIR[bone]), src), 0.01, (f, bone))

    def test_contacts_alternate_in_a_walk(self):
        c = self.clip
        for side in "lr":
            flags = [int(x) for x in c["contacts"][f"heel_{side}"]]
            self.assertTrue(0 < sum(flags) < len(flags))
        # both feet are never off the floor together in a walk (no flight phase), give or take a frame
        both_up = sum(1 for i in range(c["frames"]) if all(c["contacts"][k][i] == "0" for k in c["contacts"]))
        self.assertLessEqual(both_up, 3)

    def test_tidy(self):
        self.assertEqual(M.tidy([1, 1, 1, 0, 1, 1, 1, 0, 0, 0, 1, 0, 0]), [1, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0])

    def test_walk_window_and_turn(self):
        c, (a, e) = M.facing_walk(self.clip, 1.5)
        self.assertEqual(e - a, 45)
        self.assertTrue(close(c["hips"][0][:2], (0, 0), 1e-9))
        self.assertLess(abs(M.heading(c)), 1e-6)
        self.assertLess(c["hips"][-1][1], -0.8)  # 1.5 s of a 1.3 m/s walk, toward -y

    def test_rate_plays_faster(self):
        fast = M.clip_from_bvh(self.b, fps=30, rate=1.5)
        self.assertEqual(fast["frames"], 40)
        with self.assertRaisesRegex(M.BadInput, "rate"):
            M.clip_from_bvh(self.b, fps=30, rate=3)

    def test_pack_is_valid_json_clip(self):
        packed = json.loads(json.dumps(M.pack(self.clip)))
        M.check_clip(packed)

    def test_check_clip_names_the_field(self):
        good = json.loads(json.dumps(M.pack(self.clip)))
        cases = [({"format": "x"}, "format"), ({"fps": 7}, "fps"), ({"leg_m": 3}, "leg_m"), ({"hips": [[0, 0, 0]]}, "hips"),
                 ({"rot": {"tail": []}}, "rot.tail"), ({"contacts": {"heel_l": "01"}}, "contacts.heel_l")]
        for patch, field in cases:
            bad = dict(good, **patch)
            with self.assertRaisesRegex(M.BadInput, field):
                M.check_clip(bad, "motion")
        bad = json.loads(json.dumps(good))
        bad["rot"]["head"][3] = [2, 0, 0, 0]
        with self.assertRaisesRegex(M.BadInput, r"rot.head\[3\]"):
            M.check_clip(bad, "motion")


class Retarget(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        b = M.parse_bvh(BVH_TEXT)
        cls.b = b
        cls.clip = M.clip_from_bvh(b, fps=30)

    def test_raw_retarget_matches_directions(self):
        T, frames, _ = M.retarget(self.clip, REST, feet=False, limits=False, fingers=False, arms=False, relax=False, human=False)
        b = self.b
        for f in (0, 30):
            P, R = M.bvh_fk(b, b.frames[1 + f])
            W = frames[f]["rot"]
            H = T.fk(W, frames[f]["pelvis"])
            for bone, (rj, fr, to) in M.CMU_MAP.items():
                if M.CANON_DIR[bone] is None:
                    continue
                src = M.to_canon(M.vsub(M._pt(b, P, R, to), M._pt(b, P, R, fr)))
                self.assertLess(angle(M.vsub(T.tip(W, H, bone), H[bone]), src), 0.01, (f, bone))

    def test_spine_keeps_its_own_curve_at_rest(self):
        """A source standing at its rest pose leaves the target's spine, neck, head and feet at theirs."""
        zero = [0.0] * len(self.b.frames[0])
        b = M.parse_bvh(BVH_TEXT)
        b.frames = [b.frames[0], zero, zero]
        c = M.clip_from_bvh(b, fps=30)
        T, frames, _ = M.retarget(c, REST, feet=False, limits=False, fingers=False, arms=False, human=False)
        W = frames[0]["rot"]
        for bone in ("spine_01", "spine_02", "spine_03", "neck_01", "head", "foot_l", "ball_r"):
            self.assertLess(M.qangle(M.qmul(M.qconj(T.R[bone]), W[bone])), 0.01, bone)

    def test_scale_is_leg_ratio(self):
        T, frames, notes = M.retarget(self.clip, REST)
        self.assertAlmostEqual(notes["scale"], T.leg / self.clip["leg_m"], places=3)

    def test_feet_stop_sliding_and_stay_on_the_floor(self):
        T, raw, _ = M.retarget(self.clip, REST, feet=False)
        T, clean, notes = M.retarget(self.clip, REST)
        before, after = M.foot_slide(T, raw, self.clip), M.foot_slide(T, clean, self.clip)
        self.assertLess(after, 3.0, (before, after))
        self.assertLessEqual(after, before)
        for fr in clean:
            H = T.fk(fr["rot"], fr["pelvis"])
            for s in "lr":
                self.assertGreater(H[f"ball_{s}"][2], T.ball_h - 0.005)

    def test_knees_never_bend_backwards(self):
        T, frames, _ = M.retarget(self.clip, REST)
        for fr in frames:
            W = fr["rot"]
            H = T.fk(W, fr["pelvis"])
            fwd = M.qrot(M.qmul(W["pelvis"], M.qconj(T.R["pelvis"])), (0, -1, 0))
            for s in "lr":
                u = M.vnorm(M.vsub(H[f"calf_{s}"], H[f"thigh_{s}"]))
                v = M.vnorm(M.vsub(T.tip(W, H, f"calf_{s}"), H[f"calf_{s}"]))
                side = M.vsub(v, M.vscale(u, M.vdot(u, v)))
                if M.vlen(side) > 0.09:  # bent more than ~5°
                    self.assertLess(M.vdot(M.vnorm(side), fwd), 0.5)

    def test_spine_held_to_its_range(self):
        q = M.qmul(M.qmul(M.qconj(M.Q_CHAR), M.qfrom_euler_yxz(60, 0, 0)), M.Q_CHAR)  # a 60° bend forward
        q2, held = M.limit_joint("spine_01", q)
        self.assertTrue(held)
        x, y, z = M.qeuler_yxz(M.qmul(M.qmul(M.Q_CHAR, q2), M.qconj(M.Q_CHAR)))
        self.assertLess(x, 26.0)
        self.assertGreater(x, 20.0)

    def test_hands_stay_off_the_hips(self):
        T, frames, notes = M.retarget(self.clip, REST)
        hip_r = abs(T.head["thigh_l"][0] - T.head["thigh_r"][0]) / 2 + 0.075
        for fr in frames:
            W = fr["rot"]
            H = T.fk(W, fr["pelvis"])
            pel = M.qmul(W["pelvis"], M.qconj(T.R["pelvis"]))
            mid = M.vscale(M.vadd(H["thigh_l"], H["thigh_r"]), 0.5)
            for s, sign in (("l", 1), ("r", -1)):
                lp = M.qrot(M.qconj(pel), M.vsub(T.tip(W, H, f"lowerarm_{s}"), mid))
                if abs(lp[2]) < 0.2 and -lp[1] < 0.3:   # beside the hips
                    self.assertGreater(lp[0] * sign, hip_r - 0.03)

    def test_local_pose_rebuilds_the_world_pose(self):
        """Blender's pose (rest-relative basis per bone, the pelvis's location) composes back to the same world."""
        T, frames, _ = M.retarget(self.clip, REST)
        fr = frames[17]
        lp = M.local_pose(T, fr["rot"], fr["pelvis"])
        W2, H2 = {}, {}
        for n in T.order:
            p = T.rest[n]["parent"]
            q, loc = lp[n]
            if p is None:
                W2[n], H2[n] = M.qmul(T.R[n], q), T.head[n]
                continue
            rel = M.qmul(M.qconj(T.R[p]), T.R[n])
            chain = M.qmul(W2[p], rel)
            W2[n] = M.qmul(chain, q)
            off = M.qrot(M.qconj(T.R[p]), M.vsub(T.head[n], T.head[p]))
            H2[n] = M.vadd(M.vadd(H2[p], M.qrot(W2[p], off)), M.qrot(chain, loc))
        H = T.fk(fr["rot"], fr["pelvis"])
        for n in T.order:
            self.assertLess(M.qangle(M.qmul(M.qconj(W2[n]), fr["rot"][n])), 1e-4, n)
            self.assertLess(M.vlen(M.vsub(H2[n], H[n])), 1e-6, n)


class Arms(unittest.TestCase):
    """A take's arms hang the way a relaxed arm does on the Performer, whatever the source held (Bandai Namco's narrow
    skeleton holds its arms out to clear its hips, elbows bent)."""

    def out_and_bend(self, T, frames, side="l", sign=1):
        outs, bends = [], []
        for fr in frames:
            W = fr["rot"]
            H = T.fk(W, fr["pelvis"])
            C = M.qmul(W["spine_03"], M.qconj(T.R["spine_03"]))
            u = M.vnorm(M.vsub(H["lowerarm_" + side], H["upperarm_" + side]))
            l = M.vnorm(M.vsub(T.tip(W, H, "lowerarm_" + side), H["lowerarm_" + side]))
            lat, up = M.qrot(C, (sign, 0, 0)), M.qrot(C, (0, 0, 1))
            outs.append(math.degrees(math.atan2(M.vdot(u, lat), -M.vdot(u, up))))
            bends.append(angle(u, l))
        return sum(outs) / len(outs), sum(bends) / len(bends)

    def test_arms_out_and_bent_come_in_and_ease(self):
        src = M.SOURCES["bandai"]
        b = M.parse_bvh(open(os.path.join(here, "fixtures", "bandai_walk_feminine_019_trim.bvh")).read())
        c = M.clip_from_bvh(b, mapping=src["map"], unit_m=src["unit_m"], fps=24, skip_first=False, rest=src["rest"])
        T, raw, _ = M.retarget(c, REST, relax=False, arms=False, human=False)
        o0, b0 = self.out_and_bend(T, raw)
        self.assertGreater(o0, 9)      # the source's arms: out and bent
        self.assertGreater(b0, 25)
        T, frames, notes = M.retarget(c, REST, arms=False)
        for side, sign in (("l", 1), ("r", -1)):
            o, bend = self.out_and_bend(T, frames, side, sign)
            self.assertAlmostEqual(o, M.ARM_HANG_DEG, delta=2.0)
            self.assertAlmostEqual(bend, M.ELBOW_MEAN_DEG, delta=3.0)
        self.assertGreater(notes["arms_in_deg"], 0)

    def test_arms_already_down_stay_down(self):
        # an arms-down standing pose (every frame alike): upper arm 3 degrees out, elbow 8 degrees, lands as it was
        c = M.clip_from_bvh(M.parse_bvh(BVH_TEXT), fps=30)
        q_up = M.qarc(M.LEFT, M.vnorm((math.sin(math.radians(3)), 0, -math.cos(math.radians(3)))))
        q_lo = M.qarc(M.LEFT, M.vnorm((math.sin(math.radians(3)), -math.sin(math.radians(8)), -math.cos(math.radians(8)))))
        for k in ("pelvis", "spine_01", "spine_02", "spine_03"):
            c["rot"][k] = [(1.0, 0.0, 0.0, 0.0)] * c["frames"]
        c["rot"]["upperarm_l"] = [q_up] * c["frames"]
        c["rot"]["lowerarm_l"] = [q_lo] * c["frames"]
        T, frames, _ = M.retarget(c, REST, arms=False, limits=False, human=False)
        o, bend = self.out_and_bend(T, frames)
        self.assertAlmostEqual(o, 3, delta=1.0)
        self.assertAlmostEqual(bend, 8, delta=1.0)

    def test_no_toe_below_the_floor(self):
        c = M.clip_from_bvh(M.parse_bvh(BVH_TEXT), fps=30)
        T, frames, notes = M.retarget(c, REST)
        for fr in frames:
            H = T.fk(fr["rot"], fr["pelvis"])
            for s in "lr":
                self.assertGreater(T.tip(fr["rot"], H, "ball_" + s)[2], T.tail["ball_" + s][2] - 2e-3)


class Human(unittest.TestCase):
    """More human than human: the palm faces the thigh, and humanize's detail stays small and repeatable."""

    @classmethod
    def setUpClass(cls):
        src = M.SOURCES["bandai"]
        b = M.parse_bvh(open(os.path.join(here, "fixtures", "bandai_walk_feminine_019_trim.bvh")).read())
        cls.clip = M.clip_from_bvh(b, mapping=src["map"], unit_m=src["unit_m"], fps=24, skip_first=False, rest=src["rest"])

    def test_palm_faces_the_thigh_through_the_swing(self):
        T, raw, _ = M.retarget(self.clip, REST, relax=False, human=False)
        self.assertGreater(max(abs(M.palm_twist(T, f["rot"], s)) for f in raw for s in "lr"), 25, "the source turns it")
        for seed in (0, 3):
            T, frames, _ = M.retarget(self.clip, REST, seed=seed)
            for f in frames:
                for s in "lr":
                    self.assertLess(abs(M.palm_twist(T, f["rot"], s)), 25, (s,))

    def test_humanize_is_small(self):
        T, plain, _ = M.retarget(self.clip, REST, human=False)
        T, human, notes = M.retarget(self.clip, REST)
        for a, b in zip(plain, human):
            for bone in ("pelvis", "spine_01", "thigh_l", "thigh_r", "foot_l", "foot_r"):
                self.assertLess(M.qangle(M.qmul(M.qconj(a["rot"][bone]), b["rot"][bone])), 6.0, bone)
            for bone in ("head", "upperarm_l", "upperarm_r", "clavicle_l"):
                self.assertLess(M.qangle(M.qmul(M.qconj(a["rot"][bone]), b["rot"][bone])), 9.0, bone)
            self.assertLess(M.vlen(M.vsub(a["pelvis"], b["pelvis"])), 0.03)
        self.assertLessEqual(notes["human"]["head_level_deg"], 10)
        # the knees are never locked: every frame bends each at least a few degrees
        for f in human:
            H = T.fk(f["rot"], f["pelvis"])
            for s in "lr":
                u = M.vsub(H["calf_" + s], H["thigh_" + s])
                l = M.vsub(H["foot_" + s], H["calf_" + s])
                self.assertGreater(angle(u, l), M.HUMAN["knee_min_deg"] - 1.0)

    def test_deterministic_for_a_seed_and_the_sides_differ(self):
        T, a, _ = M.retarget(self.clip, REST, seed=7)
        T, b, _ = M.retarget(self.clip, REST, seed=7)
        T, c, _ = M.retarget(self.clip, REST, seed=8)
        self.assertEqual(a[5]["rot"]["index_02_l"], b[5]["rot"]["index_02_l"])
        self.assertNotEqual(a[5]["rot"]["index_02_l"], c[5]["rot"]["index_02_l"])
        # the hands curl differently: the same finger's bend from its parent differs between the sides
        bend = lambda W, s: M.qangle(M.qmul(M.qconj(W["middle_01_" + s]), W["middle_02_" + s]))  # noqa: E731
        self.assertGreater(abs(bend(a[5]["rot"], "l") - bend(a[5]["rot"], "r")), 0.05)


class Acting(unittest.TestCase):
    def test_on_spot_takes_the_travel_out(self):
        c = M.clip_from_bvh(M.parse_bvh(BVH_TEXT), fps=30)
        o = M.on_spot(c)
        self.assertLess(M.vlen(M.vsub(o["hips"][-1][:2] + (0,), o["hips"][0][:2] + (0,))), 1e-9)
        self.assertGreater(M.vlen(M.vsub(c["hips"][-1][:2] + (0,), c["hips"][0][:2] + (0,))), 1.0)
        self.assertEqual([p[2] for p in o["hips"]], [p[2] for p in c["hips"]], "the bob stays")

    def test_head_turn_adds_to_the_clip_and_is_held(self):
        c = M.clip_from_bvh(M.parse_bvh(BVH_TEXT), fps=30)
        T, frames, _ = M.retarget(c, REST)
        fr = frames[10]
        fwd = lambda W: M.qrot(W["head"], M.qrot(M.qconj(T.R["head"]), (0, -1, 0)))  # noqa: E731
        before = fwd(fr["rot"])
        M.add_head(T, fr, 30, 0, 0)
        after = fwd(fr["rot"])
        # a yaw of 30 turns the face about 30 degrees to her left (+x), split between neck and head
        turn = math.degrees(math.atan2(after[0], -after[1]) - math.atan2(before[0], -before[1]))
        self.assertAlmostEqual(turn, 30, delta=4)
        fr2 = frames[11]
        b2 = fwd(fr2["rot"])
        notes = {}
        M.add_head(T, fr2, 0, 0, 89, notes)   # a roll far past the neck and head's range is held
        self.assertGreater(notes.get("head_held", 0), 0)
        a2 = fwd(fr2["rot"])
        self.assertLess(angle(a2, b2), 60)

    def test_head_quat_matches_performance_lib(self):
        import performance_lib as PL
        q = M.head_quat(20, 10, -5)
        m = PL.head_matrix(20, 10, -5)
        for v in ((1, 0, 0), (0, 1, 0), (0, 0, 1)):
            want = tuple(sum(m[i][k] * v[k] for k in range(3)) for i in range(3))
            self.assertTrue(close(M.qrot(q, v), want, 1e-9))


class StyledSources(unittest.TestCase):
    """Bandai Namco's and 100STYLE's skeletons (2 s of each, trimmed: fixtures/README.md has their licences)."""

    def clip(self, name, source):
        src = M.SOURCES[source]
        b = M.parse_bvh(open(os.path.join(here, "fixtures", name)).read())
        c = M.clip_from_bvh(b, mapping=src["map"], unit_m=src["unit_m"], fps=24, skip_first=False, rest=src["rest"])
        return M.facing_walk(c, 1.5)[0]

    def check_walk(self, c, hip_lo, hip_hi):
        n = c["frames"]
        hp = c["hips"]
        d = M.vsub(hp[-1], hp[0])
        self.assertGreater(-d[1], 5 * abs(d[0]) + 0.5, "walks toward -y")   # 1.5 s at a walk
        z = sum(p[2] for p in hp) / n
        self.assertTrue(hip_lo < z < hip_hi, z)
        for s in "lr":
            self.assertIn("1", c["contacts"]["heel_" + s])
        # the pelvis faces where she walks, the head stays upright, the thighs hang down
        mid = n // 2
        fwd = M.qrot(c["rot"]["pelvis"][mid], (0, -1, 0))
        self.assertGreater(fwd[1] * -1, 0.9)
        up = M.qrot(c["rot"]["head"][mid], (0, 0, 1))
        self.assertGreater(up[2], 0.9)
        for s in "lr":
            self.assertLess(M.qrot(c["rot"]["thigh_" + s][mid], (0, 0, -1))[2], -0.8)

    def test_bandai_mean_rest(self):
        self.check_walk(self.clip("bandai_walk_feminine_019_trim.bvh", "bandai"), 0.75, 0.95)

    def test_100style(self):
        self.check_walk(self.clip("100style_strutting_fw_trim.bvh", "100style"), 0.85, 1.05)

    def test_styled_library(self):
        ids = [e["id"] for e in M.STYLED]
        self.assertEqual(len(ids), len(set(ids)))
        for e in M.STYLED:
            self.assertIn(e["source"], M.SOURCES)
            self.assertTrue(e["file"].endswith(".bvh"))


def landmarks_from_bvh(b, rest_frames=None):
    """World landmarks as MediaPipe would give them for the CMU walk (hips-centred, x right, y down, z away)."""
    out = []
    for fr in b.frames[1:]:
        P, R = M.bvh_fk(b, fr)
        c = lambda n: M.vscale(M.to_canon(M._pt(b, P, R, n)), M.CMU_UNIT_M)  # noqa: E731
        hip = M.vscale(M.vadd(c("LeftUpLeg"), c("RightUpLeg")), 0.5)
        head_q = M.qmul(M.Q_BVH, R[b.index("Head")])
        hd = c("Head")
        pts = {"hip_l": c("LeftUpLeg"), "hip_r": c("RightUpLeg"), "knee_l": c("LeftLeg"), "knee_r": c("RightLeg"),
               "ankle_l": c("LeftFoot"), "ankle_r": c("RightFoot"), "heel_l": c("LeftFoot"), "heel_r": c("RightFoot"),
               "toe_l": c("LeftToeBase"), "toe_r": c("RightToeBase"), "shoulder_l": c("LeftArm"), "shoulder_r": c("RightArm"),
               "elbow_l": c("LeftForeArm"), "elbow_r": c("RightForeArm"), "wrist_l": c("LeftHand"), "wrist_r": c("RightHand"),
               "index_l": c("LeftHandIndex1"), "pinky_l": c("LeftHandIndex1"), "index_r": c("RightHandIndex1"), "pinky_r": c("RightHandIndex1"),
               "ear_l": M.vadd(hd, M.qrot(head_q, (0.07, 0, 0.05))), "ear_r": M.vadd(hd, M.qrot(head_q, (-0.07, 0, 0.05))),
               "nose": M.vadd(hd, M.qrot(head_q, (0, -0.1, 0.05)))}
        lm = [[0.0, 0.0, 0.0] for _ in range(33)]
        for name, i in M.MP.items():
            v = M.vsub(pts[name], hip)
            lm[i] = [v[0], -v[2], v[1]]
        out.append(lm)
    return out


class Landmarks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.b = M.parse_bvh(BVH_TEXT)
        cls.lm = landmarks_from_bvh(cls.b)
        cls.clip = M.clip_from_landmarks(cls.lm, 30, fps=30, smooth=0)

    def test_limb_directions_match_the_capture(self):
        b, c = self.b, self.clip
        for f in (5, 40):
            P, R = M.bvh_fk(b, b.frames[1 + f])
            for bone in ("thigh_l", "calf_r", "upperarm_l", "lowerarm_r"):
                rj, fr, to = M.CMU_MAP[bone]
                src = M.to_canon(M.vsub(M._pt(b, P, R, to), M._pt(b, P, R, fr)))
                self.assertLess(angle(M.qrot(tuple(c["rot"][bone][f]), M.CANON_DIR[bone]), src), 0.5, (f, bone))

    def test_hips_walk_from_the_feet(self):
        """The hips' path walked from the standing foot comes out near the capture's own (it walks about 2.6 m)."""
        full = M.clip_from_bvh(self.b, fps=30)
        got = M.vsub(self.clip["hips"][-1], self.clip["hips"][0])
        want = M.vsub(full["hips"][-1], full["hips"][0])
        self.assertLess(M.vlen(M.vsub(got[:2] + (0,), want[:2] + (0,))) / M.vlen(want[:2] + (0,)), 0.15, (got, want))

    def test_it_retargets_with_feet_down(self):
        M.check_clip(json.loads(json.dumps(M.pack(self.clip))))
        T, frames, notes = M.retarget(self.clip, REST)
        T, raw, _ = M.retarget(self.clip, REST, feet=False)
        self.assertLess(M.foot_slide(T, frames, self.clip), min(6.0, M.foot_slide(T, raw, self.clip)))

    def test_gaps_are_filled_and_empty_refused(self):
        lm = list(self.lm[:20])
        lm[5] = None
        self.assertEqual(M.clip_from_landmarks(lm, 30, fps=30)["frames"], 20)
        with self.assertRaisesRegex(M.BadInput, "no person"):
            M.clip_from_landmarks([None] * 10, 30)
        with self.assertRaisesRegex(M.BadInput, "only"):
            M.clip_from_landmarks(lm[:3] + [None] * 10, 30)


class Library(unittest.TestCase):
    INDEX = """Subject #137 (Stylized Motions)

137_04\tCat Walk
137_38\tSexy Lady Walk

Subject #142 (Stylized Walks)

142_18\tSexy
142_20\tSinging in the rain jump

Subject #35 (walk, run)

35_01\twalk
35_17\trun/jog
"""

    def test_parse_index(self):
        e = M.parse_cmu_index(self.INDEX)
        self.assertEqual([x["id"] for x in e], ["cmu-137_04", "cmu-137_38", "cmu-142_18", "cmu-142_20", "cmu-35_01", "cmu-35_17"])
        self.assertEqual(e[0]["about"], "Stylized Motions")

    def test_search_catwalk_finds_runway_walks_not_a_cat(self):
        e = M.parse_cmu_index(self.INDEX)
        ids = [x["id"] for x in M.search(e, "catwalk")]
        self.assertEqual(ids[:2], ["cmu-137_38", "cmu-142_18"])
        self.assertNotIn("cmu-137_04", ids[:2])
        self.assertEqual(M.search(e, "jog")[0]["id"], "cmu-35_17")
        self.assertEqual(M.search(e, ""), [])

    def test_cmu_path(self):
        self.assertEqual(M.cmu_path("cmu-137_38"), "data/137/137_38.bvh")
        self.assertEqual(M.cmu_path("cmu-08_07"), "data/008/08_07.bvh")
        self.assertEqual(M.cmu_path("cmu-35_01"), "data/035/35_01.bvh")
        with self.assertRaises(M.BadInput):
            M.cmu_path("../etc/passwd")


class PathPieces(unittest.TestCase):
    """What walk_path.py adds to a clip and to the retarget: foot_shift, the turn captures, knees kept apart."""

    @classmethod
    def setUpClass(cls):
        cls.clip = M.clip_from_bvh(M.parse_bvh(BVH_TEXT), fps=30)

    def test_foot_shift_is_checked(self):
        c = json.loads(json.dumps(M.pack(self.clip)))
        n = c["frames"]
        c["foot_shift"] = {"l": [[0.0, 0.0]] * n, "r": [[0.02, -0.01]] * n}
        M.check_clip(c, "clip")
        c["foot_shift"]["r"] = [[0.0, 0.0]] * (n - 1)
        with self.assertRaises(M.BadInput):
            M.check_clip(c, "clip")
        c["foot_shift"] = {"l": [[0.0, 0.0]] * n, "r": [[3.0, 0.0]] * n}
        with self.assertRaises(M.BadInput):
            M.check_clip(c, "clip")

    def test_foot_shift_moves_the_planted_foot(self):
        base = M.retarget(self.clip, REST, seed=1)
        c = dict(self.clip)
        n = c["frames"]
        c["foot_shift"] = {"l": [[0.05, 0.0]] * n, "r": [[0.0, 0.0]] * n}
        T, frames, _ = M.retarget(c, REST, seed=1)
        T0, f0, _ = base
        moved = [T.fk(frames[i]["rot"], frames[i]["pelvis"])["foot_l"][0] - T0.fk(f0[i]["rot"], f0[i]["pelvis"])["foot_l"][0]
                 for i in range(n) if c["contacts"]["heel_l"][i] == "1"]
        self.assertTrue(moved)
        scale = T.leg / c["leg_m"]
        self.assertAlmostEqual(sum(moved) / len(moved), 0.05 * scale, delta=0.015)

    def test_knees_are_kept_apart(self):
        T, frames, notes = M.retarget(self.clip, REST, seed=1, knee_gap=0.30)   # a gap wider than any walk keeps
        gaps = []
        for fr in frames:
            H = T.fk(fr["rot"], fr["pelvis"])
            gaps.append(M.vlen(M.vsub(H["calf_l"], H["calf_r"])))
        T0, f0, _ = M.retarget(self.clip, REST, seed=1)
        g0 = [M.vlen(M.vsub(T0.fk(fr["rot"], fr["pelvis"])["calf_l"], T0.fk(fr["rot"], fr["pelvis"])["calf_r"])) for fr in f0]
        self.assertGreater(min(gaps), min(g0) + 0.01)
        self.assertGreater(notes["knees_apart_cm"], 0)
        for i in (0, len(frames) // 2):     # the ankles stay where they were
            a = T.fk(frames[i]["rot"], frames[i]["pelvis"])["foot_l"]
            b = T0.fk(f0[i]["rot"], f0[i]["pelvis"])["foot_l"]
            self.assertLess(M.vlen(M.vsub(a, b)), 0.01)

    def test_turn_captures_take_a_straight_walks_rest(self):
        for e in M.TURNS:
            self.assertIn(e["id"], M.STYLED_BY_ID)
            self.assertTrue(e["rest_from"].endswith(".bvh"))
            self.assertEqual(e["source"], "bandai")


if __name__ == "__main__":
    unittest.main(verbosity=1)
