# Probe what MPFB (MakeHuman for Blender) offers headless: operators, expressions, rigs, tongue. Prints MUX lines.
import bpy, os, sys, glob, addon_utils
def say(*a): print("MUX", *a, flush=True)
mods = [m.__name__ for m in addon_utils.modules() if "mpfb" in m.__name__.lower()]
say("mpfb modules:", mods)
for m in mods:
    try: addon_utils.enable(m, default_set=True); say("enabled", m)
    except Exception as e: say("enable failed", m, repr(e))
ops = sorted(o for o in dir(bpy.ops.mpfb)) if hasattr(bpy.ops, "mpfb") else []
say("ops", len(ops), " ".join(ops)[:3000])
for m in mods:
    mod = sys.modules.get(m)
    root = os.path.dirname(mod.__file__) if mod else ""
    say("root", root)
    for pat in ("**/*expression*", "**/*face*pose*", "**/*tongue*", "**/rigs/**/*.json", "**/*arkit*", "**/*shapekey*"):
        hits = glob.glob(os.path.join(root, pat), recursive=True)
        say("glob", pat, len(hits), " | ".join(os.path.relpath(h, root) for h in hits[:15]))
# try making a human
try:
    from importlib import import_module
    base = mods[0]
    HumanService = import_module(base + ".services.humanservice").HumanService
    h = HumanService.create_human()
    say("human", h.name, "verts", len(h.data.vertices), "shapekeys", len(h.data.shape_keys.key_blocks) if h.data.shape_keys else 0)
    try:
        r = HumanService.add_builtin_rig(h, "default")
        say("rig default", r.name if r else None, "bones", len(r.data.bones) if r else 0, "face bones", len([b for b in r.data.bones if any(k in b.name.lower() for k in ("jaw","lip","eye","brow","tongue","cheek","nose"))]) if r else 0)
    except Exception as e: say("rig failed", repr(e)[:400])
    say("HumanService methods", " ".join(x for x in dir(HumanService) if not x.startswith("_"))[:1500])
except Exception as e:
    say("create failed", repr(e)[:600])
