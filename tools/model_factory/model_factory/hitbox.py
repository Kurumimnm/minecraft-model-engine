"""Where a model can be hit: a few boxes that follow its parts through every motion, and the box that walks through doors.

    hitbox.json     {"size": [width, height], "parts": [names], "rest": [six numbers a part], "clips": {name: {"duration", "loop", "frames"}}}

The boxes are worked out here, from the finished asset, so a server needs no skeleton. A part is called like the bone it
follows; a long bone gets several boxes (body, body_2), because the game turns boxes only in quarter turns and a long one
would reach far beyond the model whenever it stands askew. Another form of the body has boxes of its own, which are there
only while it is shown.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from . import animation, asset
from .mathx import quat_to_mat
from .meshpart import skin

MOST, USUAL = 24, 16                        # boxes; the game takes no more than MOST
RATE, FRAMES = 10, 300                      # frames a second and in a clip
THIN = 1 / 16
GONE = 0.02                                 # a bone shrunk below this is not there
CORNERS = np.array([[x, y, z] for x in (-.5, .5) for y in (-.5, .5) for z in (-.5, .5)])


class _Cloud:
    """Points of a model, in small lumps that stay together, each on one bone."""

    def __init__(self, d):
        self.d, self.names = asset.shown(d), [b["id"] for b in d["bones"]]
        at = {n: k for k, n in enumerate(self.names)}
        rest = asset.bone_matrices(self.d)
        cell = max(max((max(c["size"]) for c in d["cuboids"]), default=1.0) / 4, 0.4)
        points, bones = [], []
        for c in d["cuboids"]:
            size, r = np.array(c["size"], float), quat_to_mat(c["rotation"])
            n = np.minimum(np.ceil(size / cell - 1e-6).astype(int).clip(1), 6)
            for i in np.ndindex(*n):
                mid = ((np.array(i) + 0.5) / n - 0.5) * size
                points.append((CORNERS * size / n + mid) @ r.T + c["center"])
                bones.append(at[c["bone"]])
        self.local, self.bone = np.array(points).reshape(-1, 8, 3), np.array(bones, int)
        # a soft mesh: its vertices by the bone that moves them most, eight at a time
        self.soft = []
        for m in d["meshes"]:
            j, w = np.array(m["joints"], int), np.array(m["weights"], float)
            lead = np.array([at[m["bones"][j[v, w[v].argmax()]]] for v in range(len(w))])
            self.soft.append((m, [(b, np.nonzero(lead == b)[0]) for b in np.unique(lead)]))
        self.rest = rest
        self.owner = np.array([*self.bone, *(b for _, g in self.soft for b, _ in g)], int)
        if not len(self.owner):
            raise ValueError("the model has no shape")

    def boxes(self, d=None, pose=None):
        """(lowest, highest) of every lump, and whether it is there."""
        m = asset.bone_matrices(d or self.d, pose)
        mats = np.array([m[n] for n in self.names])
        size = np.cbrt(np.abs(np.linalg.det(mats[:, :3, :3])))
        q = np.einsum("nij,nkj->nki", mats[self.bone][:, :3, :3], self.local) + mats[self.bone][:, None, :3, 3]
        lo, hi = [q.min(1)] if len(q) else [], [q.max(1)] if len(q) else []
        for x, groups in self.soft:
            v = skin(self.d, x, pose or {}, m, self.rest)
            lo.append(np.array([v[g].min(0) for _, g in groups]))
            hi.append(np.array([v[g].max(0) for _, g in groups]))
        return np.concatenate(lo), np.concatenate(hi), size[self.owner] > GONE


def _volume(lo, hi):
    return float(np.prod(np.maximum(hi - lo, THIN)))


def _groups(d, cloud):
    """[(name, lumps)]: one for every bone with something on it, long ones cut, small ones joined to their neighbours."""
    lo, hi, _ = cloud.boxes()
    by = {b["id"]: b for b in d["bones"]}

    def form(n):                            # the hidden bone that carries it: forms are never mixed
        while n is not None:
            if max(by[n]["scale"]) <= 2 * asset.HIDDEN:
                return n
            n = by[n]["parent"]
        return None

    def span(k):
        return lo[k].min(0), hi[k].max(0)

    whole = float((hi.max(0) - lo.min(0)).max())

    def long(a, z):                         # askew, its box would be much larger than itself
        s = np.sort(z - a)
        return s[2] > max(1.6 * s[1], 0.5, 0.25 * whole)

    out = []
    for b in np.unique(cloud.owner):
        todo = [np.nonzero(cloud.owner == b)[0]]
        while todo:
            k = todo.pop()
            a, z = span(k)
            axis = int((z - a).argmax())
            mid = (lo[k, axis] + hi[k, axis]) / 2
            left = mid < (a[axis] + z[axis]) / 2
            if long(a, z) and left.any() and not left.all():
                todo += [k[left], k[~left]]
            else:
                out.append([cloud.names[b], k])
    near = {n: {by[n]["parent"]} for n in by}

    def related(x, y):
        return form(x) == form(y) and (x == y or y in near[x] or x in near[y])

    while len(out) > 1:
        best = None
        for i in range(len(out)):
            for j in range(i + 1, len(out)):
                (x, p), (y, q) = out[i], out[j]
                if form(x) != form(y):
                    continue
                a, b = span(p), span(q)
                both = np.minimum(a[0], b[0]), np.maximum(a[1], b[1])
                one = _volume(*both)
                two = _volume(*a) + _volume(*b)
                tiny = min((a[1] - a[0]).max(), (b[1] - b[0]).max()) < 0.14 * whole
                kin = related(x, y)
                cost = (one - two) * (1 if kin else 3) + (0 if kin else 1e-3)
                if len(out) > USUAL or kin and not (x == y and long(*both)) and (one < 1.1 * two or tiny and one < 2.2 * two):
                    if best is None or cost < best[0]:
                        best = cost, i, j
        if best is None:
            break
        _, i, j = best
        vi, vj = _volume(*span(out[i][1])), _volume(*span(out[j][1]))
        out[i] = [out[i][0] if vi >= vj else out[j][0], np.concatenate([out[i][1], out[j][1]])]
        del out[j]
    order = {n: k for k, n in enumerate(by)}
    out.sort(key=lambda g: (order[g[0]], *np.round(span(g[1])[0][[2, 1, 0]], 3)))
    seen, named = {}, []
    for n, k in out:
        seen[n] = seen.get(n, 0) + 1
        name = n if seen[n] == 1 else f"{n}_{seen[n]}"
        while any(name == m for m, _ in named) or name != n and name in by:
            seen[n] += 1
            name = f"{n}_{seen[n]}"
        named.append((name, k))
    return named[:MOST]


def make(d, clips) -> dict:
    """The content of hitbox.json. clips: {name: clip} as asset.read_clip gives them."""
    cloud = _Cloud(d)
    groups = _groups(d, cloud)

    def frame(pose=None):
        lo, hi, there = cloud.boxes(d, pose)
        row = []
        for _, k in groups:
            s = k[there[k]]
            if len(s):
                a, z = lo[s].min(0), hi[s].max(0)
            else:                           # shrinks to its place instead of jumping somewhere else
                a = z = (lo[k].min(0) + hi[k].max(0)) / 2
            row += [round(float(v), 3) + 0.0 for v in (*a, *z)]
        return row

    lo, hi, there = cloud.boxes(d)
    size = hi - lo
    w = np.where(there, np.prod(np.maximum(size, 1e-3), 1), 0)
    w = w / w.sum() if w.sum() > 0 else np.full(len(w), 1 / len(w))
    mid = (lo + hi) / 2
    # the width of a box that is as spread out as the mass of the model: wings and tails hardly count
    spread = np.sqrt(12 * np.maximum(((mid - w @ mid) ** 2 * w[:, None]).sum(0) + (w[:, None] * size ** 2 / 12).sum(0), 0))
    top = float(hi[there, 1].max()) if there.any() else float(hi[:, 1].max())
    out = {"schemaVersion": 1, "model": d["id"], "size": [round(float(np.clip(min(spread[0], spread[2]), 0.2, 32)), 2), round(float(np.clip(top, 0.2, 64)), 2)],
           "parts": [n for n, _ in groups], "rest": frame(), "clips": {}}
    for n, c in clips.items():
        k = int(np.clip(np.ceil(c["duration"] * RATE), 4, FRAMES))
        frames = [frame(animation.sample(d, {**c, "loop": False}, c["duration"] * i / k)) for i in range(k + 1)]
        if all(f == frames[0] for f in frames):
            frames = frames[:1]
        out["clips"][n] = {"duration": c["duration"], "loop": bool(c["loop"]), "frames": frames}
    return out


def files(root) -> dict:
    """{path below a pack: bytes}: the same file for the server (data) and for the client (assets)."""
    root = Path(root)
    d = asset.read(root)
    x = make(d, {n: asset.read_clip(d, root, n) for n in d["animations"]})
    space, name = d["id"].split(":")
    data = (json.dumps(x, allow_nan=False, separators=(",", ":")) + "\n").encode()
    return {f"{side}/{space}/model_engine/{name}/hitbox.json": data for side in ("assets", "data")}


def add(pack, root):
    """Writes them into a pack."""
    for rel, data in files(root).items():
        p = Path(pack) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
