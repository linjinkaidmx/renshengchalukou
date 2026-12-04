"""V2 actor identity: opaque server-issued cookies and SQLite-backed mock sessions.

Existing guest access remains available. Mock login is limited to local development;
a nickname is display text, never proof that two sessions belong to one person.
"""
from __future__ import annotations

import hashlib
import re
import secrets
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from fastapi import HTTPException, Request, Response

from app.core.config import get_settings
if TYPE_CHECKING:
    from app.modules.story.models import StoryRun

_COOKIE_AGE = 30 * 24 * 3600
_SESSION_AGE = 7 * 24 * 3600
_HEX_TOKEN = re.compile(r"^[0-9a-f]{64}$")
_MOCK_CODE = re.compile(r"^[0-9a-f]{32}$")


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _cookie_options(request: Request, max_age: int) -> dict[str, Any]:
    return {
        "httponly": True,
        "samesite": "lax",
        "secure": request.url.scheme == "https",
        "path": "/",
        "max_age": max_age,
    }


@dataclass(frozen=True)
class Actor:
    user_id: str | None = None
    anon_token: str | None = None

    def owns(self, run: StoryRun) -> bool:
        if self.user_id:
            return run.user_id == self.user_id
        return bool(self.anon_token and run.user_id is None and run.anon_token == self.anon_token)


class IdentityStore:
    """Shared SQLite file with story runs; sessions survive process restarts."""

    def __init__(self) -> None:
        self._lock = threading.Lock()

    def _connect(self) -> sqlite3.Connection:
        path = get_settings().story_runs_db_path
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(str(path), timeout=30)
        connection.row_factory = sqlite3.Row
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS v2_users (
                id TEXT PRIMARY KEY,
                nickname TEXT NOT NULL,
                auth_source TEXT NOT NULL,
                created_at TEXT NOT NULL,
                avatar_url TEXT NOT NULL DEFAULT '',
                headline TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS v2_auth_sessions (
                token_hash TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES v2_users(id),
                expires_at TEXT NOT NULL,
                revoked_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_v2_sessions_user
                ON v2_auth_sessions(user_id);
            CREATE TABLE IF NOT EXISTS v2_auth_identities (
                provider TEXT NOT NULL,
                subject TEXT NOT NULL,
                user_id TEXT NOT NULL REFERENCES v2_users(id),
                PRIMARY KEY (provider, subject)
            );
            CREATE TABLE IF NOT EXISTS v2_oauth_tokens (
                session_token_hash TEXT PRIMARY KEY REFERENCES v2_auth_sessions(token_hash),
                provider TEXT NOT NULL,
                access_token TEXT NOT NULL,
                token_type TEXT NOT NULL DEFAULT 'Bearer',
                expires_at TEXT,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS v2_oauth_states (
                tx_hash TEXT PRIMARY KEY,
                state TEXT NOT NULL,
                next_path TEXT NOT NULL,
                expires_at TEXT NOT NULL
            );
            """
        )
        existing_cols = {
            row["name"] for row in connection.execute("PRAGMA table_info(v2_users)").fetchall()
        }
        if "avatar_url" not in existing_cols:
            connection.execute("ALTER TABLE v2_users ADD COLUMN avatar_url TEXT NOT NULL DEFAULT ''")
        if "headline" not in existing_cols:
            connection.execute("ALTER TABLE v2_users ADD COLUMN headline TEXT NOT NULL DEFAULT ''")
        return connection

    def session_user(self, token: str | None) -> dict[str, str] | None:
        if not token or not _HEX_TOKEN.fullmatch(token):
            return None
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT u.id, u.nickname, u.auth_source, u.avatar_url, u.headline
                    FROM v2_auth_sessions AS s JOIN v2_users AS u ON u.id = s.user_id
                    WHERE s.token_hash = ? AND s.expires_at > ? AND s.revoked_at IS NULL
                    """,
                    (_digest(token), _now().isoformat()),
                ).fetchone()
                return dict(row) if row is not None else None
            finally:
                conn.close()

    def open_provider_session(
        self,
        provider: str,
        subject: str,
        nickname: str,
        *,
        allow_new: bool,
        avatar_url: str = "",
        headline: str = "",
        oauth_token: str | None = None,
        oauth_token_type: str = "Bearer",
        oauth_expires_in: int | None = None,
    ) -> tuple[str, dict[str, str]]:
        """Issue an app session after the auth provider has verified its subject."""
        token = secrets.token_hex(32)
        now = _now()
        token_hash = _digest(token)
        clean_nickname = str(nickname or "").strip()[:32] or "看山旅人"
        clean_avatar = str(avatar_url or "").strip()
        clean_headline = str(headline or "").strip()[:120]
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute("BEGIN IMMEDIATE")
                    row = conn.execute(
                        "SELECT u.id, u.nickname, u.auth_source, u.avatar_url, u.headline "
                        "FROM v2_auth_identities i JOIN v2_users u ON u.id=i.user_id "
                        "WHERE i.provider=? AND i.subject=?",
                        (provider, subject),
                    ).fetchone()
                    if row:
                        user = dict(row)
                        if provider != "mock":
                            next_nickname = clean_nickname if nickname and nickname.strip() else user["nickname"]
                            next_avatar = clean_avatar or user.get("avatar_url", "")
                            next_headline = clean_headline or user.get("headline", "")
                            if (
                                next_nickname != user["nickname"]
                                or next_avatar != user.get("avatar_url", "")
                                or next_headline != user.get("headline", "")
                            ):
                                conn.execute(
                                    "UPDATE v2_users SET nickname = ?, avatar_url = ?, headline = ? WHERE id = ?",
                                    (next_nickname, next_avatar, next_headline, user["id"]),
                                )
                                user["nickname"] = next_nickname
                                user["avatar_url"] = next_avatar
                                user["headline"] = next_headline
                    else:
                        if not allow_new:
                            raise HTTPException(401, "模拟登录码无效")
                        user = {
                            "id": str(uuid4()),
                            "nickname": clean_nickname,
                            "auth_source": provider,
                            "avatar_url": clean_avatar,
                            "headline": clean_headline,
                        }
                        conn.execute(
                            "INSERT INTO v2_users(id, nickname, auth_source, created_at, avatar_url, headline) "
                            "VALUES (?, ?, ?, ?, ?, ?)",
                            (user["id"], clean_nickname, provider, now.isoformat(), clean_avatar, clean_headline),
                        )
                        conn.execute("INSERT INTO v2_auth_identities VALUES (?, ?, ?)", (provider, subject, user["id"]))
                    conn.execute(
                        "INSERT INTO v2_auth_sessions(token_hash, user_id, expires_at) VALUES (?, ?, ?)",
                        (token_hash, user["id"], (now + timedelta(seconds=_SESSION_AGE)).isoformat()),
                    )
                    if oauth_token:
                        oauth_expires_at = (
                            (now + timedelta(seconds=int(oauth_expires_in))).isoformat()
                            if oauth_expires_in and int(oauth_expires_in) > 0
                            else None
                        )
                        conn.execute(
                            "INSERT OR REPLACE INTO v2_oauth_tokens "
                            "(session_token_hash, provider, access_token, token_type, expires_at, created_at) "
                            "VALUES (?, ?, ?, ?, ?, ?)",
                            (
                                token_hash,
                                provider,
                                oauth_token,
                                str(oauth_token_type or "Bearer").strip() or "Bearer",
                                oauth_expires_at,
                                now.isoformat(),
                            ),
                        )
            finally:
                conn.close()
        return token, user

    def create_oauth_state(self, next_path: str, ttl_seconds: int = 600) -> tuple[str, str]:
        """Issue single-use OAuth transaction token & CSRF state stored server-side."""
        tx_token = secrets.token_hex(32)
        state = secrets.token_urlsafe(24)
        now = _now()
        expires_at = (now + timedelta(seconds=max(60, int(ttl_seconds)))).isoformat()
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute("DELETE FROM v2_oauth_states WHERE expires_at <= ?", (now.isoformat(),))
                    conn.execute(
                        "INSERT INTO v2_oauth_states(tx_hash, state, next_path, expires_at) VALUES (?, ?, ?, ?)",
                        (_digest(tx_token), state, next_path, expires_at),
                    )
            finally:
                conn.close()
        return tx_token, state

    def consume_oauth_state(self, tx_token: str | None) -> tuple[str, str] | None:
        """Atomically consume a valid single-use OAuth transaction cookie."""
        if not tx_token or not _HEX_TOKEN.fullmatch(tx_token):
            return None
        now_iso = _now().isoformat()
        tx_hash = _digest(tx_token)
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute("BEGIN IMMEDIATE")
                    row = conn.execute(
                        "SELECT state, next_path, expires_at FROM v2_oauth_states WHERE tx_hash = ?",
                        (tx_hash,),
                    ).fetchone()
                    conn.execute("DELETE FROM v2_oauth_states WHERE tx_hash = ?", (tx_hash,))
                    if row is None or str(row["expires_at"]) <= now_iso:
                        return None
                    return str(row["state"]), str(row["next_path"])
            finally:
                conn.close()

    def remember_mock_code(self, user_id: str, code: str) -> str:
        """Bind legacy signed-in accounts to a code using their valid session."""
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute("BEGIN IMMEDIATE")
                    row = conn.execute(
                        "SELECT user_id FROM v2_auth_identities WHERE provider='mock' AND subject=?",
                        (_digest(code),),
                    ).fetchone()
                    if row and row["user_id"] == user_id:
                        return code
                    code = secrets.token_hex(16)
                    conn.execute("INSERT INTO v2_auth_identities VALUES ('mock', ?, ?)", (_digest(code), user_id))
                    return code
            finally:
                conn.close()

    def revoke(self, token: str | None) -> None:
        if not token or not _HEX_TOKEN.fullmatch(token):
            return
        token_hash = _digest(token)
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        "UPDATE v2_auth_sessions SET revoked_at = ? WHERE token_hash = ?",
                        (_now().isoformat(), token_hash),
                    )
                    conn.execute("DELETE FROM v2_oauth_tokens WHERE session_token_hash = ?", (token_hash,))
            finally:
                conn.close()


IDENTITIES = IdentityStore()


def get_actor(request: Request, response: Response) -> Actor:
    user = IDENTITIES.session_user(request.cookies.get("lks_sid"))
    if user is not None:
        return Actor(user_id=user["id"])

    raw_token = request.cookies.get("lks_anon") or ""
    if not _HEX_TOKEN.fullmatch(raw_token):
        raw_token = secrets.token_hex(32)
        response.set_cookie("lks_anon", raw_token, **_cookie_options(request, _COOKIE_AGE))
    return Actor(anon_token=_digest(raw_token))


def rotate_anonymous_cookie(request: Request, response: Response) -> None:
    response.set_cookie("lks_anon", secrets.token_hex(32), **_cookie_options(request, _COOKIE_AGE))


def set_session_cookies(request: Request, response: Response, session_token: str) -> None:
    """Attach authenticated HttpOnly session cookie and rotate anonymous guest cookie."""
    response.set_cookie("lks_sid", session_token, **_cookie_options(request, _SESSION_AGE))
    rotate_anonymous_cookie(request, response)


def _mock_cookie(nickname: str) -> str:
    return "lks_mock_" + hashlib.sha256(nickname.encode()).hexdigest()[:16]


def mock_code_for_user(request: Request, response: Response, user: dict[str, str]) -> str:
    name = _mock_cookie(user["nickname"])
    existing = request.cookies.get(name, "")
    code = IDENTITIES.remember_mock_code(user["id"], existing if _MOCK_CODE.fullmatch(existing) else "")
    if code != existing:
        response.set_cookie(name, code, **_cookie_options(request, _COOKIE_AGE))
    return code


def log_in_mock(
    request: Request, response: Response, nickname: str, supplied_code: str
) -> tuple[dict[str, str], str]:
    settings = get_settings()
    if settings.auth_mode != "mock" or settings.app_env != "dev":
        raise HTTPException(status_code=404, detail="MOCK_LOGIN_UNAVAILABLE")
    remembered = request.cookies.get(_mock_cookie(nickname), "")
    code = supplied_code or (remembered if _MOCK_CODE.fullmatch(remembered) else "")
    if code and not _MOCK_CODE.fullmatch(code):
        raise HTTPException(401, "模拟登录码无效")
    code = code or secrets.token_hex(16)
    token, user = IDENTITIES.open_provider_session("mock", _digest(code), nickname, allow_new=not supplied_code)
    set_session_cookies(request, response, token)
    response.set_cookie(_mock_cookie(user["nickname"]), code, **_cookie_options(request, _COOKIE_AGE))
    return user, code


def log_out(request: Request, response: Response) -> None:
    IDENTITIES.revoke(request.cookies.get("lks_sid"))
    response.delete_cookie("lks_sid", path="/")
    rotate_anonymous_cookie(request, response)
