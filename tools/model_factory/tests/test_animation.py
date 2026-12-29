"""Clips: the converted motion must be the source motion, and the checks must notice broken motion."""
import copy
import json

import numpy as np
import pytest
import shapes
from model_factory import animation, asset, config, convert, source
from model_factory.errors import ConfigError, InputError, ValidationError
from scipy.spatial.transform import Rotation

Q = shapes.turn


@pytest.fixture(scope="module")
def walker(tmp_path_factory):
    d = tmp_path_factory.mktemp("walker")
    src = shapes.walker(d / "walker.glb")
    cfg = config.parse({"id": "example:walker", "mode": "detailed_cuboid", "input": {"forward": "-z"},
                        "animations": {"events": [{"clip": "move", "time": 0.25, "name": "step"}]}})
    return src, d / "out", convert.convert(src, cfg, d / "out")


def follow(src, cfg, out, clip_index=0, points=None):
    """Largest distance between where the source and the asset carry the corners of every cuboid."""
    m = source.load(src)
    source.normalise(m, cfg["input"])
    d = asset.read(out)
    name = list(d["animations"])[clip_index]
    clip, (_, tracks) = asset.read_clip(d, out, name), m.rig.clips[clip_index]
    worst = 0.0
    names = [config.slug(b.name) for b in m.bones]
    corners = np.array(np.meshgrid([-.5, .5], [-.5, .5], [-.5, .5])).reshape(3, -1).T
    a, ai = m.rig.matrix, np.linalg.inv(m.rig.matrix)
    for t in np.linspace(0, clip["duration"] * 0.9999, 97):
        now, rest = asset.boxes(d, animation.sample(d, clip, t)), asset.boxes(d)
        for c, b, r in zip(d["cuboids"], now, rest):
            n = m.rig.bone_nodes[names.index(c["bone"])]
            move = a @ m.rig.world(n, tracks, t) @ np.linalg.inv(m.rig.world(n)) @ ai
            p = (r.center + corners * r.size @ r.rot.T) @ move[:3, :3].T + move[:3, 3]
            worst = max(worst, np.linalg.norm(b.center + corners * b.size @ b.rot.T - p, axis=1).max())
    return worst


def test_walker_converts_with_socket_loops_and_no_issues(walker):
    src, out, man = walker
    d = asset.read(out)
    assert man["status"] == "ok" and set(d["animations"]) == {"idle", "move", "turn"}
    assert all(a["loop"] and a["issues"] == [] for a in man["animations"].values())
    assert man["animations"]["idle"]["resampled"] == ["cubic"]
    assert asset.read_clip(d, out, "move")["events"] == [{"time": 0.25, "name": "step"}]
    s = d["sockets"][0]
    assert s["id"] == "lamp" and np.allclose(s["rotation"], [0, 0, 0, 1])
    assert np.allclose((asset.bone_matrices(d)[s["bone"]] @ [*s["translation"], 1])[:3], [0, 3.1, -0.7], atol=1e-5)
    assert asset.validate(d, out) == []


@pytest.mark.parametrize("clip", [0, 1, 2])
def test_walker_moves_like_the_source(walker, clip):
    src, out, _ = walker
    assert follow(src, config.parse({"input": {"forward": "-z"}}), out, clip) < 0.006


def odd(path, skinned=False):
    """Everything that makes motion hard: turned and scaled parents without geometry, cubic and step curves."""
    g = shapes.Glb()
    if skinned:
        shapes.jointed(g, g.material("m"))
        arm, tip = 0, 1
        g.nodes.append({"name": "armature", "children": [0], "rotation": Q((0, 1, 0), 30), "scale": [0.5] * 3})
        top = len(g.nodes) - 1
    else:
        m = g.material("m")
        tip = g.add("tip", *shapes.box((0.3, 1, 0.3), (0, 0.5, 0)), m, translation=[0, 1, 0])
        g.nodes.append({"name": "bend", "children": [tip], "rotation": Q((1, 0, 0), 20)})
        arm = g.add("arm", *shapes.box((0.4, 1.1, 0.4), (0, 0.5, 0)), m, children=[tip + 1])
        g.nodes.append({"name": "top", "children": [arm], "rotation": Q((0, 1, 0), 30), "scale": [0.5] * 3})
        top = len(g.nodes) - 1
    zero = [0, 0, 0, 0]
    r = [Q((0, 0, 1), a) for a in (0, 60, -30, 0)]
    g.animate("odd", (arm, "rotation", "CUBICSPLINE", [0, 0.5, 1.2, 2], [[zero, q, zero] for q in r]),
              (tip, "rotation", "LINEAR", [0, 1, 2], [Q((1, 0, 0), a) for a in (0, 90, 10)]),
              (top, "translation", "LINEAR", [0.25, 1.5], [[0, 0, 0], [1, 0.5, 0]]),
              (tip, "scale", "LINEAR", [0, 2], [[1, 1, 1], [1, 1.5, 1]]))
    return g.save(path)


@pytest.mark.parametrize("skinned", [False, True])
def test_difficult_hierarchies_keep_their_motion(tmp_path, skinned):
    src = odd(tmp_path / "a.glb", skinned)
    cfg = config.parse({"input": {"forward": "+x", "scale": 1.5}, "mode": "detailed_cuboid"})
    man = convert.convert(src, cfg, tmp_path / "out")
    assert follow(src, cfg, tmp_path / "out") < 0.01
    assert not man["animations"]["odd"]["loop"]


def test_step_curves_stay_steps_and_mixed_ones_jump(tmp_path):
    g = shapes.Glb()
    m = g.material("m")
    kid = g.add("kid", *shapes.box(at=(0, 2, 0)), m)
    base = g.add("base", *shapes.box(), m, children=[kid])
    g.animate("s", (kid, "translation", "STEP", [0, 0.5, 1], [[0, 0, 0], [0, 1, 0], [0, 0, 0]]),
              (base, "translation", "LINEAR", [0, 1], [[0, 0, 0], [1, 0, 0]]))
    g.animate("mixed", (kid, "translation", "STEP", [0, 0.5, 1], [[0, 0, 0], [0, 1, 0], [0, 0, 0]]),
              (kid, "rotation", "LINEAR", [0, 1], [Q((0, 1, 0), 0), Q((0, 1, 0), 90)]))
    cfg = config.parse({"motion": {"gap": 9}})
    convert.convert(g.save(tmp_path / "a.glb"), cfg, tmp_path / "out")
    d = asset.read(tmp_path / "out")
    s, mixed = (asset.read_clip(d, tmp_path / "out", n) for n in ("s", "mixed"))
    t = next(t for t in s["tracks"] if t["bone"] == "kid")
    assert t["interpolation"] == "step" and t["times"] == [0, 0.5, 1]
    for c in (s, mixed):
        for time, y in ((0.499, 0), (0.5, 1), (0.99, 1)):
            assert animation.sample(d, c, time)["kid"][0][1] == pytest.approx(y, abs=1e-6)


def test_what_cannot_be_represented_is_refused_or_reported(tmp_path):
    def one(change, **cfg):
        g = shapes.Glb()
        m = g.material("m")
        kid = g.add("kid", *shapes.box(at=(0, 2, 0)), m)
        g.nodes[kid]["translation"] = [0, 0, 0]
        base = g.add("base", *shapes.box(), m, children=[kid], scale=[1, 3, 1])
        g.animate("c", (kid, "rotation", "LINEAR", [0, 1], [Q((0, 0, 1), 0), Q((0, 0, 1), 45)]))
        d = g.json()
        change(d, base, kid)
        return convert.convert(g.save(tmp_path / "a.glb", d), config.parse(cfg), tmp_path / "out", True)

    with pytest.raises(InputError, match="shears"):
        one(lambda d, b, k: None)

    def plain(d, b, k):
        del d["nodes"][b]["scale"]

    def broken(d, b, k):
        plain(d, b, k)
        d["animations"][0]["samplers"][0]["interpolation"] = "BOUNCE"

    def morph(d, b, k):
        plain(d, b, k)
        d["animations"][0]["channels"][0]["target"]["path"] = "weights"

    def matrix(d, b, k):
        plain(d, b, k)
        del d["nodes"][k]["translation"]
        d["nodes"][k]["matrix"] = np.eye(4).reshape(-1).tolist()

    with pytest.raises(InputError, match="BOUNCE"):
        one(broken)
    with pytest.raises(InputError, match="matrix"):
        one(matrix)
    man = one(morph)
    assert any("weights" in w for w in man["warnings"]) and not man["animations"]
    with pytest.raises(ConfigError, match="does not exist"):
        one(plain, animations={"events": [{"clip": "nope", "time": 0, "name": "x"}]})
    assert one(plain, animations={"include": []})["animations"] == {}


def test_slerp_takes_the_short_way_and_cubic_follows_the_gltf_formula():
    a, b = np.array(Q((0, 1, 0), 10)), -np.array(Q((0, 1, 0), 50))
    assert animation.angle(animation.slerp(a, b, 0.5), np.array(Q((0, 1, 0), 30))) < 1e-4
    v = np.array([[[0, 0, 0], [0, 0, 0], [3, 0, 0]], [[0, 0, 0], [1, 0, 0], [0, 0, 0]]], float)
    s = animation.Sampler("cubic", np.array([0.0, 2.0]), v)
    x = 0.25                                # 2 s long: the tangent counts twice
    assert s.at(0.5)[0] == pytest.approx(3 * x**2 - 2 * x**3 + 2 * 3 * (x**3 - 2 * x**2 + x))


def test_motion_checks_notice_what_is_wrong(walker):
    _, out, _ = walker
    d = asset.read(out)
    good = asset.read_clip(d, out, "move")

    def kinds(bone, channel, times, values, loop=False):
        c = copy.deepcopy(good)
        c["tracks"] = [{"bone": bone, "channel": channel, "interpolation": "linear", "times": times, "values": values}]
        c["loop"] = loop
        return {i["kind"] for i in animation.check_motion(d, c)}

    knee = next(b for b in d["bones"] if b["id"] == "shin_front_l")["translation"]
    assert kinds("shin_front_l", "translation", [0, 0.5, 1], [knee, [knee[0], knee[1] - 0.5, knee[2]], knee]) == {"joint_gap"}
    assert kinds("shin_front_l", "rotation", [0, 0.1, 1], [Q((1, 0, 0), a) for a in (0, -150, 0)]) >= {"sudden_turn"}
    assert kinds("tail_1", "rotation", [0, 0.5, 1], [Q((0, 1, 0), a) for a in (0, 170, 0)]) >= {"penetration"}
    assert "loop_jump" in kinds("tail_1", "rotation", [0, 1], [Q((0, 1, 0), a) for a in (0, 30)], True)
    assert kinds("tail_1", "rotation", [0, 0.5, 1], [Q((0, 1, 0), a) for a in (0, 20, 0)], True) == set()


def test_box_distance_agrees_with_dense_sampling():
    rng = np.random.default_rng(3)
    r0, r1 = Rotation.random(60, random_state=1).as_matrix(), Rotation.random(60, random_state=2).as_matrix()
    h0, h1 = rng.uniform(.1, .6, (60, 3)), rng.uniform(.1, .6, (60, 3))
    c1 = rng.uniform(-1, 1, (60, 3))
    sep = animation._sat(np.zeros((60, 3)), r0, h0, c1, r1, h1)
    grid = np.array(np.meshgrid(*[np.linspace(-1, 1, 13)] * 3)).reshape(3, -1).T
    for i in range(60):
        p = (grid * h1[i]) @ r1[i].T + c1[i]
        inside = (np.abs(p @ r0[i]) <= h0[i]).all(1).any()
        if inside:
            assert sep[i] <= 1e-9
        if sep[i] > 0:
            assert not inside


def test_broken_clip_files_are_refused(walker, tmp_path):
    import shutil
    _, out, _ = walker
    root = tmp_path / "a"
    shutil.copytree(out, root)
    d = asset.read(root)
    p = root / "animations/turn.json"
    good = json.loads(p.read_text())

    def bad(match, change):
        c = copy.deepcopy(good)
        change(c)
        p.write_text(json.dumps(c))
        with pytest.raises(ValidationError, match=match):
            asset.validate(d, root)

    bad("unknown bone", lambda c: c["tracks"][0].update(bone="nope"))
    bad("twice", lambda c: c["tracks"].append(c["tracks"][0]))
    bad("increase", lambda c: c["tracks"][0]["times"].reverse())
    bad("fit together", lambda c: c["tracks"][0]["values"].pop())
    bad("unit quaternion", lambda c: c["tracks"][0]["values"].__setitem__(0, [0, 0, 0, 2]))
    bad("cubic", lambda c: c["tracks"][0].update(interpolation="cubic"))
    bad("after the end", lambda c: c["events"].append({"time": 5, "name": "x"}))
    bad("schemaVersion", lambda c: c.update(schemaVersion=2))


def test_blend_clips(tmp_path):
    pytest.importorskip("bpy")
    import subprocess
    import sys
    p = tmp_path / "a.blend"
    script = """
import bpy, sys
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0, 0.5))
o = bpy.context.object
o.name = 'Block'
for f, x in ((1, 0), (25, 2), (49, 0)):
    o.location.x = x
    o.keyframe_insert('location', frame=f)
o.animation_data.action.name = 'slide'
bpy.context.scene.frame_end = 49
bpy.ops.wm.save_as_mainfile(filepath=sys.argv[1])
"""
    subprocess.run([sys.executable, "-c", script, str(p)], check=True, capture_output=True)
    man = convert.convert(p, config.parse({}), tmp_path / "o")
    (name, info), = man["animations"].items()
    d = asset.read(tmp_path / "o")
    clip = asset.read_clip(d, tmp_path / "o", name)
    assert info["loop"] and clip["duration"] == pytest.approx(2, abs=0.05)
    x = [asset.boxes(d, animation.sample(d, clip, t))[0].center[0] for t in (0, 0.5, 1)]
    assert abs(x[2] - x[0]) == pytest.approx(2, abs=1e-3) and abs(x[1] - x[0]) == pytest.approx(1, abs=0.05)
