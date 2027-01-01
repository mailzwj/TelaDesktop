"""Local llama.cpp server lifecycle for the prompt assistant."""

from __future__ import annotations

import json
import logging
import os
import re
import socket
import subprocess
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator

from . import netutil, paths
from .config import SettingsStore
from .deps import DependencyManager, DependencyError
from .events import EventBus
from .llm_common import ChatResult, LlmError, read_chat_stream
from .util import CREATE_NO_WINDOW, tail_text
from .winjob import JobObject

log = logging.getLogger(__name__)

_QUANT_RE = re.compile(r"(IQ\d[^.]*|Q\d[^.]*|BF16|FP16|F16|F32)", re.I)
_SPLIT_RE = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.I)
# Some reasoning templates can emit their own control tokens as literal content
# when they loop; that is not a usable answer even though the string is non-empty.
_CONTROL_TOKEN_RE = re.compile(r"<\|[^|>]*\|>")


@dataclass
class LlmModel:
    path: Path
    name: str
    size_bytes: int
    quant: str
    family: str
    mmproj: Path | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "name": self.name,
            "sizeBytes": self.size_bytes,
            "quant": self.quant,
            "family": self.family,
            "mmproj": str(self.mmproj) if self.mmproj else "",
        }


def same_path(left: str, right: str) -> bool:
    """Windows-safe path comparison (case/absolute), used by settings guards."""
    if not left or not right:
        return False
    try:
        return os.path.normcase(os.path.abspath(left)) == os.path.normcase(
            os.path.abspath(right)
        )
    except (OSError, ValueError):
        return os.path.normcase(left) == os.path.normcase(right)


def configured_mmproj(model_mmproj: object, config: dict[str, Any]) -> Path | None:
    """Explicit ``local.mmprojPath`` wins over the auto-discovered sibling."""
    explicit = str(config.get("mmprojPath") or "").strip()
    raw = explicit or str(model_mmproj or "").strip()
    return Path(raw) if raw else None


def scan_llm_models(roots: list[Path]) -> list[LlmModel]:
    """List usable GGUF models under each ``<root>/llm`` directory.

    ``mmproj`` and ``dspark`` files are auxiliary, not main models; split GGUF
    files contribute only their first part. The Inkling example directory
    contains all three, so this filter is what makes auto-selection correct.
    """
    found: list[LlmModel] = []
    seen: set[str] = set()
    for root in roots:
        base = Path(root) / "llm"
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.gguf")):
            name = path.name
            lowered = name.lower()
            if lowered.startswith(("mmproj", "dspark")):
                continue
            split = _SPLIT_RE.search(name)
            if split and split.group(1) != "00001":
                continue
            try:
                key = str(path.resolve()).lower()
            except OSError:
                continue
            if key in seen:
                continue
            seen.add(key)
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            mmproj = next(
                (
                    sibling
                    for sibling in path.parent.glob("mmproj*.gguf")
                    if sibling.is_file()
                ),
                None,
            )
            quant_match = _QUANT_RE.search(name)
            found.append(
                LlmModel(
                    path=path,
                    name=path.stem,
                    size_bytes=size,
                    quant=quant_match.group(1).upper() if quant_match else "",
                    family=path.parent.name,
                    mmproj=mmproj,
                )
            )
    return sorted(found, key=lambda item: item.size_bytes, reverse=True)


class LlamaServer:
    """Own one ``llama-server`` child process and expose an OpenAI-ish chat API."""

    def __init__(
        self,
        settings: SettingsStore,
        deps: DependencyManager | None = None,
        bus: EventBus | None = None,
        *,
        popen: Callable[..., Any] | None = None,
        sleep: Callable[[float], None] | None = None,
        clock: Callable[[], float] | None = None,
        wait_ready: Callable[["LlamaServer", float], bool] | None = None,
        start_watchdog: bool = True,
        log_dir: Path | None = None,
    ) -> None:
        self.settings = settings
        self.deps = deps
        self.bus = bus
        self._popen = popen or subprocess.Popen
        self._sleep = sleep or time.sleep
        self._clock = clock or time.time
        self._wait_ready = wait_ready or _wait_health
        self._log_dir = log_dir or paths.logs_dir()
        self._lock = threading.RLock()
        self._state = "stopped"
        self._process: Any = None
        self._job: JobObject | None = None
        self._port = 0
        self._token = ""
        self._model: LlmModel | None = None
        self._mmproj_loaded = False
        self._mmproj_path: Path | None = None
        self._log_path: Path | None = None
        self._log_file: Any = None
        self._started_at: float | None = None
        self._last_used: float | None = None
        self._active_requests = 0
        self._thinking_off_fallback = False
        self._error: dict[str, str] | None = None
        self._watchdog: threading.Thread | None = None
        self._start_watchdog = start_watchdog

    # -- public ---------------------------------------------------------
    def list_models(self) -> list[dict[str, Any]]:
        return [item.as_dict() for item in scan_llm_models(self.settings.model_roots())]

    def status(self) -> dict[str, Any]:
        with self._lock:
            state = self._state
            process = self._process
            model = self._model
            port = self._port
            error = self._error
            mmproj_loaded = self._mmproj_loaded
            mmproj_path = self._mmproj_path
        config = self.settings.section("promptAssistant").get("local") or {}
        models = self.list_models()
        model_path = str(config.get("modelPath") or "")
        selected_path = model_path or (
            str(model.path) if model else (models[0]["path"] if models else "")
        )
        exact = next((item for item in models if item.get("path") == selected_path), None)
        selected = exact or (models[0] if models else None)
        # When a configured model is no longer on disk, still report the configured
        # name (and an empty quant) instead of claiming the largest model.
        chosen = exact if model_path else selected
        use_mmproj = bool(config.get("useMmproj"))
        mmproj_candidate = configured_mmproj(
            chosen.get("mmproj") if chosen else "", config
        )
        mmproj_available = bool(
            chosen and mmproj_candidate is not None and mmproj_candidate.is_file()
        )
        # The label must follow the *selected* model, not the one the running
        # process was started with: switching models in settings otherwise kept
        # showing the previous name until the server was restarted.
        selected_label = (
            str(chosen.get("name") or "")
            if chosen
            else (Path(selected_path).stem if selected_path else "")
        )
        running_path = str(model.path) if model else ""
        running_label = model.name if model else ""
        pending_restart = bool(
            model
            and selected_path
            and not same_path(running_path, selected_path)
        )
        return {
            "state": state,
            "installed": bool(models) and self._binary() is not None,
            "model": selected_path,
            "modelLabel": selected_label or running_label,
            "runningModel": running_path,
            "runningModelLabel": running_label,
            "modelPendingRestart": pending_restart,
            "quant": str((chosen or {}).get("quant") or ""),
            "sizeBytes": int((chosen or {}).get("sizeBytes") or 0),
            "models": models,
            "ctxSize": int(config.get("ctxSize") or 32768),
            "actualCtx": int(config.get("ctxSize") or 32768),
            "gpuLayers": int(config.get("gpuLayers") or 99),
            "port": port,
            "pid": getattr(process, "pid", None) if process else None,
            "logPath": str(self._log_path) if self._log_path else "",
            "visionReady": bool(state == "ready" and mmproj_loaded),
            "mmproj": str(mmproj_path) if mmproj_path else "",
            "mmprojPath": str(mmproj_candidate) if mmproj_candidate else "",
            "useMmproj": use_mmproj,
            "mmprojAvailable": mmproj_available,
            "error": error,
        }

    def start(self, *, wait: bool = False) -> dict[str, Any]:
        with self._lock:
            if self._state in {"starting", "ready"}:
                return self.status()
            self._state = "starting"
            self._error = None
            self._thinking_off_fallback = False
        self._publish("starting")
        thread = threading.Thread(target=self._start_worker, name="llama-server-start", daemon=True)
        thread.start()
        if wait:
            thread.join(timeout=180)
        return self.status()

    def ensure_ready(self, timeout: float = 180) -> dict[str, Any]:
        with self._lock:
            if self._state == "ready":
                return self.status()
        self.start(wait=True)
        deadline = self._clock() + timeout
        while self._clock() < deadline:
            with self._lock:
                if self._state == "ready":
                    return self.status()
                if self._state == "failed":
                    raise LlmError(
                        "LLM_START_FAILED",
                        "本地 llama.cpp 启动失败",
                        (self._error or {}).get("detail", ""),
                    )
            self._sleep(0.25)
        raise LlmError("LLM_LOAD_TIMEOUT", "本地模型加载超时", "")

    @contextmanager
    def _activity(self) -> Iterator[None]:
        """Mark a llama-server request as active so the idle watchdog spares it."""
        with self._lock:
            self._active_requests += 1
            self._last_used = self._clock()
        try:
            yield
        finally:
            with self._lock:
                self._active_requests = max(0, self._active_requests - 1)
                self._last_used = self._clock()

    def stop(self, *, reason: str = "") -> dict[str, Any]:
        with self._lock:
            process = self._process
            job = self._job
            if self._state == "stopped" and process is None:
                return self.status()
            self._state = "stopping"
        self._publish("stopping")
        if job is not None:
            job.terminate()
        if process is not None:
            try:
                process.wait(timeout=5)
            except Exception:  # noqa: BLE001
                try:
                    process.kill()
                except Exception:  # noqa: BLE001
                    pass
        if job is not None:
            job.close()
        with self._lock:
            self._process = None
            self._job = None
            self._port = 0
            self._token = ""
            self._started_at = None
            self._state = "stopped"
            self._mmproj_loaded = False
            self._mmproj_path = None
            log_file = self._log_file
            self._log_file = None
        if log_file is not None:
            try:
                log_file.close()
            except Exception:  # noqa: BLE001
                pass
        self._publish("stopped")
        log.info("llama-server stopped (%s)", reason or "manual")
        return self.status()

    def stop_for_render(self) -> None:
        try:
            if self._state in {"ready", "starting"}:
                self.stop(reason="render")
        except Exception:  # noqa: BLE001 - never block a render on this
            log.warning("could not stop llama-server before render", exc_info=True)

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float = 0.6,
        max_tokens: int = 4096,
        timeout: float = 300,
        cancel: Any | None = None,
        enable_thinking: bool | None = None,
        on_delta: Any | None = None,
        reasoning_budget: int | None = None,
        prompt_cache: bool | None = None,
    ) -> ChatResult:
        self.ensure_ready(timeout)
        with self._lock:
            port = self._port
            token = self._token
            model = self._model
        if not port or not token:
            raise LlmError("LLM_START_FAILED", "本地 llama-server 未就绪")
        local = self.settings.section("promptAssistant").get("local") or {}
        thinking = (
            bool(local.get("enableThinking", False))
            if enable_thinking is None
            else bool(enable_thinking)
        )
        body: dict[str, Any] = {
            "model": "tela-prompt",
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if reasoning_budget is not None:
            body["reasoning_budget_tokens"] = max(0, int(reasoning_budget))
        if prompt_cache is False:
            # A reused prefix makes this model loop to the token limit with no
            # content at all; callers that send long, shared system prompts
            # (director stages) can opt out of prefix caching up front.
            body["cache_prompt"] = False
        start = time.perf_counter()
        detail = ""
        # A reasoning model can spend the whole output budget in
        # ``reasoning_content`` and return an empty ``content``. Retry once with
        # thinking explicitly disabled before surfacing the opaque empty answer.
        # llama-server can also spin to the token limit on a reused cached
        # prefix and return nothing at all (finish_reason=length with empty
        # content *and* reasoning); the same prompt with ``cache_prompt: false``
        # recovers immediately, so add one cache-free attempt for that pattern.
        # Some reasoning templates (notably Inkling) loop forever emitting only
        # control tokens while thinking is off, even with the cache disabled; a
        # bounded positive thinking budget recovers immediately, so fall back to
        # that before surfacing the error.  Otherwise a single outline request can
        # burn several 16k-token attempts and end with WinError 10054.
        attempts: list[dict[str, Any]] = []
        fallback_budget = max(256, min(1024, max_tokens // 8))
        with self._lock:
            thinking_off_unsafe = bool(
                model
                and "inkling" in f"{model.name} {model.family}".lower()
            )
            prefer_thinking_budget = (
                self._thinking_off_fallback or thinking_off_unsafe
            ) and not thinking
        if prefer_thinking_budget:
            # The model already proved that thinking-off loops on this server,
            # or is a known template that does so.  Start subsequent stages with
            # the bounded thinking budget so script, assets, shots and compile
            # do not each pay another 16k-token spin.
            attempts.append({"thinking": True, "cache_off": False, "budget": fallback_budget})
        else:
            if thinking:
                attempts.append({"thinking": True, "cache_off": False, "budget": reasoning_budget})
            attempts.append({"thinking": False, "cache_off": False, "budget": reasoning_budget})
        empty_retry_added = False
        cache_retry_added = False
        thinking_fallback_added = bool(thinking or prefer_thinking_budget)
        index = 0
        while index < len(attempts):
            attempt = attempts[index]
            index += 1
            attempt_thinking = bool(attempt["thinking"])
            no_prompt_cache = bool(attempt["cache_off"])
            attempt_budget = attempt.get("budget")
            if cancel is not None and cancel.is_set():
                raise LlmError("LLM_CANCELLED", "已取消生成")
            request_body = dict(body)
            request_body.pop("reasoning_budget_tokens", None)
            if no_prompt_cache:
                request_body["cache_prompt"] = False
            request_body["chat_template_kwargs"] = {"enable_thinking": attempt_thinking}
            if not attempt_thinking:
                # Newer llama-server also understands the OAI spelling; sending
                # both keeps "off" effective across template versions.  Some
                # templates (e.g. Inkling) ignore the flag but honour a zero
                # thinking budget, so keep the budget at 0 instead of dropping it.
                request_body["reasoning_effort"] = "none"
                request_body["reasoning_budget_tokens"] = 0
            elif attempt_budget is not None:
                request_body["reasoning_budget_tokens"] = max(0, int(attempt_budget))
            # Always stream when a cancel token exists: a non-streaming HTTP
            # response is only delivered after the whole generation finishes,
            # so a user clicking "终止生成" during shots/compile would otherwise
            # wait for the full answer before the request notices the flag.
            if on_delta is not None or cancel is not None:
                stream_cb = on_delta
                if on_delta is not None and attempt_thinking and not thinking:
                    # The user asked for "thinking off"; this attempt only uses a
                    # bounded thinking budget as an internal recovery.  Do not
                    # surface its reasoning as if the model had ignored the
                    # setting, otherwise every fallback stage shows a false
                    # "model still returned reasoning" warning.
                    def _delta_without_reasoning(delta, _callback=on_delta):
                        if str(delta.get("kind") or "content") == "reasoning":
                            return
                        _callback(delta)

                    stream_cb = _delta_without_reasoning

                data = self._post_chat_stream(port, token, request_body, timeout, cancel, stream_cb)
            else:
                data = self._post_chat(port, token, request_body, timeout, cancel)
            try:
                choice = (data.get("choices") or [])[0]
                message = choice.get("message") or {}
                finish_reason = str(choice.get("finish_reason") or "")
                usage_raw = data.get("usage") or {}
                usage = {
                    "promptTokens": int(usage_raw.get("prompt_tokens") or 0),
                    "completionTokens": int(usage_raw.get("completion_tokens") or 0),
                }
                content = message.get("content")
                reasoning = message.get("reasoning_content") or message.get("reasoning") or ""
                if not isinstance(reasoning, str):
                    reasoning = str(reasoning)
            except (KeyError, IndexError, TypeError, ValueError) as exc:
                raise LlmError("LLM_BAD_RESPONSE", "本地模型返回格式异常", str(exc)) from exc
            control_only = False
            if (
                isinstance(content, str)
                and content.strip()
                and not _CONTROL_TOKEN_RE.sub("", content).strip()
            ):
                # A control-token-only loop is not a usable answer even when a
                # non-streaming server exposes the raw special tokens.
                content = ""
                control_only = True
            if isinstance(content, str) and content.strip():
                self._last_used = self._clock()
                return ChatResult(
                    content=content.strip(),
                    model=model.name if model else "local",
                    finish_reason=finish_reason,
                    elapsed_ms=int((time.perf_counter() - start) * 1000),
                    usage=usage,
                    provider="local",
                )
            detail = (
                f"finish_reason={finish_reason or 'unknown'}, "
                f"prompt_tokens={usage['promptTokens']}, "
                f"completion_tokens={usage['completionTokens']}, "
                f"reasoning_chars={len(reasoning)}, "
                f"content_chars={len(content) if isinstance(content, str) else 0}, "
                f"retried_with_thinking_off={'yes' if thinking and not attempt_thinking else 'no'}, "
                f"retried_without_prompt_cache={'yes' if (prompt_cache is False or no_prompt_cache) else 'no'}, "
                f"retried_after_empty_limit={'yes' if empty_retry_added else 'no'}"
            )
            if finish_reason == "length" or control_only or not attempt_thinking:
                if prompt_cache is not False and not cache_retry_added:
                    # Drop the prefix cache first when it was in use; a reused
                    # prefix is one known trigger for the spin.
                    cache_retry_added = True
                    empty_retry_added = True
                    attempts.append({"thinking": False, "cache_off": True, "budget": 0})
                    log.warning(
                        "local model produced only empty tokens at the limit; retrying without prompt cache (%s)",
                        detail,
                    )
                    continue
                if not attempt_thinking and not thinking_fallback_added:
                    # Thinking-off is the broken mode for some templates.  A
                    # small positive budget breaks the control-token loop without
                    # letting the model spend the whole 16k completion budget.
                    thinking_fallback_added = True
                    empty_retry_added = True
                    with self._lock:
                        self._thinking_off_fallback = True
                    attempts.append(
                        {"thinking": True, "cache_off": False, "budget": fallback_budget}
                    )
                    log.warning(
                        "local model produced only empty tokens with thinking off; "
                        "retrying with a bounded thinking budget (%s)",
                        detail,
                    )
                    continue
            if index < len(attempts):
                log.warning(
                    "local model returned empty content; trying the next request variant (%s)",
                    detail,
                )
                continue
            break
        raise LlmError("LLM_BAD_RESPONSE", "本地模型没有返回最终答案", detail)

    def _post_chat(
        self,
        port: int,
        token: str,
        body: dict[str, Any],
        timeout: float,
        cancel: Any | None,
    ) -> dict[str, Any]:
        with self._activity():
            try:
                # ``local_http_client`` forces ``trust_env=False``: llama-server
                # binds loopback, and a system/global proxy must never sit between
                # us and it (the health probe would get 502 and report "未就绪").
                with netutil.local_http_client(timeout=timeout) as client:
                    with client.stream(
                        "POST",
                        f"http://127.0.0.1:{port}/v1/chat/completions",
                        headers={"Authorization": f"Bearer {token}"},
                        json=body,
                    ) as response:
                        if response.status_code == 401:
                            raise LlmError("LLM_AUTH_FAILED", "本地 llama-server 拒绝了请求")
                        if response.status_code != 200:
                            raise LlmError(
                                "LLM_BAD_RESPONSE",
                                f"本地模型返回 HTTP {response.status_code}",
                                (response.text or "")[:400],
                            )
                        chunks: list[bytes] = []
                        for chunk in response.iter_bytes():
                            if cancel is not None and cancel.is_set():
                                raise LlmError("LLM_CANCELLED", "已取消生成")
                            chunks.append(chunk)
            except LlmError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise LlmError("LLM_OFFLINE", "无法连接本地 llama-server", str(exc)) from exc
        try:
            data = json.loads(b"".join(chunks).decode("utf-8", "replace"))
        except (TypeError, ValueError) as exc:
            raise LlmError("LLM_BAD_RESPONSE", "本地模型返回格式异常", str(exc)) from exc
        if not isinstance(data, dict):
            raise LlmError("LLM_BAD_RESPONSE", "本地模型返回格式异常", type(data).__name__)
        return data

    def _post_chat_stream(
        self,
        port: int,
        token: str,
        body: dict[str, Any],
        timeout: float,
        cancel: Any | None,
        on_delta: Any,
    ) -> dict[str, Any]:
        """Stream one chat completion and return a non-streaming-shaped reply."""
        # Ask llama-server for a final usage chunk; without it streamed responses
        # carry no prompt/completion token counts and errors report 0/0.
        request_body = {**body, "stream": True, "stream_options": {"include_usage": True}}
        with self._activity():
            try:
                with netutil.local_http_client(timeout=timeout) as client:
                    with client.stream(
                        "POST",
                        f"http://127.0.0.1:{port}/v1/chat/completions",
                        headers={"Authorization": f"Bearer {token}"},
                        json=request_body,
                    ) as response:
                        if response.status_code == 401:
                            raise LlmError("LLM_AUTH_FAILED", "本地 llama-server 拒绝了请求")
                        if response.status_code != 200:
                            raise LlmError(
                                "LLM_BAD_RESPONSE",
                                f"本地模型返回 HTTP {response.status_code}",
                                (response.text or "")[:400],
                            )
                        parsed = read_chat_stream(response.iter_lines(), on_delta=on_delta, cancel=cancel)
            except LlmError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise LlmError("LLM_OFFLINE", "无法连接本地 llama-server", str(exc)) from exc
        return {
            "model": parsed.get("model") or "tela-prompt",
            "choices": [
                {
                    "message": {
                        "content": parsed.get("content") or "",
                        "reasoning_content": parsed.get("reasoning") or "",
                    },
                    "finish_reason": parsed.get("finish_reason") or "",
                }
            ],
            "usage": parsed.get("usage") or {},
        }

    def shutdown(self) -> None:
        try:
            self.stop(reason="shutdown")
        except Exception:  # noqa: BLE001
            log.warning("llama-server shutdown failed", exc_info=True)

    # -- internals ------------------------------------------------------
    def _binary(self) -> Path | None:
        config = self.settings.section("promptAssistant").get("local") or {}
        override = str(config.get("binaryPath") or "").strip()
        if override and Path(override).is_file():
            return Path(override)
        if self.deps is not None:
            try:
                info = self.deps.resolve("llama")
                if info.installed and info.path:
                    return Path(info.path)
            except DependencyError:
                return None
            except Exception:  # noqa: BLE001
                return None
        return None

    def _start_worker(self) -> None:
        try:
            binary = self._binary()
            if binary is None:
                raise LlmError(
                    "LLM_NOT_INSTALLED",
                    "未找到 llama-server",
                    "请在设置 → 依赖中安装 llama.cpp，或指定路径",
                )
            config = self.settings.section("promptAssistant").get("local") or {}
            models = scan_llm_models(self.settings.model_roots())
            if not models:
                raise LlmError("LLM_MODEL_MISSING", "TELA-MODELS/llm 下没有 GGUF 模型")
            wanted = str(config.get("modelPath") or "").strip()
            model = next((item for item in models if str(item.path) == wanted), None) if wanted else None
            if wanted and model is None:
                raise LlmError("LLM_MODEL_MISSING", "指定的本地模型不存在", wanted)
            model = model or models[0]
            port = _free_port()
            token = os.urandom(16).hex()
            log_path = self._log_dir / f"llama-server-{port}.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            ctx = int(config.get("ctxSize") or 32768)
            layers = int(config.get("gpuLayers") or 99)
            argv = [
                str(binary),
                "-m",
                str(model.path),
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "-c",
                str(ctx),
                "-ngl",
                str(layers),
                "-np",
                "1",
                "--no-ui",
                "--jinja",
                "--api-key",
                token,
                "--alias",
                "tela-prompt",
            ]
            mmproj: Path | None = None
            if config.get("useMmproj"):
                mmproj = configured_mmproj(model.mmproj, config)
                if mmproj is None:
                    raise LlmError(
                        "LLM_MMPROJ_MISSING",
                        "没有找到可用的 mmproj 模型文件",
                        "请在设置 → 提示词助手 → 本地 llama.cpp 选择 mmproj 文件",
                    )
                if not mmproj.is_file():
                    raise LlmError(
                        "LLM_MMPROJ_MISSING",
                        "指定的 mmproj 模型文件不存在",
                        str(mmproj),
                    )
                argv.extend(["--mmproj", str(mmproj)])
            extra = config.get("extraArgs") or []
            if isinstance(extra, list):
                argv.extend(str(item) for item in extra)

            env = os.environ.copy()
            env["PATH"] = os.pathsep.join(
                [str(binary.parent), *[str(item) for item in self.settings.tool_path_dirs()], env.get("PATH", "")]
            )
            log_file = log_path.open("w", encoding="utf-8", errors="replace")
            popen_kwargs: dict[str, Any] = {
                "cwd": str(binary.parent),
                "env": env,
                "stdout": log_file,
                "stderr": subprocess.STDOUT,
                "stdin": subprocess.DEVNULL,
            }
            if os.name == "nt":
                popen_kwargs["creationflags"] = CREATE_NO_WINDOW
            process = self._popen(argv, **popen_kwargs)
            job = JobObject()
            job.assign(process.pid)
            with self._lock:
                self._process = process
                self._job = job
                self._port = port
                self._token = token
                self._model = model
                self._mmproj_loaded = mmproj is not None
                self._mmproj_path = mmproj
                self._log_path = log_path
                self._log_file = log_file
                self._started_at = self._clock()
                self._last_used = self._clock()
            ready = self._wait_ready(self, 180)
            if not ready:
                detail = tail_text(log_path, lines=30)
                self.stop(reason="start-failed")
                raise LlmError("LLM_START_FAILED", "llama-server 未能就绪", detail)
            with self._lock:
                self._state = "ready"
            self._publish("ready")
            if self._start_watchdog:
                self._ensure_watchdog()
        except LlmError as exc:
            with self._lock:
                self._state = "failed"
                self._error = {"code": exc.code, "message": exc.message, "detail": exc.detail}
            self._publish("failed")
        except Exception as exc:  # noqa: BLE001
            log.exception("llama-server start failed")
            with self._lock:
                self._state = "failed"
                self._error = {"code": "LLM_START_FAILED", "message": "本地模型启动失败", "detail": str(exc)}
            self._publish("failed")

    def _ensure_watchdog(self) -> None:
        with self._lock:
            if self._watchdog and self._watchdog.is_alive():
                return
            self._watchdog = threading.Thread(target=self._watch, name="llama-idle", daemon=True)
            self._watchdog.start()

    def _watch(self) -> None:
        config = self.settings.section("promptAssistant").get("local") or {}
        idle_s = max(1, int(config.get("idleMinutes") or 10)) * 60
        while True:
            self._sleep(30)
            with self._lock:
                process = self._process
                last = self._last_used or self._started_at or 0
                state = self._state
                active = self._active_requests
            if process is None or state != "ready":
                return
            if process.poll() is not None:
                with self._lock:
                    self._state = "failed"
                    self._error = {"code": "LLM_START_FAILED", "message": "llama-server 已退出", "detail": ""}
                self._publish("failed")
                return
            if active > 0:
                # A long generation (or the empty-at-limit retry chain) must not
                # be killed as "idle" while its HTTP request is still in flight;
                # that produced WinError 10054 in the middle of a stage call.
                continue
            if self._clock() - last >= idle_s:
                self.stop(reason="idle")
                return

    def _publish(self, state: str) -> None:
        if self.bus is None:
            return
        with self._lock:
            payload = {
                "state": state,
                "model": str(self._model.path) if self._model else "",
                "port": self._port,
                "error": self._error,
            }
        try:
            self.bus.publish("llm.state", payload)
        except Exception:  # noqa: BLE001
            log.debug("llm.state publish failed", exc_info=True)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_health(server: LlamaServer, timeout: float) -> bool:
    """Poll ``/health`` until 200. Kept module-level so tests can inject."""
    deadline = time.time() + timeout
    with server._lock:
        port = server._port
    # Must not go through a proxy: see ``netutil.local_http_client``.
    with netutil.local_http_client(timeout=2.0) as client:
        while time.time() < deadline:
            try:
                response = client.get(f"http://127.0.0.1:{port}/health")
                if response.status_code == 200:
                    return True
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.5)
    return False
