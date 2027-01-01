"""What this computer offers: memory, processors, Blender. Decides how many processes to use, never how a model looks."""
from __future__ import annotations

import ctypes
import functools
import glob
import importlib.metadata
import logging
import os
import platform
import shutil
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool

from .errors import ResourceError

log = logging.getLogger("model_factory")
GB = 1 << 30
MAIN, WORKER = 1.5, 0.8         # GB to leave for the main process and for each helper; measured on detailed dragons
MOST = 32                       # helpers; there are rarely more parts to share out, and Windows allows 61


def _windows():
    class Status(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong),
                    *((n, ctypes.c_ulonglong) for n in ("total", "free", "page", "page_free", "virtual", "virtual_free", "extended"))]
    s = Status()
    s.length = ctypes.sizeof(s)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)):
        return None
    return s.total, s.free


def _mac():
    total = int(subprocess.run(["/usr/sbin/sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=10).stdout)
    lines = subprocess.run(["/usr/bin/vm_stat"], capture_output=True, text=True, timeout=10).stdout.splitlines()
    page = int("".join(c for c in lines[0] if c.isdigit()))
    pages = {k.strip(): int(v.strip(" .")) for k, _, v in (x.partition(":") for x in lines[1:]) if v.strip(" .").isdigit()}
    return total, page * sum(pages.get(k, 0) for k in ("Pages free", "Pages inactive", "Pages speculative", "Pages purgeable"))


def _linux():
    with open("/proc/meminfo", encoding="ascii") as f:
        info = {k: int(v.split()[0]) * 1024 for k, _, v in (x.partition(":") for x in f)}
    return info["MemTotal"], info["MemAvailable"]


def memory():
    """(total, free) bytes, or None when the system does not tell."""
    try:
        return {"win32": _windows, "darwin": _mac}.get(sys.platform, _linux)()
    except (OSError, ValueError, KeyError, IndexError, AttributeError, subprocess.SubprocessError):
        return None


def jobs(mem=None, cpus=None):
    """How many processes fit. The result of a conversion does not depend on it."""
    cpus = cpus or os.cpu_count() or 1
    mem = mem or memory()
    fit = MOST if mem is None else int((mem[1] / GB - MAIN) / WORKER)
    return max(1, min(cpus, fit, MOST))


_state: tuple = ()


def _start(*state):
    global _state
    _state = state


def _run(work, item):
    return work(item, *_state)


def spread(work, items, count, *state):
    """{item: work(item, *state)}, on up to `count` processes. Helpers that die for lack of memory are replaced by
    fewer; the answers do not depend on how many there are. `work` must be a function of a module."""
    if count < 2 or len(items) < 2:
        return {i: work(i, *state) for i in items}
    done = {}
    while len(done) < len(items):
        left = [i for i in items if i not in done]
        try:
            with ProcessPoolExecutor(min(count, len(left)), initializer=_start, initargs=state) as ex:
                for i, r in zip(left, ex.map(functools.partial(_run, work), left)):
                    done[i] = r
        except (BrokenProcessPool, MemoryError) as e:
            if count == 1:
                raise ResourceError("not enough memory for this model at this fineness; close other programs, "
                                    "or choose a lower quality") from e
            count = max(1, min(count, len(left)) // 4)
            log.warning("a helper process ran out of memory; continuing with %d. This is slower but changes nothing else", count)
    return done


def blender():
    """Path of Blender, also where its installer puts it without telling the shell."""
    named = os.environ.get("MODEL_FACTORY_BLENDER")
    if named:
        if not os.path.isfile(named):
            raise ResourceError(f"MODEL_FACTORY_BLENDER names {named}, which is not a file")
        return named
    found = shutil.which("blender")
    if found:
        return found
    places = {"win32": [os.path.join(os.environ.get(v, ""), "Blender Foundation", "Blender*", "blender.exe")
                        for v in ("ProgramFiles", "ProgramW6432") if os.environ.get(v)],
              "darwin": ["/Applications/Blender*.app/Contents/MacOS/Blender",
                         os.path.expanduser("~/Applications/Blender*.app/Contents/MacOS/Blender")]}.get(sys.platform, [])
    hits = [x for p in places for x in glob.glob(p)]

    def version(path):          # "Blender 4.10" is newer than "Blender 4.9"
        digits = "".join(c if c.isdigit() else " " for c in path)
        return [int(x) for x in digits.split()]
    return max(hits, key=version) if hits else None


def _bpy():
    """Version of the bpy module, without starting it."""
    try:
        return importlib.metadata.version("bpy")
    except importlib.metadata.PackageNotFoundError:
        return None


def run_blender(script, *args, timeout=900):
    """Runs a script of this package in the background, in Blender or in the bpy module. (finished process, hint)."""
    exe = blender()
    hint = "" if exe else " (no Blender found. Install it from blender.org, name it in the environment variable MODEL_FACTORY_BLENDER, or `pip install bpy`, which needs Python 3.13)"
    cmd = [exe, "--background", "--factory-startup", "--disable-autoexec", "--python", str(script)] if exe else [sys.executable, "-P", str(script)]     # -P: our modules must not shadow Blender's
    return subprocess.run([*cmd, "--", *map(str, args)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout), hint


def describe():
    m = memory()
    return {"system": platform.platform(), "machine": platform.machine(), "python": platform.python_version(),
            "processors": os.cpu_count(), "memory_gb": m and round(m[0] / GB, 1), "free_gb": m and round(m[1] / GB, 1),
            "jobs": jobs(m), "blender": blender(), "bpy": _bpy(),
            "can_generate": bool(blender() or _bpy())}
