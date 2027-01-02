from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import assetvision
from app.config import SettingsStore
from app.engine import EngineManager
from app.events import EventBus
from app.llm_common import ChatResult
from app.server import AppContext, create_app
from app.services import EngineService
from app.spec import dimensions_for
from tests.conftest import LOOPBACK_CLIENT, session_cookie

TOKEN = "test-token"


def _prompt() -> str:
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


def _storyboard_json() -> str:
    return json.dumps(
        {
            "shot_1": {
                "start_time": "00:00.000",
                "end_time": "00:10.000",
                "duration": 10.0,
                "prompt": _prompt(),
            }
        },
        ensure_ascii=False,
    )


class FakeCloud:
    def __init__(self, content: str) -> None:
        self.content = content

    def configured(self) -> bool:
        return True

    def public(self) -> dict:
        return {"baseUrl": "https://example/v1", "model": "m", "keySet": True, "envKey": False}

    def chat(self, _messages, **_kwargs) -> ChatResult:
        return ChatResult(self.content, "m", "stop", 1, {})


@pytest.fixture()
def api(tmp_path: Path, monkeypatch, fake_probe):
    monkeypatch.setenv("TELA_DATA_DIR", str(tmp_path / "data"))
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
    settings = SettingsStore(tmp_path / "config" / "settings.json")
    settings.update(
        {
            "promptAssistant": {
                "provider": "cloud",
                "cloud": {"baseUrl": "https://example/v1", "model": "m"},
            }
        }
    )
    engine = EngineManager(root=tmp_path / "engines" / "tela")
    bus = EventBus()
    ctx = AppContext(
        settings=settings,
        engine=engine,
        bus=bus,
        service=EngineService(engine, bus),
        token=TOKEN,
        port=8794,
        jobs_root=tmp_path / "data" / "jobs",
        library_root=tmp_path / "data" / "library",
    )
    ctx.secrets.set_llm_api_key("sk-test")
    ctx.prompts.cloud = FakeCloud(_storyboard_json())
    song = tmp_path / "song.mp3"
    song.write_bytes(b"ID3" + b"\0" * 64)
    image = tmp_path / "singer.png"
    image.write_bytes(b"\x89PNG\r\n")
    with TestClient(create_app(ctx), client=LOOPBACK_CLIENT) as client:
        client.cookies.set("tela_session", session_cookie(TOKEN))
        yield client, ctx, tmp_path, song, image


def _payload(song: Path, image: Path) -> dict:
    return {
        "audioPath": str(song),
        "imagePath": str(image),
        "songName": "测试歌名",
        "singerName": "网络歌手",
        "style": "国风",
        "lyrics": "1\n00:00:01,000 --> 00:00:05,000\n测试歌词",
    }


def test_mv_storyboard_generation(api) -> None:
    client, _ctx, _tmp, song, image = api
    response = client.post("/api/mv/storyboard", json=_payload(song, image))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["shotCount"] == 1
    assert body["storyboard"]["shot_1"]["end_time"] == "00:10.000"


def test_mv_project_crud_and_settings(api) -> None:
    client, _ctx, _tmp, song, image = api
    board = json.loads(_storyboard_json())
    created = client.post(
        "/api/mv/projects",
        json={
            "inputs": {
                **_payload(song, image),
                "durationS": 10.0,
            },
            "storyboard": board,
            "render": {"checkpoint": "model.safetensors", "quantDit": "int8"},
        },
    )
    assert created.status_code == 200, created.text
    project = created.json()["project"]
    project_id = project["id"]
    assert project["shots"][0]["genFrames"] == 277
    assert project["shots"][0]["keepFrames"] == 240

    listed = client.get("/api/mv/projects").json()["projects"]
    assert listed[0]["id"] == project_id

    patched = client.patch(
        f"/api/mv/projects/{project_id}/render-settings",
        json={"aspect": "9:16", "megapixels": 0.3},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["project"]["render"]["aspect"] == "9:16"

    deleted = client.delete(f"/api/mv/projects/{project_id}")
    assert deleted.status_code == 200
    assert client.get(f"/api/mv/projects/{project_id}").status_code == 404


def test_mv_references_allow_song_preview(api) -> None:
    client, _ctx, _tmp, song, image = api
    board = json.loads(_storyboard_json())
    created = client.post(
        "/api/mv/projects",
        json={
            "inputs": {**_payload(song, image), "durationS": 10.0},
            "storyboard": board,
            "render": {},
        },
    )
    assert created.status_code == 200, created.text
    preview = client.get("/api/media/preview", params={"path": str(song)})
    assert preview.status_code == 200
    assert preview.content.startswith(b"ID3")


def test_mv_regenerate_shot_route(api, monkeypatch) -> None:
    client, ctx, _tmp, _song, _image = api
    calls: list[tuple[str, int, str]] = []

    def fake(project_id: str, index: int, prompt: str) -> dict:
        calls.append((project_id, index, prompt))
        return {"id": project_id, "status": "rendering"}

    monkeypatch.setattr(ctx.mvservice, "regenerate_shot", fake)
    response = client.post(
        "/api/mv/projects/demo/shots/2/regenerate",
        json={"prompt": "subject_definitions:\n<Audio 1> ..."},
    )
    assert response.status_code == 200, response.text
    assert response.json()["project"]["status"] == "rendering"
    assert calls == [("demo", 2, "subject_definitions:\n<Audio 1> ...")]


def test_mv_render_settings_toggle_self_lift(api) -> None:
    client, _ctx, _tmp, song, image = api
    created = client.post(
        "/api/mv/projects",
        json={
            "inputs": {**_payload(song, image), "durationS": 10.0},
            "storyboard": json.loads(_storyboard_json()),
            "render": {},
        },
    )
    assert created.status_code == 200, created.text
    project = created.json()["project"]
    assert project["render"]["selfLift"]["enabled"] is True
    project_id = project["id"]

    disabled = client.patch(
        f"/api/mv/projects/{project_id}/render-settings",
        json={"selfLift": {"enabled": False, "stage1Steps": 5, "scale": 2.0}},
    )
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["project"]["render"]["selfLift"]["enabled"] is False

    enabled = client.patch(
        f"/api/mv/projects/{project_id}/render-settings",
        json={"selfLift": {"enabled": True}},
    )
    assert enabled.status_code == 200, enabled.text
    assert enabled.json()["project"]["render"]["selfLift"] == {
        "enabled": True,
        "stage1Steps": 5,
        "scale": 2.0,
    }


def test_mv_options_reports_resolution_dimensions(api) -> None:
    client, _ctx, _tmp, _song, _image = api
    response = client.get("/api/mv/options")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert len(payload["dimensions"]) == len(payload["aspects"]) * len(payload["resolutions"])
    assert {item["megapixels"] for item in payload["resolutions"]} >= {0.4, 0.6, 1.0}
    expected = dimensions_for("16:9", 0.5)
    assert expected is not None
    entry = next(
        item
        for item in payload["dimensions"]
        if item["aspect"] == "16:9" and item["megapixels"] == 0.5
    )
    assert (entry["width"], entry["height"]) == expected


def test_mv_options_exposes_engine_value_for_comfyui_models(api, monkeypatch) -> None:
    client, ctx, tmp, _song, _image = api
    name = "minimax_h3_ref2va_int8_convrot.safetensors"
    path = tmp / "ComfyUI" / "models" / "diffusion_models" / name
    catalog = {
        "root": str(tmp / "models"),
        "roots": [str(tmp / "models"), str(tmp / "ComfyUI" / "models")],
        "roles": {
            "diffusion": [
                {
                    "name": name,
                    "path": str(path),
                    "root": str(tmp / "ComfyUI" / "models"),
                    "relPath": f"diffusion_models/{name}",
                    "quant": "int8",
                    "precision": "int8",
                    "ditLayout": "unpruned",
                    "engineLoadable": True,
                    "isPrimary": False,
                    "engineResolvable": False,
                }
            ]
        },
    }
    monkeypatch.setattr(ctx.models, "scan", lambda refresh=False: catalog)
    response = client.get("/api/mv/options")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["defaultCheckpoint"] == str(path)
    assert payload["models"][0]["value"] == str(path)
    assert payload["models"][0]["external"] is True


def test_mv_prompt_validate_route(api) -> None:
    client, _ctx, _tmp, _song, _image = api
    ok = client.post(
        "/api/mv/prompt/validate",
        json={
            "prompt": _prompt(),
            "shotIndex": 1,
            "songName": "测试歌名",
            "singerName": "网络歌手",
            "lyrics": "1\n00:00:01,000 --> 00:00:05,000\n测试歌词",
        },
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["issues"] == []

    bad = client.post(
        "/api/mv/prompt/validate",
        json={"prompt": "<Audio 1> only", "shotIndex": 2},
    )
    assert bad.status_code == 200, bad.text
    assert bad.json()["issues"]
