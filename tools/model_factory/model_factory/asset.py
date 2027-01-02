"""The canonical asset: writing, reading, validating, and turning it back into triangles."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import numpy as np
from jsonschema import Draft202012Validator
from PIL import Image

from .animation import validate_clip
from .bake import FACES, face_quad
from .errors import OutputError, ValidationError
from .geometry import Box
from .mathx import quat_to_mat
from .meshpart import skin
from .render import Soup

SCHEMA_VERSION = 1


def schema(name="model"):
    here = Path(__file__).resolve()
    for p in (here.parent / f"{name}.schema.json", *(q / f"schemas/model_engine/v1/{name}.schema.json" for q in here.parents)):
        if p.is_file():
            return json.loads(p.read_text("utf-8"))
    raise ValidationError(f"{name}.schema.json was not found next to the tool or in schemas/model_engine/v1")


def num(v, digits=6):
    """Rounded plain lists, without -0.0, so files diff cleanly and repeat exactly."""
    return (np.round(np.asarray(v, float), digits) + 0.0).tolist()


def patient(do):
    """Windows refuses a file for the moment in which somebody else reads or replaces it."""
    for k in range(40):
        try:
            return do()
        except PermissionError:
            if k == 39:
                raise
            time.sleep(0.025)


def dump(path: Path, data):
    text = json.dumps(data, ensure_ascii=False, indent=1, allow_nan=False)
    # keep short number lists on one line
    text = re.sub(r"\[\s+([-\d.e+,\s]+?)\s+\]", lambda m: "[" + re.sub(r"\s+", " ", m[1]) + "]", text)
    path.write_text(text + "\n", "utf-8", newline="\n")


def safe_path(root: Path, rel: str) -> Path:
    if not re.fullmatch(r"[a-z0-9_./-]+", rel) or rel.startswith("/") or ".." in rel.split("/"):
        raise ValidationError(f"resource path is not allowed: {rel!r}")
    p = (root / rel).resolve()
    if not p.is_relative_to(root.resolve()):
        raise ValidationError(f"resource path leaves the asset: {rel!r}")
    return p


def save_png(path: Path, rgba):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(np.round(np.clip(rgba, 0, 1) * 255).astype(np.uint8)).save(path, optimize=False)


def validate(d, root: Path | None = None) -> list[str]:
    """Raises ValidationError listing every problem; returns warnings."""
    if not isinstance(d, dict):
        raise ValidationError("the model must be a JSON object")
    if d.get("schemaVersion") != SCHEMA_VERSION:
        raise ValidationError(f"unknown schemaVersion {d.get('schemaVersion')!r}; this tool reads {SCHEMA_VERSION}")
    errs = [f"{'/'.join(map(str, e.absolute_path)) or '(root)'}: {e.message[:200]}"
            for e in Draft202012Validator(schema()).iter_errors(d)]
    if errs:
        raise ValidationError("schema: " + "; ".join(errs[:10]))
    warn = []

    def ids(key):
        seen = set()
        for x in d[key]:
            if x["id"] in seen:
                errs.append(f"{key}: duplicate id '{x['id']}'")
            seen.add(x["id"])
        return seen

    def finite(v, what):
        if not np.isfinite(np.asarray(v, float)).all():
            errs.append(f"{what}: not finite")

    bones, mats, _ = ids("bones"), ids("materials"), ids("cuboids")
    ids("sockets")
    ids("meshes")
    parent = {b["id"]: b["parent"] for b in d["bones"]}
    for b, p in parent.items():
        if p is not None and p not in bones:
            errs.append(f"bone '{b}': unknown parent '{p}'")
    for b in parent:
        seen, x = set(), b
        while x is not None and x in parent:
            if x in seen:
                errs.append(f"bone '{b}': cycle in the skeleton")
                break
            seen.add(x)
            x = parent[x]
    if bones and None not in parent.values():
        errs.append("no root bone")
    for key in ("bones", "cuboids"):
        for x in d[key]:
            finite([*x["rotation"], *x.get("center", [0]), *x.get("size", [0]), *x.get("translation", [0])],
                   f"{key} '{x['id']}'")
            if abs(np.linalg.norm(x["rotation"]) - 1) > 1e-4:
                errs.append(f"{key} '{x['id']}': rotation is not a unit quaternion")
    w, h = d["textureSize"]
    used = set()
    for c in d["cuboids"]:
        for k, pool in (("bone", bones), ("material", mats), ("uvRef", d["uvs"])):
            if c[k] not in pool:
                errs.append(f"cuboid '{c['id']}': unknown {k} '{c[k]}'")
        used.add(c["uvRef"])
        if min(c["size"]) < 1e-4:
            errs.append(f"cuboid '{c['id']}': size must be positive")
    for k, faces in d["uvs"].items():
        for f, r in faces.items():
            if r is not None and not (0 <= min(r[0], r[2]) and max(r[0], r[2]) <= w
                                      and 0 <= min(r[1], r[3]) and max(r[1], r[3]) <= h):
                errs.append(f"uv '{k}.{f}' is outside the {w}x{h} texture")
    for k in d["uvs"].keys() - used:
        warn.append(f"uv '{k}' is not used")
    for s in d["sockets"]:
        if s["bone"] not in bones:
            errs.append(f"socket '{s['id']}': unknown bone '{s['bone']}'")
    for m in d["meshes"]:
        n = len(m["positions"])
        if m["bones"] and set(m["bones"]) - bones:
            errs.append(f"mesh '{m['id']}': unknown bones")
        if m["material"] not in mats:
            errs.append(f"mesh '{m['id']}': unknown material")
        ix = np.array(m["indices"], int)
        if len(ix) % 3 or (len(ix) and (ix.min() < 0 or ix.max() >= n)):
            errs.append(f"mesh '{m['id']}': invalid indices")
        if len(m["uvs"]) != n or len(m["normals"]) != n or len(m["weights"]) != n or len(m["joints"]) != n:
            errs.append(f"mesh '{m['id']}': attribute counts differ")
        else:
            count = {len(x) for k in ("weights", "joints") for x in m[k]}
            if len(count) != 1 or not 1 <= min(count) <= 4 or not m["bones"]:
                errs.append(f"mesh '{m['id']}': every vertex needs the same 1 to 4 joints and weights, and the mesh a bone")
                continue
            finite([*np.ravel(m["positions"]), *np.ravel(m["weights"])], f"mesh '{m['id']}'")
            t = np.array(m["uvs"], float)
            if (t < 0).any() or (t > [w, h]).any():
                errs.append(f"mesh '{m['id']}': uv outside the {w}x{h} texture")
            wt = np.array(m["weights"], float).reshape(n, -1)
            jo = np.array(m["joints"], int).reshape(n, -1)
            if (wt < 0).any() or (np.abs(wt.sum(1) - 1) > 1e-3).any():
                errs.append(f"mesh '{m['id']}': weights must be positive and sum to 1")
            if jo.min() < 0 or jo.max() >= max(len(m["bones"]), 1):
                errs.append(f"mesh '{m['id']}': joint index out of range")
    refs = [(m["id"], m[k]) for m in d["materials"] for k in ("baseColor", "emissive") if m.get(k)]
    refs += [("animations", p) for p in d["animations"].values()]
    for who, rel in refs:
        try:
            p = safe_path(root or Path("."), rel)
        except ValidationError as e:
            errs.append(f"{who}: {e}")
            continue
        if root is None:
            continue
        if not p.is_file():
            errs.append(f"{who}: missing file {rel}")
        elif p.suffix == ".png":
            with Image.open(p) as im:
                if list(im.size) != [w, h]:
                    errs.append(f"{who}: {rel} is {im.size}, expected {w}x{h}")
    last = float("inf")
    for x in d.get("lods", []):
        if x["pixels"] >= last:
            errs.append("lods: pixels must get smaller")
        last = x["pixels"]
        if root is not None:
            try:
                low = read(safe_path(root, x["model"]))
                if low.get("lods") or low.get("bones") != d["bones"]:
                    errs.append(f"lod '{x['model']}': needs exactly the bones of the full model and no levels of its own")
                warn += [f"lod '{x['model']}': {w}" for w in validate(low, root / x["model"])]
            except ValidationError as e:
                errs.append(f"lod '{x['model']}': {e}")
    if root is not None and not errs:
        for name in d["animations"]:
            try:
                clip = read_clip(d, root, name)
            except ValidationError as e:
                errs.append(str(e))
                continue
            errs += validate_clip(name, clip, bones)
    if errs:
        raise ValidationError("; ".join(errs[:20]) + (f" ... {len(errs)} problems" if len(errs) > 20 else ""))
    return warn


def read(root) -> dict:
    p = Path(root) / "model.json"
    try:
        return json.loads(p.read_text("utf-8"))
    except OSError as e:
        raise ValidationError(f"cannot read {p}: {e.strerror}") from e
    except ValueError as e:
        raise ValidationError(f"{p} is not valid JSON: {e}") from e


def read_clip(d, root, name) -> dict:
    """One clip, checked against its schema."""
    if name not in d["animations"]:
        raise ValidationError(f"no clip '{name}' (there are: {', '.join(d['animations']) or 'none'})")
    p = safe_path(Path(root), d["animations"][name])
    try:
        c = json.loads(p.read_text("utf-8"))
    except OSError as e:
        raise ValidationError(f"cannot read {p}: {e.strerror}") from e
    except ValueError as e:
        raise ValidationError(f"{p} is not valid JSON: {e}") from e
    errs = [f"{'/'.join(map(str, e.absolute_path)) or '(root)'}: {e.message[:200]}"
            for e in Draft202012Validator(schema("animation")).iter_errors(c)]
    if errs:
        raise ValidationError(f"clip '{name}': " + "; ".join(errs[:10]))
    return c


HIDDEN = 0.001                              # size of a bone that is there only in some motions


def shown(d):
    """The asset with its hidden bones in full size."""
    if not any(max(b["scale"]) <= 2 * HIDDEN for b in d["bones"]):
        return d
    return {**d, "bones": [{**b, "scale": [1.0] * 3} if max(b["scale"]) <= 2 * HIDDEN else b for b in d["bones"]]}


def hide(d, names):
    """The asset with these bones, and all they carry, shrunk to nothing at rest."""
    return {**d, "bones": [{**b, "scale": [HIDDEN] * 3} if b["id"] in names else b for b in d["bones"]]}


def bone_matrices(d, pose=None):
    """Model-space matrices at rest, or for {bone: (translation, rotation, scale)}."""
    by, out = {b["id"]: b for b in d["bones"]}, {}

    def solve(i):
        if i not in out:
            b = by[i]
            t, r, s = pose[i] if pose else (b["translation"], b["rotation"], b["scale"])
            m = np.eye(4)
            m[:3, :3] = quat_to_mat(r) * np.array(s, float)
            m[:3, 3] = t
            out[i] = m if b["parent"] is None else solve(b["parent"]) @ m
        return out[i]

    for i in by:
        solve(i)
    return out


def boxes(d, pose=None):
    """Cuboids in model space."""
    m = bone_matrices(d, pose)
    return [Box(m[c["bone"]][:3, :3] @ c["center"] + m[c["bone"]][:3, 3], np.array(c["size"], float),
                m[c["bone"]][:3, :3] @ quat_to_mat(c["rotation"])) for c in d["cuboids"]]


def soup(d, root, pose=None) -> Soup:
    """Textured triangles of the asset, for previews and measurements."""
    base = {m["id"]: m for m in d["materials"]}
    imgs = {}

    def img(rel):
        if rel not in imgs:
            imgs[rel] = np.asarray(Image.open(safe_path(Path(root), rel)).convert("RGBA")) / 255.0
        return imgs[rel]

    tri, uv, mat, lab = [], [], [], []
    names = list(base)
    for n, (c, b) in enumerate(zip(d["cuboids"], boxes(d, pose))):
        for f in FACES:
            r = d["uvs"][c["uvRef"]].get(f)
            if r is None:
                continue
            q = face_quad(b, f)
            u = np.array([[r[0], r[1]], [r[0], r[3]], [r[2], r[3]], [r[2], r[1]]], float)
            for t in ((0, 1, 2), (0, 2, 3)):
                tri.append(q[list(t)])
                uv.append(u[list(t)])
                mat.append(names.index(c["material"]))
                lab.append(n)
    if d["meshes"]:
        now, rest = bone_matrices(d, pose), bone_matrices(d)
        for n, m in enumerate(d["meshes"]):
            ix = np.array(m["indices"], int).reshape(-1, 3)
            tri += list(skin(d, m, pose, now, rest)[ix])
            uv += list(np.array(m["uvs"], float)[ix])
            mat += [names.index(m["material"])] * len(ix)
            lab += [len(d["cuboids"]) + n] * len(ix)
    if not tri:
        raise ValidationError("the asset has no visible faces")
    tri, uv, mat = np.array(tri), np.array(uv), np.array(mat)
    w, h = d["textureSize"]

    def shade(face, bary):
        p = np.einsum("ij,ijk->ik", bary, uv[face])
        x, y = np.floor(p[:, 0]).astype(int).clip(0, w - 1), np.floor(p[:, 1]).astype(int).clip(0, h - 1)
        rgba, glow = np.zeros((len(face), 4)), np.zeros((len(face), 3))
        for k, name in enumerate(names):
            s = mat[face] == k
            if s.any():
                m = base[name]
                rgba[s] = img(m["baseColor"])[y[s], x[s]]
                if m["alphaMode"] == "opaque":
                    rgba[s, 3] = 1
                if m.get("emissive"):
                    glow[s] = img(m["emissive"])[y[s], x[s], :3]
        return rgba, glow

    return Soup(tri, shade, np.array(lab))


def made_here(folder: Path) -> bool:
    try:
        return json.loads((folder / "manifest.json").read_text("utf-8")).get("tool") == "model_factory"
    except (OSError, ValueError):
        return False


def prepare_output(out: Path, force: bool):
    """Only ever writes into a new, empty, or previously generated directory."""
    out = Path(out)
    if out.exists():
        if not out.is_dir():
            raise OutputError(f"{out} exists and is not a directory")
        if any(out.iterdir()):
            if not (out / "manifest.json").is_file():
                raise OutputError(f"{out} is not empty and was not made by this tool; choose another directory")
            if not force:
                raise OutputError(f"{out} already holds a converted asset; pass --force to replace it")
    try:
        out.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise OutputError(f"cannot create {out}: {e}") from e
    return out
