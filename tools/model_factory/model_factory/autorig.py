"""Suggests a skeleton for a model without bones, from its shape alone.

The inside of the model is filled with cells. Seen from its middle, everything that sticks out is a limb: going from
far to near, the cells fall into separate pieces, and where two of them meet, both limbs begin. What a limb is follows
from where it points: down to the ground a leg, up or forward in the middle the head, to the rear a tail, to both
sides arms or wings. The result is a rig a person can read and correct (see skeleton.py); nothing is hidden in it.

Limits, reported instead of guessed around: arms that lie flat against the trunk of a one-piece model cannot be seen,
and neither can limbs that are shorter than they are thick.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

import numpy as np
import yaml
from scipy import ndimage
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components, dijkstra
from scipy.spatial import cKDTree

from . import asset, skeleton
from . import geometry as geo
from .errors import ConfigError

log = logging.getLogger("model_factory")
TEMPLATES = ("auto", "biped", "quadruped", "multiped", "flyer", "serpent", "chain", "machine", "simple")
LEVELS = 110


@dataclass
class Limb:
    """path: cells from the trunk to the end; width: its usual thickness."""
    path: np.ndarray
    width: float
    region: np.ndarray                      # cells
    reach: float                            # how far it sticks out
    girth: float = 0.0                      # side of a square with the same cross-section
    cut: np.ndarray | None = None           # across this direction it leaves the trunk, when there is a clear edge
    kind: str = ""
    side: str = ""                          # l, r or nothing
    name: str = ""

    @property
    def root(self):
        return self.path[0]

    @property
    def end(self):
        return self.path[-1]

    @property
    def length(self):
        return float(np.linalg.norm(np.diff(self.path, axis=0), axis=1).sum())

    def at(self, s):
        """The place a share s of the way from root to end."""
        d = np.r_[0, np.cumsum(np.linalg.norm(np.diff(self.path, axis=0), axis=1))]
        return np.array([np.interp(s * d[-1], d, self.path[:, k]) for k in range(3)])


@dataclass
class Branch:
    tip: int
    kids: list = field(default_factory=list)
    level: float = 0.0
    cells: np.ndarray | None = None


# ---------------------------------------------------------------- finding limbs

def _middle(inside):
    """The cell with the shortest way to all others: inside the trunk, whatever the limbs do."""
    n = len(inside.at)
    some = np.random.default_rng(0).choice(n, min(n, 96), replace=False)
    return int(dijkstra(inside.graph, False, np.sort(some)).mean(0).argmin())


def _tree(inside, far):
    """What sticks out, as a tree of branches: pieces of the model farther away than a falling level."""
    a, b, c = inside.a, inside.b, inside.cell
    low = np.minimum(far[a], far[b])
    alive, was = [], None
    for v in np.linspace(far.max(), 0, LEVELS + 1)[1:]:
        on, e = far >= v, low >= v
        _, lab = connected_components(coo_matrix((np.ones(e.sum()), (a[e], b[e])), (len(far),) * 2), False)
        lab[~on] = -1
        groups = {}
        for x in alive:
            groups.setdefault(int(lab[x.tip]), []).append(x)
        known = set(groups)
        size = np.bincount(lab[on])
        for i in np.flatnonzero(size):
            if i not in known:
                here = np.flatnonzero(lab == i)
                groups[int(i)] = [Branch(int(here[far[here].argmax()]))]
        alive = []
        for g in groups.values():
            strong = []
            if len(g) > 1:
                for x in g:
                    here = was == was[x.tip]
                    out = far[x.tip] - v
                    wide = np.sqrt(here.sum() * c ** 3 / max(out, c))
                    if out >= max(0.06 * far.max(), 0.7 * wide):
                        x.level, x.cells = v, np.flatnonzero(here)
                        strong.append(x)
            if len(strong) > 1:
                top = max(strong, key=lambda x: far[x.tip])
                alive.append(Branch(top.tip, strong))
            else:
                alive.append(strong[0] if strong else max(g, key=lambda x: far[x.tip]))
        was = lab
    return alive


def _leaves(b, inside, far, ground, top=True):
    """Limbs of a branch. Several short things on a longer stem, such as horns on a head, belong to the stem."""
    if not b.kids:
        return [] if top and b.cells is None else [b]
    if not top:
        flat, todo = [], list(b.kids)
        while todo:
            k = todo.pop()
            flat, todo = (flat, todo + k.kids) if k.kids else (flat + [k], todo)
        base = min(k.level for k in b.kids)
        out = sorted((far[k.tip] - base for k in flat), reverse=True)
        feet = any(inside.place[k.tip][1] < ground for k in flat)
        stem = base - b.level                   # toes at the end of a leg, as long as they are shorter than it
        if out[1] < 0.3 * far.max() and b.level < base and (not feet or stem > 1.2 * out[0]):
            return [b]
    return [x for k in b.kids for x in _leaves(k, inside, far, ground, False)]


def _smooth(p, rounds=6):
    p = p.copy()
    for _ in range(rounds):
        p[1:-1] = (p[:-2] + 2 * p[1:-1] + p[2:]) / 4
    return p


def _way(inside, start):
    """Paths from start that keep to the middle of what they pass through."""
    r = np.maximum(inside.radius, inside.cell * 0.5)
    thin = inside.cell * 4 / np.minimum(r[inside.a], r[inside.b])
    return dijkstra(inside.weighted(inside.w * (0.15 + thin ** 2)), False, start, return_predecessors=True)[1]


def _walk(back, i):
    out = [i]
    while back[out[-1]] >= 0:
        out.append(int(back[out[-1]]))
    return np.array(out)


def _edge(inside, path, stop, wide, tip):
    """(joint, cells of the path that stay, direction across the cut or None): near the estimate, where one slice of the model fits the next one least."""
    c, here = inside.cell, inside.place[path[stop - 1]]
    i = stop - 1 - int(1.5 * wide / c)
    far = inside.place[path[i]] if i > 0 else tip
    ax = int(np.abs(far - here).argmax())
    sign = 1 if far[ax] > here[ax] else -1
    deep = float(inside.radius[path[stop - 1]])     # the estimate lies about this far inside the trunk
    ok = range(max(stop - 1 - int((wide + 1.5 * deep) / c), 1), min(stop + int(1.2 * wide / c), len(path) - 1))
    shape = {}

    def cut(i):
        if i not in shape:
            at = inside.at[path[i]]
            lab, _ = ndimage.label(inside.solid.take(at[ax], ax), np.ones((3, 3)))
            shape[i] = lab == lab[tuple(np.delete(at, ax))]
        return shape[i]

    tried = []
    for i in ok:                                # i is nearer to the end of the limb than j
        j = next((k for k in range(i + 1, min(i + 8, len(path))) if (inside.at[path[i]][ax] - inside.at[path[k]][ax]) * sign >= 2), None)
        if j is None:
            continue
        a, b = cut(i), cut(j)
        tried.append(((a & b).sum() / (a | b).sum(), i, j))
    if not tried or min(tried)[0] > 0.7:
        return here, stop, None
    best = next(t for t in tried if t[0] <= min(tried)[0] + 0.15)       # the outermost of nearly equal ones
    _, i, j = best
    a = cut(i)
    both = a & cut(j)
    p = np.argwhere(both if both.any() else a).mean(0)
    at = np.insert(p, ax, inside.at[path[j]][ax] + sign / 2)
    return inside.lo + (at + 0.5) * c, max(i, 2), np.eye(3)[ax] * sign


def limbs(inside):
    """([limb], cell in the middle, number of tips too small to be one)."""
    mid = _middle(inside)
    far = dijkstra(inside.graph, False, mid)
    lo, hi = inside.place.min(0), inside.place.max(0)
    ground = lo[1] + 0.07 * (hi[1] - lo[1])
    found = [x for b in _tree(inside, far) for x in _leaves(b, inside, far, ground)]
    back, out = _way(inside, mid), []
    for b in found:
        cells = b.cells
        wide = np.sqrt(len(cells) * inside.cell ** 3 / max(far[b.tip] - b.level, inside.cell))
        end = cells[far[cells] >= far[b.tip] - 0.6 * wide]
        if b.kids:                              # horns and the like: aim at what they grow from
            end = cells[far[cells] >= min(k.level for k in b.kids) - 0.3 * wide]
            end = end[inside.radius[end] > 0.4 * inside.radius[end].max()]
        tip = int(end[inside.radius[end].argmax()])
        path = _walk(back, tip)                 # from the end inwards
        r, in_it = inside.radius[path], far[path] >= b.level
        n = max(int(in_it.sum()), 2)
        own = float(np.median(r[:max(int(n * 0.8), 2)]))
        stop, body = n, float(r[n:].max(initial=own))
        if body > own * 1.3:                    # where it gets clearly thicker, the trunk has begun
            thick = np.flatnonzero((r > (own + body) / 2) & (np.arange(len(r)) > n * 0.3))
            if len(thick):
                stop = int(thick[0])
        else:                                   # or the limb is the thick one and begins at the narrow place behind it
            near = r[n:n + max(int(1.5 * wide / inside.cell), 2)]
            edge = float(r[max(n - max(int(wide / inside.cell), 3), 0):n].max())
            if len(near) and near.min() < 0.85 * edge:
                stop = n + int(np.flatnonzero(near <= 1.12 * near.min())[0])
        joint, stop, cut = _edge(inside, path, max(stop, 2), wide, inside.place[end].mean(0))
        line = _smooth(np.vstack([joint[None], inside.place[path[:stop]][::-1]]))
        line = np.vstack([line, inside.place[end].mean(0)[None]])
        out.append(Limb(line, max(2 * own, inside.cell), cells[far[cells] >= b.level], float(far[b.tip] - b.level), float(wide), cut))
    size = float((hi - lo).max())
    keep = [l for l in out if len(l.region) > 0.012 * len(far) or l.reach > 0.15 * size]
    return keep, mid, len(out) - len(keep)


# ---------------------------------------------------------------- what they are

def _symmetric(inside):
    """The x of the mirror plane, or None."""
    x = (inside.place[:, 0].min() + inside.place[:, 0].max()) / 2
    d, _ = cKDTree(inside.place).query(inside.place * [-1, 1, 1] + [2 * x, 0, 0])
    return float(x) if np.quantile(d, 0.97) <= 1.5 * inside.cell else None


def _pairs(items, x0, size):
    """Mirrored partners, nearest first."""
    todo, out = list(range(len(items))), []
    cand = []
    for i in todo:
        for j in todo:
            if j <= i or (items[i].end[0] - x0) * (items[j].end[0] - x0) > 0:
                continue
            flip = [-1, 1, 1]
            d = sum(float(np.linalg.norm((p - [x0, 0, 0]) * flip - (q - [x0, 0, 0])))
                    for p, q in ((items[i].end, items[j].end), (items[i].root, items[j].root)))
            cand.append((d, i, j))
    for d, i, j in sorted(cand):
        if i in todo and j in todo and d < 0.45 * size:
            todo.remove(i)
            todo.remove(j)
            left, right = (i, j) if items[i].end[0] < items[j].end[0] else (j, i)
            out.append((items[left], items[right]))
    return out, [items[i] for i in todo]


def classify(found, inside, x0):
    """Sets kind on every limb: leg, head, tail, arm, wing or limb."""
    lo, hi = inside.place.min(0), inside.place.max(0)
    size, tall = float((hi - lo).max()), hi[1] - lo[1]
    for l in found:
        drop = l.root[1] - l.end[1]
        bottom = inside.place[l.region][:, 1].min()
        if bottom < lo[1] + 0.07 * tall + inside.cell and drop > 0.25 * l.length:
            l.kind = "leg"
    rest = [l for l in found if not l.kind]
    mid = [l for l in rest if abs(l.end[0] - x0) < max(0.08 * size, 0.5 * l.width)]
    legs = [l for l in found if l.kind == "leg"]
    upright = len(legs) <= 3 and tall > 1.1 * (hi[2] - lo[2])

    def headlike(l):
        d = l.end - l.root
        return (d[1] * (2 if upright else 0.7) - d[2] * (0.5 if upright else 1.5)) / size + 0.3 * (l.end[1] - lo[1]) / max(tall, 1e-9)

    if mid:
        best = max(mid, key=headlike)
        if headlike(best) > 0.15 or len(mid) > 1:
            best.kind = "head"
        for l in mid:
            if not l.kind and (l.end - l.root)[2] > 0.5 * l.length and \
                    inside.place[l.region][:, 2].mean() > np.quantile(inside.place[:, 2], 0.7):
                l.kind = "tail"
    for l in (l for l in rest if not l.kind):
        d = l.end - l.root
        if abs(d[0]) > 0.5 * abs(d[1:]).max() or abs(l.end[0] - x0) > 0.15 * size:
            p = inside.place[l.region]
            _, _, vt = np.linalg.svd(p - p.mean(0), full_matrices=False)
            s = np.sort(np.ptp((p - p.mean(0)) @ vt.T, axis=0)) + inside.cell
            l.kind = "wing" if s[0] < 0.3 * s[1] and s[1] > 0.25 * s[2] else "arm"
        else:
            l.kind = "limb"
    return [l for l in found if l.kind in ("leg", "head") or l.reach > 1.1 * l.girth]      # a roof or a hump is part of the trunk


def guess(found, inside):
    """The template that fits what was found."""
    n = {k: sum(l.kind == k for l in found) for k in ("leg", "head", "tail", "arm", "wing", "limb")}
    if n["leg"] >= 5:
        return "multiped"
    if n["leg"] >= 3:
        return "quadruped"
    if n["wing"] >= 2:
        return "flyer"
    if n["leg"] == 2:
        return "biped"
    ext = np.ptp(inside.place, axis=0)
    wide = 2 * float(np.quantile(inside.radius, 0.97)) + inside.cell
    if len(found) <= 2 and ext.max() > 4 * wide:
        return "chain" if ext[1] > 2 * max(ext[0], ext[2]) else "serpent"
    return "simple"


# ---------------------------------------------------------------- the rig

class Draft:
    """Collects bones; mirrored ones are written once."""

    def __init__(self, x0):
        self.bones, self.sockets, self.x0 = [], [], x0

    def add(self, name, parent, pivot, tail=None, via=(), mirror=False, carries=True, cut=None):
        b = {"id": name, "parent": parent, "pivot": asset.num(pivot, 4)}
        if tail is not None:
            b["tail"] = asset.num(tail, 4)
        if len(via):
            b["via"] = [asset.num(v, 4) for v in via]
        if cut is not None:
            b["cut"] = asset.num(cut, 4)
        if mirror:
            b["mirror"] = True
        if not carries:
            b["carries"] = False
        self.bones.append(b)
        return name

    def hook(self, name, bone, at, mirror=False):
        self.sockets.append({"id": name, "bone": bone, "at": asset.num(at, 4), **({"mirror": True} if mirror else {})})


def _bend(l, lo=0.3, hi=0.7):
    """Share of the way where a limb is bent most, or the middle of a straight one."""
    s = np.linspace(0, 1, 41)
    p = np.array([l.at(x) for x in s])
    d = p[-1] - p[0]
    off = np.linalg.norm(np.cross(p - p[0], d), axis=1) / max(np.linalg.norm(d), 1e-9)
    ok = (s >= lo) & (s <= hi)
    k = np.flatnonzero(ok)[off[ok].argmax()]
    return float(s[k]) if off[k] > 0.1 * l.length else 0.5


def _foot(l, inside):
    """Height of the ankle when the leg ends in something that reaches forward, and where that ends."""
    p = inside.place[l.region]
    low = p[:, 1].min()
    shin = p[(p[:, 1] > low + 0.25 * np.ptp(p[:, 1])) & (p[:, 1] < low + 0.6 * np.ptp(p[:, 1]))]
    if not len(shin):
        return None
    front = np.quantile(shin[:, 2], 0.02)
    toe = p[(p[:, 2] < front - 0.35 * l.width) & (p[:, 1] < low + 0.35 * np.ptp(p[:, 1]))]
    if len(toe) * inside.cell ** 3 < 0.04 * l.width ** 3:
        return None
    return float(toe[:, 1].max() + inside.cell / 2 - low), np.array([toe[:, 0].mean(), low + inside.cell, toe[:, 2].min()])


def _blend_pair(l, r, x0):
    """The left limb, averaged with its mirrored partner."""
    s = np.linspace(0, 1, 60)
    flip = np.array([-1, 1, 1])
    a = np.array([l.at(x) for x in s])
    b = np.array([r.at(x) for x in s]) * flip + [2 * x0, 0, 0]
    return Limb((a + b) / 2, (l.width + r.width) / 2, l.region, l.reach, l.girth, l.cut, l.kind)


def _leg(d, l, name, parent, mirror, inside):
    """Upper, lower and foot, whatever there is room for."""
    side = "_" + l.side if l.side else ""
    ground = inside.floor
    foot = _foot(l, inside)
    sole = np.array([l.end[0], ground, l.end[2]])
    if l.length < 1.5 * l.width:
        b = d.add(name + side, parent, l.root, sole, mirror=mirror, cut=l.cut)
        d.hook(name.replace("leg", "foot") + side, b, sole, mirror)
        return
    if foot:
        ankle_s = np.interp(-(ground + foot[0]), -np.array([l.at(x)[1] for x in np.linspace(0, 1, 50)]), np.linspace(0, 1, 50))
        s = _bend(l, 0.3, 0.65 * max(ankle_s, 0.5) + 0.1)
        s = s if s != 0.5 else ankle_s / 2
        knee, ankle = l.at(s), l.at(ankle_s)
    else:
        knee = l.at(_bend(l))
    up = d.add(f"{name}_upper{side}", parent, l.root, knee, mirror=mirror, cut=l.cut)
    low = d.add(f"{name}_lower{side}", up, knee, ankle if foot else sole, mirror=mirror)
    if foot:
        toe = foot[1]
        low = d.add(name.replace("leg", "foot") + side, low, ankle, toe, mirror=mirror, cut=[0, -1, 0])
        sole = np.array([ankle[0], ground, (ankle[2] + toe[2]) / 2])
    d.hook(name.replace("leg", "foot") + side, low, sole, mirror)


def _row(d, l, names, parent, mirror=False):
    """Bones of equal length along a limb."""
    side = "_" + l.side if l.side else ""
    n = len(names)
    for k, name in enumerate(names):
        a, b = k / n, (k + 1) / n
        parent = d.add(name + side, parent, l.at(a), l.at(b), [l.at(a + (b - a) * x) for x in (1 / 3, 2 / 3)], mirror, cut=l.cut if k == 0 else None)
    return parent


def _links(l, each=1.6, most=8):
    return int(np.clip(round(l.length / (each * max(l.width, l.girth))), 1, most))


def _trunk(d, found, inside, x0, upright, spine, parent, mid):
    """Bones of the trunk. Returns the bone at the rear (or below), the one at the front (or above), and a function
    that finds the right one for a place."""
    used = np.zeros(len(inside.at), bool)
    for l in found:
        used[l.region] = True
    body = inside.place[~used]
    ax, sign = (1, 1) if upright else (2, -1)           # from the hips towards the head
    legs = [l for l in found if l.kind == "leg"]
    lo, hi = np.quantile(body[:, ax] * sign, [0.01, 0.99])
    wide = float(np.sqrt(len(body) * inside.cell ** 3 / max(hi - lo, inside.cell)))

    def centre(t):
        near = body[np.abs(body[:, ax] * sign - t) < max(wide * 0.15, inside.cell * 1.5)]
        c = (near if len(near) else body).mean(0)
        c[ax] = t * sign
        c[0] = x0 if abs(c[0] - x0) < 0.06 * wide + inside.cell else c[0]
        return c

    first = lo
    if legs:
        roots = np.array([l.root[ax] * sign for l in legs])
        first = float(np.clip(roots.mean() if upright else roots[roots <= roots.mean() + 1e-9].mean(), lo, hi))
    n = spine or int(np.clip(round((hi - lo) / wide / 1.3), 1, 3))
    names = {1: ["body"], 2: ["hips", "chest"], 3: ["hips", "spine", "chest"]}.get(n) or \
        ["hips", *[f"spine_{k:02d}" for k in range(1, n - 1)], "chest"]
    cuts = [first if first < lo + (hi - lo) / n else lo, *[lo + (hi - lo) * k / n for k in range(1, n)]]
    if n == 1 and not upright:
        cuts = [(lo + hi) / 2]
    marks = []
    for k, name in enumerate(names):
        a = lo if k == 0 else cuts[k]
        b = cuts[k + 1] if k + 1 < n else hi
        m = min(wide * 0.3, (b - a) * 0.3)
        line = [centre(x) for x in np.linspace(a + (m if k == 0 else 0), b - (m if k + 1 == n else 0), 4)]
        pivot = centre(cuts[k])
        # the pivot need not be an end of the piece: hips turn around the hip joints
        parent = d.add(name, parent, pivot, line[-1], line[:-1])
        marks.append((name, a, b))

    def nearest(p):
        t = p[ax] * sign
        return min(marks, key=lambda m: max(m[1] - t, t - m[2], 0))[0]

    d.hook("centre", names[len(names) // 2], centre((lo + hi) / 2))
    return names[0], names[-1], nearest


def _machine(proto, d, inside):
    """One bone for every separate piece, turning where it touches the piece that holds it."""
    m = proto.mesh
    label = m.face_node if len(np.unique(m.face_node)) > 1 else proto.component
    ids = np.unique(label)
    if len(ids) < 2:
        return ["this model is one connected piece, so there are no separate parts to give bones to"], []
    if len(ids) > 400:
        raise ConfigError(f"{len(ids)} separate pieces are too many for one bone each; choose another template")
    area = geo.normals(m.tri)[1]
    tri = {i: m.tri[label == i] for i in ids}
    weight = {i: float(area[label == i].sum()) for i in ids}
    tol = inside.cell * 1.5
    surf = {i: geo.Surface(tri[i], inside.cell, 60_000) for i in ids}
    box = {i: (tri[i].min((0, 1)) - tol, tri[i].max((0, 1)) + tol) for i in ids}
    touch = {}
    for n, i in enumerate(ids):
        for j in ids[n + 1:]:
            if (box[i][0] > box[j][1]).any() or (box[j][0] > box[i][1]).any():
                continue
            a, b = (i, j) if weight[i] < weight[j] else (j, i)
            dist, _ = surf[b].tree.query(surf[a].points, distance_upper_bound=tol)
            on = np.isfinite(dist)
            if on.any():
                touch[i, j] = touch[j, i] = (int(on.sum()), surf[a].points[on].mean(0))
    base = max(ids, key=lambda i: weight[i])
    parent, todo = {base: None}, {base}
    while len(parent) < len(ids):           # the strongest contact next
        best = max(((c[0], -int(j), i, j) for (i, j), c in touch.items() if i in todo and j not in parent), default=None)
        if best is None:                    # floats: held by whatever is closest
            out = [i for i in ids if i not in parent]
            best = min(((float(np.linalg.norm(tri[i].mean((0, 1)) - tri[j].mean((0, 1)))), int(j), i, j)
                        for i in parent for j in out))
            touch[best[2], best[3]] = (0, tri[best[3]].mean((0, 1)))
        parent[best[3]] = best[2]
        todo.add(best[3])
    names, used = {}, {"root"}
    from .config import slug
    for i in ids:
        raw = slug(m.node_names[i]) if label is m.face_node else f"piece_{int(i):02d}"
        raw = raw if raw[0].isalpha() else "p_" + raw
        raw = raw[7:] or "p" if raw.startswith("socket_") else raw
        n, k = raw[:56], 2
        while n in used:
            n, k = f"{raw[:56]}_{k}", k + 1
        used.add(n)
        names[i] = n
    d.add("root", None, [d.x0, inside.floor, tri[base].mean((0, 1))[2]], carries=False)
    assign = []
    for i in parent:
        c = tri[i].mean((0, 1))
        d.add(names[i], names[parent[i]] if parent[i] is not None else "root", c if i == base else touch[parent[i], i][1], c)
        where = {"nodes": [m.node_names[i].replace("[", "[[]")]} if label is m.face_node else {"components": [int(i)]}
        assign.append({"bone": names[i], **where})
    d.hook("centre", names[base], tri[base].mean((0, 1)))
    return [], assign


def suggest(proto, template="auto", spine=None, segments=None):
    """(rig as a dict, notes, what was found). Nothing is changed in the model."""
    if template not in TEMPLATES:
        raise ConfigError(f"unknown template '{template}' (known: {', '.join(TEMPLATES)})")
    inside = skeleton.Inside(proto, hollow=False)
    notes, assign = [], []
    sym = _symmetric(inside)
    lo, hi = inside.place.min(0) - inside.cell / 2, inside.place.max(0) + inside.cell / 2
    x0 = sym if sym is not None else float((lo[0] + hi[0]) / 2)
    x0 = 0.0 if abs(x0) < inside.cell else x0
    size = float((hi - lo).max())
    found, mid, small = ([], 0, 0) if template in ("machine", "simple") else limbs(inside)
    lo[1] = inside.floor
    found = classify(found, inside, x0)
    asked, template = template, guess(found, inside) if template == "auto" else template
    d = Draft(x0)
    if template == "machine":
        more, assign = _machine(proto, d, inside)
        notes += more
        if not assign:
            template = "simple"
    if template in ("serpent", "chain"):
        if len(found) != 2 and asked == "auto":
            template = "simple"
        elif not found:
            raise ConfigError(f"no long shape was found for template {template}; use simple or write the bones by hand")
        else:
            _long(d, found, inside, template, mid, segments)
            others = sorted(found, key=lambda l: -l.reach)[2:]
            if others:
                notes.append(f"{len(others)} more limbs were found and follow the nearest bone; they have no bones of their own")
    if template == "simple":
        d.add("root", None, [x0, lo[1], (lo[2] + hi[2]) / 2], carries=False)
        d.add("body", "root", (lo + hi) / 2)
        d.hook("centre", "body", (lo + hi) / 2)
        if asked in ("auto", "machine") and not notes:
            notes.append("no limbs were found, so everything is one rigid piece. Choose a template, or write joints into the rig")
    if template in ("biped", "quadruped", "multiped", "flyer"):
        notes += _creature(d, found, inside, template, x0, size, spine, segments, mid, sym is not None)
    rig = {"schemaVersion": 1, "template": template, "size": asset.num(np.ptp(proto.tri, (0, 1)), 4),
           "bones": d.bones, "sockets": d.sockets}
    if assign:
        rig["assign"] = assign
    if proto.mesh.rig and proto.mesh.rig.clips:
        notes.append("this model already has bones with clips; the rig is only used when 'replace: true' is written into it")
    skeleton.parse(rig)
    told = [{"kind": l.kind, "side": l.side or None, "name": l.name or None, "length": round(l.length, 3), "width": round(l.width, 3),
             "root": asset.num(l.root, 3), "end": asset.num(l.end, 3)} for l in found]
    return rig, notes, {"template": template, "mirror_symmetric": sym is not None, "loose_pieces": inside.loose, "small_tips_left_out": small, "limbs": told}


HEAD = """# A skeleton suggested from the shape. Places are in blocks: Y up, the front faces -Z, l is the model's own left (-X).
# Look at the picture next to it. To correct: move pivot (the joint) and tail (the far end), rename, remove or add bones,
# or send faces to a bone with `assign`. All fields: schemas/model_engine/v1/rig.schema.json
"""


def text(rig):
    """The rig as a file that is pleasant to edit: one line per bone."""
    out = [HEAD.rstrip()]
    for k, v in rig.items():
        if isinstance(v, list) and v and isinstance(v[0], dict):
            out += [f"{k}:", *("  - " + _flow(x) for x in v)]
        else:
            out.append(_flow({k: v})[1:-1])
    return "\n".join(out) + "\n"


def design_bones(proto, sk, d):
    """(lines to add to a design, notes): the bones of a rig in the units of the design, and the parts each one carries."""
    m, unit = proto.mesh, 16 if d["unit"] == "pixel" else 1
    area = geo.normals(m.tri)[1]
    votes, notes = {}, []
    written = {p["id"] for p in d["parts"]}
    for n, name in enumerate(m.node_names):
        part, on = name.rpartition(".")[0], m.face_node == n
        if part in written:
            np.add.at(votes.setdefault(part, np.zeros(len(sk.bones))), m.face_bone[on], area[on])
    carries = {}
    for p in sorted(votes, key=[p["id"] for p in d["parts"]].index):
        v = votes[p]
        b = sk.bones[int(v.argmax())]["id"]
        carries.setdefault(b, []).append(p)
        if v.max() < 0.85 * v.sum():
            more = ", ".join(sk.bones[i]["id"] for i in np.flatnonzero(v > 0.1 * v.sum()))
            notes.append(f"part '{p}' reaches over several bones ({more}) and now follows {b}; split it, or write repeated pieces out")
    out = ["", "# ---- bones suggested from the shape; correct them like everything else", "bones:"]
    for b in sk.bones:
        x = {"id": b["id"], **({"parent": b["parent"]} if b["parent"] else {}), "pivot": asset.num(b["pivot"] * unit, 2),
             **({"parts": carries[b["id"]]} if b["id"] in carries else {})}
        out.append("  - " + _flow(x))
    if not d.get("sockets"):
        out.append("sockets:")
        out += ["  - " + _flow({"id": s["id"], "bone": s["bone"], "at": asset.num(s["at"] * unit, 2)}) for s in sk.sockets]
    return "\n".join(out) + "\n", notes


def _flow(x):
    return yaml.safe_dump(x, default_flow_style=True, sort_keys=False, allow_unicode=True, width=10 ** 6).strip()


def _long(d, found, inside, template, mid, segments):
    """A body without limbs: one line from end to end, cut into pieces of the same length."""
    a, b = (sorted(found, key=lambda l: -l.reach)[:2] + [None])[:2]
    place = inside.place[mid]
    if b is None:
        path = np.vstack([place[None], a.path])
    else:
        path = np.vstack([a.path[::-1], place[None], b.path])
    path = _smooth(path, 20)
    wide = float(np.median([l.width for l in (a, b) if l]))
    thick = [inside.radius[inside.find(path[s])].mean() for s in (slice(0, len(path) // 5 + 1), slice(-len(path) // 5, None))]
    if template == "serpent":               # the head first: in front, or the thicker end
        dz = path[0, 2] - path[-1, 2]
        turn = dz > 0 if abs(dz) > 0.3 * np.ptp(path, axis=0).max() else thick[0] < thick[1]
    else:                                   # the fixed end first: on the ground, above, or the thicker one
        up = path[0, 1] - path[-1, 1]
        turn = thick[0] < thick[1] * 0.9 if abs(thick[0] - thick[1]) > 0.1 * max(thick) else up > 0
    l = Limb(path[::-1] if turn else path, wide, np.arange(0), 0)
    n = int(segments or np.clip(round(l.length / (1.4 * wide)), 3, 16))
    lo = inside.floor
    if template == "chain":
        _row(d, l, [f"link_{k:02d}" for k in range(1, n + 1)], d.add("root", None, l.root, carries=False))
        d.hook("end", d.bones[-1]["id"], l.end)
        return
    c = l.at(0.5)
    d.add("root", None, [c[0], lo, c[2]], carries=False)
    front = max(n // 2, 1)
    s = np.linspace(0, 1, n + 1)
    for k in range(front - 1, -1, -1):      # from the middle to the head
        name = "head" if k == 0 else f"front_{front - k:02d}"
        prev = "root" if k == front - 1 else d.bones[-1]["id"]
        d.add(name, prev, l.at(s[k + 1]), l.at(s[k]), [l.at(s[k + 1] + (s[k] - s[k + 1]) * x) for x in (1 / 3, 2 / 3)])
    for k in range(front, n):
        prev = "root" if k == front else d.bones[-1]["id"]
        d.add(f"tail_{k - front + 1:02d}", prev, l.at(s[k]), l.at(s[k + 1]), [l.at(s[k] + (s[k + 1] - s[k]) * x) for x in (1 / 3, 2 / 3)])
    d.hook("head", "head", l.at(0))
    d.hook("tail", d.bones[-1]["id"], l.at(1))


def _creature(d, found, inside, template, x0, size, spine, segments, mid, symmetric):
    notes = []
    lo, hi = inside.place.min(0) - inside.cell / 2, inside.place.max(0) + inside.cell / 2
    lo[1] = inside.floor
    kinds = {k: [l for l in found if l.kind == k] for k in ("leg", "arm", "wing", "head", "tail", "limb")}
    if template == "flyer" and not kinds["wing"]:
        kinds["wing"], kinds["arm"] = kinds["arm"], []
    if template != "flyer" and template != "multiped" and kinds["wing"] and not kinds["arm"] and template == "biped":
        kinds["arm"], kinds["wing"] = kinds["wing"], []
    for k, v in kinds.items():
        for l in v:
            l.kind = k
    need = {"biped": 2, "quadruped": 4, "multiped": 5, "flyer": 0}[template]
    if len(kinds["leg"]) < need:
        notes.append(f"a {template} needs {need} legs, but {len(kinds['leg'])} were found; add the missing ones by hand")
    upright = template in ("biped", "flyer") and hi[1] - lo[1] > 1.1 * (hi[2] - lo[2])
    z = float(np.mean([l.root[2] for l in kinds["leg"]])) if kinds["leg"] else float(inside.place[mid][2])
    d.add("root", None, [x0, lo[1], z], carries=False)
    rear, front, near = _trunk(d, found, inside, x0, upright, spine, "root", mid)

    def each(items):
        """(limb, mirror) in a fixed order: pairs from front to back, then single ones."""
        pairs, single = _pairs(items, x0, size)
        out = []
        for l, r in sorted(pairs, key=lambda p: (round(float(p[0].root[2] + p[1].root[2]) / size, 2), p[0].root[1])):
            if symmetric:
                m = _blend_pair(l, r, x0)
                m.side, l.side, r.side = "l", "l", "r"
                out.append([(m, x0 == 0.0, l, r)] if x0 == 0.0 else [(l, False, l, None), (r, False, r, None)])
            else:
                l.side, r.side = "l", "r"
                out.append([(l, False, l, None), (r, False, r, None)])
        return out + [[(l, False, l, None)] for l in sorted(single, key=lambda l: (float(l.root[2]), float(l.root[0])))]

    def name_all(group, name):
        for l, _, a, b in group:
            a.name = name
            if b:
                b.name = name

    legs = each(kinds["leg"])
    for k, group in enumerate(legs):
        name = "leg" if template in ("biped", "flyer") and len(legs) == 1 else \
            ("front_leg", "back_leg")[k] if template == "quadruped" and len(legs) == 2 else f"leg{k + 1}"
        name_all(group, name)
        for l, mirror, *_ in group:
            _leg(d, l, name, near(l.root) if not upright else rear, mirror, inside)
    for k, group in enumerate(each(kinds["arm"])):
        name = "arm" if k == 0 else f"arm{k + 1}"
        name_all(group, name)
        for l, mirror, *_ in group:
            n = 1 if l.length < 1.6 * l.width else 2
            names = [name] if n == 1 else [name + "_upper", name + "_lower"]
            if n == 2:
                s = _bend(l)
                side = "_" + l.side if l.side else ""
                up = d.add(names[0] + side, near(l.root), l.root, l.at(s), mirror=mirror, cut=l.cut)
                last = d.add(names[1] + side, up, l.at(s), l.end, mirror=mirror)
            else:
                last = _row(d, l, names, near(l.root), mirror)
            d.hook(name.replace("arm", "hand") + ("_" + l.side if l.side else ""), last, l.end, mirror)
    for k, group in enumerate(each(kinds["wing"])):
        name = "wing" if k == 0 else f"wing{k + 1}"
        name_all(group, name)
        for l, mirror, *_ in group:
            n = int(segments or np.clip(round(l.length / size * 7), 1, 3))
            tags = {1: [""], 2: ["_inner", "_outer"], 3: ["_inner", "_middle", "_outer"]}.get(n) or [f"_{i:02d}" for i in range(1, n + 1)]
            last = _row(d, l, [name + t for t in tags], near(l.root), mirror)
            d.hook(name + ("_" + l.side if l.side else ""), last, l.end, mirror)
    if kinds["head"]:
        l = kinds["head"][0]
        l.name = "head"
        _head(d, l, front, inside, x0)
    else:
        notes.append("no head was found; if there is one, it is too short to stand out. Add it by hand or leave it on the trunk")
    for k, l in enumerate(kinds["tail"]):
        l.name = "tail" if k == 0 else f"tail{k + 1}"
        if symmetric:
            l.path[:, 0] = x0
        n = int(segments or _links(l, 1.8))
        last = _row(d, l, [l.name] if n == 1 else [f"{l.name}_{i:02d}" for i in range(1, n + 1)], rear)
        d.hook(l.name, last, l.end)
    for k, group in enumerate(each(kinds["limb"])):
        name = f"limb{k + 1}"
        name_all(group, name)
        for l, mirror, *_ in group:
            n = _links(l, 2.0, 4)
            _row(d, l, [name] if n == 1 else [f"{name}_{i:02d}" for i in range(1, n + 1)], near(l.root), mirror)
    if template == "biped" and not kinds["arm"]:
        notes.append("no arms were found. Arms that lie against the trunk of a one-piece model cannot be told from it; add them by hand")
    if template == "flyer" and not kinds["wing"]:
        notes.append("no wings were found; add them by hand")
    return notes


def _head(d, l, parent, inside, x0):
    """A neck where there is one: up to the narrowest place before the head."""
    if abs(l.end[0] - x0) < 0.5 * l.width:
        l.path[:, 0] = np.where(np.abs(l.path[:, 0] - x0) < 0.5 * l.width, x0, l.path[:, 0])
    s = np.linspace(0, 1, 40)
    r = inside.radius[inside.find(np.array([l.at(x) for x in s]))]
    r = np.convolve(np.pad(r, 2, mode="edge"), np.ones(5) / 5, "valid")
    top = int(r[8:].argmax()) + 8
    k = int(r[:top + 1].argmin())
    thin = r[k] < 0.72 * r[top]
    cut = s[k] if thin else 0.0
    long = l.length > 2.5 * l.girth
    if thin and not long:                   # up to where it starts to widen
        while k < top and r[k + 1] < r[:top + 1].min() + 0.35 * (r[top] - r[:top + 1].min()):
            k += 1
        cut = float(s[k])
    elif long:                              # the head begins where the line turns, or at the end
        cut = _bend(l, 0.45, 0.85)
        cut = cut if cut != 0.5 else 1 - 1.3 * l.girth / l.length
        k = int(cut * 39)
    if cut * l.length > 0.7 * max(2 * float(r[:max(k, 1)].mean()), 0.5 * l.width):
        part = Limb(np.array([l.at(x) for x in np.linspace(0, cut, 30)]), max(2 * float(r[:max(k, 1)].mean()), inside.cell), l.region, 0, cut=l.cut)
        n = _links(part, 2.0, 5)
        parent = _row(d, part, ["neck"] if n == 1 else [f"neck_{i:02d}" for i in range(1, n + 1)], parent)
    else:
        cut = 0.0
    d.add("head", parent, l.at(cut), l.end, cut=None if cut else l.cut)
    d.hook("head", "head", l.end)
