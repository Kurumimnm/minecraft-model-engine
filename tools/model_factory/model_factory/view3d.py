"""The finished model for the page of the studio: triangles, textures, every motion and the boxes where it can be hit.

Every vertex is given at rest in model space, and every bone as the movement away from rest, so the page only has to add up.
"""
from __future__ import annotations

import base64
import json
from pathlib import Path

import numpy as np

from . import animation, asset, hitbox
from .bake import FACES, face_quad

RATE, FRAMES = 15, 240                      # frames a second and in a clip


def _flat(x, digits=4):
    return [float(v) + 0.0 for v in np.round(np.asarray(x, float).ravel(), digits)]


def make(root) -> dict:
    root = Path(root)
    d = asset.read(root)
    full = asset.shown(d)                   # other forms of the body in their full size
    names = [b["id"] for b in d["bones"]]
    at = {n: k for k, n in enumerate(names)}
    rest = asset.bone_matrices(full)
    away = np.array([np.linalg.inv(rest[n]) for n in names])
    w, h = d["textureSize"]
    parts = {m["id"]: [[], [], [], []] for m in d["materials"]}         # corners, uv, bones, weights
    for c, b in zip(d["cuboids"], asset.boxes(full)):
        pos, uv, bone, weight = parts[c["material"]]
        for f in FACES:
            r = d["uvs"][c["uvRef"]].get(f)
            if r is None:
                continue
            k = [0, 1, 2, 0, 2, 3]
            pos.append(face_quad(b, f)[k])
            uv.append(np.array([[r[0], r[1]], [r[0], r[3]], [r[2], r[3]], [r[2], r[1]]], float)[k])
            bone.append(np.tile([at[c["bone"]], 0, 0, 0], (6, 1)))
            weight.append(np.tile([1.0, 0, 0, 0], (6, 1)))
    for m in d["meshes"]:
        pos, uv, bone, weight = parts[m["material"]]
        i = np.array(m["indices"], int)
        pos.append(np.array(m["positions"], float)[i])
        uv.append(np.array(m["uvs"], float)[i])
        bone.append(np.array([at[n] for n in m["bones"]])[np.array(m["joints"], int)][i])
        weight.append(np.array(m["weights"], float)[i])

    def picture(rel):
        return "data:image/png;base64," + base64.b64encode(asset.safe_path(root, rel).read_bytes()).decode() if rel else None

    def frame(pose):
        m = asset.bone_matrices(d, pose)
        return (np.array([m[n] for n in names]) @ away)[:, :3]

    clips, read = {}, {n: asset.read_clip(d, root, n) for n in d["animations"]}
    for n, c in read.items():
        k = int(np.clip(np.ceil(c["duration"] * RATE), 1, FRAMES))
        clips[n] = {"duration": c["duration"], "loop": bool(c["loop"]), "count": k + 1,
                    "frames": _flat([frame(animation.sample(d, {**c, "loop": False}, c["duration"] * i / k)) for i in range(k + 1)])}
    return {"id": d["id"], "bones": len(names), "rest": _flat(frame(None)), "clips": clips, "hitbox": hitbox.make(d, read),
            "parts": [{"texture": picture(m["baseColor"]), "glow": picture(m.get("emissive")), "alpha": m["alphaMode"], "position": _flat(np.concatenate(p)),
                       "uv": _flat(np.concatenate(u) / [w, h], 5), "bone": np.concatenate(b).astype(int).ravel().tolist(), "weight": _flat(np.concatenate(g))}
                      for m in d["materials"] for p, u, b, g in [parts[m["id"]]] if p]}


def text(root, _last={}) -> bytes:                                      # noqa: B006  the last answer, kept
    """As JSON. The same again while the files are the same."""
    root = Path(root)
    key = root, tuple((p.name, p.stat().st_mtime_ns) for p in sorted((root / "model.json", *root.glob("animations/*"), *root.glob("textures/*"))))
    if _last.get("key") != key:
        _last.update(text=json.dumps(make(root), separators=(",", ":")).encode(), key=key)
    return _last["text"]
