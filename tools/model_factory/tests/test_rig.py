"""Bones for models that have none: joints found in the shape, surface given to bones, corrections by hand."""
import json

import numpy as np
import pytest
import shapes
import yaml

from model_factory import asset, autorig, cli, convert, design, skeleton
from model_factory import config as conf
from model_factory.errors import ConfigError

LOOK = {"input": {"forward": "-z"}}


def proto(path, **more):
    return convert.Prototype(path, conf.parse({**LOOK, **more}))


def joints(rig):
    return {b["id"]: np.array(b["pivot"]) * 16 for b in rig["bones"]}


@pytest.mark.parametrize("soft", [0, 6])
@pytest.mark.parametrize("name, template, where", [
    ("upright", "biped", {"head": (0, 24, 0), "leg_upper_l": (-2.5, 12, 0), "arm_upper_l": (-6.5, 21, 0)}),
    ("four", "quadruped", {"head": (0, 16, -9), "front_leg_upper_l": (-3, 8, -7), "back_leg_upper_l": (-3, 8, 7), "tail": (0, 13, 9)}),
    ("six", "multiped", {"leg1_upper_l": (-4, 8, -7), "leg2_upper_l": (-4, 8, 0), "leg3_upper_l": (-4, 8, 7)}),
    ("flying", "flyer", {"wing_inner_l": (-2.5, 21, 0)}),
    ("long", "serpent", {}),
])
def test_joints_lie_where_limbs_leave_the_trunk(tmp_path, name, template, where, soft):
    p = proto(shapes.body_file(tmp_path / "m.glb", name, soft))
    rig, notes, info = autorig.suggest(p)
    assert info["template"] == template and info["mirror_symmetric"]
    at = {k.replace("tail_01", "tail"): v for k, v in joints(rig).items()}
    for bone, want in where.items():
        assert np.linalg.norm(at[bone] - want) < (1.6 if soft else 1.1), (bone, at[bone])
    sk = skeleton.attach(p, rig)
    m = p.mesh
    assert np.allclose(m.weights.sum(1), 1) and (m.weights >= 0).all()
    used = {sk.bones[i]["id"] for i in np.unique(m.face_bone)}
    assert used == {b["id"] for b in sk.bones if b["carries"]}
    assert not [w for w in m.warnings if w.startswith("rig")]


def test_every_piece_follows_its_own_bone(tmp_path):
    p = proto(shapes.body_file(tmp_path / "m.glb", "upright"))
    rig, _, _ = autorig.suggest(p)
    sk = skeleton.attach(p, rig)
    c = p.tri.mean(1) * 16
    name = np.array([b["id"] for b in sk.bones])[p.mesh.face_bone]
    assert set(name[c[:, 1] > 24.1]) == {"head"}
    assert set(name[(c[:, 1] < 20) & (c[:, 1] > 12.5) & (c[:, 0] < -5.1)]) <= {"arm_upper_l", "arm_lower_l"}
    assert set(name[(c[:, 1] < 11.5) & (c[:, 0] > 0)]) == {"leg_upper_r", "leg_lower_r", "foot_r"}
    area = np.linalg.norm(np.cross(p.tri[:, 1] - p.tri[:, 0], p.tri[:, 2] - p.tri[:, 0]), axis=1).sum()
    before = proto(tmp_path / "m.glb").tri
    assert area == pytest.approx(np.linalg.norm(np.cross(before[:, 1] - before[:, 0], before[:, 2] - before[:, 0]), axis=1).sum())


def test_no_limbs_is_said_and_one_piece(tmp_path):
    rig, notes, info = autorig.suggest(proto(shapes.body_file(tmp_path / "m.glb", "cube")))
    assert info["template"] == "simple" and notes and len(rig["bones"]) == 2
    _, notes, _ = autorig.suggest(proto(tmp_path / "m.glb"), "biped")
    assert any("needs 2 legs" in n for n in notes)


def test_long_triangles_are_cut_at_the_joint_without_gaps(tmp_path):
    """A bar of twelve triangles gets two bones: the middle has to be cut, and nothing may open."""
    g = shapes.Glb()
    v, f, uv = shapes.planar_uv(*shapes.box((0.25, 2, 0.25), (0, 1, 0)))
    g.add("bar", v, f, g.material("m"), uv)
    p = proto(g.save(tmp_path / "bar.glb"))
    d = {"schemaVersion": 1, "bones": [{"id": "low", "pivot": [0, 0.1, 0], "tail": [0, 1, 0]},
                                       {"id": "high", "parent": "low", "pivot": [0, 1, 0], "tail": [0, 1.9, 0]}],
         "sockets": [{"id": "tip", "bone": "high", "at": [0, 2, 0]}]}
    skeleton.attach(p, d)
    m, y = p.mesh, p.tri[..., 1]
    assert len(m.faces) > 12
    assert y[m.face_bone == 0].max() < 1.06 and y[m.face_bone == 1].min() > 0.94
    w = p.welded
    e = np.sort(np.vstack([w[:, [0, 1]], w[:, [1, 2]], w[:, [2, 0]]]), 1)
    assert (np.unique(e, axis=0, return_counts=True)[1] == 2).all()         # still closed
    near = m.weights[np.abs(m.vertices[:, 1] - 1) < 0.03]
    assert (near[:, 0] < 0.95).any()                                        # a mesh part would bend here
    hooks = convert._sockets(m, conf.parse({}))
    assert hooks[0][0] == "tip" and np.allclose(hooks[0][2][:3, 3], [0, 2, 0])


def test_loose_boxes_are_never_cut_and_corrections_win(tmp_path):
    g = shapes.Glb()
    mat = g.material("m")
    for n, size, at in (("low", (0.4, 1, 0.4), (0, 0.49, 0)), ("high", (0.4, 1, 0.4), (0, 1.51, 0)), ("band", (0.5, 0.3, 0.5), (0, 1.05, 0))):
        v, f, uv = shapes.planar_uv(*shapes.box(size, at))
        g.add(n, v, f, mat, uv)
    path = g.save(tmp_path / "boxes.glb")
    d = {"schemaVersion": 1, "bones": [{"id": "a", "pivot": [0, 0.2, 0], "tail": [0, 1, 0]},
                                       {"id": "b", "parent": "a", "pivot": [0, 1, 0], "tail": [0, 1.8, 0]}], "rigid": ["*"]}
    p = proto(path)
    skeleton.attach(p, d)
    assert len(p.mesh.faces) == 36 and all(len(set(p.mesh.face_bone[p.component == c])) == 1 for c in range(3))
    for bone in ("a", "b"):
        p = proto(path)
        sk = skeleton.attach(p, {**d, "assign": [{"bone": bone, "nodes": ["band"]}]})
        band = p.mesh.face_node == p.mesh.node_names.index("band")
        assert {sk.bones[i]["id"] for i in p.mesh.face_bone[band]} == {bone}


@pytest.mark.parametrize("bones, text", [
    ([{"id": "a", "pivot": [0, 0, 0], "parent": "b"}, {"id": "b", "pivot": [0, 0, 0], "parent": "a"}], "each other's parent"),
    ([{"id": "a", "pivot": [0, 0, 0], "parent": "nobody"}], "unknown parent"),
    ([{"id": "a", "pivot": [0, 0, 0]}, {"id": "a", "pivot": [0, 0, 0]}], "made twice"),
    ([{"id": "arm", "pivot": [0, 0, 0], "mirror": True}], "cannot be mirrored"),
    ([{"id": "socket_x", "pivot": [0, 0, 0]}], "socket_"),
    ([{"id": "a", "pivot": [0, float("nan"), 0]}], "number"),
    ([{"id": "a"}], "pivot"),
])
def test_bad_rigs_are_refused(bones, text):
    with pytest.raises(ConfigError, match=text):
        skeleton.parse({"schemaVersion": 1, "bones": bones})


def test_size_scales_and_other_shapes_are_refused(tmp_path):
    path = shapes.body_file(tmp_path / "m.glb", "upright")
    rig, _, _ = autorig.suggest(proto(path))
    big = proto(path, input={"forward": "-z", "scale": 2.0})
    sk = skeleton.attach(big, rig)
    assert sk.bones[sk.index()["head"]]["pivot"][1] == pytest.approx(3.0, abs=0.05)
    other = proto(shapes.body_file(tmp_path / "o.glb", "four"))
    with pytest.raises(ConfigError, match="made for a model"):
        skeleton.attach(other, rig)


def test_animated_bones_are_not_replaced_unasked(tmp_path):
    path = shapes.walker(tmp_path / "w.glb")
    p = proto(path)
    rig, notes, _ = autorig.suggest(p, "machine")
    assert any("already has bones" in n for n in notes)
    with pytest.raises(ConfigError, match="replace: true"):
        skeleton.attach(p, rig)
    sk = skeleton.attach(proto(path), {**rig, "replace": True})
    by = {b["id"]: b for b in sk.bones}
    assert by["shin_front_l"]["parent"] == "thigh_front_l" and by["tail_3"]["parent"] == "tail_2"
    assert np.allclose(by["shin_front_l"]["pivot"], [0.62, 0.78, -0.8], atol=0.06)      # where the two touch


def test_make_with_a_skeleton(tmp_path):
    path = shapes.body_file(tmp_path / "m.glb", "upright")
    assert cli.main(["make", str(path), "--rig", "auto", "--forward=-z", "--height", "2", "--jobs", "1"]) in (0, 10)
    work = tmp_path / "m_cuboid"
    d = asset.read(work / "asset")
    bones = {b["id"] for b in d["bones"]}
    assert {"hips", "chest", "head", "leg_upper_l", "leg_lower_r", "foot_l", "arm_lower_r"} <= bones
    assert {s["id"] for s in d["sockets"]} >= {"head", "hand_l", "foot_r"}
    head = [c for c in d["cuboids"] if c["bone"] == "head" and c["part"] == "head"]
    assert len(head) == 1                                           # a cube on a neck stays one cuboid
    assert (work / "rig.png").is_file() and conf.load(work / "config.yaml")["rig"]["template"] == "biped"
    rig = yaml.safe_load((work / "rig.yaml").read_text("utf-8"))    # corrected by hand, then converted again
    next(b for b in rig["bones"] if b["id"] == "head")["pivot"][1] += 0.1
    (work / "rig.yaml").write_text(yaml.safe_dump(rig), "utf-8")
    assert cli.main(["make", str(path), "--jobs", "1"]) in (0, 10)
    after = asset.bone_matrices(asset.read(work / "asset"))["head"][1, 3]
    assert after == pytest.approx(asset.bone_matrices(d)["head"][1, 3] + 0.1, abs=1e-4)


def test_command_writes_and_never_overwrites(tmp_path, capsys):
    path = shapes.body_file(tmp_path / "m.glb", "four")
    assert cli.main(["rig", "suggest", str(path), "--forward=-z"]) == 0
    assert json.loads(capsys.readouterr().out)["template"] == "quadruped"
    assert (tmp_path / "m.rig.yaml").is_file() and (tmp_path / "m.rig.png").is_file()
    assert cli.main(["rig", "suggest", str(path), "--forward=-z"]) == 5
    assert cli.main(["rig", "check", str(path), str(tmp_path / "m.rig.yaml"), "--forward=-z", "--picture", str(tmp_path / "c.png")]) == 0


def test_design_bones_can_list_their_parts():
    box = {"type": "box", "size": [2, 2, 2]}
    d = {"schemaVersion": 1, "id": "t:x", "mode": "direct_cuboid", "unit": "pixel", "size": [16, 16, 16], "source": {"analyzer": "manual"},
         "materials": {"m": {"colour": "#808080"}},
         "bones": [{"id": "body"}, {"id": "arm_l", "parent": "body", "pivot": [-3, 5, 0]},
                   {"id": "arm_r", "parent": "body", "pivot": [3, 5, 0], "parts": ["arm_r"]}],
         "parts": [{"id": "trunk", "material": "m", "at": [0, 4, 0], "shape": box},
                   {"id": "arm_r", "material": "m", "at": [4, 4, 0], "mirror": True, "shape": box},
                   {"id": "cuff_r", "parent": "arm_r", "material": "m", "at": [0, -2, 0], "shape": box}]}
    from model_factory import primitives
    pieces, *_ = primitives.expand(design.check(d))
    assert {p.part: p.bone for p in pieces} == {"trunk": "body", "arm_r": "arm_r", "arm_l": "arm_l", "cuff_r": "arm_r", "cuff_l": "arm_l"}
    d["bones"][0]["parts"] = ["arm_r"]
    with pytest.raises(ConfigError, match="listed at the bones"):
        design.check(d)
