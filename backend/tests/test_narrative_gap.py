"""叙事缺口驱动检索的回归测试。

守住三件事：
- 入口三表能零成本派生开场缺口，雷区/禁忌合并去重
- 缺口分与硬闸门确实改变排序（高赞同但不对口不能压过缺口命中）
- 无缺口时保持旧公式行为，旧路径不受影响
"""

from __future__ import annotations

from app.modules.retrieval import service as sa
from app.modules.story.models import Intent
from app.modules.retrieval.branch_retrieval import derive_branch_gap
from app.modules.guide.service import derive_initial_gap
from app.modules.story.agents.schemas import ContinuityContext, NarrativeGap


def _tables() -> dict:
    return {
        "user_facts": {
            "story_wish": "重生回高考填志愿那天，改写没敢报的专业",
            "tone": "克制怅然",
            "time_budget": {"tier": "standard", "minutes": 20, "decisions": 6},
            "avoid": ["狗血反转"],
        },
        "derived": {
            "genre": "现实向",
            "story_engine": "主角想补报当年没敢报的专业，却要面对家里已经安排好的路",
            "element_blacklist": ["修仙"],
            "retrieval_queries": ["高考志愿 真实经历", "填志愿 后悔吗"],
            "tone_directives": "克制白描",
            "branch_budget": 6,
        },
        "locks": {
            "immutable": {"narrative_person": "second_person", "user_avoid": ["狗血反转"]},
            "anchored": {"opening_fact": "你当年没敢报那个专业", "genre": "现实向"},
            "evolvable": [],
        },
        "causality_ledger": [],
        "schema_version": "story-weaver.intent.v2",
    }


def test_derive_initial_gap_from_three_tables():
    gap = derive_initial_gap(_tables())
    assert gap.phase == "opening"
    assert gap.source == "entry_skill"
    assert "专业" in gap.missing or "路" in gap.missing
    assert gap.retrieval_hints == ["高考志愿 真实经历", "填志愿 后悔吗"]
    assert "狗血反转" in gap.must_not
    assert "修仙" in gap.must_not
    assert gap.must_not.count("狗血反转") == 1
    assert len(gap.must_have) <= 6


def test_gap_match_and_hard_gate():
    gap = NarrativeGap(
        missing="缺一个真实的代价",
        gap_type="cost",
        must_have=["房租", "被拒"],
        must_not=["狗血反转"],
        retrieval_hints=["裸辞 空窗期"],
    )
    score, hits = sa.gap_match(
        "我裸辞后交不起房租，面试被拒，后来终于找到工作。", gap
    )
    assert score > 0
    assert "房租" in hits and "被拒" in hits
    assert "裸辞" in hits
    assert sa.hard_gate_reject(
        {"title": "", "content": "结局迎来狗血反转"}, gap
    ) == "must_not:狗血反转"
    assert sa.hard_gate_reject(
        {"title": "", "content": "日子平静地过下去"}, gap
    ) is None


def test_gap_scoring_beats_high_vote_off_gap():
    intent = Intent(theme="裸辞后的生活", keywords=["裸辞"], world="realistic")
    on_gap = {
        "id": "a", "title": "裸辞第二个月的真实经历",
        "content": "我裸辞后第二个月房租快交不上了，" * 8 + "后来终于找到工作。",
        "vote": 3,
    }
    high_vote = {
        "id": "b", "title": "裸辞之后的心情",
        "content": "我裸辞后每天在家看书，" * 8 + "后来想明白了。",
        "vote": 200,
    }
    gap = NarrativeGap(
        phase="branch", missing="缺一个真实的代价", gap_type="cost",
        must_have=["房租"], must_not=[], retrieval_hints=["裸辞 房租"],
    )
    diagnostics: list[dict] = []
    scored = sa._score_raw_candidates(
        [(on_gap, "local_corpus"), (high_vote, "local_corpus")],
        intent, ["裸辞 房租"], gap=gap, diagnostics=diagnostics, min_chars=50,
    )
    assert [raw["id"] for _, raw, _, _ in scored][0] == "a"
    assert any(d.get("legacy_score") is not None for d in diagnostics)
    assert any(d.get("gap_score", 0) > 0 for d in diagnostics)


def test_no_gap_keeps_legacy_scoring():
    intent = Intent(theme="裸辞后的生活", keywords=["裸辞"], world="realistic")
    raw = {
        "id": "c", "title": "裸辞后的真实经历",
        "content": "我裸辞后房租压力很大，后来找到新工作。" * 8,
        "vote": 20,
    }
    diagnostics: list[dict] = []
    scored = sa._score_raw_candidates(
        [(raw, "local_corpus")], intent, ["裸辞"], gap=None,
        diagnostics=diagnostics, min_chars=50,
    )
    assert scored
    assert diagnostics == []


def test_branch_gap_switches_to_ending_phase():
    ctx = ContinuityContext(
        phase_score=0.9,
        current_narrative="你终于决定接下那份新工作。",
        established_facts=["你已经辞职"],
        step_index=8,
    )
    gap = derive_branch_gap("接受新工作", ctx, ["裸辞 新工作 后来"])
    assert gap.phase == "ending"
    assert gap.gap_type == "ending"
    assert gap.retrieval_hints == ["裸辞 新工作 后来"]
    assert any("辞职" in word for word in gap.must_not)
    assert gap.source == "branch_agent"


def test_gap_weights_increase_with_stage():
    assert sa._GAP_WEIGHTS["opening"][0] < sa._GAP_WEIGHTS["branch"][0]
    assert sa._GAP_WEIGHTS["branch"][0] < sa._GAP_WEIGHTS["ending"][0]
    assert sa._GAP_WEIGHTS["opening"][2] > sa._GAP_WEIGHTS["branch"][2] > sa._GAP_WEIGHTS["ending"][2]
