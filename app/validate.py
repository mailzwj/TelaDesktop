"""Authoritative hard-constraint validation for render specs."""

from __future__ import annotations

import math
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from .command import base_output_size, build_args, normalize_shots, storyboard_supports_chain
from .inpaint import CANVAS_SUFFIXES, MASK_SUFFIXES, canvas_is_image
from .models import (
    DIT_LAYOUT_PRUNED,
    DIT_LAYOUT_UNPRUNED,
    DIT_LAYOUT_UNSUPPORTED,
    ENGINE_FIXED_ASSETS,
    ROLE_DIRS,
    find_model,
    infer_precision,
    lora_targets_adaln,
    missing_models,
    read_checkpoint_family,
    read_dit_layout,
)
from .refmods import (
    DTYPES as REFMOD_DTYPES,
    MAX_DESCRIPTION as MAX_REFMOD_DESCRIPTION,
    MAX_REFMOD_FRAMES,
    MAX_REFMOD_SECONDS,
    clean_name as refmod_name,
    target_path as refmod_target_path,
)
from .spec import (
    FRAMES_PER_SECOND,
    IDEOGRAM_MODE,
    MODE_META,
    frames_for_duration,
    make_issue,
    normalize_size_expr,
    snap_dimension,
    storyboard_max_shots,
)
from .util import cuda_key, version_key

MIN_CUDA = "12.8"
SUPPORTED_SM = {"sm_75", "sm_86", "sm_89", "sm_120", "sm_121"}
BLACKWELL = {"sm_120", "sm_121"}
TURING_MIN_ENGINE = (0, 5, 20)
IDEOGRAM_MIN_ENGINE = (0, 5, 21)
IDEOGRAM_MAX_REFS = 3
IDEOGRAM_MIN_SIDE = 256
IDEOGRAM_MAX_SIDE = 8192
IDEOGRAM_MAX_PIXELS = 4096 * 4096
IDEOGRAM_MAX_ASPECT = 6.0
IDEOGRAM_ALLOWED_QUANT = frozenset({"", "int8", "bf16"})
FAMILY_H3 = "h3"
FAMILY_IDEOGRAM = "ideogram4"
SIX_SECTIONS = (
    "subject_definitions",
    "summary",
    "retention_analysis",
    "detailed_description",
    "overall_soundscape",
    "non_diegetic_music",
)
BASE_SECTIONS = (
    "integrated_multimodal_description",
    "overall_soundscape",
    "non_diegetic_music",
)
BASE_PROMPT_MODES = frozenset({"t2v", "pih3-fast", "i2v", "fl2va-keyframes"})
# ``build_args`` may emit flags that ``tela --help`` does not advertise. They are
# still valid, so they must not fail rule 27 just because capability detection
# did not see them.
HIDDEN_FLAGS = {
    "--spark",
    "--spark-topk",
    "--spark-warmup",
    "--spark-min-rows",
    "--step-cache",
    "--step-cache-thresh",
    "--encode-cache",
    "--latent-upscaler",
}
SHIFT_RE = re.compile(r"^\d+(?:\.\d+)?/\d+(?:\.\d+)?$")
PICTURE_RE = re.compile(r"<Picture\s+(\d+)>", re.I)
DIALOGUE_RE = re.compile(r"(说话|唱歌|开口|台词|says|sings|dialogue)", re.I)
# tela 0.5.21 added load-time rank-8 AdaLN projection, which is what makes a
# Comfy-Org *unpruned* H3 checkpoint loadable. Older builds die on the missing
# ``adaln_t_table`` tensor.
UNPRUNED_MIN_ENGINE = (0, 5, 21)
# Checkpoint family -> the compute format the engine's default expects. INT4
# files are W4A8 compute; the unpruned Comfy-Org set is BF16 or INT8.
_DIT_QUANT_FOR_PRECISION = {
    "int4": "w4a8",
    "w4a8": "w4a8",
    "w4a4": "w4a4",
    "int8": "int8",
    "bf16": "bf16",
    "nvfp4": "nvfp4",
    "nvfp4a8": "nvfp4a8",
}
_NO_CHECKPOINT_QUANT_MODES = frozenset({"refmod", "quantize"})


@dataclass
class ValidationContext:
    hardware: dict[str, Any] | None = None
    models: dict[str, Any] | None = None
    capabilities: dict[str, Any] | None = None
    # Active tela version. Kept separate from ``capabilities`` because the
    # enqueue path must not spawn ``tela --help``; the version alone (state.json)
    # is enough to gate features such as unpruned checkpoints (0.5.21+).
    engine_version: str = ""
    serve_running: bool = False
    output_dir: Path | None = None
    extra_allowed_flags: set[str] = field(default_factory=set)
    # ``tela doctor``'s own view of the model root. It resolves the exact
    # filenames the engine will open (video VAE, text encoder, image VAE) and
    # honours TELA_MODELS, so it is the only source that can tell a *wrong
    # filename* from a *missing role*. The catalog cannot: it lists whatever is
    # there, and a file named differently still looks like a present role.
    doctor_models: dict[str, Any] | None = None
    # Manifest-driven download plan (M3): which needed models are absent. A
    # missing *required* model offers a one-click download instead of sending the
    # user hunting for a file name.
    downloads: dict[str, Any] | None = None
    model_family: str = FAMILY_H3


@lru_cache(maxsize=64)
def _probe_checkpoint_family(path_text: str, _mtime_ns: int, _size: int) -> str | None:
    """Header probe memoized by path + mtime + size (design D5).

    ``resolve_model_family`` runs on every debounced validation pass; re-reading
    the same multi-GB checkpoint's header each time would be wasted work. The
    stat values in the key make a replaced file miss the cache.
    """
    try:
        return read_checkpoint_family(Path(path_text))
    except (OSError, ValueError):
        return None


def resolve_model_family(spec: dict[str, Any], ctx: ValidationContext) -> str:
    """Which model family this spec's checkpoint belongs to.

    The selected checkpoint is authoritative: the catalog's scan metadata first,
    then the conventional filename, then the file header. An ideogram mode with
    an empty checkpoint stays ``ideogram4`` so the missing-model rule owns that
    error; an unreadable unknown file falls back to H3 and rule 36 asks for the
    right checkpoint instead of silently pretending it is Ideogram.
    """
    mode = str(spec.get("mode") or "")
    checkpoint = str((spec.get("model") or {}).get("checkpoint") or "").strip()
    if not checkpoint:
        return FAMILY_IDEOGRAM if mode == IDEOGRAM_MODE else FAMILY_H3
    item = find_model(ctx.models, checkpoint, "diffusion") if ctx.models else None
    family = str((item or {}).get("modelFamily") or "").strip()
    if family:
        return family
    if "ideogram" in Path(checkpoint).name.lower():
        return FAMILY_IDEOGRAM
    candidate = str((item or {}).get("path") or checkpoint)
    # Never resolve a bare/relative checkpoint against the process cwd: only a
    # catalog entry or an explicit absolute path is a file we can honestly probe.
    if item is not None or Path(checkpoint).is_absolute():
        path = Path(candidate)
        try:
            stat = path.stat()
        except (OSError, ValueError):
            return FAMILY_H3
        if path.is_file():
            probed = _probe_checkpoint_family(str(path), stat.st_mtime_ns, stat.st_size)
            if probed:
                return probed
    return FAMILY_H3


def _add(
    issues: list[dict[str, Any]],
    code: str,
    rule: int,
    level: str,
    message: str,
    *,
    field: str = "",
    hint: str = "",
    fix: dict[str, Any] | None = None,
) -> dict[str, Any]:
    issue = make_issue(code, rule, level, message, field=field, hint=hint, fix=fix)
    issues.append(issue)
    return issue


def _dedupe(issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Internal name for ``dedupe_issues``; kept so ``validate_spec`` reads short."""
    return dedupe_issues(issues)


def dedupe_issues(issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Collapse a finding that both the normalizer and a rule report.

    ``prepare_spec`` returns notices and ``validate_spec`` re-derives the
    storyboard shot findings, so the same problem can arrive twice; the detail
    string (first three blockers) must not be crowded by duplicates. Order is
    kept stable and ``prepare_spec``'s notices stay first: they carry the
    ``field`` the UI focuses.

    One copy for the runner and the HTTP endpoints: the workbench and the
    enqueue gate have to show the same rows.
    """
    seen: set[tuple[str, str, str]] = set()
    result: list[dict[str, Any]] = []
    for issue in issues:
        key = (
            str(issue.get("code") or ""),
            str(issue.get("field") or ""),
            str(issue.get("message") or ""),
        )
        if key in seen:
            continue
        seen.add(key)
        result.append(issue)
    return result


# Notices that only make sense when the shots are actually rendered. Other modes
# keep ``storyboard.shots`` in the spec (it is part of the base shape), so a
# stale entry there must not block a render that ignores it.
_SHOT_NOTICE_PREFIX = "SHOT_"


def notices_for_mode(spec: dict[str, Any], notices: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Notices that should gate this spec: shot findings only for storyboards.

    ``prepare_spec`` always sanitizes the shot list because the shots live in the
    base spec shape and survive a mode switch. The runner must ignore those
    findings for other modes, and ``/api/validate`` / ``/api/command/preview``
    have to apply the same gate — otherwise the workbench shows a block for a
    spec the queue would happily accept.
    """
    if str(spec.get("mode") or "") == "storyboard":
        return list(notices)
    return [item for item in notices if not str(item.get("code") or "").startswith(_SHOT_NOTICE_PREFIX)]


def summarize(issues: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {"block": 0, "warn": 0, "info": 0}
    for issue in issues:
        level = issue.get("level")
        if level in counts:
            counts[level] += 1
    return {**counts, "ok": counts["block"] == 0, "total": sum(counts.values())}


def validate_spec(
    spec: dict[str, Any], ctx: ValidationContext | None = None
) -> list[dict[str, Any]]:
    ctx = ctx or ValidationContext()
    issues: list[dict[str, Any]] = []
    previous_family = ctx.model_family
    family = resolve_model_family(spec, ctx)
    ctx.model_family = family
    skip_h3 = family == FAMILY_IDEOGRAM
    try:
        _rule_gpu(spec, ctx, issues)
        _rule_frames(spec, ctx, issues)
        _rule_dimensions(spec, ctx, issues)
        if not skip_h3:
            _rule_output_kind(spec, ctx, issues)
            _rule_firstlast_refs(spec, ctx, issues)
            _rule_mask_canvas(spec, ctx, issues)
            _rule_inpaint(spec, ctx, issues)
            _rule_pins(spec, ctx, issues)
            _rule_negative_cfg(spec, ctx, issues)
            _rule_lora_precision(spec, ctx, issues)
            _rule_lcm_lora(spec, ctx, issues)
            _rule_quant_arch(spec, ctx, issues)
            _rule_quant_checkpoint(spec, ctx, issues)
            _rule_vram_budget(spec, ctx, issues)
            _rule_shift(spec, ctx, issues)
            _rule_picture_refs(spec, ctx, issues)
            _rule_prompt_sections(spec, ctx, issues)
        _rule_prompt_required(spec, ctx, issues)
        if not skip_h3:
            _rule_dialogue(spec, ctx, issues)
        _rule_models(spec, ctx, issues)
        _rule_output_dir(spec, ctx, issues)
        _rule_output_name(spec, ctx, issues)
        if not skip_h3:
            _rule_window(spec, ctx, issues)
            _rule_long_video(spec, ctx, issues)
            _rule_window_prompt_beats(spec, ctx, issues)
        _rule_storyboard(spec, ctx, issues)
        _rule_refmod(spec, ctx, issues)
        _rule_replay(spec, ctx, issues)
        if not skip_h3:
            _rule_extend(spec, ctx, issues)
        _rule_dub(spec, ctx, issues)
        if not skip_h3:
            _rule_advanced_refs(spec, ctx, issues)
            _rule_advanced_sampling(spec, ctx, issues)
            _rule_latent_upscale(spec, ctx, issues)
        _rule_serve(spec, ctx, issues)
        _rule_flags(spec, ctx, issues)
        if skip_h3 or (str(spec.get("mode") or "") == IDEOGRAM_MODE):
            _rule_ideogram(spec, ctx, issues)
    finally:
        ctx.model_family = previous_family
    return _dedupe(issues)


def _rule_gpu(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    if not ctx.hardware:
        return
    gpu = ctx.hardware.get("gpu") or {}
    sm_arch = str(gpu.get("smArch") or "")
    if not gpu.get("present") or sm_arch not in SUPPORTED_SM:
        # No ``field``: the GPU architecture has no control in the workbench, and
        # pointing it at ``engine.version`` sent "定位字段" to a selector that does
        # not exist in the DOM (there is no engine picker). Only the route helps.
        _add(
            issues,
            "V01_GPU_ARCH",
            1,
            "block",
            "当前 GPU 不在 tela 支持范围",
            hint="仅支持 RTX 20/30/40/50 与 GTX 16 系（sm_75 / sm_86 / sm_89 / sm_120 / sm_121）。",
            fix={"kind": "openSettings", "label": "查看硬件", "route": "#/settings/diagnostics"},
        )
        return
    version = _engine_version_text(ctx)
    if sm_arch == "sm_75" and version and version_key(version) < TURING_MIN_ENGINE:
        _add(
            issues,
            "V01_GPU_ENGINE_VERSION",
            1,
            "block",
            f"当前引擎 {version} 不支持 sm_75（Turing）",
            hint=(
                "升级 tela 到 0.5.20 及以上，或导入按 -DCMAKE_CUDA_ARCHITECTURES=75 "
                "自编译的引擎。"
            ),
            fix={"kind": "openSettings", "label": "查看引擎", "route": "#/settings/engine"},
        )
    ceiling = str(ctx.hardware.get("driverCudaCeiling") or "")
    if ceiling and cuda_key(ceiling) < cuda_key(MIN_CUDA):
        _add(
            issues,
            "V02_DRIVER_CUDA",
            2,
            "block",
            f"驱动最高支持 CUDA {ceiling}，需要 {MIN_CUDA}+",
            hint="请升级 NVIDIA 驱动。",
            fix={
                "kind": "download",
                "label": "打开驱动下载页",
                "value": "https://www.nvidia.com/Download/index.aspx",
            },
        )


def _rule_frames(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    out = spec.get("output") or {}
    frames = out.get("frames")
    try:
        value = int(frames)
    except (TypeError, ValueError, OverflowError):
        value = 0
    if value != 1 and (value < 5 or (value - 5) % 17 != 0):
        _add(
            issues,
            "V03_FRAMES_GRID",
            3,
            "block",
            f"帧数 {frames} 不在 17k+5 网格上",
            field="output.frames",
            hint="使用 1 或 5, 22, 39, 56, 73, 90, …",
            fix={"kind": "set", "label": "吸附到合法帧数", "value": 73},
        )


def _rule_dimensions(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    out = spec.get("output") or {}
    for key in ("width", "height"):
        try:
            value = int(out.get(key) or 0)
        except (TypeError, ValueError, OverflowError):
            value = 0
        if value and value % 32:
            _add(
                issues,
                "V04_DIM_MULTIPLE",
                4,
                "block",
                f"{key} {value} 不是 32 的倍数",
                field=f"output.{key}",
                hint="宽高必须是 32 的倍数。",
                fix={"kind": "set", "label": "取整到 32 的倍数", "value": snap_dimension(value)},
            )
    size = str(out.get("size") or "")
    match = re.match(r"^(\d+)x(\d+)$", size)
    if match:
        width, height = int(match.group(1)), int(match.group(2))
        if width % 32 or height % 32:
            _add(
                issues,
                "V04_DIM_MULTIPLE",
                4,
                "block",
                f"尺寸 {size} 不是 32 的倍数",
                field="output.size",
                hint="宽高必须是 32 的倍数。",
                fix={
                    "kind": "set",
                    "label": "取整到 32 的倍数",
                    "value": normalize_size_expr(size),
                },
            )


def _rule_output_kind(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    out = spec.get("output") or {}
    name = str(out.get("name") or "").lower()
    try:
        frames = int(out.get("frames") or 1)
    except (TypeError, ValueError, OverflowError):
        frames = 1
    is_image = name.endswith((".png", ".jpg", ".jpeg", ".webp"))
    is_video = name.endswith((".mp4", ".mov", ".mkv", ".webm"))
    if is_image and frames > 1:
        _add(
            issues,
            "V05_OUTPUT_KIND",
            5,
            "warn",
            "输出扩展名是图片，但 frames > 1",
            field="output.name",
            hint="tela 会按图片扩展名自动把 frames 设为 1。",
            fix={"kind": "set", "label": "把 frames 设为 1", "value": 1},
        )
    if is_video and frames == 1:
        _add(
            issues,
            "V05_OUTPUT_KIND",
            5,
            "warn",
            "输出扩展名是视频，但 frames = 1",
            field="output.name",
            hint="单帧视频通常应改用 .png；否则确认这是有意为之。",
            fix={"kind": "set", "label": "改为 .png", "value": name.rsplit(".", 1)[0] + ".png"},
        )


def _rule_firstlast_refs(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    refs = [ref for ref in spec.get("refs") or [] if ref.get("kind") in {"image", "video"}]
    has_keyframe = bool(spec.get("firstFrame") or spec.get("lastFrame"))
    if has_keyframe and refs:
        _add(
            issues,
            "V06_FIRSTLAST_REF_CONFLICT",
            6,
            "block",
            "首帧/尾帧不能与图片或视频参考同时使用",
            field="refs.0",
            hint="音频参考不受影响；请移除首尾帧或移除图片/视频参考。",
        )
    if has_keyframe:
        try:
            frames = int((spec.get("output") or {}).get("frames") or 1)
        except (TypeError, ValueError, OverflowError):
            frames = 1
        if frames < 5:
            _add(
                issues,
                "V07_FIRSTLAST_MIN_FRAMES",
                7,
                "block",
                "使用首帧/尾帧时 frames 至少为 5",
                field="output.frames",
                hint="首尾帧模式不能生成单帧。",
                fix={"kind": "set", "label": "改为 5", "value": 5},
            )


def _rule_mask_canvas(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    inpaint = spec.get("inpaint") or {}
    canvas = str(inpaint.get("canvas") or "").strip()
    mask = str(inpaint.get("mask") or "").strip()
    if mask and not canvas:
        _add(
            issues,
            "V08_MASK_WITHOUT_CANVAS",
            8,
            "block",
            "使用遮罩时必须提供 canvas",
            field="inpaint.canvas",
            hint="遮罩只在局部重绘时生效。",
        )
    if inpaint.get("facefix") and not (canvas and mask):
        _add(
            issues,
            "V09_FACEFIX_REQUIRES_CANVAS_MASK",
            9,
            "block",
            "FaceFix 需要 canvas 与 mask",
            field="inpaint.facefix",
            hint="FaceFix 只作用于局部重绘区域。",
        )
    denoise = inpaint.get("denoise")
    if denoise is not None:
        try:
            value = float(denoise)
        except (TypeError, ValueError, OverflowError):
            value = 1.0
        if value < 1.0 and not canvas:
            _add(
                issues,
                "V10_DENOISE_WITHOUT_CANVAS",
                10,
                "block",
                "denoise < 1.0 只在局部重绘时有效",
                field="inpaint.denoise",
                hint="没有 canvas 时请把 denoise 设为 1.0 或移除。",
                fix={"kind": "set", "label": "恢复 1.0", "value": 1.0},
            )


def _rule_inpaint(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    """Rule 34: the inpaint tool needs a real canvas + mask and no cropped-mode conflicts."""
    mode = str(spec.get("mode") or "")
    if mode in {"dub", "replay", "refmod"}:
        # These builders never emit --canvas/--mask/--facefix; a leftover section
        # must not block a render that ignores it.
        return
    inpaint = spec.get("inpaint") or {}
    canvas = str(inpaint.get("canvas") or "").strip()
    mask = str(inpaint.get("mask") or "").strip()

    if mode == "inpaint" and not canvas:
        _add(
            issues,
            "V34_INPAINT_CANVAS_REQUIRED",
            34,
            "block",
            "局部重绘需要画布",
            field="inpaint.canvas",
            hint="请选择图片或视频画布；白色遮罩区域会被重绘。",
        )
    if canvas:
        if Path(canvas).suffix.lower() not in CANVAS_SUFFIXES:
            _add(
                issues,
                "V34_INPAINT_CANVAS_KIND",
                34,
                "block",
                "画布仅支持图片、视频或 latent 文件",
                field="inpaint.canvas",
                hint="支持 png / jpg / webp / mp4 / mov / mkv / webm / safetensors。",
            )
        elif not Path(canvas).is_file():
            _add(
                issues,
                "V34_INPAINT_CANVAS_MISSING",
                34,
                "block",
                f"画布不存在：{canvas}",
                field="inpaint.canvas",
            )

    if canvas and canvas_is_image(canvas):
        # ``prepare_spec`` already forces ``frames = 1`` for an image canvas
        # (tela: "canvas has 1 frames, 73 needed"), but a hand-written or legacy
        # spec can reach the engine without normalization; block it here.
        try:
            frames = int((spec.get("output") or {}).get("frames") or 1)
        except (TypeError, ValueError, OverflowError):
            frames = 1
        if frames != 1:
            _add(
                issues,
                "V34_INPAINT_IMAGE_FRAMES",
                34,
                "block",
                "图片画布只能生成单帧",
                field="output.frames",
                hint="把帧数设为 1，或改用视频画布。",
            )

    if mode == "inpaint" and not mask:
        _add(
            issues,
            "V34_INPAINT_MASK_REQUIRED",
            34,
            "block",
            "局部重绘需要遮罩",
            field="inpaint.mask",
            hint="白色编辑、黑色保留、灰色羽化。",
        )
    if mask:
        if Path(mask).suffix.lower() not in MASK_SUFFIXES:
            _add(
                issues,
                "V34_INPAINT_MASK_KIND",
                34,
                "block",
                "遮罩仅支持 PNG 或 MP4",
                field="inpaint.mask",
                hint="JPG / WebP 请在工具页导入，会自动转成灰度 PNG。",
            )
        elif not Path(mask).is_file():
            _add(
                issues,
                "V34_INPAINT_MASK_MISSING",
                34,
                "block",
                f"遮罩不存在：{mask}",
                field="inpaint.mask",
            )

    if inpaint.get("facefix") and (canvas or mask):
        viggle = spec.get("viggle") or {}
        for label, present in (
            ("--remake", bool(viggle.get("remake"))),
            ("--pins", bool(str(viggle.get("pins") or "").strip())),
            ("--first-frame", bool(spec.get("firstFrame"))),
            ("--last-frame", bool(spec.get("lastFrame"))),
        ):
            if present:
                _add(
                    issues,
                    "V34_INPAINT_CONFLICT",
                    34,
                    "block",
                    f"FaceFix 不能与 {label} 同时使用",
                    field="inpaint.facefix",
                    hint="移除 FaceFix，或去掉关键帧 / Remake / pins 设置。",
                )

    if canvas or mask or inpaint.get("facefix"):
        for token in (spec.get("advanced") or {}).get("extraArgs") or []:
            text = str(token)
            for flag in ("--controlnet", "--spectral"):
                if text == flag or text.startswith(flag + "="):
                    _add(
                        issues,
                        "V34_INPAINT_CONFLICT",
                        34,
                        "block",
                        f"局部重绘不能与 {flag} 同时使用",
                        field="advanced.extraArgs",
                        hint="移除专家模式里的该参数，或关闭局部重绘。",
                    )


def _rule_pins(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    pins = str((spec.get("viggle") or {}).get("pins") or "").strip()
    if pins and (spec.get("firstFrame") or spec.get("lastFrame")):
        _add(
            issues,
            "V11_PINS_FIRSTLAST",
            11,
            "block",
            "--pins 不能与首帧/尾帧同时使用",
            field="viggle.pins",
            hint="Viggle Remake 与首尾帧是互斥分支。",
        )


def _rule_negative_cfg(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    sampling = spec.get("sampling") or {}
    try:
        cfg = float(sampling.get("cfg") or 1.0)
    except (TypeError, ValueError, OverflowError):
        cfg = 1.0
    negative = str((spec.get("prompt") or {}).get("negative") or "").strip()
    if cfg <= 1.0 and negative:
        _add(
            issues,
            "V12_NEG_CFG",
            12,
            "warn",
            "cfg ≤ 1.0 时负面提示词不会生效",
            field="prompt.negative",
            hint="要么提高 cfg，要么清空负面提示词。",
            fix={"kind": "clear", "label": "清空负面提示词", "value": ""},
        )


def _rule_lora_precision(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    checkpoint = str((spec.get("model") or {}).get("checkpoint") or "").lower()
    low_precision = any(token in checkpoint for token in ("int4", "nvfp4", "w4a8", "w4a4"))
    if not low_precision:
        return
    for index, lora in enumerate((spec.get("model") or {}).get("loras") or []):
        path = str(lora.get("path") or "").strip()
        if not path or path == "none":
            continue
        if lora.get("mode") != "branch":
            _add(
                issues,
                "V13_LORA_BRANCH",
                13,
                "block",
                f"LoRA {path} 必须使用 branch 模式",
                field=f"model.loras.{index}.mode",
                hint="INT4 / NVFP4 checkpoint 的 LoRA 必须走 branch。",
                fix={"kind": "set", "label": "改为 branch", "value": "branch"},
            )


def _rule_lcm_lora(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    # RefMod/quantize build artefacts; they never run the sampler, so a render
    # sampling hint here would point at controls the page does not even show.
    if str(spec.get("mode") or "") in {"refmod", "quantize"}:
        return
    sampling = spec.get("sampling") or {}
    try:
        steps = int(sampling.get("steps") or 0)
    except (TypeError, ValueError, OverflowError):
        steps = 0
    loras = [
        lora
        for lora in (spec.get("model") or {}).get("loras") or []
        if str(lora.get("path") or "") not in {"", "none"}
    ]
    if str(sampling.get("sampler") or "") == "lcm" and steps <= 6 and not loras:
        _add(
            issues,
            "V14_LCM_NO_LORA",
            14,
            "warn",
            "6 步 lcm 且没有挂 LoRA，质量与成功率可能偏低",
            field="sampling.sampler",
            hint="建议改用 25 步 euler，或挂载适配 LoRA。",
            fix={"kind": "set", "label": "改用 euler / 25 步", "value": {"sampler": "euler", "steps": 25}},
        )


def _rule_quant_checkpoint(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    """Tie ``quant.dit`` to the checkpoint family.

    Mode presets hardcode ``dit=w4a8`` for the INT4 pack. Once a user picks an
    INT8/BF16 checkpoint (the unpruned Comfy-Org set is exactly that), the stale
    ``w4a8`` both mis-describes the run and feeds the wrong weight size into the
    VRAM estimate. The engine hard-rejects only INT8 + ``bf16``; the rest is a
    warning with a one-click fix, because a BF16 file can legitimately be
    quantized on load.
    """
    if str(spec.get("mode") or "") in _NO_CHECKPOINT_QUANT_MODES:
        return
    model = spec.get("model") or {}
    checkpoint = str(model.get("checkpoint") or "").strip()
    if not checkpoint:
        return
    item = find_model(ctx.models, checkpoint, "diffusion") if ctx.models else None
    name = str((item or {}).get("name") or Path(checkpoint).name)
    precision = infer_precision(name)
    expected = _DIT_QUANT_FOR_PRECISION.get(precision)
    if not expected:
        return
    dit = str((spec.get("quant") or {}).get("dit") or "").strip().lower()
    if not dit or dit == expected:
        return
    # Within a 4-bit / NVFP4 family either compute format is valid.
    if expected == "w4a8" and dit == "w4a4":
        return
    if expected.startswith("nvfp4") and dit.startswith("nvfp4"):
        return
    prequantized = expected in {"w4a8", "w4a4"} or expected.startswith("nvfp4")
    if prequantized and dit in {"bf16", "int8"}:
        allowed = "w4a8 / w4a4" if expected in {"w4a8", "w4a4"} else "nvfp4 / nvfp4a8"
        _add(
            issues,
            "V22_QUANT_CHECKPOINT_MISMATCH",
            22,
            "block",
            f"该 checkpoint 是预量化的 {precision} 模型，不能配 dit={dit}：{name}",
            field="quant.dit",
            hint=f"引擎要求这类自包含 checkpoint 使用 {allowed}（它没有可重新量化的 FP16/BF16 权重）。",
            fix={"kind": "set", "label": f"改用 {expected}", "value": expected},
        )
        return
    if expected == "int8" and dit == "bf16":
        _add(
            issues,
            "V22_QUANT_CHECKPOINT_MISMATCH",
            22,
            "block",
            f"INT8 checkpoint 不能用 dit=bf16：{name}",
            field="quant.dit",
            hint=(
                "引擎对已量化的 INT8 checkpoint 明确拒绝 `--quant dit=bf16`"
                "（需要 FP16/BF16 权重）。改用 dit=int8（或留空使用默认值）。"
            ),
            fix={"kind": "set", "label": "改用 int8", "value": "int8"},
        )
        return
    _add(
        issues,
        "V22_QUANT_CHECKPOINT_MISMATCH",
        22,
        "warn",
        f"精度档位与 checkpoint 不一致：{name} 是 {precision}，dit={dit}",
        field="quant.dit",
        hint=f"建议改用 dit={expected}；留空则由引擎按 checkpoint 自动选择。显存估算也会按这个值计算。",
        fix={"kind": "set", "label": f"改用 {expected}", "value": expected},
    )


def _rule_quant_arch(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    if not ctx.hardware:
        return
    sm_arch = str((ctx.hardware.get("gpu") or {}).get("smArch") or "")
    if not sm_arch:
        return
    quant = spec.get("quant") or {}
    if sm_arch in BLACKWELL:
        dit = str(quant.get("dit") or "").lower()
        if dit == "w4a4" or str(quant.get("vae-video-dec") or "").lower() == "int4":
            _add(
                issues,
                "V15_BLACKWELL_QUANT",
                15,
                "block",
                "Blackwell 不支持 w4a4 或 vae-video-dec=int4",
                field="quant.dit",
                hint="Blackwell 请使用 nvfp4 / nvfp4a8；int4 解码仅 sm_86/89 支持。",
                fix={"kind": "set", "label": "改用 nvfp4", "value": "nvfp4"},
            )
        return
    if sm_arch == "sm_75":
        dit = str(quant.get("dit") or "").lower()
        if dit == "w4a4" or str(quant.get("vae-video-dec") or "").lower() == "int4":
            _add(
                issues,
                "V15_TURING_QUANT",
                15,
                "block",
                "sm_75 不支持 w4a4 或 vae-video-dec=int4",
                field="quant.dit",
                hint="Turing 请使用 w4a8 / int8；w4a4 与 int4 解码仅 sm_86/89 支持。",
                fix={"kind": "set", "label": "改用 w4a8", "value": "w4a8"},
            )
    values = [str(value).lower() for value in quant.values()]
    if any(value.startswith("nvfp4") for value in values) or str(quant.get("attn") or "").lower() == "fp4":
        _add(
            issues,
            "V16_NVFP4_NON_BLACKWELL",
            16,
            "block",
            f"{sm_arch} 不支持 NVFP4 / attn=fp4",
            field="quant.dit",
            hint="NVFP4 仅 sm_120 / sm_121 可用；请改用 w4a8 / int8（sm_75 不支持 w4a4 / int4 解码）。",
            fix={"kind": "set", "label": "改用 w4a8", "value": "w4a8"},
        )


def _rule_vram_budget(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    budget = str((spec.get("memory") or {}).get("vramBudget") or "").lower()
    if budget not in {"6gb", "8gb"}:
        return
    checkpoint = str((spec.get("model") or {}).get("checkpoint") or "").lower()
    dit = str((spec.get("quant") or {}).get("dit") or "").lower()
    if dit in {"w4a8", "w4a4"} or any(token in checkpoint for token in ("int4", "w4a8", "w4a4")):
        return
    _add(
        issues,
        "V17_LOW_VRAM_INT4",
        17,
        "warn",
        f"{budget} 预算建议使用 INT4 w4a8 checkpoint",
        field="quant.dit",
        hint="当前 checkpoint 可能超出预算，容易 OOM。",
        fix={"kind": "set", "label": "改用 w4a8", "value": "w4a8"},
    )


def _rule_shift(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    shift = str((spec.get("sampling") or {}).get("shift") or "").strip()
    if shift and not SHIFT_RE.match(shift):
        _add(
            issues,
            "V18_SHIFT_FORMAT",
            18,
            "block",
            f"shift {shift} 不是 V/A 格式",
            field="sampling.shift",
            hint="示例：12/3、6/3、3/3。",
            fix={"kind": "set", "label": "改为 12/3", "value": "12/3"},
        )


def _rule_picture_refs(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    refs = [ref for ref in spec.get("refs") or [] if ref.get("kind") in {"image", "video"}]
    # Keyframes are addressed as <Picture 1>/<Picture 2> by the H3 base prompt
    # guide. V06 already forbids mixing them with image/video refs, so this is a
    # simple either/or and keeps I2VA/FL2VA prompts from tripping V19.
    slots = len(refs)
    if not slots:
        if spec.get("firstFrame"):
            slots += 1
        if spec.get("lastFrame"):
            slots += 1
    text = str((spec.get("prompt") or {}).get("text") or "")
    for match in PICTURE_RE.finditer(text):
        index = int(match.group(1))
        if index < 1 or index > slots:
            _add(
                issues,
                "V19_PICTURE_RANGE",
                19,
                "block",
                f"提示词引用了 <Picture {index}>，但只有 {slots} 个图片/视频槽",
                field="prompt.text",
                hint="删除越界引用，或补充素材槽；首/尾帧按 Picture 1/2 计入。",
            )


def _rule_prompt_sections(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    mode = str(spec.get("mode") or "")
    text = str((spec.get("prompt") or {}).get("text") or "")
    if mode.startswith("ref2va") or mode == "viggle-remake":
        present = sum(1 for section in SIX_SECTIONS if section in text)
        if len(text) < 200 or present < 3:
            _add(
                issues,
                "V20_PROMPT_SECTIONS",
                20,
                "warn",
                "Ref2VA 提示词过短或缺少六段结构",
                field="prompt.text",
                hint="短提示词容易被 guide 视频覆盖；建议使用六段式模板。",
                fix={"kind": "set", "label": "插入六段骨架", "value": "\n".join(f"{name}: " for name in SIX_SECTIONS)},
            )
        return
    if mode not in BASE_PROMPT_MODES or not text.strip():
        return
    present = [section for section in BASE_SECTIONS if section in text]
    if not present:
        _add(
            issues,
            "V20_PROMPT_SECTIONS",
            20,
            "info",
            "当前提示词不是 H3 三字段格式",
            field="prompt.text",
            hint="H3 基础格式包含 integrated_multimodal_description / overall_soundscape / non_diegetic_music。",
            fix={
                "kind": "set",
                "label": "插入 H3 三字段骨架",
                "value": "\n".join(f"{name}: " for name in BASE_SECTIONS),
            },
        )
    elif len(present) < len(BASE_SECTIONS):
        missing = [name for name in BASE_SECTIONS if name not in present]
        _add(
            issues,
            "V20_PROMPT_SECTIONS",
            20,
            "info",
            f"H3 三字段缺少：{', '.join(missing)}",
            field="prompt.text",
            hint="补齐后引擎更容易识别镜头与声音结构。",
        )


# Modes that never read ``assets/prompt.txt``: storyboard renders per-shot
# prompts (``--shots``), refmod writes a safetensors tensor, replay reuses the
# embedded RenderSpec (``--from``), and dub has its own V32_DUB_PROMPT rule.
PROMPTLESS_MODES = frozenset({"storyboard", "refmod", "replay", "dub"})


def _rule_prompt_required(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    """Rule 35: every mode that emits ``--prompt`` needs a non-blank prompt.

    ``jobs.py`` always writes ``assets/prompt.txt`` and ``command.py`` passes it
    as ``--prompt @<file>``; with empty (or whitespace-only) text tela 0.5.22
    fails with ``tela: --prompt is missing``. A missing file has a different
    error (``prompt: cannot read … (not a regular file)``), so only the blank
    text case is blocked here.
    """
    mode = str(spec.get("mode") or "")
    if mode in PROMPTLESS_MODES:
        return
    text = str((spec.get("prompt") or {}).get("text") or "")
    if text.strip():
        return
    _add(
        issues,
        "V35_PROMPT_REQUIRED",
        35,
        "block",
        "提示词不能为空",
        field="prompt.text",
        hint="在提示词卡里写清楚要生成/修改的内容；空提示词会被引擎拒绝（tela: --prompt is missing）。",
    )


def _rule_dialogue(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    text = str((spec.get("prompt") or {}).get("text") or "")
    audio_mode = str((spec.get("audio") or {}).get("mode") or "none")
    if audio_mode in {"forced", "generate"} and DIALOGUE_RE.search(text) and "<d>" not in text:
        _add(
            issues,
            "V21_DIALOGUE_TAGS",
            21,
            "warn",
            "提示词包含说话/唱歌描述，但没有 <d>[语言] … </d> 台词标签",
            field="prompt.text",
            hint="没有台词标签时音频可能生成乱码。",
        )


def _rule_models(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    mode = str(spec.get("mode") or "")
    meta = MODE_META.get(mode)
    # Unknown modes stay conservative; refmod/quantize have no render checkpoint.
    requires = set(meta["requires"]) if meta else {"checkpoint"}
    listed: list[dict[str, Any]] = []
    for item in missing_models(spec, ctx.models):
        if item["field"] == "model.checkpoint" and "checkpoint" not in requires:
            continue
        if item.get("reason") == "relative":
            # The file exists in some scanned root, but the value is a bare or
            # root-relative name the engine cannot reach (no recursion, no
            # cross-root lookup). Re-picking writes an absolute path instead.
            listed.append(
                _add(
                    issues,
                    "V22_MODEL_UNRESOLVABLE",
                    22,
                    "block",
                    f"引擎无法定位模型：{item['label'] or item['value']}",
                    field=item["field"],
                    hint="这个文件不在模型根的角色目录顶层，引擎不会递归查找。请在下拉框里重新选择一次（会写入绝对路径）。",
                    fix={
                        "kind": "openSettings",
                        "label": "打开模型路径设置",
                        "route": "#/settings/paths",
                    },
                )
            )
            continue
        listed.append(
            _add(
                issues,
                "V22_MODEL_MISSING",
                22,
                "block",
                f"缺少模型文件：{item['label'] or item['value']}",
                field=item["field"],
                hint=f"角色：{item['role']}",
                fix={
                    "kind": "openSettings",
                    "label": "打开模型路径设置",
                    "route": "#/settings/paths",
                },
            )
        )
    # Turn the blocking list into a download offer when the manifest knows the
    # file: one click covers every missing required model of this spec.
    plan = ctx.downloads or {}
    missing_required = list(plan.get("missingRequired") or [])
    if missing_required and listed:
        names = "、".join(str(item.get("label") or item.get("id")) for item in missing_required[:3])
        more = f" 等 {len(missing_required)} 个文件" if len(missing_required) > 3 else ""
        for issue in listed:
            if issue.get("code") != "V22_MODEL_MISSING":
                continue
            issue["hint"] = f"{issue.get('hint') or ''} · 可在下载中心安装：{names}{more}"
            issue["fix"] = {
                "kind": "download",
                "label": "去下载",
                "route": "#/assets/downloads",
            }
    if "checkpoint" in requires and ctx.model_family != FAMILY_IDEOGRAM:
        _rule_primary_root_roles(
            ctx,
            issues,
            skip_text_encoder=bool(str((spec.get("model") or {}).get("textEncoder") or "").strip()),
        )
        _rule_checkpoint_loadable(spec, ctx, issues)


def _engine_version_text(ctx: ValidationContext) -> str:
    """Best-known active engine version; empty when it cannot be determined."""
    version = str(ctx.engine_version or "").strip()
    if version:
        return version
    return str((ctx.capabilities or {}).get("version") or "")


def _rule_checkpoint_loadable(
    spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]
) -> None:
    """Gate a DiT by the layout version the active engine understands.

    Two shapes load: the *pruned* tela format (``adaln_t_table``) and, from
    tela 0.5.21, the *unpruned* Comfy-Org checkpoint whose AdaLN layers are
    projected to rank-8 at load time. Everything else is a partial ComfyUI
    export or a quant scheme the loader rejects, and dies immediately with
    "no tensor ...adaln_t_table" — catch that before queueing instead of after
    the user waits for weight loading.

    The scan records the layout; this rule owns the version gate because only
    the validation context knows which engine is active (the catalog is shared
    across rollbacks).
    """
    model = spec.get("model") or {}
    checkpoint = str(model.get("checkpoint") or "").strip()
    if not checkpoint:
        return
    item = find_model(ctx.models, checkpoint, "diffusion") if ctx.models else None
    layout = str((item or {}).get("ditLayout") or "")
    if not layout and item and item.get("path"):
        # Absolute path outside the scanned roots: the catalog could not
        # classify it when scanning, so probe the header once here.
        layout = str(read_dit_layout(Path(str(item["path"]))) or "")
    if not layout:
        return
    if layout == DIT_LAYOUT_PRUNED:
        return
    version = _engine_version_text(ctx)
    if layout == DIT_LAYOUT_UNPRUNED:
        if version and version_key(version) < UNPRUNED_MIN_ENGINE:
            _add(
                issues,
                "V22_CHECKPOINT_UNPRUNED_UNSUPPORTED",
                22,
                "block",
                f"当前引擎 {version} 不能直接加载未剪枝 checkpoint：{(item or {}).get('name') or checkpoint}",
                field="model.checkpoint",
                hint=(
                    "未剪枝 Comfy-Org 检查点需要 tela 0.5.21+（加载时把 AdaLN 投影为 rank-8）。"
                    "升级引擎，或先用 `tela quantize` 转成剪枝格式。"
                ),
            )
            return
        _rule_unpruned_limits(spec, ctx, issues)
        return
    if layout != DIT_LAYOUT_UNSUPPORTED:
        return
    name = str((item or {}).get("name") or Path(checkpoint).name)
    _add(
        issues,
        "V22_CHECKPOINT_UNLOADABLE",
        22,
        "block",
        f"该 checkpoint 不是 tela 可加载的格式：{name}",
        field="model.checkpoint",
        hint=(
            "引擎只认两种 DiT：剪枝格式（含 `adaln_t_table`）和 tela 0.5.21+ 的未剪枝 "
            "Comfy-Org 检查点（含完整 `time_embedder` 与 `token_refiner` / `condition_proj`）。"
            "这个文件两种都不是，或量化描述不是 tela 的 int8 convrot 方案；换用完整 checkpoint，"
            "或先用 `tela quantize` 转换。"
        ),
        fix={
            "kind": "openSettings",
            "label": "打开模型路径设置",
            "route": "#/settings/paths",
        },
    )


def _rule_unpruned_limits(
    spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]
) -> None:
    """Features the engine still refuses on an unpruned H3 checkpoint.

    The rank-8 AdaLN projection is synthesized at load time, so anything that
    wants to fold into — or overlay — those rows has no target: ``--controlnet``
    (not exposed by the app yet), ``--dwd-adapter``, and AdaLN-targeting LoRAs.
    """
    model = spec.get("model") or {}
    dwd = str(model.get("dwdAdapter") or "").strip()
    if dwd:
        _add(
            issues,
            "V22_UNPRUNED_DWD",
            22,
            "block",
            "未剪枝 checkpoint 不能与 --dwd-adapter 同时使用",
            field="model.dwdAdapter",
            hint="pi-H3 DWD 需要剪枝 checkpoint；请换回剪枝版本，或先 `tela quantize` 转换。",
        )
    for index, lora in enumerate(model.get("loras") or []):
        path = str((lora or {}).get("path") or "").strip()
        if not path or path == "none":
            continue
        entry = find_model(ctx.models, path, "lora") if ctx.models else None
        target = Path(str((entry or {}).get("path") or path))
        if not target.is_file():
            continue
        if lora_targets_adaln(target) is not True:
            continue
        _add(
            issues,
            "V22_UNPRUNED_ADALN_LORA",
            22,
            "block",
            f"该 LoRA 作用于 AdaLN 层，未剪枝 checkpoint 不支持：{target.name}",
            field=f"model.loras.{index}.path",
            hint=(
                "未剪枝 H3 的 AdaLN 权重是加载时合成出来的，LoRA 无处可折叠/挂载。"
                "换用作用于 attn / mlp / head 的 LoRA，或改用剪枝 checkpoint。"
            ),
        )


def _same_path(left: str, right: str) -> bool:
    if not left or not right:
        return False
    try:
        return Path(left).resolve() == Path(right).resolve()
    except OSError:
        return left.rstrip("\\/").lower() == right.rstrip("\\/").lower()


def _rule_primary_root_roles(
    ctx: ValidationContext,
    issues: list[dict[str, Any]],
    *,
    skip_text_encoder: bool = False,
) -> None:
    """Role assets the engine looks up by fixed name must live in the model root.

    The engine resolves the video VAE and image VAE by fixed filename under
    ``<TELA_MODELS>/<role dir>`` unless an explicit path flag is given. With
    ``model.textEncoder`` set, ``--text-encoder <path>`` names the encoder
    directly (including one from a read-only ComfyUI root), so the text-encoder
    role check is skipped. Two distinct VAE traps:

    * a merged root (ComfyUI) that has the file, which the engine will never
      read; the catalog knows this because the entry is not ``isPrimary``;
    * a primary root whose ``vae/`` exists but holds a differently named file;
      the catalog cannot see that, so ``doctor_models`` is consulted.
    """
    version = _engine_version_text(ctx)
    fallback_supported = bool(version) and version_key(version) >= (0, 6, 1)
    level = "warn" if fallback_supported else "block"
    fallback_note = (
        "tela 0.6.1+ 还会从 COMFYUI_MODELS 与 Hugging Face 缓存回退查找。"
        if fallback_supported
        else ""
    )
    note_suffix = f" {fallback_note}" if fallback_supported else ""
    catalog = ctx.models
    if not catalog:
        return
    roles = catalog.get("roles") or {}
    roots = catalog.get("roots") or []
    primary = str(catalog.get("root") or "")
    doctor = ctx.doctor_models or {}
    # Doctor may resolve a different directory than the injected TELA_MODELS
    # (documented M2-I behaviour). Only trust it when it describes our root.
    doctor_known = bool(doctor.get("dir")) and _same_path(str(doctor.get("dir") or ""), primary)

    for role, label, doctor_keys in (
        ("text_encoder", "文本编码器", ("textEncoder",)),
        # Rendering needs the *decoder*; the encoder alone is not enough (a
        # ComfyUI-shaped root can have video_vae_enc yet fail to decode).
        ("vae", "VAE", ("videoVaeDec",)),
    ):
        if role == "text_encoder" and skip_text_encoder:
            continue
        items = list(roles.get(role) or [])
        has_primary = any(item.get("isPrimary") for item in items)

        if len(roots) > 1 and items and not has_primary:
            elsewhere = sorted(
                {str(item.get("root") or "") for item in items if item.get("root")}
            )
            if fallback_supported:
                scope_message = (
                    f"主模型根里没有{label}：文件只出现在 {', '.join(elsewhere)}；"
                    "tela 0.6.1 会回退到 COMFYUI_MODELS / Hugging Face 缓存查找，可能仍能加载"
                )
                scope_hint = (
                    f"优先把该文件复制或硬链接到 {primary}；"
                    "不改也能尝试加载（0.6.1 回退查找）。"
                )
            else:
                scope_message = (
                    f"模型根里没有{label}：引擎只从模型根读取，"
                    f"不会使用 {'、'.join(elsewhere)} 中的同名文件"
                )
                scope_hint = (
                    f"引擎按固定文件名从 {primary}\\"
                    f"{'text_encoders' if role == 'text_encoder' else 'vae'} 读取，"
                    "不递归子目录、也不跨根。把该文件复制或硬链接到模型根，"
                    "或把模型根直接指向含它的目录。"
                )
            _add(
                issues,
                "V22_MODEL_ROOT_SCOPE",
                22,
                level,
                scope_message,
                field="model.checkpoint",
                hint=scope_hint,
                fix={
                    "kind": "openSettings",
                    "label": "打开模型路径设置",
                    "route": "#/settings/paths",
                },
            )
            continue

        # Doctor resolves the actual filename. When it says the role is missing
        # while the catalog lists files for it, the engine will not find them —
        # either because they sit in a subdirectory (the engine never recurses)
        # or because the name differs from the one it hardcodes. Distinguish the
        # two, and say what to move/rename: the hint must match the role, or a
        # text-encoder failure ends up advising a video-VAE filename.
        # Require *all* the keys to be false so a single-flag mapping change
        # cannot turn this into a false block.
        if doctor_known and has_primary and not any(doctor.get(k) for k in doctor_keys):
            dirs = ROLE_DIRS.get(role) or ()
            target = f"{primary}\\{dirs[0] if dirs else role}"

            # ``engineResolvable`` is set by the scan: primary root, file sitting
            # directly in the role directory. That is the only shape the engine
            # opens, so anything false is unreachable for this role.
            unreachable = sorted(
                (item for item in items if not item.get("engineResolvable")),
                key=lambda item: item["relPath"],
            )
            reachable = [item for item in items if item.get("engineResolvable")]

            if reachable:
                # Files sit exactly where the engine looks, but the engine opens
                # a *specific* filename. Compare against the names it hardcodes
                # instead of trusting doctor, which can be stale or disagree
                # about env-driven roots.
                expected = ENGINE_FIXED_ASSETS.get(role, ())
                if not expected or any(item["name"] in expected for item in reachable):
                    continue
                names = "、".join(f"`{item['name']}`" for item in reachable[:3])
                need = "、".join(f"`{name}`" for name in expected)
                if fallback_supported:
                    name_message = (
                        f"主模型根里 {label} 的文件名与引擎期望的不一致；"
                        "tela 0.6.1 会尝试回退查找，可能仍能加载"
                    )
                else:
                    name_message = f"引擎找不到它要的{label}：模型根里虽然有文件，但文件名不匹配"
                _add(
                    issues,
                    "V22_MODEL_NAME_MISMATCH",
                    22,
                    level,
                    name_message,
                    field="model.checkpoint",
                    hint=(
                        f"`{target}` 下有 {names}，但引擎只按固定文件名打开，需要 {need}。"
                        "重命名或补上该文件即可；引擎不做模糊匹配。"
                    )
                    + note_suffix,
                    fix={
                        "kind": "openSettings",
                        "label": "打开模型路径设置",
                        "route": "#/settings/paths",
                    },
                )
                continue

            if unreachable:
                # Every candidate is out of reach: say where, but do not single
                # one out (the wrong move leaves the user failing again).
                if len(unreachable) == 1:
                    where = unreachable[0]["relPath"]
                    if fallback_supported:
                        hint = (
                            f"`{where}` 不在主根的查找路径上（仅认 `{target}` 顶层）。"
                            f"把该文件移到 `{target}` 下再试。"
                        )
                    else:
                        hint = (
                            f"`{where}` 不在引擎的查找路径上（仅认 `{target}` 顶层）。"
                            f"把该文件移到 `{target}` 下再试。"
                        )
                else:
                    sample = "、".join(f"`{item['relPath']}`" for item in unreachable[:3])
                    more = f" 等 {len(unreachable)} 个" if len(unreachable) > 3 else ""
                    if fallback_supported:
                        hint = (
                            f"该角色的文件都不在主根的查找路径上（如 {sample}{more}）。"
                            f"主根只认 `{target}` 顶层、按固定文件名查找，不递归子目录。"
                            f"把引擎需要的那一个放到 `{target}` 下再试。"
                        )
                    else:
                        hint = (
                            f"该角色的文件都不在引擎的查找路径上（如 {sample}{more}）。"
                            f"引擎只认 `{target}` 顶层、按固定文件名查找，不递归子目录、也不跨根。"
                            f"把引擎需要的那一个放到 `{target}` 下再试。"
                        )
                if fallback_supported:
                    message = (
                        f"主模型根里没有引擎可用的{label}：文件位置或文件名不符合主根的查找规则；"
                        "tela 0.6.1 会尝试回退查找，可能仍能加载"
                    )
                else:
                    message = f"引擎找不到它要的{label}：文件位置或文件名不符合引擎的查找规则"
            else:
                expected = ENGINE_FIXED_ASSETS.get(role, ())
                need = f"（它需要 `{expected[0]}`）" if expected else ""
                if fallback_supported:
                    message = (
                        f"主模型根里没有引擎可用的{label}：主根里没有这类文件；"
                        "tela 0.6.1 会尝试回退查找，可能仍能加载"
                    )
                    hint = (
                        f"把引擎需要的{label}放进 `{target}`{need}。"
                        "引擎优先按固定文件名在模型根查找。"
                    )
                else:
                    message = f"引擎找不到它要的{label}：模型根里没有这类文件"
                    hint = (
                        f"把引擎需要的{label}放进 `{target}`{need}。"
                        "引擎按固定文件名查找，不递归子目录、也不跨根。"
                    )
            _add(
                issues,
                "V22_MODEL_NAME_MISMATCH",
                22,
                level,
                message,
                field="model.checkpoint",
                hint=hint + note_suffix,
                fix={
                    "kind": "openSettings",
                    "label": "打开模型路径设置",
                    "route": "#/settings/paths",
                },
            )


def _estimate_bytes(spec: dict[str, Any]) -> int:
    out = spec.get("output") or {}
    try:
        frames = int(out.get("frames") or 1)
    except (TypeError, ValueError, OverflowError):
        frames = 1
    if frames == 1:
        return 20 * 1024**2
    return int(max(10 * 1024**2, frames / 24.0 * 2 * 1024**2))


def _writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=str(path), prefix=".tela-probe-", delete=True):
            return True
    except (OSError, ValueError):
        return False


def _rule_output_dir(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    # A RefMod build writes into the model tree, not the render output
    # directory; checking (or blocking on) that directory would be noise.
    if str(spec.get("mode") or "") == "refmod":
        return
    raw = str((spec.get("output") or {}).get("dir") or "").strip()
    if raw:
        try:
            target: Path | None = Path(raw).expanduser()
        except (OSError, ValueError, RuntimeError):
            _add(
                issues,
                "V23_OUTPUT_DIR",
                23,
                "block",
                "输出目录路径无效",
                field="output.dir",
                hint="换一个当前用户可写的目录。",
                fix={"kind": "openSettings", "label": "更换输出目录", "route": "#/settings/paths"},
            )
            return
    else:
        target = ctx.output_dir
    if target is None:
        return
    if not _writable(target):
        _add(
            issues,
            "V23_OUTPUT_DIR",
            23,
            "block",
            "输出目录不可写",
            field="output.dir",
            hint="换一个当前用户可写的目录。",
            fix={"kind": "openSettings", "label": "更换输出目录", "route": "#/settings/paths"},
        )
        return
    try:
        usage = shutil.disk_usage(target)
    except (OSError, ValueError):
        return
    estimate = _estimate_bytes(spec)
    if usage.free < estimate:
        _add(
            issues,
            "V23_OUTPUT_DIR",
            23,
            "block",
            f"磁盘剩余空间不足（需要约 {estimate // (1024**2)} MB）",
            field="output.dir",
            hint="清理磁盘或更换输出目录。",
        )
    elif usage.free < 2 * 1024**3:
        _add(
            issues,
            "V23_OUTPUT_DIR",
            23,
            "warn",
            "磁盘剩余空间低于 2 GB",
            field="output.dir",
            hint="长视频可能写满磁盘。",
        )


def _rule_window(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    memory = spec.get("memory") or {}
    try:
        frames = int(memory.get("windowFrames") or 0)
        overlap = int(memory.get("windowOverlap") or 0)
    except (TypeError, ValueError, OverflowError):
        return
    if frames > 0 and overlap >= frames:
        _add(
            issues,
            "V24_WINDOW_OVERLAP",
            24,
            "block",
            "window-overlap 必须小于 window-frames",
            field="memory.windowOverlap",
            hint=f"当前 window-frames={frames}，overlap={overlap}。",
            fix={"kind": "set", "label": "改为 1/3 窗口", "value": max(0, frames // 3)},
        )


def _rule_long_video(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    out = spec.get("output") or {}
    memory = spec.get("memory") or {}
    try:
        frames = int(out.get("frames") or 1)
        window = int(memory.get("windowFrames") or 0)
    except (TypeError, ValueError, OverflowError):
        return
    budget = str(memory.get("vramBudget") or "auto")
    if frames > 209 and window == 0 and budget in {"", "auto"}:
        _add(
            issues,
            "V25_LONG_VIDEO_VRAM",
            25,
            "warn",
            f"{frames} 帧长视频未开窗，显存风险较高",
            field="memory.windowFrames",
            hint="建议设置 window-frames / overlap，或选择 6–12 GB 预算。",
            fix={"kind": "set", "label": "启用 warmup:4:5 窗口", "value": 141},
        )


def _window_count(frames: int, window: int, overlap: int) -> int:
    """How many context windows tela will render for these settings.

    Mirrors the engine's plan: windows advance by ``window - overlap`` frames and
    the last one ends past the clip, so ``1 + ceil((frames - window) / step)``.
    """
    if window <= 0 or frames <= window:
        return 1
    step = max(1, window - overlap)
    return 1 + -((window - frames) // step)


def _prompt_beats(text: str) -> list[str]:
    """Split a prompt into per-window beats the way the engine does.

    ``||`` (or ``|``) only separates when whitespace surrounds it; otherwise tela
    keeps the whole prompt as one beat and tells the user to add spaces.
    """
    if not text.strip():
        return []
    parts = re.split(r"\s+\|\|?\s+", text)
    return [part for part in parts if part.strip()]


def window_plan(spec: dict[str, Any]) -> dict[str, Any] | None:
    """Windowed-render geometry for ``spec``, or None when windowing is off.

    The workbench shows this verbatim (window count, per-window time span, how
    many beats are already written), so the numbers cannot drift from what the
    engine will actually plan.
    """
    memory = spec.get("memory") or {}
    out = spec.get("output") or {}
    try:
        frames = int(out.get("frames") or 1)
        window = int(memory.get("windowFrames") or 0)
        overlap = int(memory.get("windowOverlap") or 0)
    except (TypeError, ValueError, OverflowError):
        return None
    if window <= 0:
        return None
    overlap = max(0, min(overlap, window - 1))
    windows = _window_count(frames, window, overlap)
    text = str((spec.get("prompt") or {}).get("text") or "")
    return {
        "windows": windows,
        "windowFrames": window,
        "overlap": overlap,
        "stepFrames": max(1, window - overlap),
        "frames": max(1, frames),
        "beats": len(_prompt_beats(text)),
    }


def _rule_window_prompt_beats(
    spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]
) -> None:
    """Every context window needs its own prompt beat.

    With one beat and N windows the engine feeds the *entire* prompt to each
    window, so every window re-renders the whole beat list - a 25 s multi-shot
    script comes back as the same sequence ~N times ("重复画面"), while when
    there are fewer beats than windows the last beat is reused for the rest.
    tela stays silent about the single-beat case, so the workbench has to say it.
    """
    plan = window_plan(spec)
    if plan is None:
        return
    windows = plan["windows"]
    if windows < 2:
        return
    if str(spec.get("mode") or "") == "storyboard":
        # 故事板 already gets one beat per shot from --shots.
        return
    beats = plan["beats"]
    if beats == windows:
        return
    if beats <= 1:
        message = f"分窗渲染 {windows} 个窗口，但提示词只有 {beats or 0} 段，每个窗口都会重绘整段"
        hint = (
            "同一段提示词在窗口间重复执行，成片容易出现重复画面。"
            f"用 ' || ' 把提示词拆成 {windows} 段（每窗一段），或把 window-frames 调大以减少窗口数。"
        )
    elif beats < windows:
        message = f"分窗渲染 {windows} 个窗口，但只有 {beats} 段提示词，最后一段会重复用于剩余窗口"
        hint = f"再补 {windows - beats} 段（用 ' || ' 分隔），让每个窗口各有自己的提示词。"
    else:
        message = f"提示词拆成了 {beats} 段，但只有 {windows} 个窗口，多出的 {beats - windows} 段会被忽略"
        hint = "把 ' || ' 段数降到窗口数，或调小 window-frames 让窗口数变多。"
    # No ``set`` fix: the only repair is rewriting the prompt, and a one-click
    # value would replace the user's script with a placeholder.
    _add(
        issues,
        "V28_WINDOW_PROMPT_BEATS",
        28,
        "warn",
        message,
        field="prompt.text",
        hint=hint,
    )


def storyboard_supported(capabilities: dict[str, Any] | None) -> bool | None:
    """Whether the engine takes ``--shots``; ``None`` when capabilities are unknown.

    ``V27`` only inspects ``advanced.extraArgs``, so it never sees the ``--shots``
    that the storyboard path adds. The runner reuses this same verdict, so the
    preflight and the enqueue gate cannot disagree.
    """
    if not capabilities:
        return None
    if "render" not in (capabilities.get("subcommands") or []):
        return False
    return "--shots" in (capabilities.get("flags") or [])


def refmod_supported(capabilities: dict[str, Any] | None) -> bool | None:
    """Whether the engine advertises the ``refmod`` subcommand; ``None`` = unknown."""
    if not capabilities:
        return None
    return "refmod" in (capabilities.get("subcommands") or [])


def storyboard_totals(spec: dict[str, Any]) -> tuple[int, float, list[int]]:
    """Frame count per shot, the summed total and the derived seconds.

    tela does not sum shots: its dry-run reports the global ``--frames`` (or 0).
    Everything the UI shows as a total must therefore come from here and be
    labelled as an estimate for the progress bar, not as the engine's own count.
    """
    out = spec.get("output") or {}
    default_frames = _safe_frames(out.get("frames"))
    per_shot: list[int] = []
    for shot in _as_shot_list(spec):
        frames = shot.get("frames")
        seconds = shot.get("seconds")
        if isinstance(frames, int) and not isinstance(frames, bool) and frames > 0:
            per_shot.append(frames)
        elif isinstance(seconds, (int, float)) and not isinstance(seconds, bool) and seconds > 0:
            # Same 17k+5 snapping the engine applies when it turns a shot's
            # ``seconds`` into frames, so the estimate matches the shot list.
            # A shot may be shorter than one second, so this conversion must not
            # inherit the whole-clip 1 s floor: that turned a 22-frame shot into
            # 39 and a 5-frame shot into 39 in the per-shot totals.
            per_shot.append(
                frames_for_duration(seconds, max_seconds=300, min_seconds=1 / FRAMES_PER_SECOND)
            )
        else:
            # No per-shot length: tela falls back to the global ``--frames``.
            per_shot.append(default_frames)
    total = sum(per_shot)
    return total, total / FRAMES_PER_SECOND, per_shot


def _safe_frames(value: Any) -> int:
    try:
        frames = int(value)
    except (TypeError, ValueError, OverflowError):
        return 1
    return frames if frames > 0 else 1


def _as_shot_list(spec: dict[str, Any]) -> list[dict[str, Any]]:
    shots = (spec.get("storyboard") or {}).get("shots")
    if not isinstance(shots, list):
        return []
    return [item for item in shots if isinstance(item, dict)]


def _rule_storyboard(
    spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]
) -> None:
    """Rule 30: a storyboard needs renderable shots and an engine that takes them.

    Blank prompts, off-grid frames and dropped fields are reported by
    ``command.normalize_shots`` (rule 30 as well) and surface through
    ``prepare_spec``'s notices. The runner's enqueue gate now forwards those
    notices for storyboard mode (``notices_for_mode``), but this rule
    still re-derives them by calling the same sanitizer the argv builder uses:
    ``/api/validate`` previews the spec without going through ``submit``, so the
    workbench must show the same blockers the gate would raise.
    """
    if str(spec.get("mode") or "") != "storyboard":
        return
    supported = storyboard_supported(ctx.capabilities)
    # ``supported is False`` only: unknown capabilities (``None``) must not block,
    # because ``/api/validate`` does not always have an engine to probe.
    if supported is False:
        _add(
            issues,
            "V30_STORYBOARD_UNSUPPORTED",
            30,
            "block",
            "当前引擎不支持 --shots，无法整体渲染故事板",
            field="storyboard",
            hint="在「设置 → 引擎」更新或切换到支持 --shots 的版本；也可把镜头逐条加入队列分批渲染。",
            fix={"kind": "openSettings", "label": "打开引擎设置", "route": "#/settings/engine"},
        )
    shots = _as_shot_list(spec)
    if not shots:
        _add(
            issues,
            "V30_STORYBOARD_SHOTS",
            30,
            "block",
            "故事板还没有镜头",
            field="storyboard.shots",
            hint="至少添加一个镜头并写好提示词，才能整体渲染。",
        )
        return
    # ``prepare_spec`` sanitizes the shots and returns findings in its *notices*;
    # the runner's enqueue gate forwards those for storyboard mode, and
    # re-deriving them here is what keeps ``/api/validate`` (which never calls
    # ``submit``) reporting the same blockers. The server de-duplicates the
    # overlap with the notices (see ``dedupe_issues``).
    normalized, shot_issues = normalize_shots(shots)
    issues.extend(shot_issues)
    engine_version = str((ctx.capabilities or {}).get("version") or "")
    shot_cap = storyboard_max_shots(_engine_version_text(ctx))
    if len(normalized) > shot_cap:
        _add(
            issues,
            "V30_STORYBOARD_SHOT_CAP",
            30,
            "block",
            f"当前引擎一次最多渲染 {shot_cap} 个镜头，故事板有 {len(normalized)} 镜",
            field="storyboard.shots",
            hint=f"当前引擎一次最多渲染 {shot_cap} 个镜头；删掉多余的镜头，或把故事板拆成两块分别渲染。",
        )
    old_engine = bool(engine_version) and not storyboard_supports_chain(engine_version)
    # Optional global refs are argv-level (``--ref`` next to ``--shots``), so a
    # shot that names <Picture N> must stay inside that shared list. A 0.5.22
    # shot can also carry its own refs; those extend the numbering for that shot.
    # Only images get a <Picture N> label (videos are <Video K>, audio is
    # <Audio N>); the regular picture-range rule only reads ``spec.prompt.text``,
    # which is empty for a storyboard, so the per-shot scan has to live here.
    global_pictures = sum(
        1 for ref in spec.get("refs") or [] if ref.get("kind") == "image"
    )
    for shot_index, shot in enumerate(normalized):
        if shot.get("chain") and shot_index == 0:
            _add(
                issues,
                "V30_STORYBOARD_CHAIN_FIRST",
                30,
                "info",
                "第 1 镜没有上一镜可衔接，chain 会被忽略",
                field="storyboard.shots.0.chain",
            )
        if shot.get("chain") and (shot.get("firstFrame") == "prev" or shot.get("lastFrame") == "prev"):
            _add(
                issues,
                "V30_STORYBOARD_CHAIN_CONFLICT",
                30,
                "block",
                f"第 {shot_index + 1} 镜同时启用了 chain 与 prev 关键帧",
                field=f"storyboard.shots.{shot_index}.chain",
                hint="二者表达同一种「接上一镜」；保留 chain，清掉首/尾帧的 prev。",
            )
        new_fields = [
            key
            for key in ("chain", "firstFrame", "lastFrame", "refs", "refmods", "cfg")
            if shot.get(key) not in (None, False, "", [], {})
        ]
        if old_engine and new_fields:
            _add(
                issues,
                "V30_STORYBOARD_CHAIN_UNSUPPORTED",
                30,
                "warn",
                f"当前引擎 {engine_version} 不支持镜头字段 {', '.join(new_fields)}，渲染时会被忽略",
                field=f"storyboard.shots.{shot_index}",
                hint="升级到 tela 0.5.22+ 后再使用镜头参考/串接。",
            )
        per_shot_pictures = sum(
            1 for ref in shot.get("refs") or [] if ref.get("kind") == "image"
        )
        picture_count = global_pictures + per_shot_pictures
        text = str(shot.get("prompt") or "")
        out_of_range: set[int] = set()
        for match in PICTURE_RE.finditer(text):
            # CPython refuses to parse integers beyond its digit limit; a huge
            # placeholder in a shot prompt must not turn validation into a 500.
            try:
                picture = int(match.group(1))
            except (TypeError, ValueError, OverflowError):
                continue
            if picture < 1 or picture > picture_count:
                out_of_range.add(picture)
        for picture in sorted(out_of_range):
            _add(
                issues,
                "V30_STORYBOARD_PICTURE_RANGE",
                30,
                "block",
                f"第 {shot_index + 1} 镜引用了 <Picture {picture}>，但这一镜只有 {picture_count} 个图片参考",
                field=f"storyboard.shots.{shot_index}.prompt",
                hint="在这一镜的「镜头参考」或右侧「全局参考」里补充图片素材；视频参考用 <Video 1..K>，音频参考用 <Audio 1..N>。",
            )


def _rule_refmod(
    spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]
) -> None:
    """Rule 31: a RefMod build needs references, a legal name and a free target.

    The engine writes the artefact itself (``tela refmod -o <path>``), so this
    rule is the only place that refuses a build before a job is queued: a bad
    name would otherwise only surface as the engine's own path error, and a
    taken name would silently replace an existing RefMod.
    """
    if str(spec.get("mode") or "") != "refmod":
        return
    supported = refmod_supported(ctx.capabilities)
    if supported is False:
        _add(
            issues,
            "V31_REFMOD_UNSUPPORTED",
            31,
            "block",
            "当前引擎不支持 refmod 子命令",
            field="refmod",
            hint="在「设置 → 引擎」更新到带 refmod 的版本。",
            fix={"kind": "openSettings", "label": "打开引擎设置", "route": "#/settings/engine"},
        )

    refs = [item for item in spec.get("refs") or [] if str(item.get("path") or "").strip()]
    visual = [item for item in refs if item.get("kind") in {"image", "video"}]
    if not visual:
        _add(
            issues,
            "V31_REFMOD_REFS",
            31,
            "block",
            "RefMod 至少需要一个图片或视频参考",
            field="refs",
            hint="在「参考素材」里添加图片或视频；音频不能编码成视觉潜变量。",
        )
    elif len(refs) > len(visual):
        _add(
            issues,
            "V31_REFMOD_AUDIO_REF",
            31,
            "warn",
            "音频参考不会参与 RefMod 编码",
            field="refs",
            hint="RefMod 只编码视觉参考，移除音频或改用图片 / 视频。",
        )

    block = spec.get("refmod") or {}
    out_name = refmod_name(block.get("outName"))
    models_root = (ctx.models or {}).get("root") if ctx.models else None
    if not out_name:
        _add(
            issues,
            "V31_REFMOD_NAME",
            31,
            "block",
            "请填写 RefMod 输出文件名",
            field="refmod.outName",
            hint="例如 my_character；最终写入 refmods/<名字>.safetensors。",
        )
    else:
        target = refmod_target_path(models_root, out_name)
        if target is None:
            _add(
                issues,
                "V31_REFMOD_NAME",
                31,
                "block",
                f"输出文件名不合法：{block.get('outName')}",
                field="refmod.outName",
                hint="不能包含路径分隔符、<>:\"/\\|?* 或使用 Windows 保留设备名；扩展名只能是 .safetensors。",
            )
        elif target.exists() and not block.get("overwrite"):
            _add(
                issues,
                "V31_REFMOD_EXISTS",
                31,
                "block",
                f"同名 RefMod 已存在：{target.name}",
                field="refmod.outName",
                hint="换一个名字，或勾选「覆盖同名文件」。",
                fix={"kind": "set", "label": "允许覆盖", "value": True},
            )

    dtype = str(block.get("dtype") or "").strip().lower()
    if dtype not in REFMOD_DTYPES:
        _add(
            issues,
            "V31_REFMOD_DTYPE",
            31,
            "block",
            f"不支持的 dtype：{block.get('dtype')}",
            field="refmod.dtype",
            hint="可选 f32 / f16 / bf16；f16 体积约为 f32 的一半。",
            fix={"kind": "set", "label": "使用 f32", "value": "f32"},
        )
    try:
        retention = float(block.get("retention"))
    except (TypeError, ValueError, OverflowError):
        retention = -1.0
    if not 0.0 <= retention <= 1.0:
        _add(
            issues,
            "V31_REFMOD_RETENTION",
            31,
            "block",
            "保留度必须在 0–1 之间",
            field="refmod.retention",
            hint="数值越高越贴近参考素材，越低越容易接受新提示词。",
            fix={"kind": "set", "label": "使用 0.8", "value": 0.8},
        )
    try:
        frames = int(block.get("frames") or 0)
    except (TypeError, ValueError, OverflowError):
        frames = -1
    if frames < 0 or frames > MAX_REFMOD_FRAMES:
        _add(
            issues,
            "V31_REFMOD_FRAMES",
            31,
            "block",
            f"采样帧数必须在 0–{MAX_REFMOD_FRAMES} 之间（0 = 由引擎决定）",
            field="refmod.frames",
            fix={"kind": "set", "label": "留空", "value": 0},
        )
    try:
        seconds = float(block.get("maxSeconds") or 0)
    except (TypeError, ValueError, OverflowError):
        seconds = -1.0
    if seconds < 0 or seconds > MAX_REFMOD_SECONDS:
        _add(
            issues,
            "V31_REFMOD_SECONDS",
            31,
            "block",
            f"最大秒数必须在 0–{MAX_REFMOD_SECONDS} 之间（0 = 不限制）",
            field="refmod.maxSeconds",
            fix={"kind": "set", "label": "不限制", "value": 0},
        )
    size = str(block.get("size") or "").strip()
    if size and not re.match(r"^\d+(?:\.\d+)?(?:mp)?$|^\d+x\d+$", size, re.I):
        _add(
            issues,
            "V31_REFMOD_SIZE",
            31,
            "block",
            f"尺寸写法无法识别：{size}",
            field="refmod.size",
            hint="用 0.25mp 这样的百万像素值，或 512x512 这样的宽高。",
        )
    mask = str(block.get("mask") or "").strip()
    if mask:
        try:
            exists = Path(os.path.expandvars(os.path.expanduser(mask))).is_file()
        except (OSError, ValueError):
            exists = False
        if not exists:
            _add(
                issues,
                "V31_REFMOD_MASK",
                31,
                "block",
                "指定的 mask 文件不存在",
                field="refmod.mask",
                fix={"kind": "clear", "label": "清除 mask", "value": ""},
            )
    if not models_root:
        _add(
            issues,
            "V31_REFMOD_ROOT",
            31,
            "block",
            "还没有设置模型目录",
            field="refmod",
            hint="在「设置 → 路径」里选择模型根，RefMod 会写入 <模型根>/refmods/。",
            fix={"kind": "openSettings", "label": "打开路径设置", "route": "#/settings/paths"},
        )


def _guidance_valid(text: str) -> bool:
    for raw in text.split(","):
        part = raw.strip()
        if not part:
            return False
        low = part.lower()
        if low in {"off", "linear", "tcfg"}:
            continue
        if low.startswith("zero-star"):
            if low not in {"zero-star", "zero-star:zero-init"}:
                return False
            continue
        if low.startswith("apg"):
            pieces = low.split(":")
            if len(pieces) > 4 or any(
                not re.fullmatch(r"\d+(?:\.\d+)?", piece) for piece in pieces[1:]
            ):
                return False
            continue
        if low.startswith("norm="):
            value, _, stage = low[5:].partition(":")
            if not re.fullmatch(r"\d+(?:\.\d+)?", value):
                return False
            if stage and stage not in {"pre", "post"}:
                return False
            continue
        return False
    return True


def _slg_valid(text: str) -> bool:
    if text.lower() in {"off", "none"}:
        return True
    head, _, modifiers = text.partition(":")
    for item in head.split(","):
        match = re.fullmatch(r"(\d+)(?:\.\.(\d+))?", item.strip())
        if not match:
            return False
        start = int(match.group(1))
        end = int(match.group(2)) if match.group(2) else start
        if not (0 <= start <= 49 and 0 <= end <= 49 and start <= end):
            return False
    for modifier in modifiers.split(":") if modifiers else []:
        key, _, value = modifier.partition("=")
        if key == "scale":
            if not re.fullmatch(r"\d+(?:\.\d+)?", value):
                return False
        elif key == "range":
            left, _, right = value.partition("..")
            if not (re.fullmatch(r"\d+(?:\.\d+)?", left) and re.fullmatch(r"\d+(?:\.\d+)?", right)):
                return False
            if not (0 <= float(left) <= float(right) <= 1):
                return False
        elif key == "rescale":
            if not re.fullmatch(r"\d+(?:\.\d+)?", value) or not 0 <= float(value) <= 1:
                return False
        else:
            return False
    return True


def _rule_advanced_sampling(
    spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]
) -> None:
    """Rule 32: guidance / slg / dial grammar and engine capability gates."""
    sampling = spec.get("sampling") or {}
    flags = set((ctx.capabilities or {}).get("flags") or [])
    known = bool(ctx.capabilities)
    guidance = str(sampling.get("guidance") or "").strip()
    slg = str(sampling.get("slg") or "").strip()
    dials = [item for item in spec.get("dials") or [] if isinstance(item, dict)]
    cfg = sampling.get("cfg")
    try:
        cfg_value = float(cfg)
    except (TypeError, ValueError):
        cfg_value = 1.0
    if guidance:
        if known and "--guidance" not in flags:
            _add(
                issues,
                "V32_GUIDANCE_UNSUPPORTED",
                32,
                "block",
                "当前引擎不支持 --guidance",
                field="sampling.guidance",
                hint="升级到 tela 0.5.20+，或清空这个字段。",
            )
        elif guidance.lower() not in {"off", "linear"} and cfg_value <= 1.0:
            _add(
                issues,
                "V32_GUIDANCE_CFG",
                32,
                "block",
                "--guidance 需要 cfg > 1.0",
                field="sampling.cfg",
                hint="把 CFG 调到例如 3.5，或把 guidance 设为 off / linear。",
            )
        if not _guidance_valid(guidance):
            _add(
                issues,
                "V32_GUIDANCE_INVALID",
                32,
                "block",
                "guidance 语法不受支持",
                field="sampling.guidance",
                hint="示例：zero-star,tcfg,norm=1.0；apg:0.5:0.3；off / linear。",
            )
    if slg:
        if known and "--slg" not in flags:
            _add(
                issues,
                "V32_SLG_UNSUPPORTED",
                32,
                "block",
                "当前引擎不支持 --slg",
                field="sampling.slg",
                hint="升级到 tela 0.5.21+，或清空这个字段。",
            )
        if not _slg_valid(slg):
            _add(
                issues,
                "V32_SLG_INVALID",
                32,
                "block",
                "slg 语法不受支持",
                field="sampling.slg",
                hint="块索引 0..49，例如 7..9:scale=3.0:range=0.01..0.15；off 关闭。",
            )
    for index, dial in enumerate(dials):
        if not str(dial.get("ref") or "").strip():
            _add(
                issues,
                "V32_DIAL_REF",
                32,
                "block",
                "dial 缺少名称或路径",
                field=f"dials.{index}.ref",
            )
        strength = dial.get("strength")
        if strength is not None:
            try:
                numeric = float(strength)
            except (TypeError, ValueError):
                numeric = -1
            if not (0 <= numeric <= 10):
                _add(
                    issues,
                    "V32_DIAL_STRENGTH",
                    32,
                    "block",
                    "dial 强度必须在 0–10",
                    field=f"dials.{index}.strength",
                )
    if dials and known and "--dial" not in flags:
        _add(
            issues,
            "V32_DIAL_UNSUPPORTED",
            32,
            "block",
            "当前引擎不支持 --dial",
            field="dials",
            hint="升级到 tela 0.5.20+，或移除这些 dial。",
        )


LATENT_MIN_ENGINE = (0, 5, 20)
LATENT_BLOCKED_MODES = {"dub", "refmod", "quantize", "replay", "storyboard", "long-video"}


def _latent_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return 0


def _latent_supported(ctx: ValidationContext) -> bool:
    caps = ctx.capabilities
    if not caps:
        return True
    if "latentUpscaler" in caps:
        return bool(caps["latentUpscaler"])
    return version_key(str(caps.get("version") or "")) >= LATENT_MIN_ENGINE


def _rule_latent_upscale(
    spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]
) -> None:
    """Rule 33: SelfLift / ``--latent-upscaler`` split-mode constraints."""
    up = spec.get("latentUpscale") or {}
    if not up.get("enabled"):
        return

    if not _latent_supported(ctx):
        _add(
            issues,
            "V33_LATENT_UNSUPPORTED",
            33,
            "block",
            "当前引擎不支持 --latent-upscaler",
            field="latentUpscale.enabled",
            hint="升级到 tela 0.5.20+（含音频建议 0.5.22+），或关闭这个开关。",
        )

    mode = str(spec.get("mode") or "")
    if mode in LATENT_BLOCKED_MODES or mode.startswith("image"):
        _add(
            issues,
            "V33_LATENT_MODE",
            33,
            "block",
            f"模式 {mode} 不支持两段式潜空间放大",
            field="latentUpscale.enabled",
            hint="SelfLift 只用于单段视频；故事板 / 长视频 / 配音 / 静图请先关闭。",
        )

    sampling = spec.get("sampling") or {}
    steps = _latent_int(sampling.get("steps"))
    stage1 = _latent_int(up.get("stage1Steps"))
    if stage1 <= 0 or stage1 >= steps:
        _add(
            issues,
            "V33_LATENT_STEPS",
            33,
            "block",
            "首段步数必须大于 0 且小于总步数",
            field="latentUpscale.stage1Steps",
            hint=f"当前 stage1={stage1}，steps={steps}；第二段步数 = steps - stage1。",
        )
    knots = [item for item in str(sampling.get("knots") or "").split(",") if item.strip()]
    # ``--knots`` are sigma *boundaries*: ``steps`` intervals need ``steps + 1``
    # values. When the count is short by one the engine reports
    # "has N-1 steps, expected S1+S2" (e.g. "has 7 steps, expected 6+2=8").
    if knots and len(knots) - 1 != steps:
        _add(
            issues,
            "V33_LATENT_KNOTS",
            33,
            "block",
            "自定义 knots 的数量必须是总步数 + 1",
            field="sampling.knots",
            hint=f"knots 有 {len(knots)} 个，steps={steps}；{steps} 步需要 {steps + 1} 个值。",
        )

    model = str(up.get("model") or "").strip()
    if not model:
        _add(
            issues,
            "V33_LATENT_MODEL",
            33,
            "block",
            "缺少潜空间放大模型",
            field="latentUpscale.model",
            hint="把权重放到 <模型根>/latent_upscale_models/，然后在下拉框选择。",
        )
    elif ctx.models is not None:
        item = find_model(ctx.models, model, "latent_upscaler")
        if item is None or not Path(str(item.get("path") or "")).is_file():
            _add(
                issues,
                "V33_LATENT_MODEL_MISSING",
                33,
                "block",
                f"找不到潜空间放大模型：{model}",
                field="latentUpscale.model",
                hint="下载 minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors 到 latent_upscale_models/。",
            )
        elif item.get("engineResolvable") is False and not Path(model).is_absolute():
            _add(
                issues,
                "V33_LATENT_MODEL_RELATIVE",
                33,
                "block",
                "该模型不在模型根的顶层目录，引擎找不到",
                field="latentUpscale.model",
                hint="在下拉框里重新选择一次，让它写入绝对路径。",
            )

    target_w = _latent_int(up.get("targetWidth"))
    target_h = _latent_int(up.get("targetHeight"))
    if (target_w > 0) != (target_h > 0):
        _add(
            issues,
            "V33_LATENT_SIZE",
            33,
            "block",
            "目标宽高要么都填，要么都不填",
            field="latentUpscale.targetWidth",
        )
    elif target_w > 0 and target_h > 0:
        base_w, base_h = base_output_size(spec)
        if target_w % 32 or target_h % 32:
            _add(
                issues,
                "V33_LATENT_SIZE",
                33,
                "block",
                "目标宽高必须是 32 的倍数",
                field="latentUpscale.targetWidth",
                hint="改成 1920x1088 这类值，或留空使用倍率。",
            )
        elif (
            not spec.get("extendFollowSource")
            and base_w
            and base_h
            and (target_w <= base_w or target_h <= base_h)
        ):
            _add(
                issues,
                "V33_LATENT_SIZE",
                33,
                "block",
                "目标尺寸必须大于首段尺寸",
                field="latentUpscale.targetWidth",
                hint=f"首段 {base_w}x{base_h}，目标 {target_w}x{target_h}。",
            )

    memory = spec.get("memory") or {}
    try:
        window_frames = int(memory.get("windowFrames") or 0)
    except (TypeError, ValueError):
        window_frames = 0
    if window_frames > 0:
        _add(
            issues,
            "V33_LATENT_WINDOW",
            33,
            "block",
            "--latent-upscaler 的 split 模式不能与 --window-frames 同时使用",
            field="memory.windowFrames",
            hint="把 window-frames 设为 0，或关闭 SelfLift。",
        )

    inpaint = spec.get("inpaint") or {}
    if inpaint.get("canvas") or inpaint.get("mask") or inpaint.get("facefix"):
        _add(
            issues,
            "V33_LATENT_INPAINT",
            33,
            "block",
            "两段式潜空间放大不能与 canvas / mask / facefix 同时使用",
            field="inpaint.canvas",
        )
    try:
        denoise = float(inpaint.get("denoise")) if inpaint.get("denoise") is not None else 1.0
    except (TypeError, ValueError):
        denoise = 1.0
    if denoise < 1.0:
        _add(
            issues,
            "V33_LATENT_DENOISE",
            33,
            "block",
            "两段式潜空间放大不能与 denoise < 1.0 同时使用",
            field="inpaint.denoise",
        )

    if str((spec.get("model") or {}).get("dwdAdapter") or "").strip():
        _add(
            issues,
            "V33_LATENT_DWD",
            33,
            "block",
            "两段式潜空间放大不能与 --dwd-adapter 同时使用",
            field="model.dwdAdapter",
        )
    if (spec.get("viggle") or {}).get("remake"):
        _add(
            issues,
            "V33_LATENT_REMAKE",
            33,
            "block",
            "两段式潜空间放大不能与 --remake 同时使用",
            field="viggle.remake",
        )
    raw_extends = spec.get("extend") or []
    # A hand-edited draft may hold bare strings; those are still extend sources
    # without ``:soft``, and must not crash the rule.
    if raw_extends and not all(
        isinstance(item, dict) and item.get("soft") for item in raw_extends
    ):
        _add(
            issues,
            "V33_LATENT_EXTEND",
            33,
            "block",
            "两段式潜空间放大只能与 :soft 续写源同时使用",
            field="extend",
            hint="给每个续写源勾选 soft，或移除续写源。",
        )

    latent_conflict_flags = {
        "--upscaler",
        "--spectral",
        "--controlnet",
        "--stop-after-step",
        "--resume-step",
        "--canvas",
        "--mask",
        "--facefix",
    }
    for token in (spec.get("advanced") or {}).get("extraArgs") or []:
        text = str(token)
        if any(text == flag or text.startswith(flag + "=") for flag in latent_conflict_flags):
            _add(
                issues,
                "V33_LATENT_EXTRA_FLAG",
                33,
                "block",
                f"两段式潜空间放大不能与附加参数 {text} 同时使用",
                field="advanced.extraArgs",
            )

    guidance = str(sampling.get("guidance") or "").strip()
    slg = str(sampling.get("slg") or "").strip()
    # ``off`` means "disabled" in rule 32's grammar, so it is not a conflict.
    if (guidance and guidance.lower() != "off") or (slg and slg.lower() != "off"):
        _add(
            issues,
            "V33_LATENT_GUIDANCE",
            33,
            "warn",
            "guidance / slg 与两段式放大的组合尚未真机验证",
            field="sampling.guidance",
            hint="先清空 guidance / slg，或渲染一小段确认质量与步号。",
        )


def _rule_replay(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    """Rule 32: ``--from`` replay needs a readable source file."""
    if str(spec.get("mode") or "") != "replay":
        return
    source = str((spec.get("replay") or {}).get("from") or "").strip()
    if not source:
        _add(
            issues,
            "V32_REPLAY_SOURCE",
            32,
            "block",
            "引擎回放缺少 --from 源文件",
            field="replay.from",
        )
        return
    if not Path(source).is_file():
        _add(
            issues,
            "V32_REPLAY_SOURCE",
            32,
            "block",
            "引擎回放的源文件不存在",
            field="replay.from",
            hint=source,
        )


def _extend_frames_ok(frames: int) -> bool:
    return frames > 0 and ((frames - 5) % 17 == 0 or (frames - 39) % 51 == 0)


def _rule_extend(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    """Rule 32: ``--extend`` sources, frame locks and conflicting flags."""
    extends = [item for item in spec.get("extend") or [] if isinstance(item, dict)]
    if not extends:
        if spec.get("extendFollowSource") is True:
            _add(
                issues,
                "V32_EXTEND_EMPTY",
                32,
                "warn",
                "勾选了「跟随源片段尺寸」但没有添加续写源",
                field="extendFollowSource",
            )
        return
    flags = set((ctx.capabilities or {}).get("flags") or [])
    if ctx.capabilities and "--extend" not in flags:
        _add(
            issues,
            "V32_EXTEND_UNSUPPORTED",
            32,
            "block",
            "当前引擎不支持 --extend",
            field="extend",
            hint="升级到 tela 0.5.20+，或移除续写源。",
        )
    if str(spec.get("mode") or "") == "dub":
        _add(
            issues,
            "V32_EXTEND_DUB",
            32,
            "block",
            "--extend 不能与 --dub 同时使用",
            field="extend",
        )
    if str(spec.get("mode") or "") == "storyboard":
        _add(
            issues,
            "V32_EXTEND_STORYBOARD",
            32,
            "block",
            "--extend 不能与 --shots 同时使用",
            field="extend",
            hint="续写是单段外部源；故事板请用镜间衔接（chain）。",
        )
    if (spec.get("memory") or {}).get("windowFrames"):
        _add(
            issues,
            "V32_EXTEND_WINDOW",
            32,
            "block",
            "--extend 不能与 --window-frames 同时使用",
            field="memory.windowFrames",
        )
    extra_args = [str(item) for item in (spec.get("advanced") or {}).get("extraArgs") or []]
    if any(item == "--spectral" or item.startswith("--spectral=") for item in extra_args):
        _add(
            issues,
            "V32_EXTEND_SPECTRAL",
            32,
            "block",
            "--extend 不能与 --spectral 同时使用",
            field="advanced.extraArgs",
        )
    for index, item in enumerate(extends):
        path = str(item.get("path") or "").strip()
        field = f"extend.{index}.path"
        if not path or not Path(path).is_file():
            _add(
                issues,
                "V32_EXTEND_SOURCE",
                32,
                "block",
                f"续写源不存在：{path or '（空）'}",
                field=field,
            )
            continue
        frames = item.get("frames")
        if frames and not item.get("soft"):
            try:
                numeric = int(frames)
            except (TypeError, ValueError):
                numeric = -1
            if not _extend_frames_ok(numeric):
                _add(
                    issues,
                    "V32_EXTEND_FRAMES",
                    32,
                    "block",
                    "续写帧数不在 5+17k / 39+51k 的锁定边界上",
                    field=f"extend.{index}.frames",
                    hint="改成例如 39、56、73；不锁定就勾选 soft。",
                )
        at = item.get("at")
        if at is not None and int(at) < -1:
            _add(
                issues,
                "V32_EXTEND_AT",
                32,
                "block",
                "续写起点 at 必须 ≥ -1",
                field=f"extend.{index}.at",
            )


def _rule_dub(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    """Rule 32: ``--dub`` needs a video source and no visual conditioning."""
    if str(spec.get("mode") or "") != "dub":
        return
    source = str((spec.get("dub") or {}).get("source") or "").strip()
    if not source:
        _add(issues, "V32_DUB_SOURCE", 32, "block", "配音缺少源视频", field="dub.source")
    elif not Path(source).is_file():
        _add(
            issues,
            "V32_DUB_SOURCE",
            32,
            "block",
            "配音源视频不存在",
            field="dub.source",
            hint=source,
        )
    elif Path(source).suffix.lower() not in {".mp4", ".mov", ".mkv", ".webm"}:
        _add(
            issues,
            "V32_DUB_SOURCE_KIND",
            32,
            "block",
            "配音源必须是视频文件",
            field="dub.source",
        )
    if not str((spec.get("prompt") or {}).get("text") or "").strip():
        _add(issues, "V32_DUB_PROMPT", 32, "block", "配音需要提示词", field="prompt.text")
    if (spec.get("refs") or []) or spec.get("firstFrame") or spec.get("lastFrame"):
        _add(
            issues,
            "V32_DUB_VISUAL_INPUT",
            32,
            "block",
            "配音不重绘画面，不能带参考素材 / 首尾帧",
            field="refs",
            hint="移除素材槽里的内容，只保留源视频与提示词。",
        )
    if spec.get("refmods"):
        _add(
            issues,
            "V32_DUB_REFMOD",
            32,
            "block",
            "配音模式不能挂 RefMod",
            field="refmods",
        )
    if (spec.get("audio") or {}).get("mode") == "file":
        _add(
            issues,
            "V32_DUB_AUDIO_FILE",
            32,
            "block",
            "配音会用生成音频替换源音轨，不能同时给 --audio 文件",
            field="audio.mode",
        )
    out = spec.get("output") or {}
    fmt = str(out.get("format") or "mp4").lower()
    name = str(out.get("name") or "").strip()
    if name:
        suffix = Path(name).suffix.lower()
        allowed = {".mp4", ".wav", ".flac", ".mp3"}
        if suffix not in allowed:
            _add(
                issues,
                "V32_DUB_FORMAT",
                32,
                "block",
                "配音输出扩展名不受支持",
                field="output.name",
                hint="只支持 .mp4 / .wav / .flac / .mp3。",
            )
        elif suffix != f".{fmt}":
            _add(
                issues,
                "V32_DUB_FORMAT",
                32,
                "block",
                f"输出扩展名与格式 {fmt} 不一致",
                field="output.name",
            )
    flags = set((ctx.capabilities or {}).get("flags") or [])
    if ctx.capabilities and "--dub" not in flags:
        _add(
            issues,
            "V32_DUB_UNSUPPORTED",
            32,
            "block",
            "当前引擎不支持 --dub",
            field="dub.source",
            hint="升级到 tela 0.5.20+。",
        )


def _rule_advanced_refs(
    spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]
) -> None:
    """Rule 32: ``--ref ...:prompt`` limits, before the argv is built.

    The modifier is order-independent, but only image/video refs on a
    0.5.20+ engine qualify; audio, pinned slots and Viggle Remake reject it
    upstream, so the workbench must not offer a combination the engine will
    fail on.
    """
    refs = [ref for ref in spec.get("refs") or [] if isinstance(ref, dict)]
    prompt_refs = [(index, ref) for index, ref in enumerate(refs) if ref.get("promptOnly")]
    if not prompt_refs:
        return
    version = str((ctx.capabilities or {}).get("version") or "")
    legacy = bool(version) and version_key(version) < (0, 5, 20)
    mode = str(spec.get("mode") or "")
    remake = mode == "viggle-remake" or bool((spec.get("viggle") or {}).get("remake"))
    accel = spec.get("accel") or {}
    for index, ref in prompt_refs:
        field = f"refs.{index}.promptOnly"
        if legacy:
            _add(
                issues,
                "V32_REF_PROMPT_UNSUPPORTED",
                32,
                "block",
                f"当前引擎 {version} 不支持 --ref :prompt",
                field=field,
                hint="升级到 tela 0.5.20+，或关掉这个素材的「仅提示词」。",
            )
        if ref.get("kind") == "audio":
            _add(
                issues,
                "V32_REF_PROMPT_AUDIO",
                32,
                "block",
                "音频参考不能使用 :prompt",
                field=field,
                hint="关掉「仅提示词」，或换成图片 / 视频参考。",
            )
        if ref.get("pinnedIndex") is not None:
            _add(
                issues,
                "V32_REF_PROMPT_PINNED",
                32,
                "block",
                "被 --pins 固定为关键帧的素材不能使用 :prompt",
                field=field,
                hint="这个素材要参与关键帧，必须编码进 VAE，不能只进提示词。",
            )
        if remake:
            _add(
                issues,
                "V32_REF_PROMPT_REMAKE",
                32,
                "block",
                "Viggle Remake 不接受 :prompt 参考",
                field=field,
            )
    if (accel.get("refMask") or accel.get("refTokens") in {"codec", "pcrg"}) and prompt_refs:
        _add(
            issues,
            "V32_REF_PROMPT_MASK",
            32,
            "warn",
            ":prompt 与 --ref-mask / codec 参考缓存的语义可能冲突，引擎可能拒绝",
            field="refs",
            hint="同时使用前先确认引擎接受；否则关掉其中一项。",
        )


def _rule_output_name(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    from .command import default_output_path

    if str(spec.get("mode") or "") == "refmod":
        # The build names its artefact through ``refmod.outName``; a leftover
        # render name/template must not block it (rule 31 owns the check).
        return
    out = spec.get("output") or {}
    template = str(out.get("nameTemplate") or "").strip()
    explicit = str(out.get("name") or "").strip()
    if not template and not explicit:
        return
    if not str(out.get("dir") or "").strip():
        return
    if default_output_path(spec) is not None:
        return
    source = explicit or template
    _add(
        issues,
        "V29_OUTPUT_NAME_INVALID",
        29,
        "block",
        f"文件名模板渲染结果不可用：{source}",
        field="output.nameTemplate",
        hint="模板可用 {mode} / {seed} / {steps} / {frames} / {size} / {sampler}；不能含路径分隔符、.. 或 Windows 保留设备名。",
    )


def _rule_serve(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    if not ctx.serve_running:
        return
    _add(
        issues,
        "V26_SERVE_RUNNING",
        26,
        "warn",
        "tela serve 正在运行，本地渲染会争抢显存",
        hint="建议先停止 serve，或改为调用 serve API。",
        fix={"kind": "switchMode", "label": "查看服务", "route": "#/serve"},
    )


def _ideogram_size_problem(out: dict[str, Any]) -> str | None:
    width = 0
    height = 0
    try:
        width = int(out.get("width") or 0)
        height = int(out.get("height") or 0)
    except (TypeError, ValueError, OverflowError):
        width = height = 0
    if (width <= 0 or height <= 0) and isinstance(out.get("size"), str):
        match = re.match(r"^\s*(\d+)\s*[xX*]\s*(\d+)\s*$", out["size"])
        if match:
            width, height = int(match.group(1)), int(match.group(2))
    if width <= 0 or height <= 0:
        return None
    short, long = sorted((width, height))
    if short < IDEOGRAM_MIN_SIDE:
        return f"短边 {short} 小于 {IDEOGRAM_MIN_SIDE}"
    if long > IDEOGRAM_MAX_SIDE:
        return f"长边 {long} 超过 {IDEOGRAM_MAX_SIDE}"
    if width * height > IDEOGRAM_MAX_PIXELS:
        return f"总像素 {width}x{height} 超过 4096x4096 上限"
    if long / short > IDEOGRAM_MAX_ASPECT:
        return f"长宽比 {long}:{short} 超过 6:1"
    return None


def _rule_ideogram(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    """Rule 36: the Ideogram 4.6 family's own hard limits."""
    mode = str(spec.get("mode") or "")
    family = ctx.model_family
    is_mode = mode == IDEOGRAM_MODE
    if family != FAMILY_IDEOGRAM and not is_mode:
        return
    if family == FAMILY_IDEOGRAM and not is_mode:
        _add(
            issues,
            "V36_FAMILY",
            36,
            "block",
            f"Ideogram checkpoint 只能在 ideogram 模式使用（当前 {mode}）",
            field="model.checkpoint",
            hint="把模式切到「Ideogram 4.6 图像」，或在模型卡换回 H3 checkpoint。",
        )
        return
    checkpoint = str((spec.get("model") or {}).get("checkpoint") or "").strip()
    if is_mode and family != FAMILY_IDEOGRAM and checkpoint:
        _add(
            issues,
            "V36_FAMILY",
            36,
            "block",
            "ideogram 模式需要 Ideogram 4.6 checkpoint",
            field="model.checkpoint",
            hint="在模型卡选择 ideogram_4.6_int8_convrot.safetensors（或 bf16 权重）。",
        )
    version = _engine_version_text(ctx)
    if version and version_key(version) < IDEOGRAM_MIN_ENGINE:
        _add(
            issues,
            "V36_ENGINE",
            36,
            "block",
            f"当前引擎 {version} 不支持 Ideogram 4.6（需要 0.5.21+）",
            field="model.checkpoint",
            hint="在「设置 → 引擎」升级到 tela 0.6.1（推荐）或 0.5.21+。",
            fix={"kind": "openSettings", "label": "打开引擎设置", "route": "#/settings/engine"},
        )
    elif ctx.capabilities and ctx.capabilities.get("ideogram") is False:
        _add(
            issues,
            "V36_ENGINE",
            36,
            "block",
            "当前引擎没有报告 Ideogram 支持",
            field="model.checkpoint",
            hint="在「设置 → 引擎」升级到 tela 0.6.1（推荐）。",
            fix={"kind": "openSettings", "label": "打开引擎设置", "route": "#/settings/engine"},
        )
    sampling = spec.get("sampling") or {}
    sampler = str(sampling.get("sampler") or "").strip().lower()
    if sampler != "euler":
        _add(
            issues,
            "V36_SAMPLER",
            36,
            "block",
            f"Ideogram 4.6 只支持 euler 采样器（当前 {sampler or '（空）'}）",
            field="sampling.sampler",
            hint="把采样器改为 euler。",
            fix={"kind": "set", "label": "改用 euler", "value": "euler"},
        )
    try:
        cfg = float(sampling.get("cfg"))
    except (TypeError, ValueError, OverflowError):
        cfg = 1.0
    if math.isfinite(cfg) and abs(cfg - 1.0) > 1e-6:
        _add(
            issues,
            "V36_CFG",
            36,
            "block",
            f"Ideogram 4.6 是 CFG-free 模型，cfg 必须为 1.0（当前 {sampling.get('cfg')}）",
            field="sampling.cfg",
            hint="把 cfg 改回 1.0；负面提示词不会被读取。",
            fix={"kind": "set", "label": "改回 1.0", "value": 1.0},
        )
    if str((spec.get("prompt") or {}).get("negative") or "").strip():
        _add(
            issues,
            "V36_NEG_PROMPT",
            36,
            "block",
            "Ideogram 4.6 不读负面提示词",
            field="prompt.negative",
            hint="清空负面提示词；把限制条件写进正向提示词。",
            fix={"kind": "clear", "label": "清空负面提示词", "value": ""},
        )
    try:
        steps = int(sampling.get("steps") or 0)
    except (TypeError, ValueError, OverflowError):
        steps = 0
    if steps < 1:
        _add(
            issues,
            "V36_STEPS",
            36,
            "block",
            "Ideogram 4.6 的 steps 必须 ≥ 1",
            field="sampling.steps",
            hint="推荐 12 步。",
            fix={"kind": "set", "label": "设为 12", "value": 12},
        )
    quant = spec.get("quant") or {}
    dit = str(quant.get("dit") or "").strip().lower()
    if dit not in IDEOGRAM_ALLOWED_QUANT:
        _add(
            issues,
            "V36_DIT_QUANT",
            36,
            "block",
            f"Ideogram 4.6 的 quant.dit 只能是 int8 或 bf16（当前 {dit}）",
            field="quant.dit",
            hint="int8 适合 8–12 GB 显存；bf16 需要 ideogram_4.6_bf16 权重。",
            fix={"kind": "set", "label": "改用 int8", "value": "int8"},
        )
    elif dit == "bf16" and "int8" in Path(checkpoint).name.lower():
        _add(
            issues,
            "V36_DIT_QUANT",
            36,
            "block",
            "INT8 checkpoint 不能用 dit=bf16（引擎会直接拒绝）",
            field="quant.dit",
            hint="改用 dit=int8，或换成 ideogram_4.6_bf16.safetensors。",
            fix={"kind": "set", "label": "改用 int8", "value": "int8"},
        )
    refs = [ref for ref in (spec.get("refs") or []) if isinstance(ref, dict)]
    ref_problems: list[str] = []
    if len(refs) > IDEOGRAM_MAX_REFS:
        ref_problems.append(f"最多 {IDEOGRAM_MAX_REFS} 张参考图（当前 {len(refs)} 张）")
    kinds = sorted(
        {str(ref.get("kind") or "") for ref in refs if str(ref.get("kind") or "") != "image"}
    )
    if kinds:
        ref_problems.append(f"只接受图片参考（发现 {', '.join(kinds)}）")
    if any(ref.get("promptOnly") for ref in refs):
        ref_problems.append("不支持 :prompt 标记")
    if ref_problems:
        _add(
            issues,
            "V36_REFS",
            36,
            "block",
            "Ideogram 参考图无效：" + "；".join(ref_problems),
            field="refs",
            hint="只放 0–3 张图片；编辑时用 first image / second image 之类的自然语言指代。",
        )
    out = spec.get("output") or {}
    try:
        frames = int(out.get("frames") or 1)
    except (TypeError, ValueError, OverflowError):
        frames = 1
    video_problems: list[tuple[str, str]] = []
    if frames != 1:
        video_problems.append(("output.frames", f"frames 必须为 1（当前 {frames}）"))
    if str((spec.get("audio") or {}).get("mode") or "none") != "none":
        video_problems.append(("audio.mode", "Ideogram 是图片模式，不生成音频"))
    if spec.get("firstFrame") or spec.get("lastFrame"):
        video_problems.append(("firstFrame", "首帧 / 尾帧不适用于 Ideogram"))
    for key in ("knots", "guidance", "slg"):
        if str(sampling.get(key) or "").strip():
            video_problems.append((f"sampling.{key}", f"Ideogram 不支持 {key}"))
    if spec.get("extend"):
        video_problems.append(("extend", "Ideogram 不支持 extend 续写"))
    if spec.get("refmods"):
        video_problems.append(("refmods", "Ideogram 不支持 RefMod"))
    if spec.get("dials"):
        video_problems.append(("dials", "Ideogram 不支持 dials"))
    if (spec.get("latentUpscale") or {}).get("enabled"):
        video_problems.append(("latentUpscale.enabled", "Ideogram 不支持 SelfLift"))
    memory = spec.get("memory") or {}
    for key in ("windowFrames", "windowOverlap", "windowBlend", "windowRope"):
        if memory.get(key) not in (None, "", 0):
            video_problems.append((f"memory.{key}", "Ideogram 不支持长视频分窗"))
            break
    for field, message in video_problems:
        _add(
            issues,
            "V36_VIDEO",
            36,
            "block",
            message,
            field=field,
            hint="Ideogram 是单帧图片模式：清空这些视频字段，或切回对应视频模式。",
        )
    image_refs = [
        ref
        for ref in refs
        if str(ref.get("kind") or "") == "image" and str(ref.get("path") or "").strip()
    ]
    # Mirror ``command._ideogram_argv``: with image refs and followRefSize on,
    # the builder omits --width/--height/--size and the engine takes the
    # reference geometry, so a stale stored size must not block.
    follow = bool(image_refs) and (spec.get("ideogram") or {}).get("followRefSize") is not False
    size_problem = None if follow else _ideogram_size_problem(out)
    if size_problem:
        _add(
            issues,
            "V36_SIZE",
            36,
            "block",
            f"Ideogram 尺寸超出范围：{size_problem}",
            field="output.size",
            hint="短边 ≥ 256、长边 ≤ 8192、总像素 ≤ 4096x4096、长宽比 ≤ 6:1；推荐 12 MP 以内。",
        )
    name = str(out.get("name") or "").strip()
    suffix = Path(name).suffix.lower() if name else ""
    if suffix and suffix not in {".png", ".jpg", ".jpeg", ".webp"}:
        _add(
            issues,
            "V36_OUTPUT",
            36,
            "block",
            f"Ideogram 输出必须是图片（.png/.jpg/.jpeg/.webp），当前后缀是 {suffix}",
            field="output.name",
            hint="把输出文件名后缀改成 .png，或清空名字让应用自动生成。",
            fix={"kind": "clear", "label": "清空输出名", "value": ""},
        )
    if str(out.get("format") or "png").lower() != "png":
        _add(
            issues,
            "V36_OUTPUT",
            36,
            "block",
            "Ideogram 输出格式必须是 png",
            field="output.format",
            hint="把输出格式改回 png。",
            fix={"kind": "set", "label": "改用 png", "value": "png"},
        )


def _rule_flags(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    if not ctx.capabilities:
        return
    flags = set(ctx.capabilities.get("flags") or [])
    if not flags:
        return
    allowed = flags | {"--checkpoint"} | set(ctx.extra_allowed_flags)
    if (
        ctx.model_family == FAMILY_IDEOGRAM
        or str(spec.get("mode") or "") == IDEOGRAM_MODE
    ):
        # build_args picks the ideogram builder by mode, and tela accepts
        # --snapback for ideogram4 but does not list it in `render --help`;
        # flag probing cannot discover it. A stale H3 checkpoint still gets
        # the ideogram argv, so mode must allow it too.
        allowed |= {"--snapback"}
    try:
        args = build_args(
            spec,
            prompt_path="<preview>/prompt.txt",
            negative_path="<preview>/prompt-neg.txt",
        )
    except (TypeError, ValueError, OverflowError):
        # ``build_args`` is meant to be total, but validation must never crash a
        # request because a passthrough section was malformed.
        return
    missing = sorted(
        {
            token
            for token in args
            if token.startswith("--") and token not in allowed and token not in HIDDEN_FLAGS
        }
    )
    for flag in missing:
        _add(
            issues,
            "V27_FLAG_UNSUPPORTED",
            27,
            "block",
            f"当前引擎不支持参数 {flag}",
            hint="升级 tela，或在参数面板移除该选项。",
        )
