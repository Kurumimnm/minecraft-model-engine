"""Animation clips: reading glTF samplers, rebuilding them for the canonical bones, sampling and motion checks.

Canonical clips hold absolute local transforms with `step` or `linear` interpolation (rotations: slerp along the
shorter way). glTF CUBICSPLINE and curves that become non-linear in the canonical hierarchy are resampled until the
error is below the tolerance, so nothing plays differently from the source without being reported.
"""
from __future__ import annotations

import bisect
import fnmatch
from dataclasses import dataclass, field
from itertools import chain

import numpy as np
from scipy.spatial import cKDTree

from .errors import InputError
from .mathx import mat_to_quat, quat_to_mat

REST = {"translation": (0.0, 0.0, 0.0), "rotation": (0.0, 0.0, 0.0, 1.0), "scale": (1.0, 1.0, 1.0)}
JUMP = 1e-4                                 # seconds; a step next to smooth curves becomes a very fast change
MIN_STEP = 1 / 480
PAIRS = 60_000                              # cuboid pairs measured at once


@dataclass
class Sampler:
    mode: str                               # step | linear | cubic
    times: np.ndarray
    values: np.ndarray                      # (n, c), cubic: (n, 3, c) in-tangent, value, out-tangent

    def at(self, t):
        ts, v, rot = self.times, self.values, self.values.shape[-1] == 4
        i = bisect.bisect_right(ts, t) - 1
        if i < 0 or i >= len(ts) - 1:
            p = v[0 if i < 0 else -1]
            p = p[1] if self.mode == "cubic" else p
            return p / np.linalg.norm(p) if rot else p
        if self.mode == "step":
            return v[i]
        d = ts[i + 1] - ts[i]
        s = (t - ts[i]) / d
        if self.mode == "linear":
            return slerp(v[i], v[i + 1], s) if rot else v[i] + (v[i + 1] - v[i]) * s
        s2, s3 = s * s, s * s * s
        p = ((2 * s3 - 3 * s2 + 1) * v[i, 1] + d * (s3 - 2 * s2 + s) * v[i, 2]
             + (3 * s2 - 2 * s3) * v[i + 1, 1] + d * (s3 - s2) * v[i + 1, 0])
        return p / np.linalg.norm(p) if rot else p


@dataclass
class Rig:
    """The source hierarchy, kept to rebuild motion after conversion."""
    names: list
    parent: list
    rest: list                              # per node: dict of TRS, or a 4x4 matrix
    bone_nodes: list                        # node of every SourceMesh bone
    clips: list = field(default_factory=list)       # (name, {node: {channel: Sampler}})
    live: set = field(default_factory=set)  # nodes the scene shows
    matrix: np.ndarray = field(default_factory=lambda: np.eye(4))   # source to model space

    def local(self, i, tracks=None, t=0.0):
        r = self.rest[i]
        if isinstance(r, np.ndarray):
            return r
        v = dict(r)
        for k, s in (tracks or {}).get(i, {}).items():
            v[k] = s.at(t)
        m = np.eye(4)
        scale = np.array(v["scale"], float)
        scale[np.abs(scale) < 1e-4] = 1e-4  # hidden parts: keep the matrix invertible
        m[:3, :3] = quat_to_mat(v["rotation"]) * scale
        m[:3, 3] = v["translation"]
        return m

    def world(self, i, tracks=None, t=0.0, memo=None):
        memo = {} if memo is None else memo
        if i not in memo:
            m = self.local(i, tracks, t)
            memo[i] = m if self.parent[i] < 0 else self.world(self.parent[i], tracks, t, memo) @ m
        return memo[i]


def slerp(a, b, s):
    d = float(a @ b)
    if d < 0:
        b, d = -b, -d
    if d > 0.9995:
        q = a + (b - a) * s
    else:
        o = np.arccos(min(d, 1))
        q = (np.sin((1 - s) * o) * a + np.sin(s * o) * b) / np.sin(o)
    return q / np.linalg.norm(q)


def angle(a, b):
    """Degrees between two unit quaternions."""
    return float(np.degrees(2 * np.arccos(min(abs(float(a @ b)), 1))))


def read_gltf(g, nodes, parent, bone_nodes, name, warnings):
    def rest(n):
        if "matrix" in n:
            return np.array(n["matrix"], float).reshape(4, 4).T
        return {k: np.array(n.get(k, v), float) for k, v in REST.items()}

    rig = Rig([name(i) for i in range(len(nodes))], parent, [rest(n) for n in nodes], list(bone_nodes))
    for ci, a in enumerate(g.list("animations")):
        cname, tracks = a.get("name") or f"clip_{ci}", {}
        for c in a.get("channels", []):
            node, path = c["target"].get("node"), c["target"]["path"]
            if node is None:
                continue
            if path not in REST:
                warnings.append(f"clip '{cname}': '{path}' animation is not supported and was left out")
                continue
            if isinstance(rig.rest[node], np.ndarray):
                raise InputError(f"clip '{cname}': node '{name(node)}' has a matrix and cannot be animated")
            s = a["samplers"][c["sampler"]]
            mode = {"STEP": "step", "LINEAR": "linear", "CUBICSPLINE": "cubic"}.get(s.get("interpolation", "LINEAR"))
            if mode is None:
                raise InputError(f"clip '{cname}': unknown interpolation {s['interpolation']!r}")
            ts, v = g.accessor(s["input"]).reshape(-1).astype(float), g.accessor(s["output"]).astype(float)
            if not len(ts) or (np.diff(ts) <= 0).any() or not np.isfinite(ts).all() or not np.isfinite(v).all():
                raise InputError(f"clip '{cname}': key times must increase and values must be finite")
            if len(v) != len(ts) * (3 if mode == "cubic" else 1) or v.shape[1] != len(REST[path]):
                raise InputError(f"clip '{cname}': key times and values do not fit together")
            if mode == "cubic":
                v = v.reshape(len(ts), 3, -1)
            elif path == "rotation":
                v = v / np.linalg.norm(v, axis=1, keepdims=True)
            tracks.setdefault(node, {})[path] = Sampler(mode, ts, v)
        if tracks:
            rig.clips.append((cname, tracks))
        else:
            warnings.append(f"clip '{cname}' moves nothing and was left out")
    return rig


# ---------------------------------------------------------------- canonical clips

def convert_clips(rig: Rig, canon, world, cfg, slug, warnings):
    """canon: ordered {bone id: (source bone index or None, parent id or None)}, world: rest matrices by bone id.

    Returns ({clip id: clip}, report)."""
    a, ai = rig.matrix, np.linalg.inv(rig.matrix)
    node = {b: rig.bone_nodes[i] if i is not None else None for b, (i, _) in canon.items()}
    memo: dict = {}
    fix = {b: np.linalg.inv(a @ rig.world(n, memo=memo) @ ai) @ world[b] if n is not None else None
           for b, n in node.items()}
    out, report = {}, {}
    ptol, rtol = cfg["position_tolerance"], cfg["rotation_tolerance"]
    for name, tracks in rig.clips:
        if not any(fnmatch.fnmatch(name, p) for p in cfg["include"]):
            continue
        cid, k = slug(name), 2
        while cid in out:
            cid, k = f"{slug(name)}_{k}", k + 1
        start = float(min(s.times[0] for c in tracks.values() for s in c.values()))
        if start > 0 and cfg["trim_start"]:     # Blender starts at frame 1; the wait would stutter in every loop
            tracks = {n: {k: Sampler(s.mode, s.times - start, s.values) for k, s in c.items()}
                      for n, c in tracks.items()}
        end = float(max(s.times[-1] for c in tracks.values() for s in c.values()))
        if end <= 0:
            warnings.append(f"clip '{name}' has a single key at 0 and becomes a pose of 0.05 s")
            end = 0.05
        cache: dict = {}

        def matrix(b, t):
            if (b, t) not in cache:
                n = node[b]
                m = cache.setdefault(t, {})
                cache[b, t] = world[b] if n is None else a @ rig.world(n, tracks, t, m) @ ai @ fix[b]
            return cache[b, t]

        worst = 0.0

        def local(b, t):
            nonlocal worst
            p = canon[b][1]
            m = np.linalg.inv(matrix(p, t)) @ matrix(b, t) if p is not None else matrix(b, t)
            tr, q, s, shear = decompose(m)
            worst = max(worst, shear)
            return tr, q, s

        clip_tracks = []
        for b in canon:
            p, chain, i = canon[b][1], [], node[b]
            stop = node[p] if p is not None else None
            while i is not None and i >= 0 and i != stop:
                chain.append(i)
                i = rig.parent[i]
            used = [s for i in chain for s in tracks.get(i, {}).values()]
            if not used:
                continue
            steps = all(s.mode == "step" for s in used)
            times = {0.0, end}
            for s in used:
                for j, t in enumerate(s.times):
                    if 0 <= t <= end:
                        times.add(float(t))
                        if s.mode == "step" and not steps and j and t - JUMP > s.times[j - 1]:
                            times.add(float(t) - JUMP)
            times = sorted(times)
            keys = [local(b, t) for t in times]
            for c, ch in enumerate(("translation", "rotation", "scale")):
                tol = rtol if ch == "rotation" else ptol
                ts, vs = list(times), [k[c] for k in keys]
                if not steps:
                    ts, vs = refine(ts, vs, lambda t, b=b, c=c: local(b, t)[c], tol)
                ts, vs = reduce_keys(ts, vs, steps, tol)
                rest = _rest_local(world, canon, b)
                if all(differ(v, rest[c]) < 1e-6 for v in vs):
                    continue
                if len(vs) == 2 and differ(vs[0], vs[1]) < 1e-6:
                    ts, vs = ts[:1], vs[:1]
                if ch == "rotation":        # neighbouring keys on the same side reads better and costs nothing
                    for j in range(1, len(vs)):
                        if vs[j] @ vs[j - 1] < 0:
                            vs[j] = -vs[j]
                clip_tracks.append({"bone": b, "channel": ch, "interpolation": "step" if steps else "linear",
                                    "times": [round(float(t), 6) for t in ts],
                                    "values": [[round(float(x), 9 if ch == "rotation" else 6) + 0.0 for x in v]
                                               for v in vs]})
        if worst > 2e-3:
            raise InputError(f"clip '{name}': turning a bone under an unevenly scaled parent shears it, which bones "
                             "cannot express; apply the scale in the source before exporting")
        closed = _closed(clip_tracks)
        forced = any(fnmatch.fnmatch(name, p) for p in cfg["loop"])
        once = any(fnmatch.fnmatch(name, p) for p in cfg["once"])
        loop = forced or (closed and not once)
        if forced and not closed:
            warnings.append(f"clip '{name}' is set to loop, but its last pose differs from the first")
        out[cid] = {"schemaVersion": 1, "duration": round(end, 6), "loop": loop, "tracks": clip_tracks, "events": []}
        report[cid] = {"source": name, "duration": round(end, 4), "loop": loop, "tracks": len(clip_tracks),
                       "trimmed": round(start, 4) if cfg["trim_start"] else 0.0,
                       "keys": sum(len(t["times"]) for t in clip_tracks),
                       "resampled": sorted({s.mode for c in tracks.values() for s in c.values()} - {"linear", "step"})}
    return out, report


def _rest_local(world, canon, b):
    p = canon[b][1]
    return decompose(np.linalg.inv(world[p]) @ world[b] if p is not None else world[b])


def decompose(m):
    """Translation, unit quaternion, scale and how far the matrix is from being exactly that."""
    l = m[:3, :3]
    s = np.linalg.norm(l, axis=0)
    r = l / s
    if np.linalg.det(r) < 0:
        raise InputError("a clip mirrors a bone (negative scale), which is not supported")
    shear = float(np.abs(r.T @ r - np.eye(3)).max()) if s.min() > 1e-3 else 0.0
    u, _, vt = np.linalg.svd(r)
    return m[:3, 3], mat_to_quat(u @ vt), s, shear


def differ(a, b):
    return angle(a, b) if len(a) == 4 else float(np.linalg.norm(np.asarray(a) - b))


def mix(a, b, s):
    return slerp(a, b, s) if len(a) == 4 else a + (b - a) * s


def refine(ts, vs, value, tol):
    """Adds keys until straight interpolation follows the true curve."""
    out_t, out_v = [ts[0]], [vs[0]]

    def fill(t0, v0, t1, v1):
        if t1 - t0 > MIN_STEP and any(differ(mix(v0, v1, s), value(t0 + (t1 - t0) * s)) > tol for s in (.25, .5, .75)):
            tm = (t0 + t1) / 2
            vm = value(tm)
            fill(t0, v0, tm, vm)
            fill(tm, vm, t1, v1)
        else:
            out_t.append(t1)
            out_v.append(v1)

    for i in range(len(ts) - 1):
        fill(ts[i], vs[i], ts[i + 1], vs[i + 1])
    return out_t, out_v


def reduce_keys(ts, vs, step, tol):
    """Drops keys the neighbours already explain (Douglas-Peucker with interpolation error)."""
    if step:
        keep = [0, *(i for i in range(1, len(ts)) if differ(vs[i], vs[i - 1]) > 1e-9)]
        return [ts[i] for i in keep], [vs[i] for i in keep]
    keep, todo = {0, len(ts) - 1}, [(0, len(ts) - 1)]
    while todo:
        i, j = todo.pop()
        if j - i < 2:
            continue
        err = [differ(mix(vs[i], vs[j], (ts[k] - ts[i]) / (ts[j] - ts[i])), vs[k]) for k in range(i + 1, j)]
        k = int(np.argmax(err))
        if err[k] > tol / 4:
            keep.add(i + 1 + k)
            todo += [(i, i + 1 + k), (i + 1 + k, j)]
    keep = sorted(keep)
    return [ts[i] for i in keep], [vs[i] for i in keep]


def _closed(tracks):
    return bool(tracks) and all(t["interpolation"] == "step" or
                                differ(np.array(t["values"][0]), np.array(t["values"][-1]))
                                < (0.5 if t["channel"] == "rotation" else 0.005) for t in tracks)


# ---------------------------------------------------------------- playing

def sample(d, clip, t):
    """Local transforms {bone: (translation, rotation, scale)} of the asset at a time; mirrors the Java runtime."""
    t = t % clip["duration"] if clip["loop"] else min(max(t, 0.0), clip["duration"])
    pose = {b["id"]: [np.array(b["translation"], float), np.array(b["rotation"], float), np.array(b["scale"], float)]
            for b in d["bones"]}
    for tr in clip["tracks"]:
        s = Sampler(tr["interpolation"], tr["times"], np.array(tr["values"], float))
        pose[tr["bone"]][("translation", "rotation", "scale").index(tr["channel"])] = s.at(t)
    return pose


def validate_clip(name, clip, bones):
    """Problems the schema cannot express."""
    errs, seen = [], set()
    for t in clip["tracks"]:
        w = f"clip '{name}', {t['bone']}.{t['channel']}"
        if t["bone"] not in bones:
            errs.append(f"{w}: unknown bone")
        if (t["bone"], t["channel"]) in seen:
            errs.append(f"{w}: defined twice")
        seen.add((t["bone"], t["channel"]))
        ts, n = t["times"], 4 if t["channel"] == "rotation" else 3
        if len(ts) != len(t["values"]) or any(len(v) != n for v in t["values"]):
            errs.append(f"{w}: times and values do not fit together")
            continue
        if any(b <= a for a, b in zip(ts, ts[1:])) or ts[0] < 0 or ts[-1] > clip["duration"] + 1e-6:
            errs.append(f"{w}: times must increase within the duration")
        if n == 4 and np.abs(np.linalg.norm(t["values"], axis=1) - 1).max() > 1e-3:
            errs.append(f"{w}: rotation is not a unit quaternion")
    if any(e["time"] > clip["duration"] for e in clip["events"]):
        errs.append(f"clip '{name}': event after the end")
    return errs


# ---------------------------------------------------------------- motion checks

LIMITS = {"gap": 0.03125, "penetration": 0.15, "turn_speed": 1080.0, "stretch": 1.6}


def _sat(c0, a0, h0, c1, a1, h1):
    """Signed distance of oriented boxes over axis 0: > 0 a lower bound of the gap, < 0 the overlap depth."""
    axes = [np.moveaxis(a0, -1, -2), np.moveaxis(a1, -1, -2)]
    cr = np.cross(axes[0][:, :, None], axes[1][:, None]).reshape(len(c0), 9, 3)
    n = np.linalg.norm(cr, axis=-1, keepdims=True)
    ax = np.concatenate([*axes, cr / np.maximum(n, 1e-9)], 1)
    good = np.concatenate([np.ones((len(c0), 6), bool), n[..., 0] > 1e-5], 1)
    r0 = np.abs(np.einsum("nka,nab->nkb", ax, a0) * h0[:, None]).sum(-1)
    r1 = np.abs(np.einsum("nka,nab->nkb", ax, a1) * h1[:, None]).sum(-1)
    sep = np.abs(np.einsum("nka,na->nk", ax, c1 - c0)) - r0 - r1
    return np.where(good, sep, -np.inf).max(1)


def _meeting(centre, reach, group):
    """(i, j) with i < j, in order: spheres of different groups that overlap in any frame."""
    n = centre.shape[1]
    found = np.zeros(n * n, bool)               # 200 MB for 14,000 cuboids, far less than a list of pairs
    for c, r in zip(centre, reach):
        # the larger sphere looks for the smaller ones, so one big cuboid does not widen everybody's search
        hits = cKDTree(c).query_ball_point(c, 2 * r * (1 + 1e-9), return_sorted=False)
        a = np.repeat(np.arange(n), np.fromiter(map(len, hits), np.int64, n))
        b = np.fromiter(chain.from_iterable(hits), np.int64, len(a))
        ok = (group[a] != group[b]) & (r[b] <= r[a])
        a, b = a[ok], b[ok]
        ok = ((c[a] - c[b]) ** 2).sum(1) < (r[a] + r[b]) ** 2
        found[np.minimum(a, b)[ok] * n + np.maximum(a, b)[ok]] = True
    found = np.flatnonzero(found)
    return found // n, found % n


def _line(b, parent):
    while b is not None:
        yield b
        b = parent[b]


def check_motion(d, clip, fps=60, limits=LIMITS):
    """Frame by frame: joints that come apart, parts pushed into each other, sudden turns and loop jumps."""
    from .asset import bone_matrices, shown
    d = shown(d)
    n = max(int(round(clip["duration"] * fps)), 1)
    times = np.arange(n + 1) / n * clip["duration"]
    raw = {**clip, "loop": False}                       # the last frame is the end, not the start again
    poses = [sample(d, raw, t) for t in times]
    ids = [b["id"] for b in d["bones"]]
    parent = {b["id"]: b["parent"] for b in d["bones"]}
    mats = [bone_matrices(d)] + [bone_matrices(d, p) for p in poses]
    issues = []
    # what swells, folds away or appears is not measured against the shape it has at rest
    odd = {t["bone"] for t in clip["tracks"] if t["channel"] == "scale" and np.abs(np.array(t["values"], float) - 1).max() > 0.25}
    for b in d["bones"] * bool(odd):
        if any(a in odd for a in _line(b["id"], parent)):
            odd.add(b["id"])

    for b in ids:                                       # sudden turns, on the shortest way as in the game
        q = np.array([p[b][1] for p in poses])
        turn = np.degrees(2 * np.arccos(np.clip(np.abs((q[1:] * q[:-1]).sum(1)), 0, 1))) * fps
        if turn.max() > limits["turn_speed"]:
            i = int(turn.argmax())
            issues.append({"kind": "sudden_turn", "bone": b, "time": round(float(times[i]), 3),
                           "degrees_per_second": round(float(turn[i]), 1)})
        if clip["loop"]:
            jump, step = angle(q[0], q[-1]), float(np.linalg.norm(poses[0][b][0] - poses[-1][b][0]))
            if jump > 1 or step > 0.01:
                issues.append({"kind": "loop_jump", "bone": b, "degrees": round(jump, 2), "blocks": round(step, 4)})

    from .meshpart import skin
    for m in (m for m in d["meshes"] if not odd & set(m["bones"])):      # torn or squashed cloth shows as long edges
        ix = np.array(m["indices"], int).reshape(-1, 3)
        e = np.unique(np.sort(np.vstack([ix[:, [0, 1]], ix[:, [1, 2]], ix[:, [2, 0]]]), 1), axis=0)
        p = np.array(m["positions"], float)
        long = np.linalg.norm(p[e[:, 0]] - p[e[:, 1]], axis=1)
        e, long = e[long > 1e-4], long[long > 1e-4]
        worst = (0.0, 0.0)
        for f, x in enumerate(mats[1:]):
            q = skin(d, m, poses[f], x, mats[0])
            r = float((np.linalg.norm(q[e[:, 0]] - q[e[:, 1]], axis=1) / long).max())
            worst = max(worst, (r, float(times[f])))
        if worst[0] > limits["stretch"]:
            issues.append({"kind": "mesh_stretch", "part": m["part"], "factor": round(worst[0], 2),
                           "time": round(worst[1], 3)})

    cubs = d["cuboids"]
    if not cubs:
        return issues
    w = np.array([[m[c["bone"]] for c in cubs] for m in mats])          # frame, cuboid, 4, 4
    cen, rot = np.array([c["center"] for c in cubs], float), np.array([quat_to_mat(c["rotation"]) for c in cubs])
    size = np.array([c["size"] for c in cubs], float) / 2
    centre = np.einsum("fcab,cb->fca", w[..., :3, :3], cen) + w[..., :3, 3]
    axes = np.einsum("fcab,cbd->fcad", w[..., :3, :3], rot)
    length = np.linalg.norm(axes, axis=2)
    axes, half = axes / length[:, :, None], size * length

    bone = [c["bone"] for c in cubs]
    names = sorted(set(bone))
    of = np.array([names.index(b) for b in bone])
    if len(names) < 2:
        return issues
    # only cuboids of different bones whose surrounding spheres ever meet can touch
    i, j = _meeting(centre, np.linalg.norm(half, axis=2) + 0.011, of)
    if not len(i):
        return issues

    def distances(f, sel):
        a, b = i[sel], j[sel]
        if len(a) > PAIRS:
            return np.concatenate([_dist(f, a[k:k + PAIRS], b[k:k + PAIRS]) for k in range(0, len(a), PAIRS)])
        return _dist(f, a, b)

    def _dist(f, a, b):
        return _sat(centre[f, a], axes[f, a], half[f, a], centre[f, b], axes[f, b], half[f, b])

    reach = np.linalg.norm(half, axis=2) + 0.011
    rest = distances(0, slice(None))
    joint: dict = {}
    for k in np.flatnonzero(rest < 0.02):
        a, b = bone[i[k]], bone[j[k]]
        if (parent[a] == b or parent[b] == a) and a not in odd and b not in odd:
            joint.setdefault((a, b) if parent[a] == b else (b, a), []).append(k)
    kin = np.array([[parent[x] == y or parent[y] == x for y in names] for x in names])
    still = np.array([n not in odd for n in names])
    free = np.flatnonzero(~kin[of[i], of[j]] & still[of[i]] & still[of[j]])
    gap = {k: (0.0, 0.0) for k in joint}
    deep: dict = {}
    for f in range(1, len(mats)):
        for key, pairs in joint.items():
            g = float(distances(f, np.array(pairs)).min())
            if g > gap[key][0]:
                gap[key] = (g, float(times[f - 1]))
        # deeper than allowed is impossible while the surrounding spheres overlap less than that
        now = free[np.linalg.norm(centre[f, i[free]] - centre[f, j[free]], axis=1)
                   < reach[f, i[free]] + reach[f, j[free]] - limits["penetration"]] if len(free) else free
        if len(now):
            depth = -distances(f, now)
            extra = depth - np.maximum(-rest[now], 0)
            for k in np.flatnonzero((depth > 0) & (extra > limits["penetration"])):
                key = (cubs[i[now[k]]]["part"], cubs[j[now[k]]]["part"])
                if extra[k] > deep.get(key, (0, 0))[0]:
                    deep[key] = (float(extra[k]), float(times[f - 1]))
    issues += [{"kind": "joint_gap", "bone": a, "parent": b, "blocks": round(g, 4), "time": round(t, 3)}
               for (a, b), (g, t) in gap.items() if g > limits["gap"]]
    issues += [{"kind": "penetration", "parts": list(k), "blocks": round(g, 4), "time": round(t, 3)}
               for k, (g, t) in deep.items()]
    return issues
