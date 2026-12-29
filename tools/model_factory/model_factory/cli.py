"""python -m model_factory inspect|convert|preview|validate|motion|export

Exit codes: 0 ok, 1 other error, 2 wrong usage, 3 bad input, 4 bad config, 5 output refused, 6 invalid asset,
7 not implemented yet, 10 converted but below the quality thresholds.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

import yaml

from . import __version__, animation, asset, bbmodel, convert, performance
from . import config as conf
from .errors import EXIT_NEEDS_REVIEW, FactoryError, OutputError
from .render import VIEWS, Frame, render

log = logging.getLogger("model_factory")


def _refuse(path: Path, force):
    if path.exists() and not force:
        raise OutputError(f"{path} already exists; pass --force to replace it")
    path.parent.mkdir(parents=True, exist_ok=True)


def cmd_inspect(a):
    cfg = conf.load(a.config)
    info = convert.inspect(a.input, cfg)
    if a.write_config:
        p = Path(a.write_config)
        _refuse(p, a.force)
        start = {"schemaVersion": 1, "id": cfg["id"], "mode": "detailed_cuboid", "seed": 0, "input": cfg["input"],
                 "defaults": cfg["defaults"], "parts": [{"id": q["id"], "match": q["match"]} for q in info["parts"]]}
        p.write_text("# Automatic part split. Edit match rules and add per-part settings; see tools/model_factory/README.md\n"
                     + yaml.safe_dump(start, sort_keys=False, allow_unicode=True), "utf-8", newline="\n")
        log.info("wrote %s", p)
    print(json.dumps(info, indent=1, ensure_ascii=False))
    return 0


def cmd_convert(a):
    man = convert.convert(a.input, conf.load(a.config), a.out, a.force)
    for w in man["warnings"]:
        log.warning("%s", w)
    for v, x in man["views"].items():
        log.info("view %-12s IoU %.3f  colour dE %.1f", v, x["iou"], x["color_delta_e"])
    log.info("%d cuboids, %d bones -> %s", man["counts"]["cuboids"], man["counts"]["bones"], a.out)
    if man["status"] != "ok":
        for r in man["reasons"]:
            log.warning("needs review: %s", r)
        return EXIT_NEEDS_REVIEW
    return 0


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
    if d["animations"]:
        log.warning("animations are not part of the .bbmodel export: %s", ", ".join(d["animations"]))
    out.write_text(json.dumps(bbmodel.export(d, root), ensure_ascii=False, allow_nan=False), "utf-8", newline="\n")
    log.info("wrote %s", out)
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="model_factory", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("-v", "--verbose", action="store_true")
    s = p.add_subparsers(dest="cmd", required=True)
    c = s.add_parser("inspect", help="describe a prototype and suggest parts")
    c.add_argument("input")
    c.add_argument("--config")
    c.add_argument("--write-config", metavar="FILE", help="save an editable starting config")
    c.add_argument("--force", action="store_true")
    c.set_defaults(run=cmd_inspect)
    c = s.add_parser("convert", help="convert a prototype into a cuboid asset")
    c.add_argument("input")
    c.add_argument("--config")
    c.add_argument("--out", required=True)
    c.add_argument("--force", action="store_true", help="replace an asset this tool made earlier")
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
