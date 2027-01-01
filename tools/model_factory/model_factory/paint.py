"""Pixel textures for the cuboids of a design, made from its materials.

Patterns are drawn in the space of the part, not per side, so a grain or a row of bricks runs on across neighbouring
cuboids and around corners. Shades come from a short ramp of real colours: nothing is blurred or blended.
The world lights the model in game, so only what light does not do there is painted: worn edges, dirt in corners.
"""
from __future__ import annotations

import numpy as np
from scipy.spatial import cKDTree

from .bake import FACES, Atlas
from .errors import DesignError
from .mathx import linear_to_srgb, srgb_to_linear

# per axis of the normal: which axes of the part run to the side and up
SIDE, UP = np.array([2, 0, 0]), np.array([1, 2, 1])


def rgb(h):
    return np.array([int(h[k:k + 2], 16) for k in (1, 3, 5)]) / 255


def ramp(m):
    """Shades of a material, dark to light."""
    if "shades" in m:
        return np.array([rgb(c) for c in m["shades"]])
    lin, out = srgb_to_linear(rgb(m["colour"])), []
    for k, tint, far in ((0.36, (0.80, 0.84, 1.12), 0), (0.64, (0.92, 0.95, 1.06), 0), (1.0, (1, 1, 1), 0),
                         (1.28, (1.03, 1.01, 0.94), 0.02), (1.60, (1.05, 1.02, 0.90), 0.06)):
        c = lin * k * np.array(tint)        # shadows lean to blue, lights to yellow
        out.append(linear_to_srgb(c + (1 - np.clip(c, 0, 1)) * far))
    return np.round(np.clip(out, 0, 1) * 255) / 255


def _hash(seed, *ints):
    """Even random numbers 0..1 for whole numbers; the same on every computer."""
    h = np.full(np.broadcast(*ints).shape, (seed * 0x9E3779B1 + 0x85EBCA6B) & 0xFFFFFFFF, np.uint64)
    for v in ints:
        h = ((h ^ (np.asarray(v, np.int64).astype(np.uint64) & np.uint64(0xFFFFFFFF))) * np.uint64(0xC2B2AE3D)) & np.uint64(0xFFFFFFFF)
        h ^= h >> np.uint64(15)
        h = (h * np.uint64(0x27D4EB2F)) & np.uint64(0xFFFFFFFF)
        h ^= h >> np.uint64(13)
    return h.astype(float) / 2 ** 32


def _cloud(seed, p, scale):
    """Soft noise -1..1 over whole-number points (n,3)."""
    q = p / scale
    i = np.floor(q).astype(np.int64)
    f = q - i
    f = f * f * (3 - 2 * f)
    out = np.zeros(len(p))
    for c in np.ndindex(2, 2, 2):
        out += _hash(seed, *(i + c).T) * np.prod(np.where(np.array(c), f, 1 - f), 1)
    return np.clip((out - 0.5) * 2.6, -1, 1)


def _pattern(pat, q, ax, seed, way=0):
    """(-1..1 darker or lighter, mask of texels in the second colour) for whole texel positions q of sides facing ax, in direction
    way (0 or 1) along it."""
    n = len(q)
    u, v = q[np.arange(n), SIDE[ax]], q[np.arange(n), UP[ax]]
    kind, s = pat["type"], pat.get("scale")
    line = np.zeros(n, bool)
    grit = _hash(seed + 1, *q.T, ax) * 2 - 1
    if kind == "speckle":
        return 0.65 * _cloud(seed, q.astype(float), s or 4) + 0.45 * grit, line
    if kind == "brushed":                   # streaks along the up direction
        k = s or 6
        return 0.8 * (_hash(seed, u, np.floor(v / k + _hash(seed + 2, u, ax) * 7), ax) * 2 - 1) + 0.15 * grit, line
    if kind == "grain":
        k = s or 8
        w = _cloud(seed + 3, np.stack([u, v, ax], 1).astype(float) * [1, 0.3, 1], k)
        rings = np.sin((u + 2.5 * w) * 2 * np.pi / (k / 2))
        return 0.6 * rings + 0.3 * grit, line
    if kind in ("bricks", "planks"):
        w, h = ((s or 8), max((s or 8) / 2, 2)) if kind == "bricks" else ((s or 4) * 4, (s or 4))
        row = np.floor(v / h)
        x = u + np.where(row % 2, w / 2, 0) if kind == "bricks" else u + np.floor(_hash(seed, row, ax) * w)
        line = (np.mod(v, h) < 1) | (np.mod(x, w) < 1)
        tone = _hash(seed + 5, np.floor(x / w), row, ax) * 2 - 1
        top = np.mod(v, h) >= h - 1
        return np.where(line, -1.0, 0.45 * tone + 0.25 * grit + 0.35 * top), line
    if kind == "scales":
        k = s or 4
        row = np.floor(v / k)
        x = np.mod(u + np.where(row % 2, k / 2, 0), k) - (k - 1) / 2
        y = np.mod(v, k)
        rim = y + 0.5 < (np.abs(x) / (k / 2)) ** 2 * k * 0.75      # round tips, the row below shows between them
        return np.where(rim, -0.9, -0.1 + 0.9 * y / k) + 0.15 * grit, rim
    if kind == "weave":
        k = s or 2
        over = (np.floor(u / k) + np.floor(v / k)) % 2 == 0
        return np.where(over, 0.45, -0.45) + 0.25 * grit, line
    if kind == "stripes":
        k = s or 4
        line = np.mod(np.floor(v / k), 2) == 1
        return 0.2 * grit, line
    if kind == "facets":                    # every side of a crystal has its own tone; slanted cuts and glints break it up
        k = s or 6
        cut = np.floor((u + 2 * v) / (3 * k))
        tone = 0.75 * (_hash(seed + 7, ax, way) * 2 - 1) + 0.45 * (_hash(seed, cut, ax, way) * 2 - 1)
        return tone + np.where((np.mod(u + 2 * v, 3 * k) < 2) & (_hash(seed + 3, cut, ax, way) > 0.55), 0.6, 0), line
    if kind == "cracks":
        k = s or 9
        w = _cloud(seed, q.astype(float), k)
        z = _cloud(seed + 9, q.astype(float), k * 1.7)
        line = (np.abs(w) < 0.09) & (z > -0.1)
        return np.where(line, -1.0, 0.45 * _cloud(seed + 4, q.astype(float), 4) + 0.3 * grit), line
    return np.zeros(n), line


class Near:
    """Which cuboids are around a cuboid."""

    def __init__(self, pieces):
        self.boxes = [p.box for p in pieces]
        self.reach = np.array([np.linalg.norm(p.size) / 2 for p in pieces])
        self.tree = cKDTree(np.array([p.center for p in pieces]))

    def of(self, i, more):
        far = self.reach[i] + more
        hit = np.array(self.tree.query_ball_point(self.boxes[i].center, far + self.reach.max()), int)
        d = np.linalg.norm(self.tree.data[hit] - self.boxes[i].center, axis=1)
        return [self.boxes[k] for k in np.sort(hit[(d < far + self.reach[hit]) & (hit != i)])]


def _inside(p, boxes):
    out = np.zeros(p.shape[:-1], bool)
    for b in boxes:
        out |= (np.abs((p - b.center) @ b.rot) < b.size / 2 - 1e-6).all(-1)
    return out


_DIRS = np.array([(a * np.cos(t), a * np.sin(t), h) for a, h, n in ((0.5, 0.87, 4), (0.94, 0.34, 8))
                  for t in np.arange(n) * 2 * np.pi / n + 0.3])


def _stamp(a, mats, shape, flip):
    """(rows, columns, rgb, glow, alpha) of a hand-drawn patch on a side of h x w texels."""
    h, w = shape
    rows = a["rows"]
    wide = max(map(len, rows))
    dx, dy = a.get("at", (0, 0))
    x0, y0 = (w - wide) // 2 + dx, (h - len(rows)) // 2 + dy
    for y, row in enumerate(rows):
        for x, c in enumerate(row):
            if c in ". ":
                continue
            if c not in a["key"]:
                raise DesignError(f"paint: the letter '{c}' is not in the key")
            i, j = y0 + y, x0 + x
            if not (0 <= i < h and 0 <= j < w):
                raise DesignError(f"paint does not fit: the side has {w} x {h} texels, the drawing reaches column {j}, row {i}")
            m, _, n = a["key"][c].partition("/")
            r = ramp(mats[m])
            yield i, (w - 1 - j if flip else j), r[int(n) if n else len(r) // 2], mats[m].get("glow", 0), mats[m].get("alpha", 1)


_MIRROR = {"east": "west", "west": "east"}


def paint(pieces, d):
    """[{face: (rgba, glow)}] for every piece."""
    mats, seed = d["materials"], int(d["texture"]["seed"])
    density = {p["id"]: p.get("density", d["texture"]["density"]) for p in d["parts"]}
    number = {m: k for k, m in enumerate(sorted(mats))}
    ramps = {m: ramp(x) for m, x in mats.items()}
    from .primitives import other_side
    near, out = Near(pieces) if pieces else None, []
    top = max((p.center[1] + np.abs(p.rot[1]) @ p.size / 2 for p in pieces), default=1)
    for i, p in enumerate(pieces):
        m, shades = mats[p.material], ramps[p.material]
        k = density.get(p.part) or density[other_side(p.part)]
        px = 1 / k
        around = near.of(i, 3 * px)
        pat, ps = m.get("pattern", {"type": "speckle", "strength": 0.25}), seed * 131 + number[p.material] * 17
        glow = m.get("glow", 0.0)
        worn, dirt = m.get("edges", 0.0 if glow else 0.5), m.get("occlusion", 0.0 if glow else 0.6)
        rec = {}
        for face, (nrm, c, u, v) in FACES.items():
            nrm, c, u, v = (np.array(x, float) for x in (nrm, c, u, v))
            lu, lv = abs(u) @ p.size, abs(v) @ p.size
            w, h = (max(1, int(np.floor(x * k + 0.5))) for x in (lu, lv))
            a, b = (np.arange(w) + 0.5) / w, (np.arange(h) + 0.5) / h
            local = (c * p.size / 2 + a[None, :, None] * (u * p.size) + b[:, None, None] * (v * p.size)).reshape(-1, 3)
            q = local * ([-1, 1, 1] if p.mirrored else [1, 1, 1]) + p.tex - nrm * ([-1, 1, 1] if p.mirrored else 1) * px * 0.5
            ax = int(np.abs(nrm).argmax())
            tone, line = _pattern(pat, np.floor(q * k + 1e-6).astype(np.int64), np.full(len(q), ax), ps, int((nrm[ax] * (-1 if p.mirrored and ax == 0 else 1)) > 0))
            level = 0.5 + 0.38 * pat.get("strength", 0.5) * tone
            at = p.center + local @ p.rot.T
            n3, u3, v3 = p.rot @ nrm, p.rot @ u, p.rot @ v
            level += 0.10 * (at[:, 1] / max(top, 1e-6) - 0.5)
            if worn and min(w, h) >= 3:
                edge = np.zeros(len(local))
                gx, gy = np.meshgrid(np.arange(w), np.arange(h))
                for mask, way in ((gx == 0, -u3), (gx == w - 1, u3), (gy == 0, -v3), (gy == h - 1, v3)):
                    s = mask.ravel()
                    beyond = at[s] + way * px
                    free = ~(_inside(beyond - n3 * px * 0.5, around) | _inside(beyond + n3 * px * 0.5, around))
                    lit = 1.0 if way[1] > -0.5 else -0.7        # the lower edge lies in shade
                    edge[s] = np.where(free & (np.abs(edge[s]) < abs(lit)), lit, edge[s])
                level += 0.42 * worn * edge
            if dirt and around:
                r = np.stack([u3, v3, n3])
                rays = _DIRS @ r
                start = at + n3 * px * 0.3
                hit = np.zeros(len(at))
                for far, weight in ((1.0, 0.6), (2.6, 0.4)):
                    hit += weight * _inside(start[:, None] + rays[None] * far * px, around).mean(1)
                level -= 0.9 * dirt * hit
            if glow:                        # brightest in the middle
                e = np.minimum(np.minimum(a, 1 - a)[None, :] * lu, np.minimum(b, 1 - b)[:, None] * lv).ravel() / max(min(lu, lv) / 2, 1e-9)
                level += 0.22 * (e - 0.4)
            idx = np.clip(np.floor(level * len(shades)).astype(int), 0, len(shades) - 1)
            col = shades[idx]
            if "colour" in pat:
                col = np.where(line[:, None], rgb(pat["colour"]), col)
            rgba = np.c_[col, np.full(len(col), m.get("alpha", 1.0))].reshape(h, w, 4)
            shine = col.reshape(h, w, 3) * glow
            for s in p.paint:
                if s["face"] == (_MIRROR.get(face, face) if p.mirrored else face):
                    for y, x, c3, g, al in _stamp(s, mats, (h, w), p.mirrored):
                        rgba[y, x], shine[y, x] = [*c3, al], c3 * g
            rec[face] = rgba, shine
        out.append(rec)
    return out


def atlas(images, d):
    """(rgba, glow, [{face: [u0, v0, u1, v1]}])"""
    a = Atlas(1, d["texture"]["max_size"])
    slots = [{f: a.add(*x) for f, x in rec.items()} for rec in images]
    if not a.items:
        return np.zeros((16, 16, 4)), np.zeros((16, 16, 3)), []
    rgba, glow, rects = a.pack()
    return rgba, glow, [{f: rects[k] for f, k in rec.items()} for rec in slots]


def tile(name, d, size=64):
    """A repeating square of a material, for shapes Blender models: (rgba, glow)."""
    m = d["materials"][name]
    shades, pat = ramp(m), m.get("pattern", {"type": "speckle", "strength": 0.25})
    gy, gx = np.mgrid[0:size, 0:size]
    q = np.stack([gx.ravel(), size - 1 - gy.ravel(), np.zeros(size * size, int)], 1)
    seed = int(d["texture"]["seed"]) * 131 + sorted(d["materials"]).index(name) * 17
    tone, line = _pattern(pat, q, np.full(len(q), 2), seed)
    col = shades[np.clip(np.floor((0.5 + 0.38 * pat.get("strength", 0.5) * tone) * len(shades)).astype(int), 0, len(shades) - 1)]
    if "colour" in pat:
        col = np.where(line[:, None], rgb(pat["colour"]), col)
    return np.c_[col, np.full(len(col), m.get("alpha", 1.0))].reshape(size, size, 4), (col * m.get("glow", 0.0)).reshape(size, size, 3)
