"""Inside Blender, once (deploy/scene-render.sh, after fetch_assets.py): the CC0 plant models made ready to scatter.

    Blender -b --factory-startup --python server/scene/prepare_plants.py -- ~/.mux/scene-assets

Each Poly Haven plant (glTF) is imported, every variant in it becomes its own object with its transform applied and
its origin at the middle of its base, tagged with its group (trees, shrubs, cover), height and radius, and all of them
are saved in plants.blend beside index.json. A render links that file (read-only, nothing copied) instead of importing
millions of polygons each time: the street's setup went from ~100 s to a few seconds (docs/scene-render.md).
"""
import bpy, json, os, sys
from mathutils import Matrix, Vector

ROOT = sys.argv[sys.argv.index("--") + 1] if "--" in sys.argv else os.path.expanduser("~/.mux/scene-assets")
INDEX = json.load(open(os.path.join(ROOT, "index.json")))
# trees 3.4-5 m; shrubs 1-2 m bushes; cover: low plants and grass tufts (15-40 cm), dense near the cameras;
# flowers: dandelions and celandine among the cover
GROUPS = {"trees": ["island_tree_01", "island_tree_02", "tree_small_02"], "shrubs": ["shrub_02"],
          "cover": ["grass_medium_01", "shrub_01", "shrub_03", "shrub_04"],
          # wildflowers, only where a request asks for them (dress.vegetation.flowers)
          "flowers": ["dandelion_01", "celandine_01"]}

bpy.ops.wm.read_homefile(use_empty=True)
sc = bpy.context.scene
made = {}
for group, ids in GROUPS.items():
    coll = bpy.data.collections.new(f"plants {group}")
    sc.collection.children.link(coll)
    for aid in ids:
        a = INDEX.get(aid)
        if not a or not os.path.isfile(a.get("gltf", "")):
            print(f"MUX skip {aid}: not fetched")
            continue
        before = set(bpy.data.objects)
        bpy.ops.import_scene.gltf(filepath=a["gltf"])
        new = [o for o in bpy.data.objects if o not in before]
        for o in new:
            if o.type != "MESH":
                continue
            mw = o.matrix_world.copy()
            o.parent = None
            o.data.transform(mw)
            o.matrix_world = Matrix.Identity(4)
            lo = Vector((min(c[0] for c in o.bound_box), min(c[1] for c in o.bound_box), min(c[2] for c in o.bound_box)))
            hi = Vector((max(c[0] for c in o.bound_box), max(c[1] for c in o.bound_box), max(c[2] for c in o.bound_box)))
            if hi.z - lo.z < 0.05:
                continue
            o.data.transform(Matrix.Translation(-Vector(((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, lo.z))))
            o.data.update()
            for c in o.users_collection:
                c.objects.unlink(o)
            coll.objects.link(o)
            o["mux_group"] = group
            o["mux_asset"] = aid
            o["mux_height"] = hi.z - lo.z
            o["mux_radius"] = max(hi.x - lo.x, hi.y - lo.y) / 2
            o.data.use_fake_user = True
            made.setdefault(group, []).append(o.name)
        for o in new:
            if o.type != "MESH" or not o.users_collection or o.users_collection[0].name not in {f"plants {g}" for g in GROUPS}:
                bpy.data.objects.remove(o, do_unlink=True)
out = os.path.join(ROOT, "plants.blend")
# written beside it and swapped in whole: a render reading plants.blend meanwhile never sees half a file
tmp = os.path.join(ROOT, "plants.next.blend")
bpy.ops.wm.save_as_mainfile(filepath=tmp, compress=False, copy=True)
os.replace(tmp, out)
print("MUX plants " + json.dumps({g: len(v) for g, v in made.items()}) + f" → {out}")
