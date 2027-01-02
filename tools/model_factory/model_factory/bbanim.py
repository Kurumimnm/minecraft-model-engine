"""Blockbench animations <-> canonical clips.

Blockbench adds the keyframe to the rest pose of the group: position in 1/16 block, rotation as Euler angles in
degrees added to the group's own angles (order ZYX), scale as a factor. Since format 5.0 the values have their natural
sign; older files store position x and rotation x, y negated (blockbench.net/wiki/docs/bbmodel).
A keyframe may hold two values: the first ends the curve before it, the second starts the curve after it.
"""
from __future__ import annotations

import re

import numpy as np

from .animation import JUMP, REST, angle, differ, reduce_keys, refine, slerp
from .mathx import euler_zyx_deg, mat_from_euler_zyx_deg, mat_to_quat, quat_to_mat

UNIT = 16.0
CHANNEL = {"translation": "position", "rotation": "rotation", "scale": "scale"}
PLAIN = 0.1             # degrees; straight Euler angles may differ this much from the shortest turn
EVENT = re.compile(r"[a-z0-9_.:/-]+")


def _near(e, ref):
    """The same turn written with angles closest to `ref`, so curves do not jump by 360."""
    best = None
    for c in (e, np.array([e[0] + 180, 180 - e[1], e[2] + 180])):
        c = c + 360 * np.round((ref - c) / 360)
        if best is None or np.abs(c - ref).sum() < np.abs(best - ref).sum() - 1e-9:
            best = c
    return best


def _quat(e):
    return mat_to_quat(mat_from_euler_zyx_deg(e))


def export(d, clips, uid):
    """uid(kind, name) gives the uuids; uid('bone', id) must be the one of the group."""
    out = []
    rest = {b["id"]: b for b in d["bones"]}
    for name, clip in clips.items():
        animators = {}
        for t in clip["tracks"]:
            bone, ch = rest[t["bone"]], t["channel"]
            base = np.array(bone[ch], float)
            v = np.array(t["values"], float)
            smooth = False
            if ch == "translation":
                v = (v - base) * UNIT
            elif ch == "scale":
                v = v / base
            else:
                zero = euler_zyx_deg(quat_to_mat(base))
                angles, last = [], zero
                for q in v:
                    last = _near(euler_zyx_deg(quat_to_mat(q)), last)
                    angles.append(last)
                angles = np.array(angles)
                if t["interpolation"] == "linear":
                    smooth = any(angle(_quat(a + (b - a) * s), slerp(p, q, s)) > PLAIN
                                 for a, b, p, q in zip(angles, angles[1:], v, v[1:]) for s in (0.25, 0.5, 0.75))
                v = angles - zero
            a = animators.setdefault(uid("bone", t["bone"]), {
                "name": t["bone"], "type": "bone", "rotation_global": False, "quaternion_interpolation": False, "keyframes": []})
            a["quaternion_interpolation"] |= smooth
            for i, (time, x) in enumerate(zip(t["times"], v)):
                a["keyframes"].append({
                    "channel": CHANNEL[ch], "uuid": uid("key", f"{name}/{t['bone']}/{ch}/{i}"), "time": time, "color": -1,
                    "interpolation": t["interpolation"],
                    "data_points": [{k: round(float(y), 6) + 0.0 for k, y in zip("xyz", x)}]})
        if clip["events"]:
            animators["effects"] = {"name": "Effects", "type": "effect", "keyframes": [
                {"channel": "timeline", "uuid": uid("event", f"{name}/{i}"), "time": e["time"], "color": -1,
                 "interpolation": "linear", "data_points": [{"script": e["name"]}]} for i, e in enumerate(clip["events"])]}
        out.append({"uuid": uid("clip", name), "name": name, "loop": "loop" if clip["loop"] else "hold", "override": False,
                    "length": clip["duration"], "snapping": 60, "selected": False, "anim_time_update": "", "blend_weight": "",
                    "start_delay": "", "loop_delay": "", "animators": animators})
    return out


class Unreadable(Exception):
    pass


def _number(x):
    if x in (None, ""):
        return 0.0
    try:
        v = float(x)
    except (TypeError, ValueError):
        raise Unreadable(f"the expression {str(x)[:40]!r} cannot be evaluated; bake it into keyframes") from None
    if not np.isfinite(v):
        raise Unreadable("a value is not finite")
    return v


class Curve:
    """One channel of one group, sampled the way Blockbench plays it."""

    def __init__(self, keys, sign, empty, quaternion=False, zero=None):
        self.keys = sorted(keys, key=lambda k: k["time"])
        self.sign, self.quaternion, self.zero = sign, quaternion, zero
        self.points = []
        for k in self.keys:
            p = k.get("data_points") or [{}]
            self.points.append([np.array([_number(q.get(a, empty)) for a in "xyz"]) * sign for q in (p[0], p[-1])])
        self.times = [float(k["time"]) for k in self.keys]

    def mode(self, i):
        a, b = (self.keys[j].get("interpolation", "linear") for j in (i, i + 1))
        return "step" if a == "step" else "catmullrom" if "catmullrom" in (a, b) else "bezier" if "bezier" in (a, b) else "linear"

    def at(self, t):
        ts, p = self.times, self.points
        i = int(np.searchsorted(ts, t, "right")) - 1
        if i < 0:
            return p[0][0]
        if i >= len(ts) - 1 or ts[i] == t:
            return p[i][1]
        a, b, s, mode = p[i][1], p[i + 1][0], (t - ts[i]) / (ts[i + 1] - ts[i]), self.mode(i)
        if mode == "step":
            return a
        if mode == "catmullrom":
            before = p[i - 1][1] if i else a
            after = p[i + 2][0] if i + 2 < len(ts) else b
            u, v = (b - before) / 2, (after - a) / 2
            return (2 * a - 2 * b + u + v) * s ** 3 + (-3 * a + 3 * b - 2 * u - v) * s ** 2 + u * s + a
        if mode == "bezier":
            return self._bezier(i, a, b, s, ts[i + 1] - ts[i])
        return a + (b - a) * s

    def _bezier(self, i, a, b, s, gap):
        k, n, out = self.keys[i], self.keys[i + 1], []
        for ax in range(3):
            x1 = np.clip(_number((k.get("bezier_right_time") or [0.1] * 3)[ax]) / gap, 0, 1)
            x2 = 1 + np.clip(_number((n.get("bezier_left_time") or [-0.1] * 3)[ax]) / gap, -1, 0)
            y1 = a[ax] + _number((k.get("bezier_right_value") or [0] * 3)[ax]) * self.sign[ax]
            y2 = b[ax] + _number((n.get("bezier_left_value") or [0] * 3)[ax]) * self.sign[ax]
            lo, hi = 0.0, 1.0
            for _ in range(40):
                u = (lo + hi) / 2
                x = 3 * (1 - u) ** 2 * u * x1 + 3 * (1 - u) * u * u * x2 + u ** 3
                lo, hi = (u, hi) if x < s else (lo, u)
            out.append((1 - u) ** 3 * a[ax] + 3 * (1 - u) ** 2 * u * y1 + 3 * (1 - u) * u * u * y2 + u ** 3 * b[ax])
        return np.array(out)

    def turn(self, t):
        """Rotation channels: the pose as a quaternion."""
        ts = self.times
        i = int(np.searchsorted(ts, t, "right")) - 1
        if self.quaternion and 0 <= i < len(ts) - 1 and ts[i] != t and self.mode(i) != "step":
            a, b = _quat(self.zero + self.points[i][1]), _quat(self.zero + self.points[i + 1][0])
            return slerp(a, b, (t - ts[i]) / (ts[i + 1] - ts[i]))
        return _quat(self.zero + self.at(t))


def load(src, version, bone_of, euler, bones, slug, ptol=0.001, rtol=0.1):
    """-> ({clip id: clip}, {clip id: name in the file}, warnings). euler: rest angles by bone as written in the file."""
    old = version < (5, 0)
    rest = {b["id"]: b for b in bones}
    out, names, warn = {}, {}, []
    for a in src.get("animations") or []:
        title = str(a.get("name") or "clip")
        cid, k = slug(title), 2
        while cid in out:
            cid, k = f"{slug(title)}_{k}", k + 1
        try:
            clip = _clip(a, title, old, bone_of, euler, rest, warn, ptol, rtol)
        except Unreadable as e:
            warn.append(f"animation '{title}' was left out: {e}")
            continue
        if clip is None:
            warn.append(f"animation '{title}' moves nothing and was left out")
            continue
        out[cid], names[cid] = clip, title
    return out, names, warn


def _clip(a, title, old, bone_of, euler, rest, warn, ptol, rtol):
    tracks, events, last = [], [], 0.0
    for key, an in (a.get("animators") or {}).items():
        keys = an.get("keyframes") or []
        if not keys:
            continue
        last = max(last, *(float(k["time"]) for k in keys))
        if an.get("type") == "effect" or key == "effects":
            for k in keys:
                for p in k.get("data_points") or []:
                    text = str(p.get("script") or p.get("effect") or "")
                    for name in filter(None, (s.strip() for s in re.split(r"[;\n]", text))):
                        if EVENT.fullmatch(name):
                            events.append({"time": round(float(k["time"]), 6), "name": name})
                        else:
                            warn.append(f"animation '{title}': the instruction {name[:40]!r} is not an event name and was left out")
            continue
        bone = bone_of.get(key)
        if bone is None:
            raise Unreadable(f"it moves '{an.get('name')}', which is not a group (inverse kinematics must be baked first)")
        if an.get("rotation_global"):
            raise Unreadable(f"group '{bone}' uses global rotation; bake it first")
        for ch, there in CHANNEL.items():
            mine = [k for k in keys if k["channel"] == there]
            if not mine:
                continue
            sign = np.ones(3)
            if old and ch != "scale":
                sign = np.array([-1, -1, 1] if ch == "rotation" else [-1, 1, 1], float)
            quat = ch == "rotation" and bool(an.get("quaternion_interpolation"))
            c = Curve(mine, sign, 1 if ch == "scale" else 0, quat, euler[bone])
            base = np.array(rest[bone][ch], float)
            value = {"translation": lambda t, c=c, b=base: b + c.at(t) / UNIT, "scale": lambda t, c=c, b=base: b * c.at(t),
                     "rotation": c.turn}[ch]
            steps = len(c.keys) > 1 and all(c.mode(i) == "step" for i in range(len(c.keys) - 1))
            times = set(c.times)
            if not steps:
                for i, t in enumerate(c.times):     # jumps become very fast changes
                    if i and (c.mode(i - 1) == "step" or differ(c.points[i][0], c.points[i][1]) > 1e-9) and t - JUMP > c.times[i - 1]:
                        times.add(t - JUMP)
            ts = sorted(times)
            vs = [value(t) for t in ts]
            if not steps:
                ts, vs = refine(ts, vs, value, rtol if ch == "rotation" else ptol)
                if any(c.mode(i) in ("catmullrom", "bezier") for i in range(len(c.keys) - 1)) or len(ts) > len(times):
                    ts, vs = reduce_keys(ts, vs, False, rtol if ch == "rotation" else ptol)
            if ch == "rotation":
                for j in range(1, len(vs)):
                    if vs[j] @ vs[j - 1] < 0:
                        vs[j] = -vs[j]
            if all(differ(np.asarray(v), base) < 1e-6 for v in vs):
                continue
            tracks.append({"bone": bone, "channel": ch, "interpolation": "step" if steps else "linear",
                           "times": [round(float(t), 6) for t in ts],
                           "values": [[round(float(x), 9 if ch == "rotation" else 6) + 0.0 for x in v] for v in vs]})
    if not tracks and not events:
        return None
    length = max(float(a.get("length") or 0), last)
    if length <= 0:
        length = 0.05
    mode = a.get("loop", "once")
    if mode == "once":
        warn.append(f"animation '{title}' plays once in Blockbench and returns to rest; in game it holds the last pose "
                    "until another clip starts")
    order = {b: i for i, b in enumerate(rest)}
    tracks.sort(key=lambda t: (order[t["bone"]], list(REST).index(t["channel"])))
    return {"schemaVersion": 1, "duration": round(length, 6), "loop": mode in ("loop", True), "tracks": tracks,
            "events": sorted(events, key=lambda e: e["time"])}
