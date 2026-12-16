"""A real scene render, end to end: a GLB and cameras to the scene server (or through mux), polled, the pictures saved.

    python3 server/scene/try_scene.py --base http://127.0.0.1:8319/v1 --set house --glb ~/.mux/scene-render/test/house.glb --quality draft --out DIR
    python3 server/scene/try_scene.py --base http://127.0.0.1:7070/v1 --key-file KEYFILE --set street --glb …/street.glb

--set picks the test cameras (house: the owner's side photo and a three-quarter view; street: down the street and from
a first floor). Prints seconds, peak memory and samples per render, checks each depth PNG is 16-bit with depth where
the set is, and writes colour-<camera>.png, depth-<camera>.png and stats.json into --out. Standard library only.
"""
import argparse, base64, json, math, os, sys, time, urllib.error, urllib.request

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import scene_lib as L  # noqa: E402


def look_at(pos, target):
    """A Sets camera quat (x, y, z, w) at pos looking at target, level (no roll): −z forward, +y up."""
    fx, fy, fz = (target[i] - pos[i] for i in range(3))
    n = math.sqrt(fx * fx + fy * fy + fz * fz)
    f = (fx / n, fy / n, fz / n)
    z = (-f[0], -f[1], -f[2])                 # the camera's +z points backward
    up = (0.0, 1.0, 0.0)
    x = (up[1] * z[2] - up[2] * z[1], up[2] * z[0] - up[0] * z[2], up[0] * z[1] - up[1] * z[0])
    xn = math.sqrt(sum(c * c for c in x))
    x = tuple(c / xn for c in x)
    y = (z[1] * x[2] - z[2] * x[1], z[2] * x[0] - z[0] * x[2], z[0] * x[1] - z[1] * x[0])
    m00, m01, m02 = x[0], y[0], z[0]
    m10, m11, m12 = x[1], y[1], z[1]
    m20, m21, m22 = x[2], y[2], z[2]
    tr = m00 + m11 + m22
    if tr > 0:
        s = math.sqrt(tr + 1.0) * 2
        return [(m21 - m12) / s, (m02 - m20) / s, (m10 - m01) / s, 0.25 * s]
    if m00 > m11 and m00 > m22:
        s = math.sqrt(1.0 + m00 - m11 - m22) * 2
        return [0.25 * s, (m01 + m10) / s, (m02 + m20) / s, (m21 - m12) / s]
    if m11 > m22:
        s = math.sqrt(1.0 + m11 - m00 - m22) * 2
        return [(m01 + m10) / s, 0.25 * s, (m12 + m21) / s, (m02 - m20) / s]
    s = math.sqrt(1.0 + m22 - m00 - m11) * 2
    return [(m02 + m20) / s, (m12 + m21) / s, 0.25 * s, (m10 - m01) / s]


CAMERAS = {
    # The prototype's camera (the owner's side photo): square on to the long glass side, a little below eye height
    "house": [{"id": "side", "pos": [0.4, 1.45, -19.5], "quat": [0.0, 1.0, 0.0, 0.0], "focalMm": 40, "sensorMm": [36, 24]},
              {"id": "corner", "pos": [11.0, 1.7, -13.0], "quat": look_at([11.0, 1.7, -13.0], [0.0, 1.6, 0.0]), "focalMm": 32, "sensorMm": [36, 24]}],
    "street": [{"id": "street", "pos": [-62.0, 1.6, 1.2], "quat": look_at([-62.0, 1.6, 1.2], [10.0, 5.0, -2.0]), "focalMm": 28, "sensorMm": [36, 24]},
               {"id": "window", "pos": [-20.0, 7.5, -6.5], "quat": look_at([-20.0, 7.5, -6.5], [15.0, 3.0, 12.0]), "focalMm": 24, "sensorMm": [36, 24]},
               {"id": "meadow", "pos": [12.0, 1.6, 55.0], "quat": look_at([12.0, 1.6, 55.0], [0.0, 5.0, 18.0]), "focalMm": 30, "sensorMm": [36, 24]}],
}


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
    ap.add_argument("--base", default="http://127.0.0.1:8319/v1")
    ap.add_argument("--key-file")
    ap.add_argument("--glb", required=True)
    ap.add_argument("--set", default="house", choices=sorted(CAMERAS))
    ap.add_argument("--quality", default="draft", choices=["draft", "final"])
    ap.add_argument("--size", default="1600x900")
    ap.add_argument("--sky", default="golden")
    ap.add_argument("--time")
    ap.add_argument("--ground", default="earth")
    ap.add_argument("--vegetation", type=float, default=0.0)
    ap.add_argument("--look", default="")
    ap.add_argument("--cameras", help="only these camera ids, comma-separated")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    key = open(a.key_file).read().strip() if a.key_file else None
    os.makedirs(a.out, exist_ok=True)
    cams = [c for c in CAMERAS[a.set] if not a.cameras or c["id"] in a.cameras.split(",")]
    body = {"glb_b64": base64.b64encode(open(a.glb, "rb").read()).decode(), "cameras": cams, "size": a.size,
            "sky": {"preset": a.sky, **({"time": a.time} if a.time else {})},
            "dress": {"ground": a.ground, "vegetation": a.vegetation, "look": a.look}, "quality": a.quality, "passes": ["colour", "depth"]}
    if not key:
        body["model"] = "scene-render"
    else:
        body["model"] = "scene-render"
    st, _, raw = call("POST", f"{a.base}/scenes/renders", key, body)
    if st != 202:
        sys.exit(f"✗ POST: {st} {raw[:300]!r}")
    job = json.loads(raw)
    print(f"  {job['id']} queued ({a.set}, {a.quality}, {a.size}, {a.sky}, {len(cams)} cameras)")
    t0 = time.time()
    while True:
        st, _, raw = call("GET", f"{a.base}/scenes/renders/{job['id']}", key)
        j = json.loads(raw)
        if j["status"] in ("succeeded", "failed", "cancelled"):
            break
        print(f"  {j['status']} {round(j['progress'] * 100)}%  {time.time() - t0:.0f} s", flush=True)
        time.sleep(3)
    if j["status"] != "succeeded":
        sys.exit(f"✗ {j['status']}: {j.get('error')}")
    s = j["stats"]
    print(f"  ✓ {s['seconds']} s, peak {s['peak_gb']} GB, {s['samples']} samples, {s.get('triangles')} triangles, device {s.get('device')}, plants {s.get('plants')}")
    for c in cams:
        for p in ("colour", "depth"):
            st, ctype, data = call("GET", f"{a.base}/scenes/renders/{job['id']}/{p}?camera={c['id']}", key)
            if st != 200 or ctype != "image/png":
                sys.exit(f"✗ {p} {c['id']}: {st} {data[:200]!r}")
            path = os.path.join(a.out, f"{p}-{c['id']}.png")
            open(path, "wb").write(data)
            if p == "depth":
                w, h, rows, text = L.read_png16(data)
                vals = [v for r in rows[::8] for v in r[::8] if v]
                print(f"    depth {c['id']}: {w}x{h} 16-bit, {100 * len(vals) / max(1, len(rows[::8]) * len(rows[0][::8])):.0f}% covered, "
                      f"{min(vals) if vals else 0} to {max(vals) if vals else 0} mm")
    json.dump(j, open(os.path.join(a.out, "stats.json"), "w"), indent=1)
    print(f"  wrote {a.out}")


if __name__ == "__main__":
    main()
