from __future__ import annotations

import pytest

from app.director import STYLE_BASE_PROFILES
from app.directorspec import (
    build_asset_spec,
    build_asset_upscale_spec,
    build_shot_spec,
    render_frames,
)


def _project() -> dict:
    return {
        "g0": {"aspect": "9:16", "styleBase": "BASE_ANIME"},
        "render": {
            "checkpoint": "",
            "lora": "",
            "sampler": "euler",
            "steps": 8,
            "quantDit": "int8",
            "megapixels": 0.5,
            "selfLift": {"enabled": True, "stage1Steps": 5, "scale": 2.0},
        },
        "assets": {
            "items": [
                {"id": "a1", "slot": 1, "role": "character", "name": "顾深", "prompt": "Three panels", "seed": 7, "aspect": "4:3", "megapixels": 2.0},
                {"id": "a2", "slot": 2, "role": "scene", "name": "书房", "prompt": "A study", "seed": None, "aspect": "9:16", "megapixels": 2.0},
            ]
        },
        "shots": [],
    }


def test_build_asset_spec_is_pure_text_to_image() -> None:
    asset = _project()["assets"]["items"][0]
    spec, _issues = build_asset_spec(_project(), asset, raw_dir="D:/raw/assets")
    assert spec["mode"] == "ideogram"
    assert spec["refs"] == []
    # The G0 style lock is prefixed so Ideogram renders the asset in the same
    # style as the video prompt, rather than falling back to a generic look.
    style_prefix = STYLE_BASE_PROFILES["BASE_ANIME"]["prompt"] + ". "
    assert spec["prompt"]["text"].startswith(style_prefix)
    assert spec["prompt"]["text"].endswith("Three panels")
    assert spec["output"]["name"] == "01_character"
    assert spec["output"]["dir"] == "D:/raw/assets"
    assert spec["output"]["aspect"] == "4:3"
    assert spec["output"]["megapixels"] == 2.0
    assert spec["output"]["seed"] == 7
    assert spec["ideogram"]["snapback"] == "auto"
    assert spec["sampling"]["steps"] == 12
    assert spec["quant"] == {"dit": "int8", "text": "int8"}


def test_build_asset_spec_uses_the_ideogram_checkpoint_from_the_catalog() -> None:
    asset = _project()["assets"]["items"][0]
    catalog = {
        "roles": {
            "diffusion": [
                {"name": "h3.safetensors", "modelFamily": "h3", "engineLoadable": True},
                {
                    "name": "ideogram_4.6_bf16.safetensors",
                    "modelFamily": "ideogram4",
                    "engineLoadable": True,
                    "isPrimary": False,
                    "path": "E:/models/ideogram_4.6_bf16.safetensors",
                },
            ],
            "text_encoder": [
                {
                    "name": "qwen3vl_8b_bf16.safetensors",
                    "isPrimary": False,
                    "path": "E:/models/text_encoders/qwen/qwen3vl_8b_bf16.safetensors",
                },
                {"name": "clip_l.safetensors", "isPrimary": True, "path": "F:/models/text_encoders/clip_l.safetensors"},
            ],
        }
    }
    spec, _issues = build_asset_spec(_project(), asset, raw_dir="D:/raw/assets", catalog=catalog)
    assert spec["model"]["checkpoint"] == "E:/models/ideogram_4.6_bf16.safetensors"
    assert spec["model"]["textEncoder"] == "E:/models/text_encoders/qwen/qwen3vl_8b_bf16.safetensors"


def test_build_asset_upscale_spec_points_at_previous_output() -> None:
    spec, _issues = build_asset_upscale_spec(
        "D:/raw/assets/01_character.png",
        "D:/models/upscale_models/relayvsr_x2.safetensors",
        "D:/models/vae/relayvsr_vae_x2.safetensors",
        name="01_character",
        out_dir="D:/out/assets/character",
    )
    assert spec["mode"] == "upscale"
    assert spec["upscale"]["source"] == "D:/raw/assets/01_character.png"
    assert spec["upscale"]["scale"] == 2.0
    assert spec["output"]["name"] == "01_character"
    assert spec["output"]["dir"] == "D:/out/assets/character"
    assert spec["upscale"]["colorFix"] == "off"


def test_build_shot_spec_prefixes_the_detail_section_with_the_g0_style() -> None:
    project = _project()
    shot = {
        "index": 1,
        "title": "风格",
        "durationS": 5.0,
        "prompt": {
            "text": "subject_definitions:\n<Subject 1> is ...\n\n"
            "detailed_description:\n[Shot 1] He walks down the hall."
        },
    }
    spec, _issues = build_shot_spec(
        project, shot, refs=[{"path": "D:/a.png", "name": "a"}], out_dir="D:/out"
    )
    clause = STYLE_BASE_PROFILES["BASE_ANIME"]["prompt"]
    text = spec["prompt"]["text"]
    assert f"detailed_description:\nThe visual style is {clause}. [Shot 1]" in text
    assert text.count(clause) == 1


def test_build_shot_spec_does_not_double_the_style_prefix() -> None:
    project = _project()
    clause = STYLE_BASE_PROFILES["BASE_ANIME"]["prompt"]
    shot = {
        "index": 1,
        "durationS": 5.0,
        "prompt": {
            "text": f"subject_definitions:\n<Subject 1> is ...\n\n"
            f"detailed_description:\nThe visual style is {clause}. [Shot 1] He walks."
        },
    }
    spec, _issues = build_shot_spec(
        project, shot, refs=[{"path": "D:/a.png", "name": "a"}], out_dir="D:/out"
    )
    assert spec["prompt"]["text"].count(clause) == 1


def test_build_shot_spec_keeps_slot_order_and_generates_audio() -> None:
    project = _project()
    shot = {
        "index": 1,
        "title": "摊牌",
        "durationS": 8.0,
        "subjectIds": ["a1"],
        "anchorIds": [],
        "prompt": {"text": "subject_definitions:\n..."},
    }
    spec, _issues = build_shot_spec(
        project,
        shot,
        refs=[{"path": "D:/out/assets/character/01_character.png", "name": "顾深"}],
        out_dir="D:/out/shots",
    )
    assert spec["mode"] == "ref2va-multi"
    assert [item["kind"] for item in spec["refs"]] == ["image"]
    assert spec["refs"][0]["path"] == "D:/out/assets/character/01_character.png"
    assert spec["refs"][0]["sizeExpr"] == "max"
    assert spec["audio"] == {"mode": "generate", "path": ""}
    assert spec["prompt"]["fileMode"] is True
    assert spec["output"]["frames"] == render_frames(8.0)
    assert spec["output"]["megapixels"] == 0.5
    assert spec["latentUpscale"]["enabled"] is True
    # Stage 1 spends 5 of the 8 steps at 544x928; the remaining 3 run at 1088x1856.
    assert spec["latentUpscale"]["stage1Steps"] == 5
    assert spec["latentUpscale"]["scale"] == 2.0
    assert (spec["output"]["width"], spec["output"]["height"]) == (544, 928)
    from app.command import effective_output_size, format_latent_upscaler

    assert format_latent_upscaler(spec).endswith(":5+3:x2")
    assert effective_output_size(spec) == (1088, 1856)


def test_director_frames_follow_the_actual_duration() -> None:
    # 6 s × 24 fps = 144 → snapped up to the next H3 grid value 158.
    assert render_frames(6.0) == 158
    # An on-grid duration needs no enlargement.
    assert render_frames(8.0) == 192
    # Fractional durations are rounded to the nearest frame then snapped up.
    assert render_frames(6.5) == 158
    assert render_frames(7.0) == 175
    # Director no longer pads like MV (MV would ask for 192 frames for 7 s);
    # the grid frame count is also the final clip length.
    from app.mv import shot_frames

    assert shot_frames(7.0) == (192, 168)
    assert render_frames(7.0) != shot_frames(7.0)[0]


def test_build_shot_spec_attaches_character_voice_after_picture_refs(tmp_path) -> None:
    project = _project()
    voice = tmp_path / "linwan.wav"
    voice.write_bytes(b"RIFF")
    project["assets"]["items"][0]["voice"] = {"path": str(voice), "name": "linwan"}
    shot = {
        "index": 1,
        "title": "摊牌",
        "durationS": 8.0,
        "subjectIds": ["a1"],
        "cuts": [{"n": 1, "at": 0.0, "framing": "medium", "angle": "side-45", "camera": "static", "action": "x.", "dialogue": [{"speaker": "a1", "text": "你早就知道了。"}]}],
        "prompt": {"text": "subject_definitions:\n..."},
    }
    spec, _issues = build_shot_spec(
        project,
        shot,
        refs=[{"path": "D:/out/assets/character/01_character.png", "name": "顾深"}],
        out_dir="D:/out/shots",
    )
    assert [item["kind"] for item in spec["refs"]] == ["image", "audio"]
    assert spec["refs"][1]["path"] == str(voice)
    assert spec["audio"] == {"mode": "generate", "path": ""}


def test_build_shot_spec_omits_voices_for_non_participants() -> None:
    project = _project()
    project["assets"]["items"][0]["voice"] = {"path": "D:/v/gu.wav", "name": "gu"}
    shot = {"index": 1, "title": "空镜", "durationS": 5.0, "subjectIds": ["a2"], "cuts": [], "prompt": {"text": "x"}}
    spec, _issues = build_shot_spec(project, shot, refs=[{"path": "D:/a.png", "name": "a"}], out_dir="D:/out")
    assert [item["kind"] for item in spec["refs"]] == ["image"]


def test_build_shot_spec_can_disable_self_lift_and_change_megapixels() -> None:
    project = _project()
    project["render"].update({"megapixels": 0.8, "selfLift": {"enabled": False, "stage1Steps": 5, "scale": 2.0}})
    shot = {"index": 1, "durationS": 5.0, "prompt": {"text": "x"}}
    spec, _issues = build_shot_spec(project, shot, refs=[{"path": "D:/a.png", "name": "a"}], out_dir="D:/out")
    assert spec["latentUpscale"]["enabled"] is False
    assert spec["output"]["megapixels"] == 0.8


def test_build_shot_spec_keeps_custom_self_lift_split() -> None:
    project = _project()
    project["render"].update({"selfLift": {"enabled": True, "stage1Steps": 6, "scale": 1.5}})
    shot = {"index": 1, "durationS": 5.0, "prompt": {"text": "x"}}
    spec, _issues = build_shot_spec(project, shot, refs=[{"path": "D:/a.png", "name": "a"}], out_dir="D:/out")
    assert spec["latentUpscale"]["stage1Steps"] == 6
    assert spec["latentUpscale"]["scale"] == 1.5
    from app.command import effective_output_size, format_latent_upscaler

    assert format_latent_upscaler(spec).endswith(":6+2:x1.5")
    assert (spec["output"]["width"], spec["output"]["height"]) == (544, 928)
    # 544x928 x1.5 = 816x1392, each snapped up to the next 32-multiple.
    assert effective_output_size(spec) == (832, 1408)


def test_build_shot_spec_requires_prompt() -> None:
    from app.director import DirectorError

    with pytest.raises(DirectorError) as caught:
        build_shot_spec(_project(), {"index": 1, "durationS": 8.0, "prompt": {"text": ""}}, refs=[], out_dir="D:/out")
    assert caught.value.code == "DIRECTOR_SHOT_PROMPT_EMPTY"
