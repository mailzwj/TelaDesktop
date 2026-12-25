from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import modelprefs as modelprefs_module
from app import server as server_module
from app.config import SettingsStore
from app.engine import EngineManager
from app.events import EventBus
from app.modelprefs import ModelPrefs, ModelPrefsError
from app.server import AppContext, create_app
from app.services import EngineService
from tests.conftest import LOOPBACK_CLIENT
from tests.test_server import fake_hardware

TOKEN = "test-token-modelprefs"


@pytest.fixture()
def store(tmp_path: Path) -> ModelPrefs:
    return ModelPrefs(tmp_path / "config" / "model-prefs.json")


def test_missing_file_has_no_favorites(store: ModelPrefs) -> None:
    assert store.favorites() == []


def test_corrupt_file_reads_as_empty_and_is_repaired_on_write(store: ModelPrefs) -> None:
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text("{ not json", encoding="utf-8")

    assert store.favorites() == []

    model = str(store.path.parent / "model.safetensors")
    assert store.set_favorite(model, True) == [model]

    data = json.loads(store.path.read_text(encoding="utf-8"))
    assert data == {"version": 1, "favorites": [model]}


def test_set_favorite_persists_and_is_idempotent(store: ModelPrefs, tmp_path: Path) -> None:
    model = str(tmp_path / "model.safetensors")

    assert store.set_favorite(model, True) == [model]
    assert store.set_favorite(model, True) == [model]
    assert ModelPrefs(store.path).favorites() == [model]

    assert store.set_favorite(model, False) == []
    assert store.set_favorite(model, False) == []
    assert ModelPrefs(store.path).favorites() == []


def test_write_leaves_no_temp_files(store: ModelPrefs, tmp_path: Path) -> None:
    store.set_favorite(str(tmp_path / "model.safetensors"), True)

    assert list(store.path.parent.glob("*.tmp")) == []


def test_failed_write_is_not_cached_as_saved(
    store: ModelPrefs, tmp_path: Path, monkeypatch
) -> None:
    model = str(tmp_path / "model.safetensors")
    original = modelprefs_module.atomic_write_json

    def fail_once(*_args, **_kwargs) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(modelprefs_module, "atomic_write_json", fail_once)
    with pytest.raises(OSError):
        store.set_favorite(model, True)
    assert store.favorites() == []

    monkeypatch.setattr(modelprefs_module, "atomic_write_json", original)
    assert store.set_favorite(model, True) == [model]
    assert ModelPrefs(store.path).favorites() == [model]


@pytest.mark.parametrize(
    "value",
    ["", "relative.safetensors", "C:" + "\\" + "a" * 4096],
)
def test_rejects_empty_relative_and_overlong_paths(store: ModelPrefs, value: str) -> None:
    with pytest.raises(ModelPrefsError) as excinfo:
        store.set_favorite(value, True)

    assert excinfo.value.code == "MODEL_FAVORITE_PATH_INVALID"
    assert store.favorites() == []


@pytest.mark.skipif(os.name != "nt", reason="Windows paths are case-insensitive")
def test_case_insensitive_dedupe(store: ModelPrefs, tmp_path: Path) -> None:
    first = str(tmp_path / "Model.safetensors")
    second = str(tmp_path / "model.safetensors")

    store.set_favorite(first, True)

    assert store.set_favorite(second, True) == [first]


def test_favorite_limit(store: ModelPrefs, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(modelprefs_module, "MAX_FAVORITES", 2)
    first = str(tmp_path / "a.safetensors")
    second = str(tmp_path / "b.safetensors")
    third = str(tmp_path / "c.safetensors")

    store.set_favorite(first, True)
    store.set_favorite(second, True)

    with pytest.raises(ModelPrefsError) as excinfo:
        store.set_favorite(third, True)

    assert excinfo.value.code == "MODEL_FAVORITE_PATH_INVALID"
    assert store.favorites() == [first, second]


def test_concurrent_adds_keep_every_favorite(tmp_path: Path) -> None:
    store = ModelPrefs(tmp_path / "model-prefs.json")
    paths = [str(tmp_path / f"model-{index}.safetensors") for index in range(16)]
    barrier = threading.Barrier(len(paths))
    errors: list[BaseException] = []

    def add(path: str) -> None:
        barrier.wait()
        try:
            store.set_favorite(path, True)
        except BaseException as exc:  # noqa: BLE001 - surfaced by the assertion below
            errors.append(exc)

    threads = [threading.Thread(target=add, args=(path,)) for path in paths]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert errors == []
    assert sorted(store.favorites()) == sorted(paths)


@pytest.fixture()
def client(tmp_path: Path, monkeypatch, fake_probe):
    monkeypatch.setenv("TELA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(server_module, "collect_hardware", fake_hardware)

    settings = SettingsStore(tmp_path / "config" / "settings.json")
    engine = EngineManager(root=tmp_path / "engines" / "tela")
    bus = EventBus()
    ctx = AppContext(
        settings=settings,
        engine=engine,
        bus=bus,
        service=EngineService(engine, bus),
        token=TOKEN,
        port=8793,
        jobs_root=tmp_path / "data" / "jobs",
        library_root=tmp_path / "data" / "library",
    )
    app = create_app(ctx)
    with TestClient(app, client=LOOPBACK_CLIENT) as test_client:
        test_client.get("/")
        yield test_client, tmp_path


def test_favorites_endpoints_round_trip(client) -> None:
    test_client, tmp_path = client

    initial = test_client.get("/api/models/prefs")
    assert initial.status_code == 200
    assert initial.json() == {"favorites": []}

    model = str(tmp_path / "models" / "loras" / "x.safetensors")
    added = test_client.post("/api/models/favorite", json={"path": model, "favorite": True})
    assert added.status_code == 200
    assert added.json() == {"favorites": [model]}
    assert test_client.get("/api/models/prefs").json() == {"favorites": [model]}

    persisted = tmp_path / "data" / "config" / "model-prefs.json"
    assert json.loads(persisted.read_text(encoding="utf-8"))["favorites"] == [model]

    removed = test_client.post("/api/models/favorite", json={"path": model, "favorite": False})
    assert removed.status_code == 200
    assert removed.json() == {"favorites": []}


def test_invalid_favorite_returns_400(client) -> None:
    test_client, _tmp_path = client

    response = test_client.post(
        "/api/models/favorite",
        json={"path": "relative.safetensors", "favorite": True},
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "MODEL_FAVORITE_PATH_INVALID"
