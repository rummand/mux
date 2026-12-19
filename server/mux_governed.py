"""What every mux model server says and does for mux's memory governor (server/src/runtime/governor.ts, docs/memory.md).

One shape on every Python server that holds weights, so the gateway can treat them alike:

- GET /health (and /v1/models): each model entry carries `loaded`, `busy`, `need_gb` (while not loaded), and from this
  module `last_used` (epoch seconds of the last piece of work, null if none since the start), `jobs` (accepted and not
  ended) and `can_unload: true`.
- POST /admin/unload: let the weights go now, in-process (the server stays up and keeps answering /health). Never while
  anything is working: a held GPU lock, a sync request on it, or a job queued or running is a 409 with the reason, and
  nothing is let go. 200 {unloaded: true} when it let go, {unloaded: false, loaded: false} when nothing was loaded.

The server's own idle let-go (its *_IDLE_MIN) stays as a backstop; the gateway decides earlier when told to.
Standard library only: every server runs in its own venv.
"""
import sys
import time


def health(last_used, jobs=0):
    """The fields every model entry in GET /health adds for the governor."""
    return {"last_used": round(last_used, 1) if last_used else None, "jobs": int(jobs), "can_unload": True}


def unload(lock, loaded, let_go, jobs=lambda: 0, run=None, name="the model"):
    """POST /admin/unload → (status, body). `lock` is the server's GPU lock (it guards loading and letting go), `loaded()`
    says whether weights are in memory, `let_go()` frees them, `jobs()` counts jobs accepted and not ended, and `run`
    runs let_go where the server's device calls must run (MLX's or PyTorch's own thread)."""
    def refuse(why):
        return 409, {"unloaded": False, "busy": True, "loaded": bool(loaded()), "reason": why}

    if jobs():
        return refuse(f"{name} has {jobs()} job(s) queued or running; it is never unloaded mid-job")
    if not lock.acquire(blocking=False):
        return refuse(f"{name} is working now; it is never unloaded mid-request")
    try:
        if jobs():  # a job slipped in between the two checks
            return refuse(f"{name} has a job queued or running; it is never unloaded mid-job")
        if not loaded():
            return 200, {"unloaded": False, "loaded": False, "reason": "nothing was loaded"}
        t = time.time()
        (run or (lambda f: f()))(let_go)
        print(f"mux's memory governor: let go of {name} ({time.time() - t:.1f} s)", file=sys.stderr, flush=True)
        return 200, {"unloaded": True, "loaded": False}
    finally:
        lock.release()
