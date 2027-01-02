"""Shapes the way modelling tools really deliver them: leaky, flipped, fused into one mesh, with thin bits that matter."""
import copy
import json

import numpy as np
import pytest
import shapes
from model_factory import asset, bake, config, convert, edit, evaluate, plan
from model_factory import geometry as geo
from model_factory.cli import main
from model_factory.mathx import srgb_to_lab
from PIL import Image

AUTO = {"mode": "detailed_cuboid", "auto": {"split": True}, "texture": {"sampling": "dominant"}}


def save(path, v, f, **kw):
    g = shapes.Glb()
    v, f, uv = shapes.planar_uv(v, f)
    g.add("thing", v, f, g.material("m", texture=shapes.checker((150, 60, 40), (90, 130, 60), 16, 4)), uv, **kw)
    return g.save(path)


def proto(path, **cfg):
    return convert.Prototype(path, config.parse(cfg))


def volume(d):
    return sum(float(np.prod(c["size"])) for c in d["cuboids"])


def test_flipped_faces_are_turned_back(tmp_path):
    v, f, _ = shapes.horned()
    bad = f.copy()
    pick = np.random.default_rng(1).random(len(f)) < 0.3
    bad[pick] = bad[pick][:, ::-1]
    p = proto(save(tmp_path / "a.glb", v, bad))
    assert np.isclose(geo.signed_volume(p.tri), geo.signed_volume(v[f])) and p.closed.all()
    assert any("wrong way" in w for w in p.mesh.warnings)


def test_a_mesh_with_holes_stays_a_solid_body(tmp_path):
    """One missing triangle used to turn the whole body into thin plates."""
    v, f, _ = shapes.horned(claws=False)
    whole = convert.convert(save(tmp_path / "a.glb", v, f), config.parse(AUTO), tmp_path / "a")
    leaky = convert.convert(save(tmp_path / "b.glb", v, np.delete(f, [3, 40, 41], 0)), config.parse(AUTO), tmp_path / "b")
    a, b = volume(asset.read(tmp_path / "a")), volume(asset.read(tmp_path / "b"))
    assert abs(a - b) < 0.1 * a and leaky["quality"]["iou_min"] > whole["quality"]["iou_min"] - 0.03


def test_real_sheets_stay_thin(tmp_path):
    v, f, _ = shapes.sheet(1, 2, 0.8)
    assert proto(save(tmp_path / "a.glb", v, f)).sheet.all()


@pytest.fixture(scope="module")
def beast(tmp_path_factory):
    p = tmp_path_factory.mktemp("beast")
    v, f, names = shapes.horned()
    src = save(p / "in.glb", v, f)
    return src, names, p / "out", convert.convert(src, config.parse({**AUTO, "id": "example:beast"}), p / "out")


def test_horns_and_claws_are_found_and_kept(beast):
    src, names, out, man = beast
    p = proto(src, **AUTO)
    found = [set(x["faces"].tolist()) for x in p.details]
    for n, faces in names.items():              # each horn and claw is a detail of its own, or most of one
        best = max((len(s & set(faces)) / len(faces) for s in found), default=0)
        assert best > 0.6, n
    q = json.loads((out / "preview/quality.json").read_text())
    assert man["quality"]["details"]["lost"] == 0 and man["quality"]["iou_min"] > 0.9
    tips = p.tri.reshape(-1, 3)[[p.tri[names[n]].reshape(-1, 3)[:, 1].argmax() + 3 * names[n][0] for n in ("horn_0", "horn_1")]]
    from model_factory.measure import distance_to_boxes
    assert (distance_to_boxes(tips, asset.boxes(asset.read(out))) < 0.12).all()
    assert (out / "preview/quality.png").is_file() and len(q["views"]) == 10


def test_horns_and_trunk_stay_mirrored(beast):
    _, _, out, _ = beast
    d = asset.read(out)
    a = np.array([[*b.center, b.volume ** (1 / 3)] for c, b in zip(d["cuboids"], asset.boxes(d))
                  if c["part"] == "thing" or b.center[1] > 2.3])
    assert len(a) > 6
    b = a * [-1, 1, 1, 1]
    assert np.linalg.norm(a[:, None] - b[None], axis=2).min(1).max() < 0.02


def test_a_lopsided_model_is_not_made_symmetric(tmp_path):
    v, f, _ = shapes.horned((0.5, 0))
    convert.convert(save(tmp_path / "a.glb", v, f), config.parse(AUTO), tmp_path / "a")
    top = [b.center for b in asset.boxes(asset.read(tmp_path / "a")) if b.center[1] > 2.45]
    assert top and len({np.sign(c[0]) for c in top}) == 1


def test_result_does_not_depend_on_the_number_of_processes(beast, tmp_path):
    src, _, out, _ = beast
    convert.convert(src, config.parse({**AUTO, "id": "example:beast"}), tmp_path / "o", jobs=3)
    assert (tmp_path / "o/model.json").read_bytes() == (out / "model.json").read_bytes()
    assert (tmp_path / "o/textures/base.png").read_bytes() == (out / "textures/base.png").read_bytes()


def test_missing_parts_are_reported(beast, tmp_path):
    """The outline barely changes when a claw is gone; the report must say it anyway."""
    src, _, out, _ = beast
    cfg = config.parse(AUTO)
    d = asset.read(out)
    q0, _ = edit.evaluate(out, src, cfg, tmp_path / "q0")
    p = convert.Prototype(src, cfg)
    claw = min((x for x in q0["details"] if x["kind"] == "detail"), key=lambda x: x["at"][1])
    faces = p.tri[p.details[claw["index"]]["faces"]].reshape(-1, 3)
    lo, hi = faces.min(0) - 0.03, faces.max(0) + 0.03
    d["cuboids"] = [c for c, b in zip(d["cuboids"], asset.boxes(d)) if not ((b.center > lo) & (b.center < hi)).all()]
    asset.dump(tmp_path / "model.json", d)
    (tmp_path / "textures").mkdir()
    (tmp_path / "textures/base.png").write_bytes((out / "textures/base.png").read_bytes())
    q, why = edit.evaluate(tmp_path, src, cfg, tmp_path / "q")
    assert q["summary"]["details"]["lost"] >= 1 and any("missing" in w for w in why)
    assert q["summary"]["iou_min"] > 0.8        # an outline check with a lenient limit would have passed


def test_parted_joints_are_reported_and_fillers_are_hidden(tmp_path):
    g = shapes.Glb()
    shapes.jointed(g, g.material("m"))
    src = g.save(tmp_path / "a.glb")
    plain = config.parse({"mode": "detailed_cuboid"})
    convert.convert(src, plain, tmp_path / "o")
    man = convert.convert(src, config.parse({"mode": "detailed_cuboid", "joints": {"fill": True}}), tmp_path / "f")
    a, b = asset.read(tmp_path / "o"), asset.read(tmp_path / "f")
    extra = [x for c, x in zip(b["cuboids"], asset.boxes(b)) if c["part"] == "joint"]
    assert len(extra) == 1 and abs(extra[0].center[1] - 1) < 0.07 and man["quality"]["joint_problems"] == 0
    corners = extra[0].center + (np.stack(np.meshgrid(*[[-.5, .5]] * 3), -1).reshape(-1, 3) * extra[0].size) @ extra[0].rot.T
    from model_factory.measure import distance_to_boxes
    assert distance_to_boxes(corners, asset.boxes(a)).max() < 0.02
    for c in a["cuboids"]:
        if c["bone"] == "upper":
            c["center"][1] += 0.2
    p = convert.Prototype(src, plain)
    assert evaluate.joints(p, a, {0: "lower", 1: "upper"})[0]["problem"] == "apart at rest"


def caped(path):
    """A trunk and a swinging leg, with a cloth on the trunk whose lower tip is weighted to the leg."""
    g = shapes.Glb()
    cloth, cf, _ = shapes.sheet(0.8, 1.6, 0, 16)
    cloth = cloth * [1, -1, 1] + [0, 2.4, 0.35]
    bits = [(*shapes.box((1, 1.2, 0.6), (0, 2, 0)), 0), (*shapes.box((0.4, 1.4, 0.4), (0, 0.72, 0)), 1), (cloth, cf[:, ::-1], None)]
    v, f, j = [], [], []
    for x, y, b in bits:
        f.append(y + sum(len(a) for a in v))
        v.append(x)
        j.append(np.full(len(x), b) if b is not None else (x[:, 1] < 0.95).astype(int))
    v, f, j = np.vstack(v), np.vstack(f), np.concatenate(j)
    g.nodes += [{"name": "trunk", "children": [1]}, {"name": "leg", "translation": [0, 1.4, 0]}]
    inv = np.tile(np.eye(4), (2, 1, 1))
    inv[1, 1, 3] = -1.4
    a = g.accessor(inv.transpose(0, 2, 1).reshape(-1, 16), "SCALAR")
    g.acc[a] |= {"type": "MAT4", "count": 2}
    g.skins.append({"joints": [0, 1], "inverseBindMatrices": a})
    g.add("body", v, f, g.material("m"), joints=np.c_[j, j * 0, j * 0, j * 0], weights=np.tile([1.0, 0, 0, 0], (len(v), 1)), skin=0)
    g.animate("swing", (1, "rotation", "LINEAR", [0, 0.5, 1], [shapes.turn((1, 0, 0), a) for a in (0, 60, 0)]))
    return g.save(path)


def test_scraps_that_fly_off_are_reported_and_regrouped(tmp_path):
    src = caped(tmp_path / "a.glb")
    base = {"mode": "detailed_cuboid", "animations": {"rotation_tolerance": 1}}
    torn = convert.convert(src, config.parse(base), tmp_path / "torn")
    assert any("beside the body" in r for r in torn["reasons"])
    q = json.loads((tmp_path / "torn/preview/quality.json").read_text())["motion"]["swing"]
    assert q["state"] == "check" and q["loose"][0]["bones"] == ["leg"] and q["loose"][0]["blocks"] > 0.1
    good = convert.convert(src, config.parse({**base, "joints": {"regroup": True, "fill": True}}), tmp_path / "good")
    assert not any("beside the body" in r for r in good["reasons"]) and any("tear them off" in w for w in good["warnings"])
    assert {c["bone"] for c in asset.read(tmp_path / "good")["cuboids"]} == {"trunk", "leg"}      # the leg itself stays


def test_density_and_dominant_colours(tmp_path):
    """Twice the texels on one part, and no invented in-between colours."""
    g = shapes.Glb()
    v, f, uv = shapes.planar_uv(*shapes.box())
    m = g.material("m", texture=shapes.checker((200, 40, 40), (40, 40, 200), 64, 32))
    g.add("a", v, f, m, uv)
    g.add("b", v + [3, 0, 0], f, m, uv)
    src = g.save(tmp_path / "a.glb")
    cfg = config.parse({"mode": "detailed_cuboid", "texture": {"density": 8, "sampling": "dominant"},
                        "parts": [{"id": "fine", "match": {"nodes": ["b"]}, "density": 32}]})
    convert.convert(src, cfg, tmp_path / "o")
    d = asset.read(tmp_path / "o")
    width = {c["part"]: abs(np.diff(d["uvs"][c["uvRef"]]["north"][::2])[0]) for c in d["cuboids"]}
    assert width == {"a": 8, "fine": 32}
    img = np.asarray(Image.open(tmp_path / "o/textures/base.png").convert("RGBA"))
    lab = srgb_to_lab(img[img[..., 3] > 0][:, :3] / 255)
    want = srgb_to_lab(np.array([[200, 40, 40], [40, 40, 200]]) / 255)
    assert np.linalg.norm(lab[:, None] - want[None], axis=2).min(1).max() < 2


def test_automatic_plan_is_an_editable_config(beast, tmp_path, capsys):
    src, *_ = beast
    assert main(["inspect", str(src), "--write-config", str(tmp_path / "c.yaml"), "--picture", str(tmp_path / "p.png"), "--height", "2"]) == 0
    cfg = config.load(tmp_path / "c.yaml")
    ids = [p["id"] for p in cfg["parts"]]
    assert len(ids) >= 5 and any("detail" in i for i in ids) and (tmp_path / "p.png").is_file()
    assert len({p["resolution"] for p in cfg["parts"]}) > 1 and cfg["input"]["target_height"] == 2
    man = convert.convert(src, cfg, tmp_path / "o")
    d = asset.read(tmp_path / "o")
    top = max(b.center[1] + np.abs(b.rot[1]) @ b.size / 2 for b in asset.boxes(d))
    assert man["quality"]["details"]["lost"] == 0 and abs(top - 2) < 0.1


def test_plan_measures_thickness(tmp_path):
    p = proto(save(tmp_path / "a.glb", *shapes.box((2, 0.25, 1))))
    wide, _ = plan.thickness(p)
    assert np.allclose(np.median(wide), 0.25, atol=0.06)


def test_config_mistakes_are_named():
    from model_factory.errors import ConfigError
    good = copy.deepcopy(AUTO)
    config.parse(good)
    for bad in ({"auto": {"split": True}}, {**good, "texture": {"sampling": "average"}}, {**good, "auto": {"split": 1}},
                {**good, "manual": {"parts": "all"}}, {**good, "defaults": {"density": 0}}):
        with pytest.raises(ConfigError):
            config.parse(bad)


def test_a_recessed_slit_is_painted_across(tmp_path):
    """A visor: a dark strip a texel or two high that lies behind the front of the helmet."""
    g = shapes.Glb()
    steel, dark = g.material("steel", (0.6, 0.6, 0.62, 1)), g.material("dark", (0.01, 0.01, 0.01, 1))
    for name, size, y, m in (("lower", 0.42, 0.21, steel), ("upper", 0.25, 0.595, steel), ("slit", 0.05, 0.445, dark)):
        g.add(name, *shapes.box((0.38 if m == dark else 0.5, size, 0.38 if m == dark else 0.5), (0, y, 0)), m)
    p = proto(g.save(tmp_path / "a.glb"))
    helmet = geo.Box(np.array([0, 0.36, 0]), np.array([0.5, 0.72, 0.5]), np.eye(3))
    every = np.arange(len(p.tri))
    own = np.flatnonzero(p.tri[:, :, 0].max(1) > 0.2)               # the strip may belong to another bone
    for faces in (every, own):
        it = {"surface": geo.Surface(p.tri[faces], 0.02), "faces": faces, "around": (every, geo.Faces(p.tri))}
        rgba, _ = bake._dominant(p.mesh, it, helmet, "north", (23, 16), np.array([0, 0, -1.0]))
        black = rgba[:, :3].max(1).reshape(23, 16) < 0.25
        assert black[:, 2:-2].all(1).sum() in (1, 2) and black.any(1).sum() <= 2
