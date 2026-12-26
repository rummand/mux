"""The video-hunyuan server (HunyuanVideo 1.5 through diffusers) without its weights: the job API, validation, the
variant a request picks, the AI label that is always on, progress and cancel through the scheduler's step, the memory
and swap guards, LoRAs (names mapped from Tencent's / ComfyUI's / kohya's to diffusers', alpha folded, kept or replaced
between jobs) — with a stand-in pipeline that records what it was given and returns frames of the asked size. Attention
in slices is checked against attention whole (numpy).

Where PyTorch is installed (the Mac's ~/.mux/video-hunyuan-venv: deploy/video-hunyuan.sh runs this file there) it also
checks the conv3d-by-frames VAE path against diffusers' own conv3d, and attention in slices with torch's SDPA.

Run: python3 server/video/test_hunyuan_server.py  (numpy, Pillow and ffmpeg; PyTorch and diffusers optional)
What it cannot prove: the pictures of the real model. That is deploy/video-hunyuan.sh's test clip, on the Mac.
"""
import base64, http.client, importlib.util, io, json, os, subprocess, sys, tempfile, threading, time

here = os.path.dirname(os.path.abspath(__file__))
tmp = tempfile.mkdtemp(prefix="mux-hunyuan-test-")
os.environ["MUX_VIDEO_GPU_LOCK"] = os.path.join(tmp, "video-gpu.lock")
os.environ["MUX_HUNYUAN_DIR"] = os.path.join(tmp, "models")
os.environ["MUX_LORA_DIR"] = os.path.join(tmp, "loras")
os.environ["MUX_HUNYUAN_DEVICE"] = "cpu"   # the stand-in runs no PyTorch (the server uses "mps")
for k in ("MIN_FREE_GB", "RUN_FREE_GB", "SWITCH_FREE_GB", "MAX_SWAP_GB", "WAIT_MEM_S"):
    os.environ[f"MUX_HUNYUAN_{k}"] = "0"
os.makedirs(os.path.join(tmp, "loras", "hunyuan15"))
for d in ("base", "480p_t2v_distilled", "480p_i2v_step_distilled"):   # i2v-720 is not installed
    os.makedirs(os.path.join(tmp, "models", "hunyuanvideo-1.5-" + d, "transformer"))
    open(os.path.join(tmp, "models", "hunyuanvideo-1.5-" + d, "transformer", "config.json"), "w").write("{}")

spec = importlib.util.spec_from_file_location("hunyuan_server", os.path.join(here, "hunyuan_server.py"))
hs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hs)
vs = hs.vs

import numpy as np
from PIL import Image

ok = lambda name: print(f"ok {name}", flush=True)
calls = []        # what the stand-in pipeline was called with
lora_log = []     # what the stand-in transformer was asked to do
loads = []        # variants loaded


class FakeScheduler:
    def step(self, *a, **kw):
        time.sleep(float(os.environ.get("FAKE_SLEEP", "0")))
        return "x"


class FakeTransformer:
    def load_lora_adapter(self, sd, adapter_name, prefix):
        lora_log.append(("load", adapter_name, prefix, sorted(sd)))

    def set_adapters(self, names, weights):
        lora_log.append(("set", list(names), list(weights)))

    def unload_lora(self):
        lora_log.append(("unload",))


class FakePipe:
    def __init__(self, variant):
        self.variant, self.scheduler, self.guider, self.transformer = variant, FakeScheduler(), "guider", FakeTransformer()

    def __call__(self, **kw):
        calls.append({**kw, "variant": self.variant, "guider": self.guider})
        if os.environ.get("FAKE_FAIL"):
            raise RuntimeError("MPS backend out of memory (MPS allocated: 80 GB)")
        for _ in range(kw["num_inference_steps"]):
            self.scheduler.step()
        if self.variant.startswith("i2v"):   # diffusers' bucket for the image's aspect at the variant's target size
            w, h = hs.VARIANTS[self.variant]["sizes"]["848x480" if kw["image"].width > kw["image"].height else "480x832"]
        else:
            w, h = kw["width"], kw["height"]

        class Out:
            frames = [np.full((kw["num_frames"], h, w, 3), 0.25, dtype=np.float32)]
        return Out()


def fake_load(state, name):
    loads.append(name)
    state.shared = state.shared or {"vae": "vae"}
    state.pipe, state.variant, state.loras = FakePipe(name), name, ()
    return 0.5


hs.load_variant = fake_load
hs.generator = lambda seed: ("gen", seed)
hs.make_guider = lambda scale: ("cfg", scale)
hs.load_lora_file = lambda path: json.load(open(path))   # the stand-in LoRA files are JSON of shapes
hs.footprint_gb = lambda pid=None: 3.0


def png_b64(size, color=(200, 30, 40)):
    b = io.BytesIO(); Image.new("RGB", size, color).save(b, format="PNG"); return base64.b64encode(b.getvalue()).decode()


server = hs.start(0)
port = server.server_address[1]
threading.Thread(target=server.serve_forever, daemon=True).start()


def call(method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    c.request(method, path, body=json.dumps(body).encode() if body is not None else None, headers={"content-type": "application/json"})
    r = c.getresponse(); out = r.read(); c.close()
    try:
        return r.status, json.loads(out)
    except ValueError:
        return r.status, out


def wait(jid, limit=60):
    t = time.time()
    while time.time() - t < limit:
        s, j = call("GET", f"/v1/videos/{jid}")
        if j["status"] in ("succeeded", "failed", "cancelled"):
            return j
        time.sleep(0.05)
    raise AssertionError(j)


def probe(data):
    p = os.path.join(tmp, "got.mp4"); open(p, "wb").write(data)
    return json.loads(subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries", "stream=width,height,nb_read_frames:format_tags",
                                      "-of", "json", p], capture_output=True, text=True).stdout)


# ── text to video, 480p: the distilled model, the label always on ────────────────────────────────────────────────
s, j = call("GET", "/health")
assert s == 200 and j["data"][0]["id"] == "hunyuanvideo-1.5", j
BASE = {"model": "video-hunyuan", "prompt": "A woman walks through a sunlit loft, slow dolly", "seconds": 2, "seed": 5}
s, j = call("POST", "/v1/videos/generations", BASE)
assert s == 202 and j["model"] == "hunyuanvideo-1.5", (s, j)
done = wait(j["id"])
assert done["status"] == "succeeded", done
assert done["label_burned"] is True and done["variant"] == "t2v-480" and done["steps"] == 50 and done["size"] == "848x480", done
assert done["stats"]["load_s"] == 0.5 and done["stats"]["peak_gb"] == 3.0, done
c = calls[-1]
assert (c["variant"], c["width"], c["height"], c["num_frames"], c["num_inference_steps"], c["generator"]) == ("t2v-480", 848, 480, 49, 50, ("gen", 5)), c
assert "negative_prompt" not in c and c["output_type"] == "np" and "image" not in c, c
s, data = call("GET", f"/v1/videos/{j['id']}/content")
p = probe(data)
st = p["streams"][0]
assert (st["width"], st["height"], int(st["nb_read_frames"])) == (848, 480, 48), p     # 49 made, cut to seconds × fps
assert p["format"]["tags"].get("comment") == "AI-generated", p["format"]
px = subprocess.run(["ffmpeg", "-v", "error", "-i", os.path.join(tmp, "got.mp4"), "-vf", "select=eq(n\\,47)", "-frames:v", "1", "-f", "rawvideo",
                     "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
last = np.frombuffer(px, np.uint8).reshape(480, 848, 3)
assert abs(int(last[5, 5, 0]) - 64) < 8 and np.abs(last[440:465, 760:830].astype(int) - 64).max() > 40, "no mark in the last frame"
ok("text to video at 480p: the CFG-distilled model, 4k+1 frames cut to seconds × fps, the AI label in every frame and the metadata")

# 720p text to video: the full model, its guidance asked for; the variant swapped in
s, j = call("POST", "/v1/videos/generations", {**BASE, "size": "720x1280", "seconds": 1, "fps": 16, "steps": 20, "guidance_scale": 4.5,
                                               "negative_prompt": "blurry", "label": {"text": "AI-generated · Thread", "position": "top-left"}})
done = wait(j["id"])
assert done["status"] == "succeeded" and done["variant"] == "t2v-720" and done["label_burned"] is True, done
c = calls[-1]
assert (c["width"], c["height"], c["num_frames"], c["num_inference_steps"], c["negative_prompt"], c["guider"]) == (720, 1280, 17, 20, "blurry", ("cfg", 4.5)), c
assert loads[-2:] == ["t2v-480", "t2v-720"], loads
ok("720p text to video: the full model swapped in, steps and guidance as asked, a label as asked")

# image to video: the step-distilled 480p model, the image cropped to the size's shape first; portrait alias
s, j = call("POST", "/v1/videos/generations", {**BASE, "image_b64": png_b64((1000, 1000)), "size": "480x848", "seconds": 1})
done = wait(j["id"])
assert done["status"] == "succeeded" and done["variant"] == "i2v-480" and done["steps"] == 8 and done["size"] == "480x832", done
c = calls[-1]
assert c["image"].size == (480, 832) and c["num_inference_steps"] == 8 and "width" not in c, c
s, data = call("GET", f"/v1/videos/{j['id']}/content")
st = probe(data)["streams"][0]
assert (st["width"], st["height"]) == (480, 832), st
ok("image to video: the step-distilled 480p model at 8 steps, the image cropped to the size's shape, a portrait asked as 480x848 made at 480x832")

# ── 400s ─────────────────────────────────────────────────────────────────────────────────────────────────────────
for change, word in [({"label": False}, "label"), ({"model": "video-hq"}, "model"), ({"seconds": 6}, "seconds"), ({"fps": 30}, "fps"),
                     ({"seconds": 5, "fps": 24.5}, "fps"), ({"size": "832x480"}, "size"), ({"prompt": " "}, "prompt"), ({"seed": -1}, "seed"),
                     ({"steps": 60}, "steps"), ({"guidance_scale": 5}, "guidance_scale"), ({"image_b64": png_b64((64, 64)), "steps": 20}, "steps"),
                     ({"image_b64": png_b64((64, 64)), "size": "1280x720"}, "i2v-720"), ({"control": {"type": "depth"}}, "control"),
                     ({"reference_images_b64": ["AA=="]}, "reference_images_b64"), ({"image_b64": "bm90IGFuIGltYWdl"}, "image_b64"),
                     ({"label": {"position": "middle"}}, "label.position"), ({"negative_prompt": 3}, "negative_prompt")]:
    s, j = call("POST", "/v1/videos/generations", {**BASE, **change})
    assert s == 400 and word in j["error"]["message"], (change, s, j)
ok("400 names what is wrong; the label cannot be turned off; a variant not installed says how to install it")

# ── LoRAs: names mapped, alpha folded, kept between jobs, replaced, refused outside the library ──────────────────────
assert hs.lora_module("diffusion_model.double_blocks.3.img_attn_q") == "transformer_blocks.3.attn.to_q"
assert hs.lora_module("lora_unet_double_blocks_12_txt_mlp_fc2") == "transformer_blocks.12.ff_context.net.2"
assert hs.lora_module("double_blocks.0.img_mod.linear") == "transformer_blocks.0.norm1.linear"
assert hs.lora_module("transformer.transformer_blocks.53.attn.add_v_proj") == "transformer_blocks.53.attn.add_v_proj"
assert hs.lora_module("diffusion_model.txt_in.input_embedder") is None and hs.lora_module("double_blocks.0.img_attn_qkv") is None
sd = {"diffusion_model.double_blocks.0.img_attn_q.lora_down.weight": np.ones((4, 2048)), "diffusion_model.double_blocks.0.img_attn_q.lora_up.weight": np.ones((2048, 4)),
      "diffusion_model.double_blocks.0.img_attn_q.alpha": np.array(2.0), "diffusion_model.txt_in.c_embedder.linear_1.lora_A.weight": np.ones((4, 8)),
      "diffusion_model.txt_in.c_embedder.linear_1.lora_B.weight": np.ones((8, 4)), "diffusion_model.double_blocks.1.img_mlp.fc1.lora_A.weight": np.ones((8, 2048)),
      "diffusion_model.double_blocks.1.img_mlp.fc1.lora_B.weight": np.ones((8192, 8))}
out, mapped, skipped = hs.lora_state_dict(sd)
assert mapped == 2 and skipped == 2, (mapped, skipped)
assert sorted(out) == ["transformer.transformer_blocks.0.attn.to_q.lora_A.weight", "transformer.transformer_blocks.0.attn.to_q.lora_B.weight",
                       "transformer.transformer_blocks.1.ff.net.0.proj.lora_A.weight", "transformer.transformer_blocks.1.ff.net.0.proj.lora_B.weight"], sorted(out)
assert out["transformer.transformer_blocks.0.attn.to_q.lora_B.weight"][0, 0] == 0.5 and out["transformer.transformer_blocks.1.ff.net.0.proj.lora_B.weight"][0, 0] == 1
ok("LoRA names: Tencent's, ComfyUI's, kohya's and diffusers' to diffusers'; alpha / rank folded into B; modules it lacks not taken")

files = {}
for name, keys in (("core", ["diffusion_model.double_blocks.0.img_attn_q"]), ("refiner", ["double_blocks.2.txt_attn_proj"]), ("none", ["txt_in.foo"])):
    files[name] = os.path.join(tmp, "loras", "hunyuan15", f"{name}.safetensors")
    json.dump({f"{k}.{ab}.weight": 1 for k in keys for ab in ("lora_A", "lora_B")}, open(files[name], "w"))
hs.lora_state_dict, real_lsd = (lambda d: real_lsd({k: np.ones((1, 1)) for k in d})), hs.lora_state_dict
L = [{"id": "hv15-nsfw-core", "scale": 0.25, "sha256": "ab" * 32, "path": files["core"]}, {"id": "hv15-nsfw-refiner", "scale": 0.25, "sha256": "cd" * 32, "path": files["refiner"]}]
lora_log.clear()
s, j = call("POST", "/v1/videos/generations", {**BASE, "loras": L})
done = wait(j["id"])
assert done["status"] == "succeeded" and [x["id"] for x in done["loras_applied"]] == ["hv15-nsfw-core", "hv15-nsfw-refiner"], done
assert lora_log == [("load", "mux0", "transformer", ["transformer.transformer_blocks.0.attn.to_q.lora_A.weight", "transformer.transformer_blocks.0.attn.to_q.lora_B.weight"]),
                    ("load", "mux1", "transformer", ["transformer.transformer_blocks.2.attn.to_add_out.lora_A.weight", "transformer.transformer_blocks.2.attn.to_add_out.lora_B.weight"]),
                    ("set", ["mux0", "mux1"], [0.25, 0.25])], lora_log
lora_log.clear()
s, j = call("POST", "/v1/videos/generations", {**BASE, "loras": L})
assert wait(j["id"])["status"] == "succeeded" and lora_log == [], lora_log            # the same set: kept
s, j = call("POST", "/v1/videos/generations", {**BASE, "loras": [{**L[0], "scale": 0.5}, L[1]]})
assert wait(j["id"])["status"] == "succeeded" and lora_log == [("set", ["mux0", "mux1"], [0.5, 0.25])], lora_log   # new scales only
lora_log.clear()
s, j = call("POST", "/v1/videos/generations", BASE)
assert wait(j["id"])["status"] == "succeeded" and lora_log == [("unload",)], lora_log    # none: they go
lora_log.clear()
s, j = call("POST", "/v1/videos/generations", {**BASE, "loras": [{"id": "x", "scale": 1, "path": files["none"]}]})
done = wait(j["id"])
assert done["status"] == "failed" and "no layer" in done["error"]["message"] and lora_log == [("unload",)], (done, lora_log)
for bad in ([{"id": "x", "scale": 1, "path": "/etc/passwd"}], [{"id": "x", "scale": 2.5, "path": files["core"]}], L * 2):
    s, j = call("POST", "/v1/videos/generations", {**BASE, "loras": bad})
    assert s == 400 and "loras" in j["error"]["message"], (bad, s, j)
hs.lora_state_dict = real_lsd
ok("LoRAs: loaded as PEFT adapters at their scales, kept for the same set, rescaled, unloaded; a file with no HunyuanVideo layer fails; outside paths refused")

# ── failures, guards and cancel ──────────────────────────────────────────────────────────────────────────────────
os.environ["FAKE_FAIL"] = "1"
s, j = call("POST", "/v1/videos/generations", BASE)
done = wait(j["id"])
assert done["status"] == "failed" and done["error"]["type"] == "out_of_memory" and not done["label_burned"], done
del os.environ["FAKE_FAIL"]
ok("an MPS out-of-memory is out_of_memory, and no label is claimed")

hs.RUN_FREE_GB, real_avail = 10**6, vs.available_gb
vs.available_gb = lambda: 12.0
s, j = call("POST", "/v1/videos/generations", BASE)
done = wait(j["id"])
assert done["status"] == "failed" and done["error"]["type"] == "out_of_memory" and "12 GB free" in done["error"]["message"], done
hs.RUN_FREE_GB, vs.available_gb = 0, real_avail
hs.MAX_SWAP_GB, real_swap = 30, hs.swap_gb
swaps = iter([24.0])
hs.swap_gb = lambda: next(swaps, 36.0)   # this clip pushes the Mac 12 GB deeper into swap, past 30: stopped
os.environ["FAKE_SLEEP"] = "0.2"
real_last = time.time
s, j = call("POST", "/v1/videos/generations", {**BASE, "image_b64": png_b64((800, 450)), "seconds": 1})   # 8 steps
done = wait(j["id"])
assert done["status"] == "failed" and done["error"]["type"] == "out_of_memory" and "swap" in done["error"]["message"], done
hs.MAX_SWAP_GB, hs.swap_gb = 0, real_swap
hs.RUN_FREE_GB, hs.WAIT_MEM_S = 30, 20
left = iter([12.0, 12.0])
vs.available_gb = lambda: next(left, 64.0)   # short twice (another model still loaded), then let go
s, j = call("POST", "/v1/videos/generations", {**BASE, "image_b64": png_b64((800, 450)), "seconds": 1})
assert wait(j["id"])["status"] == "succeeded"
hs.RUN_FREE_GB, hs.WAIT_MEM_S, vs.available_gb = 0, 0, real_avail
ok("too little memory: waited for, then refused in words; a clip that pushes the Mac into swap is stopped")

os.environ["FAKE_SLEEP"] = "0.05"
s, j = call("POST", "/v1/videos/generations", BASE)   # 50 steps
t = time.time()
while call("GET", f"/v1/videos/{j['id']}")[1]["progress"] < 0.2:
    assert time.time() - t < 20
    time.sleep(0.05)
mid = call("GET", f"/v1/videos/{j['id']}")[1]
assert mid["status"] == "running" and 0.05 < mid["progress"] < 0.95, mid
s, c = call("POST", f"/v1/videos/{j['id']}/cancel")
assert c["status"] == "cancelled", c
assert wait(j["id"])["status"] == "cancelled"
del os.environ["FAKE_SLEEP"]
hs.TIMEOUT_S = 0
s, j = call("POST", "/v1/videos/generations", BASE)
done = wait(j["id"])
assert done["status"] == "failed" and "minutes" in done["error"]["message"], done
hs.TIMEOUT_S = 3600
ok("progress follows the scheduler's steps; a cancel stops the job at its next step; a clip past the time limit is stopped")

assert hs.frames_for(48) == 49 and hs.frames_for(49) == 49 and hs.frames_for(120) == 121 and hs.frames_for(1) == 1
ok("frames_for: 4k+1")

# ── attention in slices equals attention whole ───────────────────────────────────────────────────────────────────
def attn(q, k, v, attn_mask=None, dropout_p=0.0, is_causal=False, scale=None):
    s_ = q @ np.swapaxes(k, -1, -2) / np.sqrt(q.shape[-1])
    if attn_mask is not None:
        s_ = np.where(attn_mask, s_, -1e9)
    e = np.exp(s_ - s_.max(-1, keepdims=True))
    return (e / e.sum(-1, keepdims=True)) @ v


rng = np.random.default_rng(7)
q, k, v = (rng.standard_normal((1, 2, 37, 8)) for _ in range(3))
mask = np.ones((1, 1, 37, 37), bool); mask[..., 30:] = False; mask[..., 30:, :] = True
whole = attn(q, k, v, attn_mask=mask)
sliced = hs.chunked_attention(attn, lambda xs, d: np.concatenate(xs, axis=d), budget=2 * 37 * 4 * 5)(q, k, v, attn_mask=mask)   # 5 rows a slice
assert np.allclose(whole, sliced), np.abs(whole - sliced).max()
assert np.allclose(hs.chunked_attention(attn, None, budget=10**9)(q, k, v, attn_mask=mask), whole)   # under budget: whole
by_name = hs.chunked_attention(attn, lambda xs, d: np.concatenate(xs, axis=d), budget=2 * 37 * 4 * 5)(query=q, key=k, value=v, attn_mask=mask)
assert np.allclose(whole, by_name)   # diffusers passes query=, key=, value= (the Mac's first run failed on that, 2026-12-26)
ok("attention in slices of queries (the mask's rows cut with them) equals attention whole")
ok("the same when called with query=, key=, value= as diffusers does")

# ── with PyTorch (the Mac's venv): conv3d by frames and sliced SDPA against PyTorch's own ──────────────────────────
try:
    import torch
    import torch.nn.functional as F
except ImportError:
    torch = None
if torch is not None:
    sdpa = hs.chunked_attention(F.scaled_dot_product_attention, lambda xs, d: torch.cat(xs, dim=d), budget=2 * 64 * 4 * 7)
    tq, tk, tv = (torch.randn(1, 2, 50, 16) for _ in range(3))
    tm = torch.ones(1, 1, 50, 64, dtype=torch.bool)
    tk, tv = torch.randn(1, 2, 64, 16), torch.randn(1, 2, 64, 16)
    assert torch.allclose(sdpa(tq, tk, tv, attn_mask=tm), F.scaled_dot_product_attention(tq, tk, tv, attn_mask=tm), atol=1e-5)
    try:
        from diffusers.models.autoencoders.autoencoder_kl_hunyuanvideo15 import HunyuanVideo15CausalConv3d
    except ImportError:
        HunyuanVideo15CausalConv3d = None
    if HunyuanVideo15CausalConv3d is not None:
        torch.manual_seed(0)
        for cin, cout, ks in ((4, 6, 3), (3, 5, 1)):
            m = HunyuanVideo15CausalConv3d(cin, cout, kernel_size=ks)
            x = torch.randn(1, cin, 5, 9, 7)
            assert torch.allclose(m(x), hs.conv3d_by_frames(m, x), atol=1e-5), (cin, cout, ks)
        ok("with PyTorch: sliced SDPA equals SDPA; conv3d by frames equals diffusers' HunyuanVideo15CausalConv3d")
    else:
        ok("with PyTorch: sliced SDPA equals SDPA (diffusers not installed: conv3d check skipped)")
else:
    print("skip: PyTorch is not installed here (the Mac's venv runs these checks)", flush=True)
print("all hunyuan_server tests passed")
