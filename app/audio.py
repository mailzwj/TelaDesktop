"""audio.cpp integration: model discovery, CLI argv builders and SRT output.

The desktop application never links audio.cpp.  It runs ``audiocpp_cli.exe`` as
a child process, exactly like tela, and keeps all audio products under
``<output>/audio``.  This module is deliberately side-effect free: it only
describes paths, validates input and builds commands.  Execution lives in
:mod:`app.audiorunner`.
"""

from __future__ import annotations

import json
import math
import re
import struct
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

from .media import AUDIO_EXTS, VIDEO_EXTS, probe_video
from .util import run_capture

AUDIO_MODEL_DIR = "audio_models"
# Audio.cpp keeps TTS checkpoints in a role directory; each model gets its own
# subdirectory (for example ``audio_models/tts/IndexTTS2.5-GGUF``).
TTS_MODEL_DIR = "tts"
ASR_MODEL_DIR = "Qwen3-ASR-1.7B-GGUF"
ALIGNER_MODEL_DIR = "Qwen3-ForcedAligner-0.6B-GGUF"
DEFAULT_CLONE_MODEL_DIR = "IndexTTS2.5-GGUF"

# VoxCPM2's AudioVAE encoder always sees 16 kHz reference audio and reserves a
# fixed sample capacity.  audio.cpp defaults to 240000 samples (15 s), which
# rejects longer references with "AudioVAE encoder sample capacity exceeded".
# The capacity must also stay aligned to the encoder stride (640 samples).
VOXCPM2_FAMILY = "voxcpm2"
VOXCPM2_REFERENCE_RATE = 16000
VOXCPM2_CAPACITY_STRIDE = 640
VOXCPM2_DEFAULT_CAPACITY = 240000
VOXCPM2_FALLBACK_CAPACITY = 512000
VOXCPM2_CAPACITY_SESSION_KEY = "voxcpm2.audiovae_encoder_sample_capacity"

MAX_CLONE_TEXT = 1000
MAX_REFERENCE_TEXT = 1000
ASR_SOURCE_EXTS = AUDIO_EXTS | VIDEO_EXTS
SRT_LANGUAGES = {
    "zh",
    "en",
    "yue",
    "fr",
    "de",
    "it",
    "ja",
    "ko",
    "pt",
    "ru",
    "es",
}
CLONE_LANGUAGES = {"auto", "zh", "en", "ja", "es", "ar"}
ASR_LANGUAGES = {"auto", "zh", "en", "yue", "fr", "de", "it", "ja", "ko", "pt", "ru", "es"}


class AudioError(Exception):
    """A user-correctable audio workflow error."""

    def __init__(self, message: str, code: str = "AUDIO_INVALID", detail: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.detail = detail


def clone_option_supported(
    family: str, request_options: Iterable[str] | None, name: str
) -> bool:
    """Whether a clone family advertises a CLI / request option.

    The embedded GGUF model spec is authoritative.  Older checkpoints without a
    spec keep the original IndexTTS2-compatible assumption for legacy jobs.
    """
    if request_options is not None:
        return name in set(request_options)
    return not family or family == "index_tts2"


@dataclass
class AudioModel:
    key: str
    name: str
    directory: str
    root: Path
    display_name: str = ""
    family: str = ""
    tasks: tuple[str, ...] = ()
    languages: tuple[str, ...] = ()
    request_options: tuple[str, ...] | None = None
    required_options: tuple[str, ...] = ()

    @property
    def path(self) -> Path:
        return self.root / self.directory

    @property
    def weights(self) -> list[Path]:
        return _gguf_files(self.path)

    @property
    def argument(self) -> Path:
        """Path passed to ``--model``.

        With one GGUF the directory is the documented form.  When several
        quantizations sit in the same folder, an explicit file is required or
        the CLI cannot know which one to load; prefer the recommended q8_0.
        """
        weights = self.weights
        if len(weights) > 1:
            return _preferred_weight(weights)
        return self.path

    @property
    def clone_supported(self) -> bool:
        # Old exports did not embed tasks; keep them selectable and let
        # audio.cpp decide.  A model that explicitly lists its tasks but omits
        # ``clone`` is a pure TTS/ASR checkpoint and must not appear in the
        # voice-cloning picker.
        return not self.tasks or "clone" in self.tasks

    def supports_request_option(self, name: str) -> bool:
        return clone_option_supported(self.family, self.request_options, name)

    def as_dict(self) -> dict[str, Any]:
        weights = self.weights
        return {
            "key": self.key,
            "name": self.name,
            "displayName": self.display_name or self.name,
            "directory": self.directory,
            "path": str(self.path),
            "installed": bool(weights),
            "files": [str(item) for item in weights],
            "family": self.family,
            "tasks": list(self.tasks),
            "languages": list(self.languages),
            "requestOptions": list(self.request_options) if self.request_options is not None else None,
            "supportsLanguage": self.supports_request_option("language"),
            "supportsSeed": self.supports_request_option("seed"),
            # Whether the checkpoint itself declares ``reference_text`` as
            # mandatory (for example F5-TTS).  Family metadata is authoritative;
            # older exports without an option list are treated as not required.
            "requiresReferenceText": "reference_text" in self.required_options,
            "cloneSupported": self.clone_supported,
        }


_GGUF_TARGET_KEYS = ("audiocpp.model_spec.family", "audiocpp.model_spec.json")
_GGUF_SCALAR_SIZES = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}


def _gguf_files(directory: Path) -> list[Path]:
    try:
        return sorted(
            (item for item in directory.iterdir() if item.is_file() and item.suffix.lower() == ".gguf"),
            key=lambda item: item.name.lower(),
        )
    except OSError:
        return []


def _preferred_weight(weights: list[Path]) -> Path:
    for token in ("q8_0", "f16", "orig"):
        preferred = next((item for item in weights if token in item.name.lower()), None)
        if preferred is not None:
            return preferred
    return weights[0]


def _gguf_read_string(handle: Any, *, limit: int) -> str:
    raw = handle.read(8)
    if len(raw) != 8:
        raise EOFError("GGUF 字符串长度不完整")
    (length,) = struct.unpack("<Q", raw)
    if length > limit:
        raise ValueError("GGUF 字符串过长")
    data = handle.read(length)
    if len(data) != length:
        raise EOFError("GGUF 字符串内容不完整")
    return data.decode("utf-8", errors="replace")


def _gguf_skip_value(handle: Any, value_type: int, *, limit: int) -> None:
    if value_type == 8:
        _gguf_read_string(handle, limit=limit)
        return
    if value_type == 9:
        raw = handle.read(12)
        if len(raw) != 12:
            raise EOFError("GGUF 数组头不完整")
        element_type, count = struct.unpack("<IQ", raw)
        if element_type == 8:
            # A tokenizer vocabulary array can have hundreds of thousands of
            # entries; scanning it would stall the model picker.  audio.cpp
            # writes its spec keys near the front of the header, so aborting
            # here still leaves the useful metadata available.
            if count > 8192:
                raise ValueError("GGUF 字符串数组过大")
            for _ in range(count):
                _gguf_read_string(handle, limit=limit)
            return
        size = _GGUF_SCALAR_SIZES.get(element_type)
        if size is None:
            raise ValueError("不支持的 GGUF 数组元素类型")
        handle.seek(size * count, 1)
        return
    size = _GGUF_SCALAR_SIZES.get(value_type)
    if size is None:
        raise ValueError("不支持的 GGUF 值类型")
    handle.seek(size, 1)


def _read_gguf_metadata(path: Path, *, max_entries: int = 128, max_string: int = 16 * 1024 * 1024) -> dict[str, str]:
    """Read only the handful of audio.cpp model-spec keys we care about.

    GGUF stores key/value metadata at the front of the file.  Reading the whole
    multi-GB checkpoint just to identify the family would be wasteful, so this
    walks the header and stops as soon as both spec keys are found.
    """
    found: dict[str, str] = {}
    try:
        with Path(path).open("rb") as handle:
            if handle.read(4) != b"GGUF":
                return found
            header = handle.read(20)
            if len(header) != 20:
                return found
            version, _tensor_count, kv_count = struct.unpack("<IQQ", header)
            if version not in (2, 3):
                return found
            for _ in range(min(kv_count, max_entries)):
                key = _gguf_read_string(handle, limit=max_string)
                raw = handle.read(4)
                if len(raw) != 4:
                    break
                (value_type,) = struct.unpack("<I", raw)
                if value_type == 8:
                    value = _gguf_read_string(handle, limit=max_string)
                    if key in _GGUF_TARGET_KEYS:
                        found[key] = value
                else:
                    _gguf_skip_value(handle, value_type, limit=max_string)
                if all(item in found for item in _GGUF_TARGET_KEYS):
                    break
    except (OSError, ValueError, EOFError, struct.error):
        pass
    return found


@dataclass(frozen=True)
class GgufTtsInfo:
    family: str = ""
    display_name: str = ""
    tasks: tuple[str, ...] = ()
    languages: tuple[str, ...] = ()
    # ``None`` means the checkpoint did not describe its request options;
    # an empty tuple means it explicitly supports none of them.
    request_options: tuple[str, ...] | None = None
    # Request options a family marks ``required`` in its embedded spec.
    required_options: tuple[str, ...] = ()


def _gguf_string_list(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(
        text
        for text in (str(item).strip().lower() for item in value if isinstance(item, str))
        if text
    )


def _gguf_request_options(spec: dict[str, Any]) -> tuple[str, ...] | None:
    options = spec.get("options")
    if not isinstance(options, dict):
        return None
    request = options.get("request")
    if not isinstance(request, list):
        return None
    names: list[str] = []
    for item in request:
        if isinstance(item, dict):
            name = item.get("name")
            if isinstance(name, str) and name.strip():
                names.append(name.strip())
    return tuple(names)


def _gguf_required_options(spec: dict[str, Any]) -> tuple[str, ...]:
    options = spec.get("options")
    if not isinstance(options, dict):
        return ()
    request = options.get("request")
    if not isinstance(request, list):
        return ()
    names: list[str] = []
    for item in request:
        if not isinstance(item, dict) or item.get("required") is not True:
            continue
        name = item.get("name")
        if isinstance(name, str) and name.strip():
            names.append(name.strip())
    return tuple(names)


@lru_cache(maxsize=128)
def _cached_gguf_tts_info(path: str, mtime_ns: int, size: int) -> GgufTtsInfo:
    # ``mtime_ns`` / ``size`` are cache-key components only.
    del mtime_ns, size
    values = _read_gguf_metadata(Path(path))
    spec: dict[str, Any] = {}
    raw_spec = values.get("audiocpp.model_spec.json")
    if raw_spec:
        try:
            parsed = json.loads(raw_spec)
        except (TypeError, json.JSONDecodeError):
            parsed = None
        if isinstance(parsed, dict):
            spec = parsed
    family = str(values.get("audiocpp.model_spec.family") or spec.get("family") or "").strip()
    display_name = str(spec.get("display_name") or "").strip()
    return GgufTtsInfo(
        family=family,
        display_name=display_name,
        tasks=_gguf_string_list(spec.get("tasks")),
        languages=_gguf_string_list(spec.get("languages")),
        request_options=_gguf_request_options(spec),
        required_options=_gguf_required_options(spec),
    )


def gguf_tts_info(path: Path) -> GgufTtsInfo:
    """Family / tasks / languages embedded by audio.cpp in a TTS checkpoint."""
    try:
        stat = Path(path).stat()
    except OSError:
        return GgufTtsInfo()
    return _cached_gguf_tts_info(str(Path(path)), stat.st_mtime_ns, stat.st_size)


def audio_models_root(models_root: Path) -> Path:
    return Path(models_root) / AUDIO_MODEL_DIR


def clone_models_root(models_root: Path) -> Path:
    return audio_models_root(models_root) / TTS_MODEL_DIR


def discover_clone_models(models_root: Path) -> list[AudioModel]:
    """All clone-capable TTS checkpoints under ``audio_models/tts``.

    Each immediate subdirectory is one model.  The family and task list come
    from the GGUF header written by audio.cpp, so variants such as
    IndexTTS2.5 and CosyVoice3 can be offered side by side without a hard-coded
    folder table.  Directories without weights are ignored; an empty result is
    reported as a missing model with the role path in its detail.
    """
    root = clone_models_root(models_root)
    try:
        candidates = sorted(
            (item for item in root.iterdir() if item.is_dir() and not item.name.startswith(".")),
            key=lambda item: item.name.lower(),
        )
    except OSError:
        return []
    models: list[AudioModel] = []
    for directory in candidates:
        weights = _gguf_files(directory)
        if not weights:
            continue
        info = gguf_tts_info(_preferred_weight(weights))
        model = AudioModel(
            key="clone",
            name=directory.name,
            directory=directory.name,
            root=root,
            display_name=info.display_name or directory.name,
            family=info.family,
            tasks=info.tasks,
            languages=info.languages,
            request_options=info.request_options,
            required_options=info.required_options,
        )
        if not model.clone_supported:
            continue
        models.append(model)
    return models


def _default_clone_model(models: list[AudioModel]) -> AudioModel | None:
    preferred = next(
        (item for item in models if item.directory.casefold() == DEFAULT_CLONE_MODEL_DIR.casefold()),
        None,
    )
    return preferred or (models[0] if models else None)


def resolve_clone_model(models_root: Path, directory: str = "") -> AudioModel:
    models = discover_clone_models(models_root)
    wanted = str(directory or "").strip()
    if wanted:
        # Only a bare directory name is accepted: the API must not become a way
        # to point audio.cpp at an arbitrary folder outside audio_models/tts.
        if wanted in {".", ".."} or any(sep in wanted for sep in ("/", "\\")) or Path(wanted).name != wanted:
            raise AudioError("音色克隆模型名称无效", "AUDIO_MODEL_UNKNOWN", wanted)
        match = next((item for item in models if item.directory.casefold() == wanted.casefold()), None)
        if match is not None:
            return match
        target = clone_models_root(models_root) / wanted
        if target.is_dir():
            raise AudioError(
                f"音色克隆模型目录中没有 GGUF 权重：{wanted}",
                "AUDIO_MODEL_MISSING",
                f"请把 .gguf 权重放到 {target}",
            )
        raise AudioError(
            f"未知的音色克隆模型：{wanted}",
            "AUDIO_MODEL_UNKNOWN",
            f"可选模型位于 {clone_models_root(models_root)}",
        )
    default = _default_clone_model(models)
    if default is not None:
        return default
    raise AudioError(
        "未检测到音色克隆模型",
        "AUDIO_MODEL_MISSING",
        f"请把 TTS 模型目录放到 {clone_models_root(models_root)}（每个模型一个子目录，内含 .gguf 权重）",
    )


def resolve_models(models_root: Path) -> dict[str, AudioModel]:
    root = audio_models_root(models_root)
    clones = discover_clone_models(models_root)
    default = _default_clone_model(clones) or AudioModel(
        "clone", DEFAULT_CLONE_MODEL_DIR, DEFAULT_CLONE_MODEL_DIR, clone_models_root(models_root)
    )
    return {
        "asr": AudioModel("asr", "Qwen3-ASR-1.7B-GGUF", ASR_MODEL_DIR, root),
        "aligner": AudioModel(
            "aligner", "Qwen3-ForcedAligner-0.6B-GGUF", ALIGNER_MODEL_DIR, root
        ),
        "clone": default,
    }


def models_public(models_root: Path) -> dict[str, Any]:
    root = audio_models_root(models_root)
    tts_root = clone_models_root(models_root)
    clones = discover_clone_models(models_root)
    default = _default_clone_model(clones) or AudioModel(
        "clone", DEFAULT_CLONE_MODEL_DIR, DEFAULT_CLONE_MODEL_DIR, tts_root
    )
    return {
        "root": str(root),
        "rootExists": root.is_dir(),
        "ttsRoot": str(tts_root),
        "ttsRootExists": tts_root.is_dir(),
        "asr": AudioModel("asr", "Qwen3-ASR-1.7B-GGUF", ASR_MODEL_DIR, root).as_dict(),
        "aligner": AudioModel(
            "aligner", "Qwen3-ForcedAligner-0.6B-GGUF", ALIGNER_MODEL_DIR, root
        ).as_dict(),
        "clone": default.as_dict(),
        "clones": [item.as_dict() for item in clones],
    }


def require_model(models: dict[str, AudioModel], key: str) -> AudioModel:
    model = models.get(key)
    if model is None:
        raise AudioError(f"未知音频模型：{key}", "AUDIO_MODEL_UNKNOWN")
    if not model.weights:
        raise AudioError(
            f"缺少音频模型：{model.name}",
            "AUDIO_MODEL_MISSING",
            f"请把模型放到 {model.path}",
        )
    return model


def validate_source(path: str | Path, *, label: str = "音频/视频") -> Path:
    target = Path(str(path or "").strip())
    if not str(target) or not target.is_file():
        raise AudioError(f"{label}文件不存在", "AUDIO_SOURCE_MISSING", str(target))
    if target.suffix.lower() not in ASR_SOURCE_EXTS:
        raise AudioError(
            f"不支持的{label}格式：{target.suffix or '无扩展名'}",
            "AUDIO_SOURCE_UNSUPPORTED",
            "支持 wav/mp3/flac/m4a/aac/ogg/opus 以及 mp4/mov/mkv/webm 等常见视频格式",
        )
    return target


def validate_reference(path: str | Path) -> Path:
    target = Path(str(path or "").strip())
    if not str(target) or not target.is_file():
        raise AudioError("参考音色文件不存在", "AUDIO_REFERENCE_MISSING", str(target))
    if target.suffix.lower() not in AUDIO_EXTS:
        raise AudioError(
            "参考音色必须是音频文件",
            "AUDIO_REFERENCE_UNSUPPORTED",
            f"支持 {', '.join(sorted(AUDIO_EXTS))}",
        )
    return target


def validate_clone_text(text: str) -> str:
    value = str(text or "").strip()
    if not value:
        raise AudioError("目标文本不能为空", "AUDIO_TEXT_EMPTY")
    if len(value) > MAX_CLONE_TEXT:
        raise AudioError(
            f"目标文本不能超过 {MAX_CLONE_TEXT} 字",
            "AUDIO_TEXT_TOO_LONG",
            f"当前 {len(value)} 字",
        )
    return value


def validate_reference_text(text: str) -> str:
    """Optional transcript of the reference recording.

    Some clone families (F5-TTS, Qwen3 TTS, CosyVoice3) use it to align the
    prompt audio with its words.  Others ignore it, so an empty value is valid.
    """
    value = str(text or "").strip()
    if len(value) > MAX_REFERENCE_TEXT:
        raise AudioError(
            f"参考内容不能超过 {MAX_REFERENCE_TEXT} 字",
            "AUDIO_REFERENCE_TEXT_TOO_LONG",
            f"当前 {len(value)} 字",
        )
    return value


def normalize_language(value: str, *, allowed: set[str]) -> str:
    text = str(value or "auto").strip().lower()
    if text not in allowed:
        raise AudioError(f"不支持的语言：{value}", "AUDIO_LANGUAGE_UNSUPPORTED")
    return text


def build_asr_argv(
    *,
    exe: Path,
    model_dir: Path,
    aligner_dir: Path | None,
    audio_path: Path,
    text_out: Path,
    words_out: Path | None,
    language: str,
    backend: str,
    use_vad: bool = False,
) -> list[str]:
    # The dependency snapshot reports display labels ("CUDA"/"CPU"); the CLI
    # only accepts its lowercase backend ids.
    backend = str(backend or "cpu").strip().lower()
    argv = [
        str(exe),
        "--task",
        "asr",
        "--family",
        "qwen3_asr",
        "--model",
        str(model_dir),
        "--backend",
        backend,
        "--audio",
        str(audio_path),
        "--text",
        "",
        "--text-out",
        str(text_out),
    ]
    if language and language != "auto":
        argv.extend(["--language", language])
    if words_out is not None:
        if aligner_dir is None:
            raise AudioError(
                "SRT 输出需要 Qwen3 ForcedAligner 模型",
                "AUDIO_ALIGNER_MISSING",
            )
        argv.extend(
            [
                "--words-out",
                str(words_out),
                "--request-option",
                "return_timestamps=true",
                "--request-option",
                "clamp_timestamps_to_audio=true",
                "--session-option",
                f"qwen3_asr.forced_aligner_path={aligner_dir}",
            ]
        )
        if not use_vad:
            # Release packages do not always ship the optional Silero VAD
            # assets.  Fixed windows are less pretty than VAD boundaries but
            # are deterministic and keep timestamps available offline.
            argv.extend(
                [
                    "--request-option",
                    "audio_chunk_mode=fixed",
                    "--request-option",
                    "audio_chunk_duration_sec=15",
                ]
            )
    return argv


def build_clone_argv(
    *,
    exe: Path,
    model_dir: Path,
    reference_path: Path,
    text: str,
    out_path: Path,
    language: str,
    backend: str,
    family: str = "",
    seed: int | None = None,
    chunk_size: int = 150,
    request_options: Iterable[str] | None = None,
    reference_text: str = "",
    reference_duration_s: float | None = None,
) -> list[str]:
    # See build_asr_argv: accept the dependency's display label here too, so an
    # imported/retried job stored before the normalisation still runs.
    backend = str(backend or "cpu").strip().lower()
    argv = [str(exe), "--task", "clon"]
    if family:
        argv.extend(["--family", family])
    argv.extend(
        [
            "--model",
            str(model_dir),
            "--backend",
            backend,
            "--voice-ref",
            str(reference_path),
            "--text",
            text,
            "--out",
            str(out_path),
            "--out-format",
            "pcm16",
            "--text-chunk-size",
            str(max(40, int(chunk_size))),
            "--text-chunk-mode",
            "default",
        ]
    )
    # ``--reference-text`` is a general CLI input: families that do not use it
    # ignore it, while F5-TTS / Qwen3 TTS / CosyVoice3 use the transcript to
    # align the prompt recording with its words (see model_specs metadata).
    if reference_text:
        argv.extend(["--reference-text", reference_text])
    # ``interval_silence_ms`` is an IndexTTS-specific request option.  Other
    # families (CosyVoice3, …) reject unknown request options outright, so only
    # pass it when the model's embedded spec advertises it (or when the
    # checkpoint is too old to describe its options and IndexTTS is assumed).
    if clone_option_supported(family, request_options, "interval_silence_ms"):
        argv.extend(["--request-option", "interval_silence_ms=200"])
    if language and language != "auto" and clone_option_supported(family, request_options, "language"):
        argv.extend(["--language", language])
    if seed is not None and clone_option_supported(family, request_options, "seed"):
        argv.extend(["--seed", str(int(seed))])
    if family.casefold() == VOXCPM2_FAMILY:
        # Keep the session reservation large enough for the reference we are
        # about to encode.  The CLI validates that the value is a multiple of
        # the encoder stride, so only emit an aligned capacity.
        capacity = voxcpm2_encoder_capacity(reference_duration_s)
        argv.extend(
            ["--session-option", f"{VOXCPM2_CAPACITY_SESSION_KEY}={capacity}"]
        )
    return argv


def voxcpm2_encoder_capacity(duration_s: float | None) -> int:
    """Reserve enough AudioVAE encoder samples for a VoxCPM2 reference.

    The encoder works at 16 kHz and requires an encoder-stride multiple.  Add
    one second of headroom for patch padding / resampling tails.  When the
    duration cannot be probed, use 32 seconds instead of audio.cpp's 15-second
    default so a typical reference does not fail inside the model.
    """
    if duration_s is None or not math.isfinite(duration_s) or duration_s <= 0:
        return VOXCPM2_FALLBACK_CAPACITY
    samples = math.ceil((duration_s + 1.0) * VOXCPM2_REFERENCE_RATE)
    capacity = math.ceil(samples / VOXCPM2_CAPACITY_STRIDE) * VOXCPM2_CAPACITY_STRIDE
    return max(VOXCPM2_DEFAULT_CAPACITY, capacity)


def extract_audio(ffmpeg: str | Path, source: Path, destination: Path, *, timeout: float = 600.0) -> None:
    """Decode any audio/video source to 16 kHz mono PCM WAV for audio.cpp."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    code, output = run_capture(
        [
            str(ffmpeg),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(source),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            str(destination),
        ],
        timeout=timeout,
    )
    if code != 0 or not destination.is_file() or destination.stat().st_size == 0:
        raise AudioError(
            "提取音频失败",
            "AUDIO_EXTRACT_FAILED",
            (output or "").strip()[-600:] or f"ffmpeg 返回 {code}",
        )


def source_has_audio(ffprobe: str | None, source: Path) -> bool:
    if not ffprobe:
        return True
    info = probe_video(source, ffprobe=ffprobe)
    if not info:
        return True
    return bool(info.get("hasAudio", False))


def source_duration(ffprobe: str | None, source: Path) -> float | None:
    """Best-effort duration in seconds for a reference recording."""
    if not ffprobe:
        return None
    info = probe_video(source, ffprobe=ffprobe)
    value = info.get("durationS")
    if isinstance(value, (int, float)) and math.isfinite(value) and value > 0:
        return float(value)
    return None


def _clean_token(text: str) -> str:
    value = str(text or "")
    value = re.sub(r"<\|[^|>]*\|>", "", value)
    value = re.sub(r"^\s*language\s+[^<\r\n]*<asr_text>", "", value, flags=re.I)
    return value.strip()


def sanitize_asr_text(text: str) -> str:
    value = _clean_token(text)
    # Some Qwen checkpoints emit a leading ``language Chinese`` line; the CLI
    # normally strips it, but a small post-pass keeps the UI clean on every
    # model build.
    value = re.sub(r"^\s*language\s+[A-Za-z ]+\s*\n", "", value, flags=re.I)
    return value.strip()


@dataclass
class Word:
    text: str
    start: float
    end: float


def _num(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def parse_words(data: Any) -> list[Word]:
    """Read word timestamps from the JSON emitted by ``--words-out``.

    audio.cpp has used both sample offsets (``start_sample``) and seconds
    (``start``) across model families.  Accept both, plus a top-level
    ``sample_rate``; this keeps the SRT converter independent of one build.
    """
    if isinstance(data, str):
        data = json.loads(data)
    sample_rate = 16000.0
    rows: Any = data
    if isinstance(data, dict):
        # audio.cpp's own writer emits ``word_timestamps``; older paths and the
        # HTTP details endpoint use ``words``.  Offline CLI output may wrap the
        # payload in a single ``sequence_steps`` element.
        sample_rate = _num(data.get("sample_rate")) or 16000.0
        if isinstance(data.get("sequence_steps"), list) and data["sequence_steps"]:
            step = data["sequence_steps"][0]
            if isinstance(step, dict) and "sample_rate" not in step and "sample_rate" in data:
                step = {**step, "sample_rate": data["sample_rate"]}
            return parse_words(step)
        rows = data.get("word_timestamps")
        if rows is None:
            rows = data.get("words")
        if rows is None:
            rows = data.get("items") or []
    if not isinstance(rows, list):
        return []
    words: list[Word] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        text = _clean_token(str(row.get("text") or row.get("word") or row.get("token") or ""))
        if not text:
            continue
        start = _num(row.get("start_sample"))
        end = _num(row.get("end_sample"))
        if start is not None and end is not None:
            start /= sample_rate
            end /= sample_rate
        else:
            start = _num(row.get("start"))
            end = _num(row.get("end"))
            if start is None or end is None:
                start = _num(row.get("start_time"))
                end = _num(row.get("end_time"))
            if start is None or end is None:
                start = _num(row.get("start_sec"))
                end = _num(row.get("end_sec"))
        if start is None or end is None:
            continue
        if end < start:
            start, end = end, start
        words.append(Word(text=text, start=max(0.0, start), end=max(0.0, end)))
    words.sort(key=lambda item: (item.start, item.end))
    return words


_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")
_PUNCT_RE = re.compile(r"^[，。！？；：、,.!?;:]+$")


def _needs_space(previous: str, current: str) -> bool:
    if not previous or not current:
        return False
    if _CJK_RE.search(previous[-1]) or _CJK_RE.search(current[0]):
        return False
    if _PUNCT_RE.match(current):
        return False
    return True


def join_words(words: Iterable[Word]) -> str:
    result = ""
    for word in words:
        text = word.text.strip()
        if not text:
            continue
        if _needs_space(result, text):
            result += " "
        result += text
    return result


def _timestamp(seconds: float) -> str:
    milliseconds = max(0, int(round(seconds * 1000)))
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def _wrap_cue(text: str, width: int = 42) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return ""
    lines: list[str] = []
    current = ""
    for char in text:
        if char == " " and not current:
            continue
        current += char
        if len(current) >= width:
            lines.append(current.strip())
            current = ""
    if current.strip():
        lines.append(current.strip())
    if not lines:
        return ""
    return "\n".join(lines[:2]) if len(lines) > 2 else "\n".join(lines)


def build_srt(words: Iterable[Word], *, max_duration: float = 6.0, max_chars: int = 84) -> str:
    """Group word timestamps into readable SRT cues.

    Boundaries follow sentence punctuation and pauses.  The grouping is
    intentionally local to the app: CLI word JSON is a low-level artifact and
    should not be mistaken for subtitle layout.
    """
    items = [word for word in words if word.text.strip()]
    if not items:
        return ""
    cues: list[list[Word]] = []
    current: list[Word] = []
    for word in items:
        if not current:
            current = [word]
            continue
        previous = current[-1]
        gap = word.start - previous.end
        current_text = join_words([*current, word])
        sentence_end = bool(re.search(r"[。！？!?\.;；]$", previous.text.strip()))
        if gap > 0.8 or sentence_end or (word.end - current[0].start) > max_duration or len(current_text) > max_chars:
            cues.append(current)
            current = [word]
        else:
            current.append(word)
    if current:
        cues.append(current)

    blocks: list[str] = []
    for index, cue in enumerate(cues, start=1):
        start = max(0.0, cue[0].start)
        end = max(start + 0.2, cue[-1].end)
        text = _wrap_cue(join_words(cue))
        if not text:
            continue
        blocks.append(f"{index}\n{_timestamp(start)} --> {_timestamp(end)}\n{text}\n")
    return "\n".join(blocks)


def srt_from_words_file(path: Path) -> str:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AudioError("无法读取词级时间戳", "AUDIO_WORDS_INVALID", str(exc)) from exc
    words = parse_words(data)
    if not words:
        raise AudioError("词级时间戳为空，无法生成 SRT", "AUDIO_WORDS_EMPTY")
    return build_srt(words)


def write_srt(path: Path, srt: str) -> None:
    # Windows subtitle players commonly expect a BOM and CRLF.
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(srt, encoding="utf-8-sig", newline="\r\n")
