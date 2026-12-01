"""批次3测试：出图装配开关 + 增量定妆 + 资产落库契约。

不真调文生图供应商，只守住：
- 未配置 ENABLE_IMAGE_GEN 时默认走本地静态库（library-first），ENABLE_IMAGE_GEN=true 缺 key 自动降级本地库，显式设 false/0/off 时返回 None
- 增量定妆按 person_id 锁定、复用已有定妆、种子稳定
- 节点资产模型能存多背景 + 立绘 + 状态
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.common.deps import _build_image_gen
from app.modules.story.service import MainAgent
from app.modules.story.models import (
    AppearanceProfile,
    CharacterVisual,
    Ledger,
    PersonRecord,
    StoryRun,
    VisualAsset,
)
from app.modules.media.image.entry import CharacterProfile


def test_image_gen_defaults_to_library_first(monkeypatch):
    monkeypatch.delenv("ENABLE_IMAGE_GEN", raising=False)
    monkeypatch.delenv("ARK_API_KEY", raising=False)
    monkeypatch.delenv("ZHIPU_API_KEY", raising=False)
    gen = _build_image_gen()
    assert gen is not None
    assert gen.is_library_only is True
    assert getattr(gen, "portrait_library", None) is not None
    assert getattr(gen, "scene_library", None) is not None


def test_image_gen_explicitly_disabled(monkeypatch):
    for val in ("false", "0", "off"):
        monkeypatch.setenv("ENABLE_IMAGE_GEN", val)
        assert _build_image_gen() is None


def test_image_gen_falls_back_to_library_without_any_key(monkeypatch):
    """ENABLE_IMAGE_GEN=true 但 ARK 与 ZHIPU 两把 key 都缺失时，自动降级为纯本地静态库而非关停出图。"""
    monkeypatch.setenv("ENABLE_IMAGE_GEN", "true")
    monkeypatch.delenv("ARK_API_KEY", raising=False)
    monkeypatch.delenv("ZHIPU_API_KEY", raising=False)
    gen = _build_image_gen()
    assert gen is not None
    assert gen.is_library_only is True


def test_image_gen_enabled_with_zhipu_only(monkeypatch):
    """只有智谱 key：生图链路照常装配（立绘走免费模型顶上）。"""
    monkeypatch.setenv("ENABLE_IMAGE_GEN", "true")
    monkeypatch.delenv("ARK_API_KEY", raising=False)
    monkeypatch.setenv("ZHIPU_API_KEY", "zp-test-key")
    gen = _build_image_gen()
    assert gen is not None
    provider = getattr(getattr(gen, "service", None), "provider", None)
    assert provider is not None
    # 立绘 provider 应是智谱免费模型（非方舟）
    assert getattr(provider.portrait_provider, "model", "") == "cogview-3-flash"
    # 场景 provider 默认也是免费模型（2026-11-26 起场景默认 cogview-3-flash）
    assert getattr(provider.scene_provider, "model", "") == "cogview-3-flash"


def test_incremental_visual_locked_by_person_id():
    run = StoryRun(run_id="r1")
    p = PersonRecord(person_id="p-a", name="甲", role="protagonist",
                     appearance=AppearanceProfile(hairstyle="短发", clothing="黑衣"))
    run.ledger = Ledger(persons=[p])
    agent = MainAgent()
    profile = CharacterProfile(character_id="p-a", name="甲", gender="男", appearance="短发")

    agent._ensure_character_visual(run, profile)
    first = p.visual
    assert first is not None and first.portrait_prompt
    assert "短发" in first.portrait_prompt
    assert first.face_seed is not None

    # 第二次调用复用已定妆，不重新生成
    agent._ensure_character_visual(run, profile)
    assert p.visual is first
    assert p.visual.face_seed == first.face_seed


def test_collect_portrait_profiles_falls_back_to_present_characters():
    """character_cards 为空时，台词里出场的配角也要收进生图队列。

    2026-11-26 线上 bug：规则怪谈局房东周予安说话 5 次、present_characters
    也在场，却因为 character_cards 为空而只有主角一张立绘。
    """
    run = StoryRun(run_id="r1")
    hero = PersonRecord(person_id="p-protagonist", name="主角", role="protagonist",
                        appearance=AppearanceProfile(hairstyle="短发"))
    landlord = PersonRecord(person_id="p-landlord", name="房东", role="配角",
                            appearance=AppearanceProfile(hairstyle="灰发"))
    run.ledger = Ledger(persons=[hero, landlord])
    # character_cards 为空；visual_plan.present_characters 两个人都在场
    node = SimpleNamespace(
        character_cards=[],
        visual_plan=SimpleNamespace(present_characters=["p-protagonist", "p-landlord"]),
    )
    agent = MainAgent()
    profiles = agent._collect_portrait_profiles(run, node)
    ids = [p.character_id for p in profiles]
    assert ids == ["p-protagonist", "p-landlord"]
    assert "灰发" in profiles[1].appearance


def test_collect_portrait_profiles_dedupes_card_and_present():
    """character_card 已收录的配角不因 present_characters 兜底而重复生成。"""
    run = StoryRun(run_id="r1")
    hero = PersonRecord(person_id="p-hero", name="主角", role="protagonist",
                        appearance=AppearanceProfile())
    run.ledger = Ledger(persons=[hero])
    card = SimpleNamespace(character_id="p-landlord", name="房东",
                           appearance_hints=["灰发"], age_hint="40多岁")
    node = SimpleNamespace(
        character_cards=[card],
        visual_plan=SimpleNamespace(present_characters=["p-hero", "p-landlord"]),
    )
    agent = MainAgent()
    profiles = agent._collect_portrait_profiles(run, node)
    assert [p.character_id for p in profiles] == ["p-hero", "p-landlord"]


def test_visual_seed_stable_across_instances():
    def seed_for(person_id: str) -> int:
        import hashlib
        return int.from_bytes(hashlib.sha256(person_id.encode("utf-8")).digest()[:4], "big") % 1000000

    assert seed_for("p-a") == seed_for("p-a")
    assert seed_for("p-a") != seed_for("p-b")


def test_asset_model_holds_multi_scene_and_portraits():
    asset = VisualAsset(
        background={"url": "/assets/bg.png", "status": "ready"},
        extra_backgrounds=[{"url": "/assets/bg2.png"}],
        portraits=[{"character_id": "p-a", "url": "/assets/a.png", "slot": "right", "state": "idle"}],
        status="ready",
    )
    dumped = asset.model_dump(mode="json")
    assert len(dumped["extra_backgrounds"]) == 1
    assert VisualAsset.model_validate(dumped).status == "ready"


def test_placeholder_url_is_not_ready(monkeypatch):
    asset = VisualAsset(background={"url": "placeholder://scene:x"}, status="failed")
    assert asset.background["url"].startswith("placeholder://")
    assert asset.status == "failed"


def test_ensure_node_visual_reschedules_and_persists_without_version_collision(tmp_path):
    from app.modules.story.models import Choice, Intent, SceneSpec, StoryNode, VisualPlan
    from app.modules.story.repository import StoryRunStore

    async def _run():
        store = StoryRunStore(db_path=tmp_path / "runs.db")
        calls = {"scenes": 0}

        class FakeImageGen:
            async def ensure_scenes(self, scenes, art_family=""):
                calls["scenes"] += 1
                calls["art_family"] = art_family
                await asyncio.sleep(0.01)
                return [{"url": f"/assets/scenes/{aid}.png", "status": "ready"} for aid, _ in scenes]

            async def ensure_character(self, profile, states):
                return []

        agent = MainAgent(image_gen=FakeImageGen(), on_run_mutated=store.save)
        run = agent.create_run(Intent(theme="恋爱", genre="romance"), entry_mode="direct")
        node = StoryNode(
            node_id="node-1",
            run_id=run.run_id,
            parent_id=None,
            depth=0,
            path_id="root",
            narrative="你站在出租屋门口，屋里亮着一盏灯。\n\n「进来再说吧。」",
            pages=["你站在出租屋门口，屋里亮着一盏灯。\n\n「进来再说吧。」"],
            genre="romance",
            choices=[Choice(choice_id="c1", label="推门进去", hint="看看里面怎么回事")],
            visual_plan=VisualPlan(scenes=[SceneSpec(scene_id="sc1", anchor_id="sc1", place="出租屋", prompt="都市夜色")]),
            visual=VisualAsset(status="pending"),
        )
        run.tree.root_id = node.node_id
        run.tree.current_node_id = node.node_id
        run.tree.add(node)
        agent._mark_entered_node(run, node.node_id)
        store.save(run)

        # 模拟暂停退出并重启后重新打开存档（两次并发打开不重复生图）
        await asyncio.gather(
            agent.ensure_node_visual(run, node),
            agent.ensure_node_visual(run, node),
        )
        pending_task = agent._image_tasks.get((run.run_id, node.node_id))
        if pending_task is not None:
            await pending_task

        assert calls["scenes"] == 1
        # 背景出图要带画风族（romance → photo-cinematic），与立绘同源
        assert calls["art_family"] == "photo-cinematic"
        assert node.visual is not None
        assert node.visual.status == "ready"
        assert node.visual.background == {"url": "/assets/scenes/sc1.png", "status": "ready"}

        # 从全新 StoryRunStore 实例重载，确认图片没有丢失
        reopened = StoryRunStore(db_path=tmp_path / "runs.db").get(run.run_id)
        assert reopened is not None
        reopened_node = reopened.tree.nodes[node.node_id]
        assert reopened_node.visual is not None
        assert reopened_node.visual.status == "ready"
        assert reopened_node.visual.background["url"] == "/assets/scenes/sc1.png"

        history = agent.path_history(reopened)
        assert len(history) == 1
        assert history[0]["genre"] == "romance"
        assert history[0]["visual"]["background"]["url"] == "/assets/scenes/sc1.png"
        assert history[0]["visual_plan"]["scenes"][0]["anchor_id"] == "sc1"

    asyncio.run(_run())


def test_scene_cache_isolated_by_style_key_and_avoids_duplicate_prompt():
    """不同画风指纹产出不同缓存 key 避免跨局串画风，且不会重复叠加「无人物」。"""
    from app.modules.media.image.entry import StoryAssetGenerator
    from app.modules.media.image.provider import MockProvider
    from app.modules.media.image.service import AssetService

    async def _run():
        provider = MockProvider(delay=0.0)
        service = AssetService(provider)
        gen = StoryAssetGenerator(service, style_version=7)
        assert gen._scene_key("天台_夜_雨", style_key="aaa11111", art_family="photo-cinematic") != gen._scene_key(
            "天台_夜_雨", style_key="bbb22222", art_family="photo-cinematic"
        )
        prompt = gen._scene_prompt("16:9宽画幅，画面无人物，空无一人", "photo-cinematic")
        assert prompt.count("无人物") == 2  # 中段去重不额外叠加“，无人物”，仅保留尾部 BG_NEGATIVE_PROMPT

        await gen.ensure_scene("天台_夜_雨", "日系水彩天台，画面无人物", "anime-cel", style_key="aaa11111")
        await gen.ensure_scene("天台_夜_雨", "暗黑悬疑天台，画面无人物", "photo-cinematic", style_key="bbb22222")
        # 相同指纹+画风族+锚点命中缓存，不增加调用
        await gen.ensure_scene("天台_夜_雨", "日系水彩天台，画面无人物", "anime-cel", style_key="aaa11111")
        assert provider.calls == 2

    asyncio.run(_run())


def test_multi_scene_persists_partial_immediately_before_second_scene_and_portraits(tmp_path):
    """多场景节点在首图与立绘完成后必须立即 partial 落库（支持自动进游戏），不等后续场景全部画完。"""
    from app.modules.story.models import Intent, SceneSpec, StoryNode, VisualBible, VisualPlan
    from app.modules.story.repository import StoryRunStore

    async def _run():
        store = StoryRunStore(db_path=tmp_path / "partial.db")
        statuses_seen: list[tuple[str, str, int]] = []
        second_gate = asyncio.Event()

        def recording_save(saved_run: StoryRun):
            store.save(saved_run)
            n = saved_run.tree.nodes.get("node-multi")
            if n and n.visual:
                statuses_seen.append((
                    n.visual.status,
                    str((n.visual.background or {}).get("url") or ""),
                    len(n.visual.portraits or []),
                ))

        class ProgressiveImageGen:
            async def ensure_scene(self, anchor_id, prompt, art_family="", *, style_key="", negative_prompt=""):
                return {"url": f"/assets/{style_key}/{anchor_id}.png", "fit": "cover", "focus": "center"}

            async def ensure_scenes(self, scenes, art_family="", *, style_key="", negative_prompt=""):
                await second_gate.wait()
                return [
                    {"url": f"/assets/{style_key}/{aid}.png", "fit": "cover", "focus": "center"}
                    for aid, _ in scenes
                ]

            async def ensure_portrait(self, profile, state="idle"):
                from app.modules.media.image.entry import Portrait
                return Portrait(character_id=profile.character_id, url=f"/assets/{profile.character_id}_{state}.png", slot="left", state=state)

        agent = MainAgent(image_gen=ProgressiveImageGen(), on_run_mutated=recording_save)
        run = agent.create_run(Intent(theme="都市", genre="realistic"), entry_mode="direct")
        run.visual_bible = VisualBible(art_style="电影感写实", scene_style="电影感空景")
        hero = PersonRecord(person_id="p-hero", name="主角", role="protagonist",
                            appearance=AppearanceProfile(hairstyle="短发"))
        run.ledger = Ledger(persons=[hero])
        node = StoryNode(
            node_id="node-multi",
            run_id=run.run_id,
            parent_id=None,
            depth=0,
            path_id="root",
            narrative="教室里阳光明亮。\n\n傍晚你站在天台吹风。",
            pages=["教室里阳光明亮。", "傍晚你站在天台吹风。"],
            visual_plan=VisualPlan(scenes=[
                SceneSpec(scene_id="sc1", anchor_id="教室_午后", place="教室", page_range=[0, 0], prompt="教室空景"),
                SceneSpec(scene_id="sc2", anchor_id="天台_傍晚", place="天台", page_range=[1, 1], prompt="天台空景"),
            ]),
            visual=VisualAsset(status="pending"),
        )
        run.tree.root_id = node.node_id
        run.tree.current_node_id = node.node_id
        run.tree.add(node)
        store.save(run)

        agent._schedule_image(run, node)
        # 在第二个场景放行之前，主背景和立绘应当已经通过 partial 落库
        for _ in range(40):
            await asyncio.sleep(0.01)
            if any(st == "partial" and url.endswith("/教室_午后.png") and p_cnt == 2 for st, url, p_cnt in statuses_seen):
                break
        assert any(st == "partial" and url.endswith("/教室_午后.png") and p_cnt == 2 for st, url, p_cnt in statuses_seen)

        second_gate.set()
        pending_task = agent._image_tasks.get((run.run_id, node.node_id))
        if pending_task is not None:
            await pending_task

        assert node.visual.status == "ready"
        assert node.visual.extra_backgrounds[0]["url"].endswith("/天台_傍晚.png")
        assert len(node.visual.portraits) == 2

    asyncio.run(_run())


def test_refine_node_scene_prompts_enriches_and_falls_back(monkeypatch):
    """场景视觉精炼能补充环境静物并过滤人物词，且在 LLM 故障时静默回退。"""
    from app.modules.story.models import Intent, SceneSpec, StoryNode, VisualBible, VisualPlan

    class LiveLLM:
        is_live = True

        async def chat_json(self, system, user, **kwargs):
            return {
                "scenes": [{
                    "anchor_id": "场景_abc123",
                    "place": "旧式街角咖啡馆",
                    "time_of_day": "雨夜",
                    "weather": "细雨",
                    "light": "暖黄吊灯微光",
                    "mood": "克制怀旧",
                    "visual_details": "原木吧台，蒙着水雾的玻璃窗，桌上留着你的咖啡杯",
                }]
            }

    async def _run():
        agent = MainAgent(llm=LiveLLM())
        run = agent.create_run(Intent(theme="重逢", genre="romance"), entry_mode="direct")
        run.visual_bible = VisualBible(art_style="水彩", scene_style="水彩环境插画")
        node = StoryNode(
            node_id="n-ref",
            run_id=run.run_id,
            pages=["雨丝打在玻璃窗上，屋里昏暗安静。"],
            visual_plan=VisualPlan(scenes=[
                SceneSpec(scene_id="场景_abc123", anchor_id="场景_abc123", place="", page_range=[0, 0], prompt="旧prompt"),
            ]),
        )
        await agent._refine_node_scene_prompts(run, node)
        scene = node.visual_plan.scenes[0]
        assert scene.place == "旧式街角咖啡馆"
        assert "原木吧台" in scene.prompt
        assert "暖黄吊灯微光" in scene.prompt
        assert run.scene_registry["场景_abc123"]["refined"] is True

        # 验证报错场景静默降级不抛异常
        class BrokenLLM:
            is_live = True
            async def chat_json(self, *args, **kwargs):
                raise RuntimeError("timeout")

        agent2 = MainAgent(llm=BrokenLLM())
        node2 = StoryNode(
            node_id="n-fail",
            run_id=run.run_id,
            pages=["天台的风很大。"],
            visual_plan=VisualPlan(scenes=[
                SceneSpec(scene_id="sc-x", anchor_id="sc-x", place="天台", page_range=[0, 0], prompt="保底天台prompt"),
            ]),
        )
        await agent2._refine_node_scene_prompts(run, node2)
        assert node2.visual_plan.scenes[0].prompt == "保底天台prompt"

    asyncio.run(_run())


def test_prefetch_branch_first_bg_only_draws_first_scene_and_cancels_cleanly(tmp_path):
    """免费场景线在 lookahead 落库后只预画首张背景并存入 partial，切走/清理时能取消未用分支。"""
    from app.modules.story.models import Intent, StoryNode
    from app.modules.story.repository import StoryRunStore
    from app.modules.media.image.provider import ZhipuProvider

    async def _run():
        store = StoryRunStore(db_path=tmp_path / "prefetch_bg.db")
        seen: list[str] = []

        class FreeModelImageGen:
            service = SimpleNamespace(
                provider=SimpleNamespace(scene_provider=ZhipuProvider(api_key="k", model="cogview-3-flash"))
            )

            async def ensure_scene(self, anchor_id, prompt, art_family="", *, style_key="", negative_prompt=""):
                seen.append((anchor_id, art_family))
                await asyncio.sleep(0.01)
                return {"url": f"/assets/{anchor_id}.png", "fit": "cover", "focus": "center"}

        agent = MainAgent(image_gen=FreeModelImageGen(), on_run_mutated=store.save)
        run = agent.create_run(Intent(theme="校园", genre="romance"), entry_mode="direct")
        parent = StoryNode(node_id="root", run_id=run.run_id, parent_id=None, depth=0, path_id="root", narrative="开头")
        child = StoryNode(
            node_id="child-1",
            run_id=run.run_id,
            parent_id="root",
            depth=1,
            path_id="c1",
            narrative="---SCENE:教学楼走廊·黄昏·晴---\n下课铃响了。\n\n---SCENE:操场·夜·阴---\n操场空荡荡的。",
            pages=["---SCENE:教学楼走廊·黄昏·晴---\n下课铃响了。", "---SCENE:操场·夜·阴---\n操场空荡荡的。"],
        )
        run.tree.root_id = "root"
        run.tree.current_node_id = "root"
        run.tree.add(parent)
        run.tree.add(child)
        store.save(run)

        assert agent._should_prefetch_branch_bg() is True
        agent._schedule_branch_bg_prefetch(run, "root", "c1", child)
        task = agent._branch_bg_tasks.get((run.run_id, "root", "c1"))
        assert task is not None
        await task

        # 只画第一张场景，不预画第二张，立绘尚未生成故保持 pending
        assert seen == [("教学楼走廊_黄昏_晴", "photo-cinematic")]
        assert child.visual is not None
        assert child.visual.status == "pending"
        assert child.visual.background["url"] == "/assets/教学楼走廊_黄昏_晴.png"

    asyncio.run(_run())
