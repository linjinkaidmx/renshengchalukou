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
        llm_provider_order="zhida,ark,deepseek",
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
            llm_provider_order="zhida,ark,deepseek",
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


_ZHIDA_HTML_400 = (
    "<!DOCTYPE html>\\n<html>\\n<head><meta charset=\"utf-8\" />"
    "<title>知乎</title></head><body>请求异常</body></html>"
)


@pytest.mark.asyncio
async def test_non_streaming_zhida_html_400_falls_back_to_ark(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """zhida 反爬返回 400 + HTML 错页时必须降级，不能把 HTML 抛给前端。"""
    calls: list[dict] = []

    class Html400Client(_FakePostClient):
        async def post(self, url: str, *, headers: dict, json: dict):
            self.calls.append({"url": url, "headers": headers, "json": json})
            if "developer.zhihu.com" in url:
                return _FakeResponse(400, {}, text=_ZHIDA_HTML_400)
            return _FakeResponse(
                200,
                {"choices": [{"message": {"content": "ARK_OK"}, "finish_reason": "stop"}]},
            )

    monkeypatch.setattr("app.core.llm_gateway.httpx.AsyncClient", lambda **kwargs: Html400Client(calls, **kwargs))
    gateway = LLMGateway(
        EngineSettings(
            strict_llm=True,
            zhihu_access_secret="zhida-key",
            llm_provider_order="zhida,ark,deepseek",
            ark_api_key="ark-key",
            ark_model="ark-deployment",
        )
    )
    result = await gateway._post_completion(
        system="system", user="user", temperature=0.2, max_tokens=100
    )
    assert result["choices"][0]["message"]["content"] == "ARK_OK"
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_streaming_html_400_cascades_to_deepseek(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """zhida 与 ark 都返回 HTML 错页时，流式链路必须一路降级到最终兜底 DeepSeek。"""
    calls: list[str] = []

    class HtmlCascadeClient(_FakeStreamClient):
        def stream(self, method: str, url: str, *, headers: dict, json: dict):
            self.calls.append(url)
            if "developer.zhihu.com" in url or "volces.com" in url:
                return _FakeStreamResponse(400, body=_ZHIDA_HTML_400.encode())
            return _FakeStreamResponse(
                200,
                [
                    'data: {"choices":[{"delta":{"content":"DEEPSEEK_FALLBACK_OK"},"finish_reason":null}]}',
                    'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}',
                    "data: [DONE]",
                ],
            )

    monkeypatch.setattr(
        "app.core.llm_gateway.httpx.AsyncClient", lambda **kwargs: HtmlCascadeClient(calls, **kwargs)
    )
    gateway = LLMGateway(
        EngineSettings(
            strict_llm=True,
            zhihu_access_secret="zhida-key",
            llm_provider_order="zhida,ark,deepseek",
            ark_api_key="ark-key",
            ark_model="ark-deployment",
            deepseek_api_key="deepseek-key",
        )
    )
    chunks = [chunk async for chunk in gateway.stream_text("system", "user", require_complete=True)]
    assert chunks == ["DEEPSEEK_FALLBACK_OK"]
    assert calls == [
        "https://developer.zhihu.com/v1/chat/completions",
        "https://ark.cn-beijing.volces.com/api/v3/chat/completions",
        "https://api.deepseek.com/v1/chat/completions",
    ]


@pytest.mark.asyncio
async def test_html_error_text_never_leaks_to_user(monkeypatch: pytest.MonkeyPatch) -> None:
    """所有供应商都挂时，错误信息也必须是人话，绝不回显 <HTML> 原文。"""
    calls: list[dict] = []

    class AllHtml400Client(_FakePostClient):
        async def post(self, url: str, *, headers: dict, json: dict):
            self.calls.append({"url": url, "headers": headers, "json": json})
            return _FakeResponse(400, {}, text=_ZHIDA_HTML_400)

    monkeypatch.setattr(
        "app.core.llm_gateway.httpx.AsyncClient", lambda **kwargs: AllHtml400Client(calls, **kwargs)
    )
    gateway = LLMGateway(
        EngineSettings(
            strict_llm=True,
            zhihu_access_secret="zhida-key",
            deepseek_api_key="deepseek-key",
        )
    )
    with pytest.raises(LLMCallError) as exc_info:
        await gateway._post_completion(system="system", user="user", temperature=0.2, max_tokens=100)
    assert "<!DOCTYPE" not in exc_info.value.message
    assert "<html" not in exc_info.value.message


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
            llm_provider_order="zhida,ark,deepseek",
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
            llm_provider_order="zhida,ark,deepseek",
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
    def __init__(
        self, status_code: int, lines: list[str] | None = None, body: bytes = b"quota exhausted"
    ) -> None:
        self.status_code = status_code
        self.lines = lines or []
        self.body = body
        self.is_error = status_code >= 400

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def aread(self) -> bytes:
        assert self.status_code >= 400, "Successful streams must not be read to completion before yielding"
        return self.body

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
            llm_provider_order="zhida,ark,deepseek",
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
    """正文已实际放行给用户（超过小缓冲）后再断开，绝不能换供应商拼接半截内容。"""
    calls: list[str] = []
    long_head = "故事开头一直在往下写" * 20  # >140 字，已超出小缓冲放行

    class MidStreamErrorResponse(_FakeStreamResponse):
        async def aiter_lines(self):
            yield f'data: {{"choices":[{{"delta":{{"content":"{long_head}"}},"finish_reason":null}}]}}'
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
            llm_provider_order="zhida,ark,deepseek",
            ark_api_key="ark-key",
            ark_model="ark-deployment",
        )
    )

    with pytest.raises(LLMCallError, match="不能切换"):
        _ = [chunk async for chunk in gateway.stream_text("system", "user", require_complete=True)]
    assert calls == ["https://developer.zhihu.com/v1/chat/completions"]


@pytest.mark.asyncio
async def test_content_filter_refusal_switches_provider_without_leaking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """风控拒答（"抱歉，我无法回答…"+content_filter）必须当空流换供应商重试，
    拒答文本一个字都不能漏给用户——2026-11-25 线上开局 502 实锤场景。"""
    calls: list[str] = []

    class RefusalThenOkClient(_FakeStreamClient):
        def stream(self, method: str, url: str, *, headers: dict, json: dict):
            self.calls.append(url)
            if "developer.zhihu.com" in url:
                return _FakeStreamResponse(
                    200,
                    [
                        'data: {"choices":[{"delta":{"content":"抱歉，我无法回答这个问题。"},"finish_reason":null}]}',
                        'data: {"choices":[{"delta":{},"finish_reason":"content_filter"}]}',
                        "data: [DONE]",
                    ],
                )
            return _FakeStreamResponse(
                200,
                [
                    'data: {"choices":[{"delta":{"content":"REAL_STORY_OK"},"finish_reason":null}]}',
                    'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}',
                    "data: [DONE]",
                ],
            )

    monkeypatch.setattr(
        "app.core.llm_gateway.httpx.AsyncClient",
        lambda **kwargs: RefusalThenOkClient(calls, **kwargs),
    )
    gateway = LLMGateway(
        EngineSettings(
            strict_llm=True,
            zhihu_access_secret="zhida-key",
            llm_provider_order="zhida,ark,deepseek",
            ark_api_key="ark-key",
            ark_model="ark-deployment",
        )
    )

    chunks = [chunk async for chunk in gateway.stream_text("system", "user", require_complete=True)]
    assert chunks == ["REAL_STORY_OK"]
    assert len(calls) == 2  # 拒答后确实换了下一个供应商


@pytest.mark.asyncio
async def test_content_filter_mid_story_still_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """正文写了一半才被风控掐断（缓冲已放行）时保持旧行为：报错、绝不拼接半截内容。"""
    calls: list[str] = []
    long_story = "这是一个很长的故事开头" * 30  # >140 字，超出小缓冲必然已放行

    class MidStoryRefusalClient(_FakeStreamClient):
        def stream(self, method: str, url: str, *, headers: dict, json: dict):
            self.calls.append(url)
            return _FakeStreamResponse(
                200,
                [
                    f'data: {{"choices":[{{"delta":{{"content":"{long_story}"}},"finish_reason":null}}]}}',
                    'data: {"choices":[{"delta":{},"finish_reason":"content_filter"}]}',
                    "data: [DONE]",
                ],
            )

    monkeypatch.setattr(
        "app.core.llm_gateway.httpx.AsyncClient",
        lambda **kwargs: MidStoryRefusalClient(calls, **kwargs),
    )
    gateway = LLMGateway(
        EngineSettings(
            strict_llm=True,
            zhihu_access_secret="zhida-key",
            llm_provider_order="zhida,ark,deepseek",
            ark_api_key="ark-key",
            ark_model="ark-deployment",
        )
    )

    with pytest.raises(LLMCallError, match="提前结束"):
        _ = [chunk async for chunk in gateway.stream_text("system", "user", require_complete=True)]


@pytest.mark.asyncio
async def test_initial_local_corpus_still_fills_when_topic_detection_dies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """主题精判挂掉（LLM 429/风控，topic 判不出）时，本地语料兜底不能全库拒收
    ——旧行为素材恒为 0 → 开局必死（2026-11-25 线上实锤）。"""
    from app.core import search_agent as sa
    from app.core.models import Intent

    settings = EngineSettings(enable_web_fallback=False)
    monkeypatch.setattr(sa, "get_settings", lambda: settings)
    monkeypatch.setattr(sa, "_search_cli", lambda queries, count: [])

    async def no_api(queries, count):
        return []

    monkeypatch.setattr(sa, "_search_open_api", no_api)
    # 主题判定彻底失效：infer_topic 恒 None、偏好主题为空
    monkeypatch.setattr(sa, "infer_topic", lambda *a, **k: None)
    monkeypatch.setattr(sa, "infer_preferred_themes", lambda *a, **k: set())

    intent = Intent(world="realistic", theme="", genre="realistic", keywords=[])
    top, backup, _diag = await sa.search_initial_top3_posts(intent, fetch_count=6, top_k=3)

    sources = [getattr(it, "retrieval_source", "") for it in (list(top) + list(backup))]
    assert "local_corpus" in sources, f"本地兜底必须补位，实际 sources={sources}"

def test_default_provider_order_never_uses_ark_credentials() -> None:
    settings = EngineSettings(
        zhihu_access_secret="zhida-key",
        ark_api_key="ark-key",
        ark_model="ark-deployment",
        deepseek_api_key="deepseek-key",
    )
    assert [item.provider for item in settings.llm_endpoints] == ["zhida", "deepseek"]
    assert [item.provider for item in EngineSettings(
        ark_api_key="ark-key", ark_model="ark-deployment", llm_provider_order=""
    ).llm_endpoints] == []
