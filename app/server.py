"""Local HTTP API + static SPA host for Tela Desktop."""

from __future__ import annotations

import asyncio
import base64
import binascii
import copy
import json
import logging
import os
import re
import shutil
import socket
import threading
import time
import webbrowser
import zipfile
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__, instance, notify, paths, renderspec, taskbar
from .auth import (
    ACCESS_COOKIE,
    ACCESS_FAILURE_DELAY,
    ACCESS_LOCKOUT_SECONDS,
    ACCESS_MAX_FAILURES,
    SESSION_COOKIE,
    AccessGate,
    AccessThrottle,
    SessionAuth,
    access_page_html,
    access_state,
    access_summary,
    is_loopback_request,
    resolve_access_secret,
)
from .audio import (
    AudioError,
    models_public,
    source_duration,
    trim_audio,
    trim_video,
    validate_source,
)
from .media import VIDEO_EXTS
from .audiorunner import AUDIO_JOB_FILES, ASR_KIND, CLONE_KIND, AudioRunner
from .batchplan import BatchPlanError, batch_title, expand_matrix
from .command import (
    MAX_SHOT_PROMPT,
    build_args,
    build_spec_args,
    build_storyboard_args,
    default_output_path,
    format_bat,
    format_ps1,
    normalize_shots,
    preview_command,
    storyboard_payload,
)
from .config import SettingsStore
from .depservice import DependencyService
from .deps import FFMPEG, DependencyError, DependencyManager
from .dialogs import pick as pick_dialog
from .downloads import DownloadServiceError, ModelDownloadService
from .drafts import DraftError, DraftStore
from .engine import EngineError, EngineManager
from .events import EventBus
from .estimate import estimate_job
from .hardware import collect as collect_hardware, disk_info
from .inpaint import MAX_MASK_BYTES, InpaintError, InpaintTooLarge, save_mask_png
from .jobs import JobError, JobStore
from .library import LibraryStore
from .llm_cloud import CloudProvider
from .llm_common import LlmError
from .llm_local import LlamaServer, same_path
from .media import MediaGuard, content_type, probe_asset
from .minimal import (
    DEFAULT_MODE as MINIMAL_DEFAULT_MODE,
    MINIMAL_MODE_IDS,
    build_minimal_profile,
)
from .modelplan import missing_for_spec
from .models import DIT_LAYOUT_UNPRUNED, ModelCatalog, engine_model_value
from .modelprefs import ModelPrefs, ModelPrefsError
from .mv import MvError, MvStore
from .mv_prompt import MvPromptError, lyrics_have_timeline, validate_shot_prompt
from .mvservice import MvService
from . import director_lint
from .director import (
    DirectorError,
    DirectorStore,
    apply_style_to_asset_prompt,
    normalize_assets,
    normalize_g0,
    normalize_llm,
    normalize_render,
)
from .directorservice import DirectorService
from .modelfiles import (
    ModelFileError,
    cache_stats,
    clean_cache,
    delete_model,
    import_models,
    move_model,
)
from .netutil import bind_origins, is_loopback, lan_addresses
from .presets import PresetError, PresetStore
from .preview import find_taeh3
from .prompts import PromptService
from .promptlib import PromptLibrary, PromptLibraryError
from .mvskills import MvSkillError, MvSkillStore
from .queueio import export_jobs, plan_import
from .refmods import (
    RefModError,
    delete_refmod,
    estimate as estimate_refmod,
    find_refmod,
    import_refmods,
    limits as refmod_limits,
    rename_refmod,
    scan_refmods,
    target_path as refmod_target_path,
)
from .runner import JobRunner
from .secrets import SecretStore
from .serve import ServeError, ServeManager
from .services import EngineService
from .thumbs import cached_thumb
from .updater import AppUpdater, UpdateError
from .updateservice import AppUpdateService
from .spec import (
    ASPECTS,
    DEFAULT_MODE,
    MODE_META,
    SPEC_VERSION,
    SpecError,
    default_spec,
    dimensions_for,
    prepare_spec,
    storyboard_max_shots,
)
from .tools import MAX_STORYBOARD_BYTES, StoryboardError, StoryboardStore
from .tutorials import TutorialError, image_path as tutorial_image_path, load_tutorials
from .validate import (
    ValidationContext,
    dedupe_issues,
    notices_for_mode,
    storyboard_totals,
    summarize,
    validate_spec,
    window_plan,
)
from .util import (
    atomic_write_json,
    atomic_write_text,
    directory_size,
    human_bytes,
    now_iso,
    tail_text,
    version_key,
)
from .window_util import focus as focus_window

log = logging.getLogger(__name__)

STARTED_AT = time.time()
# TAEH3 keyframes arrive ~220 ms apart; 4 fps matches the engine's own HUD
# animation without turning the SSE stream or the PNG writes into a firehose.
PREVIEW_FPS = 4
# A single batch delete request is bounded: the queue returns at most 200 rows
# and the library at most 200 per page, so this is generous without letting a
# malformed request walk the whole jobs directory.
BATCH_DELETE_LIMIT = 500
# Manifest id of the optional TAEH3 preview decoder (``vae_approx/``).
TAEH3_MODEL_ID = "vae-taeh3-preview"


# ----------------------------------------------------------------------
# payload models
# ----------------------------------------------------------------------
class InstallPayload(BaseModel):
    version: str | None = None
    zipPath: str | None = None
    expectedVersion: str | None = None


class DepInstallPayload(BaseModel):
    name: str
    force: bool = False


class AudioAsrPayload(BaseModel):
    sourcePath: str = ""
    language: str = "auto"
    outputFormat: str = "text"
    title: str = ""
    # Known lyrics: when non-empty the job becomes a forced alignment
    # (``--task align``) and always returns per-line ``transcript.srt``.
    lyricsText: str = ""


class AudioClonePayload(BaseModel):
    referencePath: str = ""
    text: str = ""
    language: str = "auto"
    title: str = ""
    seed: int | None = None
    # Directory name under ``audio_models/tts``; empty selects the default.
    model: str = ""
    # Optional transcript of the reference recording (F5-TTS / Qwen3 TTS /
    # CosyVoice3 use it; other families ignore the flag).
    referenceText: str = ""
    # Text-driven emotion control (IndexTTS2).  ``emoText`` and ``emoVector``
    # are mutually exclusive in the UI; whichever is non-empty is sent.
    emoText: str = ""
    emoVector: list[float] | None = None
    emoAlpha: float | None = None
    useRandom: bool = False
    durationFactor: float | None = None
    # CosyVoice3 natural-language instruction; VoxCPM2 style prefix.
    instruct: str = ""
    stylePrefix: str = ""


class AudioSavePayload(BaseModel):
    name: str = ""
    path: str = ""


class AudioTrimPayload(BaseModel):
    sourcePath: str = ""
    startSec: float = 0.0
    endSec: float = 0.0
    # Speech pipelines want 16 kHz mono, but a music track that keeps feeding a
    # rendered soundtrack must not be resampled: MV trimming sets this to true.
    preserveQuality: bool = False


class CredentialsPayload(BaseModel):
    apiKey: str = ""


class PromptOptimizePayload(BaseModel):
    spec: dict[str, Any] = Field(default_factory=dict)
    brief: str = ""
    action: str = "draft"
    options: dict[str, Any] = Field(default_factory=dict)


class PromptAssetPayload(BaseModel):
    spec: dict[str, Any] = Field(default_factory=dict)
    label: str = ""
    note: str = ""
    force: bool = False
    outputLanguage: str = ""


class PromptCancelPayload(BaseModel):
    requestId: str = ""


class VersionPayload(BaseModel):
    version: str


class VerifyPayload(BaseModel):
    version: str | None = None


class CheckPayload(BaseModel):
    force: bool = False


class SettingsPayload(BaseModel):
    settings: dict[str, Any] = Field(default_factory=dict)
    patch: dict[str, Any] | None = None


class PickPayload(BaseModel):
    kind: str = "file"
    title: str = ""
    initialDir: str = ""
    filters: list[dict[str, str]] | None = None
    defaultName: str = ""


class ProbePayload(BaseModel):
    path: str


class RevealPayload(BaseModel):
    path: str


class OpenPayload(BaseModel):
    url: str


class DiagnosticsPayload(BaseModel):
    includeSettings: bool = True
    includeLogs: bool = True


class SpecPayload(BaseModel):
    spec: dict[str, Any] = Field(default_factory=dict)
    mode: str | None = None


class PreviewPayload(SpecPayload):
    engineExe: str | None = None


class ExportPayload(SpecPayload):
    format: str = "ps1"
    path: str = ""
    jobId: str | None = None


class DraftPayload(BaseModel):
    spec: dict[str, Any] = Field(default_factory=dict)
    title: str = ""


class PresetPayload(BaseModel):
    id: str = ""
    title: str = ""
    spec: dict[str, Any] = Field(default_factory=dict)


class PromptSnippetPayload(BaseModel):
    id: str = ""
    title: str = ""
    text: str = ""
    tags: list[str] = Field(default_factory=list)
    mode: str = ""


class PromptLibraryPathPayload(BaseModel):
    path: str = ""


class StoryboardPayload(BaseModel):
    id: str = ""
    title: str = ""
    shots: list[Any] = Field(default_factory=list)
    spec: dict[str, Any] = Field(default_factory=dict)


class StoryboardImportPayload(BaseModel):
    path: str = ""


class StoryboardExportPayload(BaseModel):
    path: str = ""
    shots: list[Any] = Field(default_factory=list)


class MvStoryboardPayload(BaseModel):
    audioPath: str = ""
    imagePath: str = ""
    songName: str = ""
    singerName: str = "网络歌手"
    style: str = ""
    lyrics: str = ""
    skillId: str = ""


class MvSkillPayload(BaseModel):
    id: str | None = None
    title: str = ""
    description: str = ""
    text: str = ""


class MvSkillImportPayload(BaseModel):
    path: str = ""


class MvProjectPayload(BaseModel):
    inputs: dict[str, Any] = Field(default_factory=dict)
    storyboard: dict[str, Any] = Field(default_factory=dict)
    render: dict[str, Any] = Field(default_factory=dict)


class MvRenderSettingsPayload(BaseModel):
    checkpoint: str | None = None
    quantDit: str | None = None
    aspect: str | None = None
    megapixels: float | None = None
    lora: str | None = None
    sampler: str | None = None
    steps: int | None = None
    selfLift: dict[str, Any] | None = None


class MvShotPromptPayload(BaseModel):
    prompt: str = ""


class MvPromptValidatePayload(BaseModel):
    prompt: str = ""
    shotIndex: int = 1
    songName: str = ""
    singerName: str = ""
    lyrics: str = ""


class DirectorProjectPayload(BaseModel):
    entry: str = "idea"
    title: str = ""
    idea: str = ""
    script: str = ""
    g0: dict[str, Any] = Field(default_factory=dict)


class DirectorPatchPayload(BaseModel):
    title: str | None = None
    g0: dict[str, Any] | None = None
    space: dict[str, Any] | None = None
    inputs: dict[str, Any] | None = None
    assets: dict[str, Any] | None = None
    llm: dict[str, Any] | None = None


class DirectorStagePayload(BaseModel):
    shotIndex: int = 0
    onlyIndex: int = 0
    compact: bool = False

    model_config = {"extra": "allow"}


class DirectorAssetActionPayload(BaseModel):
    seed: Any = None
    prompt: str | None = None


class DirectorAssetVoicePayload(BaseModel):
    path: str = ""


class DirectorShotPatchPayload(BaseModel):
    title: str | None = None
    durationS: float | None = None
    cuts: list[Any] | None = None
    ambient: str | None = None
    music: str | None = None
    seam: str | None = None
    promptText: str | None = None

    model_config = {"extra": "allow"}


class DirectorRenderSettingsPayload(BaseModel):
    checkpoint: str | None = None
    quantDit: str | None = None
    aspect: str | None = None
    megapixels: float | None = None
    lora: str | None = None
    sampler: str | None = None
    steps: int | None = None
    selfLift: dict[str, Any] | None = None


class RefModPayload(SpecPayload):
    title: str = ""
    overwrite: bool = False


class RefModRenamePayload(BaseModel):
    name: str = ""


class RefModBatchItem(BaseModel):
    path: str = ""
    outName: str = ""


class RefModBatchPayload(BaseModel):
    spec: dict[str, Any] = Field(default_factory=dict)
    items: list[RefModBatchItem] = Field(default_factory=list)
    overwrite: bool = False


class RefModImportPayload(BaseModel):
    paths: list[str] = Field(default_factory=list)
    overwrite: bool = False


class MediaProbePayload(BaseModel):
    paths: list[str] = Field(default_factory=list)


class InpaintMaskPayload(BaseModel):
    session: str = "inpaint"
    png: str


class JobPayload(BaseModel):
    spec: dict[str, Any] = Field(default_factory=dict)
    title: str = ""


class JobActionPayload(BaseModel):
    pass


class BatchPayload(BaseModel):
    spec: dict[str, Any] = Field(default_factory=dict)
    title: str = ""
    count: int = 1
    seed: int | None = None
    seedStep: int = 1
    steps: list[int] | None = None
    samplers: list[str] | None = None
    sizes: list[str] | None = None
    cfgs: list[float] | None = None
    failurePolicy: str = "continue"
    nameTemplate: str = ""


class BatchDeletePayload(BaseModel):
    ids: list[str] = Field(default_factory=list)


class LibraryPatch(BaseModel):
    favorite: bool | None = None
    tags: list[str] | None = None


class LibraryExportPayload(BaseModel):
    path: str = ""


class DownloadStartPayload(BaseModel):
    modelIds: list[str] = Field(default_factory=list)
    pack: str | None = None


class DownloadActionPayload(BaseModel):
    modelId: str


class ModelImportPayload(BaseModel):
    role: str = ""
    paths: list[str] = Field(default_factory=list)


class ModelPathPayload(BaseModel):
    path: str = ""


class ModelMovePayload(BaseModel):
    path: str = ""
    role: str = ""


class ModelFavoritePayload(BaseModel):
    path: str = ""
    favorite: bool = True


class ServeStartPayload(BaseModel):
    checkpoint: str = ""
    preset: str = ""
    port: int = 0
    crf: int = 16
    pixFmt: str = "yuv420p"
    preloadCodecs: bool = True
    quant: str = ""
    loras: list[dict[str, Any]] = Field(default_factory=list)
    extraArgs: list[str] = Field(default_factory=list)
    lan: bool = False
    lanConfirmed: bool = False


# ----------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------
def _error_payload(code: str, message: str, detail: str = "", actions: list[dict[str, Any]] | None = None) -> dict:
    body: dict[str, Any] = {"code": code, "message": message, "detail": detail}
    if actions:
        body["actions"] = actions
    return {"error": body}


def _guard_llm_model_switch(ctx: Any, patch: dict[str, Any]) -> None:
    """Refuse to switch the local model while ``llama-server`` is running.

    Saving a different ``modelPath`` would leave the running process on the old
    weights while every label says the new model is selected; the user must stop
    the server first (or the UI restarts it), so the request is rejected instead
    of silently taking effect on the next start.
    """
    section = patch.get("promptAssistant")
    if not isinstance(section, dict):
        return
    local = section.get("local")
    if not isinstance(local, dict) or "modelPath" not in local:
        return
    llm = getattr(ctx, "llm", None)
    if llm is None:
        return
    status = llm.status()
    if str(status.get("state") or "") not in {"starting", "ready"}:
        return
    current_prompt = ctx.settings.section("promptAssistant") or {}
    current_local = current_prompt.get("local") or {}
    current = str(current_local.get("modelPath") or "")
    wanted = str(local.get("modelPath") or "")
    if current == wanted or same_path(current, wanted):
        return
    raise LlmError(
        "LLM_MODEL_RUNNING",
        "本地模型正在运行，不能切换模型",
        "请先在 设置 → 提示词助手 → 本地 llama.cpp 点「停止」，再选择其他模型并保存",
    )


def _status_for(code: str) -> int:
    if code.startswith("DIRECTOR_"):
        if code in {
            "DIRECTOR_BUSY",
            "DIRECTOR_LLM_BUSY",
            "DIRECTOR_RENDER_LOCKED",
            "DIRECTOR_CANCELLED",
        }:
            return 409
        if code in {"DIRECTOR_NOT_FOUND", "DIRECTOR_SHOT_NOT_FOUND", "DIRECTOR_ASSET_NOT_FOUND"}:
            return 404
        if code in {"DIRECTOR_FFMPEG_FAILED", "DIRECTOR_FFMPEG_TIMEOUT"}:
            return 502
        return 400
    if code.startswith("MV_"):
        if code in {"MV_BUSY", "MV_CANCELLED", "MV_RENDER_LOCKED"}:
            return 409
        if code in {"MV_NOT_FOUND", "MV_SHOT_NOT_FOUND"}:
            return 404
        if code in {"MV_FFMPEG_FAILED", "MV_FFMPEG_TIMEOUT", "MV_FFPROBE_MISSING"}:
            return 502
        return 400
    if code in {"ENGINE_BUSY", "JOB_NOT_CANCELLABLE", "JOB_ALREADY_RUNNING", "JOB_ACTIVE", "LIBRARY_NO_SPEC", "DEP_BUSY", "DEP_CANCELLED", "LLM_BUSY", "LLM_RENDER_BUSY", "LLM_CANCELLED", "LLM_MODEL_RUNNING", "REFMOD_EXISTS", "UPDATE_BUSY", "SERVE_BUSY", "SERVE_NOT_RUNNING", "SERVE_PORT_IN_USE", "SERVE_RENDER_BUSY"}:
        return 409
    if code in {"SERVE_LAN_DISABLED", "SERVE_LAN_CONFIRM", "ASSET_PATH_FORBIDDEN", "AUTH_REQUIRED"}:
        return 403
    if code in {"SERVE_NO_ENGINE", "SERVE_UNSUPPORTED", "SERVE_INVALID"}:
        return 400
    if code in {"ACCESS_DENIED"}:
        return 401
    if code in {"ACCESS_LOCKED", "LLM_RATE_LIMITED"}:
        return 429
    if code in {
        "MODEL_IDS_EMPTY",
        "JOB_BATCH_TOO_LARGE",
        "JOB_BATCH_INVALID",
        "LIBRARY_BATCH_INVALID",
        "ENGINE_GPU_UNSUPPORTED",
        "ENGINE_SM75_KERNEL_REQUIRED",
        # Storyboard problems are all fixable by editing the board.
        "STORYBOARD_ID_INVALID",
        "STORYBOARD_TOO_LARGE",
        "STORYBOARD_SPEC_INVALID",
        "STORYBOARD_EMPTY",
        "JOB_STORYBOARD_UNSUPPORTED",
        # A submit that could not even write its command inputs is a broken
        # request (locked file / full disk), not a server-side fault.
        "JOB_SUBMIT_FAILED",
        # A favourite path must be an absolute path the picker could have sent.
        "MODEL_FAVORITE_PATH_INVALID",
        # An import that cannot be read/parsed is the user's file choice, not a
        # server fault: 400 with a message they can act on.
        "STORYBOARD_IMPORT_INVALID",
        "STORYBOARD_IMPORT_EMPTY",
        "STORYBOARD_EXPORT_INVALID",
        # Dependency problems that the user can act on directly.
        "DEP_NOT_MANAGED",
        "DEP_ALREADY_INSTALLED",
        "DEP_LLAMA_NO_CUDA",
        "DEP_LLAMA_RELEASE_MISSING",
        # Prompt assistant setup / request errors.
        "LLM_DISABLED",
        "LLM_NOT_CONFIGURED",
        "LLM_NOT_INSTALLED",
        "LLM_AUTH_FAILED",
        "LLM_CONTEXT_TOO_SMALL",
        "LLM_ENV_KEY",
        "PROMPT_MODE_UNSUPPORTED",
        "PROMPT_KEYFRAME_MISSING",
        "PROMPT_EMPTY_BRIEF",
        "PROMPT_ACTION_INVALID",
        # Reference-asset understanding problems are user-fixable.
        "ASSET_LABEL_UNKNOWN",
        "ASSET_NOT_FOUND",
        "ASSET_FORMAT_UNSUPPORTED",
        "ASSET_FFMPEG_MISSING",
        "ASSET_TOO_LARGE",
        "ASSET_VISION_UNAVAILABLE",
        "ASSET_UNDERSTANDING_EMPTY",
        # RefMod build problems are fixed by editing the wizard fields.
        "REFMOD_INVALID",
        "REFMOD_NAME_REQUIRED",
        "REFMOD_NAME_INVALID",
        "REFMOD_ID_INVALID",
        "REFMOD_ROOT_MISSING",
        "REFMOD_OP_FAILED",
        # Client self-update request problems the user can act on.
        "UPDATE_NOT_AVAILABLE",
        "UPDATE_NOT_READY",
        "UPDATE_UNSUPPORTED",
    }:
        return 400
    if code in {"MODEL_EXISTS"}:
        return 409
    if code in {"MODEL_READ_ONLY"}:
        return 403
    if code in {"MODEL_NOT_FOUND", "MODEL_FILE_NOT_FOUND", "CACHE_NOT_FOUND", "REFMOD_NOT_FOUND"}:
        return 404
    if code in {"MODEL_DOWNLOAD_PAUSED"}:
        return 409
    if code in {"MODEL_DOWNLOAD_CANCELLED"}:
        return 409
    if code in {"PRESET_BUILTIN_READONLY", "PROMPT_LIBRARY_BUILTIN_READONLY"}:
        return 409
    if code in {
        "ENGINE_NOT_FOUND",
        "ENGINE_NO_BACKUP",
        "ENGINE_ZIP_MISSING",
        "DRAFT_NOT_FOUND",
        "PRESET_NOT_FOUND",
        "PROMPT_LIBRARY_NOT_FOUND",
        "JOB_NOT_FOUND",
        "LIBRARY_NOT_FOUND",
        "STORYBOARD_NOT_FOUND",
        # An empty queue is a "nothing there" answer, not a malformed request.
        "QUEUE_EMPTY",
        "DEP_NOT_FOUND",
        "LLM_MODEL_MISSING",
        "UPDATE_NOT_FOUND",
    }:
        return 404
    if code in {
        "ENGINE_OFFLINE",
        "ENGINE_RATE_LIMIT",
        "ENGINE_DOWNLOAD_FAILED",
        "ENGINE_UPDATE_FAILED",
        "ENGINE_ASSET_MISSING",
        "ENGINE_SMOKE_FAILED",
        "DOCTOR_PARSE_FAILED",
        "DEP_DOWNLOAD_FAILED",
        "DEP_VERIFY_FAILED",
        "DEP_EXTRACT_FAILED",
        "DEP_INSTALL_FAILED",
        "DEP_RATE_LIMIT",
        "LLM_OFFLINE",
        "LLM_UPSTREAM",
        "LLM_BAD_RESPONSE",
        "LLM_START_FAILED",
        # Client self-update network / integrity failures.
        "UPDATE_OFFLINE",
        "UPDATE_RATE_LIMIT",
        "UPDATE_CHECK_FAILED",
        "UPDATE_ASSET_MISSING",
        "UPDATE_DOWNLOAD_FAILED",
        "UPDATE_HASH_MISMATCH",
        "UPDATE_SIZE_MISMATCH",
        "UPDATE_LAUNCH_FAILED",
        # tela serve failed to come up or stopped answering.
        "SERVE_START_FAILED",
        "SERVE_OFFLINE",
        "SERVE_HTTP_FAILED",
        "SERVE_EXITED",
        "SERVE_BAD_RESPONSE",
    }:
        return 502
    if code in {"LLM_TIMEOUT", "LLM_LOAD_TIMEOUT", "SERVE_TIMEOUT"}:
        return 504
    if code == "TUTORIALS_INVALID":
        # Bundled resources are part of the build: if they are missing or
        # malformed the installation is broken, not the user's request.
        return 500
    if code == "TUTORIAL_IMAGE_NOT_FOUND":
        return 404
    if code.endswith("_CANCELLED"):
        return 409
    return 400


def _batch_delete_ids(raw: Any, error_code: str) -> list[str]:
    """Deduplicate ids and enforce the batch bound (order is preserved)."""
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw or []:
        value = str(item or "").strip()
        if not value or value in seen:
            continue
        seen.add(value)
        cleaned.append(value)
    if not cleaned:
        raise JobError("请选择要删除的条目", error_code)
    if len(cleaned) > BATCH_DELETE_LIMIT:
        raise JobError(
            f"一次最多删除 {BATCH_DELETE_LIMIT} 项",
            error_code,
            f"收到 {len(cleaned)} 项",
        )
    return cleaned


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if any(word in key.lower() for word in ("token", "secret", "password", "apikey", "api_key")):
                out[key] = "***"
            else:
                out[key] = _redact(item)
        return out
    if isinstance(value, list):
        return [_redact(item) for item in value]
    return value


def _port_free(port: int) -> bool:
    if not port or port < 1 or port > 65535:
        return False
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False


def _active_engine_exe(ctx: "AppContext") -> str:
    """Absolute engine path for exported scripts, or the PATH name as fallback."""
    try:
        active = ctx.engine.public_state().get("active") or {}
    except EngineError:
        return "tela.exe"
    return str(active.get("exePath") or "") or "tela.exe"


MODEL_CHECK_ID = "models"
DOCTOR_MODELS_CHECK_ID = "doctor_models"


def _models_check_merged(
    checks: list[dict[str, Any]],
    doctor_models: dict[str, Any],
    catalog_state: dict[str, Any],
) -> list[dict[str, Any]]:
    """Put the catalog-backed ``models`` check first in the doctor check list.

    ``tela doctor`` may look at a different directory than the one the engine is
    launched with, so when the catalog (which scans the injected ``TELA_MODELS``)
    says the files exist while doctor says they are missing, the catalog wins.
    ``checks`` may represent that (ids ``models`` / ``doctor_models``) when it
    came from :func:`_with_models_check`; they are replaced rather than merged.
    """
    merged: list[dict[str, Any]] = []
    ready = bool(catalog_state.get("ready"))
    if "h3Ready" in doctor_models or "ideogramReady" in doctor_models:
        doctor_ready = bool(doctor_models.get("h3Ready")) or bool(doctor_models.get("ideogramReady"))
    else:
        doctor_ready = bool(doctor_models.get("checkpoints")) and bool(doctor_models.get("textEncoder"))
    roots = [str(item) for item in (catalog_state.get("roots") or []) if item]
    families = list(catalog_state.get("families") or [])
    family_labels = [
        "Ideogram 4.6" if family == "ideogram4" else "H3" for family in families
    ]
    family_text = f" · {' / '.join(family_labels)}" if family_labels else ""
    detail = (
        f"{catalog_state.get('diffusionCopies', 0)} 个 DiT{family_text} · 文本编码器"
        f"{'就绪' if catalog_state.get('textEncoder') else '缺失'} · "
    )
    if "h3" in families:
        detail += f"Video VAE {'就绪' if catalog_state.get('vae') else '缺失'} · "
    if "ideogram4" in families:
        detail += (
            f"Qwen3-VL-8B 文本编码器 "
            f"{'就绪' if catalog_state.get('ideogramText') else '缺失'} · "
            f"Flux.2 VAE {'就绪' if catalog_state.get('ideogramVae') else '缺失'} · "
        )
    detail += f"扫描根 {catalog_state.get('root') or '—'}"
    if len(roots) > 1:
        detail += f"（另合并 {len(roots) - 1} 个只读目录，角色文件仍只从扫描根读取）"
    if ready:
        # doctor resolves models from its own cwd; say so when it disagrees
        # instead of letting the two pages contradict each other.
        if not doctor_ready:
            detail += "（doctor 判定不同：模型目录不同或存在缺失组件）"
        merged.append({"id": MODEL_CHECK_ID, "label": "模型文件", "status": "ok", "detail": detail})
    else:
        has_ideogram = "ideogram4" in families
        missing: list[str] = []
        if int(catalog_state.get("diffusionCopies") or 0) == 0:
            missing.append("DiT")
        if not catalog_state.get("textEncoder"):
            missing.append("文本编码器")
        if has_ideogram and not catalog_state.get("ideogramText"):
            # With an Ideogram checkpoint present, name the encoder the engine
            # actually opens; if the generic encoder is missing too, the
            # specific label replaces it instead of listing both.
            if "文本编码器" in missing:
                missing[-1] = "Qwen3-VL-8B 文本编码器"
            else:
                missing.append("Qwen3-VL-8B 文本编码器")
        if has_ideogram and not catalog_state.get("ideogramVae"):
            missing.append("Flux.2 VAE")
        prefix = (
            f"尚未在模型根中找到 {' / '.join(missing)} · "
            if missing
            else "模型文件尚未就绪 · "
        )
        merged.append(
            {
                "id": MODEL_CHECK_ID,
                "label": "模型文件",
                "status": "warn" if doctor_ready else "error",
                "detail": prefix + detail,
            }
        )
    for check in checks:
        if check.get("id") in {MODEL_CHECK_ID, DOCTOR_MODELS_CHECK_ID}:
            continue
        merged.append(check)
    return merged


def _with_models_check(doctor: dict[str, Any], catalog_state: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of doctor with the catalog-backed model verdict applied."""
    if not isinstance(doctor, dict):
        return doctor
    data = dict(doctor)
    doctor_models = dict(doctor.get("models") or {})
    data["checks"] = _models_check_merged(list(doctor.get("checks") or []), doctor_models, catalog_state)
    data["modelsReady"] = bool(catalog_state.get("ready"))
    data["modelsRoot"] = catalog_state.get("root") or ""

    # ``models`` is doctor's own view and may describe a different directory than
    # the injected TELA_MODELS (or be stale). Consumers such as the overview
    # read this block directly to decide whether files were found, so overlay the
    # catalog verdict here too — otherwise the checklist says "尚未找到 DiT /
    # 文本编码器" while the体检 row right above it says the roles are ready.
    catalog_ready = bool(catalog_state.get("ready"))
    data["models"] = {
        **doctor_models,
        "dir": catalog_state.get("root") or doctor_models.get("dir") or "",
        "roots": list(catalog_state.get("roots") or []),
        "checkpoints": [{}] * int(catalog_state.get("diffusionCopies") or 0),
        "textEncoder": bool(catalog_state.get("textEncoder")),
        "videoVaeDec": bool(catalog_state.get("vae")),
        "ready": catalog_ready,
        "source": "catalog",
        "families": list(catalog_state.get("families") or []),
        "h3Ready": bool(catalog_state.get("h3Ready")),
        "ideogramReady": bool(catalog_state.get("ideogramReady")),
        "ideogramText": bool(catalog_state.get("ideogramText")),
        "ideogramVae": bool(catalog_state.get("ideogramVae")),
    }

    if "h3Ready" in doctor_models or "ideogramReady" in doctor_models:
        doctor_ready = bool(doctor_models.get("h3Ready")) or bool(doctor_models.get("ideogramReady"))
    else:
        doctor_ready = bool(doctor_models.get("checkpoints")) and bool(doctor_models.get("textEncoder"))
    if doctor_models and doctor_ready != catalog_ready and not catalog_ready:
        # Only worth a row when the app itself is reporting trouble. When the
        # catalog says ready, doctor's dissent is not something the user can act
        # on: the engine reads the catalog's root and a real render succeeds. A
        # second, contradicting "文本编码器缺失" line under a green "就绪" line
        # just makes the体检 look untrustworthy, so drop it entirely.
        data["checks"].insert(
            1,
            {
                "id": DOCTOR_MODELS_CHECK_ID,
                "label": "tela doctor · 模型",
                "status": "warn" if doctor_ready else "error",
                "detail": (
                    f"{len(doctor_models.get('checkpoints') or [])} 个 DiT · 文本编码器"
                    f"{'有' if doctor_models.get('textEncoder') else '缺失'} · "
                    f"目录 {doctor_models.get('dir') or '—'}。"
                    "以上面的模型目录扫描结果为准。"
                ),
            },
        )
    if data["modelsReady"]:
        data["issues"] = [
            issue for issue in (doctor.get("issues") or []) if issue.get("code") != "MODELS_MISSING"
        ]
    return data


class DoctorCache:
    def __init__(self, engine: EngineManager, ttl: float = 45.0) -> None:
        self.engine = engine
        self.ttl = ttl
        self._lock = threading.Lock()
        self._at = 0.0
        self._data: dict[str, Any] | None = None

    def get(self, refresh: bool = False) -> dict[str, Any]:
        with self._lock:
            if not refresh and self._data and time.time() - self._at < self.ttl:
                return self._data
            try:
                data = self.engine.doctor()
                data["available"] = True
            except EngineError as exc:
                data = {
                    "available": False,
                    "ok": False,
                    "error": exc.as_dict(),
                    "checks": [],
                    "issues": [
                        {"code": exc.code, "severity": "error", "message": exc.message}
                    ],
                    "ranAt": now_iso(),
                }
            self._data = data
            self._at = time.time()
            return data

    def cached(self) -> dict[str, Any] | None:
        return self._data

    def fresh_cached(self) -> dict[str, Any] | None:
        """The cached verdict, or ``None`` once it is older than ``ttl``.

        Callers that must not spawn a subprocess cannot refresh; they should
        read this instead of ``cached()`` so an expired verdict is treated as
        "unknown" rather than as a fact about the current disk state.
        """
        with self._lock:
            if self._data is None or time.time() - self._at >= self.ttl:
                return None
            return self._data

    def invalidate(self) -> None:
        """Forget the cached verdict.

        Doctor answers about a *specific* model root, so anything that can change
        that root — saving paths, rescanning models, adding files — must drop it.
        Keeping it made rule 22 block a spec whose file had since appeared, which
        looks like the app "can't see" a file sitting right there.
        """
        with self._lock:
            self._data = None
            self._at = 0.0


class HardwareCache:
    def __init__(self, ttl: float = 10.0) -> None:
        self.ttl = ttl
        self._at = 0.0
        self._data: dict[str, Any] | None = None
        self._lock = threading.Lock()

    def get(self, refresh: bool = False) -> dict[str, Any]:
        with self._lock:
            if not refresh and self._data and time.time() - self._at < self.ttl:
                return self._data
            data = collect_hardware()
            self._data = data
            self._at = time.time()
            return data


# ----------------------------------------------------------------------
# app factory
# ----------------------------------------------------------------------
class AppContext:
    def __init__(
        self,
        *,
        settings: SettingsStore,
        engine: EngineManager,
        bus: EventBus,
        service: EngineService,
        token: str,
        port: int,
        dev: bool = False,
        external_engine: bool = False,
        jobs_root: Path | None = None,
        library_root: Path | None = None,
        bind_host: str = "127.0.0.1",
        updater: AppUpdater | None = None,
        access_secret: str | None = None,
        secrets_store: SecretStore | None = None,
    ) -> None:
        self.settings = settings
        self.engine = engine
        self.bus = bus
        self.service = service
        # Desktop-client self-update (distinct from the tela engine updater).
        self.updater = updater or AppUpdater(env_provider=settings.env_for_engine)
        self.app_update = AppUpdateService(self.updater, bus)
        # Set by the entry point once the shell/window exists; the update
        # install path uses it to close the app gracefully before the NSIS
        # installer replaces files.
        self.exit_callback: Callable[[], None] | None = None
        self.token = token
        self.port = port
        # 绑定地址参与两件事：来源白名单要放行「绑定地址自身的 origin」，
        # 就绪探测与单实例记录要用它决定连哪个地址（见 app/netutil.py）。
        self.bind_host = bind_host
        self.dev = dev
        self.external_engine = external_engine
        self.doctor = DoctorCache(engine)
        self.hardware = HardwareCache()
        self.deps = DependencyManager(
            settings,
            hardware_provider=self.hardware.get,
        )
        self.depservice = DependencyService(self.deps, bus)
        self.secrets = secrets_store or SecretStore()
        # 局域网访问口令：None 表示「按绑定地址现场解析」（见 app/auth.py），
        # 空串表示「明确关闭口令门」。
        self.access_secret = access_secret
        self.cloud = CloudProvider(settings, self.secrets)
        self.llm = LlamaServer(settings, self.deps, bus)
        self.prompts = PromptService(settings, self.secrets, bus, cloud=self.cloud, local=self.llm)
        # ``tela serve`` is a long-running child process with its own port; the
        # console pages talk to this manager, never to subprocess directly.
        self.serve = ServeManager(
            settings,
            bus,
            engine_provider=self._serve_engine,
            allow_lan_provider=settings.serve_allow_lan,
        )
        self.models = ModelCatalog(settings.model_roots)
        self.model_prefs = ModelPrefs(paths.config_dir() / "model-prefs.json")
        self.drafts = DraftStore(paths.config_dir() / "specs")
        self.presets = PresetStore(paths.config_dir() / "presets")
        self.prompt_library = PromptLibrary(paths.config_dir() / "prompts")
        self.storyboards = StoryboardStore(paths.config_dir() / "storyboards")
        self.mv_skills = MvSkillStore(paths.config_dir() / "mvskills")
        self.media = MediaGuard()
        # ``jobs_root`` is injectable so tests can isolate their data directory
        # without relying on process-wide env vars.
        self.jobs = JobStore(jobs_root if jobs_root is not None else paths.jobs_dir())
        # ``library_root`` is injectable for the same reason as ``jobs_root``.
        self.library = LibraryStore(
            library_root if library_root is not None else paths.library_dir(),
            # A provider, not a snapshot: the settings toggle applies immediately.
            sidecar=settings.sidecar_enabled,
        )
        self.gpu_lock = threading.Lock()
        self.runner = JobRunner(
            store=self.jobs,
            bus=bus,
            gpu_lock=self.gpu_lock,
            engine_provider=self._engine_target,
            env_provider=settings.env_for_engine,
            output_dir_provider=settings.output_dir,
            models_dir_provider=settings.models_dir,
            validation_context_provider=self._job_validation_context,
            prevent_sleep_provider=settings.prevent_sleep,
            notify_provider=settings.notify_enabled,
            notifier=notify.notify,
            taskbar=taskbar.TaskbarProgress(),
            before_render_provider=self._before_render,
            preview_enabled_provider=settings.sampling_preview_enabled,
        )
        self.audio = AudioRunner(
            store=self.jobs,
            bus=bus,
            deps=self.deps,
            settings=settings,
            ffmpeg_provider=lambda: _ffmpeg_for_thumbs(self),
            ffprobe_provider=lambda: _ffprobe_for_ctx(self),
            gpu_lock=self.gpu_lock,
            before_start=self._before_render,
        )
        self.prompts.render_busy = self._render_busy
        self.mv = MvStore(
            paths.mv_dir(),
            output_dir_provider=settings.output_dir,
        )
        self.mvservice = MvService(
            store=self.mv,
            runner=self.runner,
            jobs=self.jobs,
            ffmpeg_provider=lambda: _ffmpeg_for_thumbs(self),
            ffprobe_provider=lambda: _ffprobe_for_ctx(self),
            catalog_provider=lambda: self.models.scan(),
        )
        self.mvservice.reconcile()
        self.director = DirectorStore(
            paths.director_dir(),
            output_dir_provider=settings.output_dir,
        )
        self.directorservice = DirectorService(
            store=self.director,
            runner=self.runner,
            jobs=self.jobs,
            ffmpeg_provider=lambda: _ffmpeg_for_thumbs(self),
            ffprobe_provider=lambda: _ffprobe_for_ctx(self),
            catalog_provider=lambda: self.models.scan(),
            ideogram_ready=self._director_ideogram_ready,
            upscaler_provider=self._director_upscaler,
            prompts=self.prompts,
            bus=bus,
        )
        self.directorservice.reconcile()
        # M3 download centre: resumable model downloads against the configured
        # hub endpoint. Partial files live under the data root, never in the
        # model tree, so a half-downloaded file can never be picked as a model.
        self.downloads = ModelDownloadService(
            bus=bus,
            settings_provider=lambda: settings,
                hardware_provider=self.hardware.get,
            manifest_path=paths.models_manifest_path(),
            incomplete_dir=paths.downloads_dir(),
            concurrency=2,
        )
        self.shutting_down = False

    # -- job runner wiring -----------------------------------------------
    def _engine_target(self) -> dict[str, Any] | None:
        """What the runner should execute for a render."""
        try:
            state = self.engine.public_state()
        except EngineError:
            return None
        active = state.get("active") or {}
        exe = str(active.get("exePath") or "")
        if not exe:
            return None
        version = str(active.get("version") or "")
        caps: dict[str, Any] | None = None
        if version:
            caps = self.engine.cached_capabilities(version)
            if caps is None:
                try:
                    caps = self.engine.capabilities(version)
                except EngineError:
                    caps = None
        preview_args, preview_meta = self._preview_target(caps)
        return {
            "exePath": exe,
            "version": version,
            "prefixArgs": [],
            "previewArgs": preview_args,
            "preview": preview_meta,
        }

    def _preview_target(self, caps: dict[str, Any] | None) -> tuple[list[str], dict[str, Any]]:
        """Choose ``--preview`` / ``--preview-scale`` for the active engine.

        Three failure modes are deliberately avoided here:

        * ``vae`` **aborts the render** when TAEH3 is missing, so it is only
          used after ``find_taeh3()`` proves the file the engine would open;
        * ``on`` lets the engine *download* TAEH3 (9.9 MB from Hugging Face)
          mid-render, which can stall on a restricted network — when the file is
          absent the app asks for ``linear`` instead;
        * a disabled preview must not pay for TAEH3 decoding, so it also asks
          for ``linear`` (the HUD itself has to stay on: it carries ``step n/m``).
        """
        caps = caps or {}
        flags = set(caps.get("flags") or [])
        if "--preview" not in flags:
            return [], {"source": "none", "transport": "none", "fps": 0}
        try:
            enabled = self.settings.sampling_preview_enabled()
        except Exception:  # noqa: BLE001 - a broken setting must not block renders
            enabled = False
        transport = "ansi"
        if enabled:
            try:
                transport = self.settings.sampling_preview_transport()
            except Exception:  # noqa: BLE001
                transport = "ansi"
        if transport == "kitty" and not caps.get("previewKitty"):
            transport = "ansi"

        supports_vae = bool(caps.get("previewVae"))
        if not enabled:
            value, source = ("linear" if supports_vae else "on"), "linear"
        elif supports_vae:
            if find_taeh3(self.settings.model_roots()) is not None:
                value = "vae" + (f":fps={PREVIEW_FPS}" if caps.get("previewFps") else "")
                source = "taeh3"
            else:
                value, source = "linear", "linear"
        else:
            # 0.5.18/0.5.19 only understand ``on|off``; ``on`` is the closest
            # thing to "HUD + whatever preview the engine can draw".
            value, source = "on", "auto"

        # Kitty only ever carries a TAEH3-decoded image; a linear preview has
        # no RGB frame to send, so fall back to half-blocks *before* choosing
        # the scale (Kitty and ANSI need different scales).
        if source != "taeh3":
            transport = "ansi"
        args = ["--preview", value]
        if "--preview-scale" in flags:
            try:
                args += ["--preview-scale", self.settings.preview_scale(transport=transport)]
            except Exception:  # noqa: BLE001 - settings read must not block renders
                args += ["--preview-scale", "3"]
        return args, {
            "source": source,
            "transport": transport,
            "fps": PREVIEW_FPS if source == "taeh3" else 0,
        }

    def preview_info(self) -> dict[str, Any]:
        """Filesystem + capability facts for the preview settings card.

        Deliberately cache-only: bootstrap must not spend 30 s on ``--help``.
        ``None`` means "not probed yet", which the UI renders as "unknown"
        instead of pretending the engine cannot do it.
        """
        try:
            roots = self.settings.model_roots()
        except Exception:  # noqa: BLE001 - bootstrap must not fail on a bad path
            roots = [self.settings.models_dir()]
        taeh3 = find_taeh3(roots)
        version = ""
        try:
            version = str((self.engine.public_state().get("active") or {}).get("version") or "")
        except EngineError:
            version = ""
        caps = self.engine.cached_capabilities(version) if version else None
        try:
            size = taeh3.stat().st_size if taeh3 else 0
        except OSError:
            size = 0
        return {
            "enabled": bool(self.settings.sampling_preview_enabled()),
            "transport": self.settings.sampling_preview_transport(),
            "fps": PREVIEW_FPS,
            "engineVersion": version,
            "engineSupportsVae": bool(caps.get("previewVae")) if caps else None,
            "engineSupportsKitty": bool(caps.get("previewKitty")) if caps else None,
            "taeh3": {
                "available": taeh3 is not None,
                "path": str(taeh3) if taeh3 else "",
                "sizeBytes": size,
            },
            "modelId": TAEH3_MODEL_ID,
        }

    def _serve_engine(self) -> dict[str, Any] | None:
        """Engine target for ``tela serve`` (no ``--help`` capability probe).

        Starting the service must not spend 30 seconds probing capabilities just
        to learn the exe path; serve ignores the render preview flags anyway.
        """
        try:
            state = self.engine.public_state()
        except EngineError:
            return None
        active = state.get("active") or {}
        exe = str(active.get("exePath") or "")
        if not exe:
            return None
        return {"exePath": exe, "version": str(active.get("version") or "")}

    def _render_busy(self) -> bool:
        """Whether a render/audio job is running or queued; local LLM stays unloaded."""
        return (
            bool(self.runner.active_job_id())
            or bool(self.audio.active_job_id())
            or self.jobs.count_queued() > 0
        )

    def _before_render(self) -> None:
        """Release the local prompt model before tela starts on the same GPU."""
        self.prompts.cancel_active("渲染任务开始")
        self.llm.stop_for_render()

    def is_audio_job(self, job_id: str) -> bool:
        try:
            spec = self.jobs.get(job_id).get("spec") or {}
        except JobError:
            return False
        return str(spec.get("kind") or "") in {ASR_KIND, CLONE_KIND}

    def _job_validation_context(self) -> ValidationContext:
        return ValidationContext(
            hardware=self.hardware.get(),
            models=self.models.scan(),
            capabilities=None,
            # No subprocess on the enqueue path: the version string is enough to
            # gate unpruned checkpoints (tela 0.5.21+), and reading it does not
            # shell out to ``tela --help``.
            engine_version=str(self.engine.active_version() or ""),
            serve_running=self.serve.is_running(),
            output_dir=self.settings.output_dir(),
            doctor_models=self._doctor_models(refresh=False),
            downloads=self._download_plan(None),
        )

    def _download_plan(self, spec: dict[str, Any] | None) -> dict[str, Any] | None:
        """Manifest-based download plan for a spec, or ``None`` when unavailable.

        Only used to turn "model missing" into a one-click download; a broken or
        absent manifest must never block validation, so every failure is silent.
        """
        try:
            manifest = self.downloads.manifest()
        except Exception:  # pragma: no cover - manifest is static, but stay safe
            return None
        if spec is None:
            spec = {"mode": DEFAULT_MODE}
        return missing_for_spec(spec, manifest, self.settings.models_dir())

    def _director_ideogram_ready(self) -> bool:
        roles = (self.models.scan() or {}).get("roles") or {}
        return any(
            isinstance(entry, dict) and entry.get("modelFamily") == "ideogram4"
            for entry in (roles.get("diffusion") or [])
        )

    def _director_upscaler(self) -> tuple[str, str]:
        roles = (self.models.scan() or {}).get("roles") or {}
        upscale = [
            entry
            for entry in (roles.get("upscale") or [])
            if isinstance(entry, dict)
            and "relayvsr" in str(entry.get("name") or "").lower()
            and "x2" in str(entry.get("name") or "").lower()
        ]
        vaes = [
            entry
            for entry in (roles.get("vae") or [])
            if isinstance(entry, dict)
            and "relayvsr" in str(entry.get("name") or "").lower()
            and "x2" in str(entry.get("name") or "").lower()
        ]
        return (
            str((upscale[0] if upscale else {}).get("path") or ""),
            str((vaes[0] if vaes else {}).get("path") or ""),
        )

    def serve_options(self) -> dict[str, Any]:
        """Everything the service console needs to render its start form.

        Kept in one place so the page never re-implements "which checkpoints are
        loadable" or "where are the engine presets".
        """
        catalog = self.models.scan()
        version = self.engine.active_version()
        # Unpruned Comfy-Org checkpoints need 0.5.21's load-time AdaLN
        # projection; on an older (rolled-back) engine they cannot start serve.
        engine_supports_unpruned = not version or version_key(version) >= (0, 5, 21)
        checkpoints: list[dict[str, Any]] = []
        for item in (catalog.get("roles") or {}).get("diffusion") or []:
            if item.get("modelFamily") == "ideogram4":
                # `tela serve` console is the H3 pipeline; Ideogram has no serve
                # path yet, so do not offer a checkpoint it would reject.
                continue
            if item.get("engineLoadable") is False:
                continue
            layout = str(item.get("ditLayout") or "")
            if layout == DIT_LAYOUT_UNPRUNED and not engine_supports_unpruned:
                continue
            checkpoints.append(
                {
                    "name": str(item.get("name") or ""),
                    "path": str(item.get("path") or ""),
                    "quant": str(item.get("quant") or ""),
                    "sizeBytes": int(item.get("sizeBytes") or 0),
                    "layout": layout,
                    "loadable": True,
                }
            )
        checkpoints.sort(key=lambda entry: entry["name"].lower())

        loras: list[dict[str, Any]] = []
        for item in (catalog.get("roles") or {}).get("lora") or []:
            loras.append(
                {
                    "name": str(item.get("name") or ""),
                    "path": str(item.get("path") or ""),
                    "quant": str(item.get("quant") or ""),
                    "sizeBytes": int(item.get("sizeBytes") or 0),
                }
            )

        engine = self._engine_target()
        presets: list[dict[str, str]] = []
        if engine:
            try:
                presets_root = Path(str(engine["exePath"])).parent.parent / "presets"
                for path in sorted(presets_root.glob("*.txt")):
                    presets.append({"name": path.stem, "path": str(path)})
            except OSError:
                presets = []

        capabilities = self.engine.cached_capabilities(version) if version else None
        supports_serve: bool | None = None
        if capabilities and capabilities.get("subcommands"):
            supports_serve = "serve" in (capabilities.get("subcommands") or [])

        default_checkpoint = ""
        for entry in checkpoints:
            if entry["loadable"]:
                default_checkpoint = entry["path"]
                break
        if not default_checkpoint and checkpoints:
            default_checkpoint = checkpoints[0]["path"]

        return {
            "checkpoints": checkpoints,
            "loras": loras,
            "presets": presets,
            "defaults": {
                "checkpoint": default_checkpoint,
                "port": self.settings.serve_port(),
                "crf": 16,
                "pixFmt": "yuv420p",
                "preloadCodecs": True,
                "allowLan": self.settings.serve_allow_lan(),
            },
            "engine": {
                "version": str(version or ""),
                "exePath": str((engine or {}).get("exePath") or ""),
                "supportsServe": supports_serve,
            },
            "modelsDir": str(self.settings.models_dir()),
            "lanAddresses": lan_addresses(),
            "renderBusy": bool(self.runner.active_job_id()),
            "queueBusy": self.jobs.count_queued() > 0,
            "engineBusy": self.service.busy,
        }

    def _doctor_models(self, *, refresh: bool = True) -> dict[str, Any] | None:
        """Doctor's ``models`` block, or ``None`` when it is unavailable.

        Only used to confirm which fixed filenames the engine will open. A
        failure here must never block a render, so every error degrades to
        ``None`` (the rule then simply cannot run).

        ``refresh=False`` is for the job-submission path: enqueueing must not
        spawn a ``tela doctor`` subprocess. It therefore reads the *fresh* cached
        verdict only — an expired one is treated as unknown, so a stale result
        can never block a job whose files are present. The HTTP validate path may
        refresh, and it already runs in a threadpool.
        """
        try:
            data = self.doctor.get() if refresh else self.doctor.fresh_cached()
        except Exception:  # pragma: no cover - doctor is best effort
            return None
        if not isinstance(data, dict) or not data.get("available"):
            return None
        models = data.get("models")
        return models if isinstance(models, dict) and models.get("dir") else None

    # -- model root consistency ------------------------------------------
    def _models_scan(self, refresh: bool = False) -> dict[str, Any]:
        """Scan the model root the runner will actually read."""
        return self.models.scan(refresh)

    def effective_models_state(self) -> dict[str, Any]:
        """Lead check for models, aligned between the overview and the assets page.

        ``tela doctor`` resolves models relative to its own working directory
        (the job folder under the data root), so its verdict can describe a
        nonexistent tree while the app actually injects ``TELA_MODELS``. The
        catalog scans exactly that injected root, so it is the source of truth.
        """
        catalog = self._models_scan()
        roles = catalog.get("roles") or {}
        # The catalog merges a borrowed root (ComfyUI) so the dropdown can list
        # its checkpoints, but the engine reads text encoder / VAE by fixed name
        # from the primary root only. Readiness must therefore be judged on
        # primary-root entries, or the overview would claim "ready" for a setup
        # that is guaranteed to fail at load time.
        def _primary(role: str) -> list[dict[str, Any]]:
            return [item for item in (roles.get(role) or []) if item.get("isPrimary")]

        diffusion = _primary("diffusion")
        text_items = _primary("text_encoder")
        vae_items = _primary("vae")
        text = bool(text_items)
        vae = bool(vae_items)
        families = sorted(
            {str(item.get("modelFamily") or "h3") for item in diffusion}
        )
        # Readiness is per family: a root holding only Ideogram weights plus
        # the Qwen3-VL-8B encoder and Flux.2 VAE is ready for `ideogram`, not
        # for H3.
        ideogram_text = any("qwen3vl_8b" in str(item.get("name") or "").lower() for item in text_items)
        ideogram_vae = any(
            "flux2" in str(item.get("name") or "").lower()
            and "vae" in str(item.get("name") or "").lower()
            for item in vae_items
        )
        h3_video_vae = any(
            "video" in str(item.get("name") or "").lower()
            and "vae" in str(item.get("name") or "").lower()
            for item in vae_items
        )
        # `h3Ready` mirrors doctor's H3 completeness (including the video VAE),
        # while the legacy `ready` flag keeps its broader diffusion+text
        # behavior for existing callers/tests.
        h3_ready = any(family != "ideogram4" for family in families) and text and h3_video_vae
        legacy_ready = any(family != "ideogram4" for family in families) and text
        ideogram_ready = "ideogram4" in families and ideogram_text and ideogram_vae
        return {
            "root": str(catalog.get("root") or ""),
            "roots": list(catalog.get("roots") or []),
            "exists": bool(catalog.get("exists")),
            "diffusionCopies": len(diffusion),
            "textEncoder": text,
            "vae": vae,
            "families": families,
            "h3Ready": h3_ready,
            "ideogramReady": ideogram_ready,
            "ideogramText": ideogram_text,
            "ideogramVae": ideogram_vae,
            "ready": legacy_ready or ideogram_ready,
            "source": "catalog",
        }


PAGE_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; media-src 'self' blob:; font-src 'self' data:; "
    "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
)

def _env_number(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        log.warning("ignoring invalid %s=%r, using %s", name, raw, default)
        return default


def _apply_security_headers(response: Response, path: str, *, html: bool = False) -> Response:
    """补上安全响应头；每个 return 都要经过这里。

    401 口令页与 303 跳转以前在 early return 上直接返回，于是两者都绕过了
    这个代码块：口令页既没有 CSP 也没有 ``X-Frame-Options: DENY``——而它正是
    诱导用户「把口令拼进 URL」的页面，最该防点击劫持；303 存在的意义是让
    ``?k=`` 不进历史记录，缺 ``Referrer-Policy: no-referrer`` 就漏了另一半。
    """
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault(
        "Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()"
    )
    if html or path == "/" or path.endswith(".html"):
        response.headers.setdefault("Content-Security-Policy", PAGE_CSP)
        response.headers.setdefault("Cache-Control", "no-store")
    elif path.startswith("/assets/"):
        response.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
    return response


def _read_storyboard_import(raw_path: str) -> list[dict[str, Any]]:
    """Read a user-picked JSON file and return the sanitized shot list.

    Deliberately *not* routed through ``/api/media/preview``: ``MediaGuard``
    only serves decodable image/video/audio to ``<img>``/``<video>``, and
    widening its allow-list to cover JSON would make the media route a general
    file reader.

    SECURITY: this reads an arbitrary absolute path, exactly like the existing
    ``/api/fs/pick``, ``/api/fs/probe``, ``/api/fs/reveal`` and ``/api/fs/open``
    endpoints — all authenticated by the same session cookie plus the Origin
    check. The app deliberately lets the user pick any file, so there is no
    path-root jail here. Adding one would break legitimate imports from another
    drive or network share and would not add security (the user already picked
    that path through the native dialog). The only restrictions are the ones
    that matter for correctness: ``.json`` suffix, ``is_file()``, and
    ``MAX_STORYBOARD_BYTES``.
    """
    text = str(raw_path or "").strip()
    if not text:
        raise StoryboardError("请先选择一个 storyboard.json 文件", "STORYBOARD_IMPORT_INVALID")
    target = Path(os.path.expandvars(os.path.expanduser(text)))
    if not target.is_file():
        raise StoryboardError(f"找不到文件：{target}", "STORYBOARD_IMPORT_INVALID")
    if target.suffix.lower() != ".json":
        raise StoryboardError(
            "只接受 .json 文件（内容是 tela render --shots 的镜头数组，或导出的故事板文档）",
            "STORYBOARD_IMPORT_INVALID",
        )
    try:
        size = target.stat().st_size
    except OSError as exc:
        raise StoryboardError(f"无法读取文件：{exc}", "STORYBOARD_IMPORT_INVALID") from exc
    if size > MAX_STORYBOARD_BYTES:
        raise StoryboardError(
            f"文件过大（{size // 1024} KB，上限 {MAX_STORYBOARD_BYTES // 1024 // 1024} MB）",
            "STORYBOARD_IMPORT_INVALID",
        )
    try:
        # ``utf-8-sig`` accepts a BOM-prefixed file without leaving \ufeff in the
        # first character position, which would break ``json.loads``.
        body = target.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise StoryboardError(f"无法以 UTF-8 读取文件：{exc}", "STORYBOARD_IMPORT_INVALID") from exc
    try:
        parsed = json.loads(body)
    except ValueError as exc:
        raise StoryboardError(f"不是合法的 JSON：{exc}", "STORYBOARD_IMPORT_INVALID") from exc
    if isinstance(parsed, list):
        raw_shots: list[Any] = parsed
    elif isinstance(parsed, dict) and isinstance(parsed.get("shots"), list):
        # An exported board document: the shot list lives under ``shots``.
        raw_shots = parsed["shots"]
    else:
        raise StoryboardError(
            "文件格式不对：需要镜头数组（tela --shots 格式），或含 shots 数组的故事板文档",
            "STORYBOARD_IMPORT_INVALID",
        )
    shots, _issues = normalize_shots(raw_shots)
    if not shots:
        raise StoryboardError("文件里没有可用的镜头", "STORYBOARD_IMPORT_EMPTY")
    return shots


def create_app(ctx: AppContext) -> FastAPI:
    app = FastAPI(
        title="Tela Desktop Local API",
        version=__version__,
        docs_url="/api/docs" if ctx.dev else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if ctx.dev else None,
    )
    allowed_origins = {
        f"http://127.0.0.1:{ctx.port}",
        f"http://localhost:{ctx.port}",
    }
    # 局域网部署：绑定地址本身就是「同源」的一部分，先放行它。
    # 否则 --host 0.0.0.0 之后第一次用 http://192.168.1.6:8800 打开会得到
    # 一个笼统的 403 CSRF_ORIGIN，主打功能开箱不可用，还得先猜出环境变量。
    # 仍然是固定地址列表（不是「Origin 与 Host 相等就放行」），所以 DNS
    # rebinding 那类 Origin==Host 的请求依旧过不去。
    bind_origin_list = bind_origins(ctx.bind_host, ctx.port)
    allowed_origins.update(bind_origin_list)
    # 额外放行显式配置的来源（逗号分隔，如 http://192.168.1.6:8800）
    for _origin in os.environ.get("TELA_ALLOW_ORIGINS", "").split(","):
        _origin = _origin.strip().rstrip("/")
        if _origin:
            allowed_origins.add(_origin)
    suggested_origin = (bind_origin_list or [f"http://127.0.0.1:{ctx.port}"])[0]

    # 局域网部署：一层访问口令。非回环绑定强制要求口令（没有就自动生成并
    # 持久化），回环绑定默认不启用。判定细节都在 app/auth.py。
    access_secret = (
        ctx.access_secret
        if ctx.access_secret is not None
        else resolve_access_secret(bind_host=ctx.bind_host, store=ctx.secrets)
    )
    gate = AccessGate(
        secret=access_secret,
        throttle=AccessThrottle(
            max_failures=_env_number("TELA_ACCESS_MAX_FAILURES", ACCESS_MAX_FAILURES),
            lockout=_env_number("TELA_ACCESS_LOCKOUT", ACCESS_LOCKOUT_SECONDS),
            delay=_env_number("TELA_ACCESS_DELAY", ACCESS_FAILURE_DELAY),
        ),
    )
    session = SessionAuth(ctx.token)

    @app.on_event("startup")
    async def _bind_event_loop() -> None:
        import asyncio

        ctx.bus.bind_loop(asyncio.get_running_loop())
        # A crash or a kill leaves jobs in ``running``; report them as
        # ``interrupted`` instead of pretending they are still alive.
        try:
            recovered = await run_in_threadpool(ctx.jobs.recover)
        except Exception:  # pragma: no cover - recovery is best effort
            log.exception("job recovery failed")
        else:
            if recovered:
                log.info("marked %s interrupted job(s): %s", len(recovered), ", ".join(recovered))
        # Index what already exists so the library is usable on first visit.
        try:
            stats = await run_in_threadpool(_scan_library, ctx)
        except Exception:  # pragma: no cover - indexing never blocks startup
            log.exception("library scan failed")
        else:
            if any(stats.values()):
                log.info("library scan: %s", stats)

    @app.on_event("shutdown")
    async def _stop_runner() -> None:
        await run_in_threadpool(lambda: ctx.runner.shutdown(timeout=10.0))
        await run_in_threadpool(lambda: ctx.audio.shutdown(timeout=10.0))
        # The service process holds VRAM and a port; never leave it orphaned.
        await run_in_threadpool(ctx.serve.shutdown)
        # Model downloads keep their .part files on disk, so stopping the
        # workers is enough: the next launch offers to resume them.
        ctx.downloads.close()
        ctx.app_update.close()

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        origin = request.headers.get("origin")
        is_api = path.startswith("/api")
        if request.method == "OPTIONS":
            return _apply_security_headers(Response(status_code=204), path)

        granted_by_query = False
        gate_passed = False
        # 回环来源在「局域网绑定」下不受口令门约束：能连到 127.0.0.1 的就是
        # 这台机器，而它的操作者本来就能读到单实例文件里的会话令牌——口令门
        # 是给局域网里别的设备设的。绑定回环时口令门照旧对所有来源生效
        # （显式设了 TELA_SHARED_SECRET 就是要求本机也过一遍，与现状一致）。
        local_trusted = is_loopback_request(request) and not is_loopback(ctx.bind_host)
        if gate.enabled and not local_trusted:
            client_key = request.client.host if request.client else ""
            # 探活接口不参与锁定：它不校验口令，被同一个来源的失败尝试连坐会让
            # 外部监控误判「服务挂了」。
            locked = gate.throttle.locked_for(client_key) if path != "/api/health" else 0.0
            if locked > 0:
                retry_after = str(int(locked) + 1)
                return _apply_security_headers(
                    JSONResponse(
                        _error_payload(
                            "ACCESS_LOCKED",
                            "口令尝试过于频繁，请稍后再试",
                            f"{retry_after}s 后重试",
                        ),
                        status_code=_status_for("ACCESS_LOCKED"),
                        headers={"Retry-After": retry_after},
                    ),
                    path,
                )

            # ?k= 只对页面生效：API 路径上的 query 会进访问日志、代理日志和
            # Referer，而且只有页面会把它换成 cookie，放在 API 上只会得到一次性、
            # 与其他客户端不一致的授权。脚本用 X-Tela-Access 头，浏览器用 cookie。
            given = "" if is_api else request.query_params.get("k", "")
            access_header = request.headers.get("x-tela-access", "") if is_api else ""
            granted_by_query = gate.secret_matches(given)
            granted_by_header = gate.secret_matches(access_header)
            cookie_granted = gate.cookie_matches(request.cookies.get(ACCESS_COOKIE, ""))
            gate_passed = granted_by_query or granted_by_header or cookie_granted
            if not gate_passed:
                # 只有真的递了口令才算一次尝试：空手打开页面不该计入失败。
                if given or access_header:
                    gate.throttle.record_failure(client_key)
                    if gate.throttle.delay:
                        await asyncio.sleep(gate.throttle.delay)
                if is_api and path != "/api/health":
                    return _apply_security_headers(
                        JSONResponse(
                            _error_payload(
                                "ACCESS_DENIED",
                                "缺少局域网访问口令",
                                "API 不接受 ?k=：请先访问首页换取 cookie，或带 X-Tela-Access 头",
                            ),
                            status_code=_status_for("ACCESS_DENIED"),
                        ),
                        path,
                    )
                if not is_api:
                    return _apply_security_headers(
                        HTMLResponse(
                            access_page_html(
                                request.headers.get("host", ""),
                                request.headers.get("x-forwarded-proto", ""),
                            ),
                            status_code=401,
                        ),
                        path,
                        html=True,
                    )
            elif given or access_header:
                gate.throttle.reset(client_key)
        # 会话 cookie 只发给「本机」或「过了口令门」的请求：其余来源一旦拿到
        # 会话凭据就等于拿到了整套 API（文件浏览、启动渲染、改设置）。
        may_issue_session = is_loopback_request(request) or gate_passed
        request.state.access_granted = gate_passed

        if origin and origin not in allowed_origins:
            if not (ctx.dev and origin.startswith("http://localhost:")):
                return _apply_security_headers(
                    JSONResponse(
                        _error_payload(
                            "CSRF_ORIGIN",
                            "请求来源不被允许",
                            f"{origin} 不在白名单；本实例请用 {suggested_origin} 打开，"
                            "其他地址需加入 TELA_ALLOW_ORIGINS（逗号分隔）",
                        ),
                        status_code=403,
                    ),
                    path,
                )

        if not ctx.dev and path.startswith("/api") and path != "/api/health":
            cookie = request.cookies.get(SESSION_COOKIE)
            header = request.headers.get("x-tela-token")
            if not session.accepts(cookie, header or ""):
                return _apply_security_headers(
                    JSONResponse(
                        _error_payload("AUTH_REQUIRED", "缺少会话凭证，请从应用内访问"),
                        status_code=_status_for("AUTH_REQUIRED"),
                    ),
                    path,
                )

        response = await call_next(request)

        if granted_by_query and gate.enabled:
            # 首次带口令访问成功后立刻换成 cookie，并把地址栏里的 ?k= 去掉。
            response.set_cookie(
                ACCESS_COOKIE, gate.cookie_value, httponly=True, samesite="lax", path="/"
            )
            if path in {"/", "/index.html"}:
                redirect = RedirectResponse(url="/", status_code=303)
                redirect.set_cookie(
                    ACCESS_COOKIE, gate.cookie_value, httponly=True, samesite="lax", path="/"
                )
                if not ctx.dev and may_issue_session:
                    redirect.set_cookie(
                        SESSION_COOKIE,
                        session.cookie_value(),
                        httponly=True,
                        samesite="strict",
                        path="/",
                    )
                return _apply_security_headers(redirect, path, html=True)

        if may_issue_session and (not is_api or path in {"/", "/index.html"}):
            # cookie 里放的是会话令牌的派生值，不是令牌本身：令牌明文落盘在
            # 单实例文件里，从 cookie 反推不出令牌；但 cookie 本身就是凭据，
            # 泄露后果与泄露令牌等同。
            response.set_cookie(
                SESSION_COOKIE,
                session.cookie_value(),
                httponly=True,
                samesite="strict",
                path="/",
            )
        return _apply_security_headers(response, path)

    @app.exception_handler(EngineError)
    async def engine_error_handler(_request: Request, exc: EngineError):
        return JSONResponse(_error_payload(exc.code, exc.message, exc.detail), status_code=_status_for(exc.code))

    @app.exception_handler(UpdateError)
    async def update_error_handler(_request: Request, exc: UpdateError):
        return JSONResponse(_error_payload(exc.code, exc.message, exc.detail), status_code=_status_for(exc.code))

    @app.exception_handler(ServeError)
    async def serve_error_handler(_request: Request, exc: ServeError):
        return JSONResponse({"error": exc.as_dict()}, status_code=_status_for(exc.code))

    @app.exception_handler(DependencyError)
    async def dependency_error_handler(_request: Request, exc: DependencyError):
        return JSONResponse(
            _error_payload(exc.code, exc.message, exc.detail),
            status_code=_status_for(exc.code),
        )

    @app.exception_handler(LlmError)
    async def llm_error_handler(_request: Request, exc: LlmError):
        return JSONResponse(
            _error_payload(exc.code, exc.message, exc.detail),
            status_code=_status_for(exc.code),
        )

    @app.exception_handler(MvError)
    async def mv_error_handler(_request: Request, exc: MvError):
        return JSONResponse(
            _error_payload(exc.code, exc.message, exc.detail),
            status_code=_status_for(exc.code),
        )

    @app.exception_handler(MvPromptError)
    async def mv_prompt_error_handler(_request: Request, exc: MvPromptError):
        return JSONResponse(
            _error_payload(exc.code, exc.message, exc.detail),
            status_code=_status_for(exc.code),
        )

    @app.exception_handler(DirectorError)
    async def director_error_handler(_request: Request, exc: DirectorError):
        return JSONResponse(
            _error_payload(exc.code, exc.message, exc.detail),
            status_code=_status_for(exc.code),
        )

    @app.exception_handler(SpecError)
    async def spec_error_handler(_request: Request, exc: SpecError):
        return JSONResponse(_error_payload(exc.code, exc.message, ""), status_code=400)

    @app.exception_handler(DraftError)
    async def draft_error_handler(_request: Request, exc: DraftError):
        return JSONResponse(
            _error_payload(exc.code, exc.message, ""), status_code=_status_for(exc.code)
        )

    @app.exception_handler(PresetError)
    async def preset_error_handler(_request: Request, exc: PresetError):
        return JSONResponse(
            _error_payload(exc.code, exc.message, ""), status_code=_status_for(exc.code)
        )

    @app.exception_handler(PromptLibraryError)
    async def prompt_library_error_handler(_request: Request, exc: PromptLibraryError):
        return JSONResponse(
            _error_payload(exc.code, exc.message, ""), status_code=_status_for(exc.code)
        )

    @app.exception_handler(StoryboardError)
    async def storyboard_error_handler(_request: Request, exc: StoryboardError):
        return JSONResponse(
            _error_payload(exc.code, exc.message, ""), status_code=_status_for(exc.code)
        )

    @app.exception_handler(RefModError)
    async def refmod_error_handler(_request: Request, exc: RefModError):
        return JSONResponse(
            _error_payload(exc.code, exc.message, ""), status_code=_status_for(exc.code)
        )

    @app.exception_handler(TutorialError)
    async def tutorial_error_handler(_request: Request, exc: TutorialError):
        return JSONResponse(
            _error_payload(exc.code, exc.message, exc.detail), status_code=_status_for(exc.code)
        )

    @app.exception_handler(JobError)
    async def job_error_handler(_request: Request, exc: JobError):
        return JSONResponse(
            _error_payload(exc.code, exc.message, exc.detail), status_code=_status_for(exc.code)
        )

    @app.exception_handler(DownloadServiceError)
    async def download_error_handler(_request: Request, exc: DownloadServiceError):
        return JSONResponse(
            _error_payload(exc.code, exc.message, exc.detail), status_code=_status_for(exc.code)
        )

    @app.exception_handler(ModelFileError)
    async def model_file_error_handler(_request: Request, exc: ModelFileError):
        return JSONResponse(
            _error_payload(exc.code, exc.message, exc.detail), status_code=_status_for(exc.code)
        )

    @app.exception_handler(ModelPrefsError)
    async def model_prefs_error_handler(_request: Request, exc: ModelPrefsError):
        return JSONResponse(
            _error_payload(exc.code, exc.message, exc.detail), status_code=_status_for(exc.code)
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(_request: Request, exc: StarletteHTTPException):
        detail = exc.detail
        if not isinstance(detail, str):
            detail = json.dumps(detail, ensure_ascii=False)
        return JSONResponse(
            _error_payload("HTTP_ERROR", detail or "请求失败", ""),
            status_code=exc.status_code,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(_request: Request, exc: RequestValidationError):
        return JSONResponse(
            _error_payload("VALIDATION", "请求参数不合法", str(exc)),
            status_code=422,
        )

    @app.exception_handler(Exception)
    async def unhandled_handler(_request: Request, exc: Exception):
        log.exception("unhandled API error")
        return JSONResponse(
            _error_payload("INTERNAL", "发生未预期的错误", str(exc)), status_code=500
        )

    # ------------------------------------------------------------------
    # basics
    # ------------------------------------------------------------------
    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "ok": True,
            "app": "TelaDesktop",
            "version": __version__,
            "pid": os.getpid(),
            "port": ctx.port,
            "uptimeS": round(time.time() - STARTED_AT, 1),
            "dev": ctx.dev,
        }

    @app.get("/api/bootstrap")
    async def bootstrap(request: Request) -> dict[str, Any]:
        hardware = ctx.hardware.get()
        settings_public = ctx.settings.public()
        engine_state = ctx.engine.public_state()
        doctor = ctx.doctor.cached()
        # The overview reads the cached doctor at first paint; without this the
        # model row stays empty until someone presses 运行体检.
        if not doctor:
            try:
                doctor = await run_in_threadpool(ctx.doctor.get)
            except Exception:  # pragma: no cover - doctor is best effort
                log.exception("doctor probe failed during bootstrap")
                doctor = None
        models_state = await run_in_threadpool(ctx.effective_models_state)
        # Same rule as /api/system/doctor: a cached verdict that contradicts the
        # filesystem is more likely stale than correct, so re-run it once.
        if doctor:
            cached_models = doctor.get("models") or {}
            cached_ready = bool(cached_models.get("checkpoints")) and bool(
                cached_models.get("textEncoder")
            )
            if cached_ready != bool(models_state.get("ready")):
                try:
                    doctor = await run_in_threadpool(ctx.doctor.get, True)
                except Exception:  # pragma: no cover - doctor is best effort
                    log.exception("doctor refresh failed during bootstrap")
        settings_data = settings_public.get("settings", {})
        ui = settings_data.get("ui", {}) if isinstance(settings_data, dict) else {}
        preview_state = ctx.preview_info()
        # 访问状态摘要：向导首屏就要知道「这台实例绑在哪、局域网从哪访问、
        # 口令是不是强制」。这里**不含口令明文**——口令只走
        # GET /api/system/access（那是唯一会泄露明文的地方）。
        granted = bool(getattr(request.state, "access_granted", False))
        access = access_summary(
            bind_host=ctx.bind_host,
            port=ctx.port,
            gate=gate,
            store=ctx.secrets,
            secret_visible=is_loopback_request(request) or granted,
        )
        return {
            "app": {
                "name": "Tela Desktop",
                "version": __version__,
                "pid": os.getpid(),
                "port": ctx.port,
                "dev": ctx.dev,
                "startedAt": STARTED_AT,
                "dataRoot": str(paths.data_root()),
                "externalEngine": ctx.external_engine,
            },
            "hardware": hardware,
            "engine": engine_state,
            "preview": preview_state,
            "engineInstall": ctx.service.snapshot(),
            "deps": await run_in_threadpool(ctx.deps.public),
            "depInstall": ctx.depservice.snapshot(),
            "settings": settings_public,
            "doctor": {
                "available": bool(doctor and doctor.get("available")),
                "ok": bool(doctor and doctor.get("ok")),
                "ranAt": doctor.get("ranAt") if doctor else None,
                # Drop doctor's own "models missing" complaint when the catalog
                # can see the files: otherwise the overview shows an error toast
                # (or the checklist warning) for a root that is actually ready.
                "issues": [
                    issue
                    for issue in ((doctor.get("issues") if doctor else None) or [])
                    if not (
                        models_state.get("ready")
                        and issue.get("code") in {"MODELS_MISSING"}
                    )
                ],
                "checks": _models_check_merged(
                    (doctor.get("checks") if doctor else None) or [],
                    (doctor.get("models") if doctor else None) or {},
                    models_state,
                ),
                "models": {
                    "dir": models_state.get("root"),
                    "checkpoints": [{}] * int(models_state.get("diffusionCopies") or 0),
                    "textEncoder": bool(models_state.get("textEncoder")),
                    "videoVae": bool(models_state.get("vae")),
                    "ready": bool(models_state.get("ready")),
                    "source": "catalog",
                    "families": list(models_state.get("families") or []),
                    "h3Ready": bool(models_state.get("h3Ready")),
                    "ideogramReady": bool(models_state.get("ideogramReady")),
                    "ideogramText": bool(models_state.get("ideogramText")),
                    "ideogramVae": bool(models_state.get("ideogramVae")),
                },
            },
            "firstRun": not bool(ui.get("onboarded")),
            "access": access,
            "features": {
                # M2 adds the asset catalog; downloads/serve arrive with the
                # service console (M6 platform milestone).
                "generation": True,
                "workbench": True,
                "queue": True,
                "library": True,
                "models": True,
                "downloads": True,
                "serve": True,
                "engineManagement": not ctx.external_engine,
            },
        }

    @app.get("/api/system/hardware")
    async def system_hardware(refresh: bool = False) -> dict[str, Any]:
        return await run_in_threadpool(ctx.hardware.get, refresh)

    @app.get("/api/system/doctor")
    async def system_doctor(refresh: bool = False) -> dict[str, Any]:
        data = await run_in_threadpool(ctx.doctor.get, refresh)
        catalog_state = await run_in_threadpool(ctx.effective_models_state)
        # If doctor disagrees with what is plainly on disk, re-run it once before
        # reporting. The usual cause is a cached verdict from before the files
        # (or the path) were in place, and showing "文本编码器缺失" for a root that
        # clearly has one is worse than paying ~250 ms for a fresh answer.
        cached_models = data.get("models") or {}
        cached_doctor_ready = bool(cached_models.get("checkpoints")) and bool(
            cached_models.get("textEncoder")
        )
        if not refresh and cached_doctor_ready != bool(catalog_state.get("ready")):
            data = await run_in_threadpool(ctx.doctor.get, True)
        return _with_models_check(data, catalog_state)

    @app.get("/api/system/ports")
    async def system_ports(port: int = 8765) -> dict[str, Any]:
        free = _port_free(port)
        return {"port": port, "free": free, "inUse": not free}

    @app.get("/api/system/access")
    async def system_access(request: Request) -> dict[str, Any]:
        """绑定地址、局域网地址与访问口令。

        口令只对「本机」或「过了口令门」的请求可见：远端未授权的客户端拿不到
        这个端点（它和其它 ``/api/*`` 一样要会话凭据），过了门的人本来就知道口令。

        形状由 ``app/auth.py`` 的 ``access_state()`` 定义，这里只做序列化。
        """
        granted = bool(getattr(request.state, "access_granted", False))
        return access_state(
            bind_host=ctx.bind_host,
            port=ctx.port,
            gate=gate,
            store=ctx.secrets,
            secret_visible=is_loopback_request(request) or granted,
        )

    # ------------------------------------------------------------------
    # tela serve console
    # ------------------------------------------------------------------
    @app.get("/api/serve")
    async def serve_state() -> dict[str, Any]:
        return {
            "serve": ctx.serve.status(),
            "options": await run_in_threadpool(ctx.serve_options),
        }

    @app.post("/api/serve/start")
    async def serve_start(payload: ServeStartPayload) -> dict[str, Any]:
        if ctx.service.busy:
            raise ServeError("SERVE_BUSY", "引擎正在更新，暂不能启动 tela serve")
        if ctx.runner.active_job_id() or ctx.jobs.count_queued() > 0:
            raise ServeError(
                "SERVE_RENDER_BUSY",
                "有渲染任务正在运行或排队",
                "serve 与本地渲染会争抢显存；请先等待队列清空，或在队列中取消任务。",
            )
        options = payload.model_dump()
        return {"serve": await run_in_threadpool(lambda: ctx.serve.start(options))}

    @app.post("/api/serve/stop")
    async def serve_stop() -> dict[str, Any]:
        return {"serve": await run_in_threadpool(ctx.serve.stop)}

    @app.post("/api/serve/free")
    async def serve_free() -> dict[str, Any]:
        result = await run_in_threadpool(ctx.serve.free)
        return {
            "free": {
                "ok": result["ok"],
                "before": result["before"],
                "after": result["after"],
                "freedMb": result["freedMb"],
                "raw": result.get("raw"),
            },
            "serve": result["serve"],
        }

    @app.get("/api/serve/log")
    async def serve_log(lines: int = 300) -> dict[str, Any]:
        return {"log": await run_in_threadpool(ctx.serve.log_tail, lines)}

    @app.post("/api/system/open-external")
    async def open_external(payload: OpenPayload) -> dict[str, Any]:
        url = (payload.url or "").strip()
        if not url.lower().startswith(("http://", "https://")):
            raise HTTPException(status_code=400, detail="仅允许打开 http(s) 链接")
        ok = webbrowser.open(url)
        return {"ok": bool(ok), "url": url}

    # ------------------------------------------------------------------
    # video tutorials（内置资源：清单 + 抖音二维码）
    # ------------------------------------------------------------------
    @app.get("/api/tutorials")
    async def tutorials_list() -> dict[str, Any]:
        items = await run_in_threadpool(load_tutorials)
        return {
            "tutorials": [
                {
                    "id": item["id"],
                    "title": item["title"],
                    "url": item["url"],
                    "imageUrl": f"/api/tutorials/{item['id']}/qr",
                }
                for item in items
            ]
        }

    @app.get("/api/tutorials/{tutorial_id}/qr")
    async def tutorial_qr(tutorial_id: str) -> Response:
        items = await run_in_threadpool(load_tutorials)
        match = next((item for item in items if item["id"] == tutorial_id), None)
        if match is None:
            raise TutorialError("教程不存在", code="TUTORIAL_IMAGE_NOT_FOUND", detail=tutorial_id[:80])
        target = await run_in_threadpool(tutorial_image_path, match["image"])
        response = FileResponse(target, media_type="image/png")
        # Bundled, immutable content. ``private`` keeps it out of shared caches
        # in LAN mode; the session cookie already gates the route.
        response.headers["Cache-Control"] = "private, max-age=3600"
        return response

    @app.get("/api/logs/tail")
    async def logs_tail(file: str = "", lines: int = 200) -> dict[str, Any]:
        logs_dir = paths.logs_dir().resolve()
        if file:
            target = (logs_dir / file).resolve()
            if logs_dir not in target.parents:
                raise HTTPException(status_code=403, detail="非法的日志路径")
        else:
            candidates = sorted(logs_dir.glob("app-*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
            if not candidates:
                return {"file": "", "lines": []}
            target = candidates[0]
        text = await run_in_threadpool(tail_text, target, max(1, min(lines, 2000)))
        return {
            "file": target.name,
            "path": str(target),
            "lines": text.splitlines(),
            "sizeBytes": target.stat().st_size if target.is_file() else 0,
        }

    @app.post("/api/system/diagnostics")
    async def diagnostics(payload: DiagnosticsPayload | None = None) -> dict[str, Any]:
        options = payload or DiagnosticsPayload()
        target = await run_in_threadpool(_build_diagnostics, ctx, options)
        return {"path": str(target), "sizeBytes": target.stat().st_size, "createdAt": now_iso()}

    # ------------------------------------------------------------------
    # engine
    # ------------------------------------------------------------------
    @app.get("/api/engine")
    async def engine_state() -> dict[str, Any]:
        state = await run_in_threadpool(ctx.engine.public_state)
        return {"engine": state, "install": ctx.service.snapshot()}

    @app.post("/api/engine/check")
    async def engine_check(payload: CheckPayload | None = None) -> dict[str, Any]:
        force = bool((payload or CheckPayload()).force)
        result = await run_in_threadpool(ctx.engine.check_update, force)
        return {"check": result}

    @app.post("/api/engine/install")
    async def engine_install(payload: InstallPayload) -> dict[str, Any]:
        ctx.service.guard_idle("开始新的更新")
        _assert_no_running_job(ctx)
        _assert_serve_stopped(ctx, "安装引擎")
        if ctx.external_engine or not ctx.engine.public_state().get("installable", True):
            raise EngineError("ENGINE_LINKED", "当前为外部引擎，无法安装或更新")
        # An unsupported GPU cannot render whatever we install, so refuse before
        # spending a ~600 MB download on it. Importing a local zip is also
        # refused: the point of the gate is "this machine cannot run tela", and
        # letting the import through would only move the failure later.
        _assert_gpu_supported(ctx, "安装引擎")
        if not payload.zipPath and _gpu_needs_sm75_kernel(ctx):
            raise EngineError(
                "ENGINE_SM75_KERNEL_REQUIRED",
                "RTX 20 / GTX 16（sm_75）需要自编译引擎，无法一键安装或更新",
                "官方 tela 发布包不含 sm_75 内核。请用 tela 源码按 "
                "-DCMAKE_CUDA_ARCHITECTURES=75 编译引擎并打成 zip，再在「设置 → 引擎 → "
                "导入 zip」加载；一键安装/更新已停用。",
            )
        if payload.zipPath:
            zip_path = Path(payload.zipPath).expanduser()
            state = ctx.service.start_zip(str(zip_path), payload.expectedVersion)
        else:
            state = ctx.service.start_release(payload.version)
        return {"install": state}

    @app.post("/api/engine/install/cancel")
    async def engine_install_cancel() -> dict[str, Any]:
        return {"install": ctx.service.cancel()}

    @app.post("/api/engine/activate")
    async def engine_activate(payload: VersionPayload) -> dict[str, Any]:
        ctx.service.guard_idle("切换版本")
        _assert_no_running_job(ctx)
        _assert_serve_stopped(ctx, "切换引擎版本")
        state = await run_in_threadpool(ctx.engine.activate, payload.version)
        return {"engine": state}

    @app.post("/api/engine/rollback")
    async def engine_rollback() -> dict[str, Any]:
        ctx.service.guard_idle("回滚版本")
        _assert_no_running_job(ctx)
        _assert_serve_stopped(ctx, "回滚引擎版本")
        state = await run_in_threadpool(ctx.engine.rollback)
        return {"engine": state}

    @app.post("/api/engine/verify")
    async def engine_verify(payload: VerifyPayload | None = None) -> dict[str, Any]:
        ctx.service.guard_idle("校验版本")
        _assert_no_running_job(ctx)
        version = payload.version if payload else None
        result = await run_in_threadpool(ctx.engine.verify, version)
        return {"verify": result, "engine": ctx.engine.public_state()}

    @app.delete("/api/engine/versions/{version}")
    async def engine_remove(version: str) -> dict[str, Any]:
        ctx.service.guard_idle("删除版本")
        _assert_no_running_job(ctx)
        _assert_serve_stopped(ctx, "删除引擎版本")
        state = await run_in_threadpool(ctx.engine.remove, version)
        return {"engine": state}

    @app.get("/api/engine/capabilities")
    async def engine_capabilities(version: str = "", refresh: bool = False) -> dict[str, Any]:
        data = await run_in_threadpool(ctx.engine.capabilities, version or None, refresh)
        return {"capabilities": data}

    # -- desktop client self-update --------------------------------------
    @app.get("/api/app/update")
    async def app_update_state() -> dict[str, Any]:
        """Cached release info + the current download/install state (no network)."""
        return {
            "update": ctx.app_update.snapshot(),
            "check": await run_in_threadpool(ctx.updater.cached_check),
        }

    @app.post("/api/app/update/check")
    async def app_update_check(payload: CheckPayload | None = None) -> dict[str, Any]:
        force = bool(payload.force) if payload else False
        check = await run_in_threadpool(ctx.app_update.check, force)
        return {"check": check}

    @app.post("/api/app/update/download")
    async def app_update_download() -> dict[str, Any]:
        state = await run_in_threadpool(ctx.app_update.start_download)
        return {"update": state}

    @app.post("/api/app/update/cancel")
    async def app_update_cancel() -> dict[str, Any]:
        state = await run_in_threadpool(ctx.app_update.cancel)
        return {"update": state}

    @app.post("/api/app/update/install")
    async def app_update_install() -> dict[str, Any]:
        # Never replace the app under a running render or queued work: the
        # installer shuts this process down and the queued jobs would be lost.
        if ctx.runner.active_job_id() or ctx.jobs.count_queued() > 0:
            raise UpdateError("UPDATE_BUSY", "有任务正在渲染或排队，完成或取消后再更新应用")
        if ctx.serve.is_running():
            raise UpdateError("UPDATE_BUSY", "tela serve 正在运行，请先在服务页停止")
        ctx.service.guard_idle("更新客户端")
        ctx.prompts.cancel_active("应用更新")
        try:
            ctx.llm.shutdown()
        except Exception:  # pragma: no cover - stopping the helper is best effort
            log.exception("could not stop local LLM before app update")
        result = await run_in_threadpool(ctx.app_update.install, ctx.exit_callback)
        return {"result": result}

    # ------------------------------------------------------------------
    # runtime dependencies (llama.cpp / FFmpeg)
    # ------------------------------------------------------------------
    @app.get("/api/deps")
    async def deps_get(refresh: bool = False, deep: bool = False) -> dict[str, Any]:
        snapshot = await run_in_threadpool(
            lambda: ctx.deps.public(refresh=refresh, deep=deep)
        )
        return {"deps": snapshot, "install": ctx.depservice.snapshot()}

    @app.post("/api/deps/install")
    async def deps_install(payload: DepInstallPayload) -> dict[str, Any]:
        name = (payload.name or "").strip().lower()
        if name not in {"llama", "ffmpeg", "audio"}:
            raise DependencyError("DEP_NOT_FOUND", f"未知依赖：{payload.name}", "")
        ctx.depservice.guard_idle()
        current = await run_in_threadpool(lambda: ctx.deps.resolve(name, refresh=True))
        if current.installed and not payload.force:
            raise DependencyError(
                "DEP_ALREADY_INSTALLED",
                f"{current.label} 已安装",
                "传 force=true 可重新安装或更新",
            )
        state = ctx.depservice.start(name, force=payload.force)
        return {"install": state}

    @app.post("/api/deps/install/cancel")
    async def deps_install_cancel() -> dict[str, Any]:
        return {"install": ctx.depservice.cancel()}

    @app.delete("/api/deps/{name}")
    async def deps_remove(name: str) -> dict[str, Any]:
        key = (name or "").strip().lower()
        if key not in {"llama", "ffmpeg", "audio"}:
            raise DependencyError("DEP_NOT_FOUND", f"未知依赖：{name}", "")
        ctx.depservice.guard_idle()
        await run_in_threadpool(ctx.deps.uninstall, key)
        return {
            "deps": await run_in_threadpool(ctx.deps.public),
            "install": ctx.depservice.snapshot(),
        }

    # ------------------------------------------------------------------
    # audio.cpp: speech recognition and voice cloning
    # ------------------------------------------------------------------
    @app.get("/api/audio/status")
    async def audio_status() -> dict[str, Any]:
        # Cached and shallow on purpose: this endpoint is polled by both audio
        # pages, and a deep probe starts the CUDA runtime.  install/uninstall
        # and settings saves clear the cache; the dependency panel can still
        # ask for ``deep=1`` when the user opens it.
        dep = await run_in_threadpool(lambda: ctx.deps.resolve("audio"))
        models = await run_in_threadpool(lambda: models_public(ctx.settings.models_dir()))
        return {
            "dependency": dep.as_dict(),
            "models": models,
            "renderBusy": ctx._render_busy(),
            "serveRunning": ctx.serve.is_running(),
        }

    @app.post("/api/audio/asr")
    async def audio_asr(payload: AudioAsrPayload) -> dict[str, Any]:
        if ctx.serve.is_running():
            raise JobError("tela serve 正在运行，请先在「服务」页停止后再使用音频功能", "AUDIO_SERVE_BUSY")
        job = await run_in_threadpool(
            lambda: ctx.audio.submit_asr(
                payload.sourcePath,
                language=payload.language,
                output_format=payload.outputFormat,
                title=payload.title,
                lyrics_text=payload.lyricsText,
            )
        )
        return {"job": job}

    @app.post("/api/audio/clone")
    async def audio_clone(payload: AudioClonePayload) -> dict[str, Any]:
        if ctx.serve.is_running():
            raise JobError("tela serve 正在运行，请先在「服务」页停止后再使用音频功能", "AUDIO_SERVE_BUSY")
        job = await run_in_threadpool(
            lambda: ctx.audio.submit_clone(
                payload.referencePath,
                payload.text,
                language=payload.language,
                title=payload.title,
                seed=payload.seed,
                model=payload.model,
                reference_text=payload.referenceText,
                emo_text=payload.emoText,
                emo_vector=payload.emoVector,
                emo_alpha=payload.emoAlpha,
                use_random=payload.useRandom,
                duration_factor=payload.durationFactor,
                instruct=payload.instruct,
                style_prefix=payload.stylePrefix,
            )
        )
        return {"job": job}

    @app.post("/api/audio/trim")
    async def audio_trim(payload: AudioTrimPayload) -> dict[str, Any]:
        if ctx.serve.is_running():
            raise JobError("tela serve 正在运行，请先在「服务」页停止后再使用音频功能", "AUDIO_SERVE_BUSY")
        ffmpeg = _ffmpeg_for_thumbs(ctx)
        if not ffmpeg:
            raise JobError("未检测到 FFmpeg，无法裁剪媒体", "AUDIO_FFMPEG_MISSING")
        ffprobe = _ffprobe_for_ctx(ctx)
        try:
            source = validate_source(payload.sourcePath, label="待裁剪媒体")
            start = float(payload.startSec or 0.0)
            end = float(payload.endSec or 0.0)
            is_video = source.suffix.lower() in VIDEO_EXTS
            stamp = time.strftime("%Y%m%d-%H%M%S")
            stem = f"clip-{stamp}-{time.time_ns() % 1000000:06d}"
            destination = paths.audio_trim_dir() / (f"{stem}.mp4" if is_video else f"{stem}.wav")
            if is_video:
                target = await run_in_threadpool(
                    lambda: trim_video(
                        ffmpeg,
                        source,
                        destination,
                        start,
                        end,
                        ffprobe=ffprobe,
                    )
                )
            else:
                target = await run_in_threadpool(
                    lambda: trim_audio(
                        ffmpeg,
                        source,
                        destination,
                        start,
                        end,
                        ffprobe=ffprobe,
                        preserve=bool(payload.preserveQuality),
                    )
                )
            duration = source_duration(ffprobe, target)
            return {
                "path": str(target),
                "name": target.name,
                "durationS": duration,
                "sizeBytes": target.stat().st_size,
            }
        except AudioError as exc:
            raise JobError(exc.message, exc.code, exc.detail) from exc

    @app.get("/api/audio/jobs/{job_id}/files/{name}")
    async def audio_file(job_id: str, name: str, request: Request):
        job = await run_in_threadpool(ctx.jobs.get, job_id)
        spec = job.get("spec") or {}
        if str(spec.get("kind") or "") not in {ASR_KIND, CLONE_KIND}:
            raise HTTPException(status_code=404, detail="不是音频任务")
        if name not in AUDIO_JOB_FILES:
            raise HTTPException(status_code=404, detail="文件不存在")
        target = Path(str(job.get("outputPath") or "")).parent / name
        if not target.is_file():
            raise HTTPException(status_code=404, detail="文件尚未生成")
        if target.suffix.lower() == ".json":
            return JSONResponse(content=json.loads(target.read_text(encoding="utf-8-sig")))
        return _range_response(request, target)

    @app.post("/api/audio/jobs/{job_id}/save")
    async def audio_save(job_id: str, payload: AudioSavePayload) -> dict[str, Any]:
        """Copy one audio product to a user-chosen path.

        WebView2 does not surface ``<a download>`` clicks reliably, so the UI
        opens the native save dialog and asks the backend to write the file,
        mirroring the storyboard JSON export path.
        """
        job = await run_in_threadpool(ctx.jobs.get, job_id)
        spec = job.get("spec") or {}
        if str(spec.get("kind") or "") not in {ASR_KIND, CLONE_KIND}:
            raise HTTPException(status_code=404, detail="不是音频任务")
        name = str(payload.name or "").strip()
        if name not in AUDIO_JOB_FILES:
            raise HTTPException(status_code=404, detail="文件不存在")
        source = Path(str(job.get("outputPath") or "")).parent / name
        if not source.is_file():
            raise HTTPException(status_code=404, detail="文件尚未生成")
        return await run_in_threadpool(_copy_to_chosen_path, source, payload.path)

    # ------------------------------------------------------------------
    # prompt assistant
    # ------------------------------------------------------------------
    @app.get("/api/llm")
    async def llm_status() -> dict[str, Any]:
        return ctx.prompts.status()

    @app.post("/api/llm/start")
    async def llm_start() -> dict[str, Any]:
        await run_in_threadpool(ctx.llm.start)
        return {"local": ctx.llm.status()}

    @app.post("/api/llm/stop")
    async def llm_stop() -> dict[str, Any]:
        await run_in_threadpool(ctx.llm.stop)
        return {"local": ctx.llm.status()}

    @app.post("/api/llm/test")
    async def llm_test() -> dict[str, Any]:
        provider = str(ctx.settings.section("promptAssistant").get("provider") or "off")
        started = time.perf_counter()
        messages = [{"role": "user", "content": "Reply with OK."}]
        if provider == "cloud":
            result = await run_in_threadpool(
                lambda: ctx.cloud.chat(messages, temperature=0, max_tokens=8, timeout=60)
            )
        elif provider == "local":
            result = await run_in_threadpool(
                lambda: ctx.llm.chat(messages, temperature=0, max_tokens=8, timeout=300)
            )
        else:
            raise LlmError("LLM_DISABLED", "提示词助手未启用")
        return {
            "ok": True,
            "reply": result.content[:200],
            "model": result.model,
            "elapsedMs": int((time.perf_counter() - started) * 1000),
        }

    @app.put("/api/llm/credentials")
    async def llm_credentials(payload: CredentialsPayload) -> dict[str, Any]:
        if ctx.secrets.env_key():
            raise LlmError(
                "LLM_ENV_KEY",
                "API Key 已由 TELA_LLM_API_KEY 提供",
                "请修改环境变量，而不是在设置中保存",
            )
        await run_in_threadpool(ctx.secrets.set_llm_api_key, payload.apiKey)
        return {"keySet": ctx.secrets.key_set()}

    @app.delete("/api/llm/credentials")
    async def llm_credentials_clear() -> dict[str, Any]:
        if ctx.secrets.env_key():
            raise LlmError(
                "LLM_ENV_KEY",
                "API Key 已由 TELA_LLM_API_KEY 提供",
                "请修改环境变量，而不是在设置中保存",
            )
        await run_in_threadpool(ctx.secrets.clear_llm_api_key)
        return {"keySet": False}

    @app.post("/api/prompt/optimize")
    async def prompt_optimize(payload: PromptOptimizePayload) -> dict[str, Any]:
        return await run_in_threadpool(
            lambda: ctx.prompts.optimize(
                payload.spec,
                payload.brief,
                payload.action,
                payload.options,
                render_busy=ctx._render_busy(),
                ffmpeg=_ffmpeg_for_thumbs(ctx),
            )
        )

    @app.post("/api/prompt/optimize/cancel")
    async def prompt_optimize_cancel(payload: PromptCancelPayload) -> dict[str, Any]:
        ctx.prompts.cancel(payload.requestId)
        return {"cancelled": True}

    @app.post("/api/prompt/assets/understand")
    async def prompt_asset_understand(payload: PromptAssetPayload) -> dict[str, Any]:
        def allowed(raw: str) -> bool:
            roots = [
                ctx.settings.output_dir(),
                ctx.settings.models_dir(),
                paths.data_root(),
            ]
            return (
                ctx.media.allows(raw, roots)
                or _draft_references(ctx, raw)
                or _mv_references(ctx, raw)
                or _job_artifact(ctx, raw)
            )

        return await run_in_threadpool(
            lambda: ctx.prompts.understand_asset(
                payload.spec,
                payload.label,
                note=payload.note,
                force=payload.force,
                ffmpeg=_ffmpeg_for_thumbs(ctx),
                allowed=allowed,
                render_busy=ctx._render_busy(),
                output_language=payload.outputLanguage,
            )
        )

    # ------------------------------------------------------------------
    # spec / validation / command / models
    # ------------------------------------------------------------------
    async def _validation_context(spec: dict[str, Any] | None = None) -> ValidationContext:
        hardware = await run_in_threadpool(ctx.hardware.get)
        catalog = await run_in_threadpool(ctx.models.scan)
        capabilities = None
        version = ctx.engine.active_version()
        if version:
            capabilities = ctx.engine.cached_capabilities(version)
            if capabilities is None:
                try:
                    capabilities = await run_in_threadpool(ctx.engine.capabilities)
                except EngineError:
                    capabilities = None
        return ValidationContext(
            hardware=hardware,
            models=catalog,
            capabilities=capabilities,
            engine_version=str(version or ""),
            serve_running=ctx.serve.is_running(),
            output_dir=ctx.settings.output_dir(),
            doctor_models=await run_in_threadpool(ctx._doctor_models),
            downloads=ctx._download_plan(spec),
        )

    @app.get("/api/spec/modes")
    async def spec_modes() -> dict[str, Any]:
        return {
            "version": SPEC_VERSION,
            "modes": [{"id": key, **value} for key, value in MODE_META.items()],
        }

    @app.get("/api/spec/defaults")
    async def spec_defaults(mode: str = DEFAULT_MODE) -> dict[str, Any]:
        return {"spec": default_spec(mode)}

    @app.get("/api/minimal/profile")
    async def minimal_profile(
        mode: str = MINIMAL_DEFAULT_MODE, checkpoint: str = ""
    ) -> dict[str, Any]:
        """Fixed-parameter profile for the 极简生成 page.

        Read-only: it only scans the model roots and overlays the pinned
        checkpoint / LoRA / sampler / SelfLift fields on the normal defaults.
        """
        if mode not in MINIMAL_MODE_IDS:
            raise HTTPException(status_code=400, detail="不支持的极简生成模式")
        catalog = await run_in_threadpool(ctx.models.scan)
        return build_minimal_profile(mode, catalog, checkpoint)

    @app.post("/api/spec/normalize")
    async def spec_normalize(payload: SpecPayload) -> dict[str, Any]:
        raw = payload.spec if payload.spec else {"mode": payload.mode or DEFAULT_MODE}
        spec, issues = prepare_spec(raw)
        return {"spec": spec, "issues": issues, "summary": summarize(issues)}

    @app.post("/api/validate")
    async def validate_endpoint(payload: SpecPayload) -> dict[str, Any]:
        raw = payload.spec if payload.spec else {"mode": payload.mode or DEFAULT_MODE}
        spec, issues = prepare_spec(raw)
        # Same shot-notice gate the runner applies before enqueueing: a stale
        # ``storyboard.shots`` on a t2v spec must not show a block the queue
        # would ignore.
        issues = notices_for_mode(spec, issues)
        context = await _validation_context(spec)
        issues.extend(validate_spec(spec, context))
        issues = dedupe_issues(issues)
        return {
            "spec": spec,
            "issues": issues,
            "summary": summarize(issues),
            "estimate": estimate_job(
                spec,
                vram_limit_mb=_vram_limit_mb(ctx),
                gpu_supported=_gpu_supported(ctx),
            ),
            "downloads": context.downloads,
            # Windowed-render geometry, so the per-window prompt editor can show
            # the same window count and time spans the engine will plan.
            "windowPlan": window_plan(spec),
        }

    @app.post("/api/command/preview")
    async def command_preview(payload: PreviewPayload) -> dict[str, Any]:
        raw = payload.spec if payload.spec else {"mode": payload.mode or DEFAULT_MODE}
        spec, issues = prepare_spec(raw)
        # Keep the preview verdict identical to what ``submit`` would gate on.
        issues = notices_for_mode(spec, issues)
        context = await _validation_context(spec)
        issues.extend(validate_spec(spec, context))
        issues = dedupe_issues(issues)
        preview = preview_command(
            spec,
            engine_exe=payload.engineExe or "tela.exe",
            models_root=ctx.settings.models_dir(),
        )
        return {
            "spec": spec,
            "issues": issues,
            "summary": summarize(issues),
            "preview": preview,
        }

    @app.post("/api/command/export")
    async def command_export(payload: ExportPayload) -> dict[str, Any]:
        """Write a runnable .ps1/.bat for the current spec or a saved job."""
        fmt = (payload.format or "").strip().lower().lstrip(".")
        if fmt not in {"ps1", "bat"}:
            raise HTTPException(status_code=400, detail="只支持导出 .ps1 或 .bat")
        raw_path = str(payload.path or "").strip()
        if not raw_path:
            raise HTTPException(status_code=400, detail="缺少导出路径")
        target = Path(os.path.expandvars(os.path.expanduser(raw_path)))
        if target.suffix.lower() != f".{fmt}":
            raise HTTPException(status_code=400, detail=f"文件扩展名必须是 .{fmt}")
        parent = target.parent
        if not parent.is_dir():
            raise HTTPException(status_code=400, detail=f"目标目录不存在：{parent}")

        engine_exe = await run_in_threadpool(_active_engine_exe, ctx)

        job: dict[str, Any] | None = None
        # Name of the file actually written next to the script, when there is
        # one. A storyboard export ships ``<stem>.storyboard.json`` instead of a
        # prompt file, so the header has to say so.
        storyboard_file = ""
        refmod_script = False
        if payload.jobId:
            job = await run_in_threadpool(ctx.jobs.get, payload.jobId)
            if not job.get("argv"):
                raise JobError("任务没有保存可导出的命令", "JOB_COMMAND_MISSING")

        # A job whose asset or output path was non-ASCII ran against ASCII
        # stand-ins that were deleted afterwards, so its argv is not runnable.
        # Export the user's real paths instead, exactly like a spec export.
        if job is None or job.get("aliases"):
            raw = job.get("spec") if job is not None else None
            if not raw:
                raw = payload.spec if payload.spec else {"mode": payload.mode or DEFAULT_MODE}
            spec, _issues = prepare_spec(raw)
            stem = target.stem or "tela"
            prompt_path = parent / f"{stem}.prompt.txt"
            negative_path = parent / f"{stem}.prompt-neg.txt"
            prompt = spec.get("prompt") or {}
            prompt_text = str(prompt.get("text") or "")
            negative_text = str(prompt.get("negative") or "")
            # A storyboard export has to be a command tela accepts: `--shots`
            # cannot be combined with `--prompt`, so it ships the sanitized
            # shots file instead of a prompt file.
            is_storyboard = str(spec.get("mode") or "") == "storyboard"
            is_refmod = str(spec.get("mode") or "") == "refmod"
            is_replay = str(spec.get("mode") or "") == "replay"
            shots_path = parent / f"{stem}.storyboard.json"
            if is_storyboard:
                # A script the engine rejects is worse than no script: tela
                # needs a non-empty shots array and a prompt on every shot.
                shots, shot_issues = storyboard_payload(
                    (spec.get("storyboard") or {}).get("shots"),
                    engine_version=str(ctx.engine.active_version() or ""),
                )
                blockers = [item for item in shot_issues if item.get("level") == "block"]
                if not shots:
                    raise HTTPException(status_code=400, detail="故事板没有镜头，无法导出")
                if blockers:
                    detail = "；".join(str(item.get("message") or "") for item in blockers[:3])
                    raise HTTPException(status_code=400, detail=f"故事板有镜头未写好：{detail}")
            try:
                if is_storyboard:
                    await run_in_threadpool(lambda: atomic_write_json(shots_path, shots))
                elif not is_refmod and not is_replay:
                    await run_in_threadpool(lambda: atomic_write_text(prompt_path, prompt_text, encoding="utf-8"))
                    if negative_text:
                        await run_in_threadpool(lambda: atomic_write_text(negative_path, negative_text, encoding="utf-8"))
            except OSError as exc:
                label = "故事板文件" if is_storyboard else "prompt 文件"
                raise HTTPException(status_code=400, detail=f"无法写入{label}：{exc}") from exc
            if is_storyboard:
                storyboard_file = shots_path.name
                argv = [
                    engine_exe,
                    *build_storyboard_args(
                        spec,
                        storyboard_path=str(shots_path),
                        output_path=default_output_path(spec),
                    ),
                ]
            elif is_refmod:
                refmod_script = True
                refmod_target = refmod_target_path(
                    ctx.settings.models_dir(), (spec.get("refmod") or {}).get("outName")
                )
                if refmod_target is None:
                    raise HTTPException(status_code=400, detail="RefMod 输出文件名不合法，无法导出")
                argv = [
                    engine_exe,
                    *build_spec_args(
                        spec,
                        prompt_path=None,
                        output_path=str(refmod_target),
                    ),
                ]
            elif is_replay:
                argv = [
                    engine_exe,
                    *build_spec_args(
                        spec,
                        prompt_path=None,
                        output_path=default_output_path(spec),
                    ),
                ]
            else:
                argv = [
                    engine_exe,
                    *build_args(
                        spec,
                        prompt_path=str(prompt_path),
                        negative_path=str(negative_path),
                        output_path=default_output_path(spec),
                    ),
                ]
            description = f"job {payload.jobId}" if job is not None else f"mode {spec.get('mode')}"
        else:
            argv = [str(item) for item in (job.get("argv") or [])]
            # The stored argv starts with the display name; point it at the
            # engine that actually runs renders on this machine.
            argv[0] = engine_exe
            description = f"job {payload.jobId}"

        line = format_ps1(argv) if fmt == "ps1" else format_bat(argv)
        stamp = now_iso()
        if fmt == "ps1":
            # Only the storyboard branch changes the header; the prompt-file
            # wording stays byte-for-byte identical for every other export.
            file_note = (
                f"# Storyboard file {storyboard_file} is written next to this script.\r\n"
                if storyboard_file
                else "# The RefMod output path is absolute (model root/refmods).\r\n"
                if refmod_script
                else "# Prompt files are written next to this script.\r\n"
            )
            content = (
                "# Generated by Tela Desktop\r\n"
                f"# {description} · {stamp}\r\n"
                f"{file_note}"
                f"{line}\r\n"
            )
            encoding = "utf-8-sig"
        else:
            content = (
                "@echo off\r\n"
                "chcp 65001 >nul\r\n"
                "REM Generated by Tela Desktop\r\n"
                f"REM {description} · {stamp}\r\n"
                f"{line}\r\n"
                "exit /b %errorlevel%\r\n"
            )
            encoding = "utf-8"
        try:
            await run_in_threadpool(lambda: atomic_write_text(target, content, encoding=encoding))
        except OSError as exc:
            raise HTTPException(status_code=400, detail=f"无法写入脚本：{exc}") from exc
        size = await run_in_threadpool(lambda: target.stat().st_size)
        return {"path": str(target), "format": fmt, "sizeBytes": size, "argvLength": len(argv)}

    @app.get("/api/models")
    async def models_get() -> dict[str, Any]:
        return {"models": await run_in_threadpool(ctx.models.scan)}

    @app.get("/api/models/prefs")
    async def model_prefs_get() -> dict[str, Any]:
        return {"favorites": await run_in_threadpool(ctx.model_prefs.favorites)}

    @app.post("/api/models/favorite")
    async def model_favorite_set(payload: ModelFavoritePayload) -> dict[str, Any]:
        favorites = await run_in_threadpool(
            ctx.model_prefs.set_favorite, payload.path, payload.favorite
        )
        return {"favorites": favorites}

    @app.post("/api/models/scan")
    async def models_scan() -> dict[str, Any]:
        # "重新扫描" is what a user presses right after adding a missing file, so
        # the model-dependent doctor verdict has to be recomputed too.
        await run_in_threadpool(ctx.doctor.invalidate)
        return {"models": await run_in_threadpool(ctx.models.scan, True)}

    # ------------------------------------------------------------------
    # model file management (A5) — import / move / recycle-bin delete
    # ------------------------------------------------------------------
    @app.post("/api/models/import")
    async def models_import(payload: ModelImportPayload) -> dict[str, Any]:
        result = await run_in_threadpool(
            import_models, ctx.settings.model_roots(), payload.role, list(payload.paths)
        )
        await run_in_threadpool(ctx.models.scan, True)
        await run_in_threadpool(ctx.doctor.invalidate)
        return {"import": result, "models": ctx.models.scan()}

    @app.post("/api/models/delete")
    async def models_delete(payload: ModelPathPayload) -> dict[str, Any]:
        result = await run_in_threadpool(
            delete_model, ctx.settings.model_roots(), payload.path
        )
        await run_in_threadpool(ctx.models.scan, True)
        await run_in_threadpool(ctx.doctor.invalidate)
        return {"deleted": result, "models": ctx.models.scan()}

    @app.post("/api/models/move")
    async def models_move(payload: ModelMovePayload) -> dict[str, Any]:
        result = await run_in_threadpool(
            move_model, ctx.settings.model_roots(), payload.path, payload.role
        )
        await run_in_threadpool(ctx.models.scan, True)
        await run_in_threadpool(ctx.doctor.invalidate)
        return {"moved": result, "models": ctx.models.scan()}

    # ------------------------------------------------------------------
    # cache / storage (B11 / B12)
    # ------------------------------------------------------------------
    @app.get("/api/cache")
    async def cache_get() -> dict[str, Any]:
        cache_dir = ctx.settings.cache_dir()
        return {
            "cache": await run_in_threadpool(cache_stats, cache_dir),
            "disks": {
                "cache": await run_in_threadpool(disk_info, cache_dir),
                "models": await run_in_threadpool(disk_info, ctx.settings.models_dir()),
                "output": await run_in_threadpool(disk_info, ctx.settings.output_dir()),
            },
            "protected": str(paths.data_root()),
        }

    @app.post("/api/cache/clean")
    async def cache_clean() -> dict[str, Any]:
        cache_dir = ctx.settings.cache_dir()
        protected = [
            paths.data_root(),
            ctx.settings.output_dir(),
            *ctx.settings.model_roots(),
        ]
        result = await run_in_threadpool(
            lambda: clean_cache(cache_dir, protected=protected)
        )
        stats = await run_in_threadpool(cache_stats, cache_dir)
        return {"clean": result, "cache": stats}

    # ------------------------------------------------------------------
    # model downloads (M3) — long transfers run on worker threads, the
    # HTTP layer only exposes the supervisor's snapshot
    # ------------------------------------------------------------------
    @app.get("/api/models/downloads")
    async def downloads_state() -> dict[str, Any]:
        return {"downloads": await run_in_threadpool(ctx.downloads.status)}

    @app.post("/api/models/downloads")
    async def downloads_start(payload: DownloadStartPayload) -> dict[str, Any]:
        model_ids = list(payload.modelIds or [])
        if payload.pack:
            pack = ctx.downloads.manifest().get("packs", {}).get(payload.pack)
            if not pack:
                raise DownloadServiceError("MODEL_NOT_FOUND", f"模型清单里没有 {payload.pack}", payload.pack)
            model_ids = list(pack["modelIds"])
        return {"downloads": await run_in_threadpool(ctx.downloads.start, model_ids)}

    @app.post("/api/models/downloads/cancel-all")
    async def downloads_cancel_all() -> dict[str, Any]:
        return {"downloads": await run_in_threadpool(ctx.downloads.cancel_all)}

    @app.post("/api/models/downloads/{model_id}/pause")
    async def downloads_pause(model_id: str) -> dict[str, Any]:
        return {"downloads": await run_in_threadpool(ctx.downloads.pause, model_id)}

    @app.post("/api/models/downloads/{model_id}/cancel")
    async def downloads_cancel(model_id: str) -> dict[str, Any]:
        return {"downloads": await run_in_threadpool(ctx.downloads.cancel, model_id)}

    # ------------------------------------------------------------------
    # presets（用户配方 + 只读内置示例）
    # ------------------------------------------------------------------
    @app.get("/api/presets")
    async def presets_list() -> dict[str, Any]:
        return {"presets": await run_in_threadpool(ctx.presets.list)}

    @app.get("/api/presets/{preset_id}")
    async def presets_get(preset_id: str) -> dict[str, Any]:
        return {"preset": await run_in_threadpool(ctx.presets.get, preset_id)}

    @app.post("/api/presets")
    async def presets_save(payload: PresetPayload) -> dict[str, Any]:
        # Same contract as a draft: a saved preset is always renderable, so it is
        # normalized (grid-snapped, defaults merged) before it is written.
        spec, _issues = await run_in_threadpool(prepare_spec, payload.spec)
        return {
            "preset": await run_in_threadpool(
                ctx.presets.save, payload.id, spec, title=payload.title
            )
        }

    @app.delete("/api/presets/{preset_id}")
    async def presets_delete(preset_id: str) -> dict[str, Any]:
        await run_in_threadpool(ctx.presets.delete, preset_id)
        return {"ok": True, "id": preset_id}

    # ------------------------------------------------------------------
    # prompt library (C07)
    # ------------------------------------------------------------------
    @app.get("/api/prompts")
    async def prompts_list() -> dict[str, Any]:
        items = await run_in_threadpool(ctx.prompt_library.list)
        return {
            "prompts": items,
            "tags": await run_in_threadpool(ctx.prompt_library.tags),
        }

    @app.post("/api/prompts")
    async def prompts_save(payload: PromptSnippetPayload) -> dict[str, Any]:
        snippet = await run_in_threadpool(
            lambda: ctx.prompt_library.save(
                payload.id or None,
                title=payload.title,
                text=payload.text,
                tags=payload.tags,
                mode=payload.mode,
            )
        )
        return {"prompt": snippet}

    @app.delete("/api/prompts/{prompt_id}")
    async def prompts_delete(prompt_id: str) -> dict[str, Any]:
        await run_in_threadpool(ctx.prompt_library.delete, prompt_id)
        return {"ok": True, "id": prompt_id}

    @app.post("/api/prompts/import")
    async def prompts_import(payload: PromptLibraryPathPayload) -> dict[str, Any]:
        if not payload.path.strip():
            raise PromptLibraryError("请先选择要导入的 .json 文件", "PROMPT_LIBRARY_INVALID")
        result = await run_in_threadpool(ctx.prompt_library.import_file, payload.path)
        return result

    @app.post("/api/prompts/export")
    async def prompts_export(payload: PromptLibraryPathPayload) -> dict[str, Any]:
        if not payload.path.strip():
            raise PromptLibraryError("请先选择导出位置", "PROMPT_LIBRARY_INVALID")
        result = await run_in_threadpool(ctx.prompt_library.export, payload.path)
        return result

    # ------------------------------------------------------------------
    # storyboards（M5）
    # ------------------------------------------------------------------
    @app.get("/api/storyboards")
    async def storyboards_list() -> dict[str, Any]:
        return {"storyboards": await run_in_threadpool(ctx.storyboards.list)}

    # Registered *before* ``GET /api/storyboards/{storyboard_id}`` on purpose:
    # FastAPI matches routes in declaration order, so declaring the
    # parameterised route first would make ``GET /api/storyboards/limits`` load a
    # storyboard called "limits" and 404. These are pure constant reads (no I/O),
    # so they run inline rather than through ``run_in_threadpool``.
    @app.get("/api/storyboards/limits")
    async def storyboards_limits() -> dict[str, Any]:
        """Storyboard ceilings/defaults so the UI never keeps a private copy.

        ``defaultFrames`` is read from the storyboard mode's default spec instead
        of repeating the number here: if the mode default ever changes, the UI
        follows automatically.
        """
        return {
            "limits": {
                "maxShots": storyboard_max_shots(ctx.engine.active_version()),
                "defaultFrames": default_spec("storyboard")["output"]["frames"],
                "maxShotPrompt": MAX_SHOT_PROMPT,
                "maxBytes": MAX_STORYBOARD_BYTES,
            }
        }

    @app.get("/api/storyboards/{storyboard_id}")
    async def storyboards_get(storyboard_id: str) -> dict[str, Any]:
        return {"storyboard": await run_in_threadpool(ctx.storyboards.load, storyboard_id)}

    @app.post("/api/storyboards")
    async def storyboards_save(payload: StoryboardPayload) -> dict[str, Any]:
        # Same contract as a draft or preset: normalized before it is written, so
        # everything on disk is renderable.
        board = await run_in_threadpool(
            ctx.storyboards.save,
            payload.id or None,
            payload.title,
            payload.shots,
            payload.spec,
        )
        return {"storyboard": board}

    # Registered on the exact path ``/api/storyboards/import``, before the
    # ``/{storyboard_id}/...`` routes below. It does not shadow anything (GET
    # ``/api/storyboards/{id}`` is a different method, and POST
    # ``/api/storyboards`` is a different path) but keeping it above the
    # parameterized routes makes the ordering obvious.
    @app.post("/api/storyboards/import")
    async def storyboards_import(payload: StoryboardImportPayload) -> dict[str, Any]:
        shots = await run_in_threadpool(_read_storyboard_import, payload.path)
        return {"shots": shots}

    @app.post("/api/storyboards/export")
    async def storyboards_export(payload: StoryboardExportPayload) -> dict[str, Any]:
        """Write the board's bare shots array to a user-chosen ``.json`` path.

        The browser's ``Blob`` + ``a.download`` route is unreliable inside
        WebView2 (no visible download UI, and revoking the object URL on the
        next tick can cancel it), so the editor uses the native save dialog and
        lets the backend write the file, exactly like command-script export.
        """
        raw_path = str(payload.path or "").strip()
        if not raw_path:
            raise StoryboardError("缺少导出路径", "STORYBOARD_EXPORT_INVALID")
        target = Path(os.path.expandvars(os.path.expanduser(raw_path)))
        if target.suffix.lower() != ".json":
            raise StoryboardError("导出文件扩展名必须是 .json", "STORYBOARD_EXPORT_INVALID")
        if not target.parent.is_dir():
            raise StoryboardError(f"目标目录不存在：{target.parent}", "STORYBOARD_EXPORT_INVALID")
        shots, _issues = normalize_shots(payload.shots)
        if not shots:
            raise StoryboardError("故事板没有镜头，无法导出", "STORYBOARD_EXPORT_INVALID")
        try:
            await run_in_threadpool(lambda: atomic_write_json(target, shots))
        except OSError as exc:
            raise StoryboardError(f"无法写入故事板文件：{exc}", "STORYBOARD_EXPORT_INVALID") from exc
        try:
            size_bytes = target.stat().st_size
        except OSError:
            size_bytes = 0
        return {"ok": True, "path": str(target), "sizeBytes": size_bytes, "shots": len(shots)}

    @app.delete("/api/storyboards/{storyboard_id}")
    async def storyboards_delete(storyboard_id: str) -> dict[str, Any]:
        await run_in_threadpool(ctx.storyboards.delete, storyboard_id)
        return {"ok": True, "id": storyboard_id}

    @app.post("/api/storyboards/preflight")
    async def storyboards_preflight(payload: SpecPayload) -> dict[str, Any]:
        """Validate without enqueueing.

        ``totalFrames`` is a *sum over shots*, not something tela reports: its
        dry-run echoes the global ``--frames`` (or 0) for a ``--shots`` render,
        so the progress total has to be estimated here and labelled as such.
        """
        raw = payload.spec if payload.spec else {"mode": "storyboard"}
        spec, issues = prepare_spec({**raw, "mode": "storyboard"})
        context = await _validation_context(spec)
        issues.extend(validate_spec(spec, context))
        issues = dedupe_issues(issues)
        total_frames, total_seconds, per_shot = storyboard_totals(spec)
        estimate_input = json.loads(json.dumps(spec))
        estimate_input["output"]["frames"] = max(1, total_frames)
        return {
            "spec": spec,
            "shots": (spec.get("storyboard") or {}).get("shots") or [],
            "shotFrames": per_shot,
            "totalFrames": total_frames,
            "totalSeconds": round(total_seconds, 3),
            "frameMode": "sum",
            "issues": issues,
            "summary": summarize(issues),
            "estimate": estimate_job(
                estimate_input,
                vram_limit_mb=_vram_limit_mb(ctx),
                gpu_supported=_gpu_supported(ctx),
            ),
        }

    @app.post("/api/storyboards/{storyboard_id}/submit")
    async def storyboards_submit(storyboard_id: str) -> dict[str, Any]:
        board = await run_in_threadpool(ctx.storyboards.load, storyboard_id)
        shots = board.get("shots") or []
        if not shots:
            raise StoryboardError("故事板还没有镜头", "STORYBOARD_EMPTY")
        spec = await run_in_threadpool(prepare_spec, board["spec"])
        job = await run_in_threadpool(
            lambda: ctx.runner.submit(spec[0], title=board["title"], extra_args=None)
        )
        return {"job": job}

    # ------------------------------------------------------------------
    # MV workbench
    # ------------------------------------------------------------------
    @app.get("/api/mv/options")
    async def mv_options() -> dict[str, Any]:
        catalog = await run_in_threadpool(ctx.models.scan)
        roles = (catalog or {}).get("roles") or {}
        models: list[dict[str, Any]] = []
        for entry in roles.get("diffusion") or []:
            if not isinstance(entry, dict) or entry.get("engineLoadable") is False:
                continue
            name = str(entry.get("name") or "")
            lowered = name.lower()
            if not any(token in lowered for token in ("ref2va", "singularity", "hybrid")):
                continue
            quant = str(entry.get("quant") or "")
            precision = str(entry.get("precision") or "")
            if quant not in {"int8", "w4a8", "nvfp4"}:
                if precision in {"int4", "w4a8"}:
                    quant = "w4a8"
                elif precision in {"nvfp4", "nvfp4a8"}:
                    quant = "nvfp4"
                else:
                    quant = "int8"
            models.append(
                {
                    "name": name,
                    "value": engine_model_value(entry),
                    "path": str(entry.get("path") or ""),
                    "external": not (
                        entry.get("isPrimary") and entry.get("engineResolvable")
                    ),
                    "quant": quant,
                    "precision": precision,
                    "ditLayout": entry.get("ditLayout"),
                    "experimental": "singularity" not in lowered,
                }
            )
        default = next(
            (item for item in models if "singularity" in item["name"].lower()),
            models[0] if models else None,
        )
        aspects = ["16:9", "9:16", "1:1", "4:3", "3:4", "21:9"]
        resolutions = [
            {"megapixels": 0.3, "label": "0.3 MP"},
            {"megapixels": 0.4, "label": "0.4 MP"},
            {"megapixels": 0.5, "label": "0.5 MP"},
            {"megapixels": 0.6, "label": "0.6 MP"},
            {"megapixels": 0.8, "label": "0.8 MP"},
            {"megapixels": 1.0, "label": "1.0 MP"},
        ]
        dimensions = []
        for aspect in aspects:
            for resolution in resolutions:
                dims = dimensions_for(aspect, resolution["megapixels"])
                if dims:
                    dimensions.append(
                        {
                            "aspect": aspect,
                            "megapixels": resolution["megapixels"],
                            "width": dims[0],
                            "height": dims[1],
                        }
                    )
        return {
            "models": models,
            "defaultCheckpoint": default["value"] if default else "",
            "aspects": aspects,
            "resolutions": resolutions,
            "dimensions": dimensions,
        }

    @app.post("/api/mv/storyboard")
    async def mv_storyboard(payload: MvStoryboardPayload) -> dict[str, Any]:
        skill_id = str(payload.skillId or "").strip()
        extra_skill = ""
        extra_name = ""
        if skill_id:
            try:
                extra_skill = ctx.mv_skills.read_text(skill_id)
                if extra_skill:
                    extra_name = str(ctx.mv_skills.get(skill_id).get("title") or "")
            except MvSkillError as exc:
                raise JobError(exc.message, exc.code) from exc
        return await run_in_threadpool(
            lambda: ctx.prompts.generate_mv_storyboard(
                payload.model_dump(),
                ffmpeg=_ffmpeg_for_thumbs(ctx),
                ffprobe=_ffprobe_for_ctx(ctx),
                extra_skill=extra_skill,
                extra_skill_name=extra_name,
            )
        )

    @app.get("/api/mv/skills")
    async def mv_skills() -> dict[str, Any]:
        return {"skills": await run_in_threadpool(ctx.mv_skills.list)}

    @app.get("/api/mv/skills/{skill_id}")
    async def mv_skill_get(skill_id: str) -> dict[str, Any]:
        try:
            return {"skill": await run_in_threadpool(ctx.mv_skills.get, skill_id)}
        except MvSkillError as exc:
            raise JobError(exc.message, exc.code) from exc

    @app.post("/api/mv/skills")
    async def mv_skill_save(payload: MvSkillPayload) -> dict[str, Any]:
        try:
            return {
                "skill": await run_in_threadpool(
                    lambda: ctx.mv_skills.save(
                        payload.id,
                        title=payload.title,
                        text=payload.text,
                        description=payload.description,
                    )
                )
            }
        except MvSkillError as exc:
            raise JobError(exc.message, exc.code) from exc

    @app.delete("/api/mv/skills/{skill_id}")
    async def mv_skill_delete(skill_id: str) -> dict[str, Any]:
        try:
            return {"deleted": await run_in_threadpool(ctx.mv_skills.delete, skill_id)}
        except MvSkillError as exc:
            raise JobError(exc.message, exc.code) from exc

    @app.post("/api/mv/skills/import")
    async def mv_skill_import(payload: MvSkillImportPayload) -> dict[str, Any]:
        try:
            return {
                "skill": await run_in_threadpool(ctx.mv_skills.import_file, payload.path)
            }
        except MvSkillError as exc:
            raise JobError(exc.message, exc.code) from exc

    @app.post("/api/mv/storyboard/cancel")
    async def mv_storyboard_cancel() -> dict[str, Any]:
        ctx.prompts.cancel()
        return {"cancelled": True}

    @app.post("/api/mv/prompt/validate")
    async def mv_prompt_validate(payload: MvPromptValidatePayload) -> dict[str, Any]:
        def check() -> dict[str, Any]:
            issues, warnings = validate_shot_prompt(
                payload.prompt,
                shot_index=payload.shotIndex,
                song_name=payload.songName,
                singer_name=payload.singerName,
                lyrics_timeline=lyrics_have_timeline(payload.lyrics),
            )
            return {"issues": issues, "warnings": warnings}

        return await run_in_threadpool(check)

    @app.get("/api/mv/projects")
    async def mv_projects() -> dict[str, Any]:
        return {"projects": await run_in_threadpool(ctx.mv.list)}

    @app.post("/api/mv/projects")
    async def mv_project_create(payload: MvProjectPayload) -> dict[str, Any]:
        return {
            "project": await run_in_threadpool(
                lambda: ctx.mv.create(
                    inputs=payload.inputs,
                    storyboard=payload.storyboard,
                    render=payload.render,
                )
            )
        }

    @app.get("/api/mv/projects/{project_id}")
    async def mv_project_get(project_id: str) -> dict[str, Any]:
        return {"project": await run_in_threadpool(ctx.mv.load, project_id)}

    @app.delete("/api/mv/projects/{project_id}")
    async def mv_project_delete(project_id: str) -> dict[str, Any]:
        await run_in_threadpool(ctx.mv.delete, project_id)
        return {"deleted": True}

    @app.patch("/api/mv/projects/{project_id}/render-settings")
    async def mv_project_settings(
        project_id: str, payload: MvRenderSettingsPayload
    ) -> dict[str, Any]:
        patch = payload.model_dump(exclude_none=True)

        def mutate(project: dict[str, Any]) -> dict[str, Any]:
            if any(
                isinstance(shot, dict) and shot.get("status") == "succeeded"
                for shot in project.get("shots") or []
            ):
                raise MvError(
                    "首个分镜已生成，渲染参数已锁定；请先重置渲染",
                    "MV_RENDER_LOCKED",
                )
            render = dict(project.get("render") or {})
            render.update(patch)
            if "selfLift" in patch:
                raw_self_lift = patch.get("selfLift")
                if not isinstance(raw_self_lift, dict):
                    raise MvError("SelfLift 设置不合法", "MV_INVALID")
                try:
                    stage1_steps = int(raw_self_lift.get("stage1Steps", 5) or 5)
                    scale = float(raw_self_lift.get("scale", 2.0) or 2.0)
                except (TypeError, ValueError, OverflowError):
                    raise MvError("SelfLift 设置不合法", "MV_INVALID") from None
                render["selfLift"] = {
                    "enabled": bool(raw_self_lift.get("enabled", True)),
                    "stage1Steps": stage1_steps,
                    "scale": scale,
                }
            aspect = str(render.get("aspect") or "16:9")
            if aspect not in ASPECTS:
                raise MvError(f"不支持的视频比例：{aspect}", "MV_INVALID")
            try:
                megapixels = float(render.get("megapixels") or 0.5)
            except (TypeError, ValueError, OverflowError):
                raise MvError("分辨率不合法", "MV_INVALID") from None
            if not 0.2 <= megapixels <= 1.0:
                raise MvError("分辨率必须在 0.2–1.0 MP 之间", "MV_INVALID")
            render["megapixels"] = megapixels
            render["locked"] = False
            project["render"] = render
            return project

        return {"project": await run_in_threadpool(lambda: ctx.mv.update(project_id, mutate))}

    @app.post("/api/mv/projects/{project_id}/shots/{shot_index}/regenerate")
    async def mv_project_shot_regenerate(
        project_id: str, shot_index: int, payload: MvShotPromptPayload
    ) -> dict[str, Any]:
        return {
            "project": await run_in_threadpool(
                ctx.mvservice.regenerate_shot, project_id, shot_index, payload.prompt
            )
        }

    @app.post("/api/mv/projects/{project_id}/render")
    async def mv_project_render(project_id: str) -> dict[str, Any]:
        _assert_serve_stopped(ctx, "开始 MV 生成")
        return {"project": await run_in_threadpool(ctx.mvservice.start, project_id)}

    @app.post("/api/mv/projects/{project_id}/stop")
    async def mv_project_stop(project_id: str) -> dict[str, Any]:
        return {"project": await run_in_threadpool(ctx.mvservice.stop, project_id)}

    @app.post("/api/mv/projects/{project_id}/merge")
    async def mv_project_merge(project_id: str) -> dict[str, Any]:
        return {"project": await run_in_threadpool(ctx.mvservice.merge, project_id)}

    @app.post("/api/mv/projects/{project_id}/reset-render")
    async def mv_project_reset(project_id: str) -> dict[str, Any]:
        def mutate(project: dict[str, Any]) -> dict[str, Any]:
            project["status"] = "confirmed"
            project["final"] = {
                "status": "pending",
                "path": "",
                "concatPath": "",
                "videoDurationS": 0,
                "audioDurationS": 0,
                "error": "",
            }
            render = dict(project.get("render") or {})
            render["locked"] = False
            project["render"] = render
            for shot in project.get("shots") or []:
                if not isinstance(shot, dict):
                    continue
                shot["status"] = "pending"
                shot["jobId"] = ""
                shot["audioPath"] = ""
                shot["rawPath"] = ""
                shot["videoPath"] = ""
                shot["error"] = ""
                shot["attempts"] = 0
                shot["startedAt"] = ""
                shot["finishedAt"] = ""
            return project

        return {"project": await run_in_threadpool(lambda: ctx.mv.update(project_id, mutate))}

    # ------------------------------------------------------------------
    # director workbench
    # ------------------------------------------------------------------
    @app.get("/api/director/options")
    async def director_options() -> dict[str, Any]:
        catalog = await run_in_threadpool(ctx.models.scan)
        roles = (catalog or {}).get("roles") or {}
        diffusion = [item for item in (roles.get("diffusion") or []) if isinstance(item, dict)]
        upscale_entries = [item for item in (roles.get("upscale") or []) if isinstance(item, dict)]
        vae_entries = [item for item in (roles.get("vae") or []) if isinstance(item, dict)]
        relay = [
            item
            for item in upscale_entries
            if "relayvsr" in str(item.get("name") or "").lower() and "x2" in str(item.get("name") or "").lower()
        ]
        relay_vae = [
            item
            for item in vae_entries
            if "relayvsr" in str(item.get("name") or "").lower() and "x2" in str(item.get("name") or "").lower()
        ]
        ideogram = next((item for item in diffusion if item.get("modelFamily") == "ideogram4"), None)
        aspects = ["9:16", "16:9"]
        resolutions = [{"megapixels": value, "label": f"{value} MP"} for value in (0.3, 0.4, 0.5, 0.6, 0.8, 1.0)]
        dimensions = []
        for aspect in aspects:
            for resolution in resolutions:
                dims = dimensions_for(aspect, resolution["megapixels"])
                if dims:
                    dimensions.append(
                        {
                            "aspect": aspect,
                            "megapixels": resolution["megapixels"],
                            "width": dims[0],
                            "height": dims[1],
                            "width2x": dims[0] * 2,
                            "height2x": dims[1] * 2,
                        }
                    )
        return {
            "aspects": aspects,
            "resolutions": resolutions,
            "dimensions": dimensions,
            "ideogram": {
                "ready": ideogram is not None,
                "name": str((ideogram or {}).get("name") or ""),
                "reason": "" if ideogram is not None else "未找到 Ideogram 4.6 检查点",
            },
            "upscale": {
                "ready": bool(relay),
                "model": str((relay[0] if relay else {}).get("path") or ""),
                "vae": str((relay_vae[0] if relay_vae else {}).get("path") or ""),
                "reason": "" if relay else "未找到 RelayVSR x2 超分模型",
            },
            "selfLift": {"enabled": True, "stage1Steps": 5, "scale": 2.0},
        }

    @app.get("/api/director/projects")
    async def director_projects() -> dict[str, Any]:
        return {"projects": await run_in_threadpool(ctx.director.list)}

    @app.post("/api/director/projects")
    async def director_project_create(payload: DirectorProjectPayload) -> dict[str, Any]:
        return {
            "project": await run_in_threadpool(
                lambda: ctx.director.create(
                    title=payload.title,
                    entry=payload.entry,
                    idea=payload.idea,
                    script=payload.script,
                    g0=payload.g0,
                )
            )
        }

    @app.get("/api/director/projects/{project_id}")
    async def director_project_get(project_id: str) -> dict[str, Any]:
        return {"project": await run_in_threadpool(ctx.director.load, project_id)}

    @app.delete("/api/director/projects/{project_id}")
    async def director_project_delete(project_id: str) -> dict[str, Any]:
        await run_in_threadpool(ctx.director.delete, project_id)
        return {"deleted": True}

    @app.patch("/api/director/projects/{project_id}")
    async def director_project_patch(project_id: str, payload: DirectorPatchPayload) -> dict[str, Any]:
        patch = payload.model_dump(exclude_none=True)

        def mutate(project: dict[str, Any]) -> dict[str, Any]:
            order = ("g0", "outline", "script", "assets", "shots", "compile", "render")
            earliest: str = ""

            def mark(stage: str) -> None:
                nonlocal earliest
                if not earliest or order.index(stage) < order.index(earliest):
                    earliest = stage

            if "title" in patch:
                project["title"] = str(patch["title"])
            if "g0" in patch:
                project["g0"] = normalize_g0(patch["g0"], aspect=str(project["g0"].get("aspect") or ""))
                mark("g0")
            if "space" in patch:
                space = patch["space"] if isinstance(patch["space"], dict) else {}
                project["space"] = {
                    "furniture": [str(x) for x in (space.get("furniture") or [])],
                    "positions": [p for p in (space.get("positions") or []) if isinstance(p, dict)],
                    "directions": [str(x) for x in (space.get("directions") or [])],
                    "doors": [d for d in (space.get("doors") or []) if isinstance(d, dict)],
                }
                mark("shots")
            if "inputs" in patch:
                project["inputs"] = {**project.get("inputs", {}), **(patch.get("inputs") or {})}
                mark("outline")
            if "assets" in patch:
                assets = patch["assets"] if isinstance(patch["assets"], dict) else {}
                project["assets"] = normalize_assets(
                    assets.get("items") or [],
                    aspect=str((project.get("g0") or {}).get("aspect") or "9:16"),
                )
                style = str((project.get("g0") or {}).get("styleBase") or "")
                for item in project["assets"].get("items") or []:
                    if isinstance(item, dict) and str(item.get("prompt") or "").strip():
                        item["prompt"] = apply_style_to_asset_prompt(item.get("prompt"), style)
                mark("assets")
            if "llm" in patch:
                project["llm"] = normalize_llm(patch["llm"])
            if earliest:
                stages = project.setdefault("stages", {})
                start = order.index(earliest)
                for stage in order[start:]:
                    if stage == earliest:
                        if stages.get(stage) in {"done", "confirmed"}:
                            stages[stage] = "ready"
                    elif stages.get(stage) in {"done", "confirmed"}:
                        stages[stage] = "stale"
            return project

        return {"project": await run_in_threadpool(lambda: ctx.director.update(project_id, mutate))}

    @app.post("/api/director/projects/{project_id}/script/skip")
    async def director_script_skip(project_id: str) -> dict[str, Any]:
        return {"project": await run_in_threadpool(ctx.directorservice.skip_script_check, project_id)}

    @app.post("/api/director/projects/{project_id}/outline")
    async def director_outline(project_id: str, payload: DirectorStagePayload | None = None) -> dict[str, Any]:
        body = payload.model_dump() if payload else {}
        return await run_in_threadpool(lambda: ctx.directorservice.generate_stage(project_id, "outline", body))

    @app.post("/api/director/projects/{project_id}/script")
    async def director_script(project_id: str, payload: DirectorStagePayload | None = None) -> dict[str, Any]:
        body = payload.model_dump() if payload else {}
        return await run_in_threadpool(lambda: ctx.directorservice.generate_stage(project_id, "script", body))

    @app.post("/api/director/projects/{project_id}/assets/extract")
    async def director_assets_extract(
        project_id: str, payload: DirectorStagePayload | None = None
    ) -> dict[str, Any]:
        body = payload.model_dump() if payload else {}
        return await run_in_threadpool(lambda: ctx.directorservice.generate_stage(project_id, "assets", body))

    @app.post("/api/director/projects/{project_id}/assets/generate")
    async def director_assets_generate(project_id: str) -> dict[str, Any]:
        _assert_serve_stopped(ctx, "开始导演资产出图")
        return {"project": await run_in_threadpool(ctx.directorservice.start_assets, project_id)}

    @app.post("/api/director/projects/{project_id}/assets/{asset_id}/regenerate")
    async def director_asset_regenerate(
        project_id: str, asset_id: str, payload: DirectorAssetActionPayload
    ) -> dict[str, Any]:
        _assert_serve_stopped(ctx, "开始导演资产出图")
        def mutate(project: dict[str, Any]) -> dict[str, Any]:
            for item in (project.get("assets") or {}).get("items") or []:
                if isinstance(item, dict) and str(item.get("id")) == asset_id:
                    if payload.seed is not None:
                        item["seed"] = payload.seed
                    if payload.prompt is not None and str(payload.prompt).strip():
                        item["prompt"] = apply_style_to_asset_prompt(
                            payload.prompt, (project.get("g0") or {}).get("styleBase")
                        )
                    item["status"] = "pending"
                    item["error"] = ""
                    break
            return project

        await run_in_threadpool(lambda: ctx.director.update(project_id, mutate))
        started = await run_in_threadpool(lambda: ctx.directorservice.start_assets(project_id, asset_id))
        return {"project": started, "started": True}

    @app.patch("/api/director/projects/{project_id}/assets/{asset_id}/voice")
    async def director_asset_voice(
        project_id: str, asset_id: str, payload: DirectorAssetVoicePayload
    ) -> dict[str, Any]:
        return {
            "project": await run_in_threadpool(
                lambda: ctx.directorservice.set_asset_voice(project_id, asset_id, payload.path)
            )
        }

    @app.post("/api/director/projects/{project_id}/shots/split")
    async def director_shots_split(project_id: str, payload: DirectorStagePayload | None = None) -> dict[str, Any]:
        body = payload.model_dump() if payload else {}
        return await run_in_threadpool(lambda: ctx.directorservice.generate_stage(project_id, "shots", body))

    @app.post("/api/director/projects/{project_id}/shots/{shot_index}/compile")
    async def director_shots_compile(
        project_id: str, shot_index: int, payload: DirectorStagePayload | None = None
    ) -> dict[str, Any]:
        body = payload.model_dump() if payload else {}
        body["shotIndex"] = shot_index
        return await run_in_threadpool(lambda: ctx.directorservice.generate_stage(project_id, "compile", body))

    @app.post("/api/director/projects/{project_id}/shots/compile-all")
    async def director_shots_compile_all(
        project_id: str, payload: DirectorStagePayload | None = None
    ) -> dict[str, Any]:
        body = payload.model_dump() if payload else {}
        project = await run_in_threadpool(lambda: ctx.directorservice.compile_all(project_id, body))
        return {"project": project, "stage": "compile"}

    @app.patch("/api/director/projects/{project_id}/shots/{shot_index}")
    async def director_shot_patch(
        project_id: str, shot_index: int, payload: DirectorShotPatchPayload
    ) -> dict[str, Any]:
        patch = payload.model_dump(exclude_none=True)

        def mutate(project: dict[str, Any]) -> dict[str, Any]:
            target = next(
                (s for s in project.get("shots") or [] if isinstance(s, dict) and int(s.get("index") or 0) == shot_index),
                None,
            )
            if target is None:
                raise DirectorError(f"分镜段 {shot_index} 不存在", "DIRECTOR_SHOT_NOT_FOUND")
            structural = False
            for key in ("title", "durationS", "cuts", "ambient", "music", "seam"):
                if key in patch:
                    target[key] = patch[key]
                    structural = structural or key != "title"
            if "promptText" in patch:
                target.setdefault("prompt", {})["text"] = str(patch["promptText"])
                target["prompt"]["stale"] = False
                target["prompt"]["charCount"] = len(str(patch["promptText"]))
            if structural:
                target.setdefault("prompt", {})["stale"] = True
            return project

        return {"project": await run_in_threadpool(lambda: ctx.director.update(project_id, mutate))}

    @app.post("/api/director/projects/{project_id}/validate")
    async def director_validate(project_id: str) -> dict[str, Any]:
        project = await run_in_threadpool(ctx.director.load, project_id)
        return await run_in_threadpool(director_lint.lint_project, project)

    @app.post("/api/director/projects/{project_id}/stages/{name}/confirm")
    async def director_stage_confirm(project_id: str, name: str) -> dict[str, Any]:
        return {"project": await run_in_threadpool(ctx.directorservice.confirm_stage, project_id, name)}

    @app.post("/api/director/projects/{project_id}/stages/{name}/reopen")
    async def director_stage_reopen(project_id: str, name: str) -> dict[str, Any]:
        return {"project": await run_in_threadpool(ctx.directorservice.reopen_stage, project_id, name)}

    @app.patch("/api/director/projects/{project_id}/render-settings")
    async def director_render_settings(
        project_id: str, payload: DirectorRenderSettingsPayload
    ) -> dict[str, Any]:
        patch = payload.model_dump(exclude_none=True)

        def mutate(project: dict[str, Any]) -> dict[str, Any]:
            if any(
                isinstance(shot, dict) and shot.get("status") == "succeeded"
                for shot in project.get("shots") or []
            ):
                raise DirectorError("已有分镜生成完成，渲染参数已锁定；请先重置渲染", "DIRECTOR_RENDER_LOCKED")
            render = dict(project.get("render") or {})
            render.update(patch)
            project["render"] = normalize_render(render)
            return project

        return {"project": await run_in_threadpool(lambda: ctx.director.update(project_id, mutate))}

    @app.post("/api/director/projects/{project_id}/render")
    async def director_render(project_id: str) -> dict[str, Any]:
        _assert_serve_stopped(ctx, "开始导演渲染")
        return {"project": await run_in_threadpool(ctx.directorservice.start_render, project_id)}

    @app.post("/api/director/projects/{project_id}/llm/cancel")
    async def director_llm_cancel(project_id: str) -> dict[str, Any]:
        return await run_in_threadpool(ctx.directorservice.cancel_llm, project_id)

    @app.post("/api/director/projects/{project_id}/stop")
    async def director_stop(project_id: str) -> dict[str, Any]:
        return {"project": await run_in_threadpool(ctx.directorservice.stop, project_id)}

    @app.post("/api/director/projects/{project_id}/shots/{shot_index}/regenerate")
    async def director_shot_regenerate(project_id: str, shot_index: int) -> dict[str, Any]:
        return {"project": await run_in_threadpool(ctx.directorservice.regenerate_shot, project_id, shot_index)}

    @app.post("/api/director/projects/{project_id}/merge")
    async def director_merge(project_id: str) -> dict[str, Any]:
        return {"project": await run_in_threadpool(ctx.directorservice.merge, project_id)}

    @app.post("/api/director/projects/{project_id}/reset-render")
    async def director_reset_render(project_id: str) -> dict[str, Any]:
        return {"project": await run_in_threadpool(ctx.directorservice.reset_render, project_id)}

    @app.post("/api/director/projects/{project_id}/export/feed")
    async def director_export_feed(project_id: str) -> dict[str, Any]:
        return await run_in_threadpool(ctx.directorservice.export_feed, project_id)

    # ------------------------------------------------------------------
    # refmods (M5 · 创作增强)
    # ------------------------------------------------------------------
    @app.get("/api/refmods")
    async def refmods_list() -> dict[str, Any]:
        root = ctx.settings.models_dir()
        return {
            "refmods": await run_in_threadpool(scan_refmods, root),
            "root": str(root),
            "refmodDir": str(Path(root) / "refmods"),
            "limits": refmod_limits(),
        }

    # Exact paths before the parameterised ``/{refmod_id}`` routes, same
    # ordering rule as the storyboard endpoints.
    @app.get("/api/refmods/limits")
    async def refmods_limits() -> dict[str, Any]:
        return {"limits": refmod_limits(), "root": str(ctx.settings.models_dir())}

    @app.post("/api/refmods/preflight")
    async def refmods_preflight(payload: RefModPayload) -> dict[str, Any]:
        raw = payload.spec if payload.spec else {"mode": "refmod"}
        spec, issues = prepare_spec({**raw, "mode": "refmod"})
        if payload.overwrite:
            spec.setdefault("refmod", {})["overwrite"] = True
        context = await _validation_context(spec)
        issues.extend(validate_spec(spec, context))
        issues = dedupe_issues(issues)
        target = refmod_target_path(
            ctx.settings.models_dir(), (spec.get("refmod") or {}).get("outName")
        )
        block = spec.get("refmod") or {}
        return {
            "spec": spec,
            "issues": issues,
            "summary": summarize(issues),
            "target": str(target) if target else "",
            "exists": bool(target and target.exists()),
            "overwrite": bool(block.get("overwrite")),
            # Deliberately not ``estimate``: that key is the render VRAM/time
            # estimate on ``SpecValidation`` and would clash with this build's
            # disk/size hint in the frontend type.
            "buildEstimate": estimate_refmod(
                block.get("outName"),
                dtype=str(block.get("dtype") or "f32"),
                frames=int(block.get("frames") or 1),
            ),
            "preview": preview_command(
                spec,
                engine_exe="tela.exe",
                models_root=ctx.settings.models_dir(),
            ),
        }

    @app.post("/api/refmods")
    async def refmods_create(payload: RefModPayload) -> dict[str, Any]:
        if not payload.spec:
            raise HTTPException(status_code=400, detail="缺少 spec")
        raw = dict(payload.spec)
        raw["mode"] = "refmod"
        spec, _issues = prepare_spec(raw)
        if payload.overwrite:
            spec.setdefault("refmod", {})["overwrite"] = True
        job = await run_in_threadpool(
            lambda: ctx.runner.submit(
                spec,
                title=payload.title or (spec.get("refmod") or {}).get("outName") or "RefMod",
                extra_args=None,
            )
        )
        target = refmod_target_path(
            ctx.settings.models_dir(), (spec.get("refmod") or {}).get("outName")
        )
        return {"job": job, "target": str(target) if target else ""}

    @app.post("/api/refmods/batch")
    async def refmods_batch(payload: RefModBatchPayload) -> dict[str, Any]:
        """Create one RefMod job per image, all from the same wizard template."""
        if not payload.spec:
            raise RefModError("缺少 RefMod 构建参数", "REFMOD_INVALID")
        if not payload.items:
            raise RefModError("请至少选择一张参考图片", "REFMOD_INVALID")
        if len(payload.items) > 50:
            raise RefModError("一次最多批量创建 50 个 RefMod", "REFMOD_INVALID")

        image_suffixes = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
        root = ctx.settings.models_dir()
        if not root:
            raise RefModError("还没有设置模型目录", "REFMOD_ROOT_MISSING")
        prepared: list[tuple[str, str, dict[str, Any], Path]] = []
        names: set[str] = set()
        conflicts: list[str] = []
        for index, item in enumerate(payload.items, start=1):
            source = Path(str(item.path or "")).expanduser()
            if not source.is_file():
                raise RefModError(f"第 {index} 张参考图片不存在：{source}", "REFMOD_INVALID")
            if source.suffix.lower() not in image_suffixes:
                raise RefModError(
                    f"第 {index} 个文件不是图片：{source.name}", "REFMOD_INVALID"
                )
            out_name = str(item.outName or "").strip() or source.stem
            target = refmod_target_path(root, out_name)
            if target is None:
                raise RefModError(
                    f"第 {index} 个输出名不合法：{out_name}", "REFMOD_NAME_INVALID"
                )
            key = target.name.lower()
            if key in names:
                raise RefModError(f"输出名重复：{target.name}", "REFMOD_EXISTS")
            names.add(key)
            if target.exists() and not payload.overwrite:
                conflicts.append(target.name)
            raw = copy.deepcopy(payload.spec)
            raw["mode"] = "refmod"
            raw["refs"] = [{"kind": "image", "path": str(source)}]
            block = raw.setdefault("refmod", {})
            if not isinstance(block, dict):
                block = {}
                raw["refmod"] = block
            block["outName"] = out_name
            block["overwrite"] = bool(payload.overwrite)
            spec, _issues = prepare_spec(raw)
            prepared.append((out_name, str(source), spec, target))
        if conflicts:
            raise RefModError(
                "目标目录已存在同名 RefMod：" + "、".join(conflicts), "REFMOD_EXISTS"
            )

        jobs: list[dict[str, Any]] = []
        for out_name, _source, spec, _target in prepared:
            job = await run_in_threadpool(
                lambda spec=spec, out_name=out_name: ctx.runner.submit(
                    spec, title=out_name, extra_args=None
                )
            )
            jobs.append(job)
        return {
            "jobs": jobs,
            "count": len(jobs),
            "targets": [str(target) for _name, _source, _spec, target in prepared],
        }

    @app.post("/api/refmods/import")
    async def refmods_import(payload: RefModImportPayload) -> dict[str, Any]:
        result = await run_in_threadpool(
            import_refmods,
            ctx.settings.models_dir(),
            payload.paths,
            overwrite=payload.overwrite,
        )
        return result

    @app.get("/api/refmods/{refmod_id}")
    async def refmods_get(refmod_id: str) -> dict[str, Any]:
        return {
            "refmod": await run_in_threadpool(
                find_refmod, ctx.settings.models_dir(), refmod_id
            )
        }

    @app.post("/api/refmods/{refmod_id}/rename")
    async def refmods_rename(refmod_id: str, payload: RefModRenamePayload) -> dict[str, Any]:
        refmod = await run_in_threadpool(
            rename_refmod, ctx.settings.models_dir(), refmod_id, payload.name
        )
        return {"refmod": refmod}

    @app.delete("/api/refmods/{refmod_id}")
    async def refmods_delete(refmod_id: str) -> dict[str, Any]:
        result = await run_in_threadpool(
            delete_refmod,
            ctx.settings.model_roots(),
            ctx.settings.models_dir(),
            refmod_id,
        )
        return {"ok": True, "id": refmod_id, **result}

    # ------------------------------------------------------------------
    # drafts / media
    # ------------------------------------------------------------------
    @app.get("/api/specs")
    async def specs_list() -> dict[str, Any]:
        return {"drafts": await run_in_threadpool(ctx.drafts.list)}

    @app.get("/api/specs/{draft_id}")
    async def specs_get(draft_id: str) -> dict[str, Any]:
        return {"draft": await run_in_threadpool(ctx.drafts.load, draft_id)}

    @app.put("/api/specs/{draft_id}")
    async def specs_put(draft_id: str, payload: DraftPayload) -> dict[str, Any]:
        # Normalize before persisting so a saved draft is always renderable.
        base = payload.spec if payload.spec else {"mode": DEFAULT_MODE}
        spec, _issues = prepare_spec(base)
        draft = await run_in_threadpool(ctx.drafts.save, draft_id, spec, payload.title)
        return {"draft": draft}

    @app.delete("/api/specs/{draft_id}")
    async def specs_delete(draft_id: str) -> dict[str, Any]:
        await run_in_threadpool(ctx.drafts.delete, draft_id)
        return {"ok": True}

    @app.post("/api/media/probe")
    async def media_probe(payload: MediaProbePayload) -> dict[str, Any]:
        wanted = [str(item) for item in payload.paths][:64]
        assets = await run_in_threadpool(lambda: [probe_asset(item) for item in wanted])
        return {"assets": assets}

    @app.post("/api/inpaint/mask")
    async def inpaint_mask(payload: InpaintMaskPayload) -> dict[str, Any]:
        if len(payload.png) > MAX_MASK_BYTES * 4 // 3 + 4:
            raise HTTPException(status_code=413, detail="遮罩 PNG 超过 32 MiB 上限")
        try:
            data = base64.b64decode(payload.png, validate=True)
        except (binascii.Error, ValueError, TypeError):
            raise HTTPException(status_code=400, detail="遮罩数据不是合法的 base64") from None
        try:
            return await run_in_threadpool(
                lambda: save_mask_png(data, session=payload.session, root=paths.data_root())
            )
        except InpaintTooLarge as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from None
        except InpaintError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @app.get("/api/media/preview")
    async def media_preview(path: str, request: Request):
        roots = [ctx.settings.output_dir(), ctx.settings.models_dir(), paths.data_root()]
        allowed = (
            ctx.media.allows(path, roots)
            or _draft_references(ctx, path)
            or _mv_references(ctx, path)
            or _director_references(ctx, path)
            or _job_artifact(ctx, path)
        )
        if not allowed:
            raise HTTPException(status_code=403, detail="该路径不在允许的素材范围内")
        target = Path(os.path.expandvars(os.path.expanduser(path)))
        if not target.is_file():
            raise HTTPException(status_code=404, detail="素材不存在")
        return FileResponse(target, media_type=content_type(target))

    @app.get("/api/media/thumb")
    async def media_thumb(path: str, size: int = 512):
        """Legacy thumbnail endpoint used by the queue page."""
        if (
            not _job_artifact(ctx, path)
            and not _mv_references(ctx, path)
            and not ctx.media.allows(
                path, [ctx.settings.output_dir(), paths.data_root()]
            )
        ):
            raise HTTPException(status_code=403, detail="该路径不在允许的素材范围内")
        target = Path(os.path.expandvars(os.path.expanduser(path)))
        if not target.is_file():
            raise HTTPException(status_code=404, detail="素材不存在")
        cached = await run_in_threadpool(
            lambda: cached_thumb(
                target, size, ctx.library.thumbs_dir, ffmpeg=_ffmpeg_for_thumbs(ctx)
            )
        )
        if cached is None:
            return Response(content=target.read_bytes(), media_type=content_type(target))
        return FileResponse(cached, media_type="image/png")

    # ------------------------------------------------------------------
    # files (作品库与队列的文件访问；只认索引里的路径)
    # ------------------------------------------------------------------
    @app.get("/api/files/meta")
    async def files_meta(path: str) -> dict[str, Any]:
        _require_library_path(ctx, path)
        asset = await run_in_threadpool(probe_asset, path)
        return {"asset": asset}

    @app.get("/api/files/thumb")
    async def files_thumb(path: str, size: int = 512):
        _require_library_path(ctx, path)
        target = Path(os.path.expandvars(os.path.expanduser(path)))
        if not target.is_file():
            raise HTTPException(status_code=404, detail="文件不存在")
        cached = await run_in_threadpool(
            lambda: cached_thumb(
                target, size, ctx.library.thumbs_dir, ffmpeg=_ffmpeg_for_thumbs(ctx)
            )
        )
        if cached is None:
            # Audio has no still frame, and videos need ffmpeg for frame extraction.
            raise HTTPException(status_code=415, detail="该文件没有可用的缩略图")
        return FileResponse(cached, media_type="image/png")

    @app.get("/api/files/stream")
    async def files_stream(request: Request, path: str):
        _require_library_path(ctx, path)
        target = Path(os.path.expandvars(os.path.expanduser(path)))
        if not target.is_file():
            raise HTTPException(status_code=404, detail="文件不存在")
        return _range_response(request, target)

    # ------------------------------------------------------------------
    # jobs
    # ------------------------------------------------------------------
    @app.get("/api/jobs")
    async def jobs_list(status: str = "", limit: int = 200) -> dict[str, Any]:
        wanted = (status or "").strip()
        if wanted and wanted not in {"queued", "running", "succeeded", "failed", "cancelled", "interrupted"}:
            raise HTTPException(status_code=400, detail=f"未知的任务状态：{wanted}")
        items = await run_in_threadpool(ctx.jobs.list, wanted or None, limit)
        return {"jobs": items}

    @app.post("/api/jobs")
    async def jobs_create(payload: JobPayload) -> dict[str, Any]:
        if not payload.spec:
            raise HTTPException(status_code=400, detail="缺少 spec")
        job = await run_in_threadpool(
            lambda: ctx.runner.submit(payload.spec, title=payload.title, extra_args=None)
        )
        return {"job": job}

    @app.post("/api/jobs/batch")
    async def jobs_batch(payload: BatchPayload) -> dict[str, Any]:
        """Enqueue a seed sweep, or the cartesian product of the request's axes."""
        if not payload.spec:
            raise HTTPException(status_code=400, detail="缺少 spec")
        if payload.failurePolicy not in JobRunner.FAILURE_POLICIES:
            raise JobError("未知的失败策略：{}".format(payload.failurePolicy), "JOB_POLICY_INVALID")
        spec = dict(payload.spec)
        out = dict(spec.get("output") or {})
        if payload.seed is not None:
            out["seed"] = int(payload.seed)
        if payload.nameTemplate.strip():
            out["nameTemplate"] = payload.nameTemplate.strip()
        spec["output"] = out
        try:
            rows = await run_in_threadpool(
                lambda: expand_matrix(
                    spec,
                    seed_count=payload.count,
                    seed_step=payload.seedStep,
                    steps=payload.steps,
                    samplers=payload.samplers,
                    sizes=payload.sizes,
                    cfgs=payload.cfgs,
                )
            )
        except BatchPlanError as exc:
            raise JobError(exc.message, exc.code) from exc
        base_title = payload.title or "批量"
        jobs: list[dict[str, Any]] = []
        for index, row in enumerate(rows):
            axes = row["output"].get("axes") or {}
            name = batch_title(base_title, index, axes) if len(rows) > 1 else base_title
            jobs.append(
                await run_in_threadpool(
                    lambda spec=row, name=name: ctx.runner.submit(
                        spec, title=name, extra_args=None, failure_policy=payload.failurePolicy
                    )
                )
            )
        return {"jobs": jobs, "count": len(jobs), "policy": payload.failurePolicy}

    @app.post("/api/jobs/batch-delete")
    async def jobs_batch_delete(payload: BatchDeletePayload) -> dict[str, Any]:
        """Delete many finished job records; active jobs stay and are reported."""
        ids = _batch_delete_ids(payload.ids, "JOB_BATCH_INVALID")

        def run() -> dict[str, Any]:
            deleted: list[str] = []
            failed: list[dict[str, str]] = []
            for job_id in ids:
                try:
                    job = ctx.jobs.get(job_id)
                except JobError as exc:
                    failed.append({"id": job_id, "code": exc.code, "message": exc.message})
                    continue
                if job["status"] in {"queued", "running"}:
                    failed.append(
                        {
                            "id": job_id,
                            "code": "JOB_ACTIVE",
                            "message": "任务仍在进行中，请先取消再删除",
                        }
                    )
                    continue
                try:
                    ctx.jobs.delete(job_id)
                except JobError as exc:
                    failed.append({"id": job_id, "code": exc.code, "message": exc.message})
                    continue
                except Exception as exc:  # noqa: BLE001 - reported per id
                    log.exception("batch delete failed for job %s", job_id)
                    failed.append(
                        {"id": job_id, "code": "JOB_DELETE_FAILED", "message": str(exc)}
                    )
                    continue
                deleted.append(job_id)
                ctx.bus.publish("job.deleted", {"jobId": job_id})
            return {
                "deleted": deleted,
                "deletedCount": len(deleted),
                "failed": failed,
            }

        return await run_in_threadpool(run)

    @app.get("/api/queue/export")
    async def queue_export(includeFinished: bool = True, limit: int = 200) -> dict[str, Any]:
        status = None if includeFinished else "queued"
        jobs = await run_in_threadpool(ctx.jobs.list, status, max(1, min(int(limit), 500)))
        # ``JobStore.list`` omits the spec on purpose; read it back per job so the
        # export stays self-contained without widening the list payload.
        with_specs: list[dict[str, Any]] = []
        for item in jobs:
            try:
                with_specs.append(await run_in_threadpool(ctx.jobs.get, item["id"]))
            except JobError:
                # A job deleted between the two reads is simply not exported.
                continue
        try:
            queue = await run_in_threadpool(export_jobs, with_specs)
        except ValueError as exc:
            raise JobError(str(exc), "QUEUE_EMPTY") from exc
        return {"queue": queue, "count": len(queue["jobs"])}

    @app.post("/api/queue/import")
    async def queue_import(payload: dict[str, Any]) -> dict[str, Any]:
        """Enqueue every spec in an exported queue. One bad spec is skipped, not fatal."""
        try:
            planned = await run_in_threadpool(plan_import, payload.get("queue"))
        except ValueError as exc:
            raise JobError(str(exc), "QUEUE_IMPORT_INVALID") from exc
        policy = str(payload.get("failurePolicy") or "continue")
        if policy not in JobRunner.FAILURE_POLICIES:
            raise JobError(f"未知的失败策略：{policy}", "JOB_POLICY_INVALID")
        jobs: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        for index, entry in enumerate(planned, start=1):
            name = entry["title"] or f"导入 · #{index}"

            def submit_entry(entry: dict[str, Any] = entry, name: str = name) -> dict[str, Any]:
                spec = entry["spec"]
                if str(spec.get("kind") or "") in {ASR_KIND, CLONE_KIND}:
                    return ctx.audio.submit_spec(spec, title=name)
                return ctx.runner.submit(spec, title=name, extra_args=None, failure_policy=policy)

            try:
                job = await run_in_threadpool(submit_entry)
            except JobError as exc:
                # One bad spec must not throw away the rest of the file.
                skipped.append({"index": index, "title": name, "code": exc.code, "message": exc.message})
                continue
            jobs.append(job)
        return {"jobs": jobs, "count": len(jobs), "skipped": skipped}

    @app.get("/api/jobs/{job_id}")
    async def jobs_get(job_id: str) -> dict[str, Any]:
        return {"job": await run_in_threadpool(ctx.jobs.get, job_id)}

    @app.get("/api/jobs/{job_id}/preview")
    async def jobs_preview(job_id: str) -> Response:
        """Latest low-resolution sampling preview, as a PNG.

        The image is written atomically by the runner; this route only checks
        that the job exists (so a deleted job cannot leak a stale file) and
        serves the one path derived from the job id.  There is no arbitrary
        ``path`` parameter here on purpose.

        The bytes are read into memory instead of streamed with ``FileResponse``:
        the runner replaces the same path every ~250 ms, and a streaming handle
        kept the file open long enough for the replacement to fail on Windows
        (dropping frames exactly while the UI was already lagging).
        """
        await run_in_threadpool(ctx.jobs.get, job_id)
        target = ctx.jobs.preview_path(job_id)

        def _read() -> bytes | None:
            for attempt in range(3):
                try:
                    return target.read_bytes()
                except FileNotFoundError:
                    return None
                except PermissionError:
                    if attempt == 2:
                        raise
                    time.sleep(0.02)
            return None

        data = await run_in_threadpool(_read)
        if data is None:
            raise HTTPException(status_code=404, detail="该任务还没有采样预览")
        return Response(
            content=data,
            media_type="image/png",
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )

    @app.get("/api/jobs/{job_id}/logs")
    async def jobs_logs(job_id: str, after: int = 0, limit: int = 500) -> dict[str, Any]:
        # Fail with 404 rather than returning an empty log for an unknown job.
        await run_in_threadpool(ctx.jobs.get, job_id)
        return await run_in_threadpool(ctx.jobs.read_logs, job_id, after=after, limit=limit)

    @app.post("/api/jobs/{job_id}/cancel")
    async def jobs_cancel(job_id: str) -> dict[str, Any]:
        if await run_in_threadpool(ctx.is_audio_job, job_id):
            running = await run_in_threadpool(ctx.audio.cancel, job_id)
        else:
            running = await run_in_threadpool(ctx.runner.cancel, job_id)
        return {"job": running}

    @app.post("/api/jobs/{job_id}/retry")
    async def jobs_retry(job_id: str) -> dict[str, Any]:
        if await run_in_threadpool(ctx.is_audio_job, job_id):
            job = await run_in_threadpool(ctx.audio.retry, job_id)
        else:
            job = await run_in_threadpool(ctx.runner.retry, job_id)
        return {"job": job}

    @app.post("/api/jobs/{job_id}/reveal")
    async def jobs_reveal(job_id: str) -> dict[str, Any]:
        job = await run_in_threadpool(ctx.jobs.get, job_id)
        artifacts = job.get("artifacts") or []
        if not artifacts:
            raise HTTPException(status_code=404, detail="该任务没有产物")
        target = Path(str(artifacts[0].get("path") or ""))
        if not target.exists():
            raise HTTPException(status_code=404, detail="产物文件已不存在")
        ok = await run_in_threadpool(_reveal_path, target)
        return {"ok": ok, "path": str(target)}

    @app.delete("/api/jobs/{job_id}")
    async def jobs_delete(job_id: str) -> dict[str, Any]:
        """Remove a finished job's record. Running/queued jobs must be cancelled first."""
        job = await run_in_threadpool(ctx.jobs.get, job_id)
        if job["status"] in {"queued", "running"}:
            raise JobError("任务仍在进行中，请先取消再删除", "JOB_ACTIVE")
        # Artefacts are the user's output files; only the job record is removed.
        await run_in_threadpool(ctx.jobs.delete, job_id)
        ctx.bus.publish("job.deleted", {"jobId": job_id})
        return {"ok": True, "jobId": job_id}

    # ------------------------------------------------------------------
    # library
    # ------------------------------------------------------------------
    @app.get("/api/library")
    async def library_list(
        query: str = "",
        kind: str = "",
        mode: str = "",
        favorite: str = "",
        sort: str = "newest",
        limit: int = 60,
        offset: int = 0,
        refresh: bool = False,
    ) -> dict[str, Any]:
        if refresh:
            await run_in_threadpool(_scan_library, ctx)
        fav: bool | None = None
        if favorite in {"1", "true"}:
            fav = True
        elif favorite in {"0", "false"}:
            fav = False
        return await run_in_threadpool(
            lambda: ctx.library.list(
                query=query, kind=kind, mode=mode, favorite=fav,
                limit=limit, offset=offset, sort=sort,
            )
        )

    @app.post("/api/library/scan")
    async def library_scan() -> dict[str, Any]:
        stats = await run_in_threadpool(_scan_library, ctx)
        return {"scan": stats}

    @app.post("/api/library/batch-delete")
    async def library_batch_delete(payload: BatchDeletePayload) -> dict[str, Any]:
        """Remove many index entries; disk files and sidecars are always kept."""
        ids = _batch_delete_ids(payload.ids, "LIBRARY_BATCH_INVALID")

        def run() -> dict[str, Any]:
            deleted: list[str] = []
            failed: list[dict[str, str]] = []
            for key in ids:
                try:
                    ctx.library.delete(key, delete_file=False)
                except KeyError:
                    failed.append(
                        {
                            "id": key,
                            "code": "LIBRARY_NOT_FOUND",
                            "message": "作品不存在或已被删除",
                        }
                    )
                    continue
                except OSError as exc:
                    failed.append(
                        {
                            "id": key,
                            "code": "LIBRARY_DELETE_FAILED",
                            "message": str(exc),
                        }
                    )
                    continue
                except Exception as exc:  # noqa: BLE001 - reported per id
                    log.exception("batch delete failed for library item %s", key)
                    failed.append(
                        {"id": key, "code": "LIBRARY_DELETE_FAILED", "message": str(exc)}
                    )
                    continue
                deleted.append(key)
            return {
                "deleted": deleted,
                "deletedCount": len(deleted),
                "failed": failed,
            }

        return await run_in_threadpool(run)

    @app.get("/api/library/{item_id}")
    async def library_item(item_id: str) -> dict[str, Any]:
        try:
            item = await run_in_threadpool(ctx.library.get, item_id)
        except KeyError as exc:
            raise JobError("作品不存在或已被删除", "LIBRARY_NOT_FOUND") from exc
        return {"item": item}

    @app.patch("/api/library/{item_id}")
    async def library_update(item_id: str, payload: LibraryPatch) -> dict[str, Any]:
        try:
            item = await run_in_threadpool(
                lambda: ctx.library.update(item_id, favorite=payload.favorite, tags=payload.tags)
            )
        except KeyError as exc:
            raise JobError("作品不存在或已被删除", "LIBRARY_NOT_FOUND") from exc
        return {"item": item}

    @app.delete("/api/library/{item_id}")
    async def library_delete(item_id: str, delete_file: bool = False) -> dict[str, Any]:
        try:
            result = await run_in_threadpool(
                lambda: ctx.library.delete(item_id, delete_file=delete_file)
            )
        except KeyError as exc:
            raise JobError("作品不存在或已被删除", "LIBRARY_NOT_FOUND") from exc
        except OSError as exc:
            raise JobError(str(exc), "LIBRARY_DELETE_FAILED") from exc
        return result

    @app.post("/api/library/{item_id}/export")
    async def library_export(item_id: str, payload: LibraryExportPayload) -> dict[str, Any]:
        """Copy one indexed artifact to a user-chosen path.

        The browser download attribute does not fire inside WebView2; the UI
        opens the native save dialog and asks the backend to write the copy,
        matching the audio-job and storyboard export paths.
        """
        try:
            item = await run_in_threadpool(ctx.library.get, item_id)
        except KeyError as exc:
            raise JobError("作品不存在或已被删除", "LIBRARY_NOT_FOUND") from exc
        source = Path(str(item.get("path") or ""))
        if not source.is_file():
            raise HTTPException(status_code=404, detail="产物文件不存在")
        return await run_in_threadpool(_copy_to_chosen_path, source, payload.path)

    @app.get("/api/library/{item_id}/spec")
    async def library_spec(item_id: str) -> dict[str, Any]:
        jobs = await run_in_threadpool(lambda: _recent_jobs(ctx))
        spec = await run_in_threadpool(lambda: ctx.library.spec_for(item_id, jobs))
        if spec is None:
            raise JobError("这个作品没有可复现的参数", "LIBRARY_NO_SPEC")
        # Job snapshots record what was submitted, which can be a partial spec
        # (no refs/sampling/loras). Normalize before handing it to the workbench,
        # otherwise the editor renders against missing sections.
        try:
            normalized, _issues = await run_in_threadpool(prepare_spec, spec)
        except SpecError:
            normalized = spec
        return {"spec": normalized}

    @app.get("/api/library/{item_id}/renderspec")
    async def library_renderspec(item_id: str) -> dict[str, Any]:
        try:
            item = await run_in_threadpool(ctx.library.get, item_id)
        except KeyError as exc:
            raise JobError("作品不存在或已被删除", "LIBRARY_NOT_FOUND") from exc
        ffprobe: str | None = None
        try:
            ffmpeg = str(((await run_in_threadpool(ctx.deps.public)).get("ffmpeg") or {}).get("path") or "")
            if ffmpeg:
                candidate = Path(ffmpeg).with_name("ffprobe.exe")
                if candidate.is_file():
                    ffprobe = str(candidate)
        except Exception:
            ffprobe = None
        raw, issues = await run_in_threadpool(
            lambda: renderspec.extract(item.get("path"), ffprobe=ffprobe)
        )
        if raw is None:
            raise JobError(
                "成品里没有可读取的渲染参数",
                "LIBRARY_NO_RENDERSPEC",
                "；".join(issue.get("message", "") for issue in issues),
            )
        mapped, more = await run_in_threadpool(renderspec.to_app_spec, raw)
        try:
            normalized, _ = await run_in_threadpool(prepare_spec, mapped)
        except SpecError:
            normalized = mapped
        return {
            "spec": normalized,
            "source": item.get("path"),
            "issues": [*issues, *more],
        }

    @app.post("/api/library/{item_id}/replay")
    async def library_replay(item_id: str) -> dict[str, Any]:
        try:
            item = await run_in_threadpool(ctx.library.get, item_id)
        except KeyError as exc:
            raise JobError("作品不存在或已被删除", "LIBRARY_NOT_FOUND") from exc
        source = Path(str(item.get("path") or ""))
        if not source.is_file():
            raise JobError("作品文件不存在，无法回放", "LIBRARY_NOT_FOUND", str(source))
        spec = {
            "mode": "replay",
            "replay": {"from": str(source)},
            "output": {
                "dir": str(source.parent),
                "name": f"{source.stem}_replay{source.suffix}",
            },
        }
        job = await run_in_threadpool(
            lambda: ctx.runner.submit(spec, title=f"复现 {item.get('name') or source.name}")
        )
        return {"job": job}

    # ------------------------------------------------------------------
    # settings / filesystem
    # ------------------------------------------------------------------
    @app.get("/api/settings")
    async def settings_get() -> dict[str, Any]:
        return ctx.settings.public()

    @app.put("/api/settings")
    async def settings_put(payload: SettingsPayload) -> dict[str, Any]:
        patch = payload.patch if payload.patch is not None else payload.settings
        if not isinstance(patch, dict):
            raise HTTPException(status_code=400, detail="settings 必须是对象")
        _guard_llm_model_switch(ctx, patch)
        data = await run_in_threadpool(ctx.settings.update, patch)
        # The model root or a tool path may have just changed; doctor's verdict
        # describes the old one. Drop every root-dependent cache so the next
        # read is honest (this also makes a newly pinned audio.cpp path appear
        # without restarting).
        ctx.doctor.invalidate()
        ctx.deps.invalidate()
        ctx.models.scan(refresh=True)
        return {"settings": data, "resolved": ctx.settings.public()["resolved"], "env": ctx.settings.env_for_engine()}

    @app.post("/api/fs/pick")
    async def fs_pick(payload: PickPayload) -> dict[str, Any]:
        try:
            paths_out = await run_in_threadpool(
                pick_dialog,
                payload.kind,
                title=payload.title,
                initial_dir=payload.initialDir,
                filters=payload.filters,
                default_name=payload.defaultName,
            )
        except Exception as exc:  # noqa: BLE001 - native dialog failures are opaque
            log.exception("file picker failed (kind=%s)", payload.kind)
            raise HTTPException(
                status_code=500,
                detail=f"无法打开系统选择框：{exc}",
            ) from exc
        # Anything the user just chose through the native dialog is previewable.
        ctx.media.remember_many(paths_out)
        return {"paths": paths_out}

    @app.post("/api/fs/probe")
    async def fs_probe(payload: ProbePayload) -> dict[str, Any]:
        result = await run_in_threadpool(_probe_path, payload.path)
        # A path typed by hand is checked here, not picked through the native
        # dialog (which remembers it in MediaGuard).  Remember an existing
        # media file too, otherwise inline previews of it get 403.
        if result.get("isFile"):
            ctx.media.remember(result["path"])
        return result

    @app.post("/api/fs/reveal")
    async def fs_reveal(payload: RevealPayload) -> dict[str, Any]:
        target = Path(os.path.expandvars(os.path.expanduser(payload.path or "")))
        if not target.exists():
            raise HTTPException(status_code=404, detail="路径不存在")
        ok = await run_in_threadpool(_reveal_path, target)
        return {"ok": ok, "path": str(target)}

    @app.post("/api/fs/open")
    async def fs_open(payload: ProbePayload) -> dict[str, Any]:
        target = Path(os.path.expandvars(os.path.expanduser(payload.path or "")))
        if not target.exists():
            raise HTTPException(status_code=404, detail="路径不存在")
        ok = await run_in_threadpool(_open_path, target)
        return {"ok": ok, "path": str(target)}

    # ------------------------------------------------------------------
    # events / window
    # ------------------------------------------------------------------
    @app.get("/api/events")
    async def events(request: Request) -> StreamingResponse:
        last_id = request.headers.get("last-event-id") or request.query_params.get("since")
        since = int(last_id) if last_id and last_id.isdigit() else None

        async def gen():
            try:
                async for chunk in ctx.bus.stream(since):
                    yield chunk
            except Exception:  # pragma: no cover - client disconnect
                return

        return StreamingResponse(
            gen(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/api/window/focus")
    async def window_focus() -> dict[str, Any]:
        ok = await run_in_threadpool(focus_window, paths.APP_TITLE)
        return {"ok": ok}

    @app.get("/api/instance")
    async def instance_info() -> dict[str, Any]:
        return {
            "pid": os.getpid(),
            "port": ctx.port,
            "token": ctx.token,
            "dataRoot": str(paths.data_root()),
            "externalEngine": ctx.external_engine,
        }

    @app.post("/api/shutdown")
    async def shutdown() -> dict[str, Any]:
        ctx.shutting_down = True
        return {"ok": True, "message": "后端将在窗口关闭后退出"}

    # ------------------------------------------------------------------
    # static SPA
    # ------------------------------------------------------------------
    dist = paths.web_dist()
    if dist.is_dir() and (dist / "index.html").is_file():
        from fastapi.staticfiles import StaticFiles

        app.mount("/", StaticFiles(directory=str(dist), html=True), name="web")
    else:

        @app.get("/", response_class=HTMLResponse)
        async def dev_placeholder() -> str:
            return _placeholder_html(dist)

        @app.get("/{asset:path}")
        async def dev_fallback(asset: str):
            candidate = paths.web_dist() / asset
            if candidate.is_file():
                return FileResponse(candidate)
            return HTMLResponse(_placeholder_html(dist), status_code=200)

    return app


# ----------------------------------------------------------------------
# diagnostics
# ----------------------------------------------------------------------
def _build_diagnostics(ctx: AppContext, options: DiagnosticsPayload) -> Path:
    out_dir = paths.data_root() / "diagnostics"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = out_dir / f"tela-diagnostics-{stamp}.zip"

    meta = {
        "app": {"version": __version__, "pid": os.getpid(), "port": ctx.port},
        "platform": {
            "os": os.environ.get("OS", ""),
            "arch": os.environ.get("PROCESSOR_ARCHITECTURE", ""),
        },
        "paths": {
            "dataRoot": str(paths.data_root()),
            "engineRoot": str(paths.engine_root()),
            "models": str(ctx.settings.models_dir()),
            "output": str(ctx.settings.output_dir()),
            "logs": str(paths.logs_dir()),
        },
        "settings": _redact(ctx.settings.data) if options.includeSettings else "<omitted>",
        "engine": ctx.engine.public_state(),
        "createdAt": now_iso(),
    }
    doctor = ctx.doctor.cached()
    if doctor is None:
        try:
            doctor = ctx.engine.doctor()
        except EngineError as exc:
            doctor = {"available": False, "error": exc.as_dict()}

    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("meta.json", json.dumps(meta, ensure_ascii=False, indent=2))
        if options.includeSettings:
            zf.writestr(
                "settings.redacted.json",
                json.dumps(_redact(ctx.settings.data), ensure_ascii=False, indent=2),
            )
        zf.writestr("doctor.json", json.dumps(doctor, ensure_ascii=False, indent=2))
        zf.writestr(
            "README.txt",
            "Tela Desktop 诊断包\n\n"
            "包含应用/引擎/硬件状态与设置（已脱敏）。\n"
            "提示词、模型权重与作品不包含在此包中。\n",
        )
        if options.includeLogs:
            logs_dir = paths.logs_dir()
            for log_file in sorted(logs_dir.glob("app-*.log"), key=lambda p: p.stat().st_mtime, reverse=True)[:2]:
                try:
                    zf.write(log_file, arcname=f"logs/{log_file.name}")
                except OSError:
                    pass
    return target


def _gpu_supported(ctx: AppContext) -> bool | None:
    """Hardware readiness gate, shared by the estimate and the engine installer.

    ``None`` means "could not tell" (hardware probing is best effort); callers
    must then behave as before rather than inventing a verdict.
    """
    try:
        state = ctx.hardware.get()
    except Exception:  # pragma: no cover - hardware probing is best effort
        return None
    readiness = (state or {}).get("readiness") or {}
    if not readiness:
        return None
    level = str(readiness.get("level") or "")
    if not level:
        return None
    return level != "block"


def _gpu_needs_sm75_kernel(ctx: AppContext) -> bool:
    """True for Turing cards, whose official engine package lacks an sm_75 kernel."""
    try:
        state = ctx.hardware.get()
    except Exception:  # pragma: no cover - hardware probing is best effort
        return False
    gpu = (state or {}).get("gpu") or {}
    return str(gpu.get("smArch") or "") == "sm_75"


def _assert_gpu_supported(ctx: AppContext, action: str) -> None:
    """Refuse work that can never succeed on this machine's GPU."""
    if _gpu_supported(ctx) is not False:
        return
    state = ctx.hardware.get()
    readiness = (state or {}).get("readiness") or {}
    reasons = "；".join(readiness.get("reasons") or []) or str(readiness.get("detail") or "")
    raise EngineError(
        "ENGINE_GPU_UNSUPPORTED",
        f"当前 GPU 不在 tela 支持范围，无法{action}",
        reasons or "仅支持 RTX 20/30/40/50 与 GTX 16 系（sm_75 / sm_86 / sm_89 / sm_120 / sm_121）。",
    )


def _vram_limit_mb(ctx: AppContext) -> int | None:
    """Detected GPU memory, used to grade the estimate; None when unknown."""
    try:
        state = ctx.hardware.get()
    except Exception:  # pragma: no cover - hardware probing is best effort
        return None
    gpu = (state or {}).get("gpu") or {}
    memory = gpu.get("memoryMb")
    try:
        value = int(memory)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _assert_no_running_job(ctx: AppContext) -> None:
    """Engine changes must not race a render that is already running."""
    try:
        running = ctx.jobs.list("running", 1)
    except OSError:
        return
    if not running:
        return
    job = running[0]
    raise EngineError(
        "ENGINE_BUSY",
        "有任务正在运行，请先取消或等待完成后切换引擎",
        f"{job.get('id')} · {job.get('title') or '未命名任务'}",
    )


def _assert_serve_stopped(ctx: AppContext, action: str) -> None:
    """Engine files are in use while ``tela serve`` runs; never swap them."""
    try:
        running = ctx.serve.is_running()
    except Exception:  # pragma: no cover - defensive
        return
    if not running:
        return
    raise ServeError(
        "SERVE_BUSY",
        f"tela serve 正在运行，暂不能{action}",
        "请先在「服务」页停止服务；引擎文件被服务进程占用时切换/更新会失败。",
    )


def _recent_jobs(ctx: AppContext, limit: int = 200) -> list[dict[str, Any]]:
    """Recent job snapshots, newest first; unreadable entries are skipped."""
    result: list[dict[str, Any]] = []
    try:
        summaries = ctx.jobs.list(None, limit)
    except OSError:
        return result
    for summary in summaries:
        try:
            result.append(ctx.jobs.get(summary["id"]))
        except (JobError, OSError):
            continue
    return result


def _scan_library(ctx: AppContext) -> dict[str, int]:
    """Index job artefacts plus the configured output directory."""
    return ctx.library.scan([ctx.settings.output_dir()], _recent_jobs(ctx))


def _ffmpeg_for_thumbs(ctx: AppContext) -> str | None:
    """Path to a usable ffmpeg for video thumbnails, or ``None``.

    Uses the same resolution as the dependency panel (pinned override → global
    ``PATH`` → app-managed install), so installing FFmpeg from settings starts
    producing video thumbnails without a restart. Thumbnailing is best effort:
    a broken probe must never turn a list request into an error.
    """
    try:
        info = ctx.deps.resolve(FFMPEG)
    except Exception:  # noqa: BLE001 - decorative asset, never fail the request
        log.debug("ffmpeg discovery for thumbnails failed", exc_info=True)
        return None
    path = str(info.path or "")
    if path and Path(path).is_file():
        return path
    return None


def _ffprobe_for_ctx(ctx: AppContext) -> str | None:
    """Resolve ffprobe next to the discovered ffmpeg (or on ``PATH``)."""
    ffmpeg = _ffmpeg_for_thumbs(ctx)
    if ffmpeg:
        sibling = Path(ffmpeg).with_name("ffprobe.exe")
        if sibling.is_file():
            return str(sibling)
    return shutil.which("ffprobe")


def _copy_to_chosen_path(source: Path, raw_path: str) -> dict[str, Any]:
    """Copy a product to a native-dialog destination, appending its suffix."""
    text = str(raw_path or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="缺少保存路径")
    target = Path(os.path.expandvars(os.path.expanduser(text)))
    if target.is_dir():
        raise HTTPException(status_code=400, detail="保存路径必须是一个文件")
    if not target.suffix:
        target = target.with_suffix(source.suffix)
    if not target.parent.is_dir():
        raise HTTPException(status_code=400, detail=f"目标目录不存在：{target.parent}")
    try:
        if target.resolve() != source.resolve():
            shutil.copy2(source, target)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"无法保存文件：{exc}") from exc
    return {"ok": True, "path": str(target), "sizeBytes": target.stat().st_size}


def _require_library_path(ctx: AppContext, raw: str) -> None:
    """Only indexed artefacts (or this app's job outputs) may be streamed."""
    if ctx.library.path_allowed(raw) or _job_artifact(ctx, raw):
        return
    raise HTTPException(status_code=403, detail="该文件不在作品库索引中")


def _range_response(request: Request, target: Path) -> Response:
    """Serve a file with HTTP Range support so <video> can seek."""
    try:
        total = target.stat().st_size
    except OSError as exc:
        raise HTTPException(status_code=404, detail="文件不存在") from exc
    media_type = content_type(target)
    range_header = request.headers.get("range") or ""
    match = re.match(r"bytes=(\d*)-(\d*)", range_header.strip()) if range_header else None
    if not match:
        return FileResponse(target, media_type=media_type, headers={"Accept-Ranges": "bytes"})

    raw_start, raw_end = match.group(1), match.group(2)
    if raw_start:
        start = int(raw_start)
        end = int(raw_end) if raw_end else total - 1
    else:
        # Suffix range: "bytes=-500" means the last 500 bytes.
        length = int(raw_end) if raw_end else 0
        start = max(0, total - length)
        end = total - 1
    start = max(0, min(start, total - 1))
    end = max(start, min(end, total - 1))
    chunk_size = max(1, end - start + 1)

    def iterator():
        remaining = chunk_size
        offset = start
        with target.open("rb") as handle:
            handle.seek(offset)
            while remaining > 0:
                data = handle.read(min(256 * 1024, remaining))
                if not data:
                    break
                remaining -= len(data)
                yield data

    headers = {
        "Content-Range": f"bytes {start}-{end}/{total}",
        "Accept-Ranges": "bytes",
        "Content-Length": str(chunk_size),
    }
    return StreamingResponse(iterator(), status_code=206, media_type=media_type, headers=headers)


def _job_artifact(ctx: AppContext, raw: str) -> bool:
    """True when `raw` is an artefact recorded on one of this app's jobs."""
    wanted = _normalize_path(raw)
    if not wanted:
        return False
    try:
        for job in ctx.jobs.list(None, 500):
            full = ctx.jobs.get(job["id"])
            for artifact in full.get("artifacts") or []:
                if _normalize_path(artifact.get("path")) == wanted:
                    return True
    except (JobError, OSError):
        return False
    return False


def _reveal_path(path: Path) -> bool:
    try:
        if path.is_dir():
            os.startfile(str(path))  # type: ignore[attr-defined]
        else:
            import subprocess

            subprocess.Popen(["explorer", "/select,", str(path)])
        return True
    except OSError:
        return False


def _open_path(path: Path) -> bool:
    try:
        os.startfile(str(path))  # type: ignore[attr-defined]
        return True
    except OSError:
        return False


def _draft_references(ctx: AppContext, raw: str) -> bool:
    """True when a saved draft references this asset, so reopening stays previewable."""
    wanted = _normalize_path(raw)
    if not wanted:
        return False
    for item in ctx.drafts.list():
        try:
            draft = ctx.drafts.load(item["id"])
        except DraftError:
            continue
        for candidate in _spec_asset_paths(draft.get("spec") or {}):
            if _normalize_path(candidate) == wanted:
                return True
    return False


def _mv_references(ctx: AppContext, raw: str) -> bool:
    """True when a saved MV project references this file.

    User songs and singer images live outside the app data root, so the
    in-process ``MediaGuard`` memory is empty after a restart.  Reading the MV
    store keeps old projects previewable without widening the global whitelist.
    """
    wanted = _normalize_path(raw)
    if not wanted:
        return False
    for item in ctx.mv.list():
        try:
            project = ctx.mv.load(str(item["id"]))
        except MvError:
            continue
        inputs = project.get("inputs") if isinstance(project.get("inputs"), dict) else {}
        candidates = [inputs.get("audioPath"), inputs.get("imagePath")]
        for shot in project.get("shots") or []:
            if isinstance(shot, dict):
                candidates.extend(
                    [shot.get("audioPath"), shot.get("rawPath"), shot.get("videoPath")]
                )
        final = project.get("final") if isinstance(project.get("final"), dict) else {}
        candidates.append(final.get("path"))
        for candidate in candidates:
            if candidate and _normalize_path(candidate) == wanted:
                return True
    return False


def _director_references(ctx: AppContext, raw: str) -> bool:
    """True when a director project references this file (asset voice / images)."""
    wanted = _normalize_path(raw)
    if not wanted:
        return False
    for item in ctx.director.list():
        try:
            project = ctx.director.load(str(item["id"]))
        except DirectorError:
            continue
        for asset in (project.get("assets") or {}).get("items") or []:
            if not isinstance(asset, dict):
                continue
            candidates = [
                (asset.get("image") or {}).get("path"),
                (asset.get("voice") or {}).get("path"),
            ]
            if any(candidate and _normalize_path(candidate) == wanted for candidate in candidates):
                return True
    return False


def _spec_asset_paths(spec: dict[str, Any]) -> list[str]:
    values: list[str] = []
    model = spec.get("model") or {}
    values.extend([model.get("checkpoint"), model.get("dwdAdapter"), model.get("imageVae")])
    for lora in model.get("loras") or []:
        if isinstance(lora, dict):
            values.append(lora.get("path"))
    values.extend([spec.get("firstFrame"), spec.get("lastFrame")])
    for ref in spec.get("refs") or []:
        if isinstance(ref, dict):
            values.append(ref.get("path"))
    audio = spec.get("audio") or {}
    if str(audio.get("mode") or "") == "file":
        values.append(audio.get("path"))
    inpaint = spec.get("inpaint") or {}
    values.extend([inpaint.get("canvas"), inpaint.get("mask")])
    upscale = spec.get("upscale") or {}
    values.extend([upscale.get("source"), upscale.get("model"), upscale.get("vae")])
    out = spec.get("output") or {}
    values.append(out.get("dir"))
    return [str(value) for value in values if str(value or "").strip()]


def _normalize_path(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    try:
        return os.path.normcase(
            os.path.abspath(os.path.expandvars(os.path.expanduser(text)))
        )
    except (OSError, ValueError):
        return ""


def _probe_path(raw: str) -> dict[str, Any]:
    if not raw:
        raise HTTPException(status_code=400, detail="缺少路径")
    expanded = os.path.expandvars(os.path.expanduser(raw))
    path = Path(expanded)
    if not path.is_absolute():
        path = (Path.cwd() / path).resolve()
    exists = path.exists()
    is_dir = path.is_dir()
    size = directory_size(path) if is_dir else (path.stat().st_size if path.is_file() else 0)
    writable = False
    if exists:
        test_dir = path if is_dir else path.parent
        try:
            probe = test_dir / f".tela-write-{os.getpid()}.tmp"
            probe.write_bytes(b"ok")
            probe.unlink(missing_ok=True)
            writable = True
        except OSError:
            writable = False
    try:
        usage = shutil.disk_usage(path if exists else path.anchor or "C:\\")
        disk = {"totalBytes": usage.total, "freeBytes": usage.free}
    except OSError:
        disk = {"totalBytes": 0, "freeBytes": 0}
    return {
        "path": str(path),
        "exists": exists,
        "isDir": is_dir,
        "isFile": path.is_file(),
        "sizeBytes": size,
        "sizeText": human_bytes(size),
        "writable": writable,
        "disk": disk,
        "name": path.name,
    }


def _placeholder_html(dist: Path) -> str:
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>Tela Desktop · 前端未构建</title>
<style>
 body {{ background:#0B0E14; color:#E8EDF5; font:14px/1.7 "Segoe UI","Microsoft YaHei UI",sans-serif;
        display:flex; min-height:100vh; align-items:center; justify-content:center; margin:0; }}
 main {{ max-width:720px; padding:40px; border:1px solid #2E3746; border-radius:14px; background:#11151D; }}
 code {{ font-family:"Cascadia Mono",Consolas,monospace; background:#090C11; padding:2px 6px; border-radius:4px; }}
 h1 {{ font-size:20px; margin:0 0 12px; }}
 .hint {{ color:#9AA6B8; }}
</style></head>
<body><main>
<h1>Tela Desktop 前端尚未构建</h1>
<p class="hint">后端已在运行，但未找到静态资源目录：</p>
<p><code>{dist}</code></p>
<p>开发时请在 <code>web/</code> 执行 <code>pnpm install &amp;&amp; pnpm dev</code>；打包前执行 <code>pnpm build</code> 生成 <code>web/dist</code>。</p>
<p class="hint">API 文档（仅开发模式）：<code>/api/docs</code> · 健康检查：<code>/api/health</code></p>
</main></body></html>"""
