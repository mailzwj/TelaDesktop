from __future__ import annotations

import sys
from pathlib import Path

import pytest

from app import nvsmi


@pytest.fixture(autouse=True)
def _clear_cache() -> None:
    nvsmi.clear_cache()
    yield
    nvsmi.clear_cache()


def _fake_exe(tmp_path: Path, manifest: str | None) -> Path:
    """A stub tela.exe whose bytes either carry the UTF-8 manifest or not."""
    exe = tmp_path / "tela.exe"
    payload = b"MZ\x90\x00" + b"\x00" * 64
    if manifest is not None:
        payload += (
            b"<assembly><application><windowsSettings>"
            b'<activeCodePage xmlns="http://schemas.microsoft.com/SMI/2019/'
            b'WindowsSettings">' + manifest.encode("ascii") + b"</activeCodePage>"
            b"</windowsSettings></application></assembly>"
        )
    exe.write_bytes(payload)
    return exe


def test_utf8_manifest_is_detected(tmp_path: Path) -> None:
    assert nvsmi.exe_declares_utf8_manifest(_fake_exe(tmp_path, "UTF-8")) is True


def test_missing_manifest_is_not_detected(tmp_path: Path) -> None:
    # 0.5.18 has no activeCodePage element at all.
    assert nvsmi.exe_declares_utf8_manifest(_fake_exe(tmp_path, None)) is False


def test_non_utf8_codepage_is_not_detected(tmp_path: Path) -> None:
    assert nvsmi.exe_declares_utf8_manifest(_fake_exe(tmp_path, "936")) is False


def test_unreadable_exe_is_not_detected(tmp_path: Path) -> None:
    assert nvsmi.exe_declares_utf8_manifest(tmp_path / "nope.exe") is False


def test_manifest_scan_is_cached(tmp_path: Path) -> None:
    exe = _fake_exe(tmp_path, "UTF-8")
    assert nvsmi.exe_declares_utf8_manifest(exe) is True
    # Reading again must not touch the file; a deleted file still answers.
    exe.unlink()
    assert nvsmi.exe_declares_utf8_manifest(exe) is True


def test_needs_shim_only_for_manifest_engines(tmp_path: Path) -> None:
    new_dir = tmp_path / "new"
    new_dir.mkdir()
    new = {"exePath": str(_fake_exe(new_dir, "UTF-8")), "version": "0.5.19"}
    old_dir = tmp_path / "old"
    old_dir.mkdir()
    old = {"exePath": str(_fake_exe(old_dir, None)), "version": "0.5.18"}
    assert nvsmi.needs_shim(new) is True
    assert nvsmi.needs_shim(old) is False


def test_needs_shim_rejects_incomplete_engine() -> None:
    assert nvsmi.needs_shim(None) is False
    assert nvsmi.needs_shim({}) is False
    assert nvsmi.needs_shim({"version": "0.5.19"}) is False
    assert nvsmi.needs_shim({"exePath": "C:/missing/tela.exe"}) is False


def test_needs_shim_is_windows_only(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(nvsmi.sys, "platform", "linux")
    engine = {"exePath": str(_fake_exe(tmp_path, "UTF-8")), "version": "0.5.19"}
    assert nvsmi.needs_shim(engine) is False


def test_unaffected_engine_gets_no_environment_change(tmp_path: Path) -> None:
    old_dir = tmp_path / "old"
    old_dir.mkdir()
    engine = {"exePath": str(_fake_exe(old_dir, None)), "version": "0.5.18"}
    # A byte-identical environment is the invariant for every engine that does
    # not carry the manifest; this is what keeps 0.5.18 untouched.
    assert nvsmi.shim_env(engine) == {}


@pytest.mark.skipif(sys.platform != "win32", reason="cmd.exe shim is Windows only")
def test_shim_is_written_and_idempotent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    real = tmp_path / "real-nvidia-smi.exe"
    real.write_bytes(b"MZ")
    monkeypatch.setattr(nvsmi, "find_real_nvidia_smi", lambda: str(real))
    monkeypatch.setattr(nvsmi, "_shim_root", lambda: tmp_path / "shim")

    engine = {"exePath": str(_fake_exe(tmp_path, "UTF-8")), "version": "0.5.19"}
    root = nvsmi.ensure_shim(engine)
    assert root == tmp_path / "shim"
    assert (root / "nvidia-smi.cmd").is_file()
    assert (root / "_shim.ps1").is_file()

    # cmd.exe needs CRLF, and the wrapper must stay pure ASCII so it cannot
    # itself trip over the code page it is working around.
    body = (root / "nvidia-smi.cmd").read_bytes()
    assert b"\r\n" in body
    body.decode("ascii")

    # Second call must reuse the existing shim rather than rewrite it.
    stamp = (root / "shim.json").read_bytes()
    assert nvsmi.ensure_shim(engine) == root
    assert (root / "shim.json").read_bytes() == stamp


@pytest.mark.skipif(sys.platform != "win32", reason="cmd.exe shim is Windows only")
def test_shim_env_prepends_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    real = tmp_path / "real-nvidia-smi.exe"
    real.write_bytes(b"MZ")
    monkeypatch.setattr(nvsmi, "find_real_nvidia_smi", lambda: str(real))
    monkeypatch.setattr(nvsmi, "_shim_root", lambda: tmp_path / "shim")
    monkeypatch.setenv("PATH", r"C:\Windows\System32")

    engine = {"exePath": str(_fake_exe(tmp_path, "UTF-8")), "version": "0.5.19"}
    extra = nvsmi.shim_env(engine)
    assert extra["PATH"].split(";")[0] == str(tmp_path / "shim")
    assert extra["PATH"].endswith(r"C:\Windows\System32")


@pytest.mark.skipif(sys.platform != "win32", reason="cmd.exe shim is Windows only")
def test_missing_nvidia_smi_degrades_quietly(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # No driver: nothing to shim, and the render must still be attempted.
    monkeypatch.setattr(nvsmi, "find_real_nvidia_smi", lambda: None)
    monkeypatch.setattr(nvsmi, "_shim_root", lambda: tmp_path / "shim")
    engine = {"exePath": str(_fake_exe(tmp_path, "UTF-8")), "version": "0.5.19"}
    assert nvsmi.ensure_shim(engine) is None
    assert nvsmi.shim_env(engine) == {}


@pytest.mark.skipif(sys.platform != "win32", reason="cmd.exe shim is Windows only")
def test_unwritable_root_degrades_quietly(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    real = tmp_path / "real-nvidia-smi.exe"
    real.write_bytes(b"MZ")
    monkeypatch.setattr(nvsmi, "find_real_nvidia_smi", lambda: str(real))
    monkeypatch.setattr(nvsmi, "_shim_root", lambda: None)
    engine = {"exePath": str(_fake_exe(tmp_path, "UTF-8")), "version": "0.5.19"}
    assert nvsmi.ensure_shim(engine) is None


def test_shim_script_quotes_and_reencodes() -> None:
    # The generated script must read the child's raw bytes (decoding them later
    # would already have lost the encoding) and write UTF-8 out.
    text = nvsmi._SHIM_PS1
    assert "OpenStandardOutput" in text
    assert "GetEncoding({acp})" in text
    assert "UTF8.GetBytes" in text
    # stderr and the exit code must pass through, or the engine sees a failure.
    assert "exit $proc.ExitCode" in text


def test_shim_cmd_uses_pathext_resolvable_name() -> None:
    # The engine spawns nvidia-smi through _popen -> cmd.exe, which honours
    # PATHEXT; a .cmd is found exactly like the real .exe.
    assert nvsmi.SHIM_NAME == "nvidia-smi.cmd"
