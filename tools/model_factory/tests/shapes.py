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

    def animate(self, name, *channels):
        """channels: (node, path, mode, times, values); cubic values are (n, 3, c)."""
        a = {"name": name, "samplers": [], "channels": []}
        for node, path, mode, times, values in channels:
            v = np.asarray(values, float)
            a["samplers"].append({"input": self.accessor(np.asarray(times), "SCALAR"), "interpolation": mode,
                                  "output": self.accessor(v.reshape(-1, v.shape[-1]), f"VEC{v.shape[-1]}")})
            a["channels"].append({"sampler": len(a["samplers"]) - 1, "target": {"node": node, "path": path}})
        self.anims.append(a)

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


def turn(axis, degrees):
    """Quaternion x y z w."""
    h = np.radians(degrees) / 2
    return [*(np.array(axis, float) * np.sin(h)), np.cos(h)]


def walker(path):
    """An abstract machine on four two-piece struts with a chained tail and a lamp; clips idle, move and turn.

    Every joint overlaps its parent, so bending must not open a gap. Faces -Z.
    """
    g = Glb()
    iron = g.material("iron", texture=checker((96, 104, 122), (78, 84, 102), 16, 8))
    gold = g.material("gold", texture=checker((196, 142, 52), (170, 116, 38), 16, 4))
    lamp = g.material("lamp", (0.05, 0.5, 0.6, 1), emissive=(0.1, 0.8, 1.0))

    def part(name, size, at, mat, pos, kids=()):
        v, f, uv = planar_uv(*box(size, at), 1.0)
        return g.add(name, v, f, mat, uv, translation=list(pos), children=list(kids))

    legs = {}
    for side, x in (("l", 0.62), ("r", -0.62)):
        for end, z in (("front", -0.8), ("back", 0.8)):
            low = part(f"shin_{end}_{side}", (0.24, 0.9, 0.24), (0, -0.35, 0), gold, (0, -0.7, 0))
            legs[end, side] = part(f"thigh_{end}_{side}", (0.34, 0.95, 0.34), (0, -0.3, 0), iron, (x, -0.1, z), [low]), low
    chain = []
    for i in range(4, 0, -1):
        w = 0.36 - 0.05 * i
        chain.append(part(f"tail_{i}", (w, w, 0.7), (0, 0, 0.3), gold if i % 2 else iron,
                          (0, 0.15, 1.1) if i == 1 else (0, 0, 0.55), chain[-1:]))
    g.nodes.append({"name": "socket_lamp", "translation": [0, 0.35, 0]})
    bulb = part("bulb", (0.42, 0.42, 0.42), (0, 0.1, 0), lamp, (0, 0.75, 0), [len(g.nodes) - 1])
    mast = part("mast", (0.2, 0.9, 0.2), (0, 0.35, 0), gold, (0, 0.4, -0.7), [bulb])
    body = part("body", (1.0, 0.8, 2.2), (0, 0, 0), iron, (0, 1.6, 0),
                [n for p in legs.values() for n in p[:1]] + chain[-1:] + [mast])

    t = np.linspace(0, 1, 13)

    def stride(phase, swing, lift):
        a = 2 * np.pi * (t + phase)
        return ([turn((1, 0, 0), swing * np.sin(x)) for x in a],
                [turn((1, 0, 0), -lift * max(np.cos(x), 0) - 4) for x in a])

    def steps(swing, lift):
        out = []
        for (end, side), (up, low) in legs.items():
            u, l = stride(0.0 if (end == "front") == (side == "l") else 0.5, swing, lift)
            out += [(up, "rotation", "LINEAR", t, u), (low, "rotation", "LINEAR", t, l)]
        return out

    hub = np.array([0, 1.6, 0])
    k = np.array([0, 0.75, 1.5, 2.25, 3.0])
    y = np.array([0, 0.03, 0, -0.03, 0])
    slope = np.array([0.06, 0, -0.06, 0, 0.06])
    g.animate("idle", (body, "translation", "CUBICSPLINE", k,
                       [[[0, m, 0], hub + [0, v, 0], [0, m, 0]] for v, m in zip(y, slope)]),
              (mast, "rotation", "LINEAR", [0, 1.5, 3], [turn((0, 0, 1), a) for a in (-4, 4, -4)]))
    g.animate("move", *steps(24, 40),
              (body, "translation", "LINEAR", t, [hub + [0, 0.05 * np.cos(4 * np.pi * x), 0] for x in t]),
              (mast, "rotation", "LINEAR", t, [turn((1, 0, 0), 6 + 3 * np.sin(4 * np.pi * x)) for x in t]))
    g.animate("turn", *steps(8, 45),
              (body, "rotation", "LINEAR", t, [turn((0, 0, 1), 3 * np.sin(2 * np.pi * x)) for x in t]))
    return g.save(path)


def pennant(path):
    """Mostly cuboids with two soft parts: a cloth on four chained bones and a hose bent by two bones. Clip `sway`."""
    g = Glb()
    wood = g.material("wood", texture=checker((150, 104, 62), (126, 84, 48), 16, 8))
    iron = g.material("iron", texture=checker((96, 104, 122), (78, 84, 102), 16, 8))
    pat = checker((150, 40, 52), (122, 28, 42), 24, 3)
    pat[4:20, 4:20] = (214, 168, 70, 255)
    pat[8:16, 8:16] = (60, 28, 60, 255)
    cloth = g.material("cloth", texture=pat)
    rubber = g.material("rubber", (0.12, 0.13, 0.16, 1))
    glow = g.material("lamp", (0.05, 0.5, 0.6, 1), emissive=(0.1, 0.8, 1.0))

    def part(name, size, at, mat, pos=(0, 0, 0), kids=()):
        v, f, uv = planar_uv(*box(size, at))
        return g.add(name, v, f, mat, uv, translation=list(pos), children=list(kids))

    def joints(names, step):
        """A chain below or beside each other; returns node numbers, first one first."""
        base = len(g.nodes)
        for i, n in enumerate(names):
            g.nodes.append({"name": n, "translation": list(step[i])})
            if i:
                g.nodes[base + i - 1]["children"] = [base + i]
        return list(range(base, base + len(names)))

    hang = joints([f"hang_{i}" for i in range(1, 5)], [(0, 2.9, -0.15), *[(0, -0.45, 0)] * 3])
    hose = joints(["hose_1", "hose_2"], [(0.9, 0.5, 0), (0.55, 0, 0)])
    lamp = part("lamp", (0.36, 0.36, 0.36), (0.55, 0, 0), glow)
    g.nodes[hose[1]]["children"] = [lamp]
    part("base", (1.8, 0.5, 1.4), (0, 0.25, 0), iron)
    part("post", (0.25, 2.8, 0.25), (0, 1.8, 0.1), wood)
    part("bar", (1.7, 0.2, 0.2), (0, 2.95, -0.1), wood)

    def skin(nodes, rest):
        inv = np.tile(np.eye(4), (len(nodes), 1, 1))
        inv[:, :3, 3] = -np.array(rest)
        a = g.accessor(inv.transpose(0, 2, 1).reshape(-1, 16), "SCALAR")
        g.acc[a] |= {"type": "MAT4", "count": len(nodes)}
        g.skins.append({"joints": nodes, "inverseBindMatrices": a})
        return len(g.skins) - 1

    def chain_weights(x, count):
        """Linear blend between neighbouring joints at 0, 1, 2 ..."""
        x = np.clip(x, 0, count - 1)
        i = np.minimum(np.floor(x).astype(int), count - 2)
        j, w = np.zeros((len(x), 4)), np.zeros((len(x), 4))
        j[:, 0], j[:, 1], w[:, 0], w[:, 1] = i, i + 1, 1 - (x - i), x - i
        j[w == 0] = 0
        return j, w

    nx, ny = 4, 12
    u, v = (a.reshape(-1) for a in np.meshgrid(np.linspace(0, 1, nx + 1), np.linspace(0, 1, ny + 1)))
    p = np.c_[0.6 - 1.2 * u, 2.9 - 1.8 * v, np.full(len(u), -0.22)]
    q = np.arange((nx + 1) * ny).reshape(ny, nx + 1)[:, :-1].reshape(-1)
    f = np.vstack([np.c_[q, q + nx + 1, q + nx + 2], np.c_[q, q + nx + 2, q + 1]])
    j, w = chain_weights(v * 4 - 0.5, 4)
    g.add("cloth", p, f, cloth, np.c_[u, v], joints=j, weights=w,
          skin=skin(hang, [(0, 2.9 - 0.45 * i, -0.15) for i in range(4)]))
    v, f = tube([[x, 0.5, 0] for x in np.linspace(0.85, 1.95, 12)], 0.13, 6)
    j, w = chain_weights(np.clip((v[:, 0] - 1.2) / 0.5, 0, 1), 2)
    g.add("hose", v, f, rubber, joints=j, weights=w, skin=skin(hose, [(0.9, 0.5, 0), (1.45, 0.5, 0)]))
    t = np.linspace(0, 2, 17)
    g.animate("sway", *[(n, "rotation", "LINEAR", t, [turn((1, 0, 0), 14 + 12 * np.sin(np.pi * x - 0.9 * i)) for x in t])
                        for i, n in enumerate(hang)],
              (hose[1], "rotation", "LINEAR", t, [turn((0, 0, 1), 45 * np.sin(np.pi * x)) for x in t]))
    return g.save(path)


PENNANT = {"id": "example:pennant", "mode": "hybrid", "input": {"forward": "-z"},
           "parts": [{"id": "cloth", "match": {"nodes": ["cloth"]}, "mesh": True},
                     {"id": "hose", "match": {"nodes": ["hose"]}, "mesh": True}]}


def horned(horns=(0.5, 0.5), claws=True):
    """One closed mesh, the way image-to-3D tools deliver: a blocky trunk on two legs with tapered horns and claws.
    Returns (vertices, triangles, triangle index sets {name: triangles})."""
    solid = np.zeros((7, 10, 5), bool)
    solid[1:6, 3:9, 1:4] = True             # trunk
    solid[1:3, :3, 1:4] = solid[4:6, :3, 1:4] = True
    v, f, where, names = [], [], {}, {}

    def vert(p):
        k = tuple(np.round(p, 6))
        if k not in where:
            where[k] = len(v)
            v.append(k)
        return where[k]

    def quad(*p):
        i = [vert(x) for x in p]
        f.extend([(i[0], i[1], i[2]), (i[0], i[2], i[3])])

    def spike(p, tip):
        """The quad grows into a tapered horn of three rings."""
        p, tip = np.array(p, float), np.array(tip, float)
        c, start = p.mean(0), len(f)
        last = p
        for s, r in ((0.35, 0.6), (0.7, 0.35)):
            ring = c + (tip - c) * s + (p - c) * r
            for a in range(4):
                b = (a + 1) % 4
                quad(last[a], last[b], ring[b], ring[a])
            last = ring
        end = vert(tip)
        for a in range(4):
            f.append((vert(last[a]), vert(last[(a + 1) % 4]), end))
        return range(start, len(f))

    grow = {}
    for side, x in enumerate((1, 5)):
        if horns[side]:
            grow[(x, 8, 2), 1, 1] = f"horn_{side}", (x + 0.5 + (x - 3) * 0.6, 9 + horns[side] * 8, 2.5)
    if claws:
        for x in (1, 2, 4, 5):
            grow[(x, 0, 3), 2, 1] = f"claw_{x}", (x + 0.5, 0.2, 5.4)
    for c in np.argwhere(solid):
        for ax in range(3):
            for s in (0, 1):
                o = c.copy()
                o[ax] += 2 * s - 1
                if solid[tuple(o)]:
                    continue
                a, b = np.eye(3)[(ax + 1) % 3], np.eye(3)[(ax + 2) % 3]
                if not s:
                    a, b = b, a
                q = c + s * np.eye(3)[ax]
                q = [q, q + a, q + a + b, q + b]
                hit = grow.get((tuple(int(i) for i in c), ax, s))
                if hit:
                    names[hit[0]] = list(spike(q, hit[1]))
                else:
                    quad(*q)
    return (np.array(v, float) - [3.5, 0, 2.5]) / 4, np.array(f), names


# ---------------------------------------------------------------- bodies in one piece, without bones

def _mid(at, size):
    at, size = np.array(at, float), np.array(size, float) / 2
    return at - size, at + size


def _both(b):
    lo, hi = b
    return [b, (np.array([-hi[0], lo[1], lo[2]]), np.array([-lo[0], hi[1], hi[2]]))]


#: in pixels, front = -Z. Abstract: a trunk with whatever sticks out of it
BODIES = {
    "upright": [_mid((0, 18, 0), (8, 12, 4)), _mid((0, 28, 0), (8, 8, 8)), *_both(_mid((2.5, 6, 0), (3, 12, 4))),
                *_both(_mid((2.5, 1, -3), (3, 2, 2))), *_both(_mid((5, 22.5, 0), (4, 3, 4))), *_both(_mid((6.5, 18, 0), (3, 12, 4)))],
    "four": [_mid((0, 12, 0), (10, 8, 18)), _mid((0, 16, -12), (8, 8, 8)), *_both(_mid((3, 4, -7), (4, 8, 4))),
             *_both(_mid((3, 4, 7), (4, 8, 4))), _mid((0, 13, 12), (2, 2, 8))],
    "six": [_mid((0, 8, 0), (8, 5, 20)), *(x for z in (-7, 0, 7) for b in (_mid((8, 8, z), (10, 2, 2)), _mid((12, 4, z), (2, 9, 2)))
                                           for x in _both(b))],
    "flying": [_mid((0, 20, 0), (5, 5, 12)), _mid((0, 22, -8), (4, 4, 5)), _mid((0, 20, 10), (4, 1, 9)), *_both(_mid((12, 21, 0), (20, 1, 8)))],
    "long": [*(_mid((0, 2, z), (4, 4, 4)) for z in range(-28, 30, 2)), _mid((0, 3, -31), (7, 5, 6))],
    "cube": [_mid((0, 8, 0), (16, 16, 16))],
}


def voxel_body(name, soft=0, fine=2):
    """(vertices, triangles): one closed surface around the boxes of BODIES. soft: rounds of smoothing."""
    boxes = BODIES[name]
    lo, hi = np.min([b[0] for b in boxes], 0), np.max([b[1] for b in boxes], 0)
    g = np.zeros(np.round((hi - lo) * fine).astype(int) + 2, bool)
    for a, b in boxes:
        a, b = (np.round((x - lo) * fine).astype(int) + 1 for x in (a, b))
        g[a[0]:b[0], a[1]:b[1], a[2]:b[2]] = True
    v, f, e = {}, [], np.eye(3, dtype=int)
    for ax in range(3):
        for s in (0, 1):
            for c in np.argwhere(g & ~np.roll(g, 1 - 2 * s, ax)) - 1:
                a, b = e[(ax + 1) % 3], e[(ax + 2) % 3]
                a, b = (a, b) if s else (b, a)
                q = c + s * e[ax]
                i = [v.setdefault(tuple(x.tolist()), len(v)) for x in (q, q + a, q + a + b, q + b)]
                f += [(i[0], i[1], i[2]), (i[0], i[2], i[3])]
    v, f = np.array(list(v), float), np.array(f)
    edge = np.unique(np.sort(np.vstack([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]]), 1), axis=0)
    for _ in range(soft):
        to, n = np.zeros_like(v), np.zeros(len(v))
        for i, j in ((0, 1), (1, 0)):
            np.add.at(to, edge[:, i], v[edge[:, j]])
            np.add.at(n, edge[:, i], 1)
        v = (v + to / n[:, None]) / 2
    return (v / fine + lo) / 16, f


def body_file(path, name, soft=0):
    g = Glb()
    v, f = voxel_body(name, soft)
    g.add("body", v, f, g.material("plain", (0.5, 0.55, 0.6, 1)))
    return g.save(path)
