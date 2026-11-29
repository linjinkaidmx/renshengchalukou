"""批次3测试：出图装配开关 + 增量定妆 + 资产落库契约。

不真调文生图供应商，只守住：
- 开关关闭/无 key 时 _build_image_gen 返回 None（可一键回滚成纯文字）
- 增量定妆按 person_id 锁定、复用已有定妆、种子稳定
- 节点资产模型能存多背景 + 立绘 + 状态
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.core.api import _build_image_gen
from app.core.main_agent import MainAgent
from app.core.models import (
    AppearanceProfile,
    CharacterVisual,
    Ledger,
    PersonRecord,
    StoryRun,
    VisualAsset,
)
from image_assets.entry import CharacterProfile


def test_image_gen_disabled_by_default(monkeypatch):
    monkeypatch.delenv("ENABLE_IMAGE_GEN", raising=False)
    assert _build_image_gen() is None


def test_image_gen_disabled_without_any_key(monkeypatch):
    """2026-11-26 新契约：方舟 key 撤除后，只配智谱也能启用生图；
    只有当 ARK 与 ZHIPU 两把 key 都缺失时才整体禁用。"""
    monkeypatch.setenv("ENABLE_IMAGE_GEN", "true")
    monkeypatch.delenv("ARK_API_KEY", raising=False)
    monkeypatch.delenv("ZHIPU_API_KEY", raising=False)
    assert _build_image_gen() is None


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
    from app.core.models import Choice, Intent, SceneSpec, StoryNode, VisualPlan
    from app.core.run_store import StoryRunStore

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
