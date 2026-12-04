"""知乎黑客松 OAuth 2.0 协议客户端。

遵循知乎开放平台 / 黑客松 OAuth 接入规范：
- 授权页：GET https://openapi.zhihu.com/authorize?redirect_uri=...&app_id=...&response_type=code&state=...
- 回调参数优先读取实测的 authorization_code，同时兼容标准 code
- 换取令牌：POST https://openapi.zhihu.com/access_token（application/x-www-form-urlencoded）
- 基础信息：GET https://openapi.zhihu.com/user（Bearer <access_token>）
- 兼容业务字段 code=20000 成功形态，无损保留 int64 uid 为字符串 subject。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx

from app.core.config import EngineSettings

_VALID_BUSINESS_CODES = {0, 200, 20000}


class ZhihuOAuthError(RuntimeError):
    """知乎 OAuth 协议交互异常（向前端暴露稳定错误码，绝不泄露密钥或完整令牌）。"""

    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        super().__init__(message or code)


@dataclass(frozen=True)
class ZhihuOAuthToken:
    access_token: str
    token_type: str = "Bearer"
    expires_in: int | None = None


@dataclass(frozen=True)
class ZhihuUserProfile:
    subject: str
    nickname: str
    avatar_url: str = ""
    headline: str = ""


def sanitize_next_path(raw: str | None, default: str = "/v2/archives") -> str:
    """只允许站内相对路径，防止开放重定向（Open Redirect）。"""
    value = str(raw or "").strip()
    if not value or any(ch in value for ch in ("\r", "\n", "\x00")):
        return default
    if not value.startswith("/") or value.startswith("//") or value.startswith("/\\"):
        return default
    return value


def build_authorize_url(settings: EngineSettings, *, state: str) -> str:
    """构造知乎 OAuth 授权页跳转地址。"""
    base = settings.zhihu_oauth_authorize_url.strip() or "https://openapi.zhihu.com/authorize"
    query = urlencode(
        {
            "redirect_uri": settings.zhihu_oauth_redirect_uri.strip(),
            "app_id": settings.zhihu_oauth_app_id.strip(),
            "response_type": "code",
            "state": state,
        }
    )
    sep = "&" if "?" in base else "?"
    return f"{base}{sep}{query}"


def _unwrap_payload(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ZhihuOAuthError("ZHIHU_INVALID_RESPONSE", "知乎接口返回格式无效")
    biz_code = payload.get("code")
    if biz_code is not None:
        try:
            numeric_code = int(biz_code)
        except (TypeError, ValueError) as exc:
            raise ZhihuOAuthError("ZHIHU_API_ERROR", "知乎接口返回业务错误") from exc
        if numeric_code not in _VALID_BUSINESS_CODES:
            raise ZhihuOAuthError("ZHIHU_API_ERROR", str(payload.get("msg") or payload.get("message") or "知乎授权失败"))
    inner = payload.get("data")
    if isinstance(inner, dict):
        return inner
    return payload


def _safe_avatar_url(raw: Any) -> str:
    url = str(raw or "").strip()
    if url.startswith(("https://", "http://")):
        return url
    return ""


async def exchange_code_for_token(settings: EngineSettings, code: str) -> ZhihuOAuthToken:
    """用一次性授权码向知乎换取 OAuth access_token。"""
    if not settings.zhihu_oauth_configured:
        raise ZhihuOAuthError("ZHIHU_OAUTH_NOT_CONFIGURED", "知乎 OAuth 尚未配置")
    clean_code = str(code or "").strip()
    if not clean_code:
        raise ZhihuOAuthError("ZHIHU_MISSING_CODE", "缺少授权码")

    form = {
        "app_id": settings.zhihu_oauth_app_id.strip(),
        "app_key": settings.zhihu_oauth_app_key.strip(),
        "grant_type": "authorization_code",
        "redirect_uri": settings.zhihu_oauth_redirect_uri.strip(),
        "code": clean_code,
    }
    try:
        async with httpx.AsyncClient(timeout=settings.zhihu_oauth_timeout_seconds) as client:
            resp = await client.post(
                settings.zhihu_oauth_token_url.strip() or "https://openapi.zhihu.com/access_token",
                data=form,
                headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
            )
    except httpx.HTTPError as exc:
        raise ZhihuOAuthError("ZHIHU_TOKEN_NETWORK_ERROR", "连接知乎授权服务失败") from exc

    if resp.status_code >= 400:
        raise ZhihuOAuthError("ZHIHU_TOKEN_EXCHANGE_FAILED", f"换取知乎令牌失败 ({resp.status_code})")

    try:
        raw_json = resp.json()
    except ValueError as exc:
        raise ZhihuOAuthError("ZHIHU_INVALID_RESPONSE", "知乎令牌响应解析失败") from exc

    data = _unwrap_payload(raw_json)
    access_token = str(data.get("access_token") or "").strip()
    if not access_token:
        raise ZhihuOAuthError("ZHIHU_TOKEN_MISSING", "知乎未返回有效访问令牌")

    token_type = str(data.get("token_type") or "Bearer").strip() or "Bearer"
    raw_expires = data.get("expires_in")
    expires_in: int | None = None
    if raw_expires is not None:
        try:
            expires_in = int(raw_expires)
        except (TypeError, ValueError):
            expires_in = None
    return ZhihuOAuthToken(access_token=access_token, token_type=token_type, expires_in=expires_in)


async def fetch_user_profile(settings: EngineSettings, access_token: str) -> ZhihuUserProfile:
    """使用 OAuth access_token 调用知乎基础信息接口，提取无损用户标识与昵称头像。"""
    clean_token = str(access_token or "").strip()
    if not clean_token:
        raise ZhihuOAuthError("ZHIHU_TOKEN_MISSING", "缺少访问令牌")

    try:
        async with httpx.AsyncClient(timeout=settings.zhihu_oauth_timeout_seconds) as client:
            resp = await client.get(
                settings.zhihu_oauth_user_url.strip() or "https://openapi.zhihu.com/user",
                headers={"Authorization": f"Bearer {clean_token}", "Accept": "application/json"},
            )
    except httpx.HTTPError as exc:
        raise ZhihuOAuthError("ZHIHU_PROFILE_NETWORK_ERROR", "获取知乎用户信息失败") from exc

    if resp.status_code >= 400:
        raise ZhihuOAuthError("ZHIHU_PROFILE_FAILED", f"获取知乎用户信息失败 ({resp.status_code})")

    try:
        raw_json = resp.json()
    except ValueError as exc:
        raise ZhihuOAuthError("ZHIHU_INVALID_RESPONSE", "知乎用户信息响应解析失败") from exc

    data = _unwrap_payload(raw_json)
    uid = data.get("uid")
    uid_str = str(uid).strip() if uid is not None and not isinstance(uid, bool) else ""
    hash_id = str(data.get("hash_id") or "").strip()
    subject = uid_str or hash_id
    if not subject:
        raise ZhihuOAuthError("ZHIHU_USER_ID_MISSING", "知乎未返回有效用户标识")

    nickname = str(data.get("fullname") or data.get("name") or "").strip()[:32] or "知乎用户"
    avatar_url = _safe_avatar_url(data.get("avatar_path") or data.get("avatar_url"))
    headline = str(data.get("headline") or "").strip()[:120]
    return ZhihuUserProfile(
        subject=subject,
        nickname=nickname,
        avatar_url=avatar_url,
        headline=headline,
    )
