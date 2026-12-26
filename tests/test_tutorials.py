"""Bundled video-tutorial manifest and the ``/api/tutorials`` endpoints."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import paths, server as server_module, tutorials
from app.config import SettingsStore
from app.engine import EngineManager
from app.events import EventBus
from app.server import AppContext, create_app
from app.services import EngineService
from tests.conftest import LOOPBACK_CLIENT

TOKEN = "test-token"


@pytest.fixture()
def app_env(tmp_path: Path, monkeypatch, fake_probe):
    monkeypatch.setenv("TELA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(server_module, "collect_hardware", lambda: {
        "gpu": {"present": False, "name": "", "driver": "", "memoryMb": 0, "computeCap": 0.0,
                "smArch": "", "deviceCount": 0, "source": "test", "notes": []},
        "driverCudaCeiling": "",
        "host": {"totalMb": 0, "availableMb": 0, "loadPercent": 0.0},
        "readiness": {"supported": True, "level": "ok", "title": "", "detail": "", "reasons": []},
        "platform": {"os": "Windows 11", "python": "3.14"},
    })
    settings = SettingsStore(tmp_path / "config" / "settings.json")
    engine = EngineManager(root=tmp_path / "engines" / "tela")
    bus = EventBus()
    ctx = AppContext(
        settings=settings,
        engine=engine,
        bus=bus,
        service=EngineService(engine, bus),
        token=TOKEN,
        port=8791,
        jobs_root=tmp_path / "data" / "jobs",
        library_root=tmp_path / "data" / "library",
    )
    with TestClient(create_app(ctx), client=LOOPBACK_CLIENT) as client:
        yield client, ctx, tmp_path


EXPECTED = [
    ("t01", "第一集：软件安装、引擎配置、基础用法演示", "https://v.douyin.com/j9g2VhXSvjs/"),
    ("t02", "第二集：外部依赖配置 - ffmpeg、llama.cpp、audio.cpp", "https://v.douyin.com/tdczl5qBeP0/"),
    ("t03", "第三集：资产管理、下载中心、长视频生成、ComfyUI模型集成", "https://v.douyin.com/R3e41lWbNN8/"),
    ("t04", "第四集：故事板、提示词助手、网络服务", "https://v.douyin.com/xb7047wDAsc/"),
    ("t05", "第五集：SelfLift、采样过程预览、视频配音、素材理解及故事板优化", "https://v.douyin.com/FQKH8w9X3Oo/"),
    ("t06", "第六集：极简生成、中文提示词、多主题", "https://v.douyin.com/ws0SeWIBBYo/"),
    ("t07", "第七集：MV制作、优化极简生成", "https://v.douyin.com/h0KOwEleszQ/"),
    ("t08", "第八集：语音识别、音色克隆、20系适配", "https://v.douyin.com/2ykuPwaSXxo/"),
]


def _point_manifest_at(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    monkeypatch.setattr(paths, "tutorials_dir", lambda: root)
    monkeypatch.setattr(paths, "tutorials_manifest_path", lambda: root / "manifest.json")


def _write_manifest(root: Path, entries: list[dict]) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "manifest.json").write_text(
        json.dumps({"schema": 1, "tutorials": entries}, ensure_ascii=False),
        encoding="utf-8",
    )


def test_bundled_manifest_lists_the_eight_episodes_in_order() -> None:
    items = tutorials.load_tutorials()
    assert [(item["id"], item["title"], item["url"]) for item in items] == EXPECTED
    assert [item["image"] for item in items] == [f"t{i:02d}.png" for i in range(1, 9)]


def test_bundled_images_exist_and_are_png() -> None:
    for item in tutorials.load_tutorials():
        target = tutorials.image_path(item["image"])
        assert target.is_file()
        assert target.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_manifest_rejects_path_traversal_image(monkeypatch, tmp_path) -> None:
    _write_manifest(
        tmp_path,
        [{"id": "t01", "title": "x", "url": "https://example.com/", "image": "../secret.png"}],
    )
    _point_manifest_at(monkeypatch, tmp_path)
    with pytest.raises(tutorials.TutorialError) as exc:
        tutorials.load_tutorials()
    assert exc.value.code == "TUTORIALS_INVALID"


def test_manifest_rejects_missing_image(monkeypatch, tmp_path) -> None:
    _write_manifest(
        tmp_path,
        [{"id": "t01", "title": "x", "url": "https://example.com/", "image": "t01.png"}],
    )
    _point_manifest_at(monkeypatch, tmp_path)
    with pytest.raises(tutorials.TutorialError) as exc:
        tutorials.load_tutorials()
    assert exc.value.code == "TUTORIALS_INVALID"


def test_manifest_rejects_duplicate_ids(monkeypatch, tmp_path) -> None:
    (tmp_path / "t01.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    entry = {"id": "t01", "title": "x", "url": "https://example.com/", "image": "t01.png"}
    _write_manifest(tmp_path, [entry, entry])
    _point_manifest_at(monkeypatch, tmp_path)
    with pytest.raises(tutorials.TutorialError):
        tutorials.load_tutorials()


def test_manifest_rejects_non_http_url(monkeypatch, tmp_path) -> None:
    (tmp_path / "t01.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    _write_manifest(
        tmp_path,
        [{"id": "t01", "title": "x", "url": "file:///C:/x", "image": "t01.png"}],
    )
    _point_manifest_at(monkeypatch, tmp_path)
    with pytest.raises(tutorials.TutorialError):
        tutorials.load_tutorials()


def test_tutorials_endpoint_requires_auth(app_env) -> None:
    client, _ctx, _tmp = app_env
    assert client.get("/api/tutorials").status_code == 403
    assert client.get("/api/tutorials/t01/qr").status_code == 403


def test_tutorials_endpoint_lists_ordered_episodes(app_env) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    payload = client.get("/api/tutorials").json()
    items = payload["tutorials"]
    assert [(item["id"], item["title"], item["url"]) for item in items] == EXPECTED
    assert items[0]["imageUrl"] == "/api/tutorials/t01/qr"
    assert all(item["imageUrl"] == f"/api/tutorials/{item['id']}/qr" for item in items)


def test_tutorial_qr_endpoint_serves_png_with_private_cache(app_env) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    response = client.get("/api/tutorials/t05/qr")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/png")
    assert response.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert response.headers["cache-control"] == "private, max-age=3600"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_unknown_tutorial_qr_is_not_found(app_env) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    response = client.get("/api/tutorials/t99/qr")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "TUTORIAL_IMAGE_NOT_FOUND"
