from __future__ import annotations

from app.command import format_latent_upscaler
from app.estimate import estimate_job, format_seconds


def _spec(frames: int = 73, width: int = 1280, height: int = 704, steps: int = 25, prefer: str = "w4a8") -> dict:
    return {
        "output": {"frames": frames, "width": width, "height": height, "seed": 1},
        "sampling": {"steps": steps},
        "quant": {"dit": prefer},
    }


def test_estimate_scales_with_frames() -> None:
    short = estimate_job(_spec(frames=73))
    long = estimate_job(_spec(frames=158))
    assert short["vramPeakMb"] > 0 and short["seconds"] > 0
    assert long["seconds"] > short["seconds"]
    assert long["vramPeakMb"] >= short["vramPeakMb"]


def test_estimate_scales_with_steps_and_pixels() -> None:
    base = estimate_job(_spec())
    slower = estimate_job(_spec(steps=50))
    bigger = estimate_job(_spec(width=1920, height=1080))
    assert slower["seconds"] > base["seconds"]
    assert bigger["seconds"] > base["seconds"]
    assert bigger["vramPeakMb"] > base["vramPeakMb"]


def test_estimate_precision_changes_weights() -> None:
    low = estimate_job(_spec(prefer="w4a4"))
    high = estimate_job(_spec(prefer="bf16"))
    assert high["vramPeakMb"] > low["vramPeakMb"]


def test_estimate_flags_overflow_against_limit() -> None:
    tiny = estimate_job(_spec(), vram_limit_mb=4096)
    assert tiny["level"] in {"tight", "block"}
    assert any("显存" in note for note in tiny["notes"])

    huge = estimate_job(_spec(), vram_limit_mb=98304)
    assert huge["level"] == "ok"


def test_estimate_always_mentions_it_is_an_estimate() -> None:
    result = estimate_job(_spec())
    assert any("估算" in note for note in result["notes"])
    assert result["basis"]["frames"] == 73


def test_estimate_survives_garbage() -> None:
    result = estimate_job({"output": {"frames": "x", "width": None}, "sampling": {}, "quant": {}})
    assert result["vramPeakMb"] > 0
    assert result["seconds"] > 0


def test_unsupported_gpu_downgrades_the_level() -> None:
    """A card with the VRAM but not a whitelisted architecture (issue #1, P2).

    Grading on memory alone reported ``ok`` on an unsupported-arch card, which
    reads as "almost enough" instead of "cannot run at all".
    """
    roomy = estimate_job(_spec(), vram_limit_mb=8192)
    assert roomy["level"] == "ok"

    blocked = estimate_job(_spec(), vram_limit_mb=8192, gpu_supported=False)
    assert blocked["level"] == "block"
    assert any("架构" in note for note in blocked["notes"])
    # The numbers are still reported: they stay useful for comparison.
    assert blocked["vramPeakMb"] == roomy["vramPeakMb"]
    assert blocked["seconds"] == roomy["seconds"]


def test_supported_gpu_keeps_the_memory_grade() -> None:
    """``gpu_supported=True``/``None`` must not change the existing behaviour."""
    for supported in (True, None):
        result = estimate_job(_spec(), vram_limit_mb=4096, gpu_supported=supported)
        assert result["level"] in {"tight", "block"}
        assert not any("架构" in note for note in result["notes"])


def test_latent_upscale_changes_time_and_peak_vram() -> None:
    base = _spec(frames=73, width=960, height=544, steps=8)
    split = {
        **base,
        "latentUpscale": {
            "enabled": True,
            "model": "up.safetensors",
            "stage1Steps": 6,
            "scale": 2,
            "targetWidth": 1920,
            "targetHeight": 1088,
        },
    }

    plain = estimate_job(base)
    lifted = estimate_job(split)

    assert lifted["seconds"] > plain["seconds"]
    assert lifted["vramPeakMb"] > plain["vramPeakMb"]
    assert lifted["basis"]["latentUpscale"] is True
    assert lifted["basis"]["stage1Steps"] == 6
    assert any("SelfLift" in note for note in lifted["notes"])


def test_latent_upscale_keeps_the_existing_numbers_when_disabled() -> None:
    base = _spec(frames=73, width=960, height=544, steps=8)
    disabled = {
        **base,
        "latentUpscale": {
            "enabled": False,
            "model": "",
            "stage1Steps": 0,
            "scale": 2,
            "targetWidth": 0,
            "targetHeight": 0,
            "splitSigma": None,
        },
    }
    assert estimate_job(disabled)["vramPeakMb"] == estimate_job(base)["vramPeakMb"]
    assert estimate_job(disabled)["seconds"] == estimate_job(base)["seconds"]


def test_latent_upscale_scale_path_matches_the_snapped_target() -> None:
    spec = {
        **_spec(frames=73, width=960, height=544, steps=8),
        "latentUpscale": {
            "enabled": True,
            "model": "up.safetensors",
            "stage1Steps": 6,
            "scale": 2,
            "targetWidth": 0,
            "targetHeight": 0,
        },
    }

    result = estimate_job(spec)

    assert result["basis"]["targetMegapixels"] == 2.09
    assert format_latent_upscaler(spec).endswith(":x2")


def test_latent_upscale_stage1_is_monotonic() -> None:
    def seconds(stage1: int) -> int:
        spec = {
            **_spec(frames=73, width=960, height=544, steps=8),
            "latentUpscale": {
                "enabled": True,
                "model": "up.safetensors",
                "stage1Steps": stage1,
                "scale": 2,
                "targetWidth": 1920,
                "targetHeight": 1088,
            },
        }
        return estimate_job(spec)["seconds"]

    timings = [seconds(stage1) for stage1 in range(1, 8)]

    assert timings == sorted(timings, reverse=True)
    assert timings[0] > timings[-1]


def test_latent_upscale_does_not_claim_a_disabled_or_invalid_split() -> None:
    base = _spec(frames=73, width=960, height=544, steps=8)
    plain = estimate_job(base)
    invalid = (
        # Enabled but no checkpoint: argv would not carry a selflift token.
        {"enabled": True, "model": "", "stage1Steps": 6, "scale": 2, "targetWidth": 1920, "targetHeight": 1088},
        # No stage-1 step at all.
        {"enabled": True, "model": "up.safetensors", "stage1Steps": 0, "scale": 2, "targetWidth": 1920, "targetHeight": 1088},
        # Stage-1 eats every step, leaving no stage 2.
        {"enabled": True, "model": "up.safetensors", "stage1Steps": 8, "scale": 2, "targetWidth": 1920, "targetHeight": 1088},
        {"enabled": True, "model": "up.safetensors", "stage1Steps": 99, "scale": 2, "targetWidth": 1920, "targetHeight": 1088},
    )
    for up in invalid:
        result = estimate_job({**base, "latentUpscale": up})
        assert result["basis"]["latentUpscale"] is False
        assert result["basis"]["stage1Steps"] == 8
        assert not any("SelfLift" in note for note in result["notes"])
        assert result["seconds"] == plain["seconds"]
        assert result["vramPeakMb"] == plain["vramPeakMb"]


def test_latent_upscale_does_not_claim_a_split_without_a_step_count() -> None:
    spec = {
        "output": {"frames": 73, "width": 960, "height": 544, "seed": 1},
        "sampling": {"steps": 0},
        "quant": {"dit": "w4a8"},
        "latentUpscale": {
            "enabled": True,
            "model": "up.safetensors",
            "stage1Steps": 6,
            "scale": 2,
            "targetWidth": 1920,
            "targetHeight": 1088,
        },
    }

    assert format_latent_upscaler(spec) == ""
    result = estimate_job(spec)

    assert result["basis"]["latentUpscale"] is False
    assert not any("SelfLift" in note for note in result["notes"])


def test_format_seconds() -> None:
    assert format_seconds(9) == "9s"
    assert format_seconds(204) == "3m24s"
    assert format_seconds(3700) == "1h01m"


def test_ideogram_estimate_uses_its_own_weight_table() -> None:
    base = {
        "output": {"frames": 1, "width": 1024, "height": 1024, "seed": 1},
        "sampling": {"steps": 12},
        "quant": {"dit": "int8"},
    }
    ideogram = estimate_job({**base, "mode": "ideogram"})
    h3 = estimate_job({**base, "mode": "t2v"})

    assert ideogram["vramPeakMb"] > h3["vramPeakMb"]
    assert any("Ideogram" in note for note in ideogram["notes"])
    assert ideogram["basis"]["steps"] == 12
