from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from app import llm_local
from app.config import SettingsStore
from app.llm_common import LlmError
from app.llm_local import LlamaServer, scan_llm_models


def _model(path: Path, size: int = 1024) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


class FakeProcess:
    def __init__(self) -> None:
        self.pid = 4321
        self.killed = False

    def wait(self, timeout: float | None = None) -> int:
        return 0

    def kill(self) -> None:
        self.killed = True

    def poll(self) -> int | None:
        return None


def test_scan_excludes_auxiliary_and_split_parts(tmp_path: Path) -> None:
    main = _model(tmp_path / "llm" / "Inkling-2-Mini-GGUF" / "Inkling-2-Mini-UD-Q4_K_XL.gguf", 3000)
    _model(tmp_path / "llm" / "Inkling-2-Mini-GGUF" / "mmproj-BF16.gguf", 100)
    _model(tmp_path / "llm" / "Inkling-2-Mini-GGUF" / "dspark-Inkling-2-Mini-Q8_0.gguf", 500)
    _model(tmp_path / "llm" / "Split" / "model-00001-of-00002.gguf", 1000)
    _model(tmp_path / "llm" / "Split" / "model-00002-of-00002.gguf", 1000)

    models = scan_llm_models([tmp_path])
    names = [item.name for item in models]
    assert "Inkling-2-Mini-UD-Q4_K_XL" in names
    assert "mmproj-BF16" not in names
    assert "dspark-Inkling-2-Mini-Q8_0" not in names
    assert "model-00002-of-00002" not in names
    assert models[0].path == main
    assert models[0].quant == "Q4_K_XL"
    assert models[0].mmproj is not None


def test_status_label_follows_selected_model(tmp_path: Path) -> None:
    older = _model(tmp_path / "llm" / "A" / "old-Q4_K_XL.gguf", 3000)
    chosen = _model(tmp_path / "llm" / "B" / "new-Q8_0.gguf", 1000)
    settings = SettingsStore(tmp_path / "settings.json")
    settings.update(
        {
            "paths": {"models": str(tmp_path)},
            "promptAssistant": {
                "local": {"modelPath": str(chosen), "useMmproj": False}
            },
        }
    )
    server = LlamaServer(settings, start_watchdog=False, log_dir=tmp_path / "logs")

    stopped = server.status()
    assert stopped["model"] == str(chosen)
    assert stopped["modelLabel"] == "new-Q8_0"
    assert stopped["quant"] == "Q8_0"
    assert stopped["runningModel"] == ""
    assert stopped["modelPendingRestart"] is False

    # Simulate a server that was started with the old model before the setting
    # changed: the label must follow the new selection, and the pending flag
    # must tell the UI a restart is required.
    models = scan_llm_models([tmp_path])
    server._model = next(item for item in models if item.path == older)
    server._state = "ready"

    running = server.status()
    assert running["model"] == str(chosen)
    assert running["modelLabel"] == "new-Q8_0"
    assert running["runningModel"] == str(older)
    assert running["runningModelLabel"] == "old-Q4_K_XL"
    assert running["modelPendingRestart"] is True


def test_status_without_selection_reports_largest_model(tmp_path: Path) -> None:
    _model(tmp_path / "llm" / "A" / "small-Q4.gguf", 500)
    big = _model(tmp_path / "llm" / "A" / "big-Q8.gguf", 4000)
    settings = SettingsStore(tmp_path / "settings.json")
    settings.update({"paths": {"models": str(tmp_path)}})
    status = LlamaServer(settings, start_watchdog=False).status()
    assert status["model"] == str(big)
    assert status["modelLabel"] == "big-Q8"
    assert status["modelPendingRestart"] is False


def test_start_builds_expected_argv_and_stop(tmp_path: Path, monkeypatch) -> None:
    model = _model(tmp_path / "llm" / "Inkling" / "main-Q4_K_XL.gguf")
    settings = SettingsStore(tmp_path / "settings.json")
    settings.update(
        {
            "paths": {"models": str(tmp_path)},
            "promptAssistant": {
                "provider": "local",
                "local": {
                    "binaryPath": str(tmp_path / "llama-server.exe"),
                    "modelPath": str(model),
                    "ctxSize": 8192,
                    "gpuLayers": 42,
                    "idleMinutes": 10,
                },
            },
        }
    )
    (tmp_path / "llama-server.exe").write_text("fake", encoding="utf-8")
    calls: list[list[str]] = []

    def fake_popen(argv, **_kwargs):
        calls.append(list(argv))
        return FakeProcess()

    server = LlamaServer(
        settings,
        popen=fake_popen,
        wait_ready=lambda _server, _timeout: True,
        start_watchdog=False,
        log_dir=tmp_path / "logs",
    )
    status = server.start(wait=True)
    assert status["state"] == "ready"
    argv = calls[0]
    assert argv[0] == str(tmp_path / "llama-server.exe")
    assert "-m" in argv and str(model) in argv
    assert "-c" in argv and "8192" in argv
    assert "-ngl" in argv and "42" in argv
    assert "--no-ui" in argv
    assert "--api-key" in argv
    assert "--alias" in argv

    stopped = server.stop()
    assert stopped["state"] == "stopped"


def test_start_uses_explicit_mmproj_path(tmp_path: Path) -> None:
    model = _model(tmp_path / "llm" / "Inkling" / "main-Q4_K_XL.gguf")
    auto = _model(tmp_path / "llm" / "Inkling" / "mmproj-auto.gguf", 10)
    chosen = _model(tmp_path / "llm" / "shared" / "mmproj-vision.gguf", 10)
    settings = SettingsStore(tmp_path / "settings.json")
    settings.update(
        {
            "paths": {"models": str(tmp_path)},
            "promptAssistant": {
                "local": {
                    "binaryPath": str(tmp_path / "llama-server.exe"),
                    "modelPath": str(model),
                    "mmprojPath": str(chosen),
                    "useMmproj": True,
                }
            },
        }
    )
    (tmp_path / "llama-server.exe").write_text("fake", encoding="utf-8")
    calls: list[list[str]] = []

    server = LlamaServer(
        settings,
        popen=lambda argv, **_kwargs: (calls.append(list(argv)) or FakeProcess()),
        wait_ready=lambda _server, _timeout: True,
        start_watchdog=False,
        log_dir=tmp_path / "logs",
    )
    status = server.start(wait=True)
    assert status["state"] == "ready"
    argv = calls[0]
    assert argv[argv.index("--mmproj") + 1] == str(chosen)
    assert str(auto) not in argv
    assert status["mmproj"] == str(chosen)
    assert status["mmprojPath"] == str(chosen)


def test_start_fails_when_mmproj_path_missing(tmp_path: Path) -> None:
    model = _model(tmp_path / "llm" / "Inkling" / "main-Q4_K_XL.gguf")
    settings = SettingsStore(tmp_path / "settings.json")
    settings.update(
        {
            "paths": {"models": str(tmp_path)},
            "promptAssistant": {
                "local": {
                    "binaryPath": str(tmp_path / "llama-server.exe"),
                    "modelPath": str(model),
                    "mmprojPath": str(tmp_path / "nope.gguf"),
                    "useMmproj": True,
                }
            },
        }
    )
    (tmp_path / "llama-server.exe").write_text("fake", encoding="utf-8")
    calls: list[list[str]] = []

    server = LlamaServer(
        settings,
        popen=lambda argv, **_kwargs: (calls.append(list(argv)) or FakeProcess()),
        wait_ready=lambda _server, _timeout: True,
        start_watchdog=False,
        log_dir=tmp_path / "logs",
    )
    status = server.start(wait=True)
    assert status["state"] == "failed"
    assert status["error"]["code"] == "LLM_MMPROJ_MISSING"
    assert calls == []


def test_status_reports_configured_mmproj_and_availability(tmp_path: Path) -> None:
    model = _model(tmp_path / "llm" / "Inkling" / "main-Q4_K_XL.gguf")
    _model(tmp_path / "llm" / "Inkling" / "mmproj-auto.gguf", 10)
    chosen = _model(tmp_path / "llm" / "shared" / "mmproj-vision.gguf", 10)
    settings = SettingsStore(tmp_path / "settings.json")
    settings.update(
        {
            "paths": {"models": str(tmp_path)},
            "promptAssistant": {
                "local": {
                    "modelPath": str(model),
                    "mmprojPath": str(chosen),
                    "useMmproj": True,
                }
            },
        }
    )
    status = LlamaServer(settings, start_watchdog=False).status()
    assert status["mmprojPath"] == str(chosen)
    assert status["mmprojAvailable"] is True

    settings.update({"promptAssistant": {"local": {"mmprojPath": str(tmp_path / "gone.gguf")}}})
    missing = LlamaServer(settings, start_watchdog=False).status()
    assert missing["mmprojAvailable"] is False


def test_start_failure_reports_log_tail(tmp_path: Path) -> None:
    model = _model(tmp_path / "llm" / "Inkling" / "main-Q4_K_XL.gguf")
    settings = SettingsStore(tmp_path / "settings.json")
    settings.update(
        {
            "paths": {"models": str(tmp_path)},
            "promptAssistant": {
                "local": {
                    "binaryPath": str(tmp_path / "llama-server.exe"),
                    "modelPath": str(model),
                }
            },
        }
    )
    (tmp_path / "llama-server.exe").write_text("fake", encoding="utf-8")

    server = LlamaServer(
        settings,
        popen=lambda *_a, **_k: FakeProcess(),
        wait_ready=lambda _server, _timeout: False,
        start_watchdog=False,
        log_dir=tmp_path / "logs",
    )
    status = server.start(wait=True)
    assert status["state"] == "failed"
    assert status["error"]["code"] == "LLM_START_FAILED"


def test_missing_model_is_reported(tmp_path: Path) -> None:
    settings = SettingsStore(tmp_path / "settings.json")
    settings.update(
        {
            "paths": {"models": str(tmp_path)},
            "promptAssistant": {
                "local": {"binaryPath": str(tmp_path / "llama-server.exe")}
            },
        }
    )
    (tmp_path / "llama-server.exe").write_text("fake", encoding="utf-8")
    server = LlamaServer(
        settings,
        popen=lambda *_a, **_k: FakeProcess(),
        wait_ready=lambda _server, _timeout: True,
        start_watchdog=False,
        log_dir=tmp_path / "logs",
    )
    status = server.start(wait=True)
    assert status["state"] == "failed"
    assert status["error"]["code"] == "LLM_MODEL_MISSING"


class FakeResponse:
    def __init__(self, payload: dict) -> None:
        self.status_code = 200
        self.text = ""
        self._payload = payload

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *_args) -> False:
        return False

    def iter_bytes(self):
        yield json.dumps(self._payload).encode("utf-8")

    def iter_lines(self):
        yield json.dumps(self._payload)


class FakeClient:
    def __init__(self, responses: list[dict], bodies: list[dict]) -> None:
        self.responses = list(responses)
        self.bodies = bodies

    def __enter__(self) -> "FakeClient":
        return self

    def __exit__(self, *_args) -> False:
        return False

    def stream(self, _method: str, _url: str, *, headers=None, json=None):
        self.bodies.append(json)
        return FakeResponse(self.responses.pop(0))


def _local_server(tmp_path: Path, *, thinking: bool = True) -> LlamaServer:
    settings = SettingsStore(tmp_path / "settings.json")
    settings.update(
        {
            "promptAssistant": {
                "local": {"enableThinking": thinking},
            }
        }
    )
    server = LlamaServer(settings, start_watchdog=False, log_dir=tmp_path / "logs")
    server.ensure_ready = lambda _timeout: {}  # type: ignore[method-assign]
    server._port = 4321
    server._token = "test-token"
    return server


def _chat_payload(
    content: str,
    *,
    finish: str = "length",
    completion: int = 16384,
    reasoning: str = "",
) -> dict:
    return {
        "choices": [
            {
                "message": {"content": content, "reasoning_content": reasoning},
                "finish_reason": finish,
            }
        ],
        "usage": {"prompt_tokens": 100, "completion_tokens": completion},
    }


def test_chat_retries_empty_thinking_answer(tmp_path: Path, monkeypatch) -> None:
    bodies: list[dict] = []
    fake = FakeClient(
        [
            _chat_payload("", finish="length", reasoning="long reasoning"),
            _chat_payload("final prompt", finish="stop", completion=20),
        ],
        bodies,
    )
    monkeypatch.setattr(httpx, "Client", lambda **_kwargs: fake)
    result = _local_server(tmp_path).chat(
        [{"role": "user", "content": "make a prompt"}], max_tokens=16384
    )
    assert result.content == "final prompt"
    assert len(bodies) == 2
    assert bodies[0]["chat_template_kwargs"] == {"enable_thinking": True}
    assert bodies[1]["chat_template_kwargs"] == {"enable_thinking": False}


def test_chat_sends_reasoning_budget_when_thinking_is_on(tmp_path: Path, monkeypatch) -> None:
    bodies: list[dict] = []
    fake = FakeClient([_chat_payload("ok", finish="stop", completion=8)], bodies)
    monkeypatch.setattr(httpx, "Client", lambda **_kwargs: fake)
    result = _local_server(tmp_path).chat(
        [{"role": "user", "content": "make a prompt"}],
        max_tokens=8192,
        enable_thinking=True,
        reasoning_budget=2048,
    )
    assert result.content == "ok"
    assert bodies[0]["chat_template_kwargs"] == {"enable_thinking": True}
    assert bodies[0]["reasoning_budget_tokens"] == 2048


def test_chat_sends_reasoning_off_flags_with_zero_budget(tmp_path: Path, monkeypatch) -> None:
    bodies: list[dict] = []
    fake = FakeClient([_chat_payload("ok", finish="stop", completion=8)], bodies)
    monkeypatch.setattr(httpx, "Client", lambda **_kwargs: fake)
    result = _local_server(tmp_path).chat(
        [{"role": "user", "content": "make a prompt"}],
        max_tokens=8192,
        enable_thinking=False,
        reasoning_budget=4096,
    )
    assert result.content == "ok"
    assert bodies[0]["chat_template_kwargs"] == {"enable_thinking": False}
    assert bodies[0]["reasoning_effort"] == "none"
    assert bodies[0]["reasoning_budget_tokens"] == 0


def test_chat_empty_error_reports_finish_reason_and_usage(
    tmp_path: Path, monkeypatch
) -> None:
    bodies: list[dict] = []
    fake = FakeClient(
        [
            _chat_payload("", finish="length", reasoning="x"),
            _chat_payload("", finish="length", reasoning="y"),
            _chat_payload("", finish="length", reasoning="z"),
        ],
        bodies,
    )
    monkeypatch.setattr(httpx, "Client", lambda **_kwargs: fake)
    with pytest.raises(LlmError) as excinfo:
        _local_server(tmp_path).chat(
            [{"role": "user", "content": "make a prompt"}], max_tokens=16384
        )
    assert excinfo.value.code == "LLM_BAD_RESPONSE"
    assert "finish_reason=length" in excinfo.value.detail
    assert "completion_tokens=16384" in excinfo.value.detail
    assert "reasoning_chars=1" in excinfo.value.detail
    assert "retried_with_thinking_off=yes" in excinfo.value.detail
    assert len(bodies) == 3
    assert bodies[2].get("cache_prompt") is False


def test_chat_empty_with_thinking_off_retries_without_prompt_cache(
    tmp_path: Path, monkeypatch
) -> None:
    bodies: list[dict] = []
    fake = FakeClient(
        [
            _chat_payload("", finish="length", reasoning=""),
            _chat_payload("recovered prompt", finish="stop", completion=20),
        ],
        bodies,
    )
    monkeypatch.setattr(httpx, "Client", lambda **_kwargs: fake)
    result = _local_server(tmp_path, thinking=False).chat(
        [{"role": "user", "content": "make a prompt"}],
        max_tokens=16384,
        enable_thinking=False,
        reasoning_budget=0,
    )
    assert result.content == "recovered prompt"
    assert len(bodies) == 2
    assert bodies[0].get("cache_prompt") is None
    assert bodies[1].get("cache_prompt") is False
    assert bodies[1]["chat_template_kwargs"] == {"enable_thinking": False}


def test_chat_empty_with_thinking_off_reports_cache_retry_when_still_empty(
    tmp_path: Path, monkeypatch
) -> None:
    bodies: list[dict] = []
    fake = FakeClient(
        [
            _chat_payload("", finish="length", reasoning=""),
            _chat_payload("", finish="length", reasoning=""),
            _chat_payload("", finish="length", reasoning=""),
        ],
        bodies,
    )
    monkeypatch.setattr(httpx, "Client", lambda **_kwargs: fake)
    with pytest.raises(LlmError) as excinfo:
        _local_server(tmp_path, thinking=False).chat(
            [{"role": "user", "content": "make a prompt"}],
            max_tokens=16384,
            enable_thinking=False,
            reasoning_budget=0,
        )
    assert len(bodies) == 3
    assert bodies[1].get("cache_prompt") is False
    assert bodies[1]["chat_template_kwargs"] == {"enable_thinking": False}
    assert bodies[2]["chat_template_kwargs"] == {"enable_thinking": True}
    assert bodies[2]["reasoning_budget_tokens"] > 0
    assert "finish_reason=length" in excinfo.value.detail


def test_chat_empty_with_thinking_off_and_cache_disabled_uses_thinking_fallback(
    tmp_path: Path, monkeypatch
) -> None:
    bodies: list[dict] = []
    fake = FakeClient(
        [
            _chat_payload("", finish="length", reasoning=""),
            _chat_payload("recovered prompt", finish="stop", completion=20),
        ],
        bodies,
    )
    monkeypatch.setattr(httpx, "Client", lambda **_kwargs: fake)
    result = _local_server(tmp_path, thinking=False).chat(
        [{"role": "user", "content": "make a prompt"}],
        max_tokens=16384,
        enable_thinking=False,
        prompt_cache=False,
        reasoning_budget=0,
    )
    assert result.content == "recovered prompt"
    assert len(bodies) == 2
    assert bodies[0]["chat_template_kwargs"] == {"enable_thinking": False}
    assert bodies[1]["chat_template_kwargs"] == {"enable_thinking": True}
    assert bodies[1]["reasoning_budget_tokens"] > 0
    assert bodies[1].get("cache_prompt") is False


def test_chat_control_token_loop_is_treated_as_empty_and_retried(
    tmp_path: Path, monkeypatch
) -> None:
    bodies: list[dict] = []
    fake = FakeClient(
        [
            _chat_payload(
                "<|message_model|><|content_thinking|><|end_message|>" * 2,
                finish="stop",
                completion=16,
            ),
            _chat_payload("recovered prompt", finish="stop", completion=20),
        ],
        bodies,
    )
    monkeypatch.setattr(httpx, "Client", lambda **_kwargs: fake)
    result = _local_server(tmp_path, thinking=False).chat(
        [{"role": "user", "content": "make a prompt"}],
        max_tokens=4096,
        enable_thinking=False,
        prompt_cache=False,
    )
    assert result.content == "recovered prompt"
    assert len(bodies) == 2
    assert bodies[1]["chat_template_kwargs"] == {"enable_thinking": True}


def test_chat_empty_with_thinking_off_stop_uses_thinking_fallback(
    tmp_path: Path, monkeypatch
) -> None:
    bodies: list[dict] = []
    fake = FakeClient(
        [
            _chat_payload("", finish="stop", completion=1),
            _chat_payload("recovered prompt", finish="stop", completion=20),
        ],
        bodies,
    )
    monkeypatch.setattr(httpx, "Client", lambda **_kwargs: fake)
    result = _local_server(tmp_path, thinking=False).chat(
        [{"role": "user", "content": "make a prompt"}],
        max_tokens=4096,
        enable_thinking=False,
        prompt_cache=False,
    )
    assert result.content == "recovered prompt"
    assert len(bodies) == 2
    assert bodies[1]["chat_template_kwargs"] == {"enable_thinking": True}


def test_thinking_off_fallback_is_remembered_for_following_calls(
    tmp_path: Path, monkeypatch
) -> None:
    bodies: list[dict] = []
    fake = FakeClient(
        [
            _chat_payload("", finish="length", reasoning=""),
            _chat_payload("first", finish="stop", completion=20),
            _chat_payload("second", finish="stop", completion=20),
        ],
        bodies,
    )
    monkeypatch.setattr(httpx, "Client", lambda **_kwargs: fake)
    server = _local_server(tmp_path, thinking=False)
    first = server.chat(
        [{"role": "user", "content": "make a prompt"}],
        max_tokens=2048,
        enable_thinking=False,
        prompt_cache=False,
    )
    second = server.chat(
        [{"role": "user", "content": "make a prompt"}],
        max_tokens=2048,
        enable_thinking=False,
        prompt_cache=False,
    )
    assert (first.content, second.content) == ("first", "second")
    assert len(bodies) == 3
    assert bodies[0]["chat_template_kwargs"] == {"enable_thinking": False}
    assert bodies[1]["chat_template_kwargs"] == {"enable_thinking": True}
    assert bodies[2]["chat_template_kwargs"] == {"enable_thinking": True}
    assert bodies[2]["reasoning_budget_tokens"] == 256


def test_inkling_thinking_off_starts_with_bounded_thinking_budget(
    tmp_path: Path, monkeypatch
) -> None:
    _model(
        tmp_path / "llm" / "Inkling-2-Mini-GGUF" / "Inkling-2-Mini-UD-Q4_K_XL.gguf"
    )
    server = _local_server(tmp_path, thinking=False)
    server._model = scan_llm_models([tmp_path])[0]
    bodies: list[dict] = []
    fake = FakeClient([_chat_payload("ok", finish="stop", completion=2)], bodies)
    monkeypatch.setattr(httpx, "Client", lambda **_kwargs: fake)
    result = server.chat(
        [{"role": "user", "content": "make a prompt"}],
        max_tokens=2048,
        enable_thinking=False,
        prompt_cache=False,
    )
    assert result.content == "ok"
    assert bodies[0]["chat_template_kwargs"] == {"enable_thinking": True}
    assert bodies[0]["reasoning_budget_tokens"] == 256


def test_inkling_thinking_off_hides_internal_reasoning_deltas(
    tmp_path: Path, monkeypatch
) -> None:
    _model(
        tmp_path / "llm" / "Inkling-2-Mini-GGUF" / "Inkling-2-Mini-UD-Q4_K_XL.gguf"
    )
    server = _local_server(tmp_path, thinking=False)
    server._model = scan_llm_models([tmp_path])[0]
    bodies: list[dict] = []
    fake = FakeClient(
        [_chat_payload("ok", finish="stop", completion=2, reasoning="secret thoughts")],
        bodies,
    )
    monkeypatch.setattr(httpx, "Client", lambda **_kwargs: fake)
    deltas: list[dict] = []
    result = server.chat(
        [{"role": "user", "content": "make a prompt"}],
        max_tokens=2048,
        enable_thinking=False,
        prompt_cache=False,
        cancel=threading.Event(),
        on_delta=deltas.append,
    )
    assert result.content == "ok"
    assert not any(delta.get("kind") == "reasoning" for delta in deltas)
    assert any(delta.get("kind") == "content" for delta in deltas)


def test_chat_can_disable_prompt_cache_up_front(tmp_path: Path, monkeypatch) -> None:
    bodies: list[dict] = []
    fake = FakeClient([_chat_payload("ok", finish="stop", completion=8)], bodies)
    monkeypatch.setattr(httpx, "Client", lambda **_kwargs: fake)
    result = _local_server(tmp_path, thinking=False).chat(
        [{"role": "user", "content": "make a prompt"}],
        max_tokens=8192,
        enable_thinking=False,
        prompt_cache=False,
    )
    assert result.content == "ok"
    assert bodies[0]["cache_prompt"] is False


def test_chat_empty_with_cache_already_disabled_retries_once(tmp_path: Path, monkeypatch) -> None:
    bodies: list[dict] = []
    fake = FakeClient(
        [
            _chat_payload("", finish="length", reasoning=""),
            _chat_payload("recovered prompt", finish="stop", completion=20),
        ],
        bodies,
    )
    monkeypatch.setattr(httpx, "Client", lambda **_kwargs: fake)
    result = _local_server(tmp_path, thinking=False).chat(
        [{"role": "user", "content": "make a prompt"}],
        max_tokens=16384,
        enable_thinking=False,
        prompt_cache=False,
    )
    assert result.content == "recovered prompt"
    assert len(bodies) == 2
    assert bodies[1].get("cache_prompt") is False


def test_chat_empty_with_cache_disabled_reports_detail_when_still_empty(
    tmp_path: Path, monkeypatch
) -> None:
    bodies: list[dict] = []
    fake = FakeClient(
        [
            _chat_payload("", finish="length", reasoning=""),
            _chat_payload("", finish="length", reasoning=""),
        ],
        bodies,
    )
    monkeypatch.setattr(httpx, "Client", lambda **_kwargs: fake)
    with pytest.raises(LlmError) as excinfo:
        _local_server(tmp_path, thinking=False).chat(
            [{"role": "user", "content": "make a prompt"}],
            max_tokens=16384,
            enable_thinking=False,
            prompt_cache=False,
        )
    assert len(bodies) == 2
    assert "retried_after_empty_limit=yes" in excinfo.value.detail
    assert "retried_without_prompt_cache=yes" in excinfo.value.detail


def test_chat_stream_requests_usage_chunk(tmp_path: Path, monkeypatch) -> None:
    bodies: list[dict] = []
    cancel = threading.Event()
    fake = FakeClient([_chat_payload("ok", finish="stop", completion=8)], bodies)
    monkeypatch.setattr(httpx, "Client", lambda **_kwargs: fake)
    result = _local_server(tmp_path, thinking=False).chat(
        [{"role": "user", "content": "make a prompt"}],
        max_tokens=8192,
        cancel=cancel,
        enable_thinking=False,
    )
    assert result.content == "ok"
    assert bodies[0]["stream"] is True
    assert bodies[0]["stream_options"] == {"include_usage": True}


def test_chat_cancel_streams_so_it_stops_before_full_answer(tmp_path: Path, monkeypatch) -> None:
    bodies: list[dict] = []
    cancel = threading.Event()

    class SlowResponse(FakeResponse):
        def iter_lines(self):
            cancel.set()
            yield json.dumps(_chat_payload("ok", finish="stop", completion=8))

    class SlowClient(FakeClient):
        def stream(self, _method, _url, *, headers=None, json=None):
            self.bodies.append(json)
            return self.responses.pop(0)

    fake = SlowClient([SlowResponse(_chat_payload("ok", finish="stop", completion=8))], bodies)
    monkeypatch.setattr(httpx, "Client", lambda **_kwargs: fake)
    with pytest.raises(LlmError) as excinfo:
        _local_server(tmp_path).chat(
            [{"role": "user", "content": "make a prompt"}],
            max_tokens=8192,
            cancel=cancel,
            enable_thinking=False,
        )
    assert excinfo.value.code == "LLM_CANCELLED"
    assert bodies[0]["stream"] is True


def test_idle_watchdog_does_not_stop_while_a_request_is_active(
    tmp_path: Path,
) -> None:
    server = _local_server(tmp_path, thinking=False)
    server._state = "ready"
    server._process = FakeProcess()
    server._started_at = 0
    server._last_used = 0
    server._clock = lambda: 10000
    server._active_requests = 1
    stopped: list[dict] = []
    server.stop = lambda **kwargs: stopped.append(kwargs)  # type: ignore[method-assign]
    calls = 0

    def sleep(_seconds: float) -> None:
        nonlocal calls
        calls += 1
        if calls > 1:
            raise StopIteration

    server._sleep = sleep
    with pytest.raises(StopIteration):
        server._watch()
    assert stopped == []

    server._active_requests = 0
    calls = 0
    server._watch()
    assert stopped == [{"reason": "idle"}]


class _Health(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"status":"ok"}')

    def log_message(self, *_args) -> None:
        pass


def _listen_health() -> tuple[ThreadingHTTPServer, int]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Health)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, int(server.server_address[1])


def test_health_probe_ignores_system_proxy(tmp_path: Path, monkeypatch) -> None:
    """A global/system proxy must not sit between us and loopback.

    httpx resolves proxies from ``urllib.request.getproxies()``, which on
    Windows reads the Internet Settings registry and ignores ``ProxyOverride``.
    A Windows global proxy therefore turned every ``/health`` poll into a proxy
    request; the probe got 502 and the app reported ``LLM_START_FAILED`` even
    though llama-server had loaded fine.
    """
    server, port = _listen_health()
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    try:
        settings = SettingsStore(tmp_path / "settings.json")
        local = LlamaServer(settings, start_watchdog=False, log_dir=tmp_path / "logs")
        local._port = port
        assert llm_local._wait_health(local, 5.0) is True
    finally:
        server.shutdown()
        server.server_close()


def test_chat_uses_no_proxy_client(tmp_path: Path, monkeypatch) -> None:
    seen: dict = {}
    fake = FakeClient([_chat_payload("final prompt", finish="stop", completion=8)], [])

    def fake_client(**kwargs):
        seen.update(kwargs)
        return fake

    monkeypatch.setattr(httpx, "Client", fake_client)
    _local_server(tmp_path).chat([{"role": "user", "content": "make a prompt"}])
    assert seen["trust_env"] is False
    assert seen["timeout"] == 300
