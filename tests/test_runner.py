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
    elif "--preview-anim" in args:
        mode = "preview_anim"
    elif "--preview-kitty" in args:
        mode = "preview_kitty"
    elif "--preview-linear" in args:
        mode = "preview_linear"
    elif "--preview" in args:
        mode = "preview"
    elif "--stages" in args:
        mode = "stages"
    elif "--shots-codepage" in args:
        mode = "shots_codepage"
    elif "--collide" in args:
        # Mirror tela >= 0.5.x: an existing ``-o`` target is never overwritten;
        # the engine picks ``<stem>_00001<suffix>`` (then 00002, ...).
        if out_path:
            target = Path(out_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                number = 1
                while True:
                    candidate = target.with_name(f"{target.stem}_{number:05d}{target.suffix}")
                    if not candidate.exists():
                        target = candidate
                        break
                    number += 1
            target.write_bytes(b"fake-new-mp4")
        print("render complete", flush=True)
        sys.exit(0)

    if mode == "oom":
        print("loading checkpoint", flush=True)
        print("CUDA out of memory. Tried to allocate 2.00 GiB", flush=True)
        sys.exit(1)
    if mode == "shots_codepage":
        # tela 0.5.18 raises this from inside ``--shots`` for some non-ASCII
        # shot prompts while ``--prompt`` with the same text renders fine.
        print("model checkpoint=h3.safetensors [tela]", flush=True)
        print(
            "tela: No mapping for the Unicode character exists in the target multi-byte code page.",
            flush=True,
        )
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

    if mode == "preview":
        # Eight half-block rows at a 32px width, then a blank line and a plain
        # step line.  The runner must decode the rows, publish job.preview and
        # still keep the block glyphs out of run.log.
        for step in range(1, 3):
            for row in range(8):
                print(
                    f"\\x1b[38;2;{20 + row};{30 + row};{40 + row}m"
                    + "▀" * 32
                    + f"  preview row {row}\\x1b[0m",
                    flush=True,
                )
            print("", flush=True)
            print(f"step {step}/2", flush=True)
            time.sleep(0.05)
        if out_path:
            Path(out_path).parent.mkdir(parents=True, exist_ok=True)
            Path(out_path).write_bytes(b"fake-mp4")
        print("render complete", flush=True)
        sys.exit(0)

    if mode == "preview_anim":
        # Three frames per step, like the engine's keyframe animation; the
        # runner must keep publishing them (~4 fps) rather than one per step.
        for step in range(1, 3):
            print(f"step {step}/2", flush=True)
            for frame in range(3):
                for row in range(8):
                    print(
                        f"\\x1b[38;2;{20 + row};{30 + frame};40m"
                        + "▀" * 32
                        + f"  step {step}/2\\x1b[0m",
                        flush=True,
                    )
                print("", flush=True)
                time.sleep(0.01)
        if out_path:
            Path(out_path).parent.mkdir(parents=True, exist_ok=True)
            Path(out_path).write_bytes(b"fake-mp4")
        print("render complete", flush=True)
        sys.exit(0)

    if mode == "preview_linear":
        # tela logs the downgrade on stderr; the metadata must follow it.
        print("TAEH3 preview unavailable (fake); using linear preview", flush=True)
        for step in range(1, 2):
            for row in range(8):
                print(f"\\x1b[38;2;{20 + row};30;40m" + "▀" * 32 + f"  step {step}/1\\x1b[0m", flush=True)
            print("", flush=True)
            print(f"step {step}/1", flush=True)
            time.sleep(0.02)
        if out_path:
            Path(out_path).parent.mkdir(parents=True, exist_ok=True)
            Path(out_path).write_bytes(b"fake-mp4")
        print("render complete", flush=True)
        sys.exit(0)

    if mode == "preview_kitty":
        import base64

        width, height = 4, 2
        payload = base64.b64encode(bytes([255, 0, 0, 0, 255, 0, 0, 0, 255, 255, 255, 0]) * 2).decode("ascii")
        for step in range(1, 3):
            print(f"step {step}/2", flush=True)
            print(
                f"\\x1b_Ga=T,f=24,s={width},v={height},q=2,m=1;"
                + payload[:8]
                + "\\x1b\\\\"
                + "\\x1b_Gm=0;"
                + payload[8:]
                + "\\x1b\\\\",
                flush=True,
            )
            print("", flush=True)
            # tela also paints the half-block rows around every APC; the runner
            # must not mix those 32px frames into a Kitty preview.
            for tick in range(5):
                for row in range(8):
                    print(
                        f"\\x1b[38;2;{20 + row};30;40m" + "▀" * 32 + f"  step {step}/2\\x1b[0m",
                        flush=True,
                    )
                print("", flush=True)
                time.sleep(0.12)
        if out_path:
            Path(out_path).parent.mkdir(parents=True, exist_ok=True)
            Path(out_path).write_bytes(b"fake-mp4")
        print("render complete", flush=True)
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


# Flags a real engine advertises for a default render. Storyboard tests need them
# in ``ValidationContext.capabilities`` because rule 27 blocks any flag the
# context does not list — a storyboard spec still emits the normal render flags
# (``--width`` / ``--frames`` / ``--sampler`` ...), only ``--prompt`` is gone.
_RENDER_FLAGS = [
    "--audio",
    "--cfg",
    "--checkpoint",
    "--crf",
    "--frames",
    "--height",
    "--name",
    "--pix-fmt",
    "--prompt",
    "--ref",
    "--sampler",
    "--seed",
    "--shift",
    "--steps",
    "--width",
]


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
    models_dir: Path | None = None,
    preview_args: list[str] | None = None,
    preview_meta: dict | None = None,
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
        engine = {
            "exePath": sys.executable,
            "version": "0.4.27",
            "prefixArgs": [str(engine_script)],
            "extraArgs": list(extra_args or []),
        }
        if preview_args is not None:
            engine["previewArgs"] = list(preview_args)
        if preview_meta is not None:
            engine["preview"] = dict(preview_meta)
        return engine

    runner = JobRunner(
        store=store,
        bus=bus,
        engine_provider=engine_provider,
        env_provider=lambda: {},
        output_dir_provider=lambda: out_dir,
        models_dir_provider=(lambda: models_dir or (tmp_path / "models")),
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


def test_dub_job_argv_omits_geometry(tmp_path: Path, fake_engine: Path) -> None:
    runner, store, _events, out_dir = _runner(tmp_path, fake_engine)
    source = tmp_path / "source.mp4"
    source.write_bytes(b"not a real video, fake engine ignores it")
    spec = {
        "mode": "dub",
        "dub": {"source": str(source)},
        "model": {"checkpoint": "h3.safetensors"},
        "prompt": {"text": "rain", "negative": ""},
        "output": {"dir": str(out_dir), "name": "dub.wav", "format": "wav"},
        "audio": {"mode": "generate"},
    }
    job = runner.submit(spec, title="dub test")
    argv = job["argv"]
    assert argv[argv.index("--dub") + 1] == str(source)
    assert "--frames" not in argv
    assert "--width" not in argv and "--height" not in argv and "--size" not in argv
    _wait(store, job["id"])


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


def test_existing_output_makes_engine_auto_increment_and_collects_the_new_file(
    tmp_path: Path, fake_engine: Path
) -> None:
    """tela never overwrites a taken ``-o``; it writes ``<stem>_00001``.

    Re-running a shot therefore produces a new file beside the old one.  The
    artifact list must name that new file as the primary product, otherwise the
    MV / director services pick the stale raw clip and the UI keeps showing the
    previous render (and a re-merge changes nothing).
    """
    runner, store, _events, out_dir = _runner(tmp_path, fake_engine)
    old = out_dir / "out.mp4"
    old.write_bytes(b"old-clip")

    job = runner.submit(
        _spec(tmp_path), title="rerun", extra_args=["--collide", "--name", "out.mp4"]
    )
    done = _wait(store, job["id"])
    assert done["status"] == "succeeded", done
    new = out_dir / "out_00001.mp4"
    assert new.is_file()
    paths = [item["path"] for item in done["artifacts"]]
    assert paths[0] == str(new)
    assert str(old) not in paths
    assert new.stat().st_size > old.stat().st_size


def test_prior_auto_increment_sibling_is_not_reported_as_the_new_output(
    tmp_path: Path, fake_engine: Path
) -> None:
    """A second rerun writes ``_00002``; ``_00001`` belongs to the last run."""
    runner, store, _events, out_dir = _runner(tmp_path, fake_engine)
    (out_dir / "out.mp4").write_bytes(b"v1")
    first = runner.submit(
        _spec(tmp_path), title="run1", extra_args=["--collide", "--name", "out.mp4"]
    )
    first_done = _wait(store, first["id"])
    assert first_done["artifacts"][0]["path"].endswith("out_00001.mp4")

    second = runner.submit(
        _spec(tmp_path), title="run2", extra_args=["--collide", "--name", "out.mp4"]
    )
    second_done = _wait(store, second["id"])
    assert second_done["status"] == "succeeded", second_done
    paths = [item["path"] for item in second_done["artifacts"]]
    assert paths[0].endswith("out_00002.mp4"), paths
    assert not any(path.endswith("out_00001.mp4") for path in paths), paths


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


def test_missing_engine_does_not_emit_system_notification(tmp_path: Path) -> None:
    sent: list[tuple[str, str, bool]] = []
    runner, store, events, _out = _runner(
        tmp_path,
        None,
        notify=True,
        notifier=lambda title, body, error=False: sent.append((title, body, error)) or True,
    )
    job = runner.submit(_spec(tmp_path), title="hero")
    done = _wait(store, job["id"], timeout=15)
    assert done["status"] == "failed"
    assert done["error"]["code"] == "JOB_ENGINE_MISSING"
    _wait_event(events, "job.failed")
    time.sleep(0.1)
    assert sent == []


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
    assert prepared["inpaint"]["mask"] == "mask.png", prepared["inpaint"]
    assert prepared["inpaint"]["canvas"] == ""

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


def test_storyboard_with_a_blank_shot_is_refused_before_the_engine_starts(
    tmp_path: Path, fake_engine: Path
) -> None:
    """A blank shot prompt must block the enqueue, not fail after tela started.

    The per-shot findings live in ``prepare_spec``'s notices, which ``submit``
    forwards for storyboard mode; rule 30 re-derives them through
    ``storyboard_payload`` as well, so ``/api/validate`` reports the same thing.

    ``ValidationContext()`` (hardware / models / capabilities all ``None``) is
    used on purpose, exactly like ``test_rejects_blocking_spec``: every rule that
    depends on the machine (GPU, models, engine flags) stays silent, so
    ``SHOT_PROMPT_MISSING`` is guaranteed to be among the first blockers in
    ``JobError.detail`` (which lists only three) whether or not tela is
    installed. A populated context would make the test depend on the host's GPU.
    """
    from app.jobs import JobError
    from app.spec import prepare_spec
    from app.validate import ValidationContext, validate_spec

    runner, store, events, out_dir = _runner(
        tmp_path, fake_engine, validation_context=ValidationContext()
    )
    raw = {
        "mode": "storyboard",
        "model": {"checkpoint": "h3.safetensors"},
        "output": {"dir": str(out_dir), "frames": 73},
        "storyboard": {"source": "inline", "filePath": "", "shots": [{"prompt": "a"}, {"prompt": " "}]},
    }
    # Guard the premise: the validator itself, not the notices, must block this.
    prepared, _notices = prepare_spec(raw)
    direct = validate_spec(prepared, ValidationContext())
    assert [i["code"] for i in direct if i["level"] == "block"] == ["SHOT_PROMPT_MISSING"], direct

    with pytest.raises(JobError) as excinfo:
        runner.submit(raw)
    assert excinfo.value.code == "JOB_SPEC_BLOCKED"
    assert "SHOT_PROMPT_MISSING" in excinfo.value.detail
    # Refused before enqueue: no job record, no work handed to the engine.
    assert store.list() == []
    assert not [name for name, _ in events if name == "job.created"]


def test_off_grid_shot_frames_are_refused_before_the_engine_starts(
    tmp_path: Path, fake_engine: Path
) -> None:
    """``prepare_spec`` drops an off-grid shot ``frames``; only its notice says so.

    The enqueue gate must surface that notice, otherwise the user's number is
    silently replaced by the global ``--frames`` and the render starts.
    """
    from app.jobs import JobError
    from app.validate import ValidationContext

    runner, store, _events, out_dir = _runner(tmp_path, fake_engine, validation_context=ValidationContext())
    spec = {
        "mode": "storyboard",
        "model": {"checkpoint": "h3.safetensors"},
        "output": {"dir": str(out_dir), "frames": 73},
        "storyboard": {"source": "inline", "filePath": "", "shots": [{"prompt": "a", "frames": 10}]},
    }
    with pytest.raises(JobError) as excinfo:
        runner.submit(spec)
    assert excinfo.value.code == "JOB_SPEC_BLOCKED"
    assert "SHOT_FRAMES_OFF_GRID" in excinfo.value.detail
    assert store.list() == []


def test_stale_storyboard_shots_do_not_block_a_prompt_render(tmp_path: Path, fake_engine: Path) -> None:
    """``storyboard.shots`` exists in every mode's base spec; a stale blank shot
    must not refuse a t2v render that never reads it."""
    from app.validate import ValidationContext

    runner, store, _events, out_dir = _runner(tmp_path, fake_engine, validation_context=ValidationContext())
    spec = _spec(
        tmp_path,
        mode="t2v",
        storyboard={"source": "inline", "filePath": "", "shots": [{"prompt": "  "}, {"prompt": "a", "frames": 10}]},
    )
    job = runner.submit(spec)
    done = _wait(store, job["id"])
    assert done["status"] == "succeeded"


def test_storyboard_block_notices_still_gate_a_storyboard_render(tmp_path: Path, fake_engine: Path) -> None:
    from app.jobs import JobError
    from app.validate import ValidationContext

    runner, _store, _events, out_dir = _runner(tmp_path, fake_engine, validation_context=ValidationContext())
    spec = {
        "mode": "storyboard",
        "model": {"checkpoint": "h3.safetensors"},
        "output": {"dir": str(out_dir), "frames": 73},
        "storyboard": {"source": "inline", "filePath": "", "shots": [{"prompt": "a", "frames": 10}]},
    }
    with pytest.raises(JobError) as excinfo:
        runner.submit(spec)
    assert excinfo.value.code == "JOB_SPEC_BLOCKED"
    assert "SHOT_FRAMES_OFF_GRID" in excinfo.value.detail


def test_info_notices_do_not_block_a_render(tmp_path: Path, fake_engine: Path) -> None:
    """An info-level notice (a dropped field) must not refuse the job."""
    from app.validate import ValidationContext

    runner, store, _events, out_dir = _runner(tmp_path, fake_engine, validation_context=ValidationContext())
    spec = {
        "mode": "storyboard",
        "model": {"checkpoint": "h3.safetensors"},
        "output": {"dir": str(out_dir), "name": "board.mp4", "frames": 73},
        "storyboard": {"source": "inline", "filePath": "", "shots": [{"prompt": "a", "prev": True}]},
    }
    job = runner.submit(spec)
    done = _wait(store, job["id"])
    # Accepted *and* rendered: the dropped ``prev`` key is only an info notice.
    assert done["status"] == "succeeded", done.get("error")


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


def test_preview_frames_are_decoded_and_kept_out_of_the_log(
    tmp_path: Path, fake_engine: Path
) -> None:
    runner, store, events, _out = _runner(tmp_path, fake_engine)
    job = runner.submit(_spec(tmp_path), title="preview", extra_args=["--preview"])
    done = _wait(store, job["id"])
    _wait_event(events, "job.finished")
    preview_event = _wait_event(events, "job.preview")

    assert done["status"] == "succeeded", done
    preview = done["preview"]
    assert preview is not None
    assert preview["seq"] >= 1
    assert preview["step"] in {1, 2}
    assert preview["total"] == 2
    assert preview["width"] == 32
    assert preview["height"] == 16
    png = store.preview_path(job["id"]).read_bytes()
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert preview_event["seq"] >= 1
    assert preview_event["width"] == preview["width"]

    log = store.tail_log_text(job["id"], lines=100)
    assert "\x1b" not in log
    assert "▀" not in log
    assert "step 2/2" in log


def test_preview_can_be_disabled(tmp_path: Path, fake_engine: Path) -> None:
    """The setting only disables decoding; the render itself stays untouched."""
    runner, store, events, _out = _runner(tmp_path, fake_engine)
    runner._preview_enabled_provider = lambda: False
    job = runner.submit(_spec(tmp_path), title="preview-off", extra_args=["--preview"])
    done = _wait(store, job["id"])
    _wait_event(events, "job.finished")

    assert done["status"] == "succeeded", done
    assert done["preview"] is None
    assert not store.preview_path(job["id"]).exists()
    assert not any(name == "job.preview" for name, _payload in events)


def test_preview_publishes_several_frames_per_step(
    tmp_path: Path, fake_engine: Path, monkeypatch
) -> None:
    """TAEH3 animates keyframes inside one step; the runner must keep them.

    The card is meant to play a ~4 fps preview video, not a slideshow: the
    engine redraws its HUD (and animates keyframes) every ~220 ms.
    """
    import app.runner as runner_module

    monkeypatch.setattr(runner_module, "PREVIEW_MIN_INTERVAL", 0.0)
    runner, store, events, _out = _runner(
        tmp_path,
        fake_engine,
        preview_meta={"source": "taeh3", "transport": "ansi", "fps": 4},
    )
    job = runner.submit(_spec(tmp_path), title="anim", extra_args=["--preview-anim"])
    done = _wait(store, job["id"])
    _wait_event(events, "job.finished")

    previews = [payload for name, payload in events if name == "job.preview"]
    assert done["status"] == "succeeded", done
    assert len(previews) >= 4  # three frames per step, not one
    assert done["preview"]["source"] == "taeh3"
    assert done["preview"]["transport"] == "ansi"
    assert done["preview"]["fps"] == 4


def test_preview_kitty_frames_are_decoded(tmp_path: Path, fake_engine: Path) -> None:
    runner, store, events, _out = _runner(
        tmp_path,
        fake_engine,
        preview_meta={"source": "taeh3", "transport": "kitty", "fps": 4},
    )
    job = runner.submit(_spec(tmp_path), title="kitty", extra_args=["--preview-kitty"])
    done = _wait(store, job["id"])
    _wait_event(events, "job.finished")

    preview = done["preview"]
    assert done["status"] == "succeeded", done
    assert preview["transport"] == "kitty"
    assert (preview["width"], preview["height"]) == (4, 2)
    # The half-block rows painted next to each APC must never be mixed in once
    # Kitty has produced a frame: the 4x2 vs 32x16 swap reads as flicker.
    previews = [payload for name, payload in events if name == "job.preview"]
    assert previews
    assert {(item["width"], item["height"]) for item in previews} == {(4, 2)}
    log = store.tail_log_text(job["id"], lines=100)
    # The APC payload is base64, not ANSI: it must never reach run.log.
    assert "\x1b_G" not in log
    assert "Gm=" not in log


def test_preview_source_downgrades_when_the_engine_falls_back(
    tmp_path: Path, fake_engine: Path
) -> None:
    runner, store, events, _out = _runner(
        tmp_path,
        fake_engine,
        preview_meta={"source": "taeh3", "transport": "ansi", "fps": 4},
    )
    job = runner.submit(_spec(tmp_path), title="linear", extra_args=["--preview-linear"])
    done = _wait(store, job["id"])
    _wait_event(events, "job.finished")

    assert done["status"] == "succeeded", done
    assert done["preview"]["source"] == "linear"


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


def test_storyboard_job_runs_with_shots_and_writes_the_json(tmp_path: Path, fake_engine: Path) -> None:
    import json

    from app.validate import ValidationContext

    # A real engine advertises every flag its default render emits, not just
    # ``--shots``; a bare ``["--shots"]`` list makes rule 27 block the spec for
    # ``--prompt`` / ``--frames`` / ``--width`` ... before the storyboard branch.
    caps = {"subcommands": ["render"], "flags": [*_RENDER_FLAGS, "--shots"]}
    runner, store, _events, out_dir = _runner(
        tmp_path, fake_engine, validation_context=ValidationContext(capabilities=caps)
    )
    spec = {
        "mode": "storyboard",
        "model": {"checkpoint": "h3.safetensors"},
        "refs": [{"kind": "image", "path": "D:/refs/dama.png", "sizeExpr": "0.92mp"}],
        "output": {"dir": str(out_dir), "name": "board.mp4", "frames": 73},
        "storyboard": {"source": "inline", "filePath": "", "shots": [{"prompt": "a"}, {"prompt": "b", "frames": 22}]},
    }
    job = runner.submit(spec, title="板")
    argv = job["argv"]
    assert "--prompt" not in argv
    assert argv[argv.index("--ref") + 1] == "D:/refs/dama.png:0.92mp"
    assert argv[argv.index("--shots") + 1].endswith("assets\\storyboard.json")
    payload = json.loads(
        (store.job_dir(job["id"]) / "assets" / "storyboard.json").read_text(encoding="utf-8")
    )
    assert payload == [{"prompt": "a"}, {"prompt": "b", "frames": 22}]
    _wait(store, job["id"])


def test_storyboard_shots_prompt_codepage_is_diagnosed(tmp_path: Path, fake_engine: Path) -> None:
    """A storyboard render that dies with Win32 1113 inside ``--shots`` must not
    be reported as an unusable output directory.

    The runner has to forward ``job["mode"]`` into ``diagnose``; without it the
    generic 1113 rule wins and tells the user to rename files in a directory
    that has nothing to do with the failure.
    """
    from app.validate import ValidationContext

    caps = {"subcommands": ["render"], "flags": [*_RENDER_FLAGS, "--shots"]}
    runner, store, events, out_dir = _runner(
        tmp_path,
        fake_engine,
        extra_args=["--shots-codepage"],
        validation_context=ValidationContext(capabilities=caps),
    )
    spec = {
        "mode": "storyboard",
        "model": {"checkpoint": "h3.safetensors"},
        "output": {"dir": str(out_dir), "name": "board.mp4", "frames": 73},
        "storyboard": {
            "source": "inline",
            "filePath": "",
            "shots": [{"prompt": "近景，一只橘猫在窗台打哈欠", "frames": 39}],
        },
    }
    job = runner.submit(spec, title="板")
    done = _wait(store, job["id"])
    assert done["status"] == "failed", done
    assert done["error"]["code"] == "JOB_SHOTS_PROMPT_CODEPAGE", done["error"]
    _wait_event(events, "job.failed")


def test_storyboard_submit_is_refused_when_the_engine_lacks_shots(
    tmp_path: Path, fake_engine: Path
) -> None:
    from app.jobs import JobError
    from app.validate import ValidationContext

    caps = {"subcommands": ["render"], "flags": ["--ref"]}
    runner, _store, _events, out_dir = _runner(
        tmp_path, fake_engine, validation_context=ValidationContext(capabilities=caps)
    )
    spec = {
        "mode": "storyboard",
        "model": {"checkpoint": "h3.safetensors"},
        "output": {"dir": str(out_dir), "frames": 73},
        "storyboard": {"source": "inline", "filePath": "", "shots": [{"prompt": "a"}]},
    }
    with pytest.raises(JobError) as excinfo:
        runner.submit(spec)
    assert excinfo.value.code in {"JOB_SPEC_BLOCKED", "JOB_STORYBOARD_UNSUPPORTED"}
    assert "V30_STORYBOARD_UNSUPPORTED" in excinfo.value.detail


def test_storyboard_render_spawn_gets_the_preview_flags(tmp_path: Path, fake_engine: Path, monkeypatch) -> None:
    """``previewArgs`` must reach the *spawned* argv of a storyboard render.

    ``job["argv"]`` is the stored pre-execution command and never contains
    ``previewArgs`` (``_run_one`` appends them), so asserting on it cannot fail
    on the gating decision. Spy on ``subprocess.Popen`` instead — the same
    technique as ``test_nvidia_smi_shim_is_added_to_the_render_env`` — and read
    the argv the child process actually received.
    """
    from app.validate import ValidationContext

    import subprocess as sp

    captured: dict = {}
    real_popen = sp.Popen

    def spy(argv, **kwargs):
        captured.setdefault("argv", list(argv))
        return real_popen(argv, **kwargs)

    monkeypatch.setattr(sp, "Popen", spy)

    # Same realistic flag set as the other storyboard tests: rule 27 blocks any
    # flag the context does not advertise, and the default render emits all of
    # ``_RENDER_FLAGS`` even when the shots come from ``--shots``.
    caps = {"subcommands": ["render"], "flags": [*_RENDER_FLAGS, "--shots", "--preview"]}
    runner, store, _events, out_dir = _runner(
        tmp_path,
        fake_engine,
        validation_context=ValidationContext(capabilities=caps),
        preview_args=["--preview", "on"],
    )
    spec = {
        "mode": "storyboard",
        "model": {"checkpoint": "h3.safetensors"},
        "output": {"dir": str(out_dir), "frames": 73},
        "storyboard": {"source": "inline", "filePath": "", "shots": [{"prompt": "a"}]},
    }
    job = runner.submit(spec)
    # The stored argv still starts with the engine name; the body is a render.
    assert job["argv"][1] == "render"
    assert "--preview" not in job["argv"]
    done = _wait(store, job["id"])
    assert done["status"] == "succeeded", done.get("error")

    spawned = captured["argv"]
    assert "--preview" in spawned, spawned
    assert _arg(spawned, "--preview") == "on"
    # A storyboard body is still ``render``, which is the only reason the engine
    # accepts ``--preview`` at all.
    assert spawned[:3] == [sys.executable, str(fake_engine), "render"], spawned
    assert "--shots" in spawned, spawned


def test_storyboard_refusal_releases_the_ascii_workspace(tmp_path: Path, fake_engine: Path) -> None:
    """``pathalias.plan`` creates ``<scratch>/<job_id>`` *before* the storyboard
    refusal branch runs; the refusal deletes the job record, so the workspace has
    to be released explicitly or it is orphaned with nothing pointing at it."""
    from app.jobs import JobError

    alias_root = tmp_path / "alias"
    runner, store, _events, _out = _runner(tmp_path, fake_engine, alias_root=alias_root)
    cn_out = tmp_path / "成片输出"
    cn_out.mkdir()
    spec = {
        "mode": "storyboard",
        "model": {"checkpoint": "h3.safetensors"},
        "output": {"dir": str(cn_out), "frames": 73},
        "storyboard": {"source": "inline", "filePath": "", "shots": []},
    }
    with pytest.raises(JobError) as excinfo:
        runner.submit(spec)
    assert excinfo.value.code == "STORYBOARD_EMPTY"
    # The record is gone, so the queue is clean...
    assert store.list() == []
    # ...and the workspace it had already created went with it.
    leftovers = [item.name for item in alias_root.glob("*")] if alias_root.is_dir() else []
    assert leftovers == [], leftovers


def test_storyboard_write_failure_rolls_back_the_queued_job(
    tmp_path: Path, fake_engine: Path, monkeypatch
) -> None:
    """An ``OSError`` writing ``assets/storyboard.json`` must undo the submit.

    The job record is created and the ASCII workspace planned *before* the shots
    file is written. Letting the ``OSError`` escape stranded a ``queued`` job
    with no worker entry, left its failure policy behind, and leaked
    ``<scratch>/<job_id>`` — ``pathalias.prune`` keeps workspaces whose record
    still exists, so nothing would ever collect it.
    """
    import app.runner as runner_module
    from app.jobs import JobError

    def boom(_path, _data) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(runner_module, "atomic_write_json", boom)
    alias_root = tmp_path / "alias"
    runner, store, _events, _out = _runner(tmp_path, fake_engine, alias_root=alias_root)
    cn_out = tmp_path / "成片输出"
    cn_out.mkdir()
    spec = {
        "mode": "storyboard",
        "model": {"checkpoint": "h3.safetensors"},
        "output": {"dir": str(cn_out), "frames": 73},
        "storyboard": {"source": "inline", "filePath": "", "shots": [{"prompt": "a"}]},
    }
    with pytest.raises(JobError) as excinfo:
        runner.submit(spec)
    assert excinfo.value.code == "JOB_SUBMIT_FAILED"
    assert "storyboard.json" in excinfo.value.message
    # The queue is clean, the policy is gone and the workspace was released.
    assert store.list() == []
    assert runner._policies == {}
    leftovers = [item.name for item in alias_root.glob("*")] if alias_root.is_dir() else []
    assert leftovers == [], leftovers


def test_non_render_subcommand_never_gets_the_preview_flags(
    tmp_path: Path, fake_engine: Path, monkeypatch
) -> None:
    """The gate itself, exercised through a real spawn.

    ``--preview`` is advertised only by ``tela render --help``, so a body that
    starts with any other subcommand must not receive ``previewArgs``. No mode
    produces such an argv yet (``refmod`` is still a placeholder page), so seed
    the stored command directly and run ``_run_one`` once: the assertion is on
    the argv the child really got, not on the helper's return value.
    """
    import subprocess as sp

    captured: dict = {}
    real_popen = sp.Popen

    def spy(argv, **kwargs):
        captured.setdefault("argv", list(argv))
        return real_popen(argv, **kwargs)

    monkeypatch.setattr(sp, "Popen", spy)

    runner, store, _events, _out = _runner(tmp_path, fake_engine, preview_args=["--preview", "on"])
    spec = _spec(tmp_path, mode="t2v")
    job = store.create(spec, title="refmod", argv=[], display="")
    # What ``submit`` would have persisted for a non-render subcommand: the body
    # after the engine name starts with ``refmod``.
    store.update_plan(
        job["id"],
        argv=["tela.exe", "refmod", "--ref", "a.png"],
        display="tela.exe refmod --ref a.png",
    )
    runner._run_one(job["id"])

    spawned = captured["argv"]
    assert spawned[:3] == [sys.executable, str(fake_engine), "refmod"], spawned
    assert "--preview" not in spawned, spawned


def _refmod_context(models_root: Path):
    from app.validate import ValidationContext

    return ValidationContext(
        models={"root": str(models_root), "roles": {}},
        capabilities={"subcommands": ["refmod"], "flags": []},
    )


def test_refmod_submit_builds_refmod_argv_and_collects_safetensors(
    tmp_path: Path, fake_engine: Path
) -> None:
    """A RefMod build is a ``refmod`` job writing into ``<model root>/refmods``.

    The fake engine writes whatever ``-o`` names, so this covers the whole path:
    spec -> validation -> argv -> target file -> artifact collection.
    """
    models_root = tmp_path / "models"
    (models_root / "refmods").mkdir(parents=True)
    image = tmp_path / "ref.png"
    image.write_bytes(b"png")
    runner, store, _events, _out = _runner(
        tmp_path,
        fake_engine,
        models_dir=models_root,
        validation_context=_refmod_context(models_root),
    )
    spec = {
        "mode": "refmod",
        "refs": [{"kind": "image", "path": str(image)}],
        "refmod": {
            "outName": "hero",
            "concept": "character",
            "description": "hero",
            "retention": 0.7,
            "frames": 5,
            "dtype": "f16",
        },
    }
    job = runner.submit(spec, title="hero")
    argv = job["argv"]
    assert argv[1] == "refmod", argv
    assert argv[argv.index("-o") + 1] == str(models_root / "refmods" / "hero.safetensors")
    assert "--prompt" not in argv
    assert argv[argv.index("--dtype") + 1] == "f16"

    finished = _wait(store, job["id"])
    assert finished["status"] == "succeeded", finished
    target = models_root / "refmods" / "hero.safetensors"
    assert target.is_file()
    assert any(item["path"] == str(target) and item["kind"] == "file" for item in finished["artifacts"])


def test_refmod_existing_target_is_refused_before_queueing(
    tmp_path: Path, fake_engine: Path
) -> None:
    from app.jobs import JobError

    models_root = tmp_path / "models"
    (models_root / "refmods").mkdir(parents=True)
    (models_root / "refmods" / "hero.safetensors").write_bytes(b"old")
    image = tmp_path / "ref.png"
    image.write_bytes(b"png")
    runner, store, _events, _out = _runner(
        tmp_path,
        fake_engine,
        models_dir=models_root,
        validation_context=_refmod_context(models_root),
    )
    spec = {
        "mode": "refmod",
        "refs": [{"kind": "image", "path": str(image)}],
        "refmod": {"outName": "hero"},
    }
    with pytest.raises(JobError) as excinfo:
        runner.submit(spec)
    assert excinfo.value.code == "JOB_SPEC_BLOCKED"
    assert "同名" in excinfo.value.detail
    assert store.list() == []

    # The render case is covered above; keep the helper's contract pinned too.
    assert runner._preview_body(["render", "--ref", "a.png"]) == ["render", "--ref", "a.png"]
    assert runner._preview_body(["refmod", "--ref", "a.png"]) == ["refmod", "--ref", "a.png"]


def _upscale_runner_context():
    from app.validate import ValidationContext

    return ValidationContext(
        engine_version="0.6.1",
        capabilities={
            "version": "0.6.1",
            "flags": ["--seed", "--crf", "--pix-fmt", "--metadata", "--name", "--upscaler"],
            "upscaler": True,
        },
    )


def test_upscale_submit_builds_upscale_argv_and_collects_artifact(
    tmp_path: Path, fake_engine: Path
) -> None:
    source = tmp_path / "src.png"
    source.write_bytes(b"png")
    model = tmp_path / "models" / "upscale_models" / "up.safetensors"
    model.parent.mkdir(parents=True)
    model.write_bytes(b"w")
    runner, store, _events, _out = _runner(
        tmp_path,
        fake_engine,
        validation_context=_upscale_runner_context(),
    )
    spec = {
        "mode": "upscale",
        "upscale": {"source": str(source), "model": str(model), "scale": 2},
        "output": {"dir": str(tmp_path / "out"), "name": "src-up.png"},
    }
    job = runner.submit(spec, title="超分 · src.png")
    argv = job["argv"]
    assert argv[1] == "render", argv
    assert argv[argv.index("-i") + 1] == str(source)
    assert argv[argv.index("--upscaler") + 1] == f"{model}:x2"
    assert "--checkpoint" not in argv
    assert "--prompt" not in argv
    assert "--frames" not in argv
    finished = _wait(store, job["id"])
    assert finished["status"] == "succeeded", finished
    assert any(item["path"].endswith("src-up.png") for item in finished["artifacts"])


def test_upscale_job_does_not_append_preview_args(
    tmp_path: Path, fake_engine: Path, monkeypatch
) -> None:
    import subprocess as sp

    captured: dict = {}
    real_popen = sp.Popen

    def spy(argv, **kwargs):
        captured.setdefault("argv", list(argv))
        return real_popen(argv, **kwargs)

    monkeypatch.setattr(sp, "Popen", spy)

    source = tmp_path / "src.png"
    source.write_bytes(b"png")
    model = tmp_path / "models" / "upscale_models" / "up.safetensors"
    model.parent.mkdir(parents=True)
    model.write_bytes(b"w")
    runner, store, _events, out_dir = _runner(
        tmp_path,
        fake_engine,
        validation_context=_upscale_runner_context(),
        preview_args=["--preview", "on"],
        preview_meta={"source": "linear", "transport": "ansi", "fps": 0},
    )
    job = runner.submit(
        {
            "mode": "upscale",
            "upscale": {"source": str(source), "model": str(model), "scale": 2},
            "output": {"dir": str(out_dir), "name": "src-up.png"},
        }
    )
    finished = _wait(store, job["id"])
    assert finished["status"] == "succeeded", finished
    spawned = captured["argv"]
    assert "--preview" not in spawned, spawned
    assert "--upscaler" in spawned, spawned
