"""tela engine lifecycle: discover, install, activate, roll back, inspect.

Only one backup version is kept. Activation is a pointer swap in
``state.json`` plus pruning of any other version directories.
"""

from __future__ import annotations

import errno
import logging
import os
import re
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from . import paths
from .hardware import detect_gpu, max_cuda_for_driver
from .spec import storyboard_max_shots
from .util import (
    atomic_write_json,
    cuda_key,
    directory_size,
    engine_payload_root,
    find_engine_exe,
    human_bytes,
    now_iso,
    parse_version,
    read_json,
    remove_tree_safe,
    run_capture,
    safe_extract_zip,
    sha256_file,
    tail_text,
    version_key,
)

log = logging.getLogger(__name__)

Emit = Callable[[str, dict[str, Any]], None]
Progress = Callable[[dict[str, Any]], None]

WINDOWS_ASSET_SUFFIX = "windows-x86_64.zip"
# Releases ship ``tela-windows-x86_64-cu134.zip`` / ``-cu128.zip`` next to the
# unsuffixed legacy archive, which is the cu128 alias. Matching only the legacy
# suffix silently installs the older CUDA build on R580+ drivers.
CUDA_ASSET_SUFFIXES = ("-cu134.zip", "-cu128.zip")
_CUDA134_MIN_DRIVER_CUDA = "13.0"
SUMS_ASSET_NAME = "SHA256SUMS.txt"
GITHUB_REPO = "sfumato-ai/tela"
# Bump when ``capabilities()`` learns a new value-level field.  Old cache files
# were written by an older probe; without the bump an upgraded app keeps
# serving them and the new fields look "unsupported" until a manual refresh.
CAPABILITY_PROBE_VERSION = 5


class EngineError(Exception):
    def __init__(self, code: str, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "detail": self.detail}


def _strip_v(tag: str) -> str:
    return (tag or "").strip().lstrip("vV")


def preferred_cuda_asset() -> str:
    """Which CUDA build this host should install.

    ``cu134`` (CUDA 13.4) is the recommended archive from 0.5.20 on, but it
    needs the R580 / CUDA 13.0 driver floor; older drivers must take ``cu128``.
    Any probe failure falls back to ``cu134`` rather than quietly pinning the
    slower build forever; ``doctor()`` then compares the installed archive's
    ``build.cuda_toolkit`` against the driver and reports
    ``GPU_DRIVER_UNSUPPORTED`` instead of pretending the render can start.
    """
    try:
        ceiling = max_cuda_for_driver(detect_gpu().driver or "")
    except Exception:  # pragma: no cover - nvidia-smi/registry hiccups
        return CUDA_ASSET_SUFFIXES[0]
    if not ceiling:
        return CUDA_ASSET_SUFFIXES[0]
    return (
        CUDA_ASSET_SUFFIXES[0]
        if cuda_key(ceiling) >= cuda_key(_CUDA134_MIN_DRIVER_CUDA)
        else CUDA_ASSET_SUFFIXES[1]
    )


def pick_windows_asset(
    assets: list[dict[str, Any]], preferred: str | None = None
) -> dict[str, Any] | None:
    """Pick the Windows archive, preferring the CUDA build the driver supports.

    Order: the preferred CUDA suffix, then the legacy unsuffixed archive (which
    aliases ``cu128``), then the other CUDA suffix. The legacy package must come
    before the *other* CUDA build: a cu128-only driver must never be handed a
    cu134 archive just because the cu128 one is missing. Releases before the
    CUDA suffix existed only have the legacy name, so the fallback keeps old
    versions installable.
    """
    order = [preferred or CUDA_ASSET_SUFFIXES[0], WINDOWS_ASSET_SUFFIX]
    order += [suffix for suffix in CUDA_ASSET_SUFFIXES if suffix not in order]
    for suffix in order:
        for item in assets:
            if str(item.get("name") or "").endswith(suffix):
                return item
    return None


def _first_named(files: list[Any], preferred: tuple[str, ...], needle: str) -> str:
    """Best-effort "which file did the engine open" from a doctor name list.

    doctor 0.5.22 reports ``vaes`` as a flat list with no marker for the file it
    actually opened, so prefer the H3-specific names over unrelated bundles
    (``LTX23_video_vae`` contains "video" too).
    """
    names = [str(item) for item in files or [] if str(item)]
    for token in preferred:
        for name in names:
            if token in name.lower():
                return name
    for name in names:
        if needle in name.lower():
            return name
    return ""


class EngineManager:
    def __init__(
        self,
        root: Path | None = None,
        *,
        external_dir: Path | None = None,
        env_provider: Callable[[], dict[str, str]] | None = None,
        emit: Emit | None = None,
        keep_zip_provider: Callable[[], bool] | None = None,
    ) -> None:
        self.root = (root or paths.engine_root()).resolve()
        self.versions_dir = self.root / "versions"
        self.downloads_dir = self.root / ".downloads"
        self.staging_dir = self.root / ".staging"
        self.trash_dir = self.root / ".trash"
        self.state_path = self.root / "state.json"
        for directory in (self.root, self.versions_dir, self.downloads_dir, self.staging_dir, self.trash_dir):
            directory.mkdir(parents=True, exist_ok=True)

        self.external_dir = external_dir.resolve() if external_dir else None
        self._env_provider = env_provider or (lambda: {})
        self._emit = emit or (lambda _t, _d: None)
        self._keep_zip_provider = keep_zip_provider or (lambda: False)
        self._lock = threading.RLock()
        self._size_cache: dict[str, int] = {}
        self.last_error = ""
        self._cleanup_staging()
        self._state = self._load_state()

    # ------------------------------------------------------------------
    # state
    # ------------------------------------------------------------------
    def _discover(self) -> dict[str, Path]:
        found: dict[str, Path] = {}
        if not self.versions_dir.is_dir():
            return found
        for child in sorted(self.versions_dir.iterdir(), key=lambda p: p.name):
            if not child.is_dir() or child.name.startswith("."):
                continue
            exe = find_engine_exe(child)
            if not exe:
                log.warning("engine dir without tela.exe: %s", child)
                continue
            version = child.name if re.fullmatch(r"\d+\.\d+\.\d+", child.name) else None
            if not version:
                probe = self._probe_exe(exe)
                version = probe.get("version") or child.name
            if version in found:
                log.warning("duplicate engine version %s at %s", version, child)
                continue
            found[version] = child
        return found

    def _load_state(self) -> dict[str, Any]:
        if self.external_dir:
            exe = find_engine_exe(self.external_dir)
            if not exe:
                raise EngineError(
                    "ENGINE_NOT_FOUND",
                    "指定的引擎目录中未找到 tela.exe",
                    str(self.external_dir),
                )
            probe = self._probe_exe(exe)
            version = probe.get("version") or "unknown"
            self._size_cache[version] = directory_size(self.external_dir)
            return {
                "schema": 1,
                "external": True,
                "externalPath": str(self.external_dir),
                "active": version,
                "backup": None,
                "installed": [
                    {
                        "version": version,
                        "source": "linked",
                        "installedAt": now_iso(),
                        "path": str(self.external_dir),
                        "abi": probe.get("abi"),
                    }
                ],
                "lastCheck": {},
            }

        raw = read_json(self.state_path, {}) or {}
        dirs = self._discover()
        installed_raw = raw.get("installed") if isinstance(raw.get("installed"), list) else []
        installed: list[dict[str, Any]] = []
        seen: set[str] = set()
        for entry in installed_raw:
            version = str((entry or {}).get("version") or "")
            if version in dirs and version not in seen:
                installed.append(dict(entry))
                seen.add(version)
        for version in dirs:
            if version not in seen:
                installed.append(
                    {
                        "version": version,
                        "source": "discovered",
                        "installedAt": now_iso(),
                        "path": str(dirs[version]),
                    }
                )

        active = raw.get("active")
        if active not in dirs:
            active = max(dirs, key=version_key) if dirs else None
        backup = raw.get("backup")
        if backup not in dirs or backup == active:
            backup = None

        state = {
            "schema": 1,
            "external": False,
            "active": active,
            "backup": backup,
            "installed": installed,
            "lastCheck": raw.get("lastCheck") or {},
        }
        self._persist(state)
        return state

    def _persist(self, state: dict[str, Any] | None = None) -> None:
        payload = state if state is not None else self._state
        payload["updatedAt"] = now_iso()
        atomic_write_json(self.state_path, payload)

    def _cleanup_staging(self) -> None:
        if not self.staging_dir.is_dir():
            return
        cutoff = time.time() - 3600
        for child in self.staging_dir.iterdir():
            try:
                if child.stat().st_mtime < cutoff:
                    remove_tree_safe(child)
            except OSError:
                pass

    # ------------------------------------------------------------------
    # probing
    # ------------------------------------------------------------------
    def _probe_exe(self, exe: Path) -> dict[str, Any]:
        rc, out = run_capture([str(exe), "--version"], timeout=30, env=self._env_provider())
        text = (out or "").strip()
        if rc != 0:
            raise EngineError(
                "ENGINE_BROKEN",
                "引擎无法运行（--version 失败）",
                text[-2000:] or f"exit code {rc}",
            )
        version = parse_version(text)
        m = re.search(r"abi\s*v?(\d+)", text, re.I)
        return {
            "version": version or "unknown",
            "abi": int(m.group(1)) if m else None,
            "output": text.splitlines()[0] if text else "",
        }

    def _version_dir(self, version: str) -> Path:
        return self.versions_dir / version

    def _exe_for(self, version: str) -> Path | None:
        if self.external_dir:
            return find_engine_exe(self.external_dir)
        return find_engine_exe(self._version_dir(version))

    def active_version(self) -> str | None:
        return self._state.get("active")

    @property
    def external(self) -> bool:
        return bool(self._state.get("external"))

    # ------------------------------------------------------------------
    # public state
    # ------------------------------------------------------------------
    def _version_size(self, version: str) -> int:
        if version in self._size_cache:
            return self._size_cache[version]
        exe = self._exe_for(version)
        root = self.external_dir if (self.external and exe) else self._version_dir(version)
        size = directory_size(root) if root else 0
        self._size_cache[version] = size
        return size

    def _entry(self, version: str, slot: str) -> dict[str, Any]:
        exe = self._exe_for(version)
        meta = {}
        for item in self._state.get("installed", []):
            if item.get("version") == version:
                meta = item
                break
        return {
            "version": version,
            "slot": slot,
            "exePath": str(exe) if exe else "",
            "path": str((self.external_dir if self.external else self._version_dir(version))),
            "sizeBytes": self._version_size(version),
            "source": meta.get("source", "unknown"),
            "installedAt": meta.get("installedAt"),
            "verifiedAt": meta.get("verifiedAt"),
            "sha256": meta.get("sha256"),
            "abi": meta.get("abi"),
            "exists": bool(exe),
        }

    def public_state(self) -> dict[str, Any]:
        active = self.active_version()
        backup = self._state.get("backup") if not self.external else None
        versions: list[dict[str, Any]] = []
        if self.external:
            if active:
                versions.append(self._entry(active, "active"))
        else:
            dirs = self._discover()
            for version in sorted(dirs, key=version_key, reverse=True):
                slot = "active" if version == active else ("backup" if version == backup else "installed")
                versions.append(self._entry(version, slot))

        engine_bytes = sum(v["sizeBytes"] for v in versions)
        try:
            usage = shutil.disk_usage(self.root)
            disk = {"totalBytes": usage.total, "freeBytes": usage.free}
        except OSError:
            disk = {"totalBytes": 0, "freeBytes": 0}

        cap_summary = self.cached_capabilities(active) if active else None
        return {
            "root": str(self.root),
            "external": self.external,
            "installable": not self.external,
            "active": next((v for v in versions if v["slot"] == "active"), None),
            "backup": next((v for v in versions if v["slot"] == "backup"), None),
            "installed": versions,
            "disk": {**disk, "engineBytes": engine_bytes},
            "lastCheck": self._state.get("lastCheck") or {},
            "capabilitySummary": {
                "version": cap_summary.get("version"),
                "flagCount": len(cap_summary.get("flags") or []),
                "subcommands": cap_summary.get("subcommands") or [],
            }
            if cap_summary
            else None,
            "env": self._env_provider(),
        }

    # ------------------------------------------------------------------
    # capabilities
    # ------------------------------------------------------------------
    def _cap_path(self, version: str) -> Path:
        return paths.capabilities_dir() / f"{version}.json"

    def cached_capabilities(self, version: str | None) -> dict[str, Any] | None:
        if not version:
            return None
        data = read_json(self._cap_path(version), None)
        if not isinstance(data, dict):
            return None
        # The server reads this path directly; an old cache that predates these
        # fields must still expose them without forcing a fresh probe.
        data.setdefault("ideogram", version_key(version) >= (0, 5, 21))
        data.setdefault(
            "modelFamilies", ["h3", "ideogram4"] if version_key(version) >= (0, 5, 21) else ["h3"]
        )
        data.setdefault("storyboardMaxShots", storyboard_max_shots(version))
        return data

    def capabilities(self, version: str | None = None, refresh: bool = False) -> dict[str, Any]:
        version = version or self.active_version()
        if not version:
            raise EngineError("ENGINE_NOT_FOUND", "尚未安装 tela 引擎")
        exe = self._exe_for(version)
        if not exe:
            raise EngineError("ENGINE_NOT_FOUND", f"引擎 {version} 的文件缺失", str(exe or ""))

        cache_path = self._cap_path(version)
        cached = read_json(cache_path, None)
        try:
            mtime = exe.stat().st_mtime
        except OSError:
            mtime = 0
        if cached and not refresh and cached.get("exeMtime") == mtime and cached.get("probeVersion") == CAPABILITY_PROBE_VERSION:
            # Older cache files predate these capabilities; compute them on read
            # so an upgrade does not hide the control until the probe is refreshed.
            cached.setdefault("latentUpscaler", version_key(version) >= (0, 5, 20))
            cached.setdefault("unprunedCheckpoints", version_key(version) >= (0, 5, 21))
            cached.setdefault("ideogram", version_key(version) >= (0, 5, 21))
            cached.setdefault(
                "modelFamilies", ["h3", "ideogram4"] if version_key(version) >= (0, 5, 21) else ["h3"]
            )
            cached.setdefault("storyboardMaxShots", storyboard_max_shots(version))
            return cached

        rc, out = run_capture([str(exe), "--help"], timeout=30, env=self._env_provider())
        if rc != 0 or not out:
            raise EngineError(
                "ENGINE_HELP_FAILED",
                "无法读取引擎能力（--help 失败）",
                (out or "")[-2000:],
            )
        flags = sorted(set(re.findall(r"--[a-z0-9][a-z0-9-]*", out)))
        subcommands = [c for c in ("render", "refmod", "serve", "doctor", "quantize") if re.search(rf"\b{c}\b", out)]
        # The HUD line is the only place the accepted ``--preview`` *values* are
        # visible; ``--preview`` alone exists since 0.4 and says nothing about
        # ``vae`` / ``linear`` / ``:fps=``.  Older builds only know ``on|off``.
        preview_line = next((line for line in out.splitlines() if "--preview <" in line), "")
        # The sampler enum is the only authoritative list of accepted values;
        # the UI must not offer a sampler the installed engine rejects.
        sampler_match = re.search(r"--sampler\s+<([^>]+)>", out)
        samplers = (
            [item.strip() for item in sampler_match.group(1).split("|") if item.strip()]
            if sampler_match
            else []
        )
        data = {
            "version": version,
            "abi": None,
            "flags": flags,
            "flagCount": len(flags),
            "subcommands": subcommands,
            # Value-level capabilities are not visible in the ``--flag`` set;
            # probe the help text so the UI can hide options an older build
            # would reject at argument parsing.
            "textQuant": ["w4a16"] if "w4a16" in out else [],
            # ``tela render --help`` deliberately omits --latent-upscaler even
            # though the engine accepts it. Gate by version, not by help text.
            "latentUpscaler": version_key(version) >= (0, 5, 20),
            # 0.5.21 added load-time rank-8 AdaLN projection, which is what lets
            # a Comfy-Org *unpruned* H3 checkpoint load. Invisible in --help.
            "unprunedCheckpoints": version_key(version) >= (0, 5, 21),
            # Ideogram 4.6 arrived in 0.5.21; the family list stays "h3" on
            # older engines so the UI does not offer an unloadable model line.
            "ideogram": version_key(version) >= (0, 5, 21),
            "modelFamilies": ["h3", "ideogram4"] if version_key(version) >= (0, 5, 21) else ["h3"],
            "storyboardMaxShots": storyboard_max_shots(version),
            # ``--preview vae`` hard-fails a render when the TAEH3 file is
            # missing, so only offer it when the help text proves the value is
            # accepted. ``linear`` arrived with the same HUD rewrite.
            "previewVae": ("linear" in preview_line and "vae" in preview_line),
            "previewFps": "fps=" in preview_line,
            "previewKitty": "kitty" in out.lower(),
            "samplers": samplers,
            "helpChars": len(out),
            "probedAt": now_iso(),
            "exeMtime": mtime,
            "probeVersion": CAPABILITY_PROBE_VERSION,
        }
        atomic_write_json(cache_path, data)
        return data

    # ------------------------------------------------------------------
    # doctor
    # ------------------------------------------------------------------
    def doctor(self) -> dict[str, Any]:
        version = self.active_version()
        exe = self._exe_for(version) if version else None
        if not exe:
            raise EngineError("ENGINE_NOT_FOUND", "尚未安装 tela 引擎")
        started = time.perf_counter()
        rc, out = run_capture([str(exe), "doctor", "--json"], timeout=120, env=self._env_provider())
        elapsed = round((time.perf_counter() - started) * 1000)
        raw = None
        text = out or ""
        try:
            raw = __import__("json").loads(text)
        except Exception:
            start = text.find("{")
            end = text.rfind("}")
            if start >= 0 and end > start:
                try:
                    raw = __import__("json").loads(text[start : end + 1])
                except Exception:
                    raw = None
        if not isinstance(raw, dict):
            raise EngineError(
                "DOCTOR_PARSE_FAILED",
                "tela doctor 输出无法解析为 JSON",
                text[-4000:],
            )

        gpu = raw.get("gpu") or {}
        models = raw.get("models") or {}
        media = raw.get("media") or {}
        host = raw.get("host") or {}
        cache = raw.get("cache") or {}
        build = raw.get("build") or {}
        kernel_image_ok = gpu.get("kernel_image_ok")
        kernel_image_error = str(gpu.get("kernel_image_error") or "")
        cuda_architectures = str(build.get("cuda_architectures") or "")
        runtime = gpu.get("runtime_version")
        runtime_text = ""
        if isinstance(runtime, int) and runtime > 0:
            runtime_text = f"{runtime // 1000}.{(runtime % 1000) // 10}"

        # 0.5.20+ reports checkpoints as objects ({name, family, bytes, ...}) and
        # renamed the per-component booleans to plural arrays (text_encoders /
        # vaes). Normalize both shapes here so the public contract (string list
        # + two booleans) stays stable for the UI and the validators.
        raw_checkpoints = models.get("checkpoints") or []
        checkpoints = [
            str(item.get("name") or "") if isinstance(item, dict) else str(item)
            for item in raw_checkpoints
        ]
        checkpoints = [name for name in checkpoints if name]
        vaes = models.get("vaes") or []
        missing = [str(item) for item in (models.get("missing_components") or []) if str(item)]
        missing_text = any("text" in item.lower() and "encoder" in item.lower() for item in missing)
        missing_video_vae = any("video" in item.lower() and "vae" in item.lower() for item in missing)
        # The engine only opens its own H3 VAE names; unrelated bundles in the
        # same directory (e.g. ``LTX23_video_vae``) must not count as present.
        h3_video_vaes = [
            str(name)
            for name in vaes
            if "video" in str(name).lower() and "vae" in str(name).lower() and "h3" in str(name).lower()
        ]
        has_text_encoder = (
            bool(models.get("text_encoder")) or bool(models.get("text_encoders"))
        ) and not missing_text
        has_video_vae = (
            bool(models.get("video_vae_dec"))
            or bool(models.get("video_vae_enc"))
            or bool(h3_video_vaes)
        ) and not missing_video_vae
        checkpoint_families = {
            str(item.get("name") or ""): str(item.get("family") or "").strip().lower()
            for item in raw_checkpoints
            if isinstance(item, dict) and str(item.get("name") or "")
        }
        # Older engines do not report `family`; fall back to the known filenames.
        for name in checkpoints:
            if not checkpoint_families.get(name):
                checkpoint_families[name] = "ideogram4" if "ideogram" in name.lower() else "h3"
        # Only advertise the render families this app can drive, so a future
        # engine family can never make the tree look like H3.
        known_families = {"h3", "ideogram4"}
        families = sorted(
            {
                checkpoint_families[name]
                for name in checkpoints
                if checkpoint_families.get(name) in known_families
            }
        )
        text_encoder_names = [str(name) for name in (models.get("text_encoders") or [])]
        vae_names = [str(name) for name in vaes]
        ideogram_ready = (
            "ideogram4" in families
            and not missing_text
            and any("qwen3vl_8b" in name.lower() for name in text_encoder_names)
            and any("flux2" in name.lower() and "vae" in name.lower() for name in vae_names)
        )
        checks = []

        gpu_ok = (
            bool(gpu.get("ok"))
            and str(gpu.get("support") or "") in {"supported", "ok", ""}
            and kernel_image_ok is not False
        )
        gpu_detail = (
            f"{gpu.get('name') or '未知'} · cc {gpu.get('cc')} · "
            f"{round((gpu.get('vram_total_mb') or 0) / 1024)} GB"
        )
        if kernel_image_ok is False:
            gpu_detail += " · 缺少当前架构的内核"
        checks.append(
            {
                "id": "gpu",
                "label": "GPU 与架构",
                "status": "ok" if gpu_ok else "error",
                "detail": gpu_detail,
            }
        )
        # The archive is built against a specific CUDA toolkit (cu134 = 13.4,
        # cu128 = 12.8). A 13.x build needs a 13.0+ driver (CUDA minor-version
        # compatibility); 12.x builds keep tela's 12.8 floor rather than
        # relaxing it to 12.0.
        toolkit = str(build.get("cuda_toolkit") or "")
        required_cuda = "12.8"
        toolkit_major = cuda_key(toolkit)[0] if toolkit else 0
        if toolkit_major >= 13:
            required_cuda = f"{toolkit_major}.0"
        driver_ok = True
        if runtime_text:
            driver_ok = cuda_key(runtime_text) >= cuda_key(required_cuda)
        driver_detail = f"CUDA 驱动 {runtime_text or '—'}"
        if toolkit:
            driver_detail += f" · 引擎构建 CUDA {toolkit}（需 {required_cuda}+）"
        checks.append(
            {
                "id": "driver",
                "label": "驱动 / CUDA 运行时",
                "status": "ok" if driver_ok else "error",
                "detail": driver_detail,
            }
        )
        h3_complete = "h3" in families and bool(checkpoints) and has_text_encoder and has_video_vae
        ideogram_complete = ideogram_ready
        models_ok = h3_complete or ideogram_complete
        # Name every family that has a checkpoint, even when it is not complete,
        # so a warning still tells the user which model line is on disk.
        family_bits = [
            label
            for family, label in (("h3", "H3"), ("ideogram4", "Ideogram 4.6"))
            if family in families
        ]
        models_detail = (
            f"{len(checkpoints)} 个 DiT"
            + (f"（{' / '.join(family_bits)}）" if family_bits else "")
            + f" · 文本编码器 {'有' if has_text_encoder else '缺失'}"
        )
        # Ideogram has no H3 video VAE; only H3 trees can be missing it.
        if "h3" in families:
            models_detail += f" · 视频 VAE {'有' if has_video_vae else '缺失'}"
        checks.append(
            {
                "id": "models",
                "label": "模型文件",
                "status": "ok" if models_ok else "warn",
                "detail": models_detail,
            }
        )
        media_ok = bool(media.get("ffmpeg")) and bool(media.get("ffprobe"))
        checks.append(
            {
                "id": "media",
                "label": "ffmpeg / ffprobe",
                "status": "ok" if media_ok else "error",
                "detail": (media.get("version") or "未找到 ffmpeg").split("Copyright")[0].strip(),
            }
        )
        checks.append(
            {
                "id": "cache",
                "label": "缓存目录",
                "status": "ok" if cache.get("writable") else "warn",
                "detail": f"{cache.get('dir') or '—'} · {'可写' if cache.get('writable') else '不可写'}",
            }
        )

        issues = []
        if not driver_ok:
            issues.append(
                {
                    "code": "GPU_DRIVER_UNSUPPORTED",
                    "severity": "error",
                    "message": f"驱动只支持 CUDA {runtime_text or '未知'}，当前引擎需要 {required_cuda}+",
                }
            )
        if not gpu_ok:
            support = str(gpu.get("support") or "")
            if support == "no_kernel_image" or kernel_image_ok is False:
                issues.append(
                    {
                        "code": "GPU_KERNEL_MISSING",
                        "severity": "error",
                        "message": "当前引擎不含此 GPU 架构的内核；RTX 20 / GTX 16（sm_75）需使用自编译引擎",
                    }
                )
            else:
                issues.append(
                    {"code": "GPU_UNSUPPORTED", "severity": "error", "message": "GPU 架构不受支持"}
                )
        if not models_ok:
            issues.append(
                {"code": "MODELS_MISSING", "severity": "warn", "message": "模型文件不完整，无法开始生成"}
            )
        if not media_ok:
            issues.append({"code": "FFMPEG_MISSING", "severity": "error", "message": "ffmpeg 不可用"})

        return {
            "ok": bool(raw.get("ok")),
            "ranAt": now_iso(),
            "durationMs": elapsed,
            "exitCode": rc,
            "exe": str(exe),
            "engineVersion": version,
            "gpu": {
                "name": gpu.get("name"),
                "cc": gpu.get("cc"),
                "support": gpu.get("support"),
                "vramTotalMb": gpu.get("vram_total_mb"),
                "vramFreeMb": gpu.get("vram_free_mb"),
                "driverVersion": gpu.get("driver_version"),
                "runtimeVersion": runtime_text,
                "maxResidentBlocks": gpu.get("max_resident_blocks") or {},
                "kernelImageOk": kernel_image_ok if isinstance(kernel_image_ok, bool) else None,
                "kernelImageError": kernel_image_error,
                "cudaArchitectures": cuda_architectures,
            },
            "models": {
                "dir": models.get("dir"),
                "checkpoints": checkpoints,
                "checkpointFamilies": checkpoint_families,
                "families": families,
                "h3Ready": h3_complete,
                "ideogramReady": ideogram_complete,
                # tela >= 0.5.18 renamed the doctor JSON models block: the
                # singular boolean keys (text_encoder / video_vae_dec /
                # audio_vae) became plural arrays (text_encoders / vaes /
                # missing_components). Accept both shapes so validation does
                # not falsely block newer runtimes.
                "textEncoder": has_text_encoder,
                "videoVaeEnc": bool(models.get("video_vae_enc"))
                or any("video_vae_enc" in str(name).lower() for name in vaes),
                "videoVaeDec": has_video_vae,
                # The exact filename the engine opened (empty when it found
                # none). Lets the UI tell the user what to name the file rather
                # than guessing from a list of candidates.
                "videoVaeDecFile": ""
                if missing_video_vae
                else (
                    models.get("video_vae_dec_file")
                    or _first_named(h3_video_vaes, ("minimax_h3_video_vae", "h3_video_vae"), "video")
                ),
                "imageVae": models.get("image_vae")
                or _first_named(vaes, ("ostris_h3_image_vae", "minimax_h3_image_vae", "ostris_"), "image"),
                "audioVae": bool(models.get("audio_vae")) or any(
                    "audio" in str(v) for v in (models.get("vaes") or [])
                ),
            },
            "media": {
                "ffmpeg": bool(media.get("ffmpeg")),
                "ffprobe": bool(media.get("ffprobe")),
                "version": media.get("version") or "",
            },
            "host": {"ramTotalMb": host.get("ram_total_mb"), "ramAvailMb": host.get("ram_avail_mb")},
            "cache": {"dir": cache.get("dir"), "writable": bool(cache.get("writable"))},
            "checks": checks,
            "issues": issues,
            "raw": raw,
        }

    # ------------------------------------------------------------------
    # update discovery
    # ------------------------------------------------------------------
    def _client(self):
        import httpx

        proxy = str(self._env_provider().get("HTTPS_PROXY") or "") or None
        return httpx.Client(
            timeout=30,
            follow_redirects=True,
            proxy=proxy,
            headers={
                "User-Agent": "TelaDesktop/0.1 (+https://github.com/sfumato-ai/tela)",
                "Accept": "application/vnd.github+json",
            },
        )

    def _fetch_release(self, version: str | None = None) -> dict[str, Any]:
        import httpx

        if version:
            urls = [
                f"https://api.github.com/repos/{GITHUB_REPO}/releases/tags/v{_strip_v(version)}",
                f"https://api.github.com/repos/{GITHUB_REPO}/releases/tags/{version}",
            ]
        else:
            urls = [f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"]

        last_error = ""
        with self._client() as client:
            for url in urls:
                try:
                    resp = client.get(url)
                except Exception as exc:
                    raise EngineError("ENGINE_OFFLINE", "无法连接 GitHub 检查更新", str(exc)) from exc
                if resp.status_code == 404:
                    last_error = f"未找到版本 {version}"
                    continue
                if resp.status_code == 403 and "rate limit" in resp.text.lower():
                    raise EngineError("ENGINE_RATE_LIMIT", "GitHub API 速率限制，请稍后再试", resp.text[:500])
                if resp.status_code != 200:
                    raise EngineError(
                        "ENGINE_UPDATE_FAILED",
                        f"检查更新失败（HTTP {resp.status_code}）",
                        resp.text[:500],
                    )
                data = resp.json()
                if not isinstance(data, dict):
                    raise EngineError("ENGINE_UPDATE_FAILED", "更新响应格式异常")
                return data
        raise EngineError("ENGINE_VERSION_NOT_FOUND", last_error or "未找到指定版本")

    def _release_public(self, release: dict[str, Any], current: str | None) -> dict[str, Any]:
        tag = str(release.get("tag_name") or "")
        latest = _strip_v(tag) or "0.0.0"
        assets = []
        sums_asset = None
        for asset in release.get("assets") or []:
            name = str(asset.get("name") or "")
            item = {
                "name": name,
                "size": int(asset.get("size") or 0),
                "digest": asset.get("digest") or "",
                "url": asset.get("browser_download_url") or "",
            }
            assets.append(item)
            if name == SUMS_ASSET_NAME:
                sums_asset = item
        windows_asset = pick_windows_asset(assets, preferred_cuda_asset())
        update_available = bool(current) and version_key(latest) > version_key(current)
        if not current:
            update_available = False
        return {
            "latest": latest,
            "tag": tag,
            "name": release.get("name") or tag,
            "publishedAt": release.get("published_at"),
            "notes": release.get("body") or "",
            "htmlUrl": release.get("html_url") or f"https://github.com/{GITHUB_REPO}/releases",
            "prerelease": bool(release.get("prerelease")),
            "updateAvailable": update_available,
            "current": current,
            "assets": assets,
            "windowsAsset": windows_asset,
            "sumsAsset": sums_asset,
        }

    def check_update(self, force: bool = False) -> dict[str, Any]:
        current = self.active_version()
        last = self._state.get("lastCheck") or {}
        if (
            not force
            and last.get("checkedAt")
            and int(last.get("checkedEpoch") or 0) > time.time() - 12 * 3600
            and last.get("latest")
        ):
            return {**last, "cached": True, "current": current}

        release = self._fetch_release(None)
        public = self._release_public(release, current)
        last_check = {
            **{k: public[k] for k in ("latest", "tag", "name", "publishedAt", "htmlUrl", "updateAvailable")},
            "checkedAt": now_iso(),
            "checkedEpoch": int(time.time()),
            "current": current,
        }
        self._state["lastCheck"] = last_check
        self._persist()
        return {**public, "cached": False}

    # ------------------------------------------------------------------
    # install: release download
    # ------------------------------------------------------------------
    def install_release(
        self,
        version: str | None = None,
        *,
        emit: Emit | None = None,
        cancel: threading.Event | None = None,
    ) -> dict[str, Any]:
        self._guard_manageable()
        release = self._fetch_release(version)
        public = self._release_public(release, self.active_version())
        target_version = public["latest"]
        asset = public.get("windowsAsset")
        if not asset:
            raise EngineError(
                "ENGINE_ASSET_MISSING",
                "该版本没有 Windows 压缩包",
                ", ".join(a["name"] for a in public["assets"]),
            )

        self._phase(emit, "download", f"准备 tela {target_version} 安装包…", 0, version=target_version)
        zip_path = self.downloads_dir / f"{target_version}-{asset['name']}"
        expected = self._expected_hash(public, emit=emit, cancel=cancel)
        if self._cached_zip_ok(zip_path, asset, expected):
            cached_size = zip_path.stat().st_size
            log.info("reusing cached engine zip: %s (%s bytes)", zip_path, cached_size)
            self._phase(
                emit,
                "download",
                f"使用已缓存的安装包（{human_bytes(cached_size)}，跳过下载）",
                100.0,
                version=target_version,
                receivedBytes=cached_size,
                totalBytes=cached_size,
                cached=True,
            )
        else:
            if zip_path.exists():
                log.warning("discarding invalid cached engine zip: %s", zip_path)
                zip_path.unlink(missing_ok=True)
            self._phase(emit, "download", f"下载 tela {target_version}…", 0, version=target_version)
            self._download_asset(asset, zip_path, emit=emit, cancel=cancel)

        self._phase(emit, "verify", "校验 SHA256…", None, version=target_version)
        actual = sha256_file(zip_path)
        if expected and actual.lower() != expected.lower():
            try:
                zip_path.unlink()
            except OSError:
                pass
            raise EngineError(
                "ENGINE_HASH_MISMATCH",
                "引擎包校验失败，已删除下载文件",
                f"expected {expected[:16]}…, got {actual[:16]}…",
            )
        if not expected:
            self._phase(emit, "verify", "上游未提供校验值，已跳过哈希比对", None, version=target_version, warning=True)

        result = self.install_zip(
            zip_path,
            expected_version=target_version,
            source="github",
            emit=emit,
            cancel=cancel,
            cleanup_zip=not bool(self._state_settings_keep_zip()),
        )
        return result

    def _state_settings_keep_zip(self) -> bool:
        value = os.environ.get("TELA_KEEP_ENGINE_ZIP", "")
        if value in {"1", "true", "on"}:
            return True
        try:
            return bool(self._keep_zip_provider())
        except Exception:  # pragma: no cover - settings are local JSON, but stay safe
            log.warning("keepZip setting could not be read; defaulting to discard", exc_info=True)
            return False

    def _cached_zip_ok(self, zip_path: Path, asset: dict[str, Any], expected: str) -> bool:
        """Whether an already downloaded package can be reused for this asset."""
        try:
            size = zip_path.stat().st_size
        except OSError:
            return False
        if size <= 0:
            return False
        expected_size = int(asset.get("size") or 0)
        if expected_size and size != expected_size:
            return False
        if expected:
            try:
                return sha256_file(zip_path).lower() == expected.lower()
            except OSError:
                return False
        return True

    def _discard_zip(self, zip_path: Path) -> None:
        for candidate in (zip_path, zip_path.with_name(zip_path.name + ".part")):
            try:
                candidate.unlink(missing_ok=True)
            except OSError:
                pass

    def _expected_hash(
        self, release: dict[str, Any], *, emit: Emit | None = None, cancel: threading.Event | None = None
    ) -> str:
        sums = release.get("sumsAsset")
        asset = release.get("windowsAsset") or {}
        if sums and sums.get("url"):
            try:
                with self._client() as client:
                    resp = client.get(sums["url"], timeout=20)
                if resp.status_code == 200:
                    for line in resp.text.splitlines():
                        parts = line.split()
                        if len(parts) >= 2 and parts[-1].lstrip("*") == asset.get("name"):
                            return parts[0]
            except Exception as exc:  # noqa: BLE001 - checksum lookup is best effort
                log.warning("could not fetch SHA256SUMS.txt: %s", exc)
        digest = str(asset.get("digest") or "")
        if digest.startswith("sha256:"):
            return digest.split(":", 1)[1]
        return ""

    def _download_asset(
        self,
        asset: dict[str, Any],
        dest: Path,
        *,
        emit: Emit | None = None,
        cancel: threading.Event | None = None,
    ) -> None:
        """Download one release asset through the shared resumable client."""
        from .fetch import FetchError, download_file

        def progress(phase: str, message: str, pct: float | None, extra: dict[str, Any]) -> None:
            self._phase(emit, phase, message, pct, **extra)

        try:
            download_file(
                asset["url"],
                dest,
                proxy=str(self._env_provider().get("HTTPS_PROXY") or "") or None,
                expected_size=int(asset.get("size") or 0),
                cancel=cancel,
                progress=progress,
            )
        except FetchError as exc:
            if exc.code == "FETCH_CANCELLED":
                raise EngineError("ENGINE_CANCELLED", "已取消引擎更新") from exc
            raise EngineError(
                "ENGINE_DOWNLOAD_FAILED",
                "下载引擎失败",
                exc.detail or exc.message,
            ) from exc

    def _move_payload(self, payload_root: Path, staging: Path, target: Path, *, attempts: int = 5) -> None:
        """Move the extracted payload into its version directory.

        Windows 上杀毒软件、搜索索引或资源管理器可能短暂占用新解压的文件，
        第一次 rename 失败很常见；用短退避重试，避免 600 MB 的包白下载。
        """
        last_error: BaseException | None = None
        for attempt in range(1, attempts + 1):
            try:
                try:
                    # 同卷内 rename 是原子操作，也不会因目录里文件多而变慢。
                    os.replace(payload_root, target)
                except OSError as exc:
                    cross_device = exc.errno == errno.EXDEV or getattr(exc, "winerror", None) == 17
                    if not cross_device:
                        raise
                    shutil.move(str(payload_root), str(target))
                if payload_root != staging:
                    remove_tree_safe(staging)
                return
            except OSError as exc:
                last_error = exc
                log.warning(
                    "moving engine payload failed (attempt %s/%s): %s -> %s: %s",
                    attempt,
                    attempts,
                    payload_root,
                    target,
                    exc,
                )
                # shutil.move 的复制回退失败时可能留下半成品目录。
                remove_tree_safe(target)
                if attempt < attempts:
                    time.sleep(min(0.6 * attempt, 3.0))
        remove_tree_safe(staging)
        raise EngineError(
            "ENGINE_INSTALL_FAILED",
            "移动引擎文件失败（文件可能被杀毒软件或索引服务占用，请重试；安装包已缓存）",
            f"source={payload_root}; target={target}; {last_error}",
        )

    # ------------------------------------------------------------------
    # install: local zip
    # ------------------------------------------------------------------
    def install_zip(
        self,
        zip_path: Path | str,
        *,
        expected_version: str | None = None,
        source: str = "local",
        emit: Emit | None = None,
        cancel: threading.Event | None = None,
        cleanup_zip: bool = False,
    ) -> dict[str, Any]:
        self._guard_manageable()
        zip_path = Path(zip_path).expanduser().resolve()
        if not zip_path.is_file():
            raise EngineError("ENGINE_ZIP_MISSING", "引擎压缩包不存在", str(zip_path))
        if zip_path.suffix.lower() != ".zip":
            raise EngineError("ENGINE_ZIP_INVALID", "请选择 tela 的 Windows .zip 发布包")

        staging = self.staging_dir / f"{int(time.time())}-{uuid.uuid4().hex[:8]}"
        self._phase(emit, "extract", "解压引擎包…", 0, source=str(zip_path))

        def on_extract(done: int, total: int) -> None:
            pct = round(done * 100.0 / total, 1) if total else None
            self._phase(emit, "extract", f"解压 {done}/{total}", pct)

        try:
            safe_extract_zip(
                zip_path,
                staging,
                progress=on_extract,
                cancelled=(lambda: bool(cancel and cancel.is_set())),
            )
        except InterruptedError as exc:
            remove_tree_safe(staging)
            raise EngineError("ENGINE_CANCELLED", "已取消引擎安装") from exc
        except Exception as exc:
            remove_tree_safe(staging)
            raise EngineError("ENGINE_EXTRACT_FAILED", "解压引擎包失败", str(exc)) from exc

        exe = find_engine_exe(staging)
        if not exe:
            remove_tree_safe(staging)
            raise EngineError("ENGINE_EXE_MISSING", "压缩包中没有找到 tela.exe")

        self._phase(emit, "smoke", "验证引擎可执行…", None)
        try:
            probe = self._probe_exe(exe)
        except EngineError as exc:
            remove_tree_safe(staging)
            raise EngineError("ENGINE_SMOKE_FAILED", "引擎冒烟测试失败", exc.detail or exc.message) from exc

        version = probe.get("version") or ""
        if not version or version == "unknown":
            remove_tree_safe(staging)
            raise EngineError("ENGINE_VERSION_UNKNOWN", "无法从引擎输出中识别版本号", probe.get("output"))
        if expected_version and version != _strip_v(expected_version):
            remove_tree_safe(staging)
            raise EngineError(
                "ENGINE_VERSION_MISMATCH",
                "压缩包版本与预期不一致",
                f"expected {expected_version}, got {version}",
            )

        payload_root = engine_payload_root(exe)
        target = self._version_dir(version)
        if target.exists():
            existing_exe = find_engine_exe(target)
            remove_tree_safe(staging)
            if existing_exe:
                try:
                    existing_probe = self._probe_exe(existing_exe)
                except EngineError as exc:
                    raise EngineError(
                        "ENGINE_VERSION_EXISTS",
                        f"版本 {version} 的现有目录不可用，请先删除后重试",
                        f"{target}: {exc.message}",
                    ) from exc
                if existing_probe.get("version") != version:
                    raise EngineError(
                        "ENGINE_VERSION_EXISTS",
                        f"版本 {version} 的现有目录不可用，请先删除后重试",
                        f"{target}: 实际版本 {existing_probe.get('version')}",
                    )
                if self.active_version() != version:
                    self.activate(version, emit=emit)
                if cleanup_zip:
                    self._discard_zip(zip_path)
                result = self.public_state()
                result["reused"] = True
                return result
            raise EngineError(
                "ENGINE_VERSION_EXISTS",
                f"版本 {version} 的目录已存在但不可用",
                str(target),
            )

        self._phase(emit, "install", "安装引擎文件…", None)
        target.parent.mkdir(parents=True, exist_ok=True)
        self._move_payload(payload_root, staging, target)

        size = directory_size(target)
        self._size_cache[version] = size
        sha = sha256_file(zip_path) if zip_path.is_file() else ""
        entry = next(
            (item for item in self._state["installed"] if item.get("version") == version),
            None,
        )
        if entry is None:
            entry = {"version": version}
            self._state["installed"].append(entry)
        entry.update(
            {
                "source": source,
                "installedAt": now_iso(),
                "sha256": sha,
                "sizeBytes": size,
                "abi": probe.get("abi"),
                "path": str(target),
            }
        )

        self.activate(version, emit=emit)
        if cleanup_zip:
            self._discard_zip(zip_path)
        result = self.public_state()
        result["reused"] = False
        return result

    # ------------------------------------------------------------------
    # activation / rollback / verify / remove
    # ------------------------------------------------------------------
    def _guard_manageable(self) -> None:
        if self.external:
            raise EngineError(
                "ENGINE_LINKED",
                "当前为外部链接引擎，请移除 TELA_ENGINE_DIR 后使用版本管理",
                str(self.external_dir or ""),
            )

    def activate(self, version: str, *, emit: Emit | None = None) -> dict[str, Any]:
        self._guard_manageable()
        exe = self._exe_for(version)
        if not exe:
            raise EngineError("ENGINE_NOT_FOUND", f"版本 {version} 未安装或文件缺失")
        with self._lock:
            current = self.active_version()
            if current == version:
                return self.public_state()
            self._state["active"] = version
            if current and current != version:
                self._state["backup"] = current
            if self._state.get("backup") == version:
                self._state["backup"] = None
            self._persist()
            self._prune({version, self._state.get("backup")})
        self._emit("engine.changed", {"active": version, "backup": self._state.get("backup")})
        self._phase(emit, "activate", f"已切换到 tela {version}", 100.0, version=version)
        return self.public_state()

    def rollback(self, *, emit: Emit | None = None) -> dict[str, Any]:
        self._guard_manageable()
        backup = self._state.get("backup")
        if not backup:
            raise EngineError("ENGINE_NO_BACKUP", "没有可回滚的备份版本")
        previous = self.active_version()
        state = self.activate(backup, emit=emit)
        return {**state, "rolledBackFrom": previous, "rolledBackTo": backup}

    def verify(self, version: str | None = None) -> dict[str, Any]:
        version = version or self.active_version()
        if not version:
            raise EngineError("ENGINE_NOT_FOUND", "尚未安装 tela 引擎")
        exe = self._exe_for(version)
        if not exe:
            raise EngineError("ENGINE_NOT_FOUND", f"版本 {version} 的文件缺失")
        probe = self._probe_exe(exe)
        for entry in self._state.get("installed", []):
            if entry.get("version") == version:
                entry["verifiedAt"] = now_iso()
        if not self.external:
            self._persist()
        size = self._version_size(version)
        return {
            "ok": probe.get("version") == version,
            "version": probe.get("version"),
            "expected": version,
            "abi": probe.get("abi"),
            "output": probe.get("output"),
            "exe": str(exe),
            "sizeBytes": size,
            "verifiedAt": now_iso(),
        }

    def remove(self, version: str) -> dict[str, Any]:
        self._guard_manageable()
        if version in {self.active_version(), self._state.get("backup")}:
            raise EngineError("ENGINE_IN_USE", "不能删除当前版本或备份版本")
        target = self._version_dir(version)
        if target.exists():
            self._size_cache.pop(version, None)
            remove_tree_safe(target)
        self._state["installed"] = [
            item for item in self._state.get("installed", []) if item.get("version") != version
        ]
        self._persist()
        return self.public_state()

    def _prune(self, keep: set[str | None]) -> None:
        keep_versions = {v for v in keep if v}
        if not self.versions_dir.is_dir():
            return
        for child in self.versions_dir.iterdir():
            if not child.is_dir() or child.name in keep_versions:
                continue
            try:
                trash = self.trash_dir / f"{child.name}-{uuid.uuid4().hex[:6]}"
                os.replace(child, trash)
                remove_tree_safe(trash)
                self._size_cache.pop(child.name, None)
                log.info("pruned engine version %s", child.name)
            except OSError as exc:
                log.warning("failed to prune engine %s: %s", child, exc)

    # ------------------------------------------------------------------
    def _phase(
        self,
        emit: Emit | None,
        phase: str,
        message: str,
        pct: float | None,
        **extra: Any,
    ) -> None:
        payload = {
            "phase": phase,
            "message": message,
            "pct": pct,
            "version": self.active_version(),
            "at": now_iso(),
        }
        payload.update(extra)
        target = emit or self._emit
        try:
            target("engine.state", payload)
        except Exception:
            log.exception("event emit failed")
