"""开局搜索新产物测试：Top1 原文 + 叙述式拆分 + 备用池。"""

from __future__ import annotations

import pytest

from app.modules.story import service as ma
from app.modules.retrieval import service as sa
from app.modules.story.models import Intent
from app.modules.story.agents.schemas import NarrativeGap, RawPostItem


def _post(pid: str, title: str, text: str) -> RawPostItem:
    ans_num = "".join(ch for ch in pid if ch.isdigit()) or "1"
    return RawPostItem(
        content_id=pid,
        title=title,
        author_name="匿名",
        url=f"https://www.zhihu.com/question/10001/answer/{ans_num}",
        content_text=text,
        vote_up_count=10,
        comment_count=2,
        story_signal=0.8,
        retrieval_source="live_api",
        theme="职场转型",
    )


def _fixture_posts() -> list[RawPostItem]:
    texts = [
        "那天我把工牌交回去。\n\n卡里只剩三万二。\n\n房东催我交房租。\n\n我开始算后面的出路。",
        "离职那天天气很好。\n\n我先睡了三天。\n\n然后更新简历。\n\n面试让我很疲惫。",
        "我做了五年运营。\n\n老板说再想想。\n\n同事提醒我别冲动。\n\n我还是递了辞呈。",
        "回家路上我买了两瓶水。\n\n母亲打电话来。\n\n她问我钱够不够。\n\n我说够。",
        "空窗第二个月。\n\n我去见了一个老朋友。\n\n他劝我先歇一歇。\n\n我点头。",
    ]
    return [_post(f"p{i+1}", f"真实经历{i+1}", text) for i, text in enumerate(texts)]


@pytest.mark.asyncio
async def test_search_opening_package_returns_top1_digest_and_backup(monkeypatch: pytest.MonkeyPatch) -> None:
    posts = _fixture_posts()

    async def fake_search(*_args, **_kwargs):
        return posts, posts[:3], {"queries": ["裸辞"], "breakdown": {"live_api": 5}}

    monkeypatch.setattr(sa, "search_initial_top3_posts", fake_search)

    class FakeLLM:
        is_live = True

        async def chat_json(self, *_args, **_kwargs):
            return {
                "summary": "一个裸辞后算账的人",
                "outline": "交工牌 → 算存款 → 被催租 → 想出路",
                "characters": "我、房东、老板、母亲",
                "timeline": "先离职，再算账，最后重新出发",
                "rewrite_points": "交工牌、接房东电话、是否向母亲说实话",
                "quote_anchors": [
                    {"paragraph_index": 2, "quote": "卡里只剩三万二", "why": "出处"}
                ],
            }

    gap = NarrativeGap(
        phase="opening",
        current_state="刚离开公司",
        what_happened="递了辞呈",
        missing="下一步靠什么撑住生活",
        gap_type="motivation",
        retrieval_hints=["裸辞 存款"],
        must_not=["鸡汤"],
    )
    tables = {
        "user_facts": {"story_wish": "裸辞后的选择", "tone": "冷静", "avoid": "说教"},
        "derived": {"genre": "realistic", "retrieval_queries": ["裸辞", "存款"]},
        "locks": {"immutable": ["第二人称"], "anchored": {"protagonist_snapshot": {"age": "28岁"}}},
    }

    package = await sa.search_opening_package(
        Intent(theme="裸辞后的选择", tone="冷静", genre="realistic"),
        gap=gap,
        llm=FakeLLM(),
        blueprint_tables=tables,
    )

    assert package.top1 is not None
    assert package.top1.content_id == "p1"
    assert [p.content_id for p in package.backup] == ["p2", "p3", "p4", "p5"]
    assert package.digest is not None
    assert package.digest.mode == "llm"
    assert package.digest.summary == "一个裸辞后算账的人"
    assert package.digest.quote_anchors[0].quote == "卡里只剩三万二"
    assert package.meta["digest_mode"] == "llm"
    assert package.meta["backup_count"] == 4
    assert package.meta["top1_content_id"] == "p1"


@pytest.mark.asyncio
async def test_search_opening_package_falls_back_to_rule_digest(monkeypatch: pytest.MonkeyPatch) -> None:
    posts = _fixture_posts()

    async def fake_search(*_args, **_kwargs):
        return posts, posts[:3], {"queries": ["裸辞"], "breakdown": {"local_corpus": 5}}

    monkeypatch.setattr(sa, "search_initial_top3_posts", fake_search)

    class DeadLLM:
        is_live = False

        async def chat_json(self, *_args, **_kwargs):
            raise AssertionError("非 live LLM 不应被调用")

    package = await sa.search_opening_package(
        Intent(theme="裸辞后的选择", genre="realistic"),
        llm=DeadLLM(),
    )

    assert package.top1 is not None
    assert package.digest is not None
    assert package.digest.mode == "rule_based"
    assert all([
        package.digest.summary,
        package.digest.outline,
        package.digest.characters,
        package.digest.timeline,
        package.digest.rewrite_points,
    ])
    assert package.meta["digest_mode"] == "rule_based"


@pytest.mark.asyncio
async def test_quick_open_stream_uses_search_package_digest(monkeypatch: pytest.MonkeyPatch) -> None:
    posts = _fixture_posts()
    digest = sa.SourceDigest(
        summary="裸辞后的第一笔账",
        outline="交工牌 → 算存款 → 被催租",
        characters="我、房东、母亲",
        timeline="离职后开始算账",
        rewrite_points="是否继续投简历",
        mode="llm",
    )
    async def fake_search(*_args, **_kwargs):
        return list(posts), [posts[0]], {"breakdown": {"live_api": 1}}

    async def fake_digest(*_args, **_kwargs):
        return digest

    monkeypatch.setattr(ma, "search_initial_top3_posts", fake_search)
    monkeypatch.setattr(ma, "build_source_digest", fake_digest)

    captured: dict[str, str] = {}

    class FakeStreamLLM:
        async def stream_text(self, system: str, user: str, **_kwargs):
            captured["system"] = system
            captured["user"] = user
            for chunk in (
                "你在出租屋里算着账。\n\n"
                "窗外的天亮了。\n\n"
                "你决定先给母亲回电话。"
                "掌心的纸条被捏皱。"
                "<<<CHOICES>>>\n"
                "先回电话｜把家里的担心先接住\n"
                "先投简历｜用行动压住慌张\n"
                "先算清账｜把底线摆到桌面上"
            ):
                yield chunk

    agent = ma.MainAgent(llm=FakeStreamLLM(), enable_prefetch=False)
    run = agent.create_run(Intent(theme="裸辞后的选择", genre="realistic", duration_estimate="short"))

    events = [event async for event in agent.quick_open_stream(run)]

    assert run.opening_search is not None
    assert run.opening_search.top1 is posts[0]
    assert run.opening_search.digest is digest
    assert run.tree.root_id
    node = run.tree.nodes[run.tree.root_id]
    assert node is not None
    # 第一幕只保留合法知乎直达原帖前 2 条，并附带来源分类与借鉴点
    assert node.source_ids == ["p1", "p2"]
    assert len(node.source_refs) == 2
    assert all(r["origin_kind"] == "zhihu_post" for r in node.source_refs)
    assert node.source_refs[0]["borrowed_detail"]
    assert all(c.source_id == "p1" for c in node.choices)
    assert "裸辞后的第一笔账" in captured["user"]
    assert "交工牌 → 算存款 → 被催租" in captured["user"]
    assert any(e.get("event") == "done" for e in events)


@pytest.mark.asyncio
async def test_compose_agent_decides_two_or_three_choices(monkeypatch: pytest.MonkeyPatch) -> None:
    """拼接 Agent 按剧情自己定选项数：只给 2 个时不再硬凑第 3 个。"""
    from app.modules.story.agents.compose import StoryComposeAgent

    intent = Intent(theme="裸辞后的选择", genre="realistic", duration_estimate="short")

    class TwoOnlyLLM:
        is_live = True

        async def stream_text(self, system, user, **_kwargs):
            for chunk in (
                "你交回工牌，账上只剩三万。\n\n"
                "房东在门外催租。\n\n"
                "<<<CHOICES>>>\n"
                "先给母亲回电话｜把担心先接住\n"
                "先算清底线｜把账摊在桌上\n"
            ):
                yield chunk

    agent = StoryComposeAgent(TwoOnlyLLM())
    events = [ev async for ev in agent.compose_opening_stream(intent, None, [])]
    composed = next(ev for ev in events if ev.get("event") == "composed")
    assert len(composed["choices"]) == 2


@pytest.mark.asyncio
async def test_prefetch_branches_use_search_digest_and_full_chapter(monkeypatch: pytest.MonkeyPatch) -> None:
    """预生成每个分支都走 检索 -> 拆分 -> 写整章，且不污染账本。"""
    posts = _fixture_posts()
    dig = sa.SourceDigest(
        summary="裸辞算账", outline="交牌→算账→催租", characters="我、房东",
        timeline="离职后", rewrite_points="要不要回电话", mode="rule_based",
    )

    async def fake_search(*_a, **_k):
        return list(posts), [posts[0]], {}

    async def fake_digest(*_a, **_k):
        return dig

    monkeypatch.setattr(ma, "search_initial_top3_posts", fake_search)
    monkeypatch.setattr(ma, "build_source_digest", fake_digest)

    class FakeLLM:
        is_live = True
        strict_required = False  # 走启发式续写，专注验证检索/拆分/整章链路
        async def stream_text(self, system, user, **_kwargs):
            for c in ("你在出租屋算账。\n\n天亮了。\n\n<<<CHOICES>>>\n",
                      "回电话｜接住家里的担心\n", "投简历｜用行动压住慌\n", "算清账｜把底线摆出来\n"):
                yield c
        async def chat_text(self, system, user, **_kwargs):
            return ("你做了选择，先把眼前的事实一一落实。\n---PAGE---\n局面又进了一层。\n\n"
                    "你在原地停了几秒，把退路重算一遍。\n---PAGE---\n窗外又是一个新的岔路口。\n"
                    "---KANSHAN---\n路还长。")

    retrieval_calls = {"n": 0}
    original_retrieve = ma.BranchRetrievalAgent.retrieve_suitable_post
    async def counted_retrieve(self, *args, **kwargs):
        retrieval_calls["n"] += 1
        return await original_retrieve(self, *args, **kwargs)
    monkeypatch.setattr(ma.BranchRetrievalAgent, "retrieve_suitable_post", counted_retrieve)

    digest_calls = {"n": 0}
    async def counted_digest(*_a, **_k):
        digest_calls["n"] += 1
        return dig
    monkeypatch.setattr(ma, "build_source_digest", counted_digest)

    agent = ma.MainAgent(llm=FakeLLM(), enable_prefetch=True)
    run = agent.create_run(Intent(theme="裸辞后的选择", genre="realistic", duration_estimate="short"))
    events = [ev async for ev in agent.quick_open_stream(run)]
    root = run.tree.nodes[run.tree.root_id]
    assert root.choices

    await agent.await_prefetch(run.run_id, root.node_id)
    children = [run.tree.nodes[cid] for cid in run.tree.children.get(root.node_id, [])]
    assert len(children) == len(root.choices)
    # 每个分支都调用了检索（联网搜入口）与拆分，且写出完整多页正文
    assert retrieval_calls["n"] == len(children)
    for child in children:
        assert child.prefetched is True
        assert len(child.pages) >= 2
    # 预生成阶段不污染账本
    assert len(run.ledger.timeline) == 0
    await agent.cancel_prefetch(run.run_id)


@pytest.mark.asyncio
async def test_continuation_llm_path_consumes_digest_not_raw_text(monkeypatch: pytest.MonkeyPatch) -> None:
    """续写走 LLM 时喂拆分稿五块与锚点，不喂整篇原文。"""
    from app.modules.story.agents.continuation import ContinuationWriterAgent
    from app.modules.story.agents.schemas import BranchPoint, ContinuityContext, ProtagonistPrototype

    captured: dict[str, str] = {}

    class StrictLLM:
        is_live = True
        strict_required = True
        def ensure_live(self):
            pass
        async def chat_text(self, system, user, **_kwargs):
            captured["user"] = user
            return ("你按选择先把账算清楚，把每一笔支出都摆到桌面上，房东在门口等着你的答复，"
                    "你深吸一口气把底线重新算了一遍，决定不再拖着，先把眼前最紧迫的那笔钱落实下来。"
                    "母亲又打来电话问你过得怎么样，你只说一切都还好，没有提卡里那点余额。\n"
                    "---PAGE---\n局面进了一层，你把零碎的线索和手头能动用的东西在心里过了一遍，"
                    "没敢掉以轻心，房东的语气比昨天更急，你必须在天黑之前给出一个明确的答复。\n"
                    "---KANSHAN---\n路还长，慢慢走。")
        async def chat_json(self, system, user, **_kwargs):
            return {"choices": [
                {"choice_id": "c1", "tension": "bold", "label": "直接把话说开", "hint": "不再拖着"},
                {"choice_id": "c2", "tension": "steady", "label": "先把账算清楚", "hint": "看清底线"},
            ]}

    agent = ContinuationWriterAgent(StrictLLM())
    monkeypatch.setattr(
        "app.modules.story.agents.continuation.select_genre",
        lambda _intent: __import__("app.modules.guide.prompts", fromlist=["get_pack"]).get_pack("realistic"),
    )
    digest = sa.SourceDigest(
        summary="裸辞后的第一笔账", outline="交工牌→算存款→被催租",
        characters="我、房东", timeline="离职后开始算账",
        rewrite_points="是否继续投简历",
        quote_anchors=[sa.QuoteAnchor(paragraph_index=2, quote="卡里只剩三万二", why="真实细节")],
        mode="llm",
    )
    intent = Intent(theme="裸辞后的选择", genre="realistic", duration_estimate="short")
    proto = ProtagonistPrototype(name="林舟", gender="不指定", age="26岁", identity="运营")
    ctx = ContinuityContext(protagonist_summary="林舟", world="现实", genre="realistic")
    await agent.continue_to_next_branch(
        chosen_label="先把账算清楚", current_branch_point=None, next_planned_bp=None,
        prototype=proto, intent=intent, context_before=ctx, step_index=1, total_rounds=5,
        source_digest=digest,
    )
    assert "裸辞后的第一笔账" in captured["user"]
    assert "交工牌→算存款→被催租" in captured["user"]
    assert "卡里只剩三万二" in captured["user"]
    assert "【可改写素材点】是否继续投简历" in captured["user"]


@pytest.mark.asyncio
async def test_compose_decide_and_foreshadow_roundtrip(monkeypatch: pytest.MonkeyPatch) -> None:
    """拼接 Agent 写前决策 + 伏笔种子回传；主 Agent 落账后能喂给下一章。"""
    from app.modules.story.agents.compose import StoryComposeAgent

    decisions = {
        "calls": 0,
    }

    class DecideLLM:
        is_live = True
        async def chat_json(self, system, user, *, required_keys=None, **_kwargs):
            if required_keys == ("pages",):
                # 序章生成调用：本测试只关心写前决策，返回空页让序章走兜底
                return {"pages": []}
            decisions["calls"] += 1
            assert "拆分稿" in user or "素材" in user
            return {
                "strategy": "extract",
                "fit_score": 0.5,
                "use_points": ["房东催租的真实细节"],
                "drop_points": ["答主的学历身份"],
                "fill_plan": "用主角自己的处境补足动机",
                "foreshadow_seed": ["母亲电话里没说的那件事"],
                "reason": "素材细节好但身份对不上",
            }
        async def stream_text(self, system, user, **_kwargs):
            assert "写前决策" in user
            assert "extract" in user
            assert "母亲电话里没说的那件事" in user
            for c in ("你在出租屋把账算完，房东还在门外等。\n\n",
                      "你没有立刻开门，而是先把母亲那通电话又想了一遍。\n\n",
                      "<<<CHOICES>>>\n",
                      "把账单摊开｜让房东看见你的底线\n",
                      "回母亲电话｜把隐瞒的事说出口\n",
                      "<<<FORESHADOW>>>\n",
                      "埋｜母亲电话里始终没提的那个人\n"):
                yield c

    intent = Intent(theme="裸辞后的选择", genre="realistic", duration_estimate="short")
    dig = sa.SourceDigest(
        summary="裸辞算账", outline="交牌→算账→催租", characters="我、房东",
        timeline="离职后", rewrite_points="是否回电话", mode="llm",
    )
    agent = StoryComposeAgent(DecideLLM())
    events = [ev async for ev in agent.compose_opening_stream(intent, dig, [], gap=None)]
    assert decisions["calls"] == 1
    composed = next(ev for ev in events if ev.get("event") == "composed")
    assert composed["decision"]["strategy"] == "extract"
    assert composed["foreshadow_delta"]["planted"]
    assert "母亲" in composed["foreshadow_delta"]["planted"][0]

    # 账本落账 + 再喂料闭环
    from app.modules.story.models import Ledger
    ledger = Ledger()
    ledger.apply_foreshadow_delta(composed["foreshadow_delta"], "node-1", "root")
    assert len(ledger.foreshadows) == 1
    assert ledger.foreshadows[0].is_open
    snap = ledger.foreshadow_snapshot("root")
    assert snap["open"] and "母亲" in snap["open"][0]
    # 回收
    ledger.apply_foreshadow_delta({"resolved": [snap["open"][0]]}, "node-2", "root")
    assert not ledger.foreshadows[0].is_open
    assert ledger.foreshadows[0].payoff == "" or ledger.foreshadows[0].resolved_at == "node-2"


@pytest.mark.asyncio
async def test_branch_gap_agent_derives_per_choice() -> None:
    """BranchGapAgent 读故事一次，为每个选项派生各自缺口。"""
    from app.modules.story.agents.gap import BranchGapAgent

    class GapLLM:
        is_live = True
        async def chat_json(self, system, user, **_kwargs):
            assert "分支选项" in user
            assert "[c1]" in user and "[c2]" in user
            return {"gaps": [
                {"choice_id": "c1", "missing": "缺房东逼迫下的真实代价", "gap_type": "cost",
                 "retrieval_hints": ["被催房租", "押金纠纷"]},
                {"choice_id": "c2", "missing": "缺与母亲和解的契机", "gap_type": "relationship",
                 "retrieval_hints": ["和家人坦白"]},
            ]}

    intent = Intent(theme="裸辞后的选择", genre="realistic", duration_estimate="short")
    agent = BranchGapAgent(GapLLM())
    gaps = await agent.derive_for_choices(
        narrative="你站在出租屋门口，账本摊开，房东在门外催。",
        choices=[
            {"choice_id": "c1", "label": "硬着头皮开门谈", "hint": "直面房东"},
            {"choice_id": "c2", "label": "先给母亲回电话", "hint": "坦白处境"},
        ],
        intent=intent,
    )
    assert set(gaps.keys()) == {"c1", "c2"}
    assert gaps["c1"].gap_type == "cost"
    assert gaps["c2"].gap_type == "relationship"
    assert gaps["c1"].missing != gaps["c2"].missing
    assert gaps["c1"].source == "branch_gap_llm"


@pytest.mark.asyncio
async def test_branch_gap_agent_falls_back_offline() -> None:
    """无 LLM 时每个选项用规则派生，保证离线可跑。"""
    from app.modules.story.agents.gap import BranchGapAgent

    class OfflineLLM:
        is_live = False

    intent = Intent(theme="裸辞后的选择", genre="realistic", duration_estimate="short")
    gaps = await BranchGapAgent(OfflineLLM()).derive_for_choices(
        narrative="你在出租屋算账。",
        choices=[{"choice_id": "c1", "label": "先算清底线", "hint": "看清账"}],
        intent=intent,
    )
    assert "c1" in gaps
    assert gaps["c1"].missing
