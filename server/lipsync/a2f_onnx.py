"""NVIDIA Audio2Face-3D v3.0 (diffusion, open weights, NVIDIA Open Model License) without CUDA: the released
network.onnx run by onnxruntime on the CPU, and the SDK's ARKit blendshape solve ported to numpy/scipy.

The SDK (github.com/NVIDIA/Audio2Face-3D-SDK, MIT) needs CUDA 12.8 and TensorRT, so on a Mac its C++ can't run. What
it does around the network is small and is mirrored here, read from its source:

- windows (executor_diffusion_core.cpp GetProgressParameters): 1 s of 16 kHz audio per inference, the first window
  starting 1 s before the audio (zeros), each next one 0.5 s later; the network gives 60 frames (60 fps) of which
  frames 15–44 are kept (the window's centre); the two GRU layers' state is carried from window to window;
  fresh standard-normal noise for the two diffusion steps per window; identity one-hot; emotion zeros (neutral).
- skin (animator_cuda.cu): the prediction is a per-vertex delta; pose = neutral + smoothed delta, the lower face
  smoothed with `lower_face_smoothing`, the upper with `upper_face_smoothing`, blended by a sigmoid mask on height
  (face_mask_level/softness), with alpha = 1 − 0.5^(dt/smoothing) and a degree-2 cascade.
- the blendshape solve (blendshape_solver_base.cpp Prepare, blendshape_solver.cpp cpuSolve): on the frontal mask's
  vertices, A = DᵀD + L1²·0.25s·11ᵀ + L2·10s·I + T·100s·I + S·10s·SᵀS, b = Dᵀ(pose − neutral) + T·s·w_prev, solved
  for 0 ≤ w ≤ 1 (bounded least squares), s = (bbox / templateBBSize)²; only the active poses; multipliers, offsets.

Output: 52 ARKit weights per frame at 30 fps (every other 60 fps frame), named as Apple names them.
"""
import json, os, time

import numpy as np

PARAMS = None


def load(model_dir, identity="Claire"):
    info = json.load(open(os.path.join(model_dir, "network_info.json")))
    p = info["params"]
    ids = p["identities"]
    if identity not in ids:
        raise SystemExit(f"identity {identity} is not one of {ids}")
    md = np.load(os.path.join(model_dir, f"model_data_{identity}.npz"))
    bs = np.load(os.path.join(model_dir, f"bs_skin_{identity}.npz"))
    bscfg = json.load(open(os.path.join(model_dir, f"bs_skin_config_{identity}.json")))["blendshape_params"]
    mcfg = json.load(open(os.path.join(model_dir, f"model_config_{identity}.json")))["config"]
    return {"info": info, "p": p, "id_index": ids.index(identity), "md": md, "bs": bs, "bscfg": bscfg, "mcfg": mcfg}


def session(model_dir, threads=0):
    import onnxruntime as ort
    so = ort.SessionOptions()
    if threads:
        so.intra_op_num_threads = threads
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    return ort.InferenceSession(os.path.join(model_dir, "network.onnx"), so, providers=["CPUExecutionProvider"])


def infer_skin(sess, m, audio, seed=0, log=print):
    """audio (16 kHz float32) → [(t_seconds, skin_delta[72006])] at 60 fps, the SDK's windows and GRU carry."""
    p, ap = m["p"], m["info"]["audio_params"]
    L, sr = ap["buffer_len"], ap["samplerate"]
    nF = p["num_frames_left_truncate"] + p["num_frames_right_truncate"] + p["num_frames_center"]
    left, center = p["num_frames_left_truncate"], p["num_frames_center"]
    out_dim = p["skin_size"] + p["tongue_size"] + p["jaw_size"] + p["eyes_size"]
    stride = L * center // nF
    target_off = L * left // nF
    names = {i.name: i for i in sess.get_inputs()}
    log(f"  onnx inputs: " + ", ".join(f"{i.name}{list(i.shape)}:{i.type}" for i in sess.get_inputs()))
    log(f"  onnx outputs: " + ", ".join(f"{o.name}{list(o.shape)}" for o in sess.get_outputs()))
    rng = np.random.default_rng(seed)
    identity = np.zeros((1, len(p["identities"])), np.float32)
    identity[0, m["id_index"]] = 1
    emotion = np.zeros((1, center, len(p["emotions"])), np.float32)
    latents = np.zeros((2, p["num_gru_layers"], 1, p["gru_latent_dim"]), np.float32)
    noise_shape = [1, p["num_diffusion_steps"] + 1, nF, out_dim]
    shp = names.get("noise").shape if "noise" in names else None
    if shp and all(isinstance(d, int) for d in shp[1:]):
        noise_shape = [1] + list(shp[1:])
    lat_shape = names["input_latents"].shape
    if all(isinstance(d, int) for d in (lat_shape[0], lat_shape[1], lat_shape[3])):
        latents = np.zeros((lat_shape[0], lat_shape[1], 1, lat_shape[3]), np.float32)
    N = len(audio)
    frames, k, secs = [], 0, []
    while True:
        s = -ap["padding_left"] + k * stride
        if s + target_off >= N:
            break
        win = np.zeros(L, np.float32)
        a, b = max(0, s), min(N, s + L)
        if b > a:
            win[a - s:b - s] = audio[a:b]
        feeds = {"window": win[None], "identity": identity, "emotion": emotion, "input_latents": latents,
                 "noise": rng.standard_normal(noise_shape, dtype=np.float32)}
        t0 = time.time()
        res = sess.run(None, {k2: v for k2, v in feeds.items() if k2 in names})
        secs.append(time.time() - t0)
        outs = {o.name: r for o, r in zip(sess.get_outputs(), res)}
        latents = outs["output_latents"]
        pred = outs["prediction"][0]  # [nF, out_dim]
        for i in range(center):
            t = s + target_off + i * L / nF
            if 0 <= t < N:
                frames.append((t / sr, pred[left + i, :p["skin_size"]].copy()))
        k += 1
    log(f"  {k} windows, {np.mean(secs):.2f} s each (first {secs[0]:.2f} s), {len(frames)} frames at 60 fps")
    return frames, secs


class Smoother:
    """The SDK's Interpolator: a degree-2 cascade, alpha = 1 − 0.5^(dt/smoothing); smoothing 0 passes through."""
    def __init__(self, smoothing, degree=2):
        self.s, self.deg, self.data = smoothing, degree, None

    def __call__(self, raw, dt):
        if self.data is None:
            self.data = [raw.copy() for _ in range(self.deg + 1)]
        self.data[0] = raw
        if self.s <= 0:
            for i in range(1, self.deg + 1):
                self.data[i] = self.data[i - 1]
        else:
            a = 1 - 0.5 ** (dt / self.s)
            for i in range(1, self.deg + 1):
                self.data[i] = self.data[i] + (self.data[i - 1] - self.data[i]) * a
        return self.data[self.deg]


def animate_skin(m, frames, dt=1 / 60):
    """Skin deltas → poses (neutral + smoothed delta, lower/upper face blended), AnimatorSkin::Animate."""
    c = m["mcfg"]
    neutral = m["md"]["neutral_skin"].reshape(-1).astype(np.float32)
    y = neutral[1::3]
    mn, mx = float(y.min()), float(y.max())
    mask = 1 / (1 + np.exp(-(c["face_mask_level"] - (y - mn) / (mx - mn)) / c["face_mask_softness"]))
    mask3 = np.repeat(mask, 3).astype(np.float32)
    lo, up = Smoother(c["lower_face_smoothing"]), Smoother(c["upper_face_smoothing"])
    out = []
    for t, d in frames:
        d = c["skin_strength"] * d
        sl, su = lo(d, dt), up(d, dt)
        out.append((t, neutral + su * c["upper_face_strength"] * (1 - mask3) + sl * c["lower_face_strength"] * mask3))
    return out


def solver(m):
    """The bounded least-squares system on the frontal mask, as BlendshapeSolverBase::Prepare builds it."""
    bs, cfg = m["bs"], m["bscfg"]
    names = [n.decode() if isinstance(n, bytes) else str(n) for n in bs["poseNames"]]
    assert names[0] == "neutral", names[:3]
    poses = names[1:]
    neutral = bs["neutral"].reshape(-1).astype(np.float64)
    D = np.stack([bs[n].reshape(-1) for n in poses], 1).astype(np.float64)  # stored as deltas from neutral
    mask = bs["frontalMask"] if "frontalMask" in bs.files else None
    rows = (np.stack([3 * mask, 3 * mask + 1, 3 * mask + 2], 1).reshape(-1) if mask is not None else np.arange(len(neutral)))
    active = [i for i, a in enumerate(cfg["bsSolveActivePoses"]) if a]
    Da = D[rows][:, active]
    nv = len(neutral) // 3
    nm = neutral.reshape(nv, 3)
    s = float((np.linalg.norm(nm.max(0) - nm.min(0)) / cfg["templateBBSize"]) ** 2)
    sym = cfg["bsSolveSymmetryPoses"]
    pairs = {}
    for j, i in enumerate(active):
        if sym[i] >= 0:
            pairs.setdefault(sym[i], []).append(j)
    S = np.zeros((sum(1 for v in pairs.values() if len(v) == 2), len(active)))
    r = 0
    for v in pairs.values():
        if len(v) == 2:
            S[r, v[0]], S[r, v[1]] = 1, -1
            r += 1
    L1, L2, T, SY = cfg["strengthL1regularization"], cfg["strengthL2regularization"], cfg["strengthTemporalSmoothing"], cfg["strengthSymmetry"]
    n = len(active)
    A = (Da.T @ Da + L1 * L1 * 0.25 * s * np.ones((n, n)) + L2 * 10 * s * np.eye(n) + T * 100 * s * np.eye(n)
         + SY * 10 * s * S.T @ S)
    cancel = cfg["bsSolveCancelPoses"]
    cp = {}
    for j, i in enumerate(active):
        if cancel[i] >= 0:
            cp.setdefault(cancel[i], []).append(j)
    return {"poses": poses, "active": active, "rows": rows, "neutral": neutral[rows], "Da": Da, "A": A, "s": s, "T": T,
            "cancel": [tuple(v) for v in cp.values() if len(v) == 2], "mult": np.array(cfg["bsWeightMultipliers"]),
            "offs": np.array(cfg["bsWeightOffsets"])}


def qp_box(A, b, lo, hi):
    """min ½xᵀAx − bᵀx with lo ≤ x ≤ hi, A symmetric positive definite: with A = LLᵀ this is the bounded least
    squares ‖Lᵀx − L⁻¹b‖², solved by scipy's BVLS (Stark–Parker), the algorithm the SDK's bvls::solveSystem uses."""
    from scipy.linalg import cho_factor, solve_triangular
    from scipy.optimize import lsq_linear
    L = np.linalg.cholesky(A)
    y = solve_triangular(L, b, lower=True)
    return lsq_linear(L.T, y, bounds=(lo, hi), method="bvls").x


def solve(m, poses, log=print):
    """Poses (t, vertices) at 60 fps → ARKit weights [frames, 52] in the bs file's pose order, with times."""
    sv = solver(m)
    Da, A, rows = sv["Da"], sv["A"], sv["rows"]
    n = len(sv["active"])
    lo, hi = np.zeros(n), np.ones(n)
    prev = np.zeros(n)
    W, T = [], []
    t0 = time.time()
    for t, pose in poses:
        target = pose.astype(np.float64)[rows] - sv["neutral"]
        b = Da.T @ target + sv["T"] * sv["s"] * prev
        x = qp_box(A, b, lo, hi)
        if sv["cancel"]:
            hi2 = hi.copy()
            for i, j in sv["cancel"]:
                hi2[j if x[i] >= x[j] else i] = 1e-10
            x = qp_box(A, b, lo, hi2)
        prev = x
        w = np.zeros(len(sv["poses"]))
        w[sv["active"]] = x
        w = w * sv["mult"] + sv["offs"]
        W.append(w)
        T.append(t)
    log(f"  blendshape solve: {len(W)} frames in {time.time() - t0:.1f} s on {len(rows) // 3} frontal vertices, "
        f"{n} active poses, scale {sv['s']:.3f}")
    return np.array(T), np.clip(np.array(W, np.float32), 0, 1), sv["poses"]


def run(model_dir, audio, identity="Claire", seed=0, fps=30, log=print):
    """16 kHz audio → (weights [frames, 52] at `fps` in Apple's ARKit names, names, stats)."""
    m = load(model_dir, identity)
    t0 = time.time()
    sess = session(model_dir)
    t_load = time.time() - t0
    frames, secs = infer_skin(sess, m, audio, seed, log)
    poses = animate_skin(m, frames)
    T, W, names = solve(m, poses, log)
    # resample to `fps` (nearest 60 fps frame, which for 30 fps is every other one)
    n = int(np.ceil(len(audio) / 16000 * fps))
    idx = np.clip(np.searchsorted(T, np.arange(n) / fps - 1e-6), 0, len(T) - 1)
    stats = {"load_s": round(t_load, 2), "window_s": round(float(np.mean(secs)), 3), "windows": len(secs),
             "infer_s": round(float(np.sum(secs)), 2), "audio_s": round(len(audio) / 16000, 2), "identity": identity}
    return W[idx], names, stats
