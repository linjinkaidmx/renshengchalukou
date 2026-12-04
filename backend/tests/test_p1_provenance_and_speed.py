"""P1-1 (知乎出处可核验与借鉴细节对齐) 与 P1-2 (轻量检索预热 + 异步后置账本 + 跳过冗余对白归属) 回归测试。"""
from __future__ import annotations

import asyncio

import pytest

from app.common.text_utils import source_card
from app.infrastructure.llm import LLMGateway
from app.modules.retrieval.branch_retrieval import BranchRetrievalAgent
from app.modules.story.agents.schemas import (
    ContinuityContext,
    LedgerDelta,
    ProtagonistPrototype,
    RawPostItem,
    StoryBlueprint,
)
from app.modules.story.models import Choice, Intent, StoryNode, StoryRun, StoryTree
from app.modules.story.service import MainAgent


def _zhihu_post(sid: str, *, url: str = "https://www.zhihu.com/question/100/answer/200", source: str = "live_api") -> RawPostItem:
    return RawPostItem(
        content_id=sid,
        title="熬夜赶完提案那天我们在公司楼下便利店分吃关东煮",
        author_name="真实答主",
        url=url,
        content_text=(
            "那天凌晨两点改完最后一版提案，我们俩在楼下便利店蹲在台阶上分吃关东煮。"
            "他把最后一块萝卜夹给我，问我是不是还打算辞职去南方。"
            "我攥着热纸杯没敢抬头，只是把第二天早会的车票截图滑进了抽屉深处。"
        )
        * 3,
        story_signal=0.9,
        retrieval_source=source,
    )


def test_source_card_classifies_material_type_and_borrowed_detail() -> None:
    zhihu = source_card(
        _zhihu_post("z-1"),
        borrowed_detail="凌晨便利店分吃关东煮后摊牌去留",
    )
    assert zhihu["origin_kind"] == "zhihu_post"
    assert zhihu["material_type"] == "zhihu_experience"
    assert "便利店" in zhihu["borrowed_detail"]

    bg = source_card(
        _zhihu_post("w-1", url="https://example.com/article", source="live_web"),
        borrowed_detail="行业裁员过渡期调研背景",
    )
    assert bg["origin_kind"] == "unverified"
    assert bg["material_type"] == "background_info"

    ai = source_card(_zhihu_post("llm-1", url="", source="llm_generated"))
    assert ai["origin_kind"] == "ai_prediction"
    assert ai["material_type"] == "ai_extrapolation"


def test_opening_sources_avoids_unverified_backup_pollution() -> None:
    zhihu = _zhihu_post("z-open-1")
    local_backup = _zhihu_post("local-no-url", url="", source="local_corpus")
    ids, refs = MainAgent._build_opening_sources(
        source_posts=[local_backup, zhihu],
        digest=None,
        node_seed="op1234",
    )
    assert ids == ["z-open-1"]
    assert len(refs) == 1
    assert refs[0]["origin_kind"] == "zhihu_post"
    assert refs[0]["material_type"] == "zhihu_experience"
    assert refs[0]["borrowed_detail"]


def test_collect_sources_merges_pending_branch_posts_with_borrowed_detail() -> None:
    agent = MainAgent(enable_prefetch=False, enable_retrieval_prefetch=False)
    run = agent.create_run(Intent(theme="熬夜合作后互相试探心意", genre="romance"))
    open_post = _zhihu_post("open-1", url="https://www.zhihu.com/question/101/answer/201")
    branch_post = _zhihu_post("branch-1", url="https://www.zhihu.com/question/102/answer/202")

    root = StoryNode(
        node_id="n-root",
        run_id=run.run_id,
        depth=0,
        path_id="root",
        source_ids=["open-1"],
        source_refs=[source_card(open_post, borrowed_detail="深夜加班后并肩走路的细节")],
    )
    child = StoryNode(
        node_id="n-child",
        run_id=run.run_id,
        parent_id="n-root",
        depth=1,
        path_id="root/c1",
        chosen_from_label="递给她一杯热饮",
        source_ids=["open-1", "branch-1"],
        source_refs=[source_card(branch_post, borrowed_detail="便利店台阶分吃关东煮时的坦白")],
    )
    ending = StoryNode(
        node_id="n-end",
        run_id=run.run_id,
        parent_id="n-child",
        depth=2,
        path_id="root/c1/c2",
        chosen_from_label="说出心里话",
        is_ending=True,
        source_ids=[],
        source_refs=[agent._ai_fallback_card(3, "说出心里话", "n-end", is_ending=True)],
    )
    run.tree = StoryTree(run_id=run.run_id, root_id="n-root", current_node_id="n-end")
    run.tree.add(root)
    run.tree.add(child)
    run.tree.add(ending)
    # 故意只放进 pending_branch_posts（模拟尚未触发转移的分支贴），验证不会变成“来源待核实”
    run.blueprint = StoryBlueprint(
        base_post=open_post,
        collected_posts=[open_post],
        pending_branch_posts={"n-child": branch_post},
    )

    sources = agent.collect_sources(run)
    by_id = {item["source_id"]: item for item in sources}
    assert all(item["material_type"] != "unverified" for item in sources)
    assert by_id["branch-1"]["role"] == "分支补搜"
    assert by_id["branch-1"]["act_index"] == 2
    assert by_id["branch-1"]["chosen_from_label"] == "递给她一杯热饮"
    assert "关东煮" in by_id["branch-1"]["borrowed_detail"]
    assert any(item["material_type"] == "ai_extrapolation" and item["act_index"] == 3 for item in sources)


@pytest.mark.asyncio
async def test_branch_retrieval_prioritizes_zhihu_url_and_runs_broad_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("STRICT_LLM", "false")
    retrieval_agent = BranchRetrievalAgent(LLMGateway())
    local_only = _zhihu_post("local-1", url="", source="local_corpus")
    zhihu_verified = _zhihu_post("zhihu-2", url="https://zhuanlan.zhihu.com/p/998877", source="live_api")
    calls: list[list[str]] = []

    async def fake_search_sequel_posts(intent, queries, **kwargs):
        calls.append(list(queries))
        if len(calls) == 1:
            return [local_only], {"breakdown": {"local_corpus": 1}}
        return [zhihu_verified], {"breakdown": {"live_api": 1}}

    monkeypatch.setattr(
        "app.modules.retrieval.branch_retrieval.search_sequel_posts",
        fake_search_sequel_posts,
    )
    decision = await retrieval_agent.retrieve_suitable_post(
        "凌晨便利店里把话说开",
        ContinuityContext(genre="romance", current_narrative="加班结束已经凌晨两点。"),
        ProtagonistPrototype(name="沈澈", gender="男", age="27岁", identity="设计师", background="刚合租加班"),
        Intent(theme="欢喜冤家合租熬夜后互生好感", genre="romance", tone="暧昧拉扯"),
        exclude_content_ids=set(),
    )
    assert len(calls) == 2
    assert decision.matched is True
    assert decision.post is not None
    assert decision.post.content_id == "zhihu-2"
    assert decision.borrowed_detail


@pytest.mark.asyncio
async def test_lightweight_retrieval_prefetch_reused_by_choose(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("STRICT_LLM", "false")
    agent = MainAgent(enable_prefetch=False, enable_retrieval_prefetch=True)
    run = agent.create_run(Intent(theme="裸辞三个月找方向", genre="realistic", duration_estimate="5分钟"))
    root = StoryNode(
        node_id="root-1",
        run_id=run.run_id,
        depth=0,
        path_id="root",
        narrative="你交出工牌走出写字楼，手机里还有三条未读消息。",
        pages=["你交出工牌走出写字楼，手机里还有三条未读消息。"],
        genre="realistic",
        choices=[
            Choice(choice_id="c1", label="约前同事吃顿便饭打听外包", hint="稳妥试水"),
            Choice(choice_id="c2", label="直接买车票回老家休整一周", hint="放空自己"),
        ],
    )
    run.tree = StoryTree(run_id=run.run_id, root_id=root.node_id, current_node_id=root.node_id)
    run.tree.add(root)
    run.status = "running"

    zhihu = _zhihu_post("pref-z-1", url="https://www.zhihu.com/question/555/answer/666")
    retrieve_calls: list[str] = []

    async def fake_retrieve(chosen_label, *_args, **_kwargs):
        from app.modules.story.agents.schemas import BranchRetrievalDecision

        retrieve_calls.append(chosen_label)
        return BranchRetrievalDecision(
            queries=[chosen_label],
            matched=True,
            source="live_api",
            post=zhihu,
            suitability_score=0.88,
            reason="命中知乎经历",
            borrowed_detail="离职后约老同事喝咖啡拿外包单",
            mode="zhihu_matched_blend",
        )

    async def fake_digest(post, **_kwargs):
        from app.modules.story.models import SourceDigest

        return SourceDigest(summary="外包梳理过渡", mode="rule_based")

    async def fake_continue(**_kwargs):
        from app.modules.story.agents.schemas import BranchPoint, ValidationReport

        return (
            ["你坐在街角咖啡馆里翻出通讯录。"],
            "你坐在街角咖啡馆里翻出通讯录。",
            BranchPoint(
                branch_id="bp2",
                order=2,
                segment_text="约见老同事",
                what_happened_before="裸辞离开写字楼",
                background="准备找外包过渡",
                decision_trigger="需要垫付房租",
            ),
            [Choice(choice_id="c3", label="接下第一笔外包", hint="攒底气")],
            ValidationReport(passed=True),
        )

    monkeypatch.setattr(agent.branch_retrieval_agent, "retrieve_suitable_post", fake_retrieve)
    monkeypatch.setattr("app.modules.story.service.build_source_digest", fake_digest)
    monkeypatch.setattr(agent.continuation_agent, "continue_to_next_branch", fake_continue)

    agent.schedule_lookahead(run, root)
    await asyncio.gather(*list(agent._retrieval_prefetch_tasks.values()), return_exceptions=False)
    root_labels = [choice.label for choice in root.choices]
    assert sorted(retrieve_calls) == sorted(root_labels)
    assert agent._branch_draft(run.run_id, root.node_id, "c1").get("decision") is not None

    child = await agent.choose(run, root.node_id, "c1")
    # 进入子节点会预取它的选项。等预取完成后，逐项检查每个选项只检索了一次。
    await asyncio.gather(*list(agent._retrieval_prefetch_tasks.values()))
    expected_labels = root_labels + [choice.label for choice in child.choices]
    assert sorted(retrieve_calls) == sorted(expected_labels)
    assert child.source_refs[0]["borrowed_detail"] == "离职后约老同事喝咖啡拿外包单"


@pytest.mark.asyncio
async def test_live_mode_defers_post_commit_and_flushes_before_next_step(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeLiveLLM(LLMGateway):
        @property
        def is_live(self) -> bool:
            return True

    agent = MainAgent(llm=FakeLiveLLM(), enable_prefetch=False, enable_retrieval_prefetch=False)
    run = agent.create_run(Intent(theme="职场抉择", genre="realistic", duration_estimate="5分钟"))
    root = StoryNode(
        node_id="root-live",
        run_id=run.run_id,
        depth=0,
        path_id="root",
        narrative="周六一早主管打来电话要你临时顶班。",
        pages=["周六一早主管打来电话要你临时顶班。"],
        genre="realistic",
        choices=[Choice(choice_id="c1", label="先答应顶班再去机场送人", hint="两头兼顾")],
    )
    run.tree = StoryTree(run_id=run.run_id, root_id=root.node_id, current_node_id=root.node_id)
    run.tree.add(root)
    run.status = "running"

    extract_started = asyncio.Event()
    allow_extract_finish = asyncio.Event()

    async def fake_retrieve(*_args, **_kwargs):
        from app.modules.story.agents.schemas import BranchRetrievalDecision

        return BranchRetrievalDecision(matched=False, mode="llm_continuation_fallback")

    async def fake_continue(**_kwargs):
        from app.modules.story.agents.schemas import BranchPoint, ValidationReport

        return (
            ["你匆匆赶到机房核对了备用电源日志。"],
            "你匆匆赶到机房核对了备用电源日志。",
            BranchPoint(
                branch_id="bp2",
                order=2,
                segment_text="机房值班",
                what_happened_before="周六早上被主管叫回机房",
                background="需要送人去机场",
                decision_trigger="先顶班导致行程紧张",
            ),
            [Choice(choice_id="c2", label="按流程签字上报", hint="留痕")],
            ValidationReport(passed=True),
        )

    async def slow_extract_delta(**_kwargs):
        extract_started.set()
        await allow_extract_finish.wait()
        return LedgerDelta(
            time_marker="周六上午",
            timeline_summary="顶班核对备用电源后才赶往车站",
            facts=["你亲手在机房值班表签了字"],
            cause_effect="先顶班耽误了正点送行",
        )

    async def fake_cards(*_args, **_kwargs):
        return []

    monkeypatch.setattr(agent.branch_retrieval_agent, "retrieve_suitable_post", fake_retrieve)
    monkeypatch.setattr(agent.continuation_agent, "continue_to_next_branch", fake_continue)
    monkeypatch.setattr(agent.ledger_updater, "extract_delta", slow_extract_delta)
    monkeypatch.setattr(agent.appearance_agent, "extract_character_cards", fake_cards)

    # choose 必须在 extract_delta 还未结束前就已经返回，证明关键路径不阻塞
    child = await asyncio.wait_for(agent.choose(run, root.node_id, "c1"), timeout=1.0)
    assert child.ledger_delta is None
    assert child.source_refs[0]["material_type"] == "ai_extrapolation"

    await asyncio.wait_for(extract_started.wait(), timeout=1.0)
    allow_extract_finish.set()
    await agent._flush_post_commit(run.run_id)

    assert child.ledger_delta is not None
    assert child.ledger_delta["time_marker"] == "周六上午"
    assert any(e.fact == "你亲手在机房值班表签了字" for e in run.ledger.events)
