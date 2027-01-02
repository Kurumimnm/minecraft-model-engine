"""A 3D model as the reference for a new design, instead of a surface to follow.

Following the surface keeps every bump and gives hundreds of small cuboids: heads fall into crumbs, and a stiff piece of
tail turns as a block. Here the model is only looked at. It is drawn from all sides with a ruler in the units of the
design, its cross-sections are measured, and whoever designs (see analyze.py) builds a Minecraft model out of few
cuboids with a meaning: a skull, a snout, a horn, one link of a tail.
"""
from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from . import analyze, convert, make
from .asset import num
from .render import Frame, _camera, render

log = logging.getLogger("model_factory")
STYLES = ("remake", "trace")
SIDES = ("front", "back", "left", "right", "top", "bottom", "perspective")
SIZE = 1100
RULES = [
    "The pictures show the real model; 'model' has its measured sizes. Rulers show the coordinates of the design itself.",
    "Design it anew as a Minecraft model. Do not follow the surface: take over silhouette, proportions, pose, colours and every feature, and say each with few cuboids.",
    "One large box for each mass (skull, snout, jaw, chest, hips, thigh, shin, foot), then plates and tapers for horns, spikes, claws and fins. Angle a part as a whole; no staircases of small boxes.",
    "Let small surface detail become texture: scales, folds, eyes, seams. Use sizes in whole or half pixels.",
    "Limbs, neck and tail are chains: one bone per link, the pivot in the middle of the joint, and each link reaching into the one before it by about half its thickness, so nothing opens when it bends. A long neck or tail has 4 to 8 links.",
    "Name bones for what they are (body, chest, neck_01, head, jaw, tail_01, wing_inner_l, front_leg_upper_l): motions are made from the names.",
]


def _look(soup, view, frame, folder, name):
    rgb, mask, _ = render(soup, view, frame, SIZE, lit=False)
    lit, _, _ = render(soup, view, frame, SIZE)
    a = np.dstack([rgb * 0.45 + lit * 0.55, mask])
    ys, xs = np.flatnonzero(mask.any(1)), np.flatnonzero(mask.any(0))
    a = a[ys[0]:ys[-1] + 1, xs[0]:xs[-1] + 1]
    p = Path(folder) / f"{name}.png"
    Image.fromarray(np.round(a.clip(0, 1) * 255).astype(np.uint8), "RGBA").save(p)
    return p


def ruler(soup, view, frame, path, unit=16):
    """The view with a grid in design units: real coordinates, the same numbers that `at` takes."""
    rgb, _, _ = render(soup, view, frame, SIZE)
    im = Image.fromarray(np.round(rgb.clip(0, 1) * 255).astype(np.uint8))
    d, cam = ImageDraw.Draw(im, "RGBA"), _camera(view)
    k = SIZE / 2 / frame.radius / unit                      # picture points per design unit
    step = next(s for s in (1, 2, 4, 8, 16, 32, 64, 128, 256, 512) if s * k >= 22)
    for row in (0, 1):
        axis = int(np.abs(cam[row]).argmax())
        sign, mid = np.sign(cam[row][axis]), frame.center[axis] * unit
        reach = SIZE / 2 / k
        for n in range(int(np.ceil((mid - reach) / step)), int((mid + reach) // step) + 1):
            v = (n * step - mid) * k * sign
            at = SIZE / 2 + v if row == 0 else SIZE / 2 - v
            line = [(at, 0), (at, SIZE)] if row == 0 else [(0, at), (SIZE, at)]
            d.line(line, fill=(255, 255, 255, 150 if n == 0 else 70 if n % 4 == 0 else 32))
            d.text((at + 2, 2) if row == 0 else (2, at - 11), f"{'xyz'[axis]}{n * step}" if n % 2 == 0 else "", fill=(255, 225, 130))
    im.save(path)


def sections(tri, unit=16, count=14):
    """Extent of slices of equal thickness along z (front to rear) and y (from the ground), in design units."""
    p = np.concatenate([tri.reshape(-1, 3), tri.mean(1), *(tri[:, [i, (i + 1) % 3]].mean(1) for i in range(3))]) * unit
    out = {}
    for axis, name in ((2, "z"), (1, "y")):
        cut = np.linspace(p[:, axis].min(), p[:, axis].max(), count + 1)
        rest = [i for i in (0, 1, 2) if i != axis]
        rows = []
        for a, b in zip(cut[:-1], cut[1:]):
            q = p[(p[:, axis] >= a) & (p[:, axis] <= b)]
            if len(q):
                rows.append({name: num([a, b], 1), **{"xyz"[i]: num([q[:, i].min(), q[:, i].max()], 1) for i in rest}})
        out[f"along_{name}"] = rows
    return out


def brief(out, model, name, text=None, height=None, forward=None, analyzer="session", program=None):
    """Like analyze.brief, for a 3D model. height: of the finished model in blocks; without it the model keeps its size."""
    proto = convert.Prototype(Path(model), make.fresh(height=height, forward=forward))
    soup = proto.soup()
    lo, hi = proto.tri.min((0, 1)), proto.tri.max((0, 1))
    frame = Frame.around(proto.tri.reshape(-1, 3))
    log.info("drawing %s from all sides: %s x %s x %s blocks", Path(model).name, *num(hi - lo, 2))

    def more(b, folder):
        close = []
        for r in b["images"]:
            r.pop("measured")                               # the model itself is measured
            if r["view"] == "perspective":
                (folder / r.pop("ruler")).unlink()
            else:
                ruler(soup, r["view"], frame, folder / r["ruler"])
        # the front fifth of the model and its top, where faces usually are
        for view in ("front", "right"):
            p = _closest(proto.tri)
            f = Frame(p.mean(0), float(np.linalg.norm(np.ptp(p, axis=0))) / 2 * 1.05)
            to = folder / "source" / f"close_{view}_ruler.png"
            ruler(soup, view, f, to)
            close.append(f"source/{to.name}")
        b["model"] = {"file": Path(model).name, "size": num((hi - lo) * 16, 1), "low": num(lo * 16, 1), "high": num(hi * 16, 1),
                      "close_ups": close, **sections(proto.tri),
                      "warnings": proto.mesh.warnings}
        b["rules"] = RULES + b["rules"]

    with tempfile.TemporaryDirectory() as t:
        pictures = [(_look(soup, v, frame, t, v), v) for v in SIDES]
        return analyze.brief(out, name, pictures, text, float((hi - lo)[1] * 16), analyzer, program, more)


def _closest(tri):
    """Corners of the frontmost part of the upper half."""
    p = tri.reshape(-1, 3)
    lo, hi = p.min(0), p.max(0)
    up = p[p[:, 1] > (lo[1] + hi[1]) / 2]
    z = up[:, 2].min()
    return up[up[:, 2] < z + 0.22 * max(hi[1] - lo[1], hi[2] - lo[2])]
