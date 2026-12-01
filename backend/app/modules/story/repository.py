"""v2 对局持久化仓储（SQLite WAL + 有界 LRU 热缓存 + 乐观版本护栏）。

设计目标：
1. 将 StoryRun 完整序列化为 JSON 存入 SQLite，进程重启后可通过 get / list_runs 恢复。
2. 维护带上限的 OrderedDict 热缓存，同时通过 is_pinned 保护存在活跃后台预生成任务的对局不被淘汰。
3. 在同一锁内推进乐观版本号并执行序列化与落库，防止并发预生成或旧快照覆盖新进度。
4. 提供 save_async 避免同步 SQLite 写盘阻塞事件循环，并保留 dict 兼容接口。
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
import logging
import sqlite3
import threading
from pathlib import Path
from typing import Any, Callable, Iterable

from app.core.config import get_settings
from app.modules.story.models import StoryRun
from app.modules.auth.service import Actor
from app.modules.story.schemas import backfill_title

logger = logging.getLogger("app.core.run_store")


class StoryRunStore:
    """v2 故事局 SQLite 持久化仓储。"""

    def __init__(
        self,
        db_path: Path | str | None = None,
        *,
        max_cache_size: int = 128,
        is_pinned: Callable[[str], bool] | None = None,
    ) -> None:
        self._explicit_path = Path(db_path) if db_path is not None else None
        self._lock = threading.Lock()
        self._cache: OrderedDict[str, StoryRun] = OrderedDict()
        self._ready_paths: set[str] = set()
        self.max_cache_size = max(1, int(max_cache_size))
        self._is_pinned = is_pinned

    def set_pin_checker(self, is_pinned: Callable[[str], bool] | None) -> None:
        with self._lock:
            self._is_pinned = is_pinned

    @property
    def db_path(self) -> Path:
        if self._explicit_path is not None:
            return self._explicit_path
        return get_settings().story_runs_db_path

    def _connect(self) -> sqlite3.Connection:
        path = self.db_path
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA temp_store=MEMORY;")
        key = str(path.resolve())
        if key not in self._ready_paths:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS story_runs (
                    run_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    entry_mode TEXT NOT NULL,
                    user_id TEXT,
                    anon_token TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    version INTEGER NOT NULL DEFAULT 0,
                    payload_json TEXT NOT NULL
                )
                """
            )
            cols = {
                str(row["name"])
                for row in conn.execute("PRAGMA table_info(story_runs)").fetchall()
            }
            if "version" not in cols:
                conn.execute(
                    "ALTER TABLE story_runs ADD COLUMN version INTEGER NOT NULL DEFAULT 0"
                )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_story_runs_updated ON story_runs(updated_at DESC)"
            )
            conn.execute(
                """CREATE TABLE IF NOT EXISTS v2_minigame_plays (
                    session_id TEXT PRIMARY KEY,
                    user_id TEXT, anon_token TEXT, game_type TEXT NOT NULL,
                    played_at TEXT NOT NULL, passed INTEGER, score INTEGER
                )"""
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_v2_plays_owner ON v2_minigame_plays(user_id, anon_token, game_type)"
            )
            conn.commit()
            self._ready_paths.add(key)
        return conn

    def _evict_if_needed_locked(self) -> None:
        """在持锁条件下按 LRU 淘汰非活跃缓存，绝不驱逐正在后台预生成中的对局。"""
        while len(self._cache) > self.max_cache_size:
            evict_key: str | None = None
            for rid in self._cache.keys():
                if self._is_pinned is not None and self._is_pinned(rid):
                    continue
                evict_key = rid
                break
            if evict_key is None:
                break
            self._cache.pop(evict_key, None)

    def _put_cache_locked(self, run: StoryRun) -> None:
        self._cache[run.run_id] = run
        self._cache.move_to_end(run.run_id)
        self._evict_if_needed_locked()

    def save(self, run: StoryRun) -> StoryRun:
        """在锁内推进版本号、序列化并写入 SQLite（拒绝旧版本覆盖新版本）。"""
        with self._lock:
            backfill_title(run)
            next_version = int(run.version or 0) + 1
            candidate = run.model_copy(update={"version": next_version})
            payload_json = candidate.model_dump_json()

            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO story_runs (
                        run_id, status, entry_mode, user_id, anon_token,
                        created_at, updated_at, version, payload_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(run_id) DO UPDATE SET
                        status = excluded.status,
                        entry_mode = excluded.entry_mode,
                        user_id = excluded.user_id,
                        anon_token = excluded.anon_token,
                        updated_at = excluded.updated_at,
                        version = excluded.version,
                        payload_json = excluded.payload_json
                    WHERE excluded.version > story_runs.version
                    """,
                    (
                        candidate.run_id,
                        candidate.status,
                        candidate.entry_mode,
                        candidate.user_id,
                        candidate.anon_token,
                        candidate.created_at.isoformat(),
                        candidate.updated_at.isoformat(),
                        next_version,
                        payload_json,
                    ),
                )
                conn.commit()
                if cur.rowcount == 0:
                    row = conn.execute(
                        "SELECT version, payload_json FROM story_runs WHERE run_id = ?",
                        (run.run_id,),
                    ).fetchone()
                    if row is not None:
                        latest = StoryRun.model_validate_json(row["payload_json"])
                        latest.version = max(latest.version, int(row["version"] or 0))
                        self._put_cache_locked(latest)
                        logger.warning(
                            "拒绝旧版本快照覆盖对局 %s: incoming=%d -> next=%d, db=%d",
                            run.run_id,
                            run.version,
                            next_version,
                            latest.version,
                        )
                        return latest
            finally:
                conn.close()

            run.version = next_version
            self._put_cache_locked(run)
        return run

    async def save_async(self, run: StoryRun) -> StoryRun:
        """异步保存包装，避免同步 SQLite I/O 阻塞事件循环。"""
        return await asyncio.to_thread(self.save, run)

    def _backfill_title_locked(self, run: StoryRun) -> None:
        # Only patch title in a matching persisted snapshot; do not touch progress,
        # timestamps, version or active generation drafts. The save path also
        # normalizes old placeholders so a later stale snapshot cannot undo this.
        old = run.title
        if not backfill_title(run):
            return
        conn = self._connect()
        try:
            conn.execute(
                "UPDATE story_runs SET payload_json=json_set(payload_json, '$.title', ?) "
                "WHERE run_id=? AND version=? AND COALESCE(json_extract(payload_json, '$.title'), '')=?",
                (run.title, run.run_id, run.version, old),
            )
            conn.commit()
        finally:
            conn.close()

    def get(self, run_id: str, default: Any = None) -> StoryRun | Any:
        """优先从热缓存读取；未命中时从 SQLite 恢复并放入热缓存。"""
        with self._lock:
            cached = self._cache.get(run_id)
            if cached is not None:
                self._cache.move_to_end(run_id)
                self._backfill_title_locked(cached)
                return cached
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT version, payload_json FROM story_runs WHERE run_id = ?",
                    (run_id,),
                ).fetchone()
            finally:
                conn.close()
            if row is None:
                return default
            run = StoryRun.model_validate_json(row["payload_json"])
            run.version = max(int(run.version or 0), int(row["version"] or 0))
            self._backfill_title_locked(run)
            self._put_cache_locked(run)
            return run

    def list_runs(self, limit: int = 100) -> list[StoryRun]:
        """按更新时间倒序返回对局列表（优先复用热缓存中的最新实例）。"""
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT run_id, version, payload_json FROM story_runs ORDER BY updated_at DESC LIMIT ?",
                    (max(1, limit),),
                ).fetchall()
            finally:
                conn.close()

            runs: list[StoryRun] = []
            for row in rows:
                rid = str(row["run_id"])
                cached = self._cache.get(rid)
                if cached is not None:
                    self._cache.move_to_end(rid)
                    runs.append(cached)
                else:
                    run = StoryRun.model_validate_json(row["payload_json"])
                    run.version = max(int(run.version or 0), int(row["version"] or 0))
                    self._put_cache_locked(run)
                    runs.append(run)
            runs.sort(key=lambda r: r.updated_at, reverse=True)
            return runs

    def list_owned_runs(
        self, *, user_id: str | None = None, anon_token: str | None = None, limit: int = 100
    ) -> list[StoryRun]:
        """Filter by owner in SQLite before applying LIMIT (never list everyone)."""
        if not user_id and not anon_token:
            return []
        where = "user_id = ?" if user_id else "user_id IS NULL AND anon_token = ?"
        owner = user_id or anon_token
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    f"SELECT run_id, version, payload_json FROM story_runs "
                    f"WHERE run_id IN ("
                    f"  SELECT run_id FROM story_runs WHERE {where} "
                    f"  ORDER BY COALESCE(json_extract(payload_json, '$.last_played_at'), updated_at) DESC LIMIT ?"
                    f")",
                    (owner, max(1, limit)),
                ).fetchall()
            finally:
                conn.close()
            runs = []
            for row in rows:
                run = self._cache.get(row["run_id"])
                # A cached object can have changed between a background mutation
                # and its next persisted snapshot; never expose a different owner.
                if run is None or (user_id and run.user_id != user_id) or (
                    not user_id and (run.user_id is not None or run.anon_token != anon_token)
                ):
                    run = StoryRun.model_validate_json(row["payload_json"])
                    run.version = max(run.version, int(row["version"] or 0))
                self._backfill_title_locked(run)
                self._put_cache_locked(run)
                runs.append(run)
            return sorted(runs, key=lambda item: item.last_played_at or item.updated_at, reverse=True)

    def claim_anon_runs(self, anon_token: str, user_id: str) -> int:
        """Transfer only matching guest runs to the newly authenticated user."""
        if not anon_token or not user_id:
            return 0
        with self._lock:
            conn = self._connect()
            claimed = 0
            try:
                with conn:
                    conn.execute(
                        "UPDATE v2_minigame_plays SET user_id=?, anon_token=NULL "
                        "WHERE user_id IS NULL AND anon_token=?", (user_id, anon_token),
                    )
                    rows = conn.execute(
                        "SELECT run_id, version, payload_json FROM story_runs "
                        "WHERE anon_token = ? AND user_id IS NULL",
                        (anon_token,),
                    ).fetchall()
                    for row in rows:
                        run = StoryRun.model_validate_json(row["payload_json"])
                        run.user_id = user_id
                        run.anon_token = None
                        run.version = int(row["version"]) + 1
                        updated = conn.execute(
                            "UPDATE story_runs SET user_id=?, anon_token=NULL, version=?, "
                            "payload_json=? WHERE run_id=? AND version=? AND user_id IS NULL "
                            "AND anon_token=?",
                            (user_id, run.version, run.model_dump_json(), run.run_id,
                             int(row["version"]), anon_token),
                        )
                        if updated.rowcount:
                            cached = self._cache.get(run.run_id)
                            if cached is not None:
                                cached.user_id = user_id
                                cached.anon_token = None
                                cached.version = run.version
                                run = cached
                            self._put_cache_locked(run)
                            claimed += 1
            finally:
                conn.close()
            return claimed

    def start_preview_play(self, session_id: str, game_type: str, at: str, actor: Actor) -> None:
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        "INSERT INTO v2_minigame_plays(session_id, user_id, anon_token, game_type, played_at) "
                        "VALUES (?, ?, ?, ?, ?)", (session_id, actor.user_id, actor.anon_token, game_type, at),
                    )
            finally:
                conn.close()

    def finish_preview_play(self, session_id: str, at: str, passed: bool, score: int | None, actor: Actor) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    updated = conn.execute(
                        "UPDATE v2_minigame_plays SET played_at=?, passed=?, score=? "
                        "WHERE session_id=? AND user_id IS ? AND anon_token IS ? AND passed IS NULL",
                        (at, passed, score, session_id, actor.user_id, actor.anon_token),
                    )
                    return updated.rowcount == 1
            finally:
                conn.close()

    def minigame_records(self, actor: Actor) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT game_type, COUNT(*) AS play_count, COALESCE(SUM(passed), 0) AS pass_count, "
                    "MAX(score) AS best_score, MAX(played_at) AS last_played_at FROM v2_minigame_plays "
                    "WHERE user_id IS ? AND anon_token IS ? GROUP BY game_type ORDER BY last_played_at DESC",
                    (actor.user_id, actor.anon_token),
                ).fetchall()
                return [dict(row) for row in rows]
            finally:
                conn.close()

    def delete(self, run_id: str) -> bool:
        with self._lock:
            self._cache.pop(run_id, None)
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM story_runs WHERE run_id = ?", (run_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def clear(self) -> None:
        """清空热缓存与持久化表（主要用于单测隔离）。"""
        with self._lock:
            self._cache.clear()
            conn = self._connect()
            try:
                conn.execute("DELETE FROM story_runs")
                conn.commit()
            finally:
                conn.close()

    def count(self) -> int:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT COUNT(*) AS cnt FROM story_runs").fetchone()
                return int(row["cnt"]) if row else 0
            finally:
                conn.close()

    # ---- dict 兼容接口 ----

    def __getitem__(self, run_id: str) -> StoryRun:
        run = self.get(run_id)
        if run is None:
            raise KeyError(run_id)
        return run

    def __setitem__(self, run_id: str, run: StoryRun) -> None:
        if run.run_id != run_id:
            run.run_id = run_id
        self.save(run)

    def __delitem__(self, run_id: str) -> None:
        if not self.delete(run_id):
            raise KeyError(run_id)

    def __contains__(self, run_id: object) -> bool:
        if not isinstance(run_id, str):
            return False
        return self.get(run_id) is not None

    def __len__(self) -> int:
        return self.count()

    def values(self) -> Iterable[StoryRun]:
        return self.list_runs()
