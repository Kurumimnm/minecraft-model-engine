"""Stands in for `claude` in the tests: it speaks the same stream, but its answers are fixed. It shows that the program around
it works, and nothing about how well Claude designs. FAKE_CLAUDE is a folder with its settings and what it was asked."""
import json
import os
import re
import sys
import time
from pathlib import Path

import yaml

place = Path(os.environ["FAKE_CLAUDE"])
conf = json.loads((place / "conf.json").read_text("utf-8")) if (place / "conf.json").is_file() else {}
args = sys.argv[1:]
sys.stdout.reconfigure(encoding="utf-8")                        # as the real one, also on Windows


def say(x):
    print(json.dumps(x, ensure_ascii=False), flush=True)


def use(tool, file):
    say({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": tool, "input": {"file_path": str(Path.cwd() / file)}}]}})
    time.sleep(conf.get("slow", 0))


if args[:2] == ["auth", "status"]:
    say({"loggedIn": conf.get("login", True)})
    raise SystemExit(0 if conf.get("login", True) else 1)
if args[:2] == ["auth", "login"]:
    (place / "conf.json").write_text(json.dumps({**conf, "login": True}), "utf-8")
    raise SystemExit
if args == ["--help"]:
    print("--permission-prompts <mode>" if conf.get("new", True) else "--resume")
    raise SystemExit
assert ("--permission-prompts" in args) == conf.get("new", True)
assert args[0] == "-p" and "Bash" not in args[args.index("--tools") + 1] and "--strict-mcp-config" in args
assert not any("\n" in x for x in args)                         # a .cmd on Windows would lose the rest
assert "許可" in args[args.index("--append-system-prompt") + 1]
assert "ANTHROPIC_API_KEY" not in os.environ
text = sys.stdin.buffer.read().decode("utf-8")
kind = ("start" if "熟練" in text else "again" if "検査した結果" in text else "look" if "設計どおりに" in text else "final" if "Blenderで造形し" in text
        else "move" if "次は動きです" in text else "watch" if "動きを絵にしました" in text else "dress" if "次は" in text and "演出にしたか" in text else "listen" if "音を作りました" in text else "decide" if "何も変わっていません" in text else "ask")
resumed = args[args.index("--resume") + 1] if "--resume" in args else None
with open(place / "asked.jsonl", "a", encoding="utf-8") as f:
    f.write(json.dumps({"kind": kind, "resumed": resumed, "text": text}, ensure_ascii=False) + "\n")
asked = [json.loads(x)["kind"] for x in (place / "asked.jsonl").read_text("utf-8").splitlines()]
say({"type": "system", "subtype": "init", "session_id": "s1"})
fail = conf.get("fail", {}).pop(kind, None)
if fail:
    (place / "conf.json").write_text(json.dumps(conf), "utf-8")
    say({"type": "result", "is_error": True, "result": fail, "session_id": "s1"})
    raise SystemExit(1)
out = Path("design.yaml")


def design():
    brief = json.loads(Path("brief.json").read_text("utf-8"))
    d = yaml.safe_load((place / "design.yaml").read_text("utf-8"))
    return {**d, "id": brief["id"], "source": brief["source"], "assumptions": [{"about": "back", "decision": "like the front"}]}


def write(d, tool):
    use(tool, out)
    out.write_text(yaml.safe_dump(d, allow_unicode=True, sort_keys=False), "utf-8")


said = "DESIGN_IS_GOOD"
if kind in conf.get("hesitate", []):                            # as the real one sometimes does
    said = "ファイルを書いてもよろしいですか？"
elif kind == "start" or kind == "decide" and not out.is_file():
    use("Read", "brief.json")
    for p in sorted(Path("source").glob("*.png")):
        use("Read", p)
    use("Write", "concept.md")
    idea = place / "concept.md"
    Path("concept.md").write_text(idea.read_text("utf-8") if idea.is_file() else "## これは何か\n- 灯りの付いた柱\n\n## 自分で決めたこと\n- 色は灰色にした\n", "utf-8")
    write({**design(), **({"size": "big"} if conf.get("broken") else {})}, "Write")
    said = "資料の形と色から設計しました。"
elif kind == "move" or kind == "decide" and asked[-2] == "move":
    use("Write", "motion.yaml")
    Path("motion.yaml").write_text((place / "motion.yaml").read_text("utf-8"), "utf-8")
    said = "動きを書きました。"
elif kind == "dress":
    for n in ("effects", "sounds", "mob"):
        if f"■ {n}.yaml" in text:
            assert Path("guide", f"{n.upper()}.md").is_file() and Path("guide", f"{n}.schema.json").is_file()
            use("Write", f"{n}.yaml")
            Path(f"{n}.yaml").write_text((place / f"{n}.yaml").read_text("utf-8"), "utf-8")
    said = "エフェクトと音を書きました。"
elif kind == "decide":
    pass
elif kind == "again":
    d = design()
    if conf.get("repaint"):
        next(iter(d["materials"].values()))["colour"] = "#aa8855"
    write(d, "Edit")
    said = "大きさの書き方を直しました。"
else:
    for p in re.findall(r"^- (\S+\.png)$", text, re.M):
        assert Path(p).is_file(), p
        use("Read", p)
    if not conf.get("keep") and (kind == "ask" or kind == "look" and asked.count("look") == 1):
        d = yaml.safe_load(out.read_text("utf-8"))
        m = list(d["materials"].values())[-1]
        m["colour"] = "#3366cc" if kind == "ask" else "#998877"
        write(d, "Edit")
        said = "色を直しました。"
say({"type": "assistant", "message": {"content": [{"type": "text", "text": said}]}})
say({"type": "result", "is_error": False, "result": said, "session_id": "s1"})
