"""Measures pictures, and compares a model with the picture it was designed from. Runs here, sends nothing anywhere.

Two things are kept apart on purpose: this module says how well the 3D prototype follows a 2D picture, evaluate.py how
well the cuboids follow the prototype.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

from .bake import make_palette
from .errors import DesignError, InputError
from .mathx import srgb_to_lab
from .measure import iou
from .render import VIEWS, Frame, render

STRAIGHT = [v for v in VIEWS if v != "perspective"]
MAX_PIXELS = 64_000_000
HEIGHT = 480                    # both sides are compared at this height


def load(path):
    """RGBA 0..1"""
    try:
        with Image.open(path) as im:
            if im.width * im.height > MAX_PIXELS:
                raise InputError(f"{Path(path).name} has more than {MAX_PIXELS // 10 ** 6} million pixels")
            return np.asarray(im.convert("RGBA")) / 255.0
    except InputError:
        raise
    except Exception as e:
        raise InputError(f"cannot read picture {path}: {e}") from e


def subject(img, tolerance=9.0):
    """(mask of what the picture shows, how the background was told apart)."""
    if (img[..., 3] < 0.5).mean() > 0.01:
        return img[..., 3] >= 0.5, "transparency"
    lab = srgb_to_lab(img[..., :3])
    rim = np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]])
    back = np.median(rim, 0)
    if np.quantile(np.linalg.norm(rim - back, axis=1), 0.8) > tolerance:
        # not one colour: let the background change slowly from the border inwards
        near = np.linalg.norm(np.stack(np.gradient(ndimage.gaussian_filter(lab, (1, 1, 0)), axis=(0, 1))), axis=(0, 3)) < 1.2
        how = "smooth background, please check"
    else:
        near = np.linalg.norm(lab - back, axis=-1) <= tolerance
        how = "background colour"
    lab_, _ = ndimage.label(near)
    edge = np.unique(np.concatenate([lab_[0], lab_[-1], lab_[:, 0], lab_[:, -1]]))
    mask = ~np.isin(lab_, edge[edge > 0])
    mask = ndimage.binary_opening(mask, iterations=1)
    lab_, n = ndimage.label(mask, np.ones((3, 3)))
    if n:                                   # dust is not part of the subject
        area = ndimage.sum_labels(mask, lab_, np.arange(1, n + 1))
        mask = np.isin(lab_, np.flatnonzero(area >= max(area.max() * 0.002, 12)) + 1)
    return mask, how


def _crop(mask):
    ys, xs = np.nonzero(mask)
    if not len(ys):
        raise InputError("nothing stands out from the background of the picture")
    return slice(ys.min(), ys.max() + 1), slice(xs.min(), xs.max() + 1)


def colours(rgb, count=8):
    """[(#rrggbb, share)] of the main colours, largest first. Real colours of the picture, not averages."""
    px = rgb.reshape(-1, 3)
    px = px[:: max(1, len(px) // 40_000)]
    px = np.round(px * 63) / 63             # soft gradients count as one colour
    pal = make_palette(px, count, 0)
    k = np.linalg.norm(srgb_to_lab(px)[:, None] - srgb_to_lab(pal)[None], axis=2).argmin(1)
    share = np.bincount(k, minlength=len(pal)) / len(px)
    order = np.argsort(-share)
    return [("#" + "".join(f"{round(c * 255):02x}" for c in pal[i]), round(float(share[i]), 3)) for i in order]


def shades(path, region, colour, count=6):
    """Real colours of a region from dark to light, as far as they have about the hue of `colour`. Light and shadow of the
    picture become the steps of the material; neighbouring materials stay out."""
    img = load(path)
    h, w = img.shape[:2]
    x0, y0, x1, y1 = region
    part = np.s_[int(y0 * h):max(int(np.ceil(y1 * h)), int(y0 * h) + 1), int(x0 * w):max(int(np.ceil(x1 * w)), int(x0 * w) + 1)]
    px = img[part][..., :3][subject(img)[0][part]]
    out = steps(px, colour, count)
    if out is None:
        raise DesignError(f"sample: almost nothing in that region looks like {colour}; check the region or the colour")
    return out


def steps(px, colour, count=6):
    """Shades among the pixels px (n,3) that have about the hue of colour, or None."""
    want = srgb_to_lab(np.array([[int(colour[i:i + 2], 16) for i in (1, 3, 5)]]) / 255)[0]
    lab = srgb_to_lab(px) if len(px) else np.zeros((0, 3))
    dim = (lab[:, :1] + 16) / (want[0] + 16)       # the same hue is paler in shade and stronger in light
    near = np.linalg.norm(lab[:, 1:] - want[1:] * dim, axis=1) < 20
    if near.sum() < 12:
        return None
    px, lab = px[near], lab[near]
    out = []
    lo, hi = np.quantile(lab[:, 0], [0.03, 0.97])
    for a, b in zip(*(np.linspace(lo, hi, count + 1)[i:i + count] for i in (0, 1))):
        here = (lab[:, 0] >= a - 1e-9) & (lab[:, 0] <= b + 1e-9)
        if here.sum() < max(3, 0.004 * len(lab)):
            continue                        # a step the picture does not have
        mid = np.median(lab[here], 0)
        c = px[here][np.linalg.norm(lab[here] - mid, axis=1).argmin()]
        c = "#" + "".join(f"{round(v * 255):02x}" for v in c)
        if c not in out:
            out.append(c)
    if len(out) < 2:                        # a flat picture: make steps around the one colour
        from .paint import ramp
        return ["#" + "".join(f"{round(v * 255):02x}" for v in c) for c in ramp({"colour": out[0] if out else colour})]
    return out


def measure(path, height=None, grid=None):
    """What can be read off a picture without understanding it. height: of the finished model, in design units.
    grid: where to save the picture with a ruler in those units."""
    img = load(path)
    mask, how = subject(img)
    ys, xs = _crop(mask)
    m = mask[ys, xs]
    h, w = m.shape
    rows = []
    for a, b in zip(*(np.linspace(0, h, 21)[i:i + 20].astype(int) for i in (0, 1))):
        x = np.flatnonzero(m[a:max(b, a + 1)].any(0))
        rows.append([round(float(x.min()) / w, 3), round(float(x.max() + 1) / w, 3)] if len(x) else None)
    out = {"pixels": [img.shape[1], img.shape[0]], "subject_found_by": how,
           "box": [int(xs.start), int(ys.start), int(xs.stop), int(ys.stop)],
           "width_to_height": round(w / h, 4), "filled": round(float(m.mean()), 3),
           "mirror_symmetry": round(iou(m, m[:, ::-1]), 3),
           "outline_from_top": rows,
           "colours": [{"colour": c, "share": s} for c, s in colours(img[..., :3][mask])]}
    if height:
        out["unit_per_pixel"] = round(height / h, 5)
        out["size"] = [round(w / h * height, 2), height]
    if grid:
        _ruler(img, (ys, xs), height or 32, grid)
    return out


def _ruler(img, box, height, path):
    """The subject with a grid: y from the ground, x from the middle, in design units (left of the picture is +X)."""
    ys, xs = box
    k = max(1, round(1100 / (ys.stop - ys.start)))
    u = (ys.stop - ys.start) * k / height
    pad = 46
    c = img[ys, xs]
    c = c[..., :3] * c[..., 3:] + (1 - c[..., 3:]) * 0.5
    im = Image.fromarray(np.round(c * 255).astype(np.uint8)).resize((c.shape[1] * k, c.shape[0] * k), 0)
    sheet = Image.new("RGB", (im.width + 2 * pad, im.height + 2 * pad), (24, 26, 30))
    sheet.paste(im, (pad, pad))
    d = ImageDraw.Draw(sheet, "RGBA")
    step = 1 if u >= 24 else 2 if u >= 12 else 4 if u >= 6 else 8
    for n in range(0, int(height) + 1, step):
        y = pad + im.height - n * u
        d.line([(pad, y), (pad + im.width, y)], (255, 255, 255, 120 if n % (4 * step) == 0 else 45))
        d.text((4, y - 6), str(n), (255, 220, 120))
    half = int(im.width / 2 / u)
    for n in range(-(half // step) * step, half + 1, step):
        x = pad + im.width / 2 - n * u
        d.line([(x, pad), (x, pad + im.height)], (255, 255, 255, 120 if n % (4 * step) == 0 else 45))
        d.text((x - 8, 14 if (n // step) % 2 else 28), str(n), (255, 220, 120))
    sheet.save(path)


def _fit(rgb, mask):
    """Cut to the subject and scaled to HEIGHT."""
    ys, xs = _crop(mask)
    a, m = rgb[ys, xs], mask[ys, xs]
    w = max(1, round(a.shape[1] * HEIGHT / a.shape[0]))
    im = Image.fromarray(np.round(a * 255).astype(np.uint8)).resize((w, HEIGHT), Image.Resampling.BILINEAR)
    k = Image.fromarray(m.astype(np.uint8) * 255).resize((w, HEIGHT), Image.Resampling.BILINEAR)
    return np.asarray(im) / 255.0, np.asarray(k) >= 128


def compare(path, soup, view):
    """(numbers, picture: reference | model | difference) with both at the same height and lined up sideways."""
    img = load(path)
    a, ma = _fit(img[..., :3] * img[..., 3:] + (1 - img[..., 3:]) * 0.5, subject(img)[0])
    frame = Frame.around(soup.tri.reshape(-1, 3))
    lit, mask, _ = render(soup, view, frame, 900)
    plain, _, _ = render(soup, view, frame, 900, lit=False)
    b, mb = _fit(plain, mask)
    shown, _ = _fit(lit, mask)
    w = round(max(a.shape[1], b.shape[1]) * 1.1) + 24

    def put(x, fill):
        s = (w - x.shape[1]) // 2
        return np.pad(x, ((0, 0), (s, w - x.shape[1] - s), *([(0, 0)] * (x.ndim - 2))), constant_values=fill)

    wide = ma.shape[1], mb.shape[1]
    a, b, shown, ma, mb = put(a, 0.5), put(b, 0.5), put(shown, 0.42), put(ma, False), put(mb, False)
    # loose bits at one side move the middle of the box: line both up where they agree best, within 4 %
    reach = max(1, round(0.04 * w))
    by = max(range(-reach, reach + 1), key=lambda k: (iou(ma, np.roll(mb, k, 1)), -abs(k)))
    b, shown, mb = (np.roll(x, by, 1) for x in (b, shown, mb))
    both, where = ma & mb, []
    for k in range(12):
        s = slice(k * HEIGHT // 12, (k + 1) * HEIGHT // 12)
        miss, more = (float((x[s] & ~y[s]).sum() / max(ma.sum() / 12, 1)) for x, y in ((ma, mb), (mb, ma)))
        if max(miss, more) > 0.12:
            where.append({"from_top": [round(k / 12, 2), round((k + 1) / 12, 2)], "missing": round(miss, 2), "extra": round(more, 2)})
    lab_a, lab_b = (ndimage.uniform_filter(srgb_to_lab(x), (9, 9, 0)) for x in (a, b))      # texels are not brush strokes
    off = np.linalg.norm(lab_a[both] - lab_b[both], axis=1) if both.any() else np.array([100.0])
    have = srgb_to_lab(np.array([[int(c[i:i + 2], 16) for i in (1, 3, 5)] for c, _ in colours(b[mb], 16)]) / 255)
    want = colours(a[ma])
    lab = srgb_to_lab(np.array([[int(c[i:i + 2], 16) for i in (1, 3, 5)] for c, _ in want]) / 255)
    far = np.linalg.norm(lab[:, None] - have[None], axis=2).min(1)
    out = {"view": view, "outline_iou": round(iou(ma, mb), 4), "width_ratio": round(wide[1] / wide[0], 3),
           "colour_delta_e": round(float(off.mean()), 2),
           "colours": [{"colour": c, "share": s, "nearest_delta_e": round(float(f), 1)} for (c, s), f in zip(want, far)],
           "differs": where}
    diff = np.full((*ma.shape, 3), 0.12)
    diff[both] = 0.72
    diff[ma & ~mb] = [0.95, 0.35, 0.2]
    diff[mb & ~ma] = [0.2, 0.55, 0.95]
    return out, np.concatenate([np.where(ma[..., None], a, 0.42), shown, diff], 1)
