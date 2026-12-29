"""Parts that stay a mesh in `mode: hybrid`: cloth, thin curved plates, soft joints. Only parts marked `mesh: true`.

Colours are baked into the same pixel atlas as the cuboids. Flat shading and the shared pixel density keep the
result close to the blocky rest of the model.
"""
from __future__ import annotations

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from .errors import InputError
from .shading import sample

MAX_INFLUENCES = 4


def _axis_uv(tri):
    """UVs in blocks, seen along the main direction of every face, and that direction as a key."""
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    ax = np.abs(n).argmax(1)
    keep = np.array([[2, 1], [0, 2], [0, 1]])[ax]
    uv = np.take_along_axis(tri, keep[:, None, :].repeat(3, 1), 2)
    return uv, ax * 2 + (n[np.arange(len(n)), ax] < 0)


def _charts(tri, uv, key):
    """Connected faces whose shared edges also agree in UV."""
    size = max(float(np.ptp(tri.reshape(-1, 3), axis=0).max()), 1e-9)
    span = np.maximum(np.ptp(uv.reshape(-1, 2), axis=0), 1e-9)
    q = np.c_[np.round(tri.reshape(-1, 3) / size * 1e5), np.round(uv.reshape(-1, 2) / span * 1e4), np.repeat(key, 3)]
    _, v = np.unique(q, axis=0, return_inverse=True)
    v = v.reshape(-1, 3)
    e = np.sort(np.vstack([v[:, [0, 1]], v[:, [1, 2]], v[:, [2, 0]]]), 1)
    f = np.tile(np.arange(len(v)), 3)
    _, k = np.unique(e, axis=0, return_inverse=True)
    k = k.reshape(-1)
    _, lab = connected_components(coo_matrix((np.ones(len(f)), (f, k + len(v))), (len(v) + k.max() + 1,) * 2), False)
    return np.unique(lab[:len(v)], return_inverse=True)[1].reshape(-1)


def _bary(p, t):
    """Barycentric coordinates of points (n,2) in triangles (m,2,2 edges packed): (n, m, 3)."""
    a, b, c = t[:, 0], t[:, 1], t[:, 2]
    d = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1])
    d = np.where(np.abs(d) < 1e-12, 1e-12, d)
    x, y = p[:, None, 0] - a[None, :, 0], p[:, None, 1] - a[None, :, 1]
    u = (x * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * y) / d
    v = ((b[:, 0] - a[:, 0]) * y - x * (b[:, 1] - a[:, 1])) / d
    return np.stack([1 - u - v, u, v], -1)


def _chart_image(mesh, faces, tri, uv, density):
    """(rgba, glow, uv of the corners in texels, share of texels covered twice)."""
    # how long one unit of u and v is on the surface, so texels come out square and as dense as on the cuboids
    e_uv = np.concatenate([uv[:, 1] - uv[:, 0], uv[:, 2] - uv[:, 0]])
    e3 = np.concatenate([tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]])
    j, *_ = np.linalg.lstsq(e_uv, e3, rcond=None) if len(uv) == 1 else (None,)
    if j is None:
        d = e_uv.reshape(2, -1, 2)
        det = d[0, :, 0] * d[1, :, 1] - d[0, :, 1] * d[1, :, 0]
        det = np.where(np.abs(det) < 1e-15, 1e-15, det)
        s = e3.reshape(2, -1, 3)
        du = (s[0] * d[1, :, 1:] - s[1] * d[0, :, 1:]) / det[:, None]
        dv = (s[1] * d[0, :, :1] - s[0] * d[1, :, :1]) / det[:, None]
        area = np.linalg.norm(np.cross(s[0], s[1]), axis=1)
        length = np.array([np.average(np.linalg.norm(x, axis=1), weights=area + 1e-12) for x in (du, dv)])
    else:
        length = np.linalg.norm(j, axis=1)
    lo = uv.min((0, 1))
    p = (uv - lo) * length * density
    w, h = (max(1, int(np.floor(x + 0.5))) for x in p.max((0, 1)))
    p = p * np.array([w, h]) / np.maximum(p.max((0, 1)), 1e-9)
    gx, gy = np.meshgrid(np.arange(w) + 0.5, np.arange(h) + 0.5)
    g = np.c_[gx.ravel(), gy.ravel()]
    face, bary, twice, inside = np.zeros(len(g), int), np.zeros((len(g), 3)), 0, 0
    for s in range(0, len(g), 4096):
        b = _bary(g[s:s + 4096], p)
        low = b.min(2)
        k = low.argmax(1)
        face[s:s + 4096] = k
        c = np.clip(b[np.arange(len(k)), k], 0, None)
        bary[s:s + 4096] = c / c.sum(1, keepdims=True)
        hits = (low > 0.02).sum(1)
        twice += int((hits > 1).sum())
        inside += int((hits > 0).sum())
    rgba, glow = sample(mesh, faces[face], bary)
    return rgba.reshape(h, w, 4), glow.reshape(h, w, 3), p, twice / max(inside, 1)


def build(proto, part, faces, density):
    """Everything about one mesh part except its place in the atlas."""
    m = proto.mesh
    if len(faces) > part["max_triangles"]:
        raise InputError(f"part '{part['id']}' has {len(faces)} triangles, over its max_triangles={part['max_triangles']}; "
                         "simplify it in the source or raise the limit")
    tri, uv = proto.tri[faces], m.uvs[faces].copy()
    d1, d2 = uv[:, 1] - uv[:, 0], uv[:, 2] - uv[:, 0]
    blank = np.abs(d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0]) < 1e-9
    flat, key = _axis_uv(tri)
    uv[blank] = flat[blank]
    chart = _charts(tri, uv, np.where(blank, key + 1, 0))
    images, where, notes = [], np.zeros((len(faces), 3, 2)), []
    slot = np.zeros(len(faces), int)

    def add(sel):
        rgba, glow, p, twice = _chart_image(m, faces[sel], tri[sel], uv[sel], density)
        if twice > 0.02 and len(sel) > 1:
            return False
        slot[sel], where[sel] = len(images), p
        images.append((rgba, glow))
        return True

    for c in range(chart.max() + 1):
        sel = np.flatnonzero(chart == c)
        if not add(sel):                    # the source folds its UVs over themselves
            notes.append(f"part '{part['id']}': overlapping UVs were unfolded per triangle")
            uv[sel] = flat[sel]
            for k in sel:
                add(np.array([k]))
    closed = bool(proto.closed[np.unique(proto.component[faces])].all())
    a = np.concatenate([i[0][..., 3].ravel() for i in images])
    alpha = "translucent" if ((a > 0.02) & (a < 0.98)).any() else "cutout" if (a < 0.5).any() or not closed else "opaque"
    return {"part": part, "faces": faces, "images": images, "slot": slot, "uv": where, "alpha": alpha,
            "glow": any((g > 0).any() for _, g in images), "closed": closed, "notes": sorted(set(notes))}


def bones_of(mesh, faces):
    v = np.unique(mesh.faces[faces])
    return set(np.unique(mesh.joints[v][mesh.weights[v] > 0]).tolist())


def finish(proto, built, rects, size, names):
    """The `meshes` entry. rects: atlas place of every image, names: bone id by source bone index."""
    from .asset import num
    m, part, faces = proto.mesh, built["part"], built["faces"]
    f, tri = m.faces[faces], proto.tri[faces]
    fn = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    area = np.linalg.norm(fn, axis=1, keepdims=True)
    fn = fn / np.maximum(area, 1e-15)
    nrm = np.repeat(fn[:, None], 3, 1)
    if part["smooth"]:
        _, w = np.unique(np.round(tri.reshape(-1, 3), 6), axis=0, return_inverse=True)
        acc = np.zeros((w.max() + 1, 3))
        np.add.at(acc, w.reshape(-1), np.repeat(fn * area, 3, 0))
        nrm = acc[w.reshape(-1)]
        nrm = (nrm / np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-15)).reshape(-1, 3, 3)
    uv = built["uv"] + np.array([rects[k][:2] for k in built["slot"]], float)[:, None]
    bones = sorted(bones_of(m, faces))
    lookup = np.zeros(len(m.bones), int)
    lookup[bones] = np.arange(len(bones))
    j, w = m.joints[f].reshape(-1, MAX_INFLUENCES), m.weights[f].reshape(-1, MAX_INFLUENCES)
    j = np.where(w > 0, lookup[j], 0)
    row = np.round(np.c_[tri.reshape(-1, 3), nrm.reshape(-1, 3), uv.reshape(-1, 2), j, w], 6)
    uniq, first, index = np.unique(row, axis=0, return_index=True, return_inverse=True)
    order = np.argsort(first)               # keep the order of the file
    rank = np.argsort(order)
    r = uniq[order]
    r[:, 6:8] = r[:, 6:8].clip(0, size)
    r[:, 12:] /= r[:, 12:].sum(1, keepdims=True)
    return {"id": part["id"], "part": part["id"], "material": built["alpha"] + ("_glow" if built["glow"] else ""),
            "bones": [names[b] for b in bones], "positions": num(r[:, :3]), "normals": num(r[:, 3:6]),
            "uvs": num(r[:, 6:8], 4), "indices": rank[index.reshape(-1)].tolist(),
            "joints": r[:, 8:12].astype(int).tolist(), "weights": num(r[:, 12:])}


def skin(d, m, pose, matrices, rest):
    """Vertex positions of a `meshes` entry in a pose."""
    p = np.c_[np.array(m["positions"], float), np.ones(len(m["positions"]))]
    if pose is None:
        return p[:, :3]
    s = np.array([matrices[b] @ np.linalg.inv(rest[b]) for b in m["bones"]])
    return np.einsum("vk,vkij,vj->vi", np.array(m["weights"], float), s[np.array(m["joints"], int)], p)[:, :3]
