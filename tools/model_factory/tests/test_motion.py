"""Motions made for a skeleton: feet that stay put, loops that close, layers, other bodies' motions, and a visit in Blender."""
import json
import math
import shutil

import numpy as np
import pytest
import yaml
from PIL import Image

from model_factory import animate, animation, asset, cli, machine
from model_factory import config as conf
from model_factory.body import Body
from model_factory.errors import ConfigError
from model_factory.motions import EASES, ease, spring


def doll(name, scale=1.0):
    """A plain jointed body: {bone: (parent, pivot, [boxes (centre, size)])}, in pixels."""
    out = {"root": (None, (0, 0, 0), [])}
    if name == "upright":
        out |= {"hips": ("root", (0, 12, 0), [((0, 14, 0), (8, 4, 4))]), "chest": ("hips", (0, 16, 0), [((0, 20, 0), (8, 8, 4))]),
                "head": ("chest", (0, 24, 0), [((0, 28, 0), (8, 8, 8))]), "cape": ("chest", (0, 23, 2), [((0, 15, 2.6), (8, 16, 1))])}
        for s, x in (("l", -1), ("r", 1)):
            out |= {f"thigh_{s}": ("hips", (2 * x, 12, 0), [((2 * x, 9, 0), (3.6, 6, 4))]), f"shin_{s}": (f"thigh_{s}", (2 * x, 6, 0), [((2 * x, 4, 0), (3.4, 4, 3.6))]),
                    f"foot_{s}": (f"shin_{s}", (2 * x, 2, 0), [((2 * x, 1, -1), (3.8, 2, 6))]),
                    f"arm_{s}": ("chest", (6 * x, 23, 0), [((6 * x, 20, 0), (3, 7, 3))]), f"forearm_{s}": (f"arm_{s}", (6 * x, 17, 0), [((6 * x, 14, 0), (2.8, 6, 2.8))])}
    elif name in ("four", "dragon", "stiff"):
        out |= {"body": ("root", (0, 12, 0), [((0, 13, 0), (9, 7, 18))]), "head": ("body", (0, 15, -9), [((0, 16, -12), (6, 6, 6))]),
                "tail_01": ("body", (0, 14, 9), [((0, 14, 12), (2, 2, 6))]), "tail_02": ("tail_01", (0, 14, 15), [((0, 14, 18), (1.6, 1.6, 6))])}
        for r, z in (("front", -7), ("back", 7)):
            for s, x in (("l", -1), ("r", 1)):
                if name == "stiff":
                    out[f"{r}_leg_{s}"] = ("body", (3 * x, 10, z), [((3 * x, 5, z), (3, 10, 3))])
                    continue
                out |= {f"{r}_leg_upper_{s}": ("body", (3 * x, 10, z), [((3 * x, 7.5, z), (2.6, 5, 2.8))]),
                        f"{r}_leg_lower_{s}": (f"{r}_leg_upper_{s}", (3 * x, 5, z), [((3 * x, 2.5, z), (2.4, 5, 2.4))])}
        if name == "dragon":
            for s, x in (("l", -1), ("r", 1)):
                out |= {f"wing_inner_{s}": ("body", (4.5 * x, 16, -3), [((10 * x, 16, -2), (11, 1, 8))]),
                        f"wing_outer_{s}": (f"wing_inner_{s}", (15.5 * x, 16, -3), [((21 * x, 16, -2), (11, 0.8, 7))])}
    elif name == "six":
        out["body"] = ("root", (0, 8, 0), [((0, 9, 0), (8, 5, 20))])
        for i, z in enumerate((-7, 0, 7), 1):
            for s, x in (("l", -1), ("r", 1)):
                out |= {f"leg{i}_upper_{s}": ("body", (4 * x, 8, z), [((7.5 * x, 8, z), (7, 2, 2))]),
                        f"leg{i}_lower_{s}": (f"leg{i}_upper_{s}", (11 * x, 8, z), [((11 * x, 4, z), (2, 8, 2))])}
    elif name == "long":
        out["body"] = ("root", (0, 2, -12), [((0, 2, -10), (4, 4, 8))])
        out["head"] = ("body", (0, 2, -14), [((0, 2.5, -17), (5, 5, 6))])
        last = "body"
        for i in range(1, 6):
            out[f"tail_{i:02d}"] = (last, (0, 2, -12 + 6 * i), [((0, 2, -9 + 6 * i), (4 - i * .4, 4 - i * .4, 6))])
            last = f"tail_{i:02d}"
    else:
        out["orb"] = ("root", (0, 20, 0), [((0, 20, 0), (8, 8, 8))])
    k = scale / 16
    d = {"schemaVersion": 1, "id": f"test:{name}", "unit": "block", "textureSize": [16, 16], "bones": [], "cuboids": [], "meshes": [], "uvs": {},
         "materials": [{"id": "opaque", "baseColor": "textures/base.png", "alphaMode": "opaque"}], "sockets": [], "animations": {}}
    for b, (p, at, boxes) in out.items():
        up = np.array(out[p][1] if p else (0, 0, 0), float)
        d["bones"].append({"id": b, "parent": p, "translation": asset.num((np.array(at) - up) * k), "rotation": [0, 0, 0, 1], "scale": [1, 1, 1]})
        for i, (c, s) in enumerate(boxes):
            n = f"{b}_{i}"
            d["cuboids"].append({"id": n, "bone": b, "part": b, "center": asset.num((np.array(c) - at) * k), "size": asset.num(np.array(s) * k),
                                 "rotation": [0, 0, 0, 1], "material": "opaque", "uvRef": n})
            d["uvs"][n] = {f: [0, 0, 16, 16] for f in ("north", "south", "east", "west", "up", "down")}
    return d


def save(d, folder):
    folder.mkdir(parents=True)
    asset.save_png(folder / "textures" / "base.png", np.full((16, 16, 4), 0.8) + [0, 0, 0, 0.2])
    asset.dump(folder / "model.json", d)
    asset.dump(folder / "manifest.json", {"tool": "model_factory", "id": d["id"]})
    asset.validate(d, folder)
    return folder


def bake(d, *clips, **more):
    return animate.bake(d, {"schemaVersion": 1, **more, "clips": list(clips)})


def swings(d, clip, bone, n=48):
    """Largest turn of a bone against its parent, in degrees."""
    rest = np.array(next(b for b in d["bones"] if b["id"] == bone)["rotation"], float)
    return max(animation.angle(rest, animation.sample(d, {**clip, "loop": False}, clip["duration"] * k / n)[bone][1]) for k in range(n + 1))


@pytest.mark.parametrize("name, kinds, gait", [
    ("upright", {"leg": 2, "arm": 2, "head": 1, "trail": 1}, "bipedal"), ("four", {"leg": 4, "tail": 1, "head": 1}, "walk"),
    ("stiff", {"leg": 4, "tail": 1, "head": 1}, "walk"), ("six", {"leg": 6}, "tripod"),
    ("dragon", {"leg": 4, "wing": 2, "tail": 1, "head": 1}, "walk"), ("long", {"tail": 1, "head": 1}, "slither"), ("orb", {"other": 1}, None)])
def test_every_body_gets_motions_that_hold_up(name, kinds, gait):
    d = doll(name)
    body = Body(d)
    assert {k: len(body.of(k)) for k in {l.kind for l in body.limbs}} == kinds
    clips, infos, notes = bake(d, *animate.suggest(body)["clips"])
    assert {"idle"} < set(clips) or name == "orb"
    for k, c in clips.items():
        assert not animation.validate_clip(k, c, {b["id"] for b in d["bones"]})
        bad = [i for i in animation.check_motion(d, c) + animate.problems(infos[k], body.leg)]
        assert not bad, (k, bad)
        assert infos[k].get("foot_slip", 0) < 0.01 * body.leg, k
        assert c["tracks"], k
    if gait:
        assert infos["walk"]["gait"] == gait
        assert infos["run"]["speed"] > 1.5 * infos["walk"]["speed"]


def test_feet_go_with_the_ground_and_the_knee_is_solved():
    d = doll("upright")
    clips, infos, _ = bake(d, {"id": "w", "type": "walk"})
    c, v = clips["w"], infos["w"]["speed"]
    rest = asset.bone_matrices(d)
    sole = np.array([-2 / 16, 0, -1 / 16, 1])
    track = []
    for k in range(200):
        t = k / 200 * c["duration"]
        m = asset.bone_matrices(d, animation.sample(d, c, t))
        track.append((m["foot_l"] @ np.linalg.inv(rest["foot_l"]) @ sole)[:3])
    track = np.array(track)
    flat = (track[:, 1] < 1e-3) & (np.roll(track, -1, 0)[:, 1] < 1e-3)
    speed = (np.roll(track, -1, 0) - track)[flat, 2] / (c["duration"] / 200)
    assert flat.sum() > 40 and np.abs(np.median(speed) - v) < 0.03 * v          # the model faces -z, so the ground goes to +z
    assert swings(d, c, "shin_l") > 25                                          # a knee, not a stiff leg
    assert [e["name"] for e in c["events"]] == ["step_thigh_l", "step_thigh_r"]
    hips = [animation.sample(d, c, t)["hips"][0][1] for t in np.linspace(0, c["duration"], 40)]
    assert 0.005 < max(hips) - min(hips) < 0.15                                 # the weight goes up and down


def test_size_and_speed_change_the_steps():
    small, big = doll("four"), doll("four", 4)
    (a, ia, _), (b, ib, _) = (bake(d, {"id": "w", "type": "walk"}) for d in (small, big))
    assert b["w"]["duration"] > 1.6 * a["w"]["duration"] and ib["w"]["speed"] > ia["w"]["speed"]
    slow, fast = (bake(small, {"id": "w", "type": "walk", "speed": v})[1]["w"] for v in (0.4, 1.4))
    assert fast["stride"] > slow["stride"] and fast["duty"] < slow["duty"]


def test_heavy_lands_deeper_than_light_and_jump_hands_over_to_land():
    d = doll("upright")
    lowest = {}
    for w in (0.0, 1.0):
        clips, _, _ = bake(d, {"id": "jump", "type": "jump"}, {"id": "land", "type": "land"}, style={"weight": w})
        lowest[w] = min(animation.sample(d, clips["land"], t)["hips"][0][1] for t in np.linspace(0, clips["land"]["duration"], 50)), clips["land"]["duration"]
        p, q = animation.sample(d, clips["jump"], 99), animation.sample(d, clips["land"], 0)
        assert max(animation.angle(p[b][1], q[b][1]) for b in p if b != "cape") < 8
    assert lowest[1.0][0] < lowest[0.0][0] and lowest[1.0][1] > lowest[0.0][1]


def test_loose_parts_come_after_the_body():
    d = doll("upright")
    with_, without = (bake(d, {"id": "r", "type": "run", "follow": f})[0]["r"] for f in (1, 0))
    assert swings(d, with_, "cape") > 2 and not any(t["bone"] == "cape" for t in without["tracks"])
    t = np.linspace(0, 1, 201)
    v = np.sin(2 * np.pi * 2 * t)[:, None]
    late = spring(v, 3.0, 1 / 200, True)
    assert abs(late[0] - late[-1]) < 1e-9 and 0 < (np.argmax(late[:100]) - np.argmax(v[:100])) < 50
    once = spring(np.r_[np.zeros(50), np.ones(150)][:, None], 3.0, 1 / 200, False)
    assert once.max() > 1.05 and abs(once[-1, 0] - 1) < 0.3                     # swings past


def test_keys_ease_and_reach():
    d = doll("upright")
    c = {"id": "k", "type": "keys", "keys": [
        {"time": 0, "turn": {"head": [0, 0, 0]}}, {"time": 1, "ease": "cubic_in", "turn": {"head": [0, 40, 0]}, "reach": {"forearm_l": [0, 0.3, -0.35]}}]}
    clip = bake(d, c)[0]["k"]
    rest = [0, 0, 0, 1.0]
    half, full = (animation.angle(rest, animation.sample(d, clip, t)["head"][1]) for t in (0.5, 1))
    assert full == pytest.approx(40, abs=0.2) and half == pytest.approx(5, abs=0.3)
    m, r = asset.bone_matrices(d, animation.sample(d, clip, 1)), asset.bone_matrices(d)
    hand = Body(d).of("arm")[0].tip
    assert np.allclose((m["forearm_l"] @ np.linalg.inv(r["forearm_l"]) @ [*hand, 1])[:3], hand + [0, 0.3, -0.35], atol=0.01)
    for e in EASES:
        assert ease(e, 0) == pytest.approx(0, abs=1e-9) and ease(e, 1) == pytest.approx(1, abs=1e-9)
        assert all(math.isfinite(ease(e, x)) for x in np.linspace(0, 1, 50))


def test_layers_touch_only_their_bones():
    d = doll("upright")
    wave = {"id": "wave", "type": "periodic", "duration": 1, "motions": [{"bones": ["arm_l", "head"], "axis": "z", "degrees": 30}]}
    clips, infos, _ = bake(d, {"id": "walk", "type": "walk"}, wave,
                           {"id": "both", "type": "walk", "layers": [{"use": "wave", "bones": "arm_*"}]},
                           {"id": "half", "type": "walk", "layers": [{"use": "wave", "bones": ["arm_l"], "weight": 0.5, "mode": "add"}]})
    n = infos["both"].get("cycles", 1)
    assert clips["both"]["duration"] == pytest.approx(n * clips["walk"]["duration"])
    for t in (0.1, 0.37):
        a, b = animation.sample(d, clips["walk"], t), animation.sample(d, clips["both"], t)
        assert all(animation.angle(a[x][1], b[x][1]) < 0.3 for x in a if not x.startswith("arm_"))
        assert animation.angle(a["arm_l"][1], b["arm_l"][1]) > 3
    assert not [i for i in animation.check_motion(d, clips["half"]) if i["kind"] == "loop_jump"]


def test_motion_of_another_body(tmp_path):
    src, d = doll("upright"), doll("upright", 2)
    for b in d["bones"]:
        b["id"] = b["id"].replace("thigh", "leg_upper").replace("shin", "leg_lower").replace("forearm", "arm_lower")
        b["parent"] = b["parent"] and b["parent"].replace("thigh", "leg_upper").replace("shin", "leg_lower").replace("forearm", "arm_lower")
    for c in d["cuboids"]:
        c["bone"] = c["bone"].replace("thigh", "leg_upper").replace("shin", "leg_lower").replace("forearm", "arm_lower")
    clip, info, _ = bake(src, {"id": "walk", "type": "walk"})
    (tmp_path / "src" / "animations").mkdir(parents=True)
    asset.save_png(tmp_path / "src" / "textures" / "base.png", np.ones((16, 16, 4)))
    asset.dump(tmp_path / "src" / "model.json", {**src, "animations": {"walk": "animations/walk.json"}})
    asset.dump(tmp_path / "src" / "animations" / "walk.json", clip["walk"])
    made, infos, notes = bake(d, {"id": "w", "type": "retarget", "from": {"asset": str(tmp_path / "src"), "clip": "walk"}})
    assert infos["w"]["size"] == pytest.approx(2) and made["w"]["duration"] == pytest.approx(clip["walk"]["duration"] * math.sqrt(2), abs=0.01)
    assert infos["w"]["foot_slip"] < 0.02 and infos["w"]["foot_sink"] < 0.02
    a = animation.sample(src, clip["walk"], 0.3 * clip["walk"]["duration"])["thigh_l"][1]
    b = animation.sample(d, made["w"], 0.3 * made["w"]["duration"])["leg_upper_l"][1]
    assert animation.angle(a, b) < 4


@pytest.mark.parametrize("change, words", [
    ({"clips": [{"id": "a", "type": "walk"}, {"id": "a", "type": "run"}]}, "twice"), ({"clips": [{"id": "a", "type": "moonwalk"}]}, "moonwalk"),
    ({"clips": [{"id": "a", "type": "walk", "rise": 1}]}, "no meaning"), ({"clips": [{"id": "a", "type": "keys"}]}, "needs 'keys'"),
    ({"clips": [{"id": "a", "type": "walk", "layers": [{"use": "b"}]}]}, "layer"), ({"schemaVersion": 2}, "schemaVersion"),
    ({"clips": [{"id": "a", "type": "walk", "speed": float("nan")}]}, "usable"), ({"clips": [{"id": "../x", "type": "walk"}]}, "does not match"),
    ({"limbs": [{"type": "leg", "bones": ["nose"]}]}, "nose"), ({"clips": [{"id": "a", "type": "periodic", "motions": [{"bones": "nose*", "degrees": 3}]}]}, "nose"),
    ({"clips": [{"id": "a", "type": "jump", "events": [{"time": 9, "name": "x"}]}]}, "after the end")])
def test_wrong_files_say_what_is_wrong(change, words):
    with pytest.raises(ConfigError, match=words):
        d = {"schemaVersion": 1, "clips": [{"id": "a", "type": "idle"}], **change}
        animate.bake(doll("upright"), animate.parse(d))


def test_command_keeps_the_original(tmp_path, capsys):
    root = save(doll("four"), tmp_path / "asset")
    before = (root / "model.json").read_bytes()
    assert cli.main(["animate", "suggest", str(root), "--out", str(tmp_path / "m.yaml")]) == 0
    text = (tmp_path / "m.yaml").read_text("utf-8")
    assert "front_leg_upper_l > front_leg_lower_l" in text
    spec = yaml.safe_load(text)
    (tmp_path / "m.yaml").write_text(yaml.safe_dump({**spec, "clips": [c for c in spec["clips"] if c["id"] in ("walk", "land")]}), "utf-8")
    assert cli.main(["animate", "apply", str(root), str(tmp_path / "m.yaml"), "--out", str(root)]) == 3
    assert cli.main(["animate", "apply", str(root), str(tmp_path / "m.yaml"), "--out", str(tmp_path / "new")]) == 0
    assert cli.main(["animate", "apply", str(root), str(tmp_path / "m.yaml"), "--out", str(tmp_path / "new")]) == 5
    assert (root / "model.json").read_bytes() == before
    assert set(asset.read(tmp_path / "new")["animations"]) == {"walk", "land"} and cli.main(["motion", str(tmp_path / "new")]) == 0
    assert cli.main(["animate", "film", str(tmp_path / "new"), "--clip", "walk", "--out", str(tmp_path / "film"), "--size", "96"]) == 0
    assert Image.open(tmp_path / "film" / "walk.gif").n_frames > 8 and (tmp_path / "film" / "motions.png").is_file()
    assert (tmp_path / "film" / "motions.mp4").is_file() == bool(shutil.which("ffmpeg"))


def test_make_writes_a_motion_file_and_takes_it_back(tmp_path):
    import shapes
    from model_factory import make
    src = shapes.body_file(tmp_path / "m.glb", "upright", 0)
    man, work = make.make(src, height=2, forward="-z", jobs=1, rig="auto", motion="auto")
    assert man["status"] == "ok" and {"idle", "walk", "run", "jump"} <= set(man["animations"])
    assert conf.load(work / "config.yaml")["animate"]["clips"] and (work / "motions" / "walk.gif").is_file()
    assert json.loads(next(work.glob("*.bbmodel")).read_text("utf-8"))["animations"]
    spec = yaml.safe_load((work / "motion.yaml").read_text("utf-8"))
    (work / "motion.yaml").write_text(yaml.safe_dump({**spec, "clips": [{"id": "walk", "type": "walk", "speed": 0.8}]}), "utf-8")
    man, _ = make.make(src, jobs=1)
    assert set(man["animations"]) == {"walk"} and man["animations"]["walk"]["made"]["speed"] == pytest.approx(0.8)


@pytest.mark.skipif(not machine.describe()["can_generate"], reason="needs Blender or the bpy module")
def test_motions_survive_blender(tmp_path):
    from model_factory import generate
    design = {"schemaVersion": 1, "id": "test:post", "title": "t", "unit": "pixel", "size": [20, 20, 8], "source": {"analyzer": "manual"}, "mode": "direct_cuboid", "motion": "motion.yaml",
              "materials": {"stone": {"colour": "#888888"}}, "bones": [{"id": "base"}, {"id": "arm", "parent": "base", "pivot": [0, 16, 0]}],
              "parts": [{"id": "foot", "role": "structure", "bone": "base", "material": "stone", "anchor": "bottom", "shape": {"type": "box", "size": [8, 16, 8]}},
                        {"id": "bar", "role": "structure", "bone": "arm", "material": "stone", "at": [0, 18, 0], "shape": {"type": "box", "size": [20, 4, 4]}}]}
    (tmp_path / "design.yaml").write_text(yaml.safe_dump(design), "utf-8")
    (tmp_path / "motion.yaml").write_text(yaml.safe_dump({"schemaVersion": 1, "clips": [
        {"id": "spin", "type": "periodic", "duration": 2, "motions": [{"bones": "arm", "axis": "y", "spin": True}, {"bones": "arm", "move": [0, 0.1, 0]}],
         "events": [{"time": 1, "name": "half"}]}]}), "utf-8")
    out = tmp_path / "out"
    first = generate.generate(tmp_path / "design.yaml", out, jobs=1)
    assert first["animations"]["spin"]["loop"]
    d, a = asset.read(out / "asset"), asset.read_clip(asset.read(out / "asset"), out / "asset", "spin")
    assert generate.generate(tmp_path / "design.yaml", out, jobs=1)["files"]["blend"]           # an untouched scene is no edited one
    touch = tmp_path / "touch.py"
    touch.write_text("import bpy, sys\np = sys.argv[sys.argv.index('--') + 1]\nbpy.ops.wm.open_mainfile(filepath=p)\nact = bpy.data.actions['spin']\n"
                     "assert act.use_cyclic and len(act.pose_markers) == 1\nbpy.context.scene['seen'] = 1\nbpy.ops.wm.save_as_mainfile(filepath=p)\n", "utf-8")
    r, _ = machine.run_blender(touch, out / "model.blend")
    assert r.returncode == 0, r.stderr
    r = generate.generate(tmp_path / "design.yaml", out, jobs=1, blend="use")
    b = asset.read_clip(asset.read(out / "asset"), out / "asset", "spin")
    assert b["loop"] and b["duration"] == pytest.approx(2, abs=1e-4) and b["events"] == a["events"]
    for t in np.linspace(0, 1.99, 30):
        p, q = (asset.bone_matrices(d, animation.sample(d, c, t)) for c in (a, b))
        assert np.abs(p["arm"] - q["arm"]).max() < 0.01


def test_wings_open_flat_for_flight_however_they_are_held():
    """Wings drawn like a curtain, with the forearm raised, still beat the air with their surface and from the shoulder."""
    from model_factory.body import Body
    from model_factory.motions import Maker
    d = doll("dragon")
    for c in d["cuboids"]:
        if c["bone"].startswith("wing_outer"):              # hangs below its bone and faces forward
            c["center"][1], c["size"] = -4 / 16, [11 / 16, 8 / 16, 1 / 16]
    for b in d["bones"]:
        if b["id"].startswith("wing_outer"):                # the link before it stands up
            b["translation"] = [b["translation"][0] * 0.3, 11 / 16, 0]
    body = Body(d)
    take = Maker(body).fly({})
    surface, height = [], {"wing_inner_r": [], "wing_outer_r": []}
    for s in take.frames:
        Maker(body).pose(s, limbs=False)
        for side in "lr":
            trunk = body.spin["body"]
            surface.append(abs((trunk.T @ body.spin[f"wing_outer_{side}"])[1, 2]))      # its thin side: forward at rest
            reach = trunk.T @ (body.place[f"wing_outer_{side}"] - body.place[f"wing_inner_{side}"])
            assert reach[0] * (1 if side == "r" else -1) > 0.6 * np.linalg.norm(reach)
        for b in height:
            height[b].append((trunk.T @ body.spin[b] @ vec_at(body, b))[1])
    assert min(surface) > 0.6 and np.mean(surface) > 0.8
    assert np.ptp(height["wing_inner_r"]) > 0.5 and np.ptp(height["wing_outer_r"]) > np.ptp(height["wing_inner_r"])
    assert np.allclose(body.spin["wing_outer_l"][1, 1], body.spin["wing_outer_r"][1, 1], atol=1e-6)     # both sides alike


def vec_at(body, bone):
    """Where a wing bone leads to at rest, as a direction."""
    v = body.at["wing_outer_r"] - body.at["wing_inner_r"] if bone == "wing_inner_r" else np.array([1.0, 0, 0])
    return v / np.linalg.norm(v)


# ---------------------------------------------------------------- motions that change the shape

def sized(a, clip, bone, t):
    return np.array(animation.sample(a, clip, t)[bone][2])


def test_a_part_grows_and_goes_away():
    d = doll("upright")
    clips, _, _ = bake(d, {"id": "squash", "type": "keys", "keys": [{"time": 0, "size": {"head": 1}}, {"time": 0.5, "ease": "linear", "size": {"head": [1.2, 0.6, 1.2]}}, {"time": 1, "ease": "linear", "size": {"head": 0}}]},
                       {"id": "pulse", "type": "periodic", "duration": 1, "motions": [{"bones": "head", "size": [0.1, -0.2, 0.1]}]})
    a = asset.hide(d, set())
    assert np.allclose(sized(a, clips["squash"], "head", 0.5), [1.2, 0.6, 1.2], atol=1e-3)
    gone = sized(a, clips["squash"], "head", 1.0)
    assert (gone > 0).all() and (gone < 0.01).all()                 # the game cannot take a size of zero
    ys = [sized(a, clips["pulse"], "head", t)[1] for t in np.linspace(0, 1, 41)]
    assert min(ys) == pytest.approx(0.8, abs=0.01) and max(ys) == pytest.approx(1.2, abs=0.01)


def test_another_form_shows_only_where_it_is_asked_for():
    d = doll("upright")
    spec = {"schemaVersion": 1, "hidden": ["head"], "clips": [
        {"id": "idle", "type": "idle"}, {"id": "roll", "type": "keys", "loop": True, "speed": 3, "energy": 0.5, "show": ["head"], "keys": [{"time": 0}, {"time": 0.5, "ease": "linear", "turn": {"head": [-360, 0, 0]}}]}]}
    animate.parse(spec)
    clips, infos, _ = animate.bake(d, spec)
    a = asset.hide(d, {"head"})
    assert (sized(a, clips["idle"], "head", 0.3) < 0.01).all() and np.allclose(sized(a, clips["roll"], "head", 0.3), 1)
    assert infos["roll"]["speed"] == 3
    half = asset.bone_matrices(a, animation.sample(a, clips["roll"], 0.25))["head"][:3, :3]
    assert half[1, 1] == pytest.approx(-1, abs=0.01)                # a whole turn stays a whole turn, however little energy there is


@pytest.mark.skipif(not machine.describe()["can_generate"], reason="needs Blender or the bpy module")
def test_another_form_is_built_hidden_at_its_real_size(tmp_path):
    from model_factory import generate
    from model_factory.errors import FactoryError
    design = {"schemaVersion": 1, "id": "test:form", "title": "t", "unit": "pixel", "size": [8, 16, 8], "source": {"analyzer": "manual"}, "mode": "direct_cuboid",
              "materials": {"stone": {"colour": "#888888"}}, "bones": [{"id": "root"}, {"id": "body", "parent": "root", "pivot": [0, 8, 0]}, {"id": "ball", "parent": "root", "pivot": [0, 6, 0], "hidden": True}],
              "parts": [{"id": "block", "role": "structure", "bone": "body", "material": "stone", "anchor": "bottom", "shape": {"type": "box", "size": [8, 16, 8]}},
                        {"id": "round", "role": "structure", "bone": "ball", "material": "stone", "anchor": "bottom", "shape": {"type": "box", "size": [24, 12, 12]}}]}
    (tmp_path / "design.yaml").write_text(yaml.safe_dump(design), "utf-8")
    with pytest.raises(FactoryError, match="need a motion file"):      # nothing would ever show it
        generate.generate(tmp_path / "design.yaml", tmp_path / "no", jobs=1)
    (tmp_path / "design.yaml").write_text(yaml.safe_dump({**design, "motion": "motion.yaml"}), "utf-8")
    (tmp_path / "motion.yaml").write_text(yaml.safe_dump({"schemaVersion": 1, "clips": [{"id": "idle", "type": "idle"}, {"id": "run", "type": "keys", "loop": True, "speed": 3, "show": ["ball"], "hide": ["body"],
        "keys": [{"time": 0}, {"time": 0.5, "ease": "linear", "turn": {"ball": [-360, 0, 0]}}]}]}), "utf-8")
    out = tmp_path / "out"
    generate.generate(tmp_path / "design.yaml", out, jobs=1)
    d = asset.read(out / "asset")
    low = asset.bone_matrices(d)["ball"]
    assert abs(np.linalg.det(low[:3, :3])) < 1e-6
    run = asset.read_clip(d, out / "asset", "run")
    pose = animation.sample(d, run, 0.2)
    assert np.allclose(pose["ball"][2], 1, atol=1e-3) and max(pose["body"][2]) < 0.01
    full = {c["id"]: c for c in d["cuboids"]}
    assert max(max(c["size"]) for c in full.values()) == pytest.approx(1.5, abs=1e-3)      # the hidden form keeps its real size in the file
