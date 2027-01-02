"""The search for a better design: what it finds, what it leaves alone, and where it stops."""
import copy
import json
import time

import numpy as np
import pytest
import yaml
from model_factory import asset, improve, machine, primitives
from model_factory import design as ds
from model_factory.cli import main
from model_factory.errors import OutputError

SEEN = {"from": ["front"], "confirmed": ["x", "y", "width", "height", "colour"], "inferred": ["z", "depth"]}
GOOD = {
    "schemaVersion": 1, "id": "test:sign", "unit": "pixel", "size": [20, 30, 8], "mode": "direct_cuboid",
    "materials": {"wood": {"colour": "#8a5a30", "pattern": {"type": "none"}}, "red": {"colour": "#d03020", "pattern": {"type": "none"}},
                  "gold": {"colour": "#e0b040", "pattern": {"type": "none"}}},
    "source": {"analyzer": "claude", "images": [{"id": "front", "view": "front", "file": "front.png"}]},
    "assumptions": [{"about": "depth", "decision": "thin"}],
    "parts": [{"id": "post", "material": "wood", "shape": {"type": "box", "size": [6, 20, 6]}, "anchor": "bottom", "evidence": SEEN},
              {"id": "board", "material": "red", "shape": {"type": "box", "size": [20, 10, 3]}, "at": [0, 25, 1], "evidence": SEEN},
              {"id": "stud", "material": "gold", "shape": {"type": "box", "size": [2, 2, 1]}, "at": [5, 25, -1], "evidence": SEEN},
              {"id": "arm", "material": "wood", "shape": {"type": "box", "size": [6, 3, 3]}, "at": [5, 9, 2], "evidence": SEEN}]}


def spoil(d):
    d = copy.deepcopy(d)
    p = {x["id"]: x for x in d["parts"]}
    p["board"]["shape"]["size"][0], p["arm"]["at"][1], p["stud"]["at"][0] = 18, 10, 4
    return d


@pytest.fixture
def folder(tmp_path):
    """The picture is drawn from the good design; the design on disk is off."""
    d = GOOD
    img = np.zeros((32 * 8, 24 * 8, 4))
    for p in d["parts"]:                    # front view: +x is on the left
        (x, y, _), (w, h, _) = p.get("at", (0, 0, 0)), p["shape"]["size"]
        y += h / 2 if "anchor" in p else 0
        c = d["materials"][p["material"]]["colour"]
        img[round((31 - y - h / 2) * 8):round((31 - y + h / 2) * 8), round((12 - x - w / 2) * 8):round((12 - x + w / 2) * 8)] = \
            [*(int(c[i:i + 2], 16) / 255 for i in (1, 3, 5)), 1]
    asset.save_png(tmp_path / "front.png", img)
    ds.save(tmp_path / "design.yaml", spoil(d))
    return tmp_path


def start(folder):
    p = folder / "design.yaml"
    d = ds.load(p)
    return improve.Work(yaml.safe_load(p.read_text("utf-8")), d), improve._targets(d, folder)


def search(w, views, seconds=60):
    first = {}
    for step in (1, 1, 0.5, 0.25):
        best, _ = improve.follow(w, views, first, time.monotonic() + seconds, step)
    return best


def test_finds_the_way_back(folder):
    w, views = start(folder)
    looks = {m: improve._lab(x) for m, x in w.d["materials"].items()}
    before = copy.deepcopy(w.raw)
    was = views[0].score(w.d, looks)[0]
    assert search(w, views) > was + 0.03
    p = {x["id"]: x for x in w.raw["parts"]}
    assert p["board"]["shape"]["size"][0] == pytest.approx(20, abs=0.5) and p["arm"]["at"][1] == pytest.approx(9, abs=0.3)
    assert p["stud"]["at"][0] == pytest.approx(5, abs=0.5)
    for a, b in zip(before["parts"], w.raw["parts"]):           # what a front picture cannot show stays
        assert a["shape"]["size"][2] == b["shape"]["size"][2] and a.get("at", [0] * 3)[2] == b.get("at", [0] * 3)[2]
    ds.check(w.raw, folder)


def test_nothing_is_hidden_moved_far_or_changed_without_evidence(folder):
    w, views = start(folder)
    for p in (w.raw, w.d):
        p["parts"][3]["evidence"] = {"inferred": ["x", "y"]}
        p["parts"][1]["at"] = [0, 20, 1]                        # far too low: a nudge must not repair that
    search(w, views)
    p = {x["id"]: x for x in w.raw["parts"]}
    assert p["arm"] == {**GOOD["parts"][3], "at": [5, 10, 2], "evidence": {"inferred": ["x", "y"]}}
    assert abs(p["board"]["at"][1] - 20) <= 1.5
    lab, names = views[0].labels(w.d)
    assert (lab == [n for n, _ in names].index("stud")).sum() > 30
    left = improve.remains(w, views)
    assert left and {x["what"] for x in left} <= {"missing", "extra"} and all(0 <= v <= 1.3 for x in left for v in x["region"])


def test_time_is_limited(folder):
    w, views = start(folder)
    raw = copy.deepcopy(w.raw)
    improve.follow(w, views, {}, time.monotonic() - 1)
    assert w.raw == raw


def test_colours_follow_the_picture_when_they_are_near_it(folder):
    w, views = start(folder)
    for d in (w.raw, w.d):
        d["materials"]["red"] = {**d["materials"]["red"], "colour": "#a04838"}
        d["materials"]["wood"] = {**d["materials"]["wood"], "colour": "#3050f0"}
    r = {x["material"]: x for x in improve.recolour(w, views)}
    assert w.raw["materials"]["red"]["colour"] == "#d03020" and "to" in r["red"]
    assert w.raw["materials"]["wood"]["colour"] == "#3050f0" and "open" in r["wood"]      # not the same thing at all: ask


def test_flicker_is_found_and_removed():
    d = copy.deepcopy(GOOD)
    d["source"] = {"analyzer": "manual"}
    del d["assumptions"]
    for p in d["parts"]:
        del p["evidence"]
    d["parts"] = [d["parts"][0], {"id": "ledge", "material": "red", "shape": {"type": "box", "size": [3, 2, 9]}, "at": [1.5, 6, 0]}]
    w = improve.Work(d, ds.check(d))
    assert [x[:2] for x in improve.flicker(primitives.expand(w.d)[0])] == [(0, 1)]        # both end at x = 3
    done, left = improve.unflicker(w, 1 / 16)
    assert [x["part"] for x in done] == ["ledge"] and not left and not improve.flicker(primitives.expand(w.d)[0])
    assert abs(w.raw["parts"][1]["at"][0] - 1.5) < 0.1


def test_foreign_folders_are_refused(folder):
    (folder / "improved").mkdir()
    (folder / "improved/mine.txt").write_text("x")
    with pytest.raises(OutputError, match="not made by improve"):
        improve.improve(folder / "design.yaml", folder / "improved")


@pytest.mark.skipif(not machine.describe()["can_generate"], reason="needs Blender or the bpy module")
def test_the_whole_loop(folder):
    given = (folder / "design.yaml").read_bytes()
    code = main(["improve", str(folder / "design.yaml"), "--rounds", "3", "--jobs", "1"])
    r = json.loads((folder / "improved/report.json").read_text("utf-8"))
    assert code in (0, 10) and r["status"] == "improved" and len(r["rounds"]) <= 3
    assert r["after"]["outline_iou"] > r["before"]["outline_iou"] + 0.03
    assert (folder / "design.yaml").read_bytes() == given and ds.load(folder / "design.improved.yaml")
    assert {c["part"] for c in r["changes"]} <= {"post", "board", "stud", "arm"} and (folder / "improved/before_after.png").is_file()
    (folder / "design.improved.yaml").write_text("# mine\n" + (folder / "design.improved.yaml").read_text("utf-8"), "utf-8")
    improve.improve(folder / "design.yaml", folder / "improved", rounds=1, jobs=1)
    assert (folder / "design.improved.old1.yaml").read_text("utf-8").startswith("# mine")     # a version with hand work is kept
