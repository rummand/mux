"""Check the body routes through a running mux (deploy/body-routes.sh): a shaped body GLB (default and a given build),
the age floor (422), and a fit to one photo, then that no photo is left on disk and none was logged. Standard library.

  python3 try_body_routes.py --base http://127.0.0.1:7070/v1 --key-file K --out DIR [--build JSON] [--photo FILE]
                             [--jobs ~/.mux/scene-render/jobs] [--log ~/.mux/logs/scene-render.log]

Prints counts, scores, sizes and the GLBs' morph and joint-offset tables; never a photo or anything about one but its
size. Each GLB is written to DIR (default-body.glb, build-body.glb).
"""
import argparse, base64, json, os, struct, sys, time, urllib.error, urllib.request

LENGTHS = ("upperLegLength", "lowerLegLength", "upperArmLength", "lowerArmLength", "neckHeight")


def call(a, method, path, body=None, raw=False, timeout=120):
    req = urllib.request.Request(a.base + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"authorization": "Bearer " + a.key, "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read()
            return r.status, (data if raw else json.loads(data)), r.headers.get("content-type")
    except urllib.error.HTTPError as e:
        data = e.read()
        try:
            return e.code, json.loads(data), e.headers.get("content-type")
        except ValueError:
            return e.code, {"error": {"message": data[:200].decode("utf-8", "replace")}}, None


def wait(a, path, limit=900):
    t0 = time.time()
    while time.time() - t0 < limit:
        st, j, _ = call(a, "GET", path)
        if st != 200:
            raise SystemExit(f"✗ GET {path.split('/')[2]}: HTTP {st} {j}")
        if j["status"] in ("succeeded", "failed", "cancelled"):
            return j, time.time() - t0
        time.sleep(2)
    raise SystemExit("✗ the job did not end in time")


def glb_summary(data):
    """Morph names per mesh, and the scene extras' joint offsets."""
    assert data[:4] == b"glTF", "not a GLB"
    jl, jt = struct.unpack("<II", data[12:20])
    gj = json.loads(data[20:20 + jl])
    meshes = {}
    for m in gj.get("meshes", []):
        names = (m.get("extras") or {}).get("targetNames") or []
        meshes[m.get("name", "?")] = names
    extras = gj["scenes"][gj.get("scene", 0)].get("extras") or {}
    return gj, meshes, extras.get("mux.joint_deltas"), extras.get("mux.joint_deltas_info")


def build(a, name, ask):
    st, j, _ = call(a, "POST", "/scenes/bodies", ask)
    if st != 202:
        raise SystemExit(f"✗ POST /scenes/bodies ({name}): HTTP {st} {j}")
    done, took = wait(a, f"/scenes/bodies/{j['id']}")
    if done["status"] != "succeeded":
        raise SystemExit(f"✗ {name}: {done['status']} {done.get('error')}")
    st, data, ctype = call(a, "GET", f"/scenes/bodies/{j['id']}/glb", raw=True)
    if st != 200:
        raise SystemExit(f"✗ GET glb ({name}): HTTP {st}")
    path = os.path.join(a.out, f"{name}.glb")
    open(path, "wb").write(data)
    gj, meshes, deltas, info = glb_summary(data)
    morphs = done["result"]["morphs"]
    print(f"  {name}: {len(data):,} bytes ({ctype}) in {took:.0f} s; Blender {done['stats']['seconds']} s, peak {done['stats']['peak_gb']} GB")
    print(f"    measurements {json.dumps(done['result']['measurements'])}")
    print(f"    {len(morphs)} morphs; meshes: " + ", ".join(f"{k} {sum(n in morphs for n in v)}/{len(v)}" for k, v in meshes.items()))
    same = all(set(morphs) <= set(v) for v in meshes.values())
    print(f"    every mesh carries every morph: {'yes' if same else 'NO'}")
    for c in done["stats"].get("joint_checks", []):
        print(f"    joint check {c}")
    if not deltas:
        raise SystemExit(f"✗ {name}: no mux.joint_deltas in the scene extras")
    print(f"    mux.joint_deltas: {len(deltas)} morphs, info {json.dumps(info)}")
    for n in LENGTHS:
        for key in (f"target:{n}", f"target:{n}:min"):
            d = deltas.get(key, {})
            big = sorted(d.items(), key=lambda kv: -sum(c * c for c in kv[1]))[:3]
            print(f"      {key}: {len(d)} bones move; most " + ", ".join(f"{b} {[round(1000 * c, 1) for c in v]} mm" for b, v in big))
    return same and all(f"target:{n}" in morphs and f"target:{n}:min" in morphs for n in LENGTHS)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--base", required=True)
    p.add_argument("--key-file", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--build", default="")
    p.add_argument("--photo", default="")
    p.add_argument("--jobs", default=os.path.expanduser("~/.mux/scene-render/jobs"))
    p.add_argument("--log", default=os.path.expanduser("~/.mux/logs/scene-render.log"))
    a = p.parse_args()
    a.key = open(a.key_file).read().strip()
    a.base = a.base.rstrip("/")
    os.makedirs(a.out, exist_ok=True)
    ok = True

    print("→ the age floor")
    for path, ask in (("/scenes/bodies", {"macros": {"age": 0.3}}), ("/scenes/bodies", {"macros": {"sex": 0, "age": 0.1}}),
                      ("/scenes/bodies/fit", {"images_b64": ["AAAA"], "hints": {"age_years": 16}})):
        st, j, _ = call(a, "POST", path, ask)
        good = st == 422 and j.get("error", {}).get("type") == "age_floor"
        ok &= good
        print(f"  {path} {json.dumps(ask)[:60]}: HTTP {st} {j.get('error', {}).get('type')} {'✓' if good else '✗'}")

    print("→ bodies")
    ok &= build(a, "default-body", {"dials": True})
    if a.build:
        ok &= build(a, "build-body", json.loads(a.build))

    if a.photo:
        print("→ a fit to one photo")
        data = open(a.photo, "rb").read()
        st, j, _ = call(a, "POST", "/scenes/bodies/fit", {"images_b64": [base64.b64encode(data).decode()],
                                                          "hints": {"height_cm": 176, "age_years": 25, "iters": 200}})
        if st != 202:
            raise SystemExit(f"✗ POST /scenes/bodies/fit: HTTP {st} {j}")
        os.unlink(a.photo)  # this script's copy too
        print(f"  sent 1 photo ({len(data):,} bytes); its copy here deleted")
        done, took = wait(a, f"/scenes/bodies/fit/{j['id']}")
        if done["status"] != "succeeded":
            ok = False
            print(f"  ✗ {done['status']}: {done.get('error')}")
        else:
            r = done["result"]
            print(f"  succeeded in {took:.0f} s (detect {done['stats']['detect_seconds']} s, search {done['stats']['fit_seconds']} s, "
                  f"{done['stats']['evaluations']} evaluations, peak {done['stats']['peak_gb']} GB, found {done['stats']['found']}/{done['stats']['photos']})")
            print(f"  thread dials {json.dumps(r['thread'])}")
            print(f"  targets {json.dumps(r['targets'])}; age {r['age_years']} y")
            print(f"  measurements {json.dumps(r['measurements'])}")
            for ph in r["photos"]:
                print(f"  photo {ph['photo']}: yaw {ph['yaw_deg']}°, IoU above hips {ph['iou_upper']}, joints {ph['joint_err_pct_height']} % of height")
            print(f"  overlays: {r['overlays']} (none asked for)")
        left = []
        for d in os.listdir(a.jobs) if os.path.isdir(a.jobs) else []:
            if d.startswith("bodyfit_"):
                for root, _, files in os.walk(os.path.join(a.jobs, d)):
                    left += files
        print(f"  files left in the fit jobs' folders: {len(left)}")
        ok &= not left
        try:
            log = open(a.log, errors="replace").read()
            hit = base64.b64encode(data[100:160]).decode()[:40] in log
            print(f"  the photo in the scene server's log: {'FOUND ✗' if hit else 'no'}")
            ok &= not hit
        except OSError:
            print("  (no scene server log to search)")
    print("✓ body routes" if ok else "✗ body routes: see above")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
