from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import director_prompt
from app.director import STYLE_BASE_PROFILES

_STYLE_ANIME = STYLE_BASE_PROFILES["BASE_ANIME"]["prompt"]


def _project() -> dict:
    return {
        "title": "凶宅",
        "entry": "script",
        "g0": {"aspect": "9:16", "styleBase": "BASE_ANIME", "language": "zh", "durationTier": 8, "seam": "hard-cut"},
        "space": {"furniture": ["八仙桌"], "positions": [], "directions": ["门口"], "doors": []},
        "inputs": {"idea": "", "script": "顾深：你早就知道了。"},
        "assets": {
            "items": [
                {"id": "a1", "slot": 1, "role": "character", "name": "顾深", "definition": "The man in Picture 1: ...", "textOnly": False},
                {"id": "a2", "slot": None, "role": "prop", "name": "冥币", "definition": "A stack of joss paper.", "textOnly": True},
            ]
        },
        "shots": [],
    }


def test_stage_list_and_messages_are_strict_json_contracts() -> None:
    assert director_prompt.STAGES == ("outline", "script", "assets", "shots", "compile")
    messages = director_prompt.build_stage_messages("outline", {"project": _project()})
    assert messages[0]["role"] == "system"
    assert "JSON" in messages[0]["content"]
    assert messages[1]["role"] == "user"
    assert "凶宅" in messages[1]["content"]


def test_asset_and_compile_messages_translate_the_style_base_code() -> None:
    # BASE_ANIME alone is not a visual description; the stage prompt must carry
    # the same English style wording that the image and video builders enforce.
    assets = director_prompt.build_stage_messages("assets", {"project": _project()})
    assert "VISUAL STYLE LOCK" in assets[0]["content"]
    assert _STYLE_ANIME in assets[0]["content"]
    assert _STYLE_ANIME in assets[1]["content"]
    assert "Every image prompt must start with the exact visual_style_lock phrase" in assets[1]["content"]

    shot = {
        "index": 1,
        "title": "摊牌",
        "durationS": 8.0,
        "subjectIds": ["a1"],
        "cuts": [],
    }
    plan = director_prompt.compile_plan(
        {"stage": "compile", "project": _project(), "shot": shot, "settings": {}}
    )
    assert "VISUAL STYLE LOCK" in plan["messages"][0]["content"]
    assert _STYLE_ANIME in plan["messages"][0]["content"]
    assert _STYLE_ANIME in plan["messages"][1]["content"]


def test_style_base_change_replaces_the_previous_style_clause() -> None:
    from app.director import apply_style_to_asset_prompt, apply_style_to_video_prompt

    live = STYLE_BASE_PROFILES["BASE_LIVE"]["prompt"]
    ink = STYLE_BASE_PROFILES["BASE_INK"]["prompt"]
    asset = apply_style_to_asset_prompt(f"{live}. A dark hallway", "BASE_INK")
    assert asset == f"{ink}. A dark hallway"
    video = apply_style_to_video_prompt(
        f"detailed_description:\nThe visual style is {live}. [Shot 1] He walks.", "BASE_INK"
    )
    assert video == f"detailed_description:\nThe visual style is {ink}. [Shot 1] He walks."


def test_parse_stage_rejects_non_json_and_accepts_fenced_json() -> None:
    with pytest.raises(director_prompt.StageParseError) as caught:
        director_prompt.parse_stage("outline", "no json here", {"project": _project()})
    assert caught.value.code == "DIRECTOR_STAGE_NOT_JSON"
    data, defects, _warnings = director_prompt.parse_stage(
        "outline",
        "```json\n" + json.dumps({"logline": "一句话", "episodes": [], "spaceProposal": {}}) + "\n```",
        {"project": _project()},
    )
    assert data["logline"] == "一句话"
    assert defects == []


def test_parse_script_requires_episodes_scenes_and_referenced_segments() -> None:
    good = {
        "episodes": [
            {
                "index": 1,
                "scenes": [
                    {"index": 1, "slug": "door", "conflict": "fear", "text": "A: Look."},
                ],
            }
        ],
        "segments": [
            {"index": 1, "episode": 1, "scene": 1, "function": "hook", "durationS": 15, "hook": "the door"},
        ],
    }
    data, defects, _warnings = director_prompt.parse_stage(
        "script", json.dumps(good), {"project": _project()}
    )
    assert defects == []
    assert data["episodes"][0]["scenes"][0]["text"] == "A: Look."
    assert data["segments"][0]["durationS"] == 15.0

    # The screenshot's shape: segment cut points without any episode/scene body
    # must be rejected and sent back to the model for repair.
    _, missing_defects, _warnings = director_prompt.parse_stage(
        "script",
        json.dumps({"episodes": [], "segments": good["segments"]}, ensure_ascii=False),
        {"project": _project()},
    )
    codes = {item["code"] for item in missing_defects}
    assert "DIRECTOR_SCRIPT_EPISODES_EMPTY" in codes
    assert "DIRECTOR_SCRIPT_SEGMENT_SCENE_MISSING" in codes

    bad_duration = {
        **good,
        "segments": [{**good["segments"][0], "durationS": 30}],
    }
    _, duration_defects, _warnings = director_prompt.parse_stage(
        "script", json.dumps(bad_duration), {"project": _project()}
    )
    assert any(item["code"] == "DIRECTOR_SCRIPT_SEGMENT_DURATION" for item in duration_defects)


def test_parse_assets_normalizes_slots_and_requires_character_seed() -> None:
    content = json.dumps(
        {
            "items": [
                {"role": "character", "name": "顾深", "prompt": "p", "definition": "d", "seed": 1},
                {"role": "prop", "name": "冥币", "prompt": "p", "definition": "d"},
            ]
        }
    )
    data, defects, _warnings = director_prompt.parse_stage("assets", content, {"project": _project()})
    assert [item["slot"] for item in data["items"]] == [1, 2]
    assert defects == []
    assert data["items"][0]["prompt"] == f"{_STYLE_ANIME}. p"

    bad, bad_defects, _w = director_prompt.parse_stage(
        "assets",
        json.dumps({"items": [{"role": "character", "name": "顾深", "prompt": "p", "definition": "d"}]}),
        {"project": _project()},
    )
    assert bad is not None
    assert any(item["code"] == "DIRECTOR_ASSET_SEED_REQUIRED" for item in bad_defects)


def test_parse_assets_accepts_role_buckets_and_reports_empty() -> None:
    content = json.dumps(
        {
            "characters": [{"name": "顾深", "seed": 1, "prompt": "p", "definition": "d"}],
            "scenes": [{"name": "书房", "prompt": "p", "definition": "d"}],
        },
        ensure_ascii=False,
    )
    data, defects, _warnings = director_prompt.parse_stage("assets", content, {"project": _project()})
    assert defects == []
    assert [(item["role"], item["slot"]) for item in data["items"]] == [("character", 1), ("scene", 2)]

    empty, empty_defects, _w = director_prompt.parse_stage("assets", "{}", {"project": _project()})
    assert empty["items"] == []
    assert any(item["code"] == "DIRECTOR_ASSETS_EMPTY" for item in empty_defects)

    bare, bare_defects, _w = director_prompt.parse_stage(
        "assets",
        json.dumps([{"role": "prop", "name": "冥币", "prompt": "p", "definition": "d"}]),
        {"project": _project()},
    )
    assert bare_defects == []
    assert [item["name"] for item in bare["items"]] == ["冥币"]


def test_parse_assets_accepts_explicit_text_only_without_prompt() -> None:
    content = json.dumps(
        {
            "items": [
                {"role": "prop", "name": "Old letter", "textOnly": True, "definition": "A wet letter."}
            ]
        }
    )
    data, defects, _warnings = director_prompt.parse_stage("assets", content, {"project": _project()})
    assert defects == []
    assert data["items"][0]["slot"] is None
    assert data["items"][0]["textOnly"] is True
    assert data["items"][0]["status"] == "text-only"


def test_parse_assets_infers_text_only_when_model_omits_the_flag() -> None:
    content = json.dumps(
        {
            "items": [
                {
                    "role": "character",
                    "name": "Background voice",
                    "seed": None,
                    "aspect": None,
                    "megapixels": None,
                    "prompt": None,
                    "definition": "An off-screen village voice.",
                    "usage": "文字档兜底",
                }
            ]
        }
    )
    data, defects, _warnings = director_prompt.parse_stage("assets", content, {"project": _project()})
    assert defects == []
    assert data["items"][0]["slot"] is None
    assert data["items"][0]["textOnly"] is True
    assert data["items"][0]["status"] == "text-only"


def test_repair_instruction_accepts_string_defects_for_compile() -> None:
    text = director_prompt.repair_instruction(["缺少 summary"], json_only=False)
    assert "- 缺少 summary" in text
    assert "prompt text only" in text
    as_json = director_prompt.repair_instruction([{"code": "X", "message": "bad field"}])
    assert "- bad field" in as_json
    assert "JSON only" in as_json


def test_parse_shots_validates_duration_cuts_and_subject_ids() -> None:
    good = json.dumps(
        {
            "shots": [
                {
                    "index": 1,
                    "title": "摊牌",
                    "durationS": 8,
                    "subjectIds": ["a1"],
                    "anchorIds": [],
                    "cuts": [
                        {"n": 1, "at": 0.0, "framing": "medium", "angle": "side-45", "camera": "static", "action": "He puts it down.", "dialogue": []},
                        {"n": 2, "at": 4.0, "framing": "close-up", "angle": "side-45", "camera": "push-in-10cm", "action": "She looks up.", "dialogue": []},
                    ],
                    "ambient": "clock ticks",
                    "music": "N/A",
                }
            ]
        }
    )
    data, defects, warnings = director_prompt.parse_stage("shots", good, {"project": _project()})
    assert defects == []
    assert data["shots"][0]["durationS"] == 8.0
    assert not any("时长" in item["message"] for item in warnings)

    bad = json.dumps(
        {
            "shots": [
                {"index": 1, "title": "x", "durationS": 8, "subjectIds": ["nope"], "cuts": [{"n": 1, "at": 2.0, "action": "x"}]}
            ]
        }
    )
    _data, bad_defects, _w = director_prompt.parse_stage("shots", bad, {"project": _project()})
    codes = {item["code"] for item in bad_defects}
    assert "DIRECTOR_SHOT_SUBJECT_UNKNOWN" in codes
    assert "DIRECTOR_SHOT_FIRST_AT_ZERO" in codes


def test_parse_shots_maps_asset_names_to_ids_for_subjects_and_speakers() -> None:
    project = _project()
    project["assets"]["items"][0]["name"] = "Hero"
    content = json.dumps(
        {
            "shots": [
                {
                    "index": 1,
                    "title": "Shot",
                    "durationS": 8,
                    "subjectIds": ["Hero"],
                    "anchorIds": [],
                    "cuts": [
                        {
                            "n": 1,
                            "at": 0,
                            "framing": "medium",
                            "angle": "side-45",
                            "camera": "static",
                            "action": "He speaks.",
                            "dialogue": [{"speaker": "Hero", "text": "hello"}],
                        }
                    ],
                    "ambient": "wind",
                    "music": "N/A",
                }
            ]
        }
    )
    data, defects, _warnings = director_prompt.parse_stage("shots", content, {"project": project})
    assert defects == []
    assert data["shots"][0]["subjectIds"] == ["a1"]
    assert data["shots"][0]["cuts"][0]["dialogue"][0]["speaker"] == "a1"


def test_compile_plan_labels_follow_slots_and_brief_has_no_field_names() -> None:
    project = _project()
    shot = {
        "index": 1,
        "title": "摊牌",
        "durationS": 8.0,
        "subjectIds": ["a1"],
        "anchorIds": [],
        "cuts": [
            {"n": 1, "at": 0.0, "framing": "medium", "angle": "side-45", "camera": "static", "action": "He puts it down.", "dialogue": [{"speaker": "a1", "text": "你早就知道了。"}]}
        ],
        "ambient": "clock ticks",
        "music": "N/A",
    }
    plan = director_prompt.compile_plan({"stage": "compile", "project": project, "shot": shot, "settings": {}})
    assert plan["seconds"] == 8.0
    assert plan["shots"] == 1
    labels = [item["label"] for item in plan["labels"]]
    assert labels == ["<Picture 1>"]
    user = plan["messages"][1]["content"]
    assert "subject_definitions" not in user
    assert "你早就知道了" in user
    assert "The man in Picture 1" in user
    system = plan["messages"][0]["content"]
    assert "DIRECTOR CONTRACT" in system


def test_compile_plan_adds_audio_labels_for_bound_character_voices(tmp_path) -> None:
    project = _project()
    voice = tmp_path / "gu.wav"
    voice.write_bytes(b"RIFF")
    project["assets"]["items"][0]["voice"] = {"path": str(voice), "name": "gu"}
    shot = {
        "index": 1,
        "title": "摊牌",
        "durationS": 8.0,
        "subjectIds": ["a1"],
        "anchorIds": [],
        "cuts": [
            {"n": 1, "at": 0.0, "framing": "medium", "angle": "side-45", "camera": "static", "action": "He speaks.", "dialogue": [{"speaker": "a1", "text": "你早就知道了。"}]}
        ],
    }
    plan = director_prompt.compile_plan({"stage": "compile", "project": project, "shot": shot, "settings": {}})
    assert [item["label"] for item in plan["labels"]] == ["<Picture 1>", "<Audio 1>"]
    assert plan["audioLabels"] == ["<Audio 1>"]
    user = plan["messages"][1]["content"]
    assert "<Audio 1>" in user
    assert "voices:" in user


def test_format_feed_package_three_files() -> None:
    project = _project()
    project["render"] = {"aspect": "9:16", "megapixels": 0.5, "selfLift": {"enabled": True, "scale": 2.0}}
    project["shots"] = [
        {
            "index": 1,
            "title": "摊牌",
            "durationS": 8.0,
            "prompt": {
                "text": "subject_definitions:\n<Subject 1> is ...\n\nsummary:\nreference generation — ...\n\nretention_analysis:\n...\n\ndetailed_description:\n[Shot 1] ...\n\noverall_soundscape:\n...\n\nnon_diegetic_music:\nN/A"
            },
        }
    ]
    files = director_prompt.format_feed_package(project)
    names = [name for name, _text in files]
    assert names == ["段01_8s_摊牌.txt", "图槽表.md", "清单.json"]
    text = files[0][1]
    assert "**" not in text
    assert "```" not in text
    manifest = json.loads(files[2][1])
    assert manifest[0]["file"] == "段01_8s_摊牌.txt"
    assert manifest[0]["images"] == ["01_character.png"]
    assert manifest[0]["resolution"] == "1088x1856"
