from __future__ import annotations

import os
import struct
import time
import zlib
from pathlib import Path

import pytest

from app.library import LibraryStore, item_id


def make_png(path: Path, width: int = 64, height: int = 48) -> Path:
    raw = b""
    for _ in range(height):
        raw += b"\x00" + bytes([200, 100, 50] * width)

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = struct.pack(">I", len(data)) + tag + data
        return body + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw))
    png += chunk(b"IEND", b"")
    path.write_bytes(png)
    return path


def make_job(path: Path, job_id: str = "20261207-000000-abcdef01") -> dict:
    return {
        "id": job_id,
        "artifacts": [{"path": str(path), "sizeBytes": path.stat().st_size, "kind": "image"}],
        "argv": ["tela.exe", "render", "--seed", "42"],
        "durationS": 12.5,
        "engineVersion": "0.4.27",
        "spec": {
            "mode": "i2v",
            "model": {"checkpoint": "h3.safetensors"},
            "prompt": {"text": "summary: a cat"},
            "output": {"seed": 42},
        },
    }


@pytest.fixture()
def store(tmp_path: Path) -> LibraryStore:
    return LibraryStore(tmp_path / "library")


def test_scan_indexes_job_artifact(store: LibraryStore, tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    image = make_png(out / "shot.png")
    stats = store.scan([out], [make_job(image)])
    assert stats["added"] == 1
    listing = store.list()
    assert listing["total"] == 1
    item = listing["items"][0]
    assert item["kind"] == "image"
    assert item["width"] == 64 and item["height"] == 48
    assert item["jobId"] == "20261207-000000-abcdef01"
    assert item["mode"] == "i2v"
    assert item["seed"] == 42
    assert item["exists"] is True


def test_scan_accepts_audio_spec_with_string_model(store: LibraryStore, tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    image = make_png(out / "shot.png")
    job = make_job(image)
    job["spec"] = {
        "mode": "audio-asr",
        "model": "F:/models/audio_models/Qwen3-ASR-1.7B-GGUF",
    }
    stats = store.scan([out], [job])
    assert stats["added"] == 1
    item = store.list()["items"][0]
    assert item["mode"] == "audio-asr"
    assert item["jobId"] == "20261207-000000-abcdef01"
    sidecar = image.with_suffix(image.suffix + ".json")
    assert sidecar.is_file()


def test_scan_is_incremental(store: LibraryStore, tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    image = make_png(out / "shot.png")
    store.scan([out], [make_job(image)])
    again = store.scan([out], [make_job(image)])
    assert again == {"added": 0, "updated": 0, "skipped": 1, "removed": 0}


def test_scan_skips_hidden_and_unknown_types(store: LibraryStore, tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    make_png(out / ".hidden.png")
    (out / "notes.txt").write_text("nope")
    store.scan([out], [])
    assert store.list()["total"] == 0


def test_scan_drops_missing_files(store: LibraryStore, tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    image = make_png(out / "shot.png")
    store.scan([out], [make_job(image)])
    image.unlink()
    stats = store.scan([out], [])
    assert stats["removed"] == 1
    assert store.list()["total"] == 0


def test_favorite_and_tags(store: LibraryStore, tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    image = make_png(out / "shot.png")
    store.scan([out], [make_job(image)])
    key = store.list()["items"][0]["id"]
    assert store.update(key, favorite=True)["favorite"] is True
    assert store.update(key, tags=["cat", " cat ", "demo"])["tags"] == ["cat", "demo"]
    assert store.list(favorite=True)["total"] == 1
    assert store.list(favorite=False)["total"] == 0


def test_search_filters_prompt_and_path(store: LibraryStore, tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    image = make_png(out / "cat.png")
    store.scan([out], [make_job(image)])
    assert store.list(query="cat")["total"] == 1
    assert store.list(query="zzz")["total"] == 0


def test_delete_keeps_file_by_default(store: LibraryStore, tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    image = make_png(out / "shot.png")
    store.scan([out], [make_job(image)])
    key = store.list()["items"][0]["id"]
    result = store.delete(key)
    assert result["fileDeleted"] is False
    assert image.is_file()
    assert store.list()["total"] == 0


def test_removed_item_stays_removed_after_rescan(store: LibraryStore, tmp_path: Path) -> None:
    """Removal must not be undone by the next scan of an unchanged file."""
    out = tmp_path / "out"
    out.mkdir()
    image = make_png(out / "shot.png")
    store.scan([out], [make_job(image)])
    key = store.list()["items"][0]["id"]
    store.delete(key)

    store.scan([out], [make_job(image)])
    assert store.list()["total"] == 0, "removed artefact came back after rescan"


def test_rerendered_file_returns_after_removal(store: LibraryStore, tmp_path: Path) -> None:
    """A new render (new mtime) at the same path is a different artefact."""
    out = tmp_path / "out"
    out.mkdir()
    image = make_png(out / "shot.png")
    store.scan([out], [make_job(image)])
    key = store.list()["items"][0]["id"]
    store.delete(key)

    time.sleep(0.01)
    make_png(out / "shot.png", 80, 60)  # rewritten -> new mtime
    stat = os.stat(image)
    os.utime(image, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    store.scan([out], [])
    assert store.list()["total"] == 1


def test_delete_with_file_removes_it(store: LibraryStore, tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    image = make_png(out / "shot.png")
    store.scan([out], [make_job(image)])
    key = store.list()["items"][0]["id"]
    store.delete(key, delete_file=True)
    assert not image.is_file()


def test_spec_for_round_trips(store: LibraryStore, tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    image = make_png(out / "shot.png")
    store.scan([out], [make_job(image)])
    key = store.list()["items"][0]["id"]
    spec = store.spec_for(key, [])
    assert spec is not None
    assert spec["mode"] == "i2v"
    assert spec["prompt"]["text"] == "summary: a cat"
    assert store.spec_for("does-not-exist") is None


def test_path_allowed_only_for_indexed(store: LibraryStore, tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    image = make_png(out / "shot.png")
    other = make_png(tmp_path / "elsewhere.png")
    store.scan([out], [make_job(image)])
    assert store.path_allowed(str(image)) is True
    assert store.path_allowed(str(other)) is False


def test_sidecar_written_next_to_artifact(store: LibraryStore, tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    image = make_png(out / "shot.png")
    store.scan([out], [make_job(image)])
    sidecar = image.with_suffix(".png.json")
    assert sidecar.is_file()
    assert "20261207-000000-abcdef01" in sidecar.read_text(encoding="utf-8")


def test_sidecar_can_be_disabled(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    image = make_png(out / "shot.png")
    store = LibraryStore(tmp_path / "library", sidecar=False)
    store.scan([out], [make_job(image)])
    assert not image.with_suffix(".png.json").exists()


def test_sidecar_preference_is_read_at_write_time(tmp_path: Path) -> None:
    """The settings toggle applies without rebuilding the store."""
    out = tmp_path / "out"
    out.mkdir()
    enabled = {"on": False}
    store = LibraryStore(tmp_path / "library", sidecar=lambda: enabled["on"])

    first = make_png(out / "first.png")
    store.scan([out], [make_job(first)])
    assert not first.with_suffix(".png.json").exists()

    enabled["on"] = True
    second = make_png(out / "second.png")
    store.scan([out], [make_job(second)])
    assert second.with_suffix(".png.json").is_file()


def test_item_id_is_stable(tmp_path: Path) -> None:
    path = tmp_path / "a.png"
    path.write_bytes(b"x")
    assert item_id(path) == item_id(path)
    assert item_id(path) != item_id(tmp_path / "b.png")


def test_unknown_id_raises(store: LibraryStore) -> None:
    with pytest.raises(KeyError):
        store.get("missing")
    with pytest.raises(KeyError):
        store.update("missing", favorite=True)
    with pytest.raises(KeyError):
        store.delete("missing")
