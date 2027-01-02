"""Filesystem layout for Tela Desktop.

Frozen layout (per-user install)::

    %LOCALAPPDATA%\\TelaDesktop\\       <- default install dir (data root too)
        TelaDesktop.exe
        _internal\\            PyInstaller onedir payload
        engines\\tela\\...     managed engine versions
        config\\ jobs\\ library\\ logs\\

Source layout uses ``<repo>/.devdata`` for the same tree, overridable with
``TELA_DATA_DIR``.

``APP_NAME``/``APP_TITLE`` are the product name shown to users. ``APP_ID`` is the
install identity and deliberately still ``TelaStudio``: the registry key survives
the directory rename, so an existing per-user install is upgraded in its old
directory (``InstallDirRegKey``) instead of orphaning its config, drafts and job
history.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "TelaDesktop"
APP_TITLE = "Tela Desktop"
APP_ID = "TelaStudio"
APP_EXE = "TelaDesktop.exe"
LEGACY_EXE = "TelaStudio.exe"

ENGINE_ID = "tela"


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def app_dir() -> Path:
    """Directory that contains the executable (install root when frozen)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def install_root() -> Path:
    override = os.environ.get("TELA_INSTALL_ROOT")
    if override:
        return Path(override).expanduser().resolve()
    return app_dir()


def data_root() -> Path:
    """Writable per-user data root.

    Frozen builds install per-user, so the install root doubles as the data
    root. Source runs keep data inside the repo for easy inspection.
    """
    override = os.environ.get("TELA_DATA_DIR")
    if override:
        return Path(override).expanduser().resolve()
    if is_frozen():
        return install_root()
    return install_root() / ".devdata"


def engine_root() -> Path:
    return data_root() / "engines" / ENGINE_ID


def engine_versions_dir() -> Path:
    return engine_root() / "versions"


def engine_state_path() -> Path:
    return engine_root() / "state.json"


def engine_downloads_dir() -> Path:
    return engine_root() / ".downloads"


def engine_staging_dir() -> Path:
    return engine_root() / ".staging"


def engine_trash_dir() -> Path:
    return engine_root() / ".trash"


def config_dir() -> Path:
    return data_root() / "config"


def settings_path() -> Path:
    return config_dir() / "settings.json"


def secrets_path() -> Path:
    return config_dir() / "secrets.dat"


def capabilities_dir() -> Path:
    return config_dir() / "capabilities"


def instance_path() -> Path:
    return config_dir() / "instance.json"


def logs_dir() -> Path:
    return data_root() / "logs"


def jobs_dir() -> Path:
    return data_root() / "jobs"


def cache_dir() -> Path:
    """Derived data that can be regenerated (currently asset understanding)."""
    return data_root() / "cache"


def asset_cache_dir() -> Path:
    """Cached reference-asset descriptions, keyed by file mtime/size/model."""
    return cache_dir() / "asset-understanding"


def downloads_dir() -> Path:
    """Model download scratch: ``.part`` files and per-model download state.

    Kept outside the model roots on purpose — a half-written file inside
    ``diffusion_models`` would be picked up by the next scan as a model.
    """
    return data_root() / "downloads"


def updates_dir() -> Path:
    """Desktop-client update downloads and the generated apply helper."""
    return data_root() / "updates"


def tools_dir() -> Path:
    """Application-managed runtime tools (llama.cpp, FFmpeg)."""
    return data_root() / "tools"


def llama_tools_dir() -> Path:
    return tools_dir() / "llama"


def ffmpeg_tools_dir() -> Path:
    return tools_dir() / "ffmpeg"


def ffmpeg_bin_dir() -> Path:
    return ffmpeg_tools_dir() / "bin"


def audio_tools_dir() -> Path:
    """Application-managed audio.cpp runtime (optional dependency)."""
    return tools_dir() / "audio"


def audio_work_dir() -> Path:
    """Per-job scratch space for audio inputs/outputs.

    Kept under the data root, not under the user's output tree: the final
    ``audio/`` products are copied out only after a job succeeds.
    """
    return data_root() / "audio" / "work"


def audio_trim_dir() -> Path:
    """Trimmed audio clips produced by the waveform cutter.

    Kept under the data root so the media preview guard can serve them back to
    the page; clips are small scratch assets the user may later regenerate.
    """
    return data_root() / "audio" / "trim"


def tools_downloads_dir() -> Path:
    return downloads_dir() / "tools"


def h3_skill_dir() -> Path:
    """Bundled ``h3-prompt-writing`` skill (read-only)."""
    bundled = resource_root() / "resources" / "skills" / "h3-prompt-writing"
    if bundled.is_dir():
        return bundled
    return app_dir() / "resources" / "skills" / "h3-prompt-writing"


def mv_user_skills_dir() -> Path:
    """User-authored MV storyboard specs (editable, under the data root)."""
    return config_dir() / "mvskills"


def mv_skill_dir() -> Path:
    """Bundled ``h3-mv-spec-v2`` skill (read-only)."""
    bundled = resource_root() / "resources" / "skills" / "h3-mv-spec-v2"
    if bundled.is_dir():
        return bundled
    return app_dir() / "resources" / "skills" / "h3-mv-spec-v2"


def mv_dir() -> Path:
    """MV projects and their intermediate/final media."""
    return data_root() / "mv"


def director_dir() -> Path:
    """Director workbench projects and their intermediate media."""
    return data_root() / "director"


def director_skill_dir() -> Path:
    """Bundled ``forest-laoli-h3`` skill (MIT, ships with the app)."""
    bundled = resource_root() / "resources" / "skills" / "forest-laoli-h3"
    if bundled.is_dir():
        return bundled
    return app_dir() / "resources" / "skills" / "forest-laoli-h3"


def user_secrets_path() -> Path:
    """Local-only secrets (never part of ``settings.json`` or diagnostics)."""
    return config_dir() / "secrets.json"


def models_manifest_path() -> Path:
    """Bundled model manifest (``resources/models/manifest.json``)."""
    bundled = resource_root() / "resources" / "models" / "manifest.json"
    if bundled.is_file():
        return bundled
    return app_dir() / "resources" / "models" / "manifest.json"


def tutorials_dir() -> Path:
    """Bundled video-tutorial QR images (``resources/tutorials``)."""
    bundled = resource_root() / "resources" / "tutorials"
    if bundled.is_dir():
        return bundled
    return app_dir() / "resources" / "tutorials"


def tutorials_manifest_path() -> Path:
    """Bundled tutorial manifest (``resources/tutorials/manifest.json``)."""
    bundled = resource_root() / "resources" / "tutorials" / "manifest.json"
    if bundled.is_file():
        return bundled
    return app_dir() / "resources" / "tutorials" / "manifest.json"


def library_dir() -> Path:
    """作品库索引与缩略图缓存。"""
    return data_root() / "library"


def jobs_index_path() -> Path:
    return data_root() / "jobs" / "index.sqlite3"


def webview_data_dir() -> Path:
    return data_root() / "webview"


def resource_root() -> Path:
    """Read-only bundled resources (PyInstaller ``_MEIPASS`` when frozen)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return app_dir()


def web_dist() -> Path:
    bundled = resource_root() / "web" / "dist"
    if bundled.is_dir():
        return bundled
    return app_dir() / "web" / "dist"


def home_models_dir() -> Path:
    return Path.home() / ".tela" / "models"


def home_cache_dir() -> Path:
    return Path.home() / ".cache" / "h3"


def home_output_dir() -> Path:
    return Path.home() / "tela-output"


def comfyui_candidates() -> list[Path]:
    home = Path.home()
    return [
        home / "ComfyUI" / "models",
        home / "Documents" / "ComfyUI" / "models",
    ]


def ensure_runtime_dirs() -> None:
    for p in (
        data_root(),
        config_dir(),
        capabilities_dir(),
        logs_dir(),
        engine_root(),
        engine_versions_dir(),
        engine_downloads_dir(),
        engine_staging_dir(),
        engine_trash_dir(),
        jobs_dir(),
        downloads_dir(),
        updates_dir(),
        tools_dir(),
        llama_tools_dir(),
        ffmpeg_tools_dir(),
        audio_tools_dir(),
        audio_work_dir(),
        audio_trim_dir(),
        tools_downloads_dir(),
        mv_dir(),
        director_dir(),
    ):
        p.mkdir(parents=True, exist_ok=True)


def display_path(path: Path | str) -> str:
    return str(path)
