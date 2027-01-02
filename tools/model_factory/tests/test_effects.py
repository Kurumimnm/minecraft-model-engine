"""Effects from words and files: the same picture as in the game, in time with the clips, and nobody's work lost."""
import copy
import json
import math
import shutil
from pathlib import Path

import numpy as np
import pytest
import yaml
from PIL import Image

from model_factory import animate, asset, cli, effects, machine, performance, vfxview
from model_factory.errors import ConfigError, InputError

from test_motion import doll, save

GOLDEN = json.loads(Path(__file__).with_name("vfx_golden.json").read_text("utf-8"))
SPEC = {"schemaVersion": 1, "effects": [{"id": "puff", "layers": [{"use": "dust"}]}, {"id": "lamp", "layers": [{"use": "glow"}, {"use": "fire"}]}],
        "timelines": [{"id": "go", "clip": "walk", "events": [{"at": "step_*", "effect": "puff", "where": "foot"}, {"effect": "lamp", "socket": "lamp_*"}]}]}


def ry(a):
    return np.array([[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]])


@pytest.fixture(scope="module")
def walker(tmp_path_factory):
    at = tmp_path_factory.mktemp("walker")
    d = doll("four")
    d["sockets"] = [{"id": f"lamp_{s}", "bone": "head", "translation": [x, 0.2, 0], "rotation": [0, 0, 0, 1]} for s, x in (("l", -0.2), ("r", 0.2))]
    save(d, at / "plain")
    animate.add(at / "plain", {"schemaVersion": 1, "clips": [{"id": "walk", "type": "walk"}, {"id": "land", "type": "land"}]}, at / "asset")
    return at / "asset"


@pytest.mark.parametrize("case", GOLDEN, ids=[g["layer"]["type"] + str(i) for i, g in enumerate(GOLDEN)])
def test_the_preview_draws_what_the_game_draws(case):
    """EffectTest.previewOfTheToolCanRely checks the same numbers in Java."""
    times = [i / 60 for i in range(37)]
    way = vfxview.Path(times, [vfxview.Anchor([math.sin(t * 5) * 2, 1 + t, t], ry(t * 2), 1.5) for t in times])
    _, _, quads, uv, colour = vfxview.Effect({"layers": [case["layer"]]}, 12345, 0, None).draw(0.6, way, ry(0.3))[0]
    want = np.array(case["vertices"]).reshape(-1, 4, 5)
    assert np.concatenate([quads - [1, 2, 9], uv], 2) == pytest.approx(want, abs=2e-3)
    argb = np.array([[int(c.rjust(8, "0")[i:i + 2], 16) for i in (2, 4, 6, 0)] for c in case["colours"]])
    assert np.abs(np.round(colour.reshape(-1, 4) * 255) - argb).max() <= 1


@pytest.mark.parametrize("use", effects.KNOWN)
def test_every_ingredient_is_valid_and_can_be_changed(use):
    spare = effects.USELESS.get(use, set())
    told = {k: v for k, v in {"color": "#3366ff", "size": 3, "amount": 2, "speed": 0.5, "direction": [1, 0, 0]}.items() if k not in spare}
    plain, changed = (effects.layers({"id": "x", "layers": [{"use": use, **t}]}) for t in ({}, told))
    for ls in (plain, changed):
        for l in ls:
            if "texture" in l:
                assert l["texture"] in effects.PICTURES
                l["texture"] = "a:b.png"
        performance.check({"schemaVersion": 1, "layers": ls}, "vfx", use)
    assert plain != changed


def test_steps_raise_dust_where_the_feet_are(walker):
    d = asset.read(walker)
    files, summary, notes = effects.build(d, walker, effects.parse(copy.deepcopy(SPEC)))
    line = files["data/test/model_engine/four/go.timeline.json"]
    clip = asset.read_clip(d, walker, "walk")
    assert line["events"][0] == {"tick": 0, "type": "animation", "clip": "walk"}
    assert line["durationTicks"] == round(clip["duration"] * 20)
    steps = [e for e in line["events"] if "puff" in e.get("effect", "")]
    assert sorted(e["tick"] for e in steps) == sorted(min(round(e["time"] * 20), line["durationTicks"] - 1) for e in clip["events"])
    assert {e["socket"] for e in line["events"] if e.get("effect", "").endswith("/lamp")} == {"lamp_l", "lamp_r"}
    for e in steps:
        o = files[f"assets/test/model_engine/four/effects/{e['effect'].rsplit('/', 1)[1]}.vfx.json"]["layers"][0]["offset"]
        side, end = ("left" if e["effect"].endswith("_l") else "right"), ("front" if "front" in e["effect"] else "back")
        assert (o[0] < 0) == (side == "left") and (o[2] < 0) == (end == "front") and abs(o[1]) < 0.15
    assert not any("no timeline plays" in n for n in notes) and "damage" not in json.dumps(line)


def test_effects_follow_the_model(walker, tmp_path):
    effects.make(walker, copy.deepcopy(SPEC), tmp_path / "fx")
    d = asset.read(walker)
    line = json.loads(next((tmp_path / "fx").rglob("*.timeline.json")).read_text("utf-8"))
    s = effects.Scene(d, walker, tmp_path / "fx", line, {"speed": 2.0})
    a, b = s.anchor("lamp_r", 0), s.anchor("lamp_r", 0.5)
    assert b.at[2] - a.at[2] == pytest.approx(-1, abs=0.1) and a.at[0] > 0
    ghost = {"schemaVersion": 1, "layers": [{"type": "afterimage", "duration": 1, "interval": 0.25, "life": 0.4}]}
    s.effects = [(vfxview.Effect(ghost), {"place": "follow"})]
    _, _, quads, _, colour = s.drawn(0.6, np.eye(3))[0]
    assert quads[..., 2].max() > s.soup(0.25).tri[..., 2].max() - 0.02 and len(quads) > 20      # where the model was


def test_words_become_effects(walker):
    text, spec, lost = effects.suggest(walker, "歩くときは足元から小さな土ぼこりが舞い、lamp から青い炎が出る。着地で大きな衝撃波と瓦礫、竜巻。2秒後に lamp_l から紫の稲妻が前方へ5ブロック伸びる")
    assert effects.parse(yaml.safe_load(text)) == spec
    e = {x["id"]: x["layers"] for x in spec["effects"]}
    assert e["dust"] == [{"use": "dust", "size": 0.55}] and e["fire"] == [{"use": "fire", "color": "#4a8cff"}]
    assert e["lightning"] == [{"use": "lightning", "color": "#a45cff", "direction": [0, 0, -1], "length": 5}]
    t = {x["id"]: x for x in spec["timelines"]}
    assert t["walk"]["events"] == [{"effect": "dust", "at": "step_*", "where": "foot"}, {"effect": "fire", "socket": "lamp_*"}]
    assert t["land"]["events"] == [{"effect": "shockwave_debris", "at": "land"}]
    assert t["show"]["events"] == [{"effect": "lightning", "at": 2, "socket": "lamp_l"}]
    assert lost == ["竜巻"] and "NOT in here: 竜巻" in text
    _, spec, lost = effects.suggest(walker, "While walking, purple sparks at every step. A golden beam from lamp_r for 2 seconds.")
    assert [x["id"] for x in spec["timelines"]] == ["walk", "show"] and not lost
    assert spec["effects"][1]["layers"] == [{"use": "beam", "color": "#ffc24a", "seconds": 2}]
    with pytest.raises(InputError, match="no effect was recognised"):
        effects.suggest(walker, "とてもすごい感じ")


@pytest.mark.parametrize("change, words", [
    (lambda s: s["effects"][0]["layers"].append({"use": "laser"}), "effects/0/layers/1"), (lambda s: s["effects"][0].update(color="red"), "effects/0/color"),
    (lambda s: s["effects"].append(s["effects"][0]), "defined twice"), (lambda s: s["effects"][0]["layers"].append({"use": "flash", "speed": 2}), "no meaning"),
    (lambda s: s["timelines"][0]["events"].append({"effect": "nothing"}), "no effect 'nothing'"), (lambda s: s["timelines"][0].update(clip="swim"), "no clip 'swim'"),
    (lambda s: s["timelines"][0]["events"][0].update(at="bark"), "step_"), (lambda s: s["timelines"][0]["events"][1].update(socket="horn"), "lamp_l"),
    (lambda s: s["timelines"][0]["events"][1].update(where="self"), "either socket or where"), (lambda s: s["timelines"][0]["events"][1].update(at=99), "lies outside"),
    (lambda s: s["effects"][0]["layers"].append({"type": "emitter", "duration": 1}), "neither rate nor burst"), (lambda s: s.update(schemaVersion=2), "schemaVersion"),
    (lambda s: s["effects"][0]["layers"].append({"type": "decal", "duration": 1, "texture": "../../x"}), "texture")])
def test_wrong_files_say_what_is_wrong(walker, change, words):
    s = copy.deepcopy(SPEC)
    change(s)
    with pytest.raises(Exception, match=words) as e:
        effects.build(asset.read(walker), walker, effects.parse(s))
    assert isinstance(e.value, ConfigError) or type(e.value).__name__ == "ValidationError"


def test_command_keeps_work_done_by_hand(walker, tmp_path):
    before = {p: p.read_bytes() for p in walker.rglob("*") if p.is_file()}
    file, out = tmp_path / "effects.yaml", tmp_path / "fx"
    assert cli.main(["effect", "suggest", str(walker), "--text", "歩くとき lamp から煙、竜巻", "--out", str(file)]) == 10
    assert cli.main(["effect", "suggest", str(walker), "--out", str(file)]) == 5
    file.write_text(yaml.safe_dump(SPEC), "utf-8")
    assert cli.main(["effect", "make", str(walker), str(file), "--out", str(out)]) == 0
    for p in [*out.rglob("*.vfx.json"), *out.rglob("*.timeline.json")]:
        performance.validate(p)
    assert cli.main(["effect", "make", str(walker), str(file), "--out", str(walker)]) == 5
    mine = next(out.rglob("lamp.vfx.json"))
    d = json.loads(mine.read_text("utf-8"))
    d["fade"] = 3
    mine.write_text(json.dumps(d), "utf-8")
    hand = mine.read_bytes()
    for _ in range(2):
        assert cli.main(["effect", "make", str(walker), str(file), "--out", str(out)]) == 10
        assert mine.read_bytes() == hand
    assert cli.main(["effect", "make", str(walker), str(file), "--out", str(out), "--force"]) == 0
    assert mine.read_bytes() != hand and mine.with_name("lamp.vfx.json.old1").read_bytes() == hand
    less = {**SPEC, "effects": SPEC["effects"][1:], "timelines": [{"id": "go", "seconds": 1, "events": [{"effect": "lamp", "socket": "lamp_l"}]}]}
    file.write_text(yaml.safe_dump(less), "utf-8")
    assert cli.main(["effect", "make", str(walker), str(file), "--out", str(out)]) == 0
    assert {p.name for p in out.rglob("*.vfx.json")} == {"lamp.vfx.json"}
    assert cli.main(["effect", "film", str(walker), str(out), "--out", str(tmp_path / "film"), "--size", "64"]) == 0
    assert Image.open(tmp_path / "film" / "go.gif").n_frames > 10 and (tmp_path / "film" / "effects.mp4").is_file() == bool(shutil.which("ffmpeg"))
    assert {p: p.read_bytes() for p in walker.rglob("*") if p.is_file()} == before


@pytest.mark.skipif(not machine.describe()["can_generate"], reason="needs Blender or the bpy module")
def test_a_design_brings_its_effects(tmp_path):
    from model_factory import generate
    design = {"schemaVersion": 1, "id": "test:lamp", "title": "t", "unit": "pixel", "size": [8, 16, 8], "source": {"analyzer": "manual"}, "mode": "direct_cuboid", "effects": "effects.yaml",
              "materials": {"stone": {"colour": "#888888"}}, "sockets": [{"id": "top", "part": "post", "at": [0, 16, 0]}],
              "parts": [{"id": "post", "role": "structure", "material": "stone", "anchor": "bottom", "shape": {"type": "box", "size": [8, 16, 8]}}]}
    (tmp_path / "design.yaml").write_text(yaml.safe_dump(design), "utf-8")
    (tmp_path / "effects.yaml").write_text("schemaVersion: 1\neffects: [{id: flame, layers: [{use: fire, seconds: 0.5}]}]\n"
                                           "timelines: [{id: burn, seconds: 0.5, events: [{effect: flame, socket: top}]}]\n", "utf-8")
    r = generate.generate(tmp_path / "design.yaml", tmp_path / "out", jobs=1)
    assert r["effects"]["timelines"]["burn"]["events"] == 1 and r["not_included"] == ["animations (name a motion file in the design)"]
    pack = tmp_path / "out" / "pack"
    assert (pack / "data/test/model_engine/lamp/burn.timeline.json").is_file() and (pack / "assets/test/model_engine/lamp/effects/flame.vfx.json").is_file()
    assert (pack / "assets/test/textures/vfx/lamp/flame.png").is_file() and (tmp_path / "out/preview/effects/burn.gif").is_file()
