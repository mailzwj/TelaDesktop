from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import assetvision
from app.config import SettingsStore
from app.events import EventBus
from app.llm_common import ChatResult
from app.mv_prompt import MvPromptError
from app.prompts import PromptService
from app.secrets import SecretStore


class FakeCloud:
    def __init__(self, contents: list[str]) -> None:
        self.contents = contents
        self.calls: list[list[dict]] = []

    def configured(self) -> bool:
        return True

    def public(self) -> dict:
        return {"baseUrl": "https://example", "model": "m", "keySet": True, "envKey": False}

    def chat(self, messages, **_kwargs) -> ChatResult:
        self.calls.append(messages)
        return ChatResult(
            content=self.contents.pop(0),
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


def _prompt(*, sections: bool = True) -> str:
    if not sections:
        return "<Audio 1> is copied."
    return (
        "subject_definitions:\n<Subject 1> is <Picture 1>.\n"
        "summary:\n[audio reuse] A performance.\n"
        "retention_analysis:\n<Audio 1>: fully_copy.\n"
        "detailed_description:\n[Shot 1] The singer performs.\n"
        "<Subject 1> (S1) sings on camera, lips opening and shaping every syllable in sync with <Audio 1>.\n"
        "<d>[Chinese] 测试歌词</d>\n"
        'Song title "测试歌名" and singer credit "网络歌手".\n'
        "overall_soundscape:\nFrom <Audio 1>.\n"
        "non_diegetic_music:\nFrom <Audio 1>."
    )


def _payload() -> dict:
    return {
        "audioPath": "C:/media/song.mp3",
        "imagePath": "C:/media/singer.png",
        "songName": "测试歌名",
        "singerName": "网络歌手",
        "style": "国风",
        "lyrics": "1\n00:00:01,000 --> 00:00:05,000\n测试歌词",
    }


def _valid_json(two_shots: bool = False) -> str:
    data = {
        "shot_1": {
            "start_time": "00:00.000",
            "end_time": "00:05.000" if two_shots else "00:10.000",
            "duration": 5.0 if two_shots else 10.0,
            "prompt": _prompt(),
        }
    }
    if two_shots:
        data["shot_2"] = {
            "start_time": "00:05.000",
            "end_time": "00:10.000",
            "duration": 5.0,
            "prompt": _prompt(),
        }
    return json.dumps(data, ensure_ascii=False)


@pytest.fixture(autouse=True)
def fake_media(monkeypatch):
    monkeypatch.setattr(
        assetvision,
        "probe_audio_info",
        lambda _path, **_kwargs: {"durationS": 10.0, "codec_name": "mp3"},
    )
    monkeypatch.setattr(
        assetvision,
        "prepare_asset",
        lambda *_args, **_kwargs: SimpleNamespace(
            images=[{"data": b"image", "mime": "image/png"}]
        ),
    )


def test_generate_mv_storyboard_returns_valid_json(tmp_path: Path) -> None:
    cloud = FakeCloud([_valid_json()])
    result = _service(tmp_path, cloud).generate_mv_storyboard(_payload())
    assert result["shotCount"] == 1
    assert result["durationS"] == 10.0
    assert result["storyboard"]["shot_1"]["start_time"] == "00:00.000"
    assert result["storyboard"]["shot_1"]["end_time"] == "00:10.000"
    system = cloud.calls[0][0]["content"]
    assert "Return exactly ONE JSON object" in system
    user = cloud.calls[0][1]["content"]
    image_parts = [part for part in user if part.get("type") == "image_url"]
    assert image_parts
    # The singer reference must reach the provider as a real base64 payload,
    # not just a file name in the text: cloud gateways silently ignore missing
    # image blocks and still return a valid-looking storyboard.
    assert image_parts[0]["image_url"]["url"] == "data:image/png;base64,aW1hZ2U="
    assert result["singerImage"] == {
        "name": "singer.png",
        "sent": True,
        "bytes": 5,
        "mime": "image/png",
        "referencedShots": ["shot_1"],
    }


def test_generate_mv_storyboard_repairs_invalid_reply(tmp_path: Path) -> None:
    cloud = FakeCloud([json.dumps({"shot_1": {"start_time": "00:00.000", "end_time": "00:10.000", "duration": 10, "prompt": "<Audio 1>"}}), _valid_json()])
    result = _service(tmp_path, cloud).generate_mv_storyboard(_payload())
    assert result["meta"]["attempts"] == 2
    assert len(cloud.calls) == 2
    assert "failed validation" in cloud.calls[1][-1]["content"]
    # The repair turn keeps the original user message (and its image) so the
    # model does not lose the singer reference between attempts.
    for call in cloud.calls:
        assert any(part.get("type") == "image_url" for part in call[1]["content"])


def test_generate_mv_storyboard_requires_vision(tmp_path: Path) -> None:
    cloud = FakeCloud([_valid_json()])
    service = _service(tmp_path, cloud)
    service.settings.update({"promptAssistant": {"vision": {"enabled": False}}})
    with pytest.raises(MvPromptError) as excinfo:
        service.generate_mv_storyboard(_payload())
    assert excinfo.value.code == "MV_LLM_VISION_REQUIRED"


def test_generate_mv_storyboard_raises_after_persistent_defects(tmp_path: Path) -> None:
    bad = json.dumps(
        {"shot_1": {"start_time": "00:00.000", "end_time": "00:10.000", "duration": 10, "prompt": "<Audio 1>"}}
    )
    cloud = FakeCloud([bad, bad, bad])
    with pytest.raises(MvPromptError) as excinfo:
        _service(tmp_path, cloud).generate_mv_storyboard(_payload())
    assert excinfo.value.code == "MV_STORYBOARD_INVALID"
