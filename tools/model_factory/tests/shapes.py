"""Abstract prototypes for tests, written as real GLB files. No creature, weapon or character shapes."""
from __future__ import annotations

import io
import json
import struct

import numpy as np
from PIL import Image


def box(size=(1, 1, 1), at=(0, 0, 0), rot=None):
    s = np.array(size) / 2
    v = np.array([[x, y, z] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]) * s
    q = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    f = [t for a, b, c, d in q for t in ((a, b, c), (a, c, d))]
    return v @ (np.eye(3) if rot is None else rot).T + at, np.array(f)


def lathe(profile, n=24, at=(0, 0, 0)):
    """Closed surface of revolution about Y. profile: [(radius, y)] bottom to top, ends at radius 0."""
    rings, v = [], []
    for r, y in profile:
        if r == 0:
            rings.append([len(v)] * n)
            v.append([0, y, 0])
        else:
            rings.append(list(range(len(v), len(v) + n)))
            v += [[r * np.cos(a), y, r * np.sin(a)] for a in np.arange(n) * 2 * np.pi / n]
    f = []
    for lo, hi in zip(rings, rings[1:]):
        for i in range(n):
            j = (i + 1) % n
            for t in ((lo[i], hi[i], hi[j]), (lo[i], hi[j], lo[j])):
                if len(set(t)) == 3:
                    f.append(t)
    return np.array(v, float) + at, np.array(f)


def sphere(r=0.5, at=(0, 0, 0), n=24):
    a = np.linspace(-np.pi / 2, np.pi / 2, n // 2 + 1)
    return lathe([(0 if i in (0, n // 2) else r * np.cos(t), r * np.sin(t)) for i, t in enumerate(a)], n, at)


def tube(path, radius, n=12):
    """Closed tube along a path; radius may vary per point."""
    p = np.array(path, float)
    r = np.broadcast_to(radius, len(p))
    t = np.gradient(p, axis=0)
    t /= np.linalg.norm(t, axis=1)[:, None]
    up = np.array([0, 0, 1.0]) if abs(t[0, 2]) < 0.9 else np.array([1.0, 0, 0])
    v = []
    for c, d, k in zip(p, t, r):
        x = np.cross(up, d)
        x /= np.linalg.norm(x)
        y = np.cross(d, x)
        up = y
        v += [c + k * (np.cos(a) * x + np.sin(a) * y) for a in np.arange(n) * 2 * np.pi / n]
    m, f = len(p), []
    for i in range(m - 1):
        for j in range(n):
            a, b = i * n + j, i * n + (j + 1) % n
            f += [(a, b, b + n), (a, b + n, a + n)]
    v += [p[0], p[-1]]
    for j in range(n):
        f += [(m * n, (j + 1) % n, j), (m * n + 1, (m - 1) * n + j, (m - 1) * n + (j + 1) % n)]
    return np.array(v), np.array(f)


def torus(major=0.6, minor=0.18, n=32, k=12):
    v = [[(major + minor * np.cos(b)) * np.cos(a), minor * np.sin(b), (major + minor * np.cos(b)) * np.sin(a)]
         for a in np.arange(n) * 2 * np.pi / n for b in np.arange(k) * 2 * np.pi / k]
    f = []
    for i in range(n):
        for j in range(k):
            a, b = i * k + j, i * k + (j + 1) % k
            c, d = (i + 1) % n * k + j, (i + 1) % n * k + (j + 1) % k
            f += [(a, b, d), (a, d, c)]
    return np.array(v), np.array(f)


def plate_with_hole(w=2.0, h=1.5, t=0.125, hole=(0.75, 0.5)):
    """Closed plate in XY with a rectangular opening."""
    o, i = np.array([w, h]) / 2, np.array(hole) / 2
    c = [(-1, -1), (1, -1), (1, 1), (-1, 1)]
    ring = [np.array(k) * o for k in c] + [np.array(k) * i for k in c]
    v = [[*p, z] for z in (t / 2, -t / 2) for p in ring]
    f = []
    for a in range(4):
        b = (a + 1) % 4
        for q in ((a, b, b + 4, a + 4), (a + 8, a + 12, b + 12, b + 8), (a, a + 8, b + 8, b), (a + 4, b + 4, b + 12, a + 12)):
            f += [(q[0], q[1], q[2]), (q[0], q[2], q[3])]
    return np.array(v), np.array(f)


def sheet(w=1.0, h=2.0, bend=0.0, n=16):
    """Open single-sided cloth in XY, optionally rolled along Y by `bend` radians."""
    v, uv, f = [], [], []
    for i in range(n + 1):
        s = i / n * h
        y, z = (s, 0) if bend == 0 else (h / bend * np.sin(bend * i / n), h / bend * (1 - np.cos(bend * i / n)))
        for x in (0, 1):
            v.append([(x - 0.5) * w, y, z])
            uv.append([x, 1 - i / n])
    for i in range(n):
        a = 2 * i
        f += [(a, a + 1, a + 3), (a, a + 3, a + 2)]
    return np.array(v), np.array(f), np.array(uv)


def checker(a, b, n=8, cells=4):
    k = np.indices((n, n)).sum(0) if cells == n else (np.indices((n, n)) * cells // n).sum(0)
    t = np.zeros((n, n, 4), np.uint8)
    t[k % 2 == 0], t[k % 2 == 1] = (*a, 255), (*b, 255)
    return t


class Glb:
    """Minimal GLB writer."""

    def __init__(self):
        self.bin, self.views, self.acc, self.nodes = b"", [], [], []
        self.meshes, self.mats, self.images, self.textures, self.skins, self.anims = [], [], [], [], [], []

    def view(self, data):
        self.bin += b"\0" * (-len(self.bin) % 4)
        self.views.append({"buffer": 0, "byteOffset": len(self.bin), "byteLength": len(data)})
        self.bin += data
        return len(self.views) - 1

    def accessor(self, a, kind, ctype=5126):
        a = np.asarray(a, {5126: np.float32, 5125: np.uint32, 5123: np.uint16}[ctype])
        self.acc.append({"bufferView": self.view(a.tobytes()), "componentType": ctype, "count": len(a), "type": kind})
        if kind == "VEC3":
            self.acc[-1] |= {"min": a.min(0).tolist(), "max": a.max(0).tolist()}
        return len(self.acc) - 1

    def material(self, name, color=(0.8, 0.8, 0.8, 1), texture=None, emissive=None, alpha=None):
        color = (1, 1, 1, 1) if texture is not None else color
        m = {"name": name, "pbrMetallicRoughness": {"baseColorFactor": list(color)}}
        if texture is not None:
            b = io.BytesIO()
            Image.fromarray(texture).save(b, "PNG")
            self.images.append({"bufferView": self.view(b.getvalue()), "mimeType": "image/png"})
            self.textures.append({"source": len(self.images) - 1})
            m["pbrMetallicRoughness"]["baseColorTexture"] = {"index": len(self.textures) - 1}
        if emissive:
            m["emissiveFactor"] = list(emissive)
        if alpha:
            m["alphaMode"] = alpha
        self.mats.append(m)
        return len(self.mats) - 1

    def add(self, name, v, f, material=None, uv=None, joints=None, weights=None, skin=None, **node):
        at = {"POSITION": self.accessor(v, "VEC3")}
        if uv is not None:
            at["TEXCOORD_0"] = self.accessor(uv, "VEC2")
        if joints is not None:
            at["JOINTS_0"] = self.accessor(joints, "VEC4", 5123)
            at["WEIGHTS_0"] = self.accessor(weights, "VEC4")
        p = {"attributes": at, "indices": self.accessor(np.asarray(f).reshape(-1), "SCALAR", 5125)}
        if material is not None:
            p["material"] = material
        self.meshes.append({"primitives": [p]})
        n = {"name": name, "mesh": len(self.meshes) - 1, **node}
        if skin is not None:
            n["skin"] = skin
        self.nodes.append(n)
        return len(self.nodes) - 1

    def json(self):
        kids = {c for n in self.nodes for c in n.get("children", [])}
        d = {"asset": {"version": "2.0"}, "scene": 0,
             "scenes": [{"nodes": [i for i in range(len(self.nodes)) if i not in kids]}], "nodes": self.nodes,
             "meshes": self.meshes, "accessors": self.acc, "bufferViews": self.views,
             "buffers": [{"byteLength": len(self.bin)}]}
        for k, x in (("materials", self.mats), ("images", self.images), ("textures", self.textures),
                     ("skins", self.skins), ("animations", self.anims)):
            if x:
                d[k] = x
        return d

    def save(self, path, d=None):
        j = json.dumps(d or self.json()).encode()
        j += b" " * (-len(j) % 4)
        b = self.bin + b"\0" * (-len(self.bin) % 4)
        path.write_bytes(struct.pack("<4sII", b"glTF", 2, 28 + len(j) + len(b)) + struct.pack("<II", len(j), 0x4E4F534A)
                         + j + struct.pack("<II", len(b), 0x004E4942) + b)
        return path


def planar_uv(v, f, scale=1.0):
    """Unshared vertices with box-projected UVs, so textures have crisp corners."""
    t = v[f]
    n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    ax = np.abs(n).argmax(1)
    keep = np.array([[2, 1], [0, 2], [0, 1]])[ax]
    uv = np.take_along_axis(t, keep[:, None, :].repeat(3, 1), 2) * scale
    return t.reshape(-1, 3), np.arange(len(f) * 3).reshape(-1, 3), uv.reshape(-1, 2)


def jointed(g: Glb, material=None):
    """One closed square rod skinned to two joints that meet at y = 1."""
    ys = np.linspace(0, 2, 17)
    v, f = tube([[0, y, 0] for y in ys], 0.25, 4)
    top = v[:, 1] > 1
    base = len(g.nodes)
    g.nodes += [{"name": "lower", "children": [base + 1]}, {"name": "upper", "translation": [0, 1, 0]}]
    inv = np.tile(np.eye(4), (2, 1, 1))
    inv[1, 1, 3] = -1
    a = g.accessor(inv.transpose(0, 2, 1).reshape(-1, 16), "SCALAR")
    g.acc[a] |= {"type": "MAT4", "count": 2}
    g.skins.append({"joints": [base, base + 1], "inverseBindMatrices": a})
    j, w = np.zeros((len(v), 4)), np.zeros((len(v), 4))
    j[:, 0], w[:, 0] = top, 1
    return g.add("rod", v, f, material, joints=j, weights=w, skin=len(g.skins) - 1)


def gallery(path):
    """Everything at once: an abstract sculpture that exercises each strategy, with deliberate asymmetry."""
    g = Glb()
    stone = g.material("stone", texture=checker((112, 118, 130), (88, 92, 108), 16, 8))
    wood = g.material("wood", texture=checker((150, 104, 62), (126, 84, 48), 16, 8))
    glow = g.material("glow", (0.05, 0.5, 0.6, 1), emissive=(0.1, 0.8, 1.0))
    cloth = g.material("cloth", texture=checker((150, 40, 52), (196, 160, 72), 16, 4))
    brass = g.material("brass", (0.55, 0.32, 0.06, 1))
    from model_factory.mathx import mat_from_euler_zyx_deg as eul

    def put(name, vf, mat, scale=1.0, **k):
        v, f, uv = planar_uv(*vf, scale)
        return g.add(name, v, f, mat, uv, **k)

    put("base", box((3, 0.5, 3), (0, 0.25, 0)), stone)
    put("pillar", box((0.8, 1.5, 0.8), (0, 1.25, 0), eul([0, 30, 0])), stone)
    put("core", sphere(0.55, (0, 2.5, 0)), glow)
    a = np.linspace(0, np.pi * 0.95, 24)
    put("arc", tube(np.c_[0.9 + 1.0 * np.sin(a), 0.5 + 1.6 * (1 - np.cos(a)) / 1.2, 0 * a], np.linspace(0.24, 0.07, 24)), brass)
    put("strut", tube([[-1.2, 0.5, 0.2], [-0.8, 1.2, 0.1], [-0.35, 2.0, 0]], 0.12, 8), wood)
    v, f = torus(0.85, 0.09)
    put("ring", ((v @ eul([25, 0, 15]).T) + [0, 2.5, 0], f), brass)
    v, f = plate_with_hole(1.6, 1.2, 0.12, (0.6, 0.45))
    put("frame", (v @ eul([0, 0, 0]).T + [0, 1.1, -1.3], f), wood)
    v, f, uv = sheet(0.9, 1.8, 0.9)
    g.add("banner", v @ eul([0, 180, 180]).T + [0, 2.3, 1.0], f, cloth, uv)
    put("spike", lathe([(0, 0), (0.22, 0), (0, 0.9)], 12, (-1.2, 0.5, -0.9)), stone)
    return g.save(path)
