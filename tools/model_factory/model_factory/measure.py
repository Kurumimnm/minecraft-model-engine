"""Numbers comparing prototype and result. They support a human decision, they do not replace it."""
from __future__ import annotations

import numpy as np

from .geometry import Surface
from .mathx import srgb_to_lab
from .render import VIEWS, render, silhouette


def iou(a, b):
    u = (a | b).sum()
    return float((a & b).sum() / u) if u else 1.0


def distance_to_boxes(p, boxes):
    """Distance from points to the union of boxes; 0 inside."""
    d = np.full(len(p), np.inf)
    for b in boxes:
        q = np.abs((p - b.center) @ b.rot) - b.size / 2
        d = np.minimum(d, np.linalg.norm(np.maximum(q, 0), axis=1))
    return d


def nearest_on_boxes(p, boxes):
    """The point of the union of boxes nearest to each point; the point itself inside."""
    best, out = np.full(len(p), np.inf), p.copy()
    for b in boxes:
        x = (p - b.center) @ b.rot
        q = b.center + np.clip(x, -b.size / 2, b.size / 2) @ b.rot.T
        d = np.linalg.norm(p - q, axis=1)
        near = d < best
        best[near], out[near] = d[near], q[near]
    return out


def part_metrics(src_tri, surface: Surface, boxes, tri, frame, size, resolution, whole=None):
    """Silhouettes of the part alone, and how far the surfaces are apart.
    whole: the surface with its cuts closed, for the way back."""
    views = {v: iou(silhouette(src_tri, v, frame, size), silhouette(tri, v, frame, size))
             for v in ("front", "left", "top", "perspective")}
    step = max(1, len(surface.points) // 20_000)
    p, w = surface.points[::step], surface.weight[::step]
    out = distance_to_boxes(p, boxes)
    lost = float(w[out > 1.5 * resolution].sum() / w.sum())
    back = Surface(tri, max(resolution / 3, 1e-3), 20_000)
    d_src, _ = back.tree.query(p)
    # result surface to prototype; faces buried between cuboids are skipped
    q = back.points + back.normal[back.owner] * 1e-4
    buried = np.zeros(len(q), bool)
    for b in boxes:
        buried |= b.contains(q, -1e-6)
    d_res, _ = (whole or surface).tree.query(back.points[~buried]) if (~buried).any() else (np.zeros(1), 0)
    p95 = float(max(np.quantile(d_src, 0.95), np.quantile(d_res, 0.95)))
    return {"view_iou": {k: round(v, 4) for k, v in views.items()}, "min_iou": round(min(views.values()), 4),
            "mean_iou": round(float(np.mean(list(views.values()))), 4),
            "surface_p95": round(p95, 5), "surface_p95_cells": round(p95 / resolution, 3), "lost_surface": round(lost, 4)}


def view_metrics(src, res, frame, size, views=VIEWS):
    """Per view: silhouette IoU and mean colour difference where both are visible. Also returns the pictures."""
    out, pics = {}, {}
    for v in views:
        a, ma, _ = render(src, v, frame, size)
        b, mb, _ = render(res, v, frame, size)
        ua, _, _ = render(src, v, frame, size, lit=False)
        ub, _, _ = render(res, v, frame, size, lit=False)
        both = ma & mb
        de = np.linalg.norm(srgb_to_lab(ua[both]) - srgb_to_lab(ub[both]), axis=1) if both.any() else np.zeros(1)
        out[v] = {"iou": round(iou(ma, mb), 4), "color_delta_e": round(float(de.mean()), 2)}
        diff = np.full((size, size, 3), 0.12)
        diff[both] = 0.75
        diff[ma & ~mb] = [0.95, 0.35, 0.2]      # in the prototype only
        diff[mb & ~ma] = [0.2, 0.55, 0.95]      # in the result only
        pics[v] = (a, b, diff)
    return out, pics
