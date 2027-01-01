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
from .command import (
    build_args,
    build_refmod_args,
    build_replay_args,
    build_storyboard_args,
    build_upscale_args,
    default_output_path,
    format_command_line,
    storyboard_payload,
)
from .diagnose import diagnose, engine_missing, engine_unavailable
from .events import EventBus
from .jobs import JobError, JobStore
from .jobprobe import classify_line, normalize_selflift_progress, parse_progress, stage_of
from .preview import KittyPreviewDecoder, PreviewDecoder, strip_apc
from .refmods import target_path as refmod_target_path
from .spec import prepare_spec
from .util import atomic_write_json, now_iso
from .validate import (
    ValidationContext,
    dedupe_issues,
    notices_for_mode,
    summarize,
    validate_spec,
)
from .winjob import JobObject as _JobObject

log = logging.getLogger(__name__)

CREATE_NO_WINDOW = 0x08000000
LOG_FLUSH_INTERVAL = 0.1
LOG_BATCH_MAX = 40
PROGRESS_MIN_INTERVAL = 0.25
# The preview is a ~4 fps video: the engine redraws its HUD (and animates the
# TAEH3 keyframes) every ~220 ms, and the card follows that cadence. The only
# thing that must not happen is mixing transports inside the stream.
PREVIEW_MIN_INTERVAL = 0.24
# When Kitty is configured the engine may need a moment before its first APC.
# Wait it out instead of flashing the much smaller ANSI half-block frames.
KITTY_GRACE_S = 2.5
# A stage without a step counter is re-published at most this often so the
# elapsed timer keeps ticking through long encodes without spamming SSE.
PHASE_HEARTBEAT_S = 5.0
CANCEL_GRACE_S = 3.0
TASKKILL_GRACE_S = 2.0
ARTIFACT_EXTS = {
    ".mp4",
    ".mov",
    ".mkv",
    ".webm",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".wav",
    ".flac",
    ".mp3",
    # A RefMod build's only product is the safetensors file.
    ".safetensors",
}

# The live HUD is an ANSI redraw stream. Control codes are never useful in
# ``run.log`` or the SSE log panel, and the animated frames would flood both.
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_OSC_RE = re.compile(r"\x1b\][^\x07]*(?:\x07|\x1b\\)")
_HUD_BLOCK_RE = re.compile(r"[\u2580-\u259f]")


def _clean_output_line(raw: str) -> str:
    """Strip terminal control codes from one tela output chunk.

    Kitty graphics (``ESC_G ... ESC\\``) are *not* CSI: without the explicit
    strip a kitty-transport render would append megabytes of base64 to
    ``run.log`` whenever the engine decides to emit an image.
    """
    return strip_apc(_OSC_RE.sub("", _ANSI_RE.sub("", raw))).strip()


def _is_hud_frame(line: str) -> bool:
    """Whether a cleaned line is part of the animated preview HUD."""
    return bool(_HUD_BLOCK_RE.search(line))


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
        models_dir_provider: Callable[[], Path] | None = None,
        alias_root_provider: Callable[[], Path | None] | None = None,
        validation_context_provider: Callable[[], ValidationContext] | None = None,
        prevent_sleep_provider: Callable[[], bool] | None = None,
        notify_provider: Callable[[], bool] | None = None,
        notifier: Callable[..., bool] | None = None,
        taskbar: Any | None = None,
        before_render_provider: Callable[[], None] | None = None,
        preview_enabled_provider: Callable[[], bool] | None = None,
        gpu_lock: threading.Lock | None = None,
    ) -> None:
        self.store = store
        self.bus = bus
        self._engine_provider = engine_provider
        self._env_provider = env_provider or (lambda: {})
        self._output_dir_provider = output_dir_provider or (lambda: Path.cwd())
        # A RefMod build writes into the model tree, which the runner only learns
        # through this provider (settings may change at runtime).
        self._models_dir_provider = models_dir_provider or (lambda: Path.cwd())
        self._alias_root_provider = alias_root_provider
        self._alias_pruned = False
        self._validation_context_provider = validation_context_provider
        self._prevent_sleep_provider = prevent_sleep_provider or (lambda: False)
        self._notify_provider = notify_provider or (lambda: False)
        self._notifier = notifier or (lambda *_args, **_kwargs: False)
        self._before_render_provider = before_render_provider or (lambda: None)
        # Sampling previews are optional: the engine always emits the HUD when
        # ``--preview on`` is present, but decoding it into PNG is wasted work
        # when the user has turned the feature off.
        self._preview_enabled_provider = preview_enabled_provider or (lambda: True)
        # Shared with AudioRunner so a tela render and an audio.cpp inference
        # never overlap on the same GPU.  A lock (not a busy flag) closes the
        # race where both workers pass an idle check at the same moment.
        self._gpu_lock = gpu_lock or threading.Lock()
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
        prepared, notices = prepare_spec(spec)
        self._assert_runnable(prepared, notices_for_mode(prepared, notices))

        is_refmod = str(prepared.get("mode") or "") == "refmod"
        if is_refmod:
            # A RefMod build's destination is the model tree, not the render
            # output directory. Resolve it up front so the job snapshot, the
            # engine argv and the post-run artifact scan all name one file.
            try:
                models_root = Path(self._models_dir_provider())
            except Exception as exc:  # noqa: BLE001 - settings provider failure
                raise JobError(
                    "无法读取模型目录", "JOB_SUBMIT_FAILED", str(exc)
                ) from exc
            target = refmod_target_path(models_root, (prepared.get("refmod") or {}).get("outName"))
            if target is None:
                raise JobError(
                    "RefMod 输出文件名不合法",
                    "JOB_SPEC_BLOCKED",
                    "请在「输出文件名」里换一个不含路径分隔符的名字。",
                )
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise JobError(
                    "无法创建 RefMod 目录", "JOB_SUBMIT_FAILED", str(exc)
                ) from exc
            if target.exists() and not bool((prepared.get("refmod") or {}).get("overwrite")):
                raise JobError(
                    "同名 RefMod 已存在",
                    "REFMOD_EXISTS",
                    str(target),
                )
            output_path = str(target)
            destination = output_path
        else:
            output_path = default_output_path(prepared)
            # The engine names the file itself when ``output.dir`` is empty, so
            # this is only used to know where an aliased render has to be moved
            # *to*.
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
            self._rollback_submit(job_id, None)
            raise JobError(f"无法准备中文路径的临时别名：{exc}", "JOB_ALIAS_FAILED") from exc
        runtime_spec = aliases.spec if aliases else prepared
        run_output = aliases.output if aliases else output_path
        is_storyboard = str(runtime_spec.get("mode") or "") == "storyboard"
        is_replay = str(runtime_spec.get("mode") or "") == "replay"
        is_upscale = str(runtime_spec.get("mode") or "") == "upscale"
        shots_path = root / "assets" / "storyboard.json"
        # Everything below runs after ``store.create`` and the alias plan. A
        # failure here must undo both, exactly like the refusal branch below:
        # the record would otherwise stay ``queued`` with no worker entry, and
        # ``pathalias.prune`` deliberately keeps workspaces whose record still
        # exists, so ``<scratch>/<job_id>`` would leak forever.
        try:
            if is_storyboard:
                engine = self._engine_provider() or {}
                engine_version = str(
                    engine.get("version")
                    or (runtime_spec.get("engine") or {}).get("version")
                    or ""
                )
                shots, shot_issues = storyboard_payload(
                    (runtime_spec.get("storyboard") or {}).get("shots"),
                    engine_version=engine_version,
                )
                blockers = [item for item in shot_issues if item.get("level") == "block"]
                if not shots or blockers:
                    detail = "；".join(
                        f"{item['code']}: {item['message']}" for item in blockers[:3]
                    )
                    # ``pathalias.plan()`` may already have created
                    # ``<scratch>/<job_id>``. The record is gone now, so the
                    # workspace has to be released here; the plan never reached
                    # ``update_plan``, hence it is passed explicitly instead of
                    # read back.
                    self._rollback_submit(job_id, aliases)
                    raise JobError(
                        "故事板没有可渲染的镜头" if not shots else "故事板有镜头未写好",
                        "STORYBOARD_EMPTY",
                        detail,
                    )
                atomic_write_json(shots_path, shots)
                argv = ["tela.exe", *build_storyboard_args(
                    runtime_spec,
                    storyboard_path=str(shots_path),
                    output_path=run_output,
                )]
            elif is_refmod:
                argv = ["tela.exe", *build_refmod_args(
                    runtime_spec,
                    output_path=run_output or output_path or "",
                )]
            elif is_replay:
                argv = ["tela.exe", *build_replay_args(
                    runtime_spec,
                    output_path=run_output or output_path,
                )]
            elif is_upscale:
                argv = ["tela.exe", *build_upscale_args(
                    runtime_spec,
                    output_path=run_output or output_path,
                )]
            else:
                argv = ["tela.exe", *build_args(
                    runtime_spec,
                    prompt_path=prompt_path,
                    negative_path=negative_path,
                    output_path=run_output,
                )]
            if extra_args:
                argv.extend(extra_args)
            # ``display`` stays honest: it is the command the user could paste
            # into a terminal, so it keeps the real paths even when the engine
            # runs against the ASCII stand-ins.
            if is_storyboard:
                shown = ["tela.exe", *build_storyboard_args(
                    prepared,
                    storyboard_path=str(shots_path),
                    output_path=output_path,
                )]
            elif is_refmod:
                shown = ["tela.exe", *build_refmod_args(
                    prepared,
                    output_path=output_path or "",
                )]
            elif is_replay:
                shown = ["tela.exe", *build_replay_args(prepared, output_path=output_path)]
            elif is_upscale:
                shown = ["tela.exe", *build_upscale_args(prepared, output_path=output_path)]
            else:
                shown = ["tela.exe", *build_args(
                    prepared,
                    prompt_path=prompt_path,
                    negative_path=negative_path,
                    output_path=output_path,
                )]
            if extra_args:
                shown.extend(extra_args)
        except JobError:
            # The refusal branch above already rolled everything back.
            raise
        except Exception as exc:
            self._rollback_submit(job_id, aliases)
            if is_storyboard:
                message = f"无法写入镜头文件：{shots_path}"
            elif is_refmod:
                message = "无法准备 RefMod 命令"
            elif is_upscale:
                message = "无法准备超分命令"
            else:
                message = "无法准备渲染命令"
            raise JobError(message, "JOB_SUBMIT_FAILED", str(exc)) from exc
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
        # "No engine" / "cannot start engine" are preflight configuration
        # errors: no render ever ran.  Surface them in the queue (or the in-app
        # toast) but do not pop a "render failed" Windows notification, which
        # is what made stale/unattended jobs look like a random failure.
        if status == "failed" and str((error or {}).get("code") or "") in {
            "JOB_ENGINE_MISSING",
            "JOB_ENGINE_UNAVAILABLE",
        }:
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

    def _rollback_submit(self, job_id: str, aliases: pathalias.AliasPlan | None) -> None:
        """Undo a submit that failed after ``store.create``.

        Drops the failure policy, the job record and the ASCII workspace the
        alias plan may already have created. The record goes first because
        ``pathalias.prune`` only collects workspaces whose job is gone.
        """
        self._policies.pop(job_id, None)
        try:
            self.store.delete(job_id)
        except JobError:  # pragma: no cover - record was just created
            pass
        # ``pathalias.plan()`` may already have created ``<scratch>/<job_id>``.
        # Its record is normally set, but fall back to the workspace path so a
        # plan that linked nothing still cannot leak its directory.
        abandoned = aliases.record if aliases else None
        if aliases is not None and not abandoned:
            abandoned = {"root": str(aliases.workspace)}
        self._cleanup_alias(job_id, abandoned)

    def _cleanup_alias(self, job_id: str, record: dict[str, Any] | None = None) -> None:
        """Drop the job's ASCII workspace unless its only artefact lives there.

        ``record`` overrides the stored ``aliases`` blob for the one path where
        the job record is already gone or was never updated (a refused submit).
        """
        try:
            job = self.store.get(job_id)
        except JobError:
            job = {}
        record = record or job.get("aliases")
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

    def _assert_runnable(self, spec: dict[str, Any], notices: list[dict[str, Any]] | None = None) -> None:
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
        # ``prepare_spec`` drops or rewrites parts of the user's spec (an off-grid
        # shot ``frames``, an unsupported shot key). The resulting spec validates
        # clean, so the only trace is its notice list; ignoring it let the engine
        # start with silently substituted values. Notices stay first because they
        # carry the ``field`` the UI focuses.
        issues = dedupe_issues([*(notices or []), *validate_spec(spec, context)])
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
                with self._gpu_lock:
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

    @staticmethod
    def _preview_body(body: list[str]) -> list[str]:
        """Hook for subcommand-specific argv shaping; body passes through today.

        Kept separate from the call site so the render-only ``previewArgs``
        decision lives next to ``_run_one`` and cannot drift into ``submit``.
        """
        return body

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

        # Local prompt-assistant VRAM must be released before tela starts.
        try:
            self._before_render_provider()
        except Exception:  # noqa: BLE001 - never block a render on cleanup
            log.warning("before-render hook failed", exc_info=True)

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
        job_spec = job.get("spec") or {}
        # The stored argv starts with the *display* engine name ("tela.exe"), so
        # drop the first token and run it through the configured executable. A
        # fake engine in tests swaps in its own interpreter + script prefix.
        stored_argv = list(job.get("argv") or [])
        body = stored_argv[1:] if stored_argv else []
        body = self._preview_body(body)
        is_upscale_job = str(job_spec.get("mode") or "") == "upscale"
        extra = (
            list(engine.get("previewArgs") or [])
            if body[:1] == ["render"] and not is_upscale_job
            else []
        )
        preview_meta = dict(engine.get("preview") or {})
        # A preview is only meaningful for a render body; ``refmod`` has no
        # ``--preview`` flag.  Reading the setting per job means toggling it
        # applies to the next render without a restart.
        try:
            preview_enabled = bool(self._preview_enabled_provider())
        except Exception:  # noqa: BLE001 - a broken setting must not block a render
            preview_enabled = False
        preview_decoder = (
            PreviewDecoder()
            if body[:1] == ["render"] and preview_enabled and not is_upscale_job
            else None
        )
        # Kitty is an *additive* transport: the engine still paints the
        # half-block rows around each image.  Keeping the ANSI decoder alive
        # costs little and means a missing/renamed TELA_PREVIEW_PROTO falls back
        # to the text preview instead of showing nothing at all.
        kitty_decoder = (
            KittyPreviewDecoder()
            if preview_decoder is not None and preview_meta.get("transport") == "kitty"
            else None
        )
        preview_source = str(preview_meta.get("source") or "auto")
        preview_transport = str(preview_meta.get("transport") or "ansi")
        preview_fps = int(preview_meta.get("fps") or 0)
        preview_seq = 0
        last_preview_step: int | None = None
        last_preview_total: int | None = None
        last_preview_at = 0.0
        # Once Kitty has produced a frame, the ANSI half-block fallback (80x46 vs
        # 512x295) must never be mixed in again: alternating sizes/sharpness at
        # 4 fps reads as flicker. Before the first APC the runner waits a short
        # grace period instead of publishing the low-resolution fallback.
        kitty_seen = False
        kitty_grace_until = 0.0
        # ``--preview`` is advertised only by the render subcommand, so a future
        # ``refmod`` body must not get it.
        argv = [str(engine.get("exePath")), *list(engine.get("prefixArgs") or []), *body, *extra]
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

        def emit_preview(*, force: bool = False, step: int | None = None, total: int | None = None) -> bool:
            """Take the newest decoded frame and persist it for the UI.

            Kitty frames win when both decoders produced one: the APC carries
            the TAEH3 image at 3-6x the resolution of the half-block fallback.
            The stream must stay on one transport: once Kitty has delivered a
            frame the ANSI fallback is skipped, and before the first APC the
            runner waits a short grace period instead of publishing the much
            smaller half-block image (the 512x295 -> 80x46 jump is the flicker).
            """
            nonlocal preview_seq, last_preview_step, last_preview_total, last_preview_at
            nonlocal kitty_seen, kitty_grace_until
            if preview_decoder is None and kitty_decoder is None:
                return False
            if step is not None:
                last_preview_step = step
            if total is not None:
                last_preview_total = total
            frame = None
            if kitty_decoder is not None and preview_source == "taeh3":
                frame = kitty_decoder.take()
                if frame is not None:
                    kitty_seen = True
                elif kitty_seen:
                    # A missing APC only means "no new Kitty frame yet"; the
                    # low-resolution half-block frame is not an acceptable
                    # substitute once the stream is already Kitty.
                    return False
                else:
                    now = time.monotonic()
                    if not kitty_grace_until:
                        kitty_grace_until = now + KITTY_GRACE_S
                    if now < kitty_grace_until:
                        return False
            if frame is None and preview_decoder is not None:
                frame = preview_decoder.take(force=force)
            if frame is None:
                return False
            last_preview_at = time.monotonic()
            preview_seq += 1
            try:
                meta = self.store.set_preview(
                    job_id,
                    png=frame.png,
                    width=frame.width,
                    height=frame.height,
                    step=last_preview_step,
                    total=last_preview_total,
                    seq=preview_seq,
                    source=preview_source,
                    transport=preview_transport,
                    fps=preview_fps,
                )
            except Exception:  # noqa: BLE001 - preview must never fail a render
                log.warning("could not store sampling preview", exc_info=True)
                return False
            self.bus.publish("job.preview", {"jobId": job_id, **meta})
            return True

        def maybe_emit_preview(*, force: bool = False) -> None:
            """Publish the newest preview frame at the engine's ~4 fps cadence.

            The card plays the engine's keyframe animation as a short video; one
            frame per sampling step turned it into a slideshow.
            """
            if preview_decoder is None and kitty_decoder is None:
                return
            if force:
                emit_preview(force=True)
                return
            if last_preview_step is None:
                return
            if time.monotonic() - last_preview_at < PREVIEW_MIN_INTERVAL:
                return
            emit_preview(force=False)

        def handle_line(line: str) -> None:
            nonlocal last_pct, last_progress_at, current_phase, last_phase_at
            nonlocal last_preview_step, last_preview_total
            nonlocal preview_source, preview_transport, preview_fps
            lowered = line.lower()
            # The engine reports a runtime downgrade in the log stream only.
            # Mirror it into the preview metadata so the UI never labels a
            # linear projection as a TAEH3 frame.
            if ("taeh3" in lowered and "linear preview" in lowered) or "disabling tae preview" in lowered:
                preview_source = "linear"
                preview_transport, preview_fps = "ansi", 0
            progress = parse_progress(line)
            if progress:
                progress = normalize_selflift_progress(progress, job_spec)
                now = time.time()
                pct = progress.get("pct")
                phase = str(progress.get("phase") or "running")
                big_step = pct is None or last_pct is None or abs(pct - last_pct) >= 1.0
                if big_step and now - last_progress_at >= PROGRESS_MIN_INTERVAL:
                    last_progress_at = now
                    last_pct = pct
                    current_phase = phase
                    publish_progress(phase, progress.get("step"), progress.get("total"), pct)
                step = progress.get("step")
                if step is not None:
                    last_preview_step = step
                    last_preview_total = progress.get("total")
                    maybe_emit_preview()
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
            # progress lines from being glued together.  Strip the trailing
            # line ending first: splitting ``"row\r\n"`` would otherwise hand
            # the preview decoder an empty chunk and flush a one-row frame.
            for chunk in raw.rstrip("\r\n").split("\r"):
                # Kitty images arrive as ESC_G blocks that must never reach the
                # log cleaner (they are base64, not CSI). ``feed`` returns the
                # chunk without them so progress/log handling stays unchanged.
                if kitty_decoder is not None:
                    chunk = kitty_decoder.feed(chunk)
                if preview_decoder is not None:
                    preview_decoder.feed(chunk)
                maybe_emit_preview()
                cleaned = _clean_output_line(chunk)
                if cleaned:
                    handle_line(cleaned)

        if preview_decoder is not None:
            preview_decoder.tick(force=True)
        emit_preview(force=True)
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

        # ``mode`` lets diagnose split the 1113 family: a storyboard render can
        # hit 0.5.18's ``--shots`` prompt-encoding bug, which has nothing to do
        # with the output directory the generic 1113 rule blames.
        error = diagnose(exit_code, "\n".join(tail), engine.get("version"), mode=job.get("mode"))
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
        exact: Path | None = Path(output_path) if output_path else None
        auto_siblings: list[tuple[int, Path]] = []
        candidates: list[Path] = list(extra or [])
        if exact is not None:
            if exact.is_file():
                candidates.append(exact)
            parent = exact.parent
            if parent.is_dir():
                # tela never overwrites an existing ``-o`` target: it picks
                # ``<stem>_00001<suffix>``, then ``_00002`` and so on. Without
                # this scan a re-run collected zero fresh artifacts and the
                # consumer (MV / director) fell back to the *previous* raw file.
                auto_siblings = _auto_increment_siblings(exact)
                candidates.extend(path for _number, path in auto_siblings)
                if not exact.is_file() and not auto_siblings:
                    # The declared name was never produced at all (not even an
                    # auto-increment): keep the old recency fallback so odd
                    # engine naming still surfaces its artifact.
                    candidates.extend(_recent_files(parent))
        if not candidates:
            directory = self._output_dir_provider()
            if directory is not None and Path(directory).is_dir():
                candidates.extend(_recent_files(Path(directory)))

        started = _parse_iso(job.get("startedAt")) or _parse_iso(job.get("createdAt")) or 0.0
        seen: set[str] = set()
        entries: list[tuple[float, dict[str, Any]]] = []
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
            suffix = path.suffix.lower()
            if suffix == ".safetensors":
                kind = "file"
            elif suffix in {".mp4", ".mov", ".mkv", ".webm"}:
                kind = "video"
            elif suffix in {".wav", ".flac", ".mp3"}:
                kind = "audio"
            else:
                kind = "image"
            entries.append(
                (
                    stat.st_mtime,
                    {
                        "path": resolved,
                        "sizeBytes": stat.st_size,
                        "kind": kind,
                    },
                )
            )

        # Within the requested output's naming family exactly one file was
        # produced by this run.  If the engine incremented, the old exact path
        # (and any earlier increments that happen to sit inside the mtime
        # tolerance) must not outrank the newest sibling as the primary artifact:
        # ``artifacts[0]`` is what queue reveal, the library and the MV /
        # director services treat as the job's product.
        primary = ""
        if exact is not None:
            family: set[str] = set()
            exact_resolved = ""
            try:
                exact_resolved = str(exact.resolve())
            except OSError:
                pass
            if exact_resolved:
                family.add(exact_resolved)
            ranked: list[tuple[float, int, str]] = []
            if exact_resolved in seen:
                stamp = next(
                    (item[0] for item in entries if item[1]["path"] == exact_resolved), 0.0
                )
                ranked.append((stamp, 0, exact_resolved))
            for number, path in auto_siblings:
                try:
                    resolved = str(path.resolve())
                except OSError:
                    continue
                family.add(resolved)
                if resolved not in seen:
                    continue
                stamp = next(
                    (item[0] for item in entries if item[1]["path"] == resolved), 0.0
                )
                ranked.append((stamp, number, resolved))
            if ranked:
                # tela writes the first free number in the sequence, so the
                # newest stamp wins; on a same-second tie the higher increment
                # is the one this run created.
                primary = max(ranked, key=lambda item: (item[0], item[1]))[2]
            if primary:
                entries = [
                    item
                    for item in entries
                    if item[1]["path"] not in family or item[1]["path"] == primary
                ]

        entries.sort(key=lambda item: item[1]["sizeBytes"], reverse=True)
        artifacts = [artifact for _mtime, artifact in entries][:8]
        if primary:
            # ``artifacts[0]`` is the job's primary product (queue reveal, the
            # library and the MV / director services all read it), so pin the
            # file this run actually wrote in front of older siblings and make
            # sure it survives the eight-item cap.
            artifacts = [item for item in artifacts if item["path"] != primary][:7]
            match = next(
                (item for item in entries if item[1]["path"] == primary), None
            )
            if match is not None:
                artifacts.insert(0, match[1])
        return artifacts


def _recent_files(directory: Path, limit: int = 40) -> list[Path]:
    try:
        entries = [item for item in directory.iterdir() if item.is_file()]
    except OSError:
        return []
    entries.sort(key=lambda item: item.stat().st_mtime if item.exists() else 0.0, reverse=True)
    return entries[:limit]


def _auto_increment_siblings(target: Path) -> list[tuple[int, Path]]:
    """Files tela would pick instead of an already-taken ``-o`` target.

    tela never overwrites: with ``shot_001.mp4`` present it writes
    ``shot_001_00001.mp4``, then ``shot_001_00002.mp4`` and so on.  Only the
    exact ``<stem>_<digits><suffix>`` family (same directory, same suffix) is
    matched, so an unrelated ``shot_001_extra.mp4`` is never treated as this
    job's product.
    """
    parent = target.parent
    pattern = re.compile(rf"^{re.escape(target.stem)}_(\d+)$")
    found: list[tuple[int, Path]] = []
    try:
        entries = list(parent.iterdir())
    except OSError:
        return found
    for entry in entries:
        if not entry.is_file() or entry.suffix.lower() != target.suffix.lower():
            continue
        match = pattern.match(entry.stem)
        if not match:
            continue
        found.append((int(match.group(1)), entry))
    found.sort(key=lambda item: item[0])
    return found


def _parse_iso(value: Any) -> float | None:
    """Parse ``...Z`` into a real UTC epoch (``mktime`` would assume local time)."""
    text = str(value or "")
    if not text:
        return None
    try:
        return float(calendar.timegm(time.strptime(text, "%Y-%m-%dT%H:%M:%SZ")))
    except (ValueError, OverflowError):
        return None
