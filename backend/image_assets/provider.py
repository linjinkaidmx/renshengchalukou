# -*- coding: utf-8 -*-
"""
文生图适配层 provider.py
ImageProvider 统一接口 + Mock 实现（无 key 可跑）+ 真实实现骨架
"""
from dataclasses import dataclass
import asyncio
import hashlib
import os
from pathlib import Path


@dataclass
class GenRequest:
    prompt: str
    negative_prompt: str = ""
    aspect: str = "3:4"        # 立绘 3:4，场景 16:9
    seed: int | None = None
    transparent: bool = False  # 立绘 true，场景 false
    key: str = ""              # 缓存键（由上层资产服务填）
    image: str | None = None   # 参考图（本地路径 或 data URI），图生图保持一致性


@dataclass
class GenResult:
    image_url: str
    seed: int
    provider: str
    cost_ms: int
    status: str = "ok"         # ok | placeholder


class ImageProvider:
    """所有文生图厂商都实现这一个接口"""
    async def generate(self, req: GenRequest) -> GenResult:
        raise NotImplementedError


class MockProvider(ImageProvider):
    """本地返回占位图，无 API key 也能跑 CI / 前端联调。

    delay 模拟生成耗时，fail=True 模拟 API 失败，calls 用于验证去重。
    """
    def __init__(self, delay: float = 0.05, fail: bool = False):
        self.delay = delay
        self.fail = fail
        self.calls = 0

    async def generate(self, req: GenRequest) -> GenResult:
        self.calls += 1
        await asyncio.sleep(self.delay)
        if self.fail:
            raise RuntimeError("mock 生成失败")
        h = hashlib.md5(req.prompt.encode()).hexdigest()[:8]
        return GenResult(
            image_url=f"mock://assets/{req.key or h}.png",
            seed=req.seed or 42,
            provider="mock",
            cost_ms=int(self.delay * 1000),
        )


class SceneRoutingProvider(ImageProvider):
    """按用途路由：场景图（16:9 不透明）走便宜供应商，立绘（3:4 透明）走方舟原生 RGBA。

    便宜供应商失败时回落方舟，保证出图链路不中断。
    """
    def __init__(self, portrait_provider: ImageProvider,
                 scene_provider: ImageProvider | None = None):
        self.portrait_provider = portrait_provider
        self.scene_provider = scene_provider

    @property
    def assets_dir(self):
        """立绘走 portrait_provider（Ark），参考图（图生图）的 assets_dir 从其代理。"""
        return getattr(self.portrait_provider, "assets_dir", None)

    async def generate(self, req: GenRequest) -> GenResult:
        if self.scene_provider and req.aspect == "16:9" and not req.transparent:
            try:
                return await self.scene_provider.generate(req)
            except Exception:  # noqa: BLE001 - 便宜供应商挂了回落方舟
                return await self.portrait_provider.generate(req)
        return await self.portrait_provider.generate(req)


class ZhipuProvider(ImageProvider):
    """智谱 CogView 文生图 Provider（场景图省钱线，cogview-4 ¥0.06/张）。

    OpenAI 风格接口，但 size 只支持官方尺寸集（无自定义宽高），
    横图最大 1344x768；前端 object-fit: cover 全屏铺满，够用。
    """
    BASE = "https://open.bigmodel.cn/api/paas/v4"
    ASPECT_SIZE = {"3:4": "864x1152", "16:9": "1344x768", "1:1": "1024x1024"}

    def __init__(self, api_key: str | None = None,
                 model: str = "cogview-4",
                 base_url: str = BASE,
                 assets_dir: str | Path | None = None):
        self.api_key = api_key or os.environ.get("ZHIPU_API_KEY")
        self.model = model
        self.base_url = base_url
        self.assets_dir = Path(assets_dir) if assets_dir is not None else Path("public/assets")
        self.url_prefix = "/assets"

    async def generate(self, req: GenRequest) -> GenResult:
        if not self.api_key:
            raise RuntimeError("未配置智谱 API key")

        import httpx
        import hashlib

        payload = {
            "model": self.model,
            "prompt": req.prompt,
            "size": self.ASPECT_SIZE.get(req.aspect, "1024x1024"),
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}

        async with httpx.AsyncClient(timeout=180) as client:
            r = await client.post(
                f"{self.base_url}/images/generations", json=payload, headers=headers
            )
            r.raise_for_status()
            data = r.json()
            url = data["data"][0]["url"]

            # 下载保存（智谱 URL 也是时效链接），文件名 = 内容哈希，天然去重
            img_bytes = (await client.get(url)).content
            h = hashlib.md5(img_bytes).hexdigest()[:16]
            filename = f"{h}.png"
            self.assets_dir.mkdir(parents=True, exist_ok=True)
            with open(self.assets_dir / filename, "wb") as f:
                f.write(img_bytes)

            return GenResult(
                image_url=f"{self.url_prefix}/{filename}", seed=req.seed or 0,
                provider="zhipu", cost_ms=0,
            )


class HTTPProvider(ImageProvider):
    """豆包 / 火山方舟 Ark 文生图 Provider（OpenAI 兼容接口）

    支持透明背景直出（background=transparent → RGBA），无需 rembg 抠图。
    生成的图 URL 有 24 小时时效，故下载保存到本地 public/assets。
    """
    ARK_BASE = "https://ark.cn-beijing.volces.com/api/v3"
    # 场景图：优先 2048x1280（16:10，贴合 2560x1600 全屏），可用环境变量覆盖。
    # 若 API 拒绝该尺寸，自动回落旧尺寸 1365x768，保证出图不中断。
    SCENE_SIZE = os.environ.get("IMAGE_SCENE_SIZE", "2048x1280")
    SCENE_SIZE_FALLBACK = "1365x768"
    ASPECT_SIZE = {"3:4": "1024x1365", "16:9": SCENE_SIZE, "1:1": "1024x1024"}

    def __init__(self, api_key: str | None = None,
                 model: str = "doubao-seedream-5-5-261028",
                 base_url: str = ARK_BASE,
                 assets_dir: str | Path | None = None):
        # key 从参数或环境变量 ARK_API_KEY 读，不硬编码
        self.api_key = api_key or os.environ.get("ARK_API_KEY")
        self.model = model
        self.base_url = base_url
        # 图片落盘目录：可传绝对路径，避免依赖 uvicorn 的启动 cwd。
        # 默认仍是相对路径 public/assets，保持旧调用行为。
        self.assets_dir = Path(assets_dir) if assets_dir is not None else Path("public/assets")
        # 静态挂载点是 /assets -> backend/public/assets，所以 URL 用 /assets 前缀。
        self.url_prefix = "/assets"

    async def generate(self, req: GenRequest) -> GenResult:
        if not self.api_key:
            raise RuntimeError("未配置 API key")

        import httpx
        import hashlib
        import os

        size = self.ASPECT_SIZE.get(req.aspect, "1024x1024")

        def _payload(s: str) -> dict:
            payload = {
                "model": self.model,
                "prompt": req.prompt,
                "size": s,
                # 立绘透明背景直出，场景不透明
                "background": "transparent" if req.transparent else "opaque",
                "watermark": False,
            }
            if req.seed is not None:
                payload["seed"] = req.seed
            # 图生图：传参考图保持角色一致性（表情差分等）
            if req.image:
                payload["image"] = self._encode_image(req.image)
            return payload

        headers = {"Authorization": f"Bearer {self.api_key}"}

        async with httpx.AsyncClient(timeout=180) as client:
            try:
                r = await client.post(
                    f"{self.base_url}/images/generations", json=_payload(size), headers=headers
                )
                r.raise_for_status()
            except httpx.HTTPStatusError as e:
                # 新场景尺寸被 API 拒绝时回落旧尺寸重试一次（仅场景 16:9）
                if (req.aspect == "16:9" and size != self.SCENE_SIZE_FALLBACK
                        and e.response.status_code < 500 and "size" in e.response.text.lower()):
                    r = await client.post(
                        f"{self.base_url}/images/generations",
                        json=_payload(self.SCENE_SIZE_FALLBACK), headers=headers,
                    )
                    r.raise_for_status()
                else:
                    raise
            data = r.json()
            url = data["data"][0]["url"]

            # 下载保存（URL 有时效），文件名 = 内容哈希，天然去重
            img_bytes = (await client.get(url)).content
            h = hashlib.md5(img_bytes).hexdigest()[:16]
            fmt = data["data"][0].get("output_format", "png")
            filename = f"{h}.{fmt}"
            self.assets_dir.mkdir(parents=True, exist_ok=True)
            with open(self.assets_dir / filename, "wb") as f:
                f.write(img_bytes)

            return GenResult(
                image_url=f"{self.url_prefix}/{filename}", seed=req.seed or 0,
                provider="ark", cost_ms=0,
            )

    @staticmethod
    def _encode_image(image: str) -> str:
        """把参考图转成 data URI（本地路径读文件转 base64；已是 data URI 则原样返回）"""
        if image.startswith("data:"):
            return image
        import base64
        with open(image, "rb") as f:
            b64 = base64.b64encode(f.read()).decode()
        ext = image.rsplit(".", 1)[-1].lower() or "png"
        return f"data:image/{ext};base64,{b64}"
