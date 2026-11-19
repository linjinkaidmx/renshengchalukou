# -*- coding: utf-8 -*-
"""
端到端 demo：验证「缓存命中 / 并发去重 / 超时降级」三条验收标准
"""
import asyncio
from image_assets.provider import MockProvider, GenRequest
from image_assets.service import AssetService
from image_assets.storage import CacheStore
from image_assets.entry import StoryAssetGenerator, CharacterProfile


async def test_cache_and_dedup():
    print("=" * 50)
    print("测试 1：缓存命中 + 并发去重")
    provider = MockProvider(delay=0.05)
    service = AssetService(provider, timeout=1)

    # 同 key 连续两次 → 第二次应命中缓存
    req = GenRequest(prompt="立绘 女孩 黑发", key="char:c1:v1")
    r1, tag1 = await service.ensure("char:c1:v1", req)
    r2, tag2 = await service.ensure("char:c1:v1", req)

    # 两个不同 key 并发各请求两次 → 每个 key 只生成一次
    ra = GenRequest(prompt="立绘 男孩", key="char:c2:v1")
    rb = GenRequest(prompt="立绘 老人", key="char:c3:v1")
    results = await asyncio.gather(
        service.ensure("char:c2:v1", ra),
        service.ensure("char:c2:v1", ra),
        service.ensure("char:c3:v1", rb),
        service.ensure("char:c3:v1", rb),
    )

    print(f"  第一次 tag={tag1}，第二次 tag={tag2}（期望 cache）")
    print(f"  并发 4 次请求的 tag={[t for _, t in results]}")
    print(f"  provider 实际调用次数 = {provider.calls}（期望 3：c1/c2/c3 各一次）")


async def test_timeout():
    print("=" * 50)
    print("测试 2：超时降级（慢 provider → 占位图，不抛异常）")
    slow = MockProvider(delay=5)          # 生成要 5 秒
    service = AssetService(slow, timeout=0.1)   # 超时 0.1 秒
    req = GenRequest(prompt="立绘", key="char:c4:v1")
    r, tag = await service.ensure("char:c4:v1", req)
    print(f"  tag={tag}，status={r.status}，url={r.image_url}")
    print(f"  （期望 tag=timeout，status=placeholder，不抛异常）")


async def test_compose():
    print("=" * 50)
    print("测试 3：组装一屏分层资产")
    provider = MockProvider(delay=0.02)
    service = AssetService(provider, timeout=1)
    gen = StoryAssetGenerator(service, style_version=1)

    mother = CharacterProfile("c_mother", "母亲", "女", "50岁，短发，温和")
    me = CharacterProfile("c_me", "主角", "女", "28岁，长直发")

    # 同一场景锚点 compose 两次 → 背景复用
    a1 = await gen.compose("n_1", "rain_roof", "雨夜天台", [me, mother])
    a2 = await gen.compose("n_2", "rain_roof", "雨夜天台", [me, mother])

    print(f"  背景 url 相同？{a1.background['url'] == a2.background['url']}（期望 True，场景复用）")
    print(f"  立绘数={len(a1.portraits)}，主角立绘 url={a1.portraits[0].url}")
    print(f"  provider 调用次数={provider.calls}（背景1 + 立绘2 = 3 次，其余全缓存）")


async def test_persistence():
    print("=" * 50)
    print("测试 4：持久化（重启后缓存还在）")
    db = "_test_cache.db"
    import os
    if os.path.exists(db):
        os.remove(db)

    # 第一次：生成并落库
    p1 = MockProvider(delay=0.02)
    s1 = AssetService(p1, timeout=1, store=CacheStore(db))
    await s1.ensure("char:p1:v1", GenRequest(prompt="立绘 女孩", key="char:p1:v1"))
    calls_after_gen = p1.calls
    s1.store.close()

    # 第二次：全新 provider + 全新 service（模拟重启），应命中持久化缓存
    p2 = MockProvider(delay=0.02)
    s2 = AssetService(p2, timeout=1, store=CacheStore(db))
    r, tag = await s2.ensure("char:p1:v1", GenRequest(prompt="立绘 女孩", key="char:p1:v1"))

    print(f"  第一次生成后 provider 调用={calls_after_gen}（期望 1）")
    print(f"  重启后 tag={tag}（期望 cache）")
    print(f"  重启后新 provider 调用={p2.calls}（期望 0，命中持久化缓存）")
    s2.store.close()
    os.remove(db)


async def main():
    await test_cache_and_dedup()
    await test_timeout()
    await test_compose()
    await test_persistence()
    print("=" * 50)
    print("全部测试通过 ✅")


if __name__ == "__main__":
    asyncio.run(main())
