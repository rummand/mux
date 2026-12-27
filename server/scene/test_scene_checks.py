"""The scene checks without Blender: python3 -I server/scene/test_scene_checks.py

What it cannot prove: that the read_* helpers read a Blender scene right (render_path.py runs them on every render and
prints what they read; docs/locomotion.md has the numbers from the Mac)."""
import math, os, sys, unittest

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import scene_checks as C  # noqa: E402

PAV = {"x": (-6.0, 6.0), "y": (-1.6, 1.6), "z": (0.0, 2.7)}
PARTITION = [((-3.8, -1.6), (-3.8, 1.6))]


class Room(unittest.TestCase):
    def test_the_pavilion_passes(self):
        self.assertEqual(C.check_room(PAV), [])

    def test_an_endless_corridor_fails(self):
        f = C.check_room({"x": (-10.0, 7.0), "y": (-1.8, 1.8), "z": (0.0, 2.7)})
        self.assertTrue(any("17.00 m along x" in s for s in f), f)
        self.assertTrue(any("along y" in s for s in f), f)

    def test_a_missing_wall_is_open(self):
        f = C.check_room({"x": (-6.0, None), "y": (-1.6, 1.6), "z": (0.0, 2.7)})
        self.assertTrue(any("endless" in s for s in f), f)


class Path(unittest.TestCase):
    def line(self, x0, x1, y=-0.3, n=50):
        return [[x0 + (x1 - x0) * i / (n - 1), y] for i in range(n)]

    def test_the_owner_s_path_passes(self):
        self.assertEqual(C.check_path(self.line(-3.2, 5.0), PAV, PARTITION), [])

    def test_too_close_to_the_partition(self):
        f = C.check_path(self.line(-3.4, 5.0), PAV, PARTITION)
        self.assertEqual(len(f), 1)
        self.assertIn("0.40 m from the wall", f[0])

    def test_through_an_end_wall(self):
        f = C.check_path(self.line(-3.2, 6.4), PAV, PARTITION)
        self.assertTrue(any("goes through the wall at x 6.00" in s for s in f), f)

    def test_too_close_to_the_glass(self):
        f = C.check_path(self.line(-3.2, 5.0, y=1.2), PAV, PARTITION)
        self.assertTrue(any("wall at y 1.60" in s for s in f), f)

    def test_require_raises_with_all(self):
        with self.assertRaises(C.SceneCheckFailed) as e:
            C.require(C.check_room({"x": (-10.0, 7.0), "y": (-1.6, 1.6), "z": (0, 2.7)}), C.check_path([], PAV))
        self.assertIn("2 check(s)", str(e.exception))
        C.require([], [])   # nothing failed: quiet


class Framing(unittest.TestCase):
    def test_two_thirds_passes(self):
        self.assertEqual(C.check_framing([(1, 0.83, 0.18), (50, 0.80, 0.14)]), [])

    def test_too_small_and_cut_off(self):
        f = C.check_framing([(1, 0.5, 0.2), (9, 1.0, 0.33)])
        self.assertTrue(any("frame 1: she is 30%" in s for s in f), f)
        self.assertTrue(any("frame 9: she leaves the frame" in s for s in f), f)


class Body(unittest.TestCase):
    def test_feet(self):
        soles = {"l": [0.0, 0.004, 0.06, -0.003], "r": [0.02, -0.03, 0.0, 0.0]}
        planted = {"l": "1101", "r": "1011"}
        f = C.check_feet(soles, planted)
        self.assertEqual(len(f), 2, f)
        self.assertTrue(any("r: through the floor by 3.0 cm" in s for s in f), f)
        self.assertTrue(any("r: planted but 2.0 cm above" in s for s in f), f)

    def test_intersections(self):
        self.assertEqual(C.check_intersections([(1, "body", "body", 0, 0.0, ""), (1, "body", "dress", 4, 0.004, "at 0, 0, 1")]), [])
        f = C.check_intersections([(5, "body", "dress", 12, 0.031, "at 1.00, -0.30, 0.80"), (6, "body", "body", 3, 0.012, "at 0, 0, 1")])
        self.assertEqual(f, ["frame 5: body cuts dress 3.1 cm deep (12 triangle pairs; deepest at 1.00, -0.30, 0.80)",
                             "frame 6: body cuts itself 1.2 cm deep (3 triangle pairs; deepest at 0, 0, 1)"])

    def test_creases_are_reported_not_failed(self):
        # read_intersections counts a fold of the skin within a few faces apart, as (frame, object, "crease", n, 0, "")
        self.assertEqual(C.check_intersections([(1, "Human", "crease", 40, 0.0, "")]), [])
        f = C.check_intersections([(2, "Human", "crease", 40, 0.0, ""),
                                   (2, "Human", "Human", 39, 0.018, "thigh_r against thigh_l, at 2.66, -0.35, 0.71")])
        self.assertEqual(len(f), 1)
        self.assertIn("thigh_r against thigh_l", f[0])

    def test_near_rings(self):
        # a strip of quads: faces within 2 steps of face 0 are 0, 1, 2
        ps = [(i, i + 1, i + 6, i + 5) for i in range(4)]
        self.assertEqual(C._near(ps, 2)(0), {0, 1, 2})


INNER = ((-5.85, 5.85), (-1.45, 1.45), (-0.02, 2.7))


class RealPavilion(unittest.TestCase):
    """The checks render_walk.py adds for Thread's real pavilion (a shell with furniture, read by rays and boxes)."""

    def test_its_inside_by_rays_is_11_7_by_2_9_by_2_7(self):
        self.assertEqual(C.check_room({"x": (-5.85, 5.85), "y": (-1.45, 1.45), "z": (0.0, 2.7)}, (11.7, 2.9, 2.7)), [])
        f = C.check_room({"x": (-5.85, None), "y": (-1.45, 1.45), "z": (0.0, 2.7)}, (11.7, 2.9, 2.7))
        self.assertEqual(len(f), 1)
        self.assertIn("endless", f[0])

    def test_furniture_and_the_meadow_pass_and_a_corridor_beyond_fails(self):
        boxes = [("pav_House", (-6.04, -1.79, -0.3), (6.04, 1.64, 3.9)), ("pav_sofaseat", (1.45, -1.32, 0), (3.75, -0.4, 0.42)),
                 ("pav_ground", (-120, -120, -0.3), (120, 120, -0.3)), ("dress", (2.0, -0.9, 0.1), (2.5, -0.6, 1.5))]
        self.assertEqual(C.check_inside(boxes, INNER), [])
        f = C.check_inside([("corridor", (-40, -1.5, 0), (40, -1.4, 2.7)), ("pav_ground", (-50, -50, 0), (50, 50, 2.5))], INNER)
        self.assertEqual(len(f), 2)
        self.assertIn("beyond the walls", f[0])

    def test_waypoints_keep_clear_of_walls_and_furniture(self):
        def clear(x, y):
            return min((y + 1.45, "glass wall"), (1.45 - y, "back wall"), (x + 3.56, "partition"), (5.85 - x, "glass end"),
                       (math.hypot(max(0.0, abs(x - 2.6) - 0.48), max(0.0, abs(y + 0.055) - 0.475)), "tabletop"))
        self.assertEqual(C.check_waypoints([(-2.96, -0.85), (3.59, -0.85)], clear), [])
        f = C.check_waypoints([(-3.3, -0.85), (2.6, -0.85)], clear)
        self.assertEqual(len(f), 2)
        self.assertIn("partition", f[0])
        self.assertIn("tabletop", f[1])

    def test_her_hips_past_the_table(self):
        def clear(x, y):
            return (math.hypot(max(0.0, abs(x - 2.6) - 0.48), max(0.0, abs(y + 0.055) - 0.475)), "tabletop")
        self.assertEqual(C.check_waypoints([(2.6, 0.85), (2.7, 0.84)], clear, 0.25, what="her hips"), [])
        f = C.check_waypoints([(2.6, 0.85), (2.7, 0.62), (2.8, 0.66)], clear, 0.25, what="her hips")
        self.assertEqual(len(f), 1)
        self.assertIn("0.20 m from the tabletop", f[0])
        self.assertIn("frame 2", f[0])

    def test_out_of_the_picture_sideways(self):
        self.assertEqual(C.check_sideways([(1, 0.55, 0.72)]), [])
        self.assertEqual(len(C.check_sideways([(1, -0.2, 0.3), (2, 0.8, 1.1)])), 2)


if __name__ == "__main__":
    unittest.main()
