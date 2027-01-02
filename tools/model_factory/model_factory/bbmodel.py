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

from . import bbanim
from .asset import num, safe_path, shown
from .config import slug
from .errors import InputError, NotImplementedYet
from .mathx import euler_zyx_deg, mat_from_euler_zyx_deg, mat_to_quat, quat_to_mat

UNIT = 16.0
SIDES = ("north", "south", "east", "west", "up", "down")
_NS = uuid.UUID("6f0a2f0e-3a55-4c1e-9b1c-2f2f5f0c7a10")


def _id(asset, *what):
    return str(uuid.uuid5(_NS, "/".join((asset, *what))))      # stable across runs


def export(d, root, clips=None) -> dict:
    """clips: {id: clip} to include. Bending meshes become rigid ones on their main bone; `edit.apply` puts the
    weights back."""
    d = shown(d)                            # bones that appear only in some motions: their clips say where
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
    for m in d["meshes"]:
        w8 = np.zeros(len(m["bones"]))
        np.add.at(w8, np.array(m["joints"], int).ravel(), np.array(m["weights"], float).ravel())
        bone = m["bones"][int(w8.argmax())]
        turn, o = _model_space(d)[bone], where(bone)
        local = (np.array(m["positions"], float) - turn[:3, 3]) @ turn[:3, :3]
        uniq, idx = np.unique(np.round(local * UNIT, 5), axis=0, return_inverse=True)
        idx = idx.reshape(-1)
        faces = {}
        for k, t in enumerate(np.array(m["indices"], int).reshape(-1, 3)):
            if len(set(idx[t])) == 3:
                faces[f"f{k}"] = {"uv": {f"v{idx[i]}": m["uvs"][i] for i in t}, "vertices": [f"v{idx[i]}" for i in t],
                                  "texture": tex_ix[mats[m["material"]]["baseColor"]]}
        u = _id(aid, "mesh", m["id"])
        elements.append({"name": m["id"], "type": "mesh", "uuid": u, "origin": num(o * UNIT, 5), "rotation": [0, 0, 0],
                         "vertices": {f"v{i}": v for i, v in enumerate(num(uniq, 5))}, "faces": faces})
        kids[bone].append(u)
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
            "textures": textures,
            **({"animations": bbanim.export(d, clips, lambda *w: _id(aid, *w))} if clips else {})}


def _model_space(d):
    from .asset import bone_matrices
    return bone_matrices(d)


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


FLIP = {0: ("east", "west"), 1: ("up", "down"), 2: ("north", "south")}


def _inside_out(rec, axis):
    """Face UVs of a cube with a negative size along an axis, written for the same cube with a positive size."""
    a, b = FLIP[axis]
    rec = {**rec, a: rec[b], b: rec[a]}
    for f, (uv, *rest) in rec.items():
        if uv is not None:
            along_u = axis == 0 or (axis == 2 and f not in ("up", "down"))
            rot = rest[1]
            if rot in (90, 270):            # the picture lies on its side
                along_u = not along_u
            rec[f] = ([uv[2], uv[1], uv[0], uv[3]] if along_u else [uv[0], uv[3], uv[2], uv[1]], *rest)
    return rec


class _Sheet:
    """All pictures below each other, plus patches for what a plain rectangle cannot express."""

    def __init__(self, texs, res):
        self.info, self.imgs = texs, []
        for t in texs:
            s = t.get("source", "")
            if not s.startswith("data:"):
                raise InputError(f"texture '{t.get('name')}' is not embedded; save the project with embedded textures")
            try:
                im = Image.open(io.BytesIO(base64.b64decode(s.split(",", 1)[1]))).convert("RGBA")
            except (OSError, ValueError, IndexError) as e:
                raise InputError(f"texture '{t.get('name')}' cannot be read: {e}") from e
            self.imgs.append(np.asarray(im) / 255.0)
        self.scale = [(i.shape[1] / (t.get("uv_width") or res["width"]), i.shape[0] / (t.get("uv_height") or res["height"]))
                      for i, t in zip(self.imgs, texs)]
        self.glow = {}                      # colour texture -> its glowing layer
        self.patches, self.known = [], {}

    def pair(self, used):
        """Glowing layers no face names belong to the colour texture of the same name or place."""
        dark = [i for i, t in enumerate(self.info) if i not in used and t.get("render_mode") == "emissive"]
        rest = [i for i in used if self.info[i].get("render_mode") != "emissive"]
        for g in dark:
            fits = [i for i in rest if i not in self.glow and self.imgs[i].shape == self.imgs[g].shape]
            if len(fits) > 1:
                fits = [i for i in fits if i < g][-1:] or fits
            if fits:
                self.glow[fits[0]] = g
        lost = [str(t.get("name")) for i, t in enumerate(self.info) if i not in used and i not in self.glow.values()]
        self.used = sorted(used)
        self.tops, y = {}, 0
        for i in self.used:
            self.tops[i] = y
            y += self.imgs[i].shape[0]
        self.height = y
        self.width = max((self.imgs[i].shape[1] for i in self.used), default=16)
        return lost

    def rect(self, t, uv, rot):
        """Texels of the sheet for a UV rectangle; turned or repeated pictures get a patch of their own."""
        r = np.array(uv, float) * np.tile(self.scale[t], 2)
        h, w = self.imgs[t].shape[:2]
        if not rot and (r >= -1e-6).all() and (r[[0, 2]] <= w + 1e-6).all() and (r[[1, 3]] <= h + 1e-6).all():
            return num(np.clip(r, 0, [w, h, w, h]) + [0, self.tops[t], 0, self.tops[t]])
        key = (t, *np.round(r, 4), rot)
        if key not in self.known:
            n = [max(1, int(np.ceil(abs(r[2 + a] - r[a]) - 1e-6))) for a in (0, 1)]
            x = np.floor(r[0] + (np.arange(n[0]) + 0.5) / n[0] * (r[2] - r[0])).astype(int) % w
            y = np.floor(r[1] + (np.arange(n[1]) + 0.5) / n[1] * (r[3] - r[1])).astype(int) % h
            take = (y[:, None], x[None])
            g = self._glow(t)
            self.patches.append((np.rot90(self.imgs[t][take], -rot // 90), np.rot90(g[take], -rot // 90)))
            self.known[key] = len(self.patches) - 1
        return self.known[key]

    def _glow(self, t):
        if t in self.glow:
            g = self.imgs[self.glow[t]]
            return g[..., :3] * g[..., 3:]
        if self.info[t].get("render_mode") == "emissive":
            return self.imgs[t][..., :3] * self.imgs[t][..., 3:]
        return np.zeros((*self.imgs[t].shape[:2], 3))

    def finish(self):
        """(rgba, glow, place of every patch)"""
        from .bake import Atlas
        rgba, glow = np.zeros((self.height, self.width, 4)), np.zeros((self.height, self.width, 3))
        for i in self.used:
            h, w = self.imgs[i].shape[:2]
            rgba[self.tops[i]:self.tops[i] + h, :w] = self.imgs[i]
            glow[self.tops[i]:self.tops[i] + h, :w] = self._glow(i)
        if not self.patches:
            return rgba, glow, []
        atlas = Atlas(1, 16384)
        for a, g in self.patches:
            atlas.add(a, g)
        a, g, rects = atlas.pack()
        w = max(self.width, a.shape[1])
        rgba, glow = (np.pad(x, ((0, 0), (0, w - x.shape[1]), (0, 0))) for x in (rgba, glow))
        a, g = (np.pad(x, ((0, 0), (0, w - x.shape[1]), (0, 0))) for x in (a, g))
        return np.vstack([rgba, a]), np.vstack([glow, g]), [[x0, y0 + self.height, x1, y1 + self.height] for x0, y0, x1, y1 in rects]


def _tris(e):
    """Triangles of a mesh element as vertex keys; quads are listed in any order."""
    pts = {k: np.array(v, float) for k, v in e.get("vertices", {}).items()}
    for f in e.get("faces", {}).values():
        ks = [k for k in f.get("vertices", []) if k in pts]
        if len(ks) < 3:
            continue
        if len(ks) > 3:
            p = np.array([pts[k] for k in ks])
            n = np.cross(p[1] - p[0], p[2] - p[0])
            if np.linalg.norm(n) > 1e-9:
                n = n / np.linalg.norm(n)
                x = p[0] - p.mean(0)
                x = x - n * (x @ n)
                y = np.cross(n, x)
                turn = np.arctan2((p - p.mean(0)) @ y, (p - p.mean(0)) @ x)
                ks = [ks[i] for i in np.argsort(turn, kind="stable")]
        for i in range(1, len(ks) - 1):
            yield f, (ks[0], ks[i], ks[i + 1]), pts


def load(path, asset_id, tolerances=(0.001, 0.1)):
    """Existing Blockbench model -> (canonical dict, {file: RGBA array}, warnings, clips, names of the clips in the file,
    ids by uuid).
    Nothing is reshaped."""
    try:
        src = json.loads(Path(path).read_text("utf-8"))
        meta = src["meta"]
        ver = tuple(int(x) for x in str(meta["format_version"]).split("."))
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise InputError(f"not a readable bbmodel: {e}") from e
    if ver > (5, 0) or ver < (4, 0):
        raise InputError(f"bbmodel format {meta['format_version']} is not supported (4.0 to 5.0)")
    warn = []
    texs = src.get("textures") or []
    if not texs:
        raise InputError("the bbmodel has no texture")
    sheet = _Sheet(texs, src.get("resolution", {"width": 16, "height": 16}))
    info = {g["uuid"]: g for g in src.get("groups", [])}
    els = {e["uuid"]: e for e in src.get("elements", [])}
    bones, cubs, meshes, uvs, socks, names = [], [], [], {}, [], set()
    bone_of, euler, skipped, ids = {}, {}, [], {}

    def texture(q):
        """Number of the texture of a face; None: the face is not drawn."""
        t = q.get("texture")
        if t is None and "texture" in q:
            return None
        if isinstance(t, str):
            t = next((i for i, x in enumerate(texs) if x.get("uuid") == t), 0)
        return t if isinstance(t, int) and 0 <= t < len(texs) else 0

    used = set()
    for e in els.values():
        if e.get("type", "cube") in ("cube", "mesh"):
            f = e.get("faces", {})
            used |= {texture(f.get(k, {})) for k in (SIDES if e.get("type", "cube") == "cube" else f)}
    for name in sheet.pair(used - {None}):
        warn.append(f"texture '{name}' is used by no face and was left out")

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
            turn = np.array(g.get("rotation") or [0, 0, 0], float)
            b = unique(g.get("name"))
            bone_of[it["uuid"]], ids[it["uuid"]], euler[b] = b, b, turn
            bones.append({"id": b, "parent": bone, "translation": num(o - org),
                          "rotation": num(mat_to_quat(mat_from_euler_zyx_deg(turn)), 9), "scale": [1.0, 1.0, 1.0]})
            visit(it.get("children", []), b, o)

    def element(e, bone, org):
        kind = e.get("type", "cube")
        if e.get("export") is False:
            skipped.append(str(e.get("name")))
            return
        if kind == "locator":
            ids[e["uuid"]] = n = unique(e["name"])
            socks.append({"id": n, "bone": bone,
                          "translation": num(np.array(e.get("position", [0, 0, 0])) / UNIT - org),
                          "rotation": num(mat_to_quat(mat_from_euler_zyx_deg(e.get("rotation", [0, 0, 0]))), 9)})
        elif kind == "mesh":
            mesh(e, bone, org)
        elif kind == "cube":
            cube(e, bone, org)
        else:
            raise NotImplementedYet(f"element '{e.get('name')}' is a {kind}; only cubes, meshes and locators are read")

    def cube(e, bone, org):
        lo, hi = np.array(e["from"], float), np.array(e["to"], float)
        inf, n = float(e.get("inflate", 0)), unique(e.get("name"))
        ids[e["uuid"]] = n
        box = _box_uv(e) if e.get("box_uv", meta.get("box_uv")) else None
        rec = {}
        for f in SIDES:
            q = e.get("faces", {}).get(f, {})
            t = texture(q)
            rec[f] = (None if t is None else box[f] if box else q["uv"], t, int(q.get("rotation") or 0) % 360)
            if rec[f][2] % 90:
                raise InputError(f"cube '{n}' face {f}: the UV is turned by {rec[f][2]} degrees")
        for ax in np.flatnonzero(hi < lo):
            lo[ax], hi[ax] = hi[ax], lo[ax]
            rec = _inside_out(rec, int(ax))
        lo, hi = lo - inf, hi + inf
        if (hi < lo).any():
            raise InputError(f"cube '{n}' has a negative size after inflate")
        if (hi - lo < 1e-3 * UNIT).any():
            warn.append(f"cube '{n}' is a flat plane; given a thickness of 0.002 block")
            mid, ext = (lo + hi) / 2, np.maximum(hi - lo, 0.002 * UNIT)
            lo, hi = mid - ext / 2, mid + ext / 2
        r = mat_from_euler_zyx_deg(e.get("rotation") or [0, 0, 0])
        piv = np.array(e.get("origin") or [0, 0, 0], float)
        uvs[n] = {f: None if t is None else sheet.rect(t, uv, rot) for f, (uv, t, rot) in rec.items()}
        cubs.append({"id": n, "bone": bone, "part": bone, "center": num((r @ ((lo + hi) / 2 - piv) + piv) / UNIT - org),
                     "size": num((hi - lo) / UNIT), "rotation": num(mat_to_quat(r), 9), "material": None, "uvRef": n})

    def mesh(e, bone, org):
        ids[e["uuid"]] = n = unique(e.get("name"))
        r, piv = mat_from_euler_zyx_deg(e.get("rotation") or [0, 0, 0]), np.array(e.get("origin") or [0, 0, 0], float)
        pos, uv = [], []
        for f, ks, pts in _tris(e):
            t = texture(f)
            if t is None:
                continue
            q = np.array([f["uv"].get(k, [0, 0]) for k in ks], float) * sheet.scale[t]
            h, w = sheet.imgs[t].shape[:2]
            if (q < -1e-6).any() or (q > [w + 1e-6, h + 1e-6]).any():
                raise InputError(f"mesh '{n}': a UV lies outside its texture")
            uv += list(np.clip(q, 0, [w, h]) + [0, sheet.tops[t]])
            pos += [(r @ pts[k] + piv) / UNIT - org for k in ks]
        if not pos:
            warn.append(f"mesh '{n}' has no visible face and was left out")
            return
        pos = np.array(pos)
        tri = pos.reshape(-1, 3, 3)
        nrm = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        nrm = np.repeat(nrm / np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-15), 3, 0)
        meshes.append({"id": n, "part": bone, "material": None, "bones": [bone], "positions": pos, "normals": nrm,
                       "uvs": num(uv, 4), "indices": list(range(len(pos))), "joints": [[0]] * len(pos), "weights": [[1.0]] * len(pos)})

    tops = src.get("outliner", [])
    if not (len(tops) == 1 and isinstance(tops[0], dict)):      # a single group is the root already
        names.add("root")
        bones.append({"id": "root", "parent": None, "translation": [0.0] * 3, "rotation": [0.0, 0.0, 0.0, 1.0],
                      "scale": [1.0] * 3})
        visit(tops, "root", np.zeros(3))
    else:
        visit(tops, None, np.zeros(3))
    if skipped:
        warn.append(f"{len(skipped)} elements are switched off for export and were left out: {', '.join(skipped[:5])}")
    rgba, glow, places = sheet.finish()
    H, W = rgba.shape[:2]
    mats = {}

    def material(rects):
        cells = [(slice(int(min(r[1], r[3])), int(np.ceil(max(r[1], r[3])))), slice(int(min(r[0], r[2])), int(np.ceil(max(r[0], r[2])))))
                 for r in rects]
        a = np.concatenate([rgba[c][..., 3].ravel() for c in cells] or [np.ones(1)])
        lit = any((glow[c] > 0).any() for c in cells)
        mode = "translucent" if ((a > 0.02) & (a < 0.98)).any() else "cutout" if (a < 0.5).any() else "opaque"
        mid = mode + ("_glow" if lit else "")
        mats[mid] = {"id": mid, "baseColor": "textures/base.png", **({"emissive": "textures/emissive.png"} if lit else {}),
                     "alphaMode": mode}
        return mid

    for c in cubs:
        rec = uvs[c["uvRef"]] = {f: places[r] if isinstance(r, int) else r for f, r in uvs[c["uvRef"]].items()}
        c["material"] = material([r for r in rec.values() if r is not None])
    world = None
    for m in meshes:
        u = np.array(m["uvs"]).reshape(-1, 3, 2)
        m["material"] = material([[*t.min(0), *t.max(0)] for t in u])
        world = world if world is not None else _model_space({"bones": bones})
        w = world[m["bones"][0]]
        m["positions"], m["normals"] = num(m["positions"] @ w[:3, :3].T + w[:3, 3]), num(m["normals"] @ w[:3, :3].T)
    if not mats:
        raise InputError("the bbmodel has no visible cube or mesh")
    clips, titles, more = bbanim.load(src, ver, bone_of, euler, bones, slug, *tolerances)
    warn += more
    files = {"textures/base.png": rgba}
    if any("emissive" in m for m in mats.values()):
        files["textures/emissive.png"] = np.dstack([glow, (glow > 0).any(2)])
    d = {"schemaVersion": 1, "id": asset_id, "unit": "block", "textureSize": [W, H], "bones": bones, "cuboids": cubs,
         "meshes": meshes, "uvs": uvs, "materials": [mats[k] for k in sorted(mats)],
         "sockets": socks, "animations": {k: f"animations/{k}.json" for k in clips}}
    return d, files, warn, clips, titles, ids
