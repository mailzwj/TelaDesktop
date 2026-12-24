"""GPU / driver / architecture detection for tela's hard requirements."""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .util import cuda_key

_NVSMI_CANDIDATES = [
    r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe",
    r"C:\Windows\System32\nvidia-smi.exe",
]

# Driver major.minor -> highest CUDA runtime that driver supports.
_DRIVER_CUDA_FLOOR = [
    (590.0, "13.1"),
    (580.0, "13.0"),
    (575.0, "12.9"),
    (570.0, "12.8"),
    (560.0, "12.6"),
    (555.0, "12.5"),
    (550.0, "12.4"),
    (545.0, "12.3"),
    (535.0, "12.2"),
    (530.0, "12.1"),
    (525.0, "12.0"),
    (520.0, "11.8"),
]

_MIN_CUDA = "12.8"
_SUPPORTED_CC = {
    7.5: "sm_75",  # Turing: RTX 20 / GTX 16 / Quadro RTX / T4
    8.6: "sm_86",
    8.9: "sm_89",
    12.0: "sm_120",
    12.1: "sm_121",
}


@dataclass
class GpuInfo:
    present: bool = False
    name: str = ""
    driver: str = ""
    memory_mb: int = 0
    compute_cap: float | None = None
    source: str = ""
    device_count: int = 1
    notes: list[str] = field(default_factory=list)

    @property
    def sm_arch(self) -> str | None:
        if self.compute_cap is None:
            return None
        return _SUPPORTED_CC.get(round(self.compute_cap, 1))

    @property
    def needs_sm75_kernel(self) -> bool:
        """Detected card is Turing (sm_75): RTX 20, GTX 16, Quadro RTX or T4.

        Official tela releases do not ship an sm_75 fatbin, so these cards need
        a self-compiled engine even though the architecture is supported.
        """
        return self.sm_arch == "sm_75"


@dataclass
class Readiness:
    supported: bool
    level: str  # ok | warn | block
    title: str
    detail: str
    reasons: list[str] = field(default_factory=list)


def _run(argv: list[str], timeout: int = 15) -> str:
    kwargs: dict = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x08000000
    try:
        proc = subprocess.run(argv, **kwargs)
        if proc.returncode == 0:
            return (proc.stdout or "").strip()
    except Exception:
        pass
    return ""


def find_nvidia_smi() -> str | None:
    found = shutil.which("nvidia-smi")
    if found:
        return found
    for candidate in _NVSMI_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    return None


def _float(value: str) -> float | None:
    try:
        return float(value.strip())
    except (TypeError, ValueError):
        return None


def _gpu_from_nvsmi() -> GpuInfo:
    exe = find_nvidia_smi()
    if not exe:
        return GpuInfo(notes=["未找到 nvidia-smi（未安装 NVIDIA 驱动？）"])

    query = "name,driver_version,memory.total,compute_cap"
    out = _run([exe, f"--query-gpu={query}", "--format=csv,noheader"])
    if not out:
        out = _run([exe, "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"])

    rows = []
    for line in out.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 3 and parts[0]:
            rows.append(parts)
    if not rows:
        return GpuInfo(notes=["nvidia-smi 未返回显卡信息"])

    names = []
    for parts in rows:
        if parts[0] not in names:
            names.append(parts[0])
    mem_mb = 0
    for parts in rows:
        m = re.search(r"(\d+)", parts[2])
        if m:
            mem_mb = max(mem_mb, int(m.group(1)))

    cc = _float(rows[0][3]) if len(rows[0]) > 3 else None
    if cc is not None and cc > 100:  # e.g. "120" instead of "12.0"
        cc = cc / 10.0

    return GpuInfo(
        present=True,
        name=" / ".join(names),
        driver=rows[0][1],
        memory_mb=mem_mb,
        compute_cap=cc,
        source="nvidia-smi",
        device_count=len(rows),
    )


def _gpu_from_registry() -> GpuInfo:
    try:
        import winreg
    except Exception:
        return GpuInfo(notes=["当前平台无 winreg"])

    name = ""
    driver = ""
    try:
        key = winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}",
        )
        with key:
            idx = 0
            while True:
                try:
                    sub = winreg.EnumKey(key, idx)
                except OSError:
                    break
                idx += 1
                if not sub.isdigit():
                    continue
                try:
                    with winreg.OpenKey(key, sub) as sk:
                        try:
                            desc = str(winreg.QueryValueEx(sk, "DriverDesc")[0])
                        except OSError:
                            desc = ""
                        try:
                            ver = str(winreg.QueryValueEx(sk, "DriverVersion")[0])
                        except OSError:
                            ver = ""
                    if desc and "nvidia" in desc.lower():
                        name, driver = desc, ver
                        break
                except OSError:
                    continue
    except OSError:
        return GpuInfo(notes=["注册表读取失败"])

    if not name:
        return GpuInfo(notes=["注册表未发现 NVIDIA 显卡"])
    return GpuInfo(present=True, name=name, driver=driver, source="registry")


def detect_gpu() -> GpuInfo:
    info = _gpu_from_nvsmi()
    if info.present:
        return info
    fallback = _gpu_from_registry()
    if fallback.present:
        fallback.notes.extend(info.notes)
        return fallback
    info.notes.extend(fallback.notes)
    return info


def max_cuda_for_driver(driver: str) -> str:
    m = re.match(r"(\d+)\.(\d+)", driver or "")
    if not m:
        return ""
    major = float(f"{m.group(1)}.{m.group(2)}")
    for floor, cuda in _DRIVER_CUDA_FLOOR:
        if major >= floor:
            return cuda
    return "11.8"


def host_ram_mb() -> dict:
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

    try:
        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
        return {
            "totalMb": int(stat.ullTotalPhys // (1024**2)),
            "availableMb": int(stat.ullAvailPhys // (1024**2)),
            "loadPercent": int(stat.dwMemoryLoad),
        }
    except Exception:
        return {"totalMb": 0, "availableMb": 0, "loadPercent": 0}


def disk_info(path: Path) -> dict:
    try:
        usage = shutil.disk_usage(path)
        return {
            "totalBytes": usage.total,
            "freeBytes": usage.free,
            "usedBytes": usage.used,
        }
    except OSError:
        return {"totalBytes": 0, "freeBytes": 0, "usedBytes": 0}


def evaluate(gpu: GpuInfo, ceiling: str | None = None) -> Readiness:
    reasons: list[str] = []
    if not gpu.present:
        return Readiness(
            supported=False,
            level="block",
            title="未检测到 NVIDIA 显卡",
            detail="tela 只支持 NVIDIA RTX 20 / 30 / 40 / 50 系列与 GTX 16 系，无法在 CPU 或其他显卡上运行。",
            reasons=["未找到 nvidia-smi 或 NVIDIA 驱动"],
        )

    ceiling = ceiling or max_cuda_for_driver(gpu.driver)
    if gpu.sm_arch is None:
        cc = f"{gpu.compute_cap:.1f}" if gpu.compute_cap is not None else "未知"
        reasons.append(f"计算能力 {cc} 不在支持范围（sm_75 / sm_86 / sm_89 / sm_120 / sm_121）")
    if ceiling and cuda_key(ceiling) < cuda_key(_MIN_CUDA):
        reasons.append(f"驱动 {gpu.driver} 最高支持 CUDA {ceiling}，需要 {_MIN_CUDA}+")

    if reasons:
        return Readiness(
            supported=False,
            level="block",
            title="当前硬件不在 tela 支持范围",
            detail="；".join(reasons) + "。请升级驱动或更换受支持的 RTX / GTX 16 系显卡。",
            reasons=reasons,
        )

    detail = f"{gpu.name} · {gpu.memory_mb / 1024:.0f} GB 显存 · 驱动 {gpu.driver}"
    if ceiling:
        detail += f" · 驱动支持 CUDA {ceiling}"
    if gpu.needs_sm75_kernel:
        # tela 引擎从 0.5.20 起支持 Turing，但官方发布包只含
        # sm_86 / sm_89 / sm_120 的 fatbin；所有 sm_75 卡都必须用自编译内核。
        detail += (
            "；tela 引擎虽已支持 sm_75，但官方发布包不含 sm_75 内核，"
            "需用 tela 源码按 -DCMAKE_CUDA_ARCHITECTURES=75 自编译引擎"
        )
    if gpu.memory_mb and gpu.memory_mb < 8 * 1024:
        return Readiness(
            supported=True,
            level="warn",
            title="可以运行，但显存偏小",
            detail=detail + "；建议使用 INT4 权重与 6/8 GB 显存档位。",
            reasons=[],
        )
    if gpu.needs_sm75_kernel:
        return Readiness(
            supported=True,
            level="warn",
            title="可以运行，但需自编译 sm_75 内核",
            detail=detail,
            reasons=[],
        )
    return Readiness(
        supported=True,
        level="ok",
        title="硬件就绪",
        detail=detail,
        reasons=[],
    )


def collect() -> dict:
    gpu = detect_gpu()
    ceiling = max_cuda_for_driver(gpu.driver)
    readiness = evaluate(gpu, ceiling)
    return {
        "gpu": {
            "present": gpu.present,
            "name": gpu.name or "未检测到",
            "driver": gpu.driver,
            "memoryMb": gpu.memory_mb,
            "computeCap": gpu.compute_cap,
            "smArch": gpu.sm_arch,
            "deviceCount": gpu.device_count,
            "source": gpu.source,
            "notes": gpu.notes,
        },
        "driverCudaCeiling": ceiling,
        "host": host_ram_mb(),
        "readiness": {
            "supported": readiness.supported,
            "level": readiness.level,
            "title": readiness.title,
            "detail": readiness.detail,
            "reasons": readiness.reasons,
        },
        "platform": {
            "os": f"{sys.platform} {os.environ.get('OS', '')}".strip(),
            "python": sys.version.split()[0],
        },
    }
