"""Canonical render spec: mode metadata, defaults, and normalization."""

from __future__ import annotations

import copy
import math
import re
from pathlib import Path
from typing import Any

from .inpaint import INPAINT_DEFAULTS, canvas_is_image
from .refmods import DTYPES as REFMOD_DTYPES
from .refmods import MAX_CONCEPT as MAX_REFMOD_CONCEPT
from .refmods import MAX_DESCRIPTION as MAX_REFMOD_DESCRIPTION
from .refmods import MAX_REFMOD_FRAMES, MAX_REFMOD_SECONDS
from .util import version_key

SPEC_VERSION = 1
FRAME_STEP = 17
FRAME_BASE = 5
DIM_STEP = 32
FRAMES_PER_SECOND = 24
DURATION_MIN = 1
DURATION_MAX = 15
# 长视频 is windowed, so a single clip can be far longer than the 15 s ceiling the
# other video modes use. Five minutes stays well under MAX_FRAMES.
DURATION_MAX_LONG = 300
LONG_DURATION_MODES = frozenset({"long-video"})
# Aspect ratios offered by the output panel. Order is the UI order.
ASPECTS = ("1:1", "4:3", "3:2", "16:9", "21:9", "32:9", "9:16", "3:4", "2:3", "4:5", "5:4")

# Sane upper bounds for values that may arrive from untrusted JSON. They keep
# issue messages, argv and later serialization steps away from multi-thousand
# digit integers while staying far above any realistic render request.
MAX_FRAMES = 100_000
MAX_DIMENSION = 65_536
MAX_SEED = 2**31 - 1
MAX_CRF = 51  # tela render --crf <0..51>

# A storyboard is one render; each shot costs a prompt encode, so the list is
# capped well below anything that would take days to finish.
MAX_STORYBOARD_SHOTS = 100
SHOT_CAP_STORYBOARD_0_6_1 = 64


def storyboard_max_shots(engine_version: str | None) -> int:
    """Stories per ``--shots`` call: tela 0.6.1 lowered its cap to 64."""
    if engine_version and version_key(str(engine_version).strip()) >= (0, 6, 1):
        return SHOT_CAP_STORYBOARD_0_6_1
    return MAX_STORYBOARD_SHOTS


# Upper bound for integers left in passthrough sections so the planned JSON
# response (``json.dumps(..., allow_nan=False)``) always stays encodable.
MAX_JSON_INT = 2**53 - 1
_JSON_MAX_DEPTH = 64

IDEOGRAM_MODE = "ideogram"

MODE_IDS: tuple[str, ...] = (
    "ref2va-swap",
    "ref2va-multi",
    "i2v",
    "t2v",
    "fl2va-keyframes",
    "image-16mp",
    "image-4-8mp",
    "ideogram",
    "pih3-fast",
    "viggle-remake",
    "long-video",
    "storyboard",
    "inpaint",
    "refmod",
    "quantize",
    "replay",
    "dub",
)

IMAGE_MODES = frozenset({"image-16mp", "image-4-8mp"})
VIDEO_MODES = frozenset(MODE_IDS) - IMAGE_MODES - {"refmod", "quantize", "dub", IDEOGRAM_MODE}

# Mode a fresh workbench opens on, and the fallback whenever a request omits
# ``mode``. Kept as one constant so the UI (``web/src/lib/spec.ts``), the API
# defaults and the normalizer cannot drift apart.
DEFAULT_MODE = "ref2va-multi"

MODE_META: dict[str, dict[str, Any]] = {
    "ref2va-swap": {
        "label": "角色替换 Ref2VA",
        "description": "用参考人物替换 guide 视频中的角色，保留动作与音频。",
        "output": "mp4",
        "p0": True,
        "requires": ["checkpoint", "refs"],
        "inputs": ["refs"],
    },
    "ref2va-multi": {
        "label": "多参考生视频",
        "description": "人物、道具、场景多图参考合成。",
        "output": "mp4",
        "p0": False,
        "requires": ["checkpoint", "refs"],
        "inputs": ["refs"],
    },
    "i2v": {
        "label": "单图动画 I2V",
        "description": "以首帧图驱动生成视频，可自动生成语音。",
        "output": "mp4",
        "p0": True,
        "requires": ["checkpoint", "firstFrame"],
        "inputs": ["frames"],
    },
    "t2v": {
        "label": "文生视频 + 语音",
        "description": "六段式提示词直接生成带语音的视频。",
        "output": "mp4",
        "p0": False,
        "requires": ["checkpoint", "prompt"],
        "inputs": [],
    },
    "fl2va-keyframes": {
        "label": "首尾帧 FL2VA",
        "description": "首帧与尾帧约束生成视频。",
        "output": "mp4",
        "p0": False,
        "requires": ["checkpoint", "firstFrame"],
        "inputs": ["frames"],
    },
    "image-16mp": {
        "label": "16.82 MP 静图",
        "description": "3552x4736 高分辨率静图生成。",
        "output": "png",
        "p0": True,
        "requires": ["checkpoint", "prompt"],
        "inputs": ["refs"],
    },
    "image-4-8mp": {
        "label": "4–8 MP 静图",
        "description": "中等分辨率静图，适合快速迭代。",
        "output": "png",
        "p0": False,
        "requires": ["checkpoint", "prompt"],
        "inputs": ["refs"],
    },
    "ideogram": {
        "label": "Ideogram 4.6 图像",
        "description": "9.3B 流匹配图像模型：0 张参考图文生图，1–3 张参考图编辑。",
        "output": "png",
        "p0": False,
        "requires": ["checkpoint", "prompt"],
        "inputs": ["refs"],
    },
    "pih3-fast": {
        "label": "pi-H3 1.5 快速",
        "description": "4/2 步 DWD 快速生成。",
        "output": "mp4",
        "p0": False,
        "requires": ["checkpoint", "prompt"],
        "inputs": [],
    },
    "viggle-remake": {
        "label": "Viggle Remake",
        "description": "源视频 + sheet / RefMod 重制。",
        "output": "mp4",
        "p0": False,
        "requires": ["checkpoint", "refs"],
        "inputs": ["refs"],
    },
    "long-video": {
        "label": "长视频",
        "description": "分窗生成并混合，支持多窗口提示词。",
        "output": "mp4",
        "p0": False,
        "requires": ["checkpoint", "prompt"],
        "inputs": ["refs"],
    },
    "storyboard": {
        "label": "故事板",
        "description": "多镜头 JSON 一次性渲染。",
        "output": "mp4",
        "p0": False,
        "requires": ["checkpoint", "shots"],
        "inputs": [],
    },
    "inpaint": {
        "label": "局部重绘 / FaceFix",
        "description": "canvas + mask 局部重绘。",
        "output": "mp4",
        "p0": False,
        "requires": ["checkpoint", "canvas", "mask"],
        "inputs": ["refs"],
    },
    "refmod": {
        "label": "RefMod 构建",
        "description": "从参考素材生成可复用参考潜变量。",
        "output": "safetensors",
        "p0": False,
        "requires": ["refs"],
        "inputs": ["refs"],
    },
    "quantize": {
        "label": "量化",
        "description": "把 checkpoint 量化为 INT4 / NVFP4。",
        "output": "safetensors",
        "p0": False,
        "requires": ["input"],
        "inputs": [],
    },
    "replay": {
        "label": "引擎回放",
        "description": "用 --from 读取成品内嵌的 RenderSpec，1:1 重跑。",
        "output": "mp4",
        "p0": False,
        "requires": ["replay"],
        "inputs": [],
        "hidden": True,
    },
    "dub": {
        "label": "配音",
        "description": "只重生成音频并 -c:v copy 重封装，画面不重绘。",
        "output": "mp4",
        "p0": False,
        "requires": ["checkpoint", "dubSource", "prompt"],
        "inputs": ["dubSource"],
        "hidden": True,
    },
}

# ``inputs`` declares which material slots a mode actually consumes, so the
# workbench can hide the rest instead of showing buttons that build flags the
# engine will ignore: ``refs`` = the ordered 添加素材 list, ``frames`` = the
# first/last keyframe slots. Empty means the card is not rendered at all
# (t2v, pi-H3, storyboard, quantize). Note this is about the UI, not argv -
# ``build_args`` still emits whatever the spec holds.
INPUT_REFS = "refs"
INPUT_FRAMES = "frames"


def mode_inputs(mode: str) -> list[str]:
    """Material slots ``mode`` uses, or an empty list for prompt-only modes."""
    return [str(item) for item in (MODE_META.get(mode, {}).get("inputs") or [])]


_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
_VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
_AUDIO_EXTS = {".wav", ".mp3", ".flac", ".m4a", ".aac", ".ogg", ".opus"}
_SIZE_RE = re.compile(r"^\s*(\d+)\s*[xX*]\s*(\d+)\s*$")
_LOW_PRECISION = ("int4", "nvfp4", "w4a8", "w4a4")
_AUDIO_MODES = frozenset({"forced", "generate", "none", "file"})
_LORA_MODES = frozenset({"fold", "branch", "ref", "none"})

QUANT_PARTS = (
    "dit",
    "attn",
    "attn-dense",
    "attn-sparse",
    "vae-video-enc",
    "vae-video-dec",
    "text",
)


class SpecError(ValueError):
    """A user-correctable spec problem."""

    def __init__(self, message: str, code: str = "SPEC_INVALID") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


def make_issue(
    code: str,
    rule_id: int,
    level: str,
    message: str,
    *,
    field: str = "",
    hint: str = "",
    fix: dict[str, Any] | None = None,
) -> dict[str, Any]:
    issue: dict[str, Any] = {
        "code": code,
        "ruleId": rule_id,
        "level": level,
        "message": message,
    }
    if field:
        issue["field"] = field
    if hint:
        issue["hint"] = hint
    if fix:
        issue["fix"] = fix
    return issue


def infer_kind(path: str) -> str:
    suffix = Path(str(path)).suffix.lower()
    if suffix in _AUDIO_EXTS:
        return "audio"
    if suffix in _VIDEO_EXTS:
        return "video"
    return "image"


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any, *, wrap_scalar: bool = False) -> list[Any]:
    """Return a list only for real lists (optionally one string/dict).

    Untrusted JSON may contain any scalar where a list is expected; iterating
    those directly would raise ``TypeError`` or walk strings character by
    character.
    """
    if isinstance(value, list):
        return value
    if wrap_scalar and isinstance(value, (str, dict)):
        return [value]
    return []


def _as_str(value: Any, default: str) -> str:
    if value is None or isinstance(value, (bool, dict, list, tuple, set, frozenset)):
        return default
    try:
        text = str(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return text or default


def _safe_key(key: Any) -> str:
    if isinstance(key, str):
        return key
    try:
        return str(key)
    except (TypeError, ValueError, OverflowError):
        return ""


def _json_safe(value: Any, depth: int = 0) -> Any:
    """Return a copy that ``json.dumps(..., allow_nan=False)`` can encode.

    Untrusted passthrough sections (``accel``, ``memory``, ``inpaint``, shots,
    …) may contain huge ints, non-finite floats or non-string mapping keys.
    """
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, int):
        return max(-MAX_JSON_INT, min(MAX_JSON_INT, value))
    if isinstance(value, float):
        return value if math.isfinite(value) else 0.0
    if depth >= _JSON_MAX_DEPTH:
        return None
    if isinstance(value, dict):
        return {_safe_key(key): _json_safe(item, depth + 1) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_json_safe(item, depth + 1) for item in value]
    return _as_str(value, "")


def _as_int(value: Any, default: int) -> int:
    if isinstance(value, float) and not math.isfinite(value):
        return default
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _as_float(value: Any, default: float) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return result if math.isfinite(result) else default


def _as_bool(value: Any, default: bool) -> bool:
    return value if isinstance(value, bool) else default


def _normalize_inpaint(raw: Any) -> dict[str, Any]:
    data = _as_dict(raw)
    denoise = min(1.0, max(0.01, _as_float(data.get("denoise"), 1.0)))
    diffusion = _as_str(data.get("diffDiffusion"), "auto").strip().lower()
    if diffusion not in {"auto", "on", "off"}:
        diffusion = "auto"
    grow = max(0, min(_as_int(data.get("grow"), 0), 4096))
    feather = max(0, min(_as_int(data.get("feather"), 0), 4096))
    return {
        "canvas": _as_str(data.get("canvas"), "").strip(),
        "mask": _as_str(data.get("mask"), "").strip(),
        "invert": _as_bool(data.get("invert"), False),
        "grow": grow,
        "feather": feather,
        "denoise": denoise,
        "diffDiffusion": diffusion,
        "facefix": _as_bool(data.get("facefix"), False),
        "followCanvas": _as_bool(data.get("followCanvas"), True),
    }


def snap_frames(value: Any) -> int:
    frames = _as_int(value, FRAME_BASE)
    if frames <= 1:
        return 1
    if frames < FRAME_BASE:
        return FRAME_BASE
    frames = min(frames, MAX_FRAMES)
    # Integer arithmetic keeps absurd ints from overflowing a float division.
    steps = (frames - FRAME_BASE + FRAME_STEP // 2) // FRAME_STEP
    snapped = FRAME_STEP * max(0, steps) + FRAME_BASE
    if snapped > MAX_FRAMES:
        snapped = FRAME_STEP * ((MAX_FRAMES - FRAME_BASE) // FRAME_STEP) + FRAME_BASE
    return snapped


def is_valid_frames(value: Any) -> bool:
    try:
        frames = int(value)
    except (TypeError, ValueError, OverflowError):
        return False
    return frames == 1 or (frames >= FRAME_BASE and (frames - FRAME_BASE) % FRAME_STEP == 0)


def snap_dimension(value: Any) -> int:
    size = _as_int(value, DIM_STEP)
    if size <= DIM_STEP:
        return DIM_STEP
    size = min(size, MAX_DIMENSION)
    # Round half up rather than Python's banker's rounding: 1296 (exactly
    # halfway between 1280 and 1312) must snap to 1312, matching the CLI's
    # "nearest 32 multiple, ties go up" behaviour.
    steps = (size + DIM_STEP // 2) // DIM_STEP
    return max(DIM_STEP, min(MAX_DIMENSION, steps * DIM_STEP))


def _round_half_up(value: float) -> int:
    """Round half away from zero; Python's built-in round() is banker's rounding."""
    return int(math.floor(value + 0.5)) if value >= 0 else -int(math.floor(-value + 0.5))


def duration_bounds(mode: str) -> tuple[int, int]:
    """Accepted clip length (seconds) for ``mode``.

    Only 长视频 allows clips past the 15 s ceiling the other video modes use; its
    duration is a free-form input in the UI, the rest stay on a short preset list.
    """
    return DURATION_MIN, DURATION_MAX_LONG if mode in LONG_DURATION_MODES else DURATION_MAX


def frames_for_duration(
    seconds: Any,
    *,
    max_seconds: int = DURATION_MAX,
    min_seconds: float = float(DURATION_MIN),
) -> int:
    """Frame count for a clip duration, snapped up onto the 17k+5 grid.

    ``round(a*24)`` rounds to one frame when it comes out <= 1, otherwise the
    count is raised to at least 5 and snapped to ``5 + 17k``.

    ``min_seconds`` is the floor for the *conversion*, not the whole clip. A
    shot may legitimately be shorter than a second, so the per-shot callers pass
    ``1 / FRAMES_PER_SECOND`` instead of inheriting ``DURATION_MIN``: rounding a
    22-frame shot up to one second used to rewrite it to 39 frames. The default
    keeps every whole-clip caller byte-for-byte unchanged.
    """
    try:
        value = float(seconds)
    except (TypeError, ValueError, OverflowError):
        value = float(DURATION_MIN)
    if not math.isfinite(value):
        value = float(DURATION_MIN)
    value = min(max(value, float(min_seconds)), float(max_seconds))
    base = _round_half_up(value * FRAMES_PER_SECOND)
    # ``1`` is the one legal grid value below ``FRAME_BASE`` (see
    # ``is_valid_frames``). A sub-second shot can round to one frame, and padding
    # that up to 5 would still change the length the user asked for.
    if base <= 1:
        return 1
    base = max(FRAME_BASE, base)
    return base + (FRAME_BASE - base % FRAME_STEP) % FRAME_STEP


def parse_aspect(value: Any) -> tuple[int, int] | None:
    """Parse ``"16:9"`` into ``(16, 9)``; returns None when unsupported."""
    text = _as_str(value, "").strip()
    if text not in ASPECTS:
        return None
    left, _, right = text.partition(":")
    try:
        width, height = int(left), int(right)
    except ValueError:
        return None
    if width <= 0 or height <= 0:
        return None
    return width, height


def dimensions_for(aspect: Any, megapixels: Any) -> tuple[int, int] | None:
    """Width/height for an aspect ratio at a megapixel budget, snapped to 32."""
    ratio = parse_aspect(aspect)
    try:
        budget = float(megapixels)
    except (TypeError, ValueError, OverflowError):
        return None
    if ratio is None or not math.isfinite(budget) or budget <= 0:
        return None
    total = budget * 1_000_000
    width_ratio, height_ratio = ratio
    height = math.sqrt(total * height_ratio / width_ratio)
    width = height * width_ratio / height_ratio
    return snap_dimension(_round_half_up(width)), snap_dimension(_round_half_up(height))


def normalize_size_expr(value: Any) -> str:
    text = _as_str(value, "")
    match = _SIZE_RE.match(text)
    if not match:
        return text.strip()
    return f"{snap_dimension(match.group(1))}x{snap_dimension(match.group(2))}"


def _merge(base: Any, patch: Any) -> Any:
    if isinstance(base, dict) and isinstance(patch, dict):
        result = copy.deepcopy(base)
        for key, value in patch.items():
            result[key] = _merge(result[key], value) if key in result else copy.deepcopy(value)
        return result
    return copy.deepcopy(patch)


def _is_low_precision(name: str) -> bool:
    lowered = (name or "").lower()
    return any(token in lowered for token in _LOW_PRECISION)


def _base_spec() -> dict[str, Any]:
    return {
        "specVersion": SPEC_VERSION,
        "mode": DEFAULT_MODE,
        "engine": {"version": ""},
        "model": {
            "checkpoint": "",
            "preset": "",
            "loras": [],
            "textEncoder": "",
            "dwdAdapter": "",
            "imageVae": "",
        },
        "refs": [],
        "firstFrame": "",
        "lastFrame": "",
        "refmods": [],
        "prompt": {"text": "", "negative": "", "fileMode": True},
        "output": {
            "dir": "",
            "name": "",
            "nameTemplate": "",
            "aspect": "16:9",
            "megapixels": 0.92,
            "durationS": 3,
            "frames": 73,
            "seed": -1,
            "crf": 16,
            "pixFmt": "yuv420p",
            "metadata": "embed",
            "format": "mp4",
        },
        "sampling": {
            "sampler": "lcm",
            "steps": 6,
            "cfg": 1.0,
            "shift": "12/3",
            "knots": "",
            "guidance": "",
            "slg": "",
        },
        "latentUpscale": {
            "enabled": False,
            "model": "",
            "stage1Steps": 0,
            "scale": 2.0,
            "targetWidth": 0,
            "targetHeight": 0,
            "splitSigma": None,
        },
        "dials": [],
        "quant": {},
        "accel": {},
        "memory": {},
        "audio": {"mode": "none", "path": ""},
        "inpaint": {},
        # RefMod build parameters (mode ``refmod``); the render-side ``refmods``
        # list above is a different thing (mounting a built file with --refmod).
        "refmod": {
            "outName": "",
            "concept": "",
            "description": "",
            "retention": 0.8,
            "mask": "",
            "maxSeconds": 0,
            "frames": 0,
            "size": "",
            "dtype": "f32",
            "overwrite": False,
        },
        "storyboard": {"source": "inline", "filePath": "", "shots": []},
        "replay": {"from": ""},
        "extend": [],
        "extendFollowSource": False,
        "ideogram": {"snapback": "auto", "followRefSize": True},
        "dub": {"source": ""},
        "viggle": {"pins": "", "keyframeUntil": None, "remake": False},
        "advanced": {"extraArgs": []},
    }


def _apply_output_geometry(out: dict[str, Any]) -> None:
    """Derive width/height from aspect+megapixels and drop the legacy size expr."""
    dims = dimensions_for(out.get("aspect"), out.get("megapixels"))
    if dims:
        out["width"], out["height"] = dims
    out.pop("size", None)


def default_spec(mode: str = DEFAULT_MODE) -> dict[str, Any]:
    if mode not in MODE_IDS:
        raise SpecError(f"未知生成模式：{mode}", "SPEC_MODE_INVALID")
    spec = _base_spec()
    spec["mode"] = mode
    if mode in IMAGE_MODES:
        out = spec["output"]
        out.pop("durationS", None)
        if mode == "image-16mp":
            out.update({"frames": 1, "aspect": "3:4", "megapixels": 16.82})
        else:
            out.update({"frames": 1, "aspect": "1:1", "megapixels": 6.23})
        spec["sampling"].update({"sampler": "euler", "steps": 25, "cfg": 1.0, "shift": "3/3"})
        spec["audio"] = {"mode": "none", "path": ""}
        spec["model"]["imageVae"] = "auto"
        spec["quant"] = {"dit": "w4a8"}
    elif mode == "ref2va-swap":
        spec["output"].update({"frames": 73, "durationS": 3})
        spec["audio"] = {"mode": "forced", "path": ""}
        spec["quant"] = {"dit": "w4a8"}
    elif mode == "ref2va-multi":
        # The default landing mode, so its defaults are what a new user sees.
        # Multi-reference clips carry generated speech like the other video
        # modes; there is no guide video to inherit audio from.
        spec["output"].update({"frames": 73, "durationS": 3})
        spec["sampling"].update({"sampler": "euler", "steps": 25, "cfg": 1.0, "shift": "6/3"})
        spec["audio"] = {"mode": "generate", "path": ""}
        spec["quant"] = {"dit": "w4a8"}
    elif mode in {"i2v", "t2v"}:
        spec["output"].update({"frames": 73, "durationS": 3})
        spec["sampling"].update({"sampler": "euler", "steps": 25, "cfg": 1.0, "shift": "6/3"})
        spec["audio"] = {"mode": "generate", "path": ""}
        spec["quant"] = {"dit": "w4a8"}
    elif mode == "fl2va-keyframes":
        # 5s -> 124 frames.
        spec["output"].update({"frames": 124, "durationS": 5})
        spec["sampling"].update({"sampler": "euler", "steps": 25, "cfg": 1.0, "shift": "6/3"})
        spec["audio"] = {"mode": "generate", "path": ""}
        spec["quant"] = {"dit": "w4a8"}
    elif mode == "pih3-fast":
        spec["output"].update({"frames": 73, "durationS": 3})
        spec["sampling"].update({"sampler": "piflow", "steps": 4, "cfg": 1.0, "shift": "12/3"})
        spec["quant"] = {"dit": "w4a8"}
    elif mode == "dub":
        # Dubbing still runs the H3 audio branch; 25 steps matches the other
        # video presets and is the documented default for the page.
        spec["sampling"].update({"sampler": "euler", "steps": 25, "cfg": 1.0, "shift": "6/3"})
        spec["audio"] = {"mode": "generate", "path": ""}
        spec["quant"] = {"dit": "w4a8"}
    elif mode == "long-video":
        # 30 s is the mode's default clip length (editable in the output panel).
        long_max = duration_bounds(mode)[1]
        spec["output"].update({"frames": frames_for_duration(30, max_seconds=long_max), "durationS": 30})
        spec["sampling"].update({"sampler": "euler", "steps": 25, "cfg": 1.0, "shift": "6/3"})
        # 736 frames do not fit one window; ship the windowing defaults the mode
        # documents so the default 30 s clip is actually renderable.
        spec["memory"] = {"windowFrames": 141, "windowOverlap": 39, "windowBlend": "warmup:4:5"}
        spec["audio"] = {"mode": "generate", "path": ""}
        spec["quant"] = {"dit": "w4a8"}
    elif mode == "storyboard":
        # A storyboard is a dialogue-heavy format too; generated speech is the
        # useful default, matching the other video modes. Existing boards keep
        # their saved ``audio.mode`` (``none`` / ``forced`` included).
        spec["audio"] = {"mode": "generate", "path": ""}
    elif mode == "inpaint":
        spec["output"].update({"frames": 73, "durationS": 3})
        spec["sampling"].update({"sampler": "euler", "steps": 25, "cfg": 1.0, "shift": "6/3"})
        spec["audio"] = {"mode": "none", "path": ""}
        spec["quant"] = {"dit": "w4a8"}
        spec["inpaint"] = dict(INPAINT_DEFAULTS)
    elif mode == IDEOGRAM_MODE:
        # PNG single-frame image model. 1.048576 MP is exactly 1024x1024 at 1:1;
        # the generic 1.0 MP preset snaps to 992x992 instead.
        out = spec["output"]
        out.pop("durationS", None)
        out.update(
            {
                "frames": 1,
                "aspect": "1:1",
                "megapixels": 1.048576,
                "format": "png",
            }
        )
        spec["sampling"].update(
            {"sampler": "euler", "steps": 12, "cfg": 1.0, "shift": "", "knots": ""}
        )
        spec["audio"] = {"mode": "none", "path": ""}
        spec["quant"] = {"dit": "int8", "text": "int8"}
    elif mode == "refmod":
        # A RefMod is a single encoded artefact, not a clip: frames/duration on
        # ``output`` are irrelevant. ``refmod.frames`` is the number of frames
        # sampled from the references, left at 0 so the engine picks.
        out = spec["output"]
        out.pop("durationS", None)
        out.update({"frames": 1, "seed": -1})
        spec["audio"] = {"mode": "none", "path": ""}
    _apply_output_geometry(spec["output"])
    return spec


def _normalize_loras(value: Any) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for item in _as_list(value, wrap_scalar=True):
        if isinstance(item, str):
            item = {"path": item}
        if not isinstance(item, dict):
            continue
        path = _as_str(item.get("path"), "").strip()
        if not path:
            # Keep an explicitly requested-but-not-yet-filled row. Dropping it
            # made the UI's "添加" button look broken: the row appeared, then the
            # normalized spec came back without it.
            if item.get("mode") is not None or item.get("strength") is not None:
                placeholder: dict[str, Any] = {"path": ""}
                if item.get("strength") is not None:
                    placeholder["strength"] = _as_float(item.get("strength"), 1.0)
                lora_mode = _as_str(item.get("mode"), "").strip()
                if lora_mode in _LORA_MODES:
                    placeholder["mode"] = lora_mode
                result.append(placeholder)
            continue
        lora: dict[str, Any] = {"path": path}
        if item.get("strength") is not None:
            lora["strength"] = _as_float(item.get("strength"), 1.0)
        lora_mode = _as_str(item.get("mode"), "").strip()
        if lora_mode in _LORA_MODES:
            lora["mode"] = lora_mode
        result.append(lora)
    return result


def _normalize_storyboard_shots(raw: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Clean every shot with the same rules the argv builder applies.

    Imported lazily: ``app.command`` imports this module for the frame grid, so a
    module-level import back would be circular.
    """
    from .command import normalize_shots

    if not isinstance(raw, list):
        return [], []
    issues: list[dict[str, Any]] = []
    if len(raw) > MAX_STORYBOARD_SHOTS:
        issues.append(
            make_issue(
                "SHOT_COUNT_TRUNCATED",
                30,
                "info",
                f"故事板最多 {MAX_STORYBOARD_SHOTS} 镜，多出的 {len(raw) - MAX_STORYBOARD_SHOTS} 镜已丢弃",
                field="storyboard.shots",
            )
        )
        raw = raw[:MAX_STORYBOARD_SHOTS]
    shots, shot_issues = normalize_shots(raw)
    return shots, [*issues, *shot_issues]


def _normalize_refmod(raw: dict[str, Any], issues: list[dict[str, Any]]) -> dict[str, Any]:
    """Coerce the build block for mode ``refmod``.

    Numbers are bounded here so an absurd JSON integer cannot reach argv or an
    issue message; out-of-range values are still reported by rule 31 rather than
    silently clamped into something the user did not ask for.
    """
    out_name = _as_str(raw.get("outName"), "").strip()
    if out_name.lower().endswith(".safetensors"):
        out_name = out_name[: -len(".safetensors")].strip()
    concept = _as_str(raw.get("concept"), "").strip()
    if len(concept) > MAX_REFMOD_CONCEPT:
        concept = concept[:MAX_REFMOD_CONCEPT]
        issues.append(
            make_issue(
                "REFMOD_CONCEPT_TRUNCATED",
                31,
                "info",
                f"概念超过 {MAX_REFMOD_CONCEPT} 字，已截断",
                field="refmod.concept",
            )
        )
    description = _as_str(raw.get("description"), "").strip()
    if len(description) > MAX_REFMOD_DESCRIPTION:
        description = description[:MAX_REFMOD_DESCRIPTION]
        issues.append(
            make_issue(
                "REFMOD_DESCRIPTION_TRUNCATED",
                31,
                "info",
                f"描述超过 {MAX_REFMOD_DESCRIPTION} 字，已截断",
                field="refmod.description",
            )
        )
    retention = _as_float(raw.get("retention"), 0.8)
    frames = min(max(_as_int(raw.get("frames"), 0), 0), MAX_REFMOD_FRAMES + 1)
    max_seconds = min(
        max(_as_float(raw.get("maxSeconds"), 0.0), 0.0), MAX_REFMOD_SECONDS + 1
    )
    dtype = _as_str(raw.get("dtype"), "f32").strip().lower() or "f32"
    if dtype not in REFMOD_DTYPES:
        # Keep the invalid token so rule 31 can name it instead of silently
        # building a file with a different precision than the user asked for.
        dtype = str(raw.get("dtype") or "").strip().lower()
    return {
        "outName": out_name,
        "concept": concept,
        "description": description,
        "retention": retention,
        "mask": _as_str(raw.get("mask"), "").strip(),
        "maxSeconds": int(max_seconds) if float(max_seconds).is_integer() else max_seconds,
        "frames": frames,
        "size": _as_str(raw.get("size"), "").strip()[:32],
        "dtype": dtype,
        "overwrite": bool(raw.get("overwrite")),
    }


def prepare_spec(raw: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Merge defaults, coerce types, snap frames/dimensions, and return notices."""
    if not isinstance(raw, dict):
        raise SpecError("spec 必须是 JSON 对象")
    mode = _as_str(raw.get("mode"), DEFAULT_MODE).strip() or DEFAULT_MODE
    defaults = default_spec(mode)
    spec = _merge(defaults, raw)
    issues: list[dict[str, Any]] = []
    spec["specVersion"] = SPEC_VERSION
    spec["mode"] = mode
    is_ideogram = mode == IDEOGRAM_MODE

    engine = _as_dict(spec.get("engine"))
    spec["engine"] = {"version": _as_str(engine.get("version"), "")}

    model = _as_dict(spec.get("model"))
    default_model = defaults["model"]
    spec["model"] = {
        "checkpoint": _as_str(model.get("checkpoint"), default_model["checkpoint"]),
        "preset": _as_str(model.get("preset"), default_model["preset"]),
        "loras": _normalize_loras(model.get("loras")),
        "textEncoder": _as_str(model.get("textEncoder"), default_model["textEncoder"]),
        "dwdAdapter": _as_str(model.get("dwdAdapter"), default_model["dwdAdapter"]),
        "imageVae": _as_str(model.get("imageVae"), default_model["imageVae"]),
    }
    if is_ideogram:
        # An image model loads neither H3 presets nor H3 image/audio VAEs.
        spec["model"]["preset"] = ""
        spec["model"]["imageVae"] = ""
        spec["model"]["dwdAdapter"] = ""
    if _is_low_precision(spec["model"]["checkpoint"]):
        for lora in spec["model"]["loras"]:
            if lora.get("path") and lora["path"] != "none" and not lora.get("mode"):
                lora["mode"] = "branch"
                issues.append(
                    make_issue(
                        "V13_LORA_BRANCH",
                        13,
                        "info",
                        f"LoRA {lora['path']} 已自动使用 branch 模式",
                        field="model.loras",
                        hint="INT4 / NVFP4 checkpoint 的 LoRA 必须走 branch。",
                        fix={"kind": "set", "label": "保持 branch", "value": "branch"},
                    )
                )

    refs: list[dict[str, Any]] = []
    for index, item in enumerate(_as_list(spec.get("refs"), wrap_scalar=True)):
        if isinstance(item, str):
            item = {"path": item}
        if not isinstance(item, dict):
            continue
        path = _as_str(item.get("path"), "").strip()
        if not path:
            continue
        kind = _as_str(item.get("kind"), "").strip().lower()
        if kind not in {"image", "video", "audio"}:
            kind = infer_kind(path)
        ref: dict[str, Any] = {
            "id": _as_str(item.get("id"), f"r{index + 1}"),
            "kind": kind,
            "path": path,
        }
        size_expr = _as_str(item.get("sizeExpr"), "").strip()
        # ``:match`` / ``:max`` only apply to image refs; drop stale suffixes on
        # video / audio so old drafts cannot produce an invalid --ref token.
        if size_expr and kind == "image":
            ref["sizeExpr"] = size_expr
        if item.get("pinnedIndex") is not None:
            ref["pinnedIndex"] = _as_int(item.get("pinnedIndex"), 0)
        # 0.5.20+ ``--ref ...:prompt`` keeps the reference in the prompt encoder
        # only (no VAE latents). Stored as a boolean; argv appends the modifier.
        if item.get("promptOnly") is True:
            ref["promptOnly"] = True
        refs.append(ref)
    spec["refs"] = refs

    refmods: list[dict[str, Any]] = []
    for item in _as_list(spec.get("refmods"), wrap_scalar=True):
        if isinstance(item, str):
            item = {"ref": item}
        if not isinstance(item, dict):
            continue
        ref = _as_str(item.get("ref") or item.get("path"), "").strip()
        if not ref:
            continue
        entry: dict[str, Any] = {"ref": ref}
        if item.get("strength") is not None:
            entry["strength"] = _as_float(item.get("strength"), 1.0)
        if item.get("copies") is not None:
            entry["copies"] = _as_int(item.get("copies"), 1)
        refmods.append(entry)
    spec["refmods"] = refmods

    spec["refmod"] = _normalize_refmod(_as_dict(spec.get("refmod")), issues)

    spec["firstFrame"] = _as_str(spec.get("firstFrame"), "")
    spec["lastFrame"] = _as_str(spec.get("lastFrame"), "")

    prompt_raw = spec.get("prompt")
    if isinstance(prompt_raw, str):
        prompt = {"text": prompt_raw}
    else:
        prompt = _as_dict(prompt_raw)
    spec["prompt"] = {
        "text": _as_str(prompt.get("text"), ""),
        "negative": _as_str(prompt.get("negative"), ""),
        "fileMode": True,
    }

    default_out = defaults["output"]
    out = _as_dict(spec.get("output"))
    # What the caller actually sent decides which representation wins; the mode
    # defaults must never override an explicit size/frames from an old draft.
    raw_out = _as_dict(raw.get("output"))
    # Normalize the typed inpaint section before the output block: an image canvas
    # always renders a single frame, whether or not it follows the canvas
    # geometry. The real engine rejects anything else ("canvas has 1 frames, 73
    # needed"), so ``followCanvas: false`` must not smuggle a video frame count
    # through. Doing this before frame snapping also avoids a misleading
    # "100 → 107" grid notice for a value that is immediately replaced by 1.
    input_inpaint = _normalize_inpaint(spec.get("inpaint")) if mode == "inpaint" else None
    inpaint_single_frame = bool(input_inpaint and canvas_is_image(input_inpaint["canvas"]))
    geometry = ("aspect" in raw_out) or ("megapixels" in raw_out)
    # A *complete* legacy size (explicit WxH, or a size expression) wins over the
    # mode defaults; a lone width or height is ignored instead of producing a
    # spec with no usable dimensions at all.
    complete_legacy = ("size" in raw_out) or (
        raw_out.get("width") is not None and raw_out.get("height") is not None
    )

    # Duration drives the frame count: the UI picks seconds, the spec stores the
    # resulting 17k+5 frame count so the command line stays explicit.
    if is_ideogram:
        out.pop("durationS", None)
    elif mode in IMAGE_MODES:
        out.pop("durationS", None)
    elif "durationS" in raw_out:
        duration = _as_float(raw_out.get("durationS"), 0)
        low, high = duration_bounds(mode)
        if low <= duration <= high:
            out["durationS"] = _round_half_up(duration) if float(duration).is_integer() else duration
            out["frames"] = frames_for_duration(out["durationS"], max_seconds=high)
        else:
            out.pop("durationS", None)
    elif "frames" in raw_out:
        # Explicit frame count from an older draft wins; seconds are display-only.
        out.pop("durationS", None)

    default_frames = _as_int(default_out.get("frames"), 73)
    frames = _as_int(out.get("frames"), default_frames)
    frames = min(max(frames, 0), MAX_FRAMES)
    fixed_frames = (
        1 if (mode in IMAGE_MODES or is_ideogram or inpaint_single_frame) else snap_frames(frames)
    )
    if fixed_frames != frames and not inpaint_single_frame:
        issues.append(
            make_issue(
                "V03_FRAMES_GRID",
                3,
                "info",
                f"帧数 {frames} 已吸附到 {fixed_frames}",
                field="output.frames",
                hint="视频帧数必须是 1 或 17k+5（5, 22, 39, 56, 73, …）。",
                fix={"kind": "set", "label": f"使用 {fixed_frames}", "value": fixed_frames},
            )
        )
    out["frames"] = fixed_frames

    # Aspect ratio + megapixels is the authoritative way to choose the size.
    budget = _as_float(out.get("megapixels"), 0)
    dims = None if (complete_legacy and not geometry) else dimensions_for(out.get("aspect"), budget)
    if not dims and not (complete_legacy and not geometry):
        # Unusable aspect/megapixels: fall back to the mode's own defaults so the
        # spec keeps a consistent aspect+megapixels pair instead of a bare size.
        fallback = dimensions_for(default_out.get("aspect"), default_out.get("megapixels"))
        if fallback:
            out["aspect"] = default_out.get("aspect")
            out["megapixels"] = default_out.get("megapixels")
            dims = fallback
    if dims:
        out["aspect"] = _as_str(out.get("aspect"), "").strip()
        out["megapixels"] = round(_as_float(out.get("megapixels"), 0), 4)
        out["width"], out["height"] = dims
        out.pop("size", None)
    else:
        # Legacy (or explicit) size / width+height: let the code below own it.
        out.pop("aspect", None)
        out.pop("megapixels", None)
        if "size" in raw_out:
            out.pop("width", None)
            out.pop("height", None)

    default_size = _as_str(default_out.get("size"), "").strip()
    size = _as_str(out.get("size"), "").strip() or default_size
    normalized_size = normalize_size_expr(size)
    if normalized_size != size:
        issues.append(
            make_issue(
                "V04_DIM_MULTIPLE",
                4,
                "info",
                f"尺寸 {size} 已吸附到 {normalized_size}",
                field="output.size",
                hint="宽高必须是 32 的倍数。",
                fix={"kind": "set", "label": f"使用 {normalized_size}", "value": normalized_size},
            )
        )
    out["size"] = normalized_size

    raw_width = _as_int(out.get("width"), 0)
    raw_height = _as_int(out.get("height"), 0)
    if raw_width > 0 and raw_height > 0:
        width = snap_dimension(raw_width)
        height = snap_dimension(raw_height)
        if (width, height) != (raw_width, raw_height):
            safe_width = min(raw_width, MAX_DIMENSION)
            safe_height = min(raw_height, MAX_DIMENSION)
            issues.append(
                make_issue(
                    "V04_DIM_MULTIPLE",
                    4,
                    "info",
                    f"宽高 {safe_width}x{safe_height} 已吸附到 {width}x{height}",
                    field="output.width",
                    hint="宽高必须是 32 的倍数。",
                    fix={"kind": "set", "label": "使用吸附后的宽高", "value": [width, height]},
                )
            )
        out["width"] = width
        out["height"] = height
        out.pop("size", None)
    elif raw_width > 0 or raw_height > 0:
        issues.append(
            make_issue(
                "V04_DIM_MULTIPLE",
                4,
                "warn",
                "宽高必须同时提供；已保留 size 表达式",
                field="output.width",
                hint="要么同时给出 width 和 height，要么只使用 size。",
            )
        )
        out.pop("width", None)
        out.pop("height", None)
    else:
        out.pop("width", None)
        out.pop("height", None)

    out["dir"] = _as_str(out.get("dir"), _as_str(default_out.get("dir"), ""))
    out["name"] = _as_str(out.get("name"), _as_str(default_out.get("name"), ""))
    out["nameTemplate"] = _as_str(out.get("nameTemplate"), "")[:120]
    seed = _as_int(out.get("seed"), _as_int(default_out.get("seed"), -1))
    out["seed"] = min(max(seed, -MAX_SEED), MAX_SEED)
    crf = _as_int(out.get("crf"), _as_int(default_out.get("crf"), 16))
    out["crf"] = min(max(crf, 0), MAX_CRF)
    out["pixFmt"] = _as_str(out.get("pixFmt"), _as_str(default_out.get("pixFmt"), "yuv420p"))
    metadata = _as_str(out.get("metadata"), "embed").strip().lower()
    out["metadata"] = metadata if metadata in {"embed", "none"} else "embed"
    if is_ideogram:
        out["format"] = "png"
    else:
        output_format = _as_str(out.get("format"), "mp4").strip().lower()
        out["format"] = output_format if output_format in {"mp4", "wav", "flac", "mp3"} else "mp4"
    spec["output"] = out

    default_sampling = defaults["sampling"]
    sampling = _as_dict(spec.get("sampling"))
    spec["sampling"] = {
        "sampler": _as_str(sampling.get("sampler"), _as_str(default_sampling.get("sampler"), "")),
        "steps": _as_int(sampling.get("steps"), _as_int(default_sampling.get("steps"), 0)),
        "cfg": _as_float(sampling.get("cfg"), _as_float(default_sampling.get("cfg"), 1.0)),
        "shift": _as_str(sampling.get("shift"), _as_str(default_sampling.get("shift"), "")),
        "knots": _as_str(sampling.get("knots"), _as_str(default_sampling.get("knots"), "")),
        "guidance": _as_str(sampling.get("guidance"), "").strip(),
        "slg": _as_str(sampling.get("slg"), "").strip(),
    }

    latent = _as_dict(spec.get("latentUpscale"))
    steps = max(1, _as_int(spec["sampling"].get("steps"), 1))
    stage1 = _as_int(latent.get("stage1Steps"), 0)
    stage1 = max(0, min(stage1, steps - 1))
    scale = _as_float(latent.get("scale"), 2.0)
    if not (1.0 <= scale <= 8.0):
        scale = 2.0
    target_w = _as_int(latent.get("targetWidth"), 0)
    target_h = _as_int(latent.get("targetHeight"), 0)
    target_w = snap_dimension(target_w) if target_w > 0 else 0
    target_h = snap_dimension(target_h) if target_h > 0 else 0
    split_sigma = _as_float(latent.get("splitSigma"), 0.0)
    if not (0 < split_sigma < 1):
        split_sigma = None
    spec["latentUpscale"] = {
        "enabled": bool(latent.get("enabled")),
        "model": _as_str(latent.get("model"), "").strip(),
        "stage1Steps": stage1,
        "scale": round(scale, 2),
        "targetWidth": target_w,
        "targetHeight": target_h,
        "splitSigma": split_sigma,
    }

    quant_raw = _as_dict(spec.get("quant"))
    quant: dict[str, str] = {}
    for key, value in quant_raw.items():
        if key in QUANT_PARTS:
            quant_value = _as_str(value, "")
            if quant_value:
                quant[key] = quant_value
    spec["quant"] = quant

    dials: list[dict[str, Any]] = []
    for item in _as_list(spec.get("dials"), wrap_scalar=True):
        if isinstance(item, str):
            item = {"ref": item}
        if not isinstance(item, dict):
            continue
        ref = _as_str(item.get("ref") or item.get("path"), "").strip()
        if not ref:
            continue
        entry: dict[str, Any] = {"ref": ref}
        if item.get("strength") is not None:
            entry["strength"] = _as_float(item.get("strength"), 1.0)
        if item.get("hold") is True:
            entry["hold"] = True
        dials.append(entry)
        if len(dials) >= 16:
            break
    spec["dials"] = dials

    spec["accel"] = _as_dict(spec.get("accel"))
    spec["memory"] = _as_dict(spec.get("memory"))

    default_audio_mode = _as_str(defaults["audio"].get("mode"), "none").strip().lower()
    audio_raw = spec.get("audio")
    if isinstance(audio_raw, str):
        audio = {"mode": audio_raw}
    else:
        audio = _as_dict(audio_raw)
    audio_mode = _as_str(audio.get("mode"), default_audio_mode).strip().lower()
    if audio_mode not in _AUDIO_MODES:
        audio_mode = default_audio_mode
    spec["audio"] = {
        "mode": audio_mode,
        "path": _as_str(audio.get("path"), _as_str(defaults["audio"].get("path"), "")),
    }

    if is_ideogram:
        spec["audio"] = {"mode": "none", "path": ""}
        ideogram_raw = _as_dict(spec.get("ideogram"))
        snapback = _as_str(ideogram_raw.get("snapback"), "auto").strip().lower()
        spec["ideogram"] = {
            "snapback": snapback if snapback in {"auto", "on", "off"} else "auto",
            "followRefSize": ideogram_raw.get("followRefSize") is not False,
        }

    if mode == "inpaint":
        assert input_inpaint is not None
        spec["inpaint"] = input_inpaint
        if inpaint_single_frame:
            spec["output"]["frames"] = 1
            spec["output"].pop("durationS", None)
    else:
        # Other modes keep the old passthrough (the workbench has no editor for
        # it, and the adversarial-input regression asserts values stay JSON-safe).
        spec["inpaint"] = _as_dict(spec.get("inpaint"))
    default_storyboard = defaults["storyboard"]
    storyboard = _as_dict(spec.get("storyboard"))
    shots, shot_issues = _normalize_storyboard_shots(storyboard.get("shots"))
    issues.extend(shot_issues)
    spec["storyboard"] = {
        "source": _as_str(storyboard.get("source"), _as_str(default_storyboard.get("source"), "inline")),
        "filePath": _as_str(storyboard.get("filePath"), ""),
        "shots": shots,
    }
    replay = _as_dict(spec.get("replay"))
    spec["replay"] = {"from": _as_str(replay.get("from"), "")}

    extends: list[dict[str, Any]] = []
    for item in _as_list(spec.get("extend"), wrap_scalar=True):
        if isinstance(item, str):
            item = {"path": item}
        if not isinstance(item, dict):
            continue
        path = _as_str(item.get("path"), "").strip()
        if not path:
            continue
        entry: dict[str, Any] = {"path": path}
        if item.get("frames") is not None:
            entry["frames"] = max(1, _as_int(item.get("frames"), 0))
        if item.get("at") is not None:
            entry["at"] = max(-1, _as_int(item.get("at"), 0))
        if item.get("noAudio") is True:
            entry["noAudio"] = True
        if item.get("soft") is True:
            entry["soft"] = True
        extends.append(entry)
        if len(extends) >= 8:
            break
    spec["extend"] = extends
    spec["extendFollowSource"] = spec.get("extendFollowSource") is True

    dub_raw = spec.get("dub")
    if isinstance(dub_raw, str):
        dub_raw = {"source": dub_raw}
    dub = _as_dict(dub_raw)
    spec["dub"] = {"source": _as_str(dub.get("source"), "").strip()}
    viggle = _as_dict(spec.get("viggle"))
    spec["viggle"] = {
        "pins": _as_str(viggle.get("pins"), ""),
        "keyframeUntil": viggle.get("keyframeUntil"),
        "remake": bool(viggle.get("remake")),
    }
    advanced = _as_dict(spec.get("advanced"))
    spec["advanced"] = {
        "extraArgs": [_as_str(item, "") for item in _as_list(advanced.get("extraArgs"))]
    }

    return _json_safe(spec), issues


def normalize_spec(raw: Any) -> dict[str, Any]:
    spec, _issues = prepare_spec(raw)
    return spec
