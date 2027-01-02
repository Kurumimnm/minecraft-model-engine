"""Where a model can be hit: boxes that follow its parts."""
import json

import numpy as np
import pytest

from model_factory import cli, hitbox
from tests.test_pipeline import everything, mod, result  # noqa: F401  the finished model

UP = [0.0, 0.0, 0.0, 1.0]


def body(bones, cuboids):
    """bones: {name: (parent, place, scale)}; cuboids: [(bone, size, center)]."""
    return {"id": "local:thing", "meshes": [], "animations": {},
            "bones": [{"id": n, "parent": p, "translation": list(t), "rotation": UP, "scale": [s] * 3} for n, (p, t, s) in bones.items()],
            "cuboids": [{"bone": b, "size": list(s), "center": list(c), "rotation": UP} for b, s, c in cuboids]}


def clip(duration=1.0, **tracks):
    """tracks: bone=(path, [(time, value)])."""
    return {"duration": duration, "loop": False, "tracks": [
        {"bone": b, "channel": p, "interpolation": "linear", "times": [t for t, _ in keys], "values": [list(v) for _, v in keys]} for b, (p, keys) in tracks.items()]}


def box(x, part, row):
    k = x["parts"].index(part)
    return np.array(row[6 * k:6 * k + 3]), np.array(row[6 * k + 3:6 * k + 6])


THING = body({"trunk": (None, (0, 1, 0), 1), "arm": ("trunk", (0.5, 0.5, 0), 1)},
             [("trunk", (1.4, 2, 1.4), (0, 0, 0)), ("arm", (.6, .4, .4), (.5, 0, 0))])


def test_boxes_follow_the_parts():
    x = hitbox.make(THING, {"wave": clip(arm=("translation", [(0, (.5, .5, 0)), (1, (.5, 1.5, 0))])), "still": clip(arm=("translation", [(0, (.5, .5, 0)), (1, (.5, .5, 0))]))})
    assert set(x["parts"]) == {"trunk", "arm"}
    lo, hi = box(x, "trunk", x["rest"])
    assert np.allclose(lo, (-.7, 0, -.7)) and np.allclose(hi, (.7, 2, .7))
    lo, hi = box(x, "arm", x["rest"])
    assert np.allclose(lo, (.7, 1.3, -.2)) and np.allclose(hi, (1.3, 1.7, .2))
    frames = x["clips"]["wave"]["frames"]
    assert len(frames) == 11 and frames[0] == x["rest"] and len(x["clips"]["still"]["frames"]) == 1
    assert np.allclose(box(x, "arm", frames[-1])[0], (.7, 2.3, -.2))
    assert np.allclose(box(x, "trunk", frames[-1])[0], (-.7, 0, -.7))


def test_another_form_can_be_hit_only_while_it_is_shown():
    d = body({"root": (None, (0, 0, 0), 1), "trunk": ("root", (0, 1, 0), 1), "ball": ("root", (0, .5, 0), 0.001)},
             [("trunk", (1, 2, 1), (0, 0, 0)), ("ball", (1, 1, 1), (0, 0, 0))])
    change = clip(trunk=("scale", [(0, (1, 1, 1)), (1, (.001,) * 3)]), ball=("scale", [(0, (.001,) * 3), (1, (1, 1, 1))]))
    x = hitbox.make(d, {"roll": change})
    last = x["clips"]["roll"]["frames"][-1]
    for row, there, gone in ((x["rest"], "trunk", "ball"), (last, "ball", "trunk")):
        assert np.ptp(box(x, there, row), axis=0).min() > 0.9 and np.ptp(box(x, gone, row), axis=0).max() < 0.01


def test_width_is_that_of_the_trunk_and_long_parts_are_cut():
    d = body({"trunk": (None, (0, 1, 0), 1), "wing_l": ("trunk", (-.5, 0, 0), 1), "wing_r": ("trunk", (.5, 0, 0), 1)},
             [("trunk", (1, 2, 1), (0, 0, 0)), ("wing_l", (4, .1, .6), (-2, 0, 0)), ("wing_r", (4, .1, .6), (2, 0, 0))])
    x = hitbox.make(d, {})
    assert x["size"][0] < 1.5 and x["size"][1] == 2.0
    assert sum(p.startswith("wing_l") for p in x["parts"]) > 1


def test_never_more_boxes_than_the_game_takes():
    n = 60
    d = body({f"b{i}": (None if not i else f"b{i - 1}", (0, 0, 0) if not i else (1, .3 * (-1) ** i, 0), 1) for i in range(n)}, [(f"b{i}", (.9, .9, .9), (0, 0, 0)) for i in range(n)])
    x = hitbox.make(d, {})
    assert len(x["parts"]) == len(set(x["parts"])) <= hitbox.MOST and len(x["rest"]) == 6 * len(x["parts"])
    lo = min(box(x, p, x["rest"])[0][0] for p in x["parts"])
    hi = max(box(x, p, x["rest"])[1][0] for p in x["parts"])
    assert lo == pytest.approx(-.45, abs=.01) and hi == pytest.approx(n - 1 + .45, abs=.01)        # and nothing is left out


def test_a_pack_has_them_for_both_sides(result):  # noqa: F811
    a, b = (result / "pack" / side / "local/model_engine/orb/hitbox.json" for side in ("assets", "data"))
    assert a.read_bytes() == b.read_bytes() and json.loads(a.read_text("utf-8"))["model"] == "local:orb"


def test_a_model_made_before_gets_them_when_deployed(result, tmp_path, capsys):  # noqa: F811
    import shutil
    old, m = tmp_path / "old", mod(tmp_path / "mod")
    shutil.copytree(result, old)
    for p in old.rglob("hitbox.json"):
        p.unlink()
    before = everything(m), everything(old)
    assert cli.main(["deploy", str(old), str(m)]) == 0 and "hitbox.json" in capsys.readouterr().out
    assert (everything(m), everything(old)) == before                       # the plan writes nothing
    assert cli.main(["deploy", str(old), str(m), "--write"]) == 0
    for side in ("assets", "data"):
        assert json.loads((m / "src/main/resources" / side / "mymod/model_engine/orb/hitbox.json").read_text("utf-8"))["model"] == "mymod:orb"
