"""From a design to everything the engine needs: Blender scene, cuboid asset, resource pack, .bbmodel, pictures.

    <out>/model.blend, model.glb   the prototype; open and edit it in Blender
    <out>/asset, pack, *.bbmodel   the result, as `make` writes it
    <out>/preview/                 pictures, and the comparison with the source pictures
    <out>/effects/                 effects and timelines; also copied into pack/
    <out>/report.json              what was done, measured and not taken over
    <out>/build/                   the data handed to Blender, textures, a copy of the design
    <out>/edited/                  work done by hand in Blockbench; survives every new run

Files a person has changed since the last run are never overwritten: changes in the .bbmodel are taken over, and a
changed .blend stops the run until the person says what should happen with it.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import shutil
import tempfile
import time
from pathlib import Path

import numpy as np
import yaml
from PIL import Image

from . import animate, asset, autorig, bbmodel, convert, edit, effects, machine, paint, primitives, reference, skeleton
from . import config as conf
from . import design as ds
from . import make as mk
from .errors import DesignError, FactoryError, OutputError
from .render import Frame, Soup, render

log = logging.getLogger("model_factory")
TOOL = "model_factory generate"
TILE = 64                       # texels of a repeating material square


def _sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else json.dumps(data, sort_keys=True).encode()).hexdigest()


def _file(p):
    return convert.sha256(p) if Path(p).is_file() else None


def _opened(out):
    """The report of the last run, {} for a new folder. Refuses folders with somebody else's files."""
    if out.exists() and any(out.iterdir()):
        try:
            r = json.loads((out / "report.json").read_text("utf-8"))
        except (OSError, ValueError):
            r = {}
        if r.get("tool") != TOOL:
            raise OutputError(f"{out} is not empty and was not made by generate; choose another folder")
        return r
    out.mkdir(parents=True, exist_ok=True)
    return {}


def _aside(p):
    """Keeps a file under another name instead of overwriting it."""
    n = 1
    while (to := p.with_name(f"{p.stem}.old{n}{p.suffix}")).exists():
        n += 1
    p.rename(to)
    return to


# ---------------------------------------------------------------- design -> scene

def _looks(d, name):
    """A material and everything that lies on it, as one number."""
    m = d["materials"][name]
    return _sha([m, *(d["materials"][w["material"]] for w in m.get("weather", []))])


def scene(d, folder):
    """Writes the textures and scene.json for Blender; returns (scene, signature of every part)."""
    pieces, soft, bones, sockets, made = primitives.expand(d)
    images = paint.paint(pieces, d)
    told = ds.plain(d)                      # what a change is measured against
    rgba, glow, uv = paint.atlas(images, d)
    asset.save_png(folder / "base.png", rgba)
    shines = (glow > 0).any()
    if shines:
        asset.save_png(folder / "emissive.png", np.dstack([glow, np.ones(glow.shape[:2])]))
    mats, objects, signs = {}, [], {}
    for p, rec, rects in zip(pieces, images, uv):
        lit = any((g > 0).any() for _, g in rec.values())
        clear = any((a[..., 3] < 1).any() for a, _ in rec.values())
        name = p.material + ("_lit" if lit and not d["materials"][p.material].get("glow") else "")
        name += "_clear" if clear and d["materials"][p.material].get("alpha", 1) == 1 else ""
        mats[name] = {"name": name, "material": p.material, "base": "base.png", "glow": "emissive.png" if lit else None,
                      "alpha": "translucent" if clear else "opaque"}
        m = np.eye(4)
        m[:3, :3], m[:3, 3] = p.rot, p.center
        objects.append({"name": p.name, "part": p.part, "bone": p.bone, "material": name, "matrix": asset.num(m, 9),
                        "size": asset.num(p.size, 9), "uv": rects})
        signs.setdefault(p.part, []).append([objects[-1]["matrix"], objects[-1]["size"], p.bone, _looks(told, p.material),
                                             p.paint, made[p.part]["spec"].get("trim")])
    for s in soft:
        name = s.material + "_tile"
        if name not in mats:
            a, g = paint.tile(s.material, d, TILE)
            asset.save_png(folder / f"{name}.png", a)
            if (g > 0).any():
                asset.save_png(folder / f"{name}_glow.png", np.dstack([g, np.ones(g.shape[:2])]))
            mats[name] = {"name": name, "material": s.material, "base": f"{name}.png",
                          "glow": f"{name}_glow.png" if (g > 0).any() else None,
                          "alpha": "translucent" if (a[..., 3] < 1).any() else "opaque"}
        density = made[s.part]["spec"].get("density", d["texture"]["density"])
        objects.append({"name": s.name, "part": s.part, "bone": s.bone, "material": name, "matrix": asset.num(s.matrix, 9),
                        "data": s.data, "tile": TILE / density})
        signs.setdefault(s.part, []).append([objects[-1]["matrix"], s.data, s.bone, _looks(told, s.material)])
    lo, hi = ds.bounds(pieces, soft)
    size = float((hi - lo).max())
    kids = {b["id"]: [c for c in bones if c["parent"] == b["id"]] for b in bones}
    both = {m["from"]: i for i, m in made.items() if i != m["from"]}

    def up(i):
        p = made[i]["spec"].get("parent")
        return both.get(p, p) if p and i != made[i]["from"] else p

    data = {"id": d["id"], "design_sha256": _sha(told), "textureSize": [rgba.shape[1], rgba.shape[0]],
            "materials": [mats[k] for k in sorted(mats)], "objects": objects,
            "bones": [{"id": b["id"], "parent": b["parent"], "pivot": asset.num(b["pivot"], 9),
                       "length": max(size / 40, min([float(np.linalg.norm(c["pivot"] - b["pivot"])) for c in kids[b["id"]]] or [size / 12]))}
                      for b in bones],
            "sockets": [{**s, "matrix": asset.num(s["matrix"], 9)} for s in sockets],
            "parts": [{"id": i, "parent": up(i), "role": m["spec"].get("role"), "label": m["spec"].get("name"),
                       "importance": m["spec"].get("importance", "normal"),
                       "evidence": json.dumps(m["spec"].get("evidence", {}), ensure_ascii=False)} for i, m in made.items()]}
    asset.dump(folder / "scene.json", data)
    return data, {k: _sha(v) for k, v in signs.items()}


def settings(d, data, quality="standard"):
    """The conversion config. Cuboids are kept as they are; only mesh shapes are fitted."""
    fine, density = conf.QUALITY[quality].get("detail", 1.0), d["texture"]["density"]
    spec = {p["id"]: p for p in d["parts"]}
    spec.update({o: p for i, p in list(spec.items()) if (o := primitives.other_side(i)) and o not in spec})
    soft = {}
    for o in data["objects"]:
        if "data" in o:
            soft.setdefault(o["part"], []).append(o["data"])
    parts = []
    for p in data["parts"]:
        s = spec[p["id"]]
        entry = {"id": p["id"], "match": {"nodes": [p["id"] + ".*"]}}
        if p["id"] not in soft:
            entry.update(strategy="exact", resolution=round(1 / s.get("density", density), 6))
        elif s.get("keep_mesh"):
            entry.update(mesh=True, max_triangles=20000)
        else:
            k = ("low", "normal", "high").index(s.get("importance", "normal"))
            thick = min(_thickness(x) for x in soft[p["id"]])
            cell = float(np.clip(thick / (5, 8, 12)[k], 1 / 64, 0.5)) / fine
            entry.update(resolution=2.0 ** round(math.log2(cell)), max_cuboids=int((32, 64, 160)[k] * fine ** 2),
                         cuboid_cost=(0.015, 0.006, 0.002)[k] / fine ** 2, protect=k == 2)
        if "density" in s:
            entry["density"] = s["density"]
        entry.update(s.get("convert", {}))
        parts.append(entry)
    exact = all(p.get("strategy") == "exact" for p in parts)
    cfg = {"schemaVersion": 1, "id": d["id"], "mode": "hybrid" if d["mode"] == "hybrid" else "detailed_cuboid",
           "texture": {"density": density, "max_size": d["texture"]["max_size"], "sampling": "point" if exact else "dominant"},
           "joints": {"fill": False, "regroup": False}, "quality": {"fineness": fine}, "parts": parts}
    conf.parse(cfg)
    return cfg


def painter(d):
    """Cuboids fitted to mesh shapes get the same kind of texture as all others, instead of cut-outs of a stretched square."""
    _, soft, _, _, made = primitives.expand(d)
    look = {}
    for s in soft:
        if not made[s.part]["spec"].get("keep_mesh"):
            look.setdefault(s.part, (s.material, s.matrix[:3, 3]))

    def run(items):
        pieces = []
        for it in items:
            b = it["box"]
            name, foot = look.get(it["part"], (next(iter(d["materials"])), np.zeros(3)))
            pieces.append(primitives.Piece(it["part"], "", name, b.center, b.size, b.rot, b.rot.T @ (b.center - foot)))
        for it, rec in zip(items, paint.paint(pieces, d, set(look)) if look else ()):
            if rec is not None:
                it["images"] = rec

    return run


def _thickness(s):
    if s["type"] == "ellipsoid":
        return min(s["size"])
    if s["type"] == "tube":
        return 2 * float(np.median([r for r in s["radius"] if r > 0] or [0.1]))
    return min(s["depth"], *np.ptp(np.array(s["outline"]), axis=0))


def blender(action, *paths):
    """Runs one job of blender_stage.py; the last path is what it has to produce."""
    last = Path(paths[-1])
    last.unlink(missing_ok=True)
    r, hint = machine.run_blender(Path(__file__).with_name("blender_stage.py"), action, *(Path(p).resolve() for p in paths))
    if not last.is_file():
        raise FactoryError(f"Blender could not {action} the scene{hint}: {(r.stderr or r.stdout)[-1500:]}")


# ---------------------------------------------------------------- pictures

def pictures(root, folder, size=420):
    """sheet.png with six sides, turn.gif all around."""
    d = asset.read(root)
    s = asset.soup(d, root)
    frame = Frame.around(s.tri.reshape(-1, 3))
    rows = [[render(s, v, frame, size)[0] for v in r] for r in (("perspective", "front", "right"), ("rear", "back", "top"))]
    folder.mkdir(parents=True, exist_ok=True)
    asset.save_png(folder / "sheet.png", np.concatenate([np.concatenate(r, 1) for r in rows]))
    mid = frame.center
    frames = []
    for k in range(36):
        a = math.radians(k * 10)
        r = np.array([[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]])
        rgb = render(Soup((s.tri - mid) @ r.T + mid, s.shade, s.label), "perspective", frame, 360)[0]
        frames.append(Image.fromarray(np.round(np.clip(rgb, 0, 1) * 255).astype(np.uint8)))
    pal = Image.fromarray(np.concatenate([np.asarray(f) for f in frames[::6]])).quantize(255)
    frames = [f.quantize(palette=pal, dither=Image.Dither.NONE) for f in frames]
    frames[0].save(folder / "turn.gif", save_all=True, append_images=frames[1:], duration=80, loop=0)


def against(d, soup, folder, where):
    """How well a model follows the straight pictures it was designed from."""
    out = []
    for i in d["source"].get("images", []):
        p = folder / i["file"] if "file" in i else None
        if p is None or not p.is_file():
            out.append({"image": i["id"], "skipped": "the picture is not there"})
        elif i["view"] not in reference.STRAIGHT:
            out.append({"image": i["id"], "skipped": f"only straight views can be measured, not '{i['view']}'; compare by eye"})
        else:
            r, pic = reference.compare(p, soup, i["view"])
            where.mkdir(parents=True, exist_ok=True)
            asset.save_png(where / f"reference_{i['id']}.png", pic)
            out.append({"image": i["id"], **r})
    return out


def prototype_soup(glb, cfg):
    return convert.Prototype(glb, conf.parse(cfg)).soup()


def rig(path, template="auto", spine=None, segments=None):
    """Bones for a design that has none: (prototype, skeleton, text of the design with bones, notes, what was found)."""
    path = Path(path)
    d = ds.load(path)
    if d.get("bones"):
        raise DesignError(f"{path.name} already has bones; remove them first to get a suggestion")
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        data, _ = scene(d, t)
        blender("build", t / "scene.json", t / "model.blend", t / "model.glb")
        proto = convert.Prototype(t / "model.glb", conf.parse({"input": settings(d, data).get("input", {})}))
    found, notes, info = autorig.suggest(proto, template, spine, segments)
    sk = skeleton.attach(proto, {**found, "replace": True}, ["*"])
    more, extra = autorig.design_bones(proto, sk, d)
    text = path.read_text("utf-8").rstrip() + "\n" + more
    ds.check(yaml.safe_load(text))
    return proto, sk, text, notes + extra, info


# ---------------------------------------------------------------- the whole way

def _by_hand(out, last, signs, root, bb):
    """Takes over what was changed in Blockbench. Returns (folder for manual.asset or None, state to remember, notes)."""
    edited, kept, notes = out / "edited", dict(last.get("kept", {})), []
    if bb.is_file() and last.get("files", {}).get("bbmodel") not in (None, _file(bb)):
        new = out / "edited.new"
        shutil.rmtree(new, ignore_errors=True)
        man = edit.apply(root, bb, new)
        e = man["edits"]
        if e["parts"] or e["changed_clips"] or any(any(e[k].values()) for k in ("bones", "cuboids", "sockets", "meshes", "clips")):
            if edited.exists():
                shutil.move(edited, _free(out / "edited.old"))
            new.rename(edited)
            kept = {p: kept.get(p, last.get("signatures", {}).get(p)) for p in e["parts"]}
            log.info("taking over the Blockbench changes of %s: parts %s", bb.name, ", ".join(e["parts"]) or "none")
        else:
            shutil.rmtree(new)
    if not edited.is_dir():
        return None, {}, notes
    e = json.loads((edited / "manifest.json").read_text("utf-8")).get("edits", {})
    for p, was in kept.items():
        if p not in signs:
            notes.append({"part": p, "conflict": "changed in Blockbench, and no longer in the design. The Blockbench version stays"})
        elif was != signs[p]:
            notes.append({"part": p, "conflict": "changed in Blockbench and in the design. The Blockbench version stays; "
                                                 "delete the folder 'edited' to get the one of the design"})
    for kind in ("bones", "sockets", "meshes"):
        names = sorted({n for v in e.get(kind, {}).values() for n in v})
        if names:
            notes.append({kind: names, "conflict": f"changed in Blockbench, but {kind} always come from the design. Enter the change there"})
    return edited, kept, notes


def _free(p):
    n = 1
    while p.with_name(f"{p.name}{n}").exists():
        n += 1
    return p.with_name(f"{p.name}{n}")


def generate(path, out, quality="standard", jobs=0, blend="ask", motion=None):
    """blend: what to do when model.blend was changed by hand: ask (stop), use (build from it) or replace (kept aside).
    motion: auto or a motion file, for a design that names none.
    Returns the report."""
    path, out = Path(path), Path(out)
    began = time.monotonic()
    d = ds.load(path)
    if motion and not d.get("motion"):
        d["motion"] = motion
    spec = None
    if d.get("motion"):
        if not d.get("bones"):
            raise DesignError("'motion' needs bones; `rig suggest` adds them to a design")
        spec = None if d["motion"] == "auto" else animate.read(path.parent / d["motion"])
    gone = ds.hidden(d)
    if gone:
        if not spec:
            raise DesignError("hidden bones need a motion file whose clips show them (motion: motion.yaml)")
        spec["hidden"] = sorted(gone | set(spec.get("hidden", [])))
    shine = effects.read(path.parent / d["effects"]) if d.get("effects") else None
    last = _opened(out)
    summary, notes = ds.review(d)
    for n in notes:
        log.warning("%s", n)
    name = conf.slug(d["id"].split(":")[1].split("/")[-1])
    files = {"blend": out / "model.blend", "config": out / "config.yaml", "bbmodel": out / f"{name}.bbmodel"}
    old = last.get("files", {})
    changed = files["blend"].is_file() and old.get("blend") != _file(files["blend"])        # also when a run stopped halfway
    if changed and blend == "ask":
        raise OutputError(f"{files['blend']} was changed since the last run. Pass --blend use to build from it, or "
                          "--blend replace to make it again from the design (yours is kept under another name)")
    if last and last.get("id") != d["id"]:
        raise OutputError(f"{out} holds '{last.get('id')}', not '{d['id']}'; choose another folder")
    report = {"tool": TOOL, "status": "unfinished", "id": d["id"], "design": {"file": path.name, "sha256": _file(path)},
              "files": old, "kept": last.get("kept", {}), "signatures": last.get("signatures", {})}
    build = out / "build"
    build.mkdir(exist_ok=True)
    root = out / "asset"

    data, signs = scene(d, build)
    (build / ("design" + path.suffix.lower())).write_bytes(path.read_bytes())
    glb = out / "model.glb"
    manual, kept, conflicts = _by_hand(out, last, signs, root, files["bbmodel"])
    report.update(kept=kept)
    asset.dump(out / "report.json", report)         # from here on a stopped run can be repeated
    if changed and blend == "use":
        log.info("building from the edited %s", files["blend"].name)
        blender("export", files["blend"], glb)
    else:
        if changed:
            log.info("kept the edited scene as %s", _aside(files["blend"]).name)
        log.info("Blender builds %d cuboids and %d mesh shapes", summary["cuboids"], summary["meshes"])
        blender("build", build / "scene.json", files["blend"], glb)
    # an edited scene stays marked as edited, so that the next run asks again instead of replacing it
    made = old.get("blend") if changed and blend == "use" else _file(files["blend"])
    report["files"] = {**old, "blend": made}
    asset.dump(out / "report.json", report)

    cfg = settings(d, data, quality)
    if manual:
        cfg["manual"] = {"asset": "edited"}
    if d.get("motion"):
        cfg["animate"] = "motion.yaml" if spec else "auto"
    if files["config"].is_file() and old.get("config") != _file(files["config"]):
        log.warning("config.yaml was changed by hand; kept it as %s. Lasting settings belong into the design", _aside(files["config"]).name)
    files["config"].write_text("# Written by generate from the design. Change the design, not this file.\n"
                               + yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True), "utf-8", newline="\n")
    if spec:
        (out / "motion.yaml").write_text("# Copied from the design by generate. Change the one next to the design, not this file.\n"
                                         + yaml.safe_dump(spec, sort_keys=False, allow_unicode=True), "utf-8", newline="\n")
    use = jobs or machine.jobs()
    man = convert.convert(glb, conf.load(files["config"]), root, True, use, painter(d))
    a = asset.read(root)
    if spec and spec.get("hidden"):                 # only now: until here every form was compared with its prototype
        for p in (root / "model.json", *sorted(root.glob("lod[0-9]/model.json"))):
            m = json.loads(p.read_text("utf-8"))
            asset.dump(p, asset.hide(m, animate.hidden(m, spec)))
        a = asset.read(root)
        asset.validate(a, root)
    mk._pack(out / "pack", root, a)
    clips = {n: asset.read_clip(a, root, n) for n in a["animations"]}
    vfx = None
    if shine:
        vfx = effects.attach(root, shine, out, False)
    files["bbmodel"].write_text(json.dumps(bbmodel.export(a, root, clips), ensure_ascii=False, allow_nan=False), "utf-8", newline="\n")
    pictures(root, out / "preview")
    mine = [k for k, x in man["animations"].items() if x.get("source") is None]
    if clips:
        films = animate.film(a, root, list(clips), out / "preview" / "motions", infos={k: x.get("made") for k, x in man["animations"].items()})
        log.info("motions to look at: %s", films[-1])
    if vfx and vfx["timelines"]:
        effects.show(root, out)
    if mine and not (changed and blend == "use"):           # an edited scene is never touched
        asset.dump(build / "clips.json", {"bones": asset.shown(a)["bones"], "clips": clips})
        blender("actions", files["blend"], build / "clips.json", build / "actions.blend")
        shutil.move(build / "actions.blend", files["blend"])
        made = _file(files["blend"])
    if a["bones"] == asset.shown(a)["bones"]:
        shutil.copy(root / "preview" / "quality.png", out / "preview" / "quality.png")
        follows = against(d, prototype_soup(glb, cfg), path.parent, out / "preview")
    else:                                           # the prototype has all forms in one place
        (out / "preview" / "quality.png").unlink(missing_ok=True)
        follows = against(d, asset.soup(a, root), path.parent, out / "preview")
    worst = min((v["iou"] for v in man["views"].values()), default=None)
    report.update({
        "status": "needs_review" if man["status"] != "ok" or conflicts or notes else "ok",
        "design_review": {**summary, "notes": notes}, "assumptions": d.get("assumptions", []),
        "picture_to_prototype": follows,
        "prototype_to_cuboids": {"worst_view_iou": worst, "counts": man["counts"], "reasons": man["reasons"],
                                 "warnings": man["warnings"]},
        "conflicts": conflicts, "kept": kept, "signatures": signs, "quality": quality,
        "built_from": "edited model.blend" if changed and blend == "use" else "design",
        "files": {**{k: _file(p) for k, p in files.items()}, "blend": made}, "seconds": round(time.monotonic() - began, 1),
        "animations": {k: {x: v[x] for x in ("made", "duration", "loop", "keys", "issues") if x in v} for k, v in man["animations"].items()},
        "not_included": [*([] if clips else ["animations (name a motion file in the design)"]), *([] if vfx else ["effects (name an effect file in the design)"])],
        "effects": {k: vfx[k] for k in ("effects", "timelines", "kept_by_hand", "notes")} if vfx else {},
        "note": "The numbers find mistakes. Whether the design is right is decided by looking at preview/."})
    asset.dump(out / "report.json", report)
    return report

