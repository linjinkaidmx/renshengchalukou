# -*- coding: utf-8 -*-
"""
资产服务 service.py
缓存（内存 + 持久化）+ 并发去重（in-flight 合并）+ 队列限流 + 超时降级
"""
import asyncio
import logging
from .provider import ImageProvider, GenRequest, GenResult

logger = logging.getLogger("image_assets.service")


class AssetService:
    def __init__(self, provider: ImageProvider, timeout: float = 10,
                 max_concurrency: int = 3, store=None):
        self.provider = provider
        self.timeout = timeout
        self._cache: dict[str, GenResult] = {}       # 内存缓存（快）
        self._inflight: dict[str, asyncio.Future] = {}
        self._sem = asyncio.Semaphore(max_concurrency)
        self.store = store                           # 可选持久化（CacheStore）

    async def ensure(self, key: str, req: GenRequest) -> tuple[GenResult, str]:
        # ① 内存缓存命中
        if key in self._cache:
            return self._cache[key], "cache"

        # ② 持久化缓存命中（磁盘/DB，重启不丢）
        if self.store:
            cached = await asyncio.to_thread(self.store.get, key)
            if cached:
                self._cache[key] = cached
                return cached, "cache"

        # ③ 并发去重：同 key 正在生成，等同一个结果
        if key in self._inflight:
            result = await self._inflight[key]
            return result, "merged"

        # ④ 新建生成任务
        req.key = key
        fut = asyncio.get_running_loop().create_future()
        self._inflight[key] = fut
        try:
            result = await asyncio.wait_for(
                self.provider.generate(req), timeout=self.timeout
            )
            self._cache[key] = result
            tag = "generated"
            # 只把成功结果写入持久化（占位图不落库，下次重试）
            if self.store and result.status == "ok":
                await asyncio.to_thread(self.store.set, key, result, req.prompt)
        except asyncio.TimeoutError:
            logger.warning("[image] 生成超时 key=%s（%.0fs）→ 降级占位图", key, self.timeout)
            result = self._placeholder(key)
            tag = "timeout"
        except Exception as exc:  # noqa: BLE001
            logger.warning("[image] 生成失败 key=%s: %s: %s", key, type(exc).__name__, exc)
            result = self._placeholder(key)
            tag = "error"

        if not fut.done():
            fut.set_result(result)
        self._inflight.pop(key, None)
        return result, tag

    async def ensure_batch(self, pairs: list[tuple[str, GenRequest]]) -> list[GenResult]:
        """批量出图（补层一次算多个节点），限流 + 全部返回占位不卡批"""
        async def one(k, r):
            async with self._sem:
                result, _ = await self.ensure(k, r)
            return result
        return await asyncio.gather(*[one(k, r) for k, r in pairs])

    def _placeholder(self, key: str) -> GenResult:
        return GenResult(
            image_url=f"placeholder://{key}",
            seed=0, provider="placeholder", cost_ms=0, status="placeholder",
        )
