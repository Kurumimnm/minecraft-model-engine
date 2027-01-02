"""A page in the browser for the whole way: put in pictures, words or a 3D model, press a button, and look at the result.

    python -m model_factory studio

The server is for this computer alone. It listens on 127.0.0.1, answers only requests that carry the key of this start, and
hands out only files of its own projects. The work is done by `pipeline --auto` as a separate program, one model at a time,
so closing the page does not stop it, and after an interruption it goes on where it was.
"""
from __future__ import annotations

import datetime
import http.server
import io
import json
import logging
import mimetypes
import os
import queue
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image

from . import analyze, asset, deploy, designer, hitbox, make, mob, remake, view3d
from . import config as conf
from .errors import FactoryError, InputError

log = logging.getLogger("model_factory")
PAGE = Path(__file__).with_name("studio.html")
LIMIT = 600 * 2 ** 20
WISHES = 8                                  # pictures with one wish
NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,60}")
TAKES = (*analyze.KINDS, ".glb", ".gltf", ".obj", ".blend")
WINDOWS = sys.platform == "win32"
SETTINGS = {"title": str, "text": str, "moves": str, "height": (int, float), "rounds": int, "motion": bool, "effects": str, "sounds": str, "mob": str, "quality": str, "style": str,
            "forward": str, "project": str, "write": bool}


class Refused(Exception):
    def __init__(self, code, why):
        super().__init__(why)
        self.code = code


def _start(args, cwd, out):
    """A program with a group of its own, so that it can be stopped with everything it started."""
    more = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {"start_new_session": True}
    return subprocess.Popen(args, cwd=cwd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                            env={**os.environ, "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"}, **more)


def _stop(p):
    if p is None or p.poll() is not None:
        return
    if WINDOWS:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
        return
    for s in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(p.pid, s)
            p.wait(6)
            return
        except ProcessLookupError:
            return
        except subprocess.TimeoutExpired:
            continue


def _read(f, default=None):
    try:
        return json.loads(asset.patient(lambda: Path(f).read_text("utf-8")))
    except (OSError, ValueError):
        return {} if default is None else default


class Project:
    """One folder: studio.json (what was asked for), input/ (what was put in), work/ (pipeline), log.txt"""

    def __init__(self, folder):
        self.folder = folder
        self.file, self.work, self.log = folder / "studio.json", folder / "work", folder / "log.txt"

    @property
    def name(self):
        return self.folder.name

    def about(self):
        return _read(self.file)

    def save(self, x):
        tmp = self.file.with_suffix(f".{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(x, ensure_ascii=False, indent=1) + "\n", "utf-8", newline="\n")
        asset.patient(lambda: tmp.replace(self.file))

    def command(self, ask=None):
        """What `pipeline` is called with. Nothing in it passes a shell."""
        x = self.about()
        s = x["settings"]
        files = [(self.folder / "input" / f["file"], f.get("view", "front")) for f in x["files"]]
        model = any(p.suffix.lower() in make.KINDS for p, _ in files)
        args = [sys.executable, "-m", "model_factory", "pipeline", "--out", str(self.work), "--auto", "--rounds", str(s.get("rounds", designer.ROUNDS))]
        if not (self.work / "pipeline.json").is_file():
            args += [str(p) if model else f"{v}={p}" for p, v in files]
            args += ["--id", f"local:{x['id']}"]
            if model:
                args += ["--style", s.get("style", "remake")]
            text = "\n".join(x for x in (s.get("text", "").strip(), f"動きの希望: {s['moves'].strip()}" if s.get("moves", "").strip() else "") if x)
            if text:
                args.append("--text=" + text)
            if s.get("height"):
                args.append(f"--height={s['height'] if model else round(s['height'] * 16)}")
            if model and s.get("forward"):
                args.append("--forward=" + s["forward"])
            args += ["--motion", "auto" if s.get("motion", True) else "none", "--quality", s.get("quality", "standard")]
            for k in ("effects", "sounds"):                  # "auto": Claude Code chooses; a path would be read as a file
                if s.get(k, "").strip():
                    args.append(f"--{k}=" + " ".join(s[k].split()) + ("" if s[k].strip() == "auto" else " "))
        if s.get("mob", "").strip():                        # also later: a model can be brought to life when it is finished
            args.append("--mob=" + " ".join(s["mob"].split()) + ("" if s["mob"].strip() == "auto" else " "))
        if s.get("project", "").strip():
            args.append("--project=" + s["project"].strip())
            if s.get("write"):
                args.append("--write")
        if ask:
            args.append("--ask=" + ask["text"])
            args += [f"--ask-picture={self.folder / 'wish' / n}" for n in ask["pictures"]]
        return args

    def pictures(self):
        """{kind: [path below the folder]}, newest state of everything worth looking at"""
        p, w = self.work / "model" / "preview", self.work / "brief"
        out = {"original": [f"input/{f['file']}" for f in self.about().get("files", []) if Path(f["file"]).suffix.lower() in analyze.KINDS]}
        if not out["original"]:
            out["original"] = [f"work/brief/source/{n}.png" for n in ("perspective", "front", "right") if (w / "source" / f"{n}.png").is_file()]
        out["draft"] = [str(x.relative_to(self.folder).as_posix()) for x in (w / "draft" / "sides.png", w / "draft" / "head.png", *sorted((w / "draft").glob("compare_*.png"))) if x.is_file()]
        out["film"] = [str(x.relative_to(self.folder).as_posix()) for x in sorted((w / "draft" / "motion").glob("*.png"))]
        out["result"] = [str(x.relative_to(self.folder).as_posix()) for x in (p / "turn.gif", p / "sheet.png", *sorted(p.glob("reference_*.png")), p / "quality.png") if x.is_file()]
        out["motions"] = [str(x.relative_to(self.folder).as_posix()) for x in sorted((p / "motions").glob("*.gif"))]
        out["effects"] = [str(x.relative_to(self.folder).as_posix()) for x in sorted((p / "effects").glob("*.gif"))]
        for k, v in out.items():
            out[k] = [f"{x}?v={int((self.folder / x).stat().st_mtime)}" for x in v if (self.folder / x).is_file()]
        return out


class Studio:
    def __init__(self, home):
        self.home = Path(home).expanduser().resolve()
        self.home.mkdir(parents=True, exist_ok=True)
        self.key = secrets.token_urlsafe(24)
        self.lock = threading.RLock()
        self.waiting: queue.Queue = queue.Queue()
        self.queued: list = []                      # names, in order
        self.now = None                             # (name, program)
        self.cancelled: set = set()
        self.game = None                            # (name, program)
        self._claude = (0.0, {"found": False, "login": None, "detail": ""})
        self.login = None
        threading.Thread(target=self._work, daemon=True).start()

    # ------------------------------------------------ projects

    def project(self, name):
        if not NAME.fullmatch(name or "") or not (self.home / name / "studio.json").is_file():
            raise Refused(404, "このモデルは見つかりません")
        return Project(self.home / name)

    def all(self):
        return sorted((Project(p.parent) for p in self.home.glob("*/studio.json") if NAME.fullmatch(p.parent.name)), key=lambda p: -p.about().get("created", 0))

    def create(self, x):
        s = {k: v for k, v in (x.get("settings") or {}).items() if k in SETTINGS and isinstance(v, SETTINGS[k])}
        ident = conf.slug(str(x.get("id") or "model"))
        if not NAME.fullmatch(ident):
            raise Refused(400, "名前は英小文字、数字、_ で付けてください")
        if not 0.25 <= s.get("height", 3) <= 32:
            raise Refused(400, "高さは0.25から32ブロックの間にしてください")
        if s.get("quality", "standard") not in conf.QUALITY or s.get("style", "remake") not in remake.STYLES or not 0 <= s.get("rounds", 2) <= 6:
            raise Refused(400, "設定の値が正しくありません")
        if s.get("forward") and not re.fullmatch(r"[+-][xz]", s["forward"]):
            raise Refused(400, "正面の向きが正しくありません")
        if s.get("project", "").strip() and not Path(s["project"].strip()).expanduser().is_dir():
            raise Refused(400, "MODのフォルダーが見つかりません")
        if s.get("project"):
            s["project"] = str(Path(s["project"].strip()).expanduser())
        with self.lock:
            name, k = ident, 2
            while (self.home / name).exists():
                name, k = f"{ident}-{k}", k + 1
            p = Project(self.home / name)
            (p.folder / "input").mkdir(parents=True)
            p.save({"id": ident, "title": s.pop("title", "").strip() or ident, "created": time.time(), "settings": s, "files": []})
        return {"name": name}

    def again(self, p):
        """The same things put in and the same settings, for another design. The one that is there stays."""
        x = p.about()
        with self.lock:
            n = self.create({"id": x["id"], "settings": {**x["settings"], "title": x.get("title") or x["id"]}})["name"]
            q = Project(self.home / n)
            for f in x["files"]:
                shutil.copyfile(p.folder / "input" / f["file"], q.folder / "input" / f["file"])
            q.save({**q.about(), "files": x["files"]})
        self.start(q)
        return {"name": n}

    def upload(self, p, title, view, stream, length):
        end = Path(title).suffix.lower()
        if end not in TAKES:
            raise Refused(400, f"使えるのは画像（{' '.join(analyze.KINDS)}）か3Dモデル（.glb .gltf .obj .blend）です")
        if not 0 < length <= LIMIT:
            raise Refused(413, "ファイルが空か、大きすぎます（600 MBまで）")
        if view not in analyze.VIEWS:
            raise Refused(400, "向きの指定が正しくありません")
        with self.lock:
            x = p.about()
            if (p.work / "pipeline.json").is_file():
                raise Refused(409, "作り始めたモデルには、ファイルを足せません")
            name = f"{len(x['files']) + 1:02d}{end}"
            with open(p.folder / "input" / name, "wb") as f:
                while length:
                    part = stream.read(min(length, 2 ** 20))
                    if not part:
                        raise Refused(400, "アップロードが途中で切れました")
                    f.write(part)
                    length -= len(part)
            x["files"].append({"file": name, "title": Path(title).name[:120], "view": view})
            p.save(x)
        return {"file": name}

    def show(self, p, stream, length):
        """A picture of what is wrong. Kept as a new, plain picture, whatever was inside the file."""
        if not 0 < length <= 40 * 2 ** 20:
            raise Refused(413, "画像が空か、大きすぎます（40 MBまで）")
        try:
            im = Image.open(io.BytesIO(stream.read(length)))
            if im.width * im.height > 60_000_000:
                raise Refused(413, "画像が大きすぎます")
            im = im.convert("RGB")
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as e:
            raise Refused(400, "画像として読めませんでした。PNG、JPEG、WebPを使ってください") from e
        im.thumbnail((1600, 1600))
        to = p.folder / "wish"
        with self.lock:
            to.mkdir(exist_ok=True)
            n = max((int(f.stem) for f in to.glob("*.png") if f.stem.isdigit()), default=0) + 1
            name = f"{n:04d}.png"
            im.save(to / name)
        return {"file": name}

    def status(self, p):
        x, s = p.about(), _read(p.work / "pipeline.json")
        steps = s.get("steps", {})
        states = {v.get("status") for v in steps.values()}
        if self.now and self.now[0] == p.name:
            st = "running"
        elif p.name in self.queued:
            st = "queued"
        elif "failed" in states or x.get("error"):
            st = "failed"
        elif s.get("finished"):
            st = "done"
        elif steps.get("deploy", {}).get("status") == "waiting":
            st = "done"
        else:
            st = "stopped" if steps or x.get("ran") else "new"
        return st

    def brief(self, p):
        x = p.about()
        pics = p.pictures()
        face = next((pics[k][0] for k in ("result", "original", "draft") if pics[k]), None)
        return {"name": p.name, "title": x.get("title"), "created": x.get("created"), "status": self.status(p), "picture": face}

    def detail(self, p):
        b = self.brief(p)                           # first: when it says that the work ended, what came of it is already written
        x, s = p.about(), _read(p.work / "pipeline.json")
        m = _read(p.work / "model" / "asset" / "model.json")
        try:
            lines = [l for l in p.log.read_text("utf-8", errors="replace").splitlines() if l.startswith(("===", "INFO", "WARNING", "ERROR")) and not l.startswith("INFO part ")]
        except OSError:
            lines = []
        names = [f["name"] for f in self.files(p)]
        return {**b, "id": f"local:{x['id']}", "settings": x["settings"], "files": x["files"], "error": x.get("error"), "began": x.get("began"), "ended": x.get("ended"),
                "steps": {k: {a: v.get(a) for a in ("status", "seconds", "skipped", "error", "review", "for", "plan", "placed")} for k, v in s.get("steps", {}).items()},
                "traced": s.get("kind") == "model" and s.get("options", {}).get("style") == "trace", "answer": s.get("answer"), "concept": self.concept(p),
                "log": lines[-400:], "pictures": p.pictures(), "downloads": names,
                "shape": (p.work / "model/asset/model.json").stat().st_mtime if m else None,
                "counts": {"cuboids": len(m.get("cuboids", [])), "bones": len(m.get("bones", [])), "clips": list(m.get("animations", {}))} if m else None,
                "sounds": self.sounds(p), "mob": self.mob(p), "mod": x.get("mod") or x["settings"].get("project", ""), "game": self.playing(p), "ahead": self.queued.index(p.name) if p.name in self.queued else 0}

    def concept(self, p):
        """What Claude wrote down before it designed."""
        try:
            return (p.work / "brief" / "concept.md").read_text("utf-8", errors="replace")[:20_000]
        except OSError:
            return None

    def sounds(self, p):
        """What can be heard, where its files are, and when it plays."""
        at = p.work / "model" / "sounds"
        x = _read(at / "sounds.json")
        if not x:
            return None
        v = int((at / "sounds.json").stat().st_mtime)
        return {**x, "sounds": {n: {**s, "picture": f"work/model/sounds/{n}.png?v={v}", "files": [f"work/model/sounds/{n}_{k + 1}.wav?v={v}" for k in range(s["takes"])]} for n, s in x["sounds"].items()}}

    def mob(self, p):
        """How it lives, and what of it a person set."""
        x = _read(p.work / "model" / "mob.report.json")
        if not x:
            return None
        try:
            mine = mob.read(p.work / "mob.yaml") if (p.work / "mob.yaml").is_file() else {}
        except FactoryError:
            mine = {}
        return {**x, "mine": {k: v for k, v in mine.items() if k != "schemaVersion"}}

    def live(self, p, settings):
        """Makes a mob of a finished model, or changes one. Claude is not needed for it."""
        root, x = p.work / "model" / "asset", p.about()
        if not (root / "model.json").is_file():
            raise Refused(409, "まだモデルができていません")
        try:
            spec = mob.parse({"schemaVersion": 1, **(settings if isinstance(settings, dict) else {})})
            d = asset.read(root)
            mob.build(d, {n: asset.read_clip(d, root, n) for n in d["animations"]}, spec)
        except FactoryError as e:
            raise Refused(400, f"この設定は使えません: {e}") from e
        with self.lock:
            self._free(p)
            (p.work / "mob.yaml").write_text(mob.text(spec), "utf-8", newline="\n")
            if not x["settings"].get("mob", "").strip():
                p.save({**x, "settings": {**x["settings"], "mob": "auto"}})
        self.start(p, alone=True)
        return {}

    def _free(self, p):
        if p.name in self.queued or self.now and self.now[0] == p.name:
            raise Refused(409, "もう作業中です")

    def place(self, p, folder, write):
        """Into a mod project: the plan, or the files themselves."""
        if not isinstance(folder, str) or not folder.strip() or not Path(folder.strip()).expanduser().is_dir():
            raise Refused(400, "MODのフォルダーが見つかりません")
        folder = str(Path(folder.strip()).expanduser())
        with self.lock:
            self._free(p)
            try:
                r = deploy.deploy(p.work / "model", folder, None, write is True)
            except FactoryError as e:
                raise Refused(409, str(e)) from e
            p.save({**p.about(), "mod": folder})
        return {"id": r["id"], "written": r["written"], "todo": r["todo"], "notes": r["notes"], "mob": r["use"].get("mob")}

    def files(self, p):
        w = p.work / "model"
        out = []
        if (w / "pack" / "pack.mcmeta").is_file():
            out.append({"name": "pack.zip", "path": None})
        for n, f in (("bbmodel", next(iter(sorted(w.glob("*.bbmodel"))), None)), ("glb", w / "model.glb"), ("blend", w / "model.blend"), ("design", p.work / "brief" / "design.yaml"), ("motion", p.work / "brief" / "motion.yaml"), ("video", w / "preview/motions/motions.mp4")):
            if f and f.is_file():
                out.append({"name": n, "path": f})
        return out

    def download(self, p, name):
        """(bytes or path, file name)"""
        f = next((f for f in self.files(p) if f["name"] == name), None)
        if not f:
            raise Refused(404, "まだできていません")
        ident = p.about()["id"]
        if name == "motion":                        # the name the design calls it by
            return f["path"], "motion.yaml"
        if f["path"]:
            return f["path"], f"{ident}{f['path'].suffix}"
        b, root = io.BytesIO(), p.work / "model" / "pack"
        with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
            for q in sorted(root.rglob("*")):
                if q.is_file():
                    z.write(q, q.relative_to(root).as_posix())
        return b.getvalue(), f"{ident}-pack.zip"

    # ------------------------------------------------ work

    def start(self, p, ask=None, pictures=(), alone=False):
        x = p.about()
        if not x["files"] and not any(x["settings"].get(k, "").strip() for k in ("text", "moves")):
            raise Refused(400, "画像か3Dモデルを入れるか、どんなものかを文章で書いてください")
        models = [f for f in x["files"] if Path(f["file"]).suffix.lower() in make.KINDS]
        if models and len(x["files"]) > 1:
            raise Refused(400, "3Dモデルは1つだけ入れてください。画像とは一緒に使えません")
        if not (alone or models and x["settings"].get("style") == "trace"):
            c = self.claude(fresh=True)
            if not c["found"] or c["login"] is False:
                raise Refused(409, "Claude Codeの準備が必要です。画面の上の案内を見てください")
        if ask is not None and (not ask.strip() or len(ask) > 4000):
            raise Refused(400, "修正したいところを書いてください（4000字まで）")
        if len(pictures) > WISHES or not all(isinstance(n, str) and re.fullmatch(r"\d{4,}\.png", n) and (p.folder / "wish" / n).is_file() for n in pictures):
            raise Refused(400, f"添付した画像が見つからないか、多すぎます（{WISHES}枚まで）")
        with self.lock:
            self._free(p)
            x.pop("error", None)
            ask = {"text": ask.strip(), "pictures": list(pictures)} if ask else x.get("ask")          # a wish that was interrupted is taken up again
            if isinstance(ask, str):                            # from before there were pictures
                ask = {"text": ask, "pictures": []}
            p.save({**x, "ran": True, "ask": ask})
            self.cancelled.discard(p.name)
            self.queued.append(p.name)
            self.waiting.put((p, ask))
        return {}

    def stop(self, p):
        with self.lock:
            if p.name in self.queued:
                self.queued.remove(p.name)
                self.cancelled.add(p.name)
                return {}
            now = self.now if self.now and self.now[0] == p.name else None
            if now:
                self.cancelled.add(p.name)
        if now:
            _stop(now[1])
        return {}

    def _work(self):
        while True:
            p, ask = self.waiting.get()
            with self.lock:
                if p.name not in self.queued:       # taken back
                    continue
                self.queued.remove(p.name)
                self.now = (p.name, None)
            try:
                self._run(p, ask)
            except Exception as e:                  # the next one in the queue still gets its turn
                log.exception("studio")
                p.save({**p.about(), "error": str(e)})
            finally:
                with self.lock:
                    self.now = None

    def _run(self, p, ask):
        x = p.about()
        p.save({**x, "began": time.time(), "ended": None})
        with open(p.log, "ab") as f:
            stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            f.write((f"=== {stamp}" + (f" ask: {' '.join(ask['text'].split())}" + (f"（画像{len(ask['pictures'])}枚）" if ask["pictures"] else "") if ask else "") + "\n").encode())
            f.flush()
            at = f.tell()
            with self.lock:
                if p.name in self.cancelled:
                    return
                run = _start(p.command(ask), p.folder, f)
                self.now = (p.name, run)
            awake = None
            if sys.platform == "darwin" and shutil.which("caffeinate"):     # the Mac does not fall asleep over it
                awake = subprocess.Popen(["caffeinate", "-i", "-w", str(run.pid)])
            code = run.wait()
            if awake:
                awake.wait(5)
        x = {**p.about(), "ended": time.time()}
        if p.name not in self.cancelled and code not in (0, 10):
            tail = p.log.read_bytes()[at:].decode("utf-8", "replace").splitlines()
            x["error"] = next((l.partition("ERROR ")[2] for l in reversed(tail) if l.startswith("ERROR ")), None) or (tail or ["it stopped"])[-1][:600]
        if p.name not in self.cancelled and code in (0, 10):
            x["ask"] = None
        p.save(x)

    # ------------------------------------------------ Claude Code

    def claude(self, fresh=False):
        at, x = self._claude
        if fresh or time.monotonic() - at > (10 if not x["login"] else 300) or not at:
            x = designer.ready()
            self._claude = (time.monotonic(), x)
        return x

    def log_in(self):
        exe = designer.find()
        if not exe:
            raise Refused(409, "Claude Codeが見つかりません")
        if self.login and self.login.poll() is None:
            _stop(self.login)
        self.login = _start([exe, "auth", "login"], self.home, subprocess.DEVNULL)      # opens the browser by itself
        return {}

    # ------------------------------------------------ the game

    def playing(self, p):
        if not self.game or self.game[0] != p.name:
            return None
        try:
            lines = (p.folder / "play.log").read_text("utf-8", errors="replace").splitlines()
        except OSError:
            lines = []
        return state(lines, self.game[1].poll())

    def play(self, p):
        """Opens Minecraft in a flat world with every motion of the model side by side."""
        if self.game and self.game[1].poll() is None:
            raise Refused(409, "Minecraftはもう開いています。閉じてから、もう一度押してください")
        try:
            self.game = (p.name, open_game(p.work / "model", f"studio_{p.name}", p.folder))
        except InputError as e:
            raise Refused(409, str(e)) from e
        return {}

    def close(self):
        for x in (self.now, self.game):
            if x and x[1]:
                _stop(x[1])
        _stop(self.login)


def state(lines, end):
    """What the game does, from its log and the exit code of its program (None while it runs)."""
    if end is None:
        return {"state": "playing" if any("CHECK now playing" in l for l in lines) else "starting"}
    bad = [l for l in lines if "CHECK FAILED" in l or "went wrong" in l or "FAILURE" in l or l.startswith("ERROR")]
    return {"state": "failed", "why": "\n".join(bad[:3] or lines[-4:])[:900]} if end or bad else {"state": "closed"}


def open_game(model, name, notes):
    """Starts Minecraft with the finished model and returns the program. model: the folder with pack/ and asset/; notes: where play.log goes."""
    root = designer.REPO
    w = root / ("gradlew.bat" if WINDOWS else "gradlew")
    if not w.is_file():
        raise InputError("Minecraftを起動するには、リポジトリ全体が必要です")
    if not (model / "pack" / "pack.mcmeta").is_file():
        raise InputError("まだモデルができていません")
    mark = root / "run" / "playing.pid"
    if not WINDOWS and mark.is_file():
        pid = mark.read_text("utf-8").strip()
        if pid.isdigit() and "gameCheck" in subprocess.run(["ps", "-ww", "-o", "args=", "-p", pid], capture_output=True, text=True).stdout:
            raise InputError("Minecraftはもう開いています。閉じてから、もう一度実行してください")
    to = root / "run" / "resourcepacks" / name
    if to.exists():
        if not (to / ".studio").is_file():
            raise InputError(f"{to} は別のものが使っています")
        shutil.rmtree(to)
    shutil.copytree(model / "pack", to)
    (to / ".studio").touch()
    if not list(to.glob("data/*/model_engine/**/hitbox.json")):     # made before there were hitboxes
        hitbox.add(to, model / "asset")
    meta = _read(to / "pack.mcmeta")
    meta["pack"]["min_format"] = max(meta["pack"]["min_format"], 82)
    (to / "pack.mcmeta").write_text(json.dumps(meta), "utf-8", newline="\n")
    steps = notes / "play.txt"
    steps.write_text("\n".join(scene(model / "asset", name, bool(list(to.glob("data/*/model_engine/**/mob.json"))))) + "\n", "utf-8", newline="\n")
    with open(notes / "play.log", "wb") as f:
        p = _start([str(w), "runClient", f"-PgameCheck={steps}", "--console=plain"], root, f)
    mark.write_text(f"{p.pid}\n", "utf-8")
    return p


def play(folder):
    """The last look at a model made with `pipeline`, `generate` or `make`. Comes back when the game is open and leaves it open."""
    at = Path(folder).resolve()
    model = next((m for m in (at / "model", at) if (m / "pack" / "pack.mcmeta").is_file()), None)
    if not model:
        raise InputError(f"no finished model in {at}; give the folder after --out")
    ident = asset.read(model / "asset")["id"]
    p = open_game(model, "studio_" + re.sub(r"[^a-z0-9_]+", "_", ident.lower()), at)
    log.info("play      Minecraft is starting; the first time takes some minutes")
    try:
        while True:
            x = state((at / "play.log").read_text("utf-8", errors="replace").splitlines(), p.poll())
            if x["state"] != "starting":
                break
            time.sleep(1)
    except BaseException:
        _stop(p)
        raise
    if x["state"] == "failed":
        raise FactoryError(f"Minecraft could not be opened: {x['why']}. All of it is in {at / 'play.log'}")
    print(json.dumps({"id": ident, "state": x["state"], "clips": list(asset.read(model / "asset")["animations"]), "log": str(at / "play.log"),
                      "next": "Ask the person to look at it in the game. Close Minecraft before opening it again"}, ensure_ascii=False, indent=1))
    return 0


def scene(root, pack, alive=False):
    """Steps for GameCheck: the model at rest and once for every motion, then the game belongs to the person."""
    d = asset.read(root)
    pts = asset.soup(d, root).tri.reshape(-1, 3)
    size = pts.max(0) - pts.min(0)
    gap = float(max(size[0], size[2]) + 1.5)
    clips = list(d["animations"]) or [""]
    far = max(float(size[1]) * 1.7, gap * min(len(clips), 4) * 0.5) + float(size[2]) / 2 + 1
    out = [f"packs {pack}", "frames 10", "/reload", "seconds 2", "/kill @e[type=model_engine_test:display]", "/kill @e[type=model_engine_test:mob]", "/kill @e[type=minecraft:text_display]", "/tick unfreeze", "/time set noon", "/weather clear", "/gamerule spawn_mobs false", "/kill @e[type=minecraft:slime]",
           "/forceload add -32 -32 32 32"]
    for i, c in enumerate(clips):
        x = round((i - (len(clips) - 1) / 2) * -gap, 2)
        out.append(f'/summon model_engine_test:display {x} -60 0 {{model:"{d["id"]}",clip:"{"loop:" + c if c else ""}",Silent:1b,Rotation:[180f,0f]}}')
        if c:
            out.append(f'/summon minecraft:text_display {x} {round(-59.4 + float(size[1]), 2)} 0 {{text:"{c}",billboard:"center"}}')
    if alive:                                           # one that lives, in a pen with steps to climb, behind the player
        r = int(max(4, np.ceil(gap)))
        x, z = 0, -int(np.ceil(far)) - r - 3
        box = f"{x - r} -60 {z - r} {x + r} -60 {z + r}"
        out += [f"/fill {box} minecraft:oak_fence outline", f"/fill {x - r + 1} -60 {z - r + 1} {x + r - 1} -60 {z + r - 1} minecraft:air", f"/fill {x} -60 {z} {x + 1} -60 {z + 1} minecraft:stone_slab",
                f"/fill {x + 2} -60 {z} {x + 2} -60 {z + 1} minecraft:stone", f'/summon model_engine_test:mob {x - r / 2} -60 {z - r / 2} {{model:"{d["id"]}",PersistenceRequired:1b}}',
                f'/summon minecraft:text_display {x} {round(-58.4 + float(size[1]), 2)} {z} {{text:"MOB",billboard:"center"}}',
                '/tellraw @a {text:"後ろを向くと、柵の中に生きているMOBがいます。サバイバルで近づくか、叩いてみてください（/gamemode survival）",color:"yellow"}']
    return [*out, f"camera 0 {round(-60 + max(float(size[1]) * 0.7, 1.7), 2)} {round(-far, 2)} 0 6", "seconds 2", "play"]


def _show(folder):
    if WINDOWS:
        os.startfile(folder)                            # noqa: S606  its own folder
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(folder)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ---------------------------------------------------------------- the server

def handler(studio):
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version, sys_version = "ModelStudio", ""

        def log_message(self, *a):
            pass

        def _send(self, code, body, kind="application/json; charset=utf-8", **head):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            for k, v in {"Content-Type": kind, "Content-Length": str(len(data)), "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                         "Content-Security-Policy": "default-src 'none'; img-src 'self' blob: data:; media-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'", **head}.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _file(self, f, name=None):
            size = f.stat().st_size
            self.send_response(200)
            self.send_header("Content-Type", mimetypes.guess_type(f.name)[0] or "application/octet-stream")
            self.send_header("Content-Length", str(size))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; sandbox")
            self.send_header("Cache-Control", "private, max-age=3600")
            if name:
                self.send_header("Content-Disposition", f'attachment; filename="{name}"')
            self.end_headers()
            with open(f, "rb") as s:
                shutil.copyfileobj(s, self.wfile)

        def _known(self):
            """Another page in the same browser must not reach this: the name asked for is checked, and the key."""
            port = self.server.server_address[1]
            if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
                raise Refused(403, "host")
            have = dict(c.strip().partition("=")[::2] for c in (self.headers.get("Cookie") or "").split(";"))
            if not secrets.compare_digest(have.get(f"studio_{port}", "").encode(), studio.key.encode()):
                raise Refused(403, "この画面の鍵が古くなっています。Model Studioを起動したときに開いた画面を使ってください")

        def _go(self, do):
            try:
                do()
            except Refused as e:
                self.close_connection = True            # what was sent along is left unread
                self._send(e.code, {"error": str(e)})
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True
            except (FactoryError, OSError, ValueError, KeyError) as e:
                log.exception("studio")
                self.close_connection = True
                self._send(500, {"error": str(e)})

        def do_GET(self):
            self._go(self._get)

        def _get(self):
            u = urllib.parse.urlsplit(self.path)
            path, q = urllib.parse.unquote(u.path), dict(urllib.parse.parse_qsl(u.query))
            port = self.server.server_address[1]
            if path == "/" and secrets.compare_digest(q.get("key", "").encode(), studio.key.encode()) and self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}"):
                return self._send(302, b"", Location="/", **{"Set-Cookie": f"studio_{port}={studio.key}; HttpOnly; SameSite=Strict; Path=/"})
            self._known()
            if path == "/":
                return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            if path == "/api/state":
                return self._send(200, {"claude": studio.claude(), "projects": [studio.brief(p) for p in studio.all()], "home": str(studio.home)})
            part = path.strip("/").split("/", 2)
            if part[:1] == ["api"] and len(part) == 2:
                raise Refused(404, "not found")
            if part[0] == "project" and len(part) == 2:
                return self._send(200, studio.detail(studio.project(part[1])))
            if part[0] == "view" and len(part) == 2:
                root = studio.project(part[1]).work / "model" / "asset"
                if not (root / "model.json").is_file():
                    raise Refused(404, "まだできていません")
                return self._send(200, view3d.text(root))
            if part[0] == "files" and len(part) == 3:
                p = studio.project(part[1])
                f = (p.folder / part[2]).resolve()
                if not f.is_relative_to(p.folder.resolve()) or f.suffix.lower() not in (*analyze.KINDS, ".gif", ".mp4", ".wav") or not f.is_file():
                    raise Refused(404, "not found")
                return self._file(f)
            if part[0] == "download" and len(part) == 3:
                x, name = studio.download(studio.project(part[1]), part[2])
                if isinstance(x, bytes):
                    return self._send(200, x, "application/zip", **{"Content-Disposition": f'attachment; filename="{name}"'})
                return self._file(x, name)
            raise Refused(404, "not found")

        def do_POST(self):
            self._go(self._post)

        def _post(self):
            self._known()
            if self.headers.get("X-Studio") != "1":     # a form on another page cannot send this
                raise Refused(403, "origin")
            u = urllib.parse.urlsplit(self.path)
            part, q = urllib.parse.unquote(u.path).strip("/").split("/"), dict(urllib.parse.parse_qsl(u.query))
            length = int(self.headers.get("Content-Length") or 0)
            if part[0] == "upload" and len(part) == 2:
                return self._send(200, studio.upload(studio.project(part[1]), q.get("title", ""), q.get("view", "front"), self.rfile, length))
            if part[0] == "wish" and len(part) == 2:
                return self._send(200, studio.show(studio.project(part[1]), self.rfile, length))
            if length > 200_000:
                raise Refused(413, "長すぎます")
            x = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(x, dict):
                raise Refused(400, "json")
            if part == ["create"]:
                return self._send(200, studio.create(x))
            if part == ["login"]:
                return self._send(200, studio.log_in())
            if len(part) == 2 and part[0] in ("mob", "place"):
                p = studio.project(part[1])
                return self._send(200, studio.live(p, x.get("settings")) if part[0] == "mob" else studio.place(p, x.get("project"), x.get("write")))
            if len(part) == 2 and part[0] in ("start", "stop", "ask", "again", "play", "show"):
                p = studio.project(part[1])
                do = {"start": lambda: studio.start(p), "stop": lambda: studio.stop(p), "ask": lambda: studio.start(p, str(x.get("text") or ""), x.get("pictures") if isinstance(x.get("pictures"), list) else ()),
                      "again": lambda: studio.again(p), "play": lambda: studio.play(p), "show": lambda: _show(p.work if p.work.is_dir() else p.folder) or {}}[part[0]]
                return self._send(200, do())
            raise Refused(404, "not found")
    return Handler


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = not WINDOWS                   # there it would let two programs share a port

    def handle_error(self, request, client_address):
        pass                                            # a browser that went away


def serve(home="~/ModelStudio", port=8765, browser=True):
    """Until Ctrl+C."""
    if not PAGE.is_file():
        raise InputError(f"{PAGE} is missing")
    studio = Studio(home)
    for n in (*range(port, port + 20), 0):
        try:
            server = Server(("127.0.0.1", n), handler(studio))
            break
        except OSError as e:
            last = e
    else:
        raise InputError(f"no free port: {last}")
    url = f"http://127.0.0.1:{server.server_address[1]}/?key={studio.key}"
    print(f"Model Studio: {url}\n開かないときは、このアドレスをブラウザーに貼り付けてください。終わるときは、この画面を閉じるか Ctrl+C を押します。", flush=True)
    if browser:
        webbrowser.open(url)
    if not WINDOWS:
        for s in (signal.SIGTERM, signal.SIGHUP):       # closing the window stops the work too; it goes on next time
            signal.signal(s, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        studio.close()
        server.server_close()
    return 0
