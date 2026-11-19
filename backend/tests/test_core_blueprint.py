"""新内核 v2 契约与不变量测试（严格对应产品架构蓝图）。

这些测试守住架构边界：
- 契约层：Intent 兼容前半段字段、账本三表、体量折算
- 故事树：批量补层 + 兄弟冻结
- 搜索 Agent：三级降级、四道过滤、主题相关性、不传空
- 拼接 Agent：第二人称、去 AI 味、三道兜底、账本只喂料不门禁
- 端到端：建局 -> 开局铺层 -> 选择 -> 结局
"""

from __future__ import annotations

import pytest

from app.core.compose_agent import (
    _clean_choice_label,
    _critic_review,
    _diversify,
    _knowledge_fallback,
    _phase_window,
    _to_second_person,
    compose_step,
)
from app.core.main_agent import MainAgent
from app.core.models import (
    BodySlice,
    BudgetPlan,
    CompositionDirective,
    IdentityAnchor,
    Intent,
    MaterialPack,
    RetrievalDirective,
    StoryNode,
    StoryRun,
    StoryTree,
)
from app.core.search_agent import (
    body_is_story,
    build_queries,
    infer_preferred_themes,
    rank_score,
    search_materials,
    story_signal,
    title_is_opinion,
)


# --------------------------------------------------------------- 契约层

def test_intent_compat_from_legacy_onboarding():
    legacy = {
        "situation": "想裸辞又怕空窗期",
        "tone": "克制",
        "takeaway": "看清方向",
        "extra_keywords": ["裸辞"],
        "duration_tier": "short",
    }
    intent = Intent.from_legacy_intent(legacy)
    assert intent.theme == "想裸辞又怕空窗期"
    assert intent.tone == "克制"
    assert intent.keywords == ["裸辞"]
    assert intent.world == "realistic"


def test_intent_world_surreal_from_mode():
    intent = Intent.from_legacy_intent({"situation": "灵异", "mode": "horror"})
    assert intent.world == "surreal"


def test_budget_from_duration_three_tiers():
    short = BudgetPlan.from_duration("short")
    medium = BudgetPlan.from_duration("medium")
    long = BudgetPlan.from_duration("long")
    assert short.target_nodes < medium.target_nodes < long.target_nodes
    assert short.ending_node_min < long.ending_node_min


def test_ledger_three_tables_and_modal_slice():
    from app.core.models import EventRecord, PersonRecord, TimelineRecord

    ledger = __import__("app.core.models", fromlist=["Ledger"]).Ledger()
    ledger.persons.append(PersonRecord(person_id="p1", name="林舟", role="主角", locked=True))
    ledger.timeline.append(TimelineRecord(event_id="t1", seq=1, description="裸辞"))
    ledger.events.append(EventRecord(fact_id="f1", fact="已经离职", source_ids=["post-1"]))
    modal = ledger.modal_slice("shared")
    assert modal["persons"][0]["name"] == "林舟"
    assert "已经离职" in modal["facts"]
    assert "裸辞" in " ".join(modal["timeline"])
    assert ledger.used_source_ids("shared") == {"post-1"}


# --------------------------------------------------------------- 故事树

def _node(nid, parent, depth, path="shared", choices=None):
    return StoryNode(
        node_id=nid, run_id="r", parent_id=parent, depth=depth, path_id=path,
        choices=choices or [],
    )


def test_story_tree_batch_expand_and_freeze():
    tree = StoryTree(run_id="r", depth_limit=3)
    root = _node("root", None, 0)
    tree.add(root)
    a = _node("a", "root", 1, "root/a")
    b = _node("b", "root", 1, "root/b")
    tree.add(a); tree.add(b)
    a1 = _node("a1", "a", 2, "root/a/c1")
    a2 = _node("a2", "a", 2, "root/a/c2")
    tree.add(a1); tree.add(a2)
    tree.current_node_id = "a"
    leaves = tree.deepest_leaves("a")
    assert set(leaves) == {"a1", "a2"}
    tree.freeze_siblings_of("a")
    assert tree.frozen["b"] == "frozen"
    assert tree.frozen["a"] == "current"


def test_story_tree_path_to():
    tree = StoryTree(run_id="r")
    tree.add(_node("root", None, 0))
    tree.add(_node("a", "root", 1))
    tree.add(_node("a1", "a", 2))
    assert tree.path_to("a1") == ["root", "a", "a1"]


# --------------------------------------------------------------- 搜索 Agent

def test_search_pure_functions():
    assert title_is_opinion("为什么裸辞后找不到工作？") is True
    assert title_is_opinion("裸辞三个月后我拿到了offer") is False
    assert body_is_story("我后来找到了工作，" * 40, "realistic") is True
    assert body_is_story("今天天气不错适合出游", "realistic") is False
    assert 0.0 <= story_signal("我后来终于找到了工作", 30) <= 1.0
    assert rank_score("我后来找到工作", 100, 3) > rank_score("我后来找到工作", 0, 0)


def test_build_queries_world_modes():
    real = build_queries("裸辞", "realistic")
    surreal = build_queries("恐怖", "surreal")
    assert any("后来" in q for q in real)
    assert any("经历" in q for q in surreal)


def test_theme_relevance_inference():
    from app.core.models import Intent as I
    intent = I(keywords=["裸辞"], theme="想离职")
    pref = infer_preferred_themes(intent, ["裸辞后来怎么样了"], None)
    assert "quit_job" in pref


@pytest.mark.asyncio
async def test_search_returns_materials_with_capsules(monkeypatch):
    # 强制无密钥无 CLI，走本地预囤池
    from app import config
    monkeypatch.setenv("ENABLE_ZHIHU_CLI", "false")
    monkeypatch.setenv("ENABLE_WEB_FALLBACK", "false")
    monkeypatch.setenv("STRICT_LLM", "false")
    # 单测必须确定：屏蔽真实密钥，强制走本地降级链路（不能因为本机 .env 有 key 就真调模型）
    monkeypatch.setenv("DEEPSEEK_API_KEY", "")
    monkeypatch.setenv("ARK_API_KEY", "")
    directive = RetrievalDirective(
        run_id="r", node_id="n0", intent=Intent(theme="裸辞", keywords=["裸辞"]),
        count=5,
    )
    result = await search_materials(directive)
    assert len(result.materials) >= 1
    assert result.materials[0].content_text  # 原文全文
    assert result.materials[0].head is not None  # 开头胶囊
    assert result.breakdown["live_cli"] == 0
    assert result.degraded is True


# --------------------------------------------------------------- 拼接 Agent

def test_choice_label_cleanup():
    assert _clean_choice_label("我对公司以及领导、工作环境的判断就来自大量面试") == "我对公司以及领导"
    assert _clean_choice_label("1. 先稳住局面") == "先稳住局面"


def test_second_person_conversion():
    assert _to_second_person("我以为你们会来，我也没办法") == "你以为你们会来，你也没办法"


def test_critic_rejects_premature_slice():
    body = BodySlice(slice_id="s1", source_post_id="p1", cause_action="直接步入婚姻", phase_score=0.9)
    ok, rejected = _critic_review([("bold", body)], set(), phase=0.1)
    assert ok is False and "s1" in rejected


def test_knowledge_fallback_provides_bodies():
    bodies = _knowledge_fallback(set(), 0.3)
    assert len(bodies) >= 3
    assert all(b.source_kind == "agent_knowledge" for b in bodies)


@pytest.mark.asyncio
async def test_compose_yields_second_person_and_choices(monkeypatch):
    monkeypatch.setenv("STRICT_LLM", "false")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "")
    monkeypatch.setenv("ARK_API_KEY", "")
    anchor = IdentityAnchor(protagonist_name="林舟", person="second", world="realistic")
    material = MaterialPack(
        content_id="p1", title="裸辞经历", content_text="我后来找到了工作",
        bodies=[BodySlice(slice_id="s1", source_post_id="p1", cause_action="接受外地工作",
                          turning_point="新城市重新开始", vivid_details="我投递简历，房租压力很大")],
    )
    directive = CompositionDirective(
        run_id="r", node_id="n1", intent=Intent(theme="裸辞", tone="克制"),
        ledger_slice={"anchor": anchor.model_dump(), "facts": [], "timeline": []},
        budget_slice={}, materials=[material], phase_score=0.4,
    )
    node, used = await compose_step(directive)
    assert "你" in node.narrative
    assert len(node.choices) >= 1
    assert all(c.search_hint for c in node.choices)


# --------------------------------------------------------------- 端到端

@pytest.mark.asyncio
async def test_full_run_via_main_agent(monkeypatch):
    monkeypatch.setenv("STRICT_LLM", "false")
    monkeypatch.setenv("ENABLE_ZHIHU_CLI", "false")
    monkeypatch.setenv("ENABLE_WEB_FALLBACK", "false")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "")
    monkeypatch.setenv("ARK_API_KEY", "")
    agent = MainAgent()
    intent = Intent(theme="想裸辞又怕空窗期", tone="克制", keywords=["裸辞"],
                    duration_estimate="short")
    run = agent.create_run(intent)
    root = await agent.open_story(run)
    assert root.node_id == run.tree.root_id
    assert run.ledger.anchor.person == "second"
    assert len(run.ledger.persons) >= 1  # 身份锚写进人物表

    cur = root
    for _ in range(10):
        if run.status == "completed" or not cur.choices:
            break
        cur = await agent.choose(run, cur.node_id, cur.choices[0].choice_id)

    assert run.status == "completed"
    assert run.ending_text
    assert len(run.sources) >= 1
    assert len(run.ledger.timeline) >= 1
