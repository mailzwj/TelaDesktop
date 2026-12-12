"""Local HTTP API + static SPA host for Tela Desktop."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import html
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
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__, instance, notify, paths, taskbar
from .batchplan import BatchPlanError, batch_title, expand_matrix
from .command import build_args, default_output_path, format_bat, format_ps1, preview_command
from .config import SettingsStore
from .dialogs import pick as pick_dialog
from .downloads import DownloadServiceError, ModelDownloadService
from .drafts import DraftError, DraftStore
from .engine import EngineError, EngineManager
from .events import EventBus
from .estimate import estimate_job
from .hardware import collect as collect_hardware, disk_info
from .jobs import JobError, JobStore
from .library import LibraryStore
from .media import MediaGuard, content_type, probe_asset
from .modelplan import missing_for_spec
from .models import ModelCatalog
from .modelfiles import (
    ModelFileError,
    cache_stats,
    clean_cache,
    delete_model,
    import_models,
    move_model,
)
from .netutil import bind_origins
from .presets import PresetError, PresetStore
from .queueio import export_jobs, plan_import
from .runner import JobRunner
from .services import EngineService
from .thumbs import cached_thumb
from .spec import DEFAULT_MODE, MODE_META, SPEC_VERSION, SpecError, default_spec, prepare_spec
from .validate import ValidationContext, summarize, validate_spec, window_plan
from .util import (
    atomic_write_text,
    directory_size,
    human_bytes,
    now_iso,
    tail_text,
)
from .window_util import focus as focus_window

log = logging.getLogger(__name__)

COOKIE_NAME = "tela_session"
STARTED_AT = time.time()


# ----------------------------------------------------------------------
# payload models
# ----------------------------------------------------------------------
class InstallPayload(BaseModel):
    version: str | None = None
    zipPath: str | None = None
    expectedVersion: str | None = None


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


class MediaProbePayload(BaseModel):
    paths: list[str] = Field(default_factory=list)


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


class LibraryPatch(BaseModel):
    favorite: bool | None = None
    tags: list[str] | None = None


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


# ----------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------
def _error_payload(code: str, message: str, detail: str = "", actions: list[dict[str, Any]] | None = None) -> dict:
    body: dict[str, Any] = {"code": code, "message": message, "detail": detail}
    if actions:
        body["actions"] = actions
    return {"error": body}


def _status_for(code: str) -> int:
    if code in {"ENGINE_BUSY", "JOB_NOT_CANCELLABLE", "JOB_ALREADY_RUNNING", "JOB_ACTIVE", "LIBRARY_NO_SPEC"}:
        return 409
    if code in {"ACCESS_DENIED"}:
        return 401
    if code in {"ACCESS_LOCKED"}:
        return 429
    if code in {"MODEL_IDS_EMPTY", "JOB_BATCH_TOO_LARGE", "JOB_BATCH_INVALID", "ENGINE_GPU_UNSUPPORTED"}:
        return 400
    if code in {"MODEL_EXISTS"}:
        return 409
    if code in {"MODEL_READ_ONLY"}:
        return 403
    if code in {"MODEL_NOT_FOUND", "MODEL_FILE_NOT_FOUND", "CACHE_NOT_FOUND"}:
        return 404
    if code in {"MODEL_DOWNLOAD_PAUSED"}:
        return 409
    if code in {"MODEL_DOWNLOAD_CANCELLED"}:
        return 409
    if code in {"PRESET_BUILTIN_READONLY"}:
        return 409
    if code in {
        "ENGINE_NOT_FOUND",
        "ENGINE_NO_BACKUP",
        "ENGINE_ZIP_MISSING",
        "DRAFT_NOT_FOUND",
        "PRESET_NOT_FOUND",
        "JOB_NOT_FOUND",
        "LIBRARY_NOT_FOUND",
        # An empty queue is a "nothing there" answer, not a malformed request.
        "QUEUE_EMPTY",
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
    }:
        return 502
    if code.endswith("_CANCELLED"):
        return 409
    return 400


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
    doctor_ready = bool(doctor_models.get("checkpoints")) and bool(doctor_models.get("textEncoder"))
    roots = [str(item) for item in (catalog_state.get("roots") or []) if item]
    detail = (
        f"{catalog_state.get('diffusionCopies', 0)} 个 DiT · 文本编码器"
        f"{'就绪' if catalog_state.get('textEncoder') else '缺失'} · "
        f"Video VAE {'就绪' if catalog_state.get('vae') else '缺失'} · "
        f"扫描根 {catalog_state.get('root') or '—'}"
    )
    if len(roots) > 1:
        detail += f"（另合并 {len(roots) - 1} 个只读目录，角色文件仍只从扫描根读取）"
    if ready:
        # doctor resolves models from its own cwd; say so when it disagrees
        # instead of letting the two pages contradict each other.
        if not doctor_ready:
            detail += "（doctor 使用的工作目录与 TELA_MODELS 不同）"
        merged.append({"id": MODEL_CHECK_ID, "label": "模型文件", "status": "ok", "detail": detail})
    else:
        merged.append(
            {
                "id": MODEL_CHECK_ID,
                "label": "模型文件",
                "status": "warn" if doctor_ready else "error",
                "detail": "尚未在模型根中找到 DiT / 文本编码器 · " + detail,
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
    }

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
    ) -> None:
        self.settings = settings
        self.engine = engine
        self.bus = bus
        self.service = service
        self.token = token
        self.port = port
        # 绑定地址参与两件事：来源白名单要放行「绑定地址自身的 origin」，
        # 就绪探测与单实例记录要用它决定连哪个地址（见 app/netutil.py）。
        self.bind_host = bind_host
        self.dev = dev
        self.external_engine = external_engine
        self.doctor = DoctorCache(engine)
        self.hardware = HardwareCache()
        self.models = ModelCatalog(settings.model_roots)
        self.drafts = DraftStore(paths.config_dir() / "specs")
        self.presets = PresetStore(paths.config_dir() / "presets")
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
        self.runner = JobRunner(
            store=self.jobs,
            bus=bus,
            engine_provider=self._engine_target,
            env_provider=settings.env_for_engine,
            output_dir_provider=settings.output_dir,
            validation_context_provider=self._job_validation_context,
            prevent_sleep_provider=settings.prevent_sleep,
            notify_provider=settings.notify_enabled,
            notifier=notify.notify,
            taskbar=taskbar.TaskbarProgress(),
        )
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
        preview_args: list[str] = []
        if version:
            caps = self.engine.cached_capabilities(version)
            if caps is None:
                try:
                    caps = self.engine.capabilities(version)
                except EngineError:
                    caps = None
            if caps and "--preview" in (caps.get("flags") or []):
                preview_args = ["--preview", "on"]
        return {
            "exePath": exe,
            "version": version,
            "prefixArgs": [],
            "previewArgs": preview_args,
        }

    def _job_validation_context(self) -> ValidationContext:
        return ValidationContext(
            hardware=self.hardware.get(),
            models=self.models.scan(),
            capabilities=None,
            serve_running=False,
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
        text = bool(_primary("text_encoder"))
        vae = bool(_primary("vae"))
        return {
            "root": str(catalog.get("root") or ""),
            "roots": list(catalog.get("roots") or []),
            "exists": bool(catalog.get("exists")),
            "diffusionCopies": len(diffusion),
            "textEncoder": text,
            "vae": vae,
            "ready": bool(diffusion) and text,
            "source": "catalog",
        }


PAGE_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; media-src 'self' blob:; font-src 'self' data:; "
    "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
)

# 局域网口令是那个模式下唯一的缓解手段（端口无 TLS，能连上即等于完整控制权），
# 所以猜错必须有代价：连续失败到阈值后短暂锁定，每次失败再加固定延迟。
ACCESS_MAX_FAILURES = 5
ACCESS_LOCKOUT_SECONDS = 60.0
ACCESS_FAILURE_DELAY = 0.35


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


class AccessThrottle:
    """按来源记录口令失败次数：超限短暂锁定，每次失败再加固定延迟。

    状态只放进程内：重启等于清空，锁定的目的也只是把在线爆破从「线路速度」
    压到「每分钟几次」，不替代防火墙、TLS 或反向代理。
    """

    def __init__(
        self,
        max_failures: float = ACCESS_MAX_FAILURES,
        lockout: float = ACCESS_LOCKOUT_SECONDS,
        delay: float = ACCESS_FAILURE_DELAY,
    ) -> None:
        self.max_failures = max(1, int(max_failures))
        self.lockout = max(0.0, lockout)
        self.delay = max(0.0, delay)
        # 来源 -> [连续失败次数, 锁定截止时间, 最后一次失败时间]
        self._state: dict[str, list[float]] = {}

    def locked_for(self, key: str) -> float:
        """剩余锁定秒数；0 表示未锁定。"""
        _failures, locked_until, _seen = self._state.get(key, [0.0, 0.0, 0.0])
        remaining = locked_until - time.monotonic()
        if remaining > 0:
            return remaining
        if locked_until:
            self._state.pop(key, None)  # 锁已过期，计数归零
        return 0.0

    def record_failure(self, key: str) -> None:
        failures, _locked_until, _seen = self._state.get(key, [0.0, 0.0, 0.0])
        failures += 1
        now = time.monotonic()
        locked_until = 0.0
        if failures >= self.max_failures:
            locked_until = now + self.lockout
            failures = 0.0  # 解锁后重新计数，避免一次手滑被永久惩罚
        self._state[key] = [failures, locked_until, now]
        self._prune()

    def reset(self, key: str) -> None:
        self._state.pop(key, None)

    def _prune(self) -> None:
        """回收过期与长期闲置的来源，避免按 IP 无限增长。

        只清「锁定已过期」的条目是不够的：失败次数没到阈值、``locked_until``
        一直是 0 的条目永远不会被回收，扫一遍 IP 段就能把字典撑大。
        """
        if len(self._state) <= 512:
            return
        now = time.monotonic()
        idle_cutoff = now - max(self.lockout, 300.0)
        for key, (_failures, until, seen) in list(self._state.items()):
            if (until and until < now) or seen < idle_cutoff:
                self._state.pop(key, None)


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

    # 局域网部署：可选的一层访问口令。设置后，未带口令的请求连首页都打不开，
    # 避免“谁都能 GET / 就白拿会话 cookie”的问题。
    shared_secret = os.environ.get("TELA_SHARED_SECRET", "").strip()
    access_cookie = "tela_access"
    access_digest = hashlib.sha256(shared_secret.encode("utf-8")).hexdigest() if shared_secret else ""
    throttle = AccessThrottle(
        max_failures=_env_number("TELA_ACCESS_MAX_FAILURES", ACCESS_MAX_FAILURES),
        lockout=_env_number("TELA_ACCESS_LOCKOUT", ACCESS_LOCKOUT_SECONDS),
        delay=_env_number("TELA_ACCESS_DELAY", ACCESS_FAILURE_DELAY),
    )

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
        # Model downloads keep their .part files on disk, so stopping the
        # workers is enough: the next launch offers to resume them.
        ctx.downloads.close()

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        origin = request.headers.get("origin")
        is_api = path.startswith("/api")
        if request.method == "OPTIONS":
            return _apply_security_headers(Response(status_code=204), path)

        granted_by_query = False
        if shared_secret:
            client_key = request.client.host if request.client else ""
            # 探活接口不参与锁定：它不校验口令，被同一个来源的失败尝试连坐会让
            # 外部监控误判「服务挂了」。
            locked = throttle.locked_for(client_key) if path != "/api/health" else 0.0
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
            granted_by_query = bool(given) and hmac.compare_digest(
                given.encode("utf-8"), shared_secret.encode("utf-8")
            )
            granted_by_header = bool(access_header) and hmac.compare_digest(
                access_header.encode("utf-8"), shared_secret.encode("utf-8")
            )
            cookie_granted = request.cookies.get(access_cookie) == access_digest
            if not (granted_by_query or granted_by_header or cookie_granted):
                # 只有真的递了口令才算一次尝试：空手打开页面不该计入失败。
                if given or access_header:
                    throttle.record_failure(client_key)
                    if throttle.delay:
                        await asyncio.sleep(throttle.delay)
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
                            _access_page(
                                request.headers.get("host", ""),
                                request.headers.get("x-forwarded-proto", ""),
                            ),
                            status_code=401,
                        ),
                        path,
                        html=True,
                    )
            elif given or access_header:
                throttle.reset(client_key)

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
            cookie = request.cookies.get(COOKIE_NAME)
            header = request.headers.get("x-tela-token")
            if cookie != ctx.token and header != ctx.token:
                return _apply_security_headers(
                    JSONResponse(
                        _error_payload("AUTH_REQUIRED", "缺少会话凭证，请从应用内访问"),
                        status_code=403,
                    ),
                    path,
                )

        response = await call_next(request)

        if granted_by_query and shared_secret:
            # 首次带口令访问成功后立刻换成 cookie，并把地址栏里的 ?k= 去掉。
            response.set_cookie(access_cookie, access_digest, httponly=True, samesite="lax", path="/")
            if path in {"/", "/index.html"}:
                redirect = RedirectResponse(url="/", status_code=303)
                redirect.set_cookie(access_cookie, access_digest, httponly=True, samesite="lax", path="/")
                if not ctx.dev:
                    redirect.set_cookie(COOKIE_NAME, ctx.token, httponly=True, samesite="strict", path="/")
                return _apply_security_headers(redirect, path, html=True)

        if not is_api or path in {"/", "/index.html"}:
            response.set_cookie(
                COOKIE_NAME,
                ctx.token,
                httponly=True,
                samesite="strict",
                path="/",
            )
        return _apply_security_headers(response, path)

    @app.exception_handler(EngineError)
    async def engine_error_handler(_request: Request, exc: EngineError):
        return JSONResponse(_error_payload(exc.code, exc.message, exc.detail), status_code=_status_for(exc.code))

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
    async def bootstrap() -> dict[str, Any]:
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
            "engineInstall": ctx.service.snapshot(),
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
                },
            },
            "firstRun": not bool(ui.get("onboarded")),
            "features": {
                # M2 adds the asset catalog; downloads/serve stay for later.
                "generation": True,
                "workbench": True,
                "queue": True,
                "library": True,
                "models": True,
                "downloads": True,
                "serve": False,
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

    @app.post("/api/system/open-external")
    async def open_external(payload: OpenPayload) -> dict[str, Any]:
        url = (payload.url or "").strip()
        if not url.lower().startswith(("http://", "https://")):
            raise HTTPException(status_code=400, detail="仅允许打开 http(s) 链接")
        ok = webbrowser.open(url)
        return {"ok": bool(ok), "url": url}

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
        if ctx.external_engine or not ctx.engine.public_state().get("installable", True):
            raise EngineError("ENGINE_LINKED", "当前为外部引擎，无法安装或更新")
        # An unsupported GPU cannot render whatever we install, so refuse before
        # spending a ~600 MB download on it. Importing a local zip is also
        # refused: the point of the gate is "this machine cannot run tela", and
        # letting the import through would only move the failure later.
        _assert_gpu_supported(ctx, "安装引擎")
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
        state = await run_in_threadpool(ctx.engine.activate, payload.version)
        return {"engine": state}

    @app.post("/api/engine/rollback")
    async def engine_rollback() -> dict[str, Any]:
        ctx.service.guard_idle("回滚版本")
        _assert_no_running_job(ctx)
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
        state = await run_in_threadpool(ctx.engine.remove, version)
        return {"engine": state}

    @app.get("/api/engine/capabilities")
    async def engine_capabilities(version: str = "", refresh: bool = False) -> dict[str, Any]:
        data = await run_in_threadpool(ctx.engine.capabilities, version or None, refresh)
        return {"capabilities": data}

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
            serve_running=False,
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

    @app.post("/api/spec/normalize")
    async def spec_normalize(payload: SpecPayload) -> dict[str, Any]:
        raw = payload.spec if payload.spec else {"mode": payload.mode or DEFAULT_MODE}
        spec, issues = prepare_spec(raw)
        return {"spec": spec, "issues": issues, "summary": summarize(issues)}

    @app.post("/api/validate")
    async def validate_endpoint(payload: SpecPayload) -> dict[str, Any]:
        raw = payload.spec if payload.spec else {"mode": payload.mode or DEFAULT_MODE}
        spec, issues = prepare_spec(raw)
        context = await _validation_context(spec)
        issues.extend(validate_spec(spec, context))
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
        context = await _validation_context(spec)
        issues.extend(validate_spec(spec, context))
        preview = preview_command(spec, engine_exe=payload.engineExe or "tela.exe")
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
            try:
                await run_in_threadpool(lambda: atomic_write_text(prompt_path, prompt_text, encoding="utf-8"))
                if negative_text:
                    await run_in_threadpool(lambda: atomic_write_text(negative_path, negative_text, encoding="utf-8"))
            except OSError as exc:
                raise HTTPException(status_code=400, detail=f"无法写入 prompt 文件：{exc}") from exc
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
            content = (
                "# Generated by Tela Desktop\r\n"
                f"# {description} · {stamp}\r\n"
                "# Prompt files are written next to this script.\r\n"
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

    @app.get("/api/media/preview")
    async def media_preview(path: str, request: Request):
        roots = [ctx.settings.output_dir(), ctx.settings.models_dir(), paths.data_root()]
        allowed = (
            ctx.media.allows(path, roots)
            or _draft_references(ctx, path)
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
        if not _job_artifact(ctx, path) and not ctx.media.allows(
            path, [ctx.settings.output_dir(), paths.data_root()]
        ):
            raise HTTPException(status_code=403, detail="该路径不在允许的素材范围内")
        target = Path(os.path.expandvars(os.path.expanduser(path)))
        if not target.is_file():
            raise HTTPException(status_code=404, detail="素材不存在")
        cached = await run_in_threadpool(cached_thumb, target, size, ctx.library.thumbs_dir)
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
        cached = await run_in_threadpool(cached_thumb, target, size, ctx.library.thumbs_dir)
        if cached is None:
            # Videos/audio have no still frame we can decode without ffmpeg.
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
            try:
                job = await run_in_threadpool(
                    lambda entry=entry, name=name: ctx.runner.submit(
                        entry["spec"], title=name, extra_args=None, failure_policy=policy
                    )
                )
            except JobError as exc:
                # One bad spec must not throw away the rest of the file.
                skipped.append({"index": index, "title": name, "code": exc.code, "message": exc.message})
                continue
            jobs.append(job)
        return {"jobs": jobs, "count": len(jobs), "skipped": skipped}

    @app.get("/api/jobs/{job_id}")
    async def jobs_get(job_id: str) -> dict[str, Any]:
        return {"job": await run_in_threadpool(ctx.jobs.get, job_id)}

    @app.get("/api/jobs/{job_id}/logs")
    async def jobs_logs(job_id: str, after: int = 0, limit: int = 500) -> dict[str, Any]:
        # Fail with 404 rather than returning an empty log for an unknown job.
        await run_in_threadpool(ctx.jobs.get, job_id)
        return await run_in_threadpool(ctx.jobs.read_logs, job_id, after=after, limit=limit)

    @app.post("/api/jobs/{job_id}/cancel")
    async def jobs_cancel(job_id: str) -> dict[str, Any]:
        running = await run_in_threadpool(ctx.runner.cancel, job_id)
        return {"job": running}

    @app.post("/api/jobs/{job_id}/retry")
    async def jobs_retry(job_id: str) -> dict[str, Any]:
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
        data = await run_in_threadpool(ctx.settings.update, patch)
        # The model root may have just changed; doctor's verdict describes the
        # old one. Drop every root-dependent cache so the next read is honest.
        ctx.doctor.invalidate()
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
        return await run_in_threadpool(_probe_path, payload.path)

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
        reasons or "仅支持 RTX 30/40/50（sm_86 / sm_89 / sm_120 / sm_121）。",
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


# 口令页是操作者被锁在门外时唯一能看到的页面，所以它自带样式：既不能依赖
# web/dist 构建过，也不能依赖静态资源通过口令门（/assets/* 同样要过 guard）。
# 但配色/圆角/字体沿用 web/src/styles.css 的设计令牌，布局里只引用同名变量，
# 不写死颜色；tests/test_access_page.py 会比对这里的取值与 styles.css，
# 两份调色板不可能悄悄漂移。
_ACCESS_PAGE_TOKENS = {
    "bg": "#0b0e14",
    "surface-1": "#11151d",
    "surface-2": "#161b24",
    "border": "#2e3746",
    "border-soft": "#232b37",
    "text": "#e8edf5",
    "text-soft": "#c3ccda",
    "muted": "#9aa6b8",
    "text-faint": "#6f7c90",
    "accent": "#f0b45e",
    "accent-dim": "rgba(240, 180, 94, 0.14)",
    "accent-border": "rgba(240, 180, 94, 0.38)",
    "radius-sm": "6px",
    "radius": "9px",
    "radius-lg": "12px",
    "shadow-3": "0 18px 48px rgba(0, 0, 0, 0.5)",
    "font-ui": (
        '"Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI", system-ui, sans-serif'
    ),
    "font-display": (
        '"Segoe UI Variable Display", "Segoe UI", "Microsoft YaHei UI", system-ui, sans-serif'
    ),
    "font-mono": (
        '"Cascadia Code", "Cascadia Mono", "JetBrains Mono", Consolas, "Courier New", monospace'
    ),
}

# {{TOKENS}} / {{URL}} 由 _access_page() 填充，避免与 CSS 的大括号打架。
_ACCESS_PAGE_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex">
<title>Tela Desktop · 需要访问口令</title>
<style>
:root {
  color-scheme: dark;
{{TOKENS}}
}
*, *::before, *::after { box-sizing: border-box; }
body {
  margin: 0; min-height: 100vh; padding: 32px;
  display: flex; align-items: center; justify-content: center;
  background: var(--bg); color: var(--text);
  font-family: var(--font-ui); font-size: 13px; line-height: 1.6;
  -webkit-font-smoothing: antialiased;
}
main {
  width: 100%; max-width: 560px; padding: 32px;
  border: 1px solid var(--border); border-radius: var(--radius-lg);
  background: var(--surface-1); box-shadow: var(--shadow-3);
}
.eyebrow {
  display: inline-block; margin: 0 0 14px; padding: 3px 9px;
  border: 1px solid var(--accent-border); border-radius: 999px;
  background: var(--accent-dim); color: var(--accent);
  font-size: 11px; letter-spacing: 0.06em;
}
h1 {
  margin: 0 0 10px; font-family: var(--font-display);
  font-size: 19px; font-weight: 600; letter-spacing: -0.01em;
}
p { margin: 0 0 16px; color: var(--muted); }
p.lead { color: var(--text-soft); }
ol { margin: 0; padding-left: 20px; color: var(--muted); }
li { margin: 0 0 14px; }
li:last-child { margin-bottom: 0; }
li > span { display: block; margin-bottom: 8px; }
code { font-family: var(--font-mono); font-size: 12px; }
p code {
  padding: 2px 6px; border: 1px solid var(--border-soft);
  border-radius: var(--radius-sm); background: var(--surface-2); color: var(--text);
}
pre {
  margin: 0; padding: 12px 14px; overflow-x: auto;
  border: 1px solid var(--border-soft); border-radius: var(--radius);
  background: var(--surface-2);
}
pre code { color: var(--accent); }
footer {
  margin-top: 20px; padding-top: 14px;
  border-top: 1px solid var(--border-soft);
  color: var(--text-faint); font-size: 12px;
}
</style></head><body><main>
<p class="eyebrow">局域网访问</p>
<h1>需要访问口令</h1>
<p class="lead">这个实例开启了访问口令（<code>TELA_SHARED_SECRET</code>），直接打开地址不会授权。</p>
<ol>
<li><span>用带口令的完整链接访问一次：</span><pre><code>{{URL}}</code></pre></li>
<li>验证通过后会写入 <code>tela_access</code> cookie 并跳回干净地址，之后直接打开首页即可。</li>
<li>口令不会留在地址栏历史里；换了浏览器或清了 cookie，需要重新走一次。</li>
</ol>
<footer>口令由部署者设置。忘记口令时，需重启实例并修改 <code>TELA_SHARED_SECRET</code>。</footer>
</main></body></html>"""


def _access_page(host_hint: str = "", scheme: str = "http") -> str:
    """口令页；``host_hint`` / ``scheme`` 来自请求，只用来把示例地址写准。"""
    host = (host_hint or "").strip()
    # Host 头是请求方给的，写回页面前必须确认它长得像个地址：只允许字母、
    # 数字、点、横线、方括号和冒号（IPv6 与 :port 都要过），并且转义。
    if not host or len(host) > 80 or not re.fullmatch(r"[A-Za-z0-9.\-\[\]:]+", host):
        host = "<主机>:<端口>"
    # 挂在 HTTPS 反向代理后面时，示例写 http:// 会把人引到一个连不上的地址。
    proto = (scheme or "").strip().lower()
    if proto not in {"http", "https"}:
        proto = "http"
    url = html.escape(f"{proto}://{host}/?k=<口令>")
    tokens = "\n".join(f"  --{name}: {value};" for name, value in _ACCESS_PAGE_TOKENS.items())
    return _ACCESS_PAGE_HTML.replace("{{TOKENS}}", tokens).replace("{{URL}}", url)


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
