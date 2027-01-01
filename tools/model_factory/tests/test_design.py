"""Designs: what is accepted, what the shapes become, textures, pictures, and the brief for whoever writes a design."""
import copy
import json
import sys
from pathlib import Path

import numpy as np
import pytest
import yaml
from model_factory import analyze, paint, primitives, reference
from model_factory import design as ds
from model_factory.cli import main
from model_factory.errors import DesignError, InputError, OutputError
from model_factory.render import Soup
from PIL import Image

EXAMPLES = Path(__file__).resolve().parents[3] / "examples/designs"


def small(*parts, **more):
    return {"schemaVersion": 1, "id": "test:thing", "unit": "pixel", "size": [16, 16, 16], "mode": "direct_cuboid",
            "materials": {"a": {"colour": "#808890"}, "b": {"colour": "#d0a040", "glow": 1}}, "source": {"analyzer": "manual"},
            "parts": [{"id": f"p{i}", "material": "a", **p} for i, p in enumerate(parts)], **more}


def pieces(shape, **part):
    return primitives.expand(ds.check(small({"shape": shape, **part})))[0]


def volume(ps):
    return sum(p.box.volume for p in ps) * 16 ** 3


def inside(ps, p):
    return any(x.box.contains(np.array([p], float) / 16)[0] for x in ps)


@pytest.mark.parametrize("name", ["crystal_beacon", "lantern_walker"])
def test_the_examples_are_valid_and_have_the_size_they_ask_for(name):
    d = ds.load(EXAMPLES / name / "design.yaml")
    summary, notes = ds.review(d)
    assert notes == [] and summary["cuboids"] > 150 and d["source"]["analyzer"] == "claude"
    assert set(summary["shapes"]) >= {"box", "taper", "pixels", "ring", "stack"}


def test_designs_are_expanded_the_same_every_time():
    d = ds.load(EXAMPLES / "lantern_walker/design.yaml")
    a, b = (primitives.expand(d)[0] for _ in range(2))
    assert all(np.array_equal(x.center, y.center) and np.array_equal(x.rot, y.rot) and x.name == y.name for x, y in zip(a, b))
    pa, pb = (paint.paint(a[:40], d) for _ in range(2))
    assert all(np.array_equal(x[f][0], y[f][0]) for x, y in zip(pa, pb) for f in x)


def test_shapes_become_the_cuboids_they_describe():
    assert volume(pieces({"type": "box", "size": [2, 3, 4]})) == pytest.approx(24)
    t = pieces({"type": "taper", "size": [4, 4], "end": [1, 1], "length": 10, "steps": 5})
    wide = [p.size[0] for p in t]
    assert len(t) == 5 and wide == sorted(wide, reverse=True) and max(p.center[1] + p.size[1] / 2 for p in t) == pytest.approx(10 / 16)
    c = pieces({"type": "column", "size": [3, 3], "length": 10, "segments": 3, "joint": {"size": [4, 4], "height": 1, "material": "b"}})
    assert [p.material for p in c] == ["a", "b", "a", "b", "a"] and sum(p.size[1] for p in c) == pytest.approx(10 / 16)
    s = pieces({"type": "stack", "layers": [{"size": [4, 1, 4]}, {"size": [2, 2, 2], "offset": [1, 0], "turn": 45}]})
    assert s[1].center == pytest.approx(np.array([1, 2, 0]) / 16)
    p = pieces({"type": "plate", "size": [8, 6, 1], "rim": {"width": 1, "depth": 1, "material": "b"}})
    assert len(p) == 5 and volume(p) == pytest.approx(6 * 4 + (2 * 8 + 2 * 4) * 2)
    b = pieces({"type": "branch", "limb": {"length": 4, "size": [1, 1], "children": [{"at": 0.5, "pitch": 90, "length": 3, "size": [1, 1]}]}})
    assert b[1].center == pytest.approx(np.array([1.5, 2, 0]) / 16)


def test_a_curved_plate_keeps_its_width_along_the_arc():
    p = pieces({"type": "plate", "size": [12, 4, 1], "curve": 90, "slats": 6})
    assert len(p) == 6 and sum(x.size[0] for x in p) * 16 == pytest.approx(12, rel=0.12)
    middle = min(x.center[2] for x in p)
    assert middle < p[0].center[2] and middle < p[-1].center[2]       # bulges to the front


def test_hollow_things_are_hollow():
    f = pieces({"type": "frame", "size": [10, 10, 10], "wall": 1, "open": ["up"], "holes": [{"face": "north", "rect": [1, 2, 4, 6]},
                                                                                       {"face": "east", "rect": [3, 3, 7, 7]}]})
    assert not inside(f, [0, 0, 0]) and not inside(f, [0, 4.6, 0]) and inside(f, [0, -4.6, 0])
    # seen from the front, the lower left corner of the north side is at +x
    assert not inside(f, [3, -1, -4.5]) and inside(f, [-3, -1, -4.5]) and not inside(f, [4.5, 0, 0]) and inside(f, [-4.5, 0, 0])
    assert volume(f) == pytest.approx(10 * 10 + 2 * 10 * 9 + 2 * 8 * 9 - 3 * 4 - 4 * 4)
    r = pieces({"type": "ring", "radius": 5, "section": [1, 2], "segments": 8})
    assert len(r) == 8 and not inside(r, [0, 0, 0]) and inside(r, [5, 0, 0.1])
    for row in (r, pieces({"type": "ring", "radius": 5, "section": [1, 2], "segments": 7}),
                pieces({"type": "plate", "size": [9, 4, 1], "curve": 90, "slats": 5})):      # no flickering where they overlap
        tops = [x.size[1] for x in row]
        pairs = zip(tops, tops[1:] + tops[:1]) if len(row) > 5 else zip(tops, tops[1:])
        assert all(abs(a - b) > 1e-3 for a, b in pairs)


def test_ornaments_read_from_the_front():
    p = pieces({"type": "pixels", "rows": ["a..", "aab"], "key": {"a": "a", "b": {"material": "b", "depth": 2}}, "pixel": 1, "depth": 1})
    assert inside(p, [1, 0.5, 0]) and not inside(p, [-1, 0.5, 0])     # the letter on the left is at +x
    gold = next(x for x in p if x.material == "b")
    assert gold.center[0] < 0 and gold.center[2] - gold.size[2] / 2 < -0.5 / 16 - 1e-9        # thicker to the front only


def test_chains_follow_paths_and_bring_bones():
    d = ds.check(small({"shape": {"type": "chain", "size": [1, 2, 1], "links": 6, "bones": True, "path": [[0, 0, 0], [0, 6, 0], [6, 6, 0]]}},
                       bones=[{"id": "root"}]))
    ps, _, bones, _, _ = primitives.expand(d)
    assert [b["id"] for b in bones] == ["root", *(f"p0_{k:02d}" for k in range(1, 7))]
    assert [b["parent"] for b in bones[1:]] == ["root", *(f"p0_{k:02d}" for k in range(1, 6))]
    assert [p.bone for p in ps] == [b["id"] for b in bones[1:]]
    assert ps[-1].center[0] > 4 / 16 and ps[-1].center[1] == pytest.approx(6 / 16)


def test_mirrored_parts_take_children_bones_and_drawings_along():
    d = small({"id": "arm_r", "shape": {"type": "box", "size": [2, 4, 3]}, "at": [6, 8, 1], "rotation": [10, 20, 30], "mirror": True, "bone": "arm_r",
               "paint": [{"face": "east", "rows": ["b.", ".."], "key": {"b": "b"}}]},
              {"id": "hand_r", "parent": "arm_r", "shape": {"type": "box", "size": [1, 1, 1]}, "at": [0, -3, 0]},
              {"id": "badge_r", "parent": "arm_r", "mirror": False, "shape": {"type": "box", "size": [1, 1, 1]}, "at": [0, 3, 0]},
              bones=[{"id": "body"}, {"id": "arm_r", "parent": "body", "pivot": [5, 9, 0], "mirror": True}])
    d = ds.check(d)
    ps, _, bones, _, _ = primitives.expand(d)
    by = {p.part: p for p in ps}
    assert set(by) == {"arm_r", "arm_l", "hand_r", "hand_l", "badge_r"}
    flip = np.array([-1, 1, 1])
    for a, b in (("arm_r", "arm_l"), ("hand_r", "hand_l")):
        assert by[b].center == pytest.approx(by[a].center * flip) and by[b].bone == "arm_l"
        assert by[b].rot == pytest.approx(np.diag(flip) @ by[a].rot @ np.diag(flip)) and np.linalg.det(by[b].rot) > 0
    assert {b["id"]: b["pivot"][0] * 16 for b in bones} == {"body": 0, "arm_r": 5, "arm_l": -5}
    img = {p.part: i for p, i in zip(ps, paint.paint(ps, d))}
    lit = img["arm_r"]["east"][1].any(-1)
    assert lit.sum() == 1 and np.array_equal(img["arm_l"]["west"][1].any(-1), lit[:, ::-1]) and not img["arm_l"]["east"][1].any()


def test_copies_around_an_axis():
    p = pieces({"type": "box", "size": [1, 1, 1]}, at=[5, 0, 0], repeat={"count": 4, "around": 90})
    at = np.round([x.center * 16 for x in p], 6)
    assert {tuple(x) for x in at + 0.0} == {(5, 0, 0), (0, 0, -5), (-5, 0, 0), (0, 0, 5)}


def test_patterns_run_on_across_cuboids():
    d = small({"shape": {"type": "box", "size": [16, 8, 4]}}, materials={"a": {"colour": "#808890", "edges": 0, "occlusion": 0,
              "pattern": {"type": "bricks", "scale": 8, "strength": 1}}})
    whole = paint.paint(primitives.expand(ds.check(d))[0], d := ds.check(d))[0]["north"][0]
    d2 = copy.deepcopy(d)
    d2["parts"][0]["shape"] = {"type": "plate", "size": [16, 8, 4], "slats": 2}
    d2 = ds.check(d2)
    ps = primitives.expand(d2)[0]
    a, b = (x["north"][0] for x in paint.paint(ps, d2))
    assert ps[0].center[0] < 0 and np.array_equal(np.concatenate([b, a], 1), whole)       # +x is on the left


def test_textures_use_only_the_shades_of_the_material():
    shades = ["#101010", "#505050", "#909090", "#f0f0f0"]
    d = ds.check(small({"shape": {"type": "box", "size": [12, 12, 12]}}, materials={"a": {"colour": "#505050", "shades": shades}}))
    got = {tuple(c) for s in paint.paint(primitives.expand(d)[0], d)[0].values() for c in np.round(s[0][..., :3].reshape(-1, 3) * 255).astype(int)}
    assert got <= {(16,) * 3, (80,) * 3, (144,) * 3, (240,) * 3} and len(got) >= 3


@pytest.mark.parametrize("pattern", ["none", "speckle", "brushed", "grain", "bricks", "planks", "scales", "weave", "stripes", "facets", "cracks"])
def test_every_pattern_can_be_drawn(pattern):
    d = ds.check(small({"shape": {"type": "box", "size": [16, 16, 16]}}, materials={"a": {"colour": "#806040", "edges": 0, "occlusion": 0,
                 "pattern": {"type": pattern, "strength": 1, "colour": "#102030"}}}))
    img = paint.paint(primitives.expand(d)[0], d)[0]["north"][0]
    assert img.shape == (16, 16, 4) and (len(np.unique(img.reshape(-1, 4), axis=0)) > 1 or pattern == "none")
    assert paint.tile("a", d)[0].shape == (64, 64, 4)


BOX = {"shape": {"type": "box", "size": [4, 4, 4]}}


@pytest.mark.parametrize("change, message", [
    ({"schemaVersion": 2}, "schemaVersion"),
    ({"id": "Nope"}, "id"),
    ({"size": [1, float("nan"), 1]}, "usable number"),
    ({"surprise": 1}, "surprise"),
    ({"parts": [{"id": "a b", "material": "a", **BOX}]}, "parts/0/id"),
    ({"parts": [{"id": "x", "material": "gone", **BOX}]}, "unknown material 'gone'"),
    ({"parts": [{"id": "socket_plate", "material": "a", **BOX}]}, "cannot start with 'socket_'"),
    ({"parts": [{"id": "x", "material": "a", **BOX}] * 2}, "written twice"),
    ({"parts": [{"id": "x", "material": "a", "parent": "y", **BOX}]}, "unknown parent"),
    ({"parts": [{"id": "x", "material": "a", "parent": "y", **BOX}, {"id": "y", "material": "a", "parent": "x", **BOX}]}, "each other's parent"),
    ({"parts": [{"id": "x", "material": "a", "bone": "b", **BOX}]}, "unknown bone"),
    ({"parts": [{"id": "x", "material": "a", "mirror": True, **BOX}]}, "needs a token"),
    ({"parts": [{"id": "x", "material": "a", "shape": {"type": "blob"}}]}, "unknown shape 'blob'"),
    ({"parts": [{"id": "x", "material": "a", "shape": {"type": "box"}}]}, "size"),
    ({"parts": [{"id": "x", "material": "a", "shape": {"type": "box", "size": [1, 0, 1]}}]}, "size"),
    ({"parts": [{"id": "x", "material": "a", "shape": {"type": "ellipsoid", "size": [1, 1, 1]}}]}, "mesh shape"),
    ({"parts": [{"id": "x", "material": "a", "shape": {"type": "frame", "size": [4, 4, 4], "wall": 2}}]}, "too thick"),
    ({"parts": [{"id": "x", "material": "a", "repeat": {"count": 256, "offset": [1, 0, 0]}, "shape": {"type": "ring", "radius": 9, "section": [1, 1], "segments": 256}}]}, "more than"),
    ({"bones": [{"id": "a", "parent": "b"}, {"id": "b", "parent": "a"}]}, "each other's parent"),
    ({"source": {"analyzer": "claude"}}, "give the text or the images"),
])
def test_broken_designs_are_refused_with_a_reason(change, message):
    with pytest.raises(DesignError, match=message):
        ds.check({**small(BOX), **change})


def seen(evidence, images=("front",), **more):
    src = {"analyzer": "claude", "text": "a red  box", "images": [{"id": v, "view": v} for v in images]}
    return {**small({**BOX, "evidence": evidence}, source=src), **more}


def test_nothing_is_confirmed_that_the_source_cannot_show():
    known = [{"about": "depth", "decision": "as deep as wide"}]
    with pytest.raises(DesignError, match="no picture shows: back, depth"):
        ds.check(seen({}))
    ds.check(seen({"from": ["front"], "confirmed": ["width", "height"]}, assumptions=known))
    with pytest.raises(DesignError, match="depth cannot be confirmed by front"):
        ds.check(seen({"from": ["front"], "confirmed": ["depth"]}, assumptions=known))
    ds.check(seen({"from": ["left"], "confirmed": ["depth"]}, images=("front", "left", "back")))
    with pytest.raises(DesignError, match="confirmed by what"):
        ds.check(seen({"confirmed": ["width"]}, assumptions=known))
    ds.check(seen({"from": ["text"], "confirmed": ["colour"], "quote": "red box"}, assumptions=known))
    with pytest.raises(DesignError, match="quote is not in"):
        ds.check(seen({"from": ["text"], "confirmed": ["colour"], "quote": "blue box"}, assumptions=known))


def test_designs_are_data_and_never_run(tmp_path):
    p = tmp_path / "design.yaml"
    p.write_text("!!python/object/apply:os.system ['touch hacked']\n", "utf-8")
    with pytest.raises(DesignError):
        ds.load(p)
    p.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(DesignError):
        ds.load(p)
    assert main(["design", "check", str(tmp_path / "none.yaml")]) == 4


def picture(path, back=(230, 225, 215), dent=False):
    a = np.full((220, 200, 3), back, np.uint8)
    a[20:200, 60:140] = (60, 90, 160)
    a[20:60, 60:140] = (210, 160, 50)
    if dent:
        a[100:140, 60:90] = back
    Image.fromarray(a).save(path)
    return path


def test_pictures_are_measured(tmp_path):
    m = reference.measure(picture(tmp_path / "a.png"), 18, tmp_path / "ruler.png")
    assert m["box"] == [60, 20, 140, 200] and m["size"] == [8.0, 18] and m["mirror_symmetry"] == 1
    assert len(m["colours"]) == 2 and m["colours"][0]["share"] == pytest.approx(140 / 180, abs=0.01)
    assert (tmp_path / "ruler.png").is_file()
    assert reference.measure(picture(tmp_path / "b.png", dent=True))["mirror_symmetry"] < 0.9
    (tmp_path / "c.png").write_bytes(b"not a picture")
    with pytest.raises(InputError):
        reference.measure(tmp_path / "c.png")


def test_a_model_is_compared_with_its_picture(tmp_path):
    from model_factory.bake import face_quad
    from model_factory.geometry import Box

    def soup(size):
        b = Box(np.zeros(3), np.array(size, float), np.eye(3))
        q = np.array([face_quad(b, f) for f in ("north", "south", "east", "west", "up", "down")])
        return Soup(q[:, [[0, 1, 2], [0, 2, 3]]].reshape(-1, 3, 3), lambda f, _: (np.tile([0.24, 0.35, 0.63, 1], (len(f), 1)), np.zeros((len(f), 3))))

    p = picture(tmp_path / "a.png")
    good, _ = reference.compare(p, soup([8, 18, 5]), "front")
    bad, pic = reference.compare(p, soup([12, 18, 5]), "front")
    assert good["outline_iou"] > 0.97 and good["width_ratio"] == pytest.approx(1, abs=0.02) and good["differs"] == []
    assert bad["outline_iou"] < 0.7 and bad["width_ratio"] == pytest.approx(1.5, abs=0.03) and len(bad["differs"]) == 12
    assert max(c["nearest_delta_e"] for c in good["colours"]) > 20        # the yellow is missing


def test_a_brief_collects_everything_and_protects_designs(tmp_path):
    img, out = picture(tmp_path / "me.png"), tmp_path / "work"
    assert main(["design", "brief", "--out", str(out), "--id", "test:me", "--image", f"front={img}", "--text", "青い柱", "--height", "18"]) == 0
    b = json.loads((out / "brief.json").read_text("utf-8"))
    assert b["source"]["text"] == "青い柱" and b["unseen"] == ["back", "depth"] and b["images"][0]["measured"]["size"] == [8.0, 18]
    assert (out / "source/front.png").read_bytes() == img.read_bytes() and (out / "source/front_ruler.png").is_file()
    with pytest.raises(OutputError):
        analyze.brief(out, "test:me", [(img, "front")])
    with pytest.raises(InputError):
        analyze.brief(tmp_path / "x", "test:me")


def test_another_program_can_do_the_analysis(tmp_path):
    made = small(BOX, assumptions=[{"about": "depth", "decision": "cube"}])
    tool = tmp_path / "tool.py"
    tool.write_text(f"import json,sys\nb=json.load(open(sys.argv[1],encoding='utf-8'))\nd={made!r}\nd['id']=b['id']\nprint(json.dumps(d))\n", "utf-8")
    img = picture(tmp_path / "me.png")
    _, p = analyze.brief(tmp_path / "work", "test:me", [(img, "front")], analyzer="command", program=[sys.executable, str(tool)])
    d = yaml.safe_load(p.read_text("utf-8"))
    assert d["id"] == "test:me" and d["source"]["images"][0]["id"] == "front" and d["source"]["analyzer"] == "manual"
    made["parts"][0]["evidence"] = {"from": ["front"], "confirmed": ["depth"]}         # its claims are checked like any other
    tool.write_text(f"import json\nprint(json.dumps({made!r}))\n", "utf-8")
    with pytest.raises(DesignError, match="cannot be confirmed"):
        analyze.brief(tmp_path / "work2", "test:me", [(img, "front")], analyzer="command", program=[sys.executable, str(tool)])
