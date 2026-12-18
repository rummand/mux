"""The scene server's material library: Thread's material slots and material words → physically based material specs.

Pure Python (no Blender): render_scene.py turns a spec into Cycles nodes; test_scene_lib.py checks the choices.

How a surface gets its material (docs/scene-render.md, "The material library"):
 1. Its slot: the GLB material's name, which Thread sets to the slot ("cladding", "glazing", "road", …; a door leaf's
    `door~0.2`, an OBJ's `door_0_2`, Blender's `.001` all come back to their slot). A name that is no slot is read as
    material words (the kit's slots are words: "oiled oak", "galvanised steel").
 2. Its part's kind, where that changes the default (a house's roof is a black steel edge; a building's glass is a
    curtain wall with no rooms behind it), and a weathered-plate house (it has `rust`/`patina` slots) is corten.
 3. Its part's words (extras.thread.words): phrases naming a slot ("slate roof", "white window frames") go to that
    slot; the rest go to the part's main surfaces (wall, cladding, box). "red brick" turns a wall to brick.
 4. extras.thread.material: its words, then its numbers (base colour, roughness, metal), win over all of that.
Colour words tint; finish words (polished, matte, brushed, weathered) move roughness; material nouns pick the material.
"""
import re

TEXTURED = True  # render_scene.py falls back to the spec's `pattern` when the texture is not on this Mac


def srgb_to_linear(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def hex_rgb(h):
    h = h.lstrip("#")
    return [round(srgb_to_linear(int(h[i:i + 2], 16) / 255), 5) for i in (0, 2, 4)]


DEFAULTS = {"shader": "surface", "color": hex_rgb("#b4b4b4"), "roughness": 0.6, "metallic": 0.0, "coat": 0.0, "sheen": 0.0,
            "subsurface": 0.0, "ior": 1.5, "transmission": 0.0, "aniso": 0.0, "emission": None, "emission_strength": 0.0,
            "texture": None, "tile_m": 1.0, "tint": False, "pattern": None, "bump": 0.0, "variation": 0.15, "bevel": True,
            "lit_windows": False, "see_through": False}

# The library. Colours are sRGB hex as a person would pick them; roughness and metal as measured PBR values go.
LIB = {
    # metals
    "corten": {"shader": "corten", "color": hex_rgb("#6b2c12"), "roughness": 0.82, "metallic": 0.25, "texture": "rust_coarse_01", "tile_m": 2.2, "pattern": "rust", "bump": 0.25},
    "corten light": {"shader": "corten", "color": hex_rgb("#8a4420"), "roughness": 0.85, "metallic": 0.2, "texture": "rust_coarse_01", "tile_m": 1.6, "pattern": "rust", "bump": 0.3},
    "corten dark": {"shader": "corten", "color": hex_rgb("#3a1a0c"), "roughness": 0.8, "metallic": 0.3, "texture": "rust_coarse_01", "tile_m": 2.6, "pattern": "rust", "bump": 0.2},
    "black steel": {"color": hex_rgb("#151517"), "roughness": 0.45, "metallic": 0.3, "coat": 0.1, "variation": 0.08},
    "black powder coat": {"color": hex_rgb("#1a1a1c"), "roughness": 0.55, "metallic": 0.0, "coat": 0.2},
    "brushed steel": {"color": hex_rgb("#b8b9bb"), "roughness": 0.32, "metallic": 1.0, "aniso": 0.6},
    "stainless steel": {"color": hex_rgb("#c4c5c7"), "roughness": 0.22, "metallic": 1.0, "aniso": 0.3},
    "galvanised steel": {"color": hex_rgb("#a7aaad"), "roughness": 0.45, "metallic": 1.0, "pattern": "noise", "variation": 0.3},
    "aluminium": {"color": hex_rgb("#c9cbcd"), "roughness": 0.35, "metallic": 1.0},
    "chrome": {"color": hex_rgb("#e6e7e8"), "roughness": 0.04, "metallic": 1.0, "variation": 0.0},
    "copper": {"color": hex_rgb("#c27c55"), "roughness": 0.3, "metallic": 1.0},
    "brass": {"color": hex_rgb("#c9a95c"), "roughness": 0.3, "metallic": 1.0},
    "bronze": {"color": hex_rgb("#8c6a43"), "roughness": 0.4, "metallic": 1.0},
    "zinc": {"color": hex_rgb("#8e9396"), "roughness": 0.5, "metallic": 0.9},
    "iron": {"color": hex_rgb("#3c3a38"), "roughness": 0.6, "metallic": 0.8},
    "corrugated metal": {"color": hex_rgb("#9b9ea1"), "roughness": 0.45, "metallic": 0.9, "texture": "corrugated_iron", "tile_m": 1.12, "pattern": "corrugated", "bump": 0.6},
    "painted metal": {"color": hex_rgb("#7a7d80"), "roughness": 0.4, "metallic": 0.0, "coat": 0.3},
    "car paint": {"color": hex_rgb("#6e7478"), "roughness": 0.3, "metallic": 0.5, "coat": 1.0, "variation": 0.02},
    # glass and water
    "glass": {"shader": "glass", "color": hex_rgb("#f2f6f6"), "roughness": 0.0, "ior": 1.5, "see_through": True, "bevel": False, "variation": 0.0},
    "frosted glass": {"shader": "glass", "color": hex_rgb("#eef2f2"), "roughness": 0.35, "ior": 1.5, "see_through": True, "bevel": False},
    "tinted glass": {"shader": "glass", "color": hex_rgb("#8fa3a8"), "roughness": 0.0, "ior": 1.5, "see_through": True, "bevel": False},
    "curtain wall": {"shader": "curtain", "color": hex_rgb("#1d2730"), "roughness": 0.04, "ior": 1.52, "bevel": False, "variation": 0.05, "lit_windows": True},
    "mirror": {"color": hex_rgb("#e8e8e8"), "roughness": 0.0, "metallic": 1.0, "variation": 0.0, "bevel": False},
    "screen": {"color": hex_rgb("#050607"), "roughness": 0.08, "coat": 1.0, "variation": 0.0},
    "water": {"shader": "water", "color": hex_rgb("#0b2026"), "roughness": 0.02, "ior": 1.333, "bevel": False, "variation": 0.0},
    # masonry and mineral
    "concrete": {"color": hex_rgb("#9a9690"), "roughness": 0.88, "texture": "concrete_floor_02", "tile_m": 2.0, "pattern": "noise", "bump": 0.15, "tint": True},
    "concrete dark": {"color": hex_rgb("#5f5c58"), "roughness": 0.9, "texture": "concrete_floor_02", "tile_m": 2.0, "pattern": "noise", "bump": 0.15, "tint": True},
    "plaster": {"color": hex_rgb("#e9e6df"), "roughness": 0.9, "texture": "white_plaster_02", "tile_m": 1.0, "pattern": "noise", "bump": 0.1, "tint": True, "variation": 0.08},
    "brick": {"color": hex_rgb("#8a4a36"), "roughness": 0.85, "texture": "red_brick_03", "tile_m": 1.0, "pattern": "brick", "bump": 0.35},
    "stone": {"color": hex_rgb("#9c968c"), "roughness": 0.8, "texture": "granite_tile", "tile_m": 2.3, "pattern": "noise", "bump": 0.2, "tint": True},
    "granite": {"color": hex_rgb("#8f8e8c"), "roughness": 0.6, "texture": "granite_tile", "tile_m": 2.3, "pattern": "noise", "bump": 0.1},
    "marble": {"color": hex_rgb("#ecebe7"), "roughness": 0.15, "pattern": "noise", "variation": 0.1, "coat": 0.3},
    # honed travertine: warm cream limestone with its pits (Thread's pavilion low table)
    "travertine": {"color": hex_rgb("#d9cdb8"), "roughness": 0.55, "pattern": "noise", "bump": 0.25, "variation": 0.18},
    "sandstone": {"color": hex_rgb("#c9b48e"), "roughness": 0.85, "pattern": "noise", "bump": 0.2, "variation": 0.2},
    "slate": {"color": hex_rgb("#3d4044"), "roughness": 0.65, "texture": "roof_slates_02", "tile_m": 3.0, "pattern": "tiles", "bump": 0.4, "tint": True},
    "clay tiles": {"color": hex_rgb("#a4503a"), "roughness": 0.75, "texture": "clay_roof_tiles_02", "tile_m": 2.5, "pattern": "tiles", "bump": 0.5},
    "ceramic": {"color": hex_rgb("#f1f1ee"), "roughness": 0.12, "coat": 0.6, "variation": 0.02},
    "tiles": {"color": hex_rgb("#d8d6d0"), "roughness": 0.3, "pattern": "tiles", "bump": 0.15},
    "terracotta": {"color": hex_rgb("#b0603f"), "roughness": 0.8, "pattern": "noise"},
    "cobbles": {"color": hex_rgb("#7c776f"), "roughness": 0.8, "texture": "cobblestone_floor_04", "tile_m": 1.5, "pattern": "tiles", "bump": 0.5},
    # wood
    "oak": {"color": hex_rgb("#a87c52"), "roughness": 0.45, "texture": "oak_veneer_01", "tile_m": 1.83, "pattern": "wood", "bump": 0.05},
    "dark wood": {"color": hex_rgb("#4a3020"), "roughness": 0.45, "texture": "oak_veneer_01", "tile_m": 1.83, "pattern": "wood", "bump": 0.05, "tint": True},
    "pine": {"color": hex_rgb("#d1ad7d"), "roughness": 0.55, "texture": "oak_veneer_01", "tile_m": 1.83, "pattern": "wood", "tint": True},
    "timber boards": {"color": hex_rgb("#8b7560"), "roughness": 0.8, "texture": "weathered_planks", "tile_m": 2.0, "pattern": "planks", "bump": 0.3},
    "decking": {"color": hex_rgb("#86684c"), "roughness": 0.7, "texture": "wood_floor_deck", "tile_m": 1.8, "pattern": "planks", "bump": 0.2},
    "plywood": {"color": hex_rgb("#c9a57a"), "roughness": 0.6, "pattern": "wood", "variation": 0.2},
    "painted wood": {"color": hex_rgb("#d9d6cf"), "roughness": 0.5, "pattern": "planks", "bump": 0.05, "coat": 0.1},
    "bark": {"color": hex_rgb("#4b3b2e"), "roughness": 0.95, "pattern": "noise", "bump": 0.6, "variation": 0.3},
    # ground
    "asphalt": {"color": hex_rgb("#3a3a3c"), "roughness": 0.85, "texture": "asphalt_02", "tile_m": 3.0, "pattern": "asphalt", "bump": 0.2, "bevel": False},
    "pavement": {"color": hex_rgb("#a7a49e"), "roughness": 0.8, "texture": "concrete_pavement", "tile_m": 1.8, "pattern": "tiles", "bump": 0.2, "bevel": False},
    "kerb": {"color": hex_rgb("#9d9b97"), "roughness": 0.65, "texture": "granite_tile", "tile_m": 2.3, "pattern": "noise", "bump": 0.1},
    "road marking": {"color": hex_rgb("#e8e6df"), "roughness": 0.55, "variation": 0.25, "bevel": False},
    "earth": {"color": hex_rgb("#6b5640"), "roughness": 0.95, "texture": "brown_mud_dry", "tile_m": 1.3, "pattern": "earth", "bump": 0.3, "bevel": False},
    # Poly Haven's grass sets are dry (leafy_grass averages khaki): its leaves and light are kept, its colour a living green
    "grass": {"color": hex_rgb("#4a6a28"), "roughness": 0.9, "texture": "leafy_grass", "tile_m": 2.0, "pattern": "grass", "bump": 0.3, "bevel": False, "tint": True},
    "gravel": {"color": hex_rgb("#9a9285"), "roughness": 0.9, "texture": "sandy_gravel_02", "tile_m": 2.53, "pattern": "gravel", "bump": 0.5, "bevel": False},
    "sand": {"color": hex_rgb("#cdb994"), "roughness": 0.95, "pattern": "earth", "bump": 0.1, "bevel": False},
    "rock": {"color": hex_rgb("#7d776e"), "roughness": 0.85, "texture": "rocks_ground_02", "tile_m": 2.0, "pattern": "gravel", "bump": 0.6, "bevel": False},
    "terrain": {"shader": "terrain", "color": hex_rgb("#4a6a28"), "roughness": 0.92, "texture": "leafy_grass", "tile_m": 2.0, "pattern": "grass", "bump": 0.3, "bevel": False, "tint": True},
    "snow": {"color": hex_rgb("#f4f6f8"), "roughness": 0.5, "subsurface": 0.3, "pattern": "noise", "bevel": False},
    "thatch": {"color": hex_rgb("#9c8150"), "roughness": 0.95, "pattern": "noise", "bump": 0.8, "variation": 0.3},
    # soft and synthetic
    "fabric": {"color": hex_rgb("#8c8a85"), "roughness": 0.95, "sheen": 0.6, "variation": 0.08},
    # a looped wool boucle (Thread's pavilion sofa) and a sheer linen (its curtains): soft, with a nap
    "boucle": {"color": hex_rgb("#e3d8c4"), "roughness": 1.0, "sheen": 0.9, "pattern": "noise", "bump": 0.45, "variation": 0.06},
    "linen": {"color": hex_rgb("#ebe4d6"), "roughness": 0.92, "sheen": 0.5, "subsurface": 0.15, "pattern": "noise", "bump": 0.05, "variation": 0.05},
    "leather": {"color": hex_rgb("#5a3a25"), "roughness": 0.5, "coat": 0.2, "pattern": "noise", "bump": 0.1},
    "plastic": {"color": hex_rgb("#c8c8c8"), "roughness": 0.45, "variation": 0.04},
    "rubber": {"color": hex_rgb("#151515"), "roughness": 0.85, "variation": 0.05},
    "membrane": {"color": hex_rgb("#2a2a2b"), "roughness": 0.75, "pattern": "noise", "variation": 0.12},
    "paper": {"color": hex_rgb("#e9e4d6"), "roughness": 0.9},
    "cardboard": {"color": hex_rgb("#a8875e"), "roughness": 0.9, "variation": 0.1},
    "leaves": {"shader": "foliage", "color": hex_rgb("#3f5f25"), "roughness": 0.6, "subsurface": 0.2, "variation": 0.3, "bevel": False},
    # light, people, the rest
    "lamp": {"shader": "emission", "color": hex_rgb("#fff1dc"), "emission": hex_rgb("#ffc78f"), "emission_strength": 12.0, "variation": 0.0, "bevel": False},
    "mannequin": {"shader": "mannequin", "color": hex_rgb("#8f8f8f"), "roughness": 0.7, "variation": 0.0, "bevel": False},
    "neutral": {"color": hex_rgb("#bdbdbd"), "roughness": 0.7},
}

# Thread's slots (app/src/sets/gen/*.ts and SetView.ts SLOT_COLOUR) → the library's material, before words
SLOT = {
    "wall": "plaster", "roof": "membrane", "window": "aluminium", "glass": "curtain wall", "base": "concrete",
    "road": "asphalt", "asphalt": "asphalt", "pavement": "pavement", "kerb": "kerb", "marking": "road marking",
    "quay": "stone", "terrain": "terrain", "ground": "terrain", "grass": "grass", "water": "water",
    "floor": "oak", "ceiling": "plaster", "cladding": "timber boards", "lining": "oak", "trim": "black steel",
    "frame": "black steel", "glazing": "glass", "door": "painted wood", "soffit": "black steel", "gutter": "black steel",
    "deck": "decking", "steps": "decking", "chassis": "black steel", "wheel": "rubber", "lamp": "lamp",
    "rust": "corten light", "patina": "corten dark", "standin": "mannequin", "sign": "painted metal", "box": "neutral",
}
# A part's kind changes some defaults (houses.ts makes a black steel edge for the roof; a room's floor is concrete)
KIND_SLOT = {
    ("house", "roof"): "black steel", ("house", "base"): "concrete", ("room", "floor"): "concrete",
    ("room", "wall"): "plaster", ("building", "window"): "aluminium", ("block", "window"): "aluminium",
}
MAIN = {"wall", "cladding", "box", "sign"}
GLASSES = {"glass", "frosted glass", "tinted glass", "mirror", "curtain wall"}           # unscoped part words dress these
KEEP = {"glazing", "glass", "lamp", "standin", "water", "marking"}  # never re-dressed by part words (only by their own)

# Words → library entries, longest first (so "weathered steel" beats "steel")
NOUNS = [
    ("weathering steel", "corten"), ("weathered steel", "corten"), ("cor-ten", "corten"), ("corten", "corten"),
    ("rusty", "corten"), ("rusted", "corten"), ("rust", "corten"),
    ("powder-coated", "black powder coat"), ("powder coated", "black powder coat"),
    ("brushed steel", "brushed steel"), ("stainless", "stainless steel"), ("galvanised", "galvanised steel"), ("galvanized", "galvanised steel"),
    ("aluminium", "aluminium"), ("aluminum", "aluminium"), ("chrome", "chrome"), ("copper", "copper"), ("brass", "brass"),
    ("bronze", "bronze"), ("zinc", "zinc"), ("corrugated", "corrugated metal"), ("car paint", "car paint"), ("cast iron", "iron"), ("iron", "iron"),
    ("steel", "black steel"), ("metal", "painted metal"),
    ("frosted glass", "frosted glass"), ("tinted glass", "tinted glass"), ("dark glass", "tinted glass"), ("green glass", "tinted glass"),
    ("mirror", "mirror"), ("screen", "screen"), ("glass", "glass"), ("water", "water"),
    ("brick", "brick"), ("concrete", "concrete"), ("cement", "concrete"), ("plaster", "plaster"), ("render", "plaster"),
    ("stucco", "plaster"), ("lime", "plaster"), ("whitewash", "plaster"),
    ("travertine", "travertine"), ("granite", "granite"), ("marble", "marble"), ("sandstone", "sandstone"), ("limestone", "sandstone"), ("stone", "stone"),
    ("slate", "slate"), ("clay tile", "clay tiles"), ("roof tile", "clay tiles"), ("pantile", "clay tiles"), ("terracotta", "terracotta"),
    ("cobble", "cobbles"), ("setts", "cobbles"), ("ceramic", "ceramic"), ("porcelain", "ceramic"), ("tile", "tiles"),
    ("oak", "oak"), ("walnut", "dark wood"), ("teak", "dark wood"), ("mahogany", "dark wood"), ("ebony", "dark wood"),
    ("pine", "pine"), ("birch", "pine"), ("ash", "pine"), ("larch", "timber boards"), ("cedar", "timber boards"),
    ("plywood", "plywood"), ("deck", "decking"), ("plank", "timber boards"), ("board", "timber boards"), ("timber", "timber boards"),
    ("weatherboard", "timber boards"), ("wooden", "painted wood"), ("wood", "painted wood"), ("bark", "bark"),
    ("asphalt", "asphalt"), ("tarmac", "asphalt"), ("bitumen", "membrane"), ("membrane", "membrane"), ("felt", "membrane"),
    ("gravel", "gravel"), ("sand", "sand"), ("lawn", "grass"), ("grass", "grass"), ("earth", "earth"), ("soil", "earth"),
    ("dirt", "earth"), ("mud", "earth"), ("rock", "rock"), ("snow", "snow"), ("thatch", "thatch"), ("reeds", "thatch"),
    ("leaves", "leaves"), ("foliage", "leaves"), ("hedge", "leaves"),
    ("boucle", "boucle"), ("bouclé", "boucle"), ("leather", "leather"), ("canvas", "fabric"), ("cotton", "fabric"), ("linen", "linen"), ("wool", "fabric"),
    ("woven", "fabric"), ("fabric", "fabric"), ("upholster", "fabric"), ("velvet", "fabric"), ("denim", "fabric"), ("hessian", "fabric"), ("rope", "fabric"),
    ("rubber", "rubber"), ("tyre", "rubber"), ("tire", "rubber"), ("vinyl", "plastic"), ("plastic", "plastic"), ("acrylic", "plastic"),
    ("cardboard", "cardboard"), ("paper", "paper"), ("poster", "paper"),
    ("lamp", "lamp"), ("bulb", "lamp"), ("neon", "lamp"), ("light", None),  # "light" alone is a colour modifier, not a lamp
    ("skin", "mannequin"), ("mannequin", "mannequin"),
]
COLOURS = {
    "white": "#eeece6", "off-white": "#e6e2d6", "ivory": "#ece6d2", "cream": "#e8dcbf", "beige": "#cdbb98", "sand": "#cdb994",
    "black": "#1a1a1a", "charcoal": "#36383a", "anthracite": "#3a3d40", "graphite": "#404244", "grey": "#8c8c8c", "gray": "#8c8c8c",
    "silver": "#bfc1c3", "red": "#9e2b22", "brick red": "#8a4a36", "oxblood": "#5a1e1a", "burgundy": "#5c1e2a", "maroon": "#5a1a1a",
    "pink": "#d79aa0", "orange": "#c8621e", "terracotta": "#b0603f", "rust": "#8a4420", "ochre": "#c19a3f", "mustard": "#c49a2a",
    "yellow": "#d9b52c", "gold": "#c9a95c", "green": "#3f6b3a", "olive": "#6b6a3a", "sage": "#9aa88a", "forest": "#2f4a2a",
    "mint": "#a8d0b4", "teal": "#2f6f6f", "turquoise": "#3aa0a0", "blue": "#2f5a8a", "navy": "#1e2a44", "sky": "#9cc0dc",
    "purple": "#5a3a6a", "lilac": "#b8a4c8", "brown": "#5e4330", "tan": "#b08a62", "chocolate": "#3e2a1e", "honey": "#c08a3e",
}
SHADES = {"light": 1.6, "pale": 1.8, "dark": 0.45, "deep": 0.5, "bright": 1.25, "dull": 0.8}
FINISH = {  # roughness set (=) or moved (+/-); also some looks
    "polished": ("=", 0.08), "glossy": ("=", 0.12), "gloss": ("=", 0.15), "high-gloss": ("=", 0.06), "lacquered": ("=", 0.15),
    "satin": ("=", 0.32), "eggshell": ("=", 0.45), "matte": ("=", 0.85), "matt": ("=", 0.85), "flat": ("=", 0.9),
    "brushed": ("=", 0.32), "honed": ("=", 0.4), "oiled": ("=", 0.45), "waxed": ("=", 0.35), "varnished": ("=", 0.2),
    "rough": ("+", 0.2), "smooth": ("-", 0.2), "weathered": ("+", 0.12), "worn": ("+", 0.1), "aged": ("+", 0.1),
    "old": ("+", 0.1), "dirty": ("+", 0.1), "new": ("-", 0.1), "clean": ("-", 0.05), "wet": ("=", 0.1),
}
GRIME = {"weathered": 0.35, "worn": 0.3, "aged": 0.3, "old": 0.3, "dirty": 0.4, "grimy": 0.45, "stained": 0.35, "new": 0.05, "clean": 0.05}
SCOPE = [  # words in a phrase that send it to a slot
    (("window frame", "window frames", "frames", "frame", "mullion"), "frame"), (("roof", "roofs", "roofing"), "roof"),
    (("floor", "floors", "flooring"), "floor"), (("door", "doors"), "door"), (("windows", "window"), "window"),
    (("glazing",), "glazing"), (("trim", "trims", "fascia"), "trim"), (("gutter", "gutters"), "gutter"),
    (("deck", "decking", "terrace"), "deck"), (("steps", "stairs", "stair"), "steps"),
    (("base", "plinth", "foundation", "foundations"), "base"), (("lining", "interior", "inside"), "lining"),
    (("ceiling",), "ceiling"), (("soffit",), "soffit"), (("road",), "road"), (("pavement", "sidewalk", "footpath"), "pavement"),
    (("kerb", "curb"), "kerb"), (("walls", "wall", "facade", "façade", "cladding", "siding", "exterior"), "main"),
]


def slot_of(name):
    """A GLB material's name → its slot (Thread's door leaf `door~0.2`, an OBJ's `door_0_2`, Blender's `.001` stripped)."""
    s = (name or "").strip().lower()
    s = re.sub(r"\.\d{3}$", "", s)
    s = s.split("~")[0]
    s = re.sub(r"_\d+_\d+$", "", s)
    if s.startswith("standin"):
        return "standin"
    return s


def phrases(words):
    parts = re.split(r"[,;/]|\band\b|\bwith\b|\bplus\b|\bbut\b", (words or "").lower())
    return [p.strip() for p in parts if p.strip()]


def scope_of(phrase):
    p = f" {phrase} "
    for keys, slot in SCOPE:
        for k in keys:
            if f" {k} " in p:
                return slot
    return None


def _has(p, w):
    return re.search(rf"(?<![a-z]){re.escape(w)}", p) is not None


def noun_of(phrase):
    for w, lib in NOUNS:
        if lib and _has(phrase, w):
            # "rust" as a colour of paint ("rust red paint") is not corten
            if lib == "corten" and w == "rust" and _has(phrase, "paint"):
                continue
            return lib
    return None


def colour_of(phrase):
    best = None
    for name in sorted(COLOURS, key=len, reverse=True):
        if re.search(rf"(?<![a-z]){re.escape(name)}(?![a-z])", phrase):
            best = name
            break
    if best is None:
        return None
    rgb = hex_rgb(COLOURS[best])
    for shade, k in SHADES.items():
        if re.search(rf"(?<![a-z]){shade}[ -]", phrase):
            rgb = [min(1.0, c * k) if k > 1 else c * k for c in rgb]
            if k > 1:  # lighter: toward white as well as brighter
                rgb = [c + (0.9 - c) * (k - 1) * 0.4 for c in rgb]
            break
    return [round(c, 5) for c in rgb]


def apply_words(spec, phrase, as_material=True):
    """One phrase onto a spec: a material noun replaces it (keeping nothing), a colour tints it, finishes move it."""
    out = dict(spec)
    noun = noun_of(phrase) if as_material else None
    if noun and noun != out.get("_lib"):
        out = {**DEFAULTS, **LIB[noun], "_lib": noun}
    col = colour_of(phrase)
    if col is not None and out["shader"] not in ("emission",):
        out["color"] = col
        out["tint"] = True
        if out["shader"] == "corten":  # painted steel is not rust
            out = {**DEFAULTS, **LIB["painted metal"], "color": col, "_lib": "painted metal"}
        if "painted" in phrase or "paint" in phrase:
            out["coat"] = max(out["coat"], 0.15)
    if "painted" in phrase and out.get("_lib") in ("brick", "concrete", "timber boards", "painted wood", "plaster") and col is None:
        out["color"] = hex_rgb("#e9e6df")
        out["tint"] = True
    for w, (op, v) in FINISH.items():
        if re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", phrase):
            r = out["roughness"]
            out["roughness"] = v if op == "=" else min(1.0, r + v) if op == "+" else max(0.02, r - v)
    for w, g in GRIME.items():
        if re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", phrase):
            out["variation"] = g
    return out


def lib_spec(name):
    return {**DEFAULTS, **LIB[name], "_lib": name}


def _colour_value(v):
    if isinstance(v, str) and re.match(r"^#?[0-9a-fA-F]{6}$", v.strip()):
        return hex_rgb(v.strip())
    if isinstance(v, (list, tuple)) and len(v) >= 3 and all(isinstance(x, (int, float)) for x in v[:3]):
        return [round(srgb_to_linear(max(0.0, min(1.0, float(x)))), 5) for x in v[:3]]  # 0..1 sRGB, as three.js colours
    return None


def slot_material(info, material_name):
    """A part's own material for one slot (extras.thread.slots, Thread's per-slot materials: a house's fascia in corten,
    its lining in light oak), else its part-wide material. None when it has neither."""
    slots = info.get("slots") if isinstance(info, dict) else None
    if isinstance(slots, dict):
        m = slots.get(slot_of(material_name))
        if isinstance(m, dict):
            return m
    m = info.get("material") if isinstance(info, dict) else None
    return m if isinstance(m, dict) else None


def resolve(material_name, kind=None, words="", material=None, corten_part=False):
    """The spec for one surface. material_name: the GLB material's name; kind: the part's kind; words: its words;
    material: extras.thread.material ({base, roughness, metal, words}); corten_part: the part has rust/patina slots."""
    slot = slot_of(material_name)
    if slot in SLOT:
        name = KIND_SLOT.get((kind, slot), SLOT[slot])
        if corten_part and slot in ("cladding", "door"):
            name = "corten"
        spec = lib_spec(name)
        own_words = ""
    else:
        # The kit's slots and anything else are words themselves ("oiled oak", "black rubber")
        spec = lib_spec("neutral")
        own_words = slot
        slot = "word"
    for p in phrases(own_words):
        spec = apply_words(spec, p)
    if slot not in KEEP:
        main = slot in MAIN or slot == "word"
        for p in phrases(words):
            target = scope_of(p)
            if noun_of(p) in GLASSES and slot not in ("window", "word"):
                continue  # "glass walls" says what the glazing is; it never makes a wall see-through
            if target == slot or (target == "main" and slot in MAIN) or (target == "window" and slot == "glass"):
                # "tinted windows" dresses a building's glass; "black window frames" its frames
                spec = apply_words(spec, p, as_material=(target != "window" or slot == "window"))
            elif target is None and main and slot != "word":
                spec = apply_words(spec, p)
    m = material if isinstance(material, dict) else {}
    if m.get("words") and isinstance(m["words"], str) and slot not in ("lamp",):
        for p in phrases(m["words"]):
            spec = apply_words(spec, p)
    col = _colour_value(m.get("base"))
    # a material whose own words say corten ("weathered corten steel fascia") stays rusted steel: its base colour is
    # the swatch the editor shows, not a coat of paint over it
    says_corten = spec["shader"] == "corten" and any(noun_of(p) == "corten" for p in phrases(m.get("words") or ""))
    if col is not None and spec["shader"] not in ("emission", "water") and not says_corten:
        spec["color"] = col
        spec["tint"] = True
        if spec["shader"] == "corten":
            spec = {**spec, "shader": "surface", "texture": None, "pattern": None, "metallic": 0.0}
    for key, field, lo, hi in (("roughness", "roughness", 0.0, 1.0), ("metal", "metallic", 0.0, 1.0)):
        v = m.get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            spec[field] = max(lo, min(hi, float(v)))
    spec["slot"] = slot
    return spec


def ground_spec(ground):
    return lib_spec({"earth": "earth", "grass": "grass", "gravel": "gravel", "asphalt": "asphalt"}.get(ground, "earth"))


def spec_key(spec):
    """A stable name for a spec, so equal specs share one Blender material."""
    def r(v):
        return [round(x, 3) for x in v] if isinstance(v, list) else round(v, 3) if isinstance(v, float) else v
    keys = sorted(k for k in spec if not k.startswith("_"))
    return spec.get("_lib", "m") + ":" + "|".join(f"{k}={r(spec[k])}" for k in keys)
