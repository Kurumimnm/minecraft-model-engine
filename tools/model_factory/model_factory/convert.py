"""The conversion pipeline: prototype -> parts -> regions -> cuboids -> texture -> canonical asset."""
from __future__ import annotations

import copy
import fnmatch
import hashlib
import logging
import platform
import re
import shutil
from functools import cached_property
from pathlib import Path

import numpy as np
import yaml
from PIL import Image

from . import __version__, animate, animation, asset, bbmodel, edit, evaluate, exact, fit, machine, meshpart, plan, rig, skeleton, source
from . import config as conf
from . import geometry as geo
from .bake import FACES, bake, face_quad
from .errors import ConfigError, InputError
from .mathx import mat_to_quat, srgb_to_lab
from .measure import part_metrics, view_metrics
from .render import Frame, Soup
from .shading import sample

log = logging.getLogger("model_factory")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while b := f.read(1 << 20):
            h.update(b)
    return h.hexdigest()


def rng_seed(seed, *names):
    return int.from_bytes(hashlib.sha256("/".join((str(seed), *map(str, names))).encode()).digest()[:4], "little")


class Prototype:
    """Source mesh with connectivity; components that are inside out are flipped."""

    def __init__(self, path, cfg):
        self.mesh = m = source.load(path)
        self.normalised = source.normalise(m, cfg["input"])
        self.component, self.closed = geo.components(m.vertices, m.faces)
        if not self.closed.all():
            open_ = np.flatnonzero(~self.closed[self.component])
            flip = open_[geo.orient(m.vertices, m.faces[open_])]
            if len(flip):
                m.faces[flip] = m.faces[flip][:, ::-1]
                m.uvs[flip], m.colors[flip] = m.uvs[flip][:, ::-1], m.colors[flip][:, ::-1]
                m.warnings.append(f"{len(flip)} faces looked the wrong way and were turned")
                self.component, self.closed = geo.components(m.vertices, m.faces)
        for c in np.flatnonzero(self.closed):
            s = self.component == c
            if geo.signed_volume(m.tri[s]) < 0:
                m.faces[s] = m.faces[s][:, ::-1]
                m.uvs[s], m.colors[s] = m.uvs[s][:, ::-1], m.colors[s][:, ::-1]
                m.warnings.append(f"component {c} was inside out; flipped")
        self.tri = m.tri
        self.sheet = np.zeros(len(m.faces), bool)
        for c in np.flatnonzero(~self.closed):
            s = self.component == c
            self.sheet[s] = geo.sheet_faces(self.tri[s], False)
        if cfg["rig"]:
            skeleton.attach(self, cfg["rig"], [n for p in cfg["parts"] if p["strategy"] == "exact" for n in p["match"].get("nodes", [])])
            self.__dict__.pop("occupancy", None)
            self.tri = m.tri
        if cfg["joints"]["regroup"]:
            n = rig.regroup(self)
            if n:
                m.warnings.append(f"{n} faces follow the bone of their surroundings, because the clips would tear them off")

    @cached_property
    def welded(self):
        v = self.mesh.vertices
        return geo.weld(v, self.mesh.faces, max(float(np.ptp(self.tri, (0, 1)).max()) * 1e-6, 1e-9))

    @cached_property
    def occupancy(self):
        """(solid cells of the whole model, lower corner, cell size)"""
        return plan.occupancy(self)

    @cached_property
    def thickness(self):
        """(diameter of the body around every face, precision)"""
        return plan.thickness(self)

    @cached_property
    def details(self):
        return plan.details(self)

    @cached_property
    def detail_index(self):
        """Per face: number of its detail, or -1."""
        d = np.full(len(self.mesh.faces), -1)
        for i, x in enumerate(self.details):
            d[x["faces"]] = i
        return d

    @cached_property
    def detail(self):
        """Per face: belongs to a thin bit such as a horn, a claw or a trim."""
        return self.detail_index >= 0

    def soup(self):
        return Soup(self.tri, lambda f, b: sample(self.mesh, f, b))


def inspect(path, cfg, picture=None):
    p = Prototype(path, cfg)
    m = p.mesh
    parts, face_part = conf.assign_parts(p, cfg)
    if picture:
        plan.picture(p, parts, face_part).save(picture)
    lo, hi = p.tri.min((0, 1)), p.tri.max((0, 1))
    comps = []
    for c in range(len(p.closed)):
        s = p.component == c
        t = p.tri[s]
        comps.append({"id": c, "triangles": int(s.sum()), "closed": bool(p.closed[c]),
                      "nodes": sorted({m.node_names[i] for i in np.unique(m.face_node[s])}),
                      "materials": sorted({m.materials[i].name for i in np.unique(m.face_material[s])}),
                      "bones": sorted({m.bones[i].name for i in np.unique(m.face_bone[s])}),
                      "min": asset.num(t.min((0, 1)), 4), "max": asset.num(t.max((0, 1)), 4)})
    return {"file": Path(path).name, "sha256": sha256(path), "triangles": len(m.faces),
            "bounds_blocks": {"min": asset.num(lo, 4), "max": asset.num(hi, 4), "size": asset.num(hi - lo, 4)},
            "bones": [{"id": b.name, "parent": m.bones[b.parent].name if b.parent >= 0 else None} for b in m.bones],
            "materials": [{"id": x.name, "texture": None if x.texture is None else list(x.texture.shape[1::-1]),
                           "alphaMode": x.alpha_mode, "emissive": x.emissive is not None} for x in m.materials
                          if (m.face_material == m.materials.index(x)).any()],
            "clips": m.clips, "components": comps,
            "parts": [{"id": q["id"], "match": q["match"], "settings": q["overrides"],
                       "triangles": int((face_part == i).sum()),
                       "min": asset.num(p.tri[face_part == i].min((0, 1)), 3),
                       "max": asset.num(p.tri[face_part == i].max((0, 1)), 3)}
                      for i, q in enumerate(parts)],
            "warnings": m.warnings}


# ---------------------------------------------------------------- fitting

class Label:
    """Faces of one part on one bone. Cuboids never cross a label, so joints stay cut."""

    def __init__(self, proto: Prototype, part, bone, faces, density):
        self.part, self.bone, self.faces = part, bone, faces
        self.tri = proto.tri[faces]
        self.surface = geo.Surface(self.tri, 0.5 / density, 400_000)
        self.comps = [int(c) for c in np.unique(proto.component[faces])]
        self.proto = proto
        self.cut: dict = {}                 # component -> its first occupancy, where only a piece of it is ours

    def color(self, p):
        f, _, b, _ = self.surface.nearest(p, k=4)
        return srgb_to_lab(sample(self.proto.mesh, self.faces[f], b)[0][:, :3])


def is_symmetric(tri, tol):
    s = geo.Surface(tri, tol)
    d, _ = s.tree.query(s.points * [-1, 1, 1])
    return bool(np.quantile(d, 0.98) <= tol * 1.6)


def fit_label(lb: Label, part, allow_oriented, seed, notes, fineness=1.0):
    """All cuboids of a label: [(box, info)]."""
    pr, out, infos = lb.proto, [], []
    comp_of = pr.component[lb.faces]
    sym = False
    if part["symmetry"] == "x":
        sym = is_symmetric(pr.tri[lb.siblings], part["resolution"] * 0.35)
        if not sym:
            notes.add(f"part '{part['id']}' is not mirror symmetric about x=0; symmetry was not applied")

    centre = {c: lb.tri[comp_of == c].mean((0, 1)) for c in lb.comps}
    done = {}
    # +x side first so its result can be mirrored onto the other side
    for c in sorted(lb.comps, key=lambda k: (-round(centre[k][0], 5), k)):
        tri = lb.tri[comp_of == c]
        thin = pr.sheet[lb.faces][comp_of == c]
        whole = pr.tri[pr.component == c]
        cut = len(whole) != len(tri)
        lo, hi = tri.min((0, 1)), tri.max((0, 1))
        twin = None
        if sym:
            for k, (l2, h2, _) in done.items():
                if np.allclose([lo[0], *lo[1:]], [-h2[0], *l2[1:]], atol=part["resolution"] * 0.35) and \
                        np.allclose([hi[0], *hi[1:]], [-l2[0], *h2[1:]], atol=part["resolution"] * 0.35):
                    twin = k
        if twin is not None:
            boxes = [b.mirrored_x() for b in done[twin][2]]
            infos.append({"component": c, "strategy": f"mirror of {twin}", "cuboids": len(boxes)})
            out += boxes
            continue
        keep = None
        if cut:                             # give every point to the label of the nearest face
            full = pr.component == c
            mine = np.isin(np.flatnonzero(full), lb.faces)
            surf = geo.Surface(whole, part["resolution"] / 2, 200_000)

            def keep(p, surf=surf, mine=mine):
                return mine[surf.nearest(p, k=6)[0]]
        half = sym and abs(lo[0] + hi[0]) < part["resolution"] * 0.35 and hi[0] > 0
        region = None
        if half:
            region = fit.build_region(whole, tri, keep, bool(pr.closed[c]), part, lb.color, True, thin)
            if region is None:
                notes.add(f"part '{part['id']}': a piece on the mirror plane was fitted without symmetry")
                half = False
            elif region.solid.mean() >= 0.985:
                half, region = False, None
        if region is None:
            region = fit.build_region(whole, tri, keep, bool(pr.closed[c]), part, lb.color,
                                      sheets=thin)
        if region is None:
            notes.add(f"part '{part['id']}': component {c} is too thin to sample and was skipped")
            continue
        if cut and c not in lb.cut:
            full = region if not half else fit.build_region(whole, tri, keep, bool(pr.closed[c]), part, lb.color,
                                                            sheets=thin)
            if full is not None:
                lb.cut[c] = full
        boxes, info = fit.fit_region(region, part, allow_oriented, rng_seed(seed, part["id"], lb.bone, c), fineness)
        if half:
            res = []
            for b in boxes:
                near = b.center[0] - b.size[0] / 2
                if np.allclose(b.rot[:, 0], [1, 0, 0]) and near < max(part["resolution"] * 0.35, 1e-6):
                    res.append(geo.Box(b.center * [0, 1, 1], b.size * [0, 1, 1] + [b.size[0] + 2 * max(near, 0) + b.size[0], 0, 0],
                                       b.rot))
                else:
                    res += [b, b.mirrored_x()]
            boxes, info = res, {**info, "cuboids": len(res), "mirrored": True}
        for b in boxes:                     # a sliver cut off by a joint can be flat
            b.size = np.maximum(b.size, min(part["thickness"], part["resolution"]) / 4)
        info["component"] = c
        info["sheet"] = region.sheet
        infos.append(info)
        done[c] = (lo, hi, boxes)
        out += boxes
    return out, infos


def box_tris(boxes):
    q = np.array([face_quad(b, f) for b in boxes for f in FACES])
    return q[:, [[0, 1, 2], [0, 2, 3]]].reshape(-1, 3, 3)


def _worth(t, fine=1.0):
    """Closeness minus a price for pieces: refinement must not trade a clean shape for a pile of chips."""
    m = t["metrics"]
    return - 0.05 / fine * np.log2(t["count"]) - 0.15 * max(np.log2(t["count"] / t["room"]), 0) + m["min_iou"] + m["mean_iou"] - 0.25 * min(m["surface_p95_cells"] / fine, 4) * 0.1 - 2 * m["lost_surface"]


def fit_part(labels, part, cfg, notes):
    """Fit a part; if it misses the thresholds, try other settings and keep whatever measures best."""
    oriented = cfg["mode"] != "rigid_cuboid"
    q = cfg["quality"]
    fine = q["fineness"]
    base_res = part["resolution"]
    pr = labels[0].proto
    src = np.vstack([l.tri for l in labels])
    surf = geo.Surface(src, base_res / 3, 60_000)
    truth: list = []

    def reference():
        """(triangles, frame, surface with cuts closed). Sheets count with the thickness they are meant to get; a
        body that a bone or a detail cuts off is compared as the solid piece it is, not as an open shell."""
        if not truth:
            tris = []
            for l in labels:
                comp = pr.component[l.faces]
                for c in l.comps:
                    s = comp == c
                    t, thin = l.tri[s], pr.sheet[l.faces][s]
                    if c in l.cut:
                        r = l.cut[c]
                        tris.append(geo.grid_shell(r.solid, r.lo, r.cell, r.rot))
                    else:
                        tris.append(t)
                        if thin.any():
                            tris.append(geo.thicken(t[thin], part["thickness"]))
            t = np.vstack(tris)
            truth.append((t, Frame.around(t.reshape(-1, 3)),        # the part fills the picture, however small it is
                          geo.Surface(t, base_res / 3, 90_000) if any(l.cut for l in labels) else surf))
        return truth[0]

    def attempt(p):
        fitted, info = [], []
        for l in labels:
            b, i = fit_label(l, p, oriented, cfg["seed"], notes, fine)
            fitted.append(b)
            info += [{"bone": l.bone, **x} for x in i]
        every = [b for f in fitted for b in f]
        if not every:
            # smaller than the grid can see: its bounds are all that can be said about it, and it must not stop the rest
            least = min(p["thickness"], p["resolution"]) / 4
            for l, b in zip(labels, fitted):
                lo, hi = l.tri.min((0, 1)), l.tri.max((0, 1))
                b.append(geo.Box((lo + hi) / 2, hi - lo + 2 * least, np.eye(3)))
                info.append({"bone": l.bone, "strategy": "bounds", "cuboids": 1})
            every = [b for f in fitted for b in f]
            notes.add(f"part '{p['id']}' is too small for its resolution; its bounds stand in for it")
        source, frame, whole = reference()
        m = part_metrics(source, surf, every, box_tris(every), frame, 320, base_res, whole)
        return {"set": p, "fitted": fitted, "info": info, "metrics": m, "count": len(every),
                "room": 1.5 * part["max_cuboids"] * len(info)}

    def ok(m):
        return (m["min_iou"] >= q["min_part_iou"] and m["surface_p95_cells"] <= q["max_surface_error"] * fine
                and m["lost_surface"] <= (0.009 if part["protect"] else 0.02))

    best = attempt(part)
    history = [{"change": "initial", "cuboids": best["count"], **best["metrics"]}]
    step = 0
    while not ok(best["metrics"]) and step < q["refine_steps"]:
        step += 1
        s = best["set"]
        ideas = [("resolution", {"resolution": s["resolution"] * 0.7, "max_cuboids": int(s["max_cuboids"] * 1.5)})]
        if oriented and s["strategy"] == "auto":
            ideas += [("strategy oriented", {"strategy": "oriented", "cuboid_cost": s["cuboid_cost"] * 0.5}),
                      ("strategy voxel", {"strategy": "voxel"})]
        elif oriented and s["strategy"] == "oriented":
            ideas.append(("cuboid_cost", {"cuboid_cost": s["cuboid_cost"] * 0.5,
                                         "max_cuboids": int(s["max_cuboids"] * 1.5)}))
        found = None
        for name, change in ideas:
            try:
                t = attempt({**s, **change})
            except InputError as e:
                history.append({"change": name, "error": str(e)})
                continue
            history.append({"change": name, **change, "cuboids": t["count"], **t["metrics"]})
            if _worth(t, fine) > _worth(found or best, fine) + 0.004:
                found = t
        if found is None:
            break
        best = found
    best["ok"], best["history"] = ok(best["metrics"]), history
    return best


# ---------------------------------------------------------------- the whole conversion

def bone_names(mesh):
    names, seen = [], set()
    for b in mesh.bones:
        n, k = conf.slug(b.name), 2
        base = n
        while n in seen:
            n, k = f"{base}_{k}", k + 1
        seen.add(n)
        names.append(n)
    return names


def _bones(mesh, used):
    """Canonical bones. Scale and shear are already in the geometry, so rest poses keep only turn and place."""
    names = bone_names(mesh)
    seen, need = set(names), set()
    for b in used:
        while b >= 0:
            need.add(b)
            b = mesh.bones[b].parent
    rigid = {}
    for i in need:
        m = np.eye(4)
        u, _, vt = np.linalg.svd(mesh.bones[i].matrix[:3, :3])
        r = u @ vt
        if np.linalg.det(r) < 0:
            r = u @ np.diag([1, 1, -1]) @ vt
        m[:3, :3], m[:3, 3] = r, mesh.bones[i].matrix[:3, 3]
        rigid[i] = m
    roots = [i for i in need if mesh.bones[i].parent < 0]
    out = []
    wrap = len(roots) != 1
    if wrap:
        top = "root"
        while top in seen:
            top += "_"
        out.append({"id": top, "parent": None, "translation": [0.0] * 3, "rotation": [0.0, 0.0, 0.0, 1.0],
                    "scale": [1.0] * 3})
    for i in sorted(need, key=lambda k: (depth(mesh, k), k)):
        p = mesh.bones[i].parent
        m = (np.linalg.inv(rigid[p]) if p >= 0 else np.eye(4)) @ rigid[i]
        out.append({"id": names[i], "parent": names[p] if p >= 0 else (top if wrap else None),
                    "translation": asset.num(m[:3, 3]), "rotation": asset.num(mat_to_quat(m[:3, :3]), 9),
                    "scale": [1.0] * 3})
    # recompute from the rounded values so cuboids land exactly where the file says
    world = asset.bone_matrices({"bones": out})
    return out, {i: (names[i], world[names[i]]) for i in need}


def _sockets(mesh, cfg):
    """[(id, bone index, model-space frame)] of source nodes that are attachment points."""
    rig, out, seen = mesh.rig, [], set()
    if not rig:
        return out
    index = {n: i for i, n in enumerate(rig.bone_nodes)}
    a = rig.matrix
    for n in sorted(rig.live):
        if not any(fnmatch.fnmatchcase(rig.names[n], p) for p in cfg["sockets"]):
            continue
        b, moving = n, False
        while b >= 0 and b not in index:
            moving |= any(b in tracks for _, tracks in rig.clips)
            b = rig.parent[b]
        name = re.sub(r"^socket_", "", conf.slug(rig.names[n]))
        if b < 0 or name in seen:
            mesh.warnings.append(f"socket '{rig.names[n]}' " + ("has no bone" if b < 0 else "exists twice")
                                 + " and was left out")
            continue
        if moving:
            mesh.warnings.append(f"socket '{rig.names[n]}' moves by itself in a clip; only its bone's motion is kept")
        seen.add(name)
        # turned like the node, but an unturned node looks where the model looks
        m = a @ rig.world(n) @ np.linalg.inv(a)
        u, _, vt = np.linalg.svd(m[:3, :3])
        f = np.eye(4)
        f[:3, :3], f[:3, 3] = u @ vt, (a @ rig.world(n))[:3, 3]
        out.append((name, index[b], f))
    return out


def _clips(mesh, bones, where, cfg):
    if not mesh.rig:
        return {}, {}
    source = {name: i for i, (name, _) in where.items()}
    canon = {b["id"]: (source.get(b["id"]), b["parent"]) for b in bones}
    set_ = cfg["animations"]
    clips, report = animation.convert_clips(mesh.rig, canon, asset.bone_matrices({"bones": bones}), set_, conf.slug,
                                            mesh.warnings)
    for e in set_["events"]:
        hit = [k for k, r in report.items() if r["source"] == e["clip"]]
        if not hit or e["time"] > clips[hit[0]]["duration"]:
            raise ConfigError(f"event '{e['name']}': clip '{e['clip']}' does not exist or is shorter than {e['time']} s")
        clips[hit[0]]["events"].append({"time": e["time"], "name": e["name"]})
    for c in clips.values():
        c["events"].sort(key=lambda e: e["time"])
    return clips, report


def _motions(d, cfg, clips, moved, notes):
    """Clips made for the skeleton. A clip the model brings itself is somebody's work and stays."""
    body = animate.Body(d, cfg["animate"].get("limbs") if isinstance(cfg["animate"], dict) else None)
    spec = animate.suggest(body) if cfg["animate"] == "auto" else cfg["animate"]
    made, infos, more = animate.bake(d, spec, cfg["motion"], (cfg["animations"]["position_tolerance"], cfg["animations"]["rotation_tolerance"]))
    notes.update(more)
    for k, c in made.items():
        if k in clips:
            notes.add(f"clip '{k}' comes from the model itself; the one of the motion file is not used")
            if abs(clips[k]["duration"] - c["duration"]) < 0.02:       # what Blender does not hand over
                clips[k]["loop"] = moved[k]["loop"] = c["loop"]
                clips[k]["events"] = clips[k]["events"] or [{**e, "time": min(e["time"], clips[k]["duration"])} for e in c["events"]]
            continue
        clips[k] = c
        moved[k] = {**animate.entry(c, infos[k]), "ground": animate.problems(infos[k], body.leg)}


def depth(mesh, i):
    n = 0
    while mesh.bones[i].parent >= 0:
        i, n = mesh.bones[i].parent, n + 1
    return n


def convert(path, cfg, out, force=False, jobs=1, painter=None):
    """painter(items) may give cuboids their texels (`images`, see exact.py) before the surface of the source is looked at."""
    path = Path(path)
    if not path.is_file():
        raise InputError(f"no such file: {path}")
    out = Path(out)
    if path.resolve().is_relative_to(out.resolve()):
        raise asset.OutputError("the source file is inside the output directory; keep originals elsewhere")
    if cfg["manual"]["asset"] is not None and Path(cfg["manual"]["asset"]).resolve() == out.resolve():
        raise asset.OutputError("the output would replace the corrected asset named in manual.asset; choose another folder")
    asset.prepare_output(out, force)
    if cfg["mode"] == "manual":
        return _manual(path, cfg, out)
    if path.suffix.lower() == ".bbmodel":
        raise ConfigError("bbmodel input needs mode: manual, which keeps the model as it was built")
    if cfg["mode"] == "rigid_cuboid":
        for p in cfg["parts"]:
            if "resolution" in p["overrides"] or p["strategy"] in ("oriented", "exact"):
                raise ConfigError(f"part '{p['id']}': per-part resolution and the strategies 'oriented' and 'exact' need "
                                  "mode: detailed_cuboid")
        if cfg["defaults"]["strategy"] in ("oriented", "exact"):
            raise ConfigError(f"strategy '{cfg['defaults']['strategy']}' needs mode: detailed_cuboid")
    for old in sorted(out.glob("lod[0-9]")):                  # levels of an earlier conversion
        if asset.made_here(old):
            shutil.rmtree(old)
    d, used = _build(path, cfg, jobs=jobs, painter=painter)
    lods = []
    for n, lod in enumerate(cfg["lods"], 1):
        folder = out / f"lod{n}"
        asset.prepare_output(folder, force)
        log.info("level of detail %d", n)
        coarse, _ = _build(path, conf.coarser(cfg, lod, n), used, jobs, painter)
        man = _write(folder, **coarse, jobs=jobs)
        lods.append({"level": n, **lod, "status": man["status"], "reasons": man["reasons"], "counts": man["counts"]})
        d["d"].setdefault("lods", []).append({"model": f"lod{n}", "pixels": lod["pixels"]})
    return _write(out, **d, lods=lods, jobs=jobs)


def _twin(r, part, mine, mesh, flip):
    """The other side of a mirrored pair: the same cuboids mirrored, on the bones of this side."""
    own = np.unique(mesh.face_bone[mine])
    fitted = []
    for bone, boxes in r["fitted"]:
        there = [b.mirrored_x() for b in boxes]
        fitted.append((flip.get(bone, bone) if flip.get(bone, bone) in own else int(own[0]), there))
    return {**r, "fitted": fitted, "set": {**r["set"], **{k: part[k] for k in ("mirror", "density")}},
            "history": [{"change": f"mirrored from {part['mirror']}"}]}


def _mirror_bones(mesh):
    """bone -> the bone at the mirrored place, where there is one."""
    at = np.array([b.matrix[:3, 3] for b in mesh.bones])
    size = max(float(np.ptp(at, 0).max()), 1e-6)
    d = np.linalg.norm(at[:, None] * [-1, 1, 1] - at[None], axis=2)
    return {i: int(k) for i, k in enumerate(d.argmin(1)) if d[i, k] < size * 0.02}


def _keep_job(proto, part, mine, cfg):
    """strategy: exact. The boxes of the part, and how they compare with the source they were read from."""
    density = part["density"] or cfg["texture"]["density"]
    found = exact.read(proto, part, mine, density)
    boxes, tri = [b for _, b, _ in found], proto.tri[mine]
    m = part_metrics(tri, geo.Surface(tri, part["resolution"] / 3, 20_000), boxes, box_tris(boxes),
                     Frame.around(tri.reshape(-1, 3)), 320, part["resolution"])
    return {"set": part, "fitted": [(b, [x]) for b, x, _ in found], "images": [i for *_, i in found], "info": [],
            "metrics": m, "count": len(boxes), "ok": m["min_iou"] >= 0.98, "history": [{"change": "kept exactly"}]}, set()


def _fit_job(proto, part, mine, cfg):
    if part["strategy"] == "exact":
        return _keep_job(proto, part, mine, cfg)
    m, notes = proto.mesh, set()
    labels = [Label(proto, part, int(b), mine[m.face_bone[mine] == b], part["density"] or cfg["texture"]["density"])
              for b in np.unique(m.face_bone[mine])]
    for l in labels:
        l.siblings = mine
    r = fit_part(labels, part, cfg, notes)
    r["fitted"] = [(l.bone, boxes) for l, boxes in zip(labels, r["fitted"])]
    return r, notes


def _part_job(i, proto, parts, face_part, cfg):
    return _fit_job(proto, parts[i], np.flatnonzero(face_part == i), cfg)


def _motion_job(k, d, clips, limits):
    return animation.check_motion(d, clips[k], limits=limits)


def _fit_all(proto, parts, face_part, cfg, which, jobs):
    """(part number, result) in order. Every part has its own seed, so the number of processes changes nothing."""
    number = {parts[i]["id"]: i for i in which}
    for i in which:
        if parts[i]["mirror"]:
            k = number.get(parts[i]["mirror"])
            if k is None or parts[k]["mirror"]:
                raise ConfigError(f"part '{parts[i]['id']}': mirror must name another part that is not mirrored itself")
    first = [i for i in which if not parts[i]["mirror"]]
    done = machine.spread(_part_job, first, jobs if len(first) > 3 else 1, proto, parts, face_part, cfg)
    flip = _mirror_bones(proto.mesh)
    for i in which:
        if parts[i]["mirror"]:
            r = _twin(done[number[parts[i]["mirror"]]][0], parts[i], np.flatnonzero(face_part == i), proto.mesh, flip)
            yield i, (r, set())
        else:
            yield i, done[i]


def _joint_cores(proto, items, face_part, solid, cfg):
    """A cuboid hidden inside each place where a body runs across two bones. It turns with the child and keeps the
    joint filled when the limb bends away from its neighbour. At rest it must not be visible anywhere."""
    m, out = proto.mesh, []
    use = np.isin(face_part, solid)
    have = {i["bone"]: i for i in items if "images" not in i}       # exact cuboids have no surface to colour a new one from
    boxes = [i["box"] for i in items]
    size = float(np.ptp(proto.tri, (0, 1)).max())
    body, lo, cell = proto.occupancy
    grid = np.stack(np.meshgrid(*[np.linspace(-0.5, 0.5, 5)] * 3, indexing="ij"), -1).reshape(-1, 3)

    def hidden(box):
        p = box.center + (grid * box.size) @ box.rot.T
        i = np.floor((p - lo) / cell).astype(int)
        inside = ((i >= 0) & (i < body.shape)).all(1)
        inside[inside] = body[tuple(i[inside].T)]
        for b in boxes:
            inside |= b.contains(p, size * 0.002)
        return inside.mean() >= 0.97

    def put(c, r, ext, b):
        for scale in (0.7, 0.6, 0.5, 0.4):
            wide = ext * scale
            box = geo.Box(c, np.r_[min(wide) * 0.8, wide], r)
            if hidden(box):
                out.append({**have[b], "id": f"joint_{len(out) + 1:02d}", "part": "joint", "box": box})
                return True
        return False

    for b in sorted(have):
        p = m.bones[b].parent
        while p >= 0 and p not in have:
            p = m.bones[p].parent
        if p < 0:
            continue
        done = False
        for c, r, ext in geo.rings(proto.welded, proto.tri, use & (m.face_bone == b), use & (m.face_bone == p)):
            if ext[1] < 0.3 * ext[2] or ext[1] < size * 0.012:      # a sheet runs across, not a limb
                continue
            done |= put(c, r, ext[1:], b)
        if not done:                        # separate shells, such as a boot over a shin: fill around the pivot
            here = np.flatnonzero(use & (m.face_bone == b))
            at = m.bones[b].matrix[:3, 3]
            near = here[np.linalg.norm(proto.tri[here].mean(1) - at, axis=1).argmin()]
            wide = float(proto.thickness[0][near])
            if np.linalg.norm(proto.tri[near].mean(0) - at) < 1.5 * wide:
                u, _, vt = np.linalg.svd(m.bones[b].matrix[:3, :3])
                r = u @ vt
                put(at, r if np.linalg.det(r) > 0 else np.eye(3), np.array([wide, wide]), b)
    return out


def _build(path, cfg, also=frozenset(), jobs=1, painter=None):
    """Everything for _write, and the source bones in use. Levels of detail keep the bones of the full model."""
    proto = Prototype(path, cfg)
    m = proto.mesh
    parts, face_part = conf.assign_parts(proto, cfg)
    frame = Frame.around(proto.tri.reshape(-1, 3))
    notes: set[str] = set()
    items, report, soft = [], [], []
    kept = edit.kept(cfg)                   # parts and clips corrected by hand
    solid = [i for i, p in enumerate(parts) if not p["mesh"] and p["id"] not in kept.parts]
    parts = [{**p, "mirror": None} if p["mirror"] in kept.parts else p for p in parts]
    every = np.flatnonzero(np.isin(face_part, solid))
    around = every, geo.Faces(proto.tri[every])
    wide = {}                               # bone -> surface of everything on it, for the visible-colour lookup
    for i, (r, more) in _fit_all(proto, parts, face_part, cfg, solid, jobs):
        part, mine = parts[i], np.flatnonzero(face_part == i)
        notes.update(more)
        n = 0
        density = r["set"]["density"] or cfg["texture"]["density"]
        for k, (bone, boxes) in enumerate(r["fitted"]):
            if "images" in r:               # kept exactly, with its own texels
                n += 1
                items.append({"id": f"{part['id']}_{n:02d}", "part": part["id"], "bone": bone, "box": boxes[0],
                              "images": r["images"][k], "density": density})
                continue
            if cfg["texture"]["sampling"] == "dominant":
                if bone not in wide:
                    f = np.flatnonzero((m.face_bone == bone) & np.isin(face_part, solid))
                    wide[bone] = f, geo.Surface(proto.tri[f], 0.5 / max(density, cfg["texture"]["density"] * 2), 400_000)
                faces, surface = wide[bone]
            else:
                faces = mine[m.face_bone[mine] == bone]
                surface = geo.Surface(proto.tri[faces], 0.5 / density, 400_000)
            for b in boxes:
                n += 1
                items.append({"id": f"{part['id']}_{n:02d}", "part": part["id"], "bone": bone, "box": b,
                              "surface": surface, "faces": faces, "density": density, "around": around})
        used = {k: r["set"][k] for k in conf.PART_DEFAULTS}
        report.append({"id": part["id"], "ok": r["ok"], "cuboids": r["count"], "settings": used,
                       "metrics": r["metrics"], "regions": r["info"], "history": r["history"]})
        log.info("part %-20s %3d cuboids  min IoU %.3f  %s", part["id"], r["count"], r["metrics"]["min_iou"],
                 "ok" if r["ok"] else "NEEDS REVIEW")
    for i, part in enumerate(parts):
        if part["mesh"]:
            mine = np.flatnonzero(face_part == i)
            soft.append(meshpart.build(proto, part, mine, part["density"] or cfg["texture"]["density"]))
            notes.update(soft[-1]["notes"])
            report.append({"id": part["id"], "ok": True, "mesh": True, "triangles": len(mine), "closed": soft[-1]["closed"],
                           "settings": {k: part[k] for k in conf.PART_DEFAULTS}})
            log.info("part %-20s kept as a mesh, %d triangles", part["id"], len(mine))
    report += [{"id": p, "ok": True, "manual": True, "cuboids": sum(c["part"] == p for c in kept.cuboids),
                "settings": {k: next((q for q in parts if q["id"] == p), cfg["defaults"])[k] for k in conf.PART_DEFAULTS}}
               for p in sorted(kept.parts)]
    if cfg["joints"]["fill"] and "joint" not in kept.parts:
        items += _joint_cores(proto, items, face_part, solid, cfg)
    order = {p["id"]: n for n, p in enumerate(parts)}
    report.sort(key=lambda r: order.get(r["id"], len(order)))
    if cfg["mode"] == "hybrid" and not soft:
        notes.add("mode: hybrid without a part marked 'mesh: true' gives a cuboid model")
    if painter is not None:
        painter(items)
    rgba, glow, uv, alphas, glows, warn, rects = bake(m, items, cfg, cfg["seed"], [x for s in soft for x in s["images"]] + kept.images)
    hooks = _sockets(m, cfg)
    used = {i["bone"] for i in items} | {h[1] for h in hooks} | {b for s in soft for b in meshpart.bones_of(m, s["faces"])}
    named = {n: i for i, n in enumerate(bone_names(m))}
    used |= {named[b] for b in kept.bones if b in named}
    bones, where = _bones(m, sorted(used | also))
    kept.add_bones(bones)
    sockets = []
    for name, b, x in hooks:
        r = np.linalg.inv(where[b][1]) @ x
        sockets.append({"id": name, "bone": where[b][0], "translation": asset.num(r[:3, 3]),
                        "rotation": asset.num(mat_to_quat(r[:3, :3]), 9)})
    clips, moved = _clips(m, bones, where, cfg)
    mats, cubs, uvs, meshes = {}, [], {}, []

    def material(a, g):
        mid = a + ("_glow" if g else "")
        mats[mid] = {"id": mid, "baseColor": "textures/base.png",
                     **({"emissive": "textures/emissive.png"} if g else {}), "alphaMode": a}
        return mid

    for s in soft:
        n = len(s["images"])
        meshes.append(meshpart.finish(proto, s, rects[:n], [rgba.shape[1], rgba.shape[0]], {k: v[0] for k, v in where.items()}))
        rects = rects[n:]
        material(s["alpha"], s["glow"])
    for it, faces, a, g in zip(items, uv, alphas, glows):
        mid = material(a, g)
        name, w = where[it["bone"]]
        b = it["box"]
        cubs.append({"id": it["id"], "bone": name, "part": it["part"],
                     "center": asset.num(w[:3, :3].T @ (b.center - w[:3, 3])), "size": asset.num(b.size),
                     "rotation": asset.num(mat_to_quat(w[:3, :3].T @ b.rot), 9), "material": mid, "uvRef": it["id"]})
        uvs[it["id"]] = faces
    kept.add_cuboids(cubs, uvs, rects, material)
    notes.update(kept.notes)
    d = {"schemaVersion": 1, "id": cfg["id"], "unit": "block", "textureSize": [rgba.shape[1], rgba.shape[0]],
         "bones": bones, "cuboids": cubs, "meshes": meshes, "uvs": uvs, "materials": [mats[k] for k in sorted(mats)],
         "sockets": sockets, "animations": {}}
    if cfg["animate"]:
        _motions(d, cfg, clips, moved, notes)
    kept.add_clips(clips, moved, cfg)
    d["animations"] = {k: f"animations/{k}.json" for k in clips}
    files = {"textures/base.png": rgba}
    if any("emissive" in x for x in mats.values()):
        files["textures/emissive.png"] = np.dstack([glow, (glow > 0).any(2)])
    return {"d": d, "files": files, "path": path, "cfg": cfg, "proto": proto, "frame": frame, "report": report,
            "warnings": [*m.warnings, *warn, *sorted(notes)], "parts": parts, "clips": clips, "moved": moved,
            "where": {k: v[0] for k, v in where.items()},
            # corrected by hand once, corrected by hand after the next correction too
            **({"extra": {"edits": {"parts": sorted(kept.parts), "changed_clips": sorted(kept.clips)}}} if kept.parts or kept.clips else {})}, used


def _manual(path, cfg, out):
    if path.suffix.lower() != ".bbmodel":
        raise ConfigError("mode: manual keeps an existing Blockbench model, so the input must be a .bbmodel")
    a = cfg["animations"]
    d, files, warn, clips, names, _ = bbmodel.load(path, cfg["id"], (a["position_tolerance"], a["rotation_tolerance"]))
    moved = {k: {"source": names[k], "duration": round(c["duration"], 4), "loop": c["loop"], "tracks": len(c["tracks"]),
                 "keys": sum(len(t["times"]) for t in c["tracks"])} for k, c in clips.items()}
    return _write(out, d, files, path, cfg, None, None, [], warn, [], clips, moved)


def _write(out, d, files, path, cfg, proto, frame, report, warnings, parts, clips=(), moved=None, lods=(), where=None, extra=None, jobs=1):
    for sub in ("textures", "preview", "editable", "animations"):         # only what this tool generated earlier
        shutil.rmtree(out / sub, ignore_errors=True)
    # a run that is interrupted from here on leaves a folder the next one may replace
    asset.dump(out / "manifest.json", {"tool": "model_factory", "status": "unfinished"})
    for rel, img in files.items():
        asset.save_png(asset.safe_path(out, rel), img)
    for k in clips:
        (out / "animations").mkdir(exist_ok=True)
        asset.dump(out / "animations" / f"{k}.json", clips[k])
    asset.dump(out / "model.json", d)
    warnings = [*dict.fromkeys(warnings), *asset.validate(d, out)]
    views, status, reasons, quality = {}, "ok", [], None
    if proto is not None:
        size = int(cfg["quality"]["image_size"])
        views, pics = view_metrics(proto.soup(), asset.soup(d, out), frame, size)
        save_previews(out / "preview", pics)
        reasons = [f"part '{r['id']}' is below the part thresholds" for r in report if not r["ok"]]
        reasons += [f"view '{v}' IoU {x['iou']} < {cfg['quality']['min_view_iou']}" for v, x in views.items()
                    if x["iou"] < cfg["quality"]["min_view_iou"]]
        heavy = len(d["cuboids"]) * len(clips) > 2000           # not worth starting helpers for less
        found = machine.spread(_motion_job, list(clips), jobs if heavy else 1, d, dict(clips), cfg["motion"])
        for k in clips:
            moved[k]["issues"] = found[k] + (moved[k].pop("ground", []) if not moved[k].get("manual") else [])
            moved[k].pop("ground", None)
            reasons += [f"clip '{k}': " + ", ".join(f"{a} {b}" for a, b in i.items()) for i in moved[k]["issues"]]
        reasons += [f"level of detail {x['level']}: {r}" for x in lods for r in x["reasons"]]
        if cfg["quality"]["evaluate"]:
            cell = min((r["settings"]["resolution"] for r in report if not r.get("manual")), default=None)
            quality, picture, why = evaluate.evaluate(proto, d, out, dict(clips), moved, where, cell)
            picture.save(out / "preview" / "quality.png")
            asset.dump(out / "preview" / "quality.json", quality)
            reasons += why
        status = "needs_review" if reasons else "ok"
        edit = copy.deepcopy(cfg)
        final = {r["id"]: r["settings"] for r in report}
        edit["parts"] = [{"id": p["id"], "match": p["match"],
                          **{k: v for k, v in final[p["id"]].items() if v != cfg["defaults"][k]}} for p in parts]
        (out / "editable").mkdir()
        text = yaml.safe_dump(edit, sort_keys=False, allow_unicode=True)
        (out / "editable/config.yaml").write_text(
            "# Settings that produced this asset, including automatic changes. Copy, edit and convert again.\n" + text,
            "utf-8", newline="\n")
    man = {"tool": "model_factory", "toolVersion": __version__, "schemaVersion": 1, "id": d["id"], "mode": cfg["mode"],
           "seed": cfg["seed"], "source": {"file": path.name, "sha256": sha256(path)},
           "normalisation": proto.normalised if proto else None, "status": status, "reasons": reasons,
           "counts": {"cuboids": len(d["cuboids"]), "triangles": sum(len(m["indices"]) // 3 for m in d["meshes"]), "bones": len(d["bones"]),
                      "faces": sum(r is not None for f in d["uvs"].values() for r in f.values()),
                      "texture": d["textureSize"]},
           "views": views, **({"quality": quality["summary"]} if quality else {}), **({"lods": list(lods)} if lods else {}), "animations": moved or {}, "parts": report, "warnings": warnings,
           "note": "ok means the numeric thresholds are met. Accepting the look is a human decision."}
    man.update(extra or {})
    asset.dump(out / "manifest.json", man)
    log.debug("python %s numpy %s", platform.python_version(), np.__version__)
    return man


def save_previews(folder: Path, pics):
    """One file per view and side, plus prototype | result | difference next to each other."""
    folder.mkdir(parents=True, exist_ok=True)

    def save(name, a):
        Image.fromarray(np.round(np.clip(a, 0, 1) * 255).astype(np.uint8)).save(folder / name)

    for v, (a, b, c) in pics.items():
        save(f"{v}_prototype.png", a)
        save(f"{v}_result.png", b)
        save(f"{v}_compare.png", np.concatenate([a, b, c], 1))
