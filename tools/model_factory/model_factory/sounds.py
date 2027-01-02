"""Sounds of a model, worked out from a short description instead of taken from a recording.

    sounds.yaml -> <out>/sounds/<id>_1.ogg ..., pack/assets/<namespace>.<model>/sounds.json and sounds/,
                   pack/{assets,data}/<namespace>/model_engine/<model>/sounds.json (which sound at which time of which motion)

Every sound is a stack of layers: a throat, plain tones, noise, blows on a material and so on. Nothing is downloaded and no
service is asked. The same file gives the same sound again.
"""
from __future__ import annotations

import fnmatch
import io
import json
import logging
import math
import shutil
import zlib
from pathlib import Path

import numpy as np
import yaml
from jsonschema import Draft202012Validator
from scipy import signal
from scipy.io import wavfile

from . import asset
from .errors import ConfigError, FactoryError

log = logging.getLogger("model_factory")
RATE = 44100
USUAL = {"voice": {"pitch": 110, "bright": 0.45, "breath": 0.2, "rough": 0.25, "size": 1.5, "mouth": "oa", "attack": 0.06, "release": 0.25},
         "tone": {"pitch": 440, "attack": 0.01, "release": 0.1, "wave": "sine"},
         "noise": {"low": 300, "high": 3000, "attack": 0.05, "release": 0.2},
         "whoosh": {"low": 150, "high": 1400, "attack": 0.0, "release": 0.0},
         "hit": {"material": "stone", "size": 1, "bright": 0.5},
         "rumble": {"low": 25, "high": 110, "attack": 0.1, "release": 0.4},
         "crackle": {"density": 30, "low": 800, "high": 7000, "attack": 0.0, "release": 0.1},
         "chime": {"pitch": 900, "bright": 0.5}}
# of each material: partials (ratio, loudness, seconds to fade), pitch of the lowest, share and seconds of the noise of the blow
MATERIAL = {"stone": ([(1, 1, .05), (1.83, .6, .035), (2.71, .4, .025)], 190, .9, .05), "wood": ([(1, 1, .09), (2.57, .5, .05), (4.1, .25, .03)], 170, .4, .02),
            "metal": ([(1, 1, .9), (2.76, .7, .7), (5.4, .5, .45), (8.93, .3, .25)], 320, .25, .012), "glass": ([(1, 1, .35), (2.32, .8, .28), (4.25, .6, .2), (6.63, .5, .12)], 1400, .3, .01),
            "dirt": ([(1, 1, .05), (1.5, .4, .03)], 75, 1.1, .09), "bone": ([(1, 1, .045), (2.9, .7, .03), (5.2, .4, .02)], 520, .35, .012), "flesh": ([(1, 1, .07), (1.4, .5, .05)], 95, .6, .04)}
VOWELS = {"a": (800, 1250, 2700), "i": (300, 2250, 3000), "u": (330, 900, 2400), "e": (500, 1850, 2550), "o": (480, 850, 2600), "m": (250, 1100, 2200), "n": (280, 1500, 2500)}


def read(path) -> dict:
    try:
        d = yaml.safe_load(Path(path).read_text("utf-8"))
    except (OSError, UnicodeDecodeError) as e:
        raise ConfigError(f"cannot read sounds: {e}") from e
    except yaml.YAMLError as e:
        raise ConfigError(f"sounds are not valid YAML: {e}") from e
    return parse(d)


def parse(d):
    for s in d.get("sounds") or [] if isinstance(d, dict) else []:
        for l in s.get("layers") or [] if isinstance(s, dict) else []:
            if isinstance(l, dict) and isinstance(l.get("mouth"), bool):        # YAML reads the vowels o and n as yes
                l["mouth"] = "on" if l["mouth"] else "no"
    errs = [f"sounds {'/'.join(map(str, e.absolute_path)) or '(top)'}: {e.message[:300]}" for e in Draft202012Validator(asset.schema("sounds")).iter_errors(d)]
    if errs:
        raise ConfigError("; ".join(errs[:12]))
    ids = [s["id"] for s in d["sounds"]]
    for i in ids:
        if ids.count(i) > 1:
            raise ConfigError(f"sound '{i}' is defined twice")
    for p in d.get("plays", []):
        if p["sound"] not in ids:
            raise ConfigError(f"plays: there is no sound '{p['sound']}' in this file")
    for k, v in d.get("voice", {}).items():
        if v not in ids:
            raise ConfigError(f"voice {k}: there is no sound '{v}' in this file")
    for s in d["sounds"]:
        for l in s["layers"]:
            if l.get("at", 0) >= s["seconds"]:
                raise ConfigError(f"sound '{s['id']}': a layer starts at {l['at']} s, after the end at {s['seconds']} s")
            if {**USUAL[l["use"]], **l}.get("low", 0) >= {**USUAL[l["use"]], **l}.get("high", 1e9):
                raise ConfigError(f"sound '{s['id']}': low must be below high")
    return d


# ---------------------------------------------------------------- one layer

def _wander(rng, n, rate):
    """Smooth chance between -1 and 1, changing about `rate` times a second."""
    k = max(int(n / RATE * rate) + 3, 4)
    return np.interp(np.linspace(0, k - 1, n), np.arange(k), rng.uniform(-1, 1, k))


def _band(x, low, high):
    low, high = max(low, 15), min(high, RATE * 0.48)
    return signal.sosfilt(signal.butter(2, [low, max(high, low * 1.05)], "band", fs=RATE, output="sos"), x)


def _noise(rng, n, low, high):
    x = _band(rng.standard_normal(n), low, high)
    return x / (np.sqrt(np.mean(x ** 2)) + 1e-9) * 0.3


def _pitch(o, n, rng):
    """Hz at every sample."""
    a, b, u = o["pitch"], o.get("to", o["pitch"]), np.linspace(0, 1, n)
    f = a * (b / a) ** u * 2 ** (o.get("bend", 0) * np.sin(np.pi * u))
    t = np.arange(n) / RATE
    f = f * 2 ** (o.get("vibrato", 0) * 0.12 * np.sin(2 * np.pi * (5.5 + 0.8 * _wander(rng, n, 2)) * t))
    return np.clip(f, 15, RATE * 0.4)


def _saw(f):
    """A saw without the harmonics that would fold back."""
    dt = f / RATE
    p = np.cumsum(dt) % 1
    x = 2 * p - 1
    lo, hi = p < dt, p > 1 - dt
    a = p[lo] / dt[lo]
    x[lo] -= a + a - a * a - 1
    b = (p[hi] - 1) / dt[hi]
    x[hi] -= b * b + b + b + 1
    return x


def _resonate(x, f, width):
    f = min(max(f, 40), RATE * 0.45)
    b, a = signal.iirpeak(f, max(f / width, 0.5), fs=RATE)
    return signal.lfilter(b, a, x)


def voice(o, n, rng):
    """A buzzing throat behind a mouth. A rough one skips every second beat and is full of air."""
    rough = o["rough"]
    f = _pitch(o, n, rng) * (1 + 0.02 * _wander(rng, n, 12) + rough * 0.10 * _wander(rng, n, 45))
    buzz = _saw(f)
    half = np.cumsum(f / RATE) * np.pi                      # the beat an octave below
    buzz = buzz * (1 - 0.45 * rough + 0.45 * rough * np.sin(half)) * (1 + rough * 0.7 * _wander(rng, n, 70))
    low = _saw(f / 2) * rough * 0.5
    air = rng.standard_normal(n) * (0.55 + 0.45 * np.maximum(np.sin(2 * half), 0))
    x = (buzz + low) * (1 - o["breath"] * 0.7) + air * o["breath"] * 0.9
    shapes, out = [], np.zeros(n)
    for c in o["mouth"]:
        y = np.zeros(n)
        for k, v in enumerate(VOWELS[c]):
            v = v / o["size"] ** 0.55
            y += _resonate(x, v, 70 + 0.09 * v + 60 * rough) * (v / 300) ** 0.5 * (1.4, 0.5 + 0.9 * o["bright"], 0.1 + o["bright"])[k]
        shapes.append(y * (0.35 if c in "mn" else 1))
    at = np.linspace(0, max(len(shapes) - 1, 0), n)
    for k, y in enumerate(shapes):
        out += y * np.clip(1 - np.abs(at - k), 0, 1)
    body = signal.sosfilt(signal.butter(2, 260 / o["size"] ** 0.5, "low", fs=RATE, output="sos"), x) * 0.1
    top = signal.sosfilt(signal.butter(1, 1800 + 9000 * o["bright"], "low", fs=RATE, output="sos"), out + body)
    return top


def tone(o, n, rng):
    f = _pitch(o, n, rng)
    p = np.cumsum(f / RATE)
    w = o["wave"]
    x = np.sin(2 * np.pi * p) if w == "sine" else _saw(f) if w == "saw" else (_saw(f) - np.interp(np.arange(n) - RATE / f / 2, np.arange(n), _saw(f))) if w == "square" else 2 * np.abs(2 * (p % 1) - 1) - 1
    return x * (1 + o.get("rough", 0) * _wander(rng, n, 60)) * 0.5


def noise(o, n, rng):
    return _noise(rng, n, o["low"], o["high"]) * (1 + o.get("rough", 0) * 0.9 * _wander(rng, n, 30)) * 1.6


def whoosh(o, n, rng):
    """Air that grows brighter as it comes near and duller as it leaves."""
    x, out, bands = rng.standard_normal(n), np.zeros(n), 7
    edges = np.geomspace(o["low"], o["high"], bands + 1)
    u = np.linspace(0, 1, n)
    swell = np.sin(np.pi * u ** 0.8) ** 1.6
    for k in range(bands):
        near = np.clip(1 - np.abs(swell * (bands - 1) - k) / 2, 0, 1)
        out += _band(x, edges[k], edges[k + 1] * 1.2) * near
    return out * swell * 3.2


def hit(o, n, rng):
    partials, base, dust, short = MATERIAL[o["material"]]
    base = o.get("pitch", base / o["size"] ** 0.8)
    t, x = np.arange(n) / RATE, np.zeros(n)
    long = o["size"] ** 0.5
    for ratio, loud, fade in partials:
        f = base * ratio * rng.uniform(0.97, 1.03)
        if f < RATE * 0.45:
            x += loud * (1 if ratio == 1 else 0.4 + 1.2 * o["bright"]) * np.sin(2 * np.pi * f * t * (1 + 0.15 * np.exp(-t / 0.01)) + rng.uniform(0, 0.5)) * np.exp(-t / (fade * long))
    top = base * (6 + 26 * o["bright"])
    x += _noise(rng, n, max(base * 0.8, 30), max(min(top, 16000), base * 2)) * 3.5 * dust * np.exp(-t / (short * long))
    k = min(max(int(0.0015 * RATE), 1), n)
    x[:k] *= np.linspace(0, 1, k)
    return x * 0.55


def rumble(o, n, rng):
    return _noise(rng, n, o["low"], o["high"]) * (1 + 0.6 * _wander(rng, n, 9)) * 2.6


def crackle(o, n, rng):
    x = np.zeros(n)
    k = rng.poisson(o["density"] * n / RATE)
    x[rng.integers(0, n, k)] = rng.exponential(1, k) * rng.choice([-1, 1], k)
    return np.clip(_band(x, o["low"], o["high"]) * 7, -2, 2)


def chime(o, n, rng):
    t, x = np.arange(n) / RATE, np.zeros(n)
    f = _pitch(o, n, rng) / o["pitch"]
    for ratio, loud, fade in ((0.5, .35, 1.4), (1, 1, 1.0), (1.19, .35, .8), (2, .6, .55), (2.74, .4, .4), (4.07, .3, .25), (5.4, .2, .15)):
        g = o["pitch"] * ratio
        if g < RATE * 0.45:
            x += loud * (1 if ratio <= 1 else 0.3 + 1.4 * o["bright"]) * np.sin(2 * np.pi * g * np.cumsum(f) / RATE) * np.exp(-t / fade)
    k = min(int(0.002 * RATE), n)
    x[:k] *= np.linspace(0, 1, k)
    return x * 0.35


KINDS = {f.__name__: f for f in (voice, tone, noise, whoosh, hit, rumble, crackle, chime)}


def _shape(x, o):
    n = len(x)
    for s, back in ((o.get("attack", 0), False), (o.get("release", 0), True)):
        k = min(int(s * RATE), n)
        if k > 1:
            ramp = np.sin(np.linspace(0, np.pi / 2, k)) ** (1 if not back else 1.5)
            if back:
                x[-k:] *= ramp[::-1]
            else:
                x[:k] *= ramp
    return x


def take(s, number=0):
    """One take of a sound: samples between -1 and 1."""
    rng = np.random.default_rng([s.get("seed", 0), zlib.crc32(s["id"].encode()), number])
    n = max(int(s["seconds"] * RATE), 64)
    out = np.zeros(n)
    shift = 2 ** rng.uniform(-0.08, 0.08) if number else 1.0
    for l in s["layers"]:
        o = {**USUAL[l["use"]], **l}
        for k in ("pitch", "to"):
            if k in o:
                o[k] = o[k] * shift
        for r in range(o.get("repeat", 1)):
            a = int((o.get("at", 0) + r * o.get("every", 0.1)) * RATE)
            m = min(int(o.get("seconds", s["seconds"]) * RATE), n - a)
            if m < 32:
                break
            x = KINDS[o["use"]](o, m, rng)
            w = min(2048, m)                                # equally loud by itself, so that `volume` means the same everywhere
            x = x / (math.sqrt(signal.fftconvolve(x ** 2, np.ones(w) / w, "same").max()) + 1e-9) * 0.3
            out[a:a + m] += _shape(x, o) * o.get("volume", 1) * (rng.uniform(0.8, 1.0) if r else 1)
    if s.get("drive"):
        k = 1 + 9 * s["drive"]
        out = np.tanh(out / (np.abs(out).max() + 1e-9) * k) / np.tanh(k)
    if s.get("echo"):                                       # a room made of chance: noise that dies away
        long = 0.25 + 2.2 * s["echo"]
        t = np.arange(int(long * RATE)) / RATE
        room = _band(rng.standard_normal(len(t)) * np.exp(-t * 5 / long), 120, 5000)
        wet = signal.fftconvolve(out, room / np.sqrt((room ** 2).sum()))[:n]
        out = out + wet * (0.25 + 0.6 * s["echo"])
    out = signal.sosfilt(signal.butter(2, 22, "high", fs=RATE, output="sos"), out)
    k = min(int(0.004 * RATE), n // 4)
    out[:k // 4 + 1] *= np.linspace(0, 1, k // 4 + 1)
    out[-k:] *= np.linspace(1, 0, k)
    top = np.abs(out).max()
    if not np.isfinite(top) or top < 1e-6:
        raise ConfigError(f"sound '{s['id']}' came out silent")
    return out / top * 0.92 * s.get("volume", 1)


# ---------------------------------------------------------------- looking at a sound, for those who cannot hear it

def measure(x):
    """What can be said about a sound in numbers."""
    w = 1024
    loud = np.sqrt(np.convolve(x ** 2, np.ones(w) / w, "same"))
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
    f = np.fft.rfftfreq(len(x), 1 / RATE)
    share = np.cumsum(spec) / (spec.sum() + 1e-12)
    ring = np.nonzero(loud > loud.max() * 0.1)[0]
    return {"loudest_at": round(float(loud.argmax() / RATE), 2), "heard_until": round(float(ring[-1] / RATE), 2), "middle_hz": int(f[np.searchsorted(share, 0.5)]), "top_hz": int(f[np.searchsorted(share, 0.95)])}


def picture(x, width=560, height=150):
    """Waveform above, pitch over time below (30 Hz to 16 kHz, bright is loud). Pixels between 0 and 1."""
    pad = np.pad(x, (0, max(0, 4096 - len(x))))
    f, _, z = signal.stft(pad, RATE, nperseg=2048, noverlap=2048 - max(len(pad) // width, 32), boundary=None)
    rows = np.geomspace(16000, 30, height)
    z = np.abs(z)
    z = 20 * np.log10(z / z.max() + 1e-6)
    s = np.array([np.interp(rows, f, c) for c in z.T]).T
    s = np.clip((s + 70) / 70, 0, 1)[:, np.linspace(0, s.shape[1] - 1, width).astype(int)]
    low = np.stack([s ** 0.8, s ** 1.6 * 0.85, 0.25 * (s > 0) + 0.3 * s * (1 - s)], -1)
    top, half = np.full((60, width, 3), 0.11), 30
    for k, part in enumerate(np.array_split(x, width)):
        h = int(np.abs(part).max() * (half - 1)) if len(part) else 0
        top[half - h:half + h + 1, k] = (0.55, 0.82, 0.5)
    return np.clip(np.concatenate([top, low]), 0, 1)


# ---------------------------------------------------------------- files

def _ogg(x):
    try:
        import soundfile
    except (ImportError, OSError) as e:
        raise FactoryError(f"sounds need the package soundfile ({e}); run: python -m pip install soundfile") from e
    b = io.BytesIO()
    with soundfile.SoundFile(b, "w", RATE, 1, format="OGG", subtype="VORBIS") as f:
        for k in range(0, len(x), 4096):                    # some versions of the library break on long blocks
            f.write(x[k:k + 4096].astype(np.float32))
    return b.getvalue()


def plays(spec, clips):
    """{clip: [{time, sound, volume, pitch}]}. clips: {name: clip}, whose events can be named."""
    out = {}
    for p in spec.get("plays", []):
        c = clips.get(p["clip"])
        if c is None:
            raise ConfigError(f"plays: the model has no clip '{p['clip']}' (it has: {', '.join(clips) or 'none'})")
        at = p.get("at", 0)
        if isinstance(at, str) and at != "start":
            times = [x["time"] for x in c.get("events", []) if fnmatch.fnmatchcase(x["name"], at)]
            if not times:
                raise ConfigError(f"plays: no event of '{p['clip']}' is called '{at}' (it has: {', '.join(sorted({x['name'] for x in c.get('events', [])})) or 'none'})")
        else:
            times = [0.0 if at == "start" else float(at)]
        for t in times:
            t += p.get("delay", 0)
            if t > c["duration"] + 1e-6:
                if isinstance(at, str):
                    continue
                raise ConfigError(f"plays: {t:g} s lies after the end of '{p['clip']}' ({c['duration']:g} s)")
            if c["loop"]:
                t %= c["duration"]
            out.setdefault(p["clip"], []).append({"time": round(t, 4), "sound": p["sound"], "volume": p.get("volume", 1), "pitch": p.get("pitch", 1)})
    return {k: sorted(v, key=lambda x: x["time"]) for k, v in out.items()}


def space(ident):
    """The namespace the sounds of a model have to themselves, so that no sounds.json has to be shared."""
    return ident.replace(":", ".").replace("/", ".")


def build(ident, spec, clips):
    """({path below a pack: bytes}, {id: [samples of each take]}, {id: numbers})"""
    when, own = plays(spec, clips), space(ident)
    ns, name = ident.split(":")
    files, heard, facts, index = {}, {}, {}, {}
    for s in spec["sounds"]:
        heard[s["id"]] = [take(s, k) for k in range(s.get("variants", 1))]
        facts[s["id"]] = {"seconds": s["seconds"], **measure(heard[s["id"]][0])}
        index[s["id"]] = {"sounds": [{"name": f"{own}:{s['id']}_{k + 1}", "attenuation_distance": s.get("distance", 16)} for k in range(len(heard[s["id"]]))]}
        for k, x in enumerate(heard[s["id"]]):
            files[f"assets/{own}/sounds/{s['id']}_{k + 1}.ogg"] = _ogg(x)
    table = {"schemaVersion": 1, "clips": {c: [{**x, "sound": f"{own}:{x['sound']}"} for x in v] for c, v in when.items()}, "voice": {k: {"sound": f"{own}:{v}", "range": next(s for s in spec["sounds"] if s["id"] == v).get("distance", 16)} for k, v in spec.get("voice", {}).items()}}
    files[f"assets/{own}/sounds.json"] = (json.dumps(index, indent=1) + "\n").encode()
    for side in ("assets", "data"):
        files[f"{side}/{ns}/model_engine/{name}/sounds.json"] = (json.dumps(table, indent=1) + "\n").encode()
    return files, heard, facts


def remove(pack, ident):
    """Takes the sounds of this model out of a pack."""
    ns, name = ident.split(":")
    shutil.rmtree(Path(pack) / "assets" / space(ident), ignore_errors=True)
    for side in ("assets", "data"):
        (Path(pack) / side / ns / "model_engine" / name / "sounds.json").unlink(missing_ok=True)


def attach(root, spec, out):
    """Sounds for the result of generate or make: its folder sounds/ to listen to, and its pack."""
    root, out = Path(root), Path(out)
    d = asset.read(root)
    clips = {n: asset.read_clip(d, root, n) for n in d["animations"]}
    files, heard, facts = build(d["id"], spec, clips)
    to = out / "sounds"
    shutil.rmtree(to, ignore_errors=True)
    to.mkdir(parents=True)
    remove(out / "pack", d["id"])
    for rel, data in files.items():
        p = out / "pack" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        if rel.endswith(".ogg"):
            (to / Path(rel).name).write_bytes(data)
    for i, takes in heard.items():
        for k, x in enumerate(takes):                       # every browser can play these
            wavfile.write(to / f"{i}_{k + 1}.wav", RATE, np.round(x * 32767).astype(np.int16))
        asset.save_png(to / f"{i}.png", picture(takes[0]))
    when = plays(spec, clips)
    r = {"id": d["id"], "sounds": {s["id"]: {**facts[s["id"]], "takes": len(heard[s["id"]]), "note": s.get("note", ""), "clips": sorted({c for c, v in when.items() for x in v if x["sound"] == s["id"]})} for s in spec["sounds"]},
         "voice": spec.get("voice", {}), "plays": when}
    asset.dump(to / "sounds.json", r)
    return r
