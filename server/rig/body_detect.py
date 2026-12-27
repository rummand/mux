# Outline and joints of the person in each photo, for the body fit (docs/body-fit.md). Runs in ~/.mux/body-fit-venv:
#   outline: BiRefNet (MIT) through rembg (MIT) on onnxruntime; joints: RTMW whole-body (Apache-2.0, OpenMMLab) with a
#   YOLOX person detector (Apache-2.0) through rtmlib (Apache-2.0). Weights download to the drive (U2NET_HOME,
#   TORCH_HOME set by deploy/body-fit.sh). Writes <name>_mask.png (0/255) and <name>.json (COCO-WholeBody keypoints,
#   scores, size) next to nothing else; prints only sizes, timings and scores.
# Usage: python body_detect.py <inbox dir> <out dir>
import json, os, sys, time, glob
import numpy as np
import cv2


def say(*a):
    print("MUX", *a, flush=True)


def outline(img_bgr, session):
    from rembg import remove
    from PIL import Image
    rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)
    m = remove(Image.fromarray(rgb), session=session, only_mask=True)
    m = np.array(m)
    m = (m > 127).astype(np.uint8)
    # keep the biggest blob (the person), fill holes
    n, lab, stats, _ = cv2.connectedComponentsWithStats(m, 8)
    if n > 1:
        k = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        m = (lab == k).astype(np.uint8)
    return m * 255


def joints(img_bgr, model):
    kp, sc = model(img_bgr)
    if kp is None or len(kp) == 0:
        return None, None
    # the most confident, biggest person
    areas = [(np.ptp(k[:, 0]) * np.ptp(k[:, 1])) * float(np.mean(s[:23])) for k, s in zip(kp, sc)]
    i = int(np.argmax(areas))
    return kp[i], sc[i]


def main():
    inbox, out = sys.argv[1], sys.argv[2]
    from rembg import new_session
    from rtmlib import Wholebody
    t0 = time.time()
    seg = new_session(os.environ.get("BODYFIT_SEG", "birefnet-general"))
    pose = Wholebody(to_openpose=False, mode=os.environ.get("BODYFIT_POSE_MODE", "performance"), backend="onnxruntime", device="cpu")
    say("models loaded in %.1f s" % (time.time() - t0))
    for f in sorted(glob.glob(os.path.join(inbox, "*.jpg")) + sorted(glob.glob(os.path.join(inbox, "*.png"))) + sorted(glob.glob(os.path.join(inbox, "*.webp")))):
        name = os.path.splitext(os.path.basename(f))[0]
        img = cv2.imread(f, cv2.IMREAD_COLOR)
        if img is None:
            say("unreadable", name); continue
        h, w = img.shape[:2]
        t = time.time(); m = outline(img, seg); ts = time.time() - t
        t = time.time(); kp, sc = joints(img, pose); tp = time.time() - t
        cv2.imwrite(os.path.join(out, name + "_mask.png"), m)
        cv2.imwrite(os.path.join(out, name + ".jpg"), img)
        if kp is None:
            say(name, f"{w}x{h}", "no person found"); continue
        json.dump({"name": name, "size": [w, h], "keypoints": np.asarray(kp).tolist(), "scores": np.asarray(sc).tolist()},
                  open(os.path.join(out, name + ".json"), "w"))
        body = np.asarray(sc[:23])
        say(name, f"{w}x{h}", "outline %.1f s (%.0f%% of the frame)" % (ts, 100 * (m > 0).mean()),
            "joints %.1f s, body joints seen %d/23, mean score %.2f" % (tp, int((body > 0.4).sum()), float(body.mean())))
    say("done")


if __name__ == "__main__":
    main()
