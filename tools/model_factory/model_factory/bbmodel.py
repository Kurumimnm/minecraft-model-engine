"""Blockbench project files (.bbmodel, format 5.0, "free" format: any rotation, per-face UV).

16 Blockbench units = 1 block. Both sides are right-handed, Y-up, front = -Z, so only the scale changes.
Blockbench stores pivots and boxes in absolute coordinates as if no group were rotated, and turns them with
Euler angles in ZYX order (checked against Blockbench 5.2.4).
"""
from __future__ import annotations

import base64
import io
import json
import uuid
from pathlib import Path

import numpy as np
from PIL import Image

from .asset import num, safe_path
from .errors import InputError, NotImplementedYet
from .mathx import euler_zyx_deg, mat_from_euler_zyx_deg, mat_to_quat, quat_to_mat

UNIT = 16.0
_NS = uuid.UUID("6f0a2f0e-3a55-4c1e-9b1c-2f2f5f0c7a10")


def _id(asset, *what):
    return str(uuid.uuid5(_NS, "/".join((asset, *what))))      # stable across runs


def export(d, root) -> dict:
    if d["meshes"]:
        raise NotImplementedYet("the .bbmodel export covers cuboids only; this asset has mesh parts")
    if any(not np.allclose(b["scale"], 1) for b in d["bones"]):
        raise InputError("Blockbench groups have no scale; bake bone scales first")
    aid = d["id"]
    w, h = d["textureSize"]
    by = {b["id"]: b for b in d["bones"]}
    textures, tex_ix = [], {}
    for m in d["materials"]:
        for key in ("baseColor", "emissive"):
            rel = m.get(key)
            if not rel or rel in tex_ix:
                continue
            tex_ix[rel] = len(textures)
            textures.append({
                "name": Path(rel).name, "id": str(len(textures)), "uuid": _id(aid, "texture", rel),
                "width": w, "height": h, "uv_width": w, "uv_height": h, "internal": True,
                "render_mode": "emissive" if key == "emissive" else "default",
                "source": "data:image/png;base64," + base64.b64encode(safe_path(Path(root), rel).read_bytes()).decode()})
    mats = {m["id"]: m for m in d["materials"]}
    origin = {}

    def where(b):
        if b not in origin:
            p = by[b]["parent"]
            origin[b] = np.array(by[b]["translation"], float) + (where(p) if p else 0)
        return origin[b]

    elements, kids = [], {b: [] for b in by}
    for c in d["cuboids"]:
        o = (where(c["bone"]) + c["center"]) * UNIT
        s = np.array(c["size"], float) * UNIT / 2
        faces = {f: {"uv": r or [0, 0, 0, 0],
                     "texture": None if r is None else tex_ix[mats[c["material"]]["baseColor"]]}
                 for f, r in d["uvs"][c["uvRef"]].items()}
        u = _id(aid, "cube", c["id"])
        elements.append({"name": c["id"], "type": "cube", "uuid": u, "box_uv": False, "rescale": False,
                         "from": num(o - s, 5), "to": num(o + s, 5), "origin": num(o, 5), "autouv": 0,
                         "rotation": num(euler_zyx_deg(quat_to_mat(c["rotation"])), 5), "faces": faces})
        kids[c["bone"]].append(u)
    for s in d["sockets"]:
        u = _id(aid, "socket", s["id"])
        elements.append({"name": s["id"], "type": "locator", "uuid": u,
                         "position": num((where(s["bone"]) + s["translation"]) * UNIT, 5),
                         "rotation": num(euler_zyx_deg(quat_to_mat(s.get("rotation", [0, 0, 0, 1]))), 5)})
        kids[s["bone"]].append(u)
    groups = [{"name": b, "uuid": _id(aid, "bone", b), "origin": num(where(b) * UNIT, 5),
               "rotation": num(euler_zyx_deg(quat_to_mat(by[b]["rotation"])), 5), "export": True, "visibility": True}
              for b in by]

    def tree(b):
        return {"uuid": _id(aid, "bone", b), "isOpen": True,
                "children": [tree(c) for c in by if by[c]["parent"] == b] + kids[b]}

    return {"meta": {"format_version": "5.0", "model_format": "free", "box_uv": False},
            "name": aid.split(":")[1].split("/")[-1], "resolution": {"width": w, "height": h},
            "elements": elements, "groups": groups, "outliner": [tree(b) for b in by if by[b]["parent"] is None],
            "textures": textures}


def _box_uv(c):
    """Unfold Blockbench's box UV into per-face rectangles."""
    u, v = c.get("uv_offset", [0, 0])
    x, y, z = (np.floor(abs(b - a) + 1e-7) for a, b in zip(c["from"], c["to"]))
    r = {"east": [0, z, z, z + y], "north": [z, z, z + x, z + y], "west": [z + x, z, 2 * z + x, z + y],
         "south": [2 * z + x, z, 2 * z + 2 * x, z + y], "up": [z + x, z, z, 0], "down": [z + 2 * x, 0, z + x, z]}
    if c.get("mirror_uv"):
        r = {k: [q[2], q[1], q[0], q[3]] for k, q in r.items()}
        r["east"], r["west"] = r["west"], r["east"]
    return {k: [float(q[0] + u), float(q[1] + v), float(q[2] + u), float(q[3] + v)] for k, q in r.items()}


def load(path, asset_id):
    """Existing Blockbench model -> (canonical dict, {file: RGBA array}, warnings). Nothing is reshaped."""
    try:
        src = json.loads(Path(path).read_text("utf-8"))
        meta = src["meta"]
        ver = tuple(int(x) for x in str(meta["format_version"]).split("."))
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise InputError(f"not a readable bbmodel: {e}") from e
    if ver > (5, 0) or ver < (4, 0):
        raise InputError(f"bbmodel format {meta['format_version']} is not supported (4.0 to 5.0)")
    warn = []
    if src.get("animations"):
        warn.append(f"{len(src['animations'])} animations are not converted yet (stage 3)")
    texs = src.get("textures", [])
    imgs = []
    for t in texs:
        s = t.get("source", "")
        if not s.startswith("data:"):
            raise InputError(f"texture '{t.get('name')}' is not embedded; save the project with embedded textures")
        imgs.append(np.asarray(Image.open(io.BytesIO(base64.b64decode(s.split(",", 1)[1]))).convert("RGBA")) / 255.0)
    res = src.get("resolution", {"width": 16, "height": 16})
    # one atlas: textures stacked vertically
    if not imgs:
        raise InputError("the bbmodel has no texture")
    W, H = max(i.shape[1] for i in imgs), sum(i.shape[0] for i in imgs)
    sheet, tops = np.zeros((H, W, 4)), []
    y = 0
    for i in imgs:
        sheet[y:y + i.shape[0], :i.shape[1]] = i
        tops.append(y)
        y += i.shape[0]
    info = {g["uuid"]: g for g in src.get("groups", [])}
    els = {e["uuid"]: e for e in src.get("elements", [])}
    bones, cubs, uvs, socks, names = [], [], {}, [], set()

    def unique(n):
        n = n or "unnamed"
        k, base = 2, n
        while n in names:
            n, k = f"{base}_{k}", k + 1
        names.add(n)
        return n

    def visit(items, bone, org):
        for it in items:
            if isinstance(it, str):
                if it in els:
                    element(els[it], bone, org)
                continue
            g = {**info.get(it["uuid"], {}), **{k: v for k, v in it.items() if k != "children"}}
            o = np.array(g.get("origin", [0, 0, 0]), float) / UNIT
            r = mat_from_euler_zyx_deg(g.get("rotation", [0, 0, 0]))
            b = unique(g.get("name"))
            bones.append({"id": b, "parent": bone, "translation": num(o - org), "rotation": num(mat_to_quat(r), 9),
                          "scale": [1.0, 1.0, 1.0]})
            visit(it.get("children", []), b, o)

    def element(e, bone, org):
        kind = e.get("type", "cube")
        if kind == "locator":
            socks.append({"id": unique(e["name"]), "bone": bone,
                          "translation": num(np.array(e.get("position", [0, 0, 0])) / UNIT - org),
                          "rotation": num(mat_to_quat(mat_from_euler_zyx_deg(e.get("rotation", [0, 0, 0]))), 9)})
            return
        if kind != "cube":
            raise NotImplementedYet(f"element '{e.get('name')}' is a {kind}; only cubes and locators are read "
                                    "before stage 5")
        a, b = np.array(e["from"], float), np.array(e["to"], float)
        inf = float(e.get("inflate", 0))
        raw = e
        a, b = a - inf, b + inf
        if (b < a).any():
            raise InputError(f"cube '{e.get('name')}' has a negative size")
        if (b - a < 1e-3 * UNIT).any():
            warn.append(f"cube '{e.get('name')}' is a flat plane; given a thickness of 0.002 block")
            mid = (a + b) / 2
            ext = np.maximum(b - a, 0.002 * UNIT)
            a, b = mid - ext / 2, mid + ext / 2
        r = mat_from_euler_zyx_deg(e.get("rotation", [0, 0, 0]))
        piv = np.array(e.get("origin", [0, 0, 0]), float)
        n = unique(e.get("name"))
        rec = {}
        fa = _box_uv(raw) if e.get("box_uv", meta.get("box_uv")) else None
        tex = None
        for f in ("north", "south", "east", "west", "up", "down"):
            q = raw.get("faces", {}).get(f, {})
            t = q.get("texture")
            if t is None and "texture" in q:
                rec[f] = None
                continue
            t = t if isinstance(t, int) and 0 <= t < len(texs) else 0
            if q.get("rotation"):
                raise InputError(f"cube '{n}' face {f}: rotated UVs are not supported")
            tw = texs[t].get("uv_width") or res["width"]
            th = texs[t].get("uv_height") or res["height"]
            u = np.array(fa[f] if fa else q["uv"], float) * np.tile([imgs[t].shape[1] / tw, imgs[t].shape[0] / th], 2)
            rec[f] = num(u + [0, tops[t], 0, tops[t]])
            tex = t
        uvs[n] = rec
        cubs.append({"id": n, "bone": bone, "part": bone, "center": num((r @ ((a + b) / 2 - piv) + piv) / UNIT - org),
                     "size": num((b - a) / UNIT), "rotation": num(mat_to_quat(r), 9),
                     "material": _alpha(imgs[tex]) if tex is not None else "opaque", "uvRef": n})

    def _alpha(i):
        a = i[..., 3]
        return "translucent" if ((a > 0.02) & (a < 0.98)).any() else "cutout" if (a < 0.5).any() else "opaque"

    names.add("root")
    bones.append({"id": "root", "parent": None, "translation": [0.0] * 3, "rotation": [0.0, 0.0, 0.0, 1.0],
                  "scale": [1.0] * 3})
    visit(src.get("outliner", []), "root", np.zeros(3))
    used = sorted({c["material"] for c in cubs}) or ["opaque"]
    d = {"schemaVersion": 1, "id": asset_id, "unit": "block", "textureSize": [W, H], "bones": bones, "cuboids": cubs,
         "meshes": [], "uvs": uvs,
         "materials": [{"id": m, "baseColor": "textures/base.png", "alphaMode": m} for m in used],
         "sockets": socks, "animations": {}}
    return d, {"textures/base.png": sheet}, warn
