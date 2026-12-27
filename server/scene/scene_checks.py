# Checks a scene must pass before it is rendered (the owner's standing rule, 2026-12-27: "Check every step and read it
# back. After each scene change, re-read the scene and check it: the room's size, her path inside the walls, the camera
# framing her at two-thirds of the frame height. Then render. The endless corridor would have been caught that way",
# and "Mesh-quality checks on Elin's body and dress before rendering: no surfaces cutting through each other, and feet
# on the floor").
#
# Shared by every renderer that puts the Performer in a room (render_path.py, the real pavilion's renderer). The checks
# are plain functions over numbers read back from the scene, so they run and are tested without Blender; the `read_*`
# helpers at the bottom read those numbers out of a Blender scene (bpy and mathutils imported only there). Each check
# returns a list of failures (strings, empty when it passes); `require` raises SceneCheckFailed with all of them, so a
# render stops loudly instead of going ahead.
import math

ROOM = (12.0, 3.2, 2.7)        # Thread's pavilion inside: length (x), width (y), height (z), metres
CLEARANCE = 0.6                 # a walking path keeps this far from every wall and partition (her hips' path)
FRAMING = (0.60, 0.70)          # her height in the picture, as a share of the frame's height, on sampled frames
FLOOR_TOL = 0.01                # a planted foot's sole within this of the floor (metres)


class SceneCheckFailed(RuntimeError):
    pass


def require(*failure_lists, what="scene"):
    """Raise with every failure if any check failed; otherwise return quietly."""
    fails = [f for fl in failure_lists for f in (fl or [])]
    if fails:
        raise SceneCheckFailed(f"{what} failed {len(fails)} check(s): " + "; ".join(fails[:20]) + (" …" if len(fails) > 20 else ""))


# ── the room ────────────────────────────────────────────────────────────────────────────────────────────────────

def check_room(bounds, expect=ROOM, tol=0.03):
    """`bounds` {"x": [x0, x1], "y": [y0, y1], "z": [z0, z1]}: the inside of the room as read back from its walls, floor
    and ceiling. It must be `expect` (length along x, width along y, height) within `tol`, and closed: finite."""
    out = []
    for axis, want in zip("xyz", expect):
        lo, hi = bounds.get(axis, (None, None))
        if lo is None or hi is None or not (math.isfinite(lo) and math.isfinite(hi)):
            out.append(f"room has no {axis} bounds (open: an endless room)")
            continue
        got = hi - lo
        if abs(got - want) > tol:
            out.append(f"room is {got:.2f} m along {axis}, not {want:.2f} m")
    return out


def _seg_dist(p, a, b):
    ax, ay = b[0] - a[0], b[1] - a[1]
    L2 = ax * ax + ay * ay
    u = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * ax + (p[1] - a[1]) * ay) / L2))
    return math.hypot(p[0] - a[0] - u * ax, p[1] - a[1] - u * ay)


def check_path(points, bounds, walls=(), clearance=CLEARANCE, what="path"):
    """`points` [[x, y], …] (her hips over the floor, every frame) stay inside `bounds` (the room's inside) at least
    `clearance` from its four walls, and at least `clearance` from every extra wall segment in `walls` [((x0, y0),
    (x1, y1)), …] (a partition). Reports the worst point for each wall broken."""
    out = []
    if not points:
        return [f"{what} is empty"]
    (x0, x1), (y0, y1) = bounds["x"], bounds["y"]
    sides = {"wall at x %.2f" % x0: lambda p: p[0] - x0, "wall at x %.2f" % x1: lambda p: x1 - p[0],
             "wall at y %.2f" % y0: lambda p: p[1] - y0, "wall at y %.2f" % y1: lambda p: y1 - p[1]}
    for name, d in sides.items():
        worst = min(points, key=d)
        if d(worst) < 0:
            out.append(f"{what} goes through the {name} (to {worst[0]:.2f}, {worst[1]:.2f})")
        elif d(worst) < clearance - 1e-6:
            out.append(f"{what} comes {d(worst):.2f} m from the {name} (needs {clearance:.2f}) at ({worst[0]:.2f}, {worst[1]:.2f})")
    for a, b in walls:
        dists = [_seg_dist(p, a, b) for p in points]
        i = min(range(len(points)), key=dists.__getitem__)
        if dists[i] < clearance - 1e-6:
            out.append(f"{what} comes {dists[i]:.2f} m from the wall ({a[0]:.2f}, {a[1]:.2f})–({b[0]:.2f}, {b[1]:.2f}) "
                       f"(needs {clearance:.2f}) at ({points[i][0]:.2f}, {points[i][1]:.2f})")
    return out


# ── the camera ──────────────────────────────────────────────────────────────────────────────────────────────────

def check_framing(samples, band=FRAMING, margin=0.02):
    """`samples` [(frame, top, bottom)]: her highest and lowest point in the picture, as a share of the frame's height
    from the bottom (0) to the top (1), on sampled frames. Her height must be within `band` and all of her inside the
    frame (with `margin`)."""
    out = []
    if not samples:
        return ["no frames sampled for the framing"]
    for f, top, bot in samples:
        h = top - bot
        if not band[0] - 1e-6 <= h <= band[1] + 1e-6:
            out.append(f"frame {f}: she is {100 * h:.0f}% of the frame's height (needs {100 * band[0]:.0f}–{100 * band[1]:.0f}%)")
        if top > 1 - margin or bot < margin:
            out.append(f"frame {f}: she leaves the frame (top {top:.2f}, bottom {bot:.2f})")
    return out


# ── the body ────────────────────────────────────────────────────────────────────────────────────────────────────

def check_feet(soles, planted, floor=0.0, tol=FLOOR_TOL, what="feet"):
    """`soles` {side: [lowest z of that foot's sole, per frame]} and `planted` {side: "0101…"}: while a foot is planted
    its sole is on the floor (within `tol`), and no foot ever goes through it by more than `tol`."""
    out = []
    for side, zs in soles.items():
        flags = planted.get(side, "")
        bad_in = [(i, z) for i, z in enumerate(zs) if z < floor - tol]
        if bad_in:
            i, z = min(bad_in, key=lambda t: t[1])
            out.append(f"{what} {side}: through the floor by {100 * (floor - z):.1f} cm in {len(bad_in)} frames (worst frame {i})")
        up = [(i, z) for i, z in enumerate(zs) if i < len(flags) and flags[i] == "1" and z > floor + tol]
        if up:
            i, z = max(up, key=lambda t: t[1])
            out.append(f"{what} {side}: planted but {100 * (z - floor):.1f} cm above the floor in {len(up)} frames (worst frame {i})")
    return out


DEPTH_TOL = 0.01                # a surface may press into another by up to this (skin on skin); deeper is a cut


def check_intersections(found, depth_tol=DEPTH_TOL, what="mesh"):
    """`found` [(frame, a, b, pairs, depth, where)]: triangle pairs of mesh a cutting mesh b (a == b: itself) on sampled
    frames beyond those already there at rest, how deep the deepest goes (metres) and where (read_intersections). A cut
    deeper than `depth_tol` fails; shallower contact (a hand brushing a thigh, thighs touching) is reported, not failed."""
    out = []
    for f, a, b, n, depth, where in found:
        if b == "crease":      # a fold of the skin within a few faces (MakeHuman's shoulder with the arms down): reported
            continue
        if n and depth > depth_tol:
            out.append(f"frame {f}: {a} cuts {'itself' if a == b else b} {100 * depth:.1f} cm deep ({n} triangle pairs; deepest {where})")
    return out


# ── reading a Blender scene back (bpy only here) ────────────────────────────────────────────────────────────────

def read_room(objects):
    """The room's inside from its floor, ceiling and walls (objects whose names start with floor/ceiling/wall): the
    floor's top, the ceiling's underside, and the walls' inner faces. Unknown sides come back as None."""
    try:
        import bpy
        bpy.context.view_layer.update()       # matrices of objects just made or moved
    except Exception:  # noqa: BLE001
        pass

    def box(o):
        cs = [o.matrix_world @ __import__("mathutils").Vector(c) for c in o.bound_box]
        return [min(c[i] for c in cs) for i in range(3)], [max(c[i] for c in cs) for i in range(3)]
    floor = [box(o) for o in objects if o.name.startswith("floor")]
    ceil = [box(o) for o in objects if o.name.startswith("ceiling")]
    walls = [box(o) for o in objects if o.name.startswith("wall") and not o.name.startswith("wall_part")]
    z0 = max(b[1][2] for b in floor) if floor else None
    z1 = min(b[0][2] for b in ceil) if ceil else None
    xs_lo = [b[1][0] for b in walls if b[1][0] - b[0][0] < 0.5 and b[1][0] < 0]
    xs_hi = [b[0][0] for b in walls if b[1][0] - b[0][0] < 0.5 and b[0][0] > 0]
    ys_lo = [b[1][1] for b in walls if b[1][1] - b[0][1] < 0.5 and b[1][1] < 0]
    ys_hi = [b[0][1] for b in walls if b[1][1] - b[0][1] < 0.5 and b[0][1] > 0]
    return {"x": (max(xs_lo) if xs_lo else None, min(xs_hi) if xs_hi else None),
            "y": (max(ys_lo) if ys_lo else None, min(ys_hi) if ys_hi else None), "z": (z0, z1)}


def read_framing(scene, cam, mesh_objects, frames, step=6):
    """Her top and bottom in the picture on the given frames: every `step`th vertex of the evaluated meshes projected
    by the camera. → [(frame, top, bottom)] as shares of the frame's height."""
    from bpy_extras.object_utils import world_to_camera_view
    import bpy
    out = []
    for f in frames:
        scene.frame_set(f)
        dg = bpy.context.evaluated_depsgraph_get()
        ys = []
        for o in mesh_objects:
            ev = o.evaluated_get(dg)
            me = ev.to_mesh()
            mw = ev.matrix_world
            vs = me.vertices
            for k in range(0, len(vs), step):
                c = world_to_camera_view(scene, cam, mw @ vs[k].co)
                if c.z > 0:
                    ys.append(c.y)
            ev.to_mesh_clear()
        if ys:
            out.append((f, max(ys), min(ys)))
    return out


def read_soles(scene, body, frames, rig=None, foot_bones=("foot_l", "foot_r")):
    """The lowest z of each foot's sole per frame: the evaluated body's vertices weighted mostly to each foot or its
    toes (vertex groups foot_*/ball_*), lowest one. → {"l": [...], "r": [...]}"""
    import bpy
    groups = {g.index: g.name for g in body.vertex_groups}
    bone_names = {b.name for b in rig.data.bones} if rig is not None else {"foot_l", "ball_l", "foot_r", "ball_r"}
    want = {"l": ("foot_l", "ball_l"), "r": ("foot_r", "ball_r")}
    pick = {"l": [], "r": []}
    dg = bpy.context.evaluated_depsgraph_get()
    ev = body.evaluated_get(dg)
    me = ev.to_mesh()                           # the evaluated mesh (helpers masked out): its own indices
    for v in me.vertices:
        best = max((g for g in v.groups if groups.get(g.group) in bone_names), key=lambda g: g.weight, default=None)
        if best is None or best.weight < 0.5:
            continue
        n = groups.get(best.group, "")
        for s, names in want.items():
            if n in names:
                pick[s].append(v.index)
    ev.to_mesh_clear()
    out = {"l": [], "r": []}
    for f in frames:
        scene.frame_set(f)
        dg = bpy.context.evaluated_depsgraph_get()
        ev = body.evaluated_get(dg)
        me = ev.to_mesh()
        mw = ev.matrix_world
        for s in "lr":
            out[s].append(min((mw @ me.vertices[i].co).z for i in pick[s]) if pick[s] else float("nan"))
        ev.to_mesh_clear()
    return out


def _depth(vs, pa, pb):
    """How far triangle-fan face pa's vertices go behind face pb's plane (and pb's behind pa's): the smaller of the two
    deepest, a pair's penetration (an estimate: exact for a vertex poking through a face)."""
    def behind(P, Q):
        q0, q1, q2 = vs[Q[0]], vs[Q[1]], vs[Q[2]]
        nrm = (q1 - q0).cross(q2 - q0)
        if nrm.length < 1e-12:
            return 0.0
        nrm.normalize()
        return max([0.0] + [-(vs[i] - q0).dot(nrm) for i in P])
    return min(behind(pa, pb), behind(pb, pa))


def _near(ps, rings):
    """For each face, the faces within `rings` steps of shared vertices (its own crease neighbourhood)."""
    vf = {}
    for k, p in enumerate(ps):
        for v in p:
            vf.setdefault(v, []).append(k)

    def ring(k):
        seen, front = {k}, {k}
        for _ in range(rings):
            front = {w for f in front for v in ps[f] for w in vf[v]} - seen
            seen |= front
        return seen
    return ring


def _pairs_at(objects, dg, regions, rest_rig, rings):
    """Every intersecting triangle pair within and between the objects as evaluated in `dg` (see read_intersections)."""
    from mathutils.bvhtree import BVHTree
    trees, data = {}, {}
    for o in objects:
        ev = o.evaluated_get(dg)
        me = ev.to_mesh()
        mw = ev.matrix_world
        vs = [mw @ v.co for v in me.vertices]
        ps = [tuple(p.vertices) for p in me.polygons]
        if o.name not in regions:          # each vertex's strongest group: says which parts meet (thigh_l / hand_r)
            bones = {b.name for b in rest_rig.data.bones} if rest_rig is not None else None
            gn = {g.index: g.name for g in o.vertex_groups if bones is None or g.name in bones}
            regions[o.name] = [gn[max((g for g in v.groups if g.group in gn), key=lambda g: g.weight).group]
                               if any(g.group in gn for g in v.groups) else "?" for v in me.vertices]
        trees[o.name] = BVHTree.FromPolygons(vs, ps, all_triangles=False, epsilon=0.0)
        data[o.name] = (vs, ps)
        ev.to_mesh_clear()
    res = {}
    names = list(trees)
    for i, a in enumerate(names):
        va, pa = data[a]
        near = _near(pa, rings)
        allp = {(x, y) for x, y in trees[a].overlap(trees[a]) if x < y and not set(pa[x]) & set(pa[y])}
        crease = {(x, y) for x, y in allp if y in near(x)}
        res[(a, a)] = allp - crease
        res[("crease", a)] = crease
        for b in names[i + 1:]:
            res[(a, b)] = set(trees[a].overlap(trees[b]))
    return res, data


def read_rest_pairs(objects, rest_rig, rings=8):
    """The pairs already cutting with the armature at rest (read_intersections' baseline), to read once and pass as
    `base`: putting a skeleton at rest resets a cloth's cache, so a scene with cloth reads its baseline before the
    cloth is solved and passes it in, instead of giving read_intersections `rest_rig`."""
    import bpy
    old = rest_rig.data.pose_position
    rest_rig.data.pose_position = "REST"
    bpy.context.view_layer.update()
    base, _ = _pairs_at(objects, bpy.context.evaluated_depsgraph_get(), {}, rest_rig, rings)
    rest_rig.data.pose_position = old
    bpy.context.view_layer.update()
    return base


def read_intersections(scene, objects, frames, rest_rig=None, rings=8, base=None):
    """Triangle pairs that cut each other on the given frames, within each object (faces sharing a vertex are
    neighbours, not cuts; faces within `rings` steps of each other are a crease of the skin, counted apart as
    "creases" and not as cuts) and between every two objects, less the pairs already cutting at rest (with `rest_rig`, the
    armature put in its rest position once: MakeHuman's own toes overlap there; or `base` from read_rest_pairs), with the
    deepest pair's depth and where it is. → [(frame, a, b, pairs, depth m, "x, y, z")]"""
    import bpy

    regions = {}
    if base is None:
        base = read_rest_pairs(objects, rest_rig, rings) if rest_rig is not None else {}
    out = []
    for f in frames:
        scene.frame_set(f)
        res, data = _pairs_at(objects, bpy.context.evaluated_depsgraph_get(), regions, rest_rig, rings)
        for (a, b), prs in res.items():
            new = prs - base.get((a, b), set())
            if a == "crease":
                out.append((f, b, "crease", len(new), 0.0, ""))
                continue
            depth, where = 0.0, ""
            va, pa = data[a]
            vb, pb = data[b]
            for x, y in new:
                if a == b:
                    d = _depth(va, pa[x], pa[y])
                else:
                    allv = va + vb
                    d = _depth(allv, pa[x], tuple(len(va) + k for k in pb[y]))
                if d > depth:
                    c = sum((va[k] for k in pa[x]), va[pa[x][0]] * 0) / len(pa[x])
                    c2 = sum((vb[k] for k in pb[y]), vb[pb[y][0]] * 0) / len(pb[y])
                    ra, rb = regions.get(a, []), regions.get(b, [])
                    na = ra[pa[x][0]] if pa[x][0] < len(ra) else "?"
                    nb = rb[pb[y][0]] if pb[y][0] < len(rb) else "?"
                    depth, where = d, "%s against %s, at %.2f, %.2f, %.2f" % (na, nb, (c.x + c2.x) / 2, (c.y + c2.y) / 2,
                                                                          (c.z + c2.z) / 2)
            out.append((f, a, b, len(new), round(depth, 4), where))
    return out


# ── a room with furniture and a shell (the real pavilion: render_walk.py's path takes) ─────────────────────────────
# Thread's pavilion is a house shell with glass, curtains and furniture, not named floor/wall boxes, so its room is read
# by rays, its objects by their boxes, and a path's ends are measured against the furniture too.

def check_inside(boxes, inner, shell=("pav_House",), ground=("pav_ground",), tol=0.05, ground_tol=0.02):
    """Nothing beyond the walls: every box (name, (x0, y0, z0), (x1, y1, z1)) in the room's frame (floor at z 0) lies
    within `inner` ((x0, x1), (y0, y1), (z0, z1)) give or take `tol`; the house shell itself is allowed out (its walls
    are the limit), and the ground only as a flat plane at or under the floor."""
    out = []
    (ax, bx), (ay, by), (az, bz) = inner
    for name, lo, hi in boxes:
        if name.startswith(tuple(shell)):
            continue
        if name.startswith(tuple(ground)):
            if hi[2] - lo[2] > ground_tol or hi[2] > ground_tol:
                out.append(f"{name}: the ground is not a flat plane under the floor (z {lo[2]:.2f}..{hi[2]:.2f})")
            continue
        if lo[0] < ax - tol or hi[0] > bx + tol or lo[1] < ay - tol or hi[1] > by + tol or lo[2] < az - tol or hi[2] > bz + tol:
            out.append(f"{name}: beyond the walls (x {lo[0]:.2f}..{hi[0]:.2f}, y {lo[1]:.2f}..{hi[1]:.2f}, z {lo[2]:.2f}..{hi[2]:.2f})")
    return out


def check_waypoints(waypoints, clear_at, clearance=CLEARANCE, what="waypoint"):
    """Each waypoint (x, y) at least `clearance` from every wall and piece of furniture: clear_at(x, y) -> (metres,
    what is nearest) as walk_path.clearance gives it. With what="her hips" and her pelvis on every frame, the same
    against the furniture she walks past (the worst frame is reported once)."""
    out = []
    worst = None
    for k, (x, y) in enumerate(waypoints):
        d, near = clear_at(x, y)
        if d < clearance - 1e-6:
            if what == "waypoint":
                out.append(f"waypoint {k} ({x:.2f}, {y:.2f}) is {d:.2f} m from the {near} (needs {clearance:.2f})")
            elif worst is None or d < worst[0]:
                worst = (d, near, k, x, y)
    if worst:
        d, near, k, x, y = worst
        out.append(f"{what} come {d:.2f} m from the {near} (needs {clearance:.2f}) at frame {k + 1} ({x:.2f}, {y:.2f})")
    return out


def check_sideways(samples, margin=0.0):
    """`samples` [(frame, left, right)]: her extent across the picture (0..1); all of her inside it."""
    return [f"frame {f}: she leaves the frame sideways ({l:.2f}..{r:.2f})" for f, l, r in samples if l < margin or r > 1 - margin]


def read_room_rays(scene, to_world, along, back_x=None, across=None, up_at=None, floor_z=0.0, walls=None):
    """The inside of a room by rays, in check_room's bounds form (room frame: x along, y across, floor at z 0). `along`
    (x, y, z) sends one ray +x and, from `back_x` (inside a bathroom past a partition) at the same y and z, one -x;
    `across` (x, y, z) sends -y and +y; `up_at` (x, y), a bare spot of floor, up and down. Aim at solid wall: a glazed
    wall's panes sit in the middle of its thickness. walls(obj, material_name) says whether a hit is the shell; a ray
    goes on through anything else (glass, a curtain, furniture). A ray that hits nothing leaves its side None."""
    import bpy
    from mathutils import Vector
    dg = bpy.context.evaluated_depsgraph_get()
    R = to_world.to_3x3()
    inv = to_world.inverted()

    def hit(p, d):
        o = to_world @ Vector(p)
        dw = (R @ Vector(d)).normalized()
        for _ in range(64):
            ok, loc, _n, idx, ob, _m = scene.ray_cast(dg, o, dw, distance=100.0)
            if not ok:
                return None
            mat = ""
            if walls is not None and ob is not None and ob.type == "MESH" and 0 <= idx < len(ob.data.polygons):
                mi = ob.data.polygons[idx].material_index
                mat = ob.material_slots[mi].name if mi < len(ob.material_slots) else ""
            if walls is None or walls(ob, mat):
                return inv @ loc
            o = loc + dw * 1e-4
        return None
    ax, ay, az = along
    px = hit((ax, ay, az), (1, 0, 0))
    mx = hit((back_x if back_x is not None else ax, ay, az), (-1, 0, 0))
    cx, cy, cz = across or along
    py, my = hit((cx, cy, cz), (0, 1, 0)), hit((cx, cy, cz), (0, -1, 0))
    fx, fy = up_at or (ax, ay)
    up, dn = hit((fx, fy, floor_z + 0.5), (0, 0, 1)), hit((fx, fy, floor_z + 0.5), (0, 0, -1))
    return {"x": (mx.x if mx else None, px.x if px else None), "y": (my.y if my else None, py.y if py else None),
            "z": (dn.z if dn else None, up.z if up else None)}


def read_boxes(objects, to_room):
    """[(name, lo, hi)]: each mesh's world bounding box in the room's frame (to_room: world -> room, a Matrix)."""
    from mathutils import Vector
    out = []
    for o in objects:
        if o.type != "MESH" or o.hide_render:
            continue
        cs = [to_room @ (o.matrix_world @ Vector(c)) for c in o.bound_box]
        out.append((o.name, tuple(min(c[i] for c in cs) for i in range(3)), tuple(max(c[i] for c in cs) for i in range(3))))
    return out


def read_extent(scene, cam, objs, frame, by_object=False):
    """(top, bottom, left, right) of the objects' evaluated vertices in the camera's picture (0..1) at `frame`; with
    by_object, that per object (to say which one left the frame)."""
    import bpy
    from bpy_extras.object_utils import world_to_camera_view
    scene.frame_set(frame)
    dg = bpy.context.evaluated_depsgraph_get()
    xs, ys, per = [], [], {}
    for o in objs:
        if o.hide_render:
            continue
        ev = o.evaluated_get(dg)
        me = ev.to_mesh()
        mw = ev.matrix_world
        ox, oy = [], []
        for v in me.vertices:
            c = world_to_camera_view(scene, cam, mw @ v.co)
            if c.z > 0:
                ox.append(c.x); oy.append(c.y)
        ev.to_mesh_clear()
        if ox:
            per[o.name] = (round(max(oy), 3), round(min(oy), 3), round(min(ox), 3), round(max(ox), 3))
        xs += ox; ys += oy
    if by_object:
        return per
    return (max(ys), min(ys), min(xs), max(xs)) if xs else (0.0, 0.0, 0.0, 0.0)


def read_lowest(scene, obj, frame, to_room):
    """The lowest point of an evaluated mesh at `frame`, in the room's frame (z above the floor)."""
    import bpy
    scene.frame_set(frame)
    dg = bpy.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(dg)
    me = ev.to_mesh()
    mw = ev.matrix_world
    z = min((to_room @ (mw @ v.co)).z for v in me.vertices)
    ev.to_mesh_clear()
    return z
