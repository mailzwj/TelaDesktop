from __future__ import annotations

import base64
import json
import struct
import time
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import server as server_module
from app.config import SettingsStore
from app.engine import EngineManager
from app.events import EventBus
from app.inpaint import MAX_MASK_BYTES
from app.server import AppContext, create_app
from app.services import EngineService
from tests.conftest import LOOPBACK_CLIENT, make_engine_zip

TOKEN = "test-token"


def fake_hardware() -> dict:
    return {
        "gpu": {
            "present": True,
            "name": "NVIDIA GeForce RTX 5090",
            "driver": "621.47",
            "memoryMb": 32607,
            "computeCap": 12.0,
            "smArch": "sm_120",
            "deviceCount": 1,
            "source": "test",
            "notes": [],
        },
        "driverCudaCeiling": "13.5",
        "host": {"totalMb": 65536, "availableMb": 50000, "loadPercent": 12.0},
        "readiness": {
            "supported": True,
            "level": "ok",
            "title": "就绪",
            "detail": "硬件满足 tela 要求",
            "reasons": [],
        },
        "platform": {"os": "Windows 11", "python": "3.14"},
    }


def unsupported_hardware() -> dict:
    """A card the whitelist still rejects: A100 (sm_80), plenty of VRAM.

    sm_75 (RTX 20) used to stand in for "blocked"; it is supported now, so the
    fixture moved to the next architecture outside the supported set.
    """
    data = fake_hardware()
    data["gpu"].update(
        {
            "name": "NVIDIA A100-SXM4-80GB",
            "memoryMb": 81920,
            "computeCap": 8.0,
            "smArch": "sm_80",
        }
    )
    data["driverCudaCeiling"] = "13.1"
    data["readiness"] = {
        "supported": False,
        "level": "block",
        "title": "当前硬件不在 tela 支持范围",
        "detail": "计算能力 8.0 不在支持范围（sm_75 / sm_86 / sm_89 / sm_120 / sm_121）。",
        "reasons": ["计算能力 8.0 不在支持范围（sm_75 / sm_86 / sm_89 / sm_120 / sm_121）"],
    }
    return data


def turing_hardware() -> dict:
    """An RTX 2060: supported, but the official engine package has no sm_75 kernel."""
    data = fake_hardware()
    data["gpu"].update(
        {
            "name": "NVIDIA GeForce RTX 2060",
            "memoryMb": 6144,
            "computeCap": 7.5,
            "smArch": "sm_75",
        }
    )
    data["driverCudaCeiling"] = "13.1"
    data["readiness"] = {
        "supported": True,
        "level": "warn",
        "title": "可以运行，但需自编译 sm_75 内核",
        "detail": "NVIDIA GeForce RTX 2060 · 6 GB 显存 · 官方发布包不含 sm_75 内核，需自编译",
        "reasons": [],
    }
    return data


@pytest.fixture()
def app_env(tmp_path: Path, monkeypatch, fake_probe):
    monkeypatch.setenv("TELA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(server_module, "collect_hardware", fake_hardware)

    settings = SettingsStore(tmp_path / "config" / "settings.json")
    engine = EngineManager(root=tmp_path / "engines" / "tela")
    bus = EventBus()
    service = EngineService(engine, bus)
    ctx = AppContext(
        settings=settings,
        engine=engine,
        bus=bus,
        service=service,
        token=TOKEN,
        port=8791,
        jobs_root=tmp_path / "data" / "jobs",
        library_root=tmp_path / "data" / "library",
    )
    app = create_app(ctx)
    with TestClient(app, client=LOOPBACK_CLIENT) as client:
        yield client, ctx, tmp_path


@pytest.fixture()
def blocked_env(tmp_path: Path, monkeypatch, fake_probe):
    """Same app on a machine whose GPU arch stays outside the whitelist."""
    monkeypatch.setenv("TELA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(server_module, "collect_hardware", unsupported_hardware)

    settings = SettingsStore(tmp_path / "config" / "settings.json")
    engine = EngineManager(root=tmp_path / "engines" / "tela")
    bus = EventBus()
    service = EngineService(engine, bus)
    ctx = AppContext(
        settings=settings,
        engine=engine,
        bus=bus,
        service=service,
        token=TOKEN,
        port=8793,
        jobs_root=tmp_path / "data" / "jobs",
        library_root=tmp_path / "data" / "library",
    )
    with TestClient(create_app(ctx), client=LOOPBACK_CLIENT) as client:
        yield client, ctx, tmp_path


@pytest.fixture()
def turing_env(tmp_path: Path, monkeypatch, fake_probe):
    monkeypatch.setenv("TELA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(server_module, "collect_hardware", turing_hardware)

    settings = SettingsStore(tmp_path / "config" / "settings.json")
    engine = EngineManager(root=tmp_path / "engines" / "tela")
    bus = EventBus()
    service = EngineService(engine, bus)
    ctx = AppContext(
        settings=settings,
        engine=engine,
        bus=bus,
        service=service,
        token=TOKEN,
        port=8794,
        jobs_root=tmp_path / "data" / "jobs",
        library_root=tmp_path / "data" / "library",
    )
    with TestClient(create_app(ctx), client=LOOPBACK_CLIENT) as client:
        yield client, ctx, tmp_path


def test_requires_session_cookie(app_env) -> None:
    client, _ctx, _tmp = app_env
    assert client.get("/api/bootstrap").status_code == 403
    # Loading the SPA issues the HttpOnly session cookie.
    assert client.get("/").status_code == 200
    assert client.get("/api/bootstrap").status_code == 200


def test_bootstrap_shape(app_env) -> None:
    client, ctx, _tmp = app_env
    client.get("/")
    payload = client.get("/api/bootstrap").json()

    assert payload["app"]["name"] == "Tela Desktop"
    assert payload["app"]["port"] == 8791
    assert payload["hardware"]["gpu"]["smArch"] == "sm_120"
    assert payload["engine"]["active"] is None
    assert payload["engine"]["installable"] is True
    assert payload["firstRun"] is True
    # M1-C turns the runner on; the library and model centre are still M1-D/M3.
    assert payload["features"]["generation"] is True
    assert payload["features"]["library"] is True
    assert payload["features"]["models"] is True
    assert payload["settings"]["resolved"]["dataRoot"].endswith("data")
    # TAEH3 preview facts: no decoder in the empty model root, ANSI by default.
    assert payload["preview"]["enabled"] is True
    assert payload["preview"]["transport"] == "ansi"
    assert payload["preview"]["fps"] == 4
    assert payload["preview"]["taeh3"]["available"] is False
    assert payload["preview"]["modelId"] == "vae-taeh3-preview"


def test_preview_target_follows_engine_capabilities_and_assets(app_env) -> None:
    """``vae`` is only used when the file exists; a disabled preview uses ``linear``."""
    client, ctx, _tmp = app_env
    client.get("/")
    models = _tmp / "models"
    models.mkdir(parents=True, exist_ok=True)
    ctx.settings.update({"paths": {"models": str(models)}})
    decoder = models / "vae_approx" / "taeh3_decoder_int8.safetensors"
    decoder.parent.mkdir(parents=True, exist_ok=True)
    decoder.write_bytes(b"x")
    caps = {
        "flags": ["--preview", "--preview-scale"],
        "previewVae": True,
        "previewFps": True,
        "previewKitty": True,
    }

    args, meta = ctx._preview_target(caps)
    assert args == ["--preview", "vae:fps=4", "--preview-scale", "3"]
    assert meta == {"source": "taeh3", "transport": "ansi", "fps": 4}

    ctx.settings.update({"ui": {"samplingPreviewTransport": "kitty"}})
    args, meta = ctx._preview_target(caps)
    assert args == ["--preview", "vae:fps=4", "--preview-scale", "2"]
    assert meta["transport"] == "kitty"

    # Missing decoder: ``vae`` would abort the render, so ask for ``linear``.
    decoder.unlink()
    args, meta = ctx._preview_target(caps)
    assert args == ["--preview", "linear", "--preview-scale", "3"]
    assert meta["source"] == "linear"

    # Disabled preview still needs the HUD (step n/m) but must not pay for TAEH3.
    ctx.settings.update({"ui": {"samplingPreview": False, "samplingPreviewTransport": "ansi"}})
    args, meta = ctx._preview_target(caps)
    assert args == ["--preview", "linear", "--preview-scale", "0.5"]
    assert meta["source"] == "linear"

    # 0.5.18-era engine: only on|off, and no --preview-scale.
    ctx.settings.update({"ui": {"samplingPreview": True}})
    args, meta = ctx._preview_target({"flags": ["--preview"], "previewVae": False})
    assert args == ["--preview", "on"]
    assert meta["source"] == "auto"
    assert meta["transport"] == "ansi"


def test_settings_patch_deep_merges(app_env) -> None:
    client, _ctx, tmp_path = app_env
    client.get("/")
    models = tmp_path / "models"

    response = client.put(
        "/api/settings",
        json={"patch": {"ui": {"onboarded": True}, "paths": {"models": str(models)}}},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["settings"]["ui"]["onboarded"] is True
    assert body["settings"]["ui"]["language"] == "zh-CN"
    assert body["settings"]["engine"]["keepZip"] is False
    assert body["settings"]["library"]["sidecar"] is True
    assert body["resolved"]["models"] == str(models)

    bootstrap = client.get("/api/bootstrap").json()
    assert bootstrap["firstRun"] is False


def test_switching_local_model_is_rejected_while_server_runs(app_env, monkeypatch) -> None:
    client, ctx, _tmp = app_env
    client.get("/")
    ctx.settings.update({"promptAssistant": {"local": {"modelPath": "D:/llm/old.gguf"}}})
    monkeypatch.setattr(ctx.llm, "status", lambda: {"state": "ready", "model": "D:/llm/old.gguf"})

    response = client.put(
        "/api/settings",
        json={"patch": {"promptAssistant": {"local": {"modelPath": "D:/llm/new.gguf"}}}},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "LLM_MODEL_RUNNING"
    assert response.json()["error"]["detail"]
    # The rejected request must not have written anything.
    saved = ctx.settings.section("promptAssistant")["local"]["modelPath"]
    assert saved == "D:/llm/old.gguf"


def test_saving_the_same_local_model_while_running_is_allowed(app_env, monkeypatch) -> None:
    client, ctx, _tmp = app_env
    client.get("/")
    ctx.settings.update({"promptAssistant": {"local": {"modelPath": "D:/llm/old.gguf"}}})
    monkeypatch.setattr(ctx.llm, "status", lambda: {"state": "ready", "model": "D:/llm/old.gguf"})

    response = client.put(
        "/api/settings",
        json={
            "patch": {
                "promptAssistant": {
                    "local": {"modelPath": "D:/llm/old.gguf", "ctxSize": 16384}
                }
            }
        },
    )
    assert response.status_code == 200
    assert response.json()["settings"]["promptAssistant"]["local"]["ctxSize"] == 16384


def test_switching_local_model_is_allowed_when_server_stopped(app_env, monkeypatch) -> None:
    client, ctx, _tmp = app_env
    client.get("/")
    ctx.settings.update({"promptAssistant": {"local": {"modelPath": "D:/llm/old.gguf"}}})
    monkeypatch.setattr(ctx.llm, "status", lambda: {"state": "stopped"})

    response = client.put(
        "/api/settings",
        json={"patch": {"promptAssistant": {"local": {"modelPath": "D:/llm/new.gguf"}}}},
    )
    assert response.status_code == 200
    assert (
        response.json()["settings"]["promptAssistant"]["local"]["modelPath"]
        == "D:/llm/new.gguf"
    )


def test_saving_paths_invalidates_the_cached_doctor(app_env) -> None:
    """Doctor answers about one model root; changing the root must drop it.

    Otherwise rule 22 keeps reporting a filename mismatch for a file that the
    new root contains, which is exactly what the bug report showed.
    """
    client, ctx, tmp_path = app_env
    client.get("/")

    ctx.doctor._data = {
        "available": True,
        "models": {"dir": str(tmp_path / "old"), "textEncoder": False},
    }
    client.put("/api/settings", json={"patch": {"paths": {"models": str(tmp_path / "new")}}})
    assert ctx.doctor.cached() is None


def test_models_rescan_invalidates_the_cached_doctor(app_env) -> None:
    """「重新扫描」 is what a user presses after adding a missing model file."""
    client, ctx, tmp_path = app_env
    client.get("/")

    ctx.doctor._data = {
        "available": True,
        "models": {"dir": str(tmp_path / "models"), "textEncoder": False},
    }
    assert client.post("/api/models/scan").status_code == 200
    assert ctx.doctor.cached() is None


def test_expired_doctor_is_not_used_to_block_a_job(app_env) -> None:
    """Enqueueing cannot refresh doctor, so an expired verdict cannot block."""
    client, ctx, _tmp = app_env
    client.get("/")

    ctx.doctor._data = {"available": True, "models": {"dir": "x", "textEncoder": False}}
    ctx.doctor._at = 0.0  # older than any ttl
    assert ctx._doctor_models(refresh=False) is None

    # A fresh verdict is still used.
    ctx.doctor._at = time.time()
    assert ctx._doctor_models(refresh=False) is not None


def test_overview_models_block_follows_the_catalog(app_env) -> None:
    """The overview builds its "模型文件" line from doctor's ``models`` block.

    Doctor can describe a different (or stale) directory, so that block must be
    overlaid with the catalog verdict — otherwise the checklist says "尚未找到
    DiT / 文本编码器" while the体检 row above it says the roles are ready.
    """
    client, ctx, tmp_path = app_env
    client.get("/")

    root = tmp_path / "models"
    (root / "diffusion_models").mkdir(parents=True)
    (root / "diffusion_models" / "dit.safetensors").write_bytes(b"x" * 16)
    (root / "text_encoders").mkdir()
    (root / "text_encoders" / "te.safetensors").write_bytes(b"x" * 16)
    client.put("/api/settings", json={"patch": {"paths": {"models": str(root)}}})

    # Doctor disagrees: it reports an empty root.
    ctx.doctor._data = {
        "available": True,
        "ok": False,
        "checks": [],
        "issues": [{"code": "MODELS_MISSING", "severity": "error", "message": "缺少模型"}],
        "models": {
            "dir": str(root),
            "checkpoints": [],
            "textEncoder": False,
            "videoVaeEnc": True,
            "videoVaeDec": False,
        },
    }
    ctx.doctor._at = time.time()

    doc = client.get("/api/system/doctor").json()
    assert doc["models"]["ready"] is True
    assert doc["models"]["textEncoder"] is True
    assert doc["models"]["checkpoints"], "overview counts DiT from this list"
    assert doc["models"]["source"] == "catalog"

    boot = client.get("/api/bootstrap").json()
    assert boot["doctor"]["models"]["ready"] is True
    # A stale "models missing" complaint must not survive into the overview.
    codes = [issue.get("code") for issue in boot["doctor"]["issues"]]
    assert "MODELS_MISSING" not in codes


def test_stale_doctor_row_is_rechecked_instead_of_shown(app_env) -> None:
    """A cached "文本编码器缺失" must not surface once the files are there.

    The "tela doctor · 模型" row is inserted to explain a disagreement. If the
    disagreement is only stale cache, refresh doctor before rendering it —
    otherwise the体检 shows a contradicting verdict for a root that is ready.
    """
    client, ctx, tmp_path = app_env
    client.get("/")

    root = tmp_path / "models"
    (root / "diffusion_models").mkdir(parents=True)
    (root / "diffusion_models" / "dit.safetensors").write_bytes(b"x" * 16)
    (root / "text_encoders").mkdir()
    (root / "text_encoders" / "te.safetensors").write_bytes(b"x" * 16)
    client.put("/api/settings", json={"patch": {"paths": {"models": str(root)}}})

    # Stale cache from before the files existed.
    ctx.doctor._data = {
        "available": True,
        "ok": False,
        "checks": [],
        "issues": [],
        "models": {
            "dir": str(root),
            "checkpoints": [{"name": "dit.safetensors"}],
            "textEncoder": False,
            "videoVaeEnc": True,
            "videoVaeDec": False,
        },
    }
    ctx.doctor._at = time.time()

    doc = client.get("/api/system/doctor").json()
    rows = [c for c in doc.get("checks") or [] if c.get("id") == "doctor_models"]
    assert rows == [], "stale disagreement must be re-checked, not reported"
    assert doc["models"]["ready"] is True


def test_engine_install_endpoint_runs_pipeline(app_env) -> None:
    client, ctx, tmp_path = app_env
    client.get("/")
    zip_path = make_engine_zip(tmp_path / "tela-1.0.0.zip", "1.0.0")

    response = client.post("/api/engine/install", json={"zipPath": str(zip_path)})
    assert response.status_code == 200
    assert response.json()["install"]["state"] == "running"

    deadline = time.time() + 10
    while time.time() < deadline:
        state = client.get("/api/engine").json()
        if state["install"]["state"] != "running":
            break
        time.sleep(0.05)

    assert state["install"]["state"] == "succeeded", state["install"]
    assert state["engine"]["active"]["version"] == "1.0.0"
    assert state["engine"]["active"]["exists"] is True


def test_engine_install_rejects_symlink_zip(app_env) -> None:
    client, _ctx, tmp_path = app_env
    client.get("/")
    bad = tmp_path / "evil.zip"
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr("../escape.txt", "nope")

    response = client.post("/api/engine/install", json={"zipPath": str(bad)})
    assert response.status_code == 200

    deadline = time.time() + 10
    while time.time() < deadline:
        state = client.get("/api/engine").json()["install"]
        if state["state"] != "running":
            break
        time.sleep(0.05)

    assert state["state"] == "failed"
    assert state["error"]["code"] == "ENGINE_EXTRACT_FAILED"
    assert not (tmp_path / "escape.txt").exists()


def test_engine_install_refused_on_unsupported_gpu(blocked_env) -> None:
    """Issue #1 (P1): a card outside the whitelist must not be sent a ~600 MB download.

    Nothing is started, so the install state stays ``idle`` and no zip is
    fetched — the refusal happens before the pipeline picks a source.
    """
    client, _ctx, tmp_path = blocked_env
    client.get("/")

    response = client.post("/api/engine/install", json={"version": "1.0.0"})
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "ENGINE_GPU_UNSUPPORTED"
    assert "支持范围" in error["message"]
    assert "sm_80" in error["detail"] or "8.0" in error["detail"]

    # Importing a local zip is refused too: the machine cannot render either way.
    zip_path = make_engine_zip(tmp_path / "tela-1.0.0.zip", "1.0.0")
    zipped = client.post("/api/engine/install", json={"zipPath": str(zip_path)})
    assert zipped.status_code == 400
    assert zipped.json()["error"]["code"] == "ENGINE_GPU_UNSUPPORTED"

    assert client.get("/api/engine").json()["install"]["state"] == "idle"
    versions = tmp_path / "engines" / "tela" / "versions"
    assert not versions.exists() or list(versions.iterdir()) == []


def test_engine_release_install_blocked_on_sm75(turing_env, monkeypatch) -> None:
    """Official releases have no sm_75 kernel; do not spend the download on them."""
    client, ctx, _tmp = turing_env
    client.get("/")
    called: list[str | None] = []
    monkeypatch.setattr(
        ctx.service,
        "start_release",
        lambda version=None: called.append(version) or {"state": "running"},
    )

    response = client.post("/api/engine/install", json={"version": "1.0.0"})
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "ENGINE_SM75_KERNEL_REQUIRED"
    assert "自编译" in error["message"] or "自编译" in error["detail"]
    assert called == []
    assert client.get("/api/engine").json()["install"]["state"] == "idle"


def test_engine_zip_import_allowed_on_sm75(turing_env) -> None:
    client, _ctx, tmp_path = turing_env
    client.get("/")
    zip_path = make_engine_zip(tmp_path / "tela-1.0.0.zip", "1.0.0")

    response = client.post("/api/engine/install", json={"zipPath": str(zip_path)})
    assert response.status_code == 200

    deadline = time.time() + 10
    while time.time() < deadline:
        state = client.get("/api/engine").json()["install"]
        if state["state"] != "running":
            break
        time.sleep(0.05)

    assert state["state"] == "succeeded", state


def test_validate_does_not_report_ok_on_unsupported_gpu(blocked_env) -> None:
    """Issue #1 (P2): the estimate chip must not read green on a dead GPU."""
    client, _ctx, _tmp = blocked_env
    client.get("/")

    body = client.post("/api/validate", json={"spec": {"mode": "t2v"}}).json()
    estimate = body["estimate"]
    assert estimate["level"] == "block"
    assert any("架构" in note for note in estimate["notes"])
    # The numbers survive, so the UI can still show "≈ 4.5 GB".
    assert estimate["vramPeakMb"] > 0

    # The block also comes from the rule layer, not just the chip.
    assert any(issue["code"] == "V01_GPU_ARCH" for issue in body["issues"])


def test_verify_accepts_empty_payload(app_env) -> None:
    client, ctx, tmp_path = app_env
    client.get("/")
    manager = ctx.engine
    manager.install_zip(make_engine_zip(tmp_path / "tela-1.0.0.zip", "1.0.0"))

    response = client.post("/api/engine/verify", json={})
    assert response.status_code == 200
    assert response.json()["verify"]["ok"] is True
    assert response.json()["verify"]["version"] == "1.0.0"


def test_engine_change_blocked_while_job_runs(app_env) -> None:
    """Switching the engine mid-render would kill the run; refuse with 409."""
    client, ctx, tmp_path = app_env
    client.get("/")
    ctx.engine.install_zip(make_engine_zip(tmp_path / "tela-1.0.1.zip", "1.0.1"))

    job = ctx.jobs.create({"mode": "i2v"}, title="busy", argv=[], display="")
    ctx.jobs.mark_started(job["id"], pid=None, engine_version="1.0.0")

    for path_, payload in (
        ("/api/engine/verify", {}),
        ("/api/engine/activate", {"version": "1.0.1"}),
        ("/api/engine/rollback", None),
        ("/api/engine/install", {"version": "1.0.1"}),
    ):
        response = client.post(path_, json=payload) if payload is not None else client.post(path_)
        assert response.status_code == 409, path_
        error = response.json()["error"]
        assert error["code"] == "ENGINE_BUSY"
        assert "正在运行" in error["message"]

    remove = client.delete("/api/engine/versions/1.0.0")
    assert remove.status_code == 409
    assert remove.json()["error"]["code"] == "ENGINE_BUSY"

    # Once the job is no longer running the same call goes through.
    ctx.jobs.finish(job["id"], "cancelled")
    assert client.post("/api/engine/verify", json={}).status_code == 200


def test_error_envelope_for_missing_engine(app_env) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    response = client.post("/api/engine/verify", json={})
    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "ENGINE_NOT_FOUND"
    assert error["message"]


def test_external_engine_blocks_install(tmp_path: Path, monkeypatch, fake_probe) -> None:
    monkeypatch.setenv("TELA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(server_module, "collect_hardware", fake_hardware)
    external = tmp_path / "external"
    external.mkdir()
    (external / "tela.exe").write_text("0.4.27")

    settings = SettingsStore(tmp_path / "config" / "settings.json")
    engine = EngineManager(root=tmp_path / "engines", external_dir=external)
    bus = EventBus()
    ctx = AppContext(
        settings=settings,
        engine=engine,
        bus=bus,
        service=EngineService(engine, bus),
        token=TOKEN,
        port=8792,
        external_engine=True,
        jobs_root=tmp_path / "data" / "jobs",
        library_root=tmp_path / "data" / "library",
    )
    with TestClient(create_app(ctx), client=LOOPBACK_CLIENT) as client:
        client.get("/")
        response = client.post("/api/engine/install", json={"version": "1.0.0"})
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "ENGINE_LINKED"
        assert client.get("/api/bootstrap").json()["features"]["engineManagement"] is False


def test_diagnostics_zip(app_env) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    response = client.post("/api/system/diagnostics", json={"includeSettings": True, "includeLogs": False})
    assert response.status_code == 200
    target = Path(response.json()["path"])
    assert target.is_file()
    with zipfile.ZipFile(target) as zf:
        names = set(zf.namelist())
        assert {"meta.json", "settings.redacted.json", "doctor.json", "README.txt"} <= names


def test_logs_tail_empty(app_env) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    response = client.get("/api/logs/tail?lines=50")
    assert response.status_code == 200
    assert response.json()["lines"] == []


def test_spa_is_served(app_env) -> None:
    client, _ctx, _tmp = app_env
    response = client.get("/")
    assert response.status_code == 200
    assert '<div id="root">' in response.text
    assert "Content-Security-Policy" in response.headers


def test_download_proxy_round_trips_and_reaches_the_engine_env(app_env) -> None:
    """The proxy field had no UI; the backend still has to honour what it saves.

    ``config.env_for_engine`` injects ``HTTP_PROXY`` / ``HTTPS_PROXY`` for the
    tela child process and ``downloads._proxy()`` hands it to the downloader, so
    the settings round trip is the contract the new settings card relies on.
    """
    client, ctx, _tmp = app_env
    client.get("/")

    assert "HTTP_PROXY" not in ctx.settings.env_for_engine()

    response = client.put("/api/settings", json={"patch": {"download": {"proxy": "http://127.0.0.1:7890"}}})
    assert response.status_code == 200
    body = response.json()
    assert body["settings"]["download"]["proxy"] == "http://127.0.0.1:7890"
    assert body["settings"]["download"]["mirror"] == "huggingface"
    assert body["env"]["HTTP_PROXY"] == "http://127.0.0.1:7890"
    assert body["env"]["HTTPS_PROXY"] == "http://127.0.0.1:7890"

    # Clearing it must remove the variables again, not leave empty strings.
    cleared = client.put("/api/settings", json={"patch": {"download": {"proxy": ""}}}).json()
    assert "HTTP_PROXY" not in cleared["env"]
    assert "HTTPS_PROXY" not in cleared["env"]


SHOTS_SPEC = {
    "mode": "storyboard",
    "model": {"checkpoint": "h3.safetensors"},
    "output": {"dir": "D:/out", "frames": 73},
    "storyboard": {"source": "inline", "filePath": "", "shots": [{"prompt": "a"}, {"prompt": "b"}]},
}


def test_storyboard_crud_round_trip(app_env) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    assert client.get("/api/storyboards").json() == {"storyboards": []}
    created = client.post(
        "/api/storyboards", json={"title": "第一块", "shots": [{"prompt": "a"}, {"prompt": "b"}], "spec": SHOTS_SPEC}
    )
    assert created.status_code == 200
    board = created.json()["storyboard"]
    assert board["title"] == "第一块"
    assert board["shotCount"] == 2
    looked_up = client.get(f"/api/storyboards/{board['id']}").json()["storyboard"]
    assert looked_up["shots"] == [{"prompt": "a"}, {"prompt": "b"}]
    assert client.get("/api/storyboards").json()["storyboards"][0]["id"] == board["id"]
    assert client.delete(f"/api/storyboards/{board['id']}").json() == {"ok": True, "id": board["id"]}
    assert client.get(f"/api/storyboards/{board['id']}").status_code == 404


def test_storyboard_unknown_id_is_404_with_code(app_env) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    response = client.get("/api/storyboards/sb-missing")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "STORYBOARD_NOT_FOUND"


def test_storyboard_bad_id_is_400(app_env) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    response = client.get("/api/storyboards/Upper")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "STORYBOARD_ID_INVALID"


@pytest.mark.parametrize("segment", ["limits", "import", "preflight", "submit"])
def test_storyboard_route_segments_cannot_be_saved_as_ids(app_env, segment: str) -> None:
    """The fixed routes under ``/api/storyboards/`` would shadow a board with
    that id, so saving one must be refused instead of creating an unreachable
    board."""
    client, _ctx, _tmp = app_env
    client.get("/")
    response = client.post(
        "/api/storyboards",
        json={"id": segment, "title": "t", "shots": [{"prompt": "a"}], "spec": SHOTS_SPEC},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "STORYBOARD_ID_INVALID"


def test_storyboard_limits_come_from_the_backend_constants(app_env) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    limits = client.get("/api/storyboards/limits").json()["limits"]
    from app.command import MAX_SHOT_PROMPT
    from app.spec import MAX_STORYBOARD_SHOTS, default_spec
    from app.tools import MAX_STORYBOARD_BYTES

    assert limits["maxShots"] == MAX_STORYBOARD_SHOTS
    assert limits["maxShotPrompt"] == MAX_SHOT_PROMPT
    assert limits["maxBytes"] == MAX_STORYBOARD_BYTES
    assert limits["defaultFrames"] == default_spec("storyboard")["output"]["frames"]


def test_storyboard_limits_is_not_captured_by_the_id_route(app_env) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    response = client.get("/api/storyboards/limits")
    assert response.status_code == 200
    assert "limits" in response.json()


def test_storyboard_preflight_sums_frames_and_reports_issues(app_env) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    payload = client.post("/api/storyboards/preflight", json={"spec": SHOTS_SPEC}).json()
    assert payload["frameMode"] == "sum"
    assert payload["totalFrames"] == 146
    assert payload["shots"] == [{"prompt": "a"}, {"prompt": "b"}]
    assert "issues" in payload and "estimate" in payload


def test_storyboard_preflight_carries_global_refs_and_checks_shot_refs(app_env) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    spec = {
        **SHOTS_SPEC,
        "refs": [{"kind": "image", "path": "D:/refs/dama.png", "sizeExpr": "0.92mp"}],
        "storyboard": {
            "source": "inline",
            "filePath": "",
            "shots": [{"prompt": "The woman from <Picture 1> waves."}],
        },
    }
    payload = client.post("/api/storyboards/preflight", json={"spec": spec}).json()
    assert payload["spec"]["refs"] == [
        {"id": "r1", "kind": "image", "path": "D:/refs/dama.png", "sizeExpr": "0.92mp"}
    ]
    assert not any(item["code"] == "V30_STORYBOARD_PICTURE_RANGE" for item in payload["issues"])

    out_of_range = {
        **spec,
        "storyboard": {"source": "inline", "filePath": "", "shots": [{"prompt": "Use <Picture 2>."}]},
    }
    payload = client.post("/api/storyboards/preflight", json={"spec": out_of_range}).json()
    assert any(item["code"] == "V30_STORYBOARD_PICTURE_RANGE" for item in payload["issues"])


def test_storyboard_preflight_flags_an_empty_board(app_env) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    spec = {**SHOTS_SPEC, "storyboard": {"source": "inline", "filePath": "", "shots": []}}
    payload = client.post("/api/storyboards/preflight", json={"spec": spec}).json()
    assert payload["summary"]["ok"] is False
    assert any(item["code"] == "V30_STORYBOARD_SHOTS" for item in payload["issues"])


def test_storyboard_submit_requires_a_saved_board(app_env) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    response = client.post("/api/storyboards/sb-missing/submit")
    assert response.status_code == 404


def test_storyboard_import_accepts_a_bare_array(app_env, tmp_path) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    source = tmp_path / "board.json"
    source.write_text('[{"prompt": "a"}, {"prompt": "b", "frames": 22}]', encoding="utf-8")
    payload = client.post("/api/storyboards/import", json={"path": str(source)}).json()
    assert payload["shots"] == [{"prompt": "a"}, {"prompt": "b", "frames": 22}]


def test_storyboard_import_accepts_a_saved_document(app_env, tmp_path) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    source = tmp_path / "doc.json"
    source.write_text('{"schema": 1, "shots": [{"prompt": "a", "prev": true}]}', encoding="utf-8")
    payload = client.post("/api/storyboards/import", json={"path": str(source)}).json()
    assert payload["shots"] == [{"prompt": "a"}]


def test_storyboard_import_rejects_non_json_and_missing(app_env, tmp_path) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    text = tmp_path / "board.txt"
    text.write_text("[]", encoding="utf-8")
    bad = client.post("/api/storyboards/import", json={"path": str(text)})
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "STORYBOARD_IMPORT_INVALID"
    missing = client.post("/api/storyboards/import", json={"path": str(tmp_path / "nope.json")})
    assert missing.status_code == 400


def test_storyboard_import_rejects_oversized_file(app_env, tmp_path) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    big = tmp_path / "big.json"
    big.write_text('["' + "x" * (2 * 1024 * 1024 + 10) + '"]', encoding="utf-8")
    response = client.post("/api/storyboards/import", json={"path": str(big)})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "STORYBOARD_IMPORT_INVALID"


def test_storyboard_import_rejects_a_non_array_payload(app_env, tmp_path) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    source = tmp_path / "obj.json"
    source.write_text('{"nope": 1}', encoding="utf-8")
    response = client.post("/api/storyboards/import", json={"path": str(source)})
    assert response.status_code == 400


def test_storyboard_export_writes_the_bare_shots_array(app_env, tmp_path) -> None:
    import json

    client, _ctx, _tmp = app_env
    client.get("/")
    target = tmp_path / "exported.json"
    response = client.post(
        "/api/storyboards/export",
        json={
            "path": str(target),
            "shots": [{"prompt": "a", "prev": True}, {"prompt": "b", "frames": 22}],
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["path"] == str(target)
    assert body["shots"] == 2
    assert body["sizeBytes"] == target.stat().st_size
    # Like the CLI export, unsupported per-shot keys are dropped.
    assert json.loads(target.read_text(encoding="utf-8")) == [
        {"prompt": "a"},
        {"prompt": "b", "frames": 22},
    ]


def test_storyboard_export_rejects_bad_paths_and_empty_boards(app_env, tmp_path) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    wrong_ext = client.post(
        "/api/storyboards/export",
        json={"path": str(tmp_path / "board.txt"), "shots": [{"prompt": "a"}]},
    )
    assert wrong_ext.status_code == 400
    assert wrong_ext.json()["error"]["code"] == "STORYBOARD_EXPORT_INVALID"

    missing_dir = client.post(
        "/api/storyboards/export",
        json={"path": str(tmp_path / "nope" / "board.json"), "shots": [{"prompt": "a"}]},
    )
    assert missing_dir.status_code == 400
    assert missing_dir.json()["error"]["code"] == "STORYBOARD_EXPORT_INVALID"

    empty = client.post("/api/storyboards/export", json={"path": str(tmp_path / "empty.json"), "shots": []})
    assert empty.status_code == 400
    assert empty.json()["error"]["code"] == "STORYBOARD_EXPORT_INVALID"


def _refmod_file(path: Path) -> Path:
    import struct

    payload = {
        "name": path.stem,
        "kind": "image",
        "source": "image",
        "concept_type": "character",
        "description": "a hero",
        "latent_h": 32,
        "latent_w": 32,
        "latent_t": 1,
        "_format_version": 4,
        "refmod_config": json.dumps({"retention": 0.8}),
    }
    header = {
        "__metadata__": {"refmod_meta": json.dumps(payload)},
        "latent": {"dtype": "F32", "shape": [1, 24, 1, 32, 32], "data_offsets": [0, 0]},
    }
    blob = json.dumps(header).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack("<Q", len(blob)) + blob)
    return path


def test_refmod_list_and_limits(app_env, tmp_path: Path) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    root = tmp_path / "models"
    _refmod_file(root / "refmods" / "hero.safetensors")
    client.put("/api/settings", json={"patch": {"paths": {"models": str(root)}}})

    body = client.get("/api/refmods").json()
    assert body["root"] == str(root)
    assert body["refmodDir"] == str(root / "refmods")
    assert [item["id"] for item in body["refmods"]] == ["hero"]
    assert body["refmods"][0]["concept"] == "character"
    limits = client.get("/api/refmods/limits").json()["limits"]
    assert limits["dtypes"] == ["f32", "f16", "bf16"]
    assert limits["suffix"] == ".safetensors"


def test_refmod_preflight_reports_issues_target_and_argv(app_env, tmp_path: Path) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    root = tmp_path / "models"
    (root / "refmods").mkdir(parents=True)
    client.put("/api/settings", json={"patch": {"paths": {"models": str(root)}}})

    response = client.post(
        "/api/refmods/preflight",
        json={
            "spec": {
                "mode": "refmod",
                "refs": [{"kind": "image", "path": "D:/assets/hero.png"}],
                "refmod": {
                    "outName": "hero",
                    "concept": "character",
                    "dtype": "f16",
                    "frames": 5,
                },
            }
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["summary"]["ok"] is True, body["issues"]
    assert body["target"] == str(root / "refmods" / "hero.safetensors")
    assert body["exists"] is False
    assert body["preview"]["argv"][1] == "refmod"
    assert body["preview"]["outputPath"] == body["target"]
    assert body["buildEstimate"]["sizeBytes"] > 0


def test_refmod_preflight_blocks_missing_name(app_env, tmp_path: Path) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    root = tmp_path / "models"
    (root / "refmods").mkdir(parents=True)
    client.put("/api/settings", json={"patch": {"paths": {"models": str(root)}}})
    body = client.post(
        "/api/refmods/preflight",
        json={"spec": {"mode": "refmod", "refs": [{"kind": "image", "path": "a.png"}]}},
    ).json()
    assert body["summary"]["ok"] is False
    assert any(issue["code"] == "V31_REFMOD_NAME" for issue in body["issues"])


def test_refmod_get_rename_and_delete(app_env, tmp_path: Path, monkeypatch) -> None:
    # Never touch the real Recycle Bin from a test.
    monkeypatch.setattr("app.modelfiles.move_to_recycle_bin", lambda path: Path(path).unlink())
    client, _ctx, _tmp = app_env
    client.get("/")
    root = tmp_path / "models"
    _refmod_file(root / "refmods" / "hero.safetensors")
    client.put("/api/settings", json={"patch": {"paths": {"models": str(root)}}})

    assert client.get("/api/refmods/hero").json()["refmod"]["description"] == "a hero"
    assert client.get("/api/refmods/missing").status_code == 404

    renamed = client.post("/api/refmods/hero/rename", json={"name": "lead"})
    assert renamed.status_code == 200
    assert renamed.json()["refmod"]["id"] == "lead"
    assert (root / "refmods" / "lead.safetensors").is_file()

    conflict = client.post("/api/refmods/lead/rename", json={"name": "../evil"})
    assert conflict.status_code == 400
    assert conflict.json()["error"]["code"] == "REFMOD_NAME_INVALID"

    deleted = client.delete("/api/refmods/lead")
    assert deleted.status_code == 200
    assert deleted.json()["ok"] is True
    assert not (root / "refmods" / "lead.safetensors").exists()
    assert client.get("/api/refmods/lead").status_code == 404


def test_refmod_create_enqueues_a_refmod_job(app_env, tmp_path: Path) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    root = tmp_path / "models"
    (root / "refmods").mkdir(parents=True)
    client.put("/api/settings", json={"patch": {"paths": {"models": str(root)}}})

    response = client.post(
        "/api/refmods",
        json={
            "title": "hero",
            "spec": {
                "mode": "refmod",
                "refs": [{"kind": "image", "path": str(tmp_path / "hero.png")}],
                "refmod": {"outName": "hero", "dtype": "f16"},
            },
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["job"]["mode"] == "refmod"
    assert body["target"] == str(root / "refmods" / "hero.safetensors")
    assert body["job"]["argv"][1] == "refmod"
    assert "--prompt" not in body["job"]["argv"]


# ----------------------------------------------------------------------
# tela serve console
# ----------------------------------------------------------------------
class _FakeServeProcess:
    pid = 999_998
    returncode: int | None = None

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:  # noqa: ARG002
        return 0

    def kill(self) -> None:
        self.returncode = -9


def _free_port() -> int:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_bootstrap_reports_serve_feature(app_env) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    payload = client.get("/api/bootstrap").json()
    assert payload["features"]["serve"] is True


def test_serve_api_reports_stopped_and_options(app_env, tmp_path: Path) -> None:
    client, ctx, _tmp = app_env
    client.get("/")
    root = tmp_path / "models"
    (root / "diffusion_models").mkdir(parents=True)
    (root / "diffusion_models" / "demo.safetensors").write_bytes(b"fake")
    ctx.settings.update({"paths": {"models": str(root)}})

    response = client.get("/api/serve")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["serve"]["state"] == "stopped"
    assert body["options"]["defaults"]["port"] == 8765
    assert [item["name"] for item in body["options"]["checkpoints"]] == ["demo.safetensors"]


def test_serve_options_hide_unpruned_on_old_engine(app_env, tmp_path: Path) -> None:
    """serve passes --checkpoint straight through, so the list must obey the
    same 0.5.21 gate the workbench uses."""
    import json
    import struct

    from tests.conftest import make_engine_zip

    client, ctx, _tmp = app_env
    client.get("/")
    root = tmp_path / "models"
    keys = {
        key: {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]}
        for key in (
            "model.diffusion_model.time_embedder.proj_in.weight",
            "model.diffusion_model.token_refiner.final_norm.weight",
            "model.diffusion_model.condition_proj.weight",
        )
    }
    header = json.dumps(keys).encode()
    (root / "diffusion_models").mkdir(parents=True)
    (root / "diffusion_models" / "unpruned.safetensors").write_bytes(
        struct.pack("<Q", len(header)) + header + b"\0\0"
    )
    ctx.settings.update({"paths": {"models": str(root)}})

    # No engine yet: version unknown, so the item is kept rather than hidden.
    names = [item["name"] for item in client.get("/api/serve").json()["options"]["checkpoints"]]
    assert names == ["unpruned.safetensors"]

    ctx.engine.install_zip(make_engine_zip(tmp_path / "0.5.18.zip", "0.5.18"))
    assert client.get("/api/serve").json()["options"]["checkpoints"] == []

    ctx.engine.install_zip(make_engine_zip(tmp_path / "0.5.22.zip", "0.5.22"))
    listed = client.get("/api/serve").json()["options"]["checkpoints"]
    assert [item["name"] for item in listed] == ["unpruned.safetensors"]
    assert listed[0]["layout"] == "unpruned"


def test_serve_start_without_engine_is_rejected(app_env) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    response = client.post("/api/serve/start", json={"port": _free_port()})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "SERVE_NO_ENGINE"


def test_engine_version_changes_are_blocked_while_serve_runs(app_env) -> None:
    client, ctx, _tmp = app_env
    client.get("/")

    class _RunningServe:
        @staticmethod
        def is_running() -> bool:
            return True

        @staticmethod
        def shutdown() -> None:
            return None

    ctx.serve = _RunningServe()  # type: ignore[assignment]
    response = client.post("/api/engine/activate", json={"version": "0.5.18"})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "SERVE_BUSY"


def test_serve_api_lifecycle(app_env, tmp_path: Path) -> None:
    client, ctx, _tmp = app_env
    client.get("/")
    from app.serve import ServeManager

    root = tmp_path / "models"
    (root / "diffusion_models").mkdir(parents=True)
    checkpoint = root / "diffusion_models" / "demo.safetensors"
    checkpoint.write_bytes(b"fake")
    ctx.settings.update({"paths": {"models": str(root)}})

    process = _FakeServeProcess()
    manager = ServeManager(
        ctx.settings,
        ctx.bus,
        engine_provider=lambda: {"exePath": str(tmp_path / "tela.exe"), "version": "0.5.18"},
        popen=lambda argv, **kwargs: process,  # noqa: ARG005
        probe=lambda port: {  # noqa: ARG005
            "ok": True,
            "ready": True,
            "status": "ok",
            "version": "0.5.18",
            "vram_free_mb": 20000,
            "vram_total_mb": 32000,
        },
        log_dir=tmp_path / "logs",
    )
    ctx.serve = manager
    manager._request = lambda *args, **kwargs: (200, {"ok": True}, "")  # type: ignore[method-assign]

    port = _free_port()
    started = client.post("/api/serve/start", json={"checkpoint": str(checkpoint), "port": port})
    assert started.status_code == 200, started.text
    for _ in range(80):
        body = client.get("/api/serve").json()["serve"]
        if body["state"] == "ready":
            break
        time.sleep(0.02)
    assert body["state"] == "ready"
    assert body["port"] == port
    assert body["checkpoint"] == str(checkpoint)

    freed = client.post("/api/serve/free")
    assert freed.status_code == 200, freed.text
    assert freed.json()["free"]["ok"] is True
    assert freed.json()["serve"]["state"] == "ready"

    stopped = client.post("/api/serve/stop")
    assert stopped.status_code == 200
    assert stopped.json()["serve"]["state"] == "stopped"
    assert client.get("/api/serve/log?lines=10").status_code == 200


# ----------------------------------------------------------------------
# prompt library (C07) and RefMod import / batch (F05)
# ----------------------------------------------------------------------
def _refmod_bytes(name: str = "external") -> bytes:
    import json as _json
    import struct as _struct

    header = _json.dumps(
        {
            "__metadata__": {
                "refmod_meta": _json.dumps(
                    {"name": name, "concept_type": "character", "description": "imported"}
                )
            },
            "latent": {"dtype": "F32", "shape": [1, 1, 1, 1], "data_offsets": [0, 4]},
        }
    ).encode("utf-8")
    return _struct.pack("<Q", len(header)) + header + b"\x00\x00\x00\x00"


def test_prompt_library_crud_and_import_export(app_env, tmp_path: Path) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")

    listing = client.get("/api/prompts")
    assert listing.status_code == 200
    prompts = listing.json()["prompts"]
    assert any(item["builtin"] for item in prompts)
    assert "Ref2VA" in listing.json()["tags"]
    dialogue = next(item for item in prompts if item["id"] == "builtin:dialogue")
    assert "[Chinese]" in dialogue["text"] and "[English]" in dialogue["text"]

    created = client.post(
        "/api/prompts",
        json={"title": "Hero close-up", "text": "A close-up of the hero.", "tags": ["hero", "shot"]},
    )
    assert created.status_code == 200, created.text
    prompt_id = created.json()["prompt"]["id"]
    assert prompt_id

    listing = client.get("/api/prompts").json()["prompts"]
    assert any(item["id"] == prompt_id and item["text"].startswith("A close-up") for item in listing)

    builtin_id = next(item["id"] for item in prompts if item["builtin"])
    readonly = client.delete(f"/api/prompts/{builtin_id}")
    assert readonly.status_code == 409
    assert readonly.json()["error"]["code"] == "PROMPT_LIBRARY_BUILTIN_READONLY"

    export_path = tmp_path / "prompts.json"
    exported = client.post("/api/prompts/export", json={"path": str(export_path)})
    assert exported.status_code == 200, exported.text
    assert export_path.is_file()
    assert exported.json()["count"] >= 1

    imported = client.post("/api/prompts/import", json={"path": str(export_path)})
    assert imported.status_code == 200, imported.text
    assert imported.json()["count"] >= 1

    removed = client.delete(f"/api/prompts/{prompt_id}")
    assert removed.status_code == 200
    assert client.delete(f"/api/prompts/{prompt_id}").status_code == 404


def test_refmod_batch_create_and_import(app_env, tmp_path: Path) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    root = tmp_path / "models"
    (root / "refmods").mkdir(parents=True)
    client.put("/api/settings", json={"patch": {"paths": {"models": str(root)}}})

    image_a = tmp_path / "a.png"
    image_b = tmp_path / "b.jpg"
    image_a.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
    image_b.write_bytes(b"\xff\xd8\xff" + b"0" * 32)

    batch = client.post(
        "/api/refmods/batch",
        json={
            "spec": {"mode": "refmod", "refmod": {"concept": "character", "dtype": "f16"}},
            "items": [
                {"path": str(image_a), "outName": "alpha"},
                {"path": str(image_b), "outName": "beta"},
            ],
        },
    )
    assert batch.status_code == 200, batch.text
    body = batch.json()
    assert body["count"] == 2
    assert [Path(target).name for target in body["targets"]] == ["alpha.safetensors", "beta.safetensors"]

    duplicate = client.post(
        "/api/refmods/batch",
        json={
            "spec": {"mode": "refmod", "refmod": {"dtype": "f16"}},
            "items": [
                {"path": str(image_a), "outName": "same"},
                {"path": str(image_b), "outName": "same"},
            ],
        },
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "REFMOD_EXISTS"

    external = tmp_path / "external.safetensors"
    external.write_bytes(_refmod_bytes("external"))
    imported = client.post("/api/refmods/import", json={"paths": [str(external)]})
    assert imported.status_code == 200, imported.text
    assert imported.json()["count"] == 1
    assert (root / "refmods" / "external.safetensors").is_file()

    conflict = client.post("/api/refmods/import", json={"paths": [str(external)]})
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "REFMOD_EXISTS"

    overwritten = client.post(
        "/api/refmods/import",
        json={"paths": [str(external)], "overwrite": True},
    )
    assert overwritten.status_code == 200, overwritten.text

    invalid = tmp_path / "plain.safetensors"
    invalid.write_bytes(b"not a refmod")
    rejected = client.post("/api/refmods/import", json={"paths": [str(invalid)]})
    assert rejected.status_code == 400
    assert rejected.json()["error"]["code"] == "REFMOD_INVALID"


_PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def test_inpaint_mask_endpoint_requires_session_and_roundtrips(app_env) -> None:
    client, _ctx, _tmp = app_env
    body = {"session": "inpaint", "png": base64.b64encode(_PNG_1X1).decode()}
    assert client.post("/api/inpaint/mask", json=body).status_code == 403

    client.get("/")
    response = client.post("/api/inpaint/mask", json=body)
    assert response.status_code == 200
    data = response.json()
    assert Path(data["path"]).is_file()
    assert (data["width"], data["height"]) == (1, 1)
    assert client.get("/api/media/preview", params={"path": data["path"]}).status_code == 200

    bad_b64 = client.post("/api/inpaint/mask", json={"session": "inpaint", "png": "not base64!"})
    assert bad_b64.status_code == 400
    bad_png = client.post(
        "/api/inpaint/mask",
        json={"session": "inpaint", "png": base64.b64encode(b"not a png").decode()},
    )
    assert bad_png.status_code == 400
    bad_session = client.post(
        "/api/inpaint/mask",
        json={"session": "../x", "png": base64.b64encode(_PNG_1X1).decode()},
    )
    assert bad_session.status_code == 400


def test_inpaint_mask_endpoint_rejects_oversized_base64_before_decode(app_env) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    response = client.post(
        "/api/inpaint/mask",
        json={
            "session": "inpaint",
            "png": "A" * (MAX_MASK_BYTES * 4 // 3 + 8),
        },
    )
    assert response.status_code == 413
    assert response.json()["error"]["message"] == "遮罩 PNG 超过 32 MiB 上限"


def test_inpaint_mask_endpoint_rejects_large_png(app_env, monkeypatch) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    monkeypatch.setattr("app.inpaint.MAX_MASK_BYTES", 16)
    response = client.post(
        "/api/inpaint/mask",
        json={"session": "inpaint", "png": base64.b64encode(_PNG_1X1).decode()},
    )
    assert response.status_code == 413


def test_ideogram_only_catalog_is_ready(app_env) -> None:
    client, ctx, tmp_path = app_env
    client.get("/")

    root = tmp_path / "models"
    header = json.dumps(
        {
            "model.diffusion_model.embed_image_indicator.weight": {
                "dtype": "F16",
                "shape": [1],
                "data_offsets": [0, 2],
            },
            "model.diffusion_model.input_proj.weight": {
                "dtype": "F16",
                "shape": [1],
                "data_offsets": [0, 2],
            },
        }
    ).encode()
    diffusion = root / "diffusion_models"
    diffusion.mkdir(parents=True)
    (diffusion / "ideogram_4.6_int8_convrot.safetensors").write_bytes(
        struct.pack("<Q", len(header)) + header + b"\0\0"
    )
    (root / "text_encoders").mkdir()
    (root / "text_encoders" / "qwen3vl_8b_int8_convrot.safetensors").write_bytes(b"x" * 16)
    (root / "vae").mkdir()
    (root / "vae" / "flux2-vae.safetensors").write_bytes(b"x" * 16)
    client.put("/api/settings", json={"patch": {"paths": {"models": str(root)}}})
    ctx.models.scan(refresh=True)

    state = ctx.effective_models_state()

    assert state["ready"] is True
    assert state["ideogramReady"] is True
    assert state["h3Ready"] is False
    assert state["families"] == ["ideogram4"]

    boot = client.get("/api/bootstrap").json()["doctor"]
    lead = next(check for check in boot["checks"] if check["id"] == "models")
    assert "Qwen3-VL-8B" in lead["detail"]
    assert "Flux.2 VAE" in lead["detail"]
    models = boot["models"]
    assert models["families"] == ["ideogram4"]
    assert models["h3Ready"] is False
    assert models["ideogramReady"] is True
    assert models["ideogramText"] is True
    assert models["ideogramVae"] is True


def test_ideogram_catalog_without_flux2_vae_is_not_ready(app_env) -> None:
    client, ctx, tmp_path = app_env
    client.get("/")

    root = tmp_path / "models"
    header = json.dumps(
        {
            "model.diffusion_model.embed_image_indicator.weight": {
                "dtype": "F16",
                "shape": [1],
                "data_offsets": [0, 2],
            },
            "model.diffusion_model.input_proj.weight": {
                "dtype": "F16",
                "shape": [1],
                "data_offsets": [0, 2],
            },
        }
    ).encode()
    (root / "diffusion_models").mkdir(parents=True)
    (root / "diffusion_models" / "ideogram_4.6_int8_convrot.safetensors").write_bytes(
        struct.pack("<Q", len(header)) + header + b"\0\0"
    )
    (root / "text_encoders").mkdir()
    (root / "text_encoders" / "qwen3vl_8b_int8_convrot.safetensors").write_bytes(b"x" * 16)
    client.put("/api/settings", json={"patch": {"paths": {"models": str(root)}}})
    ctx.models.scan(refresh=True)

    state = ctx.effective_models_state()

    assert state["ideogramReady"] is False
    assert state["ready"] is False

    boot = client.get("/api/bootstrap").json()["doctor"]
    lead = next(check for check in boot["checks"] if check["id"] == "models")
    assert "Flux.2 VAE" in lead["detail"]
    assert "尚未在模型根中找到 DiT / 文本编码器" not in lead["detail"]
    assert boot["models"]["ideogramVae"] is False


def test_h3_ready_requires_a_video_vae_but_ready_stays_legacy(app_env) -> None:
    client, ctx, tmp_path = app_env
    client.get("/")

    root = tmp_path / "models"
    (root / "diffusion_models").mkdir(parents=True)
    (root / "diffusion_models" / "h3_int8.safetensors").write_bytes(b"x" * 16)
    (root / "text_encoders").mkdir()
    (root / "text_encoders" / "qwen3vl_int8_convrot.safetensors").write_bytes(b"x" * 16)
    client.put("/api/settings", json={"patch": {"paths": {"models": str(root)}}})
    ctx.models.scan(refresh=True)

    state = ctx.effective_models_state()

    assert state["h3Ready"] is False
    assert state["ready"] is True

    boot = client.get("/api/bootstrap").json()["doctor"]["models"]
    assert boot["h3Ready"] is False
    assert "h3" in boot["families"]


def test_storyboard_limits_follow_the_active_engine(app_env, fake_probe) -> None:
    client, ctx, tmp_path = app_env
    client.get("/")
    assert client.get("/api/storyboards/limits").json()["limits"]["maxShots"] == 100

    ctx.engine.install_zip(make_engine_zip(tmp_path / "0.6.1.zip", "0.6.1"))

    assert client.get("/api/storyboards/limits").json()["limits"]["maxShots"] == 64


def test_serve_options_hide_ideogram_checkpoints(app_env, tmp_path: Path) -> None:
    client, ctx, _tmp = app_env
    client.get("/")
    root = tmp_path / "models"
    (root / "diffusion_models").mkdir(parents=True)
    keys = {
        "model.diffusion_model.embed_image_indicator.weight": {
            "dtype": "F16",
            "shape": [1],
            "data_offsets": [0, 2],
        },
        "model.diffusion_model.input_proj.weight": {
            "dtype": "F16",
            "shape": [1],
            "data_offsets": [0, 2],
        },
    }
    header = json.dumps(keys).encode()
    (root / "diffusion_models" / "ideogram_4.6_int8_convrot.safetensors").write_bytes(
        struct.pack("<Q", len(header)) + header + b"\0\0"
    )
    h3_header = json.dumps(
        {
            "model.diffusion_model.adaln_t_table": {
                "dtype": "F16",
                "shape": [1],
                "data_offsets": [0, 2],
            }
        }
    ).encode()
    (root / "diffusion_models" / "h3.safetensors").write_bytes(
        struct.pack("<Q", len(h3_header)) + h3_header + b"\0\0"
    )
    ctx.settings.update({"paths": {"models": str(root)}})

    names = [item["name"] for item in client.get("/api/serve").json()["options"]["checkpoints"]]
    assert "ideogram_4.6_int8_convrot.safetensors" not in names
    assert names == ["h3.safetensors"]

