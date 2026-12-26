"""Bundled video-tutorial catalogue (``resources/tutorials/manifest.json``).

The tutorial page is driven entirely by this manifest: titles, Douyin links and
the QR image file for each episode live in JSON, so adding an episode needs no
frontend change. The images are served through the authenticated API (see
``app/server.py``) rather than from ``web/dist`` so they stay in the bundled
``resources`` tree and work in the frozen build.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from . import paths
from .util import read_json

MANIFEST_SCHEMA = 1

# Episode ids and image names are used in URLs and filesystem lookups, so keep
# them to a conservative ASCII subset. The id must be unique within the list.
VALID_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,31}$")
VALID_IMAGE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}\.png$")


class TutorialError(Exception):
    def __init__(self, message: str, code: str = "TUTORIALS_INVALID", detail: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.detail = detail


def _coerce_entry(raw: Any, seen: set[str]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise TutorialError("教程清单条目必须是对象", detail=str(raw)[:120])
    tutorial_id = str(raw.get("id") or "").strip()
    if not VALID_ID.match(tutorial_id):
        raise TutorialError("教程 id 非法", detail=tutorial_id[:80])
    if tutorial_id in seen:
        raise TutorialError("教程 id 重复", detail=tutorial_id[:80])
    seen.add(tutorial_id)

    title = str(raw.get("title") or "").strip()
    if not title:
        raise TutorialError("教程标题不能为空", detail=tutorial_id)

    url = str(raw.get("url") or "").strip()
    if not url.lower().startswith(("http://", "https://")):
        raise TutorialError("教程链接必须以 http:// 或 https:// 开头", detail=url[:200])

    image = str(raw.get("image") or "").strip()
    if not VALID_IMAGE.match(image):
        raise TutorialError("教程二维码文件名非法", detail=image[:120])

    return {"id": tutorial_id, "title": title, "url": url, "image": image}


def _tutorials_root() -> Path:
    root = paths.tutorials_dir()
    if not root.is_dir():
        raise TutorialError("找不到内置教程资源目录", detail=str(root))
    return root


def load_tutorials() -> list[dict[str, Any]]:
    """Read and validate the bundled manifest, preserving its order."""
    path = paths.tutorials_manifest_path()
    if not path.is_file():
        raise TutorialError("找不到教程清单", detail=str(path))
    parsed = read_json(path)
    if not isinstance(parsed, dict):
        raise TutorialError("教程清单不是合法的 JSON 对象", detail=str(path))
    schema = parsed.get("schema")
    if schema != MANIFEST_SCHEMA:
        raise TutorialError("教程清单版本不受支持", detail=f"schema={schema!r}")

    raw_list = parsed.get("tutorials")
    if not isinstance(raw_list, list):
        raise TutorialError("教程清单缺少 tutorials 数组", detail=str(path))

    root = _tutorials_root()
    seen: set[str] = set()
    tutorials: list[dict[str, Any]] = []
    for raw in raw_list:
        entry = _coerce_entry(raw, seen)
        if not (root / entry["image"]).is_file():
            raise TutorialError("教程二维码图片缺失", detail=entry["image"])
        tutorials.append(entry)
    return tutorials


def image_path(image: str) -> Path:
    """Resolve a manifest image name inside the tutorials directory.

    The name is re-validated here because it also reaches the HTTP route
    directly; path separators and ``..`` can never survive ``VALID_IMAGE``.
    """
    if not VALID_IMAGE.match(image):
        raise TutorialError("教程二维码文件名非法", detail=image[:120])
    root = _tutorials_root()
    target = (root / image).resolve()
    if root.resolve() not in target.parents:
        raise TutorialError("教程二维码文件名非法", detail=image[:120])
    if not target.is_file():
        raise TutorialError("教程二维码图片不存在", code="TUTORIAL_IMAGE_NOT_FOUND", detail=image[:120])
    return target
