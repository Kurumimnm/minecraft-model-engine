"""python compare.py <asset dir> <output of check.mjs>: corners and UVs as Blockbench draws them vs the asset."""
import json
import sys

import numpy as np

from model_factory import animation, asset
from model_factory.bake import face_quad

d, seen = asset.read(sys.argv[1]), json.load(open(sys.argv[2]))
w, h = d["textureSize"]
by = {c["name"]: c for c in seen["cubes"]}
worst_p = worst_uv = 0.0
faces = 0
assert len(by) == len(d["cuboids"]), (len(by), len(d["cuboids"]))
for c, b in zip(d["cuboids"], asset.boxes(d)):
    got = by[c["id"]]
    assert got["parent"] == c["bone"], c["id"]
    want = {f: r for f, r in d["uvs"][c["uvRef"]].items() if r}
    assert set(want) == set(got["faces"]), c["id"]
    for f, r in want.items():
        q = face_quad(b, f) * 16
        uv = np.array([[r[0], r[1]], [r[0], r[3]], [r[2], r[3]], [r[2], r[1]]]) / [w, h]
        g = np.array(got["faces"][f])
        k = np.linalg.norm(q[:, None] - g[None, :, :3], axis=2)
        i = k.argmin(1)
        assert len(set(i)) == 4, (c["id"], f)
        worst_p = max(worst_p, k.min(1).max())
        worst_uv = max(worst_uv, np.abs(np.c_[g[i, 3], 1 - g[i, 4]] - uv).max() * max(w, h))
        faces += 1
moved = {}
for name, c in seen.get("clips", {}).items():           # desktop.mjs only: every bone at a few moments of every clip
    clip = asset.read_clip(d, sys.argv[1], name)
    assert abs(c["length"] - clip["duration"]) < 1e-3 and (c["loop"] == "loop") == clip["loop"], name
    assert [[round(t, 3), n] for t, n in c["events"]] == [[round(e["time"], 3), e["name"]] for e in clip["events"]], name
    far = turn = 0.0
    for t, pose in c["poses"]:
        for b, m in asset.bone_matrices(d, animation.sample(d, {**clip, "loop": False}, min(t, clip["duration"]))).items():
            g = np.array(pose[b]).reshape(4, 4).T
            far = max(far, float(np.linalg.norm(g[:3, 3] - m[:3, 3] * 16)))
            r = (g[:3, :3] / np.linalg.norm(g[:3, :3], axis=0)).T @ (m[:3, :3] / np.linalg.norm(m[:3, :3], axis=0))
            turn = max(turn, float(np.degrees(np.arccos(np.clip((np.trace(r) - 1) / 2, -1, 1)))))
    moved[name] = {"keys": c["keys"], "units": round(far, 4), "degrees": round(turn, 3)}
if seen.get("clips"):
    assert set(moved) == set(d["animations"])
print(json.dumps({"desktop": seen.get("desktop", False), "clips": moved, "blockbench": seen["version"], "cubes": len(by), "faces": faces,
                  "max_corner_error_units": round(float(worst_p), 6), "max_uv_error_texels": round(float(worst_uv), 4),
                  "messages": seen["messages"], "page_errors": seen["errors"], "validator": seen["validator"][:5],
                  "textures": seen["textures"], "locators": seen["locators"]}, indent=1))
sys.exit(not (worst_p < 1e-2 and worst_uv < 0.1 and not seen["errors"]
             and all(m["units"] < 0.1 and m["degrees"] < 0.5 for m in moved.values())))
