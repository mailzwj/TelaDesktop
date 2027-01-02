"""Single-flight prompt compilation service."""

from __future__ import annotations

import logging
import os
import secrets as _secrets
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import assetvision, inpaint, media, paths, prompt_dub, prompt_facefix
from .config import SettingsStore
from .events import EventBus
from .llm_cloud import CloudProvider
from .llm_common import ChatResult, LlmError, THINKING_BUDGET_TOKENS, normalize_thinking_level
from .mv_prompt import (
    MvPromptError,
    MvStoryboardResult,
    build_mv_messages,
    lyrics_have_timeline,
    normalize_mv_storyboard,
    parse_mv_storyboard,
    repair_instruction,
)
from .prompt_language import normalize_output_language
from .prompt_h3 import (
    MAX_REPAIR_ATTEMPTS,
    build_messages,
    estimate_tokens,
    finalize,
    fits_context,
    format_asset_briefs,
    labels_for,
    load_skill,
    sanitize_asset_briefs,
    target_for,
)
from .secrets import SecretStore
from .spec import prepare_spec

log = logging.getLogger(__name__)

ACTIONS = frozenset({"draft", "rewrite", "polish", "translate"})

# Local prompt compilation gets a much larger output budget than cloud defaults
# because H3 Ref2VA six-section answers (and occasional reasoning) are long.
LOCAL_MAX_TOKENS = 16384
# Format adherence matters more than variety for a constrained rewrite, and
# small local models are much more likely to keep the English headers, `[Shot N]`
# markers and the selected output language at a lower temperature.
LOCAL_TEMPERATURE = 0.4


class PromptService:
    def __init__(
        self,
        settings: SettingsStore,
        secrets: SecretStore,
        bus: EventBus,
        *,
        cloud: CloudProvider | None = None,
        local: Any | None = None,
        cache_dir: Path | None = None,
    ) -> None:
        self.settings = settings
        self.secrets = secrets
        self.bus = bus
        self.cloud = cloud or CloudProvider(settings, secrets)
        self.local = local
        self.cache_dir = cache_dir or paths.asset_cache_dir()
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._active_id = ""

    # -- status ---------------------------------------------------------
    @property
    def busy(self) -> bool:
        """True while any prompt/director/MV request owns the single-flight lock."""
        return bool(self._active_id) or self._lock.locked()

    def status(self) -> dict[str, Any]:
        config = self.settings.section("promptAssistant")
        provider = str(config.get("provider") or "off")
        local_status = self.local.status() if self.local is not None else {
            "state": "stopped",
            "installed": False,
            "models": [],
            "error": None,
        }
        render_busy = bool(getattr(self, "render_busy", lambda: False)())
        can = provider in {"cloud", "local"} and (
            self.cloud.configured() if provider == "cloud" else bool(local_status.get("installed"))
        )
        reason = ""
        if provider == "off":
            reason = "提示词助手未启用"
        elif provider == "cloud" and not self.cloud.configured():
            reason = "云端端点或模型未配置"
        elif provider == "local" and not local_status.get("installed"):
            reason = "未找到可用的 llama.cpp"
        if provider == "local" and render_busy:
            can = False
            reason = "渲染任务进行中，本地模型暂不可用"
        vision = config.get("vision") or {}
        vision_enabled = bool(vision.get("enabled", True))
        vision_model = str(vision.get("model") or "").strip()
        vision_ready = False
        vision_reason = ""
        if not vision_enabled:
            vision_reason = "素材理解已关闭"
        elif provider == "off":
            vision_reason = "提示词助手未启用"
        elif provider == "cloud":
            vision_ready = can
            if not vision_ready:
                vision_reason = reason or "云端端点或模型未配置"
        elif provider == "local":
            local_vision = bool(local_status.get("visionReady"))
            if (
                not local_vision
                and local_status.get("state") != "ready"
                and local_status.get("useMmproj")
                and local_status.get("mmprojAvailable")
            ):
                # The server may simply be stopped; ``local.chat`` starts it with
                # mmproj, so do not disable the button just because it is cold.
                local_vision = True
            vision_ready = can and local_vision
            if not vision_ready:
                if render_busy:
                    vision_reason = reason or "渲染任务进行中，本地模型暂不可用"
                elif local_status.get("state") == "ready" and not local_status.get("visionReady"):
                    vision_reason = "本地模型未加载 mmproj；开启后重启本地模型"
                elif not (
                    local_status.get("useMmproj") and local_status.get("mmprojAvailable")
                ):
                    if local_status.get("useMmproj"):
                        vision_reason = (
                            reason
                            or "未找到可用的 mmproj 文件；请在设置 → 提示词助手 → 本地 llama.cpp 选择 mmproj"
                        )
                    else:
                        vision_reason = reason or "本地模型未启用 mmproj"
                else:
                    vision_reason = reason or "本地模型暂不可用"
        return {
            "provider": provider,
            "cloud": self.cloud.public(),
            "local": local_status,
            "renderBusy": render_busy,
            "canOptimize": can,
            "reason": reason,
            "vision": {
                "enabled": vision_enabled,
                "ready": vision_ready,
                "reason": vision_reason,
                "model": vision_model
                or (
                    self._cloud_model()
                    if provider == "cloud"
                    else str(local_status.get("modelLabel") or "")
                ),
            },
        }

    # -- cancellation ---------------------------------------------------
    def cancel(self, request_id: str = "") -> None:
        if not self._active_id:
            return
        if request_id and request_id != self._active_id:
            return
        self._cancel.set()

    def cancel_active(self, reason: str = "") -> None:
        if reason:
            log.info("cancelling active prompt request: %s", reason)
        self.cancel()

    # -- main entry -----------------------------------------------------
    def optimize(
        self,
        spec: dict[str, Any],
        brief: str,
        action: str,
        options: dict[str, Any] | None = None,
        *,
        render_busy: bool = False,
        ffmpeg: str | Path | None = None,
    ) -> dict[str, Any]:
        options = options or {}
        action = str(action or "draft")
        if action not in ACTIONS:
            raise LlmError("PROMPT_ACTION_INVALID", "未知的优化方式", action)
        if not str(brief or "").strip() and not str(options.get("existingPrompt") or "").strip():
            raise LlmError("PROMPT_EMPTY_BRIEF", "请先写一句简短描述")
        if not self._lock.acquire(blocking=False):
            raise LlmError("LLM_BUSY", "已有一个提示词生成请求在进行", "请等待完成或取消")
        request_id = f"p-{_secrets.token_hex(4)}"
        self._active_id = request_id
        self._cancel = threading.Event()
        started = time.perf_counter()
        try:
            return self._run(
                request_id,
                spec,
                brief,
                action,
                options,
                started=started,
                render_busy=render_busy,
                ffmpeg=ffmpeg,
            )
        finally:
            self._active_id = ""
            self._lock.release()

    # -- MV storyboard --------------------------------------------------
    def generate_mv_storyboard(
        self,
        payload: dict[str, Any],
        *,
        ffmpeg: str | Path | None = None,
        ffprobe: str | Path | None = None,
        extra_skill: str = "",
        extra_skill_name: str = "",
    ) -> dict[str, Any]:
        """Generate one validated MV shot JSON with the vision-capable provider."""
        audio_path = str(payload.get("audioPath") or "").strip()
        image_path = str(payload.get("imagePath") or "").strip()
        song_name = str(payload.get("songName") or "").strip()
        singer_name = str(payload.get("singerName") or "").strip() or "网络歌手"
        style = str(payload.get("style") or "").strip()
        lyrics = str(payload.get("lyrics") or "")
        if not audio_path:
            raise MvPromptError("请选择歌曲音频文件", "MV_AUDIO_REQUIRED")
        if not image_path:
            raise MvPromptError("请选择歌手形象参考图", "MV_SINGER_IMAGE_REQUIRED")
        if not song_name:
            raise MvPromptError("歌名不能为空", "MV_SONG_NAME_REQUIRED")

        config = self.settings.section("promptAssistant")
        provider = str(config.get("provider") or "off")
        status = self.status()
        if provider not in {"cloud", "local"}:
            raise MvPromptError("请先在设置中启用提示词助手（云端或本地）", "MV_LLM_NOT_CONFIGURED")
        if not status.get("vision", {}).get("ready"):
            reason = str(status.get("vision", {}).get("reason") or "当前模型不支持图像输入")
            raise MvPromptError(reason, "MV_LLM_VISION_REQUIRED")
        if not self._lock.acquire(blocking=False):
            raise MvPromptError("已有一个提示词生成请求在进行", "MV_BUSY")

        request_id = f"mv-{_secrets.token_hex(4)}"
        self._active_id = request_id
        self._cancel.clear()
        started = time.perf_counter()
        try:
            info = assetvision.probe_audio_info(Path(audio_path), ffprobe=ffprobe)
            duration = info.get("durationS")
            if not isinstance(duration, (int, float)) or float(duration) <= 0:
                raise MvPromptError(
                    "无法读取歌曲时长，请确认音频文件可用且 ffprobe 已安装",
                    "MV_AUDIO_DURATION_INVALID",
                )
            vision_config = config.get("vision") or {}
            prepared = assetvision.prepare_asset(
                {"path": image_path, "kind": "image", "name": Path(image_path).name},
                ffmpeg=ffmpeg,
                ffprobe=ffprobe,
                max_edge=assetvision.clamp_image_edge(vision_config.get("maxImageEdge")),
            )
            if not prepared.images:
                raise MvPromptError("无法读取歌手形象参考图", "MV_SINGER_IMAGE_INVALID")
            messages = build_mv_messages(
                song_name=song_name,
                singer_name=singer_name,
                style=style,
                lyrics=lyrics,
                duration_s=float(duration),
                image=prepared.images[0],
                image_name=Path(image_path).name,
                extra_skill=extra_skill,
                extra_skill_name=extra_skill_name,
            )
            timed = lyrics_have_timeline(lyrics)
            best = None
            last_content = ""
            attempts = 0
            for attempt in range(3):
                attempts = attempt + 1
                result = self._chat_mv(provider, messages, config)
                last_content = result.content
                try:
                    parsed = parse_mv_storyboard(last_content)
                    normalized = normalize_mv_storyboard(
                        parsed,
                        duration_ms=int(round(float(duration) * 1000)),
                        lyrics_timeline=timed,
                        song_name=song_name,
                        singer_name=singer_name,
                    )
                    defects = normalized.defects
                except MvPromptError as exc:
                    normalized = None
                    defects = [{"code": exc.code, "message": exc.message, "field": ""}]
                if normalized is not None and (
                    best is None or len(normalized.defects) < len(best.defects)
                ):
                    best = normalized
                if normalized is not None and not normalized.defects:
                    break
                if attempt >= 2:
                    break
                repair = repair_instruction(MvStoryboardResult(defects=defects))
                messages = [
                    *messages,
                    {"role": "assistant", "content": last_content},
                    {"role": "user", "content": repair},
                ]
            if best is None:
                raise MvPromptError("模型没有返回可解析的分镜 JSON", "MV_STORYBOARD_NOT_JSON")
            if best.defects:
                first = best.defects[0]
                # The rejected draft is the only evidence of what the model actually
                # wrote; keep a truncated copy in the log so a tag-format problem
                # (e.g. full-width `（S1）`) can be diagnosed without a rerun.
                log.warning(
                    "MV storyboard rejected after %s attempt(s): %s | draft head: %s",
                    attempts,
                    first.get("code"),
                    (last_content or "")[:3000],
                )
                raise MvPromptError(
                    "分镜 JSON 未通过校验，请重新生成",
                    "MV_STORYBOARD_INVALID",
                    f"{first.get('code')}: {first.get('field') or '-'} {first.get('message')}",
                )
            meta = result.as_meta()
            meta["elapsedMs"] = int((time.perf_counter() - started) * 1000)
            meta["attempts"] = attempts
            meta["shotCount"] = best.shot_count
            meta["warnings"] = best.warnings
            meta["skill"] = {
                "builtin": "h3-mv-spec-v2",
                "extra": extra_skill_name if extra_skill.strip() else "",
                "extraChars": len(extra_skill.strip()),
            }
            referenced = [
                key
                for key, shot in best.storyboard.items()
                if "<Picture 1>" in str(shot.get("prompt") or "")
                or "<Subject 1>" in str(shot.get("prompt") or "")
            ]
            return {
                "requestId": request_id,
                "storyboard": best.storyboard,
                "warnings": best.warnings,
                "meta": meta,
                "durationS": round(float(duration), 3),
                "shotCount": best.shot_count,
                "singerImage": {
                    "name": Path(image_path).name,
                    "sent": True,
                    "bytes": len(prepared.images[0].get("data") or b""),
                    "mime": str(prepared.images[0].get("mime") or ""),
                    "referencedShots": referenced,
                },
            }
        finally:
            self._active_id = ""
            self._lock.release()

    # -- director workbench ---------------------------------------------
    def generate_director_stage(
        self,
        payload: dict[str, Any],
        *,
        render_busy: bool = False,
        settings_section: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Run one director stage (outline/script/assets/shots/compile) once.

        The service layer owns persistence and stage gates; this method only
        performs the single-flight LLM call with parse/validate/repair retries.
        """
        from . import director_prompt

        stage = str(payload.get("stage") or "")
        if stage not in director_prompt.STAGES:
            raise LlmError("DIRECTOR_STAGE_INVALID", "未知的导演阶段", stage)
        if not settings_section:
            settings_section = payload.get("settings") if isinstance(payload.get("settings"), dict) else {}
        if not self._lock.acquire(blocking=False):
            raise LlmError("LLM_BUSY", "已有一个提示词生成请求在进行", "请等待完成或取消")
        request_id = f"dr-{_secrets.token_hex(4)}"
        self._active_id = request_id
        self._cancel = threading.Event()
        started = time.perf_counter()
        streaming = stage in {"outline", "script", "assets", "shots"}
        stage_noun = {"outline": "大纲", "script": "剧本", "assets": "资产", "shots": "分镜"}.get(stage, stage)
        thinking_level = normalize_thinking_level(payload.get("thinking"))
        if streaming:
            self._director_stream(
                payload, stage, request_id, "start", started=started, thinking=thinking_level
            )
        try:
            config = self.settings.section("promptAssistant")
            provider = str(config.get("provider") or "off")
            self._require_provider(config, provider, render_busy)
            if stage == "compile":
                result = self._run_director_compile(
                    request_id,
                    payload,
                    config,
                    provider,
                    started,
                    settings_section or {},
                    thinking_level=thinking_level,
                )
            else:
                result = self._run_director_json(
                    request_id,
                    stage,
                    payload,
                    config,
                    provider,
                    started,
                    settings_section or {},
                    thinking_level=thinking_level,
                )
            if streaming:
                self._director_stream(
                    payload,
                    stage,
                    request_id,
                    "done",
                    message=f"{stage_noun}生成完成",
                    meta=result.get("meta") if isinstance(result, dict) else None,
                    started=started,
                )
            return result
        except Exception as exc:
            if streaming:
                self._director_stream(
                    payload,
                    stage,
                    request_id,
                    "error",
                    message=str(getattr(exc, "message", "") or exc),
                    detail=str(getattr(exc, "detail", "") or ""),
                    started=started,
                )
            raise
        finally:
            self._active_id = ""
            self._lock.release()

    def _stage_local_tokens(
        self,
        messages: list[dict[str, Any]],
        config: dict[str, Any],
    ) -> int:
        """Reserve 2048 tokens for the stage JSON answer inside ``ctx``."""
        ctx = int(config.get("ctxSize") or 32768)
        prompt_tokens = sum(
            estimate_tokens(str(message.get("content") or ""))
            for message in messages
        )
        available = ctx - prompt_tokens - 2048
        if available < 1024:
            raise LlmError(
                "LLM_CONTEXT_TOO_SMALL",
                "本地模型上下文不足以生成导演阶段内容",
                f"ctx={ctx}, prompt≈{prompt_tokens}, reserve=2048",
            )
        return min(LOCAL_MAX_TOKENS, available)

    def _director_stream(
        self,
        payload: dict[str, Any],
        stage: str,
        request_id: str,
        kind: str,
        *,
        text: str = "",
        message: str = "",
        detail: str = "",
        meta: dict[str, Any] | None = None,
        started: float | None = None,
        thinking: str = "",
    ) -> None:
        """Publish one live outline token/phase over the ``director.stream`` SSE event."""
        project = payload.get("project") if isinstance(payload.get("project"), dict) else {}
        project_id = str(project.get("id") or payload.get("projectId") or "")
        if not project_id:
            return
        event: dict[str, Any] = {
            "projectId": project_id,
            "stage": stage,
            "requestId": request_id,
            "kind": kind,
        }
        if text:
            event["text"] = text
        if message:
            event["message"] = message
        if detail:
            event["detail"] = detail
        if meta:
            event["meta"] = meta
        if thinking:
            event["thinking"] = thinking
        if started is not None:
            event["elapsedMs"] = int((time.perf_counter() - started) * 1000)
        self.bus.publish("director.stream", event)

    def _director_stage_chat(
        self,
        provider: str,
        messages: list[dict[str, Any]],
        config: dict[str, Any],
        *,
        on_delta: Callable[[dict[str, str]], None] | None = None,
        thinking_level: str = "off",
    ) -> ChatResult:
        """One director stage call, reusing the configured provider."""
        cloud = config.get("cloud") or {}
        level = normalize_thinking_level(thinking_level)
        if provider == "cloud":
            base = int(cloud.get("maxTokens") or 4096)
            return self._chat(
                provider,
                messages,
                config,
                0.0,
                max_tokens=min(32768, max(8192, base)),
                temperature=0.5,
                timeout=max(300.0, float(cloud.get("timeoutS") or 180)),
                on_delta=on_delta,
                reasoning_effort="none" if level == "off" else level,
                enable_thinking=level != "off",
            )
        if self.local is None:
            raise LlmError("LLM_NOT_INSTALLED", "未配置本地 llama.cpp")
        max_tokens = self._stage_local_tokens(messages, config.get("local") or {})
        # Keep at least half of the completion budget for the JSON answer.
        budget = THINKING_BUDGET_TOKENS.get(level)
        if budget is not None:
            budget = min(budget, max(256, max_tokens // 2))
        return self._chat(
            provider,
            messages,
            config,
            0.0,
            max_tokens=max_tokens,
            temperature=0.4,
            timeout=600.0,
            on_delta=on_delta,
            enable_thinking=level != "off",
            reasoning_budget=budget,
            # Director stages share a long system prompt between requests; a
            # reused llama-server prefix cache makes the local model loop to the
            # token limit with empty content.  Skip the cache for these calls.
            prompt_cache=False,
        )

    def _run_director_json(
        self,
        request_id: str,
        stage: str,
        payload: dict[str, Any],
        config: dict[str, Any],
        provider: str,
        started: float,
        settings_section: dict[str, Any],
        *,
        thinking_level: str = "off",
    ) -> dict[str, Any]:
        from . import director_prompt

        base_messages = director_prompt.build_stage_messages(stage, payload)
        messages = base_messages
        streaming = stage in {"outline", "script", "assets", "shots"}
        stage_noun = {"outline": "大纲", "script": "剧本", "assets": "资产", "shots": "分镜"}.get(stage, stage)
        best: tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], ChatResult] | None = None
        defects: list[dict[str, Any]] = []
        attempts = 0
        for attempt in range(3):
            attempts = attempt + 1
            self._phase(request_id, "generating", f"生成{stage}…", started)
            on_delta: Callable[[dict[str, str]], None] | None = None
            buffers: dict[str, str] = {"reasoning": "", "content": ""}
            last_flush = [time.perf_counter()]

            def flush(kind: str) -> None:
                text = buffers.get(kind) or ""
                if not text:
                    return
                buffers[kind] = ""
                self._director_stream(payload, stage, request_id, kind, text=text, started=started)

            def stream_delta(delta: dict[str, str]) -> None:
                kind = str(delta.get("kind") or "content")
                if kind not in buffers:
                    kind = "content"
                buffers[kind] += str(delta.get("text") or "")
                now = time.perf_counter()
                if len(buffers[kind]) >= 120 or now - last_flush[0] >= 0.2:
                    last_flush[0] = now
                    flush(kind)

            if streaming:
                self._director_stream(
                    payload,
                    stage,
                    request_id,
                    "phase",
                    message=f"第 {attempts} 次生成{stage_noun}…",
                    started=started,
                )
                on_delta = stream_delta
            try:
                result = self._director_stage_chat(
                    provider,
                    messages,
                    config,
                    on_delta=on_delta,
                    thinking_level=thinking_level,
                )
            except LlmError as exc:
                detail = str(getattr(exc, "detail", "") or "")
                if (
                    attempt < 2
                    and stage in {"outline", "script", "assets", "shots"}
                    and "finish_reason=length" in detail
                ):
                    messages = [
                        *base_messages,
                        {
                            "role": "user",
                            "content": director_prompt.compact_retry_instruction(stage, reason="length"),
                        },
                    ]
                    if streaming:
                        self._director_stream(
                            payload,
                            stage,
                            request_id,
                            "phase",
                            message="上一次输出达到长度上限，改为更短结构重试…",
                            started=started,
                        )
                    continue
                raise
            if streaming:
                flush("reasoning")
                flush("content")
            try:
                data, defects, warnings = director_prompt.parse_stage(stage, result.content, payload)
            except director_prompt.StageParseError as exc:
                data, defects, warnings = None, [{"code": exc.code, "message": exc.message, "field": exc.field}], []
            if data is not None and (best is None or len(defects) < len(best[1])):
                best = (data, defects, warnings, result)
            if data is not None and not defects:
                break
            if data is None and attempt < 2 and stage in {"outline", "script", "assets", "shots"}:
                reason = "length" if result.finish_reason == "length" else ""
                messages = [
                    *base_messages,
                    {
                        "role": "user",
                        "content": director_prompt.compact_retry_instruction(stage, reason=reason),
                    },
                ]
                if streaming:
                    self._director_stream(
                        payload,
                        stage,
                        request_id,
                        "phase",
                        message=(
                            "上一次输出被截断，改为更短结构重试…"
                            if reason
                            else "上一次输出不是有效 JSON，改为更短结构重试…"
                        ),
                        started=started,
                    )
                continue
            if streaming:
                self._director_stream(
                    payload,
                    stage,
                    request_id,
                    "phase",
                    message=f"产物有 {len(defects) or 1} 个问题，正在修复（{attempts}/3）…",
                    started=started,
                )
            messages = [
                *messages,
                {"role": "assistant", "content": result.content},
                {"role": "user", "content": director_prompt.repair_instruction(defects)},
            ]
        if best is None:
            raise LlmError(
                "DIRECTOR_STAGE_FAILED",
                "模型没有返回可用的阶段产物",
                "; ".join(d["message"] for d in defects),
            )
        data, defects, warnings, result = best
        if stage in {"script", "assets"} and defects:
            # A script with only cut points (no episodes/scenes) or an asset
            # stage with missing prompts cannot drive the downstream stages;
            # fail loudly instead of persisting an incomplete structure.
            raise LlmError(
                "DIRECTOR_STAGE_FAILED",
                "剧本生成结果不完整" if stage == "script" else "资产抽取结果不完整",
                "; ".join(str(item.get("message") or item.get("code") or "") for item in defects),
            )
        meta = result.as_meta()
        meta["elapsedMs"] = int((time.perf_counter() - started) * 1000)
        meta["stage"] = stage
        meta["attempts"] = attempts
        return {
            "requestId": request_id,
            "stage": stage,
            "data": data,
            "defects": defects,
            "warnings": warnings,
            "meta": meta,
        }

    def _run_director_compile(
        self,
        request_id: str,
        payload: dict[str, Any],
        config: dict[str, Any],
        provider: str,
        started: float,
        settings_section: dict[str, Any],
        *,
        thinking_level: str = "off",
    ) -> dict[str, Any]:
        from . import director_lint, director_prompt
        from .prompt_h3 import validate_prompt

        plan = director_prompt.compile_plan(payload, settings_section)
        messages = plan["messages"]
        base_messages = list(messages)
        labels = plan["labels"]
        label_strings = [str(item.get("label") or "") if isinstance(item, dict) else str(item) for item in labels]
        audio_labels = [str(item) for item in plan.get("audioLabels") or []]
        seconds = float(plan["seconds"])
        shots = int(plan["shots"])
        best: tuple[dict[str, Any], ChatResult, list[Any]] | None = None
        for _attempt in range(3):
            self._phase(request_id, "generating", "编译 H3 提示词…", started)
            try:
                result = self._director_stage_chat(provider, messages, config, thinking_level=thinking_level)
            except LlmError:
                # A repair round must not throw away an already usable first
                # draft. Local models sometimes loop on the rewrite request;
                # keep the best draft and let the user edit / confirm it.
                if best is None:
                    raise
                break
            prompt = finalize(
                result.content,
                target="Ref2VA",
                seconds=seconds,
                shots=shots,
                labels=labels,
                output_language="en",
            )
            defects = list(prompt.get("defects") or [])
            lint = director_lint.lint_prompt(prompt.get("text") or "", seconds, label_strings, audio_labels)
            # The blocking lint subset runs here too, so an over-long shot or a
            # missing freeze line is repaired by the model instead of failing
            # only at the compile confirmation gate.
            retry_defects = defects + [f"{item.get('code')}: {item.get('message')}" for item in lint["fails"]]
            if best is None or len(retry_defects) < len(best[2]):
                best = (prompt, result, retry_defects)
            if not retry_defects:
                break
            repair = director_prompt.repair_instruction(retry_defects, json_only=False)
            messages = [
                *base_messages[:-1],
                {
                    "role": "user",
                    "content": f"{base_messages[-1]['content']}\n\n{repair}",
                },
            ]
        assert best is not None
        prompt, result, _retry_defects = best
        _missing, warnings = validate_prompt(
            prompt.get("text") or "",
            target="Ref2VA",
            seconds=seconds,
            shots=shots,
            labels=labels,
            output_language="en",
        )
        meta = result.as_meta()
        meta["elapsedMs"] = int((time.perf_counter() - started) * 1000)
        meta["stage"] = "compile"
        return {
            "requestId": request_id,
            "stage": "compile",
            "data": {"prompt": prompt, "warnings": warnings},
            "defects": list(prompt.get("defects") or []),
            "warnings": warnings,
            "meta": meta,
        }

    def _chat_mv(
        self,
        provider: str,
        messages: list[dict[str, Any]],
        config: dict[str, Any],
    ) -> ChatResult:
        if provider == "cloud":
            cloud = config.get("cloud") or {}
            vision = config.get("vision") or {}
            max_tokens = int(cloud.get("maxTokens") or 8192)
            return self.cloud.chat(
                messages,
                model=str(vision.get("model") or "").strip() or None,
                temperature=0.4,
                max_tokens=min(32768, max(8192, max_tokens)),
                timeout=max(300.0, float(cloud.get("timeoutS") or 300)),
                cancel=self._cancel,
            )
        if self.local is None:
            raise LlmError("LLM_NOT_INSTALLED", "未配置本地 llama.cpp")
        local = config.get("local") or {}
        return self.local.chat(
            messages,
            temperature=0.4,
            max_tokens=self._mv_local_tokens(messages, local),
            timeout=600,
            cancel=self._cancel,
            enable_thinking=False,
        )

    def _mv_local_tokens(
        self,
        messages: list[dict[str, Any]],
        config: dict[str, Any],
    ) -> int:
        ctx = int(config.get("ctxSize") or 32768)
        text_tokens = 0
        for message in messages:
            content = message.get("content")
            if isinstance(content, str):
                text_tokens += estimate_tokens(content)
            elif isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and part.get("type") == "text":
                        text_tokens += estimate_tokens(str(part.get("text") or ""))
        # Reserve room for the attached image and chat-template overhead.
        available = ctx - text_tokens - 2500
        if available < 2048:
            raise LlmError(
                "LLM_CONTEXT_TOO_SMALL",
                "本地模型上下文不足以生成 MV 分镜",
                f"ctx={ctx}, prompt≈{text_tokens}, reserve=2500",
            )
        return min(16384, available)

    # -- internals ------------------------------------------------------
    def _run(
        self,
        request_id: str,
        spec: dict[str, Any],
        brief: str,
        action: str,
        options: dict[str, Any],
        *,
        started: float,
        render_busy: bool,
        ffmpeg: str | Path | None = None,
    ) -> dict[str, Any]:
        self._phase(request_id, "prepare", "准备提示词…", started)
        prepared, _notices = prepare_spec(spec or {})
        if str(prepared.get("mode") or "") == "dub":
            return self._run_dub(
                request_id,
                prepared,
                brief,
                options,
                started=started,
                render_busy=render_busy,
                ffmpeg=ffmpeg,
            )
        if str(prepared.get("mode") or "") == "inpaint":
            return self._run_facefix(
                request_id,
                prepared,
                brief,
                options,
                started=started,
                render_busy=render_busy,
            )
        override = str(options.get("target") or "").strip()
        if override in {"T2VA", "I2VA", "FL2VA", "L2VA", "Ref2VA"}:
            target = override
        else:
            target = target_for(str(prepared.get("mode") or ""), prepared)
        if target is None:
            mode = str(prepared.get("mode") or "")
            detail = (
                "Ideogram 4.6 使用自然语言英文提示词，请直接在提示词卡手写；"
                "AI 优化只覆盖 H3 / 配音 / FaceFix"
                if mode == "ideogram"
                else "请使用 T2VA / I2VA / FL2VA / L2VA / Ref2VA 对应的模式"
            )
            raise LlmError("PROMPT_MODE_UNSUPPORTED", "当前模式不支持 H3 提示词生成", detail)
        first = bool(prepared.get("firstFrame"))
        last = bool(prepared.get("lastFrame"))
        if target == "I2VA" and not first:
            raise LlmError("PROMPT_KEYFRAME_MISSING", "I2VA 需要首帧图片", "请先添加首帧")
        if target == "L2VA" and not last:
            raise LlmError("PROMPT_KEYFRAME_MISSING", "L2VA 需要尾帧图片", "请先添加尾帧")
        if target == "FL2VA" and not (first and last):
            raise LlmError(
                "PROMPT_KEYFRAME_MISSING",
                "FL2VA 需要首帧与尾帧图片",
                "请补齐首帧和尾帧，或改用 I2VA / L2VA",
            )
        frames = int((prepared.get("output") or {}).get("frames") or 0)
        seconds = float(options.get("durationSeconds") or (frames / 24 if frames else 5))
        shots = max(1, int(options.get("shots") or 1))
        labels = labels_for(prepared, target)
        asset_briefs, briefs_truncated = sanitize_asset_briefs(
            options.get("assetBriefs"), labels
        )
        asset_text = format_asset_briefs(asset_briefs)

        config = self.settings.section("promptAssistant")
        provider = str(config.get("provider") or "off")
        output_language = _resolve_output_language(config, options)
        self._require_provider(config, provider, render_busy)

        compact = self._should_compact(
            config, provider, target, brief, options, extra=asset_text
        )
        messages = build_messages(
            target,
            prepared,
            brief,
            action,
            seconds=seconds,
            shots=shots,
            compact=compact,
            existing=str(options.get("existingPrompt") or ""),
            labels=labels,
            asset_briefs=asset_briefs,
            output_language=output_language,
        )
        self._phase(request_id, "generating", "生成提示词…", started)
        result = self._chat(provider, messages, config, started)
        prompt = finalize(
            result.content,
            target=target,
            seconds=seconds,
            shots=shots,
            labels=labels,
            output_language=output_language,
        )
        repaired = False
        # Retry while the answer is structurally unusable (missing sections or
        # broken format tokens). Small local models often need a second pass;
        # keep whichever attempt has fewer defects instead of the last one.
        for _attempt in range(MAX_REPAIR_ATTEMPTS):
            defects = list(prompt.get("defects") or [])
            if not defects:
                break
            self._phase(request_id, "repairing", "补齐缺失字段…", started)
            repair_messages = [
                *messages,
                {"role": "assistant", "content": result.content},
                {
                    "role": "user",
                    "content": _repair_text(
                        defects,
                        output_language=output_language,
                        truncated=result.finish_reason == "length",
                    ),
                },
            ]
            repaired_result = self._chat(provider, repair_messages, config, started)
            repaired_prompt = finalize(
                repaired_result.content,
                target=target,
                seconds=seconds,
                shots=shots,
                labels=labels,
                output_language=output_language,
            )
            repaired = True
            if len(repaired_prompt.get("defects") or []) <= len(defects):
                prompt = repaired_prompt
                result = repaired_result
            if not repaired_prompt.get("defects"):
                break

        # Last resort for local models: the full skill guide can drown a small
        # model. Retry once from scratch with the compact contract instead of
        # handing the user a structurally invalid prompt.
        if prompt.get("defects") and provider == "local" and not compact:
            self._phase(request_id, "repairing", "用精简契约重试…", started)
            compact_messages = build_messages(
                target,
                prepared,
                brief,
                action,
                seconds=seconds,
                shots=shots,
                compact=True,
                existing=str(options.get("existingPrompt") or ""),
                labels=labels,
                asset_briefs=asset_briefs,
                output_language=output_language,
            )
            compact_result = self._chat(provider, compact_messages, config, started)
            compact_prompt = finalize(
                compact_result.content,
                target=target,
                seconds=seconds,
                shots=shots,
                labels=labels,
                output_language=output_language,
            )
            if len(compact_prompt.get("defects") or []) < len(prompt.get("defects") or []):
                prompt = compact_prompt
                result = compact_result
                repaired = True

        elapsed = int((time.perf_counter() - started) * 1000)
        meta = result.as_meta()
        meta["elapsedMs"] = elapsed
        meta["repaired"] = repaired
        meta["assetsUsed"] = len(asset_briefs)
        meta["assetBriefsTruncated"] = briefs_truncated
        meta["outputLanguage"] = output_language
        self._phase(request_id, "done", "生成完成", started)
        return {"requestId": request_id, "prompt": prompt, "meta": meta}

    # -- dub soundtrack prompts ----------------------------------------
    def _run_dub(
        self,
        request_id: str,
        prepared: dict[str, Any],
        brief: str,
        options: dict[str, Any],
        *,
        started: float,
        render_busy: bool,
        ffmpeg: str | Path | None,
    ) -> dict[str, Any]:
        """Rewrite a dubbing brief into the ``--dub`` soundtrack prompt.

        ``--dub`` locks the picture and regenerates only audio, so this path has
        no H3 fields, reference labels or keyframes: one compact sound paragraph
        per the spec digest in ``app/prompt_dub.py``.
        """
        config = self.settings.section("promptAssistant")
        provider = str(config.get("provider") or "off")
        output_language = _resolve_output_language(config, options)
        self._require_provider(config, provider, render_busy)

        existing = str(options.get("existingPrompt") or "").strip()
        if not existing:
            existing = " ".join(str(brief or "").split())
        if not existing:
            raise LlmError(
                "PROMPT_EMPTY_BRIEF",
                "请先在提示词框写一句描述",
                "配音优化需要一段声音描述作为输入",
            )

        source = str((prepared.get("dub") or {}).get("source") or "").strip()
        seconds = self._dub_seconds(options, source, ffmpeg)
        messages = prompt_dub.build_messages(
            existing=existing,
            seconds=seconds,
            source_name=Path(source).name if source else "",
            output_language=output_language,
        )
        self._phase(request_id, "generating", "生成配音提示词…", started)
        result = self._chat(provider, messages, config, started)
        prompt = prompt_dub.finalize(
            result.content, seconds=seconds, output_language=output_language
        )
        if not prompt["text"].strip():
            raise LlmError(
                "PROMPT_EMPTY_RESULT",
                "模型没有返回可用提示词",
                "请重试，或换一个模型 / 调高本地上下文",
            )

        repaired = False
        if prompt_dub.needs_dialogue_repair(prompt["warnings"]) and MAX_REPAIR_ATTEMPTS:
            self._phase(request_id, "repairing", "补齐台词标签…", started)
            repair_messages = [
                *messages,
                {"role": "assistant", "content": result.content},
                {
                    "role": "user",
                    "content": (
                        "Your previous answer described speech but was missing the required "
                        "<d>[Language] ... </d> dialogue tags (and stable (S1)/(S2) speaker ids). "
                        "Rewrite the complete prompt, keep the same content, and put every spoken "
                        "line inside <d>[Language] ... </d> with the delivery described outside it. "
                        "Return prompt text only."
                    ),
                },
            ]
            repaired_result = self._chat(provider, repair_messages, config, started)
            repaired_prompt = prompt_dub.finalize(
                repaired_result.content, seconds=seconds, output_language=output_language
            )
            if len(repaired_prompt["warnings"]) < len(prompt["warnings"]):
                prompt = repaired_prompt
                result = repaired_result
                repaired = True

        elapsed = int((time.perf_counter() - started) * 1000)
        meta = result.as_meta()
        meta["elapsedMs"] = elapsed
        meta["repaired"] = repaired
        meta["assetsUsed"] = 0
        meta["assetBriefsTruncated"] = False
        meta["outputLanguage"] = output_language
        meta["dub"] = {"durationSeconds": seconds, "source": source}
        self._phase(request_id, "done", "生成完成", started)
        return {"requestId": request_id, "prompt": prompt, "meta": meta}

    # -- localized inpainting / FaceFix prompts -------------------------
    def _run_facefix(
        self,
        request_id: str,
        prepared: dict[str, Any],
        brief: str,
        options: dict[str, Any],
        *,
        started: float,
        render_busy: bool,
    ) -> dict[str, Any]:
        """Rewrite a draft into a prompt for the masked region only.

        ``--canvas`` + ``--mask`` lock every untouched pixel and ``--facefix``
        crops the mask bbox, so this path has no H3 fields, reference labels or
        keyframes: one compact detail paragraph per ``app/prompt_facefix.py``.
        """
        config = self.settings.section("promptAssistant")
        provider = str(config.get("provider") or "off")
        output_language = _resolve_output_language(config, options)
        self._require_provider(config, provider, render_busy)

        existing = str(options.get("existingPrompt") or "").strip()
        if not existing:
            existing = " ".join(str(brief or "").split())
        if not existing:
            raise LlmError(
                "PROMPT_EMPTY_BRIEF",
                "请先写一句简短描述",
                "人脸修复提示词需要一段描述作输入",
            )

        section = prepared.get("inpaint") or {}
        canvas = str(section.get("canvas") or "").strip()
        canvas_kind = "video" if inpaint.canvas_is_video(canvas) else "image"
        facefix = bool(section.get("facefix"))
        try:
            denoise = float(section.get("denoise"))
        except (TypeError, ValueError):
            denoise = None

        messages = prompt_facefix.build_messages(
            existing=existing,
            canvas_kind=canvas_kind,
            facefix=facefix,
            denoise=denoise,
            image_refs=sum(
                1
                for item in prepared.get("refs") or []
                if isinstance(item, dict) and str(item.get("kind") or "image") == "image"
            ),
            refmods=len(prepared.get("refmods") or []),
            output_language=output_language,
        )
        self._phase(request_id, "generating", "生成人脸修复提示词…", started)
        result = self._chat(provider, messages, config, started)
        prompt = prompt_facefix.finalize(result.content)
        if not str(prompt.get("text") or "").strip():
            raise LlmError(
                "PROMPT_EMPTY_RESULT",
                "模型没有返回可用提示词",
                "请重试，或换一个模型 / 调高本地上下文",
            )

        elapsed = int((time.perf_counter() - started) * 1000)
        meta = result.as_meta()
        meta["elapsedMs"] = elapsed
        meta["repaired"] = False
        meta["assetsUsed"] = 0
        meta["assetBriefsTruncated"] = False
        meta["mode"] = "inpaint"
        meta["outputLanguage"] = output_language
        meta["inpaint"] = {
            "canvasKind": canvas_kind,
            "facefix": facefix,
            "denoise": denoise,
        }
        self._phase(request_id, "done", "生成完成", started)
        return {"requestId": request_id, "prompt": prompt, "meta": meta}

    def _dub_seconds(
        self,
        options: dict[str, Any],
        source: str,
        ffmpeg: str | Path | None,
    ) -> float | None:
        """Dialogue budget anchor: caller hint → ffprobe → unknown."""
        try:
            hinted = float(options.get("durationSeconds") or 0)
        except (TypeError, ValueError):
            hinted = 0.0
        if hinted > 0:
            return hinted
        if not source:
            return None
        path = Path(source)
        if not path.is_file():
            return None
        info = media.probe_video(path, ffprobe=_ffprobe_for(ffmpeg))
        try:
            duration = float(info.get("durationS") or 0)
        except (TypeError, ValueError):
            return None
        return duration if duration > 0 else None

    def _require_provider(
        self,
        config: dict[str, Any],
        provider: str,
        render_busy: bool,
    ) -> None:
        """Raise the same configuration errors for every generation path."""
        if provider == "off":
            raise LlmError("LLM_DISABLED", "提示词助手未启用", "请在设置 → 提示词助手启用")
        if provider == "local":
            if render_busy:
                raise LlmError(
                    "LLM_RENDER_BUSY",
                    "渲染任务进行中，本地模型暂不可用",
                    "可切换到云端或等待渲染结束",
                )
            if self.local is None:
                raise LlmError("LLM_NOT_INSTALLED", "未配置本地 llama.cpp")
            return
        if not self.cloud.configured():
            raise LlmError("LLM_NOT_CONFIGURED", "尚未配置云端模型", "请在设置中填写 Base URL 与模型名")

    # -- asset understanding -------------------------------------------
    def understand_asset(
        self,
        spec: dict[str, Any],
        label: str,
        *,
        note: str = "",
        force: bool = False,
        ffmpeg: str | Path | None = None,
        allowed: Callable[[str], bool] | None = None,
        render_busy: bool = False,
        output_language: str = "",
    ) -> dict[str, Any]:
        """Describe one reference asset from the current draft.

        The caller (the HTTP layer) owns the media allow-list; this method keeps
        the same single-flight lock as ``optimize`` because both use one local
        llama-server and should never overlap.
        """
        if not self._lock.acquire(blocking=False):
            raise LlmError("LLM_BUSY", "已有一个提示词生成请求在进行", "请等待完成或取消")
        request_id = f"a-{_secrets.token_hex(4)}"
        self._active_id = request_id
        self._cancel = threading.Event()
        started = time.perf_counter()
        try:
            return self._understand_asset(
                spec,
                label,
                note=note,
                force=force,
                ffmpeg=ffmpeg,
                allowed=allowed,
                render_busy=render_busy,
                output_language=output_language,
                started=started,
            )
        finally:
            self._active_id = ""
            self._lock.release()

    def _understand_asset(
        self,
        spec: dict[str, Any],
        label: str,
        *,
        note: str,
        force: bool,
        ffmpeg: str | Path | None,
        allowed: Callable[[str], bool] | None,
        render_busy: bool,
        started: float,
        output_language: str = "",
    ) -> dict[str, Any]:
        prepared, _ = prepare_spec(spec or {})
        target = target_for(str(prepared.get("mode") or ""), prepared)
        if target is None:
            raise LlmError(
                "PROMPT_MODE_UNSUPPORTED",
                "当前模式不支持素材理解",
                "请使用 T2VA / I2VA / FL2VA / L2VA / Ref2VA 对应的模式",
            )
        assets = assetvision.reference_assets(prepared, target)
        asset = assetvision.find_asset(assets, label)
        if asset is None:
            raise LlmError(
                "ASSET_LABEL_UNKNOWN",
                "当前草稿没有这个参考素材",
                str(label or ""),
            )
        path = Path(asset.get("path") or "")
        if allowed is not None and not allowed(str(path)):
            raise LlmError(
                "ASSET_PATH_FORBIDDEN",
                "该素材不在允许的范围内",
                "请在工作台重新选择该素材后再试",
            )
        if not path.is_file():
            raise LlmError("ASSET_NOT_FOUND", "素材文件不存在", str(path))

        config = self.settings.section("promptAssistant")
        provider = str(config.get("provider") or "off")
        output_language = _resolve_output_language(
            config, {"outputLanguage": output_language}
        )
        if provider == "off":
            raise LlmError("LLM_DISABLED", "提示词助手未启用", "请在设置 → 提示词助手启用")
        vision = config.get("vision") or {}
        if not bool(vision.get("enabled", True)):
            raise LlmError(
                "ASSET_VISION_UNAVAILABLE",
                "素材理解已关闭",
                "请在设置 → 提示词助手开启素材理解",
            )
        if provider == "local":
            if render_busy:
                raise LlmError(
                    "LLM_RENDER_BUSY",
                    "渲染任务进行中，本地模型暂不可用",
                    "可切换到云端或等待渲染结束",
                )
            if self.local is None:
                raise LlmError("LLM_NOT_INSTALLED", "未配置本地 llama.cpp")
            local_status = self.local.status()
            if local_status.get("visionReady"):
                pass
            elif local_status.get("state") == "ready":
                raise LlmError(
                    "ASSET_VISION_UNAVAILABLE",
                    "本地模型未加载 mmproj",
                    "请在设置 → 提示词助手开启「加载 mmproj」，然后重启本地模型",
                )
            elif not (
                local_status.get("useMmproj") and local_status.get("mmprojAvailable")
            ):
                if local_status.get("useMmproj"):
                    raise LlmError(
                        "ASSET_VISION_UNAVAILABLE",
                        "没有找到可用的 mmproj 文件",
                        "请在设置 → 提示词助手 → 本地 llama.cpp 选择正确的 mmproj 模型文件",
                    )
                raise LlmError(
                    "ASSET_VISION_UNAVAILABLE",
                    "本地模型未启用 mmproj",
                    "请在设置 → 提示词助手开启「加载 mmproj」；素材理解会用 mmproj 启动本地模型",
                )
            # Otherwise the server is stopped/failed but configured for vision:
            # local.chat() will start it with --mmproj via ensure_ready().
        elif not self.cloud.configured():
            raise LlmError(
                "LLM_NOT_CONFIGURED",
                "尚未配置云端模型",
                "请在设置中填写 Base URL 与模型名",
            )

        note = " ".join(str(note or "").split())[:1000]
        if asset["kind"] == "audio":
            info = assetvision.probe_audio_info(path, ffprobe=_ffprobe_for(ffmpeg))
            text, warnings = assetvision.audio_description(asset, info, note)
            return {
                "asset": {
                    "label": asset["label"],
                    "kind": asset["kind"],
                    "name": asset["name"],
                    "path": str(path),
                    "text": text,
                    "cached": False,
                    "frames": 0,
                    "model": "",
                    "warnings": warnings,
                    "meta": {
                        "provider": "none",
                        "elapsedMs": int((time.perf_counter() - started) * 1000),
                        "outputLanguage": output_language,
                        "audio": info,
                    },
                }
            }

        max_edge = assetvision.clamp_image_edge(vision.get("maxImageEdge"))
        video_frames = assetvision.clamp_video_frames(vision.get("videoFrames"))
        model_label = self._vision_model_label(provider, vision, local_status=None)
        try:
            key = assetvision.cache_key(
                path,
                kind=asset["kind"],
                model=model_label,
                max_edge=max_edge,
                video_frames=video_frames,
                output_language=output_language,
            )
        except OSError as exc:
            raise LlmError("ASSET_NOT_FOUND", "无法读取素材文件", str(exc)) from exc
        if not force:
            cached = assetvision.load_cached(self.cache_dir, key)
            if cached:
                return {
                    "asset": {
                        "label": asset["label"],
                        "kind": asset["kind"],
                        "name": asset["name"],
                        "path": str(path),
                        "text": str(cached.get("text") or ""),
                        "cached": True,
                        "frames": int(cached.get("frames") or 0),
                        "model": str(cached.get("model") or model_label),
                        "warnings": list(cached.get("warnings") or []),
                        "meta": {
                            "provider": str(cached.get("provider") or ""),
                            "elapsedMs": 0,
                            "outputLanguage": output_language,
                            "facts": cached.get("facts") or {},
                        },
                    }
                }

        prepared_asset = assetvision.prepare_asset(
            asset,
            ffmpeg=ffmpeg,
            ffprobe=_ffprobe_for(ffmpeg),
            max_edge=max_edge,
            video_frames=video_frames,
        )
        messages = assetvision.build_understanding_messages(
            asset,
            prepared_asset.images,
            note,
            output_language=output_language,
        )
        max_tokens = (
            assetvision.VISION_MAX_TOKENS
            if asset["kind"] == "video"
            else 1000
        )
        result = self._chat_vision(provider, messages, vision, max_tokens=max_tokens)
        parsed = assetvision.parse_understanding(result.content)
        warnings = list(prepared_asset.warnings)
        if (not parsed["json_valid"] or not parsed["summary"]) and (
            result.finish_reason == "length"
            or result.content.lstrip().startswith("{")
        ):
            compact_messages = assetvision.build_understanding_messages(
                asset,
                prepared_asset.images,
                note,
                compact=True,
                output_language=output_language,
            )
            retry_result = self._chat_vision(
                provider,
                compact_messages,
                vision,
                max_tokens=assetvision.VISION_RETRY_MAX_TOKENS,
            )
            retry_parsed = assetvision.parse_understanding(retry_result.content)
            if retry_parsed["summary"]:
                parsed = retry_parsed
                result = retry_result
                warnings.append("首次返回的 JSON 被截断，已用精简格式重试")
                if not retry_parsed["json_valid"]:
                    warnings.append("模型返回的 JSON 仍不完整，已提取可读描述")
        if not parsed["summary"]:
            raise LlmError(
                "ASSET_UNDERSTANDING_EMPTY",
                "模型返回的素材描述不完整",
                "请重试；视频素材可在设置里减少抽帧数",
            )
        elapsed = int((time.perf_counter() - started) * 1000)
        assetvision.save_cached(
            self.cache_dir,
            key,
            {
                "path": str(path),
                "kind": asset["kind"],
                "model": result.model or model_label,
                "text": parsed["summary"],
                "facts": parsed["facts"],
                "frames": len(prepared_asset.images),
                "warnings": warnings,
                "provider": result.provider,
                "outputLanguage": output_language,
            },
        )
        meta = result.as_meta()
        meta["elapsedMs"] = elapsed
        meta["outputLanguage"] = output_language
        meta["facts"] = parsed["facts"]
        meta["asset"] = prepared_asset.meta
        return {
            "asset": {
                "label": asset["label"],
                "kind": asset["kind"],
                "name": asset["name"],
                "path": str(path),
                "text": parsed["summary"],
                "cached": False,
                "frames": len(prepared_asset.images),
                "model": result.model or model_label,
                "warnings": warnings,
                "meta": meta,
            }
        }

    def _vision_model_label(
        self,
        provider: str,
        vision: dict[str, Any],
        *,
        local_status: dict[str, Any] | None,
    ) -> str:
        override = str(vision.get("model") or "").strip()
        if override:
            return override
        if provider == "cloud":
            return self._cloud_model()
        if local_status is None and self.local is not None:
            local_status = self.local.status()
        return str((local_status or {}).get("modelLabel") or "")

    def _cloud_model(self) -> str:
        """Read the configured cloud model without assuming a provider shape."""
        try:
            return str(self.cloud.model())
        except Exception:  # noqa: BLE001 - fake providers in tests may be minimal
            try:
                return str(self.cloud.public().get("model") or "")
            except Exception:  # noqa: BLE001
                return ""

    def _chat_vision(
        self,
        provider: str,
        messages: list[dict[str, Any]],
        vision: dict[str, Any],
        *,
        max_tokens: int = assetvision.VISION_MAX_TOKENS,
    ) -> ChatResult:
        if provider == "cloud":
            return self.cloud.chat(
                messages,
                model=str(vision.get("model") or "").strip() or None,
                temperature=0.2,
                max_tokens=int(max_tokens),
                timeout=float(vision.get("timeoutS") or 120),
                cancel=self._cancel,
            )
        if self.local is None:
            raise LlmError("LLM_NOT_INSTALLED", "未配置本地 llama.cpp")
        return self.local.chat(
            messages,
            temperature=0.2,
            max_tokens=int(max_tokens),
            timeout=300,
            cancel=self._cancel,
            enable_thinking=False,
        )

    def _chat(
        self,
        provider: str,
        messages: list[dict[str, Any]],
        config: dict[str, Any],
        started: float,
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
        timeout: float | None = None,
        on_delta: Callable[[dict[str, str]], None] | None = None,
        enable_thinking: bool | None = None,
        reasoning_effort: str | None = None,
        reasoning_budget: int | None = None,
        prompt_cache: bool | None = None,
    ) -> ChatResult:
        cloud = config.get("cloud") or {}
        local = config.get("local") or {}
        if self._cancel.is_set():
            raise LlmError("LLM_CANCELLED", "已取消生成")
        if provider == "cloud":
            return self.cloud.chat(
                messages,
                temperature=cloud.get("temperature", 0.6) if temperature is None else temperature,
                max_tokens=cloud.get("maxTokens", 4096) if max_tokens is None else max_tokens,
                timeout=cloud.get("timeoutS", 180) if timeout is None else timeout,
                cancel=self._cancel,
                on_delta=on_delta,
                reasoning_effort=reasoning_effort,
                enable_thinking=enable_thinking,
            )
        if self.local is None:
            raise LlmError("LLM_NOT_INSTALLED", "未配置本地 llama.cpp")
        return self.local.chat(
            messages,
            temperature=LOCAL_TEMPERATURE if temperature is None else temperature,
            max_tokens=self._local_max_tokens(messages, local) if max_tokens is None else max_tokens,
            timeout=300 if timeout is None else timeout,
            cancel=self._cancel,
            on_delta=on_delta,
            enable_thinking=enable_thinking,
            reasoning_budget=reasoning_budget,
            prompt_cache=prompt_cache,
        )

    def _local_max_tokens(
        self,
        messages: list[dict[str, Any]],
        config: dict[str, Any],
    ) -> int:
        """Leave room for the prompt inside ``ctx`` and cap at 16K."""
        ctx = int(config.get("ctxSize") or 32768)
        prompt_tokens = sum(
            estimate_tokens(str(message.get("content") or ""))
            for message in messages
        )
        available = ctx - prompt_tokens - 512
        if available < 1024:
            raise LlmError(
                "LLM_CONTEXT_TOO_SMALL",
                "本地模型上下文不足以生成提示词",
                f"ctx={ctx}, prompt≈{prompt_tokens}, reserve=512",
            )
        return min(LOCAL_MAX_TOKENS, available)

    def _should_compact(
        self,
        config: dict[str, Any],
        provider: str,
        target: str,
        brief: str,
        options: dict[str, Any],
        *,
        extra: str = "",
    ) -> bool:
        guide = load_skill(target, compact=False)
        budget_text = brief + ("\n" + extra if extra else "")
        max_tokens = int((config.get("cloud") or {}).get("maxTokens") or 4096)
        if provider == "cloud":
            full = (config.get("defaults") or {}).get("fullGuide", True)
            return not bool(full) or not fits_context(
                system=guide, brief=budget_text, max_tokens=max_tokens, ctx=64_000
            )
        ctx = int((config.get("local") or {}).get("ctxSize") or 32768)
        return not fits_context(
            system=guide,
            brief=budget_text,
            max_tokens=LOCAL_MAX_TOKENS,
            ctx=ctx,
        )

    def _phase(self, request_id: str, phase: str, message: str, started: float) -> None:
        self.bus.publish(
            "prompt.state",
            {
                "requestId": request_id,
                "phase": phase,
                "message": message,
                "elapsedMs": int((time.perf_counter() - started) * 1000),
            },
        )


def _resolve_output_language(
    config: dict[str, Any],
    options: dict[str, Any],
) -> str:
    """Per-request option → legacy option → saved default → English."""
    for key in ("outputLanguage", "language"):
        raw = options.get(key)
        if raw is not None and str(raw).strip():
            return normalize_output_language(raw)
    defaults = config.get("defaults") or {}
    return normalize_output_language(defaults.get("language"))


def _repair_text(
    defects: list[str],
    *,
    output_language: str,
    truncated: bool,
) -> str:
    """Second-pass instruction: fix only the listed structural defects."""
    lines = ["Your previous answer had these defects:"]
    lines.extend(f"- {item}" for item in defects)
    lines.extend(
        [
            "",
            "Rewrite the COMPLETE prompt, keep the same content and the same language, "
            "fix only these defects. Use the exact English field headers and format "
            "tokens; do not add commentary.",
        ]
    )
    if normalize_output_language(output_language) == "zh":
        lines.append("Keep all descriptive field content in Simplified Chinese.")
    if truncated:
        lines.append(
            "Your previous answer was cut off by the output token limit; be concise "
            "(about 40-80 Chinese characters or 60-100 English words per field)."
        )
    lines.append("Return prompt text only.")
    return "\n".join(lines)



def _ffprobe_for(ffmpeg: str | Path | None) -> Path | None:
    """Use the ffprobe shipped next to the resolved ffmpeg when possible."""
    if not ffmpeg:
        return None
    candidate = Path(ffmpeg).with_name("ffprobe.exe" if os.name == "nt" else "ffprobe")
    return candidate if candidate.is_file() else None
