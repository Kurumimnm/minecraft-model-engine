"""mode: hybrid: named parts stay meshes, everything else is cuboids on the same skeleton."""
import copy

import numpy as np
import pytest
import shapes
from model_factory import animation, asset, bbmodel, config, convert, meshpart, source
from model_factory.errors import InputError, ValidationError


@pytest.fixture(scope="module")
def pennant(tmp_path_factory):
    t = tmp_path_factory.mktemp("pennant")
    src = shapes.pennant(t / "p.glb")
    cfg = config.parse(shapes.PENNANT)
    return src, cfg, t / "out", convert.convert(src, cfg, t / "out")


def test_only_named_parts_are_meshes(pennant):
    _, _, out, man = pennant
    d = asset.read(out)
    assert man["status"] == "ok", man["reasons"]
    assert [m["id"] for m in d["meshes"]] == ["cloth", "hose"]
    assert {c["part"] for c in d["cuboids"]} == {"base", "post", "bar", "lamp"}
    cloth, hose = d["meshes"]
    assert cloth["material"] == "cutout"            # open, so both sides are drawn
    assert hose["material"] == "opaque"
    assert cloth["bones"] == ["hang_1", "hang_2", "hang_3", "hang_4"]
    assert man["counts"]["triangles"] == 96 + len(hose["indices"]) // 3
    assert man["animations"]["sway"]["issues"] == []
    assert asset.validate(d, out) == []
    kinds = [e["type"] for e in bbmodel.export(d, out)["elements"]]
    assert kinds.count("mesh") == 2 and kinds.count("cube") == len(d["cuboids"])


def test_colours_and_texel_size_match_the_source(pennant):
    src, cfg, out, _ = pennant
    d = asset.read(out)
    proto = convert.Prototype(src, cfg)
    a, b = asset.soup(d, out), proto.soup()
    first = sum(r is not None for c in d["cuboids"] for r in d["uvs"][c["uvRef"]].values()) * 2
    n = proto.mesh.node_names.index("cloth")
    faces = np.flatnonzero(proto.mesh.face_node == n)
    rng = np.random.default_rng(0)
    pick = rng.integers(0, len(faces), 4000)
    bary = rng.dirichlet([1, 1, 1], 4000)
    want, got = b.shade(faces[pick], bary)[0], a.shade(first + pick, bary)[0]
    assert np.allclose(a.tri[first + pick], b.tri[faces[pick]], atol=1e-5)
    assert (np.abs(want - got).max(1) < 0.02).mean() > 0.85     # the rest lies on texel borders of another grid
    # 16 texels per block, like the cuboids
    m = d["meshes"][0]
    p, uv, ix = np.array(m["positions"]), np.array(m["uvs"]), np.array(m["indices"]).reshape(-1, 3)
    e = np.linalg.norm(uv[ix[:, 1]] - uv[ix[:, 0]], axis=1) / np.linalg.norm(p[ix[:, 1]] - p[ix[:, 0]], axis=1)
    assert np.allclose(e, 16, atol=0.8)


def test_skin_follows_the_source(pennant):
    src, cfg, out, _ = pennant
    m = source.load(src)
    source.normalise(m, cfg["input"])
    d = asset.read(out)
    clip, (_, tracks) = asset.read_clip(d, out, "sway"), m.rig.clips[0]
    a, ai = m.rig.matrix, np.linalg.inv(m.rig.matrix)
    rest = asset.bone_matrices(d)
    for k, e in enumerate(d["meshes"]):
        faces = np.flatnonzero(m.face_node == m.node_names.index(e["id"]))
        v = m.faces[faces].reshape(-1)
        for t in (0.3, 1.1, 1.9):
            move = np.array([a @ m.rig.world(n, tracks, t) @ np.linalg.inv(m.rig.world(n)) @ ai for n in m.rig.bone_nodes])
            want = np.einsum("vk,vkij,vj->vi", m.weights[v], move[m.joints[v]], np.c_[m.vertices[v], np.ones(len(v))])
            pose = animation.sample(d, clip, t)
            got = meshpart.skin(d, e, pose, asset.bone_matrices(d, pose), rest)[e["indices"]]
            assert np.abs(got - want[:, :3]).max() < 0.004


def test_smooth_shading_and_limits(pennant, tmp_path):
    src, _, _, _ = pennant
    c = copy.deepcopy(shapes.PENNANT)
    c["parts"][1]["smooth"] = True
    convert.convert(src, config.parse(c), tmp_path / "a")
    flat, smooth = asset.read(pennant[2])["meshes"][1], asset.read(tmp_path / "a")["meshes"][1]
    assert len(smooth["positions"]) < len(flat["positions"])
    assert np.allclose(np.linalg.norm(smooth["normals"], axis=1), 1, atol=1e-4)
    c["parts"][0]["max_triangles"] = 50
    with pytest.raises(InputError, match="max_triangles"):
        convert.convert(src, config.parse(c), tmp_path / "b")


def test_folded_and_missing_uvs_still_get_the_right_colours(tmp_path):
    g = shapes.Glb()
    tex = np.zeros((8, 8, 3), np.uint8)
    tex[:, :4], tex[:, 4:] = (200, 40, 40), (40, 40, 200)
    m = g.material("m", texture=tex)
    # two quads next to each other using the same picture, the second one mirrored: they overlap in UV
    v = np.array([[0, 0, 0], [1, 0, 0], [2, 0, 0], [0, 1, 0], [1, 1, 0], [2, 1, 0]], float)
    uv = np.array([[0, 1], [1, 1], [0, 1], [0, 0], [1, 0], [0, 0]], float)
    f = np.array([[0, 1, 4], [0, 4, 3], [1, 2, 5], [1, 5, 4]])
    g.add("fold", v, f, m, uv)
    g.add("plain", *shapes.sheet(1.0, 1.0, 0.3)[:2], g.material("green", (0.1, 0.6, 0.1, 1)), translation=[0, 3, 0])
    g.add("cube", *shapes.box((0.5, 0.5, 0.5), (0, -1, 0)), m)
    cfg = config.parse({"mode": "hybrid", "parts": [{"id": n, "match": {"nodes": [n]}, "mesh": True} for n in ("fold", "plain")]})
    src = g.save(tmp_path / "a.glb")
    man = convert.convert(src, cfg, tmp_path / "out")
    assert any("overlapping" in w for w in man["warnings"])
    proto, d = convert.Prototype(src, cfg), asset.read(tmp_path / "out")
    a, b = asset.soup(d, tmp_path / "out"), proto.soup()
    skip = len(a.tri) - 4 - int((proto.mesh.face_node == 1).sum())
    centre = np.full((4, 3), 1 / 3)
    assert np.allclose(a.shade(skip + np.arange(4), centre)[0], b.shade(np.arange(4), centre)[0], atol=0.02)


def test_torn_meshes_and_bad_data_are_found(pennant, tmp_path):
    _, _, out, _ = pennant
    d = asset.read(out)
    clip = asset.read_clip(d, out, "sway")
    clip["tracks"] = [{"bone": "hang_3", "channel": "translation", "interpolation": "linear", "times": [0, 1, 2],
                       "values": [[0, -0.45, 0], [0, -1.6, 0], [0, -0.45, 0]]}]
    assert "mesh_stretch" in {i["kind"] for i in animation.check_motion(d, clip)}

    def bad(match, change):
        x = copy.deepcopy(d)
        change(x["meshes"][0])
        with pytest.raises(ValidationError, match=match):
            asset.validate(x)

    bad("indices", lambda m: m["indices"].__setitem__(0, 10 ** 6))
    bad("sum to 1", lambda m: m["weights"].__setitem__(0, [0.5, 0, 0, 0]))
    bad("joint index", lambda m: m["joints"].__setitem__(0, [9, 0, 0, 0]))
    bad("unknown bones", lambda m: m["bones"].__setitem__(0, "nope"))
    bad("counts differ", lambda m: m["normals"].pop())
    bad("1 to 4 joints", lambda m: m["weights"].__setitem__(0, [1.0]))
    bad("outside", lambda m: m["uvs"].__setitem__(0, [-5, 0]))
