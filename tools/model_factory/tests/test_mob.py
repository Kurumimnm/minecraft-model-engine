"""A model that lives: what is taken from its shape and motions, and what reaches a mod."""
import json
import shutil
from pathlib import Path

import pytest
import yaml

from model_factory import animate, asset, cli, deploy, designer, effects, mob, pipeline, sounds
from model_factory import design as ds
from model_factory.errors import ConfigError
from test_pipeline import mod, result  # noqa: F401  the finished model

ROLLER = Path(__file__).parents[3] / "examples/designs/shell_roller"


@pytest.fixture(scope="module")
def roller():
    d = ds.load(ROLLER / "design.yaml")
    a = designer.body(d)
    spec = animate.read(ROLLER / "motion.yaml")
    spec["hidden"] = sorted(ds.hidden(d))
    clips, infos, _ = animate.bake(a, spec)
    a = asset.hide(a, animate.hidden(a, spec))
    return {**a, "animations": dict.fromkeys(clips), "sockets": []}, clips, infos


def test_the_example_fits_together(roller):
    a, clips, infos = roller
    sounds.plays(sounds.read(ROLLER / "sounds.yaml"), clips)
    lines = effects.timelines(a, clips, effects.read(ROLLER / "effects.yaml"), "x:y/")[0]
    x, made, facts = mob.build(a, clips, mob.read(ROLLER / "mob.yaml"), lines, infos)
    assert x["attacks"][0]["timeline"] == "example:shell_roller/mob/headbutt" and x["weak"] == {"head": 1.5, "body": 0.7} and x["clips"]["death"] == "death"
    hit = {e["type"]: e["tick"] for e in made["mob/headbutt"]["events"]}
    assert hit["damage_window_start"] < 0.45 * 20 < hit["damage_window_end"]           # the moment its motion calls "hit"
    assert x["look"]["bones"] == ["head"] and len(x["legs"]) == 4 and all(l["foot"] for l in x["legs"])
    assert {"run", "curl"} <= set(x["still"]) and not {"walk", "idle"} & set(x["still"])
    assert x["chaseSpeed"] == 5 and facts["can"] == {"look": True, "feet": True}


def test_everything_can_be_left_out_or_told(roller):
    a, clips, infos = roller
    x = mob.build(a, clips, None, None, infos)[0]
    assert [v["timeline"].rsplit("/")[-1] for v in x["attacks"]] == ["headbutt"] and "head" in x["attacks"][0]["parts"]
    told = mob.together({"schemaVersion": 1, "health": 10, "clips": {"run": "walk"}}, {"schemaVersion": 1, "health": 99, "kind": "passive", "look": False, "feet": False, "attacks": [], "clips": {"idle": "bristle"}})
    x = mob.build(a, clips, told, None, infos)[0]
    assert (x["health"], x["kind"], x["attacks"], x["clips"]["idle"], x["clips"]["run"]) == (99, "passive", [], "bristle", "walk") and "look" not in x and "legs" not in x
    # a bone without a box of its own stands for the box it belongs to
    assert mob.build(a, clips, {"schemaVersion": 1, "weak": {"leg_back_lower_l": 2}})[0]["weak"] == {"leg_back_upper_l": 2}


def test_an_attack_shows_the_effects_of_its_motion(roller):
    a, clips, _ = roller
    there = {"bite": {"schemaVersion": 1, "durationTicks": 40, "events": [{"tick": 0, "type": "animation", "clip": "headbutt"}, {"tick": 9, "type": "vfx", "effect": "a:b"}]}}
    t = mob.build(a, clips, None, there)[1]["mob/headbutt"]
    assert t["durationTicks"] == 40 and {"tick": 9, "type": "vfx", "effect": "a:b"} in t["events"]


@pytest.mark.parametrize("bad, word", [({"health": 0}, "health"), ({"attacks": [{"clip": "bite"}]}, "no clip 'bite'"), ({"attacks": [{"clip": "headbutt", "from": 1}]}, "both from and to"),
                                       ({"attacks": [{"clip": "headbutt", "from": 5, "to": 6}]}, "after its end"), ({"weak": {"antler": 2}}, "antler"), ({"clips": {"walk": "swim"}}, "swim"), ({"hp": 3}, "hp")])
def test_mistakes_are_named(roller, bad, word):
    with pytest.raises(ConfigError, match=word):
        mob.build(roller[0], roller[1], {"schemaVersion": 1, **bad})


def test_into_a_mod(result, tmp_path):  # noqa: F811
    work = tmp_path / "work"
    shutil.copytree(result, work)
    f = tmp_path / "mob.yaml"
    f.write_text(mob.text({"name": "光る玉", "health": 33}), "utf-8")
    assert cli.main(["mob", "make", str(work / "asset"), str(f), "--out", str(work)]) == 0
    mod(tmp_path / "mod")
    at = tmp_path / "mod"
    java, res = at / "src/main/java", at / "src/main/resources"
    r = deploy.deploy(work, at)
    assert any("no class was written" in n for n in r["notes"]) == (not any(p.startswith("java/") for p in r["todo"]["new"]))
    (java / "com/example/mine").mkdir(parents=True)
    (java / "com/example/mine/Mine.java").write_text('package com.example.mine;\n@Mod("mymod")\npublic class Mine {}\n', "utf-8")
    r = deploy.deploy(work, at, write=True)
    name = r["id"].split(":")[1]
    c = java / "com/example/mine/mob" / f"{mob.class_name(r['id'])}.java"
    text = c.read_text("utf-8")
    assert f'register(modBus, "{r["id"]}"' in text and '@Mod("mymod")' in text and "package com.example.mine.mob;" in text
    assert json.loads((res / f"data/mymod/model_engine/{name}/mob.json").read_text("utf-8"))["health"] == 33
    assert json.loads((res / f"assets/mymod.{name}/lang/ja_jp.json").read_text("utf-8"))[f"item.mymod.{name}_spawn_egg"] == "光る玉のスポーンエッグ"
    assert (res / f"assets/mymod/textures/item/{name}_spawn_egg.png").read_bytes()[:4] == b"\x89PNG"
    # the class belongs to whoever works on it; the data goes on being updated
    c.write_text(text + "// mine\n", "utf-8")
    mob.attach(work / "asset", {"schemaVersion": 1, "health": 50}, work)
    r = deploy.deploy(work, at, write=True)
    assert c.read_text("utf-8").endswith("// mine\n") and json.loads((res / f"data/mymod/model_engine/{name}/mob.json").read_text("utf-8"))["health"] == 50
    mob.remove(work / "pack", json.loads((work / "asset/model.json").read_text("utf-8"))["id"])
    r = deploy.deploy(work, at, write=True)
    assert c.is_file() and not (res / f"data/mymod/model_engine/{name}/mob.json").exists()


def test_what_a_person_set_goes_to_the_designer_when_they_ask_for_more(tmp_path):
    run = pipeline.Run.__new__(pipeline.Run)
    run.out, run.briefed = tmp_path, True
    (tmp_path / "brief").mkdir()
    (tmp_path / "brief/mob.yaml").write_text(mob.text({"health": 10, "kind": "hostile"}), "utf-8")
    (tmp_path / "mob.yaml").write_text(mob.text({"health": 70}), "utf-8")
    run._fold()
    assert yaml.safe_load((tmp_path / "brief/mob.yaml").read_text("utf-8")) == {"schemaVersion": 1, "health": 70, "kind": "hostile"} and not (tmp_path / "mob.yaml").exists()
