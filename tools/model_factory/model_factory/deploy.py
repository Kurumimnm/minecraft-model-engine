"""Puts a finished model into a mod project: shows first what would happen, and never replaces somebody else's file.

The result of `generate`, `make` or `pipeline` holds a pack; its files go to src/main/resources of the project. What was
put there is written down next to the result (deploy.json), so that the next time a file of ours can be told from one
that was changed in the project or belongs to somebody else.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import tomllib
from pathlib import Path

from . import asset, hitbox, mob, performance, sounds
from . import config as conf
from .errors import InputError, OutputError, ValidationError

log = logging.getLogger("model_factory")
ENGINE, GAME, LOADER = "model_engine", "26.3", "26.3.0"
TOML = "META-INF/neoforge.mods.toml"


def _sha(b):
    return hashlib.sha256(b).hexdigest()


def project(path):
    """What can be told about a mod project: its resources folder, mod ids, versions, and what does not fit."""
    root = Path(path).resolve()
    if not root.is_dir():
        raise InputError(f"no such folder: {path}")
    res = root / "src" / "main" / "resources"
    tomls = [p for p in (res / TOML, root / "src/main/templates" / TOML) if p.is_file()]
    gradle = [p for p in (root / "build.gradle", root / "build.gradle.kts", root / "gradle.properties") if p.is_file()]
    if not tomls:
        sub = sorted(p.parents[4].relative_to(root).as_posix() for p in root.glob(f"*/src/main/*/{TOML}"))
        raise InputError(f"{path} is no NeoForge mod project: {TOML} is missing in src/main/resources and src/main/templates"
                         + (f". Did you mean {', '.join(sub)}?" if sub else ""))
    words = "\n".join(p.read_text("utf-8", "replace") for p in gradle)
    props = dict(re.findall(r"^\s*([\w.]+)\s*=\s*['\"]?([^'\"\n]+?)['\"]?\s*$", words, re.M))

    def fill(s):
        return re.sub(r"\$\{(\w+)\}", lambda m: props.get(m.group(1), m.group(0)), s)

    text = fill(tomls[0].read_text("utf-8", "replace"))
    try:
        d = tomllib.loads(text)
        mods = [m["modId"] for m in d.get("mods", []) if "modId" in m]
        needs = {x.get("modId") for v in d.get("dependencies", {}).values() for x in (v if isinstance(v, list) else [v])}
    except (tomllib.TOMLDecodeError, AttributeError, TypeError) as e:
        raise InputError(f"{tomls[0]} cannot be read: {e}") from e
    if not mods:
        raise InputError(f"{tomls[0]} names no mod")
    notes = []
    if ENGINE not in needs and ENGINE not in mods:
        notes.append(f"the project does not depend on {ENGINE} yet; add it to {TOML} and to the dependencies of Gradle (docs/GUIDE.md, 4)")
    loader = next((v for k, v in props.items() if k in ("neo_version", "neoforge_version", "version") and re.match(r"\d+\.\d+\.\d+", v) and not k.startswith("mod")), None)
    if loader is None:
        notes.append(f"the NeoForge version of the project was not found; the engine is made for {LOADER}.x")
    elif not loader.startswith(LOADER + "."):
        notes.append(f"the project uses NeoForge {loader}; the engine is made for {LOADER}.x")
    return {"root": root, "resources": res, "package": _package(root, props), "mods": mods, "neoforge": loader, "notes": notes}


def _package(root, props):
    """Where the classes of the mod are: next to the one with @Mod."""
    for p in sorted((root / "src" / "main" / "java").rglob("*.java")):
        text = p.read_text("utf-8", "replace")
        if re.search(r"^\s*@Mod\(", text, re.M) and "extends ModelMob" not in text and (m := re.search(r"^package\s+([\w.]+)\s*;", text, re.M)):
            return m[1]
    g = props.get("mod_group_id") or props.get("group") or ""
    return g if re.fullmatch(r"[a-z_]\w*(\.[a-z_]\w*)*", g) else None


def _source(path):
    """(folder of the result, its pack) for what generate, make, pipeline or `effect make` wrote."""
    p = Path(path)
    for c in (p, p / "generated", p / "model"):
        if (c / "pack" / "assets").is_dir():
            return c, c / "pack"
    if (p / "assets").is_dir():
        return p.parent if p.name == "pack" else p, p
    raise InputError(f"{path} holds no pack; give the folder written by generate, make or pipeline")


def _rename(x, old, new):
    """ids inside the files: ns:name, ns:name/..., ns:textures/vfx/name/..."""
    if isinstance(x, dict):
        return {k: _rename(v, old, new) for k, v in x.items()}
    if isinstance(x, list):
        return [_rename(v, old, new) for v in x]
    if isinstance(x, str):
        (a, b), (c, d) = old, new
        for was, now in ((f"{a}:{b}", f"{c}:{d}"), (f"{a}:textures/vfx/{b}", f"{c}:textures/vfx/{d}")):
            if x == was or x.startswith(was + "/"):
                return now + x[len(was):]
        was, now = (sounds.space(":".join(i)) for i in (old, new))
        if x.startswith(was + ":"):
            return now + x[len(was):]
    return x


def files(pack, name=None, title=None):
    """{path below resources: bytes} under a new id, and the id. Every file is checked."""
    pack = Path(pack)
    models = sorted(p for p in pack.glob("assets/*/model_engine/**/model.json") if p.parent.name not in ("lod1", "lod2"))
    if len(models) != 1:
        raise InputError(f"{pack} holds {len(models)} models; one is expected")
    d = asset.read(models[0].parent)
    asset.validate(d, models[0].parent)
    parts = models[0].parent.relative_to(pack / "assets").parts
    old = parts[0], "/".join(parts[2:])
    new = tuple((name or ":".join(old)).split(":")) if name is None or ":" in name else ()
    if len(new) != 2 or not conf.ID.fullmatch(":".join(new)) or ".." in new[1]:
        raise InputError(f"a model is called mymod:statue in lower case, not '{name}'")
    out = {}
    for p in sorted(q for q in pack.rglob("*") if q.is_file()):
        rel = p.relative_to(pack).as_posix()
        if rel == "pack.mcmeta" or ".old" in p.name:
            continue
        for a, b in ((f"assets/{old[0]}/model_engine/{old[1]}", f"assets/{new[0]}/model_engine/{new[1]}"),
                     (f"assets/{old[0]}/textures/vfx/{old[1]}", f"assets/{new[0]}/textures/vfx/{new[1]}"),
                     (f"data/{old[0]}/model_engine/{old[1]}", f"data/{new[0]}/model_engine/{new[1]}"),
                     *((f"assets/{sounds.space(':'.join(old))}{x}", f"assets/{sounds.space(':'.join(new))}{x}") for x in ("/sounds.json", "/sounds"))):
            if rel == a or rel.startswith(a + "/"):
                to = b + rel[len(a):]
                break
        else:
            raise InputError(f"{rel} does not belong to {':'.join(old)}; only files of one model are placed")
        data = p.read_bytes()
        if p.name.endswith((".vfx.json", ".timeline.json")):
            performance.validate(p)
        if p.suffix == ".json" and old != new:
            data = (json.dumps(_rename(json.loads(data), old, new), ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n").encode()
        out[to] = data
    if not any(rel.startswith("data/") and rel.endswith("/hitbox.json") for rel in out):      # made before there were hitboxes
        for rel, data in hitbox.files(models[0].parent).items():
            if old != new:
                data = (json.dumps(_rename(json.loads(data), old, new), separators=(",", ":")) + "\n").encode()
            out[rel.replace(f"/{old[0]}/model_engine/{old[1]}/", f"/{new[0]}/model_engine/{new[1]}/")] = data
    if f"data/{new[0]}/model_engine/{new[1]}/mob.json" in out:
        out.update(mob.extras(":".join(new), d, models[0].parent, title))
    return out, ":".join(new), d


def _home(p, rel):
    """Everything goes below the resources, except for the class of a mob."""
    return p / "src" / "main" / rel if rel.startswith("java/") else p / "src" / "main" / "resources" / rel


def plan(source, target, name=None, code=True):
    """What would happen, without touching anything."""
    home, pack = _source(source)
    p = project(target)
    if name is None:                        # into the namespace of the mod, unless the model already has one of its ids
        space = next(iter(pack.glob("assets/*/model_engine"))).parent.name
        m = next(q for q in sorted(pack.glob("assets/*/model_engine/**/model.json")) if q.parent.name not in ("lod1", "lod2"))
        name = f"{space if space in p['mods'] else p['mods'][0]}:{m.parent.relative_to(m.parents[len(m.relative_to(pack).parts) - 4]).as_posix()}"
    about = home / "mob.report.json"
    title = json.loads(about.read_text("utf-8")).get("name") if about.is_file() else None
    out, ident, d = files(pack, name, title)
    notes = list(p["notes"])
    if code and any(n.endswith("/mob.json") for n in out):
        space = ident.split(":")[0]
        if space in p["mods"] and p["package"]:
            n, text = mob.java(ident, space, p["package"] + ".mob", title)
            out["/".join(["java", *p["package"].split("."), "mob", n])] = text.encode()
        else:
            notes.append("no class was written for the mob: " + ("its namespace is not one of the mods of the project" if space not in p["mods"] else "no class with @Mod was found") + ". docs/MOB.md shows how to write it")
    record = home / "deploy.json"
    try:
        past = json.loads(record.read_text("utf-8")) if record.is_file() else {}
    except (OSError, ValueError):
        past = {}
    mine = past.get(str(p["root"]), {}).get("files", {})
    todo = {k: [] for k in ("new", "update", "same", "conflict", "remove", "left")}
    for rel, data in out.items():
        to, res = _home(p["root"], rel), p["root"] / "src" / "main"
        if not to.resolve().is_relative_to(p["root"]):
            raise OutputError(f"{to} leads out of the project")
        if to.is_dir() or any(q.is_file() for q in to.parents if q.is_relative_to(res)):
            raise OutputError(f"{to} cannot be written: a folder or file of the same name is in the way")
        if not to.exists():
            todo["new"].append(rel)
        else:
            now = _sha(to.read_bytes())
            if rel.startswith("java/") and now not in (_sha(data), mine.get(rel)):
                todo["left"].append(rel)            # a class belongs to whoever works on it
                continue
            todo["same" if now == _sha(data) else "update" if now == mine.get(rel) else "conflict"].append(rel)
    for rel, sha in mine.items():           # ours from last time, and not needed any more
        to = _home(p["root"], rel)
        if rel not in out and to.is_file() and to.resolve().is_relative_to(p["root"]):
            todo["remove" if _sha(to.read_bytes()) == sha else "left"].append(rel)
    if ident.split(":")[0] not in p["mods"]:
        notes.append(f"the namespace '{ident.split(':')[0]}' is not one of the project's mods ({', '.join(p['mods'])})")
    notes += [f"{rel} was changed in the project; it stays as it is" if rel in out else f"{rel} is no longer part of the model, but was changed in the project; it stays" for rel in todo["left"]]
    return {"id": ident, "project": str(p["root"]), "mods": p["mods"], "neoforge": p["neoforge"], "todo": todo, "notes": notes, "use": _use(ident, d, out)}, out, record, past


def _use(ident, d, out):
    space, name = ident.split(":")
    lines = [n.split(f"/model_engine/{name}/", 1)[1].removesuffix(".timeline.json") for n in out if n.endswith(".timeline.json") and "/mob/" not in n]
    return {"model": f'Identifier.fromNamespaceAndPath("{space}", "{name}")', "clips": list(d["animations"]), "sockets": [s["id"] for s in d["sockets"]],
            "timelines": [f'Timelines.start(entity, Identifier.fromNamespaceAndPath("{space}", "{name}/{n}"), Target.NONE, listener)' for n in lines],
            **({"mob": f"/summon {ident}"} if any(n.startswith("java/") for n in out) else {}), "hitbox": f'new ModelHitboxes(this, Identifier.fromNamespaceAndPath("{space}", "{name}"))  // docs/GUIDE.md, chapter 4', "look": f"/modelviewer {ident}"}


def deploy(source, target, name=None, write=False, force=False, code=True):
    """The plan, carried out when `write` is set. One conflict stops everything, unless force keeps the old files aside."""
    r, out, record, past = plan(source, target, name, code)
    t, root = r["todo"], Path(r["project"])
    r["written"] = False
    if not write:
        return r
    if t["conflict"] and not force:
        raise OutputError(f"{len(t['conflict'])} files in the project differ and were not put there by this tool, for example {t['conflict'][0]}. "
                          "Nothing was written. Use another --name, or --force to replace them (the old ones are kept)")
    if t["conflict"]:                       # outside of the resources, or the copies would end up in the jar
        n = 1
        while (keep := root / "model_engine_backup" / str(n)).exists():
            n += 1
        for rel in t["conflict"]:
            (keep / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(_home(root, rel), keep / rel)
        r["backup"] = str(keep)
    for rel in [*t["new"], *t["update"], *t["conflict"]]:
        to = _home(root, rel)
        to.parent.mkdir(parents=True, exist_ok=True)
        h, tmp = tempfile.mkstemp(dir=to.parent, prefix=".deploy")
        try:
            with os.fdopen(h, "wb") as f:
                f.write(out[rel])
            os.chmod(tmp, 0o644)
            os.replace(tmp, to)
        except OSError as e:
            Path(tmp).unlink(missing_ok=True)
            raise OutputError(f"cannot write {to}: {e}") from e
    for rel in t["remove"]:
        _home(root, rel).unlink()
    out = {rel: data for rel, data in out.items() if rel not in t["left"]}
    for rel, data in out.items():
        if _sha(_home(root, rel).read_bytes()) != _sha(data):
            raise ValidationError(f"{rel} did not arrive as it was sent")
    past[str(root)] = {"id": r["id"], "files": {rel: _sha(data) for rel, data in out.items()}}
    asset.dump(record, past)
    r["written"] = True
    return r
