from __future__ import annotations

from app.diagnose import diagnose


def test_oom_is_detected() -> None:
    result = diagnose(1, "CUDA out of memory. Tried to allocate 2.00 GiB")
    assert result["code"] == "JOB_OOM"
    assert "显存" in result["message"]
    assert result["hint"]


def test_missing_model() -> None:
    result = diagnose(2, "checkpoint not found: h3-image-int4.safetensors")
    assert result["code"] == "JOB_MODEL_MISSING"


def test_unsupported_gpu() -> None:
    result = diagnose(3, "GPU compute capability 7.5 is not supported")
    assert result["code"] == "JOB_GPU_UNSUPPORTED"


def test_missing_kernel_image_is_reported() -> None:
    result = diagnose(
        1,
        "tela: models\\qwen3vl\\kernels\\ops.cu:706: cudaGetLastError(): "
        "no kernel image is available for execution on the device",
    )
    assert result["code"] == "JOB_GPU_KERNEL_MISSING"
    assert "sm_75" in result["hint"] or "自编译" in result["hint"]


def test_old_driver() -> None:
    result = diagnose(4, "CUDA driver version is insufficient for CUDA runtime version")
    assert result["code"] == "JOB_DRIVER_OLD"


def test_ffmpeg_missing() -> None:
    result = diagnose(5, "ffmpeg not found in PATH")
    assert result["code"] == "JOB_FFMPEG_MISSING"


def test_corrupt_weights() -> None:
    result = diagnose(6, "safetensors: invalid header length")
    assert result["code"] == "JOB_WEIGHTS_CORRUPT"


def test_missing_file_is_not_reported_as_corrupt() -> None:
    # Regression: every "…not found: x.safetensors" path ends with the literal
    # "safetensors", which used to match the corruption rule and produced a
    # bogus 权重损坏 report for plain missing-file failures.
    result = diagnose(
        1,
        "tela: video VAE decoder not found: "
        "E:\\Workspace\\ComfyUI\\models\\vae\\minimax_h3_video_vae_int8_convrot.safetensors",
    )
    assert result["code"] == "JOB_VAE_MISSING"
    assert "损坏" not in result["message"]


def test_missing_vae_decoder_is_reported_as_missing() -> None:
    result = diagnose(
        1, "tela: video VAE decoder not found: C:\\m\\vae\\minimax_h3_video_vae_int8_convrot.safetensors"
    )
    assert result["code"] == "JOB_VAE_MISSING"
    assert result["hint"]


def test_missing_text_encoder_is_reported_as_missing() -> None:
    result = diagnose(
        1, "tela: text encoder not found: C:\\m\\text_encoders\\qwen3vl_32b_minimax_h3_int8_convrot.safetensors"
    )
    assert result["code"] == "JOB_TEXT_ENCODER_MISSING"


def test_missing_lora_is_reported_as_missing() -> None:
    result = diagnose(1, "tela: LoRA not found: C:\\m\\loras\\missing_lora.safetensors")
    assert result["code"] == "JOB_MODEL_MISSING"
    assert "损坏" not in result["message"]


def test_bad_argument() -> None:
    result = diagnose(2, "error: unexpected argument '--bogus' found")
    assert result["code"] == "JOB_BAD_ARGUMENT"


def test_permission_denied() -> None:
    result = diagnose(1, "PermissionError: [WinError 5] Access is denied")
    assert result["code"] == "JOB_PERMISSION"


def test_disk_full() -> None:
    result = diagnose(1, "OSError: [Errno 28] No space left on device")
    assert result["code"] == "JOB_DISK_FULL"


def test_unicode_translation_failure_is_reported_as_a_path_problem() -> None:
    # Win32 1113, surfaced verbatim by the engine when it enumerates an output
    # directory holding a name the ANSI code page cannot represent.
    result = diagnose(
        1,
        "tela: No mapping for the Unicode character exists in the target "
        "multi-byte code page.",
    )
    assert result["code"] == "JOB_PATH_UNENCODABLE"
    assert "文件名" in result["message"]
    assert result["hint"]


def test_unicode_rule_does_not_shadow_the_more_specific_rules() -> None:
    # Same exit code, different failure: these must keep their own diagnosis.
    assert diagnose(1, "ffmpeg not found")["code"] == "JOB_FFMPEG_MISSING"
    assert diagnose(1, "PermissionError: [WinError 5] Access is denied")["code"] == "JOB_PERMISSION"
    assert diagnose(1, "CUDA out of memory")["code"] == "JOB_OOM"
    # A real ffprobe/ffmpeg failure is not a code-page problem.
    assert diagnose(1, "tela: media: ffprobe failed (status 1)")["code"] == "JOB_FAILED"


UNICODE_LOG = (
    "model checkpoint=F:\\Workspace\\tela-models\\minimax_h3_hybrid_fl2va_ref2va_b25-49-int4.safetensors [tela]\n"
    "tela: No mapping for the Unicode character exists in the target multi-byte code page."
)


def test_0519_codepage_defect_is_reported_against_the_engine() -> None:
    # tela 0.5.19 ships <activeCodePage>UTF-8</activeCodePage> (upstream #260,
    # fixed by #262) and its nvidia-smi preflight then fails on a Chinese
    # Windows. Same 1113 text as the enumeration trap, different cause, so the
    # version has to decide which diagnosis the user gets.
    result = diagnose(1, UNICODE_LOG, "0.5.19")
    assert result["code"] == "JOB_ENGINE_CODEPAGE"
    assert "0.5.19" in result["message"]
    assert "0.5.18" in result["hint"]
    assert "260" in result["hint"]
    # It must not send the user off to rename files for an engine bug.
    assert "重命名" not in result["hint"]


def test_codepage_rule_only_applies_to_affected_versions() -> None:
    # 0.5.18 has no manifest, so the same text really is the output-directory
    # enumeration trap and must keep the path diagnosis.
    assert diagnose(1, UNICODE_LOG, "0.5.18")["code"] == "JOB_PATH_UNENCODABLE"
    assert diagnose(1, UNICODE_LOG, None)["code"] == "JOB_PATH_UNENCODABLE"
    # #262 reverts the manifest, so later builds are not affected.
    assert diagnose(1, UNICODE_LOG, "0.5.20")["code"] == "JOB_PATH_UNENCODABLE"
    assert diagnose(1, UNICODE_LOG, "0.6.0")["code"] == "JOB_PATH_UNENCODABLE"


def test_codepage_rule_needs_the_unicode_marker() -> None:
    # The version alone must not hijack unrelated failures on 0.5.19.
    assert diagnose(1, "CUDA out of memory", "0.5.19")["code"] == "JOB_OOM"
    assert diagnose(1, "ffmpeg not found", "0.5.19")["code"] == "JOB_FFMPEG_MISSING"
    assert diagnose(130, UNICODE_LOG, "0.5.19")["code"] == "JOB_CANCELLED"


def test_unknown_falls_back_with_exit_code() -> None:
    result = diagnose(9, "weird failure")
    assert result["code"] == "JOB_FAILED"
    assert "9" in result["message"]
    assert result["detail"].endswith("weird failure")


def test_cancelled_exit_code() -> None:
    assert diagnose(130, "")["code"] == "JOB_CANCELLED"


def test_cancelled_windows_exit_code() -> None:
    assert diagnose(3221225786, "")["code"] == "JOB_CANCELLED"


def test_empty_log_has_empty_detail() -> None:
    result = diagnose(1, "")
    assert result["detail"] == ""


def test_detail_is_truncated() -> None:
    result = diagnose(9, "x" * 8000)
    assert len(result["detail"]) <= 4000


def test_engine_missing_helper() -> None:
    from app.diagnose import engine_missing

    result = engine_missing()
    assert result["code"] == "JOB_ENGINE_MISSING"
    assert result["hint"]


def test_shots_missing_prompt_is_diagnosed() -> None:
    from app.diagnose import diagnose

    error = diagnose(1, "tela: --shots: shot 3 is missing a string 'prompt'", "0.5.18")
    assert error["code"] == "JOB_STORYBOARD_SHOT_INVALID"


def test_plain_prompt_error_is_not_a_storyboard_error() -> None:
    from app.diagnose import diagnose

    error = diagnose(1, "tela: --prompt is missing", "0.5.18")
    assert error["code"] != "JOB_STORYBOARD_SHOT_INVALID"


def test_empty_shots_array_keeps_the_generic_argument_diagnosis() -> None:
    """``--shots: expected a non-empty JSON array`` is not a per-shot problem."""
    from app.diagnose import diagnose

    error = diagnose(1, "tela: --shots: expected a non-empty JSON array of shots", "0.5.18")
    assert error["code"] != "JOB_STORYBOARD_SHOT_INVALID"


def test_storyboard_diagnosis_does_not_mask_the_oom_rule() -> None:
    from app.diagnose import diagnose

    error = diagnose(1, "CUDA out of memory. --shots: shot 2 is missing a string 'prompt'", "0.5.18")
    assert error["code"] == "JOB_OOM"


def test_unicode_translation_error_still_wins_over_a_shot_error() -> None:
    from app.diagnose import diagnose

    log = "No mapping for the Unicode character exists in the target multi-byte code page.\n" \
          "tela: --shots: shot 1 is missing a string 'prompt'"
    error = diagnose(1, log, "0.5.18")
    assert error["code"] == "JOB_PATH_UNENCODABLE"


def test_storyboard_shots_codepage_defect_is_its_own_diagnosis() -> None:
    # Measured on tela 0.5.18: the same 13-character Chinese prompt fails 3/3
    # through ``--shots`` while ``--prompt @file`` with that exact text passes.
    # The output directory is not involved, so the user must not be told to
    # change it.
    result = diagnose(1, UNICODE_LOG, "0.5.18", mode="storyboard")
    assert result["code"] == "JOB_SHOTS_PROMPT_CODEPAGE"
    assert "提示词" in result["message"]
    assert "--shots" in result["hint"]
    assert "--prompt" in result["hint"]
    assert "升级引擎" in result["hint"]
    assert "干净目录" not in result["hint"]
    assert "文件名" not in result["message"]
    assert result["detail"].endswith("target multi-byte code page.")


def test_shots_codepage_rule_needs_the_storyboard_mode() -> None:
    # The identical log outside storyboard mode is still the output-directory
    # enumeration trap and keeps its existing diagnosis.
    assert diagnose(1, UNICODE_LOG, "0.5.18", mode="t2v")["code"] == "JOB_PATH_UNENCODABLE"
    assert diagnose(1, UNICODE_LOG, "0.5.18", mode=None)["code"] == "JOB_PATH_UNENCODABLE"
    assert diagnose(1, UNICODE_LOG, "0.5.18")["code"] == "JOB_PATH_UNENCODABLE"


def test_0519_engine_defect_is_not_relabelled_as_a_shots_prompt_bug() -> None:
    # 0.5.19 has its own 1113 (activeCodePage / nvidia-smi) whose remedy is a
    # rollback, not a rewording. It must keep winning even for storyboards.
    for mode in ("storyboard", "t2v", None):
        result = diagnose(1, UNICODE_LOG, "0.5.19", mode=mode)
        assert result["code"] == "JOB_ENGINE_CODEPAGE", mode
        assert "0.5.18" in result["hint"]


def test_storyboard_failure_for_an_unrelated_reason_is_not_relabelled() -> None:
    assert diagnose(1, "CUDA out of memory", mode="storyboard")["code"] == "JOB_OOM"
    assert diagnose(1, "ffmpeg not found", mode="storyboard")["code"] == "JOB_FFMPEG_MISSING"
    assert (
        diagnose(1, "tela: --shots: shot 3 is missing a string 'prompt'", mode="storyboard")["code"]
        == "JOB_STORYBOARD_SHOT_INVALID"
    )
    assert diagnose(130, UNICODE_LOG, mode="storyboard")["code"] == "JOB_CANCELLED"


def test_fixed_engines_are_not_told_to_reword_their_shots() -> None:
    # 0.5.19 fixed the --shots UTF-8 handling (#212/#216); the verified 0.5.22
    # render of the same 13-character prompt succeeds. A 1113 on a newer engine
    # is therefore the generic path trap, not the old prompt bug.
    for version in ("0.5.20", "0.5.22"):
        result = diagnose(1, UNICODE_LOG, version, mode="storyboard")
        assert result["code"] == "JOB_PATH_UNENCODABLE", version
        assert "--shots" not in result.get("hint", "")


def test_unpruned_checkpoint_failures_get_actionable_codes() -> None:
    old = diagnose(
        1, "tela: no tensor model.diffusion_model.adaln_t_table", "0.5.18"
    )
    assert old["code"] == "JOB_UNPRUNED_ENGINE"
    assert "0.5.21" in old["hint"]

    feature = diagnose(
        1,
        "x.safetensors: LoRA targets diffusion_model.blocks.0.adaln_proj.linear, "
        "which requires a pruned H3 checkpoint",
        "0.5.22",
    )
    assert feature["code"] == "JOB_UNPRUNED_FEATURE"
    assert "tela quantize" in feature["hint"]


def test_unpruned_rules_do_not_shadow_corruption_or_missing_models() -> None:
    assert diagnose(1, "safetensors: invalid header length")["code"] == "JOB_WEIGHTS_CORRUPT"
    assert diagnose(1, "checkpoint not found: x.safetensors")["code"] == "JOB_MODEL_MISSING"


PROMPT_MISSING_LOG = """\
tela: --prompt is missing
usage: tela render [options]
  --prompt <file>       prompt text file
  --shots <file>        storyboard shots
"""


def test_blank_prompt_file_is_diagnosed_as_prompt_missing() -> None:
    result = diagnose(2, PROMPT_MISSING_LOG, "0.5.22")
    assert result["code"] == "JOB_PROMPT_MISSING"
    assert result["message"] == "提示词为空，引擎拒绝渲染"
    assert result["hint"] == "在提示词卡里填写内容后重试；只含空格/换行的提示词同样算空。"
    assert "--prompt is missing" in result["detail"]


def test_prompt_missing_rule_does_not_collide_with_shots_mappings() -> None:
    # A real unreadable prompt file is a different error and must not be
    # relabelled as a blank prompt.
    unreadable = diagnose(
        1, "tela: prompt: cannot read C:\\tmp\\prompt.txt (not a regular file)", "0.5.22"
    )
    assert unreadable["code"] != "JOB_PROMPT_MISSING"
    shots = diagnose(1, "tela: --shots: shot 3 is missing a string 'prompt'", "0.5.22")
    assert shots["code"] == "JOB_STORYBOARD_SHOT_INVALID"

