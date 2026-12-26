"""Rough VRAM / wall-clock estimates for a spec.

Deliberately heuristic: the goal is to warn before a run, not to be exact. The
numbers are labelled as estimates everywhere they surface; when the model or
engine lacks data we return a coarse value with a note instead of inventing
precision.
"""

from __future__ import annotations

import math
from typing import Any

# Per-precision DiT weight footprint in GB (INT4 quantized ~3 GB for the 12B class).
_DIT_WEIGHT_GB = {
    "w4a8": 3.0,
    "w4a4": 2.7,
    "nvfp4": 2.7,
    "nvfp4a8": 2.9,
    "int8": 5.2,
    "bf16": 9.5,
}
_DEFAULT_WEIGHT_GB = 6.0

# Ideogram 4.6 DiT weights (int8-convrot / native bf16). The Qwen3-VL-8B text
# encoder (8.8 / 16.4 GB) and Flux.2 VAE are additional; the note says so.
_IDEOGRAM_WEIGHT_GB = {"int8": 9.0, "bf16": 18.0}

# Seconds per (step * frame * megapixel). Fitted very loosely to the H3 family.
_SECONDS_PER_STEP_FRAME_MP = 0.11


def _int(value: Any, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return number if number > 0 else default


def estimate_job(
    spec: dict[str, Any],
    *,
    vram_limit_mb: int | None = None,
    gpu_supported: bool | None = None,
) -> dict[str, Any]:
    """Rough VRAM / wall-clock estimate.

    ``gpu_supported=False`` means the detected GPU is outside the supported
    architecture list. Memory alone then says nothing useful — a 2070 SUPER has
    enough VRAM for the default spec, so grading on the limit alone would report
    a green ``ok`` on a machine that can never render. The estimate is reported
    but its level is downgraded so the UI cannot read as "nearly there".
    """
    out = spec.get("output") or {}
    sampling = spec.get("sampling") or {}
    quant = spec.get("quant") or {}

    frames = _int(out.get("frames"), 1)
    width = _int(out.get("width"), 1280)
    height = _int(out.get("height"), 704)
    steps = _int(sampling.get("steps"), 25)
    megapixels = max(0.05, (width * height) / 1_000_000)
    up = spec.get("latentUpscale") or {}
    model = str(up.get("model") or "").strip()
    raw_stage1 = _int(up.get("stage1Steps"), 0)
    # Mirror ``format_latent_upscaler``: an enabled flag alone does not mean argv
    # gets a selflift token, so only claim the split when the command is valid.
    # ``raw_steps`` matches what argv sees (no estimator default): a zero step
    # count makes the token vanish, so the estimate must not claim one either.
    raw_steps = _int(sampling.get("steps"), 0)
    latent_on = bool(up.get("enabled")) and bool(model) and 0 < raw_stage1 < raw_steps
    stage1 = raw_stage1 if latent_on else steps
    target_mp = megapixels
    target_w = width
    target_h = height
    if latent_on:
        from .command import effective_output_size  # local import avoids module-cycle surprises

        try:
            tw, th = effective_output_size(spec)
        except (OverflowError, TypeError, ValueError):
            tw, th = 0, 0
        if tw > 0 and th > 0:
            target_w, target_h = tw, th
            target_mp = max(0.05, (tw * th) / 1_000_000)

    precision = str(quant.get("dit") or "").strip().lower()
    is_ideogram = str(spec.get("mode") or "") == "ideogram"
    if is_ideogram:
        weight_gb = _IDEOGRAM_WEIGHT_GB.get(precision, 9.0)
    else:
        weight_gb = _DIT_WEIGHT_GB.get(precision, _DEFAULT_WEIGHT_GB)

    # Activations grow with pixels; video keeps a latent window resident instead
    # of the whole clip, so the frame term saturates hard. Peak is at the
    # stage-2 target.
    if frames <= 1:
        activation_gb = 1.4 * target_mp
    else:
        window = min(frames, 17)
        activation_gb = (1.4 + 0.8 * (window / 17)) * target_mp

    overhead_gb = 1.3  # CUDA context, decoders, fragmentation
    # ~691 MB 3D-conv checkpoint, rounded up.
    upscaler_gb = 0.7 if latent_on else 0.0
    vram_gb = weight_gb + activation_gb + upscaler_gb + overhead_gb

    stage2 = max(0, steps - stage1)
    sampling_mp = stage1 * megapixels + stage2 * target_mp
    seconds = _SECONDS_PER_STEP_FRAME_MP * max(1, frames) * sampling_mp
    if frames > 1:
        # Decode/encode pass at the end is not proportional to step count.
        seconds += 0.35 * frames * target_mp
    else:
        seconds += 2.0

    notes: list[str] = []
    if latent_on:
        notes.append(
            f"SelfLift 两段式：首段 {stage1} 步 @ {width}x{height}，"
            f"目标 {stage2} 步 @ {target_w}x{target_h}"
        )
        notes.append("SelfLift 省时间不省显存，峰值按目标分辨率估算")
    if is_ideogram:
        if precision not in _IDEOGRAM_WEIGHT_GB:
            notes.append("未知 Ideogram 量化档位，按 int8 估算")
        notes.append(
            "Ideogram 4.6 权重按 DiT 计（另需 Qwen3-VL-8B 文本编码器与 Flux.2 VAE）；"
            "耗时沿用 H3 公式，仅供参考"
        )
    elif precision not in _DIT_WEIGHT_GB:
        notes.append("未知量化档位，按 bf16 与 INT4 之间估算")
    if vram_limit_mb and vram_limit_mb > 0:
        limit_gb = vram_limit_mb / 1024
        if vram_gb > limit_gb:
            notes.append(f"估算峰值 {vram_gb:.1f} GB 超过显存 {limit_gb:.0f} GB，可能 OOM")
        elif vram_gb > limit_gb * 0.85:
            notes.append(f"估算峰值 {vram_gb:.1f} GB 接近显存上限 {limit_gb:.0f} GB")
    notes.append("估算值，实际取决于引擎实现、采样器与显存碎片")

    level = "ok"
    if vram_limit_mb and vram_limit_mb > 0:
        ratio = vram_gb / (vram_limit_mb / 1024)
        level = "block" if ratio > 1 else ("tight" if ratio > 0.85 else "ok")
    if gpu_supported is False:
        # Architecture beats memory: an unsupported GPU cannot run regardless of
        # how much VRAM it has, so never let the memory grade stand alone.
        level = "block"
        notes.append("当前 GPU 架构不在 tela 支持范围，显存估算仅供参考，无法出片")

    return {
        "vramPeakMb": int(math.ceil(vram_gb * 1024)),
        "seconds": int(math.ceil(seconds)),
        "level": level,
        "notes": notes,
        "basis": {
            "frames": frames,
            "megapixels": round(megapixels, 2),
            "steps": steps,
            "precision": precision or "unknown",
            "latentUpscale": latent_on,
            "stage1Steps": stage1,
            "targetMegapixels": round(target_mp, 2),
        },
    }


def format_seconds(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds}s"
    minutes, rest = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m{rest:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h{minutes:02d}m"
