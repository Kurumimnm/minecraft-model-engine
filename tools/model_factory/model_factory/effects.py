"""Effect files: fire, smoke, beams and so on in a few words, made into the layers the game already plays.

Three steps, each usable alone: `suggest` turns a description into an effect file, `make` turns the file into .vfx.json,
textures and timelines, `film` shows clips and effects together. Pictures only: no damage, no targets, no behaviour.
"""
from __future__ import annotations

import colorsys
import fnmatch
import hashlib
import json
import logging
import math
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
import yaml
from jsonschema import Draft202012Validator
from PIL import Image

from . import animation, asset, performance
from .body import Body
from .errors import ConfigError, InputError, OutputError
from .mathx import quat_to_mat
from .motions import FORWARD
from .render import Frame, Soup, raster, render
from .vfxview import Anchor, Effect, Path as Way, over

log = logging.getLogger("model_factory")
TOOL = "model_factory effect"
TICK = 0.05


# ---------------------------------------------------------------- colours and curves

def _rgb(h):
    return [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]


def _hex(c, a=1.0):
    v = [*c, a] if a < 1 else c
    return "#" + "".join(f"{round(min(max(x, 0), 1) * 255):02x}" for x in v)


def _mix(a, b, t):
    return _hex([x + (y - x) * t for x, y in zip(_rgb(a), _rgb(b))])


def _dark(c, k):
    h, s, v = colorsys.rgb_to_hsv(*_rgb(c))
    return _hex(colorsys.hsv_to_rgb(h, min(1, s * 1.1), v * k))


def _a(c, alpha):
    return c[:7] + f"{round(min(max(alpha, 0), 1) * 255):02x}"


def _hot(o):
    """Bright core, body, edge, and what is left when it cools."""
    if len(o.c) >= 3:
        return [*o.c, _dark(o.c[-1], 0.35)][:4]
    c = o.c[0]
    return [_mix(c, "#ffffff", 0.6), c, o.c[1] if len(o.c) > 1 else _dark(c, 0.72), _dark(c, 0.25)]


def _fade(c, peak=1.0, rise=0.15, fall=0.6):
    return [[0, _a(c, 0)], [rise, _a(c, peak)], [fall, _a(c, peak)], [1, _a(c, 0)]]


# ---------------------------------------------------------------- pictures in whole pixels; white, coloured by the layer

def _grid(n):
    y, x = np.mgrid[0:n, 0:n] + 0.5 - n / 2
    return x, y


def _white(alpha):
    return np.dstack([np.ones((*alpha.shape, 3)), alpha])


def _soft():
    x, y = _grid(16)
    r = np.hypot(x, y) / 8
    return _white(np.select([r < 0.25, r < 0.45, r < 0.65, r < 0.85, r < 1], [1, 0.6, 0.32, 0.14, 0.05], 0))


def _flame():
    rows = ["...11...", "...12...", "..1221..", ".122321.", ".1233321", "12334321", "12344321", ".123321."]
    return _white(np.array([[{".": 0, "1": 0.45, "2": 0.75, "3": 0.95, "4": 1}[c] for c in r] for r in rows]))


def _puff():
    rows = ["..1221..", ".123321.", "12333321", "23343332", "23333432", "12333321", ".1233211", "..11221."]
    a = np.array([[{".": 0, "1": 0.35, "2": 0.7, "3": 0.9, "4": 1}[c] for c in r] for r in rows])
    img = _white(a)
    img[..., :3] = np.linspace(1, 0.8, 8)[:, None, None]
    return img


def _spark():
    x, y = _grid(8)
    d = abs(x) + abs(y)
    return _white(np.where((abs(x) < 1) & (abs(y) < 4) | (abs(y) < 1) & (abs(x) < 4), np.where(d < 2.1, 1, 0.55), np.where(d < 2.1, 0.8, 0)))


def _glyph(seed=0, n=64):
    """A round sign: rings, a star of squares and marks. The seed chooses them."""
    rng = np.random.default_rng(seed)
    x, y = _grid(n)
    r, a = np.hypot(x, y), np.arctan2(y, x)
    marks, corners = int(rng.integers(6, 15)), int(rng.choice([3, 4, 5, 6]))
    on = (abs(r - 30) < 1) | (abs(r - 26) < 0.6) | (abs(r - rng.uniform(9, 13)) < 0.8)
    for k in range(2):
        t = a + k * math.pi / corners
        edge = r * np.cos((t + math.pi / corners) % (2 * math.pi / corners) - math.pi / corners)
        on |= (abs(edge - 22 * math.cos(math.pi / corners)) < 0.6) & (r < 23.5)
    on |= (abs(r - 28) < 1.3) & (np.cos(a * marks) > 0.8)
    return _white(np.where(on, 1, np.where(r < 30, 0.1, 0)))


PICTURES = {"soft": _soft, "flame": _flame, "puff": _puff, "spark": _spark, "glyph": _glyph}


# ---------------------------------------------------------------- ingredients

class Order:
    """What an ingredient is asked for. Sizes in blocks, times in seconds."""

    def __init__(self, c, size, amount, speed, seconds, direction, length, world):
        self.c, self.s, self.n, self.v, self.t, self.d, self.l, self.world = c, size, amount, speed, seconds, direction, length, world

    def count(self, n):
        return max(1, round(n * self.n))

    def rate(self, n):
        return round(n * self.n, 2)


def _emit(**k):
    return {"type": "emitter", **k}


def _sprite(name, **k):
    return _emit(particle="sprite", texture=name, **k)


def _pair(a, b):
    return [round(a, 4), round(b, 4)]


def fire(o):
    hot, body, edge, cold = _hot(o)
    s, v = o.s, o.v
    return [
        _sprite("soft", duration=o.t, rate=o.rate(5), life=_pair(0.5, 0.8), shape="sphere", extent=[s * 0.1] * 3, direction=o.d, speed=0.2 * s * v,
                size=[[0, s * 1.1], [0.5, s * 1.5], [1, s * 0.8]], color=_fade(edge, 0.3), blend="additive"),
        _sprite("flame", duration=o.t, rate=o.rate(22), life=_pair(0.45, 0.8), shape="box", extent=[s * 0.24, 0.02, s * 0.24], direction=o.d, spread=9,
                speed=_pair(1.0 * s * v, 1.9 * s * v), size=[[0, s * 0.3], [0.25, s * 0.5], [1, s * 0.06]],
                color=[[0, _a(hot, 0.95)], [0.25, _a(body, 0.95)], [0.65, _a(edge, 0.85)], [1, _a(cold, 0)]], blend="translucent"),
        _sprite("flame", duration=o.t, rate=o.rate(14), life=_pair(0.3, 0.5), shape="box", extent=[s * 0.12, 0.02, s * 0.12], direction=o.d, spread=6,
                speed=_pair(0.8 * s * v, 1.4 * s * v), size=[[0, s * 0.22], [0.3, s * 0.34], [1, 0]], color=[[0, _a(hot, 1)], [1, _a(body, 0.2)]], blend="additive"),
        _emit(duration=o.t, rate=o.rate(7), life=_pair(0.7, 1.3), shape="box", extent=[s * 0.2, 0.05, s * 0.2], direction=o.d, spread=22,
              speed=_pair(1.2 * s * v, 2.4 * s * v), drag=0.6, size=[[0, s * 0.07], [1, 0]], color=[[0, hot], [0.5, body], [1, _a(edge, 0)]], spin=200)]


def smoke(o, light=1.0, up=1.0):
    s, v = o.s, o.v
    low, high = o.c[0], o.c[1] if len(o.c) > 1 else _mix(o.c[0], "#ffffff", 0.3)
    return [_sprite("puff", duration=o.t, rate=o.rate(9), life=_pair(1.3 * up, 2.2 * up), shape="sphere", extent=[s * 0.12] * 3, direction=o.d, spread=12,
                    speed=_pair(0.7 * s * v, 1.1 * s * v), gravity=round(-0.25 * v, 3), drag=0.5, size=[[0, s * 0.25], [0.3, s * 0.6], [1, s * 1.15]],
                    color=[[0, _a(low, 0)], [0.12, _a(low, 0.75 * light)], [0.6, _a(high, 0.45 * light)], [1, _a(high, 0)]], spin=25, blend="translucent")]


def steam(o):
    return smoke(o, 0.65, 0.5)


def glow(o):
    hot, body = _hot(o)[:2]
    beat = {"keys": [[0, o.s * 0.9], [0.25, o.s * 1.15], [0.5, o.s * 0.95], [0.75, o.s * 1.15], [1, o.s * 0.9]], "ease": "smooth"}
    edge = 0.25 / max(o.t, 0.5)
    strong = min(0.5 * o.n, 1)
    return [
        _sprite("soft", space="anchor", duration=o.t, burst=1, life=o.t, speed=0, size=beat, color=_fade(body, strong, edge, 1 - edge)),
        _sprite("soft", space="anchor", duration=o.t, burst=1, life=o.t, speed=0, size=round(o.s * 0.45, 4), color=_fade(hot, strong * 1.4, edge, 1 - edge))]


def sparks(o):
    hot, body, edge, _ = _hot(o)
    s, v = o.s, o.v
    return [_sprite("spark", duration=0.12, burst=o.count(18), life=_pair(0.25, 0.6), direction=o.d, spread=75, speed=_pair(3 * s * v, 7 * s * v), gravity=12, drag=1,
                    size=[[0, s * 0.24], [1, s * 0.04]], color=[[0, hot], [0.5, body], [1, _a(edge, 0)]], spin=300),
            _emit(duration=0.12, burst=o.count(14), life=_pair(0.3, 0.8), direction=o.d, spread=65, speed=_pair(2 * s * v, 6 * s * v), gravity=14,
                  size=[[0, s * 0.08], [1, 0]], color=[[0, hot], [1, body]], spin=500)]


def embers(o):
    hot, body, edge, _ = _hot(o)
    return [_emit(duration=o.t, rate=o.rate(12), life=_pair(1.2, 2.4), shape="sphere", extent=[o.s * 0.4, o.s * 0.2, o.s * 0.4], direction=o.d, spread=35,
                  speed=_pair(0.4 * o.v, 1.1 * o.v), gravity=round(-0.3 * o.v, 3), size=[[0, 0], [0.1, 0.08 * max(o.s, 0.5)], [1, 0.02]],
                  color=[[0, hot], [0.4, body], [1, _a(edge, 0)]], spin=180)]


def motes(o):
    hot, body = _hot(o)[:2]
    return [_sprite("spark", duration=o.t, rate=o.rate(10), life=_pair(1, 2), shape="sphere", extent=[o.s] * 3, motion="outward", speed=_pair(0.05 * o.v, 0.25 * o.v),
                    size=[[0, 0], [0.3, 0.16 * max(o.s, 0.5)], [1, 0]], color=[[0, _a(hot, 0.9)], [1, _a(body, 0.6)]], spin=40)]


def aura(o):
    _, body, edge, _ = _hot(o)
    return [_sprite("flame", space="anchor", duration=o.t, rate=o.rate(34), life=_pair(0.6, 1.1), shape="ring", extent=[o.s, 0.1, o.s], direction=o.d, spread=4,
                    speed=_pair(0.9 * o.s * o.v, 1.9 * o.s * o.v), size=[[0, o.s * 0.15], [0.3, o.s * 0.42], [1, 0]],
                    color=[[0, _a(body, 0)], [0.2, _a(body, 0.7)], [1, _a(edge, 0)]])]


def dust(o):
    s = o.s
    return [_sprite("puff", duration=0.1, burst=o.count(9), life=_pair(0.45, 0.9), shape="ring", extent=[s * 0.25, 0.03, s * 0.25], offset=[0, 0.08 * s, 0], motion="outward",
                    speed=_pair(0.8 * s * o.v, 2 * s * o.v), gravity=-0.3, drag=3, size=[[0, s * 0.2], [0.4, s * 0.45], [1, s * 0.55]],
                    color=[[0, _a(o.c[0], 0.8)], [1, _a(o.c[-1], 0)]], spin=40, blend="translucent")]


def debris(o):
    s = o.s
    return [_emit(duration=0.1, burst=o.count(22), life=_pair(0.5, 1.1), shape="ring", extent=[s * 0.3, 0.02, s * 0.3], direction=o.d, spread=50,
                  speed=_pair(2.5 * s * o.v, 6 * s * o.v), gravity=16, size=[[0, s * 0.18], [0.75, s * 0.15], [1, 0]],
                  color=[[0, o.c[0]], [1, _dark(o.c[-1], 0.75)]], spin=420, blend="translucent")]


def burst(o):
    hot, body, edge, _ = _hot(o)
    s = o.s
    return [_sprite("soft", duration=0.3, burst=1, life=0.3, speed=0, size={"keys": [[0, s * 0.6], [0.3, s * 2.2], [1, s * 2.6]], "ease": "smooth"},
                    color=[[0, _a(hot, 1)], [1, _a(body, 0)]]),
            _emit(duration=0.1, burst=o.count(26), life=_pair(0.35, 0.8), motion="outward", shape="sphere", extent=[s * 0.1] * 3, speed=_pair(3 * s * o.v, 7 * s * o.v), drag=4,
                  size=[[0, s * 0.18], [1, 0]], color=[[0, hot], [0.4, body], [1, _a(edge, 0.3)]], spin=400)]


def gather(o):
    _, body, edge, _ = _hot(o)
    return [_emit(duration=max(o.t - 0.5, 0.1), rate=o.rate(50), life=_pair(0.4, 0.8), shape="sphere", extent=[o.s * 1.5] * 3, motion="inward", space="anchor",
                  size=[[0, 0], [0.3, o.s * 0.1], [1, o.s * 0.03]], color=[[0, edge], [1, body]], spin=240),
            _sprite("soft", space="anchor", duration=o.t, burst=1, life=o.t, speed=0, size={"keys": [[0, 0], [0.9, o.s], [1, o.s * 0.2]], "ease": "smooth"}, color=_a(body, 0.8))]


def beam(o):
    hot, body = _hot(o)[:2]
    def layer(w, c, peak):
        return {"type": "beam", "duration": o.t, "direction": o.d, "length": o.l, "reach": [[0, 0], [min(0.15 / o.t, 0.5), 1]], "color": _fade(c, peak, 0.06, 0.8),
                "width": [[0, w * 0.3], [0.1, w], [0.8, w * 0.9], [1, 0]]}
    return [layer(o.s * 0.3, hot, 1), layer(o.s * 0.7, body, 0.5), layer(o.s * 1.15, body, 0.2),
            _emit(duration=o.t, rate=o.rate(30), life=_pair(0.2, 0.5), direction=o.d, spread=35, speed=_pair(3 * o.v, 8 * o.v), drag=3, size=[[0, o.s * 0.2], [1, 0]], color=body, spin=500)]


def ring(o):
    hot, body = _hot(o)[:2]
    return [{"type": "ring", "duration": o.t, "radius": {"keys": [[0, o.s * 0.15], [1, o.s]], "ease": "smooth"}, "width": [[0, o.s * 0.22], [1, o.s * 0.05]],
             "color": [[0, _a(hot, 0.9)], [0.4, _a(body, 0.8)], [1, _a(body, 0)]], "segments": 32}]


def shockwave(o):
    hot, body = _hot(o)[:2]
    return [{"type": "shockwave", "duration": o.t, "radius": {"keys": [[0, o.s * 0.1], [0.6, o.s * 0.85], [1, o.s]], "ease": "smooth"}, "height": [[0, o.s * 0.3], [1, o.s * 0.06]],
             "lean": 0.5, "color": [[0, _a(body, 0.9)], [1, _a(body, 0)]], "segments": 32},
            {**ring(o)[0], "offset": [0, 0.05, 0], "color": [[0, _a(hot, 0.9)], [1, _a(body, 0)]]}]


def lightning(o):
    hot, body = _hot(o)[:2]
    both = {"type": "lightning", "duration": o.t, "direction": o.d, "length": o.l, "segments": 14, "branches": min(round(3 * o.n), 8), "jitter": 0.14, "rate": round(10 * o.v, 2), "variation": 0}
    return [{**both, "color": hot, "width": o.s * 0.05}, {**both, "color": _a(body, 0.45), "width": o.s * 0.15},
            _sprite("spark", duration=o.t, rate=o.rate(14), life=_pair(0.1, 0.3), motion="outward", speed=_pair(1 * o.v, 4 * o.v), size=[[0, o.s * 0.3], [1, 0]], color=body, spin=600)]


def trail(o):
    hot, body, edge, _ = _hot(o)
    half = [round(x * o.s / 2, 4) for x in _unit(o.d)]
    return [{"type": "trail", "duration": o.t, "from": [-x for x in half], "to": half, "life": round(0.4 / o.v, 3), "width": [[0, 1], [1, 0.15]],
             "color": [[0, _a(hot, 0.85)], [0.3, _a(body, 0.65)], [1, _a(edge, 0)]]}]


def afterimage(o):
    return [{"type": "afterimage", "duration": o.t, "interval": round(max(0.09 / o.n, 0.03), 3), "life": 0.45, "blend": "translucent",
             "color": [[0, _a(o.c[0], 0.3)], [1, _a(o.c[-1], 0)]]}]


def circle(o):
    hot, body = _hot(o)[:2]
    return [{"type": "decal", "duration": o.t, "texture": "glyph", "size": {"keys": [[0, 0], [min(0.35 / o.t, 0.5), o.s * 2], [1, o.s * 2]], "ease": "smooth"},
             "color": _fade(body, 1, min(0.3 / o.t, 0.3), 0.85), "spin": round(25 * o.v, 2), "depth": 2},
            _emit(duration=o.t * 0.8, rate=o.rate(20), life=_pair(0.7, 1.2), shape="ring", extent=[o.s * 0.95, 0, o.s * 0.95], speed=_pair(0.5 * o.v, 1.3 * o.v),
                  size=[[0, 0.1 * min(o.s, 1.5)], [1, 0]], color=hot, spin=90)]


def flash(o):
    return [{"type": "flash", "duration": o.t, "color": [[0, _a(o.c[0], min(0.3 * o.n, 0.6))], [1, _a(o.c[0], 0)]], "radius": round(12 * o.s, 2)}]


def shake(o):
    return [{"type": "camera_shake", "duration": o.t, "strength": [[0, round(min(1.4 * o.n, 6), 3)], [1, 0]], "radius": round(12 * o.s, 2)}]


UP, DOWN, AHEAD = [0, 1, 0], [0, -1, 0], [0, 0, -1]
WARM, GREY = ["#ffe9a8", "#ffa22e", "#e04a18"], ["#55504c"]
# name: (maker, colours, size in blocks, seconds, direction, level with the ground)
KNOWN = {
    "fire": (fire, WARM, 1.0, 2.0, UP, True), "smoke": (smoke, GREY, 0.8, 3.0, UP, True), "steam": (steam, ["#d8dde0"], 0.6, 1.5, UP, True),
    "glow": (glow, ["#ffc45c"], 1.5, 3.0, UP, False), "sparks": (sparks, ["#ffb648"], 0.8, 0.12, UP, True), "embers": (embers, ["#ff9a3c"], 1.0, 3.0, UP, True),
    "motes": (motes, ["#bfe8ff"], 1.0, 3.0, UP, True), "aura": (aura, ["#6fd0ff"], 1.0, 2.0, UP, True), "dust": (dust, ["#9a8468"], 0.8, 0.1, UP, True),
    "debris": (debris, ["#77695c"], 0.8, 0.1, UP, True), "burst": (burst, ["#ffb35c"], 1.0, 0.3, UP, True), "gather": (gather, ["#7df3ff"], 1.0, 1.5, UP, True),
    "beam": (beam, ["#5cc8ff"], 0.5, 1.2, AHEAD, False), "ring": (ring, ["#8fe3ff"], 2.0, 0.6, UP, True), "shockwave": (shockwave, ["#ffd9a0"], 3.0, 0.6, UP, True),
    "lightning": (lightning, ["#a98bff"], 1.0, 0.8, DOWN, False), "trail": (trail, ["#9fe8ff"], 0.6, 2.0, UP, False),
    "afterimage": (afterimage, ["#6fb8ff"], 1.0, 1.5, UP, False), "circle": (circle, ["#b06bff"], 1.5, 3.0, UP, True),
    "flash": (flash, ["#fff4dc"], 1.0, 0.25, UP, False), "shake": (shake, ["#ffffff"], 1.0, 0.5, UP, False)}
USELESS = {"flash": {"direction", "speed", "length"}, "shake": {"direction", "speed", "length", "color"}, "afterimage": {"direction", "speed", "length", "size"}}


def _unit(v):
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v]


def _tidy(v):
    if isinstance(v, float):
        return round(v, 4) + 0.0
    if isinstance(v, list):
        return [_tidy(x) for x in v]
    return {k: _tidy(x) for k, x in v.items()} if isinstance(v, dict) else v


def layers(effect, style=None):
    """The layers of one effect; textures are still the names of PICTURES."""
    out, base = [], {**(style or {}), **{k: effect[k] for k in ("color", "size", "amount", "speed") if k in effect}}
    for x in effect["layers"]:
        if "type" in x:
            out.append(dict(x))
            continue
        make, colours, size, seconds, way, world = KNOWN[x["use"]]
        c = x.get("color", base.get("color", colours))
        o = Order([c] if isinstance(c, str) else c, size * x.get("size", 1) * base.get("size", 1), x.get("amount", 1) * base.get("amount", 1),
                  x.get("speed", 1) * base.get("speed", 1), x.get("seconds", effect.get("seconds", seconds) if seconds > 0.9 else seconds),
                  x.get("direction", way), x.get("length", 12 if x["use"] == "beam" else 8), world)
        turned = "direction" in x
        for l in make(o):
            l["start"] = x.get("start", 0) + l.get("start", 0)
            l["offset"] = [a + b for a, b in zip(x.get("offset", [0, 0, 0]), l.get("offset", [0, 0, 0]))]
            if x.get("align", "world" if world and not turned else "anchor") == "world" and l["type"] not in ("camera_shake", "flash", "afterimage"):
                l["align"] = "world"
            if l["type"] in ("camera_shake", "flash", "afterimage") or not any(l["offset"]):
                del l["offset"]
            if not l["start"]:
                del l["start"]
            out.append(_tidy(l))
    return out


# ---------------------------------------------------------------- the file

def read(path) -> dict:
    try:
        d = yaml.safe_load(Path(path).read_text("utf-8"))
    except (OSError, UnicodeDecodeError) as e:
        raise ConfigError(f"cannot read effects: {e}") from e
    except yaml.YAMLError as e:
        raise ConfigError(f"effects are not valid YAML: {e}") from e
    return parse(d)


def parse(d):
    if not isinstance(d, dict):
        raise ConfigError("an effect file must be a mapping")
    if d.get("schemaVersion") != 1:
        raise ConfigError(f"unknown effects schemaVersion {d.get('schemaVersion')!r}; this tool reads version 1")
    errs = [f"effects {'/'.join(map(str, e.absolute_path)) or '(top)'}: {e.message[:300]}"
            for e in Draft202012Validator(asset.schema("effects")).iter_errors(d)]
    if errs:
        raise ConfigError("; ".join(errs[:12]))
    try:
        json.dumps(d, allow_nan=False)
    except (ValueError, TypeError) as e:
        raise ConfigError(f"effects: every value must be a usable number or text ({e})") from e
    for kind in ("effects", "timelines"):
        ids = [x["id"] for x in d.get(kind, [])]
        for i in ids:
            if ids.count(i) > 1:
                raise ConfigError(f"{kind[:-1]} '{i}' is defined twice")
    for e in d["effects"]:
        for l in e["layers"]:
            if "direction" in l and not any(l["direction"]):
                raise ConfigError(f"effect '{e['id']}': a direction must have a length")
            for k in USELESS.get(l.get("use"), set()) & set(l):
                raise ConfigError(f"effect '{e['id']}': '{k}' has no meaning for {l['use']}")
    known = {e["id"] for e in d["effects"]}
    for t in d.get("timelines", []):
        if "clip" not in t and "seconds" not in t:
            raise ConfigError(f"timeline '{t['id']}' needs a clip or seconds")
        for e in t["events"]:
            if e["effect"] not in known:
                raise ConfigError(f"timeline '{t['id']}': no effect '{e['effect']}' in this file")
            if "socket" in e and "where" in e:
                raise ConfigError(f"timeline '{t['id']}': say either socket or where, not both")
    return d


# ---------------------------------------------------------------- times and places

def _feet(d, clip, body, name, t):
    """Where the foot of an event called step_<bone> is, in the space of the model."""
    for l in body.of("leg"):
        if name in (f"step_{l.name}", *(f"step_{b}" for b in l.bones)):
            b = l.foot or l.bones[-1]
            m = asset.bone_matrices(d, animation.sample(d, {**clip, "loop": False}, t))[b] @ np.linalg.inv(body.rest[b])
            p = m[:3, :3] @ l.tip + m[:3, 3]
            return [round(float(p[0]), 3), round(float(body.lo[1]), 3), round(float(p[2]), 3)]
    return None


def timelines(d, root, spec, prefix):
    """({id: timeline}, {id: effect} that had to be made for a place, notes). root: the folder of the asset, or its clips."""
    out, extra, notes = {}, {}, []
    effects = {e["id"]: e for e in spec["effects"]}
    sockets = [s["id"] for s in d["sockets"]]
    body = None
    for t in spec.get("timelines", []):
        clip = None
        if "clip" in t:
            if t["clip"] not in d["animations"]:
                raise ConfigError(f"timeline '{t['id']}': the model has no clip '{t['clip']}' (it has: {', '.join(d['animations']) or 'none'})")
            clip = root[t["clip"]] if isinstance(root, dict) else asset.read_clip(d, root, t["clip"])
        one = clip["duration"] if clip else t["seconds"]
        long = t.get("seconds", one)
        rounds = max(math.ceil(long / one - 1e-6), 1) if clip and clip["loop"] else 1
        events = [{"tick": 0, "type": "animation", "clip": t["clip"]}] if clip else []
        last = max(round(long / TICK), 1)
        for e in t["events"]:
            at, hits = e.get("at", 0), []
            if isinstance(at, (int, float)):
                hits = [(at, None)]
            elif at in ("start", "end"):
                hits = [(0 if at == "start" else long, None)]
            else:
                named = [x for x in (clip or {}).get("events", []) if fnmatch.fnmatchcase(x["name"], at)]
                hits = [(x["time"] + k * one, x["name"]) for k in range(rounds) for x in named]
                if not named:
                    have = sorted({x["name"] for x in (clip or {}).get("events", [])})
                    raise ConfigError(f"timeline '{t['id']}': no event of the clip is called '{at}' (it has: {', '.join(have) or 'none'})")
            where = e.get("where", "self")
            named = [s for s in sockets if fnmatch.fnmatchcase(s, e["socket"])] if "socket" in e else [None]
            if not named:
                raise ConfigError(f"timeline '{t['id']}': no socket is called '{e['socket']}' (the model has: {', '.join(sockets) or 'none'})")
            for time, name in hits:
                time += e.get("delay", 0)
                tick = round(time / TICK)
                if not 0 <= tick <= last:
                    if isinstance(at, str) and at not in ("start", "end"):
                        continue            # a step of the next round
                    raise ConfigError(f"timeline '{t['id']}': {time:g} s lies outside of its {long:g} s")
                for s in named:
                    effect = e["effect"]
                    v = {"tick": tick, "type": "vfx"}
                    if s:
                        v["socket"] = s
                    elif where == "foot":
                        if clip is None or name is None:
                            raise ConfigError(f"timeline '{t['id']}': 'where: foot' needs an event of the clip, such as at: step_*")
                        body = body or Body(d)
                        p = _feet(d, clip, body, name, (time - e.get("delay", 0)) % one if clip["loop"] else min(time, one))
                        if p is None:
                            raise ConfigError(f"timeline '{t['id']}': '{name}' does not belong to a leg the tool knows")
                        effect = f"{effect}_{t['id']}_{name.removeprefix('step_')}"
                        if effect not in extra:
                            extra[effect] = {**effects[e["effect"]], "id": effect, "_shift": p, "_from": e["effect"]}
                        v.update(place="self", durationTicks=_ticks(effects[e["effect"]], spec))
                    elif where in ("self", "target"):
                        v.update(place=where, durationTicks=_ticks(effects[e["effect"]], spec))
                    v["effect"] = f"{prefix}/{effect}"
                    events.append(v)
        events.sort(key=lambda x: (x["tick"], x["type"] != "animation"))
        if len(events) > 256:
            raise ConfigError(f"timeline '{t['id']}' has {len(events)} events; 256 is the most")
        for x in events:
            if "tick" in x and clip and x["type"] == "vfx" and x["tick"] == last and last > 1:
                x["tick"] = last - 1        # the end of the timeline would cut it off
        out[t["id"]] = {"schemaVersion": 1, "durationTicks": last, "events": events}
        if clip and abs(round(long / TICK) * TICK - long) > 1e-6:
            notes.append(f"timeline '{t['id']}': the clip lasts {long:g} s, the timeline {last * TICK:g} s, because the server counts in twentieths of a second")
    return out, extra, notes


def _ticks(effect, spec):
    return max(1, min(math.ceil(Effect({"layers": layers(effect, spec.get("style"))}).length() / TICK), 12000))


# ---------------------------------------------------------------- making the files

def build(d, root, spec):
    """{path below the pack: bytes}, summary and notes. Nothing is written."""
    space, name = d["id"].split(":")
    prefix, files, notes = f"{space}:{name}/effects", {}, []
    plans, extra, more = timelines(d, root, spec, prefix)
    notes += more
    summary = {"effects": {}, "timelines": {}}
    only_feet = {x["_from"] for x in extra.values()} - {v["effect"].rsplit("/", 1)[1] for t in plans.values() for v in t["events"] if "effect" in v}
    for e in [*spec["effects"], *extra.values()]:
        ls = layers(e, spec.get("style"))
        for l in ls:
            if "_shift" in e and l["type"] not in ("camera_shake", "flash", "afterimage"):
                l["offset"] = _tidy([a + b for a, b in zip(l.get("offset", [0, 0, 0]), e["_shift"])])
            t = l.get("texture")
            if t in PICTURES:
                pic = f"{t}_{e.get('seed', 0)}" if t == "glyph" else t
                files.setdefault(f"assets/{space}/textures/vfx/{name}/{pic}.png", (t, e.get("seed", 0)))
                l["texture"] = f"{space}:textures/vfx/{name}/{pic}.png"
            elif t and ":" not in t:
                raise ConfigError(f"effect '{e['id']}': texture '{t}' is neither namespace:path.png nor one of {', '.join(PICTURES)}")
        if len(ls) > 64:
            raise ConfigError(f"effect '{e['id']}' has {len(ls)} layers; 64 is the most")
        x = {"schemaVersion": 1, "id": f"{prefix}/{e['id']}", **({"fade": e["fade"]} if "fade" in e else {}), "layers": ls}
        performance.check(x, "vfx", f"effect '{e['id']}'")
        files[f"assets/{space}/model_engine/{name}/effects/{e['id']}.vfx.json"] = x
        most = _most(ls)
        summary["effects"][e["id"]] = {"layers": len(ls), "seconds": round(Effect(x).length(), 2), "particles_at_once": most}
        if most > 600:
            notes.append(f"effect '{e['id']}': up to {most} particles at the same time; lower 'amount' if many of them are shown together")
    used = {v["effect"].rsplit("/", 1)[1] for t in plans.values() for v in t["events"] if "effect" in v}
    for e in spec["effects"]:
        if spec.get("timelines") and e["id"] not in used | only_feet:
            notes.append(f"effect '{e['id']}' is made, but no timeline plays it")
    for k, t in plans.items():
        x = {"schemaVersion": 1, "id": f"{space}:{name}/{k}", **{i: v for i, v in t.items() if i != "schemaVersion"}}
        performance.check(x, "timeline", f"timeline '{k}'")
        files[f"data/{space}/model_engine/{name}/{k}.timeline.json"] = x
        summary["timelines"][k] = {"ticks": t["durationTicks"], "events": len(t["events"]), "clip": next((v["clip"] for v in t["events"] if v["type"] == "animation"), None)}
    return files, summary, notes


def _most(ls):
    n = 0
    for l in ls:
        if l["type"] == "emitter":
            life = l.get("life", 1)
            n += l.get("burst", 0) + math.ceil(l.get("rate", 0) * min(life[1] if isinstance(life, list) else life, l["duration"]))
    return n


def _bytes(x):
    if isinstance(x, tuple):
        import io
        pic, b = PICTURES[x[0]](x[1]) if x[0] == "glyph" else PICTURES[x[0]](), io.BytesIO()
        Image.fromarray(np.round(np.clip(pic, 0, 1) * 255).astype(np.uint8)).save(b, "png")
        return b.getvalue()
    return (json.dumps(x, indent=1, ensure_ascii=False, allow_nan=False) + "\n").encode()


def _sha(b):
    return hashlib.sha256(b).hexdigest()


def make(root, spec, out, force=False):
    """Writes the files of an effect file into a folder that works as a resource pack and a data pack.

    A file that somebody changed since the last run stays as it is, and is named in the report; force keeps it aside instead."""
    root, out = Path(root), Path(out)
    d = asset.read(root)
    asset.validate(d, root)
    files, summary, notes = build(d, root, spec)
    record, last = out / "effects.json", {}
    if out.exists() and any(out.iterdir()):
        try:
            last = json.loads(record.read_text("utf-8"))
        except (OSError, ValueError):
            last = {}
        if last.get("tool") != TOOL:
            raise OutputError(f"{out} is not empty and was not made by effect make; choose another folder")
    old, sums, kept = last.get("files", {}), {}, []
    out.mkdir(parents=True, exist_ok=True)
    files["pack.mcmeta"] = {"pack": {"description": f"{d['id']} effects", "min_format": 82, "max_format": 9999}}
    for rel, x in files.items():
        p, b = out / rel, _bytes(x)
        sums[rel] = _sha(b)
        if p.is_file() and _sha(p.read_bytes()) not in (sums[rel], old.get(rel)):
            if not force:
                kept.append(rel)
                sums[rel] = old.get(rel, "")
                continue
            _aside(p)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b)
    for rel, sha in old.items():            # no longer in the effect file
        p = out / rel
        if rel not in files and p.is_file():
            if _sha(p.read_bytes()) == sha:
                p.unlink()
            else:
                kept.append(rel)
                sums[rel] = sha
    notes += [f"{rel} was changed by hand and stays as it is; move the change into the effect file, or pass --force" for rel in kept]
    for rel in kept:
        if rel.endswith((".vfx.json", ".timeline.json")):
            performance.validate(out / rel)
    r = {"tool": TOOL, "id": d["id"], **summary, "kept_by_hand": kept, "notes": notes, "files": sums}
    record.write_text(json.dumps(r, indent=1, ensure_ascii=False) + "\n", "utf-8", newline="\n")
    return r


def attach(root, spec, out, films=True):
    """Effects for the result of generate or make: its folder effects/, its pack, and pictures."""
    out = Path(out)
    r = make(root, spec, out / "effects")
    for n in r["notes"]:
        log.warning("%s", n)
    for x in ("assets", "data"):
        if (out / "effects" / x).is_dir():
            shutil.copytree(out / "effects" / x, out / "pack" / x, dirs_exist_ok=True, ignore=shutil.ignore_patterns("*.old*"))
    if films and r["timelines"]:
        show(root, out)
    return r


def show(root, out):
    log.info("effects to look at: %s", film(root, Path(out) / "effects", Path(out) / "preview" / "effects")[-1])


def _aside(p):
    n = 1
    while (to := p.with_name(f"{p.name}.old{n}")).exists():
        n += 1
    p.rename(to)
    log.info("kept the previous %s as %s", p.name, to.name)


# ---------------------------------------------------------------- from words to a file

WORDS = {                                   # longest first when they are looked for; nothing here guesses
    "embers": "火の粉 残り火 ember", "sparks": "火花 スパーク spark", "fire": "炎 火炎 火柱 火を 火が 燃え fire flame burning", "steam": "湯気 蒸気 steam vapor vapour",
    "smoke": "煙 けむり スモーク smoke", "beam": "光線 ビーム レーザー beam laser ray", "flash": "閃光 フラッシュ flash", "lightning": "稲妻 雷 電撃 放電 lightning thunder bolt electric",
    "shockwave": "衝撃波 shockwave shock", "ring": "光輪 輪 リング ring", "circle": "魔法陣 魔方陣 紋章 circle sigil rune", "trail": "軌跡 トレイル 尾を引 trail streak",
    "afterimage": "残像 分身 afterimage ghost", "gather": "集まる 集まり 集まって 収束 溜め 吸い込 gather charge converge", "burst": "爆発 炸裂 弾け 破裂 burst explosion explode",
    "dust": "土煙 土ぼこり 土埃 砂ぼこり 砂埃 砂煙 ほこり 埃 dust", "debris": "瓦礫 がれき 破片 石が飛 debris rubble shard", "aura": "オーラ 気をまと aura",
    "motes": "光の粒 粒子 きらめ キラキラ mote particle sparkle", "shake": "画面が揺れ 画面を揺ら 画面の揺れ カメラが揺れ カメラを揺ら 地響き 揺れ shake rumble quake",
    "glow": "発光 灯り 明かり 光る 光り 光が 光を 輝 glow shine light"}
COLOURS = {"#ff4a3a": "赤 紅 red crimson", "#4a8cff": "青 蒼 blue", "#7fdcff": "水色 シアン cyan", "#58d86a": "緑 翠 green", "#a45cff": "紫 purple violet", "#ffdc4a": "黄 yellow",
           "#ffc24a": "金色 黄金 gold golden", "#ff9a3c": "橙 オレンジ orange", "#f4f6ff": "白 white", "#2a2730": "黒 black", "#8b8783": "灰色 グレー gray grey", "#ff8fc4": "桃 ピンク pink",
           "#9a7350": "茶 brown"}
SCALE = {("size", 1.7): "巨大 大き 大型 太い huge big large", ("size", 0.55): "小さ 細い 細か small tiny thin", ("amount", 1.8): "激し たくさん 大量 強く 強い 濃い strong heavy lots intense",
         ("amount", 0.5): "少し わずか 控えめ 弱く 弱い うっすら 薄い かすか weak faint slight subtle", ("speed", 1.6): "素早 速く 勢いよく fast quick", ("speed", 0.6): "ゆっくり 静かに slow gentle"}
WAYS = {(0, 0, -1): "前方 正面 前へ 前に forward ahead", (0, 0, 1): "後方 後ろ backward behind", (0, 1, 0): "上へ 上に 上方 upward", (0, -1, 0): "下へ 下に 真下 downward"}
CLIPS = {"idle": "待機 立って 止まって idle standing", "walk": "歩 walk", "run": "走 run", "jump": "ジャンプ 跳 jump", "land": "着地 land", "fly": "飛行 飛んで 羽ばた fly", "float": "浮遊 浮いて float hover",
         "turn_left": "左を向 左に曲が 左旋回 turn_left turns_left", "turn_right": "右を向 右に曲が 右旋回 turn_right turns_right"}
STEPS = "足元 足もと 足音 足を 踏 一歩 footstep steps step foot feet".split()
ENDS = "最後 終わり 終わる at_the_end finally".split()
PLAIN = set("""とき 時 する 出る 出す 出て 舞 立 飛 散 起 続 周 中 間 常 全体 本体 色 様 感 付 見 同時 秒 秒後 ブロック 半径 画面 カメラ モデル エフェクト when while with from and the then its it are
is into after every each around that this model effect effects seconds second blocks block make makes comes come out over under appears appear rises rise always them they hits hit ground
leaves leave behind long wide radius during""".split())


class _Words:
    """Takes known words out of a clause, longest first, and remembers where they were."""

    def __init__(self, text):
        self.text, self.left = text, text

    def find(self, table):
        """[(place, key)] for {key: words}."""
        out = []
        pairs = sorted(((w, k) for k, ws in table.items() for w in (ws.replace("_", "\1").split() if isinstance(ws, str) else ws)), key=lambda x: -len(x[0]))
        for w, k in pairs:
            w = w.replace("\1", " ")
            pattern = rf"(?<![a-z]){re.escape(w)}(?:s|es|ing|[np]ing|ed|[np]ed|y)?(?![a-z])" if w.isascii() else re.escape(w)
            while m := re.search(pattern, self.left):
                out.append((m.start(), k))
                self.left = self.left[:m.start()] + "\0" * (m.end() - m.start()) + self.left[m.end():]
        return sorted(out, key=lambda x: x[0])

    def number(self, pattern):
        m = re.search(pattern, self.left)
        if not m:
            return None
        self.left = self.left[:m.start()] + "\0" * (m.end() - m.start()) + self.left[m.end():]
        return m.start(), float(m.group(1))


def draft(text, d, clips):
    """(effect file, what was not understood). d: the model; clips: {name: clip}. The same words give the same file."""
    sockets = [s["id"] for s in d["sockets"]]
    groups = {re.sub(r"_(l|r|left|right|\d+)$", "", s) for s in sockets} - set(sockets)
    plain = {**{s: [s] for s in sockets}, **{f"{g}_*": [g] for g in groups}}
    places = {k: v for k, v in plain.items() if v[0] not in WORDS}
    same = {k: re.compile(rf"(?<![a-z]){re.escape(v[0])}(?=\s*(?:から|に|で|の|より))|(?<=from ){re.escape(v[0])}(?![a-z_])|(?<=from the ){re.escape(v[0])}(?![a-z_])")
            for k, v in plain.items() if v[0] in WORDS}         # a socket called smoke: only where it is a place
    spec, lost, when = {"schemaVersion": 1, "effects": [], "timelines": []}, [], None
    lines = {}
    for sentence in re.split(r"[。\n;；]|\.(?:\s|$)", text.replace("　", " ").lower()):
        if not sentence.strip():
            continue
        when, got, at, early = None, [], None, {}
        for clause in re.split(r"[、，]|,\s|\band\b|\bthen\b", sentence):
            w = _Words(clause)
            hexes = [(m.start(), m.group()) for m in re.finditer(r"#[0-9a-f]{6}\b", clause)]
            for _, h in hexes:
                w.left = w.left.replace(h, "\0" * 7)
            delay = w.number(r"(\d+(?:\.\d+)?)\s*(?:秒後|seconds? later|s later)")
            seconds = w.number(r"(\d+(?:\.\d+)?)\s*(?:秒間?|seconds?|s\b)")
            blocks = w.number(r"(?:半径|長さ|高さ)?(\d+(?:\.\d+)?)\s*(?:ブロック|blocks?)")
            spot = w.find(places)
            for k, x in same.items():
                if m := x.search(w.left):
                    spot.append((m.start(), k))
                    w.left = w.left[:m.start()] + "\0" * (m.end() - m.start()) + w.left[m.end():]
            exact = w.find({c: [c] for c in clips if c not in CLIPS or c == "idle"})
            uses = w.find(WORDS)
            named = exact or [(p, c) for p, c in w.find({k: v for k, v in CLIPS.items() if k in clips})]
            colours = sorted(hexes + w.find(COLOURS))
            looks, ways = w.find(SCALE), w.find(WAYS)
            step, end = bool(w.find({"step": STEPS})), bool(w.find({"end": ENDS}))
            if named:
                when = named[0][1]
            own = (spot[-1][1] if spot else None, step, end, delay[1] if delay else 0)
            if any(own):                    # holds until another place or moment is named, and for what stood before it
                at = own
                early = early or {"at": own}
            if not uses and not (named or any(own)):
                if clause.strip():
                    lost.append(clause.strip())
                continue
            before = -1
            for k, (p, use) in enumerate(uses):
                last = k == len(uses) - 1
                mine = [x for x in [*(("color", *c) for c in colours), *(("look", *c) for c in looks), *(("way", *c) for c in ways)] if before < x[1] < p or last and x[1] > p]
                l = {"use": use}
                c = [x[2] for x in mine if x[0] == "color"]
                if c and "color" not in USELESS.get(use, ()):
                    l["color"] = c[0] if len(c) == 1 else c[:4]
                for x in mine:
                    if x[0] == "look" and x[2][0] not in USELESS.get(use, ()):
                        l[x[2][0]] = round(l.get(x[2][0], 1) * x[2][1], 3)
                    if x[0] == "way" and "direction" not in USELESS.get(use, ()):
                        l["direction"] = list(x[2])
                if seconds:
                    l["seconds"] = max(seconds[1], 0.05)
                if blocks:
                    if use in ("beam", "lightning"):
                        l["length"] = max(blocks[1], 0.1)
                    elif "size" not in USELESS.get(use, ()):
                        l["size"] = round(min(max(blocks[1] / KNOWN[use][2], 0.05), 20), 3)
                got.append((l, at))
                before = p
            rest = [x for x in re.findall(r"[一-龠々]{2,}|[ァ-ヴー]{2,}|[a-z]{4,}", w.left) if x not in PLAIN]
            lost += [x for x in rest if x not in lost]
        if not got:
            continue
        by = {}
        for l, x in got:
            by.setdefault(x or early.get("at") or (None, False, False, 0), []).append(l)
        clip = when if when in clips else None
        for (spot, feet, last, delay), ls in by.items():
            long = clips[clip]["duration"] if clip else 3.0
            e = {"id": _name(spec, ls), "layers": ls}
            if any(KNOWN[l["use"]][3] > 0.9 and "seconds" not in l for l in ls):
                e["seconds"] = round(min(max(long, 0.5), 600), 3)
            spec["effects"].append(e)
            v = {"effect": e["id"]}
            marks = [x["name"] for x in clips[clip].get("events", [])] if clip else []
            if last:
                v["at"] = "end"
            elif feet and any(m.startswith("step_") for m in marks) and not spot:
                v.update(at="step_*", where="foot")
            elif clip == "land" and "land" in marks:
                v["at"] = "land"
            if delay:
                v["delay" if "at" in v else "at"] = delay
            if spot:
                v["socket"] = spot
            elif "where" not in v and any(KNOWN[l["use"]][3] > 0.9 for l in ls):
                v["where"] = "follow"
            t = lines.setdefault(clip or "show", {"id": clip or "show", **({"clip": clip} if clip else {"seconds": 3.0}), "events": []})
            need = (v["at"] if isinstance(v.get("at"), (int, float)) else 0) + 0.05
            if need > t.get("seconds", long):
                t["seconds"] = round(need, 3)
            t["events"].append(v)
    spec["timelines"] = list(lines.values())
    return spec, lost


def _name(spec, ls):
    n = base = "_".join(dict.fromkeys(l["use"] for l in ls[:2]))
    k, have = 2, {e["id"] for e in spec["effects"]}
    while n in have:
        n, k = f"{base}_{k}", k + 1
    return n


def suggest(root, text=None):
    """(text of an effect file to edit, what was understood, what was not)."""
    root = Path(root)
    d = asset.read(root)
    asset.validate(d, root)
    clips = {n: asset.read_clip(d, root, n) for n in d["animations"]}
    spec, lost = draft(text, d, clips) if text else (None, [])
    if text and not spec["effects"]:
        raise InputError("no effect was recognised in the text. Known words: " + ", ".join(w.split()[0] for w in WORDS.values()))
    if not spec:
        s = d["sockets"][0]["id"] if d["sockets"] else None
        spec = {"schemaVersion": 1, "effects": [{"id": "light", "layers": [{"use": "glow"}, {"use": "motes", "amount": 0.5}]}],
                "timelines": [{"id": "show", "seconds": 3, "events": [{"effect": "light", **({"socket": s} if s else {"where": "follow"})}]}]}
    parse(json.loads(json.dumps(spec)))
    events = "\n".join(f"#   {n}: {c['duration']:g} s, events: {', '.join(sorted({x['name'] for x in c['events']})) or 'none'}" for n, c in clips.items()) or "#   none"
    head = ["# Effects of the model. See docs/EFFECTS.md. Ingredients (use):", f"#   {', '.join(KNOWN)}", f"# Sockets: {', '.join(s['id'] for s in d['sockets']) or 'none'}", "# Clips:", events]
    if text:
        head += ["# Written from:", *(f"#   {x}" for x in text.strip().splitlines())]
    if lost:
        head += [f"# Not understood, so NOT in here: {' / '.join(lost)}"]
    flow = lambda x: json.dumps(x, ensure_ascii=False)
    body = ["schemaVersion: 1", "effects:"]
    for e in spec["effects"]:
        body += [f"  - id: {e['id']}", *(f"    {k}: {flow(v)}" for k, v in e.items() if k not in ("id", "layers")), "    layers:", *(f"      - {flow(l)}" for l in e["layers"])]
    body.append("timelines:")
    for t in spec["timelines"]:
        body += [f"  - id: {t['id']}", *(f"    {k}: {flow(v)}" for k, v in t.items() if k not in ("id", "events")), "    events:", *(f"      - {flow(v)}" for v in t["events"])]
    return "\n".join([*head, "", *body]) + "\n", spec, lost


# ---------------------------------------------------------------- looking at it

def _textures(folder):
    """Loads 'ns:path' pictures on demand from a pack."""
    class Found(dict):
        def get(self, key, default=None):
            if key not in self:
                space, rel = key.split(":", 1)
                p = asset.safe_path(Path(folder) / "assets" / space, rel)
                self[key] = np.asarray(Image.open(p).convert("RGBA")) / 255.0 if p.is_file() else None
            return self[key]
    return Found()


class Scene:
    """A model that plays a timeline, with its effects. The model really walks, so that trails and smoke stay behind."""

    def __init__(self, d, root, pack, timeline, info=None, ground=None):
        self.d, self.root, self.textures, self.info = d, root, _textures(pack), info or {}
        self.long = timeline["durationTicks"] * TICK
        clips = [(e["tick"] * TICK, asset.read_clip(d, root, e["clip"])) for e in timeline["events"] if e["type"] == "animation"]
        self.clips, self.step = clips, 1 / 60
        rest = asset.soup(d, root).tri
        self.ground = float(rest[..., 1].min()) if ground is None else ground
        self.size = float(np.linalg.norm(np.ptp(rest.reshape(-1, 3), axis=0)))
        self.sockets = {s["id"]: s for s in d["sockets"]}
        self.target = np.array([0, self.ground + 1, -6.0])
        self.effects, self.cache = [], {}
        for i, e in enumerate(x for x in timeline["events"] if x["type"] == "vfx"):
            space, rel = e["effect"].split(":")
            x = json.loads((Path(pack) / "assets" / space / "model_engine" / f"{rel}.vfx.json").read_text("utf-8"))
            self.effects.append((Effect(x, 1000 + 77 * i, e["tick"] * TICK, self.ground), e))
        self.ends = max([self.long] + [e.start + e.length() for e, _ in self.effects])
        self.past = {}

    def owner(self, t):
        t = min(t, self.long)
        if "degrees_per_second" in self.info:
            a = math.radians(self.info["degrees_per_second"]) * t
            return np.zeros(3), np.array([[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]])
        return FORWARD * (self.info.get("speed") or 0) * t, np.eye(3)

    def pose(self, t):
        now = [c for c in self.clips if c[0] <= t + 1e-9]
        if not now:
            return None
        begin, clip = now[-1]
        t = min(t, self.long) - begin
        return animation.sample(self.d, {**clip, "loop": False}, t % clip["duration"] if clip["loop"] else min(t, clip["duration"]))

    def soup(self, t):
        key = round(t, 5)
        if key not in self.cache:
            if len(self.cache) > 40:
                self.cache.pop(next(iter(self.cache)))
            s = asset.soup(self.d, self.root, self.pose(t))
            p, r = self.owner(t)
            self.cache[key] = Soup(s.tri @ r.T + p, s.shade, s.label)
        return self.cache[key]

    def anchor(self, socket, t):
        key = (socket, round(t, 5))
        if key not in self.past:
            p, r = self.owner(t)
            at, turn = np.array([0, self.ground, 0.0]), np.eye(3)
            if socket:
                s = self.sockets[socket]
                m = asset.bone_matrices(self.d, self.pose(t))[s["bone"]]
                at, turn = m[:3, :3] @ s["translation"] + m[:3, 3], m[:3, :3] @ quat_to_mat(np.array(s["rotation"]))
            self.past[key] = Anchor(r @ at + p, r @ turn)
        return self.past[key]

    def figure(self, cam):
        def at(t):
            tri = self.soup(t).tri
            out = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]) @ cam[2] < 0
            q = tri[out][:, [0, 1, 2, 2]]
            return q, np.zeros((len(q), 4, 2)), None
        return at

    def drawn(self, t, cam):
        out = []
        for e, told in self.effects:
            if not e.start <= t < e.start + e.length() + 0.1:
                continue
            if told.get("place") in ("self", "target"):
                way = Way([e.start], [Anchor(self.target) if told["place"] == "target" else self.anchor(None, e.start)])
            else:
                since = max(0.0, t - min(e.length(), 3))
                first = e.start + math.floor(max(since - e.start, 0) / self.step) * self.step
                times = [first + k * self.step for k in range(int((t - first) / self.step) + 1)]
                times += [t] if t - times[-1] > 1e-6 else []
                way = Way(times, [self.anchor(told.get("socket"), x) for x in times])
            out += e.draw(t, way, np.stack([cam[0], cam[1], -cam[2]], 1), self.target, self.figure(cam))
        return out

    def frame(self):
        """Model and effects, but never so far away that the model is lost."""
        pts = [self.soup(0).tri.reshape(-1, 3)]
        for t in np.linspace(0, self.ends, 9)[1:]:
            shift = self.owner(t)[0]
            pts.append(self.soup(min(t, self.long)).tri.reshape(-1, 3) - shift)
            for add, _, q, _, c in self.drawn(t, np.eye(3)):
                seen = q[c[..., 3].max(1) > 0.05].reshape(-1, 3) - shift
                mid = pts[0].mean(0)
                pts.append(mid + np.clip(seen - mid, -0.8 * self.size, 0.8 * self.size))
        return Frame.around(np.concatenate([p for p in pts if len(p)]))

    def shot(self, t, view, frame, size):
        from .render import _camera
        frame = Frame(frame.center + self.owner(t)[0], frame.radius)
        s = self.soup(t)
        floor, dark = self.floor(frame)
        n = len(s.tri)

        def shade(face, bary):
            rgba, shine = np.zeros((len(face), 4)), np.zeros((len(face), 3))
            own = face < n
            if own.any():
                rgba[own], shine[own] = s.shade(face[own], bary[own])
            k = dark[face[~own] - n][:, None]
            rgba[~own] = np.where(k, [0.27, 0.34, 0.26, 1], [0.31, 0.38, 0.29, 1])
            return rgba, shine

        full = Soup(np.concatenate([s.tri, floor]), shade)
        rgb, _, _ = render(full, view, frame, size)
        rgb = rgb * 0.8                     # dusk: light and smoke can both be seen
        fid, bar = raster(full.tri, view, frame, size)
        cam, depth = _camera(view), np.full((size, size), np.inf)
        z = (full.tri - frame.center) @ cam[2]
        if view == "perspective":
            z = z + frame.radius / np.tan(np.radians(16)) * 1.08
        hit = fid >= 0
        depth[hit] = np.einsum("ij,ij->i", bar[hit], z[fid[hit]])
        rgb = over(rgb, depth, self.drawn(t, cam), view, frame, self.textures)
        flash_ = max((e.flash(t) for e, _ in self.effects), key=lambda c: c[3], default=np.zeros(4))
        rgb = rgb * (1 - flash_[3]) + flash_[:3] * flash_[3]
        yaw, pitch, _ = sum((e.shake(t) for e, _ in self.effects), np.zeros(3))
        move = [int(round(x / 32 * size)) for x in (pitch, yaw)]
        return np.roll(rgb, move, (0, 1)) if any(move) else rgb

    def floor(self, frame):
        cell, r = frame.radius * 0.3, frame.radius * 2.4
        i, j = (np.arange(math.floor((c - r) / cell), math.ceil((c + r) / cell)) for c in (frame.center[0], frame.center[2]))
        x, z = (v.reshape(-1) for v in np.meshgrid(i, j))
        y = np.full(len(x), self.ground - 1e-3)
        q = np.stack([np.stack([(x + a) * cell, y, (z + b) * cell], 1) for a, b in ((0, 0), (1, 0), (1, 1), (0, 1))], 1)
        return np.concatenate([q[:, [0, 1, 2]], q[:, [0, 2, 3]]]), np.tile((x + z) % 2, 2)


def film(root, pack, folder, names=None, size=320, fps=20, views=("perspective", "walk")):
    """One GIF per timeline, a strip of moments for all, and an MP4 when ffmpeg is there. Returns the files."""
    from .animate import _label
    root, pack, folder = Path(root), Path(pack), Path(folder)
    d = asset.read(root)
    asset.validate(d, root)
    space, name = d["id"].split(":")
    data = pack / "data" / space / "model_engine" / name
    have = {p.name.removesuffix(".timeline.json"): p for p in sorted(data.glob("*.timeline.json"))}
    for n in names or []:
        if n not in have:
            raise InputError(f"no timeline '{n}' (there are: {', '.join(have) or 'none'})")
    if not have:
        raise InputError(f"{pack} has no timelines for {d['id']}")
    man = json.loads((root / "manifest.json").read_text("utf-8")) if (root / "manifest.json").is_file() else {}
    folder.mkdir(parents=True, exist_ok=True)
    made, strips, reel = [], [], []
    for n in names or have:
        performance.validate(have[n])
        t = json.loads(have[n].read_text("utf-8"))
        clip = next((e["clip"] for e in t["events"] if e["type"] == "animation"), None)
        s = Scene(d, root, pack, t, (man.get("animations", {}).get(clip) or {}).get("made"))
        long = min(s.ends, s.long + 2)
        frame, count = s.frame(), max(int(round(long * fps)), 2)
        shots = []
        for k in range(count):
            pic = np.concatenate([s.shot(k / fps, v, frame, size) for v in views], 1)
            shots.append(_label(pic, f"{n}  {k / fps:.2f}s"))
        pal = Image.fromarray(np.concatenate([np.asarray(f) for f in shots[::max(len(shots) // 6, 1)]])).quantize(255)
        g = [f.quantize(palette=pal, dither=Image.Dither.NONE) for f in shots]
        p = folder / f"{n}.gif"
        g[0].save(p, save_all=True, append_images=g[1:], duration=round(1000 / fps), loop=0)
        made.append(p)
        strips.append(np.concatenate([np.asarray(shots[int((count - 1) * k / 5)])[:, :size] for k in range(6)], 1))
        reel += shots
    Image.fromarray(np.concatenate(strips)).save(folder / "effects.png")
    made.append(folder / "effects.png")
    if tool := shutil.which("ffmpeg"):
        p, (w, h) = folder / "effects.mp4", reel[0].size
        r = subprocess.run([tool, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-", "-pix_fmt", "yuv420p",
                            "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", str(p)], input=b"".join(np.asarray(f).tobytes() for f in reel), capture_output=True)
        if r.returncode == 0:
            made.append(p)
        else:
            log.warning("no MP4: %s", r.stderr.decode(errors="replace")[-300:])
    return made
