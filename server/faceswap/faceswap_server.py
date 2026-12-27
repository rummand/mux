#!/usr/bin/env python3
# mux-lane: faceswap
"""Face swap on stills for mux (route `face-swap`, docs/faceswap.md).

POST /v1/faces/swap  {source, target: base64 image; swap_model?: hyperswap_1a|hyperswap_1b|hyperswap_1c|inswapper;
                      restore?: 0..1; face_index?: int (0 = largest face, -1 = every face)}
                  →  {image: base64 PNG, faces_found, swapped, model, restore, timing}
GET  /health, GET /v1/models (loaded, need_gb: how mux's presence rules see it).

Faces are found and the source's identity read with InsightFace buffalo_l (SCRFD 10G and ArcFace w600k_r50). HyperSwap
(FaceFusion, 256 px) takes the source's normed ArcFace embedding and the target face aligned to the arcface_128
template, and gives a face and its own mask; inswapper_128 (InsightFace) is the fallback. GFPGAN 1.4 can be blended over
the swapped face at `restore`. The models load on the first request and are let go after --idle-min idle minutes.
Images are never written to disk or logged: the log holds one line per request with sizes, counts and times.
"""
import argparse, base64, json, logging, os, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import cv2
import numpy as np

log = logging.getLogger("faceswap")
MODELS = ("hyperswap_1a", "hyperswap_1b", "hyperswap_1c", "inswapper")
DEFAULT = "hyperswap_1a"
MAX_BYTES = 12 * 1024 * 1024
MAX_SIDE = 4096
ARCFACE_128 = np.array([[0.36167656, 0.40387734], [0.63696719, 0.40235469], [0.50019687, 0.56044219],
                        [0.38710391, 0.72160547], [0.61507734, 0.72034453]], np.float32)
FFHQ_512 = np.array([[0.37691676, 0.46864664], [0.62285697, 0.46912813], [0.50123859, 0.61331904],
                     [0.39308822, 0.72541100], [0.61150205, 0.72490465]], np.float32)


class Bad(Exception):
    def __init__(self, status, type_, message):
        super().__init__(message); self.status, self.type, self.message = status, type_, message


def providers():
    import onnxruntime as ort
    have = ort.get_available_providers()
    return [p for p in ("CoreMLExecutionProvider", "CPUExecutionProvider") if p in have] or ["CPUExecutionProvider"]


def session(path):
    import onnxruntime as ort
    try:
        return ort.InferenceSession(path, providers=providers())
    except Exception as e:  # CoreML can refuse a graph: the CPU always takes it
        log.warning("CoreML refused %s (%s): CPU", os.path.basename(path), type(e).__name__)
        return ort.InferenceSession(path, providers=["CPUExecutionProvider"])


def box_mask(size, pad=0.1, blur=0.05):
    m = np.zeros((size, size), np.float32); p = int(size * pad)
    m[p:size - p, p:size - p] = 1
    return cv2.GaussianBlur(m, (0, 0), size * blur)


def paste(frame, crop, mask, M):
    H, W = frame.shape[:2]; Mi = cv2.invertAffineTransform(M)
    c = cv2.warpAffine(crop.astype(np.float32), Mi, (W, H), borderMode=cv2.BORDER_REPLICATE)
    m = cv2.warpAffine(mask.astype(np.float32), Mi, (W, H))[:, :, None]
    return frame * (1 - m) + c * m


class Swapper:
    def __init__(self, root, idle_min):
        self.root, self.idle = root, idle_min * 60
        self.lock = threading.Lock(); self.last = time.time()
        self.app = None; self.sessions = {}

    @property
    def loaded(self):
        return self.app is not None

    def _app(self):
        if self.app is None:
            from insightface.app import FaceAnalysis
            a = FaceAnalysis(name="buffalo_l", root=self.root, allowed_modules=["detection", "recognition"], providers=providers())
            a.prepare(ctx_id=0, det_size=(640, 640))
            self.app = a
        return self.app

    def _model(self, name):
        if name not in self.sessions:
            if name == "inswapper":
                import insightface
                self.sessions[name] = insightface.model_zoo.get_model(os.path.join(self.root, "inswapper_128.onnx"), providers=providers())
            elif name == "gfpgan":
                self.sessions[name] = session(os.path.join(self.root, "gfpgan_1.4.onnx"))
            else:
                self.sessions[name] = session(os.path.join(self.root, f"{name}_256.onnx"))
        return self.sessions[name]

    def unload_if_idle(self):
        with self.lock:
            if self.loaded and time.time() - self.last > self.idle:
                self.app = None; self.sessions = {}
                log.info("idle %d min: models let go", self.idle // 60)

    def _hyperswap(self, name, frame, tf, emb):
        M = cv2.estimateAffinePartial2D(tf.kps.astype(np.float32), ARCFACE_128 * 256, method=cv2.LMEDS)[0]
        crop = cv2.warpAffine(frame, M, (256, 256), borderMode=cv2.BORDER_REPLICATE, flags=cv2.INTER_AREA)
        x = ((crop[:, :, ::-1] / 255.0 - 0.5) / 0.5).transpose(2, 0, 1)[None].astype(np.float32)
        out, mask = self._model(name).run(None, {"source": emb, "target": x})
        face = (out[0].transpose(1, 2, 0) * 0.5 + 0.5).clip(0, 1)[:, :, ::-1] * 255
        m = cv2.GaussianBlur(np.minimum(mask[0, 0].clip(0, 1), box_mask(256)), (0, 0), 2)
        return paste(frame, face, m, M)

    def _restore(self, frame, tf, amount):
        M = cv2.estimateAffinePartial2D(tf.kps.astype(np.float32), FFHQ_512 * 512, method=cv2.LMEDS)[0]
        crop = cv2.warpAffine(frame.clip(0, 255).astype(np.uint8), M, (512, 512), borderMode=cv2.BORDER_REPLICATE, flags=cv2.INTER_AREA)
        x = ((crop[:, :, ::-1] / 255.0 - 0.5) / 0.5).transpose(2, 0, 1)[None].astype(np.float32)
        y = self._model("gfpgan").run(None, {"input": x})[0][0]
        y = ((y.clip(-1, 1) + 1) / 2).transpose(1, 2, 0)[:, :, ::-1] * 255
        return paste(frame, y, box_mask(512, 0.1, 0.06) * amount, M)

    def swap(self, src, tgt, model, restore, face_index):
        t0 = time.perf_counter()
        with self.lock:
            self.last = time.time()
            app = self._app()
            sfaces = app.get(src)
            if not sfaces: raise Bad(422, "no_face", "no face in source")
            sf = max(sfaces, key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]))
            tfaces = sorted(app.get(tgt), key=lambda f: -(f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]))
            if not tfaces: raise Bad(422, "no_face", "no face in target")
            if face_index == -1: chosen = tfaces
            elif 0 <= face_index < len(tfaces): chosen = [tfaces[face_index]]
            else: raise Bad(400, "invalid_request", f"face_index {face_index}: the target has {len(tfaces)} face(s)")
            t1 = time.perf_counter()
            frame = tgt.astype(np.float32)
            if model == "inswapper":
                sw = self._model("inswapper")
                for tf in chosen:
                    frame = sw.get(frame.clip(0, 255).astype(np.uint8), tf, sf, paste_back=True).astype(np.float32)
            else:
                emb = (sf.embedding / np.linalg.norm(sf.embedding)).reshape(1, -1).astype(np.float32)
                for tf in chosen:
                    frame = self._hyperswap(model, frame, tf, emb)
            t2 = time.perf_counter()
            if restore > 0:
                for tf in chosen:
                    frame = self._restore(frame, tf, restore)
            t3 = time.perf_counter()
            self.last = time.time()
        out = frame.clip(0, 255).astype(np.uint8)
        timing = {"total_ms": round((t3 - t0) * 1000), "detect_ms": round((t1 - t0) * 1000),
                  "swap_ms": round((t2 - t1) * 1000), "restore_ms": round((t3 - t2) * 1000)}
        return out, len(tfaces), len(chosen), timing


def decode(b64, what):
    if not isinstance(b64, str) or not b64: raise Bad(400, "invalid_request", f"{what} is required (base64 image)")
    if b64.startswith("data:"): b64 = b64.split(",", 1)[-1]
    if len(b64) > MAX_BYTES * 4 // 3 + 8: raise Bad(413, "too_large", f"{what} is over {MAX_BYTES // 2**20} MB")
    try:
        raw = base64.b64decode(b64, validate=False)
    except Exception:
        raise Bad(400, "invalid_request", f"{what} is not base64")
    im = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    if im is None: raise Bad(400, "invalid_request", f"{what} is not an image (PNG, JPEG or WebP)")
    if max(im.shape[:2]) > MAX_SIDE: raise Bad(413, "too_large", f"{what} is over {MAX_SIDE} px on its longest side")
    return im


def parse(body):
    try:
        j = json.loads(body or b"{}")
    except Exception:
        raise Bad(400, "invalid_request", "the body is not JSON")
    model = j.get("swap_model") or j.get("model") or DEFAULT
    if model not in MODELS: raise Bad(400, "invalid_request", f"model must be one of {', '.join(MODELS)}")
    restore = j.get("restore", 0) or 0
    if not isinstance(restore, (int, float)) or not 0 <= restore <= 1: raise Bad(400, "invalid_request", "restore is 0..1")
    fi = j.get("face_index", 0)
    fi = 0 if fi is None else fi
    if not isinstance(fi, int): raise Bad(400, "invalid_request", "face_index is a whole number")
    return decode(j.get("source"), "source"), decode(j.get("target"), "target"), model, float(restore), fi


def handler(sw):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):  # no request lines: they carry nothing useful and we keep the log to one line each
            pass

        def send(self, status, obj):
            b = json.dumps(obj).encode()
            self.send_response(status); self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(b))); self.end_headers(); self.wfile.write(b)

        def do_GET(self):
            if self.path == "/health": return self.send(200, {"ok": True})
            if self.path in ("/v1/models", "/models"):
                return self.send(200, {"data": [{"id": "faceswap", "loaded": sw.loaded, "need_gb": 3, "models": list(MODELS)}]})
            self.send(404, {"error": {"type": "not_found", "message": self.path}})

        def do_POST(self):
            if self.path.split("?")[0] not in ("/v1/faces/swap", "/faces/swap"):
                return self.send(404, {"error": {"type": "not_found", "message": self.path}})
            n = int(self.headers.get("content-length") or 0)
            if n > 40 * 2**20: return self.send(413, {"error": {"type": "too_large", "message": "body over 40 MB"}})
            try:
                src, tgt, model, restore, fi = parse(self.rfile.read(n))
                out, found, swapped, timing = sw.swap(src, tgt, model, restore, fi)
                ok, png = cv2.imencode(".png", out)
                log.info("swap %s restore %.2f target %dx%d faces %d swapped %d %d ms", model, restore, tgt.shape[1], tgt.shape[0], found, swapped, timing["total_ms"])
                self.send(200, {"image": base64.b64encode(png.tobytes()).decode(), "faces_found": found, "swapped": swapped,
                                "model": model, "restore": restore, "timing": timing})
            except Bad as e:
                log.info("refused %d %s", e.status, e.type)
                self.send(e.status, {"error": {"type": e.type, "message": e.message}})
            except Exception as e:
                log.exception("swap failed: %s", type(e).__name__)
                self.send(500, {"error": {"type": "swap_failed", "message": type(e).__name__}})
    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8343)
    ap.add_argument("--models", required=True, help="folder with the .onnx files and models/buffalo_l")
    ap.add_argument("--idle-min", type=int, default=15)
    ap.add_argument("--selftest", nargs=3, metavar=("SOURCE", "TARGET", "OUT"), help="one swap from files, no server")
    ap.add_argument("--model", default=DEFAULT); ap.add_argument("--restore", type=float, default=0)
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    sw = Swapper(a.models, a.idle_min)
    if a.selftest:
        s, t, o = a.selftest
        out, found, n, timing = sw.swap(cv2.imread(s), cv2.imread(t), a.model, a.restore, 0)
        cv2.imwrite(o, out); print(json.dumps({"faces_found": found, "swapped": n, "model": a.model, "timing": timing})); return
    def reaper():
        while True:
            time.sleep(30); sw.unload_if_idle()
    threading.Thread(target=reaper, daemon=True).start()
    log.info("face swap on 127.0.0.1:%d (models %s, idle %d min)", a.port, a.models, a.idle_min)
    ThreadingHTTPServer(("127.0.0.1", a.port), handler(sw)).serve_forever()


if __name__ == "__main__":
    main()
