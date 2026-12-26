"""Spec to tela argv. Never builds a shell string."""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

from .spec import MAX_SEED, infer_kind, is_valid_frames, make_issue
from .inpaint import canvas_is_image, canvas_is_video, follows_canvas
from .refmods import clean_name as refmod_name
from .refmods import target_path as refmod_target_path
from .substitute import DEFAULT_NAME_TEMPLATE, safe_output_name, substitute

QUANT_ORDER = (
    "dit",
    "attn",
    "attn-dense",
    "attn-sparse",
    "vae-video-enc",
    "vae-video-dec",
    "text",
)
_SAFE = re.compile(r"^[A-Za-z0-9_@%+=:,./\\-]+$")


def _add(argv: list[str], flag: str, value: Any) -> None:
    if value is None:
        return
    if isinstance(value, bool):
        text = "on" if value else "off"
    elif isinstance(value, int):
        text = str(value)
    elif isinstance(value, float):
        text = _number(value)
    else:
        text = str(value)
    if not text:
        return
    argv.extend([flag, text])


def _number(value: Any) -> str:
    number = float(value)
    if number.is_integer():
        return str(int(number))
    return f"{number:g}"


def _safe_int(value: Any, default: int | None = None) -> int | None:
    """Best-effort int for untrusted spec values; never raises."""
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _safe_float(value: Any) -> float | None:
    """Best-effort finite float for untrusted spec values; never raises."""
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _int_text(value: int) -> str:
    """Printable form of an untrusted int for an issue message; never raises.

    CPython refuses to stringify ints beyond ``sys.get_int_max_str_digits()``
    (4300 digits by default), and f-strings, ``%d`` and ``str`` all raise for
    those. ``prepare_spec`` feeds shots from arbitrary JSON into here, so fall
    back to a magnitude instead of turning a bad input into a 500.
    """
    try:
        return str(value)
    except ValueError:
        return f"<{value.bit_length()} bit int>"


def format_ref(ref: dict[str, Any]) -> str:
    path = str(ref.get("path") or "")
    modifiers: list[str] = []
    size = str(ref.get("sizeExpr") or "").strip()
    # tela only accepts :match / :max on image refs. A leftover modifier on a
    # video/audio ref (or one written by an older UI) would make the whole
    # render fail, so drop it at the argv boundary instead of forwarding it.
    if size and str(ref.get("kind") or "") == "image":
        modifiers.append(size)
    if ref.get("promptOnly"):
        modifiers.append("prompt")
    return f"{path}:{':'.join(modifiers)}" if modifiers else path


def format_lora(lora: dict[str, Any]) -> str:
    path = str(lora.get("path") or "").strip()
    if not path:
        return ""
    if path == "none":
        return "none"
    mode = str(lora.get("mode") or "").strip()
    strength = lora.get("strength")
    if mode:
        numeric = 1.0 if strength is None else _safe_float(strength)
        return f"{path}:{_number(1.0 if numeric is None else numeric)}:{mode}"
    if strength is not None:
        numeric = _safe_float(strength)
        if numeric is not None and numeric != 1.0:
            return f"{path}:{_number(numeric)}"
    return path


def format_refmod(item: dict[str, Any]) -> str:
    ref = str(item.get("ref") or "")
    strength = item.get("strength")
    copies = item.get("copies")
    if copies is not None:
        safe_copies = _safe_int(copies)
        if safe_copies is not None:
            numeric = 1.0 if strength is None else _safe_float(strength)
            return f"{ref}:{_number(1.0 if numeric is None else numeric)}:{safe_copies}"
    if strength is not None:
        numeric = _safe_float(strength)
        if numeric is not None:
            return f"{ref}:{_number(numeric)}"
    return ref


def format_dial(item: dict[str, Any]) -> str:
    """``name|path[:strength[:hold]]``; ``hold`` needs a strength slot."""
    ref = str(item.get("ref") or "").strip()
    if not ref:
        return ""
    strength = _safe_float(item.get("strength"))
    hold = bool(item.get("hold"))
    if hold:
        return f"{ref}:{_number(1.0 if strength is None else strength)}:hold"
    if strength is not None and strength != 1.0:
        return f"{ref}:{_number(strength)}"
    return ref


def format_latent_upscaler(spec: dict[str, Any]) -> str:
    """``<model>:<S1>+<S2>[:size=WxH|:x<scale>][:split=<sigma>]`` or ``""``."""
    up = spec.get("latentUpscale") or {}
    if not up.get("enabled"):
        return ""
    model = str(up.get("model") or "").strip()
    steps = _safe_int((spec.get("sampling") or {}).get("steps"), 0) or 0
    stage1 = _safe_int(up.get("stage1Steps"), 0) or 0
    stage2 = steps - stage1
    if not model or stage1 <= 0 or stage2 <= 0:
        return ""
    token = f"{model}:{stage1}+{stage2}"
    target_w = _safe_int(up.get("targetWidth"), 0) or 0
    target_h = _safe_int(up.get("targetHeight"), 0) or 0
    if target_w > 0 and target_h > 0:
        token += f":size={target_w}x{target_h}"
    else:
        token += f":x{_number(_latent_scale(up))}"
    split = _safe_float(up.get("splitSigma"))
    if split is not None and 0 < split < 1:
        token += f":split={_number(split)}"
    return token


def format_extend(item: dict[str, Any]) -> str:
    """``path[:frames][:at=<idx>][:no-audio][:soft]``."""
    path = str(item.get("path") or "").strip()
    if not path:
        return ""
    parts = [path]
    frames = item.get("frames")
    if frames:
        parts.append(str(frames))
    at = item.get("at")
    if at is not None and int(at) != 0:
        parts.append(f"at={int(at)}")
    if item.get("noAudio"):
        parts.append("no-audio")
    if item.get("soft"):
        parts.append("soft")
    return ":".join(parts)


def format_mask(inpaint: dict[str, Any]) -> str:
    mask = str(inpaint.get("mask") or "").strip()
    if not mask:
        return ""
    modifiers: list[str] = []
    if inpaint.get("invert"):
        modifiers.append("invert")
    grow = _safe_int(inpaint.get("grow"))
    if grow is not None and grow > 0:
        modifiers.append(f"grow={grow}")
    feather = _safe_int(inpaint.get("feather"))
    if feather is not None and feather > 0:
        modifiers.append(f"feather={feather}")
    return mask + "".join(f":{modifier}" for modifier in modifiers)


_SIZE_DIM_RE = re.compile(r"(\d+)\s*x\s*(\d+)")


def _snap32(value: float) -> int:
    return max(32, int(math.floor(value / 32.0 + 0.5)) * 32)


def _latent_scale(up: dict[str, Any]) -> float:
    scale = _safe_float(up.get("scale"))
    if scale is None or scale <= 0:
        scale = 2.0
    return scale


def base_output_size(spec: dict[str, Any]) -> tuple[int, int]:
    """Pre-upscale render size: width/height, else a legacy ``WxH`` size expr."""
    out = spec.get("output") or {}
    width = _safe_int(out.get("width"), 0) or 0
    height = _safe_int(out.get("height"), 0) or 0
    if width > 0 and height > 0:
        return width, height
    match = _SIZE_DIM_RE.search(str(out.get("size") or ""))
    if match:
        return int(match.group(1)), int(match.group(2))
    return width, height


def effective_output_size(spec: dict[str, Any]) -> tuple[int, int]:
    """The size of the finished file, including a latent-upscale target."""
    width, height = base_output_size(spec)
    up = spec.get("latentUpscale") or {}
    if up.get("enabled"):
        target_w = _safe_int(up.get("targetWidth"), 0) or 0
        target_h = _safe_int(up.get("targetHeight"), 0) or 0
        if target_w > 0 and target_h > 0:
            return target_w, target_h
        if width > 0 and height > 0:
            scale = _latent_scale(up)
            return _snap32(width * scale), _snap32(height * scale)
    return width, height


def default_output_path(spec: dict[str, Any], *, fallback_dir: str | Path | None = None) -> str | None:
    """Where the finished file should land, or ``None`` when unknowable.

    ``fallback_dir`` stands in for an empty ``output.dir``: the setting behind
    ``TELA_OUTPUT_DIR``. The runner passes it so a job always has a concrete
    destination even when the spec leaves the choice to the engine.
    """
    out = spec.get("output") or {}
    directory = str(out.get("dir") or "").strip()
    if not directory and fallback_dir:
        directory = str(fallback_dir).strip()
    if not directory:
        return None
    suffix = ".png" if int(out.get("frames") or 1) == 1 else ".mp4"
    if str(spec.get("mode") or "") == "dub":
        fmt = str(out.get("format") or "mp4").lower()
        if fmt in {"mp4", "wav", "flac", "mp3"}:
            suffix = f".{fmt}"
    if str(spec.get("mode") or "") == "inpaint" and follows_canvas(spec):
        canvas = str((spec.get("inpaint") or {}).get("canvas") or "")
        if canvas_is_image(canvas):
            suffix = ".png"
        elif canvas_is_video(canvas):
            suffix = ".mp4"
    explicit = str(out.get("name") or "").strip()
    if explicit:
        try:
            return str(Path(directory) / safe_output_name(explicit, suffix))
        except ValueError:
            return None
    sampling = spec.get("sampling") or {}
    # ``prepare_spec`` drops ``output.size`` whenever width/height are known, so
    # {size} must fall back to the resolved dimensions or it renders as "" and
    # leaves a dangling separator in the file name (``i2v_42_.mp4``).
    display_width, display_height = effective_output_size(spec)
    size = str(out.get("size") or "").strip()
    # ``{size}`` names the finished file, so an enabled latent upscale replaces a
    # legacy ``960x544`` expression that would otherwise describe the base render.
    upscaling = bool((spec.get("latentUpscale") or {}).get("enabled"))
    if (upscaling or not size) and display_width > 0 and display_height > 0:
        size = f"{display_width}x{display_height}"
    values = {
        "mode": str(spec.get("mode") or "render"),
        "seed": out.get("seed", -1),
        "steps": sampling.get("steps", ""),
        "frames": out.get("frames", ""),
        "size": size,
        "sampler": sampling.get("sampler", ""),
    }
    rendered = substitute(str(out.get("nameTemplate") or ""), values, default=DEFAULT_NAME_TEMPLATE)
    try:
        return str(Path(directory) / safe_output_name(rendered, suffix))
    except ValueError:
        return None


def stored_storyboard_path(spec: dict[str, Any]) -> str:
    """The spec's saved shots file, or ``""`` when it does not really point at one.

    Only a ``source: "file"`` storyboard references an external file; an inline
    one keeps ``filePath`` as a leftover from an older draft, and rendering from
    that stale path would hand the engine a shots file the user no longer means.
    """
    storyboard = spec.get("storyboard") or {}
    if str(storyboard.get("source") or "") != "file":
        return ""
    return str(storyboard.get("filePath") or "")


IDEOGRAM_SAFE_QUANT_PARTS = ("dit", "text")


def _ideogram_argv(
    spec: dict[str, Any],
    *,
    prompt_path: str | None,
    output_path: str | None = None,
) -> list[str]:
    """Render argv for the Ideogram 4.6 family.

    Whitelist on purpose: H3 fields left over from a mode switch (image VAE,
    shift/knots/guidance, audio, windowing, extend, latent upscaler, keyframes)
    must never reach an image render. tela 0.6.1 rejects the whole command on
    the first unknown/unsupported flag.
    """
    argv = ["render"]
    model = spec.get("model") or {}
    _add(argv, "--checkpoint", model.get("checkpoint"))
    _add(argv, "--preset", model.get("preset"))
    for lora in model.get("loras") or []:
        token = format_lora(lora)
        if token:
            argv.extend(["--lora", token])
    _add(argv, "--text-encoder", model.get("textEncoder"))
    out = spec.get("output") or {}
    refs: list[dict[str, Any]] = []
    for ref in spec.get("refs") or []:
        if not isinstance(ref, dict) or str(ref.get("kind") or "") != "image":
            continue
        path = str(ref.get("path") or "").strip()
        if path:
            refs.append(ref)
            argv.extend(["--ref", path])
    ideogram = spec.get("ideogram") or {}
    follow = bool(refs) and ideogram.get("followRefSize") is not False
    if not follow:
        try:
            width = int(out.get("width") or 0)
            height = int(out.get("height") or 0)
        except (TypeError, ValueError, OverflowError):
            width = height = 0
        if width > 0 and height > 0:
            argv.extend(["--width", str(width), "--height", str(height)])
        else:
            _add(argv, "--size", out.get("size"))
    snapback = str(ideogram.get("snapback") or "auto").strip().lower()
    if snapback in {"on", "off"}:
        argv.extend(["--snapback", snapback])
    elif snapback == "auto" and len(refs) >= 2:
        # 0/1 ref: the engine default (on when output matches ref 0) is what
        # users expect. 2-3 refs: compositing needs the whole image re-rendered.
        argv.extend(["--snapback", "off"])
    if prompt_path is not None:
        argv.extend(["--prompt", f"@{prompt_path}"])
    sampling = spec.get("sampling") or {}
    for flag, key in (("--steps", "steps"), ("--sampler", "sampler"), ("--cfg", "cfg")):
        _add(argv, flag, sampling.get(key))
    quant = spec.get("quant") or {}
    for part in IDEOGRAM_SAFE_QUANT_PARTS:
        value = quant.get(part)
        if value:
            argv.extend(["--quant", f"{part}={value}"])
    accel = spec.get("accel") or {}
    _add(argv, "--cuda-graph", accel.get("cudaGraph"))
    memory = spec.get("memory") or {}
    _add(argv, "--vram-budget", memory.get("vramBudget"))
    _add(argv, "--seed", out.get("seed"))
    if str(out.get("metadata") or "embed") == "none":
        argv.extend(["--metadata", "none"])
    _add(argv, "--name", out.get("name"))
    if output_path:
        argv.extend(["-o", output_path])
    return argv


def _render_argv(
    spec: dict[str, Any],
    *,
    prompt_path: str | None,
    negative_path: str | None = None,
    output_path: str | None = None,
    storyboard_path: str | None = None,
) -> list[str]:
    """Shared ``render`` argv builder for a prompt render and a storyboard render.

    ``prompt_path is None`` means "no prompt file": tela rejects ``--shots``
    combined with ``--prompt`` (``--shots cannot be combined with --prompt``), so
    the storyboard path must not emit it either.
    """
    if str(spec.get("mode") or "") == "ideogram":
        return _ideogram_argv(spec, prompt_path=prompt_path, output_path=output_path)
    argv: list[str] = ["render"]
    model = spec.get("model") or {}
    mode = str(spec.get("mode") or "")
    is_dub = mode == "dub"

    _add(argv, "--checkpoint", model.get("checkpoint"))
    _add(argv, "--preset", model.get("preset"))
    for lora in model.get("loras") or []:
        token = format_lora(lora)
        if token:
            argv.extend(["--lora", token])
    _add(argv, "--text-encoder", model.get("textEncoder"))
    _add(argv, "--dwd-adapter", model.get("dwdAdapter"))
    _add(argv, "--image-vae", model.get("imageVae"))

    # Global refs also apply to ``--shots``: tela falls back to the CLI refs for
    # every shot without its own per-shot ``ref``, which is how the storyboard's
    # optional board-wide references reach each shot.
    if is_dub:
        _add(argv, "--dub", (spec.get("dub") or {}).get("source"))
    else:
        for ref in spec.get("refs") or []:
            token = format_ref(ref)
            if token:
                argv.extend(["--ref", token])
        for item in spec.get("refmods") or []:
            argv.extend(["--refmod", format_refmod(item)])
    # ``storyboard_path`` (a storyboard job's own shots file) wins over a stored
    # ``filePath``; emitting both produced a duplicated ``--shots`` flag. Only a
    # ``source: "file"`` storyboard really points at an external file, so an
    # inline one never renders from a leftover path.
    stored = stored_storyboard_path(spec)
    if not is_dub and not storyboard_path and stored:
        argv.extend(["--shots", f"@{stored}"])
    if not is_dub:
        _add(argv, "--first-frame", spec.get("firstFrame"))
        _add(argv, "--last-frame", spec.get("lastFrame"))

    if not is_dub:
        inpaint = spec.get("inpaint") or {}
        _add(argv, "--canvas", inpaint.get("canvas"))
        _add(argv, "--mask", format_mask(inpaint))
        denoise = _safe_float(inpaint.get("denoise"))
        if denoise is not None and 0 < denoise < 1.0:
            _add(argv, "--denoise", denoise)
        diffusion = str(inpaint.get("diffDiffusion") or "auto").strip().lower()
        if diffusion in {"on", "off"}:
            _add(argv, "--diff-diffusion", diffusion)
        if inpaint.get("facefix"):
            argv.append("--facefix")

        viggle = spec.get("viggle") or {}
        _add(argv, "--pins", viggle.get("pins"))
        _add(argv, "--keyframe-until", viggle.get("keyframeUntil"))
        if viggle.get("remake"):
            argv.extend(["--remake", "on"])

        for item in spec.get("extend") or []:
            token = format_extend(item)
            if token:
                argv.extend(["--extend", token])

    if storyboard_path:
        argv.extend(["--shots", f"@{storyboard_path}"])
    elif prompt_path is not None:
        argv.extend(["--prompt", f"@{prompt_path}"])
        negative = str((spec.get("prompt") or {}).get("negative") or "").strip()
        if negative and negative_path:
            argv.extend(["--prompt-neg", f"@{negative_path}"])

    sampling = spec.get("sampling") or {}
    for flag, key in (
        ("--sampler", "sampler"),
        ("--steps", "steps"),
        ("--cfg", "cfg"),
        ("--shift", "shift"),
        ("--knots", "knots"),
    ):
        _add(argv, flag, sampling.get(key))
    _add(argv, "--guidance", sampling.get("guidance"))
    _add(argv, "--slg", sampling.get("slg"))
    for dial in spec.get("dials") or []:
        token = format_dial(dial)
        if token:
            argv.extend(["--dial", token])

    latent = format_latent_upscaler(spec)
    if latent:
        argv.extend(["--latent-upscaler", latent])

    quant = spec.get("quant") or {}
    for part in QUANT_ORDER:
        value = quant.get(part)
        if value:
            argv.extend(["--quant", f"{part}={value}"])

    accel = spec.get("accel") or {}
    for flag, key in (
        ("--cuda-graph", "cudaGraph"),
        ("--ref-cache", "refCache"),
        ("--ref-tokens", "refTokens"),
        ("--ref-mask", "refMask"),
        ("--ref-vlm-drop", "refVlmDrop"),
        ("--qkv-chunk", "qkvChunk"),
    ):
        _add(argv, flag, accel.get(key))
    if accel.get("preloadCodecs") is True:
        argv.extend(["--preload-codecs", "on"])
    elif accel.get("preloadCodecs") is False:
        argv.extend(["--preload-codecs", "off"])
    _add(argv, "--encode-cache", accel.get("encodeCache"))

    memory = spec.get("memory") or {}
    for flag, key in (
        ("--vram-budget", "vramBudget"),
        ("--window-frames", "windowFrames"),
        ("--window-overlap", "windowOverlap"),
        ("--window-blend", "windowBlend"),
        ("--window-rope", "windowRope"),
    ):
        _add(argv, flag, memory.get(key))

    audio = spec.get("audio") or {}
    audio_mode = str(audio.get("mode") or "none")
    if audio_mode == "file":
        _add(argv, "--audio", audio.get("path"))
    else:
        _add(argv, "--audio", audio_mode)

    out = spec.get("output") or {}
    if is_dub:
        # Source video decides geometry and frame count; only audio is generated.
        _add(argv, "--seed", out.get("seed"))
        _add(argv, "--name", out.get("name"))
        if output_path:
            argv.extend(["-o", output_path])
        return argv
    follow_source = spec.get("extendFollowSource") is True and bool(spec.get("extend"))
    follow_canvas = follows_canvas(spec)
    if not follow_source and not follow_canvas:
        width = int(out.get("width") or 0)
        height = int(out.get("height") or 0)
        if width > 0 and height > 0:
            argv.extend(["--width", str(width), "--height", str(height)])
        else:
            _add(argv, "--size", out.get("size"))
    if follow_canvas:
        canvas = str((spec.get("inpaint") or {}).get("canvas") or "")
        if canvas_is_image(canvas):
            _add(argv, "--frames", 1)
    else:
        _add(argv, "--frames", out.get("frames"))
    _add(argv, "--seed", out.get("seed"))
    _add(argv, "--crf", out.get("crf"))
    _add(argv, "--pix-fmt", out.get("pixFmt"))
    # ``embed`` is tela's default; omit it so existing argv stays byte-identical.
    if str(out.get("metadata") or "embed") == "none":
        argv.extend(["--metadata", "none"])
    _add(argv, "--name", out.get("name"))
    if output_path:
        argv.extend(["-o", output_path])

    return argv


def build_args(
    spec: dict[str, Any],
    *,
    prompt_path: str | None,
    negative_path: str | None = None,
    output_path: str | None = None,
) -> list[str]:
    """Render argv for a prompt-driven spec."""
    return _render_argv(
        spec,
        prompt_path=prompt_path,
        negative_path=negative_path,
        output_path=output_path,
    )


def build_storyboard_args(
    spec: dict[str, Any],
    *,
    storyboard_path: str,
    output_path: str | None = None,
) -> list[str]:
    """Render argv for a storyboard: one ``--shots @file``, never a prompt file."""
    return _render_argv(
        spec,
        prompt_path=None,
        negative_path=None,
        output_path=output_path,
        storyboard_path=storyboard_path,
    )


def build_refmod_args(spec: dict[str, Any], *, output_path: str) -> list[str]:
    """``tela refmod`` argv; ``-o`` is always the resolved target file.

    tela treats ``-o`` as ``name|path`` and resolves a bare name against the
    model root, so the app passes the absolute ``<root>/refmods/<name>.safetensors``
    instead. That is what lets the preview, the job snapshot and the file the
    engine writes agree without re-deriving the layout in two places.
    """
    refmod = spec.get("refmod") or {}
    argv: list[str] = ["refmod"]
    for ref in spec.get("refs") or []:
        token = format_ref(ref)
        if token:
            argv.extend(["--ref", token])
    if not output_path:
        raise ValueError("RefMod 输出路径为空")
    argv.extend(["-o", output_path])
    # ``--name`` is the label stored inside the safetensors metadata; the file
    # name is already in ``-o``. They are intentionally allowed to differ.
    _add(argv, "--name", refmod.get("outName"))
    _add(argv, "--mask", refmod.get("mask"))
    _add(argv, "--concept", refmod.get("concept"))
    _add(argv, "--description", refmod.get("description"))
    _add(argv, "--retention", refmod.get("retention"))
    # ``0`` is the spec sentinel for "let the engine decide". tela rejects a
    # *present* ``--max-seconds=0`` ("must be positive") and an explicit
    # ``--frames=0`` is just as meaningless, so the flags are omitted rather
    # than forwarded with the sentinel.
    max_seconds = _safe_float(refmod.get("maxSeconds"))
    if max_seconds is not None and max_seconds > 0:
        _add(argv, "--max-seconds", max_seconds)
    frames = _safe_int(refmod.get("frames"))
    if frames is not None and frames > 0:
        _add(argv, "--frames", frames)
    _add(argv, "--size", refmod.get("size"))
    _add(argv, "--dtype", refmod.get("dtype"))
    return argv


def build_replay_args(spec: dict[str, Any], *, output_path: str | None) -> list[str]:
    """Replay an embedded RenderSpec; only ``--from`` and ``-o`` may be emitted.

    Passing any of the app's defaults (checkpoint/size/frames/refs) would
    override what ``--from`` loads and defeat the 1:1 reproduction.
    """
    source = str((spec.get("replay") or {}).get("from") or "").strip()
    if not source:
        raise ValueError("缺少 --from 源文件")
    argv: list[str] = ["render", "--from", source]
    if output_path:
        argv.extend(["-o", output_path])
    return argv


def build_spec_args(
    spec: dict[str, Any],
    *,
    prompt_path: str | None,
    negative_path: str | None = None,
    output_path: str | None = None,
    storyboard_path: str | None = None,
) -> list[str]:
    """Pick the argv builder a spec needs; the one call site every caller shares.

    A storyboard render must emit ``--shots`` and never ``--prompt`` (tela
    rejects the combination), so the choice is keyed on the spec's mode rather
    than left to each caller. ``storyboard_path`` defaults to the stored
    ``spec["storyboard"]["filePath"]`` so a preview can be built without a job
    directory.
    """
    if str(spec.get("mode") or "") == "storyboard":
        path = storyboard_path or stored_storyboard_path(spec)
        return build_storyboard_args(spec, storyboard_path=path, output_path=output_path)
    if str(spec.get("mode") or "") == "replay":
        return build_replay_args(spec, output_path=output_path)
    if str(spec.get("mode") or "") == "refmod":
        # A build has no prompt/shots file; ``-o`` is mandatory and is resolved
        # by the caller (which knows the model root).
        return build_refmod_args(spec, output_path=output_path or "")
    return build_args(
        spec,
        prompt_path=prompt_path,
        negative_path=negative_path,
        output_path=output_path,
    )


# Shot keys the app knows how to normalize. The engine-visible subset depends on
# its version: 0.5.18 only reads the first five, 0.5.22 adds per-shot refs,
# keyframe chaining and cfg. `prev` is still not a field (0.5.18 rejected it, and
# the 0.5.22 equivalent is ``first_frame: "prev"``), so it stays "unknown".
SHOT_KEYS = (
    "prompt",
    "frames",
    "seconds",
    "seed",
    "prompt_neg",
    "chain",
    "firstFrame",
    "lastFrame",
    "refs",
    "refmods",
    "cfg",
    # Engine-shaped aliases accepted on import (``--shots`` JSON uses these).
    "first_frame",
    "last_frame",
    "ref",
    "refmod",
)
MAX_SHOT_PROMPT = 8000
MAX_SHOT_REFS = 16
# 0.5.22 is the first release whose ``--shots`` accepts per-shot chain/refs.
SHOT_CHAIN_MIN = (0, 5, 22)
_SHOT_ENGINE_KEYS = ("prompt", "frames", "seconds", "seed", "prompt_neg")


def storyboard_supports_chain(engine_version: str | None) -> bool:
    """Whether this engine's ``--shots`` understands chain/refs/cfg."""
    from .util import version_key

    return bool(engine_version) and version_key(str(engine_version)) >= SHOT_CHAIN_MIN


def _shot_refs(raw: Any, index: int, issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize per-shot references to ``{kind, path, sizeExpr?}``."""
    if raw is None:
        return []
    items = raw if isinstance(raw, list) else [raw]
    refs: list[dict[str, Any]] = []
    for item in items:
        if isinstance(item, str):
            item = {"path": item}
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or "").strip()
        if not path:
            issues.append(
                make_issue(
                    "SHOT_REF_PATH_MISSING",
                    30,
                    "block",
                    f"第 {index} 镜有一个空参考素材",
                    field=f"storyboard.shots.{index - 1}.refs",
                )
            )
            continue
        kind = str(item.get("kind") or "").strip().lower()
        if kind not in {"image", "video", "audio"}:
            kind = infer_kind(path)
        ref: dict[str, Any] = {"kind": kind, "path": path}
        size_expr = str(item.get("sizeExpr") or "").strip()
        if size_expr:
            ref["sizeExpr"] = size_expr
        refs.append(ref)
    if len(refs) > MAX_SHOT_REFS:
        issues.append(
            make_issue(
                "SHOT_REF_TOO_MANY",
                30,
                "block",
                f"第 {index} 镜有 {len(refs)} 个参考素材，上限 {MAX_SHOT_REFS}",
                field=f"storyboard.shots.{index - 1}.refs",
            )
        )
        refs = refs[:MAX_SHOT_REFS]
    return refs


def _shot_refmods(raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    items = raw if isinstance(raw, list) else [raw]
    refmods: list[dict[str, Any]] = []
    for item in items:
        if isinstance(item, str):
            item = {"ref": item}
        if not isinstance(item, dict):
            continue
        ref = str(item.get("ref") or item.get("path") or "").strip()
        if not ref:
            continue
        entry: dict[str, Any] = {"ref": ref}
        strength = _safe_float(item.get("strength"))
        if strength is not None:
            entry["strength"] = min(max(strength, 0.0), 1.0)
        copies = _safe_int(item.get("copies"))
        if copies is not None:
            entry["copies"] = min(max(copies, 1), 10)
        refmods.append(entry)
    return refmods[:MAX_SHOT_REFS]


def _prev_keyframe(raw: Any) -> str:
    """``prev``/``chain`` → ``prev``; empty/off → ``""``; anything else unchanged."""
    value = str(raw or "").strip().lower()
    if value in {"prev", "chain"}:
        return "prev"
    if value in {"", "none", "off"}:
        return ""
    return str(raw).strip()


def normalize_shot(raw: Any, index: int) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Coerce one shot into the app shape and report what was dropped."""
    issues: list[dict[str, Any]] = []
    if not isinstance(raw, dict):
        raw = {}
    prompt = raw.get("prompt")
    prompt = prompt if isinstance(prompt, str) else ""
    shot: dict[str, Any] = {"prompt": prompt[:MAX_SHOT_PROMPT]}
    if len(prompt) > MAX_SHOT_PROMPT:
        issues.append(
            make_issue(
                "SHOT_PROMPT_TRUNCATED",
                30,
                "info",
                f"第 {index} 镜的提示词超过 {MAX_SHOT_PROMPT} 字，已截断",
                field=f"storyboard.shots.{index - 1}.prompt",
            )
        )
    if not shot["prompt"].strip():
        issues.append(
            make_issue(
                "SHOT_PROMPT_MISSING",
                30,
                "block",
                f"第 {index} 镜没有提示词",
                field=f"storyboard.shots.{index - 1}.prompt",
                hint="每一镜都必须写提示词；引擎对空提示词的镜头直接拒绝（--shots: shot N is missing a string 'prompt'）。",
            )
        )

    frames = _safe_int(raw.get("frames"))
    seconds = _safe_float(raw.get("seconds"))
    if frames is not None and seconds is not None:
        issues.append(
            make_issue(
                "SHOT_FRAMES_AND_SECONDS",
                30,
                "warn",
                f"第 {index} 镜同时给了 frames 与 seconds，将只使用 frames",
                field=f"storyboard.shots.{index - 1}.frames",
            )
        )
    if frames is not None:
        if is_valid_frames(frames) and frames >= 1:
            shot["frames"] = frames
        else:
            issues.append(
                make_issue(
                    "SHOT_FRAMES_OFF_GRID",
                    30,
                    "block",
                    f"第 {index} 镜的帧数 {_int_text(frames)} 不在 17k+5 网格上",
                    field=f"storyboard.shots.{index - 1}.frames",
                    hint="使用 1 或 5, 22, 39, 56, 73, 90, …（1 + 17k）。",
                )
            )
    elif seconds is not None:
        if seconds > 0:
            shot["seconds"] = seconds
        else:
            issues.append(
                make_issue(
                    "SHOT_SECONDS_INVALID",
                    30,
                    "block",
                    f"第 {index} 镜的时长必须大于 0",
                    field=f"storyboard.shots.{index - 1}.seconds",
                )
            )

    seed = _safe_int(raw.get("seed"))
    if seed is not None:
        shot["seed"] = min(max(seed, 0), MAX_SEED)

    negative = raw.get("prompt_neg")
    if isinstance(negative, str) and negative.strip():
        shot["prompt_neg"] = negative.strip()[:MAX_SHOT_PROMPT]

    chain_raw = raw.get("chain")
    if isinstance(chain_raw, bool):
        shot["chain"] = chain_raw
    elif str(chain_raw).strip().lower() in {"true", "on", "1"}:
        shot["chain"] = True

    first_raw = raw["firstFrame"] if "firstFrame" in raw else raw.get("first_frame")
    if first_raw is not None:
        first = _prev_keyframe(first_raw)
        if first == "prev":
            shot["firstFrame"] = "prev"
        elif first:
            issues.append(
                make_issue(
                    "SHOT_KEYFRAME_INVALID",
                    30,
                    "warn",
                    f"第 {index} 镜的 firstFrame 只支持 prev / none，已忽略 {first!r}",
                    field=f"storyboard.shots.{index - 1}.firstFrame",
                )
            )
    last_raw = raw["lastFrame"] if "lastFrame" in raw else raw.get("last_frame")
    if last_raw is not None:
        last = _prev_keyframe(last_raw)
        if last == "prev":
            shot["lastFrame"] = "prev"
        elif last:
            issues.append(
                make_issue(
                    "SHOT_KEYFRAME_INVALID",
                    30,
                    "warn",
                    f"第 {index} 镜的 lastFrame 只支持 prev / none，已忽略 {last!r}",
                    field=f"storyboard.shots.{index - 1}.lastFrame",
                )
            )

    refs = _shot_refs(raw.get("refs", raw.get("ref")), index, issues)
    if refs:
        shot["refs"] = refs
    refmods = _shot_refmods(raw.get("refmods", raw.get("refmod")))
    if refmods:
        shot["refmods"] = refmods

    cfg = _safe_float(raw.get("cfg"))
    if cfg is not None:
        if 0.0 <= cfg <= 100.0:
            shot["cfg"] = cfg
        else:
            issues.append(
                make_issue(
                    "SHOT_CFG_INVALID",
                    30,
                    "block",
                    f"第 {index} 镜的 cfg 超出 0–100",
                    field=f"storyboard.shots.{index - 1}.cfg",
                )
            )

    dropped = sorted(
        str(key) for key, value in raw.items() if key not in SHOT_KEYS and value not in (None, "", [], {})
    )
    if dropped:
        issues.append(
            make_issue(
                "SHOT_FIELD_DROPPED",
                30,
                "info",
                f"第 {index} 镜的字段 {', '.join(dropped)} 不被引擎支持，已忽略",
                field=f"storyboard.shots.{index - 1}",
                hint="引擎接受 prompt / frames / seconds / seed / prompt_neg；0.5.22 还接受 chain / ref / refmod / first_frame / last_frame / cfg。",
            )
        )
    return shot, issues


def normalize_shots(shots: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """App-level shot sanitizer; keeps 0.5.22 fields for later argv gating."""
    if not isinstance(shots, list):
        return [], []
    result: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []
    for index, raw in enumerate(shots, start=1):
        shot, shot_issues = normalize_shot(raw, index)
        result.append(shot)
        issues.extend(shot_issues)
    return result, issues


def _engine_shot(shot: dict[str, Any], index: int, *, supports_chain: bool) -> dict[str, Any]:
    """Select the fields this engine's ``--shots`` actually reads."""
    out = {key: shot[key] for key in _SHOT_ENGINE_KEYS if key in shot}
    if not supports_chain:
        return out
    # From shot 2 on, 0.5.22 defaults ``chain`` to true. Write the value
    # explicitly so old boards keep rendering independent shots.
    if index > 1:
        out["chain"] = bool(shot.get("chain"))
    refs = shot.get("refs") or []
    if refs:
        out["ref"] = [format_ref(ref) for ref in refs]
    refmods = shot.get("refmods") or []
    if refmods:
        out["refmod"] = [format_refmod(item) for item in refmods]
    # ``chain`` already carries the "previous last frame" instruction; emitting
    # both would make the engine's behaviour depend on field order.
    if not out.get("chain"):
        if shot.get("firstFrame") == "prev":
            out["first_frame"] = "prev"
        if shot.get("lastFrame") == "prev":
            out["last_frame"] = "prev"
    if shot.get("cfg") is not None:
        out["cfg"] = shot["cfg"]
    return out


def storyboard_payload(
    shots: Any, *, engine_version: str | None = None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Shot array for ``--shots``, gated to what the engine actually reads.

    ``engine_version=None`` keeps the pre-0.5.22 shape (the five legacy keys),
    which is what the existing tests and old boards expect. Callers that know
    the active engine must pass it so 0.5.22 gets ``chain: false`` by default.
    """
    normalized, issues = normalize_shots(shots)
    supports = storyboard_supports_chain(engine_version)
    result: list[dict[str, Any]] = []
    for index, shot in enumerate(normalized, start=1):
        result.append(_engine_shot(shot, index, supports_chain=supports))
        if supports:
            continue
        used = [
            key
            for key in ("chain", "firstFrame", "lastFrame", "refs", "refmods", "cfg")
            if shot.get(key) not in (None, False, "", [], {})
        ]
        if used:
            issues.append(
                make_issue(
                    "SHOT_FIELD_DROPPED",
                    30,
                    "info",
                    f"第 {index} 镜的字段 {', '.join(used)} 需要 tela 0.5.22+，当前引擎会忽略",
                    field=f"storyboard.shots.{index - 1}",
                )
            )
    return result, issues


def _quote(arg: str) -> str:
    if _SAFE.match(arg) and " " not in arg:
        return arg
    return '"' + arg.replace('"', '\\"') + '"'


def _ps_quote(arg: str) -> str:
    if _SAFE.match(arg) and " " not in arg:
        return arg
    return "'" + arg.replace("'", "''") + "'"


def _bat_quote(arg: str) -> str:
    if _SAFE.match(arg) and " " not in arg:
        return arg
    return '"' + arg.replace('"', '""').replace("%", "%%") + '"'


def format_command_line(argv: list[str]) -> str:
    return " ".join(_quote(arg) for arg in argv)


def format_ps1(argv: list[str]) -> str:
    return "& " + " ".join(_ps_quote(arg) for arg in argv) if argv else ""


def format_bat(argv: list[str]) -> str:
    return " ".join(_bat_quote(arg) for arg in argv)


def preview_command(
    spec: dict[str, Any],
    *,
    engine_exe: str = "tela.exe",
    job_dir: str = "<jobDir>",
    models_root: str | Path | None = None,
) -> dict[str, Any]:
    # A replay carries its whole spec inside ``--from``; there is no prompt or
    # refmod target to synthesize.
    if str(spec.get("mode") or "") == "replay":
        out_path = default_output_path(spec)
        argv = [engine_exe, *build_replay_args(spec, output_path=out_path)]
        return {
            "argv": argv,
            "display": format_command_line(argv),
            "ps1": format_ps1(argv),
            "bat": format_bat(argv),
            "promptPath": "",
            "outputPath": out_path or "",
        }
    # A RefMod build is not a render: no prompt file, and ``-o`` must be the
    # absolute ``refmods/<name>.safetensors`` target. Without a model root (some
    # tests) show the same layout with a placeholder instead of an empty path.
    if str(spec.get("mode") or "") == "refmod":
        target = refmod_target_path(models_root, (spec.get("refmod") or {}).get("outName"))
        shown = str(target) if target else str(
            Path("<modelRoot>") / "refmods" / f"{refmod_name((spec.get('refmod') or {}).get('outName')) or '<name>'}.safetensors"
        )
        argv = [engine_exe, *build_refmod_args(spec, output_path=shown)]
        return {
            "argv": argv,
            "display": format_command_line(argv),
            "ps1": format_ps1(argv),
            "bat": format_bat(argv),
            "promptPath": "",
            "outputPath": shown,
        }
    prompt_path = f"{job_dir}/assets/prompt.txt"
    negative_path = f"{job_dir}/assets/prompt-neg.txt"
    # A storyboard job writes its shots here before rendering; naming it even
    # when the spec carries no saved ``filePath`` keeps the preview showing the
    # invocation that will actually run instead of a prompt render.
    storyboard_path = f"{job_dir}/assets/storyboard.json"
    output_path = default_output_path(spec)
    argv = [
        engine_exe,
        *build_spec_args(
            spec,
            prompt_path=prompt_path,
            negative_path=negative_path,
            output_path=output_path,
            storyboard_path=storyboard_path,
        ),
    ]
    return {
        "argv": argv,
        "display": format_command_line(argv),
        "ps1": format_ps1(argv),
        "bat": format_bat(argv),
        "promptPath": prompt_path,
        "outputPath": output_path,
    }
