"""Tests for walk_path.py: the aisle from Thread's pavilion, and the back-and-forth clip from stand-in captures.

The clips here are synthetic (a straight walk and a quarter turn made by motion_lib's own pieces), so the tests run
without the Bandai files; the Mac's takes use the captures (deploy/motion.sh --real).
"""
import json
import math
import os
import sys
import unittest

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import motion_lib as M  # noqa: E402
import walk_path as WP  # noqa: E402

PAV = json.load(open(os.path.join(here, "fixtures", "pavilion.json")))


def gait(n=240, fps=24, speed=1.1, turn_deg=0.0, turn_at=None, turn_len=36):
    """A synthetic walk: hips forward (toward -y), feet stepping in turn (heel down 60% of each stride), the pelvis
    facing along; optionally turning `turn_deg` over `turn_len` frames from `turn_at`, the path bending with it."""
    stride = 2 * 0.55
    period = stride / speed * fps
    hips, rot, feet = [], {"pelvis": [], "thigh_l": [], "thigh_r": []}, {k: [] for k in ("heel_l", "toe_l", "heel_r", "toe_r")}
    x = y = 0.0
    yaw = 0.0
    for i in range(n):
        if turn_at is not None and turn_at <= i < turn_at + turn_len:
            yaw += turn_deg / turn_len
        d = M.qrot(M.qaxis(M.UP, yaw), (0, -1, 0))
        if i:
            x += d[0] * speed / fps; y += d[1] * speed / fps
        hips.append([x, y, 0.85])
        q = list(M.qaxis(M.UP, yaw))
        for k in rot:
            rot[k].append(q)
        left = (-d[1], d[0])
        for side, ph in (("l", 0.0), ("r", 0.5)):
            u = (i / period + ph) % 1.0
            # planted: the foot stays where it landed; swinging: it moves at twice the speed
            k = math.floor(i / period + ph)
            land = (k - ph) * period
            if u < 0.6:
                t = land
            else:
                t = land + (u - 0.6) / 0.4 * period
            j = int(max(0, min(n - 1, t)))
            base = hips[j] if j < len(hips) else hips[-1]
            off = 0.09 if side == "l" else -0.09
            hx, hy = base[0] + left[0] * off, base[1] + left[1] * off
            lift = 0.0 if u < 0.6 else 0.06 * math.sin(math.pi * (u - 0.6) / 0.4)
            feet[f"heel_{side}"].append([hx, hy, 0.08 + lift])
            feet[f"toe_{side}"].append([hx + d[0] * 0.15, hy + d[1] * 0.15, lift])
    c = {"format": M.FORMAT, "fps": fps, "frames": n, "leg_m": 0.8, "hips": hips, "rot": rot, "feet": feet, "id": "synthetic"}
    c["contacts"] = M.contacts(c)
    return c


class Plan(unittest.TestCase):
    def setUp(self):
        self.p = WP.plan(PAV)

    def test_the_room_is_the_pavilions(self):
        r = self.p["room"]
        self.assertEqual((r["length"], r["width"], r["height"]), (12, 3.2, 2.7))
        self.assertAlmostEqual(r["inner_x"][1], 5.85)
        self.assertAlmostEqual(r["living_x"][0], -3.56, places=2)       # the bathroom partition
        self.assertAlmostEqual(r["bathroom_x"][0], -5.85, places=2)

    def test_both_waypoints_keep_their_clearance_and_the_run_is_long(self):
        for e in self.p["ends_clear"]:
            self.assertGreaterEqual(e["clear"], 0.6 - 1e-6)
        for x, z in self.p["waypoints"]:
            self.assertGreaterEqual(WP.clearance(self.p["room"], x, z)[0], 0.6 - 1e-6)
            self.assertTrue(self.p["room"]["living_x"][0] < x < self.p["room"]["living_x"][1])
        self.assertGreater(self.p["metres"], 6.0)
        self.assertGreaterEqual(self.p["clear_min"], self.p["min_line"])
        self.assertLessEqual(self.p["to_x"], self.p["room"]["living_x"][1] - 1.0)   # 1 m short of the glass, at least

    def test_a_tighter_room_moves_the_ends(self):
        p = WP.plan(PAV, clear=0.8, min_run=2.0)
        for x, z in p["waypoints"]:
            self.assertGreaterEqual(WP.clearance(p["room"], x, z)[0], 0.8 - 1e-6)


class Turn(unittest.TestCase):
    def test_a_quarter_turn_becomes_a_half_turn_back_on_her_line(self):
        q = gait(n=150, turn_deg=-90.0, turn_at=50, turn_len=36)
        T, n = WP.turn180(q, lateral=0.08)
        self.assertAlmostEqual(abs(n["turned_deg"]), 180.0)
        yaw = WP._unwrap([WP._yaw(r) for r in T["rot"]["pelvis"]])
        self.assertAlmostEqual(abs(yaw[-1] - yaw[0]), 180.0, delta=12.0)
        self.assertAlmostEqual(T["hips"][-1][0] - T["hips"][0][0], 0.08, delta=0.01)   # back beside the way in
        self.assertLess(n["depth_m"], 2.0)


class Follow(unittest.TestCase):
    def test_back_and_forth_inside_the_room(self):
        p = WP.plan(PAV)
        walk = gait(n=200)
        q = gait(n=150, turn_deg=-90.0, turn_at=50, turn_len=36)
        c, notes = WP.follow(walk, q, p, 16.0, scale=1.0)
        M.check_clip(c, "path clip")
        self.assertEqual(c["frames"], 16 * 24)
        r = p["room"]
        for hx, hy, _ in c["hips"]:
            x, z = WP.to_house(hx, hy)
            self.assertTrue(r["living_x"][0] + 0.25 < x < r["living_x"][1] - 0.25, x)
            self.assertTrue(r["z"][0] + 0.25 < z < r["z"][1] - 0.25, z)
        xs = [WP.to_house(h[0], h[1])[0] for h in c["hips"]]
        self.assertAlmostEqual(max(xs), p["to_x"], delta=0.25)      # reaches the far waypoint
        self.assertGreaterEqual(len(notes["legs"]), 2)               # and comes back

    def test_crossing_is_held_to_the_midline(self):
        walk = gait(n=120)
        # a crossing walk: each heel lands 6 cm past the midline
        for side, sg in (("l", -1), ("r", 1)):
            walk["feet"][f"heel_{side}"] = [[p[0] + sg * 0.15, p[1], p[2]] for p in walk["feet"][f"heel_{side}"]]
        worst = WP.cross_limit(walk)
        self.assertAlmostEqual(worst, 6.0, delta=0.6)
        for side, sg in (("l", 1), ("r", -1)):
            for i, ch in enumerate(walk["contacts"][f"heel_{side}"]):
                if ch == "1" and 12 < i < 108:
                    x = walk["feet"][f"heel_{side}"][i][0] + walk["foot_shift"][side][i][0]
                    self.assertGreaterEqual(x * sg, -1e-6)

    def test_ankles_kept_apart_without_moving_a_planted_foot(self):
        walk = gait(n=120)
        n = len(walk["hips"])
        # the right heel swings right through the left one's spot while the left stands
        walk["feet"]["heel_r"] = [list(p) for p in walk["feet"]["heel_l"]]
        walk["contacts"] = {"heel_l": "1" * n, "toe_l": "1" * n, "heel_r": "0" * n, "toe_r": "0" * n}
        worst = WP.ankles_apart(walk, gap=0.12)
        self.assertAlmostEqual(worst, 12.0, delta=0.1)
        for i in range(n):
            self.assertEqual(walk["foot_shift"]["l"][i], (0.0, 0.0))
            pl, pr = walk["feet"]["heel_l"][i], walk["feet"]["heel_r"][i]
            sr = walk["foot_shift"]["r"][i]
            self.assertGreaterEqual(math.hypot(pr[0] + sr[0] - pl[0], pr[1] + sr[1] - pl[1]), 0.12 - 1e-6)


if __name__ == "__main__":
    unittest.main()
