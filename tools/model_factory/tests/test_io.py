"""Broken input, output safety, command line, validation, bbmodel."""
import copy
import json
import sys

import numpy as np
import pytest
import shapes
from model_factory import asset, bbmodel, config, convert, source
from model_factory.cli import main
from model_factory.errors import InputError, OutputError, ValidationError
from model_factory.mathx import mat_from_euler_zyx_deg as eul


@pytest.fixture(scope="module")
def ok(tmp_path_factory):
    p = tmp_path_factory.mktemp("ok")
    g = shapes.Glb()
    g.add("base", *shapes.box((1, 0.5, 1)))
    shapes.jointed(g, g.material("m", (0.5, 0.2, 0.1, 1)))
    g.add("bar", *shapes.box((0.2, 0.2, 1), (1, 1, 0), eul([20, 30, 40])))
    src = g.save(p / "in.glb")
    convert.convert(src, config.parse({"id": "example:ok", "mode": "detailed_cuboid"}), p / "out")
    return p


def glb(tmp_path, change=None, name="x.glb", raw=None):
    g = shapes.Glb()
    g.add("a", *shapes.box())
    d = g.json()
    if change:
        change(d, g)
    p = g.save(tmp_path / name, d)
    if raw:
        p.write_bytes(raw(p.read_bytes()))
    return p


@pytest.mark.parametrize("change", [
    lambda d, g: d["accessors"][1].update(count=999),
    lambda d, g: d["bufferViews"][0].update(byteLength=10 ** 9),
    lambda d, g: d["nodes"][0].update(children=[0]),
    lambda d, g: d.update(extensionsRequired=["KHR_draco_mesh_compression"]),
    lambda d, g: d.update(meshes=[]),
    lambda d, g: d["nodes"][0].pop("mesh"),
    lambda d, g: d["buffers"][0].update(uri="../../etc/passwd"),
    lambda d, g: d["buffers"][0].update(uri="https://example.com/a.bin"),
    lambda d, g: d["nodes"][0].update(scale=[1e9, 1e9, 1e9]),
    lambda d, g: d["nodes"][0].update(scale=[0, 0, 0]),
])
def test_broken_gltf_is_refused(tmp_path, change):
    with pytest.raises(InputError):
        m = source.load(glb(tmp_path, change))
        source.normalise(m, config.parse({})["input"])


def test_bad_index_nan_truncated_and_garbage(tmp_path):
    g = shapes.Glb()
    v, f = shapes.box()
    for name, vv, ff in (("idx", v, f + 5), ("nan", np.where(v > 0, np.nan, v), f)):
        g = shapes.Glb()
        g.add("a", vv, ff)
        g.acc[0].pop("min"), g.acc[0].pop("max")
        with pytest.raises(InputError):
            source.load(g.save(tmp_path / f"{name}.glb"))
    with pytest.raises(InputError):
        source.load(glb(tmp_path, raw=lambda b: b[:200]))
    (tmp_path / "g.glb").write_bytes(b"not a model")
    with pytest.raises(InputError):
        source.load(tmp_path / "g.glb")
    with pytest.raises(InputError):
        source.load(tmp_path / "none.glb")


def test_obj_with_missing_texture_uses_visible_checker(tmp_path):
    (tmp_path / "a.mtl").write_text("newmtl m\nKd 1 1 1\nmap_Kd gone.png\n")
    v, f = shapes.box()
    (tmp_path / "a.obj").write_text("mtllib a.mtl\no thing\nusemtl m\n" + "".join(f"v {a} {b} {c}\n" for a, b, c in v)
                                    + "vt 0 0\n" + "".join(f"f {a + 1}/1 {b + 1}/1 {c + 1}/1\n" for a, b, c in f))
    man = convert.convert(tmp_path / "a.obj", config.parse({}), tmp_path / "o")
    assert any("gone.png" in w for w in man["warnings"]) and man["counts"]["cuboids"] == 1
    (tmp_path / "b.obj").write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 9\n")
    with pytest.raises(InputError):
        source.load(tmp_path / "b.obj")


def test_forward_axis_and_origin(tmp_path):
    g = shapes.Glb()
    g.add("a", *shapes.box((1, 1, 3), (5, 5, 1)))
    p = g.save(tmp_path / "a.glb")
    m = source.load(p)      # glTF default: front is +Z, which must become -Z
    source.normalise(m, config.parse({})["input"])
    assert np.allclose(m.tri.min((0, 1)), [-5.5, 4.5, -2.5]) and np.allclose(m.tri.max((0, 1)), [-4.5, 5.5, 0.5])
    m = source.load(p)
    source.normalise(m, config.parse({"input": {"origin": "bottom_center", "target_height": 2}})["input"])
    assert np.allclose(m.tri.min((0, 1)), [-1, 0, -3]) and np.allclose(m.tri.max((0, 1)), [1, 2, 3])


def test_output_is_never_clobbered(tmp_path, ok):
    mine = tmp_path / "mine"
    mine.mkdir()
    (mine / "work.txt").write_text("keep")
    for force in (False, True):
        with pytest.raises(OutputError):
            convert.convert(ok / "in.glb", config.parse({}), mine, force)
    assert (mine / "work.txt").read_text() == "keep"
    out = tmp_path / "out"
    convert.convert(ok / "in.glb", config.parse({}), out)
    (out / "notes.txt").write_text("keep")
    with pytest.raises(OutputError):
        convert.convert(ok / "in.glb", config.parse({}), out)
    convert.convert(ok / "in.glb", config.parse({}), out, True)
    assert (out / "notes.txt").read_text() == "keep"


BREAK = {
    "future version": lambda d: d.update(schemaVersion=2),
    "duplicate id": lambda d: d["cuboids"].append(copy.deepcopy(d["cuboids"][0])),
    "bone cycle": lambda d: [b.update(parent=d["bones"][-1]["id"]) for b in d["bones"]],
    "unknown bone": lambda d: d["cuboids"][0].update(bone="x"),
    "unknown material": lambda d: d["cuboids"][0].update(material="x"),
    "unknown uv": lambda d: d["cuboids"][0].update(uvRef="x"),
    "uv outside": lambda d: next(iter(d["uvs"].values())).update(up=[0, 0, 9999, 1]),
    "quaternion": lambda d: d["cuboids"][0].update(rotation=[0, 0, 0, 2]),
    "negative size": lambda d: d["cuboids"][0].update(size=[-1, 1, 1]),
    "path escape": lambda d: d["materials"][0].update(baseColor="../secret.png"),
    "absolute path": lambda d: d["materials"][0].update(baseColor="/etc/x.png"),
    "url": lambda d: d["materials"][0].update(baseColor="https://example.com/x.png"),
    "missing file": lambda d: d["materials"][0].update(baseColor="textures/none.png"),
    "infinite": lambda d: d["cuboids"][0].update(center=[float("inf"), 0, 0]),
    "extra field": lambda d: d.update(more=1),
    "mesh index": lambda d: d["meshes"].append(_mesh(indices=[0, 1, 7])),
    "mesh weights": lambda d: d["meshes"].append(_mesh(weights=[[0.4]] * 3)),
    "mesh joint": lambda d: d["meshes"].append(_mesh(joints=[[3]] * 3)),
}


def _mesh(**k):
    return {"id": "m", "part": "m", "material": "opaque", "bones": ["base"], "positions": [[0, 0, 0], [1, 0, 0], [0, 1, 0]],
            "normals": [[0, 0, 1]] * 3, "uvs": [[0, 0]] * 3, "indices": [0, 1, 2], "joints": [[0]] * 3,
            "weights": [[1.0]] * 3, **k}


@pytest.mark.parametrize("what", BREAK)
def test_validation_catches(ok, what):
    d = asset.read(ok / "out")
    asset.validate(d, ok / "out")
    BREAK[what](d)
    with pytest.raises(ValidationError):
        asset.validate(d, ok / "out")


def test_valid_mesh_section_passes(ok):
    d = asset.read(ok / "out")
    d["meshes"].append(_mesh())
    asset.validate(d, ok / "out")


def test_bbmodel_round_trip(tmp_path, ok):
    """Export, read back with mode: manual, and compare every corner and texel."""
    d = asset.read(ok / "out")
    d["sockets"].append({"id": "tip", "bone": "upper", "translation": [0, 1, 0]})
    b = bbmodel.export(d, ok / "out")
    (tmp_path / "a.bbmodel").write_text(json.dumps(b))
    convert.convert(tmp_path / "a.bbmodel", config.parse({"id": "example:ok", "mode": "manual"}), tmp_path / "o")
    e = asset.read(tmp_path / "o")
    assert {s["id"]: s["bone"] for s in e["sockets"]} == {"tip": "upper"}
    assert [c["id"] for c in sorted(d["cuboids"], key=lambda c: c["id"])] == sorted(c["id"] for c in e["cuboids"])
    from model_factory.bake import face_quad
    was = {c["id"]: x for c, x in zip(d["cuboids"], asset.boxes(d))}
    for c, x in zip(e["cuboids"], asset.boxes(e)):
        for f in ("north", "up", "east"):
            assert np.allclose(face_quad(was[c["id"]], f), face_quad(x, f), atol=1e-5)
        assert e["uvs"][c["uvRef"]] == d["uvs"][c["uvRef"]]


def test_command_line_exit_codes(tmp_path, ok, capsys):
    src, out = str(ok / "in.glb"), str(tmp_path / "o")
    assert main(["inspect", src, "--write-config", str(tmp_path / "c.yaml")]) == 0
    assert json.loads(capsys.readouterr().out)["parts"]
    assert main(["convert", src, "--config", str(tmp_path / "c.yaml"), "--out", out]) == 0
    assert main(["convert", src, "--out", out]) == 5
    assert main(["validate", out]) == 0
    assert main(["preview", out, "--views", "front,top", "--size", "64", "--out", str(tmp_path / "p")]) == 0
    assert (tmp_path / "p/front.png").is_file() and not (tmp_path / "p/left.png").exists()
    assert main(["preview", out, "--views", "sideways"]) == 4
    assert main(["export", out, "--format", "bbmodel"]) == 0
    assert main(["export", out, "--format", "bbmodel"]) == 5
    assert main(["convert", str(tmp_path / "none.glb"), "--out", str(tmp_path / "q")]) == 3
    (tmp_path / "bad.yaml").write_text("mode: sculpted")
    assert main(["convert", src, "--config", str(tmp_path / "bad.yaml"), "--out", str(tmp_path / "q")]) == 4
    (tmp_path / "strict.yaml").write_text("quality: {min_view_iou: 1.0}\ndefaults: {resolution: 1.0}\nmode: rigid_cuboid")
    shapes.gallery(tmp_path / "g.glb")
    assert main(["convert", str(tmp_path / "g.glb"), "--config", str(tmp_path / "strict.yaml"), "--out",
                 str(tmp_path / "r")]) == 10
    m = json.loads((tmp_path / "o/model.json").read_text())
    m["schemaVersion"] = 9
    (tmp_path / "o/model.json").write_text(json.dumps(m))
    assert main(["validate", out]) == 6


def test_blend_input(tmp_path):
    pytest.importorskip("bpy")
    import subprocess
    p = tmp_path / "a.blend"
    subprocess.run([sys.executable, "-c", "import bpy,sys;bpy.ops.wm.read_factory_settings(use_empty=True);"
                    "bpy.ops.mesh.primitive_cube_add(size=1,location=(0,-2,0.5));bpy.context.object.name='Block';"
                    "bpy.ops.wm.save_as_mainfile(filepath=sys.argv[1])", str(p)], check=True, capture_output=True)
    man = convert.convert(p, config.parse({}), tmp_path / "o")
    b = asset.boxes(asset.read(tmp_path / "o"))
    # Blender's front is -Y; it must end up facing -Z here
    assert man["counts"]["cuboids"] == 1 and np.allclose(b[0].center, [0, 0.5, -2], atol=1e-5)
