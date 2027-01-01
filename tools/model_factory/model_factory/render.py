"""Small deterministic software renderer: same cameras, light and scale for prototype and result."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .geometry import _chunks, _expand, normals

# view -> (direction the camera looks, up). The model faces -Z.
VIEWS = {
    "front": ((0, 0, 1), (0, 1, 0)), "back": ((0, 0, -1), (0, 1, 0)),
    "left": ((1, 0, 0), (0, 1, 0)), "right": ((-1, 0, 0), (0, 1, 0)),
    "top": ((0, -1, 0), (0, 0, 1)), "bottom": ((0, 1, 0), (0, 0, 1)),
    "perspective": ((0.62, -0.42, 0.78), (0, 1, 0)),
}
# more directions for the evaluation; seen without perspective
MORE = {"walk": ((-1.0, -0.22, 0.18), (0, 1, 0)), "rear": ((-0.7, -0.35, -0.75), (0, 1, 0)), "above": ((-0.62, -0.62, 0.6), (0, 1, 0)),
        "aside": ((0.62, -0.42, 0.66), (0, 1, 0)), "below": ((0.65, 0.5, 0.65), (0, 1, 0))}
BACKGROUND = np.array([0.36, 0.40, 0.46])


@dataclass
class Soup:
    """Triangles plus a function giving (rgba, glow) for (face, barycentric)."""
    tri: np.ndarray
    shade: object
    label: np.ndarray | None = None


@dataclass
class Frame:
    center: np.ndarray
    radius: float

    @staticmethod
    def around(points):
        lo, hi = points.min(0), points.max(0)
        return Frame((lo + hi) / 2, float(np.linalg.norm(hi - lo)) / 2 * 1.04 + 1e-6)


def _camera(view):
    d, up = (np.array(v, float) for v in (VIEWS.get(view) or MORE[view]))
    d /= np.linalg.norm(d)
    right = np.cross(d, up)
    right /= np.linalg.norm(right)
    return np.stack([right, np.cross(right, d), d])


def project(tri, view, frame: Frame, size):
    """Pixel x, y, depth and 1/w (None when orthographic) of triangle corners."""
    cam = _camera(view)
    p = (tri - frame.center) @ cam.T
    if view == "perspective":
        f = 1 / np.tan(np.radians(16))
        z = p[..., 2] + frame.radius * f * 1.08
        inv = 1 / z
        xy = p[..., :2] * inv[..., None] * f
    else:
        inv = None
        xy = p[..., :2] / frame.radius
        z = p[..., 2]
    return (xy[..., 0] + 1) * size / 2 - 0.5, (1 - xy[..., 1]) * size / 2 - 0.5, z, inv


def raster(tri, view, frame: Frame, size):
    """(face id or -1, barycentric) per pixel."""
    return raster_screen(*project(tri, view, frame, size), size, size)


def raster_screen(x, y, z, inv, width, height):
    """Same, for triangles already on the screen."""
    x0, x1 = np.ceil(x.min(1)).clip(0).astype(int), np.floor(x.max(1)).clip(None, width - 1).astype(int)
    y0, y1 = np.ceil(y.min(1)).clip(0).astype(int), np.floor(y.max(1)).clip(None, height - 1).astype(int)
    det = (x[:, 1] - x[:, 0]) * (y[:, 2] - y[:, 0]) - (x[:, 2] - x[:, 0]) * (y[:, 1] - y[:, 0])
    w, h = np.maximum(x1 - x0 + 1, 0), np.maximum(y1 - y0 + 1, 0)
    cnt = np.where(np.abs(det) > 1e-9, w * h, 0)
    zb = np.full(width * height, np.inf)
    fid = np.full(width * height, -1)
    bar = np.zeros((width * height, 3))
    for s in _chunks(cnt, 3_000_000):
        o, k = _expand(cnt[s])
        if not len(o):
            continue
        o = s[o]
        px, py = x0[o] + k % w[o], y0[o] + k // w[o]
        u = ((px - x[o, 0]) * (y[o, 2] - y[o, 0]) - (x[o, 2] - x[o, 0]) * (py - y[o, 0])) / det[o]
        v = ((x[o, 1] - x[o, 0]) * (py - y[o, 0]) - (px - x[o, 0]) * (y[o, 1] - y[o, 0])) / det[o]
        e = -1e-9
        m = (u >= e) & (v >= e) & (u + v <= 1 - e)
        o, u, v, ix = o[m], u[m], v[m], (py * width + px)[m]
        b = np.stack([1 - u - v, u, v], 1)
        if inv is not None:
            q = np.einsum("ij,ij->i", b, inv[o])
            depth = 1 / q
            b = b * inv[o] / q[:, None]
        else:
            depth = np.einsum("ij,ij->i", b, z[o])
        order = np.lexsort((o, depth, ix))
        ix, o, depth, b = ix[order], o[order], depth[order], b[order]
        first = np.r_[True, ix[1:] != ix[:-1]] if len(ix) else np.zeros(0, bool)
        ix, o, depth, b = ix[first], o[first], depth[first], b[first]
        win = depth < zb[ix]
        zb[ix[win]], fid[ix[win]], bar[ix[win]] = depth[win], o[win], b[win]
    return fid.reshape(height, width), bar.reshape(height, width, 3)


def render(soup: Soup, view, frame, size, lit=True):
    """(rgb 0..1, mask, label image). Texels that are cut out are skipped, revealing what is behind."""
    alive = np.arange(len(soup.tri))
    rgb = np.tile(BACKGROUND, (size, size, 1))
    mask = np.zeros((size, size), bool)
    lab = np.full((size, size), -1)
    cam = _camera(view)
    light = cam.T @ np.array([-0.35, 0.55, -0.76])
    n, _ = normals(soup.tri)
    open_px = np.ones((size, size), bool)
    # peel at most a few cutout layers
    for _ in range(4):
        fid, bar = raster(soup.tri[alive], view, frame, size)
        hit = (fid >= 0) & open_px
        if not hit.any():
            break
        f = alive[fid[hit]]
        rgba, glow = soup.shade(f, bar[hit])
        solid = rgba[:, 3] >= 0.1
        nn = n[f] * np.where((n[f] @ cam[2]) > 0, -1, 1)[:, None]
        k = 0.5 + 0.5 * np.maximum(nn @ light, 0) if lit else np.ones(len(f))
        if lit:                                 # as in the game (Glow.java): the glow lies over the lit colour, as dense as it is strong
            dense = (glow / np.maximum(rgba[:, :3], 1 / 255)).max(1, keepdims=True).clip(0, 1)
            c = rgba[:, :3] * k[:, None] * (1 - dense) + glow
        else:
            c = rgba[:, :3]
        c = c * rgba[:, 3:] + BACKGROUND * (1 - rgba[:, 3:])
        ys, xs = np.nonzero(hit)
        rgb[ys[solid], xs[solid]] = c[solid]
        mask[ys[solid], xs[solid]] = True
        if soup.label is not None:
            lab[ys[solid], xs[solid]] = soup.label[f[solid]]
        open_px &= ~mask
        holes = np.unique(f[~solid])
        if not len(holes):
            break
        alive = alive[~np.isin(alive, holes)]
        if not len(alive):
            break
    return rgb, mask, lab


def silhouette(tri, view, frame, size):
    return raster(tri, view, frame, size)[0] >= 0
