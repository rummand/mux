"""Blender side of the try-on haul (film_lib's shots): the room with a real sofa, the dress (held on its hanger or
worn) and its cloth, the camera. Imported by render_walk.py inside Blender; everything clay (the paper model).

The dress is built on this body, not loaded: MakeHuman's CC0 system assets have no dress. Its bodice is the part of
the base mesh's own tights helper over the torso (so it fits whatever shape she has); its skirt is an A-line ring by
ring around her hips and thighs, from the waist to below the knee. Worn, it is skinned (the bodice like the body, the
skirt to the pelvis) and a cloth simulation swings the skirt against her legs; held, the same dress flattened hangs
from a hanger in her left hand and drapes by cloth.
"""
import math
import bpy, bmesh
from mathutils import Vector, Matrix

TORSO = ("pelvis", "spine_01", "spine_02", "spine_03", "clavicle_l", "clavicle_r", "breast_l", "breast_r")


def mat(name, rgb, rough=0.6):
    m = bpy.data.materials.new(name); m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]; b.inputs["Base Color"].default_value = (*rgb, 1); b.inputs["Roughness"].default_value = rough
    return m


def _box(name, x0, x1, y0, y1, z0, z1, m, bevel=0.0, collide=False):
    bpy.ops.mesh.primitive_cube_add(size=1, location=((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2))
    o = bpy.context.object; o.name = name; o.scale = (x1 - x0, y1 - y0, z1 - z0)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if bevel:
        b = o.modifiers.new("bevel", "BEVEL"); b.width = bevel; b.segments = 4; b.limit_method = "NONE"
    o.data.materials.append(m)
    if collide:
        c = o.modifiers.new("Collision", "COLLISION")
        o.collision.thickness_outer = 0.006
        o.collision.cloth_friction = 3.0
    return o


def build_sofa(room, off, room_m, cushion_m):
    """The sofa from film_lib.haul_room, moved by `off` (room → this shot's space): a base, seat cushions whose top is
    the seat height, back cushions, arms, all softly bevelled."""
    s = room["sofa"]; ox, oy = off
    x0, x1, fr, bk, sh = s["x0"] + ox, s["x1"] + ox, s["front"] + oy, s["back"] + oy, s["seat_h"]
    out = []
    out.append(_box("sofa_base", x0, x1, fr + 0.02, bk + 0.2, 0.08, sh - 0.14, room_m, 0.02, True))
    for i in range(2):                                          # two seat cushions
        a = x0 + 0.17 + i * (x1 - x0 - 0.34) / 2; b = a + (x1 - x0 - 0.34) / 2
        out.append(_box(f"sofa_seat{i}", a + 0.005, b - 0.005, fr, bk + 0.02, sh - 0.15, sh, cushion_m, 0.045, True))
        out.append(_box(f"sofa_back{i}", a + 0.005, b - 0.005, bk, bk + 0.2, sh - 0.02, sh + 0.42, cushion_m, 0.06, True))
    out.append(_box("sofa_backrest", x0, x1, bk + 0.16, bk + 0.3, 0.08, sh + 0.38, room_m, 0.03, True))
    for nm, a, b in (("sofa_arm_r", x0, x0 + 0.17), ("sofa_arm_l", x1 - 0.17, x1)):
        out.append(_box(nm, a, b, fr - 0.02, bk + 0.3, 0.08, sh + 0.17, room_m, 0.04, True))
    for i, (x, y) in enumerate(((x0 + 0.06, fr + 0.06), (x1 - 0.06, fr + 0.06), (x0 + 0.06, bk + 0.24), (x1 - 0.06, bk + 0.24))):
        out.append(_box(f"sofa_foot{i}", x - 0.025, x + 0.025, y - 0.025, y + 0.025, 0.0, 0.08, room_m))
    t = room["table"]
    out.append(_box("table_top", t["x"] + ox - t["w"] / 2, t["x"] + ox + t["w"] / 2, t["y"] + oy - t["d"] / 2,
                    t["y"] + oy + t["d"] / 2, t["h"] - 0.04, t["h"], room_m, 0.01))
    for i, (dx, dy) in enumerate(((-1, -1), (1, -1), (-1, 1), (1, 1))):
        x = t["x"] + ox + dx * (t["w"] / 2 - 0.04); y = t["y"] + oy + dy * (t["d"] / 2 - 0.04)
        out.append(_box(f"table_leg{i}", x - 0.015, x + 0.015, y - 0.015, y + 0.015, 0.0, t["h"] - 0.04, room_m))
    return out


def _shaped(h, normals=False):
    """The base mesh's vertices as shaped (targets on), at rest, every vertex (helpers too): masks and the armature off.
    With normals: (co, normals)."""
    keep = []
    for m in h.modifiers:
        keep.append((m, m.show_viewport)); m.show_viewport = False
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    me = h.evaluated_get(dg).to_mesh()
    co = [h.matrix_world @ v.co for v in me.vertices]
    R = h.matrix_world.to_3x3()
    nr = [(R @ v.normal).normalized() for v in me.vertices] if normals else None
    h.evaluated_get(dg).to_mesh_clear()
    for m, v in keep:
        m.show_viewport = v
    return (co, nr) if normals else co


def _dominant(h, bones):
    names = {g.index: g.name for g in h.vertex_groups}
    out = []
    for v in h.data.vertices:
        best = max(((g.weight, names[g.group]) for g in v.groups if names[g.group] in bones), default=(0.0, None))
        out.append(best[1])
    return out


SLEEVE = ("upperarm_l", "upperarm_r", "upperarm_twist_01_l", "upperarm_twist_01_r")


def dress_parts(h, rig, hem_below_knee=0.08, long=False, flare=0.27, sleeves=False):
    """The dress on this body, at rest: (verts, faces, weights {vert: {bone: w}}, pins [0..1], info). Bodice from the
    tights helper over the torso, skirt an A-line from the waist to just under the knee. long: a maxi skirt to just
    over the ankle (the shirt dress); flare: how much the skirt widens per metre below the hips; sleeves: the upper arms
    covered to the elbow (a shirt's sleeves rolled up), from the body's own skin pushed out 8 mm."""
    co, nr = _shaped(h, normals=True)
    bones = {b.name for b in rig.data.bones}
    dom = _dominant(h, bones)
    gi = {g.name: g.index for g in h.vertex_groups}
    def ing(v, n):
        return any(g.group == gi[n] and g.weight > 0.5 for g in v.groups)
    AW = rig.matrix_world
    hip_z = (AW @ rig.data.bones["thigh_l"].head_local).z
    knee_z = (AW @ rig.data.bones["calf_l"].head_local).z
    ankle_z = (AW @ rig.data.bones["foot_l"].head_local).z
    body = [i for i, v in enumerate(h.data.vertices) if ing(v, "body")]
    torso_body = [i for i in body if dom[i] in TORSO]
    # the waist: the narrowest torso between a little above the hips and the ribs
    best = None
    z = hip_z + 0.08
    while z < hip_z + 0.32:
        xs = [abs(co[i].x) for i in torso_body if abs(co[i].z - z) < 0.008]
        if xs and (best is None or max(xs) < best[1]):
            best = (z, max(xs))
        z += 0.01
    waist_z = best[0] if best else hip_z + 0.18
    # the bodice: the tights helper's torso above the waist
    names = {g.index: g.name for g in h.vertex_groups}
    if sleeves:   # a shirt's top: the body's own skin over the torso and the upper arms, 8 mm out, one piece (no seam)
        # it ends under the belt, so it never lies inside the skirt's top (two layers there crossed each other)
        sel = [i for i in body if dom[i] in TORSO + SLEEVE and co[i].z >= waist_z + 0.025 - 0.012]
        idx = {i: k for k, i in enumerate(sel)}
        edge = set()                      # the cuffs, the neckline and the waist: stand a little further off the skin
        ss = set(sel)
        for p in h.data.polygons:
            pv = set(p.vertices)
            if pv & ss and not pv <= ss:
                edge |= {i for i in pv & ss if co[i].z > waist_z + 0.08}   # cuffs and neckline; the waist stays under the belt
        # under the arm the torso's side faces the arm's inside: 8 mm out from each met in the middle when the arm hangs
        # in a walk (sleeve through side 1.3-1.8 cm); there both stand 2 mm off the skin, which the dress hides anyway
        arm_z = (AW @ rig.data.bones["upperarm_l"].head_local).z
        pits = [AW @ rig.data.bones[f"upperarm_{sd}"].head_local for sd in "lr"]
        def push(i):
            if i in edge:
                return 0.014
            # the armpit is a fold tighter than 8 mm when the arm hangs: a surface pushed out further than a fold's radius
            # crosses itself there (1-2 cm, arm at 12° or 17° alike; the skin itself meets there by 0.8 cm), so near it the shirt lies on the skin
            dp = min((co[i] - p_).length for p_ in pits)
            if dp < 0.2 and co[i].z < arm_z + 0.01:
                return 0.001 + 0.007 * max(0.0, (dp - 0.15) / 0.05)
            if co[i].z < waist_z + 0.05:      # the bodice's lowest band lies inside the skirt's top when her waist turns
                return 0.003
            sx = 1.0 if co[i].x >= 0 else -1.0
            if dom[i] in SLEEVE and nr[i].x * sx < -0.3:
                return 0.002
            if dom[i] in TORSO and nr[i].x * sx > 0.55 and waist_z + 0.06 < co[i].z < arm_z + 0.02:
                return 0.002
            return 0.008
        verts = [tuple(co[i] + nr[i] * push(i)) for i in sel]
    else:
        sel = [i for i, v in enumerate(h.data.vertices) if ing(v, "helper-tights") and dom[i] in TORSO and co[i].z >= waist_z - 0.035]
        idx = {i: k for k, i in enumerate(sel)}
        verts = [tuple(co[i]) for i in sel]
    faces = [[idx[i] for i in p.vertices] for p in h.data.polygons if all(i in idx for i in p.vertices)]
    weights = [{names[g.group]: g.weight for g in h.data.vertices[i].groups if names[g.group] in bones and g.weight > 0.01} for i in sel]
    pins = [1.0] * len(sel)
    nb = len(verts)
    # the skirt, ring by ring
    legs = [i for i in body if dom[i] in ("pelvis", "spine_01", "thigh_l", "thigh_r", "calf_l", "calf_r")]
    if sleeves:   # the skirt's top and the belt sit at the waist, where the skin is the spine's too: measure all of it
        legs += [i for i in torso_body if dom[i] not in ("pelvis", "spine_01") and co[i].z < waist_z + 0.08]
    top, hem = waist_z + 0.025, (ankle_z + 0.07 if long else knee_z - hem_below_knee)
    NR, NS = (28 if long else 18), 56
    rings = [top + (hem - top) * (k / (NR - 1)) ** 1.15 for k in range(NR)]
    cy_of = lambda zz: sum(co[i].y for i in torso_body if abs(co[i].z - zz) < 0.02) / max(1, sum(1 for i in torso_body if abs(co[i].z - zz) < 0.02))
    cy = cy_of(hip_z + 0.05)
    def r_body(zz, th):
        d = (math.sin(th), -math.cos(th))
        pts = [i for i in legs if abs(co[i].z - zz) < 0.02]
        return max((co[i].x * d[0] + (co[i].y - cy) * d[1] for i in pts), default=0.12)
    widest = max(rings, key=lambda zz: sum(r_body(zz, 2 * math.pi * s / 16) for s in range(16)) if zz > hip_z - 0.2 else -1)
    r_hip = [r_body(widest, 2 * math.pi * s / NS) for s in range(NS)]
    allw = [{names[g.group]: g.weight for g in v.groups if names[g.group] in bones and g.weight > 0.01}
            for v in h.data.vertices]

    def skin_w(zz, th):
        """The bone weights of the body's skin at height zz in direction th: the four nearest skin vertices, averaged."""
        d = (math.sin(th), -math.cos(th))
        near = sorted((i for i in torso_body + legs if abs(co[i].z - zz) < 0.03),
                      key=lambda i: -(co[i].x * d[0] + (co[i].y - cy) * d[1]) / max(1e-6, math.hypot(co[i].x, co[i].y - cy))
                      + 4 * abs(co[i].z - zz))[:4]
        acc = {}
        for i in near:
            for b, x in allw[i].items():
                acc[b] = acc.get(b, 0.0) + x
        t = sum(acc.values()) or 1.0
        return {b: x / t for b, x in acc.items()} if acc else {"pelvis": 0.65, "spine_01": 0.35}
    ring0 = None
    for k, zz in enumerate(rings):
        rs = []
        for s in range(NS):
            th = 2 * math.pi * s / NS
            # the top stands clear of a shirt bodice (skin + 8 mm) so the two layers don't cross
            ease = (0.02 if sleeves else 0.012) + 0.012 * min(1.0, (top - zz) / max(0.01, top - widest))
            r = r_body(zz, th) + ease if zz >= widest else max(r_body(zz, th) + 0.02, r_hip[s] + 0.016 + (widest - zz) * flare)
            rs.append(r)
        rs = [sum(rs[(s + j) % NS] for j in (-2, -1, 0, 1, 2)) / 5 for s in range(NS)]
        if k == 0:
            ring0 = rs
        for s in range(NS):
            th = 2 * math.pi * s / NS
            verts.append((rs[s] * math.sin(th), cy - rs[s] * math.cos(th), zz))
            # above the hips the skirt moves with the waist's own skin (its twist in a turn), below them with the pelvis
            w = skin_w(zz, th) if sleeves and zz >= widest else ({"pelvis": 0.65, "spine_01": 0.35} if k == 0 else {"pelvis": 1.0})
            weights.append(w)
            free = hip_z - 0.2
            pins.append(max(0.0, min(1.0, (zz - free) / (top - free))) ** 1.4 if k else 1.0)
    for k in range(NR - 1):
        for s in range(NS):
            a = nb + k * NS + s; b = nb + k * NS + (s + 1) % NS
            faces.append([a, b, b + NS, a + NS])
    # the skin the dress hides for good: under the bodice one ring in from its edges (neck, sleeves, waist), and inside
    # a long skirt the hips and thighs above the knee; the calves move in it and stay
    inner = set(sel)
    for p in h.data.polygons:
        if not all(i in idx for i in p.vertices):
            inner -= set(p.vertices)
    covered = set(inner) if sleeves else set()
    if long:
        covered |= {i for i in body if dom[i] in ("pelvis", "spine_01", "thigh_l", "thigh_r") and knee_z + 0.08 < co[i].z < waist_z - 0.035}
    info = {"waist_z": waist_z, "hip_z": hip_z, "knee_z": knee_z, "hem_z": hem, "top": max(v[2] for v in verts[:nb]),
            "cy": cy, "bodice": nb, "skirt": len(verts) - nb, "r_waist": sum(ring0) / NS, "ring0": ring0, "top_ring": top,
            "covered": sorted(covered)}
    return verts, faces, weights, pins, info


def _mesh(name, verts, faces, m, edges=()):
    me = bpy.data.meshes.new(name); me.from_pydata(verts, list(edges), faces); me.update()
    o = bpy.data.objects.new(name, me); bpy.context.scene.collection.objects.link(o)
    me.materials.append(m)
    for p in me.polygons: p.use_smooth = True
    return o


def _cloth(o, pin, quality=8, bending=0.4, mass=0.25, start=1, end=250):
    c = o.modifiers.new("Cloth", "CLOTH")
    st = c.settings
    st.quality = quality; st.mass = mass; st.air_damping = 1.0
    st.tension_stiffness = 12; st.compression_stiffness = 12; st.shear_stiffness = 6; st.bending_stiffness = bending
    st.vertex_group_mass = pin; st.pin_stiffness = 2.0
    cs = c.collision_settings
    cs.distance_min = 0.006; cs.collision_quality = 4; cs.use_self_collision = False
    c.point_cache.frame_start = start; c.point_cache.frame_end = end
    return c


def mask_under(h, covered):
    """Hide the body's skin under the dress with a Mask modifier added after the cloth is simulated (the cloth collided
    with the whole body), so no skin can show through cloth that covers it. Returns how many vertices it hides."""
    g = h.vertex_groups.get("under_dress") or h.vertex_groups.new(name="under_dress")
    g.add(list(covered), 1.0, "REPLACE")
    m = h.modifiers.new("under dress", "MASK"); m.vertex_group = "under_dress"; m.invert_vertex_group = True
    return len(covered)


def make_worn(h, rig, dress_m, belt_m, end, long=False):
    """The dress she wears: skinned, its skirt a cloth pinned at the waist, a belt band at the waist. long: the long
    shirt dress (to the ankle, a narrower flare, sleeves to the elbow)."""
    verts, faces, weights, pins, info = dress_parts(h, rig, long=long, flare=0.15 if long else 0.27, sleeves=long)
    o = _mesh("dress", verts, faces, dress_m)
    groups = {}
    for i, w in enumerate(weights):
        for b, x in w.items():
            if b not in groups: groups[b] = o.vertex_groups.new(name=b)
            groups[b].add([i], x, "REPLACE")
    pg = o.vertex_groups.new(name="pin")
    for i, p in enumerate(pins):
        pg.add([i], p, "REPLACE")
    a = o.modifiers.new("Armature", "ARMATURE"); a.object = rig
    _cloth(o, "pin", end=end)
    s = o.modifiers.new("Solidify", "SOLIDIFY"); s.thickness = 0.003; s.offset = 1.0
    # the belt: a band just over the skirt's top
    ring0, z0 = info["ring0"], info["top_ring"] - 0.005
    NS = len(ring0)
    bv, bf = [], []
    for k, dz in enumerate((-0.017, 0.017)):
        for s_ in range(NS):
            th = 2 * math.pi * s_ / NS
            r0 = ring0[s_] + 0.012      # loose enough that the waist's skin turning under it stays under it
            bv.append((r0 * math.sin(th), info["cy"] - r0 * math.cos(th), z0 + dz))
    for s_ in range(NS):
        bf.append([s_, (s_ + 1) % NS, NS + (s_ + 1) % NS, NS + s_])
    belt = _mesh("belt", bv, bf, belt_m)
    for row in range(2):          # each belt vertex moves as the skirt's top does below it (the waist skin's weights)
        for s_ in range(NS):
            for b, x in weights[info["bodice"] + s_].items():
                g = belt.vertex_groups.get(b) or belt.vertex_groups.new(name=b)
                g.add([row * NS + s_], x, "REPLACE")
    belt.modifiers.new("Armature", "ARMATURE").object = rig
    sb = belt.modifiers.new("Solidify", "SOLIDIFY"); sb.thickness = 0.005; sb.offset = 1.0
    return o, belt, info


def make_held(h, rig, dress_m, hanger_m, bone, frame, end, flat=0.18, lie=True, long=False):
    """The dress held up on its hanger in a hand: the same dress, flattened, its shoulders pinned to the hanger, the
    hanger in the hand's grip. It starts lying out toward the camera above her lap (clear of everything) and drapes by
    cloth during the shot's pre-roll."""
    verts, faces, _, _, info = dress_parts(h, rig, long=long, flare=0.15 if long else 0.27, sleeves=long)
    cy, top = info["cy"], info["top"]
    v2 = [(x, cy + (y - cy) * flat, z) for x, y, z in verts]
    hook = Vector((0.0, cy, top + 0.02))
    v2 = [tuple(Vector(v) - hook) for v in v2]
    if lie:   # hem toward the camera, front up
        v2 = [(x, z, -y) for x, y, z in v2]
    # sew the skirt's top ring to the bodice's lower edge (cloth sewing springs pull each pair together)
    nb = info["bodice"]
    count = {}
    for f in faces[:sum(1 for f in faces if max(f) < nb)]:
        for a, b in zip(f, f[1:] + f[:1]):
            e = (min(a, b), max(a, b)); count[e] = count.get(e, 0) + 1
    edge_v = {i for e, c in count.items() if c == 1 for i in e}
    low = [i for i in edge_v if verts[i][2] < info["waist_z"] + 0.03]
    seams = []
    for k in range(len(info["ring0"])):
        j = nb + k
        near = min(low, key=lambda i: (Vector(verts[i]) - Vector(verts[j])).length) if low else None
        if near is not None:
            seams.append((near, j))
    o = _mesh("dress_held", v2, faces, dress_m, seams)
    pg = o.vertex_groups.new(name="pin")
    for side in (1, -1):                          # each shoulder's top, where the hanger holds it
        zs = [v[2] for v in verts[:info["bodice"]] if side * v[0] > 0.05]
        zt = max(zs) if zs else top
        for i, v in enumerate(verts[:info["bodice"]]):
            if side * v[0] > 0.05 and v[2] > zt - 0.025:
                pg.add([i], 1.0, "REPLACE")
    # the hanger: a bar across the shoulders and a hook into the fist
    bpy.ops.mesh.primitive_cylinder_add(radius=0.005, depth=0.36, location=(0, 0, -0.02), rotation=(0, math.pi / 2, 0))
    bar = bpy.context.object; bar.name = "hanger_bar"; bar.data.materials.append(hanger_m)
    bpy.ops.mesh.primitive_torus_add(major_radius=0.022, minor_radius=0.004, location=(0, 0, 0.02), rotation=(math.pi / 2, 0, 0))
    hk = bpy.context.object; hk.name = "hanger_hook"; hk.data.materials.append(hanger_m)
    scn = bpy.context.scene
    scn.frame_set(frame); bpy.context.view_layer.update()
    pb = rig.pose.bones[bone]
    M = rig.matrix_world @ pb.matrix
    grip = M @ Vector((0, 0.065, -0.012))         # inside the fist: along the hand, toward the palm
    place = Matrix.Translation(grip - Vector((0, 0, 0.02)))
    for ob in (o, bar, hk):
        mw = place @ ob.matrix_world
        ob.parent = rig; ob.parent_type = "BONE"; ob.parent_bone = bone
        bpy.context.view_layer.update()
        ob.matrix_world = mw
    print("MUX held pins", sum(1 for v in o.data.vertices if any(g.group == pg.index and g.weight > 0.5 for g in v.groups)))
    c = _cloth(o, "pin", quality=7, bending=0.25, mass=0.2, end=end)
    c.settings.use_sewing_springs = True
    print("MUX held seams", len(seams))
    s = o.modifiers.new("Solidify", "SOLIDIFY"); s.thickness = 0.003; s.offset = 1.0
    return o, info


def collide(objs, friction=5.0, thickness=0.006):
    for o in objs:
        if not any(m.type == "COLLISION" for m in o.modifiers):
            o.modifiers.new("Collision", "COLLISION")
        o.collision.thickness_outer = thickness
        o.collision.cloth_friction = friction


def simulate(start, end):
    """Steps every frame in order so the cloth is solved and kept for the render."""
    scn = bpy.context.scene
    for f in range(start, end + 1):
        scn.frame_set(f)


def look_at(cam, loc, target):
    cam.location = loc
    d = Vector(target) - Vector(loc)
    cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
