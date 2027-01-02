"""Motion files: what a model does, in a few words, baked into clips the runtime already plays.

`motions` has the ideas and `body` the skeleton; here they are read, layered, turned into keyframes, measured and shown.
Nothing is new for the game: inverse kinematics, layers and lagging parts are all in the keyframes.
"""
from __future__ import annotations

import fnmatch
import json
import logging
import math
import shutil
import subprocess
from pathlib import Path

import numpy as np
import yaml
from jsonschema import Draft202012Validator
from PIL import Image, ImageDraw

from . import animation, asset
from .body import Body, swing, unit, unvec
from .errors import ConfigError, InputError
from .mathx import mat_to_quat, quat_to_mat
from .motions import FORWARD, FPS, MAKERS, Maker, State, Take, whole
from .render import Frame, Soup, render

log = logging.getLogger("model_factory")
COMMON = {"id", "type", "duration", "weight", "energy", "follow", "layers", "events", "show", "hide"}
OWN = {"walk": {"speed", "stride", "gait", "lift"}, "turn": {"direction", "degrees_per_second", "gait", "lift"}, "fly": {"degrees", "speed"},
       "jump": {"rise"}, "periodic": {"motions", "plant", "speed"}, "keys": {"keys", "loop", "plant", "speed"}, "retarget": {"from"}}
OWN["run"] = OWN["walk"]
NEEDS = {"periodic": "motions", "keys": "keys", "retarget": "from"}
SOFTER = 0.82               # made motions are calmed down by this much when parts run into each other
TRIES = 5


# ---------------------------------------------------------------- the file

def read(path) -> dict:
    try:
        d = yaml.safe_load(Path(path).read_text("utf-8"))
    except (OSError, UnicodeDecodeError) as e:
        raise ConfigError(f"cannot read motions: {e}") from e
    except yaml.YAMLError as e:
        raise ConfigError(f"motions are not valid YAML: {e}") from e
    parse(d)
    for c in d["clips"]:                    # relative to the file, wherever the command is started
        if "from" in c:
            c["from"]["asset"] = str((Path(path).parent / c["from"]["asset"]).resolve())
    return d


def parse(d):
    if not isinstance(d, dict):
        raise ConfigError("a motion file must be a mapping")
    if d.get("schemaVersion") != 1:
        raise ConfigError(f"unknown motion schemaVersion {d.get('schemaVersion')!r}; this tool reads version 1")
    errs = [f"motions {'/'.join(map(str, e.absolute_path)) or '(top)'}: {e.message[:300]}"
            for e in Draft202012Validator(asset.schema("motion")).iter_errors(d)]
    if errs:
        raise ConfigError("; ".join(errs[:12]))
    try:
        json.dumps(d, allow_nan=False)
    except (ValueError, TypeError) as e:
        raise ConfigError(f"motions: every value must be a usable number or text ({e})") from e
    ids = [c["id"] for c in d["clips"]]
    for c in d["clips"]:
        if ids.count(c["id"]) > 1:
            raise ConfigError(f"clip '{c['id']}' is defined twice")
        odd = set(c) - COMMON - OWN.get(c["type"], set())
        if odd:
            raise ConfigError(f"clip '{c['id']}': '{sorted(odd)[0]}' has no meaning for type {c['type']}")
        need = NEEDS.get(c["type"])
        if need and need not in c:
            raise ConfigError(f"clip '{c['id']}': type {c['type']} needs '{need}'")
        for l in c.get("layers", []):
            other = next((o for o in d["clips"] if o["id"] == l["use"]), None)
            if other is None or other is c or other.get("layers"):
                raise ConfigError(f"clip '{c['id']}': a layer uses another clip of this file that has no layers itself, not '{l['use']}'")
    return d


def suggest(body: Body) -> dict:
    """The motions that suit a body."""
    k = [{"id": "idle", "type": "idle"}]
    legs, wings = body.of("leg"), body.of("wing")
    if legs or (body.long and body.of("tail", "head")):
        k += [{"id": "walk", "type": "walk"}, {"id": "run", "type": "run"}, {"id": "turn_left", "type": "turn", "direction": "left"},
              {"id": "turn_right", "type": "turn", "direction": "right"}]
    if legs:
        k += [{"id": "jump", "type": "jump"}, {"id": "land", "type": "land"}]
    if wings:
        k.append({"id": "fly", "type": "fly"})
    if not legs:
        k.append({"id": "float", "type": "float"})
    return {"schemaVersion": 1, "clips": k}


def text(d, body: Body) -> str:
    """A motion file to edit, with what the tool took the skeleton for."""
    seen = "\n".join(f"#   {l.kind + (' ' + l.side if l.side else ''):8} {' > '.join(l.bones)}" for l in body.limbs)
    flow = "\n".join("  - " + json.dumps(c).replace('"', "") for c in d["clips"])
    return ("# What the model does. Every clip may also have: duration, energy (0..2), weight (0 light .. 1 heavy), follow,\n"
            "# layers and events; see docs/MOTION.md. Times and speeds come from the body unless written here.\n#\n"
            f"# The skeleton was read as (trunk: {', '.join(body.trunk)}):\n{seen}\n# Wrong? Say so, for example\n"
            "#   limbs: [{type: arm, bones: [front_upper_l, front_lower_l]}]\n\n"
            f"schemaVersion: 1\nstyle: {{energy: 1.0}}\nclips:\n{flow}\n")


# ---------------------------------------------------------------- baking

def bake(d, spec, limits=animation.LIMITS, tolerance=(0.001, 0.1)):
    """Clips and what is known about them: ({id: clip}, {id: info}, notes)."""
    d = asset.shown(d)
    if any(not np.allclose(b["scale"], 1, atol=1e-6) for b in d["bones"]):
        raise ConfigError("motions need bones without a scale")
    gone = hidden(d, spec)
    below = {b["id"] for b in d["bones"] if any(a in gone for a in animation._line(b["id"], {x["id"]: x["parent"] for x in d["bones"]}))}
    # the build of the body is the one that is usually seen
    body = Body({**d, "cuboids": [c for c in d["cuboids"] if c["bone"] not in below]} if below else d, spec.get("limbs"))
    clips, infos, poses, notes = {}, {}, {}, []
    style = spec.get("style", {})
    told = sorted(spec["clips"], key=lambda c: bool(c.get("layers")))
    def make(c, calm):
        take, local = _one(body, {**c, "energy": c.get("energy", 1.0) * calm})
        if c.get("layers"):
            local = _layered(d, body, c, take, local, poses, notes)
        clip = _clip(d, body, take, _forms(body, c, local, gone), c, tolerance, gone)
        bad = [i for i in animation.check_motion(d, clip, 40, limits) if i["kind"] in ("penetration", "sudden_turn", "joint_gap", "mesh_stretch")]
        return sum(_over(i, limits) - 1 for i in bad) + 2 * (1 - calm) if bad else 0, calm, take, local, clip

    def keep(c, calm, take, local, clip):
        poses[c["id"]], clips[c["id"]] = (take, local), clip
        infos[c["id"]] = {**take.info, **_ground(d, body, take, clip), **({"calmed": round(calm, 3)} if calm < 1 else {})}

    air = []                                # jump and land share a pose, so they have to be equally large
    for c in told:
        c = {**style, **c}
        calm, free = 1.0, c["type"] not in ("periodic", "keys", "retarget")
        best = None
        for _ in range(TRIES if free else 1):
            new = make(c, calm)
            if best is None or new[0] < best[0]:
                best = new
            if not new[0]:
                break
            calm *= SOFTER
        keep(c, *best[1:])
        if c["type"] in ("jump", "land"):
            air.append((c, best[1]))
    low = min((calm for _, calm in air), default=1.0)
    for c, calm in air:
        if calm > low:
            keep(c, *make(c, low)[1:])
    for k, info in infos.items():
        if "calmed" in info:
            notes.append(f"clip '{k}': made {round((1 - info['calmed']) * 100)} % smaller, because parts would run into each other or joints open")
        notes += poses[k][0].notes
    order = [c["id"] for c in spec["clips"]]
    return {k: clips[k] for k in order}, {k: infos[k] for k in order}, [*dict.fromkeys(notes)]


def _matching(body, names, where):
    out = {b for b in body.order if any(fnmatch.fnmatchcase(b, p) for p in names)}
    for p in names:
        if not any(fnmatch.fnmatchcase(b, p) for b in body.order):
            raise ConfigError(f"{where}: no bone matches '{p}'")
    return out


def hidden(d, spec):
    """Bones that are only there in the clips that show them."""
    ids = [b["id"] for b in d["bones"]]
    for p in spec.get("hidden", []):
        if not any(fnmatch.fnmatchcase(b, p) for b in ids):
            raise ConfigError(f"hidden: no bone matches '{p}'")
    return {b for b in ids if any(fnmatch.fnmatchcase(b, p) for p in spec.get("hidden", []))}


def _forms(body, c, local, gone):
    """Another form of the body: what this clip shows and hides. A size written for a bone in the clip itself comes first."""
    where = f"clip '{c['id']}'"
    show, hide = _matching(body, c.get("show", []), where), _matching(body, c.get("hide", []), where)
    own = {b for k in c.get("keys", []) for b in k.get("size", {})}
    off = ((gone - show) | hide) - own
    return [{b: (t, q, np.full(3, asset.HIDDEN) if b in off else s) for b, (t, q, s) in p.items()} for p in local]


def _over(i, limits):
    return {"penetration": lambda: i["blocks"] / max(limits["penetration"], 1e-6), "joint_gap": lambda: i["blocks"] / max(limits["gap"], 1e-6),
            "sudden_turn": lambda: i["degrees_per_second"] / limits["turn_speed"], "mesh_stretch": lambda: i["factor"] / limits["stretch"]}[i["kind"]]()


def _one(body, c):
    """A take and its solved poses, one per frame."""
    if c["type"] == "retarget":
        return _retarget(body, c)
    m = Maker(body, c.get("weight"), c["energy"])
    take = MAKERS[c["type"]](m, c)
    if c["type"] not in ("keys", "periodic") or "follow" in c:
        m.follow(take, c.get("follow", 1.0))
    return take, [m.pose(s) for s in take.frames]


def _layered(d, body, c, take, local, poses, notes):
    """Other clips on top, on some bones only. A looping layer is stretched a little, so that the whole still loops."""
    longest = max([poses[l["use"]][0].duration for l in c["layers"] if poses[l["use"]][0].loop], default=0)
    times = min(round(longest / take.duration), 12) if take.loop else 1
    if times > 1:                           # a slow layer on quick steps: several steps, not a hurried layer
        T = take.duration
        local = [p for _ in range(times) for p in local[:-1]] + local[-1:]
        take.frames = [s for _ in range(times) for s in take.frames[:-1]] + take.frames[-1:]
        take.events = [{**e, "time": round(e["time"] + k * T, 4)} for k in range(times) for e in take.events]
        take.duration, take.info = T * times, {**take.info, "cycles": times}
    n = len(local) - 1
    rest = {b["id"]: (np.array(b["translation"], float), np.array(b["rotation"], float)) for b in d["bones"]}
    out = [dict(p) for p in local]
    for l in c["layers"]:
        other, op = poses[l["use"]]
        names = [l["bones"]] if isinstance(l.get("bones", "*"), str) and "bones" in l else l.get("bones", ["*"])
        mine = [b for b in body.order if any(fnmatch.fnmatchcase(b, p) for p in names)]
        if not mine:
            raise ConfigError(f"clip '{c['id']}': no bone matches the layer '{l['use']}'")
        w, add = l.get("weight", 1.0), l.get("mode", "replace") == "add"
        rounds = max(round(take.duration / other.duration), 1) if take.loop and other.loop else take.duration / other.duration
        if take.loop and not other.loop:
            notes.append(f"clip '{c['id']}': the layer '{l['use']}' does not loop, so it may jump at the end")
        m = len(op) - 1
        for k in range(n + 1):
            x = k / n * rounds
            x = (x % 1 if k < n or not take.loop else 0.0) if other.loop else min(x, 1.0)
            i = min(int(x * m), m - 1)
            f = x * m - i
            for b in mine:
                (t0, q0, s0), (t1, q1, s1) = op[i][b], op[i + 1][b]
                t, q = t0 + (t1 - t0) * f, animation.slerp(q0, q1, f)
                at, aq, s = out[k][b]
                s = s * (1 + (s0 + (s1 - s0) * f - 1) * w)
                rt, rq = rest[b]
                if add:
                    dq = quat_to_mat(rq).T @ quat_to_mat(q)
                    out[k][b] = at + (t - rt) * w, mat_to_quat(quat_to_mat(aq) @ quat_to_mat(animation.slerp(np.array([0, 0, 0, 1.0]), mat_to_quat(dq), w))), s
                else:
                    out[k][b] = at + (t - at) * w, animation.slerp(aq, q, w), s
    return out


def _clip(d, body, take, local, c, tolerance, gone=()):
    n = len(local) - 1
    times = np.linspace(0, take.duration, n + 1)
    tracks = []
    for b in d["bones"]:
        i = b["id"]
        for channel, k, tol, still in (("translation", 0, tolerance[0], 1e-5), ("rotation", 1, tolerance[1], 0.01), ("scale", 2, 0.002, 1e-4)):
            vs = [np.array(p[i][k], float) for p in local]
            if take.loop:
                vs[-1] = vs[0].copy()
            if k == 1:
                for a in range(1, n + 1):
                    if vs[a] @ vs[a - 1] < 0:
                        vs[a] = -vs[a]
            if all(animation.differ(np.array(b[channel], float), v) < still for v in vs) and not (k == 2 and i in gone):
                continue
            t, v = animation.reduce_keys(list(times), vs, False, tol)
            if len(t) == 2 and animation.differ(v[0], v[1]) < still:
                t, v = t[:1], v[:1]
            tracks.append({"bone": i, "channel": channel, "interpolation": "linear", "times": asset.num(t), "values": asset.num(v, 9 if k == 1 else 6)})
    events = sorted([*take.events, *({"time": e["time"], "name": e["name"]} for e in c.get("events", []))], key=lambda e: e["time"])
    if any(e["time"] > take.duration for e in events):
        raise ConfigError(f"clip '{c['id']}': an event lies after the end at {take.duration:.3f} s")
    return {"schemaVersion": 1, "duration": round(float(take.duration), 6), "loop": bool(take.loop), "tracks": tracks, "events": events}


def _ground(d, body, take, clip):
    """How well feet stay on the ground in the finished keyframes, in blocks."""
    legs = body.of("leg")
    if not legs or not any(s.down for s in take.frames):
        return {}
    slip = sink = 0.0
    n = len(take.frames) - 1
    raw = {**clip, "loop": False}
    for k, s in enumerate(take.frames):
        m = asset.bone_matrices(d, animation.sample(d, raw, k / n * take.duration))
        for l in legs:
            b = l.foot or l.bones[-1]
            a = m[b] @ np.linalg.inv(body.rest[b])
            if l.name in s.down:
                point, want = s.stand.get(l.name) or (l.tip, l.tip + s.reach.get(l.name, 0))
                off = a[:3, :3] @ point + a[:3, 3] - want
                slip = max(slip, float(np.hypot(off[0], off[2])))
            p = body.cloud(b) @ a[:3, :3].T + a[:3, 3]
            sink = max(sink, float(body.lo[1] - p[:, 1].min()))
    return {"foot_slip": round(slip, 4), "foot_sink": round(max(sink, 0.0), 4)}


def problems(info, leg):
    """Ground contact that a viewer would notice."""
    most = max(0.03, 0.04 * leg)
    return [{"kind": k, "blocks": info[k]} for k in ("foot_slip", "foot_sink") if info.get(k, 0) > most]


# ---------------------------------------------------------------- a motion from somebody else's body

def _pairs(a: Body, b: Body, told):
    """{bone here: bone there} and [(limb here, limb there)]."""
    pair, limbs = {b.main: a.main}, []
    for i, x in enumerate(b.spine):
        if a.spine:
            pair[x] = a.spine[min(int((i + 1) * len(a.spine) / len(b.spine) + 1e-9), len(a.spine)) - 1 if len(b.spine) > 1 else len(a.spine) - 1]
    for kind in ("leg", "arm", "wing", "tail", "head"):
        for l in b.of(kind):
            same = [o for o in a.of(kind) if o.side == l.side]
            mine = [o for o in b.of(kind) if o.side == l.side]
            if not same:
                continue
            i = mine.index(l)
            o = min(same, key=lambda o: abs(same.index(o) / max(len(same) - 1, 1) - i / max(len(mine) - 1, 1)))
            limbs.append((l, o))
            k, n = len(l.bones) - bool(l.foot), len(o.bones) - bool(o.foot)
            for j in range(k):
                pair[l.bones[j]] = o.bones[min(int(j * n / k), n - 1)]
            if l.foot and o.foot:
                pair[l.foot] = o.foot
    for there, here in told.items():
        if there not in a.parent or here not in b.parent:
            raise ConfigError(f"retarget map: unknown bone '{there if there not in a.parent else here}'")
        pair[here] = there
    return pair, limbs


def _retarget(body, c):
    """Turns are carried over as they are seen from outside; feet go where the other feet went, by length of leg."""
    root = Path(c["from"]["asset"])
    sd = asset.read(root)
    asset.validate(sd, root)
    clip = asset.read_clip(sd, root, c["from"]["clip"])
    other = Body(sd)
    pair, limbs = _pairs(other, body, c["from"].get("map", {}))
    size = body.leg / other.leg if body.of("leg") and other.of("leg") else body.height / other.height
    T = c.get("duration") or whole(clip["duration"] * math.sqrt(size))
    n = max(int(round(T * FPS)), 2)
    away = {}                               # rest poses that differ: arms out here, arms down there
    for l, o in limbs:
        u, v = unit(l.tip - body.at[l.name]), unit(o.tip - other.at[o.name])
        if l.kind in ("arm", "wing") and np.degrees(np.arccos(np.clip(u @ v, -1, 1))) > 20:
            away.update({b: swing(u, v) for b in l.bones})
    take = Take(T, clip["loop"], [], info={"from": f"{sd['id']}#{c['from']['clip']}", "size": round(float(size), 3)})
    local, raw, low = [], {**clip, "loop": False}, 0.03 * other.leg
    feet = {l.name: [] for l, o in limbs if l.kind == "leg"}
    for k in range(n + 1):
        m = asset.bone_matrices(sd, animation.sample(sd, raw, k / n * clip["duration"]))
        spin = {b: m[b][:3, :3] @ other.turned[b].T for b in other.order}
        spin = {b: _clean(r) for b, r in spin.items()}
        goal = {}
        for x in body.order:
            if x in pair:
                goal[x] = spin[pair[x]] @ away.get(x, np.eye(3))
            else:
                p = body.parent[x]
                goal[x] = goal[p] if p else np.eye(3)
        s = State()
        for x in body.order:
            p = body.parent[x]
            s.turns[x] = unvec((goal[p].T if p else np.eye(3)) @ goal[x])
        s.shift = (m[other.main][:3, 3] - other.at[other.main]) * size
        for l, o in limbs:
            if l.kind == "leg":
                b = o.foot or o.bones[-1]
                a = m[b] @ np.linalg.inv(other.rest[b])
                at = a[:3, :3] @ o.tip + a[:3, 3] - o.tip
                s.reach[l.name] = at * size
                s.pitch[l.name] = unvec(spin[b]) if l.foot and o.foot else np.zeros(3)
                feet[l.name].append(at[1])
        take.frames.append(s)
    for l in feet:                          # on the ground: as low as the other foot ever gets
        floor = min(feet[l])
        for s, y in zip(take.frames, feet[l]):
            if y < floor + low:
                s.down.add(l)
    m = Maker(body)
    local = [m.pose(s) for s in take.frames]
    moved = {b for b in body.order if b not in pair}
    if moved:
        take.notes.append(f"clip '{c['id']}': nothing in {sd['id']} drives {', '.join(sorted(moved))}")
    return take, local


def _clean(r):
    u, _, v = np.linalg.svd(r)
    return u @ np.diag([1, 1, np.linalg.det(u @ v)]) @ v


# ---------------------------------------------------------------- an asset that exists

def add(root, spec, out, force=False):
    """A copy of an asset with the clips of a motion file. Returns (folder, infos, notes, problems)."""
    root, out = Path(root), Path(out)
    d = asset.read(root)
    asset.validate(d, root)
    if out.resolve() == root.resolve() or root.resolve() in out.resolve().parents:
        raise InputError("write the animated asset into another folder; the original stays as it is")
    clips, infos, notes = bake(d, spec)
    gone = hidden(d, spec)
    man = json.loads((root / "manifest.json").read_text("utf-8")) if (root / "manifest.json").is_file() else {"tool": "model_factory", "id": d["id"]}
    asset.prepare_output(out, force)
    for x in out.iterdir():
        shutil.rmtree(x) if x.is_dir() else x.unlink()
    shutil.copytree(root, out, dirs_exist_ok=True)
    (out / "animations").mkdir(exist_ok=True)
    found = {}
    leg = Body(d, spec.get("limbs")).leg
    for k, c in clips.items():
        asset.dump(out / "animations" / f"{k}.json", c)
        d["animations"][k] = f"animations/{k}.json"
        found[k] = animation.check_motion(d, c) + problems(infos[k], leg)
        man.setdefault("animations", {})[k] = {**entry(c, infos[k]), "issues": found[k]}
    asset.dump(out / "model.json", asset.hide(d, gone))
    asset.dump(out / "manifest.json", man)
    asset.validate(d, out)
    return infos, notes, found


def entry(clip, info):
    return {"source": None, "made": info, "duration": round(clip["duration"], 4), "loop": clip["loop"], "tracks": len(clip["tracks"]),
            "keys": sum(len(t["times"]) for t in clip["tracks"])}


# ---------------------------------------------------------------- looking at it

def _floor(frame, lo, t, info):
    """A chequered ground that passes under the model as fast as it walks. Pattern and clip loop together."""
    r = frame.radius * 1.5
    if "degrees_per_second" in info:
        a, rings = math.radians(info["degrees_per_second"]) * t, np.linspace(0, r, 6)
        n = 16
        quads, shade = [], []
        for i in range(5):
            for j in range(n):
                p = [(rings[i], j), (rings[i + 1], j), (rings[i + 1], j + 1), (rings[i], j + 1)]
                quads.append([[q * math.cos(2 * math.pi * k / n + a), lo, q * math.sin(2 * math.pi * k / n + a)] for q, k in p])
                shade.append((i + j) % 2)
    else:
        v, stride = info.get("speed", 0) or 0, info.get("stride") or 1.0
        cell = stride / max(round(stride / (frame.radius * 0.35)), 1) / 1.0 if v else frame.radius * 0.35
        cell /= 1 if not v or round(stride / cell) % 2 == 0 else round(stride / cell) / (round(stride / cell) + 1)
        n = int(r / cell) + 1
        off = (-FORWARD[2] * v * t) % (2 * cell)
        quads, shade = [], []
        for i in range(-n, n):
            for j in range(-n - 2, n):
                x, z = i * cell, j * cell + off
                quads.append([[x, lo, z], [x + cell, lo, z], [x + cell, lo, z + cell], [x, lo, z + cell]])
                shade.append((i + j) % 2)
    q = np.array(quads, float)
    return np.concatenate([q[:, [0, 1, 2]], q[:, [0, 2, 3]]]), np.array(shade * 2)


def picture(d, root, clip, t, frame, size, lo, info, views=("perspective", "walk")):
    s = asset.soup(d, root, animation.sample(d, {**clip, "loop": False}, t))
    tri, dark = _floor(frame, lo - 1e-3, t, info)
    n = len(s.tri)

    def shade(face, bary):
        rgba, glow = np.zeros((len(face), 4)), np.zeros((len(face), 3))
        own = face < n
        if own.any():
            rgba[own], glow[own] = s.shade(face[own], bary[own])
        k = dark[face[~own] - n][:, None]
        rgba[~own] = np.where(k, [0.42, 0.52, 0.38, 1], [0.48, 0.58, 0.43, 1])
        return rgba, glow

    full = Soup(np.concatenate([s.tri, tri]), shade)
    return np.concatenate([render(full, v, frame, size)[0] for v in views], 1)


def film(d, root, names, folder, size=300, fps=20, infos=None):
    """One GIF per clip, a strip of poses for all of them, and an MP4 when ffmpeg is there. Returns the files."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    infos, rest = infos or {}, asset.soup(d, root).tri
    ground = float(rest[..., 1].min())
    made, strips, reel = [], [], []
    for name in names:
        clip = asset.read_clip(d, root, name)
        info = infos.get(name) or {}
        T = clip["duration"]
        lo = ground - (0.4 * float(np.ptp(rest[..., 1])) if info.get("gait") in ("flap", "float") else 0)
        pts = [rest.reshape(-1, 3)] + [asset.soup(d, root, animation.sample(d, {**clip, "loop": False}, T * k / 4)).tri.reshape(-1, 3) for k in range(5)]
        frame = Frame.around(np.concatenate(pts))
        n = max(int(round(T * fps)), 2)
        shots = [_label(picture(d, root, clip, T * k / n, frame, size, lo, info), f"{name}  {T:.2f}s") for k in range(n if clip["loop"] else n + 1)]
        pal = Image.fromarray(np.concatenate([np.asarray(f) for f in shots[::max(len(shots) // 5, 1)]])).quantize(255)
        g = [f.quantize(palette=pal, dither=Image.Dither.NONE) for f in shots]
        p = folder / f"{name}.gif"
        g[0].save(p, save_all=True, append_images=g[1:] + ([] if clip["loop"] else [g[-1]] * (fps // 2)), duration=int(round(1000 * T / n)), loop=0)
        made.append(p)
        strips.append(np.concatenate([np.asarray(shots[min(int(len(shots) * k / 6 / info.get("cycles", 1)), len(shots) - 1)])[:, size:] for k in range(6)], 1))
        reel += [f for _ in range(max(int(math.ceil(2.4 / T)), 1) if clip["loop"] else 1) for f in shots] + ([] if clip["loop"] else [shots[-1]] * (fps // 2))
    Image.fromarray(np.concatenate(strips)).save(folder / "motions.png")
    made.append(folder / "motions.png")
    if tool := shutil.which("ffmpeg"):
        p = folder / "motions.mp4"
        w, h = reel[0].size
        r = subprocess.run([tool, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-",
                            "-pix_fmt", "yuv420p", "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", str(p)], input=b"".join(np.asarray(f).tobytes() for f in reel),
                           capture_output=True)
        if r.returncode == 0:
            made.append(p)
        else:
            log.warning("no MP4: %s", r.stderr.decode(errors="replace")[-300:])
    else:
        log.info("no MP4, because ffmpeg is not installed; the GIFs show the same")
    return made


def _label(rgb, words):
    im = Image.fromarray(np.round(np.clip(rgb, 0, 1) * 255).astype(np.uint8))
    ImageDraw.Draw(im).text((8, 6), words, fill=(255, 255, 255), stroke_width=1, stroke_fill=(0, 0, 0))
    return im
