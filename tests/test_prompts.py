from __future__ import annotations

import threading
from pathlib import Path

import pytest

from app.config import SettingsStore
from app.events import EventBus
from app.llm_common import ChatResult, LlmError
from app.prompts import PromptService
from app.secrets import SecretStore


class FakeCloud:
    def __init__(self, contents: list[str]) -> None:
        self.contents = contents
        self.calls: list[list[dict]] = []
        self.started = threading.Event()

    def configured(self) -> bool:
        return True

    def public(self) -> dict:
        return {"baseUrl": "https://example", "model": "m", "keySet": True, "envKey": False}

    def chat(self, messages, **_kwargs) -> ChatResult:
        self.calls.append(messages)
        content = self.contents.pop(0)
        self.started.set()
        return ChatResult(
            content=content,
            model="m",
            finish_reason="stop",
            elapsed_ms=1,
            usage={},
        )


def _service(tmp_path: Path, cloud: FakeCloud) -> PromptService:
    settings = SettingsStore(tmp_path / "settings.json")
    settings.update(
        {
            "promptAssistant": {
                "provider": "cloud",
                "cloud": {"baseUrl": "https://example/v1", "model": "m"},
            }
        }
    )
    return PromptService(
        settings,
        SecretStore(tmp_path / "secrets.json"),
        EventBus(),
        cloud=cloud,
    )


BASE_TEXT = (
    "integrated_multimodal_description: [Shot 1] A cat on a windowsill.\n\n"
    "overall_soundscape: Rain and a soft purr.\n\n"
    "non_diegetic_music: N/A"
)


def test_optimize_t2va_returns_base_prompt(tmp_path: Path) -> None:
    cloud = FakeCloud([BASE_TEXT])
    result = _service(tmp_path, cloud).optimize(
        {"mode": "t2v", "output": {"frames": 121}}, "A cat", "draft"
    )
    assert result["prompt"]["h3Mode"] == "T2VA"
    assert result["prompt"]["missing"] == []
    assert result["prompt"]["text"].startswith("integrated_multimodal_description")
    assert result["meta"]["provider"] == "cloud"


def test_local_output_budget_is_16k_and_clamped_by_ctx(tmp_path: Path) -> None:
    service = _service(tmp_path, FakeCloud([]))
    messages = [{"role": "user", "content": "x" * 1000}]
    assert service._local_max_tokens(messages, {"ctxSize": 32768}) == 16384
    assert service._local_max_tokens(messages, {"ctxSize": 8192}) < 8192
    with pytest.raises(LlmError) as excinfo:
        service._local_max_tokens(
            [{"role": "user", "content": "x" * 4000}], {"ctxSize": 2048}
        )
    assert excinfo.value.code == "LLM_CONTEXT_TOO_SMALL"


def test_optimize_i2va_prepends_instruction(tmp_path: Path) -> None:
    cloud = FakeCloud([BASE_TEXT])
    result = _service(tmp_path, cloud).optimize(
        {"mode": "i2v", "firstFrame": "a.png", "output": {"frames": 121}},
        "A cat",
        "draft",
    )
    assert result["prompt"]["text"].startswith("For the target video")


def test_optimize_ref2va_six_sections(tmp_path: Path) -> None:
    content = """subject_definitions: <Picture 1> is the hero.
summary: A hero runs.
retention_analysis: <Picture 1> is preserved.
detailed_description: [Shot 1] The hero runs.
overall_soundscape: Rain.
non_diegetic_music: N/A"""
    cloud = FakeCloud([content])
    result = _service(tmp_path, cloud).optimize(
        {
            "mode": "ref2va-multi",
            "refs": [{"kind": "image", "name": "hero.png"}],
            "output": {"frames": 121},
        },
        "A hero",
        "draft",
    )
    assert result["prompt"]["format"] == "ref2va"
    assert result["prompt"]["missing"] == []


def test_missing_field_triggers_one_repair(tmp_path: Path) -> None:
    partial = "integrated_multimodal_description: [Shot 1] A cat."
    cloud = FakeCloud([partial, BASE_TEXT])
    result = _service(tmp_path, cloud).optimize(
        {"mode": "t2v", "output": {"frames": 121}}, "A cat", "draft"
    )
    assert result["meta"]["repaired"] is True
    assert result["prompt"]["missing"] == []
    assert len(cloud.calls) == 2


def test_repair_is_triggered_by_structural_warnings(tmp_path: Path) -> None:
    # All three fields are present, but the speaking description has no <d>
    # dialogue tag: the prompt is still unusable and must be repaired.
    broken = (
        "integrated_multimodal_description: [Shot 1] A man says hello.\n\n"
        "overall_soundscape: Rain.\n\n"
        "non_diegetic_music: N/A"
    )
    fixed = (
        "integrated_multimodal_description: [Shot 1] A man (S1) says: "
        "<d>[English] Hello.</d>\n\n"
        "overall_soundscape: Rain.\n\n"
        "non_diegetic_music: N/A"
    )
    cloud = FakeCloud([broken, fixed])
    result = _service(tmp_path, cloud).optimize(
        {"mode": "t2v", "output": {"frames": 121}}, "A man speaks", "draft"
    )
    assert result["meta"]["repaired"] is True
    assert len(cloud.calls) == 2
    assert result["prompt"]["defects"] == []
    repair_prompt = cloud.calls[1][-1]["content"]
    assert "台词标签" in repair_prompt
    assert "Return prompt text only." in repair_prompt


def test_repair_keeps_best_attempt_and_respects_attempt_cap(tmp_path: Path) -> None:
    only_description = "integrated_multimodal_description: [Shot 1] A cat.\n"
    cloud = FakeCloud([only_description, only_description, BASE_TEXT])
    result = _service(tmp_path, cloud).optimize(
        {"mode": "t2v", "output": {"frames": 121}}, "A cat", "draft"
    )
    # Two repair passes max: the initial call plus MAX_REPAIR_ATTEMPTS.
    assert len(cloud.calls) == 3
    assert result["prompt"]["missing"] == []
    assert result["meta"]["repaired"] is True


class FakeLocal:
    def __init__(self, contents: list[str]) -> None:
        self.contents = contents
        self.calls: list[list[dict]] = []

    def status(self) -> dict:
        return {
            "state": "ready",
            "installed": True,
            "models": [{"path": "D:/llm/model.gguf"}],
            "visionReady": False,
            "useMmproj": False,
            "mmprojAvailable": False,
            "error": None,
        }

    def chat(self, messages, **_kwargs) -> ChatResult:
        self.calls.append(messages)
        return ChatResult(self.contents.pop(0), "local", "stop", 1, {})


def _local_service(tmp_path: Path, local: FakeLocal) -> PromptService:
    settings = SettingsStore(tmp_path / "settings.json")
    settings.update(
        {
            "promptAssistant": {
                "provider": "local",
                "local": {"ctxSize": 32768},
            }
        }
    )
    return PromptService(
        settings,
        SecretStore(tmp_path / "secrets.json"),
        EventBus(),
        local=local,
    )


def test_local_model_falls_back_to_compact_contract(tmp_path: Path) -> None:
    only_description = "integrated_multimodal_description: [Shot 1] A cat.\n"
    local = FakeLocal([only_description, only_description, only_description, BASE_TEXT])
    result = _local_service(tmp_path, local).optimize(
        {"mode": "t2v", "output": {"frames": 121}}, "A cat", "draft"
    )
    # initial call + MAX_REPAIR_ATTEMPTS + one compact retry
    assert len(local.calls) == 4
    assert "integrated_multimodal_description" in local.calls[-1][0]["content"]
    assert result["prompt"]["missing"] == []
    assert result["meta"]["repaired"] is True


def test_unsupported_mode(tmp_path: Path) -> None:
    cloud = FakeCloud([BASE_TEXT])
    with pytest.raises(LlmError) as excinfo:
        _service(tmp_path, cloud).optimize(
            {"mode": "image-16mp", "output": {"frames": 1}}, "A cat", "draft"
        )
    assert excinfo.value.code == "PROMPT_MODE_UNSUPPORTED"


def test_empty_brief_is_rejected(tmp_path: Path) -> None:
    cloud = FakeCloud([BASE_TEXT])
    with pytest.raises(LlmError) as excinfo:
        _service(tmp_path, cloud).optimize(
            {"mode": "t2v", "output": {"frames": 121}}, "", "draft"
        )
    assert excinfo.value.code == "PROMPT_EMPTY_BRIEF"


def test_invalid_action_is_rejected(tmp_path: Path) -> None:
    cloud = FakeCloud([BASE_TEXT])
    with pytest.raises(LlmError) as excinfo:
        _service(tmp_path, cloud).optimize(
            {"mode": "t2v", "output": {"frames": 121}}, "A cat", "nope"
        )
    assert excinfo.value.code == "PROMPT_ACTION_INVALID"


def test_keyframe_targets_require_their_frames(tmp_path: Path) -> None:
    cloud = FakeCloud([BASE_TEXT])
    service = _service(tmp_path, cloud)
    with pytest.raises(LlmError) as excinfo:
        service.optimize(
            {"mode": "t2v", "output": {"frames": 121}},
            "A cat",
            "draft",
            options={"target": "FL2VA"},
        )
    assert excinfo.value.code == "PROMPT_KEYFRAME_MISSING"


def test_single_flight_rejects_second_request(tmp_path: Path) -> None:
    class BlockingCloud(FakeCloud):
        def chat(self, messages, **_kwargs):
            self.calls.append(messages)
            self.started.set()
            threading.Event().wait(0.3)
            return super().chat(messages, **_kwargs)

    cloud = BlockingCloud([BASE_TEXT])
    service = _service(tmp_path, cloud)
    errors: list[LlmError] = []

    def first() -> None:
        service.optimize({"mode": "t2v", "output": {"frames": 121}}, "A cat", "draft")

    thread = threading.Thread(target=first)
    thread.start()
    assert cloud.started.wait(1.0)
    with pytest.raises(LlmError) as excinfo:
        service.optimize({"mode": "t2v", "output": {"frames": 121}}, "A cat", "draft")
    assert excinfo.value.code == "LLM_BUSY"
    thread.join(timeout=3)


def test_unsupported_ideogram_mode_has_its_own_hint(tmp_path: Path) -> None:
    cloud = FakeCloud([BASE_TEXT])
    service = _service(tmp_path, cloud)
    with pytest.raises(LlmError) as excinfo:
        service.optimize({"mode": "ideogram", "output": {"frames": 1}}, "A cat", "draft")
    assert excinfo.value.code == "PROMPT_MODE_UNSUPPORTED"
    assert "Ideogram" in (excinfo.value.detail or "")
