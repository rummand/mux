"""Tests for locomotion.py (walk_path by motion matching) and the planting steps it asks of motion_lib.retarget.

A tiny database from the 2-second Bandai feminine fixture stands in for the real one (built on the Mac by
deploy/locomotion.sh); the turn-around test runs only where the real database is (MUX_LOCOMOTION_DB or
~/.mux/motion/locomotion/db-feminine.json). Run: python3 server/rig/test_locomotion.py
"""
import json
import math
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import locomotion as LM  # noqa: E402
import motion_lib as M  # noqa: E402

FIX = os.path.join(HERE, "fixtures")
REST = json.load(open(os.path.join(FIX, "performer_rest.json")))


def tiny_db():
    d = tempfile.mkdtemp(prefix="loco-")
    os.makedirs(os.path.join(d, "bandai-2"))
    src = os.path.join(FIX, "bandai_walk_feminine_019_trim.bvh")
    # the fixture stands in for the rest take and one walk take
    for name in ("dataset-2_walk_feminine_003.bvh",):
        shutil.copy(src, os.path.join(d, "bandai-2", name))
    db = LM.build_db(d, "feminine")
    shutil.rmtree(d)
    return db


class WalkPathStraight(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = tiny_db()
        cls.leg = M.Target(REST).leg
        cls.clip = LM.walk_path([(-1.5, -0.3), (1.5, -0.3)], seconds=None, loop=False, db=cls.db, leg_m=cls.leg)

    def test_walks_the_path_in_room_metres(self):
        c = self.clip
        self.assertAlmostEqual(c["leg_m"], self.leg, places=2)
        xs = [p[0] for p in c["hips"]]
        ys = [p[1] for p in c["hips"]]
        self.assertLess(xs[0], -1.2)
        self.assertGreater(xs[-1], 1.0)
        # a 2-second database can only show the plumbing: the real one stops within 0.1 m (WalkPathTurns)
        self.assertLess(max(xs), 1.5 + 0.4)
        self.assertLess(max(abs(y + 0.3) for y in ys), 0.2)  # on the line

    def test_clip_asks_retarget_to_plant(self):
        c = self.clip
        for k in ("plant_feet", "arm_hang_deg", "arm_min_deg", "thigh_gap", "hip_flesh"):
            self.assertIn(k, c)
        self.assertTrue(c["id"].startswith("walk-path-"))
        self.assertIn("Bandai Namco", c["source"]["credit"])
        self.assertIn("mocap.cs.cmu.edu", c["source"]["credit"])

    def test_stats(self):
        w = self.clip["walk"]
        self.assertGreater(w["walking_m_s"], 0.7)
        self.assertLess(w["walking_m_s"], 2.0)
        self.assertGreater(w["steps"], 2)

    def test_retarget_plants_feet_without_sliding_or_sinking(self):
        T, frames, notes = M.retarget(self.clip, REST)
        self.assertAlmostEqual(notes["scale"], 1.0, places=2)
        con = self.clip["contacts"]
        n = self.clip["frames"]
        anch = {"fps": self.clip["fps"], "contacts": {}}
        for s in "lr":
            anch["contacts"]["heel_" + s] = con["heel_" + s]
            anch["contacts"]["toe_" + s] = "".join("1" if con["toe_" + s][i] == "1" and con["heel_" + s][i] == "0"
                                                   else "0" for i in range(n))
        H = [T.fk(f["rot"], f["pelvis"]) for f in frames]
        pos = {"heel_l": [h["foot_l"] for h in H], "toe_l": [h["ball_l"] for h in H],
               "heel_r": [h["foot_r"] for h in H], "toe_r": [h["ball_r"] for h in H]}
        pl = LM.planted_speed(anch, pos)
        self.assertGreater(pl["planted_frames"], 0)
        self.assertLessEqual(pl["over_3cm_s"], max(1, pl["planted_frames"] // 50))
        # no sole point under the floor (the six-point stand-in sole) on any frame
        for f, h in zip(frames, H):
            for s in "lr":
                self.assertGreater(M._sole_low(T, f["rot"], s, h["foot_" + s]), -0.004)


class Pieces(unittest.TestCase):
    def test_planted_flags_use_each_points_own_height(self):
        n = 30
        # left heel stands at 0.08, right heel at 0.10 (a source whose right heel marker sits higher); both still
        feet = {"heel_l": [(0, 0, 0.08)] * n, "heel_r": [(0, 0, 0.10)] * n,
                "toe_l": [(0, 0.1, 0.0)] * n, "toe_r": [(0, 0.1, 0.02)] * n}
        f = LM.planted_flags({"fps": 30, "frames": n, "feet": feet, "leg_m": 0.85})
        self.assertEqual(f["heel_r"], "1" * n)
        self.assertEqual(f["heel_l"], "1" * n)

    def test_knee_forward(self):
        fwd = (0.0, -1.0, 0.0)
        p = M._knee_forward((0.0, 0.05, 0.0), fwd)       # a pole pointing backwards
        self.assertGreater(M.vdot(p, fwd), 0.0)           # now ahead

    def test_heel_up_reaches(self):
        t = M.Target(REST)
        W = {n: t.R[n] for n in t.R}
        hip = t.head["thigh_l"]
        R = t.L("thigh_l") + M.vlen(M.vsub(t.head["foot_l"], t.head["calf_l"]))
        far = (hip[0], hip[1] - 0.25, hip[2] - R)           # a quarter metre ahead: out of reach with the heel down
        a = M._heel_up_to_reach(t, W, "l", hip, far, R)
        self.assertLessEqual(M.vlen(M.vsub(a, hip)), R + 1e-3)
        self.assertGreater(a[2], far[2])                     # the ankle went up (heel up)

    def test_floor_last_lifts_a_sunk_foot(self):
        t = M.Target(REST)
        W = {n: t.R[n] for n in t.R}
        pelvis = tuple(t.head["pelvis"])
        fr = {"rot": dict(W), "pelvis": (pelvis[0], pelvis[1], pelvis[2] - 0.03)}   # 3 cm into the floor
        notes = {}
        M.floor_last(t, [fr], notes)
        H = t.fk(fr["rot"], fr["pelvis"])
        for s in "lr":
            self.assertGreater(M._sole_low(t, fr["rot"], s, H["foot_" + s]), -0.004)
        self.assertGreater(notes.get("floor_last", 0), 0)


DB = os.environ.get("MUX_LOCOMOTION_DB") or os.path.expanduser("~/.mux/motion/locomotion/db-feminine.json")


@unittest.skipUnless(os.path.exists(DB), "the real database is built on the Mac (deploy/locomotion.sh --build)")
class WalkPathTurns(unittest.TestCase):
    def test_back_and_forth_twice_inside_the_pavilion(self):
        leg = M.Target(REST).leg
        c = LM.walk_path([(-3.2, -0.3), (5.0, -0.3)], seconds=34, db_path=DB, leg_m=leg)
        w = c["walk"]
        self.assertEqual(len(w["turns"]), 4)
        for t in w["turns"]:
            self.assertGreater(t["degrees"], 150)
            self.assertLess(t["seconds"], 3.0)
        self.assertGreaterEqual(w["x_range"][0], -3.8 + 0.6 - 0.02)   # the partition at -3.8, 0.6 m clear
        self.assertLessEqual(w["x_range"][1], 6.0 - 0.6)
        self.assertLessEqual(w["off_path_max_m"], 0.05)

    def test_stays_on_the_pavilion_aisle(self):
        # the real pavilion's aisle by the long glass (house x -2.96 -> 3.59): the hips within 5 cm of the line, and a
        # table edge 0.25 m off the line still 0.2 m clear by the shared clearance check
        import importlib.util
        spec = importlib.util.spec_from_file_location("scene_checks", os.path.join(HERE, "..", "scene", "scene_checks.py"))
        SC = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(SC)
        leg = M.Target(REST).leg
        y = 0.9
        c = LM.walk_path([(-2.96, y), (3.59, y)], seconds=20, db_path=DB, leg_m=leg)
        self.assertLessEqual(c["walk"]["off_path_max_m"], 0.05)
        hips = [p[:2] for p in c["hips"]]
        self.assertLessEqual(max(abs(p[1] - y) for p in hips), 0.05)
        table = [((-1.0, y - 0.25), (1.0, y - 0.25))]
        self.assertEqual(SC.check_path(hips, {"x": [-6, 6], "y": [-1.6, 1.6]}, walls=table, clearance=0.2), [])
        # and planted feet still don't slide after the retarget
        T, frames, notes = M.retarget(c, REST)
        H = [T.fk(f["rot"], f["pelvis"]) for f in frames]
        con = c["contacts"]
        n = c["frames"]
        anch = {"fps": c["fps"], "contacts": {}}
        for s in "lr":
            anch["contacts"]["heel_" + s] = con["heel_" + s]
            anch["contacts"]["toe_" + s] = "".join("1" if con["toe_" + s][i] == "1" and con["heel_" + s][i] == "0"
                                                   else "0" for i in range(n))
        pos = {"heel_l": [h["foot_l"] for h in H], "toe_l": [h["ball_l"] for h in H],
               "heel_r": [h["foot_r"] for h in H], "toe_r": [h["ball_r"] for h in H]}
        pl = LM.planted_speed(anch, pos)
        self.assertLessEqual(pl["over_3cm_s"], max(1, pl["planted_frames"] // 50))


if __name__ == "__main__":
    unittest.main()
