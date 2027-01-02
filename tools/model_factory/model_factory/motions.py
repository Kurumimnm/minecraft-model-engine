"""Motions made from the build of a body: how long its legs are, where its weight is, how fast it goes.

Every maker returns a Take: one State per frame, before limbs are solved. Steps follow how animals of different size
walk: the length of a stride grows with speed and shrinks with size as v^2 / (g * leg), so a large body takes slow, long
steps without anybody saying so. Feet on the ground move exactly with the ground.
"""
from __future__ import annotations

import fnmatch
import math
from dataclasses import dataclass, field

import numpy as np
from scipy import ndimage
from scipy.interpolate import PchipInterpolator

from .asset import HIDDEN
from .body import Body, rotation, swing, unit, unvec, vec
from .errors import ConfigError

G = 9.81                                    # blocks per second squared; a block is a metre
FPS = 40
X, Y, Z = np.eye(3)
FORWARD, UP = -Z, Y
REACH = 0.985                               # of the leg: beyond this the knee snaps


@dataclass
class State:
    shift: np.ndarray = field(default_factory=lambda: np.zeros(3))      # of the whole body
    turns: dict = field(default_factory=dict)       # bone -> rotation vector in model axes, relative to its parent
    moves: dict = field(default_factory=dict)
    reach: dict = field(default_factory=dict)       # limb -> offset of its end from rest
    sizes: dict = field(default_factory=dict)       # bone -> factors along x, y, z; what it carries is scaled with it
    pitch: dict = field(default_factory=dict)       # leg -> rotation vector of its foot
    down: set = field(default_factory=set)          # legs that carry weight
    stand: dict = field(default_factory=dict)       # those on their toes -> (toe at rest, where it stands now)

    def turn(self, bone, v):
        if bone is not None:
            self.turns[bone] = self.turns.get(bone, 0) + np.asarray(v, float)


@dataclass
class Take:
    duration: float
    loop: bool
    frames: list
    events: list = field(default_factory=list)
    info: dict = field(default_factory=dict)
    ground: object = None                   # (leg, time) -> where the ground under a planted foot has gone
    notes: list = field(default_factory=list)


def whole(t):
    """A time that fits the 60 frames per second of Blender, so that a loop survives a visit there."""
    return max(round(t * 60), 2) / 60


def wave(x, phase=0.0):
    return math.sin(2 * math.pi * (x - phase))


def toward(a, b, angle):
    """Rotation vector that turns direction a towards b."""
    n = np.cross(a, b)
    s = np.linalg.norm(n)
    return n / s * angle if s > 1e-6 else np.zeros(3)


def smooth(x):
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


def curve(points):
    t, v = zip(*points)
    f = PchipInterpolator(t, np.array(v, float))
    return lambda x: f(min(max(x, t[0]), t[-1]))


class Maker:
    """One body and how it is to move. weight: 0 light and springy, 1 heavy."""

    def __init__(self, body: Body, weight=None, energy=1.0):
        self.b, self.energy = body, energy
        self.weight = float(np.clip((body.height - 0.8) / 3.5, 0.1, 0.9)) if weight is None else weight
        self.legs, self.toes, self.opened = body.of("leg"), {}, {}
        self.pace = math.sqrt(max(body.height, 0.2) / 1.8)          # larger bodies take longer for the same thing

    def times(self, duration):
        n = max(int(round(duration * FPS)), 2)
        return np.linspace(0, duration, n + 1)

    def deg(self, x):
        return math.radians(x) * self.energy

    # ------------------------------------------------------------ small things everything does

    def hang(self, l):
        return unit(l.tip - self.b.at[l.name])

    def settle_arms(self, s):
        """Arms held out to the side at rest come down; nobody walks with arms spread."""
        for l in self.b.of("arm"):
            d = self.hang(l)
            if abs(d[0]) > 0.75 and self.legs:
                s.turn(l.name, toward(d, -UP, math.radians(62)))

    def wag(self, s, x, degrees, lag=0.13, axis=None):
        """A wave that runs down the tail."""
        for l in self.b.of("tail"):
            for i, b in enumerate(l.bones):
                a = axis if axis is not None else (Y if abs(self.hang(l)[1]) < 0.8 else Z)
                s.turn(b, a * self.deg(degrees) * (0.5 + 0.5 * (i + 1) / len(l.bones)) * 2 / (1 + len(l.bones)) * wave(x, lag * i))

    def steady_head(self, s, keep=0.7):
        """The head stays level while the trunk moves."""
        if self.b.head:
            total = sum((s.turns.get(b, np.zeros(3)) for b in [self.b.main, *self.b.spine]), np.zeros(3))
            for b in self.b.head.bones:
                s.turn(b, -keep * total / len(self.b.head.bones))

    def plant(self, s):
        for l in self.legs:
            s.reach[l.name] = np.zeros(3)
            s.pitch[l.name] = np.zeros(3)
            s.down.add(l.name)

    def rest_wings(self, s, x, degrees=2.0):
        for l in self.b.of("wing"):
            s.turn(l.name, toward(self.hang(l), UP, self.deg(degrees) * wave(x)))

    def _spread(self, l):
        """Turns in model space that open a wing for flight, one per bone: every link reaches out to the side and its
        membrane lies flat behind it, however the wing is held at rest."""
        if l.name not in self.opened:
            out, sides = [], 1.0 if self.hang(l)[0] >= 0 else -1.0
            for i, b in enumerate(l.bones):
                p = self.b.points[b] - self.b.at[b]
                last = i + 1 == len(l.bones)
                if not last:
                    d = self.b.at[l.bones[i + 1]] - self.b.at[b]
                elif len(p):                    # along the leading edge: of what is far out, the highest and foremost
                    far = np.linalg.norm(p, axis=1)
                    far = p[far > 0.75 * far.max()]
                    d = far[(far[:, 1] - far[:, 2]).argmax()]
                else:
                    d = l.tip - self.b.at[b]
                long, d = float(np.linalg.norm(d)), unit(d)
                up = math.asin(float(np.clip(d[1], -1, 1)))
                back = math.asin(float(np.clip(d[2], -1, 1)))
                up, back = float(np.clip(up, *np.radians((-10, 18)))), float(np.clip(back, *np.radians((-12, 32))))
                to = np.array([sides * math.cos(up) * math.cos(back), math.sin(up), math.cos(up) * math.sin(back)])
                r = swing(d, to)
                skin = p.mean(0) if len(p) else np.zeros(3)
                skin = r @ (skin - d * (skin @ d))
                if np.linalg.norm(skin) > 0.12 * long:          # which way the membrane hangs from the bone
                    u, v = unit(skin), Z - UP * math.tan(math.radians(8))
                    v = unit(v - to * (v @ to))
                    a = math.atan2(float(np.cross(u, v) @ to), float(u @ v))
                    if abs(a) < math.radians(130):
                        r = vec(to * a) @ r
                out.append(unvec(r))
            self.opened[l.name] = sides, out
        return self.opened[l.name]

    def wing(self, s, l, spread, up, pitch=None, back=None):
        """Poses a wing. spread: 0 as at rest, 1 open for flight; up, pitch, back: radians for every bone, in model space,
        so that a bone does not add to what the one before it does."""
        sides, opened = self._spread(l)
        before = np.eye(3)
        for i, b in enumerate(l.bones):
            g = (vec(Z * sides * up[i]) @ vec(-Y * sides * (back[i] if back else 0))
                 @ vec(X * (pitch[i] if pitch else 0)) @ vec(opened[i] * spread))
            s.turn(b, unvec(before.T @ g))
            before = g

    # ------------------------------------------------------------ standing

    def idle(self, c):
        """Breathing, a slow shift of weight over planted feet, a look around."""
        breaths = 2
        T = c.get("duration") or whole(3.4 * self.pace ** 0.7)
        sway = 0 if c["type"] == "breathe" else 1
        leg = self.b.leg
        out = []
        for t in self.times(T):
            x, s = t / T, State()
            b = 0.5 - 0.5 * math.cos(2 * math.pi * (x * breaths + 0.06 * math.sin(4 * math.pi * x)))      # in quickly, out slowly
            self.plant(s)
            s.shift = np.array([sway * 0.03 * leg * wave(x), -0.012 * leg * (1 - b), 0.008 * leg * sway * wave(2 * x)]) * self.energy
            s.turn(self.b.main, -Z * self.deg(1.2) * sway * wave(x))
            top = self.b.spine[-1] if self.b.spine else None
            s.turn(top, X * self.deg(1.6) * b)
            if top:
                s.moves[top] = UP * 0.006 * self.b.height * b * self.energy
            for l in self.b.of("arm"):
                out_ = np.array([-1.0 if l.side == "l" else 1.0, 0, 0])
                s.turn(l.name, toward(self.hang(l), out_, self.deg(2.2) * b) + X * self.deg(1.5) * wave(x, 0.1))
                if len(l.bones) > 1:
                    s.turn(l.bones[1], toward(self.hang(l), FORWARD, self.deg(5 + 1.5 * b)))
            self.settle_arms(s)
            self.steady_head(s, 0.9)
            if self.b.head:
                look = smooth((x - 0.15) / 0.12) - smooth((x - 0.42) / 0.12) - 0.7 * (smooth((x - 0.6) / 0.12) - smooth((x - 0.85) / 0.1))
                s.turn(self.b.head.bones[-1], Y * self.deg(9) * sway * look - X * self.deg(1.2) * b)
            self.wag(s, x * (1 if self.weight > 0.5 else 2), 8)
            self.rest_wings(s, x * breaths)
            out.append(s)
        take = Take(T, True, out)
        self.fit_legs(take, reach=0.997)
        return take

    # ------------------------------------------------------------ going

    def gait(self, kind, name, froude):
        """(phase of every leg, share of the time a foot is down, name)."""
        n = self.b.rows
        if name in (None, "auto"):
            name = "bipedal" if n <= 1 else "tripod" if n > 2 else \
                ("gallop" if froude > 2.0 and self.weight < 0.75 else "trot") if kind == "run" else "walk"
        where = {}
        for l in self.legs:
            left = l.side == "l"
            where[l.name] = {
                "bipedal": 0.0 if left else 0.5,
                "walk": ((0.0 if left else 0.5) + (0.0 if l.row == n - 1 else 0.25 if l.row == 0 else 0.125)) % 1,
                "trot": 0.5 * ((left + l.row) % 2), "tripod": 0.5 * ((left + l.row) % 2), "pace": 0.0 if left else 0.5,
                "gallop": (0.0 if l.row == n - 1 else 0.5) + (0.0 if left else 0.12),
                "hop": 0.0 if l.row == n - 1 else 0.4,
            }[name]
        # slow: feet stay longer on the ground (measured on walking and running animals)
        duty = float(np.clip(0.52 * max(froude, 1e-3) ** -0.14, 0.34, 0.74)) * (0.8 if kind == "run" else 1)
        if name in ("tripod", "walk"):
            duty = max(duty, 0.56)
        if kind == "walk" and name == "bipedal":
            duty = max(duty, 0.58)
        return where, duty, name

    def go(self, c):
        """Walking, running and turning on the spot: one machine, a speed and a turning rate."""
        kind, leg = c["type"], self.b.leg
        if not self.legs:
            return self.slither(c) if self.b.of("tail", "head") and self.b.long else self.glide(c)
        normal = {"walk": 0.16 - 0.06 * self.weight, "run": 1.3 - 0.5 * self.weight, "turn": 0.1}[kind]
        v = c.get("speed") or math.sqrt(normal * G * leg)
        rate = math.radians(c.get("degrees_per_second") or 100 / self.pace) * (-1 if c.get("direction") == "right" else 1)
        radius = float(np.mean([np.linalg.norm(l.tip[[0, 2]]) for l in self.legs]))
        if kind == "turn":
            v = abs(rate) * radius
        froude = v * v / (G * leg)
        stride = c.get("stride") or 2.3 * leg * max(froude, 0.02) ** 0.3
        where, duty, gait = self.gait("walk" if kind == "turn" else kind, c.get("gait"), froude)
        most = (0.85 if kind == "run" else 0.72) * leg / duty             # how far a leg can follow the ground
        stride = min(stride, most, *self._room(where, duty))
        if kind == "turn" and (a := self._turn_room()) < abs(rate) * duty * stride / v and not c.get("duration"):
            T = max(a / (abs(rate) * duty), 0.45 * self.pace)           # smaller steps, and a slower turn when that is not enough
            if "degrees_per_second" not in c:
                rate *= min(a / (abs(rate) * duty * T), 1)
                v = abs(rate) * radius
            stride = v * T
        T = c.get("duration") or whole(stride / v)
        ground = self._ground(kind, v, rate)
        lift = leg * ((0.10 if kind != "run" else 0.2) + 0.05 * (1 - self.weight)) * self.energy * c.get("lift", 1.0)
        first = self.legs[0].name if gait == "tripod" else min(where, key=where.get)
        for _ in range(8):
            out = [self._step(t / T, T, kind, where, duty, gait, ground, lift, v, rate, where[first]) for t in self.times(T)]
            take = Take(T, True, out, ground=ground)
            if self.fit_legs(take, 0.2 * leg, kind == "walk", 0.94 if kind == "run" else 0.97):
                break
            T = whole(T * 0.88)                       # shorter, quicker steps
        take.events = sorted(({"time": round(where[l.name] * T % T, 4), "name": "step_" + l.name} for l in self.legs), key=lambda e: e["time"])
        take.info = {"gait": gait, "duty": round(duty, 3), "froude": round(froude, 3),
                     **({"degrees_per_second": round(math.degrees(rate), 1)} if kind == "turn" else {"speed": round(float(v), 3), "stride": round(float(v * T), 3)})}
        return take

    def _wide(self, l, axis):
        p = self.b.cloud(l.foot or l.bones[-1])
        return float(np.ptp(p[p[:, 1] < l.tip[1] + 0.3 * l.length][:, axis]))

    def _room(self, where, duty):
        """Strides at which legs behind each other on one side just do not meet, when they move against each other."""
        for a in self.legs:
            for b in self.legs:
                if a.side == b.side and b.row == a.row + 1:
                    apart = abs(math.sin(math.pi * (where[a.name] - where[b.name])))
                    gap = np.linalg.norm((a.tip - b.tip)[[0, 2]]) - (self._wide(a, 2) + self._wide(b, 2)) / 2
                    if apart > 0.1:
                        yield max(gap, 0.3 * self._wide(a, 2)) * 1.1 / (apart * duty)

    def _turn_room(self):
        """Angle a foot may sweep before it meets the one on the other side."""
        out = math.radians(70)
        for l in self.legs:
            for o in self.legs:
                if l.side == "l" and o.side == "r" and l.row == o.row:
                    gap = np.linalg.norm((l.tip - o.tip)[[0, 2]]) - (self._wide(l, 0) + self._wide(o, 0)) / 2
                    out = min(out, max(gap, 0.02) * 1.05 / max(abs(l.tip[2]), abs(o.tip[2]), 1e-6))
        return out

    def _ground(self, kind, v, rate):
        if kind == "turn":
            return lambda l, t: vec(-Y * rate * t) @ l.tip - l.tip
        return lambda l, t: -FORWARD * v * t

    def _foot(self, l, phase, T, duty, ground, lift, kind):
        """(offset of the sole, pitch of the foot, where the toe stands or None, down?)"""
        on, off = duty * T, (1 - duty) * T
        heel = math.radians(38 if kind == "run" else 27 if kind == "walk" else 12) * min(self.energy, 1.3) if l.foot else 0.0

        def standing(t):                    # late in the step the heel comes up and the foot rolls over its toe
            p, x = ground(l, t - on / 2), t / on
            a = -heel * smooth((x - 0.5) / 0.5) ** 1.3 if heel else 0.0
            if not a:
                return p, 0.0, None
            toe = self.toe(l)
            return p + (toe - l.tip) - vec(X * a) @ (toe - l.tip), a, toe + p

        if phase < duty:
            p, a, toe = standing(phase * T)
            return p, a, toe, True
        x = (phase - duty) / (1 - duty)
        (p0, a0, _), p1 = standing(on), ground(l, -on / 2)
        v0, v1 = (p0 - standing(on - 2e-3)[0]) / 2e-3 * off * 0.8, (ground(l, 1e-3 - on / 2) - p1) / 1e-3 * off * 0.8
        h00, h10, h01, h11 = 2 * x ** 3 - 3 * x * x + 1, x ** 3 - 2 * x * x + x, 3 * x * x - 2 * x ** 3, x ** 3 - x * x
        p = h00 * p0 + h10 * v0 + h01 * p1 + h11 * v1
        y = x ** 0.85
        up = lift * (16 * y * y * (1 - y) ** 2) ** 0.75
        # the foot hangs behind first, then shows its toe to the front
        a = a0 * (1 - smooth(x / 0.6)) * (1 + 0.6 * math.sin(math.pi * min(x / 0.6, 1)))
        a += math.radians(12) * math.sin(math.pi * max(x - 0.5, 0) / 0.5) ** 2 if l.foot else 0
        return p + UP * up, a, None, False

    def toe(self, l):
        if l.name not in self.toes:
            p = self.b.cloud(l.foot)
            p = p[p[:, 1] < p[:, 1].min() + 0.25 * np.ptp(p[:, 1]) + 1e-6]
            self.toes[l.name] = np.array([l.tip[0], l.tip[1], p[:, 2].min()])
        return self.toes[l.name]

    def _step(self, x, T, kind, where, duty, gait, ground, lift, v, rate, lead):
        s, b, leg = State(), self.b, self.b.leg
        run, turn = kind == "run", kind == "turn"
        calm = 1 - 0.45 * self.weight
        for l in self.legs:
            ph = (x - where[l.name]) % 1
            p, toe, stand, down = self._foot(l, ph, T, duty, ground, lift, kind)
            s.reach[l.name] = p
            back = (ph - duty / 2) * T if down else duty * T * (0.5 - smooth((ph - duty) / (1 - duty)))
            yaw = vec(-Y * rate * back) if turn else np.eye(3)
            s.pitch[l.name] = unvec(yaw @ vec(X * toe))
            if down:
                s.down.add(l.name)
                if stand is not None and not turn:
                    s.stand[l.name] = self.toe(l), stand
        y = x - lead
        mid = y - duty / 2                  # 0 when the leading leg is upright
        two = math.cos(4 * math.pi * mid)
        side = {"bipedal": 1.0, "pace": 0.8, "walk": 0.5, "hop": 0.0}.get(gait, 0.25)
        bob = {"bipedal": 1.0, "pace": 0.9, "trot": 0.9, "walk": 0.45, "tripod": 0.5}.get(gait, 0.0) * (0.5 if turn else 1)
        e = self.energy
        # walking is a pendulum upside down, highest over the leg; running is a spring, lowest over the leg
        height = (-0.055 if run else 0.022) * leg * bob * two * e * (1.15 - 0.3 * self.weight)
        if gait in ("gallop", "hop"):
            height = 0.07 * leg * math.sin(2 * math.pi * (y - 0.68)) * e
        over = math.cos(2 * math.pi * mid)          # +1 over the left leg for bipeds (the leading one)
        lean_side = self._left(where)
        s.shift = np.array([lean_side * 0.05 * leg * side * over * (0.6 if run else 1) * e, height, 0])
        swing_ = math.cos(2 * math.pi * y)            # +1 as the leading foot touches down
        pelvis = self.deg(5 if run else 4) * side * swing_ * lean_side
        pitch = self.deg(9 * calm if run else 2.5) * (1 if b.rows <= 1 else 0.35)
        roll = self.deg(2.2) * side * over * lean_side * calm
        main = Y * pelvis - X * pitch * 0.5 + Z * roll
        if gait in ("gallop", "hop"):
            main = main + X * self.deg(7 * calm) * math.sin(2 * math.pi * (y - 0.45))
        if turn:
            main = Z * self.deg(2) * np.sign(rate) + Y * self.deg(3) * np.sign(rate)
        else:
            main = main + X * self.deg(0.8) * bob * math.sin(4 * math.pi * mid)
        s.turn(b.main, main)
        for i, c in enumerate(b.spine):
            n = len(b.spine)
            if gait in ("gallop", "hop"):
                s.turn(c, -X * self.deg(9 * calm) * math.sin(2 * math.pi * (y - 0.45)) / n)
            s.turn(c, (-Y * pelvis * 1.9 - Z * roll * 1.4 - X * pitch * 0.5) / n)
        self.steady_head(s, 0.85)
        if b.head:
            nod = X * self.deg(1.8 if b.rows <= 1 else 3.5) * math.sin(4 * math.pi * (mid - 0.06)) * (bob or 0.6)
            s.turn(b.head.bones[0], nod)
            s.turn(b.head.bones[-1], -nod * 0.6 + (Y * self.deg(10) * np.sign(rate) if turn else 0))
        for l in b.of("arm"):
            mate = next((m for m in self.legs if m.side == l.side), None)
            ph = (x - (where[mate.name] if mate else 0)) % 1
            big = (34 if run else 20) * calm * (0.4 if turn else 1)
            a = -self.deg(big) * math.cos(2 * math.pi * (ph - 0.03))
            d = self.hang(l) if abs(self.hang(l)[0]) <= 0.75 else -UP
            s.turn(l.name, toward(d, FORWARD, a + self.deg(6 if run else 2)))
            if len(l.bones) > 1:            # the elbow follows a little later and bends more in front
                bend = (75 if run else 14) + (16 if run else 10) * -math.cos(2 * math.pi * (ph - 0.1))
                s.turn(l.bones[1], toward(d, FORWARD, self.deg(max(bend, 3))))
            s.turn(l.name, toward(d, np.array([-1.0 if l.side == "l" else 1, 0, 0]), self.deg(4 if run else 2.5)))
        self.settle_arms(s)
        self.wag(s, x, (14 if run else 18) * calm)
        for l in b.of("tail"):
            s.turn(l.name, X * self.deg(6 if run else 2) * (1 if abs(self.hang(l)[1]) < 0.8 else 0))
        self.rest_wings(s, 2 * x, 3)
        return s

    def _left(self, where):
        """-1 when the leading leg is the left one: the body moves over the leg that carries it."""
        first = min(where, key=where.get)
        side = next(l.side for l in self.legs if l.name == first)
        return -1.0 if side == "l" else 1.0

    def glide(self, c):
        """Going without legs: leaning into the direction, slightly up and down."""
        take = self.float_({**c, "type": "float", "duration": c.get("duration")})
        kind, rate = c["type"], -1 if c.get("direction") == "right" else 1
        for s in take.frames:
            s.turn(self.b.main, Z * self.deg(5) * rate if kind == "turn" else -X * self.deg(12 if kind == "run" else 6))
        take.notes.append(f"'{c['type']}': this body has no legs, so it glides")
        take.info = {"gait": "glide", "speed": c.get("speed") or (4.0 if kind == "run" else 1.5)}
        return take

    def slither(self, c):
        """A wave that runs from head to tail as fast as the ground passes, so the body follows its own track."""
        kind = c["type"]
        chains = [l.bones for l in self.b.of("head", "tail")]
        front, back = self.b.lo[2], self.b.hi[2]
        long = back - front
        v = c.get("speed") or float(max((1.2 if kind == "run" else 0.55) * math.sqrt(G * self.b.height), (0.6 if kind == "run" else 0.25) * long)) * (1 if kind != "turn" else 0.6)
        length = c.get("stride") or float(long) / 1.35
        T = c.get("duration") or whole(length / v)
        most = self.deg(34 if kind == "run" else 28)
        rate = -1 if c.get("direction") == "right" else 1
        out = []

        def heading(z, x):
            k = (z - front) / long          # the head swings least
            return most * (0.35 + 0.65 * smooth(k * 1.6)) * math.cos(2 * math.pi * (z / length - x)) + \
                (self.deg(26) * rate * (0.5 - k) if kind == "turn" else 0)

        def centre(b):
            p = self.b.points[b]
            return float(p[:, 2].mean()) if len(p) else float(self.b.at[b][2])

        for t in self.times(T):
            x, s = t / T, State()
            zero = heading(float(self.b.at[self.b.main][2]), x)
            s.turn(self.b.main, Y * zero)
            s.shift = X * most * 0.6 * length / (2 * math.pi) * -math.sin(2 * math.pi * (self.b.at[self.b.main][2] / length - x)) * 0.6
            for bones in chains:
                last = zero
                for b in bones:
                    h = heading(centre(b), x)
                    h = h * 0.45 if self.b.head and b == self.b.head.bones[-1] else h
                    s.turn(b, Y * (h - last))
                    last = h
            out.append(s)
        take = Take(T, True, out)
        take.info = {"gait": "slither", "speed": round(float(v), 3), "stride": round(length, 3)}
        return take

    # ------------------------------------------------------------ off the ground

    def fly(self, c):
        wings = self.b.of("wing")
        if not wings:
            take = self.glide({**c, "type": "run"})
            take.notes = ["'fly': this body has no wings, so it glides"]
            return take
        span = float(np.mean([l.length for l in wings])) * 2
        T = c.get("duration") or whole(0.42 * math.sqrt(max(span, 0.1)) * (0.85 + 0.5 * self.weight))
        flap = c.get("degrees", 36) * (1 - 0.2 * self.weight)
        out = []

        def beat(x):                        # down in 58 % of the time pushes, up is quicker
            x = x % 1
            return math.cos(math.pi * x / 0.58) if x < 0.58 else -math.cos(math.pi * (x - 0.58) / 0.42)

        for t in self.times(T):
            x, s = t / T, State()
            for l in wings:
                n = len(l.bones)
                up, pitch, back = [], [], []
                for i in range(n):              # the shoulder drives; what is further out swings wider and comes later
                    far = (i + 1) / n
                    late = 0.10 * i / max(n - 1, 1) if n > 1 else 0
                    fold = max(math.sin(2 * math.pi * (x - late - 0.56)), 0) ** 1.5 * far ** 2 if i else 0      # the hand gives way going up
                    up.append(self.deg(flap) * (0.6 + 0.4 * far) * (beat(x - late) + 0.12) - self.deg(20) * fold)
                    pitch.append(-self.deg(13) * far * math.sin(2 * math.pi * (x - late + 0.02)))
                    back.append(self.deg(18) * fold)
                self.wing(s, l, 1, up, pitch, back)
            lift = 0.5 - 0.5 * math.cos(2 * math.pi * (x - 0.10))
            s.shift = UP * 0.05 * span * (lift - 0.5) * self.energy
            s.turn(self.b.main, X * self.deg(2.5) * math.sin(2 * math.pi * (x - 0.05)) - X * self.deg(4))
            self.steady_head(s, 0.9)
            for l in self.legs:             # drawn up and back
                d = self.hang(l)
                s.turn(l.name, toward(d, Z, self.deg(48) + self.deg(4) * wave(x, 0.3)))
                if len(l.bones) > 1:
                    s.turn(l.bones[1], toward(d, Z if l.pole is not None and l.pole[2] < 0 else FORWARD, self.deg(38)))
            for l in self.b.of("arm"):
                s.turn(l.name, toward(self.hang(l), Z, self.deg(28) + self.deg(3) * wave(x, 0.25)))
            self.wag(s, x, 7, 0.1, X)
            out.append(s)
        take = Take(T, True, out)
        take.info = {"gait": "flap", "beats_per_second": round(1 / T, 2), "speed": c.get("speed") or round(2.2 * math.sqrt(G * span) * 0.6, 2)}
        return take

    def float_(self, c):
        T = c.get("duration") or whole(3.2 * self.pace ** 0.8)
        out = []
        for t in self.times(T):
            x, s = t / T, State()
            s.shift = UP * 0.045 * self.b.height * wave(x) * self.energy
            s.turn(self.b.main, X * self.deg(1.8) * wave(x, 0.2) + Z * self.deg(1.4) * wave(x, 0.45))
            for k, b in enumerate(self.b.spine):
                s.turn(b, X * self.deg(1.2) * wave(x, 0.3 + 0.08 * k))
            for l in [*self.legs, *self.b.of("arm")]:
                d = self.hang(l)
                for i, b in enumerate(l.bones):
                    way = Z if l.kind == "leg" else FORWARD
                    s.turn(b, toward(d, way if i == 0 or l.kind == "arm" else Z, self.deg(8 - 2 * i) + self.deg(3.5) * wave(x, 0.18 + 0.12 * i)))
            loose = [l for l in self.b.limbs if l.kind == "other"]
            for k, l in enumerate(loose):   # parts of their own rise one after the other
                s.moves[l.name] = UP * 0.018 * self.b.height * wave(x, 0.12 + 0.11 * k) * self.energy
            self.steady_head(s, 0.8)
            for l in self.b.of("wing"):
                self.wing(s, l, 1, [self.deg(9) * (1 + 0.5 * i) * wave(2 * x, 0.08 * i) for i in range(len(l.bones))])
            self.wag(s, x, 14, 0.12)
            out.append(s)
        return Take(T, True, out, info={"gait": "float"})

    def jump(self, c):
        """Down, off the ground, legs drawn up. The last pose is held while the game moves the body."""
        T = c.get("duration") or whole(0.85 * self.pace)
        leg, rise = self.b.leg, c.get("rise", 0.0)
        deep = -(0.24 + 0.08 * self.weight) * leg * min(self.energy, 1.3)
        go = 0.5
        high = curve([(0, 0), (0.3, deep), (0.36, deep), (go, 0.0), (0.62, 0.05 * leg), (1, 0)])
        tuck = curve([(go, 0), (0.72, 0.16 * leg), (1, 0.13 * leg)])
        pitch = curve([(0, 0), (0.33, 1), (go, -0.35), (1, 0.1)])
        arms = curve([(0, 0), (0.33, -1), (go + 0.05, 1.0), (1, 0.55)])
        fly = T * (1 - go)
        return self._air(c, T, lambda x: high(x) + self._up(x, go, rise, fly), lambda x: (tuck(x) if x > go else 0.0) + self._up(x, go, rise, fly),
                         pitch, arms, lambda x: x <= go)

    def _up(self, x, go, rise, fly):
        return rise * (1 - (1 - (x - go) / (1 - go)) ** 2) if x > go and rise else 0.0

    def land(self, c):
        """From the held pose of `jump` to standing: the heavier, the deeper and slower."""
        T = c.get("duration") or whole((0.7 + 0.35 * self.weight) * self.pace)
        leg = self.b.leg
        deep = -(0.2 + 0.16 * self.weight) * leg * min(self.energy, 1.3)
        hit = 0.14
        high = curve([(0, 0), (hit, 0.0), (0.34, deep), (0.44, deep * 0.92), (0.8, 0.012 * leg), (1, 0)])
        tuck = curve([(0, 0.13 * leg), (hit, 0), (1, 0)])
        pitch = curve([(0, 0.1), (hit, 0), (0.38, 0.9), (0.8, -0.08), (1, 0)])
        arms = curve([(0, 0.55), (hit, 0.7), (0.4, -0.5), (0.8, 0.06), (1, 0)])
        take = self._air(c, T, high, tuck, pitch, arms, lambda x: x >= hit)
        take.events = [{"time": round(hit * T, 4), "name": "land"}]
        return take

    def _air(self, c, T, high, tuck, pitch, arms, down):
        out = []
        for t in self.times(T):
            x, s = t / T, State()
            s.shift = UP * float(high(x)) * (1 if self.legs else 0.6)
            for l in self.legs:
                u = float(tuck(x))
                s.reach[l.name] = UP * u + Z * 0.45 * u
                s.pitch[l.name] = -X * math.radians(26) * min(max(u, 0) / (0.16 * self.b.leg), 1.2) * self.energy
                if down(x):
                    s.down.add(l.name)
            p = float(pitch(x))
            quad = self.b.rows > 1
            s.turn(self.b.main, -X * self.deg(5 if quad else 13) * p)
            for b in self.b.spine:
                s.turn(b, -X * self.deg(9) * p / len(self.b.spine) * (0.4 if quad else 1))
            self.steady_head(s, 0.75)
            a = float(arms(x))
            for l in self.b.of("arm"):
                d = self.hang(l) if abs(self.hang(l)[0]) <= 0.75 else -UP
                s.turn(l.name, toward(d, FORWARD, self.deg(62 if a > 0 else 38) * a))
                s.turn(l.name, toward(d, np.array([-1.0 if l.side == "l" else 1, 0, 0]), self.deg(14) * abs(a)))
                if len(l.bones) > 1:
                    s.turn(l.bones[1], toward(d, FORWARD, self.deg(8 + 20 * abs(a))))
            self.settle_arms(s)
            for l in self.b.of("wing"):
                self.wing(s, l, 0.6 * smooth(a), [self.deg(24 + 6 * i) * a for i in range(len(l.bones))])
            for l in self.b.of("tail"):
                for b in l.bones:
                    s.turn(b, X * self.deg(16) * -p / len(l.bones))
            out.append(s)
        take = Take(T, False, out)
        self.fit_legs(take, reach=0.997)
        return take

    # ------------------------------------------------------------ whatever is asked for

    def bones(self, names, where):
        pats = [names] if isinstance(names, str) else names
        hit = [b for b in self.b.order if any(fnmatch.fnmatchcase(b, p) for p in pats)]
        if not hit:
            raise ConfigError(f"{where}: no bone matches {', '.join(pats)}")
        return hit

    def periodic(self, c):
        """Joints that turn or move back and forth, each a little later than the one before."""
        T = c.get("duration", 2.0)
        out = []
        for t in self.times(T):
            s = State()
            if c.get("plant"):
                self.plant(s)
            for m in c["motions"]:
                axis = {"x": X, "y": Y, "z": Z}[m.get("axis", "x")] if isinstance(m.get("axis", "x"), str) else unit(np.array(m["axis"], float))
                for i, b in enumerate(self.bones(m["bones"], f"clip '{c['id']}'")):
                    x = t / T * m.get("cycles", 1) - m.get("phase", 0) - m.get("delay", 0) * i
                    if m.get("spin"):       # round and round
                        s.turn(b, axis * 2 * math.pi * (t / T * m.get("cycles", 1)) * (1 if m["spin"] is True else m["spin"]))
                    else:
                        s.turn(b, axis * self.deg(m.get("degrees", 0)) * wave(x) + axis * math.radians(m.get("offset", 0)))
                    if "move" in m:
                        s.moves[b] = s.moves.get(b, 0) + np.array(m["move"], float) * wave(x) * self.energy
                    if "size" in m:
                        s.sizes[b] = s.sizes.get(b, 1) * (1 + _three(m["size"]) * wave(x) * self.energy)
            out.append(s)
        take = Take(T, True, out, info=self._travel(c, T))
        if c.get("plant"):
            self.fit_legs(take)
        return take

    def _travel(self, c, T):
        """What the game needs to know of a motion that goes somewhere."""
        return {"gait": c["type"], "speed": c["speed"], "stride": round(c["speed"] * T, 3)} if c.get("speed") else {}

    def keys(self, c):
        """Poses at times, with easing between them."""
        ks = sorted(c["keys"], key=lambda k: k["time"])
        T = c.get("duration", ks[-1]["time"])
        if T <= 0 or ks[-1]["time"] > T + 1e-9:
            raise ConfigError(f"clip '{c['id']}': the last key lies after the end, or there is only one at 0")
        loop = c.get("loop", False)
        tracks = {}
        limbs = {l.name: l for l in self.b.limbs} | {b: l for l in self.b.limbs for b in l.bones}
        for k in ks:
            for what in ("turn", "move", "reach", "size"):
                for b, v in k.get(what, {}).items():
                    if b not in self.b.parent:
                        raise ConfigError(f"clip '{c['id']}': unknown bone '{b}'")
                    if what == "reach":
                        if limbs.get(b) is None or limbs[b].kind not in ("leg", "arm"):
                            raise ConfigError(f"clip '{c['id']}': '{b}' is no leg or arm that can reach")
                        b = limbs[b].name
                    tracks.setdefault((what, b), []).append((k["time"], k.get("ease", "sine"), _three(v) if what == "size" else np.array(v, float)))
        # a roll has to come round, whatever the style says about the size of motions
        whole_ = {key for key, v in tracks.items() if key[0] == "turn" and max(np.abs(x[2]).max() for x in v) > 180}
        if loop:
            for key, v in tracks.items():
                if key in whole_ and v[0][0] > 0 and not (v[0][2] % 360).any():      # only the end of a roll is named
                    v.insert(0, (0.0, v[0][1], np.zeros(3)))
                if v[-1][0] < T - 1e-9:
                    v.append((T, v[0][1], v[0][2]))

        def at(track, t, what):
            if t <= track[0][0]:
                first = track[0]
                rest = 1.0 if what == "size" else 0.0
                return rest + (first[2] - rest) * ease("sine", t / first[0]) if first[0] > 0 and not loop else first[2]
            for (t0, _, a), (t1, e, b) in zip(track, track[1:]):
                if t <= t1:
                    return a + (b - a) * ease(e, (t - t0) / (t1 - t0))
            return track[-1][2]

        out = []
        for t in self.times(T):
            s = State()
            if c.get("plant"):
                self.plant(s)
            for (what, b), track in tracks.items():
                v = at(track, t, what)
                if what == "turn":
                    s.turn(b, unvec_euler(v) * (1 if (what, b) in whole_ else self.energy))
                elif what == "move":
                    if b == self.b.main:
                        s.shift = s.shift + v
                    else:
                        s.moves[b] = v
                elif what == "size":
                    s.sizes[b] = v
                else:
                    s.reach[b] = v
                    s.down.discard(b)
            out.append(s)
        take = Take(T, loop, out, info=self._travel(c, T))
        if c.get("plant"):
            self.fit_legs(take)
        return take

    # ------------------------------------------------------------ after the idea: legs that fit, parts that follow

    def pose(self, s, limbs=True):
        """Solves one state."""
        b = self.b
        turns = {k: vec(v) for k, v in s.turns.items()}
        moves = dict(s.moves)
        moves[b.main] = moves.get(b.main, 0) + s.shift
        reach, flat = {}, {}
        if limbs:
            for l in b.limbs:
                if l.name in s.reach:
                    foot = vec(s.pitch.get(l.name, np.zeros(3)))
                    goal = s.reach[l.name] + (l.tip + foot @ (l.end - l.tip) if l.kind == "leg" else l.end)
                    if l.foot:              # a tilted foot must not dig in
                        p = (b.cloud(l.foot) - l.tip) @ foot.T
                        goal = goal + UP * max(-p[:, 1].min() - max(s.reach[l.name][1], 0), 0)
                    reach[l.name] = (goal, None)
                    flat[l.name] = foot
        out = b.solve(turns, moves, reach, flat)
        blunt = [l for l in b.limbs if l.name in reach and l.kind == "leg" and not l.foot]
        for _ in range(2 if blunt else 0):  # a leg that ends in a block rolls over the edge of it
            for l in blunt:
                e = l.bones[-1]
                low = ((b.cloud(e) - b.at[e]) @ b.spin[e].T)[:, 1].min() + b.place[e][1]
                goal = reach[l.name][0]
                reach[l.name] = goal + UP * (b.lo[1] + max(s.reach[l.name][1], 0) - low), None
            out = b.solve(turns, moves, reach, flat)
        for k, v in s.sizes.items():
            out[k] = out[k][0], out[k][1], np.maximum(v, HIDDEN)
        return out

    def fit_legs(self, take, most=None, vault=False, reach=REACH):
        """Lowers the body just enough that every planted foot can be reached. False when that is more than `most`.
        vault: the body rises over the standing leg and sinks between steps, instead of staying low all the time."""
        rigid, need = [l for l in self.legs if len(l.bones) - bool(l.foot) < 2], np.zeros(len(take.frames))
        for k, s in enumerate(take.frames):
            if not s.down:
                continue
            self.pose(s, False)
            for l in self.legs:
                if l.name in s.down and l not in rigid:
                    foot = vec(s.pitch.get(l.name, np.zeros(3)))
                    to = s.reach[l.name] + l.tip + foot @ (l.end - l.tip) - self.b.place[l.name]
                    wide, far = math.hypot(to[0], to[2]), reach * l.length
                    if wide >= far:
                        return False if most else None
                    need[k] = max(need[k], -to[1] - math.sqrt(far * far - wide * wide))
        if most and need.max() > most:
            return False
        if vault and take.loop:
            n = len(need) - 1
            soft = ndimage.gaussian_filter1d(ndimage.maximum_filter1d(need[:n], max(n // 10, 1), mode="wrap"), n * 0.06, mode="wrap")
            soft += max((need[:n] - soft).max(), 0)
            need = np.append(soft, soft[0])
        else:
            need[:] = need.max()
        for s, y in zip(take.frames, need):
            s.shift = s.shift - UP * y
        if rigid and len(rigid) == len(self.legs):      # stiff legs: the body rides on whichever foot is lowest
            for s in take.frames:
                if s.down:
                    self.pose(s)
                    low = min(((self.b.cloud(l.name) - self.b.at[l.name]) @ self.b.spin[l.name].T)[:, 1].min() + self.b.place[l.name][1] for l in self.legs if l.name in s.down)
                    s.shift = s.shift - UP * (low - self.b.lo[1])
        return True

    def follow(self, take, amount=1.0, drag=0.0):
        """Tails, cloth, ears and chains come after what holds them, swing past and settle."""
        b = self.b
        chains = [l.bones for l in b.of("tail", "trail")]
        for l in b.limbs:
            used = set(l.bones)
            for x in l.under:
                if x not in used and b.parent[x] in l.bones and not (l.kind == "leg"):
                    line = [x]
                    while len(b.kids[line[-1]]) == 1:
                        line.append(b.kids[line[-1]][0])
                    if b._kind(x) == "trail" or l.kind in ("tail", "trail"):
                        chains.append(line)
                        used |= set(line)
        if not chains or amount <= 0:
            return
        n = len(take.frames) - 1
        spin, place = {}, {}
        holders = {b.parent[c[0]] for c in chains if b.parent[c[0]]}
        for s in take.frames:
            self.pose(s)
            for h in holders:
                spin.setdefault(h, []).append(unvec(b.spin[h]))
                place.setdefault(h, []).append(b.place[h].copy())
        speed = take.info.get("speed", 0) if take.loop else 0
        for c in chains:
            h = b.parent[c[0]]
            if h is None:
                continue
            d, p = np.array(spin[h]), np.array(place[h])
            for i, x in enumerate(c):
                tip = b.at[c[i + 1]] if i + 1 < len(c) else (b.points[x].mean(0) * 2 - b.at[x] if len(b.points[x]) else b.at[x] - UP * 0.1)
                out = tip - b.at[x]
                size = max(float(np.linalg.norm(out)), 0.05)
                f = 2.1 / math.sqrt(size) * (1.15 - 0.5 * self.weight)
                d2, p2 = spring(d, f, take.duration / n, take.loop), spring(p, f, take.duration / n, take.loop)
                turn = (d2 - d) * 0.8 + np.cross(unit(out), p2 - p) / size * 0.7
                big = np.linalg.norm(turn, axis=1, keepdims=True)
                turn = turn * np.where(big > 1e-9, np.tanh(big / 0.6) * 0.6 / np.maximum(big, 1e-9), 1) * amount
                blow = toward(unit(out), Z, min(0.12 * speed * (1 + drag), 0.5) / len(c)) if b._kind(x) == "trail" else 0
                for k, s in enumerate(take.frames):
                    s.turn(x, turn[k] + blow)
                d, p = d2, p2


def _three(v):
    return np.array([v] * 3 if isinstance(v, (int, float)) else v, float)


def spring(v, hz, step, loop):
    """What a damped spring makes of a motion. A loop stays a loop."""
    n = len(v) - 1
    x = v[:-1] if loop else np.vstack([np.repeat(v[:1], n, 0), v, np.repeat(v[-1:], 2 * n, 0)])
    w, w0 = 2 * np.pi * np.fft.rfftfreq(len(x), step), 2 * np.pi * hz
    base = x[0] if not loop else 0
    h = w0 * w0 / (w0 * w0 - w * w + 2j * 0.42 * w0 * w)
    y = np.fft.irfft(np.fft.rfft(x - base, axis=0) * h[:, None], len(x), axis=0) + base
    return np.vstack([y, y[:1]]) if loop else y[n:2 * n + 1]


def unvec_euler(e):
    return unvec(rotation(Z, e[2]) @ rotation(Y, e[1]) @ rotation(X, e[0])) if np.any(e) else np.zeros(3)


EASES = ("linear", "step", "sine", "quad_in", "quad_out", "cubic", "cubic_in", "cubic_out", "expo_in", "expo_out", "back_in", "back_out", "bounce", "elastic")


def ease(name, x):
    x = min(max(x, 0.0), 1.0)
    if name == "linear":
        return x
    if name == "step":
        return 1.0 if x >= 1 else 0.0
    if name == "sine":
        return 0.5 - 0.5 * math.cos(math.pi * x)
    if name == "cubic":
        return 4 * x ** 3 if x < 0.5 else 1 - (2 - 2 * x) ** 3 / 2
    if name in ("quad_out", "cubic_out", "expo_out", "back_out"):
        return 1 - ease(name.replace("out", "in"), 1 - x)
    if name == "quad_in":
        return x * x
    if name == "cubic_in":
        return x ** 3
    if name == "expo_in":
        return 0.0 if x <= 0 else 2 ** (10 * x - 10) * (1 if x < 1 else 1) if x < 1 else 1.0
    if name == "back_in":
        return 2.70158 * x ** 3 - 1.70158 * x * x
    if name == "elastic":
        return 0.0 if x <= 0 else 1.0 if x >= 1 else 2 ** (-9 * x) * math.sin((x * 10 - 0.75) * 2 * math.pi / 3) + 1
    if name == "bounce":
        for a, b, c in ((1 / 2.75, 0, 0), (2 / 2.75, 1.5, .75), (2.5 / 2.75, 2.25, .9375), (9, 2.625, .984375)):
            if x < a:
                y = x - b / 2.75
                return 7.5625 * y * y + c
    raise ConfigError(f"unknown easing '{name}' (known: {', '.join(EASES)})")


MAKERS = {"idle": Maker.idle, "breathe": Maker.idle, "walk": Maker.go, "run": Maker.go, "turn": Maker.go, "fly": Maker.fly,
          "float": Maker.float_, "jump": Maker.jump, "land": Maker.land, "periodic": Maker.periodic, "keys": Maker.keys}
