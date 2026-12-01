"""生图供应商选型与路由测试。

2026-11-26：方舟 key 撤除后，生图链路改为智谱可独立撑起——
场景与立绘默认都走免费 cogview-3-flash（cogview-4 可经环境变量升档）；
方舟 key 在位时立绘仍优先方舟原生 RGBA。
"""
from __future__ import annotations

import pytest

from app.modules.media.image.provider import (
    GenRequest,
    SceneRoutingProvider,
    ZhipuProvider,
    resolve_image_roles,
)


class _RecordingProvider:
    """记录收到的请求并按预设抛错或返回。"""

    def __init__(self, name: str, fail: bool = False):
        self.name = name
        self.fail = fail
        self.requests: list[GenRequest] = []

    async def generate(self, req: GenRequest):
        self.requests.append(req)
        if self.fail:
            raise RuntimeError(f"{self.name} down")
        from app.modules.media.image.provider import GenResult

        return GenResult(image_url=f"mock://{self.name}.png", seed=0,
                         provider=self.name, cost_ms=0)


# ---------- resolve_image_roles：key 组合 -> 供应商选型 ----------


@pytest.mark.asyncio
async def test_roles_only_zhipu_enables_free_portrait() -> None:
    """只有智谱 key：立绘用免费模型顶上，场景默认也走免费，不再依赖方舟。"""
    assert resolve_image_roles("zhipu-key", "") == ("zhipu-free", "zhipu")


@pytest.mark.asyncio
async def test_roles_both_keys_prefer_ark_portrait() -> None:
    """双 key 在位：立绘优先方舟原生 RGBA，场景省钱线照走。"""
    assert resolve_image_roles("zhipu-key", "ark-key") == ("ark", "zhipu")


@pytest.mark.asyncio
async def test_roles_only_ark_no_scene_line() -> None:
    """只有方舟：立绘走方舟，场景也回落方舟（scene=None）。"""
    assert resolve_image_roles("", "ark-key") == ("ark", None)


@pytest.mark.asyncio
async def test_roles_no_keys_disables_image_gen() -> None:
    """两把 key 都没有：生图链路整体关闭（None），主 Agent 跳过出图。"""
    assert resolve_image_roles("  ", "") is None


# ---------- SceneRoutingProvider：按 aspect/transparent 路由 ----------


@pytest.mark.asyncio
async def test_scene_request_routes_to_zhipu() -> None:
    scene = _RecordingProvider("zhipu")
    portrait = _RecordingProvider("portrait")
    router = SceneRoutingProvider(portrait, scene)
    result = await router.generate(GenRequest(prompt="黄昏办公室", aspect="16:9"))
    assert result.provider == "zhipu"
    assert len(scene.requests) == 1 and not portrait.requests


@pytest.mark.asyncio
async def test_portrait_request_routes_to_portrait_provider() -> None:
    scene = _RecordingProvider("zhipu")
    portrait = _RecordingProvider("portrait")
    router = SceneRoutingProvider(portrait, scene)
    result = await router.generate(
        GenRequest(prompt="少女立绘", aspect="3:4", transparent=True)
    )
    assert result.provider == "portrait"
    assert len(portrait.requests) == 1 and not scene.requests


@pytest.mark.asyncio
async def test_scene_failure_falls_back_to_portrait_provider() -> None:
    """场景供应商挂了回落立绘供应商，出图链路不中断。"""
    scene = _RecordingProvider("zhipu", fail=True)
    portrait = _RecordingProvider("portrait")
    router = SceneRoutingProvider(portrait, scene)
    result = await router.generate(GenRequest(prompt="雨夜街道", aspect="16:9"))
    assert result.provider == "portrait"


# ---------- ZhipuProvider：模型可选、payload 正确 ----------


@pytest.mark.asyncio
async def test_zhipu_free_model_for_portrait() -> None:
    """免费模型 cogview-3-flash 用于立绘：默认模型是 cogview-4，可显式覆盖。"""
    paid = ZhipuProvider(api_key="k")
    free = ZhipuProvider(api_key="k", model="cogview-3-flash")
    assert paid.model == "cogview-4"
    assert free.model == "cogview-3-flash"


@pytest.mark.asyncio
async def test_zhipu_sizes_cover_portrait_and_scene() -> None:
    """免费模型官方尺寸集覆盖立绘 864x1152 与场景 1344x768（2026-11-26 文档核实）。"""
    p = ZhipuProvider(api_key="k")
    assert p.ASPECT_SIZE["3:4"] == "864x1152"
    assert p.ASPECT_SIZE["16:9"] == "1344x768"
