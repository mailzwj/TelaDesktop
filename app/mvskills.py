"""User-authored MV storyboard specs, layered on top of the bundled guide.

MV storyboard generation already injects the bundled ``h3-mv-spec-v2`` skill
plus the MiniMax H3 Ref2VA reference. Users sometimes need house rules on top
(shot pacing, branding beats, on-screen text policy). This store keeps those
extra specs as plain Markdown under ``config/mvskills`` so they are editable,
importable and removable without touching the packaged resources.

An entry is *additive*: the bundled guide always runs, and the selected spec is
appended after it. Keeping it append-only means a malformed or overly narrow
custom spec degrades the prompt instead of silently dropping the base contract.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .drafts import RESERVED, DRAFT_ID_RE
from .util import atomic_write_json, atomic_write_text, now_iso, read_json

SKILL_ID_RE = DRAFT_ID_RE
BUILTIN_ID = "builtin:h3-mv-spec-v2"
MAX_SKILL_TEXT = 64 * 1024
MAX_TITLE = 120
MAX_DESCRIPTION = 400
_H1_RE = re.compile(r"^#\s+\S")


class MvSkillError(ValueError):
    """A user-correctable MV skill problem."""

    def __init__(self, message: str, code: str = "MV_SKILL_INVALID") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


def _strip_heading(line: str) -> str:
    return line.strip().lstrip("#").strip()


def _title_from(text: str, fallback: str) -> str:
    """First H1 heading, else the first non-empty line, else the fallback."""
    for line in text.splitlines():
        if _H1_RE.match(line.strip()):
            heading = _strip_heading(line)
            if heading:
                return heading[:MAX_TITLE]
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return _strip_heading(stripped)[:MAX_TITLE] or fallback
    return fallback


def _with_heading(body: str, title: str) -> str:
    """Keep the stored H1 in sync with the title the user typed.

    Only a real H1 is replaced; a body that opens with ``## …`` (or plain text)
    gets an H1 prepended instead of losing its own heading.
    """
    lines = body.splitlines()
    if lines and _H1_RE.match(lines[0].strip()):
        lines[0] = f"# {title}"
        return "\n".join(lines).strip()
    return f"# {title}\n\n{body}".strip()


def _path(root: Path, skill_id: str) -> Path:
    if not SKILL_ID_RE.match(str(skill_id or "")) or str(skill_id).split(".")[0].lower() in RESERVED:
        raise MvSkillError(f"规范标识不合法：{skill_id}", "MV_SKILL_ID_INVALID")
    return root / f"{skill_id}.md"


def _meta_path(root: Path, skill_id: str) -> Path:
    return root / f"{skill_id}.json"


def _slug(title: str) -> str:
    text = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    # A title made of CJK characters collapses to a stub such as "a" or "1";
    # prefer a neutral, still-readable name over those fragments.
    if len(text) < 2 or text.isdigit():
        return "spec"
    return text[:48]


def _item(root: Path, path: Path) -> dict[str, Any] | None:
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not text:
        return None
    meta = read_json(_meta_path(root, path.stem), default={})
    meta = meta if isinstance(meta, dict) else {}
    try:
        size = path.stat().st_size
        updated = float(path.stat().st_mtime)
    except OSError:
        size = len(text.encode("utf-8"))
        updated = 0.0
    title = str(meta.get("title") or "").strip() or _title_from(text, path.stem)
    return {
        "id": path.stem,
        "title": title[:MAX_TITLE],
        "description": str(meta.get("description") or "").strip()[:MAX_DESCRIPTION],
        "sizeBytes": size,
        "updatedAt": updated,
        "builtin": False,
        "text": text,
    }


def builtin_entry() -> dict[str, Any]:
    """Description of the packaged guide, so the picker can list it."""
    return {
        "id": BUILTIN_ID,
        "title": "内置 · h3-mv-spec-v2",
        "description": "应用内置 MV 分镜规范：全片 Ref2VA、按歌词时间戳切镜、首镜歌名歌手动效。",
        "builtin": True,
        "sizeBytes": 0,
        "updatedAt": 0.0,
    }


class MvSkillStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def list(self) -> list[dict[str, Any]]:
        """Built-in first, then user specs newest first (without their text)."""
        items = [builtin_entry()]
        if self.root.is_dir():
            for path in sorted(self.root.glob("*.md")):
                if not SKILL_ID_RE.match(path.stem):
                    continue
                item = _item(self.root, path)
                if item is not None:
                    items.append(item)
        user = [item for item in items if not item["builtin"]]
        user.sort(key=lambda item: item.get("updatedAt") or 0.0, reverse=True)
        return [items[0], *user]

    def get(self, skill_id: str) -> dict[str, Any]:
        if skill_id == BUILTIN_ID:
            return builtin_entry()
        path = _path(self.root, skill_id)
        item = _item(self.root, path) if path.is_file() else None
        if item is None:
            raise MvSkillError(f"分镜规范不存在：{skill_id}", "MV_SKILL_NOT_FOUND")
        return item

    def read_text(self, skill_id: str) -> str:
        """Text for prompt injection; empty string for the bundled guide."""
        if not skill_id or skill_id == BUILTIN_ID:
            return ""
        return str(self.get(skill_id).get("text") or "")

    def save(self, skill_id: str | None, *, title: str, text: str, description: str = "") -> dict[str, Any]:
        title = str(title or "").strip()
        if not title:
            raise MvSkillError("请填写规范标题", "MV_SKILL_INVALID")
        if len(title) > MAX_TITLE:
            raise MvSkillError(f"标题最多 {MAX_TITLE} 个字符", "MV_SKILL_INVALID")
        if not isinstance(text, str) or not text.strip():
            raise MvSkillError("规范内容不能为空", "MV_SKILL_INVALID")
        body = text.strip()
        if len(body) > MAX_SKILL_TEXT:
            raise MvSkillError(
                f"规范内容最多 {MAX_SKILL_TEXT // 1024} K 字符，请精简后保存",
                "MV_SKILL_TOO_LARGE",
            )
        note = str(description or "").strip()
        if len(note) > MAX_DESCRIPTION:
            raise MvSkillError(f"说明最多 {MAX_DESCRIPTION} 个字符", "MV_SKILL_INVALID")

        if skill_id:
            if skill_id == BUILTIN_ID:
                raise MvSkillError("内置规范只读", "MV_SKILL_BUILTIN_READONLY")
            path = _path(self.root, skill_id)
        else:
            base = _slug(title)
            candidate = base
            index = 2
            while (self.root / f"{candidate}.md").exists():
                candidate = f"{base}-{index}"
                index += 1
            path = _path(self.root, candidate)

        # Keep the stored H1 in sync with the title, then persist the label and
        # note as a sidecar so an edited title is not overridden by the heading.
        body = _with_heading(body, title)
        self.root.mkdir(parents=True, exist_ok=True)
        atomic_write_text(path, body)
        atomic_write_json(
            _meta_path(self.root, path.stem),
            {"title": title, "description": note, "updatedAt": now_iso()},
        )
        item = _item(self.root, path)
        if item is None:
            raise MvSkillError("保存后无法读取规范文件", "MV_SKILL_INVALID")
        item["savedAt"] = now_iso()
        return item

    def delete(self, skill_id: str) -> bool:
        if skill_id == BUILTIN_ID:
            raise MvSkillError("内置规范只读", "MV_SKILL_BUILTIN_READONLY")
        path = _path(self.root, skill_id)
        if not path.is_file():
            raise MvSkillError(f"分镜规范不存在：{skill_id}", "MV_SKILL_NOT_FOUND")
        path.unlink()
        meta = _meta_path(self.root, path.stem)
        if meta.is_file():
            meta.unlink()
        return True

    def import_file(self, source: str | Path) -> dict[str, Any]:
        target = Path(source).expanduser()
        if not target.is_file():
            raise MvSkillError(f"找不到文件：{target}", "MV_SKILL_INVALID")
        if target.suffix.lower() not in {".md", ".markdown", ".txt"}:
            raise MvSkillError("只支持 .md / .markdown / .txt 文件", "MV_SKILL_INVALID")
        try:
            text = target.read_text(encoding="utf-8")
        except OSError as exc:
            raise MvSkillError(f"无法读取文件：{exc}", "MV_SKILL_INVALID") from exc
        except UnicodeDecodeError as exc:
            raise MvSkillError("文件不是 UTF-8 编码，请另存为 UTF-8", "MV_SKILL_INVALID") from exc
        if not text.strip():
            raise MvSkillError("文件内容为空", "MV_SKILL_INVALID")
        title = _title_from(text, target.stem)
        return self.save(None, title=title, text=text)
