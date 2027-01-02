"""Which bone carries which face, checked against the clips.

A skinned surface stretches between bones; cuboids cannot. A scrap of cloth or armour whose strongest weight happens to
belong to another bone than everything around it would fly off as soon as the model moves."""
from __future__ import annotations

import logging

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from . import geometry as geo

log = logging.getLogger("model_factory")
SCRAP = 0.02            # share of the surface below which a patch may change its bone
TEAR = 0.012            # share of the model size its edge may open


def poses(rig, count=4):
    """[pose, bone, 4, 4]: how far every bone has moved from rest, at moments spread over all clips."""
    a, ai, rest = rig.matrix, np.linalg.inv(rig.matrix), {}
    back = [np.linalg.inv(rig.world(n, memo=rest)) @ ai for n in rig.bone_nodes]
    out = []
    for _, tracks in rig.clips:
        times = [t for c in tracks.values() for s in c.values() for t in (s.times[0], s.times[-1])]
        for i in range(count):
            t, memo = min(times) + (max(times) - min(times)) * (i + 0.5) / count, {}
            out.append([a @ rig.world(n, tracks, t, memo) @ b for n, b in zip(rig.bone_nodes, back)])
    return np.array(out)


def regroup(proto):
    """Moves scraps to the bone of a neighbour where that keeps the surface together. Returns the number of faces moved."""
    m = proto.mesh
    if not m.rig or not m.rig.clips or len(m.bones) < 2:
        return 0
    w, size = proto.welded, float(np.ptp(proto.tri, (0, 1)).max())
    move = poses(m.rig)
    n, f = int(w.max()) + 1, len(w)
    e = np.sort(np.stack([w[:, [0, 1]], w[:, [1, 2]], w[:, [2, 0]]], 1).reshape(-1, 2), 1)
    key, own = e[:, 0] * n + e[:, 1], np.repeat(np.arange(f), 3)
    order = np.argsort(key, kind="stable")
    same = np.flatnonzero(key[order][1:] == key[order][:-1])
    one, two, edge = own[order][same], own[order][same + 1], e[order[same]]
    at = np.zeros((n, 3))
    at[w.reshape(-1)] = proto.tri.reshape(-1, 3)
    long = np.linalg.norm(at[edge[:, 0]] - at[edge[:, 1]], axis=1) + 1e-9
    mid = np.c_[at[edge].mean(1), np.ones(len(edge))]
    area = geo.normals(proto.tri)[1]
    area = area / area.sum()
    centre = np.c_[proto.tri.mean(1), np.ones(f)]
    bone, moved = m.face_bone.copy(), np.zeros(f, bool)
    skin = np.zeros((len(move), len(m.vertices), 3))        # where the prototype itself goes
    v = np.c_[m.vertices, np.ones(len(m.vertices))]
    for k in range(m.joints.shape[1]):
        for p in range(len(move)):
            skin[p] += m.weights[:, k, None] * np.einsum("nij,nj->ni", move[p][m.joints[:, k]], v)[:, :3]
    skin = skin[:, m.faces].mean(2)

    def opening(edges, x, others):
        """How far the seam opens when this side is on bone x."""
        d = np.einsum("pij,nj->pni", move[:, x, :3], mid[edges]) - np.einsum("pnij,nj->pni", move[:, others, :3], mid[edges])
        return float(np.average(np.linalg.norm(d, axis=2).max(0), weights=long[edges])) / size

    for _ in range(12):
        inside = bone[one] == bone[two]
        _, patch = connected_components(coo_matrix((np.ones(inside.sum()), (one[inside], two[inside])), (f, f)), False)
        big = np.bincount(patch, area)
        seam = np.flatnonzero(~inside)
        touching: dict[int, list] = {}
        for s in seam:
            for mine, there in ((one[s], two[s]), (two[s], one[s])):
                if big[patch[mine]] < SCRAP:
                    touching.setdefault(int(patch[mine]), []).append((s, int(there)))
        busy, changed = set(), 0
        for p in sorted(touching, key=lambda p: (big[p], p)):
            ix, there = (np.array(x) for x in zip(*touching[p]))
            if p in busy or busy & set(patch[there].tolist()):
                continue                    # its neighbour has just moved; look again in the next round
            faces = np.flatnonzero(patch == p)
            now = int(bone[faces[0]])
            if opening(ix, now, bone[there]) < TEAR:
                continue

            def cost(x):
                far = np.einsum("pij,nj->pni", move[:, x, :3], centre[faces]) - skin[:, faces]
                far = float(np.average(np.linalg.norm(far, axis=2).max(0), weights=area[faces] + 1e-12)) / size
                return 1.3 * opening(ix, x, bone[there]) + far        # a gap looks worse than cloth that hangs back

            best = min([now, *sorted(set(bone[there].tolist()))], key=cost)
            if best != now and cost(best) < cost(now) * 0.9:
                bone[faces], moved[faces] = best, True
                busy.add(p)
                changed += len(faces)
        if not changed:
            break
    m.face_bone = bone
    return int((moved).sum())
