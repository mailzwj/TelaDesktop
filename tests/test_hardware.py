"""Hardware readiness: the driver/CUDA floor must actually compare CUDA values."""

from __future__ import annotations

from app.hardware import GpuInfo, evaluate, max_cuda_for_driver
from app.util import cuda_key


def _gpu(driver: str, cc: float = 8.6) -> GpuInfo:
    return GpuInfo(
        present=True,
        name="RTX 3060",
        driver=driver,
        memory_mb=12288,
        compute_cap=cc,
        source="test",
    )


def test_cuda_key_keeps_two_part_versions_comparable() -> None:
    # version_key() would map every one of these to (0, 0, 0).
    assert cuda_key("12.6") < cuda_key("12.8") < cuda_key("13.0") < cuda_key("13.4.1")
    assert cuda_key("CUDA 13.0") == (13, 0, 0)
    assert cuda_key("") == (0, 0, 0)


def test_driver_below_the_cuda_floor_blocks() -> None:
    readiness = evaluate(_gpu("525.60"))

    assert readiness.supported is False
    assert readiness.level == "block"
    assert any("需要 12.8" in reason for reason in readiness.reasons)


def test_cu128_driver_is_supported() -> None:
    readiness = evaluate(_gpu("572.16"))

    assert readiness.supported is True
    assert readiness.level == "ok"
    assert "CUDA 12.8" in readiness.detail


def test_cu134_driver_is_supported() -> None:
    readiness = evaluate(_gpu("580.97"))

    assert readiness.supported is True
    assert max_cuda_for_driver("580.97") == "13.0"
    assert "CUDA 13.0" in readiness.detail


def test_rtx20_gets_the_self_compiled_kernel_note() -> None:
    gpu = GpuInfo(
        present=True,
        name="NVIDIA GeForce RTX 2060",
        driver="580.97",
        memory_mb=6144,
        compute_cap=7.5,
        source="test",
    )

    assert gpu.is_rtx20 is True
    assert "自编译" in evaluate(gpu).detail


def test_gtx16_shares_sm75_but_gets_no_rtx20_note() -> None:
    # GTX 16-series is also Turing/sm_75 but not an RTX 20 card, so the reminder
    # must stay away from it as well.
    gpu = GpuInfo(
        present=True,
        name="NVIDIA GeForce GTX 1660 SUPER",
        driver="580.97",
        memory_mb=6144,
        compute_cap=7.5,
        source="test",
    )

    assert gpu.is_rtx20 is False
    assert "自编译" not in evaluate(gpu).detail


def test_non_rtx20_architectures_get_no_note() -> None:
    for cc, name in ((8.6, "RTX 3060"), (8.9, "RTX 4090"), (12.0, "RTX 5090")):
        readiness = evaluate(
            GpuInfo(
                present=True,
                name=name,
                driver="580.97",
                memory_mb=16384,
                compute_cap=cc,
                source="test",
            )
        )
        assert "自编译" not in readiness.detail
