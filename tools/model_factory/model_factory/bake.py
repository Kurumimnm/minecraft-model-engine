"""Cuboid faces, texture baking and atlas packing."""
from __future__ import annotations

import numpy as np

from .errors import FactoryError
from .geometry import Box, Surface
from .mathx import srgb_to_lab
from .render import raster_screen
from .shading import sample

# face -> (normal, corner at u=0 v=0 in half sizes, direction of u, direction of v). Same layout as Minecraft
# and Blockbench: the picture reads upright when you look at the face from outside.
FACES = {
    "north": ((0, 0, -1), (1, 1, -1), (-1, 0, 0), (0, -1, 0)),
    "south": ((0, 0, 1), (-1, 1, 1), (1, 0, 0), (0, -1, 0)),
    "east": ((1, 0, 0), (1, 1, 1), (0, 0, -1), (0, -1, 0)),
    "west": ((-1, 0, 0), (-1, 1, -1), (0, 0, 1), (0, -1, 0)),
    "up": ((0, 1, 0), (-1, 1, -1), (1, 0, 0), (0, 0, 1)),
    "down": ((0, -1, 0), (-1, -1, 1), (1, 0, 0), (0, 0, -1)),
}


def face_quad(box: Box, face):
    """Corners at uv (0,0) (0,1) (1,1) (1,0): counter-clockwise from outside."""
    _, c, u, v = (np.array(x, float) for x in FACES[face])
    h = box.size / 2
    c, u, v = c * h, u * box.size, v * box.size
    return box.center + np.stack([c, c + v, c + u + v, c + u]) @ box.rot.T


def face_texels(box, face, density):
    """(texel centres [h,w,3], outward normal)."""
    nrm, c, u, v = (np.array(x, float) for x in FACES[face])
    h = box.size / 2
    w = max(1, int(np.floor(abs(u) @ box.size * density + 0.5)))
    t = max(1, int(np.floor(abs(v) @ box.size * density + 0.5)))
    a, b = (np.arange(w) + 0.5) / w, (np.arange(t) + 0.5) / t
    p = c * h + a[None, :, None] * (u * box.size) + b[:, None, None] * (v * box.size)
    return box.center + p @ box.rot.T, box.rot @ nrm


def quantise(rgb, palette):
    """Nearest palette colour in Lab. rgb: (n,3) floats."""
    uniq, inv = np.unique(np.round(rgb * 255).astype(int), axis=0, return_inverse=True)
    d = np.linalg.norm(srgb_to_lab(uniq / 255)[:, None] - srgb_to_lab(palette)[None], axis=2)
    return palette[d.argmin(1)][inv.reshape(-1)]


def make_palette(rgb, n, seed):
    """k-means in Lab on the baked texels; deterministic for a seed."""
    uniq, cnt = np.unique(np.round(rgb * 255).astype(int), axis=0, return_counts=True)
    uniq = uniq / 255
    if len(uniq) <= n:
        return uniq
    lab, rng = srgb_to_lab(uniq), np.random.default_rng(seed)
    c = [int(cnt.argmax())]
    d = np.linalg.norm(lab - lab[c[0]], axis=1)
    while len(c) < n:                       # farthest-first keeps rare accent colours
        c.append(int((d * (cnt ** 0.15)).argmax()))
        d = np.minimum(d, np.linalg.norm(lab - lab[c[-1]], axis=1))
    cen = lab[c]
    for _ in range(20):
        a = np.linalg.norm(lab[:, None] - cen[None], axis=2).argmin(1)
        for k in range(n):
            if (a == k).any():
                cen[k] = np.average(lab[a == k], axis=0, weights=cnt[a == k])
    a = np.linalg.norm(lab[:, None] - cen[None], axis=2)
    return uniq[np.unique(a.argmin(0))]     # real source colours, not averages


class Atlas:
    def __init__(self, padding, max_size):
        self.pad, self.max, self.items = padding, max_size, []

    def add(self, img, glow):
        self.items.append((img, glow))
        return len(self.items) - 1

    def pack(self):
        """(rgba, glow, rects). Shelf packing into the smallest power-of-two sheet, edges extruded."""
        pad = self.pad
        order = sorted(range(len(self.items)), key=lambda i: (-self.items[i][0].shape[0], -self.items[i][0].shape[1], i))
        w = h = 16
        while True:
            pos, x, y, row, ok = {}, 0, 0, 0, True
            for i in order:
                ih, iw = (s + 2 * pad for s in self.items[i][0].shape[:2])
                if x + iw > w:
                    x, y, row = 0, y + row, 0
                if iw > w or y + ih > h:
                    ok = False
                    break
                pos[i] = (x + pad, y + pad)
                x, row = x + iw, max(row, ih)
            if ok:
                break
            if w <= h:
                w *= 2
            else:
                h *= 2
            if max(w, h) > self.max:
                raise FactoryError(f"the texture does not fit into {self.max}px; lower texture.density "
                                   "or raise texture.max_size")
        rgba, glow, rects = np.zeros((h, w, 4)), np.zeros((h, w, 3)), []
        for i, (img, g) in enumerate(self.items):
            x, y = pos[i]
            ih, iw = img.shape[:2]
            sl = (slice(y - pad, y + ih + pad), slice(x - pad, x + iw + pad))
            rgba[sl] = np.pad(img, ((pad, pad), (pad, pad), (0, 0)), "edge")
            glow[sl] = np.pad(g, ((pad, pad), (pad, pad), (0, 0)), "edge")
            rects.append([x, y, x + iw, y + ih])
        return rgba, glow, rects


def _straight_on(faces, box, shape, u, v, corner, nrm):
    """(triangle or -1, barycentric) met first when looking squarely at a grid of points on a box face. Only what lies
    about where the face is counts; anything else is left to the nearest surface."""
    h, w = shape
    lu, lv = np.linalg.norm(u), np.linalg.norm(v)
    cell = max(lu / w, lv / h) * 3
    deep = max(2 * cell, 0.35 * float(np.abs(box.rot.T @ nrm) @ box.size))
    mine = faces.near(corner + (u + v) / 2, np.hypot(lu, lv) * 0.6 + 3 * cell + deep)      # generous; sorted out below
    q = faces.tri[mine] - corner
    x, y, out = q @ u / lu ** 2 * w - 0.5, q @ v / lv ** 2 * h - 0.5, q @ nrm
    ok = ((x.max(1) > -1) & (x.min(1) < w) & (y.max(1) > -1) & (y.min(1) < h)
          & (out.min(1) < 1.5 * cell) & (out.max(1) > -deep))
    hit, bar = np.full(shape, -1), np.zeros((h, w, 3))
    ix = np.flatnonzero(ok)
    if len(ix):
        f, b = raster_screen(x[ix], y[ix], -out[ix], None, w, h)
        t = ix[f]
        far = np.einsum("hwk,hwk->hw", b, out[t])
        t = mine[t]
        good = (f >= 0) & (faces.normal[t] @ nrm > 0.1) & (far > -deep) & (far < 1.5 * cell)
        hit[good], bar[good] = t[good], b[good]
    return hit.reshape(-1), bar.reshape(-1, 3)


def _dominant(mesh, it, box, face, shape, nrm, n=3):
    """The colour that is closest to all others among n x n looks into each texel: a real colour of the source, never
    a blend, and a single stray point cannot decide."""
    h, w = shape
    _, c, u, v = (np.array(x, float) for x in FACES[face])
    a, b = (np.arange(w * n) + 0.5) / (w * n), (np.arange(h * n) + 0.5) / (h * n)
    corner, uu, vv = box.center + box.rot @ (c * box.size / 2), box.rot @ (u * box.size), box.rot @ (v * box.size)
    p = c * box.size / 2 + a[None, :, None] * (u * box.size) + b[:, None, None] * (v * box.size)
    p = (box.center + p @ box.rot.T).reshape(-1, 3)
    f, bary = _straight_on(it["surface"], box, (h * n, w * n), uu, vv, corner, nrm)
    f = np.where(f < 0, -1, it["faces"][f])
    if (f < 0).any() and "around" in it:            # a trim may hang on the neighbouring bone
        g, other = _straight_on(it["around"][1], box, (h * n, w * n), uu, vv, corner, nrm)
        use = (f < 0) & (g >= 0)
        f[use], bary[use] = it["around"][0][g[use]], other[use]
    miss = f < 0
    if miss.any():
        k, _, bary[miss], _ = it["surface"].nearest(p[miss], np.broadcast_to(nrm, (int(miss.sum()), 3)), 32, True)
        f[miss] = it["faces"][k]
    rgba, glow = sample(mesh, f, bary)

    def cells(x):
        return x.reshape(h, n, w, n, -1).transpose(0, 2, 1, 3, 4).reshape(h * w, n * n, -1)

    rgba, glow = cells(rgba), cells(glow)
    look = np.concatenate([srgb_to_lab(np.maximum(rgba[..., :3], glow)), rgba[..., 3:] * 100], -1)
    pick = np.linalg.norm(look[:, :, None] - look[:, None], axis=-1).sum(2).argmin(1)
    r = np.arange(h * w)
    return rgba[r, pick], glow[r, pick]


def bake(mesh, items, cfg, seed, extra=()):
    """items: list of dicts with box, bone, and either images ({face: (rgba, glow) or None}) or surface (Surface) and
    faces (indices into mesh for the surface).

    extra: more (rgba, glow) images for the same atlas.
    Returns (rgba, glow, list of {face: rect|None}, list of alpha modes, list of glows, warnings, rects of extra).
    """
    t = cfg["texture"]
    atlas = Atlas(int(t["padding"]), t["max_size"])
    slots, warnings, fights = [], [], 0
    radius = np.array([np.linalg.norm(i["box"].size) / 2 for i in items])
    middle, bones = np.array([i["box"].center for i in items]).reshape(-1, 3), np.array([i["bone"] for i in items])
    for n, it in enumerate(items):
        box, rec = it["box"], {}
        near = (bones == it["bone"]) & (np.linalg.norm(middle - box.center, axis=1) < radius[n] + radius)
        near[n] = False
        near = np.flatnonzero(near)
        for face in FACES:
            density = it.get("density") or t["density"]
            pos, nrm = face_texels(box, face, density)
            flat = pos.reshape(-1, 3)
            if len(near):
                quad = face_quad(box, face)
                probe = np.vstack([flat, quad + (quad.mean(0) - quad) * 1e-3]) + nrm * 1e-4
                hidden = np.zeros(len(probe), bool)
                for k in near:
                    o = items[k]["box"]
                    hidden |= o.contains(probe, -1e-6)
                    if not np.isclose(np.abs(o.rot.T @ nrm).max(), 1, atol=1e-6):
                        continue
                    # same plane, same direction, overlapping: flickers in game
                    ax = int(np.abs(o.rot.T @ nrm).argmax())
                    if (np.abs((flat[0] - o.center) @ o.rot[:, ax] - np.sign(o.rot[:, ax] @ nrm) * o.size[ax] / 2) < 1e-5
                            and k > n and o.contains(flat - nrm * 1e-4, -1e-5).any()):
                        fights += 1
                if t["cull_hidden_faces"] and hidden.all():
                    rec[face] = None
                    continue
            if "images" in it:              # a cuboid that was read as it is
                if it["images"][face] is None:
                    rec[face] = None
                    continue
                rgba, glow = (x.copy() for x in it["images"][face])
                rec[face] = atlas.add(rgba, glow)
                continue
            if t["sampling"] == "dominant":
                rgba, glow = _dominant(mesh, it, box, face, pos.shape[:2], nrm)
            else:
                f, _, bary, _ = it["surface"].nearest(flat, np.broadcast_to(nrm, flat.shape))
                rgba, glow = sample(mesh, it["faces"][f], bary)
            if t["bake_lighting"]:
                l = np.array([-0.35, 0.8, -0.49])
                rgba[:, :3] *= 0.7 + 0.3 * max(float(nrm @ l), 0)
            rec[face] = atlas.add(rgba.reshape(*pos.shape[:2], 4), glow.reshape(*pos.shape[:2], 3))
        slots.append(rec)
    if fights:
        warnings.append(f"{fights} overlapping coplanar face pairs may flicker; adjust those parts")
    more = [atlas.add(*x) for x in extra]
    pal = None
    if atlas.items and (t["palette"] or t["palette_size"]):
        every = np.vstack([i[0].reshape(-1, 4) for i in atlas.items])
        pal = (np.array([[int(c[k:k + 2], 16) for k in (1, 3, 5)] for c in t["palette"]]) / 255 if t["palette"]
               else make_palette(every[every[:, 3] > 0, :3], t["palette_size"], seed))
        for img, _ in atlas.items:
            img[..., :3] = quantise(img[..., :3].reshape(-1, 3), pal).reshape(*img.shape[:2], 3)
    alphas, glows = [], []
    for rec in slots:
        imgs = [atlas.items[k] for k in rec.values() if k is not None]
        a = np.concatenate([i[0][..., 3].ravel() for i in imgs]) if imgs else np.ones(1)
        alphas.append("translucent" if ((a > 0.02) & (a < 0.98)).any() else "cutout" if (a < 0.5).any() else "opaque")
        glows.append(any((g > 0).any() for _, g in imgs))
    rgba, glow, rects = atlas.pack() if atlas.items else (np.zeros((16, 16, 4)), np.zeros((16, 16, 3)), [])
    uv = [{f: None if k is None else rects[k] for f, k in rec.items()} for rec in slots]
    return rgba, glow, uv, alphas, glows, warnings, [rects[k] for k in more]


__all__ = ["FACES", "face_quad", "face_texels", "bake", "Surface"]
