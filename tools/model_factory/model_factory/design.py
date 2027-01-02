"""Reading and checking designs: the structured description of a model that comes before any geometry.

A design is data only. It is checked against schemas/model_engine/v1/design.schema.json, then for references, and
finally for honesty: what a picture or a text cannot show must not be marked as confirmed.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import yaml
from jsonschema import Draft202012Validator
from jsonschema.exceptions import best_match

from . import primitives
from .asset import dump, schema
from .errors import DesignError
from .evaluate import pieces as heaps

MAX_BYTES = 8 << 20
SIZE_TOLERANCE = 0.05           # share of the intended size
# what a straight view can show; perspective and other views can suggest everything and prove no depth
SHOWS = {**dict.fromkeys(("front", "back"), {"x", "y", "width", "height"}),
         **dict.fromkeys(("left", "right"), {"z", "y", "depth", "height"}),
         **dict.fromkeys(("top", "bottom"), {"x", "z", "width", "depth"}),
         **dict.fromkeys(("perspective", "other"), {"x", "y", "width", "height"})}
MEASURES = {"x", "y", "z", "width", "height", "depth"}
OPPOSITE = {"front": "back", "back": "front", "left": "right", "right": "left"}


def load(path) -> dict:
    """A checked design with its defaults filled in."""
    path = Path(path)
    try:
        if path.stat().st_size > MAX_BYTES:
            raise DesignError(f"{path.name} is larger than {MAX_BYTES >> 20} MiB")
        text = path.read_text("utf-8")
    except OSError as e:
        raise DesignError(f"cannot read design: {e}") from e
    except UnicodeDecodeError as e:
        raise DesignError(f"{path.name} is not UTF-8 text") from e
    try:
        data = json.loads(text) if path.suffix.lower() == ".json" else yaml.safe_load(text)
    except (ValueError, yaml.YAMLError) as e:
        raise DesignError(f"{path.name} cannot be read: {e}") from e
    return check(data, path.parent)


def _explain(e):
    """The one message that helps, out of the many a list of alternatives gives."""
    if e.validator == "oneOf" and isinstance(e.instance, dict) and "type" in e.instance:
        kinds = {s["properties"]["type"]["const"]: n for n, s in enumerate(e.validator_value)}
        if e.instance["type"] not in kinds:
            return f"unknown shape '{e.instance['type']}' (known: {', '.join(kinds)})"
        mine = [x for x in e.context if x.schema_path and x.schema_path[0] == kinds[e.instance["type"]]]
        if mine:
            return "; ".join(f"{'/'.join(map(str, x.path)) or e.instance['type']}: {_explain(x)}" for x in mine[:4])
    if e.context:
        return best_match(e.context).message[:300]
    return e.message[:300]


def _finite(x, where="design"):
    if isinstance(x, dict):
        for k, v in x.items():
            _finite(v, f"{where}/{k}")
    elif isinstance(x, list):
        for k, v in enumerate(x):
            _finite(v, f"{where}/{k}")
    elif isinstance(x, float) and not abs(x) < 1e9:
        raise DesignError(f"{where}: {x} is not a usable number")


def check(d, folder=None) -> dict:
    """Raises DesignError with every problem found. folder: where image files are looked up."""
    if not isinstance(d, dict):
        raise DesignError("a design must be a mapping")
    if d.get("schemaVersion") != 1:
        raise DesignError(f"unknown design schemaVersion {d.get('schemaVersion')!r}; this tool reads version 1")
    _finite(d)
    errs = [f"{'/'.join(map(str, e.absolute_path)) or '(top)'}: {_explain(e)}"
            for e in Draft202012Validator(schema("design")).iter_errors(d)]
    if errs:
        raise DesignError("; ".join(errs[:12]) + (f" ... {len(errs)} problems" if len(errs) > 12 else ""))
    d = json.loads(json.dumps(d))           # no YAML anchors shared between places
    d["texture"] = {"density": 16, "seed": 0, "max_size": 4096, **d.get("texture", {})}
    _references(d, errs)
    if errs:
        raise DesignError("; ".join(errs[:20]))
    _honest(d, errs, folder)
    if errs:
        raise DesignError("; ".join(errs[:20]))
    if folder is not None:
        _from_files(d, Path(folder))
    primitives.expand(d)
    return d


def _beside(folder, name, what):
    """A file named in a design: next to it or below, nowhere else."""
    p = (folder / name).resolve()
    if not p.is_relative_to(folder.resolve()):
        raise DesignError(f"{what}: '{name}' is outside the folder of the design")
    if not p.is_file():
        raise DesignError(f"{what}: there is no file '{name}' next to the design")
    return p


def _from_files(d, folder):
    """Shades taken from pictures, and the textures that are used as they are."""
    from . import paint, reference
    images = {i["id"]: i for i in d["source"].get("images", [])}
    for name, m in d["materials"].items():
        if "texture" in m:
            p = _beside(folder, m["texture"]["file"], f"material '{name}'")
            m["texture"]["sha256"] = hashlib.sha256(p.read_bytes()).hexdigest()        # a changed file is a changed design
            m["texture"]["texels"] = paint.texels(p)
        elif "sample" in m and "shades" not in m:
            s = m["sample"]
            if "file" not in images[s["image"]]:
                raise DesignError(f"material '{name}': image '{s['image']}' has no file to take colours from")
            p = _beside(folder, images[s["image"]]["file"], f"image '{s['image']}'")
            m["shades"] = reference.shades(p, s["region"], m["colour"], s.get("shades", 6))


def plain(d):
    """A design as it is written to a file."""
    d = json.loads(json.dumps(d, default=lambda x: None))
    for m in d["materials"].values():
        m.get("texture", {}).pop("texels", None)
    return d


def _materials(x):
    """Every material named inside a shape."""
    if isinstance(x, dict):
        if isinstance(x.get("material"), str):
            yield x["material"]
        for k, v in x.items():
            if k == "key":
                yield from (m for m in v.values() if isinstance(m, str))
            yield from _materials(v)
    elif isinstance(x, list):
        for v in x:
            yield from _materials(v)


def _references(d, errs):
    def unique(items, what):
        seen = set()
        for i in items:
            if i["id"] in seen:
                errs.append(f"{what} '{i['id']}' is written twice")
            seen.add(i["id"])
        return seen

    parts, mats = unique(d["parts"], "part"), set(d["materials"])
    bones = unique(d.get("bones", []), "bone")
    for i in sorted(parts | bones):
        if i.startswith("socket_"):
            errs.append(f"'{i}': names of parts and bones cannot start with 'socket_'; that marks attachment points")
    both = {primitives.other_side(b["id"]) for b in d.get("bones", []) if b.get("mirror")} - {None}
    sides = parts | {primitives.other_side(p) for p in parts} - {None}
    unique(d.get("sockets", []), "socket")
    images = unique(d["source"].get("images", []), "image")
    for b in d.get("bones", []):
        if b.get("parent") and b["parent"] not in bones:
            errs.append(f"bone '{b['id']}': unknown parent '{b['parent']}'")
        if "part" in b and b["part"] not in parts:
            errs.append(f"bone '{b['id']}': unknown part '{b['part']}'")
        errs += [f"bone '{b['id']}': unknown part '{i}'" for i in b.get("parts", []) if i not in parts]
    links = {f"{s}_{k:02d}" for p in d["parts"] if p["shape"]["type"] == "chain" and p["shape"].get("bones")
             for s in (p["id"], primitives.other_side(p["id"])) if s for k in range(1, 257)}
    for s in d.get("sockets", []):
        if "part" in s and s["part"] not in sides:
            errs.append(f"socket '{s['id']}': unknown part '{s['part']}'")
        if "bone" in s and s["bone"] not in bones | both | links | (set() if bones else {"root"}):
            errs.append(f"socket '{s['id']}': unknown bone '{s['bone']}'")
    soft = {"direct_cuboid": False}.get(d["mode"], True)

    def shade(who, v):
        m, _, n = v.partition("/")
        if m not in mats:
            errs.append(f"{who} unknown material '{m}'")
        elif n and int(n) >= len(d["materials"][m].get("shades", range(6 if "sample" in d["materials"][m] else 5))):
            errs.append(f"{who} '{v}', but material '{m}' has no shade {n}")

    for i, m in d["materials"].items():
        if "sample" in m and m["sample"]["image"] not in images:
            errs.append(f"material '{i}': sample from unknown image '{m['sample']['image']}'")
        for w in m.get("weather", []):
            if w["material"] not in mats:
                errs.append(f"material '{i}': weather of unknown material '{w['material']}'")
    for p in d["parts"]:
        who = f"part '{p['id']}'"
        if "parent" in p and p["parent"] not in parts:
            errs.append(f"{who}: unknown parent '{p['parent']}'")
        if "bone" in p and p["bone"] not in bones | links:
            errs.append(f"{who}: unknown bone '{p['bone']}'")
        for m in dict.fromkeys([p["material"], *_materials(p["shape"])]):
            if m not in mats:
                errs.append(f"{who}: unknown material '{m}'")
        mesh = p["shape"]["type"] in primitives.MESH
        if mesh and not soft:
            errs.append(f"{who}: '{p['shape']['type']}' is a mesh shape, which mode direct_cuboid does not allow")
        if p.get("keep_mesh") and (d["mode"] != "hybrid" or not mesh):
            errs.append(f"{who}: keep_mesh needs mode hybrid and a mesh shape")
        if "direct" in p and p["shape"]["type"] not in ("ellipsoid", "tube"):
            errs.append(f"{who}: 'direct' is only for ellipsoid and tube")
        if "direct" in p and p.get("keep_mesh"):
            errs.append(f"{who}: direct and keep_mesh exclude each other")
        if not mesh and "convert" in p:
            errs.append(f"{who}: 'convert' is only for mesh shapes; cuboids are kept exactly")
        for k in ("paint", "trim"):
            if mesh and "direct" not in p and k in p:
                errs.append(f"{who}: {k} needs cuboids")
        for a in p.get("paint", []):
            for v in a["key"].values():
                shade(f"{who}: paint uses", v)
        for t in p.get("trim", []):
            if (t["type"] == "motif") != ("rows" in t and "key" in t) or (t["type"] != "motif") != ("material" in t):
                errs.append(f"{who}: trim '{t['type']}' needs " + ("rows and key" if t["type"] == "motif" else "a material, and no rows or key"))
                continue
            for v in t["key"].values() if "key" in t else [t["material"]]:
                shade(f"{who}: trim uses", v)
            if "key" in t and (bad := set("".join(t["rows"])) - set(t["key"]) - set(". ")):
                errs.append(f"{who}: trim: the letter '{min(bad)}' is not in the key")
        for i in p.get("evidence", {}).get("from", []):
            if i not in images | {"text"}:
                errs.append(f"{who}: evidence from unknown image '{i}'")
    for a in d.get("assumptions", []):
        if a["about"] not in sides | {"front", "back", "left", "right", "top", "bottom", "inside", "depth", "scale", "motion"}:
            errs.append(f"an assumption is about '{a['about']}', which is neither a part nor a side")


def unseen(d):
    """Sides no picture shows; None for a design that does not come from pictures."""
    views = {i["view"] for i in d["source"].get("images", [])}
    if not views:
        return None
    left = {"front", "back"} - views
    if not views & {"left", "right"}:
        left.add("depth")
    return left


def _honest(d, errs, folder):
    src = d["source"]
    images = {i["id"]: i for i in src.get("images", [])}
    text = " ".join((src.get("text") or "").split())
    if not images and not text and src["analyzer"] != "manual":
        errs.append("source: give the text or the images the design was made from, or analyzer: manual")
    for i in images.values():
        if folder is None or "file" not in i:
            continue
        p = (Path(folder) / i["file"]).resolve()
        if "sha256" in i and p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest() != i["sha256"]:
            errs.append(f"image '{i['id']}' is not the picture this design was made from (sha256 differs)")
    about = {a["about"] for a in d.get("assumptions", [])}
    gone = unseen(d) or set()
    if images and gone and not about & (gone | {"inside"}):
        errs.append(f"no picture shows: {', '.join(sorted(gone))}. Write down in 'assumptions' what was decided about it")
    for p in d["parts"]:
        e, who = p.get("evidence", {}), f"part '{p['id']}'"
        yes, no = set(e.get("confirmed", [])), set(e.get("inferred", []))
        if yes & no:
            errs.append(f"{who}: {', '.join(sorted(yes & no))} is both confirmed and inferred")
        if not yes:
            continue
        source = e.get("from", [])
        if not source and src["analyzer"] != "manual":
            errs.append(f"{who}: confirmed by what? name images or 'text' in evidence.from")
        if "text" in source and not text:
            errs.append(f"{who}: evidence from 'text', but the source has no text")
        if "text" not in source and source:
            seen = set().union(*(SHOWS[images[i]["view"]] for i in source))
            bad = (yes & MEASURES) - seen
            if bad:
                errs.append(f"{who}: {', '.join(sorted(bad))} cannot be confirmed by "
                            f"{', '.join(images[i]['view'] for i in source)} views; move it to 'inferred'")
        quote = " ".join(e.get("quote", "").split())
        if quote and quote not in text:
            errs.append(f"{who}: the quote is not in the source text")


def bounds(pieces, soft):
    """(lower, upper) corner of everything, in blocks. Mesh shapes count with their control points."""
    pts = [p.center + (np.stack(np.meshgrid(*[(-0.5, 0.5)] * 3), -1).reshape(-1, 3) * p.size) @ p.rot.T for p in pieces]
    for s in soft:
        k = s.data
        if s.data["type"] == "ellipsoid":
            r = np.linalg.norm(s.matrix[:3, :3] * np.array(k["size"]) / 2, axis=1)
            pts.append(s.matrix[:3, 3] + np.array([-r, r]))
            continue
        if k["type"] == "tube":
            a = np.array(k["path"])
            r = np.array(k["radius"])[:, None]
            tip = np.zeros_like(a)
            d = np.gradient(a, axis=0)
            d /= np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-12)
            tip = r * np.sqrt(np.maximum(1 - d ** 2, 0))
            q = np.vstack([a - tip, a + tip])
        else:
            a = np.array(k["outline"])
            q = np.vstack([np.c_[a, np.full(len(a), z)] for z in (-k["depth"] / 2, k["depth"] / 2)])
        pts.append(q @ s.matrix[:3, :3].T + s.matrix[:3, 3])
    pts = np.vstack(pts)
    return pts.min(0), pts.max(0)


def hidden(d):
    """Ids of the bones of another form, which only some motions show, as they are written or mirrored."""
    out = set()
    for b in d.get("bones", []):
        if b.get("hidden"):
            out |= {b["id"], primitives.other_side(b["id"])} if b.get("mirror") else {b["id"]}
    return out


def without(pieces, bones, gone):
    """Those that are usually seen: not on a hidden bone or on one that it carries."""
    parent = {b["id"]: b["parent"] for b in bones}

    def off(b):
        while b is not None:
            if b in gone:
                return True
            b = parent[b]
        return False
    return [p for p in pieces if not off(p.bone)] if gone else list(pieces)


LIMBS = {"leg", "arm", "wing", "tail", "neck", "head", "foot", "hand", "thigh", "shin", "shank", "trunk", "tentacle"}


def open_joints(pieces, bones, slack=1 / 32):
    """[(bone, parent)] of limbs that come apart when they bend. Two cuboids that both hold the pivot inside stay together at every angle."""
    at = {}
    for p in pieces:
        at.setdefault(p.bone, []).append(p.box)

    def holds(bone, q):
        return any((np.abs(b.rot.T @ (q - b.center)) <= np.asarray(b.size) / 2 + slack).all() for b in at[bone])
    return [(b["id"], b["parent"]) for b in bones if b["id"] in at and b["parent"] in at and LIMBS & {w.rstrip("0123456789") for w in b["id"].split("_")}
            and not (holds(b["id"], np.asarray(b["pivot"])) and holds(b["parent"], np.asarray(b["pivot"])))]


def review(d):
    """(summary, things worth a look). Nothing here stops a build."""
    pieces, soft, bones, sockets, made = primitives.expand(d)
    gone = hidden(d)
    seen, seen_soft = without(pieces, bones, gone), without(soft, bones, gone)
    if not seen and not seen_soft:
        raise DesignError("every part is on a hidden bone; the form that is usually seen must not be hidden")
    lo, hi = bounds(seen, seen_soft)
    want = np.array(d["size"]) / (16 if d["unit"] == "pixel" else 1)
    got, notes = hi - lo, []
    for n, (a, b) in zip(("width", "height", "depth"), zip(got, want)):
        if abs(a - b) > SIZE_TOLERANCE * b:
            notes.append(f"the {n} is {a:.3f} blocks, but size asks for {b:.3f}")
    if lo[1] < -0.01:
        notes.append(f"the model reaches {-lo[1]:.3f} blocks below the ground")
    kinds: dict = {}
    for p in d["parts"]:
        kinds[p["shape"]["type"]] = kinds.get(p["shape"]["type"], 0) + 1
    if set(kinds) == {"box"} and len(d["parts"]) < 12 and not any("rotation" in p or "paint" in p for p in d["parts"]):
        notes.append("nothing but a few straight boxes; add the details of the source before calling it finished")
    loose = [p["id"] for p in d["parts"] if not p.get("evidence", {}).get("confirmed")]
    used = {x.bone for x in (*pieces, *soft)}
    idle = [b["id"] for b in bones if b["id"] not in used and not any(c["parent"] == b["id"] for c in bones)]
    if idle:
        notes.append(f"bones that move nothing: {', '.join(idle)}")
    if torn := open_joints(pieces, bones):
        notes.append("joints that open when they bend, because the pivot is not inside a cuboid of both bones: "
                     + ", ".join(f"{b} on {p}" for b, p in torn) + ". Let the pieces reach into each other there")
    gone = unseen(d)
    apart = []
    if len(seen) > 1:                       # meant for floating things, a mistake for everything else
        lab, _, share = heaps([p.box for p in seen], 1 / 32, 1 / 64)
        main = int(np.argmax(share))
        apart = [sorted({p.part for p, l in zip(seen, lab) if l == k}) for k in range(len(share)) if k != main]
    return {"id": d["id"], "mode": d["mode"], "analyzer": d["source"]["analyzer"], "size_blocks": np.round(got, 4).tolist(),
            "bounds_blocks": [np.round(lo, 4).tolist(), np.round(hi, 4).tolist()],
            "parts": len(made), "cuboids": len(pieces), "meshes": len(soft), "bones": len(bones), "sockets": len(sockets),
            "shapes": kinds, "not_shown_by_any_picture": None if gone is None else sorted(gone),
            "not_touching_the_rest": apart, "parts_entirely_guessed": loose, "assumptions": len(d.get("assumptions", []))}, notes


def save(path, d):
    d = plain(d)
    dump(Path(path), d) if Path(path).suffix.lower() == ".json" else Path(path).write_text(
        yaml.safe_dump(d, sort_keys=False, allow_unicode=True, width=140), "utf-8", newline="\n")
