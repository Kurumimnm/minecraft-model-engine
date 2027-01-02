"""Readers for prototypes (GLB/glTF, OBJ, .blend). Everything ends up as one SourceMesh.

Internal space after `normalise`: right-handed, Y-up, 1 unit = 1 block, the front of the model faces -Z
(north, which is also what Blockbench calls the front). The conversion happens here and only here.
"""
from __future__ import annotations

import base64
import io
import json
import struct
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

import numpy as np
from PIL import Image

from . import animation, machine
from .errors import ConfigError, InputError
from .mathx import linear_to_srgb, quat_to_mat

MAX_FILE_BYTES = 512 * 1024 * 1024
MAX_FACES = 2_000_000
MAX_TEXTURE = 8192


@dataclass
class Material:
    name: str
    color: np.ndarray                       # sRGB rgba 0..1
    texture: np.ndarray | None = None       # HxWx4 uint8
    emissive: np.ndarray | None = None      # sRGB rgb factor, None when the material does not glow
    emissive_texture: np.ndarray | None = None
    alpha_mode: str = "opaque"
    cutoff: float = 0.5


@dataclass
class Bone:
    name: str
    parent: int                             # -1 for a root
    matrix: np.ndarray                      # rest pose, model space, 4x4


@dataclass
class SourceMesh:
    vertices: np.ndarray                    # (n,3)
    faces: np.ndarray                       # (m,3)
    uvs: np.ndarray                         # (m,3,2), V down like image rows
    colors: np.ndarray                      # (m,3,4) sRGB vertex colours
    face_material: np.ndarray
    face_node: np.ndarray                   # index into node_names
    face_bone: np.ndarray                   # index into bones
    node_names: list[str]
    materials: list[Material]
    bones: list[Bone]
    clips: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    joints: np.ndarray | None = None        # (n,4) bone per vertex; filled in by load()
    weights: np.ndarray | None = None       # (n,4) sums to 1
    rig: animation.Rig | None = None        # source hierarchy and clips; glTF and .blend only

    @property
    def tri(self):
        return self.vertices[self.faces]


def missing_texture():
    """Magenta/black checker so a lost texture is obvious instead of silently white."""
    t = np.zeros((16, 16, 4), np.uint8)
    t[..., 3] = 255
    t[:8, :8, [0, 2]] = 255
    t[8:, 8:, [0, 2]] = 255
    return t


def _decode_image(data: bytes, what: str):
    try:
        im = Image.open(io.BytesIO(data))
        if max(im.size) > MAX_TEXTURE:
            raise InputError(f"{what}: texture {im.size} is larger than {MAX_TEXTURE}px")
        return np.asarray(im.convert("RGBA"))
    except InputError:
        raise
    except Exception as e:
        raise InputError(f"{what}: cannot decode image ({e})") from e


def _inside(base: Path, uri: str) -> Path:
    """Resolve a relative reference, refusing anything that leaves the source directory."""
    if "://" in uri or uri.startswith(("/", "\\")) or ":" in uri[:3]:
        raise InputError(f"external reference is not allowed: {uri}")
    p = (base / unquote(uri).replace("\\", "/")).resolve()
    if not p.is_relative_to(base.resolve()):
        raise InputError(f"reference leaves the source directory: {uri}")
    return p


# ---------------------------------------------------------------- glTF

_CTYPE = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
_NCOMP = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
_KNOWN_EXT = {"KHR_materials_unlit", "KHR_materials_emissive_strength", "KHR_materials_specular", "KHR_materials_ior"}


class _Gltf:
    def __init__(self, path: Path):
        raw = path.read_bytes()
        self.base, self.bin = path.parent, None
        try:
            if raw[:4] == b"glTF":
                _, ver, length = struct.unpack("<4sII", raw[:12])
                if ver != 2:
                    raise InputError(f"glTF version {ver} is not supported (need 2)")
                if length > len(raw):
                    raise InputError("GLB is truncated")
                off = 12
                js = None
                while off + 8 <= length:
                    n, kind = struct.unpack("<II", raw[off:off + 8])
                    chunk = raw[off + 8:off + 8 + n]
                    if kind == 0x4E4F534A:
                        js = chunk
                    elif kind == 0x004E4942 and self.bin is None:
                        self.bin = chunk
                    off += 8 + n
                if js is None:
                    raise InputError("GLB has no JSON chunk")
                self.d = json.loads(js)
            else:
                self.d = json.loads(raw)
        except (ValueError, struct.error) as e:
            raise InputError(f"not a readable glTF file: {e}") from e
        need = set(self.d.get("extensionsRequired", [])) - _KNOWN_EXT
        if need:
            raise InputError(f"glTF needs unsupported extensions {sorted(need)}; re-export without them")
        self._buf = {}

    def list(self, k):
        return self.d.get(k, [])

    def buffer(self, i):
        if i not in self._buf:
            b = self.list("buffers")[i]
            uri = b.get("uri")
            if uri is None:
                if self.bin is None:
                    raise InputError("glTF buffer has no data")
                data = self.bin
            elif uri.startswith("data:"):
                data = base64.b64decode(uri.split(",", 1)[1])
            else:
                p = _inside(self.base, uri)
                if not p.is_file():
                    raise InputError(f"missing buffer file {uri}")
                data = p.read_bytes()
            if len(data) < b["byteLength"]:
                raise InputError(f"buffer {i} is shorter than declared")
            self._buf[i] = data
        return self._buf[i]

    def view(self, i):
        v = self.list("bufferViews")[i]
        o = v.get("byteOffset", 0)
        d = self.buffer(v["buffer"])
        if o < 0 or o + v["byteLength"] > len(d):
            raise InputError(f"bufferView {i} is out of range")
        return d[o:o + v["byteLength"]], v.get("byteStride")

    def accessor(self, i):
        a = self.list("accessors")[i]
        if "sparse" in a:
            raise InputError("sparse glTF accessors are not supported")
        dt, nc, n = np.dtype(_CTYPE[a["componentType"]]).newbyteorder("<"), _NCOMP[a["type"]], a["count"]
        if "bufferView" not in a:
            return np.zeros((n, nc))
        data, stride = self.view(a["bufferView"])
        stride = stride or dt.itemsize * nc
        o = a.get("byteOffset", 0)
        if n and o + stride * (n - 1) + dt.itemsize * nc > len(data):
            raise InputError(f"accessor {i} is out of range")
        out = np.ndarray((n, nc), dt, data, o, (stride, dt.itemsize)).copy()
        if a.get("normalized"):
            out = np.maximum(out / np.iinfo(dt).max, -1.0)
        return out

    def image(self, i, warnings):
        im = self.list("images")[i]
        what = im.get("name") or im.get("uri", f"image {i}")[:60]
        if "bufferView" in im:
            return _decode_image(self.view(im["bufferView"])[0], what)
        uri = im["uri"]
        if uri.startswith("data:"):
            return _decode_image(base64.b64decode(uri.split(",", 1)[1]), what)
        p = _inside(self.base, uri)
        if not p.is_file():
            warnings.append(f"texture '{uri}' is missing; using the magenta checker")
            return missing_texture()
        return _decode_image(p.read_bytes(), what)


def _node_matrix(n):
    if "matrix" in n:
        return np.array(n["matrix"], float).reshape(4, 4).T
    m = np.eye(4)
    m[:3, :3] = quat_to_mat(n.get("rotation", [0, 0, 0, 1])) * np.array(n.get("scale", [1, 1, 1]), float)
    m[:3, 3] = n.get("translation", [0, 0, 0])
    return m


def _load_gltf(path: Path) -> SourceMesh:
    g = _Gltf(path)
    warnings: list[str] = []
    nodes = g.list("nodes")
    parent = [-1] * len(nodes)
    for i, n in enumerate(nodes):
        for c in n.get("children", []):
            if not 0 <= c < len(nodes) or parent[c] != -1 or c == i:
                raise InputError("glTF node hierarchy is not a tree")
            parent[c] = i
    world: list = [None] * len(nodes)

    def solve(i, depth=0):
        if depth > len(nodes):
            raise InputError("glTF node hierarchy contains a cycle")
        if world[i] is None:
            m = _node_matrix(nodes[i])
            world[i] = m if parent[i] < 0 else solve(parent[i], depth + 1) @ m
        return world[i]

    for i in range(len(nodes)):
        solve(i)

    # Only what the active scene shows
    scenes = g.list("scenes")
    if scenes:
        live, todo = set(), list(scenes[g.d.get("scene", 0)].get("nodes", []))
        while todo:
            i = todo.pop()
            live.add(i)
            todo += nodes[i].get("children", [])
    else:
        live = set(range(len(nodes)))

    def name(i):
        return nodes[i].get("name") or f"node_{i}"

    # Bones: skin joints when the file is skinned, otherwise the node hierarchy itself.
    joints = sorted({j for s in g.list("skins") for j in s["joints"]} & live)
    if joints:                              # rigid meshes outside the skeleton stay independent of it
        def under_joint(i):
            while i >= 0 and i not in joints:
                i = parent[i]
            return i >= 0
        joints += [i for i in sorted(live) if "mesh" in nodes[i] and "skin" not in nodes[i] and not under_joint(i)]
    bone_nodes = joints or sorted(live)
    order, seen = [], set()

    def add(i):
        if i in seen:
            return
        p = parent[i]
        while p >= 0 and p not in bone_set:
            p = parent[p]
        if p >= 0:
            add(p)
        seen.add(i)
        order.append(i)

    bone_set = set(bone_nodes)
    for i in bone_nodes:
        add(i)
    index = {n: k for k, n in enumerate(order)}
    bones = []
    for i in order:
        p = parent[i]
        while p >= 0 and p not in bone_set:
            p = parent[p]
        bones.append(Bone(name(i), index.get(p, -1), world[i]))

    mats = []
    for i, m in enumerate(g.list("materials")):
        pbr = m.get("pbrMetallicRoughness", {})
        f = np.array(pbr.get("baseColorFactor", [1, 1, 1, 1]), float)
        tex = etex = None

        def fetch(ref):
            if ref.get("texCoord", 0) != 0:
                warnings.append(f"material '{m.get('name', i)}' uses a second UV set, which is ignored")
            t = g.list("textures")[ref["index"]]
            if "source" not in t:
                warnings.append(f"material '{m.get('name', i)}' has an unreadable texture; using the magenta checker")
                return missing_texture()
            return g.image(t["source"], warnings)

        if "baseColorTexture" in pbr:
            tex = fetch(pbr["baseColorTexture"])
        ef = np.array(m.get("emissiveFactor", [0, 0, 0]), float)
        ef = np.clip(ef * m.get("extensions", {}).get("KHR_materials_emissive_strength", {})
                     .get("emissiveStrength", 1), 0, 1)
        if "emissiveTexture" in m and ef.any():
            etex = fetch(m["emissiveTexture"])
        for k in ("normalTexture", "occlusionTexture"):
            if k in m:
                warnings.append(f"material '{m.get('name', i)}': {k} is ignored (PBR is a later stage)")
        mats.append(Material(m.get("name") or f"material_{i}", np.r_[linear_to_srgb(f[:3]), f[3]], tex,
                             linear_to_srgb(ef) if ef.any() else None, etex,
                             {"OPAQUE": "opaque", "MASK": "cutout", "BLEND": "translucent"}[m.get("alphaMode", "OPAQUE")],
                             m.get("alphaCutoff", 0.5)))
    default_mat = len(mats)
    mats.append(Material("default", np.array([0.8, 0.8, 0.8, 1.0])))

    V, F, U, C, FM, FN, FB, names, nv = [], [], [], [], [], [], [], [], 0
    J, W = [], []
    for i in sorted(live):
        n = nodes[i]
        if "mesh" not in n:
            continue
        names.append(name(i))
        skin = g.list("skins")[n["skin"]] if "skin" in n else None
        for prim in g.list("meshes")[n["mesh"]]["primitives"]:
            mode = prim.get("mode", 4)
            if mode < 4:
                warnings.append(f"node '{name(i)}': points/lines are ignored")
                continue
            if "POSITION" not in prim["attributes"]:
                raise InputError(f"node '{name(i)}' has no positions")
            if prim.get("targets"):
                warnings.append(f"node '{name(i)}': morph targets are ignored")
            at = prim["attributes"]
            pos = g.accessor(at["POSITION"]).astype(float)
            idx = g.accessor(prim["indices"])[:, 0].astype(np.int64) if "indices" in prim else np.arange(len(pos))
            if mode == 5:
                t = np.stack([idx[:-2], idx[1:-1], idx[2:]], 1)
                t[1::2] = t[1::2][:, [1, 0, 2]]
                idx = t
            elif mode == 6:
                idx = np.stack([np.full(len(idx) - 2, idx[0]), idx[1:-1], idx[2:]], 1)
            elif len(idx) % 3:
                raise InputError(f"node '{name(i)}': index count is not a multiple of 3")
            else:
                idx = idx.reshape(-1, 3)
            if len(idx) and (idx.min() < 0 or idx.max() >= len(pos)):
                raise InputError(f"node '{name(i)}': vertex index out of range")
            hom = np.c_[pos, np.ones(len(pos))]
            if skin and "JOINTS_0" in at:
                if "JOINTS_1" in at:
                    warnings.append(f"node '{name(i)}': only the first 4 bone influences are used")
                js = np.array([world[j] for j in skin["joints"]])
                ibm = (g.accessor(skin["inverseBindMatrices"]).astype(float).reshape(-1, 4, 4).transpose(0, 2, 1)
                       if "inverseBindMatrices" in skin else np.tile(np.eye(4), (len(js), 1, 1)))
                jo = g.accessor(at["JOINTS_0"]).astype(int)
                we = g.accessor(at["WEIGHTS_0"]).astype(float)
                if jo.max(initial=0) >= len(js) or (we < 0).any() or not np.isfinite(we).all():
                    raise InputError(f"node '{name(i)}': invalid skin weights")
                s = we.sum(1, keepdims=True)
                if (s < 1e-6).any():
                    raise InputError(f"node '{name(i)}': vertices without bone weights")
                we = we / s
                pos = np.einsum("vk,vkij,vj->vi", we, (js @ ibm)[jo], hom)[:, :3]
                # a face goes to the bone with the largest summed weight over its corners
                w = np.zeros((len(idx), len(js)))
                for c in range(3):
                    for k in range(4):
                        np.add.at(w, (np.arange(len(idx)), jo[idx[:, c], k]), we[idx[:, c], k])
                fb = np.array([index[skin["joints"][j]] for j in w.argmax(1)], int)
                vj, vw = np.array([index[k] for k in skin["joints"]])[jo], we
            else:
                pos = (hom @ world[i].T)[:, :3]
                if np.linalg.det(world[i][:3, :3]) < 0:
                    idx = idx[:, ::-1]
                b = i
                while b >= 0 and b not in index:
                    b = parent[b]
                fb = np.full(len(idx), index[b])
                vj, vw = np.full((len(pos), 4), index[b]), np.tile([1.0, 0, 0, 0], (len(pos), 1))
            uv = g.accessor(at["TEXCOORD_0"]).astype(float) if "TEXCOORD_0" in at else np.zeros((len(pos), 2))
            col = np.ones((len(pos), 4))
            if "COLOR_0" in at:
                c = g.accessor(at["COLOR_0"]).astype(float)
                col[:, :c.shape[1]] = c
                col[:, :3] = linear_to_srgb(col[:, :3])
            V.append(pos)
            J.append(vj)
            W.append(vw)
            F.append(idx + nv)
            U.append(uv[idx])
            C.append(col[idx])
            FM.append(np.full(len(idx), prim.get("material", default_mat)))
            FN.append(np.full(len(idx), len(names) - 1))
            FB.append(fb)
            nv += len(pos)
    if not F:
        raise InputError("the file contains no triangles")
    clips = []
    for i, a in enumerate(g.list("animations")):
        clips.append(a.get("name") or f"clip_{i}")
    rig = animation.read_gltf(g, nodes, parent, order, name, warnings)
    rig.live = live
    return SourceMesh(np.vstack(V), np.vstack(F), np.vstack(U), np.vstack(C), np.concatenate(FM), np.concatenate(FN),
                      np.concatenate(FB), names, mats, bones, clips, warnings,
                      np.vstack(J), np.vstack(W), rig)


# ---------------------------------------------------------------- OBJ

def _load_obj(path: Path) -> SourceMesh:
    warnings, v, vt, col = [], [], [], []
    mats, mat_ix, names = [Material("default", np.array([0.8, 0.8, 0.8, 1.0]))], {"default": 0}, []
    F, T, FM, FN = [], [], [], []
    cur, node = 0, None

    def mtl(file):
        p = _inside(path.parent, file)
        if not p.is_file():
            warnings.append(f"material file '{file}' is missing")
            return
        m = None
        for line in p.read_text("utf-8", "replace").splitlines():
            k, _, rest = line.strip().partition(" ")
            rest = rest.strip()
            if k == "newmtl":
                m = Material(rest, np.array([0.8, 0.8, 0.8, 1.0]))
                mat_ix[rest] = len(mats)
                mats.append(m)
            elif m is None:
                continue
            elif k == "Kd":
                m.color[:3] = [float(x) for x in rest.split()[:3]]
            elif k == "d":
                m.color[3] = float(rest.split()[-1])
            elif k == "Ke" and any(float(x) > 0 for x in rest.split()[:3]):
                m.emissive = np.clip([float(x) for x in rest.split()[:3]], 0, 1)
            elif k == "map_Kd":
                q = _inside(path.parent, rest.split()[-1] if rest.startswith("-") else rest)
                m.color[:3] = 1
                if q.is_file():
                    m.texture = _decode_image(q.read_bytes(), rest)
                else:
                    warnings.append(f"texture '{rest}' is missing; using the magenta checker")
                    m.texture = missing_texture()

    try:
        for line in path.read_text("utf-8", "replace").splitlines():
            p = line.split()
            if not p or p[0][0] == "#":
                continue
            if p[0] == "v":
                v.append([float(x) for x in p[1:4]])
                col.append([float(x) for x in p[4:7]] if len(p) >= 7 else [1, 1, 1])
            elif p[0] == "vt":
                vt.append([float(p[1]), 1 - float(p[2]) if len(p) > 2 else 0])
            elif p[0] in "og":
                node = " ".join(p[1:]) or "object"
            elif p[0] == "mtllib":
                mtl(line.split(None, 1)[1].strip())
            elif p[0] == "usemtl":
                nm = line.split(None, 1)[1].strip()
                if nm not in mat_ix:
                    warnings.append(f"material '{nm}' is not defined")
                    mat_ix[nm] = len(mats)
                    mats.append(Material(nm, np.array([0.8, 0.8, 0.8, 1.0])))
                cur = mat_ix[nm]
            elif p[0] == "f":
                c = []
                for s in p[1:]:
                    a = (s.split("/") + ["", ""])[:2]
                    vi = int(a[0])
                    ti = int(a[1]) if a[1] else None
                    c.append((vi - 1 if vi > 0 else len(v) + vi,
                              None if ti is None else (ti - 1 if ti > 0 else len(vt) + ti)))
                nm = node or path.stem
                if nm not in names:
                    names.append(nm)
                for i in range(1, len(c) - 1):
                    tri = (c[0], c[i], c[i + 1])
                    F.append([t[0] for t in tri])
                    T.append([[0, 0] if t[1] is None else vt[t[1]] for t in tri])
                    FM.append(cur)
                    FN.append(names.index(nm))
    except (ValueError, IndexError) as e:
        raise InputError(f"broken OBJ line: {e}") from e
    if not F:
        raise InputError("the file contains no faces")
    F = np.array(F)
    if F.min() < 0 or F.max() >= len(v):
        raise InputError("OBJ vertex index out of range")
    c = np.ones((len(F), 3, 4))
    c[..., :3] = np.array(col)[F]
    return SourceMesh(np.array(v, float), F, np.array(T, float), c, np.array(FM), np.array(FN), np.zeros(len(F), int),
                      names, mats, [Bone("root", -1, np.eye(4))], [], warnings)


# ---------------------------------------------------------------- .blend

_BLEND_SCRIPT = """
import sys, bpy
src, dst = sys.argv[-2:]
bpy.ops.wm.open_mainfile(filepath=src, use_scripts=False)
bpy.ops.export_scene.gltf(filepath=dst, export_format='GLB', export_apply=True, export_yup=True)
"""


def _load_blend(path: Path) -> SourceMesh:
    with tempfile.TemporaryDirectory() as td:
        script, out = Path(td, "export_glb.py"), Path(td, "out.glb")
        script.write_text(_BLEND_SCRIPT, "utf-8")
        blender = machine.blender()
        cmd = ([blender, "--background", "--factory-startup", "--disable-autoexec", "--python", str(script), "--"]
               if blender else [sys.executable, str(script)])
        r = subprocess.run([*cmd, str(path.resolve()), str(out)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
        if not out.is_file():
            hint = "" if blender else " (no blender executable found; `pip install bpy` provides one for Python)"
            raise InputError(f"Blender could not export {path.name}{hint}: {(r.stderr or r.stdout)[-600:]}")
        return _load_gltf(out)


# ---------------------------------------------------------------- common

_AXES = {"+x": (1, 0, 0), "-x": (-1, 0, 0), "+y": (0, 1, 0), "-y": (0, -1, 0), "+z": (0, 0, 1), "-z": (0, 0, -1)}


def load(path) -> SourceMesh:
    path = Path(path)
    if not path.is_file():
        raise InputError(f"no such file: {path}")
    if path.stat().st_size > MAX_FILE_BYTES:
        raise InputError(f"{path.name} is larger than {MAX_FILE_BYTES >> 20} MiB")
    kind = path.suffix.lower()
    reader = {".glb": _load_gltf, ".gltf": _load_gltf, ".obj": _load_obj, ".blend": _load_blend}.get(kind)
    if reader is None:
        raise InputError(f"unsupported input type '{kind}' (glb, gltf, obj, blend; bbmodel only with mode: manual)")
    try:
        m = reader(path)
    except (KeyError, IndexError, TypeError) as e:
        raise InputError(f"{path.name} is malformed: {type(e).__name__} {e}") from e
    if m.joints is None:
        m.joints, m.weights = np.zeros((len(m.vertices), 4), int), np.tile([1.0, 0, 0, 0], (len(m.vertices), 1))
    if not np.isfinite(m.vertices).all():
        raise InputError("vertex positions contain NaN or infinity")
    if not np.isfinite(m.uvs).all():
        raise InputError("texture coordinates contain NaN or infinity")
    if len(m.faces) > MAX_FACES:
        raise InputError(f"{len(m.faces)} triangles is over the limit of {MAX_FACES}; decimate the prototype first")
    t = m.tri
    area = np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1) / 2
    size = float(np.ptp(m.vertices[np.unique(m.faces)], axis=0).max())
    if size <= 0:
        raise InputError("the model has no size")
    keep = area > (size * 1e-7) ** 2
    if not keep.all():
        m.warnings.append(f"{int((~keep).sum())} degenerate triangles removed")
        for k in ("faces", "uvs", "colors", "face_material", "face_node", "face_bone"):
            setattr(m, k, getattr(m, k)[keep])
        if not len(m.faces):
            raise InputError("every triangle is degenerate")
    return m


def normalise(m: SourceMesh, cfg: dict) -> dict:
    """Apply unit, axis and origin settings in place; returns what was done so it can be recorded."""
    up, fwd = np.array(_AXES[cfg["up"]], float), np.array(_AXES[cfg["forward"]], float)
    if abs(up @ fwd) > 0:
        raise ConfigError("input.up and input.forward must be perpendicular")
    # rows map source axes to ours: up -> +Y, forward -> -Z, right-handed
    r = np.stack([np.cross(fwd, up), up, -fwd])
    s = float(cfg["scale"])
    used = m.vertices[np.unique(m.faces)] @ r.T
    if cfg["target_height"]:
        h = np.ptp(used[:, 1])
        if h <= 0:
            raise ConfigError("input.target_height needs a model with height")
        s = cfg["target_height"] / h
    used = used * s
    t = np.zeros(3)
    if cfg["origin"] == "bottom_center":
        lo, hi = used.min(0), used.max(0)
        t = -np.array([(lo[0] + hi[0]) / 2, lo[1], (lo[2] + hi[2]) / 2])
    size = np.ptp(used, axis=0)
    if size.max() > cfg["max_size"]:
        raise InputError(f"the model is {size.max():.1f} blocks across, over input.max_size={cfg['max_size']}; "
                         "check input.scale")
    if size.max() < 0.01:
        raise InputError(f"the model is only {size.max():.2g} blocks across; check input.scale")
    a = np.eye(4)
    a[:3, :3], a[:3, 3] = r * s, t
    m.vertices = m.vertices @ (r * s).T + t
    for b in m.bones:
        b.matrix = a @ b.matrix
    if m.rig:
        m.rig.matrix = a
    return {"matrix": a.tolist(), "scale": s, "size": size.tolist()}
