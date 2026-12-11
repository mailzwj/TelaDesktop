"""Work around the tela 0.5.19 Windows code-page bug for ``nvidia-smi``.

Background
----------
tela 0.5.19 ships ``tela.manifest`` with ``<activeCodePage>UTF-8</activeCodePage>``
(sfumato-ai/tela#260, fixed by #262). That makes Windows decode every narrow
string in the process as UTF-8. 0.5.18 has no such manifest, so it uses the
system ANSI code page (CP936 here).

Before CUDA init, ``h3_open_ex()`` (engine.cpp) runs a VRAM preflight that shells
out to ``nvidia-smi`` and parses the *narrow* bytes it prints::

    nvidia-smi --query-gpu=index,pci.bus_id,uuid,name,memory.used,... --format=csv,...
    nvidia-smi --query-compute-apps=gpu_uuid,pid,process_name,used_gpu_memory --format=csv,...
    nvidia-smi pmon -c 1 -s m

``nvidia-smi.exe`` carries no UTF-8 manifest, so on a Chinese Windows it emits
GBK bytes for the process paths of whatever currently holds the GPU. 0.5.19
feeds those GBK bytes to ``std::filesystem::path`` / ``MultiByteToWideChar`` as
UTF-8, which fails with ``ERROR_NO_UNICODE_TRANSLATION`` (Win32 1113) and the
process aborts in well under a second::

    tela: No mapping for the Unicode character exists in the target multi-byte code page.

That is why the failure looks intermittent and unrelated to the user's model or
output paths: it fires only while some GPU-holding process lives under a
non-ASCII path (WeChat, QQ, a Chinese user name...). Measured on this machine:

    nvidia-smi GBK bytes  -> 0.5.19 exit 1 / 1113,  0.5.18 exit 0
    same bytes as UTF-8   -> 0.5.19 exit 0,          0.5.18 exit 0

The workaround
--------------
Put a ``nvidia-smi`` shim first on the render's ``PATH``. It runs the real
``nvidia-smi``, re-encodes stdout from the ANSI code page to UTF-8, and passes
stderr and the exit code through. The engine then decodes bytes that really are
UTF-8 and the bug disappears — no engine downgrade, no renaming, nothing for the
user to do.

Only engines that actually embed the manifest get the shim, so 0.5.18 and older
keep a byte-identical argv and environment.

A ``.cmd`` + PowerShell wrapper is used rather than a compiled binary: the engine
spawns ``nvidia-smi`` through ``_popen`` -> ``cmd.exe``, which honours ``PATHEXT``,
so ``nvidia-smi.cmd`` is found and executed exactly like the real ``.exe``. This
keeps the app free of a C toolchain or a runtime PyInstaller build, and the whole
thing is a few hundred bytes of text the user can read.
"""

from __future__ import annotations

import logging
import os
import shutil
import sys
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

SHIM_NAME = "nvidia-smi.cmd"
_SHIM_DIR_NAME = "nvsmi-shim"

# Re-encode the real nvidia-smi's ANSI output to UTF-8. Reading the child's raw
# bytes matters: letting PowerShell convert them would already lose the encoding.
_SHIM_PS1 = """\
$ErrorActionPreference = 'Stop'
$real = $env:TELA_NVSMI_REAL
if (-not $real) {{ $real = '{real}' }}
$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = $real
$psi.Arguments = ($args | ForEach-Object {{ if ($_ -match '\\s') {{ '"' + $_ + '"' }} else {{ $_ }} }}) -join ' '
$psi.RedirectStandardOutput = $true
$psi.RedirectStandardError = $true
$psi.UseShellExecute = $false
$psi.CreateNoWindow = $true
$proc = [System.Diagnostics.Process]::Start($psi)
$ms = New-Object System.IO.MemoryStream
$proc.StandardOutput.BaseStream.CopyTo($ms)
$err = $proc.StandardError.ReadToEnd()
$proc.WaitForExit()
$enc = [System.Text.Encoding]::GetEncoding({acp})
$text = $enc.GetString($ms.ToArray())
$utf8 = [System.Text.Encoding]::UTF8.GetBytes($text)
$out = [Console]::OpenStandardOutput()
$out.Write($utf8, 0, $utf8.Length)
$out.Flush()
if ($err) {{
  $ebytes = [System.Text.Encoding]::UTF8.GetBytes($enc.GetString([System.Text.Encoding]::UTF8.GetBytes($err)))
  $errout = [Console]::OpenStandardError()
  $errout.Write($ebytes, 0, $ebytes.Length)
  $errout.Flush()
}}
exit $proc.ExitCode
"""

_SHIM_CMD = """\
@echo off
rem Re-encode nvidia-smi output from the ANSI code page to UTF-8.
rem tela 0.5.19 has an activeCodePage=UTF-8 manifest and decodes these bytes as
rem UTF-8; ANSI bytes for non-ASCII process paths make it abort with Win32 1113.
rem See app/nvsmi.py. Do not edit: regenerated on each engine change.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0_shim.ps1" %*
"""


def _acp() -> int:
    """The ANSI code page nvidia-smi writes in."""
    if sys.platform != "win32":
        return 65001
    try:
        import ctypes

        return int(ctypes.WinDLL("kernel32").GetACP())
    except Exception:  # pragma: no cover - kernel32 is always present
        return 936


_manifest_cache: dict[str, bool] = {}


def exe_declares_utf8_manifest(exe: Path) -> bool:
    """True when this tela.exe embeds ``<activeCodePage>UTF-8</activeCodePage>``.

    The manifest is stored as plain XML inside the PE resource section, so a
    bounded byte scan is enough; it runs once per engine version.
    """
    key = str(exe).lower()
    cached = _manifest_cache.get(key)
    if cached is not None:
        return cached
    result = False
    try:
        raw = exe.read_bytes()
    except OSError:
        return False
    index = raw.find(b"activeCodePage")
    if index >= 0:
        window = raw[index : index + 400]
        result = b"UTF-8" in window or b"utf-8" in window
    if len(_manifest_cache) > 64:
        _manifest_cache.clear()
    _manifest_cache[key] = result
    return result


def needs_shim(engine: dict[str, Any] | None) -> bool:
    """True only for engines carrying the manifest that causes the bug."""
    if sys.platform != "win32" or not engine:
        return False
    exe = str(engine.get("exePath") or "")
    if not exe:
        return False
    path = Path(exe)
    return path.is_file() and exe_declares_utf8_manifest(path)


def find_real_nvidia_smi() -> str | None:
    """Locate the genuine nvidia-smi, never one of our own shims."""
    from .hardware import _NVSMI_CANDIDATES

    shim_dir = str(_shim_root() or "").lower()
    found = shutil.which("nvidia-smi")
    if found and str(Path(found).parent).lower() != shim_dir:
        return found
    for candidate in _NVSMI_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    return None


def _shim_root() -> Path | None:
    """A writable directory that is itself pure ASCII.

    ``cmd.exe`` and PowerShell both handle the path, but keeping it ASCII means
    the shim cannot itself trip over a code page — the very thing it fixes.
    """
    from . import paths as app_paths

    candidates: list[Path] = []
    try:
        candidates.append(app_paths.data_root() / _SHIM_DIR_NAME)
    except Exception:  # pragma: no cover - data root is always resolvable
        pass
    candidates.append(Path(os.environ.get("TEMP", r"C:\Windows\Temp")) / "TelaStudio-nvsmi")
    for candidate in candidates:
        try:
            str(candidate).encode("ascii")
        except UnicodeEncodeError:
            continue
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            probe = candidate / ".writable"
            probe.write_text("ok", encoding="ascii")
            probe.unlink(missing_ok=True)
            return candidate
        except OSError:
            continue
    return None


def _stamp(real: str) -> dict[str, Any]:
    return {"real": real, "acp": _acp(), "version": 2}


def ensure_shim(engine: dict[str, Any] | None) -> Path | None:
    """Create (or refresh) the shim directory; ``None`` when not applicable."""
    if not needs_shim(engine):
        return None
    real = find_real_nvidia_smi()
    if not real:
        log.warning("未找到 nvidia-smi，跳过 UTF-8 兼容层")
        return None
    root = _shim_root()
    if root is None:
        log.warning("没有可用的 ASCII 目录，跳过 nvidia-smi 兼容层")
        return None

    import json

    stamp_path = root / "shim.json"
    wanted = _stamp(real)
    try:
        current = json.loads(stamp_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        current = None
    target = root / SHIM_NAME
    if current == wanted and target.is_file():
        return root

    try:
        root.mkdir(parents=True, exist_ok=True)
        (root / "_shim.ps1").write_text(
            _SHIM_PS1.format(real=real, acp=_acp()), encoding="utf-8-sig"
        )
        # cmd.exe needs CRLF and the OEM code page; the body is pure ASCII.
        target.write_text(_SHIM_CMD.replace("\n", "\r\n"), encoding="ascii")
        stamp_path.write_text(json.dumps(wanted), encoding="utf-8")
    except OSError as exc:
        log.warning("无法建立 nvidia-smi 兼容层: %s", exc)
        return None
    log.info("已启用 nvidia-smi UTF-8 兼容层（引擎含 activeCodePage=UTF-8）")
    return root


def shim_env(engine: dict[str, Any] | None) -> dict[str, str]:
    """Environment additions for a render, or ``{}`` when no shim is needed."""
    root = ensure_shim(engine)
    if root is None:
        return {}
    return {"PATH": str(root) + os.pathsep + os.environ.get("PATH", "")}


def clear_cache() -> None:
    """Drop the manifest cache (tests, and after an engine change)."""
    _manifest_cache.clear()
