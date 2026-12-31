"""Turns one connected region of the prototype into cuboids.

Strategies (all return rotated boxes in model space):
  box       one tight box
  voxel     cells in the region's own frame, merged into larger boxes
  oriented  recursive splitting into tight rotated boxes, pruned by what each extra box is worth:
            follows bends, tapers and diagonals
  auto      whichever scores best on volume overlap, with a mild penalty for box count
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass

import numpy as np
from scipy import ndimage

from . import geometry as geo
from .geometry import Box
from .mathx import axis_angle, srgb_to_lab

COUNT_PENALTY = 0.01       # score lost each time the number of cuboids doubles


@dataclass
class Region:
    """Occupancy of one region on a grid in its own frame. Local and small; never the whole model."""
    rot: np.ndarray
    lo: np.ndarray
    cell: np.ndarray            # fine cell size per axis
    solid: np.ndarray           # bool grid of fine cells
    coarse: np.ndarray          # fine cells per coarse cell, per axis
    sheet: bool
    color: object               # callable: model-space points -> Lab

    @property
    def hi(self):
        return self.lo + self.cell * self.solid.shape

    @property
    def cell_volume(self):
        return float(np.prod(self.cell))

    @property
    def volume(self):
        return self.cell_volume * int(self.solid.sum())

    def points(self):
        """One point per occupied cell, spread evenly inside the cells: centres alone would make a box that
        cuts through the outer cells look perfect."""
        ix = np.argwhere(self.solid)
        n = np.arange(len(ix))[:, None]
        jitter = (n * [0.8191725134, 0.6710436067, 0.5497004779]) % 1.0     # R3 low-discrepancy sequence
        return (self.lo + (ix + jitter) * self.cell) @ self.rot.T


def pick_frame(tri, sheet, thickness, angle_snap, level=False):
    """level: keep the X axis, so the frame suits a shape that is mirrored about x = 0.
    World axes unless a turned box is clearly tighter, so upright parts stay upright."""
    if sheet:
        n, _ = geo.normals(tri)
        off = n[:, None] * thickness / 2
        pts = np.vstack([(tri + off).reshape(-1, 3), (tri - off).reshape(-1, 3)])
    else:
        pts = tri.reshape(-1, 3)
    hull = geo.hull_points(pts)

    def vol(r):
        lo, hi = geo.box_in(hull, r)
        return float(np.prod(np.maximum(hi - lo, 1e-9)))

    if level:
        turned = [axis_angle([1, 0, 0], np.radians(a)) for a in np.arange(-44, 45, 2.0)]
        best_r = min(turned, key=vol)
        nf, best_v = None, vol(best_r)
    else:
        best_v, best_r = geo.tight_frame(hull, [np.eye(3), geo.pca_frame(hull)])
        nf = geo.normal_frame(tri)
    if nf is not None and vol(nf) <= best_v * 1.05:
        best_v, best_r = vol(nf), nf
    if vol(np.eye(3)) <= best_v * 1.06:
        best_r = np.eye(3)
    else:
        best_r = geo.snap_angle(best_r, angle_snap)
    lo, hi = geo.box_in(pts, best_r)
    return best_r, lo, hi


def build_region(comp_tri, tri, keep, closed, part, color, clip_x=False, sheets=None):
    """comp_tri: the whole connected component (needed for the inside test); tri: this region's faces;
    keep: callable telling which model-space points belong to the region (None = all);
    sheets: per face of tri, whether it is a thin sheet (open components only; None = all of them)."""
    t, res = part["thickness"], part["resolution"]
    if not closed and sheets is not None and not sheets.all():
        return _leaky_region(comp_tri, tri, keep, part, color, clip_x, sheets)
    rot, lo, hi = pick_frame(tri, not closed, t, part["angle_snap"], clip_x)
    if clip_x:
        lo = lo.copy()
        lo[0] = 0.0
    for sheet in ([False, True] if closed else [True]):
        if sheet and closed:            # thinner than any cell: treat as a sheet
            rot, lo, hi = pick_frame(tri, True, t, part["angle_snap"], clip_x)
            if clip_x:
                lo = lo.copy()
                lo[0] = 0.0
        ext = np.maximum(hi - lo, 1e-6)
        n = np.maximum(np.ceil(ext / res - 1e-6).astype(int), 1)
        if clip_x:
            n[0] = max(n[0], 1)
        want = min(res / 3, t / 2) if sheet else res / 3
        sub = np.maximum(np.ceil(ext / n / want - 1e-6).astype(int), np.maximum(3, np.ceil(6 / n).astype(int)))
        dims = n * sub
        cell = ext / dims
        if np.prod(dims.astype(float)) > geo.MAX_CELLS:
            raise geo.InputError(f"part '{part['id']}' needs {dims.tolist()} cells; raise its resolution value")
        if sheet:
            solid = _sheet_grid(tri, rot, lo, cell, dims, t)
        else:
            solid = geo.solid_grid(comp_tri @ rot, lo, cell, dims)
        if keep is not None:
            _only(solid, keep, rot, lo, cell)
        if solid.any():
            return Region(rot, lo, cell, solid, sub, sheet, color)
    return None


def _leaky_region(comp_tri, tri, keep, part, color, clip_x, sheets):
    """A body with holes in its surface: solid where most directions say inside, plus its loose sheets."""
    t, res = part["thickness"], part["resolution"]
    rot, lo, hi = pick_frame(tri, False, t, part["angle_snap"], clip_x)
    if clip_x:
        lo = lo.copy()
        lo[0] = 0.0
    ext = np.maximum(hi - lo, 1e-6)
    n = np.maximum(np.ceil(ext / res - 1e-6).astype(int), 1)
    want = min(res / 3, t / 2) if sheets.any() else res / 3
    sub = np.maximum(np.ceil(ext / n / want - 1e-6).astype(int), np.maximum(3, np.ceil(6 / n).astype(int)))
    dims = n * sub
    cell = ext / dims
    if np.prod(dims.astype(float)) > geo.MAX_CELLS:
        raise geo.InputError(f"part '{part['id']}' needs {dims.tolist()} cells; raise its resolution value")
    solid = geo.vote_grid(comp_tri @ rot, lo, cell, dims)
    if keep is not None:
        _only(solid, keep, rot, lo, cell)
    if sheets.any():
        solid |= _sheet_grid(tri[sheets], rot, lo, cell, dims, t)
    return Region(rot, lo, cell, solid, sub, False, color) if solid.any() else None


def _only(solid, keep, rot, lo, cell):
    """Clears the cells whose centre does not belong here, a few layers at a time."""
    step = max(1, 2_000_000 // max(1, solid[0].size))
    for s in range(0, len(solid), step):
        ix = np.argwhere(solid[s:s + step])
        if len(ix):
            ix[:, 0] += s
            solid[tuple(ix[~keep((lo + (ix + 0.5) * cell) @ rot.T)].T)] = False


def _sheet_grid(tri, rot, lo, cell, dims, t):
    solid = np.zeros(dims, bool)
    surf = geo.Surface(tri, float(cell.min()) * 0.9)
    ix = np.floor((surf.points @ rot - lo) / cell).astype(int)
    ix = ix[((ix >= 0) & (ix < dims)).all(1)]
    solid[tuple(ix.T)] = True
    grow = np.ceil(t / 2 / cell).astype(int) + 1
    solid = ndimage.maximum_filter(solid, size=tuple(2 * grow + 1), mode="constant")
    ix = np.argwhere(solid)
    p = (lo + (ix + 0.5) * cell) @ rot.T
    for s in range(0, len(p), 200_000):
        q = p[s:s + 200_000]
        f, near, _, _ = surf.nearest(q, k=8)
        d = q - near
        h = np.einsum("ij,ij->i", d, surf.normal[f])
        side = np.linalg.norm(d - h[:, None] * surf.normal[f], axis=1)
        ok = (np.abs(h) <= t / 2 * 1.0001) & (side <= 0.45 * cell.min())
        solid[tuple(ix[s:s + 200_000][~ok].T)] = False
    return solid


# ---------------------------------------------------------------- scoring

def overlap(region: Region, boxes, rng, limit=30_000):
    """Volume IoU of the boxes with the region."""
    if not boxes:
        return 0.0
    p = region.points()
    if len(p) > limit:
        p = p[np.sort(rng.choice(len(p), limit, replace=False))]
    covered = geo.inside_any(p, boxes, 1e-9)
    inter = region.volume * covered.mean()
    # volume of the union of boxes: lattice points in each box, weighted by how many boxes share them
    total = sum(b.volume for b in boxes)
    union = 0.0
    centre, reach = np.array([b.center for b in boxes]), np.array([np.linalg.norm(b.size) / 2 for b in boxes])
    for b, r in zip(boxes, reach):
        k = max(4, int(round((limit * b.volume / total) ** (1 / 3))))
        g = (np.indices((k, k, k)).reshape(3, -1).T + 0.5) / k - 0.5
        q = b.center + (g * b.size) @ b.rot.T
        mult = np.zeros(len(q))
        away = centre - b.center                # thousands of boxes: only look at the ones that can touch
        for o in np.flatnonzero(np.einsum("ij,ij->i", away, away) <= (reach + r + 1e-6) ** 2):
            mult += boxes[o].contains(q, 1e-9)
        union += b.volume * float((1 / np.maximum(mult, 1)).mean())
    return float(inter / max(region.volume + union - inter, 1e-12))


def score(iou, n, fineness=1.0):
    return iou - COUNT_PENALTY / fineness * np.log2(max(n, 1))


# ---------------------------------------------------------------- strategies

def fit_box(region: Region):
    return [Box.of(region.rot, region.lo, region.hi)]


def fit_voxel(region: Region, part):
    s, solid = region.coarse, region.solid
    n = np.array(solid.shape) // s
    blocks = solid.reshape(n[0], s[0], n[1], s[1], n[2], s[2])
    fill = blocks.mean((1, 3, 5))
    limit = 0.15 if part["protect"] else 0.5
    occ = fill >= limit
    # thin features that never reach half a cell: keep them when nothing solid is next to them
    near = ndimage.binary_dilation(occ, np.ones((3, 3, 3)))
    occ |= (fill >= 0.2) & ~near
    if not occ.any():
        occ = fill >= fill.max()
    ccell = region.cell * s
    lab = None
    if part["color_tolerance"] is not None:
        lab = np.full((*n, 3), np.nan)          # interior cells stay NaN: they join anything
        ix = np.argwhere(occ & ~ndimage.binary_erosion(occ))
        lab[tuple(ix.T)] = region.color((region.lo + (ix + 0.5) * ccell) @ region.rot.T)
    best = None
    for order in itertools.permutations(range(3)):
        r = _merge(occ, lab, part["color_tolerance"], order)
        if best is None or len(r) < len(best):
            best = r
    out = []
    for a, b in best:
        lo, hi = region.lo + a * ccell, region.lo + b * ccell
        # pull outer sides in to what is really occupied
        sub = solid[tuple(slice(x * k, y * k) for x, y, k in zip(a, b, s))]
        hit = np.argwhere(sub)
        if len(hit):
            for ax in range(3):
                for end in (0, 1):
                    side = [slice(x, y) for x, y in zip(a, b)]
                    k = a[ax] - 1 if end == 0 else b[ax]
                    side[ax] = k
                    if 0 <= k < n[ax] and occ[tuple(side)].any():
                        continue
                    if end == 0:
                        lo[ax] += hit[:, ax].min() * region.cell[ax]
                    else:
                        hi[ax] -= (sub.shape[ax] - 1 - hit[:, ax].max()) * region.cell[ax]
        out.append(Box.of(region.rot, lo, hi))
    return out


def _merge(occ, lab, tol, order):
    """Greedy cuboid merging of the volume (not of faces). Grows along the axes in `order`."""
    left = occ.copy()
    out = []
    dims = occ.shape
    seeds = np.argwhere(occ)
    seeds = seeds[np.lexsort(tuple(seeds[:, a] for a in order))]

    def fits(a, b, rng):
        s = tuple(slice(x, y) for x, y in zip(a, b))
        if not left[s].all():
            return None
        if lab is None:
            return rng
        c = lab[s].reshape(-1, 3)
        c = c[~np.isnan(c[:, 0])]
        if not len(c):
            return rng
        lo, hi = np.minimum(rng[0], c.min(0)), np.maximum(rng[1], c.max(0))
        return (lo, hi) if np.linalg.norm(hi - lo) <= tol else None

    for sd in seeds:
        if not left[tuple(sd)]:
            continue
        a, b = sd.copy(), sd + 1
        rng = (np.full(3, np.inf), np.full(3, -np.inf))
        rng = fits(a, b, rng)
        if rng is None:                 # cannot happen for a single cell unless tol < 0
            rng = (np.full(3, np.inf), np.full(3, -np.inf))
        for ax in order:
            while b[ax] < dims[ax]:
                na, nb = a.copy(), b.copy()
                na[ax], nb[ax] = b[ax], b[ax] + 1
                r = fits(na, nb, rng)
                if r is None:
                    break
                rng, b = r, nb
        left[tuple(slice(x, y) for x, y in zip(a, b))] = False
        out.append((a, b))
    return out


class _Leaf:
    __slots__ = ("p", "rot", "lo", "hi", "vol", "held", "cuts", "kids", "extra")


def fit_oriented(region: Region, part, rng):
    p = region.points()
    weight = region.cell_volume
    if len(p) > 24_000:
        weight *= len(p) / 24_000
        p = p[np.sort(rng.choice(len(p), 24_000, replace=False))]
    half = region.cell / 2
    small = part["resolution"]
    miss = 4.0 if part["protect"] else 1.4

    def pads(r):
        return np.abs(r.T @ region.rot) @ half * 0.2

    def leaf(q, parent_rot, cuts):
        h = geo.hull_points(q)

        def vol(r):
            return float(np.prod(np.ptp(h @ r, axis=0) + 2 * pads(r)))

        pca = geo.pca_frame(q)
        _, tight = geo.tight_frame(h, [parent_rot, pca])
        # a segment of a bent shape: tilt the region's own frame onto the run, without any extra roll
        run = geo.tilt_onto(region.rot, pca[:, 0])
        best = min(vol(tight), vol(run), vol(parent_rot))
        if vol(parent_rot) <= 1.15 * best:
            r = parent_rot
        else:
            r = geo.snap_angle(run if vol(run) <= 1.15 * best else tight, part["angle_snap"])
        lo, hi = geo.box_in(h, r)
        x = _Leaf()
        x.p, x.rot, x.cuts = q, r, cuts
        pd = pads(r)
        fixed = np.zeros((3, 2), bool)          # sides facing a neighbour stay put, so chains have no gaps
        for c in cuts:
            d = r.T @ c
            ax = int(np.abs(d).argmax())
            if abs(d[ax]) > 0.8:
                fixed[ax, int(d[ax] > 0)] = True
        x.lo, x.hi, x.held = _trim(q @ r, lo - pd, hi + pd, weight, miss, fixed)
        x.vol = float(np.prod(x.hi - x.lo))
        return x

    total = len(p) * weight
    price = part["cuboid_cost"]

    def error(x):                               # overshoot + loss, as a share of the region's volume
        return (x.vol + (len(x.p) - 2 * x.held) * weight) / total

    def grow(x, depth):
        """Split all the way down; only pieces that could never pay for another cuboid stop early."""
        x.kids, x.extra = None, 0.0
        if depth < 9 and error(x) > price:
            halves = _split(x, pads, small, rng)
            if halves is not None:
                parts, along = halves
                x.extra = price * 12 * (1 - along) ** 2     # shaving slivers off a bar must be worth a lot
                x.kids = [grow(leaf(q, x.rot, c), depth + 1) for q, c in parts]
        return x

    def prune(x, price):
        """(cost, leaves): keep a split only where the better fit is worth the additional cuboids."""
        own = error(x) + price
        if x.kids:
            a, b = (prune(k, price) for k in x.kids)
            split = a[0] + b[0] + x.extra * price / part["cuboid_cost"]
            if split < own:
                return split, a[1] + b[1]
        return own, [x]

    tree = grow(leaf(p, region.rot, []), 0)
    leaves = prune(tree, price)[1]
    while len(leaves) > part["max_cuboids"]:
        price *= 1.25
        leaves = prune(tree, price)[1]
    return [Box.of(x.rot, x.lo, x.hi) for x in leaves]


def _trim(q, lo, hi, weight, miss, fixed):
    """Move each face inwards to where the box overlaps its points best.

    Tversky overlap: `miss` > 1 makes lost volume cost more than overshoot, which keeps tips and edges.
    Returns (lo, hi, points covered).
    """
    lo, hi, n = lo.copy(), hi.copy(), len(q)
    steps = np.linspace(0, 0.4, 33)
    for _ in range(3):
        for ax in range(3):
            o = [a for a in range(3) if a != ax]
            for end in (0, 1):
                if fixed[ax, end]:
                    continue
                ext = hi - lo
                c = np.sort(q[((q[:, o] >= lo[o]) & (q[:, o] <= hi[o])).all(1), ax])
                c = c[(c >= lo[ax]) & (c <= hi[ax])]
                if end == 0:
                    at = lo[ax] + steps * ext[ax]
                    inside = (len(c) - np.searchsorted(c, at)) * weight
                else:
                    at = hi[ax] - steps * ext[ax]
                    inside = np.searchsorted(c, at, "right") * weight
                over = np.maximum(ext[o[0]] * ext[o[1]] * ext[ax] * (1 - steps) - inside, 0)
                k = int((inside / (inside + over + miss * np.maximum(n * weight - inside, 0) + 1e-300)).argmax())
                if end == 0:
                    lo[ax] = at[k]
                else:
                    hi[ax] = at[k]
    return lo, hi, int(((q >= lo) & (q <= hi)).all(1).sum())


def _split(x: _Leaf, pads, small, rng):
    """Best cutting plane: the one whose two halves need the least box volume."""
    q = x.p
    s = q if len(q) <= 1200 else q[np.sort(rng.choice(len(q), 1200, replace=False))]
    l = s @ x.rot
    ext = x.hi - x.lo
    best, cut = np.inf, None
    pr = pads(x.rot)
    for ax in range(3):
        if ext[ax] < small:
            continue
        for f in np.linspace(0.12, 0.88, 13):
            if min(f, 1 - f) * ext[ax] < 0.6 * small:       # no chips below the wanted detail
                continue
            c = x.lo[ax] + f * ext[ax]
            m = l[:, ax] < c
            k = int(m.sum())
            if k < 12 or len(l) - k < 12:
                continue
            v = 0.0
            for side in (m, ~m):
                u = s[side]
                r = geo.pca_frame(u)
                v += min(np.prod(np.ptp(l[side], axis=0) + 2 * pr), np.prod(np.ptp(u @ r, axis=0) + 2 * pads(r)))
            # near ties go to the middle; cutting across the run beats shaving slivers off its side
            v *= (1 + 0.02 * abs(f - 0.5)) * (1 + 0.35 * (1 - ext[ax] / ext.max()))
            if v < best:
                best, cut = v, (ax, c)
    if cut is None:
        return None
    m = (q @ x.rot)[:, cut[0]] < cut[1]
    if m.sum() < 8 or (~m).sum() < 8:
        return None
    n = x.rot[:, cut[0]]
    return ((q[m], [*x.cuts, n]), (q[~m], [*x.cuts, -n])), ext[cut[0]] / ext.max()


# ---------------------------------------------------------------- entry point

def fit_region(region: Region, part, allow_oriented: bool, seed: int, fineness=1.0):
    """Returns (boxes, info)."""
    rng = np.random.default_rng(seed)
    want = part["strategy"]
    fill = region.solid.mean()
    tries = {"box": fit_box(region)}
    if want == "auto" and fill >= 0.985:            # it already is a cuboid; keep it exact
        return tries["box"], {"strategy": "box", "volume_iou": round(float(fill), 4), "cuboids": 1}
    if want in ("auto", "voxel"):
        tries["voxel"] = fit_voxel(region, part)
    if want == "oriented" or (want == "auto" and allow_oriented):
        tries["oriented"] = fit_oriented(region, part, rng)
    if want != "auto":
        tries = {want: tries[want]}
    best = None
    for name, boxes in tries.items():
        iou = overlap(region, boxes, np.random.default_rng(seed))
        s = score(iou, len(boxes), fineness)
        if len(boxes) > part["max_cuboids"] and len(tries) > 1:
            s -= 0.1 * (len(boxes) / part["max_cuboids"] - 1)
        if best is None or s > best[0]:
            best = (s, name, boxes, iou)
    _, name, boxes, iou = best
    return boxes, {"strategy": name, "volume_iou": round(iou, 4), "cuboids": len(boxes)}


def lab_of(rgba):
    return srgb_to_lab(rgba[..., :3])
