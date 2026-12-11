"""Serial render queue: one process at a time, cancellable, fully logged.

Windows specifics that matter here:

* the child is started with ``CREATE_NO_WINDOW`` so a windowed build never
  flashes a console;
* it is placed in a Job Object, so cancelling kills the whole process tree
  (tela may spawn helpers) instead of just the parent;
* if the Job Object cannot be created we fall back to ``taskkill /T /F``.

Progress is only reported when :mod:`app.jobprobe` can read an explicit step,
frame or percentage token. Otherwise the job shows elapsed time only.
"""

from __future__ import annotations

import ctypes
import calendar
import logging
import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import notify as notify_module
from . import nvsmi
from . import pathalias
from . import power
from .command import build_args, default_output_path, format_command_line
from .diagnose import diagnose, engine_missing, engine_unavailable
from .events import EventBus
from .jobs import JobError, JobStore
from .jobprobe import classify_line, parse_progress, stage_of
from .spec import prepare_spec
from .util import now_iso
from .validate import ValidationContext, summarize, validate_spec

log = logging.getLogger(__name__)

CREATE_NO_WINDOW = 0x08000000
LOG_FLUSH_INTERVAL = 0.1
LOG_BATCH_MAX = 40
PROGRESS_MIN_INTERVAL = 0.25
# A stage without a step counter is re-published at most this often so the
# elapsed timer keeps ticking through long encodes without spamming SSE.
PHASE_HEARTBEAT_S = 5.0
CANCEL_GRACE_S = 3.0
TASKKILL_GRACE_S = 2.0
ARTIFACT_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".png", ".jpg", ".jpeg", ".webp", ".wav", ".flac"}

# The live HUD is an ANSI redraw stream. Control codes are never useful in
# ``run.log`` or the SSE log panel, and the animated frames would flood both.
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_OSC_RE = re.compile(r"\x1b\][^\x07]*(?:\x07|\x1b\\)")
_HUD_BLOCK_RE = re.compile(r"[\u2580-\u259f]")


def _clean_output_line(raw: str) -> str:
    """Strip terminal control codes from one tela output chunk."""
    return _OSC_RE.sub("", _ANSI_RE.sub("", raw)).strip()


def _is_hud_frame(line: str) -> bool:
    """Whether a cleaned line is part of the animated preview HUD."""
    return bool(_HUD_BLOCK_RE.search(line))


class _JobObject:
    """Thin wrapper over a Windows Job Object; a no-op elsewhere."""

    def __init__(self) -> None:
        self._handle: Any = None
        if sys.platform != "win32":
            return
        try:
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.CreateJobObjectW(None, None)
            if handle:
                self._handle = handle
                self._kernel32 = kernel32
        except Exception:  # pragma: no cover - defensive
            self._handle = None

    @property
    def available(self) -> bool:
        return self._handle is not None

    def assign(self, pid: int) -> bool:
        if not self._handle:
            return False
        try:
            # PROCESS_SET_QUOTA | PROCESS_TERMINATE
            process = self._kernel32.OpenProcess(0x0100 | 0x0001, False, int(pid))
            if not process:
                return False
            try:
                return bool(self._kernel32.AssignProcessToJobObject(self._handle, process))
            finally:
                self._kernel32.CloseHandle(process)
        except Exception:  # pragma: no cover - defensive
            return False

    def terminate(self) -> bool:
        if not self._handle:
            return False
        try:
            return bool(self._kernel32.TerminateJobObject(self._handle, 1))
        except Exception:  # pragma: no cover - defensive
            return False

    def close(self) -> None:
        if not self._handle:
            return
        try:
            self._kernel32.CloseHandle(self._handle)
        except Exception:  # pragma: no cover - defensive
            pass
        finally:
            self._handle = None


def _taskkill(pid: int) -> None:
    if sys.platform != "win32":
        return
    try:
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(pid)],
            creationflags=CREATE_NO_WINDOW,
            capture_output=True,
            timeout=TASKKILL_GRACE_S + 3,
        )
    except (OSError, subprocess.SubprocessError):
        pass


class JobRunner:
    """Runs one render at a time from a FIFO of queued jobs."""

    def __init__(
        self,
        *,
        store: JobStore,
        bus: EventBus,
        engine_provider: Callable[[], dict[str, Any] | None],
        env_provider: Callable[[], dict[str, str]] | None = None,
        output_dir_provider: Callable[[], Path] | None = None,
        alias_root_provider: Callable[[], Path | None] | None = None,
        validation_context_provider: Callable[[], ValidationContext] | None = None,
        prevent_sleep_provider: Callable[[], bool] | None = None,
        notify_provider: Callable[[], bool] | None = None,
        notifier: Callable[..., bool] | None = None,
        taskbar: Any | None = None,
    ) -> None:
        self.store = store
        self.bus = bus
        self._engine_provider = engine_provider
        self._env_provider = env_provider or (lambda: {})
        self._output_dir_provider = output_dir_provider or (lambda: Path.cwd())
        self._alias_root_provider = alias_root_provider
        self._alias_pruned = False
        self._validation_context_provider = validation_context_provider
        self._prevent_sleep_provider = prevent_sleep_provider or (lambda: False)
        self._notify_provider = notify_provider or (lambda: False)
        self._notifier = notifier or (lambda *_args, **_kwargs: False)
        # Optional ``taskbar.TaskbarProgress``-shaped object (start/update/finish);
        # every call is best-effort and must never disturb the render.
        self._taskbar = taskbar
        self._taskbar_error = False

        self._queue: queue.Queue[str | None] = queue.Queue()
        # Per-job failure policy ("continue" | "stop"). ``stop`` is opt-in from the
        # batch dialog; per-job (not per-batch) so one batch's failure can never
        # cancel a render the user started by hand (``stop`` jobs interleaved with
        # manual ones are cancelled selectively, not as a contiguous tail).
        self._policies: dict[str, str] = {}
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._process: subprocess.Popen[str] | None = None
        self._job_object: _JobObject | None = None
        self._current: str | None = None
        self._cancel_requested = threading.Event()
        self._stopping = False
        # Owned by the worker thread. ``SetThreadExecutionState`` is thread
        # scoped, so acquire and release must happen on that same thread.
        self._sleep_guard: power.SleepGuard | None = None

    # -- lifecycle -------------------------------------------------------
    def start(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stopping = False
            self._thread = threading.Thread(target=self._worker, name="job-runner", daemon=True)
            self._thread.start()

    def shutdown(self, *, timeout: float = 10.0) -> None:
        self._stopping = True
        job_id = self._current
        if job_id:
            try:
                self.cancel(job_id)
            except JobError:
                pass
        self._queue.put(None)
        thread = self._thread
        if thread:
            thread.join(timeout=timeout)

    # -- public operations -----------------------------------------------
    FAILURE_POLICIES = frozenset({"continue", "stop"})

    def submit(
        self,
        spec: dict[str, Any],
        *,
        title: str = "",
        extra_args: list[str] | None = None,
        failure_policy: str = "continue",
    ) -> dict[str, Any]:
        if failure_policy not in self.FAILURE_POLICIES:
            raise JobError(f"未知的失败策略：{failure_policy}", "JOB_POLICY_INVALID")
        prepared, _notices = prepare_spec(spec)
        self._assert_runnable(prepared)

        output_path = default_output_path(prepared)
        # The engine names the file itself when ``output.dir`` is empty, so this
        # is only used to know where an aliased render has to be moved *to*.
        destination = default_output_path(prepared, fallback_dir=self._output_dir())
        job_id = self.store.create(
            prepared,
            title=title,
            argv=[],
            display="",
            output_path=output_path,
        )["id"]
        # Register the policy *before* the job becomes visible as queued, so a
        # concurrent ``_fail_batch`` cannot skip a freshly created job and let it
        # run after the batch was supposed to stop.
        self._policies[job_id] = failure_policy
        # Recompute the argv with the real job asset paths, then persist it.
        root = self.store.job_dir(job_id)
        prompt_path = str(root / "assets" / "prompt.txt")
        negative_path = str(root / "assets" / "prompt-neg.txt")
        try:
            aliases = None
            if pathalias.needed(prepared, destination):
                aliases = pathalias.plan(
                    prepared,
                    job_id=job_id,
                    destination=destination,
                    root=self._alias_root(),
                )
        except pathalias.AliasError as exc:
            # The record already exists; leaving it queued would strand a job
            # that can never run.
            self._policies.pop(job_id, None)
            try:
                self.store.delete(job_id)
            except JobError:  # pragma: no cover - record was just created
                pass
            raise JobError(f"无法准备中文路径的临时别名：{exc}", "JOB_ALIAS_FAILED") from exc
        runtime_spec = aliases.spec if aliases else prepared
        run_output = aliases.output if aliases else output_path
        argv = ["tela.exe", *build_args(
            runtime_spec,
            prompt_path=prompt_path,
            negative_path=negative_path,
            output_path=run_output,
        )]
        if extra_args:
            argv.extend(extra_args)
        # ``display`` stays honest: it is the command the user could paste into a
        # terminal, so it keeps the real paths even when the engine runs against
        # the ASCII stand-ins.
        shown = ["tela.exe", *build_args(
            prepared,
            prompt_path=prompt_path,
            negative_path=negative_path,
            output_path=output_path,
        )]
        if extra_args:
            shown.extend(extra_args)
        job = self.store.update_plan(
            job_id,
            argv=argv,
            display=format_command_line(shown),
            aliases=aliases.record if aliases else None,
        )
        self.bus.publish(
            "job.created",
            {"jobId": job_id, "status": "queued", "mode": job["mode"], "createdAt": job["createdAt"]},
        )
        self.start()
        self._queue.put(job_id)
        return job

    def _fail_batch(self) -> None:
        """Cancel every still-queued job that is also under the ``stop`` policy."""
        for item in self.store.list("queued", 500):
            if self._policies.get(item["id"], "continue") != "stop":
                continue
            try:
                cancelled = self.store.cancel(item["id"])
            except JobError:
                continue
            self._cleanup_alias(item["id"])
            self.bus.publish("job.cancelled", {"jobId": item["id"], "durationS": cancelled.get("durationS")})

    def cancel(self, job_id: str) -> dict[str, Any]:
        job = self.store.get(job_id)
        if job["status"] == "queued":
            cancelled = self.store.cancel(job_id)
            # It never ran, so nothing else will release its ASCII workspace.
            self._cleanup_alias(job_id)
            self.bus.publish("job.cancelled", {"jobId": job_id, "durationS": cancelled.get("durationS")})
            return cancelled
        if job["status"] != "running":
            raise JobError("任务已结束，无法取消", "JOB_NOT_CANCELLABLE")

        self._cancel_requested.set()
        process = self._process
        job_object = self._job_object
        pid = job.get("pid") or (process.pid if process else None)

        killed = False
        if job_object is not None and job_object.available:
            killed = job_object.terminate()
        if not killed and process is not None:
            try:
                process.terminate()
                killed = True
            except OSError:
                killed = False
        if not killed and pid:
            _taskkill(int(pid))
            killed = True

        if process is not None:
            try:
                process.wait(timeout=CANCEL_GRACE_S)
            except subprocess.TimeoutExpired:
                if pid:
                    _taskkill(int(pid))
                try:
                    process.wait(timeout=TASKKILL_GRACE_S)
                except subprocess.TimeoutExpired:
                    log.warning("job %s did not exit after taskkill", job_id)
        log.info("cancel requested for job %s (killed=%s)", job_id, killed)
        return self.store.get(job_id)

    def retry(self, job_id: str) -> dict[str, Any]:
        original = self.store.get(job_id)
        spec = original.get("spec") or {}
        if not isinstance(spec, dict) or not spec:
            raise JobError("原任务没有可复用的 Spec", "JOB_SPEC_MISSING")
        return self.submit(spec, title=original.get("title") or "")

    def active_job_id(self) -> str | None:
        return self._current

    # -- internals --------------------------------------------------------
    def _prevent_sleep_enabled(self) -> bool:
        try:
            return bool(self._prevent_sleep_provider())
        except Exception:  # pragma: no cover - local settings read, stay safe
            log.warning("preventSleep setting could not be read; continuing without it", exc_info=True)
            return False

    def _notify_enabled(self) -> bool:
        try:
            return bool(self._notify_provider())
        except Exception:  # pragma: no cover - local settings read, stay safe
            log.warning("notify setting could not be read; continuing without it", exc_info=True)
            return False

    def _notify_terminal(
        self, job_id: str, status: str, error: dict[str, Any] | None = None
    ) -> None:
        """Best-effort system notification; a failure must never fail the job."""
        if not self._notify_enabled():
            return
        try:
            job = self.store.get(job_id)
            title, body, is_error = notify_module.job_message(
                status,
                str(job.get("title") or ""),
                job.get("durationS"),
                str((error or {}).get("message") or ""),
            )
            self._notifier(title, body, error=is_error)
        except Exception:  # pragma: no cover - notifier is native / best effort
            log.debug("system notification failed", exc_info=True)

    # -- ascii path aliases -------------------------------------------------
    def _output_dir(self) -> Path | None:
        """Settings output directory, or ``None`` when it cannot be read."""
        try:
            return self._output_dir_provider()
        except Exception:  # pragma: no cover - local settings read, stay safe
            log.warning("output directory setting could not be read", exc_info=True)
            return None

    def _alias_root(self) -> Path | None:
        """A writable directory whose absolute path is pure ASCII, if any."""
        if self._alias_root_provider is not None:
            root = self._alias_root_provider()
            if root is None:
                return None
            try:
                Path(root).mkdir(parents=True, exist_ok=True)
            except OSError:
                return None
            return Path(root)
        root = pathalias.scratch_root()
        if root is not None and not self._alias_pruned:
            # One sweep per process: a hard kill leaves workspaces behind, and
            # the job records they belonged to are gone.
            self._alias_pruned = True
            try:
                pathalias.prune(root, self.store.exists)
            except Exception:  # pragma: no cover - best effort
                log.debug("ascii alias prune failed", exc_info=True)
        return root

    def _cleanup_alias(self, job_id: str) -> None:
        """Drop the job's ASCII workspace unless its only artefact lives there."""
        try:
            job = self.store.get(job_id)
        except JobError:
            return
        record = job.get("aliases")
        if not record:
            return
        root = str(record.get("root") or "")
        for item in job.get("artifacts") or []:
            if root and str(item.get("path") or "").startswith(root):
                # The move to the real destination failed; this is now the only
                # copy of the render, so keep the workspace instead of deleting.
                return
        pathalias.cleanup(record, job_id)

    # -- taskbar progress --------------------------------------------------
    def _taskbar_start(self) -> None:
        if self._taskbar is None:
            return
        try:
            self._taskbar.start()
        except Exception:  # pragma: no cover - shell/COM dependent
            log.debug("taskbar start failed", exc_info=True)

    def _taskbar_update(self, pct: float | None) -> None:
        if self._taskbar is None:
            return
        try:
            self._taskbar.update(pct)
        except Exception:  # pragma: no cover - shell/COM dependent
            log.debug("taskbar update failed", exc_info=True)

    def _taskbar_finish(self) -> None:
        if self._taskbar is None:
            return
        try:
            self._taskbar.finish(error=self._taskbar_error)
        except Exception:  # pragma: no cover - shell/COM dependent
            log.debug("taskbar finish failed", exc_info=True)

    def _assert_runnable(self, spec: dict[str, Any]) -> None:
        if self._validation_context_provider is None:
            return
        try:
            context = self._validation_context_provider()
        except Exception as exc:
            # Fail closed: if we cannot build the validation context we must not
            # pretend the spec is runnable. Silently skipping the gate once hid a
            # mis-wired provider and let a blocked spec through.
            log.warning("validation context unavailable, refusing to enqueue: %s", exc)
            raise JobError(
                "无法完成运行前校验",
                "JOB_VALIDATION_UNAVAILABLE",
                str(exc),
            ) from exc
        issues = validate_spec(spec, context)
        summary = summarize(issues)
        if summary["block"]:
            blockers = [issue for issue in issues if issue.get("level") == "block"]
            detail = "；".join(f"{item['code']}: {item['message']}" for item in blockers[:3])
            raise JobError("校验未通过，无法开始生成", "JOB_SPEC_BLOCKED", detail)

    def _worker(self) -> None:
        while True:
            try:
                job_id = self._queue.get(timeout=0.5)
            except queue.Empty:
                if self._stopping:
                    return
                continue
            if job_id is None:
                return
            try:
                self._run_one(job_id)
            except Exception:  # pragma: no cover - defensive
                log.exception("job %s crashed the worker", job_id)
                self._taskbar_error = True
                try:
                    self.store.finish(
                        job_id,
                        "failed",
                        exit_code=None,
                        error={
                            "code": "JOB_INTERNAL",
                            "message": "任务执行过程异常",
                            "detail": "",
                            "hint": "查看应用日志后重试。",
                        },
                    )
                except JobError:
                    pass
                self._notify_terminal(job_id, "failed", {"message": "任务执行过程异常"})
            finally:
                self._taskbar_finish()
                self._current = None
                self._process = None
                if self._sleep_guard is not None:
                    self._sleep_guard.release()
                    self._sleep_guard = None
                if self._job_object is not None:
                    self._job_object.close()
                    self._job_object = None
                # Runs on every terminal path (succeeded, failed, cancelled) and
                # keeps the workspace when the render could not be moved out.
                self._cleanup_alias(job_id)
                policy = self._policies.pop(job_id, "continue")
                try:
                    status = self.store.get(job_id)["status"]
                except JobError:
                    status = ""
                if status == "failed" and policy == "stop":
                    self._fail_batch()

    def _run_one(self, job_id: str) -> None:
        # The id can still be sitting in the queue after its record was already
        # finished — a batch under the ``stop`` policy cancels the remaining jobs
        # by status, without draining them. Re-checking here is what keeps a
        # cancelled job from spawning an actual tela render.
        try:
            queued = self.store.get(job_id)
        except JobError:
            return
        if queued.get("status") != "queued":
            return

        self._cancel_requested = threading.Event()
        self._current = job_id
        self._taskbar_error = False
        self._taskbar_start()

        # Record a phase right away so the queue can show "运行中 · 加载/编码"
        # instead of "进度未知" during the long stretch before tela prints a
        # step counter (weights load + prompt encode dominate small renders).
        self.store.set_progress(job_id, phase="starting", step=None, total=None, pct=None)
        self.bus.publish(
            "job.progress",
            {"jobId": job_id, "phase": "starting", "step": None, "total": None, "pct": None, "activityAt": now_iso()},
        )

        engine = self._engine_provider()
        if not engine or not engine.get("exePath"):
            self._fail(job_id, engine_missing())
            return

        job = self.store.get(job_id)
        # The stored argv starts with the *display* engine name ("tela.exe"), so
        # drop the first token and run it through the configured executable. A
        # fake engine in tests swaps in its own interpreter + script prefix.
        stored_argv = list(job.get("argv") or [])
        body = stored_argv[1:] if stored_argv else []
        argv = [str(engine.get("exePath")), *list(engine.get("prefixArgs") or []), *body]
        # Force the HUD on: with a pipe (no TTY) ``auto`` prints no progress at
        # all, while ``on`` yields ``step n/m`` frames that jobprobe can read.
        # runner.handle_line strips the ANSI/block frames before logging.
        argv.extend(engine.get("previewArgs") or [])
        if engine.get("extraArgs"):
            argv.extend(engine["extraArgs"])

        env = os.environ.copy()
        env.update({str(key): str(value) for key, value in (self._env_provider() or {}).items()})
        # tela 0.5.19 decodes nvidia-smi's output as UTF-8 while nvidia-smi
        # prints in the ANSI code page; a non-ASCII GPU process path then makes
        # the preflight abort with Win32 1113. The shim re-encodes it. Engines
        # without the UTF-8 manifest get nothing, so their env is unchanged.
        env.update(nvsmi.shim_env(engine))

        # The setting is read per job, so toggling it takes effect on the next
        # render. ``SetThreadExecutionState`` is thread scoped and this worker
        # thread releases the same state in its cleanup block.
        self._sleep_guard = power.SleepGuard(self._prevent_sleep_enabled())
        self._sleep_guard.acquire()

        creationflags = CREATE_NO_WINDOW if sys.platform == "win32" else 0
        try:
            process = subprocess.Popen(
                argv,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=creationflags,
                env=env,
                cwd=str(self.store.job_dir(job_id)),
            )
        except FileNotFoundError:
            self._fail(job_id, engine_missing())
            return
        except OSError as exc:
            self._fail(job_id, engine_unavailable(str(exc)))
            return

        self._process = process
        job_object = _JobObject()
        if job_object.available:
            job_object.assign(process.pid)
            self._job_object = job_object

        self.store.mark_started(job_id, pid=process.pid, engine_version=engine.get("version"))
        self.bus.publish(
            "job.started",
            {
                "jobId": job_id,
                "startedAt": self.store.get(job_id)["startedAt"],
                "engineVersion": engine.get("version"),
                "pid": process.pid,
            },
        )

        tail: list[str] = []
        pending: list[dict[str, Any]] = []
        last_flush = time.time()
        last_pct: float | None = None
        last_progress_at = 0.0
        # Phase changes are cheap and rare; only emit when the phase really
        # changes so the SSE stream is not flooded by load-counter ticks.
        current_phase = "starting"
        last_phase_at = 0.0

        def flush(force: bool = False) -> None:
            nonlocal pending, last_flush
            if not pending:
                return
            now = time.time()
            if not force and now - last_flush < LOG_FLUSH_INTERVAL:
                return
            for record in pending:
                self.bus.publish("job.log", {"jobId": job_id, **record})
            pending = []
            last_flush = now

        assert process.stdout is not None

        def publish_progress(phase: str, step: int | None, total: int | None, pct: float | None) -> None:
            self.store.set_progress(job_id, phase=phase, step=step, total=total, pct=pct)
            snapshot = self.store.get(job_id).get("progress") or {}
            self.bus.publish(
                "job.progress",
                {
                    "jobId": job_id,
                    "phase": phase,
                    "step": step,
                    "total": total,
                    "pct": pct,
                    "activityAt": snapshot.get("activityAt"),
                },
            )
            self._taskbar_update(pct)

        def handle_line(line: str) -> None:
            nonlocal last_pct, last_progress_at, current_phase, last_phase_at
            progress = parse_progress(line)
            if progress:
                now = time.time()
                pct = progress.get("pct")
                phase = str(progress.get("phase") or "running")
                big_step = pct is None or last_pct is None or abs(pct - last_pct) >= 1.0
                if big_step and now - last_progress_at >= PROGRESS_MIN_INTERVAL:
                    last_progress_at = now
                    last_pct = pct
                    current_phase = phase
                    publish_progress(phase, progress.get("step"), progress.get("total"), pct)
            else:
                # No step/percentage token: still report the stage tela is in
                # (loading / encode / decode / save) so elapsed-time mode has a
                # label. Percentages stay untouched.
                phase = stage_of(line)
                now = time.time()
                if phase and (phase != current_phase or now - last_phase_at >= PHASE_HEARTBEAT_S):
                    # After sampling started, never move the phase back to
                    # "loading" just because a log line mentions it.
                    if not (phase == "loading" and last_pct is not None):
                        current_phase = phase
                        last_phase_at = now
                        publish_progress(phase, None, None, None)

            # HUD frames are the only output with block-drawing glyphs. They
            # carry progress (handled above) but must not enter the log stream.
            if _is_hud_frame(line):
                return

            level = classify_line(line)
            seq = self.store.append_log(job_id, "stdout", level, line)
            pending.append({"seq": seq, "stream": "stdout", "level": level, "line": line})
            if len(pending) >= LOG_BATCH_MAX:
                flush(force=True)
            else:
                flush()
            tail.append(line)
            if len(tail) > 200:
                del tail[:100]

        for raw in process.stdout:
            # The HUD redraws with CR instead of LF, so split on both to keep
            # progress lines from being glued together.
            for chunk in raw.split("\r"):
                cleaned = _clean_output_line(chunk)
                if cleaned:
                    handle_line(cleaned)

        flush(force=True)
        try:
            exit_code = process.wait(timeout=10)
        except subprocess.TimeoutExpired:  # pragma: no cover - defensive
            exit_code = process.wait(timeout=30)

        cancelled = self._cancel_requested.is_set()
        if cancelled:
            finished = self.store.finish(job_id, "cancelled", exit_code=exit_code)
            self.bus.publish("job.cancelled", {"jobId": job_id, "durationS": finished.get("durationS")})
            self._notify_terminal(job_id, "cancelled")
            return

        if exit_code == 0:
            # A render that ran against ASCII stand-ins lives in the job's
            # workspace; put it where the user asked for it before indexing.
            _final, leftover = pathalias.finalize(job.get("aliases"))
            artifacts = self._collect_artifacts(job, extra=[leftover] if leftover else None)
            finished = self.store.finish(job_id, "succeeded", exit_code=exit_code, artifacts=artifacts)
            self.bus.publish(
                "job.finished",
                {
                    "jobId": job_id,
                    "status": "succeeded",
                    "durationS": finished.get("durationS"),
                    "artifacts": artifacts,
                },
            )
            self._notify_terminal(job_id, "succeeded")
            return

        error = diagnose(exit_code, "\n".join(tail), engine.get("version"))
        finished = self.store.finish(job_id, "failed", exit_code=exit_code, error=error)
        self._taskbar_error = True
        self.bus.publish(
            "job.failed",
            {
                "jobId": job_id,
                "error": error,
                "durationS": finished.get("durationS"),
                "exitCode": exit_code,
            },
        )
        self._notify_terminal(job_id, "failed", error)

    def _fail(self, job_id: str, error: dict[str, Any]) -> None:
        finished = self.store.finish(job_id, "failed", exit_code=None, error=error)
        self._taskbar_error = True
        self.bus.publish(
            "job.failed",
            {"jobId": job_id, "error": error, "durationS": finished.get("durationS"), "exitCode": None},
        )
        self._notify_terminal(job_id, "failed", error)

    def _collect_artifacts(
        self, job: dict[str, Any], *, extra: list[Path] | None = None
    ) -> list[dict[str, Any]]:
        """Only pick files the job could plausibly have produced."""
        output_path = str(job.get("outputPath") or "").strip()
        candidates: list[Path] = list(extra or [])
        if output_path:
            exact = Path(output_path)
            if exact.is_file():
                candidates.append(exact)
            else:
                parent = exact.parent
                if parent.is_dir():
                    candidates.extend(_recent_files(parent))
        if not candidates:
            directory = self._output_dir_provider()
            if directory is not None and Path(directory).is_dir():
                candidates.extend(_recent_files(Path(directory)))

        started = _parse_iso(job.get("startedAt")) or _parse_iso(job.get("createdAt")) or 0.0
        seen: set[str] = set()
        artifacts: list[dict[str, Any]] = []
        for path in candidates:
            try:
                resolved = str(path.resolve())
            except OSError:
                continue
            if resolved in seen or path.suffix.lower() not in ARTIFACT_EXTS:
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            # ``startedAt`` is truncated to whole seconds and the filesystem
            # timestamp granularity differs between Volumes, so a sibling file
            # written in the same second can look older. Keep a generous
            # tolerance; the *candidate set* is already scoped to this job's
            # declared output path.
            if started and stat.st_mtime + 10.0 < started:
                continue
            seen.add(resolved)
            artifacts.append(
                {
                    "path": resolved,
                    "sizeBytes": stat.st_size,
                    "kind": "video" if path.suffix.lower() in {".mp4", ".mov", ".mkv", ".webm"} else "image",
                }
            )
        artifacts.sort(key=lambda item: item["sizeBytes"], reverse=True)
        return artifacts[:8]


def _recent_files(directory: Path, limit: int = 40) -> list[Path]:
    try:
        entries = [item for item in directory.iterdir() if item.is_file()]
    except OSError:
        return []
    entries.sort(key=lambda item: item.stat().st_mtime if item.exists() else 0.0, reverse=True)
    return entries[:limit]


def _parse_iso(value: Any) -> float | None:
    """Parse ``...Z`` into a real UTC epoch (``mktime`` would assume local time)."""
    text = str(value or "")
    if not text:
        return None
    try:
        return float(calendar.timegm(time.strptime(text, "%Y-%m-%dT%H:%M:%SZ")))
    except (ValueError, OverflowError):
        return None
