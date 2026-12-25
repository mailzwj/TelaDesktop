"""User favourites for the model picker.

The picker merges the primary model root with an optional ComfyUI tree, which can
easily contain hundreds of files.  The only per-user state derived from that
list is the set of favourited entries, so it lives in its own small JSON file
rather than in ``settings.json`` (see ``docs/superpowers/specs/2026-12-25-model-picker-design.md``).

Paths are stored exactly as the catalogue reports them and compared
case-insensitively on Windows.  No existence check and no ``resolve()`` here:
a model may live on a network or removable drive that is temporarily offline.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

from .util import atomic_write_json

log = logging.getLogger(__name__)

FILE_VERSION = 1
MAX_FAVORITES = 10_000
MAX_PATH_LENGTH = 4096
INVALID_PATH_CODE = "MODEL_FAVORITE_PATH_INVALID"


class ModelPrefsError(Exception):
    """A user-correctable model-favourite problem."""

    def __init__(
        self, message: str, code: str = INVALID_PATH_CODE, detail: str = ""
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail

    def __str__(self) -> str:
        return self.message


def _favorite_key(path: str) -> str:
    """Compare favourites case-insensitively without resolving symlinks."""
    return os.path.normcase(os.path.normpath(path))


class ModelPrefs:
    """Favourites persisted in ``config/model-prefs.json``."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._favorites: list[str] | None = None

    def favorites(self) -> list[str]:
        with self._lock:
            return list(self._load_locked())

    def set_favorite(self, path: str, favorite: bool) -> list[str]:
        """Add or remove one favourite and return the full (already-saved) list."""
        text = self._validated(path)
        with self._lock:
            items = self._load_locked()
            key = _favorite_key(text)
            existing = next(
                (item for item in items if _favorite_key(item) == key), None
            )
            changed = False
            if favorite:
                if existing is None:
                    if len(items) >= MAX_FAVORITES:
                        raise ModelPrefsError(
                            f"收藏数量已达上限（{MAX_FAVORITES}）",
                            detail=text,
                        )
                    items = [*items, text]
                    changed = True
            elif existing is not None:
                items = [item for item in items if _favorite_key(item) != key]
                changed = True
            # Persist before publishing to the cache: if the write fails, the
            # in-memory list must still match the file, otherwise a later retry
            # would see the favourite as already present and skip the write.
            if changed:
                self._save_locked(items)
            self._favorites = items
            return list(items)

    def _validated(self, path: str) -> str:
        text = str(path or "").strip()
        if not text:
            raise ModelPrefsError("收藏路径不能为空")
        if len(text) > MAX_PATH_LENGTH:
            raise ModelPrefsError(
                "收藏路径过长", detail=f"{len(text)} > {MAX_PATH_LENGTH}"
            )
        if not Path(text).is_absolute():
            raise ModelPrefsError("收藏路径必须是绝对路径", detail=text)
        return text

    def _load_locked(self) -> list[str]:
        if self._favorites is not None:
            return self._favorites
        favorites: list[str] = []
        if self.path.is_file():
            payload: Any = None
            try:
                payload = json.loads(self.path.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError) as exc:
                log.warning(
                    "model-prefs file is unreadable; starting with no favourites: %s",
                    exc,
                )
            if isinstance(payload, dict):
                raw = payload.get("favorites")
                if isinstance(raw, list):
                    seen: set[str] = set()
                    for item in raw:
                        if not isinstance(item, str):
                            continue
                        text = item.strip()
                        if not text or len(text) > MAX_PATH_LENGTH:
                            continue
                        try:
                            if not Path(text).is_absolute():
                                continue
                        except OSError:
                            continue
                        key = _favorite_key(text)
                        if key in seen:
                            continue
                        seen.add(key)
                        favorites.append(text)
            elif payload is not None:
                log.warning(
                    "model-prefs file does not contain a JSON object; ignoring it"
                )
        self._favorites = favorites
        return favorites

    def _save_locked(self, favorites: list[str]) -> None:
        payload: dict[str, Any] = {
            "version": FILE_VERSION,
            "favorites": favorites,
        }
        atomic_write_json(self.path, payload)
