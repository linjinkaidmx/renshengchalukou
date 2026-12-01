"""岔路口社区广场 SQLite 持久化仓储。

与 StoryRunStore / IdentityStore 共用 `get_settings().story_runs_db_path`，
维护已分享故事广场条目（community_posts）及去重共鸣点赞记录（community_likes）。
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.modules.auth.service import Actor
from app.modules.story.models import utc_now

VALID_POSTER_STYLES = frozenset({"xuan", "cinema", "brutalist", "hearthstone"})


def _actor_key(actor: Actor) -> str:
    if actor.user_id:
        return f"u:{actor.user_id}"
    return f"a:{actor.anon_token or 'guest'}"


def _is_owner(row: sqlite3.Row, actor: Actor | None) -> bool:
    if actor is None:
        return False
    row_uid = row["author_user_id"]
    if actor.user_id:
        return row_uid == actor.user_id
    return row_uid is None and bool(actor.anon_token) and row["author_anon_token"] == actor.anon_token


def _parse_trail(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            return [str(item) for item in data if str(item).strip()]
    except Exception:  # noqa: BLE001
        pass
    return []


def _row_to_post(
    row: sqlite3.Row,
    *,
    actor: Actor | None = None,
    liked_ids: set[str] | None = None,
) -> dict[str, Any]:
    post_id = str(row["post_id"])
    return {
        "post_id": post_id,
        "run_id": str(row["run_id"]),
        "author_user_id": row["author_user_id"],
        "author_nickname": str(row["author_nickname"]),
        "title": str(row["title"]),
        "genre": str(row["genre"]),
        "genre_label": str(row["genre_label"]),
        "tone": str(row["tone"] or ""),
        "theme": str(row["theme"] or ""),
        "cover_url": str(row["cover_url"] or ""),
        "quote": str(row["quote"]),
        "user_note": str(row["user_note"] or ""),
        "choice_trail": _parse_trail(row["choice_trail_json"]),
        "ending_excerpt": str(row["ending_excerpt"] or ""),
        "stage_count": int(row["stage_count"] or 1),
        "poster_style": str(row["poster_style"] or "xuan"),
        "likes_count": int(row["likes_count"] or 0),
        "replays_count": int(row["replays_count"] or 0),
        "status": str(row["status"] or "published"),
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
        "liked_by_me": post_id in liked_ids if liked_ids is not None else False,
        "is_mine": _is_owner(row, actor),
    }


class CommunityStore:
    """社区广场 SQLite 持久化仓储。"""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self._explicit_path = Path(db_path) if db_path is not None else None
        self._lock = threading.Lock()
        self._ready_paths: set[str] = set()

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
                CREATE TABLE IF NOT EXISTS community_posts (
                    post_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL UNIQUE,
                    author_user_id TEXT,
                    author_anon_token TEXT,
                    author_nickname TEXT NOT NULL,
                    title TEXT NOT NULL,
                    genre TEXT NOT NULL,
                    genre_label TEXT NOT NULL,
                    tone TEXT NOT NULL DEFAULT '',
                    theme TEXT NOT NULL DEFAULT '',
                    cover_url TEXT NOT NULL DEFAULT '',
                    quote TEXT NOT NULL,
                    user_note TEXT NOT NULL DEFAULT '',
                    choice_trail_json TEXT NOT NULL DEFAULT '[]',
                    ending_excerpt TEXT NOT NULL DEFAULT '',
                    stage_count INTEGER NOT NULL DEFAULT 1,
                    poster_style TEXT NOT NULL DEFAULT 'xuan',
                    likes_count INTEGER NOT NULL DEFAULT 0,
                    replays_count INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'published',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_community_posts_status_created "
                "ON community_posts(status, created_at DESC)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_community_posts_status_genre_created "
                "ON community_posts(status, genre, created_at DESC)"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS community_likes (
                    post_id TEXT NOT NULL,
                    actor_key TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (post_id, actor_key)
                )
                """
            )
            conn.commit()
            self._ready_paths.add(key)
        return conn

    def _liked_set(self, conn: sqlite3.Connection, actor: Actor | None, post_ids: list[str]) -> set[str]:
        if actor is None or not post_ids:
            return set()
        key = _actor_key(actor)
        placeholders = ",".join("?" for _ in post_ids)
        rows = conn.execute(
            f"SELECT post_id FROM community_likes WHERE actor_key = ? AND post_id IN ({placeholders})",
            [key, *post_ids],
        ).fetchall()
        return {str(r["post_id"]) for r in rows}

    def ensure_share_link(
        self,
        *,
        run_id: str,
        actor: Actor,
        author_nickname: str,
        title: str,
        genre: str,
        genre_label: str,
        tone: str,
        theme: str,
        cover_url: str,
        quote: str,
        choice_trail: list[str],
        ending_excerpt: str,
        stage_count: int,
        poster_style: str = "xuan",
    ) -> dict[str, Any]:
        """确保已完结故事拥有可用于扫码/链接直达的专属分享 ID。

        若已公开发布到社区广场（published），原样保留已发布内容；否则创建或刷新 unlisted 私密分享记录，
        不出现在社区广场列表中，但扫码可阅读完整故事。
        """
        now_iso = utc_now().isoformat()
        clean_style = poster_style if poster_style in VALID_POSTER_STYLES else "xuan"
        trail_json = json.dumps(list(choice_trail), ensure_ascii=False)
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute(
                    "SELECT * FROM community_posts WHERE run_id = ?",
                    (run_id,),
                ).fetchone()
                if existing is not None and str(existing["status"]) == "published":
                    post_id = str(existing["post_id"])
                    liked = self._liked_set(conn, actor, [post_id])
                    return _row_to_post(existing, actor=actor, liked_ids=liked)

                if existing is not None:
                    post_id = str(existing["post_id"])
                    keep_nick = str(existing["author_nickname"] or "").strip() or author_nickname
                    keep_style = str(existing["poster_style"] or "").strip() or clean_style
                    conn.execute(
                        """
                        UPDATE community_posts
                        SET author_user_id = COALESCE(?, author_user_id),
                            author_anon_token = COALESCE(?, author_anon_token),
                            author_nickname = ?,
                            title = ?,
                            genre = ?,
                            genre_label = ?,
                            tone = ?,
                            theme = ?,
                            cover_url = ?,
                            quote = ?,
                            choice_trail_json = ?,
                            ending_excerpt = ?,
                            stage_count = ?,
                            poster_style = ?,
                            status = 'unlisted',
                            updated_at = ?
                        WHERE post_id = ?
                        """,
                        (
                            actor.user_id,
                            actor.anon_token,
                            keep_nick,
                            title,
                            genre,
                            genre_label,
                            tone,
                            theme,
                            cover_url,
                            quote,
                            trail_json,
                            ending_excerpt,
                            max(1, int(stage_count)),
                            keep_style if keep_style in VALID_POSTER_STYLES else clean_style,
                            now_iso,
                            post_id,
                        ),
                    )
                else:
                    post_id = uuid.uuid4().hex[:12]
                    conn.execute(
                        """
                        INSERT INTO community_posts (
                            post_id, run_id, author_user_id, author_anon_token, author_nickname,
                            title, genre, genre_label, tone, theme, cover_url,
                            quote, user_note, choice_trail_json, ending_excerpt,
                            stage_count, poster_style, likes_count, replays_count,
                            status, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?, 0, 0, 'unlisted', ?, ?)
                        """,
                        (
                            post_id,
                            run_id,
                            actor.user_id,
                            actor.anon_token,
                            author_nickname,
                            title,
                            genre,
                            genre_label,
                            tone,
                            theme,
                            cover_url,
                            quote,
                            trail_json,
                            ending_excerpt,
                            max(1, int(stage_count)),
                            clean_style,
                            now_iso,
                            now_iso,
                        ),
                    )
                conn.commit()
                row = conn.execute(
                    "SELECT * FROM community_posts WHERE post_id = ?",
                    (post_id,),
                ).fetchone()
                assert row is not None
                liked = self._liked_set(conn, actor, [post_id])
                return _row_to_post(row, actor=actor, liked_ids=liked)
            finally:
                conn.close()

    def publish_post(
        self,
        *,
        run_id: str,
        actor: Actor,
        author_nickname: str,
        title: str,
        genre: str,
        genre_label: str,
        tone: str,
        theme: str,
        cover_url: str,
        quote: str,
        user_note: str,
        choice_trail: list[str],
        ending_excerpt: str,
        stage_count: int,
        poster_style: str,
    ) -> dict[str, Any]:
        """发布或更新一局通关故事到社区广场（同一 run_id 幂等覆盖）。"""
        now_iso = utc_now().isoformat()
        clean_style = poster_style if poster_style in VALID_POSTER_STYLES else "xuan"
        trail_json = json.dumps(list(choice_trail), ensure_ascii=False)
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute(
                    "SELECT post_id FROM community_posts WHERE run_id = ?",
                    (run_id,),
                ).fetchone()
                if existing:
                    post_id = str(existing["post_id"])
                    conn.execute(
                        """
                        UPDATE community_posts
                        SET author_user_id = COALESCE(?, author_user_id),
                            author_anon_token = COALESCE(?, author_anon_token),
                            author_nickname = ?,
                            title = ?,
                            genre = ?,
                            genre_label = ?,
                            tone = ?,
                            theme = ?,
                            cover_url = ?,
                            quote = ?,
                            user_note = ?,
                            choice_trail_json = ?,
                            ending_excerpt = ?,
                            stage_count = ?,
                            poster_style = ?,
                            status = 'published',
                            updated_at = ?
                        WHERE post_id = ?
                        """,
                        (
                            actor.user_id,
                            actor.anon_token,
                            author_nickname,
                            title,
                            genre,
                            genre_label,
                            tone,
                            theme,
                            cover_url,
                            quote,
                            user_note,
                            trail_json,
                            ending_excerpt,
                            max(1, int(stage_count)),
                            clean_style,
                            now_iso,
                            post_id,
                        ),
                    )
                else:
                    post_id = uuid.uuid4().hex[:12]
                    conn.execute(
                        """
                        INSERT INTO community_posts (
                            post_id, run_id, author_user_id, author_anon_token, author_nickname,
                            title, genre, genre_label, tone, theme, cover_url,
                            quote, user_note, choice_trail_json, ending_excerpt,
                            stage_count, poster_style, likes_count, replays_count,
                            status, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 'published', ?, ?)
                        """,
                        (
                            post_id,
                            run_id,
                            actor.user_id,
                            actor.anon_token,
                            author_nickname,
                            title,
                            genre,
                            genre_label,
                            tone,
                            theme,
                            cover_url,
                            quote,
                            user_note,
                            trail_json,
                            ending_excerpt,
                            max(1, int(stage_count)),
                            clean_style,
                            now_iso,
                            now_iso,
                        ),
                    )
                conn.commit()
                row = conn.execute(
                    "SELECT * FROM community_posts WHERE post_id = ?",
                    (post_id,),
                ).fetchone()
                assert row is not None
                liked = self._liked_set(conn, actor, [post_id])
                return _row_to_post(row, actor=actor, liked_ids=liked)
            finally:
                conn.close()

    def get_post(self, post_id: str, actor: Actor | None = None) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM community_posts WHERE post_id = ? AND status IN ('published', 'unlisted')",
                    (post_id,),
                ).fetchone()
                if row is None:
                    return None
                liked = self._liked_set(conn, actor, [post_id])
                return _row_to_post(row, actor=actor, liked_ids=liked)
            finally:
                conn.close()

    def get_post_by_run(self, run_id: str, actor: Actor | None = None) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM community_posts WHERE run_id = ? AND status = 'published'",
                    (run_id,),
                ).fetchone()
                if row is None:
                    return None
                post_id = str(row["post_id"])
                liked = self._liked_set(conn, actor, [post_id])
                return _row_to_post(row, actor=actor, liked_ids=liked)
            finally:
                conn.close()

    def list_posts(
        self,
        *,
        genre: str | None = None,
        sort: str = "latest",
        limit: int = 24,
        offset: int = 0,
        actor: Actor | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        clean_genre = (genre or "").strip()
        where = "WHERE status = 'published'"
        params: list[Any] = []
        if clean_genre and clean_genre != "all":
            where += " AND genre = ?"
            params.append(clean_genre)

        order_by = (
            "likes_count DESC, replays_count DESC, created_at DESC"
            if sort == "popular"
            else "created_at DESC"
        )
        safe_limit = max(1, min(60, int(limit)))
        safe_offset = max(0, int(offset))

        with self._lock:
            conn = self._connect()
            try:
                total_row = conn.execute(
                    f"SELECT COUNT(*) AS cnt FROM community_posts {where}",
                    params,
                ).fetchone()
                total = int(total_row["cnt"] or 0) if total_row else 0
                rows = conn.execute(
                    f"SELECT * FROM community_posts {where} ORDER BY {order_by} LIMIT ? OFFSET ?",
                    [*params, safe_limit, safe_offset],
                ).fetchall()
                post_ids = [str(r["post_id"]) for r in rows]
                liked = self._liked_set(conn, actor, post_ids)
                posts = [_row_to_post(r, actor=actor, liked_ids=liked) for r in rows]
                return posts, total
            finally:
                conn.close()

    def toggle_like(self, post_id: str, actor: Actor) -> tuple[bool, int] | None:
        key = _actor_key(actor)
        now_iso = utc_now().isoformat()
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute("BEGIN IMMEDIATE")
                    exists = conn.execute(
                        "SELECT post_id FROM community_posts WHERE post_id = ? AND status IN ('published', 'unlisted')",
                        (post_id,),
                    ).fetchone()
                    if exists is None:
                        return None
                    cur = conn.execute(
                        "DELETE FROM community_likes WHERE post_id = ? AND actor_key = ?",
                        (post_id, key),
                    )
                    if cur.rowcount > 0:
                        liked = False
                    else:
                        conn.execute(
                            "INSERT INTO community_likes (post_id, actor_key, created_at) VALUES (?, ?, ?)",
                            (post_id, key, now_iso),
                        )
                        liked = True
                    cnt_row = conn.execute(
                        "SELECT COUNT(*) AS cnt FROM community_likes WHERE post_id = ?",
                        (post_id,),
                    ).fetchone()
                    likes_count = int(cnt_row["cnt"] or 0) if cnt_row else 0
                    conn.execute(
                        "UPDATE community_posts SET likes_count = ? WHERE post_id = ?",
                        (likes_count, post_id),
                    )
                return liked, likes_count
            finally:
                conn.close()

    def record_replay(self, post_id: str, actor: Actor | None = None) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute("BEGIN IMMEDIATE")
                    cur = conn.execute(
                        "UPDATE community_posts SET replays_count = replays_count + 1 "
                        "WHERE post_id = ? AND status IN ('published', 'unlisted')",
                        (post_id,),
                    )
                    if cur.rowcount == 0:
                        return None
                row = conn.execute(
                    "SELECT * FROM community_posts WHERE post_id = ?",
                    (post_id,),
                ).fetchone()
                if row is None:
                    return None
                liked = self._liked_set(conn, actor, [post_id])
                return _row_to_post(row, actor=actor, liked_ids=liked)
            finally:
                conn.close()

    def delete_post(self, post_id: str, actor: Actor) -> str:
        """作者撤回公开分享。返回 'deleted' / 'not_found' / 'forbidden'。"""
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute("BEGIN IMMEDIATE")
                    row = conn.execute(
                        "SELECT * FROM community_posts WHERE post_id = ? AND status IN ('published', 'unlisted')",
                        (post_id,),
                    ).fetchone()
                    if row is None:
                        return "not_found"
                    if not _is_owner(row, actor):
                        return "forbidden"
                    conn.execute(
                        "UPDATE community_posts SET status = 'deleted', updated_at = ? WHERE post_id = ?",
                        (utc_now().isoformat(), post_id),
                    )
                return "deleted"
            finally:
                conn.close()

    def claim_anon_posts(self, anon_token: str, user_id: str) -> int:
        if not anon_token or not user_id:
            return 0
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    cur = conn.execute(
                        "UPDATE community_posts SET author_user_id = ?, author_anon_token = NULL "
                        "WHERE author_user_id IS NULL AND author_anon_token = ?",
                        (user_id, anon_token),
                    )
                    return int(cur.rowcount or 0)
            finally:
                conn.close()
