"""Conversion config: defaults, strict parsing and part assignment rules."""
from __future__ import annotations

import copy
import fnmatch
import re
from pathlib import Path

import numpy as np
import yaml

from .errors import ConfigError

ID = re.compile(r"[a-z0-9_.-]+:[a-z0-9_./-]+")
MODES = ("rigid_cuboid", "detailed_cuboid", "hybrid", "manual")

PART_DEFAULTS = {
    "resolution": 0.125,        # block; cell size of the voxel strategy and smallest detail kept
    "strategy": "auto",         # auto | voxel | oriented | box | exact (the part already is made of boxes: keep them as they are)
    "max_cuboids": 48,          # per connected region
    "cuboid_cost": 0.006,       # oriented: another cuboid must remove this share of the volume error. lower = finer
    "thickness": 0.0625,        # block; given to open sheets (cloth, plates without volume)
    "color_tolerance": 40.0,    # CIE76; the voxel strategy will not merge cells further apart. null = off
    "symmetry": None,           # "x": fit one half and mirror it, only if the source really is symmetric
    "mirror": None,             # id of the part on the other side of x = 0 whose cuboids this part copies mirrored
    "protect": False,           # never drop detail: thin bits count as solid from 15 % coverage
    "angle_snap": None,         # degrees; null keeps the exact fitted angle
    "mesh": False,              # hybrid only: keep this part as a bending mesh. Never chosen automatically
    "max_triangles": 1000,      # mesh parts
    "smooth": False,            # mesh parts: rounded instead of flat shading
    "density": None,            # texels per block of this part; null = texture.density
}
DEFAULTS = {
    "schemaVersion": 1,
    "id": "example:asset",
    "mode": "rigid_cuboid",
    "seed": 0,
    "input": {"up": "+y", "forward": "+z", "scale": 1.0, "target_height": None, "origin": "keep", "max_size": 512.0},
    "defaults": PART_DEFAULTS,
    "parts": [],
    # split: cut faces no part matches by bone and by thin details, and choose settings for each piece
    # detail: 2 = twice as fine, 0.5 = half as fine. max_density: up to this many times texture.density where needed
    "auto": {"split": False, "detail": 1.0, "max_density": 2},
    # a cuboid inside every joint of a skinned body, so bending does not open a gap
    # regroup: scraps of cloth or armour that the clips would tear off follow the bone of their surroundings
    "joints": {"fill": False, "regroup": False},
    "texture": {"density": 16, "padding": 1, "max_size": 4096, "palette": None, "palette_size": None,
                "bake_lighting": False, "cull_hidden_faces": True,
                "sampling": "point"},
    # clip names are source names; globs are allowed. A clip loops when its last pose equals the first, unless listed
    "animations": {"include": ["*"], "loop": [], "once": [], "events": [],
                   "trim_start": True,          # drop the empty time before the first key
                   "position_tolerance": 0.001, "rotation_tolerance": 0.1},
    "rig": None,                            # bones for a model without any: a rig file (see `rig suggest`)
    "animate": None,                        # motions made for the skeleton: a motion file, or auto (see `animate suggest`)
    "sockets": ["socket_*", "socket.*"],      # source nodes that become attachment points
    "motion": {"gap": 0.03125, "penetration": 0.15, "turn_speed": 1080.0,   # blocks, blocks, degrees per second
               "stretch": 1.6},             # mesh parts: longest edge compared with the rest pose
    # an asset corrected by hand (made by `apply`); its changed parts and clips replace the automatic ones.
    # parts: "changed" or a list of part ids. clips: "changed" or a list of clip ids
    "manual": {"asset": None, "parts": "changed", "clips": "changed"},
    # coarser versions for far away, most detailed first: {pixels: 120, detail: 2}. Used below that height on the screen
    "lods": [],
    "quality": {"min_view_iou": 0.90, "min_part_iou": 0.75, "max_surface_error": 1.0, "refine_steps": 3,
                # 2: half the usual cell was asked for, so cuboids may cost half as much and distances are
                # still judged by the usual cell. Set by --quality together with auto.detail
                "fineness": 1.0,
                "image_size": 512, "evaluate": True},
}
# how fine an automatic split is made. Chosen by a person, never by the computer it runs on. There is no level above
# high: detail 4 needed three times the cuboids of detail 2 and measured no better
QUALITY = {"standard": {}, "high": {"detail": 2.0, "max_density": 4}}
_MATCH = {"nodes", "materials", "bones", "components", "box", "detail"}


def _merge(base, over, where):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if k not in base:
            raise ConfigError(f"unknown setting '{where}{k}' (known: {', '.join(base)})")
        if isinstance(base[k], dict):
            if not isinstance(v, dict):
                raise ConfigError(f"'{where}{k}' must be a mapping")
            v = _merge(base[k], v, f"{where}{k}.")
        out[k] = v
    return out


def _num(v, name, lo, hi, allow_none=False):
    if v is None and allow_none:
        return
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
        raise ConfigError(f"'{name}' must be a number from {lo} to {hi}, got {v!r}")


def _check_part(p, where):
    _num(p["resolution"], where + "resolution", 1e-3, 64)
    _num(p["max_cuboids"], where + "max_cuboids", 1, 4096)
    _num(p["cuboid_cost"], where + "cuboid_cost", 1e-5, 1)
    _num(p["thickness"], where + "thickness", 1e-3, 16)
    _num(p["color_tolerance"], where + "color_tolerance", 0, 400, True)
    _num(p["angle_snap"], where + "angle_snap", 0.1, 90, True)
    _num(p["density"], where + "density", 1, 256, True)
    _num(p["max_triangles"], where + "max_triangles", 1, 65536)
    for k in ("mesh", "smooth"):
        if not isinstance(p[k], bool):
            raise ConfigError(f"'{where}{k}' must be true or false")
    if p["strategy"] not in ("auto", "voxel", "oriented", "box", "exact"):
        raise ConfigError(f"'{where}strategy' must be auto, voxel, oriented, box or exact")
    if p["mirror"] is not None and not isinstance(p["mirror"], str):
        raise ConfigError(f"'{where}mirror' must be null or the id of a part")
    if p["mirror"] is not None and p["strategy"] == "exact":
        raise ConfigError(f"'{where}mirror' cannot be used with strategy exact; exact parts are already there on both sides")
    if p["symmetry"] not in (None, "x"):
        raise ConfigError(f"'{where}symmetry' must be null or x")


def parse(data) -> dict:
    if data is not None and not isinstance(data, dict):
        raise ConfigError("the config must be a mapping")
    data = dict(data or {})
    parts = data.pop("parts", []) or []
    if data.get("schemaVersion", 1) != 1:
        raise ConfigError(f"unknown config schemaVersion {data['schemaVersion']!r}; this tool reads version 1")
    cfg = _merge({k: v for k, v in DEFAULTS.items() if k != "parts"}, data, "")
    if not isinstance(cfg["id"], str) or not ID.fullmatch(cfg["id"]) or ".." in cfg["id"]:
        raise ConfigError(f"'id' must look like namespace:path in lower case, got {cfg['id']!r}")
    if cfg["mode"] not in MODES:
        raise ConfigError(f"'mode' must be one of {', '.join(MODES)}")
    i, t, q = cfg["input"], cfg["texture"], cfg["quality"]
    for k in ("up", "forward"):
        if i[k] not in ("+x", "-x", "+y", "-y", "+z", "-z"):
            raise ConfigError(f"'input.{k}' must be an axis such as +y")
    if i["origin"] not in ("keep", "bottom_center"):
        raise ConfigError("'input.origin' must be keep or bottom_center")
    _num(i["scale"], "input.scale", 1e-6, 1e6)
    _num(i["target_height"], "input.target_height", 0.01, 4096, True)
    _num(i["max_size"], "input.max_size", 0.1, 4096)
    _num(cfg["seed"], "seed", 0, 2 ** 32 - 1)
    _num(t["density"], "texture.density", 1, 256)
    _num(t["padding"], "texture.padding", 0, 16)
    _num(t["max_size"], "texture.max_size", 16, 16384)
    _num(t["palette_size"], "texture.palette_size", 2, 256, True)
    if t["palette"] is not None and not (isinstance(t["palette"], list) and t["palette"] and all(
            isinstance(c, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", c) for c in t["palette"])):
        raise ConfigError("'texture.palette' must be a list of '#rrggbb'")
    if t["sampling"] not in ("point", "dominant"):
        raise ConfigError("'texture.sampling' must be point or dominant")
    _num(cfg["auto"]["detail"], "auto.detail", 0.1, 10)
    _num(cfg["quality"]["fineness"], "quality.fineness", 1, 8)
    _num(cfg["auto"]["max_density"], "auto.max_density", 1, 8)
    for v, n in ((cfg["auto"]["split"], "auto.split"), (cfg["joints"]["fill"], "joints.fill"),
                 (cfg["joints"]["regroup"], "joints.regroup")):
        if not isinstance(v, bool):
            raise ConfigError(f"'{n}' must be true or false")
    if cfg["auto"]["split"] and cfg["mode"] == "rigid_cuboid":
        raise ConfigError("'auto.split' gives every part its own resolution, which needs mode: detailed_cuboid")
    _num(q["min_view_iou"], "quality.min_view_iou", 0, 1)
    _num(q["min_part_iou"], "quality.min_part_iou", 0, 1)
    _num(q["max_surface_error"], "quality.max_surface_error", 0, 1000)
    _num(q["refine_steps"], "quality.refine_steps", 0, 10)
    _num(q["image_size"], "quality.image_size", 64, 4096)
    if not isinstance(q["evaluate"], bool):
        raise ConfigError("'quality.evaluate' must be true or false")
    a, m = cfg["animations"], cfg["motion"]
    for v, n in ((cfg["sockets"], "sockets"), *((a[k], "animations." + k) for k in ("include", "loop", "once"))):
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
            raise ConfigError(f"'{n}' must be a list of names")
    if not isinstance(a["trim_start"], bool):
        raise ConfigError("'animations.trim_start' must be true or false")
    if not isinstance(a["events"], list) or not all(
            isinstance(e, dict) and set(e) == {"clip", "time", "name"} and isinstance(e["clip"], str)
            and isinstance(e["name"], str) and re.fullmatch(r"[a-z0-9_.:/-]+", e["name"]) for e in a["events"]):
        raise ConfigError("'animations.events' must be a list of {clip, time, name}")
    for n, e in enumerate(a["events"]):
        _num(e["time"], f"animations.events[{n}].time", 0, 3600)
    _num(a["position_tolerance"], "animations.position_tolerance", 1e-6, 1)
    _num(a["rotation_tolerance"], "animations.rotation_tolerance", 1e-4, 45)
    _num(m["gap"], "motion.gap", 0, 16)
    _num(m["penetration"], "motion.penetration", 0, 64)
    _num(m["stretch"], "motion.stretch", 1, 100)
    _num(m["turn_speed"], "motion.turn_speed", 1, 1e6)
    for k in ("parts", "clips"):
        v = cfg["manual"][k]
        if v != "changed" and not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
            raise ConfigError(f"'manual.{k}' must be changed or a list of ids")
    if cfg["manual"]["asset"] is not None and not isinstance(cfg["manual"]["asset"], str):
        raise ConfigError("'manual.asset' must be the folder of an asset")
    if cfg["rig"] is not None and not isinstance(cfg["rig"], (str, dict)):
        raise ConfigError("'rig' must be the name of a rig file")
    if isinstance(cfg["rig"], dict):
        from .skeleton import parse as rig_of
        rig_of(cfg["rig"])
    if cfg["animate"] is not None and not isinstance(cfg["animate"], (str, dict)):
        raise ConfigError("'animate' must be auto or the name of a motion file")
    if isinstance(cfg["animate"], dict):
        from .animate import parse as motions_of
        motions_of(cfg["animate"])
    if not isinstance(cfg["lods"], list) or len(cfg["lods"]) > 4 or not all(
            isinstance(x, dict) and set(x) == {"pixels", "detail"} for x in cfg["lods"]):
        raise ConfigError("'lods' must be a list of at most 4 {pixels, detail}")
    for n, x in enumerate(cfg["lods"]):
        _num(x["pixels"], f"lods[{n}].pixels", 8, 4096)
        _num(x["detail"], f"lods[{n}].detail", 1, 64)
        if n and (x["pixels"] >= cfg["lods"][n - 1]["pixels"] or x["detail"] <= cfg["lods"][n - 1]["detail"]):
            raise ConfigError("'lods' must go from near to far: smaller pixels, larger detail")
    if cfg["lods"] and cfg["mode"] == "manual":
        raise ConfigError("'lods' need a conversion; mode: manual only keeps what is there")
    _check_part(cfg["defaults"], "defaults.")
    if cfg["defaults"]["mesh"]:
        raise ConfigError("'defaults.mesh' is not allowed; name every part that may be a mesh")
    cfg["parts"], ids = [], set()
    if not isinstance(parts, list):
        raise ConfigError("'parts' must be a list")
    for n, p in enumerate(parts):
        if not isinstance(p, dict) or not isinstance(p.get("id"), str) or not re.fullmatch(r"[a-z0-9_]+", p["id"]):
            raise ConfigError(f"parts[{n}] needs an 'id' of a-z, 0-9 and _")
        if p["id"] in ids:
            raise ConfigError(f"part id '{p['id']}' is used twice")
        ids.add(p["id"])
        p = dict(p)
        pid, match = p.pop("id"), p.pop("match", None)
        if not isinstance(match, dict) or not match or set(match) - _MATCH:
            raise ConfigError(f"part '{pid}' needs a 'match' with any of {', '.join(sorted(_MATCH))}")
        if "detail" in match and not (isinstance(match["detail"], int) and match["detail"] >= 0):
            raise ConfigError(f"part '{pid}': match.detail must be true, false or the number of a detail")
        if "box" in match and np.shape(match["box"]) != (2, 3):
            raise ConfigError(f"part '{pid}': match.box is [[x,y,z],[x,y,z]]")
        full = _merge(cfg["defaults"], p, f"parts.{pid}.")
        _check_part(full, f"parts.{pid}.")
        if full["mesh"] and cfg["mode"] != "hybrid":
            raise ConfigError(f"part '{pid}': mesh: true needs mode: hybrid")
        cfg["parts"].append({"id": pid, "match": match, "overrides": p, **full})
    return cfg


def coarser(cfg, lod, n):
    """The config of one level of detail: everything as many times larger as asked, judged at the size it is seen."""
    c, k = copy.deepcopy(cfg), lod["detail"]
    for p in (c["defaults"], *c["parts"]):
        if p["strategy"] == "exact":
            p["strategy"] = "auto"
        p["resolution"] = min(p["resolution"] * k, 64)
        p["cuboid_cost"] = min(p["cuboid_cost"] * k, 1)
        p["max_cuboids"] = max(1, int(p["max_cuboids"] / k))
        p["protect"] = False
        if p["density"]:
            p["density"] = max(1, p["density"] / k)
    c["id"] = f"{cfg['id']}/lod{n}"
    c["texture"]["density"] = max(1, cfg["texture"]["density"] / k)
    c["animations"].update(include=[], loop=[], once=[], events=[])
    c["manual"]["clips"] = []
    c["animate"] = None
    c["quality"].update(image_size=max(64, int(lod["pixels"])), evaluate=False, refine_steps=0, min_part_iou=0, max_surface_error=1000)
    c["lods"] = []
    return c


def load(path) -> dict:
    if path is None:
        return parse({})
    try:
        cfg = parse(yaml.safe_load(Path(path).read_text("utf-8")))
    except OSError as e:
        raise ConfigError(f"cannot read config: {e}") from e
    except yaml.YAMLError as e:
        raise ConfigError(f"config is not valid YAML: {e}") from e
    if cfg["manual"]["asset"]:              # relative to the config, wherever the command is started
        cfg["manual"]["asset"] = str((Path(path).parent / cfg["manual"]["asset"]).resolve())
    if isinstance(cfg["rig"], str):
        from .skeleton import read
        cfg["rig"] = read(Path(path).parent / cfg["rig"])
    if isinstance(cfg["animate"], str) and cfg["animate"] != "auto":
        from .animate import read as motions
        cfg["animate"] = motions(Path(path).parent / cfg["animate"])
    return cfg


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_") or "part"


def assign_parts(proto, cfg):
    """Part index for every face. First matching rule wins; the rest become one part per source node.

    Returns (parts, face_part), parts being setting dicts with an id.
    """
    mesh, component = proto.mesh, proto.component
    m = len(mesh.faces)
    face_part = np.full(m, -1)
    parts = []
    centre = mesh.tri.mean(1)

    def names_mask(names, idx, pats):
        pats = [pats] if isinstance(pats, str) else pats
        hit = np.array([any(fnmatch.fnmatchcase(n, str(p)) for p in pats) for n in names] or [False])
        return hit[idx]

    for p in cfg["parts"]:
        ok = face_part < 0
        mt = p["match"]
        if "nodes" in mt:
            ok &= names_mask(mesh.node_names, mesh.face_node, mt["nodes"])
        if "materials" in mt:
            ok &= names_mask([x.name for x in mesh.materials], mesh.face_material, mt["materials"])
        if "bones" in mt:
            ok &= names_mask([b.name for b in mesh.bones], mesh.face_bone, mt["bones"])
        if "components" in mt:
            ok &= np.isin(component, mt["components"])
        if "box" in mt:
            lo, hi = np.array(mt["box"], float)
            ok &= ((centre >= lo) & (centre <= hi)).all(1)
        if "detail" in mt:
            ok &= proto.detail == mt["detail"] if isinstance(mt["detail"], bool) else proto.detail_index == mt["detail"]
        if not ok.any():
            raise ConfigError(f"part '{p['id']}' matches nothing in the model")
        face_part[ok] = len(parts)
        parts.append(p)
    if cfg["auto"]["split"] and (face_part < 0).any():
        from .plan import suggest
        rest = face_part < 0
        for p in suggest(proto, cfg, rest):
            ok = (face_part < 0) & names_mask(mesh.node_names, mesh.face_node, p["match"]["nodes"])
            if "bones" in p["match"]:
                ok &= names_mask([b.name for b in mesh.bones], mesh.face_bone, p["match"]["bones"])
            if p["match"].get("detail") is True:
                ok &= proto.detail
            elif "detail" in p["match"]:
                ok &= proto.detail_index == p["match"]["detail"]
            if ok.any():
                face_part[ok] = len(parts)
                parts.append(p)
        return parts, face_part
    used = {p["id"] for p in parts}
    for n, name in enumerate(mesh.node_names):
        ok = (face_part < 0) & (mesh.face_node == n)
        if not ok.any():
            continue
        base = pid = slug(name)
        k = 2
        while pid in used:
            pid, k = f"{base}_{k}", k + 1
        used.add(pid)
        face_part[ok] = len(parts)
        parts.append({"id": pid, "match": {"nodes": [name]}, "overrides": {}, "auto": True, **cfg["defaults"]})
    return parts, face_part
