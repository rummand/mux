"""The job server both Thread Lab servers share (docs/lab.md): an async job API over the standard library, one piece of
GPU work at a time on one device thread, a queue of MAX_QUEUE, results kept KEEP_S, the model loaded on first use and let
go after IDLE_MIN idle minutes, and mux's memory-governor fields (server/mux_governed.py).

A server built on it gives a `Spec`: its model id, path prefix (`/v1/lab/<kind>`), how to validate a request, how to run
a job on the device, how to load and let go of its model, and the files a finished job serves. Nothing about a request's
content is logged: only job ids, stages and error types.
"""
import concurrent.futures, contextlib, fcntl, json, os, queue, secrets, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import mux_governed  # noqa: E402


class BadInput(ValueError):
    """400 invalid_request, or another status and type when given (403 consent_required, 422 age_check, …)."""

    def __init__(self, message, status=400, kind="invalid_request"):
        super().__init__(message)
        self.status, self.kind = status, kind


class Cancelled(Exception):
    pass


class Job:
    def __init__(self, prefix, obj, req):
        self.id = f"{prefix}_{secrets.token_hex(12)}"
        self.object = obj
        self.req = req
        self.status = "queued"
        self.progress = 0.0
        self.stage = None
        self.error = None
        self.result = None      # JSON-able, shown in GET once succeeded
        self.files = {}         # name → (content type, bytes)
        self.extra = {}         # more top-level fields for GET (label_burned, stats)
        self.created = time.time()
        self.ended = None
        self.cancel = threading.Event()

    def step(self, stage=None, progress=None):
        """Called by the job's code between pieces of work: raises Cancelled when it was cancelled."""
        if self.cancel.is_set():
            raise Cancelled()
        if stage is not None:
            self.stage = stage
        if progress is not None:
            self.progress = max(self.progress, min(1.0, float(progress)))

    def view(self, model):
        out = {"id": self.id, "object": self.object, "status": self.status, "progress": round(self.progress, 3), "model": model}
        if self.stage and self.status in ("queued", "running"):
            out["stage"] = self.stage
        if self.error:
            out["error"] = self.error
        out.update(self.extra)
        if self.status == "succeeded" and self.result is not None:
            out["result"] = self.result
        return out

    def end(self, status, error=None):
        self.status, self.error, self.ended = status, error, time.time()
        self.req = None   # the photos / the portrait go as soon as the job ends


def lock_holder(path):
    """Who holds the Mac-wide video lock, from `<lock>.holder` (video_server.lock_holder), or None."""
    try:
        with open(path + ".holder") as f:
            h = json.load(f)
        os.kill(int(h["pid"]), 0)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    mins = max(0, (time.time() - float(h.get("since") or time.time())) / 60)
    return f"{h.get('server') or 'another video server'}'s job {h.get('job') or '?'} (pid {h['pid']}) for {mins:.0f} min"


class Spec:
    """What a lab server is. Subclass and fill in."""
    model = "lab"
    kind = "lab"              # the path: /v1/lab/<kind>
    prefix = "lab"            # the job id's prefix
    obj = "lab.job"
    port = 0
    max_body = 64 * 1024 * 1024
    max_queue = int(os.environ.get("MUX_LAB_QUEUE", "4"))
    keep_s = float(os.environ.get("MUX_LAB_KEEP_S", "3600"))
    idle_min = float(os.environ.get("MUX_LAB_IDLE_MIN", "10"))
    gpu_lock_path = None      # a Mac-wide file lock held while a job runs (the video servers' lock), or None
    need_gb = None            # what a job needs free while nothing is loaded, said to mux's governor

    def validate(self, body):           # → req (dict); raise BadInput
        raise NotImplementedError

    def run(self, job):                 # on the device thread; set job.result / job.files / job.extra
        raise NotImplementedError

    def loaded(self):
        return False

    def let_go(self):
        pass

    def files(self, job, name, query):  # → (content type, bytes) for GET /v1/lab/<kind>/{id}/<name>, or None
        f = job.files.get(name)
        return f

    def info(self):                     # more fields for GET /health's model entry
        return {}


class Server:
    def __init__(self, spec):
        self.spec = spec
        self.jobs = {}
        self.jobs_lock = threading.Lock()
        self.queue = queue.Queue()
        self.gpu = threading.Lock()
        self.device = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="device")
        self.last_used = None

    # ── jobs ──
    def on_device(self, fn, *a):
        return self.device.submit(fn, *a).result()

    def active(self):
        return sum(1 for j in list(self.jobs.values()) if j.status in ("queued", "running"))

    def submit(self, req):
        with self.jobs_lock:
            if self.active() >= self.spec.max_queue:
                return None
            job = Job(self.spec.prefix, self.spec.obj, req)
            self.jobs[job.id] = job
        self.queue.put(job)
        return job

    def get(self, job_id):
        self.reap()
        return self.jobs.get(job_id)

    def cancel(self, job):
        if job.status in ("queued", "running"):
            job.cancel.set()
            if job.status == "queued":
                job.end("cancelled")

    def reap(self):
        cut = time.time() - self.spec.keep_s
        with self.jobs_lock:
            for k in [k for k, j in self.jobs.items() if j.ended and j.ended < cut]:
                del self.jobs[k]

    @contextlib.contextmanager
    def file_lock(self, job):
        """The Mac-wide video lock, as video_server.gpu_lock: the holder is written to `<lock>.holder` so a job waiting
        elsewhere can name it, and a job waits for it at most MUX_VIDEO_LOCK_WAIT_S (then fails with type gpu_busy)."""
        path = self.spec.gpu_lock_path
        if not path:
            yield True
            return
        wait_s = float(os.environ.get("MUX_VIDEO_LOCK_WAIT_S", "1200"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        t0 = time.time()
        try:
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if job.cancel.is_set() or job.status != "queued":
                        yield False
                        return
                    who = lock_holder(path) or "another video server's job"
                    job.stage = f"waiting for the GPU, held by {who}"
                    if wait_s and time.time() - t0 >= wait_s:
                        job.end("failed", {"type": "gpu_busy", "message": f"waited {wait_s / 60:.0f} min for the Mac's video GPU and gave up: "
                                           f"it is held by {who}; try again when that job has ended"})
                        yield False
                        return
                    time.sleep(0.5)
            try:
                tmp = f"{path}.holder.{os.getpid()}"
                with open(tmp, "w") as f:
                    json.dump({"pid": os.getpid(), "server": self.spec.model, "job": job.id, "since": time.time()}, f)
                os.replace(tmp, path + ".holder")
            except OSError:
                pass
            try:
                yield True
            finally:
                try:
                    with open(path + ".holder") as f:
                        if json.load(f).get("pid") == os.getpid():
                            os.remove(path + ".holder")
                except (OSError, ValueError):
                    pass
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

    def run(self, job):
        with self.gpu, self.file_lock(job) as mine:
            if not mine or job.status != "queued":
                return
            job.status, job.stage = "running", None
            t0 = time.time()
            try:
                self.on_device(self.spec.run, job)
                if job.cancel.is_set():
                    raise Cancelled()
                job.progress = 1.0
                job.end("succeeded")
            except Cancelled:
                job.end("cancelled")
            except BadInput as e:       # a check that needed the model (a face, an age) refused the request
                job.end("failed", {"type": e.kind, "message": str(e)})
            except Exception as e:  # noqa: BLE001 — the caller gets the reason; never the content
                msg = str(e)[:400] or type(e).__name__
                kind = "out_of_memory" if isinstance(e, MemoryError) or "out of memory" in msg.lower() else "server_error"
                print(f"job {job.id} failed after {time.time() - t0:.0f} s: {type(e).__name__}: {msg[:200]}", file=sys.stderr, flush=True)
                job.end("failed", {"type": kind, "message": msg})
            finally:
                self.last_used = time.time()
                print(f"job {job.id} {job.status} in {time.time() - t0:.1f} s", file=sys.stderr, flush=True)

    def worker(self):
        while True:
            job = self.queue.get()
            try:
                if job.status == "queued":
                    self.run(job)
            finally:
                self.queue.task_done()

    def idle_watch(self):
        while True:
            time.sleep(30)
            self.reap()
            if self.spec.loaded() and not self.active() and self.last_used and time.time() - self.last_used > self.spec.idle_min * 60:
                if self.gpu.acquire(blocking=False):
                    try:
                        if not self.active():
                            self.on_device(self.spec.let_go)
                            print(f"{self.spec.model}: let go after {self.spec.idle_min:g} idle minutes", file=sys.stderr, flush=True)
                    finally:
                        self.gpu.release()

    # ── HTTP ──
    def handler(self):
        srv, spec = self, self.spec
        base = f"/v1/lab/{spec.kind}"

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _send(self, status, obj, ctype="application/json"):
                body = obj if isinstance(obj, (bytes, bytearray)) else json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("content-type", ctype)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _error(self, status, message, kind=None):
                self._send(status, {"error": {"message": message, "type": kind or ("invalid_request" if status < 500 else "server_error")}})

            def _split(self):
                path, _, q = self.path.partition("?")
                query = dict(p.split("=", 1) if "=" in p else (p, "") for p in q.split("&") if p)
                return path.rstrip("/"), query

            def do_GET(self):
                path, query = self._split()
                if path in ("", "/health", "/v1/models"):
                    entry = {"id": spec.model, "object": "model", "loaded": spec.loaded(), "busy": srv.gpu.locked(),
                             "queued": sum(1 for j in list(srv.jobs.values()) if j.status == "queued"),
                             **({"need_gb": spec.need_gb} if spec.need_gb and not spec.loaded() else {}),
                             **mux_governed.health(srv.last_used, srv.active()), **spec.info()}
                    return self._send(200, {"object": "list", "data": [entry]})
                if path.startswith(base + "/"):
                    rest = path[len(base) + 1:].split("/")
                    job = srv.get(rest[0])
                    if not job:
                        return self._error(404, f"no such {spec.kind} job (or it expired: results are kept {spec.keep_s / 60:g} minutes)", "not_found")
                    if len(rest) == 1:
                        return self._send(200, job.view(spec.model))
                    if len(rest) == 2:
                        if job.status != "succeeded":
                            return self._error(409, f"the job is {job.status}, not done", "not_ready")
                        try:
                            f = spec.files(job, rest[1], query)
                        except BadInput as e:
                            return self._error(e.status, str(e), e.kind)
                        if f is None:
                            return self._error(404, f"this job has no {rest[1]}", "not_found")
                        return self._send(200, f[1], f[0])
                self._error(404, "not found", "not_found")

            def do_POST(self):
                path, _ = self._split()
                try:
                    length = int(self.headers.get("content-length") or 0)
                except ValueError:
                    return self._error(400, "bad content-length")
                if length > spec.max_body:
                    self.close_connection = True
                    return self._error(413, f"the body is over {spec.max_body // 1024 // 1024} MB", "request_too_large")
                raw = self.rfile.read(length) if length else b""
                if path == "/admin/unload":
                    return self._send(*mux_governed.unload(srv.gpu, spec.loaded, lambda: srv.on_device(spec.let_go), jobs=srv.active, name=spec.model))
                if path == base:
                    try:
                        b = json.loads(raw or b"{}")
                    except ValueError:
                        return self._error(400, "the body is not JSON")
                    if not isinstance(b, dict):
                        return self._error(400, "the body must be a JSON object")
                    try:
                        req = spec.validate(b)
                    except BadInput as e:
                        return self._error(e.status, str(e), e.kind)
                    except Exception as e:  # noqa: BLE001
                        return self._error(400, f"the input could not be read: {str(e)[:200]}")
                    job = srv.submit(req)
                    if job is None:
                        return self._error(429, f"{spec.max_queue} {spec.kind} jobs are already waiting or running; try again later", "queue_full")
                    return self._send(202, {"id": job.id, "object": job.object, "status": job.status, "model": spec.model})
                if path.startswith(base + "/") and path.endswith("/cancel"):
                    job = srv.get(path[len(base) + 1:].split("/")[0])
                    if not job:
                        return self._error(404, f"no such {spec.kind} job (or it expired)", "not_found")
                    srv.cancel(job)
                    return self._send(200, {"id": job.id, "status": job.status})
                self._error(404, "not found", "not_found")

            def log_message(self, *_):
                pass

        return H

    def serve(self, port=None):
        threading.Thread(target=self.worker, daemon=True).start()
        threading.Thread(target=self.idle_watch, daemon=True).start()
        httpd = ThreadingHTTPServer(("127.0.0.1", self.spec.port if port is None else port), self.handler())
        print(f"{self.spec.model} on 127.0.0.1:{httpd.server_address[1]}", file=sys.stderr, flush=True)
        return httpd


def b64_bytes(value, what, max_bytes):
    import base64, binascii
    if not isinstance(value, str) or not value:
        raise BadInput(f"{what} must be base64 text")
    if value.startswith("data:"):
        value = value.split(",", 1)[-1]
    if len(value) * 3 // 4 > max_bytes:
        raise BadInput(f"{what} is over {max_bytes // 1024 // 1024} MB")
    try:
        return base64.b64decode(value, validate=False)
    except (binascii.Error, ValueError):
        raise BadInput(f"{what} is not valid base64")
