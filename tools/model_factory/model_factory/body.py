"""What a skeleton can do: which bones are legs, arms, wings or tail, how long they are, and poses solved for them.

Reads a finished asset (bones, cuboids, meshes), so it works for every model, whoever made its bones. Names are
believed first; bones with unknown names are judged by where they are. `limbs` in a motion file overrides both.

Turns are written in the axes of the model (X right, Y up, -Z forward), not in those of the bone, so the same motion
fits rigs whose bones are turned at rest.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .asset import bone_matrices
from .errors import ConfigError
from .mathx import mat_to_quat, quat_to_mat

WORDS = {
    "leg": {"leg", "thigh", "shin", "calf", "knee", "foot", "claw", "paw", "hoof", "ankle", "legs", "feet"},
    "arm": {"arm", "forearm", "hand", "shoulder", "elbow", "wrist", "arms"},
    "wing": {"wing", "wings", "fin"},
    "tail": {"tail"},
    "head": {"head", "neck", "skull"},
    "trail": {"cape", "cloth", "cloak", "chain", "rope", "ribbon", "scarf", "antenna", "ear", "hair", "banner", "hang", "hose", "tassel", "strap"},
}
TRUNK = {"root", "body", "torso", "hips", "pelvis", "spine", "chest", "trunk", "base", "waist", "abdomen", "thorax", "front"}
KINDS = (*WORDS, "other")


def words(name):
    return [w.rstrip("0123456789") for w in name.split("_")]


def side_of(name):
    w = set(name.split("_"))
    return "l" if w & {"l", "left"} else "r" if w & {"r", "right"} else ""


@dataclass
class Limb:
    kind: str
    bones: list                             # from the trunk outwards
    side: str
    under: list = field(default_factory=list)       # every bone it carries, itself included
    tip: np.ndarray | None = None           # model space, at rest
    foot: str | None = None                 # legs: the bone that stays flat
    pole: np.ndarray | None = None          # legs, arms: where the middle joint points
    length: float = 0.0
    end: np.ndarray | None = None           # legs, arms: what `reach` places: the ankle, or the tip without a foot
    row: int = 0                            # legs: 0 in front
    phase: float = 0.0

    @property
    def name(self):
        return self.bones[0]


def rotation(axis, degrees):
    a = np.asarray(axis, float)
    return vec(a / np.linalg.norm(a) * np.radians(degrees))


def vec(v):
    """Rotation vector (radians) to matrix."""
    a = float(np.linalg.norm(v))
    if a < 1e-12:
        return np.eye(3)
    x, y, z = np.asarray(v, float) / a
    k = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])
    return np.eye(3) + np.sin(a) * k + (1 - np.cos(a)) * k @ k


def unvec(r):
    """Matrix to rotation vector, below half a turn."""
    q = mat_to_quat(r)
    q = q if q[3] >= 0 else -q
    s = float(np.linalg.norm(q[:3]))
    return q[:3] * (2 * np.arctan2(s, q[3]) / s) if s > 1e-12 else np.zeros(3)


def unit(v):
    return v / max(float(np.linalg.norm(v)), 1e-12)


class Body:
    def __init__(self, d, limbs=None):
        self.d, self.order = d, []
        self.parent = {b["id"]: b["parent"] for b in d["bones"]}
        self.kids = {b: [c for c, p in self.parent.items() if p == b] for b in self.parent}
        todo = [b for b, p in self.parent.items() if p is None]
        while todo:
            b = todo.pop(0)
            self.order.append(b)
            todo += self.kids[b]
        rest = bone_matrices(d)
        self.rest = rest
        self.at = {b: m[:3, 3] for b, m in rest.items()}
        self.turned = {b: m[:3, :3] for b, m in rest.items()}
        self.local = {b: np.linalg.inv(rest[p]) @ rest[b] if p else rest[b] for b, p in self.parent.items()}
        self._geometry()
        self._limbs(limbs or [])
        self._trunk()

    def _geometry(self):
        pts = {b: [] for b in self.parent}
        mass, centre = {b: 0.0 for b in self.parent}, {b: np.zeros(3) for b in self.parent}
        corner = np.array([[x, y, z] for x in (-.5, .5) for y in (-.5, .5) for z in (-.5, .5)])
        for c in self.d["cuboids"]:
            m = self.rest[c["bone"]]
            p = (corner * c["size"]) @ quat_to_mat(c["rotation"]).T + c["center"]
            p = p @ m[:3, :3].T + m[:3, 3]
            pts[c["bone"]].append(p)
            v = float(np.prod(c["size"]))
            mass[c["bone"]] += v
            centre[c["bone"]] += v * p.mean(0)
        for m in self.d["meshes"]:
            p = np.array(m["positions"], float).reshape(-1, 3)
            w, j = np.array(m["weights"], float).reshape(len(p), -1), np.array(m["joints"], int).reshape(len(p), -1)
            main = j[np.arange(len(p)), w.argmax(1)]
            for k, b in enumerate(m["bones"]):
                if (main == k).any():
                    pts[b].append(p[main == k])
        self.points = {b: np.vstack(p) if p else np.zeros((0, 3)) for b, p in pts.items()}
        everything = np.vstack([p for p in self.points.values() if len(p)] or [np.zeros((1, 3))])
        self.lo, self.hi = everything.min(0), everything.max(0)
        self.size = float(max(np.ptp(everything, axis=0).max(), 1e-6))
        self.height = float(max(self.hi[1] - self.lo[1], 1e-6))
        total = sum(mass.values())
        self.heavy = sum(centre.values()) / total if total else everything.mean(0)
        self.mass = mass

    def below(self, b):
        out = [b]
        for x in out:
            out += self.kids[x]
        return out

    def cloud(self, b):
        """Every corner of what a bone carries."""
        return np.vstack([self.points[x] for x in self.below(b)])

    # ---------------------------------------------------------------- finding limbs

    def _kind(self, b):
        w = words(b)
        for k, names in WORDS.items():
            if names & set(w):
                return k
        return "trunk" if TRUNK & set(w) else None

    def _limbs(self, told):
        for l in told:
            for b in l["bones"]:
                if b not in self.parent:
                    raise ConfigError(f"limbs: unknown bone '{b}'")
            for a, b in zip(l["bones"], l["bones"][1:]):
                if self.parent[b] != a:
                    raise ConfigError(f"limbs: '{a}' is not the parent of '{b}'")
        named = {l["bones"][0]: l for l in told}
        self.trunk, self.limbs = [], []
        full = [b for b in self.order if len(self.cloud(b))]
        # several legs on one bone: that bone is trunk, whatever it is called
        for b in full:
            p = self.parent[b]
            if p is not None and p not in self.trunk:
                continue
            k = self._kind(b)
            kids = [c for c in self.kids[b] if c in full]
            if b in named:
                self._add(named[b]["type"], b, named[b]["bones"])
            elif k == "trunk" or (k is None and (p is None or len(kids) > 1)) or (not len(self.points[b]) and k is None):
                self.trunk.append(b)
            else:
                self._add(k or self._guess(b), b)
        if not self.trunk:
            raise ConfigError("no trunk was found; write the limbs into the motion file")
        legs = [l for l in self.limbs if l.kind == "leg"]
        for l in legs:
            self._leg(l)
        rows = []                           # from front to back; feet about level share a row
        for l in sorted(legs, key=lambda l: l.tip[2]):
            if rows and abs(l.tip[2] - rows[-1][0].tip[2]) < 0.12 * self.size and (not l.side or l.side not in [x.side for x in rows[-1]]) and len(rows[-1]) < 2:
                rows[-1].append(l)
            else:
                rows.append([l])
        for i, r in enumerate(rows):
            for l in r:
                l.row = i
                if not l.side and len(r) == 2:
                    l.side = "l" if l.tip[0] == min(x.tip[0] for x in r) else "r"
        self.rows = len(rows)
        for l in self.limbs:
            if l.kind == "arm":
                self._arm(l)

    def _add(self, kind, b, bones=None):
        under = [x for x in self.below(b) if len(self.cloud(x))]
        if bones is None:                   # the longest way out
            far = max(under, key=lambda x: (np.linalg.norm(self.cloud(x).mean(0) - self.at[b]) if len(self.cloud(x)) else 0, x))
            bones = [far]
            while bones[0] != b:
                bones.insert(0, self.parent[bones[0]])
        side = side_of(b)
        c = self.cloud(b).mean(0)
        if not side and kind in ("arm", "wing") and abs(c[0]) > 0.05 * self.size:
            side = "l" if c[0] < 0 else "r"
        last = self.cloud(bones[-1])
        out = unit(last.mean(0) - self.at[b])
        along = (last - self.at[b]) @ out
        tip = last[along > along.max() - 0.1 * max(np.ptp(along), 1e-6)].mean(0)
        l = Limb(kind, list(bones), side, under, tip)
        l.length = float(sum(np.linalg.norm(self.at[y] - self.at[x]) for x, y in zip(bones, bones[1:])) + np.linalg.norm(tip - self.at[bones[-1]]))
        self.limbs.append(l)

    def _guess(self, b):
        p = self.cloud(b)
        ext, mid = np.ptp(p, axis=0), p.mean(0) - self.at[b]
        if p[:, 1].min() < self.lo[1] + 0.06 * self.height and self.at[b][1] > self.lo[1] + 0.2 * self.height and -mid[1] > 0.5 * abs(mid).max():
            return "leg"
        if abs(self.at[b][0]) + abs(p[:, 0].mean()) > 0.15 * self.size and ext[0] > 0.5 * max(ext) and ext[0] > 0.2 * self.size:
            return "wing" if min(ext[1], ext[2]) < 0.25 * max(ext[1], ext[2]) else "arm"
        if abs(p[:, 0].mean()) < 0.1 * self.size and len(self.below(b)) > 1:
            if mid[2] > 0.5 * abs(mid).max() and p[:, 2].max() > self.hi[2] - 0.05 * self.size:
                return "tail"
        return "other"

    def _leg(self, l):
        ends = self.cloud(l.bones[-1])
        hip = self.at[l.name]
        low = ends[:, 1].min()
        if len(l.bones) >= 3 and self.at[l.bones[-1]][1] - low < 0.4 * (hip[1] - low):
            l.foot = l.bones[-1]
        sole = ends[ends[:, 1] < low + 0.03 * max(hip[1] - low, 1e-6) + 1e-6]
        l.tip = np.array([sole[:, 0].mean(), low, (sole[:, 2].min() + sole[:, 2].max()) / 2])
        joints = [self.at[b] for b in l.bones]
        end = joints[-1] if l.foot else l.tip
        chain = joints if l.foot else [*joints, l.tip]
        l.length = float(sum(np.linalg.norm(b - a) for a, b in zip(chain, chain[1:])))
        l.pole = self._pole(chain, np.array([0, 0, -1.0]))
        l.end = end

    def _arm(self, l):
        chain = [*[self.at[b] for b in l.bones], l.tip]
        l.pole = self._pole(chain, np.array([0, 0, 1.0]))
        l.end = l.tip

    def _pole(self, chain, default):
        """Where the middle joint points: as at rest when it is clearly bent there."""
        if len(chain) < 3:
            return default
        a, b, c = chain[0], chain[1], chain[-1]
        line = unit(c - a)
        off = (b - a) - line * ((b - a) @ line)
        if np.linalg.norm(off) > 0.12 * np.linalg.norm(c - a):
            return unit(off)
        return default

    def _trunk(self):
        legs = self.of("leg")
        hold = [self.parent[l.name] for l in legs] or [self.trunk[0]]

        def up(b):
            out = [b]
            while self.parent[out[-1]] is not None:
                out.append(self.parent[out[-1]])
            return out
        # the bone that moves everything: the highest one that carries something, and all legs
        common = [b for b in reversed(up(hold[0])) if all(b in up(h) for h in hold)]
        solid = [b for b in common if len(self.points[b])]
        self.main = solid[0] if solid else common[-1]
        self.spine = [b for b in self.trunk if b != self.main and self.main in up(b) and len(self.points[b])]
        if self.rows > 1:                   # four legs: the hind end leads, or the front; take the one further back first
            self.spine.sort(key=lambda b: len(up(b)))
        self.leg = float(np.mean([self.at[l.name][1] - self.lo[1] for l in legs])) if legs else self.height * 0.4
        self.long = self.hi[2] - self.lo[2] > 1.2 * (self.hi[1] - self.lo[1])
        head = self.of("head")
        self.head = head[0] if head else None

    def of(self, *kinds):
        return [l for l in self.limbs if l.kind in kinds]

    # ---------------------------------------------------------------- solving a pose

    def solve(self, turns, moves=None, reach=None, flat=None):
        """Local transforms {bone: (translation, quaternion, scale)}.

        turns: {bone: 3x3, relative to its parent}; moves: {bone: offset}; reach: {limb name: (place of its end, pole or
        None)}; flat: {leg name: 3x3 of the foot in model space}."""
        moves, reach, flat = moves or {}, reach or {}, flat or {}
        spin, place, hold = {}, {}, {}
        by = {l.name: l for l in self.limbs}
        for b in self.order:
            p = self.parent[b]
            base = spin[p] if p else np.eye(3)
            spin[b] = hold[b] if b in hold else base @ turns.get(b, np.eye(3))
            at = place[p] + base @ (self.at[b] - self.at[p]) if p else self.at[b].copy()
            place[b] = at + moves.get(b, 0)
            if b in reach and b in by:
                hold.update(self._reach(by[b], base @ turns.get(b, np.eye(3)), place[b], *reach[b], flat.get(b)))
                spin[b] = hold.get(b, spin[b])
        out = {}
        for b in self.order:
            p = self.parent[b]
            m = spin[b] @ self.turned[b]
            if p:
                back = (spin[p] @ self.turned[p]).T
                out[b] = back @ (place[b] - place[p]), mat_to_quat(back @ m), np.ones(3)
            else:
                out[b] = place[b], mat_to_quat(m), np.ones(3)
        self.spin, self.place = spin, place
        return out

    def _reach(self, l, base, hip, end, pole, foot):
        """Turns of a limb in model space so that its end lands on a place."""
        out = {}
        bones = l.bones[:-1] if l.foot else l.bones
        chain = [self.at[b] for b in bones] + [l.end if l.kind in ("leg", "arm") else l.tip]
        if len(bones) == 1:
            to, far = end - hip, float(np.linalg.norm(chain[1] - chain[0]))
            wide = float(np.hypot(to[0], to[2]))
            if l.kind == "leg" and wide < far:      # a stiff leg cannot be right in height and place: the place counts
                to = np.array([to[0], -np.sqrt(far * far - wide * wide), to[2]])
            out[bones[0]] = swing(base @ unit(chain[1] - chain[0]), unit(to)) @ base
        elif len(bones) == 2:
            a, b = (float(np.linalg.norm(y - x)) for x, y in zip(chain, chain[1:]))
            to = end - hip
            far = float(np.clip(np.linalg.norm(to), abs(a - b) * 1.001 + 1e-6, (a + b) * 0.9995))
            to = unit(to)
            pole0 = l.pole if l.pole is not None else np.array([0, 0, -1.0])
            p1 = base @ pole0 if pole is None else np.asarray(pole, float)
            p1 = unit(p1 - to * (p1 @ to))
            c = np.clip((a * a + far * far - b * b) / (2 * a * far), -1, 1)
            knee = hip + to * (a * c) + p1 * (a * np.sqrt(1 - c * c))
            rest = unit(chain[2] - chain[0])
            n0, n1 = unit(np.cross(rest, pole0 - rest * (pole0 @ rest))), unit(np.cross(to, p1))
            goal = hip + to * far
            for bone, x, y, x1, y1 in ((bones[0], chain[0], chain[1], hip, knee), (bones[1], chain[1], chain[2], knee, goal)):
                out[bone] = frame(unit(y1 - x1), n1) @ frame(unit(y - x), n0).T
        else:                               # many joints: turn one after the other towards the place, from the end inwards
            spin = {b: base for b in bones}
            for _ in range(24):
                for k in range(len(bones) - 1, -1, -1):
                    pts = [hip]
                    for i, b in enumerate(bones):
                        pts.append(pts[-1] + spin[b] @ (chain[i + 1] - chain[i]))
                    q = vec(unvec(swing(unit(pts[-1] - pts[k]), unit(end - pts[k]))) * 0.6)
                    for b in bones[k:]:
                        spin[b] = q @ spin[b]
            out.update(spin)
        if l.foot:
            out[l.foot] = np.eye(3) if foot is None else foot
        return out


def frame(u, n):
    n = unit(n - u * (n @ u))
    return np.stack([u, n, np.cross(u, n)], 1)


def swing(a, b):
    """The shortest turn from one direction to another."""
    c, x = float(a @ b), np.cross(a, b)
    s = float(np.linalg.norm(x))
    if s < 1e-9:
        return np.eye(3) if c > 0 else vec(unit(np.cross(a, [1, 0, 0] if abs(a[0]) < 0.9 else [0, 1, 0])) * np.pi)
    return vec(x / s * np.arctan2(s, c))
