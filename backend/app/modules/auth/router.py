"""身份认证与访客认领路由（/api/v2/auth/*）。"""

from __future__ import annotations

import secrets
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import RedirectResponse

from app.common import deps
from app.core.config import get_settings
from app.modules.auth.service import (
    IDENTITIES,
    _HEX_TOKEN,
    _cookie_options,
    _digest,
    get_actor,
    log_in_mock,
    log_out,
    mock_code_for_user,
    set_session_cookies,
)
from app.modules.auth.zhihu_oauth import (
    ZhihuOAuthError,
    build_authorize_url,
    exchange_code_for_token,
    fetch_user_profile,
    sanitize_next_path,
)

router = APIRouter(tags=["auth"])
_OAUTH_TX_COOKIE = "lks_oauth_tx"


def _append_query(path: str, **params: str | int) -> str:
    parts = urlsplit(path)
    merged = dict(parse_qsl(parts.query, keep_blank_values=True))
    merged.update({k: str(v) for k, v in params.items()})
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(merged), parts.fragment))


def _oauth_redirect(request: Request, url: str, *, clear_tx: bool = True) -> RedirectResponse:
    resp = RedirectResponse(url=url, status_code=302)
    resp.headers["Cache-Control"] = "no-store"
    if clear_tx:
        resp.delete_cookie(_OAUTH_TX_COOKIE, path="/")
    return resp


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
        "zhihu_oauth_available": settings.zhihu_oauth_configured,
    }
    if show_mock_code and status["mock_login_available"] and user and user["auth_source"] == "mock":
        status["mock_login_code"] = mock_code_for_user(request, response, user)
    return status


@router.get("/auth/zhihu/login")
async def auth_zhihu_login(request: Request, next: str | None = None) -> RedirectResponse:
    """发起知乎黑客松 OAuth 授权跳转，并将一次性事务状态存入后端与 HttpOnly Cookie。"""
    settings = get_settings()
    if not settings.zhihu_oauth_configured:
        raise HTTPException(status_code=503, detail="ZHIHU_OAUTH_NOT_CONFIGURED")
    next_path = sanitize_next_path(next, default="/v2/archives")
    tx_token, state = IDENTITIES.create_oauth_state(next_path)
    authorize_url = build_authorize_url(settings, state=state)
    resp = _oauth_redirect(request, authorize_url, clear_tx=False)
    resp.set_cookie(_OAUTH_TX_COOKIE, tx_token, **_cookie_options(request, 600))
    return resp


@router.get("/auth/zhihu/callback")
async def auth_zhihu_callback(
    request: Request,
    authorization_code: str | None = None,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    """处理知乎 OAuth 回调：校验一次性事务态、后端换取令牌、拉取基础信息并认领游客档案。"""
    tx_record = IDENTITIES.consume_oauth_state(request.cookies.get(_OAUTH_TX_COOKIE))
    if tx_record is None:
        return _oauth_redirect(request, _append_query("/v2/archives", auth_error="ZHIHU_OAUTH_STATE_INVALID"))

    expected_state, next_path = tx_record
    if state is not None and state != "" and not secrets.compare_digest(expected_state, state):
        return _oauth_redirect(request, _append_query(next_path, auth_error="ZHIHU_OAUTH_STATE_MISMATCH"))

    if error:
        return _oauth_redirect(request, _append_query(next_path, auth_error="ZHIHU_OAUTH_DENIED"))

    auth_code = (authorization_code or code or "").strip()
    if not auth_code:
        return _oauth_redirect(request, _append_query(next_path, auth_error="ZHIHU_MISSING_CODE"))

    settings = get_settings()
    if not settings.zhihu_oauth_configured:
        return _oauth_redirect(request, _append_query(next_path, auth_error="ZHIHU_OAUTH_NOT_CONFIGURED"))

    try:
        token_res = await exchange_code_for_token(settings, auth_code)
        profile = await fetch_user_profile(settings, token_res.access_token)
    except ZhihuOAuthError as exc:
        return _oauth_redirect(request, _append_query(next_path, auth_error=exc.code))

    session_token, user = IDENTITIES.open_provider_session(
        "zhihu",
        profile.subject,
        profile.nickname,
        allow_new=True,
        avatar_url=profile.avatar_url,
        headline=profile.headline,
        oauth_token=token_res.access_token,
        oauth_token_type=token_res.token_type,
        oauth_expires_in=token_res.expires_in,
    )

    raw_anon = request.cookies.get("lks_anon") or ""
    claimed = 0
    if _HEX_TOKEN.fullmatch(raw_anon):
        anon_token = _digest(raw_anon)
        claimed = deps._RUNS.claim_anon_runs(anon_token, user["id"])
        deps._COMMUNITY.claim_anon_posts(anon_token, user["id"])

    target_url = _append_query(
        next_path,
        auth_login="zhihu",
        **({"claimed": claimed} if claimed > 0 else {}),
    )
    resp = _oauth_redirect(request, target_url)
    set_session_cookies(request, resp, session_token)
    return resp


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
