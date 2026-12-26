from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from app import engine as engine_module
from app.engine import EngineError, EngineManager
from app.util import sha256_file
from tests.conftest import make_engine_zip


def test_install_zip_activates_and_reports_version(manager: EngineManager, tmp_path: Path) -> None:
    zip_path = make_engine_zip(tmp_path / "tela-1.0.0.zip", "1.0.0")
    state = manager.install_zip(zip_path)

    assert state["active"]["version"] == "1.0.0"
    assert state["active"]["exists"] is True
    assert state["active"]["abi"] == 2
    assert state["active"]["source"] == "local"
    assert state["backup"] is None
    assert (manager.versions_dir / "1.0.0" / "tela.exe").is_file()
    assert state["reused"] is False


def test_update_keeps_one_backup_and_prunes_older(manager: EngineManager, tmp_path: Path) -> None:
    manager.install_zip(make_engine_zip(tmp_path / "1.0.0.zip", "1.0.0"))
    manager.install_zip(make_engine_zip(tmp_path / "1.1.0.zip", "1.1.0"))

    state = manager.public_state()
    assert state["active"]["version"] == "1.1.0"
    assert state["backup"]["version"] == "1.0.0"
    assert sorted(p.name for p in manager.versions_dir.iterdir()) == ["1.0.0", "1.1.0"]

    manager.install_zip(make_engine_zip(tmp_path / "1.2.0.zip", "1.2.0"))
    state = manager.public_state()
    assert state["active"]["version"] == "1.2.0"
    assert state["backup"]["version"] == "1.1.0"
    assert sorted(p.name for p in manager.versions_dir.iterdir()) == ["1.1.0", "1.2.0"]


def test_rollback_swaps_active_and_backup(manager: EngineManager, tmp_path: Path) -> None:
    manager.install_zip(make_engine_zip(tmp_path / "1.0.0.zip", "1.0.0"))
    manager.install_zip(make_engine_zip(tmp_path / "1.1.0.zip", "1.1.0"))

    state = manager.rollback()
    assert state["active"]["version"] == "1.0.0"
    assert state["backup"]["version"] == "1.1.0"
    assert state["rolledBackFrom"] == "1.1.0"
    assert state["rolledBackTo"] == "1.0.0"

    again = manager.rollback()
    assert again["active"]["version"] == "1.1.0"


def test_rollback_without_backup_raises(manager: EngineManager, tmp_path: Path) -> None:
    manager.install_zip(make_engine_zip(tmp_path / "1.0.0.zip", "1.0.0"))
    with pytest.raises(EngineError) as info:
        manager.rollback()
    assert info.value.code == "ENGINE_NO_BACKUP"


def test_activate_unknown_version_raises(manager: EngineManager) -> None:
    with pytest.raises(EngineError) as info:
        manager.activate("9.9.9")
    assert info.value.code == "ENGINE_NOT_FOUND"


def test_reinstall_same_version_reuses_payload(manager: EngineManager, tmp_path: Path) -> None:
    zip_path = make_engine_zip(tmp_path / "1.0.0.zip", "1.0.0")
    manager.install_zip(zip_path)
    state = manager.install_zip(zip_path)
    assert state["reused"] is True
    assert state["active"]["version"] == "1.0.0"


def test_failed_smoke_keeps_current_version(manager: EngineManager, tmp_path: Path) -> None:
    manager.install_zip(make_engine_zip(tmp_path / "1.0.0.zip", "1.0.0"))
    bad = make_engine_zip(tmp_path / "broken.zip", "broken")

    with pytest.raises(EngineError) as info:
        manager.install_zip(bad)

    assert info.value.code == "ENGINE_SMOKE_FAILED"
    assert manager.active_version() == "1.0.0"
    assert list(manager.staging_dir.iterdir()) == []


def test_zip_without_exe_is_rejected(manager: EngineManager, tmp_path: Path) -> None:
    import zipfile

    zip_path = tmp_path / "empty.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("readme.txt", "nothing here")

    with pytest.raises(EngineError) as info:
        manager.install_zip(zip_path)
    assert info.value.code == "ENGINE_EXE_MISSING"
    assert list(manager.staging_dir.iterdir()) == []


def test_expected_version_mismatch(manager: EngineManager, tmp_path: Path) -> None:
    zip_path = make_engine_zip(tmp_path / "1.0.0.zip", "1.0.0")
    with pytest.raises(EngineError) as info:
        manager.install_zip(zip_path, expected_version="2.0.0")
    assert info.value.code == "ENGINE_VERSION_MISMATCH"


def test_remove_refuses_active_or_backup(manager: EngineManager, tmp_path: Path) -> None:
    manager.install_zip(make_engine_zip(tmp_path / "1.0.0.zip", "1.0.0"))
    manager.install_zip(make_engine_zip(tmp_path / "1.1.0.zip", "1.1.0"))

    with pytest.raises(EngineError) as active_error:
        manager.remove("1.1.0")
    assert active_error.value.code == "ENGINE_IN_USE"

    with pytest.raises(EngineError) as backup_error:
        manager.remove("1.0.0")
    assert backup_error.value.code == "ENGINE_IN_USE"


def test_external_engine_is_read_only(tmp_path: Path, fake_probe) -> None:
    external = tmp_path / "external-tela"
    external.mkdir()
    (external / "tela.exe").write_text("0.4.27")

    manager = EngineManager(root=tmp_path / "engines", external_dir=external)
    state = manager.public_state()
    assert state["external"] is True
    assert state["installable"] is False
    assert state["active"]["version"] == "0.4.27"
    assert state["active"]["source"] == "linked"

    zip_path = make_engine_zip(tmp_path / "1.0.0.zip", "1.0.0")
    with pytest.raises(EngineError) as info:
        manager.install_zip(zip_path)
    assert info.value.code == "ENGINE_LINKED"

    verify = manager.verify()
    assert verify["ok"] is True
    assert verify["expected"] == "0.4.27"


def test_doctor_mapping(manager: EngineManager, tmp_path: Path) -> None:
    manager.install_zip(make_engine_zip(tmp_path / "1.0.0.zip", "1.0.0"))
    doctor = manager.doctor()

    assert doctor["ok"] is True
    assert doctor["engineVersion"] == "1.0.0"
    assert doctor["gpu"]["runtimeVersion"] == "13.5"
    assert doctor["models"]["checkpoints"] == ["h3.safetensors"]
    assert [check["id"] for check in doctor["checks"]] == [
        "gpu",
        "driver",
        "models",
        "media",
        "cache",
    ]
    assert all(check["status"] == "ok" for check in doctor["checks"])
    assert doctor["issues"] == []


def test_doctor_maps_the_0_5_22_shape(manager: EngineManager, tmp_path: Path, monkeypatch) -> None:
    """0.5.22 reports object checkpoints and plural component arrays."""
    manager.install_zip(make_engine_zip(tmp_path / "0.5.22.zip", "0.5.22"))
    fixture = Path(__file__).parent / "fixtures" / "doctor-0.5.22.json"
    payload = json.loads(fixture.read_text(encoding="utf-8"))
    monkeypatch.setattr(engine_module, "run_capture", lambda *a, **k: (0, json.dumps(payload)))

    doctor = manager.doctor()

    models = doctor["models"]
    assert models["checkpoints"] == ["minimax_h3_hybrid_fl2va_ref2va_b25-49-int4.safetensors"]
    assert models["textEncoder"] is True
    assert models["videoVaeDec"] is True
    # Unrelated bundles also contain "video"/"image"; the H3 file must win.
    assert models["videoVaeDecFile"] == "minimax_h3_video_vae_fp16.safetensors"
    assert models["imageVae"] == "ostris_h3_image_vae_fp16.safetensors"
    assert doctor["gpu"]["kernelImageOk"] is True
    assert doctor["gpu"]["cudaArchitectures"] == "86,89,120"
    assert all(check["status"] == "ok" for check in doctor["checks"])
    assert doctor["issues"] == []


def test_doctor_reports_missing_kernel_image(
    manager: EngineManager, tmp_path: Path, monkeypatch
) -> None:
    manager.install_zip(make_engine_zip(tmp_path / "0.5.22.zip", "0.5.22"))
    fixture = Path(__file__).parent / "fixtures" / "doctor-0.5.22.json"
    payload = json.loads(fixture.read_text(encoding="utf-8"))
    payload["gpu"].update(
        {
            "ok": False,
            "support": "no_kernel_image",
            "kernel_image_ok": False,
            "kernel_image_error": "no kernel image is available for execution on the device",
        }
    )
    monkeypatch.setattr(engine_module, "run_capture", lambda *a, **k: (0, json.dumps(payload)))

    doctor = manager.doctor()

    gpu_check = next(check for check in doctor["checks"] if check["id"] == "gpu")
    assert gpu_check["status"] == "error"
    assert doctor["gpu"]["kernelImageOk"] is False
    assert any(issue["code"] == "GPU_KERNEL_MISSING" for issue in doctor["issues"])


def test_doctor_flags_a_cu134_build_on_a_cu128_driver(
    manager: EngineManager, tmp_path: Path, monkeypatch
) -> None:
    """A 13.x archive needs a 13.0+ driver, not the generic 12.8 floor."""
    manager.install_zip(make_engine_zip(tmp_path / "0.5.22.zip", "0.5.22"))
    fixture = Path(__file__).parent / "fixtures" / "doctor-0.5.22.json"
    payload = json.loads(fixture.read_text(encoding="utf-8"))
    payload["gpu"]["runtime_version"] = 12080
    monkeypatch.setattr(engine_module, "run_capture", lambda *a, **k: (0, json.dumps(payload)))

    doctor = manager.doctor()

    driver = next(check for check in doctor["checks"] if check["id"] == "driver")
    assert driver["status"] == "error"
    assert "13.0" in driver["detail"]
    assert any(issue["code"] == "GPU_DRIVER_UNSUPPORTED" for issue in doctor["issues"])

    # A 12.8 build must keep tela's 12.8 floor, not relax it to 12.0.
    payload["gpu"]["runtime_version"] = 12060
    payload["build"]["cuda_toolkit"] = "12.8"
    doctor = manager.doctor()
    driver = next(check for check in doctor["checks"] if check["id"] == "driver")
    assert driver["status"] == "error"
    assert "12.8" in driver["detail"]


def test_doctor_does_not_count_an_unrelated_video_vae(
    manager: EngineManager, tmp_path: Path, monkeypatch
) -> None:
    manager.install_zip(make_engine_zip(tmp_path / "0.5.22.zip", "0.5.22"))
    fixture = Path(__file__).parent / "fixtures" / "doctor-0.5.22.json"
    payload = json.loads(fixture.read_text(encoding="utf-8"))
    payload["models"]["vaes"] = ["LTX23_video_vae_bf16.safetensors"]
    payload["models"]["missing_components"] = ["video_vae"]
    monkeypatch.setattr(engine_module, "run_capture", lambda *a, **k: (0, json.dumps(payload)))

    doctor = manager.doctor()

    assert doctor["models"]["videoVaeDec"] is False
    assert doctor["models"]["videoVaeDecFile"] == ""
    assert any(issue["code"] == "MODELS_MISSING" for issue in doctor["issues"])


def test_check_update_marks_newer_release(manager: EngineManager, tmp_path: Path) -> None:
    manager.install_zip(make_engine_zip(tmp_path / "0.4.27.zip", "0.4.27"))
    manager._fetch_release = lambda version=None: {  # type: ignore[method-assign]
        "tag_name": "v0.4.34",
        "name": "tela 0.4.34",
        "published_at": "2026-11-01T00:00:00Z",
        "body": "notes",
        "html_url": "https://example.invalid/release",
        "prerelease": False,
        "assets": [
            {
                "name": "tela-0.4.34-windows-x86_64.zip",
                "size": 123,
                "digest": "",
                "browser_download_url": "https://example.invalid/tela.zip",
            }
        ],
    }

    check = manager.check_update(force=True)
    assert check["latest"] == "0.4.34"
    assert check["updateAvailable"] is True
    assert check["windowsAsset"]["name"].endswith("windows-x86_64.zip")
    assert manager.public_state()["lastCheck"]["latest"] == "0.4.34"


def test_move_payload_retries_transient_lock(manager: EngineManager, tmp_path: Path, monkeypatch) -> None:
    zip_path = make_engine_zip(tmp_path / "1.0.0.zip", "1.0.0")
    real_replace = os.replace
    calls = {"count": 0}

    def flaky_replace(src, dst):  # noqa: ANN001
        calls["count"] += 1
        if calls["count"] == 1:
            raise PermissionError(13, "file is locked by another process")
        return real_replace(src, dst)

    monkeypatch.setattr(engine_module.os, "replace", flaky_replace)
    monkeypatch.setattr(engine_module.time, "sleep", lambda _seconds: None)

    state = manager.install_zip(zip_path)

    assert calls["count"] >= 2
    assert state["active"]["version"] == "1.0.0"


def test_move_payload_reports_paths_after_repeated_failure(manager: EngineManager, tmp_path: Path, monkeypatch) -> None:
    zip_path = make_engine_zip(tmp_path / "1.0.0.zip", "1.0.0")

    def locked_replace(_src, _dst):  # noqa: ANN001
        raise PermissionError(13, "still locked")

    monkeypatch.setattr(engine_module.os, "replace", locked_replace)
    monkeypatch.setattr(engine_module.time, "sleep", lambda _seconds: None)

    with pytest.raises(EngineError) as info:
        manager.install_zip(zip_path)

    assert info.value.code == "ENGINE_INSTALL_FAILED"
    assert "source=" in info.value.detail
    assert "target=" in info.value.detail
    assert manager.active_version() is None
    assert list(manager.staging_dir.iterdir()) == []


def test_successful_install_removes_cached_package(manager: EngineManager, tmp_path: Path) -> None:
    zip_path = make_engine_zip(tmp_path / "1.0.0.zip", "1.0.0")
    manager.install_zip(zip_path, cleanup_zip=True)
    assert not zip_path.exists()


def test_failed_install_keeps_cached_package(manager: EngineManager, tmp_path: Path) -> None:
    zip_path = make_engine_zip(tmp_path / "1.0.0.zip", "1.0.0")
    with pytest.raises(EngineError) as info:
        manager.install_zip(zip_path, expected_version="2.0.0", cleanup_zip=True)
    assert info.value.code == "ENGINE_VERSION_MISMATCH"
    assert zip_path.exists()


def test_install_release_reuses_cached_zip(manager: EngineManager, monkeypatch) -> None:
    version = "0.4.34"
    asset_name = f"tela-{version}-windows-x86_64.zip"
    cached = manager.downloads_dir / f"{version}-{asset_name}"
    make_engine_zip(cached, version)
    digest = sha256_file(cached)
    size = cached.stat().st_size

    manager._fetch_release = lambda version=None: {  # type: ignore[method-assign]
        "tag_name": f"v{version}" if version else "v0.4.34",
        "name": "tela 0.4.34",
        "published_at": "2026-11-01T00:00:00Z",
        "body": "",
        "html_url": "https://example.invalid/release",
        "prerelease": False,
        "assets": [
            {
                "name": asset_name,
                "size": size,
                "digest": f"sha256:{digest}",
                "browser_download_url": "https://example.invalid/tela.zip",
            }
        ],
    }
    downloads = {"count": 0}

    def fail_download(*_args, **_kwargs):  # noqa: ANN002, ANN003
        downloads["count"] += 1
        raise AssertionError("cached package should not be downloaded again")

    monkeypatch.setattr(manager, "_download_asset", fail_download)

    state = manager.install_release()

    assert downloads["count"] == 0
    assert state["active"]["version"] == version
    assert not cached.exists()


def test_keep_zip_provider_keeps_package_after_install(tmp_path: Path, fake_probe) -> None:
    manager = EngineManager(root=tmp_path / "engines" / "tela", keep_zip_provider=lambda: True)
    version = "0.4.34"
    asset_name = f"tela-{version}-windows-x86_64.zip"
    cached = manager.downloads_dir / f"{version}-{asset_name}"
    make_engine_zip(cached, version)
    digest = sha256_file(cached)
    size = cached.stat().st_size

    manager._fetch_release = lambda version=None: {  # type: ignore[method-assign]
        "tag_name": f"v{version}" if version else "v0.4.34",
        "name": "tela 0.4.34",
        "published_at": "2026-11-01T00:00:00Z",
        "body": "",
        "html_url": "https://example.invalid/release",
        "prerelease": False,
        "assets": [
            {
                "name": asset_name,
                "size": size,
                "digest": f"sha256:{digest}",
                "browser_download_url": "https://example.invalid/tela.zip",
            }
        ],
    }

    state = manager.install_release()

    assert state["active"]["version"] == version
    # The setting is wired into the same decision the env var controls.
    assert cached.exists()


def test_keep_zip_provider_unreadable_defaults_to_discard(tmp_path: Path, fake_probe) -> None:
    def broken() -> bool:
        raise RuntimeError("settings exploded")

    manager = EngineManager(root=tmp_path / "engines" / "tela", keep_zip_provider=broken)
    zip_path = make_engine_zip(tmp_path / "1.0.0.zip", "1.0.0")
    manager.install_zip(zip_path, cleanup_zip=not manager._state_settings_keep_zip())
    assert not zip_path.exists()


def _release_with(names: list[str]) -> dict:
    return {
        "tag_name": "v0.5.22",
        "name": "tela 0.5.22",
        "published_at": "2026-12-16T00:01:37Z",
        "body": "",
        "html_url": "https://example.invalid/release",
        "prerelease": False,
        "assets": [
            {
                "name": name,
                "size": 123,
                "digest": "",
                "browser_download_url": f"https://example.invalid/{name}",
            }
            for name in names
        ],
    }


def test_windows_asset_prefers_the_supported_cuda_build(manager: EngineManager, monkeypatch) -> None:
    # 0.5.20+ ships three Windows archives; the unsuffixed one aliases cu128 and
    # must not win over the driver-matched build.
    names = [
        "tela-windows-x86_64.zip",
        "tela-windows-x86_64-cu128.zip",
        "tela-windows-x86_64-cu134.zip",
    ]
    monkeypatch.setattr(engine_module, "preferred_cuda_asset", lambda: "-cu134.zip")
    manager._fetch_release = lambda version=None: _release_with(names)  # type: ignore[method-assign]

    check = manager.check_update(force=True)

    assert check["windowsAsset"]["name"] == "tela-windows-x86_64-cu134.zip"


def test_windows_asset_falls_back_to_cu128(manager: EngineManager, monkeypatch) -> None:
    names = [
        "tela-windows-x86_64.zip",
        "tela-windows-x86_64-cu128.zip",
        "tela-windows-x86_64-cu134.zip",
    ]
    monkeypatch.setattr(engine_module, "preferred_cuda_asset", lambda: "-cu128.zip")
    manager._fetch_release = lambda version=None: _release_with(names)  # type: ignore[method-assign]

    check = manager.check_update(force=True)

    assert check["windowsAsset"]["name"] == "tela-windows-x86_64-cu128.zip"


def test_cu128_host_never_gets_cu134_when_cu128_is_missing(manager: EngineManager, monkeypatch) -> None:
    # The legacy archive aliases cu128; it is the only safe fallback for an
    # older driver. Falling through to cu134 would install a build that cannot
    # start on that machine.
    names = ["tela-windows-x86_64.zip", "tela-windows-x86_64-cu134.zip"]
    monkeypatch.setattr(engine_module, "preferred_cuda_asset", lambda: "-cu128.zip")
    manager._fetch_release = lambda version=None: _release_with(names)  # type: ignore[method-assign]

    check = manager.check_update(force=True)

    assert check["windowsAsset"]["name"] == "tela-windows-x86_64.zip"


def test_windows_asset_falls_back_to_legacy_name(manager: EngineManager, monkeypatch) -> None:
    # Releases before the CUDA suffix existed only have the legacy archive.
    names = ["tela-windows-x86_64.zip", "SHA256SUMS.txt"]
    monkeypatch.setattr(engine_module, "preferred_cuda_asset", lambda: "-cu134.zip")
    manager._fetch_release = lambda version=None: _release_with(names)  # type: ignore[method-assign]

    check = manager.check_update(force=True)

    assert check["windowsAsset"]["name"] == "tela-windows-x86_64.zip"


def test_capabilities_probe_text_quant_values(manager: EngineManager, tmp_path: Path, monkeypatch) -> None:
    manager.install_zip(make_engine_zip(tmp_path / "0.5.22.zip", "0.5.22"))
    monkeypatch.setattr(engine_module.paths, "capabilities_dir", lambda: tmp_path / "capabilities")
    monkeypatch.setattr(
        engine_module,
        "run_capture",
        lambda *a, **k: (0, "Usage: tela render --quant text=w4a16 --preview auto"),
    )

    caps = manager.capabilities(refresh=True)

    assert caps["textQuant"] == ["w4a16"]

    monkeypatch.setattr(engine_module, "run_capture", lambda *a, **k: (0, "Usage: tela render --quant text=int8"))
    assert manager.capabilities(refresh=True)["textQuant"] == []


def test_capabilities_probe_preview_values(manager: EngineManager, tmp_path: Path, monkeypatch) -> None:
    """``--preview`` alone is old news; the accepted *values* decide the mode."""
    manager.install_zip(make_engine_zip(tmp_path / "0.5.22.zip", "0.5.22"))
    monkeypatch.setattr(engine_module.paths, "capabilities_dir", lambda: tmp_path / "capabilities")
    hud = (
        "hud:   --preview <auto|on|off|linear|vae|path>[:fps=<N>] (default auto: live HUD "
        "on TTY; auto-downloads 9.9 MB taeh3_decoder_int8.safetensors)\n"
        "       --preview-scale <0.5..4> (default 1: scale live preview and final Kitty image)"
    )
    monkeypatch.setattr(engine_module, "run_capture", lambda *a, **k: (0, "Usage: tela render\n" + hud))

    caps = manager.capabilities(refresh=True)
    assert caps["previewVae"] is True
    assert caps["previewFps"] is True
    assert caps["previewKitty"] is True
    assert caps["probeVersion"] == engine_module.CAPABILITY_PROBE_VERSION

    # 0.4/0.5.18-era help only lists on|off: no ``vae`` value, no fps modifier.
    monkeypatch.setattr(
        engine_module,
        "run_capture",
        lambda *a, **k: (0, "Usage: tela render --preview <on|off>\n       --preview-scale <0.5..4>"),
    )
    old = manager.capabilities(refresh=True)
    assert old["previewVae"] is False
    assert old["previewFps"] is False
    # No "Kitty" anywhere in the help text.
    assert old["previewKitty"] is False


def test_capabilities_probe_sampler_values(manager: EngineManager, tmp_path: Path, monkeypatch) -> None:
    """The selectable sampler list comes from the engine's own help enum."""
    manager.install_zip(make_engine_zip(tmp_path / "0.5.22.zip", "0.5.22"))
    monkeypatch.setattr(engine_module.paths, "capabilities_dir", lambda: tmp_path / "capabilities")
    help_text = (
        "usage: tela render [--sampler <lcm|euler|piflow|res_multistep|res_2s|er_sde|"
        "euler_ancestral|dpmpp_2m|dpmpp_2m_sde|dpmpp_3m_sde>]"
    )
    monkeypatch.setattr(engine_module, "run_capture", lambda *a, **k: (0, help_text))

    caps = manager.capabilities(refresh=True)
    assert caps["samplers"] == [
        "lcm",
        "euler",
        "piflow",
        "res_multistep",
        "res_2s",
        "er_sde",
        "euler_ancestral",
        "dpmpp_2m",
        "dpmpp_2m_sde",
        "dpmpp_3m_sde",
    ]
    assert caps["probeVersion"] == engine_module.CAPABILITY_PROBE_VERSION


def test_preferred_cuda_asset_follows_the_driver_ceiling(monkeypatch) -> None:
    class _Gpu:
        def __init__(self, driver: str) -> None:
            self.driver = driver

    monkeypatch.setattr(engine_module, "detect_gpu", lambda: _Gpu("580.97"))
    assert engine_module.preferred_cuda_asset() == "-cu134.zip"

    monkeypatch.setattr(engine_module, "detect_gpu", lambda: _Gpu("572.16"))
    assert engine_module.preferred_cuda_asset() == "-cu128.zip"

    # No driver string (probe failed) must not pin the host to cu128 forever.
    monkeypatch.setattr(engine_module, "detect_gpu", lambda: _Gpu(""))
    assert engine_module.preferred_cuda_asset() == "-cu134.zip"


def test_capabilities_latent_upscaler_is_version_gated(
    manager: EngineManager, tmp_path: Path, monkeypatch, fake_probe
) -> None:
    monkeypatch.setattr(engine_module.paths, "capabilities_dir", lambda: tmp_path / "capabilities")

    def fake_help(argv, **kwargs):
        if len(argv) > 1 and argv[1] == "--help":
            # Deliberately no --latent-upscaler: tela does not advertise it.
            return 0, "Usage: tela render --prompt <text> --steps <n>"
        return fake_probe(argv, **kwargs)

    monkeypatch.setattr(engine_module, "run_capture", fake_help)

    manager.install_zip(make_engine_zip(tmp_path / "0.5.18.zip", "0.5.18"))
    assert manager.capabilities(refresh=True)["latentUpscaler"] is False

    manager.install_zip(make_engine_zip(tmp_path / "0.5.22.zip", "0.5.22"))
    assert manager.capabilities(refresh=True)["latentUpscaler"] is True


def test_capabilities_unpruned_checkpoints_version_gated(
    manager: EngineManager, tmp_path: Path, monkeypatch, fake_probe
) -> None:
    """Unpruned Comfy-Org checkpoints need 0.5.21 (not visible in ``--help``)."""
    monkeypatch.setattr(engine_module.paths, "capabilities_dir", lambda: tmp_path / "capabilities")
    help_text = "Usage: tela render --prompt <text> --steps <n>"

    manager.install_zip(make_engine_zip(tmp_path / "0.5.20.zip", "0.5.20"))
    monkeypatch.setattr(engine_module, "run_capture", lambda *a, **k: (0, help_text))
    assert manager.capabilities(refresh=True)["unprunedCheckpoints"] is False

    monkeypatch.setattr(engine_module, "run_capture", fake_probe)
    manager.install_zip(make_engine_zip(tmp_path / "0.5.22.zip", "0.5.22"))
    monkeypatch.setattr(engine_module, "run_capture", lambda *a, **k: (0, help_text))
    assert manager.capabilities(refresh=True)["unprunedCheckpoints"] is True


def test_capabilities_gate_ideogram_on_0_5_21(
    manager: EngineManager, tmp_path: Path, monkeypatch, fake_probe
) -> None:
    monkeypatch.setattr(engine_module.paths, "capabilities_dir", lambda: tmp_path / "capabilities")
    help_text = "Usage: tela render --prompt <text> --steps <n> --snapback <on|off>\n"

    manager.install_zip(make_engine_zip(tmp_path / "0.5.20.zip", "0.5.20"))
    monkeypatch.setattr(engine_module, "run_capture", lambda *a, **k: (0, help_text))
    old = manager.capabilities(refresh=True)
    assert old["ideogram"] is False
    assert old["modelFamilies"] == ["h3"]

    # Install with the real probe so the fake exe reports its own version.
    monkeypatch.setattr(engine_module, "run_capture", fake_probe)
    manager.install_zip(make_engine_zip(tmp_path / "0.5.21.zip", "0.5.21"))
    monkeypatch.setattr(engine_module, "run_capture", lambda *a, **k: (0, help_text))
    new = manager.capabilities(refresh=True)
    assert new["ideogram"] is True
    assert new["modelFamilies"] == ["h3", "ideogram4"]
    assert new["probeVersion"] == engine_module.CAPABILITY_PROBE_VERSION


def test_capabilities_storyboard_shots_cap_follows_version(
    manager: EngineManager, tmp_path: Path, monkeypatch, fake_probe
) -> None:
    monkeypatch.setattr(engine_module.paths, "capabilities_dir", lambda: tmp_path / "capabilities")
    manager.install_zip(make_engine_zip(tmp_path / "0.5.22.zip", "0.5.22"))
    assert manager.capabilities(refresh=True)["storyboardMaxShots"] == 100
    manager.install_zip(make_engine_zip(tmp_path / "0.6.1.zip", "0.6.1"))
    assert manager.capabilities(refresh=True)["storyboardMaxShots"] == 64


def test_doctor_maps_the_0_6_1_shape_with_ideogram(
    manager: EngineManager, tmp_path: Path, monkeypatch
) -> None:
    manager.install_zip(make_engine_zip(tmp_path / "0.6.1.zip", "0.6.1"))
    fixture = Path(__file__).parent / "fixtures" / "doctor-0.6.1.json"
    payload = json.loads(fixture.read_text(encoding="utf-8"))
    monkeypatch.setattr(engine_module, "run_capture", lambda *a, **k: (0, json.dumps(payload)))

    doctor = manager.doctor()

    models = doctor["models"]
    assert models["checkpoints"] == [
        "minimax_h3_hybrid_fl2va_ref2va_b25-49-int4.safetensors",
        "ideogram_4.6_int8_convrot.safetensors",
    ]
    assert models["checkpointFamilies"] == {
        "minimax_h3_hybrid_fl2va_ref2va_b25-49-int4.safetensors": "h3",
        "ideogram_4.6_int8_convrot.safetensors": "ideogram4",
    }
    assert models["families"] == ["h3", "ideogram4"]
    assert models["h3Ready"] is True
    assert models["ideogramReady"] is True
    assert models["videoVaeDec"] is True
    assert doctor["ok"] is True
    assert doctor["issues"] == []


def test_doctor_accepts_ideogram_only_model_tree(
    manager: EngineManager, tmp_path: Path, monkeypatch
) -> None:
    manager.install_zip(make_engine_zip(tmp_path / "0.6.1.zip", "0.6.1"))
    fixture = Path(__file__).parent / "fixtures" / "doctor-0.6.1.json"
    payload = json.loads(fixture.read_text(encoding="utf-8"))
    payload["models"]["checkpoints"] = [
        {
            "name": "ideogram_4.6_int8_convrot.safetensors",
            "family": "ideogram4",
            "bytes": 9663676416,
            "capabilities": {"audio": False, "image": True, "video": False},
        }
    ]
    payload["models"]["text_encoders"] = ["qwen3vl_8b_int8_convrot.safetensors"]
    payload["models"]["vaes"] = ["flux2-vae.safetensors"]
    monkeypatch.setattr(engine_module, "run_capture", lambda *a, **k: (0, json.dumps(payload)))

    doctor = manager.doctor()

    models = doctor["models"]
    assert models["h3Ready"] is False
    assert models["ideogramReady"] is True
    assert models["videoVaeDec"] is False
    models_check = next(check for check in doctor["checks"] if check["id"] == "models")
    assert models_check["status"] == "ok"
    assert "Ideogram 4.6" in models_check["detail"]
    assert "视频 VAE" not in models_check["detail"]
    assert not any(issue["code"] == "MODELS_MISSING" for issue in doctor["issues"])


def _ideogram_only_doctor_payload() -> dict:
    fixture = Path(__file__).parent / "fixtures" / "doctor-0.6.1.json"
    payload = json.loads(fixture.read_text(encoding="utf-8"))
    payload["models"]["checkpoints"] = [
        {
            "name": "ideogram_4.6_int8_convrot.safetensors",
            "family": "ideogram4",
            "bytes": 9663676416,
            "capabilities": {"audio": False, "image": True, "video": False},
        }
    ]
    payload["models"]["text_encoders"] = ["qwen3vl_8b_int8_convrot.safetensors"]
    payload["models"]["vaes"] = ["flux2-vae.safetensors"]
    return payload


def test_doctor_names_ideogram_when_flux2_vae_missing(
    manager: EngineManager, tmp_path: Path, monkeypatch
) -> None:
    manager.install_zip(make_engine_zip(tmp_path / "0.6.1.zip", "0.6.1"))
    payload = _ideogram_only_doctor_payload()
    payload["models"]["vaes"] = []
    monkeypatch.setattr(engine_module, "run_capture", lambda *a, **k: (0, json.dumps(payload)))

    doctor = manager.doctor()

    models = doctor["models"]
    assert models["ideogramReady"] is False
    assert models["h3Ready"] is False
    models_check = next(check for check in doctor["checks"] if check["id"] == "models")
    assert models_check["status"] == "warn"
    # The present Ideogram family must be named even though the tree is incomplete.
    assert "Ideogram 4.6" in models_check["detail"]
    assert "视频 VAE" not in models_check["detail"]
    assert any(issue["code"] == "MODELS_MISSING" for issue in doctor["issues"])


def test_doctor_falls_back_to_the_filename_for_an_ideogram_family(
    manager: EngineManager, tmp_path: Path, monkeypatch
) -> None:
    manager.install_zip(make_engine_zip(tmp_path / "0.6.1.zip", "0.6.1"))
    payload = _ideogram_only_doctor_payload()
    for item in payload["models"]["checkpoints"]:
        item.pop("family", None)
    monkeypatch.setattr(engine_module, "run_capture", lambda *a, **k: (0, json.dumps(payload)))

    doctor = manager.doctor()

    models = doctor["models"]
    assert models["checkpointFamilies"] == {
        "ideogram_4.6_int8_convrot.safetensors": "ideogram4"
    }
    assert models["families"] == ["ideogram4"]
    assert "h3" not in models["families"]
    assert models["ideogramReady"] is True
    assert models["h3Ready"] is False


def test_doctor_ideogram_needs_the_qwen3vl_8b_text_encoder(
    manager: EngineManager, tmp_path: Path, monkeypatch
) -> None:
    manager.install_zip(make_engine_zip(tmp_path / "0.6.1.zip", "0.6.1"))
    payload = _ideogram_only_doctor_payload()
    payload["models"]["text_encoders"] = ["qwen3vl_32b_minimax_h3_int8_convrot.safetensors"]
    monkeypatch.setattr(engine_module, "run_capture", lambda *a, **k: (0, json.dumps(payload)))

    doctor = manager.doctor()

    models = doctor["models"]
    assert models["families"] == ["ideogram4"]
    assert models["ideogramReady"] is False
    models_check = next(check for check in doctor["checks"] if check["id"] == "models")
    assert models_check["status"] == "warn"


def test_doctor_ideogram_rejects_a_missing_text_encoder_component(
    manager: EngineManager, tmp_path: Path, monkeypatch
) -> None:
    manager.install_zip(make_engine_zip(tmp_path / "0.6.1.zip", "0.6.1"))
    payload = _ideogram_only_doctor_payload()
    payload["models"]["missing_components"] = ["text_encoder"]
    monkeypatch.setattr(engine_module, "run_capture", lambda *a, **k: (0, json.dumps(payload)))

    doctor = manager.doctor()

    models = doctor["models"]
    assert models["ideogramReady"] is False
    assert models["h3Ready"] is False
    models_check = next(check for check in doctor["checks"] if check["id"] == "models")
    assert models_check["status"] == "warn"


def test_doctor_ideogram_only_tree_never_reports_h3_ready(
    manager: EngineManager, tmp_path: Path, monkeypatch
) -> None:
    """H3 encoders on disk do not make an Ideogram-only checkpoint tree H3."""
    manager.install_zip(make_engine_zip(tmp_path / "0.6.1.zip", "0.6.1"))
    payload = _ideogram_only_doctor_payload()
    payload["models"]["text_encoders"].append(
        "qwen3vl_32b_minimax_h3_int8_convrot.safetensors"
    )
    payload["models"]["vaes"] = [
        "flux2-vae.safetensors",
        "minimax_h3_video_vae_fp16.safetensors",
    ]
    monkeypatch.setattr(engine_module, "run_capture", lambda *a, **k: (0, json.dumps(payload)))

    doctor = manager.doctor()

    models = doctor["models"]
    assert models["families"] == ["ideogram4"]
    assert models["h3Ready"] is False
    assert models["ideogramReady"] is True
    models_check = next(check for check in doctor["checks"] if check["id"] == "models")
    assert models_check["status"] == "ok"


def test_doctor_normalizes_and_filters_checkpoint_families(
    manager: EngineManager, tmp_path: Path, monkeypatch
) -> None:
    manager.install_zip(make_engine_zip(tmp_path / "0.6.1.zip", "0.6.1"))
    payload = _ideogram_only_doctor_payload()
    payload["models"]["checkpoints"] = [
        {
            "name": "ideogram_4.6_int8_convrot.safetensors",
            "family": " Ideogram4 ",
            "bytes": 9663676416,
            "capabilities": {"audio": False, "image": True, "video": False},
        },
        {
            "name": "future_model.safetensors",
            "family": "Future",
            "bytes": 1,
            "capabilities": {"audio": False, "image": True, "video": False},
        },
    ]
    monkeypatch.setattr(engine_module, "run_capture", lambda *a, **k: (0, json.dumps(payload)))

    doctor = manager.doctor()

    models = doctor["models"]
    assert models["checkpointFamilies"] == {
        "ideogram_4.6_int8_convrot.safetensors": "ideogram4",
        "future_model.safetensors": "future",
    }
    # Unknown families are not advertised as renderable, and never count as H3.
    assert models["families"] == ["ideogram4"]
    assert "h3" not in models["families"]
    assert models["ideogramReady"] is True


def test_cached_capabilities_backfills_the_derived_fields(
    manager: EngineManager, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(engine_module.paths, "capabilities_dir", lambda: tmp_path / "capabilities")
    cache_dir = tmp_path / "capabilities"
    cache_dir.mkdir()
    (cache_dir / "0.6.1.json").write_text(
        json.dumps({"version": "0.6.1", "probeVersion": 4, "flags": [], "subcommands": []}),
        encoding="utf-8",
    )

    cached = manager.cached_capabilities("0.6.1")

    assert cached is not None
    assert cached["probeVersion"] == 4
    assert cached["ideogram"] is True
    assert cached["modelFamilies"] == ["h3", "ideogram4"]
    assert cached["storyboardMaxShots"] == 64
