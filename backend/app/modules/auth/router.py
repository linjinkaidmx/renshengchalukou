"""身份认证与访客认领路由（/api/v2/auth/*）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response

from app.common import deps
from app.core.config import get_settings
from app.modules.auth.service import IDENTITIES, get_actor, log_in_mock, log_out, mock_code_for_user

router = APIRouter(tags=["auth"])


@router.get("/auth/me")
async def auth_me(request: Request, response: Response, show_mock_code: bool = False) -> dict[str, Any]:
    """Resolve the session on the server; a guest may continue playing as before."""
    actor = get_actor(request, response)
    user = IDENTITIES.session_user(request.cookies.get("lks_sid")) if actor.user_id else None
    settings = get_settings()
    response.headers["Cache-Control"] = "no-store"
    status = {
        "authenticated": bool(user),
        "auth_mode": settings.auth_mode,
        "user": user,
        "mock_login_available": settings.app_env == "dev" and settings.auth_mode == "mock",
    }
    if show_mock_code and status["mock_login_available"] and user and user["auth_source"] == "mock":
        status["mock_login_code"] = mock_code_for_user(request, response, user)
    return status


@router.post("/auth/mock-login")
async def auth_mock_login(
    request: Request, response: Response, payload: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Development-only account; the display nickname is not an authentication key."""
    settings = get_settings()
    if settings.app_env != "dev" or settings.auth_mode != "mock":
        raise HTTPException(status_code=404, detail="MOCK_LOGIN_UNAVAILABLE")
    response.headers["Cache-Control"] = "no-store"
    actor = get_actor(request, response)
    if actor.user_id:
        user = IDENTITIES.session_user(request.cookies.get("lks_sid"))
        code = mock_code_for_user(request, response, user) if user and user["auth_source"] == "mock" else None
        return {"user": user, "claimed_runs_count": 0, "mock_login_code": code}
    nickname = str((payload or {}).get("nickname") or "看山旅人").strip()
    if not 1 <= len(nickname) <= 32:
        raise HTTPException(status_code=400, detail="INVALID_NICKNAME")
    code = str((payload or {}).get("login_code") or "").strip()
    user, code = log_in_mock(request, response, nickname, code)
    count = deps._RUNS.claim_anon_runs(actor.anon_token or "", user["id"])
    deps._COMMUNITY.claim_anon_posts(actor.anon_token or "", user["id"])
    return {"user": user, "claimed_runs_count": count, "mock_login_code": code}


@router.post("/auth/logout")
async def auth_logout(request: Request, response: Response) -> dict[str, bool]:
    settings = get_settings()
    if settings.app_env == "dev" and settings.auth_mode == "mock":
        user = IDENTITIES.session_user(request.cookies.get("lks_sid"))
        if user and user["auth_source"] == "mock":
            mock_code_for_user(request, response, user)
    log_out(request, response)
    return {"logged_out": True}
