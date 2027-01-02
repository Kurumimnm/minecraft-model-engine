"""Lets Claude Code write the design without anybody typing: it writes, the design is checked and drawn, it looks, it corrects.

Claude Code is started as a program (`claude -p`) with the login of this computer, so it counts against the person's Claude
plan. An API key in the environment is left out, so nothing is charged by use. It can only read and write files of the brief
folder: no commands, no network tools, no MCP servers. Nothing here runs unless somebody asked for it in this very call.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import numpy as np

from . import animate, animation, asset, effects, hitbox, mob, paint, primitives, reference, sounds
from . import design as ds
from .errors import DesignError, FactoryError, InputError
from .mathx import mat_to_quat
from .render import Frame, Soup, render

log = logging.getLogger("model_factory")
REPO = Path(__file__).resolve().parents[3]
GUIDE = ("docs/DESIGN.md", "docs/MOTION.md", "docs/EFFECTS.md", "docs/SOUNDS.md", "docs/MOB.md", "schemas/model_engine/v1/design.schema.json", "schemas/model_engine/v1/effects.schema.json",
         "schemas/model_engine/v1/sounds.schema.json", "schemas/model_engine/v1/mob.schema.json", "examples/designs/lantern_walker/design.yaml")
TOOLS = "Read,Write,Edit,Glob,Grep"
ROUNDS, REPAIRS = 2, 4
PICTURES = (".png", ".jpg", ".jpeg", ".webp")
DONE = "DESIGN_IS_GOOD"
KEYS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
PLACES = ("~/.local/bin", "~/.claude/local", "/opt/homebrew/bin", "/usr/local/bin", "~/.npm-global/bin")

ALONE = """ここには、質問に答えたり、許可を出したりする人がいません。最後まであなたが1人で仕上げます。
- 質問、確認、許可の依頼、選択肢の提示で終わらせない。迷ったら、依頼者が本当に欲しいものに最も近づく案を自分で選び、その場でファイルに書く。
- 選んだことと理由は、concept.md の「自分で決めたこと」に1行ずつ残す。
- 道具が使えなかったときは、許可を求めず、使える道具（Read、Write、Edit、Glob、Grep）で別の方法を取る。
- 書いてよいのは、今いるフォルダーの concept.md、design.yaml、motion.yaml、effects.yaml、sounds.yaml、mob.yaml だけ。"""

START = """あなたはMinecraftの生き物や道具を生み出す、熟練のキャラクターデザイナー兼アニメーターです。今いるフォルダーに、依頼の資料があります。

資料をそのまま立体に写すのが仕事ではありません。**何を作りたいのかを理解し、それがMinecraftの世界で生きて動く姿を設計する**のが仕事です。

最初に次を読んでください。
- brief.json（依頼の内容。rules も守る）
- source/ の絵を、目盛り入り（*_ruler.png）も含めて全部
- guide/DESIGN.md（設計データの書き方）、guide/design.schema.json（項目の正式な定義）、guide/design.yaml（完成した例。形は真似しない）
- guide/MOTION.md の「形を変える」（動きの中で何ができるか）

{wish}1. まず concept.md を書きます。次の見出しを使い、全体で60行以内にします。
   - 「これは何か」: 何で、どんな性格や役割か。資料のどこからそう読んだか
   - 「らしさ」: ひと目でそれと分かる特徴を、大事な順に。Minecraftの大きさでは何を大きく、何を省き、何を絵にするか
   - 「体のつくり」: どの部分が動き、どこが曲がり、何が重く何が軽いか
   - 「どう動くか」: 待機、移動、速い移動、代表の動作、登場や怒りなどの見せ場を、それぞれ1行で。**移動のときの輪郭は、立ち姿からどう変わるか**を必ず書く。丸まって転がる、翼や脚をたたんで流線形になる、体を長く伸ばす、膨らむ、殻を閉じる、別の姿に変わる、など、その題材に合うものを選ぶ。形を変えないほうが自然なら、その理由を書く
   - 「変形に要る部品」: 上の動きのために、どの骨を分け、どの部品を足すか
   - 「自分で決めたこと」
2. 次に design.yaml を書きます。concept.md を形にするつもりで設計します。

設計で大切にすること:
- 表面をなぞらず、自然で美しいMinecraftのモデルとして設計する。輪郭、比率、配色、飾りを尊重し、「らしさ」の特徴を1つも省略しない。らしさを強めるための誇張は歓迎する。
- 大きな塊は箱1つ、角や爪や羽や飾りは taper や板。顔、髪、衣の重なり、模様は、箱とドット絵のテクスチャで丁寧に作り分ける。単純な箱の寄せ集めで終わらせない。
- 骨は「どう動くか」から決める。首、尾、手足、翼は節ごとに骨を1本置き（脚は upper、lower、foot の3本）、回転の中心が両方の節の箱の中に入るように重ねる。たたむ、開く、伸びる部品（殻、装甲、ひれ、花びら、布、とげ）も、それぞれ別の骨にする。
- 骨の名前は body、chest、neck_01、head、arm_upper_l、leg_lower_r、tail_01、wing_inner_l のように、何の部位かと左右が分かる英語にする。歩行などの基本の動きは名前から作る。
- 回転やたたむだけでは作れない姿（球、繭、箱、渦など）が要るなら、その姿を別の部品で作って、`hidden: true` を付けた骨に載せる。普段は見えず、動きの中だけで現れる。
- 翼は腕、前腕、手の骨に分け、どの骨にも膜や羽を付けて、体まで途切れないようにする。長い髪、衣のすそ、マントは別の骨にする。
- 動くはずのない物（武器、置物、建物）は、無理に手足の骨を付けない。
- 見えない部分は推定し、design.yaml の assumptions に書く。
- motion.yaml、effects.yaml、sounds.yaml、mob.yaml はあとで書くので、design.yaml に motion と effects の行はまだ書かない。

コマンドは使えません。検査と描画はこちらで行い、結果をあとで渡します。書き終えたら、何を作ろうとしているかを日本語で3行以内にまとめてください。"""

AGAIN = """検査した結果、直すところがあります。

{problems}

自分で判断して、ファイル（design.yaml、motion.yaml、effects.yaml、sounds.yaml、mob.yaml のうち、誤りのあるもの）を直してください。ほかの部分は変えないでください。直したら、何を直したかを日本語で1行で書いてください。"""

DECIDE = """今の返事では、ファイルが何も変わっていません。返事をしたり、許可を出したりする人はいません。書き込みは、このフォルダーの concept.md、design.yaml、motion.yaml、effects.yaml、sounds.yaml、mob.yaml に許されています。

依頼と concept.md に最も近づく案を自分で選び、今すぐファイルを直してください。本当に直すところがないときだけ、{done} とだけ書いてください。"""

LOOK = """設計どおりに描いた絵ができました。色は材質ごとの平均で、模様はまだ入っていません。次の絵を全部見てください。

{pictures}

{notes}concept.md を読み直し、source/ の元の絵や brief.json の説明とも見比べて、厳しく確かめてください。見本の輪郭に合わせることより、**それが何かがひと目で伝わり、生きて動きそうに見えること**を優先します。
- 「らしさ」に書いた特徴が、どれもはっきり見えるか
- 輪郭と比率。頭、胴、手足、翼、尾の大きさと位置
- 顔。目、口、髪や角が、ひと目で何か分かるか
- 欠けた特徴、宙に浮いた部品、不自然なめり込み、左右の取り違え
- 表面をなぞっただけの所、単純すぎる箱のままの所、色の違い
- concept.md の「どう動くか」に要る骨と部品がそろっているか
- 美しいか。完成品として人に見せられるか

直すところがあれば design.yaml を直し、直した点を日本語で3行以内に書いてください。
本当に直すところがなければ、何も変えずに {done} とだけ書いてください。"""

MOVE = """形が決まりました。次は動きです。guide/MOTION.md を読み、concept.md の「どう動くか」を motion.yaml に書いてください。

骨の一覧（高さなどの単位はブロック）:
{bones}

- clips には、待機の idle、移動の walk、速い移動の run（飛ぶものは fly、浮くものは float）を、この名前で必ず入れる。ゲームはこの名前で呼ぶ。脚があれば jump と land、向きを変える turn_left と turn_right も入れる。
- そのうえで、この題材ならではの動作を2つ以上、分かる英語の名前で入れる（攻撃、威嚇、変身、着地の決めなど、concept.md に書いたもの）。
- 決まりきった歩き方で済ませない。自動の型（type: walk など）は土台に使い、`layers` で癖を重ねる。型に合わない移動は `type: keys` や `periodic` に `loop: true` と `speed` を付けて、自分で作る。
- **移動のときは、輪郭を変える。** concept.md に書いたとおりに、`size`（伸び縮み）、`turn` と `move`（たたむ、丸まる、開く）、`show` と `hide`（別の姿への切り替え）を組み合わせる。形を変えない理由が concept.md にあるときだけ、変えなくてよい。
- 姿が大きく変わる動きには、間をつなぐ動き（例: curl と uncurl）を `loop: false` で作る。最後の姿勢を、次の動きの最初の姿勢に合わせる。
- 予備動作、行き過ぎ、戻り、遅れて付いてくる部品を入れる。重いものは遅く深く、軽いものは速く弾ませる。

design.yaml は、動きに足りない骨や部品があるときだけ直してください。書き終えたら、どんな動きにしたかを日本語で3行以内に書いてください。"""

WATCH = """動きを絵にしました。1つの動きにつき1枚で、左から右へ時間が進みます。上の段が斜め前、下の段が右側面です。

{pictures}

{facts}
concept.md の「どう動くか」と見比べて、厳しく確かめてください。
- 何をしている場面か、動きの名前を知らなくても分かるか
- 移動のときの輪郭が、concept.md に書いたとおりに変わっているか。上の「輪郭の変化」が小さいなら、狙いどおりか
- 変形の途中で、部品が突然消えたり、離れたり、地面に潜ったりしていないか
- この題材らしい癖、重さ、勢いがあるか。どのモデルにも使える動きになっていないか

直すところがあれば motion.yaml（骨や部品が足りなければ design.yaml も）を直し、直した点を日本語で3行以内に書いてください。
本当に直すところがなければ、何も変えずに {done} とだけ書いてください。"""

FINAL = """Blenderで造形し、骨と動きを付けて、ゲーム用のデータにしました。機械の検査で、次の指摘が出ました。

{problems}

完成品の絵:
{pictures}

絵を見て、design.yaml と motion.yaml で直せるものを直してください。penetration は、動いたときに部品どうしがめり込むという意味です。丸まる、たたむなどの狙いどおりのめり込みや、見た目に問題のない指摘は、形や動きを崩してまで直さないでください。直した点を日本語で3行以内に書いてください。直すところがなければ、何も変えずに {done} とだけ書いてください。"""

ASK = """できあがったモデルを見た依頼者から、直してほしいという連絡がありました。

<依頼>
{wish}
</依頼>

{shown}今の見た目:
{pictures}

絵と design.yaml、motion.yaml、effects.yaml、sounds.yaml、mob.yaml、concept.md（あるもの）を見て、依頼の狙いをくみ取り、それに最も近づくように直してください。言葉どおりの最小の変更で足りないと思えば、関係する所も合わせて直します。頼まれていない部分は変えないでください。
- 形は design.yaml、動きと変形は motion.yaml です。書き方は guide/DESIGN.md と guide/MOTION.md にあります。
- motion.yaml がまだなく、依頼が動きのことなら、新しく書いてください（idle、walk、run は必ず入れる）。
- エフェクトは effects.yaml（guide/EFFECTS.md）、音は sounds.yaml（guide/SOUNDS.md）です。まだなければ、頼まれたときに新しく書いてください。
- MOBとしての強さ、速さ、攻撃の当たる時刻は mob.yaml（guide/MOB.md）です。
直した点を日本語で3行以内に書いてください。どうしても直せない依頼なら、できない理由を1行で書き、次の行に {done} と書いてください。"""

DRESS = """形と動きが決まりました。次は{what}です。concept.md の題材と場面に合わせて書いてください。

動きと、その中の合図:
{clips}

ソケット（エフェクトの出る場所）: {sockets}

{parts}

書き終えたら、どんな演出にしたかを日本語で3行以内に書いてください。"""

DRESS_EFFECTS = """■ effects.yaml（書き方は guide/EFFECTS.md、項目の定義は guide/effects.schema.json）
依頼者の希望: {wish}
- 代表の動作、着地、変身など、見せ場に付ける。いつも出しっぱなしにせず、待機や歩行に付けるなら控えめにする。
- 何から出るのかが分かるように、出る場所を決める。口や手の先などソケットが要るなら、design.yaml の sockets に足す（書き方は guide/DESIGN.md）。形は変えない。
- 予兆、本体、余韻の順に重ねる。色はモデルの配色に合わせる。
- timelines の clip と at には、上の一覧にある名前だけを使う。"""

DRESS_SOUNDS = """■ sounds.yaml（書き方は guide/SOUNDS.md、項目の定義は guide/sounds.schema.json）
依頼者の希望: {wish}
- 鳴き声、足音、翼や体の動く音、代表の動作の音、攻撃を受けた声、倒れた声を、この題材の大きさ、重さ、材質、性格に合わせて設計する。
- 1つの音は2から5層で作る。低い土台、主役の音、細かい質感を分ける。大きな生き物の声は、低い voice と rumble、息の noise を重ねる。
- 足音など何度も鳴る音は variants を3にして、音量を控えめにする。
- plays で、音を動きの瞬間に合わせる。clip と at には、上の一覧にある名前か秒だけを使う。
- voice に ambient（ときどき鳴く）、hurt（痛がる）、death（倒れる）を割り当てる。生き物でなければ、物の音にする。"""

DRESS_MOB = """■ mob.yaml（書き方は guide/MOB.md、項目の定義は guide/mob.schema.json）
依頼者の希望: {wish}
- concept.md の性格と役割から、kind（敵対、中立、おとなしい）、体力、速さ、攻撃力を決める。大きさと見た目の強さに釣り合わせる。
- attacks には、体をぶつけたり噛んだりする動きを全部入れる。clip は上の一覧の名前、parts は当たる部位。当たる時刻（from、to）と間合い（reach）は、書かなければ動きから計算するので、狙いがあるときだけ書く。
- 当たり判定の部位: {boxes}
- 見た目で弱そうな所や硬そうな所があれば、weak に倍率を書く。"""

LISTEN = """音を作りました。あなたは音を聞けないので、絵と数値で確かめます。絵は、上が波形、下が音の高さの時間変化です（上ほど高い音、明るいほど大きい）。

{pictures}

{facts}

狙いと見比べてください。
- 長さ、いちばん大きくなる時刻、余韻は、動きの長さと合っているか
- 大きな生き物の声や重い物の音なのに、中心の高さ（middle）が高すぎないか。小さく軽いものなのに低すぎないか
- どの音も同じような絵になっていないか。層が主役の音を隠していないか

直すところがあれば sounds.yaml を直し、直した点を日本語で3行以内に書いてください。
本当に直すところがなければ、何も変えずに {done} とだけ書いてください。"""

MOTIONLESS = "この依頼では動きを付けません。「どう動くか」は姿勢の参考に短く書くだけにし、変形の部品は作らないでください。\n\n"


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
        self.folder, self.session, self.exe, self.more = Path(folder), session, find(), None
        if not self.exe:
            raise InputError("Claude Code was not found; install it (https://code.claude.com/docs/en/setup) and log in once with `claude`")

    def ask(self, text):
        """Its last words. Raises when it could not answer."""
        if self.more is None:                           # nobody is there to answer; older versions do not know the word for it
            try:
                known = subprocess.run([self.exe, "--help"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, env=_env(), stdin=subprocess.DEVNULL).stdout
            except (OSError, subprocess.TimeoutExpired):
                known = ""
            self.more = ["--permission-prompts", "none"] if "--permission-prompts" in known else []
        # one line: a claude.cmd on Windows loses everything after the first line break of an argument
        args = [self.exe, "-p", "--output-format", "stream-json", "--verbose", "--tools", TOOLS, "--permission-mode", "acceptEdits",
                "--strict-mcp-config", "--append-system-prompt", " ".join(ALONE.split()), *self.more, *(["--resume", self.session] if self.session else [])]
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
    pieces, soft, made, *_ = primitives.expand(d)
    gone = ds.hidden(d)
    pieces, soft = ds.without(pieces, made, gone), ds.without(soft, made, gone)
    tri, col, _ = _triangles(pieces, soft, _colours(d))
    return Soup(tri, _flat(col)), pieces, [p.bone for p in pieces]


def _colours(d):
    return {n: (m["texture"]["texels"][..., :3].reshape(-1, 3) if "texture" in m else paint.ramp(m)).mean(0) for n, m in d["materials"].items()}


def _flat(col):
    return lambda f, b: (np.column_stack([col[f], np.ones(len(f))]), np.zeros((len(f), 3)))


def _triangles(pieces, soft, looks):
    """(triangles, colour of each, bone of each); the cuboids first, twelve for every one."""
    tri, col, bone = [], [], []
    for p in pieces:
        b = np.array([[x, y, z] for x in (-.5, .5) for y in (-.5, .5) for z in (-.5, .5)]) * p.size @ p.rot.T + p.center
        tri.append(b[_SIDES].reshape(-1, 3, 3))
        col += [looks[p.material]] * 12
        bone += [p.bone] * 12
    for x in soft:
        t = primitives.surface(x.data) @ x.matrix[:3, :3].T + x.matrix[:3, 3]
        tri.append(t)
        col += [looks[x.material]] * len(t)
        bone += [x.bone] * len(t)
    if not tri:
        raise DesignError("the design has no shape")
    return np.concatenate(tri), np.array(col), bone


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


# ---------------------------------------------------------------- a quick film, without Blender

def body(d):
    """The design as an asset without textures: enough to make motions for it and to see how it holds together."""
    pieces, soft, bones, *_ = primitives.expand(d)
    at = {b["id"]: np.asarray(b["pivot"], float) for b in bones}
    cubs = [{"id": p.name, "part": p.part, "bone": p.bone, "center": asset.num(p.center - at[p.bone], 9), "size": asset.num(p.size, 9), "rotation": asset.num(mat_to_quat(p.rot), 9)}
            for p in pieces]
    for s in soft:                                      # a mesh counts as the box around it
        q = primitives.surface(s.data).reshape(-1, 3) @ s.matrix[:3, :3].T + s.matrix[:3, 3]
        lo, hi = q.min(0), q.max(0)
        cubs.append({"id": s.name, "part": s.part, "bone": s.bone, "center": asset.num((lo + hi) / 2 - at[s.bone], 9), "size": asset.num(np.maximum(hi - lo, 1e-3), 9), "rotation": [0, 0, 0, 1]})
    return {"id": d["id"], "bones": [{"id": b["id"], "parent": b["parent"], "translation": asset.num(at[b["id"]] - (at[b["parent"]] if b["parent"] else 0), 9),
                                      "rotation": [0.0, 0.0, 0.0, 1.0], "scale": [1.0] * 3} for b in bones], "cuboids": cubs, "meshes": []}


POSES, SHOT = 6, 260


def film(d, a, clips, infos, to):
    """A strip of poses for every clip, and in words how far each one leaves the shape at rest."""
    pieces, soft, *_ = primitives.expand(d)
    looks = _colours(d)
    tri, col, bone = _triangles(pieces, soft, looks)
    names = sorted(set(bone))
    of = np.array([names.index(b) for b in bone])
    full = asset.bone_matrices(asset.shown(a))

    def at(pose=None):
        m = asset.bone_matrices(a, pose)
        m = np.array([m[b] @ np.linalg.inv(full[b]) for b in names])[of]
        size = np.cbrt(np.abs(np.linalg.det(m[:, :3, :3])))
        q = np.einsum("nab,nkb->nka", m[:, :3, :3], tri) + m[:, None, :3, 3]
        k = size > 0.02                                 # what is hidden is not drawn
        return q[k], col[k]

    rest = at()[0].reshape(-1, 3)
    low, made, facts = float(rest[:, 1].min()), [], []
    folder = to / "motion"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    for n, c in clips.items():
        T = c["duration"]
        times = [T * k / (POSES if c["loop"] else POSES - 1) for k in range(POSES)]
        shots = [at(animation.sample(a, {**c, "loop": False}, t)) for t in times]
        frame = Frame.around(np.concatenate([rest, *(q.reshape(-1, 3) for q, _ in shots)]))
        frame.radius *= 0.85
        rows = []
        for v in ("perspective", "right"):
            row = []
            for q, k in shots:
                tris, cols = _ground(q, k, frame, low)
                row.append(render(Soup(tris, _flat(cols)), v, frame, SHOT)[0])
            rows.append(np.concatenate(row, 1))
        p = folder / f"{n}.png"
        asset.save_png(p, np.concatenate(rows))
        made.append(p)
        home = render(Soup(at()[0], _flat(at()[1])), "right", frame, 120)[1]
        change = max(_differ(home, render(Soup(q, _flat(k)), "right", frame, 120)[1]) for q, k in shots)
        speed = (infos.get(n) or {}).get("speed")
        facts.append(f"{n}: {T:.2f}秒、{'繰り返し' if c['loop'] else '1回'}" + (f"、秒速{speed}ブロック" if speed else "") + f"、立ち姿からの輪郭の変化 {round(change * 100)}%")
    return made, facts


def _differ(a, b):
    """Share of two outlines that is not in both, with their middles on each other."""
    def middle(m):
        ys, xs = np.nonzero(m > 0.5)
        out = np.zeros((240, 240), bool)
        if len(ys):
            out[np.clip(ys - int(ys.mean()) + 120, 0, 239), np.clip(xs - int(xs.mean()) + 120, 0, 239)] = True
        return out
    a, b = middle(a), middle(b)
    return 1 - (a & b).sum() / max((a | b).sum(), 1)


def _ground(tri, col, frame, low):
    r = frame.radius * 1.3
    x, z = frame.center[0], frame.center[2]
    q = np.array([[x - r, low - 2e-3, z - r], [x - r, low - 2e-3, z + r], [x + r, low - 2e-3, z + r], [x + r, low - 2e-3, z - r]])
    return np.concatenate([tri, [q[[0, 1, 2]], q[[0, 2, 3]]]]), np.concatenate([col, [[0.45, 0.55, 0.40]] * 2])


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
    def __init__(self, folder, rounds=ROUNDS, motion=True, dress=None):
        """motion: whether it also writes what the model does. dress: {"effects": wish, "sounds": wish}, "auto" where it may choose."""
        self.dress = {k: v for k, v in (dress or {}).items() if v}
        self.folder, self.rounds, self.motion = Path(folder).resolve(), rounds, motion
        self.file, self.moves, self.note = self.folder / "design.yaml", self.folder / "motion.yaml", self.folder / "designer.json"
        self.extra = {k: self.folder / f"{k}.yaml" for k in ("effects", "sounds", "mob")}
        last = _note(self.folder)
        self.claude, self.open, self.shaped = Claude(self.folder, last.get("session")), bool(last.get("unfinished")), bool(last.get("shaped"))
        self.seen = {}                                  # what the motions came to, by the text of both files

    def _ask(self, text):
        fresh = self.claude.session is None
        try:
            said = self.claude.ask(text)
        except InputError as e:
            if fresh or "No conversation found" not in str(e):
                raise
            self.claude.session = None                  # made on another computer, or cleared: the files say enough
            said = self.claude.ask("今いるフォルダーの brief.json、concept.md（あれば）、guide/DESIGN.md、guide/MOTION.md、design.yaml、motion.yaml（あれば）と、source/ の絵を先に読んでください。"
                                   "design.yaml はあなたが設計したモデルです。\n\n" + text)
        self._remember()
        return said

    def _remember(self, unfinished=None):
        self.open = self.open if unfinished is None else unfinished
        self.note.write_text(json.dumps({"session": self.claude.session, "unfinished": self.open, "shaped": self.shaped}) + "\n", "utf-8", newline="\n")

    def _texts(self):
        return {f: f.read_text("utf-8") if f.is_file() else None for f in (self.file, self.moves, *self.extra.values())}

    def _restore(self, texts):
        for f, t in texts.items():
            if t is None:
                f.unlink(missing_ok=True)
            else:
                f.write_text(t, "utf-8", newline="\n")

    def _problems(self):
        """(design or None, what is wrong, what is worth a look)"""
        if not self.file.is_file():
            return None, "design.yaml がまだありません。分からないことは自分で決めて、今すぐ書いてください。", []
        try:
            d = ds.load(self.file)
            if self.moves.is_file() and not d.get("motion") and d.get("bones"):
                text = self.file.read_text("utf-8")
                self.file.write_text(text + ("" if text.endswith("\n") else "\n") + "motion: motion.yaml\n", "utf-8", newline="\n")
                d = ds.load(self.file)
            if d.get("motion") == "motion.yaml" and not self.moves.is_file():      # named early: it is written next, and named again then
                self.file.write_text(re.sub(r"(?m)^motion:.*\n?", "", self.file.read_text("utf-8")), "utf-8", newline="\n")
                d = ds.load(self.file)
            if self.extra["effects"].is_file() and not d.get("effects"):
                text = self.file.read_text("utf-8")
                self.file.write_text(text + ("" if text.endswith("\n") else "\n") + "effects: effects.yaml\n", "utf-8", newline="\n")
                d = ds.load(self.file)
            if d.get("effects") == "effects.yaml" and not self.extra["effects"].is_file():
                self.file.write_text(re.sub(r"(?m)^effects:.*\n?", "", self.file.read_text("utf-8")), "utf-8", newline="\n")
                d = ds.load(self.file)
            for k in ("motion", "effects"):
                if d.get(k, "auto") != "auto" and not (self.folder / d[k]).is_file():
                    return None, f"{k}: {d[k]} というファイルはありません。{k} の行を消してください。" + ("動きは、このあとで頼みます。" if k == "motion" else "エフェクトは、依頼の内容からこちらで付けます。"), []
            notes = ds.review(d)[1]
            if d.get("motion", "auto") != "auto":
                self._play(d)
            return d, "", [*notes, *self._dressed(d)]
        except (FactoryError, ValueError, KeyError, TypeError) as e:
            return None, str(e), []

    def _dressed(self, d):
        """Whether the effects and sounds fit the design and its motions. Raises when not; gives what is worth a look."""
        if d.get("motion") == "auto" or not any(f.is_file() for f in self.extra.values()):
            return []                                   # its clips are made later
        clips, notes = self._play(d)[1] if d.get("motion") else {}, []
        if self.extra["effects"].is_file():
            a = {**body(d), "animations": dict.fromkeys(clips), "sockets": [{"id": s["id"]} for s in d.get("sockets", [])]}
            notes += effects.build(a, clips, effects.read(self.extra["effects"]))[2]
        if self.extra["sounds"].is_file():
            sounds.plays(sounds.read(self.extra["sounds"]), clips)
        if self.extra["mob"].is_file():
            mob.build({**(self._play(d)[0] if clips else body(d)), "animations": dict.fromkeys(clips)}, clips, mob.read(self.extra["mob"]))
        return notes

    def _play(self, d):
        """(asset, clips, infos, notes) of the motion file, without Blender. Raises when it does not fit the design."""
        key = json.dumps([self._texts()[f] for f in (self.file, self.moves)])
        if key not in self.seen:
            spec = animate.read(self.folder / d["motion"])
            spec["hidden"] = sorted(ds.hidden(d) | set(spec.get("hidden", [])))
            a = body(d)
            clips, infos, notes = animate.bake(a, spec)
            never = [b for b in ds.hidden(d) if all(_gone(c, b) for c in clips.values())]
            if never:
                raise DesignError(f"the hidden bones {', '.join(sorted(never))} are not shown by any clip; write show: [...] or a size for them")
            self.seen = {key: (asset.hide(a, animate.hidden(a, spec)), clips, infos, notes)}
        return self.seen[key]

    def _valid(self, good=None):
        """Goes on until the design passes its checks. good: texts to go back to when that fails."""
        for k in range(REPAIRS + 1):
            d, wrong, notes = self._problems()
            if d:
                return d, notes
            if k == REPAIRS:
                break
            log.info("design    to correct: %s", " ".join(wrong.split())[:300])
            self._ask(AGAIN.format(problems=wrong[:6000]))
        if good is not None:
            self._restore(good)
            log.warning("design    the last change did not pass its checks; going on with the design before it")
            return self._problems()[0], []
        raise DesignError(f"Claude Code could not write a design that passes its checks: {' '.join(wrong.split())[:400]}")

    def _turn(self, text):
        """One question after which the files may have changed. False when they did not."""
        before = self._texts()
        last = self.open
        self._remember(True)                            # when it is stopped in the middle, the design may be half changed
        try:
            said = self._ask(text)
            if self._texts() == before and DONE not in said:        # a question, or a request for permission
                log.info("design    decides by itself")
                self._ask(DECIDE.format(done=DONE))
            self._valid(before)
        except FactoryError:
            self._restore(before)
            self._remember(last)
            raise
        return self._texts() != before

    def _keep(self):
        """Every state stays, so nothing a person liked is lost."""
        h = self.folder / "history"
        h.mkdir(exist_ok=True)
        n = len([f for f in h.glob("*.yaml") if f.stem.isdigit()]) + 1
        shutil.copyfile(self.file, h / f"{n:02d}.yaml")
        if self.moves.is_file():
            shutil.copyfile(self.moves, h / f"{n:02d}.motion.yaml")
        for k, f in self.extra.items():
            if f.is_file():
                shutil.copyfile(f, h / f"{n:02d}.{k}.yaml")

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
                break
        else:
            d, _ = self._valid()
            draw(d, self.folder, self.folder / "draft")
            log.info("draft     %s", self.folder / "draft" / "sides.png")

    def _watch(self, rounds):
        """The same for the motions."""
        for k in range(rounds + 1):
            d, _ = self._valid()
            if d.get("motion", "auto") == "auto":
                return
            a, clips, infos, notes = self._play(d)
            pics, facts = film(d, a, clips, infos, self.folder / "draft")
            log.info("draft     %s", self.folder / "draft" / "motion")
            if k == rounds:
                return
            self._keep()
            log.info("design    watches the motions, round %d of %d", k + 1, rounds)
            if not self._turn(WATCH.format(pictures=self._names(pics), facts=_lines([*facts, *notes]) + "\n", done=DONE)):
                log.info("design    nothing left to correct")
                return

    def _names(self, pics):
        return "\n".join(f"- {p.relative_to(self.folder).as_posix()}" for p in pics)

    def _guide(self):
        g = self.folder / "guide"
        g.mkdir(exist_ok=True)
        for f in GUIDE:
            if not (REPO / f).is_file():
                raise InputError(f"{REPO / f} is missing; the automatic design needs the whole repository")
            text = (REPO / f).read_text("utf-8")
            if f.endswith("design.yaml"):               # the files these lines name are not part of the example
                text = "".join(x for x in text.splitlines(True) if not x.startswith(("motion:", "effects:")))
            (g / Path(f).name).write_text(text, "utf-8", newline="\n")

    def write(self, wish=None):
        """From a brief to a checked design with its motions. Goes on where it was interrupted."""
        self._guide()
        wish = (f"依頼者の希望: {wish}\n\n" if wish else "") + ("" if self.motion else MOTIONLESS)
        if not self.file.is_file():
            log.info("design    Claude Code reads the brief and designs; this takes some minutes")
            self.shaped = False
            self._remember(True)
            self._ask(START.format(wish=wish))
        d, _ = self._valid()
        if not self.shaped:                             # the motions are made for a shape that is settled
            self._look(self.rounds)
            d, _ = self._valid()
            self.shaped = True
            self._remember()
        if self.motion and d.get("bones") and d.get("motion", "auto") == "auto":
            self._remember(True)
            if not self.moves.is_file():
                log.info("design    Claude Code writes the motions")
                self._ask(MOVE.format(bones=_bones(d)))
                if not self.moves.is_file():
                    log.info("design    decides by itself")
                    self._ask(DECIDE.format(done=DONE))
            d, _ = self._valid()
        if self.motion:
            self._watch(self.rounds)
        self._decorate()
        self._keep()
        self._remember(False)

    def _decorate(self):
        """Effects and sounds, for motions that are settled."""
        want = {k: v for k, v in self.dress.items() if not self.extra[k].is_file()}
        if not want:
            return
        d, _ = self._valid()
        self._remember(True)
        clips = self._play(d)[1] if d.get("motion", "auto") != "auto" else {}
        names = {"effects": "エフェクト", "sounds": "音", "mob": "MOBとしての設定"}
        log.info("design    Claude Code writes the %s", " and ".join(want))
        ways = {"effects": DRESS_EFFECTS, "sounds": DRESS_SOUNDS, "mob": DRESS_MOB}
        boxes = "、".join(hitbox.make(self._play(d)[0] if clips else body(d), {})["parts"]) if "mob" in want else ""
        text = DRESS.format(what="と".join(names[k] for k in want), clips=_lines(_clip(n, c) for n, c in clips.items()) or "（動きはありません。時間軸は seconds で書きます）",
                            sockets="、".join(s["id"] for s in d.get("sockets", [])) or "まだない", parts="\n\n".join(ways[k].format(boxes=boxes, wish=v if v != "auto" else "おまかせ。題材に合わせて考える") for k, v in want.items()))
        self._ask(text)
        if any(not self.extra[k].is_file() for k in want):
            log.info("design    decides by itself")
            self._ask(DECIDE.format(done=DONE))
        self._valid()
        self._listen(min(self.rounds, 1))

    def _listen(self, rounds):
        """Pictures of the sounds, for somebody who cannot hear them."""
        to = self.folder / "draft" / "sounds"
        for k in range(rounds + 1):
            if not self.extra["sounds"].is_file():
                return
            shutil.rmtree(to, ignore_errors=True)
            to.mkdir(parents=True)
            pics, facts = [], []
            for s in sounds.read(self.extra["sounds"])["sounds"]:
                x = sounds.take(s)
                m = sounds.measure(x)
                asset.save_png(to / f"{s['id']}.png", sounds.picture(x))
                pics.append(to / f"{s['id']}.png")
                facts.append(f"{s['id']}: {s['seconds']}秒、最大は{m['loudest_at']}秒、{m['heard_until']}秒まで聞こえる、middle {m['middle_hz']}Hz、95%は{m['top_hz']}Hz以下")
            if k == rounds:
                return
            log.info("design    looks at the sounds, round %d of %d", k + 1, rounds)
            if not self._turn(LISTEN.format(pictures=self._names(pics), facts=_lines(facts), done=DONE)):
                return

    def _shots(self, work):
        """Copies of the finished pictures, inside the folder it can read."""
        to = self.folder / "result"
        shutil.rmtree(to, ignore_errors=True)
        to.mkdir()
        for p in (*sorted((work / "preview").glob("*.png")), work / "preview/motions/motions.png", *sorted((work / "preview/effects").glob("*.png"))):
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

    def _shown(self, pictures):
        """Copies of what the person attached, inside the folder it can read."""
        to = self.folder / "wish"
        shutil.rmtree(to, ignore_errors=True)
        if not pictures:
            return ""
        to.mkdir()
        made = []
        for k, p in enumerate(pictures, 1):
            p = Path(p)
            if p.suffix.lower() not in PICTURES or not p.is_file():
                raise InputError(f"{p} is not a picture that can be shown to Claude Code ({' '.join(PICTURES)})")
            made.append(Path(shutil.copyfile(p, to / f"{k:02d}{p.suffix.lower()}")))
        return f"依頼者が添付した、問題のところの画像。**最初に全部を見て**、依頼の言葉がどの部分のどの状態を指すのかを、ここから読み取ってください（緑の線の箱は当たり判定で、模様ではありません）:\n{self._names(made)}\n\n"

    def change(self, work, wish, pictures=()):
        """What a person asks for after seeing it. True when the design changed."""
        shown = self._shown(pictures)
        self._guide()
        self._keep()
        log.info("design    changes what was asked for")
        before = self._texts()
        if not self._turn(ASK.format(wish=wish.strip(), shown=shown, pictures=self._names(self._shots(work)), done=DONE)):
            self._remember(False)
            return False
        now = self._texts()
        if now[self.file] != before[self.file]:
            self._look(1)
        if now[self.moves] != before[self.moves]:
            self._watch(1)
        if now[self.extra["sounds"]] != before[self.extra["sounds"]]:
            self._listen(1)
        self._remember(False)
        return True


def _gone(clip, bone):
    return any(t["bone"] == bone and t["channel"] == "scale" and np.max(t["values"]) < 0.05 for t in clip["tracks"])


def _clip(name, c):
    events = sorted((x["time"], x["name"]) for x in c.get("events", []))
    return f"{name}: {c['duration']:.2f}秒、{'繰り返し' if c['loop'] else '1回'}" + (f"、合図 {', '.join(f'{n}({t:.2f}秒)' for t, n in events[:24])}" if events else "")


def _bones(d):
    _, _, bones, *_ = primitives.expand(d)
    gone = ds.hidden(d)
    return "\n".join(f"- {b['id']}" + (f"（親 {b['parent']}）" if b["parent"] else "") + f" 中心 {np.round(b['pivot'], 2).tolist()}" + ("、普段は見えない" if b["id"] in gone else "") for b in bones)


def _lines(xs):
    return "\n".join(f"- {x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)}" for x in xs)[:6000]
