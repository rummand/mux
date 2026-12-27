# How the Performer's body looks in a render (owner, 2026-12-27: "We need to do 3d paper model make that look real").
# Two looks beside the grey clay: "paper" (white card, brows and lashes a darker card, so she reads as a fine paper
# model in real light) and "shaded" (MakeHuman's CC0 young_caucasian_female skin texture through MPFB's ENHANCED_SSS
# skin, subsurface scattering rather than clay; the ponytail's own texture tinted fair, Elin's hair; MPFB's eyes, brows
# and lashes as they come; a black shirt dress with a tan belt). MakeHuman system assets: CC0 (docs/motion.md).
import glob, os
import bpy

PAPER = (0.80, 0.785, 0.75)
FAIR = {"hue": 0.5, "saturation": 0.72, "value": 4.2}   # the ponytail texture's brown, lifted to a dark blonde


def _principled(name, rgb, rough, **kw):
    m = bpy.data.materials.new(name); m.use_nodes = True; m.use_fake_user = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*rgb, 1); b.inputs["Roughness"].default_value = rough
    for k, v in kw.items():
        if k in b.inputs: b.inputs[k].default_value = v
    return m


def paper_m(name="paper person", rgb=PAPER):
    m = _principled(name, rgb, 0.9)
    nt = m.node_tree
    tc = nt.nodes.new("ShaderNodeTexCoord"); nz = nt.nodes.new("ShaderNodeTexNoise"); nz.inputs["Scale"].default_value = 400.0
    bm = nt.nodes.new("ShaderNodeBump"); bm.inputs["Strength"].default_value = 0.03
    nt.links.new(tc.outputs["Object"], nz.inputs["Vector"]); nt.links.new(nz.outputs["Fac"], bm.inputs["Height"])
    nt.links.new(bm.outputs[0], nt.nodes["Principled BSDF"].inputs["Normal"])
    return m


def dress_materials(look):
    """(dress, belt) for a look: card, or black crêpe and tan leather."""
    if look == "paper":
        return paper_m("paper dress", (0.76, 0.745, 0.71)), paper_m("paper belt", (0.5, 0.47, 0.43))
    return (_principled("black dress", (0.006, 0.0055, 0.0055), 0.78, **{"Sheen Weight": 0.08, "Sheen Roughness": 0.5, "Specular IOR Level": 0.3}),
            _principled("tan belt", (0.32, 0.15, 0.055), 0.42, **{"Coat Weight": 0.2}))


def _tint_hair(m):
    """Put a hue/saturation/value step after the hair's texture, wherever its colour goes."""
    if not m or not m.use_nodes: return False
    nt = m.node_tree
    for tex in [n for n in nt.nodes if n.type == "TEX_IMAGE"]:
        outs = [l for l in nt.links if l.from_node == tex and l.from_socket.name == "Color"]
        if not outs: continue
        hsv = nt.nodes.new("ShaderNodeHueSaturation")
        hsv.inputs["Hue"].default_value = FAIR["hue"]; hsv.inputs["Saturation"].default_value = FAIR["saturation"]
        hsv.inputs["Value"].default_value = FAIR["value"]
        nt.links.new(tex.outputs["Color"], hsv.inputs["Color"])
        for l in outs:
            to = l.to_socket; nt.links.remove(l); nt.links.new(hsv.outputs["Color"], to)
        return True
    for g in [n for n in nt.nodes if n.type == "GROUP" and n.node_tree]:   # MPFB may keep the texture in a group
        class _M: pass
        mm = _M(); mm.use_nodes = True; mm.node_tree = g.node_tree
        if _tint_hair(mm): return True
    return False


def dress_person(h, look, ud, teeth_m, tongue_m, cloth_m):
    """Materials on the body and its proxies for a look; what was done, for the log."""
    meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    kind = lambda o: next((k for k in ("teeth", "tongue", "brow", "lash", "suit", "hair", "eye", "high-poly") if k in o.name.lower()), None)
    hair_names = ("ponytail", "bun", "bob", "braid", "long0", "short0", "afro")
    done = {"skin": None, "hair_tinted": False, "proxies": []}
    if look == "paper":
        card, dark_card = paper_m(), paper_m("paper detail", (0.33, 0.31, 0.29))
        for o in meshes:
            k = kind(o) or ("hair" if any(x in o.name.lower() for x in hair_names) else None)
            o.data.materials.clear()
            o.data.materials.append(dark_card if k in ("brow", "lash") else card)
            done["proxies"].append(o.name)
        done["skin"] = "paper"
        return done
    # shaded
    from importlib import import_module
    HS = import_module("bl_ext.blender_org.mpfb.services.humanservice").HumanService
    mh = sorted(glob.glob(os.path.join(ud, "skins", "young_caucasian_female", "*.mhmat")))
    try:
        if not mh: raise FileNotFoundError("young_caucasian_female")
        HS.set_character_skin(mh[0], h, skin_type="ENHANCED_SSS")
        done["skin"] = "young_caucasian_female ENHANCED_SSS"
    except Exception as e:  # noqa: BLE001 - fall back to a plain subsurface skin
        h.data.materials.clear()
        h.data.materials.append(_principled("skin", (0.80, 0.58, 0.47), 0.48, **{"Subsurface Weight": 0.25,
                                "Subsurface Radius": (1.0, 0.35, 0.2), "Subsurface Scale": 0.012}))
        done["skin"] = "fallback (%s)" % type(e).__name__
    for o in meshes:
        if o is h: continue
        k = kind(o)
        if any(x in o.name.lower() for x in hair_names): k = "hair"
        if k == "teeth": o.data.materials.clear(); o.data.materials.append(teeth_m)
        elif k == "tongue": o.data.materials.clear(); o.data.materials.append(tongue_m)
        elif k == "suit" and not o.data.materials: o.data.materials.append(cloth_m)   # MakeHuman's own cloth
        elif k == "hair":
            done["hair_tinted"] = any(_tint_hair(m) for m in o.data.materials) or done["hair_tinted"]
        if not o.data.materials:   # a proxy that came with no material: a soft dark
            o.data.materials.append(_principled("proxy " + o.name, (0.05, 0.04, 0.035), 0.5))
        done["proxies"].append("%s:%s" % (o.name, o.data.materials[0].name if o.data.materials else "-"))
    return done
