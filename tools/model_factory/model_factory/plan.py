"""Looks at a prototype and suggests how to cut it into parts and how fine each part has to be.

Everything is measured, nothing is guessed from names: how thick the model is around every face, which thin bits stick
out of a thicker body (horns, claws, fins, trims, buckles), and how fast the colours change. The suggestion is a list
of ordinary part settings, so it can be written to a config file, edited by hand and converted again.
"""
from __future__ import annotations

import glob

import numpy as np
from scipy import ndimage
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from . import geometry as geo
from .mathx import srgb_to_lab
from .shading import sample

THIN = 0.5              # a detail is thinner than this share of the body it belongs to
CELLS = 128             # of the analysis grid, along the longest side
RADII = (1, 1.5, 2, 3, 4, 5.5, 7.5, 10, 14, 20, 28, 40)


def occupancy(proto):
    """(solid cells of the whole model, lower corner, cell size)."""
    lo, hi = proto.tri.min((0, 1)), proto.tri.max((0, 1))
    c = float((hi - lo).max()) / CELLS
    lo = lo - 2 * c
    dims = np.ceil((hi - lo) / c).astype(int) + 2
    solid = np.zeros(dims, bool)
    shut = proto.closed[proto.component]
    if shut.any():
        solid |= geo.solid_grid(proto.tri[shut], lo, np.full(3, c), dims)
    for k in np.flatnonzero(~proto.closed):
        s = proto.component == k
        if proto.sheet[s].all():
            continue
        t = proto.tri[s]
        a = np.maximum(np.floor((t.min((0, 1)) - lo) / c).astype(int) - 1, 0)
        b = np.minimum(np.ceil((t.max((0, 1)) - lo) / c).astype(int) + 1, dims)
        solid[tuple(slice(x, y) for x, y in zip(a, b))] |= geo.vote_grid(t, lo + a * c, np.full(3, c), b - a)
    return solid, lo, c


def thickness(proto):
    """Around every face: the diameter of the largest ball or upright cube inside the model that touches this spot, in blocks."""
    solid, lo, c = proto.occupancy
    pad = np.pad(solid, 1)
    depth = ndimage.distance_transform_edt(pad)
    block = ndimage.distance_transform_cdt(pad, "chessboard")       # the same with cubes: edges of a block are not thin
    width = np.where(pad, c, 0.0)
    for r in RADII:
        seed = depth >= r
        if not seed.any():
            break
        near = ndimage.distance_transform_edt(~seed) < r
        if (block >= r).any():
            near |= ndimage.distance_transform_cdt(block < r, "chessboard") < r
        width[pad & near] = 2 * r * c
    n, _ = geo.normals(proto.tri)
    best = np.zeros(len(proto.tri))
    for k in (0.8, 1.5):
        ix = np.floor((proto.tri.mean(1) - n * c * k - lo) / c).astype(int) + 1
        ix = np.clip(ix, 0, np.array(pad.shape) - 1)
        best = np.maximum(best, width[tuple(ix.T)])
    best[best == 0] = c                     # thinner than a cell
    return best, c


def _patches(proto, faces):
    """Connected groups among the given faces: a label per face."""
    f = proto.welded[faces]
    e = np.sort(np.vstack([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]]), 1)
    own = np.tile(np.arange(len(faces)), 3)
    _, eid = np.unique(e, axis=0, return_inverse=True)
    eid = eid.reshape(-1)
    m = coo_matrix((np.ones(len(own)), (own, eid)), (len(faces), eid.max() + 1)).tocsr()
    return connected_components(m @ m.T, False)[1]


def details(proto):
    """[{faces, thickness, length, body}] of thin bits that stand out from the body of the same node and bone.

    A limb that stands out is searched again for claws and trims of its own. No face is in two of them.
    """
    m = proto.mesh
    wide, _ = proto.thickness
    area = geo.normals(proto.tri)[1]
    size = float(np.ptp(proto.tri, (0, 1)).max())

    def search(mine, depth):
        # the body is where the bulk is: antlers may have more surface than the head, but not more volume
        order = mine[np.argsort(-wide[mine])]
        bulk = np.cumsum(area[order] * wide[order] ** 2)
        body = wide[order[np.searchsorted(bulk, bulk[-1] * 0.25)]]
        thin = mine[wide[mine] < THIN * body]
        if not len(thin) or len(thin) == len(mine):
            return []
        out = []
        lab = _patches(proto, thin)
        for p in np.unique(lab):
            f = thin[lab == p]
            width = float(np.average(wide[f], weights=area[f] + 1e-12))
            length = float(np.ptp(proto.tri[f], (0, 1)).max())
            # crumbs along an edge are not a feature
            if length < max(1.2 * width, size * 0.012) or area[f].sum() < (size * 0.01) ** 2 or len(f) < 3:
                continue
            inner = search(f, depth + 1) if depth < 2 and length > size * 0.12 and len(f) > 60 else []
            rest = f[~np.isin(f, np.concatenate([x["faces"] for x in inner]))] if inner else f
            if len(rest):
                width = float(np.average(wide[rest], weights=area[rest] + 1e-12))
                out.append({"faces": rest, "thickness": width, "length": length, "body": float(body)})
            out += inner
        return out

    key = m.face_node * (len(m.bones) + 1) + m.face_bone
    return [x for k in np.unique(key) for x in search(np.flatnonzero(key == k), 0)]


def _snap(x):
    """Nearest power of two, so cells of different parts share a grid."""
    return float(2.0 ** np.round(np.log2(x)))


def texel_need(proto, faces, density, most):
    """How many times denser than `density` the texture must be before cells stop mixing different colours."""
    if most < 2:
        return 1
    step = 1 / density
    s = geo.Surface(proto.tri[faces], step / 6, 40_000)
    if len(s.points) < 40:
        return 1
    n, _ = geo.normals(proto.tri[faces])
    p = s.points
    bary = geo.closest_on_triangles(p, proto.tri[faces][s.owner])[1]
    rgba, glow = sample(proto.mesh, faces[s.owner], bary)
    lab = srgb_to_lab(np.maximum(rgba[:, :3], glow))
    side = np.abs(n[s.owner]).argmax(1) * 2 + (np.take_along_axis(n[s.owner], np.abs(n[s.owner]).argmax(1)[:, None], 1)[:, 0] > 0)

    def mixed(k):
        ix = np.c_[np.floor(p / (step / k)).astype(np.int64), side]
        _, g = np.unique(ix, axis=0, return_inverse=True)
        g = g.reshape(-1)
        w = np.bincount(g, s.weight)
        mean = np.stack([np.bincount(g, s.weight * lab[:, i]) for i in range(3)], 1) / np.maximum(w, 1e-12)[:, None]
        off = np.linalg.norm(lab - mean[g], axis=1)
        o = np.argsort(-off)                    # an eye is small: judge by the worst tenth, not by the average
        o = o[np.cumsum(s.weight[o]) <= s.weight.sum() * 0.1]
        return float(np.average(off[o], weights=s.weight[o])) if len(o) else 0.0

    k, now = 1, mixed(1)
    while k * 2 <= most:
        finer = mixed(k * 2)
        if now < 8 or finer > now * 0.8:
            break
        k, now = k * 2, finer
    return k


def suggest(proto, cfg, rest=None):
    """Part settings for the faces in `rest` (all when None), details before the bodies they stand on."""
    m, auto = proto.mesh, cfg["auto"]
    free = np.ones(len(m.faces), bool) if rest is None else rest
    wide, _ = proto.thickness
    area = geo.normals(proto.tri)[1]
    size = float(np.ptp(proto.tri, (0, 1)).max())
    d = cfg["defaults"]
    from .config import slug
    out, used = [], {p["id"] for p in cfg["parts"]}

    def unique(base):
        pid, k = base, 2
        while pid in used:
            pid, k = f"{base}_{k}", k + 1
        used.add(pid)
        return pid

    def near(a, b, tol):
        """Does a, mirrored about x = 0, lie on b?"""
        return bool(np.quantile(b.tree.query(a.points * [-1, 1, 1])[0], 0.98) <= tol)

    seen: list = []
    for n, node in enumerate(m.node_names):
        on = free & (m.face_node == n)
        bones = np.unique(m.face_bone[on])
        for b in bones:
            here = on & (m.face_bone == b)
            fine = here & proto.detail
            name = slug(m.bones[b].name) if len(bones) > 1 else slug(node)
            where = {"nodes": [glob.escape(node)], **({"bones": [glob.escape(m.bones[b].name)]} if len(bones) > 1 else {})}
            pieces = [("detail", fine, True)] if len(bones) > 1 else [
                ("detail", here & (proto.detail_index == i), int(i)) for i in np.unique(proto.detail_index[fine])]
            for kind, mask, which in (*pieces, ("body", here & ~fine, None)):
                if not mask.any():
                    continue
                f = np.flatnonzero(mask)
                w = np.sort(wide[f])
                if kind == "detail":
                    t = float(np.average(wide[f], weights=area[f] + 1e-12))
                    res = np.clip(t / (1.5 if which is True or t < size / 30 else 3), size / 160, size / 40)
                    # few cuboids for each separate bit, more where a whole limb hangs on
                    long = float(np.ptp(proto.tri[f], (0, 1)).max()) > size * 0.15 and which is not True
                    s = {"max_cuboids": 40 if long else 10, "protect": True, "cuboid_cost": 0.008 if long else 0.04}
                else:
                    t = float(w[int(len(w) * 0.8)])
                    # without a skeleton the head and its face are in this piece too
                    whole = len(m.bones) == 1 and len(m.node_names) == 1
                    res = np.clip(t / (8 if whole else 5), size / 90, size / 20)
                    s = {"max_cuboids": 160 if whole else 24, "cuboid_cost": 0.002 if whole else 0.02}
                    if whole:               # steps of a slanted grid look ragged on something this large
                        s["angle_snap"] = 90
                if auto["detail"] > 1:      # half the cell means four times as many on the surface
                    more = auto["detail"] ** 2
                    s["max_cuboids"], s["cuboid_cost"] = min(round(s["max_cuboids"] * more), 4096), s["cuboid_cost"] / more
                s["resolution"] = _snap(res / auto["detail"])
                if proto.sheet[f].any():
                    s["thickness"] = min(d["thickness"], s["resolution"])
                k = texel_need(proto, f, cfg["texture"]["density"], auto["max_density"])
                if k > 1:
                    s["density"] = cfg["texture"]["density"] * k
                surf = geo.Surface(proto.tri[f], s["resolution"] / 2, 20_000)
                ok = s["resolution"] * 0.35 * 1.6
                if near(surf, surf, ok):
                    s["symmetry"] = "x"
                else:
                    for q, other, r in seen:
                        if r == s["resolution"] and near(surf, other, ok) and near(other, surf, ok):
                            s["mirror"] = q
                            break
                match = {**where, "detail": which} if kind == "detail" else dict(where)
                pid = unique(name if which is None else f"{name}_detail" if which is True else f"{name}_detail_{which:02d}")
                if "mirror" not in s:
                    seen.append((pid, surf, s["resolution"]))
                out.append({"id": pid, "match": match, "overrides": s,
                            "auto": True, **{**d, **s}})
    return out


def picture(proto, parts, face_part, size=900):
    """The prototype with every part in its own colour and its name on it, from three sides."""
    import colorsys

    from PIL import Image, ImageDraw

    from .render import Frame, Soup, render
    col = np.array([colorsys.hsv_to_rgb((i * 0.618034) % 1, 0.45 + 0.4 * (i % 3) / 2, 0.95) for i in range(len(parts))])
    frame = Frame.around(proto.tri.reshape(-1, 3))
    soup = Soup(proto.tri, lambda f, b: (np.c_[col[face_part[f]], np.ones(len(f))], np.zeros((len(f), 3))), face_part)
    out = []
    names = [p["id"] for p in parts]
    long = names[0].split("_detail")[0]             # one mesh: the shared beginning says nothing
    if len(names) > 2 and all(n.startswith(long) for n in names):
        names = [n[len(long):].strip("_").replace("detail_", "#") or n for n in names]
    for view in ("front", "perspective", "back"):
        rgb, _, lab = render(soup, view, frame, size)
        im = Image.fromarray(np.round(rgb * 255).astype(np.uint8))
        d = ImageDraw.Draw(im)
        for i, p in enumerate(parts):
            ys, xs = np.nonzero(lab == i)
            if len(xs) < 30:
                continue
            k = np.argmin((xs - xs.mean()) ** 2 + (ys - ys.mean()) ** 2)
            x, y = float(xs[k]), float(ys[k])
            box = d.textbbox((x, y), names[i], anchor="mm")
            d.rectangle([box[0] - 2, box[1] - 1, box[2] + 2, box[3] + 1], fill=(20, 22, 26))
            d.text((x, y), names[i], fill=tuple(int(c * 255) for c in col[i]), anchor="mm")
        out.append(np.asarray(im))
    return Image.fromarray(np.hstack(out))
