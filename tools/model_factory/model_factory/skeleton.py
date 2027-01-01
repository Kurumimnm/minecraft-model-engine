"""A skeleton for models that come without one: reading a rig, and deciding which bone carries which face.

`autorig` suggests a rig; a person may correct it; `Skeleton` checks it; `attach` puts it into a Prototype, as if the
file had been delivered with bones. From there on nothing in the conversion knows the difference.

The surface follows the bone that is nearest through the inside of the model, measured from the line pivot-tail less
the thickness around it, so a hanging arm does not stick to the trunk it nearly touches.
"""
from __future__ import annotations

import fnmatch
import json
import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import yaml
from jsonschema import Draft202012Validator
from PIL import Image, ImageDraw
from scipy import ndimage
from scipy.sparse import coo_matrix, csr_matrix
from scipy.sparse.csgraph import connected_components, dijkstra

from . import animation, asset, primitives, source
from . import geometry as geo
from .errors import ConfigError
from .mathx import mat_to_quat
from .render import Frame, Soup, render

log = logging.getLogger("model_factory")
LIMIT = 60_000              # cells of the search grid
WHOLE = 0.15                # a loose piece with less than this elsewhere is not cut
COLOURS = [(230, 92, 80), (82, 156, 232), (104, 196, 96), (240, 184, 60), (170, 112, 224), (64, 200, 196),
           (240, 130, 180), (160, 168, 60), (120, 130, 240), (232, 140, 60), (90, 200, 150), (200, 90, 150)]


# ---------------------------------------------------------------- the file

@dataclass
class Skeleton:
    bones: list             # [{id, parent, pivot, line (n,3), carries, cut}], parents first
    sockets: list           # [{id, bone, at, rotation}]
    assign: list
    rigid: list
    blend: float
    size: np.ndarray | None
    replace: bool
    template: str

    def index(self):
        return {b["id"]: i for i, b in enumerate(self.bones)}


def read(path) -> dict:
    try:
        d = yaml.safe_load(Path(path).read_text("utf-8"))
    except (OSError, UnicodeDecodeError) as e:
        raise ConfigError(f"cannot read rig: {e}") from e
    except yaml.YAMLError as e:
        raise ConfigError(f"rig is not valid YAML: {e}") from e
    parse(d)
    return d


def parse(d) -> Skeleton:
    """Checks everything that does not need the model."""
    if not isinstance(d, dict):
        raise ConfigError("a rig must be a mapping")
    if d.get("schemaVersion") != 1:
        raise ConfigError(f"unknown rig schemaVersion {d.get('schemaVersion')!r}; this tool reads version 1")
    errs = [f"rig {'/'.join(map(str, e.absolute_path)) or '(top)'}: {e.message}"
            for e in Draft202012Validator(asset.schema("rig")).iter_errors(d)]
    if errs:
        raise ConfigError("; ".join(errs[:12]))
    d = json.loads(json.dumps(d))
    if not all(np.isfinite(x).all() for b in d["bones"] for x in (b["pivot"], b.get("tail", [0]))):
        raise ConfigError("rig: every place must be a usable number")
    bones = {}

    def put(b, name, parent, flip):
        if name in bones:
            raise ConfigError(f"rig: bone '{name}' is made twice")
        if name.startswith("socket_"):
            raise ConfigError(f"rig: '{name}': names of bones cannot start with 'socket_'")
        line = np.array([b["pivot"], *b.get("via", []), *([b["tail"]] if "tail" in b else [])], float)
        line = line * [-1, 1, 1] if flip else line
        bones[name] = {"id": name, "parent": parent, "pivot": line[0], "line": line, "carries": b.get("carries", True),
                       "cut": np.array(b["cut"], float) * ([-1, 1, 1] if flip else 1) if np.any(b.get("cut", 0)) else None}

    both = {b["id"]: other(b["id"], "bone") for b in d["bones"] if b.get("mirror")}
    for b in d["bones"]:
        put(b, b["id"], b.get("parent"), False)
        if b["id"] in both:
            put(b, both[b["id"]], both.get(b.get("parent"), b.get("parent")), True)
    order, todo = [], list(bones.values())
    for b in todo:
        if b["parent"] is not None and b["parent"] not in bones:
            raise ConfigError(f"rig: bone '{b['id']}': unknown parent '{b['parent']}'")
    while todo:
        done = {b["id"] for b in order}
        ready = [b for b in todo if b["parent"] is None or b["parent"] in done]
        if not ready:
            raise ConfigError(f"rig: bones are each other's parent: {', '.join(b['id'] for b in todo)}")
        order += ready
        todo = [b for b in todo if b not in ready]
    if not any(b["carries"] for b in order):
        raise ConfigError("rig: no bone carries anything")
    hooks = []
    for s in d.get("sockets", []):
        hooks.append({"id": s["id"], "bone": s["bone"], "at": np.array(s["at"], float), "rotation": s.get("rotation", [0, 0, 0])})
        if s.get("mirror"):
            r = s.get("rotation", [0, 0, 0])
            hooks.append({"id": other(s["id"], "socket"), "bone": both.get(s["bone"], s["bone"]),
                          "at": np.array(s["at"], float) * [-1, 1, 1], "rotation": [r[0], -r[1], -r[2]]})
    for what, items in (("socket", hooks), ("assign", d.get("assign", []))):
        for x in items:
            if x["bone"] not in bones:
                raise ConfigError(f"rig: {what} {x.get('id', '')}: unknown bone '{x['bone']}'")
    if len({s["id"] for s in hooks}) != len(hooks):
        raise ConfigError("rig: two sockets have the same id")
    return Skeleton(order, hooks, d.get("assign", []), d.get("rigid", []), float(d.get("blend", 1.0)),
                    np.array(d["size"], float) if "size" in d else None, d.get("replace", False), d.get("template", "custom"))


def other(name, what):
    o = primitives.other_side(name)
    if o is None:
        raise ConfigError(f"rig: {what} '{name}' cannot be mirrored: its id needs a token l, r, left or right")
    return o


# ---------------------------------------------------------------- the inside of a model as a graph

class Inside:
    """The solid cells of a model, joined to their neighbours; loose pieces are linked where they are closest."""

    def __init__(self, proto, hollow=True):
        """hollow=False: a cage or a shell counts as if it were full, which is how its limbs should see it."""
        solid, lo, c = proto.occupancy
        if not hollow:
            shut = np.zeros(solid.shape, int)       # directions in which something lies on both sides
            for ax in range(3):
                shut += np.maximum.accumulate(solid, ax) & np.flip(np.maximum.accumulate(np.flip(solid, ax), ax), ax)
            solid = solid | (shut >= 2)
        if not solid.any():                     # nothing but thin sheets
            solid = np.zeros_like(solid)
            p = geo.Surface(proto.tri, c).points
            solid[tuple(np.clip(((p - lo) / c).astype(int), 0, np.array(solid.shape) - 1).T)] = True
        f = 1
        while solid.sum() / f ** 3 > LIMIT:
            f += 1
        if f > 1:
            pad = [(0, -n % f) for n in solid.shape]
            s = np.pad(solid, pad)
            s = s.reshape(s.shape[0] // f, f, s.shape[1] // f, f, s.shape[2] // f, f).mean((1, 3, 5))
            solid, c = s >= 0.4, c * f
        self.solid, self.lo, self.cell, self.floor = solid, lo, c, float(proto.tri[..., 1].min())
        self.at = np.argwhere(solid)
        self.place = lo + (self.at + 0.5) * c
        self.number = np.full(solid.shape, -1)
        self.number[solid] = np.arange(len(self.at))
        self.near = ndimage.distance_transform_edt(~solid, return_distances=False, return_indices=True)
        self.radius = (ndimage.distance_transform_edt(np.pad(solid, 1))[1:-1, 1:-1, 1:-1][solid] - 0.5) * c
        self._edges()

    def _edges(self):
        a, b, w = [], [], []
        pad = np.pad(self.number, 1, constant_values=-1)
        mid = self.at + 1
        for d in np.argwhere(np.ones((3, 3, 3))) - 1:
            if tuple(d) <= (0, 0, 0):
                continue
            n = pad[tuple((mid + d).T)]
            ok = n >= 0
            a.append(np.flatnonzero(ok))
            b.append(n[ok])
            w.append(np.full(ok.sum(), float(np.linalg.norm(d)) * self.cell))
        a, b, w = map(np.concatenate, (a, b, w))
        k, lab = connected_components(coo_matrix((np.ones(len(a)), (a, b)), (len(self.at),) * 2), False)
        self.loose = k
        sizes = np.bincount(lab)
        joined = lab == sizes.argmax()
        links = []
        while not joined.all() and len(links) < 400:        # always the closest piece next
            mask = np.ones(self.solid.shape, bool)
            mask[tuple(self.at[joined].T)] = False
            dist, ix = ndimage.distance_transform_edt(mask, return_indices=True)
            rest = np.flatnonzero(~joined)
            far = dist[tuple(self.at[rest].T)]
            i = rest[far.argmin()]
            j = self.number[tuple(ix[(slice(None), *self.at[i])])]
            links.append((i, j, 1.5 * far.min() * self.cell))
            joined |= lab == lab[i]
        if links:
            i, j, d = zip(*links)
            a, b, w = np.r_[a, i], np.r_[b, j], np.r_[w, d]
        self.a, self.b, self.w = a.astype(int), b.astype(int), w
        self.graph = self.weighted(w)

    def weighted(self, w):
        n = len(self.at)
        return csr_matrix((np.r_[w, w], (np.r_[self.a, self.b], np.r_[self.b, self.a])), (n, n))

    def find(self, p):
        """Number of the solid cell nearest to each point."""
        ix = np.clip(np.floor((np.asarray(p, float) - self.lo) / self.cell).astype(int), 0, np.array(self.solid.shape) - 1)
        return self.number[tuple(self.near[(slice(None), *ix.T)])]

    def reach(self, line, extra=0.0):
        """Way from a line to every cell, less the thickness around the line."""
        p = [line[:1]]
        for x, y in zip(line, line[1:]):
            n = max(int(np.ceil(np.linalg.norm(y - x) / self.cell)), 1)
            p.append(x + (y - x) * np.arange(1, n + 1)[:, None] / n)
        seed = np.unique(self.find(np.vstack(p)))
        r, top, n = self.radius[seed], self.radius[seed].max(), len(self.at)
        g = self.graph
        # one more node, tied to every seed: the thicker the place, the shorter the tie
        whole = csr_matrix((np.r_[g.data, top - r + 1e-9], np.r_[g.indices, seed], np.r_[g.indptr, g.nnz + len(seed)]), (n + 1, n + 1))
        return dijkstra(whole, True, n)[:n] - top + extra


# ---------------------------------------------------------------- surface to bones

def costs(inside, sk):
    """[bone, cell]: how far every cell is from every bone. A joint is exactly as far from both of its bones."""
    out, ix = np.full((len(sk.bones), len(inside.at)), np.inf), sk.index()
    for i, b in enumerate(sk.bones):
        if not b["carries"]:
            continue
        out[i] = inside.reach(b["line"])
        p = b["parent"]
        while p is not None and not sk.bones[ix[p]]["carries"]:
            p = sk.bones[ix[p]]["parent"]
        if p is not None:
            j = int(inside.find(b["pivot"][None])[0])
            out[i] += max(out[ix[p], j] - out[i, j], 0)
    return out


def _samples(line, n=12):
    d = np.r_[0, np.cumsum(np.linalg.norm(np.diff(line, axis=0), axis=1))]
    return np.array([[np.interp(x * d[-1], d, line[:, k]) for k in range(3)] for x in np.linspace(0, 1, n)])


def claims(inside, sk):
    """{bone: cells beyond the straight cut at its joint}, for every bone whose cut separates it cleanly."""
    ix, out = sk.index(), {}
    line = [_samples(b["line"]) for b in sk.bones]
    for i, b in enumerate(sk.bones):
        p = b["parent"]
        while p is not None and not sk.bones[ix[p]]["carries"]:
            p = sk.bones[ix[p]]["parent"]
        if p is None or not b["carries"] or len(b["line"]) < 2:
            continue
        n = b["cut"]
        if n is None:                           # halfway between where the parent ends and this one goes
            a, c = line[i][4] - line[i][0], b["pivot"] - line[ix[p]][-5]
            n = a / max(np.linalg.norm(a), 1e-9) + 0.5 * c / max(np.linalg.norm(c), 1e-9)
            if np.linalg.norm(n) < 0.3:
                continue
            n = n / np.linalg.norm(n)
            if np.abs(n).max() > 0.9:           # nearly straight: cuboids look best cut straight
                n = np.eye(3)[np.abs(n).argmax()] * np.sign(n[np.abs(n).argmax()])
        n = n / np.linalg.norm(n)
        on = (inside.place - b["pivot"]) @ n > 0
        e = on[inside.a] & on[inside.b]
        _, lab = connected_components(coo_matrix((np.ones(e.sum()), (inside.a[e], inside.b[e])), (len(on),) * 2), False)
        mine = inside.find(line[i][3:])
        mine = mine[on[mine]]
        if not len(mine):
            continue
        cells = on & np.isin(lab, np.unique(lab[mine]))
        below = {b["id"]}
        for c in sk.bones:
            if c["parent"] in below:
                below.add(c["id"])
        # a cut that also catches the middle of something else is no clean cut
        if any(cells[inside.find(line[j][3:-3])].any() for j, c in enumerate(sk.bones) if c["id"] not in below and c["carries"]):
            continue
        out[i] = cells
    return out


def share_out(inside, sk, cost):
    """The bone of every cell: straight cuts where they are clean, the nearest bone elsewhere."""
    c, ix = cost.copy(), sk.index()
    for i, cells in claims(inside, sk).items():
        c[i, ~cells] = np.inf
        p = sk.bones[i]["parent"]
        while p is not None:
            c[ix[p], cells] = np.inf
            p = sk.bones[ix[p]]["parent"]
    lost = ~np.isfinite(c).any(0)
    c[:, lost] = cost[:, lost]
    return c.argmin(0)


def _fit_size(sk, proto):
    size = np.ptp(proto.tri, (0, 1))
    if sk.size is None:
        return
    k = size / np.maximum(sk.size, 1e-9)
    big = sk.size > sk.size.max() * 0.05
    s = float(np.median(k[big]))
    if np.abs(k[big] / s - 1).max() > 0.02:
        raise ConfigError(f"the rig was made for a model of {asset.num(sk.size, 3)} blocks, this one is {asset.num(size, 3)}; "
                          "make the rig again, or remove 'size' if it really fits")
    if abs(s - 1) > 1e-3:
        for b in sk.bones:
            b["pivot"], b["line"] = b["pivot"] * s, b["line"] * s
        for h in sk.sockets:
            h["at"] = h["at"] * s
        sk.assign = [{**a, "box": (np.array(a["box"]) * s).tolist()} if "box" in a else a for a in sk.assign]
        log.info("the rig was scaled by %.3f to fit this model", s)


def _match(a, proto):
    m = proto.mesh
    ok = np.ones(len(m.faces), bool)

    def names(all_, ix, pats):
        return np.array([any(fnmatch.fnmatchcase(n, p) for p in pats) for n in all_] or [False])[ix]

    if "nodes" in a:
        ok &= names(m.node_names, m.face_node, a["nodes"])
    if "materials" in a:
        ok &= names([x.name for x in m.materials], m.face_material, a["materials"])
    if "components" in a:
        ok &= np.isin(proto.component, a["components"])
    if "box" in a:
        lo, hi = np.sort(np.array(a["box"], float), 0)
        c = m.tri.mean(1)
        ok &= ((c >= lo) & (c <= hi)).all(1)
    return ok


def _cut(proto, which, label, step):
    """Splits long triangles of these faces where the bone changes along their edges. Both sides of an edge agree."""
    m = proto.mesh
    for _ in range(12):
        v, f = m.vertices, m.faces
        on = np.flatnonzero(which)
        e = np.stack([f[on][:, [0, 1]], f[on][:, [1, 2]], f[on][:, [2, 0]]], 1)          # face, side, two ends
        p, q = v[e[..., 0]], v[e[..., 1]]
        long = np.linalg.norm(p - q, axis=2) > step
        lab = np.stack([label(p + (q - p) * s) for s in (0.01, .25, .5, .75, .99)], -1)
        half = long & (lab != lab[..., :1]).any(-1)
        if not half.any():
            return
        keys, back = np.unique(np.sort(e[half], 1), axis=0, return_inverse=True)
        mid = np.full(half.shape, -1)
        mid[half] = len(v) + back.reshape(-1)
        m.vertices = np.vstack([v, v[keys].mean(1)])
        for k in ("joints", "weights"):
            a = getattr(m, k)
            setattr(m, k, np.vstack([a, a[keys[:, 0]]]))
        new, own, bary = [], [], []
        eye = np.eye(3)
        for i in np.flatnonzero(half.any(1)):
            t, h = f[on[i]], half[i]
            pts, ids = [*eye, *[(eye[k] + eye[(k + 1) % 3]) / 2 for k in range(3)]], [*t, *mid[i]]
            n = int(h.sum())
            if n == 3:
                tris = [(0, 3, 5), (3, 1, 4), (5, 4, 2), (3, 4, 5)]
            elif n == 1:
                k = int(np.flatnonzero(h)[0])
                tris = [(k, 3 + k, (k + 2) % 3), (3 + k, (k + 1) % 3, (k + 2) % 3)]
            else:
                k = int(np.flatnonzero(~h)[0])      # the whole side runs from k to k+1
                a, b, c, ab, bc = k, (k + 1) % 3, (k + 2) % 3, 3 + (k + 1) % 3, 3 + (k + 2) % 3
                tris = [(c, bc, ab), (a, b, ab), (a, ab, bc)]
            for t3 in tris:
                new.append([ids[x] for x in t3])
                bary.append([pts[x] for x in t3])
                own.append(on[i])
        gone = on[half.any(1)]
        keep = np.ones(len(f), bool)
        keep[gone] = False
        own, bary = np.array(own), np.array(bary)
        m.uvs = np.concatenate([m.uvs[keep], np.einsum("tcb,tbk->tck", bary, m.uvs[own])])
        m.colors = np.concatenate([m.colors[keep], np.einsum("tcb,tbk->tck", bary, m.colors[own])])
        m.faces = np.concatenate([f[keep], np.array(new)])
        for k in ("face_material", "face_node", "face_bone"):
            a = getattr(m, k)
            setattr(m, k, np.concatenate([a[keep], a[own]]))
        for k in ("component", "sheet"):
            a = getattr(proto, k)
            setattr(proto, k, np.concatenate([a[keep], a[own]]))
        which = np.concatenate([which[keep], which[own]])
        if len(m.faces) > source.MAX_FACES:
            raise ConfigError("cutting the surface at the joints makes too many triangles; use fewer bones")


def attach(proto, d, exact=()):
    """Gives the model the bones of a rig. exact: names of objects whose connected pieces always stay whole."""
    sk, m = parse(d), proto.mesh
    clips = m.rig.clips if m.rig else []
    if clips and not sk.replace:
        raise ConfigError("this model already has bones with clips. A rig would replace them; write 'replace: true' into it to do that")
    _fit_size(sk, proto)
    proto.tri = m.tri
    inside = Inside(proto)
    cost = costs(inside, sk)
    best = share_out(inside, sk, cost)

    def label(p):
        return best[inside.find(p.reshape(-1, 3))].reshape(p.shape[:-1])

    whole = np.zeros(len(m.faces), bool)
    for pats in (sk.rigid, exact):
        if pats:
            whole |= _match({"nodes": list(pats)}, proto)

    def under(points):
        """Places on faces, [face, n, 3], moved a little into the model: the surface itself belongs to no cell."""
        return points - geo.normals(m.tri)[0][:, None] * inside.cell * 0.6

    first = label(under(m.tri.mean(1)[:, None]))[:, 0]
    area = geo.normals(m.tri)[1]
    n = len(sk.bones)
    k = int(proto.component.max()) + 1
    # large faces count where their surface is, not only where their middle is
    b3 = np.array([[1, 1, 1], [4, 1, 1], [1, 4, 1], [1, 1, 4]]) / np.array([3, 6, 6, 6])[:, None]
    lab = label(under(np.einsum("sb,fbk->fsk", b3, m.tri)))
    share = np.zeros((k, n))
    np.add.at(share, (np.repeat(proto.component, 4), lab.reshape(-1)), np.repeat(area, 4) / 4)
    share /= np.maximum(share.sum(1, keepdims=True), 1e-300)
    rigid = (share.max(1) >= 1 - WHOLE) | (np.bincount(proto.component, whole, k) > 0)
    if not rigid.all():
        _cut(proto, ~rigid[proto.component], label, inside.cell * 1.5)
        proto.tri = m.tri
        first = label(under(m.tri.mean(1)[:, None]))[:, 0]
    bone = np.where(rigid[proto.component], share.argmax(1)[proto.component], first)
    bone = _tidy(proto, bone, ~rigid[proto.component])
    told, ix = np.zeros(len(bone), bool), sk.index()
    for a in sk.assign:
        ok = _match(a, proto)
        if not ok.any():
            m.warnings.append(f"rig: nothing matches the correction for bone '{a['bone']}'")
        bone[ok], told[ok] = ix[a["bone"]], True
    _weights(m, sk, inside, cost, bone, told | rigid[proto.component])
    m.face_bone = bone
    hooks = _old_sockets(proto, sk, label) + sk.sockets
    m.bones = []
    for b in sk.bones:
        a = np.eye(4)
        a[:3, 3] = b["pivot"]
        m.bones.append(source.Bone(b["id"], ix[b["parent"]] if b["parent"] else -1, a))
    rest = [{"translation": b["pivot"] - (sk.bones[ix[b["parent"]]]["pivot"] if b["parent"] else 0),
             "rotation": np.array([0, 0, 0, 1.0]), "scale": np.ones(3)} for b in sk.bones]
    for h in hooks:
        rest.append({"translation": h["at"] - sk.bones[ix[h["bone"]]]["pivot"],
                     "rotation": mat_to_quat(primitives.euler(h["rotation"])), "scale": np.ones(3)})
    m.rig = animation.Rig([b["id"] for b in sk.bones] + ["socket_" + h["id"] for h in hooks],
                          [b.parent for b in m.bones] + [ix[h["bone"]] for h in hooks], rest, list(range(n)),
                          live=set(range(n + len(hooks))))
    if clips:
        m.warnings.append(f"the rig replaced the bones of the file; its clips {', '.join(c for c, _ in clips)} are gone")
        m.clips = []
    empty = [b["id"] for i, b in enumerate(sk.bones) if b["carries"] and not (bone == i).any()]
    if empty:
        m.warnings.append(f"rig: no surface lies at the bones {', '.join(empty)}")
    return sk


def _tidy(proto, bone, free):
    """Splinters along a cut join the bone they touch most."""
    m = proto.mesh
    w = geo.weld(m.vertices, m.faces, max(float(np.ptp(m.tri, (0, 1)).max()) * 1e-6, 1e-9))
    n, f = int(w.max()) + 1, len(w)
    e = np.sort(np.stack([w[:, [0, 1]], w[:, [1, 2]], w[:, [2, 0]]], 1).reshape(-1, 2), 1)
    key, own = e[:, 0] * n + e[:, 1], np.repeat(np.arange(f), 3)
    o = np.argsort(key, kind="stable")
    same = np.flatnonzero(key[o][1:] == key[o][:-1])
    a, b = own[o][same], own[o][same + 1]
    area = geo.normals(m.tri)[1]
    for _ in range(4):
        inside = bone[a] == bone[b]
        _, patch = connected_components(coo_matrix((np.ones(inside.sum()), (a[inside], b[inside])), (f, f)), False)
        big = np.bincount(patch, area)
        most = np.zeros(int(bone.max()) + 1)
        np.maximum.at(most, bone[np.unique(patch, return_index=True)[1]], big)
        small = (big[patch] < 0.05 * most[bone]) & free
        seam = np.flatnonzero(~inside & (small[a] ^ small[b]))
        if not len(seam):
            break
        votes = {}
        for s in seam:
            x, y = (a[s], b[s]) if small[a[s]] else (b[s], a[s])
            v = votes.setdefault(int(patch[x]), {})
            v[int(bone[y])] = v.get(int(bone[y]), 0) + 1
        to = np.arange(len(big)) * 0 - 1
        for p, v in votes.items():
            to[p] = max(sorted(v), key=v.get)
        bone = np.where(to[patch] >= 0, to[patch], bone)
    return bone


def _weights(m, sk, inside, cost, bone, hard):
    """For parts that stay a mesh: near a joint the surface follows both bones."""
    nv, n, ix = len(m.vertices), len(sk.bones), sk.index()
    kin = np.zeros((n, n), bool)
    for b in sk.bones:
        if b["parent"]:
            kin[ix[b["id"]], ix[b["parent"]]] = kin[ix[b["parent"]], ix[b["id"]]] = True
    own = np.zeros(nv, int)
    own[m.faces.reshape(-1)] = np.repeat(bone, 3)
    fixed = np.zeros(nv, bool)
    fixed[m.faces[hard].reshape(-1)] = True
    cell = inside.find(m.vertices)
    away = np.where(kin[own], cost[:, cell].T, np.inf)
    two = away.argmin(1)
    gap = away[np.arange(nv), two] - cost[own, cell]
    r = inside.radius[inside.find(np.array([b["pivot"] for b in sk.bones]))]
    joint = np.array([[r[i] if sk.bones[i]["parent"] == sk.bones[j]["id"] else r[j] for j in range(n)] for i in range(n)])
    with np.errstate(invalid="ignore"):
        s = np.clip(gap / np.maximum(1.5 * sk.blend * joint[own, two], 1e-9), 0, 1)
    s = np.where(np.isfinite(gap) & ~fixed, s, 1)
    a = 0.5 + 0.5 * s * s * (3 - 2 * s)
    m.joints, m.weights = np.zeros((nv, 4), int), np.zeros((nv, 4))
    m.joints[:, 0], m.joints[:, 1] = own, np.where(a < 1, two, 0)
    m.weights[:, 0], m.weights[:, 1] = a, 1 - a


def _old_sockets(proto, sk, label):
    """Attachment points the file already has, now on the bone around them."""
    r, have, out = proto.mesh.rig, {s["id"] for s in sk.sockets}, []
    for n in sorted(r.live) if r else ():
        name = r.names[n]
        if name.startswith(("socket_", "socket.")) and name[7:] not in have:
            p = (r.matrix @ r.world(n))[:3, 3]
            out.append({"id": name[7:], "bone": sk.bones[int(label(p[None])[0])]["id"], "at": p, "rotation": [0, 0, 0]})
    return out


# ---------------------------------------------------------------- a picture to check

def picture(proto, sk, path, size=560):
    """The model coloured by bone, with the skeleton on top, from four sides."""
    ix, parts = sk.index(), []
    frame = Frame.around(proto.tri.reshape(-1, 3))
    rgb = np.array([COLOURS[i % len(COLOURS)] for i in range(len(sk.bones))]) / 255
    plain = Soup(proto.tri, lambda f, b: (np.c_[rgb[proto.mesh.face_bone[f]], np.ones(len(f))], np.zeros((len(f), 3))))
    from .render import _camera
    for view in ("front", "right", "top", "perspective"):
        im = Image.fromarray(np.round(np.clip(render(plain, view, frame, size)[0], 0, 1) * 215 + 20).astype(np.uint8))
        draw, cam = ImageDraw.Draw(im), _camera(view)

        def dot(p, view=view, cam=cam):
            q = (np.asarray(p) - frame.center) @ cam.T
            k = 1 / frame.radius
            if view == "perspective":
                f = 1 / np.tan(np.radians(16))
                k = f / (q[2] + frame.radius * f * 1.08)
            return (q[0] * k + 1) * size / 2 - 0.5, (1 - q[1] * k) * size / 2 - 0.5

        for i, b in enumerate(sk.bones):
            pts = [dot(p) for p in b["line"]]
            if b["parent"]:
                draw.line([dot(sk.bones[ix[b["parent"]]]["pivot"]), pts[0]], fill=(30, 30, 30), width=1)
            if len(pts) > 1:
                draw.line(pts, fill=(255, 255, 255), width=4)
                draw.line(pts, fill=tuple(int(c * 160) for c in rgb[i]), width=2)
        for i, b in enumerate(sk.bones):
            x, y = dot(b["pivot"])
            draw.ellipse([x - 4, y - 4, x + 4, y + 4], fill=(255, 255, 255), outline=(20, 20, 20))
            o = primitives.other_side(b["id"])
            if view in ("front", "right") and (o not in ix or ix[o] > i):    # one name for both sides
                draw.text((x + 6, y - 5), b["id"], fill=(0, 0, 0), stroke_width=2, stroke_fill=(255, 255, 255))
        for s in sk.sockets:
            x, y = dot(s["at"])
            draw.line([x - 5, y, x + 5, y], fill=(255, 0, 160), width=2)
            draw.line([x, y - 5, x, y + 5], fill=(255, 0, 160), width=2)
        draw.text((8, 6), view, fill=(255, 255, 255), stroke_width=1, stroke_fill=(0, 0, 0))
        parts.append(np.asarray(im))
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(np.concatenate([np.concatenate(parts[:2], 1), np.concatenate(parts[2:], 1)])).save(path)
