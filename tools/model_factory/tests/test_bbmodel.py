"""Blockbench files: reading, writing, taking over edits, and keeping them in later conversions."""
import base64
import copy
import io
import json

import numpy as np
import pytest
import shapes
from model_factory import animation, asset, bbmodel, config, convert, edit
from model_factory.bake import FACES
from model_factory.cli import main
from model_factory.errors import ConfigError, InputError, OutputError
from model_factory.mathx import mat_from_euler_zyx_deg as eul
from PIL import Image

RNG = np.random.default_rng(3)


def picture(img):
    b = io.BytesIO()
    Image.fromarray(img).save(b, "PNG")
    return "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()


def texture(name, img, **more):
    h, w = img.shape[:2]
    return {"name": name, "uuid": name, "uv_width": w, "uv_height": h, "source": picture(img), **more}


def project(elements, textures, animations=(), version="5.0", rotation=(0, 0, 0)):
    return {"meta": {"format_version": version, "model_format": "free", "box_uv": False},
            "resolution": {"width": 16, "height": 16}, "elements": elements,
            "groups": [{"name": "arm", "uuid": "g", "origin": [0, 8, 0], "rotation": list(rotation)}],
            "outliner": [{"uuid": "g", "children": [e["uuid"] for e in elements]}], "textures": textures,
            "animations": list(animations)}


def read(tmp_path, data):
    p = tmp_path / "a.bbmodel"
    p.write_text(json.dumps(data))
    return bbmodel.load(p, "example:x")


def noise(w=16, h=16):
    img = RNG.integers(1, 255, (h, w, 4), dtype=np.uint8)
    img[..., 3] = 255
    return img


def expected(e, imgs, face, a, b):
    """Point and colour at (a, b) of a face the way Blockbench builds it: signed size, UV corners turned step by step."""
    lo, hi = np.array(e["from"], float), np.array(e["to"], float)
    _, c, u, v = (np.array(x, float) for x in FACES[face])
    size = hi - lo
    p = (lo + hi) / 2 + c * size / 2 + a * u * size + b * v * size
    piv = np.array(e.get("origin", [0, 0, 0]), float)
    p = (eul(e.get("rotation", [0, 0, 0])) @ (p - piv) + piv) / 16
    f = e["faces"][face]
    x0, y0, x1, y1 = f["uv"]
    k = [(x0, y0), (x1, y0), (x0, y1), (x1, y1)]
    for _ in range(f.get("rotation", 0) // 90):
        k = [k[2], k[0], k[3], k[1]]
    k = np.array(k, float)
    uv = (1 - b) * ((1 - a) * k[0] + a * k[1]) + b * ((1 - a) * k[2] + a * k[3])
    img = imgs[f["texture"]]
    return p, img[int(np.floor(uv[1])) % img.shape[0], int(np.floor(uv[0])) % img.shape[1]]


def seen(d, files, box, uvs, p):
    """Colours of the read cuboid at a point of its surface."""
    out, x = [], (p - box.center) @ box.rot
    for f, (n, c, u, v) in FACES.items():
        if uvs[f] is None or abs(x @ np.array(n) - np.abs(np.array(n) * box.size / 2).sum()) > 1e-6:
            continue
        q = x - np.array(c) * box.size / 2
        a, b = (q @ np.array(w) / (np.abs(np.array(w)) @ box.size) for w in (u, v))
        r = uvs[f]
        out.append(files["textures/base.png"][int(np.floor(r[1] + (r[3] - r[1]) * b)), int(np.floor(r[0] + (r[2] - r[0]) * a))])
    return np.round(np.array(out) * 255)


@pytest.mark.parametrize("flip", [(), (0,), (1,), (2,), (0, 2)])
@pytest.mark.parametrize("turn", [0, 90, 180, 270])
def test_turned_mirrored_and_repeated_uvs(tmp_path, flip, turn):
    """Every face from its own texture, checked point by point against how Blockbench lays out a cube."""
    imgs = [noise(), noise(8, 24)]
    lo, hi = np.array([-3.0, 1, 2]), np.array([5.0, 11, 8])
    for ax in flip:
        lo[ax], hi[ax] = hi[ax], lo[ax]
    faces = {f: {"uv": [[1, 2, 7, 12], [12, 3, 4, 9], [0, 0, 8, 24], [6, 20, 12, 28]][i % 4], "texture": [0, 0, 1, 1][i % 4],
                 "rotation": turn} for i, f in enumerate(FACES)}
    e = {"name": "c", "uuid": "c", "from": lo.tolist(), "to": hi.tolist(), "origin": [1, 2, 3], "rotation": [20, 30, 40], "faces": faces}
    d, files, warn, *_ = read(tmp_path, project([e], [texture("a", imgs[0]), texture("b", imgs[1])]))
    assert not warn
    b = asset.boxes(d)[0]
    for f in FACES:
        for s in RNG.random((12, 2)) * 0.98 + 0.01:
            p, colour = expected(e, imgs, f, *s)
            got = seen(d, files, b, d["uvs"]["c"], p)
            assert len(got) and (np.abs(got - colour).max(1) <= 1).any(), (f, s)


def test_glowing_layer_and_material_of_each_cube(tmp_path):
    base, glow = noise(), np.zeros((16, 16, 4), np.uint8)
    glow[:4, :4] = [200, 100, 0, 255]
    base[8:, 8:, 3] = 0

    def cube(n, uv):
        return {"name": n, "uuid": n, "from": [0, 0, 0], "to": [4, 4, 4], "faces": {f: {"uv": uv, "texture": 0} for f in FACES}}

    d, files, warn, *_ = read(tmp_path, project([cube("lit", [0, 0, 4, 4]), cube("plain", [4, 4, 8, 8]), cube("hole", [6, 6, 12, 12])],
                                                [texture("a", base), texture("a_e", glow, render_mode="emissive")]))
    assert not warn and {c["id"]: c["material"] for c in d["cuboids"]} == {"lit": "opaque_glow", "plain": "opaque", "hole": "cutout"}
    assert d["textureSize"] == [16, 16]             # the glow is a layer, not more texture
    assert np.allclose(files["textures/emissive.png"][0, 0, :3] * 255, [200, 100, 0])


def test_mesh_elements_are_read(tmp_path):
    v = {"a": [0, 0, 0], "b": [8, 0, 0], "c": [8, 8, 0], "d": [0, 8, 0]}
    m = {"type": "mesh", "name": "m", "uuid": "m", "origin": [0, 16, 0], "rotation": [0, 90, 0], "vertices": v,
         "faces": {"q": {"vertices": ["a", "b", "d", "c"], "uv": {"a": [0, 8], "b": [8, 8], "c": [8, 0], "d": [0, 0]}, "texture": 0}}}
    d, *_ = read(tmp_path, project([m], [texture("a", noise())], rotation=(0, 0, 90)))
    x = d["meshes"][0]
    pos = np.array(x["positions"])[x["indices"]].reshape(-1, 3, 3)
    area = np.linalg.norm(np.cross(pos[:, 1] - pos[:, 0], pos[:, 2] - pos[:, 0]), axis=1).sum() / 2
    assert len(pos) == 2 and np.isclose(area, 0.25)     # a quad in crossed order is still one flat square
    # the group stands at y 0.5 and is turned by 90 degrees around z; the mesh starts half a block above it
    assert np.allclose(np.unique(np.round(pos.reshape(-1, 3), 5), axis=0).min(0), [-1.0, 0.5, -0.5])


def clip(keys, channel="rotation", **more):
    ks = [{"channel": channel, "time": t, "interpolation": i, "data_points": [dict(zip("xyz", p)) for p in ps]}
          for t, i, *ps in keys]
    return {"name": "Swing", "loop": "loop", "length": 1.0,
            "animators": {"g": {"name": "arm", "type": "bone", "keyframes": ks, **more}}}


CUBE = {"name": "c", "uuid": "c", "from": [0, 0, 0], "to": [4, 4, 4],
        "faces": {f: {"uv": [0, 0, 4, 4], "texture": 0} for f in FACES}}


def played(d, c, t):
    return animation.sample(d, c, t)["arm"]


def test_keyframes_add_to_the_rest_angles(tmp_path):
    """Straight Euler curves, a full spin, both file generations."""
    rest = np.array([10, 20, 30.0])
    for version, sign in (("5.0", [1, 1, 1]), ("4.10", [-1, -1, 1])):
        a = clip([(0, "linear", (0, 0, 0)), (0.5, "linear", (40, -60, 180)), (1, "linear", ("0", "0", "360\n\n"))])        # Enter in the app adds a line
        d, _, warn, clips, names, _ = read(tmp_path, project([CUBE], [texture("a", noise())], [a], version, rest))
        assert names == {"swing": "Swing"} and not warn and clips["swing"]["loop"]
        for t in np.linspace(0, 0.999, 50):
            k = np.array([np.interp(t, [0, 0.5, 1], x) for x in ([0, 40, 0], [0, -60, 0], [0, 180, 360])]) * sign
            from model_factory.mathx import mat_to_quat
            assert animation.angle(played(d, clips["swing"], t)[1], mat_to_quat(eul(rest + k))) < 0.15


def test_curved_stepped_and_double_keyframes(tmp_path):
    keys = [(0, "catmullrom", (0, 0, 0)), (0.25, "catmullrom", (16, 0, 0)), (0.5, "step", (0, 0, 0)), (0.75, "linear", (8, 8, 8), (0, 16, 0)),
            (1, "linear", (0, 0, 0))]
    d, _, _, clips, *_ = read(tmp_path, project([CUBE], [texture("a", noise())], [clip(keys, "position")]))
    c = clips["swing"]

    def at(t):
        return (played(d, c, t)[0] - [0, 0.5, 0]) * 16

    s = 0.4                                 # between the 2nd and 3rd key, neighbours 0 and (8, 8, 8)
    p0, p1, p2, p3 = 0.0, 16.0, 0.0, 8.0
    u, v = (p2 - p0) / 2, (p3 - p1) / 2
    y = (2 * p1 - 2 * p2 + u + v) * s ** 3 + (-3 * p1 + 3 * p2 - 2 * u - v) * s ** 2 + u * s + p1
    assert np.allclose(at(0.25 + 0.25 * s), [y, (8 / 2) * (s ** 3 - s ** 2), (8 / 2) * (s ** 3 - s ** 2)], atol=0.05)
    assert np.allclose(at(0.6), 0, atol=0.05) and np.allclose(at(0.749), 0, atol=0.05)
    assert np.allclose(at(0.75), [0, 16, 0], atol=0.05) and np.allclose(at(0.875), [0, 8, 0], atol=0.05)


def test_bezier_follows_its_handles(tmp_path):
    a = clip([(0, "bezier", (0, 0, 0)), (1, "bezier", (16, 0, 0))], "position")
    k = a["animators"]["g"]["keyframes"]
    k[0].update(bezier_right_time=[0.5] * 3, bezier_right_value=[0, 0, 0])
    k[1].update(bezier_left_time=[-0.5] * 3, bezier_left_value=[0, 0, 0])
    d, _, _, clips, *_ = read(tmp_path, project([CUBE], [texture("a", noise())], [a]))
    x = [played(d, clips["swing"], t)[0][0] * 16 for t in (0.1, 0.5, 0.9)]
    s = min(np.roots([1, -1.5, 1.5, -0.1]), key=lambda r: abs(np.imag(r))).real     # 1.5(1-s)^2 s + 1.5(1-s)s^2 + s^3 = 0.1
    assert np.allclose(x, [16 * (3 * s * s - 2 * s ** 3), 8, 16 - 16 * (3 * s * s - 2 * s ** 3)], atol=0.1)


def test_what_cannot_be_played_is_named(tmp_path):
    bad = [clip([(0, "linear", ("math.sin(query.anim_time)", 0, 0))]), clip([(0, "linear", (9, 0, 0))], rotation_global=True)]
    ik = clip([(0, "linear", (1, 0, 0))])
    ik["animators"] = {"nowhere": ik["animators"]["g"]}
    d, _, warn, clips, *_ = read(tmp_path, project([CUBE], [texture("a", noise())], [*bad, ik]))
    assert clips == {} == d["animations"] and len(warn) == 3
    assert "math.sin" in warn[0] and "global" in warn[1] and "not a group" in warn[2]


# ------------------------------------------------------------------ editing an asset

@pytest.fixture(scope="module")
def walker(tmp_path_factory):
    p = tmp_path_factory.mktemp("walker")
    src = shapes.walker(p / "walker.glb")
    cfg = {"id": "example:walker", "mode": "detailed_cuboid", "input": {"forward": "-z"},
           "animations": {"events": [{"clip": "move", "time": 0.25, "name": "step"}]}}
    convert.convert(src, config.parse(cfg), p / "out")
    assert main(["export", str(p / "out"), "--format", "bbmodel", "--out", str(p / "w.bbmodel")]) == 0
    return p, cfg


def files(folder):
    return {f.relative_to(folder).as_posix(): f.read_bytes() for f in sorted(folder.rglob("*"))
            if f.is_file() and f.name not in ("manifest.json", "config.yaml") and "preview" not in f.parts}


def same_model(a, b):
    a, b = ({k: sorted(v, key=lambda x: x["id"]) if k in ("bones", "cuboids", "materials", "sockets") else v for k, v in x.items()}
            for x in (a, b))
    return a == b


def test_untouched_export_gives_the_same_asset(walker, tmp_path):
    p, _ = walker
    # Blockbench drops what it does not know and rounds
    data = json.loads((p / "w.bbmodel").read_text())
    for e in data["elements"]:
        for k in ("from", "to", "origin"):
            if k in e:
                e[k] = np.round(e[k], 4).tolist()
    (tmp_path / "w.bbmodel").write_text(json.dumps(data))
    man = edit.apply(p / "out", tmp_path / "w.bbmodel", tmp_path / "o")
    assert man["edits"]["parts"] == [] == man["edits"]["changed_clips"] and man["warnings"] == []
    assert all(v == [] for k in ("bones", "cuboids", "sockets", "clips") for v in man["edits"][k].values())
    a, b = files(p / "out"), files(tmp_path / "o")
    assert same_model(json.loads(a.pop("model.json")), json.loads(b.pop("model.json")))
    assert a == b


def test_plain_import_plays_the_same(walker):
    p, _ = walker
    d = asset.read(p / "out")
    e, _, _, clips, *_ = bbmodel.load(p / "w.bbmodel", "example:walker")
    assert [b["id"] for b in e["bones"]] and {b["id"] for b in e["bones"]} == {b["id"] for b in d["bones"]}
    assert set(clips) == {"idle", "move", "turn"}
    for k, c in clips.items():
        was = asset.read_clip(d, p / "out", k)
        assert (c["duration"], c["loop"], c["events"]) == (was["duration"], was["loop"], was["events"])
        for t in np.linspace(0, c["duration"], 40, endpoint=False):
            x, y = asset.bone_matrices(d, animation.sample(d, was, t)), asset.bone_matrices(e, animation.sample(e, c, t))
            assert max(np.abs(x[b] - y[b]).max() for b in x) < 0.004


def edited(p):
    """The changes a person makes: move, paint, add, delete, rename a bone's rest pose, alter a clip."""
    data = json.loads((p / "w.bbmodel").read_text())
    cubes = {e["name"]: e for e in data["elements"] if e["type"] == "cube"}
    names = sorted(cubes)
    moved, painted, gone = names[0], names[1], names[-1]
    for k in ("from", "to", "origin"):
        cubes[moved][k][1] += 1.0
    t = data["textures"][0]
    img = np.array(Image.open(io.BytesIO(base64.b64decode(t["source"].split(",")[1]))).convert("RGBA"))
    u = next(f["uv"] for f in cubes[painted]["faces"].values() if f["texture"] is not None)
    img[int(u[1]), int(u[0])] = [1, 254, 3, 255]
    t["source"] = picture(img)
    new = copy.deepcopy(cubes[moved])
    new.update(name="crest", uuid="11111111-1111-4111-8111-111111111111")
    new["from"][1] += 2
    new["to"][1] += 2
    data["elements"].append(new)

    def walk(node):
        kids = node["children"]
        if cubes[moved]["uuid"] in kids:
            kids.append(new["uuid"])
        if cubes[gone]["uuid"] in kids:
            kids.remove(cubes[gone]["uuid"])
        for k in kids:
            if isinstance(k, dict):
                walk(k)

    for n in data["outliner"]:
        walk(n)
    data["elements"] = [e for e in data["elements"] if e["name"] != gone]
    c = next(a for a in data["animations"] if a["name"] == "turn")
    k = next(k for a in c["animators"].values() for k in a["keyframes"] if k["time"] > 0)
    k["data_points"][0]["x"] += 5
    return data, moved, painted, gone


def test_edits_are_taken_over_and_survive_a_new_conversion(walker, tmp_path):
    p, cfg = walker
    data, moved, painted, gone = edited(p)
    (tmp_path / "e.bbmodel").write_text(json.dumps(data))
    before = files(p / "out")
    assert main(["apply", str(p / "out"), str(tmp_path / "e.bbmodel"), "--out", str(tmp_path / "o")]) == 0
    assert files(p / "out") == before
    d, e = asset.read(p / "out"), asset.read(tmp_path / "o")
    man = json.loads((tmp_path / "o/manifest.json").read_text())
    x = man["edits"]
    assert x["cuboids"] == {"added": ["crest"], "removed": [gone], "changed": sorted([moved, painted])}
    assert x["clips"] == {"added": [], "removed": [], "changed": ["turn"]} and x["bones"]["changed"] == []
    was, now = ({c["id"]: c for c in y["cuboids"]} for y in (d, e))
    assert np.allclose(now[moved]["center"], np.add(was[moved]["center"], [0, 1 / 16, 0]), atol=1e-5)
    assert now["crest"]["part"] == now[moved]["part"] == was[moved]["part"]
    assert set(x["parts"]) == {was[n]["part"] for n in (moved, painted, gone)}
    assert all(now[n] == was[n] for n in was if n not in (moved, painted, gone))

    # convert the prototype again: the corrected parts and clips stay, everything else is made anew
    cfg = config.parse({**cfg, "manual": {"asset": str(tmp_path / "o")}, "texture": {"density": 8}})
    again = convert.convert(p / "walker.glb", cfg, tmp_path / "again")
    f = asset.read(tmp_path / "again")
    then = {c["id"]: c for c in f["cuboids"]}
    assert gone not in then and np.allclose(then["crest"]["center"], now["crest"]["center"])
    assert {r["id"] for r in again["parts"] if r.get("manual")} == set(x["parts"])
    look = [(asset.boxes(y), y, edit._pictures({k: np.asarray(Image.open(r / k).convert("RGBA")) / 255 for k in
                                                ("textures/base.png", "textures/emissive.png") if (r / k).is_file()}))
            for r, y in ((tmp_path / "o", e), (tmp_path / "again", f))]
    for n in (moved, painted, "crest"):
        assert edit._same_look(look[0][2], e["uvs"][n], look[1][2], f["uvs"][n])
    a, b = asset.read_clip(e, tmp_path / "o", "turn"), asset.read_clip(f, tmp_path / "again", "turn")
    assert a == b != asset.read_clip(d, p / "out", "turn")
    assert again["animations"]["turn"]["manual"] and "manual" not in again["animations"]["move"]


def test_edits_add_up_and_wrong_files_are_refused(walker, tmp_path):
    p, cfg = walker
    data, *_ = edited(p)
    (tmp_path / "e.bbmodel").write_text(json.dumps(data))
    first = edit.apply(p / "out", tmp_path / "e.bbmodel", tmp_path / "one")
    assert main(["export", str(tmp_path / "one"), "--format", "bbmodel", "--out", str(tmp_path / "two.bbmodel")]) == 0
    second = edit.apply(tmp_path / "one", tmp_path / "two.bbmodel", tmp_path / "two")
    assert second["edits"]["cuboids"] == {"added": [], "removed": [], "changed": []}
    assert second["edits"]["parts"] == first["edits"]["parts"] and second["edits"]["changed_clips"] == ["turn"]
    with pytest.raises(OutputError):
        edit.apply(p / "out", tmp_path / "e.bbmodel", p / "out", True)
    (tmp_path / "other.bbmodel").write_text(json.dumps(project([CUBE], [texture("a", noise())])))
    with pytest.raises(InputError, match="comes from the asset"):
        edit.apply(p / "out", tmp_path / "other.bbmodel", tmp_path / "x")
    with pytest.raises(ConfigError, match="nothing_here"):
        convert.convert(p / "walker.glb", config.parse({**cfg, "manual": {"asset": str(tmp_path / "one"), "parts": ["nothing_here"]}}),
                        tmp_path / "y")
    with pytest.raises(OutputError):
        convert.convert(p / "walker.glb", config.parse({**cfg, "manual": {"asset": str(tmp_path / "one")}}), tmp_path / "one", True)


def test_bending_meshes_survive_the_trip(tmp_path):
    convert.convert(shapes.pennant(tmp_path / "p.glb"), config.parse(shapes.PENNANT), tmp_path / "out")
    assert main(["export", str(tmp_path / "out"), "--format", "bbmodel", "--out", str(tmp_path / "p.bbmodel")]) == 0
    man = edit.apply(tmp_path / "out", tmp_path / "p.bbmodel", tmp_path / "o")
    d, e = asset.read(tmp_path / "out"), asset.read(tmp_path / "o")
    assert man["edits"]["meshes"] == {"added": [], "removed": [], "changed": []}
    assert sorted(d["meshes"], key=lambda m: m["id"]) == sorted(e["meshes"], key=lambda m: m["id"])


def test_evaluate_command_judges_the_edited_asset(walker, tmp_path, capsys):
    """A person's edit is measured against the prototype like any conversion."""
    p, cfg = walker
    data = json.loads((p / "w.bbmodel").read_text())
    names = [g["name"] for g in data["groups"]]
    (tmp_path / "c.yaml").write_text(json.dumps(cfg))
    main(["evaluate", str(p / "out"), str(p / "walker.glb"), "--config", str(tmp_path / "c.yaml"), "--out", str(tmp_path / "a")])
    good = json.loads((tmp_path / "a/quality.json").read_text())["summary"]
    leg = next(n for n in names if "thigh" in n)
    uid = next(g["uuid"] for g in data["groups"] if g["name"] == leg)

    def cut(kids):
        return [k if isinstance(k, str) else {**k, "children": [] if k["uuid"] == uid else cut(k["children"])} for k in kids]

    data["outliner"] = cut(data["outliner"])
    (tmp_path / "e.bbmodel").write_text(json.dumps(data))
    edit.apply(p / "out", tmp_path / "e.bbmodel", tmp_path / "o")
    capsys.readouterr()
    assert main(["evaluate", str(tmp_path / "o"), str(p / "walker.glb"), "--config", str(tmp_path / "c.yaml")]) == 10
    bad = json.loads((tmp_path / "o/preview/quality.json").read_text())["summary"]
    assert bad["iou_min"] < good["iou_min"] and (bad["details"]["lost"] or bad["joint_problems"]) and (tmp_path / "o/preview/quality.png").is_file()
