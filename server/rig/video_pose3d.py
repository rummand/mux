"""A video → the walker's 3D joints, per frame, by the "rtmw-motionbert" engine (docs/motion.md): RTMW whole-body 2D
joints with a YOLOX person detector (both Apache-2.0, OpenMMLab, through rtmlib on onnxruntime), lifted to 3D by
MotionBERT (Apache-2.0; its 3D-pose weights are trained on Human3.6M, see the licences in docs/motion.md). Runs in the
pose3d venv (deploy/pose3d.sh --setup), never inside the scene server's own Python.

  python video_pose3d.py <video> <out.json> <models dir> [--max-seconds 30] [--focal PX] [--keep-2d PATH]

<models dir> holds det.onnx (YOLOX), rtmw.onnx (RTMW) and motionbert/ (MotionBERT's lib/ and best_epoch.bin).
Writes what video_pose.py writes ({fps, size, frames: [[[x, y, z] × 33] | null], found}, MediaPipe-style world points
in metres about the hips, x right, y down, z away; the hands' knuckles from RTMW's hand points) plus {engine, root:
the hips' path by perspective, focal, focal_how, slide, stance, curl: {l, r} finger curl in degrees per frame}. Prints counts only; nothing about the video's content.
"""
import json, os, sys, time

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import pose3d_lib as P3  # noqa: E402


def say(*a):
    print("MUX", *a, flush=True)


def detect_2d(video, models, max_s):
    """Every frame's walker: 17 H36M points [x, y, score] and the other parts (feet, hands, ears), or None where no one
    is kept."""
    import cv2
    from rtmlib import YOLOX, RTMPose
    det = YOLOX(os.path.join(models, "det.onnx"), model_input_size=(640, 640), backend="onnxruntime", device="cpu")
    pose = RTMPose(os.path.join(models, "rtmw.onnx"), model_input_size=(288, 384), backend="onnxruntime", device="cpu")
    cap = cv2.VideoCapture(video)
    if not cap.isOpened():
        return None
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    if not 5 <= fps <= 120:
        fps = 30.0
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    want = int(max_s * fps)
    seq, feet, size, prev, i, lost = [], [], None, None, 0, 0
    while i < want:
        ok, bgr = cap.read()
        if not ok:
            break
        size = [bgr.shape[1], bgr.shape[0]]
        boxes = det(bgr)
        box = P3.pick_box([list(b) for b in boxes], prev, size) if len(boxes) else None
        if box is None and prev is not None:
            lost += 1
            if lost > fps:                       # gone for a second: pick afresh
                prev = None
        if box is not None:
            kp, sc = pose(bgr, bboxes=[box])
            prev, lost = box, 0
            seq.append(P3.coco_to_h36m(kp[0].tolist(), sc[0].tolist()))
            feet.append(P3.parts2d(kp[0].tolist(), sc[0].tolist()))
        else:
            seq.append(None)
            feet.append(None)
        i += 1
        if i % 30 == 0:
            say("frame", i, min(total, want) if total else 0)
    cap.release()
    return {"fps": fps, "size": size, "seq": seq, "feet": feet}


def load_motionbert(mb_dir):
    import torch
    from functools import partial
    sys.path.insert(0, mb_dir)
    from lib.model.DSTformer import DSTformer
    m = DSTformer(dim_in=3, dim_out=3, dim_feat=256, dim_rep=512, depth=5, num_heads=8, mlp_ratio=4,
                  norm_layer=partial(torch.nn.LayerNorm, eps=1e-6), maxlen=243, num_joints=17)
    ck = torch.load(os.path.join(mb_dir, "best_epoch.bin"), map_location="cpu", weights_only=False)
    state = {k.replace("module.", "", 1): v for k, v in ck["model_pos"].items()}
    m.load_state_dict(state, strict=True)
    m.eval()
    return m


def lift(model, inp):
    """MotionBERT over 243-frame windows, each averaged with its mirror (as MotionBERT's own inference does)."""
    import torch
    n = len(inp)
    parts = []
    with torch.no_grad():
        for a, b, wts in P3.windows(n):
            x = torch.tensor([inp[a:b]], dtype=torch.float32)
            y1 = model(x)
            xf = x.clone()
            xf[..., 0] *= -1
            xf = xf[:, :, list(P3.FLIP), :]
            y2 = model(xf)
            y2[..., 0] *= -1
            y2 = y2[:, :, list(P3.FLIP), :]
            parts.append((a, b, wts, ((y1 + y2) / 2)[0].tolist()))
    return P3.stitch(parts, n)


def main(argv):
    video, out, models = argv[:3]
    max_s = float(argv[argv.index("--max-seconds") + 1]) if "--max-seconds" in argv else 30.0
    focal = float(argv[argv.index("--focal") + 1]) if "--focal" in argv else None
    t0 = time.time()
    got = detect_2d(video, models, max_s)
    if got is None:
        say("error the video could not be opened")
        return 3
    seq, feet = got["seq"], got["feet"]
    found = sum(1 for f in seq if f is not None)
    say("joints2d", found, "of", len(seq), "frames in %.1f s" % (time.time() - t0))
    if "--keep-2d" in argv:
        json.dump({"fps": got["fps"], "size": got["size"], "seq": seq, "feet": feet}, open(argv[argv.index("--keep-2d") + 1], "w"))
    if found < max(2, 0.6 * len(seq)):
        json.dump({"fps": got["fps"], "size": got["size"], "frames": [None] * len(seq), "found": found, "engine": "rtmw-motionbert"},
                  open(out, "w"))
        say("landmarks", found, "of", len(seq), "frames: too few with a person")
        return 4
    # only what can be read: a far or unclear walker's frames are cut at the ends and filled inside
    ok = P3.readable(seq, got["size"])
    a, b = P3.keep_span(ok, got["fps"])
    seq, feet, ok = seq[a:b], feet[a:b], ok[a:b]
    seq = [f if k else None for f, k in zip(seq, ok)]
    feet = [f if k else None for f, k in zip(feet, ok)]
    found = sum(1 for f in seq if f is not None)
    say("readable", found, "of", b - a, "frames kept (cut %d at the start, %d at the end)" % (a, len(got["seq"]) - b))
    full, _ = P3.fill_gaps(seq)
    ft, _ = P3.fill_gaps(feet)
    t1 = time.time()
    model = load_motionbert(os.path.join(models, "motionbert"))
    pose3d = lift(model, P3.mb_input(full, got["size"]))
    say("lifted", len(pose3d), "frames in %.1f s" % (time.time() - t1))
    L = P3.landmarks_from_lift(pose3d, full, ft, got["size"], got["fps"], focal=focal)
    frames = [L["frames"][i] if seq[i] is not None else None for i in range(len(seq))]
    res = {"fps": got["fps"], "size": got["size"], "frames": frames, "found": found, "engine": "rtmw-motionbert",
           "root": [[round(c, 4) for c in p] for p in L["root"]], "focal": round(L["focal"], 1), "focal_how": L["focal_how"],
           "slide": L["slide"], "stance": L["stance"], "steps": L["steps"], "step_speed": L["step_speed"],
           "focal_fit": L["focal_fit"], "up_tilt_deg": L["up_tilt_deg"], "curl": L["curl"], "legs_held": L["legs_held"], "steps_how": L["steps_how"],
           "cut": [a, len(got["seq"]) - b]}
    json.dump(res, open(out, "w"), separators=(",", ":"))
    say("landmarks", found, "of", len(seq), "frames at %.2f fps; focal %s (%s; a standing foot's fit says %s), %d steps; legs %s" %
        (got["fps"], res["focal"], res["focal_how"], res["focal_fit"], res["steps"], json.dumps(res["legs_held"])))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
