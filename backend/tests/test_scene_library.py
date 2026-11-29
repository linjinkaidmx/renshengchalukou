# -*- coding: utf-8 -*-
"""背景场景库（bg-fallback 库优先 + AI 生图兜底）回归测试。

覆盖：
1. manifest 加载：50 张分情景图全部带中文标签与画风族；
2. 场景语义命中：办公室场景命中「黄昏办公室」、医院走廊命中「医院走廊」；
3. 画风族硬门槛：水墨请求绝不返回写实族图；
4. 题材一致加分：语义同时命中多题材图时优先同题材；
5. 语义完全不沾边返回 None → 调用方走 AI 生图兜底；
6. exclude 去重：同一批两个场景命中同图时，第二个换图或走生图；
7. StoryAssetGenerator 装配：ensure_scenes 库优先、未命中走生图、
   ensure_scene 单场景同样库优先；未装配库时行为与旧版一致。
"""
import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from image_assets.entry import GenRequest, StoryAssetGenerator  # noqa: E402
from image_assets.scene_library import SceneLibrary, default_manifest_path  # noqa: E402


def _real_library() -> SceneLibrary:
    manifest = default_manifest_path()
    assert manifest, "bg-fallback manifest 应随仓库分发（frontend 与 backend 副本至少存在一份）"
    return SceneLibrary(manifest)


def test_manifest_shipped_and_loads() -> None:
    lib = _real_library()
    # 8 题材 × 6~7 张分情景图 ≈ 50 张（主背景无中文标签不进匹配池）
    assert len(lib) >= 45, f"场景库分情景图不应少于 45 张，实际 {len(lib)}"
    assert all(e.label for e in lib.entries)
    assert all(e.art_family in ("photo-cinematic", "ink-wash") for e in lib.entries)
    assert all(e.url.startswith("/bg-fallback/scenes/") for e in lib.entries)


def test_backend_manifest_copy_matches_frontend() -> None:
    """兜底副本与单一来源必须内容一致，防复制后漂移。"""
    frontend = BACKEND_DIR.parent / "frontend" / "public" / "bg-fallback" / "manifest.json"
    backend = BACKEND_DIR / "bg_library" / "manifest.json"
    assert backend.is_file(), "backend/bg_library/manifest.json 兜底副本缺失"
    if not frontend.is_file():
        return
    a = json.loads(frontend.read_text(encoding="utf-8"))
    b = json.loads(backend.read_text(encoding="utf-8"))
    assert a == b


def test_office_scene_matches_library_entry() -> None:
    """锚点+场景描述含「办公室」→ 命中含办公室语义的库图。"""
    lib = _real_library()
    hit = lib.match(
        "办公室_黄昏，黄昏办公室，只剩他一个人，白炽灯半明半暗，疲惫氛围",
        genre="realistic", art_family="photo-cinematic",
    )
    assert hit is not None
    assert "办公" in hit.label


def test_hospital_scene_matches_hospital_entry() -> None:
    lib = _real_library()
    hit = lib.match(
        "医院走廊_深夜，深夜医院走廊，消毒水气味，惨白灯光",
        genre="horror", art_family="photo-cinematic",
    )
    assert hit is not None
    assert "医院" in hit.label or "走廊" in hit.label


def test_art_family_hard_gate() -> None:
    """水墨请求（fantasy）绝不返回写实族库图。"""
    lib = _real_library()
    hit = lib.match(
        "办公室_黄昏，黄昏办公室，只剩他一个人",
        art_family="ink-wash",
    )
    assert hit is None or hit.art_family == "ink-wash"


def test_genre_tiebreak_prefers_same_genre() -> None:
    """语义同时命中多题材图时，同题材加分优先（恐怖医院 > 现实医院走廊）。"""
    lib = _real_library()
    hit = lib.match(
        "医院_深夜，深夜废弃医院，走廊尽头，阴暗氛围",
        genre="horror", art_family="photo-cinematic",
    )
    assert hit is not None
    # 命中的必须带医院语义；若 horror 有专用医院图则必须选中它
    if any("医院" in e.label and e.genre == "horror" for e in lib.entries):
        assert hit.genre == "horror"


def test_irrelevant_scene_returns_none() -> None:
    """语义完全不沾边 → None，走 AI 生图兜底，不用不相关背景硬凑。"""
    lib = _real_library()
    hit = lib.match(
        "场景_9f2e1a，量子对撞机内部环形通道，粒子光束交错",
        art_family="photo-cinematic",
    )
    assert hit is None


def test_exclude_dedupes_same_image_in_batch() -> None:
    """exclude 里的 URL 不再返回：同批两场景不会用同一张库图。"""
    lib = _real_library()
    first = lib.match(
        "办公室_黄昏，黄昏办公室，只剩他一个人",
        genre="realistic", art_family="photo-cinematic",
    )
    assert first is not None
    second = lib.match(
        "办公室_加班，深夜办公室，灯还亮着，疲惫氛围",
        genre="realistic", art_family="photo-cinematic",
        exclude={first.url},
    )
    # 要么换一张图，要么没有合适图走生图——绝不能复用同一张
    assert second is None or second.url != first.url


def _make_generator(scene_library, service=None) -> tuple[StoryAssetGenerator, SimpleNamespace]:
    svc = service or SimpleNamespace(
        ensure_batch=asyncio.Queue,  # 占位，测试里会用 stub 覆盖
    )
    return StoryAssetGenerator(svc, style_version=7, scene_library=scene_library), svc


def test_ensure_scenes_library_first_then_ai_fallback() -> None:
    """命中的场景秒回库图 URL；未命中的走 ensure_batch 生图兜底。"""
    lib = _real_library()
    gen, _ = _make_generator(lib)

    calls: list[list[str]] = []

    async def fake_ensure_batch(pairs):
        calls.append([r.prompt for _, r in pairs])
        from image_assets.provider import GenResult
        return [GenResult(image_url=f"/assets/ai-{i}.png", seed=0,
                          provider="mock", cost_ms=0)
                for i, _ in enumerate(pairs)]

    gen.service.ensure_batch = fake_ensure_batch

    scenes = [
        ("办公室_黄昏", "黄昏办公室，只剩他一个人，白炽灯半明半暗"),   # 应命中库图
        ("场景_9f2e1a", "量子对撞机内部环形通道，粒子光束交错"),        # 库里没有 → AI
    ]
    results = asyncio.run(gen.ensure_scenes(scenes, art_family="photo-cinematic",
                                            genre="realistic"))
    assert len(results) == 2
    assert results[0]["url"].startswith("/bg-fallback/scenes/")
    assert results[1]["url"].startswith("/assets/ai-")
    assert len(calls) == 1 and len(calls[0]) == 1, "只有未命中的 1 张走生图"


def test_ensure_scenes_all_hit_never_calls_ai() -> None:
    """全部命中库图时零生图调用（省钱 + 秒回）。"""
    lib = _real_library()
    gen, _ = _make_generator(lib)

    async def fail_ensure_batch(pairs):  # pragma: no cover - 不应被调用
        raise AssertionError("全部命中库图时不应调用生图")

    gen.service.ensure_batch = fail_ensure_batch
    scenes = [
        ("办公室_黄昏", "黄昏办公室，只剩他一个人"),
        ("医院走廊_深夜", "深夜医院走廊，消毒水气味"),
    ]
    results = asyncio.run(gen.ensure_scenes(scenes, art_family="photo-cinematic",
                                            genre="realistic"))
    assert all(r["url"].startswith("/bg-fallback/scenes/") for r in results)


def test_ensure_scene_single_library_hit() -> None:
    """单场景 ensure_scene 同样库优先。"""
    lib = _real_library()
    gen, _ = _make_generator(lib)
    result = asyncio.run(gen.ensure_scene(
        "深夜地铁站", "深夜地铁站台，空无一人，列车灯远去",
        art_family="photo-cinematic", genre="realistic",
    ))
    assert result["url"].startswith("/bg-fallback/scenes/")
    assert result["fit"] == "cover"


def test_ensure_scenes_without_library_behaves_legacy() -> None:
    """未装配场景库（manifest 缺失）时：全部走生图，行为与旧版一致。"""
    gen, _ = _make_generator(None)
    from image_assets.provider import GenResult

    async def fake_ensure_batch(pairs):
        return [GenResult(image_url=f"/assets/ai-{i}.png", seed=0,
                          provider="mock", cost_ms=0)
                for i, _ in enumerate(pairs)]

    gen.service.ensure_batch = fake_ensure_batch
    scenes = [("书房_深夜", "深夜书房，台灯昏黄"), ("客厅", "凌乱客厅，窗帘半拉")]
    results = asyncio.run(gen.ensure_scenes(scenes, art_family="photo-cinematic"))
    assert all(r["url"].startswith("/assets/ai-") for r in results)


def test_ensure_scenes_prompt_still_uses_style_anchor() -> None:
    """兜底生图的 prompt 仍带画风族锚点与负向词（AI 兜底质量不回退）。"""
    lib = _real_library()
    gen, _ = _make_generator(lib)
    prompt = gen._scene_prompt("量子对撞机内部环形通道", "photo-cinematic")
    assert "写实厚涂数字绘画" in prompt
    assert "无人物" in prompt


def test_genrequest_import_used_for_fallback_contract() -> None:
    """兜底路径构造的 GenRequest 保持 16:9 不透明（守契约防回归）。"""
    lib = _real_library()
    gen, _ = _make_generator(lib)

    captured: list[GenRequest] = []

    async def fake_ensure_batch(pairs):
        from image_assets.provider import GenResult
        for _, r in pairs:
            captured.append(r)
        return [GenResult(image_url="/assets/ai.png", seed=0, provider="mock", cost_ms=0)
                for _ in pairs]

    gen.service.ensure_batch = fake_ensure_batch
    asyncio.run(gen.ensure_scenes(
        [("场景_9f2e1a", "量子对撞机内部环形通道")], art_family="photo-cinematic",
    ))
    assert captured and captured[0].aspect == "16:9" and captured[0].transparent is False
