"""ASCII stand-ins for the paths tela hands to ``ffprobe`` / ``ffmpeg``.

The engine's own file I/O is wide-char safe — ``--prompt @<中文路径>.txt``,
``--checkpoint`` and plain image decoding all work with Chinese paths (verified
against tela 0.5.18). What is *not* safe is anything the engine forwards to a
child process: reference media is probed with ``ffprobe`` and the render is
encoded by ``ffmpeg``, and those arguments are converted to the ANSI code page
on the way out. Any character outside ASCII is therefore lost::

    tela: media: ffprobe failed (status 1)
    tela: ffmpeg: WriteFile failed (win32 error 109)

A second, less obvious instance of the same bug lives in the output directory.
When the requested ``-o`` target already exists the engine does not overwrite
it: it *enumerates the directory* to pick ``name_00001.mp4``, and converts every
entry name to the ANSI code page while doing so. One name the code page cannot
represent aborts the whole render before any frame is drawn::

    tela: No mapping for the Unicode character exists in the target
          multi-byte code page.

Which names are "unrepresentable" is code-page dependent and *not* the same as
"non-ASCII": on a CP936 machine Chinese maps fine, while an emoji, ``U+FFFD``
or a rare CJK extension-B character does not. Measured against tela 0.5.18::

    target missing                     -> no failure (no enumeration happens)
    target exists, all names mappable  -> no failure
    target exists, one name unmappable -> 1113 / ERROR_NO_UNICODE_TRANSLATION

``plan()`` closes both gaps without touching the engine: media inputs are
hard-linked (same volume, free) or copied into a per-job workspace whose
absolute path is pure ASCII, the render is pointed at an ASCII ``-o`` target,
and ``finalize()`` moves the finished file to the name and directory the user
actually asked for.

ASCII paths never build a workspace, so the common case keeps the exact argv it
always had. The one exception is the enumeration trap above: an ASCII target can
still need isolation when its directory holds an unmappable sibling name, which
``output_needs_isolation()`` detects up front.
"""

from __future__ import annotations

import copy
import logging
import os
import shutil
import time
from pathlib import Path
from typing import Any, Callable, Iterable

from .media import MEDIA_EXTS

log = logging.getLogger(__name__)

WORKSPACE_DIR = "alias"
# A job can sit in the queue for a long while, so nothing here is pruned by age
# alone — only entries whose job record is gone (or whose job never made it to
# the index) are treated as crash leftovers.
PRUNE_MIN_AGE_S = 3600.0
_MAX_SUFFIX = 12


class AliasError(RuntimeError):
    """A non-ASCII path could not be mapped onto an ASCII stand-in."""


def is_ascii(text: str) -> bool:
    return all(ord(char) < 128 for char in str(text))


# ``WideCharToMultiByte`` substitutes ``?`` unless asked to fail, and only
# reports the offending character through ``lpUsedDefaultChar`` when
# ``WC_NO_BEST_FIT_CHARS`` is set. That combination is what distinguishes "the
# code page has no mapping" from "the code page maps it to something else".
_WC_NO_BEST_FIT_CHARS = 0x00000400
_ansi_cache: dict[str, bool] = {}
_ansi_probe: Callable[[str], bool] | None = None


def _ansi_probe_win32(text: str) -> bool:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    code_page = int(kernel32.GetACP())
    size = kernel32.WideCharToMultiByte(
        code_page, _WC_NO_BEST_FIT_CHARS, text, -1, None, 0, None, None
    )
    if not size:
        return False
    buffer = ctypes.create_string_buffer(size)
    substituted = wintypes.BOOL(False)
    written = kernel32.WideCharToMultiByte(
        code_page,
        _WC_NO_BEST_FIT_CHARS,
        text,
        -1,
        buffer,
        size,
        None,
        ctypes.byref(substituted),
    )
    return bool(written) and not substituted.value


def ansi_representable(text: str) -> bool:
    """True when the active ANSI code page can represent every character.

    This is deliberately *not* ``is_ascii()``. On a CP936 machine ``成片.mp4``
    maps fine (and must keep the fast path), while ``🦊.mp4`` and ``U+20000`` do
    not — those are the names that make the engine abort with 1113.
    """
    global _ansi_probe
    value = str(text)
    cached = _ansi_cache.get(value)
    if cached is not None:
        return cached
    if is_ascii(value):
        result = True
    else:
        if _ansi_probe is None:
            import sys

            _ansi_probe = _ansi_probe_win32 if sys.platform == "win32" else (lambda _t: False)
        try:
            result = bool(_ansi_probe(value))
        except Exception:  # pragma: no cover - ctypes is available on Windows
            result = False
    # The key set is "file names we have looked at", which is unbounded over a
    # long session; drop it wholesale rather than grow forever.
    if len(_ansi_cache) > 4096:
        _ansi_cache.clear()
    _ansi_cache[value] = result
    return result


def output_needs_isolation(destination: str | None) -> bool:
    """True when the destination directory is unsafe for a direct render.

    The engine only enumerates the output directory when the requested target
    is *already taken* — that is the auto-increment path that converts sibling
    names to ANSI (probed: a missing target never triggers it). We still test
    the whole directory rather than just the target, because a job can sit in
    the queue while an earlier one writes the very same filename; checking
    "target exists *now*" would leave that race wide open.
    """
    if not destination:
        return False
    try:
        parent = Path(destination).parent
        if not parent.is_dir():
            return False
        return any(not ansi_representable(entry.name) for entry in parent.iterdir())
    except OSError:
        # Unreadable directory: assume the worst rather than hand the engine a
        # listing it might choke on.
        return True


def engine_paths(spec: dict[str, Any]) -> list[str]:
    """Every spec path that reaches ffprobe / ffmpeg (or the encoder's output)."""
    paths: list[str] = []
    for ref in spec.get("refs") or []:
        if isinstance(ref, dict):
            paths.append(str(ref.get("path") or ""))
    paths.append(str(spec.get("firstFrame") or ""))
    paths.append(str(spec.get("lastFrame") or ""))
    audio = spec.get("audio") or {}
    if str(audio.get("mode") or "") == "file":
        paths.append(str(audio.get("path") or ""))
    # Canvas and mask are composited by the same encoder path as a render.
    inpaint = spec.get("inpaint") or {}
    paths.append(str(inpaint.get("canvas") or ""))
    paths.append(str(inpaint.get("mask") or ""))
    return [item for item in paths if item]


def needed(spec: dict[str, Any], destination: str | None) -> bool:
    if destination and not is_ascii(destination):
        return True
    # An all-ASCII spec still has to be diverted when the target name is taken
    # and a sibling name would break the engine's directory enumeration.
    if output_needs_isolation(destination):
        return True
    return any(not is_ascii(item) for item in engine_paths(spec))


# -- workspace -----------------------------------------------------------
def _writable(directory: Path) -> bool:
    probe = directory / f".probe-{os.getpid()}-{time.time_ns()}"
    try:
        probe.write_bytes(b"")
    except OSError:
        return False
    try:
        probe.unlink()
    except OSError:  # pragma: no cover - the probe file is ours
        pass
    return True


def default_candidates() -> list[Path]:
    """Places that are ASCII even when the user's profile name is not.

    ``%ProgramData%`` matters: a frozen build lives under
    ``%LOCALAPPDATA%\\TelaStudio`` and the model/output defaults under the user
    profile, so on a machine whose profile name is Chinese *every* app-owned
    path is non-ASCII. ``C:\\ProgramData`` is the only ASCII, machine-wide,
    standard-user-writable place left.
    """
    candidates: list[Path] = []
    try:
        from . import paths

        candidates.append(paths.data_root() / WORKSPACE_DIR)
        app_id = paths.APP_ID
    except Exception:  # pragma: no cover - import cycle guard
        app_id = "TelaStudio"
    for name in ("ProgramData", "PROGRAMDATA"):
        value = os.environ.get(name)
        if value:
            candidates.append(Path(value) / app_id / WORKSPACE_DIR)
            break
    for name in ("TEMP", "TMP"):
        value = os.environ.get(name)
        if value:
            candidates.append(Path(value) / f"{app_id}-{WORKSPACE_DIR}")
            break
    return candidates


def scratch_root(candidates: Iterable[Path] | None = None) -> Path | None:
    """First candidate that is both pure ASCII and actually writable."""
    for candidate in candidates if candidates is not None else default_candidates():
        try:
            if not is_ascii(str(candidate)):
                continue
            candidate.mkdir(parents=True, exist_ok=True)
        except OSError:
            continue
        if _writable(candidate):
            return candidate
    return None


class AliasPlan:
    """One job's ASCII workspace plus the spec rewritten to point into it."""

    def __init__(self, workspace: Path, destination: str | None) -> None:
        self.workspace = workspace
        self.spec: dict[str, Any] = {}
        self.output: str | None = None
        self._destination = destination
        self._output_aliased = False
        self._linked: dict[str, str] = {}
        self._count = 0
        self._warned_suffix = False

    # -- paths -----------------------------------------------------------
    def alias(self, source: str) -> str:
        """ASCII path for ``source``; keys off the original so repeats share."""
        if not source or is_ascii(source):
            return source
        known = self._linked.get(source)
        if known:
            return known
        src = Path(os.path.expandvars(os.path.expanduser(source)))
        if not src.is_file():
            raise AliasError(f"素材文件不存在或不可读：{source}")
        suffix = src.suffix
        if not is_ascii(suffix) or len(suffix) > _MAX_SUFFIX:
            if not self._warned_suffix:
                log.info("dropping non-ASCII extension of %s for the alias", source)
                self._warned_suffix = True
            suffix = ""
        self._count += 1
        target = self.workspace / f"in-{self._count}{suffix}"
        try:
            # Same volume: a hard link costs nothing and cannot go stale.
            os.link(src, target)
        except OSError:
            try:
                shutil.copyfile(src, target)
            except OSError as exc:
                raise AliasError(f"无法为 {source} 创建 ASCII 别名：{exc}") from exc
        self._linked[source] = str(target)
        return str(target)

    def alias_output(self, destination: str | None) -> str | None:
        if not destination:
            return None
        # An ASCII destination normally keeps the fast path, but when its name
        # is already taken next to an unmappable sibling the engine would
        # enumerate that directory and abort with 1113. Rendering into the
        # workspace sidesteps the enumeration entirely; ``finalize`` still
        # moves the result onto the user's real path afterwards.
        if is_ascii(destination) and not output_needs_isolation(destination):
            return destination
        suffix = Path(destination).suffix
        if not is_ascii(suffix) or len(suffix) > _MAX_SUFFIX:
            suffix = ".mp4"
        self._output_aliased = True
        return str(self.workspace / f"out{suffix}")

    @property
    def record(self) -> dict[str, Any] | None:
        """What the job snapshot needs to finalise and clean up later."""
        if not self._output_aliased and not self._linked:
            return None
        return {
            "root": str(self.workspace),
            "output": self.output if self._output_aliased else None,
            "destination": self._destination if self._output_aliased else None,
            "inputs": len(self._linked),
        }


def _discard(workspace: Path) -> None:
    try:
        shutil.rmtree(workspace, ignore_errors=True)
    except OSError:  # pragma: no cover - ignore_errors already swallows these
        pass


def _isolate_only(spec: dict[str, Any], destination: str | None) -> bool:
    """True when the only reason to build a workspace is output isolation.

    Every path in the spec is already ASCII, so falling back to a direct render
    merely restores the old behaviour instead of handing the engine a path it
    cannot read. That is *not* true for a non-ASCII input or destination, which
    has to fail loudly rather than silently produce the cryptic ffprobe error.
    """
    if destination and not is_ascii(destination):
        return False
    return all(is_ascii(item) for item in engine_paths(spec))


def plan(
    spec: dict[str, Any],
    *,
    job_id: str,
    destination: str | None,
    root: Path | None,
) -> AliasPlan | None:
    """Rewrite every encoder-facing path, or return ``None`` when all are ASCII."""
    if not needed(spec, destination):
        return None
    if root is None:
        if _isolate_only(spec, destination):
            # Nothing here is unmappable; only a sibling name in the output
            # directory is. Without a scratch root we cannot dodge the
            # enumeration, but the render still succeeds unless that target is
            # already taken — better than refusing a job that used to work.
            log.warning(
                "no ASCII scratch root available; rendering straight to %s "
                "and hoping its name is not taken",
                destination,
            )
            return None
        raise AliasError(
            "找不到可写的纯 ASCII 临时目录，中文素材路径无法兼容。"
            "请把数据目录或设置里的输出目录改到纯英文路径后重试。"
        )
    workspace = Path(root) / str(job_id)
    try:
        workspace.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise AliasError(f"无法创建临时目录 {workspace}：{exc}") from exc

    alias = AliasPlan(workspace, destination)
    try:
        rewritten = copy.deepcopy(spec)
        for ref in rewritten.get("refs") or []:
            if isinstance(ref, dict) and ref.get("path"):
                ref["path"] = alias.alias(str(ref["path"]))
        for key in ("firstFrame", "lastFrame"):
            if rewritten.get(key):
                rewritten[key] = alias.alias(str(rewritten[key]))
        audio = rewritten.get("audio") or {}
        if str(audio.get("mode") or "") == "file" and audio.get("path"):
            audio["path"] = alias.alias(str(audio["path"]))
        inpaint = rewritten.get("inpaint") or {}
        for key in ("canvas", "mask"):
            if inpaint.get(key):
                inpaint[key] = alias.alias(str(inpaint[key]))
        alias.spec = rewritten
        alias.output = alias.alias_output(destination)
    except AliasError:
        _discard(workspace)
        raise
    except Exception as exc:  # pragma: no cover - defensive
        _discard(workspace)
        raise AliasError(f"无法准备 ASCII 别名：{exc}") from exc
    return alias


# -- lifecycle -----------------------------------------------------------
def _move(source: Path, target: Path) -> None:
    try:
        os.replace(source, target)
    except OSError:
        # Different volumes: ``os.replace`` cannot cross them.
        shutil.copy2(source, target)
        source.unlink()


def finalize(record: dict[str, Any] | None) -> tuple[Path | None, Path | None]:
    """Move the aliased render to the user's destination.

    Returns ``(final, leftover)``: the finished file in its real home, or the
    file still inside the workspace when the move failed (the caller must then
    report it and keep the workspace).
    """
    if not record:
        return None, None
    destination = str(record.get("destination") or "")
    workspace = Path(str(record.get("root") or ""))
    if not destination or not workspace.is_dir():
        return None, None

    expected = Path(str(record.get("output") or ""))
    produced: list[Path] = []
    if expected.is_file():
        produced.append(expected)
    else:
        produced = [
            item
            for item in workspace.iterdir()
            if item.is_file() and item.suffix.lower() in MEDIA_EXTS
        ]
    if not produced:
        return None, None
    produced.sort(key=lambda item: _size(item), reverse=True)

    target = Path(destination)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        log.warning("cannot create output directory %s: %s", target.parent, exc)
        return None, produced[0]
    try:
        _move(produced[0], target)
    except OSError as exc:
        log.warning("cannot move %s to %s: %s", produced[0], target, exc)
        return None, produced[0]
    # More than one artefact only happens for engines that write a sequence;
    # keeping the siblings next to the primary is better than deleting them.
    for index, extra in enumerate(produced[1:], start=2):
        try:
            _move(extra, target.with_name(f"{target.stem}-{index}{extra.suffix}"))
        except OSError:  # pragma: no cover - best effort
            log.debug("could not keep extra artefact %s", extra, exc_info=True)
    return target, None


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def cleanup(record: dict[str, Any] | None, job_id: str) -> None:
    if not record:
        return
    workspace = Path(str(record.get("root") or ""))
    # Only ever remove our own ``<scratch>/<job id>`` directory.
    if workspace.name != str(job_id) or not workspace.is_dir():
        return
    _discard(workspace)


def prune(root: Path | None, is_live: Callable[[str], bool]) -> int:
    """Drop workspaces whose job no longer exists (crash leftovers)."""
    if root is None or not root.is_dir():
        return 0
    removed = 0
    now = time.time()
    for item in root.iterdir():
        if not item.is_dir():
            continue
        try:
            age = now - item.stat().st_mtime
        except OSError:
            continue
        if age < PRUNE_MIN_AGE_S:
            continue
        try:
            live = is_live(item.name)
        except Exception:  # pragma: no cover - defensive
            live = True
        if live:
            continue
        _discard(item)
        removed += 1
    return removed
