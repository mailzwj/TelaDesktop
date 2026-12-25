from __future__ import annotations

import struct
import zlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.engine import EngineManager
from app.events import EventBus
from app.server import AppContext, create_app
from app.services import EngineService
from app.config import SettingsStore
from tests.conftest import LOOPBACK_CLIENT

TOKEN = "test-token-library"


def make_png(path: Path, width: int = 64, height: int = 48) -> Path:
    raw = b""
    for _ in range(height):
        raw += b"\x00" + bytes([30, 120, 200] * width)

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = struct.pack(">I", len(data)) + tag + data
        return body + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw))
    png += chunk(b"IEND", b"")
    path.write_bytes(png)
    return path


@pytest.fixture()
def env(tmp_path: Path, monkeypatch):
    out = tmp_path / "out"
    out.mkdir()
    models = tmp_path / "models"
    models.mkdir()
    settings = SettingsStore(tmp_path / "config" / "settings.json")
    settings.update(
        {
            "paths": {
                "models": str(models),
                "output": str(out),
                "cache": str(tmp_path / "cache"),
            }
        }
    )
    engine = EngineManager(root=tmp_path / "engines" / "tela")
    bus = EventBus()
    ctx = AppContext(
        settings=settings,
        engine=engine,
        bus=bus,
        service=EngineService(engine, bus),
        token=TOKEN,
        port=8796,
        jobs_root=tmp_path / "data" / "jobs",
        library_root=tmp_path / "data" / "library",
    )
    with TestClient(create_app(ctx), client=LOOPBACK_CLIENT) as client:
        client.get("/")
        yield client, ctx, out


def _seed_artifact(ctx: AppContext, path: Path, job_id: str = "20261207-000000-abcdef01") -> dict:
    job = ctx.jobs.create({"mode": "i2v", "prompt": {"text": "summary: a cat"}}, title="t", argv=["tela.exe"], display="")
    ctx.jobs.mark_started(job["id"], pid=None, engine_version="0.4.27")
    ctx.jobs.finish(
        job["id"],
        "succeeded",
        exit_code=0,
        artifacts=[{"path": str(path), "sizeBytes": path.stat().st_size, "kind": "image"}],
    )
    return ctx.jobs.get(job["id"])


def test_library_lists_and_scans(env) -> None:
    client, ctx, out = env
    image = make_png(out / "shot.png")
    _seed_artifact(ctx, image)

    response = client.get("/api/library", params={"refresh": True})
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    item = body["items"][0]
    assert item["name"] == "shot.png"
    assert item["kind"] == "image"
    assert item["jobId"]


def test_library_item_detail_and_404(env) -> None:
    client, ctx, out = env
    image = make_png(out / "shot.png")
    _seed_artifact(ctx, image)
    client.get("/api/library", params={"refresh": True})
    key = client.get("/api/library").json()["items"][0]["id"]

    detail = client.get(f"/api/library/{key}")
    assert detail.status_code == 200
    assert detail.json()["item"]["id"] == key

    missing = client.get("/api/library/0123456789abcdef")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "LIBRARY_NOT_FOUND"


def test_library_favorite_and_tags(env) -> None:
    client, ctx, out = env
    image = make_png(out / "shot.png")
    _seed_artifact(ctx, image)
    client.get("/api/library", params={"refresh": True})
    key = client.get("/api/library").json()["items"][0]["id"]

    patched = client.patch(f"/api/library/{key}", json={"favorite": True, "tags": ["cat"]})
    assert patched.status_code == 200
    assert patched.json()["item"]["favorite"] is True
    assert patched.json()["item"]["tags"] == ["cat"]

    only_fav = client.get("/api/library", params={"favorite": True}).json()
    assert only_fav["total"] == 1


def test_library_delete_keeps_file(env) -> None:
    client, ctx, out = env
    image = make_png(out / "shot.png")
    _seed_artifact(ctx, image)
    client.get("/api/library", params={"refresh": True})
    key = client.get("/api/library").json()["items"][0]["id"]

    response = client.delete(f"/api/library/{key}")
    assert response.status_code == 200
    assert response.json()["fileDeleted"] is False
    assert image.is_file()


def _scan_keys(client) -> list[str]:
    body = client.get("/api/library", params={"refresh": True}).json()
    return [item["id"] for item in body["items"]]


def test_batch_delete_library_items_keeps_files(env) -> None:
    client, ctx, out = env
    first = make_png(out / "first.png")
    second = make_png(out / "second.png")
    _seed_artifact(ctx, first)
    _seed_artifact(ctx, second)
    keys = _scan_keys(client)
    assert len(keys) == 2

    response = client.post(
        "/api/library/batch-delete",
        json={"ids": [keys[0], keys[1], keys[0]]},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["deleted"] == keys
    assert body["deletedCount"] == 2
    assert body["failed"] == []
    assert first.is_file()
    assert second.is_file()
    assert client.get("/api/library").json()["total"] == 0


def test_batch_delete_library_never_deletes_files(env) -> None:
    client, ctx, out = env
    image = make_png(out / "shot.png")
    _seed_artifact(ctx, image)
    key = _scan_keys(client)[0]

    response = client.post(
        "/api/library/batch-delete?delete_file=1",
        json={"ids": [key]},
    )

    assert response.status_code == 200, response.text
    assert response.json()["deletedCount"] == 1
    assert image.is_file()


def test_batch_delete_library_reports_missing_and_keeps_valid_deletion(env) -> None:
    client, ctx, out = env
    image = make_png(out / "shot.png")
    _seed_artifact(ctx, image)
    key = _scan_keys(client)[0]
    missing = "ffffffffffffffff"

    response = client.post(
        "/api/library/batch-delete",
        json={"ids": [key, missing]},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["deleted"] == [key]
    assert body["deletedCount"] == 1
    assert [(item["id"], item["code"]) for item in body["failed"]] == [
        (missing, "LIBRARY_NOT_FOUND"),
    ]
    assert image.is_file()
    assert client.get("/api/library").json()["total"] == 0


@pytest.mark.parametrize(
    "ids",
    [[], [f"item-{index}" for index in range(501)]],
)
def test_batch_delete_library_rejects_empty_or_oversized_payload(env, ids) -> None:
    client, _ctx, _out = env

    response = client.post("/api/library/batch-delete", json={"ids": ids})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "LIBRARY_BATCH_INVALID"


def test_library_export_copies_to_chosen_path(env) -> None:
    client, ctx, out = env
    image = make_png(out / "shot.png")
    _seed_artifact(ctx, image)
    key = _scan_keys(client)[0]
    chosen = out.parent / "exports" / "take"
    chosen.parent.mkdir()

    response = client.post(
        f"/api/library/{key}/export",
        json={"path": str(chosen)},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["path"] == str(chosen.with_suffix(".png"))
    assert body["sizeBytes"] == image.stat().st_size
    assert chosen.with_suffix(".png").read_bytes() == image.read_bytes()


def test_library_export_rejects_missing_item(env) -> None:
    client, _ctx, _out = env
    response = client.post(
        "/api/library/ffffffffffffffff/export",
        json={"path": "take.png"},
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "LIBRARY_NOT_FOUND"


def test_library_export_rejects_missing_file(env) -> None:
    client, ctx, out = env
    image = make_png(out / "shot.png")
    _seed_artifact(ctx, image)
    key = _scan_keys(client)[0]
    image.unlink()

    response = client.post(
        f"/api/library/{key}/export",
        json={"path": str(out / "take.png")},
    )

    assert response.status_code == 404


def test_library_spec_for_reproduce(env) -> None:
    client, ctx, out = env
    image = make_png(out / "shot.png")
    _seed_artifact(ctx, image)
    client.get("/api/library", params={"refresh": True})
    key = client.get("/api/library").json()["items"][0]["id"]

    spec = client.get(f"/api/library/{key}/spec")
    assert spec.status_code == 200
    assert spec.json()["spec"]["mode"] == "i2v"


def test_library_spec_is_normalized(env) -> None:
    """A job snapshot can be partial; the API must hand back a complete spec.

    Regression: returning the raw snapshot made the workbench crash on
    ``spec.sampling.cfg`` / ``spec.refs.filter`` because those sections were
    missing.
    """
    client, ctx, out = env
    image = make_png(out / "shot.png")
    # Deliberately minimal spec, like an early draft or a hand-built job.
    job = ctx.jobs.create({"mode": "i2v", "prompt": {"text": "x"}}, title="t", argv=[], display="")
    ctx.jobs.mark_started(job["id"], pid=None, engine_version="0.4.27")
    ctx.jobs.finish(
        job["id"], "succeeded", exit_code=0,
        artifacts=[{"path": str(image), "sizeBytes": image.stat().st_size, "kind": "image"}],
    )
    client.get("/api/library", params={"refresh": True})
    key = client.get("/api/library").json()["items"][0]["id"]

    spec = client.get(f"/api/library/{key}/spec").json()["spec"]
    for section in ("model", "output", "sampling", "refs", "prompt"):
        assert section in spec, section
    assert isinstance(spec["refs"], list)
    assert "cfg" in spec["sampling"]
    assert isinstance(spec["model"]["loras"], list)
    assert spec["output"]["frames"] >= 1


def test_library_spec_missing_returns_409(env) -> None:
    client, ctx, out = env
    image = make_png(out / "shot.png")
    # Index a file that belongs to no job and has no sidecar spec.
    ctx.library.scan([out], [])
    client.get("/api/library", params={"refresh": True})
    key = client.get("/api/library").json()["items"][0]["id"]
    response = client.get(f"/api/library/{key}/spec")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "LIBRARY_NO_SPEC"


def test_files_require_indexed_path(env) -> None:
    client, ctx, out = env
    indexed = make_png(out / "shot.png")
    stranger = make_png(out.parent / "stranger.png")
    _seed_artifact(ctx, indexed)
    client.get("/api/library", params={"refresh": True})

    ok = client.get("/api/files/meta", params={"path": str(indexed)})
    assert ok.status_code == 200
    assert ok.json()["asset"]["kind"] == "image"

    denied = client.get("/api/files/meta", params={"path": str(stranger)})
    assert denied.status_code == 403


def test_files_thumb_and_stream(env) -> None:
    client, ctx, out = env
    image = make_png(out / "shot.png", 300, 200)
    _seed_artifact(ctx, image)
    client.get("/api/library", params={"refresh": True})

    thumb = client.get("/api/files/thumb", params={"path": str(image), "size": 128})
    assert thumb.status_code == 200
    assert thumb.headers["content-type"].startswith("image/png")
    assert thumb.content[:8] == b"\x89PNG\r\n\x1a\n"

    # Second call is served from the cache.
    again = client.get("/api/files/thumb", params={"path": str(image), "size": 128})
    assert again.content == thumb.content

    stream = client.get("/api/files/stream", params={"path": str(image)})
    assert stream.status_code == 200
    assert stream.headers["accept-ranges"] == "bytes"


def test_files_stream_range(env) -> None:
    client, ctx, out = env
    image = make_png(out / "shot.png", 200, 100)
    _seed_artifact(ctx, image)
    client.get("/api/library", params={"refresh": True})
    total = image.stat().st_size

    partial = client.get(
        "/api/files/stream", params={"path": str(image)}, headers={"Range": "bytes=0-15"}
    )
    assert partial.status_code == 206
    assert partial.headers["content-range"] == f"bytes 0-15/{total}"
    assert len(partial.content) == 16

    tail = client.get(
        "/api/files/stream", params={"path": str(image)}, headers={"Range": "bytes=-10"}
    )
    assert tail.status_code == 206
    assert tail.headers["content-range"] == f"bytes {total - 10}-{total - 1}/{total}"


def test_files_thumb_rejects_non_image(env, monkeypatch) -> None:
    """Without ffmpeg the video endpoint keeps its old 415 (frontend placeholder)."""
    import app.server as server_module

    client, ctx, out = env
    video = out / "clip.mp4"
    video.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 64)
    _seed_artifact(ctx, video, )
    client.get("/api/library", params={"refresh": True})
    monkeypatch.setattr(server_module, "_ffmpeg_for_thumbs", lambda _ctx: None)
    response = client.get("/api/files/thumb", params={"path": str(video)})
    assert response.status_code == 415


def test_files_thumb_video_uses_ffmpeg(env, monkeypatch) -> None:
    """With ffmpeg available the list gets a real frame instead of a placeholder."""
    import app.server as server_module
    import app.thumbs as thumbs_module

    client, ctx, out = env
    video = out / "clip.mp4"
    video.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 64)
    _seed_artifact(ctx, video)
    client.get("/api/library", params={"refresh": True})

    frame = make_png(out / "frame.png", 32, 24).read_bytes()
    monkeypatch.setattr(server_module, "_ffmpeg_for_thumbs", lambda _ctx: "ffmpeg.exe")
    monkeypatch.setattr(thumbs_module, "_run_ffmpeg_bytes", lambda *args, **kwargs: frame)

    response = client.get("/api/files/thumb", params={"path": str(video), "size": 128})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/png")
    assert response.content == frame

    # Cached: a second request must not shell out again.
    monkeypatch.setattr(
        thumbs_module, "_run_ffmpeg_bytes", lambda *args, **kwargs: pytest.fail("cache miss")
    )
    again = client.get("/api/files/thumb", params={"path": str(video), "size": 128})
    assert again.content == frame


def test_ffmpeg_for_thumbs_follows_dependency_probe(tmp_path: Path) -> None:
    """The server hands thumbnails the same ffmpeg the dependency panel resolved."""
    import app.server as server_module
    from app.deps import DepInfo

    exe = tmp_path / "ffmpeg.exe"
    exe.write_bytes(b"fake")

    class FakeDeps:
        def __init__(self, info: DepInfo | None, *, explode: bool = False) -> None:
            self._info = info
            self._explode = explode

        def resolve(self, _key: str) -> DepInfo:
            if self._explode:
                raise RuntimeError("probe exploded")
            assert self._info is not None
            return self._info

    class Ctx:
        def __init__(self, deps: FakeDeps) -> None:
            self.deps = deps

    installed = DepInfo(key="ffmpeg", label="FFmpeg", required=True, path=str(exe))
    assert server_module._ffmpeg_for_thumbs(Ctx(FakeDeps(installed))) == str(exe)
    assert server_module._ffmpeg_for_thumbs(Ctx(FakeDeps(None, explode=True))) is None

    missing = DepInfo(
        key="ffmpeg", label="FFmpeg", required=True, path=str(tmp_path / "gone.exe")
    )
    assert server_module._ffmpeg_for_thumbs(Ctx(FakeDeps(missing))) is None
