from __future__ import annotations

import sys
import textwrap
import time
from pathlib import Path

import pytest

from app.events import EventBus
from app.jobs import JobStore
from app.runner import JobRunner


FAKE_ENGINE = textwrap.dedent(
    """
    import sys
    import time
    from pathlib import Path

    sys.stdout.reconfigure(encoding="utf-8")

    args = sys.argv[1:]
    out_index = args.index("-o") if "-o" in args else -1
    out_path = args[out_index + 1] if out_index >= 0 else ""

    mode = "ok"
    if "--fail" in args:
        mode = "oom"
    elif "--slow" in args:
        mode = "slow"
    elif "--crash" in args:
        mode = "crash"
    elif "--hud" in args:
        mode = "hud"
    elif "--stages" in args:
        mode = "stages"

    if mode == "oom":
        print("loading checkpoint", flush=True)
        print("CUDA out of memory. Tried to allocate 2.00 GiB", flush=True)
        sys.exit(1)
    if mode == "crash":
        print("unexpected argument '--bogus' found", flush=True)
        sys.exit(2)
    if mode == "slow":
        for step in range(1, 201):
            print(f"step {step}/200", flush=True)
            time.sleep(0.05)
        sys.exit(0)

    if mode == "hud":
        for step in range(1, 5):
            print(f"\\x1b[38;2;21;18;16m▀▀▀▀  step {step}/4   ███    1.0 s\\x1b[0m", flush=True)
            time.sleep(0.01)
        print("render · render · 1.0 s at 0.1 MP", flush=True)
        if out_path:
            Path(out_path).parent.mkdir(parents=True, exist_ok=True)
            Path(out_path).write_bytes(b"fake-mp4")
        sys.exit(0)

    if mode == "stages":
        # Mirrors real tela 0.4.27 lines: stage text first, step counter later.
        print("w4a4 self-contained (11.8 GB · loaded in 0.2 s · fake.safetensors)", flush=True)
        print("text_encoder prefix=miss", flush=True)
        print("stages prompt_ms=120.0 sample_ms=10 decode_ms=5", flush=True)
        for step in range(1, 3):
            print(f"step {step}/2", flush=True)
            time.sleep(0.3)
        print("saved " + out_path, flush=True)
        if out_path:
            Path(out_path).parent.mkdir(parents=True, exist_ok=True)
            Path(out_path).write_bytes(b"fake-mp4")
        sys.exit(0)

    for step in range(1, 5):
        print(f"step {step}/4", flush=True)
    if out_path:
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        Path(out_path).write_bytes(b"fake-mp4")
    print("render complete", flush=True)
    sys.exit(0)
    """
).strip()


@pytest.fixture()
def fake_engine(tmp_path: Path) -> Path:
    script = tmp_path / "fake_tela.py"
    script.write_text(FAKE_ENGINE, encoding="utf-8")
    return script


@pytest.fixture(autouse=True)
def _stop_runners():
    """Every ``_runner`` starts a daemon worker; leaving it alive leaks threads
    into later tests and makes their timing assertions flaky."""
    yield
    while _LIVE_RUNNERS:
        try:
            _LIVE_RUNNERS.pop().shutdown(timeout=5)
        except Exception:
            pass


_LIVE_RUNNERS: list[JobRunner] = []


def _runner(
    tmp_path: Path,
    engine_script: Path | None,
    *,
    extra_args: list[str] | None = None,
    validation_context=None,
    prevent_sleep: bool = False,
    notify: bool = False,
    notifier=None,
    taskbar=None,
    alias_root: Path | None = None,
    output_dir: Path | None = None,
):
    store = JobStore(tmp_path / "jobs")
    bus = EventBus()
    out_dir = output_dir or (tmp_path / "out")
    out_dir.mkdir(parents=True, exist_ok=True)
    events: list[tuple[str, dict]] = []
    bus.publish = lambda event_type, data=None: (  # type: ignore[assignment]
        events.append((event_type, dict(data or {}))),
    ) or _DummyEvent()

    def engine_provider():
        if engine_script is None:
            return None
        return {
            "exePath": sys.executable,
            "version": "0.4.27",
            "prefixArgs": [str(engine_script)],
            "extraArgs": list(extra_args or []),
        }

    runner = JobRunner(
        store=store,
        bus=bus,
        engine_provider=engine_provider,
        env_provider=lambda: {},
        output_dir_provider=lambda: out_dir,
        validation_context_provider=(lambda: validation_context) if validation_context is not None else None,
        prevent_sleep_provider=lambda: prevent_sleep,
        notify_provider=lambda: notify,
        notifier=notifier,
        taskbar=taskbar,
        alias_root_provider=(lambda: alias_root) if alias_root is not None else None,
    )
    _LIVE_RUNNERS.append(runner)
    return runner, store, events, out_dir


class _DummyEvent:
    id = 0


def _spec(tmp_path: Path, **overrides):
    spec = {
        "mode": "i2v",
        "model": {"checkpoint": "h3-image-int4.safetensors"},
        "prompt": {"text": "summary: a cat", "negative": ""},
        "output": {"dir": str(tmp_path / "out"), "name": "out.mp4", "frames": 73},
    }
    spec.update(overrides)
    return spec


def _wait(store: JobStore, job_id: str, timeout: float = 30.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = store.get(job_id)
        if job["status"] not in {"queued", "running"}:
            return job
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} did not finish in {timeout}s: {store.get(job_id)['status']}")


def _wait_event(events: list[tuple[str, dict]], name: str, timeout: float = 10.0) -> dict:
    """Wait for a published event.

    The runner commits the terminal state *before* publishing, so a client that
    polls the job can legitimately see the new status a few microseconds before
    the SSE event lands. Tests must wait on the event, not on the status.
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        for event_name, payload in list(events):
            if event_name == name:
                return payload
        time.sleep(0.01)
    raise AssertionError(f"event {name} not published; got {[item[0] for item in events]}")


def test_nvidia_smi_shim_is_added_to_the_render_env(
    tmp_path: Path, fake_engine: Path, monkeypatch
) -> None:
    """A manifest engine must get the re-encoding shim on PATH.

    tela 0.5.19 decodes nvidia-smi's output as UTF-8 while nvidia-smi prints in
    the ANSI code page, so a non-ASCII GPU process path aborts the preflight with
    Win32 1113. The runner prepends the shim; see app/nvsmi.py.
    """
    from app import nvsmi

    monkeypatch.setattr(nvsmi, "shim_env", lambda engine: {"PATH": r"<shim>;C:\Windows"})

    import subprocess as sp

    captured: dict = {}
    real_popen = sp.Popen

    def spy(argv, **kwargs):
        captured.setdefault("env", kwargs.get("env") or {})
        return real_popen(argv, **kwargs)

    monkeypatch.setattr(sp, "Popen", spy)
    runner, store, _events, _out = _runner(tmp_path, fake_engine)
    job = runner.submit(_spec(tmp_path), title="ok", extra_args=["--name", "out.mp4"])
    _wait(store, job["id"])

    assert captured["env"]["PATH"] == r"<shim>;C:\Windows"


def test_success_path(tmp_path: Path, fake_engine: Path) -> None:
    runner, store, events, out_dir = _runner(tmp_path, fake_engine)
    job = runner.submit(_spec(tmp_path), title="ok", extra_args=["--name", "out.mp4"])
    done = _wait(store, job["id"])
    assert done["status"] == "succeeded", done
    assert done["exitCode"] == 0
    assert (out_dir / "out.mp4").is_file()
    assert done["artifacts"], done
    # The terminal state is committed before the event is published, so poll the
    # event too instead of assuming it landed with the status change.
    _wait_event(events, "job.finished")
    log = store.tail_log_text(job["id"], lines=50)
    assert "render complete" in log


def test_progress_is_reported(tmp_path: Path, fake_engine: Path) -> None:
    runner, store, _events, _out = _runner(tmp_path, fake_engine)
    job = runner.submit(_spec(tmp_path), title="ok")
    _wait(store, job["id"])
    logs = store.read_logs(job["id"], after=0, limit=500)["lines"]
    assert any("step 4/4" in item["line"] for item in logs)


def test_failure_is_diagnosed(tmp_path: Path, fake_engine: Path) -> None:
    runner, store, events, _out = _runner(tmp_path, fake_engine)
    job = runner.submit(_spec(tmp_path), title="fail", extra_args=["--fail"])
    done = _wait(store, job["id"])
    assert done["status"] == "failed"
    assert done["error"]["code"] == "JOB_OOM"
    assert done["exitCode"] == 1
    _wait_event(events, "job.failed")


def test_bad_argument_diagnosis(tmp_path: Path, fake_engine: Path) -> None:
    runner, store, _events, _out = _runner(tmp_path, fake_engine)
    job = runner.submit(_spec(tmp_path), title="crash", extra_args=["--crash"])
    done = _wait(store, job["id"])
    assert done["status"] == "failed"
    assert done["error"]["code"] == "JOB_BAD_ARGUMENT"


def test_cancel_running(tmp_path: Path, fake_engine: Path) -> None:
    runner, store, events, _out = _runner(tmp_path, fake_engine)
    job = runner.submit(_spec(tmp_path), title="slow", extra_args=["--slow"])
    # Wait until it is actually running.
    deadline = time.time() + 20
    while time.time() < deadline and store.get(job["id"])["status"] != "running":
        time.sleep(0.02)
    assert store.get(job["id"])["status"] == "running"

    runner.cancel(job["id"])
    done = _wait(store, job["id"], timeout=20)
    assert done["status"] == "cancelled", done
    _wait_event(events, "job.cancelled")


def test_cancel_queued(tmp_path: Path, fake_engine: Path) -> None:
    runner, store, _events, _out = _runner(tmp_path, fake_engine)
    first = runner.submit(_spec(tmp_path), title="slow", extra_args=["--slow"])
    second = runner.submit(_spec(tmp_path), title="waiting")
    runner.cancel(second["id"])
    assert store.get(second["id"])["status"] == "cancelled"
    runner.cancel(first["id"])
    _wait(store, first["id"], timeout=20)


def test_serial_execution(tmp_path: Path, fake_engine: Path) -> None:
    runner, store, _events, _out = _runner(tmp_path, fake_engine)
    first = runner.submit(_spec(tmp_path), title="a")
    second = runner.submit(_spec(tmp_path), title="b")
    _wait(store, first["id"])
    _wait(store, second["id"])
    # The worker is serial: the second job cannot start before the first ends.
    first_done = store.get(first["id"])
    second_done = store.get(second["id"])
    assert first_done["finishedAt"] is not None
    assert second_done["startedAt"] is not None
    assert first_done["finishedAt"] <= second_done["startedAt"]


def test_missing_engine_fails_fast(tmp_path: Path) -> None:
    runner, store, events, _out = _runner(tmp_path, None)
    job = runner.submit(_spec(tmp_path), title="no engine")
    done = _wait(store, job["id"], timeout=15)
    assert done["status"] == "failed"
    assert done["error"]["code"] == "JOB_ENGINE_MISSING"
    _wait_event(events, "job.failed")


def test_retry_creates_new_job(tmp_path: Path, fake_engine: Path) -> None:
    runner, store, _events, _out = _runner(tmp_path, fake_engine)
    job = runner.submit(_spec(tmp_path), title="ok")
    _wait(store, job["id"])
    again = runner.retry(job["id"])
    assert again["id"] != job["id"]
    assert again["status"] in {"queued", "running", "succeeded"}
    _wait(store, again["id"])


def test_retry_missing_job(tmp_path: Path, fake_engine: Path) -> None:
    from app.jobs import JobError

    runner, _store, _events, _out = _runner(tmp_path, fake_engine)
    with pytest.raises(JobError):
        runner.retry("20261207-000000-deadbeef")


def test_rejects_blocking_spec(tmp_path: Path, fake_engine: Path) -> None:
    from app.jobs import JobError
    from app.spec import prepare_spec
    from app.validate import ValidationContext

    # ``--mask`` without ``--canvas`` is rule 8, a hard block judged from the
    # spec alone (no hardware / model context needed).
    context = ValidationContext()
    prepared, _ = prepare_spec(_spec(tmp_path, mode="inpaint", inpaint={"mask": "mask.png"}))
    assert prepared["inpaint"] == {"mask": "mask.png"}, prepared["inpaint"]

    runner, _store, events, _out = _runner(tmp_path, fake_engine, validation_context=context)
    # Guard the premise: the validator itself must block this spec.
    from app.validate import summarize as _summarize
    from app.validate import validate_spec as _validate

    direct = _validate(prepared, context)
    assert _summarize(direct)["block"] >= 1, direct
    with pytest.raises(JobError) as excinfo:
        runner.submit(_spec(tmp_path, mode="inpaint", inpaint={"mask": "mask.png"}), title="blocked")
    assert excinfo.value.code == "JOB_SPEC_BLOCKED"
    assert "V08" in excinfo.value.detail
    # Nothing was enqueued, so no job events were published.
    assert not [name for name, _ in events if name == "job.created"]


def test_validation_unavailable_fails_closed(tmp_path: Path, fake_engine: Path) -> None:
    """A broken validation provider must refuse to enqueue, not skip the gate."""
    from app.jobs import JobError

    runner, store, events, _out = _runner(tmp_path, fake_engine)

    def broken():
        raise RuntimeError("context exploded")

    runner._validation_context_provider = broken
    with pytest.raises(JobError) as excinfo:
        runner.submit(_spec(tmp_path), title="broken gate")
    assert excinfo.value.code == "JOB_VALIDATION_UNAVAILABLE"
    assert store.list() == []
    assert not [name for name, _ in events if name == "job.created"]


def test_events_are_published(tmp_path: Path, fake_engine: Path) -> None:
    runner, store, events, _out = _runner(tmp_path, fake_engine)
    job = runner.submit(_spec(tmp_path), title="ok")
    _wait(store, job["id"])
    _wait_event(events, "job.finished")
    names = [name for name, _ in events]
    assert "job.created" in names
    assert "job.started" in names
    assert "job.log" in names
    assert "job.finished" in names


def test_shutdown_cancels_running(tmp_path: Path, fake_engine: Path) -> None:
    runner, store, _events, _out = _runner(tmp_path, fake_engine)
    job = runner.submit(_spec(tmp_path), title="slow", extra_args=["--slow"])
    deadline = time.time() + 20
    while time.time() < deadline and store.get(job["id"])["status"] != "running":
        time.sleep(0.02)
    runner.shutdown(timeout=10)
    done = store.get(job["id"])
    assert done["status"] in {"cancelled", "failed", "interrupted"}


def test_prevent_sleep_wraps_the_render(tmp_path: Path, fake_engine: Path, monkeypatch) -> None:
    from app import power

    calls: list[int] = []
    monkeypatch.setattr(power, "_apply", lambda flags: calls.append(flags) or True)

    runner, store, events, _out = _runner(tmp_path, fake_engine, prevent_sleep=True)
    job = runner.submit(_spec(tmp_path), title="sleep")
    _wait(store, job["id"])
    _wait_event(events, "job.finished")

    deadline = time.time() + 5
    while time.time() < deadline and len(calls) < 2:
        time.sleep(0.01)
    assert calls == [power._AWAKE_FLAGS, power.ES_CONTINUOUS]


def test_prevent_sleep_off_by_default(tmp_path: Path, fake_engine: Path, monkeypatch) -> None:
    from app import power

    calls: list[int] = []
    monkeypatch.setattr(power, "_apply", lambda flags: calls.append(flags) or True)

    runner, store, events, _out = _runner(tmp_path, fake_engine)
    job = runner.submit(_spec(tmp_path), title="no sleep")
    _wait(store, job["id"])
    _wait_event(events, "job.finished")
    time.sleep(0.1)
    assert calls == []


def test_stage_lines_publish_a_phase_before_any_percentage(tmp_path: Path, fake_engine: Path) -> None:
    """A running job must never be stuck on a null phase while tela loads/encodes."""
    runner, store, events, _out = _runner(tmp_path, fake_engine)
    job = runner.submit(_spec(tmp_path), title="stages", extra_args=["--stages"])
    _wait(store, job["id"])
    _wait_event(events, "job.finished")

    phases = [payload.get("phase") for name, payload in events if name == "job.progress"]
    assert phases, phases
    # Loading/encoding happen before the first step counter.
    assert "starting" in phases
    assert any(phase in {"loading", "encoding"} for phase in phases), phases
    # The stage publishes carry no invented percentage.
    stage_events = [
        payload for name, payload in events if name == "job.progress" and payload.get("pct") is None
    ]
    assert all(payload.get("step") is None for payload in stage_events)
    assert "sampling" in phases
    assert phases[-1] == "saving"


def test_hud_frames_drive_progress_without_flooding_the_log(tmp_path: Path, fake_engine: Path) -> None:
    runner, store, events, _out = _runner(tmp_path, fake_engine, extra_args=["--hud"])
    job = runner.submit(_spec(tmp_path), title="hud")
    done = _wait(store, job["id"])
    _wait_event(events, "job.finished")

    assert done["status"] == "succeeded"
    # The runner throttles to one update per 250ms and per whole percent; the
    # last frame (4/4 = 100%) may lose that race by a few ms, so assert on the
    # counter being parsed at all and on the log staying readable.
    assert done["progress"]["total"] == 4
    assert done["progress"]["step"] is not None
    log = store.tail_log_text(job["id"], lines=50)
    assert "render · render" in log
    # ANSI sequences and animated block frames never reach run.log.
    assert "\x1b" not in log
    assert "▀" not in log


# -- system notification / taskbar (A6) -----------------------------------


class _FakeTaskbar:
    def __init__(self) -> None:
        self.started = 0
        self.values: list[float | None] = []
        self.finished: list[bool] = []

    def start(self) -> None:
        self.started += 1

    def update(self, pct: float | None) -> None:
        self.values.append(pct)

    def finish(self, *, error: bool = False) -> None:
        self.finished.append(error)


def test_notification_fires_once_when_a_job_succeeds(tmp_path: Path, fake_engine: Path) -> None:
    sent: list[tuple[str, str, bool]] = []
    runner, store, events, _out = _runner(
        tmp_path,
        fake_engine,
        notify=True,
        notifier=lambda title, body, error=False: sent.append((title, body, error)) or True,
    )
    job = runner.submit(_spec(tmp_path), title="夜景", extra_args=["--name", "out.mp4"])
    _wait(store, job["id"])
    _wait_event(events, "job.finished")

    deadline = time.time() + 5
    while time.time() < deadline and not sent:
        time.sleep(0.01)
    assert len(sent) == 1, sent
    title, body, is_error = sent[0]
    assert title == "渲染完成"
    assert "夜景" in body
    assert is_error is False


def test_notification_reports_the_failure_reason(tmp_path: Path, fake_engine: Path) -> None:
    sent: list[tuple[str, str, bool]] = []
    runner, store, events, _out = _runner(
        tmp_path,
        fake_engine,
        notify=True,
        notifier=lambda title, body, error=False: sent.append((title, body, error)) or True,
    )
    job = runner.submit(_spec(tmp_path), title="炸了", extra_args=["--fail"])
    _wait(store, job["id"])
    _wait_event(events, "job.failed")

    deadline = time.time() + 5
    while time.time() < deadline and not sent:
        time.sleep(0.01)
    assert len(sent) == 1, sent
    title, body, is_error = sent[0]
    assert title == "渲染失败"
    assert is_error is True


def test_notification_is_off_by_default(tmp_path: Path, fake_engine: Path) -> None:
    sent: list[tuple[str, str, bool]] = []
    runner, store, events, _out = _runner(
        tmp_path,
        fake_engine,
        notifier=lambda title, body, error=False: sent.append((title, body, error)) or True,
    )
    job = runner.submit(_spec(tmp_path), title="quiet")
    _wait(store, job["id"])
    _wait_event(events, "job.finished")
    time.sleep(0.1)
    assert sent == []


def test_a_failing_notifier_does_not_fail_the_job(tmp_path: Path, fake_engine: Path) -> None:
    runner, store, events, _out = _runner(
        tmp_path,
        fake_engine,
        notify=True,
        notifier=lambda *args, **kwargs: (_ for _ in ()).throw(OSError("no shell")),
    )
    job = runner.submit(_spec(tmp_path), title="ok")
    done = _wait(store, job["id"])
    assert done["status"] == "succeeded"
    _wait_event(events, "job.finished")


def test_taskbar_tracks_progress_and_clears_on_success(tmp_path: Path, fake_engine: Path) -> None:
    bar = _FakeTaskbar()
    runner, store, events, _out = _runner(tmp_path, fake_engine, taskbar=bar)
    job = runner.submit(_spec(tmp_path), title="bar", extra_args=["--name", "out.mp4"])
    _wait(store, job["id"])
    _wait_event(events, "job.finished")

    deadline = time.time() + 5
    while time.time() < deadline and not bar.finished:
        time.sleep(0.01)
    assert bar.started == 1
    assert bar.finished == [False]
    # The engine prints step 1/4 … 4/4, so the bar saw real percentages.
    assert any(value is not None for value in bar.values), bar.values


def test_taskbar_marks_a_failed_job_red(tmp_path: Path, fake_engine: Path) -> None:
    bar = _FakeTaskbar()
    runner, store, events, _out = _runner(tmp_path, fake_engine, taskbar=bar)
    job = runner.submit(_spec(tmp_path), title="bar", extra_args=["--fail"])
    _wait(store, job["id"])
    _wait_event(events, "job.failed")

    deadline = time.time() + 5
    while time.time() < deadline and not bar.finished:
        time.sleep(0.01)
    assert bar.finished == [True]


def test_taskbar_failure_is_swallowed(tmp_path: Path, fake_engine: Path) -> None:
    class _Broken:
        def start(self) -> None:
            raise OSError("no taskbar")

        def update(self, _pct) -> None:
            raise OSError("no taskbar")

        def finish(self, *, error: bool = False) -> None:
            raise OSError("no taskbar")

    runner, store, events, _out = _runner(tmp_path, fake_engine, taskbar=_Broken())
    job = runner.submit(_spec(tmp_path), title="ok")
    done = _wait(store, job["id"])
    assert done["status"] == "succeeded"
    _wait_event(events, "job.finished")


def test_stop_policy_cancels_remaining_jobs(tmp_path: Path, fake_engine: Path) -> None:
    runner, store, events, _ = _runner(tmp_path, fake_engine)
    first = runner.submit(_spec(tmp_path), title="a", extra_args=["--fail"], failure_policy="stop")
    second = runner.submit(_spec(tmp_path), title="b", failure_policy="stop")
    third = runner.submit(_spec(tmp_path), title="c", failure_policy="stop")

    _wait(store, first["id"])
    _wait(store, second["id"])
    _wait(store, third["id"])

    assert store.get(first["id"])["status"] == "failed"
    assert store.get(second["id"])["status"] == "cancelled"
    assert store.get(third["id"])["status"] == "cancelled"


def test_stop_policy_leaves_manual_jobs_alone(tmp_path: Path, fake_engine: Path) -> None:
    runner, store, events, _ = _runner(tmp_path, fake_engine)
    batch_job = runner.submit(_spec(tmp_path), title="batch", extra_args=["--fail"], failure_policy="stop")
    manual = runner.submit(_spec(tmp_path), title="manual")

    _wait(store, batch_job["id"])
    _wait(store, manual["id"])

    assert store.get(batch_job["id"])["status"] == "failed"
    assert store.get(manual["id"])["status"] == "succeeded"


def test_continue_policy_keeps_running_after_failure(tmp_path: Path, fake_engine: Path) -> None:
    runner, store, events, _ = _runner(tmp_path, fake_engine)
    failing = runner.submit(_spec(tmp_path), title="a", extra_args=["--fail"], failure_policy="continue")
    after = runner.submit(_spec(tmp_path), title="b", extra_args=["--name", "b.mp4"], failure_policy="continue")

    _wait(store, failing["id"])
    _wait(store, after["id"])

    assert store.get(failing["id"])["status"] == "failed"
    assert store.get(after["id"])["status"] == "succeeded"


def test_submit_rejects_unknown_failure_policy(tmp_path: Path, fake_engine: Path) -> None:
    from app.jobs import JobError

    runner, store, events, _ = _runner(tmp_path, fake_engine)
    with pytest.raises(JobError) as excinfo:
        runner.submit(_spec(tmp_path), failure_policy="explode")
    assert excinfo.value.code == "JOB_POLICY_INVALID"


def test_cancelled_job_left_in_the_queue_never_starts_the_engine(
    tmp_path: Path, fake_engine: Path
) -> None:
    """``_fail_batch`` cancels by status without draining the worker queue.

    The leftover id must be dropped when the worker picks it up — otherwise a
    "stopped" batch still spawns tela for every cancelled job, which on a real
    engine is minutes of GPU time per job.
    """
    runner, store, events, out_dir = _runner(tmp_path, fake_engine)
    first = runner.submit(_spec(tmp_path), title="a", extra_args=["--fail"], failure_policy="stop")
    leftover = runner.submit(_spec(tmp_path), title="b", extra_args=["--name", "b.mp4"], failure_policy="stop")

    _wait(store, first["id"])
    _wait(store, leftover["id"])

    assert store.get(leftover["id"])["status"] == "cancelled"
    # The fake engine writes the artefact as its last act; no file means no run.
    assert not (out_dir / "b.mp4").exists()
    started = [payload for name, payload in events if name == "job.started" and payload.get("jobId") == leftover["id"]]
    assert started == []


# -- non-ASCII paths ------------------------------------------------------
def _asset(tmp_path: Path, *parts: str, payload: bytes = b"png") -> Path:
    asset = tmp_path.joinpath(*parts)
    asset.parent.mkdir(parents=True, exist_ok=True)
    asset.write_bytes(payload)
    return asset


def _arg(argv: list[str], flag: str) -> str:
    return argv[argv.index(flag) + 1]


def test_ascii_paths_keep_the_engine_argv_untouched(tmp_path: Path, fake_engine: Path) -> None:
    """The alias layer must be a no-op for the normal case."""
    alias_root = tmp_path / "alias"
    runner, store, events, out_dir = _runner(tmp_path, fake_engine, alias_root=alias_root)
    job = runner.submit(_spec(tmp_path), title="ascii", extra_args=["--name", "out.mp4"])
    assert job["aliases"] is None
    assert _arg(job["argv"], "-o") == str(out_dir / "out.mp4")
    assert "out.mp4" in job["display"]
    _wait(store, job["id"])
    assert not alias_root.exists()


def _wait_gone(path: Path, timeout: float = 6.0) -> None:
    """The worker releases the workspace in its ``finally``, after ``finish``."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not path.exists():
            return
        time.sleep(0.02)
    raise AssertionError(f"{path} was not cleaned up")


def test_non_ascii_asset_is_aliased_and_the_workspace_is_cleaned(
    tmp_path: Path, fake_engine: Path
) -> None:
    alias_root = tmp_path / "alias"
    runner, store, events, out_dir = _runner(tmp_path, fake_engine, alias_root=alias_root)
    asset = _asset(tmp_path, "素材", "参考.png")
    spec = _spec(tmp_path, refs=[{"id": "r1", "kind": "image", "path": str(asset)}])

    job = runner.submit(spec, title="cn", extra_args=["--name", "out.mp4"])
    alias_ref = _arg(job["argv"], "--ref")
    assert alias_ref.isascii(), alias_ref
    assert Path(alias_ref).read_bytes() == asset.read_bytes()

    record = job["aliases"]
    assert record and record["root"] == str(alias_root / job["id"])
    assert record["output"] is None  # the destination was ASCII
    # The queued command still names the file the user actually picked.
    assert str(asset) in job["display"]

    done = _wait(store, job["id"])
    assert done["status"] == "succeeded", done
    assert (out_dir / "out.mp4").is_file()
    _wait_gone(Path(record["root"]))


def test_non_ascii_output_directory_gets_the_render_moved_back(
    tmp_path: Path, fake_engine: Path
) -> None:
    alias_root = tmp_path / "alias"
    runner, store, events, out_dir = _runner(tmp_path, fake_engine, alias_root=alias_root)
    target_dir = tmp_path / "成片输出"
    target_dir.mkdir()
    spec = _spec(tmp_path)
    spec["output"] = {"dir": str(target_dir), "name": "成片.mp4", "frames": 73}

    job = runner.submit(spec, title="cn-out")
    alias_out = _arg(job["argv"], "-o")
    assert alias_out.isascii(), alias_out
    record = job["aliases"]
    assert record["output"] == alias_out
    assert record["destination"] == str(target_dir / "成片.mp4")
    # ``-o`` is the only hint the engine gets; the displayed command keeps the
    # path the user typed.
    assert str(target_dir / "成片.mp4") in job["display"]

    done = _wait(store, job["id"])
    assert done["status"] == "succeeded", done
    final = target_dir / "成片.mp4"
    assert final.is_file()
    assert str(final) in [item["path"] for item in done["artifacts"]]
    _wait_gone(Path(record["root"]))


def test_non_ascii_assets_without_an_ascii_scratch_fail_the_submit(
    tmp_path: Path, fake_engine: Path, monkeypatch
) -> None:
    from app import pathalias
    from app.jobs import JobError

    runner, store, events, _out = _runner(tmp_path, fake_engine, alias_root=None)
    asset = _asset(tmp_path, "素材", "参考.png")
    spec = _spec(tmp_path, refs=[{"id": "r1", "kind": "image", "path": str(asset)}])

    # No provider and no ASCII candidate: refuse up front instead of failing
    # 20 s later inside ffprobe.
    monkeypatch.setattr(pathalias, "scratch_root", lambda candidates=None: None)
    with pytest.raises(JobError) as info:
        runner.submit(spec)
    assert info.value.code == "JOB_ALIAS_FAILED"
    # A job that can never run must not be left behind in the queue.
    assert store.list() == []


def test_output_falls_back_to_the_settings_directory(
    tmp_path: Path, fake_engine: Path
) -> None:
    """``output.dir`` empty + non-ASCII setting: still one concrete destination."""
    cn_out = tmp_path / "中文输出"
    cn_out.mkdir()
    alias_root = tmp_path / "alias"
    runner, store, _events, out_dir = _runner(
        tmp_path, fake_engine, alias_root=alias_root, output_dir=cn_out
    )
    spec = _spec(tmp_path)
    spec["output"] = {"dir": "", "name": "", "frames": 73, "seed": 5}

    job = runner.submit(spec, title="fallback")
    record = job["aliases"]
    assert record is not None
    # The engine names the file itself, so the alias layer renders the app's own
    # template to know what the finished file has to be called.
    assert record["destination"] == str(cn_out / "i2v_5.mp4")
    # ``outputPath`` keeps meaning "what the spec asked for"; the concrete
    # destination is only execution detail.
    assert job["outputPath"] is None

    done = _wait(store, job["id"])
    assert done["status"] == "succeeded", done
    assert (cn_out / "i2v_5.mp4").is_file()
    assert str(cn_out / "i2v_5.mp4") in [item["path"] for item in done["artifacts"]]
    _wait_gone(Path(record["root"]))


def test_missing_asset_is_rejected_before_the_engine_starts(
    tmp_path: Path, fake_engine: Path
) -> None:
    from app.jobs import JobError

    runner, store, events, _out = _runner(tmp_path, fake_engine, alias_root=tmp_path / "alias")
    spec = _spec(
        tmp_path,
        refs=[{"id": "r1", "kind": "image", "path": str(tmp_path / "素材" / "不存在.png")}],
    )
    with pytest.raises(JobError) as info:
        runner.submit(spec)
    assert info.value.code == "JOB_ALIAS_FAILED"
    assert "不存在" in str(info.value)
    assert store.list() == []


def test_cancelling_a_queued_job_releases_its_workspace(
    tmp_path: Path, fake_engine: Path
) -> None:
    alias_root = tmp_path / "alias"
    runner, store, _events, _out = _runner(tmp_path, fake_engine, alias_root=alias_root)
    first = runner.submit(_spec(tmp_path), title="slow", extra_args=["--slow"])
    cn_out = tmp_path / "成片输出"
    cn_out.mkdir()
    spec = _spec(tmp_path)
    spec["output"] = {"dir": str(cn_out), "name": "成片.mp4", "frames": 73}
    queued = runner.submit(spec, title="waiting")
    record = queued["aliases"]
    assert Path(record["root"]).is_dir()

    runner.cancel(queued["id"])
    assert not Path(record["root"]).exists()
    runner.cancel(first["id"])
    _wait(store, first["id"], timeout=20)
