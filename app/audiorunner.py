"""Serial audio job runner for audio.cpp.

This is intentionally a sibling of :class:`app.runner.JobRunner` rather than a
second ad-hoc subprocess call: it shares the same job store, SSE bus, Windows
Job Object cancellation and GPU lock.  The tela runner knows nothing about
audio.cpp, so this module owns extraction, argv execution and the final
``<output>/audio/...`` layout.
"""

from __future__ import annotations

import logging
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import paths
from .audio import (
    AudioError,
    align_srt_from_file,
    build_align_argv,
    build_asr_argv,
    build_clone_argv,
    extract_audio,
    lyric_lines,
    normalize_language,
    require_model,
    resolve_clone_model,
    resolve_models,
    sanitize_asr_text,
    source_duration,
    source_has_audio,
    srt_from_words_file,
    validate_clone_text,
    validate_duration_factor,
    validate_emo_alpha,
    validate_emo_text,
    validate_emo_vector,
    validate_instruct,
    validate_reference,
    validate_reference_text,
    validate_source,
    validate_style_prefix,
    write_srt,
    CLONE_LANGUAGES,
    ASR_LANGUAGES,
    MAX_LYRIC_CHARS,
    MAX_LYRIC_LINES,
    VOXCPM2_FAMILY,
)
from .command import format_command_line
from .events import EventBus
from .jobs import JobError, JobStore, new_job_id
from .util import CREATE_NO_WINDOW, atomic_write_json, now_iso, remove_tree_safe
from .winjob import JobObject as _JobObject

log = logging.getLogger(__name__)

LOG_FLUSH_INTERVAL = 0.1
LOG_BATCH_MAX = 40
CANCEL_GRACE_S = 3.0
TASKKILL_GRACE_S = 2.0

ASR_KIND = "audio-asr"
CLONE_KIND = "audio-clone"

# Files an audio job may expose for preview / save.  A fixed whitelist keeps the
# job-id-derived paths from becoming an arbitrary file read/write primitive.
AUDIO_JOB_FILES = frozenset(
    {
        "source.wav",
        "reference.wav",
        "output.wav",
        "transcript.txt",
        "transcript.srt",
        "meta.json",
    }
)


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


def _audio_error(message: str, code: str, detail: str = "") -> dict[str, Any]:
    return {"code": code, "message": message, "detail": detail}


def diagnose_audio(exit_code: int, log_text: str) -> dict[str, Any]:
    lowered = log_text.lower()
    detail = log_text.strip()[-1200:]
    if "audiovae encoder sample capacity exceeded" in lowered:
        return _audio_error(
            "参考音频超过 VoxCPM2 的编码容量",
            "AUDIO_REFERENCE_TOO_LONG",
            "VoxCPM2 建议使用 5–15 秒参考音频；请裁剪参考音频后重试。",
        )
    if "cuda" in lowered and ("out of memory" in lowered or "alloc" in lowered):
        return _audio_error("音频推理显存不足", "AUDIO_CUDA_OOM", detail)
    if "failed to load" in lowered or "error loading" in lowered or "cannot load" in lowered:
        return _audio_error("音频模型加载失败", "AUDIO_MODEL_LOAD_FAILED", detail)
    if "model" in lowered and "not found" in lowered:
        return _audio_error("找不到音频模型", "AUDIO_MODEL_MISSING", detail)
    if "no audio" in lowered or "audio stream" in lowered:
        return _audio_error("输入文件没有可用音轨", "AUDIO_NO_AUDIO", detail)
    return _audio_error(
        "audio.cpp 执行失败",
        "AUDIO_JOB_FAILED",
        detail or f"退出码 {exit_code}",
    )


class AudioRunner:
    """Runs one audio job at a time, serialized with tela renders by gpu_lock."""

    def __init__(
        self,
        *,
        store: JobStore,
        bus: EventBus,
        deps: Any,
        settings: Any,
        ffmpeg_provider: Callable[[], str | None],
        ffprobe_provider: Callable[[], str | None],
        gpu_lock: threading.Lock,
        before_start: Callable[[], None] | None = None,
    ) -> None:
        self.store = store
        self.bus = bus
        self.deps = deps
        self.settings = settings
        self._ffmpeg = ffmpeg_provider
        self._ffprobe = ffprobe_provider
        self._gpu_lock = gpu_lock
        self._before_start = before_start or (lambda: None)
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._process: subprocess.Popen[str] | None = None
        self._job_object: _JobObject | None = None
        self._current: str | None = None
        self._cancel_requested = threading.Event()
        self._stopping = False

    # -- lifecycle -------------------------------------------------------
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stopping = False
        self._thread = threading.Thread(target=self._worker, name="audio-runner", daemon=True)
        self._thread.start()

    def shutdown(self, *, timeout: float = 10.0) -> None:
        self._stopping = True
        if self._current:
            try:
                self.cancel(self._current)
            except JobError:
                pass
        self._queue.put(None)
        if self._thread:
            self._thread.join(timeout=timeout)

    def active_job_id(self) -> str | None:
        return self._current

    # -- public submit ---------------------------------------------------
    def submit_asr(
        self,
        source_path: str,
        *,
        language: str = "auto",
        output_format: str = "text",
        title: str = "",
        lyrics_text: str = "",
    ) -> dict[str, Any]:
        try:
            source = validate_source(source_path)
            lang = normalize_language(language, allowed=ASR_LANGUAGES)
            lines = lyric_lines(lyrics_text)
            aligning = bool(lines)
            if not str(lyrics_text or "").strip():
                lines = []
            fmt = str(output_format or "text").strip().lower()
            if fmt not in {"text", "srt"}:
                raise AudioError("输出格式只能是纯文本或 SRT", "AUDIO_FORMAT_INVALID")
            if aligning:
                # Alignment always answers with per-line cue times, so SRT is the
                # only meaningful output no matter what the caller asked for.
                fmt = "srt"
            if not self._ffmpeg():
                raise AudioError("需要 FFmpeg 来提取音频", "AUDIO_FFMPEG_MISSING")
            if not source_has_audio(self._ffprobe(), source):
                raise AudioError("输入文件没有可用音轨", "AUDIO_NO_AUDIO", str(source))
            dep, models = self._preflight("asr")
            if aligning:
                require_model(models, "aligner")
                if lang == "auto":
                    raise AudioError(
                        "歌词对齐需要选择对齐器支持的语言",
                        "AUDIO_ALIGN_LANGUAGE_REQUIRED",
                        "可选：" + ", ".join(sorted(ASR_LANGUAGES - {"auto"})),
                    )
                if len(lines) > MAX_LYRIC_LINES:
                    raise AudioError(
                        f"歌词行数过多（{len(lines)} 行，上限 {MAX_LYRIC_LINES}）",
                        "AUDIO_LYRICS_TOO_LONG",
                    )
                if sum(len(line) for line in lines) > MAX_LYRIC_CHARS:
                    raise AudioError(
                        f"歌词字数过多（上限 {MAX_LYRIC_CHARS} 字）",
                        "AUDIO_LYRICS_TOO_LONG",
                    )
            elif fmt == "srt":
                require_model(models, "aligner")
                if lang == "auto":
                    raise AudioError(
                        "SRT 模式需要选择对齐器支持的语言",
                        "AUDIO_SRT_LANGUAGE_REQUIRED",
                        "可选：" + ", ".join(sorted(ASR_LANGUAGES - {"auto"})),
                    )
            return self._enqueue(
                kind=ASR_KIND,
                spec={
                    "kind": ASR_KIND,
                    "mode": ASR_KIND,
                    "task": "align" if aligning else "asr",
                    "sourcePath": str(source),
                    "language": lang,
                    "outputFormat": fmt,
                    "lyricsText": "\n".join(lines) if aligning else "",
                    "lyricsLines": len(lines) if aligning else 0,
                    "model": models["asr"].argument.as_posix(),
                    "aligner": (
                        models["aligner"].argument.as_posix()
                        if aligning or fmt == "srt"
                        else ""
                    ),
                    "backend": str(dep.extra.get("backend") or "cpu").lower(),
                },
                title=title
                or (f"歌词对齐 · {source.stem}" if aligning else f"语音识别 · {source.stem}"),
                dep=dep,
                models=models,
                primary_name="transcript.txt" if fmt == "text" else "transcript.srt",
                category="asr",
            )
        except AudioError as exc:
            raise JobError(exc.message, exc.code, exc.detail) from exc

    def submit_clone(
        self,
        reference_path: str,
        text: str,
        *,
        language: str = "auto",
        title: str = "",
        seed: int | None = None,
        model: str = "",
        reference_text: str = "",
        emo_text: str = "",
        emo_vector: list[float] | None = None,
        emo_alpha: float | None = None,
        use_random: bool = False,
        duration_factor: float | None = None,
        instruct: str = "",
        style_prefix: str = "",
    ) -> dict[str, Any]:
        try:
            reference = validate_reference(reference_path)
            value = validate_clone_text(text)
            reference_value = validate_reference_text(reference_text)
            emo_text_value = validate_emo_text(emo_text)
            emo_vector_value = validate_emo_vector(emo_vector)
            emo_alpha_value = validate_emo_alpha(emo_alpha)
            duration_factor_value = validate_duration_factor(duration_factor)
            instruct_value = validate_instruct(instruct)
            style_prefix_value = validate_style_prefix(style_prefix)
            # Emotion text and vector are mutually exclusive (upstream API and
            # the UI treat them as alternative sources).  Reject the ambiguous
            # combination at the API boundary instead of silently picking one;
            # ``build_clone_argv`` still keeps the vector if a stored spec has
            # both (for example an imported old job).
            if emo_text_value and emo_vector_value:
                raise AudioError(
                    "情感描述（emoText）与情感向量（emoVector）不能同时设置",
                    "AUDIO_EMO_SOURCE_CONFLICT",
                )
            if not self._ffmpeg():
                raise AudioError("需要 FFmpeg 来规范化参考音色", "AUDIO_FFMPEG_MISSING")
            dep, models = self._preflight("clone", model=model)
            clone = models["clone"]
            # Older checkpoints did not embed language lists; the original
            # IndexTTS set remains the fallback.  Newer families such as
            # CosyVoice3 accept the languages they advertise in their spec.
            # Some families (CosyVoice3) detect the language themselves and
            # reject a language request option; keep their jobs in auto mode.
            if clone.supports_request_option("language"):
                allowed = {"auto"} | (
                    set(clone.languages) if clone.languages else (CLONE_LANGUAGES - {"auto"})
                )
                lang = normalize_language(language, allowed=allowed)
            else:
                lang = "auto"
            # CosyVoice3 zero-shot cloning needs the prompt transcript even when
            # an older checkpoint does not flag ``reference_text`` as required;
            # other families keep it optional unless their spec demands it.
            if clone.requiresReferenceText:
                reference_value = validate_reference_text(reference_value, required=True)
            # VoxCPM2's AudioVAE encoder reserves a fixed sample capacity; a
            # 15-second default rejects longer references even though the page
            # recommends 5–15 s and users commonly provide a bit more.  Probe
            # the source now so the command can reserve an aligned capacity.
            reference_duration = (
                source_duration(self._ffprobe(), reference)
                if clone.family.casefold() == VOXCPM2_FAMILY
                else None
            )
            return self._enqueue(
                kind=CLONE_KIND,
                spec={
                    "kind": CLONE_KIND,
                    "mode": CLONE_KIND,
                    "referencePath": str(reference),
                    "referenceText": reference_value,
                    "referenceDurationS": reference_duration,
                    "text": value,
                    "language": lang,
                    "seed": seed,
                    "model": clone.argument.as_posix(),
                    "cloneModel": clone.directory,
                    "family": clone.family,
                    "requestOptions": (
                        list(clone.request_options) if clone.request_options is not None else None
                    ),
                    "backend": str(dep.extra.get("backend") or "cpu").lower(),
                    "emoText": emo_text_value,
                    "emoVector": emo_vector_value,
                    "emoAlpha": emo_alpha_value,
                    "useRandom": bool(use_random),
                    "durationFactor": duration_factor_value,
                    "instruct": instruct_value,
                    "stylePrefix": style_prefix_value,
                },
                title=title or "音色克隆",
                dep=dep,
                models=models,
                primary_name="output.wav",
                category="clone",
            )
        except AudioError as exc:
            raise JobError(exc.message, exc.code, exc.detail) from exc

    def _preflight(self, kind: str, *, model: str = "") -> tuple[Any, dict[str, Any]]:
        dep = self.deps.resolve("audio", refresh=True, deep=False)
        if dep.state != "ok" or not dep.installed or not dep.path:
            raise AudioError(
                "audio.cpp 未安装或不可用",
                "AUDIO_DEP_MISSING",
                dep.detail or "请在 设置 → 依赖 安装，或指定 audiocpp_cli.exe",
            )
        if kind == "asr":
            models = resolve_models(self.settings.models_dir())
            require_model(models, "asr")
        else:
            models = {"clone": resolve_clone_model(self.settings.models_dir(), model)}
        return dep, models

    def _enqueue(
        self,
        *,
        kind: str,
        spec: dict[str, Any],
        title: str,
        dep: Any,
        models: dict[str, Any],
        primary_name: str,
        category: str,
    ) -> dict[str, Any]:
        job_id = new_job_id()
        output_dir = self.settings.output_dir() / "audio" / category / job_id
        work_dir = paths.audio_work_dir() / job_id
        try:
            output_dir.mkdir(parents=True, exist_ok=True)
            work_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise AudioError(
                "无法创建音频输出目录",
                "AUDIO_OUTPUT_UNWRITABLE",
                str(exc),
            ) from exc

        try:
            if kind == ASR_KIND:
                aligner = Path(spec["aligner"]) if spec.get("aligner") else None
                if str(spec.get("task") or "asr") == "align":
                    if aligner is None:
                        raise AudioError(
                            "歌词对齐需要 Qwen3 ForcedAligner 模型",
                            "AUDIO_ALIGNER_MISSING",
                        )
                    argv = build_align_argv(
                        exe=Path(dep.path),
                        aligner_dir=aligner,
                        audio_path=work_dir / "source.wav",
                        text=str(spec.get("lyricsText") or ""),
                        text_out=work_dir / "transcript.txt",
                        words_out=work_dir / "words.json",
                        language=str(spec.get("language") or "zh"),
                        backend=str(spec.get("backend") or "cpu"),
                    )
                else:
                    argv = build_asr_argv(
                        exe=Path(dep.path),
                        model_dir=Path(spec["model"]),
                        aligner_dir=aligner,
                        audio_path=work_dir / "source.wav",
                        text_out=work_dir / "transcript.txt",
                        words_out=work_dir / "words.json" if spec.get("outputFormat") == "srt" else None,
                        language=str(spec.get("language") or "auto"),
                        backend=str(spec.get("backend") or "cpu"),
                        use_vad=False,
                    )
            else:
                argv = build_clone_argv(
                    exe=Path(dep.path),
                    model_dir=Path(spec["model"]),
                    reference_path=work_dir / "reference.wav",
                    text=str(spec["text"]),
                    out_path=work_dir / "output.wav",
                    language=str(spec.get("language") or "auto"),
                    backend=str(spec.get("backend") or "cpu"),
                    family=str(spec.get("family") or ""),
                    seed=spec.get("seed"),
                    request_options=spec.get("requestOptions"),
                    reference_text=str(spec.get("referenceText") or ""),
                    reference_duration_s=spec.get("referenceDurationS"),
                    emo_text=str(spec.get("emoText") or ""),
                    emo_vector=spec.get("emoVector"),
                    emo_alpha=spec.get("emoAlpha"),
                    use_random=bool(spec.get("useRandom")),
                    duration_factor=spec.get("durationFactor"),
                    instruct=str(spec.get("instruct") or ""),
                    style_prefix=str(spec.get("stylePrefix") or ""),
                )
        except AudioError as exc:
            remove_tree_safe(work_dir)
            raise JobError(exc.message, exc.code, exc.detail) from exc

        job = self.store.create(
            spec,
            title=title,
            argv=argv,
            display=format_command_line(argv),
            output_path=str(output_dir / primary_name),
            job_id=job_id,
        )
        self.bus.publish(
            "job.created",
            {"jobId": job_id, "status": "queued", "mode": job["mode"], "createdAt": job["createdAt"]},
        )
        self.start()
        self._queue.put(job_id)
        return job

    # -- cancellation / retry -------------------------------------------
    def cancel(self, job_id: str) -> dict[str, Any]:
        job = self.store.get(job_id)
        if job["status"] == "queued":
            cancelled = self.store.cancel(job_id)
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
                    process.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    pass
        if job["status"] == "running" and self._current != job_id:
            self.store.finish(job_id, "cancelled")
        return self.store.get(job_id)

    def submit_spec(self, spec: dict[str, Any], *, title: str = "") -> dict[str, Any]:
        """Re-enqueue an exported audio spec (queue import / retry)."""
        kind = str(spec.get("kind") or "")
        if kind == ASR_KIND:
            return self.submit_asr(
                str(spec.get("sourcePath") or ""),
                language=str(spec.get("language") or "auto"),
                output_format=str(spec.get("outputFormat") or "text"),
                title=title,
            )
        if kind == CLONE_KIND:
            return self.submit_clone(
                str(spec.get("referencePath") or ""),
                str(spec.get("text") or ""),
                language=str(spec.get("language") or "auto"),
                title=title,
                seed=spec.get("seed"),
                model=str(spec.get("cloneModel") or ""),
                reference_text=str(spec.get("referenceText") or ""),
                emo_text=str(spec.get("emoText") or ""),
                emo_vector=spec.get("emoVector"),
                emo_alpha=spec.get("emoAlpha"),
                use_random=bool(spec.get("useRandom")),
                duration_factor=spec.get("durationFactor"),
                instruct=str(spec.get("instruct") or ""),
                style_prefix=str(spec.get("stylePrefix") or ""),
            )
        raise JobError("不是可执行的音频 Spec", "JOB_SPEC_MISSING")

    def retry(self, job_id: str) -> dict[str, Any]:
        original = self.store.get(job_id)
        spec = original.get("spec") or {}
        try:
            return self.submit_spec(spec, title=str(original.get("title") or ""))
        except JobError as exc:
            if exc.code == "JOB_SPEC_MISSING":
                raise JobError("原任务不是可重试的音频任务", "JOB_SPEC_MISSING") from exc
            raise

    # -- worker ----------------------------------------------------------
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
            with self._gpu_lock:
                try:
                    self._run_one(job_id)
                except Exception:  # pragma: no cover - defensive
                    log.exception("audio job %s crashed", job_id)
                    try:
                        self.store.finish(
                            job_id,
                            "failed",
                            exit_code=None,
                            error=_audio_error("音频任务执行异常", "AUDIO_JOB_INTERNAL"),
                        )
                    except JobError:
                        pass
                finally:
                    self._current = None

    def _run_one(self, job_id: str) -> None:
        try:
            job = self.store.get(job_id)
        except JobError:
            return
        if job.get("status") != "queued":
            return
        try:
            self._before_start()
        except Exception:  # noqa: BLE001
            log.warning("before-start hook failed", exc_info=True)

        self._cancel_requested = threading.Event()
        self._current = job_id
        # Enter ``running`` before FFmpeg extraction: it can take a while for a
        # video and the user must be able to cancel during it.  The audio.cpp
        # pid is attached later through ``set_pid``.
        self.store.mark_started(job_id, pid=None, engine_version="audio.cpp")
        self.bus.publish(
            "job.started",
            {"jobId": job_id, "startedAt": self.store.get(job_id)["startedAt"], "engineVersion": "audio.cpp", "pid": None},
        )
        self.store.set_progress(job_id, phase="starting", step=None, total=None, pct=None)
        self.bus.publish(
            "job.progress",
            {"jobId": job_id, "phase": "starting", "step": None, "total": None, "pct": None, "activityAt": now_iso()},
        )
        spec = job.get("spec") or {}
        work_dir = paths.audio_work_dir() / job_id
        output_dir = Path(str(job.get("outputPath") or "")).parent
        try:
            work_dir.mkdir(parents=True, exist_ok=True)
            output_dir.mkdir(parents=True, exist_ok=True)
            if spec.get("kind") == ASR_KIND:
                self._run_asr(job_id, spec, work_dir, output_dir)
            else:
                self._run_clone(job_id, spec, work_dir, output_dir)
        except AudioError as exc:
            self.store.finish(
                job_id,
                "failed",
                exit_code=None,
                error=_audio_error(exc.message, exc.code, exc.detail),
            )
            self.bus.publish("job.failed", {"jobId": job_id, "error": _audio_error(exc.message, exc.code, exc.detail), "durationS": None})
        except Exception as exc:  # noqa: BLE001
            log.exception("audio job failed: %s", job_id)
            error = _audio_error("音频任务执行失败", "AUDIO_JOB_FAILED", str(exc))
            self.store.finish(job_id, "failed", exit_code=None, error=error)
            self.bus.publish("job.failed", {"jobId": job_id, "error": error, "durationS": None})

    def _run_asr(self, job_id: str, spec: dict[str, Any], work_dir: Path, output_dir: Path) -> None:
        source = Path(str(spec.get("sourcePath") or ""))
        ffmpeg = self._ffmpeg()
        if not ffmpeg:
            raise AudioError("需要 FFmpeg 来提取音频", "AUDIO_FFMPEG_MISSING")
        if not source.is_file():
            raise AudioError("源文件不存在", "AUDIO_SOURCE_MISSING", str(source))
        self.store.set_progress(job_id, phase="extracting", step=None, total=None, pct=None)
        self.bus.publish(
            "job.progress",
            {"jobId": job_id, "phase": "extracting", "step": None, "total": None, "pct": None, "activityAt": now_iso()},
        )
        extract_audio(ffmpeg, source, work_dir / "source.wav")
        self.store.set_progress(job_id, phase="transcribing", step=None, total=None, pct=None)
        self.bus.publish(
            "job.progress",
            {"jobId": job_id, "phase": "transcribing", "step": None, "total": None, "pct": None, "activityAt": now_iso()},
        )
        exit_code, tail = self._run_process(job_id, work_dir)
        if self._cancel_requested.is_set():
            self.store.finish(job_id, "cancelled", exit_code=exit_code)
            self.bus.publish("job.cancelled", {"jobId": job_id, "durationS": None})
            return
        if exit_code != 0:
            error = diagnose_audio(exit_code, tail)
            self.store.finish(job_id, "failed", exit_code=exit_code, error=error)
            self.bus.publish("job.failed", {"jobId": job_id, "error": error, "exitCode": exit_code})
            return

        align_mode = str(spec.get("task") or "asr") == "align"
        text_path = work_dir / "transcript.txt"
        if not text_path.is_file():
            if align_mode:
                text_path.write_text(str(spec.get("lyricsText") or "") + "\n", encoding="utf-8")
            else:
                raise AudioError("audio.cpp 没有生成转写文本", "AUDIO_OUTPUT_MISSING")
        text = sanitize_asr_text(text_path.read_text(encoding="utf-8-sig", errors="replace"))
        if not text:
            text = str(spec.get("lyricsText") or "")
        if not text:
            raise AudioError("转写结果为空", "AUDIO_OUTPUT_EMPTY")
        text_path.write_text(text + "\n", encoding="utf-8")

        files: list[tuple[str, Path]] = [("source.wav", work_dir / "source.wav"), ("transcript.txt", text_path)]
        align_exact = True
        if spec.get("outputFormat") == "srt":
            words_path = work_dir / "words.json"
            if align_mode:
                srt, align_exact = align_srt_from_file(words_path, str(spec.get("lyricsText") or text))
            else:
                srt = srt_from_words_file(words_path)
            srt_path = work_dir / "transcript.srt"
            write_srt(srt_path, srt)
            files.append(("transcript.srt", srt_path))

        meta = {
            "kind": ASR_KIND,
            "createdAt": now_iso(),
            "source": str(source),
            "task": "align" if align_mode else "asr",
            "language": spec.get("language") or "auto",
            "outputFormat": spec.get("outputFormat") or "text",
            "lyricsLines": spec.get("lyricsLines") or 0,
            "alignExact": align_exact if align_mode else None,
            "model": None if align_mode else spec.get("model"),
            "aligner": spec.get("aligner") or "",
            "backend": spec.get("backend") or "cpu",
        }
        meta_path = work_dir / "meta.json"
        atomic_write_json(meta_path, meta)
        files.append(("meta.json", meta_path))
        artifacts = self._publish_files(files, output_dir)
        primary = output_dir / ("transcript.srt" if spec.get("outputFormat") == "srt" else "transcript.txt")
        self._succeed(job_id, primary, artifacts)

    def _run_clone(self, job_id: str, spec: dict[str, Any], work_dir: Path, output_dir: Path) -> None:
        reference = Path(str(spec.get("referencePath") or ""))
        ffmpeg = self._ffmpeg()
        if not ffmpeg:
            raise AudioError("需要 FFmpeg 来规范化参考音色", "AUDIO_FFMPEG_MISSING")
        if not reference.is_file():
            raise AudioError("参考音色文件不存在", "AUDIO_REFERENCE_MISSING", str(reference))
        self.store.set_progress(job_id, phase="preparing", step=None, total=None, pct=None)
        self.bus.publish(
            "job.progress",
            {"jobId": job_id, "phase": "preparing", "step": None, "total": None, "pct": None, "activityAt": now_iso()},
        )
        extract_audio(ffmpeg, reference, work_dir / "reference.wav")
        self.store.set_progress(job_id, phase="generating", step=None, total=None, pct=None)
        self.bus.publish(
            "job.progress",
            {"jobId": job_id, "phase": "generating", "step": None, "total": None, "pct": None, "activityAt": now_iso()},
        )
        exit_code, tail = self._run_process(job_id, work_dir)
        if self._cancel_requested.is_set():
            self.store.finish(job_id, "cancelled", exit_code=exit_code)
            self.bus.publish("job.cancelled", {"jobId": job_id, "durationS": None})
            return
        if exit_code != 0:
            error = diagnose_audio(exit_code, tail)
            self.store.finish(job_id, "failed", exit_code=exit_code, error=error)
            self.bus.publish("job.failed", {"jobId": job_id, "error": error, "exitCode": exit_code})
            return

        output = work_dir / "output.wav"
        if not output.is_file() or output.stat().st_size == 0:
            raise AudioError("audio.cpp 没有生成音频文件", "AUDIO_OUTPUT_MISSING")
        meta = {
            "kind": CLONE_KIND,
            "createdAt": now_iso(),
            "reference": str(reference),
            "referenceText": spec.get("referenceText") or "",
            "referenceDurationS": spec.get("referenceDurationS"),
            "text": spec.get("text") or "",
            "language": spec.get("language") or "auto",
            "seed": spec.get("seed"),
            "model": spec.get("model"),
            "backend": spec.get("backend") or "cpu",
            "emoText": spec.get("emoText") or "",
            "emoVector": spec.get("emoVector"),
            "emoAlpha": spec.get("emoAlpha"),
            "useRandom": bool(spec.get("useRandom")),
            "durationFactor": spec.get("durationFactor"),
            "instruct": spec.get("instruct") or "",
            "stylePrefix": spec.get("stylePrefix") or "",
        }
        meta_path = work_dir / "meta.json"
        atomic_write_json(meta_path, meta)
        artifacts = self._publish_files(
            [("reference.wav", work_dir / "reference.wav"), ("output.wav", output), ("meta.json", meta_path)],
            output_dir,
        )
        self._succeed(job_id, output_dir / "output.wav", artifacts)

    def _publish_files(self, files: list[tuple[str, Path]], output_dir: Path) -> list[dict[str, Any]]:
        artifacts: list[dict[str, Any]] = []
        for name, source in files:
            if not source.is_file():
                continue
            target = output_dir / name
            if source.resolve() != target.resolve():
                shutil.copy2(source, target)
            kind = "audio" if target.suffix.lower() == ".wav" else "file"
            artifacts.append(
                {
                    "path": str(target.resolve()),
                    "sizeBytes": target.stat().st_size,
                    "kind": kind,
                }
            )
        return artifacts

    def _succeed(self, job_id: str, primary: Path, artifacts: list[dict[str, Any]]) -> None:
        finished = self.store.finish(job_id, "succeeded", exit_code=0, artifacts=artifacts)
        self.bus.publish(
            "job.finished",
            {
                "jobId": job_id,
                "status": "succeeded",
                "durationS": finished.get("durationS"),
                "artifacts": artifacts,
            },
        )

    def _run_process(self, job_id: str, work_dir: Path) -> tuple[int, str]:
        job = self.store.get(job_id)
        argv = [str(item) for item in (job.get("argv") or [])]
        env = os.environ.copy()
        env.update({str(key): str(value) for key, value in (self.settings.env_for_engine() or {}).items()})
        if self._cancel_requested.is_set():
            return -1, ""
        try:
            process = subprocess.Popen(
                argv,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=CREATE_NO_WINDOW if sys.platform == "win32" else 0,
                env=env,
                cwd=str(work_dir),
            )
        except FileNotFoundError as exc:
            raise AudioError("找不到 audiocpp_cli.exe", "AUDIO_DEP_MISSING", str(exc)) from exc
        except OSError as exc:
            raise AudioError("无法启动 audio.cpp", "AUDIO_START_FAILED", str(exc)) from exc

        self._process = process
        job_object = _JobObject()
        if job_object.available:
            job_object.assign(process.pid)
            self._job_object = job_object
        self.store.set_pid(job_id, process.pid)
        tail: list[str] = []
        pending: list[dict[str, Any]] = []
        last_flush = time.time()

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
        for raw in process.stdout:
            for chunk in raw.rstrip("\r\n").split("\r"):
                line = chunk.strip()
                if not line:
                    continue
                seq = self.store.append_log(job_id, "stdout", "info", line)
                pending.append({"seq": seq, "stream": "stdout", "level": "info", "line": line})
                if len(pending) >= LOG_BATCH_MAX:
                    flush(force=True)
                else:
                    flush()
                tail.append(line)
                if len(tail) > 200:
                    del tail[:100]
        flush(force=True)
        try:
            exit_code = process.wait(timeout=10)
        except subprocess.TimeoutExpired:  # pragma: no cover
            exit_code = process.wait(timeout=30)
        finally:
            self._process = None
            if self._job_object is not None:
                self._job_object.close()
                self._job_object = None
        return exit_code, "\n".join(tail)
