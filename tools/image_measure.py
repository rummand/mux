"""One image request measured (docs/qwen-image.md): this checkout's server/images/image_server.py on a free port (asked of
the OS each run: 8322 is com.mux.minicpm-o's realtime server),
with klein, FLUX 3 Image Klein and Qwen-Image-2.1 configured from their weights in ~/.mux/models, a fresh process per run,
so the peak footprint (the process's lifetime maximum, load included) is the run's own. The live com.mux.images is never
touched. Synthetic people only.

  python3 tools/image_measure.py OUT_DIR LABEL MODEL [--steps N] [--size WxH] [--seed S] [--prompt TEXT | --prompt-file F] [IMAGE ...]

MODEL is a name the server knows (image-qwen, image-edit-qwen, image-edit-hq, image, ...). With images it is an edit
(the first image is the person or the picture being edited), without it text to image. Writes OUT_DIR/LABEL.png and
OUT_DIR/LABEL.log, appends a line to OUT_DIR/results.jsonl and prints it: seconds (load included), steps, size, peak
footprint, MLX peak, swap before and after. Refuses to start while swap is over 30 GB or the Mac has under NEED GB free."""
import argparse, base64, ctypes, json, os, re, socket, subprocess, sys, time, urllib.request, uuid

ap = argparse.ArgumentParser()
ap.add_argument("out"); ap.add_argument("label"); ap.add_argument("model")
ap.add_argument("--steps", type=int); ap.add_argument("--size", default="1024x1024"); ap.add_argument("--seed", default="11")
ap.add_argument("--prompt"); ap.add_argument("--prompt-file"); ap.add_argument("--need", type=float, default=32.0)
ap.add_argument("images", nargs="*")
a = ap.parse_args()
prompt = open(a.prompt_file).read().strip() if a.prompt_file else (a.prompt or "")
if not prompt:
    sys.exit("a prompt is needed (--prompt or --prompt-file)")

M = os.path.expanduser("~/.mux/models")
SRV = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server", "images", "image_server.py")
with socket.socket() as _s:  # a port nothing listens on (a fixed one collided with the realtime server on 8322)
    _s.bind(("127.0.0.1", 0))
    PORT = _s.getsockname()[1]
env = dict(os.environ, MUX_IMAGES_PORT=str(PORT), HF_HUB_OFFLINE="1", HF_HUB_CACHE=f"{M}/hf", MUX_IMAGES_MIN_FREE_GB="0",
           MUX_IMAGE_MODEL="flux2-klein-4b-q4", MUX_IMAGE_BASE_MODEL="flux2-klein-4b", MUX_IMAGE_MODEL_PATH=f"{M}/flux2-klein-4b-mflux-q4",
           MUX_IMAGE_HQ_MODEL="flux3-image-klein-q8", MUX_IMAGE_HQ_BASE_MODEL="flux3-image-klein",
           MUX_IMAGE_HQ_MODEL_PATH=f"{M}/flux-3-image-klein-mflux-q8", MUX_IMAGE_HQ_MIN_FREE_GB="0",
           MUX_IMAGE_QWEN_MODEL="qwen-image-2.1-q8", MUX_IMAGE_QWEN_MODEL_PATH=f"{M}/qwen-image-2.1-mflux-q8", MUX_IMAGE_QWEN_MIN_FREE_GB="0")


class RU(ctypes.Structure):
    _fields_ = [("uuid", ctypes.c_uint8 * 16)] + [(n, ctypes.c_uint64) for n in (
        "user_time system_time pkg_idle_wkups interrupt_wkups pageins wired_size resident_size phys_footprint "
        "proc_start_abstime proc_exit_abstime child_user_time child_system_time child_pkg_idle_wkups "
        "child_interrupt_wkups child_pageins child_elapsed_abstime diskio_bytesread diskio_byteswritten "
        "cpu_time_qos_default cpu_time_qos_maintenance cpu_time_qos_background cpu_time_qos_utility "
        "cpu_time_qos_legacy cpu_time_qos_user_initiated cpu_time_qos_user_interactive billed_system_time "
        "serviced_system_time logical_writes lifetime_max_phys_footprint instructions cycles billed_energy "
        "serviced_energy interval_max_phys_footprint runnable_time").split()]


libc = ctypes.CDLL("/usr/lib/libSystem.dylib")


def footprint(pid):
    ru = RU()
    libc.proc_pid_rusage(pid, 4, ctypes.byref(ru))
    return ru.lifetime_max_phys_footprint / 1024**3


def swap_gb():
    used = subprocess.run(["sysctl", "-n", "vm.swapusage"], capture_output=True, text=True).stdout.split("used = ")[1].split()[0]
    return float(used.rstrip("M")) / 1024


def free_gb():
    out = subprocess.run(["vm_stat"], capture_output=True, text=True).stdout
    page = int(out.split("page size of ")[1].split()[0])
    pages = {k.strip(): int(v.strip().rstrip(".")) for k, v in (ln.split(":", 1) for ln in out.splitlines()[1:] if ":" in ln)}
    return sum(pages.get(k, 0) for k in ("Pages free", "Pages inactive", "Pages purgeable", "Pages speculative")) * page / 1024**3


s0, f0 = swap_gb(), free_gb()
if s0 > 30:
    sys.exit(f"swap is {s0:.1f} GB (over 30): not now")
if f0 < a.need:
    sys.exit(f"only {f0:.1f} GB free (want {a.need:g}): not now")
os.makedirs(a.out, exist_ok=True)
log = open(f"{a.out}/{a.label}.log", "w")
p = subprocess.Popen([os.path.expanduser("~/.mux/images-venv/bin/python"), SRV], env=env, stderr=log, stdout=log)
try:
    for _ in range(120):  # up when /v1/models is this image server's (it lists the Qwen model), not anything else's
        try:
            if b"qwen-image-2.1-q8" in urllib.request.urlopen(f"http://127.0.0.1:{PORT}/v1/models", timeout=1).read():
                break
        except Exception:  # noqa: BLE001
            pass
        if p.poll() is not None:
            sys.exit(f"the image server exited ({p.returncode}): see {a.out}/{a.label}.log")
        time.sleep(0.5)
    else:
        sys.exit(f"the image server did not come up on :{PORT}: see {a.out}/{a.label}.log")
    fields = {"prompt": prompt, "model": a.model, "seed": a.seed, "size": a.size, **({"steps": str(a.steps)} if a.steps else {})}
    if a.images:
        b = uuid.uuid4().hex
        body = b"".join(f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode() for k, v in fields.items())
        for f in a.images:
            body += f"--{b}\r\nContent-Disposition: form-data; name=\"image[]\"; filename=\"{os.path.basename(f)}\"\r\nContent-Type: image/png\r\n\r\n".encode()
            body += open(f, "rb").read() + b"\r\n"
        body += f"--{b}--\r\n".encode()
        req = urllib.request.Request(f"http://127.0.0.1:{PORT}/v1/images/edits", data=body, headers={"content-type": f"multipart/form-data; boundary={b}"})
    else:
        req = urllib.request.Request(f"http://127.0.0.1:{PORT}/v1/images/generations", data=json.dumps(fields).encode(), headers={"content-type": "application/json"})
    t = time.time()
    with urllib.request.urlopen(req, timeout=7200) as r:
        d = json.loads(r.read())
    dt = time.time() - t
    open(f"{a.out}/{a.label}.png", "wb").write(base64.b64decode(d["data"][0]["b64_json"]))
    peak = footprint(p.pid)
finally:
    p.terminate()
    p.wait(60)
    log.close()
text = open(f"{a.out}/{a.label}.log").read()
done = re.findall(r"request done \(([^,]+), (\d+) images, (\d+) steps, ([\d.]+) s\): .*peak ([\d.]+) GB", text)
loaded = re.findall(r"loaded \S+ \S+ \(.*\) in (\d+) s", text)
res = {"label": a.label, "model": d.get("model"), "images": len(a.images), "steps": int(done[-1][2]) if done else a.steps, "size": a.size,
       "seconds_incl_load": round(dt, 1), "load_s": int(loaded[-1]) if loaded else None,
       "peak_footprint_gb": round(peak, 1), "mlx_peak_gb": float(done[-1][4]) if done else None,
       "swap_before_gb": round(s0, 1), "swap_after_gb": round(swap_gb(), 1), "free_before_gb": round(f0, 1)}
print(json.dumps(res), flush=True)
open(f"{a.out}/results.jsonl", "a").write(json.dumps(res) + "\n")
