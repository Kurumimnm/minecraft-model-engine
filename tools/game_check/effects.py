"""Writes the abstract effects and timelines of the test mod."""
import json
import math
import sys
from pathlib import Path

import numpy as np


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "model_factory"))
from model_factory.asset import save_png  # noqa: E402

RES = Path(__file__).resolve().parents[2] / "src/testmod/resources"
CYAN, DEEP, WARM, VIOLET = "#7df3ff", "#2a7bff", "#ffb35c", "#b06bff"


def circle(size=64):
    """A round pattern in whole pixels: two rings, a star of squares and marks in between."""
    img = np.zeros((size, size, 4))
    y, x = np.mgrid[0:size, 0:size] + 0.5 - size / 2
    r, a = np.hypot(x, y), np.arctan2(y, x)
    on = (abs(r - 30) < 1) | (abs(r - 26.5) < 0.6) | (abs(r - 13) < 0.8)
    for k in range(3):
        t = k * math.pi / 6
        u, v = x * math.cos(t) + y * math.sin(t), y * math.cos(t) - x * math.sin(t)
        on |= abs(np.maximum(abs(u), abs(v)) - 18.2) < 0.55
    on |= (abs(r - 22) < 1.6) & (np.cos(a * 12) > 0.86)
    img[on] = 1
    img[(r < 30) & ~on] = (1, 1, 1, 0.12)
    return img


def spark(size=8):
    img = np.zeros((size, size, 4))
    y, x = np.mgrid[0:size, 0:size] + 0.5 - size / 2
    img[abs(x) + abs(y) <= size / 2] = (1, 1, 1, 0.5)
    img[abs(x) + abs(y) <= size / 4] = 1
    return img


def fades(c, peak="ff"):
    return [[0, c + "00"], [0.15, c + peak], [0.7, c + peak], [1, c + "00"]]


EFFECTS = {
    "gather": [
        {"type": "emitter", "duration": 2, "rate": 60, "life": [0.5, 0.9], "shape": "sphere", "extent": [2.2, 2.2, 2.2],
         "motion": "inward", "space": "anchor", "size": [[0, 0], [0.3, 0.14], [1, 0.04]], "color": [[0, DEEP], [1, CYAN]],
         "spin": 240},
        {"type": "ring", "duration": 2.4, "radius": {"keys": [[0, 2.2], [1, 0.3]], "ease": "smooth"}, "width": 0.08,
         "color": fades(CYAN), "segments": 16, "spin": 180, "align": "world"}],
    "beam": [
        {"type": "beam", "duration": 1.8, "length": 14, "reach": [[0, 0], [0.12, 1]], "color": fades("#ffffff"),
         "width": [[0, 0.05], [0.12, 0.22], [0.8, 0.2], [1, 0]]},
        {"type": "beam", "duration": 1.8, "length": 14, "reach": [[0, 0], [0.12, 1]], "color": fades(DEEP, "b0"),
         "width": [[0, 0.1], [0.12, 0.55], [0.8, 0.5], [1, 0]]},
        {"type": "emitter", "duration": 1.6, "rate": 50, "life": [0.3, 0.6], "direction": [0, 0, -1], "spread": 25,
         "speed": [3, 8], "drag": 3, "size": [[0, 0.12], [1, 0]], "color": CYAN, "spin": 500},
        {"type": "camera_shake", "duration": 1.8, "strength": [[0, 0], [0.15, 0.7], [1, 0]], "radius": 40}],
    "lance": [
        {"type": "beam", "duration": 2, "aim": "target", "length": 40, "color": fades(VIOLET), "width": 0.1},
        {"type": "lightning", "duration": 2, "aim": "target", "length": 40, "color": VIOLET, "width": 0.06, "branches": 4,
         "segments": 16}],
    "lightning": [
        {"type": "lightning", "duration": 3, "direction": [0, 0, -1], "length": 9, "color": "#d9c6ff", "width": 0.09,
         "segments": 14, "branches": 4, "jitter": 0.14, "rate": 10},
        {"type": "lightning", "duration": 3, "direction": [0, 0, -1], "length": 9, "color": VIOLET + "70", "width": 0.26,
         "segments": 14, "branches": 4, "jitter": 0.14, "rate": 10, "variation": 0}],
    "circle": [
        {"type": "decal", "duration": 4, "texture": "example:textures/vfx/circle.png", "size": 6, "color": fades(VIOLET),
         "spin": 30, "depth": 1.5},
        {"type": "ring", "start": 0.5, "duration": 3.5, "offset": [0, 0.7, 0], "radius": 2.4, "width": 0.12,
         "color": fades("#ffffff", "a0"), "segments": 24, "spin": -40, "align": "world"},
        {"type": "emitter", "duration": 3, "rate": 30, "life": [0.8, 1.4], "shape": "ring", "extent": [2.9, 0, 2.9],
         "speed": [0.6, 1.4], "size": [[0, 0.12], [1, 0]], "color": VIOLET, "spin": 90}],
    "impact": [
        {"type": "shockwave", "duration": 0.7, "radius": {"keys": [[0, 0.3], [1, 5]], "ease": "smooth"},
         "height": [[0, 1.2], [1, 0.3]], "lean": 0.5, "color": [[0, WARM], [1, WARM + "00"]], "segments": 32},
        {"type": "ring", "duration": 0.5, "offset": [0, 0.05, 0], "radius": [[0, 0.3], [1, 4]], "width": [[0, 0.5], [1, 0.1]],
         "color": [[0, "#ffffff"], [1, WARM + "00"]], "segments": 32},
        {"type": "emitter", "duration": 0.1, "burst": 50, "life": [0.5, 1], "direction": [0, 1, 0], "spread": 70,
         "speed": [3, 8], "gravity": 14, "size": [[0, 0.2], [0.7, 0.16], [1, 0]], "color": "#6b5d52", "spin": 400,
         "blend": "translucent"},
        {"type": "emitter", "duration": 0.1, "burst": 24, "life": [0.3, 0.6], "motion": "outward", "speed": [4, 9], "drag": 4,
         "particle": "sprite", "texture": "example:textures/vfx/spark.png", "size": [[0, 0.5], [1, 0]], "color": WARM},
        {"type": "flash", "duration": 0.25, "color": [[0, "#fff0d050"], [1, "#fff0d000"]], "radius": 24},
        {"type": "camera_shake", "duration": 0.6, "strength": [[0, 2], [1, 0]], "radius": 24}],
    "trail": [
        {"type": "trail", "duration": 4, "from": [0, -0.35, 0], "to": [0, 0.35, 0], "life": 0.6,
         "width": [[0, 1], [1, 0.2]], "color": [[0, "#ffffffd0"], [0.3, CYAN + "a0"], [1, DEEP + "00"]]}],
    "slash": [
        {"type": "trail", "duration": 4, "from": [0, -0.6, -1.6], "to": [0, -0.4, -3], "life": 0.35,
         "width": [[0, 1], [1, 0.15]], "color": [[0, "#ffffffe0"], [0.25, CYAN + "b0"], [1, DEEP + "00"]]},
        {"type": "emitter", "duration": 4, "rate": 40, "life": [0.2, 0.5], "offset": [0, -0.4, -2.9], "speed": [0.3, 1],
         "spread": 180, "size": [[0, 0.12], [1, 0]], "color": CYAN, "spin": 300}],
}

TIMELINE = {"durationTicks": 120, "events": [
    {"tick": 0, "type": "animation", "clip": "turn"},
    {"tick": 0, "type": "vfx", "effect": "example:circle", "place": "self", "durationTicks": 80},
    {"tick": 0, "type": "vfx", "effect": "example:gather", "socket": "lamp"},
    {"tick": 0, "type": "vfx", "effect": "example:trail", "socket": "lamp"},
    {"tick": 48, "type": "vfx", "effect": "example:beam", "socket": "lamp"},
    {"tick": 50, "type": "damage_window_start"},
    {"tick": 60, "type": "marker", "name": "peak"},
    {"tick": 80, "type": "damage_window_end"},
    {"tick": 84, "type": "vfx", "effect": "example:impact", "place": "self", "durationTicks": 30}]}


def write(path, d):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(d, indent=1) + "\n")


for name, layers in EFFECTS.items():
    write(RES / f"assets/example/model_engine/{name}.vfx.json",
          {"schemaVersion": 1, "id": f"example:{name}", "layers": layers})
write(RES / "data/example/model_engine/show.timeline.json", {"schemaVersion": 1, "id": "example:show", **TIMELINE})
lance = [{"tick": 0, "type": "vfx", "effect": "example:lance", "socket": "lamp"},
         {"tick": 5, "type": "vfx", "effect": "example:circle", "place": "target", "durationTicks": 80}]
write(RES / "data/example/model_engine/aimed.timeline.json",
      {"schemaVersion": 1, "id": "example:aimed", "durationTicks": 60, "events": lance})
for name in ("trail", "slash"):
    write(RES / f"data/example/model_engine/{name}.timeline.json",
          {"schemaVersion": 1, "id": f"example:{name}", "durationTicks": 80,
           "events": [{"tick": 0, "type": "vfx", "effect": f"example:{name}", "socket": "lamp"}]})
(RES / "assets/example/textures/vfx").mkdir(parents=True, exist_ok=True)
save_png(RES / "assets/example/textures/vfx/circle.png", circle())
save_png(RES / "assets/example/textures/vfx/spark.png", spark())
