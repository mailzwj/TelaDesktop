from __future__ import annotations

from pathlib import Path

from app.command import (
    build_args,
    build_refmod_args,
    build_spec_args,
    default_output_path,
    format_command_line,
    format_latent_upscaler,
    format_lora,
    format_mask,
    format_extend,
    format_ref,
    format_refmod,
    preview_command,
)
from app.spec import default_spec, prepare_spec


def test_ref2va_golden_argv() -> None:
    spec, _ = prepare_spec(
        {
            "mode": "ref2va-swap",
            "model": {
                "checkpoint": "minimax_h3_ref2va_int4.safetensors",
                "loras": [{"path": "swap.safetensors", "strength": 0.9, "mode": "branch"}],
            },
            "refs": [
                {"kind": "image", "path": "D:/assets/dama.png", "sizeExpr": "0.92mp"},
                {"kind": "video", "path": "D:/assets/crush.mp4", "sizeExpr": "0.28mp"},
                {"kind": "audio", "path": "D:/assets/crush.wav"},
            ],
            "prompt": {"text": "subject_definitions: x"},
            "sampling": {"sampler": "lcm", "steps": 6, "cfg": 1.0, "shift": "12/3"},
            "output": {
                "dir": "D:/out",
                "name": "dama_crush_s42.mp4",
                "size": "0.92mp",
                "frames": 73,
                "seed": 42,
            },
            "audio": {"mode": "forced"},
            "quant": {"dit": "w4a8"},
        }
    )
    args = build_args(
        spec,
        prompt_path="D:/jobs/1/assets/prompt.txt",
        output_path="D:/out/dama_crush_s42.mp4",
    )
    assert args == [
        "render",
        "--checkpoint",
        "minimax_h3_ref2va_int4.safetensors",
        "--lora",
        "swap.safetensors:0.9:branch",
        "--ref",
        "D:/assets/dama.png:0.92mp",
        "--ref",
        "D:/assets/crush.mp4",
        "--ref",
        "D:/assets/crush.wav",
        "--prompt",
        "@D:/jobs/1/assets/prompt.txt",
        "--sampler",
        "lcm",
        "--steps",
        "6",
        "--cfg",
        "1",
        "--shift",
        "12/3",
        "--quant",
        "dit=w4a8",
        "--audio",
        "forced",
        "--size",
        "0.92mp",
        "--frames",
        "73",
        "--seed",
        "42",
        "--crf",
        "16",
        "--pix-fmt",
        "yuv420p",
        "--name",
        "dama_crush_s42.mp4",
        "-o",
        "D:/out/dama_crush_s42.mp4",
    ]


def test_image_mode_uses_single_frame() -> None:
    spec, _ = prepare_spec(
        {
            "mode": "image-16mp",
            "model": {"checkpoint": "image_int4.safetensors"},
            "prompt": {"text": "a cat"},
            "output": {"dir": "D:/out", "name": "cat.png"},
        }
    )
    args = build_args(spec, prompt_path="p.txt", output_path="D:/out/cat.png")
    assert args[args.index("--frames") + 1] == "1"
    assert args[-2:] == ["-o", "D:/out/cat.png"]


def test_format_lora_default_strength_is_omitted() -> None:
    assert format_lora({"path": "a.safetensors", "strength": 1.0}) == "a.safetensors"


def test_format_lora_mode_forces_strength() -> None:
    assert format_lora({"path": "a.safetensors", "mode": "fold"}) == "a.safetensors:1:fold"


def test_format_lora_none() -> None:
    assert format_lora({"path": "none"}) == "none"


def test_format_mask_order_is_fixed() -> None:
    assert (
        format_mask({"mask": "m.png", "invert": True, "grow": 8, "feather": 12})
        == "m.png:invert:grow=8:feather=12"
    )


def test_format_mask_omits_invalid_modifiers() -> None:
    assert format_mask({"mask": "m.png", "grow": "abc", "feather": "x"}) == "m.png"


def test_format_mask_keeps_valid_modifier_next_to_invalid() -> None:
    assert format_mask({"mask": "m.png", "grow": 8, "feather": "x"}) == "m.png:grow=8"


def test_malformed_mask_survives_end_to_end() -> None:
    spec, _ = prepare_spec(
        {
            "mode": "inpaint",
            "inpaint": {"canvas": "c.png", "mask": "m.png", "grow": "abc"},
        }
    )
    args = build_args(spec, prompt_path="p")
    assert args[args.index("--mask") + 1] == "m.png"


def test_guidance_slg_and_dials_are_serialized() -> None:
    spec, _ = prepare_spec(
        {
            "mode": "t2v",
            "sampling": {"guidance": "zero-star,tcfg,norm=1.0", "slg": "7..9:scale=3.0"},
            "dials": [
                {"ref": "smile", "strength": 1.5},
                {"ref": "D:/dials/pose.safetensors", "hold": True},
            ],
        }
    )
    args = build_spec_args(spec, prompt_path="D:/job/prompt.txt")
    assert args[args.index("--guidance") + 1] == "zero-star,tcfg,norm=1.0"
    assert args[args.index("--slg") + 1] == "7..9:scale=3.0"
    assert [args[index + 1] for index, item in enumerate(args) if item == "--dial"] == [
        "smile:1.5",
        "D:/dials/pose.safetensors:1:hold",
    ]


def test_replay_argv_is_only_from_and_output() -> None:
    spec, _ = prepare_spec(
        {
            "mode": "replay",
            "replay": {"from": "D:/out/source.mp4"},
            "output": {"dir": "D:/out", "name": "copy.mp4", "metadata": "none"},
        }
    )

    args = build_spec_args(spec, prompt_path=None, output_path="D:/out/copy.mp4")

    assert args == ["render", "--from", "D:/out/source.mp4", "-o", "D:/out/copy.mp4"]


def test_metadata_none_is_explicit_but_embed_is_omitted() -> None:
    spec, _ = prepare_spec({"mode": "t2v", "output": {"metadata": "none"}})
    args = build_spec_args(spec, prompt_path="D:/job/prompt.txt", output_path="D:/out/a.mp4")
    assert args[args.index("--metadata") + 1] == "none"

    embed, _ = prepare_spec({"mode": "t2v", "output": {"metadata": "embed"}})
    args = build_spec_args(embed, prompt_path="D:/job/prompt.txt", output_path="D:/out/a.mp4")
    assert "--metadata" not in args


def test_format_extend_locked_and_soft_modifiers() -> None:
    assert format_extend({"path": "intro.mp4", "frames": 39}) == "intro.mp4:39"
    assert format_extend({"path": "intro.mp4", "frames": 39, "at": -1, "noAudio": True, "soft": True}) == (
        "intro.mp4:39:at=-1:no-audio:soft"
    )
    assert format_extend({"path": "intro.mp4"}) == "intro.mp4"


def test_extend_argv_and_follow_source() -> None:
    spec, _ = prepare_spec(
        {
            "mode": "t2v",
            "extend": [{"path": "D:/clips/intro.mp4", "frames": 39}],
            "extendFollowSource": True,
        }
    )
    args = build_args(spec, prompt_path="D:/job/prompt.txt", output_path="D:/out/next.mp4")
    assert args[args.index("--extend") + 1] == "D:/clips/intro.mp4:39"
    assert "--width" not in args and "--height" not in args and "--size" not in args
    assert "--frames" in args


def test_dub_defaults_to_25_steps_and_serializes_lora() -> None:
    default = default_spec("dub")
    assert default["sampling"]["steps"] == 25
    assert default["audio"]["mode"] == "generate"

    spec, _ = prepare_spec(
        {
            "mode": "dub",
            "dub": {"source": "D:/clips/source.mp4"},
            "model": {
                "checkpoint": "h3.safetensors",
                "loras": [{"path": "D:/loras/voice.safetensors", "strength": 0.8, "mode": "fold"}],
            },
            "prompt": {"text": "rain"},
        }
    )
    args = build_args(spec, prompt_path="D:/job/prompt.txt", output_path="D:/out/dub.mp4")
    assert args[args.index("--lora") + 1] == "D:/loras/voice.safetensors:0.8:fold"
    assert args[args.index("--steps") + 1] == "25"


def test_dub_argv_omits_geometry_and_frames() -> None:
    spec, _ = prepare_spec(
        {
            "mode": "dub",
            "dub": {"source": "D:/clips/source.mp4"},
            "model": {"checkpoint": "h3.safetensors"},
            "prompt": {"text": "rain on a tin roof"},
            "output": {"format": "wav", "dir": "D:/out", "name": "dub.wav"},
            "audio": {"mode": "generate"},
        }
    )
    args = build_args(spec, prompt_path="D:/job/prompt.txt", output_path="D:/out/dub.wav")
    assert args[args.index("--dub") + 1] == "D:/clips/source.mp4"
    assert "--frames" not in args
    assert "--width" not in args and "--height" not in args and "--size" not in args
    assert args[args.index("--audio") + 1] == "generate"
    assert args[-2:] == ["-o", "D:/out/dub.wav"]


def test_format_ref_prompt_only_modifier() -> None:
    assert format_ref({"kind": "image", "path": "a.png", "promptOnly": True}) == "a.png:prompt"
    assert (
        format_ref({"kind": "image", "path": "a.png", "sizeExpr": "0.92mp", "promptOnly": True})
        == "a.png:0.92mp:prompt"
    )
    assert format_ref({"kind": "image", "path": "a.png", "sizeExpr": "0.92mp"}) == "a.png:0.92mp"


def test_format_ref_size_suffix_only_for_images() -> None:
    # tela rejects :match / :max on video and audio refs.
    assert format_ref({"kind": "video", "path": "v.mp4", "sizeExpr": "max"}) == "v.mp4"
    assert format_ref({"kind": "audio", "path": "a.wav", "sizeExpr": "0.92mp"}) == "a.wav"
    assert (
        format_ref({"kind": "video", "path": "v.mp4", "sizeExpr": "max", "promptOnly": True})
        == "v.mp4:prompt"
    )



def test_format_refmod_invalid_copies_falls_back() -> None:
    assert format_refmod({"ref": "a.png", "strength": 0.8, "copies": "abc"}) == "a.png:0.8"


def test_format_lora_invalid_strength_is_omitted() -> None:
    assert format_lora({"path": "a.safetensors", "strength": "abc"}) == "a.safetensors"


def test_format_lora_invalid_strength_with_mode_uses_default() -> None:
    assert (
        format_lora({"path": "a.safetensors", "strength": "abc", "mode": "branch"})
        == "a.safetensors:1:branch"
    )


def test_preview_uses_job_placeholder() -> None:
    spec, _ = prepare_spec(
        {
            "mode": "ref2va-swap",
            "model": {"checkpoint": "x.safetensors"},
            "prompt": {"text": "hi"},
        }
    )
    preview = preview_command(spec, engine_exe="tela.exe")
    assert preview["argv"][0] == "tela.exe"
    assert "@<jobDir>/assets/prompt.txt" in preview["argv"]
    assert "--prompt" in preview["ps1"]


def test_command_line_quotes_spaces() -> None:
    assert format_command_line(["tela.exe", "--name", "a b.mp4"]) == 'tela.exe --name "a b.mp4"'


def test_default_output_path_uses_name_template(tmp_path) -> None:
    from app.command import default_output_path

    spec = {
        "mode": "i2v",
        "output": {
            "dir": str(tmp_path),
            "seed": 42,
            "frames": 73,
            "nameTemplate": "{mode}_{seed}_s{steps}",
        },
        "sampling": {"steps": 25},
    }
    assert default_output_path(spec) == str(tmp_path / "i2v_42_s25.mp4")


def test_default_output_path_explicit_name_wins_over_template(tmp_path) -> None:
    from app.command import default_output_path

    spec = {
        "mode": "i2v",
        "output": {"dir": str(tmp_path), "seed": 1, "name": "custom", "nameTemplate": "{seed}"},
    }
    # Name wins over the template. The suffix follows the brief's own rule
    # (``frames`` defaults to 1 => ``.png``); the brief's "custom.mp4" assumed
    # video while supplying no frames.
    assert default_output_path(spec) == str(tmp_path / "custom.png")


def test_default_output_path_explicit_name_wins_for_video(tmp_path) -> None:
    from app.command import default_output_path

    spec = {
        "mode": "i2v",
        "output": {
            "dir": str(tmp_path),
            "seed": 1,
            "frames": 73,
            "name": "custom",
            "nameTemplate": "{seed}",
        },
    }
    assert default_output_path(spec) == str(tmp_path / "custom.mp4")


def test_default_output_path_returns_none_for_unsafe_template(tmp_path) -> None:
    from app.command import default_output_path

    spec = {"mode": "i2v", "output": {"dir": str(tmp_path), "nameTemplate": "../escape"}}
    assert default_output_path(spec) is None


def test_size_token_uses_resolved_dimensions(tmp_path) -> None:
    # prepare_spec drops output.size once width/height are known, so {size} has
    # to fall back to WxH or the file name keeps an empty segment.
    from app.command import default_output_path

    spec = {
        "mode": "i2v",
        "output": {"dir": str(tmp_path), "seed": 3, "frames": 73, "width": 544, "height": 960, "nameTemplate": "{mode}_{size}_{seed}"},
    }
    assert default_output_path(spec) == str(tmp_path / "i2v_544x960_3.mp4")


def test_storyboard_argv_drops_prompt_and_adds_shots() -> None:
    from app.command import build_storyboard_args

    spec, _ = prepare_spec(
        {
            "mode": "storyboard",
            "model": {"checkpoint": "minimax_h3_ref2va_int4.safetensors"},
            "output": {"dir": "D:/out", "frames": 73, "seed": 7},
            "audio": {"mode": "generate"},
            "quant": {"dit": "w4a8"},
        }
    )
    args = build_storyboard_args(
        spec,
        storyboard_path="D:/jobs/1/assets/storyboard.json",
        output_path="D:/out/story.mp4",
    )
    assert args[0] == "render"
    assert "--prompt" not in args
    assert "--prompt-neg" not in args
    assert args[args.index("--audio") + 1] == "generate"
    assert args[args.index("--shots") + 1] == "@D:/jobs/1/assets/storyboard.json"
    assert args[-2:] == ["-o", "D:/out/story.mp4"]


def test_storyboard_argv_carries_optional_global_refs() -> None:
    """Global refs are argv-level: ``--ref`` next to ``--shots``, never a prompt."""
    from app.command import build_storyboard_args

    spec, _ = prepare_spec(
        {
            "mode": "storyboard",
            "model": {"checkpoint": "minimax_h3_ref2va_int4.safetensors"},
            "refs": [
                {"kind": "image", "path": "D:/refs/dama.png", "sizeExpr": "0.92mp"},
                {"kind": "video", "path": "D:/refs/room.mp4"},
            ],
            "output": {"dir": "D:/out", "frames": 73, "seed": 7},
            "storyboard": {"shots": [{"prompt": "The woman from <Picture 1> walks in."}]},
        }
    )
    args = build_storyboard_args(
        spec,
        storyboard_path="D:/jobs/1/assets/storyboard.json",
        output_path="D:/out/story.mp4",
    )
    refs = [args[index + 1] for index, item in enumerate(args) if item == "--ref"]
    assert refs == ["D:/refs/dama.png:0.92mp", "D:/refs/room.mp4"]
    assert args.index("--ref") < args.index("--shots")
    assert "--prompt" not in args
    assert "--prompt-neg" not in args


def test_build_spec_args_ignores_a_stale_file_path_for_inline_storyboards() -> None:
    from app.command import build_spec_args

    spec, _ = prepare_spec(
        {
            "mode": "storyboard",
            "output": {"frames": 73},
            "storyboard": {"source": "inline", "filePath": "D:/saved/old.json", "shots": [{"prompt": "a"}]},
        }
    )
    args = build_spec_args(spec, prompt_path="P")
    assert "--shots" not in args
    assert "--prompt" not in args


def test_build_spec_args_uses_a_file_storyboards_saved_path() -> None:
    from app.command import build_spec_args

    spec, _ = prepare_spec(
        {
            "mode": "storyboard",
            "output": {"frames": 73},
            "storyboard": {"source": "file", "filePath": "D:/saved/board.json", "shots": [{"prompt": "a"}]},
        }
    )
    args = build_spec_args(spec, prompt_path="P")
    assert args[args.index("--shots") + 1] == "@D:/saved/board.json"
    assert "--prompt" not in args


def test_build_args_without_prompt_path_skips_prompt_flags() -> None:
    spec, _ = prepare_spec({"mode": "t2v", "prompt": {"text": "x", "negative": "y"}})
    args = build_args(spec, prompt_path=None, negative_path="n.txt")
    assert "--prompt" not in args
    assert "--prompt-neg" not in args


def test_storyboard_payload_keeps_only_engine_fields() -> None:
    from app.command import storyboard_payload

    shots, issues = storyboard_payload(
        [
            {"prompt": "p1", "frames": 22, "seed": 3, "prev": True, "notes": "x"},
            {"prompt": "p2", "seconds": 2.5, "prompt_neg": "bad"},
        ]
    )
    assert shots == [
        {"prompt": "p1", "frames": 22, "seed": 3},
        {"prompt": "p2", "seconds": 2.5, "prompt_neg": "bad"},
    ]
    dropped = [item for item in issues if item["code"] == "SHOT_FIELD_DROPPED"]
    # One info issue per shot listing every dropped key; shot 2 drops nothing.
    assert len(dropped) == 1
    assert dropped[0]["message"].startswith("第 1 镜")
    assert "prev" in dropped[0]["message"]
    assert "notes" in dropped[0]["message"]


def test_storyboard_payload_v0522_disables_chain_by_default() -> None:
    """0.5.22 defaults chain to true; an old board must stay independent."""
    from app.command import storyboard_payload

    shots, issues = storyboard_payload(
        [{"prompt": "a"}, {"prompt": "b"}], engine_version="0.5.22"
    )

    assert shots == [{"prompt": "a"}, {"prompt": "b", "chain": False}]
    assert not [item for item in issues if item["code"] == "SHOT_FIELD_DROPPED"]


def test_storyboard_payload_v0522_carries_chain_refs_refmods_and_cfg() -> None:
    from app.command import storyboard_payload

    shots, issues = storyboard_payload(
        [
            {
                "prompt": "a",
                "refs": [{"kind": "image", "path": "a.png", "sizeExpr": "0.92mp"}],
                "refmods": [{"ref": "hero", "strength": 0.8, "copies": 2}],
                "cfg": 3.5,
            },
            {"prompt": "b", "chain": True, "firstFrame": "prev"},
        ],
        engine_version="0.5.22",
    )

    assert shots[0]["ref"] == ["a.png:0.92mp"]
    assert shots[0]["refmod"] == ["hero:0.8:2"]
    assert shots[0]["cfg"] == 3.5
    # ``chain`` wins over first_frame; emitting both is ambiguous.
    assert shots[1] == {"prompt": "b", "chain": True}
    assert not issues


def test_storyboard_payload_old_engine_drops_v0522_fields() -> None:
    from app.command import storyboard_payload

    shots, issues = storyboard_payload(
        [{"prompt": "a"}, {"prompt": "b", "chain": True, "refs": ["a.png"]}],
        engine_version="0.5.18",
    )

    assert shots == [{"prompt": "a"}, {"prompt": "b"}]
    dropped = [item for item in issues if item["code"] == "SHOT_FIELD_DROPPED"]
    assert dropped and "chain" in dropped[0]["message"]
    assert "refs" in dropped[0]["message"]


def test_normalize_shots_keeps_v0522_fields_for_storage() -> None:
    from app.command import normalize_shots

    shots, _issues = normalize_shots(
        [{"prompt": "a", "chain": True, "firstFrame": "prev", "refs": [{"kind": "video", "path": "v.mp4"}]}]
    )

    assert shots[0]["chain"] is True
    assert shots[0]["firstFrame"] == "prev"
    assert shots[0]["refs"] == [{"kind": "video", "path": "v.mp4"}]


def test_storyboard_payload_prefers_frames_over_seconds() -> None:
    from app.command import storyboard_payload

    shots, issues = storyboard_payload([{"prompt": "p", "frames": 39, "seconds": 3.0}])
    assert shots == [{"prompt": "p", "frames": 39}]
    assert any(item["code"] == "SHOT_FRAMES_AND_SECONDS" for item in issues)


def test_storyboard_payload_rejects_blank_prompt_and_bad_frames() -> None:
    from app.command import storyboard_payload

    shots, issues = storyboard_payload(
        [
            {"prompt": "   "},
            {"prompt": "p", "frames": 10},
            {"prompt": "p", "seconds": 0},
            "not-an-object",
        ]
    )
    # Blank prompt is kept verbatim so the user can still see and fix it in the UI.
    assert shots[0] == {"prompt": "   "}
    assert shots[1] == {"prompt": "p"}
    assert shots[2] == {"prompt": "p"}
    codes = {item["code"] for item in issues}
    assert "SHOT_PROMPT_MISSING" in codes
    assert "SHOT_FRAMES_OFF_GRID" in codes
    assert "SHOT_SECONDS_INVALID" in codes


def test_storyboard_payload_reports_absurd_frames_without_raising() -> None:
    """An off-grid frames value past the int-to-str limit must still produce an issue.

    f-string, ``%d`` and ``str`` all raise ``ValueError`` in that range, so the
    message goes through ``_int_text``; otherwise ``prepare_spec`` would 500.
    """
    from app.command import storyboard_payload

    shots, issues = storyboard_payload([{"prompt": "p", "frames": 10**5000}])
    assert shots == [{"prompt": "p"}]
    off_grid = [item for item in issues if item["code"] == "SHOT_FRAMES_OFF_GRID"]
    assert len(off_grid) == 1
    assert "bit int" in off_grid[0]["message"]


def test_storyboard_payload_clamps_seed_and_prompt_length() -> None:
    from app.command import storyboard_payload
    from app.spec import MAX_SEED

    shots, _issues = storyboard_payload(
        [{"prompt": "x" * 9000, "seed": 10**12}, {"prompt": "p", "seed": -5}]
    )
    assert len(shots[0]["prompt"]) == 8000
    assert shots[0]["seed"] == MAX_SEED
    assert shots[1]["seed"] == 0


def test_storyboard_path_wins_over_a_stored_file_path() -> None:
    from app.command import build_storyboard_args

    spec, _ = prepare_spec(
        {
            "mode": "storyboard",
            "output": {"frames": 73},
            "storyboard": {"source": "file", "filePath": "D:/old/story.json", "shots": [{"prompt": "a"}]},
        }
    )
    args = build_storyboard_args(spec, storyboard_path="D:/jobs/1/assets/storyboard.json")
    assert args.count("--shots") == 1
    assert args[args.index("--shots") + 1] == "@D:/jobs/1/assets/storyboard.json"


def test_preview_for_storyboard_uses_shots_not_prompt() -> None:
    # ``source: "file"`` is the state that actually shipped broken: a stored
    # ``filePath`` made the old preview emit ``--shots`` *and* ``--prompt``,
    # which tela rejects outright.
    spec, _ = prepare_spec(
        {
            "mode": "storyboard",
            "output": {"dir": "D:/out", "frames": 73},
            "storyboard": {"source": "file", "filePath": "D:/saved/board.json", "shots": [{"prompt": "a"}]},
        }
    )
    preview = preview_command(spec, job_dir="D:/jobs/1")
    assert "--prompt" not in preview["argv"]
    assert "--prompt-neg" not in preview["argv"]
    assert preview["argv"][preview["argv"].index("--shots") + 1] == "@D:/jobs/1/assets/storyboard.json"
    assert preview["argv"].count("--shots") == 1


def test_preview_for_inline_storyboard_still_shows_a_shots_file() -> None:
    # No saved shots file yet: the preview still names the file the job will
    # write rather than falling back to a prompt render.
    spec, _ = prepare_spec(
        {
            "mode": "storyboard",
            "output": {"dir": "D:/out", "frames": 73},
            "storyboard": {"source": "inline", "filePath": "", "shots": [{"prompt": "a"}]},
        }
    )
    preview = preview_command(spec, job_dir="D:/jobs/1")
    assert "--prompt" not in preview["argv"]
    assert preview["argv"].count("--shots") == 1
    assert preview["argv"][preview["argv"].index("--shots") + 1] == "@D:/jobs/1/assets/storyboard.json"


def test_preview_for_prompt_mode_is_unchanged() -> None:
    spec, _ = prepare_spec({"mode": "t2v", "prompt": {"text": "x"}})
    preview = preview_command(spec, job_dir="D:/jobs/1")
    assert preview["argv"][preview["argv"].index("--prompt") + 1] == "@D:/jobs/1/assets/prompt.txt"


def test_refmod_golden_argv() -> None:
    spec, _ = prepare_spec(
        {
            "mode": "refmod",
            "refs": [
                {"kind": "image", "path": "D:/assets/hero.png", "sizeExpr": "0.25mp"},
                {"kind": "video", "path": "D:/assets/walk.mp4"},
            ],
            "refmod": {
                "outName": "hero",
                "concept": "character",
                "description": "a hero",
                "retention": 0.8,
                "mask": "D:/assets/mask.png",
                "maxSeconds": 4,
                "frames": 9,
                "size": "0.25mp",
                "dtype": "f16",
            },
        }
    )
    argv = build_refmod_args(spec, output_path="D:/models/refmods/hero.safetensors")
    assert argv[:5] == ["refmod", "--ref", "D:/assets/hero.png:0.25mp", "--ref", "D:/assets/walk.mp4"]
    assert argv[argv.index("-o") + 1] == "D:/models/refmods/hero.safetensors"
    assert argv[argv.index("--name") + 1] == "hero"
    assert argv[argv.index("--concept") + 1] == "character"
    assert argv[argv.index("--retention") + 1] == "0.8"
    assert argv[argv.index("--dtype") + 1] == "f16"
    assert "--prompt" not in argv
    assert "--shots" not in argv


def test_build_spec_args_dispatches_refmod_instead_of_render() -> None:
    spec, _ = prepare_spec(
        {
            "mode": "refmod",
            "refs": [{"kind": "image", "path": "D:/assets/hero.png"}],
            "refmod": {"outName": "hero"},
        }
    )
    argv = build_spec_args(spec, prompt_path=None, output_path="D:/models/refmods/hero.safetensors")
    assert argv[0] == "refmod"
    assert argv.count("render") == 0


def test_refmod_defaults_omit_zero_limits() -> None:
    """``0`` is a sentinel for "engine decides", not a flag value.

    tela rejects a present ``--max-seconds=0`` ("must be positive"), and the
    default build spec carries exactly that sentinel. The builder must omit the
    flag instead of forwarding it.
    """
    spec, _ = prepare_spec(
        {
            "mode": "refmod",
            "refs": [{"kind": "image", "path": "D:/assets/hero.png"}],
            "refmod": {"outName": "hero"},
        }
    )
    argv = build_refmod_args(spec, output_path="D:/models/refmods/hero.safetensors")
    assert "--max-seconds" not in argv
    assert "--frames" not in argv
    # Retention is a real 0–1 value, so it stays.
    assert argv[argv.index("--retention") + 1] == "0.8"


def test_refmod_positive_limits_are_emitted() -> None:
    spec, _ = prepare_spec(
        {
            "mode": "refmod",
            "refs": [{"kind": "video", "path": "D:/assets/walk.mp4"}],
            "refmod": {"outName": "walk", "maxSeconds": 4.5, "frames": 9},
        }
    )
    argv = build_refmod_args(spec, output_path="D:/models/refmods/walk.safetensors")
    assert argv[argv.index("--max-seconds") + 1] == "4.5"
    assert argv[argv.index("--frames") + 1] == "9"


def test_preview_for_refmod_names_the_model_target_and_no_prompt() -> None:
    spec, _ = prepare_spec(
        {
            "mode": "refmod",
            "refs": [{"kind": "image", "path": "D:/assets/hero.png"}],
            "refmod": {"outName": "hero", "dtype": "f16"},
        }
    )
    preview = preview_command(spec, models_root="D:/models")
    assert preview["argv"][1] == "refmod"
    assert "--prompt" not in preview["argv"]
    assert preview["outputPath"] == str(Path("D:/models") / "refmods" / "hero.safetensors")
    assert preview["promptPath"] == ""


def test_latent_upscaler_argv_golden() -> None:
    spec, _ = prepare_spec(
        {
            "mode": "t2v",
            "model": {"checkpoint": "h3.safetensors"},
            "prompt": {"text": "a cat"},
            "sampling": {"sampler": "euler", "steps": 8, "cfg": 1.0, "shift": "6/3"},
            "latentUpscale": {
                "enabled": True,
                "model": "up.safetensors",
                "stage1Steps": 6,
                "scale": 2,
            },
        }
    )
    args = build_args(spec, prompt_path="p.txt")
    assert args[args.index("--latent-upscaler") + 1] == "up.safetensors:6+2:x2"


def test_latent_upscaler_argv_uses_explicit_target_size() -> None:
    spec, _ = prepare_spec(
        {
            "mode": "t2v",
            "model": {"checkpoint": "h3.safetensors"},
            "prompt": {"text": "a cat"},
            "sampling": {"sampler": "euler", "steps": 8},
            "latentUpscale": {
                "enabled": True,
                "model": "up.safetensors",
                "stage1Steps": 6,
                "scale": 2,
                "targetWidth": 1920,
                "targetHeight": 1088,
            },
        }
    )
    assert format_latent_upscaler(spec) == "up.safetensors:6+2:size=1920x1088"


def test_latent_upscaler_is_omitted_when_disabled() -> None:
    spec, _ = prepare_spec({"mode": "t2v", "prompt": {"text": "a cat"}})
    args = build_args(spec, prompt_path="p.txt")
    assert "--latent-upscaler" not in args


def test_latent_upscaler_name_template_uses_the_target_size() -> None:
    spec, _ = prepare_spec(
        {
            "mode": "t2v",
            "prompt": {"text": "a cat"},
            "output": {"dir": "D:/out", "nameTemplate": "{size}", "width": 960, "height": 544},
            "latentUpscale": {
                "enabled": True,
                "model": "up.safetensors",
                "stage1Steps": 6,
                "scale": 2,
            },
        }
    )
    assert default_output_path(spec) == "D:\\out\\1920x1088.mp4"


def test_latent_upscaler_name_template_reads_a_legacy_size_expression() -> None:
    """``{size}`` names the finished file, so the upscale target wins.

    A legacy spec can carry only ``output.size`` (``960x544``) and no
    width/height; the base size still has to be parsed out of that expression so
    the name reflects the 2x result instead of the pre-upscale size.
    """
    spec, _ = prepare_spec(
        {
            "mode": "t2v",
            "prompt": {"text": "a cat"},
            "output": {"dir": "D:/out", "nameTemplate": "{size}", "size": "960x544"},
            "latentUpscale": {
                "enabled": True,
                "model": "up.safetensors",
                "stage1Steps": 6,
                "scale": 2,
            },
        }
    )
    assert default_output_path(spec) == "D:\\out\\1920x1088.mp4"


def test_latent_upscaler_tolerates_a_non_numeric_scale() -> None:
    spec = {
        "sampling": {"steps": 8},
        "latentUpscale": {
            "enabled": True,
            "model": "up.safetensors",
            "stage1Steps": 6,
            "scale": "abc",
        },
    }
    assert format_latent_upscaler(spec) == "up.safetensors:6+2:x2"


def test_latent_upscaler_drops_an_out_of_range_split_sigma() -> None:
    spec = {
        "sampling": {"steps": 8},
        "latentUpscale": {
            "enabled": True,
            "model": "up.safetensors",
            "stage1Steps": 6,
            "scale": 2,
            "splitSigma": 5,
        },
    }
    assert format_latent_upscaler(spec) == "up.safetensors:6+2:x2"


def _inpaint(**inpaint):
    raw = {
        "mode": "inpaint",
        "model": {"checkpoint": "dit.safetensors"},
        "prompt": {"text": "fix the face"},
        "inpaint": {"canvas": "C:/clip.mp4", "mask": "C:/mask.png", **inpaint},
    }
    spec, _ = prepare_spec(raw)
    return spec


def test_inpaint_video_canvas_follows_source() -> None:
    spec = _inpaint(
        invert=True, grow=8, feather=12, denoise=0.65,
        diffDiffusion="on", facefix=True, followCanvas=True,
    )
    spec["audio"] = {"mode": "file", "path": "C:/clip.mp4"}
    args = build_args(spec, prompt_path="p.txt")
    for flag in ("--size", "--width", "--height", "--frames"):
        assert flag not in args, (flag, args)
    assert args[args.index("--canvas") + 1] == "C:/clip.mp4"
    assert args[args.index("--mask") + 1] == "C:/mask.png:invert:grow=8:feather=12"
    assert args[args.index("--denoise") + 1] == "0.65"
    assert args[args.index("--diff-diffusion") + 1] == "on"
    assert "--facefix" in args
    assert args[args.index("--audio") + 1] == "C:/clip.mp4"


def test_inpaint_image_canvas_emits_single_frame() -> None:
    spec, _ = prepare_spec(
        {"mode": "inpaint", "inpaint": {"canvas": "C:/still.png"}, "output": {"frames": 73}}
    )
    args = build_args(spec, prompt_path="p.txt")
    assert args[args.index("--frames") + 1] == "1"
    for flag in ("--size", "--width", "--height"):
        assert flag not in args


def test_inpaint_without_follow_canvas_keeps_explicit_geometry() -> None:
    spec, _ = prepare_spec(
        {
            "mode": "inpaint",
            "inpaint": {"canvas": "C:/clip.mp4", "followCanvas": False},
            "output": {"width": 320, "height": 256, "frames": 73},
        }
    )
    args = build_args(spec, prompt_path="p.txt")
    assert args[args.index("--width") + 1] == "320"
    assert args[args.index("--height") + 1] == "256"
    assert args[args.index("--frames") + 1] == "73"


def test_inpaint_default_flags_are_omitted() -> None:
    spec = _inpaint()
    args = build_args(spec, prompt_path="p.txt")
    for flag in ("--denoise", "--diff-diffusion", "--facefix"):
        assert flag not in args


def test_inpaint_follow_canvas_needs_canvas_and_mode() -> None:
    t2v, _ = prepare_spec(
        {
            "mode": "t2v",
            "inpaint": {"canvas": "C:/clip.mp4", "followCanvas": True},
            "output": {"width": 320, "height": 256, "frames": 73},
        }
    )
    args = build_args(t2v, prompt_path="p.txt")
    assert args[args.index("--frames") + 1] == "73"
    assert args[args.index("--width") + 1] == "320"


def test_default_output_path_uses_canvas_kind() -> None:
    still, _ = prepare_spec(
        {"mode": "inpaint", "inpaint": {"canvas": "C:/still.png"}, "output": {"dir": "D:/out"}}
    )
    clip, _ = prepare_spec(
        {"mode": "inpaint", "inpaint": {"canvas": "C:/clip.mp4"}, "output": {"dir": "D:/out"}}
    )
    assert default_output_path(still).lower().endswith(".png")
    assert default_output_path(clip).lower().endswith(".mp4")


def _ideogram_spec(**raw):
    base = {
        "mode": "ideogram",
        "model": {"checkpoint": "ideogram_4.6_int8_convrot.safetensors"},
        "prompt": {"text": "A red ball on a wooden table"},
        "sampling": {"sampler": "euler", "steps": 12, "cfg": 1.0},
        "quant": {"dit": "int8", "text": "int8"},
        "output": {
            "dir": "D:/out",
            "name": "poster.png",
            "seed": 42,
            "aspect": "1:1",
            "megapixels": 1.048576,
        },
    }
    base.update(raw)
    spec, _issues = prepare_spec(base)
    return spec


def test_ideogram_t2i_golden_argv() -> None:
    spec = _ideogram_spec()
    args = build_args(
        spec,
        prompt_path="D:/jobs/1/assets/prompt.txt",
        output_path="D:/out/poster.png",
    )
    assert args == [
        "render",
        "--checkpoint",
        "ideogram_4.6_int8_convrot.safetensors",
        "--width",
        "1024",
        "--height",
        "1024",
        "--prompt",
        "@D:/jobs/1/assets/prompt.txt",
        "--steps",
        "12",
        "--sampler",
        "euler",
        "--cfg",
        "1",
        "--quant",
        "dit=int8",
        "--quant",
        "text=int8",
        "--seed",
        "42",
        "--name",
        "poster.png",
        "-o",
        "D:/out/poster.png",
    ]


def test_ideogram_snapback_auto_follows_reference_count() -> None:
    one = _ideogram_spec(refs=[{"kind": "image", "path": "D:/refs/a.png"}])
    args = build_args(one, prompt_path="p.txt", output_path="o.png")
    assert "--snapback" not in args
    assert "--width" not in args and "--height" not in args
    assert args[args.index("--ref") + 1] == "D:/refs/a.png"

    for count in (2, 3):
        refs = [{"kind": "image", "path": f"D:/refs/{i}.png"} for i in range(count)]
        spec = _ideogram_spec(refs=refs)
        args = build_args(spec, prompt_path="p.txt", output_path="o.png")
        assert args[args.index("--snapback") + 1] == "off"


def test_ideogram_explicit_snapback_and_geometry() -> None:
    spec = _ideogram_spec(
        refs=[{"kind": "image", "path": "D:/refs/a.png"}],
        ideogram={"snapback": "on", "followRefSize": False},
    )
    args = build_args(spec, prompt_path="p.txt", output_path="o.png")
    assert args[args.index("--snapback") + 1] == "on"
    assert args[args.index("--width") + 1] == "1024"
    assert args[args.index("--height") + 1] == "1024"


def test_ideogram_never_emits_h3_only_flags() -> None:
    spec = _ideogram_spec(
        model={
            "checkpoint": "ideogram_4.6_int8_convrot.safetensors",
            "loras": [{"path": "D:/loras/style.safetensors", "strength": 0.8, "mode": "fold"}],
        },
        refs=[
            {"kind": "image", "path": "D:/refs/a.png"},
            {"kind": "video", "path": "D:/refs/guide.mp4"},
        ],
        firstFrame="D:/frames/first.png",
        lastFrame="D:/frames/last.png",
        extend=[{"path": "D:/x.mp4", "frames": 39, "at": -1, "noAudio": False, "soft": False}],
        latentUpscale={
            "enabled": True,
            "model": "up.safetensors",
            "stage1Steps": 6,
            "scale": 2,
            "targetWidth": 1920,
            "targetHeight": 1088,
        },
        sampling={
            "sampler": "euler",
            "steps": 12,
            "cfg": 1.0,
            "shift": "12/3",
            "knots": "1,2",
            "guidance": "2.5",
            "slg": "1.0",
        },
    )
    args = build_args(spec, prompt_path="p.txt", output_path="o.png")
    forbidden = {
        "--image-vae",
        "--dwd-adapter",
        "--shift",
        "--knots",
        "--guidance",
        "--slg",
        "--dial",
        "--audio",
        "--frames",
        "--crf",
        "--pix-fmt",
        "--first-frame",
        "--last-frame",
        "--latent-upscaler",
        "--extend",
        "--vae",
        "--preset",
    }
    assert not (forbidden & set(args))
    # Only image references are emitted; a leftover video ref is ignored.
    assert args.count("--ref") == 1
    assert "--lora" in args


def test_ideogram_default_output_is_png() -> None:
    spec = _ideogram_spec()
    spec["output"]["name"] = ""
    assert default_output_path(spec, fallback_dir="D:/out").endswith(".png")


def test_ideogram_emits_memory_and_accel_budget() -> None:
    spec = _ideogram_spec(
        memory={"vramBudget": "12"},
        accel={"cudaGraph": True},
    )
    args = build_args(spec, prompt_path="p.txt", output_path="o.png")
    assert args[args.index("--vram-budget") + 1] == "12"
    assert args[args.index("--cuda-graph") + 1] == "on"


def test_ideogram_emits_selected_text_encoder() -> None:
    spec = _ideogram_spec(
        model={
            "checkpoint": "ideogram_4.6_int8_convrot.safetensors",
            "textEncoder": "D:/comfy/text_encoders/qwen3vl_8b_int8_convrot.safetensors",
        }
    )
    args = build_args(spec, prompt_path="p.txt", output_path="o.png")
    assert args[args.index("--text-encoder") + 1] == (
        "D:/comfy/text_encoders/qwen3vl_8b_int8_convrot.safetensors"
    )


def test_h3_emits_selected_text_encoder() -> None:
    spec = prepare_spec(
        {
            "mode": "t2v",
            "model": {
                "checkpoint": "h3.safetensors",
                "textEncoder": "D:/comfy/text_encoders/qwen3vl_32b_custom.safetensors",
            },
            "prompt": {"text": "A cat"},
        }
    )[0]
    args = build_args(spec, prompt_path="p.txt")
    assert args[args.index("--text-encoder") + 1] == (
        "D:/comfy/text_encoders/qwen3vl_32b_custom.safetensors"
    )


def test_text_encoder_flag_omitted_when_not_selected() -> None:
    spec = prepare_spec({"mode": "t2v", "prompt": {"text": "A cat"}})[0]
    assert "--text-encoder" not in build_args(spec, prompt_path="p.txt")
