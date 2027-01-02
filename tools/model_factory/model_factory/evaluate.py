"""Compares a cuboid asset with its prototype beyond the outline.

    views     outline from ten directions, depth, and the inner lines (edges of plates, brows, mouths)
    details   every thin bit and every separate piece of the prototype: is it still there, and does it reach its tip
    colours   the main colours of the prototype and how much of each is still visible, and the pattern
    joints    bones that lost their shape, and limbs that no longer touch the limb they hang on
    motion    the skinned prototype and the cuboids in the same poses: outline, holes that open and pieces that come
              off while moving

The numbers point at places to look at. They do not judge taste.
"""
from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from . import animation, asset
from .geometry import Surface, normals
from .mathx import srgb_to_lab
from .measure import distance_to_boxes, iou, nearest_on_boxes
from .render import VIEWS, Frame, Soup, project, raster, render

SIDES = [*VIEWS, "rear", "above", "below"]
POSE_VIEWS = ("front", "left", "perspective")
LIMITS = {"detail": 0.5, "weak": 0.75, "colour": 0.35, "pose_drop": 0.08, "hole": 0.02, "loose": 0.0015}


def _maps(soup, view, frame, size):
    """Unlit colour, mask, depth and lines (steps in depth or direction) of one view."""
    rgb, mask, _ = render(soup, view, frame, size, lit=False)
    fid, bar = raster(soup.tri, view, frame, size)
    _, _, z, _ = project(soup.tri, view, frame, size)
    n, _ = normals(soup.tri)
    ok = fid >= 0
    depth = np.full(fid.shape, np.nan)
    depth[ok] = np.einsum("ij,ij->i", bar[ok], z[fid[ok]]) / frame.radius
    face = np.zeros((*fid.shape, 3))
    face[ok] = n[fid[ok]]
    line = np.zeros(fid.shape, bool)
    for ax in (0, 1):
        a = np.moveaxis(line, ax, 0)
        d, f, m = (np.moveaxis(x, ax, 0) for x in (depth, face, ok))
        both = m[1:] & m[:-1]
        with np.errstate(invalid="ignore"):
            a[1:] |= both & ((np.abs(d[1:] - d[:-1]) > 0.03) | ((f[1:] * f[:-1]).sum(-1) < 0.8))
    return rgb, mask & ok, depth, line


def views(src, res, frame, size):
    out = {}
    for v in SIDES:
        a, ma, da, la = _maps(src, v, frame, size)
        b, mb, db, lb = _maps(res, v, frame, size)
        both = ma & mb
        if not both.any():
            out[v] = {"iou": 0.0}
            continue
        r = max(2, size // 128)
        near = ndimage.distance_transform_edt(~(lb | (mb ^ ndimage.binary_erosion(mb)))) <= r
        lines = float(near[la].mean()) if la.any() else 1.0
        # pattern: brightness after removing what is finer than a few pixels
        la_, lb_ = (ndimage.uniform_filter(np.where(both, srgb_to_lab(x)[..., 0], 0), 5) for x in (a, b))
        w = ndimage.uniform_filter(both.astype(float), 5) > 0.99
        x, y = la_[w], lb_[w]
        flat = not len(x) or x.std() < 2
        out[v] = {"iou": round(iou(ma, mb), 4), "depth_error": round(float(np.median(np.abs(da - db)[both])), 4),
                  "lines_kept": round(lines, 3),
                  "pattern": None if flat or y.std() < 1e-6 else round(float(np.corrcoef(x, y)[0, 1]), 3)}
    return out


def details(proto, boxes, cell):
    """Coverage of every thin bit, and of every separate piece that is not one."""
    items = [("detail", i, x["faces"], x["thickness"]) for i, x in enumerate(proto.details)]
    taken = proto.detail
    size = float(np.ptp(proto.tri, (0, 1)).max())
    wide, _ = proto.thickness
    for c in range(len(proto.closed)):
        f = np.flatnonzero((proto.component == c) & ~taken)
        if len(f) and np.ptp(proto.tri[f], (0, 1)).max() > size * 0.012:
            items.append(("piece", c, f, float(np.median(wide[f]))))
    out = []
    m = proto.mesh
    for kind, i, f, t in items:
        s = Surface(proto.tri[f], max(t, cell) / 3, 1500)
        d = distance_to_boxes(s.points, boxes)
        limit = max(0.35 * t, 0.35 * cell)
        kept = float(s.weight[d <= limit].sum() / s.weight.sum())
        rest = proto.tri[(proto.component == proto.component[f[0]])].mean((0, 1)) if kind == "detail" else None
        tip = s.points[np.linalg.norm(s.points - rest, axis=1).argmax()] if rest is not None else None
        long = float(np.ptp(proto.tri[f], (0, 1)).max())
        reach = 1 - min(float(distance_to_boxes(tip[None], boxes)[0]) / max(long, 1e-9), 1) if tip is not None else 1.0
        out.append({"kind": kind, "index": int(i), "bone": m.bones[int(np.bincount(m.face_bone[f]).argmax())].name,
                    "at": asset.num(proto.tri[f].mean((0, 1)), 3), "length": round(long, 4), "thickness": round(float(t), 4),
                    "kept": round(kept, 3), "reach": round(reach, 3),
                    "state": "lost" if kept < LIMITS["detail"] else "weak" if min(kept, reach) < LIMITS["weak"] else "ok"})
    return out


def colours(src, res, frame, size, count=8):
    """Main colours seen on the prototype and the share of their area that shows up in the result."""
    a, b = [], []
    for v in VIEWS:
        x, mx, _ = render(src, v, frame, size, lit=False)
        y, my, _ = render(res, v, frame, size, lit=False)
        a.append(x[mx])
        b.append(y[my])
    a, b = np.vstack(a), np.vstack(b)
    la, lb = srgb_to_lab(a), srgb_to_lab(b)
    pick = [int(np.linalg.norm(la - np.median(la, 0), axis=1).argmin())]
    d = np.linalg.norm(la - la[pick[0]], axis=1)
    while len(pick) < count and d.max() > 14:
        # the centre of the crowd around the farthest colour, so a stray pixel is no colour of its own
        far = la[int(d.argmax())]
        near = np.flatnonzero(np.linalg.norm(la - far, axis=1) < 12)
        if len(near) < 0.0015 * len(la):
            d[near] = 0
            continue
        pick.append(int(near[np.linalg.norm(la[near] - la[near].mean(0), axis=1).argmin()]))
        d = np.where(d == 0, 0, np.minimum(d, np.linalg.norm(la - la[pick[-1]], axis=1)))
    centre = la[pick]

    def share(l):
        return np.bincount(np.linalg.norm(l[:, None] - centre[None], axis=2).argmin(1), minlength=len(pick)) / len(l)

    return [{"colour": "#" + "".join(f"{round(float(c) * 255):02x}" for c in a[p]), "prototype": round(float(x), 4),
             "result": round(float(y), 4), "state": "lost" if y < LIMITS["colour"] * x else "ok"}
            for p, x, y in zip(pick, share(la), share(lb))]


def joints(proto, d, where):
    """Bones whose shape vanished, and neighbours that touched in the prototype but no longer do."""
    m, out = proto.mesh, []
    boxes = {}
    for c, b in zip(d["cuboids"], asset.boxes(d)):
        boxes.setdefault(c["bone"], []).append(b)
    for x in d["meshes"]:
        for b in x["bones"]:
            boxes.setdefault(b, [])
    size = float(np.ptp(proto.tri, (0, 1)).max())
    w = proto.welded
    for i, name in where.items():
        f = m.face_bone == i
        if f.any() and name not in boxes:
            out.append({"bone": name, "problem": "no cuboids", "faces": int(f.sum())})
    for i, name in where.items():
        p = m.bones[i].parent
        if p not in where or not boxes.get(name) or not boxes.get(where[p]):
            continue
        shared = np.intersect1d(w[m.face_bone == i], w[m.face_bone == p])
        if not len(shared):
            continue
        at = np.zeros((int(w.max()) + 1, 3))
        at[w.reshape(-1)] = proto.tri.reshape(-1, 3)
        pts = at[shared]
        mine, other = boxes[name], boxes[where[p]]
        gap = float(np.median(np.minimum(distance_to_boxes(nearest_on_boxes(pts, mine), other),
                                         distance_to_boxes(nearest_on_boxes(pts, other), mine))))
        if gap > size * 0.02:
            out.append({"bone": name, "parent": where[p], "problem": "apart at rest", "blocks": round(gap, 4)})
    return out


def posed(proto, tracks, t):
    """Vertices of the prototype in a pose of one of its own clips."""
    m, rig = proto.mesh, proto.mesh.rig
    a, ai = rig.matrix, np.linalg.inv(rig.matrix)
    memo, rest = {}, {}
    move = np.array([a @ rig.world(n, tracks, t, memo) @ np.linalg.inv(rig.world(n, memo=rest)) @ ai for n in rig.bone_nodes])
    v = np.c_[m.vertices, np.ones(len(m.vertices))]
    out = np.zeros((len(v), 3))
    for k in range(m.joints.shape[1]):
        out += m.weights[:, k, None] * np.einsum("nij,nj->ni", move[m.joints[:, k]], v)[:, :3]
    return out


def pieces(boxes, step, reach):
    """Number of the connected heap every cuboid belongs to, and how far each heap is from the largest one.
    Cuboids count as touching when their surfaces come closer than `reach`."""
    pts, who = [], []
    for i, b in enumerate(boxes):
        n = np.clip(np.ceil(b.size / step).astype(int) + 1, 2, 9)
        g = np.stack(np.meshgrid(*[np.linspace(-0.5, 0.5, k) for k in n], indexing="ij"), -1).reshape(-1, 3)
        g = g[(np.abs(g) > 0.499).any(1)]
        pts.append(b.center + (g * b.size) @ b.rot.T)
        who.append(np.full(len(g), i))
    pts, who = np.vstack(pts), np.concatenate(who)
    tree = cKDTree(pts)
    a, b = tree.query_pairs(reach + step * 0.75, output_type="ndarray").T
    a, b = who[a], who[b]
    _, lab = connected_components(coo_matrix((np.ones(len(a)), (a, b)), (len(boxes), len(boxes))), False)
    area = np.bincount(lab, [2 * (b.size[0] * b.size[1] + b.size[1] * b.size[2] + b.size[0] * b.size[2]) for b in boxes])
    main = int(area.argmax())
    rest = cKDTree(pts[lab[who] == main])
    away = [0.0 if k == main else float(rest.query(pts[lab[who] == k])[0].min()) for k in range(len(area))]
    return lab, away, area / area.sum()


def loose(d, clip, size, count=4):
    """Cuboids that are part of the body at rest and float beside it in motion."""
    step, reach = size / 90, size / 90
    lab, away, _ = pieces(asset.boxes(d), step, reach)
    home = np.array([away[k] == 0 for k in lab])
    found = {}
    for i in range(count):
        t = clip["duration"] * (i + 0.5) / count
        now, far, share = pieces(asset.boxes(d, animation.sample(d, clip, t)), step, reach)
        for k in range(len(far)):
            mine = np.flatnonzero((now == k) & home)
            if far[k] > reach * 1.5 and len(mine):
                bones = tuple(sorted({d["cuboids"][j]["bone"] for j in mine}))
                if bones not in found or far[k] > found[bones]["blocks"]:
                    found[bones] = {"bones": list(bones), "time": round(float(t), 3), "cuboids": [d["cuboids"][j]["id"] for j in mine],
                                    "blocks": round(far[k], 4), "share": round(float(share[k]), 4)}
    return sorted(found.values(), key=lambda x: -x["share"])


def motion(proto, d, root, clips, moved, rest_iou, size, count=4):
    """Outline of prototype and result in the same poses, against how well they match at rest."""
    out, pics = {}, []
    if not proto.mesh.rig:
        return out, pics
    source = dict(proto.mesh.rig.clips)
    for name, clip in clips.items():
        tracks = source.get(moved[name]["source"])
        if tracks is None:
            continue
        start = moved[name].get("trimmed", 0.0)
        worst = None
        for i in range(count):
            t = clip["duration"] * (i + 0.5) / count
            tri = posed(proto, tracks, t + start)[proto.mesh.faces]
            frame = Frame.around(tri.reshape(-1, 3))
            a = Soup(tri, proto.soup().shade)
            b = asset.soup(d, root, animation.sample(d, clip, t))
            for v in POSE_VIEWS:
                ma, mb = raster(tri, v, frame, size)[0] >= 0, raster(b.tri, v, frame, size)[0] >= 0
                inner = ndimage.binary_erosion(ma, iterations=max(2, size // 100))
                hole = float((inner & ~mb).sum() / max(ma.sum(), 1))
                row = {"time": round(t, 3), "view": v, "iou": round(iou(ma, mb), 4), "hole": round(hole, 4),
                       "drop": round(rest_iou[v] - iou(ma, mb), 4)}
                if worst is None or row["drop"] + 2 * row["hole"] > worst[0]["drop"] + 2 * worst[0]["hole"]:
                    worst = row, a, b, frame
        row, a, b, frame = worst
        row["state"] = "check" if row["drop"] > LIMITS["pose_drop"] or row["hole"] > LIMITS["hole"] else "ok"
        row["loose"] = loose(d, clip, float(np.ptp(proto.tri, (0, 1)).max())) if d["cuboids"] else []
        if any(x["share"] > LIMITS["loose"] for x in row["loose"]):
            row["state"] = "check"
        out[name] = row
        pics.append((f"{name} {row['time']:.2f}s", render(a, row["view"], frame, 384)[0], render(b, row["view"], frame, 384)[0]))
    return out, pics


def close_ups(proto, src, res, found, count=6):
    """The worst and the largest details, near."""
    items = [x for x in found if x["kind"] == "detail"]
    items.sort(key=lambda x: ({"lost": 0, "weak": 1, "ok": 2}[x["state"]], -x["length"]))
    out, span = [], float(np.ptp(proto.tri, (0, 1)).max())
    for x in items[:count]:
        f = proto.details[x["index"]]["faces"]
        c = Frame.around(proto.tri[f].reshape(-1, 3))
        c.radius = max(c.radius * 1.5, span / 22)
        view = "aside" if c.center[0] < 0 else "above"
        out.append((f"{x['bone']} #{x['index']} {x['state']}", render(src, view, c, 256)[0], render(res, view, c, 256)[0]))
    return out


def sheet(rows):
    """One picture of labelled pairs: prototype on the left, result on the right."""
    lines = []
    for row in rows:
        if not row:
            continue
        cells = []
        for text, a, b in row:
            im = Image.fromarray(np.round(np.clip(np.hstack([a, b]), 0, 1) * 255).astype(np.uint8))
            im = im.resize((512, 256), Image.LANCZOS)
            ImageDraw.Draw(im).text((6, 4), text, fill=(255, 255, 255))
            cells.append(np.asarray(im))
        for i in range(0, len(cells), 3):
            part = cells[i:i + 3]
            part += [np.full((256, 512, 3), 30, np.uint8)] * (3 - len(part))
            lines.append(np.hstack(part))
    return Image.fromarray(np.vstack(lines))


def evaluate(proto, d, root, clips=None, moved=None, where=None, cell=None, size=256):
    """(report, picture, reasons to look again)."""
    src, res = proto.soup(), asset.soup(d, root)
    frame = Frame.around(proto.tri.reshape(-1, 3))
    span = float(np.ptp(proto.tri, (0, 1)).max())
    r = {"views": views(src, res, frame, size)}
    r["details"] = details(proto, asset.boxes(d), cell or span / 64) if d["cuboids"] and not d["meshes"] else []
    r["colours"] = colours(src, res, frame, size)
    r["joints"] = joints(proto, d, where or {})
    r["motion"], poses = motion(proto, d, root, clips or {}, moved or {}, {v: r["views"][v]["iou"] for v in POSE_VIEWS}, size)
    v = r["views"].values()
    r["summary"] = {
        "iou_min": min(x["iou"] for x in v), "iou_mean": round(float(np.mean([x["iou"] for x in v])), 4),
        "lines_kept": round(float(np.mean([x.get("lines_kept", 0) for x in v])), 3),
        "pattern": (lambda p: round(float(np.mean(p)), 3) if p else None)([x["pattern"] for x in v if x.get("pattern") is not None]),
        "details": {s: sum(x["state"] == s for x in r["details"]) for s in ("ok", "weak", "lost")},
        "colours_lost": sum(x["state"] == "lost" for x in r["colours"]),
        "joint_problems": len(r["joints"]), "clips_to_check": sum(x["state"] != "ok" for x in r["motion"].values())}
    why = [f"{x['kind']} {x['index']} on bone '{x['bone']}' near {x['at']} is missing" for x in r["details"] if x["state"] == "lost"]
    why += [f"colour {x['colour']} all but disappeared" for x in r["colours"] if x["state"] == "lost"]
    why += [f"bone '{x['bone']}': {x['problem']}" for x in r["joints"]]
    why += [f"clip '{k}' at {x['time']} s, view '{x['view']}': outline {x['drop']:+.3f} worse than at rest, "
            f"{x['hole']:.1%} open holes" for k, x in r["motion"].items()
            if x["drop"] > LIMITS["pose_drop"] or x["hole"] > LIMITS["hole"]]
    why += [f"clip '{k}' at {y['time']} s: {len(y['cuboids'])} cuboids of {', '.join(y['bones'])} ({y['cuboids'][0]} ...) float "
            f"{y['blocks']} blocks beside the body" for k, x in r["motion"].items() for y in x["loose"] if y["share"] > LIMITS["loose"]]
    look = [(v, render(src, v, frame, 384)[0], render(res, v, frame, 384)[0]) for v in ("front", "perspective", "rear")]
    return r, sheet([look, close_ups(proto, src, res, r["details"]), poses]), why
