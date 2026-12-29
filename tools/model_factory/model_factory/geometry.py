"""Mesh analysis and sampling: connectivity, frames, inside tests, surface lookups."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import ConvexHull, QhullError, cKDTree

from .errors import InputError
from .mathx import axis_angle, near_identity

MAX_CELLS = 24_000_000      # dense cells of one region; regions are local, never the whole model


def weld(vertices, faces, tol):
    """Merge vertices that share a position (exporters split them at UV seams)."""
    key = np.round(vertices / tol).astype(np.int64)
    _, inv = np.unique(key, axis=0, return_inverse=True)
    return inv.reshape(-1)[faces]


def components(vertices, faces):
    """(component per face, closed flag per component). Closed = every edge used once in each direction."""
    size = float(np.ptp(vertices[np.unique(faces)], axis=0).max())
    f = weld(vertices, faces, max(size * 1e-6, 1e-9))
    n = f.max() + 1
    e = np.vstack([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
    _, lab = connected_components(coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), (n, n)), False)
    _, comp = np.unique(lab[f[:, 0]], return_inverse=True)
    comp = comp.reshape(-1)
    # renumber by first face so ids are stable and follow the file
    first = np.full(comp.max() + 1, len(f))
    np.minimum.at(first, comp, np.arange(len(f)))
    comp = np.argsort(np.argsort(first))[comp]
    bal = coo_matrix((np.r_[np.ones(len(e)), -np.ones(len(e))], (np.r_[e[:, 0], e[:, 1]], np.r_[e[:, 1], e[:, 0]])),
                     (n, n)).tocsr()
    bal.sum_duplicates()
    bad = bal.tocoo()
    badv = np.zeros(n, bool)
    badv[bad.row[bad.data != 0]] = True
    closed = np.ones(comp.max() + 1, bool)
    closed[np.unique(comp[badv[f].any(1)])] = False
    for c in np.flatnonzero(closed):        # flat double-sided sheets are balanced but hold no volume
        t = vertices[faces[comp == c]]
        vol = abs(np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6)
        area = np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1).sum() / 2
        if vol < area * size * 1e-5:
            closed[c] = False
    return comp, closed


def signed_volume(tri):
    c = tri.mean((0, 1))
    t = tri - c
    return np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6


def normals(tri):
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    a = np.linalg.norm(n, axis=1)
    return n / np.maximum(a, 1e-300)[:, None], a / 2


def thicken(tri, t):
    """Triangles of an open sheet given thickness t (prisms; fine for silhouettes)."""
    n, _ = normals(tri)
    a, b = tri + n[:, None] * t / 2, tri - n[:, None] * t / 2
    side = [np.stack([a[:, i], a[:, j], b[:, j]], 1) for i, j in ((0, 1), (1, 2), (2, 0))]
    side += [np.stack([a[:, i], b[:, j], b[:, i]], 1) for i, j in ((0, 1), (1, 2), (2, 0))]
    return np.vstack([a, b, *side])


def _expand(counts):
    """For counts [2,0,3] -> owner [0,0,2,2,2], local [0,1,0,1,2]."""
    owner = np.repeat(np.arange(len(counts)), counts)
    return owner, np.arange(len(owner)) - np.repeat(np.cumsum(counts) - counts, counts)


def solid_grid(tri, lo, cell, dims):
    """Inside test at the cell centres: signed crossings along Z, so nested/overlapping shells stay solid."""
    nx, ny, nz = dims
    if nx * ny * nz > MAX_CELLS:
        raise InputError(f"a region needs {nx}x{ny}x{nz} cells; raise 'resolution' or split the part")
    # an irrational nudge keeps rays off shared edges
    p = (tri - lo) / cell - 0.5 + np.array([1.2345e-5, 2.7183e-5, 0])
    a, b, c = p[:, 0], p[:, 1], p[:, 2]
    det = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1])
    mn = np.maximum(np.ceil(p[..., :2].min(1)).astype(int), 0)
    mx = np.minimum(np.floor(p[..., :2].max(1)).astype(int), [nx - 1, ny - 1])
    span = np.maximum(mx - mn + 1, 0)
    cnt = np.where(np.abs(det) > 1e-12, span[:, 0] * span[:, 1], 0)
    w = np.zeros((nx, ny, nz + 1), np.int32)
    for s in _chunks(cnt, 4_000_000):
        o, k = _expand(cnt[s])
        o = s[o]
        i = mn[o, 0] + k % np.maximum(span[o, 0], 1)
        j = mn[o, 1] + k // np.maximum(span[o, 0], 1)
        u = ((i - a[o, 0]) * (c[o, 1] - a[o, 1]) - (c[o, 0] - a[o, 0]) * (j - a[o, 1])) / det[o]
        v = ((b[o, 0] - a[o, 0]) * (j - a[o, 1]) - (i - a[o, 0]) * (b[o, 1] - a[o, 1])) / det[o]
        h = (u >= 0) & (v >= 0) & (u + v <= 1)
        o, i, j, u, v = o[h], i[h], j[h], u[h], v[h]
        z = a[o, 2] + u * (b[o, 2] - a[o, 2]) + v * (c[o, 2] - a[o, 2])
        # cells with index < z are below the hit
        top = np.clip(np.ceil(z).astype(int), 0, nz)
        np.add.at(w, (i, j, top), np.where(det[o] > 0, 1, -1).astype(np.int32))
    # winding(k) = sum of signs of hits above k; a hit at 'top' is above cells 0..top-1
    total = w.sum(2, keepdims=True)
    return (total - np.cumsum(w, 2)[..., :nz]) > 0


def _chunks(counts, limit):
    start, acc = 0, np.cumsum(counts)
    base = 0
    while start < len(counts):
        end = max(int(np.searchsorted(acc, base + limit, "right")), start + 1)
        yield np.arange(start, end)
        base, start = acc[end - 1], end


def closest_on_triangles(p, tri):
    """Closest point of tri[i] to p[i]: (points, barycentric)."""
    a, b, c = tri[:, 0], tri[:, 1], tri[:, 2]

    def seg(x, y):
        d = y - x
        t = np.clip(np.einsum("ij,ij->i", p - x, d) / np.maximum(np.einsum("ij,ij->i", d, d), 1e-300), 0, 1)
        return t, x + d * t[:, None]

    ab, ac = b - a, c - a
    n = np.cross(ab, ac)
    nn = np.maximum(np.einsum("ij,ij->i", n, n), 1e-300)
    ap = p - a
    v = np.einsum("ij,ij->i", np.cross(ap, ac), n) / nn
    w = np.einsum("ij,ij->i", np.cross(ab, ap), n) / nn
    bary = np.stack([1 - v - w, v, w], 1)
    out = np.einsum("ij,ijk->ik", bary, tri)
    bad = (bary < 0).any(1)
    if bad.any():
        best = np.full(len(p), np.inf)
        for x, y, i, j in ((a, b, 0, 1), (b, c, 1, 2), (c, a, 2, 0)):
            t, q = seg(x, y)
            d = ((p - q) ** 2).sum(1)
            u = bad & (d < best)
            best[u], out[u] = d[u], q[u]
            bb = np.zeros((len(p), 3))
            bb[np.arange(len(p)), i], bb[np.arange(len(p)), j] = 1 - t, t
            bary[u] = bb[u]
    return out, bary


class Surface:
    """Sampled triangles with a KD-tree: finds the nearest surface point, optionally facing a direction."""

    def __init__(self, tri, spacing, max_samples=1_500_000):
        self.tri = tri
        self.normal, self.area = normals(tri)
        edge = np.linalg.norm(tri - np.roll(tri, 1, 1), axis=2).max(1)
        k = np.maximum(np.ceil(edge / spacing).astype(int), 1)
        total = (k * (k + 1) // 2).sum()
        if total > max_samples:
            k = np.maximum((k * np.sqrt(max_samples / total)).astype(int), 1)
        pts, own, wt = [], [], []
        for kk in np.unique(k):             # centroids of a kk x kk subdivision (upright cells)
            f = np.flatnonzero(k == kk)
            i, j = np.meshgrid(np.arange(kk), np.arange(kk), indexing="ij")
            ok = i + j < kk
            u, v = (i[ok] + 1 / 3) / kk, (j[ok] + 1 / 3) / kk
            b = np.stack([1 - u - v, u, v], 1)
            pts.append(np.einsum("sb,fbk->fsk", b, tri[f]).reshape(-1, 3))
            own.append(np.repeat(f, len(b)))
            wt.append(np.repeat(self.area[f] / len(b), len(b)))
        self.points, self.owner, self.weight = np.vstack(pts), np.concatenate(own), np.concatenate(wt)
        self.tree = cKDTree(self.points)

    def nearest(self, p, direction=None, k=12):
        """(face, point, barycentric, distance). With `direction`, faces looking that way are preferred."""
        k = min(k, len(self.points))
        _, ix = self.tree.query(p, k=k)
        ix = ix.reshape(len(p), k)
        face = self.owner[ix]
        n = len(p)
        q, b = closest_on_triangles(np.repeat(p, k, 0), self.tri[face.reshape(-1)])
        d = np.linalg.norm(q - np.repeat(p, k, 0), axis=1).reshape(n, k)
        cost = d
        if direction is not None:
            dot = np.einsum("nkj,nj->nk", self.normal[face], direction)
            scale = d.min(1, keepdims=True) + 1e-6 + np.median(d) * 0.05
            cost = d + scale * np.where(dot > 0.2, 0, 1.5 - dot)
        pick = cost.argmin(1)
        r = np.arange(n)
        return face[r, pick], q.reshape(n, k, 3)[r, pick], b.reshape(n, k, 3)[r, pick], d[r, pick]


# ---------------------------------------------------------------- frames

def box_in(points, r):
    q = points @ r
    return q.min(0), q.max(0)


def hull_points(p):
    """Extreme points only; boxes around them equal boxes around all of p."""
    if len(p) < 32:
        return p
    try:
        return p[ConvexHull(p).vertices]
    except QhullError:
        return p


def pca_frame(p, w=None):
    c = np.average(p, axis=0, weights=w)
    d = p - c
    _, v = np.linalg.eigh((d * (1 if w is None else w[:, None])).T @ d)
    v = v[:, ::-1]
    if np.linalg.det(v) < 0:
        v[:, 2] *= -1
    return v


_SWEEP = np.radians(np.arange(0, 90, 5))


def _sweep(hull, r, ax, angles):
    """Turn r about its own axis `ax`; returns (volume, frame) of the tightest box."""
    q = hull @ r
    i, j = (ax + 1) % 3, (ax + 2) % 3
    c, s = np.cos(angles), np.sin(angles)
    u = np.outer(q[:, i], c) + np.outer(q[:, j], s)
    v = -np.outer(q[:, i], s) + np.outer(q[:, j], c)
    vol = np.ptp(u, 0) * np.ptp(v, 0) * np.ptp(q[:, ax])
    k = int(vol.argmin())
    e = np.zeros(3)
    e[ax] = 1
    return vol[k], angles[k], r @ axis_angle(e, angles[k])


def tight_frame(hull, starts):
    """Small-volume frame from a few starting frames by turning about each axis and refining."""
    best_v, best_r = np.inf, np.eye(3)
    for r in starts:
        for ax in range(3):
            v, a, f = _sweep(hull, r, ax, _SWEEP)
            if v < best_v * (1 - 1e-6):
                best_v, best_r = v, f
    step = np.radians(2.5)
    for _ in range(4):
        for ax in range(3):
            v, _, f = _sweep(hull, best_r, ax, np.linspace(-step, step, 5))
            if v < best_v * (1 - 1e-6):
                best_v, best_r = v, f
        step /= 2.5
    return best_v, near_identity(best_r)


def tilt_onto(r, d):
    """Rotate frame r by the smallest angle that puts its closest axis on direction d."""
    c = r.T @ d
    ax = int(np.abs(c).argmax())
    a, b = r[:, ax], d * np.sign(c[ax])
    k = np.cross(a, b)
    s = np.linalg.norm(k)
    return r if s < 1e-9 else axis_angle(k, np.arctan2(s, a @ b)) @ r


def normal_frame(tri):
    """Frame from the two dominant face directions; exact for boxy shapes however they are turned."""
    n, a = normals(tri)
    order = np.argsort(-a, kind="stable")[:400]

    def dominant(mask):
        best, bv = None, 0
        for i in order[mask[order]][:60]:
            s = a[(np.abs(n @ n[i]) > 0.9995) & mask].sum()
            if s > bv * 1.0001:
                best, bv = n[i], s
        return best, bv / a.sum()

    x, sx = dominant(np.ones(len(n), bool))
    y, sy = dominant(np.abs(n @ x) < 0.01)
    if y is None or sx + sy < 0.25:
        return None
    y = y - x * (x @ y)
    y /= np.linalg.norm(y)
    return near_identity(np.stack([x, y, np.cross(x, y)], 1))


def snap_angle(r, deg):
    """Round the rotation angle of r to a multiple of deg, keeping its axis."""
    if not deg:
        return r
    ang = np.arccos(np.clip((np.trace(r) - 1) / 2, -1, 1))
    if ang < 1e-6:
        return np.eye(3)
    ax = np.array([r[2, 1] - r[1, 2], r[0, 2] - r[2, 0], r[1, 0] - r[0, 1]])
    if np.linalg.norm(ax) < 1e-9:
        return r
    return axis_angle(ax, np.radians(np.round(np.degrees(ang) / deg) * deg))


@dataclass
class Box:
    """Rotated cuboid in model space."""
    center: np.ndarray
    size: np.ndarray
    rot: np.ndarray

    @staticmethod
    def of(r, lo, hi):
        return Box(r @ ((lo + hi) / 2), hi - lo, r)

    @property
    def volume(self):
        return float(np.prod(self.size))

    def contains(self, p, eps=0.0):
        return (np.abs((p - self.center) @ self.rot) <= self.size / 2 + eps).all(1)

    def mirrored_x(self):
        m = np.diag([-1.0, 1, 1])
        return Box(m @ self.center, self.size.copy(), m @ self.rot @ m)
