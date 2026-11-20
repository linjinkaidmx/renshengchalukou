"""持久化素材库（方案二：SQLite 运行时沉淀 + JSONL 导入/导出同步）。

设计目标：
1. 线上实时检索（live_cli / live_api / live_web）命中的真实帖子自动去重写入 SQLite；
2. 远程或新环境启动时，自动把 Git 中的静态基线（JSON / JSONL）幂等导入 SQLite；
3. 提供导出（SQLite -> 按 id 排序的 corpus_pool.jsonl）与导入（JSONL / JSON / _retrieve_*.json -> SQLite）能力，
   便于通过 Git 在本地与远程之间同步素材。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import subprocess
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from ..config import BACKEND_DIR, get_settings

_STORE_LOCK = threading.Lock()
_SCHEMA_READY_PATHS: set[str] = set()
_CACHED_AUTHOR_TAG: str | None = None


def resolve_author_tag() -> str:
    """获取当前开发者标识（用于生成个人专属 contrib_<author>.jsonl，避免多人冲突）。"""
    global _CACHED_AUTHOR_TAG
    env_tag = os.getenv("MATERIAL_AUTHOR", "").strip()
    if env_tag:
        return re.sub(r"[^A-Za-z0-9_-]+", "_", env_tag).strip("_") or "dev"
    if _CACHED_AUTHOR_TAG is not None:
        return _CACHED_AUTHOR_TAG
    raw_name = ""
    try:
        res = subprocess.run(
            ["git", "config", "user.name"],
            capture_output=True,
            text=True,
            timeout=2,
        )
        raw_name = (res.stdout or "").strip()
    except Exception:
        raw_name = ""
    if not raw_name:
        raw_name = os.getenv("USERNAME") or os.getenv("USER") or "dev"
    _CACHED_AUTHOR_TAG = re.sub(r"[^A-Za-z0-9_-]+", "_", raw_name).strip("_") or "dev"
    return _CACHED_AUTHOR_TAG


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _stable_id(raw: dict[str, Any]) -> str:
    cid = str(raw.get("id") or raw.get("content_id") or raw.get("ContentID") or "").strip()
    if cid:
        return cid
    url = str(raw.get("url") or raw.get("Url") or "").strip()
    title = str(raw.get("title") or raw.get("Title") or "").strip()
    author = str(raw.get("author") or raw.get("author_name") or raw.get("AuthorName") or "").strip()
    content = str(
        raw.get("content") or raw.get("content_text") or raw.get("ContentText") or raw.get("text") or ""
    ).strip()
    if not content:
        return ""
    key = url or f"{title}|{author}|{content[:300]}"
    return "rt_" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


def normalize_material(
    raw: dict[str, Any],
    *,
    source: str = "",
    query: str = "",
    default_theme: str = "",
) -> dict[str, Any] | None:
    """将各种来源的原始帖子字典规范化为统一存储结构。"""
    cid = _stable_id(raw)
    if not cid or cid.startswith("fallback-"):
        return None
    content = str(
        raw.get("content")
        or raw.get("content_text")
        or raw.get("ContentText")
        or raw.get("text")
        or ""
    ).replace("\r", "").strip()
    if len(content) < 80:
        return None
    return {
        "id": cid,
        "title": str(raw.get("title") or raw.get("Title") or "").replace(" - 知乎", "").strip(),
        "author": str(raw.get("author") or raw.get("author_name") or raw.get("AuthorName") or "").strip(),
        "url": str(raw.get("url") or raw.get("Url") or "").strip(),
        "content": content,
        "vote": int(raw.get("vote") or raw.get("vote_up_count") or raw.get("VoteCount") or 0),
        "comment": int(raw.get("comment") or raw.get("comment_count") or 0),
        "theme": str(raw.get("theme") or raw.get("category") or default_theme or "").strip(),
        "source": str(source or raw.get("source") or raw.get("retrieval_source") or "").strip(),
        "query": str(query or raw.get("query") or "").strip(),
    }


def _extract_raw_records(payload: Any) -> tuple[list[dict[str, Any]], str]:
    """兼容扁平数组、{items/stories/data/posts}、以及 retrieve.py 的 {storylines: {...}} 结构。"""
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)], ""
    if not isinstance(payload, dict):
        return [], ""

    default_theme = str(payload.get("theme") or "").strip()
    storylines = payload.get("storylines")
    if isinstance(storylines, dict):
        items: list[dict[str, Any]] = []
        for label, posts in storylines.items():
            if not isinstance(posts, list):
                continue
            for post in posts:
                if isinstance(post, dict):
                    copied = dict(post)
                    if label and not copied.get("storyline"):
                        copied["storyline"] = label
                    items.append(copied)
        return items, default_theme

    for key in ("items", "stories", "data", "posts"):
        val = payload.get(key)
        if isinstance(val, list):
            return [x for x in val if isinstance(x, dict)], default_theme
    return [], default_theme


class MaterialStore:
    """基于 SQLite 的本地素材持久化仓库，支持 JSONL 导入/导出。"""

    def __init__(
        self,
        db_path: Path | str | None = None,
        jsonl_path: Path | str | None = None,
    ) -> None:
        settings = get_settings()
        self.db_path = Path(db_path) if db_path else settings.material_db_path
        self.jsonl_path = Path(jsonl_path) if jsonl_path else settings.material_jsonl_path

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        key = str(self.db_path.resolve())
        if key not in _SCHEMA_READY_PATHS:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS materials (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL DEFAULT '',
                    author TEXT NOT NULL DEFAULT '',
                    url TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    vote INTEGER NOT NULL DEFAULT 0,
                    comment INTEGER NOT NULL DEFAULT 0,
                    theme TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT '',
                    query TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_materials_theme ON materials(theme)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_materials_vote ON materials(vote DESC)")
            conn.commit()
            _SCHEMA_READY_PATHS.add(key)
        return conn

    def upsert_many(
        self,
        items: Iterable[dict[str, Any]],
        *,
        source: str = "",
        query: str = "",
        default_theme: str = "",
    ) -> int:
        """批量写入或更新帖子，返回本次实际新增或更新的条数。"""
        normalized: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for raw in items:
            if not isinstance(raw, dict):
                continue
            item = normalize_material(
                raw, source=source, query=query, default_theme=default_theme
            )
            if item and item["id"] not in seen_ids:
                seen_ids.add(item["id"])
                normalized.append(item)
        if not normalized:
            return 0

        now = _utc_now_iso()
        with _STORE_LOCK:
            conn = self._connect()
            try:
                before = conn.total_changes
                conn.executemany(
                    """
                    INSERT INTO materials (
                        id, title, author, url, content, vote, comment,
                        theme, source, query, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        title = CASE WHEN length(excluded.title) > length(materials.title) THEN excluded.title ELSE materials.title END,
                        author = CASE WHEN materials.author = '' THEN excluded.author ELSE materials.author END,
                        url = CASE WHEN materials.url = '' THEN excluded.url ELSE materials.url END,
                        content = CASE WHEN length(excluded.content) > length(materials.content) THEN excluded.content ELSE materials.content END,
                        vote = MAX(materials.vote, excluded.vote),
                        comment = MAX(materials.comment, excluded.comment),
                        theme = CASE WHEN materials.theme = '' THEN excluded.theme ELSE materials.theme END,
                        source = CASE WHEN materials.source = '' THEN excluded.source ELSE materials.source END,
                        query = CASE WHEN materials.query = '' THEN excluded.query ELSE materials.query END,
                        updated_at = excluded.updated_at
                    """,
                    [
                        (
                            it["id"],
                            it["title"],
                            it["author"],
                            it["url"],
                            it["content"],
                            it["vote"],
                            it["comment"],
                            it["theme"],
                            it["source"],
                            it["query"],
                            now,
                            now,
                        )
                        for it in normalized
                    ],
                )
                conn.commit()
                return conn.total_changes - before
            finally:
                conn.close()

    def persist_live_batch(
        self,
        items: Iterable[dict[str, Any]],
        *,
        source: str = "",
        query: str = "",
        default_theme: str = "",
        author_tag: str = "",
    ) -> int:
        """写入 SQLite 并将真正新增的帖子自动追加到个人专属 contrib_<author>.jsonl。"""
        normalized: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for raw in items:
            if not isinstance(raw, dict):
                continue
            item = normalize_material(
                raw, source=source, query=query, default_theme=default_theme
            )
            if item and item["id"] not in seen_ids:
                seen_ids.add(item["id"])
                normalized.append(item)
        if not normalized:
            return 0

        with _STORE_LOCK:
            conn = self._connect()
            try:
                placeholders = ",".join("?" for _ in normalized)
                existing_rows = conn.execute(
                    f"SELECT id FROM materials WHERE id IN ({placeholders})",
                    [it["id"] for it in normalized],
                ).fetchall()
                existing_ids = {r[0] for r in existing_rows}
            finally:
                conn.close()

        written = self.upsert_many(
            normalized, source=source, query=query, default_theme=default_theme
        )
        new_items = [it for it in normalized if it["id"] not in existing_ids]
        if new_items:
            tag = (
                re.sub(r"[^A-Za-z0-9_-]+", "_", author_tag.strip()).strip("_")
                if author_tag.strip()
                else resolve_author_tag()
            ) or "dev"
            contrib_file = self.jsonl_path.parent / f"contrib_{tag}.jsonl"
            contrib_file.parent.mkdir(parents=True, exist_ok=True)
            already_in_file: set[str] = set()
            if contrib_file.is_file():
                for line in contrib_file.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                        if isinstance(obj, dict) and obj.get("id"):
                            already_in_file.add(str(obj["id"]))
                    except json.JSONDecodeError:
                        continue
            to_append = [it for it in new_items if it["id"] not in already_in_file]
            if to_append:
                with _STORE_LOCK:
                    with contrib_file.open("a", encoding="utf-8", newline="\n") as fh:
                        for row in to_append:
                            fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
        return written

    def list_all(self) -> list[dict[str, Any]]:
        """返回与 search_agent.load_local_corpus() 兼容的字典列表。"""
        if not self.db_path.exists():
            return []
        with _STORE_LOCK:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT id, title, author, url, content, vote, comment, theme, source, query
                    FROM materials
                    ORDER BY vote DESC, updated_at DESC
                    """
                ).fetchall()
            finally:
                conn.close()
        return [dict(row) for row in rows]

    def import_file(self, file_path: Path | str, *, source: str = "") -> int:
        """从 .jsonl 或 .json 文件增量导入到 SQLite。"""
        path = Path(file_path)
        if not path.is_file():
            return 0

        if path.suffix.lower() == ".jsonl":
            records: list[dict[str, Any]] = []
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(obj, dict):
                    records.append(obj)
            return self.upsert_many(records, source=source or "jsonl_import")

        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return 0
        records, default_theme = _extract_raw_records(payload)
        return self.upsert_many(
            records,
            source=source or "json_import",
            default_theme=default_theme,
        )

    def bootstrap_from_files(self, files: Iterable[Path]) -> int:
        """将静态文件（JSON / JSONL）幂等导入 SQLite（跳过 _ 开头文件，除非显式传入）。"""
        total = 0
        for file in files:
            if not file.is_file() or file.name.startswith("_"):
                continue
            total += self.import_file(file, source="bootstrap")
        return total

    def export_jsonl(self, out_path: Path | str | None = None) -> tuple[Path, int]:
        """按 id 升序导出为 Git 友好的 JSONL 文本文件（每行一条规范化 JSON）。"""
        target = Path(out_path) if out_path else self.jsonl_path
        target.parent.mkdir(parents=True, exist_ok=True)
        with _STORE_LOCK:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT id, title, author, url, content, vote, comment, theme, source, query
                    FROM materials
                    ORDER BY id ASC
                    """
                ).fetchall()
            finally:
                conn.close()

        lines = [
            json.dumps(dict(row), ensure_ascii=False, sort_keys=True)
            for row in rows
        ]
        target.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
        return target, len(lines)

    def export_incremental_jsonl(
        self,
        existing_ids: set[str],
        *,
        out_dir: Path | str | None = None,
        author_tag: str = "dev",
    ) -> tuple[Path | None, int]:
        """仅导出 SQLite 中尚未存在于仓库静态文件（existing_ids）的新增帖子到独立分片文件。"""
        if not self.db_path.exists():
            return None, 0
        with _STORE_LOCK:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT id, title, author, url, content, vote, comment, theme, source, query
                    FROM materials
                    ORDER BY id ASC
                    """
                ).fetchall()
            finally:
                conn.close()

        new_rows = [dict(row) for row in rows if row["id"] not in existing_ids]
        if not new_rows:
            return None, 0

        safe_tag = re.sub(r"[^A-Za-z0-9_-]+", "_", author_tag.strip()).strip("_") or "dev"
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        target_dir = Path(out_dir) if out_dir else self.jsonl_path.parent
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / f"contrib_{safe_tag}_{stamp}.jsonl"
        lines = [json.dumps(row, ensure_ascii=False, sort_keys=True) for row in new_rows]
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return target, len(lines)

    def compact_jsonl(
        self,
        *,
        material_dir: Path | str | None = None,
        out_path: Path | str | None = None,
        remove_contribs: bool = True,
    ) -> tuple[Path, int, int]:
        """将目录下的 contrib_*.jsonl 与现有主库合并去重到 corpus_pool.jsonl，并清理已归档分片。"""
        src_dir = Path(material_dir) if material_dir else self.jsonl_path.parent
        target = Path(out_path) if out_path else self.jsonl_path
        contrib_files = sorted(src_dir.glob("contrib_*.jsonl")) if src_dir.is_dir() else []

        if target.is_file():
            self.import_file(target, source="compact_base")
        for f in contrib_files:
            self.import_file(f, source="compact_contrib")

        out_file, total = self.export_jsonl(target)
        removed = 0
        if remove_contribs:
            for f in contrib_files:
                try:
                    f.unlink()
                    removed += 1
                except OSError:
                    pass
        return out_file, total, removed

    def stats(self) -> dict[str, Any]:
        """返回当前素材库统计信息。"""
        if not self.db_path.exists():
            return {"total": 0, "db_path": str(self.db_path), "by_source": {}, "by_theme": {}}
        with _STORE_LOCK:
            conn = self._connect()
            try:
                total = conn.execute("SELECT COUNT(*) FROM materials").fetchone()[0]
                by_source = {
                    (r[0] or "unknown"): r[1]
                    for r in conn.execute("SELECT source, COUNT(*) FROM materials GROUP BY source").fetchall()
                }
                by_theme = {
                    (r[0] or "untagged"): r[1]
                    for r in conn.execute("SELECT theme, COUNT(*) FROM materials GROUP BY theme").fetchall()
                }
            finally:
                conn.close()
        return {
            "total": total,
            "db_path": str(self.db_path),
            "jsonl_path": str(self.jsonl_path),
            "by_source": by_source,
            "by_theme": by_theme,
        }


def default_store() -> MaterialStore:
    return MaterialStore()


def resolve_default_db_path() -> Path:
    env_val = os.getenv("MATERIAL_DB_PATH", "").strip()
    if env_val:
        return Path(env_val)
    return BACKEND_DIR / "data" / "materials.db"
