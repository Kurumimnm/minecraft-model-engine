"""Materials from pictures, kept textures, weather, trim; and cuboids for round shapes."""
import numpy as np
import pytest
from model_factory import asset, generate, paint, primitives
from model_factory import design as ds
from model_factory.bake import FACES
from model_factory.errors import DesignError
from model_factory.geometry import Box


def design(material, shape=None, more=None, **part):
    return {"schemaVersion": 1, "id": "test:t", "unit": "pixel", "size": [8, 8, 8], "mode": "direct_cuboid", "source": {"analyzer": "manual"},
            "materials": {"m": {"colour": "#808080", "pattern": {"type": "none"}, "edges": 0, "occlusion": 0, **material}, **(more or {})},
            "parts": [{"id": "x_r", "material": "m", "at": [0, 4, 0], "shape": shape or {"type": "box", "size": [8, 8, 8]}, **part}]}


MOSS = {"moss": {"colour": "#30c030", "pattern": {"type": "none"}}}


def painted(d, folder=None):
    d = ds.check(d, folder)
    return paint.paint(primitives.expand(d)[0], d)


def green(image):
    a = image[0]
    return (a[..., 1] > a[..., 0] * 1.5)


def test_shades_come_from_the_picture(tmp_path):
    img = np.zeros((40, 60, 4))
    bands = np.array([[90, 30, 20], [130, 45, 30], [170, 60, 40], [210, 80, 50]]) / 255
    img[5:35, 5:45, :3] = np.repeat(bands, 10, 0)[None]
    img[5:35, 45:55, :3] = [0.1, 0.3, 0.9]              # a neighbour that must stay out
    img[5:35, 5:55, 3] = 1
    asset.save_png(tmp_path / "front.png", img)
    d = design({"colour": "#a83c28", "sample": {"image": "front", "region": [0, 0, 1, 1], "shades": 4}})
    d["source"] = {"analyzer": "claude", "images": [{"id": "front", "view": "front", "file": "front.png"}]}
    d["assumptions"] = [{"about": "depth", "decision": "a cube"}]
    got = ds.check(d, tmp_path)["materials"]["m"]["shades"]
    assert got == ["#5a1e14", "#822d1e", "#aa3c28", "#d25032"]
    d["materials"]["m"]["colour"] = "#20e020"
    with pytest.raises(DesignError, match="almost nothing"):
        ds.check(d, tmp_path)
    d["materials"]["m"]["sample"]["image"] = "side"
    with pytest.raises(DesignError, match="unknown image 'side'"):
        ds.check(d, tmp_path)


def test_a_texture_is_used_texel_for_texel(tmp_path):
    rng = np.random.default_rng(4)
    img = np.dstack([rng.integers(0, 256, (8, 8, 3)) / 255, np.ones((8, 8))])
    asset.save_png(tmp_path / "skin.png", img)
    d = design({"texture": {"file": "skin.png"}})
    for face, (rgba, _) in painted(d, tmp_path)[0].items():
        have = {tuple(x) for x in np.round(rgba.reshape(-1, 4) * 255).astype(int)}
        assert rgba.shape == (8, 8, 4) and have == {tuple(x) for x in np.round(img.reshape(-1, 4) * 255).astype(int)}, face

    (tmp_path / "b").mkdir()
    first = generate.scene(ds.check(d, tmp_path), tmp_path / "b")[1]
    img[0, 0, 0] = 1 - img[0, 0, 0]
    asset.save_png(tmp_path / "skin.png", img)
    assert generate.scene(ds.check(d, tmp_path), tmp_path / "b")[1] != first        # a new picture is a new part
    assert "texels" not in ds.plain(ds.check(d, tmp_path))["materials"]["m"]["texture"]
    for bad, why in (("../skin.png", "outside"), ("gone.png", "no file")):
        with pytest.raises(DesignError, match=why):
            painted(design({"texture": {"file": bad}}), tmp_path / "b")


def test_weather_lies_where_it_should():
    def sides(where, amount=0.5, **k):
        return painted(design({"weather": [{"material": "moss", "where": where, "amount": amount}]}, more=MOSS, **k))[0]

    up = sides("up", 0.6)
    assert green(up["up"]).mean() > 0.7 and not green(up["down"]).any()
    assert green(up["north"])[0].any() and not green(up["north"])[-1].any()
    low = sides("bottom", 0.3)
    assert green(low["north"])[-1].all() and not green(low["north"])[0].any() and not green(low["up"]).any()
    assert not any(green(s).any() for s in sides("patches", 0).values()) and all(green(s).all() for s in sides("patches", 1).values())
    rim = green(sides("edges", 1)["up"])
    assert rim[0].all() and not rim[2:-2, 2:-2].any()
    turned = sides("up", 1, rotation=[180, 0, 0])               # up is up in the world, not on the part
    assert green(turned["down"]).all() and not green(turned["up"]).any()
    with pytest.raises(DesignError, match="weather of unknown"):
        painted(design({"weather": [{"material": "snow", "where": "up"}]}))


def test_trim_fits_or_stays_away():
    def side(t, face="north", size=(8, 8, 8), **k):
        return green(painted(design({}, {"type": "box", "size": list(size)}, MOSS, trim=[t], **k))[-1][face])

    border = side({"type": "border", "material": "moss", "inset": 1})
    assert border.sum() == 4 * 5 and not border[0].any() and border[1, 1:7].all()
    assert side({"type": "rivets", "material": "moss", "spacing": 7}).sum() == 4
    bands = side({"type": "bands", "material": "moss", "spacing": 4})
    assert bands.all(1).sum() == 2 and not side({"type": "bands", "material": "moss"}, "up").any()
    assert not side({"type": "border", "material": "moss", "width": 2}, size=(4, 4, 4)).any()
    motif = {"type": "motif", "rows": ["m..", "mm."], "key": {"m": "moss"}, "spacing": 1}
    right = side(motif)
    assert right.sum() == 2 * 3 * 3
    assert (side(motif, mirror=True) == right[:, ::-1]).all()
    for bad, why in (({"type": "border"}, "needs a material"), ({"type": "motif", "rows": ["q"], "key": {"m": "moss"}}, "letter 'q'")):
        with pytest.raises(DesignError, match=why):
            side(bad)


def volume(t):
    return abs(np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6)


def test_round_shapes_as_triangles_and_as_cuboids():
    ball = {"type": "ellipsoid", "size": [8, 6, 4], "detail": 4}
    assert volume(primitives.surface(ball)) == pytest.approx(np.pi / 6 * 8 * 6 * 4, rel=0.03)
    hook = {"type": "extrude", "outline": [[0, 0], [6, 0], [6, 5], [4, 5], [4, 2], [0, 2]], "depth": 2}       # not convex
    assert volume(primitives.surface(hook)) == pytest.approx((6 * 2 + 2 * 3) * 2)
    horn = {"type": "tube", "path": [[0, 0, 0], [0, 4, 0], [3, 8, 0]], "radius": [1, 1, 1], "sides": 32}
    assert volume(primitives.surface(horn)) == pytest.approx(np.pi * 9, rel=0.1)
    d = design({}, ball, direct={"steps": 6, "cross": True})
    d["mode"] = "reference_mesh"
    pieces, soft, *_ = primitives.expand(ds.check(d))
    assert len(pieces) == 18 and not soft
    lo, hi = ds.bounds(pieces, soft)
    assert (hi - lo)[1] == pytest.approx(6 / 16) and (hi - lo)[0] < 8 / 16 + 1e-9
    d["parts"][0]["shape"] = hook
    with pytest.raises(DesignError, match="only for ellipsoid and tube"):
        ds.check(d)


def test_fitted_cuboids_are_painted_like_the_others():
    d = design({"shades": ["#102030", "#8090a0"], "pattern": {"type": "speckle"}}, {"type": "ellipsoid", "size": [8, 8, 8]})
    d["mode"] = "reference_mesh"
    items = [{"part": "x_r", "box": Box(np.array([0, 0.25, 0]), np.array([0.3, 0.2, 0.3]), np.eye(3))},
             {"part": "other", "box": Box(np.array([0, 0.5, 0]), np.array([0.3, 0.2, 0.3]), np.eye(3))}]
    generate.painter(ds.check(d))(items)
    assert "images" not in items[1] and set(items[0]["images"]) == set(FACES)
    seen = {tuple(x) for a, _ in items[0]["images"].values() for x in np.round(a[..., :3].reshape(-1, 3) * 255).astype(int).tolist()}
    assert seen <= {(16, 32, 48), (128, 144, 160)}
