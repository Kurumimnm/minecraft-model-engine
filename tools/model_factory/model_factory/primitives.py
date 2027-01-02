"""Turns the parts of a design into plain geometry: cuboids, and recipes for the shapes that have to be meshes.

Nothing here draws or needs Blender. Same design in, same pieces out, to the last digit.
Every function works in the unit of the design; `expand` returns blocks.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np

from .errors import DesignError
from .geometry import Box
from .mathx import axis_angle, mat_from_euler_zyx_deg

MESH = ("ellipsoid", "tube", "extrude")
MAX_PIECES = 8192
THINNEST = 1e-3                 # block; thinner cuboids flicker and lose their sides to rounding
FLIP_X = np.diag([-1.0, 1, 1])
_SWAP = {"l": "r", "r": "l", "left": "right", "right": "left"}


@dataclass
class Piece:
    """One cuboid. `tex` is where its middle lies in the space the pattern is drawn in."""
    part: str
    bone: str
    material: str
    center: np.ndarray
    size: np.ndarray
    rot: np.ndarray
    tex: np.ndarray
    mirrored: bool = False
    paint: list = field(default_factory=list)
    name: str = ""
    index: int = 0                          # which cuboid of the part, as `paint` counts them

    @property
    def box(self):
        return Box(self.center, self.size, self.rot)


@dataclass
class Soft:
    """A shape Blender has to model. `matrix` places it; `data` is in blocks."""
    part: str
    bone: str
    material: str
    matrix: np.ndarray
    data: dict
    name: str = ""


def other_side(name):
    """arm_r_upper -> arm_l_upper, or None when the name has no side."""
    bits = name.split("_")
    hit = [i for i, b in enumerate(bits) if b in _SWAP]
    if not hit:
        return None
    bits[hit[0]] = _SWAP[bits[hit[0]]]
    return "_".join(bits)


def turn_y(deg):
    return axis_angle([0, 1, 0], np.radians(deg)) if deg else np.eye(3)


def euler(e):
    return np.eye(3) if not np.any(e) else mat_from_euler_zyx_deg(e)


def _frame(r=None, t=(0, 0, 0)):
    m = np.eye(4)
    if r is not None:
        m[:3, :3] = r
    m[:3, 3] = t
    return m


def _up_to(d):
    """Smallest turn that takes +Y to direction d."""
    d = np.asarray(d, float) / np.linalg.norm(d)
    ax = np.cross([0, 1, 0], d)
    s = np.linalg.norm(ax)
    if s < 1e-9:
        return np.eye(3) if d[1] > 0 else np.diag([1.0, -1, -1])
    return axis_angle(ax, np.arctan2(s, d[1]))


class _Out(list):
    """Cuboids of one part in its own space: (center, size, rot, material or None, tex)."""

    def put(self, center, size, rot=None, material=None, tex=None):
        center = np.array(center, float)
        self.append((center, np.array(size, float), np.eye(3) if rot is None else rot, material,
                     center.copy() if tex is None else np.array(tex, float)))


def _steps(out, m, size, end, length, steps, material=None, bend=(0, 0), twist=0.0, power=1.0, start=0.0):
    """A limb of `steps` cuboids along +Y of frame m. Returns the frames along it, steps + 1 of them."""
    a, b = np.array(size, float), np.array(end, float)
    one = length / steps
    frames = [m]
    each = euler([bend[0] / steps, 0, bend[1] / steps]) @ turn_y(twist / steps)
    bent = bool(np.any(bend))
    for k in range(steps):
        t = (k + 0.5) / steps if steps > 1 else 0.0
        t = t ** power
        w = a + (b - a) * t
        # where the limb bends, neighbours reach into each other so that no wedge stays open outside
        lap = np.tan(np.radians(np.abs(bend).max() / steps / 2)) * w.max() / 2 if bent else 0.0
        lo, hi = (-lap if k else 0.0), one + (lap if k < steps - 1 else 0.0)
        r = m[:3, :3]
        c = m[:3, 3] + r @ [0, (lo + hi) / 2, 0]
        out.put(c, [w[0], hi - lo, w[1]], r, material, [0, start + k * one + (lo + hi) / 2, 0])
        m = m @ _frame(None, [0, one, 0]) @ _frame(each)
        frames.append(m)
    return frames


def _branch(out, m, limb, start, depth=0):
    if depth > 8:
        raise DesignError("a branch is nested more than 8 limbs deep")
    size = limb["size"]
    fr = _steps(out, m, size, limb.get("end", size), limb["length"], limb.get("steps", 1), limb.get("material"), start=start)
    for c in limb.get("children", []):
        at = limb["length"] * c.get("at", 1.0)
        base = m @ _frame(None, [0, at, 0]) @ _frame(turn_y(c.get("yaw", 0)) @ euler([0, 0, -c.get("pitch", 0)]))
        _branch(out, base, c, start + at, depth + 1)
    return fr


def _rounded(out, s, steps, cross):
    """Cuboids for an ellipsoid or a tube. cross: crossed ones, so that the corners are cut from every side."""
    share = ((0.94, 0.94),) if not cross else ((1.0, 0.68), (0.68, 1.0)) if s["type"] == "tube" else ((1.0, 0.42), (0.75, 0.75), (0.42, 1.0))

    def put(c, w, h, d, r, along):
        for k, (a, b) in enumerate(share):
            out.put(c, [w * a, h * (1 - 0.02 * k), d * b], r, None, [0, along, 0])

    if s["type"] == "ellipsoid":
        w, h, d = s["size"]
        at = -np.cos(np.linspace(0, np.pi, steps + 1)) * h / 2         # thinner layers where the shape closes
        for a, b in zip(at, at[1:]):
            lo, hi = np.sqrt(np.maximum(1 - (2 * np.array([a, b]) / h) ** 2, 0))
            wide = 0.35 * max(lo, hi) + 0.65 * np.sqrt(max(1 - ((a + b) / h) ** 2, 0))
            put([0, (a + b) / 2, 0], w * wide, b - a, d * wide, np.eye(3), (a + b) / 2)
        return
    path, radius = np.array(s["path"], float), np.array(s["radius"], float)
    cum = np.r_[0, np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))]
    t = np.linspace(0, cum[-1], steps + 1)
    p = np.stack([np.interp(t, cum, path[:, k]) for k in range(3)], 1)
    dirs = np.diff(p, axis=0)
    long = np.linalg.norm(dirs, axis=1)
    if (long < 1e-9).any():
        raise DesignError("a tube doubles back on itself; give it fewer steps")
    dirs /= long[:, None]
    r = _up_to(dirs[0])
    for k in range(steps):
        if k:
            axis = np.cross(dirs[k - 1], dirs[k])
            n = np.linalg.norm(axis)
            r = (axis_angle(axis / n, np.arctan2(n, dirs[k - 1] @ dirs[k])) if n > 1e-9 else np.eye(3)) @ r
        wide = 2 * max(float(np.interp((t[k] + t[k + 1]) / 2, cum, radius)), 1e-9)

        def lap(other):                     # neighbours reach into each other where the tube bends
            return np.tan(np.arccos(np.clip(dirs[k] @ other, -1, 1)) / 2) * wide / 2

        lo, hi = lap(dirs[k - 1]) if k else 0.0, lap(dirs[k + 1]) if k < steps - 1 else 0.0
        put((p[k] + p[k + 1]) / 2 + dirs[k] * (hi - lo) / 2, wide, long[k] + lo + hi, wide, r, (t[k] + t[k + 1]) / 2)


def surface(s):
    """Triangles of a MESH shape in its own space, as Blender models it."""
    if s["type"] == "ellipsoid":
        n = 6 * s.get("detail", 2)
        a, b = np.meshgrid(np.linspace(0, np.pi, n + 1), np.linspace(0, 2 * np.pi, 2 * n + 1), indexing="ij")
        loops = np.stack([np.sin(a) * np.cos(b), np.cos(a), np.sin(a) * np.sin(b)], -1) * np.array(s["size"]) / 2
        ends = []
    elif s["type"] == "tube":
        path, n = np.array(s["path"], float), s.get("sides", 12)
        loops, r, last = [], None, None
        for i, (p, wide) in enumerate(zip(path, s["radius"])):
            d = path[min(i + 1, len(path) - 1)] - path[max(i - 1, 0)]
            d = d / np.linalg.norm(d)
            if r is None:
                r = _up_to(d)
            else:
                axis = np.cross(last, d)
                k = np.linalg.norm(axis)
                r = (axis_angle(axis / k, np.arctan2(k, last @ d)) if k > 1e-9 else np.eye(3)) @ r
            last = d
            t = np.arange(n + 1) * 2 * np.pi / n
            loops.append(p + np.stack([np.cos(t) * wide, np.zeros(n + 1), np.sin(t) * wide], 1) @ r.T)
        loops = np.array(loops)
        ends = [np.stack([np.broadcast_to(l.mean(0), l[1:].shape), l[:-1], l[1:]], 1) for l in (loops[0], loops[-1])]
    else:
        o, z = np.array(s["outline"], float), s["depth"] / 2
        flat = _ears(o)
        caps = [np.dstack([o[flat], np.full((*flat.shape, 1), v)]) for v in (-z, z)]
        loops = np.stack([np.c_[np.r_[o, o[:1]], np.full(len(o) + 1, v)] for v in (-z, z)])
        ends = [caps[0][:, ::-1], caps[1]]
    a, b, c, d = loops[:-1, :-1], loops[:-1, 1:], loops[1:, 1:], loops[1:, :-1]
    return np.concatenate([np.stack([a, b, c], 2).reshape(-1, 3, 3), np.stack([a, c, d], 2).reshape(-1, 3, 3), *ends])


def _ears(o):
    """A flat outline cut into triangles (indices)."""
    def area(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])

    left = list(range(len(o)))
    if sum(o[i - 1][0] * o[i][1] - o[i][0] * o[i - 1][1] for i in left) < 0:
        left.reverse()
    out = []
    while len(left) > 3:
        for k in range(len(left)):
            i, j, m = left[k - 1], left[k], left[(k + 1) % len(left)]
            if area(o[i], o[j], o[m]) <= 0:
                continue
            if any(min(area(o[i], o[j], o[q]), area(o[j], o[m], o[q]), area(o[m], o[i], o[q])) >= 0
                   for q in left if q not in (i, j, m)):
                continue
            break
        out.append((left[k - 1], left[k], left[(k + 1) % len(left)]))
        del left[k]
    return np.array([*out, tuple(left)])


def _cut(rect, holes):
    """A rectangle without some others, as few rectangles covering the rest. All are (x0, y0, x1, y1)."""
    xs = sorted({rect[0], rect[2], *(min(max(h[i], rect[0]), rect[2]) for h in holes for i in (0, 2))})
    ys = sorted({rect[1], rect[3], *(min(max(h[i], rect[1]), rect[3]) for h in holes for i in (1, 3))})
    solid = np.array([[not any(h[0] <= (x0 + x1) / 2 <= h[2] and h[1] <= (y0 + y1) / 2 <= h[3] for h in holes)
                       for x0, x1 in zip(xs, xs[1:])] for y0, y1 in zip(ys, ys[1:])])
    return [(xs[a], ys[b], xs[c], ys[d]) for a, b, c, d in _merge(np.where(solid, 1, 0))]


def _merge(grid):
    """Equal neighbours (0 = empty) joined into rectangles: [(x0, y0, x1, y1)], rows first."""
    left, out = grid.copy(), []
    for y, x in zip(*np.nonzero(grid)):
        v = left[y, x]
        if not v:
            continue
        x1 = x
        while x1 < grid.shape[1] and left[y, x1] == v:
            x1 += 1
        y1 = y
        while y1 < grid.shape[0] and (left[y1, x:x1] == v).all():
            y1 += 1
        left[y:y1, x:x1] = 0
        out.append((int(x), int(y), int(x1), int(y1)))
    return out


def _step(k, n, closed):
    """Neighbours of a bent row overlap at their corners. A hair's difference in height keeps those faces from flickering."""
    return 1 - 0.02 * (2 if closed and n % 2 and k == n - 1 else k % 2)


def _panel(out, size, curve, slats, rim):
    w, h, d = size
    if not curve:
        if rim:
            a, b = rim["width"], d + rim["depth"]
            if 2 * a >= min(w, h):
                raise DesignError("the rim of a plate is wider than the plate")
            out.put([0, 0, 0], [w - 2 * a, h - 2 * a, d])
            for s in (-1, 1):
                out.put([0, s * (h - a) / 2, 0], [w, a, b], None, rim.get("material"))
                out.put([s * (w - a) / 2, 0, 0], [a, h - 2 * a, b], None, rim.get("material"))
        else:
            for k in range(slats):
                out.put([-w / 2 + w * (k + 0.5) / slats, 0, 0], [w / slats, h, d])
        return
    if rim:
        raise DesignError("a curved plate cannot have a rim; add the rim as plates of its own")
    n = max(slats, 2)
    each = np.radians(curve) / n
    radius = w / np.radians(curve)          # the arc is as long as the flat plate; positive bulges towards -Z
    chord = 2 * abs(radius) * np.tan(abs(each) / 2)
    for k in range(n):
        a = -np.radians(curve) / 2 + each * (k + 0.5)
        r = axis_angle([0, 1, 0], -a)
        c = np.array([0, 0, radius * np.cos(np.radians(curve) / 2)]) + r @ [0, 0, -radius]
        c[2] += radius * (1 - np.cos(np.radians(curve) / 2)) / 2
        out.put(c, [chord + d * np.tan(abs(each) / 2), h * _step(k, n, False), d], r, None, [w * ((k + 0.5) / n - 0.5), 0, 0])


_FACE_AXES = {"north": (2, -1, 0, -1), "south": (2, 1, 0, 1), "east": (0, 1, 2, -1), "west": (0, -1, 2, 1),
              "up": (1, 1, 0, 1), "down": (1, -1, 0, 1)}       # axis, side, axis that runs to the right, its direction


def _hollow(out, s):
    size, wall = np.array(s["size"], float), s["wall"]
    if 2 * wall >= size.min():
        raise DesignError("the wall of a frame is too thick to leave anything hollow")
    lo, hi = -size / 2, size / 2            # what is left to close: lids first, then front and back, then the sides
    for pair in (("up", "down"), ("north", "south"), ("east", "west")):
        there = [f for f in pair if f not in s.get("open", [])]
        for f in there:
            ax, side, u, du = _FACE_AXES[f]
            v = 1 if ax != 1 else 2
            holes = []
            for h in s.get("holes", []):
                if h["face"] != f:
                    continue
                x0, y0, x1, y1 = h["rect"]
                if x1 <= x0 or y1 <= y0:
                    raise DesignError(f"a hole on face {f} has no size")
                a, b = x0 - size[u] / 2, x1 - size[u] / 2
                if du < 0:
                    a, b = -b, -a
                holes.append((a, y0 - size[v] / 2, b, y1 - size[v] / 2))
            for x0, y0, x1, y1 in _cut((lo[u], lo[v], hi[u], hi[v]), holes):
                c, z = np.zeros(3), np.zeros(3)
                c[ax], c[u], c[v] = side * (size[ax] - wall) / 2, (x0 + x1) / 2, (y0 + y1) / 2
                z[ax], z[u], z[v] = wall, x1 - x0, y1 - y0
                out.put(c, z)
        for f in there:
            ax, side, *_ = _FACE_AXES[f]
            if side > 0:
                hi[ax] -= wall
            else:
                lo[ax] += wall


def _pixels(out, s):
    rows, px = s["rows"], s["pixel"]
    w = max(map(len, rows))
    names = sorted(s["key"])
    grid = np.zeros((len(rows), w), int)
    for y, row in enumerate(rows):
        for x, c in enumerate(row):
            if c in ". ":
                continue
            if c not in s["key"]:
                raise DesignError(f"pixels: the letter '{c}' is not in the key")
            grid[y, x] = names.index(c) + 1
    for x0, y0, x1, y1 in _merge(grid):
        k = s["key"][names[grid[y0, x0] - 1]]
        mat, depth = (k, s["depth"]) if isinstance(k, str) else (k["material"], k.get("depth", s["depth"]))
        # drawn as it looks from the front, where +X is on the left. All letters share one back
        out.put([(w / 2 - (x0 + x1) / 2) * px, (len(rows) / 2 - (y0 + y1) / 2) * px, (s["depth"] - depth) / 2],
                [(x1 - x0) * px, (y1 - y0) * px, depth], None, mat)


def _ring(out, s):
    n, arc = s.get("segments", 12), s.get("arc", 360.0)
    each = np.radians(arc / n)
    radial, high = s["section"]
    outer = s["radius"] + radial / 2
    for k in range(n):
        a = np.radians(s.get("start", 0)) + each * (k + 0.5)
        r = axis_angle([0, 1, 0], a)
        # long enough to close the gap on the outside; an open arc keeps its ends square
        out.put(r @ [s["radius"], 0, 0], [radial, high * _step(k, n, arc >= 360), 2 * outer * np.tan(each / 2)], r, None,
                [0, 0, -s["radius"] * (a - np.radians(s.get("start", 0)))])


def _chain(out, s):
    """Links; returns the frame of each link."""
    first, last = np.array(s["size"], float), np.array(s.get("end", s["size"]), float)
    gap, frames = s.get("gap", 0.0), []
    path = s.get("path")
    if path:
        p = np.array(path, float)
        seg = np.linalg.norm(np.diff(p, axis=0), axis=1)
        if (seg < 1e-9).any():
            raise DesignError("a chain has two equal points in its path")
        total = float(seg.sum())
        n = s.get("links") or max(1, round(total / ((first[1] + last[1]) / 2 + gap)))
        cum = np.r_[0, np.cumsum(seg)]

        def at(t):
            return np.array([np.interp(t * total, cum, p[:, i]) for i in range(3)])
        ends = [at(k / n) for k in range(n + 1)]
    else:
        n = s.get("links", 1)
        sizes = [first[1] + (last[1] - first[1]) * k / max(n - 1, 1) for k in range(n)]
        y = np.r_[0, np.cumsum(np.array(sizes) + gap)]
        ends = [np.array([0, v, 0]) for v in y]
    spin, r0, run = 0.0, None, 0.0
    for k in range(n):
        a, b = ends[k], ends[k + 1]
        d = b - a
        length = float(np.linalg.norm(d))
        if r0 is None:
            r0 = _up_to(d)
        else:                               # carry the frame on without a sudden roll
            r0 = _carry(r0, d)
        r = r0 @ turn_y(spin)
        spin += s.get("turn", 0.0)
        size = first + (last - first) * (k / max(n - 1, 1))
        long = (length if path else size[1] + gap) - gap
        if long <= 0:
            raise DesignError("the links of a chain are shorter than the gap between them")
        mid = (a + b) / 2 if path else a + d / length * long / 2
        wire = s.get("hollow")
        where = [0, run + long / 2, 0]
        if wire:
            if 2 * wire >= min(size[0], long):
                raise DesignError("the wire of a hollow link is too thick for its size")
            for sgn in (-1, 1):
                out.put(mid + r @ [0, sgn * (long - wire) / 2, 0], [size[0], wire, size[2]], r, None, where)
                out.put(mid + r @ [sgn * (size[0] - wire) / 2, 0, 0], [wire, long - 2 * wire, size[2]], r, None, where)
        else:
            out.put(mid, [size[0], long, size[2]], r, None, where)
        run += long
        frames.append((_frame(r0, a), 4 if wire else 1))
    return frames


def _carry(r, d):
    """Frame r turned by the smallest angle so that its Y runs along d."""
    return r @ _up_to(r.T @ (np.asarray(d, float) / np.linalg.norm(d)))


def shape_pieces(s, direct=None):
    """(cuboids in part space, frames of the links when they get bones)."""
    out, kind, links = _Out(), s["type"], []
    if direct:
        _rounded(out, s, direct["steps"], direct.get("cross", False))
    elif kind == "box":
        out.put([0, 0, 0], s["size"])
    elif kind == "taper":
        _steps(out, np.eye(4), s["size"], s["end"], s["length"], s.get("steps", 4), None, s.get("bend", (0, 0)),
               s.get("twist", 0.0), s.get("power", 1.0))
    elif kind == "column":
        n, j = s["segments"], s.get("joint")
        ring = j["height"] if j else 0.0
        drum = (s["length"] - ring * (n - 1)) / n
        if drum <= 0:
            raise DesignError("the joints of a column are longer than the column")
        for k in range(n):
            y = k * (drum + ring)
            out.put([0, y + drum / 2, 0], [s["size"][0], drum, s["size"][1]])
            if j and k < n - 1:
                out.put([0, y + drum + ring / 2, 0], [j["size"][0], ring, j["size"][1]], None, j.get("material"))
    elif kind == "stack":
        y = 0.0
        for l in s["layers"]:
            x, z = l.get("offset", (0, 0))
            out.put([x, y + l["size"][1] / 2, z], l["size"], turn_y(l.get("turn", 0)), l.get("material"))
            y += l["size"][1]
    elif kind == "plate":
        _panel(out, s["size"], s.get("curve", 0), s.get("slats", 1), s.get("rim"))
    elif kind == "branch":
        _branch(out, np.eye(4), s["limb"], 0.0)
    elif kind == "chain":
        links = _chain(out, s)
    elif kind == "ring":
        _ring(out, s)
    elif kind == "frame":
        _hollow(out, s)
    elif kind == "pixels":
        _pixels(out, s)
    else:
        raise DesignError(f"'{kind}' is not a cuboid shape")
    return out, links


def _extent(s):
    """Full size of a shape that is centred on its origin."""
    if s["type"] == "pixels":
        deep = max([s["depth"], *(k.get("depth", 0) for k in s["key"].values() if isinstance(k, dict))])
        return np.array([max(map(len, s["rows"])) * s["pixel"], len(s["rows"]) * s["pixel"], deep])
    return np.array(s["size"], float)


_ANCHOR = {"center": (0, 0, 0), "bottom": (0, 1, 0), "top": (0, -1, 0), "front": (0, 0, 1), "back": (0, 0, -1)}


def _copies(p):
    """Frames of the copies a `repeat` makes, in the space of the part's parent, and in the part itself."""
    r = p.get("repeat")
    if not r:
        return [(np.eye(4), np.eye(4))]
    out = []
    x, z = r.get("centre", (0, 0))
    inner = np.eye(4)
    step = _frame(euler(r.get("rotation", (0, 0, 0))), r.get("offset", (0, 0, 0)))
    for k in range(r["count"]):
        outer = _frame(None, [x, 0, z]) @ _frame(turn_y(r.get("around", 0) * k)) @ _frame(None, [-x, 0, -z])
        out.append((outer, inner.copy()))
        inner = inner @ step
    return out


def _flipped(m):
    f = np.diag([-1.0, 1, 1, 1])
    return f @ m @ f


def expand(d):
    """(pieces, soft shapes, bones, sockets, frames of the parts), everything in blocks and model space.

    bones: [{id, parent, pivot}], parents first. sockets: [{id, bone, matrix}].
    """
    unit = 1 / 16 if d["unit"] == "pixel" else 1.0
    parts = {p["id"]: p for p in d["parts"]}
    made: dict = {}                         # part id -> {frame, bone, mirror of}
    bones, order = {}, []

    def add_bone(i, parent, pivot):
        if i in bones:
            raise DesignError(f"bone '{i}' is made twice")
        bones[i] = {"id": i, "parent": parent, "pivot": pivot}
        order.append(i)

    declared = {b["id"]: b for b in d.get("bones", [])}
    both = {}                               # id of a mirrored bone -> id of its original
    for b in declared.values():
        if b.get("mirror"):
            o = other_side(b["id"])
            if o is None:
                raise DesignError(f"bone '{b['id']}' cannot be mirrored: its id needs a token l, r, left or right")
            if o in declared:
                raise DesignError(f"bone '{b['id']}' is mirrored onto '{o}', which is also written out")
            both[o] = b["id"]
    for o, i in both.items():
        p = declared[i].get("parent")
        declared[o] = {**declared[i], "id": o, "parent": next((k for k, v in both.items() if v == p), p), "flip": True}

    frames = {}

    def frame(i, trail=()):
        """Model-space frame of a part's origin, before repeat."""
        if i in trail:
            raise DesignError(f"parts are each other's parent: {' > '.join([*trail, i])}")
        if i not in frames:
            p = parts[i]
            m = _frame(euler(p.get("rotation", (0, 0, 0))), p.get("at", (0, 0, 0)))
            up = p.get("parent")
            frames[i] = frame(up, (*trail, i)) @ m if up else m
        return frames[i]

    for i in parts:                         # finds circles before anything walks up the tree
        frame(i)
    first = next(iter(declared), "root")

    carried = {}
    for b in d.get("bones", []):
        for i in b.get("parts", []):
            if i in carried:
                raise DesignError(f"part '{i}' is listed at the bones '{carried[i]}' and '{b['id']}'")
            carried[i] = b["id"]

    def bone_of(p):
        while "bone" not in p and p["id"] not in carried and "parent" in p:
            p = parts[p["parent"]]
        return p.get("bone", carried.get(p["id"], first))

    def pivot(b):
        if "pivot" in b:
            v = np.array(b["pivot"], float)
        elif "part" in b:
            v = frame(b["part"])[:3, 3].copy()
        else:
            v = np.zeros(3)
        return (v * [-1, 1, 1] if b.get("flip") else v) * unit

    def need(i, trail=()):
        if i in bones:
            return
        if i in trail:
            raise DesignError(f"bones are each other's parent: {' > '.join([*trail, i])}")
        b = declared[i]
        if b.get("parent"):
            need(b["parent"], (*trail, i))
        add_bone(i, b.get("parent"), pivot(b))

    for i in declared:
        need(i)
    if not declared:
        add_bone("root", None, np.zeros(3))

    def mirrored(p):
        """Does this part get another side, by itself or with its parent?"""
        while True:
            if "mirror" in p:
                return p["mirror"]
            if "parent" not in p:
                return False
            p = parts[p["parent"]]

    pieces, soft = [], []
    for p in d["parts"]:
        sides = [(p["id"], bone_of(p), False)]
        if mirrored(p):
            o = other_side(p["id"])
            if o is None:
                raise DesignError(f"part '{p['id']}' cannot be mirrored: its id needs a token l, r, left or right "
                                  "(or write mirror: false to leave it on one side)")
            if o in parts:
                raise DesignError(f"part '{p['id']}' is mirrored onto '{o}', which is also written out")
            b = bone_of(p)
            there = other_side(b)            # the bone of the other side, mirrored or written out
            sides.append((o, there if there in declared else b, True))
        s, base = p["shape"], frame(p["id"])
        up = p.get("parent")
        outer0 = frame(up) if up else np.eye(4)
        for pid, bone, flip in sides:
            if pid in made:
                raise DesignError(f"two parts are called '{pid}'")
            made[pid] = {"frame": _flipped(base) if flip else base, "bone": bone, "from": p["id"], "spec": p}
            if s["type"] in MESH and "direct" not in p:
                for n, (outer, inner) in enumerate(_copies(p)):
                    m = outer0 @ outer @ np.linalg.inv(outer0) @ base @ inner
                    data = _soft(s, unit)
                    if flip:
                        m, data = _flipped(m), _soft_flip(data)
                    m = m.copy()
                    m[:3, 3] *= unit
                    soft.append(Soft(pid, bone, p["material"], m, data))
                continue
            try:
                local, links = shape_pieces(s, p.get("direct"))
            except DesignError as e:
                raise DesignError(f"part '{p['id']}': {e}") from e
            shift = np.zeros(3)
            if p.get("anchor", "center") != "center":
                if s["type"] not in ("box", "plate", "frame", "pixels"):
                    raise DesignError(f"part '{p['id']}': anchor is only for box, plate, frame and pixels; "
                                      "other shapes start at their origin")
                shift = np.array(_ANCHOR[p["anchor"]]) * _extent(s) / 2
            floor = min(t[1] - z[1] / 2 for _, z, _, _, t in local)
            local = [(c, z, r, mat, t - [0, floor, 0]) for c, z, r, mat, t in local]      # patterns start at the foot
            own = []
            if links and s.get("bones"):
                if p.get("repeat"):
                    raise DesignError(f"part '{p['id']}': a chain with bones cannot be repeated; write the chains out")
                last = bone
                for k, (f, count) in enumerate(links, 1):
                    at = (base @ f)[:3, 3]
                    name = f"{pid}_{k:02d}"
                    add_bone(name, last, (at * [-1, 1, 1] if flip else at) * unit)
                    last = name
                    own += [name] * count
            paint: dict = {}
            for a in p.get("paint", []):
                if a.get("on", 0) >= len(local):
                    raise DesignError(f"part '{p['id']}': paint is on cuboid {a['on']}, but there are only {len(local)}")
                paint.setdefault(a.get("on", 0), []).append(a)
            for outer, inner in _copies(p):
                m = outer0 @ outer @ np.linalg.inv(outer0) @ base @ inner if p.get("repeat") else base
                for k, (c, z, r, mat, tex) in enumerate(local):
                    x = Piece(pid, own[k] if own else bone, mat or p["material"], m[:3, :3] @ (c + shift) + m[:3, 3], z,
                              m[:3, :3] @ r, tex * unit, False, paint.get(k, []), index=k)
                    if flip:
                        b = x.box.mirrored_x()
                        x = replace(x, center=b.center, rot=b.rot, mirrored=True)
                    x.center, x.size = x.center * unit, x.size * unit
                    if x.size.min() < THINNEST:
                        raise DesignError(f"part '{pid}': cuboid {k} is only {x.size.min():.2g} blocks thin")
                    pieces.append(x)
            if len(pieces) > MAX_PIECES:
                raise DesignError(f"the design needs more than {MAX_PIECES} cuboids; at part '{pid}' it has {len(pieces)}")
    count: dict = {}
    for x in (*pieces, *soft):
        count[x.part] = count.get(x.part, 0) + 1
        x.name = f"{x.part}.{count[x.part]:03d}"
    sockets = []
    for s in d.get("sockets", []):
        m = _frame(euler(s.get("rotation", (0, 0, 0))), s["at"])
        bone = s.get("bone")
        if "part" in s:
            m = made[s["part"]]["frame"] @ m
            bone = bone or made[s["part"]]["bone"]
        m[:3, 3] *= unit
        sockets.append({"id": s["id"], "bone": bone or first, "matrix": m})
    return pieces, soft, [bones[i] for i in order], sockets, made


def _soft(s, unit):
    d = {k: v for k, v in s.items()}
    for k in ("size", "path", "radius", "outline", "depth", "bevel"):
        if k in d:
            d[k] = (np.array(d[k], float) * unit).tolist()
    if s["type"] == "tube" and len(s["path"]) != len(s["radius"]):
        raise DesignError("a tube needs one radius for every point of its path")
    return d


def _soft_flip(d):
    for k in ("path", "outline"):
        if k in d:
            d[k] = [[-q[0], *q[1:]] for q in d[k]]
    return d

