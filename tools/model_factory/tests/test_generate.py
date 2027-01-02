"""From a design through the real Blender to an asset, and what happens to work done by hand in between."""
import copy
import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import yaml
from model_factory import asset, config, convert, generate, machine, paint, primitives
from model_factory import design as ds
from model_factory.cli import main
from model_factory.errors import ConfigError, InputError, OutputError
from model_factory.mathx import quat_to_mat

pytestmark = pytest.mark.skipif(not machine.describe()["can_generate"], reason="needs Blender or the bpy module")

DESIGN = {
    "schemaVersion": 1, "id": "test:machine", "unit": "pixel", "size": [26, 24, 16], "mode": "direct_cuboid",
    "materials": {"stone": {"colour": "#808890", "pattern": {"type": "bricks"}}, "gold": {"colour": "#d0a040"},
                  "core": {"colour": "#40d0e0", "glow": 1}, "glass": {"colour": "#90c0e0", "alpha": 0.5}},
    "source": {"analyzer": "manual"},
    "bones": [{"id": "root"}, {"id": "arm_r", "parent": "root", "pivot": [6, 12, 0], "mirror": True}],
    "sockets": [{"id": "tip", "part": "arm_r", "at": [0, 10, 0], "rotation": [0, 30, -90]}],
    "parts": [
        {"id": "body", "shape": {"type": "frame", "size": [10, 14, 10], "wall": 1, "holes": [{"face": "north", "rect": [3, 3, 7, 9]}]},
         "anchor": "bottom", "at": [0, 0, 0], "material": "stone"},
        {"id": "core", "parent": "body", "at": [0, 7, 0], "rotation": [30, 20, 45], "shape": {"type": "box", "size": [4, 5, 3]}, "material": "core"},
        {"id": "arm_r", "at": [5, 12, 0], "rotation": [10, 0, -60], "bone": "arm_r", "mirror": True, "material": "gold",
         "shape": {"type": "taper", "size": [3, 3], "end": [1, 1], "length": 9, "steps": 4, "bend": [0, -40]},
         "paint": [{"face": "north", "rows": ["c"], "key": {"c": "core"}}]},
        {"id": "cap", "at": [0, 14, 0], "material": "gold", "shape": {"type": "stack", "layers": [{"size": [12, 1, 12]}, {"size": [6, 2, 6], "turn": 30}]}},
        {"id": "pane", "at": [0, 18, 0], "material": "glass", "shape": {"type": "box", "size": [3, 4, 1]}}]}


def write(folder, d=DESIGN):
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / "design.yaml"
    ds.save(p, d)
    return p


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    f = tmp_path_factory.mktemp("設計 置き場")
    p = write(f)
    return p, f / "out", generate.generate(p, f / "out", jobs=1)


@pytest.fixture
def again(made, tmp_path):
    """A copy to work in."""
    shutil.copytree(made[0].parent, tmp_path / "w")
    return tmp_path / "w/design.yaml", tmp_path / "w/out"


def in_model(d):
    m = asset.bone_matrices(d)
    return {c["id"]: (m[c["bone"]][:3, :3] @ c["center"] + m[c["bone"]][:3, 3], np.array(c["size"]),
                      m[c["bone"]][:3, :3] @ quat_to_mat(c["rotation"]), c) for c in d["cuboids"]}


def test_every_cuboid_arrives_exactly_as_designed(made):
    p, out, r = made
    assert r["prototype_to_cuboids"]["worst_view_iou"] > 0.999 and r["prototype_to_cuboids"]["reasons"] == []
    d = ds.load(p)
    want, _, bones, sockets, _ = primitives.expand(d)
    images = paint.paint(want, d)
    a = asset.read(out / "asset")
    got = list(in_model(a).values())
    assert len(got) == len(want)
    pictures = {k: np.asarray(asset.Image.open(out / "asset/textures" / f"{k}.png").convert("RGBA")) for k in ("base", "emissive")}
    sides, seen = {"north", "south", "east", "west", "up", "down"}, 0
    for x, img in zip(want, images):
        hit = [g for g in got if np.allclose(g[0], x.center, atol=2e-5) and g[3]["part"] == x.part]
        assert len(hit) == 1, x.name
        center, size, rot, c = hit[0]
        assert c["bone"] == x.bone
        # axes may be named differently, the box and every texel must be the same
        turn = np.round(rot.T @ x.rot)
        assert np.allclose(rot @ turn, x.rot, atol=1e-4) and np.allclose(np.abs(turn) @ x.size, size, atol=2e-5), x.name
        if not np.array_equal(turn, np.eye(3)):
            continue
        for f in sides:
            uv = a["uvs"][c["uvRef"]][f]
            if uv is not None:
                u0, v0, u1, v1 = map(int, uv)
                for name, part in (("base", img[f][0]), ("emissive", img[f][1])):
                    texels = pictures[name][v0:v1, u0:u1, :part.shape[2]]
                    assert np.array_equal(texels, np.round(part * 255).astype(int)), (x.name, f, name)
                seen += 1
    assert seen > 50
    for v in json.loads((out / "asset/manifest.json").read_text("utf-8"))["views"].values():      # covers the sides that got another name
        assert v["color_delta_e"] < 0.2
    assert {b["id"] for b in a["bones"]} == {b["id"] for b in bones}
    m = asset.bone_matrices(a)
    for b in bones:
        assert np.allclose(m[b["id"]][:3, 3], b["pivot"], atol=1e-5) and np.allclose(m[b["id"]][:3, :3], np.eye(3), atol=1e-5)
    s = a["sockets"][0]
    w = m[s["bone"]] @ np.block([[quat_to_mat(s["rotation"]), np.array(s["translation"])[:, None]], [np.zeros(3), 1]])
    assert s["id"] == "tip" and np.allclose(w, sockets[0]["matrix"], atol=1e-4)
    assert {x["alphaMode"] for x in a["materials"]} == {"opaque", "translucent"}


def test_everything_is_written(made):
    _, out, r = made
    for n in ("model.blend", "model.glb", "machine.bbmodel", "pack/assets/test/model_engine/machine/model.json", "preview/sheet.png",
              "preview/turn.gif", "preview/quality.png", "build/scene.json", "report.json", "config.yaml"):
        assert (out / n).is_file(), n
    with asset.Image.open(out / "preview/turn.gif") as im:
        assert im.n_frames == 36
    assert r["design_review"]["not_touching_the_rest"] == [["core"]]


BLENDER = """
import json, sys, bpy
args = sys.argv[sys.argv.index("--") + 1:]
bpy.ops.wm.open_mainfile(filepath=args[0], use_scripts=False)
exec(args[1])
"""


def in_blender(blend, code, tmp):
    (tmp / "edit.py").write_text(BLENDER, "utf-8")
    r, _ = machine.run_blender(tmp / "edit.py", blend, code)
    assert r.returncode == 0 and "Error" not in r.stderr, r.stderr[-800:]
    return r.stdout


def test_the_blend_file_is_ready_to_be_edited(made, tmp_path):
    out = in_blender(made[1] / "model.blend", "print('DATA' + json.dumps({'parts': [c.name for c in bpy.data.collections],"
                     "'objects': [o.name for o in bpy.data.objects], 'bones': [b.name for b in bpy.data.armatures[0].bones],"
                     "'uv': all(m.uv_layers for m in bpy.data.meshes), 'packed': all(i.packed_file for i in bpy.data.images if i.filepath),"
                     "'parent': bpy.data.collections['body'].children[0].name, 'materials': [m.name for m in bpy.data.materials]}))", tmp_path)
    d = json.loads(out[out.index("DATA") + 4:].splitlines()[0])
    assert {"body", "core", "arm_r", "arm_l", "cap", "sockets"} <= set(d["parts"]) and d["parent"] == "core"
    assert {"body.001", "arm_l.004", "rig", "socket_tip"} <= set(d["objects"]) and set(d["bones"]) == {"root", "arm_r", "arm_l"}
    assert d["uv"] and d["packed"] and {"stone", "gold_lit", "core", "glass"} <= set(d["materials"])


def test_edits_in_blender_are_used_and_never_overwritten(again, tmp_path):
    p, out = again
    in_blender(out / "model.blend", "o = bpy.data.objects['pane.001']; o.location.z += 0.5; c = o.copy(); c.data = o.data.copy(); c.location.z += 1;"
               "bpy.data.collections['pane'].objects.link(c); bpy.ops.wm.save_mainfile()", tmp_path)
    mine = (out / "model.blend").read_bytes()
    with pytest.raises(OutputError, match="--blend use"):
        generate.generate(p, out, jobs=1)
    r = generate.generate(p, out, jobs=1, blend="use")
    assert r["built_from"] == "edited model.blend"
    at = sorted(v[0][1] for v in in_model(asset.read(out / "asset")).values() if v[3]["part"] == "pane")
    assert np.allclose(at, [18 / 16 + 0.5, 18 / 16 + 1.5], atol=1e-4)
    with pytest.raises(OutputError):                    # still the person's file
        generate.generate(p, out, jobs=1)
    generate.generate(p, out, jobs=1, blend="replace")
    assert (out / "model.old1.blend").read_bytes() == mine
    assert sum(c["part"] == "pane" for c in asset.read(out / "asset")["cuboids"]) == 1


def test_a_part_that_stops_being_a_box_is_reported(again, tmp_path):
    p, out = again
    in_blender(out / "model.blend", "bpy.data.objects['pane.001'].data.vertices[0].co.z += 0.1; bpy.ops.wm.save_mainfile()", tmp_path)
    with pytest.raises(InputError, match="'pane.001' is not a box"):
        generate.generate(p, out, jobs=1, blend="use")


def test_blockbench_edits_survive_and_conflicts_are_named(again):
    p, out = again
    bb = out / "machine.bbmodel"
    d = json.loads(bb.read_text("utf-8"))
    cube = next(e for e in d["elements"] if e["name"] == "cap_01")
    cube["to"][1] += 2
    bb.write_text(json.dumps(d), "utf-8")
    r = generate.generate(p, out, jobs=1)
    high = next(c for c in asset.read(out / "asset")["cuboids"] if c["part"] == "cap" and c["size"][0] > 0.7)["size"][1]
    assert high == pytest.approx(3 / 16) and r["conflicts"] == [] and list(r["kept"]) == ["cap"]

    design = copy.deepcopy(DESIGN)                      # another part changes: nothing to ask
    design["parts"][1]["at"] = [0, 8, 0]
    ds.save(p, design)
    assert generate.generate(p, out, jobs=1)["conflicts"] == []

    d = json.loads(bb.read_text("utf-8"))               # a second edit does not lose the first
    next(e for e in d["elements"] if e["name"].startswith("core"))["to"][0] += 1
    bb.write_text(json.dumps(d), "utf-8")
    assert sorted(generate.generate(p, out, jobs=1)["kept"]) == ["cap", "core"]

    design["parts"][3]["shape"]["layers"][0]["size"] = [13, 1, 13]
    ds.save(p, design)
    r = generate.generate(p, out, jobs=1)
    assert r["status"] == "needs_review" and [c["part"] for c in r["conflicts"]] == ["cap"]
    cap = [c["size"] for c in asset.read(out / "asset")["cuboids"] if c["part"] == "cap"]
    assert any(np.allclose(s, [12 / 16, 3 / 16, 12 / 16], atol=1e-5) for s in cap)


def test_foreign_folders_are_left_alone(tmp_path):
    p = write(tmp_path / "w")
    (tmp_path / "mine").mkdir()
    (tmp_path / "mine/thesis.txt").write_text("x")
    with pytest.raises(OutputError):
        generate.generate(p, tmp_path / "mine")
    assert main(["generate", str(p), "--out", str(tmp_path / "mine")]) == 5


def test_mesh_shapes_become_cuboids_or_stay_when_asked(tmp_path):
    d = {**copy.deepcopy(DESIGN), "id": "test:soft", "mode": "hybrid", "sockets": []}
    d["parts"] = [d["parts"][0],
                  {"id": "horn_r", "at": [5, 13, 0], "material": "gold", "bone": "arm_r", "mirror": True, "importance": "low",
                   "shape": {"type": "tube", "path": [[0, 0, 0], [3, 3, 0], [4, 7, 0]], "radius": [2, 1.5, 0.5], "sides": 6}},
                  {"id": "fin", "at": [0, 14, 0], "material": "core", "keep_mesh": True,
                   "shape": {"type": "extrude", "outline": [[-3, 0], [3, 0], [0, 6]], "depth": 1}},
                  {"id": "knob", "at": [0, 7, -6], "material": "gold", "importance": "low", "shape": {"type": "ellipsoid", "size": [5, 5, 4], "detail": 1}}]
    p = write(tmp_path, d)
    generate.generate(p, tmp_path / "out", jobs=1)
    a = asset.read(tmp_path / "out/asset")
    count = {q: sum(c["part"] == q for c in a["cuboids"]) for q in ("body", "horn_r", "horn_l", "knob", "fin")}
    assert count["fin"] == 0 and min(count[q] for q in ("horn_r", "horn_l", "knob")) >= 3
    assert [m["part"] for m in a["meshes"]] == ["fin"] and len(a["meshes"][0]["indices"]) == 24
    v = in_model(a)
    for side, sign in (("horn_r", 1), ("horn_l", -1)):
        x = np.array([c[0] for c in v.values() if c[3]["part"] == side])
        assert (x[:, 0] * sign > 4 / 16).all() and {c[3]["bone"] for c in v.values() if c[3]["part"] == side} == {side.replace("horn", "arm")}


def test_boxes_made_in_any_program_can_be_kept_exactly(made, tmp_path):
    """strategy: exact does not depend on a design."""
    cfg = config.parse({"mode": "detailed_cuboid", "defaults": {"strategy": "exact"}, "lods": [{"pixels": 60, "detail": 2}]})
    man = convert.convert(made[1] / "model.glb", cfg, tmp_path / "a")
    assert man["counts"]["cuboids"] == made[2]["prototype_to_cuboids"]["counts"]["cuboids"] and man["views"]["front"]["iou"] > 0.999
    assert (tmp_path / "a/lod1/model.json").is_file()
    import shapes
    shapes.walker(tmp_path / "walker.glb")
    with pytest.raises(ConfigError):
        config.parse({"defaults": {"strategy": "exact", "mirror": "x"}, "mode": "detailed_cuboid"})
    with pytest.raises(ConfigError, match="needs mode"):
        convert.convert(made[1] / "model.glb", config.parse({"defaults": {"strategy": "exact"}}), tmp_path / "b")


def test_a_missing_blender_is_explained(tmp_path, monkeypatch):
    monkeypatch.setattr(machine, "blender", lambda: None)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "ModuleNotFoundError: No module named 'bpy'"))
    with pytest.raises(Exception, match="MODEL_FACTORY_BLENDER"):
        generate.generate(write(tmp_path), tmp_path / "out")
    monkeypatch.setenv("MODEL_FACTORY_BLENDER", str(Path(sys.executable).parent / "nothing"))
    monkeypatch.undo()


def test_the_report_repeats_what_was_guessed(tmp_path):
    d = {**copy.deepcopy(DESIGN), "assumptions": [{"about": "core", "decision": "it floats", "reason": "nothing holds it"}]}
    p = write(tmp_path, d)
    r = generate.generate(p, tmp_path / "out", jobs=1)
    assert r["assumptions"] == d["assumptions"] and "body" in r["design_review"]["parts_entirely_guessed"]
    assert yaml.safe_load((tmp_path / "out/config.yaml").read_text("utf-8"))["parts"][0]["strategy"] == "exact"
