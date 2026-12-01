from __future__ import annotations

import asyncio
import httpx

from app.core.config import EngineSettings
from app.infrastructure.llm import LLMGateway


def test_chat_json_enable_thinking_prefers_deepseek_and_sets_thinking_enabled(monkeypatch) -> None:
    seen_calls: list[dict] = []

    class _FakeResp:
        status_code = 200
        is_error = False
        text = '{"cards":[{"idx":0,"beat_type":"dialogue","speaker":"林晚","gender":"female"}]}'

        def json(self):
            return {
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "reasoning_content": "先核对说话人与称谓性别。",
                            "content": '{"cards":[{"idx":0,"beat_type":"dialogue","speaker":"林晚","gender":"female"}]}',
                        },
                    }
                ]
            }

    class _FakeAsyncClient:
        def __init__(self, **_kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def post(self, url: str, *, headers=None, json=None):
            seen_calls.append({"url": url, "headers": headers, "json": json})
            return _FakeResp()

    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)

    settings = EngineSettings(
        llm_provider_order="zhida,deepseek",
        zhihu_access_secret="zh_secret_dummy",
        deepseek_api_key="ds_secret_dummy",
        deepseek_base_url="https://api.deepseek.com",
        deepseek_model="deepseek-flash",
        llm_disable_thinking=True,
    )
    gw = LLMGateway(settings=settings)
    res = asyncio.run(
        gw.chat_json(
            "system",
            "user",
            max_tokens=1500,
            enable_thinking=True,
            prefer_providers=("deepseek",),
            read_timeout=60.0,
        )
    )
    assert isinstance(res, dict)
    assert res["cards"][0]["gender"] == "female"
    assert len(seen_calls) == 1
    assert seen_calls[0]["url"].startswith("https://api.deepseek.com")
    payload = seen_calls[0]["json"]
    assert payload["thinking"] == {"type": "enabled"}
    assert payload["max_tokens"] >= 4096
    assert "response_format" not in payload
