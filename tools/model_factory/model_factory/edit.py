"""Corrections by hand: taking over a .bbmodel edited in Blockbench, and keeping such corrections in later conversions."""
from __future__ import annotations

import copy
import json
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

from . import animation, asset, bbmodel
from . import config as conf
from .errors import ConfigError, InputError

NEAR = 2e-4             # blocks; Blockbench rounds when it saves
TURN = 0.02             # degrees


def _same_place(a, b, keys):
    return all(animation.differ(np.array(a[k], float), np.array(b[k], float)) < (TURN if k == "rotation" else NEAR)
               for k in keys)


def _same_clip(a, b):
    if a["loop"] != b["loop"] or abs(a["duration"] - b["duration"]) > 1e-4 or a["events"] != b["events"]:
        return False
    x, y = ({(t["bone"], t["channel"]): t for t in c["tracks"]} for c in (a, b))
    return x.keys() == y.keys() and all(
        x[k]["interpolation"] == y[k]["interpolation"] and len(x[k]["times"]) == len(y[k]["times"])
        and np.allclose(x[k]["times"], y[k]["times"], atol=1e-4)
        and all(animation.differ(np.array(p), np.array(q)) < (TURN if k[1] == "rotation" else NEAR)
                for p, q in zip(x[k]["values"], y[k]["values"])) for k in x)


def _cut(img, r):
    """Texels of a face and its rectangle inside that cutting."""
    x0, x1, y0, y1 = min(r[0], r[2]), max(r[0], r[2]), min(r[1], r[3]), max(r[1], r[3])
    a, b = int(np.floor(x0 + 1e-6)), int(np.floor(y0 + 1e-6))
    c, e = max(a + 1, int(np.ceil(x1 - 1e-6))), max(b + 1, int(np.ceil(y1 - 1e-6)))
    return img[b:e, a:c], [r[0] - a, r[1] - b, r[2] - a, r[3] - b]


def _pictures(files):
    base = np.round(files["textures/base.png"] * 255).astype(int)
    glow = files.get("textures/emissive.png")
    return base, np.zeros((*base.shape[:2], 3), int) if glow is None else np.round(glow[..., :3] * 255).astype(int)


def _same_look(pa, ra, pb, rb):
    for f in bbmodel.SIDES:
        a, b = ra.get(f), rb.get(f)
        if (a is None) != (b is None):
            return False
        if a is None:
            continue
        for x, y in zip(pa, pb):
            (p, u), (q, v) = _cut(x, a), _cut(y, b)
            if p.shape != q.shape or not np.allclose(u, v, atol=2e-3) or np.abs(p - q).max(initial=0) > 1:
                return False
    return True


def apply(root, edited, out, force=False):
    """The asset `root` with the changes of a .bbmodel that was exported from it and saved by Blockbench.

    What was not touched keeps its exact values, including everything Blockbench cannot hold: parts, materials,
    bone scales and bending weights."""
    from . import convert
    root, out, edited = Path(root), Path(out), Path(edited)
    d = asset.read(root)
    asset.validate(d, root)
    if out.resolve() == root.resolve():
        raise asset.OutputError("choose a new folder; the exported asset is needed to tell what was changed")
    if not edited.is_file():
        raise InputError(f"no such file: {edited}")
    asset.prepare_output(out, force)
    clips = {n: asset.read_clip(d, root, n) for n in d["animations"]}
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "a.bbmodel"
        p.write_text(json.dumps(bbmodel.export(d, root, clips)), "utf-8")
        ref, ref_files, _, ref_clips, _, ref_ids = bbmodel.load(p, d["id"])
    new, files, warn, new_clips, _, new_ids = bbmodel.load(edited, d["id"])
    if not set(ref_ids) & set(new_ids):
        raise InputError("nothing in this file comes from the asset; convert it with mode: manual instead")

    was = {}                                # uuid -> (kind, entry of the asset, the same after a plain round trip)
    for kind, word in (("bones", "bone"), ("cuboids", "cube"), ("sockets", "socket"), ("meshes", "mesh")):
        there = {x["id"]: x for x in ref[kind]}
        for x in d[kind]:
            u = bbmodel._id(d["id"], word, x["id"])
            if u in ref_ids and ref_ids[u] in there:
                was[u] = kind, x, there[ref_ids[u]]
    uuid = {i: u for u, i in new_ids.items()}

    def origin(kind, x):
        k = was.get(uuid.get(x["id"]))
        return (k[1], k[2]) if k and k[0] == kind else (None, None)

    name = {}                               # ids as read -> final ids
    for kind in ("bones", "cuboids", "sockets", "meshes"):
        taken = set()
        for x in new[kind]:
            old, plain = origin(kind, x)
            n = old["id"] if old and plain["id"] == x["id"] else x["id"]
            while n in taken:
                n += "_"
            taken.add(n)
            name[kind, x["id"]] = n
    bone = {b["id"]: name["bones", b["id"]] for b in new["bones"]}
    ref_bone = {ref_ids[u]: k[1]["id"] for u, k in was.items() if k[0] == "bones"}
    log = {k: {"added": [], "removed": [], "changed": []} for k in ("bones", "cuboids", "sockets", "meshes", "clips")}
    parts = set()

    def note(kind, what, n, part=None):
        log[kind][what].append(n)
        if part:
            parts.add(part)

    for u, (kind, x, _) in was.items():
        if u not in new_ids:
            note(kind, "removed", x["id"], x.get("part"))
    bones = []
    for b in new["bones"]:
        old, plain = origin("bones", b)
        b = {**b, "id": bone[b["id"]], "parent": bone.get(b["parent"])}
        if old is None:
            note("bones", "added", b["id"])
        else:
            if b["id"] != old["id"] or b["parent"] != old["parent"] or not _same_place(b, plain, ("translation", "rotation")):
                note("bones", "changed", b["id"])
            else:
                b = dict(old)
            b["scale"] = old["scale"]
        bones.append(b)

    look, plain_look = _pictures(files), _pictures(ref_files)
    mats = {}
    old_mats, new_mats = ({m["id"]: m for m in x["materials"]} for x in (d, new))

    def material(m):
        n = m["id"]
        while n in mats and mats[n] != {**m, "id": n}:
            n += "_"
        mats[n] = {**m, "id": n}
        return n

    cubs, uvs, fresh = [], {}, []
    for c in new["cuboids"]:
        old, plain = origin("cuboids", c)
        rec = new["uvs"][c["uvRef"]]
        n = name["cuboids", c["id"]]
        c = {**c, "id": n, "bone": bone[c["bone"]], "uvRef": n}
        uvs[n] = rec
        if old is None:
            c["material"] = material(new_mats[c["material"]])
            fresh.append(c)
        else:
            c["part"] = old["part"]
            place = c["bone"] == ref_bone.get(plain["bone"]) and _same_place(c, plain, ("center", "size", "rotation"))
            paint = _same_look(look, rec, plain_look, ref["uvs"][plain["uvRef"]])
            if place:
                c.update({k: old[k] for k in ("center", "size", "rotation")})
            c["material"] = material(old_mats[old["material"]] if paint else new_mats[c["material"]])
            if n != old["id"] or not place or not paint:
                note("cuboids", "changed", n, c["part"])
        cubs.append(c)
    for c in fresh:                         # a new cuboid belongs to the part of its nearest neighbour on the bone
        near = [o for o in cubs if o["bone"] == c["bone"] and o not in fresh]
        c["part"] = (min(near, key=lambda o: float(np.linalg.norm(np.subtract(o["center"], c["center"]))))["part"]
                     if near else conf.slug(c["bone"]))
        note("cuboids", "added", c["id"], c["part"])
    socks = []
    for s in new["sockets"]:
        old, plain = origin("sockets", s)
        n = name["sockets", s["id"]]
        s = {**s, "id": n, "bone": bone[s["bone"]]}
        if old is None:
            note("sockets", "added", n)
        elif n != old["id"] or s["bone"] != ref_bone.get(plain["bone"]) or not _same_place(s, plain, ("translation", "rotation")):
            note("sockets", "changed", n)
        else:
            s = old
        socks.append(s)
    meshes = []
    for m in new["meshes"]:
        old, plain = origin("meshes", m)
        n = name["meshes", m["id"]]

        def corners(x):
            a = np.round(np.c_[np.array(x["positions"], float), np.array(x["uvs"], float)][np.array(x["indices"], int)], 3)
            return a[np.lexsort(a.T)]

        a = corners(m)
        if old is not None and n == old["id"] and a.shape == corners(plain).shape and np.allclose(a, corners(plain), atol=2e-3):
            m = {**old, "material": material(old_mats[old["material"]])}
        else:
            m = {**m, "id": n, "bones": [bone[b] for b in m["bones"]], "material": material(new_mats[m["material"]]),
                 "part": old["part"] if old else m["part"]}
            note("meshes", "changed" if old else "added", n, m["part"])
            if old and len(old["bones"]) > 1:
                warn.append(f"mesh '{n}' was changed, so it no longer bends and follows bone '{m['bones'][0]}' only")
        meshes.append(m)
    final = {}
    for k, c in new_clips.items():
        c = {**c, "tracks": [{**t, "bone": bone[t["bone"]]} for t in c["tracks"]]}
        plain = ref_clips.get(k)
        plain = plain and {**plain, "tracks": [{**t, "bone": ref_bone[t["bone"]]} for t in plain["tracks"]]}
        same = k in clips and plain is not None and _same_clip(c, plain)
        final[k] = clips[k] if same else c
        if not same:
            note("clips", "changed" if k in clips else "added", k)
    log["clips"]["removed"] = [k for k in clips if k not in final]
    for kind in log.values():
        for v in kind.values():
            v.sort()
    if d.get("lods"):
        warn.append("the levels of detail show the old shape and were left out; convert again with 'manual' to get new ones")
    if any(m.get("emissive") for m in mats.values()) and "textures/emissive.png" not in files:
        files["textures/emissive.png"] = np.zeros_like(files["textures/base.png"])
    e = {**d, "textureSize": new["textureSize"], "bones": bones, "cuboids": cubs, "meshes": meshes, "uvs": uvs,
         "materials": [mats[k] for k in sorted(mats)], "sockets": socks, "animations": {k: f"animations/{k}.json" for k in final}}
    e.pop("lods", None)
    try:
        man = json.loads((root / "manifest.json").read_text("utf-8"))
    except (OSError, ValueError):
        man = {}
    before = man.get("edits") or {}
    edits = {**log, "parts": sorted(parts | set(before.get("parts", []))),
             "changed_clips": sorted(({*log["clips"]["changed"], *log["clips"]["added"], *before.get("changed_clips", [])}) & set(final))}
    moved = {k: {**man.get("animations", {}).get(k, {}), "duration": round(c["duration"], 4), "loop": c["loop"],
                 "tracks": len(c["tracks"]), "keys": sum(len(t["times"]) for t in c["tracks"]),
                 "issues": animation.check_motion(e, c)} for k, c in final.items()}
    cfg = {"mode": "manual", "seed": man.get("seed", 0)}
    return convert._write(out, e, files, edited, cfg, None, None, [], warn, [], final, moved,
                          extra={"edits": edits, "editedFrom": {"id": d["id"], "source": man.get("source"),
                                                                "model": convert.sha256(root / "model.json")}})


def evaluate(root, prototype, cfg, out=None):
    """Compares an asset with the prototype it was made from; writes quality.png and quality.json."""
    from . import convert
    from . import evaluate as ev
    root = Path(root)
    d = asset.read(root)
    asset.validate(d, root)
    if not Path(prototype).is_file():
        raise InputError(f"no such file: {prototype}")
    proto = convert.Prototype(Path(prototype), cfg)
    names = {b["id"] for b in d["bones"]}
    where = {i: n for i, n in enumerate(convert.bone_names(proto.mesh)) if n in names}
    try:
        man = json.loads((root / "manifest.json").read_text("utf-8"))
    except (OSError, ValueError):
        man = {}
    moved = {k: v for k, v in (man.get("animations") or {}).items() if v.get("source")}
    clips = {k: asset.read_clip(d, root, k) for k in moved if k in d["animations"]}
    quality, picture, why = ev.evaluate(proto, d, root, clips, moved, where)
    out = Path(out) if out else root / "preview"
    out.mkdir(parents=True, exist_ok=True)
    picture.save(out / "quality.png")
    asset.dump(out / "quality.json", quality)
    return quality, why


class Kept:
    """Parts and clips of a corrected asset that a conversion takes over instead of making them."""

    def __init__(self, root=None, parts=(), clips=()):
        self.parts, self.clips, self.notes, self.cuboids, self.images, self.slots = set(parts), {}, [], [], [], []
        if root is None:
            return
        d = self.d = asset.read(root)
        asset.validate(d, root)
        there = {c["part"] for c in d["cuboids"]}
        gone = {p for p in self.parts if p not in there}
        soft = {m["part"] for m in d["meshes"]} & self.parts
        if soft:
            raise ConfigError(f"manual.parts: {', '.join(sorted(soft))} hold a mesh; only cuboid parts can be taken over")
        if gone:
            self.notes.append(f"taken over by hand without any cuboid left: {', '.join(sorted(gone))}")
        self.cuboids = [c for c in d["cuboids"] if c["part"] in self.parts]
        self.clips = {k: asset.read_clip(d, root, k) for k in clips}

        def picture(rel):
            with Image.open(asset.safe_path(root, rel)) as im:
                return np.asarray(im.convert("RGBA")) / 255.0

        self.mats = {m["id"]: m for m in d["materials"]}
        loaded = {}
        for c in self.cuboids:
            m, rec = self.mats[c["material"]], {}
            for f, r in d["uvs"][c["uvRef"]].items():
                if r is None:
                    rec[f] = None
                    continue
                base, glow = (loaded.setdefault(m[k], picture(m[k])) if m.get(k) else None for k in ("baseColor", "emissive"))
                img, inner = _cut(base, r)
                g = _cut(glow, r)[0][..., :3] if glow is not None else np.zeros((*img.shape[:2], 3))
                rec[f] = len(self.images), inner
                self.images.append((img.copy(), g.copy()))
            self.slots.append(rec)

    @property
    def bones(self):
        return {c["bone"] for c in self.cuboids} | {t["bone"] for c in self.clips.values() for t in c["tracks"]}

    def add_bones(self, bones):
        """Bones that exist only in the corrected asset."""
        have = {b["id"] for b in bones}
        mine = {b["id"]: b for b in self.d["bones"]} if self.bones else {}

        def add(n):
            if n is not None and n not in have:
                add(mine[n]["parent"])
                have.add(n)
                bones.append(copy.deepcopy(mine[n]) if mine[n]["parent"] else {**mine[n], "parent": bones[0]["id"]})
                self.notes.append(f"bone '{n}' comes from the corrected asset")

        for n in sorted(self.bones):
            add(n)

    def add_clips(self, clips, moved, cfg):
        for k, c in self.clips.items():
            clips[k] = c
            moved[k] = {**moved.get(k, {"source": k}), "manual": True, "duration": round(c["duration"], 4), "loop": c["loop"],
                        "tracks": len(c["tracks"]), "keys": sum(len(t["times"]) for t in c["tracks"])}

    def add_cuboids(self, cubs, uvs, rects, material):
        rects = rects[len(rects) - len(self.images):]
        used = {c["id"] for c in cubs}
        for c, rec in zip(self.cuboids, self.slots):
            n = c["id"]
            while n in used:
                n += "_"
            used.add(n)
            m = self.mats[c["material"]]
            cubs.append({**c, "id": n, "uvRef": n, "material": material(m["alphaMode"], bool(m.get("emissive")))})
            uvs[n] = {f: None if s is None else asset.num([x + rects[s[0]][i % 2] for i, x in enumerate(s[1])]) for f, s in rec.items()}


def kept(cfg):
    m = cfg["manual"]
    if m["asset"] is None:
        return Kept()
    root = Path(m["asset"])
    try:
        edits = json.loads((root / "manifest.json").read_text("utf-8")).get("edits") or {}
    except (OSError, ValueError) as e:
        raise ConfigError(f"manual.asset: {root} is not an asset of this tool") from e
    d = asset.read(root)
    clips = edits.get("changed_clips", []) if m["clips"] == "changed" else m["clips"]
    parts = edits.get("parts", []) if m["parts"] == "changed" else m["parts"]
    unknown = [c for c in clips if c not in d["animations"]] + [
        p for p in parts if m["parts"] != "changed" and p not in {c["part"] for c in d["cuboids"]}]
    if unknown:
        raise ConfigError(f"manual.asset has no {', '.join(unknown)}")
    return Kept(root, parts, clips)
