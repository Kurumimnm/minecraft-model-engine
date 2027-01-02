"""One command from pictures, words or a 3D model to files in a mod project. Steps can be repeated, and nothing is done twice.

    pictures, words:  brief > design > check > [improve] > rig > generate > effect > sound > mob > inspect > deploy
    design.yaml:                       check > [improve] > rig > generate > effect > sound > mob > inspect > deploy
    3D model:       the same as pictures: it is drawn from all sides and designed anew (style remake)
    3D model, style trace:                                         convert  > effect > sound > mob > inspect > deploy

Every step leaves its result in the folder and a line in pipeline.json: done, failed or waiting, with a fingerprint of what
it was made from. Starting again with the same folder goes on where it stopped, and repeats only what changed.

With `auto` nobody has to write the design: Claude Code does, looks at what it drew, and corrects it (designer.py). `ask` tells
it what to change afterwards.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import time
from pathlib import Path

from . import analyze, animation, asset, deploy, designer, edit, effects, generate, improve, make, mob, performance, remake, sounds
from . import config as conf
from . import design as ds
from .errors import EXIT_NEEDS_REVIEW, ConfigError, FactoryError, InputError, OutputError, ValidationError

log = logging.getLogger("model_factory")
TOOL = "model_factory pipeline"
OPTIONS = {"id": None, "text": None, "height": None, "forward": None, "quality": "standard", "style": "remake", "analyzer": "session", "improve": False, "rig": "auto",
           "motion": "auto", "effects": None, "sounds": None, "mob": None, "project": None, "name": None}


class Wait(Exception):
    """Somebody has to do something before it can go on. No failure."""


def _hash(*xs):
    h = hashlib.sha256()
    for x in xs:
        if isinstance(x, Path):
            for p in sorted(q for q in x.rglob("*") if q.is_file()) if x.is_dir() else [x]:
                h.update(p.name.encode() + b"\0" + (p.read_bytes() if p.is_file() else b"-"))
        else:
            h.update(json.dumps(x, sort_keys=True, default=str).encode() + b"\0")
    return h.hexdigest()


def kind(inputs):
    """('design'|'model'|'brief', file or [(picture, view)])."""
    pictures, models, designs = [], [], []
    for x in inputs:
        view, eq, p = x.partition("=")
        p, view = (p, view) if eq and view in analyze.VIEWS else (x, "front")
        end = Path(p).suffix.lower()
        if not Path(p).is_file():
            raise InputError(f"no such file: {p}")
        (pictures.append([str(Path(p).resolve()), view]) if end in analyze.KINDS else models.append(p) if end in make.KINDS
         else designs.append(p) if end in (".yaml", ".yml", ".json") else _unknown(p))
    if len(models) + len(designs) > 1 or (models or designs) and pictures:
        raise InputError("give either pictures, or one 3D model, or one design")
    if models or designs:
        return ("model" if models else "design"), str(Path((models or designs)[0]).resolve())
    return "brief", pictures


def _unknown(p):
    raise InputError(f"{p}: expected a picture ({', '.join(analyze.KINDS)}), a 3D model ({', '.join(make.KINDS)}) or a design.yaml")


class Run:
    def __init__(self, out, inputs, told, redo=None, jobs=0):
        self.out, self.jobs = Path(out).resolve(), jobs
        self.file = self.out / "pipeline.json"
        self.command = told.pop("command", None)            # never stored: a folder from somebody else must not start programs
        self.stopped = None                                 # what the last step that failed said
        self.auto, self.rounds, self.wish = told.pop("auto", False), told.pop("rounds", None), told.pop("ask", None)     # neither is this
        self.shown = [Path(p).resolve() for p in told.pop("ask_picture", None) or []]
        if self.out.exists() and any(self.out.iterdir()):
            try:
                self.state = json.loads(self.file.read_text("utf-8"))
            except (OSError, ValueError):
                self.state = {}
            if self.state.get("tool") != TOOL:
                raise OutputError(f"{out} is not empty and was not made by pipeline; choose another folder")
        else:
            self.state = {"tool": TOOL, "version": 1, "options": dict(OPTIONS), "steps": {}}
        if self.state.get("kind") == "model":               # a folder keeps the style it was started with
            was = self.state["options"].setdefault("style", "trace")
            if told.get("style") not in (None, was):
                raise InputError(f"{out} was started with --style {was}; use a new folder for the other one")
        o = self.state["options"] = {**OPTIONS, **{k: v for k, v in self.state["options"].items() if k in OPTIONS}, **{k: v for k, v in told.items() if v is not None}}
        if inputs or o["text"] and "kind" not in self.state:
            k, files = kind(inputs)
            if self.state.get("kind", k) != k:
                raise InputError(f"{out} was started from a {self.state['kind']}; use a new folder for another kind of input")
            self.state.update(kind=k, input=files)
        if "kind" not in self.state:
            raise InputError("give pictures, a text, a 3D model or a design to start with")
        stem = Path(self.state["input"]).stem if isinstance(self.state["input"], str) else self.out.name
        o["id"] = o["id"] or f"local:{conf.slug(stem) or 'model'}"
        if o["style"] not in remake.STYLES:
            raise InputError(f"unknown style '{o['style']}' (known: {', '.join(remake.STYLES)})")
        self.traced = self.state["kind"] == "model" and o["style"] == "trace"
        self.briefed = self.state["kind"] != "design" and not self.traced
        self.work = self.out / "model"                      # what generate or make writes
        names = [n for n, _ in self.steps()]
        if redo:
            if redo not in names:
                raise InputError(f"there is no step '{redo}' here; the steps are {', '.join(names)}")
            for n in names[names.index(redo):]:
                self.state["steps"].pop(n, None)

    def steps(self):
        o = self.state["options"]
        s = [("brief", self.brief), ("design", self.design)] if self.briefed else [("convert", self.convert)] if self.traced else []
        if not self.traced:
            s = [*s, ("check", self.check), *([("improve", self.improve)] if o["improve"] else []), ("rig", self.rig), ("generate", self.generate)]
        return [*s, ("effect", self.effect), ("sound", self.sound), ("mob", self.mob), ("inspect", self.inspect), *([("deploy", self.deploy)] if o["project"] else [])]

    def save(self):
        self.out.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=1, ensure_ascii=False) + "\n", "utf-8", newline="\n")
        asset.patient(lambda: tmp.replace(self.file))

    # ------------------------------------------------ steps: each gives (fingerprint of its sources, work to do)

    def source(self):
        return self.out / "brief" / "design.yaml" if self.briefed else Path(self.state["input"])

    def best(self):
        """The design to build from: made better, given bones, or as it came."""
        for n in ("rig", "improve"):
            f = self.state["steps"].get(n, {}).get("design")
            if f:
                return Path(f)
        return self.source()

    def brief(self):
        o, folder = self.state["options"], self.out / "brief"
        pictures, model = self.state["input"], self.state["kind"] == "model"

        def go():
            if o["analyzer"] == "command" and not self.command:
                raise InputError("the analyzer 'command' needs --command; it is not remembered, because it starts a program")
            if folder.exists() and any(folder.iterdir()):
                n = 1
                while (old := self.out / f"brief.old{n}").exists():
                    n += 1
                folder.rename(old)
                log.info("kept the previous brief and design as %s", old.name)
            if model:
                remake.brief(folder, pictures, o["id"], o["text"], o["height"], o["forward"], o["analyzer"], self.command)
            else:
                analyze.brief(folder, o["id"], pictures, o["text"], o["height"], o["analyzer"], self.command)
            return {"brief": str(folder / "brief.json")}
        if model:
            return _hash(Path(pictures), {k: o[k] for k in ("id", "text", "height", "forward", "analyzer")}), go
        return _hash([v for _, v in pictures], *(Path(p) for p, _ in pictures), {k: o[k] for k in ("id", "text", "height", "analyzer")}), go

    def design(self):
        f = self.source()
        broken = self.auto and designer.unfinished(f.parent)

        def go():
            if self.auto and (broken or not f.is_file()):
                designer.Designer(f.parent, designer.ROUNDS if self.rounds is None else self.rounds, self.state["options"]["motion"] == "auto", self._dress()).write()
            if not f.is_file():
                raise Wait(f"read {f.parent / 'brief.json'} and {analyze.GUIDE}, look at the pictures, and write {f}. Then start the same command again")
            return {"design": None}
        return _hash(f.is_file(), *(["unfinished"] if self.auto and designer.unfinished(f.parent) else [])), go

    def _dress(self):
        """What the designer is to add besides shape and motions: a wish in words, or auto. A file is taken as it is."""
        o = self.state["options"]
        return {k: o[k] for k in ("effects", "sounds", "mob") if o[k] and not self._is_file(o[k])}

    @staticmethod
    def _is_file(x):
        return bool(x and re.fullmatch(r"[^\n]{1,400}\.ya?ml", x))

    def check(self):
        f = self.source()

        def go():
            summary, notes = ds.review(ds.load(f))
            return {"summary": summary, "notes": notes, "review": bool(notes)}
        return _hash(f), go

    def improve(self):
        f, o = self.source(), self.state["options"]

        def go():
            r = improve.improve(f, self.out / "improved", quality=o["quality"], jobs=self.jobs)
            return {"design": str(f.parent / r["best"]), "before": r["before"], "after": r["after"], "left_to_do": r["left_to_do"], "review": bool(r["needs_a_person"])}
        return _hash(f.parent if self.briefed else f, o["quality"]), go

    def rig(self):
        f, o = Path(self.state["steps"].get("improve", {}).get("design") or self.source()), self.state["options"]

        def go():
            d = ds.load(f)
            if d.get("bones") or o["rig"] == "none":
                return {"design": None, "skipped": "the design has its bones" if d.get("bones") else "not wanted"}
            to = f.with_name(f"{f.stem}.rigged{f.suffix}")
            if f.suffix.lower() == ".json":
                return {"design": None, "skipped": "bones can only be added to a design written as YAML"}
            if to.exists():
                generate._aside(to)
            _, sk, text, notes, info = generate.rig(f, o["rig"])
            to.write_text(text, "utf-8", newline="\n")
            return {"design": str(to), "template": sk.template, "bones": len(sk.bones), "notes": notes, "review": bool(notes)}
        return _hash(f, o["rig"]), go

    def generate(self):
        f, o = self.best(), self.state["options"]
        d = ds.load(f) if f.is_file() else {}
        near = [f.parent / x for x in (d.get("motion"), d.get("effects"), *(i.get("file") for i in d.get("source", {}).get("images", []))) if x and x != "auto"]
        motion = self._motion(d)

        def go():
            r = generate.generate(f, self.work, o["quality"], self.jobs, motion=motion)
            return {"asset": str(self.work / "asset"), "counts": r["prototype_to_cuboids"]["counts"], "conflicts": r["conflicts"],
                    "reasons": r["prototype_to_cuboids"]["reasons"], "review": r["status"] != "ok"}
        bb = self._hand()
        return _hash(f, near, *(p for p in near if p.is_file()), o["quality"], motion, Path(motion) if motion and motion != "auto" else None, bb), go

    def _design(self):
        """Changes when the design or its motions do."""
        f = self.source()
        return _hash(f, *(p for p in [f.parent / f"{n}.yaml" for n in ("motion", "effects", "sounds", "mob")] if p.is_file()))

    def _motion(self, d):
        m = self.state["options"]["motion"]
        if d.get("motion") or m == "none" or not d.get("bones"):
            return None
        return m if m == "auto" else str(Path(m).resolve())

    def _hand(self):
        """Hash of a .bbmodel that a person saved since the last run; its changes have to be taken over."""
        try:
            last = json.loads((self.work / "report.json").read_text("utf-8")).get("files", {}).get("bbmodel")
        except (OSError, ValueError):
            last = self.state["steps"].get("convert", {}).get("bbmodel")
        now = next((hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(self.work.glob("*.bbmodel"))), None)
        return now if last and now != last else None

    def _take_over(self, config):
        """What `generate` does by itself: the edited parts and clips go to edited/ and stay in later conversions."""
        new, edited = self.work / "edited.new", self.work / "edited"
        shutil.rmtree(new, ignore_errors=True)
        x = edit.apply(self.work / "asset", next(iter(sorted(self.work.glob("*.bbmodel")))), new)["edits"]
        if not (x["parts"] or x["changed_clips"] or any(any(x[k].values()) for k in ("bones", "cuboids", "sockets", "meshes", "clips"))):
            shutil.rmtree(new)
            return []
        if edited.exists():
            edited.rename(generate._free(self.work / "edited.old"))
        new.rename(edited)
        lines = config.read_text("utf-8").splitlines()
        if not any(l.startswith("manual:") for l in lines):
            config.write_text("\n".join([*lines, "manual: {asset: edited}"]) + "\n", "utf-8", newline="\n")
        log.info("taking over the Blockbench changes: parts %s, clips %s", ", ".join(x["parts"]) or "none", ", ".join(x["changed_clips"]) or "none")
        return [{kind: sorted({n for v in x[kind].values() for n in v}), "conflict": f"changed in Blockbench, but {kind} always come from the model. Enter the change there"}
                for kind in ("bones", "sockets", "meshes") if any(x[kind].values())]

    def convert(self):
        f, o = Path(self.state["input"]), self.state["options"]
        c, m = self.work / "config.yaml", self.work / "motion.yaml"

        def go():
            fresh = not c.exists()
            conflicts = self._take_over(c) if hand else []
            rig = {"none": None}.get(o["rig"], o["rig"]) if fresh else None
            if rig in ("auto",) and fresh:
                from . import convert
                if len(convert.Prototype(f, make.fresh(height=o["height"], forward=o["forward"])).mesh.bones) > 1:
                    rig = None                                          # it has its own skeleton
            man, _ = make.make(f, o["quality"], o["height"], o["forward"], self.jobs, out=self.work, rig=rig,
                               motion=None if o["motion"] == "none" else o["motion"])
            bb = next(iter(sorted(self.work.glob("*.bbmodel"))))
            return {"asset": str(self.work / "asset"), "counts": man["counts"], "reasons": man["reasons"], "warnings": man["warnings"], "conflicts": conflicts,
                    "bbmodel": hashlib.sha256(bb.read_bytes()).hexdigest(), "review": man["status"] != "ok" or bool(conflicts)}
        hand = self._hand()
        return _hash(f, {k: o[k] for k in ("quality", "height", "forward", "rig", "motion")}, c, m, hand), go

    def effect(self):
        root, o = self.work / "asset", self.state["options"]
        mine, e = self.out / "effects.yaml", o["effects"]
        given = Path(e) if self._is_file(e) else None
        e = None if e == "auto" else e                      # only a designer can choose
        told = ds.load(self.best()).get("effects") if not self.traced and self.best().is_file() else None

        def go():
            if told:
                return {"skipped": "the design brought its own effects" + ("; --effects was not used" if e else ""), "review": bool(e)}
            if not e and not mine.is_file():
                return {"skipped": "no effects were asked for"}
            lost, before = [], self.state["steps"].get("effect", {})
            if given:
                spec = effects.read(given)
            elif e and (not mine.is_file() or before.get("text") not in (None, e)):
                text, spec, lost = effects.suggest(root, e)
                if mine.is_file():
                    generate._aside(mine)
                mine.write_text(text, "utf-8", newline="\n")
            else:
                spec, lost = effects.read(mine), before.get("not_understood", [])
            r = effects.attach(root, spec, self.work)
            return {"effects": list(r["effects"]), "timelines": list(r["timelines"]), "kept_by_hand": r["kept_by_hand"], "not_understood": lost, "text": None if given else e,
                    "review": bool(lost or r["kept_by_hand"])}
        made = [self.state["steps"].get(n, {}).get("at") for n in ("convert", "generate")]      # they write the pack anew, without effects
        return _hash(made, e, given, mine, told), go

    def sound(self):
        root, o = self.work / "asset", self.state["options"]
        given = Path(o["sounds"]) if self._is_file(o["sounds"]) else None
        f = given or next((p for p in (self.source().parent / "sounds.yaml", self.out / "sounds.yaml") if p.is_file()), None)

        def go():
            if not f:
                shutil.rmtree(self.work / "sounds", ignore_errors=True)
                sounds.remove(self.work / "pack", asset.read(root)["id"])
                return {"skipped": "nobody wrote sounds.yaml; docs/SOUNDS.md tells how" if o["sounds"] else "no sounds were asked for", "review": o["sounds"] not in (None, "auto")}
            r = sounds.attach(root, sounds.read(f), self.work)
            return {"sounds": list(r["sounds"]), "voice": r["voice"]}
        made = [self.state["steps"].get(n, {}).get("at") for n in ("convert", "generate")]
        return _hash(made, str(f), f), go

    def mob(self):
        """What the designer wrote, or the file that was given, and on top of it what a person set."""
        root, o = self.work / "asset", self.state["options"]
        given = Path(o["mob"]) if self._is_file(o["mob"]) else None
        files = [p for p in (given or self.source().parent / "mob.yaml", self.out / "mob.yaml") if p.is_file()]

        def go():
            if not o["mob"]:
                mob.remove(self.work / "pack", asset.read(root)["id"])
                (self.work / "mob.report.json").unlink(missing_ok=True)
                return {"skipped": "no mob was asked for"}
            f = mob.attach(root, mob.together(*(mob.read(p) for p in files)), self.work)
            return {"settings": f["settings"], "attacks": [a["clip"] for a in f["attacks"]], "can": f["can"]}
        made = [self.state["steps"].get(n, {}).get("at") for n in ("convert", "generate", "effect")]     # it shows their effects with its attacks
        return _hash(made, bool(o["mob"]), files and [str(p) for p in files], *files), go

    def inspect(self):
        """Everything once more, as the game will read it."""
        root = self.work / "asset"

        def go():
            d = asset.read(root)
            warnings = asset.validate(d, root)
            found = {n: x for n in d["animations"] if (x := animation.check_motion(d, asset.read_clip(d, root, n)))}
            seen = [performance.validate(p) for p in sorted((self.work / "pack").rglob("*.json")) if p.name.endswith((".vfx.json", ".timeline.json"))]
            return {"warnings": warnings, "motion_issues": found, "effect_files": len(seen), "clips": len(d["animations"]), "bones": len(d["bones"]),
                    "cuboids": len(d["cuboids"]), "review": bool(found)}
        return _hash(self.work / "pack" if (self.work / "pack").is_dir() else None), go

    def deploy(self):
        o = self.state["options"]

        def go():
            r = deploy.deploy(self.work, o["project"], o["name"])
            t = r["todo"]
            if not (t["new"] or t["update"] or t["conflict"] or t["remove"]):
                return {"plan": {k: len(v) for k, v in t.items()}, "id": r["id"], "placed": True}
            if not self.write:
                raise Wait(f"look at the plan: {', '.join(f'{len(v)} {k}' for k, v in t.items() if v)}. Start again with --write to copy the files into the project")
            r = deploy.deploy(self.work, o["project"], o["name"], True)
            return {"plan": {k: len(v) for k, v in t.items()}, "id": r["id"], "notes": r["notes"], "use": r["use"], "placed": True}
        return _hash(time.time()), go                       # the project may have changed: always look

    # ------------------------------------------------

    def run(self, until=None, write=False):
        """Returns the exit code."""
        if self.wish:
            if not self.briefed or not self.source().is_file():
                raise InputError("there is no design here yet that could be changed")
            self.save()
            self._fold()
            try:
                changed = designer.Designer(self.source().parent).change(self.work, self.wish, self.shown)
            except FactoryError as e:
                log.error("design    failed: %s. The model stays as it was", e)
                return e.exit_code
            self.state["answer"] = {"ask": self.wish, "changed": changed}
        code = self._pass(until, write)
        for _ in range(designer.ROUNDS):                    # the checks let it through, but it cannot be built
            step = next((n for n in ("rig", "generate") if self.state["steps"].get(n, {}).get("status") == "failed"), None)
            if not (self.auto and self.briefed and step and isinstance(self.stopped, (ConfigError, ValidationError))):
                break
            try:
                if not designer.Designer(self.source().parent).repair(step, str(self.stopped)):
                    break
            except FactoryError as e:
                log.error("design    failed: %s", e)
                return e.exit_code
            code = self._pass(until, write)
        if not self.auto or not self.briefed or until or code not in (0, EXIT_NEEDS_REVIEW) or not self.state.get("finished"):
            return code
        # what only shows in the finished model goes back to the designer, once for a design
        wrong, now = self._wrong(), self._design()
        if not wrong or self.state.get("polished") == now:
            return code
        try:
            again = designer.Designer(self.source().parent).finish(self.work, wrong)
        except FactoryError as e:                           # the model is complete; this would only have made it better
            log.warning("design    could not look at the finished model: %s", e)
            return code
        self.state["polished"] = self._design()
        self.save()
        return self._pass(until, write) if again else code

    def _fold(self):
        """What a person set goes to the designer's file, or it would win over what they ask for now."""
        mine, f = self.out / "mob.yaml", self.source().parent / "mob.yaml"
        if mine.is_file():
            f.write_text(mob.text(mob.together(mob.read(f) if f.is_file() else None, mob.read(mine))), "utf-8", newline="\n")
            mine.unlink()

    def _wrong(self):
        s = self.state["steps"]
        g = s.get("generate", {})
        return [*s.get("rig", {}).get("notes", []), *(x for x in g.get("reasons", []) if "motion" not in x and not x.startswith("clip ")),
                *(f"動き '{n}': {json.dumps(x, ensure_ascii=False)}" for n, xs in s.get("inspect", {}).get("motion_issues", {}).items() for x in xs[:6])]

    def _pass(self, until, write):
        """All steps once."""
        self.write, review = write, []
        self.state["finished"] = False
        names = [n for n, _ in self.steps()]
        if until and until not in names:
            raise InputError(f"there is no step '{until}' here; the steps are {', '.join(names)}")
        self.save()
        for name, step in self.steps():
            last = self.state["steps"].get(name, {})
            began = time.monotonic()
            try:
                print_, go = step()
                if last.get("status") == "done" and last.get("made_from") == print_:
                    log.info("%-9s nothing changed; kept", name)
                else:
                    log.info("%-9s ...", name)
                    got = go()
                    self.state["steps"][name] = {"status": "done", "at": round(time.time(), 3), "seconds": round(time.monotonic() - began, 1), **got, "made_from": step()[0]}
                    self.save()
            except Wait as w:
                self.state["steps"][name] = {"status": "waiting", "for": str(w)}
                self.save()
                log.warning("%-9s waiting: %s", name, w)
                return EXIT_NEEDS_REVIEW
            except (FactoryError, OSError, ValueError) as e:
                self.state["steps"][name], self.stopped = {"status": "failed", "error": str(e)}, e
                self.save()
                log.error("%-9s failed: %s. What was finished is kept; correct it and start the same command again", name, e)
                return getattr(e, "exit_code", 1)
            s = self.state["steps"][name]
            if s.get("skipped"):
                log.info("%-9s skipped: %s", name, s["skipped"])
            if s.get("review"):
                review.append(name)
                log.warning("%-9s look at it: %s", name, json.dumps({k: v for k, v in s.items() if k in ("notes", "skipped", "reasons", "conflicts", "not_understood", "kept_by_hand", "left_to_do", "motion_issues") and v},
                                                                 ensure_ascii=False)[:800])
            if name == until:
                break
        self.state["review"], self.state["finished"] = review, name == names[-1]
        self.save()
        return EXIT_NEEDS_REVIEW if review else 0
