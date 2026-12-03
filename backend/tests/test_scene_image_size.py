"""HTTPProvider 场景尺寸：默认 2048x1280（16:10 全屏）+ 被拒时回落 1365x768。

2026-11-25：用户屏幕 2560x1600，1365x768 拉伸近 2 倍发糊；Seedream 5.5
官方文档确认自定义宽高合法（总像素 [921600, 4624220]，宽高比 [1/16, 16]）。
"""
from __future__ import annotations

import httpx
import pytest

from app.modules.media.image.provider import GenRequest, HTTPProvider


class _FakeResp:
    def __init__(self, status_code: int, payload: dict, text: str = "") -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = text or str(payload)
        self.is_error = status_code >= 400

    def json(self) -> dict:
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            request = httpx.Request("POST", "https://ark.example/images/generations")
            response = httpx.Response(self.status_code, request=request, text=self.text)
            raise httpx.HTTPStatusError("err", request=request, response=response)


class _FakeClient:
    """第一次按 size 拒绝（400 + size 字样），回落尺寸后成功。"""

    def __init__(self, sizes_rejected: set[str], **_kwargs) -> None:
        self.sizes_rejected = sizes_rejected
        self.calls: list[str] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def post(self, _url: str, *, json: dict, headers: dict):
        size = json["size"]
        self.calls.append(size)
        if size in self.sizes_rejected:
            return _FakeResp(400, {"error": {"message": f"invalid parameter: size {size}"}})
        return _FakeResp(
            200,
            {"data": [{"url": "https://img.example/ok.png", "output_format": "png"}]},
        )

    async def get(self, _url: str):
        class _Img:
            content = b"fake-png-bytes"
        return _Img()


@pytest.mark.asyncio
async def test_scene_default_size_is_2048x1280(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _FakeClient(set())
    monkeypatch.setattr("httpx.AsyncClient", lambda **kwargs: client)
    provider = HTTPProvider(api_key="k")
    await provider.generate(GenRequest(prompt="场景", aspect="16:9", key="k1"))
    assert client.calls == ["2048x1280"]


@pytest.mark.asyncio
async def test_portrait_size_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _FakeClient(set())
    monkeypatch.setattr("httpx.AsyncClient", lambda **kwargs: client)
    provider = HTTPProvider(api_key="k")
    await provider.generate(
        GenRequest(prompt="立绘", aspect="3:4", transparent=True, key="k2")
    )
    assert client.calls == ["1024x1365"]


@pytest.mark.asyncio
async def test_scene_size_falls_back_when_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """API 拒绝新尺寸时必须回落 1365x768 重试，出图不能中断。"""
    client = _FakeClient({"2048x1280"})
    monkeypatch.setattr("httpx.AsyncClient", lambda **kwargs: client)
    provider = HTTPProvider(api_key="k")
    result = await provider.generate(GenRequest(prompt="场景", aspect="16:9", key="k3"))
    assert client.calls == ["2048x1280", "1365x768"]
    assert result.image_url.startswith("/assets/")


@pytest.mark.asyncio
async def test_non_size_400_does_not_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    """与 size 无关的 400 不能触发回落重试。"""
    class _QuotaClient(_FakeClient):
        async def post(self, _url: str, *, json: dict, headers: dict):
            self.calls.append(json["size"])
            return _FakeResp(402, {"error": {"message": "account overdue"}})

    quota_client = _QuotaClient(set())
    monkeypatch.setattr("httpx.AsyncClient", lambda **kwargs: quota_client)
    provider = HTTPProvider(api_key="k")
    with pytest.raises(httpx.HTTPStatusError):
        await provider.generate(GenRequest(prompt="场景", aspect="16:9", key="k4"))
    assert len(quota_client.calls) == 1


# ---------- 场景省钱线：智谱 CogView-4 路由（2026-11-25 成本决策） ----------

from app.modules.media.image.provider import MockProvider, SceneRoutingProvider, ZhipuProvider


@pytest.mark.asyncio
async def test_routing_sends_scenes_to_cheap_provider_and_portraits_to_ark() -> None:
    calls: list[tuple[str, str]] = []

    class _Recorder:
        def __init__(self, name: str):
            self.name = name

        async def generate(self, req):
            calls.append((self.name, req.aspect))
            from app.modules.media.image.provider import GenResult
            return GenResult(image_url="mock://x", seed=1, provider=self.name, cost_ms=0)

    router = SceneRoutingProvider(_Recorder("ark"), _Recorder("zhipu"))
    await router.generate(GenRequest(prompt="场景", aspect="16:9", key="a"))
    await router.generate(GenRequest(prompt="立绘", aspect="3:4", transparent=True, key="b"))
    await router.generate(GenRequest(prompt="立绘16:9异常场景", aspect="16:9", transparent=True, key="c"))
    assert calls == [("zhipu", "16:9"), ("ark", "3:4"), ("ark", "16:9")]


@pytest.mark.asyncio
async def test_routing_falls_back_to_ark_when_cheap_provider_fails() -> None:
    from app.modules.media.image.provider import GenResult

    class _Boom:
        async def generate(self, req):
            raise RuntimeError("zhipu down")

    class _ArkOk:
        async def generate(self, req):
            return GenResult(image_url="mock://ark", seed=1, provider="ark", cost_ms=0)

    router = SceneRoutingProvider(_ArkOk(), _Boom())
    result = await router.generate(GenRequest(prompt="场景", aspect="16:9", key="a"))
    assert result.provider == "ark"


@pytest.mark.asyncio
async def test_zhipu_payload_uses_official_size_set(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    calls: list[dict] = []

    def _tiny_png() -> bytes:
        import io

        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGBA", (8, 8), (255, 255, 255, 255)).save(buf, format="PNG")
        return buf.getvalue()


    class _ZhipuClient:
        def __init__(self, **_kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def post(self, _url: str, *, json: dict, headers: dict):
            calls.append({"json": json, "headers": headers})
            return _FakeResp(200, {"data": [{"url": "https://img.example/zp.png"}]})

        async def get(self, _url: str):
            class _Img:
                # generate 现在会对下载结果做本地后处理（裁水印），必须是真实 PNG
                content = _tiny_png()
            return _Img()

    monkeypatch.setattr("httpx.AsyncClient", lambda **kwargs: _ZhipuClient(**kwargs))
    provider = ZhipuProvider(api_key="zp-key", assets_dir=str(tmp_path / "zp_test"))
    result = await provider.generate(GenRequest(prompt="水墨山门", aspect="16:9", key="k"))
    assert calls[0]["json"]["size"] == "1344x768"
    assert calls[0]["json"]["model"] == "cogview-4"
    assert calls[0]["headers"]["Authorization"] == "Bearer zp-key"
    assert result.image_url.startswith("/assets/")
    assert result.provider == "zhipu"
