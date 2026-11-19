"""新一代故事流水线与时间线/上下文逻辑校验子 Agent 专项测试。

覆盖：
1. 首次检索仅搜 5 篇 -> 筛 Top 3 -> 生成 3 个开头候选 -> 选定定基文
2. Catch 转折点子 Agent（estimate & extract 双模式）与故事完整性判断 Tool + 续集补全循环 & 熔断
3. 定基文主人公原型抽取 + 防 OOC 多帖改写 + 题材语言润色
4. StoryValidatorAgent 时间线与上下文逻辑校验（不可逆状态、物件消耗、重复动作、状态迁移、防误杀、LLM 语义审查与闭环自动修复）
5. v2 全流程端到端 + SSE 进度流 + /api/v2/continuity/check 独立接口
6. v1 引擎 SpeculativeRunner 接入 StoryValidatorAgent 集成校验与审计日志
"""

from __future__ import annotations

import json
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.config import EngineSettings
from app.core.main_agent import MainAgent
from app.core.models import Intent
from app.core.pipeline import (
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
from app.core.search_agent import search_initial_top3_posts, search_sequel_top1_post
from app.engine.agents.base_agent import LLMGateway
from app.engine.blackboard.story_blackboard import StoryBlackboard
from app.engine.protocols import ProtagonistProfile, StoryIntent
from app.engine.schemas.blackboard_state import EpisodicStep, StorySnapshot
from app.engine.schemas.tree_node import LookaheadNode, NodeRolloutStatus
from app.engine.tree.speculative_runner import SpeculativeRunner


def _make_offline_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STRICT_LLM", "false")
    monkeypatch.setenv("ENABLE_ZHIHU_CLI", "false")
    monkeypatch.setenv("ENABLE_WEB_FALLBACK", "false")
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
        "app.core.main_agent.search_initial_top3_posts",
        lambda *a, **kw: _async_return(([short_base], [short_base], {"queries": []})),
    )

    seq_calls: list[set[str]] = []

    async def fake_sequel_search(it, queries, *, exclude_content_ids, fetch_count=5):
        seq_calls.append(set(exclude_content_ids))
        if sequel_summer.content_id not in exclude_content_ids:
            return sequel_summer, {"queries": queries}
        return None, {"queries": queries}

    monkeypatch.setattr("app.core.main_agent.search_sequel_top1_post", fake_sequel_search)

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
    from app.core.api import confirm_opening_stream, router as core_router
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
        sse_response = await confirm_opening_stream(run_id, chosen_opening)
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
        assert len(bp_data["branch_points"]) == 5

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

        assert steps == 5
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
# 6. v1 引擎 SpeculativeRunner 接入 StoryValidatorAgent 集成验证
# =========================================================================


@pytest.mark.asyncio
async def test_v1_speculative_runner_verifies_and_repairs_conflicting_children(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _make_offline_env(monkeypatch)
    runner = SpeculativeRunner()
    blackboard = StoryBlackboard(
        run_id="r_v1_val",
        intent=StoryIntent(
            entry_mode="prompt",
            situation="28岁运营裸辞后找工作",
            tone="冷静写实",
            takeaway="体验代价",
        ),
        protagonist=ProtagonistProfile(name="林舟", gender="男", age="28岁", background="运营"),
        episodic_log=[
            EpisodicStep(
                step_index=1,
                choice_id="c1",
                chosen_label="直接提交辞职离开公司",
                narrative_text="周五你把工牌交回前台并办完离职走出了大楼。",
                phase_after=0.25,
            )
        ],
    )
    root = LookaheadNode(
        node_id="n_root",
        snapshot=StorySnapshot(current_phase=0.25, step_count=1, genre="realistic"),
        status=NodeRolloutStatus.READY,
        children=[
            LookaheadNode(
                node_id="n_c1",
                choice_id="c1",
                choice_label="先保住手里的收入，留在公司边干边看",
                tension_type="steady",
                pregenerated_narrative="旧缓存应被清空",
            ),
            LookaheadNode(
                node_id="n_c2",
                choice_id="c2",
                choice_label="联系前同事打听新团队空缺",
                tension_type="twist",
                pregenerated_narrative="无冲突节点的预生成缓存必须保留",
            ),
        ],
    )
    report = await runner.verify_and_repair_lookahead_children(
        root, blackboard, "回到出租屋，你打开电脑准备更新简历。"
    )
    assert report is not None
    assert report.passed is True
    assert "c1" in report.repaired_choice_ids
    assert root.children[0].pregenerated_narrative is None
    assert root.children[1].pregenerated_narrative == "无冲突节点的预生成缓存必须保留"
    assert len(blackboard.continuity_audit_logs) == 1
