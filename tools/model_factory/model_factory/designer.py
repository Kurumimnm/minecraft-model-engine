"""Lets Claude Code write the design without anybody typing: it writes, the design is checked and drawn, it looks, it corrects.

Claude Code is started as a program (`claude -p`) with the login of this computer, so it counts against the person's Claude
plan. An API key in the environment is left out, so nothing is charged by use. It can only read and write files of the brief
folder: no commands, no network tools, no MCP servers. Nothing here runs unless somebody asked for it in this very call.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import numpy as np

from . import asset, paint, primitives, reference
from . import design as ds
from .errors import DesignError, FactoryError, InputError
from .render import Frame, Soup, render

log = logging.getLogger("model_factory")
REPO = Path(__file__).resolve().parents[3]
GUIDE = ("docs/DESIGN.md", "schemas/model_engine/v1/design.schema.json", "examples/designs/lantern_walker/design.yaml")
TOOLS = "Read,Write,Edit,Glob,Grep"
ROUNDS, REPAIRS = 2, 4
DONE = "DESIGN_IS_GOOD"
KEYS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
PLACES = ("~/.local/bin", "~/.claude/local", "/opt/homebrew/bin", "/usr/local/bin", "~/.npm-global/bin")

START = """あなたはMinecraftのモデルを設計する熟練の3Dデザイナーです。今いるフォルダーに、依頼の資料があります。

最初に次を読んでください。
- brief.json（依頼の内容。rules も守る）
- source/ の絵を、目盛り入り（*_ruler.png）も含めて全部
- guide/DESIGN.md（設計データの書き方）、guide/design.schema.json（項目の正式な定義）、guide/design.yaml（完成した例。形は真似しない）

読んだら、このフォルダーに design.yaml を書いてください。書いてよいのは design.yaml だけです。コマンドは使えません。検査と描画はこちらで行い、結果をあとで渡します。

大切にすること:
- 表面をなぞらず、自然で美しいMinecraftのモデルとして設計する。輪郭、比率、配色、飾りを尊重し、特徴を1つも省略しない。
- 大きな塊は箱1つ、角や爪や羽や飾りは taper や板。顔、髪、衣の重なり、模様は、箱とドット絵のテクスチャで丁寧に作り分ける。単純な箱の寄せ集めで終わらせない。
- 動かせるように骨を書く。首、尾、手足、翼は節ごとに骨を1本置き、回転の中心が両方の節の箱の中に入るように重ねる。動きは骨の名前から作るので、body、chest、neck_01、head、arm_upper_l、leg_lower_r、tail_01、wing_inner_l のように、何の部位かと左右が分かる英語の名前にする。
- 翼は腕、前腕、手の骨に分け、どの骨にも膜や羽を付けて、体まで途切れないようにする。長い髪、衣のすそ、マントは別の骨にする。
- 動くはずのない物（武器、置物、建物）は、無理に手足の骨を付けない。
- 見えない部分は推定し、assumptions に書く。

{wish}書き終えたら、どんな設計にしたかを日本語で3行以内にまとめてください。"""

AGAIN = """design.yaml を検査した結果、直すところがあります。

{problems}

design.yaml を直してください。ほかの部分は変えないでください。直したら、何を直したかを日本語で1行で書いてください。"""

LOOK = """設計どおりに描いた絵ができました。色は材質ごとの平均で、模様はまだ入っていません。次の絵を全部見てください。

{pictures}

{notes}source/ の元の絵や brief.json の説明と見比べて、厳しく確かめてください。
- 輪郭と比率。頭、胴、手足、翼、尾の大きさと位置
- 顔。目、口、髪や角が、ひと目で何か分かるか
- 欠けた特徴、宙に浮いた部品、不自然なめり込み、左右の取り違え
- 単純すぎる箱のままの所、色の違い
- 美しいか。完成品として人に見せられるか

直すところがあれば design.yaml を直し、直した点を日本語で3行以内に書いてください。
本当に直すところがなければ、何も変えずに {done} とだけ書いてください。"""

FINAL = """Blenderで造形し、骨と動きを付けて、ゲーム用のデータにしました。機械の検査で、次の指摘が出ました。

{problems}

完成品の絵:
{pictures}

絵を見て、design.yaml で直せるものを直してください。penetration は、動いたときに部品どうしがめり込むという意味です。見た目に問題のない指摘は、形を崩してまで直さないでください。直した点を日本語で3行以内に書いてください。直すところがなければ、何も変えずに {done} とだけ書いてください。"""

ASK = """できあがったモデルを見た依頼者から、直してほしいという連絡がありました。

<依頼>
{wish}
</依頼>

今の見た目:
{pictures}

絵と design.yaml を見て、依頼のとおりに design.yaml を直してください。頼まれていない部分は変えないでください。直した点を日本語で3行以内に書いてください。
動きの速さや大きさなど、design.yaml では直せない依頼なら、できない理由を書いてください。"""


def find():
    """The program, or None. A program started from a desktop does not have the PATH of the terminal."""
    got = shutil.which("claude")
    if got:
        return got
    for p in PLACES:
        for n in ("claude", "claude.exe", "claude.cmd"):
            f = Path(p).expanduser() / n
            if f.is_file():
                return str(f)
    return None


def _env():
    return {k: v for k, v in os.environ.items() if k not in KEYS}


def ready():
    """{'found', 'login', 'detail'}"""
    exe = find()
    if not exe:
        return {"found": False, "login": False, "detail": "Claude Code is not installed"}
    try:
        r = subprocess.run([exe, "auth", "status"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, env=_env(), stdin=subprocess.DEVNULL)
        login = json.loads(r.stdout).get("loggedIn", False)
    except (OSError, subprocess.TimeoutExpired, ValueError, AttributeError):
        return {"found": True, "login": None, "detail": "could not tell whether Claude Code is logged in"}
    return {"found": True, "login": bool(login), "detail": "" if login else "Claude Code is not logged in"}


class Claude:
    """One conversation, kept over several questions."""

    def __init__(self, folder, session=None):
        self.folder, self.session, self.exe = Path(folder), session, find()
        if not self.exe:
            raise InputError("Claude Code was not found; install it (https://code.claude.com/docs/en/setup) and log in once with `claude`")

    def ask(self, text):
        """Its last words. Raises when it could not answer."""
        args = [self.exe, "-p", "--output-format", "stream-json", "--verbose", "--tools", TOOLS, "--permission-mode", "acceptEdits",
                "--strict-mcp-config", *(["--resume", self.session] if self.session else [])]
        try:
            p = subprocess.Popen(args, cwd=self.folder, env=_env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True, encoding="utf-8", errors="replace")
        except OSError as e:
            raise InputError(f"Claude Code could not be started: {e}") from e
        before = signal.getsignal(signal.SIGTERM) if _main() else None
        if _main():
            signal.signal(signal.SIGTERM, lambda *_: (p.terminate(), sys.exit(143)))
        end = None
        try:
            import threading
            errors = []
            t = threading.Thread(target=lambda: errors.append(p.stderr.read()), daemon=True)
            t.start()
            try:
                p.stdin.write(text)
                p.stdin.close()
            except OSError:
                pass                                    # it stopped at once; what it said tells why
            for line in p.stdout:
                try:
                    x = json.loads(line)
                except ValueError:
                    continue
                if isinstance(x, dict):
                    self._heard(x)
                    end = x if x.get("type") == "result" else end
            p.wait()
            t.join(5)
        finally:
            if p.poll() is None:
                p.terminate()
            if _main():
                signal.signal(signal.SIGTERM, before)
        if end is None or end.get("is_error") or p.returncode:
            said = (end or {}).get("result") or "".join(errors).strip()[-400:] or f"it stopped with code {p.returncode}"
            raise InputError(f"Claude Code: {said}")
        self.session = end.get("session_id") or self.session
        return str(end.get("result") or "")

    def _heard(self, x):
        if x.get("type") == "system" and x.get("subtype") == "api_retry":
            log.info("claude    waiting: %s", x.get("error"))
        if x.get("type") != "assistant":
            return
        for c in (x.get("message") or {}).get("content") or []:
            if c.get("type") == "text" and c.get("text", "").strip() and DONE not in c["text"]:
                log.info("claude    says: %s", " ".join(c["text"].split()))
            elif c.get("type") == "tool_use":
                f = (c.get("input") or {}).get("file_path") or (c.get("input") or {}).get("pattern") or ""
                log.info("claude    %s %s", {"Read": "reads", "Write": "writes", "Edit": "edits"}.get(c.get("name"), "searches"), Path(str(f)).name)


def _main():
    import threading
    return threading.current_thread() is threading.main_thread()


# ---------------------------------------------------------------- a quick picture, without Blender

def draft(d):
    """The design as triangles in the mean colours of its materials."""
    pieces, soft, *_ = primitives.expand(d)
    looks = {n: (m["texture"]["texels"][..., :3].reshape(-1, 3) if "texture" in m else paint.ramp(m)).mean(0) for n, m in d["materials"].items()}
    tri, col, label = [], [], []
    for p in pieces:
        b = np.array([[x, y, z] for x in (-.5, .5) for y in (-.5, .5) for z in (-.5, .5)]) * p.size @ p.rot.T + p.center
        tri.append(b[_SIDES].reshape(-1, 3, 3))
        col += [looks[p.material]] * 12
    for x in soft:
        t = primitives.surface(x.data) @ x.matrix[:3, :3].T + x.matrix[:3, 3]
        tri.append(t)
        col += [looks[x.material]] * len(t)
    if not tri:
        raise DesignError("the design has no shape")
    col = np.array(col)
    bones = [p.bone for p in pieces]
    return Soup(np.concatenate(tri), lambda f, b: (np.column_stack([col[f], np.ones(len(f))]), np.zeros((len(f), 3)))), pieces, bones


_SIDES = np.array([[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5], [0, 4, 5], [0, 5, 1], [2, 3, 7], [2, 7, 6], [0, 2, 6], [0, 6, 4], [1, 5, 7], [1, 7, 3]])


def draw(d, folder, to):
    """Pictures of a design: all sides, the head from near, and next to every straight picture it was made from."""
    s, pieces, bones = draft(d)
    to.mkdir(parents=True, exist_ok=True)
    frame = Frame.around(s.tri.reshape(-1, 3))
    frame.radius *= 0.8                                 # the sphere around a wide model leaves much empty
    rows = [[render(s, v, frame, 520)[0] for v in r] for r in (("perspective", "front", "right"), ("rear", "back", "top"))]
    asset.save_png(to / "sides.png", np.concatenate([np.concatenate(r, 1) for r in rows]))
    made = ["sides.png"]
    head = np.array([b == "head" or b.startswith("head_") for b in bones], bool)
    if head.any() and not head.all():
        near = Frame.around(s.tri[:12 * len(pieces)].reshape(len(pieces), -1, 3)[head].reshape(-1, 3))
        near.radius *= 1.15
        asset.save_png(to / "head.png", np.concatenate([render(s, v, near, 600)[0] for v in ("front", "perspective")], 1))
        made.append("head.png")
    for i in d["source"].get("images", []):
        p = folder / i.get("file", "")
        if "file" in i and p.is_file() and i["view"] in reference.STRAIGHT and i["view"] != "other":
            _, pic = reference.compare(p, s, i["view"])
            asset.save_png(to / f"compare_{i['id']}.png", pic)
            made.append(f"compare_{i['id']}.png")
    return [to / n for n in made]


# ---------------------------------------------------------------- the conversation

def _note(folder):
    try:
        x = json.loads((Path(folder) / "designer.json").read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return {**x, "session": x["session"] if isinstance(x.get("session"), str) else None} if isinstance(x, dict) else {}


def unfinished(folder):
    """An automatic design was interrupted here."""
    return bool(_note(folder).get("unfinished"))


class Designer:
    def __init__(self, folder, rounds=ROUNDS):
        self.folder, self.rounds = Path(folder).resolve(), rounds
        self.file, self.note = self.folder / "design.yaml", self.folder / "designer.json"
        last = _note(self.folder)
        self.claude, self.open = Claude(self.folder, last.get("session")), bool(last.get("unfinished"))

    def _ask(self, text):
        fresh = self.claude.session is None
        try:
            said = self.claude.ask(text)
        except InputError as e:
            if fresh or "No conversation found" not in str(e):
                raise
            self.claude.session = None                  # made on another computer, or cleared: the files say enough
            said = self.claude.ask("今いるフォルダーの brief.json、guide/DESIGN.md、design.yaml と、source/ の絵を先に読んでください。design.yaml はあなたが設計したモデルです。\n\n" + text)
        self._remember()
        return said

    def _remember(self, unfinished=None):
        self.open = self.open if unfinished is None else unfinished
        self.note.write_text(json.dumps({"session": self.claude.session, "unfinished": self.open}) + "\n", "utf-8", newline="\n")

    def _problems(self):
        """(design or None, what is wrong, what is worth a look)"""
        if not self.file.is_file():
            return None, "design.yaml がまだありません。書いてください。", []
        try:
            d = ds.load(self.file)
            for k in ("motion", "effects"):
                if d.get(k, "auto") != "auto" and not (self.folder / d[k]).is_file():
                    return None, f"{k}: {d[k]} というファイルはありません。{k} の行を消してください。動きとエフェクトは、依頼の内容からこちらで付けます。", []
            return d, "", ds.review(d)[1]
        except (FactoryError, ValueError, KeyError, TypeError) as e:
            return None, str(e), []

    def _valid(self, good=None):
        """Goes on until the design passes its checks. good: text to go back to when that fails."""
        for k in range(REPAIRS + 1):
            d, wrong, notes = self._problems()
            if d:
                return d, notes
            if k == REPAIRS:
                break
            log.info("design    to correct: %s", " ".join(wrong.split())[:300])
            self._ask(AGAIN.format(problems=wrong[:6000]))
        if good is not None:
            self.file.write_text(good, "utf-8", newline="\n")
            log.warning("design    the last change did not pass its checks; going on with the design before it")
            return self._problems()[0], []
        raise DesignError(f"Claude Code could not write a design that passes its checks: {' '.join(wrong.split())[:400]}")

    def _turn(self, text):
        """One question after which the design may have changed. False when it did not."""
        before = self.file.read_text("utf-8")
        last = self.open
        self._remember(True)                            # when it is stopped in the middle, the design may be half changed
        try:
            self._ask(text)
            self._valid(before)
        except FactoryError:
            self.file.write_text(before, "utf-8", newline="\n")
            self._remember(last)
            raise
        return self.file.read_text("utf-8") != before

    def _keep(self):
        """Every state stays, so nothing a person liked is lost."""
        h = self.folder / "history"
        h.mkdir(exist_ok=True)
        n = len(list(h.glob("*.yaml"))) + 1
        shutil.copyfile(self.file, h / f"{n:02d}.yaml")

    def _look(self, rounds):
        for k in range(rounds):
            d, notes = self._valid()
            to = self.folder / "draft"
            shutil.rmtree(to, ignore_errors=True)
            pics = draw(d, self.folder, to)
            log.info("draft     %s", to / "sides.png")
            self._keep()
            log.info("design    compares with the original, round %d of %d", k + 1, rounds)
            if not self._turn(LOOK.format(pictures=self._names(pics), notes=f"検査の指摘:\n{_lines(notes)}\n\n" if notes else "", done=DONE)):
                log.info("design    nothing left to correct")
                return
        d, _ = self._valid()
        draw(d, self.folder, self.folder / "draft")
        log.info("draft     %s", self.folder / "draft" / "sides.png")

    def _names(self, pics):
        return "\n".join(f"- {p.relative_to(self.folder).as_posix()}" for p in pics)

    def write(self, wish=None):
        """From a brief to a checked design. Goes on where it was interrupted."""
        g = self.folder / "guide"
        g.mkdir(exist_ok=True)
        for f in GUIDE:
            if not (REPO / f).is_file():
                raise InputError(f"{REPO / f} is missing; the automatic design needs the whole repository")
            text = (REPO / f).read_text("utf-8")
            if f.endswith("design.yaml"):               # the files these lines name are not part of the example
                text = "".join(x for x in text.splitlines(True) if not x.startswith(("motion:", "effects:")))
            (g / Path(f).name).write_text(text, "utf-8", newline="\n")
        if not self.file.is_file():
            log.info("design    Claude Code reads the brief and designs; this takes some minutes")
            self._remember(True)
            self._ask(START.format(wish=f"依頼者の希望: {wish}\n\n" if wish else ""))
        self._valid()
        self._look(self.rounds)
        self._keep()
        self._remember(False)

    def _shots(self, work):
        """Copies of the finished pictures, inside the folder it can read."""
        to = self.folder / "result"
        shutil.rmtree(to, ignore_errors=True)
        to.mkdir()
        for p in (*sorted((work / "preview").glob("*.png")), work / "preview/motions/motions.png"):
            if p.is_file():
                shutil.copyfile(p, to / p.name)
        pics = sorted(to.glob("*.png"))
        return pics or draw(self._valid()[0], self.folder, to)

    def finish(self, work, problems):
        """After building: what the checks of the finished model say. True when the design changed."""
        self._keep()
        log.info("design    looks at the finished model")
        changed = self._turn(FINAL.format(problems=_lines(problems), pictures=self._names(self._shots(work)), done=DONE))
        self._remember(False)
        return changed

    def repair(self, step, problem):
        """A later step refused the design. True when it changed."""
        self._keep()
        log.info("design    to correct: %s: %s", step, " ".join(problem.split())[:300])
        changed = self._turn(AGAIN.format(problems=f"- この設計から作る途中の「{step}」で止まりました: {problem[:5000]}"))
        self._remember(False)
        return changed

    def change(self, work, wish):
        """What a person asks for after seeing it. True when the design changed."""
        self._keep()
        log.info("design    changes what was asked for")
        if not self._turn(ASK.format(wish=wish.strip(), pictures=self._names(self._shots(work)))):
            self._remember(False)
            return False
        self._look(1)
        self._remember(False)
        return True


def _lines(xs):
    return "\n".join(f"- {x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)}" for x in xs)[:6000]
