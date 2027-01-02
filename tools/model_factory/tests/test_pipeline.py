"""One command for everything: it stops where a person is needed, goes on where it stopped, and leaves other people's files alone."""
import json
import shutil
import sys
from pathlib import Path

import pytest
import yaml

import shapes
from model_factory import asset, cli, deploy, machine, pipeline
from model_factory.errors import InputError, OutputError

from test_motion import doll, save

EXAMPLE = Path(__file__).resolve().parents[3] / "examples/mymod"
blender = pytest.mark.skipif(not machine.describe()["can_generate"], reason="needs Blender or the bpy module")


def mod(at, ident="mymod", neo="26.3.0.100", engine=True, templates=False):
    f = at / "src/main" / ("templates" if templates else "resources") / "META-INF/neoforge.mods.toml"
    f.parent.mkdir(parents=True)
    f.write_text('[[mods]]\nmodId="%s"\n' % ("${mod_id}" if templates else ident) + (f'[[dependencies.{"x" if templates else ident}]]\nmodId="model_engine"\n' if engine else ""), "utf-8")
    (at / "build.gradle").write_text("neoForge {\n    version = '%s'\n}\n" % neo, "utf-8")
    (at / "gradle.properties").write_text(f"mod_id={ident}\nmod_version=1.0.0\n", "utf-8")
    return at


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    """What generate leaves behind, made small: one model, one effect, one timeline."""
    from model_factory import effects, make
    at = tmp_path_factory.mktemp("result")
    d = doll("orb")
    d["id"] = "local:orb"
    d["sockets"] = [{"id": "top", "bone": "orb", "translation": [0, 0.3, 0], "rotation": [0, 0, 0, 1]}]
    save(d, at / "asset")
    make._pack(at / "pack", at / "asset", d)
    effects.attach(at / "asset", effects.parse({"schemaVersion": 1, "effects": [{"id": "lamp", "layers": [{"use": "glow"}]}],
                                                "timelines": [{"id": "show", "seconds": 1, "events": [{"effect": "lamp", "socket": "top"}]}]}), at, films=False)
    return at


def everything(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def test_the_plan_comes_first_and_ids_follow_the_mod(result, tmp_path, capsys):
    m = mod(tmp_path / "mod")
    before = everything(m)
    assert cli.main(["deploy", str(result), str(m)]) == 0 and cli.main(["deploy", str(result), str(m), "--write", "--dry-run"]) == 0
    assert everything(m) == before and not (result / "deploy.json").exists()
    capsys.readouterr()
    assert cli.main(["deploy", str(result), str(m), "--write"]) == 0
    r = json.loads(capsys.readouterr().out)
    assert r["id"] == "mymod:orb" and not r["notes"] and "mymod" in r["use"]["timelines"][0]
    res = m / "src/main/resources"
    root = res / "assets/mymod/model_engine/orb"
    d = asset.read(root)
    asset.validate(d, root)
    assert d["id"] == "mymod:orb"
    fx = json.loads((root / "effects/lamp.vfx.json").read_text("utf-8"))
    line = json.loads((res / "data/mymod/model_engine/orb/show.timeline.json").read_text("utf-8"))
    assert line["events"][0]["effect"] == fx["id"] == "mymod:orb/effects/lamp"
    space, rel = fx["layers"][0]["texture"].split(":")
    assert (res / "assets" / space / rel).is_file()
    assert "local" not in "".join(p.read_text("utf-8") for p in res.rglob("*.json"))
    assert {k: v for k, v in everything(m).items() if k in before} == before
    assert cli.main(["deploy", str(result), str(m), "--write", "--name", "mymod:big/lamp"]) == 0
    assert (res / "assets/mymod/model_engine/big/lamp/model.json").is_file()


def test_files_of_others_are_never_replaced(result, tmp_path):
    here = tmp_path / "result"
    shutil.copytree(result, here, ignore=shutil.ignore_patterns("deploy.json"))
    m = mod(tmp_path / "mod")
    theirs = m / "src/main/resources/assets/mymod/model_engine/orb/model.json"
    theirs.parent.mkdir(parents=True)
    theirs.write_text("{}", "utf-8")
    before = everything(m)
    assert cli.main(["deploy", str(here), str(m)]) == 5 and cli.main(["deploy", str(here), str(m), "--write"]) == 5
    assert everything(m) == before                          # not even the files without a conflict
    r = deploy.deploy(here, m, write=True, force=True)
    assert (Path(r["backup"]) / "assets/mymod/model_engine/orb/model.json").read_text("utf-8") == "{}"
    assert deploy.deploy(here, m)["todo"]["same"] and not deploy.deploy(here, m)["todo"]["new"]
    # a new version replaces our own files, but not the one that was changed in the project since then
    vfx = theirs.parent / "effects/lamp.vfx.json"
    for p in (here / "pack").rglob("lamp.vfx.json"):
        p.write_text(json.dumps({**json.loads(p.read_text("utf-8")), "fade": 1}), "utf-8")
    assert len(deploy.deploy(here, m)["todo"]["update"]) == 1
    vfx.write_text(vfx.read_text("utf-8") + "\n", "utf-8")
    with pytest.raises(OutputError, match="Nothing was written"):
        deploy.deploy(here, m, write=True)
    # files that are not needed any more go, unless somebody changed them
    for p in (here / "pack").rglob("*.vfx.json"):
        p.unlink()
    shutil.rmtree(here / "pack/data")
    r = deploy.deploy(here, m, write=True)
    assert any("show.timeline" in x for x in r["todo"]["remove"]) and any("lamp.vfx" in x for x in r["todo"]["left"])
    assert vfx.is_file() and not list((m / "src/main/resources").rglob("*.timeline.json"))


def test_projects_are_looked_at(result, tmp_path):
    p = deploy.project(EXAMPLE)
    assert p["mods"] == ["mymod"] and p["neoforge"] == "26.3.0.100" and not p["notes"]
    p = deploy.project(mod(tmp_path / "a", "other_mod", "21.1.77", engine=False, templates=True))
    assert p["mods"] == ["other_mod"] and "depend" in p["notes"][0] and "21.1.77" in p["notes"][1]
    (tmp_path / "multi").mkdir()
    mod(tmp_path / "multi" / "sub")
    with pytest.raises(InputError, match="Did you mean sub"):
        deploy.project(tmp_path / "multi")
    with pytest.raises(InputError, match="is called"):
        deploy.deploy(result, EXAMPLE, "mymod:../x")
    with pytest.raises(InputError, match="holds no pack"):
        deploy.deploy(tmp_path, EXAMPLE)
    if hasattr(Path, "symlink_to") and machine.platform.system() != "Windows":
        m = mod(tmp_path / "b")
        (tmp_path / "away").mkdir()
        (m / "src/main/resources/assets").symlink_to(tmp_path / "away")
        with pytest.raises(OutputError, match="out of the project"):
            deploy.deploy(result, m, write=True)
        assert not any((tmp_path / "away").iterdir())


def test_model_to_mod_in_one_command(tmp_path, monkeypatch):
    src = shapes.body_file(tmp_path / "walker.glb", "upright", 0)
    m, out = mod(tmp_path / "mod"), tmp_path / "out"
    start = ["pipeline", str(src), "--out", str(out), "--height", "2", "--style", "trace", "--forward=-z", "--jobs", "1", "--project", str(m), "--effects", "着地で衝撃波"]
    state = lambda: json.loads((out / "pipeline.json").read_text("utf-8"))["steps"]
    from model_factory import effects
    real = effects.attach
    monkeypatch.setattr(effects, "film", lambda *a, **k: ["film"])
    monkeypatch.setattr(effects, "attach", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    assert cli.main(start) == 1 and state()["effect"] == {"status": "failed", "error": "disk full"}
    done = state()["convert"]["at"]
    monkeypatch.setattr(effects, "attach", real)
    on = ["pipeline", "--out", str(out), "--jobs", "1"]
    assert cli.main(on) == 10                                 # goes on with the failed step, and waits before it writes
    assert state()["convert"]["at"] == done and state()["deploy"]["status"] == "waiting"
    assert not (m / "src/main/resources/assets").exists()
    assert cli.main([*on, "--write"]) == 0 and cli.main(on) == 0
    res = m / "src/main/resources"
    assert (res / "data/mymod/model_engine/walker/land.timeline.json").is_file()
    # edits by hand, in the effect file and in Blockbench, arrive in the mod as well
    y = out / "effects.yaml"
    y.write_text(y.read_text("utf-8").replace("shockwave\"}", "shockwave\", \"size\": 2}"), "utf-8")
    bb = next((out / "model").glob("*.bbmodel"))
    b = json.loads(bb.read_text("utf-8"))
    cube = b["elements"][0]
    cube["from"][1] += 1
    cube["to"][1] += 1
    bb.write_text(json.dumps(b), "utf-8")
    was = (res / "assets/mymod/model_engine/walker/model.json").read_bytes()
    assert cli.main([*on, "--write"]) in (0, 10)
    assert state()["convert"]["at"] != done and (out / "model/edited").is_dir()
    now = {c["id"]: c for c in asset.read(res / "assets/mymod/model_engine/walker")["cuboids"]}[cube["name"]]
    old = {c["id"]: c for c in json.loads(was)["cuboids"]}[cube["name"]]
    assert now["center"][1] == pytest.approx(old["center"][1] + 1 / 16, abs=1e-4)
    assert json.loads((res / "assets/mymod/model_engine/walker/effects/shockwave.vfx.json").read_text("utf-8"))["layers"][0]["radius"]["keys"][-1][1] == pytest.approx(6)


@blender
def test_words_to_model_with_a_pause_for_the_design(tmp_path):
    out = tmp_path / "out"
    assert cli.main(["pipeline", "--out", str(out), "--text", "石の柱。上が光る", "--id", "test:post", "--effects", "光の粒", "--jobs", "1"]) == 10
    s = json.loads((out / "pipeline.json").read_text("utf-8"))["steps"]
    assert s["brief"]["status"] == "done" and s["design"]["status"] == "waiting" and "design.yaml" in s["design"]["for"]
    source = json.loads((out / "brief/brief.json").read_text("utf-8"))["source"]
    design = {"schemaVersion": 1, "id": "test:post", "title": "t", "unit": "pixel", "size": [8, 20, 8], "source": source, "mode": "direct_cuboid",
              "materials": {"stone": {"colour": "#888888"}, "lamp": {"colour": "#ffcc66", "glow": 1}},
              "parts": [{"id": "post", "role": "structure", "material": "stone", "anchor": "bottom", "shape": {"type": "box", "size": [8, 16, 8]}},
                        {"id": "light", "role": "detail", "material": "lamp", "at": [0, 18, 0], "shape": {"type": "box", "size": [4, 4, 4]}}]}
    f = out / "brief/design.yaml"
    f.write_text(yaml.safe_dump({**design, "size": "big"}), "utf-8")
    assert cli.main(["pipeline", "--out", str(out), "--jobs", "1"]) == 4      # a broken design is refused, the folder stays usable
    f.write_text(yaml.safe_dump(design, allow_unicode=True), "utf-8")
    code = cli.main(["pipeline", "--out", str(out), "--jobs", "1"])
    s = json.loads((out / "pipeline.json").read_text("utf-8"))
    assert code == (10 if s["review"] else 0) and all(x["status"] == "done" for x in s["steps"].values()) and s["steps"]["rig"]["bones"] >= 1
    assert (out / "model/pack/data/test/model_engine/post/show.timeline.json").is_file() and (out / "model/post.bbmodel").is_file()
    at = {n: x["at"] for n, x in s["steps"].items()}
    cli.main(["pipeline", "--out", str(out), "--jobs", "1"])
    assert {n: x["at"] for n, x in json.loads((out / "pipeline.json").read_text("utf-8"))["steps"].items()} == at


def test_wrong_input_is_refused(tmp_path):
    (tmp_path / "full").mkdir()
    (tmp_path / "full/a.txt").write_text("mine", "utf-8")
    (tmp_path / "m.glb").write_bytes(b"x")
    (tmp_path / "n.obj").write_bytes(b"x")
    (tmp_path / "p.png").write_bytes(b"x")
    o = str(tmp_path / "o")
    assert cli.main(["pipeline", "--out", str(tmp_path / "full"), "--text", "x"]) == 5
    assert cli.main(["pipeline", "--out", o]) == 3
    assert cli.main(["pipeline", str(tmp_path / "m.glb"), str(tmp_path / "n.obj"), "--out", o]) == 3
    assert cli.main(["pipeline", str(tmp_path / "m.glb"), str(tmp_path / "p.png"), "--out", o]) == 3
    assert cli.main(["pipeline", str(tmp_path / "full/a.txt"), "--out", o]) == 3
    assert cli.main(["pipeline", str(tmp_path / "missing.png"), "--out", o]) == 3
    assert not Path(o).exists()
    assert cli.main(["pipeline", str(tmp_path / "m.glb"), "--out", o]) == 3         # not a real model
    assert json.loads((Path(o) / "pipeline.json").read_text("utf-8"))["steps"]["brief"]["status"] == "failed"
    assert cli.main(["pipeline", "--out", o, "--until", "nothing"]) == 3


def test_a_folder_from_somebody_else_starts_no_program(tmp_path):
    out, mark = tmp_path / "work", tmp_path / "ran"
    out.mkdir()
    tool = tmp_path / "my tools" / "look.py"                # a space in the path has to work on every system
    tool.parent.mkdir()
    tool.write_text("import pathlib, sys\nassert pathlib.Path(sys.argv[1]).name == 'brief.json'\npathlib.Path(__file__).parents[1].joinpath('ran').touch()\n", "utf-8")
    told = {"analyzer": "command", "command": f'"{sys.executable}" "{tool}"', "text": "a stone lamp"}
    (out / "pipeline.json").write_text(json.dumps({"tool": pipeline.TOOL, "version": 1, "options": told, "kind": "brief", "input": [], "steps": {}}), "utf-8")
    assert pipeline.Run(out, [], {}).run() == InputError.exit_code
    after = json.loads((out / "pipeline.json").read_text("utf-8"))
    assert not mark.exists() and "--command" in after["steps"]["brief"]["error"] and "command" not in after["options"]
    pipeline.Run(out, [], {"command": told["command"]}).run("brief")
    assert mark.exists()                                    # the same command does run when the person gives it


def test_a_model_is_a_reference_unless_told_otherwise(tmp_path):
    src, out = shapes.body_file(tmp_path / "walker.glb", "upright", 0), tmp_path / "work"
    start = ["pipeline", str(src), "--out", str(out), "--height", "2", "--forward=-z"]
    assert cli.main(start) == 10                            # waits for somebody to design it
    state = lambda: json.loads((out / "pipeline.json").read_text("utf-8"))
    assert "convert" not in state()["steps"] and state()["steps"]["design"]["status"] == "waiting"
    b = json.loads((out / "brief/brief.json").read_text("utf-8"))
    assert b["model"]["size"][1] == pytest.approx(32, abs=0.1) and b["model"]["low"][1] == pytest.approx(0, abs=0.1)
    assert {i["view"] for i in b["images"]} == {"front", "back", "left", "right", "top", "bottom", "perspective"} and "depth" not in b["unseen"]
    for f in [x for i in b["images"] for x in (i["file"], i.get("ruler")) if x] + b["model"]["close_ups"]:
        assert (out / "brief" / f).is_file()
    for along in ("along_y", "along_z"):
        rows = b["model"][along]
        assert min(r["x"][0] for r in rows) == b["model"]["low"][0] and max(r["x"][1] for r in rows) == b["model"]["high"][0]
    with pytest.raises(InputError, match="started with --style remake"):
        pipeline.Run(out, [], {"style": "trace"})
    # a folder from before there was a choice goes on as it was
    old = state()
    old["options"].pop("style")
    (out / "pipeline.json").write_text(json.dumps(old), "utf-8")
    assert pipeline.Run(out, [], {}).traced


def test_joints_that_would_open_are_named():
    from model_factory import design, primitives
    part = lambda i, bone, z: {"id": i, "bone": bone, "at": [0, 8, z], "material": "m", "shape": {"type": "box", "size": [4, 4, 6]}}
    d = {"schemaVersion": 1, "id": "test:tail", "unit": "pixel", "size": [4, 4, 12], "mode": "direct_cuboid", "materials": {"m": {"colour": "#808080"}},
         "source": {"analyzer": "test", "text": "a tail"}, "bones": [{"id": "body", "pivot": [0, 8, 0]}, {"id": "tail_01", "parent": "body", "pivot": [0, 8, 4]}]}
    for z, torn in ((9, [("tail_01", "body")]), (6, [])):   # beginning behind the joint; reaching over it
        d["parts"] = [part("trunk", "body", 2), part("tail", "tail_01", z)]
        pieces, _, bones, _, _ = primitives.expand(design.check(d) or d)
        assert design.open_joints(pieces, bones) == torn
