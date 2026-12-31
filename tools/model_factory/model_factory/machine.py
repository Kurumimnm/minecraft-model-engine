"""What this computer offers: memory, processors, Blender. Decides how many processes to use, never how a model looks."""
from __future__ import annotations

import ctypes
import glob
import os
import platform
import shutil
import subprocess
import sys

GB = 1 << 30
MAIN, WORKER = 3.0, 0.8         # GB to leave for the main process and for each helper; measured on detailed dragons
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


def blender():
    """Path of Blender, also where its installer puts it without telling the shell."""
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


def describe():
    m = memory()
    return {"system": platform.platform(), "machine": platform.machine(), "python": platform.python_version(),
            "processors": os.cpu_count(), "memory_gb": m and round(m[0] / GB, 1), "free_gb": m and round(m[1] / GB, 1),
            "jobs": jobs(m), "blender": blender()}
