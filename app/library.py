"""作品库：输出产物的索引、缩略图缓存与元数据旁车。

设计要点：

- 索引放在 ``<data>/library/index.sqlite3``，与 jobs 分开，删库不影响任务历史。
- 行的主键是路径摘要而不是自增 id，扫描同一个文件永远落在同一行。
- ``scan()`` 同时吃两路输入：任务产物（带 argv/spec/seed 等权威元数据）和输出
  目录遍历（捕捉手工放入的文件）。两侧都按 (mtime, size) 做增量。
- 除扫描与读取外，所有写操作都在 ``self._lock`` 下进行；Windows 上
  ``os.replace`` 期间文件会短暂不可读，不加锁会读到半截。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterable

from .media import probe_asset
from .util import now_iso

log = logging.getLogger(__name__)


def _job_spec_section(job: dict[str, Any] | None, key: str) -> dict[str, Any]:
    """Return a nested spec object, or an empty object for audio/legacy jobs.

    Audio specs reuse ``spec.model`` as a path string while render specs use it
    as an object; non-dict sections must not crash the whole library scan.
    """
    if not isinstance(job, dict):
        return {}
    spec = job.get("spec")
    if not isinstance(spec, dict):
        return {}
    value = spec.get(key)
    return value if isinstance(value, dict) else {}

INDEXABLE_EXTS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".gif",
    ".bmp",
    ".mp4",
    ".webm",
    ".mov",
    ".m4v",
    ".mkv",
    ".wav",
    ".mp3",
    ".flac",
}

_SKIP_DIRS = {".trash", ".downloads", ".staging", "node_modules", ".git", "__pycache__"}
_MAX_SCAN_FILES = 5000
_MAX_DEPTH = 6

_SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id           TEXT PRIMARY KEY,
    path         TEXT NOT NULL UNIQUE,
    kind         TEXT NOT NULL DEFAULT '',
    size_bytes   INTEGER NOT NULL DEFAULT 0,
    width        INTEGER,
    height       INTEGER,
    duration_s   REAL,
    created_at   TEXT NOT NULL DEFAULT '',
    mtime_ns     INTEGER NOT NULL DEFAULT 0,
    mode         TEXT NOT NULL DEFAULT '',
    seed         INTEGER,
    model        TEXT NOT NULL DEFAULT '',
    prompt       TEXT NOT NULL DEFAULT '',
    job_id       TEXT NOT NULL DEFAULT '',
    argv         TEXT NOT NULL DEFAULT '[]',
    spec_json    TEXT NOT NULL DEFAULT '{}',
    favorite     INTEGER NOT NULL DEFAULT 0,
    tags         TEXT NOT NULL DEFAULT '',
    engine       TEXT NOT NULL DEFAULT '',
    elapsed_s    REAL,
    indexed_at   TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_items_created ON items(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_items_kind ON items(kind);
CREATE INDEX IF NOT EXISTS idx_items_fav ON items(favorite);
CREATE TABLE IF NOT EXISTS dismissed (
    path         TEXT PRIMARY KEY,
    mtime_ns     INTEGER NOT NULL DEFAULT 0,
    dismissed_at TEXT NOT NULL DEFAULT ''
);
"""


def item_id(path: str | Path) -> str:
    """Stable id for a path; the same file always maps to the same row."""
    try:
        resolved = str(Path(path).resolve())
    except OSError:
        resolved = str(path)
    return hashlib.sha256(resolved.encode("utf-8")).hexdigest()[:16]


def _iso_from_epoch(value: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(value))


class LibraryStore:
    def __init__(
        self,
        root: Path | str,
        *,
        sidecar: bool | Callable[[], bool] = True,
    ) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.db_path = self.root / "index.sqlite3"
        self.thumbs_dir = self.root / "thumbs"
        self.thumbs_dir.mkdir(parents=True, exist_ok=True)
        # Settings can flip the sidecar preference at runtime, so accept either
        # a plain bool (tests, scripts) or a provider the server re-reads.
        self._sidecar_provider: Callable[[], bool] = (
            sidecar if callable(sidecar) else (lambda: bool(sidecar))
        )
        self._lock = threading.RLock()
        with self._db() as conn:
            conn.executescript(_SCHEMA)

    @property
    def sidecar(self) -> bool:
        try:
            return bool(self._sidecar_provider())
        except Exception:  # pragma: no cover - settings read is in-process
            log.debug("sidecar preference unreadable; treating it as enabled", exc_info=True)
            return True

    # -- plumbing ------------------------------------------------------
    @contextmanager
    def _db(self):
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.executescript(_SCHEMA)
            yield conn
            conn.commit()
        finally:
            conn.close()

    # -- scanning ------------------------------------------------------
    def scan(
        self,
        roots: Iterable[Path | str] = (),
        jobs: Iterable[dict[str, Any]] = (),
    ) -> dict[str, int]:
        """Index job artefacts and directory contents. Returns counters."""
        stats = {"added": 0, "updated": 0, "skipped": 0, "removed": 0}
        seen: set[str] = set()

        for job in jobs:
            for artifact in job.get("artifacts") or []:
                path = str(artifact.get("path") or "")
                if not path:
                    continue
                changed = self._ingest(
                    path,
                    job=job,
                    hint_kind=str(artifact.get("kind") or ""),
                    hint_size=int(artifact.get("sizeBytes") or 0),
                )
                if changed == "added":
                    stats["added"] += 1
                elif changed == "updated":
                    stats["updated"] += 1
                elif changed == "skipped":
                    stats["skipped"] += 1
                if changed in {"added", "updated", "skipped"}:
                    seen.add(str(Path(path).resolve()))

        for root in roots:
            if not root:
                continue
            for path in self._walk(Path(root)):
                resolved = str(path.resolve())
                if resolved in seen:
                    continue
                changed = self._ingest(str(path))
                if changed == "added":
                    stats["added"] += 1
                elif changed == "updated":
                    stats["updated"] += 1
                elif changed == "skipped":
                    stats["skipped"] += 1

        stats["removed"] = self._drop_missing()
        return stats

    def _walk(self, root: Path) -> list[Path]:
        found: list[Path] = []
        if not root.is_dir():
            return found
        base_depth = len(root.parts)
        try:
            for dirpath, dirnames, filenames in os.walk(root):
                current = Path(dirpath)
                if len(current.parts) - base_depth >= _MAX_DEPTH:
                    dirnames[:] = []
                dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in _SKIP_DIRS]
                for name in filenames:
                    if name.startswith(".") or name.endswith(".tmp"):
                        continue
                    if Path(name).suffix.lower() not in INDEXABLE_EXTS:
                        continue
                    found.append(current / name)
                    if len(found) >= _MAX_SCAN_FILES:
                        return found
        except OSError:
            log.debug("scan failed under %s", root, exc_info=True)
        return found

    def _ingest(
        self,
        raw_path: str,
        *,
        job: dict[str, Any] | None = None,
        hint_kind: str = "",
        hint_size: int = 0,
    ) -> str:
        try:
            target = Path(os.path.expandvars(os.path.expanduser(raw_path)))
            if not target.is_file():
                return "missing"
            stat = target.stat()
        except OSError:
            return "missing"
        if target.suffix.lower() not in INDEXABLE_EXTS:
            return "unsupported"

        key = item_id(target)
        with self._lock, self._db() as conn:
            # A removed item stays removed while the file is byte-identical.
            # Re-rendering the same filename (new mtime) brings it back.
            dismissed = conn.execute(
                "SELECT mtime_ns FROM dismissed WHERE path = ?", (str(target.resolve()),)
            ).fetchone()
            if dismissed is not None and int(dismissed["mtime_ns"]) == stat.st_mtime_ns:
                return "skipped"
            row = conn.execute("SELECT mtime_ns, size_bytes FROM items WHERE id = ?", (key,)).fetchone()
            if row and int(row["mtime_ns"]) == stat.st_mtime_ns and int(row["size_bytes"]) == stat.st_size:
                # Unchanged bytes; still fill in job metadata if we learned it later.
                if job and not conn.execute(
                    "SELECT job_id FROM items WHERE id = ? AND job_id != ''", (key,)
                ).fetchone():
                    self._write_row(conn, key, target, stat, job=job, hint_kind=hint_kind, hint_size=hint_size)
                    return "updated"
                return "skipped"

            action = "updated" if row else "added"
            self._write_row(conn, key, target, stat, job=job, hint_kind=hint_kind, hint_size=hint_size)
        if self.sidecar:
            self._write_sidecar(target, job)
        return action

    def _write_row(
        self,
        conn: sqlite3.Connection,
        key: str,
        target: Path,
        stat: os.stat_result,
        *,
        job: dict[str, Any] | None,
        hint_kind: str,
        hint_size: int,
    ) -> None:
        probe = probe_asset(str(target))
        kind = probe.get("kind") or hint_kind or "unknown"
        spec = {}
        argv: list[str] = []
        mode = seed = model = prompt = engine = ""
        elapsed: float | None = None
        job_id = ""
        if job:
            job_id = str(job.get("id") or "")
            argv = list(job.get("argv") or [])
            elapsed = job.get("durationS")
            engine = str(job.get("engineVersion") or "")
            spec = job.get("spec") or {}
            if isinstance(spec, dict):
                mode = str(spec.get("mode") or "")
                seed = _job_spec_section(job, "output").get("seed")
                model = str(_job_spec_section(job, "model").get("checkpoint") or "")
                prompt = str(_job_spec_section(job, "prompt").get("text") or "")
        existing = conn.execute("SELECT favorite, tags FROM items WHERE id = ?", (key,)).fetchone()
        conn.execute(
            """
            INSERT INTO items (id, path, kind, size_bytes, width, height, duration_s,
                               created_at, mtime_ns, mode, seed, model, prompt, job_id,
                               argv, spec_json, favorite, tags, engine, elapsed_s, indexed_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET
                kind=excluded.kind, size_bytes=excluded.size_bytes, width=excluded.width,
                height=excluded.height, duration_s=excluded.duration_s, mtime_ns=excluded.mtime_ns,
                mode=excluded.mode, seed=excluded.seed, model=excluded.model, prompt=excluded.prompt,
                job_id=excluded.job_id, argv=excluded.argv, engine=excluded.engine,
                spec_json=CASE WHEN excluded.spec_json != '{}' THEN excluded.spec_json
                               ELSE items.spec_json END,
                elapsed_s=excluded.elapsed_s, indexed_at=excluded.indexed_at
            """,
            (
                key,
                str(target.resolve()),
                kind,
                stat.st_size,
                probe.get("width"),
                probe.get("height"),
                probe.get("durationS"),
                _iso_from_epoch(stat.st_mtime),
                stat.st_mtime_ns,
                mode,
                seed,
                model,
                prompt,
                job_id,
                json.dumps(argv, ensure_ascii=False),
                json.dumps(spec, ensure_ascii=False) if spec else "{}",
                1 if (existing and existing["favorite"]) else 0,
                (existing["tags"] if existing else "") or "",
                engine,
                elapsed,
                now_iso(),
            ),
        )

    def _write_sidecar(self, target: Path, job: dict[str, Any] | None) -> None:
        sidecar = target.with_suffix(target.suffix + ".json")
        if sidecar.exists():
            return
        payload: dict[str, Any] = {
            "schema": 1,
            "path": str(target),
            "indexedAt": now_iso(),
        }
        if job:
            spec = job.get("spec")
            payload.update(
                {
                    "jobId": job.get("id"),
                    "mode": spec.get("mode") if isinstance(spec, dict) else "",
                    "seed": _job_spec_section(job, "output").get("seed"),
                    "argv": job.get("argv") or [],
                    "engine": job.get("engineVersion"),
                    "elapsedS": job.get("durationS"),
                }
            )
        try:
            sidecar.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            log.debug("sidecar write failed for %s", target, exc_info=True)

    def _drop_missing(self) -> int:
        removed = 0
        with self._lock, self._db() as conn:
            rows = conn.execute("SELECT id, path FROM items").fetchall()
            for row in rows:
                if Path(row["path"]).is_file():
                    continue
                conn.execute("DELETE FROM items WHERE id = ?", (row["id"],))
                removed += 1
        return removed

    # -- queries -------------------------------------------------------
    def list(
        self,
        *,
        query: str = "",
        kind: str = "",
        mode: str = "",
        favorite: bool | None = None,
        limit: int = 60,
        offset: int = 0,
        sort: str = "newest",
    ) -> dict[str, Any]:
        where: list[str] = []
        params: list[Any] = []
        if query.strip():
            like = f"%{query.strip()}%"
            where.append("(prompt LIKE ? OR path LIKE ? OR model LIKE ?)")
            params.extend([like, like, like])
        if kind.strip():
            where.append("kind = ?")
            params.append(kind.strip())
        if mode.strip():
            where.append("mode = ?")
            params.append(mode.strip())
        if favorite is not None:
            where.append("favorite = ?")
            params.append(1 if favorite else 0)
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        order = {
            "newest": "created_at DESC",
            "oldest": "created_at ASC",
            "largest": "size_bytes DESC",
            "name": "path ASC",
        }.get(sort, "created_at DESC")
        limit = max(1, min(int(limit or 60), 200))
        offset = max(0, int(offset or 0))

        with self._lock, self._db() as conn:
            total = conn.execute(f"SELECT COUNT(*) AS n FROM items {clause}", params).fetchone()["n"]
            rows = conn.execute(
                f"SELECT * FROM items {clause} ORDER BY {order} LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
            modes = [r["mode"] for r in conn.execute("SELECT DISTINCT mode FROM items WHERE mode != ''")]
        return {
            "items": [self._public(row) for row in rows],
            "total": int(total),
            "limit": limit,
            "offset": offset,
            "modes": sorted({m for m in modes if m}),
        }

    def get(self, key: str) -> dict[str, Any]:
        with self._lock, self._db() as conn:
            row = conn.execute("SELECT * FROM items WHERE id = ?", (key,)).fetchone()
        if row is None:
            raise KeyError(key)
        return self._public(row)

    def _public(self, row: sqlite3.Row) -> dict[str, Any]:
        path = row["path"]
        try:
            exists = Path(path).is_file()
        except OSError:
            exists = False
        return {
            "id": row["id"],
            "path": path,
            "name": Path(path).name,
            "kind": row["kind"],
            "sizeBytes": row["size_bytes"],
            "width": row["width"],
            "height": row["height"],
            "durationS": row["duration_s"],
            "createdAt": row["created_at"],
            "mode": row["mode"],
            "seed": row["seed"],
            "model": row["model"],
            "prompt": row["prompt"],
            "jobId": row["job_id"],
            "argv": json.loads(row["argv"] or "[]"),
            "favorite": bool(row["favorite"]),
            "tags": [t for t in (row["tags"] or "").split(",") if t],
            "engine": row["engine"],
            "elapsedS": row["elapsed_s"],
            "exists": exists,
        }

    def path_allowed(self, raw_path: str) -> bool:
        """True only for paths this library has indexed (or that are indexed later)."""
        try:
            resolved = str(Path(os.path.expandvars(os.path.expanduser(raw_path))).resolve())
        except OSError:
            return False
        with self._lock, self._db() as conn:
            row = conn.execute("SELECT 1 FROM items WHERE path = ?", (resolved,)).fetchone()
        return row is not None

    # -- mutations -----------------------------------------------------
    def update(self, key: str, *, favorite: bool | None = None, tags: list[str] | None = None) -> dict[str, Any]:
        sets: list[str] = []
        params: list[Any] = []
        if favorite is not None:
            sets.append("favorite = ?")
            params.append(1 if favorite else 0)
        if tags is not None:
            cleaned = ",".join(sorted({t.strip() for t in tags if t and t.strip()}))
            sets.append("tags = ?")
            params.append(cleaned)
        if not sets:
            return self.get(key)
        params.append(key)
        with self._lock, self._db() as conn:
            cur = conn.execute(f"UPDATE items SET {', '.join(sets)} WHERE id = ?", params)
            if cur.rowcount == 0:
                raise KeyError(key)
        return self.get(key)

    def delete(self, key: str, *, delete_file: bool = False) -> dict[str, Any]:
        with self._lock, self._db() as conn:
            row = conn.execute("SELECT path FROM items WHERE id = ?", (key,)).fetchone()
        if row is None:
            raise KeyError(key)
        path = Path(row["path"])
        removed = False
        if delete_file:
            try:
                if path.is_file():
                    path.unlink()
                    removed = True
                sidecar = path.with_suffix(path.suffix + ".json")
                sidecar.unlink(missing_ok=True)
            except OSError as exc:
                raise OSError(f"无法删除文件：{exc}") from exc
        with self._lock, self._db() as conn:
            conn.execute("DELETE FROM items WHERE id = ?", (key,))
            if delete_file:
                conn.execute("DELETE FROM dismissed WHERE path = ?", (str(path.resolve()),))
            else:
                # Remember the dismissal so the next scan does not resurrect it.
                mtime = 0
                try:
                    mtime = path.stat().st_mtime_ns
                except OSError:
                    pass
                conn.execute(
                    "INSERT OR REPLACE INTO dismissed (path, mtime_ns, dismissed_at) VALUES (?,?,?)",
                    (str(path.resolve()), mtime, now_iso()),
                )
        return {"ok": True, "id": key, "fileDeleted": removed}

    def spec_for(self, key: str, jobs: Iterable[dict[str, Any]] = ()) -> dict[str, Any] | None:
        """Recover the spec that produced this item, for 一键复现."""
        with self._lock, self._db() as conn:
            row = conn.execute("SELECT path, job_id, spec_json FROM items WHERE id = ?", (key,)).fetchone()
        if row is None:
            return None
        try:
            stored = json.loads(row["spec_json"] or "{}")
        except ValueError:
            stored = {}
        if isinstance(stored, dict) and stored:
            return stored
        job_id = row["job_id"] or ""
        if job_id:
            for job in jobs:
                if str(job.get("id")) == job_id and isinstance(job.get("spec"), dict):
                    return job["spec"]
        sidecar = Path(row["path"]).with_suffix(Path(row["path"]).suffix + ".json")
        try:
            data = json.loads(sidecar.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        spec = data.get("spec")
        return spec if isinstance(spec, dict) else None
