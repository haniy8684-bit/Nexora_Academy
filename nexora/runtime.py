"""Local runtime path policy and lightweight, on-demand resource observations."""
import os
import shutil
import sys
import tempfile
from pathlib import Path, PureWindowsPath

from .policy import require


def local_root(value=None, drive=None):
    raw = str(value or os.environ.get("NEXORA_RUNTIME") or (Path(tempfile.gettempdir()) / "nexora-runtime"))
    require(not raw.startswith(("//", chr(92) * 2)), "Network runtime paths are forbidden")
    if os.name != "nt":
        require(not PureWindowsPath(raw).drive, "Use a native local path")
    path = Path(raw).expanduser().resolve()
    backup = drive or os.environ.get("NEXORA_BACKUPS")
    if backup:
        dest = Path(backup).expanduser().resolve()
        require(not path.is_relative_to(dest) and not dest.is_relative_to(path), "Separate runtime and backup trees")
    if sys.platform.startswith("linux"):
        mounts = Path("/proc/self/mountinfo")
        if mounts.exists():
            relevant = []
            for line in mounts.read_text(encoding="utf-8", errors="surrogateescape").splitlines():
                before, after = line.split(" - ", 1)
                mount = Path(before.split()[4].replace(r"\040", " "))
                if path.is_relative_to(mount):
                    relevant.append((len(mount.parts), after.split()[0]))
            if relevant:
                fs = max(relevant)[1].lower()
                require(not fs.startswith(("fuse", "nfs", "cifs", "smb", "9p")), "Active DB requires local storage")
    elif os.name == "nt":
        import ctypes
        require(ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor)) != 4, "Mapped network drive")
    return path


def resources(root):
    available = None
    if sys.platform.startswith("linux"):
        info = Path("/proc/meminfo")
        if info.exists():
            for line in info.read_text(encoding="ascii").splitlines():
                if line.startswith("MemAvailable:"):
                    available = int(line.split()[1]) * 1024
                    break
    elif os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class Memory(ctypes.Structure):
            _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD)] + [
                (name, ctypes.c_uint64) for name in
                ("total", "available", "page_total", "page_free", "virtual_total", "virtual_free", "extended")]
        mem = Memory()
        mem.length = ctypes.sizeof(mem)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
            available = mem.available
    return {"logical_cpus": os.cpu_count(), "available_ram_bytes": available,
            "free_disk_bytes": shutil.disk_usage(root).free}
