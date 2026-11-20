# -*- coding: utf-8 -*-
"""
文生图适配层 provider.py
ImageProvider 统一接口 + Mock 实现（无 key 可跑）+ 真实实现骨架
"""
from dataclasses import dataclass
import asyncio
import hashlib
import os


@dataclass
class GenRequest:
    prompt: str
    negative_prompt: str = ""
    aspect: str = "3:4"        # 立绘 3:4，场景 16:9
    seed: int | None = None
    transparent: bool = False  # 立绘 true，场景 false
    key: str = ""              # 缓存键（由上层资产服务填）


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


class HTTPProvider(ImageProvider):
    """豆包 / 火山方舟 Ark 文生图 Provider（OpenAI 兼容接口）

    支持透明背景直出（background=transparent → RGBA），无需 rembg 抠图。
    生成的图 URL 有 24 小时时效，故下载保存到本地 public/assets。
    """
    ARK_BASE = "https://ark.cn-beijing.volces.com/api/v3"
    DEFAULT_IMAGE_MODEL = "doubao-seedream-5-5-261028"
    ASPECT_SIZE = {"3:4": "1024x1365", "16:9": "1365x768", "1:1": "1024x1024"}

    def __init__(self, api_key: str | None = None,
                 model: str | None = None,
                 base_url: str | None = None):
        # key / model / base_url 均优先读参数或环境变量，不硬编码死值
        self.api_key = api_key or os.environ.get("ARK_API_KEY")
        self.model = (
            (model or "").strip()
            or os.environ.get("ARK_IMAGE_MODEL", "").strip()
            or self.DEFAULT_IMAGE_MODEL
        )
        self.base_url = (
            (base_url or "").strip()
            or os.environ.get("ARK_BASE_URL", "").strip()
            or self.ARK_BASE
        ).rstrip("/")

    async def generate(self, req: GenRequest) -> GenResult:
        if not self.api_key:
            raise RuntimeError("未配置 API key")

        import httpx

        payload = {
            "model": self.model,
            "prompt": req.prompt,
            "size": self.ASPECT_SIZE.get(req.aspect, "1024x1024"),
            # 立绘透明背景直出，场景不透明
            "background": "transparent" if req.transparent else "opaque",
            "watermark": False,
        }
        if req.seed is not None:
            payload["seed"] = req.seed
        headers = {"Authorization": f"Bearer {self.api_key}"}

        async with httpx.AsyncClient(timeout=180) as client:
            r = await client.post(
                f"{self.base_url}/images/generations", json=payload, headers=headers
            )
            r.raise_for_status()
            data = r.json()
            url = data["data"][0]["url"]

            # 下载保存（URL 有时效），文件名 = 内容哈希，天然去重
            img_bytes = (await client.get(url)).content
            h = hashlib.md5(img_bytes).hexdigest()[:16]
            fmt = data["data"][0].get("output_format", "png")
            path = f"public/assets/{h}.{fmt}"
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(img_bytes)

            return GenResult(
                image_url=f"/{path}", seed=req.seed or 0,
                provider="ark", cost_ms=0,
            )
