"""A video → 3D landmarks of the one person in it, per frame (MediaPipe Pose Landmarker, Apache-2.0), for motion_lib's
clip_from_landmarks. Runs in the motion venv (deploy/motion.sh --setup), never inside the scene server's own Python.

  python video_pose.py <video> <out.json> <pose_landmarker.task> [--max-seconds 30]

Writes {"fps", "size": [w, h], "frames": [[[x, y, z] × 33] | null], "found": n}: world landmarks in metres about the
hips (x right, y down, z away from the camera). Prints one line of counts; nothing about the video's content.
"""
import json, sys


def main(argv):
    video, out, model = argv[:3]
    max_s = float(argv[argv.index("--max-seconds") + 1]) if "--max-seconds" in argv else 30.0
    import cv2
    import mediapipe as mp
    from mediapipe.tasks import python as mpt
    from mediapipe.tasks.python import vision

    cap = cv2.VideoCapture(video)
    if not cap.isOpened():
        print("MUX error the video could not be opened")
        return 3
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if not 5 <= fps <= 120:
        fps = 30.0
    opts = vision.PoseLandmarkerOptions(base_options=mpt.BaseOptions(model_asset_path=model), running_mode=vision.RunningMode.VIDEO,
                                        num_poses=1, min_pose_detection_confidence=0.5, min_tracking_confidence=0.5)
    frames, size, i = [], None, 0
    with vision.PoseLandmarker.create_from_options(opts) as lm:
        while True:
            ok, bgr = cap.read()
            if not ok or i >= max_s * fps:
                break
            size = [bgr.shape[1], bgr.shape[0]]
            img = mp.Image(image_format=mp.ImageFormat.SRGB, data=cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
            r = lm.detect_for_video(img, int(round(i * 1000 / fps)))
            if r.pose_world_landmarks:
                frames.append([[round(p.x, 4), round(p.y, 4), round(p.z, 4)] for p in r.pose_world_landmarks[0]])
            else:
                frames.append(None)
            i += 1
            if i % 60 == 0:
                print(f"MUX frame {i} {min(total, int(max_s * fps)) if total else 0}", flush=True)
    cap.release()
    found = sum(1 for f in frames if f)
    json.dump({"fps": fps, "size": size, "frames": frames, "found": found}, open(out, "w"), separators=(",", ":"))
    print(f"MUX landmarks {found} of {len(frames)} frames at {fps:.2f} fps")
    return 0 if found else 4


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
