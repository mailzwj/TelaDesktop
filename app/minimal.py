"""Fixed-parameter "minimal render" profile.

The page deliberately exposes only material, prompt, aspect/resolution and clip
length. Everything else is pinned here so the workbench's full Spec surface
cannot drift from what the page claims to run.
"""

from __future__ import annotations

from typing import Any

from .models import ENGINE_FIXED_ASSETS, ROLE_DIRS, engine_model_value
from .spec import default_spec, frames_for_duration, prepare_spec

# The page/route is called 极简生成. Keep the ids identical to ``MODE_IDS`` so
# the normalizer and command builder need no special cases.
MINIMAL_MODES: tuple[dict[str, Any], ...] = (
    {
        "id": "t2v",
        "label": "文生视频",
        "description": "只写提示词，直接生成带语音的视频。",
        "inputs": [],
    },
    {
        "id": "i2v",
        "label": "首帧生视频",
        "description": "用一张首帧图驱动生成。",
        "inputs": ["frames"],
        "frames": ["firstFrame"],
    },
    {
        "id": "fl2va-keyframes",
        "label": "首尾帧生视频",
        "description": "首帧与尾帧约束生成过程。",
        "inputs": ["frames"],
        "frames": ["firstFrame", "lastFrame"],
    },
    {
        "id": "ref2va-multi",
        "label": "全能参考",
        "description": "人物、道具、场景多图参考合成。",
        "inputs": ["refs"],
    },
)
MINIMAL_MODE_IDS = tuple(item["id"] for item in MINIMAL_MODES)
DEFAULT_MODE = "ref2va-multi"

CHECKPOINT_MATCH = "Singularity"
CHECKPOINT_EXPECTED = "Minimax-h3_Singularity_ref2va_v3_int8.safetensors"
LORA_REF2VA_NAME = "pika_h3_flex_turbo_8step_hd_ref2va.safetensors"
LORA_FL2VA_NAME = "pika_h3_flex_turbo_8step_hd_fl2va.safetensors"
LORA_MODE = "branch"
LORA_STRENGTH = 1.0
LATENT_NAME = "minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors"
AUDIO_VAE_NAME = "minimax_h3_audio_vae_fp32.safetensors"

SAMPLER = "euler"
STEPS = 8
STAGE1_STEPS = 5
LATENT_SCALE = 2.0
QUANT_DIT = "int8"
# ``:max`` is the requested default. If the engine rejects it, change only this
# constant (the candidate fallback is ``match``).
REF_SIZE_EXPR = "max"

DEFAULT_ASPECT = "16:9"
DEFAULT_MEGAPIXELS = 0.5
MIN_MEGAPIXELS = 0.2
MAX_MEGAPIXELS = 1.0
MEGAPIXEL_STEP = 0.1
DEFAULT_DURATION_S = 5

_FIXED_ASSET_LABELS = {
    "text_encoder": "文本编码器",
    "vae": "视频 VAE",
}


def _entry_value(entry: dict[str, Any] | None) -> str:
    """Engine-facing model value for a catalog entry."""
    return engine_model_value(entry)


def _find_exact(entries: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    lowered = name.casefold()
    for entry in entries:
        if str(entry.get("name") or "").casefold() == lowered:
            return entry
    return None


def _find_containing(entries: list[dict[str, Any]], needle: str) -> dict[str, Any] | None:
    lowered = needle.casefold()
    for entry in entries:
        if lowered in str(entry.get("name") or "").casefold():
            return entry
    return None


def _entry_quant(entry: dict[str, Any] | None) -> str:
    quant = str((entry or {}).get("quant") or "")
    precision = str((entry or {}).get("precision") or "")
    if quant in {"int8", "w4a8", "nvfp4"}:
        return quant
    if precision in {"int4", "w4a8"}:
        return "w4a8"
    if precision in {"nvfp4", "nvfp4a8"}:
        return "nvfp4"
    return QUANT_DIT


def _select_checkpoint(
    diffusion: list[dict[str, Any]], value: str = ""
) -> dict[str, Any] | None:
    """Resolve a requested checkpoint, then fall back to the default model."""
    # Minimal generation is an H3 pipeline; an Ideogram checkpoint is listed by
    # the workbench but must never become this page's implicit default.
    diffusion = [entry for entry in diffusion if entry.get("modelFamily") != "ideogram4"]
    if value:
        lowered = value.casefold()
        for entry in diffusion:
            names = {
                str(entry.get("name") or "").casefold(),
                str(entry.get("path") or "").casefold(),
                _entry_value(entry).casefold(),
            }
            if lowered in names:
                return entry
    return _find_containing(diffusion, CHECKPOINT_MATCH) or (diffusion[0] if diffusion else None)


def _checkpoints(catalog: dict[str, Any] | None, selected: dict[str, Any] | None) -> list[dict[str, Any]]:
    """List selectable diffusion checkpoints with engine-facing values."""
    roles = (catalog or {}).get("roles") or {}
    entries = list(roles.get("diffusion") or [])
    selected_value = _entry_value(selected)
    options: list[dict[str, Any]] = []
    for entry in entries:
        if entry.get("modelFamily") == "ideogram4":
            continue
        if entry.get("engineLoadable") is False:
            continue
        name = str(entry.get("name") or "")
        options.append(
            {
                "name": name,
                "value": _entry_value(entry),
                "path": str(entry.get("path") or ""),
                "quant": _entry_quant(entry),
                "precision": str(entry.get("precision") or ""),
                "ditLayout": entry.get("ditLayout"),
                "experimental": "singularity" not in name.casefold(),
                "selected": bool(selected_value and _entry_value(entry) == selected_value),
            }
        )
    return options


def _dependency(
    *,
    key: str,
    label: str,
    role: str,
    expected: str,
    entry: dict[str, Any] | None,
    required: bool = True,
    strict_primary: bool = False,
    note: str = "",
) -> dict[str, Any]:
    """Describe one model dependency without hiding an unusable file."""
    dirs = ROLE_DIRS.get(role) or ()
    state = "ok"
    detail = note
    if entry is None:
        state = "missing"
    elif strict_primary and not entry.get("isPrimary"):
        state = "external"
        detail = detail or "只从主模型根读取，外部目录中的同名文件不会被引擎使用"
    elif strict_primary and not entry.get("engineResolvable"):
        state = "unreachable"
        detail = detail or f"文件不在 {dirs[0] + '/' if dirs else role} 顶层，引擎不会递归查找"
    elif role == "diffusion" and entry.get("engineLoadable") is False:
        state = "unsupported"
        detail = detail or "checkpoint 布局不受当前引擎支持"
    elif role == "diffusion" and entry.get("engineLoadable") is None:
        detail = detail or "无法读取 checkpoint 头部，布局未知"

    return {
        "key": key,
        "label": label,
        "role": role,
        "dir": dirs[0] if dirs else role,
        "expected": expected,
        "required": bool(required),
        "state": state,
        "found": entry is not None,
        "name": str((entry or {}).get("name") or ""),
        "value": _entry_value(entry) if entry else "",
        "relPath": str((entry or {}).get("relPath") or ""),
        "path": str((entry or {}).get("path") or ""),
        "sizeBytes": int((entry or {}).get("sizeBytes") or 0),
        "precision": str((entry or {}).get("precision") or ""),
        "quant": str((entry or {}).get("quant") or ""),
        "ditLayout": (entry or {}).get("ditLayout"),
        "note": detail,
    }


def _dependencies(
    catalog: dict[str, Any] | None,
    mode: str = DEFAULT_MODE,
    checkpoint: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    roles = (catalog or {}).get("roles") or {}
    diffusion = list(roles.get("diffusion") or [])
    loras = list(roles.get("lora") or [])
    latent = list(roles.get("latent_upscaler") or [])
    text_encoders = list(roles.get("text_encoder") or [])
    vaes = list(roles.get("vae") or [])

    video_vae_name = (ENGINE_FIXED_ASSETS.get("vae") or ("",))[0]
    text_encoder_name = (ENGINE_FIXED_ASSETS.get("text_encoder") or ("",))[0]
    use_ref2va_lora = mode == "ref2va-multi"
    selected_checkpoint = checkpoint if checkpoint is not None else _select_checkpoint(diffusion)

    return [
        _dependency(
            key="checkpoint",
            label="主模型",
            role="diffusion",
            expected=(
                f"当前选择：{selected_checkpoint.get('name')}"
                if selected_checkpoint
                else f"名称包含 {CHECKPOINT_MATCH} 的第一个文件"
            ),
            entry=selected_checkpoint,
        ),
        _dependency(
            key="lora",
            label="加速 LoRA（Ref2VA）",
            role="lora",
            expected=LORA_REF2VA_NAME,
            entry=_find_exact(loras, LORA_REF2VA_NAME),
            required=use_ref2va_lora,
            note="固定使用 branch 模式" if use_ref2va_lora else "当前模式不使用",
        ),
        _dependency(
            key="loraFl2va",
            label="加速 LoRA（FL2VA）",
            role="lora",
            expected=LORA_FL2VA_NAME,
            entry=_find_exact(loras, LORA_FL2VA_NAME),
            required=not use_ref2va_lora,
            note="固定使用 branch 模式" if not use_ref2va_lora else "当前模式不使用",
        ),
        _dependency(
            key="latentUpscaler",
            label="SelfLift 放大模型",
            role="latent_upscaler",
            expected=LATENT_NAME,
            entry=_find_exact(latent, LATENT_NAME),
        ),
        _dependency(
            key="textEncoder",
            label=_FIXED_ASSET_LABELS["text_encoder"],
            role="text_encoder",
            expected=text_encoder_name,
            entry=_find_exact(text_encoders, text_encoder_name),
            strict_primary=True,
        ),
        _dependency(
            key="videoVae",
            label=_FIXED_ASSET_LABELS["vae"],
            role="vae",
            expected=video_vae_name,
            entry=_find_exact(vaes, video_vae_name),
            strict_primary=True,
        ),
        _dependency(
            key="audioVae",
            label="音频 VAE",
            role="vae",
            expected=AUDIO_VAE_NAME,
            entry=_find_exact(vaes, AUDIO_VAE_NAME),
            strict_primary=True,
            note="默认生成语音；音频设为「无」时不需要",
        ),
    ]


def _by_key(dependencies: list[dict[str, Any]], key: str) -> dict[str, Any]:
    return next(item for item in dependencies if item["key"] == key)


def build_minimal_spec(
    mode: str,
    catalog: dict[str, Any] | None,
    dependencies: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Default Spec for the page, with every fixed field injected."""
    if mode not in MINIMAL_MODE_IDS:
        raise ValueError(f"unsupported minimal mode: {mode}")

    deps = dependencies if dependencies is not None else _dependencies(catalog, mode)
    checkpoint = _by_key(deps, "checkpoint")
    lora = _by_key(deps, "lora" if mode == "ref2va-multi" else "loraFl2va")
    latent = _by_key(deps, "latentUpscaler")
    fallback_lora = LORA_REF2VA_NAME if mode == "ref2va-multi" else LORA_FL2VA_NAME

    spec = default_spec(mode)
    spec["model"]["checkpoint"] = checkpoint["value"] or CHECKPOINT_EXPECTED
    spec["model"]["preset"] = ""
    spec["model"]["dwdAdapter"] = ""
    spec["model"]["loras"] = [
        {
            "path": lora["value"] or fallback_lora,
            "strength": LORA_STRENGTH,
            "mode": LORA_MODE,
        }
    ]
    spec["sampling"] = {
        **spec["sampling"],
        "sampler": SAMPLER,
        "steps": STEPS,
        "cfg": 1.0,
        "guidance": "",
        "slg": "",
        "knots": "",
    }
    spec["latentUpscale"] = {
        "enabled": True,
        "model": latent["value"] or LATENT_NAME,
        "stage1Steps": STAGE1_STEPS,
        "scale": LATENT_SCALE,
        "targetWidth": 0,
        "targetHeight": 0,
        "splitSigma": None,
    }
    spec["quant"] = {"dit": _entry_quant(checkpoint)}
    spec["output"].update(
        {
            "aspect": DEFAULT_ASPECT,
            "megapixels": DEFAULT_MEGAPIXELS,
            "durationS": DEFAULT_DURATION_S,
            "frames": frames_for_duration(DEFAULT_DURATION_S),
            "size": "",
        }
    )
    spec["refs"] = []
    spec["firstFrame"] = ""
    spec["lastFrame"] = ""
    spec["prompt"] = {"text": "", "negative": "", "fileMode": True}
    # Let the canonical normalizer snap dimensions/frames and fill the rest of
    # the mode defaults. Issues here are informational only.
    normalized, _issues = prepare_spec(spec)
    return normalized


def build_minimal_profile(
    mode: str, catalog: dict[str, Any] | None, checkpoint_value: str = ""
) -> dict[str, Any]:
    roles = (catalog or {}).get("roles") or {}
    diffusion = list(roles.get("diffusion") or [])
    selected_checkpoint = _select_checkpoint(diffusion, checkpoint_value)
    dependencies = _dependencies(catalog, mode, selected_checkpoint)
    spec = build_minimal_spec(mode, catalog, dependencies)
    checkpoints = _checkpoints(catalog, selected_checkpoint)
    selected_value = _entry_value(selected_checkpoint)
    selected_lora = LORA_REF2VA_NAME if mode == "ref2va-multi" else LORA_FL2VA_NAME
    return {
        "profile": {
            "version": 1,
            "defaultMode": DEFAULT_MODE,
            "modes": [dict(item) for item in MINIMAL_MODES],
            "checkpoints": checkpoints,
            "defaultCheckpoint": selected_value,
            "fixed": {
                "checkpointMatch": CHECKPOINT_MATCH,
                "checkpointExpected": CHECKPOINT_EXPECTED,
                "lora": selected_lora,
                "loraRef2va": LORA_REF2VA_NAME,
                "loraFl2va": LORA_FL2VA_NAME,
                "loraMode": LORA_MODE,
                "loraStrength": LORA_STRENGTH,
                "latentUpscaler": LATENT_NAME,
                "sampler": SAMPLER,
                "steps": STEPS,
                "stage1Steps": STAGE1_STEPS,
                "stage2Steps": STEPS - STAGE1_STEPS,
                "scale": LATENT_SCALE,
                "quantDit": QUANT_DIT,
                "refSizeExpr": REF_SIZE_EXPR,
                "aspect": DEFAULT_ASPECT,
                "megapixels": DEFAULT_MEGAPIXELS,
                "megapixelsMin": MIN_MEGAPIXELS,
                "megapixelsMax": MAX_MEGAPIXELS,
                "megapixelsStep": MEGAPIXEL_STEP,
                "durationS": DEFAULT_DURATION_S,
            },
            "modelsRoot": str((catalog or {}).get("root") or ""),
            "dependencies": dependencies,
        },
        "spec": spec,
    }
