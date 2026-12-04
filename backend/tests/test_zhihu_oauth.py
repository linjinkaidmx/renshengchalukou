"""知乎黑客松 OAuth 接入全链路测试（Mock 上游 HTTP，验证协议兼容与安全边界）。"""
from __future__ import annotations

import hashlib
import sqlite3
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.common import deps as core_api
from app.modules import api_v2_router
from app.modules.auth import zhihu_oauth
from app.modules.auth.service import IDENTITIES


@pytest.fixture
def oauth_app(monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("AUTH_MODE", "zhihu")
    monkeypatch.setenv("STRICT_LLM", "false")
    monkeypatch.setenv("ENABLE_ZHIHU_CLI", "false")
    monkeypatch.setenv("ENABLE_WEB_FALLBACK", "false")
    monkeypatch.setenv("ZHIHU_OAUTH_APP_ID", "test-app-id")
    monkeypatch.setenv("ZHIHU_OAUTH_APP_KEY", "test-app-secret-key")
    monkeypatch.setenv("ZHIHU_OAUTH_REDIRECT_URI", "https://example.com/api/v2/auth/zhihu/callback")
    test_app = FastAPI()
    test_app.include_router(api_v2_router)
    return test_app


@pytest.mark.asyncio
async def test_zhihu_oauth_unconfigured_returns_503(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("ZHIHU_OAUTH_APP_ID", "")
    monkeypatch.setenv("ZHIHU_OAUTH_APP_KEY", "")
    monkeypatch.setenv("ZHIHU_OAUTH_REDIRECT_URI", "")
    app = FastAPI()
    app.include_router(api_v2_router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://example.com") as client:
        me = (await client.get("/api/v2/auth/me")).json()
        assert me["zhihu_oauth_available"] is False
        assert me["mock_login_available"] is False
        resp = await client.get("/api/v2/auth/zhihu/login")
        assert resp.status_code == 503
        assert resp.json()["detail"] == "ZHIHU_OAUTH_NOT_CONFIGURED"


@pytest.mark.asyncio
async def test_zhihu_oauth_full_flow_claims_guest_runs_and_preserves_int64_uid(
    oauth_app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    upstream_requests: list[dict[str, object]] = []

    class _FakeResp:
        def __init__(self, status_code: int, payload: dict):
            self.status_code = status_code
            self._payload = payload

        def json(self) -> dict:
            return self._payload

    class _FakeUpstreamClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def post(self, url: str, *, data: dict, headers: dict):
            upstream_requests.append({"method": "POST", "url": url, "data": dict(data), "headers": dict(headers)})
            return _FakeResp(
                200,
                {
                    "code": 20000,
                    "access_token": "secret-oauth-token-123",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                },
            )

        async def get(self, url: str, *, headers: dict):
            upstream_requests.append({"method": "GET", "url": url, "headers": dict(headers)})
            return _FakeResp(
                200,
                {
                    "code": 20000,
                    "data": {
                        "uid": 969570047710216203,
                        "hash_id": "0e4f7a9999",
                        "fullname": "知乎旅人一号",
                        "headline": "热爱互动叙事",
                        "avatar_path": "https://picx.zhimg.com/avatar1.jpg",
                    },
                },
            )

    monkeypatch.setattr(zhihu_oauth.httpx, "AsyncClient", lambda **kwargs: _FakeUpstreamClient(**kwargs))

    transport = ASGITransport(app=oauth_app)
    async with AsyncClient(transport=transport, base_url="https://example.com") as client:
        # 1. 先作为游客建局
        guest_run = await client.post(
            "/api/v2/stories",
            json={"intent": {"situation": "毕业去留抉择", "duration_estimate": "5分钟"}},
        )
        assert guest_run.status_code == 200
        run_id = guest_run.json()["run"]["run_id"]
        old_anon = client.cookies["lks_anon"]

        me_before = (await client.get("/api/v2/auth/me")).json()
        assert me_before["zhihu_oauth_available"] is True
        assert me_before["authenticated"] is False

        # 2. 发起 OAuth 跳转（同时验证 Open Redirect next 参数会被收敛为安全默认路径）
        login_resp = await client.get("/api/v2/auth/zhihu/login?next=https://evil.com/phish")
        assert login_resp.status_code == 302
        auth_url = urlsplit(login_resp.headers["location"])
        assert f"{auth_url.scheme}://{auth_url.netloc}{auth_url.path}" == "https://openapi.zhihu.com/authorize"
        qs = parse_qs(auth_url.query)
        assert qs["app_id"] == ["test-app-id"]
        assert qs["redirect_uri"] == ["https://example.com/api/v2/auth/zhihu/callback"]
        assert qs["response_type"] == ["code"]
        assert len(qs["state"][0]) >= 16
        assert "lks_oauth_tx" in client.cookies

        # 3. 模拟知乎实测回调形态：只带 authorization_code、不带 state
        cb_resp = await client.get("/api/v2/auth/zhihu/callback?authorization_code=auth_code_xyz")
        assert cb_resp.status_code == 302
        loc = cb_resp.headers["location"]
        assert loc.startswith("/v2/archives?")
        cb_qs = parse_qs(urlsplit(loc).query)
        assert cb_qs["auth_login"] == ["zhihu"]
        assert cb_qs["claimed"] == ["1"]
        # 令牌与密钥绝对不能出现在回跳 URL 中
        assert "secret-oauth-token-123" not in loc
        assert "test-app-secret-key" not in loc
        assert "lks_sid" in client.cookies
        assert "lks_oauth_tx" not in client.cookies
        assert client.cookies["lks_anon"] != old_anon

        # 4. 校验传给知乎的换取 Token 与用户信息请求完全符合官方契约
        assert upstream_requests[0]["method"] == "POST"
        assert upstream_requests[0]["url"] == "https://openapi.zhihu.com/access_token"
        assert upstream_requests[0]["data"] == {
            "app_id": "test-app-id",
            "app_key": "test-app-secret-key",
            "grant_type": "authorization_code",
            "redirect_uri": "https://example.com/api/v2/auth/zhihu/callback",
            "code": "auth_code_xyz",
        }
        assert upstream_requests[1]["method"] == "GET"
        assert upstream_requests[1]["url"] == "https://openapi.zhihu.com/user"
        assert upstream_requests[1]["headers"]["Authorization"] == "Bearer secret-oauth-token-123"

        # 5. 验证 /auth/me 不泄露 OAuth token 且完整返回基础信息，游客存档已认领
        me_after = (await client.get("/api/v2/auth/me")).json()
        assert me_after["authenticated"] is True
        assert me_after["user"]["nickname"] == "知乎旅人一号"
        assert me_after["user"]["auth_source"] == "zhihu"
        assert me_after["user"]["avatar_url"] == "https://picx.zhimg.com/avatar1.jpg"
        assert me_after["user"]["headline"] == "热爱互动叙事"
        assert "secret-oauth-token-123" not in str(me_after)
        user_id = me_after["user"]["id"]

        runs = (await client.get("/api/v2/stories")).json()["runs"]
        assert [r["run_id"] for r in runs] == [run_id]

        # 6. 数据库里 int64 uid 必须无损作为字符串 subject 保存，且 OAuth token 已落服务端表
        sid_hash = hashlib.sha256(client.cookies["lks_sid"].encode()).hexdigest()
        with sqlite3.connect(str(IDENTITIES._connect().execute("PRAGMA database_list").fetchone()[2])) as db:
            subj_row = db.execute(
                "SELECT subject FROM v2_auth_identities WHERE user_id = ? AND provider = 'zhihu'",
                (user_id,),
            ).fetchone()
            assert subj_row is not None and subj_row[0] == "969570047710216203"
            tok_row = db.execute(
                "SELECT access_token FROM v2_oauth_tokens WHERE session_token_hash = ?",
                (sid_hash,),
            ).fetchone()
            assert tok_row is not None and tok_row[0] == "secret-oauth-token-123"

        # 7. 同一 transaction cookie 不可重放
        replay_resp = await client.get("/api/v2/auth/zhihu/callback?authorization_code=auth_code_xyz")
        assert replay_resp.status_code == 302
        assert "auth_error=ZHIHU_OAUTH_STATE_INVALID" in replay_resp.headers["location"]

        # 8. 退出登录后撤销会话并清除 OAuth Token 与故事访问权限
        assert (await client.post("/api/v2/auth/logout")).status_code == 200
        assert "lks_sid" not in client.cookies
        assert (await client.get("/api/v2/auth/me")).json()["authenticated"] is False
        assert (await client.get("/api/v2/stories")).json()["runs"] == []
        with sqlite3.connect(str(core_api._RUNS.db_path)) as db:
            assert (
                db.execute("SELECT 1 FROM v2_oauth_tokens WHERE session_token_hash = ?", (sid_hash,)).fetchone()
                is None
            )


@pytest.mark.asyncio
async def test_zhihu_oauth_relogin_reuses_same_user_and_rejects_bad_state_or_200_error(
    oauth_app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile_version = {"nick": "新昵称", "code": 0, "user_payload": None}

    class _Resp:
        def __init__(self, payload: dict):
            self.status_code = 200
            self._payload = payload

        def json(self) -> dict:
            return self._payload

    class _Client:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def post(self, _url: str, **_kwargs):
            return _Resp({"access_token": "tok-2", "token_type": "Bearer", "expires_in": 3600})

        async def get(self, _url: str, **_kwargs):
            if profile_version["user_payload"] is not None:
                return _Resp(profile_version["user_payload"])
            return _Resp({
                "uid": 100200300,
                "fullname": profile_version["nick"],
                "avatar_path": "https://picx.zhimg.com/v2.jpg",
            })

    monkeypatch.setattr(zhihu_oauth.httpx, "AsyncClient", lambda **kwargs: _Client(**kwargs))

    async with AsyncClient(transport=ASGITransport(app=oauth_app), base_url="https://example.com") as client:
        # 带上合法站内 next 与匹配 state（标准 OAuth 模式 + code 参数）
        r1 = await client.get("/api/v2/auth/zhihu/login?next=%2Fv2%2Fcommunity")
        state1 = parse_qs(urlsplit(r1.headers["location"]).query)["state"][0]
        cb1 = await client.get(f"/api/v2/auth/zhihu/callback?code=c1&state={state1}")
        assert cb1.headers["location"] == "/v2/community?auth_login=zhihu"
        uid1 = (await client.get("/api/v2/auth/me")).json()["user"]["id"]
        await client.post("/api/v2/auth/logout")

        # 改名后第二次登录，必须复用同一个本地 user.id 并更新昵称
        profile_version["nick"] = "改名后昵称"
        r2 = await client.get("/api/v2/auth/zhihu/login")
        state2 = parse_qs(urlsplit(r2.headers["location"]).query)["state"][0]
        await client.get(f"/api/v2/auth/zhihu/callback?authorization_code=c2&state={state2}")
        me2 = (await client.get("/api/v2/auth/me")).json()
        assert me2["user"]["id"] == uid1
        assert me2["user"]["nickname"] == "改名后昵称"

        # 伪造不匹配 state 必须拒绝且不得覆盖当前会话
        await client.get("/api/v2/auth/zhihu/login")
        bad_state = await client.get("/api/v2/auth/zhihu/callback?authorization_code=c3&state=forged")
        assert "auth_error=ZHIHU_OAUTH_STATE_MISMATCH" in bad_state.headers["location"]

        # HTTP 200 但业务 code=404 ("User don't exist") 必须拒绝建立会话
        await client.post("/api/v2/auth/logout")
        profile_version["user_payload"] = {"code": 404, "data": "User don't exist"}
        r4 = await client.get("/api/v2/auth/zhihu/login")
        state4 = parse_qs(urlsplit(r4.headers["location"]).query)["state"][0]
        bad_user = await client.get(f"/api/v2/auth/zhihu/callback?authorization_code=c4&state={state4}")
        assert "auth_error=ZHIHU_API_ERROR" in bad_user.headers["location"]
        assert (await client.get("/api/v2/auth/me")).json()["authenticated"] is False
