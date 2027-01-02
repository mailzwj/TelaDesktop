"""ffmpeg/ffprobe helpers for the MV workbench.

All commands are argv lists (never a shell string) and go through
``util.run_capture`` so no console window flashes on Windows.  Failures are
mapped to :class:`app.mv.MvError` codes that the API can render as a normal
error envelope.
"""

from __future__ import annotations

import json
import logging
import math
import shutil
from pathlib import Path
from typing import Iterable

from .mv import MvError
from .util import run_capture

log = logging.getLogger(__name__)

FFMPEG_TIMEOUT_S = 300.0
FFPROBE_TIMEOUT_S = 30.0


def _require_executable(executable: str | Path, code: str) -> str:
    text = str(executable or "").strip()
    if not text:
        raise MvError("未找到 ffmpeg，请先在设置中安装或指定路径", code)
    candidate = Path(text)
    if candidate.is_file():
        return str(candidate)
    found = shutil.which(text)
    if found:
        return found
    raise MvError("未找到 ffmpeg，请先在设置中安装或指定路径", code)


def _run(executable: str | Path, argv: list[str], *, timeout: float) -> str:
    path = _require_executable(executable, "MV_FFMPEG_MISSING")
    code, output = run_capture([path, *argv], timeout=timeout)
    if code == 0:
        return output
    if code == 127:
        raise MvError("未找到 ffmpeg，请先在设置中安装或指定路径", "MV_FFMPEG_MISSING")
    if code == 124:
        raise MvError("ffmpeg 处理超时", "MV_FFMPEG_TIMEOUT", (output or "")[-800:])
    raise MvError("ffmpeg 处理失败", "MV_FFMPEG_FAILED", (output or "")[-800:])


def probe_duration(ffprobe: str | Path, path: str | Path) -> float | None:
    """Best-effort media duration in seconds; ``None`` means unknown."""
    target = Path(path)
    if not target.is_file():
        return None
    executable = _require_executable(ffprobe, "MV_FFPROBE_MISSING")
    code, output = run_capture(
        [
            executable,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(target),
        ],
        timeout=FFPROBE_TIMEOUT_S,
    )
    if code != 0:
        return None
    try:
        data = json.loads(output)
        duration = (data.get("format") or {}).get("duration")
        number = float(duration)
    except (TypeError, ValueError, json.JSONDecodeError):
        return None
    if not math.isfinite(number) or number <= 0:
        return None
    return round(number, 3)


def slice_audio(
    ffmpeg: str | Path,
    source: str | Path,
    start_ms: int,
    end_ms: int,
    output: str | Path,
    *,
    sample_rate: int = 48_000,
) -> Path:
    """Cut ``[start_ms, end_ms)`` to a 48 kHz stereo PCM WAV.

    ``-ss`` intentionally follows ``-i``: decoding from the start makes the cut
    sample-accurate (important because shot boundaries are lyric timestamps, not
    frame boundaries).  A four-minute song decodes in well under a second.
    """
    start = max(0, int(start_ms))
    end = max(start + 1, int(end_ms))
    duration = (end - start) / 1000.0
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    _run(
        ffmpeg,
        [
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(source),
            "-ss",
            f"{start / 1000.0:.3f}",
            "-t",
            f"{duration:.3f}",
            "-vn",
            "-ac",
            "2",
            "-ar",
            str(int(sample_rate)),
            "-c:a",
            "pcm_s16le",
            str(target),
        ],
        timeout=max(60.0, FFMPEG_TIMEOUT_S),
    )
    if not target.is_file() or target.stat().st_size <= 44:
        raise MvError("音频切片失败：输出为空", "MV_FFMPEG_FAILED", str(target))
    return target


def trim_shot(
    ffmpeg: str | Path,
    raw_video: str | Path,
    audio_segment: str | Path | None,
    output: str | Path,
    *,
    keep_frames: int,
) -> Path:
    """Keep exactly the first ``keep_frames`` frames.

    With ``audio_segment`` (MV) the separate slice is muxed and padded with up to
    one frame of silence.  Without it (director) the engine's own sound layer
    stays attached, the optional audio map degrades to video-only when absent,
    and no second input or ``-af apad`` is added.
    """
    frames = int(keep_frames)
    if frames <= 0:
        raise MvError("分镜保留帧数不合法", "MV_SHOT_FRAMES_INVALID")
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    duration = frames / 24.0
    argv = [
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(raw_video),
    ]
    if audio_segment is not None:
        argv += [
            "-i",
            str(audio_segment),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-frames:v",
            str(frames),
            "-af",
            "apad",
        ]
    else:
        argv += [
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-frames:v",
            str(frames),
        ]
    argv += [
        "-t",
        f"{duration:.6f}",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "16",
        "-pix_fmt",
        "yuv420p",
        "-r",
        "24",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-movflags",
        "+faststart",
        str(target),
    ]
    _run(ffmpeg, argv, timeout=max(120.0, FFMPEG_TIMEOUT_S))
    if not target.is_file():
        raise MvError("分镜截取失败：输出不存在", "MV_FFMPEG_FAILED", str(target))
    return target


def write_concat_list(paths: Iterable[str | Path], list_path: str | Path) -> Path:
    """Write an ffconcat list, escaping single quotes and using POSIX slashes."""
    target = Path(list_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = ["ffconcat version 1.0"]
    for item in paths:
        text = Path(item).resolve().as_posix()
        escaped = text.replace("'", "'\\''")
        lines.append(f"file '{escaped}'")
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


def concat_shots(
    ffmpeg: str | Path,
    shot_paths: list[str | Path],
    output: str | Path,
    *,
    keep_audio: bool = False,
    durations: list[float] | None = None,
    overlaps: list[int] | None = None,
) -> Path:
    """Concatenate shots, re-encoding video to guarantee identical parameters.

    ``durations`` / ``overlaps`` describe automatic cross-dissolves: every shot
    carries an extra tail of ``overlaps[i]`` frames, and the concatenator blends
    that tail into the next shot, cutting at the shot's nominal end so the lyric
    timeline never moves.  Without them (or when the filter chain fails) the
    result is a plain hard-cut concat.
    """
    if not shot_paths:
        raise MvError("没有可拼接的分镜", "MV_MERGE_NO_SHOTS")
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    if (
        not keep_audio
        and durations
        and overlaps
        and len(durations) == len(shot_paths)
        and len(overlaps) == len(shot_paths) - 1
        and any(int(item or 0) > 0 for item in overlaps)
    ):
        try:
            return _concat_xfade(
                ffmpeg,
                [Path(item) for item in shot_paths],
                target,
                durations=[float(item or 0.0) for item in durations],
                overlaps=[int(item or 0) for item in overlaps],
            )
        except MvError:
            log.warning(
                "cross-dissolve concat failed, falling back to hard cuts",
                exc_info=True,
            )
    return _concat_hard(ffmpeg, shot_paths, target, keep_audio=keep_audio)


def _concat_hard(
    ffmpeg: str | Path,
    shot_paths: list[str | Path],
    target: Path,
    *,
    keep_audio: bool = False,
) -> Path:
    list_path = target.parent / "concat.txt"
    write_concat_list(shot_paths, list_path)
    argv = [
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(list_path),
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "16",
        "-pix_fmt",
        "yuv420p",
        "-r",
        "24",
    ]
    if not keep_audio:
        argv.append("-an")
    else:
        argv += ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]
    argv += ["-movflags", "+faststart", str(target)]
    _run(ffmpeg, argv, timeout=max(180.0, FFMPEG_TIMEOUT_S + 30.0 * len(shot_paths)))
    if not target.is_file():
        raise MvError("分镜拼接失败：输出不存在", "MV_FFMPEG_FAILED", str(target))
    return target


def build_xfade_graph(
    count: int,
    durations: list[float],
    overlaps: list[int],
) -> str:
    """Build the ``xfade``/``concat`` filter graph for automatic dissolves.

    Every shot is normalised first; each cut either cross-dissolves (when the
    outgoing shot has a tail) or plainly concatenates.  ``offset`` is the shot's
    nominal end on the running timeline, so no shot's content shifts in time.
    """
    if count < 2:
        raise MvError("分镜不足两镜，无法建立叠化链", "MV_MERGE_NO_SHOTS")
    parts = [
        f"[{index}:v]fps=24,format=yuv420p,setsar=1[v{index}]" for index in range(count)
    ]
    current = "v0"
    for index in range(1, count):
        overlap = int(overlaps[index - 1] or 0)
        label = f"x{index}"
        if overlap > 0:
            offset = sum(durations[:index])
            parts.append(
                f"[{current}][v{index}]xfade=transition=fade:"
                f"duration={overlap / 24.0:.6f}:offset={offset:.6f}[{label}]"
            )
        else:
            parts.append(f"[{current}][v{index}]concat=n=2:v=1:a=0[{label}]")
        current = label
    return ";".join(parts) + f";[{current}]null[out]"


def _concat_xfade(
    ffmpeg: str | Path,
    shot_paths: list[Path],
    target: Path,
    *,
    durations: list[float],
    overlaps: list[int],
) -> Path:
    graph = build_xfade_graph(len(shot_paths), durations, overlaps)
    argv = ["-y", "-hide_banner", "-loglevel", "error"]
    for path in shot_paths:
        argv += ["-i", str(path)]
    argv += [
        "-filter_complex",
        graph,
        "-map",
        "[out]",
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "16",
        "-pix_fmt",
        "yuv420p",
        "-r",
        "24",
        "-movflags",
        "+faststart",
        str(target),
    ]
    _run(ffmpeg, argv, timeout=max(240.0, FFMPEG_TIMEOUT_S + 40.0 * len(shot_paths)))
    if not target.is_file():
        raise MvError("分镜叠化拼接失败：输出不存在", "MV_FFMPEG_FAILED", str(target))
    return target


def mux_full_audio(
    ffmpeg: str | Path,
    video: str | Path,
    song: str | Path,
    output: str | Path,
) -> Path:
    """Replace the concatenated video's audio with the full song (shorter wins)."""
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    _run(
        ffmpeg,
        [
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(video),
            "-i",
            str(song),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-shortest",
            "-movflags",
            "+faststart",
            str(target),
        ],
        timeout=max(180.0, FFMPEG_TIMEOUT_S),
    )
    if not target.is_file():
        raise MvError("成片音轨替换失败：输出不存在", "MV_FFMPEG_FAILED", str(target))
    return target
