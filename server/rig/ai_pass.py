"""The AI pass for a take in the real pavilion, the 19-Dec way (Thread's PAVILION.md, "The room made real"): the room's
pixels come from the camera's made-real plate and nothing else; the model draws only her. numpy + Pillow + ffmpeg.

    python3 ai_pass.py clean   BASE KEYFILE PLATE.png OUT.png       the still's person taken out of the plate (image-edit-hq,
                                                                   fixtures/prompts/plate-clean-inside.txt): the plate Thread
                                                                   made is still 1, with Elin standing in it
    python3 ai_pass.py prepare TAKE PLATE.png WORK [--person x0,y0,x1,y1]
                                                                   the plate put on our room (fit_affine, checked: edges sheet),
                                                                   layout.mp4 (our shaded take), first.png (the plate with our
                                                                   frame 1 in it), request.json for video-hq-25
    python3 ai_pass.py run     BASE KEYFILE WORK                   POST request.json to /videos/generations, poll, WORK/ai.mp4;
                                                                   refused if mux did not burn the AI label in
    python3 ai_pass.py comp    TAKE WORK [CLIP.mp4] OUT.mp4        every frame: the plate (following the camera's drift) except
                                                                   her (TAKE/mask_*) from CLIP, and the plate darkened by her
                                                                   shadow (TAKE/shadow_*); the AI label burned in again. CLIP
                                                                   defaults to WORK/ai.mp4; our own frames (TAKE/f_*) give a
                                                                   preview before the model runs (clip "render")

TAKE is render_walk.py's frame folder for a pavilion take (f_*, mask_*, shadow_*, room.png, camera.json); BASE is mux's
/v1 URL; KEYFILE holds the key (never printed). Prints counts and states only.
"""
import base64, glob, json, os, subprocess, sys, tempfile, time, urllib.error, urllib.request
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import plate_check as PC  # noqa: E402

LABEL = "AI-generated"


def _call(base, keyfile, method, path, body=None, raw=False, form=None):
    key = open(keyfile).read().strip()
    headers = {"Authorization": "Bearer " + key}
    data = None
    if form is not None:
        data, ctype = form
        headers["content-type"] = ctype
    elif body is not None:
        data = json.dumps(body).encode(); headers["content-type"] = "application/json"
    r = urllib.request.Request(base.rstrip("/") + path, method=method, data=data, headers=headers)
    for attempt in range(5):
        try:
            with urllib.request.urlopen(r, timeout=600) as f:
                d = f.read()
                return d if raw else json.loads(d)
        except urllib.error.HTTPError as e:
            if e.code in (502, 503) and attempt < 4:
                print("  mux", e.code, "- waiting a minute", flush=True); time.sleep(60); continue
            print("  ✗ HTTP", e.code, e.read()[:400].decode(errors="replace")); sys.exit(1)


def _multipart(fields, files):
    b = "----muxaipass%d" % int(time.time() * 1000)
    out = []
    for k, v in fields.items():
        out.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % (b, k, v)).encode())
    for k, (name, data, ctype) in files:
        out.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\nContent-Type: %s\r\n\r\n" % (b, k, name, ctype)).encode())
        out.append(data); out.append(b"\r\n")
    out.append(("--%s--\r\n" % b).encode())
    return b"".join(out), "multipart/form-data; boundary=" + b


def clean(base, keyfile, plate, out, seed=46, steps=8):
    prompt = open(os.path.join(HERE, "fixtures", "prompts", "plate-clean-inside.txt")).read().strip()
    w, h = Image.open(plate).size
    form = _multipart({"model": "image-edit-hq", "prompt": prompt, "n": "1", "size": "%dx%d" % (w, h), "steps": str(steps),
                       "seed": str(seed), "response_format": "b64_json"},
                      [("image[]", ("plate.png", open(plate, "rb").read(), "image/png"))])
    j = _call(base, keyfile, "POST", "/images/edits", form=form)
    open(out, "wb").write(base64.b64decode(j["data"][0]["b64_json"]))
    print("  clean plate", out, "answered by", j.get("model", "?"))


def _frames(take, prefix):
    return sorted(glob.glob(os.path.join(take, prefix + "[0-9]*.png")))


def _encode(pattern, out, fps=24):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-framerate", str(fps), "-i", pattern, "-c:v", "libx264", "-crf", "17",
                    "-pix_fmt", "yuv420p", "-movflags", "+faststart", out], check=True)


def _decode(clip, folder):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", clip, os.path.join(folder, "a_%04d.png")], check=True)
    return sorted(glob.glob(os.path.join(folder, "a_*.png")))


def _shift(im, dx, dy):
    if abs(dx) < 0.05 and abs(dy) < 0.05: return im
    return im.transform(im.size, Image.AFFINE, (1, 0, -dx, 0, 1, -dy), Image.BILINEAR)


def burn_label(im, text=LABEL):
    """The AI label, bottom right, as Thread's stills carry it (never left out)."""
    d = ImageDraw.Draw(im)
    w, h = im.size
    try: font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", max(14, h // 32))
    except OSError: font = ImageFont.load_default()
    tw, th = d.textbbox((0, 0), text, font=font)[2:]
    pad = h // 60
    x1, y1 = w - pad * 2, h - pad * 2
    d.rounded_rectangle([x1 - tw - pad * 2, y1 - th - pad * 2, x1, y1], radius=pad * 2, fill=(20, 20, 22))
    d.text((x1 - tw - pad, y1 - th - pad * 1.4), text, fill=(255, 255, 255), font=font)
    return im


def layer(plate, frame, mask, shadow, strength=0.85):
    """One frame: the plate everywhere, darkened by her shadow, with her (mask alpha, eased 1 px) from frame."""
    p = np.asarray(plate.convert("RGB"), np.float32)
    f = np.asarray(frame.convert("RGB").resize(plate.size, Image.LANCZOS), np.float32)
    a = mask.getchannel("A").resize(plate.size, Image.BILINEAR).filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.GaussianBlur(0.8))
    a = np.asarray(a, np.float32)[..., None] / 255.0
    if shadow is not None:
        s = np.asarray(shadow.getchannel("A").resize(plate.size, Image.BILINEAR), np.float32)[..., None] / 255.0
        p = p * (1.0 - strength * s) + np.array([18, 12, 8], np.float32) * strength * s * 0.25
    return Image.fromarray(np.clip(f * a + p * (1 - a), 0, 255).astype(np.uint8))


def follow_take(take):
    """A take with follow cameras (render_walk.py, a back-and-forth path): its cameras pan and zoom, so no still plate
    fits it; the room in the AI pass is then the take's own render (Poly Haven's photographs on Thread's geometry)."""
    return json.load(open(os.path.join(take, "camera.json"))).get("kind") == "follow"


def prepare(take, plate_path, work, person=None):
    os.makedirs(work, exist_ok=True)
    if follow_take(take):
        fs, ms, ss = _frames(take, "f_"), _frames(take, "mask_"), _frames(take, "shadow_")
        _encode(os.path.join(take, "f_%04d.png"), os.path.join(work, "layout.mp4"))
        Image.open(fs[0]).convert("RGB").save(os.path.join(work, "first.png"))
        cam = json.load(open(os.path.join(take, "camera.json")))
        req = {"model": "video-hq-25", "prompt": open(os.path.join(HERE, "fixtures", "prompts", "catwalk-inside.txt")).read().strip(),
               "seed": 7, "seconds": round(len(fs) / 24, 3), "fps": 24, "size": "%dx%d" % tuple(cam["size"]),
               "image_b64": "first.png", "control": {"type": "layout", "video_b64": "layout.mp4", "strength": 1.0},
               "label": {"text": LABEL, "position": "bottom-right",
                         "metadata": "AI generated by mux for Thread · an invented person, no real person"}}
        json.dump(req, open(os.path.join(work, "request.json"), "w"), indent=1)
        print("  follow cameras (%d cuts): the room is the take's own render; frames" % len(cam.get("cuts", [])), len(fs),
              "masks", len(ms), "shadows", len(ss))
        return
    room = Image.open(os.path.join(take, "room.png")).convert("RGB")
    plate = Image.open(plate_path).convert("RGB").resize(room.size, Image.LANCZOS)
    mask = PC.label_mask(room.size)
    if person:
        x0, y0, x1, y1 = person
        ImageDraw.Draw(mask).rectangle([x0, y0, x1, y1], fill=255)
    fit = PC.fit_affine(room, plate, mask)
    aligned = PC.warp(plate, fit["sx"], fit["sy"], fit["tx"], fit["ty"])
    aligned.save(os.path.join(work, "plate_aligned.png"))
    rc0, before = PC.check(room, plate, 3, mask); rc1, after = PC.check(room, aligned, 3, mask)
    sheet = Image.new("RGB", (room.width, room.height * 2)); sheet.paste(before, (0, 0)); sheet.paste(after, (0, room.height))
    ImageDraw.Draw(sheet).text((12, room.height + 26), "after the fit: scale %.3f x %.3f, shift %+d %+d px" % (fit["sx"], fit["sy"], fit["tx"], fit["ty"]), fill=(255, 255, 255))
    sheet.save(os.path.join(work, "edges.jpg"), quality=88)
    fs, ms, ss = _frames(take, "f_"), _frames(take, "mask_"), _frames(take, "shadow_")
    _encode(os.path.join(take, "f_%04d.png"), os.path.join(work, "layout.mp4"))
    first = layer(aligned, Image.open(fs[0]), Image.open(ms[0]), Image.open(ss[0]) if ss else None)
    first.save(os.path.join(work, "first.png"))
    cam = json.load(open(os.path.join(take, "camera.json")))
    req = {"model": "video-hq-25", "prompt": open(os.path.join(HERE, "fixtures", "prompts", "catwalk-inside.txt")).read().strip(),
           "seed": 7, "seconds": round(len(fs) / 24, 3), "fps": 24, "size": "%dx%d" % tuple(cam["size"]),
           "image_b64": "first.png", "control": {"type": "layout", "video_b64": "layout.mp4", "strength": 1.0},
           "label": {"text": LABEL, "position": "bottom-right",
                     "metadata": "AI generated by mux for Thread · an invented person, no real person"}}
    json.dump(req, open(os.path.join(work, "request.json"), "w"), indent=1)
    json.dump(fit, open(os.path.join(work, "fit.json"), "w"))
    print("  fit", json.dumps(fit), "frames", len(fs), "masks", len(ms), "shadows", len(ss))


def run(base, keyfile, work):
    req = json.load(open(os.path.join(work, "request.json")))
    req["image_b64"] = base64.b64encode(open(os.path.join(work, req["image_b64"]), "rb").read()).decode()
    req["control"]["video_b64"] = base64.b64encode(open(os.path.join(work, req["control"]["video_b64"]), "rb").read()).decode()
    j = _call(base, keyfile, "POST", "/videos/generations", req)
    print("  job", j.get("id"), j.get("status"), j.get("model"), flush=True)
    t0, last = time.time(), None
    while True:
        s = _call(base, keyfile, "GET", "/videos/" + j["id"])
        if s.get("status") != last:
            print("  %d s: %s" % (time.time() - t0, s.get("status")), flush=True); last = s.get("status")
        if s.get("status") in ("succeeded", "completed", "failed", "cancelled"): break
        time.sleep(10)
    if s.get("status") not in ("succeeded", "completed"):
        print("  ✗", json.dumps(s.get("error"))[:400]); sys.exit(1)
    if s.get("label_burned") is not True:
        print("  ✗ mux did not burn the AI label in: not kept"); sys.exit(1)
    open(os.path.join(work, "ai.mp4"), "wb").write(_call(base, keyfile, "GET", "/videos/%s/content" % j["id"], raw=True))
    print("  stats", json.dumps(s.get("stats")))


def comp(take, work, clip, out):
    if follow_take(take):        # our own room, frame by frame; only her pixels (inside our mask) from CLIP
        ms = _frames(take, "mask_")
        with tempfile.TemporaryDirectory() as tmp:
            fs = _frames(take, "f_") if clip == "render" else _decode(clip, tmp)
            own = _frames(take, "f_")
            n = min(len(fs), len(ms), len(own))
            for i in range(n):
                im = layer(Image.open(own[i]).convert("RGB"), Image.open(fs[i]), Image.open(ms[i]), None)
                burn_label(im).save(os.path.join(tmp, "c_%04d.png" % (i + 1)))
            _encode(os.path.join(tmp, "c_%04d.png"), out)
        print("  comp", n, "frames (follow cameras: the room is our render) ->", out)
        return
    plate = Image.open(os.path.join(work, "plate_aligned.png")).convert("RGB")
    cam = json.load(open(os.path.join(take, "camera.json")))
    ms, ss = _frames(take, "mask_"), _frames(take, "shadow_")
    with tempfile.TemporaryDirectory() as tmp:
        fs = _frames(take, "f_") if clip == "render" else _decode(clip, tmp)
        n = min(len(fs), len(ms))
        s0 = cam["frames"][0]["shift_px"]
        for i in range(n):
            sh = cam["frames"][i]["shift_px"] if i < len(cam["frames"]) else s0
            p = _shift(plate, sh[0] - s0[0], sh[1] - s0[1])
            im = layer(p, Image.open(fs[i]), Image.open(ms[i]), Image.open(ss[i]) if i < len(ss) else None)
            burn_label(im).save(os.path.join(tmp, "c_%04d.png" % (i + 1)))
        _encode(os.path.join(tmp, "c_%04d.png"), out)
    print("  comp", n, "frames ->", out)


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[0] == "clean": clean(a[1], a[2], a[3], a[4])
    elif a[0] == "prepare":
        person = [int(v) for v in a[a.index("--person") + 1].split(",")] if "--person" in a else None
        prepare(a[1], a[2], a[3], person)
    elif a[0] == "run": run(a[1], a[2], a[3])
    elif a[0] == "comp":
        clip = a[3] if len(a) > 4 else os.path.join(a[2], "ai.mp4")
        comp(a[1], a[2], clip, a[-1])
    else: print(__doc__)
