"""Compile director records into tela render specs.

Three builders: an Ideogram text-to-image asset spec, the RelayVSR upscale
spec for that asset, and the per-shot Ref2VA spec.  They follow
``mvspec.build_shot_spec``: ``build_minimal_spec`` supplies the fixed quality
profile, project render settings override the exposed knobs.
"""

from __future__ import annotations

import math
from typing import Any

from .director import (
    DirectorError,
    apply_style_to_asset_prompt,
    apply_style_to_video_prompt,
    shot_voice_assets,
)
from .minimal import build_minimal_spec
from .models import engine_model_value, find_model
from .spec import frames_for_duration, prepare_spec


def render_frames(duration_s: Any) -> int:
    """Frames to ask the engine for, derived from the actual segment duration.

    Director segments do not reuse MV's ``floor(duration) + 1`` padding or its
    separate keep-frame rule.  The requested duration × 24 fps is snapped up to
    H3's ``5 + 17k`` grid and that grid frame count is authoritative for both
    the render and the final clip (no trim back to a second target).
    """
    try:
        duration = float(duration_s)
    except (TypeError, ValueError, OverflowError):
        raise DirectorError("分镜时长不合法", "DIRECTOR_SHOT_DURATION_INVALID") from None
    if not math.isfinite(duration) or duration <= 0:
        raise DirectorError("分镜时长必须大于 0", "DIRECTOR_SHOT_DURATION_INVALID")
    return frames_for_duration(duration, max_seconds=15.0)


def build_asset_spec(
    project: dict[str, Any],
    asset: dict[str, Any],
    *,
    raw_dir: str,
    catalog: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Ideogram text-to-image spec for one asset (no reference pictures)."""
    prompt = str(asset.get("prompt") or "").strip()
    if not prompt:
        raise DirectorError("资产出图提示词为空", "DIRECTOR_ASSET_PROMPT_EMPTY")
    # The G0 style lock is visual, not just a camera rule: make sure the image
    # model sees the same style wording that the video prompt will carry.
    prompt = apply_style_to_asset_prompt(prompt, (project.get("g0") or {}).get("styleBase"))
    slot = int(asset.get("slot") or 0)
    role = str(asset.get("role") or "character")
    output = {
        "dir": raw_dir,
        "name": f"{slot:02d}_{role}",
        "aspect": str(asset.get("aspect") or ("4:3" if role == "character" else "9:16")),
        "megapixels": float(asset.get("megapixels") or (1.0 if role == "prop" else 2.0)),
        "seed": int(asset.get("seed") or -1) if asset.get("seed") not in (None, "") else -1,
        "format": "png",
    }
    # The ideogram mode has no implicit checkpoint: without one the engine would
    # fall back to its default H3 model. Pick the Ideogram 4.6 entry from the
    # scanned catalog, exactly like the workbench's model card does.
    checkpoint = ""
    text_encoder = ""
    if catalog:
        roles = (catalog or {}).get("roles") or {}
        diffusion = roles.get("diffusion") or []
        entry = next(
            (
                item
                for item in diffusion
                if isinstance(item, dict)
                and item.get("modelFamily") == "ideogram4"
                and item.get("engineLoadable") is not False
            ),
            None,
        )
        if entry is not None:
            checkpoint = engine_model_value(entry)
        # Ideogram 4.6 needs the Qwen3-VL-8B text encoder; the engine only looks
        # in the main root's text_encoders top level, so pass the catalog's
        # absolute path explicitly when the file lives in a ComfyUI subdir.
        encoders = [
            item
            for item in (roles.get("text_encoder") or [])
            if isinstance(item, dict) and "qwen3vl_8b" in str(item.get("name") or "").lower()
        ]
        if encoders:
            text_encoder = engine_model_value(encoders[0])
    spec = {
        "mode": "ideogram",
        "model": {"checkpoint": checkpoint, "textEncoder": text_encoder},
        "refs": [],
        "prompt": {"text": prompt, "negative": "", "fileMode": True},
        "sampling": {"sampler": "euler", "steps": 12, "cfg": 1.0},
        "quant": {"dit": "int8", "text": "int8"},
        "ideogram": {"snapback": "auto", "followRefSize": True},
        "audio": {"mode": "none", "path": ""},
        "output": output,
    }
    prepared, issues = prepare_spec(spec)
    return prepared, issues


def build_asset_upscale_spec(
    source: str,
    model: str,
    vae: str,
    *,
    name: str,
    out_dir: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Upscale spec for one freshly generated asset (RelayVSR x2)."""
    spec = {
        "mode": "upscale",
        "upscale": {
            "source": source,
            "model": model,
            "vae": vae,
            "scale": 2.0,
            "quant": "",
            "detail": None,
            "colorFix": "off",
        },
        "output": {"dir": out_dir, "name": name, "metadata": "none"},
    }
    prepared, issues = prepare_spec(spec)
    return prepared, issues


def build_shot_spec(
    project: dict[str, Any],
    shot: dict[str, Any],
    *,
    refs: list[dict[str, str]],
    out_dir: str,
    catalog: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Ref2VA spec for one shot: fixed slot order, generated audio, trimmed later."""
    prompt = str((shot.get("prompt") or {}).get("text") or "").strip()
    if not prompt:
        raise DirectorError("分镜提示词为空", "DIRECTOR_SHOT_PROMPT_EMPTY")
    render = project.get("render") if isinstance(project.get("render"), dict) else {}
    g0 = project.get("g0") if isinstance(project.get("g0"), dict) else {}
    duration = float(shot.get("durationS") or 0)
    frames = render_frames(duration)
    spec = build_minimal_spec("ref2va-multi", catalog or {})
    model = spec.setdefault("model", {})
    checkpoint = str(render.get("checkpoint") or "").strip()
    if checkpoint:
        entry = find_model(catalog, checkpoint, "diffusion") if catalog else None
        if entry:
            checkpoint = engine_model_value(entry)
        model["checkpoint"] = checkpoint
    lora = str(render.get("lora") or "").strip()
    if lora:
        model["loras"] = [{"path": lora, "strength": 1.0, "mode": "branch"}]
    sampling = spec.setdefault("sampling", {})
    sampling["sampler"] = str(render.get("sampler") or "euler")
    sampling["steps"] = int(render.get("steps") or 8)
    sampling["cfg"] = 1.0
    sampling["guidance"] = ""
    sampling["slg"] = ""
    sampling["knots"] = ""
    spec["quant"] = {"dit": str(render.get("quantDit") or "int8")}
    self_lift = render.get("selfLift") if isinstance(render.get("selfLift"), dict) else {}
    latent = spec.setdefault("latentUpscale", {})
    latent["enabled"] = bool(self_lift.get("enabled", True))
    latent["stage1Steps"] = int(self_lift.get("stage1Steps") or 5)
    latent["scale"] = float(self_lift.get("scale") or 2.0)
    spec["refs"] = [
        {"kind": "image", "path": str(item["path"]), "sizeExpr": "max"}
        for item in refs
        if str(item.get("path") or "")
    ]
    # Character voice references ride the same slot order as the prompt
    # compiler's <Audio N> labels. Audio never occupies a picture slot, and
    # audio.mode stays ``generate`` so a voice sample is a timbre reference
    # rather than the finished track.
    for voice in shot_voice_assets(project, shot):
        path = str((voice.get("voice") or {}).get("path") or "").strip()
        if path:
            spec["refs"].append({"kind": "audio", "path": path, "name": str(voice.get("name") or "")})
    spec["audio"] = {"mode": "generate", "path": ""}
    video_prompt = apply_style_to_video_prompt(prompt, g0.get("styleBase"))
    spec["prompt"] = {"text": video_prompt, "negative": "", "fileMode": True}
    output = spec.setdefault("output", {})
    output.pop("durationS", None)
    output.pop("size", None)
    output["frames"] = frames
    output["aspect"] = str(g0.get("aspect") or "9:16")
    output["megapixels"] = float(render.get("megapixels") or 0.5)
    output["dir"] = out_dir
    output["name"] = f"shot_{int(shot.get('index') or 1):03d}"
    output["metadata"] = "none"
    prepared, issues = prepare_spec(spec)
    return prepared, issues
