"""缺口 Agent 单测：LLM 判断为主、规则兜底、三字段投影。"""

import pytest

from app.core.pipeline.gap_agent import GapAgent
from app.core.pipeline.guide_skill import derive_initial_gap


def _tables():
    return {
        "schema_version": "story-weaver.intent.v2",
        "user_facts": {
            "story_wish": "裸辞后在一个月里决定要不要回小城",
            "tone": "写实",
            "time_budget": "10分钟",
            "avoid": ["狗血", "重病"],
        },
        "derived": {
            "genre": "realistic",
            "story_engine": "主角想留在大城，但存款只够一个月",
            "retrieval_queries": ["裸辞存款", "回小城抉择"],
            "element_blacklist": ["重病"],
        },
        "locks": {
            "immutable": {"user_avoid": ["狗血"]},
            "anchored": {"opening_fact": "已经交了工牌"},
            "evolvable": ["identity"],
        },
    }


class _LiveLLM:
    is_live = True

    async def chat_json(self, system, user, **kwargs):
        return {
            "current_state": "刚交完工牌，存款只够一个月",
            "what_happened": "主角已经裸辞，房东在催租",
            "missing": "下一步要不要接受老家那份 offer 还没有落点",
            "gap_type": "turn",
            "retrieval_hints": ["裸辞后老家offer", "小城工作机会"],
            "must_have": ["offer", "裸辞"],
            "must_not": ["狗血", "重病"],
        }


class _DeadLLM:
    is_live = False


class _FailingLLM:
    is_live = True

    async def chat_json(self, system, user, **kwargs):
        raise RuntimeError("boom")


@pytest.mark.asyncio
async def test_gap_agent_uses_llm_judgement():
    gap = await GapAgent(_LiveLLM()).derive_gap(_tables())
    assert gap.source == "main_agent_llm"
    assert gap.missing == "下一步要不要接受老家那份 offer 还没有落点"
    assert gap.gap_type == "turn"
    assert gap.current_state == "刚交完工牌，存款只够一个月"
    assert gap.what_happened == "主角已经裸辞，房东在催租"
    assert gap.retrieval_hints == ["裸辞后老家offer", "小城工作机会"]
    assert "offer" in gap.must_have
    assert "狗血" in gap.must_not
    assert gap.phase == "opening"


@pytest.mark.asyncio
@pytest.mark.parametrize("llm", [_DeadLLM(), _FailingLLM(), None])
async def test_gap_agent_falls_back_to_rule(llm):
    tables = _tables()
    gap = await GapAgent(llm).derive_gap(tables)
    expected = derive_initial_gap(tables)
    assert gap.source == "entry_skill"
    assert gap.missing == expected.missing
    assert gap.gap_type == expected.gap_type


@pytest.mark.asyncio
async def test_gap_agent_llm_missing_required_field_falls_back():
    class PartialLLM:
        is_live = True

        async def chat_json(self, system, user, **kwargs):
            return {"current_state": "有状态但没缺口"}

    gap = await GapAgent(PartialLLM()).derive_gap(_tables())
    assert gap.source == "entry_skill"
