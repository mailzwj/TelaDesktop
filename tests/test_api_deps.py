from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import deps as deps_module
from app import paths
from app import server as server_module
from app.config import SettingsStore
from app.depservice import DependencyService
from app.deps import DependencyManager
from app.engine import EngineManager
from app.events import EventBus
from app.server import AppContext, create_app
from app.services import EngineService
from tests.conftest import LOOPBACK_CLIENT, session_cookie

TOKEN = "test-token"


def _fake_run(argv, **_kwargs):
    name = Path(argv[0]).name.lower()
    if name == "llama-server.exe":
        if argv[1] == "--version":
            return 0, "version: 1.1.1 (build 13171, commit x)\n"
        return 0, "Available devices:\n  CUDA0: NVIDIA GeForce RTX 5090\n"
    if name == "ffmpeg.exe":
        return 0, "ffmpeg version 8.0.1-full_build\n"
    if name == "ffprobe.exe":
        return 0, "ffprobe version 8.0.1-full_build\n"
    if name == "audiocpp_cli.exe":
        return 0, "audio.cpp 0.9.9\ngit: 488cdc6f\nbackends: cpu,cuda\n"
    return 127, "not found"


@pytest.fixture()
def api(tmp_path: Path, monkeypatch, fake_probe):
    monkeypatch.setenv("TELA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(server_module, "collect_hardware", lambda *_a, **_k: {})
    monkeypatch.setattr(deps_module, "_common_llama_paths", lambda: [])
    monkeypatch.setattr(deps_module, "_common_ffmpeg_paths", lambda: [])
    monkeypatch.setattr(deps_module, "_common_audio_paths", lambda: [])
    monkeypatch.setattr(paths, "llama_tools_dir", lambda: tmp_path / "tools" / "llama")
    monkeypatch.setattr(paths, "ffmpeg_tools_dir", lambda: tmp_path / "tools" / "ffmpeg")
    monkeypatch.setattr(paths, "ffmpeg_bin_dir", lambda: tmp_path / "tools" / "ffmpeg" / "bin")

    settings = SettingsStore(tmp_path / "config" / "settings.json")
    engine = EngineManager(root=tmp_path / "engines" / "tela")
    bus = EventBus()
    ctx = AppContext(
        settings=settings,
        engine=engine,
        bus=bus,
        service=EngineService(engine, bus),
        token=TOKEN,
        port=8792,
        jobs_root=tmp_path / "data" / "jobs",
        library_root=tmp_path / "data" / "library",
    )
    ctx.deps = DependencyManager(
        settings,
        which=lambda _name: None,
        run=_fake_run,
        env={},
        hardware_provider=lambda: {"driverCudaCeiling": "13.1"},
    )
    ctx.depservice = DependencyService(ctx.deps, bus)
    with TestClient(create_app(ctx), client=LOOPBACK_CLIENT) as client:
        client.cookies.set("tela_session", session_cookie(TOKEN))
        yield client, ctx, tmp_path


def test_deps_shape(api) -> None:
    client, _ctx, _tmp = api
    response = client.get("/api/deps")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"deps", "install"}
    assert body["deps"]["llama"]["state"] == "missing"
    assert body["deps"]["ffmpeg"]["required"] is True
    assert body["deps"]["audio"]["state"] == "missing"
    assert body["deps"]["audio"]["required"] is False
    assert body["install"]["busy"] is False


def test_install_unknown_dependency(api) -> None:
    client, _ctx, _tmp = api
    response = client.post("/api/deps/install", json={"name": "nope"})
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "DEP_NOT_FOUND"


def test_install_already_installed_requires_force(api) -> None:
    client, _ctx, tmp_path = api
    build = tmp_path / "tools" / "llama" / "b13171"
    build.mkdir(parents=True)
    (build / "llama-server.exe").write_text("fake", encoding="utf-8")

    response = client.post("/api/deps/install", json={"name": "llama"})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "DEP_ALREADY_INSTALLED"


def test_uninstall_managed_ffmpeg(api) -> None:
    client, _ctx, tmp_path = api
    bin_dir = tmp_path / "tools" / "ffmpeg" / "bin"
    bin_dir.mkdir(parents=True)
    (bin_dir / "ffmpeg.exe").write_text("fake", encoding="utf-8")
    (bin_dir / "ffprobe.exe").write_text("fake", encoding="utf-8")

    response = client.delete("/api/deps/ffmpeg")
    assert response.status_code == 200
    assert not bin_dir.exists()
    assert response.json()["deps"]["ffmpeg"]["state"] == "missing"


def test_bootstrap_includes_dependency_snapshot(api) -> None:
    client, _ctx, _tmp = api
    body = client.get("/api/bootstrap").json()
    assert "deps" in body
    assert "depInstall" in body
    assert "llama" in body["deps"]
    assert "audio" in body["deps"]


def test_audio_override_directory_is_detected_after_settings_save(api) -> None:
    client, _ctx, tmp_path = api
    package = tmp_path / "audio-v0.9.9-bin-windows-x64-cuda13.3"
    package.mkdir()
    (package / "audiocpp_cli.exe").write_text("fake", encoding="utf-8")

    saved = client.put("/api/settings", json={"patch": {"tools": {"audioPath": str(package)}}})
    assert saved.status_code == 200
    body = client.get("/api/deps").json()
    audio = body["deps"]["audio"]
    assert audio["state"] == "ok"
    assert audio["source"] == "override"
    assert audio["version"] == "0.9.9"
    assert audio["required"] is False


def test_audio_save_copies_result_to_chosen_path(api) -> None:
    client, ctx, tmp_path = api
    job_dir = tmp_path / "out" / "audio" / "clone" / "save-test"
    job_dir.mkdir(parents=True)
    (job_dir / "output.wav").write_bytes(b"RIFFfake")
    job = ctx.jobs.create(
        {
            "kind": "audio-clone",
            "mode": "audio-clone",
            "referencePath": "ref.wav",
            "text": "hello",
            "language": "auto",
            "model": "IndexTTS2.5-GGUF",
            "backend": "cpu",
        },
        title="音色克隆",
        argv=[],
        display="",
        output_path=str(job_dir / "output.wav"),
        job_id="audio-save-test",
    )
    chosen = tmp_path / "chosen" / "take"
    chosen.parent.mkdir()
    response = client.post(
        f"/api/audio/jobs/{job['id']}/save",
        json={"name": "output.wav", "path": str(chosen)},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["path"] == str(chosen.with_suffix(".wav"))
    assert chosen.with_suffix(".wav").read_bytes() == b"RIFFfake"


def test_audio_save_rejects_unknown_file(api) -> None:
    client, _ctx, _tmp = api
    response = client.post(
        "/api/audio/jobs/does-not-exist/save",
        json={"name": "output.wav", "path": "somewhere.wav"},
    )
    assert response.status_code == 404


def test_audio_status_reports_dependency_and_models(api) -> None:
    client, _ctx, _tmp = api
    body = client.get("/api/audio/status").json()
    assert body["dependency"]["key"] == "audio"
    assert body["models"]["root"].endswith("audio_models")
    assert body["models"]["ttsRoot"].endswith(("audio_models/tts", "audio_models\\tts"))
    assert body["models"]["asr"]["installed"] is False
    assert body["models"]["clones"] == []
    assert "renderBusy" in body


def test_audio_asr_with_missing_source_is_rejected(api) -> None:
    client, _ctx, _tmp = api
    response = client.post("/api/audio/asr", json={"sourcePath": "missing.wav"})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "AUDIO_SOURCE_MISSING"


def test_audio_clone_forwards_selected_model(api, monkeypatch) -> None:
    client, ctx, _tmp = api
    captured: dict[str, object] = {}

    def fake_submit_clone(reference_path, text, **kwargs):
        captured.update({"referencePath": reference_path, "text": text, **kwargs})
        return {"id": "clone-model-test", "status": "queued", "mode": "audio-clone"}

    monkeypatch.setattr(ctx.audio, "submit_clone", fake_submit_clone)
    response = client.post(
        "/api/audio/clone",
        json={
            "referencePath": "ref.wav",
            "text": "你好",
            "language": "ko",
            "model": "CosyVoice3-GGUF",
            "referenceText": "参考音频的文字",
        },
    )
    assert response.status_code == 200
    assert response.json()["job"]["id"] == "clone-model-test"
    assert captured["model"] == "CosyVoice3-GGUF"
    assert captured["language"] == "ko"
    assert captured["reference_text"] == "参考音频的文字"
