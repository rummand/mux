"""Inside Blender: the scene server's two test sets, written as Thread writes a set (GLB, y up, metres, one node per
part with extras.thread = {kind, name, words}, materials named by slot).

    Blender -b --factory-startup --python server/scene/make_test_sets.py -- OUT_DIR [HOUSE_OBJ]

- house.glb: Thread's own house generator's pavilion (12 × 3.2 m, weathered plate, glass walls; 3,852 triangles), from
  the OBJ Thread exported (its materials are its slots). Only when HOUSE_OBJ is given.
- street.glb: a street made here in Thread's terms (no Thread export of one exists on this Mac yet): an asphalt road
  with markings, kerbs and pavements, two rows of buildings (wall, window, glass, base, roof) with words ("red brick",
  "white render", …), street lamps, stand-ins, a canal of water and a grass terrain beyond. About 200,000 triangles.
"""
import bpy, math, os, random, sys

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
OUT = argv[0]
HOUSE_OBJ = argv[1] if len(argv) > 1 else None
os.makedirs(OUT, exist_ok=True)


def reset():
    bpy.ops.wm.read_homefile(use_empty=True)


def slot_mat(name):
    return bpy.data.materials.get(name) or bpy.data.materials.new(name)


def part(name, kind, words="", material=None):
    e = bpy.data.objects.new(name, None)
    bpy.context.scene.collection.objects.link(e)
    info = {"kind": kind, "name": name, "words": words}
    if material:
        info["material"] = material
    e["thread"] = info
    return e


def export(path):
    bpy.ops.export_scene.gltf(filepath=path, export_format="GLB", export_extras=True, export_yup=True, export_apply=True,
                              export_cameras=False, export_lights=True, export_materials="EXPORT")
    tris = 0
    for o in bpy.context.scene.objects:
        if o.type == "MESH":
            o.data.calc_loop_triangles()
            tris += len(o.data.loop_triangles)
    print(f"MUX wrote {path}: {tris} triangles")


if HOUSE_OBJ:
    reset()
    bpy.ops.wm.obj_import(filepath=HOUSE_OBJ, forward_axis="NEGATIVE_Z", up_axis="Y")
    house = part("House", "house", "weathered steel plate pavilion with glass walls")
    for o in list(bpy.context.scene.objects):
        if o.type == "MESH":
            o.parent = house
    export(os.path.join(OUT, "house.glb"))

# ── the street (Blender's z up here; the export turns it to Thread's y up) ─────────────────────────────────────
reset()
rng = random.Random(7)
sc = bpy.context.scene


def mesh_obj(name, verts, faces, mats, mat_index=None, parent=None):
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    for m in mats:
        me.materials.append(slot_mat(m))
    if mat_index:
        for p, i in zip(me.polygons, mat_index):
            p.material_index = i
    o = bpy.data.objects.new(name, me)
    sc.collection.objects.link(o)
    o.parent = parent
    return o


def box(verts, faces, idx, m, x0, y0, z0, x1, y1, z1):
    b = len(verts)
    verts += [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    for f in ((0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)):
        faces.append(tuple(b + i for i in f))
        idx.append(m)


L = 180.0
# road, markings, kerbs, pavements
road = part("Main street", "road", "asphalt street with white markings")
v, f, i = [], [], []
box(v, f, i, 0, -L / 2, -4, -0.02, L / 2, 4, 0.0)
for k in range(int(L / 6)):
    x = -L / 2 + k * 6
    box(v, f, i, 1, x, -0.06, 0.0, x + 3, 0.06, 0.003)
for side in (-1, 1):
    y = 4 * side
    box(v, f, i, 2, -L / 2, min(y, y + 0.3 * side), 0, L / 2, max(y, y + 0.3 * side), 0.14)
    y2 = 4.3 * side
    box(v, f, i, 3, -L / 2, min(y2, y2 + 3.2 * side), 0, L / 2, max(y2, y2 + 3.2 * side), 0.14)
mesh_obj("Main street mesh", v, f, ["road", "marking", "kerb", "pavement"], i, road)

# buildings, both sides
WORDS = ["red brick", "white render", "grey concrete", "dark brick with black window frames", "cream plaster", "yellow brick", "pale stone"]
for side in (-1, 1):
    x = -L / 2 + 2
    n = 0
    while x < L / 2 - 14:
        w = rng.uniform(9, 16)
        d = rng.uniform(10, 14)
        floors = rng.randint(3, 6)
        h = floors * 3.2
        y0 = 7.6 * side
        y1 = y0 + d * side
        ya, yb = min(y0, y1), max(y0, y1)
        b = part(f"Building {side}-{n}", "building", rng.choice(WORDS))
        v, f, i = [], [], []
        box(v, f, i, 0, x, ya, 0.6, x + w, yb, h)            # wall
        box(v, f, i, 3, x - 0.05, ya - 0.05, 0, x + w + 0.05, yb + 0.05, 0.6)  # base
        box(v, f, i, 4, x - 0.2, ya - 0.2, h, x + w + 0.2, yb + 0.2, h + 0.35)  # roof slab
        face_y = y0  # the street face
        cols = max(2, int(w / 2.6))
        for fl in range(floors):
            z = 0.6 + fl * 3.2 + (0.9 if fl else 0.5)
            wh = 1.7 if fl else 2.2
            for c in range(cols):
                cx = x + (c + 0.5) * w / cols
                ww = 1.3
                yo = face_y - 0.02 * side
                # frame: four bars standing proud of the wall, and a sill
                t = 0.09
                for (a0, a1, b0, b1) in ((cx - ww / 2, cx + ww / 2, z, z + t), (cx - ww / 2, cx + ww / 2, z + wh - t, z + wh),
                                         (cx - ww / 2, cx - ww / 2 + t, z, z + wh), (cx + ww / 2 - t, cx + ww / 2, z, z + wh),
                                         (cx - 0.04, cx + 0.04, z, z + wh)):
                    box(v, f, i, 1, a0, min(yo, yo - 0.12 * side), b0, a1, max(yo, yo - 0.12 * side), b1)
                box(v, f, i, 0, cx - ww / 2 - 0.08, min(yo, yo - 0.2 * side), z - 0.08, cx + ww / 2 + 0.08, max(yo, yo - 0.2 * side), z)
                # glass, in the frame, just proud of the wall's face (Thread's buildings draw it on the face)
                gb = len(v)
                yg = face_y - 0.05 * side
                v += [(cx - ww / 2, yg, z), (cx + ww / 2, yg, z), (cx + ww / 2, yg, z + wh), (cx - ww / 2, yg, z + wh)]
                f.append((gb, gb + 1, gb + 2, gb + 3))
                i.append(2)
        mesh_obj(f"Building {side}-{n} mesh", v, f, ["wall", "window", "glass", "base", "roof"], i, b)
        x += w + rng.uniform(0.0, 1.5)
        n += 1

# street lamps
for k in range(14):
    x = -L / 2 + 8 + k * 12.5
    for side in (-1, 1):
        lp = part(f"Lamp {k}{side}", "prop", "black painted steel street lamp")
        bpy.ops.mesh.primitive_cylinder_add(vertices=32, radius=0.07, depth=5.2, location=(x, 5.0 * side, 2.6))
        pole = bpy.context.active_object
        pole.data.materials.append(slot_mat("black powder-coated metal"))
        bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=12, radius=0.22, location=(x, 5.0 * side, 5.3))
        head = bpy.context.active_object
        head.data.materials.append(slot_mat("lamp"))
        for o in (pole, head):
            o.parent = lp
# stand-ins: matte figures walking the pavements
for k in range(28):
    x = rng.uniform(-L / 2 + 5, L / 2 - 5)
    y = rng.choice((-1, 1)) * rng.uniform(4.8, 6.8)
    s = part(f"Stand-in {k}", "standin", "")
    bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=16, radius=0.11, location=(x, y, 1.62))
    head = bpy.context.active_object
    bpy.ops.mesh.primitive_cylinder_add(vertices=24, radius=0.19, depth=0.65, location=(x, y, 1.18))
    body = bpy.context.active_object
    bpy.ops.mesh.primitive_cylinder_add(vertices=16, radius=0.08, depth=0.85, location=(x - 0.09, y, 0.43))
    l1 = bpy.context.active_object
    bpy.ops.mesh.primitive_cylinder_add(vertices=16, radius=0.08, depth=0.85, location=(x + 0.09, y, 0.43))
    l2 = bpy.context.active_object
    for o in (head, body, l1, l2):
        o.data.materials.append(slot_mat("standin"))
        o.parent = s
# a canal beyond the north buildings, and grass terrain around it
water = part("Canal", "water", "")
mesh_obj("Canal mesh", [(-L / 2, 34, -0.4), (L / 2, 34, -0.4), (L / 2, 44, -0.4), (-L / 2, 44, -0.4)], [(0, 1, 2, 3)], ["water"], None, water)
ter = part("Meadow", "terrain", "grass meadow")
N = 240
v, fc = [], []
for yy in range(N + 1):
    for xx in range(N + 1):
        X = -L / 2 + L * xx / N
        Y = -60 + 25 * yy / N
        v.append((X, Y, 0.35 * math.sin(X * 0.11) * math.sin(Y * 0.23) + 0.05))
for yy in range(N):
    for xx in range(N):
        a = yy * (N + 1) + xx
        fc.append((a, a + 1, a + N + 2, a + N + 1))
mesh_obj("Meadow mesh", v, fc, ["terrain"], None, ter)
for o in sc.objects:
    if o.type == "MESH":
        for p in o.data.polygons:
            p.use_smooth = False
export(os.path.join(OUT, "street.glb"))
