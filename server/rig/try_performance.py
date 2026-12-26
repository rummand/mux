"""A real Performer render, end to end: a take to the scene server (or through mux), polled, the clip saved.

    python3 server/rig/try_performance.py --base http://127.0.0.1:8319/v1 --out DIR
    python3 server/rig/try_performance.py --base http://127.0.0.1:7070/v1 --key-file KEYFILE --out DIR [--take take.json]

The default take is 5 s at 24 fps: a snarl, the tongue out, a look and a head turn to the character's left and a nod,
back to neutral (the phase-0 snarl_tongue.json as tracks, with head and gaze). Prints seconds, peak memory, frames and
size, and writes performer.mp4 and stats.json into --out. Standard library only.
"""
import argparse, json, os, sys, time, urllib.error, urllib.request

SNARL = {"noseSneerLeft": 1, "noseSneerRight": 1, "mouthUpperUpLeft": 0.9, "mouthUpperUpRight": 0.9, "browDownLeft": 0.9, "browDownRight": 0.9,
         "cheekSquintLeft": 0.6, "cheekSquintRight": 0.6, "eyeSquintLeft": 0.5, "eyeSquintRight": 0.5, "mouthStretchLeft": 0.4,
         "mouthStretchRight": 0.4, "mouthLowerDownLeft": 0.5, "mouthLowerDownRight": 0.5, "jawOpen": 0.12}
TONGUE = {"jawOpen": 0.55, "tongueOut": 1, "browDownLeft": 0.6, "browDownRight": 0.6, "noseSneerLeft": 0.4, "noseSneerRight": 0.4,
          "mouthUpperUpLeft": 0.5, "mouthUpperUpRight": 0.5}


def default_take():
    """snarl_tongue.json's keys (frames 1, 18, 32, 52, 68, 92, 110 at 24 fps) as tracks, eased, with head and gaze."""
    times = [0.0, 0.7, 1.3, 2.1, 2.8, 3.8, 4.5]
    poses = [{}, {}, SNARL, SNARL, TONGUE, TONGUE, {}]
    names = sorted(set(SNARL) | set(TONGUE))
    tracks = {n: [[t, p.get(n, 0), "easeInOut"] for t, p in zip(times, poses)] for n in names}
    tracks["eyeBlinkLeft"] = tracks["eyeBlinkRight"] = [[0, 0], [1.0, 0], [1.08, 1], [1.16, 0], [4.7, 0], [4.78, 1], [4.86, 0]]
    tracks["gaze.x"] = [[0, 0, "easeInOut"], [3.0, 0, "easeInOut"], [3.4, 0.7, "hold"], [4.2, 0.7, "easeInOut"], [4.6, 0]]
    tracks["head.yaw"] = [[0, 0, "easeInOut"], [3.0, 0, "easeInOut"], [3.6, 25, "hold"], [4.2, 25, "easeInOut"], [5, 0]]
    tracks["head.pitch"] = [[0, 0, "easeInOut"], [0.8, -6, "easeInOut"], [1.6, 0]]
    return {"take": {"fps": 24, "seconds": 5, "tracks": tracks}, "size": "768x1344", "framing": "head-and-shoulders", "quality": "final"}


def call(method, url, key, body=None, timeout=120):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"content-type": "application/json", **({"authorization": f"Bearer {key}"} if key else {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.headers.get("content-type", ""), r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("content-type", ""), e.read()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--key-file")
    ap.add_argument("--take", help="a JSON request body; default: the 5 s test take")
    ap.add_argument("--out", required=True)
    ap.add_argument("--timeout", type=float, default=1800)
    a = ap.parse_args()
    key = open(a.key_file).read().strip() if a.key_file else None
    body = json.load(open(a.take)) if a.take else default_take()
    os.makedirs(a.out, exist_ok=True)
    t0 = time.time()
    st, _, raw = call("POST", f"{a.base}/scenes/performances", key, body)
    if st != 202:
        print(f"  ✗ POST answered {st}: {raw[:300].decode(errors='replace')}")
        return 1
    jid = json.loads(raw)["id"]
    last = -1
    while True:
        st, _, raw = call("GET", f"{a.base}/scenes/performances/{jid}", key)
        j = json.loads(raw)
        if st != 200:
            print(f"  ✗ poll answered {st}: {j}")
            return 1
        p = int(100 * j.get("progress", 0))
        if p // 10 != last // 10:
            print(f"  {j['status']} {p}% ({time.time() - t0:.0f} s)", flush=True)
            last = p
        if j["status"] in ("succeeded", "failed", "cancelled"):
            break
        if time.time() - t0 > a.timeout:
            call("POST", f"{a.base}/scenes/performances/{jid}/cancel", key)
            print("  ✗ timed out: cancelled")
            return 1
        time.sleep(2)
    if j["status"] != "succeeded":
        print(f"  ✗ {j['status']}: {j.get('error')}")
        return 1
    st, ctype, clip = call("GET", f"{a.base}/scenes/performances/{jid}/video", key, timeout=600)
    if st != 200 or not ctype.startswith("video/mp4") or clip[4:8] != b"ftyp":
        print(f"  ✗ the clip: {st} {ctype} {len(clip)} bytes")
        return 1
    open(os.path.join(a.out, "performer.mp4"), "wb").write(clip)
    s = j.get("stats", {})
    json.dump(s, open(os.path.join(a.out, "stats.json"), "w"), indent=1)
    print(f"  ✓ {s.get('frames')} frames {s.get('size')} {s.get('framing')} {s.get('quality')}: {s.get('seconds')} s "
          f"(Blender {s.get('blender_seconds')} s, ffmpeg {s.get('encode_seconds')} s), peak {s.get('peak_gb')} GB, "
          f"{len(clip) / 1e6:.1f} MB, {time.time() - t0:.0f} s from the caller → {a.out}/performer.mp4")
    return 0


if __name__ == "__main__":
    sys.exit(main())
