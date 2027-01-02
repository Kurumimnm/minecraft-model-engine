"""Checks effects and timelines the way the game does, before the game sees them."""
from __future__ import annotations

import json
from pathlib import Path

from jsonschema import Draft202012Validator

from .asset import schema
from .errors import ValidationError


def validate(path: Path):
    """Raises ValidationError with every problem of a .vfx.json or .timeline.json file."""
    kind = "vfx" if path.name.endswith(".vfx.json") else "timeline"
    try:
        d = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError) as e:
        raise ValidationError(f"{path}: {e}") from e
    check(d, kind, path.name)


def check(d, kind, name):
    errs = [f"{'/'.join(map(str, e.absolute_path)) or '(root)'}: {e.message[:200]}"
            for e in Draft202012Validator(schema(kind)).iter_errors(d)]
    if not errs:
        errs = _effect(d) if kind == "vfx" else _timeline(d)
    if errs:
        raise ValidationError(f"{name}: " + "; ".join(errs[:10]))


def _curves(layer, where):
    for name, v in layer.items():
        keys = v["keys"] if isinstance(v, dict) else v
        if isinstance(keys, list) and keys and isinstance(keys[0], list):
            times = [k[0] for k in keys]
            if any(b <= a for a, b in zip(times, times[1:])):
                yield f"{where}/{name}: times must increase"


def _effect(d):
    errs = []
    for i, x in enumerate(d["layers"]):
        where = f"layers/{i}"
        errs += _curves(x, where)
        if "direction" in x and not any(x["direction"]):
            errs.append(f"{where}/direction: must have a length")
        for name in ("life", "speed"):
            if isinstance(x.get(name), list) and x[name][0] > x[name][1]:
                errs.append(f"{where}/{name}: the smallest comes first")
        if x["type"] == "afterimage" and x.get("life", 0.4) / x.get("interval", 0.1) > 32:
            errs.append(f"{where}: more than 32 copies at the same time")
        if x["type"] == "emitter":
            burst, rate, life = x.get("burst", 0), x.get("rate", 0), x.get("life", 1)
            life = life[1] if isinstance(life, list) else life
            if not burst and not rate:
                errs.append(f"{where}: neither rate nor burst makes any particle")
            if burst + rate * min(life, x["duration"]) > 4096:
                errs.append(f"{where}: more than 4096 particles at the same time")
    return errs


def _timeline(d):
    errs, open_ = [], set()
    for e in sorted(d["events"], key=lambda e: e["tick"]):
        name = e.get("name", "main")
        if e["tick"] > d["durationTicks"]:
            errs.append(f"{e['type']} at tick {e['tick']} comes after the end")
        if e["type"] == "damage_window_start":
            if name in open_:
                errs.append(f"damage window '{name}' starts twice")
            open_.add(name)
        elif e["type"] == "damage_window_end":
            if name not in open_:
                errs.append(f"damage window '{name}' ends without a start")
            open_.discard(name)
    return errs + [f"damage window '{n}' has no end" for n in sorted(open_)]
