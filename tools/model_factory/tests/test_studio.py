import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
import pytest
import yaml

from model_factory import asset, cli, designer, machine, studio

blender = pytest.mark.skipif(not machine.describe()["can_generate"], reason="needs Blender or the bpy module")

PARTS = {"schemaVersion": 1, "title": "t", "unit": "pixel", "size": [8, 20, 8], "mode": "direct_cuboid",
         "materials": {"stone": {"colour": "#888888"}, "lamp": {"colour": "#ffcc66", "glow": 1}},
         "parts": [{"id": "post", "role": "structure", "material": "stone", "anchor": "bottom", "shape": {"type": "box", "size": [8, 16, 8]}},
                   {"id": "light", "role": "detail", "material": "lamp", "at": [0, 18, 0], "shape": {"type": "box", "size": [4, 4, 4]}}]}


@pytest.fixture
def fake(tmp_path, monkeypatch):
    place = tmp_path / "fake"
    place.mkdir()
    (place / "design.yaml").write_text(yaml.safe_dump(PARTS), "utf-8")
    here = Path(__file__).with_name("fake_claude.py")
    if sys.platform == "win32":
        exe = place / "claude.cmd"
        exe.write_text(f'@"{sys.executable}" "{here}" %*\r\n', "utf-8")
    else:
        exe = place / "claude"
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{here}" "$@"\n', "utf-8")
        exe.chmod(0o755)
    monkeypatch.setenv("FAKE_CLAUDE", str(place))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "must-not-be-used")
    monkeypatch.setenv("PATH", f"{place}{os.pathsep}{os.environ['PATH']}")
    return place


def conf(place, **x):
    (place / "conf.json").write_text(json.dumps(x), "utf-8")


def asked(place):
    f = place / "asked.jsonl"
    return [json.loads(x) for x in f.read_text("utf-8").splitlines()] if f.is_file() else []


def run(out, *more):
    return cli.main(["pipeline", "--out", str(out), "--jobs", "1", "--auto", *more])


@blender
def test_from_words_to_a_model_without_a_hand(tmp_path, fake):
    conf(fake, broken=True)
    out = tmp_path / "out"
    assert run(out, "--text", "石の柱。上が光る", "--id", "test:post") in (0, 10)
    kinds = [x["kind"] for x in asked(fake)]
    assert kinds[:4] == ["start", "again", "look", "look"]          # a wrong design is corrected, then it looks until nothing is left
    assert [x["resumed"] for x in asked(fake)[:2]] == [None, "s1"]
    assert "石の柱" in (out / "brief/brief.json").read_text("utf-8")
    s = json.loads((out / "pipeline.json").read_text("utf-8"))
    assert s["finished"] and s["steps"]["inspect"]["status"] == "done"
    assert (out / "brief/draft/sides.png").is_file() and len(list((out / "brief/history").glob("*.yaml"))) >= 2
    assert (out / "model/pack/pack.mcmeta").is_file()

    n = len(asked(fake))
    assert run(out) in (0, 10) and len(asked(fake)) == n            # nothing left to do: nothing is asked again

    assert run(out, "--ask", "石を青くして") in (0, 10)
    new = asked(fake)[n:]
    assert new[0]["kind"] == "ask" and "石を青くして" in new[0]["text"]
    assert yaml.safe_load((out / "brief/design.yaml").read_text("utf-8"))["materials"]["stone"]["colour"] == "#3366cc"
    assert json.loads((out / "pipeline.json").read_text("utf-8"))["answer"]["changed"]


@blender
def test_goes_on_after_an_interruption(tmp_path, fake):
    conf(fake, fail={"look": "You've hit your session limit"})
    out = tmp_path / "out"
    assert run(out, "--text", "石の柱", "--id", "test:post") not in (0, 10)
    assert "session limit" in json.loads((out / "pipeline.json").read_text("utf-8"))["steps"]["design"]["error"]
    assert run(out) in (0, 10)
    assert [x["kind"] for x in asked(fake)].count("start") == 1      # the design that was there is used


def test_a_design_that_never_passes_stops(tmp_path, fake):
    (fake / "design.yaml").write_text(yaml.safe_dump({**PARTS, "parts": []}), "utf-8")
    assert run(tmp_path / "out", "--text", "x", "--id", "test:post") not in (0, 10)
    assert [x["kind"] for x in asked(fake)] == ["start"] + ["again"] * designer.REPAIRS


@pytest.fixture
def web(tmp_path, fake):
    s = studio.Studio(tmp_path / "home")
    server = studio.Server(("127.0.0.1", 0), studio.handler(s))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]

    def call(path, data=None, key=s.key, **head):
        if data is not None:
            head = {"X-Studio": "1", **head}
            data = data if isinstance(data, bytes) else json.dumps(data).encode()
        r = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data, {"Cookie": f"studio_{port}={key}", **{k.replace("_", "-"): v for k, v in head.items()}})
        try:
            with urllib.request.urlopen(r, timeout=60) as a:
                b = a.read()
                return a.status, json.loads(b) if "json" in a.headers["Content-Type"] else b
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")
    call.studio = s
    yield call
    s.close()
    server.shutdown()
    server.server_close()


def until(call, name, *states, seconds=240):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        d = call(f"/project/{name}")[1]
        if d["status"] in states:
            return d
        time.sleep(0.2)
    raise AssertionError(f"{d['status']}: {d['log'][-20:]}")


def test_only_this_page_is_answered(web, tmp_path):
    assert web("/api/state")[0] == 200 and web("/")[0] == 200
    assert web("/api/state", key="wrong")[0] == 403 and web("/", key="")[0] == 403
    assert web("/api/state", Host="evil.example")[0] == 403          # a name that somebody points at this computer
    assert web("/create", {"id": "a"}, X_Studio="")[0] == 403
    name = web("/create", {"id": "a", "settings": {"text": "x"}})[1]["name"]
    (tmp_path / "home" / "secret.png").write_bytes(b"x")
    for p in ("../secret.png", "%2e%2e/secret.png", "..%2fsecret.png", "studio.json", "input/../../secret.png"):
        assert web(f"/files/{name}/{p}")[0] == 404, p
    assert web("/project/..")[0] == 404 and web("/download/../pack.zip")[0] == 404


def test_what_is_put_in_is_checked(web, tmp_path):
    for bad in ({"height": 99}, {"quality": "x"}, {"rounds": 50}, {"forward": "--write"}, {"project": str(tmp_path / "nowhere")}):
        assert web("/create", {"id": "a", "settings": bad})[0] == 400, bad
    name = web("/create", {"id": "a"})[1]["name"]
    assert web("/create", {"id": "a"})[1]["name"] == f"{name}-2"     # never over another one
    assert web(f"/start/{name}", {})[0] == 400                       # nothing to go by
    assert web(f"/upload/{name}?title=x.exe", b"x")[0] == 400 and web(f"/upload/{name}?title=x.png&view=up", b"x")[0] == 400
    assert web(f"/upload/{name}?title=../../a.glb", b"x")[1] == {"file": "01.glb"}
    assert web(f"/upload/{name}?title=b.png", b"x")[0] == 200
    assert web(f"/start/{name}", {})[0] == 400                       # a model and a picture
    assert web(f"/play/{name}", {})[0] == 409 and web(f"/download/{name}/glb")[0] == 404


def test_claude_has_to_be_there(web, fake):
    conf(fake, login=False)
    name = web("/create", {"id": "a", "settings": {"text": "x"}})[1]["name"]
    assert web(f"/start/{name}", {})[0] == 409
    assert web("/login", {})[0] == 200
    web.studio.login.wait(30)
    assert web(f"/start/{name}", {})[0] == 200
    web(f"/stop/{name}", {})


@blender
def test_picture_to_download_in_the_page(web, tmp_path):
    a = np.zeros((80, 60, 4))
    a[10:70, 15:45] = [0.5, 0.5, 0.5, 1]
    asset.save_png(tmp_path / "a.png", a)
    name = web("/create", {"id": "post", "settings": {"title": "柱", "text": "-石の柱", "height": 1.25, "rounds": 1}})[1]["name"]
    assert web(f"/upload/{name}?title=a.png&view=front", (tmp_path / "a.png").read_bytes())[0] == 200
    assert web(f"/start/{name}", {})[0] == 200 and web(f"/start/{name}", {})[0] == 409
    d = until(web, name, "done", "failed")
    assert d["status"] == "done", d["log"]
    assert d["counts"]["cuboids"] >= 2 and {"pack.zip", "bbmodel", "glb", "design"} <= set(d["downloads"])
    assert d["pictures"]["original"] and d["pictures"]["draft"] and d["pictures"]["result"]
    for p in sum(d["pictures"].values(), []):
        assert web(f"/files/{name}/{p}")[0] == 200
    assert web(f"/download/{name}/pack.zip")[1][:2] == b"PK" and web(f"/download/{name}/glb")[1][:4] == b"glTF"
    lines = studio.scene(tmp_path / "home" / name / "work/model/asset", "studio_x")
    assert lines[0] == "packs studio_x" and lines[-1] == "play" and any("/summon" in x for x in lines)


@blender
def test_stop_and_go_on(web, fake):
    conf(fake, slow=1.5)
    name = web("/create", {"id": "post", "settings": {"text": "石の柱", "rounds": 0}})[1]["name"]
    other = web("/create", {"id": "post", "settings": {"text": "石の柱", "rounds": 0}})[1]["name"]
    web(f"/start/{name}", {}), web(f"/start/{other}", {})
    end = time.monotonic() + 60
    while not asked(fake) and time.monotonic() < end:
        time.sleep(0.1)
    assert web(f"/project/{other}")[1]["status"] == "queued"         # one at a time
    web(f"/stop/{other}", {}), web(f"/stop/{name}", {})
    d = until(web, name, "stopped", "failed", "done", seconds=20)
    assert d["status"] == "stopped" and not d["error"]
    conf(fake)
    web(f"/start/{name}", {})
    assert until(web, name, "done", "failed")["status"] == "done"


@blender
def test_a_wish_is_taken_up_again(web, fake):
    name = web("/create", {"id": "post", "settings": {"text": "石の柱", "rounds": 0}})[1]["name"]
    assert web(f"/ask/{name}", {"text": "  "})[0] == 400
    web(f"/start/{name}", {})
    assert until(web, name, "done", "failed")["status"] == "done"
    conf(fake, fail={"ask": "You've hit your session limit"})
    web(f"/ask/{name}", {"text": "青く"})
    d = until(web, name, "done", "failed")
    assert d["status"] == "failed" and "session limit" in d["error"] and d["downloads"]     # the model is still there
    web(f"/start/{name}", {})
    assert until(web, name, "done", "failed")["status"] == "done"
    assert [x["kind"] for x in asked(fake)].count("ask") == 2
    web(f"/start/{name}", {})
    until(web, name, "done", "failed")
    assert [x["kind"] for x in asked(fake)].count("ask") == 2


@blender
def test_a_design_that_cannot_be_built_goes_back(tmp_path, fake, monkeypatch):
    from model_factory import errors, generate
    real, calls = generate.generate, []

    def once(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise errors.DesignError("no room on the texture")
        return real(*a, **k)
    monkeypatch.setattr(generate, "generate", once)
    conf(fake, repaint=True)
    assert run(tmp_path / "out", "--text", "石の柱", "--id", "test:post", "--rounds", "0") in (0, 10)
    assert asked(fake)[1]["kind"] == "again" and "no room on the texture" in asked(fake)[1]["text"]


def test_a_file_that_is_not_there_is_named(tmp_path, fake):
    (fake / "design.yaml").write_text(yaml.safe_dump({**PARTS, "motion": "moves.yaml"}), "utf-8")
    assert run(tmp_path / "out", "--text", "x", "--id", "test:post", "--rounds", "0") == 4
    assert "motion の行を消して" in asked(fake)[1]["text"]
    assert "motion:" not in (tmp_path / "out/brief/guide/design.yaml").read_text("utf-8")


def test_the_last_look_without_the_page(tmp_path, fake, monkeypatch, capsys):
    """Everything around the game; a small program stands in for Minecraft."""
    assert cli.main(["play", str(tmp_path)]) == 3
    if sys.platform == "win32":
        return
    repo, work = tmp_path / "repo", tmp_path / "work_cuboid"
    (tmp_path / "work.glb").write_bytes((designer.REPO / "examples/mymod/prototype/robot.glb").read_bytes())
    (repo / "run").mkdir(parents=True)
    w = repo / "gradlew"
    w.write_text('#!/bin/sh\necho CHECK now playing\nsleep 30; :\n', "utf-8")
    w.chmod(0o755)
    assert cli.main(["make", str(tmp_path / "work.glb"), "--jobs", "1"]) in (0, 10)
    for p in (work / "pack").rglob("hitbox.json"):
        p.unlink()                                                # as made before there were any
    monkeypatch.setattr(designer, "REPO", repo)
    assert cli.main(["play", str(work)]) == 0
    shown = next((repo / "run/resourcepacks").iterdir())
    assert len(list(shown.rglob("hitbox.json"))) == 2 and not list((work / "pack").rglob("hitbox.json"))
    assert json.loads((shown / "pack.mcmeta").read_text("utf-8"))["pack"]["min_format"] >= 82
    assert not (repo / "run/saves").exists()                      # a folder there would pass for a world
    assert '"playing"' in capsys.readouterr().out
    assert cli.main(["play", str(work)]) == 3                     # it is open already
    os.killpg(int((repo / "run/playing.pid").read_text()), 15)
    w.write_text("#!/bin/sh\necho FAILURE: no Java\nexit 1\n", "utf-8")
    time.sleep(1)
    assert cli.main(["play", str(work)]) == 1


WALKER = {"schemaVersion": 1, "title": "t", "unit": "pixel", "size": [8, 16, 8], "mode": "direct_cuboid", "materials": {"stone": {"colour": "#888888"}, "lamp": {"colour": "#ffcc66"}},
          "bones": [{"id": "root"}, {"id": "body", "parent": "root", "pivot": [0, 8, 0]}, {"id": "ball", "parent": "root", "pivot": [0, 4, 0], "hidden": True}],
          "parts": [{"id": "block", "role": "structure", "bone": "body", "material": "stone", "anchor": "bottom", "shape": {"type": "box", "size": [8, 16, 8]}},
                    {"id": "round", "role": "structure", "bone": "ball", "material": "lamp", "anchor": "bottom", "shape": {"type": "box", "size": [8, 8, 8]}}]}
ROLL = {"schemaVersion": 1, "clips": [{"id": "idle", "type": "idle"},
                                      {"id": "run", "type": "keys", "loop": True, "speed": 4, "show": ["ball"], "hide": ["body"], "keys": [{"time": 0}, {"time": 0.5, "ease": "linear", "turn": {"ball": [-360, 0, 0]}}]}]}


def brief(out):
    assert cli.main(["pipeline", "--out", str(out), "--jobs", "1", "--text", "箱。急ぐと転がる", "--id", "test:roll", "--until", "brief"]) in (0, 10)
    return out / "brief"


def test_goes_on_by_itself_when_it_is_asked_something(tmp_path, fake):
    """A question or a request for permission in place of a file does not stop anything."""
    (fake / "design.yaml").write_text(yaml.safe_dump({**WALKER, "motion": "motion.yaml"}), "utf-8")     # named before it is there
    (fake / "motion.yaml").write_text(yaml.safe_dump(ROLL), "utf-8")
    conf(fake, hesitate=["start", "move", "look"], new=False)
    b = brief(tmp_path / "out")
    designer.Designer(b, 1).write()
    kinds = [x["kind"] for x in asked(fake)]
    assert kinds == ["start", "again", "look", "decide", "move", "decide", "watch"]
    d = yaml.safe_load((b / "design.yaml").read_text("utf-8"))
    assert d["motion"] == "motion.yaml" and not designer.unfinished(b)
    assert {p.stem for p in (b / "draft/motion").glob("*.png")} == {"idle", "run"}
    facts = asked(fake)[-1]["text"]
    assert "run: 0.50秒、繰り返し、秒速4ブロック" in facts and int(facts.split("run: ")[1].split("変化 ")[1].split("%")[0]) >= 30


def test_motions_that_do_not_fit_go_back(tmp_path, fake):
    (fake / "design.yaml").write_text(yaml.safe_dump(WALKER), "utf-8")
    (fake / "motion.yaml").write_text(yaml.safe_dump({**ROLL, "clips": ROLL["clips"][:1]}), "utf-8")     # never shows the ball
    b = brief(tmp_path / "out")
    with pytest.raises(designer.DesignError, match="ball"):
        designer.Designer(b, 1).write()
    assert designer.unfinished(b)
    again = [x["text"] for x in asked(fake) if x["kind"] == "again"]
    assert len(again) == designer.REPAIRS and "not shown by any clip" in again[0]
    (b / "motion.yaml").write_text(yaml.safe_dump(ROLL), "utf-8")
    n = len(asked(fake))
    designer.Designer(b, 1).write()                                 # goes on with the motions, the shape is settled
    assert [x["kind"] for x in asked(fake)[n:]] == ["watch"] and not designer.unfinished(b)


def test_another_design_from_the_same_things(web, fake):
    name = web("/create", {"id": "post", "settings": {"moves": "丸まって転がる", "motion": False, "rounds": 0}})[1]["name"]
    p = web.studio.project(name)
    assert any("動きの希望: 丸まって転がる" in x for x in p.command())
    web.studio.start = lambda p, ask=None: {}
    made = web(f"/again/{name}", {})
    assert made[0] == 200 and made[1]["name"] != name
    a, b = web(f"/project/{name}")[1], web(f"/project/{made[1]['name']}")[1]
    assert a["settings"] == b["settings"] and a["title"] == b["title"]
    (p.work / "brief").mkdir(parents=True)
    (p.work / "brief/concept.md").write_text("## これは何か", "utf-8")
    assert web(f"/project/{name}")[1]["concept"] == "## これは何か"


def test_a_file_that_is_being_replaced_is_read_a_moment_later(web, monkeypatch):
    """As on Windows, where a file is refused while another thread replaces it."""
    name = web("/create", {"id": "post", "settings": {"text": "x"}})[1]["name"]
    real, left = Path.read_text, [3]

    def refused(self, *a, **k):
        if self.name == "studio.json" and left[0]:
            left[0] -= 1
            raise PermissionError(13, "in use")
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "read_text", refused)
    assert web(f"/project/{name}")[1]["id"] == "local:post" and not left[0]


def test_the_end_is_told_together_with_its_reason(web, monkeypatch):
    """The work may end while the answer is being put together."""
    name = web("/create", {"id": "post", "settings": {"text": "x"}})[1]["name"]
    s, p = web.studio, web.studio.project(name)
    real = s.status

    def status(q):
        p.save({**p.about(), "error": "session limit"})
        return real(q)
    monkeypatch.setattr(s, "status", status)
    d = web(f"/project/{name}")[1]
    assert d["status"] == "failed" and d["error"] == "session limit"


def test_a_correction_shows_what_is_wrong(web, fake, tmp_path):
    """Pictures come with a wish, are kept as plain pictures, and Claude is told to look at them first."""
    from PIL import Image
    name = web("/create", {"id": "post", "settings": {"text": "柱", "height": 1}})[1]["name"]
    Image.new("RGB", (40, 30), "red").save(tmp_path / "a.jpg")
    assert web(f"/wish/{name}", b"<svg onload=alert(1)>")[0] == 400
    assert web(f"/wish/{name}", (tmp_path / "a.jpg").read_bytes()) == (200, {"file": "0001.png"})
    assert web(f"/wish/{name}", (tmp_path / "a.jpg").read_bytes()) == (200, {"file": "0002.png"})
    p = web.studio.project(name)
    assert web(f"/ask/{name}", {"text": "色を青く", "pictures": ["../studio.json"]})[0] == 400
    assert web(f"/ask/{name}", {"text": "色を青く", "pictures": ["0009.png"]})[0] == 400
    args = p.command({"text": "色を青く", "pictures": ["0001.png", "0002.png"]})
    assert "--ask=色を青く" in args and f"--ask-picture={p.folder / 'wish' / '0002.png'}" in args
    run(tmp_path / "out", "--text", "柱", "--id", "test:post", "--until", "brief")
    b = tmp_path / "out" / "brief"
    source = json.loads((b / "brief.json").read_text("utf-8"))["source"]
    (b / "design.yaml").write_text(yaml.safe_dump({**PARTS, "id": "test:post", "source": source, "assumptions": [{"about": "back", "decision": "like the front"}]}), "utf-8")
    d = designer.Designer(b)
    assert d.change(tmp_path / "nothing", "色を青く", [p.folder / "wish" / "0001.png"])
    said = next(x["text"] for x in asked(fake) if x["kind"] == "ask")
    assert "wish/01.png" in said and said.index("wish/01.png") < said.index("今の見た目")
    with pytest.raises(designer.InputError):
        d.change(tmp_path / "nothing", "色", [tmp_path / "fake" / "design.yaml"])


def test_the_model_can_be_turned_around_in_the_page(web):
    """What the page draws is the model of the game: the same corners in every motion, and the same boxes."""
    import shutil

    from model_factory import animation, hitbox, view3d
    name = web("/create", {"id": "post", "settings": {"text": "柱", "height": 1}})[1]["name"]
    assert web(f"/view/{name}")[0] == 404
    root = web.studio.project(name).work / "model/asset"
    shutil.copytree(designer.REPO / "examples/mymod/src/main/resources/assets/mymod/model_engine/robot", root)
    (root / "hitbox.json").unlink()
    code, x = web(f"/view/{name}")
    d = asset.read(root)
    assert code == 200 and x == json.loads(view3d.text(root)) and set(x["clips"]) == set(d["animations"])
    clip = asset.read_clip(d, root, "move")
    c = x["clips"]["move"]
    k = c["count"] // 2
    m = np.array(c["frames"]).reshape(c["count"], x["bones"], 3, 4)[k]
    got = []
    for p in x["parts"]:
        q, b, w = np.array(p["position"]).reshape(-1, 3), np.array(p["bone"]).reshape(-1, 4), np.array(p["weight"]).reshape(-1, 4)
        got.append(np.einsum("vk,vkij,vj->vi", w, m[b], np.c_[q, np.ones(len(q))]))
        assert p["texture"].startswith("data:image/png;base64,") and len(p["uv"]) == 2 * len(q)
    got = np.concatenate(got)
    want = asset.soup(d, root, animation.sample(d, {**clip, "loop": False}, clip["duration"] * k / (c["count"] - 1))).tri.reshape(-1, 3)
    assert len(got) == len(want) and np.allclose(got[np.lexsort(got.round(2).T)].mean(0), want.mean(0), atol=2e-3)
    assert np.allclose([got.min(0), got.max(0)], [want.min(0), want.max(0)], atol=3e-3)
    assert x["hitbox"] == json.loads(json.dumps(hitbox.make(d, {n: asset.read_clip(d, root, n) for n in d["animations"]})))


@blender
def test_effects_and_sounds_are_written_and_can_be_corrected(web, fake):
    (fake / "design.yaml").write_text(yaml.safe_dump(WALKER), "utf-8")
    (fake / "motion.yaml").write_text(yaml.safe_dump(ROLL), "utf-8")
    (fake / "effects.yaml").write_text(yaml.safe_dump({"schemaVersion": 1, "effects": [{"id": "puff", "layers": [{"use": "dust"}]}], "timelines": [{"id": "run", "clip": "run", "events": [{"at": 0, "effect": "puff"}]}]}), "utf-8")
    (fake / "sounds.yaml").write_text(yaml.safe_dump({"schemaVersion": 1, "sounds": [{"id": "roll", "seconds": 0.3, "variants": 2, "layers": [{"use": "rumble"}]}], "plays": [{"clip": "run", "sound": "roll"}]}), "utf-8")
    (fake / "mob.yaml").write_text("schemaVersion: 1\nkind: hostile\n", "utf-8")
    name = web("/create", {"id": "post", "settings": {"text": "石の柱", "rounds": 1, "effects": "auto", "sounds": "低い音 x.yaml", "mob": "auto"}})[1]["name"]
    web(f"/start/{name}", {})
    d = until(web, name, "done", "failed")
    assert d["status"] == "done", d["error"]
    said = asked(fake)
    dress = next(x["text"] for x in said if x["kind"] == "dress")
    assert "run:" in dress and "おまかせ" in dress and "低い音 x.yaml" in dress and [x["kind"] for x in said].count("listen") == 1
    s = d["sounds"]["sounds"]["roll"]
    assert s["clips"] == ["run"] and len(s["files"]) == 2 and d["pictures"]["effects"]
    assert web(f"/files/{name}/{s['files'][1]}")[1][:4] == b"RIFF"
    pack = web.studio.project(name).work / "model/pack"
    assert list(pack.glob("data/local/model_engine/post/run.timeline.json")) and list(pack.glob("assets/local.post/sounds/roll_2.ogg"))
    # as a mob: written by Claude, changed by a person without asking Claude
    assert d["mob"]["settings"]["kind"] == "hostile" and "■ mob.yaml" in dress
    n = len(asked(fake))
    assert web(f"/mob/{name}", {"settings": {"health": 0}})[0] == 400
    assert web(f"/mob/{name}", {"settings": {"health": 77}})[0] == 200
    time.sleep(0.3)
    d = until(web, name, "done", "failed")
    assert d["mob"]["settings"]["health"] == 77 and d["mob"]["settings"]["kind"] == "hostile" and d["mob"]["mine"] == {"health": 77} and len(asked(fake)) == n
    assert web(f"/place/{name}", {"project": "/no/such/folder"})[0] == 400
    # an effect that does not fit is sent back, like a wrong design
    b = web.studio.project(name).work / "brief"
    (b / "sounds.yaml").write_text((b / "sounds.yaml").read_text("utf-8").replace("run", "fly"), "utf-8")
    assert "fly" in designer.Designer(b)._problems()[1]
