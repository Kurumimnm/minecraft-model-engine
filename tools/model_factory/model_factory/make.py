"""One step from a model file to a finished asset, for a person at their own computer.

Everything goes into one folder next to the model:
  config.yaml   the settings, written once and then yours to edit; run again to use the changes
  parts.png     the suggested parts and their names
  asset/        the converted model
  pack/         the same as a resource pack, ready to be copied into resourcepacks/
  *.bbmodel     for Blockbench
"""
from __future__ import annotations

import json
import logging
import shutil
import sys
import time
from pathlib import Path

import yaml

from . import animate, asset, autorig, bbmodel, convert, hitbox, machine, skeleton
from . import config as conf
from .errors import FactoryError, InputError

log = logging.getLogger("model_factory")
QUALITY = conf.QUALITY
KINDS = (".glb", ".gltf", ".obj", ".blend")


def start_config(cfg, info, keep_mode=False):
    """The text of an editable config with one entry per suggested part."""
    start = {"schemaVersion": 1, "id": cfg["id"], "mode": cfg["mode"] if keep_mode else "detailed_cuboid", "seed": 0,
             "input": cfg["input"], "texture": cfg["texture"], "joints": cfg["joints"], **({"rig": "rig.yaml"} if cfg["rig"] else {}), "defaults": cfg["defaults"],
             **({"quality": {"fineness": cfg["quality"]["fineness"]}} if cfg["quality"]["fineness"] != 1 else {}),
             "parts": [{"id": q["id"], "match": q["match"], **q["settings"]} for q in info["parts"]]}
    return ("# Automatic part split. Edit match rules and add per-part settings; see tools/model_factory/README.md\n"
            + yaml.safe_dump(start, sort_keys=False, allow_unicode=True))


def fresh(quality="standard", height=None, forward=None, split=True, name=None):
    """Settings for a model nobody has looked at yet."""
    data = {"mode": "detailed_cuboid", "auto": {"split": split, **QUALITY[quality]},
            "quality": {"fineness": QUALITY[quality].get("detail", 1.0)},
            "texture": {"sampling": "dominant"}, "joints": {"fill": True, "regroup": True},
            "input": {k: v for k, v in (("target_height", height), ("forward", forward),
                                        ("origin", height and "bottom_center")) if v}}
    if name:
        data["id"] = name
    return conf.parse(data)


def look(config, height, forward):
    """How a model is turned and scaled: as in its config, or as `make` does it."""
    return conf.load(config) if config else fresh(height=height, forward=forward)


def _rig(path, cfg, which, work):
    """Writes work/rig.yaml and its picture, and puts the rig into the config."""
    file = work / "rig.yaml"
    if which in autorig.TEMPLATES:
        rig, notes, info = autorig.suggest(convert.Prototype(path, cfg), which)
        for n in notes:
            log.warning("rig: %s", n)
        text = autorig.text(rig)
        log.info("skeleton: %s with %d bones; see rig.png, correct rig.yaml and run again if a joint is off", info["template"], len(rig["bones"]))
    else:
        rig = skeleton.read(which)
        text = Path(which).read_text("utf-8")
    if not (Path(which).exists() and file.exists() and file.samefile(which)):
        _keep(file, text)
    file.write_text(text, "utf-8", newline="\n")
    cfg["rig"] = rig
    proto = convert.Prototype(path, cfg)
    skeleton.picture(proto, skeleton.parse(rig), work / "rig.png")


def _motion(work, c, which):
    """Puts a motion file into work/motion.yaml and names it in config.yaml. The rest of the config stays as it is."""
    file = work / "motion.yaml"
    if which != "auto":
        spec = animate.read(which)
        if not (file.exists() and file.samefile(which)):
            text = Path(which).read_text("utf-8")
            if any("from" in x for x in spec["clips"]):     # its paths start somewhere else
                text = yaml.safe_dump(spec, sort_keys=False, allow_unicode=True)
            _keep(file, text)
            file.write_text(text, "utf-8", newline="\n")
    told = "auto" if which == "auto" and not file.exists() else "motion.yaml"
    if which == "auto" and file.exists():
        log.info("using the motions in %s; delete the file to get new ones", file)
    lines = [x for x in c.read_text("utf-8").splitlines() if not x.startswith("animate:")]
    c.write_text("\n".join([*lines, f"animate: {told}"]) + "\n", "utf-8", newline="\n")


def _keep(file, text):
    if file.exists() and file.read_text("utf-8") != text:
        n = 1
        while (old := file.with_name(f"{file.stem}.old{n}{file.suffix}")).exists():
            n += 1
        file.rename(old)
        log.info("kept the previous %s as %s", file.name, old.name)


def _pack(folder, root, d):
    shutil.rmtree(folder, ignore_errors=True)
    space, name = d["id"].split(":")
    to = folder / "assets" / space / "model_engine" / name
    shutil.copytree(root, to, ignore=shutil.ignore_patterns("preview", "editable", "manifest.json"))
    (folder / "pack.mcmeta").write_text(json.dumps(
        {"pack": {"description": d["id"], "min_format": 82, "max_format": 9999}}), "utf-8", newline="\n")      # good for resources and for data
    hitbox.add(folder, root)


def make(path, quality="standard", height=None, forward=None, jobs=0, redo=False, out=None, rig=None, motion=None):
    """(manifest, folder). An existing config.yaml is used as it is, unless redo asks for a new one."""
    path = Path(path)
    if path.suffix.lower() not in KINDS:
        raise InputError(f"{path.name}: expected one of {', '.join(KINDS)}")
    if not path.is_file():
        raise InputError(f"no such file: {path}")
    work = Path(out) if out else path.with_name(path.stem + "_cuboid")
    work.mkdir(parents=True, exist_ok=True)
    c = work / "config.yaml"
    began = time.monotonic()
    if c.exists() and not redo:
        log.info("using the settings in %s; quality, height and direction come from there", c)
        if rig and not conf.load(c)["rig"]:
            raise InputError(f"{c} was made without a skeleton; pass --redo to make new settings with one")
    else:
        cfg = fresh(quality, height, forward, name=f"local:{conf.slug(path.stem)}")
        log.info("looking at %s", path.name)
        if rig:
            _rig(path, cfg, rig, work)
        info = convert.inspect(path, cfg, work / "parts.png")
        for w in info["warnings"]:
            log.warning("%s", w)
        if c.exists():                      # never lose settings a person may have edited
            n = 1
            while (old := work / f"config.old{n}.yaml").exists():
                n += 1
            c.rename(old)
            log.info("kept the previous settings as %s", old.name)
        c.write_text(start_config(cfg, info), "utf-8", newline="\n")
    if motion:
        _motion(work, c, motion)
    use = jobs or machine.jobs()
    log.info("converting with %d processes; detailed models take minutes", use)
    root = work / "asset"
    man = convert.convert(path, conf.load(c), root, True, use)
    d = asset.read(root)
    _pack(work / "pack", root, d)
    if conf.load(c)["animate"] == "auto":   # from now on a file to edit
        body = animate.Body(d)
        (work / "motion.yaml").write_text(animate.text(animate.suggest(body), body), "utf-8", newline="\n")
        _motion(work, c, "auto")
    if motion:
        animate.film(d, root, list(d["animations"]), work / "motions", infos={k: x.get("made") for k, x in man["animations"].items()})
    clips = {n: asset.read_clip(d, root, n) for n in d["animations"]}
    (work / f"{conf.slug(path.stem)}.bbmodel").write_text(
        json.dumps(bbmodel.export(d, root, clips), ensure_ascii=False, allow_nan=False), "utf-8", newline="\n")
    log.info("finished in %.0f s", time.monotonic() - began)
    return man, work


# ---------------------------------------------------------------- questions for a double-clicked launcher

def _ask(text, default):
    try:
        return input(f"{text} [{default}]: ").strip().strip("'\"") or str(default)
    except EOFError:
        return str(default)


def _unquote(s):
    """A path as the terminal delivers it when a file is dragged in."""
    s = s.strip()
    if len(s) > 1 and s[0] == s[-1] and s[0] in "'\"":
        return s[1:-1]
    if sys.platform != "win32" and not Path(s).exists():
        s = s.replace("\\\\", "\0").replace("\\", "").replace("\0", "\\")
    return s


def talk(paths):
    """Asks in Japanese for what is missing, converts, and says where the result is. Returns the exit code."""
    for s in (sys.stdout, sys.stderr, sys.stdin):       # an old Windows console would stop at the first Japanese letter
        if hasattr(s, "reconfigure"):
            s.reconfigure(errors="replace") if s.isatty() else s.reconfigure(encoding="utf-8", errors="replace")
    if not paths:
        paths = [_unquote(input("変換するモデル（.glb .gltf .obj .blend）をここにドラッグして、Enterを押してください: "))]
    m = machine.describe()
    if m["memory_gb"]:
        print(f"このPC: メモリ {m['memory_gb']} GB（空き {m['free_gb']} GB）、CPU {m['processors']} スレッド")
    worst = 0
    for p in map(Path, paths):
        print(f"\n== {p.name}")
        have = (p.with_name(p.stem + "_cuboid") / "config.yaml").exists()
        redo = False
        if have:
            redo = _ask("前回の設定があります。1: そのまま使う  2: 設定を作り直す", 1) == "2"
        kind, height = "standard", None
        if not have or redo:
            names = list(QUALITY)
            pick = _ask("品質 1: 標準  2: 高い（直方体が約4倍、時間も数倍）", 1)
            kind = names[int(pick) - 1] if pick in ("1", "2") else names[0]
            try:
                height = float(_ask("ゲーム内での高さ（ブロック）", 2))
            except ValueError:
                height = 2.0
                print("数字ではないので、2ブロックにします。")
        try:
            man, work = make(p, kind, height, redo=redo)
        except (FactoryError, MemoryError) as e:
            print(f"変換できませんでした: {e or 'メモリが足りません'}")
            worst = max(worst, getattr(e, "exit_code", 1))
            continue
        n = man["counts"]
        print(f"完了: 直方体 {n['cuboids']}個、骨 {n['bones']}本\n保存先: {work.resolve()}")
        print("見た目の比較は asset/preview/quality.png、細かい設定は config.yaml にあります。")
        print("前後が逆のときは、config.yaml の forward を -z に変えて、もう一度変換してください。")
        if man["status"] != "ok":
            print(f"品質の基準に届かない所が {len(man['reasons'])}件あります。画像で確かめてください。")
    return worst
