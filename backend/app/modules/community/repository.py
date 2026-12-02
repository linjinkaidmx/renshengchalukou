"""岔路口社区广场 SQLite 持久化仓储。

与 StoryRunStore / IdentityStore 共用 `get_settings().story_runs_db_path`，
维护已分享故事广场条目（community_posts）及去重共鸣点赞记录（community_likes）。
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal

from app.core.config import get_settings
from app.modules.auth.service import Actor
from app.modules.story.models import StoryRun, VisualAsset, utc_now
from app.modules.story.schemas import archive_fields, clean_opening, share_path_summary

VALID_POSTER_STYLES = frozenset({"xuan", "cinema", "brutalist", "hearthstone"})

_POST_COLUMNS = (
    "post_id, run_id, author_user_id, author_anon_token, author_nickname, "
    "title, genre, genre_label, tone, theme, cover_url, quote, user_note, "
    "choice_trail_json, ending_excerpt, stage_count, poster_style, likes_count, "
    "replays_count, status, created_at, updated_at"
)
_CREATE_POSTS_TABLE = """
CREATE TABLE IF NOT EXISTS community_posts (
    post_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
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
    updated_at TEXT NOT NULL,
    story_key TEXT,
    story_json TEXT,
    UNIQUE (run_id, story_key)
)
"""


@dataclass(frozen=True)
class StoryShareSnapshot:
    run_id: str
    key: str
    story_json: str
    updated_at: datetime
    choice_trail: list[str]
    ending_excerpt: str
    stage_count: int

    @classmethod
    def capture(cls, run: StoryRun, chapters: list[dict[str, Any]]) -> StoryShareSnapshot | None:
        if (
            run.status != "completed"
            or not chapters
            or chapters[0]["node_id"] != run.tree.root_id
            or not chapters[-1]["is_ending"]
        ):
            return None
        if any(
            not chapter["narrative"].strip() and not any(page.strip() for page in chapter["pages"])
            for chapter in chapters
        ):
            return None

        prologue = [line.strip() for line in run.prologue if line.strip()]
        # Media, replay counters and poster copy can change without changing the story.
        version_fields = (
            "node_id", "narrative", "pages", "choices", "next_choice_id",
            "next_chosen_label", "next_is_custom_choice",
        )
        story_version = json.dumps(
            [prologue, [{field: chapter[field] for field in version_fields} for chapter in chapters]],
            ensure_ascii=False,
            sort_keys=True,
        )
        clean_ending = clean_opening(run.ending_text or chapters[-1]["narrative"])
        choice_trail, ending_excerpt, stage_count = share_path_summary(
            chapters, clean_ending, archive_fields(run)["current_stage"],
        )
        return cls(
            run_id=run.run_id,
            key=sha256(story_version.encode("utf-8")).hexdigest(),
            story_json=json.dumps({"prologue": prologue, "chapters": chapters}, ensure_ascii=False),
            updated_at=run.updated_at,
            choice_trail=choice_trail,
            ending_excerpt=ending_excerpt,
            stage_count=stage_count,
        )

    def matches_legacy_post(self, row: sqlite3.Row) -> bool:
        # Old IDs survived rewinds and reposts. The original creation time is
        # the cutoff, since the last update may describe a different branch.
        try:
            shared_at = datetime.fromisoformat(row["created_at"])
            run_unchanged = self.updated_at <= shared_at
            saved_trail = json.loads(row["choice_trail_json"])
        except (TypeError, ValueError):
            return False
        return (
            self.run_id == row["run_id"]
            and run_unchanged
            and bool(self.ending_excerpt)
            and self.ending_excerpt == row["ending_excerpt"]
            and self.choice_trail == saved_trail
            and self.stage_count == row["stage_count"]
        )

    @staticmethod
    def fill_missing_images(story: dict[str, Any], run: StoryRun) -> None:
        """Fill images on the decoded response, leaving the stored snapshot alone."""
        for chapter in story["chapters"]:
            node = run.tree.nodes.get(chapter["node_id"])
            if node is None or node.run_id != run.run_id or node.visual is None:
                continue
            if node.narrative != chapter["narrative"] or node.pages != chapter["pages"]:
                continue
            if node.visual.status not in ("ready", "partial"):
                continue
            visual = _merge_ready_visual(chapter.get("visual"), node.visual)
            if visual is not None:
                chapter["visual"] = visual


def _is_ready_image(image: dict[str, Any]) -> bool:
    url = image.get("url")
    if not isinstance(url, str):
        return False
    url = url.strip()
    if not url or url.startswith("placeholder://") or image.get("status") not in (None, "ready"):
        return False
    # Genre covers are placeholders; named scenes in the same directory are usable art.
    return not url.startswith("/bg-fallback/") or url.startswith("/bg-fallback/scenes/")


def _merge_ready_visual(saved: dict[str, Any] | None, live: VisualAsset) -> dict[str, Any] | None:
    saved = saved or {}
    latest = live.model_dump(mode="json")
    saved_background = saved.get("background") or {}
    background = saved_background
    if not _is_ready_image(background) and _is_ready_image(latest["background"]):
        background = latest["background"]

    saved_extras = saved.get("extra_backgrounds") or []
    extras = list(saved_extras)
    for index, image in enumerate(latest["extra_backgrounds"]):
        if not _is_ready_image(image):
            continue
        if index >= len(extras):
            extras.extend({} for _ in range(index + 1 - len(extras)))
        if not _is_ready_image(extras[index]):
            extras[index] = image

    saved_portraits = saved.get("portraits") or []
    portraits = list(saved_portraits)
    portrait_slots = {
        (portrait.get("character_id"), portrait.get("state", "idle")): index
        for index, portrait in enumerate(portraits)
    }
    for image in latest["portraits"]:
        character_id = image.get("character_id")
        if not character_id or not _is_ready_image(image):
            continue
        slot = (character_id, image.get("state", "idle"))
        index = portrait_slots.get(slot)
        if index is None:
            portrait_slots[slot] = len(portraits)
            portraits.append(image)
        elif not _is_ready_image(portraits[index]):
            portraits[index] = image

    if background == saved_background and extras == saved_extras and portraits == saved_portraits:
        return None
    return {
        **saved,
        "background": background,
        "extra_backgrounds": extras,
        "portraits": portraits,
        "status": "ready" if saved.get("status") == "ready" else live.status,
        "retry_count": saved.get("retry_count", live.retry_count),
    }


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
            try:
                self._initialize(conn)
            except BaseException:
                conn.close()
                raise
            self._ready_paths.add(key)
        return conn

    def _initialize(self, conn: sqlite3.Connection) -> None:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(_CREATE_POSTS_TABLE)
            if "story_key" not in {row["name"] for row in conn.execute("PRAGMA table_info(community_posts)")}:
                # Rebuild to remove the old UNIQUE(run_id) constraint while retaining post IDs.
                conn.execute("ALTER TABLE community_posts RENAME TO community_posts_legacy")
                conn.execute(_CREATE_POSTS_TABLE)
                conn.execute(
                    f"INSERT INTO community_posts ({_POST_COLUMNS}) "
                    f"SELECT {_POST_COLUMNS} FROM community_posts_legacy"
                )
                conn.execute("DROP TABLE community_posts_legacy")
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

    @staticmethod
    def _backfill_snapshot(
        conn: sqlite3.Connection, row: sqlite3.Row, snapshot: StoryShareSnapshot,
    ) -> bool:
        if row["story_key"] is not None or not snapshot.matches_legacy_post(row):
            return False
        return conn.execute(
            "UPDATE OR IGNORE community_posts SET story_key = ?, story_json = ? WHERE post_id = ?",
            (snapshot.key, snapshot.story_json, row["post_id"]),
        ).rowcount == 1

    def save_share_post(
        self,
        *,
        snapshot: StoryShareSnapshot,
        actor: Actor,
        author_nickname: str,
        title: str,
        genre: str,
        genre_label: str,
        tone: str,
        theme: str,
        cover_url: str,
        quote: str,
        status: Literal["published", "unlisted"] = "unlisted",
        user_note: str | None = None,
        poster_style: str = "xuan",
    ) -> dict[str, Any] | None:
        """Save the completed version, retaining withdrawn links as tombstones."""
        now_iso = utc_now().isoformat()
        clean_style = poster_style if poster_style in VALID_POSTER_STYLES else "xuan"
        trail_json = json.dumps(snapshot.choice_trail, ensure_ascii=False)
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            legacy = conn.execute(
                "SELECT * FROM community_posts WHERE run_id = ? AND story_key IS NULL AND story_json IS NULL",
                (snapshot.run_id,),
            ).fetchone()
            if legacy is not None:
                self._backfill_snapshot(conn, legacy, snapshot)

            existing = conn.execute(
                "SELECT post_id, status FROM community_posts WHERE run_id = ? AND story_key = ?",
                (snapshot.run_id, snapshot.key),
            ).fetchone()
            if existing is not None and existing["status"] == "deleted":
                if status == "unlisted":
                    return None
                # Explicit publication can issue a new link while the withdrawn ID stays invalid.
                conn.execute(
                    "UPDATE community_posts SET story_key = NULL WHERE post_id = ?",
                    (existing["post_id"],),
                )

            conn.execute(
                """
                INSERT INTO community_posts (
                    post_id, run_id, author_user_id, author_anon_token, author_nickname,
                    title, genre, genre_label, tone, theme, cover_url, quote, user_note,
                    choice_trail_json, ending_excerpt, stage_count, poster_style,
                    status, created_at, updated_at, story_key, story_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (run_id, story_key) DO UPDATE SET
                    author_user_id = COALESCE(excluded.author_user_id, community_posts.author_user_id),
                    author_anon_token = COALESCE(excluded.author_anon_token, community_posts.author_anon_token),
                    author_nickname = CASE WHEN excluded.status = 'published' THEN excluded.author_nickname
                        ELSE COALESCE(NULLIF(TRIM(community_posts.author_nickname), ''), excluded.author_nickname) END,
                    title = excluded.title,
                    genre = excluded.genre,
                    genre_label = excluded.genre_label,
                    tone = excluded.tone,
                    theme = excluded.theme,
                    cover_url = excluded.cover_url,
                    quote = excluded.quote,
                    user_note = CASE WHEN excluded.status = 'published'
                        THEN COALESCE(?, community_posts.user_note)
                        ELSE community_posts.user_note END,
                    poster_style = CASE WHEN excluded.status = 'published' THEN excluded.poster_style
                        ELSE community_posts.poster_style END,
                    status = excluded.status,
                    updated_at = excluded.updated_at
                WHERE excluded.status = 'published' OR community_posts.status = 'unlisted'
                """,
                (
                    uuid.uuid4().hex[:12], snapshot.run_id, actor.user_id, actor.anon_token,
                    author_nickname, title, genre, genre_label, tone, theme, cover_url,
                    quote, user_note or "", trail_json, snapshot.ending_excerpt, snapshot.stage_count,
                    clean_style, status, now_iso, now_iso, snapshot.key, snapshot.story_json,
                    user_note,
                ),
            )
            row = conn.execute(
                f"SELECT {_POST_COLUMNS} FROM community_posts WHERE run_id = ? AND story_key = ?",
                (snapshot.run_id, snapshot.key),
            ).fetchone()
            assert row is not None
            liked = self._liked_set(conn, actor, [row["post_id"]])
            return _row_to_post(row, actor=actor, liked_ids=liked)

    def get_post_detail(
        self, post_id: str, actor: Actor | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any] | None] | None:
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM community_posts WHERE post_id = ? AND status IN ('published', 'unlisted')",
                (post_id,),
            ).fetchone()
            if row is None:
                return None
            liked = self._liked_set(conn, actor, [post_id])
            snapshot = json.loads(row["story_json"]) if row["story_json"] else None
            return _row_to_post(row, actor=actor, liked_ids=liked), snapshot

    def backfill_story_snapshot(self, post_id: str, snapshot: StoryShareSnapshot) -> dict[str, Any] | None:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM community_posts WHERE post_id = ? AND status IN ('published', 'unlisted')",
                (post_id,),
            ).fetchone()
            if row is None:
                return None
            if row["story_json"]:
                return json.loads(row["story_json"])
            if self._backfill_snapshot(conn, row, snapshot):
                return json.loads(snapshot.story_json)
            return None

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
                    f"SELECT {_POST_COLUMNS} FROM community_posts {where} ORDER BY {order_by} LIMIT ? OFFSET ?",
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
