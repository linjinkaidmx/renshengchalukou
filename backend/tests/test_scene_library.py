"""静态场景背景库（SceneLibrary）与「库优先 + 文生图兜底」集成测试。"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from app.common.deps import _build_image_gen
from app.modules.story.service import MainAgent
from app.modules.story.models import (
    Intent,
    SceneSpec,
    StoryNode,
    VisualAsset,
    VisualBible,
    VisualPlan,
)
from app.modules.media.image.entry import StoryAssetGenerator
from app.modules.media.image.provider import MockProvider
from app.modules.media.image.scene_library import SceneLibrary
from app.modules.media.image.service import AssetService


_BG_FALLBACK_DIR = Path(__file__).resolve().parents[2] / "frontend" / "public" / "bg-fallback"


def test_real_bg_fallback_library_loads_all_58_webp_files():
    """仓库自带 58 张 bg-fallback 背景图（8 主图 + 50 分情景）必须全部真实存在并完成加载。"""
    assert _BG_FALLBACK_DIR.is_dir()
    lib = SceneLibrary(str(_BG_FALLBACK_DIR), url_prefix="/bg-fallback")
    assert len(lib.entries) == 58
    mains = [e for e in lib.entries if e.is_main]
    scenes = [e for e in lib.entries if not e.is_main]
    assert len(mains) == 8
    assert len(scenes) == 50
    for e in scenes:
        assert Path(e.path).is_file()
        assert e.url_path.startswith("/bg-fallback/scenes/")
        assert e.art_family in ("photo-cinematic", "ink-wash")


def test_scene_library_matches_exact_and_synonyms_with_art_family_gate():
    lib = SceneLibrary(str(_BG_FALLBACK_DIR), url_prefix="/bg-fallback")

    # 精确/关键词命中：教室 -> realistic/classroom-afternoon.webp
    cls_entry = lib.match(place="高三教室", time_of_day="午休", genre="realistic", art_family="photo-cinematic")
    assert cls_entry is not None
    assert cls_entry.scene_key == "realistic/classroom-afternoon.webp"

    # 同义词命中：工位 -> realistic/office-dusk.webp
    work_entry = lib.match(place="公司工位", genre="realistic", art_family="photo-cinematic")
    assert work_entry is not None
    assert work_entry.scene_key == "realistic/office-dusk.webp"

    # 水墨族：后山竹林 -> fantasy/bamboo-sword.webp
    bamboo_entry = lib.match(place="宗门后山竹林", genre="fantasy", art_family="ink-wash")
    assert bamboo_entry is not None
    assert bamboo_entry.scene_key == "fantasy/bamboo-sword.webp"

    # 硬隔离：ink-wash 绝不会跨族捞写实教室；anime-cel 库空返回 None
    assert lib.match(place="教室", art_family="ink-wash") is None
    assert lib.match(place="教室", art_family="anime-cel") is None


def test_scene_library_strict_threshold_blocks_mismatch_and_boilerplate_leak():
    lib = SceneLibrary(str(_BG_FALLBACK_DIR), url_prefix="/bg-fallback")

    # 冷门/科幻地点即使 prompt 里含画风锚点词“与水墨仙山背景画风统一”，有 place 时绝不误配“仙山”
    miss = lib.match(
        place="火星基地太空舱",
        prompt="新中式水墨淡彩插画，与水墨仙山背景画风统一，火星基地太空舱",
        genre="fantasy",
        art_family="ink-wash",
    )
    assert miss is None

    # 严重时段冲突：剧情“深夜”vs 库里只有“午后教室”，直接扣分拦截返回 None 走实时夜景生成
    night_classroom = lib.match(
        place="教室",
        time_of_day="深夜",
        genre="realistic",
        art_family="photo-cinematic",
    )
    assert night_classroom is None


def test_main_agent_prefers_library_skips_llm_refine_dedupes_and_falls_back(tmp_path):
    """集成契约：
    1. 命中库图不调文生图 API、不调 LLM 场景精炼；
    2. 同局不同地点（两间写实办公室/工位场景）自动去重不撞同一张库图；
    3. 同一 anchor_id 跨节点锁定复用同一张库图；
    4. 未命中场景（火星太空舱）自动走文生图模型兜底。
    """
    class SpyLLM:
        is_live = True
        calls = 0

        async def chat_json(self, *args, **kwargs):
            self.calls += 1
            return {
                "scenes": [{
                    "anchor_id": "space_pod",
                    "place": "太空舱",
                    "visual_details": "金属舱壁，圆形舷窗",
                }]
            }

    async def _run():
        lib = SceneLibrary(str(_BG_FALLBACK_DIR), url_prefix="/bg-fallback")
        provider = MockProvider(delay=0.0)
        service = AssetService(provider, store=None)
        gen = StoryAssetGenerator(service, style_version=7, scene_library=lib)
        llm = SpyLLM()
        agent = MainAgent(llm=llm, image_gen=gen)

        run = agent.create_run(Intent(theme="职场", genre="realistic"), entry_mode="direct")
        run.visual_bible = VisualBible(art_style="电影感写实")

        node1 = StoryNode(
            node_id="n1",
            run_id=run.run_id,
            pages=["---SCENE:写字楼办公室·傍晚---\n加班灯亮着。", "---SCENE:公司工位·夜---\n工位只剩一盏台灯。", "---SCENE:火星太空舱·凌晨---\n红色警示灯闪烁。"],
            visual_plan=VisualPlan(scenes=[
                SceneSpec(scene_id="s1", anchor_id="office_a", place="办公室", time_of_day="傍晚", page_range=[0, 0], prompt="办公室"),
                SceneSpec(scene_id="s2", anchor_id="office_b", place="写字楼办公室", time_of_day="夜", page_range=[1, 1], prompt="写字楼"),
                SceneSpec(scene_id="s3", anchor_id="space_pod", place="火星太空舱", time_of_day="凌晨", page_range=[2, 2], prompt="火星太空舱"),
            ]),
            visual=VisualAsset(status="pending"),
        )
        await agent._gen_node_assets("n1", [], node1, run)

        # 只有未命中库的 space_pod 会调一次 LLM 精炼和一次文生图 API
        assert llm.calls == 1
        assert provider.calls == 1

        bg0 = node1.visual.background["url"]
        bg1 = node1.visual.extra_backgrounds[0]["url"]
        bg2 = node1.visual.extra_backgrounds[1]["url"]
        assert bg0.startswith("/bg-fallback/scenes/")
        assert bg1.startswith("/bg-fallback/scenes/")
        assert bg0 != bg1  # 同题材下两个办公地点去重，拿到两张不同的图（office-dusk vs office-lit）
        assert bg2.startswith("mock://assets/")
        assert run.scene_assignments["office_a"] != run.scene_assignments["office_b"]

        # 下一章复用相同 anchor_id 时直接锁定原图，不换图也不增 API 调用
        locked_key = run.scene_assignments["office_a"]
        node2 = StoryNode(
            node_id="n2",
            run_id=run.run_id,
            pages=["回到办公室"],
            visual_plan=VisualPlan(scenes=[
                SceneSpec(scene_id="s1b", anchor_id="office_a", place="办公室", page_range=[0, 0], prompt="办公室"),
            ]),
            visual=VisualAsset(status="pending"),
        )
        await agent._gen_node_assets("n2", [], node2, run)
        assert provider.calls == 1
        assert run.scene_assignments["office_a"] == locked_key
        assert node2.visual.background["url"] == bg0

    asyncio.run(_run())


def test_custom_scene_library_autodiscover_and_copy_to_assets(tmp_path):
    """自定义 SCENE_LIBRARY_DIR：支持对象元数据与自动扫描新文件，命中后复制到 /assets/。"""
    lib_dir = tmp_path / "custom_scenes"
    sci_dir = lib_dir / "scenes" / "suspense"
    sci_dir.mkdir(parents=True)
    img1 = sci_dir / "neon-alley.png"
    img2 = sci_dir / "地铁车厢.png"
    img1.write_bytes(b"fake-png-1")
    img2.write_bytes(b"fake-png-2")
    (lib_dir / "manifest.json").write_text(
        json.dumps({
            "genres": {
                "suspense": {
                    "label": "悬疑",
                    "art_family": "photo-cinematic",
                    "scenes": {
                        "neon-alley": {"label": "霓虹雨巷", "keywords": ["霓虹", "夜巷"], "time": ["night"], "weather": ["rain"]},
                    },
                }
            }
        }, ensure_ascii=False),
        encoding="utf-8",
    )

    lib = SceneLibrary(str(lib_dir))
    assert lib.match(place="夜巷", time_of_day="深夜", weather="小雨", art_family="photo-cinematic").scene_key == "suspense/neon-alley.png"
    # 自动扫描未写进 manifest.json 的中文文件名图片
    auto_hit = lib.match(place="地铁车厢", art_family="photo-cinematic")
    assert auto_hit is not None
    assert auto_hit.scene_key == "suspense/地铁车厢.png"

    async def _run():
        assets_dir = tmp_path / "public_assets"
        provider = MockProvider(delay=0.0)
        provider.assets_dir = str(assets_dir)
        gen = StoryAssetGenerator(AssetService(provider), style_version=7, scene_library=lib)
        res = await gen.ensure_scene("a1", "夜巷", "photo-cinematic", place="夜巷", time_of_day="深夜")
        assert res["url"].startswith("/assets/scene_")
        assert res["url"].endswith("_neon-alley.png")
        assert (assets_dir / res["url"].removeprefix("/assets/")).is_file()
        assert provider.calls == 0

    asyncio.run(_run())


def test_build_image_gen_attaches_scene_library(monkeypatch):
    monkeypatch.setenv("ENABLE_IMAGE_GEN", "true")
    monkeypatch.delenv("ARK_API_KEY", raising=False)
    monkeypatch.setenv("ZHIPU_API_KEY", "zp-test")
    monkeypatch.delenv("SCENE_LIBRARY_DIR", raising=False)
    gen = _build_image_gen()
    assert gen is not None
    assert getattr(gen, "scene_library", None) is not None
    assert len(gen.scene_library.entries) == 58


def test_library_only_mode_works_without_any_api_key(monkeypatch):
    """ENABLE_IMAGE_GEN=library / local 无需任何 API key 即可产出立绘与场景图，不触发外网生图。"""
    from app.modules.media.image.entry import CharacterProfile

    monkeypatch.delenv("ZHIPU_API_KEY", raising=False)
    monkeypatch.delenv("ARK_API_KEY", raising=False)
    monkeypatch.delenv("PORTRAIT_LIBRARY_DIR", raising=False)
    monkeypatch.delenv("SCENE_LIBRARY_DIR", raising=False)

    for mode in ("library", "local"):
        monkeypatch.setenv("ENABLE_IMAGE_GEN", mode)
        gen = _build_image_gen()
        assert gen is not None
        assert gen.is_library_only is True
        assert getattr(gen, "portrait_library", None) is not None
        assert getattr(gen, "scene_library", None) is not None

        async def _run():
            profile = CharacterProfile(
                character_id="p_hero",
                name="青衫客",
                gender="男",
                age=24,
                appearance="青衫长袍、佩剑",
                genre="fantasy",
                style="古风仙侠",
                art_family="ink-wash",
            )
            idle = await gen.ensure_portrait(profile, "idle")
            speaking = await gen.ensure_portrait(profile, "speaking")
            scene = await gen.ensure_scene(
                "s1",
                "仙山云海清晨",
                art_family="ink-wash",
                place="仙山云海",
                time_of_day="清晨",
                genre="fantasy",
            )
            assert idle.url.startswith("/assets/")
            assert speaking.url == idle.url
            assert scene["url"].startswith("/bg-fallback/")
            assert gen.service.provider.calls == 0

        asyncio.run(_run())


def test_library_only_scene_fallback_handles_anime_cel_and_unlisted_places(monkeypatch):
    """纯本地模式下：
    1. anime-cel 等暂无专用背景库存的画风族自动兼容回退同题材写实背景；
    2. 未收入精确词表的新地点软降级匹配并跨场景去重，绝不退化为全 placeholder://；
    3. 已有专属库（ink-wash）即使冷门地点也不跨族串出写实图。
    """
    monkeypatch.setenv("ENABLE_IMAGE_GEN", "library")
    monkeypatch.delenv("ZHIPU_API_KEY", raising=False)
    monkeypatch.delenv("ARK_API_KEY", raising=False)
    monkeypatch.delenv("PORTRAIT_LIBRARY_DIR", raising=False)
    monkeypatch.delenv("SCENE_LIBRARY_DIR", raising=False)

    gen = _build_image_gen()
    assert gen is not None and gen.is_library_only is True
    agent = MainAgent(llm=None, image_gen=gen)

    async def _run():
        run = agent.create_run(
            Intent(theme="都市爱情", genre="romance", writing_style="轻小说"),
            entry_mode="direct",
        )
        run.visual_bible = VisualBible(art_style="日漫轻小说感")
        node = StoryNode(
            node_id="n_anime",
            run_id=run.run_id,
            pages=["1", "2", "3", "4", "5", "6"],
            visual_plan=VisualPlan(scenes=[
                SceneSpec(scene_id="s1", anchor_id="a1", place="苏禾租屋", time_of_day="深夜", page_range=[0, 0], prompt="租屋"),
                SceneSpec(scene_id="s2", anchor_id="a2", place="小区便利店", time_of_day="清晨", page_range=[1, 1], prompt="便利店"),
                SceneSpec(scene_id="s3", anchor_id="a3", place="小区门口公交站", time_of_day="清晨", page_range=[2, 2], prompt="公交站"),
                SceneSpec(scene_id="s4", anchor_id="a4", place="机场大巴", time_of_day="清晨", page_range=[3, 3], prompt="机场大巴"),
                SceneSpec(scene_id="s5", anchor_id="a5", place="高速服务区", time_of_day="上午", page_range=[4, 4], prompt="高速服务区"),
                SceneSpec(scene_id="s6", anchor_id="a6", place="机场T2航站楼", time_of_day="上午", page_range=[5, 5], prompt="航站楼"),
            ]),
            visual=VisualAsset(status="pending"),
        )
        await agent._gen_node_assets("n_anime", [], node, run)

        urls = [node.visual.background["url"], *(b["url"] for b in node.visual.extra_backgrounds)]
        assert len(urls) == 6
        assert all(u.startswith("/bg-fallback/scenes/") for u in urls)
        assert len(set(urls)) >= 4
        assert gen.service.provider.calls == 0

        # ink-wash 库非空：纯本地软降级仍严守画风族隔离，只挑 fantasy/ 水墨场景
        fantasy_entry = gen.scene_library.match(
            place="太空星舰舰桥",
            time_of_day="深夜",
            genre="fantasy",
            art_family="ink-wash",
            allow_fallback=True,
        )
        assert fantasy_entry is not None
        assert fantasy_entry.art_family == "ink-wash"
        assert fantasy_entry.scene_key.startswith("fantasy/")

    asyncio.run(_run())


def test_scene_library_dist_fallback_url_prefix(monkeypatch, tmp_path):
    """生产环境只部署 frontend/dist/bg-fallback 时，通过 SCENE_LIBRARY_DIR 指向该目录应自动识别 /bg-fallback 前缀。"""
    import shutil

    dist_bg = tmp_path / "frontend" / "dist" / "bg-fallback"
    shutil.copytree(_BG_FALLBACK_DIR, dist_bg)

    monkeypatch.setenv("ENABLE_IMAGE_GEN", "library")
    monkeypatch.setenv("SCENE_LIBRARY_DIR", str(dist_bg))
    gen = _build_image_gen()
    assert gen is not None
    assert gen.is_library_only is True
    assert gen.scene_library is not None
    assert gen.scene_library.url_prefix == "/bg-fallback"
    assert len(gen.scene_library.entries) == 58
