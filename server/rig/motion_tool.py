"""The motion library from the shell (deploy/motion.sh runs it on the Mac; standard library only).

  python3 motion_tool.py index  <cmu-mocap-index-text.txt> <out.json>          the CMU index as JSON entries
  python3 motion_tool.py search <index.json> <words…>                          best matches, one a line
  python3 motion_tool.py clip   <in.bvh> <out.json> [--id ID] [--fps 24] [--seconds 5] [--walk] [--start S --end S]
                                [--rate R]  (R > 1 plays the capture faster)
        a mux.motion/1 clip from a BVH; --walk keeps the straightest walking stretch, turned to walk toward -y
  python3 motion_tool.py styled <library dir> <ID> <out.json> [--fps 24] [--seconds 5] [--walk] [--rate R]
        a styled walk (motion_lib.STYLED: Bandai Namco, 100STYLE) from the library's copy of its BVH
  python3 motion_tool.py styled-files <source>                                 the files a source's walks need
  python3 motion_tool.py learn  <landmarks.json> <out.json> [--id ID] [--fps 24] [--source S]
        a clip from video_pose.py's landmarks; a clip that travels is turned to walk toward -y
  python3 motion_tool.py info   <clip.json>                                    frames, speed, steps, contacts
"""
import json, math, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import motion_lib as M  # noqa: E402


def opt(args, name, default=None, cast=str):
    if name in args:
        i = args.index(name)
        v = args[i + 1]
        del args[i:i + 2]
        return cast(v)
    return default


def flag(args, name):
    if name in args:
        args.remove(name)
        return True
    return False


def info(c):
    n, fps = c["frames"], c["fps"]
    hp = c["hips"]
    dist = math.hypot(hp[-1][0] - hp[0][0], hp[-1][1] - hp[0][1])
    steps = sum(len(M._runs([int(x) for x in c["contacts"].get(f"heel_{s}", "")])) for s in "lr")
    secs = n / fps
    return {"id": c.get("id"), "frames": n, "fps": fps, "seconds": round(secs, 2), "metres": round(dist, 2),
            "speed_m_s": round(dist / secs, 2), "steps_per_min": round(steps / secs * 60), "leg_m": c["leg_m"],
            "contacts": {k: v.count("1") for k, v in c.get("contacts", {}).items()}}


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    cmd, args = argv[0], argv[1:]
    if cmd == "index":
        entries = M.parse_cmu_index(open(args[0], encoding="utf-8", errors="replace").read())
        json.dump({"source": "cmu", "credit": M.CMU_CREDIT, "entries": entries}, open(args[1], "w"))
        print(f"{len(entries)} entries, {len({e['subject'] for e in entries})} subjects")
    elif cmd == "search":
        idx = json.load(open(args[0]))
        for e in M.search(idx["entries"], " ".join(args[1:]), limit=12):
            print(f"{e['id']}\t{e['score']}\t{e['description']}\t({e['about']})")
    elif cmd == "clip":
        cid = opt(args, "--id")
        fps = opt(args, "--fps", 24, int)
        seconds = opt(args, "--seconds", 5.0, float)
        start, end = opt(args, "--start", None, float), opt(args, "--end", None, float)
        walk = flag(args, "--walk")
        rate = opt(args, "--rate", 1.0, float)
        b = M.parse_bvh(open(args[0]).read())
        meta = {"id": cid or os.path.splitext(os.path.basename(args[0]))[0], "source": {"kind": "cmu", "credit": M.CMU_CREDIT}}
        c = M.clip_from_bvh(b, fps=fps, start_s=start, end_s=end, meta=meta, rate=rate)
        if rate != 1.0:
            c["source"]["rate"] = rate
        if walk:
            c, (a, e) = M.facing_walk(c, seconds)
            c["source"]["window_s"] = [round(((start or 0) + a * rate / fps), 2), round(((start or 0) + e * rate / fps), 2)]
        elif seconds and c["frames"] > seconds * fps:
            c = M.cut(c, 0, int(seconds * fps))
        json.dump(M.pack(c), open(args[1], "w"), separators=(",", ":"))
        print(json.dumps(info(c)))
    elif cmd == "styled":
        root, sid, out = args[0], args[1], args[2]
        fps = opt(args, "--fps", 24, int)
        seconds = opt(args, "--seconds", 5.0, float)
        rate = opt(args, "--rate", 1.0, float)
        walk = flag(args, "--walk")
        e = M.STYLED_BY_ID[sid]
        base = os.path.join(root, M.SOURCES[e["source"]]["root"])
        c = M.styled_clip(e, os.path.join(base, e["file"]), fps=fps, rate=rate,
                          rest_path=os.path.join(base, e["rest_from"]) if e.get("rest_from") else None)
        c["source"]["rate"] = rate
        if walk:
            c, (a, z) = M.facing_walk(c, seconds)
            c["source"]["window_s"] = [round(a * rate / fps, 2), round(z * rate / fps, 2)]
        elif seconds and c["frames"] > seconds * fps:
            c = M.cut(c, 0, int(seconds * fps))
        json.dump(M.pack(c), open(out, "w"), separators=(",", ":"))
        print(json.dumps(info(c)))
    elif cmd == "styled-files":
        print("\n".join(sorted({e["file"] for e in M.STYLED + M.TURNS if e["source"] == args[0]})))
    elif cmd == "learn":
        cid = opt(args, "--id")
        fps = opt(args, "--fps", 24, int)
        src = opt(args, "--source", "video")
        lm = json.load(open(args[0]))
        meta = {"id": cid or "learned", "source": {"kind": src, "method": "landmarks", "found": lm.get("found"), "of": len(lm["frames"])}}
        c = M.clip_from_landmarks(lm["frames"], lm["fps"], fps=fps, meta=meta)
        hp = c["hips"]
        if math.hypot(hp[-1][0] - hp[0][0], hp[-1][1] - hp[0][1]) > 0.5:
            c = M.turn(c, -M.heading(c))
        json.dump(M.pack(c), open(args[1], "w"), separators=(",", ":"))
        print(json.dumps(info(c)))
    elif cmd == "info":
        print(json.dumps(info(json.load(open(args[0])))))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
