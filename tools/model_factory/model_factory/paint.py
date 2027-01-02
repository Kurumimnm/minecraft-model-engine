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
            yield i, (w - 1 - j if flip else j), *_named(a["key"][c], mats)


_MIRROR = {"east": "west", "west": "east"}
_AROUND = ("north", "south", "east", "west")


def texels(path):
    """RGBA 0..1 of a texture that is used as it is."""
    from . import reference
    img = reference.load(path)
    if max(img.shape[:2]) > 4096:
        raise DesignError(f"{path.name} is larger than 4096 texels")
    return img


def _named(ref, mats):
    """(rgb, glow, alpha) of 'material' or 'material/shade'."""
    m, _, n = ref.partition("/")
    r = ramp(mats[m])
    return r[min(int(n), len(r) - 1) if n else len(r) // 2], mats[m].get("glow", 0.0), mats[m].get("alpha", 1.0)


def _trim(t, mats, h, w, flip):
    """[(mask of h x w, rgb, glow, alpha)] of one repeating ornament. Nothing where it does not fit."""
    inset, kind = t.get("inset", 0), t["type"]
    gy, gx = np.mgrid[0:h, 0:w]
    rim = np.minimum(np.minimum(gx, w - 1 - gx), np.minimum(gy, h - 1 - gy))
    if kind == "motif":
        rows, out = t["rows"], []
        tall, wide, gap = len(rows), max(map(len, rows)), t.get("spacing")
        nx, ny = ((1 if x <= y else 0) if gap is None else (y + gap) // (x + gap) for x, y in ((wide, w - 2 * inset), (tall, h - 2 * inset)))
        if nx < 1 or ny < 1:
            return []
        gap = gap or 0
        x0, y0 = (w - nx * (wide + gap) + gap) // 2, (h - ny * (tall + gap) + gap) // 2
        for c in dict.fromkeys("".join(rows)):
            if c in ". ":
                continue
            one = np.array([[x == c for x in r.ljust(wide, ".")] for r in rows])
            mask = np.zeros((h, w), bool)
            for a in range(ny):
                for b in range(nx):
                    mask[y0 + a * (tall + gap):y0 + a * (tall + gap) + tall, x0 + b * (wide + gap):x0 + b * (wide + gap) + wide] |= one
            out.append((mask[:, ::-1] if flip else mask, *_named(t["key"][c], mats)))
        return out
    width = t.get("width", 1)
    if kind == "border":
        if min(h, w) < 2 * (inset + width) + 1:
            return []
        mask = (rim >= inset) & (rim < inset + width)
    elif kind == "bands":
        step, room = t.get("spacing", 4 * width), h - 2 * inset
        n = (room - width) // step + 1 if room > width else 0
        if n < 1:
            return []
        y0 = (h - ((n - 1) * step + width)) // 2
        mask = (gy >= y0) & (gy < y0 + n * step) & ((gy - y0) % step < width)
    else:                                   # rivets: in the corners, and evenly between them
        if min(h, w) < 2 * (inset + width) + 1:
            return []

        def along(n):
            span, step = n - 2 * inset - width, t.get("spacing", 6)
            k = max(1, round(span / step))
            at = np.floor(np.arange(k + 1) * span / k + 0.5).astype(int) + inset
            return np.isin(np.arange(n), (at[:, None] + np.arange(width)).ravel())
        cols, rows = along(w), along(h)
        ring = (rim >= inset) & (rim < inset + width)
        mask = ring & cols[None, :] & rows[:, None]
        mask |= ring & ((gy < inset + width) | (gy >= h - inset - width)) & cols[None, :]
        mask |= ring & ((gx < inset + width) | (gx >= w - inset - width)) & rows[:, None]
    return [(mask, *_named(t["material"], mats))]


class _Side:
    """One side of a cuboid while it is painted: texel positions, and what the surroundings do to it."""

    def __init__(self, p, face, k, top, around):
        nrm, c, u, v = (np.array(x, float) for x in FACES[face])
        flip = np.array([-1.0, 1, 1]) if p.mirrored else np.ones(3)
        self.p, self.k, self.px, self.around = p, k, 1 / k, around
        self.lu, self.lv = abs(u) @ p.size, abs(v) @ p.size
        self.w, self.h = w, h = tuple(max(1, int(np.floor(x * k + 0.5))) for x in (self.lu, self.lv))
        self.a, self.b = (np.arange(w) + 0.5) / w, (np.arange(h) + 0.5) / h
        local = (c * p.size / 2 + self.a[None, :, None] * (u * p.size) + self.b[:, None, None] * (v * p.size)).reshape(-1, 3)
        self.q = np.floor((local * flip + p.tex - nrm * flip * self.px * 0.5) * k + 1e-6).astype(np.int64)
        axis = int(np.abs(nrm).argmax())
        self.ax, self.way = np.full(len(local), axis), int((nrm * flip)[axis] > 0)
        self.at = p.center + local @ p.rot.T
        self.n3, self.u3, self.v3 = p.rot @ nrm, p.rot @ u, p.rot @ v
        self.high = 0.10 * (self.at[:, 1] / max(top, 1e-6) - 0.5)
        self._edge = self._dirt = None

    def _free(self, s, way):
        beyond = self.at[s] + way * self.px
        return ~(_inside(beyond - self.n3 * self.px * 0.5, self.around) | _inside(beyond + self.n3 * self.px * 0.5, self.around))

    @property
    def edge(self):
        """1 on free outer edges, -0.7 on those in shade."""
        if self._edge is None:
            self._edge = edge = np.zeros(len(self.at))
            if min(self.w, self.h) >= 3:
                gx, gy = np.meshgrid(np.arange(self.w), np.arange(self.h))
                for mask, way in ((gx == 0, -self.u3), (gx == self.w - 1, self.u3), (gy == 0, -self.v3), (gy == self.h - 1, self.v3)):
                    s = mask.ravel()
                    lit = 1.0 if way[1] > -0.5 else -0.7        # the lower edge lies in shade
                    edge[s] = np.where(self._free(s, way) & (np.abs(edge[s]) < abs(lit)), lit, edge[s])
        return self._edge

    @property
    def dirt(self):
        """0..1, how much is closed in by other cuboids."""
        if self._dirt is None:
            self._dirt = np.zeros(len(self.at))
            if self.around:
                rays = _DIRS @ np.stack([self.u3, self.v3, self.n3])
                start = self.at + self.n3 * self.px * 0.3
                for far, weight in ((1.0, 0.6), (2.6, 0.4)):
                    self._dirt += weight * _inside(start[:, None] + rays[None] * far * self.px, self.around).mean(1)
        return self._dirt

    def coat(self, name, mats, seed, number, worn=None, dirt=None):
        """(rgba, glow) as if the side were made of one material."""
        m = mats[name]
        glow, n = m.get("glow", 0.0), len(self.at)
        if "texture" in m:
            img, (u, v) = m["texture"]["texels"], (self.q[np.arange(n), x[self.ax]] for x in (SIDE, UP))
            rgba = img[(-1 - v) % img.shape[0], u % img.shape[1]].copy()
            much = 0.42 * m.get("edges", 0.0) * self.edge if "edges" in m else 0
            much = much - 0.9 * m["occlusion"] * self.dirt if "occlusion" in m else much
            rgba[:, :3] = np.round(np.clip(rgba[:, :3] * (1 + np.reshape(much, (-1, 1))), 0, 1) * 255) / 255
            rgba[:, 3] *= m.get("alpha", 1.0)
            return rgba, rgba[:, :3] * glow
        shades, pat = ramp(m), m.get("pattern", {"type": "speckle", "strength": 0.25})
        worn = m.get("edges", 0.0 if glow else 0.5) if worn is None else worn
        dirt = m.get("occlusion", 0.0 if glow else 0.6) if dirt is None else dirt
        tone, line = _pattern(pat, self.q, self.ax, seed * 131 + number[name] * 17, self.way)
        level = 0.5 + 0.38 * pat.get("strength", 0.5) * tone + self.high
        if worn:
            level += 0.42 * worn * self.edge
        if dirt:
            level -= 0.9 * dirt * self.dirt
        if glow:                            # brightest in the middle
            e = np.minimum(np.minimum(self.a, 1 - self.a)[None, :] * self.lu, np.minimum(self.b, 1 - self.b)[:, None] * self.lv)
            level += 0.22 * (e.ravel() / max(min(self.lu, self.lv) / 2, 1e-9) - 0.4)
        col = shades[np.clip(np.floor(level * len(shades)).astype(int), 0, len(shades) - 1)]
        if "colour" in pat:
            col = np.where(line[:, None], rgb(pat["colour"]), col)
        return np.c_[col, np.full(n, m.get("alpha", 1.0))], col * glow

    def covered(self, w, seed, low, high):
        """Where weather lies."""
        much, where = w.get("amount", 0.4), w["where"]
        if much <= 0:
            return np.zeros(len(self.at), bool)
        cloud = _cloud(seed, self.q.astype(float), w.get("scale", 4))
        if where == "patches":
            return cloud > 1 - 2 * much - 1e-9
        if where in ("bottom", "top"):
            t = (self.at[:, 1] - low) / max(high - low, 1e-9)
            return (t if where == "bottom" else 1 - t) + 0.14 * cloud < much
        if where == "edges":
            return (self.edge > 0) & (_hash(seed, *self.q.T, self.ax) < much)
        if where == "corners":
            return self.dirt > 0.5 * (1 - much) + 0.04 + 0.1 * cloud
        if self.n3[1] > 0.6:
            return cloud > 1 - 2 * min(1.0, 0.35 + much) - 1e-9
        if abs(self.v3[1]) < 0.6:
            return np.zeros(len(self.at), bool)
        gx, gy = (x.ravel() for x in np.meshgrid(np.arange(self.w), np.arange(self.h)))
        down = gy if self.v3[1] < 0 else self.h - 1 - gy
        free = self._free(down == 0, self.v3 * np.sign(self.v3[1]))      # in the order of the columns
        u = self.q[np.arange(len(gx)), SIDE[self.ax]]
        return free[gx] & (down < np.floor(much * w.get("scale", 4) * (0.2 + 1.3 * _hash(seed + 1, u, self.ax))))


def paint(pieces, d, only=None):
    """[{face: (rgba, glow)}] for every piece; None for those not in `only` (parts)."""
    mats, seed = d["materials"], int(d["texture"]["seed"])
    spec = {p["id"]: p for p in d["parts"]}
    from .primitives import other_side
    number = {m: k for k, m in enumerate(sorted(mats))}
    near, out = Near(pieces) if pieces else None, []
    reach = [(p.center[1], np.abs(p.rot[1]) @ p.size / 2) for p in pieces]
    top, span = max((c + r for c, r in reach), default=1), {}
    for p, (c, r) in zip(pieces, reach):
        lo, hi = span.get(p.part, (np.inf, -np.inf))
        span[p.part] = min(lo, c - r), max(hi, c + r)
    for i, p in enumerate(pieces):
        if only is not None and p.part not in only:
            out.append(None)
            continue
        part = spec.get(p.part) or spec[other_side(p.part)]
        k = part.get("density", d["texture"]["density"])
        around, rec = near.of(i, 3 / k), {}
        for face in FACES:
            s = _Side(p, face, k, top, around)
            rgba, shine = s.coat(p.material, mats, seed, number)
            rgba, shine = rgba.reshape(s.h, s.w, 4), shine.reshape(s.h, s.w, 3)
            drawn = _MIRROR.get(face, face) if p.mirrored else face
            for t in part.get("trim", []):
                if p.index in t.get("on", [p.index]) and drawn in t.get("faces", _AROUND if t["type"] in ("bands", "motif") else FACES):
                    for mask, c3, g, al in _trim(t, mats, s.h, s.w, p.mirrored):
                        rgba[mask], shine[mask] = [*c3, al], c3 * g
            for n, w in enumerate(mats[p.material].get("weather", [])):
                mask = s.covered(w, seed * 131 + number[w["material"]] * 17 + 1009 * (n + 1), *span[p.part]).reshape(s.h, s.w)
                if mask.any():
                    a, b = s.coat(w["material"], mats, seed, number, 0.2)
                    rgba[mask], shine[mask] = a.reshape(s.h, s.w, 4)[mask], b.reshape(s.h, s.w, 3)[mask]
            for x in p.paint:
                if x["face"] == drawn:
                    for y, x_, c3, g, al in _stamp(x, mats, (s.h, s.w), p.mirrored):
                        rgba[y, x_], shine[y, x_] = [*c3, al], c3 * g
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
    if "texture" in m:
        img = m["texture"]["texels"]
        if size % img.shape[0] or size % img.shape[1]:
            raise DesignError(f"material '{name}': on a mesh shape a texture has to repeat evenly within {size} texels")
        img = np.tile(img, (size // img.shape[0], size // img.shape[1], 1)) * [1, 1, 1, m.get("alpha", 1.0)]
        return img, img[..., :3] * m.get("glow", 0.0)
    shades, pat = ramp(m), m.get("pattern", {"type": "speckle", "strength": 0.25})
    gy, gx = np.mgrid[0:size, 0:size]
    q = np.stack([gx.ravel(), size - 1 - gy.ravel(), np.zeros(size * size, int)], 1)
    seed = int(d["texture"]["seed"]) * 131 + sorted(d["materials"]).index(name) * 17
    tone, line = _pattern(pat, q, np.full(len(q), 2), seed)
    col = shades[np.clip(np.floor((0.5 + 0.38 * pat.get("strength", 0.5) * tone) * len(shades)).astype(int), 0, len(shades) - 1)]
    if "colour" in pat:
        col = np.where(line[:, None], rgb(pat["colour"]), col)
    return np.c_[col, np.full(len(col), m.get("alpha", 1.0))].reshape(size, size, 4), (col * m.get("glow", 0.0)).reshape(size, size, 3)
