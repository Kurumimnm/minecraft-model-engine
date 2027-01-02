"""Makes a design better by itself, as far as that can be measured, and says what is left for a person or Claude.

    1  flicker     sides that lie in the same plane are moved a hair apart
    2  shapes      an ellipsoid or a tube is built from cuboids directly when that follows it better than a fitted pile
    3  picture     place and size of parts the picture shows are nudged until outline and colours fit best
    4  colours     shades are taken from the picture where a material is clearly off
    5  compare     both designs are generated in full; the new one is kept only if it is better and nowhere worse

What it never does: touch the given design, move anything along a direction no picture shows, change a part by more than
a few percent, add or remove parts, or go on without end. A missing ornament cannot be nudged into place, so what
stays different is listed with the place in the picture and the nearest part.
"""
from __future__ import annotations

import copy
import json
import logging
import time
from pathlib import Path

import numpy as np
import yaml
from PIL import Image
from scipy import ndimage

from . import asset, generate, geometry, measure, paint, primitives, reference
from . import design as ds
from .errors import OutputError
from .mathx import srgb_to_lab
from .render import Frame, _camera, raster_screen

log = logging.getLogger("model_factory")
TOOL = "model_factory improve"
TALL = 240                      # pixels of the picture the parts are fitted to
COLOUR = 0.3                    # how much colours count next to the outline
GAIN = 0.0004                   # smaller steps forward are noise
OFF = 9.0                       # delta E at which a material counts as off
_CUBE = np.array([[x, y, z] for x in (-.5, .5) for y in (-.5, .5) for z in (-.5, .5)])
_SIDES = np.array([(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4),
                   (1, 5, 7), (1, 7, 3)])


class Work:
    """A design as it is written and as it is understood, changed together."""

    def __init__(self, raw, d):
        self.raw, self.d = raw, d
        self.at = {p["id"]: k for k, p in enumerate(d["parts"])}

    def copy(self):
        return Work(copy.deepcopy(self.raw), copy.copy(self.d) | {"parts": copy.deepcopy(self.d["parts"]),
                                                                  "materials": {k: dict(v) for k, v in self.d["materials"].items()}})

    def put(self, part, keys, value):
        for d in (self.raw, self.d):
            x = d["parts"][self.at[part]]
            for k in keys[:-1]:
                x = x.setdefault(k, {}) if isinstance(x, dict) else x[k]
            if isinstance(x, list) or isinstance(keys[-1], str):
                x[keys[-1]] = value

    def part(self, i):
        return self.d["parts"][self.at[i]]


# ---------------------------------------------------------------- flicker

def flicker(pieces):
    """[(i, j, direction)] of cuboids with overlapping sides in one plane that are seen: direction in model space."""
    if len(pieces) < 2:
        return []
    c, s, r = (np.array([getattr(p, k) for p in pieces]) for k in ("center", "size", "rot"))
    reach = np.linalg.norm(s, axis=1) / 2
    boxes, out = [p.box for p in pieces], []
    g = np.stack(np.meshgrid(*[np.linspace(-0.49, 0.49, 15)] * 2, indexing="ij"), -1).reshape(-1, 2)
    for i in range(len(pieces) - 1):
        near = np.flatnonzero(np.linalg.norm(c[i + 1:] - c[i], axis=1) < reach[i] + reach[i + 1:]) + i + 1
        if not len(near):
            continue
        cos = np.einsum("ka,nkb->nab", r[i], r[near])           # axes of i against axes of the others
        for n, a, b in zip(*np.nonzero(np.abs(cos) > 1 - 1e-7)):
            j = near[n]
            for way in (1, -1):
                out_ = r[i][:, a] * way
                gap = (c[j] - c[i]) @ out_ + (s[j][b] - s[i][a]) / 2
                if abs(gap) > 2e-4:
                    continue
                o = [k for k in range(3) if k != a]
                p = np.zeros((len(g), 3))
                p[:, a], p[:, o] = way * s[i][a] / 2, g * s[i][o]
                p = c[i] + p @ r[i].T
                q = np.abs((p - c[j]) @ r[j])
                both = (np.delete(q, b, 1) < np.delete(s[j], b) / 2 - 1e-5).all(1)
                if both.any():
                    k = [x for x in near if x != j] + [x for x in range(i) if np.linalg.norm(c[x] - c[i]) < reach[x] + reach[i]]
                    if not geometry.inside_any(p[both] + out_ * 2e-3, [boxes[x] for x in k], 0).all():
                        out.append((i, int(j), out_))
    return out


def unflicker(w, unit):
    """Moves parts a hair so that no two sides share a plane. Returns (changes, pairs of parts that stay)."""
    done, tried = [], set()
    while True:
        pieces = primitives.expand(w.d)[0]
        bad = flicker(pieces)
        todo = []
        for i, j, way in bad:
            a, b = pieces[i], pieces[j]
            if a.part != b.part:
                todo += [(float(np.prod(x.size)), x, way * s) for x, s in ((a, 1), (b, 1), (a, -1), (b, -1))]
        todo = [(v, x, y) for v, x, y in todo if x.part in w.at and (x.part, *np.round(y, 3)) not in tried]
        if not todo or len(done) >= 64:
            left = sorted({tuple(sorted((pieces[i].part, pieces[j].part))) for i, j, _ in bad})
            return done, left
        _, x, way = min(todo, key=lambda t: t[0])               # the smaller one gives way
        tried.add((x.part, *np.round(way, 3)))
        p, t = w.part(x.part), w.copy()
        turn = _frames(w.d)[p["parent"]][:3, :3] if "parent" in p else np.eye(3)
        at = np.array(p.get("at", [0, 0, 0]), float) + turn.T @ way * 0.04 / 16 / unit
        t.put(x.part, ["at"], [round(float(v), 3) for v in at])
        if len(flicker(primitives.expand(t.d)[0])) < len(bad):
            done.append({"part": x.part, "what": "at", "from": p.get("at", [0, 0, 0]), "to": t.part(x.part)["at"],
                         "why": "shared a plane with another part and would have flickered"})
            w.raw, w.d = t.raw, t.d


def _frames(d):
    return {i: m["frame"] for i, m in primitives.expand(d)[4].items()}


# ---------------------------------------------------------------- pictures

def _lab(m):
    c = m["texture"]["texels"][..., :3].reshape(-1, 3) if "texture" in m else paint.ramp(m)
    return srgb_to_lab(c).mean(0)


class Target:
    """One straight picture and the model in front of it, both at the same height, as reference.compare puts them."""

    def __init__(self, image, folder, d):
        self.id, self.view = image["id"], image["view"]
        img = reference.load(folder / image["file"])
        rgb, mask = reference._fit(img[..., :3] * img[..., 3:] + (1 - img[..., 3:]) * 0.5, reference.subject(img)[0])
        k = reference.HEIGHT // TALL
        self.cam = _camera(self.view)
        pad = max(16, mask.shape[1] // k // 6)
        self.pad = pad
        self.mask = np.pad(mask[::k, ::k], pad)
        self.rgb = np.pad(rgb[::k, ::k], ((pad, pad), (pad, pad), (0, 0)), constant_values=0.5)
        lab = srgb_to_lab(self.rgb)
        full = self.mask.astype(float)                          # the background does not bleed into the blur
        soft = ndimage.uniform_filter(full, 7)
        self.lab = ndimage.uniform_filter(lab * full[..., None], (7, 7, 0)) / np.maximum(soft, 1e-6)[..., None]
        self.shift, self.reach = 0, max(1, round(0.05 * self.mask.shape[1]))
        self.labels(d)
        self.reach = 1                      # from now on it only follows small changes

    @staticmethod
    def _tris(d):
        pieces, soft, *_ = primitives.expand(d)
        tri, who = [], []
        if pieces:
            c, s, r = (np.array([getattr(p, k) for p in pieces]) for k in ("center", "size", "rot"))
            corners = c[:, None] + np.einsum("nij,nkj->nki", r, _CUBE[None] * s[:, None])
            tri.append(corners[:, _SIDES].reshape(-1, 3, 3))
            who += [(p.part, p.material) for p in pieces for _ in range(12)]
        for x in soft:
            t = primitives.surface(x.data) @ x.matrix[:3, :3].T + x.matrix[:3, 3]
            tri.append(t)
            who += [(x.part, x.material)] * len(t)
        return np.concatenate(tri), who

    def labels(self, d):
        """(index into the list or -1 for every pixel, list of (part, material))."""
        tri, who = self._tris(d)
        q = tri @ self.cam.T
        h, w = self.mask.shape
        lo, hi = q.min((0, 1)), q.max((0, 1))
        scale = (h - 2 * self.pad) / (hi[1] - lo[1])
        x = (q[..., 0] - (lo[0] + hi[0]) / 2) * scale + w / 2 - 0.5
        y = h - self.pad - 0.5 - (q[..., 1] - lo[1]) * scale
        names = list(dict.fromkeys(who))
        number = {n: k for k, n in enumerate(names)}
        fid, _ = raster_screen(x, y, q[..., 2], None, w, h)
        lab = np.where(fid >= 0, np.array([number[n] for n in who])[fid], -1)
        by = max(range(self.shift - self.reach, self.shift + self.reach + 1),
                 key=lambda n: (measure.iou(self.mask, np.roll(lab >= 0, n, 1)), -abs(n - self.shift)))
        if self.reach > 1:
            self.shift = by
        return np.roll(lab, by, 1), names

    def score(self, d, looks):
        """(number, visible pixels of every part)"""
        lab, names = self.labels(d)
        mine = lab >= 0
        both = mine & self.mask
        if not both.any():
            return -1.0, {}
        flat = np.array([looks[m] for _, m in names])
        off = np.minimum(np.linalg.norm(self.lab[both] - flat[lab[both]], axis=1), 40) / 40
        seen = {}
        for (part, _), n in zip(names, np.bincount(lab[mine], minlength=len(names))):
            seen[part] = seen.get(part, 0) + int(n)
        return measure.iou(mine, self.mask) - COLOUR * float(off.mean()), seen


def _targets(d, folder):
    return [Target(i, folder, d) for i in d["source"].get("images", [])
            if i["view"] in reference.STRAIGHT and "file" in i and (folder / i["file"]).is_file()]


_MEASURE = {0: ("x", "width"), 1: ("y", "height"), 2: ("z", "depth")}


def _far(value, px):
    """How far a size may move: a pixel or an eighth, but thin things stay what they are."""
    return min(max(0.12 * value, px), 0.25 * value)


def knobs(w, part, views, unit):
    """What may be turned on a part: [(keys that change together, step, furthest)], in design units. Only directions a picture
    shows, and only what the design itself says it took from there."""
    p = w.part(part)
    e = p.get("evidence", {})
    sure = set(e.get("confirmed", []))
    seen = [v for v in views if v.id in e.get("from", [])]
    if not seen or not sure:
        return []
    px = 1 / 16 / unit
    frames = _frames(w.d)
    up = frames[p["parent"]][:3, :3] if "parent" in p else np.eye(3)
    own = frames[part][:3, :3]

    def flat(direction):                    # lies in the plane of a picture
        return any(abs(direction @ v.cam[2]) < 0.1 for v in seen)

    def world(direction):
        return int(np.abs(direction).argmax())

    out, s = [], p["shape"]

    def size(key, axes):
        """axes: index in the list -> axis of the part"""
        val = s[key]
        n = list(axes)
        if 0 in axes.values() and 2 in axes.values():
            a, b = (next(i for i, x in axes.items() if x == ax) for ax in (0, 2))
            if abs(val[a] - val[b]) < 1e-6:                     # square stays square
                if sure & {"width", "depth"}:
                    out.append(([["shape", key, a], ["shape", key, b]], 0.4 * px, _far(val[a], px)))
                n = [i for i in n if i not in (a, b)]
        for i in n:
            d = own[:, axes[i]]
            if flat(d) and _MEASURE[world(d)][1] in sure:
                out.append(([["shape", key, i]], 0.4 * px, _far(val[i], px)))

    kind = s["type"]
    if kind in ("box", "plate", "ellipsoid", "frame"):
        size("size", {0: 0, 1: 1, 2: 2})
    elif kind in ("taper", "column"):
        size("size", {0: 0, 1: 2})
        if kind == "taper":
            size("end", {0: 0, 1: 2})
        if flat(own[:, 1]) and _MEASURE[world(own[:, 1])][1] in sure:
            out.append(([["shape", "length"]], 0.5 * px, _far(s["length"], px)))
        if "bend" in s and "shape" in sure:
            out += [([["shape", "bend", k]], 3.0, 9.0) for k in (0, 1) if s["bend"][k] and flat(own[:, 0 if k else 2])]
    elif kind == "ring" and "width" in sure:
        out.append(([["shape", "radius"]], 0.3 * px, _far(s["radius"], px)))
    if "rotation" in p and "shape" in sure and "parent" not in p and p["rotation"][2] and any(v.view in ("front", "back") for v in seen):
        out.append(([["rotation", 2]], 2.0, 6.0))
    if "repeat" not in p:
        for k in range(3):                  # 0 is no accident: in the middle, or joined to the end of its parent
            if p.get("at", (0, 0, 0))[k] and flat(up[:, k]) and _MEASURE[world(up[:, k])][0] in sure:
                out.append(([["at", k]], 0.5 * px, 1.5 * px))
    return out


def _get(p, keys):
    for k in keys:
        p = p[k] if not isinstance(p, dict) or k in p else [0.0, 0.0, 0.0]
    return float(p)


def follow(w, views, start, until, step=1.0):
    """One pass over all parts. start: the values the limits are measured from, kept over the passes."""
    unit = 1 / 16 if w.d["unit"] == "pixel" else 1.0
    looks = {m: _lab(x) for m, x in w.d["materials"].items()}

    def score(x):
        each = [v.score(x.d, looks) for v in views]
        return sum(s for s, _ in each) / len(each), [seen for _, seen in each]

    (best, seen), done = score(w), []
    first_seen = start.setdefault("seen", seen)
    area = {p: sum(s.get(p, 0) for s in seen) for p in set().union(*seen)}

    def hides(now):
        """A better number is worth nothing when an ornament disappears for it."""
        return any(b.get(p, 0) < 0.85 * n - 2 for a, b in zip(first_seen, now) for p, n in a.items() if n >= 6)

    for part in sorted((p for p in w.at), key=lambda p: -area.get(p, 0)):
        if part not in area:
            continue
        for keys, size, far in knobs(w, part, views, unit):
            name = (part, *map(str, keys[0]))
            first = start.setdefault(name, _get(w.part(part), keys[0]))
            for way in (1, -1):
                moved = False
                while time.monotonic() < until:
                    t, now = w.copy(), _get(w.part(part), keys[0])
                    new = round(now + way * size * step, 3)
                    if abs(new - first) > far + 1e-9 or (keys[0][0] == "shape" and "bend" not in keys[0] and new <= 0.05):
                        break
                    for k in keys:
                        t.put(part, k, new)
                    s, now_seen = score(t)
                    if s < best + GAIN or hides(now_seen):
                        break
                    best, moved = s, True
                    w.raw, w.d = t.raw, t.d
                if moved:
                    done.append(name)
                    break
    return best, done


def recolour(w, views):
    """Takes the shades of a material from the picture where it is clearly off but still the same kind of colour."""
    out = []
    for name, m in w.d["materials"].items():
        if "texture" in m:
            continue
        px = []
        for v in views:
            lab, names = v.labels(w.d)
            sure = {p["id"] for p in w.d["parts"] if "colour" in p.get("evidence", {}).get("confirmed", []) and v.id in p["evidence"].get("from", [])}
            hit = [k for k, (p, x) in enumerate(names) if x == name and (p in sure or primitives.other_side(p) in sure)]
            px.append(v.rgb[ndimage.binary_erosion(np.isin(lab, hit) & v.mask, iterations=2)])
        px = np.concatenate(px) if px else np.zeros((0, 3))
        if len(px) < 60:
            continue
        seen = np.median(srgb_to_lab(px), 0)
        was = float(np.linalg.norm(seen - _lab(m)))
        if was < OFF:
            continue
        want = px[np.linalg.norm(srgb_to_lab(px) - seen, axis=1).argmin()]
        hexed = "#" + "".join(f"{round(c * 255):02x}" for c in want)
        new = reference.steps(px, hexed, len(m.get("shades", range(6)))) if was < 45 else None
        if new is None or np.linalg.norm(seen - _lab({"colour": hexed, "shades": new})) > was - 2:
            out.append({"material": name, "open": f"the picture shows about {hexed} here (delta E {was:.0f}); too far off to change by itself"})
            continue
        out.append({"material": name, "what": "shades", "from": [str(x) for x in m.get("shades", [m["colour"]])], "to": new,
                    "why": f"delta E to the picture was {was:.0f}"})
        for d in (w.raw, w.d):
            d["materials"][name] = {**d["materials"][name], "colour": hexed, "shades": list(new)}
    return out


def remains(w, views):
    """What the picture shows and the model does not, and the other way round, with the nearest part."""
    out = []
    for v in views:
        lab, names = v.labels(w.d)
        mine = lab >= 0
        ys, xs = np.nonzero(v.mask)
        x0, y0, tall, wide = xs.min(), ys.min(), np.ptp(ys) + 1, np.ptp(xs) + 1
        where = ndimage.distance_transform_edt(~mine, return_distances=False, return_indices=True)
        for what, m in (("missing", v.mask & ~mine), ("extra", mine & ~v.mask)):
            n_, n = ndimage.label(ndimage.binary_opening(m, iterations=2))
            for k in range(1, n + 1):
                a = np.nonzero(n_ == k)
                if len(a[0]) < 0.0015 * v.mask.sum():
                    continue
                near = lab[tuple(where[:, a[0], a[1]])] if what == "missing" else lab[a]
                part = names[int(np.bincount(near).argmax())][0]
                out.append({"image": v.id, "what": what, "near": part, "share": round(len(a[0]) / int(v.mask.sum()), 4),
                            "region": [round(float(q), 3) for q in ((a[1].min() - x0) / wide, (a[0].min() - y0) / tall,
                                                                    (a[1].max() + 1 - x0) / wide, (a[0].max() + 1 - y0) / tall)]})
        seen = {names[k][0] for k in np.unique(lab[mine])}
        for p in w.d["parts"]:
            e = p.get("evidence", {})
            if v.id in e.get("from", []) and e.get("confirmed") and p["id"] not in seen and primitives.other_side(p["id"]) not in seen:
                out.append({"image": v.id, "what": "hidden", "near": p["id"]})
    return sorted(out, key=lambda x: -x.get("share", 0))


# ---------------------------------------------------------------- shapes

def rebuild(w, root):
    """For every ellipsoid and tube: fitted cuboids against cuboids built directly, measured against the true shape."""
    a = asset.read(root)
    fitted = {}
    for c, b in zip(a["cuboids"], asset.boxes(a)):
        fitted.setdefault(c["part"], []).append(b)
    _, soft, *_ = primitives.expand(w.d)
    out = []
    for p in list(w.d["parts"]):
        mine = [s for s in soft if s.part == p["id"]]
        if p["shape"]["type"] not in ("ellipsoid", "tube") or "direct" in p or p.get("keep_mesh") or not mine or p["id"] not in fitted:
            continue
        tri = np.concatenate([primitives.surface(s.data) @ s.matrix[:3, :3].T + s.matrix[:3, 3] for s in mine])
        frame = Frame.around(tri.reshape(-1, 3))
        texel = 1 / p.get("density", w.d["texture"]["density"])
        surf = geometry.Surface(tri, texel / 3, 40_000)

        def judge(boxes, tri=tri, frame=frame, texel=texel, surf=surf):
            m = measure.part_metrics(tri, surf, boxes, generate.convert.box_tris(boxes), frame, 256, texel)
            chips = float(np.mean([b.size.min() < 0.45 * texel for b in boxes]))
            dull = 0.4 * chips + 2 * m["lost_surface"]          # the number of cuboids is no argument, chips are
            return {"cuboids": len(boxes), "worst_view_iou": m["min_iou"], "mean_view_iou": m["mean_iou"], "chips": round(chips, 2),
                    "score": round(m["min_iou"] + m["mean_iou"] - dull, 4)}

        was, found = judge(fitted[p["id"]]), []
        long = np.linalg.norm(np.diff(np.array(p["shape"]["path"], float), axis=0), axis=1).sum() if p["shape"]["type"] == "tube" \
            else p["shape"]["size"][1]
        room = long * (1 if w.d["unit"] == "pixel" else 16)     # pixels; a step below 1 would be a chip
        for steps in (4, 6, 8, 10, 12, 16, 20):
            if steps > max(4, room):
                break
            for cross in (False, True):
                t = w.copy()
                t.put(p["id"], ["direct"], {"steps": steps, "cross": cross})
                found.append((judge([x.box for x in primitives.expand(t.d)[0] if x.part == p["id"]]), t))
        new, t = max(found, key=lambda f: f[0]["score"])
        rec = {"part": p["id"], "fitted": was, "direct": {**new, **t.part(p["id"])["direct"]}, "kept": "fitted"}
        # a clean row of cuboids may follow the outline a little less closely than a heap of chips does
        slack = 0.03 + 0.2 * max(was["chips"] - new["chips"], 0)
        if new["score"] > was["score"] + 0.01 and new["worst_view_iou"] > was["worst_view_iou"] - slack:
            rec["kept"], w.raw, w.d = "direct", t.raw, t.d
        out.append(rec)
    return out


# ---------------------------------------------------------------- the whole way

def _numbers(r):
    """What two runs are compared by. Picture and conversion stay apart."""
    pics = [x for x in r["picture_to_prototype"] if "outline_iou" in x]
    c = r["prototype_to_cuboids"]
    # a part that is built from cuboids directly is its own prototype here; how well it follows the true shape is in `shapes`
    return {"outline_iou": round(float(np.mean([x["outline_iou"] for x in pics])), 4) if pics else None,
            "colour_delta_e": round(float(np.mean([x["colour_delta_e"] for x in pics])), 2) if pics else None,
            "worst_view_iou": c["worst_view_iou"], "parts_to_review": len(c["reasons"]), "cuboids": c["counts"]["cuboids"],
            "flicker": sum("flicker" in x for x in c["warnings"])}


def _verdict(a, b, changes):
    """(is b better, why not)"""
    worse = []
    if a["outline_iou"] is not None:
        if b["outline_iou"] < a["outline_iou"] - 0.002:
            worse.append("the outline follows the picture less well")
        # a better fit shows more rims, where drawn shading and texels differ; weighed as in the search, and never by much
        if b["colour_delta_e"] > a["colour_delta_e"] + min(0.3 + (b["outline_iou"] - a["outline_iou"]) * 40 / COLOUR, 1.2):
            worse.append("the colours are further from the picture")
    if b["worst_view_iou"] < min(a["worst_view_iou"] - 0.01, 0.97):
        worse.append("the cuboids follow the prototype less well")
    if b["parts_to_review"] > a["parts_to_review"]:
        worse.append("more parts miss their thresholds")
    return bool(changes) and not worse, worse


def improve(path, out, rounds=4, minutes=10.0, quality="standard", jobs=0):
    """Returns the report. Writes <out>/before, <out>/after, report.json and, when it is better, the new design next to the old one."""
    path, out = Path(path), Path(out)
    began, until = time.monotonic(), time.monotonic() + minutes * 60
    d = ds.load(path)
    text = path.read_text("utf-8")
    w = Work(json.loads(text) if path.suffix.lower() == ".json" else yaml.safe_load(text), d)
    w.raw = copy.deepcopy(w.raw)            # no YAML anchors shared between parts
    if out.exists() and any(out.iterdir()):
        try:
            ours = json.loads((out / "report.json").read_text("utf-8")).get("tool") == TOOL
        except (OSError, ValueError):
            ours = False
        if not ours:
            raise OutputError(f"{out} is not empty and was not made by improve; choose another folder")
    out.mkdir(parents=True, exist_ok=True)
    report = {"tool": TOOL, "status": "unfinished", "id": d["id"], "design": path.name}
    asset.dump(out / "report.json", report)
    log.info("generating the design as it is")
    before = generate.generate(path, out / "before", quality, jobs, "replace")
    unit, changes, history = 1 / 16 if d["unit"] == "pixel" else 1.0, [], []

    shapes = rebuild(w, out / "before/asset") if any(p["shape"]["type"] in ("ellipsoid", "tube") for p in d["parts"]) else []
    changes += [{"part": s["part"], "what": "direct", "to": {k: s["direct"][k] for k in ("steps", "cross")},
                 "why": f"score {s['fitted']['score']} -> {s['direct']['score']}, {s['fitted']['cuboids']} -> {s['direct']['cuboids']} cuboids"}
                for s in shapes if s["kept"] == "direct"]
    views, start, stop = _targets(d, path.parent), {}, "there is no straight picture to compare with"
    origin = w.copy()
    if views:
        last, step, stop = None, 1.0, f"the limit of {rounds} rounds"
        for n in range(1, rounds + 1):
            score, moved = follow(w, views, start, until, step)
            history.append({"round": n, "step": step, "score": round(score, 4), "changed": len(moved)})
            log.info("round %d: score %.4f, %d values changed", n, score, len(moved))
            if time.monotonic() >= until:
                stop = f"the limit of {minutes:g} minutes"
                break
            if step <= 0.25 and (not moved or score - last < 0.001):
                stop = "no more progress"
                break
            if not moved or (last is not None and score - last < 0.002):
                step /= 2
            last = score
        for name, first in start.items():
            if name == "seen":
                continue
            part = name[0]
            keys = [int(k) if k.isdigit() else k for k in name[1:]]
            now = _get(w.part(part), keys)
            if abs(now - first) > 1e-9:
                changes.append({"part": part, "what": ".".join(name[1:]), "from": first, "to": now, "why": "follows the picture better"})
    colours = recolour(w, views)
    changes += [c for c in colours if "to" in c]
    moved, flat = unflicker(w, unit)
    changes += moved

    new = path.with_name(f"{path.stem}.improved{path.suffix}")
    left = remains(w, views)
    todo = [x for x in colours if "open" in x] + left + [{"what": "flicker", "parts": list(x)} for x in flat]
    a = _numbers(before)
    report.update(stopped_by=stop, rounds=history, shapes=shapes, before=a)
    better, worse, b = False, [], None
    if changes:
        if new.exists():
            log.info("kept the earlier %s as %s", new.name, generate._aside(new).name)
        ds.save(new, w.raw)
        log.info("generating the improved design")
        after = generate.generate(new, out / "after", quality, jobs, "replace")
        b = _numbers(after)
        better, worse = _verdict(a, b, changes)
        _pictures(out, views)
        if not better:
            new.rename(out / f"rejected{path.suffix}")
            todo = remains(origin, views) + [x for x in todo if x.get("what") not in ("missing", "extra", "hidden")]
    report.update({"status": "improved" if better else "unchanged", "after": b, "best": new.name if better else path.name,
                   "changes": changes if better else [], "rejected": [] if better or not changes else {"why": worse, "changes": changes},
                   "left_to_do": todo, "needs_a_person": bool(todo) or bool((b if better else a)["parts_to_review"]),
                   "seconds": round(time.monotonic() - began, 1),
                   "note": "worst_view_iou compares cuboids with the prototype Blender made; a part switched to 'direct' is its own prototype there, "
                           "so see 'shapes' for how well it follows the true shape. Values were only nudged. Missing or wrong features have to be drawn into the design by whoever reads the picture."})
    asset.dump(out / "report.json", report)
    return report


def _pictures(out, views):
    """before_after.png: the picture, before, after."""
    rows = []
    for v in views:
        two = [np.asarray(Image.open(out / k / "preview" / f"reference_{v.id}.png").convert("RGB")) for k in ("before", "after")]
        rows.append(np.vstack([np.pad(x, ((0, 6), (0, max(y.shape[1] for y in two) - x.shape[1]), (0, 0))) for x in two]))
    if not rows:
        rows = [np.vstack([np.asarray(Image.open(out / k / "preview/sheet.png").convert("RGB")) for k in ("before", "after")])]
    for n, r in enumerate(rows):
        Image.fromarray(r).save(out / ("before_after.png" if n == 0 else f"before_after_{views[n].id}.png"))
