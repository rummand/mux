"""Fetch the scene server's CC0 assets once: Poly Haven textures, plant models and two sky HDRIs (server/scene/assets.json).

Run by deploy/scene-render.sh:  python3 server/scene/fetch_assets.py --dir ~/.mux/scene-assets
Standard library only. Every asset is CC0 1.0 (polyhaven.com/license). Each one is pinned by Poly Haven's `files_hash`
(written in assets.json when it was chosen): if Poly Haven has changed an asset since, it is not fetched (say --update
to take the new files, then put the new hash in assets.json). Every file is checked against the MD5 Poly Haven gives for
it, written under its own folder only (no path from the API may leave it), and the whole set is capped at --max-gb.
The render step reads `index.json` in the same folder; anything missing there falls back to procedural materials and
plants, so a Mac without the assets still renders.
"""
import argparse, hashlib, json, os, shutil, sys, urllib.request

API = "https://api.polyhaven.com"
UA = {"User-Agent": "mux-scene-render (github.com/rummand/mux)"}
here = os.path.dirname(os.path.abspath(__file__))
TEXTURE_MAPS = {"diff": "Diffuse", "rough": "Rough", "disp": "Displacement"}


def get_json(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
        return json.load(r)


def safe_join(root, rel):
    """rel under root, or ValueError: a path from the API never leaves the asset's folder."""
    rel = rel.replace("\\", "/")
    if rel.startswith("/") or any(p in ("", "..") for p in rel.split("/")):
        raise ValueError(f"refused path {rel!r}")
    out = os.path.realpath(os.path.join(root, rel))
    if not out.startswith(os.path.realpath(root) + os.sep):
        raise ValueError(f"refused path {rel!r}")
    return out


def download(url, dest, md5, size):
    if not url.startswith("https://dl.polyhaven.org/"):
        raise ValueError(f"refused URL {url}")
    if os.path.isfile(dest) and os.path.getsize(dest) == size and file_md5(dest) == md5:
        return 0
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + ".part"
    h = hashlib.md5()
    n = 0
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120) as r, open(tmp, "wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            n += len(chunk)
            if n > size + 1024:
                raise ValueError(f"{url} is bigger than Poly Haven said ({size} bytes)")
            h.update(chunk)
            f.write(chunk)
    if h.hexdigest() != md5:
        os.unlink(tmp)
        raise ValueError(f"{url}: MD5 does not match")
    os.replace(tmp, dest)
    return n


def file_md5(p):
    h = hashlib.md5()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def plan(asset, files):
    """[(relative path, url, md5, size)] for one asset at its resolution."""
    res, kind, aid = asset["res"], asset["type"], asset["id"]
    out = []
    if kind == "texture":
        for short, key in TEXTURE_MAPS.items():
            f = files[key][res]["jpg"]
            out.append((f"{aid}_{short}.jpg", f["url"], f["md5"], f["size"]))
    elif kind == "model":
        g = files["gltf"][res]["gltf"]
        out.append((f"{aid}.gltf", g["url"], g["md5"], g["size"]))
        for rel, f in g.get("include", {}).items():
            out.append((rel, f["url"], f["md5"], f["size"]))
    elif kind == "hdri":
        f = files["hdri"][res]["hdr"]
        out.append((f"{aid}.hdr", f["url"], f["md5"], f["size"]))
    else:
        raise ValueError(f"unknown asset type {kind}")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=os.path.expanduser("~/.mux/scene-assets"))
    ap.add_argument("--manifest", default=os.path.join(here, "assets.json"))
    ap.add_argument("--max-gb", type=float, default=2.0, help="refuse when the whole set would be bigger")
    ap.add_argument("--floor-gb", type=float, default=15.0, help="leave this much disk free after")
    ap.add_argument("--update", action="store_true", help="take an asset Poly Haven has changed since it was pinned")
    a = ap.parse_args()
    manifest = json.load(open(a.manifest))
    os.makedirs(a.dir, exist_ok=True)
    plans, total, todo = {}, 0, 0
    for asset in manifest["assets"]:
        info = get_json(f"{API}/info/{asset['id']}")
        if info.get("files_hash") != asset["files_hash"] and not a.update:
            print(f"✗ {asset['id']}: Poly Haven changed it since it was pinned ({info.get('files_hash')}); not fetched (--update takes it)", file=sys.stderr)
            continue
        p = plan(asset, get_json(f"{API}/files/{asset['id']}"))
        plans[asset["id"]] = (asset, p)
        size = sum(x[3] for x in p)
        total += size
        if not os.path.isfile(os.path.join(a.dir, asset["id"], ".done")):
            todo += size
    if total > a.max_gb * 1024**3:
        sys.exit(f"✗ the assets come to {total / 1024**3:.2f} GB, over --max-gb {a.max_gb}")
    free = shutil.disk_usage(a.dir).free
    if todo and free - todo < a.floor_gb * 1024**3:
        sys.exit(f"✗ only {free / 1024**3:.0f} GB free; {todo / 1024**3:.2f} GB to fetch would leave under {a.floor_gb:g} GB")
    print(f"  {len(plans)} assets, {total / 1024**2:.0f} MB in all, {todo / 1024**2:.0f} MB to fetch")
    index = {}
    for aid, (asset, p) in plans.items():
        root = os.path.join(a.dir, aid)
        done = os.path.join(root, ".done")
        if not (os.path.isfile(done) and open(done).read() == asset["files_hash"]):
            got = 0
            for rel, url, md5, size in p:
                got += download(url, safe_join(root, rel), md5, size)
            with open(done, "w") as f:
                f.write(asset["files_hash"])
            print(f"  {aid}: {got / 1024**2:.1f} MB")
        entry = {"type": asset["type"], "use": asset["use"], "name": asset["name"], "authors": asset["authors"], "licence": "CC0-1.0"}
        if asset["type"] == "texture":
            entry.update({k: os.path.join(root, f"{aid}_{k}.jpg") for k in TEXTURE_MAPS}, tile_m=asset["tile_m"])
        elif asset["type"] == "model":
            entry["gltf"] = os.path.join(root, f"{aid}.gltf")
        else:
            entry["hdr"] = os.path.join(root, f"{aid}.hdr")
        index[aid] = entry
    with open(os.path.join(a.dir, "index.json"), "w") as f:
        json.dump(index, f, indent=1)
    print(f"✓ {len(index)} CC0 assets in {a.dir}")


if __name__ == "__main__":
    main()
