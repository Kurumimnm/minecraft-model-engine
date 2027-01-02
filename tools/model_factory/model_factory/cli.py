"""python -m model_factory design|generate|improve|rig|animate|effect|make|pipeline|studio|play|deploy|inspect|convert|doctor|preview|validate|motion|export|apply|evaluate

Exit codes: 0 ok, 1 other error, 2 wrong usage, 3 bad input, 4 bad config, 5 output refused, 6 invalid asset,
7 not implemented yet, 10 converted but below the quality thresholds.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

import numpy as np

from . import __version__, analyze, animate, animation, asset, autorig, bbmodel, convert, edit, effects, improve, machine, performance, pipeline, reference, remake, skeleton, studio
from . import config as conf
from . import deploy as dp
from . import design as ds
from . import generate as gen
from . import make as mk
from .errors import EXIT_NEEDS_REVIEW, FactoryError, InputError, OutputError
from .render import VIEWS, Frame, render

log = logging.getLogger("model_factory")


def _refuse(path: Path, force):
    if path.exists() and not force:
        raise OutputError(f"{path} already exists; pass --force to replace it")
    path.parent.mkdir(parents=True, exist_ok=True)


def cmd_inspect(a):
    cfg = conf.load(a.config)
    if a.write_config and not a.config:         # a fresh start: let the tool suggest how to cut the model
        cfg = mk.fresh(a.quality, a.height, a.forward, a.split != "nodes")
    if a.picture:
        _refuse(Path(a.picture), a.force)
    info = convert.inspect(a.input, cfg, a.picture)
    if a.write_config:
        p = Path(a.write_config)
        _refuse(p, a.force)
        p.write_text(mk.start_config(cfg, info, bool(a.config)), "utf-8", newline="\n")
        log.info("wrote %s", p)
    print(json.dumps(info, indent=1, ensure_ascii=False))
    return 0


def _report(man, where):
    for w in man["warnings"]:
        log.warning("%s", w)
    for v, x in man["views"].items():
        log.info("view %-12s IoU %.3f  colour dE %.1f", v, x["iou"], x["color_delta_e"])
    log.info("%d cuboids, %d bones -> %s", man["counts"]["cuboids"], man["counts"]["bones"], where)
    if man["status"] != "ok":
        for r in man["reasons"]:
            log.warning("needs review: %s", r)
        return EXIT_NEEDS_REVIEW
    return 0


def cmd_make(a):
    if a.ask:
        return mk.talk(a.input)
    if not a.input:
        raise InputError("name at least one model, or pass --ask")
    code = 0
    for p in a.input:
        man, work = mk.make(p, a.quality, a.height, a.forward, a.jobs, a.redo, rig=a.rig, motion=a.motion)
        code = max(code, _report(man, work))
    return code


def _print(x):
    print(json.dumps(x, indent=1, ensure_ascii=False))


def cmd_design(a):
    if a.what == "brief":
        text = _words(a.text, a.text_file)
        images = []
        for x in a.image or []:
            view, eq, p = x.partition("=")
            images.append((p, view) if eq and view in analyze.VIEWS else (x, "front"))
        b, made = analyze.brief(a.out, a.id, images, text, a.height, a.analyzer, a.command)
        log.info("wrote %s", Path(a.out) / "brief.json")
        if made is None:
            log.info("next: read brief.json and %s, look at the pictures, and write %s", b["guide"], Path(a.out) / "design.yaml")
        return 0
    if a.what == "measure":
        if a.ruler:
            _refuse(Path(a.ruler), a.force)
        _print(reference.measure(a.image, a.height, a.ruler))
        return 0
    summary, notes = ds.review(ds.load(a.design))
    _print({**summary, "notes": notes})
    for n in notes:
        log.warning("%s", n)
    return EXIT_NEEDS_REVIEW if notes else 0


def cmd_generate(a):
    out = Path(a.out) if a.out else Path(a.design).resolve().parent / "generated"
    r = gen.generate(a.design, out, a.quality, a.jobs, a.blend)
    for x in r["picture_to_prototype"]:
        if "skipped" in x:
            log.info("picture '%s': %s", x["image"], x["skipped"])
        else:
            log.info("picture '%s': outline IoU %.3f  width x%.3f  colour dE %.1f", x["image"], x["outline_iou"],
                     x["width_ratio"], x["colour_delta_e"])
    c = r["prototype_to_cuboids"]
    log.info("prototype to cuboids: worst view IoU %.4f, %d cuboids, %d bones -> %s", c["worst_view_iou"], c["counts"]["cuboids"],
             c["counts"]["bones"], out)
    for x in c["reasons"]:
        log.warning("needs review: %s", x)
    for x in r["conflicts"]:
        log.warning("conflict: %s", json.dumps(x, ensure_ascii=False))
    return 0 if r["status"] == "ok" else EXIT_NEEDS_REVIEW


def cmd_rig(a):
    p, picture = Path(a.model), Path(a.picture) if a.picture else None
    if picture:
        _refuse(picture, a.force)
    if a.what == "check":
        proto = convert.Prototype(p, mk.look(a.config, a.height, a.forward))
        sk = skeleton.attach(proto, skeleton.read(a.rig))
        notes = []
    else:
        out = Path(a.out) if a.out else p.with_name(p.stem + ".rigged.yaml" if p.suffix.lower() in (".yaml", ".yml", ".json") else p.stem + ".rig.yaml")
        _refuse(out, a.force)
        if p.suffix.lower() in (".yaml", ".yml", ".json"):
            if p.suffix.lower() == ".json":
                raise InputError("bones can be added to a design written as YAML, not JSON")
            proto, sk, text, notes, info = gen.rig(p, a.template, a.spine, a.segments)
        else:
            proto = convert.Prototype(p, mk.look(a.config, a.height, a.forward))
            rig, notes, info = autorig.suggest(proto, a.template, a.spine, a.segments)
            sk, text = skeleton.attach(proto, {**rig, "replace": True}), autorig.text(rig)
        out.write_text(text, "utf-8", newline="\n")
        picture = picture or out.with_suffix(".png")
        _print(info)
        log.info("wrote %s", out)
    if picture:
        skeleton.picture(proto, sk, picture)
        log.info("wrote %s", picture)
    used = np.bincount(proto.mesh.face_bone, minlength=len(sk.bones))
    log.info("template %s: %d bones, %d of them carry surface, %d sockets", sk.template, len(sk.bones), (used > 0).sum(), len(sk.sockets))
    notes += [w for w in proto.mesh.warnings if w.startswith("rig")]
    for n in notes:
        log.warning("%s", n)
    return EXIT_NEEDS_REVIEW if notes else 0


def cmd_improve(a):
    out = Path(a.out) if a.out else Path(a.design).resolve().parent / "improved"
    r = improve.improve(a.design, out, a.rounds, a.minutes, a.quality, a.jobs)
    for when in ("before", "after"):
        if r[when]:
            log.info("%-6s %s", when, "  ".join(f"{k} {v}" for k, v in r[when].items() if v is not None))
    for x in r["left_to_do"]:
        log.warning("left to do: %s", json.dumps(x, ensure_ascii=False))
    log.info("%s after %s; the best design is %s", r["status"], r["stopped_by"], r["best"])
    return EXIT_NEEDS_REVIEW if r["needs_a_person"] else 0


def cmd_doctor(a):
    print(json.dumps(machine.describe(), indent=1, ensure_ascii=False))
    return 0


def cmd_animate(a):
    root = Path(a.asset)
    d = asset.read(root)
    asset.validate(d, root)
    if a.what == "film":
        man = json.loads((root / "manifest.json").read_text("utf-8")) if (root / "manifest.json").is_file() else {}
        names = a.clip or list(d["animations"])
        if not names:
            raise InputError("the asset has no clips")
        for p in animate.film(d, root, names, a.out, a.size, infos={k: x.get("made") for k, x in man.get("animations", {}).items()}):
            log.info("wrote %s", p)
        return 0
    if a.what == "suggest":
        body = animate.Body(d)
        spec = animate.suggest(body)
        out = Path(a.out)
        _refuse(out, a.force)
        out.write_text(animate.text(spec, body), "utf-8", newline="\n")
        _print({"trunk": body.trunk, "limbs": [{"type": l.kind, "side": l.side, "bones": l.bones, "length": round(l.length, 3)} for l in body.limbs],
                "clips": [c["id"] for c in spec["clips"]]})
        log.info("wrote %s", out)
        return 0
    infos, notes, found = animate.add(root, animate.read(a.motion), a.out, a.force)
    for n in notes:
        log.warning("%s", n)
    _print({k: {**v, "issues": found[k]} for k, v in infos.items()})
    return EXIT_NEEDS_REVIEW if any(found.values()) else 0


def _words(text, file):
    if not file:
        return text
    try:
        return Path(file).read_text("utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise InputError(f"cannot read {file}: {e}") from e


def cmd_effect(a):
    if a.what == "suggest":
        out = Path(a.out)
        _refuse(out, a.force)
        text, spec, lost = effects.suggest(a.asset, _words(a.text, a.text_file))
        out.write_text(text, "utf-8", newline="\n")
        _print({"effects": {e["id"]: [l["use"] for l in e["layers"]] for e in spec["effects"]}, "timelines": {t["id"]: t["events"] for t in spec["timelines"]},
                "not_understood": lost})
        log.info("wrote %s", out)
        for x in lost:
            log.warning("not understood: %s", x)
        return EXIT_NEEDS_REVIEW if lost else 0
    if a.what == "make":
        r = effects.make(a.asset, effects.read(a.effects), a.out, a.force)
        _print({k: r[k] for k in ("effects", "timelines", "kept_by_hand")})
        for n in r["notes"]:
            log.warning("%s", n)
        log.info("%d effects and %d timelines -> %s", len(r["effects"]), len(r["timelines"]), a.out)
        return EXIT_NEEDS_REVIEW if r["kept_by_hand"] else 0
    for p in effects.film(a.asset, a.pack, a.out, a.timeline, a.size):
        log.info("wrote %s", p)
    return 0


def cmd_sound(a):
    from . import sounds
    r = sounds.attach(a.asset, sounds.read(a.sounds), a.out)
    _print(r)
    log.info("%d sounds -> %s", len(r["sounds"]), Path(a.out) / "sounds")
    return 0


def cmd_mob(a):
    from . import mob
    _print(mob.attach(a.asset, mob.read(a.settings) if a.settings else None, a.out))
    return 0


def cmd_pipeline(a):
    told = {k: getattr(a, k) for k in (*pipeline.OPTIONS, "command") if k != "text" and hasattr(a, k)}
    told["improve"] = a.improve or None
    told.update(auto=a.auto, rounds=a.rounds, ask=a.ask, ask_picture=a.ask_picture)
    told["project"] = str(Path(a.project).resolve()) if a.project else None
    r = pipeline.Run(a.out, a.input, {**told, "text": _words(a.text, a.text_file)}, a.redo, a.jobs)
    code = r.run(a.until, a.write)
    _print({"status": {n: r.state["steps"].get(n, {}).get("status", "not yet") for n, _ in r.steps()}, "look_at": r.state.get("review", []), "state": str(r.file)})
    return code


def cmd_deploy(a):
    r = dp.deploy(a.result, a.project, a.name, a.write and not a.dry_run, a.force, not a.no_java)
    _print(r)
    for n in r["notes"]:
        log.warning("%s", n)
    t = r["todo"]
    log.info("%s %s: %s", "wrote" if r["written"] else "nothing written yet; would place", r["id"], ", ".join(f"{len(v)} {k}" for k, v in t.items() if v))
    if t["conflict"] and not r["written"]:
        log.warning("%d files in the project differ and were not put there by this tool: %s", len(t["conflict"]), ", ".join(t["conflict"][:5]))
        return OutputError.exit_code
    return 0


def cmd_convert(a):
    return _report(convert.convert(a.input, conf.load(a.config), a.out, a.force, a.jobs or machine.jobs()), a.out)


def cmd_preview(a):
    views = [v.strip() for v in a.views.split(",") if v.strip()]
    bad = set(views) - set(VIEWS)
    if bad:
        raise conf.ConfigError(f"unknown views {sorted(bad)} (known: {', '.join(VIEWS)})")
    root = Path(a.asset)
    d = asset.read(root)
    asset.validate(d, root)
    pose = animation.sample(d, asset.read_clip(d, root, a.clip), a.time) if a.clip else None
    s = asset.soup(d, root, pose)
    out = Path(a.out) if a.out else root / "preview"
    frame = Frame.around(s.tri.reshape(-1, 3))
    tail = f"_{a.clip}_{a.time:.3f}" if a.clip else ""
    for v in views:
        p = out / f"{v}{tail}.png"
        p.parent.mkdir(parents=True, exist_ok=True)
        rgb, _, _ = render(s, v, frame, a.size)
        asset.save_png(p, rgb)
        log.info("wrote %s", p)
    return 0


def cmd_validate(a):
    root = Path(a.asset)
    if root.name.endswith((".vfx.json", ".timeline.json")):
        performance.validate(root)
        log.info("valid")
        return 0
    d = asset.read(root)
    for w in asset.validate(d, root):
        log.warning("%s", w)
    log.info("valid: %d bones, %d cuboids", len(d["bones"]), len(d["cuboids"]))
    return 0


def cmd_motion(a):
    root = Path(a.asset)
    d = asset.read(root)
    asset.validate(d, root)
    found = {n: animation.check_motion(d, asset.read_clip(d, root, n), a.fps) for n in a.clip or d["animations"]}
    print(json.dumps(found, indent=1))
    return EXIT_NEEDS_REVIEW if any(found.values()) else 0


def cmd_export(a):
    root = Path(a.asset)
    d = asset.read(root)
    asset.validate(d, root)
    out = Path(a.out) if a.out else root / "export" / (d["id"].split(":")[1].split("/")[-1] + ".bbmodel")
    _refuse(out, a.force)
    clips = {n: asset.read_clip(d, root, n) for n in d["animations"]}
    if any(len(m["bones"]) > 1 for m in d["meshes"]):
        log.warning("Blockbench shows bending meshes as rigid ones; `apply` puts the bending back")
    out.write_text(json.dumps(bbmodel.export(d, root, clips), ensure_ascii=False, allow_nan=False), "utf-8", newline="\n")
    log.info("wrote %s", out)
    return 0


def cmd_apply(a):
    man = edit.apply(a.asset, a.edited, a.out, a.force)
    for w in man["warnings"]:
        log.warning("%s", w)
    print(json.dumps(man["edits"], indent=1, ensure_ascii=False))
    log.info("%d cuboids, %d bones -> %s", man["counts"]["cuboids"], man["counts"]["bones"], a.out)
    return 0


def cmd_evaluate(a):
    r, why = edit.evaluate(a.asset, a.prototype, conf.load(a.config), a.out)
    print(json.dumps(r["summary"], indent=1))
    for x in why:
        log.warning("needs review: %s", x)
    return EXIT_NEEDS_REVIEW if why else 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="model_factory", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("-v", "--verbose", action="store_true")
    s = p.add_subparsers(dest="cmd", required=True)
    c = s.add_parser("design", help="from pictures and words to a checked design")
    w = c.add_subparsers(dest="what", required=True)
    b = w.add_parser("brief", help="collect pictures, measurements and text for whoever writes the design")
    b.add_argument("--out", required=True, help="a new folder")
    b.add_argument("--id", required=True, help="such as mymod:statue")
    b.add_argument("--image", action="append", metavar="[VIEW=]FILE",
                   help=f"repeat for more pictures. VIEW is one of {', '.join(analyze.VIEWS)}; front when left out")
    b.add_argument("--text", help="the description, in any language")
    b.add_argument("--text-file")
    b.add_argument("--height", type=float, help="height of the finished model in pixels (16 = 1 block), for the ruler")
    b.add_argument("--analyzer", choices=list(analyze.ANALYZERS), default="session",
                   help="session: Claude Code or a person writes the design. command: a program on this computer does")
    b.add_argument("--command", help="for --analyzer command: program and arguments; the path of brief.json is added")
    b = w.add_parser("measure", help="read sizes, outline and colours off a picture")
    b.add_argument("image")
    b.add_argument("--height", type=float)
    b.add_argument("--ruler", metavar="FILE", help="save the picture with a grid in design units")
    b.add_argument("--force", action="store_true")
    b = w.add_parser("check", help="check a design without building it")
    b.add_argument("design")
    c.set_defaults(run=cmd_design)
    c = s.add_parser("generate", help="design in; Blender scene, asset, resource pack, .bbmodel and pictures out")
    c.add_argument("design")
    c.add_argument("--out", help="default: 'generated' next to the design")
    c.add_argument("--quality", choices=list(conf.QUALITY), default="standard", help="for mesh shapes; cuboids are always exact")
    c.add_argument("--blend", choices=["ask", "use", "replace"], default="ask",
                   help="when model.blend was edited: stop, build from it, or make it again and keep yours under another name")
    c.add_argument("--jobs", type=int, default=0, help="processes to use; the result does not depend on it")
    c.set_defaults(run=cmd_generate)
    c = s.add_parser("improve", help="nudge a design until it follows its pictures best, and list what is left to do")
    c.add_argument("design")
    c.add_argument("--out", help="default: 'improved' next to the design")
    c.add_argument("--rounds", type=int, default=4, help="at most this many passes over all parts")
    c.add_argument("--minutes", type=float, default=10, help="time limit for the search")
    c.add_argument("--quality", choices=list(conf.QUALITY), default="standard", help="for mesh shapes; cuboids are always exact")
    c.add_argument("--jobs", type=int, default=0, help="processes to use; the result does not depend on it")
    c.set_defaults(run=cmd_improve)
    c = s.add_parser("rig", help="give bones to a model that has none")
    w = c.add_subparsers(dest="what", required=True)
    for name, text in (("suggest", "find joints in the shape and write a rig to correct; for a design, a copy with bones"),
                       ("check", "try a rig on its model and show which bone carries what")):
        b = w.add_parser(name, help=text)
        b.add_argument("model", help="glb, gltf, obj, blend" + (", or a design.yaml" if name == "suggest" else ""))
        if name == "check":
            b.add_argument("rig")
        else:
            b.add_argument("--template", choices=autorig.TEMPLATES, default="auto")
            b.add_argument("--spine", type=int, help="bones of the trunk")
            b.add_argument("--segments", type=int, help="bones of a tail, a wing or a long body")
            b.add_argument("--out", help="default: NAME.rig.yaml next to the model, NAME.rigged.yaml for a design")
        b.add_argument("--picture", metavar="FILE", help="the model coloured by bone" + (" (default: next to the rig)" if name == "suggest" else ""))
        b.add_argument("--config", help="the config the model is converted with, for its direction and size")
        b.add_argument("--height", type=float, help="without --config: blocks")
        b.add_argument("--forward", help="without --config: the axis the model faces, such as -z")
        b.add_argument("--force", action="store_true")
    c.set_defaults(run=cmd_rig)
    c = s.add_parser("animate", help="motions for an asset: a motion file to edit, the clips, and pictures of them")
    w = c.add_subparsers(dest="what", required=True)
    b = w.add_parser("suggest", help="write a motion file with what suits the skeleton")
    b.add_argument("asset")
    b.add_argument("--out", required=True, metavar="FILE")
    b.add_argument("--force", action="store_true")
    b = w.add_parser("apply", help="a copy of the asset with the clips of a motion file")
    b.add_argument("asset")
    b.add_argument("motion")
    b.add_argument("--out", required=True, metavar="DIR")
    b.add_argument("--force", action="store_true")
    b = w.add_parser("film", help="GIFs, a strip of poses, and an MP4 when ffmpeg is installed")
    b.add_argument("asset")
    b.add_argument("--clip", action="append")
    b.add_argument("--out", required=True, metavar="DIR")
    b.add_argument("--size", type=int, default=300)
    c.set_defaults(run=cmd_animate)
    c = s.add_parser("effect", help="fire, smoke, beams and so on for an asset, in time with its clips")
    w = c.add_subparsers(dest="what", required=True)
    b = w.add_parser("suggest", help="write an effect file, from a description when there is one")
    b.add_argument("asset")
    b.add_argument("--text", help="Japanese or English, such as '着地で衝撃波と土煙'. Name sockets by their id")
    b.add_argument("--text-file")
    b.add_argument("--out", required=True, metavar="FILE")
    b.add_argument("--force", action="store_true")
    b = w.add_parser("make", help="effects, textures and timelines of an effect file, as a resource and data pack")
    b.add_argument("asset")
    b.add_argument("effects")
    b.add_argument("--out", required=True, metavar="DIR")
    b.add_argument("--force", action="store_true", help="also replace files changed by hand; they are kept under another name")
    b = w.add_parser("film", help="GIFs, a strip of moments and an MP4 of clips and effects together")
    b.add_argument("asset")
    b.add_argument("pack", help="the folder written by effect make")
    b.add_argument("--timeline", action="append")
    b.add_argument("--out", required=True, metavar="DIR")
    b.add_argument("--size", type=int, default=320)
    c.set_defaults(run=cmd_effect)
    c = s.add_parser("make", help="model file in, finished asset, resource pack and .bbmodel out, in a folder next to it")
    c.add_argument("input", nargs="*")
    c.add_argument("--quality", choices=list(conf.QUALITY), default="standard", help="finer takes longer; see README")
    c.add_argument("--height", type=float, help="blocks")
    c.add_argument("--forward", help="the axis the model faces, such as -z")
    c.add_argument("--jobs", type=int, default=0, help="processes to use; the result does not depend on it")
    c.add_argument("--rig", metavar="TEMPLATE|FILE", help="give a model without bones a skeleton: auto, another template, or a rig file")
    c.add_argument("--motion", metavar="auto|FILE", help="make it move: auto for what suits its skeleton, or a motion file")
    c.add_argument("--redo", action="store_true", help="suggest new settings; the old config.yaml is kept under another name")
    c.add_argument("--ask", action="store_true", help="ask for everything, in Japanese; used by the double-click launchers")
    c.set_defaults(run=cmd_make)
    c = s.add_parser("pipeline", help="everything in one go, from pictures, words, a design or a 3D model; goes on where it stopped")
    c.add_argument("input", nargs="*", metavar="[VIEW=]FILE", help="pictures, or one 3D model, or one design.yaml. Left out: go on with what is in --out")
    c.add_argument("--out", required=True, metavar="DIR")
    c.add_argument("--text", help="what it should look like, when there is no 3D model")
    c.add_argument("--text-file")
    c.add_argument("--id", help="such as mymod:statue")
    c.add_argument("--quality", choices=list(conf.QUALITY))
    c.add_argument("--height", type=float, help="blocks for a 3D model; pixels (16 = 1 block) for a design from pictures")
    c.add_argument("--style", choices=list(remake.STYLES), help="for a 3D model. remake (default): design it anew as a Minecraft model, with the file as the reference; trace: follow its surface with many small cuboids")
    c.add_argument("--forward", help="the axis a 3D model faces, such as -z")
    c.add_argument("--analyzer", choices=list(analyze.ANALYZERS))
    c.add_argument("--command", help="for --analyzer command")
    c.add_argument("--auto", action="store_true", help="let Claude Code on this computer write the design and correct it after looking at it; counts against your Claude plan")
    c.add_argument("--rounds", type=int, choices=range(0, 7), help="with --auto: how often it compares its design with the original (default 2)")
    c.add_argument("--ask", metavar="TEXT", help="have Claude Code change the finished design, such as: make the horns longer")
    c.add_argument("--ask-picture", metavar="FILE", action="append", help="with --ask: a picture that shows what is wrong; may be given several times")
    c.add_argument("--improve", action="store_true", help="also search for a design that follows the pictures better")
    c.add_argument("--rig", metavar="auto|TEMPLATE|none")
    c.add_argument("--motion", metavar="auto|FILE|none")
    c.add_argument("--effects", metavar="TEXT|FILE", help="a description, or an effects.yaml; with --auto also: auto")
    c.add_argument("--sounds", metavar="TEXT|FILE", help="a sounds.yaml; with --auto also a description, or auto")
    c.add_argument("--mob", metavar="TEXT|FILE|auto", help="make it a living mob: auto, a mob.yaml, or with --auto a description of how it behaves")
    c.add_argument("--project", metavar="DIR", help="the mod project it is meant for")
    c.add_argument("--name", help="its id in that project (default: the mod's namespace)")
    c.add_argument("--write", action="store_true", help="copy into the project; without it only the plan is shown")
    c.add_argument("--until", metavar="STEP", help="stop after this step")
    c.add_argument("--redo", metavar="STEP", help="do this step and all after it again")
    c.add_argument("--jobs", type=int, default=0)
    c.set_defaults(run=cmd_pipeline)
    c = s.add_parser("sound", help="make the sounds of a model from a sounds.yaml").add_subparsers(dest="what", required=True).add_parser("make")
    c.add_argument("asset")
    c.add_argument("sounds", help="sounds.yaml; docs/SOUNDS.md tells how to write one")
    c.add_argument("--out", required=True, help="the folder with pack/; sounds/ to listen to goes next to it")
    c.set_defaults(run=cmd_sound)
    c = s.add_parser("mob", help="make a living mob of a finished model").add_subparsers(dest="what", required=True).add_parser("make")
    c.add_argument("asset")
    c.add_argument("settings", nargs="?", help="mob.yaml; without it everything comes from the model (docs/MOB.md)")
    c.add_argument("--out", required=True, help="the folder with pack/")
    c.set_defaults(run=cmd_mob)
    c = s.add_parser("studio", help="all of it in the browser: upload, settings, progress and result")
    c.add_argument("--folder", default="~/ModelStudio", help="where the models are kept (default: ~/ModelStudio)")
    c.add_argument("--port", type=int, default=8765)
    c.add_argument("--no-browser", action="store_true", help="only print the address")
    c.set_defaults(run=lambda a: studio.serve(a.folder, a.port, not a.no_browser))
    c = s.add_parser("play", help="opens Minecraft with a finished model and all its motions, for a last look")
    c.add_argument("result", help="folder written by pipeline, generate or make")
    c.set_defaults(run=lambda a: studio.play(a.result))
    c = s.add_parser("deploy", help="put a result into a mod project; shows the plan first")
    c.add_argument("result", help="folder written by generate, make or pipeline")
    c.add_argument("project", help="folder of the mod project")
    c.add_argument("--name", help="another id, such as mymod:statue")
    c.add_argument("--write", action="store_true", help="carry out the plan; without it nothing is written")
    c.add_argument("--dry-run", action="store_true", help="show the plan only, which is the default")
    c.add_argument("--force", action="store_true", help="replace files of others too; they are kept in model_engine_backup/")
    c.add_argument("--no-java", action="store_true", help="write no class for a mob")
    c.set_defaults(run=cmd_deploy)
    c = s.add_parser("doctor", help="show memory, processors and Blender as the tool sees them")
    c.set_defaults(run=cmd_doctor)
    c = s.add_parser("inspect", help="describe a prototype and suggest parts")
    c.add_argument("input")
    c.add_argument("--config")
    c.add_argument("--write-config", metavar="FILE", help="save an editable starting config")
    c.add_argument("--picture", metavar="FILE", help="save a picture that shows and names the suggested parts")
    c.add_argument("--split", choices=["auto", "nodes"], default="auto",
                   help="without --config: suggest parts by bones and thin details, or one part per object")
    c.add_argument("--quality", choices=list(conf.QUALITY), default="standard", help="without --config: how fine")
    c.add_argument("--height", type=float, help="without --config: make the model this many blocks high")
    c.add_argument("--forward", help="without --config: the axis the prototype faces, such as -z")
    c.add_argument("--force", action="store_true")
    c.set_defaults(run=cmd_inspect)
    c = s.add_parser("convert", help="convert a prototype into a cuboid asset")
    c.add_argument("input")
    c.add_argument("--config")
    c.add_argument("--out", required=True)
    c.add_argument("--force", action="store_true", help="replace an asset this tool made earlier")
    c.add_argument("--jobs", type=int, default=0, help="processes to use; the result does not depend on it")
    c.set_defaults(run=cmd_convert)
    c = s.add_parser("preview", help="render an asset")
    c.add_argument("asset")
    c.add_argument("--views", default=",".join(VIEWS))
    c.add_argument("--out")
    c.add_argument("--size", type=int, default=512)
    c.add_argument("--clip", help="pose from this animation instead of the rest pose")
    c.add_argument("--time", type=float, default=0.0, help="seconds into the clip")
    c.set_defaults(run=cmd_preview)
    c = s.add_parser("validate", help="check schema and references")
    c.add_argument("asset", help="folder of a model, or a .vfx.json or .timeline.json file")
    c.set_defaults(run=cmd_validate)
    c = s.add_parser("motion", help="check clips for parting joints, collisions, sudden turns and loop jumps")
    c.add_argument("asset")
    c.add_argument("--clip", action="append")
    c.add_argument("--fps", type=int, default=60)
    c.set_defaults(run=cmd_motion)
    c = s.add_parser("apply", help="take over changes made in Blockbench to an exported asset")
    c.add_argument("asset", help="the asset that was exported")
    c.add_argument("edited", help="the .bbmodel saved by Blockbench")
    c.add_argument("--out", required=True, help="folder of the new asset; the exported one stays as it is")
    c.add_argument("--force", action="store_true")
    c.set_defaults(run=cmd_apply)
    c = s.add_parser("evaluate", help="compare an asset, edited or not, with its prototype from ten sides and in motion")
    c.add_argument("asset")
    c.add_argument("prototype")
    c.add_argument("--config", help="the config the asset was converted with")
    c.add_argument("--out", help="folder for quality.png and quality.json (default: preview/ of the asset)")
    c.set_defaults(run=cmd_evaluate)
    c = s.add_parser("export", help="write another format")
    c.add_argument("asset")
    c.add_argument("--format", choices=["bbmodel"], required=True)
    c.add_argument("--out")
    c.add_argument("--force", action="store_true")
    c.set_defaults(run=cmd_export)
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO, stream=sys.stderr,
                        format="%(levelname)s %(message)s", force=True)
    logging.getLogger("PIL").setLevel(logging.WARNING)
    try:
        return a.run(a)
    except FactoryError as e:
        log.error("%s", e)
        return e.exit_code
