"""Writes the test assets of src/testmod, and the numbers the Java tests compare with.

`example:walker` is an abstract jointed machine converted from a generated GLB with three clips,
`example:pennant` keeps two parts as meshes, `example:fine` has two simpler versions for far away.
The rest is the hand-made test model `example:materials`: every alpha mode, glow and a stretched, turned bone.

Each side of a cube has its own colour and the letter F, so a swapped, turned or mirrored side is visible at once.
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tools/model_factory"), str(ROOT / "tools/model_factory/tests")]
import shapes  # noqa: E402
from model_factory import animation, asset, config, convert, meshpart  # noqa: E402
from model_factory.asset import dump, save_png, validate  # noqa: E402

FACES = ["north", "south", "east", "west", "up", "down"]
COLORS = [(214, 72, 62), (62, 160, 86), (66, 110, 214), (226, 178, 52), (226, 226, 226), (150, 84, 190)]
F = ["11111", "1....", "1111.", "1....", "1....", "1...."]


def tile(rgb, alpha=255, holes=False):
    t = np.zeros((16, 16, 4), np.uint8)
    t[:] = (*rgb, alpha)
    t[[0, -1]] = t[:, [0, -1]] = (*(int(c * 0.6) for c in rgb), alpha)
    for y, row in enumerate(F):
        for x, c in enumerate(row):
            if c == "1":
                t[4 + y, 5 + x] = (24, 24, 28, alpha)
    if holes:
        t[11:14, 3:13] = 0
    return t


ASSETS = ROOT / "src/testmod/resources/assets/example/model_engine"


def generated(name, make, cfg, times):
    """Converts a generated source into the test assets and writes poses for the Java tests."""
    with tempfile.TemporaryDirectory() as td:
        man = convert.convert(make(Path(td, "source.glb")), config.parse(cfg), Path(td, "out"))
        assert man["status"] == "ok", man["reasons"]
        out = ASSETS / name
        shutil.rmtree(out, ignore_errors=True)
        for level in ("", *(f"lod{n + 1}" for n in range(len(cfg.get("lods", []))))):
            for sub in ("animations", "textures"):
                if (Path(td, "out", level, sub)).is_dir():
                    shutil.copytree(Path(td, "out", level, sub), out / level / sub)
            shutil.copy(Path(td, "out", level, "model.json"), out / level)
    if not times:
        return
    d = asset.read(out)
    rest, rows = asset.bone_matrices(d), []
    for clip_name in d["animations"]:
        clip = asset.read_clip(d, out, clip_name)
        for t in times:
            pose = animation.sample(d, clip, t)
            m = asset.bone_matrices(d, pose)
            rows.append({"clip": clip_name, "time": t, "bones": {b: asset.num(x[:3].T.reshape(-1)) for b, x in m.items()},
                         "meshes": {e["id"]: asset.num(meshpart.skin(d, e, pose, m, rest)) for e in d["meshes"]}})
    p = ROOT / f"src/test/resources/{name}_samples.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(rows, separators=(",", ":")) + "\n")


WALKER = {"id": "example:walker", "mode": "detailed_cuboid", "input": {"forward": "-z"},
          "animations": {"events": [{"clip": "move", "time": t, "name": "step"} for t in (0.25, 0.75)]}}


FINE = {"id": "example:fine", "mode": "detailed_cuboid",
        "defaults": {"resolution": 0.0625, "cuboid_cost": 0.002, "max_cuboids": 160},
        "lods": [{"pixels": 160, "detail": 2}, {"pixels": 60, "detail": 4}]}


def materials():
    base, glow = np.zeros((64, 96, 4), np.uint8), np.zeros((64, 96, 4), np.uint8)
    for i, c in enumerate(COLORS):
        base[0:16, i * 16:i * 16 + 16] = tile(c)
        base[16:32, i * 16:i * 16 + 16] = tile(c, holes=True)
        base[32:48, i * 16:i * 16 + 16] = tile(c, alpha=120)
        base[48:64, i * 16:i * 16 + 16] = tile((60, 62, 70))
        glow[52:60, i * 16 + 4:i * 16 + 12] = (90, 235, 255, 255)

    def uv(row):
        return {f: [i * 16, row * 16, i * 16 + 16, row * 16 + 16] for i, f in enumerate(FACES)}

    bones, cuboids = [{"id": "root", "parent": None, "translation": [0, 0, 0], "rotation": [0, 0, 0, 1], "scale": [1, 1, 1]}], []

    def add(name, at, material, row, scale=(1, 1, 1), rotation=(0, 0, 0, 1), size=(1, 1, 1)):
        bones.append({"id": name, "parent": "root", "translation": list(at), "rotation": list(rotation), "scale": list(scale)})
        cuboids.append({"id": name, "bone": name, "part": name, "center": [0, 0.5, 0], "size": list(size),
                        "rotation": [0, 0, 0, 1], "material": material, "uvRef": f"row{row}"})

    s = 0.38268343
    c = 0.92387953
    add("plain", (3, 0, 0), "opaque", 0)
    add("stretched", (0, 0, 0), "opaque", 0, scale=(0.6, 1.8, 1), rotation=(0, 0, s, c))
    add("cutout", (-2, 0, 0), "cutout", 1)
    add("glass_near", (-3.6, 0, -0.8), "glass", 2, size=(1, 1, 0.2))
    add("glass_far", (-3.9, 0.25, 0.2), "glass", 2, size=(1, 1, 0.2))
    add("glow", (-3.4, 0, 1.4), "glow", 3)
    d = {"schemaVersion": 1, "id": "example:materials", "unit": "block", "textureSize": [96, 64], "bones": bones,
         "cuboids": cuboids, "meshes": [], "uvs": {f"row{r}": uv(r) for r in range(4)},
         "materials": [{"id": "opaque", "baseColor": "textures/base.png", "alphaMode": "opaque"},
                       {"id": "cutout", "baseColor": "textures/base.png", "alphaMode": "cutout"},
                       {"id": "glass", "baseColor": "textures/base.png", "alphaMode": "translucent"},
                       {"id": "glow", "baseColor": "textures/base.png", "emissive": "textures/emissive.png",
                        "alphaMode": "opaque"}],
         "sockets": [], "animations": {}}
    out = ASSETS / "materials"
    (out / "textures").mkdir(parents=True, exist_ok=True)
    save_png(out / "textures/base.png", base / 255)
    save_png(out / "textures/emissive.png", glow / 255)
    print(validate(d, out) or "valid")
    dump(out / "model.json", d)


materials()
generated("walker", shapes.walker, WALKER, (0, 0.1, 0.333, 0.75, 0.999, 1.4, 7.77))
generated("pennant", shapes.pennant, shapes.PENNANT, (0, 0.45, 1.3))
generated("fine", shapes.gallery, FINE, ())
