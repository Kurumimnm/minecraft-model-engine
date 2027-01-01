"""Cuboids that are already cuboids: read from a prototype as they are, instead of being fitted again.

strategy: exact. Every separate piece of the part must be a box; its place, size, turn and every texel are kept.
"""
from __future__ import annotations

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from . import geometry as geo
from .bake import FACES, face_quad, face_texels
from .errors import InputError
from .mathx import near_identity
from .shading import sample

TOLERANCE = 2e-4                # share of the diagonal; float32 files are not better


def _box(tri):
    """The box these triangles are, or None. Sides may be missing, corners may not."""
    p = tri.reshape(-1, 3)
    n, area = geo.normals(tri)
    size = float(np.linalg.norm(np.ptp(p, axis=0)))
    if len(tri) > 12 or size <= 0:
        return None
    n = n[np.argsort(-area, kind="stable")]
    axes = [n[0]]
    for v in n[1:]:
        if all(abs(v @ a) < 2e-3 for a in axes):
            axes.append(v)
    if len(axes) < 2:
        return None
    a, b = axes[0], axes[1] - axes[0] * (axes[0] @ axes[1])
    b /= np.linalg.norm(b)
    r = near_identity(np.stack([a, b, np.cross(a, b)], 1))
    if np.abs(r - np.eye(3)).max() < 2e-5:
        r = np.eye(3)
    lo, hi = geo.box_in(p, r)
    q = p @ r
    off = np.minimum(np.abs(q - lo), np.abs(q - hi))
    if (hi - lo).min() < 1e-5 or off.max() > max(size * TOLERANCE, 2e-6):
        return None
    if len(np.unique(((q - lo) > (hi - lo) / 2) @ [1, 2, 4])) < 8:
        return None
    return geo.Box.of(r, lo, hi)


def _images(mesh, faces, tri, box, density):
    """{face: (rgba, glow) or None when the side is missing}, texel for texel as in the source."""
    out = {}
    n, _ = geo.normals(tri)
    for face in FACES:
        quad = face_quad(box, face)
        out_ = box.rot @ np.array(FACES[face][0], float)
        mine = np.flatnonzero((n @ out_ > 0.99) & (np.abs((tri - quad[0]) @ out_).max(1) < np.linalg.norm(box.size) * 1e-3))
        if not len(mine):
            mine = np.flatnonzero((n @ out_ < -0.99) & (np.abs((tri - quad[0]) @ out_).max(1) < np.linalg.norm(box.size) * 1e-3))
        if not len(mine):
            out[face] = None
            continue
        uv = mesh.uvs[faces[mine]]
        tex = mesh.materials[mesh.face_material[faces[mine[0]]]].texture
        e = np.concatenate([uv[:, 1] - uv[:, 0], uv[:, 2] - uv[:, 0]]).reshape(2, -1, 2)
        if tex is not None and (np.abs(e[0, :, 0] * e[1, :, 1] - e[0, :, 1] * e[1, :, 0]) > 1e-12).all():
            # the texture coordinates are linear on the side: how many texels does each direction cross?
            s = np.concatenate([tri[mine][:, 1] - tri[mine][:, 0], tri[mine][:, 2] - tri[mine][:, 0]]).reshape(2, -1, 3)
            way = np.stack([quad[3] - quad[0], quad[1] - quad[0]])
            ab = np.linalg.lstsq(s[:, 0].T, way.T, rcond=None)[0].T
            step = ab @ e[:, 0] * [tex.shape[1], tex.shape[0]]
            w, h = (max(1, int(np.floor(np.linalg.norm(x) + 0.5))) for x in step)
            gx, gy = (np.arange(w) + 0.5) / w, (np.arange(h) + 0.5) / h
            pos = (quad[0] + gx[None, :, None] * way[0] + gy[:, None, None] * way[1])
        else:
            pos, _ = face_texels(box, face, density)
            h, w = pos.shape[:2]
        flat = pos.reshape(-1, 3)
        best, bary = np.full(len(flat), -np.inf), np.zeros((len(flat), 3))
        which = np.zeros(len(flat), int)
        for k in mine:
            a, b, c = tri[k]
            m = np.stack([b - a, c - a], 1)
            x = np.linalg.lstsq(m, (flat - a).T, rcond=None)[0].T
            bc = np.c_[1 - x.sum(1), x]
            low = bc.min(1)
            win = low > best + 1e-9
            best[win], bary[win], which[win] = low[win], bc[win], k
        bary = np.clip(bary, 0, None)
        bary /= bary.sum(1, keepdims=True)
        rgba, glow = sample(mesh, faces[which], bary)
        out[face] = rgba.reshape(h, w, 4), glow.reshape(h, w, 3)
    return out


def read(proto, part, faces, density):
    """[(bone, box, images)] in the order of the file."""
    m, out = proto.mesh, []
    size = float(np.ptp(proto.tri, (0, 1)).max())
    for node in dict.fromkeys(m.face_node[faces].tolist()):
        here = faces[m.face_node[faces] == node]
        f = geo.weld(m.vertices, m.faces[here], max(size * 1e-6, 1e-9))
        ids, f = np.unique(f, return_inverse=True)
        f = f.reshape(-1, 3)
        e = np.vstack([f[:, [0, 1]], f[:, [1, 2]]])
        _, lab = connected_components(coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), (len(ids),) * 2), False)
        group = lab[f[:, 0]]
        for g in dict.fromkeys(group.tolist()):
            mine = here[group == g]
            tri = proto.tri[mine]
            box = _box(tri)
            bones = np.unique(m.face_bone[mine])
            if box is None or len(bones) > 1:
                what = "is not a box any more" if box is None else "hangs on more than one bone"
                raise InputError(f"part '{part['id']}' is kept exactly, but '{m.node_names[node]}' {what}. Make it a box "
                                 "on one bone, or give the part strategy: auto to have cuboids fitted to it")
            out.append((int(bones[0]), box, _images(m, mine, tri, box, density)))
    return out
