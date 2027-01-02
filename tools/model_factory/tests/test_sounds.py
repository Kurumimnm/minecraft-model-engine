"""Sounds worked out from a description."""
import io
import json

import numpy as np
import pytest

from model_factory import cli, sounds
from model_factory.errors import ConfigError
from tests.test_pipeline import everything, mod, result  # noqa: F401  the finished model


def one(*layers, **more):
    return {"id": "x", "seconds": 1, "layers": list(layers), **more}


def middle(x):
    return sounds.measure(x)["middle_hz"]


@pytest.mark.parametrize("use", list(sounds.KINDS))
def test_every_kind_can_be_heard_and_is_the_same_again(use):
    x = sounds.take(one({"use": use}))
    assert len(x) == sounds.RATE and 0.9 < np.abs(x).max() <= 0.93 and abs(x[-1]) < 0.01 and abs(x[0]) < 0.05
    assert np.array_equal(x, sounds.take(one({"use": use}))) and not np.array_equal(x, sounds.take(one({"use": use}), 1))


def test_words_mean_what_they_say():
    """Nobody hears it here; the numbers have to move the right way."""
    v = {"use": "voice", "pitch": 200, "rough": 0, "breath": 0}
    assert middle(sounds.take(one({**v, "size": 5}))) < middle(sounds.take(one({**v, "size": 0.5})))
    assert middle(sounds.take(one({"use": "hit", "material": "dirt"}))) < middle(sounds.take(one({"use": "hit", "material": "glass"})))
    x = sounds.take(one({"use": "tone", "pitch": 300, "to": 1200}))
    assert middle(x[:9000]) < 450 and middle(x[-9000:]) > 850
    assert sounds.measure(sounds.take(one({"use": "hit"}, {"use": "chime", "at": 0.5, "volume": 2})))["loudest_at"] >= 0.5
    quiet = sounds.take(one({"use": "noise"}, volume=0.25))
    assert np.abs(quiet).max() == pytest.approx(0.23, abs=0.01)


def test_the_mouth_that_yaml_takes_for_a_yes():
    import yaml
    d = sounds.parse(yaml.safe_load("{schemaVersion: 1, sounds: [{id: x, seconds: 1, layers: [{use: voice, mouth: on}]}]}"))
    assert d["sounds"][0]["layers"][0]["mouth"] == "on"


def test_mistakes_are_named():
    good = {"schemaVersion": 1, "sounds": [one({"use": "hit"})]}
    for bad, word in (({"plays": [{"clip": "walk", "sound": "y"}]}, "'y'"), ({"voice": {"hurt": "y"}}, "'y'"), ({"sounds": [one({"use": "hit", "at": 2})]}, "after the end"),
                      ({"sounds": [one({"use": "noise", "low": 5000})]}, "low"), ({"sounds": [one({"use": "flute"})]}, "flute"), ({"sounds": [one({"use": "hit"})] * 2}, "twice")):
        with pytest.raises(ConfigError, match=word):
            sounds.parse({**good, **bad})
    clip = {"duration": 1, "loop": True, "events": [{"name": "step_a", "time": .25}, {"name": "step_b", "time": .75}]}
    spec = sounds.parse({**good, "plays": [{"clip": "walk", "at": "step_*", "sound": "x", "delay": .1}]})
    assert [p["time"] for p in sounds.plays(spec, {"walk": clip})["walk"]] == [.35, .85]
    with pytest.raises(ConfigError, match="walk"):
        sounds.plays(spec, {})
    with pytest.raises(ConfigError, match="step_a"):
        sounds.plays(sounds.parse({**good, "plays": [{"clip": "walk", "at": "jump", "sound": "x"}]}), {"walk": clip})


def test_they_go_into_the_pack_and_into_a_mod(result, tmp_path):  # noqa: F811
    import shutil

    import soundfile
    work, m = tmp_path / "work", mod(tmp_path / "mod")
    shutil.copytree(result, work)
    f = tmp_path / "sounds.yaml"
    f.write_text(json.dumps({"schemaVersion": 1, "sounds": [{**one({"use": "hit"}), "variants": 2}], "voice": {"hurt": "x"}}), "utf-8")
    assert cli.main(["sound", "make", str(work / "asset"), str(f), "--out", str(work)]) == 0
    assert (work / "sounds/x_2.wav").is_file() and (work / "sounds/x.png").is_file()
    with soundfile.SoundFile(io.BytesIO((work / "pack/assets/local.orb/sounds/x_1.ogg").read_bytes())) as s:
        assert (s.format, s.subtype, s.channels) == ("OGG", "VORBIS", 1)
        assert np.abs(s.read()).max() > 0.5
    assert cli.main(["deploy", str(work), str(m), "--write"]) == 0
    res = m / "src/main/resources"
    index = json.loads((res / "assets/mymod.orb/sounds.json").read_text("utf-8"))
    for s in index["x"]["sounds"]:
        space, name = s["name"].split(":")
        assert (res / "assets" / space / "sounds" / f"{name}.ogg").is_file()
    for side in ("assets", "data"):
        assert json.loads((res / side / "mymod/model_engine/orb/sounds.json").read_text("utf-8"))["voice"] == {"hurt": {"sound": "mymod.orb:x", "range": 16}}
    assert not any("local" in p for p in everything(res))
    sounds.remove(work / "pack", "local:orb")
    assert not any("sounds" in p for p in everything(work / "pack"))
