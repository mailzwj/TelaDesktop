"""Director workbench orchestration: stage gates, asset jobs and shot renders.

Only queued/polled work runs in a background thread (asset generation and
render); LLM stages are synchronous POSTs that call
``PromptService.generate_director_stage``.  The service owns no model client —
it only drives the store, the runner, the job store and ffmpeg.
"""

from __future__ import annotations

import logging
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import director_lint, director_prompt, directorspec, mvmedia
from .director import (
    DirectorError,
    DirectorStore,
    apply_style_to_video_prompt,
    normalize_asset_voice,
    normalize_render,
    prompt_has_style_base,
    shot_voice_assets,
    style_base_label,
)

log = logging.getLogger(__name__)

POLL_INTERVAL_S = 0.4
TERMINAL_JOB_STATUSES = {"succeeded", "failed", "cancelled", "interrupted"}
LLM_STAGES = ("outline", "script", "assets", "shots", "compile")
GATE_STAGES = ("g0", "outline", "script", "assets", "shots", "compile")


class DirectorService:
    def __init__(
        self,
        *,
        store: DirectorStore,
        runner: Any,
        jobs: Any,
        ffmpeg_provider: Callable[[], str | None],
        ffprobe_provider: Callable[[], str | None],
        catalog_provider: Callable[[], dict[str, Any] | None] | None = None,
        ideogram_ready: Callable[[], bool] | None = None,
        upscaler_provider: Callable[[], tuple[str, str]] | None = None,
        prompts: Any | None = None,
        bus: Any | None = None,
    ) -> None:
        self.store = store
        self.runner = runner
        self.jobs = jobs
        self._ffmpeg_provider = ffmpeg_provider
        self._ffprobe_provider = ffprobe_provider
        self._catalog_provider = catalog_provider or (lambda: None)
        self._ideogram_ready = ideogram_ready or (lambda: False)
        self._upscaler_provider = upscaler_provider or (lambda: ("", ""))
        self.prompts = prompts
        self.bus = bus
        self.llm_busy = False
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._active_id = ""
        self._cancel = threading.Event()
        self._current_job_id = ""
        self._stage = ""
        self._compile_queue: list[int] = []
        self._compile_done: list[int] = []
        self._compile_failed_index = 0
        self._compile_error = ""

    # -- events ---------------------------------------------------------
    def _emit(
        self,
        project_id: str,
        stage: str,
        status: str,
        *,
        message: str = "",
        job_id: str = "",
        shot_index: int = 0,
        progress: int = 0,
    ) -> None:
        if self.bus is None:
            return
        try:
            self.bus.publish(
                "director.state",
                {
                    "projectId": project_id,
                    "stage": stage,
                    "status": status,
                    "message": message,
                    "jobId": job_id,
                    "shotIndex": shot_index,
                    "progress": progress,
                },
            )
        except Exception:  # noqa: BLE001 - events are best-effort
            log.warning("could not publish director.state", exc_info=True)

    # -- gates ----------------------------------------------------------
    def _require_g0(self, project: dict[str, Any]) -> None:
        if str((project.get("stages") or {}).get("g0") or "") != "confirmed":
            raise DirectorError("请先确认 G0 锁卡", "DIRECTOR_G0_REQUIRED")

    def _require_asset_style(self, project: dict[str, Any]) -> None:
        """Reject confirming/rendering asset images made for another style base."""
        style = str((project.get("g0") or {}).get("styleBase") or "")
        if not style:
            return
        for item in (project.get("assets") or {}).get("items") or []:
            if not isinstance(item, dict) or not item.get("slot") or item.get("textOnly"):
                continue
            image = item.get("image") if isinstance(item.get("image"), dict) else {}
            if not str(image.get("path") or "").strip():
                continue
            if str(image.get("styleBase") or "") != style:
                raise DirectorError(
                    f"资产「{item.get('name') or item.get('id')}」的画风基底与当前锁定的"
                    f"「{style_base_label(style)}」不一致，请重新生成资产图",
                    "DIRECTOR_ASSET_STYLE_STALE",
                )

    def _require_prompt_style(self, project: dict[str, Any]) -> None:
        """Reject confirming/rendering prompts compiled for another style base."""
        style = str((project.get("g0") or {}).get("styleBase") or "")
        if not style:
            return
        for shot in project.get("shots") or []:
            if not isinstance(shot, dict):
                continue
            text = str((shot.get("prompt") or {}).get("text") or "").strip()
            if not text:
                continue
            if not prompt_has_style_base(text, style):
                raise DirectorError(
                    f"第 {shot.get('index')} 段提示词的画风基底不是当前锁定的"
                    f"「{style_base_label(style)}」，请重新生成提示词",
                    "DIRECTOR_PROMPT_STYLE_STALE",
                )

    def confirm_stage(self, project_id: str, name: str) -> dict[str, Any]:
        if name not in GATE_STAGES:
            raise DirectorError(f"未知阶段：{name}", "DIRECTOR_STAGE_INVALID")
        project = self.store.load(project_id)
        if name == "g0":
            if not str((project.get("g0") or {}).get("styleBase") or ""):
                raise DirectorError("请填写画风基底", "DIRECTOR_G0_INCOMPLETE")
        elif name == "outline":
            if not isinstance(project.get("outline"), dict) or not project["outline"].get("episodes"):
                raise DirectorError("大纲还没有内容", "DIRECTOR_OUTLINE_EMPTY")
        elif name == "script":
            if not isinstance(project.get("script"), dict) or not project["script"].get("episodes"):
                raise DirectorError("剧本还没有内容", "DIRECTOR_SCRIPT_EMPTY")
        elif name == "assets":
            items = (project.get("assets") or {}).get("items") or []
            if not items:
                raise DirectorError("资产清单为空", "DIRECTOR_ASSETS_EMPTY")
            normalized, defects = director_prompt._normalize_assets_stage({"items": items}, project)
            if defects:
                raise DirectorError("资产清单有问题：" + defects[0]["message"], "DIRECTOR_ASSETS_INVALID")
            project["assets"] = normalized
            self._require_asset_style(project)
        elif name == "shots":
            if not project.get("shots"):
                raise DirectorError("还没有分镜段", "DIRECTOR_SHOTS_EMPTY")
            _assets = [i for i in (project.get("assets") or {}).get("items") or [] if isinstance(i, dict)]
            if not any(i.get("slot") for i in _assets):
                raise DirectorError("还没有任何图槽", "DIRECTOR_ASSETS_EMPTY")
        elif name == "compile":
            self._require_prompt_style(project)
            result = director_lint.lint_project(project)
            if result["fails"]:
                raise DirectorError(result["fails"][0]["message"], "DIRECTOR_LINT_FAILED")
        stages = project.setdefault("stages", {})
        stages[name] = "confirmed"
        order = list(GATE_STAGES)
        if name in order:
            for later in order[order.index(name) + 1 :]:
                if stages.get(later) not in {"idle", ""}:
                    stages[later] = "stale"
        self.store.save(project)
        self._emit(project_id, name, "confirmed", message="已确认")
        return project

    def reopen_stage(self, project_id: str, name: str) -> dict[str, Any]:
        if name not in GATE_STAGES:
            raise DirectorError(f"未知阶段：{name}", "DIRECTOR_STAGE_INVALID")
        project = self.store.load(project_id)
        stages = project.setdefault("stages", {})
        stages[name] = "ready"
        order = list(GATE_STAGES)
        for later in order[order.index(name) + 1 :]:
            if stages.get(later) in {"confirmed", "done"}:
                stages[later] = "stale"
        self.store.save(project)
        return project

    # -- LLM stages -----------------------------------------------------
    def _mark(self, project_id: str, stage: str, status: str) -> dict[str, Any]:
        def mutate(project: dict[str, Any]) -> dict[str, Any]:
            project.setdefault("stages", {})[stage] = status
            return project

        return self.store.update(project_id, mutate)

    def generate_stage(
        self,
        project_id: str,
        stage: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Run one LLM stage synchronously (single-flight via PromptService)."""
        if stage not in LLM_STAGES:
            raise DirectorError(f"未知阶段：{stage}", "DIRECTOR_STAGE_INVALID")
        if self.llm_busy:
            raise DirectorError("提示词请求在进行中", "DIRECTOR_LLM_BUSY")
        if self.prompts is None:
            raise DirectorError("提示词服务不可用", "DIRECTOR_LLM_UNAVAILABLE")
        project = self.store.load(project_id)
        self._require_g0(project)
        previous_status = str((project.get("stages") or {}).get(stage) or "idle")
        if stage in {"outline", "shots"} and not str(project.get("space", {}).get("furniture")):
            # A space anchor is mandatory before the shot planner may start.
            if stage == "shots":
                raise DirectorError("请先填写空间锚点（固定物 / 方位词）", "DIRECTOR_SPACE_REQUIRED")
        settings_section: dict[str, Any] = {}
        try:
            settings_section = self.prompts.settings.section("director")
        except Exception:  # noqa: BLE001
            settings_section = {}
        body = dict(payload or {})
        body["stage"] = stage
        body["project"] = project
        body["settings"] = settings_section
        body.setdefault("thinking", str((project.get("llm") or {}).get("thinking") or "off"))
        if stage == "compile":
            shot_index = int(body.get("shotIndex") or 0)
            shot = next(
                (s for s in project.get("shots") or [] if isinstance(s, dict) and int(s.get("index") or 0) == shot_index),
                None,
            )
            if shot is None:
                raise DirectorError(f"分镜段 {shot_index} 不存在", "DIRECTOR_SHOT_NOT_FOUND")
            body["shot"] = shot
        self._mark(project_id, stage, "running")
        self._emit(project_id, stage, "running", message="生成中…")
        try:
            result = self.prompts.generate_director_stage(body, render_busy=self._render_busy())
        except Exception as exc:
            if str(getattr(exc, "code", "") or "") == "LLM_CANCELLED":
                # A manual cancel must not look like a model failure; restore
                # the status the stage had before the run started.
                restored = previous_status if previous_status not in {"running", "failed", "idle"} else "ready"
                self._mark(project_id, stage, restored)
                self._emit(project_id, stage, restored, message="已终止生成")
            else:
                self._mark(project_id, stage, "failed")
            raise

        def mutate(project: dict[str, Any]) -> dict[str, Any]:
            if stage == "outline":
                project["outline"] = result["data"]
            elif stage == "script":
                data = result["data"]
                if project.get("entry") == "script":
                    # Chain 2 always records a completed check, even when the
                    # model omitted the optional ``check`` block: the stage ran,
                    # it just found nothing to report.
                    check = data.get("check") or {}
                    project["scriptCheck"] = {
                        "status": "done",
                        "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                        "by": "llm",
                        "issues": check.get("issues") or [],
                    }
                    project["script"] = {"episodes": data.get("episodes") or [], "segments": data.get("segments") or []}
                else:
                    project["script"] = data
            elif stage == "assets":
                project["assets"] = result["data"]
            elif stage == "shots":
                project["shots"] = result["data"]["shots"]
            elif stage == "compile":
                shot_index = int(body.get("shotIndex") or 0)
                prompt = result["data"]["prompt"]
                style = str((project.get("g0") or {}).get("styleBase") or "")
                text = apply_style_to_video_prompt(prompt.get("text") or "", style)
                for shot in project.get("shots") or []:
                    if isinstance(shot, dict) and int(shot.get("index") or 0) == shot_index:
                        shot["prompt"] = {
                            "text": text,
                            "styleBase": style,
                            "defects": prompt.get("defects") or [],
                            "warnings": result.get("warnings") or prompt.get("warnings") or [],
                            "charCount": len(text),
                            "stale": False,
                        }
                        break
            project.setdefault("stages", {})[stage] = "done"
            if stage == "compile" and getattr(self, "_compile_queue", None):
                # One-shot compile inside a batch keeps the stage running until
                # the whole batch finishes; per-shot results are still saved.
                project["stages"][stage] = "running"
            return project

        project = self.store.update(project_id, mutate)
        self._emit(project_id, stage, "done", message="完成")
        if stage == "compile":
            return {
                "project": project,
                "stage": stage,
                "result": {"requestId": result.get("requestId"), "warnings": result.get("warnings")},
            }
        return {
            "project": project,
            "stage": stage,
            "result": {key: value for key, value in result.items() if key != "data"},
        }

    def compile_all(self, project_id: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """Compile every shot sequentially, stopping at the first failure.

        Each shot reuses the single-shot compile path so the recovery rules
        (retry with lint feedback, cancel, stage status) stay identical.
        """
        project = self.store.load(project_id)
        shots = sorted(
            [s for s in project.get("shots") or [] if isinstance(s, dict)],
            key=lambda s: int(s.get("index") or 0),
        )
        if not shots:
            raise DirectorError("还没有分镜段", "DIRECTOR_SHOTS_EMPTY")
        self._compile_queue = [int(s.get("index") or 0) for s in shots]
        self._compile_done: list[int] = []
        self._compile_failed_index = 0
        self._compile_error = ""
        body = dict(payload or {})
        body.pop("shotIndex", None)
        try:
            for shot in shots:
                index = int(shot.get("index") or 0)
                attempt = dict(body)
                attempt["shotIndex"] = index
                try:
                    self.generate_stage(project_id, "compile", attempt)
                except Exception as exc:  # noqa: BLE001 - report which shot stopped
                    self._compile_failed_index = index
                    self._compile_error = str(getattr(exc, "message", "") or exc)
                    if str(getattr(exc, "code", "") or "") == "LLM_CANCELLED":
                        # Cancelling the batch keeps the prompts already produced
                        # and reopens the stage instead of marking it failed.
                        self._mark(project_id, "compile", "ready" if not self._compile_done else "done")
                    else:
                        self._mark(project_id, "compile", "failed")
                    raise
                self._compile_done.append(index)
                project = self.store.load(project_id)
                project.setdefault("stages", {})["compile"] = "running"
                project["compileBatch"] = {
                    "total": len(shots),
                    "done": len(self._compile_done),
                    "shotIndex": index,
                }
                self.store.save(project)
                self._emit(
                    project_id,
                    "compile",
                    "running",
                    message=f"已完成 {len(self._compile_done)} / {len(shots)} 段",
                    shot_index=index,
                    progress=int(len(self._compile_done) * 100 / max(1, len(shots))),
                )
        finally:
            self._compile_queue = []
            self._compile_done = []
        project = self.store.load(project_id)
        project.setdefault("stages", {})["compile"] = "done"
        project["compileBatch"] = {"total": len(shots), "done": len(shots), "shotIndex": shots[-1].get("index") or 0}
        self.store.save(project)
        self._emit(project_id, "compile", "done", message="全部提示词已生成")
        return project

    # -- script check skip ---------------------------------------------
    def skip_script_check(self, project_id: str) -> dict[str, Any]:
        project = self.store.load(project_id)
        if project.get("entry") != "script":
            raise DirectorError("只有链 2（已有剧本）可以跳过体检", "DIRECTOR_SCRIPT_CHECK_NA")
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        project["scriptCheck"] = {"status": "skipped", "at": now, "by": "user", "issues": []}
        project.setdefault("stages", {})["script"] = "done"
        self.store.save(project)
        return project

    # -- assets ---------------------------------------------------------
    def start_assets(self, project_id: str, asset_id: str = "") -> dict[str, Any]:
        with self._lock:
            if self._thread and self._thread.is_alive():
                raise DirectorError("已有导演任务在进行", "DIRECTOR_BUSY")
            project = self.store.load(project_id)
            items = [i for i in (project.get("assets") or {}).get("items") or [] if isinstance(i, dict)]
            changed = False
            for item in items:
                if item.get("slot") and str(item.get("status") or "") in {"rendering", "failed"}:
                    item["status"] = "pending"
                    item["error"] = ""
                    changed = True
            pending = [i for i in items if i.get("slot") and i.get("status") == "pending"]
            if asset_id:
                target = next((i for i in items if str(i.get("id") or "") == asset_id), None)
                if target is None:
                    raise DirectorError("资产不存在", "DIRECTOR_ASSET_NOT_FOUND")
                if not target.get("slot") or target.get("textOnly"):
                    raise DirectorError("文字档资产不能出图", "DIRECTOR_ASSET_NOT_IMAGE")
                target["status"] = "pending"
                target["error"] = ""
                changed = True
                pending = [target]
            if not pending:
                raise DirectorError("没有待生成的资产图", "DIRECTOR_ASSETS_NOTHING")
            if changed:
                self.store.save(project)
            if not self._ideogram_ready():
                raise DirectorError("未找到 Ideogram 4.6 权重", "DIRECTOR_IDEOGRAM_UNAVAILABLE")
            model, vae = self._upscaler_provider()
            if not model:
                raise DirectorError("未找到 RelayVSR x2 超分模型", "DIRECTOR_UPSCALER_MISSING")
            try:
                self.store.output_media_dir(project_id, "assets")
            except OSError as exc:
                raise DirectorError("无法创建输出目录", "DIRECTOR_OUTPUT_UNWRITABLE", str(exc)) from exc
            project.setdefault("stages", {})["assets"] = "running"
            self.store.save(project)
            self._active_id = project_id
            self._stage = "assets"
            self._cancel.clear()
            thread = threading.Thread(
                target=self._run_assets,
                args=(project_id, asset_id),
                name=f"director-assets-{project_id}",
                daemon=True,
            )
            self._thread = thread
            thread.start()
            return self.store.load(project_id)

    def _run_assets(self, project_id: str, only_id: str = "") -> None:
        error = ""
        try:
            while True:
                if self._cancel.is_set():
                    break
                project = self.store.load(project_id)
                items = [i for i in (project.get("assets") or {}).get("items") or [] if isinstance(i, dict)]
                pending = sorted(
                    [i for i in items if i.get("slot") and i.get("status") == "pending"],
                    key=lambda i: int(i.get("slot") or 0),
                )
                if only_id:
                    pending = [i for i in pending if str(i.get("id") or "") == only_id]
                if not pending:
                    break
                asset = pending[0]
                status, detail = self._generate_asset(project_id, project, asset)
                if status == "cancelled":
                    break
                if status == "failed":
                    error = detail
            project = self.store.load(project_id)
            if only_id:
                target = next(
                    (
                        item
                        for item in (project.get("assets") or {}).get("items") or []
                        if isinstance(item, dict) and str(item.get("id") or "") == only_id
                    ),
                    None,
                )
                failed = bool(target and str(target.get("status") or "") == "failed")
            else:
                failed = any(
                    isinstance(item, dict) and str(item.get("status") or "") == "failed"
                    for item in (project.get("assets") or {}).get("items") or []
                )
            if self._cancel.is_set():
                # Cancelled assets stay usable: completed images are kept and the
                # stage returns to done so the user can resume generation.
                project.setdefault("stages", {})["assets"] = "done"
                self.store.save(project)
                return
            project.setdefault("stages", {})["assets"] = "failed" if failed else "done"
            self.store.save(project)
            self._emit(project_id, "assets", project["stages"]["assets"], message=error or "完成")
        except Exception as exc:  # noqa: BLE001 - never leave the stage running
            log.exception("director asset run crashed")
            self._fail_stage(project_id, "assets", str(exc))
        finally:
            with self._lock:
                self._thread = None
                self._active_id = ""
                self._current_job_id = ""
                self._stage = ""

    def _generate_asset(
        self,
        project_id: str,
        project: dict[str, Any],
        asset: dict[str, Any],
    ) -> tuple[str, str]:
        slot = int(asset.get("slot") or 0)
        role = str(asset.get("role") or "character")
        asset_id = str(asset.get("id") or "")
        raw_dir = self.store.media_dir(project_id, "raw", "assets")
        out_dir = self.store.output_media_dir(project_id, "assets", role)
        name = f"{slot:02d}_{role}"
        style = str((project.get("g0") or {}).get("styleBase") or "")
        asset["status"] = "rendering"
        asset["error"] = ""
        self._patch_asset(project_id, asset_id, asset)
        self._emit(project_id, "assets", "running", message=f"生成 {name}", progress=slot)
        model, vae = self._upscaler_provider()
        try:
            spec, _issues = directorspec.build_asset_spec(
                project, asset, raw_dir=str(raw_dir), catalog=self._catalog_provider()
            )
            job = self.runner.submit(spec, title=f"导演 · {project.get('title') or ''} · 资产 {name}")
            job_id = str(job.get("id") or "")
            if not job_id:
                raise DirectorError("资产任务提交失败", "DIRECTOR_ASSET_FAILED")
            with self._lock:
                self._current_job_id = job_id
            finished = self._wait_job(job_id)
            if finished is None:
                asset["status"] = "pending"
                self._patch_asset(project_id, asset_id, asset)
                return "cancelled", ""
            if str(finished.get("status") or "") != "succeeded":
                raise DirectorError(_job_error(finished) or "资产出图失败", "DIRECTOR_ASSET_FAILED")
            raw_path = _job_artifact(finished)
            if raw_path is None:
                raise DirectorError("找不到资产出图产物", "DIRECTOR_ASSET_FAILED")
            asset["image"]["raw"] = str(raw_path)
            self._patch_asset(project_id, asset_id, asset)
            upscale, _issues = directorspec.build_asset_upscale_spec(
                str(raw_path), model, vae, name=name, out_dir=str(out_dir)
            )
            up_job = self.runner.submit(upscale, title=f"导演 · {project.get('title') or ''} · 超分 {name}")
            up_id = str(up_job.get("id") or "")
            if not up_id:
                raise DirectorError("资产超分任务提交失败", "DIRECTOR_ASSET_FAILED")
            with self._lock:
                self._current_job_id = up_id
            up_finished = self._wait_job(up_id)
            if up_finished is None:
                asset["status"] = "pending"
                self._patch_asset(project_id, asset_id, asset)
                return "cancelled", ""
            if str(up_finished.get("status") or "") != "succeeded":
                raise DirectorError(_job_error(up_finished) or "资产超分失败", "DIRECTOR_ASSET_FAILED")
            final_path = _job_artifact(up_finished)
            if final_path is None:
                raise DirectorError("找不到资产超分产物", "DIRECTOR_ASSET_FAILED")
            asset["image"]["path"] = str(final_path)
            asset["image"]["width"], asset["image"]["height"] = _image_size(final_path)
            asset["image"]["styleBase"] = style
            asset["status"] = "rendered"
            self._patch_asset(project_id, asset_id, asset)
            return "succeeded", ""
        except DirectorError as exc:
            asset["status"] = "failed"
            asset["error"] = exc.message
            self._patch_asset(project_id, asset_id, asset)
            return "failed", exc.message

    def set_asset_voice(self, project_id: str, asset_id: str, path: str) -> dict[str, Any]:
        """Bind or clear a character's voice reference (other roles reject it)."""
        path = str(path or "").strip()

        def mutate(project: dict[str, Any]) -> dict[str, Any]:
            items = (project.get("assets") or {}).get("items") or []
            target = next(
                (item for item in items if isinstance(item, dict) and str(item.get("id") or "") == asset_id),
                None,
            )
            if target is None:
                raise DirectorError("资产不存在", "DIRECTOR_ASSET_NOT_FOUND")
            if str(target.get("role") or "") != "character":
                raise DirectorError("只有角色资产可以绑定音色参考", "DIRECTOR_VOICE_ROLE_INVALID")
            if path and not Path(path).is_file():
                raise DirectorError(f"音色参考文件不存在：{path}", "DIRECTOR_VOICE_MISSING")
            target["voice"] = normalize_asset_voice({"path": path, "name": Path(path).stem if path else ""}, "character")
            # A bound voice changes the prompt's <Audio N> labels and the
            # render's refs, so the compile stage must be rebuilt.
            stages = project.setdefault("stages", {})
            if stages.get("compile") in {"done", "confirmed"}:
                stages["compile"] = "stale"
            if stages.get("render") in {"done", "confirmed"}:
                stages["render"] = "stale"
            return project

        return self.store.update(project_id, mutate)

    def _patch_asset(self, project_id: str, asset_id: str, asset: dict[str, Any]) -> dict[str, Any]:
        def mutate(project: dict[str, Any]) -> dict[str, Any]:
            for item in (project.get("assets") or {}).get("items") or []:
                if isinstance(item, dict) and str(item.get("id")) == asset_id:
                    item.update(asset)
                    break
            return project

        return self.store.update(project_id, mutate)

    # -- render ---------------------------------------------------------
    def start_render(self, project_id: str, *, allow_done: bool = False) -> dict[str, Any]:
        with self._lock:
            if self._thread and self._thread.is_alive():
                raise DirectorError("已有导演任务在进行", "DIRECTOR_BUSY")
            project = self.store.load(project_id)
            self._require_g0(project)
            if str((project.get("stages") or {}).get("compile") or "") != "confirmed":
                raise DirectorError("请先确认提示词阶段", "DIRECTOR_SHOTS_NOT_CONFIRMED")
            shots = [s for s in project.get("shots") or [] if isinstance(s, dict)]
            if not shots:
                raise DirectorError("还没有分镜段", "DIRECTOR_SHOTS_EMPTY")
            for shot in shots:
                if not str((shot.get("prompt") or {}).get("text") or "").strip():
                    raise DirectorError(f"第 {shot.get('index')} 段提示词为空", "DIRECTOR_SHOT_PROMPT_EMPTY")
                if (shot.get("prompt") or {}).get("stale"):
                    raise DirectorError(f"第 {shot.get('index')} 段提示词已过期，请重编", "DIRECTOR_PROMPT_STALE")
            self._require_prompt_style(project)
            self._require_asset_style(project)
            if any(str(s.get("status") or "") == "succeeded" for s in shots) and not allow_done:
                raise DirectorError("已有分镜生成完成，如需重跑请先重置渲染", "DIRECTOR_RENDER_LOCKED")
            for shot in shots:
                for voice in shot_voice_assets(project, shot):
                    voice_path = str((voice.get("voice") or {}).get("path") or "").strip()
                    if voice_path and not Path(voice_path).is_file():
                        raise DirectorError(
                            f"第 {shot.get('index')} 段角色音色参考缺失：{voice.get('name')}",
                            "DIRECTOR_VOICE_MISSING",
                        )
            try:
                self.store.output_media_dir(project_id, "shots")
            except OSError as exc:
                raise DirectorError("无法创建输出目录", "DIRECTOR_OUTPUT_UNWRITABLE", str(exc)) from exc
            for shot in shots:
                if str(shot.get("status") or "") in {"queued", "rendering", "interrupted"}:
                    shot["status"] = "pending"
                    shot["jobId"] = ""
                    shot["error"] = ""
            project.setdefault("stages", {})["render"] = "running"
            self.store.save(project)
            self._active_id = project_id
            self._stage = "render"
            self._cancel.clear()
            thread = threading.Thread(
                target=self._run_render,
                args=(project_id,),
                name=f"director-render-{project_id}",
                daemon=True,
            )
            self._thread = thread
            thread.start()
            return self.store.load(project_id)

    def _run_render(self, project_id: str) -> None:
        error = ""
        try:
            while True:
                if self._cancel.is_set():
                    break
                project = self.store.load(project_id)
                shots = sorted(
                    [s for s in project.get("shots") or [] if isinstance(s, dict)],
                    key=lambda s: int(s.get("index") or 0),
                )
                pending = [s for s in shots if str(s.get("status") or "") != "succeeded"]
                if not pending:
                    break
                shot = pending[0]
                if str(shot.get("status") or "") in {"failed", "cancelled", "interrupted"}:
                    shot["status"] = "pending"
                    shot["error"] = ""
                    shot["jobId"] = ""
                    self._patch_shot(project_id, int(shot.get("index") or 0), shot)
                status, detail = self._render_shot(project_id, project, shot)
                if status == "cancelled":
                    break
                if status == "failed":
                    error = detail
                    break
            project = self.store.load(project_id)
            if self._cancel.is_set():
                project.setdefault("stages", {})["render"] = "done"
                self.store.save(project)
                return
            if error:
                self._fail_stage(project_id, "render", error)
                return
            self._merge_project(project_id)
        except Exception as exc:  # noqa: BLE001
            log.exception("director render crashed")
            self._fail_stage(project_id, "render", str(exc))
        finally:
            with self._lock:
                self._thread = None
                self._active_id = ""
                self._current_job_id = ""
                self._stage = ""

    def _render_shot(
        self,
        project_id: str,
        project: dict[str, Any],
        shot: dict[str, Any],
    ) -> tuple[str, str]:
        index = int(shot.get("index") or 0)
        items = [i for i in (project.get("assets") or {}).get("items") or [] if isinstance(i, dict)]
        with_slot = sorted([i for i in items if i.get("slot")], key=lambda i: int(i["slot"]))
        refs: list[dict[str, str]] = []
        for item in with_slot:
            path = str((item.get("image") or {}).get("path") or "")
            if not path or not Path(path).is_file():
                raise DirectorError(f"资产图缺失：{item.get('name')}", "DIRECTOR_ASSET_IMAGE_MISSING")
            refs.append({"path": path, "name": str(item.get("name") or "")})
        out_dir = self.store.output_media_dir(project_id, "shots")
        raw_dir = self.store.output_media_dir(project_id, "raw")
        shot["status"] = "queued"
        shot["error"] = ""
        shot["attempts"] = int(shot.get("attempts") or 0) + 1
        duration = float(shot.get("durationS") or 0)
        generation = directorspec.render_frames(duration)
        # The engine's grid frame count is authoritative for the final clip too;
        # keepFrames stays in the stored record for compatibility but is the
        # same value (no MV-style separate ceil(duration*24) trim target).
        shot["generationFrames"] = generation
        shot["keepFrames"] = generation
        self._patch_shot(project_id, index, shot)
        self._emit(project_id, "render", "running", message=f"渲染段 {index}", shot_index=index)
        prepared, _issues = directorspec.build_shot_spec(
            project, shot, refs=refs, out_dir=str(raw_dir), catalog=self._catalog_provider()
        )
        job = self.runner.submit(prepared, title=f"导演 · {project.get('title') or ''} · 段{index}")
        job_id = str(job.get("id") or "")
        if not job_id:
            raise DirectorError("分镜任务提交失败", "DIRECTOR_RENDER_FAILED")
        with self._lock:
            self._current_job_id = job_id
        shot["jobId"] = job_id
        shot["status"] = "rendering"
        self._patch_shot(project_id, index, shot)
        finished = self._wait_job(job_id)
        if finished is None:
            shot["status"] = "cancelled"
            shot["jobId"] = ""
            self._patch_shot(project_id, index, shot)
            return "cancelled", ""
        if str(finished.get("status") or "") != "succeeded":
            error = _job_error(finished) or "分镜渲染失败"
            shot["status"] = "failed"
            shot["error"] = error
            shot["jobId"] = ""
            self._patch_shot(project_id, index, shot)
            return "failed", error
        raw_path = _job_artifact(finished)
        if raw_path is None:
            shot["status"] = "failed"
            shot["error"] = "找不到分镜渲染产物"
            self._patch_shot(project_id, index, shot)
            return "failed", shot["error"]
        video_path = out_dir / f"shot_{index:03d}.mp4"
        try:
            mvmedia.trim_shot(self._ffmpeg(), raw_path, None, video_path, keep_frames=generation)
        except Exception as exc:  # ffmpeg failure must mark this shot, not the whole thread
            shot["rawPath"] = str(raw_path)
            shot["status"] = "failed"
            shot["error"] = f"ffmpeg 处理失败：{exc}"
            shot["jobId"] = ""
            self._patch_shot(project_id, index, shot)
            return "failed", shot["error"]
        shot["rawPath"] = str(raw_path)
        shot["videoPath"] = str(video_path)
        shot["status"] = "succeeded"
        shot["jobId"] = ""
        shot["error"] = ""
        self._patch_shot(project_id, index, shot)
        return "succeeded", ""

    def _merge_project(self, project_id: str) -> dict[str, Any]:
        project = self.store.load(project_id)
        shots = sorted(
            [s for s in project.get("shots") or [] if isinstance(s, dict)],
            key=lambda s: int(s.get("index") or 0),
        )
        paths = [str(s.get("videoPath") or "") for s in shots]
        if not paths or any(not Path(p).is_file() for p in paths):
            raise DirectorError("有分镜视频缺失，无法合成", "DIRECTOR_MERGE_SHOT_MISSING")
        concat_path = self.store.output_media_dir(project_id, "final") / "concat.mp4"
        out_dir = self.store.output_media_dir(project_id, "final")
        title = str(project.get("title") or "director")
        final_path = out_dir / f"{_safe_title(title)}.mp4"
        mvmedia.concat_shots(self._ffmpeg(), paths, concat_path, keep_audio=True)
        try:
            concat_path.replace(final_path)
        except OSError:
            # Keep the final inside tela-output even when the concat directory
            # and the settings output directory are on different volumes.
            shutil.copy2(concat_path, final_path)
            try:
                concat_path.unlink()
            except OSError:
                pass
        project["final"] = {"status": "done", "path": str(final_path), "concatPath": str(final_path)}
        project.setdefault("stages", {})["render"] = "done"
        project = self.store.save(project)
        self._emit(project_id, "render", "done", message="成片已合成")
        return project

    def merge(self, project_id: str) -> dict[str, Any]:
        with self._lock:
            if self._thread and self._thread.is_alive():
                raise DirectorError("正在生成，暂不能合成", "DIRECTOR_BUSY")
        return self._merge_project(project_id)

    def cancel_llm(self, project_id: str) -> dict[str, Any]:
        """Cancel the active director LLM stage, if this project has one running."""
        project = self.store.load(project_id)
        running_stage = next(
            (stage for stage in LLM_STAGES if (project.get("stages") or {}).get(stage) == "running"),
            "",
        )
        if not running_stage or self.prompts is None or not self.prompts.busy:
            return {"cancelled": False}
        self.prompts.cancel()
        self._emit(project_id, running_stage, "running", message="正在终止生成…")
        return {"cancelled": True}

    def stop(self, project_id: str) -> dict[str, Any]:
        with self._lock:
            active = self._active_id == project_id and bool(self._thread and self._thread.is_alive())
            job_id = self._current_job_id if active else ""
            if active:
                self._cancel.set()
            if job_id:
                try:
                    self.runner.cancel(job_id)
                except Exception:  # noqa: BLE001
                    log.warning("could not cancel director job %s", job_id, exc_info=True)
        project = self.store.load(project_id)
        if not active:
            project.setdefault("stages", {})["render"] = "done"
            for shot in project.get("shots") or []:
                if str(shot.get("status") or "") in {"queued", "rendering"}:
                    shot["status"] = "interrupted"
            self.store.save(project)
        return project

    def reset_render(self, project_id: str) -> dict[str, Any]:
        with self._lock:
            if self._thread and self._thread.is_alive():
                raise DirectorError("正在生成，暂不能重置", "DIRECTOR_BUSY")
        project = self.store.load(project_id)
        for shot in project.get("shots") or []:
            if isinstance(shot, dict):
                shot["status"] = "pending"
                shot["jobId"] = ""
                shot["rawPath"] = ""
                shot["videoPath"] = ""
                shot["error"] = ""
        project["final"] = {"status": "", "path": "", "concatPath": ""}
        project.setdefault("stages", {})["render"] = "idle"
        render = dict(project.get("render") or {})
        render["locked"] = False
        project["render"] = normalize_render(render)
        return self.store.save(project)

    def regenerate_shot(self, project_id: str, index: int) -> dict[str, Any]:
        project = self.store.load(project_id)
        target = next(
            (s for s in project.get("shots") or [] if isinstance(s, dict) and int(s.get("index") or 0) == index),
            None,
        )
        if target is None:
            raise DirectorError(f"分镜段 {index} 不存在", "DIRECTOR_SHOT_NOT_FOUND")
        target["status"] = "pending"
        target["jobId"] = ""
        target["rawPath"] = ""
        target["videoPath"] = ""
        target["error"] = ""
        target["attempts"] = 0
        self.store.save(project)
        # Other shots may already be ``succeeded``; rerunning one shot must not
        # hit the render lock that protects parameter changes after a complete
        # render.  Only the reset shot is pending, so the worker remakes it and
        # then re-merges the whole film.
        return self.start_render(project_id, allow_done=True)

    # -- feed export ----------------------------------------------------
    def export_feed(self, project_id: str) -> dict[str, Any]:
        project = self.store.load(project_id)
        if str((project.get("stages") or {}).get("compile") or "") not in {"confirmed", "done"}:
            raise DirectorError("请先确认提示词阶段", "DIRECTOR_SHOTS_NOT_CONFIRMED")
        result = director_lint.lint_project(project)
        if result["fails"]:
            raise DirectorError(result["fails"][0]["message"], "DIRECTOR_LINT_FAILED")
        shots = [s for s in project.get("shots") or [] if isinstance(s, dict)]
        if any(not str((s.get("prompt") or {}).get("text") or "").strip() for s in shots):
            raise DirectorError("有分镜段提示词为空", "DIRECTOR_SHOT_PROMPT_EMPTY")
        files = director_prompt.format_feed_package(project)
        feed_dir = self.store.output_media_dir(project_id, "feed")
        for name, text in files:
            (feed_dir / name).write_text(text, encoding="utf-8", newline="\n")
        project["feed"] = {
            "status": "done",
            "dir": str(feed_dir),
            "files": [{"name": name} for name, _text in files],
        }
        self.store.save(project)
        self._emit(project_id, "compile", "done", message="投喂包已导出")
        return {"files": [{"name": name} for name, _text in files], "dir": str(feed_dir)}

    # -- helpers --------------------------------------------------------
    def _render_busy(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def _ffmpeg(self) -> str:
        path = self._ffmpeg_provider()
        if not path:
            raise DirectorError("未找到 ffmpeg，请先在设置中安装或指定路径", "DIRECTOR_FFMPEG_MISSING")
        return str(path)

    def _wait_job(self, job_id: str) -> dict[str, Any] | None:
        while True:
            if self._cancel.is_set():
                try:
                    self.runner.cancel(job_id)
                except Exception:  # noqa: BLE001
                    log.warning("could not cancel director job %s", job_id, exc_info=True)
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

    def _patch_shot(self, project_id: str, index: int, shot: dict[str, Any]) -> dict[str, Any]:
        def mutate(project: dict[str, Any]) -> dict[str, Any]:
            for item in project.get("shots") or []:
                if isinstance(item, dict) and int(item.get("index") or 0) == index:
                    item.update(shot)
                    break
            return project

        return self.store.update(project_id, mutate)

    def _fail_stage(self, project_id: str, stage: str, message: str) -> None:
        try:
            project = self.store.load(project_id)
            project.setdefault("stages", {})[stage] = "failed"
            if stage == "render":
                project["final"] = {"status": "failed", "path": "", "concatPath": "", "error": message}
            self.store.save(project)
        except Exception:  # noqa: BLE001
            log.warning("could not persist failed director stage %s", project_id, exc_info=True)

    def _relocate_final(self, project_id: str, project: dict[str, Any]) -> bool:
        final = project.get("final")
        if not isinstance(final, dict) or str(final.get("status") or "") != "done":
            return False
        current_value = str(final.get("path") or "")
        if not current_value:
            return False
        current = Path(current_value)
        if not current.is_file():
            return False
        target_dir = self.store.output_dir(project_id) / "final"
        target = target_dir / current.name
        try:
            if current.resolve() == target.resolve():
                return False
        except OSError:
            return False
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(current, target)
        except OSError:
            log.warning("could not relocate director final %s", project_id, exc_info=True)
            return False
        try:
            current.unlink()
        except OSError:
            pass
        final["path"] = str(target)
        final["concatPath"] = str(target)
        return True

    def reconcile(self) -> int:
        changed = 0
        for item in self.store.list():
            try:
                project = self.store.load(str(item["id"]))
            except DirectorError:
                continue
            dirty = False
            if self._relocate_final(str(item["id"]), project):
                dirty = True
            for stage in ("assets", "render"):
                if project.get("stages", {}).get(stage) == "running":
                    project["stages"][stage] = "failed" if stage == "render" else "done"
                    dirty = True
            for shot in project.get("shots") or []:
                if isinstance(shot, dict) and str(shot.get("status") or "") in {"queued", "rendering"}:
                    shot["status"] = "interrupted"
                    shot["jobId"] = ""
                    dirty = True
            if dirty:
                self.store.save(project)
                changed += 1
        return changed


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
            if isinstance(item, dict) and str(item.get("path") or ""):
                candidates.append(str(item["path"]))
    output_path = str(job.get("outputPath") or "")
    if output_path:
        candidates.append(output_path)
    for path in candidates:
        target = Path(path)
        if target.is_file() and target.suffix.lower() in {".mp4", ".mov", ".mkv", ".webm", ".png", ".jpg", ".jpeg", ".webp"}:
            return target
    return None


def _image_size(path: Path) -> tuple[int, int]:
    """Read width/height from a PNG header (no Pillow dependency)."""
    try:
        data = path.read_bytes()[:32]
    except OSError:
        return 0, 0
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    return 0, 0


def _safe_title(title: str) -> str:
    from .substitute import safe_output_name

    try:
        return safe_output_name(str(title or "director"), suffix="") or "director"
    except ValueError:
        return "director"
