"""Thread Lab's rooms from photos (docs/lab.md, docs/polylayout.md): MapAnything (Apache build) for metric cameras, then
PolyLayout (ECCV 2026, ghanning/PolyLayout, Apache-2.0) for the rooms' Manhattan floor plans, on PyTorch MPS.

PolyLayout needs posed photos: it refines a floor plan per room (walls, floor, ceiling) by aligning learned features and
edge maps across the photos, all rooms sharing one orientation and one floor and ceiling height. It ships no pose
estimator, so the photos' cameras come first from MapAnything (the measure server's own model and code,
server/measure/measure_server.py), which gives them in metres. The vanishing-point cost wants line segments: PolyLayout
used DeepLSD; here OpenCV's LSD (in OpenCV itself, no extra weights) finds them, the longest 100 a photo.

What is changed for the Mac is done here, not in PolyLayout's files: the device is "mps" (or "cpu"), MoGe's DINOv2 is
built empty and filled from PolyLayout's own checkpoint (it never fetches DINOv2 from the internet), and the checkpoint
is read from its own path.

Runs in ~/.mux/lab-polylayout-venv (deploy/lab-polylayout.sh) on 127.0.0.1:8336, launchd com.mux.lab-polylayout.
  POST /v1/lab/polylayout                    → 202 {id: "layout_…", object: "lab.polylayout", status, model}
  GET  /v1/lab/polylayout/{id}               → {id, object, status, progress, stage?, error?, result?}
  GET  /v1/lab/polylayout/{id}/preview?photo=N → image/png, the rooms' edges over photo N
  POST /v1/lab/polylayout/{id}/cancel
  python polylayout_server.py --try PHOTO... [--rooms 0,1,2/3,4] [--ceiling M] [--out DIR]   one job without HTTP
"""
import base64, gc, importlib.util, io, json, math, os, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from lab_jobs import BadInput, Server, Spec, b64_bytes  # noqa: E402

PORT = int(os.environ.get("MUX_POLYLAYOUT_PORT", "8336"))
MODEL = os.environ.get("MUX_POLYLAYOUT_MODEL", "polylayout")
CODE = os.path.expanduser(os.environ.get("MUX_POLYLAYOUT_CODE", "~/.mux/lab/polylayout"))
CKPT = os.path.expanduser(os.environ.get("MUX_POLYLAYOUT_CKPT", "~/.mux/models/polylayout/polylayout_scannetpp_fine_tuned/checkpoint_best.tar"))
RECON_PATH = os.path.expanduser(os.environ.get("MUX_POLYLAYOUT_RECON_PATH", "~/.mux/models/map-anything-apache"))
DEVICE = os.environ.get("MUX_POLYLAYOUT_DEVICE", "mps")            # MapAnything's device
# PolyLayout's device: its optimiser is many small linear-algebra steps, 5x faster on the M3 Ultra's CPU than on MPS
# (16 photos, 2 rooms: 18 s against 93 s, docs/polylayout.md); MPS stays an option
LAYOUT_DEVICE = os.environ.get("MUX_POLYLAYOUT_LAYOUT_DEVICE", "cpu")
MIN_PHOTOS, MAX_PHOTOS = 3, 30
MAX_PHOTO = 16 * 1024 * 1024
SHORT_SIDE = 512          # PolyLayout's eval: resize so the short side is 512
MAX_LINES = 100
SEED = 1
EVAL_CONF = {             # pixloc/pixlib/configs/eval_polylayout_scannetpp.yaml, model part
    "name": "layout_refiner", "duplicate_optimizer_per_scale": True, "point_sampling": "guided", "num_points2D": 256,
    "pre_optimize_vp": True, "vp_opt_cam_margin": 3.0, "split_layout_thr": 1.0,
    "extractor": {"name": "dinov2", "output_scales": [0, 2, 4], "num_tokens": 1225, "checkpointed": False},
    "optimizer": {"name": "multi_room_optimizer", "shared_floor": True, "shared_ceiling": True, "num_iters": 15,
                  "loss_fn": "scaled_barron(0, 0.1)", "edge_cost_scale": 0.05, "vp_cost_scale": 40.0, "vp_dist_thr": 0.05,
                  "perimeter_cost_scale": [0.0, 0.0005, 0.0005], "clamp_dd": 0.5, "simplify_layout_dd_thr": 0.05}}
# The world → result frame: PolyLayout's room frame has z up; the result has y up (x, z horizontal).
M_UP = ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, -1.0, 0.0))


def _measure():
    """server/measure/measure_server.py, loaded by path with MapAnything as its reconstructor (its photo helpers too)."""
    os.environ.setdefault("MUX_MEASURE_RECON", "mapanything")
    os.environ.setdefault("MUX_MEASURE_RECON_MODEL", "mapanything-apache")
    os.environ["MUX_MEASURE_RECON_PATH"] = RECON_PATH
    os.environ["MUX_MEASURE_DEVICE"] = DEVICE
    if "measure_server" not in sys.modules:
        spec = importlib.util.spec_from_file_location("measure_server", os.path.join(os.path.dirname(HERE), "measure", "measure_server.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules["measure_server"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["measure_server"]


# ── input ────────────────────────────────────────────────────────────────────────────────────────────────────────

def read_request(b):
    ms = _measure()
    imgs = b.get("images_b64")
    if not isinstance(imgs, list) or not MIN_PHOTOS <= len(imgs) <= MAX_PHOTOS:
        raise BadInput(f"images_b64 must be a list of {MIN_PHOTOS} to {MAX_PHOTOS} photos (base64)")
    photos, exif = [], []
    for i, v in enumerate(imgs):
        try:
            im, f = ms.decode_photo(b64_bytes(v, f"images_b64[{i}]", MAX_PHOTO), f"images_b64[{i}]")
        except ms.BadInput as e:
            raise BadInput(str(e))
        if max(im.size) > 8192:
            raise BadInput(f"images_b64[{i}] is over 8192 pixels a side")
        photos.append(im)
        exif.append(f)
    n = len(photos)
    rooms = b.get("rooms")
    if rooms is not None:
        if not isinstance(rooms, list) or not rooms or not all(isinstance(r, list) for r in rooms):
            raise BadInput("rooms must be a list of lists of photo indexes, e.g. [[0, 1, 2], [3, 4]]")
        seen = set()
        for k, r in enumerate(rooms):
            if len(r) < 2:
                raise BadInput(f"rooms[{k}] needs at least 2 photos")
            for i in r:
                if isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < n:
                    raise BadInput(f"rooms[{k}] holds {i!r}: a photo index is a whole number from 0 to {n - 1}")
                if i in seen:
                    raise BadInput(f"photo {i} is in two rooms; each photo goes in at most one")
                seen.add(i)
    ks = [None] * n
    intr = b.get("intrinsics")
    if intr is not None:
        if not isinstance(intr, list) or len(intr) != n:
            raise BadInput("intrinsics must be a list with one entry per photo ({fx, fy, cx, cy} or null)")
        for i, k in enumerate(intr):
            if k is None:
                continue
            if not isinstance(k, dict) or not all(isinstance(k.get(x), (int, float)) and not isinstance(k.get(x), bool) for x in ("fx", "fy", "cx", "cy")):
                raise BadInput(f"intrinsics[{i}] must be {{fx, fy, cx, cy}} in that photo's pixels, or null")
            if not (k["fx"] > 0 and k["fy"] > 0):
                raise BadInput(f"intrinsics[{i}]: fx and fy must be positive")
            ks[i] = [[float(k["fx"]), 0.0, float(k["cx"])], [0.0, float(k["fy"]), float(k["cy"])], [0.0, 0.0, 1.0]]
    for i, f in enumerate(exif):
        if ks[i] is None and f:
            w, h = photos[i].size
            ks[i] = [[f, 0.0, (w - 1) / 2], [0.0, f, (h - 1) / 2], [0.0, 0.0, 1.0]]
    known = b.get("known") or {}
    if not isinstance(known, dict):
        raise BadInput("known must be an object")
    unknown = set(known) - {"ceiling_m", "measurement"}
    if unknown:
        raise BadInput(f"known may hold ceiling_m and measurement, not {sorted(unknown)[0]}")
    ceiling = known.get("ceiling_m")
    if ceiling is not None and (isinstance(ceiling, bool) or not isinstance(ceiling, (int, float)) or not 1.8 <= ceiling <= 6):
        raise BadInput("known.ceiling_m must be from 1.8 to 6 (metres, floor to ceiling)")
    meas = known.get("measurement")
    if meas is not None:
        if ceiling is not None:
            raise BadInput("known takes ceiling_m or measurement, not both")
        if not isinstance(meas, dict):
            raise BadInput("known.measurement must be {photo, p1: [x, y], p2: [x, y], metres}")
        i = meas.get("photo")
        if isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < n:
            raise BadInput(f"known.measurement.photo must be a photo index, 0 to {n - 1}")
        w, h = photos[i].size
        pts = []
        for key in ("p1", "p2"):
            p = meas.get(key)
            if not (isinstance(p, list) and len(p) == 2 and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in p)
                    and 0 <= p[0] < w and 0 <= p[1] < h):
                raise BadInput(f"known.measurement.{key} must be [x, y] inside photo {i} ({w} × {h})")
            pts.append((float(p[0]), float(p[1])))
        if math.dist(*pts) < 4:
            raise BadInput("known.measurement: p1 and p2 are less than 4 pixels apart")
        m = meas.get("metres")
        if isinstance(m, bool) or not isinstance(m, (int, float)) or not 0.05 <= m <= 100:
            raise BadInput("known.measurement.metres must be from 0.05 to 100")
        meas = {"photo": i, "p1": pts[0], "p2": pts[1], "metres": float(m)}
    return {"photos": photos, "intrinsics": ks, "rooms": rooms, "ceiling_m": ceiling, "measurement": meas}


# ── models ───────────────────────────────────────────────────────────────────────────────────────────────────────

_recon = None
_layout = None


def torch_device(name):
    import torch
    if name == "mps" and not torch.backends.mps.is_available():
        raise RuntimeError("PyTorch has no MPS device here")
    return torch.device(name)


def load_layout():
    """PolyLayout's refiner from its ScanNet++ fine-tuned checkpoint, with the eval config."""
    global _layout
    if _layout is not None:
        return _layout
    import torch
    from omegaconf import OmegaConf
    if CODE not in sys.path:
        sys.path.insert(0, CODE)
    from moge.model.modules import DINOv2Encoder
    DINOv2Encoder.init_weights = lambda self: None   # the checkpoint holds the backbone; never fetch DINOv2's own
    from pixloc.pixlib.models import get_model
    t = time.time()
    if not os.path.exists(CKPT):
        raise RuntimeError(f"PolyLayout's checkpoint is not at {CKPT}: run ./deploy/lab-polylayout.sh")
    ck = torch.load(CKPT, map_location="cpu", weights_only=False)
    conf = OmegaConf.merge(OmegaConf.create(ck["conf"]).model, OmegaConf.create(EVAL_CONF))
    model = get_model(conf.name)(conf).eval()
    missing = set(n for n, _ in model.named_parameters()) - set(ck["model"])
    if missing:
        raise RuntimeError(f"PolyLayout's checkpoint lacks {len(missing)} parameters (e.g. {sorted(missing)[0]})")
    model.load_state_dict(ck["model"], strict=False)
    del ck
    _layout = model.to(torch_device(LAYOUT_DEVICE))
    print(f"loaded PolyLayout in {time.time() - t:.1f} s on {LAYOUT_DEVICE}", file=sys.stderr, flush=True)
    return _layout


def load_recon():
    global _recon
    if _recon is None:
        _recon = _measure().load_recon()
    return _recon


def let_go():
    global _recon, _layout
    _recon = _layout = None
    gc.collect()
    try:
        import torch
        if torch.backends.mps.is_available():
            torch.mps.empty_cache()
    except Exception:  # noqa: BLE001
        pass


def peak_gb():
    try:
        import torch
        return round(torch.mps.driver_allocated_memory() / 1024 ** 3, 2) if torch.backends.mps.is_available() else None
    except Exception:  # noqa: BLE001
        return None


# ── poses ────────────────────────────────────────────────────────────────────────────────────────────────────────

def poses(req, step):
    """MapAnything on the photos → per photo {K (photo pixels), cam2world (OpenCV, metres)}, the views, and the pose score."""
    import numpy as np
    ms = _measure()
    model = load_recon()
    views, metric = ms.recon_infer(model, req["photos"], req["intrinsics"] if any(req["intrinsics"]) else None, step)
    cams = [{"K": np.array(ms.k_to_photo(v["K"], v["tf"]), dtype=np.float64), "cam2world": np.array(v["cam2world"], dtype=np.float64)} for v in views]
    # MapAnything's own confidence says little across scenes; what moved its metres most in the tests was a focal length
    # it had to guess (renders without EXIF: 25 % short, the room 15 % short). Given or EXIF: 1; estimated: 0.7.
    known = sum(1 for k in req["intrinsics"] if k is not None) / len(views)
    return cams, views, metric, round(0.7 + 0.3 * known, 3)


def measured_scale(req, views):
    """known.measurement → the factor that makes the model's metres the caller's."""
    m = req["measurement"]
    if not m:
        return 1.0
    ms = _measure()
    v = views[m["photo"]]
    a, b = ms._xyz_at(v, *m["p1"]), ms._xyz_at(v, *m["p2"])
    if a is None or b is None:
        raise BadInput("known.measurement: no depth under p1 or p2 (sky, a window, the edge of the photo?)", 422, "unmeasurable")
    d = float(math.dist(a, b))
    if d < 1e-3:
        raise BadInput("known.measurement: p1 and p2 land on the same point", 422, "unmeasurable")
    return m["metres"] / d


# ── layout ───────────────────────────────────────────────────────────────────────────────────────────────────────

def line_segments(gray):
    """OpenCV's LSD on a uint8 picture: the longest MAX_LINES segments (N, 2, 2) in pixels."""
    import cv2
    import numpy as np
    lsd = cv2.createLineSegmentDetector(cv2.LSD_REFINE_STD)
    lines = lsd.detect(gray)[0]
    if lines is None:
        return np.zeros((0, 2, 2), np.float32)
    lines = lines.reshape(-1, 2, 2)
    length = np.linalg.norm(lines[:, 1] - lines[:, 0], axis=-1)
    keep = np.argsort(-length)[:MAX_LINES]
    keep = keep[length[keep] >= 0.02 * max(gray.shape)]
    return lines[keep].astype(np.float32)


def layout_size(photo):
    w, h = photo.size
    s = SHORT_SIDE / min(w, h)
    return int(round(w * s / 8) * 8), int(round(h * s / 8) * 8)


def rooms_of(req):
    n = len(req["photos"])
    return [list(r) for r in req["rooms"]] if req["rooms"] else [list(range(n))]


def refine(photos, cams, rooms, step, scale=1.0):
    """PolyLayout on posed photos. cams: per photo {K (photo px), cam2world (OpenCV, metres)}. → (rooms as PolyLayout
    Polygons in world, R (world → room frame), per-photo crops with K, the fit score)."""
    import numpy as np
    import torch
    ms = _measure()
    model = load_layout()
    from pixloc.pixlib.geometry import Camera, Pose, Polygon
    from pixloc.pixlib.datasets.layout_sampling import R_from_cams, sample_polygon_hull
    dev = torch_device(LAYOUT_DEVICE)
    W, H = layout_size(photos[rooms[0][0]])
    crops = {}
    for r in rooms:
        for i in r:
            img, tf = ms.cover_crop(photos[i], W, H)
            K = np.array(ms.k_to_crop(cams[i]["K"].tolist(), tf))
            c2w = cams[i]["cam2world"].copy()
            c2w[:3, 3] *= scale
            w2c = np.linalg.inv(c2w)
            arr = np.asarray(img)
            gray = np.asarray(img.convert("L"))
            crops[i] = {"img": arr, "K": K, "w2c": w2c, "lines": line_segments(gray)}
    step(0.55)
    nv = max(len(r) for r in rooms)
    per_room = []
    for r in rooms:
        idx = [r[k % len(r)] for k in range(nv)]    # a room with fewer photos repeats its own to the longest room's count
        imgs = torch.stack([torch.from_numpy(crops[i]["img"].transpose(2, 0, 1).copy()).float() / 255.0 for i in idx])
        cam = Camera.stack([Camera(torch.tensor([W, H, crops[i]["K"][0, 0], crops[i]["K"][1, 1], crops[i]["K"][0, 2], crops[i]["K"][1, 2]], dtype=torch.float32)) for i in idx])
        T = Pose.stack([Pose.from_Rt(torch.tensor(crops[i]["w2c"][:3, :3], dtype=torch.float32), torch.tensor(crops[i]["w2c"][:3, 3], dtype=torch.float32)) for i in idx])
        l2d = np.zeros((nv, MAX_LINES, 2, 2), np.float32)
        lmask = np.zeros((nv, MAX_LINES), bool)
        for k, i in enumerate(idx):
            L = crops[i]["lines"]
            l2d[k, :len(L)] = L
            lmask[k, :len(L)] = True
        l2d = torch.from_numpy(l2d)
        lnorm = cam.normalize(l2d.reshape(nv, -1, 2)).reshape(nv, MAX_LINES, 2, 2)
        per_room.append({"image": imgs, "camera": cam, "T_w2cam": T, "lines2D": lnorm, "l2D_mask": torch.from_numpy(lmask)})
    R = R_from_cams(Pose.cat([d["T_w2cam"] for d in per_room]), SEED)
    for d in per_room:
        d["layout_init"] = sample_polygon_hull(d["T_w2cam"], SEED, R=R).float()
    data = {"image": torch.stack([d["image"] for d in per_room]), "camera": Camera.stack([d["camera"] for d in per_room]),
            "T_w2cam": Pose.stack([d["T_w2cam"] for d in per_room]), "lines2D": torch.stack([d["lines2D"] for d in per_room]),
            "l2D_mask": torch.stack([d["l2D_mask"] for d in per_room]), "layout_init": Polygon.stack([d["layout_init"] for d in per_room])}
    data = {k: v.to(dev) for k, v in data.items()}
    step(0.6)
    torch.manual_seed(SEED)
    with torch.no_grad():
        pred = model(data)
    step(0.9)
    layout = pred["layout_opt"][-1].cpu()
    edges = pred["edge_maps"][0].float().cpu().numpy()    # (rooms, views, 1, H, W), full size
    polys = []
    for k in range(len(rooms)):
        d = layout.d[k]
        keep = ~torch.isnan(d)
        polys.append(Polygon.from_Rd(layout.R[k], d[keep]))
    return polys, polys[0].R.numpy().astype(np.float64), crops, edges


def project(K, w2c, pts):
    """World points (N, 3) → pixels (N, 2) and depth (N,)."""
    import numpy as np
    pc = pts @ w2c[:3, :3].T + w2c[:3, 3]
    z = pc[:, 2]
    uv = (pc[:, :2] / np.maximum(z, 1e-6)[:, None]) * [K[0, 0], K[1, 1]] + [K[0, 2], K[1, 2]]
    return uv, z


def room_edges(poly, R):
    """A room's 3D edges in world coordinates: floor, ceiling and the vertical corners, as (start, end) pairs."""
    import numpy as np
    p2 = poly.poly2d.numpy().astype(np.float64)
    f, c = float(poly.d[0]), float(poly.d[1])
    out = []
    for i in range(len(p2)):
        a, b = p2[i], p2[(i + 1) % len(p2)]
        for z in (f, c):
            out.append((np.r_[a, z] @ R, np.r_[b, z] @ R))
        out.append((np.r_[a, f] @ R, np.r_[a, c] @ R))
    return out


def edge_samples(K, w2c, edges, size, n=64):
    """Visible pixels along 3D edges: list of (N, 2) runs (a run breaks where the edge goes behind or out of the picture)."""
    import numpy as np
    W, H = size
    runs = []
    for a, b in edges:
        t = np.linspace(0, 1, n)[:, None]
        uv, z = project(K, w2c, a * (1 - t) + b * t)
        ok = (z > 0.05) & (uv[:, 0] >= 0) & (uv[:, 0] < W) & (uv[:, 1] >= 0) & (uv[:, 1] < H)
        run = []
        for p, o in zip(uv, ok):
            if o:
                run.append(p)
            elif run:
                runs.append(np.array(run))
                run = []
        if run:
            runs.append(np.array(run))
    return runs


def fit_score(polys, R, rooms, crops, edges):
    """How well the rooms' edges land on PolyLayout's own edge maps: the mean edge response along them, 0..1."""
    import numpy as np
    vals = []
    for k, r in enumerate(rooms):
        e3 = room_edges(polys[k], R)
        for j, i in enumerate(r):
            E = edges[k, j, 0]
            H, W = E.shape
            for run in edge_samples(crops[i]["K"], crops[i]["w2c"], e3, (W, H)):
                x = np.clip(np.round(run[:, 0]).astype(int), 0, W - 1)
                y = np.clip(np.round(run[:, 1]).astype(int), 0, H - 1)
                vals.extend(E[y, x].tolist())
    if not vals:
        return 0.0
    return float(np.clip(np.mean(vals) / 0.5, 0, 1))


def result_frame(R, cams, rooms, polys, scale):
    """The world → result transform: rotate into the room frame (z up), then y up; origin under photo 0's camera on room 0's floor."""
    import numpy as np
    A = np.array(M_UP) @ R
    c0 = cams[rooms[0][0]]["cam2world"][:3, 3] * scale
    p0 = A @ c0
    off = np.array([-p0[0], -float(polys[0].d[0]), -p0[2]])
    return A, off


def mat_to_quat(m):
    """3 × 3 rotation → [x, y, z, w]."""
    t = m[0, 0] + m[1, 1] + m[2, 2]
    if t > 0:
        s = math.sqrt(t + 1.0) * 2
        q = [(m[2, 1] - m[1, 2]) / s, (m[0, 2] - m[2, 0]) / s, (m[1, 0] - m[0, 1]) / s, 0.25 * s]
    elif m[0, 0] > m[1, 1] and m[0, 0] > m[2, 2]:
        s = math.sqrt(1.0 + m[0, 0] - m[1, 1] - m[2, 2]) * 2
        q = [0.25 * s, (m[0, 1] + m[1, 0]) / s, (m[0, 2] + m[2, 0]) / s, (m[2, 1] - m[1, 2]) / s]
    elif m[1, 1] > m[2, 2]:
        s = math.sqrt(1.0 + m[1, 1] - m[0, 0] - m[2, 2]) * 2
        q = [(m[0, 1] + m[1, 0]) / s, 0.25 * s, (m[1, 2] + m[2, 1]) / s, (m[0, 2] - m[2, 0]) / s]
    else:
        s = math.sqrt(1.0 + m[2, 2] - m[0, 0] - m[1, 1]) * 2
        q = [(m[0, 2] + m[2, 0]) / s, (m[1, 2] + m[2, 1]) / s, 0.25 * s, (m[1, 0] - m[0, 1]) / s]
    n = math.sqrt(sum(x * x for x in q))
    return [round(x / n, 6) for x in q]


def describe(photos, cams, rooms, polys, R, scale, post=1.0):
    """The contract's rooms and cameras. `scale` was applied before PolyLayout (a measurement); `post` after (the ceiling)."""
    import numpy as np
    from shapely.geometry import Polygon as SPoly
    A, off = result_frame(R, cams, rooms, polys, scale)
    out_rooms = []
    for k, (r, poly) in enumerate(zip(rooms, polys)):
        p2 = poly.poly2d.numpy().astype(np.float64)              # room frame x, y (z up)
        f, c = float(poly.d[0]), float(poly.d[1])
        pts = [(A @ (np.r_[p, f] @ R) + off) * post for p in p2]
        xz = [[round(float(p[0]), 3), round(float(p[2]), 3)] for p in pts]
        if sum(a[0] * b[1] - b[0] * a[1] for a, b in zip([(x, -z) for x, z in xz], [(x, -z) for x, z in xz[1:] + xz[:1]])) < 0:
            xz = xz[::-1]                                         # counter-clockwise seen from above (x right, -z up the page)
        fy, cy = (f + off[1]) * post, (c + off[1]) * post
        sp = SPoly([(x, -z) for x, z in xz])
        out_rooms.append({"id": f"room_{k}", "polygon": xz, "floor_y": round(fy, 3), "ceiling_y": round(cy, 3),
                          "height_m": round(cy - fy, 3), "area_m2": round(abs(sp.area), 2),
                          "bbox": {"width_m": round(float(np.ptp(p2[:, 0])) * post, 3), "depth_m": round(float(np.ptp(p2[:, 1])) * post, 3)},
                          "photos": list(r), "doors": [], "windows": []})
    out_cams = []
    flip = np.diag([1.0, -1.0, -1.0])                             # OpenCV camera (y down, z forward) → Sets' (y up, looks down -z)
    for i, (ph, cm) in enumerate(zip(photos, cams)):
        c2w = cm["cam2world"]
        pos = (A @ (c2w[:3, 3] * scale) + off) * post
        rot = A @ c2w[:3, :3] @ flip
        K = cm["K"]
        w, h = ph.size
        sensor = [36.0, round(36.0 * h / w, 3)]
        out_cams.append({"photo": i, "pose": {"pos": [round(float(x), 4) for x in pos], "quat": mat_to_quat(rot)},
                         "focalMm": round(float(K[0, 0]) * 36.0 / w, 2), "sensorMm": sensor,
                         "fx": round(float(K[0, 0]), 2), "fy": round(float(K[1, 1]), 2), "cx": round(float(K[0, 2]), 2),
                         "cy": round(float(K[1, 2]), 2), "width": w, "height": h})
    return out_rooms, out_cams


COLOURS = [(255, 196, 0), (0, 200, 255), (255, 80, 160), (120, 255, 120), (200, 140, 255)]


def preview(photo, cam, polys, R, scale, rooms, photo_idx, max_side=1280):
    """Photo N with every room's edges drawn over it: PNG bytes."""
    import numpy as np
    from PIL import ImageDraw
    w, h = photo.size
    s = min(1.0, max_side / max(w, h))
    im = photo.resize((max(1, round(w * s)), max(1, round(h * s)))) if s < 1 else photo.copy()
    K = cam["K"].copy()
    K[:2] *= s
    c2w = cam["cam2world"].copy()
    c2w[:3, 3] *= scale
    w2c = np.linalg.inv(c2w)
    draw = ImageDraw.Draw(im)
    for k, poly in enumerate(polys):
        col = COLOURS[k % len(COLOURS)]
        mine = photo_idx in rooms[k]
        for run in edge_samples(K, w2c, room_edges(poly, R), im.size, n=200):
            if len(run) > 1:
                draw.line([tuple(p) for p in run], fill=col, width=4 if mine else 2)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def solve(req, step):
    """The whole job: poses, then layout. → (result, files-maker)."""
    t0 = time.time()
    photos, rooms = req["photos"], rooms_of(req)
    step("poses", 0.05)
    cams, views, metric, pose_score = poses(req, lambda p: step(None, 0.05 + 0.4 * p))
    poses_s = time.time() - t0
    scale = measured_scale(req, views)
    del views
    if LAYOUT_DEVICE == DEVICE and DEVICE != "cpu":
        global _recon
        _recon = None                                            # one model on the device at a time
        gc.collect()
    step("layout", 0.5)
    t1 = time.time()
    polys, R, crops, edges = refine(photos, cams, rooms, lambda p: step(None, p), scale)
    fit = fit_score(polys, R, rooms, crops, edges)
    layout_s = time.time() - t1
    post = 1.0
    heights = [float(p.d[1] - p.d[0]) for p in polys]
    if req["ceiling_m"]:
        post = req["ceiling_m"] / (sum(heights) / len(heights))
        note = f"Scaled so the ceiling is {req['ceiling_m']:g} m (you gave it); MapAnything's own metres were off by {abs(post - 1) * 100:.0f} %."
    elif req["measurement"]:
        note = (f"Scaled to your measurement ({req['measurement']['metres']:g} m in photo {req['measurement']['photo']}); "
                f"MapAnything's own metres were off by {abs(scale - 1) * 100:.0f} %.")
    elif metric:
        note = ("Metres from MapAnything's metric cameras alone; expect a few per cent off on clear photos of a furnished room, "
                "more on bare walls. Give known.ceiling_m or known.measurement to pin it.")
    else:
        note = "The cameras came without metric scale: sizes are relative. Give known.ceiling_m or known.measurement."
    out_rooms, out_cams = describe(photos, cams, rooms, polys, R, scale, post)
    result = {"units": "m", "frame": "y up; the floor of the first room at y = floor_y; x and z horizontal; a camera with no turn looks down -z",
              "rooms": out_rooms, "cameras": out_cams, "scale_note": note,
              "confidence": round(pose_score * fit, 3),
              "stats": {"seconds": round(time.time() - t0, 1), "poses_s": round(poses_s, 1), "layout_s": round(layout_s, 1),
                        "peak_gb": peak_gb(), "pose_model": "mapanything-apache", "layout_model": "polylayout-scannetpp",
                        "photos": len(photos), "pose_score": round(pose_score, 3), "fit_score": round(fit, 3),
                        "rooms_given": bool(req["rooms"]), "line_segments": "opencv-lsd", "layout_device": LAYOUT_DEVICE,
                        "intrinsics_known": sum(1 for k in req["intrinsics"] if k is not None)}}
    keep = {"photos": photos, "cams": cams, "polys": polys, "R": R, "scale": scale, "rooms": rooms}
    return result, keep


class PolyLayoutSpec(Spec):
    model = MODEL
    kind = "polylayout"
    prefix = "layout"
    obj = "lab.polylayout"
    port = PORT
    max_body = 400 * 1024 * 1024
    need_gb = 14

    def validate(self, body):
        return read_request(body)

    def run(self, job):
        result, keep = solve(job.req, job.step)
        job.result = result
        job.files["_keep"] = keep        # not served as is: files() draws previews from it

    def files(self, job, name, query):
        if name != "preview":
            return None
        keep = job.files.get("_keep")
        try:
            i = int(query.get("photo", "0"))
        except ValueError:
            raise BadInput("photo must be a whole number")
        if not keep or not 0 <= i < len(keep["photos"]):
            raise BadInput(f"photo must be from 0 to {len(keep['photos']) - 1 if keep else 0}")
        cache = keep.setdefault("previews", {})
        if i not in cache:
            cache[i] = preview_for(keep, i)
        return ("image/png", cache[i])

    def loaded(self):
        return _recon is not None or _layout is not None

    def let_go(self):
        let_go()


def preview_for(keep, i):
    """Photo i with the rooms drawn, in the world the rooms were refined in (before any ceiling rescale)."""
    return preview(keep["photos"][i], keep["cams"][i], keep["polys"], keep["R"], keep["scale"], keep["rooms"], i)


def try_files(paths, rooms=None, ceiling=None, out=".", intrinsics=None):
    """One job without HTTP (deploy's --test): prints the result and writes previews."""
    body = {"images_b64": [base64.b64encode(open(p, "rb").read()).decode() for p in paths]}
    if intrinsics:
        body["intrinsics"] = intrinsics
    if rooms:
        body["rooms"] = rooms
    if ceiling:
        body["known"] = {"ceiling_m": ceiling}
    req = read_request(body)

    def step(stage=None, progress=None):
        if stage:
            print(f"  stage {stage}", file=sys.stderr, flush=True)
    result, keep = solve(req, step)
    os.makedirs(out, exist_ok=True)
    for i in range(len(paths)):
        open(os.path.join(out, f"preview-{i:02d}.png"), "wb").write(preview_for(keep, i))
    json.dump(result, open(os.path.join(out, "layout.json"), "w"), indent=1)
    print("MUX layout " + json.dumps(result), flush=True)
    return result


def try_posed(views_json, out="."):
    """PolyLayout alone on photos whose cameras are known (pavilion_views.py's views.json): its own error, apart from
    MapAnything's. Prints the rooms; writes previews."""
    import numpy as np
    from PIL import Image
    v = json.load(open(views_json))
    base = os.path.dirname(os.path.abspath(views_json))
    photos = [Image.open(os.path.join(base, f"view-{c['photo']:02d}.png")).convert("RGB") for c in v["cameras"]]
    cams = [{"K": np.array(c["K"], dtype=np.float64), "cam2world": np.array(c["cam2world"], dtype=np.float64)} for c in v["cameras"]]
    rooms = v["rooms"]
    t = time.time()
    polys, R, crops, edges = refine(photos, cams, rooms, lambda p: None)
    fit = fit_score(polys, R, rooms, crops, edges)
    rr, _ = describe(photos, cams, rooms, polys, R, 1.0)
    os.makedirs(out, exist_ok=True)
    for i in range(len(photos)):
        open(os.path.join(out, f"posed-preview-{i:02d}.png"), "wb").write(preview(photos[i], cams[i], polys, R, 1.0, rooms, i))
    print("MUX posed " + json.dumps({"seconds": round(time.time() - t, 1), "fit_score": round(fit, 3), "peak_gb": peak_gb(), "rooms": rr}), flush=True)


if __name__ == "__main__":
    if "--try-posed" in sys.argv:
        a = sys.argv[sys.argv.index("--try-posed") + 1:]
        try_posed(a[0], a[a.index("--out") + 1] if "--out" in a else ".")
        sys.exit(0)
    if "--try" in sys.argv:
        a = sys.argv[sys.argv.index("--try") + 1:]
        paths = [x for x in a if not x.startswith("--") and os.path.isfile(x) and not x.endswith(".json")]
        rooms = None
        if "--rooms" in a:
            rooms = [[int(x) for x in g.split(",")] for g in a[a.index("--rooms") + 1].split("/")]
        ceiling = float(a[a.index("--ceiling") + 1]) if "--ceiling" in a else None
        out = a[a.index("--out") + 1] if "--out" in a else "."
        intr = None
        if "--intrinsics-from" in a:      # views.json: the set's own pinhole per photo, as EXIF would give a phone photo's
            intr = [{"fx": c["K"][0][0], "fy": c["K"][1][1], "cx": c["K"][0][2], "cy": c["K"][1][2]}
                    for c in json.load(open(a[a.index("--intrinsics-from") + 1]))["cameras"]]
        try_files(paths, rooms, ceiling, out, intr)
        sys.exit(0)
    Server(PolyLayoutSpec()).serve().serve_forever()
