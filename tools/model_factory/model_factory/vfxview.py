"""Shows effects without the game: the same picture as EffectInstance.java, from the time and the seed alone.

Kept in step with the game by tests/vfx_golden.json, which the Java tests write and both sides compare with.
Left out on purpose: blocks in the way, fog, and how the game sorts see-through layers among each other.
"""
from __future__ import annotations

import math

import numpy as np

from .mathx import mat_to_quat, quat_to_mat
from .render import _camera

MASK = (1 << 64) - 1
WHITE = (1.0, 1.0, 1.0, 1.0)


# ---------------------------------------------------------------- values

def _value(v, colour):
    if not colour:
        return [float(v)]
    return [int(v[i:i + 2], 16) / 255 for i in range(1, len(v), 2)] + [1.0] * (len(v) == 7)


class Curve:
    def __init__(self, v, otherwise=None, colour=False):
        v = otherwise if v is None else v
        self.ease = "linear"
        if isinstance(v, dict):
            self.ease, v = v.get("ease", "linear"), v["keys"]
        if isinstance(v, (int, float, str)):
            v = [[0, v]]
        self.t = np.array([k[0] for k in v], float)
        self.v = np.array([_value(k[1], colour) for k in v], float)

    def at(self, t):
        """(n, channels) for n times."""
        t = np.atleast_1d(np.asarray(t, float))
        if len(self.t) == 1:
            return np.repeat(self.v, len(t), 0)
        i = np.clip(np.searchsorted(self.t, t, "right") - 1, 0, len(self.t) - 2)
        s = np.clip((t - self.t[i]) / (self.t[i + 1] - self.t[i]), 0, 1)
        if self.ease == "step":
            s = (s >= 1).astype(float)
        elif self.ease == "smooth":
            s = s * s * (3 - 2 * s)
        return self.v[i] + (self.v[i + 1] - self.v[i]) * s[:, None]

    def one(self, t):
        return float(self.at(t)[0, 0])


class Anchor:
    def __init__(self, at, rotation=np.eye(3), scale=1.0):
        self.at, self.r, self.s = np.asarray(at, float), np.asarray(rotation, float), float(scale)

    def apply(self, p):
        return self.at + (np.asarray(p, float) * self.s) @ self.r.T

    def local(self, offset, upright):
        return Anchor(self.apply(offset), np.eye(3) if upright else self.r, self.s)


class Path:
    """The way of an anchor: samples at fixed times, a smooth curve between them."""

    def __init__(self, times, anchors):
        self.t, self.a = list(times), list(anchors)
        self.p = np.array([a.at for a in self.a])
        self.q = [mat_to_quat(a.r) for a in self.a]

    def until(self, time):
        n = max(int(np.searchsorted(self.t, time + 1e-9, "right")), 1)
        return Path(self.t[:n], self.a[:n])

    def at(self, t):
        from .animation import slerp
        n = len(self.t)
        if t < self.t[0] - 0.25:
            return None
        if t <= self.t[0]:
            return self.a[0]
        if t >= self.t[-1]:
            return self.a[-1]
        i = int(np.searchsorted(self.t, t, "right")) - 1
        h = self.t[i + 1] - self.t[i]
        s = (t - self.t[i]) / h
        a, b = self.p[i], self.p[i + 1]
        ma = (b - self.p[i - 1]) / (self.t[i + 1] - self.t[i - 1]) if i > 0 else (b - a) / h
        mb = (self.p[i + 2] - a) / (self.t[i + 2] - self.t[i]) if i + 2 < n else (b - a) / h
        p = (2 * s ** 3 - 3 * s * s + 1) * a + (s ** 3 - 2 * s * s + s) * h * ma + (3 * s * s - 2 * s ** 3) * b + (s ** 3 - s * s) * h * mb
        return Anchor(p, quat_to_mat(slerp(self.q[i], self.q[i + 1], s)), self.a[i].s + (self.a[i + 1].s - self.a[i].s) * s)


def _turn(axis, angle):
    """Rotation matrices (n, 3, 3) about unit axes (n, 3)."""
    x, y, z = axis.T
    o = np.zeros_like(x)
    k = np.stack([o, -z, y, z, o, -x, -y, x, o], 1).reshape(-1, 3, 3)
    a = np.asarray(angle, float)[:, None, None]
    return np.eye(3) + np.sin(a) * k + (1 - np.cos(a)) * k @ k


def _side(d):
    s = np.cross([0, 1, 0] if abs(d[1]) < 0.99 else [1, 0, 0], d)
    return s / np.linalg.norm(s)


CORNER = ((-1, -1), (1, -1), (1, 1), (-1, 1))


class Effect:
    """One running effect. draw() gives [(additive, texture, quads (n,4,3) in the world, uv (n,4,2), rgba (n,4,4))]."""

    def __init__(self, definition, seed=1, start=0.0, ground=0.0):
        self.d, self.seed, self.start, self.ground = definition, seed, start, ground

    def length(self):
        def tail(l):
            v = l.get("life", {"trail": 0, "afterimage": 0.4, "emitter": 1}.get(l["type"], 0)) if l["type"] in ("trail", "afterimage", "emitter") else 0
            return v[1] if isinstance(v, list) else v
        return max(l.get("start", 0) + l["duration"] + tail(l) for l in self.d["layers"])

    def random(self, layer, index, use):
        """Hash of (layer, index, use); index may be an array."""
        out = []
        for i in np.atleast_1d(index):
            h = (self.seed + layer * 0x9E3779B97F4A7C15 + int(i) * 0xBF58476D1CE4E5B9 + use * 0x94D049BB133111EB) & MASK
            h = ((h ^ h >> 30) * 0xBF58476D1CE4E5B9) & MASK
            h = ((h ^ h >> 27) * 0x94D049BB133111EB) & MASK
            out.append(((h ^ h >> 31) >> 40) / (1 << 24))
        return np.array(out)

    def wave(self, t, channel):
        i = math.floor(t)
        s = t - i
        s = s * s * (3 - 2 * s)
        a, b = self.random(1000 + channel, [i, i + 1], 0) * 2 - 1
        return a + (b - a) * s

    def shake(self, time):
        """Degrees of yaw, pitch and roll for somebody next to it."""
        out = np.zeros(3)
        for i, l in enumerate(self.d["layers"]):
            t = (time - self.start - l.get("start", 0)) / l["duration"]
            if l["type"] == "camera_shake" and 0 <= t < 1:
                amount = Curve(l.get("strength"), 1).one(t)
                out += [amount * (0.5 if k == 2 else 1) * self.wave(time * l.get("frequency", 12), i * 3 + k) for k in range(3)]
        return out

    def flash(self, time):
        best = np.zeros(4)
        for l in self.d["layers"]:
            t = (time - self.start - l.get("start", 0)) / l["duration"]
            if l["type"] == "flash" and 0 <= t < 1:
                c = Curve(l.get("color"), "#ffffff", True).at(t)[0]
                best = c if c[3] > best[3] else best
        return best

    def draw(self, time, path, camera, target=None, figure=None):
        """camera: 3x3, columns right, up and towards the viewer. figure(time) -> (tri quads, uv, texture) of the owner."""
        out, t = [], time - self.start
        path = path.until(time)
        for i, l in enumerate(self.d["layers"]):
            begin, long = l.get("start", 0), l["duration"]
            if t < begin:
                continue
            kind = l["type"]
            life = (t - begin) / long
            live = 0 <= life < 1
            a = path.a[-1].local(l.get("offset", [0, 0, 0]), l.get("align") == "world")
            v = l.get("variation", i)
            if kind == "emitter":
                got = self._particles(l, v, time, path, camera)
            elif kind == "trail":
                got = self._trail(l, time, path)
            elif kind == "afterimage":
                got = self._copies(l, time, figure) if figure else None
            elif not live:
                continue
            elif kind == "beam":
                got = self._beam(l, a, life, t - begin, target)
            elif kind == "ring":
                r, w = Curve(l.get("radius"), 1).one(life), Curve(l.get("width"), 0.25).one(life)
                c = Curve(l.get("color"), "#ffffff", True).at(life)[0]
                got = self._band(a, l.get("segments", 32), math.radians(l.get("spin", 0)) * (t - begin), max(0, r - w / 2), 0, r + w / 2, 0, c, c)
            elif kind == "shockwave":
                r, h = Curve(l.get("radius"), 1).one(life), Curve(l.get("height"), 1).one(life)
                c = Curve(l.get("color"), "#ffffff", True).at(life)[0]
                got = self._band(a, l.get("segments", 32), 0, r, 0, max(0, r + l.get("lean", 0) * h), h, c, [*c[:3], 0])
            elif kind == "lightning":
                got = self._lightning(l, v, a, life, t - begin, target)
            elif kind == "decal":
                got = self._decal(l, i, a, life, t - begin)
            else:
                continue
            if got is not None and len(got[0]):
                texture = got[3] if len(got) > 3 and l.get("textured") else l.get("texture")
                out.append((l.get("blend", "additive") == "additive", texture, *got[:3]))
        return out

    def _any(self, layer, k, use):
        y = self.random(layer, k, use) * 2 - 1
        turn = self.random(layer, k, use + 1) * 2 * np.pi
        r = np.sqrt(1 - y * y)
        return np.stack([np.cos(turn) * r, y, np.sin(turn) * r], 1)

    def _between(self, v, otherwise, layer, k, use):
        lo, hi = (v if isinstance(v, list) else [v, v]) if v is not None else otherwise
        return lo + (hi - lo) * self.random(layer, k, use)

    def _particles(self, e, layer, time, path, camera):
        begin = self.start + e.get("start", 0)
        life = e.get("life", 1)
        long = life[1] if isinstance(life, list) else life
        newest, oldest = min(time - begin, e["duration"]), time - begin - long
        burst, rate = e.get("burst", 0), e.get("rate", 0)
        k = list(range(burst)) if oldest <= 0 else []
        born = [begin] * len(k)
        if rate > 0:
            n = max(0, math.floor(oldest * rate))
            while n / rate < newest:
                k.append(burst + n)
                born.append(begin + n / rate)
                n += 1
        if not k:
            return None
        k, born = np.array(k), np.array(born)
        life = self._between(life, None, layer, k, 0)
        age = time - born
        keep = (age >= 0) & (age < life)
        k, born, life, age = k[keep], born[keep], life[keep], age[keep]
        if not len(k):
            return None
        offset, up = e.get("offset", [0, 0, 0]), e.get("align") == "world"
        if e.get("space", "world") == "world":
            at = {b: path.at(b) for b in set(born.tolist())}
            ok = np.array([at[b] is not None for b in born.tolist()])
            k, born, life, age = k[ok], born[ok], life[ok], age[ok]
            if not len(k):
                return None
            at = {b: a.local(offset, up) for b, a in at.items() if a is not None}
            anchors = [at[b] for b in born.tolist()]
        else:
            anchors = [path.a[-1].local(offset, up)] * len(k)
        place, rot, scale = np.array([a.at for a in anchors]), np.array([a.r for a in anchors]), np.array([a.s for a in anchors])
        t, n = age / life, len(k)
        shape = e.get("shape", "point")
        if shape == "sphere":
            p = self._any(layer, k, 2) * np.cbrt(self.random(layer, k, 4))[:, None]
        elif shape == "box":
            p = np.stack([self.random(layer, k, u) * 2 - 1 for u in (2, 3, 4)], 1)
        elif shape == "ring":
            turn = self.random(layer, k, 2) * 2 * np.pi
            p = np.stack([np.cos(turn), self.random(layer, k, 3) * 2 - 1, np.sin(turn)], 1)
        else:
            p = np.zeros((n, 3))
        p = p * e.get("extent", [1, 1, 1])
        drag, speed = e.get("drag", 0), self._between(e.get("speed", 1), None, layer, k, 5)
        way = speed * ((1 - np.exp(-drag * age)) / drag if drag > 0 else age)
        motion = e.get("motion", "direction")
        if motion == "inward":
            p = p * (1 - t * t)[:, None]
        elif motion == "outward":
            far = np.linalg.norm(p, axis=1)
            d = np.where(far[:, None] > 1e-6, p / np.maximum(far, 1e-9)[:, None], self._any(layer, k, 6))
            p = p + d * way[:, None]
        else:
            d = np.array(e.get("direction", [0, 1, 0]), float)
            d = d / np.linalg.norm(d)
            d0 = np.repeat(d[None], n, 0)
            if e.get("spread", 0) > 0:
                cos = 1 - self.random(layer, k, 6) * (1 - math.cos(math.radians(e["spread"])))
                sin = np.sqrt(np.maximum(1 - cos * cos, 0))
                turn = self.random(layer, k, 7) * 2 * np.pi
                u = _side(d)
                w = np.cross(d, u)
                d0 = d0 * cos[:, None] + u * (sin * np.cos(turn))[:, None] + w * (sin * np.sin(turn))[:, None]
            p = p + d0 * way[:, None]
        at = place + np.einsum("nij,nj->ni", rot, p * scale[:, None])
        at[:, 1] -= 0.5 * e.get("gravity", 0) * age * age
        half = Curve(e.get("size"), 0.125).at(t)[:, 0] * scale / 2
        colour = Curve(e.get("color"), "#ffffff", True).at(t)
        spin = math.radians(e.get("spin", 0))
        ok = half != 0
        if e.get("particle", "cube") == "cube":
            r = rot if spin <= 0 else rot @ _turn(self._any(layer, k, 8), spin * age)
            quads, cols, uv = [], [], []
            for face in range(6):
                a, b, c = (r[:, :, (face // 2 + j) % 3] for j in range(3))
                s = 1 if face % 2 == 0 else -1
                up_ = s * a[:, 1]
                shade = np.ones(n) if e.get("blend", "additive") == "additive" else np.where(up_ > 0, 0.7 + 0.3 * up_, 0.7 + 0.2 * up_)
                col = np.c_[np.clip(colour[:, :3] * shade[:, None], 0, 1), colour[:, 3]]
                q = []
                for i in range(4):
                    x, y = -1 if i in (0, 3) else 1, -s if i < 2 else s
                    q.append((at + (a * s + b * x + c * y) * half[:, None], ((x + 1) / 2, (y + 1) / 2)))
                quads.append(np.stack([x[0] for x in q], 1))
                uv.append(np.repeat(np.array([x[1] for x in q], float)[None], n, 0))
                cols.append(np.repeat(col[:, None], 4, 1))
            order = np.arange(6 * n).reshape(6, n).T[ok].reshape(-1)        # particle by particle, like the game
            return np.concatenate(quads)[order], np.concatenate(uv)[order], np.concatenate(cols)[order]
        turn = spin * age * np.where(self.random(layer, k, 8) < 0.5, -1, 1)
        r = (camera[:, 0] * np.cos(turn)[:, None] + camera[:, 1] * np.sin(turn)[:, None]) * half[:, None]
        u = (camera[:, 1] * np.cos(turn)[:, None] - camera[:, 0] * np.sin(turn)[:, None]) * half[:, None]
        q = np.stack([at - r + u, at - r - u, at + r - u, at + r + u], 1)
        uv = np.repeat(np.array([[0, 0], [0, 1], [1, 1], [1, 0]], float)[None], n, 0)
        return q[ok], uv[ok], np.repeat(colour[:, None], 4, 1)[ok]

    def _trail(self, r, time, path):
        begin = self.start + r.get("start", 0)
        long = float(np.float32(r["life"]))       # the game keeps it as a float, and one step more or less hangs on that
        low, high = max(time - long, begin, path.t[0]), min(time, begin + r["duration"])
        if high <= low:
            return None
        n = int(np.clip(math.ceil((high - low) * 120), 1, 256))
        f, g = np.array(r.get("from", [0, 0, 0]), float), np.array(r.get("to", [0, 1, 0]), float)
        width, colour = Curve(r.get("width"), 1), Curve(r.get("color"), "#ffffff", True)
        quads, uv, cols, last = [], [], [], None
        for i in range(n + 1):
            t = low + (high - low) * i / n
            a = path.at(t)
            if a is None:
                last = None
                continue
            a = a.local(r.get("offset", [0, 0, 0]), r.get("align") == "world")
            age = (time - t) / long
            now = a.apply(g + (f - g) * width.one(age)), a.apply(g), age, colour.at(age)[0]
            if last:
                quads.append([last[0], now[0], now[1], last[1]])
                uv.append([[last[2], 1], [age, 1], [age, 0], [last[2], 0]])
                cols.append([last[3], now[3], now[3], last[3]])
            last = now
        return np.array(quads), np.array(uv, float), np.array(cols)

    def _shot(self, l, a, target):
        reach = l.get("length", 16) * a.s
        if l.get("aim") == "target":
            if target is None:
                return None
            d = np.asarray(target, float) - a.at
            reach = min(reach, np.linalg.norm(d))
        else:
            d = np.array(l.get("direction", [0, 0, -1]), float)
            d = a.r @ (d / np.linalg.norm(d))
        n = np.linalg.norm(d)
        if n < 1e-6:
            return None
        d, reach = d / n, abs(reach)
        if l.get("stopAtBlocks", True) and self.ground is not None and d[1] < 0 and a.at[1] >= self.ground:
            reach = min(reach, (a.at[1] - self.ground) / -d[1])
        return d * reach

    def _beam(self, b, a, life, seconds, target):
        way = self._shot(b, a, target)
        w = Curve(b.get("width"), 0.25).one(life) * abs(a.s)
        if way is None or w == 0:
            return None
        way = way * Curve(b.get("reach"), 1).one(life)
        return self._tube([a.at, a.at + way], w, w * b.get("taper", 1), Curve(b.get("color"), "#ffffff", True).at(life)[0],
                          b.get("tile", 1), b.get("scroll", 0) * seconds)

    def _tube(self, p, first, last, c, tile=1.0, shift=0.0):
        p = np.array(p, float)
        n = len(p) - 1
        d = np.diff(p, axis=0)
        long = np.linalg.norm(d, axis=1)
        whole = long.sum()
        if whole < 1e-5:
            return None
        for i in range(n):
            d[i] = d[i] / long[i] if long[i] >= 1e-5 else d[i - 1] if i else [0, 1, 0]
        u, quads, uv, way, lu, lv = _side(d[0]), [], [], 0.0, None, None
        for i in range(n + 1):
            along = d[max(0, i - 1)] + d[min(n - 1, i)]
            along = along if along @ along >= 1e-6 else d[min(n - 1, i)]
            along = along / np.linalg.norm(along)
            u = u - along * (u @ along)
            u = _side(along) if u @ u < 1e-6 else u / np.linalg.norm(u)
            v = np.cross(along, u)
            before = way
            way += long[i - 1] if i else 0
            w0, w1 = first + (last - first) * before / whole, first + (last - first) * way / whole

            def end(x, u, v, k, w):
                return x + u * k[0] * w / 2 + v * k[1] * w / 2
            if i:
                for k in range(4):
                    a, b = CORNER[k], CORNER[(k + 1) % 4]
                    quads.append([end(p[i - 1], lu, lv, a, w0), end(p[i], u, v, a, w1), end(p[i], u, v, b, w1), end(p[i - 1], lu, lv, b, w0)])
                    uv.append([[0, before / tile - shift], [0, way / tile - shift], [1, way / tile - shift], [1, before / tile - shift]])
            if i in (0, n):
                ks = [CORNER[k if i == 0 else 3 - k] for k in range(4)]
                quads.append([end(p[i], u, v, k, w1) for k in ks])
                uv.append([[(k[0] + 1) / 2, (k[1] + 1) / 2] for k in ks])
            lu, lv = u, v
        return np.array(quads), np.array(uv, float), np.tile(c, (len(quads), 4, 1))

    def _band(self, a, n, spin, r0, h0, r1, h1, c0, c1):
        t = spin + np.arange(n + 1) * 2 * np.pi / n
        low = a.apply(np.stack([np.cos(t) * r0, np.full(n + 1, h0), np.sin(t) * r0], 1))
        high = a.apply(np.stack([np.cos(t) * r1, np.full(n + 1, h1), np.sin(t) * r1], 1))
        i = np.arange(n)
        uv = np.stack([np.stack([x, np.full(n, y)], 1) for x, y in ((i, 1), (i + 1, 1), (i + 1, 0), (i, 0))], 1).astype(float)
        return np.stack([low[:-1], low[1:], high[1:], high[:-1]], 1), uv, np.tile(np.array([c0, c0, c1, c1], float), (n, 1, 1))

    def _bolt(self, b, layer, shape, start, way, segments):
        d = way / np.linalg.norm(way)
        u = _side(d)
        v = np.cross(d, u)
        reach = np.linalg.norm(way) * b.get("jitter", 0.15)
        out = []
        for i in range(segments + 1):
            t, s, r = i / segments, 0.0, 0.0
            for o in range(2):
                x = float(np.float32(np.float32(t) * (3 if o == 0 else segments)))
                k = int(x)
                f, size, use = x - k, 0.7 if o == 0 else 1.5 / segments, 10 + o * 300
                q = [float(self.random(layer, shape, use + k * 2 + j)[0]) for j in range(4)]
                s += size * ((q[0] + (q[2] - q[0]) * f) * 2 - 1)
                r += size * ((q[1] + (q[3] - q[1]) * f) * 2 - 1)
            env = reach * min(1, 4 * min(t, 1 - t))
            out.append(start + way * t + u * s * env + v * r * env)
        return np.array(out)

    def _lightning(self, b, layer, a, life, seconds, target):
        way = self._shot(b, a, target)
        w = Curve(b.get("width"), 0.08).one(life) * abs(a.s)
        if way is None or w == 0:
            return None
        c = Curve(b.get("color"), "#ffffff", True).at(life)[0]
        shape, n = math.floor(seconds * b.get("rate", 12)) * 64, b.get("segments", 12)
        main = self._bolt(b, layer, shape, a.at, way, n)
        got = [self._tube(main, w, w, c)]
        for i in range(1, b.get("branches", 2) + 1):
            at = float(np.float32(0.1 + 0.7 * self.random(layer, shape + i, 50)[0]))
            d = way / np.linalg.norm(way)
            u = _side(d)
            v = np.cross(d, u)
            turn = self.random(layer, shape + i, 51)[0] * 2 * np.pi
            d = d + u * math.cos(turn) * 0.7 + v * math.sin(turn) * 0.7
            long = np.linalg.norm(way) * (1 - at) * (0.25 + 0.35 * self.random(layer, shape + i, 52)[0])
            got.append(self._tube(self._bolt(b, layer, shape + i, main[int(at * n)], d / np.linalg.norm(d) * long, max(2, n // 3)), w / 2, 0, c))
        got = [g for g in got if g]
        return tuple(np.concatenate([g[k] for g in got]) for k in range(3)) if got else None

    def _decal(self, d, layer, a, life, seconds):
        half = Curve(d.get("size"), 1).one(life) / 2
        if half == 0:
            return None
        turn = math.radians(d.get("spin", 0)) * seconds
        c = Curve(d.get("color"), "#ffffff", True).at(life)[0]
        corner = np.array([[-1, -1], [-1, 1], [1, 1], [1, -1]], float)
        if d.get("drape", True):
            if self.ground is None or abs(a.at[1] - self.ground) > d.get("depth", 2):
                return None
            x = a.r @ [1, 0, 0]
            yaw, half = math.atan2(x[2], x[0]) + turn, half * abs(a.s)
            u, v = corner[:, 0] * half, corner[:, 1] * half
            q = np.stack([a.at[0] + u * math.cos(yaw) - v * math.sin(yaw), np.full(4, self.ground + 0.01 + 0.002 * layer),
                          a.at[2] + u * math.sin(yaw) + v * math.cos(yaw)], 1)
        else:
            r = a.r @ _turn(np.array([[0, 1.0, 0]]), [-turn])[0]
            q = a.at + (np.c_[corner[:, 0] * half, np.zeros(4), corner[:, 1] * half] * a.s) @ r.T
        return q[None], ((corner + 1) / 2)[None], np.tile(c, (1, 4, 1))

    def _copies(self, l, time, figure):
        life, step, begin = l.get("life", 0.4), l.get("interval", 0.1), self.start + l.get("start", 0)
        colour = Curve(l.get("color"), "#ffffff", True)
        quads, uv, cols, texture = [], [], [], None
        for k in range(max(0, math.ceil((time - life - begin) / step)), math.floor((min(time, begin + l["duration"] - 1e-6) - begin) / step) + 1):
            left = begin + k * step
            if time - left >= life:
                continue
            q, t, texture = figure(left)
            quads.append(q)
            uv.append(t)
            cols.append(np.tile(colour.at((time - left) / life)[0], (len(q), 4, 1)))
        if not quads:
            return None
        return np.concatenate(quads), np.concatenate(uv), np.concatenate(cols), texture


# ---------------------------------------------------------------- onto a picture

def screen(points, view, frame, size):
    """x, y, depth, 1/w of points, like render.project."""
    cam = _camera(view)
    p = (points - frame.center) @ cam.T
    if view == "perspective":
        f = 1 / np.tan(np.radians(16))
        z = p[..., 2] + frame.radius * f * 1.08
        w = 1 / np.maximum(z, 1e-3)
        xy = p[..., :2] * w[..., None] * f
    else:
        w, z, xy = np.ones(p.shape[:-1]), p[..., 2], p[..., :2] / frame.radius
    return (xy[..., 0] + 1) * size / 2 - 0.5, (1 - xy[..., 1]) * size / 2 - 0.5, z, w


def over(rgb, depth, drawn, view, frame, textures, culled=()):
    """Blends quads over a picture with its depth, far ones first."""
    size = len(rgb)
    cam = _camera(view)
    jobs = []
    for additive, texture, q, uv, c in drawn:
        if texture in culled:
            n = np.cross(q[:, 1] - q[:, 0], q[:, 2] - q[:, 0])
            q, uv, c = (v[n @ cam[2] < 0] for v in (q, uv, c))
        far = (q.mean(1) - frame.center) @ cam[2]
        jobs += [(far[i], additive, texture, q[i], uv[i], c[i]) for i in range(len(q))]
    jobs.sort(key=lambda j: -j[0])
    for _, additive, texture, q, uv, c in jobs:
        x, y, z, w = screen(q, view, frame, size)
        img = textures.get(texture) if texture else None
        for t in ((0, 1, 2), (0, 2, 3)):
            t = list(t)
            x0, x1 = max(int(np.ceil(x[t].min())), 0), min(int(np.floor(x[t].max())), size - 1)
            y0, y1 = max(int(np.ceil(y[t].min())), 0), min(int(np.floor(y[t].max())), size - 1)
            if x0 > x1 or y0 > y1:
                continue
            a, b, d = np.stack([x[t], y[t]], 1)
            det = (b[0] - a[0]) * (d[1] - a[1]) - (d[0] - a[0]) * (b[1] - a[1])
            if abs(det) < 1e-9:
                continue
            gx, gy = np.meshgrid(np.arange(x0, x1 + 1), np.arange(y0, y1 + 1))
            u = ((gx - a[0]) * (d[1] - a[1]) - (d[0] - a[0]) * (gy - a[1])) / det
            v = ((b[0] - a[0]) * (gy - a[1]) - (gx - a[0]) * (b[1] - a[1])) / det
            # one of two triangles takes the diagonal, or it would shine twice
            inside = (u >= 0) & (v >= 0 if t == [0, 1, 2] else v > 0) & (u + v <= 1)
            if t == [0, 2, 3]:
                inside &= v > 1e-9
            if not inside.any():
                continue
            m = np.stack([1 - u - v, u, v], -1)[inside] * w[t]
            m /= m.sum(1, keepdims=True)
            zz = m @ z[t]
            gx, gy = gx[inside], gy[inside]
            ok = zz <= depth[gy, gx] + 1e-3
            if not ok.any():
                continue
            m, gx, gy = m[ok], gx[ok], gy[ok]
            rgba = m @ c[t]
            if img is not None:
                h, wide = img.shape[:2]
                p = m @ uv[t]
                rgba = rgba * img[np.floor(p[:, 1] % 1 * h).astype(int) % h, np.floor(p[:, 0] % 1 * wide).astype(int) % wide]
            if additive:
                rgb[gy, gx] += rgba[:, :3] * rgba[:, 3:]
            else:
                rgb[gy, gx] = rgb[gy, gx] * (1 - rgba[:, 3:]) + rgba[:, :3] * rgba[:, 3:]
    return np.clip(rgb, 0, 1)
