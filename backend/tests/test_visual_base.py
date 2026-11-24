"""批次1测试：视觉数据底座 + 画风定稿 + 分页变短。

守住三条契约：
- 新模型能随存档序列化/反序列化（老存档缺字段也能读）
- 分页参数改成 8~10 页 / 70~110 字
- 画风失败一定走预设模板，绝不抛异常挡开局
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.core.genre_prompts import build_system_prompt
from app.core.models import (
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
from app.core.pipeline.visual_bible_agent import VisualBibleAgent


def test_pagination_defaults_are_short_pages():
    plan = BudgetPlan.from_duration("中等 8 分钟")
    assert plan.pages_per_node == (8, 10)
    assert plan.page_chars == (70, 110)
    directive = CompositionDirective.model_construct()
    assert directive.pages_per_node == (8, 10)
    assert directive.page_chars == (70, 110)


def test_system_prompt_carries_short_page_spec():
    from app.core.genre_prompts import get_pack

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
