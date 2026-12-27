"""Checks for the real pavilion and its AI pass that need no Blender: Thread's exported set, the plate check and the comp.
python3 -m unittest server/rig/test_pavilion.py (numpy and Pillow for the image checks)."""
import json, os, sys, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    import numpy as np
    from PIL import Image, ImageDraw
    import plate_check as PC, ai_pass as AP
except ImportError:  # pragma: no cover
    np = None


class Set(unittest.TestCase):
    def setUp(self):
        self.d = json.load(open(os.path.join(HERE, "fixtures", "pavilion.json")))

    def test_the_bible_house(self):
        p = self.d["params"]
        self.assertEqual((p["length"], p["width"], p["wallHeight"], p["floor"]), (12, 3.2, 2.7, 0.3))
        self.assertEqual(p["walls"][2]["openings"][0]["panes"], 2)     # the hero's two panes down the long glass
        names = [x["name"] for x in self.d["parts"]]
        for n in ("House", "sofaseat", "sofaback", "tabletop", "rug", "shelf-low", "curtain1"):
            self.assertIn(n, names)

    def test_every_surface_has_the_bibles_material(self):
        house = next(x for x in self.d["parts"] if x["name"] == "House")
        slots = {g["slot"].split("~")[0]: g["mat"] for g in house["groups"]}
        self.assertEqual(slots["lining"]["base"], "#d2b48a")            # light oak inside, no corten
        self.assertEqual(slots["cladding"]["base"], "#6b2c12")
        for part in self.d["parts"]:
            if part["name"] == "House": continue
            for g in part["groups"]:
                self.assertIsNotNone(g["mat"], part["name"] + " " + g["slot"])

    def test_the_seat_she_sits_on(self):
        import importlib.util
        if importlib.util.find_spec("bpy") is None:
            src = open(os.path.join(HERE, "pavilion_scene.py")).read()
            self.assertIn("SEAT_TOP = 0.42", src)
        seat = next(x for x in self.d["parts"] if x["name"] == "sofaseat")
        ys = seat["pos"][1::3]
        self.assertAlmostEqual(max(ys) - min(ys), 0.42, places=3)
        self.assertAlmostEqual(min(ys), 0.30, places=3)


@unittest.skipIf(np is None, "numpy and Pillow")
class Plate(unittest.TestCase):
    def room(self, dx=0, dy=0, s=1.0):
        im = Image.new("RGB", (336, 192), (200, 170, 130)); d = ImageDraw.Draw(im)
        cx, cy = 168 + dx, 96 + dy
        for (x0, y0, x1, y1), c in (((-60, -40, 40, 50), (60, 45, 30)), ((70, -70, 90, 80), (20, 20, 22)), ((-150, 30, -90, 70), (230, 225, 215))):
            d.rectangle([cx + x0 * s, cy + y0 * s, cx + x1 * s, cy + y1 * s], fill=c)
        return im

    def test_recall_is_high_on_the_same_picture_and_low_when_moved(self):
        a = self.room()
        self.assertGreater(PC.check(a, a, 2)[0], 0.95)
        self.assertLess(PC.check(a, self.room(14, 9), 2)[0], 0.5)

    def test_the_fit_finds_the_shift_back(self):
        fit = PC.fit_affine(self.room(), self.room(-12, 8))
        self.assertGreater(fit["recall_after"], fit["recall_before"] + 0.2)
        self.assertLessEqual(abs(fit["tx"] - 12), 4); self.assertLessEqual(abs(fit["ty"] + 8), 4)   # a quarter-size search on a small picture

    def test_the_comp_keeps_the_plate_but_her(self):
        plate = Image.new("RGB", (64, 32), (200, 100, 50)); frame = Image.new("RGB", (64, 32), (0, 0, 255))
        mask = Image.new("RGBA", (64, 32), (0, 0, 0, 0)); ImageDraw.Draw(mask).rectangle([20, 5, 30, 25], fill=(255, 255, 255, 255))
        shadow = Image.new("RGBA", (64, 32), (0, 0, 0, 0)); ImageDraw.Draw(shadow).rectangle([40, 20, 50, 30], fill=(0, 0, 0, 255))
        out = np.asarray(AP.layer(plate, frame, mask, shadow))
        self.assertEqual(tuple(out[15, 25]), (0, 0, 255))          # her
        self.assertEqual(tuple(out[5, 55]), (200, 100, 50))        # the plate, untouched
        self.assertLess(out[25, 45].sum(), 120)                    # the plate under her shadow, darker

    def test_the_label_goes_back_on(self):
        im = AP.burn_label(Image.new("RGB", (640, 360), (240, 240, 240)))
        corner = np.asarray(im)[300:350, 480:630]
        self.assertGreater((corner.sum(2) < 100).mean(), 0.1)


if __name__ == "__main__":
    unittest.main()
