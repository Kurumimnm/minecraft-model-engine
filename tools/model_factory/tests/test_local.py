"""Converting on somebody's own computer: Windows, macOS, little or much memory, folders with any name."""
import json
import multiprocessing
import os
import sys

import pytest
import shapes
import yaml
from model_factory import asset, config, convert, errors, machine, make
from model_factory import plan as planner
from model_factory.cli import main

GB = 1 << 30


def test_the_computer_is_described(capsys):
    total, free = machine.memory()
    assert GB < total < 1 << 45 and 0 < free <= total
    assert main(["doctor"]) == 0
    d = json.loads(capsys.readouterr().out)
    assert d["memory_gb"] > 0 and 1 <= d["jobs"] <= d["processors"]


def test_processes_follow_memory_and_processors():
    assert machine.jobs((8 * GB, 2 * GB), 16) == 1
    assert machine.jobs((16 * GB, 10 * GB), 16) == 10
    assert machine.jobs((64 * GB, 50 * GB), 16) == 16
    assert machine.jobs((512 * GB, 500 * GB), 128) == machine.MOST


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    d = tmp_path_factory.mktemp("モデル 置き場")
    shapes.walker(d / "歩く robot.glb")
    man, work = make.make(d / "歩く robot.glb", height=2, jobs=2)
    return d / "歩く robot.glb", man, work


def test_one_step_from_model_to_everything(made):
    path, man, work = made
    assert work.parent == path.parent and man["counts"]["cuboids"] > 5
    for name in ("config.yaml", "parts.png", "asset/model.json", "asset/preview/quality.png", "robot.bbmodel", "pack/pack.mcmeta",
                 "pack/assets/local/model_engine/robot/model.json", "pack/assets/local/model_engine/robot/textures/base.png"):
        assert (work / name).is_file(), name
    assert not (work / "pack/assets/local/model_engine/robot/manifest.json").exists()
    asset.validate(asset.read(work / "asset"), work / "asset")


def test_edited_settings_are_used_and_never_lost(made):
    path, _, work = made
    c = work / "config.yaml"
    before = yaml.safe_load(c.read_text("utf-8"))
    before["id"] = "mine:renamed"
    c.write_text(yaml.safe_dump(before, allow_unicode=True), "utf-8")
    assert make.make(path, "high", jobs=1)[0]["id"] == "mine:renamed"
    make.make(path, redo=True, jobs=1)
    assert yaml.safe_load((work / "config.old1.yaml").read_text("utf-8"))["id"] == "mine:renamed"
    assert yaml.safe_load(c.read_text("utf-8"))["id"] == "local:robot"


def test_an_interrupted_run_can_be_repeated(made, monkeypatch):
    path, _, work = made

    def stop(*a, **k):
        raise KeyboardInterrupt
    with monkeypatch.context() as m:
        m.setattr(convert, "view_metrics", stop)
        with pytest.raises(KeyboardInterrupt):
            make.make(path, jobs=1)
    assert make.make(path, jobs=1)[0]["counts"]["cuboids"] > 5


def test_processes_started_afresh_give_the_same_bytes(made, tmp_path, monkeypatch):
    """Windows and macOS start helpers from nothing instead of copying the running program."""
    path, _, work = made
    cfg = config.load(work / "config.yaml")
    old = multiprocessing.get_start_method()
    out = []
    try:
        for method in ("spawn", old):
            multiprocessing.set_start_method(method, force=True)
            convert.convert(path, cfg, tmp_path / method, True, 2 if method == "spawn" else 1)
            out.append([(tmp_path / method / n).read_bytes() for n in ("model.json", "textures/base.png")])
    finally:
        multiprocessing.set_start_method(old, force=True)
    assert out[0] == out[1]


@pytest.mark.skipif(multiprocessing.get_start_method() != "fork", reason="the fake crash has to be inherited by the helpers")
def test_helpers_that_run_out_of_memory_are_replaced_by_fewer(made, tmp_path, monkeypatch, caplog):
    path, _, work = made
    real, crashed = convert._fit_job, tmp_path / "crashed"
    here = os.getpid()

    def fragile(*a):
        if os.getpid() != here and not crashed.exists():
            crashed.touch()
            os._exit(9)
        return real(*a)
    cfg = config.load(work / "config.yaml")
    convert.convert(path, cfg, tmp_path / "calm", jobs=1)
    monkeypatch.setattr(convert, "_fit_job", fragile)
    convert.convert(path, cfg, tmp_path / "rough", jobs=4)
    assert crashed.exists() and "continuing with 1" in caplog.text
    assert (tmp_path / "calm/model.json").read_bytes() == (tmp_path / "rough/model.json").read_bytes()

    def hopeless(*a):
        os._exit(9)
    monkeypatch.setattr(convert, "_fit_job", hopeless)
    with pytest.raises(errors.ResourceError, match="not enough memory"):
        convert.convert(path, cfg, tmp_path / "never", jobs=4)


def test_higher_quality_plans_finer_parts(tmp_path):
    v, f, _ = shapes.horned()
    v, f, uv = shapes.planar_uv(v, f)
    g = shapes.Glb()
    g.add("thing", v, f, g.material("m"), uv)
    path = g.save(tmp_path / "a.glb")
    plans = []
    for q in config.QUALITY:
        p = convert.Prototype(path, make.fresh(q, 2))
        plans.append(planner.suggest(p, make.fresh(q, 2)))
    for coarse, fine in zip(plans, plans[1:]):
        assert [x["id"] for x in coarse] == [x["id"] for x in fine]
        for a, b in zip(coarse, fine):
            assert b["resolution"] < a["resolution"] and b["max_cuboids"] > a["max_cuboids"]


def test_answers_and_dragged_paths(made, monkeypatch, capsys, tmp_path):
    path, _, work = made
    if sys.platform != "win32":
        assert make._unquote(str(path).replace(" ", "\\ ") + " ") == str(path)
    assert make._unquote(f'"{path}"') == str(path)
    said = iter([str(path), "1"])
    monkeypatch.setattr("builtins.input", lambda *_: next(said))
    assert main(["make", "--ask"]) in (0, 10)
    assert "保存先" in capsys.readouterr().out
    monkeypatch.setattr("builtins.input", lambda *_: "1")
    assert main(["make", "--ask", str(tmp_path / "none.glb")]) == 3
