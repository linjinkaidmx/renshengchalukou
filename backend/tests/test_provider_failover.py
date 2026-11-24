from __future__ import annotations

import json
import re

import httpx
import pytest

from app.config import EngineSettings, get_settings
from app.core.llm_gateway import LLMCallError, LLMGateway


def test_provider_pool_order_and_multiple_keys() -> None:
    settings = EngineSettings(
        zhihu_access_secret="zhida-key-1",
        zhihu_access_secrets="zhida-key-2;zhida-key-1",
        ark_api_key="ark-key-1",
        ark_api_keys="ark-key-2;ark-key-1",
        ark_model="ark-deployment",
        deepseek_api_key="deepseek-key",
    )

    assert settings.zhihu_api_keys == ("zhida-key-1", "zhida-key-2")
    assert [(item.provider, item.api_key) for item in settings.llm_endpoints] == [
        ("zhida", "zhida-key-1"),
        ("zhida", "zhida-key-2"),
        ("ark", "ark-key-1"),
        ("ark", "ark-key-2"),
        ("deepseek", "deepseek-key"),
    ]


def test_provider_order_can_be_changed_and_legacy_ark_env_is_supported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_PROVIDER", "ark")
    monkeypatch.setenv("AI_API_KEY", "legacy-ark-key")
    monkeypatch.setenv("AI_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3")
    monkeypatch.setenv("AI_MODEL", "legacy-ark-model")
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "ark,zhida")
    monkeypatch.setenv("ZHIHU_ACCESS_SECRET", "zhida-key")
    monkeypatch.delenv("ARK_API_KEY", raising=False)
    monkeypatch.delenv("ARK_MODEL", raising=False)

    settings = get_settings()
    assert settings.llm_endpoints[0].provider == "ark"
    assert settings.llm_endpoints[0].api_key == "legacy-ark-key"
    assert settings.llm_endpoints[0].model == "legacy-ark-model"
    assert settings.llm_endpoints[1].provider == "zhida"


def test_zhida_payload_uses_only_documented_fields() -> None:
    gateway = LLMGateway(
        EngineSettings(
            strict_llm=True,
            zhihu_access_secret="zhida-key",
            ark_api_key="ark-key",
            ark_model="ark-deployment",
        )
    )
    payload = gateway._build_payload(
        system="system",
        user="user",
        temperature=0.2,
        max_tokens=900,
        json_mode=True,
        stream=True,
        disable_thinking=True,
        provider="zhida",
        model="zhida-fast-1p5",
    )

    assert set(payload) == {"model", "messages", "stream"}
    assert payload["model"] == "zhida-fast-1p5"
    assert payload["stream"] is True


class _FakeResponse:
    def __init__(self, status_code: int, payload: dict, text: str = "") -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = text or json.dumps(payload, ensure_ascii=False)
        self.is_error = status_code >= 400

    def json(self) -> dict:
        return self._payload


class _FakePostClient:
    def __init__(self, calls: list[dict], **_kwargs) -> None:
        self.calls = calls

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def post(self, url: str, *, headers: dict, json: dict):
        self.calls.append({"url": url, "headers": headers, "json": json})
        if "developer.zhihu.com" in url:
            return _FakeResponse(200, {"Code": 30002, "Message": "quota exhausted"})
        return _FakeResponse(
            200,
            {"choices": [{"message": {"content": "ARK_OK 30002"}, "finish_reason": "stop"}]},
        )


@pytest.mark.asyncio
async def test_non_streaming_zhida_quota_falls_back_to_ark(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict] = []
    monkeypatch.setattr("app.core.llm_gateway.httpx.AsyncClient", lambda **kwargs: _FakePostClient(calls, **kwargs))
    gateway = LLMGateway(
        EngineSettings(
            strict_llm=True,
            zhihu_access_secret="zhida-key",
            ark_api_key="ark-key",
            ark_model="ark-deployment",
        )
    )

    result = await gateway._post_completion(
        system="system",
        user="user",
        temperature=0.3,
        max_tokens=200,
        json_mode=True,
    )

    assert result["choices"][0]["message"]["content"] == "ARK_OK 30002"
    assert len(calls) == 2
    assert calls[0]["url"] == "https://developer.zhihu.com/v1/chat/completions"
    assert calls[0]["headers"]["Authorization"] == "Bearer zhida-key"
    assert re.fullmatch(r"\d{10}", calls[0]["headers"]["X-Request-Timestamp"])
    assert set(calls[0]["json"]) == {"model", "messages"}
    assert calls[1]["url"] == "https://ark.cn-beijing.volces.com/api/v3/chat/completions"
    assert calls[1]["headers"]["Authorization"] == "Bearer ark-key"


@pytest.mark.asyncio
async def test_non_retryable_bad_request_does_not_switch_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict] = []

    class BadRequestClient(_FakePostClient):
        async def post(self, url: str, *, headers: dict, json: dict):
            self.calls.append({"url": url, "headers": headers, "json": json})
            return _FakeResponse(400, {"error": {"code": "invalid_request_error", "message": "bad input"}})

    monkeypatch.setattr("app.core.llm_gateway.httpx.AsyncClient", lambda **kwargs: BadRequestClient(calls, **kwargs))
    gateway = LLMGateway(
        EngineSettings(
            strict_llm=True,
            zhihu_access_secret="zhida-key",
            ark_api_key="ark-key",
            ark_model="ark-deployment",
        )
    )

    with pytest.raises(LLMCallError, match="zhida"):
        await gateway._post_completion(
            system="system", user="user", temperature=0.2, max_tokens=100
        )
    assert len(calls) == 1


class _FakeStreamResponse:
    def __init__(self, status_code: int, lines: list[str] | None = None) -> None:
        self.status_code = status_code
        self.lines = lines or []
        self.is_error = status_code >= 400

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def aread(self) -> bytes:
        assert self.status_code >= 400, "Successful streams must not be read to completion before yielding"
        return b"quota exhausted"

    async def aiter_lines(self):
        for line in self.lines:
            yield line


class _FakeStreamClient:
    def __init__(self, calls: list[str], **_kwargs) -> None:
        self.calls = calls

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    def stream(self, method: str, url: str, *, headers: dict, json: dict):
        self.calls.append(url)
        if "developer.zhihu.com" in url:
            return _FakeStreamResponse(429)
        return _FakeStreamResponse(
            200,
            [
                'data: {"choices":[{"delta":{"content":"ARK_STREAM_OK"},"finish_reason":null}]}',
                'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}',
                "data: [DONE]",
            ],
        )


@pytest.mark.asyncio
async def test_streaming_zhida_quota_falls_back_before_first_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    monkeypatch.setattr("app.core.llm_gateway.httpx.AsyncClient", lambda **kwargs: _FakeStreamClient(calls, **kwargs))
    gateway = LLMGateway(
        EngineSettings(
            strict_llm=True,
            zhihu_access_secret="zhida-key",
            ark_api_key="ark-key",
            ark_model="ark-deployment",
        )
    )

    chunks = [chunk async for chunk in gateway.stream_text("system", "user", require_complete=True)]
    assert chunks == ["ARK_STREAM_OK"]
    assert calls == [
        "https://developer.zhihu.com/v1/chat/completions",
        "https://ark.cn-beijing.volces.com/api/v3/chat/completions",
    ]


@pytest.mark.asyncio
async def test_zhihu_search_rotates_keys_and_sends_timestamp(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core import search_agent

    settings = EngineSettings(
        zhihu_access_secret="zhihu-search-key-1",
        zhihu_access_secrets="zhihu-search-key-2",
    )
    monkeypatch.setattr(search_agent, "get_settings", lambda: settings)
    calls: list[dict] = []

    class SearchClient:
        def __init__(self, **_kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def post(self, url: str, *, json: dict, headers: dict):
            calls.append({"url": url, "json": json, "headers": headers})
            if headers["Authorization"] == "Bearer zhihu-search-key-1":
                return _FakeResponse(200, {"code": 30002, "message": "quota exhausted"})
            return _FakeResponse(
                200,
                {"code": 0, "data": {"items": [{"id": "123", "title": "真实经历", "content": "正文"}]}},
            )

    monkeypatch.setattr(httpx, "AsyncClient", SearchClient)
    result = await search_agent._search_open_api(["测试检索"], 5)

    assert len(calls) == 2
    assert calls[0]["headers"]["Authorization"] == "Bearer zhihu-search-key-1"
    assert calls[1]["headers"]["Authorization"] == "Bearer zhihu-search-key-2"
    assert re.fullmatch(r"\d{10}", calls[1]["headers"]["X-Request-Timestamp"])
    assert result[0]["id"] == "123"


@pytest.mark.asyncio
async def test_ark_key_pool_rotates_before_leaving_the_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict] = []

    class MultiArkClient(_FakePostClient):
        async def post(self, url: str, *, headers: dict, json: dict):
            self.calls.append({"url": url, "headers": headers, "json": json})
            if headers["Authorization"] == "Bearer ark-key-1":
                return _FakeResponse(429, {"error": {"code": "rate_limit_exceeded"}})
            return _FakeResponse(
                200,
                {"choices": [{"message": {"content": "ARK_SECOND_KEY_OK"}, "finish_reason": "stop"}]},
            )

    monkeypatch.setattr(
        "app.core.llm_gateway.httpx.AsyncClient",
        lambda **kwargs: MultiArkClient(calls, **kwargs),
    )
    gateway = LLMGateway(
        EngineSettings(
            strict_llm=True,
            llm_provider_order="ark,zhida",
            ark_api_key="ark-key-1",
            ark_api_keys="ark-key-2",
            ark_model="ark-deployment",
        )
    )
    result = await gateway._post_completion(
        system="system", user="user", temperature=0.2, max_tokens=100
    )

    assert result["choices"][0]["message"]["content"] == "ARK_SECOND_KEY_OK"
    assert [call["headers"]["Authorization"] for call in calls] == [
        "Bearer ark-key-1",
        "Bearer ark-key-2",
    ]


@pytest.mark.asyncio
async def test_stream_does_not_switch_after_partial_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    class MidStreamErrorResponse(_FakeStreamResponse):
        async def aiter_lines(self):
            yield 'data: {"choices":[{"delta":{"content":"PARTIAL"},"finish_reason":null}]}'
            raise httpx.ReadError("connection dropped after first token")

    class MidStreamErrorClient(_FakeStreamClient):
        def stream(self, method: str, url: str, *, headers: dict, json: dict):
            self.calls.append(url)
            return MidStreamErrorResponse(200)

    monkeypatch.setattr(
        "app.core.llm_gateway.httpx.AsyncClient",
        lambda **kwargs: MidStreamErrorClient(calls, **kwargs),
    )
    gateway = LLMGateway(
        EngineSettings(
            strict_llm=True,
            zhihu_access_secret="zhida-key",
            ark_api_key="ark-key",
            ark_model="ark-deployment",
        )
    )

    with pytest.raises(LLMCallError, match="不能切换"):
        _ = [chunk async for chunk in gateway.stream_text("system", "user", require_complete=True)]
    assert calls == ["https://developer.zhihu.com/v1/chat/completions"]
