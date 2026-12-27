"""Learned movement for Thread's Performer (Character Studio, owner 2026-12-26: "1, CMU and 2 and find and learn from
YouTube videos, all part of something you can do in the Character Studio in Thread"). Standard library only: the scene
server imports it to check requests and search the library, Blender's own Python imports it to retarget a clip onto the
Performer's MakeHuman `game_engine` skeleton, and the tests run it without Blender. docs/motion.md has the long form.

A **motion clip** ("mux.motion/1") is rig-agnostic: per frame, the world rotation of each canonical bone *from the
canonical T-pose* (quaternions w, x, y, z), the hip-joint midpoint in metres, and when each heel and toe is on the floor.

  Canonical space: Blender's world: z up, metres, the floor at z = 0; at its first frame the character faces -y with
  its left side toward +x. In the canonical T-pose the limbs point along CANON_DIR (arms straight out to the sides,
  legs straight down) and the rest stands as the skeleton stands at rest (upright, feet flat).

So a source (a BVH from the CMU library, 3D landmarks recovered from a video) only has to say how its own bones turned
from its T-pose; a target (the Performer's skeleton) only has to say how its rest pose differs from the T-pose. Every
bone's world rotation on the target at frame f is  Q_b(f) · C_b · Rrest_b,  where C_b turns the target's rest
direction of the bone onto CANON_DIR (the shortest arc: the A-pose's arms lift to the T-pose about the forward axis).

The retarget (`retarget`) then: places the pelvis so the target's hip midpoint follows the source's, scaled by leg
length; keeps every joint inside the Performer's limits (Thread's anatomy.ts: spine, neck and head ranges, knees and
elbows never bend backwards); and cleans the feet: a heel or toe the clip says is down stays where it landed (no
sliding), never sinks under the floor, and each leg reaches it by a two-bone solve that keeps the knee's own plane.
"""
import math, os, re

# ── Quaternions (w, x, y, z) and 3-vectors as tuples ──────────────────────────────────────────────────────────────


def qmul(a, b):
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return (aw * bw - ax * bx - ay * by - az * bz, aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx, aw * bz + ax * by - ay * bx + az * bw)


def qconj(q):
    return (q[0], -q[1], -q[2], -q[3])


def qnorm(q):
    n = math.sqrt(sum(c * c for c in q)) or 1.0
    return tuple(c / n for c in q)


def qrot(q, v):
    w, x, y, z = q
    vx, vy, vz = v
    # t = 2 q.xyz × v ; v' = v + w t + q.xyz × t
    tx, ty, tz = 2 * (y * vz - z * vy), 2 * (z * vx - x * vz), 2 * (x * vy - y * vx)
    return (vx + w * tx + y * tz - z * ty, vy + w * ty + z * tx - x * tz, vz + w * tz + x * ty - y * tx)


def qaxis(axis, deg):
    a = math.radians(deg) / 2
    n = vnorm(axis)
    s = math.sin(a)
    return (math.cos(a), n[0] * s, n[1] * s, n[2] * s)


def qarc(a, b):
    """The shortest rotation taking direction a onto direction b."""
    a, b = vnorm(a), vnorm(b)
    d = vdot(a, b)
    if d < -0.999999:
        axis = vcross((1, 0, 0), a)
        if vlen(axis) < 1e-6:
            axis = vcross((0, 1, 0), a)
        return qaxis(axis, 180)
    c = vcross(a, b)
    return qnorm((1 + d, c[0], c[1], c[2]))


def qslerp(a, b, u):
    d = sum(x * y for x, y in zip(a, b))
    if d < 0:
        b, d = tuple(-c for c in b), -d
    if d > 0.9995:
        return qnorm(tuple(x + (y - x) * u for x, y in zip(a, b)))
    th = math.acos(min(1.0, d))
    s = math.sin(th)
    ka, kb = math.sin((1 - u) * th) / s, math.sin(u * th) / s
    return tuple(ka * x + kb * y for x, y in zip(a, b))


def qangle(q):
    """The angle of a rotation, degrees (0..180)."""
    return math.degrees(2 * math.acos(min(1.0, abs(q[0]))))


def qfrommat(m):
    """Quaternion of a 3x3 rotation matrix given as rows."""
    (m00, m01, m02), (m10, m11, m12), (m20, m21, m22) = m
    t = m00 + m11 + m22
    if t > 0:
        s = math.sqrt(t + 1.0) * 2
        q = (0.25 * s, (m21 - m12) / s, (m02 - m20) / s, (m10 - m01) / s)
    elif m00 > m11 and m00 > m22:
        s = math.sqrt(1.0 + m00 - m11 - m22) * 2
        q = ((m21 - m12) / s, 0.25 * s, (m01 + m10) / s, (m02 + m20) / s)
    elif m11 > m22:
        s = math.sqrt(1.0 + m11 - m00 - m22) * 2
        q = ((m02 - m20) / s, (m01 + m10) / s, 0.25 * s, (m12 + m21) / s)
    else:
        s = math.sqrt(1.0 + m22 - m00 - m11) * 2
        q = ((m10 - m01) / s, (m02 + m20) / s, (m12 + m21) / s, 0.25 * s)
    return qnorm(q)


def qeuler_yxz(q):
    """(x, y, z) degrees of a rotation as three's Euler order 'YXZ' (R = Ry · Rx · Rz), the order Thread's rig uses."""
    w, x, y, z = q
    # rotation matrix entries
    m10, m11, m12 = 2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)
    m02, m22 = 2 * (x * z + w * y), 1 - 2 * (x * x + y * y)
    m00 = 1 - 2 * (y * y + z * z)
    m01 = 2 * (x * y - w * z)
    ex = math.asin(max(-1.0, min(1.0, -m12)))
    if abs(m12) < 0.9999999:
        ey, ez = math.atan2(m02, m22), math.atan2(m10, m11)
    else:
        ey, ez = math.atan2(-(2 * (x * z - w * y)), m00), 0.0
        _ = m01
    return math.degrees(ex), math.degrees(ey), math.degrees(ez)


def qfrom_euler_yxz(xd, yd, zd):
    return qmul(qmul(qaxis((0, 1, 0), yd), qaxis((1, 0, 0), xd)), qaxis((0, 0, 1), zd))


def vadd(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def vsub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def vscale(a, k):
    return (a[0] * k, a[1] * k, a[2] * k)


def vdot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def vcross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def vlen(a):
    return math.sqrt(vdot(a, a))


def vnorm(a):
    n = vlen(a)
    return (a[0] / n, a[1] / n, a[2] / n) if n > 1e-12 else (0.0, 0.0, 0.0)


def vlerp(a, b, u):
    return (a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u, a[2] + (b[2] - a[2]) * u)


# ── The canonical skeleton ───────────────────────────────────────────────────────────────────────────────────────

FORMAT = "mux.motion/1"
# The bones a clip moves, named as the Performer's game_engine skeleton names them (Unreal-mannequin style), parents
# first. Fingers are not bones of a clip (the CMU capture has none): the renderer gives the hands a relaxed curl, or
# the clip's optional `curl` (each hand's finger bend in degrees per frame) when it was learned with the hands seen.
CANON = ("pelvis", "spine_01", "spine_02", "spine_03", "neck_01", "head",
         "clavicle_l", "upperarm_l", "lowerarm_l", "hand_l", "clavicle_r", "upperarm_r", "lowerarm_r", "hand_r",
         "thigh_l", "calf_l", "foot_l", "ball_l", "thigh_r", "calf_r", "foot_r", "ball_r")
UP, DOWN, LEFT, RIGHT, FWD = (0, 0, 1), (0, 0, -1), (1, 0, 0), (-1, 0, 0), (0, -1, 0)
# A bone without a direction (None) turns from its rest pose as the source's did from its own: both skeletons stand
# upright with the feet flat at rest, so the spine keeps the target's own curve and a flat foot stays flat (an arc
# between a 27° and an 11° foot slope would tip every step toe-up). Limbs are matched by direction (A-pose → T-pose).
CANON_DIR = {"pelvis": None, "spine_01": None, "spine_02": None, "spine_03": None, "neck_01": None, "head": None,
             "clavicle_l": LEFT, "upperarm_l": LEFT, "lowerarm_l": LEFT, "hand_l": LEFT,
             "clavicle_r": RIGHT, "upperarm_r": RIGHT, "lowerarm_r": RIGHT, "hand_r": RIGHT,
             "thigh_l": DOWN, "calf_l": DOWN, "foot_l": None, "ball_l": None,
             "thigh_r": DOWN, "calf_r": DOWN, "foot_r": None, "ball_r": None}
CANON_PARENT = {"pelvis": None, "spine_01": "pelvis", "spine_02": "spine_01", "spine_03": "spine_02", "neck_01": "spine_03",
                "head": "neck_01", "clavicle_l": "spine_03", "upperarm_l": "clavicle_l", "lowerarm_l": "upperarm_l",
                "hand_l": "lowerarm_l", "clavicle_r": "spine_03", "upperarm_r": "clavicle_r", "lowerarm_r": "upperarm_r",
                "hand_r": "lowerarm_r", "thigh_l": "pelvis", "calf_l": "thigh_l", "foot_l": "calf_l", "ball_l": "foot_l",
                "thigh_r": "pelvis", "calf_r": "thigh_r", "foot_r": "calf_r", "ball_r": "foot_r"}


class BadInput(ValueError):
    pass


# ── BVH ──────────────────────────────────────────────────────────────────────────────────────────────────────────

class Bvh:
    """A parsed BVH: joints in file order (parents first), their offsets and channels, end sites, frames."""

    def __init__(self):
        self.names, self.parent, self.offset, self.channels, self.end = [], [], [], [], {}
        self.frame_time, self.frames = 0.0, []

    def index(self, name):
        return self.names.index(name)


def parse_bvh(text, max_frames=200000):
    tok = text.split()
    b = Bvh()
    i, stack, cur = 0, [], None
    if not tok or tok[0] != "HIERARCHY":
        raise BadInput("not a BVH file: it must start with HIERARCHY")
    i = 1
    pending_end = False
    while i < len(tok):
        t = tok[i]
        if t in ("ROOT", "JOINT"):
            name = tok[i + 1]
            b.names.append(name)
            b.parent.append(stack[-1] if stack else -1)
            b.offset.append((0.0, 0.0, 0.0))
            b.channels.append([])
            cur = len(b.names) - 1
            i += 2
        elif t == "End":
            pending_end = True
            i += 2  # "End Site"
        elif t == "{":
            stack.append(-2 if pending_end else cur)
            i += 1
        elif t == "}":
            stack.pop()
            pending_end = False
            cur = next((s for s in reversed(stack) if s >= 0), None)
            i += 1
        elif t == "OFFSET":
            v = tuple(float(x) for x in tok[i + 1:i + 4])
            if stack and stack[-1] == -2:
                owner = next(s for s in reversed(stack) if s >= 0)
                b.end[owner] = v
            else:
                b.offset[cur] = v
            i += 4
        elif t == "CHANNELS":
            n = int(tok[i + 1])
            b.channels[cur] = tok[i + 2:i + 2 + n]
            i += 2 + n
        elif t == "MOTION":
            i += 1
            break
        else:
            raise BadInput(f"BVH: unexpected {t!r} in the hierarchy")
    if not b.names:
        raise BadInput("BVH: no joints")
    if tok[i] != "Frames:":
        raise BadInput("BVH: no Frames: line")
    n = int(tok[i + 1])
    if tok[i + 2] != "Frame" or tok[i + 3] != "Time:":
        raise BadInput("BVH: no Frame Time: line")
    b.frame_time = float(tok[i + 4])
    i += 5
    width = sum(len(c) for c in b.channels)
    n = min(n, max_frames, (len(tok) - i) // max(width, 1))
    vals = tok[i:i + n * width]
    b.frames = [[float(x) for x in vals[k * width:(k + 1) * width]] for k in range(n)]
    return b


_AX = {"X": (1, 0, 0), "Y": (0, 1, 0), "Z": (0, 0, 1)}


def bvh_fk(b, frame):
    """World positions and rotations of every joint at one frame (BVH units and axes)."""
    pos, rot = [None] * len(b.names), [None] * len(b.names)
    k = 0
    for j, chans in enumerate(b.channels):
        q = (1.0, 0.0, 0.0, 0.0)
        t = None
        for c in chans:
            v = frame[k]
            k += 1
            if c.endswith("position"):
                t = list(t or (0.0, 0.0, 0.0))
                t["XYZ".index(c[0])] = v
            else:
                q = qmul(q, qaxis(_AX[c[0]], v))
        p = b.parent[j]
        # a joint's own translation channels place it (the root's always; Bandai Namco's Hips carries the root motion
        # under a still joint_Root); without them the hierarchy's offset does
        off = tuple(t) if t is not None else b.offset[j]
        if p < 0:
            pos[j], rot[j] = off, q
        else:
            pos[j] = vadd(pos[p], qrot(rot[p], off))
            rot[j] = qmul(rot[p], q)
    return pos, rot


# BVH (y up, the T-pose facing +z, its left toward +x) → canonical (z up, facing -y): +90° about x
Q_BVH = qaxis((1, 0, 0), 90)


def to_canon(v):
    return (v[0], -v[2], v[1])


# The CMU database as Bruce Hahne converted it (MotionBuilder names, a T-pose added as frame 0). For each canonical
# bone: the joint whose rotation it takes, and the segment (from, to) that is the bone (`*end` is the joint's end site).
CMU_MAP = {
    "pelvis": ("Hips", None, None),
    "spine_01": ("LowerBack", "LowerBack", "Spine"),
    "spine_02": ("Spine", "Spine", "Spine1"),
    "spine_03": ("Neck", "Neck", "Neck1"),
    "neck_01": ("Neck1", "Neck1", "Head"),
    "head": ("Head", "Head", "Head*end"),
    "clavicle_l": ("LeftShoulder", "LeftShoulder", "LeftArm"),
    "upperarm_l": ("LeftArm", "LeftArm", "LeftForeArm"),
    "lowerarm_l": ("LeftForeArm", "LeftForeArm", "LeftHand"),
    "hand_l": ("LeftFingerBase", "LeftFingerBase", "LeftHandIndex1"),
    "clavicle_r": ("RightShoulder", "RightShoulder", "RightArm"),
    "upperarm_r": ("RightArm", "RightArm", "RightForeArm"),
    "lowerarm_r": ("RightForeArm", "RightForeArm", "RightHand"),
    "hand_r": ("RightFingerBase", "RightFingerBase", "RightHandIndex1"),
    "thigh_l": ("LeftUpLeg", "LeftUpLeg", "LeftLeg"),
    "calf_l": ("LeftLeg", "LeftLeg", "LeftFoot"),
    "foot_l": ("LeftFoot", "LeftFoot", "LeftToeBase"),
    "ball_l": ("LeftToeBase", "LeftToeBase", "LeftToeBase*end"),
    "thigh_r": ("RightUpLeg", "RightUpLeg", "RightLeg"),
    "calf_r": ("RightLeg", "RightLeg", "RightFoot"),
    "foot_r": ("RightFoot", "RightFoot", "RightToeBase"),
    "ball_r": ("RightToeBase", "RightToeBase", "RightToeBase*end"),
}
# The CMU skeleton's length unit: the ASF files say `length 0.45` in inches, so one unit is 1/0.45 inch
CMU_UNIT_M = 0.0254 / 0.45

# Bandai Namco Research Motion Dataset 1 and 2 (three professional actors, 30 fps, centimetres). Two spine joints:
# Chest turns spine_02 and spine_03 alike. Its end sites have no length, so a hand points along its own joint's axis
# (the forearm's direction at rest). Its zero pose is not a rest (rest="mean").
BANDAI_MAP = {
    "pelvis": ("Hips", None, None),
    "spine_01": ("Spine", "Spine", "Chest"), "spine_02": ("Chest", "Chest", "Neck"), "spine_03": ("Chest", "Chest", "Neck"),
    "neck_01": ("Neck", "Neck", "Head"), "head": ("Head", None, None),
    **{f"{c}_{s}": (j + "_" + S, f and f + "_" + S, t and t + "_" + S) for s, S in (("l", "L"), ("r", "R")) for c, j, f, t in (
        ("clavicle", "Shoulder", "Shoulder", "UpperArm"), ("upperarm", "UpperArm", "UpperArm", "LowerArm"),
        ("lowerarm", "LowerArm", "LowerArm", "Hand"), ("hand", "Hand", "LowerArm", "Hand"),
        ("thigh", "UpperLeg", "UpperLeg", "LowerLeg"), ("calf", "LowerLeg", "LowerLeg", "Foot"),
        ("foot", "Foot", "Foot", "Toes"), ("ball", "Toes", None, None))},
}
# 100STYLE (Mason, Starke, Komura 2022: one performer, 100 styles, 60 fps, centimetres, a T-pose at zero facing +z)
STYLE100_MAP = {
    "pelvis": ("Hips", None, None),
    "spine_01": ("Chest2", None, None), "spine_02": ("Chest3", None, None), "spine_03": ("Chest4", None, None),
    "neck_01": ("Neck", None, None), "head": ("Head", None, None),
    **{f"{c}_{s}": (S + j, f and S + f, f and ((S + t) if t else S + f + "*end")) for s, S in (("l", "Left"), ("r", "Right")) for c, j, f, t in (
        ("clavicle", "Collar", "Collar", "Shoulder"), ("upperarm", "Shoulder", "Shoulder", "Elbow"),
        ("lowerarm", "Elbow", "Elbow", "Wrist"), ("hand", "Wrist", "Wrist", None),
        ("thigh", "Hip", "Hip", "Knee"), ("calf", "Knee", "Knee", "Ankle"),
        ("foot", "Ankle", "Ankle", "Toe"), ("ball", "Toe", None, None))},
}


def _pt(b, pos, rot, name):
    if name.endswith("*end"):
        j = b.index(name[:-4])
        return vadd(pos[j], qrot(rot[j], b.end.get(j, (0, 0, 0))))
    return pos[b.index(name)]


def _local_rots(b, frame):
    """Each joint's own rotation at one frame (its channels in order), no parents."""
    out, k = [], 0
    for chans in b.channels:
        q = (1.0, 0.0, 0.0, 0.0)
        for c in chans:
            if not c.endswith("position"):
                q = qmul(q, qaxis(_AX[c[0]], frame[k]))
            k += 1
        out.append(q)
    return out


def mean_rest(b, step=2):
    """A rest pose for a skeleton whose zero pose isn't one (Bandai Namco's bones all lie along +x at zero): each
    joint's local rotation averaged over the capture (a walk's mean is standing upright, arms down, legs straight),
    built up through the hierarchy with the offsets. → (positions, world rotations), like bvh_fk."""
    acc = [None] * len(b.names)
    for f in b.frames[::step]:
        for j, q in enumerate(_local_rots(b, f)):
            if acc[j] is None:
                acc[j] = list(q)
            else:
                sgn = 1.0 if sum(x * y for x, y in zip(acc[j], q)) >= 0 else -1.0
                acc[j] = [a + sgn * x for a, x in zip(acc[j], q)]
    loc = [qnorm(tuple(a)) for a in acc]
    pos, rot = [None] * len(b.names), [None] * len(b.names)
    for j in range(len(b.names)):
        p = b.parent[j]
        if p < 0:
            pos[j], rot[j] = b.offset[j], loc[j]
        else:
            pos[j] = vadd(pos[p], qrot(rot[p], b.offset[j]))
            rot[j] = qmul(rot[p], loc[j])
    return pos, rot


def clip_from_bvh(b, mapping=None, unit_m=CMU_UNIT_M, fps=24, start_s=None, end_s=None, skip_first=True, meta=None, rate=1.0,
                  rest="zero", rest_pose=None, rest_bvh=None):
    """A motion clip from a BVH: its frames resampled to `fps` (from `start_s` to `end_s`, seconds of the source), each
    canonical bone's world rotation from the skeleton's own rest (every channel zero: the CMU skeleton as the ASF built
    it, standing upright) carried onto the canonical T-pose. `skip_first` drops the T-pose Bruce Hahne added as frame 0
    (its neck and head are tilted 16° forward on purpose, a rest that would leave every head looking up). `rate` plays
    the capture faster (> 1) or slower; the clip's frames are still `fps` a second. `rest` "mean" takes the rest from
    the capture's mean pose (mean_rest) and turns the source about the vertical so that rest faces -y; the hips, the
    legs and the feet are read from the joints the mapping gives thigh, calf, foot and ball. `rest_pose` (positions,
    world rotations, as mean_rest returns) gives the rest from another take of the same skeleton: a take that turns
    has no upright mean (its hips' mean yaw would tilt every bone), so turns borrow a straight walk's."""
    mapping = mapping or CMU_MAP
    missing = sorted({j for v in mapping.values() for j in v if j and j.split("*")[0] not in b.names})
    if missing:
        raise BadInput("BVH: joints the mapping needs are missing: " + ", ".join(missing))
    src_fps = 1.0 / b.frame_time if b.frame_time > 0 else 120.0
    # the T-pose: each bone's correction from canonical to the source's own rest direction
    if rest_pose is not None:
        p0, r0 = rest_pose
    elif rest == "mean":
        # a capture that turns averages to a twisted pose (its root's mean yaw against its legs'), so a turning clip
        # takes its rest from a straight walk on the same skeleton (rest_bvh, or rest_pose already read)
        p0, r0 = mean_rest(rest_bvh or b)
    else:
        p0, r0 = bvh_fk(b, [0.0] * sum(len(c) for c in b.channels))
    QS = Q_BVH
    J = {k: mapping[k][0] for k in ("thigh_l", "calf_l", "foot_l", "ball_l", "thigh_r", "calf_r", "foot_r", "ball_r")}
    if rest == "mean" or rest_pose is not None:   # turn the source so that its rest faces -y (its left +x)
        left = qrot(QS, vsub(p0[b.index(J["thigh_l"])], p0[b.index(J["thigh_r"])]))
        fwd = vcross(left, (0.0, 0.0, 1.0))
        QS = qmul(qaxis((0, 0, 1), math.degrees(math.atan2(fwd[0], -fwd[1]))), QS)
    canon = lambda v: qrot(QS, v)  # noqa: E731
    corr, rest_inv = {}, {}
    for bone, (rj, fr, to) in mapping.items():
        j = b.index(rj)
        rest_inv[bone] = qconj(qmul(QS, r0[j]))
        if CANON_DIR[bone] is None:
            corr[bone] = (1.0, 0.0, 0.0, 0.0)
        else:
            d = canon(vsub(_pt(b, p0, r0, to), _pt(b, p0, r0, fr)))
            corr[bone] = qarc(CANON_DIR[bone], d)
    first = 1 if skip_first and len(b.frames) > 1 else 0  # the added T-pose is not part of the motion
    total = (len(b.frames) - first) / src_fps
    s0 = max(0.0, start_s or 0.0)
    s1 = min(total, end_s if end_s is not None else total)
    if s1 - s0 < 1.0 / fps:
        raise BadInput(f"the clip's window ({s0:.2f}–{s1:.2f} s) is empty")
    if not 0.5 <= rate <= 2.0:
        raise BadInput("rate must be from 0.5 to 2")
    n = int(math.floor((s1 - s0) * fps / rate + 1e-3))
    ll, lf = b.index(J["calf_l"]), b.index(J["foot_l"])
    leg = (vlen(b.offset[ll]) + vlen(b.offset[lf])) * unit_m
    hips, rots = [], {k: [] for k in mapping}
    heel = {"l": [], "r": []}
    toe = {"l": [], "r": []}
    cache = {}

    def frame_at(t):
        x = first + t * src_fps
        k = min(int(x), len(b.frames) - 1)
        u = x - k
        k2 = min(k + 1, len(b.frames) - 1)
        for kk in (k, k2):
            if kk not in cache:
                cache[kk] = bvh_fk(b, b.frames[kk])
        return cache[k], cache[k2], u

    for f in range(n):
        (pa, ra), (pb, rb), u = frame_at(s0 + f * rate / fps)
        for bone, (rj, _, _) in mapping.items():
            j = b.index(rj)
            qa, qb = qmul(QS, ra[j]), qmul(QS, rb[j])
            q = qslerp(qa, qb, u)
            rots[bone].append(qnorm(qmul(qmul(q, rest_inv[bone]), corr[bone])))
        mid = lambda P, R: vscale(vadd(canon(_pt(b, P, R, J["thigh_l"])), canon(_pt(b, P, R, J["thigh_r"]))), 0.5 * unit_m)  # noqa: E731
        hips.append(vlerp(mid(pa, ra), mid(pb, rb), u))
        for s in ("l", "r"):
            hp = lambda P, R: vscale(canon(_pt(b, P, R, J["foot_" + s])), unit_m)  # noqa: E731
            tp = lambda P, R: vscale(canon(_pt(b, P, R, J["ball_" + s])), unit_m)  # noqa: E731
            heel[s].append(vlerp(hp(pa, ra), hp(pb, rb), u))
            toe[s].append(vlerp(tp(pa, ra), tp(pb, rb), u))
        if len(cache) > 8:
            for kk in sorted(cache)[:-4]:
                del cache[kk]
    clip = {"format": FORMAT, "fps": fps, "frames": n, "leg_m": round(leg, 4), "hips": hips, "rot": rots,
            "feet": {"heel_l": heel["l"], "toe_l": toe["l"], "heel_r": heel["r"], "toe_r": toe["r"]}}
    if meta:
        clip.update(meta)
    ground(clip)
    clip["contacts"] = contacts(clip)
    return clip


# ── 3D landmarks from a video (MediaPipe Pose Landmarker's world landmarks) ─────────────────────────────────────
# 33 points a frame in metres about the hips' middle: x to the picture's right, y down, z away from the camera. A person
# facing the camera has their left on the picture's right, so canonical (x left, -y forward = toward the camera, z up)
# is (x, z, -y).
MP = {"nose": 0, "ear_l": 7, "ear_r": 8, "shoulder_l": 11, "shoulder_r": 12, "elbow_l": 13, "elbow_r": 14,
      "wrist_l": 15, "wrist_r": 16, "pinky_l": 17, "pinky_r": 18, "index_l": 19, "index_r": 20, "hip_l": 23, "hip_r": 24,
      "knee_l": 25, "knee_r": 26, "ankle_l": 27, "ankle_r": 28, "heel_l": 29, "heel_r": 30, "toe_l": 31, "toe_r": 32}


def mp_to_canon(p):
    return (p[0], p[2], -p[1])


def smooth_track(pts, k):
    """A centred moving average over 2k+1 frames (k = 0: unchanged), per coordinate."""
    if k <= 0:
        return list(pts)
    n = len(pts)
    out = []
    for i in range(n):
        a, b = max(0, i - k), min(n, i + k + 1)
        m = b - a
        out.append(tuple(sum(p[c] for p in pts[a:b]) / m for c in range(3)))
    return out


def frame_quat(left, up_hint):
    """The rotation taking the canonical frame (x left, z up, -y forward) to the frame with this left and (roughly) up."""
    x = vnorm(left)
    z = vnorm(vsub(up_hint, vscale(x, vdot(up_hint, x))))
    y = vcross(z, x)          # canonical y (backward) = z × x
    return qfrommat([[x[0], y[0], z[0]], [x[1], y[1], z[1]], [x[2], y[2], z[2]]])


# The chains whose depth is rebuilt from bone length (parent first)
DEPTH_CHAINS = [("hip_{s}", "knee_{s}"), ("knee_{s}", "ankle_{s}"), ("ankle_{s}", "heel_{s}"), ("ankle_{s}", "toe_{s}"),
                ("shoulder_{s}", "elbow_{s}"), ("elbow_{s}", "wrist_{s}"), ("wrist_{s}", "index_{s}"), ("wrist_{s}", "pinky_{s}")]


def fix_depth(tracks, q=0.95):
    """A monocular model sees across the picture well and along the camera's axis badly: seen from the front, a leg
    swinging forward comes out a third as long as it is. Each limb bone keeps its length (its 95th-percentile length
    over the clip, when it lay across the picture) by rebuilding its depth (canonical y, toward the camera) from its
    length and its reliable across and up components; the model's own depth gives only the sign. Off by default: on
    the test renders the model's depth sign was wrong often enough (elbows thrown out, legs splayed) that rebuilding
    the depth made the walk worse (docs/motion.md)."""
    n = len(tracks["hip_l"])
    for s in "lr":
        for a, b in DEPTH_CHAINS:
            a, b = a.format(s=s), b.format(s=s)
            old_a = tracks.get("_orig_" + a, tracks[a])
            lens = sorted(vlen(vsub(tracks[b][i], old_a[i])) for i in range(n))
            L = lens[min(n - 1, int(n * q))]
            tracks["_orig_" + b] = list(tracks[b])
            out = []
            for i in range(n):
                d = vsub(tracks[b][i], old_a[i])
                across = d[0] * d[0] + d[2] * d[2]
                dy = math.copysign(math.sqrt(L * L - across), d[1]) if across < L * L else d[1]
                out.append(vadd(tracks[a][i], (d[0], dy, d[2])))
            tracks[b] = out
    for k in [k for k in tracks if k.startswith("_orig_")]:
        del tracks[k]


def clip_from_landmarks(frames, src_fps, fps=24, smooth=None, meta=None, depth_fix=False):
    """A motion clip from per-frame world landmarks ([[x, y, z] × 33] or None where no person was found).

    The hips' path is not in world landmarks (they are about the hips), so it is walked from the feet: the lower foot is
    the one standing, it stays where it is, and the hips move by what it moved relative to them. Limbs are matched by
    direction with the twist carried from the parent (parallel transport); the pelvis, chest and head take frames from
    the hips' and shoulders' lines and the ears and nose; the spine shares the chest's turn over its three bones."""
    if not frames or src_fps <= 0:
        raise BadInput("no frames")
    # fill gaps (no person found) from the nearest frame with one
    good = [i for i, f in enumerate(frames) if f]
    if len(good) < 2:
        raise BadInput("no person was found in the video")
    if len(good) < 0.6 * len(frames):
        raise BadInput(f"a person was found in only {len(good)} of {len(frames)} frames")
    filled = []
    for i, f in enumerate(frames):
        if f:
            filled.append(f)
        else:
            j = min(good, key=lambda g: abs(g - i))
            filled.append(frames[j])
    k = smooth if smooth is not None else max(1, int(round(src_fps / 15)))
    tracks = {name: smooth_track([mp_to_canon(f[i]) for f in filled], k) for name, i in MP.items()}
    n_src = len(filled)
    if depth_fix:
        fix_depth(tracks)
    n = max(2, int(math.floor((n_src - 1) / src_fps * fps + 1e-3)) + 1)

    def at(name, t):
        x = t * src_fps
        i = min(int(x), n_src - 1)
        j = min(i + 1, n_src - 1)
        return vlerp(tracks[name][i], tracks[name][j], x - i)

    med = lambda xs: sorted(xs)[len(xs) // 2]  # noqa: E731
    leg = med([vlen(vsub(tracks["knee_l"][i], tracks["hip_l"][i])) + vlen(vsub(tracks["ankle_l"][i], tracks["knee_l"][i])) for i in range(n_src)])
    rot = {b: [] for b in CANON}
    rel_heel = {"l": [], "r": []}
    rel_toe = {"l": [], "r": []}
    for f in range(n):
        t = f / fps
        P = {name: at(name, t) for name in MP}
        hip_mid = vscale(vadd(P["hip_l"], P["hip_r"]), 0.5)
        sh_mid = vscale(vadd(P["shoulder_l"], P["shoulder_r"]), 0.5)
        q_pel = frame_quat(vsub(P["hip_l"], P["hip_r"]), (0, 0, 1))
        q_chest = frame_quat(vsub(P["shoulder_l"], P["shoulder_r"]), vsub(sh_mid, hip_mid))
        ear_mid = vscale(vadd(P["ear_l"], P["ear_r"]), 0.5)
        q_head = frame_quat(vsub(P["ear_l"], P["ear_r"]), vsub(ear_mid, sh_mid))
        Q = {"pelvis": q_pel, "spine_01": qslerp(q_pel, q_chest, 1 / 3), "spine_02": qslerp(q_pel, q_chest, 2 / 3),
             "spine_03": q_chest, "head": q_head, "neck_01": qslerp(q_chest, q_head, 0.5)}
        seg = {"thigh": ("hip", "knee"), "calf": ("knee", "ankle"), "upperarm": ("shoulder", "elbow"), "lowerarm": ("elbow", "wrist")}
        for s in "lr":
            chain = [("clavicle", "spine_03", (sh_mid, P[f"shoulder_{s}"])),
                     ("upperarm", None, None), ("lowerarm", None, None),
                     ("hand", None, (P[f"wrist_{s}"], vscale(vadd(P[f"index_{s}"], P[f"pinky_{s}"]), 0.5))),
                     ("thigh", "pelvis", None), ("calf", None, None)]
            for bone, parent, ends in chain:
                b = f"{bone}_{s}"
                par = parent or CANON_PARENT[b]
                a, c = ends if ends else (P[f"{seg[bone][0]}_{s}"], P[f"{seg[bone][1]}_{s}"])
                d = vsub(c, a)
                qp = Q[par]
                Q[b] = qnorm(qmul(qarc(qrot(qp, CANON_DIR[b]), d), qp))
            # the foot: from the heel to the toe, turned from the canonical flat foot (forward), no twist
            fd = vsub(P[f"toe_{s}"], P[f"heel_{s}"])
            Q[f"foot_{s}"] = qarc(FWD, fd)
            Q[f"ball_{s}"] = Q[f"foot_{s}"]
            rel_heel[s].append(vsub(P[f"ankle_{s}"], hip_mid))
            rel_toe[s].append(vsub(P[f"toe_{s}"], hip_mid))
        for b in CANON:
            rot[b].append(Q[b])
    # the hips' path, walked from the standing foot: the one whose ankle or toe is nearer its own lowest (the toe stays
    # down while the heel lifts); it changes only when the other is clearly lower. What it moved relative to the hips,
    # the hips moved the other way.
    lo_a = min(min(p[2] for p in rel_heel[s]) for s in "lr")
    lo_t = min(min(p[2] for p in rel_toe[s]) for s in "lr")
    low = lambda s, f: min(rel_heel[s][f][2] - lo_a, rel_toe[s][f][2] - lo_t)  # noqa: E731
    stand = "l" if low("l", 0) < low("r", 0) else "r"
    hips = [(0.0, 0.0, -lo_a)]
    for f in range(1, n):
        other = "r" if stand == "l" else "l"
        if low(other, f) < low(stand, f) - 0.01:
            stand = other
        pt = rel_heel if rel_heel[stand][f][2] - lo_a <= rel_toe[stand][f][2] - lo_t else rel_toe
        d = vsub(pt[stand][f], pt[stand][f - 1])
        h = hips[-1]
        hips.append((h[0] - d[0], h[1] - d[1], -lo_a))
    # the hips' height: over the floor by what the lowest point of the feet says, smoothed
    zs = [-min(rel_heel["l"][f][2] - lo_a, rel_heel["r"][f][2] - lo_a, rel_toe["l"][f][2] - lo_t, rel_toe["r"][f][2] - lo_t) - lo_a for f in range(n)]
    zs = [p[0] for p in smooth_track([(z, 0, 0) for z in zs], 2)]
    hips = [(h[0], h[1], z) for h, z in zip(hips, zs)]
    feet = {f"heel_{s}": [vadd(hips[i], rel_heel[s][i]) for i in range(n)] for s in "lr"}
    feet.update({f"toe_{s}": [vadd(hips[i], rel_toe[s][i]) for i in range(n)] for s in "lr"})
    clip = {"format": FORMAT, "fps": fps, "frames": n, "leg_m": round(min(1.3, max(0.45, leg)), 4), "hips": hips, "rot": rot, "feet": feet}
    if meta:
        clip.update(meta)
    ground(clip)
    clip["contacts"] = contacts(clip)
    return clip


# ── Cleaning a clip ──────────────────────────────────────────────────────────────────────────────────────────────

def ground(clip):
    """Put the floor at z = 0: the lowest the ankles and toes go (their 2nd percentile, so a glitch frame doesn't)."""
    zs = sorted(p[2] for k, ps in clip["feet"].items() for p in ps)
    if not zs:
        return clip
    floor = zs[int(len(zs) * 0.02)]
    heel_rest = sorted(p[2] for k in ("heel_l", "heel_r") for p in clip["feet"][k])
    # the ankle sits above the floor by its own height; the toe base touches it
    toe_floor = sorted(p[2] for k in ("toe_l", "toe_r") for p in clip["feet"][k])
    floor = toe_floor[int(len(toe_floor) * 0.02)] if toe_floor else floor
    clip["ankle_h"] = round(heel_rest[int(len(heel_rest) * 0.05)] - floor, 4) if heel_rest else 0.08
    down = lambda p: (p[0], p[1], p[2] - floor)  # noqa: E731
    clip["hips"] = [down(p) for p in clip["hips"]]
    clip["feet"] = {k: [down(p) for p in ps] for k, ps in clip["feet"].items()}
    return clip


def _runs(flags):
    out, start = [], None
    for i, f in enumerate(list(flags) + [0]):
        if f and start is None:
            start = i
        elif not f and start is not None:
            out.append((start, i))
            start = None
    return out


def tidy(flags, min_on=3, min_off=2):
    """Contacts without flicker: gaps shorter than `min_off` frames filled, contacts shorter than `min_on` dropped."""
    f = list(flags)
    for a, b in _runs([1 - x for x in f]):
        if 0 < a and b < len(f) and b - a < min_off:
            for i in range(a, b):
                f[i] = 1
    for a, b in _runs(f):
        if b - a < min_on:
            for i in range(a, b):
                f[i] = 0
    return f


def contacts(clip, height=None, speed=0.35):
    """When each heel (ankle) and toe is on the floor: low (within `height` of where it stands) and slow (under
    `speed` m/s across the floor). Returned as strings of 0/1, one per frame."""
    fps = clip["fps"]
    ah = clip.get("ankle_h", 0.08)
    out = {}
    for k, ps in clip["feet"].items():
        rest = ah if k.startswith("heel") else 0.0
        h = height if height is not None else 0.045 * clip.get("leg_m", 0.85) / 0.85
        flags = []
        for i, p in enumerate(ps):
            a, b = ps[max(0, i - 1)], ps[min(len(ps) - 1, i + 1)]
            dt = (min(len(ps) - 1, i + 1) - max(0, i - 1)) / fps or 1
            v = math.hypot(b[0] - a[0], b[1] - a[1]) / dt
            flags.append(1 if p[2] - rest < h and v < speed else 0)
        out[k] = "".join(str(x) for x in tidy(flags))
    return out


def heading(clip, a=0, b=None):
    """The direction the hips travel from frame a to b, as an angle about z (0 = toward -y), degrees."""
    hp = clip["hips"]
    b = len(hp) - 1 if b is None else b
    d = vsub(hp[b], hp[a])
    return math.degrees(math.atan2(d[0], -d[1]))


def turn(clip, deg, origin=True):
    """Turn the whole clip about z by `deg` (and move its first hips over x = y = 0 if `origin`)."""
    q = qaxis(UP, deg)
    o = clip["hips"][0] if origin else (0, 0, 0)
    mv = lambda p: vadd(qrot(q, (p[0] - o[0], p[1] - o[1], 0)), (0, 0, p[2]))  # noqa: E731
    clip["hips"] = [mv(p) for p in clip["hips"]]
    clip["feet"] = {k: [mv(p) for p in ps] for k, ps in clip["feet"].items()}
    clip["rot"] = {k: [qmul(q, r) for r in rs] for k, rs in clip["rot"].items()}
    return clip


def gaze_off(clip, a, b):
    """How far, on average (degrees), the face looks away from where the hips travel between frames a and b: a model
    on a runway looks ahead, a walker looking around doesn't."""
    rot = clip["rot"].get("head")
    if not rot:
        return 0.0
    hd = heading(clip, a, b - 1)
    travel = qrot(qaxis(UP, hd), FWD)
    tot = 0.0
    for i in range(a, b):
        face = qrot(tuple(rot[i]), FWD)
        tot += math.degrees(math.acos(max(-1.0, min(1.0, vdot(vnorm(face), travel)))))
    return tot / max(1, b - a)


def walk_window(clip, seconds, min_speed=0.5, max_bend=25.0, gaze=0.01):
    """The stretch of `seconds` (or the longest under it) where the hips travel straightest (a walk across a capture
    floor turns at its ends) and, by `gaze` per degree, the face looks where it goes. Returns (first frame, end frame)."""
    fps, hp = clip["fps"], clip["hips"]
    n = len(hp)
    want = max(2, int(round(seconds * fps)))
    best = None
    for length in range(min(want, n), max(fps, 2) - 1, -max(1, fps // 4)):
        for a in range(0, n - length + 1, max(1, fps // 8)):
            b = a + length - 1
            dist = math.hypot(hp[b][0] - hp[a][0], hp[b][1] - hp[a][1])
            path = sum(math.hypot(hp[i + 1][0] - hp[i][0], hp[i + 1][1] - hp[i][1]) for i in range(a, b))
            sp = dist / (length / fps)
            if sp < min_speed or path <= 0:
                continue
            # how far the heading wanders inside the window
            h0 = heading(clip, a, b)
            q = length // 4
            bend = max(abs(((heading(clip, a + k * q, min(b, a + (k + 1) * q)) - h0) + 180) % 360 - 180) for k in range(4)) if q >= 2 else 0
            if bend > max_bend:
                continue
            score = dist / path - (gaze * gaze_off(clip, a, b + 1) if gaze else 0.0)
            if best is None or score > best[0] + 1e-3:
                best = (score, a, b + 1)
        if best:
            return best[1], best[2]
    return 0, n


def cut(clip, a, b):
    out = dict(clip)
    out["frames"] = b - a
    out["hips"] = clip["hips"][a:b]
    out["rot"] = {k: v[a:b] for k, v in clip["rot"].items()}
    out["feet"] = {k: v[a:b] for k, v in clip["feet"].items()}
    out["contacts"] = {k: v[a:b] for k, v in clip.get("contacts", {}).items()}
    if "curl" in clip:
        out["curl"] = {k: v[a:b] for k, v in clip["curl"].items()}
    return out


def facing_walk(clip, seconds):
    """The straightest walking stretch of a clip, turned to walk toward -y from x = y = 0 (toward render_walk's camera)."""
    a, b = walk_window(clip, seconds)
    c = cut(clip, a, b)
    return turn(c, -heading(c)), (a, b)


# ── The clip as JSON (compact) ───────────────────────────────────────────────────────────────────────────────────

def pack(clip, digits=4):
    r = lambda xs: [round(x, digits) for x in xs]  # noqa: E731
    out = {k: v for k, v in clip.items() if k not in ("hips", "rot", "feet")}
    out["hips"] = [r(p) for p in clip["hips"]]
    out["rot"] = {k: [r(q) for q in v] for k, v in clip["rot"].items()}
    out["feet"] = {k: [r(p) for p in v] for k, v in clip["feet"].items()}
    return out


def check_clip(c, where="motion"):
    """A clip as JSON (from the library or a learned job) checked strictly; raises BadInput naming the field."""
    if not isinstance(c, dict):
        raise BadInput(f"{where} must be an object")
    if c.get("format") != FORMAT:
        raise BadInput(f"{where}.format must be {FORMAT!r}")
    fps = c.get("fps")
    if isinstance(fps, bool) or not isinstance(fps, int) or not 12 <= fps <= 60:
        raise BadInput(f"{where}.fps must be a whole number from 12 to 60")
    n = c.get("frames")
    if isinstance(n, bool) or not isinstance(n, int) or not 2 <= n <= 60 * 120:
        raise BadInput(f"{where}.frames must be a whole number from 2 to 7200")
    leg = c.get("leg_m")
    if isinstance(leg, bool) or not isinstance(leg, (int, float)) or not 0.4 <= leg <= 1.4:
        raise BadInput(f"{where}.leg_m must be a leg length in metres from 0.4 to 1.4")
    hp = c.get("hips")
    if not isinstance(hp, list) or len(hp) != n or not all(isinstance(p, list) and len(p) == 3 and all(_finite(x) for x in p) for p in hp):
        raise BadInput(f"{where}.hips must be {n} points [x, y, z] in metres")
    rot = c.get("rot")
    if not isinstance(rot, dict) or not rot:
        raise BadInput(f"{where}.rot must name bones")
    for k, qs in rot.items():
        if k not in CANON:
            raise BadInput(f"{where}.rot.{k} is not a bone: one of {', '.join(CANON)}")
        if not isinstance(qs, list) or len(qs) != n:
            raise BadInput(f"{where}.rot.{k} must have {n} quaternions")
        for i, q in enumerate(qs):
            if not isinstance(q, list) or len(q) != 4 or not all(_finite(x) for x in q) or abs(sum(x * x for x in q) - 1) > 0.02:
                raise BadInput(f"{where}.rot.{k}[{i}] must be a unit quaternion [w, x, y, z]")
    for k, v in (c.get("contacts") or {}).items():
        if k not in ("heel_l", "toe_l", "heel_r", "toe_r"):
            raise BadInput(f"{where}.contacts.{k} is not heel_l, toe_l, heel_r or toe_r")
        if not isinstance(v, str) or len(v) != n or set(v) - {"0", "1"}:
            raise BadInput(f"{where}.contacts.{k} must be {n} characters of 0 and 1")
    fsh = c.get("foot_shift")   # optional (walk_path): where each foot goes beyond where its leg puts it, metres
    if fsh is not None:
        if not isinstance(fsh, dict) or set(fsh) - {"l", "r"}:
            raise BadInput(f"{where}.foot_shift must be {{l, r}}")
        for k, v in fsh.items():
            if not isinstance(v, list) or len(v) != n or not all(isinstance(p, list) and len(p) == 2 and all(_finite(x) and abs(x) < 1.5 for x in p) for p in v):
                raise BadInput(f"{where}.foot_shift.{k} must be {n} [dx, dy] in metres")
    cu = c.get("curl")   # optional (a clip learned with the hands seen): each finger joint's bend, degrees per frame
    if cu is not None:
        if not isinstance(cu, dict) or set(cu) - {"l", "r"}:
            raise BadInput(f"{where}.curl must be {{l, r}}: each hand's finger bend in degrees per frame")
        for k, v in cu.items():
            if not isinstance(v, list) or len(v) != n or not all(_finite(x) and 0 <= x <= 90 for x in v):
                raise BadInput(f"{where}.curl.{k} must be {n} numbers of degrees from 0 to 90")
    return c


def _finite(x):
    return not isinstance(x, bool) and isinstance(x, (int, float)) and math.isfinite(x)


# ── Onto a target skeleton ───────────────────────────────────────────────────────────────────────────────────────
# A target is its rest pose: {bone: {"parent": name|None, "head": [x,y,z], "tail": [x,y,z], "matrix": 3x3 rows}} in
# world space (the armature at the origin, unscaled), as Blender gives bone.head_local / tail_local / matrix_local.

# The Performer's limits (Thread app/src/sets/performer/anatomy.ts, JOINT_LIMITS and LIMB_LIMITS), degrees in the
# character's own axes at rest (x to its left, y up, z forward), Euler YXZ.
JOINT_LIMITS = {
    "spine_01": {"x": (-8, 26), "y": (-12, 12), "z": (-11, 11)},
    "spine_02": {"x": (-8, 27), "y": (-15, 15), "z": (-12, 12)},
    "spine_03": {"x": (-9, 27), "y": (-18, 18), "z": (-12, 12)},
    "neck_01": {"x": (-25, 30), "y": (-40, 40), "z": (-20, 20)},
    "head": {"x": (-25, 30), "y": (-40, 40), "z": (-20, 20)},
}
KNEE_MAX, ELBOW_MAX = 140.0, 150.0
# character axes (three: x left, y up, z forward) ↔ canonical (x left, z up, -y forward)
Q_CHAR = qaxis((1, 0, 0), -90)   # canonical vector → character vector


def soft_clamp(v, lo, hi, soft=0.1):
    """Thread's softClamp: unchanged until the last 10 % of the range, then eased into the stop (never past it)."""
    m = (hi - lo) * soft
    if not m > 0:
        return min(hi, max(lo, v))
    if v > hi - m:
        return hi - m + m * math.tanh((v - (hi - m)) / m)
    if v < lo + m:
        return lo + m - m * math.tanh((lo + m - v) / m)
    return v


def limit_joint(bone, q_rel_canon):
    """A bone's rotation relative to its parent (in canonical axes, from rest) held to the Performer's range."""
    lim = JOINT_LIMITS.get(bone)
    if not lim:
        return q_rel_canon, False
    qc = qmul(qmul(Q_CHAR, q_rel_canon), qconj(Q_CHAR))
    x, y, z = qeuler_yxz(qc)
    x2, y2, z2 = soft_clamp(x, *lim["x"]), soft_clamp(y, *lim["y"]), soft_clamp(z, *lim["z"])
    if abs(x2 - x) + abs(y2 - y) + abs(z2 - z) < 1e-6:
        return q_rel_canon, False
    q2 = qfrom_euler_yxz(x2, y2, z2)
    return qmul(qmul(qconj(Q_CHAR), q2), Q_CHAR), True


class Target:
    def __init__(self, rest):
        self.rest = rest
        self.order = []
        seen = set()

        def visit(n):
            if n in seen:
                return
            p = rest[n]["parent"]
            if p:
                visit(p)
            seen.add(n)
            self.order.append(n)
        for n in rest:
            visit(n)
        self.R = {n: qfrommat(b["matrix"]) for n, b in rest.items()}
        self.head = {n: tuple(b["head"]) for n, b in rest.items()}
        self.tail = {n: tuple(b["tail"]) for n, b in rest.items()}
        self.corr = {}
        for n in CANON:
            if n not in rest:
                continue
            d = CANON_DIR[n]
            self.corr[n] = (1.0, 0.0, 0.0, 0.0) if d is None else qarc(vsub(self.tail[n], self.head[n]), d)
        self.L = lambda n: vlen(vsub(self.tail[n], self.head[n]))
        self.leg = vlen(vsub(self.head["calf_l"], self.head["thigh_l"])) + vlen(vsub(self.head["foot_l"], self.head["calf_l"]))
        self.hipmid = vscale(vadd(self.head["thigh_l"], self.head["thigh_r"]), 0.5)
        self.ankle_h = (self.head["foot_l"][2] + self.head["foot_r"][2]) / 2
        self.ball_h = (self.head["ball_l"][2] + self.head["ball_r"][2]) / 2  # the toe joint over the floor, standing

    def fk(self, W, pelvis_head):
        """World heads of every bone from world rotations W (every bone) and the pelvis's head."""
        H = {}
        for n in self.order:
            p = self.rest[n]["parent"]
            if p is None:
                H[n] = self.head[n]
            elif n == "pelvis":
                H[n] = pelvis_head
            else:
                off = qrot(qconj(self.R[p]), vsub(self.head[n], self.head[p]))
                H[n] = vadd(H[p], qrot(W[p], off))
        return H

    def tip(self, W, H, n):
        return vadd(H[n], qrot(W[n], qrot(qconj(self.R[n]), vsub(self.tail[n], self.head[n]))))


def _fill(t, W):
    """World rotations for the bones a clip doesn't move: they keep their rest pose under their parents."""
    for n in t.order:
        if n in W:
            continue
        p = t.rest[n]["parent"]
        W[n] = t.R[n] if p is None else qmul(W[p], qmul(qconj(t.R[p]), t.R[n]))
    return W


def finger_curl(t, W, deg=12.0):
    """A relaxed hand: each finger joint bends a little toward the palm (the capture has no fingers). `deg` is one bend
    for both hands or (left, right)."""
    dl, dr = deg if isinstance(deg, (tuple, list)) else (deg, deg)
    for n in t.order:
        if re.match(r"(index|middle|ring|pinky)_0[123]_[lr]$", n):
            deg = dl if n.endswith("_l") else dr
            p = t.rest[n]["parent"]
            # curl about the axis across the hand: the bone's own x at rest (MakeHuman fingers' x runs across the palm)
            axis_rest = qrot(t.R[n], (1, 0, 0))
            rel = qmul(qconj(t.R[p]), t.R[n])
            delta_world_rest = qaxis(axis_rest, deg)
            W[n] = qmul(W[p], qmul(rel, qmul(qconj(t.R[n]), qmul(delta_world_rest, t.R[n]))))
    return W


def two_bone(hip, knee, ankle, target, a, b, pole, max_bend=KNEE_MAX):
    """A new knee for the ankle to reach `target`: the knee stays on the side of `pole` (its own plane), the bend inside
    0..max_bend (never backwards). Returns (knee, ankle) as reached."""
    d = vsub(target, hip)
    dist = vlen(d)
    dn = vnorm(d) if dist > 1e-9 else (0, 0, -1)
    far = (a + b) * 0.9995
    near = math.sqrt(max(1e-12, a * a + b * b - 2 * a * b * math.cos(math.radians(180 - max_bend))))
    dist = min(far, max(near, dist))
    cos_a = max(-1.0, min(1.0, (a * a + dist * dist - b * b) / (2 * a * dist)))
    side = vsub(pole, vscale(dn, vdot(pole, dn)))
    if vlen(side) < 1e-9:
        side = vsub((0, -1, 0), vscale(dn, dn[1] * -1))
    side = vnorm(side)
    k = vadd(hip, vadd(vscale(dn, cos_a * a), vscale(side, math.sqrt(max(0.0, 1 - cos_a * cos_a)) * a)))
    return k, vadd(hip, vscale(dn, dist))


def knees_apart(t, frames, notes, gap=0.12, smooth=2):
    """No knee knocking: where the knees' centres come closer than `gap`, each leg turns about its own hip-to-ankle line
    (the ankle stays where it is, the foot keeps its world rotation) to carry its knee out by half the shortfall."""
    n = len(frames)
    need = []
    for fr in frames:
        h = t.fk(fr["rot"], fr["pelvis"])
        need.append(max(0.0, gap - vlen(vsub(h["calf_l"], h["calf_r"]))))
    need = [max(need[max(0, i - smooth):i + smooth + 1]) for i in range(n)]
    worst = 0.0
    for i, fr in enumerate(frames):
        if need[i] <= 1e-4:
            continue
        W = fr["rot"]
        h = t.fk(W, fr["pelvis"])
        for side, other in (("l", "r"), ("r", "l")):
            hip, knee, ank = h[f"thigh_{side}"], h[f"calf_{side}"], h[f"foot_{side}"]
            axis = vnorm(vsub(ank, hip))
            rel = vsub(knee, hip)
            r = vlen(vsub(rel, vscale(axis, vdot(rel, axis))))
            if r < 0.01:
                continue
            ang = math.degrees(min(0.5, need[i] / 2 / r))
            best = None
            for sg in (1, -1):
                q = qaxis(axis, sg * ang)
                k2 = vadd(hip, qrot(q, rel))
                d = vlen(vsub(k2, h[f"calf_{other}"]))
                if best is None or d > best[0]:
                    best = (d, q)
            q = best[1]
            W[f"thigh_{side}"] = qnorm(qmul(q, W[f"thigh_{side}"]))
            W[f"calf_{side}"] = qnorm(qmul(q, W[f"calf_{side}"]))
        worst = max(worst, need[i])
    notes["knees_apart_cm"] = round(100 * worst, 1)


def retarget(clip, rest, feet=True, limits=True, fingers=True, arms=True, lift=0.0, relax=True, human=True, seed=0,
             sole=None, knee_gap=0.0, hang=None, skirt=0.0):
    """The clip on a target skeleton: per frame {"rot": {bone: world quaternion}, "pelvis": head}, plus notes on what
    was changed (frames with a joint held to its limit, centimetres of foot sliding removed). `sole`: the body's own
    sole points at rest, {"l"|"r": [(bone, (x, y, z)), ...]} (render_path reads them off the mesh); without it six points
    placed from the rest joints stand in."""
    t = Target(rest)
    t.sole = sole
    n = clip["frames"]
    s = t.leg / clip["leg_m"]
    rot = clip["rot"]
    con = clip.get("contacts") or {}
    notes = {"scale": round(s, 4), "held": 0, "slide_cm": 0.0, "lifted": 0, "arms_out_deg": 0.0, "arms_in_deg": 0.0,
             "elbow_eased_deg": 0.0, "toes_lifted": 0, "palm_turned_deg": 0.0}
    frames = []
    for f in range(n):
        W = {}
        for b in CANON:
            if b in rot and b in t.R:
                W[b] = qnorm(qmul(qmul(tuple(rot[b][f]), t.corr[b]), t.R[b]))
        _fill(t, W)
        if limits:
            for b in CANON:
                p = CANON_PARENT[b]
                if b in JOINT_LIMITS and p in W and b in W:
                    rel = qmul(qconj(qmul(W[p], qconj(t.R[p]))), qmul(W[b], qconj(t.R[b])))
                    rel2, held = limit_joint(b, rel)
                    if held:
                        W[b] = qmul(qmul(qmul(W[p], qconj(t.R[p])), rel2), t.R[b])
                        notes["held"] += 1
                        # children keep their own world rotation from the clip
        # the pelvis: the target's hip midpoint follows the source's, scaled by leg length
        hp = vscale(tuple(clip["hips"][f]), s)
        off = qrot(qmul(W["pelvis"], qconj(t.R["pelvis"])), vsub(t.head["pelvis"], t.hipmid))
        # the clip's floor is where its toe joints rest (z = 0); the target's toe joints rest at ball_h
        ph = vadd(vadd(hp, off), (0, 0, lift + t.ball_h))
        frames.append({"rot": W, "pelvis": ph})
    if relax:
        # a clip may ask for its arms a little further out (walk_path: MakeHuman's armpit skin cuts into the chest
        # when the upper arm hangs closer than about 8°; scene_checks measures it); a caller's `hang` overrides
        relax_arms(t, frames, notes, hang=float(clip.get("arm_hang_deg", ARM_HANG_DEG)) if hang is None else hang,
                   hang_min=float(clip["arm_min_deg"]) if "arm_min_deg" in clip else None)
        palm_to_thigh(t, frames, notes)
    if arms:     # a clip may ask for more room for her hips (walk_path: her fingers brush the thigh in a turn); `skirt`
        clear_arms(t, frames, notes, flesh=float(clip.get("hip_flesh", 0.075)) + skirt)   # what a dress adds around them
    if feet and clip.get("thigh_gap"):
        thighs_apart(t, clip, frames, notes, ratio=float(clip["thigh_gap"]))
    if feet:
        clean_feet(t, clip, frames, s, notes)
        toes_above_floor(t, frames, notes)
    if knee_gap:
        knees_apart(t, frames, notes, gap=knee_gap)
    cu = clip.get("curl")     # a clip learned with the hands seen carries each hand's finger bend per frame
    if human:
        humanize(t, frames, clip["fps"], notes, seed=seed, fingers=fingers and not cu)
    for fi, fr in enumerate(frames):
        if fingers and cu and fi < len(cu["l"]):
            finger_curl(t, fr["rot"], deg=(cu["l"][fi], cu["r"][fi]))
        elif fingers and not human:
            finger_curl(t, fr["rot"])
        if limits:
            hold_bends(t, fr, notes)
    if feet and clip.get("plant_feet"):
        if clip.get("thigh_gap"):
            thighs_apart(t, clip, frames, notes, ratio=float(clip["thigh_gap"]), swing_only=True)
        floor_last(t, frames, notes)
    return t, frames, notes


def _heel_up_to_reach(t, W, side, hip, ankle, reach):
    """A toe-only planted foot whose ankle is out of the leg's reach: the foot turns heel-up about the toe joint (the
    toes keep their world turn, flat on the floor) until the ankle is within reach. Changes W[foot]; → the new ankle."""
    if vlen(vsub(ankle, hip)) <= reach:
        return ankle
    foot, ball = f"foot_{side}", f"ball_{side}"
    D = qmul(W[foot], qconj(t.R[foot]))
    bj = vadd(ankle, qrot(D, vsub(t.head[ball], t.head[foot])))
    arm = vsub(ankle, bj)
    ax = vcross(arm, (0.0, 0.0, 1.0))           # heel up: the ankle swings up about the toe joint's sideways axis
    if vlen(ax) < 1e-9:
        return ankle
    ax = vnorm(ax)
    lo, hi = 0.0, 70.0
    for _ in range(18):
        mid = (lo + hi) / 2
        p = vadd(bj, qrot(qaxis(ax, mid), arm))
        if vlen(vsub(p, hip)) > reach:
            lo = mid
        else:
            hi = mid
    q = qaxis(ax, hi)
    W[foot] = qnorm(qmul(q, W[foot]))
    return vadd(bj, qrot(q, arm))


def _knee_forward(pole, fwd):
    """A knee bends forward: the solve's pole keeps its sideways part but always points mostly ahead (a source knee a
    few degrees past straight would otherwise make the solve bend it backwards)."""
    f = vdot(pole, fwd)
    lat = vsub(pole, vscale(fwd, f))
    return vadd(lat, vscale(fwd, max(f, 1.5 * vlen(lat), 0.02)))


def _thigh_gap(H):
    best = 9.0
    for k in (0.2, 0.3, 0.4, 0.5):
        a = vadd(H["thigh_l"], vscale(vsub(H["calf_l"], H["thigh_l"]), k))
        for j in (0.2, 0.3, 0.4, 0.5):
            b = vadd(H["thigh_r"], vscale(vsub(H["calf_r"], H["thigh_r"]), j))
            best = min(best, vlen(vsub(a, b)))
    return best


def thighs_apart(t, clip, frames, notes, ratio=0.85, smooth=4, swing_only=False):
    """The inner thighs don't go through each other: a catwalk's crossing steps (and a pivot in a turn) bring the
    source's thin thighs closer than this body's can come. Where the gap between the upper halves of the thighs falls
    under `ratio` of the gap standing, the leg in the air (both, half each, when both or neither are down) turns out
    about the hips' forward axis just enough, widened and smoothed over ±`smooth` frames; clean_feet then puts a
    planted foot back where it was. `swing_only` (the pass after clean_feet): only a leg in the air turns, the whole
    need on it, and a planted leg is never moved (a pivot pins the standing foot while the hips turn)."""
    n = len(frames)
    con = clip.get("contacts") or {}
    R = {k: v for k, v in t.head.items()}
    need_gap = ratio * _thigh_gap(R)
    reach = 0.35 * vlen(vsub(t.head["calf_l"], t.head["thigh_l"]))
    want = {"l": [0.0] * n, "r": [0.0] * n}
    for i, fr in enumerate(frames):
        H = t.fk(fr["rot"], fr["pelvis"])
        g = _thigh_gap(H)
        if g >= need_gap:
            continue
        ang = math.degrees((need_gap - g) / reach)
        down = {sd: (con.get(f"heel_{sd}", "0" * n)[i] == "1" or con.get(f"toe_{sd}", "0" * n)[i] == "1") for sd in "lr"}
        if down["l"] != down["r"]:
            want["r" if down["l"] else "l"][i] = ang
        elif swing_only:
            if not down["l"]:
                want["l"][i] = want["r"][i] = ang / 2
        else:
            want["l"][i] = want["r"][i] = ang / 2
    for sd, sign in (("l", 1), ("r", -1)):
        w = want[sd]
        wide = [max(w[max(0, i - smooth):i + smooth + 1]) for i in range(n)]
        sm = [sum(wide[max(0, i - smooth):i + smooth + 1]) / len(wide[max(0, i - smooth):i + smooth + 1]) for i in range(n)]
        # while the foot is down the turn holds at its largest over the contact: clean_feet pins the foot where it
        # landed, so a turn that grew during the contact would be undone
        dn = [con.get(f"heel_{sd}", "0" * n)[i] == "1" or con.get(f"toe_{sd}", "0" * n)[i] == "1" for i in range(n)]
        if swing_only:      # a planted leg is never moved; its neighbours in the air keep the smoothed turn
            sm = [0.0 if dn[i] else sm[i] for i in range(n)]
        i = 0
        while i < n and not swing_only:
            if dn[i]:
                j = i
                while j < n and dn[j]:
                    j += 1
                m = max(sm[i:j])
                for q in range(i, j):
                    sm[q] = m
                i = j
            else:
                i += 1
        for fr, a in zip(frames, sm):
            if a <= 0.01:
                continue
            W = fr["rot"]
            fwd = qrot(qmul(W["pelvis"], qconj(t.R["pelvis"])), (0, -1, 0))
            q = qaxis(vscale(fwd, -sign), -a)        # out: the opposite turn to relax_arms' "in"
            for b in (f"thigh_{sd}", f"calf_{sd}", f"foot_{sd}", f"ball_{sd}"):
                if b in W:
                    W[b] = qnorm(qmul(q, W[b]))
        notes["thighs_apart_deg"] = max(notes.get("thighs_apart_deg", 0.0), round(max(sm), 1))


def floor_last(t, frames, notes, tol=0.002):
    """The last word on the floor: after the joint limits and humanize (a held ankle turns the toes down), any sole
    point under the floor lifts its leg's ankle by as much, by two-bone IK, the foot keeping its world turn."""
    a_b = {}
    for fr in frames:
        W = fr["rot"]
        for side in "lr":
            thigh, calf, foot = (f"{x}_{side}" for x in ("thigh", "calf", "foot"))
            if foot not in W:
                continue
            H = t.fk(W, fr["pelvis"])
            low = _sole_low(t, W, side, H[foot])
            if low >= -tol:
                continue
            if side not in a_b:
                a_b[side] = (vlen(vsub(t.head[calf], t.head[thigh])), vlen(vsub(t.head[foot], t.head[calf])))
            a, b = a_b[side]
            hip, knee, ank = H[thigh], H[calf], H[foot]
            target = (ank[0], ank[1], ank[2] - low)
            pole = vsub(knee, vadd(hip, vscale(vnorm(vsub(ank, hip)), vdot(vsub(knee, hip), vnorm(vsub(ank, hip))))))
            pole = _knee_forward(pole, qrot(qmul(W["pelvis"], qconj(t.R["pelvis"])), (0, -1, 0)))
            k2, a2 = two_bone(hip, knee, ank, target, a, b, pole)
            q1 = qarc(vsub(knee, hip), vsub(k2, hip))
            W[thigh] = qnorm(qmul(q1, W[thigh]))
            q2 = qarc(qrot(q1, vsub(ank, knee)), vsub(a2, k2))
            W[calf] = qnorm(qmul(q2, qmul(q1, W[calf])))
            notes["floor_last"] = notes.get("floor_last", 0) + 1


ARM_HANG_DEG = 5.0      # a relaxed arm hangs this far out from the body (upper arm, chest's frontal plane), on average
CARRY_DEG = 6.0         # and its forearm this much further out (the carrying angle)
ELBOW_MEAN_DEG = 16.0   # an elbow at most this bent on average through a walk


def _rotate_chain(t, W, bones, q, side):
    for b in bones:
        W[b] = qnorm(qmul(q, W[b]))
    for n in t.order:  # fingers follow the hand
        if n.endswith("_" + side) and re.match(r"(index|middle|ring|pinky|thumb)_0", n):
            W[n] = qnorm(qmul(q, W[n]))


def relax_arms(t, frames, notes, hang=ARM_HANG_DEG, carry=CARRY_DEG, elbow=ELBOW_MEAN_DEG, wrist=0.5, hang_min=None):
    """The arms hanging the way they do on this body, not on the source's. A capture's arms are matched by direction,
    so a source with narrow shoulders (Bandai Namco's skeleton: 20 cm) that holds its arms out to clear its own hips
    holds them out as far on a body with broader shoulders, and its bent, flicked elbows and wrists come with them.
    Per side, over the whole take (the swing itself is kept, frame by frame): the upper arm's mean angle out from the
    chest is brought in to `hang`, the forearm's mean angle out from the upper arm to `carry`, the elbow's mean bend
    down to `elbow` (never past nearly straight), and the wrist halfway back to straight. Only ever toward relaxed:
    an arm already closer in is left alone, and clear_arms still keeps the hands out of the hips. `hang_min` (a clip's
    `arm_min_deg`) turns an arm hanging closer than that out to it (walk_path: the skin of the armpit then doesn't press
    into the chest by more than scene_checks allows)."""
    for side, sign in (("l", 1), ("r", -1)):
        ua, la, ha = f"upperarm_{side}", f"lowerarm_{side}", f"hand_{side}"
        if not all(b in frames[0]["rot"] for b in (ua, la, ha, "spine_03")):
            continue

        def axes(W):
            C = qmul(W["spine_03"], qconj(t.R["spine_03"]))
            return qrot(C, (0, -1, 0)), qrot(C, (0, 0, 1)), qrot(C, (sign, 0, 0))

        def dirs(W):
            H = t.fk(W, (0.0, 0.0, 0.0))
            return vnorm(vsub(H[la], H[ua])), vnorm(vsub(t.tip(W, H, la), H[la]))

        def out_angle(d, up, lat):
            return math.degrees(math.atan2(vdot(d, lat), -vdot(d, up)))

        # 1. the upper arm in toward the body
        mean_a = sum(out_angle(dirs(fr["rot"])[0], *axes(fr["rot"])[1:]) for fr in frames) / len(frames)
        da = max(0.0, mean_a - hang)
        if hang_min is not None and mean_a < hang_min:
            da = mean_a - hang_min          # negative: out
        # 2. the forearm's carrying angle
        mean_c = sum(out_angle(dirs(fr["rot"])[1], *axes(fr["rot"])[1:]) - out_angle(dirs(fr["rot"])[0], *axes(fr["rot"])[1:])
                     for fr in frames) / len(frames)
        dc = max(0.0, mean_c - carry)
        for fr in frames:
            W = fr["rot"]
            fwd = axes(W)[0]
            if da != 0:  # in: the left arm turns about -forward (+x → down), the right about +forward (out when < 0)
                _rotate_chain(t, W, (ua, la, ha), qaxis(vscale(fwd, -sign), da), side)
            if dc > 0:
                _rotate_chain(t, W, (la, ha), qaxis(vscale(fwd, -sign), dc), side)
        # 3. the elbow's bend, eased toward straight by the same amount every frame
        bends = []
        for fr in frames:
            u, l = dirs(fr["rot"])
            bends.append(math.degrees(math.acos(max(-1.0, min(1.0, vdot(u, l))))))
        de = max(0.0, sum(bends) / len(bends) - elbow)
        for fr, bend in zip(frames, bends):
            W = fr["rot"]
            ease = min(de, max(0.0, bend - 3.0))
            if ease <= 0.01:
                continue
            u, l = dirs(W)
            ax = vcross(l, u)
            if vlen(ax) < 1e-6:
                continue
            _rotate_chain(t, W, (la, ha), qaxis(vnorm(ax), ease), side)
        # 4. the wrist halfway back to straight (a flick becomes a soft hand)
        for fr in frames:
            W = fr["rot"]
            rel = qmul(qconj(W[la]), W[ha])
            rest_rel = qmul(qconj(t.R[la]), t.R[ha])
            new = qmul(W[la], qslerp(rest_rel, rel, 1.0 - wrist))
            q = qmul(new, qconj(W[ha]))
            _rotate_chain(t, W, (ha,), q, side)
        notes["arms_in_deg"] = max(notes["arms_in_deg"], round(da + dc, 1))
        notes["elbow_eased_deg"] = max(notes["elbow_eased_deg"], round(de, 1))


def _palm(t, W, side):
    """A hand's direction (wrist to the middle finger's root) and its palm's normal (into the palm), in the world."""
    sign = 1 if side == "l" else -1
    h = f"hand_{side}"
    Rh = qmul(W[h], qconj(t.R[h]))
    across = qrot(Rh, vsub(t.head[f"pinky_01_{side}"], t.head[f"index_01_{side}"]))
    d = vnorm(qrot(Rh, vsub(t.head[f"middle_01_{side}"], t.head[h])))
    n = vscale(vnorm(vcross(across, d)), sign)
    return d, n


def palm_twist(t, W, side):
    """How far (degrees) the palm is turned from facing the thigh, about the hand's own axis (signed by that axis)."""
    sign = 1 if side == "l" else -1
    d, n = _palm(t, W, side)
    C = qmul(W["spine_03"], qconj(t.R["spine_03"]))
    med = qrot(C, (-sign, 0, 0))
    med = vsub(med, vscale(d, vdot(med, d)))
    n = vsub(n, vscale(d, vdot(n, d)))
    if vlen(med) < 1e-6 or vlen(n) < 1e-6:
        return 0.0
    med, n = vnorm(med), vnorm(n)
    return math.degrees(math.atan2(vdot(vcross(med, n), d), vdot(med, n)))


def palm_to_thigh(t, frames, notes, keep=0.3, limit=18.0):
    """The palm faces the thigh through the whole swing: the forearm's twist from the capture (which turns a hand
    palm-back on the back swing when its source held its arms out) is kept at `keep` and held within `limit` degrees,
    turned about the forearm so the hand stays where it was."""
    for side in "lr":
        if f"pinky_01_{side}" not in t.head or f"hand_{side}" not in frames[0]["rot"]:
            continue
        la, ha = f"lowerarm_{side}", f"hand_{side}"
        for fr in frames:
            W = fr["rot"]
            th = palm_twist(t, W, side)
            want = max(-limit, min(limit, keep * th))
            if abs(want - th) < 0.05:
                continue
            d, _ = _palm(t, W, side)
            q = qaxis(d, want - th)
            # the forearm takes half the turn (it twists with the hand), the hand all of it
            half = qaxis(d, (want - th) / 2)
            W[la] = qnorm(qmul(half, W[la]))
            _rotate_chain(t, W, (ha,), q, side)
            notes["palm_turned_deg"] = max(notes["palm_turned_deg"], round(abs(want - th), 1))


# ── More human than human: small, natural detail on top of any clip (docs/motion.md) ─────────────────────────────
HUMAN = {
    "finger_curl": {"index": 9.0, "middle": 13.0, "ring": 16.0, "pinky": 19.0},   # degrees a joint, the cascade
    "finger_joint": (1.0, 1.25, 0.85), "finger_jitter": 2.5, "thumb_curl": 7.0,
    "finger_lag": 0.25, "finger_lag_max": 6.0,      # fingers trail the wrist's swing
    "clavicle_follow": 0.10, "clavicle_drop": 0.05, # of the upper arm's forward swing: protraction; of its size: drop
    "breaths_per_min": 14.0, "breath_chest_deg": 0.7, "breath_shoulder_deg": 0.5,
    "head_level": 0.5, "head_counter": 0.12,         # the head's pitch and roll halved; yaw against the hips' turn
    "asym_arm_deg": 1.2, "asym_shoulder_deg": 0.6,
    "knee_min_deg": 5.0,                             # never locked at heel strike
}


def _children(t):
    ch = {}
    for n in t.order:
        p = t.rest[n]["parent"]
        if p:
            ch.setdefault(p, []).append(n)
    return ch


def _rotate_subtree(t, W, ch, bone, q):
    stack = [bone]
    while stack:
        b = stack.pop()
        if b in W:
            W[b] = qnorm(qmul(q, W[b]))
        stack.extend(ch.get(b, ()))


def _smooth(v, k):
    return [sum(v[max(0, i - k):i + k + 1]) / len(v[max(0, i - k):i + k + 1]) for i in range(len(v))]


def humanize(t, frames, fps, notes, seed=0, fingers=True, amounts=None):
    """The detail a capture leaves out or a retarget loses, small enough never to read as an added wobble: soft knees
    at heel strike, the shoulders rolling with the arms, breathing (~14 a minute), a steadied head, a slight difference
    between the sides, and relaxed hands whose fingers curl in a cascade and trail the wrist. Deterministic for a seed."""
    import random
    A = dict(HUMAN, **(amounts or {}))
    rng = random.Random(seed)
    ch = _children(t)
    n = len(frames)
    phase = rng.uniform(0, 2 * math.pi)
    asym = {"l": rng.uniform(-1, 1), "r": rng.uniform(-1, 1)}
    curl = {side: {f: A["finger_curl"][f] + rng.uniform(-A["finger_jitter"], A["finger_jitter"]) for f in A["finger_curl"]}
            for side in "lr"}
    hn = {"knee_drop_cm": 0.0, "head_level_deg": 0.0, "clavicle_deg": 0.0}

    # 1. soft knees: where a knee would be nearly straight, the hips sink a little and the legs bend to the same ankles
    if all(b in t.head for b in ("thigh_l", "calf_l", "foot_l")):
        a = {s: vlen(vsub(t.head[f"calf_{s}"], t.head[f"thigh_{s}"])) for s in "lr"}
        b = {s: vlen(vsub(t.head[f"foot_{s}"], t.head[f"calf_{s}"])) for s in "lr"}
        drops = []
        for fr in frames:
            H = t.fk(fr["rot"], fr["pelvis"])
            need = 0.0
            for s in "lr":
                want = math.sqrt(a[s] ** 2 + b[s] ** 2 - 2 * a[s] * b[s] * math.cos(math.radians(180 - A["knee_min_deg"])))
                d = vsub(H[f"foot_{s}"], H[f"thigh_{s}"])
                if vlen(d) > want:
                    need = max(need, (vlen(d) - want) / max(0.5, -vnorm(d)[2]))
            drops.append(need)
        drops = _smooth([max(drops[max(0, i - 2):i + 3]) for i in range(n)], 2)
        for fr, dz in zip(frames, drops):
            if dz <= 1e-5:
                continue
            W = fr["rot"]
            H0 = t.fk(W, fr["pelvis"])
            fr["pelvis"] = (fr["pelvis"][0], fr["pelvis"][1], fr["pelvis"][2] - dz)
            H = t.fk(W, fr["pelvis"])
            fwd = qrot(qmul(W["pelvis"], qconj(t.R["pelvis"])), (0, -1, 0))
            for s in "lr":
                th, ca, ank = f"thigh_{s}", f"calf_{s}", H0[f"foot_{s}"]
                hip, knee, an = H[th], H[ca], H[f"foot_{s}"]
                pole = vadd(vsub(knee, vadd(hip, vscale(vnorm(vsub(an, hip)), vdot(vsub(knee, hip), vnorm(vsub(an, hip)))))), vscale(fwd, 0.03))
                k2, a2 = two_bone(hip, knee, an, ank, a[s], b[s], pole)
                q1 = qarc(vsub(knee, hip), vsub(k2, hip))
                W[th] = qnorm(qmul(q1, W[th]))
                q2 = qarc(qrot(q1, vsub(an, knee)), vsub(a2, k2))
                W[ca] = qnorm(qmul(q2, qmul(q1, W[ca])))
            hn["knee_drop_cm"] = max(hn["knee_drop_cm"], round(dz * 100, 2))

    # 2. the shoulders roll with the arms (and one sits a touch lower), breathing lifts the chest and the shoulders
    for side, sign in (("l", 1), ("r", -1)):
        cl, ua = f"clavicle_{side}", f"upperarm_{side}"
        if cl not in frames[0]["rot"]:
            continue
        swing = []
        for fr in frames:
            W = fr["rot"]
            C = qmul(W["spine_03"], qconj(t.R["spine_03"]))
            H = t.fk(W, (0.0, 0.0, 0.0))
            u = vnorm(vsub(H[f"lowerarm_{side}"], H[ua]))
            swing.append(math.degrees(math.atan2(vdot(u, qrot(C, (0, -1, 0))), -vdot(u, qrot(C, (0, 0, 1))))))
        mean = sum(swing) / n
        swing = _smooth(swing, 2)
        for i, fr in enumerate(frames):
            W = fr["rot"]
            C = qmul(W["spine_03"], qconj(t.R["spine_03"]))
            up, fwd = qrot(C, (0, 0, 1)), qrot(C, (0, -1, 0))
            s_ = swing[i] - mean
            # forward swing → the shoulder comes forward (about up); any swing → it drops a little (about forward)
            q = qmul(qaxis(up, -sign * A["clavicle_follow"] * s_),
                     qaxis(fwd, sign * (A["clavicle_drop"] * abs(s_) + A["asym_shoulder_deg"] * asym[side])))
            # breathing: the shoulders rise on the in-breath
            br = math.sin(2 * math.pi * A["breaths_per_min"] / 60.0 * i / fps + phase)
            q = qmul(qaxis(fwd, -sign * A["breath_shoulder_deg"] * max(0.0, br)), q)
            _rotate_subtree(t, W, ch, cl, q)
            # and one arm hangs a touch further out than the other
            _rotate_subtree(t, W, ch, ua, qaxis(fwd, sign * A["asym_arm_deg"] * asym[side]))
            hn["clavicle_deg"] = max(hn["clavicle_deg"], round(abs(A["clavicle_follow"] * s_), 1))
    if "spine_03" in frames[0]["rot"]:
        for i, fr in enumerate(frames):
            W = fr["rot"]
            C = qmul(W["spine_03"], qconj(t.R["spine_03"]))
            br = math.sin(2 * math.pi * A["breaths_per_min"] / 60.0 * i / fps + phase)
            # the chest lifts (extends about its left axis) on the in-breath
            _rotate_subtree(t, W, ch, "spine_03", qaxis(qrot(C, (1, 0, 0)), -A["breath_chest_deg"] * 0.5 * (1 + br)))

    # 3. the head steadies: its pitch and roll halved toward level, a small turn against the hips' own turn
    if "head" in frames[0]["rot"]:
        fw = [qrot(qmul(fr["rot"]["pelvis"], qconj(t.R["pelvis"])), (0, -1, 0)) for fr in frames]
        mx, my = sum(f[0] for f in fw) / n, sum(f[1] for f in fw) / n
        walk = math.atan2(mx, -my)
        for fr, f in zip(frames, fw):
            W = fr["rot"]
            Rh = qmul(W["head"], qconj(t.R["head"]))
            hf, hu = qrot(Rh, (0, -1, 0)), qrot(Rh, (0, 0, 1))
            pitch = math.degrees(math.asin(max(-1.0, min(1.0, hf[2]))))
            side_ax = vnorm(vcross(hf, (0, 0, 1))) if vlen(vcross(hf, (0, 0, 1))) > 1e-6 else (1, 0, 0)
            roll = math.degrees(math.asin(max(-1.0, min(1.0, vdot(hu, side_ax)))))
            hips_turn = math.degrees(math.atan2(f[0], -f[1]) - walk)
            hips_turn = (hips_turn + 180) % 360 - 180
            q = qmul(qaxis((0, 0, 1), -A["head_counter"] * hips_turn),
                     qmul(qaxis(side_ax, A["head_level"] * (pitch + 2.0)), qaxis(hf, A["head_level"] * roll)))
            _rotate_subtree(t, W, ch, "head", q)
            hn["head_level_deg"] = max(hn["head_level_deg"], round(abs(A["head_level"] * (pitch + 2.0)), 1))

    # 4. relaxed hands: a cascade of curl (index least, pinky most), different on each hand, trailing the wrist
    if fingers:
        for side, sign in (("l", 1), ("r", -1)):
            if f"hand_{side}" not in frames[0]["rot"]:
                continue
            sw = []
            for fr in frames:
                W = fr["rot"]
                C = qmul(W["spine_03"], qconj(t.R["spine_03"]))
                d, _ = _palm(t, W, side)
                sw.append(math.degrees(math.atan2(vdot(d, qrot(C, (0, -1, 0))), -vdot(d, qrot(C, (0, 0, 1))))))
            sw = _smooth(sw, 1)
            for i, fr in enumerate(frames):
                lag = max(-A["finger_lag_max"], min(A["finger_lag_max"], A["finger_lag"] * (sw[i] - sw[max(0, i - 3)])))
                W = fr["rot"]
                for nme in t.order:
                    m = re.match(r"(index|middle|ring|pinky|thumb)_0([123])_" + side + "$", nme)
                    if not m:
                        continue
                    fing, k = m.group(1), int(m.group(2))
                    deg = (A["thumb_curl"] if fing == "thumb" else curl[side][fing] * A["finger_joint"][k - 1] + lag)
                    p = t.rest[nme]["parent"]
                    axis_rest = qrot(t.R[nme], (1, 0, 0))
                    rel = qmul(qconj(t.R[p]), t.R[nme])
                    W[nme] = qmul(W[p], qmul(rel, qmul(qconj(t.R[nme]), qmul(qaxis(axis_rest, deg), t.R[nme]))))
    notes["human"] = hn


def toes_above_floor(t, frames, notes):
    """No toe through the floor: where a toe joint or a toe's tip goes below its height standing (the foot's sole is
    under the bones), the foot, then the toes, turn up about the ankle and the toe joint just enough."""
    for fr in frames:
        W = fr["rot"]
        for s in "lr":
            fo, ba = f"foot_{s}", f"ball_{s}"
            if fo not in W or ba not in W:
                continue
            for bone, child_tip, need in ((fo, None, t.head[ba][2]), (ba, True, t.tail[ba][2])):
                H = t.fk(W, fr["pelvis"])
                p = t.tip(W, H, ba) if child_tip else H[ba]
                if p[2] >= need - 1e-4:
                    continue
                v = vsub(p, H[bone])
                r = vlen(v)
                hz = math.hypot(v[0], v[1])
                if r < 1e-6 or hz < 1e-6:
                    continue
                e0 = math.asin(max(-1.0, min(1.0, v[2] / r)))
                e1 = math.asin(max(-1.0, min(1.0, (need - H[bone][2]) / r)))
                ax = vnorm(vcross((v[0] / hz, v[1] / hz, 0.0), (0.0, 0.0, 1.0)))
                q = qaxis(ax, math.degrees(e1 - e0))
                for b in ((fo, ba) if bone == fo else (ba,)):
                    W[b] = qnorm(qmul(q, W[b]))
                notes["toes_lifted"] += 1


def clear_arms(t, frames, notes, flesh=0.075, margin=0.025, front=0.4, smooth=3):
    """Hands and forearms out of the hips: a source with broad shoulders and narrow hips (the CMU actors) swings its
    arms close to its own body, which on a body with wider hips goes through them, and a hand swinging across the body
    lands in front of the crotch. Where the wrist or the middle of the forearm is beside or in front of the hips (up to
    `front` metres ahead) and closer to the middle than the hips' side, the upper arm turns out about the body's forward
    axis just enough (smoothed over a few frames, so it never jerks)."""
    hip_r = abs(t.head["thigh_l"][0] - t.head["thigh_r"][0]) / 2 + flesh
    top = t.head["pelvis"][2] + 0.25          # up to the navel: a hand swinging across stays off the belly too
    bottom = t.head["thigh_l"][2] - 0.3
    for side, sign in (("l", 1), ("r", -1)):
        ua, la = f"upperarm_{side}", f"lowerarm_{side}"
        need = []
        for fr in frames:
            W = fr["rot"]
            H = t.fk(W, fr["pelvis"])
            pel = qmul(W["pelvis"], qconj(t.R["pelvis"]))
            inv = qconj(pel)
            mid = vscale(vadd(H["thigh_l"], H["thigh_r"]), 0.5)
            arm = vlen(vsub(t.tip(W, H, la), H[ua]))
            worst = 0.0
            for p in (t.tip(W, H, la), vlerp(H[la], t.tip(W, H, la), 0.5)):
                lp = qrot(inv, vsub(p, mid))          # in the pelvis's rest frame: x left, -y forward, z up
                z = p[2] - (mid[2] - t.hipmid[2])
                if bottom < z < top and -lp[1] < front and lp[0] * sign > -0.02:
                    worst = max(worst, hip_r + margin - lp[0] * sign)
            need.append(math.degrees(math.atan2(worst, max(arm, 0.3))) if worst > 0 else 0.0)
        need = [max(need[max(0, i - smooth):i + smooth + 1]) for i in range(len(need))]
        need = [sum(need[max(0, i - smooth):i + smooth + 1]) / len(need[max(0, i - smooth):i + smooth + 1]) for i in range(len(need))]
        for fr, deg in zip(frames, need):
            if deg <= 0.05:
                continue
            W = fr["rot"]
            fwd = qrot(qmul(W["pelvis"], qconj(t.R["pelvis"])), (0, -1, 0))
            # out (away from the body): the left arm turns about +forward (down → +x), the right about -forward
            q = qaxis(vscale(fwd, sign), deg)
            for b in (ua, la, f"hand_{side}"):
                W[b] = qnorm(qmul(q, W[b]))
            for n in t.order:  # fingers follow the hand
                if n.endswith("_" + side) and re.match(r"(index|middle|ring|pinky|thumb)_0", n):
                    W[n] = qnorm(qmul(q, W[n]))
            notes["arms_out_deg"] = max(notes["arms_out_deg"], round(deg, 1))


def hold_bends(t, fr, notes):
    """Knees and elbows never bend backwards (and stop at their range): straighten a joint bent the wrong way."""
    W, H = fr["rot"], t.fk(fr["rot"], fr["pelvis"])
    for upper, lower, top in (("thigh_l", "calf_l", KNEE_MAX), ("thigh_r", "calf_r", KNEE_MAX),
                              ("upperarm_l", "lowerarm_l", ELBOW_MAX), ("upperarm_r", "lowerarm_r", ELBOW_MAX)):
        u = vnorm(vsub(H[lower], H[upper]))
        lo_tip = t.tip(W, H, lower)
        v = vnorm(vsub(lo_tip, H[lower]))
        # the forward of the body at the pelvis (knees bend forward, elbows back): character -y turned by the pelvis
        fwd = qrot(qmul(W["pelvis"], qconj(t.R["pelvis"])), (0, -1, 0))
        bend = math.degrees(math.acos(max(-1.0, min(1.0, vdot(u, v)))))
        # which way it bends: the lower bone's sideways part against the body's forward
        side = vsub(v, vscale(u, vdot(u, v)))
        # a knee bends with the shin going back (its sideways part against the forward); a hyperextended knee's shin
        # goes forward of the thigh's line. Elbows are only held to their range (the forearm can swing either way about
        # the upper arm's twist, so its side says nothing alone).
        wrong = upper.startswith("thigh") and bend > 5 and vdot(vnorm(side), fwd) > 0.5
        if wrong or bend > top:
            keep = 0.0 if wrong else top
            ax = vnorm(vcross(u, v))
            if vlen(ax) < 1e-9:
                continue
            want = qrot(qaxis(ax, keep), u)
            q = qarc(v, want)
            W[lower] = qnorm(qmul(q, W[lower]))
            notes["held"] += 1


def clean_feet(t, clip, frames, s, notes, blend=4):
    """No sliding, no sinking: while a heel (or only the toe) is down its point stays where it landed; the leg reaches
    the moved ankle by a two-bone solve in the knee's own plane; the foot keeps its world rotation."""
    n = len(frames)
    con = clip.get("contacts") or {}
    # `plant_feet` in the clip (walk_path's clips): a planted foot is put ON the floor, not only kept out of it (the
    # ankle at its standing height while the heel is down, the toe joint at its own while only the toe is), and a heel
    # never goes under the floor between contacts either (scene_checks: soles within 1 cm while planted)
    plant = bool(clip.get("plant_feet"))
    if plant:
        _drop_for_reach(t, clip, frames, notes)
    for side in "lr":
        thigh, calf, foot, ball = (f"{x}_{side}" for x in ("thigh", "calf", "foot", "ball"))
        a, b = t.L(thigh), vlen(vsub(t.head[foot], t.head[calf]))
        heel = [int(c) for c in con.get(f"heel_{side}", "0" * n)]
        toe = [int(c) for c in con.get(f"toe_{side}", "0" * n)]
        # where each frame's ankle and toe are, as retargeted
        H = [t.fk(fr["rot"], fr["pelvis"]) for fr in frames]
        # a clip may ask for its feet somewhere other than its legs put them (walk_path: a squeezed turn, strides
        # stretched to a waypoint, a step crossing held to the midline): foot_shift, per frame, in the clip's metres
        fs = (clip.get("foot_shift") or {}).get(side)
        sh = [(fs[i][0] * s, fs[i][1] * s, 0.0) if fs and i < len(fs) else (0.0, 0.0, 0.0) for i in range(n)]
        ank = [vadd(h[foot], sh[i]) for i, h in enumerate(H)]
        tp = [vadd(h[ball], sh[i]) for i, h in enumerate(H)]
        fk_ank = [h[foot] for h in H]
        corr = [(0.0, 0.0, 0.0)] * n
        weight = [0.0] * n
        down = [1 if (heel[i] or toe[i]) else 0 for i in range(n)]
        for i in range(n):                     # in the air the shift is the whole correction
            if sh[i] != (0.0, 0.0, 0.0) and not down[i]:
                corr[i], weight[i] = sh[i], 1.0
        for r0, r1 in _runs(down):
            # the anchor: where the heel was when it landed; once only the toe is down, where the toe was (as already
            # corrected) when the heel lifted, so the hand-over from heel to toe doesn't jump
            anchor_heel = anchor_toe = last_toe = None
            for i in range(r0, r1):
                if heel[i]:
                    anchor_heel = anchor_heel or ank[i]
                    c = vsub(anchor_heel, ank[i])
                    last_toe = vadd(tp[i], (c[0], c[1], 0.0))
                else:
                    anchor_toe = anchor_toe or last_toe or tp[i]
                    c = vsub(anchor_toe, tp[i])
                notes["slide_cm"] = max(notes["slide_cm"], round(100 * math.hypot(c[0], c[1]), 1))
                c = vadd(c, sh[i])             # from where the legs put it
                corr[i] = (c[0], c[1], 0.0)
                weight[i] = 1.0
            # ease in and out of the contact
            for k in range(1, blend + 1):
                w = 1 - k / (blend + 1)
                for i, j in ((r0 - k, r0), (r1 - 1 + k, r1 - 1)):
                    if 0 <= i < n and not down[i] and weight[i] < w:
                        corr[i], weight[i] = corr[j], w
        for i, fr in enumerate(frames):
            W = fr["rot"]
            h = H[i]
            c = vscale(corr[i], weight[i])
            target = vadd(fk_ank[i], c)
            # never under the floor: a toe joint is never under where it rests standing, nor an ankle that is down
            if plant and heel[i] and toe[i]:
                # the whole foot down: flat on the floor (its up stays up; the turn about the vertical is kept),
                # eased in and out over the contact's first and last frames
                r0_ = i
                while r0_ > 0 and heel[r0_ - 1] and toe[r0_ - 1]:
                    r0_ -= 1
                r1_ = i
                while r1_ < n - 1 and heel[r1_ + 1] and toe[r1_ + 1]:
                    r1_ += 1
                wflat = min(1.0, (i - r0_ + 1) / 3.0, (r1_ - i + 1) / 3.0)
                D = qmul(W[foot], qconj(t.R[foot]))
                qf = qslerp((1.0, 0.0, 0.0, 0.0), qarc(qrot(D, UP), UP), wflat)
                W[foot] = qnorm(qmul(qf, W[foot]))
                if ball in W:
                    W[ball] = qnorm(qmul(qf, W[ball]))
                tp_i = vadd(ank[i], qrot(qf, vsub(tp[i], ank[i])))   # the toe joint where the flat foot puts it
            else:
                tp_i = tp[i]
            toe_z = tp_i[2] + c[2]
            sink = max(t.ankle_h - target[2] if heel[i] else 0.0, t.ball_h - toe_z, 0.0)
            if plant:
                dz = 0.0
                if heel[i] or (weight[i] > 0 and heel[max(0, i - 1)] + heel[min(n - 1, i + 1)]):
                    dz = (t.ankle_h - target[2]) * (weight[i] if not heel[i] else 1.0)
                elif toe[i] or weight[i] > 0:
                    dz = (t.ball_h - toe_z) * (weight[i] if not toe[i] else 1.0)
                dz = max(dz, t.ankle_h - 0.004 - target[2], t.ball_h - toe_z)   # never under the floor
                # nor any point of the sole (the back of the heel at heel strike, an edge when the foot rolls, the toe tip)
                dz += max(0.0, -_sole_low(t, W, side, (target[0], target[1], target[2] + dz)))
                if heel[i] or toe[i]:      # planted: the sole's lowest point exactly on the floor
                    dz = -_sole_low(t, W, side, target)
                sink = dz
            if sink > 0 or (plant and abs(sink) > 1e-5):
                target = (target[0], target[1], target[2] + sink)
            if plant and toe[i] and not heel[i]:
                # out of reach: heel up about the toe joint, then down onto the floor again (the pad under the ball
                # rose with the heel), a few times until the sole touches within reach
                for _ in range(6):
                    target = _heel_up_to_reach(t, W, side, h[thigh], target, 0.995 * (a + b))
                    low = _sole_low(t, W, side, target)
                    if abs(low) < 0.002:
                        break
                    target = (target[0], target[1], target[2] - low)
            if vlen(c) < 1e-5 and abs(sink) <= 1e-5:
                continue
            hip, knee = h[thigh], h[calf]
            pole = vsub(knee, vadd(hip, vscale(vnorm(vsub(fk_ank[i], hip)), vdot(vsub(knee, hip), vnorm(vsub(fk_ank[i], hip))))))
            fwd = qrot(qmul(W["pelvis"], qconj(t.R["pelvis"])), (0, -1, 0))
            pole = vadd(pole, vscale(fwd, 0.02))
            if plant:
                pole = _knee_forward(pole, fwd)
            k2, a2 = two_bone(hip, knee, fk_ank[i], target, a, b, pole)
            q1 = qarc(vsub(knee, hip), vsub(k2, hip))
            W[thigh] = qnorm(qmul(q1, W[thigh]))
            old_calf = qrot(q1, vsub(fk_ank[i], knee))
            q2 = qarc(old_calf, vsub(a2, k2))
            W[calf] = qnorm(qmul(q2, qmul(q1, W[calf])))
            # the foot and toes keep their world rotation (W[foot], W[ball] untouched)
            if sink > 1e-5:
                notes["lifted"] += 1


def _sole_low(t, W, side, ankle):
    """The lowest of six points on the sole (the back of the heel and its two sides, the ball's two sides, the toe tip,
    all on the floor at rest, placed from the rest ankle and toe joint) with the foot turned as W has it and its ankle
    at `ankle`: how far under the floor (negative) or over it the sole's lowest point is."""
    foot, ball = f"foot_{side}", f"ball_{side}"
    a0, b0 = t.head[foot], t.head[ball]
    D = qmul(W[foot], qconj(t.R[foot]))
    pts = (getattr(t, "sole", None) or {}).get(side)
    if pts:          # the mesh's own sole: each point skinned like the mesh (its weights over calf, foot and toes)
        bj = vadd(ankle, qrot(D, vsub(b0, a0)))
        Db = qmul(W[ball], qconj(t.R[ball])) if ball in W else D
        calf = f"calf_{side}"
        c0 = t.head[calf]
        Dc = qmul(W[calf], qconj(t.R[calf])) if calf in W else D
        cj = vsub(ankle, qrot(Dc, vsub(a0, c0)))

        def z_of(bn, p):
            if bn == ball:
                return bj[2] + qrot(Db, vsub(p, b0))[2]
            if bn == calf:
                return cj[2] + qrot(Dc, vsub(p, c0))[2]
            return ankle[2] + qrot(D, vsub(p, a0))[2]
        return min((sum(w * z_of(bn, p) for bn, w in ws.items()) if isinstance(ws, dict) else z_of(ws, p))
                   for ws, p in pts)
    d = (b0[0] - a0[0], b0[1] - a0[1], 0.0)
    L = math.hypot(d[0], d[1]) or 0.12
    fw = (d[0] / L, d[1] / L, 0.0)
    lat = (-fw[1], fw[0], 0.0)
    pts = []
    for along, across in ((-0.35, 0.0), (-0.2, 0.22), (-0.2, -0.22), (1.0, 0.32), (1.0, -0.32)):
        pts.append((a0[0] + (fw[0] * along + lat[0] * across) * L, a0[1] + (fw[1] * along + lat[1] * across) * L, 0.0))
    D = qmul(W[foot], qconj(t.R[foot]))
    low = min(ankle[2] + qrot(D, vsub(p, a0))[2] for p in pts)
    if ball in W:     # the toe tip turns with the toes, about the toe joint
        bj = vadd(ankle, qrot(D, vsub(b0, a0)))
        tip = (a0[0] + fw[0] * 1.45 * L, a0[1] + fw[1] * 1.45 * L, 0.0)
        Db = qmul(W[ball], qconj(t.R[ball]))
        low = min(low, bj[2] + qrot(Db, vsub(tip, b0))[2])
    return low


def _drop_for_reach(t, clip, frames, notes, keep=0.99):
    """Lower the hips where a planted foot couldn't otherwise reach the floor with the leg straight (a source with
    longer feet or a lower pelvis puts its toe down at toe-off with this body's knee already locked): per frame the drop
    that brings each heel-planted ankle within `keep` of the leg's length, widened over ±8 frames and smoothed over ±10 (a
    walk's hips then sit a steady few centimetres lower, not bobbing with each step)."""
    n = len(frames)
    con = clip.get("contacts") or {}
    need = [0.0] * n
    for side in "lr":
        thigh, calf, foot, ball = (f"{x}_{side}" for x in ("thigh", "calf", "foot", "ball"))
        R = keep * (t.L(thigh) + vlen(vsub(t.head[foot], t.head[calf])))
        heel = con.get(f"heel_{side}", "0" * n)
        toe = con.get(f"toe_{side}", "0" * n)
        for i, fr in enumerate(frames):
            if heel[i] != "1":         # a toe-only frame reaches by raising the heel (clean_feet), not by lowering her
                continue
            H = t.fk(fr["rot"], fr["pelvis"])
            hip, ank, tp = H[thigh], H[foot], H[ball]
            tz = t.ankle_h if heel[i] == "1" else ank[2] - (tp[2] - t.ball_h)
            hz2 = R * R - (hip[0] - ank[0]) ** 2 - (hip[1] - ank[1]) ** 2
            if hz2 <= 0:
                continue
            d = (hip[2] - tz) - math.sqrt(hz2)
            need[i] = max(need[i], d)
    wide = [max(need[max(0, i - 8):i + 9]) for i in range(n)]
    pos = sorted(x for x in need if x > 0)
    base = pos[int(0.4 * len(pos))] if pos else 0.0     # the body's usual drop: kept through turns too, so she doesn't rise
    wide = [max(base, x) for x in wide]
    sm = [sum(wide[max(0, i - 10):i + 11]) / len(wide[max(0, i - 10):i + 11]) for i in range(n)]
    for fr, d in zip(frames, sm):
        if d > 0:
            p = fr["pelvis"]
            fr["pelvis"] = (p[0], p[1], p[2] - d)
    notes["hips_dropped_cm"] = round(100 * max(sm), 1) if sm else 0.0


def on_spot(clip):
    """The clip with its travel taken out: the straight line from the first frame's hips to the last's is subtracted
    from the hips and the feet (sway and bob stay), as Thread's own preview does (motionClip.ts, inPlace). The feet
    then glide back under her like a treadmill's, so clean_feet is off for such a clip."""
    n = clip["frames"]
    if n < 2:
        return clip
    a, z = clip["hips"][0], clip["hips"][-1]
    sub = lambda p, i: (p[0] - (a[0] + (z[0] - a[0]) * i / (n - 1)), p[1] - (a[1] + (z[1] - a[1]) * i / (n - 1)), p[2])  # noqa: E731
    out = dict(clip)
    out["hips"] = [sub(p, i) for i, p in enumerate(clip["hips"])]
    out["feet"] = {k: [sub(p, i) for i, p in enumerate(v)] for k, v in clip["feet"].items()}
    return out


HEAD_NECK_SHARE = 0.4   # of a head turn, what the neck takes (the rest is the head's own)


def head_quat(yaw, pitch, roll):
    """A Performer head turn (performance_lib's directions) as a quaternion in canonical axes (z up, facing -y,
    left +x): yaw about z, then pitch (+ chin up) about x, then roll about y, the same as performance_lib.head_matrix."""
    return qnorm(qmul(qmul(qaxis((0, 0, 1), yaw), qaxis((1, 0, 0), -pitch)), qaxis((0, 1, 0), roll)))


def add_head(t, fr, yaw, pitch, roll, notes=None, limits=True):
    """A take's head.* turn added on top of a body clip's own neck and head: turned in the chest's frame (so a yaw is
    a look to her left whichever way she walks), shared between neck_01 and head, then held to the Performer's range."""
    W = fr["rot"]
    if not (yaw or pitch or roll) or "head" not in W or "neck_01" not in W or "spine_03" not in W:
        return
    C = qmul(W["spine_03"], qconj(t.R["spine_03"]))          # the chest's turn from rest
    R = qmul(qmul(C, head_quat(yaw, pitch, roll)), qconj(C))  # the head turn, in the world, as the chest sees it
    Rn = qslerp((1.0, 0.0, 0.0, 0.0), R, HEAD_NECK_SHARE)
    W["neck_01"] = qnorm(qmul(Rn, W["neck_01"]))
    W["head"] = qnorm(qmul(R, W["head"]))
    if limits:
        for b in ("neck_01", "head"):
            p = CANON_PARENT[b]
            rel = qmul(qconj(qmul(W[p], qconj(t.R[p]))), qmul(W[b], qconj(t.R[b])))
            rel2, held = limit_joint(b, rel)
            if held:
                head_world = W["head"]
                W[b] = qmul(qmul(qmul(W[p], qconj(t.R[p])), rel2), t.R[b])
                if b == "neck_01":
                    W["head"] = head_world   # the head keeps where it looks; its own limit is checked next
                if notes is not None:
                    notes["head_held"] = notes.get("head_held", 0) + 1


def local_pose(t, W, pelvis_head):
    """Blender pose-bone values: {bone: (quaternion, location)}; location only for the pelvis."""
    out = {}
    for n in t.order:
        p = t.rest[n]["parent"]
        if p is None:
            out[n] = ((1.0, 0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
            continue
        rel = qmul(qconj(t.R[p]), t.R[n])
        basis = qnorm(qmul(qconj(rel), qmul(qconj(W[p]), W[n])))
        loc = (0.0, 0.0, 0.0)
        if n == "pelvis":
            chain = qmul(W[p], rel)  # its world rotation with no basis rotation
            loc = qrot(qconj(chain), vsub(pelvis_head, t.head[n]))
        out[n] = (basis, loc)
    return out


def foot_slide(t, frames, clip):
    """Measured: how far (cm) each contact point travels across the floor while the clip says it is down, at most."""
    con = clip.get("contacts") or {}
    worst = 0.0
    for side in "lr":
        for kind, bone in (("heel", f"foot_{side}"), ("toe", f"ball_{side}")):
            flags = [int(c) for c in con.get(f"{kind}_{side}", "")]
            for r0, r1 in _runs(flags):
                pts = [t.fk(frames[i]["rot"], frames[i]["pelvis"])[bone] for i in range(r0, r1)]
                worst = max(worst, max(math.hypot(p[0] - pts[0][0], p[1] - pts[0][1]) for p in pts) * 100)
    return round(worst, 2)


# ── The CMU library index ────────────────────────────────────────────────────────────────────────────────────────

CMU_CREDIT = ("The data used in this project was obtained from mocap.cs.cmu.edu. The database was created with funding "
              "from NSF EIA-0196217. BVH conversion by B. Hahne (cgspeed.com).")
# Words a search should also match: the library says "Sexy Lady Walk", the owner says "catwalk". Curated by looking at
# the clips (docs/motion.md); 137_04 "Cat Walk" is someone walking like a cat, so it is not a catwalk.
# The professional walks lead (ranked by eye on Elin's body, 2026-12-27: docs/motion.md "Runway walks"); CMU's after
_RUNWAY = ["bandai-2-walk-feminine-003", "bandai-2-walk-feminine-010", "bandai-2-walk-feminine-019", "bandai-1-walk-feminine-002"]
TAGS = {
    "catwalk": _RUNWAY + ["137_38", "91_30", "142_18", "137_24", "142_10"],
    "runway": _RUNWAY + ["137_38", "91_30", "142_18", "137_24", "142_10"],
    "model": _RUNWAY + ["137_38", "91_30", "142_18", "137_24"],
    "strut": ["100style-strutting", "137_38", "91_30", "142_18", "142_04", "08_07"],
    "female": ["137_24", "137_38", "106_01", "111_01"],
    "graceful": ["137_24"],
    "confident": ["82_09", "142_04"],
    "normal": ["137_29", "35_01", "08_01"],
}
SYNONYMS = {"catwalk": ("catwalk", "cat-walk", "runway", "fashion", "model", "modelwalk"), "strut": ("strut", "swagger", "sexy", "stride"),
            "walk": ("walk", "walking", "walks", "stroll"), "run": ("run", "running", "jog", "jogging")}
_IDX_LINE = re.compile(r"^(\d{1,3})_(\d{2})\s+(.*\S)\s*$")
_SUBJ_LINE = re.compile(r"^Subject #(\d+)\s*\((.*)\)\s*$")


def parse_cmu_index(text):
    """The index Bruce Hahne compiled (cmu-mocap-index-text.txt) as entries {id, subject, trial, description, about}."""
    out, about = [], ""
    for line in text.splitlines():
        m = _SUBJ_LINE.match(line.strip())
        if m:
            about = m.group(2).strip()
            continue
        m = _IDX_LINE.match(line.strip())
        if m:
            s, tr, d = int(m.group(1)), int(m.group(2)), m.group(3).strip()
            out.append({"id": f"cmu-{s:02d}_{tr:02d}", "subject": s, "trial": tr, "description": d, "about": about})
    return out


def words(s):
    return [w for w in re.split(r"[^a-z0-9]+", s.lower()) if w]


def search(entries, q, limit=20):
    """Library entries for a few words, best first: a word in the description counts most, in the subject's line less;
    the curated tags (catwalk, runway, strut…) lift the clips they name."""
    qw = words(q)
    if not qw:
        return []
    expand = []
    for w in qw:
        group = next((k for k, syn in SYNONYMS.items() if w in syn or w == k), None)
        expand.append((w, SYNONYMS.get(group, (w,)) if group else (w,), group))
    scored = []
    for e in entries:
        dw, aw = set(words(e["description"])), set(words(e.get("about", "")))
        key = e["id"].replace("cmu-", "")
        score = 0.0
        for w, syn, group in expand:
            if any(x in dw for x in syn):
                score += 3
            elif any(x in aw for x in syn):
                score += 1
            tag = group if group in TAGS else (w if w in TAGS else None)
            if tag and key in TAGS[tag]:
                score += 4 + (len(TAGS[tag]) - TAGS[tag].index(key)) * 0.2
        if "unknown" in dw or e["description"].endswith(".amc") or "bad" in dw:
            score -= 2
        if score > 0:
            scored.append((score, -e.get("subject", 0), e))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [dict(e, score=round(sc, 2)) for sc, _, e in scored[:limit]]


# ── Styled walks from professional captures (deploy/motion.sh --fetch-styles brings them to the drive and the library)
BANDAI_CREDIT = ("Bandai Namco Research Motion Dataset (Bandai Namco Research Inc., 2022), CC BY-NC 4.0: "
                 "github.com/BandaiNamcoResearchInc/Bandai-Namco-Research-Motiondataset; Kobayashi et al., "
                 "\"Motion Capture Dataset for Practical Use of AI-based Motion Editing and Stylization\", 2023")
STYLE100_CREDIT = ("100STYLE (Ian Mason, Sebastian Starke, Taku Komura, \"Real-Time Style Modelling of Human Locomotion via "
                   "Feature-Wise Transformations and Local Motion Phases\", 2022), CC BY 4.0: zenodo.org/records/8127870")
SOURCES = {
    "bandai": {"map": BANDAI_MAP, "unit_m": 0.01, "rest": "mean", "skip_first": False, "credit": BANDAI_CREDIT,
               "licence": "CC BY-NC 4.0", "root": "bandai-namco"},
    "100style": {"map": STYLE100_MAP, "unit_m": 0.01, "rest": "zero", "skip_first": False, "credit": STYLE100_CREDIT,
                 "licence": "CC BY 4.0", "root": "100style"},
}


def _bn(ds, style, n, title, about):
    return {"id": f"bandai-{ds}-walk-{style}-{n:03d}", "source": "bandai", "title": title, "description": title, "about": about,
            "file": f"Bandai-Namco-Research-Motiondataset-{ds}/data/dataset-{ds}_walk_{style}_{n:03d}.bvh"}


def _st(style, title, about, start, stop):
    return {"id": f"100style-{style.lower()}", "source": "100style", "title": title, "description": title, "about": about,
            "file": f"100STYLE/{style}/{style}_FW.bvh", "window": [start, stop], "src_fps": 60}


# Each 100STYLE window is its forward-walking stretch (Frame_Cuts.csv, FW_START..FW_STOP, 60 fps frames).
STYLED = [
    _bn(2, "feminine", 3, "Feminine walk, professional actor A (Bandai Namco)", "studio motion capture, professional actor"),
    _bn(2, "feminine", 10, "Feminine walk, professional actor B (Bandai Namco)", "studio motion capture, professional actor"),
    _bn(2, "feminine", 19, "Feminine walk, professional actor C (Bandai Namco)", "studio motion capture, professional actor"),
    _bn(1, "feminine", 2, "Feminine walk (Bandai Namco dataset 1)", "studio motion capture, professional actor"),
    _bn(1, "proud", 1, "Proud walk (Bandai Namco dataset 1)", "studio motion capture, professional actor"),
    _bn(2, "normal", 10, "Normal walk (Bandai Namco)", "studio motion capture, professional actor"),
    _bn(2, "youthful", 5, "Youthful walk (Bandai Namco)", "studio motion capture, professional actor"),
    _st("Strutting", "Strutting walk: swagger, leant slightly back, arms swinging freely (100STYLE)", "one performer, 100 styles",
        508, 8453),
    _st("Proud", "Proud walk: straight back, arms swinging a little as if marching (100STYLE)", "one performer, 100 styles",
        497, 6181),
    _st("CrossOver", "Cross-over walk: each foot steps in front of the other leg (100STYLE)", "one performer, 100 styles",
        402, 9772),
    _st("Neutral", "Neutral walk (100STYLE)", "one performer, 100 styles", 327, 7445),
]
# Captured turns (Bandai Namco dataset 2's walk-turn content, feminine style): a quarter turn while walking, for
# walk_path's provisional half turn at each end of a path (until a path-following motion model lands).
TURNS = [
    {"id": f"bandai-2-turn-{d}-feminine-{n:03d}", "source": "bandai", "title": f"Feminine walk turning {d} (Bandai Namco)",
     "description": f"Feminine walk turning {d} 90 degrees (Bandai Namco)", "about": "studio motion capture, professional actor",
     "file": f"Bandai-Namco-Research-Motiondataset-2/data/dataset-2_walk-turn-{d}_feminine_{n:03d}.bvh",
     "rest_from": "Bandai-Namco-Research-Motiondataset-2/data/dataset-2_walk_feminine_003.bvh"}
    for d in ("left", "right") for n in (1,)
]
STYLED_BY_ID = {e["id"]: e for e in STYLED + TURNS}


def styled_clip(entry, path, fps=24, rate=1.0, start_s=None, end_s=None, rest_path=None):
    """A styled walk (STYLED) from its BVH → a clip (its whole take, or its forward-walking window, from start_s)."""
    src = SOURCES[entry["source"]]
    b = parse_bvh(open(path).read())
    if "window" in entry:
        a, z = (w / entry["src_fps"] for w in entry["window"])
        start_s, end_s = a + (start_s or 0.0), min(z, end_s + a if end_s is not None else z)
    meta = {"id": entry["id"], "source": {"kind": entry["source"], "title": entry["title"], "credit": src["credit"],
                                         "licence": src["licence"]}}
    rb = parse_bvh(open(rest_path).read()) if rest_path else None
    return clip_from_bvh(b, mapping=src["map"], unit_m=src["unit_m"], fps=fps, start_s=start_s, end_s=end_s,
                         skip_first=src["skip_first"], meta=meta, rate=rate, rest=src["rest"], rest_bvh=rb)


def cmu_path(entry_id):
    """Where a CMU trial lives in the una-dinosauria/cmu-mocap mirror of the BVH release: data/137/137_38.bvh."""
    m = re.fullmatch(r"cmu-(\d{1,3})_(\d{2})", entry_id or "")
    if not m:
        raise BadInput(f"not a CMU clip id: {entry_id!r} (e.g. cmu-137_38)")
    s = int(m.group(1))
    return f"data/{s:03d}/{s:02d}_{m.group(2)}.bvh"


__all__ = [n for n in dir() if not n.startswith("_")]
_ = os
