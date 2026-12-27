"""LatentSync 1.6 (ByteDance; code Apache-2.0, weights CreativeML OpenRAIL++) on a Mac: a finished clip's lips
redrawn to match an audio track, on Apple's MPS. Its inference script assumes CUDA in four places, and a library
(decord) that has no macOS arm64 wheel; this runner keeps their pipeline and changes only those:

- decord: imported at the top of latentsync.utils.util for training readers; inference reads with OpenCV
  (read_video(use_decord=False)), so a stub module stands in.
- face detection: insightface's detector (buffalo_l, onnxruntime) on the CPU provider, not CUDA.
- the image processor, the affine warp and the pipeline on MPS; the whisper-tiny audio encoder on MPS or CPU.
- the VAE from a local folder (sd-vae-ft-mse), not downloaded at run time.

    python latentsync_run.py --repo DIR --ckpt DIR --vae DIR --video in.mp4 --audio in.wav --out out.mp4
           [--steps 20] [--guidance 1.5] [--fp16] [--deepcache] [--seed 1247]
Prints timing and the MPS memory peak as `LS …` lines.
"""
import argparse, os, sys, time, types


def stub_decord():
    m = types.ModuleType("decord")
    class _Missing:
        def __init__(self, *a, **k):
            raise RuntimeError("decord is not installed on this Mac: LatentSync's inference reads video with OpenCV")
    m.VideoReader = m.AudioReader = _Missing
    m.cpu = m.gpu = lambda *a, **k: None
    for sub in ("video_reader", "audio_reader", "ndarray", "bridge"):
        s = types.ModuleType("decord." + sub)
        s.VideoReader = s.AudioReader = _Missing
        s.cpu = lambda *a, **k: None
        s.bridge_out = lambda x: x
        setattr(m, sub, s)
        sys.modules["decord." + sub] = s
    sys.modules["decord"] = m


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--ckpt", required=True, help="folder with latentsync_unet.pt, whisper/tiny.pt, auxiliary/")
    ap.add_argument("--vae", required=True)
    ap.add_argument("--video", required=True)
    ap.add_argument("--audio", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--steps", type=int, default=20)
    ap.add_argument("--guidance", type=float, default=1.5)
    ap.add_argument("--seed", type=int, default=1247)
    ap.add_argument("--fp16", action="store_true")
    ap.add_argument("--deepcache", action="store_true")
    ap.add_argument("--whisper-device", default="mps")
    a = ap.parse_args()
    for k in ("repo", "ckpt", "vae", "video", "audio", "out"):
        setattr(a, k, os.path.abspath(getattr(a, k)))

    stub_decord()
    sys.path.insert(0, a.repo)
    os.chdir(a.repo)  # configs/, latentsync/utils/mask.png and temp/ are relative to the repo
    os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
    import torch
    from omegaconf import OmegaConf
    from diffusers import AutoencoderKL, DDIMScheduler
    from accelerate.utils import set_seed
    import latentsync.utils.face_detector as fdm
    import latentsync.utils.image_processor as ipm
    import latentsync.pipelines.lipsync_pipeline as lpm
    from latentsync.models.unet import UNet3DConditionModel
    from latentsync.whisper.audio2feature import Audio2Feature

    dev = "mps" if torch.backends.mps.is_available() else "cpu"
    aux = os.path.join(a.ckpt, "auxiliary")

    class CPUFaceDetector(fdm.FaceDetector):
        def __init__(self, device="cpu"):
            from insightface.app import FaceAnalysis
            self.app = FaceAnalysis(allowed_modules=["detection", "landmark_2d_106"], root=aux,
                                    providers=["CPUExecutionProvider"])
            self.app.prepare(ctx_id=-1, det_size=(fdm.INSIGHTFACE_DETECT_SIZE, fdm.INSIGHTFACE_DETECT_SIZE))

    ipm.FaceDetector = CPUFaceDetector
    _IP = ipm.ImageProcessor
    lpm.ImageProcessor = lambda resolution=512, device="cpu", mask_image=None: _IP(resolution, device=dev, mask_image=mask_image)

    config = OmegaConf.load("configs/unet/stage2_512.yaml")
    dtype = torch.float16 if a.fp16 else torch.float32
    t0 = time.time()
    scheduler = DDIMScheduler.from_pretrained("configs")
    whisper = os.path.join(a.ckpt, "whisper", "tiny.pt" if config.model.cross_attention_dim == 384 else "small.pt")
    audio_encoder = Audio2Feature(model_path=whisper, device=a.whisper_device, num_frames=config.data.num_frames,
                                  audio_feat_length=config.data.audio_feat_length)
    vae = AutoencoderKL.from_pretrained(a.vae, torch_dtype=dtype)
    vae.config.scaling_factor = 0.18215
    vae.config.shift_factor = 0
    unet, _ = UNet3DConditionModel.from_pretrained(OmegaConf.to_container(config.model),
                                                   os.path.join(a.ckpt, "latentsync_unet.pt"), device="cpu")
    unet = unet.to(dtype=dtype)
    pipe = lpm.LipsyncPipeline(vae=vae, audio_encoder=audio_encoder, unet=unet, scheduler=scheduler).to(dev)
    if a.deepcache:
        from DeepCache import DeepCacheSDHelper
        h = DeepCacheSDHelper(pipe=pipe)
        h.set_params(cache_interval=3, cache_branch_id=0)
        h.enable()
    set_seed(a.seed)
    t_load = time.time() - t0
    print(f"LS loaded in {t_load:.1f} s on {dev} ({'fp16' if a.fp16 else 'fp32'}, deepcache {a.deepcache})", flush=True)
    t1 = time.time()
    pipe(video_path=a.video, audio_path=a.audio, video_out_path=a.out,
         num_frames=config.data.num_frames, num_inference_steps=a.steps, guidance_scale=a.guidance, weight_dtype=dtype,
         width=config.data.resolution, height=config.data.resolution, mask_image_path=config.data.mask_image_path,
         temp_dir="temp")
    t_run = time.time() - t1
    peak = torch.mps.driver_allocated_memory() / 1e9 if dev == "mps" else 0
    print(f"LS done: load {t_load:.1f} s, lip-sync {t_run:.1f} s, MPS driver memory at the end {peak:.1f} GB", flush=True)


if __name__ == "__main__":
    main()
