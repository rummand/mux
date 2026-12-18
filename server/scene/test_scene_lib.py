"""The scene server's pure parts, without Blender: the request, Sets' cameras and sun in Blender's terms, the 16-bit
depth PNG, and the material library's choices.

Run: python3 server/scene/test_scene_lib.py
What it cannot prove: that Blender draws what these say (render_scene.py on the Mac: try_scene.py and
docs/scene-render.md's measured renders; the depth's exactness is checked there with a plane at a known distance).
"""
import base64, math, os, struct, sys, unittest

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import materials as M  # noqa: E402
import scene_lib as L  # noqa: E402


def glb(extra=b""):
    body = b'{"asset":{"version":"2.0"}}  ' + extra
    while len(body) % 4:
        body += b" "
    chunk = struct.pack("<II", len(body), 0x4E4F534A) + body
    return b"glTF" + struct.pack("<II", 2, 12 + len(chunk)) + chunk


GLB = base64.b64encode(glb()).decode()
CAM = {"id": "a", "pos": [1, 1.6, 5], "quat": [0, 0, 0, 1], "focalMm": 35, "sensorMm": [36, 24]}


def close(a, b, eps=1e-9):
    return all(abs(x - y) < eps for x, y in zip(a, b))


class Request(unittest.TestCase):
    def test_minimal_request_and_defaults(self):
        r = L.validate({"glb_b64": GLB, "cameras": [CAM]})
        self.assertEqual(r["size"], [1600, 900])
        self.assertEqual(r["quality"], "draft")
        self.assertEqual(r["samples"], 32)
        self.assertEqual(r["passes"], ["colour", "depth"])
        self.assertEqual(r["sky"]["preset"], "noon")
        self.assertEqual((r["sky"]["azimuth"], r["sky"]["elevation"]), (180.0, 60.0))
        self.assertEqual(r["dress"], {"ground": "earth", "vegetation": 0.0, "look": ""})

    def test_the_contract_in_full(self):
        r = L.validate({"glb_b64": "data:model/gltf-binary;base64," + GLB, "cameras": [CAM, {**CAM, "id": "b"}], "size": "800x450",
                        "sky": {"preset": "dusk", "time": "19:00", "sunAzimuth": 370, "sunElevation": 3},
                        "dress": {"ground": "grass", "vegetation": 0.4, "look": " wet streets "}, "quality": "final", "passes": ["depth"]})
        self.assertEqual(r["samples"], 256)
        self.assertEqual(r["passes"], ["depth"])
        self.assertEqual(r["sky"]["azimuth"], 10.0)
        self.assertEqual(r["sky"]["elevation"], 3.0)
        self.assertEqual(r["dress"]["look"], "wet streets")
        self.assertEqual([c["id"] for c in r["cameras"]], ["a", "b"])

    def test_bad_requests_say_what_is_wrong(self):
        bad = [
            ({}, "glb_b64"), ({"glb_b64": "aGVsbG8=", "cameras": [CAM]}, "GLB"),
            ({"glb_b64": base64.b64encode(glb()[:-4]).decode(), "cameras": [CAM]}, "cut short"),
            ({"glb_b64": GLB}, "cameras"), ({"glb_b64": GLB, "cameras": []}, "cameras"),
            ({"glb_b64": GLB, "cameras": [CAM, CAM]}, "twice"),
            ({"glb_b64": GLB, "cameras": [{**CAM, "id": "a b"}]}, "id"),
            ({"glb_b64": GLB, "cameras": [{**CAM, "quat": [0, 0, 0, 0]}]}, "zero"),
            ({"glb_b64": GLB, "cameras": [{**CAM, "pos": [0, 0]}]}, "pos"),
            ({"glb_b64": GLB, "cameras": [{**CAM, "focalMm": 0}]}, "focalMm"),
            ({"glb_b64": GLB, "cameras": [{**CAM, "focalMm": float("nan")}]}, "focalMm"),
            ({"glb_b64": GLB, "cameras": [{**CAM, "sensorMm": [36, 200]}]}, "sensorMm"),
            ({"glb_b64": GLB, "cameras": [CAM], "size": "1600*900"}, "size"),
            ({"glb_b64": GLB, "cameras": [CAM], "size": "8000x8000"}, "size"),
            ({"glb_b64": GLB, "cameras": [CAM], "sky": {"preset": "sunset"}}, "sky.preset"),
            ({"glb_b64": GLB, "cameras": [CAM], "sky": {"preset": "noon", "time": "25:00"}}, "sky.time"),
            ({"glb_b64": GLB, "cameras": [CAM], "dress": {"ground": "lava"}}, "dress.ground"),
            ({"glb_b64": GLB, "cameras": [CAM], "dress": {"vegetation": 2}}, "vegetation"),
            ({"glb_b64": GLB, "cameras": [CAM], "quality": "best"}, "quality"),
            ({"glb_b64": GLB, "cameras": [CAM], "passes": ["normals"]}, "passes"),
            ({"glb_b64": GLB, "cameras": [{**CAM, "id": f"c{i}"} for i in range(17)]}, "16"),
        ]
        for body, word in bad:
            with self.assertRaises(L.BadInput, msg=str(body)[:80]) as e:
                L.validate(body)
            self.assertIn(word, str(e.exception))


class Exposure(unittest.TestCase):
    def test_a_fixed_exposure_for_every_camera(self):
        b = {"glb_b64": GLB, "cameras": [CAM]}
        self.assertNotIn("exposure", L.job_spec(L.validate(b), "/o", "/a"))
        self.assertEqual(L.job_spec(L.validate({**b, "exposure": -3.4}), "/o", "/a")["exposure"], -3.4)
        with self.assertRaises(L.BadInput):
            L.validate({**b, "exposure": 40})


class Plants(unittest.TestCase):
    """dress.vegetation as an object: a seeded scatter that a film's batches all share (docs/scene-render.md)."""
    PATH = [{"pos": [x, 0.6, -10.0], "quat": [0, 0, 0, 1], "focalMm": 28, "sensorMm": [36, 24]} for x in range(-8, 9, 2)]

    def ask(self, cams, vegetation, **dress):
        return L.validate({"glb_b64": GLB, "cameras": cams, "size": "1280x720",
                           "dress": {"ground": "grass", "vegetation": vegetation, **dress}})

    def test_a_number_is_read_as_before(self):
        r = self.ask([CAM], 0.4)
        self.assertEqual(r["dress"], {"ground": "grass", "vegetation": 0.4, "look": ""})
        spec = L.job_spec(r, "/o", "/a")["plants"]
        self.assertFalse(spec["fixed"])
        self.assertEqual(spec["seed"], 0)  # the job's seed, as before
        self.assertEqual([c["location"] for c in spec["clear"]], [c["location"] for c in L.job_spec(r, "/o", "/a")["cameras"]])

    def test_a_seed_makes_the_scatter_the_same_for_every_batch(self):
        cams = [{**c, "id": f"f{i}"} for i, c in enumerate(self.PATH)]
        veg = {"amount": 0.7, "seed": 11, "keepClear": self.PATH, "flowers": 0.5}
        a, b = self.ask(cams[:4], veg), self.ask(cams[4:], veg)
        self.assertEqual(a["dress"]["vegetation"], 0.7)
        sa, sb = L.job_spec(a, "/o", "/a")["plants"], L.job_spec(b, "/o", "/a")["plants"]
        self.assertEqual(sa, sb)
        self.assertTrue(sa["fixed"])
        self.assertEqual((sa["seed"], sa["flowers"], len(sa["clear"])), (11, 0.5, len(self.PATH)))
        # a different Cycles seed does not move a plant either
        c = L.validate({**{"glb_b64": GLB, "cameras": cams[:2], "size": "1280x720", "seed": 5},
                        "dress": {"ground": "grass", "vegetation": veg}})
        self.assertEqual(L.job_spec(c, "/o", "/a")["plants"], sa)
        # keepClear in Blender's terms, as the cameras are
        self.assertTrue(close(sa["clear"][0]["location"], L.sets_to_blender_point(self.PATH[0]["pos"])))
        self.assertTrue(close(sa["clear"][0]["rotation_wxyz"], L.sets_to_blender_quat([0, 0, 0, 1])))

    def test_points_to_keep_clear_and_defaults(self):
        r = self.ask([CAM], {"seed": 3, "keepClear": [[1, 2, 3], {"pos": [4, 5, 6]}]})
        self.assertEqual(r["dress"]["vegetation"], 0.5)
        spec = L.job_spec(r, "/o", "/a")["plants"]
        self.assertEqual(spec["clear"], [{"location": [1.0, -3.0, 2.0]}, {"location": [4.0, -6.0, 5.0]}])
        self.assertEqual((spec["flowers"], spec["reach"]), (0.0, 16.0))
        self.assertEqual(L.job_spec(self.ask([CAM], {"seed": 3, "reach": 30}), "/o", "/a")["plants"]["reach"], 30.0)
        # no seed: the cameras and the points both keep clear, the job's seed scatters
        r = self.ask([CAM], {"amount": 0.2, "keepClear": [[1, 2, 3]]})
        spec = L.job_spec(r, "/o", "/a")["plants"]
        self.assertFalse(spec["fixed"])
        self.assertEqual(len(spec["clear"]), 2)

    def test_interior_light(self):
        self.assertNotIn("interiorLight", self.ask([CAM], 0)["dress"])
        self.assertEqual(self.ask([CAM], 0, interiorLight=4)["dress"]["interiorLight"], 4.0)

    def test_bad_plants_say_what_is_wrong(self):
        bad = [({"amount": 2}, "amount"), ({"seed": -1}, "seed"), ({"seed": 1, "keepClear": "path"}, "keepClear"),
               ({"keepClear": [[0, 0]]}, "keepClear[0].pos"), ({"keepClear": [{"pos": [0, 0, 0], "quat": [0, 0, 0, 0]}]}, "zero"),
               ({"keepClear": [[0, 0, 0]] * (L.MAX_KEEP_CLEAR + 1)}, "at most"), ({"flowers": 1.5}, "flowers"),
               ({"keepClear": [{"pos": [0, 0, 0], "quat": [0, 0, 0, 1], "focalMm": 0}]}, "focalMm"), ({"reach": 100}, "reach")]
        for veg, word in bad:
            with self.assertRaises(L.BadInput, msg=str(veg)[:80]) as e:
                self.ask([CAM], veg)
            self.assertIn(word, str(e.exception))
        with self.assertRaises(L.BadInput) as e:
            self.ask([CAM], 0, interiorLight=11)
        self.assertIn("interiorLight", str(e.exception))


class Cameras(unittest.TestCase):
    def test_a_camera_with_no_turn_looks_north_level(self):
        q = L.sets_to_blender_quat([0, 0, 0, 1])
        # Blender's camera looks down its own −z with +y up; Sets' north (−z) is Blender's +y, Sets' up is Blender's +z
        self.assertTrue(close(L.rotate(q, [0, 0, -1]), [0, 1, 0]))
        self.assertTrue(close(L.rotate(q, [0, 1, 0]), [0, 0, 1]))
        self.assertEqual(L.sets_to_blender_point([1, 2, 3]), [1, -3, 2])

    def test_any_turn_maps_as_the_points_do(self):
        # A camera turned by q in Sets: its forward and up, mapped to Blender, are what the converted quat gives
        for q in ([0, 0.7071068, 0, 0.7071068], [0.2, -0.4, 0.1, 0.89], [0, 1, 0, 0], [0.5, 0.5, 0.5, 0.5]):
            n = math.sqrt(sum(c * c for c in q))
            q = [c / n for c in q]
            wxyz = [q[3], q[0], q[1], q[2]]
            for v in ([0, 0, -1], [0, 1, 0], [1, 0, 0]):
                want = L.sets_to_blender_point(L.rotate(wxyz, v))
                self.assertTrue(close(L.rotate(L.sets_to_blender_quat(q), v), want, 1e-6), (q, v))

    def test_frame_and_field_of_view_follow_thread(self):
        # Thread's frameMm: a 36 × 24 sensor at 16:9 keeps the full width; at 2.39:1 too; at 4:5 the full height
        self.assertTrue(close(L.frame_mm([36, 24], 1600, 900), [36, 20.25]))
        self.assertTrue(close(L.frame_mm([36, 24], 800, 1000), [19.2, 24]))
        c = L.blender_camera({**CAM, "focalMm": 36}, 1600, 900)
        self.assertEqual(c["sensor_fit"], "VERTICAL")
        self.assertAlmostEqual(c["sensor_height"], 20.25)
        self.assertAlmostEqual(c["fov_y_deg"], math.degrees(2 * math.atan(20.25 / 72)))


class Sun(unittest.TestCase):
    def test_thread_s_clock(self):
        self.assertEqual(L.sun_of(12), (180.0, 60.0))
        az, el = L.sun_of(18.75)                    # golden: low in the west-north-west
        self.assertAlmostEqual(el, 9.39, places=2)
        self.assertAlmostEqual(az, 288.0, places=2)
        self.assertLess(L.sun_of(23)[1], 0)         # night: below

    def test_direction_in_blender(self):
        spec = L.job_spec(L.validate({"glb_b64": GLB, "cameras": [CAM]}), "/tmp/x", "/tmp/a")
        # noon: the sun in the south (Sets +z, Blender −y), 60° up
        self.assertTrue(close(spec["sky"]["direction"], [0, -0.5, math.sqrt(3) / 2], 1e-9))
        self.assertEqual(spec["cameras"][0]["location"], [1, -5, 1.6])


class Depth(unittest.TestCase):
    def test_millimetres(self):
        self.assertEqual([L.depth_mm(z) for z in (0, -1, float("inf"), float("nan"), 0.0001, 1.2344, 5.0, 65.5, 100)],
                         [0, 0, 0, 0, 1, 1234, 5000, 65500, 65535])

    def test_png_round_trip(self):
        rows = [[0.0, 1.0, 2.5], [10.0, 0.0, 70.0]]
        data = L.depth_png_from_metres(3, 2, rows)
        w, h, px, text = L.read_png16(data)
        self.assertEqual((w, h), (3, 2))
        self.assertEqual(px, [[0, 1000, 2500], [10000, 0, 65535]])
        self.assertIn("millimetres", text["mux:depth"])


class KitPieces(unittest.TestCase):
    def test_a_kit_piece_is_dressed_by_its_parts_materials(self):
        part = {"kind": "prop", "name": "Armchair", "material": {"base": "#e6dccb", "words": "cream wool"},
                "slots": {"oiled oak": {"base": "#c9a97c", "words": "light oiled oak"}}}
        got = L.with_part({"kind": "kit", "name": "armchair", "words": "armchair"}, part)
        self.assertEqual(got["kind"], "kit")
        self.assertEqual(got["material"]["words"], "cream wool")
        self.assertEqual(M.slot_material(got, "oiled oak")["words"], "light oiled oak")
        self.assertEqual(L.with_part({"kind": "house", "name": "House"}, part), {"kind": "house", "name": "House"})
        self.assertEqual(L.with_part({"kind": "kit"}, None), {"kind": "kit"})


class ViewportGround(unittest.TestCase):
    def test_the_plate_goes_by_role_or_kind(self):
        # the contract's marker, the download export's string form, and Sets' render export before 2026-12-17
        self.assertTrue(L.is_viewport_ground({"role": "ground"}, "Ground", False))
        self.assertTrue(L.is_viewport_ground({"role": "ground", "kind": "ground", "name": "Ground", "words": "the ground"}, "Ground", False))
        self.assertTrue(L.is_viewport_ground({"kind": "ground", "name": "Ground", "words": "the ground"}, "Ground", False))
        self.assertTrue(L.is_viewport_ground({"kind": "ground"}, "Ground.001", True))  # a mesh under the marked node
        # no extras at all: by its name, at the top only
        self.assertTrue(L.is_viewport_ground({}, "Ground", False))
        self.assertTrue(L.is_viewport_ground(None, "Ground mesh.002", False))
        self.assertFalse(L.is_viewport_ground({}, "Ground", True))

    def test_real_terrain_and_other_things_stay(self):
        self.assertFalse(L.is_viewport_ground({"kind": "terrain", "name": "Ground", "words": "natural ground"}, "Ground", False))
        self.assertFalse(L.is_viewport_ground({"kind": "road", "name": "Street", "words": "an asphalt road"}, "Street mesh", True))
        self.assertFalse(L.is_viewport_ground({"role": "part", "kind": "terrain"}, "Ground", False))
        self.assertFalse(L.is_viewport_ground({"role": "layer", "kind": "ground"}, "Ground", False))  # a role that is not the plate
        self.assertFalse(L.is_viewport_ground({"kind": "standin"}, "Ground", False))
        self.assertFalse(L.is_viewport_ground({}, "Grounds keeper's hut", False))


class Materials(unittest.TestCase):
    def lib(self, *a, **k):
        return M.resolve(*a, **k)["_lib"]

    def test_slot_names_come_back_to_their_slot(self):
        for name, slot in (("door~0.2", "door"), ("door_0_2", "door"), ("cladding.001", "cladding"), ("Glazing", "glazing"), ("standin-3", "standin")):
            self.assertEqual(M.slot_of(name), slot)

    def test_a_slot_of_its_own_beats_the_part_wide_material(self):
        info = {"material": {"base": "#cfc3ad", "words": "oatmeal"},
                "slots": {"trim": {"base": "#6b2c12", "roughness": 0.82, "metal": 0.25, "words": "weathered corten steel fascia"},
                          "lining": {"base": "#d2b48a", "roughness": 0.5, "metal": 0, "words": "light oak boards"}}}
        self.assertEqual(M.slot_material(info, "trim.001")["words"], "weathered corten steel fascia")
        self.assertEqual(M.slot_material(info, "lining")["base"], "#d2b48a")
        self.assertEqual(M.slot_material(info, "glazing")["words"], "oatmeal")  # no slot of its own: the part's
        self.assertIsNone(M.slot_material({}, "trim"))
        lining = M.resolve("lining", kind="house", material=M.slot_material(info, "lining"))
        self.assertEqual(lining["_lib"], "oak")
        glass = M.resolve("glazing", kind="house", material=M.slot_material({"slots": info["slots"]}, "glazing"))
        self.assertTrue(glass["see_through"])  # the glass is left alone when only other slots are dressed

    def test_a_material_that_says_corten_stays_corten(self):
        fascia = M.resolve("trim", kind="house", material={"base": "#6b2c12", "roughness": 0.82, "metal": 0.25, "words": "weathered corten steel fascia"})
        self.assertEqual(fascia["shader"], "corten")
        painted = M.resolve("trim", kind="house", material={"base": "#6b2c12", "words": "rust red paint"})
        self.assertNotEqual(painted["shader"], "corten")

    def test_the_pavilion_materials(self):
        self.assertEqual(self.lib("word", words="", material={"words": "a round low table in honed travertine"}), "travertine")
        self.assertEqual(self.lib("box", material={"words": "a soft rounded sofa in cream wool boucle"}), "boucle")
        self.assertEqual(self.lib("box", material={"words": "sheer cream linen curtains"}), "linen")

    def test_every_thread_slot_has_a_material(self):
        slots = ["wall", "roof", "glass", "window", "base", "road", "asphalt", "pavement", "kerb", "marking", "quay", "terrain", "ground",
                 "grass", "water", "floor", "ceiling", "cladding", "lining", "trim", "frame", "glazing", "door", "soffit", "gutter",
                 "deck", "steps", "chassis", "wheel", "lamp", "rust", "patina", "standin", "sign", "box"]
        for s in slots:
            self.assertIn(s, M.SLOT, s)
            self.assertIn(M.SLOT[s], M.LIB)
        self.assertEqual(self.lib("glazing"), "glass")
        self.assertTrue(M.resolve("glazing")["see_through"])
        self.assertEqual(M.resolve("water")["shader"], "water")
        self.assertEqual(M.resolve("lamp")["shader"], "emission")
        self.assertEqual(M.resolve("standin~1")["shader"], "mannequin")

    def test_kinds_and_weathered_plate(self):
        self.assertEqual(self.lib("roof", kind="house"), "black steel")
        self.assertEqual(self.lib("roof", kind="building"), "membrane")
        self.assertEqual(self.lib("cladding", kind="house", corten_part=True), "corten")
        self.assertEqual(self.lib("door_0_2", kind="house", corten_part=True), "corten")
        self.assertEqual(self.lib("rust"), "corten light")
        self.assertEqual(self.lib("glass", kind="building"), "curtain wall")

    def test_words_steer_the_main_surfaces_and_named_slots(self):
        words = "red brick house with slate roof and white window frames, glass walls"
        wall = M.resolve("wall", kind="building", words=words)
        self.assertEqual(wall["_lib"], "brick")
        self.assertEqual(wall["color"], M.hex_rgb(M.COLOURS["red"]))
        self.assertEqual(self.lib("roof", kind="building", words=words), "slate")
        frame = M.resolve("frame", words=words)
        self.assertEqual(frame["color"], M.hex_rgb(M.COLOURS["white"]))
        self.assertEqual(self.lib("base", words=words), "concrete")          # not named: stays
        self.assertEqual(self.lib("glazing", words="red brick"), "glass")   # glazing is never re-dressed by part words
        self.assertEqual(self.lib("cladding", words="glass walls"), "timber boards")  # glass words never make a wall see-through
        self.assertEqual(self.lib("wall", words="white render"), "plaster")
        self.assertEqual(self.lib("wall", words="weathered corten"), "corten")
        self.assertEqual(self.lib("cladding", words="rust red painted boards"), "timber boards")

    def test_finishes_and_shades(self):
        self.assertAlmostEqual(M.resolve("wall", words="polished concrete")["roughness"], 0.08)
        self.assertGreater(M.resolve("wall", words="weathered concrete")["variation"], 0.3)
        light = M.resolve("wall", words="light grey plaster")["color"]
        dark = M.resolve("wall", words="dark grey plaster")["color"]
        self.assertGreater(light[0], M.hex_rgb(M.COLOURS["grey"])[0])
        self.assertLess(dark[0], M.hex_rgb(M.COLOURS["grey"])[0])

    def test_kit_words_and_extras_material(self):
        self.assertEqual(self.lib("oiled oak"), "oak")
        self.assertEqual(self.lib("galvanised steel"), "galvanised steel")
        self.assertEqual(self.lib("black rubber"), "rubber")
        self.assertEqual(self.lib("clear glass"), "glass")
        self.assertEqual(self.lib("frobnicated unobtainium"), "neutral")
        m = M.resolve("box", material={"base": "#336699", "roughness": 0.2, "metal": 1, "words": "brushed steel"})
        self.assertEqual(m["_lib"], "brushed steel")
        self.assertEqual(m["color"], M.hex_rgb("#336699"))
        self.assertEqual((m["roughness"], m["metallic"]), (0.2, 1.0))
        self.assertEqual(M.resolve("box", material={"base": [1, 0, 0]})["color"], [1.0, 0.0, 0.0])

    def test_equal_specs_share_a_key(self):
        self.assertEqual(M.spec_key(M.resolve("frame")), M.spec_key(M.resolve("frame.001")))
        self.assertNotEqual(M.spec_key(M.resolve("frame")), M.spec_key(M.resolve("frame", words="white frames")))


if __name__ == "__main__":
    unittest.main()
