"""Where in a video one person walks toward the camera, whole and facing it (in at least 85 % of the samples, with no
cut in 90 % of the gaps, whole at both ends): the stretch to learn a walk from
(deploy/pose3d.sh --yt-pick). Runs in the pose3d venv; reads a few frames a second with the person detector and RTMW.

  python pose3d_scan.py <video> <models dir> [--seconds 6] [--rate 3]

Prints one JSON line: {best: {start, end, score} | null, samples, single, whole, frontal, growing}. Numbers only:
nothing about what is in the picture beyond them.
"""
import json, os, sys

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import pose3d_lib as P3  # noqa: E402


def sample_ok(boxes, kp, sc, size):
    """(single, whole, frontal, height share) for one sample: one person clearly the biggest (the next under half its
    height), the whole body in the picture (ankles seen, the box off the bottom edge), and facing the camera (the left
    shoulder on the picture's right, both eyes seen)."""
    w, h = size
    hs = sorted(((b[3] - b[1]) for b in boxes), reverse=True)
    single = len(hs) >= 1 and (len(hs) == 1 or hs[1] < 0.5 * hs[0])
    C = P3.COCO
    whole = sc[C["ankle_l"]] > 3 and sc[C["ankle_r"]] > 3 and sc[C["nose"]] > 3 and max(kp[C["ankle_l"]][1], kp[C["ankle_r"]][1]) < 0.985 * h
    frontal = kp[C["shoulder_l"]][0] > kp[C["shoulder_r"]][0] and sc[C["eye_l"]] > 3 and sc[C["eye_r"]] > 3
    return bool(single), bool(whole), bool(frontal), float(hs[0] / h if hs else 0.0)


def merge_picks(pick, found):
    """The private list of picks: earlier ones first, then each new video once, the best stretch first. Prints counts
    and scores only (never a video's address)."""
    old = json.load(open(pick)) if os.path.exists(pick) and os.path.getsize(pick) else []
    old = old if isinstance(old, list) else [old]
    new = sorted((json.loads(x) for x in open(found) if x.strip()), key=lambda p: -p["score"])
    ids = {p["id"] for p in old}
    lst = old + [p for p in new if p["id"] not in ids]
    json.dump(lst, open(pick, "w"))
    print("  picks: %d kept (%d new); scores %s" % (len(lst), len(lst) - len(old), [round(p.get("score", 0), 2) for p in lst]))
    return lst


def main(argv):
    if argv and argv[0] == "--merge-picks":
        merge_picks(argv[1], argv[2])
        return 0
    import cv2
    from rtmlib import YOLOX, RTMPose
    video, models = argv[:2]
    secs = float(argv[argv.index("--seconds") + 1]) if "--seconds" in argv else 6.0
    rate = float(argv[argv.index("--rate") + 1]) if "--rate" in argv else 3.0
    det = YOLOX(os.path.join(models, "det.onnx"), model_input_size=(640, 640), backend="onnxruntime", device="cpu")
    pose = RTMPose(os.path.join(models, "rtmw.onnx"), model_input_size=(288, 384), backend="onnxruntime", device="cpu")
    cap = cv2.VideoCapture(video)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    step = max(1, int(round(fps / rate)))
    rows, i, prev = [], 0, None
    while True:
        ok, bgr = cap.read()
        if not ok:
            break
        if i % step == 0:
            size = (bgr.shape[1], bgr.shape[0])
            boxes = [[float(x) for x in b] for b in det(bgr)]
            box = P3.pick_box(boxes, None, size) if boxes else None
            if box is None:
                rows.append((i / fps, False, False, False, 0.0, False))
            else:
                kp, sc = pose(bgr, bboxes=[box])
                s, wh, fr, hh = sample_ok(boxes, kp[0].tolist(), sc[0].tolist(), size)
                cont = prev is not None and P3.iou(box, prev) > 0.3     # no cut between samples
                rows.append((i / fps, s, wh, fr, hh, cont))
            prev = box
        i += 1
    cap.release()
    n = int(secs * rate)
    best = None
    for a in range(0, max(0, len(rows) - n) + 1):
        win = rows[a:a + n]
        good = sum(1 for r in win if r[1] and r[2] and r[3])
        cont = sum(1 for r in win[1:] if r[5])
        if len(win) < n or good < 0.85 * n or cont < 0.9 * (n - 1) or not (win[0][2] and win[-1][2]):
            continue
        grow = win[-1][4] - win[0][4]                     # walking toward the camera: the person gets bigger
        score = grow + 0.5 * sum(r[4] for r in win) / n + 0.5 * good / n
        if best is None or score > best["score"]:
            best = {"start": round(win[0][0], 2), "end": round(win[-1][0] + 1 / rate, 2), "score": round(score, 3),
                    "height_from": round(win[0][4], 2), "height_to": round(win[-1][4], 2)}
    print(json.dumps({"best": best, "samples": len(rows), "single": sum(r[1] for r in rows), "whole": sum(r[2] for r in rows),
                      "frontal": sum(r[3] for r in rows)}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
