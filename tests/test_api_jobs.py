from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import server as server_module
from app.config import SettingsStore
from app.engine import EngineManager
from app.events import EventBus
from app.server import AppContext, create_app
from app.services import EngineService
from tests.conftest import LOOPBACK_CLIENT
from tests.test_server import TOKEN, fake_hardware


@pytest.fixture()
def client_env(tmp_path: Path, monkeypatch, fake_probe):
    monkeypatch.setenv("TELA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(server_module, "collect_hardware", fake_hardware)
    settings = SettingsStore(tmp_path / "config" / "settings.json")
    out = tmp_path / "out"
    out.mkdir(parents=True, exist_ok=True)
    models = tmp_path / "models"
    # A runnable spec needs the checkpoint to exist (rule 22 blocks otherwise).
    checkpoint = models / "diffusion_models" / "h3-image-int4.safetensors"
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    checkpoint.write_bytes(b"x" * 64)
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
        port=8795,
        jobs_root=tmp_path / "data" / "jobs",
        library_root=tmp_path / "data" / "library",
    )
    with TestClient(create_app(ctx), client=LOOPBACK_CLIENT) as client:
        client.get("/")
        yield client, ctx, tmp_path


def _runnable_spec(tmp_path: Path) -> dict:
    return {
        "mode": "i2v",
        "model": {"checkpoint": "h3-image-int4.safetensors"},
        "prompt": {"text": "summary: a cat\n" + "detailed_description: push in\n" * 10},
        "output": {"dir": str(tmp_path / "out"), "frames": 73},
    }


def test_jobs_list_starts_empty(client_env) -> None:
    client, _ctx, _tmp = client_env
    assert client.get("/api/jobs").json() == {"jobs": []}


def test_create_job_shape(client_env) -> None:
    client, _ctx, tmp_path = client_env
    response = client.post("/api/jobs", json={"spec": _runnable_spec(tmp_path), "title": "第一个任务"})
    assert response.status_code == 200
    job = response.json()["job"]
    assert job["id"]
    assert job["status"] in {"queued", "running", "failed", "succeeded"}
    assert job["title"] == "第一个任务"
    assert job["mode"] == "i2v"
    assert job["argv"][0] == "tela.exe"
    assert job["argv"][1] == "render"
    assert "--prompt" in job["argv"]


def test_create_job_blocks_on_validation(client_env) -> None:
    client, _ctx, tmp_path = client_env
    blocked = _runnable_spec(tmp_path)
    blocked["firstFrame"] = "a.png"
    blocked["output"]["frames"] = 1
    response = client.post("/api/jobs", json={"spec": blocked})
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "JOB_SPEC_BLOCKED"
    assert error["detail"]


def test_job_detail_and_logs(client_env) -> None:
    client, ctx, tmp_path = client_env
    created = client.post("/api/jobs", json={"spec": _runnable_spec(tmp_path)})
    assert created.status_code == 200, created.text
    job = created.json()["job"]
    detail_response = client.get(f"/api/jobs/{job['id']}")
    assert detail_response.status_code == 200, (
        f"{detail_response.text} root={ctx.jobs.root} "
        f"dirs={[p.name for p in ctx.jobs.root.iterdir()] if ctx.jobs.root.is_dir() else 'missing'}"
    )
    detail = detail_response.json()["job"]
    assert detail["id"] == job["id"]
    logs = client.get(f"/api/jobs/{job['id']}/logs").json()
    assert "lines" in logs and "nextSeq" in logs and "total" in logs


def test_job_not_found(client_env) -> None:
    client, _ctx, _tmp = client_env
    assert client.get("/api/jobs/20261207-000000-deadbeef").status_code == 404


def test_job_preview_endpoint_serves_only_the_stored_frame(client_env) -> None:
    client, ctx, tmp_path = client_env
    job = client.post("/api/jobs", json={"spec": _runnable_spec(tmp_path)}).json()["job"]

    missing = client.get(f"/api/jobs/{job['id']}/preview")
    assert missing.status_code == 404

    png = b"\x89PNG\r\n\x1a\npreview"
    ctx.jobs.set_preview(job["id"], png=png, width=32, height=16, seq=1, step=1, total=2)
    response = client.get(f"/api/jobs/{job['id']}/preview")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert "no-store" in response.headers.get("cache-control", "")
    assert response.content == png

    # The detail payload carries the metadata so a reload can build the URL.
    detail = client.get(f"/api/jobs/{job['id']}").json()["job"]
    assert detail["preview"]["seq"] == 1
    assert detail["preview"]["step"] == 1
    assert detail["preview"]["width"] == 32


def test_cancel_queued_job(client_env) -> None:
    client, _ctx, tmp_path = client_env
    job = client.post("/api/jobs", json={"spec": _runnable_spec(tmp_path)}).json()["job"]
    response = client.post(f"/api/jobs/{job['id']}/cancel")
    # Either it was still cancellable, or it already finished: both are legal.
    assert response.status_code in {200, 409}, response.text
    if response.status_code == 200:
        assert response.json()["job"]["status"] == "cancelled"


def test_cancel_finished_job_conflicts(client_env) -> None:
    client, ctx, tmp_path = client_env
    job = ctx.jobs.create(
        {"mode": "i2v", "prompt": {"text": ""}},
        title="done",
        argv=[],
        display="",
    )
    ctx.jobs.finish(job["id"], "succeeded", exit_code=0)
    response = client.post(f"/api/jobs/{job['id']}/cancel")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "JOB_NOT_CANCELLABLE"


def test_retry_creates_new_job(client_env) -> None:
    client, _ctx, tmp_path = client_env
    job = client.post("/api/jobs", json={"spec": _runnable_spec(tmp_path)}).json()["job"]
    response = client.post(f"/api/jobs/{job['id']}/retry")
    assert response.status_code == 200
    again = response.json()["job"]
    assert again["id"] != job["id"]


def test_jobs_filter_by_status(client_env) -> None:
    client, ctx, _tmp = client_env
    ctx.jobs.create({"mode": "i2v"}, title="a", argv=[], display="")
    assert client.get("/api/jobs", params={"status": "queued"}).json()["jobs"]
    assert client.get("/api/jobs", params={"status": "succeeded"}).json()["jobs"] == []
    assert client.get("/api/jobs", params={"status": "bogus"}).status_code == 400


def test_bootstrap_reports_generation(client_env) -> None:
    client, _ctx, _tmp = client_env
    features = client.get("/api/bootstrap").json()["features"]
    assert features["generation"] is True
    assert features["queue"] is True


def test_jobs_require_session(client_env) -> None:
    client, _ctx, _tmp = client_env
    fresh = TestClient(client.app, client=LOOPBACK_CLIENT)  # no cookie jar
    assert fresh.get("/api/jobs").status_code == 403


def test_delete_finished_job(client_env) -> None:
    client, ctx, _tmp = client_env
    job = ctx.jobs.create({"mode": "i2v"}, title="done", argv=[], display="")
    ctx.jobs.finish(job["id"], "succeeded", exit_code=0)
    response = client.delete(f"/api/jobs/{job['id']}")
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert client.get(f"/api/jobs/{job['id']}").status_code == 404


def test_delete_running_job_conflicts(client_env) -> None:
    client, ctx, _tmp = client_env
    job = ctx.jobs.create({"mode": "i2v"}, title="busy", argv=[], display="")
    ctx.jobs.mark_started(job["id"], pid=999_999, engine_version="0.4.27")
    response = client.delete(f"/api/jobs/{job['id']}")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "JOB_ACTIVE"
    # Still present.
    assert client.get(f"/api/jobs/{job['id']}").status_code == 200


def test_delete_missing_job(client_env) -> None:
    client, _ctx, _tmp = client_env
    assert client.delete("/api/jobs/20261207-000000-deadbeef").status_code == 404


def _finished_job(ctx, title: str = "done") -> str:
    job = ctx.jobs.create({"mode": "i2v"}, title=title, argv=[], display="")
    ctx.jobs.finish(job["id"], "succeeded", exit_code=0)
    return job["id"]


def test_batch_delete_finished_jobs(client_env) -> None:
    client, ctx, _tmp = client_env
    first = _finished_job(ctx, "first")
    second = _finished_job(ctx, "second")

    response = client.post(
        "/api/jobs/batch-delete",
        json={"ids": [first, second, first]},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["deleted"] == [first, second]
    assert body["deletedCount"] == 2
    assert body["failed"] == []
    assert client.get(f"/api/jobs/{first}").status_code == 404
    assert client.get(f"/api/jobs/{second}").status_code == 404
    deleted_events = [event for event in ctx.bus.history() if event.type == "job.deleted"]
    assert [event.data["jobId"] for event in deleted_events] == [first, second]


def test_batch_delete_reports_active_and_missing_jobs(client_env) -> None:
    client, ctx, _tmp = client_env
    finished = _finished_job(ctx, "finished")
    running = ctx.jobs.create({"mode": "i2v"}, title="running", argv=[], display="")["id"]
    ctx.jobs.mark_started(running, pid=None, engine_version="0.4.27")
    queued = ctx.jobs.create({"mode": "i2v"}, title="queued", argv=[], display="")["id"]
    missing = "20261207-000000-deadbeef"

    response = client.post(
        "/api/jobs/batch-delete",
        json={"ids": [finished, running, queued, missing]},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["deleted"] == [finished]
    assert body["deletedCount"] == 1
    assert [(item["id"], item["code"]) for item in body["failed"]] == [
        (running, "JOB_ACTIVE"),
        (queued, "JOB_ACTIVE"),
        (missing, "JOB_NOT_FOUND"),
    ]
    assert client.get(f"/api/jobs/{running}").status_code == 200
    assert client.get(f"/api/jobs/{queued}").status_code == 200


@pytest.mark.parametrize(
    "ids",
    [[], [f"job-{index}" for index in range(501)]],
)
def test_batch_delete_rejects_empty_or_oversized_payload(client_env, ids) -> None:
    client, _ctx, _tmp = client_env

    response = client.post("/api/jobs/batch-delete", json={"ids": ids})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "JOB_BATCH_INVALID"


def test_artifact_preview_and_thumb(client_env) -> None:
    """Artefacts recorded on a job are previewable even outside allowed roots."""
    import struct
    import zlib

    client, ctx, tmp_path = client_env
    target = tmp_path / "elsewhere" / "result.png"
    target.parent.mkdir(parents=True, exist_ok=True)

    raw = b""
    for _ in range(8):
        raw += b"\x00" + bytes([10, 20, 30] * 8)

    def chunk(tag, data):
        body = struct.pack(">I", len(data)) + tag + data
        return body + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw))
    png += chunk(b"IEND", b"")
    target.write_bytes(png)

    job = ctx.jobs.create({"mode": "i2v"}, title="art", argv=[], display="")
    ctx.jobs.finish(
        job["id"],
        "succeeded",
        exit_code=0,
        artifacts=[{"path": str(target), "sizeBytes": target.stat().st_size, "kind": "image"}],
    )

    preview = client.get("/api/media/preview", params={"path": str(target)})
    assert preview.status_code == 200
    assert preview.headers["content-type"].startswith("image/png")

    thumb = client.get("/api/media/thumb", params={"path": str(target), "size": 64})
    assert thumb.status_code == 200
    assert thumb.content[:8] == b"\x89PNG\r\n\x1a\n"


def test_artifact_of_deleted_job_is_no_longer_previewable(client_env) -> None:
    client, ctx, tmp_path = client_env
    target = tmp_path / "loose.png"
    target.write_bytes(b"\x89PNG\r\n\x1a\n")
    job = ctx.jobs.create({"mode": "i2v"}, title="gone", argv=[], display="")
    ctx.jobs.finish(
        job["id"], "succeeded", exit_code=0,
        artifacts=[{"path": str(target), "sizeBytes": target.stat().st_size, "kind": "image"}],
    )
    assert client.get("/api/media/preview", params={"path": str(target)}).status_code == 200
    client.delete(f"/api/jobs/{job['id']}")
    # The record that granted access is gone, so the path is no longer allowed.
    assert client.get("/api/media/preview", params={"path": str(target)}).status_code == 403

def test_batch_enqueues_sequential_seeds(client_env) -> None:
    client, ctx, tmp_path = client_env
    spec = _runnable_spec(tmp_path)
    spec["output"]["seed"] = 10

    response = client.post("/api/jobs/batch", json={"spec": spec, "title": "sweep", "count": 3, "seedStep": 5})
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 3
    seeds = []
    for job in body["jobs"]:
        assert job["title"].startswith("sweep")
        seeds.append(job["spec"]["output"]["seed"])
    assert seeds == [10, 15, 20]


def test_batch_clamps_count(client_env) -> None:
    client, ctx, tmp_path = client_env
    spec = _runnable_spec(tmp_path)
    response = client.post("/api/jobs/batch", json={"spec": spec, "count": 999})
    assert response.status_code == 200
    assert response.json()["count"] == 50


def test_batch_rejects_blocked_spec(client_env) -> None:
    client, ctx, tmp_path = client_env
    spec = _runnable_spec(tmp_path)
    spec["firstFrame"] = "a.png"
    spec["output"]["frames"] = 1
    response = client.post("/api/jobs/batch", json={"spec": spec, "count": 2})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "JOB_SPEC_BLOCKED"


def test_batch_requires_spec(client_env) -> None:
    client, ctx, tmp_path = client_env
    response = client.post("/api/jobs/batch", json={"count": 2})
    assert response.status_code == 400


def test_batch_matrix_enqueues_cross_product(client_env) -> None:
    client, ctx, tmp_path = client_env
    spec = _runnable_spec(tmp_path)
    spec["output"]["seed"] = 10
    response = client.post(
        "/api/jobs/batch",
        json={"spec": spec, "count": 2, "seedStep": 1, "steps": [10, 25], "failurePolicy": "stop"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 4
    assert body["policy"] == "stop"
    assert [(job["spec"]["output"]["seed"], job["spec"]["sampling"]["steps"]) for job in body["jobs"]] == [
        (10, 10), (10, 25), (11, 10), (11, 25),
    ]


def test_batch_matrix_rejects_oversized_plan(client_env) -> None:
    client, ctx, tmp_path = client_env
    spec = _runnable_spec(tmp_path)
    response = client.post(
        "/api/jobs/batch",
        json={
            "spec": spec,
            "count": 50,
            "steps": [1, 2, 3, 4],
            "samplers": ["euler", "lcm"],
            "sizes": ["0.32mp", "0.92mp"],
        },
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "JOB_BATCH_TOO_LARGE"


def test_batch_rejects_unknown_failure_policy(client_env) -> None:
    client, ctx, tmp_path = client_env
    spec = _runnable_spec(tmp_path)
    response = client.post("/api/jobs/batch", json={"spec": spec, "count": 1, "failurePolicy": "nope"})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "JOB_POLICY_INVALID"


def test_queue_export_then_import(client_env) -> None:
    client, ctx, tmp_path = client_env
    client.post("/api/jobs", json={"spec": _runnable_spec(tmp_path), "title": "one"})

    exported = client.get("/api/queue/export", params={"includeFinished": "true"})
    assert exported.status_code == 200
    payload = exported.json()["queue"]
    assert payload["schema"] == 1
    assert exported.json()["count"] == len(payload["jobs"])

    before = len(client.get("/api/jobs").json()["jobs"])
    imported = client.post("/api/queue/import", json={"queue": payload})
    assert imported.status_code == 200
    assert imported.json()["count"] == len(payload["jobs"])
    assert imported.json()["skipped"] == []
    assert len(client.get("/api/jobs").json()["jobs"]) == before + len(payload["jobs"])


def test_queue_import_skips_a_bad_spec(client_env) -> None:
    client, ctx, tmp_path = client_env
    good = _runnable_spec(tmp_path)
    # A missing checkpoint is blocked by rule 22, so this entry cannot be queued.
    bad = _runnable_spec(tmp_path)
    bad["model"] = {"checkpoint": "definitely-missing.safetensors"}
    queue = {"schema": 1, "jobs": [{"title": "ok", "spec": good}, {"title": "bad", "spec": bad}]}
    response = client.post("/api/queue/import", json={"queue": queue})
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 1
    assert len(body["skipped"]) == 1
    assert body["skipped"][0]["title"] == "bad"


def test_queue_import_rejects_garbage(client_env) -> None:
    client, ctx, _ = client_env
    response = client.post("/api/queue/import", json={"queue": {"schema": 1, "jobs": "nope"}})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "QUEUE_IMPORT_INVALID"


def test_queue_export_rejects_empty_queue(client_env) -> None:
    client, ctx, _ = client_env
    response = client.get("/api/queue/export")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "QUEUE_EMPTY"


def test_presets_api_lists_builtins_and_round_trips(client_env) -> None:
    client, ctx, tmp_path = client_env
    listed = client.get("/api/presets").json()["presets"]
    assert len([item for item in listed if item["builtin"]]) == 5

    saved = client.post("/api/presets", json={"id": "mine", "title": "Mine", "spec": {"mode": "t2v"}})
    assert saved.status_code == 200
    assert saved.json()["preset"]["title"] == "Mine"

    assert client.delete("/api/presets/mine").status_code == 200
    assert client.delete("/api/presets/example:t2v").status_code == 409


def test_saved_preset_is_normalized_like_a_draft(client_env) -> None:
    """A preset saved from a half-filled spec must load back renderable.

    Drafts already run through prepare_spec before hitting disk; presets used to
    store the raw payload, so a preset could carry a bare {"mode": ...} and break
    the workbench on load.
    """
    client, ctx, tmp_path = client_env
    response = client.post("/api/presets", json={"id": "sparse", "title": "Sparse", "spec": {"mode": "t2v"}})
    assert response.status_code == 200
    spec = response.json()["preset"]["spec"]
    assert spec["output"]["frames"] == 73
    assert spec["sampling"]["steps"] > 0
    assert "prompt" in spec and "model" in spec
