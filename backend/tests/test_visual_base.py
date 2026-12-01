"""批次1测试：视觉数据底座 + 画风定稿 + 分页变短。

守住三条契约：
- 新模型能随存档序列化/反序列化（老存档缺字段也能读）
- 分页参数改成 8~10 页 / 70~110 字
- 画风失败一定走预设模板，绝不抛异常挡开局
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.modules.guide.prompts import build_system_prompt
from app.modules.story.models import (
    BudgetPlan,
    CharacterVisual,
    CompositionDirective,
    Intent,
    StoryNode,
    StoryRun,
    VisualAsset,
    VisualBible,
    VisualPlan,
)
from app.modules.story.agents.visual import VisualBibleAgent


def test_pagination_defaults_are_short_pages():
    plan = BudgetPlan.from_duration("中等 8 分钟")
    assert plan.pages_per_node == (8, 10)
    assert plan.page_chars == (70, 110)
    directive = CompositionDirective.model_construct()
    assert directive.pages_per_node == (8, 10)
    assert directive.page_chars == (70, 110)


def test_system_prompt_carries_short_page_spec():
    from app.modules.guide.prompts import get_pack

    prompt = build_system_prompt(get_pack(None), "step")
    assert "70~110 字" in prompt


def test_visual_models_roundtrip_in_story_models():
    run = StoryRun(run_id="r1")
    run.visual_bible = VisualBible(art_style="写实")
    dumped = run.model_dump(mode="json")
    assert dumped["visual_bible"]["art_style"] == "写实"
    assert StoryRun.model_validate(dumped).visual_bible.art_style == "写实"

    node = StoryNode(node_id="n1", run_id="r1")
    node.visual_plan = VisualPlan(source="rule")
    node.visual = VisualAsset(status="pending")
    raw = node.model_dump(mode="json")
    assert raw["visual_plan"]["source"] == "rule"
    assert StoryNode.model_validate(raw).visual.status == "pending"


def test_old_archive_without_visual_fields_loads():
    raw = {"run_id": "old", "status": "intent"}
    run = StoryRun.model_validate(raw)
    assert run.visual_bible is None
    assert run.scene_registry == {}


def test_visual_bible_fallback_never_raises():
    agent = VisualBibleAgent(llm=None)
    assert agent.fallback(Intent(world="surreal")).art_style
    assert agent.fallback(Intent(world="realistic")).art_style


def test_visual_bible_fallback_when_llm_fails():
    class BrokenLLM:
        is_live = True

        async def chat_json(self, *args, **kwargs):
            raise RuntimeError("供应商全挂")

    agent = VisualBibleAgent(llm=BrokenLLM())  # type: ignore[arg-type]
    bible = asyncio.run(agent.derive(Intent(world="realistic", theme="裸辞")))
    assert bible.art_style
    assert bible.locked is True


def test_opening_prompt_uses_budget_pagination_and_scene_marker():
    """开局 prompt 必须吃预算分页参数并带场景标记规则。

    为什么：v2 主链路的开局 prompt 曾写死 500~700 字/5~6 页，导致批次1改的
    分页参数只对续章生效、开局每页仍 400+ 字，分镜配图对不上。
    """
    from app.modules.guide.prompts import select_genre
    from app.modules.story.models import Intent
    from app.modules.story.agents.compose import StoryComposeAgent

    agent = StoryComposeAgent.__new__(StoryComposeAgent)  # 只测 prompt 构造，不碰 LLM
    intent = Intent(theme="深夜出租屋里的灵异事件", world="surreal")
    system, _user = agent._build_opening_prompt(
        intent, None, [], pages=(8, 10), page_chars=(70, 110),
    )
    assert "8~10 页" in system
    assert "70~110 字" in system
    assert "---SCENE:" in system
    assert "500~700" not in system
    # 默认参数也应产出新分页（不传时与预算一致）
    system2, _ = agent._build_opening_prompt(intent, None, [])
    assert "8~10 页" in system2
    assert select_genre(intent).label


def test_visual_bible_scene_fields_and_fingerprint():
    """纯空景字段落库兼容 + style_fingerprint 对不同画风生成不同缓存指纹。"""
    b1 = VisualBible(
        art_style="柔和日系水彩",
        scene_style="日系水彩建筑与空景插画",
        palette="暖米白与鼠尾草绿",
        lighting="午后柔和侧逆光",
        scene_composition="16:9 满幅无白边",
    )
    b2 = VisualBible(
        art_style="暗黑悬疑写实",
        scene_style="冷色调胶片写实空景",
        palette="深靛蓝与冷灰",
        lighting="霓虹冷光与微弱路灯",
        scene_composition="16:9 满幅无白边",
    )
    assert b1.style_fingerprint()
    assert b1.style_fingerprint() != b2.style_fingerprint()
    # 老版本仅靠 art_style 的数据也能序列化往返且算得出指纹
    legacy = VisualBible.model_validate({"art_style": "写实"})
    assert legacy.scene_style == ""
    assert legacy.scene_composition == ""
    assert legacy.style_fingerprint()
    assert VisualBible().style_fingerprint() == ""
