"""deploy/motion.sh --act's two steps, standard library only.

  python act_take.py make <fixture.json> <take.json> [k=v…]   the take: the fixture, shaped by the env ACT_BODY_SHAPE
                                                              (JSON {macros, targets}; never printed), k=v sets framing,
                                                              size, quality, seconds, motion (a walk id), rate
  python act_take.py run <mux base /v1> <key file> <dir>      POST it to /scenes/performances, poll, save dir/act.mp4
Prints counts and states only: never the body's shape or the key.
"""
import json, os, sys, time, urllib.error, urllib.request


def make(src, dst, kvs):
    b = json.load(open(src))
    shape = os.environ.get("ACT_BODY_SHAPE")
    if shape:
        b["take"]["body_shape"] = json.loads(shape)
    for kv in kvs:
        k, v = kv.split("=", 1)
        if k == "seconds":
            b["take"]["seconds"] = float(v)
        elif k in ("framing", "size", "quality"):
            b[k] = v
        elif k == "motion":
            b["take"]["body"]["motion"] = v
        elif k == "rate":
            b["take"]["body"]["rate"] = float(v)
        else:
            raise SystemExit(f"unknown setting {k}: framing, size, quality, seconds, motion or rate")
    json.dump(b, open(dst, "w"))
    t = b["take"]
    print("  take:", t["seconds"], "s at", t["fps"], "fps;", len(t.get("tracks", {})), "face and head tracks; body",
          json.dumps(t["body"]) + ";", "shaped" if "body_shape" in t else "the default body", ";",
          b.get("framing"), b.get("size"), b.get("quality"))


def run(base, keyfile, out):
    key = open(keyfile).read().strip()

    def call(method, path, body=None, raw=False):
        r = urllib.request.Request(base + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                   headers={"Authorization": "Bearer " + key, "content-type": "application/json"})
        try:
            with urllib.request.urlopen(r, timeout=300) as f:
                d = f.read()
                return d if raw else json.loads(d)
        except urllib.error.HTTPError as e:
            print("  ✗ HTTP", e.code, e.read()[:400].decode(errors="replace"))
            sys.exit(1)

    j = call("POST", "/scenes/performances", json.load(open(os.path.join(out, "take.json"))))
    print("  job", j["status"], flush=True)
    last, t0 = None, time.time()
    while True:
        s = call("GET", "/scenes/performances/" + j["id"])
        step = int(s.get("progress", 0) * 10)
        if (s["status"], step) != last:
            print(f"  {int(time.time() - t0)} s: {s['status']} {s.get('progress', 0):.2f}", flush=True)
            last = (s["status"], step)
        if s["status"] in ("succeeded", "failed", "cancelled"):
            break
        time.sleep(3)
    if s["status"] != "succeeded":
        print("  ✗", json.dumps(s.get("error")))
        sys.exit(1)
    print("  stats", json.dumps(s.get("stats")))
    open(os.path.join(out, "act.mp4"), "wb").write(call("GET", "/scenes/performances/" + j["id"] + "/video", raw=True))


if __name__ == "__main__":
    if sys.argv[1] == "make":
        make(sys.argv[2], sys.argv[3], sys.argv[4:])
    else:
        run(*sys.argv[2:5])
