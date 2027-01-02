"""How a model lives as a mob: its strength, speed and behaviour, what of it strikes when, where it looks, how its feet stand.

    mob.yaml (or nothing) -> pack/{assets,data}/<namespace>/model_engine/<model>/mob.json, and a timeline for every attack

Whatever mob.yaml leaves open is taken from the model itself: its size, its bones, and how its motions move. The engine reads
the result (docs/GUIDE.md, chapter on mobs); deploy.py can also write the Java class for a mod.
"""
from __future__ import annotations

import io
import json
import logging
import math
import re
from pathlib import Path

import numpy as np
import yaml
from jsonschema import Draft202012Validator
from PIL import Image

from . import animation, asset, hitbox
from .body import Body, words
from .errors import ConfigError

log = logging.getLogger("model_factory")
STRIKES = {"attack", "bite", "slash", "claw", "swipe", "strike", "slam", "stomp", "punch", "kick", "headbutt", "sting", "whip", "sweep", "smash", "peck", "gore", "pounce", "ram", "lunge", "hit", "thrust",
           "stab", "swing", "pound", "crush", "snap", "tackle", "chop", "combo"}
NO_STRIKE = {"react", "reaction", "recoil", "hurt", "start", "end", "ready", "idle", "loop"}
DEATH = {"death", "die", "dying", "dead", "collapse", "defeat", "defeated"}
AIR = ("fly", "float", "hover", "glide", "swim")
PLAIN = ("kind", "flying", "health", "walk_speed", "chase_speed", "damage", "armor", "knockback_resistance", "sight", "cooldown", "experience")
CAMEL = {"walk_speed": "walkSpeed", "chase_speed": "chaseSpeed", "knockback_resistance": "knockbackResistance"}
FIELDS = (*PLAIN, "look", "feet")


def read(path) -> dict:
    try:
        d = yaml.safe_load(Path(path).read_text("utf-8"))
    except (OSError, UnicodeDecodeError) as e:
        raise ConfigError(f"cannot read mob settings: {e}") from e
    except yaml.YAMLError as e:
        raise ConfigError(f"mob settings are not valid YAML: {e}") from e
    return parse(d)


def parse(d):
    errs = [f"mob {'/'.join(map(str, e.absolute_path)) or '(top)'}: {e.message[:300]}" for e in Draft202012Validator(asset.schema("mob")).iter_errors(d)]
    if errs:
        raise ConfigError("; ".join(errs[:12]))
    for a in d.get("attacks", []):
        if ("from" in a) != ("to" in a) or "from" in a and a["from"] >= a["to"]:
            raise ConfigError(f"mob: attack '{a['clip']}' needs both from and to, and from has to come first")
    return d


def together(*specs):
    """Later ones win, entry by entry."""
    out = {"schemaVersion": 1}
    for s in specs:
        for k, v in (s or {}).items():
            out[k] = {**out.get(k, {}), **v} if k == "clips" else v
    return parse(out)


def text(spec):
    """As a file."""
    return yaml.safe_dump({"schemaVersion": 1, **spec}, allow_unicode=True, sort_keys=False)


def _named(part, name):
    return part == name or re.fullmatch(re.escape(name) + r"_\d+", part)


def _part(name, box, d):
    """The hitbox that is meant by the name of a part or bone: a bone without one belongs to the box of its parent."""
    parent = {b["id"]: b["parent"] for b in d["bones"]}
    at = name
    while at is not None:
        if any(_named(p, at) for p in box["parts"]):
            return at
        at = parent.get(at)
    if name in parent:                                      # or to the largest box that hangs on it
        rest, found = np.array(box["rest"]).reshape(-1, 6), []
        for p, r in zip(box["parts"], rest):
            x = p if p in parent else re.sub(r"_\d+$", "", p)
            while x is not None and x != name:
                x = parent.get(x)
            if x == name:
                found.append((float(np.prod(r[3:] - r[:3])), p))
        if found:
            return max(found)[1]
    raise ConfigError(f"mob: there is no hitbox '{name}' (there are: {', '.join(box['parts'])})")


def _frames(box, clip):
    """(seconds of each frame, frames x parts x 6)"""
    c = box["clips"][clip]
    f = np.array(c["frames"], float).reshape(len(c["frames"]), -1, 6)
    return np.linspace(0, c["duration"], len(f)), f


def strike(box, clip, parts=None):
    """When a motion hits, and with what: the time around its quickest moment, and the parts that are quick then."""
    t, f = _frames(box, clip)
    names = box["parts"]
    mine = [i for i, n in enumerate(names) if not parts or any(_named(n, p) for p in parts)]
    if len(f) < 3 or not mine:
        return 0.0, max(float(t[-1]), 0.1), [names[i] for i in mine]
    step = max(float(t[1]), 1e-3)
    # every face of a box counts, so a part that only stretches out is seen as well
    ends = np.linalg.norm(np.diff(f.reshape(len(f), -1, 2, 3), axis=0), axis=3).max(2) / step
    ends = np.array([np.convolve(c, [0.25, 0.5, 0.25], "same") for c in ends.T]).T
    fast = ends[:, mine].max(1)
    peak = int(fast.argmax())
    a = b = peak
    while a > 0 and fast[a - 1] > 0.5 * fast[peak]:
        a -= 1
    while b < len(fast) - 1 and fast[b + 1] > 0.5 * fast[peak]:
        b += 1
    begin, end = float(t[a]), float(t[b + 1])
    if end - begin < 0.15:
        begin, end = max(0.0, (begin + end) / 2 - 0.08), min(float(t[-1]), (begin + end) / 2 + 0.12)
    quick = ends[a:b + 1].max(0)
    got = [names[i] for i in mine if quick[i] >= 0.6 * quick[mine].max()]
    return begin, end, got


def _reach(box, clip, begin, end, parts):
    """How far the striking parts come forward beyond the body, in blocks."""
    t, f = _frames(box, clip)
    when = (t >= begin - 1e-6) & (t <= end + 1e-6)
    who = [i for i, n in enumerate(box["parts"]) if n in parts]
    if not when.any() or not who:
        return 0.6
    return max(0.4, -float(f[when][:, who, 2].min()) - box["size"][0] / 2)


def _clips(d, flying, told, infos):
    have = list(d["animations"])

    def first(*names):
        return next((n for n in names if n in have), None)
    idle = told.get("idle") or first(*(("hover", "fly", "float") if flying else ()), "idle") or next((n for n in have if "idle" in words(n)), None) or (have[0] if have else None)
    walk = told.get("walk") or first(*(AIR if flying else ()), "walk", "move", "run") or idle
    run = told.get("run") or first(*(("dash", "glide", "fly", "run") if flying else ()), "run", "gallop") or walk
    out = {"idle": idle, "walk": walk, "run": run, "turnLeft": told.get("turn_left") or first("turn_left", "turn") or idle, "turnRight": told.get("turn_right") or first("turn_right", "turn") or idle}
    death = told.get("death") or next((n for n in have if DEATH & set(words(n))), None)
    if death:
        out["death"] = death
    for n in out.values():
        if n is not None and n not in have:
            raise ConfigError(f"mob: the model has no clip '{n}' (it has: {', '.join(have) or 'none'})")
    speed = {k: (infos.get(out[k]) or {}).get("speed") for k in ("walk", "run")}
    return {k: v for k, v in out.items() if v is not None}, speed


def _body(d):
    try:
        return Body(d)
    except ConfigError:                                     # a thing without a trunk
        return None


def _look(d, body, box):
    """The bones from the neck to the head, or None when the head is not apart."""
    if not body or body.head is None:
        return None
    bones = body.head.bones
    last = max((i for i, b in enumerate(bones) if {"head", "skull"} & set(words(b))), default=0)
    bones, under = bones[:last + 1], set(body.below(bones[0]))
    if sum(body.mass[b] for b in under) > 0.6 * max(sum(body.mass.values()), 1e-9):
        return None
    parts = [p for p in box["parts"] if p in under or re.sub(r"_\d+$", "", p) in under]
    return {"bones": bones, "pivot": [round(float(v), 4) for v in body.at[bones[0]]], "parts": parts, "yaw": 60, "pitch": 35}


def _legs(body):
    out = []
    for l in body.of("leg") if body else []:
        if len(l.bones) < 2:
            continue
        lower = 1 if len(l.bones) < 5 else (len(l.bones) - 1) // 2
        x = {"upper": l.bones[0], "lower": l.bones[lower], "tip": [round(float(v), 4) for v in l.tip]}
        if len(l.bones) > lower + 1:
            x["foot"] = l.bones[-1]
        out.append(x)
    return out


def _still(d, clips, look, legs, high):
    """Motions in which head and feet are somewhere else altogether: rolled up, hidden, another shape."""
    rest, out = asset.bone_matrices(d), []
    watch = [b for b in ([look["bones"][0]] if look else []) + [l["lower"] for l in legs]]
    for n, c in clips.items():
        for k in range(9):
            m = asset.bone_matrices(d, animation.sample(d, {**c, "loop": False}, c["duration"] * k / 8))
            away = [np.linalg.norm(m[b][:3, 3] - rest[b][:3, 3]) > 0.4 * high or abs(np.linalg.det(m[b][:3, :3])) < 0.2 * abs(np.linalg.det(rest[b][:3, :3])) for b in watch]
            if look and away[0] or watch and all(away):
                out.append(n)
                break
    return out


def build(d, clips, spec=None, timelines=None, infos=None):
    """(content of mob.json, {name: timeline of an attack}, facts for people). timelines: {id: content} that exist already.
    infos: {clip: what is known about its making}, for the speed of the steps."""
    spec, box = parse(spec or {"schemaVersion": 1}), hitbox.make(d, clips)
    (wide, high), have = box["size"], list(d["animations"])
    size = math.sqrt(wide * high)
    flying = spec.get("flying", "walk" not in have and any(a in have for a in AIR))
    use, speed = _clips(d, flying, spec.get("clips", {}), infos or {})
    walk = spec.get("walk_speed") or round(float(np.clip(speed["walk"] or (3.5 if flying else 1.2), 0.4, 8)), 2)
    body = _body(d)
    usual = {"kind": "neutral", "flying": flying, "health": min(round(8 + 12 * size), 300), "walk_speed": walk, "chase_speed": round(float(np.clip(speed["run"] if use.get("run") != use.get("walk") and speed["run"] else max(walk * 1.8, 2.5), walk, 9)), 2),
             "damage": round(min(1.5 + 1.7 * size, 20), 1), "armor": 0, "knockback_resistance": round(float(np.clip((size - 1.5) / 4, 0, 0.9)), 2), "sight": 16 if size < 3 else 32, "cooldown": 20, "experience": min(round(3 + 2 * size), 100)}
    told = {k: spec.get(k, usual[k]) for k in PLAIN}
    out = {"schemaVersion": 1, "model": d["id"], **{CAMEL.get(k, k): v for k, v in told.items()}}
    c = dict(use)
    c["walkSpeed"] = round(float(speed["walk"] or told["walk_speed"]), 3)
    c["runSpeed"] = round(float(speed["run"] or told["chase_speed"]), 3)
    if "death" in c:
        c["deathSeconds"] = round(min(max(clips[c["death"]]["duration"], 0.1), 20), 3)
    out["clips"] = c

    wanted = spec.get("attacks")
    if wanted is None:
        wanted = [{"clip": n} for n in have if not clips[n]["loop"] and STRIKES & set(words(n)) and not NO_STRIKE & set(words(n))]
    ns, name = d["id"].split(":")
    made, rows = {}, []
    for a in wanted:
        n = a["clip"]
        if n not in clips:
            raise ConfigError(f"mob: the model has no clip '{n}' for an attack (it has: {', '.join(have) or 'none'})")
        if "parts" in a:
            a = {**a, "parts": list(dict.fromkeys(_part(p, box, d) for p in a["parts"]))}
        begin, end, parts = strike(box, n, a.get("parts"))
        begin, end, parts = a.get("from", begin), a.get("to", end), a.get("parts") or parts
        long = clips[n]["duration"]
        if begin >= long:
            raise ConfigError(f"mob: the attack '{n}' begins to hurt at {begin:g} s, after its end at {long:g} s")
        end, k = min(end, long), f"mob/{n}"
        reach = a.get("reach", round(_reach(box, n, begin, end, [x for x in box["parts"] if any(_named(x, p) for p in parts)]) + 0.3, 2))
        total = max(math.ceil(long * 20), 2)
        hit = int(np.clip(round(begin * 20), 0, total - 1))
        events = [{"tick": 0, "type": "animation", "clip": n}]
        # what the effects already show with this motion
        for t in (timelines or {}).values():
            if any(e["type"] == "animation" and e["clip"] == n for e in t["events"]):
                total = max(total, t["durationTicks"])
                events = [dict(e) for e in t["events"] if not e["type"].startswith("damage")]
                break
        made[k] = {"schemaVersion": 1, "durationTicks": total, "events": sorted([*events, {"tick": hit, "type": "damage_window_start", "name": "hit"},
                   {"tick": min(max(round(end * 20), hit + 1), total), "type": "damage_window_end", "name": "hit"}], key=lambda e: e["tick"])}
        out.setdefault("attacks", []).append({"timeline": f"{ns}:{name}/{k}", "parts": parts, "damage": a.get("damage", 1), "reach": reach, "extra": 0.4})
        rows.append({"clip": n, "from": round(begin, 2), "to": round(end, 2), "parts": parts, "reach": reach, "damage": a.get("damage", 1)})
    out.setdefault("attacks", [])
    weak = {}
    for p, v in sorted(spec.get("weak", {}).items(), key=lambda x: any(_named(q, x[0]) for q in box["parts"])):
        weak[_part(p, box, d)] = v                          # one that is called by its own name comes last and wins
    out["weak"] = weak
    look, legs = _look(d, body, box), _legs(body)
    can = {"look": bool(look), "feet": bool(legs)}
    look, legs = look if spec.get("look", True) else None, legs if spec.get("feet", True) and not flying else []
    if look:
        out["look"] = look
    if legs:
        out["legs"] = legs
    out["still"] = _still(d, clips, look, legs, high) if look or legs else []
    facts = {"name": spec.get("name"), "settings": {**told, "look": bool(look), "feet": bool(legs)}, "can": can, "clips": use, "attacks": rows, "weak": weak, "parts": box["parts"], "size": box["size"],
             "told": sorted(k for k in spec if k != "schemaVersion")}
    return out, made, facts


def _place(ident):
    ns, name = ident.split(":")
    return f"{ns}/model_engine/{name}"


def remove(pack, ident):
    at = _place(ident)
    for side in ("assets", "data"):
        (Path(pack) / side / at / "mob.json").unlink(missing_ok=True)
    folder = Path(pack) / "data" / at / "mob"
    if folder.is_dir():
        for p in folder.glob("*.timeline.json"):
            p.unlink()
        if not any(folder.iterdir()):
            folder.rmdir()


def attach(root, spec, out):
    """Writes them into the pack of a finished model, and mob.report.json next to it for people."""
    root, out = Path(root), Path(out)
    d = asset.read(root)
    clips, at = {n: asset.read_clip(d, root, n) for n in d["animations"]}, _place(d["id"])
    data = out / "pack" / "data" / at
    there = {p.name.removesuffix(".timeline.json"): json.loads(p.read_text("utf-8")) for p in sorted(data.glob("*.timeline.json"))}
    try:
        known = json.loads((root / "manifest.json").read_text("utf-8")).get("animations", {})
    except (OSError, ValueError):
        known = {}
    content, made, facts = build(d, clips, spec, there, {k: v.get("made") or {} for k, v in known.items()})
    remove(out / "pack", d["id"])
    for side in ("assets", "data"):
        asset.dump(out / "pack" / side / at / "mob.json", content)
    for k, t in made.items():
        p = data / f"{k}.timeline.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        asset.dump(p, t)
    asset.dump(out / "mob.report.json", {"id": d["id"], **facts})
    return facts


# ---------------------------------------------------------------- for a mod

JAVA = '''package {package};

import io.github.kurumimnm.modelengine.engine.mob.ModelMob;
import io.github.kurumimnm.modelengine.engine.mob.ModelMobs;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.level.Level;
import net.neoforged.bus.api.IEventBus;
import net.neoforged.fml.common.Mod;

/**
 * {title}: /summon {ident}, or its spawn egg. Health, speed, attacks and the rest are in
 * src/main/resources/data/{at}/mob.json.
 * This file is yours: override the methods of ModelMob for anything of its own, such as behave() for other goals or hit()
 * for poison. It is not written again once it was changed.
 */
public class {name} extends ModelMob {{
    /** Registers the mob; nothing else in the mod has to call it. */
    @Mod("{mod}")
    public static final class Setup {{
        public static ModelMobs.Entry<{name}> entry;

        public Setup(IEventBus modBus) {{
            entry = ModelMobs.register(modBus, "{ident}", {name}::new);
        }}
    }}

    public {name}(EntityType<? extends {name}> type, Level level) {{
        super(type, level);
    }}
}}
'''


def class_name(ident):
    n = "".join(w.capitalize() for w in re.split(r"[^a-z0-9]+", ident.split("/")[-1].split(":")[-1]) if w)
    return n if n[:1].isalpha() else f"Mob{n}"


def _egg(d, root):
    """A spawn egg in the colours of the model, drawn here."""
    lo, hi = np.array([120, 110, 100.0]), np.array([220, 215, 205.0])
    tex = Path(root) / "textures" / "base.png"
    if tex.is_file():
        px = np.asarray(Image.open(tex).convert("RGBA"), float).reshape(-1, 4)
        px = px[px[:, 3] > 128][:, :3]
        if len(px) > 8:
            lum = px @ [0.3, 0.59, 0.11]
            order = px[lum.argsort()]
            k = len(order)
            lo, hi = order[int(k * 0.15):int(k * 0.45)].mean(0), order[int(k * 0.7):int(k * 0.97)].mean(0)
    rows = ["................", "......####......", ".....######.....", "....########....", "....########....", "...##########...", "...##########...", "..############..", "..############..", "..############..",
            "..############..", "..############..", "...##########...", "....########....", "......####......", "................"]
    spots = {(4, 6), (4, 7), (5, 6), (7, 10), (7, 11), (8, 10), (8, 11), (9, 4), (9, 5), (10, 4), (10, 5), (11, 8), (11, 9), (6, 3), (3, 9)}
    out = np.zeros((16, 16, 4), np.uint8)
    for y, row in enumerate(rows):
        for x, c in enumerate(row):
            if c == "#":
                edge = any(rows[y + b][x + a] == "." for a, b in ((1, 0), (-1, 0), (0, 1), (0, -1)))
                shade = 1.12 - 0.035 * (x + y) * 0.8
                out[y, x] = [*np.clip((lo * 0.55 if edge else hi if (y, x) in spots else lo) * shade, 0, 255).astype(int), 255]
    b = io.BytesIO()
    Image.fromarray(out).save(b, "PNG")
    return b.getvalue()


def extras(ident, d, root, title=None):
    """{path below resources: bytes}: names and spawn egg of the mob."""
    ns, name = ident.split(":")
    own, dots = f"{ns}.{name.replace('/', '.')}", name.replace("/", ".")
    title = (title or " ".join(w.capitalize() for w in re.split(r"[^a-z0-9]+", name.split("/")[-1]) if w)).strip()

    def dump(x):
        return (json.dumps(x, ensure_ascii=False, indent=1) + "\n").encode()
    egg = f"{name}_spawn_egg"
    out = {f"assets/{ns}/items/{egg}.json": dump({"model": {"type": "minecraft:model", "model": f"{ns}:item/{egg}"}}),
           f"assets/{ns}/models/item/{egg}.json": dump({"parent": "minecraft:item/generated", "textures": {"layer0": f"{ns}:item/{egg}"}}),
           f"assets/{ns}/textures/item/{egg}.png": _egg(d, root)}
    for lang, word in (("ja_jp", f"{title}のスポーンエッグ"), ("en_us", f"{title} Spawn Egg")):
        out[f"assets/{own}/lang/{lang}.json"] = dump({f"entity.{ns}.{dots}": title, f"item.{ns}.{dots}_spawn_egg": word})
    return out


def java(ident, mod, package, title=None):
    """(name of the file, its text)"""
    n = class_name(ident)
    return f"{n}.java", JAVA.format(package=package, name=n, ident=ident, mod=mod, title=" ".join((title or n).split()).replace("*/", "").replace("\\", ""), at=_place(ident))
