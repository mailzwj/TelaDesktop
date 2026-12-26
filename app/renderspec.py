"""Read tela's embedded ``RenderSpec`` and turn it into an app Spec.

tela 0.5.22 embeds the resolved render spec by default (``--metadata embed``):
PNG ``tEXt`` chunk ``tela``, MP4 container ``comment`` tag, or safetensors
``__metadata__["tela"]``. Reading it back is what makes "reproduce 1:1" and
"load these parameters" possible without asking the user to retype anything.

The parser is deliberately tolerant: unknown fields are ignored, and a missing
or unreadable payload is reported as an issue instead of raising.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from .spec import infer_kind, make_issue
from .util import run_capture

MAX_SPEC_BYTES = 256 * 1024
_SIZE_RE = re.compile(r"^\d+(?:\.\d+)?mp$|^\d+x\d+$|^match$|^max$", re.I)
_REF_MODES = {"forced", "generate", "none"}


def _issue(code: str, level: str, message: str, field: str = "source") -> dict[str, Any]:
    return make_issue(code, 32, level, message, field=field)


def _ffprobe() -> str | None:
    return shutil.which("ffprobe")


def _extract_png(path: Path) -> str | None:
    """Return the ``tela`` tEXt payload from a PNG, or ``None``."""
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return None
    offset = 8
    while offset + 8 <= len(raw):
        length = int.from_bytes(raw[offset : offset + 4], "big")
        kind = raw[offset + 4 : offset + 8]
        data = raw[offset + 8 : offset + 8 + length]
        if kind == b"tEXt":
            keyword, _, text = data.partition(b"\x00")
            if keyword.decode("latin-1", "replace").lower() == "tela":
                return text.decode("utf-8", "replace")
        elif kind == b"iTXt":
            # keyword\0 compression-flag compression-method language\0 translated\0 text
            parts = data.split(b"\x00", 5)
            if len(parts) == 6 and parts[0].decode("latin-1", "replace").lower() == "tela":
                return parts[5].decode("utf-8", "replace")
        offset += 12 + length
    return None


def _extract_mp4(path: Path, ffprobe: str | None = None) -> str | None:
    ffprobe = ffprobe or _ffprobe()
    if not ffprobe:
        return None
    code, out = run_capture(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format_tags=comment",
            "-of",
            "json",
            str(path),
        ],
        timeout=20,
    )
    if code != 0 or not out:
        return None
    try:
        data = json.loads(out)
    except ValueError:
        return None
    comment = (((data.get("format") or {}).get("tags") or {}).get("comment") or "")
    return str(comment) if comment else None


def _extract_safetensors(path: Path) -> str | None:
    try:
        with path.open("rb") as handle:
            size_raw = handle.read(8)
            if len(size_raw) != 8:
                return None
            length = int.from_bytes(size_raw, "little")
            if length <= 0 or length > MAX_SPEC_BYTES:
                return None
            header = json.loads(handle.read(length).decode("utf-8", "replace"))
    except (OSError, ValueError):
        return None
    metadata = header.get("__metadata__")
    if not isinstance(metadata, dict):
        return None
    value = metadata.get("tela")
    return value if isinstance(value, str) else None


def _extract_json(path: Path) -> str | None:
    try:
        if path.stat().st_size > MAX_SPEC_BYTES:
            return None
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def extract(
    path: str | Path, *, ffprobe: str | None = None
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Read the embedded RenderSpec from a finished file (or its JSON sidecar)."""
    target = Path(path)
    suffix = target.suffix.lower()
    if suffix == ".png":
        text = _extract_png(target)
    elif suffix in {".mp4", ".mov", ".mkv", ".webm", ".jpg", ".jpeg", ".webp"}:
        text = _extract_mp4(target, ffprobe)
    elif suffix == ".safetensors":
        text = _extract_safetensors(target)
    elif suffix == ".json":
        text = _extract_json(target)
    else:
        text = None
    if not text:
        return None, [_issue("RENDERSPEC_MISSING", "warn", "成品里没有可读取的渲染参数")]
    try:
        raw = json.loads(text)
    except ValueError as exc:
        return None, [_issue("RENDERSPEC_PARSE_FAILED", "warn", f"渲染参数不是合法 JSON：{exc}")]
    if not isinstance(raw, dict):
        return None, [_issue("RENDERSPEC_PARSE_FAILED", "warn", "渲染参数不是 JSON 对象")]
    if isinstance(raw.get("spec"), dict):
        raw = raw["spec"]
    return raw, []


def _options(raw: dict[str, Any]) -> dict[str, list[str]]:
    parsed: dict[str, list[str]] = {}
    for token in raw.get("options") or []:
        key, _, value = str(token).partition("=")
        if not key:
            continue
        parsed.setdefault(key, []).append(value)
    return parsed


def _pick(options: dict[str, list[str]], key: str, default: str = "") -> str:
    values = options.get(key) or []
    return str(values[-1]) if values else default


def _parse_ref(token: str) -> tuple[dict[str, Any] | None, bool]:
    text = str(token).strip()
    if not text:
        return None, False
    prompt_only = False
    parts = text.rsplit(":", 1)
    if len(parts) == 2 and parts[1].lower() == "prompt":
        prompt_only = True
        text = parts[0]
    size_expr = ""
    parts = text.rsplit(":", 1)
    if len(parts) == 2 and _SIZE_RE.match(parts[1]):
        size_expr = parts[1]
        text = parts[0]
    if not text:
        return None, prompt_only
    ref: dict[str, Any] = {"kind": infer_kind(text), "path": text}
    if size_expr:
        ref["sizeExpr"] = size_expr
    if prompt_only:
        ref["promptOnly"] = True
    return ref, prompt_only


def _parse_lora(token: str) -> dict[str, Any] | None:
    text = str(token).strip()
    if not text or text.lower() in {"none", "off"}:
        return None
    parts = text.split(":")
    mode = ""
    if len(parts) > 1 and parts[-1] in {"fold", "branch", "ref"}:
        mode = parts.pop()
    strength: float | None = None
    if len(parts) > 1:
        try:
            strength = float(parts[-1])
            parts.pop()
        except ValueError:
            pass
    path = ":".join(parts)
    if not path:
        return None
    lora: dict[str, Any] = {"path": path}
    if strength is not None:
        lora["strength"] = strength
    if mode:
        lora["mode"] = mode
    return lora


def _empty_latent_upscale() -> dict[str, Any]:
    return {
        "enabled": False,
        "model": "",
        "stage1Steps": 0,
        "scale": 2.0,
        "targetWidth": 0,
        "targetHeight": 0,
        "splitSigma": None,
    }


def _parse_latent_upscaler(token: str) -> dict[str, Any] | None:
    """Parse ``<model>:<S1>+<S2>[:size=WxH|:x<scale>][:split=<sigma>]``.

    The model may contain ``:`` (Windows drive), so the split marker is located
    from the right instead of with ``split(":")[0]``.
    """
    text = str(token or "").strip()
    if not text or text.lower() in {"off", "none"}:
        return None
    match = re.fullmatch(r"(.*):(\d+)\+(\d+)((?::[^:]*)*)", text)
    if not match:
        return None
    model = match.group(1).strip()
    if not model:
        return None
    stage1 = int(match.group(2))
    stage2 = int(match.group(3))
    rest = match.group(4)
    scale = 2.0
    target_w = 0
    target_h = 0
    split_sigma = None
    for part in rest.split(":")[1:]:
        key, _, value = part.partition("=")
        if key == "size":
            size_match = re.fullmatch(r"(\d+)[xX](\d+)", value)
            if size_match:
                target_w = int(size_match.group(1))
                target_h = int(size_match.group(2))
        elif key.startswith("x") and key[1:].replace(".", "", 1).isdigit():
            scale = float(key[1:])
        elif key == "split":
            try:
                split_sigma = float(value)
            except ValueError:
                split_sigma = None
    return {
        "enabled": True,
        "model": model,
        "stage1Steps": stage1,
        "scale": scale,
        "targetWidth": target_w,
        "targetHeight": target_h,
        "splitSigma": split_sigma,
        "_stage2": stage2,
    }


def to_app_spec(raw: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Map a tela RenderSpec onto the app's editable Spec shape."""
    if isinstance(raw.get("prompt"), dict) and raw.get("mode"):
        return raw, []
    issues: list[dict[str, Any]] = []
    options = _options(raw)
    ref_tokens = options.get("ref") or options.get("input") or []
    refs: list[dict[str, Any]] = []
    for token in ref_tokens:
        ref, _ = _parse_ref(token)
        if ref:
            refs.append(ref)
    refmods: list[dict[str, Any]] = []
    for token in options.get("refmod") or []:
        text = str(token).strip()
        if text:
            refmods.append({"ref": text})
    loras = [item for item in (_parse_lora(token) for token in options.get("lora") or []) if item]
    width = raw.get("width")
    height = raw.get("height")
    frames = raw.get("frames")
    try:
        frames_int = int(frames) if frames is not None else 0
    except (TypeError, ValueError):
        frames_int = 0
    checkpoint_name = Path(str(_pick(options, "checkpoint") or raw.get("model") or "")).name
    snapback_token = str(_pick(options, "snapback") or "").strip().lower()
    # Ideogram is identified by its family option or its checkpoint filename; it
    # may also render a single frame with no reference at all.
    is_ideogram = snapback_token != "" or "ideogram" in checkpoint_name.lower()
    if is_ideogram:
        mode = "ideogram"
    elif frames_int == 1:
        px = (int(width or 0) * int(height or 0))
        mode = "image-16mp" if px > 8_000_000 else "image-4-8mp"
    elif refs:
        mode = "ref2va-multi"
    else:
        mode = "t2v"
    if _pick(options, "remake") == "on":
        mode = "viggle-remake"
    if raw.get("shots"):
        issues.append(
            _issue(
                "RENDERSPEC_STORYBOARD",
                "warn",
                "这是故事板的 RenderSpec；工作台只回填第一镜，完整复现请用「引擎回放」",
            )
        )
    quant: dict[str, str] = {}
    for token in options.get("quant") or []:
        part, _, value = str(token).partition("=")
        if part and value:
            quant[part] = value
    audio_token = _pick(options, "audio")
    audio_mode = audio_token if audio_token in _REF_MODES else ("file" if audio_token else "none")
    latent_token = _pick(options, "latent-upscaler")
    latent = _parse_latent_upscaler(latent_token)
    latent_stage2 = 0
    if latent:
        latent_stage2 = int(latent.pop("_stage2", 0))
    if (
        latent_token
        and latent is None
        and str(latent_token).strip().lower() not in {"off", "none"}
    ):
        issues.append(
            _issue(
                "RENDERSPEC_LATENT_UPSCALE_UNSUPPORTED",
                "warn",
                "RenderSpec 里的 --latent-upscaler 不是两段式格式，已忽略",
            )
        )
    steps_value = _pick(options, "steps")
    if not steps_value and latent:
        steps_value = str(latent["stage1Steps"] + latent_stage2)
    spec: dict[str, Any] = {
        "mode": mode,
        "engine": {"version": str(raw.get("tela_version") or "")},
        "model": {
            "checkpoint": _pick(options, "checkpoint") or str(raw.get("model") or ""),
            "preset": _pick(options, "preset"),
            "loras": loras,
            "textEncoder": _pick(options, "text-encoder"),
            "dwdAdapter": _pick(options, "dwd-adapter"),
            "imageVae": _pick(options, "image-vae"),
        },
        "refs": refs,
        "refmods": refmods,
        "prompt": {
            "text": str(raw.get("prompt") or ""),
            "negative": _pick(options, "prompt-neg"),
            "fileMode": True,
        },
        "output": {
            "dir": "",
            "name": "",
            "nameTemplate": "",
            "width": int(width or 0),
            "height": int(height or 0),
            "frames": frames_int,
            "seed": raw.get("seed", -1),
            "metadata": "embed",
        },
        "sampling": {
            "sampler": _pick(options, "sampler"),
            "steps": steps_value,
            "cfg": raw.get("cfg"),
            "shift": _pick(options, "shift"),
            "knots": _pick(options, "knots"),
        },
        "quant": quant,
        "audio": {"mode": audio_mode, "path": "" if audio_mode in _REF_MODES else audio_token},
        "refmod": {},
        "storyboard": {"source": "inline", "filePath": "", "shots": []},
        "latentUpscale": latent or _empty_latent_upscale(),
        "advanced": {"extraArgs": []},
    }
    if audio_mode == "file":
        spec["audio"]["path"] = audio_token
    if mode == "ideogram":
        explicit_size = any(_pick(options, key) for key in ("size", "width", "height"))
        spec["ideogram"] = {
            "snapback": snapback_token if snapback_token in {"on", "off"} else "auto",
            "followRefSize": bool(refs) and not explicit_size,
        }
    return spec, issues
