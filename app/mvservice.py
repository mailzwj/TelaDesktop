"""MV render orchestration: one shot at a time through the existing JobRunner.

There is no blocking wait in ``JobRunner`` (its event bus is asyncio-only), so a
background thread polls ``JobStore.get()`` between submissions.  Every shot is
persisted before and after its job, which makes stop/resume and process-restart
reconciliation possible without keeping video bytes in memory.
"""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import mvmedia
from .mv import MvError, MvStore, shot_frames
from .mvspec import build_shot_spec

log = logging.getLogger(__name__)

TERMINAL_JOB_STATUSES = {"succeeded", "failed", "cancelled", "interrupted"}
POLL_INTERVAL_S = 0.4


class MvService:
    def __init__(
        self,
        *,
        store: MvStore,
        runner: Any,
        jobs: Any,
        ffmpeg_provider: Callable[[], str | None],
        ffprobe_provider: Callable[[], str | None],
        catalog_provider: Callable[[], dict[str, Any] | None] | None = None,
    ) -> None:
        self.store = store
        self.runner = runner
        self.jobs = jobs
        self._ffmpeg_provider = ffmpeg_provider
        self._ffprobe_provider = ffprobe_provider
        self._catalog_provider = catalog_provider or (lambda: None)
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._active_id = ""
        self._cancel = threading.Event()
        self._current_job_id = ""

    # -- public ---------------------------------------------------------
    def start(self, project_id: str) -> dict[str, Any]:
        with self._lock:
            if self._thread and self._thread.is_alive():
                raise MvError("已有 MV 正在生成", "MV_BUSY")
            project = self.store.load(project_id)
            self._ffmpeg()
            shots = project.get("shots") or []
            if not shots:
                raise MvError("项目没有分镜", "MV_NO_SHOTS")
            if all(
                isinstance(shot, dict) and str(shot.get("status") or "") == "succeeded"
                for shot in shots
            ):
                raise MvError("该项目已完成，如需重跑请使用重置渲染", "MV_ALREADY_DONE")
            # Fail before switching to "rendering" when the configured output
            # root cannot be created; otherwise the worker would flip the
            # project to failed without any task ever being queued.
            try:
                self.store.output_media_dir(project_id)
            except OSError as exc:
                raise MvError(
                    "无法创建 MV 输出目录，请检查输出路径设置",
                    "MV_OUTPUT_UNWRITABLE",
                    str(exc),
                ) from exc
            for shot in shots:
                if str(shot.get("status") or "") in {"queued", "rendering", "interrupted"}:
                    shot["status"] = "pending"
                    shot["jobId"] = ""
                    shot["error"] = ""
            project["status"] = "rendering"
            self.store.save(project)
            self._active_id = project_id
            self._cancel.clear()
            self._current_job_id = ""
            thread = threading.Thread(
                target=self._run,
                args=(project_id,),
                name=f"mv-{project_id}",
                daemon=True,
            )
            self._thread = thread
            thread.start()
            return self.store.load(project_id)

    def regenerate_shot(self, project_id: str, index: int, prompt: str) -> dict[str, Any]:
        """Update one shot's prompt, invalidate its video, and start a rerun."""
        text = str(prompt or "").strip()
        if not text:
            raise MvError("分镜提示词不能为空", "MV_SHOT_PROMPT_EMPTY")
        if "<Audio 1>" not in text:
            raise MvError("分镜提示词必须引用 <Audio 1>", "MV_SHOT_PROMPT_AUDIO_MISSING")
        shot_index = int(index)
        with self._lock:
            if self._thread and self._thread.is_alive():
                raise MvError("已有 MV 正在生成", "MV_BUSY")
            project = self.store.load(project_id)
            target = next(
                (
                    shot
                    for shot in project.get("shots") or []
                    if isinstance(shot, dict) and int(shot.get("index") or 0) == shot_index
                ),
                None,
            )
            if target is None:
                raise MvError(f"分镜 {shot_index} 不存在", "MV_SHOT_NOT_FOUND")
            others = [
                shot
                for shot in project.get("shots") or []
                if isinstance(shot, dict) and int(shot.get("index") or 0) != shot_index
            ]
            if any(str(shot.get("status") or "") != "succeeded" for shot in others):
                raise MvError(
                    "请先完成全部镜头，再单独重跑某一镜",
                    "MV_SHOTS_INCOMPLETE",
                )
            target["prompt"] = text
            target["status"] = "pending"
            target["jobId"] = ""
            target["rawPath"] = ""
            target["videoPath"] = ""
            target["error"] = ""
            target["attempts"] = 0
            target["startedAt"] = ""
            target["finishedAt"] = ""
            storyboard = project.get("storyboard")
            if isinstance(storyboard, dict):
                key = f"shot_{shot_index}"
                entry = storyboard.get(key)
                if isinstance(entry, dict):
                    entry["prompt"] = text
            project["status"] = "confirmed"
            project["final"] = {
                "status": "pending",
                "path": "",
                "concatPath": "",
                "videoDurationS": 0,
                "audioDurationS": 0,
                "error": "",
            }
            self.store.save(project)
        return self.start(project_id)

    def stop(self, project_id: str) -> dict[str, Any]:
        with self._lock:
            active = self._active_id == project_id and bool(
                self._thread and self._thread.is_alive()
            )
            job_id = self._current_job_id if active else ""
            if active:
                self._cancel.set()
            if job_id:
                try:
                    self.runner.cancel(job_id)
                except Exception:  # noqa: BLE001 - cancellation is best-effort
                    log.warning("could not cancel MV job %s", job_id, exc_info=True)
        project = self.store.load(project_id)
        if active:
            return project
        # Stale state from a previous process: nothing is running, mark it stopped.
        if str(project.get("status") or "") == "rendering":
            project["status"] = "stopped"
            for shot in project.get("shots") or []:
                if str(shot.get("status") or "") in {"queued", "rendering"}:
                    shot["status"] = "interrupted"
                    shot["jobId"] = ""
            project = self.store.save(project)
        return project

    def merge(self, project_id: str) -> dict[str, Any]:
        with self._lock:
            if self._thread and self._thread.is_alive():
                raise MvError("正在生成分镜，暂不能合成", "MV_BUSY")
            project = self.store.load(project_id)
            self._ensure_all_succeeded(project)
            return self._merge_project(project)

    def reconcile(self) -> int:
        """Mark projects left mid-render by a previous process as resumable."""
        changed = 0
        for item in self.store.list():
            try:
                project = self.store.load(str(item["id"]))
            except MvError:
                continue
            dirty = False
            if str(project.get("status") or "") == "rendering":
                project["status"] = "stopped"
                dirty = True
            for shot in project.get("shots") or []:
                if str(shot.get("status") or "") in {"queued", "rendering"}:
                    shot["status"] = "interrupted"
                    shot["jobId"] = ""
                    dirty = True
            if dirty:
                self.store.save(project)
                changed += 1
        return changed

    def is_running(self) -> bool:
        with self._lock:
            return bool(self._thread and self._thread.is_alive())

    # -- worker ---------------------------------------------------------
    def _run(self, project_id: str) -> None:
        error = ""
        try:
            while True:
                if self._cancel.is_set():
                    break
                project = self.store.load(project_id)
                shots = [shot for shot in project.get("shots") or [] if isinstance(shot, dict)]
                pending = [
                    shot for shot in shots if str(shot.get("status") or "") != "succeeded"
                ]
                if not pending:
                    break
                shot = pending[0]
                if str(shot.get("status") or "") in {"failed", "cancelled", "interrupted"}:
                    # A previous attempt failed; a new start/resume retries it.
                    shot["status"] = "pending"
                    shot["error"] = ""
                    shot["jobId"] = ""
                    project = self.store.save(project)
                status, detail = self._render_shot(project_id, project, shot)
                if status == "cancelled":
                    break
                if status == "failed":
                    error = detail
                    break
            project = self.store.load(project_id)
            if self._cancel.is_set():
                project["status"] = "stopped"
                self.store.save(project)
                return
            if error:
                project["status"] = "failed"
                project["final"]["status"] = "failed"
                project["final"]["error"] = error
                self.store.save(project)
                return
            self._ensure_all_succeeded(project)
            self._merge_project(project)
        except MvError as exc:
            log.warning("MV run failed: %s", exc.message, exc_info=True)
            self._fail_project(project_id, exc.message)
        except Exception as exc:  # noqa: BLE001 - never leave a project "rendering"
            log.exception("MV run crashed")
            self._fail_project(project_id, str(exc))
        finally:
            with self._lock:
                self._thread = None
                self._active_id = ""
                self._current_job_id = ""

    def _render_shot(
        self,
        project_id: str,
        project: dict[str, Any],
        shot: dict[str, Any],
    ) -> tuple[str, str]:
        index = int(shot.get("index") or 0)
        raw_dir = self.store.media_dir(project_id, "raw", f"{index:03d}")
        output_dir = self.store.output_media_dir(project_id, "shots")
        audio_dir = self.store.media_dir(project_id, "audio")
        audio_path = Path(str(shot.get("audioPath") or ""))
        if not audio_path.is_file():
            audio_path = audio_dir / f"shot_{index:03d}.wav"
            mvmedia.slice_audio(
                self._ffmpeg(),
                str((project.get("inputs") or {}).get("audioPath") or ""),
                int(shot.get("startMs") or 0),
                int(shot.get("endMs") or 0),
                audio_path,
            )

        shot["audioPath"] = str(audio_path)
        # The engine writes its raw take into the data root; only the trimmed
        # clip with the song segment is a user-facing product.
        shot["outputDir"] = str(raw_dir)
        shot["outputName"] = f"shot_{index:03d}"
        shot["status"] = "queued"
        shot["error"] = ""
        shot["attempts"] = int(shot.get("attempts") or 0) + 1
        project = self._patch_shot(project_id, index, shot)

        prepared, _issues = build_shot_spec(
            project, shot, catalog=self._catalog_provider()
        )
        job = self.runner.submit(
            prepared,
            title=f"MV · {project.get('title') or ''} · 第 {index} 镜",
        )
        job_id = str(job.get("id") or "")
        if not job_id:
            raise MvError("分镜任务提交失败", "MV_RENDER_FAILED")
        with self._lock:
            self._current_job_id = job_id
        shot["jobId"] = job_id
        shot["status"] = "rendering"
        shot["startedAt"] = shot.get("startedAt") or time.strftime(
            "%Y-%m-%dT%H:%M:%SZ", time.gmtime()
        )
        self._patch_shot(project_id, index, shot)

        finished = self._wait_job(job_id)
        if finished is None:
            shot["status"] = "cancelled"
            shot["jobId"] = ""
            self._patch_shot(project_id, index, shot)
            return "cancelled", ""
        status = str(finished.get("status") or "")
        if status != "succeeded":
            error = _job_error(finished) or f"分镜渲染{status or '失败'}"
            shot["status"] = "failed"
            shot["error"] = error
            shot["jobId"] = ""
            self._patch_shot(project_id, index, shot)
            return "failed", error

        raw_path = _job_artifact(finished)
        if raw_path is None:
            error = "找不到分镜渲染产物"
            shot["status"] = "failed"
            shot["error"] = error
            shot["jobId"] = ""
            self._patch_shot(project_id, index, shot)
            return "failed", error

        video_path = output_dir / f"shot_{index:03d}.mp4"
        mvmedia.trim_shot(
            self._ffmpeg(),
            raw_path,
            audio_path,
            video_path,
            keep_frames=int(shot.get("keepFrames") or 0),
        )
        shot["rawPath"] = str(raw_path)
        shot["videoPath"] = str(video_path)
        shot["status"] = "succeeded"
        shot["jobId"] = ""
        shot["finishedAt"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        shot["error"] = ""
        self._patch_shot(project_id, index, shot)
        return "succeeded", ""

    def _wait_job(self, job_id: str) -> dict[str, Any] | None:
        while True:
            if self._cancel.is_set():
                try:
                    self.runner.cancel(job_id)
                except Exception:  # noqa: BLE001
                    log.warning("could not cancel MV job %s", job_id, exc_info=True)
                return None
            try:
                job = self.jobs.get(job_id)
            except Exception:  # noqa: BLE001 - transient store read
                time.sleep(POLL_INTERVAL_S)
                continue
            status = str((job or {}).get("status") or "")
            if status in TERMINAL_JOB_STATUSES:
                return job
            time.sleep(POLL_INTERVAL_S)

    def _merge_project(self, project: dict[str, Any]) -> dict[str, Any]:
        project_id = str(project.get("id") or "")
        concat_dir = self.store.media_dir(project_id, "final")
        output_dir = self.store.output_media_dir(project_id)
        shots = sorted(
            (shot for shot in project.get("shots") or [] if isinstance(shot, dict)),
            key=lambda item: int(item.get("index") or 0),
        )
        shot_paths = [str(shot.get("videoPath") or "") for shot in shots]
        if not shot_paths or any(not Path(path).is_file() for path in shot_paths):
            raise MvError("有分镜视频缺失，无法合成", "MV_MERGE_SHOT_MISSING")
        concat_path = concat_dir / "concat.mp4"
        final_path = output_dir / "mv.mp4"
        # Automatic cross-dissolves: only projects whose shots were rendered with
        # the extra dissolve tail carry ``transFrames``.  Older projects have no
        # tail material, so they keep the plain hard-cut concat.
        durations: list[float] | None = None
        overlaps: list[int] | None = None
        if all(isinstance(shot.get("transFrames"), int) for shot in shots):
            durations = [float(shot.get("durationS") or 0.0) for shot in shots]
            overlaps = [int(shot.get("transFrames") or 0) for shot in shots[:-1]]
        mvmedia.concat_shots(
            self._ffmpeg(),
            shot_paths,
            concat_path,
            durations=durations,
            overlaps=overlaps,
        )
        mvmedia.mux_full_audio(
            self._ffmpeg(),
            concat_path,
            str((project.get("inputs") or {}).get("audioPath") or ""),
            final_path,
        )
        ffprobe = self._ffprobe()
        project["final"] = {
            "status": "done",
            "path": str(final_path),
            "concatPath": str(concat_path),
            "videoDurationS": mvmedia.probe_duration(ffprobe, final_path) or 0,
            "audioDurationS": float((project.get("inputs") or {}).get("durationS") or 0),
            "transitions": overlaps or [],
            "error": "",
        }
        project["status"] = "done"
        return self.store.save(project)

    def _ensure_all_succeeded(self, project: dict[str, Any]) -> None:
        shots = [shot for shot in project.get("shots") or [] if isinstance(shot, dict)]
        if not shots or any(str(shot.get("status") or "") != "succeeded" for shot in shots):
            raise MvError("还有分镜未生成完成", "MV_SHOTS_INCOMPLETE")

    def _patch_shot(self, project_id: str, index: int, shot: dict[str, Any]) -> dict[str, Any]:
        def mutate(project: dict[str, Any]) -> dict[str, Any]:
            for item in project.get("shots") or []:
                if isinstance(item, dict) and int(item.get("index") or 0) == index:
                    item.update(shot)
                    break
            return project

        return self.store.update(project_id, mutate)

    def _fail_project(self, project_id: str, message: str) -> None:
        try:
            project = self.store.load(project_id)
            project["status"] = "failed"
            project["final"]["status"] = "failed"
            project["final"]["error"] = message
            self.store.save(project)
        except Exception:  # noqa: BLE001 - best-effort final state
            log.warning("could not persist failed MV project %s", project_id, exc_info=True)

    def _ffmpeg(self) -> str:
        path = self._ffmpeg_provider()
        if not path:
            raise MvError("未找到 ffmpeg，请先在设置中安装或指定路径", "MV_FFMPEG_MISSING")
        return str(path)

    def _ffprobe(self) -> str:
        path = self._ffprobe_provider()
        if not path:
            raise MvError("未找到 ffprobe，请先在设置中安装或指定路径", "MV_FFPROBE_MISSING")
        return str(path)


def _job_error(job: dict[str, Any]) -> str:
    error = job.get("error")
    if isinstance(error, dict):
        return str(error.get("message") or error.get("detail") or error.get("code") or "")
    return str(error or "")


def _job_artifact(job: dict[str, Any]) -> Path | None:
    artifacts = job.get("artifacts")
    candidates: list[str] = []
    if isinstance(artifacts, list):
        for item in artifacts:
            if isinstance(item, dict):
                path = str(item.get("path") or "")
                if path:
                    candidates.append(path)
    output_path = str(job.get("outputPath") or "")
    if output_path:
        candidates.append(output_path)
    for path in candidates:
        target = Path(path)
        if target.is_file() and target.suffix.lower() in {".mp4", ".mov", ".mkv", ".webm"}:
            return target
    return None
