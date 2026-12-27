"""LAM-A2E (Alibaba 3DAIGC, aigc3d/LAM_Audio2Expression, Apache-2.0 code and weights): audio → 52 ARKit blendshapes
at 30 fps, wav2vec2-base encoder + identity-conditioned decoder, on Apple's MPS (or the CPU). Its own inference
assumes CUDA (`.cuda()` everywhere) and an older torch.load; here the network is built and loaded directly, on the
device asked for, and its own post-processing runs as theirs does (mouth closed in silence, Savitzky–Golay smoothing,
left/right symmetry, eye blinks).

    lam_a2e.run(repo_dir, weight_path, audio16k, device="mps") → (weights [frames, 52] in LAM's ARKit order, names, stats)
"""
import importlib, math, os, sys, time

import numpy as np

BACKBONE = dict(pretrained_encoder_type="wav2vec", pretrained_encoder_path="facebook/wav2vec2-base-960h",
                num_identity_classes=12, identity_feat_dim=64, hidden_dim=512, expression_dim=52, norm_type="ln",
                use_transformer=False, num_attention_heads=8, num_transformer_layers=6)


def run(repo, weight, audio, device="mps", id_idx=0, log=print):
    import torch
    import torch.nn.functional as F
    if device == "mps" and not torch.backends.mps.is_available():
        device = "cpu"
    sys.path.insert(0, repo)
    cwd = os.getcwd()
    os.chdir(repo)  # their config paths are relative to the repo
    try:
        net = importlib.import_module("models.network")
        mu = importlib.import_module("models.utils")
        t0 = time.time()
        kw = dict(BACKBONE, wav2vec2_config_path=os.path.join(repo, "configs", "wav2vec2_config.json"))
        # pretrained_encoder_path does not exist as a folder, so the encoder is built from the config, not downloaded
        model = net.Audio2Expression(**kw)
        ck = torch.load(weight, map_location="cpu", weights_only=True)  # tensors only: no pickled code runs
        sd = {k.replace("module.", "", 1).replace("backbone.", "", 1): v for k, v in ck["state_dict"].items()}
        missing, unexpected = model.load_state_dict(sd, strict=False)
        if missing:
            raise SystemExit(f"LAM weights: {len(missing)} missing keys, e.g. {missing[:3]}")
        model = model.to(device).eval()
        t_load = time.time() - t0
        with torch.no_grad():
            inp = {"id_idx": F.one_hot(torch.tensor(id_idx), 12).to(device)[None],
                   "input_audio_array": torch.from_numpy(audio.astype(np.float32)).to(device)[None]}
            if device == "mps":
                torch.mps.synchronize()
            t1 = time.time()
            out = model(inp)
            if device == "mps":
                torch.mps.synchronize()
            t_inf = time.time() - t1
        exp = out.squeeze(0).float().cpu().numpy()
        frames = math.ceil(len(audio) / 16000 * 30)
        vol = __import__("librosa").feature.rms(y=audio, frame_length=int(16000 / 30), hop_length=int(16000 / 30))[0][:frames]
        exp = mu.smooth_mouth_movements(exp, 0, vol)
        exp, _ = mu.apply_savitzky_golay_smoothing(exp, window_length=5)
        exp = mu.symmetrize_blendshapes(exp)
        exp = mu.apply_random_eye_blinks(exp)
        names = list(mu.ARKitBlendShape)
        log(f"  LAM-A2E on {device}: load {t_load:.1f} s, inference {t_inf:.2f} s for {len(audio) / 16000:.1f} s of audio, "
            f"{exp.shape[0]} frames; ignored keys {len(unexpected)}")
        return np.clip(exp, 0, 1).astype(np.float32), names, {"load_s": round(t_load, 2), "infer_s": round(t_inf, 3),
                                                              "device": device}
    finally:
        os.chdir(cwd)
