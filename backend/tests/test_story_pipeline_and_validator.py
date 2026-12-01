"""新一代故事流水线与时间线/上下文逻辑校验子 Agent 专项测试。

覆盖：
1. 首次检索仅搜 5 篇 -> 筛 Top 3 -> 生成 3 个开头候选 -> 选定定基文
2. Catch 转折点子 Agent（estimate & extract 双模式）与故事完整性判断 Tool + 续集补全循环 & 熔断
3. 定基文主人公原型抽取 + 防 OOC 多帖改写 + 题材语言润色
4. StoryValidatorAgent 时间线与上下文逻辑校验（不可逆状态、物件消耗、重复动作、状态迁移、防误杀、LLM 语义审查与闭环自动修复）
5. v2 全流程端到端 + SSE 进度流 + /api/v2/continuity/check 独立接口
"""

from __future__ import annotations

import json
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.core.config import EngineSettings
from app.infrastructure.llm import LLMGateway
from app.modules.story.service import MainAgent
from app.modules.story.models import Intent
from app.modules.story.agents import (
    BranchPoint,
    CandidateChoiceSpec,
    ContinuityContext,
    PolishAgent,
    ProtagonistExtractorAgent,
    RawPostItem,
    RewriteAgent,
    SequelQueryAgent,
    StoryCompletenessTool,
    StoryValidatorAgent,
    TimelineEventRecord,
    TurningPointCatcherAgent,
)
from app.modules.retrieval.service import search_initial_top3_posts, search_sequel_top1_post


def _make_offline_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STRICT_LLM", "false")
    monkeypatch.setenv("ENABLE_ZHIHU_CLI", "false")
    monkeypatch.setenv("ENABLE_WEB_FALLBACK", "false")
    # 配置现在真的被检索读取了；离线用例固定成原来的 5/5，避免依赖线上调参值。
    monkeypatch.setenv("INITIAL_RETRIEVE_COUNT", "5")
    monkeypatch.setenv("DYNAMIC_REFETCH_COUNT", "5")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "")
    monkeypatch.setenv("ARK_API_KEY", "")
    monkeypatch.setattr(LLMGateway, "is_live", property(lambda self: False))


# =========================================================================
# 1. 首次检索 5 篇 -> Top 3 -> 3 开头 -> 锁定定基文
# =========================================================================


@pytest.mark.asyncio
async def test_initial_search_limits_to_five_and_prepares_three_openings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _make_offline_env(monkeypatch)
    intent = Intent(
        theme="28岁大厂运营想裸辞休息半年",
        tone="冷静写实",
        keywords=["裸辞", "空窗期"],
        duration_estimate="short",
        genre="realistic",
    )
    fetched, top3, _meta = await search_initial_top3_posts(intent, fetch_count=5, top_k=3)
    assert 1 <= len(fetched) <= 5
    assert len(top3) == 3
    assert len({p.content_id for p in top3}) == 3

    agent = MainAgent()
    run = agent.create_run(intent)
    candidates = await agent.prepare_openings(run)
    assert run.status == "selecting_opening"
    assert len(candidates) == 3
    assert {c.source_post_id for c in candidates} == {p.content_id for p in top3}
    assert all(c.opening_text.strip() for c in candidates)

    chosen = candidates[1]
    root = await agent.confirm_opening(run, chosen.opening_id)
    assert run.status == "running"
    assert run.blueprint is not None
    assert run.blueprint.selected_opening_id == chosen.opening_id
    assert run.blueprint.base_post is not None
    assert run.blueprint.base_post.content_id == chosen.source_post_id
    assert root.choices and len(root.choices) == 3


# =========================================================================
# 2. 故事完整性评估 Tool + Catch(estimate) + 续集补搜循环 & 熔断
# =========================================================================


@pytest.mark.asyncio
async def test_completeness_loop_and_sequel_circuit_breaker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _make_offline_env(monkeypatch)
    short_base = RawPostItem(
        content_id="base_gaokao_1",
        title="高考结束那天晚上",
        content_text="高考最后一科交卷走出考场时外面刚下过雨，我和同桌站在校门口商量暑假要不要打份零工，还没有填报志愿，后面会发生什么心里一点底也没有。",
        story_signal=0.75,
    )
    sequel_summer = RawPostItem(
        content_id="seq_gaokao_2",
        title="高考后的暑假填报志愿经历",
        content_text=(
            "高考结束后的第七天成绩出来了，虽然刚过一本线，但家里为了选专业吵了一架。"
            "后来七月中旬我去了家附近的奶茶店打工，每天站八个小时才挣一百二，直到八月初录取通知书寄到家里，才算正式开启大一前的准备。"
        ),
        story_signal=0.82,
    )

    intent = Intent(
        theme="高考结束后的暑假与大一抉择",
        tone="先抑后扬",
        keywords=["高考", "暑假", "志愿"],
        duration_estimate="5分钟",
        genre="realistic",
    )
    tp_agent = TurningPointCatcherAgent()
    comp_tool = StoryCompletenessTool()
    sq_agent = SequelQueryAgent()

    # 1) 只有短定基文时 -> 数字不达标 & 完整性不达标
    est1 = await tp_agent.estimate_turning_points([short_base], intent)
    verdict1 = await comp_tool.evaluate([short_base], est1, target_branch_count=5, intent=intent)
    assert verdict1.is_complete is False
    assert verdict1.branch_count_ok is False
    assert verdict1.chars_ok is False
    assert verdict1.current_stop_point
    assert verdict1.sequel_direction

    # 2) 生成续集检索词必须围绕后续发展（暑假/志愿/大一）且不与历史重复
    q1 = await sq_agent.generate_sequel_queries([short_base], verdict1, intent, round_index=1)
    assert len(q1) >= 1
    assert any(k in " ".join(q1) for k in ("暑假", "志愿", "大一", "大学"))

    # 3) 测试续集检索去重与 MainAgent 熔断保护
    monkeypatch.setattr(
        "app.modules.story.service.search_initial_top3_posts",
        lambda *a, **kw: _async_return(([short_base], [short_base], {"queries": []})),
    )

    seq_calls: list[set[str]] = []

    async def fake_sequel_search(it, queries, *, exclude_content_ids, fetch_count=5, gap=None, topic_hint=None):
        seq_calls.append(set(exclude_content_ids))
        if sequel_summer.content_id not in exclude_content_ids:
            return sequel_summer, {"queries": queries}
        return None, {"queries": queries}

    monkeypatch.setattr("app.modules.story.service.search_sequel_top1_post", fake_sequel_search)

    agent = MainAgent(max_sequel_rounds=3)
    run = agent.create_run(intent)
    cands = await agent.prepare_openings(run)
    await agent.confirm_opening(run, cands[0].opening_id)

    assert run.blueprint is not None
    collected_ids = [p.content_id for p in run.blueprint.collected_posts]
    assert collected_ids[0] == "base_gaokao_1"
    assert "seq_gaokao_2" in collected_ids
    assert len(seq_calls) >= 2
    assert "base_gaokao_1" in seq_calls[0]
    assert run.blueprint.needs_llm_bridge is True


async def _async_return(val):
    return val


# =========================================================================
# 3. 定基文原型抽取 + 防 OOC 改写 + 润色 + Catch(extract)
# =========================================================================


@pytest.mark.asyncio
async def test_prototype_rewrite_polish_and_extract_branch_points(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _make_offline_env(monkeypatch)
    intent = Intent(
        theme="26岁互联网运营存款三万犹豫要不要裸辞",
        tone="克制、真实",
        keywords=["裸辞", "存款"],
        duration_estimate="5分钟",
        genre="realistic",
    )
    base_post = RawPostItem(
        content_id="p_base",
        title="存款三万块我到底该不该离职",
        content_text="26岁在互联网公司做运营，存款只剩三万块，房租每月三千二。每天加班到十点，微凉的空气里看着账单发呆，却一直忍住没把辞职信发出去。",
    )
    seq_post = RawPostItem(
        content_id="p_seq",
        title="接外包过渡的两个月",
        content_text="后来周三晚上前同事给我转了一个两千八的短期文案单子。我下班后花了四天做完交付，手里终于多了点周转现金，心里也稳了些。",
    )

    proto = await ProtagonistExtractorAgent().extract_from_base_post(base_post, intent)
    assert proto.name
    assert proto.source_post_id == "p_base"
    assert len(proto.ooc_redlines) >= 2

    rewritten = await RewriteAgent().rewrite_story(
        [base_post, seq_post], proto, intent, target_branch_count=5
    )
    assert "你" in rewritten
    assert proto.name in rewritten

    polished, score, notes = await PolishAgent().polish_story(rewritten, intent, proto)
    assert "微凉的空气" not in polished
    assert 0.0 < score <= 1.0
    assert notes

    bps = await TurningPointCatcherAgent().extract_branch_points(polished, 5, intent, proto)
    assert len(bps) == 5
    for idx, bp in enumerate(bps, start=1):
        assert bp.order == idx
        assert bp.what_happened_before
        assert bp.background
        assert bp.decision_trigger
        assert bp.segment_text


# =========================================================================
# 4. 重点：StoryValidatorAgent 时间线与上下文逻辑校验子 Agent 专项测试
# =========================================================================


@pytest.mark.asyncio
async def test_validator_catches_irreversible_resignation_breakup_move_and_disposed_object(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _make_offline_env(monkeypatch)
    validator = StoryValidatorAgent()

    # 场景 A：前面已经明确“提交辞职并办完离职离开原公司” -> 后面不能再选辞职，也不能选留在公司/先保住收入
    ctx_resigned = ContinuityContext(
        genre="realistic",
        step_index=2,
        total_stages=8,
        phase_score=0.35,
        past_events=[
            TimelineEventRecord(
                seq=1,
                step_index=1,
                chosen_action="直接把辞职信交给主管并办完离职交接",
                narrative_excerpt="周五下午你把工牌交回前台，走出了写字楼大门。",
            )
        ],
        past_choices=["直接把辞职信交给主管并办完离职交接"],
        current_narrative="离职后第一个周一早晨，你在出租屋对着简历和房租账单盘算接下来的去向。",
    )
    bad_choices_a = [
        CandidateChoiceSpec(choice_id="c1", label="辞了再说，明天就把辞职信交给主管", tension="bold"),
        CandidateChoiceSpec(choice_id="c2", label="先保住手里的收入，留在公司边干边看", tension="steady"),
        CandidateChoiceSpec(choice_id="c3", label="联系之前合作过的客户试水短期咨询单", tension="twist"),
    ]
    report_a = await validator.audit_choices(ctx_resigned, bad_choices_a)
    assert report_a.passed is False
    bad_cids_a = {i.choice_id for i in report_a.issues}
    assert {"c1", "c2"}.issubset(bad_cids_a)
    assert "c3" not in bad_cids_a

    # 验证闭环自动修复：修复后通过校验且 3 个选项均合法不雷同
    repaired_a, final_rep_a = await validator.audit_and_repair_choices(ctx_resigned, bad_choices_a)
    assert final_rep_a.passed is True
    assert set(final_rep_a.repaired_choice_ids) == {"c1", "c2"}
    assert len(repaired_a) == 3
    assert repaired_a[2].label == bad_choices_a[2].label

    # 场景 B：前面已分手并拉黑断联 -> 禁选提分手或装作未挑破
    ctx_broke_up = ContinuityContext(
        genre="romance",
        step_index=3,
        total_stages=8,
        phase_score=0.45,
        past_events=[
            TimelineEventRecord(
                seq=1,
                step_index=2,
                chosen_action="当面提分手并拉黑了对方的微信",
                narrative_excerpt="你拎着箱子搬出合租屋，把对方所有联系方式都删干净了。",
            )
        ],
        past_choices=["当面提分手并拉黑了对方的微信"],
        current_narrative="搬进新出租屋的第三天夜里，桌子上只剩一台安静的笔记本电脑。",
    )
    report_b = await validator.audit_choices(
        ctx_broke_up,
        [
            CandidateChoiceSpec(choice_id="c1", label="约对方出来当面提分手把话说绝", tension="bold"),
            CandidateChoiceSpec(choice_id="c2", label="先不急着说破，装作没挑破继续维持现状", tension="steady"),
            CandidateChoiceSpec(choice_id="c3", label="换个作息把生活重心拉回手头工作", tension="twist"),
        ],
    )
    assert report_b.passed is False
    assert {"c1", "c2"}.issubset({i.choice_id for i in report_b.issues})

    # 场景 C：前面已退租搬离老屋 -> 禁选再次搬离这栋楼 或 退回屋里反锁门
    ctx_moved = ContinuityContext(
        genre="horror",
        step_index=2,
        total_stages=6,
        phase_score=0.4,
        past_events=[
            TimelineEventRecord(
                seq=1,
                step_index=1,
                chosen_action="连夜退租搬离这栋老楼",
                narrative_excerpt="你拖着行李箱办完退租离开了那栋老楼，住进了离地铁站不远的快捷酒店。",
            )
        ],
        past_choices=["连夜退租搬离这栋老楼"],
        current_narrative="酒店窗外车流不断，但手机里又弹出一张旧纸条照片。",
    )
    report_c = await validator.audit_choices(
        ctx_moved,
        [
            CandidateChoiceSpec(choice_id="c1", label="退回屋里反锁房门拉紧窗帘等天亮", tension="steady"),
            CandidateChoiceSpec(choice_id="c2", label="立刻收拾必需品离开这栋楼", tension="twist"),
            CandidateChoiceSpec(choice_id="c3", label="白天去社区档案馆打听那栋楼的旧住户", tension="bold"),
        ],
    )
    assert report_c.passed is False
    assert {"c1", "c2"}.issubset({i.choice_id for i in report_c.issues})

    # 场景 D：通用不可逆物件处置（已把那本日记本彻底烧掉）-> 禁止再翻看/核对/烧掉它
    ctx_burned = ContinuityContext(
        genre="suspense",
        step_index=3,
        total_stages=8,
        phase_score=0.48,
        current_narrative="昨晚在阳台铁桶里你亲手把那本日记本彻底烧掉了，灰烬冲进了下水道。",
    )
    report_d = await validator.audit_choices(
        ctx_burned,
        [
            CandidateChoiceSpec(choice_id="c1", label="翻开那本日记本再核对一遍日期", tension="steady"),
            CandidateChoiceSpec(choice_id="c2", label="干脆把日记本烧毁以免留下把柄", tension="bold"),
            CandidateChoiceSpec(choice_id="c3", label="去楼下监控室查看昨晚来访记录", tension="twist"),
        ],
    )
    assert report_d.passed is False
    assert {"c1", "c2"}.issubset({i.choice_id for i in report_d.issues})


@pytest.mark.asyncio
async def test_validator_avoids_false_positives_and_handles_reversion_and_duplicates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _make_offline_env(monkeypatch)
    validator = StoryValidatorAgent()

    # 1. 防误杀：前文只是在犹豫/打算/草稿箱没交辞职信 -> 辞职和留任选项都必须合法通过！
    ctx_hesitating = ContinuityContext(
        genre="realistic",
        step_index=1,
        total_stages=8,
        phase_score=0.18,
        current_narrative=(
            "凌晨两点你盯着草稿箱里写了一半的辞职信，犹豫要不要明天提交辞职，甚至差点就把那本日记本烧掉了。"
            "最终你还是忍住没交出去，把写好的辞呈存回草稿箱。"
        ),
    )
    hesitating_choices = [
        CandidateChoiceSpec(choice_id="c1", label="明天一早直接提交辞职报告", tension="bold"),
        CandidateChoiceSpec(choice_id="c2", label="先留在工位保住收入观察两个月", tension="steady"),
        CandidateChoiceSpec(choice_id="c3", label="翻开日记本再算清楚手里的存款底线", tension="twist"),
    ]
    rep_ok = await validator.audit_choices(ctx_hesitating, hesitating_choices)
    assert rep_ok.passed is True
    assert rep_ok.issues == []

    # 2. 状态迁移：先离职 -> 后来又正式入职新公司上班 -> 不应被旧离职状态锁死
    ctx_reemployed = ContinuityContext(
        genre="realistic",
        step_index=5,
        total_stages=8,
        phase_score=0.65,
        past_events=[
            TimelineEventRecord(
                seq=1,
                step_index=1,
                chosen_action="递交辞呈离开大厂",
                narrative_excerpt="你办完离职走出了写字楼。",
            ),
            TimelineEventRecord(
                seq=2,
                step_index=4,
                chosen_action="接下新公司的入职邀请",
                narrative_excerpt="周一早上你去新公司报到并签了新劳动合同正式入职上班。",
            ),
        ],
        past_choices=["递交辞呈离开大厂", "接下新公司的入职邀请"],
        current_narrative="入职新公司一个月后，新主管让你接手一个棘手的跨部门烂摊子项目。",
    )
    rep_reemp = await validator.audit_choices(
        ctx_reemployed,
        [
            CandidateChoiceSpec(choice_id="c1", label="先保住手里的收入，留在公司稳住试用期", tension="steady"),
            CandidateChoiceSpec(choice_id="c2", label="直接当面要求明确项目权责再接手", tension="bold"),
            CandidateChoiceSpec(choice_id="c3", label="拉上同组技术骨干一起拆解核心难点", tension="twist"),
        ],
    )
    assert rep_reemp.passed is True

    # 3. 重复历史抉择 & OOC 红线拦截
    ctx_dup_ooc = ContinuityContext(
        genre="realistic",
        step_index=2,
        total_stages=8,
        phase_score=0.30,
        ooc_redlines=["绝不会借高利贷周转"],
        past_choices=["找前同事打听行业内推机会"],
        current_narrative="朋友给了你两家创业公司的简历投递邮箱。",
    )
    rep_dup = await validator.audit_choices(
        ctx_dup_ooc,
        [
            CandidateChoiceSpec(choice_id="c1", label="找前同事打听一下行业内推机会", tension="twist"),
            CandidateChoiceSpec(choice_id="c2", label="干脆去借高利贷把下个月房租填上", tension="bold"),
            CandidateChoiceSpec(choice_id="c3", label="把作品集整理好发到那两个内推邮箱", tension="steady"),
        ],
    )
    assert rep_dup.passed is False
    types = {i.conflict_type for i in rep_dup.issues}
    assert "duplicate_action" in types
    assert "ooc_violation" in types


@pytest.mark.asyncio
async def test_validator_hybrid_llm_semantic_check_and_repair(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 Live LLM 模式下 StoryValidatorAgent 结合语义审查拦截隐性逻辑矛盾并自动修复。"""
    monkeypatch.setattr(LLMGateway, "is_live", property(lambda self: True))
    gw = LLMGateway(EngineSettings(deepseek_api_key="sk-fake", strict_llm=True))

    async def fake_chat_json(system: str, user: str, **kwargs):
        return {
            "passed": False,
            "irreversible_states": ["角色A昨天已乘坐高铁离开本市前往上海"],
            "issues": [
                {
                    "choice_id": "c1",
                    "conflict_type": "context_contradiction",
                    "severity": "critical",
                    "evidence_from_story": "前文写明张磊昨晚已乘高铁离开去了上海",
                    "reason": "主角无法现在下楼敲张磊家的门当面对质",
                    "suggested_label": "直接拨打张磊的视频电话当面核实昨晚的转账记录",
                    "suggested_hint": "跨城视频对质，不怕对方继续推诿",
                }
            ],
        }

    monkeypatch.setattr(gw, "chat_json", fake_chat_json)
    validator = StoryValidatorAgent(gw)
    ctx = ContinuityContext(
        genre="suspense",
        step_index=3,
        total_stages=6,
        phase_score=0.5,
        current_narrative="昨晚九点张磊已经拖着行李坐高铁去上海入职了，屋里早空了。",
    )
    choices = [
        CandidateChoiceSpec(choice_id="c1", label="立刻下楼敲张磊出租屋的门当面对质", tension="bold"),
        CandidateChoiceSpec(choice_id="c2", label="先把转账截图备份再核对时间线", tension="steady"),
        CandidateChoiceSpec(choice_id="c3", label="去找房东打听张磊退租前最后见了谁", tension="twist"),
    ]
    repaired, rep = await validator.audit_and_repair_choices(ctx, choices)
    assert rep.passed is True
    assert "c1" in rep.repaired_choice_ids
    assert "视频电话" in repaired[0].label


# =========================================================================
# 5. /api/v2 全流程端到端 + SSE 进度推送 + /continuity/check 测试
# =========================================================================


@pytest.mark.asyncio
async def test_api_v2_three_openings_sse_confirm_and_full_playthrough(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules import api_v2_router as core_router
    from app.modules.story.router import confirm_opening_stream
    from app.main import create_app

    _make_offline_env(monkeypatch)
    # 校验主应用挂载的新接口路径契约
    full_paths = create_app().openapi()["paths"]
    for route in (
        "/api/v2/stories/{run_id}/openings",
        "/api/v2/stories/{run_id}/openings/{opening_id}/confirm",
        "/api/v2/stories/{run_id}/openings/{opening_id}/confirm/stream",
        "/api/v2/stories/{run_id}/blueprint",
        "/api/v2/continuity/check",
    ):
        assert route in full_paths

    app = FastAPI()
    app.include_router(core_router)
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. 建局
        cr = await client.post(
            "/api/v2/stories",
            json={
                "entry_mode": "guided",
                "intent": {
                    "situation": "27岁想裸辞又怕空窗期找不到下家",
                    "tone": "冷静写实",
                    "genre": "realistic",
                    "duration_estimate": "5分钟",
                },
            },
        )
        assert cr.status_code == 200
        run_id = cr.json()["run"]["run_id"]

        # 2. 获取 Top 3 开头候选
        op_resp = await client.post(f"/api/v2/stories/{run_id}/openings")
        assert op_resp.status_code == 200
        cands = op_resp.json()["candidates"]
        assert len(cands) == 3
        chosen_opening = cands[1]["opening_id"]

        # 3. 验证确认开局 SSE 路由（直接消费 StreamingResponse.body_iterator 绕开沙箱 _ssl 对 anyio 的限制）
        from app.modules.auth.service import Actor
        import hashlib
        cookie_token = client.cookies["lks_anon"]
        actor = Actor(anon_token=hashlib.sha256(cookie_token.encode()).hexdigest())
        sse_response = await confirm_opening_stream(run_id, chosen_opening, actor=actor)
        assert sse_response.media_type == "text/event-stream"
        sse_chunks = [chunk async for chunk in sse_response.body_iterator]
        sse_text = "".join(
            chunk.decode("utf-8") if isinstance(chunk, bytes) else str(chunk)
            for chunk in sse_chunks
        )
        events: list[tuple[str, dict]] = []
        for frame in sse_text.strip().split("\n\n"):
            ev_name, data_str = "", ""
            for line in frame.splitlines():
                if line.startswith("event:"):
                    ev_name = line[6:].strip()
                elif line.startswith("data:"):
                    data_str = line[5:].strip()
            if ev_name and data_str:
                events.append((ev_name, json.loads(data_str)))

        progress_stages = [d.get("stage") for name, d in events if name == "progress"]
        assert "base_post_locked" in progress_stages
        assert "extract_protagonist" in progress_stages
        assert "rewrite_story" in progress_stages
        assert "polish_story" in progress_stages
        assert "extract_branches" in progress_stages
        done_ev = next(d for name, d in events if name == "done")
        cur_node = done_ev["root"]
        assert cur_node["branch_point"]["what_happened_before"]
        assert cur_node["branch_point"]["background"]
        assert cur_node["branch_point"]["decision_trigger"]
        assert cur_node["validation_report"]["passed"] is True
        assert len(cur_node["choices"]) == 3

        # 4. 查看蓝图档案
        bp_resp = await client.get(f"/api/v2/stories/{run_id}/blueprint")
        assert bp_resp.status_code == 200
        bp_data = bp_resp.json()["blueprint"]
        assert bp_data["selected_opening_id"] == chosen_opening
        assert bp_data["protagonist_prototype"]["ooc_redlines"]
        assert len(bp_data["branch_points"]) == 4

        # 5. 走完所有分支点直到结局
        steps = 0
        while not cur_node["is_ending"] and steps < 10:
            steps += 1
            ch_resp = await client.post(
                f"/api/v2/stories/{run_id}/nodes/{cur_node['node_id']}/choose",
                json={"choice_id": cur_node["choices"][0]["choice_id"]},
            )
            assert ch_resp.status_code == 200
            payload = ch_resp.json()
            cur_node = payload["node"]
            if not cur_node["is_ending"]:
                assert cur_node["validation_report"]["passed"] is True

        assert steps == 4
        assert cur_node["is_ending"] is True
        run_detail = (await client.get(f"/api/v2/stories/{run_id}")).json()["run"]
        assert run_detail["status"] == "completed"
        assert any(s.get("role") == "定基文" for s in run_detail["sources"])

        # 6. 独立连续性校验接口
        check_resp = await client.post(
            "/api/v2/continuity/check",
            json={
                "repair": True,
                "context": {
                    "genre": "realistic",
                    "step_index": 2,
                    "total_stages": 5,
                    "phase_score": 0.4,
                    "current_narrative": "上周你已经交还工牌正式离职。",
                },
                "choices": [
                    {"choice_id": "c1", "label": "明天再提交辞职信", "tension": "bold"},
                    {"choice_id": "c2", "label": "继续投简历约行业面试", "tension": "steady"},
                ],
            },
        )
        assert check_resp.status_code == 200
        chk = check_resp.json()
        assert chk["report"]["passed"] is True
        assert "c1" in chk["report"]["repaired_choice_ids"]

        # 7. 验证非流式 JSON 版 /confirm 接口也能通过 HTTP 正常返回 root + blueprint
        cr2 = await client.post(
            "/api/v2/stories",
            json={
                "entry_mode": "guided",
                "intent": {"situation": "准备辞职回老家做小生意", "tone": "冷静写实", "duration_estimate": "5分钟"},
            },
        )
        run2_id = cr2.json()["run"]["run_id"]
        op2 = (await client.post(f"/api/v2/stories/{run2_id}/openings")).json()["candidates"]
        conf2 = await client.post(f"/api/v2/stories/{run2_id}/openings/{op2[0]['opening_id']}/confirm")
        assert conf2.status_code == 200
        assert conf2.json()["blueprint"]["selected_opening_id"] == op2[0]["opening_id"]
        assert conf2.json()["root"]["choices"]


# =========================================================================
# 6. 融合架构能力：游玩期动态知乎检索/续写回退 + 自由分支 + N=1 预生成 + 结构化账本 + 聊天收集
# =========================================================================


@pytest.mark.asyncio
async def test_branch_dynamic_retrieval_hit_and_fallback_to_continuation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _make_offline_env(monkeypatch)
    from app.modules.story.agents.schemas import RawPostItem

    agent = MainAgent(enable_prefetch=False)
    intent = Intent(
        theme="28岁大厂运营裸辞后的三个月过渡",
        tone="冷静写实",
        keywords=["裸辞", "空窗期", "求职"],
        duration_estimate="5分钟",
    )
    run = agent.create_run(intent)
    await agent.prepare_openings(run)
    assert run.blueprint and run.blueprint.opening_candidates
    root = await agent.confirm_opening(run, run.blueprint.opening_candidates[0].opening_id)

    # Case A：模拟检索到一篇贴合分支且未用过的知乎原帖 -> 触发融合续写并录入分支补搜出处
    matched_post = RawPostItem(
        content_id="dyn-hit-001",
        title="裸辞第三个月我接了外包顾问单扛过房租压力",
        author_name="匿名运营人",
        url="https://zhihu.com/question/99001",
        content_text=(
            "辞职两个月后银行卡余额快见底了，我没有继续死磕大厂全职投递，而是联系了之前共事过的一位老熟人，"
            "先接了一个为期两周的短期外包梳理项目。那笔八千块的回款虽然远比不上以前月薪，"
            "却实打实帮我把月底的房租和下个月社保垫上了，夜里睡不着觉的焦虑一下子松了一半。"
            "更意外的是，正是靠着这个外包项目里认识的新业务负责人，我慢慢摸出了一套靠真实能力接单和筛选团队的新路子，"
            "不再盲目把所有时间都押在无止境的常规面试上。"
        ),
        story_signal=0.88,
        retrieval_source="live_api",
    )

    async def fake_sequel_hit(*args, **kwargs):
        return [matched_post], {"breakdown": {"live_api": 1}}

    monkeypatch.setattr(
        "app.modules.retrieval.branch_retrieval.search_sequel_posts",
        fake_sequel_hit,
    )
    node1 = await agent.choose(run, root.node_id, root.choices[0].choice_id)
    assert node1.branch_retrieval is not None
    assert node1.branch_retrieval["matched"] is True
    assert node1.branch_retrieval["mode"] == "zhihu_matched_blend"
    assert node1.branch_retrieval["post_id"] == "dyn-hit-001"
    assert "八千块" in node1.narrative or "两周的短期外包" in node1.narrative
    assert any(p.content_id == "dyn-hit-001" for p in run.blueprint.branch_fetched_posts)
    sources = agent.collect_sources(run)
    assert any(s.get("source_id") == "dyn-hit-001" and s.get("role") == "分支补搜" for s in sources)

    # Case B：模拟检索返回明显跑题短帖 -> evaluate_suitability 拒绝 -> 自动回退续写 Agent
    off_topic_short = RawPostItem(
        content_id="dyn-bad-002",
        title="考研二战倒计时三个月怎么背政治",
        author_name="研友",
        content_text="考研专业课每天背两章就可以了，时间还够。",
        story_signal=0.6,
        retrieval_source="local_corpus",
    )

    async def fake_sequel_miss(*args, **kwargs):
        return [off_topic_short], {"breakdown": {"local_corpus": 1}}

    monkeypatch.setattr(
        "app.modules.retrieval.branch_retrieval.search_sequel_posts",
        fake_sequel_miss,
    )
    node2 = await agent.choose(run, node1.node_id, node1.choices[0].choice_id)
    assert node2.branch_retrieval is not None
    assert node2.branch_retrieval["matched"] is False
    assert node2.branch_retrieval["mode"] == "llm_continuation_fallback"
    assert len(node2.pages) >= 5
    assert node2.validation_report and node2.validation_report["passed"] is True


@pytest.mark.asyncio
async def test_custom_free_text_branch_and_continuity_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _make_offline_env(monkeypatch)
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from app.common import deps as core_api
    from app.modules import api_v2_router

    monkeypatch.setenv("V2_ENABLE_PREFETCH", "false")
    core_api._RUNS.clear()
    core_api._AGENT = MainAgent(enable_prefetch=False)

    app = FastAPI()
    app.include_router(api_v2_router)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        create_resp = await client.post(
            "/api/v2/stories",
            json={
                "entry_mode": "guided",
                "intent": {
                    "situation": "28岁大厂运营决定裸辞后重新找出路",
                    "tone": "冷静写实",
                    "duration_estimate": "5分钟",
                },
            },
        )
        run_id = create_resp.json()["run"]["run_id"]
        op_resp = await client.post(f"/api/v2/stories/{run_id}/openings")
        opening_id = op_resp.json()["candidates"][0]["opening_id"]
        conf_resp = await client.post(
            f"/api/v2/stories/{run_id}/openings/{opening_id}/confirm"
        )
        root_node = conf_resp.json()["root"]

        # 1. 空选择返回 400
        bad_resp = await client.post(
            f"/api/v2/stories/{run_id}/nodes/{root_node['node_id']}/choose",
            json={},
        )
        assert bad_resp.status_code == 400

        # 2. HTTP 提交自由文本自定义分支
        custom_resp = await client.post(
            f"/api/v2/stories/{run_id}/nodes/{root_node['node_id']}/choose",
            json={"custom_choice": "约两位老同行合开一个轻量化运营工作室试试水"},
        )
        assert custom_resp.status_code == 200
        c_data = custom_resp.json()
        assert c_data["node"]["is_custom_choice"] is True
        assert "轻量化运营工作室" in c_data["node"]["chosen_from_label"]
        assert len(c_data["node"]["pages"]) >= 5
        assert c_data["branch_retrieval"] is not None

        # 3. 验证当自定义分支与前文不可逆事实冲突时（已离职后又输入回工位上班），注入防吃书守护并平滑推进
        run_obj = core_api._RUNS[run_id]
        n_after_resign = await core_api._AGENT.choose(
            run_obj,
            c_data["node"]["node_id"],
            custom_choice="正式递交辞呈把工牌交回前台彻底离职",
        )
        assert "已离职" in (n_after_resign.ledger_delta or {}).get("added_tags", [])
        n_guard = await core_api._AGENT.choose(
            run_obj,
            n_after_resign.node_id,
            custom_choice="干脆留在原公司工位接着写本周运营周报",
        )
        assert n_guard.branch_retrieval is not None
        assert n_guard.branch_retrieval.get("continuity_guard_note")
        assert "没有推翻先前发生的一切" in n_guard.narrative


@pytest.mark.asyncio
async def test_n1_lookahead_prefetch_cache_hit_sibling_freeze_and_no_ledger_pollution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _make_offline_env(monkeypatch)
    agent = MainAgent(enable_prefetch=True)
    intent = Intent(
        theme="28岁大厂运营想裸辞休息半年",
        tone="冷静写实",
        keywords=["裸辞", "空窗期"],
        duration_estimate="5分钟",
    )
    run = agent.create_run(intent)
    await agent.prepare_openings(run)
    root = await agent.confirm_opening(run, run.blueprint.opening_candidates[0].opening_id)

    # 等待 N=1 后台静默预生成把 root 下 3 个候选全铺完
    await agent.await_prefetch(run.run_id, root.node_id)
    child_ids = run.tree.children.get(root.node_id, [])
    assert len(child_ids) == 3
    for cid in child_ids:
        assert run.tree.nodes[cid].prefetched is True
        assert run.tree.frozen[cid] == "active"

    # 关键断言：预生成阶段不得提前污染因果账本或蓝图档案
    assert len(run.ledger.timeline) == 1
    assert len(run.ledger.events) == 1
    assert len(run.blueprint.branch_retrieval_logs) == 0
    assert len(run.blueprint.branch_fetched_posts) == 0
    assert set(agent.node_view(run, root.node_id)["prefetch_ready_choice_ids"]) == {
        c.choice_id for c in root.choices
    }

    # 选中第 1 个选项 -> 直接命中缓存、其余两个兄弟被冻结、仅提交当前分支的结构化账本
    picked_cid = root.choices[0].choice_id
    chosen = await agent.choose(run, root.node_id, picked_cid)
    assert chosen.prefetched is True
    assert run.tree.frozen[chosen.node_id] == "current"
    frozen_sibs = [cid for cid in child_ids if cid != chosen.node_id]
    assert len(frozen_sibs) == 2
    assert all(run.tree.frozen[sib] == "frozen" for sib in frozen_sibs)
    assert len(run.ledger.timeline) == 2
    assert run.ledger.timeline[-1].when
    assert run.ledger.events[-1].cause
    assert len(run.blueprint.branch_retrieval_logs) == 1

    # 验证结构化配角人物与标签回写
    delta_with_char = await agent.ledger_updater.extract_delta(
        chosen_label="当面约主管陈总把离职手续办完",
        narrative="周三下午你去找部门主管陈总当面递交辞呈并把工牌交回前台彻底离职，陈总皱眉提醒了几个项目交接时间。",
        prototype=run.blueprint.protagonist_prototype,
        existing_persons=run.ledger.persons,
        step_index=2,
        prior_active_tags=set(),
    )
    assert "已离职" in delta_with_char.added_tags
    assert any("陈总" in str(ch.get("name")) for ch in delta_with_char.new_characters)

    await agent.cancel_prefetch(run.run_id)


@pytest.mark.asyncio
async def test_api_v2_guide_chat_multiturn_collection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _make_offline_env(monkeypatch)
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from app.common import deps as core_api
    from app.modules import api_v2_router

    app = FastAPI()
    app.include_router(api_v2_router)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 第 1 轮：AI 开场，需收集表一五项必填（story_wish / tone / time_budget / protagonist_gender / writing_style）
        r1 = await client.post("/api/v2/guide/chat", json={"messages": []})
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["ready"] is False
        assert d1["missing_fields"] == [
            "story_wish", "tone", "time_budget", "protagonist_gender", "writing_style",
        ]
        assert set(d1["tables"]) == {"schema_version", "user_facts", "derived", "locks", "causality_ledger"}
        assert "intent" not in d1  # 五字段 Intent 已从入口删除
        assert d1["tables"]["schema_version"] == "story-weaver.intent.v2"
        assert d1["ask_user"]["questions"][0]["targetField"] == "story_wish"
        assert len(d1["ask_user"]["questions"][0]["options"]) == 8  # 题材八项
        assert d1["meta"]["sources"] is not None

        # 第 2 轮：用户一句话把前三项说完 → 仅剩 protagonist_gender 和 writing_style
        msgs2 = [
            {"role": "user", "content": "修仙爽文，一路打脸，二十分钟"},
        ]
        r2 = await client.post(
            "/api/v2/guide/chat",
            json={"messages": msgs2, "tables": d1["tables"], "meta": d1["meta"]},
        )
        assert r2.status_code == 200
        d2 = r2.json()
        assert d2["missing_fields"] == ["protagonist_gender", "writing_style"]
        assert d2["need_confirm"] is False
        assert d2["ready"] is False
        assert d2["ask_user"]["questions"][0]["targetField"] == "protagonist_gender"
        assert [o["label"] for o in d2["ask_user"]["questions"][0]["options"]] == ["男主", "女主", "都行"]
        assert d2["meta"]["sources"]["time_budget"] == "user"

        # 第 3 轮：用户回答第 4 题「女主」 → 进入第 5 题 writing_style（无自定义，默认在最后）
        msgs3 = [*msgs2, {"role": "user", "content": "女主"}]
        r3_gender = await client.post(
            "/api/v2/guide/chat",
            json={
                "messages": msgs3,
                "tables": d2["tables"],
                "meta": d2["meta"],
                "answers": {"protagonist_gender": "女主"},
            },
        )
        assert r3_gender.status_code == 200
        d3_gender = r3_gender.json()
        assert d3_gender["missing_fields"] == ["writing_style"]
        style_q = d3_gender["ask_user"]["questions"][0]
        assert style_q["targetField"] == "writing_style"
        assert style_q["allowCustom"] is False
        assert [o["label"] for o in style_q["options"]] == ["古风", "网文", "现代", "日轻", "默认"]

        # 第 4 轮：用户选择「日轻」 → 五项齐备进入确认表
        msgs3b = [*msgs3, {"role": "user", "content": "日轻"}]
        r3 = await client.post(
            "/api/v2/guide/chat",
            json={
                "messages": msgs3b,
                "tables": d3_gender["tables"],
                "meta": d3_gender["meta"],
                "answers": {"writing_style": "日轻"},
            },
        )
        assert r3.status_code == 200
        d3 = r3.json()
        assert d3["missing_fields"] == []
        assert d3["need_confirm"] is True
        assert d3["ready"] is False  # 未确认前不算完成
        t3 = d3["tables"]
        assert t3["user_facts"]["story_wish"] and t3["user_facts"]["tone"]
        assert t3["user_facts"]["time_budget"]["minutes"] == 20
        assert t3["user_facts"]["protagonist_gender"] == "female"
        assert t3["user_facts"]["writing_style"] == "light_novel"
        # 表二：从表一推导出的检索方向与故事发动机
        assert t3["derived"]["retrieval_queries"]
        assert t3["derived"]["story_engine"]
        # 表三：写开头前定死的锚定项（按用户选择锁定女性）
        assert t3["locks"]["anchored"]["genre"]
        assert t3["locks"]["anchored"]["era_place"]
        assert t3["locks"]["anchored"]["gender"] == "女"
        assert t3["locks"]["immutable"]["narrative_person"] == "second_person"
        assert d3["meta"]["sources"]["protagonist_gender"] == "user"
        assert d3["meta"]["sources"]["writing_style"] == "user"

        # 第 5 轮：用户确认 → ready，三表作为唯一契约交给下游
        msgs4 = [*msgs3b, {"role": "user", "content": "确认"}]
        r4 = await client.post(
            "/api/v2/guide/chat",
            json={
                "messages": msgs4,
                "tables": d3["tables"],
                "meta": d3["meta"],
                "confirmed": True,
                "answers": {"__confirm__": "确认，开始"},
            },
        )
        assert r4.status_code == 200
        d4 = r4.json()
        assert d4["ready"] is True
        assert set(d4["tables"]) == {"schema_version", "user_facts", "derived", "locks", "causality_ledger"}

        # 三表可被下游 /stories 的 from_blueprint_tables 直接吃下
        from app.modules.story.models import Intent
        intent = Intent.from_blueprint_tables(d4["tables"])
        assert "修仙" in intent.theme
        assert intent.duration_estimate == "20分钟"
        assert intent.world == "surreal"  # 表三锚定项 fantasy → 超现实
        assert intent.protagonist_hint["gender"] == "女"
        assert intent.writing_style == "light_novel"

        # 验证选「都行」时不锁定性别，选「男主」时锁定为男
        r_any = await client.post(
            "/api/v2/guide/chat",
            json={
                "messages": [*msgs2, {"role": "user", "content": "都行"}],
                "tables": d2["tables"],
                "meta": d2["meta"],
                "answers": {"protagonist_gender": "都行"},
            },
        )
        assert r_any.status_code == 200
        d_any = r_any.json()
        assert d_any["tables"]["user_facts"]["protagonist_gender"] == "any"
        assert d_any["tables"]["locks"]["anchored"]["gender"] == "unspecified"
        assert "gender" not in Intent.from_blueprint_tables(d_any["tables"]).protagonist_hint

        r_male = await client.post(
            "/api/v2/guide/chat",
            json={
                "messages": [*msgs2, {"role": "user", "content": "男主"}],
                "tables": d2["tables"],
                "meta": d2["meta"],
                "answers": {"protagonist_gender": "男主"},
            },
        )
        assert r_male.status_code == 200
        d_male = r_male.json()
        assert d_male["tables"]["user_facts"]["protagonist_gender"] == "male"
        assert d_male["tables"]["locks"]["anchored"]["gender"] == "男"
        assert Intent.from_blueprint_tables(d_male["tables"]).protagonist_hint["gender"] == "男"


@pytest.mark.asyncio
async def test_rewind_and_history_rollback_ledger_and_allow_rechoose(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _make_offline_env(monkeypatch)
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from app.common import deps as core_api
    from app.modules import api_v2_router

    monkeypatch.setenv("V2_ENABLE_PREFETCH", "true")
    core_api._RUNS.clear()
    core_api._AGENT = MainAgent(enable_prefetch=True)

    app = FastAPI()
    app.include_router(api_v2_router)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        create_resp = await client.post(
            "/api/v2/stories",
            json={
                "entry_mode": "guided",
                "intent": {
                    "situation": "28岁大厂运营想裸辞休息半年",
                    "tone": "冷静写实",
                    "duration_estimate": "3分钟",
                },
            },
        )
        run_id = create_resp.json()["run"]["run_id"]
        op_resp = await client.post(f"/api/v2/stories/{run_id}/openings")
        opening_id = op_resp.json()["candidates"][0]["opening_id"]
        conf_resp = await client.post(
            f"/api/v2/stories/{run_id}/openings/{opening_id}/confirm"
        )
        root_node = conf_resp.json()["root"]
        root_id = root_node["node_id"]

        run_obj = core_api._RUNS[run_id]
        # 根节点不能再回退 -> 400
        bad_rw = await client.post(f"/api/v2/stories/{run_id}/rewind", json={})
        assert bad_rw.status_code == 400

        # 等第 0 层的 N=1 预生成落盘
        await core_api._AGENT.await_prefetch(run_id, root_id)

        # 第 1 步走入一个会触发不可逆状态“已离职”的自定义分支
        c1_resp = await client.post(
            f"/api/v2/stories/{run_id}/nodes/{root_id}/choose",
            json={"custom_choice": "正式递交辞呈把工牌交回前台彻底离职"},
        )
        assert c1_resp.status_code == 200
        n1_id = c1_resp.json()["node"]["node_id"]
        assert any("已离职" in e.added_tags for e in run_obj.ledger.events)

        # 再往下走 1 步
        n1_choices = c1_resp.json()["node"]["choices"]
        c2_resp = await client.post(
            f"/api/v2/stories/{run_id}/nodes/{n1_id}/choose",
            json={"choice_id": n1_choices[0]["choice_id"]},
        )
        assert c2_resp.status_code == 200
        n2_id = c2_resp.json()["node"]["node_id"]

        # 校验 GET /history 返回完整 3 幕历程及当时选择
        hist_resp = await client.get(f"/api/v2/stories/{run_id}/history")
        assert hist_resp.status_code == 200
        hist = hist_resp.json()["history"]
        assert len(hist) == 3
        assert hist[0]["node_id"] == root_id
        assert "彻底离职" in hist[0]["next_chosen_label"]
        assert hist[2]["node_id"] == n2_id
        assert hist[2]["is_current"] is True

        # 不传 target_node_id：退回上一分支 n1_id，n2_id 标 frozen
        rw_prev = await client.post(f"/api/v2/stories/{run_id}/rewind", json={})
        assert rw_prev.status_code == 200
        assert rw_prev.json()["node"]["node_id"] == n1_id
        assert run_obj.tree.current_node_id == n1_id
        assert run_obj.tree.frozen[n2_id] == "frozen"
        assert len(rw_prev.json()["history"]) == 2

        # 直接指定 target_node_id=root_id 回退到开局根节点 -> 已离职状态与后续账本必须完全清除
        rw_root = await client.post(
            f"/api/v2/stories/{run_id}/rewind",
            json={"target_node_id": root_id},
        )
        assert rw_root.status_code == 200
        assert rw_root.json()["node"]["node_id"] == root_id
        assert not any("已离职" in e.added_tags for e in run_obj.ledger.events)
        assert len(run_obj.ledger.timeline) == 1
        assert run_obj.tree.frozen[n1_id] == "frozen"

        # 回退到 root 后改选第 2 个预设分支（应可命中先前恢复 active 的预生成缓存并继续跑到 3 分钟结局）
        await core_api._AGENT.await_prefetch(run_id, root_id)
        alt_cid = root_node["choices"][1]["choice_id"]
        alt_step1 = await client.post(
            f"/api/v2/stories/{run_id}/nodes/{root_id}/choose",
            json={"choice_id": alt_cid},
        )
        assert alt_step1.status_code == 200
        assert alt_step1.json()["prefetched_hit"] is True

        cur = alt_step1.json()["node"]
        for _ in range(5):
            if cur["is_ending"] or not cur["choices"]:
                break
            nxt = await client.post(
                f"/api/v2/stories/{run_id}/nodes/{cur['node_id']}/choose",
                json={"choice_id": cur["choices"][0]["choice_id"]},
            )
            assert nxt.status_code == 200
            cur = nxt.json()["node"]
        assert cur["is_ending"] is True
        assert run_obj.status == "completed"

        # 结局页依然可退回到上一分支重选结局 -> 状态恢复 running，ending_text 清空
        rw_from_ending = await client.post(f"/api/v2/stories/{run_id}/rewind", json={})
        assert rw_from_ending.status_code == 200
        assert run_obj.status == "running"
        assert run_obj.ending_text == ""
        assert rw_from_ending.json()["node"]["is_ending"] is False

        await core_api._AGENT.cancel_prefetch(run_id)


@pytest.mark.asyncio
async def test_empty_retrieval_no_hardcoded_fallback_and_llm_prediction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.retrieval import service as search_agent
    from app.infrastructure.llm import LLMCallError
    from app.modules.story.models import RetrievalDirective

    _make_offline_env(monkeypatch)
    monkeypatch.setattr(search_agent, "load_local_corpus", lambda: [])

    intent = Intent(
        theme="去南极科考站值守一个极夜",
        tone="克制、真实",
        keywords=["南极", "科考站"],
        duration_estimate="5分钟",
        genre="realistic",
    )

    # 1. search_materials 与 search_initial_top3_posts 不再伪造硬编码小作文
    res = await search_agent.search_materials(
        RetrievalDirective(run_id="r-empty", node_id="n0", intent=intent, count=5)
    )
    assert res.materials == []
    assert res.degraded is True
    assert len(res.errors) >= 1

    fetched, top3, meta = await search_initial_top3_posts(intent, fetch_count=5, top_k=3)
    assert fetched == []
    assert top3 == []
    assert meta["empty_retrieval"] is True
    assert meta["degraded"] is True

    # 2. strict_llm=True 且无 API key 且检索全空时，必须显式抛出 LLMCallError（不能偷塞占位小作文）
    monkeypatch.setenv("STRICT_LLM", "true")
    strict_agent = MainAgent(enable_prefetch=False)
    strict_run = strict_agent.create_run(intent)
    with pytest.raises(LLMCallError):
        await strict_agent.prepare_openings(strict_run)
    assert strict_run.status == "opening"

    # 3. 检索全空 + 注入 Live LLM -> 直接由 LLM 预测生成 3 个开局并完成开局与推进
    class FakePredictLLM(LLMGateway):
        async def stream_text(self, system: str, user: str, **kwargs):
            yield await self.chat_text(system, user, **kwargs)

        @property
        def is_live(self) -> bool:
            return True

        @property
        def strict_required(self) -> bool:
            return True

        async def chat_text(self, system: str, user: str, **kwargs):
            if "===STORYLINE===" in user:
                return (
                    "===TITLE===\n极夜前最后一次补给船\n"
                    "===OPENING===\n"
                    "二月的南极站外风速刚降到十二节，你穿着防寒服蹲在燃油罐旁边逐桶核对库存数字，还剩四十八天极夜就要彻底合上大门。"
                    "对讲机里站长通知最后一班补给船因为浮冰改道，下一批蔬菜和备件最早要三个月后才送得到，你得今晚决定先把哪组发电机留作主备。\n"
                    "===STORYLINE===\n"
                    "补给延误让站内十二名队员的配给和采暖负荷一下子绷紧，第二天通讯室又收到邻站发来的求援电报，你在资源见底前必须在守站与支援之间做决定。"
                )
            if "---CHOICES---" in system:
                return (
                    "第一页：风雪贴着观测窗吹过去，你把配电箱日志重新核对了一遍。\n---PAGE---\n"
                    "第二页：机械师老周敲门进来，手里拿着冻裂的备用阀说仓库里只剩最后两套。\n---PAGE---\n"
                    "第三页：食堂白板上的口粮余量又划掉了一行，大家说话都开始省着劲。\n---PAGE---\n"
                    "第四页：夜里两点对讲机突然响起邻站的杂音，说他们的雪地车陷在冰隙边。\n---PAGE---\n"
                    "第五页：你把站内电量和雪地车油量摆在同一张表上，离日落还剩两小时。\n"
                    "---KANSHAN---\n"
                    "风雪里的每一升柴油都是硬通货，这一步得把账算实了再迈。\n"
                    "---CHOICES---\n"
                    "带两桶柴油连夜开雪地车去接应\n"
                    "先稳住本站锅炉和通讯中继守线\n"
                    "派无人机先探路再决定是否出车"
                )
            if "RewriteAgent" in system or "最终润色" in system:
                return (
                    "第一段：二月的南极越冬站外风速刚降到十二节，你穿着防寒服蹲在燃油罐旁边逐桶核对库存数字，还剩四十八天极夜就要彻底合上大门。\n\n"
                    "第二段：对讲机里站长老周通知最后一班补给船因为浮冰改道，下一批新鲜蔬菜和发电机配件最早要三个月后才能运进站里。\n\n"
                    "第三段：仓库管理员报完盘点数字，备件只剩两套，供暖锅炉每天烧掉一百八十升柴油，全站十二个人都看着你拿主意。\n\n"
                    "第四段：夜里两点值班室突然收到邻站发来的短波求援信号，说他们的雪地车陷在冰隙边，随车带着两桶防冻液。\n\n"
                    "第五段：你把站内供电预算和救援路线的耗油表铺在桌上，距离日落还剩不到两小时，你必须在守站和出车之间立刻表态。"
                )
            return (
                "第一页：风雪贴着观测窗吹过去，你把配电箱日志逐页核对了一遍。\n---PAGE---\n"
                "第二页：机械师老周敲门进来，手里拿着冻裂的备用阀说仓库里只剩最后两套。\n---PAGE---\n"
                "第三页：食堂白板上的口粮余量又划掉了一行，大家说话都开始省着劲。\n---PAGE---\n"
                "第四页：夜里两点对讲机突然响起邻站的杂音，说他们的雪地车陷在冰隙边。\n---PAGE---\n"
                "第五页：你把站内电量和雪地车油量摆在同一张表上，离日落还剩两小时。\n"
                "---KANSHAN---\n"
                "风雪里的每一升柴油都是硬通货，这一步得把账算实了再迈。"
            )

        async def chat_json(self, system: str, user: str, **kwargs):
            if "ooc_redlines" in user:
                return {
                    "name": "陆川",
                    "gender": "男",
                    "age": "31岁",
                    "identity": "南极越冬站机械工程师",
                    "background": "负责全站发电与供暖维护，习惯先看表再说话。",
                    "personality_traits": ["冷静", "重数据"],
                    "values_and_motivations": ["全站安全第一"],
                    "decision_style": "先算清底线再拍板",
                    "speech_style": "简短直接",
                    "resource_constraints": ["柴油存量有限", "极夜无法外援"],
                    "key_relationships": ["站长老周"],
                    "ooc_redlines": ["不得无故抛下设备盲目冒险"],
                    "anchor_details": ["四十八天极夜", "十二名队员"],
                }
            if "tone_alignment_score" in user:
                return {"tone_alignment_score": 0.92, "needs_polish": True, "notes": "保留真实数字细节"}
            if "branch_points" in user:
                return {
                    "branch_points": [
                        {
                            "order": idx,
                            "what_happened_before": f"第{idx}阶段补给与发电负荷持续吃紧",
                            "background": "距极夜封站越来越近，站内备用配件和柴油都要精打细算",
                            "decision_trigger": "值班室收到新的紧急情况，需要立刻拍板下一步方案",
                            "canonical_direction": "优先保障供暖与人员安全后再处理外围支援",
                        }
                        for idx in range(1, 6)
                    ]
                }
            if '"choices"' in user:
                return {
                    "choices": [
                        {
                            "choice_id": "c1",
                            "tension": "bold",
                            "label": "带两桶柴油连夜开雪地车去冰隙边接应",
                            "hint": "耗油冒风雪但能及时救人",
                        },
                        {
                            "choice_id": "c2",
                            "tension": "steady",
                            "label": "先留守主站盯紧锅炉功率与备用电路",
                            "hint": "守住十二人采暖底线",
                        },
                        {
                            "choice_id": "c3",
                            "tension": "twist",
                            "label": "先派无人机摸清冰隙裂缝再定出车路线",
                            "hint": "用时间换情报降低翻车风险",
                        },
                    ]
                }
            if '"queries"' in user:
                return {"queries": ["南极越冬 科考站 极夜 经历"]}
            if "time_marker" in user or "timeline_summary" in user:
                return {
                    "time_marker": "极夜前夜",
                    "timeline_summary": "核对库存并面对补给改道与邻站求援两难",
                    "facts": ["最后一班补给船因浮冰改道"],
                    "cause_effect": "补给延误迫使重新分配发电与救援预算",
                    "added_tags": [],
                    "removed_tags": [],
                    "protagonist_behavior": "先核查实时油量与备件",
                    "new_characters": [],
                }
            return None

    fake_llm = FakePredictLLM(EngineSettings(strict_llm=True, deepseek_api_key="sk-fake"))
    live_agent = MainAgent(llm=fake_llm, enable_prefetch=False)
    live_run = live_agent.create_run(intent)
    candidates = await live_agent.prepare_openings(live_run)

    assert live_run.status == "selecting_opening"
    assert len(candidates) == 3
    assert all(c.source_ref.get("retrieval_source") == "llm_generated" for c in candidates)
    assert all(c.source_ref.get("predicted_by_llm") is True for c in candidates)

    root = await live_agent.confirm_opening(live_run, candidates[0].opening_id)
    assert live_run.blueprint is not None
    assert live_run.blueprint.base_post is not None
    assert live_run.blueprint.base_post.retrieval_source == "llm_generated"
    assert live_run.blueprint.needs_llm_bridge is True
    assert len(root.choices) == 3

    next_node = await live_agent.choose(live_run, root.node_id, root.choices[0].choice_id)
    assert next_node.depth == 1
    assert len(next_node.pages) >= 5


def test_app_mounts_only_v2_and_health() -> None:
    from app.main import create_app

    app = create_app()
    paths = app.openapi()["paths"]
    assert "/api/v2/stories" in paths
    assert "/api/v2/genres" in paths
    assert "/health" in paths
    assert not any(p.startswith("/api/v1/") for p in paths)


@pytest.mark.asyncio
async def test_prepare_openings_backfills_to_three_when_retrieval_returns_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _make_offline_env(monkeypatch)
    from app.modules.story import service as ma
    from app.modules.story.models import Intent
    from app.modules.story.agents.schemas import RawPostItem

    only_post = RawPostItem(
        content_id="zh-only-1",
        title="32岁裸辞后，我在出租屋算了一笔账",
        author_name="匿名",
        url="",
        content_text="那年冬天我把工牌交回去，银行卡里剩三万二，房租两千八，我坐在桌前算了整整一夜后面的出路。",
        story_signal=0.82,
        retrieval_source="live_api",
        theme="职场转型",
    )

    async def _fake_search_top3(*_args, **_kwargs):
        return [only_post], [only_post], {"breakdown": {"live_api": 1}}

    monkeypatch.setattr(ma, "search_initial_top3_posts", _fake_search_top3)

    agent = MainAgent(enable_prefetch=False)
    run = agent.create_run(Intent(theme="32岁裸辞后的现实选择", tone="克制", genre="realistic"))
    candidates = await agent.prepare_openings(run)

    assert len(candidates) == 3
    assert len({c.opening_id for c in candidates}) == 3
    assert candidates[0].source_post_id == "zh-only-1"
    assert all(c.source_post_id in run.blueprint.candidate_posts for c in candidates)
    assert run.blueprint.retrieval_diagnostics[0]["llm_predicted_backfill_count"] == 2


@pytest.mark.asyncio
async def test_search_initial_top3_posts_backfills_from_local_when_live_filtered_below_three(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _make_offline_env(monkeypatch)
    from app.modules.retrieval import service as sa
    from app.modules.story.models import Intent

    monkeypatch.setattr(sa.get_settings(), "enable_zhihu_cli", False)
    monkeypatch.setattr(sa.get_settings(), "enable_web_fallback", False)

    # 模拟开放平台返回了 5 篇，但前 4 篇是观点帖/过短帖，仅第 5 篇是有效故事
    live_5 = [
        {"id": "op-1", "title": "如何看待裸辞？", "content": "我觉得年轻人不要轻易辞职，要多思考职业规划。" * 8, "vote": 100},
        {"id": "op-2", "title": "职场转型的三大建议", "content": "第一做好存款，第二做好调研，第三保持心态。" * 8, "vote": 90},
        {"id": "short-3", "title": "我辞职了", "content": "昨天交了离职申请。", "vote": 50},
        {"id": "op-4", "title": "为什么很多人不敢裸辞？", "content": "本质上是现金流和沉没成本的问题。" * 8, "vote": 80},
        {
            "id": "story-5",
            "title": "30岁裸辞那天我把电脑寄回公司",
            "content": (
                "那天下午我决定裸辞，把工牌和工作电脑放在公司前台，走出去时风很大。口袋里只有四千块现金，我在地铁口站了十分钟，于是决定先回家跟爸妈坦白。"
                "后来回到出租屋已经是晚上九点，没想到房东发微信催下个月的房租。最后我打开笔记本把过去三年职场项目的复盘写了两千字，心里反而踏实了。"
            ),
            "vote": 999999,
        },
    ]

    async def _fake_open_api(*_args, **_kwargs):
        return live_5

    monkeypatch.setattr(sa, "_search_open_api", _fake_open_api)
    monkeypatch.setattr(sa, "_persist_live_materials", lambda *_a, **_kw: None)

    intent = Intent(theme="裸辞后的选择", tone="克制", genre="realistic")
    _fetched, top3, meta = await sa.search_initial_top3_posts(intent, fetch_count=5, top_k=3)

    assert len(top3) == 3
    assert any(p.content_id == "story-5" for p in top3)
    assert meta["breakdown"]["local_corpus"] >= 2


@pytest.mark.asyncio
async def test_llm_chat_json_tolerates_think_tags_prose_and_code_fences(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.config import EngineSettings
    from app.infrastructure.llm import LLMGateway, _parse_json_from_text

    # 1. 带 <think> 标签
    raw_think = '<think>先分析一下转折点数量……</think>\n{"turning_point_count": 3, "summaries": ["辞职"]}'
    assert _parse_json_from_text(raw_think) == {"turning_point_count": 3, "summaries": ["辞职"]}

    # 2. 前后附带中文说明
    raw_prose = '好的，分析结果如下：{"turning_point_count": 2, "has_timeline_progression": true} 以上供参考。'
    assert _parse_json_from_text(raw_prose) == {
        "turning_point_count": 2,
        "has_timeline_progression": True,
    }

    # 3. 前面带说明 + 嵌入 markdown json 代码块（并经 LLMGateway.chat_json 完整通路）
    raw_fence = (
        "下面是我整理后的 JSON：\n"
        "```json\n"
        '{"turning_point_count": 4, "summaries": ["A", "B"]}\n'
        "```\n"
        "请查收。"
    )
    assert _parse_json_from_text(raw_fence) == {"turning_point_count": 4, "summaries": ["A", "B"]}

    gw = LLMGateway(EngineSettings(strict_llm=True, deepseek_api_key="sk-fake"))

    async def _fake_post(**_kwargs):
        return {"choices": [{"message": {"content": raw_fence}, "finish_reason": "stop"}]}

    monkeypatch.setattr(gw, "_post_completion", _fake_post)
    parsed = await gw.chat_json("system", "user")
    assert parsed == {"turning_point_count": 4, "summaries": ["A", "B"]}

    # 4. 完全非 JSON 文本时应抛出 JSONDecodeError，不能触发 UnboundLocalError
    import json
    with pytest.raises(json.JSONDecodeError):
        _parse_json_from_text("完全不是JSON的纯文本")


@pytest.mark.asyncio
async def test_llm_gateway_ark_thinking_param_and_retry_expands_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.config import EngineSettings
    from app.infrastructure.llm import LLMGateway

    ark_gw = LLMGateway(
        EngineSettings(
            strict_llm=True,
            llm_provider_order="zhida,ark,deepseek",
            ark_api_key="ark-fake",
            ark_model="doubao-seed-test",
        )
    )
    ark_payload = ark_gw._build_payload(
        system="s", user="u", temperature=0.2, max_tokens=700, json_mode=True
    )
    assert ark_payload.get("thinking") == {"type": "disabled"}
    assert "enable_thinking" not in ark_payload

    seen_max_tokens: list[int] = []

    async def _fake_post(**kwargs):
        seen_max_tokens.append(int(kwargs["max_tokens"]))
        if len(seen_max_tokens) == 1:
            return {
                "choices": [
                    {
                        "message": {"content": "我们需要分析帖子内容，先思考……"},
                        "finish_reason": "length",
                    }
                ]
            }
        return {
            "choices": [
                {
                    "message": {"content": '{"turning_point_count": 3, "summaries": ["重逢"]}'},
                    "finish_reason": "stop",
                }
            ]
        }

    monkeypatch.setattr(ark_gw, "_post_completion", _fake_post)
    result = await ark_gw.chat_json("s", "u", max_tokens=700)
    assert result == {"turning_point_count": 3, "summaries": ["重逢"]}
    assert len(seen_max_tokens) == 2
    assert seen_max_tokens[0] == 700
    assert seen_max_tokens[1] >= 3000


@pytest.mark.asyncio
async def test_robust_json_extraction_last_valid_trailing_comma_self_repair_and_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.config import EngineSettings
    from app.infrastructure.llm import LLMGateway, _parse_json_from_text

    # 1. 前面有 [1]、[2] 编号与草稿对象，后面才是目标完整 JSON（且含嵌套对象）
    noisy = (
        "分析步骤 [1] 先看结构 [2] 暂定草稿 {\"note\": \"draft\"}。\n"
        "最终结论：\n"
        "{\"arc_complete\": false, \"conflict_evolved\": true, "
        "\"branchable_enough\": true, \"meta\": {\"stage\": \"转折\"}}"
    )
    parsed_noisy = _parse_json_from_text(
        noisy,
        expect_dict=True,
        required_keys=("arc_complete", "conflict_evolved", "branchable_enough"),
    )
    assert isinstance(parsed_noisy, dict)
    assert parsed_noisy["arc_complete"] is False
    assert parsed_noisy["meta"] == {"stage": "转折"}

    # 2. 尾随逗号 + 单元素对象数组自动解包
    dirty = '[{"arc_complete": true, "reason": "ok",}]'
    assert _parse_json_from_text(dirty, expect_dict=True) == {
        "arc_complete": True,
        "reason": "ok",
    }

    # 3. 首轮缺 required_keys 时触发纠错重试 + 放大 max_tokens
    gw = LLMGateway(EngineSettings(strict_llm=True, deepseek_api_key="sk-fake"))
    calls: list[dict[str, object]] = []

    async def _fake_post_repair(**kwargs):
        calls.append({"user": kwargs["user"], "max_tokens": kwargs["max_tokens"]})
        if len(calls) == 1:
            return {
                "choices": [
                    {
                        "message": {"content": '{"arc_complete": false}'},
                        "finish_reason": "stop",
                    }
                ]
            }
        return {
            "choices": [
                {
                    "message": {
                        "content": '{"arc_complete": false, "conflict_evolved": true, "branchable_enough": true}'
                    },
                    "finish_reason": "stop",
                }
            ]
        }

    monkeypatch.setattr(gw, "_post_completion", _fake_post_repair)
    repaired = await gw.chat_json(
        "s",
        "原始提示",
        max_tokens=700,
        required_keys=("arc_complete", "conflict_evolved", "branchable_enough"),
    )
    assert repaired == {
        "arc_complete": False,
        "conflict_evolved": True,
        "branchable_enough": True,
    }
    assert len(calls) == 2
    assert "格式纠错" in str(calls[1]["user"])
    assert "conflict_evolved" in str(calls[1]["user"])
    assert int(calls[1]["max_tokens"]) >= 3000  # type: ignore[arg-type]

    # 4. 默认超时应已放宽到 180.0s
    assert EngineSettings().llm_timeout_seconds == 180.0


@pytest.mark.asyncio
async def test_deepseek_thinking_fallback_chain_and_empty_length_disables_json_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.config import EngineSettings
    from app.infrastructure.llm import LLMGateway

    ds_gw = LLMGateway(EngineSettings(strict_llm=True, deepseek_api_key="sk-fake"))

    # 1. deepseek.com 默认发送 thinking: {"type": "disabled"}，并按 thinking_obj -> enable_thinking -> None 降级
    p1 = ds_gw._build_payload(system="s", user="u", temperature=0.2, max_tokens=700, json_mode=True)
    assert p1.get("thinking") == {"type": "disabled"}
    assert "enable_thinking" not in p1

    assert ds_gw._advance_thinking_mode() is True
    p2 = ds_gw._build_payload(system="s", user="u", temperature=0.2, max_tokens=700, json_mode=True)
    assert p2.get("enable_thinking") is False
    assert "thinking" not in p2

    assert ds_gw._advance_thinking_mode() is True
    p3 = ds_gw._build_payload(system="s", user="u", temperature=0.2, max_tokens=700, json_mode=True)
    assert "thinking" not in p3
    assert "enable_thinking" not in p3
    assert ds_gw._advance_thinking_mode() is False

    # 2. chat_json 首轮返回空内容 + finish_reason="length"（带 reasoning_content）时，
    #    第二轮应自动关闭 json_mode=False 且 max_tokens >= 8192 并成功解析
    gw2 = LLMGateway(EngineSettings(strict_llm=True, deepseek_api_key="sk-fake"))
    recorded: list[dict[str, object]] = []

    async def _fake_post(**kwargs):
        recorded.append({"json_mode": kwargs["json_mode"], "max_tokens": kwargs["max_tokens"]})
        if len(recorded) == 1:
            return {
                "choices": [
                    {
                        "message": {"content": "", "reasoning_content": "长思考过程……"},
                        "finish_reason": "length",
                    }
                ]
            }
        return {
            "choices": [
                {
                    "message": {
                        "content": '{"arc_complete": true, "conflict_evolved": true, "branchable_enough": true}'
                    },
                    "finish_reason": "stop",
                }
            ]
        }

    monkeypatch.setattr(gw2, "_post_completion", _fake_post)
    out = await gw2.chat_json(
        "s",
        "u",
        max_tokens=700,
        required_keys=("arc_complete", "conflict_evolved", "branchable_enough"),
    )
    assert out == {
        "arc_complete": True,
        "conflict_evolved": True,
        "branchable_enough": True,
    }
    assert recorded[0] == {"json_mode": True, "max_tokens": 700}
    assert recorded[1]["json_mode"] is False
    assert int(recorded[1]["max_tokens"]) >= 8192  # type: ignore[arg-type]
    assert gw2._model_is_thinking is True
