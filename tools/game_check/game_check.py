"""Checks the picture Minecraft draws against one worked out independently from the asset files.

    python game_check.py plan run/check            writes run/check/steps.txt and scenes.json
    ./gradlew runClient -Pworld=flat -PgameCheck=run/check/steps.txt
    python game_check.py compare run/check run/screenshots
    python game_check.py gpu                       writes scripts/gpu.txt and gpu.json for `gradlew gpuCheck`

    python game_check.py models run/check knight=build/knight ...   the same check for converted assets of your own,
                                                   at rest and at four moments of every clip

compare also takes an unpacked build/gpu-check.zip: compare <folder> <folder>/screenshots

For every camera the game takes a picture with and without the objects; the difference is where the model is.
The expected picture uses the camera matrices reported by the game and nothing else from the engine.
"""
from __future__ import annotations

import json
import math
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/model_factory"))
from model_factory import animation, asset  # noqa: E402
from model_factory.render import raster_screen  # noqa: E402

ASSETS = ROOT / "src/testmod/resources/assets/example/model_engine"
CENTER = np.array([0.5, 100.0, 0.5])
ENTITY = "model_engine_test:display"
META = {"pack": {"description": "model engine check", "min_format": 1, "max_format": 9999, "pack_format": 100,
                 "supported_formats": [1, 9999]}}


def orbit(target, direction, distance):
    """Camera x y z yaw pitch that looks along `direction` at `target`."""
    d = np.array(direction, float)
    d /= np.linalg.norm(d)
    p = np.array(target, float) - d * distance
    return [*p, math.degrees(math.atan2(-d[0], d[2])), math.degrees(-math.asin(d[1]))]


ALL = {"front": (0, 0, 1), "back": (0, 0, -1), "left": (1, 0, 0), "right": (-1, 0, 0), "top": (0, -1, 0.001),
       "bottom": (0, 1, 0.001), "above": (0.62, -0.42, 0.78), "below": (-0.7, 0.5, -0.6)}


def scenes():
    def obj(model, at=(0, 0, 0), size=1.0, yaw=180.0, **kw):
        return {"model": model, "at": [float(v) for v in CENTER + at], "size": size, "yaw": yaw, **kw}

    c = CENTER
    out = [
        {"name": "gallery", "objects": [obj("gallery")], "check": "texture",
         "cameras": {k: orbit(c + (0, 1.2, 0), v, 9) for k, v in ALL.items()}},
        {"name": "materials", "objects": [obj("materials")], "check": "texture",
         "cameras": {k: orbit(c + (-0.5, 0.6, 0), v, 9) for k, v in ALL.items()}},
        {"name": "joint", "objects": [obj("joint")], "check": "texture",
         "cameras": {k: orbit(c + (0, 1, 0), ALL[k], 6) for k in ("front", "above")}},
        {"name": "turned", "objects": [obj("materials", yaw=60.0, size=0.5), obj("joint", (3, 0, 1), 3.0, -45.0)],
         "check": "texture", "cameras": {"above": orbit(c + (1, 1, 0), ALL["above"], 14)}},
        {"name": "mirrored", "objects": [obj("materials", size=-1.0)], "check": "texture",
         "cameras": {"above": orbit(c + (0.5, -0.6, 0), ALL["above"], 9), "below": orbit(c + (0.5, -0.6, 0), ALL["below"], 9)}},
        {"name": "hurt", "objects": [obj("materials", hurt=True)], "check": "shape",
         "cameras": {"above": orbit(c + (-0.5, 0.6, 0), ALL["above"], 9)}},
        # the middle of the model, and with it the hitbox, is far outside the picture
        {"name": "offscreen", "objects": [obj("gallery", size=8.0)], "check": "shape", "partial": True,
         "cameras": {"side": orbit(c + (25, 10, 0), (0, 0, 1), 26)}},
        {"name": "night", "objects": [obj("materials")], "check": "glow", "before": ["/time set midnight"],
         "after": ["/time set noon"], "cameras": {"back": orbit(c + (-0.5, 0.6, 0), ALL["back"], 9),
                                                  "below": orbit(c + (-0.5, 0.6, 0), ALL["below"], 9)}},
        {"name": "broken", "objects": [obj("nothing_here"), obj("damaged", (2, 0, 0))], "check": "visual",
         "before": ["packs damaged"], "after": ["packs"], "cameras": {"above": orbit(c + (1, 0.5, 0), ALL["above"], 6)}},
        {"name": "swapped", "objects": [obj("gallery")], "asset": {"gallery": "joint"}, "check": "texture",
         "before": ["packs swapped"], "after": ["packs"], "cameras": {"above": orbit(c + (0, 1, 0), ALL["above"], 6)}},
        {"name": "restored", "objects": [obj("gallery")], "check": "texture",
         "cameras": {"above": orbit(c + (0, 1.2, 0), ALL["above"], 9)}},
    ]
    for clip, times in (("move", (0.1, 0.35, 0.6, 0.85)), ("turn", (0.3, 0.8)), ("idle", (0.9,))):
        for t in times:
            out.append({"name": f"walker_{clip}_{int(t * 100):03d}", "check": "texture",
                        "objects": [obj("walker", clip=clip, time=t, attach="joint" if clip == "turn" else "")],
                        "cameras": {k: orbit(c + (0, 1.4, 0.4), ALL[k], 9) for k in ("above", "left")}})
    out.append({"name": "walker", "objects": [obj("walker", clip="move", time=0.35, attach="joint")], "check": "texture",
                "cameras": {k: orbit(c + (0, 2, 0.4), v, 11) for k, v in ALL.items()}})
    for size, d in ((0.25, 4), (6.0, 60)):
        out.append({"name": f"walker_size_{size}", "objects": [obj("walker", size=size, clip="move", time=0.6)],
                    "check": "texture", "fog": d > 40, "cameras": {"above": orbit(c + (0, size, 0), ALL["above"], d)}})
    out.append({"name": "pennant", "objects": [obj("pennant", clip="sway", time=0.45)], "check": "texture",
                "cameras": {k: orbit(c + (0.3, 1.6, 0), v, 8) for k, v in ALL.items()}})
    out.append({"name": "pennant_bent", "objects": [obj("pennant", clip="sway", time=1.4)], "check": "texture",
                "cameras": {k: orbit(c + (0.3, 1.6, 0), ALL[k], 8) for k in ("above", "below", "left")}})
    out.append({"name": "pennant_mirrored", "objects": [obj("pennant", clip="sway", time=0.45, size=-1.0)], "check": "texture",
                "cameras": {k: orbit(c - (0.3, 1.6, 0), ALL[k], 8) for k in ("above", "below")}})
    # only the model on the socket is in the picture; the walker and its hitbox are below it
    out.append({"name": "socket_only", "objects": [obj("walker", size=4.0, clip="turn", time=0.3, attach="joint")],
                "check": "shape", "cameras": {"front": orbit(c + (0, 20.5, 0), (0, 0, 1), 14)}})
    return out


def packs(run: Path):
    """Resource packs that break one model and replace another."""
    import shutil
    for name in ("damaged", "swapped"):
        root = run / "resourcepacks" / name
        shutil.rmtree(root, ignore_errors=True)
        root.mkdir(parents=True)
        (root / "pack.mcmeta").write_text(json.dumps(META))
        base = root / "assets/example/model_engine"
        if name == "damaged":
            (base / "damaged").mkdir(parents=True)
            (base / "damaged/model.json").write_text('{"schemaVersion": 1, "id": ')
        else:
            shutil.copytree(ASSETS / "joint", base / "gallery")


def shots(data, kill):
    """Steps that photograph every scene with and without its objects."""
    s = []
    for sc in data:
        cams = [(f"{sc['name']}-{k}", " ".join(f"{v:.6f}" for v in cam)) for k, cam in sc["cameras"].items()]
        s += [*sc.get("before", []), "frames 10"]
        for n, cam in cams:
            s += [f"camera {cam}", f"shot {n}-empty"]
        for o in sc["objects"]:
            x, y, z = o["at"]
            s.append(f"/summon {ENTITY} {x} {y} {z} {{model:\"{o.get('space', 'example')}:{o['model']}\",size:{o['size']}f,"
                     f"hurt:{int(o.get('hurt', False))}b,clip:\"{o.get('clip', '')}\",time:{o.get('time', 0)}f,"
                     f"attach:\"{'example:' + o['attach'] if o.get('attach') else ''}\",Rotation:[{o['yaw']}f,0f]}}")
        s += ["frames 10", f"expect entities {len(sc['objects'])}"]
        for n, cam in cams:
            s += [f"camera {cam}", f"shot {n}"]
        s += [kill, *sc.get("after", []), "frames 5", "expect entities 0"]
    return s


def plan(out: Path):
    out.mkdir(parents=True, exist_ok=True)
    packs(ROOT / "run")
    kill = f"/kill @e[type={ENTITY}]"
    s = [kill, "/gamemode spectator @a", "/time set noon", "/weather clear", "/tick freeze",
         "/forceload add -32 -32 32 32", "distance 5", "seconds 12", "expect models 8"]
    data = scenes()
    s += shots(data, kill)
    s += ["bench none 60"]
    for i in range(64):
        s.append(f"/summon {ENTITY} {i % 8 * 4 - 14} 100 {i // 8 * 4} {{model:\"example:gallery\",size:1f}}")
    s += ["camera 0 108 -14 0 25", "frames 20", "expect entities 64", "shot many", "bench gallery64 60", kill, "frames 5"]
    # a reload while everything moves, then many moving objects
    s += ["/tick unfreeze"]
    for i in range(64):
        s.append(f"/summon {ENTITY} {i % 8 * 4 - 14} 100 {i // 8 * 4} "
                 '{model:"example:walker",size:1f,clip:"live",patrol:1b}')
    s += ["frames 20", "packs swapped", "frames 20", "packs", "frames 20", "expect models 8", "expect entities 64",
          "shot crowd", "bench walker64 60", kill, "frames 5", "expect entities 0"]
    (out / "steps.txt").write_text("\n".join(s) + "\n")
    (out / "scenes.json").write_text(json.dumps(data, indent=1))


def models(out: Path, given):
    """Converted assets: put into a resource pack, photographed at rest and in motion, and timed as a crowd."""
    import shutil
    out.mkdir(parents=True, exist_ok=True)
    pack = ROOT / "run/resourcepacks/practical"
    shutil.rmtree(pack, ignore_errors=True)
    data = []
    for name, folder in given.items():
        folder = folder.resolve()
        d = asset.read(folder)
        to = pack / "assets/practical/model_engine" / name
        shutil.copytree(folder, to, ignore=shutil.ignore_patterns("preview", "editable", "manifest.json"))
        tri = asset.soup(d, folder).tri.reshape(-1, 3)
        middle, reach = (tri.min(0) + tri.max(0)) / 2, float(np.linalg.norm(np.ptp(tri, 0)))
        poses = [("rest", "", 0.0)]
        for clip in d["animations"]:
            length = asset.read_clip(d, folder, clip)["duration"]
            poses += [(f"{clip}_{i}", clip, round(length * (i + 0.5) / 4, 3)) for i in range(4)]
        for label, clip, t in poses:
            views = ALL if label == "rest" else {k: ALL[k] for k in ("above", "left")}
            data.append({"name": f"{name}_{label}", "check": "texture", "folders": {name: str(folder)},
                         "objects": [{"model": name, "space": "practical", "at": CENTER.tolist(), "size": 1.0, "yaw": 180.0, "clip": clip, "time": t}],
                         "cameras": {k: orbit(CENTER + middle, v, 1.25 * reach) for k, v in views.items()}})
    (pack / "pack.mcmeta").write_text(json.dumps(META))
    kill = f"/kill @e[type={ENTITY}]"
    s = ["limit 0", "distance 5", kill, "/gamemode spectator @a", "/time set noon", "/weather clear", "/tick freeze", "/forceload add -32 -32 32 32",
         "seconds 8", "packs practical", "frames 20", *shots(data, kill), "/tick unfreeze"]
    for name in given:
        clip = next(iter(asset.read(given[name])["animations"]), "")
        for i in range(16):
            s.append(f'/summon {ENTITY} {i % 4 * 5 - 7} 100 {i // 4 * 5} {{model:"practical:{name}",size:1f,clip:"{clip and "loop:" + clip}"}}')
        s += ["camera 0 107 -10 0 25", "seconds 1", "expect entities 16", f"shot {name}_crowd", f"bench {name}_16 120", kill, "frames 5"]
    (out / "steps.txt").write_text("\n".join(s) + "\n")
    (out / "scenes.json").write_text(json.dumps(data, indent=1))


def gpu(folder: Path):
    """A shorter check without resource packs, then frame times: `gradlew gpuCheck` needs no Python."""
    kill = f"/kill @e[type={ENTITY}]"
    names = {"gallery", "materials", "mirrored", "hurt", "night", "walker", "walker_move_035", "walker_size_6.0", "pennant",
             "pennant_bent", "socket_only"}
    data = [x for x in scenes() if x["name"] in names]
    s = ["limit 0", "distance 5", kill, "/gamemode spectator @a", "/time set noon", "/weather clear", "/tick freeze",
         "/forceload add -32 -32 32 32", "seconds 12", "expect models 8", *shots(data, kill)]
    s += ["distance 12", "camera 0 108 -14 0 25", "seconds 10", "bench empty 600"]
    done = 0
    for n in (1, 16, 64):
        for i in range(done, n):
            s.append(f"/summon {ENTITY} {i % 8 * 4 - 14} 100 {i // 8 * 4} "
                     '{model:"example:walker",size:1f,clip:"live",patrol:1b}')
        done = n
        s += ["/tick unfreeze", "seconds 2", f"expect entities {n}", f"bench walkers_{n} 600"]
    s += ["shot crowd", "limit 120", "seconds 1", "bench walkers_64_limit_120 600", "limit 0", kill, "seconds 1"]
    for i in range(64):
        s.append(f"/summon {ENTITY} {i % 8 * 4 - 14} 100 {i // 8 * 4} {{model:\"example:fine\",size:1f}}")
    s += ["seconds 2", "expect entities 64", "option lod 0", "bench fine_64_full 600", "option lod 1", "bench fine_64_lod 600",
          "shot many", kill, "seconds 1", "expect entities 0"]
    (folder / "gpu.txt").write_text("\n".join(s) + "\n", newline="\n")
    (folder / "gpu.json").write_text(json.dumps(data, indent=1) + "\n", newline="\n")


def expected(scene, camera, width, height):
    """(object face id or -1, unlit colour, glow, group) per pixel, from the asset files."""
    proj = np.array(camera["projection"]).reshape(4, 4).T
    view = np.array(camera["view"]).reshape(4, 4).T
    tris, shades, start = [], [], [0]
    for o in scene["objects"]:
        root = Path(scene["folders"][o["model"]]) if "folders" in scene else ASSETS / scene.get("asset", {}).get(o["model"], o["model"])
        d = asset.read(root)
        pose = animation.sample(d, asset.read_clip(d, root, o["clip"]), o["time"]) if o.get("clip") else None
        soups = [asset.soup(d, root, pose)]
        if o.get("attach"):
            socket = next(x for x in d["sockets"] if x["id"] == "lamp")
            m = asset.bone_matrices(d, pose)[socket["bone"]] @ asset.bone_matrices(
                {"bones": [{**socket, "id": "s", "parent": None, "scale": [1, 1, 1]}]})["s"]
            other = asset.soup(asset.read(ASSETS / o["attach"]), ASSETS / o["attach"])
            other.tri = other.tri @ m[:3, :3].T + m[:3, 3]
            soups.append(other)
        a = math.radians(180 - o["yaw"])
        r = np.array([[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]])
        for soup in soups:
            tris.append(soup.tri * o["size"] @ r.T + o["at"])
            shades.append(soup.shade)
            start.append(start[-1] + len(soup.tri))
    tri = np.concatenate(tris)
    p = np.concatenate([tri - camera["position"], np.ones((*tri.shape[:2], 1))], -1) @ (proj @ view).T
    w = p[..., 3]
    ok = (w > 0.05).all(1)
    inv = 1 / np.where(w > 0.05, w, 1)
    x, y = (p[..., 0] * inv + 1) * width / 2 - 0.5, (1 - p[..., 1] * inv) * height / 2 - 0.5
    alive = np.flatnonzero(ok)
    face = np.full((height, width), -1)
    rgb, glow, clear = np.zeros((height, width, 3)), np.zeros((height, width, 3)), np.zeros((height, width), bool)
    for _ in range(6):
        fid, bar = raster_screen(x[alive], y[alive], w[alive], inv[alive], width, height)
        hit = (fid >= 0) & (face < 0)
        if not hit.any():
            break
        f, b = alive[fid[hit]], bar[hit]
        col, em = np.zeros((len(f), 4)), np.zeros((len(f), 3))
        for i, shade in enumerate(shades):
            s = (f >= start[i]) & (f < start[i + 1])
            if s.any():
                col[s], em[s] = shade(f[s] - start[i], b[s])
        solid = col[:, 3] >= 0.1
        ys, xs = np.nonzero(hit)
        face[ys[solid], xs[solid]] = f[solid]
        rgb[ys[solid], xs[solid]] = col[solid, :3]
        glow[ys[solid], xs[solid]] = em[solid]
        clear[ys[solid], xs[solid]] = col[solid, 3] < 0.99
        gone = np.unique(f[~solid])
        if not len(gone):
            break
        alive = alive[~np.isin(alive, gone)]
    return face, rgb, glow, clear


def inner(m):
    """Mask without its border pixels."""
    out = m.copy()
    for a, s in ((0, 1), (0, -1), (1, 1), (1, -1)):
        out &= np.roll(m, s, a)
    return out


def check(args):
    scene, cam, shots = args
    name = f"{scene['name']}-{cam}"

    def load(n):
        return np.asarray(Image.open(shots / f"{n}.png").convert("RGB")).astype(float) / 255

    got, empty = load(name), load(name + "-empty")
    row = {"picture": name, "kind": scene["check"]}
    if scene["check"] == "visual":
        return row
    camera = json.loads((shots / f"{name}.json").read_text())
    face, rgb, emit, clear = expected(scene, camera, got.shape[1], got.shape[0])
    glow = emit.any(-1)
    want = face >= 0
    if scene["check"] == "glow":
        # the light map darkens everything but the glowing texels, and those have exactly their own colour
        g = inner(glow & ~clear)
        row["glow_pixels"], row["glow_error"] = int(g.sum()), float(np.abs(got[g] - emit[g]).max())
        rest = inner(inner(want & ~glow & ~clear))
        row["rest_light"] = float((got[rest].sum(-1) / rgb[rest].sum(-1)).max())
        row["ok"] = bool(row["glow_pixels"] > 300 and row["glow_error"] < 0.02 and row["rest_light"] < 0.5)
        return row
    have = np.abs(got - empty).max(-1) > 3 / 255
    row["iou"] = float((want & have).sum() / max((want | have).sum(), 1))
    row["pixels"] = int(want.sum())
    # pixels away from outlines that are wrong: these cannot be blamed on edge rounding
    hole, over = inner(inner(want)) & ~have, inner(inner(have)) & ~want
    # where two cuboids merely touch, the graphics card rounds each edge on its own, and a gap of one pixel may be open
    # in one picture and closed in the other. Those are counted apart: one pixel wide, with the model on both sides
    quad = face // 2
    near, tight, closed = np.zeros_like(hole), np.zeros_like(hole), np.zeros_like(hole)
    for a, k in ((0, 1), (0, -1), (1, 1), (1, -1)):
        near |= np.roll(quad, k, a) != quad
    for a in (0, 1):
        tight |= np.roll(have, 1, a) & np.roll(have, -1, a)
        closed |= np.roll(want, 1, a) & np.roll(want, -1, a)
    seam = hole & near & tight | over & closed
    row["seams"] = int(seam.sum())
    row["holes"], row["extra"] = int((hole & ~seam).sum()), int((over & ~seam).sum())
    if scene["check"] == "texture":
        errors, shade = [], {}
        # light is unknown but the same all over one side, so a single factor per side has to explain the picture
        same = np.ones_like(want)
        for a, s in ((0, 1), (0, -1), (1, 1), (1, -1)):
            same &= (np.roll(face // 2, s, a) == face // 2) & (np.abs(np.roll(rgb, s, (a)) - rgb).max(-1) < 1e-6)
        m = want & have & ~glow & ~clear & same
        ids = face[m] // 2
        e, g = rgb[m], got[m]
        for i in np.unique(ids):
            s = ids == i
            if s.sum() < 12:
                continue
            x, y = e[s].reshape(-1, 1), g[s].reshape(-1)
            if scene.get("fog"):            # far away the game adds a share of the fog colour
                x = np.c_[x, np.tile(np.eye(3), (s.sum(), 1))]
            fit = np.linalg.lstsq(x, y, rcond=None)[0]
            k = fit[0]
            errors.append(np.abs(x @ fit - y).reshape(-1, 3).max(-1))
            shade[int(i)] = k
        err = np.concatenate(errors) if errors else np.array([9.0])
        row["colour_error_median"] = float(np.median(err))
        row["colour_error_99"] = float(np.quantile(err, 0.99))
        row["light"] = [round(float(min(shade.values())), 3), round(float(max(shade.values())), 3)] if shade else None
        row["checked"] = int(len(err))
    row["ok"] = bool(row["iou"] > 0.98 and row["holes"] == 0 and row["extra"] == 0
                     and row["seams"] <= 2e-4 * row["pixels"]
                     and row.get("colour_error_99", 0) < 0.03 and row["pixels"] > 500)
    return row


def compare(out: Path, shots: Path):
    jobs = [(s, c, shots) for s in json.loads((out / ("scenes.json" if (out / "scenes.json").is_file() else "gpu.json")).read_text()) for c in s["cameras"]]
    with ProcessPoolExecutor() as ex:
        rows = list(ex.map(check, jobs))
    for r in rows:
        print(" ".join(f"{k}={v:.4f}" if isinstance(v, float) else f"{k}={v}" for k, v in r.items()))
    (out / "result.json").write_text(json.dumps(rows, indent=1))
    bad = [r["picture"] for r in rows if r.get("ok") is False]
    print("all measured pictures agree" if not bad else f"DISAGREE: {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "plan":
        plan(Path(sys.argv[2]))
    elif len(sys.argv) > 3 and sys.argv[1] == "models" and all("=" in a for a in sys.argv[3:]):
        models(Path(sys.argv[2]), {a.split("=", 1)[0]: Path(a.split("=", 1)[1]) for a in sys.argv[3:]})
    elif sys.argv[1:] == ["gpu"]:
        gpu(ROOT / "tools/game_check/scripts")
    elif len(sys.argv) == 4 and sys.argv[1] == "compare":
        sys.exit(compare(Path(sys.argv[2]), Path(sys.argv[3])))
    else:
        sys.exit(__doc__)
