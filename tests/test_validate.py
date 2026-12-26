from __future__ import annotations

import json
import shutil
import struct
from pathlib import Path

import pytest

from app.models import scan_models
from app.spec import prepare_spec
from app.validate import ValidationContext, summarize, validate_spec


def _spec(raw: dict) -> dict:
    spec, _issues = prepare_spec(raw)
    return spec


def _codes(issues: list[dict]) -> set[str]:
    return {issue["code"] for issue in issues}


def _issue(issues: list[dict], code: str) -> dict:
    return next(issue for issue in issues if issue["code"] == code)


def test_first_and_last_frame_conflict_with_refs() -> None:
    spec = _spec(
        {
            "mode": "fl2va-keyframes",
            "firstFrame": "a.png",
            "refs": [{"kind": "image", "path": "b.png"}],
        }
    )
    issues = validate_spec(spec)
    assert "V06_FIRSTLAST_REF_CONFLICT" in _codes(issues)
    assert any(issue["level"] == "block" for issue in issues)


def test_first_frame_requires_five_frames() -> None:
    spec = _spec({"mode": "i2v", "firstFrame": "a.png", "output": {"frames": 1}})
    assert "V07_FIRSTLAST_MIN_FRAMES" in _codes(validate_spec(spec))


def test_negative_prompt_warns_when_cfg_is_one() -> None:
    spec = _spec(
        {
            "mode": "ref2va-swap",
            "sampling": {"cfg": 1.0},
            "prompt": {"text": "hi", "negative": "blur"},
        }
    )
    issues = validate_spec(spec)
    issue = next(item for item in issues if item["code"] == "V12_NEG_CFG")
    assert issue["level"] == "warn"
    assert issue["fix"]["kind"] == "clear"


def test_int4_lora_without_branch_blocks() -> None:
    spec = _spec(
        {
            "mode": "ref2va-swap",
            "model": {
                "checkpoint": "h3_int4.safetensors",
                "loras": [{"path": "swap.safetensors"}],
            },
        }
    )
    spec["model"]["loras"][0].pop("mode", None)
    assert "V13_LORA_BRANCH" in _codes(validate_spec(spec))


def test_lcm_without_lora_warns() -> None:
    spec = _spec(
        {
            "mode": "ref2va-swap",
            "sampling": {"sampler": "lcm", "steps": 6},
            "model": {"checkpoint": "x.safetensors"},
        }
    )
    assert "V14_LCM_NO_LORA" in _codes(validate_spec(spec))


def test_blackwell_rejects_w4a4() -> None:
    hardware = {"gpu": {"present": True, "smArch": "sm_120"}, "driverCudaCeiling": "13.5"}
    spec = _spec({"mode": "ref2va-swap", "quant": {"dit": "w4a4"}})
    issues = validate_spec(spec, ValidationContext(hardware=hardware))
    assert "V15_BLACKWELL_QUANT" in _codes(issues)


@pytest.mark.parametrize("quant", [{"dit": "w4a4"}, {"vae-video-dec": "int4"}])
def test_turing_rejects_ada_only_quant(quant: dict) -> None:
    hardware = {"gpu": {"present": True, "smArch": "sm_75"}, "driverCudaCeiling": "13.0"}
    spec = _spec({"mode": "ref2va-swap", "quant": quant})
    issues = validate_spec(spec, ValidationContext(hardware=hardware))
    assert "V15_TURING_QUANT" in _codes(issues)


def test_ampere_still_allows_ada_only_quant() -> None:
    hardware = {"gpu": {"present": True, "smArch": "sm_86"}, "driverCudaCeiling": "13.0"}
    spec = _spec({"mode": "ref2va-swap", "quant": {"dit": "w4a4", "vae-video-dec": "int4"}})
    codes = _codes(validate_spec(spec, ValidationContext(hardware=hardware)))
    assert "V15_TURING_QUANT" not in codes


def test_non_blackwell_rejects_nvfp4() -> None:
    hardware = {"gpu": {"present": True, "smArch": "sm_89"}, "driverCudaCeiling": "13.5"}
    spec = _spec({"mode": "ref2va-swap", "quant": {"dit": "nvfp4"}})
    assert "V16_NVFP4_NON_BLACKWELL" in _codes(validate_spec(spec, ValidationContext(hardware=hardware)))


def test_shift_format_is_validated() -> None:
    spec = _spec({"mode": "ref2va-swap", "sampling": {"shift": "12-3"}})
    assert "V18_SHIFT_FORMAT" in _codes(validate_spec(spec))


def test_picture_reference_out_of_range_blocks() -> None:
    spec = _spec(
        {
            "mode": "ref2va-swap",
            "refs": [{"kind": "image", "path": "a.png"}],
            "prompt": {"text": "<Picture 2> walks in"},
        }
    )
    assert "V19_PICTURE_RANGE" in _codes(validate_spec(spec))


def test_ref2va_short_prompt_warns() -> None:
    spec = _spec({"mode": "ref2va-swap", "prompt": {"text": "a woman"}})
    assert "V20_PROMPT_SECTIONS" in _codes(validate_spec(spec))


def test_dialogue_without_tags_warns() -> None:
    spec = _spec(
        {
            "mode": "ref2va-swap",
            "audio": {"mode": "generate"},
            "prompt": {"text": "她开口说道 hello"},
        }
    )
    assert "V21_DIALOGUE_TAGS" in _codes(validate_spec(spec))


def test_window_overlap_blocks() -> None:
    spec = _spec(
        {
            "mode": "long-video",
            "memory": {"windowFrames": 141, "windowOverlap": 141},
        }
    )
    assert "V24_WINDOW_OVERLAP" in _codes(validate_spec(spec))


def test_long_video_without_window_warns() -> None:
    # 长视频 now ships windowing defaults, so "no window" has to be asked for
    # explicitly (windowFrames 0). The rule still has to fire in that case.
    spec = _spec(
        {
            "mode": "long-video",
            "output": {"frames": 243},
            "memory": {"vramBudget": "auto", "windowFrames": 0, "windowOverlap": 0, "windowBlend": ""},
        }
    )
    assert "V25_LONG_VIDEO_VRAM" in _codes(validate_spec(spec))


def test_long_video_defaults_do_not_trip_the_window_warning() -> None:
    """The 30 s default is windowed out of the box, so it validates clean."""
    spec = prepare_spec({"mode": "long-video"})[0]
    assert spec["output"]["frames"] == 736
    assert "V25_LONG_VIDEO_VRAM" not in _codes(validate_spec(spec))


def _long_video(prompt: str, frames: int = 600) -> dict:
    return _spec(
        {
            "mode": "long-video",
            "output": {"frames": frames},
            "memory": {"windowFrames": 141, "windowOverlap": 39, "windowBlend": "warmup:4:5"},
            "prompt": {"text": prompt},
        }
    )


def test_window_prompt_beats_must_match_window_count() -> None:
    """One beat across N windows makes every window re-render the whole prompt.

    That is the reported "大量重复画面" failure: tela feeds the entire prompt to
    each window and stays silent about it, so the workbench has to warn.
    """
    beats = ["beat %d" % index for index in range(1, 7)]
    six = _long_video(" || ".join(beats))
    assert "V28_WINDOW_PROMPT_BEATS" not in _codes(validate_spec(six))

    single = _long_video("a girl sits at a desk and the camera pushes in")
    issue = _issue(validate_spec(single), "V28_WINDOW_PROMPT_BEATS")
    assert issue["level"] == "warn"
    assert "6 个窗口" in issue["message"]
    assert "重复" in issue["hint"]
    assert issue["field"] == "prompt.text"

    partial = _long_video(" || ".join(beats[:3]))
    assert "最后一段会重复" in _issue(validate_spec(partial), "V28_WINDOW_PROMPT_BEATS")["message"]

    extra = _long_video(" || ".join(beats + ["beat 7", "beat 8"]))
    assert "会被忽略" in _issue(validate_spec(extra), "V28_WINDOW_PROMPT_BEATS")["message"]


def test_window_prompt_beats_ignores_single_window_and_unseparated_text() -> None:
    # 141 frames fit one window: no beat split needed, no warning.
    single_window = _long_video("one beat", frames=141)
    assert "V28_WINDOW_PROMPT_BEATS" not in _codes(validate_spec(single_window))

    # tela only splits on a separator surrounded by whitespace; "a||b" stays one
    # beat, so the warning must still fire.
    tight = _long_video("a||b||c||d||e||f")
    assert "V28_WINDOW_PROMPT_BEATS" in _codes(validate_spec(tight))

    # Windowing off: nothing to compare against.
    off = _spec(
        {
            "mode": "long-video",
            "output": {"frames": 600},
            "memory": {"windowFrames": 0, "windowOverlap": 0},
            "prompt": {"text": "one beat"},
        }
    )
    assert "V28_WINDOW_PROMPT_BEATS" not in _codes(validate_spec(off))


def test_window_count_matches_the_engine_plan() -> None:
    """Pinned against tela 0.5.18's own `context_window ... windows=N` output."""
    from app.validate import _window_count

    assert _window_count(600, 141, 39) == 6
    assert _window_count(311, 141, 39) == 3
    assert _window_count(209, 141, 39) == 2
    assert _window_count(141, 141, 39) == 1
    assert _window_count(100, 141, 39) == 1
    assert _window_count(600, 0, 39) == 1


def test_window_plan_describes_what_the_editor_needs() -> None:
    """The per-window prompt editor is driven entirely by this payload."""
    from app.validate import window_plan

    spec = _long_video("a || b || c")
    plan = window_plan(spec)
    assert plan == {
        "windows": 6,
        "windowFrames": 141,
        "overlap": 39,
        "stepFrames": 102,
        "frames": 600,
        "beats": 3,
    }

    # Overlap is clamped below the window so the step can never be <= 0.
    odd = _spec(
        {
            "mode": "long-video",
            "output": {"frames": 600},
            "memory": {"windowFrames": 141, "windowOverlap": 500},
        }
    )
    assert window_plan(odd)["overlap"] == 140
    assert window_plan(odd)["stepFrames"] == 1

    # No windowing => no plan.
    assert window_plan(prepare_spec({"mode": "t2v"})[0]) is None


def test_output_dir_is_created_and_writable(tmp_path: Path) -> None:
    spec = _spec(
        {
            "mode": "image-16mp",
            "output": {"dir": str(tmp_path / "out"), "name": "a.png"},
        }
    )
    issues = validate_spec(spec, ValidationContext(output_dir=tmp_path / "out"))
    assert "V23_OUTPUT_DIR" not in _codes(issues)
    assert (tmp_path / "out").is_dir()


def test_unknown_flag_blocks_when_capabilities_are_known() -> None:
    spec = _spec(
        {
            "mode": "ref2va-swap",
            "model": {"checkpoint": "x.safetensors"},
            "sampling": {"shift": "12/3"},
        }
    )
    capabilities = {"flags": ["--prompt", "--shift", "--frames"]}
    issues = validate_spec(spec, ValidationContext(capabilities=capabilities))
    assert "V27_FLAG_UNSUPPORTED" in _codes(issues)
    # An unknown flag can come from any control, so there is nothing to point at.
    assert all(issue.get("field") != "engine.version" for issue in issues)


def test_summarize_counts_levels() -> None:
    summary = summarize(
        [
            {"level": "block"},
            {"level": "warn"},
            {"level": "warn"},
            {"level": "info"},
        ]
    )
    assert summary == {"block": 1, "warn": 2, "info": 1, "ok": False, "total": 4}


@pytest.mark.parametrize(
    "hardware",
    [
        {"gpu": {"present": False}},
        {"gpu": {"present": True, "smArch": "sm_80"}},
    ],
)
def test_unsupported_gpu_arch_blocks(hardware: dict) -> None:
    issue = _issue(
        validate_spec(_spec({"mode": "t2v"}), ValidationContext(hardware=hardware)),
        "V01_GPU_ARCH",
    )
    assert issue["level"] == "block"
    # No ``field``: there is no GPU control in the workbench, and pointing at
    # ``engine.version`` sent "定位字段" to a nonexistent selector.
    assert "field" not in issue
    assert issue["fix"]["route"] == "#/settings/diagnostics"


def test_turing_sm75_is_supported() -> None:
    hardware = {"gpu": {"present": True, "smArch": "sm_75"}, "driverCudaCeiling": "13.0"}
    codes = _codes(validate_spec(_spec({"mode": "t2v"}), ValidationContext(hardware=hardware)))
    assert "V01_GPU_ARCH" not in codes


def test_turing_requires_engine_0_5_20() -> None:
    hardware = {"gpu": {"present": True, "smArch": "sm_75"}, "driverCudaCeiling": "13.0"}
    old = _codes(
        validate_spec(
            _spec({"mode": "t2v"}),
            ValidationContext(hardware=hardware, engine_version="0.5.19"),
        )
    )
    assert "V01_GPU_ENGINE_VERSION" in old

    new = _codes(
        validate_spec(
            _spec({"mode": "t2v"}),
            ValidationContext(hardware=hardware, engine_version="0.5.20"),
        )
    )
    assert "V01_GPU_ENGINE_VERSION" not in new


def test_driver_cuda_below_12_8_blocks() -> None:
    hardware = {"gpu": {"present": True, "smArch": "sm_89"}, "driverCudaCeiling": "12.6"}
    issue = _issue(
        validate_spec(_spec({"mode": "t2v"}), ValidationContext(hardware=hardware)),
        "V02_DRIVER_CUDA",
    )
    assert issue["level"] == "block"
    assert "12.6" in issue["message"]
    # Same ghost selector as V01: the driver has no workbench control either.
    assert "field" not in issue
    assert issue["fix"]["value"].startswith("https://www.nvidia.com/")


@pytest.mark.parametrize("ceiling", ["12.8", "13.5"])
def test_supported_driver_cuda_ceilings_do_not_block(ceiling: str) -> None:
    hardware = {"gpu": {"present": True, "smArch": "sm_89"}, "driverCudaCeiling": ceiling}
    codes = _codes(validate_spec(_spec({"mode": "t2v"}), ValidationContext(hardware=hardware)))
    assert "V01_GPU_ARCH" not in codes
    assert "V02_DRIVER_CUDA" not in codes


def test_unprepared_off_grid_frames_blocks() -> None:
    issue = _issue(
        validate_spec({"mode": "t2v", "output": {"frames": 80}}),
        "V03_FRAMES_GRID",
    )
    assert issue["level"] == "block"
    assert issue["field"] == "output.frames"
    assert issue["fix"]["value"] == 73


def test_prepared_off_grid_frames_is_info_only() -> None:
    spec, prepare_issues = prepare_spec({"mode": "t2v", "output": {"frames": 80}})
    assert any(
        issue["code"] == "V03_FRAMES_GRID" and issue["level"] == "info"
        for issue in prepare_issues
    )
    assert spec["output"]["frames"] == 73
    assert "V03_FRAMES_GRID" not in _codes(validate_spec(spec))


def test_unprepared_dimensions_block_with_tie_up_fix() -> None:
    spec = _spec({"mode": "ref2va-swap"})
    spec["output"]["width"] = 1296
    spec["output"]["height"] = 1000
    issues = validate_spec(spec)
    width_issue = next(
        issue
        for issue in issues
        if issue["code"] == "V04_DIM_MULTIPLE" and issue["field"] == "output.width"
    )
    height_issue = next(
        issue
        for issue in issues
        if issue["code"] == "V04_DIM_MULTIPLE" and issue["field"] == "output.height"
    )
    assert width_issue["level"] == "block"
    assert width_issue["fix"]["value"] == 1312
    assert height_issue["fix"]["value"] == 992


@pytest.mark.parametrize(
    "raw",
    [
        {"mode": "t2v", "output": {"name": "a.png", "frames": 73}},
        {"mode": "i2v", "output": {"name": "a.mp4", "frames": 1}},
    ],
)
def test_output_kind_mismatch_warns(raw: dict) -> None:
    issue = _issue(validate_spec(_spec(raw)), "V05_OUTPUT_KIND")
    assert issue["level"] == "warn"
    assert issue["field"] == "output.name"


def test_mask_without_canvas_blocks() -> None:
    issue = _issue(
        validate_spec(_spec({"mode": "inpaint", "inpaint": {"mask": "mask.png"}})),
        "V08_MASK_WITHOUT_CANVAS",
    )
    assert issue["level"] == "block"
    assert issue["field"] == "inpaint.canvas"


def test_facefix_without_canvas_or_mask_blocks() -> None:
    issue = _issue(
        validate_spec(_spec({"mode": "inpaint", "inpaint": {"facefix": True}})),
        "V09_FACEFIX_REQUIRES_CANVAS_MASK",
    )
    assert issue["level"] == "block"
    assert issue["field"] == "inpaint.facefix"


def test_denoise_without_canvas_blocks() -> None:
    issue = _issue(
        validate_spec(_spec({"mode": "inpaint", "inpaint": {"denoise": 0.5}})),
        "V10_DENOISE_WITHOUT_CANVAS",
    )
    assert issue["level"] == "block"
    assert issue["field"] == "inpaint.denoise"
    assert issue["fix"]["value"] == 1.0


def test_pins_with_keyframes_blocks() -> None:
    issue = _issue(
        validate_spec(
            _spec(
                {
                    "mode": "viggle-remake",
                    "firstFrame": "a.png",
                    "viggle": {"pins": "1"},
                }
            )
        ),
        "V11_PINS_FIRSTLAST",
    )
    assert issue["level"] == "block"
    assert issue["field"] == "viggle.pins"


def test_low_vram_budget_without_int4_warns() -> None:
    spec = _spec(
        {
            "mode": "ref2va-swap",
            "quant": {"dit": "bf16"},
            "memory": {"vramBudget": "6gb"},
        }
    )
    issue = _issue(validate_spec(spec), "V17_LOW_VRAM_INT4")
    assert issue["level"] == "warn"
    assert issue["field"] == "quant.dit"


def test_low_vram_budget_with_w4a8_is_quiet() -> None:
    spec = _spec(
        {
            "mode": "ref2va-swap",
            "quant": {"dit": "w4a8"},
            "memory": {"vramBudget": "8gb"},
        }
    )
    assert "V17_LOW_VRAM_INT4" not in _codes(validate_spec(spec))


def test_missing_models_block_with_field(tmp_path: Path) -> None:
    spec = _spec(
        {
            "mode": "ref2va-swap",
            "model": {"checkpoint": "missing.safetensors"},
        }
    )
    issue = _issue(
        validate_spec(spec, ValidationContext(models=scan_models(tmp_path))),
        "V22_MODEL_MISSING",
    )
    assert issue["level"] == "block"
    assert issue["field"] == "model.checkpoint"


def test_unknown_model_catalog_skips_v22() -> None:
    spec = _spec(
        {
            "mode": "ref2va-swap",
            "model": {"checkpoint": "missing.safetensors"},
        }
    )
    assert "V22_MODEL_MISSING" not in _codes(validate_spec(spec))


def _two_roots(tmp_path: Path, *, primary_vae: bool = False) -> list:
    primary = tmp_path / "primary"
    borrowed = tmp_path / "borrowed"
    (primary / "diffusion_models").mkdir(parents=True)
    (primary / "diffusion_models" / "dit.safetensors").write_bytes(b"x" * 16)
    (primary / "text_encoders").mkdir()
    (primary / "text_encoders" / "te.safetensors").write_bytes(b"x" * 16)
    if primary_vae:
        (primary / "vae").mkdir()
        (primary / "vae" / "v.safetensors").write_bytes(b"x" * 16)
    (borrowed / "vae").mkdir(parents=True)
    (borrowed / "vae" / "v.safetensors").write_bytes(b"x" * 16)
    return [primary, borrowed]


def test_vae_only_in_secondary_root_blocks(tmp_path: Path) -> None:
    spec = _spec({"mode": "t2v", "model": {"checkpoint": "dit.safetensors"}})
    issues = validate_spec(spec, ValidationContext(models=scan_models(_two_roots(tmp_path))))
    issue = _issue(issues, "V22_MODEL_ROOT_SCOPE")
    assert issue["level"] == "block"
    assert "VAE" in issue["message"]


def test_vae_in_primary_root_passes(tmp_path: Path) -> None:
    spec = _spec({"mode": "t2v", "model": {"checkpoint": "dit.safetensors"}})
    catalog = scan_models(_two_roots(tmp_path, primary_vae=True))
    assert "V22_MODEL_ROOT_SCOPE" not in _codes(validate_spec(spec, ValidationContext(models=catalog)))


def test_single_root_never_reports_root_scope(tmp_path: Path) -> None:
    root = tmp_path / "only"
    (root / "diffusion_models").mkdir(parents=True)
    (root / "diffusion_models" / "dit.safetensors").write_bytes(b"x" * 16)
    spec = _spec({"mode": "t2v", "model": {"checkpoint": "dit.safetensors"}})
    catalog = scan_models(root)
    assert "V22_MODEL_ROOT_SCOPE" not in _codes(validate_spec(spec, ValidationContext(models=catalog)))


def test_nested_checkpoint_blocks_as_unresolvable(tmp_path: Path) -> None:
    root = tmp_path / "root"
    (root / "diffusion_models" / "minimax").mkdir(parents=True)
    (root / "diffusion_models" / "minimax" / "dit.safetensors").write_bytes(b"x" * 16)
    spec = _spec({"mode": "t2v", "model": {"checkpoint": "dit.safetensors"}})
    issue = _issue(
        validate_spec(spec, ValidationContext(models=scan_models(root))),
        "V22_MODEL_UNRESOLVABLE",
    )
    assert issue["level"] == "block"
    assert issue["field"] == "model.checkpoint"


def _doctor(tmp_path: Path, root: Path, **overrides) -> dict:
    """Mirror ``EngineManager.doctor()["models"]`` (camelCase, post-mapping)."""
    data = {
        "dir": str(root),
        "checkpoints": [{"name": "dit.safetensors"}],
        "textEncoder": True,
        "videoVaeEnc": True,
        "videoVaeDec": True,
        "imageVae": "",
        "audioVae": True,
    }
    data.update(overrides)
    return data


def test_wrong_vae_filename_is_reported_as_name_mismatch(tmp_path: Path) -> None:
    """A root whose vae/ holds a differently named file must not pass.

    This is the reported failure mode: the catalog sees a VAE, the engine opens
    a hardcoded filename and dies ~20 s into weight loading.
    """
    root = tmp_path / "root"
    (root / "diffusion_models").mkdir(parents=True)
    (root / "diffusion_models" / "dit.safetensors").write_bytes(b"x" * 16)
    (root / "vae").mkdir()
    (root / "vae" / "minimax_h3_video_vae_fp16.safetensors").write_bytes(b"x" * 16)
    spec = _spec({"mode": "t2v", "model": {"checkpoint": "dit.safetensors"}})
    catalog = scan_models(root)
    issue = _issue(
        validate_spec(
            spec,
            ValidationContext(
                models=catalog,
                doctor_models=_doctor(tmp_path, root, videoVaeDec=False),
            ),
        ),
        "V22_MODEL_NAME_MISMATCH",
    )
    assert issue["level"] == "block"
    assert issue["field"] == "model.checkpoint"
    # The hint must name the video VAE, not some other role's file.
    assert "minimax_h3_video_vae_int8_convrot.safetensors" in issue["hint"]


def test_correct_files_never_block_even_when_doctor_disagrees(tmp_path: Path) -> None:
    """Reported bug: adding a ComfyUI root made rule 22 block a complete setup.

    ``tela doctor`` can disagree (stale cache, or an env-driven root it resolves
    differently), but when the engine's exact filenames are present in the right
    place the render works — verified against the real engine — so validation
    must not block. Both roles are checked because the report hit both.
    """
    root = tmp_path / "root"
    (root / "diffusion_models").mkdir(parents=True)
    (root / "diffusion_models" / "dit.safetensors").write_bytes(b"x" * 16)
    (root / "text_encoders").mkdir()
    (root / "text_encoders" / "qwen3vl_32b_minimax_h3_int8_convrot.safetensors").write_bytes(b"x" * 16)
    (root / "vae").mkdir()
    (root / "vae" / "minimax_h3_video_vae_int8_convrot.safetensors").write_bytes(b"x" * 16)
    spec = _spec({"mode": "t2v", "model": {"checkpoint": "dit.safetensors"}})
    codes = _codes(
        validate_spec(
            spec,
            ValidationContext(
                models=scan_models(root),
                # Doctor wrongly says both roles are missing.
                doctor_models=_doctor(tmp_path, root, textEncoder=False, videoVaeDec=False),
            ),
        )
    )
    assert "V22_MODEL_NAME_MISMATCH" not in codes
    assert "V22_MODEL_ROOT_SCOPE" not in codes


def test_text_encoder_in_subdirectory_is_not_reported_as_vae_problem(tmp_path: Path) -> None:
    """The engine never recurses, but the catalog does (rglob).

    Reported symptom: with both roots configured, the text encoder sat one
    level down while doctor said it was missing — and the hint told the user to
    fix a *video VAE* filename, which is a different role entirely.
    """
    root = tmp_path / "root"
    (root / "diffusion_models").mkdir(parents=True)
    (root / "diffusion_models" / "dit.safetensors").write_bytes(b"x" * 16)
    (root / "text_encoders" / "sub").mkdir(parents=True)
    (root / "text_encoders" / "sub" / "te.safetensors").write_bytes(b"x" * 16)
    (root / "vae").mkdir()
    (root / "vae" / "v.safetensors").write_bytes(b"x" * 16)
    spec = _spec({"mode": "t2v", "model": {"checkpoint": "dit.safetensors"}})
    issue = _issue(
        validate_spec(
            spec,
            ValidationContext(
                models=scan_models(root),
                doctor_models=_doctor(tmp_path, root, textEncoder=False),
            ),
        ),
        "V22_MODEL_NAME_MISMATCH",
    )
    assert "文本编码器" in issue["message"]
    assert "查找规则" in issue["message"]
    # The hint must point at the role's own directory, never a VAE filename.
    assert "text_encoders" in issue["hint"]
    assert "minimax_h3_video_vae_int8_convrot.safetensors" not in issue["hint"]


def test_matching_vae_filename_passes(tmp_path: Path) -> None:
    root = tmp_path / "root"
    (root / "diffusion_models").mkdir(parents=True)
    (root / "diffusion_models" / "dit.safetensors").write_bytes(b"x" * 16)
    (root / "vae").mkdir()
    (root / "vae" / "minimax_h3_video_vae_int8_convrot.safetensors").write_bytes(b"x" * 16)
    spec = _spec({"mode": "t2v", "model": {"checkpoint": "dit.safetensors"}})
    codes = _codes(
        validate_spec(
            spec,
            ValidationContext(
                models=scan_models(root),
                doctor_models=_doctor(tmp_path, root),
            ),
        )
    )
    assert "V22_MODEL_NAME_MISMATCH" not in codes


def test_doctor_describing_another_root_is_ignored(tmp_path: Path) -> None:
    """M2-I: doctor may resolve a different tree; never let it block our root."""
    root = tmp_path / "root"
    (root / "diffusion_models").mkdir(parents=True)
    (root / "diffusion_models" / "dit.safetensors").write_bytes(b"x" * 16)
    (root / "vae").mkdir()
    (root / "vae" / "some_vae.safetensors").write_bytes(b"x" * 16)
    spec = _spec({"mode": "t2v", "model": {"checkpoint": "dit.safetensors"}})
    codes = _codes(
        validate_spec(
            spec,
            ValidationContext(
                models=scan_models(root),
                doctor_models=_doctor(tmp_path, tmp_path / "elsewhere", videoVaeDec=False),
            ),
        )
    )
    assert "V22_MODEL_NAME_MISMATCH" not in codes


def test_absent_doctor_skips_name_check(tmp_path: Path) -> None:
    root = tmp_path / "root"
    (root / "diffusion_models").mkdir(parents=True)
    (root / "diffusion_models" / "dit.safetensors").write_bytes(b"x" * 16)
    (root / "vae").mkdir()
    (root / "vae" / "whatever.safetensors").write_bytes(b"x" * 16)
    spec = _spec({"mode": "t2v", "model": {"checkpoint": "dit.safetensors"}})
    codes = _codes(validate_spec(spec, ValidationContext(models=scan_models(root))))
    assert "V22_MODEL_NAME_MISMATCH" not in codes


@pytest.mark.parametrize("mode", ["refmod", "quantize"])
def test_non_render_modes_do_not_require_checkpoint(mode: str, tmp_path: Path) -> None:
    spec = _spec({"mode": mode})
    issues = validate_spec(spec, ValidationContext(models=scan_models(tmp_path)))
    assert "V22_MODEL_MISSING" not in _codes(issues)


def test_serve_running_warns() -> None:
    issue = _issue(
        validate_spec(_spec({"mode": "t2v"}), ValidationContext(serve_running=True)),
        "V26_SERVE_RUNNING",
    )
    assert issue["level"] == "warn"
    # The serve warning has no workbench field; the route is the actionable bit.
    assert "field" not in issue
    assert issue["fix"]["route"] == "#/serve"


def test_unwritable_output_dir_blocks(tmp_path: Path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    spec = _spec(
        {
            "mode": "image-16mp",
            "output": {"dir": str(blocker / "out"), "name": "a.png"},
        }
    )
    issue = _issue(validate_spec(spec), "V23_OUTPUT_DIR")
    assert issue["level"] == "block"


def test_low_disk_space_warns(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    usage = shutil.disk_usage(tmp_path)._replace(free=1024**3)
    monkeypatch.setattr("app.validate.shutil.disk_usage", lambda _path: usage)
    spec = _spec(
        {
            "mode": "image-16mp",
            "output": {"dir": str(tmp_path / "out"), "name": "a.png"},
        }
    )
    issue = _issue(validate_spec(spec), "V23_OUTPUT_DIR")
    assert issue["level"] == "warn"


def test_invalid_name_template_blocks(tmp_path: Path) -> None:
    spec = _spec({"mode": "i2v", "output": {"dir": str(tmp_path), "nameTemplate": "../escape"}})
    issues = validate_spec(spec)
    found = [issue for issue in issues if issue["code"] == "V29_OUTPUT_NAME_INVALID"]
    assert found, [issue["code"] for issue in issues]
    assert found[0]["level"] == "block"
    assert found[0]["field"] == "output.nameTemplate"


def test_safe_name_template_is_accepted(tmp_path: Path) -> None:
    spec = _spec(
        {
            "mode": "i2v",
            "output": {"dir": str(tmp_path), "nameTemplate": "{mode}_{seed}_s{steps}"},
        }
    )
    issues = validate_spec(spec)
    assert not [issue for issue in issues if issue["code"] == "V29_OUTPUT_NAME_INVALID"]


def test_extend_frame_lock_and_source_checks(tmp_path) -> None:
    from app.spec import prepare_spec
    from app.validate import validate_spec

    source = tmp_path / "source.mp4"
    source.write_bytes(b"x")
    bad, _ = prepare_spec(
        {"mode": "t2v", "extend": [{"path": str(source), "frames": 20}]}
    )
    codes = {issue["code"] for issue in validate_spec(bad)}
    assert "V32_EXTEND_FRAMES" in codes

    soft, _ = prepare_spec(
        {"mode": "t2v", "extend": [{"path": str(source), "frames": 20, "soft": True}]}
    )
    assert "V32_EXTEND_FRAMES" not in {issue["code"] for issue in validate_spec(soft)}

    missing, _ = prepare_spec({"mode": "t2v", "extend": [{"path": str(tmp_path / "no.mp4")}]})
    assert "V32_EXTEND_SOURCE" in {issue["code"] for issue in validate_spec(missing)}

    windowed, _ = prepare_spec(
        {
            "mode": "t2v",
            "extend": [{"path": str(source), "frames": 39}],
            "memory": {"windowFrames": 141},
        }
    )
    assert "V32_EXTEND_WINDOW" in {issue["code"] for issue in validate_spec(windowed)}


def test_dub_requires_video_source_and_no_visual_inputs(tmp_path) -> None:
    from app.spec import prepare_spec
    from app.validate import validate_spec

    video = tmp_path / "source.mp4"
    video.write_bytes(b"x")
    caps = ValidationContext(capabilities={"version": "0.5.22", "flags": ["--dub"], "subcommands": ["render"]})
    valid, _ = prepare_spec(
        {
            "mode": "dub",
            "dub": {"source": str(video)},
            "model": {"checkpoint": "h3.safetensors"},
            "prompt": {"text": "rain"},
        }
    )
    assert "V32_DUB_SOURCE" not in {issue["code"] for issue in validate_spec(valid, caps)}

    missing, _ = prepare_spec({"mode": "dub", "prompt": {"text": "rain"}})
    assert "V32_DUB_SOURCE" in {issue["code"] for issue in validate_spec(missing, caps)}

    image = tmp_path / "still.png"
    image.write_bytes(b"x")
    wrong, _ = prepare_spec(
        {"mode": "dub", "dub": {"source": str(image)}, "prompt": {"text": "rain"}}
    )
    assert "V32_DUB_SOURCE_KIND" in {issue["code"] for issue in validate_spec(wrong, caps)}

    visual, _ = prepare_spec(
        {
            "mode": "dub",
            "dub": {"source": str(video)},
            "prompt": {"text": "rain"},
            "refs": [{"path": str(video)}],
        }
    )
    assert "V32_DUB_VISUAL_INPUT" in {issue["code"] for issue in validate_spec(visual, caps)}


def test_guidance_requires_cfg_above_one() -> None:
    from app.spec import prepare_spec
    from app.validate import validate_spec

    spec, _ = prepare_spec(
        {"mode": "t2v", "sampling": {"cfg": 1.0, "guidance": "zero-star,tcfg"}}
    )
    assert any(issue["code"] == "V32_GUIDANCE_CFG" for issue in validate_spec(spec))

    ok, _ = prepare_spec(
        {"mode": "t2v", "sampling": {"cfg": 3.5, "guidance": "zero-star,tcfg,norm=1.0"}}
    )
    assert not any(issue["code"].startswith("V32_GUIDANCE") for issue in validate_spec(ok))


def test_slg_and_dial_ranges_are_checked() -> None:
    from app.spec import prepare_spec
    from app.validate import validate_spec

    slg, _ = prepare_spec({"mode": "t2v", "sampling": {"slg": "50..52"}})
    assert any(issue["code"] == "V32_SLG_INVALID" for issue in validate_spec(slg))

    dial, _ = prepare_spec({"mode": "t2v", "dials": [{"ref": "smile", "strength": 20}]})
    assert any(issue["code"] == "V32_DIAL_STRENGTH" for issue in validate_spec(dial))

    caps = ValidationContext(
        capabilities={"version": "0.5.22", "flags": [], "subcommands": ["render"]}
    )
    assert any(issue["code"] == "V32_DIAL_UNSUPPORTED" for issue in validate_spec(dial, caps))


def test_replay_requires_a_readable_source(tmp_path) -> None:
    from app.spec import prepare_spec
    from app.validate import validate_spec

    missing, _ = prepare_spec({"mode": "replay", "replay": {"from": str(tmp_path / "nope.mp4")}})
    codes = {issue["code"] for issue in validate_spec(missing)}
    assert "V32_REPLAY_SOURCE" in codes
    assert "V22_MODEL_MISSING" not in codes

    source = tmp_path / "source.mp4"
    source.write_bytes(b"x")
    present, _ = prepare_spec({"mode": "replay", "replay": {"from": str(source)}})
    assert "V32_REPLAY_SOURCE" not in {issue["code"] for issue in validate_spec(present)}


def test_ref_prompt_only_is_allowed_on_0522() -> None:
    from app.spec import prepare_spec
    from app.validate import validate_spec

    spec, _ = prepare_spec(
        {
            "mode": "ref2va-multi",
            "model": {"checkpoint": "h3.safetensors"},
            "refs": [{"kind": "image", "path": "D:/a.png", "promptOnly": True}],
        }
    )
    caps = ValidationContext(
        capabilities={"version": "0.5.22", "flags": ["--ref"], "subcommands": ["render"]}
    )
    codes = {issue["code"] for issue in validate_spec(spec, caps)}
    assert not any(code.startswith("V32_REF_PROMPT") for code in codes)


def test_ref_prompt_only_blocks_on_old_engine_and_audio() -> None:
    from app.spec import prepare_spec
    from app.validate import validate_spec

    old = ValidationContext(
        capabilities={"version": "0.5.18", "flags": ["--ref"], "subcommands": ["render"]}
    )
    spec, _ = prepare_spec(
        {
            "mode": "ref2va-multi",
            "model": {"checkpoint": "h3.safetensors"},
            "refs": [{"kind": "image", "path": "D:/a.png", "promptOnly": True}],
        }
    )
    assert any(issue["code"] == "V32_REF_PROMPT_UNSUPPORTED" for issue in validate_spec(spec, old))

    audio, _ = prepare_spec(
        {
            "mode": "ref2va-multi",
            "model": {"checkpoint": "h3.safetensors"},
            "refs": [{"kind": "audio", "path": "D:/a.wav", "promptOnly": True}],
        }
    )
    assert any(issue["code"] == "V32_REF_PROMPT_AUDIO" for issue in validate_spec(audio))


# ---------------------------------------------------------------------------
# Rule 30: storyboard (--shots)
#
# Per-shot findings (blank prompt, off-grid frames, dropped fields) are emitted
# by ``app/command.py::storyboard_payload`` and surface through
# ``prepare_spec``'s notices. Rule 30 calls that same sanitizer so the runner's
# enqueue gate (which drops the notices) also blocks them; the server collapses
# the overlap for ``/api/validate``.
# ---------------------------------------------------------------------------


def _storyboard(**overrides):
    from app.spec import prepare_spec

    raw = {
        "mode": "storyboard",
        "model": {"checkpoint": "h3.safetensors"},
        "output": {"frames": 73},
        "storyboard": {"shots": [{"prompt": "a"}, {"prompt": "b"}]},
    }
    raw.update(overrides)
    # ``prepare_spec`` returns ``(spec, notices)``; only the normalized spec is
    # used here, so the tests see exactly what ``validate_spec`` can see.
    return prepare_spec(raw)[0]


def test_storyboard_without_shots_is_blocked() -> None:
    from app.validate import validate_spec

    spec = _storyboard(storyboard={"shots": []})
    issues = validate_spec(spec)
    assert any(i["code"] == "V30_STORYBOARD_SHOTS" and i["level"] == "block" for i in issues)


def test_storyboard_blank_shot_prompt_points_at_that_shot() -> None:
    from app.validate import validate_spec

    spec = _storyboard(storyboard={"shots": [{"prompt": "a"}, {"prompt": "  "}]})
    issues = validate_spec(spec)
    hit = [i for i in issues if i["code"] == "SHOT_PROMPT_MISSING"]
    assert hit and hit[0]["field"] == "storyboard.shots.1.prompt"


def test_validate_itself_blocks_a_blank_shot_prompt() -> None:
    """The runner's enqueue gate only reads ``validate_spec``, never the notices."""
    from app.validate import validate_spec

    spec = _storyboard(storyboard={"shots": [{"prompt": "a"}, {"prompt": "  "}]})
    hit = [i for i in validate_spec(spec) if i["code"] == "SHOT_PROMPT_MISSING"]
    assert hit and hit[0]["level"] == "block"
    assert hit[0]["field"] == "storyboard.shots.1.prompt"


def test_storyboard_engine_without_shots_flag_blocks() -> None:
    from app.validate import ValidationContext, validate_spec

    ctx = ValidationContext(capabilities={"subcommands": ["render"], "flags": ["--ref"]})
    issues = validate_spec(_storyboard(), ctx)
    assert any(i["code"] == "V30_STORYBOARD_UNSUPPORTED" and i["level"] == "block" for i in issues)


def test_storyboard_unknown_capabilities_do_not_block() -> None:
    from app.validate import ValidationContext, validate_spec

    issues = validate_spec(_storyboard(), ValidationContext(capabilities=None))
    assert not any(i["code"] == "V30_STORYBOARD_UNSUPPORTED" for i in issues)


def test_storyboard_shot_picture_refs_must_fit_the_global_refs() -> None:
    from app.validate import validate_spec

    spec = _storyboard(
        refs=[{"kind": "image", "path": "D:/refs/dama.png"}],
        storyboard={
            "shots": [
                {"prompt": "The woman from <Picture 1> walks in."},
                {"prompt": "The prop from <Picture 2> is on the table."},
            ]
        },
    )
    hits = [i for i in validate_spec(spec) if i["code"] == "V30_STORYBOARD_PICTURE_RANGE"]
    assert len(hits) == 1
    assert hits[0]["level"] == "block"
    assert hits[0]["field"] == "storyboard.shots.1.prompt"
    assert "<Picture 2>" in hits[0]["message"]


def test_storyboard_picture_refs_count_images_not_videos_or_audio() -> None:
    from app.validate import validate_spec

    spec = _storyboard(
        refs=[
            {"kind": "image", "path": "D:/refs/dama.png"},
            {"kind": "video", "path": "D:/refs/room.mp4"},
            {"kind": "audio", "path": "D:/refs/voice.wav"},
        ],
        storyboard={"shots": [{"prompt": "Use <Picture 1>, <Video 1>, and <Audio 1>."}]},
    )
    codes = {i["code"] for i in validate_spec(spec)}
    assert "V30_STORYBOARD_PICTURE_RANGE" not in codes

    # Videos get <Video K>, not <Picture N>, so only the one image is a valid
    # <Picture> slot even though the board carries three references.
    spec = _storyboard(
        refs=[
            {"kind": "image", "path": "D:/refs/dama.png"},
            {"kind": "video", "path": "D:/refs/room.mp4"},
            {"kind": "audio", "path": "D:/refs/voice.wav"},
        ],
        storyboard={"shots": [{"prompt": "Use <Picture 2>."}]},
    )
    assert any(
        i["code"] == "V30_STORYBOARD_PICTURE_RANGE" for i in validate_spec(spec)
    )


def test_storyboard_picture_range_does_not_crash_on_absurd_numbers() -> None:
    from app.validate import validate_spec

    spec = _storyboard(
        refs=[{"kind": "image", "path": "D:/refs/dama.png"}],
        storyboard={"shots": [{"prompt": "Use <Picture " + "9" * 5000 + ">."}]},
    )
    # Parsing an int that large raises; validation must skip it instead of 500.
    assert isinstance(validate_spec(spec), list)


def test_storyboard_chain_and_prev_keyframe_conflict_blocks() -> None:
    from app.validate import validate_spec

    spec = _storyboard(
        storyboard={
            "shots": [
                {"prompt": "a"},
                {"prompt": "b", "chain": True, "firstFrame": "prev"},
            ]
        }
    )
    caps = ValidationContext(
        capabilities={"version": "0.5.22", "flags": ["--shots"], "subcommands": ["render"]}
    )
    hits = [i for i in validate_spec(spec, caps) if i["code"] == "V30_STORYBOARD_CHAIN_CONFLICT"]
    assert hits and hits[0]["level"] == "block"
    assert hits[0]["field"] == "storyboard.shots.1.chain"


def test_storyboard_per_shot_refs_extend_picture_numbering() -> None:
    from app.validate import validate_spec

    spec = _storyboard(
        storyboard={
            "shots": [
                {
                    "prompt": "The woman from <Picture 1> walks in.",
                    "refs": [{"kind": "image", "path": "D:/refs/hero.png"}],
                }
            ]
        }
    )
    caps = ValidationContext(
        capabilities={"version": "0.5.22", "flags": ["--shots"], "subcommands": ["render"]}
    )
    codes = {i["code"] for i in validate_spec(spec, caps)}
    assert "V30_STORYBOARD_PICTURE_RANGE" not in codes


def test_storyboard_v0522_fields_warn_on_an_old_engine() -> None:
    from app.validate import validate_spec

    spec = _storyboard(storyboard={"shots": [{"prompt": "a"}, {"prompt": "b", "chain": True}]})
    caps = ValidationContext(
        capabilities={"version": "0.5.18", "flags": ["--shots"], "subcommands": ["render"]}
    )
    hits = [
        i for i in validate_spec(spec, caps) if i["code"] == "V30_STORYBOARD_CHAIN_UNSUPPORTED"
    ]
    assert hits and hits[0]["level"] == "warn"
    assert "0.5.18" in hits[0]["message"]


def test_storyboard_totals_sum_shot_lengths() -> None:
    from app.spec import prepare_spec
    from app.validate import storyboard_totals

    spec = prepare_spec(
        {
            "mode": "storyboard",
            "output": {"frames": 73},
            "storyboard": {"shots": [{"prompt": "a", "frames": 22}, {"prompt": "b", "seconds": 2.0}, {"prompt": "c"}]},
        }
    )[0]
    frames, seconds, per_shot = storyboard_totals(spec)
    assert per_shot == [22, 56, 73]
    assert frames == 151
    assert seconds == 151 / 24


def test_sub_second_shot_keeps_its_length() -> None:
    """A shot shorter than a second must not inherit the whole-clip 1 s floor.

    ``frames_for_duration`` clamps at ``DURATION_MIN`` by default, which turned a
    22-frame (0.917 s) shot into 39 and a 5-frame shot into 39 in the per-shot
    totals and the editor's seconds toggle. Per-shot callers pass the 1-frame
    floor instead.
    """
    from app.spec import FRAMES_PER_SECOND, frames_for_duration, prepare_spec
    from app.validate import storyboard_totals

    assert frames_for_duration(22 / FRAMES_PER_SECOND, min_seconds=1 / FRAMES_PER_SECOND) == 22
    assert frames_for_duration(5 / FRAMES_PER_SECOND, min_seconds=1 / FRAMES_PER_SECOND) == 5
    assert frames_for_duration(1 / FRAMES_PER_SECOND, min_seconds=1 / FRAMES_PER_SECOND) == 1
    # The whole-clip default is unchanged: one second still means 39 frames.
    assert frames_for_duration(1) == 39
    spec = prepare_spec(
        {
            "mode": "storyboard",
            "output": {"frames": 73},
            "storyboard": {"shots": [{"prompt": "a", "seconds": 22 / FRAMES_PER_SECOND}]},
        }
    )[0]
    frames, _seconds, per_shot = storyboard_totals(spec)
    assert per_shot == [22]
    assert frames == 22


def test_storyboard_rule_ignores_other_modes() -> None:
    from app.spec import prepare_spec
    from app.validate import validate_spec

    spec = prepare_spec({"mode": "t2v", "prompt": {"text": "x"}})[0]
    assert not any(i["code"].startswith("V30") for i in validate_spec(spec))


def test_keyframe_picture_labels_are_valid() -> None:
    spec = _spec(
        {
            "mode": "i2v",
            "firstFrame": "a.png",
            "prompt": {
                "text": "For the target video, at 0.00 seconds into the target video, "
                "<Picture 1> (from [Shot 1]) is fully referenced."
            },
        }
    )
    issues = validate_spec(spec)
    assert "V19_PICTURE_RANGE" not in _codes(issues)


def test_keyframe_picture_labels_still_reject_out_of_range() -> None:
    spec = _spec(
        {
            "mode": "i2v",
            "firstFrame": "a.png",
            "prompt": {"text": "<Picture 2>"},
        }
    )
    assert "V19_PICTURE_RANGE" in _codes(validate_spec(spec))


def test_base_prompt_format_is_an_info_hint() -> None:
    spec = _spec({"mode": "t2v", "prompt": {"text": "a cat"}})
    issue = _issue(validate_spec(spec), "V20_PROMPT_SECTIONS")
    assert issue["level"] == "info"


def test_partial_base_prompt_names_missing_fields() -> None:
    spec = _spec(
        {
            "mode": "t2v",
            "prompt": {"text": "integrated_multimodal_description: [Shot 1] a cat"},
        }
    )
    issue = _issue(validate_spec(spec), "V20_PROMPT_SECTIONS")
    assert "overall_soundscape" in issue["message"]
    assert issue["level"] == "info"


def _refmod_ctx(root: Path, **overrides) -> ValidationContext:
    (root / "refmods").mkdir(parents=True, exist_ok=True)
    return ValidationContext(
        models=scan_models(root),
        capabilities={"subcommands": ["refmod"], "flags": []},
        **overrides,
    )


def test_refmod_clean_spec_has_no_rule_31_blocks(tmp_path: Path) -> None:
    spec = _spec(
        {
            "mode": "refmod",
            "refs": [{"kind": "image", "path": "D:/assets/hero.png"}],
            "refmod": {"outName": "hero", "dtype": "f16", "retention": 0.7},
        }
    )
    codes = _codes(validate_spec(spec, _refmod_ctx(tmp_path)))
    assert not {code for code in codes if code.startswith("V31_")}, codes


def test_refmod_does_not_warn_about_render_sampling(tmp_path: Path) -> None:
    """A build has no sampler controls, so rule 14 must not fire on its defaults."""
    spec = _spec(
        {
            "mode": "refmod",
            "refs": [{"kind": "image", "path": "D:/assets/hero.png"}],
            "refmod": {"outName": "hero"},
        }
    )
    codes = _codes(validate_spec(spec, _refmod_ctx(tmp_path)))
    assert "V14_LCM_NO_LORA" not in codes


def test_refmod_requires_a_visual_reference(tmp_path: Path) -> None:
    spec = _spec({"mode": "refmod", "refmod": {"outName": "hero"}})
    issue = _issue(validate_spec(spec, _refmod_ctx(tmp_path)), "V31_REFMOD_REFS")
    assert issue["level"] == "block"


def test_refmod_audio_reference_is_only_a_warning(tmp_path: Path) -> None:
    spec = _spec(
        {
            "mode": "refmod",
            "refs": [
                {"kind": "image", "path": "D:/assets/hero.png"},
                {"kind": "audio", "path": "D:/assets/voice.wav"},
            ],
            "refmod": {"outName": "hero"},
        }
    )
    issue = _issue(validate_spec(spec, _refmod_ctx(tmp_path)), "V31_REFMOD_AUDIO_REF")
    assert issue["level"] == "warn"


def test_refmod_name_required_and_validated(tmp_path: Path) -> None:
    baseline = {
        "mode": "refmod",
        "refs": [{"kind": "image", "path": "D:/assets/hero.png"}],
    }
    codes = _codes(validate_spec(_spec({**baseline, "refmod": {"outName": ""}}), _refmod_ctx(tmp_path)))
    assert "V31_REFMOD_NAME" in codes
    codes = _codes(validate_spec(_spec({**baseline, "refmod": {"outName": "../evil"}}), _refmod_ctx(tmp_path)))
    assert "V31_REFMOD_NAME" in codes


def test_refmod_existing_target_blocks_unless_overwrite(tmp_path: Path) -> None:
    (tmp_path / "refmods").mkdir()
    (tmp_path / "refmods" / "hero.safetensors").write_bytes(b"old")
    raw = {
        "mode": "refmod",
        "refs": [{"kind": "image", "path": "D:/assets/hero.png"}],
        "refmod": {"outName": "hero"},
    }
    assert "V31_REFMOD_EXISTS" in _codes(validate_spec(_spec(raw), _refmod_ctx(tmp_path)))
    allowed = _spec({**raw, "refmod": {"outName": "hero", "overwrite": True}})
    assert "V31_REFMOD_EXISTS" not in _codes(validate_spec(allowed, _refmod_ctx(tmp_path)))


def test_refmod_value_ranges_are_blocked(tmp_path: Path) -> None:
    spec = _spec(
        {
            "mode": "refmod",
            "refs": [{"kind": "image", "path": "D:/assets/hero.png"}],
            "refmod": {"outName": "hero", "dtype": "int2", "retention": 1.5, "size": "huge"},
        }
    )
    codes = _codes(validate_spec(spec, _refmod_ctx(tmp_path)))
    assert {"V31_REFMOD_DTYPE", "V31_REFMOD_RETENTION", "V31_REFMOD_SIZE"} <= codes


def test_refmod_unsupported_engine_blocks(tmp_path: Path) -> None:
    spec = _spec(
        {
            "mode": "refmod",
            "refs": [{"kind": "image", "path": "D:/assets/hero.png"}],
            "refmod": {"outName": "hero"},
        }
    )
    ctx = _refmod_ctx(tmp_path)
    ctx.capabilities = {"subcommands": ["render"], "flags": []}
    assert "V31_REFMOD_UNSUPPORTED" in _codes(validate_spec(spec, ctx))


def test_refmod_ignores_the_render_output_directory(tmp_path: Path) -> None:
    # The build writes into the model tree; an unusable render output dir must
    # not block it.
    spec = _spec(
        {
            "mode": "refmod",
            "refs": [{"kind": "image", "path": "D:/assets/hero.png"}],
            "refmod": {"outName": "hero"},
            "output": {"dir": str(tmp_path / "missing" / "nested")},
        }
    )
    codes = _codes(validate_spec(spec, _refmod_ctx(tmp_path)))
    assert "V23_OUTPUT_DIR" not in codes


def _latent_ctx(root: Path, *, version: str = "0.5.22", supported: bool = True) -> ValidationContext:
    (root / "diffusion_models").mkdir(parents=True, exist_ok=True)
    (root / "latent_upscale_models").mkdir(parents=True, exist_ok=True)
    (root / "diffusion_models" / "h3.safetensors").write_bytes(b"x" * 16)
    (root / "latent_upscale_models" / "up.safetensors").write_bytes(b"x" * 16)
    return ValidationContext(
        models=scan_models(root),
        capabilities={
            "version": version,
            "latentUpscaler": supported,
            "flags": [],  # avoid V27 noise; this rule is tested separately
            "subcommands": ["render"],
        },
    )


def _latent_spec(**overrides) -> dict:
    raw = {
        "mode": "t2v",
        "model": {"checkpoint": "h3.safetensors"},
        "prompt": {"text": "integrated_multimodal_description: a cat"},
        "sampling": {"sampler": "euler", "steps": 8},
        "latentUpscale": {
            "enabled": True,
            "model": "up.safetensors",
            "stage1Steps": 6,
            "scale": 2,
        },
    }
    raw.update(overrides)
    return _spec(raw)


def test_latent_upscale_clean_spec_has_no_rule_33(tmp_path: Path) -> None:
    codes = _codes(validate_spec(_latent_spec(), _latent_ctx(tmp_path)))
    assert not {code for code in codes if code.startswith("V33_")}, codes


def test_latent_upscale_blocks_old_engine(tmp_path: Path) -> None:
    caps = _latent_ctx(tmp_path, version="0.5.18", supported=False)
    assert "V33_LATENT_UNSUPPORTED" in _codes(validate_spec(_latent_spec(), caps))


def test_latent_upscale_requires_a_stage_before_total_steps(tmp_path: Path) -> None:
    spec = _latent_spec()
    spec["latentUpscale"]["stage1Steps"] = 0  # bypass normalization to model a hand-edited draft
    assert "V33_LATENT_STEPS" in _codes(validate_spec(spec, _latent_ctx(tmp_path)))


def test_latent_upscale_knots_must_match_total_steps(tmp_path: Path) -> None:
    spec = _latent_spec(sampling={"sampler": "euler", "steps": 8, "knots": "1.0,0.5,0.0"})
    assert "V33_LATENT_KNOTS" in _codes(validate_spec(spec, _latent_ctx(tmp_path)))


def test_latent_upscale_rejects_missing_model(tmp_path: Path) -> None:
    ctx = _latent_ctx(tmp_path)
    (tmp_path / "latent_upscale_models" / "up.safetensors").unlink()
    assert "V33_LATENT_MODEL_MISSING" in _codes(validate_spec(_latent_spec(), ctx))


def test_latent_upscale_rejects_a_smaller_target(tmp_path: Path) -> None:
    spec = _latent_spec(
        latentUpscale={
            "enabled": True,
            "model": "up.safetensors",
            "stage1Steps": 6,
            "targetWidth": 320,
            "targetHeight": 192,
        }
    )
    assert "V33_LATENT_SIZE" in _codes(validate_spec(spec, _latent_ctx(tmp_path)))


def test_latent_upscale_rejects_windowed_mode(tmp_path: Path) -> None:
    spec = _latent_spec(memory={"windowFrames": 141})
    assert "V33_LATENT_WINDOW" in _codes(validate_spec(spec, _latent_ctx(tmp_path)))


@pytest.mark.parametrize("mode", ["dub", "storyboard", "long-video"])
def test_latent_upscale_blocks_incompatible_modes(tmp_path: Path, mode: str) -> None:
    spec = _latent_spec(mode=mode)
    assert "V33_LATENT_MODE" in _codes(validate_spec(spec, _latent_ctx(tmp_path)))


def test_latent_upscale_knots_are_sigma_boundaries(tmp_path: Path) -> None:
    # ``steps`` intervals need ``steps + 1`` boundary values: 8 steps -> 9 knots.
    nine = ",".join(["1.0"] * 9)
    spec = _latent_spec(sampling={"sampler": "euler", "steps": 8, "knots": nine})
    codes = _codes(validate_spec(spec, _latent_ctx(tmp_path)))
    assert "V33_LATENT_KNOTS" not in codes, codes


def test_latent_upscale_rejects_knots_equal_to_steps(tmp_path: Path) -> None:
    # Off-by-one regression: the engine reports "has 7 steps, expected 6+2=8".
    eight = ",".join(["1.0"] * 8)
    spec = _latent_spec(sampling={"sampler": "euler", "steps": 8, "knots": eight})
    assert "V33_LATENT_KNOTS" in _codes(validate_spec(spec, _latent_ctx(tmp_path)))


def test_latent_upscale_target_uses_a_legacy_size_expression(tmp_path: Path) -> None:
    # Older drafts carry ``output.size`` only; the base size must not be read as 0.
    spec = _latent_spec(
        output={"size": "960x544"},
        latentUpscale={
            "enabled": True,
            "model": "up.safetensors",
            "stage1Steps": 6,
            "targetWidth": 320,
            "targetHeight": 192,
        },
    )
    assert "V33_LATENT_SIZE" in _codes(validate_spec(spec, _latent_ctx(tmp_path)))


def test_latent_upscale_skips_target_size_when_following_the_source(tmp_path: Path) -> None:
    # ``--extend ...:soft`` with follow-source gets its base geometry from the
    # source clip, so a smaller explicit target is not provably wrong.
    spec = _latent_spec(
        output={"size": "960x544"},
        extendFollowSource=True,
        latentUpscale={
            "enabled": True,
            "model": "up.safetensors",
            "stage1Steps": 6,
            "targetWidth": 320,
            "targetHeight": 192,
        },
    )
    assert "V33_LATENT_SIZE" not in _codes(validate_spec(spec, _latent_ctx(tmp_path)))


def test_latent_upscale_requires_a_model(tmp_path: Path) -> None:
    spec = _latent_spec(
        latentUpscale={"enabled": True, "model": "", "stage1Steps": 6, "scale": 2}
    )
    assert "V33_LATENT_MODEL" in _codes(validate_spec(spec, _latent_ctx(tmp_path)))


def test_latent_upscale_rejects_inpaint_and_low_denoise(tmp_path: Path) -> None:
    spec = _latent_spec(inpaint={"canvas": True, "denoise": 0.5})
    codes = _codes(validate_spec(spec, _latent_ctx(tmp_path)))
    assert {"V33_LATENT_INPAINT", "V33_LATENT_DENOISE"} <= codes


def test_latent_upscale_rejects_extra_args_with_values(tmp_path: Path) -> None:
    spec = _latent_spec(advanced={"extraArgs": ["--canvas=1", "--mask=m.png"]})
    assert "V33_LATENT_EXTRA_FLAG" in _codes(validate_spec(spec, _latent_ctx(tmp_path)))


def test_latent_upscale_tolerates_bare_extend_entries(tmp_path: Path) -> None:
    spec = _latent_spec()
    spec["extend"] = ["x.mp4"]  # bypass normalization to model a hand-edited draft
    assert "V33_LATENT_EXTEND" in _codes(validate_spec(spec, _latent_ctx(tmp_path)))


def test_latent_upscale_guidance_off_is_not_a_warning(tmp_path: Path) -> None:
    spec = _latent_spec(
        sampling={"sampler": "euler", "steps": 8, "guidance": "off", "slg": "off"}
    )
    codes = _codes(validate_spec(spec, _latent_ctx(tmp_path)))
    assert "V33_LATENT_GUIDANCE" not in codes, codes


def test_latent_upscale_warns_on_live_guidance(tmp_path: Path) -> None:
    spec = _latent_spec(
        sampling={"sampler": "euler", "steps": 8, "guidance": "linear"}
    )
    issue = _issue(validate_spec(spec, _latent_ctx(tmp_path)), "V33_LATENT_GUIDANCE")
    assert issue["level"] == "warn"


def test_latent_upscale_capability_falls_back_to_version(tmp_path: Path) -> None:
    spec = _latent_spec()
    ctx = _latent_ctx(tmp_path)
    ctx.capabilities = {"version": "0.5.18", "flags": [], "subcommands": ["render"]}
    assert "V33_LATENT_UNSUPPORTED" in _codes(validate_spec(spec, ctx))
    ctx = _latent_ctx(tmp_path)
    ctx.capabilities = {"version": "0.5.22", "flags": [], "subcommands": ["render"]}
    assert "V33_LATENT_UNSUPPORTED" not in _codes(validate_spec(spec, ctx))


# -- unpruned Comfy-Org checkpoints (tela 0.5.21+) -------------------------


def _write_safetensors(path: Path, keys: list[str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    entries = {key: {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]} for key in keys}
    header = json.dumps(entries).encode()
    path.write_bytes(struct.pack("<Q", len(header)) + header + b"\0\0")
    return path


def _unpruned_ctx(
    tmp_path: Path,
    *,
    version: str = "0.5.22",
    partial: bool = False,
    with_adaln_lora: bool = False,
) -> tuple[ValidationContext, dict]:
    root = tmp_path / "models"
    keys = [
        "model.diffusion_model.time_embedder.proj_in.weight",
        "model.diffusion_model.token_refiner.final_norm.weight",
        "model.diffusion_model.condition_proj.weight",
    ]
    if partial:
        keys = keys[:1]
    _write_safetensors(root / "diffusion_models" / "unpruned.safetensors", keys)
    if with_adaln_lora:
        _write_safetensors(
            root / "loras" / "adaln.safetensors",
            ["blocks.0.adaln_proj.linear.lora_A.weight"],
        )
    model: dict = {"checkpoint": "unpruned.safetensors"}
    if with_adaln_lora:
        model["loras"] = [{"path": "adaln.safetensors"}]
    spec = _spec({"mode": "ref2va-multi", "model": model})
    return ValidationContext(models=scan_models(root), engine_version=version), spec


def test_unpruned_checkpoint_loads_on_0_5_21(tmp_path: Path) -> None:
    ctx, spec = _unpruned_ctx(tmp_path, version="0.5.21")
    codes = _codes(validate_spec(spec, ctx))
    assert "V22_CHECKPOINT_UNPRUNED_UNSUPPORTED" not in codes
    assert "V22_CHECKPOINT_UNLOADABLE" not in codes


def test_unpruned_checkpoint_blocks_on_old_engine(tmp_path: Path) -> None:
    ctx, spec = _unpruned_ctx(tmp_path, version="0.5.18")
    issues = validate_spec(spec, ctx)
    issue = _issue(issues, "V22_CHECKPOINT_UNPRUNED_UNSUPPORTED")
    assert issue["level"] == "block"
    assert issue["field"] == "model.checkpoint"
    assert "0.5.18" in issue["message"]
    assert "V22_CHECKPOINT_UNLOADABLE" not in _codes(issues)


def test_unpruned_checkpoint_unknown_version_is_not_blocked(tmp_path: Path) -> None:
    ctx, spec = _unpruned_ctx(tmp_path, version="")
    assert "V22_CHECKPOINT_UNPRUNED_UNSUPPORTED" not in _codes(validate_spec(spec, ctx))


def test_partial_comfy_export_is_still_unloadable(tmp_path: Path) -> None:
    ctx, spec = _unpruned_ctx(tmp_path, partial=True)
    issue = _issue(validate_spec(spec, ctx), "V22_CHECKPOINT_UNLOADABLE")
    assert issue["level"] == "block"


def test_unpruned_checkpoint_rejects_dwd_adapter(tmp_path: Path) -> None:
    ctx, spec = _unpruned_ctx(tmp_path)
    spec["model"]["dwdAdapter"] = "pi_h3_dwd.safetensors"
    issue = _issue(validate_spec(spec, ctx), "V22_UNPRUNED_DWD")
    assert issue["level"] == "block"
    assert issue["field"] == "model.dwdAdapter"


def test_unpruned_checkpoint_rejects_adaln_lora(tmp_path: Path) -> None:
    ctx, spec = _unpruned_ctx(tmp_path, with_adaln_lora=True)
    issue = _issue(validate_spec(spec, ctx), "V22_UNPRUNED_ADALN_LORA")
    assert issue["level"] == "block"
    assert issue["field"] == "model.loras.0.path"


def test_int8_checkpoint_with_bf16_quant_blocks(tmp_path: Path) -> None:
    root = tmp_path / "models"
    _write_safetensors(
        root / "diffusion_models" / "h3_int8.safetensors",
        ["adaln_t_table", "blocks.0.attn.qkv_proj.weight"],
    )
    spec = _spec(
        {
            "mode": "ref2va-multi",
            "model": {"checkpoint": "h3_int8.safetensors"},
            "quant": {"dit": "bf16"},
        }
    )
    issue = _issue(
        validate_spec(
            spec, ValidationContext(models=scan_models(root), engine_version="0.5.22")
        ),
        "V22_QUANT_CHECKPOINT_MISMATCH",
    )
    assert issue["level"] == "block"
    assert issue["fix"]["value"] == "int8"


def test_quant_family_mismatch_warns(tmp_path: Path) -> None:
    root = tmp_path / "models"
    _write_safetensors(
        root / "diffusion_models" / "h3_int8.safetensors",
        ["adaln_t_table", "blocks.0.attn.qkv_proj.weight"],
    )
    spec = _spec(
        {
            "mode": "ref2va-multi",
            "model": {"checkpoint": "h3_int8.safetensors"},
            "quant": {"dit": "w4a8"},
        }
    )
    issue = _issue(
        validate_spec(
            spec, ValidationContext(models=scan_models(root), engine_version="0.5.22")
        ),
        "V22_QUANT_CHECKPOINT_MISMATCH",
    )
    assert issue["level"] == "warn"
    assert issue["fix"]["value"] == "int8"


@pytest.mark.parametrize(
    ("filename", "dit", "expected"),
    [
        ("h3_int4.safetensors", "bf16", "w4a8"),
        ("h3_int4.safetensors", "int8", "w4a8"),
        ("h3_nvfp4.safetensors", "bf16", "nvfp4"),
    ],
)
def test_prequantized_family_rejects_foreign_compute(
    tmp_path: Path, filename: str, dit: str, expected: str
) -> None:
    root = tmp_path / "models"
    _write_safetensors(
        root / "diffusion_models" / filename,
        ["adaln_t_table", "blocks.0.attn.qkv_proj.weight"],
    )
    spec = _spec(
        {
            "mode": "ref2va-multi",
            "model": {"checkpoint": filename},
            "quant": {"dit": dit},
        }
    )
    issue = _issue(
        validate_spec(
            spec, ValidationContext(models=scan_models(root), engine_version="0.5.22")
        ),
        "V22_QUANT_CHECKPOINT_MISMATCH",
    )
    assert issue["level"] == "block"
    assert issue["fix"]["value"] == expected


def test_inpaint_requires_existing_canvas_and_mask(tmp_path: Path) -> None:
    canvas = tmp_path / "c.mp4"
    mask = tmp_path / "m.png"
    canvas.write_bytes(b"x")
    mask.write_bytes(b"x")
    spec = _spec({"mode": "inpaint", "inpaint": {"canvas": str(canvas), "mask": str(mask)}})
    codes = _codes(validate_spec(spec))
    assert not any(code.startswith("V34_") for code in codes), codes


def test_inpaint_image_frames_blocked_for_unprepared_spec(tmp_path: Path) -> None:
    canvas = tmp_path / "c.png"
    mask = tmp_path / "m.png"
    canvas.write_bytes(b"x")
    mask.write_bytes(b"x")
    # prepare_spec already collapses an image canvas to one frame, so the
    # defensive rule must stay silent for normalized specs.
    prepared = _spec(
        {
            "mode": "inpaint",
            "inpaint": {"canvas": str(canvas), "mask": str(mask)},
            "output": {"frames": 73},
        }
    )
    assert prepared["output"]["frames"] == 1
    assert "V34_INPAINT_IMAGE_FRAMES" not in _codes(validate_spec(prepared))

    # A hand-written / legacy spec can bypass normalization and reach the engine.
    raw = {
        "mode": "inpaint",
        "output": {"frames": 73},
        "inpaint": {"canvas": str(canvas), "mask": str(mask)},
    }
    issue = _issue(validate_spec(raw), "V34_INPAINT_IMAGE_FRAMES")
    assert issue["level"] == "block"
    assert issue["field"] == "output.frames"
    assert issue["message"] == "图片画布只能生成单帧"
    assert issue["hint"] == "把帧数设为 1，或改用视频画布。"


def test_inpaint_leftover_section_ignored_for_modes_without_flags(tmp_path: Path) -> None:
    """dub / replay / refmod builders never emit --canvas/--mask, so don't block them."""
    canvas = tmp_path / "c.png"
    mask = tmp_path / "m.png"
    canvas.write_bytes(b"x")
    mask.write_bytes(b"x")
    spec = {
        "mode": "dub",
        "inpaint": {"canvas": str(canvas), "mask": str(mask), "facefix": True},
    }
    prepared, _issues = prepare_spec(spec)
    codes = _codes(validate_spec(prepared))
    assert not any(code.startswith("V34_") for code in codes), codes


def test_inpaint_missing_and_kind_rules(tmp_path: Path) -> None:
    empty = _spec({"mode": "inpaint"})
    codes = _codes(validate_spec(empty))
    assert {"V34_INPAINT_CANVAS_REQUIRED", "V34_INPAINT_MASK_REQUIRED"} <= codes

    missing = _spec(
        {
            "mode": "inpaint",
            "inpaint": {"canvas": str(tmp_path / "missing.mp4"), "mask": str(tmp_path / "missing.png")},
        }
    )
    codes = _codes(validate_spec(missing))
    assert {"V34_INPAINT_CANVAS_MISSING", "V34_INPAINT_MASK_MISSING"} <= codes

    wrong = _spec(
        {
            "mode": "inpaint",
            "inpaint": {"canvas": str(tmp_path / "a.txt"), "mask": str(tmp_path / "m.jpg")},
        }
    )
    issues = validate_spec(wrong)
    assert _issue(issues, "V34_INPAINT_CANVAS_KIND")["field"] == "inpaint.canvas"
    mask_kind = _issue(issues, "V34_INPAINT_MASK_KIND")
    assert mask_kind["field"] == "inpaint.mask"
    assert "PNG" in mask_kind["hint"]


def test_facefix_conflicts_with_remake_and_keyframes(tmp_path: Path) -> None:
    canvas = tmp_path / "c.mp4"
    mask = tmp_path / "m.png"
    canvas.write_bytes(b"x")
    mask.write_bytes(b"x")
    spec = _spec(
        {
            "mode": "inpaint",
            "inpaint": {"canvas": str(canvas), "mask": str(mask), "facefix": True},
            "viggle": {"remake": True, "pins": "0"},
            "firstFrame": str(canvas),
        }
    )
    issues = [item for item in validate_spec(spec) if item["code"] == "V34_INPAINT_CONFLICT"]
    assert len(issues) == 3
    assert all(item["field"] == "inpaint.facefix" for item in issues)
    assert all(item["level"] == "block" for item in issues)


def test_inpaint_conflicts_with_controlnet_and_spectral(tmp_path: Path) -> None:
    canvas = tmp_path / "c.mp4"
    mask = tmp_path / "m.png"
    canvas.write_bytes(b"x")
    mask.write_bytes(b"x")
    spec = _spec(
        {
            "mode": "inpaint",
            "inpaint": {"canvas": str(canvas), "mask": str(mask)},
            "advanced": {"extraArgs": ["--controlnet", "x.safetensors", "--spectral=on"]},
        }
    )
    issues = [item for item in validate_spec(spec) if item["code"] == "V34_INPAINT_CONFLICT"]
    assert len(issues) == 2
    assert all(item["field"] == "advanced.extraArgs" for item in issues)


def test_non_inpaint_mode_canvas_kind_still_checked(tmp_path: Path) -> None:
    """A leftover inpaint.canvas on t2v is still argv-bound, so keep the type check."""
    spec = _spec({"mode": "t2v", "inpaint": {"canvas": str(tmp_path / "a.txt")}})
    assert "V34_INPAINT_CANVAS_KIND" in _codes(validate_spec(spec))


# ---------------------------------------------------------------------------
# Rule 35: blank prompt (tela: --prompt is missing)
#
# ``jobs.py`` writes ``assets/prompt.txt`` for every render and ``command.py``
# passes it as ``--prompt @<file>``. An empty or whitespace-only file makes tela
# 0.5.22 fail with "tela: --prompt is missing" (a *missing* file reports
# "cannot read … (not a regular file)" instead), so rule 35 blocks it before
# enqueue for every mode that emits --prompt.
# ---------------------------------------------------------------------------

BLANK_PROMPT = ["", "   ", " \n\t \r\n "]


@pytest.mark.parametrize("text", BLANK_PROMPT)
@pytest.mark.parametrize("mode", ["t2v", "i2v", "inpaint", "ref2va-multi", "long-video"])
def test_blank_prompt_blocks_every_render_mode(mode: str, text: str) -> None:
    spec = _spec({"mode": mode, "prompt": {"text": text}})
    issue = _issue(validate_spec(spec), "V35_PROMPT_REQUIRED")
    assert issue["level"] == "block"
    assert issue["field"] == "prompt.text"
    assert issue["ruleId"] == 35


@pytest.mark.parametrize("mode", ["storyboard", "refmod", "replay", "dub"])
def test_blank_prompt_is_ignored_by_promptless_modes(mode: str) -> None:
    spec = _spec(
        {
            "mode": mode,
            "prompt": {"text": ""},
            "storyboard": {"shots": [{"prompt": "a"}]},
            "refmod": {"outName": "hero"},
            "replay": {"from": "a.mp4"},
            "dub": {"source": "a.mp4"},
        }
    )
    assert "V35_PROMPT_REQUIRED" not in _codes(validate_spec(spec))


def test_filled_prompt_never_trips_rule_35() -> None:
    spec = _spec({"mode": "t2v", "prompt": {"text": "a cat"}})
    assert "V35_PROMPT_REQUIRED" not in _codes(validate_spec(spec))


def _ideogram(**raw) -> dict:
    base = {
        "mode": "ideogram",
        "model": {"checkpoint": "D:/models/ideogram_4.6_int8_convrot.safetensors"},
        "prompt": {"text": "A red ball on a wooden table"},
        "sampling": {"sampler": "euler", "steps": 12, "cfg": 1.0},
        "quant": {"dit": "int8", "text": "int8"},
    }
    base.update(raw)
    spec, _issues = prepare_spec(base)
    return spec


def test_ideogram_defaults_have_no_v36_issue() -> None:
    issues = validate_spec(_ideogram(), ValidationContext(engine_version="0.6.1"))
    assert not [issue for issue in issues if issue["code"].startswith("V36_")]


def test_ideogram_rejects_h3_only_sampling_and_prompt_fields() -> None:
    spec = _ideogram(
        sampling={"sampler": "dpmpp_2m", "steps": 12, "cfg": 4.0},
        prompt={"text": "A cat", "negative": "blurry"},
    )
    spec["sampling"]["sampler"] = "dpmpp_2m"
    spec["sampling"]["cfg"] = 4.0
    spec["prompt"]["negative"] = "blurry"
    codes = _codes(validate_spec(spec, ValidationContext(engine_version="0.6.1")))
    assert {"V36_SAMPLER", "V36_CFG", "V36_NEG_PROMPT"} <= codes
    # H3-only warnings (negative prompt at cfg<=1, six-section prompt) are not
    # duplicated for the image family.
    assert "V12_NEG_CFG" not in codes
    assert "V19_PICTURE_RANGE" not in codes


def test_ideogram_refs_are_images_and_capped_at_three() -> None:
    refs = [{"kind": "image", "path": f"D:/refs/{i}.png"} for i in range(3)]
    refs.append({"kind": "image", "path": "D:/refs/4.png"})
    refs.append({"kind": "video", "path": "D:/refs/a.mp4"})
    spec = _ideogram(refs=refs)
    issues = validate_spec(spec, ValidationContext(engine_version="0.6.1"))
    issue = _issue(issues, "V36_REFS")
    assert "最多 3 张" in issue["message"]
    assert "video" in issue["message"]


def test_ideogram_rejects_video_fields_left_over_from_another_mode() -> None:
    spec = _ideogram(
        firstFrame="D:/frames/a.png",
        extend=[{"path": "D:/x.mp4", "frames": 39, "at": -1, "noAudio": False, "soft": False}],
        refmods=[{"ref": "dama"}],
        sampling={"sampler": "euler", "steps": 12, "cfg": 1.0, "knots": "1,2", "guidance": "2.5"},
    )
    spec["audio"] = {"mode": "generate", "path": ""}
    spec["latentUpscale"]["enabled"] = True
    spec["latentUpscale"]["model"] = "up.safetensors"
    issues = validate_spec(spec, ValidationContext(engine_version="0.6.1"))
    codes = _codes(issues)
    assert "V36_VIDEO" in codes
    assert "V06_FIRSTLAST_REF_CONFLICT" not in codes
    assert "V30_" not in {code[:4] for code in codes}


def test_ideogram_size_bounds() -> None:
    spec = _ideogram(output={"aspect": "16:9", "megapixels": 16.82, "frames": 1})
    issue = _issue(
        validate_spec(spec, ValidationContext(engine_version="0.6.1")),
        "V36_SIZE",
    )
    assert "4096" in issue["message"]

    tiny = _ideogram(output={"width": 128, "height": 256, "frames": 1})
    tiny["output"].pop("aspect", None)
    tiny["output"].pop("megapixels", None)
    assert "V36_SIZE" in _codes(validate_spec(tiny, ValidationContext(engine_version="0.6.1")))

    wide = _ideogram(output={"width": 8192, "height": 1024, "frames": 1})
    wide["output"].pop("aspect", None)
    wide["output"].pop("megapixels", None)
    assert "V36_SIZE" in _codes(validate_spec(wide, ValidationContext(engine_version="0.6.1")))


def test_ideogram_follow_ref_size_skips_stored_size_bounds() -> None:
    """With a ref and followRefSize on, the command omits the stored size."""
    spec = _ideogram(
        refs=[{"kind": "image", "path": "D:/refs/a.png"}],
        ideogram={"snapback": "auto", "followRefSize": True},
        output={"aspect": "16:9", "megapixels": 16.82, "frames": 1},
    )
    codes = _codes(validate_spec(spec, ValidationContext(engine_version="0.6.1")))
    assert "V36_SIZE" not in codes


def test_ideogram_engine_gate_and_family_mismatch() -> None:
    old = validate_spec(_ideogram(), ValidationContext(engine_version="0.5.20"))
    assert "V36_ENGINE" in _codes(old)

    h3 = _ideogram(model={"checkpoint": "D:/models/minimax_h3_int4.safetensors"})
    assert "V36_FAMILY" in _codes(validate_spec(h3, ValidationContext(engine_version="0.6.1")))

    # An Ideogram checkpoint in a video mode is also a family mismatch.
    video = prepare_spec(
        {
            "mode": "t2v",
            "model": {"checkpoint": "D:/models/ideogram_4.6_int8_convrot.safetensors"},
        }
    )[0]
    assert "V36_FAMILY" in _codes(validate_spec(video, ValidationContext(engine_version="0.6.1")))


def test_ideogram_capability_false_blocks_on_engine() -> None:
    ctx = ValidationContext(
        engine_version="0.6.1",
        capabilities={"version": "0.6.1", "ideogram": False},
    )
    assert "V36_ENGINE" in _codes(validate_spec(_ideogram(), ctx))


def test_ideogram_quant_and_output_rules() -> None:
    spec = _ideogram(quant={"dit": "w4a8", "text": "int8"})
    assert "V36_DIT_QUANT" in _codes(validate_spec(spec, ValidationContext(engine_version="0.6.1")))

    bf16 = _ideogram(quant={"dit": "bf16", "text": "int8"})
    assert "V36_DIT_QUANT" in _codes(validate_spec(bf16, ValidationContext(engine_version="0.6.1")))

    named = _ideogram(output={"name": "poster.mp4", "frames": 1, "aspect": "1:1", "megapixels": 1.048576})
    named["output"]["format"] = "png"
    assert "V36_OUTPUT" in _codes(validate_spec(named, ValidationContext(engine_version="0.6.1")))


def test_ideogram_snapback_is_a_supported_flag() -> None:
    spec = _ideogram(
        refs=[{"kind": "image", "path": "D:/refs/a.png"}],
        ideogram={"snapback": "off", "followRefSize": True},
    )
    ctx = ValidationContext(
        engine_version="0.6.1",
        capabilities={
            "version": "0.6.1",
            # A real 0.5.22-like flag list: no --snapback in `render --help`.
            "flags": [
                "--checkpoint",
                "--ref",
                "--width",
                "--height",
                "--prompt",
                "--steps",
                "--sampler",
                "--cfg",
                "--quant",
                "--seed",
                "--name",
            ],
        },
    )
    assert "V27_FLAG_UNSUPPORTED" not in _codes(validate_spec(spec, ctx))


def test_ideogram_snapback_is_allowed_with_a_stale_h3_checkpoint() -> None:
    """The ideogram argv builder is chosen by mode, even when the family is h3."""
    spec = _ideogram(
        model={"checkpoint": "D:/models/minimax_h3_int4.safetensors"},
        refs=[{"kind": "image", "path": "D:/refs/a.png"}],
        ideogram={"snapback": "off"},
    )
    ctx = ValidationContext(
        engine_version="0.6.1",
        capabilities={
            "version": "0.6.1",
            # A real 0.5.22-like flag list: no --snapback in `render --help`.
            "flags": [
                "--checkpoint",
                "--ref",
                "--width",
                "--height",
                "--prompt",
                "--steps",
                "--sampler",
                "--cfg",
                "--quant",
                "--seed",
                "--name",
            ],
        },
    )
    codes = _codes(validate_spec(spec, ctx))
    assert "V36_FAMILY" in codes
    assert "V27_FLAG_UNSUPPORTED" not in codes


def test_ideogram_is_not_blocked_by_h3_checkpoint_loadable_rules(tmp_path: Path) -> None:
    """The H3 pruned/unpruned probe and fixed-name lookup must not run for ideogram4."""
    root = tmp_path / "models"
    diffusion = root / "diffusion_models"
    diffusion.mkdir(parents=True)
    entries = {
        "model.diffusion_model.embed_image_indicator.weight": {
            "dtype": "F16",
            "shape": [1],
            "data_offsets": [0, 2],
        },
        "model.diffusion_model.input_proj.weight": {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]},
    }
    header = json.dumps(entries).encode()
    (diffusion / "ideogram_4.6_int8_convrot.safetensors").write_bytes(
        struct.pack("<Q", len(header)) + header + b"\0\0"
    )
    # Wrong VAE filename + doctor disagreement: without the H3-subrule skip,
    # _rule_primary_root_roles would report V22_MODEL_NAME_MISMATCH.
    (root / "vae").mkdir()
    (root / "vae" / "wrong_name.safetensors").write_bytes(b"x" * 16)
    catalog = scan_models(root)
    spec = _ideogram(model={"checkpoint": "ideogram_4.6_int8_convrot.safetensors"})
    codes = _codes(
        validate_spec(
            spec,
            ValidationContext(
                engine_version="0.6.1",
                models=catalog,
                doctor_models={"dir": str(root), "textEncoder": True, "videoVaeDec": False},
            ),
        )
    )
    assert "V22_CHECKPOINT_UNPRUNED_UNSUPPORTED" not in codes
    assert "V22_CHECKPOINT_UNLOADABLE" not in codes
    assert "V22_MODEL_NAME_MISMATCH" not in codes
    assert not [code for code in codes if code.startswith("V36_")]


def test_storyboard_shot_cap_uses_the_engine_limit() -> None:
    shots65 = [{"prompt": f"shot {i}"} for i in range(65)]
    spec65 = _spec({"mode": "storyboard", "storyboard": {"shots": shots65}})
    shots64 = [{"prompt": f"shot {i}"} for i in range(64)]
    spec64 = _spec({"mode": "storyboard", "storyboard": {"shots": shots64}})

    old = _codes(validate_spec(spec65, ValidationContext(engine_version="0.5.22")))
    assert "V30_STORYBOARD_SHOT_CAP" not in old

    unknown = _codes(validate_spec(spec65))
    assert "V30_STORYBOARD_SHOT_CAP" not in unknown

    new = _codes(validate_spec(spec65, ValidationContext(engine_version="0.6.1")))
    assert "V30_STORYBOARD_SHOT_CAP" in new

    at_cap = _codes(validate_spec(spec64, ValidationContext(engine_version="0.6.1")))
    assert "V30_STORYBOARD_SHOT_CAP" not in at_cap

    # Version may arrive only through probed capabilities; that path must agree.
    caps = _codes(
        validate_spec(
            spec65,
            ValidationContext(capabilities={"version": "0.6.1", "flags": ["--shots"]}),
        )
    )
    assert "V30_STORYBOARD_SHOT_CAP" in caps


def test_primary_root_rule_downgrades_on_0_6_1(tmp_path: Path) -> None:
    """0.6.1 also searches COMFYUI_MODELS and the HF cache, so a primary-root
    filename mismatch may still resolve; the old hard block becomes a warning."""
    root = tmp_path / "models"
    (root / "diffusion_models").mkdir(parents=True)
    (root / "diffusion_models" / "minimax_h3_int4.safetensors").write_bytes(b"x" * 16)
    (root / "vae").mkdir()
    (root / "vae" / "wrong_name.safetensors").write_bytes(b"x" * 16)
    catalog = scan_models(root)
    doctor_models = {"dir": str(root), "textEncoder": True, "videoVaeDec": False}
    spec = _spec(
        {
            "mode": "t2v",
            "model": {"checkpoint": "minimax_h3_int4.safetensors"},
            "prompt": {"text": "hi"},
        }
    )
    old = validate_spec(
        spec,
        ValidationContext(
            engine_version="0.5.22", models=catalog, doctor_models=doctor_models
        ),
    )
    assert any(
        issue["code"] == "V22_MODEL_NAME_MISMATCH" and issue["level"] == "block"
        for issue in old
    )

    new = validate_spec(
        spec,
        ValidationContext(engine_version="0.6.1", models=catalog, doctor_models=doctor_models),
    )
    matches = [issue for issue in new if issue["code"] == "V22_MODEL_NAME_MISMATCH"]
    assert matches and all(issue["level"] == "warn" for issue in matches)
    assert all("COMFYUI_MODELS" in issue["hint"] for issue in matches)
    assert all("不跨根" not in issue["hint"] for issue in matches)


def test_primary_root_scope_downgrades_on_0_6_1(tmp_path: Path) -> None:
    """A text encoder sitting only in a secondary root becomes a warning."""
    primary = tmp_path / "primary"
    borrowed = tmp_path / "borrowed"
    (primary / "diffusion_models").mkdir(parents=True)
    (primary / "diffusion_models" / "minimax_h3_int4.safetensors").write_bytes(b"x" * 16)
    (primary / "vae").mkdir()
    (primary / "vae" / "minimax_h3_video_vae_int8_convrot.safetensors").write_bytes(
        b"x" * 16
    )
    (borrowed / "text_encoders").mkdir(parents=True)
    (borrowed / "text_encoders" / "qwen3vl_32b_minimax_h3_int8_convrot.safetensors").write_bytes(
        b"x" * 16
    )
    catalog = scan_models([primary, borrowed])
    doctor_models = {"dir": str(primary), "textEncoder": False, "videoVaeDec": True}
    spec = _spec(
        {
            "mode": "t2v",
            "model": {"checkpoint": "minimax_h3_int4.safetensors"},
            "prompt": {"text": "hi"},
        }
    )
    old = validate_spec(
        spec,
        ValidationContext(
            engine_version="0.5.22", models=catalog, doctor_models=doctor_models
        ),
    )
    old_matches = [issue for issue in old if issue["code"] == "V22_MODEL_ROOT_SCOPE"]
    assert old_matches and all(issue["level"] == "block" for issue in old_matches)

    new = validate_spec(
        spec,
        ValidationContext(engine_version="0.6.1", models=catalog, doctor_models=doctor_models),
    )
    new_matches = [issue for issue in new if issue["code"] == "V22_MODEL_ROOT_SCOPE"]
    assert new_matches and all(issue["level"] == "warn" for issue in new_matches)
    assert all("COMFYUI_MODELS" in issue["message"] for issue in new_matches)
    assert all("不跨根" not in issue["hint"] for issue in new_matches)
    assert all("不跨根" not in issue["message"] for issue in new_matches)


def _external_text_encoder(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    primary = tmp_path / "primary"
    comfy = tmp_path / "comfy"
    (primary / "diffusion_models").mkdir(parents=True)
    (primary / "diffusion_models" / "dit.safetensors").write_bytes(b"x" * 16)
    (primary / "vae").mkdir()
    (primary / "vae" / "minimax_h3_video_vae_fp16.safetensors").write_bytes(b"x" * 16)
    (comfy / "text_encoders").mkdir(parents=True)
    encoder = comfy / "text_encoders" / "qwen3vl_32b_custom.safetensors"
    encoder.write_bytes(b"x" * 16)
    return primary, comfy, encoder, comfy / "text_encoders"


def test_explicit_text_encoder_can_come_from_comfyui(tmp_path: Path) -> None:
    primary, comfy, encoder, _ = _external_text_encoder(tmp_path)
    catalog = scan_models([primary, comfy])
    doctor = _doctor(tmp_path, primary, textEncoder=False)
    spec = _spec(
        {
            "mode": "t2v",
            "model": {"checkpoint": "dit.safetensors", "textEncoder": str(encoder)},
            "prompt": {"text": "hi"},
        }
    )
    issues = validate_spec(spec, ValidationContext(models=catalog, doctor_models=doctor))
    codes = _codes(issues)
    assert "V22_MODEL_ROOT_SCOPE" not in codes
    assert "V22_MODEL_NAME_MISMATCH" not in codes
    assert "V22_MODEL_UNRESOLVABLE" not in codes


def test_text_encoder_still_blocks_without_an_explicit_selection(tmp_path: Path) -> None:
    primary, comfy, _, _ = _external_text_encoder(tmp_path)
    catalog = scan_models([primary, comfy])
    doctor = _doctor(tmp_path, primary, textEncoder=False)
    spec = _spec(
        {
            "mode": "t2v",
            "model": {"checkpoint": "dit.safetensors"},
            "prompt": {"text": "hi"},
        }
    )
    issue = _issue(
        validate_spec(spec, ValidationContext(models=catalog, doctor_models=doctor)),
        "V22_MODEL_ROOT_SCOPE",
    )
    assert issue["level"] == "block"
    assert "文本编码器" in issue["message"]


def test_missing_selected_text_encoder_blocks(tmp_path: Path) -> None:
    primary, comfy, _, _ = _external_text_encoder(tmp_path)
    catalog = scan_models([primary, comfy])
    spec = _spec(
        {
            "mode": "t2v",
            "model": {
                "checkpoint": "dit.safetensors",
                "textEncoder": "D:/comfy/text_encoders/missing.safetensors",
            },
            "prompt": {"text": "hi"},
        }
    )
    issue = _issue(
        validate_spec(spec, ValidationContext(models=catalog)),
        "V22_MODEL_MISSING",
    )
    assert issue["field"] == "model.textEncoder"
    assert issue["level"] == "block"
