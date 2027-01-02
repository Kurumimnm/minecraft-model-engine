"""Whole conversions of abstract shapes, through files on disk."""
import filecmp
import json

import numpy as np
import pytest
import shapes
from model_factory import asset, config, convert
from model_factory.errors import ConfigError, ValidationError
from model_factory.geometry import signed_volume
from model_factory.mathx import mat_from_euler_zyx_deg as eul
from PIL import Image

RES = 0.125


def run(tmp_path, build, name="t", **cfg):
    g = shapes.Glb()
    build(g)
    src = g.save(tmp_path / f"{name}.glb")
    cfg.setdefault("mode", "detailed_cuboid")
    # models are written facing -Z already, so positions can be compared directly
    c = config.parse({"id": "example:t", "input": {"forward": "-z"}, **cfg})
    out = tmp_path / name
    man = convert.convert(src, c, out)
    d = asset.read(out)
    asset.validate(d, out)
    return d, man, out


def covered(d, p):
    return np.any([b.contains(np.asarray(p, float), 1e-6) for b in asset.boxes(d)], axis=0)


@pytest.mark.parametrize("mode", ["rigid_cuboid", "detailed_cuboid"])
@pytest.mark.parametrize("angles", [[0, 0, 0], [0, 45, 0], [20, 35, -50]])
def test_cuboid_stays_one_exact_cuboid(tmp_path, angles, mode):
    r = eul(angles)
    d, man, _ = run(tmp_path, lambda g: g.add("a", *shapes.box((1, 0.37, 2.2), (0.3, 1, -0.2), r)), mode=mode)
    assert len(d["cuboids"]) == 1 and man["status"] == "ok"
    b = asset.boxes(d)[0]
    assert np.allclose(b.center, [0.3, 1, -0.2], atol=1e-5)
    assert np.allclose(np.sort(b.size), [0.37, 1, 2.2], atol=1e-5)
    assert np.allclose(np.sort(np.abs(b.rot.T @ r).max(0)), 1, atol=1e-6)


def test_hole_stays_open_and_plate_keeps_its_thickness(tmp_path):
    d, man, _ = run(tmp_path, lambda g: g.add("a", *shapes.plate_with_hole(2, 1.5, 0.04, (0.75, 0.5))))
    assert man["status"] == "ok" and len(d["cuboids"]) <= 6
    x, y = np.meshgrid(np.linspace(-0.33, 0.33, 9), np.linspace(-0.2, 0.2, 9))
    assert not covered(d, np.c_[x.ravel(), y.ravel(), 0 * x.ravel()]).any()
    assert covered(d, [[0.9, 0, 0], [-0.9, 0, 0], [0, 0.6, 0], [0, -0.6, 0]]).all()
    z = [abs(b.center[2]) + np.abs(b.rot[2]) @ b.size / 2 for b in asset.boxes(d)]
    assert max(z) == pytest.approx(0.02, abs=1e-4)


def test_ring_keeps_its_opening(tmp_path):
    d, man, _ = run(tmp_path, lambda g: g.add("a", *shapes.torus()))
    assert not covered(d, [[0, 0, 0], [0.25, 0, 0], [0, 0, -0.25]]).any()
    a = np.arange(0, 6.28, 0.1)
    assert covered(d, np.c_[0.6 * np.cos(a), 0 * a, 0.6 * np.sin(a)]).mean() > 0.97
    assert man["views"]["top"]["iou"] > 0.85


def test_diagonal_bar_becomes_a_turned_cuboid_not_a_staircase(tmp_path):
    bar = shapes.tube([[-1, 0, 0], [0, 1, 0.3], [1, 2, 0.6]], 0.2, 4)
    d, man, _ = run(tmp_path, lambda g: g.add("a", *bar))
    assert len(d["cuboids"]) == 1 and man["parts"][0]["metrics"]["min_iou"] > 0.95


def test_bent_taper_is_followed_by_turned_segments(tmp_path):
    t = np.linspace(0, 2.6, 24)
    d, man, _ = run(tmp_path, lambda g: g.add("a", *shapes.tube(np.c_[np.sin(t), 1 - np.cos(t), 0 * t],
                                                                np.linspace(0.25, 0.08, 24))))
    assert 4 <= len(d["cuboids"]) <= 24
    assert covered(d, [[np.sin(2.55), 1 - np.cos(2.55), 0]]).all(), "the tip must survive"
    assert man["parts"][0]["metrics"]["lost_surface"] < 0.02


def test_curved_open_cloth_gets_thickness_and_both_sides_textured(tmp_path):
    v, f, uv = shapes.sheet(1, 2, 0.8)
    tex = shapes.checker((255, 0, 0), (0, 0, 255), 8, 4)
    d, man, out = run(tmp_path, lambda g: g.add("cloth", v, f, g.material("m", texture=tex), uv))
    assert man["parts"][0]["regions"][0]["sheet"]
    vol = sum(b.volume for b in asset.boxes(d))
    assert vol == pytest.approx(1 * 2 * 0.0625, rel=0.3)
    img = np.asarray(Image.open(out / "textures/base.png"))
    assert {tuple(c) for c in img[img[..., 3] > 0][:, :3]} <= {(255, 0, 0), (0, 0, 255)}, "no blended colours"


def test_joint_is_never_crossed(tmp_path):
    d, man, _ = run(tmp_path, shapes.jointed)
    bones = {b["id"]: b for b in d["bones"]}
    assert bones["upper"]["parent"] == "lower" and bones["upper"]["translation"] == [0, 1, 0]
    seen = set()
    for c, b in zip(d["cuboids"], asset.boxes(d)):
        y = [b.center[1] - b.size[1] / 2, b.center[1] + b.size[1] / 2]
        assert (y[1] <= 1.09) if c["bone"] == "lower" else (y[0] >= 0.99)
        seen.add(c["bone"])
    assert seen == {"lower", "upper"} and man["status"] == "ok"


def test_texture_lands_on_the_right_side(tmp_path):
    """Six differently coloured sides, on a turned bone chain."""
    colours = {(-1, 0, 0): (200, 0, 0), (1, 0, 0): (0, 200, 0), (0, -1, 0): (0, 0, 200), (0, 1, 0): (200, 200, 0),
               (0, 0, -1): (0, 200, 200), (0, 0, 1): (200, 0, 200)}

    def build(g):
        v, f = shapes.box((1, 1, 1))
        t = v[f]
        n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
        prims = []
        for axis, c in colours.items():
            s = np.all(np.round(n) == axis, axis=1)
            lin = [((x / 255 + 0.055) / 1.055) ** 2.4 if x else 0 for x in c]
            i = g.add("side", t[s].reshape(-1, 3), np.arange(6).reshape(-1, 3), g.material(str(c), (*lin, 1)))
            prims += g.meshes[i]["primitives"]
        g.meshes[:] = [{"primitives": prims}]
        q = [0, np.sin(0.4), 0, np.cos(0.4)]
        g.nodes[:] = [{"name": "p", "translation": [1, 2, 3], "rotation": q, "children": [1]},
                      {"name": "c", "translation": [0, 1, 0], "rotation": q, "mesh": 0}]

    d, _, out = run(tmp_path, build)
    img = np.asarray(Image.open(out / "textures/base.png"))
    assert len(d["cuboids"]) == 1
    c = d["cuboids"][0]
    from model_factory.bake import FACES
    from model_factory.mathx import quat_to_mat
    for name, (n, *_ ) in FACES.items():
        local = tuple(int(x) for x in np.round(quat_to_mat(c["rotation"]) @ n))
        x0, y0, x1, y1 = (int(k) for k in d["uvs"][c["uvRef"]][name])
        assert (np.abs(img[y0:y1, x0:x1, :3].astype(int) - colours[local]) <= 1).all(), name


def test_uv_orientation_matches_the_prototype_pixels(tmp_path):
    """An asymmetric picture must not come out turned or mirrored."""
    rng = np.random.default_rng(4)
    tex = np.dstack([rng.integers(0, 255, (16, 16, 3)), np.full((16, 16), 255)]).astype(np.uint8)
    v = np.array([[0.5, 1, -0.5], [-0.5, 1, -0.5], [-0.5, 0, -0.5], [0.5, 0, -0.5]])       # north side, seen from -Z

    def build(g):
        b, f = shapes.box((1, 1, 1), (0, 0.5, 0))
        t = b[f]
        n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
        rest = f[n[:, 2] > -0.5]
        g.add("a", b, rest)
        i = g.add("a", v, [[0, 3, 2], [0, 2, 1]], g.material("pic", texture=tex), [[0, 0], [1, 0], [1, 1], [0, 1]])
        g.meshes[0]["primitives"] += g.meshes[i]["primitives"]
        g.nodes.pop()
        g.meshes.pop()

    d, _, out = run(tmp_path, build)
    assert len(d["cuboids"]) == 1
    x0, y0, x1, y1 = (int(k) for k in d["uvs"]["a_01"]["north"])
    assert (np.asarray(Image.open(out / "textures/base.png"))[y0:y1, x0:x1] == tex).all()


def test_asymmetry_is_kept_and_symmetry_refused(tmp_path):
    def build(g):
        g.add("spikes", *_join(shapes.box((2, 0.5, 1)), shapes.box((0.25, 1, 0.25), (0.7, 0.75, 0)),
                               shapes.box((0.25, 0.5, 0.25), (-0.7, 0.5, 0))))
    d, man, _ = run(tmp_path, build, defaults={"symmetry": "x"})
    assert any("not mirror symmetric" in w for w in man["warnings"])
    assert covered(d, [[0.7, 1.1, 0]]).all() and not covered(d, [[-0.7, 1.1, 0]]).any()


def test_symmetry_gives_mirrored_cuboids(tmp_path):
    def build(g):
        a = shapes.tube([[0.4, 0, 0], [0.9, 0.5, 0.1], [1.0, 1.2, 0.3]], 0.15)
        m = (a[0] * [-1, 1, 1], a[1][:, ::-1])
        g.add("pair", *_join(shapes.sphere(0.45), a, m))
    d, man, _ = run(tmp_path, build, defaults={"symmetry": "x"})
    b = asset.boxes(d)
    key = lambda c, s: (*np.round(c, 3) + 0.0, *np.round(s, 3))
    left = sorted(key(x.center * [-1, 1, 1], x.size) for x in b)
    assert np.allclose(left, sorted(key(x.center, x.size) for x in b), atol=2e-3)
    assert not any("symmetr" in w for w in man["warnings"])


def _join(*meshes):
    v, f, n = [], [], 0
    for a, b in meshes:
        v.append(a)
        f.append(np.asarray(b) + n)
        n += len(a)
    return np.vstack(v), np.vstack(f)


def test_inside_out_mesh_is_repaired(tmp_path):
    v, f = shapes.sphere(0.5)
    assert signed_volume(v[f]) > 0
    d, man, _ = run(tmp_path, lambda g: g.add("a", v, f[:, ::-1]))
    assert any("inside out" in w for w in man["warnings"]) and covered(d, [[0, 0, 0]]).all()


def test_cutout_and_glow_materials(tmp_path):
    tex = shapes.checker((10, 200, 10), (10, 200, 10), 8, 4)
    tex[2:6, 2:6, 3] = 0

    def build(g):
        v, f, uv = shapes.sheet(1, 1)
        g.add("leaf", v, f, g.material("leaf", texture=tex, alpha="MASK"), uv)
        g.add("lamp", *shapes.box((0.5, 0.5, 0.5), (2, 0, 0)), g.material("lamp", emissive=(1, 0.5, 0)))
    d, man, out = run(tmp_path, build)
    mats = {m["id"]: m for m in d["materials"]}
    by = {c["part"]: mats[c["material"]] for c in d["cuboids"]}
    assert by["leaf"]["alphaMode"] == "cutout" and "emissive" not in by["leaf"]
    assert by["lamp"]["alphaMode"] == "opaque" and by["lamp"]["emissive"] == "textures/emissive.png"
    alpha = np.asarray(Image.open(out / "textures/base.png"))[..., 3]
    assert set(np.unique(alpha)) <= {0, 255}


def test_palette_limits_colours(tmp_path):
    rng = np.random.default_rng(0)
    tex = np.dstack([rng.integers(0, 255, (16, 16, 3)), np.full((16, 16), 255)]).astype(np.uint8)
    v, f, uv = shapes.planar_uv(*shapes.box())
    d, _, out = run(tmp_path, lambda g: g.add("a", v, f, g.material("m", texture=tex), uv),
                    texture={"palette": ["#102030", "#a0b0c0"]})
    img = np.asarray(Image.open(out / "textures/base.png"))
    assert {tuple(int(k) for k in c) for c in img[img[..., 3] > 0][:, :3]} == {(16, 32, 48), (160, 176, 192)}


def test_hidden_faces_are_culled_only_when_fully_covered(tmp_path):
    d, _, _ = run(tmp_path, lambda g: g.add("a", *shapes.sphere(0.5)), defaults={"strategy": "voxel"})
    rects = [r for u in d["uvs"].values() for r in u.values()]
    assert any(r is None for r in rects)
    # removing them must not change any picture: rays from outside never reach a culled face
    from model_factory.bake import FACES, face_quad
    bs = asset.boxes(d)
    for c, b in zip(d["cuboids"], bs):
        for face, (n, *_) in FACES.items():
            if d["uvs"][c["uvRef"]][face] is None:
                q = face_quad(b, face)
                p = q[0] + (np.indices((6, 6)).reshape(2, -1).T + 0.5) / 6 @ np.stack([q[1] - q[0], q[3] - q[0]])
                assert np.any([o.contains(p + b.rot @ n * 1e-3) for o in bs if o is not b], axis=0).all()


def test_same_input_same_bytes(tmp_path):
    shapes.gallery(tmp_path / "g.glb")
    c = {"id": "example:g", "mode": "detailed_cuboid", "defaults": {"resolution": 0.2}, "quality": {"image_size": 128}}
    for n in "ab":
        convert.convert(tmp_path / "g.glb", config.parse(c), tmp_path / n)
    files = sorted(p.relative_to(tmp_path / "a") for p in (tmp_path / "a").rglob("*") if p.is_file())
    assert len(files) > 10
    _, diff, err = filecmp.cmpfiles(tmp_path / "a", tmp_path / "b", files, shallow=False)
    assert not diff and not err


def test_levels_of_detail(tmp_path):
    shapes.gallery(tmp_path / "g.glb")
    c = {"id": "example:g", "mode": "detailed_cuboid", "defaults": {"resolution": 0.1}, "quality": {"image_size": 128},
         "lods": [{"pixels": 100, "detail": 2}, {"pixels": 40, "detail": 4}]}
    out = tmp_path / "a"
    man = convert.convert(tmp_path / "g.glb", config.parse(c), out)
    d = asset.read(out)
    asset.validate(d, out)
    low = [asset.read(out / x["model"]) for x in d["lods"]]
    assert [x["pixels"] for x in d["lods"]] == [100, 40] and len(man["lods"]) == 2
    assert len(d["cuboids"]) > len(low[0]["cuboids"]) > len(low[1]["cuboids"])
    assert all(x["bones"] == d["bones"] and not x["animations"] for x in low)
    # a level with other bones is refused, and levels that are no longer wanted disappear
    low[0]["bones"][0]["translation"][0] += 1
    asset.dump(out / "lod1/model.json", low[0])
    with pytest.raises(ValidationError, match="bones"):
        asset.validate(d, out)
    convert.convert(tmp_path / "g.glb", config.parse({**c, "lods": []}), out, force=True)
    assert not (out / "lod1").exists() and "lods" not in asset.read(out)


@pytest.mark.parametrize("lods", [[{"pixels": 100}], [{"pixels": 40, "detail": 2}, {"pixels": 100, "detail": 4}],
                                  [{"pixels": 100, "detail": 0.5}], "far"])
def test_bad_levels_of_detail(lods):
    with pytest.raises(ConfigError):
        config.parse({"lods": lods})


def test_part_rules_and_editable_config_round_trip(tmp_path):
    def build(g):
        g.add("body", *shapes.box((1, 1, 1)))
        g.add("knob", *shapes.sphere(0.2, (0, 0.7, 0)))
    d, man, out = run(tmp_path, build, parts=[{"id": "top", "match": {"nodes": ["kn*"]}, "resolution": 0.05}])
    assert {c["part"] for c in d["cuboids"]} == {"top", "body"}
    again = convert.convert(tmp_path / "t.glb", config.load(out / "editable/config.yaml"), tmp_path / "again")
    assert {p["id"]: p["cuboids"] for p in again["parts"]} == {p["id"]: p["cuboids"] for p in man["parts"]}


def test_below_threshold_is_reported_not_hidden(tmp_path):
    _, man, _ = run(tmp_path, lambda g: g.add("a", *shapes.sphere(0.5)),
                    quality={"min_view_iou": 0.999, "min_part_iou": 0.999, "refine_steps": 1})
    assert man["status"] == "needs_review" and man["reasons"]
    assert len(man["parts"][0]["history"]) > 1
    assert json.loads((tmp_path / "t/manifest.json").read_text())["status"] == "needs_review"


def test_colour_factor_multiplies_like_gltf(tmp_path):
    tex = shapes.checker((188, 188, 188), (188, 188, 188))
    v, f, uv = shapes.planar_uv(*shapes.box())

    def build(g):
        g.add("a", v, f, g.material("m", texture=tex), uv)
        g.mats[0]["pbrMetallicRoughness"]["baseColorFactor"] = [0.5, 0.5, 0.5, 1]
    _, _, out = run(tmp_path, build)
    img = np.asarray(Image.open(out / "textures/base.png"))
    # 188 is linear 0.5; half of that is linear 0.25, which is sRGB 137
    assert set(np.unique(img[img[..., 3] > 0][:, :3])) == {137}


def test_a_piece_too_small_for_the_grid_does_not_stop_the_rest(tmp_path, monkeypatch):
    look = convert.fit.build_region
    small = lambda whole, tri, *a, **k: None if np.ptp(tri, axis=(0, 1)).max() < 0.1 else look(whole, tri, *a, **k)
    monkeypatch.setattr(convert.fit, "build_region", small)     # as when no point of the grid belongs to the piece
    d, man, _ = run(tmp_path, lambda g: (g.add("body", *shapes.box((1, 1, 1), (0, 0.5, 0))), g.add("chip", *shapes.box((0.05, 0.04, 0.03), (0, 1.5, 0)))))
    chip = [b for b in asset.boxes(d) if b.center[1] > 1.2]
    assert len(chip) == 1 and np.allclose(chip[0].center, [0, 1.5, 0], atol=1e-5) and (chip[0].size >= [0.05, 0.04, 0.03]).all() and chip[0].size.max() < 0.15
    assert covered(d, [[0, 0.5, 0]]).all() and any("bounds stand in" in w for w in man["warnings"])
