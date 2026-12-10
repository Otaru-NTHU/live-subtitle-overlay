"""Hardware detection (vendor-neutral facts only; engine presets live in core.engines.presets)."""

from __future__ import annotations

import ctypes
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field


@dataclass
class GPU:
    name: str
    vram_mb: int


@dataclass
class Hardware:
    os: str  # "windows" | "macos" | "linux"
    arch: str  # "x86_64" | "arm64"
    cpu_cores: int
    ram_mb: int
    nvidia: list[GPU] = field(default_factory=list)
    cuda_usable: bool = False  # CTranslate2 can see a CUDA device

    @property
    def apple_silicon(self) -> bool:
        return self.os == "macos" and self.arch == "arm64"

    @property
    def best_vram_mb(self) -> int:
        return max((g.vram_mb for g in self.nvidia), default=0)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["apple_silicon"] = self.apple_silicon
        return d


def _ram_mb() -> int:
    try:
        if sys.platform == "win32":

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
            return stat.ullTotalPhys // (1024 * 1024)
        if sys.platform == "darwin":
            out = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=3)
            return int(out.stdout.strip()) // (1024 * 1024)
        with open("/proc/meminfo", encoding="ascii") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) // 1024
    except Exception:
        pass
    return 0


def _nvidia_gpus() -> list[GPU]:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return []
    try:
        out = subprocess.run(
            [exe, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )  # fmt: skip
    except Exception:
        return []
    gpus = []
    for line in out.stdout.strip().splitlines():
        name, _, mem = line.rpartition(",")
        try:
            gpus.append(GPU(name=name.strip(), vram_mb=int(float(mem.strip()))))
        except ValueError:
            continue
    return gpus


def _cuda_usable() -> bool:
    try:
        import ctranslate2

        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def detect() -> Hardware:
    system = {"Windows": "windows", "Darwin": "macos"}.get(platform.system(), "linux")
    machine = platform.machine().lower()
    arch = "arm64" if machine in ("arm64", "aarch64") else "x86_64"
    gpus = _nvidia_gpus()
    return Hardware(
        os=system,
        arch=arch,
        cpu_cores=os.cpu_count() or 1,
        ram_mb=_ram_mb(),
        nvidia=gpus,
        cuda_usable=bool(gpus) and _cuda_usable(),
    )
