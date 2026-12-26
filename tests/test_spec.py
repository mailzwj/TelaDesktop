from __future__ import annotations

import json

import pytest

from app.spec import (
    DEFAULT_MODE,
    IMAGE_MODES,
    MODE_IDS,
    MODE_META,
    VIDEO_MODES,
    SpecError,
    default_spec,
    dimensions_for,
    duration_bounds,
    frames_for_duration,
    mode_inputs,
    normalize_spec,
    prepare_spec,
    snap_dimension,
    snap_frames,
    storyboard_max_shots,
)


def test_snap_frames_keeps_valid_grid() -> None:
    assert snap_frames(1) == 1
    assert snap_frames(5) == 5
    assert snap_frames(73) == 73
    assert snap_frames(124) == 124


def test_snap_frames_moves_to_nearest_grid() -> None:
    assert snap_frames(0) == 1
    assert snap_frames(2) == 5
    assert snap_frames(72) == 73
    assert snap_frames(80) == 73
    assert snap_frames(82) == 90


def test_snap_dimension_rounds_to_32() -> None:
    assert snap_dimension(1280) == 1280
    assert snap_dimension(1281) == 1280
    assert snap_dimension(1296) == 1312
    assert snap_dimension(1) == 32


def test_default_spec_is_independent_copy() -> None:
    first = default_spec("ref2va-swap")
    second = default_spec("ref2va-swap")
    first["refs"].append({"id": "r1", "kind": "image", "path": "a.png"})
    assert second["refs"] == []


def test_default_mode_is_multi_reference_and_normalizes_from_empty() -> None:
    """The workbench opens on this mode, so it must be a real, renderable spec.

    ``web/src/lib/spec.ts`` carries the same constant; if either side moves the
    other must follow, otherwise the first click renders a different mode than
    the one the picker shows as selected.
    """
    assert DEFAULT_MODE == "ref2va-multi"
    assert DEFAULT_MODE in MODE_IDS
    assert MODE_META[DEFAULT_MODE]["label"] == "多参考生视频"

    spec = default_spec()
    assert spec["mode"] == DEFAULT_MODE
    # A fresh clip defaults to generated speech and the usual video sampling.
    assert spec["audio"]["mode"] == "generate"
    assert spec["sampling"]["sampler"] == "euler"
    assert spec["output"]["frames"] == 73

    # Omitting ``mode`` entirely must land on the same mode.
    assert normalize_spec({})["mode"] == DEFAULT_MODE
    prepared, _issues = prepare_spec({"mode": ""})
    assert prepared["mode"] == DEFAULT_MODE


def test_storyboard_defaults_to_generated_speech() -> None:
    """New boards should generate speech; an explicit saved mode still wins."""
    from app.spec import default_spec, prepare_spec

    assert default_spec("storyboard")["audio"]["mode"] == "generate"

    prepared, _issues = prepare_spec({"mode": "storyboard"})
    assert prepared["audio"]["mode"] == "generate"

    # An existing board / user choice must not be overwritten by the new default.
    kept, _issues = prepare_spec({"mode": "storyboard", "audio": {"mode": "none"}})
    assert kept["audio"]["mode"] == "none"


def test_every_mode_declares_which_material_slots_it_uses() -> None:
    """The workbench hides slots a mode does not consume, so ``inputs`` must be
    present for all modes and only name slots the UI knows how to render.
    """
    allowed = {"refs", "frames", "dubSource"}
    for mode in MODE_IDS:
        inputs = MODE_META[mode].get("inputs")
        assert isinstance(inputs, list), f"{mode} is missing inputs"
        assert set(inputs) <= allowed, f"{mode} names unknown input {set(inputs) - allowed}"

    # The mapping the product asked for.
    assert mode_inputs("t2v") == []
    assert mode_inputs("i2v") == ["frames"]
    assert mode_inputs("fl2va-keyframes") == ["frames"]
    assert mode_inputs("ref2va-multi") == ["refs"]
    assert mode_inputs("ref2va-swap") == ["refs"]
    # 长视频 shows the reference list but no keyframe slots.
    assert mode_inputs("long-video") == ["refs"]
    assert mode_inputs("dub") == ["dubSource"]
    # Prompt-only modes must not advertise a picker at all.
    for mode in ("t2v", "pih3-fast", "storyboard", "quantize"):
        assert mode_inputs(mode) == [], f"{mode} should be prompt-only"
    # A mode must not need an input it never shows.
    for mode in MODE_IDS:
        for need in ("refs", "firstFrame"):
            if need in MODE_META[mode]["requires"]:
                expected = "refs" if need == "refs" else "frames"
                assert expected in mode_inputs(mode), f"{mode} requires {need} but hides {expected}"


def test_long_video_takes_a_free_duration_and_others_stay_capped() -> None:
    """长视频 is the only mode with an editable clip length.

    Its duration is typed in, defaults to 30 s, and must survive normalisation;
    every other video mode still rejects anything past the 15 s preset ceiling and
    falls back to its own default.
    """
    assert duration_bounds("long-video") == (1, 300)
    assert duration_bounds("t2v") == (1, 15)

    spec = default_spec("long-video")
    assert spec["output"]["durationS"] == 30
    assert spec["output"]["frames"] == frames_for_duration(30, max_seconds=300) == 736
    # A 30 s clip does not fit one window, so the mode ships windowing defaults.
    assert spec["memory"]["windowFrames"] == 141
    assert spec["memory"]["windowOverlap"] == 39

    # In range for 长视频, out of range for everything else.
    kept, _ = prepare_spec({"mode": "long-video", "output": {"durationS": 30}})
    assert kept["output"]["durationS"] == 30
    assert kept["output"]["frames"] == 736
    dropped, _ = prepare_spec({"mode": "t2v", "output": {"durationS": 30}})
    assert "durationS" not in dropped["output"]
    assert dropped["output"]["frames"] == 73

    # Past the long ceiling: duration is dropped, the mode default stands.
    too_long, _ = prepare_spec({"mode": "long-video", "output": {"durationS": 999}})
    assert "durationS" not in too_long["output"]
    assert too_long["output"]["frames"] == 736

    # Every frame count stays on the 17k+5 grid.
    for seconds in (1, 3, 15, 30, 60, 300):
        frames = frames_for_duration(seconds, max_seconds=300)
        assert frames % 17 == 5


def test_unknown_mode_is_rejected() -> None:
    with pytest.raises(SpecError) as excinfo:
        default_spec("nope")
    assert excinfo.value.code == "SPEC_MODE_INVALID"


def test_prepare_keeps_extend_and_dub_fields() -> None:
    extended, _ = prepare_spec(
        {
            "mode": "t2v",
            "extend": [{"path": "D:/a.mp4", "frames": 39, "at": -1, "noAudio": True, "soft": True}],
            "extendFollowSource": True,
        }
    )
    assert extended["extend"] == [
        {"path": "D:/a.mp4", "frames": 39, "at": -1, "noAudio": True, "soft": True}
    ]
    assert extended["extendFollowSource"] is True

    dubbed, _ = prepare_spec(
        {
            "mode": "dub",
            "dub": {"source": "D:/a.mp4"},
            "output": {"format": "flac"},
        }
    )
    assert dubbed["dub"] == {"source": "D:/a.mp4"}
    assert dubbed["output"]["format"] == "flac"


def test_prepare_keeps_guidance_slg_and_dials() -> None:
    spec, _issues = prepare_spec(
        {
            "mode": "t2v",
            "sampling": {"guidance": "tcfg", "slg": "7..9"},
            "dials": [{"ref": "smile", "strength": 0.5, "hold": True}],
        }
    )
    assert spec["sampling"]["guidance"] == "tcfg"
    assert spec["sampling"]["slg"] == "7..9"
    assert spec["dials"] == [{"ref": "smile", "strength": 0.5, "hold": True}]


def test_prepare_keeps_replay_source() -> None:
    spec, _issues = prepare_spec({"mode": "replay", "replay": {"from": "D:/out/a.mp4"}})
    assert spec["mode"] == "replay"
    assert spec["replay"] == {"from": "D:/out/a.mp4"}


def test_prepare_keeps_ref_prompt_only() -> None:
    spec, _issues = prepare_spec(
        {
            "mode": "ref2va-multi",
            "refs": [{"path": "D:/assets/a.png", "promptOnly": True}],
        }
    )
    assert spec["refs"][0]["promptOnly"] is True


def test_prepare_infers_kind_and_assigns_ids() -> None:
    spec, _issues = prepare_spec(
        {
            "mode": "ref2va-swap",
            "refs": [
                {"path": "D:/assets/a.png"},
                {"path": "D:/assets/b.mp4"},
                {"path": "D:/assets/c.wav"},
            ],
        }
    )
    assert [ref["kind"] for ref in spec["refs"]] == ["image", "video", "audio"]


def test_prepare_drops_size_suffix_on_non_image_refs() -> None:
    spec, _issues = prepare_spec(
        {
            "mode": "ref2va-multi",
            "refs": [
                {"kind": "image", "path": "D:/assets/a.png", "sizeExpr": "max"},
                {"kind": "video", "path": "D:/assets/b.mp4", "sizeExpr": "max"},
                {"kind": "audio", "path": "D:/assets/c.wav", "sizeExpr": "0.92mp"},
            ],
        }
    )
    assert spec["refs"][0]["sizeExpr"] == "max"
    assert "sizeExpr" not in spec["refs"][1]
    assert "sizeExpr" not in spec["refs"][2]
    assert [ref["id"] for ref in spec["refs"]] == ["r1", "r2", "r3"]


def test_prepare_snaps_frames_and_reports_info() -> None:
    spec, issues = prepare_spec({"mode": "i2v", "output": {"frames": 72}})
    assert spec["output"]["frames"] == 73
    codes = [issue["code"] for issue in issues]
    assert "V03_FRAMES_GRID" in codes
    assert all(issue["level"] == "info" for issue in issues if issue["code"] == "V03_FRAMES_GRID")


def test_prepare_snaps_explicit_dimensions() -> None:
    spec, issues = prepare_spec(
        {"mode": "i2v", "output": {"width": 1001, "height": 777}}
    )
    assert spec["output"]["width"] == 992
    assert spec["output"]["height"] == 768
    assert "size" not in spec["output"]
    assert "V04_DIM_MULTIPLE" in [issue["code"] for issue in issues]


def test_prepare_auto_branches_int4_lora() -> None:
    spec, issues = prepare_spec(
        {
            "mode": "ref2va-swap",
            "model": {
                "checkpoint": "minimax_h3_ref2va_int4.safetensors",
                "loras": [{"path": "swap.safetensors", "strength": 0.9}],
            },
        }
    )
    assert spec["model"]["loras"][0]["mode"] == "branch"
    assert "V13_LORA_BRANCH" in [issue["code"] for issue in issues]


def test_prepare_normalizes_audio_string() -> None:
    spec, _issues = prepare_spec({"mode": "ref2va-swap", "audio": "forced"})
    assert spec["audio"] == {"mode": "forced", "path": ""}


def test_normalize_spec_matches_prepare() -> None:
    raw = {"mode": "image-16mp", "output": {"frames": 9}}
    assert normalize_spec(raw)["output"]["frames"] == 1


def test_mode_meta_covers_every_mode() -> None:
    assert set(MODE_META) == set(MODE_IDS)


def test_default_spec_image_4_8mp_uses_mid_resolution() -> None:
    spec = default_spec("image-4-8mp")
    width = spec["output"]["width"]
    height = spec["output"]["height"]
    megapixels = width * height / 1_000_000
    assert 4 <= megapixels <= 8
    assert width % 32 == 0
    assert height % 32 == 0


# C1: malformed but JSON-valid input must never raise.


def test_prepare_survives_non_collection_refs() -> None:
    spec, _issues = prepare_spec({"mode": "ref2va-swap", "refs": 5})
    assert spec["refs"] == []


def test_prepare_survives_non_collection_loras() -> None:
    spec, _issues = prepare_spec({"mode": "ref2va-swap", "model": {"loras": 5}})
    assert spec["model"]["loras"] == []


def test_prepare_survives_non_collection_refmods() -> None:
    spec, _issues = prepare_spec({"mode": "ref2va-swap", "refmods": 5})
    assert spec["refmods"] == []


def test_prepare_survives_non_list_storyboard_shots() -> None:
    spec, _issues = prepare_spec({"mode": "storyboard", "storyboard": {"shots": 5}})
    assert spec["storyboard"]["shots"] == []


def test_prepare_normalizes_storyboard_shots() -> None:
    spec, _issues = prepare_spec(
        {
            "mode": "storyboard",
            "storyboard": {
                "shots": [
                    {"prompt": "a", "frames": 22, "prev": True},
                    {"prompt": "b", "seconds": 2.0, "seed": 3},
                ]
            },
        }
    )
    assert spec["storyboard"]["shots"] == [
        {"prompt": "a", "frames": 22},
        {"prompt": "b", "seconds": 2.0, "seed": 3},
    ]


def test_prepare_keeps_storyboard_v0522_fields() -> None:
    """Storage keeps the 0.5.22 shot fields; argv emission gates them by version."""
    spec, _issues = prepare_spec(
        {
            "mode": "storyboard",
            "storyboard": {
                "shots": [
                    {
                        "prompt": "a",
                        "chain": True,
                        "refs": [{"kind": "image", "path": "D:/a.png"}],
                        "refmods": [{"ref": "hero", "strength": 0.8}],
                        "cfg": 3.5,
                    }
                ]
            },
        }
    )
    shot = spec["storyboard"]["shots"][0]
    assert shot["chain"] is True
    assert shot["refs"] == [{"kind": "image", "path": "D:/a.png"}]
    assert shot["refmods"] == [{"ref": "hero", "strength": 0.8}]
    assert shot["cfg"] == 3.5


def test_prepare_caps_storyboard_shot_count() -> None:
    from app.spec import MAX_STORYBOARD_SHOTS

    shots = [{"prompt": f"p{i}"} for i in range(MAX_STORYBOARD_SHOTS + 10)]
    spec, issues = prepare_spec({"mode": "storyboard", "storyboard": {"shots": shots}})
    assert len(spec["storyboard"]["shots"]) == MAX_STORYBOARD_SHOTS
    assert any(item["code"] == "SHOT_COUNT_TRUNCATED" for item in issues)


def test_prepare_tolerates_storyboard_shots_of_wrong_type() -> None:
    spec, _issues = prepare_spec({"mode": "storyboard", "storyboard": {"shots": ["x", 3, None]}})
    assert spec["storyboard"]["shots"] == [
        {"prompt": ""},
        {"prompt": ""},
        {"prompt": ""},
    ]


def test_prepare_reports_shot_problems_once() -> None:
    """The shot clean-up runs in ``prepare_spec`` only, so issues are not duplicated.

    ``prepare_spec`` output holds no off-list fields left to drop, which also
    means the argv builder cannot report them again at render time.
    """
    spec, issues = prepare_spec(
        {"mode": "storyboard", "storyboard": {"shots": [{"prompt": "a", "prev": True, "frames": 10}]}}
    )
    codes = [item["code"] for item in issues]
    assert codes.count("SHOT_FIELD_DROPPED") == 1
    assert codes.count("SHOT_FRAMES_OFF_GRID") == 1

    from app.command import storyboard_payload

    _shots, render_issues = storyboard_payload(spec["storyboard"]["shots"])
    assert render_issues == []


def test_prepare_survives_infinite_frames() -> None:
    spec, _issues = prepare_spec({"mode": "i2v", "output": {"frames": float("inf")}})
    assert spec["output"]["frames"] == 73


def test_prepare_survives_infinite_width() -> None:
    spec, _issues = prepare_spec({"mode": "i2v", "output": {"width": float("inf")}})
    out = spec["output"]
    # A lone/unusable width is ignored; the mode's aspect+megapixels fills in.
    assert out["aspect"] == "16:9"
    assert out["width"] == 1280
    assert out["height"] == 704


def test_prepare_survives_infinite_seed() -> None:
    spec, _issues = prepare_spec({"mode": "i2v", "output": {"seed": float("inf")}})
    assert spec["output"]["seed"] == -1


def test_prepare_survives_absurd_frames() -> None:
    spec, _issues = prepare_spec({"mode": "i2v", "output": {"frames": 10**5000}})
    assert spec["output"]["frames"] == 99999


def test_prepare_clamps_crf_to_cli_range() -> None:
    assert prepare_spec({"output": {"crf": 99}})[0]["output"]["crf"] == 51
    assert prepare_spec({"output": {"crf": 52}})[0]["output"]["crf"] == 51
    assert prepare_spec({"output": {"crf": -5}})[0]["output"]["crf"] == 0


def test_prepare_output_is_json_serializable() -> None:
    spec, _issues = prepare_spec(
        {
            "mode": "i2v",
            "refs": [{"path": "a.png"}],
            "output": {"width": 1001, "height": 777},
        }
    )
    json.dumps(spec, allow_nan=False)


def test_prepare_sanitizes_adversarial_passthrough_values() -> None:
    raw = {
        "sampling": {"steps": 10**5000},
        "refs": [{"path": "a.png", "pinnedIndex": 10**5000}],
        "refmods": [{"ref": "r1", "copies": 10**5000}],
        "viggle": {"keyframeUntil": 10**5000},
        "inpaint": {"grow": 10**5000},
        "accel": {"qkvChunk": 10**5000},
        "memory": {"vramBudget": float("inf")},
        "storyboard": {"shots": [{"frames": 10**5000}]},
    }
    spec, _issues = prepare_spec(raw)
    json.dumps(spec, allow_nan=False)
    assert spec["sampling"]["steps"] == 2**53 - 1
    assert spec["refs"][0]["pinnedIndex"] == 2**53 - 1
    assert spec["refmods"][0]["copies"] == 2**53 - 1
    assert spec["viggle"]["keyframeUntil"] == 2**53 - 1
    assert spec["inpaint"]["grow"] == 2**53 - 1
    assert spec["accel"]["qkvChunk"] == 2**53 - 1
    assert spec["memory"]["vramBudget"] == 0.0
    # Shots now go through the same clean-up the argv builder uses, and an
    # off-grid frames value is dropped rather than clamped: snapping it would
    # rewrite the user's number, and 10**5000 is not on the 17k+5 grid at all.
    # The shot still has to stay JSON-encodable and be loudly flagged.
    assert "frames" not in spec["storyboard"]["shots"][0]
    assert any(item["code"] == "SHOT_FRAMES_OFF_GRID" for item in _issues)


def test_prepare_sanitizes_non_finite_passthrough_floats() -> None:
    spec, _issues = prepare_spec(
        {
            "mode": "i2v",
            "accel": {"qkvChunk": float("nan")},
            "memory": {"vramBudget": float("inf")},
        }
    )
    json.dumps(spec, allow_nan=False)
    assert spec["accel"]["qkvChunk"] == 0.0
    assert spec["memory"]["vramBudget"] == 0.0


def test_prepare_stringifies_non_string_mapping_keys() -> None:
    spec, _issues = prepare_spec({"mode": "i2v", "accel": {5: {"chunk": 1}}})
    assert spec["accel"] == {"5": {"chunk": 1}}


def test_prepare_truncates_pathologically_deep_sections() -> None:
    nested: dict[str, object] = {"leaf": 1}
    for _ in range(200):
        nested = {"next": nested}
    spec, _issues = prepare_spec({"mode": "i2v", "accel": nested})
    json.dumps(spec, allow_nan=False)


def test_prepare_rejects_structured_string_fields() -> None:
    spec, _issues = prepare_spec(
        {
            "mode": "i2v",
            "prompt": {"text": {"a": 1}, "negative": [1, 2]},
            "output": {"name": True},
        }
    )
    assert spec["prompt"]["text"] == ""
    assert spec["prompt"]["negative"] == ""
    assert spec["output"]["name"] == ""


@pytest.mark.parametrize("raw", [[], "x", 5])
def test_prepare_rejects_non_object_top_level(raw: object) -> None:
    with pytest.raises(SpecError):
        prepare_spec(raw)


# I1: a single string/dict lora is one lora, other scalars are ignored.


def test_prepare_accepts_single_lora_string() -> None:
    spec, _issues = prepare_spec(
        {"mode": "ref2va-swap", "model": {"loras": "swap.safetensors"}}
    )
    assert spec["model"]["loras"] == [{"path": "swap.safetensors"}]


def test_prepare_accepts_single_lora_dict() -> None:
    spec, _issues = prepare_spec(
        {
            "mode": "ref2va-swap",
            "model": {"loras": {"path": "swap.safetensors", "strength": 0.5}},
        }
    )
    assert spec["model"]["loras"] == [{"path": "swap.safetensors", "strength": 0.5}]


def test_prepare_ignores_none_and_number_loras() -> None:
    for value in (None, 5):
        spec, _issues = prepare_spec({"mode": "ref2va-swap", "model": {"loras": value}})
        assert spec["model"]["loras"] == []


def test_prepare_keeps_unfilled_lora_row() -> None:
    """A row the user just added must survive normalization.

    Regression: the UI's "添加" pushed ``{path: "", strength: 1}`` and the
    normalizer dropped it, so the row vanished and the button looked broken
    until clicked twice.
    """
    spec, _issues = prepare_spec(
        {"mode": "i2v", "model": {"loras": [{"path": "", "strength": 1}]}}
    )
    assert spec["model"]["loras"] == [{"path": "", "strength": 1.0}]

    # Normalizing again must not drop it either (autosave round-trips).
    again, _ = prepare_spec(spec)
    assert again["model"]["loras"] == [{"path": "", "strength": 1.0}]


def test_prepare_still_drops_fully_empty_lora() -> None:
    """Pure junk (no path, no options) must not accumulate in the spec."""
    spec, _issues = prepare_spec({"mode": "i2v", "model": {"loras": [{"path": ""}]}})
    assert spec["model"]["loras"] == []


def test_prepare_keeps_unfilled_lora_with_mode_only() -> None:
    spec, _issues = prepare_spec(
        {"mode": "i2v", "model": {"loras": [{"path": "", "mode": "branch"}]}}
    )
    assert spec["model"]["loras"] == [{"path": "", "mode": "branch"}]


def test_prepare_wraps_single_ref_scalar() -> None:
    spec, _issues = prepare_spec({"mode": "ref2va-swap", "refs": "D:/assets/a.png"})
    assert [(ref["kind"], ref["id"]) for ref in spec["refs"]] == [("image", "r1")]


# I2: a partial width/height pair falls back to the aspect+megapixels geometry.


def test_prepare_partial_width_falls_back_to_geometry() -> None:
    spec, _issues = prepare_spec({"mode": "i2v", "output": {"width": 1001}})
    out = spec["output"]
    assert out["aspect"] == "16:9"
    assert out["width"] % 32 == 0
    assert out["height"] % 32 == 0
    assert "size" not in out


def test_prepare_partial_height_falls_back_to_geometry() -> None:
    spec, _issues = prepare_spec({"mode": "i2v", "output": {"height": 777}})
    out = spec["output"]
    assert out["aspect"] == "16:9"
    assert out["width"] % 32 == 0
    assert out["height"] % 32 == 0
    assert "size" not in out


# I3: invalid values fall back to the mode defaults.


def test_prepare_invalid_sampling_uses_mode_defaults() -> None:
    spec, _issues = prepare_spec(
        {"mode": "i2v", "sampling": {"steps": "abc", "sampler": None}}
    )
    assert spec["sampling"]["steps"] == 25
    assert spec["sampling"]["sampler"] == "euler"


def test_prepare_invalid_image_vae_uses_mode_default() -> None:
    spec, _issues = prepare_spec({"mode": "image-16mp", "model": {"imageVae": None}})
    assert spec["model"]["imageVae"] == "auto"


def test_prepare_invalid_sampling_steps_uses_image_mode_default() -> None:
    spec, _issues = prepare_spec({"mode": "image-16mp", "sampling": {"steps": "abc"}})
    assert spec["sampling"]["steps"] == 25


def test_prepare_non_dict_output_keeps_mode_defaults() -> None:
    spec, _issues = prepare_spec({"mode": "i2v", "output": "bad"})
    assert spec["output"]["aspect"] == "16:9"
    assert spec["output"]["megapixels"] == 0.92
    assert spec["output"]["width"] == 1280
    assert spec["output"]["height"] == 704
    assert spec["output"]["frames"] == 73


# Duration and aspect/megapixels are the two new output controls.


def test_frames_for_duration_stays_on_grid() -> None:
    for seconds in range(1, 16):
        frames = frames_for_duration(seconds)
        assert frames == 1 or (frames >= 5 and (frames - 5) % 17 == 0), seconds


def test_frames_for_duration_matches_known_defaults() -> None:
    # The historical defaults must survive the switch to seconds.
    assert frames_for_duration(3) == 73
    assert frames_for_duration(5) == 124


def test_frames_for_duration_clamps_out_of_range() -> None:
    assert frames_for_duration(0) == frames_for_duration(1)
    assert frames_for_duration(999) == frames_for_duration(15)


def test_prepare_duration_drives_frames() -> None:
    spec, issues = prepare_spec({"mode": "i2v", "output": {"durationS": 5}})
    assert spec["output"]["durationS"] == 5
    assert spec["output"]["frames"] == 124
    assert "V03_FRAMES_GRID" not in [issue["code"] for issue in issues]


def test_prepare_duration_ignores_contradicting_frames() -> None:
    spec, _issues = prepare_spec({"mode": "i2v", "output": {"durationS": 2, "frames": 73}})
    assert spec["output"]["frames"] == frames_for_duration(2)


def test_prepare_invalid_duration_drops_it() -> None:
    spec, _issues = prepare_spec({"mode": "i2v", "output": {"durationS": 99}})
    assert "durationS" not in spec["output"]
    assert spec["output"]["frames"] == 73


def test_prepare_image_mode_has_no_duration() -> None:
    spec, _issues = prepare_spec({"mode": "image-16mp", "output": {"durationS": 5}})
    assert "durationS" not in spec["output"]
    assert spec["output"]["frames"] == 1


def test_dimensions_for_respects_aspect_and_budget() -> None:
    width, height = dimensions_for("16:9", 0.92)
    assert abs(width / height - 16 / 9) < 0.05
    assert width % 32 == 0 and height % 32 == 0
    assert 0.8 <= width * height / 1_000_000 <= 1.05

    square_w, square_h = dimensions_for("1:1", 0.92)
    assert square_w == square_h


def test_prepare_applies_aspect_and_megapixels() -> None:
    spec, _issues = prepare_spec(
        {"mode": "i2v", "output": {"aspect": "21:9", "megapixels": 2.0}}
    )
    out = spec["output"]
    assert out["aspect"] == "21:9"
    assert out["megapixels"] == 2.0
    assert "size" not in out
    assert abs(out["width"] / out["height"] - 21 / 9) < 0.1


def test_prepare_invalid_aspect_falls_back_to_mode_default() -> None:
    spec, _issues = prepare_spec(
        {"mode": "i2v", "output": {"aspect": "bogus", "megapixels": 2.0}}
    )
    out = spec["output"]
    assert out["aspect"] == "16:9"
    assert out["megapixels"] == 0.92


def test_prepare_legacy_size_expression_still_wins() -> None:
    spec, _issues = prepare_spec({"mode": "i2v", "output": {"size": "512x512"}})
    out = spec["output"]
    assert out["size"] == "512x512"
    assert "width" not in out and "height" not in out


def test_prepare_malformed_frames_uses_mode_default() -> None:
    spec, _issues = prepare_spec({"mode": "i2v", "output": {"frames": None}})
    assert spec["output"]["frames"] == 73


def test_prepare_invalid_audio_mode_uses_mode_default() -> None:
    spec, _issues = prepare_spec({"mode": "i2v", "audio": "banana"})
    assert spec["audio"]["mode"] == "generate"


def test_prepare_normalizes_audio_mode_whitespace_and_case() -> None:
    spec, _issues = prepare_spec({"mode": "i2v", "audio": " Forced "})
    assert spec["audio"] == {"mode": "forced", "path": ""}


def test_refmod_mode_defaults_have_no_duration_and_a_build_block() -> None:
    spec = default_spec("refmod")
    assert spec["mode"] == "refmod"
    assert spec["output"]["frames"] == 1
    assert "durationS" not in spec["output"]
    assert spec["audio"] == {"mode": "none", "path": ""}
    assert spec["refmod"]["dtype"] == "f32"
    assert spec["refmod"]["retention"] == 0.8
    assert spec["refmod"]["outName"] == ""


def test_prepare_refmod_strips_suffix_and_bounds_numbers() -> None:
    spec, _issues = prepare_spec(
        {
            "mode": "refmod",
            "refmod": {
                "outName": "hero.safetensors",
                "concept": "x" * 200,
                "description": "y" * 2000,
                "retention": "0.65",
                "maxSeconds": 9999,
                "frames": 9999,
                "dtype": "F16",
            },
        }
    )
    block = spec["refmod"]
    assert block["outName"] == "hero"
    assert len(block["concept"]) == 64
    assert len(block["description"]) == 1000
    assert block["retention"] == 0.65
    assert block["frames"] == 2001
    assert block["maxSeconds"] == 601
    assert block["dtype"] == "f16"


def test_prepare_refmod_keeps_invalid_dtype_for_validation() -> None:
    spec, _issues = prepare_spec({"mode": "refmod", "refmod": {"dtype": "int2"}})
    assert spec["refmod"]["dtype"] == "int2"


def test_latent_upscale_defaults_to_disabled() -> None:
    spec = default_spec("t2v")
    assert spec["latentUpscale"] == {
        "enabled": False,
        "model": "",
        "stage1Steps": 0,
        "scale": 2.0,
        "targetWidth": 0,
        "targetHeight": 0,
        "splitSigma": None,
    }


def test_latent_upscale_normalizes_steps_scale_and_target() -> None:
    spec, _issues = prepare_spec(
        {
            "mode": "t2v",
            "sampling": {"steps": 8},
            "latentUpscale": {
                "enabled": True,
                "model": " minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors ",
                "stage1Steps": 99,
                "scale": 99,
                "targetWidth": 1921,
                "targetHeight": 1089,
                "splitSigma": 1.5,
            },
        }
    )
    latent = spec["latentUpscale"]
    assert latent["enabled"] is True
    assert latent["model"] == "minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors"
    assert latent["stage1Steps"] == 7  # clamped to steps - 1
    assert latent["scale"] == 2.0  # out-of-range resets to the default
    assert (latent["targetWidth"], latent["targetHeight"]) == (1920, 1088)
    assert latent["splitSigma"] is None  # (0, 1) only


def test_latent_upscale_split_sigma_accepts_in_range_and_survives_huge_int() -> None:
    spec, _ = prepare_spec({"mode": "t2v", "latentUpscale": {"splitSigma": 0.25}})
    assert spec["latentUpscale"]["splitSigma"] == 0.25

    spec, _ = prepare_spec({"mode": "t2v", "latentUpscale": {"splitSigma": 10**400}})
    assert spec["latentUpscale"]["splitSigma"] is None


def test_inpaint_defaults_are_full_shape() -> None:
    spec = default_spec("inpaint")
    assert spec["inpaint"] == {
        "canvas": "",
        "mask": "",
        "invert": False,
        "grow": 0,
        "feather": 0,
        "denoise": 1.0,
        "diffDiffusion": "auto",
        "facefix": False,
        "followCanvas": True,
    }
    assert spec["sampling"]["sampler"] == "euler"
    assert spec["sampling"]["steps"] == 25
    assert spec["audio"] == {"mode": "none", "path": ""}


def test_inpaint_normalizes_types_and_clamps() -> None:
    spec, _ = prepare_spec(
        {
            "mode": "inpaint",
            "inpaint": {
                "canvas": " c.mp4 ",
                "mask": "m.png",
                "invert": 1,
                "grow": 10**6,
                "feather": "bad",
                "denoise": 5,
                "diffDiffusion": "weird",
                "facefix": "yes",
                "followCanvas": False,
            },
        }
    )
    assert spec["inpaint"] == {
        "canvas": "c.mp4",
        "mask": "m.png",
        "invert": False,
        "grow": 4096,
        "feather": 0,
        "denoise": 1.0,
        "diffDiffusion": "auto",
        "facefix": False,
        "followCanvas": False,
    }


def test_inpaint_image_canvas_forces_single_frame() -> None:
    still, _ = prepare_spec(
        {"mode": "inpaint", "inpaint": {"canvas": "C:/still.png"}, "output": {"frames": 73}}
    )
    assert still["inpaint"]["followCanvas"] is True
    assert still["output"]["frames"] == 1

    clip, _ = prepare_spec({"mode": "inpaint", "inpaint": {"canvas": "C:/clip.mp4"}})
    assert clip["output"]["frames"] == 73


def test_non_inpaint_mode_keeps_inpaint_passthrough() -> None:
    spec, _ = prepare_spec({"mode": "t2v", "inpaint": {"grow": 10**5000}})
    assert spec["inpaint"]["grow"] == 2**53 - 1


def test_inpaint_image_canvas_drops_duration_and_sets_one_frame() -> None:
    spec, _ = prepare_spec(
        {"mode": "inpaint", "inpaint": {"canvas": "a.png"}, "output": {"durationS": 3}}
    )
    assert spec["output"]["frames"] == 1
    assert "durationS" not in spec["output"]


def test_inpaint_image_canvas_without_follow_still_forces_single_frame() -> None:
    # tela 0.5.22: "canvas has 1 frames, 73 needed" — an image canvas is a
    # single frame whether or not it follows the canvas geometry.
    spec, issues = prepare_spec(
        {
            "mode": "inpaint",
            "inpaint": {"canvas": "a.png", "followCanvas": False},
            "output": {"frames": 73, "durationS": 3},
        }
    )
    assert spec["inpaint"]["followCanvas"] is False
    assert spec["output"]["frames"] == 1
    assert "durationS" not in spec["output"]
    assert all(issue["code"] != "V03_FRAMES_GRID" for issue in issues)


def test_inpaint_clamp_directions_and_case_insensitive_enum() -> None:
    spec, _ = prepare_spec(
        {
            "mode": "inpaint",
            "inpaint": {"denoise": -5, "grow": -3, "diffDiffusion": "ON"},
        }
    )
    assert spec["inpaint"]["denoise"] == 0.01
    assert spec["inpaint"]["grow"] == 0
    assert spec["inpaint"]["diffDiffusion"] == "on"


def test_inpaint_image_canvas_does_not_emit_frames_grid_notice() -> None:
    spec, issues = prepare_spec(
        {"mode": "inpaint", "inpaint": {"canvas": "a.png"}, "output": {"frames": 100}}
    )
    assert spec["output"]["frames"] == 1
    assert all(issue["code"] != "V03_FRAMES_GRID" for issue in issues)


def test_non_inpaint_mode_tolerates_null_and_list_inpaint() -> None:
    for raw in (None, []):
        spec, _ = prepare_spec({"mode": "t2v", "inpaint": raw})
        assert spec["inpaint"] == {}


def test_default_spec_ideogram_is_single_frame_png() -> None:
    spec = default_spec("ideogram")
    assert spec["ideogram"] == {"snapback": "auto", "followRefSize": True}
    out = spec["output"]
    assert out["frames"] == 1
    assert "durationS" not in out
    assert out["format"] == "png"
    assert (out["width"], out["height"]) == (1024, 1024)
    assert spec["sampling"]["sampler"] == "euler"
    assert spec["sampling"]["steps"] == 12
    assert spec["sampling"]["cfg"] == 1.0
    assert spec["sampling"]["shift"] == ""
    assert spec["sampling"]["knots"] == ""
    assert spec["quant"] == {"dit": "int8", "text": "int8"}
    assert spec["audio"] == {"mode": "none", "path": ""}
    assert spec["model"]["preset"] == ""
    assert spec["model"]["imageVae"] == ""
    assert mode_inputs("ideogram") == ["refs"]
    assert "ideogram" in MODE_IDS
    assert MODE_IDS.index("ideogram") == MODE_IDS.index("image-4-8mp") + 1
    assert "ideogram" not in IMAGE_MODES
    assert "ideogram" not in VIDEO_MODES


def test_prepare_ideogram_forces_image_only_fields() -> None:
    spec, _issues = prepare_spec(
        {
            "mode": "ideogram",
            "output": {
                "frames": 73,
                "durationS": 5,
                "format": "mp4",
                "aspect": "1:1",
                "megapixels": 1.048576,
            },
            "audio": {"mode": "generate"},
            "model": {
                "checkpoint": "ideogram_4.6_int8_convrot.safetensors",
                "preset": "default.txt",
                "imageVae": "auto",
                "dwdAdapter": "d.safetensors",
            },
            "sampling": {"sampler": "euler", "steps": 12, "cfg": 1.0},
            "ideogram": {"snapback": "bogus", "followRefSize": False},
        }
    )
    assert spec["output"]["frames"] == 1
    assert "durationS" not in spec["output"]
    assert spec["output"]["format"] == "png"
    assert (spec["output"]["width"], spec["output"]["height"]) == (1024, 1024)
    assert spec["audio"]["mode"] == "none"
    assert spec["model"]["preset"] == ""
    assert spec["model"]["imageVae"] == ""
    assert spec["model"]["dwdAdapter"] == ""
    assert spec["ideogram"] == {"snapback": "auto", "followRefSize": False}


def test_prepare_ideogram_leaves_sampling_untouched() -> None:
    prepared, _ = prepare_spec(
        {"mode": "ideogram", "sampling": {"shift": "3/3", "knots": "1,2"}}
    )
    assert prepared["sampling"]["shift"] == "3/3"
    assert prepared["sampling"]["knots"] == "1,2"


@pytest.mark.parametrize(
    ("engine_version", "expected"),
    [
        ("0.5.22", 100),
        (None, 100),
        ("", 100),
        ("0.6", 100),
        ("not-a-version", 100),
        (" 0.6.1", 64),
        ("0.6.1", 64),
        ("0.6.10", 64),
        ("0.7.0", 64),
        ("v0.6.1", 64),
    ],
)
def test_storyboard_max_shots_follows_the_engine_version(
    engine_version: str | None, expected: int
) -> None:
    assert storyboard_max_shots(engine_version) == expected
