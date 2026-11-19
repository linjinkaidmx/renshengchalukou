# -*- coding: utf-8 -*-
"""
文生图适配层 provider.py
ImageProvider 统一接口 + Mock 实现（无 key 可跑）+ 真实实现骨架
"""
from dataclasses import dataclass
import asyncio
import hashlib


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
    """通用 HTTP 文生图 Provider（配置化，接硅基流动 / 即梦 / 可灵等 OpenAI 兼容接口）

    无 API key 时 raise，由上层资产服务降级为占位图。
    """
    ASPECT_SIZE = {"3:4": "1024x1365", "16:9": "1365x768", "1:1": "1024x1024"}

    def __init__(self, base_url: str = "", api_key: str | None = None,
                 model: str = "stable-diffusion-xl-base-1.0"):
        self.base_url = base_url
        self.api_key = api_key
        self.model = model

    async def generate(self, req: GenRequest) -> GenResult:
        if not self.api_key:
            raise RuntimeError("未配置 API key")

        import httpx
        from .transparent import make_transparent

        payload = {
            "model": self.model,
            "prompt": req.prompt,
            "negative_prompt": req.negative_prompt,
            "image_size": self.ASPECT_SIZE.get(req.aspect, "1024x1024"),
            "seed": req.seed,
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}

        async with httpx.AsyncClient(timeout=120) as client:
            r = await client.post(f"{self.base_url}/v1/images/generations",
                                  json=payload, headers=headers)
            r.raise_for_status()
            data = r.json()
            url = data["data"][0]["url"]

            # 立绘需要透明底：下载 → rembg 抠图 → 上传（上传到对象存储为 TODO）
            if req.transparent:
                img_bytes = (await client.get(url)).content
                tr = await make_transparent(img_bytes)
                if tr.is_transparent:
                    url = self._upload(tr.image_bytes)

            return GenResult(
                image_url=url, seed=req.seed or 0,
                provider="http", cost_ms=0,  # 真实场景由网关耗时填充
            )

    def _upload(self, image_bytes: bytes) -> str:
        """上传到对象存储 / 本地 public/assets，返回可访问 URL（TODO 接实际存储）"""
        # 简单落地到本地，真实场景换对象存储 + CDN
        import hashlib, os
        h = hashlib.md5(image_bytes).hexdigest()[:16]
        path = f"public/assets/{h}.webp"
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(image_bytes)
        return f"/{path}"
