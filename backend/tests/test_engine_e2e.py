"""《人生岔路口》Multi-Agent 切片叙事与前瞻选择树端到端测试。"""

from __future__ import annotations

import json
import pytest
from httpx import ASGITransport, AsyncClient

from app.engine.adapters import LocalZhihuSourceRetriever
from app.engine.agents.base_agent import LLMGateway
from app.engine.agents.critic_agent import CriticAgent
from app.engine.agents.director_agent import DirectorAgent, SliceProposal
from app.engine.blackboard.slice_pool import SlicePoolManager
from app.engine.cognition.perception import PerceptionModule
from app.engine.cognition.tools import AgentToolbox
from app.engine.orchestrator import NarrativeOrchestrator
from app.engine.protocols import RetrievalContext, StoryIntent, StorySignal, ZhihuPostRef
from app.engine.schemas.blackboard_state import StorySnapshot
from app.engine.schemas.slice_capsule import BodySliceCapsule, SliceState
from app.engine.schemas.tree_node import NodeRolloutStatus
from app.engine.slicer.pre_cleaner import clean_and_split_paragraphs
from app.engine.slicer.slicer_agent import SlicerAgent
from app.main import create_app


@pytest.fixture(autouse=True)
def _force_deterministic_llm_for_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    """单元测试与 CI 走确定性本地路径，避免依赖外部网络或消耗真实 API 额度。"""
    from app.api.v1.narrative_routes import container

    monkeypatch.setattr(LLMGateway, "is_live", property(lambda self: False))
    monkeypatch.setenv("ENABLE_ZHIHU_CLI", "false")
    monkeypatch.setenv("ZHIHU_ACCESS_SECRET", "")
    monkeypatch.setenv("STRICT_LLM", "false")
    monkeypatch.setattr(container.settings, "enable_zhihu_cli", False)
    monkeypatch.setattr(container.settings, "zhihu_access_secret", "")
    monkeypatch.setattr(container.settings, "strict_llm", False)


def _parse_sse(raw_text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for block in raw_text.strip().split("\n\n"):
        if not block.strip():
            continue
        ev_name = ""
        data_str = ""
        for line in block.splitlines():
            if line.startswith("event:"):
                ev_name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data_str = line[len("data:") :].strip()
        if ev_name and data_str:
            events.append((ev_name, json.loads(data_str)))
    return events


# ============================================================
# 1. 帖子转折切片器验证（真实知乎帖子 + NOISE/TAIL 剥离）
# ============================================================


@pytest.mark.asyncio
async def test_slicer_strips_noise_and_tail_from_real_zhihu_posts() -> None:
    # 包含典型说教目录噪音 + 真实经历段落的混合测试帖
    noisy_post = ZhihuPostRef(
        content_id="test_mixed_001",
        content_type="article",
        title="裸辞半年后我是怎么熬过来的？",
        author_name="测试答主",
        url="https://www.zhihu.com/question/1/answer/1",
        content_text=(
            "那年周五晚上十点半，我盯着改到第八版的方案，突然把辞职申请提交了，银行卡里只剩两万块。\n\n"
            "一、简历篇：首先你要学会梳理自己的项目经验。\n\n"
            "具体的内容规划如下：建议如下，你应该提前准备三份版本，其次注意排版。\n\n"
            "离职第二天早上醒来我一点也不轻松，反而慌得像漂在水里，整夜整夜睡不着开始算房租。\n\n"
            "到了第二个月，我一天跑三场面试在地铁上啃冷面包，连续被问起空窗期后被 HR 压薪资 20%。\n\n"
            "好在最后顺利入职了新公司，现在回想起来，真是尘埃落定、万幸赢了。"
        ),
        vote_up_count=88,
        story_signal=StorySignal(is_story=True, has_timeline=True, has_ending=True, story_score=0.85),
    )

    cleaned = clean_and_split_paragraphs(noisy_post)
    joined = "\n".join(cleaned)
    assert "首先你要学会" not in joined
    assert "具体的内容规划如下" not in joined

    slicer = SlicerAgent()
    heads, bodies = await slicer.slice_posts_batch([noisy_post])
    assert len(heads) == 1
    assert len(bodies) >= 2
    # 严格剥离结尾段（“顺利入职了新公司 / 尘埃落定”）
    assert all("尘埃落定" not in b.turning_point for b in bodies)
    assert all(0.10 <= b.phase_score <= 0.90 for b in bodies)
    assert all(b.state == SliceState.AVAILABLE for b in bodies)

    # 再测真实加载本地 sources/*.json 的 12 篇帖子并发切片
    retriever = LocalZhihuSourceRetriever(batch_size=12)
    res = await retriever.retrieve(
        RetrievalContext(
            run_id="r_test",
            stage_index=0,
            total_stages=5,
            intent=StoryIntent(
                entry_mode="prompt",
                situation="28岁大厂运营想裸辞休息半年再找工作",
                tone="冷静写实",
                takeaway="看清裸辞代价",
                extra_keywords=["裸辞", "空窗期", "找工作"],
            ),
        )
    )
    assert len(res.posts) >= 6
    real_heads, real_bodies = await slicer.slice_posts_batch(res.posts)
    assert len(real_heads) >= 4
    assert len(real_bodies) >= 12


# ============================================================
# 2. 水位硬锁 (Tool P1/P2) 与 Critic 防早熟/防冲突审查验证
# ============================================================


@pytest.mark.asyncio
async def test_phase_lock_and_critic_rejects_premature_or_conflicting_slices() -> None:
    early_a = BodySliceCapsule(
        slice_id="s_early_1",
        source_post_id="p1",
        author_name="A",
        title="T1",
        url="u1",
        phase_score=0.20,
        stage_type="initial_attempt",
        preconditions=["在职状态"],
        incompatible_tags=[],
        cause_action="下班后悄悄更新简历，约两家猎头碰碰行情",
        turning_point="连续两周下班奔波面试，精力迅速见底",
        vivid_details="晚上九点躲在楼梯间电话面试",
        emotional_polarity=-0.25,
    )
    early_b = BodySliceCapsule(
        slice_id="s_early_2",
        source_post_id="p2",
        author_name="B",
        title="T2",
        url="u2",
        phase_score=0.24,
        stage_type="initial_attempt",
        preconditions=[],
        incompatible_tags=["已离职"],
        cause_action="先在工位开启低耗能攒钱模式，攒够半年开销再说",
        turning_point="新项目被转交给新人，周会上坐到桌角边缘",
        vivid_details="午饭从三十块降到十五块的盒饭",
        emotional_polarity=-0.30,
    )
    early_c = BodySliceCapsule(
        slice_id="s_early_3",
        source_post_id="p3",
        author_name="C",
        title="T3",
        url="u3",
        phase_score=0.22,
        stage_type="initial_attempt",
        preconditions=[],
        incompatible_tags=[],
        cause_action="直接提交辞职报告，准备彻底放空休息一个月",
        turning_point="离职第二天早上睁眼没有闹钟反而心慌",
        vivid_details="银行卡数字每天减少的失重感",
        emotional_polarity=-0.40,
    )
    premature_ending = BodySliceCapsule(
        slice_id="s_late_99",
        source_post_id="p99",
        author_name="Z",
        title="T99",
        url="u99",
        phase_score=0.86,
        stage_type="climax",
        preconditions=[],
        incompatible_tags=[],
        cause_action="历经半年终于上岸拿到高薪大厂最终Offer尘埃落定",
        turning_point="一切都结束了",
        vivid_details="签完字走出大楼",
        emotional_polarity=0.90,
    )

    pool = SlicePoolManager(body_slices=[early_a, early_b, early_c, premature_ending])
    toolbox = AgentToolbox(pool)
    snapshot = StorySnapshot(current_phase=0.10, active_tags={"在职状态"})

    # Tool P1 必须在早期屏蔽 0.86 的结尾级切片
    candidates = toolbox.tool_query_phase_window(current_phase=0.10, step_delta=0.18)
    assert all(c.slice_id != "s_late_99" for c in candidates)

    # Director + Critic 选出 Top 3 全部落在早期水位
    perception = PerceptionModule().perceive(snapshot, pool)
    director = DirectorAgent()
    plan = await director.plan_next_top3(snapshot, perception, toolbox)
    assert not plan.should_end
    assert len(plan.proposals) == 3
    assert all(p.slice_capsule.phase_score < 0.45 for p in plan.proposals)

    # 人为构造违背水位（早熟）与互斥状态（已离职）的非法提案，验证 CriticAgent 精准驳回
    critic = CriticAgent()
    bad_snapshot = StorySnapshot(current_phase=0.12, active_tags={"已离职"})
    verdict = await critic.review_proposals(
        bad_snapshot,
        [
            SliceProposal(
                choice_id="c1",
                choice_label="大结局终于上岸",
                tension_type="bold",
                slice_capsule=premature_ending,
            ),
            SliceProposal(
                choice_id="c2",
                choice_label="留工位省钱",
                tension_type="steady",
                slice_capsule=early_b,  # incompatible_tags=["已离职"]
            ),
        ],
    )
    assert verdict.approved is False
    assert "s_late_99" in verdict.rejected_slice_ids
    assert "s_early_2" in verdict.rejected_slice_ids


# ============================================================
# 3. 2 层前瞻选择树构建 + 未选分支剪枝与切片 GC 回收再利用验证
# ============================================================


@pytest.mark.asyncio
async def test_lookahead_tree_pruning_and_slice_recycling_gc() -> None:
    orch = NarrativeOrchestrator()
    run = await orch.create_story(
        user_id=None,
        anon_token="anon_gc_test",
        entry_mode="prompt",
        user_prompt="20岁攒了8万块想在大学城旁边做校园外卖创业",
        total_stages=5,
    )

    # 1. 开局并预演 2 层前瞻选择树
    opening_events = [ev async for ev in orch.stream_opening(run)]
    assert any(ev.event == "done" for ev in opening_events)

    sess = orch.get_runtime_session(run.run_id)
    assert sess is not None
    root = sess.tree_manager.current_root
    # Depth=1 应有 3 个即时分支，且已预生成小说正文
    assert len(root.children) == 3
    assert all(c.depth_from_root == 1 for c in root.children)
    assert all(bool(c.pregenerated_narrative) for c in root.children)

    # Depth=2 骨架也应已展开，且所绑定的切片在池中均处于 RESERVED 状态
    depth2_children = [gc for c in root.children for gc in c.children]
    assert len(depth2_children) >= 3
    stats_before = sess.blackboard.slice_pool.stats()
    assert stats_before["reserved"] >= 6

    # 记录被放弃的两棵子树 (c2, c3 及其 Depth=2 后代) 占用的切片 ID
    discarded_slice_ids: set[str] = set()
    for sibling in root.children:
        if sibling.choice_id != "c1":
            if sibling.bound_slice_id:
                discarded_slice_ids.add(sibling.bound_slice_id)
            for grand in sibling.children:
                if grand.bound_slice_id:
                    discarded_slice_ids.add(grand.bound_slice_id)
    assert len(discarded_slice_ids) >= 2
    for sid in discarded_slice_ids:
        assert sess.blackboard.slice_pool.get_slice(sid).state == SliceState.RESERVED

    # 2. 确认开局 -> 进入第 1 步
    run = await orch.confirm_opening(run)
    st1_events = [ev async for ev in orch.stream_stage(run, 1)]
    assert any(ev.event == "choices" for ev in st1_events)

    # 3. 玩家选中 c1！验证：
    #    - c2 / c3 子树被标为 PRUNED
    #    - discarded_slice_ids 被 GC 回收回 AVAILABLE
    #    - c1 的切片被 COMMITTED
    #    - c1 晋升为新根并向后滑窗展开新的 Depth=2
    c1_node = sess.tree_manager.find_child_by_choice_id("c1")
    c2_node = sess.tree_manager.find_child_by_choice_id("c2")
    assert c1_node is not None and c2_node is not None
    c1_slice_id = c1_node.bound_slice_id

    choose_res = await orch.choose_stage(run, 1, choice_id="c1", custom_text=None)
    assert choose_res["next_action"] == "next_stage"
    assert choose_res["next_stage"] == 2

    assert c2_node.status == NodeRolloutStatus.PRUNED
    assert sess.blackboard.slice_pool.get_slice(c1_slice_id).state == SliceState.COMMITTED
    assert set(sess.last_recycle_info) >= discarded_slice_ids

    # 等待新根后台 Depth=2 扩展完成，验证刚回收回来的切片在新树中仍可再次被复用或保持 AVAILABLE
    await orch.await_background_expansion(run.run_id)
    for sid in discarded_slice_ids:
        st = sess.blackboard.slice_pool.get_slice(sid).state
        assert st in (SliceState.AVAILABLE, SliceState.RESERVED)
    assert sess.tree_manager.current_root.node_id == c1_node.node_id
    assert sess.tree_manager.current_root.depth_from_root == 0


# ============================================================
# 4. FastAPI HTTP & SSE 全链路闭环（含开局重摇锚点不变、自由输入、动态收束与知乎溯源）
# ============================================================


@pytest.mark.asyncio
async def test_fastapi_full_lifecycle_with_regenerate_custom_input_and_ending() -> None:
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. 检查登录态与演示卡片
        me_resp = await client.get("/api/v1/auth/me")
        assert me_resp.status_code == 200
        assert me_resp.json()["data"]["authenticated"] is False

        cards_resp = await client.get("/api/v1/demo/cards")
        assert cards_resp.status_code == 200
        assert len(cards_resp.json()["data"]["cards"]) == 3

        # 2. 用第一句话 (prompt) 建局 -> 下发 lks_anon cookie
        create_resp = await client.post(
            "/api/v1/stories",
            json={
                "entry_mode": "prompt",
                "user_prompt": "26岁准备二战考研，但秋招拿到一个保底小公司offer犹豫要不要签",
                "total_stages": 4,
            },
        )
        assert create_resp.status_code == 200
        run_id = create_resp.json()["data"]["run_id"]
        assert create_resp.json()["data"]["status"] == "intent_ready"

        # 3. 首次开局 SSE + 验证主角固化
        open1_resp = await client.post(f"/api/v1/stories/{run_id}/opening/stream", json={"regenerate": False})
        assert open1_resp.status_code == 200
        open1_events = _parse_sse(open1_resp.text)
        done1 = next(d for name, d in open1_events if name == "done")
        assert done1["status"] == "opening_ready"

        dbg1 = (await client.get(f"/api/v1/debug/runs/{run_id}/tree-and-pool")).json()["data"]
        protagonist_before = dbg1["protagonist"]
        assert protagonist_before is not None

        # 4. 重摇开局 (regenerate=true) -> 校验主角姓名/年龄/背景绝不漂移
        open2_resp = await client.post(f"/api/v1/stories/{run_id}/opening/stream", json={"regenerate": True})
        assert open2_resp.status_code == 200
        done2 = next(d for name, d in _parse_sse(open2_resp.text) if name == "done")
        assert done2["regenerate_remaining"] == 4

        dbg2 = (await client.get(f"/api/v1/debug/runs/{run_id}/tree-and-pool")).json()["data"]
        assert dbg2["protagonist"] == protagonist_before

        # 5. 确认开局 -> 连续推进剧情直到引擎动态触发结束节点
        confirm_resp = await client.post(f"/api/v1/stories/{run_id}/confirm")
        assert confirm_resp.status_code == 200
        assert confirm_resp.json()["data"]["current_stage"] == 1

        stage_idx = 1
        while True:
            st_resp = await client.post(f"/api/v1/stories/{run_id}/stages/{stage_idx}/stream")
            assert st_resp.status_code == 200
            st_events = _parse_sse(st_resp.text)
            choices_ev = next(d for name, d in st_events if name == "choices")
            assert len(choices_ev["choices"]) >= 1

            # 第 2 步故意测试玩家自由输入 ("custom")，其余选 c1
            if stage_idx == 2:
                payload = {
                    "choice_id": "custom",
                    "custom_text": "我决定先跟家人和导师坦诚沟通真实压力，再去自习室重新列计划",
                }
            else:
                payload = {"choice_id": choices_ev["choices"][0]["id"], "custom_text": None}

            ch_resp = await client.post(f"/api/v1/stories/{run_id}/stages/{stage_idx}/choose", json=payload)
            assert ch_resp.status_code == 200
            ch_data = ch_resp.json()["data"]
            if ch_data["next_action"] == "ending":
                assert ch_data["status"] == "ending_ready"
                break
            stage_idx = ch_data["next_stage"]
            assert stage_idx <= 4

        # 6. 结局收束与知乎真实原帖溯源揭晓
        end_resp = await client.post(f"/api/v1/stories/{run_id}/ending/stream")
        assert end_resp.status_code == 200
        end_events = _parse_sse(end_resp.text)
        summary_ev = next(d for name, d in end_events if name == "source_summary")
        done_end = next(d for name, d in end_events if name == "done")
        assert done_end["status"] == "completed"
        assert len(summary_ev["stages"]) >= 1
        assert any(len(g["posts"]) >= 1 for g in summary_ev["stages"])

        # 7. 回看完整存档 + 验证未完成前隐藏溯源而完成后展示溯源
        detail_resp = await client.get(f"/api/v1/stories/{run_id}")
        assert detail_resp.status_code == 200
        detail = detail_resp.json()["data"]
        assert detail["status"] == "completed"
        assert len(detail["sources"]) >= 1

        # 8. 登录后自动认领游客局
        login_resp = await client.post("/api/v1/auth/mock-login", json={"nickname": "看山测试员"})
        assert login_resp.status_code == 200
        assert login_resp.json()["data"]["claimed_runs_count"] == 1
        list_resp = await client.get("/api/v1/stories?status=completed")
        assert list_resp.status_code == 200
        assert list_resp.json()["data"]["total"] == 1


@pytest.mark.asyncio
async def test_guided_onboarding_and_validation_envelopes() -> None:
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. guided 建局
        create_resp = await client.post(
            "/api/v1/stories",
            json={"entry_mode": "guided", "user_prompt": None, "total_stages": 4},
        )
        assert create_resp.status_code == 200
        data = create_resp.json()["data"]
        run_id = data["run_id"]
        assert data["status"] == "onboarding"
        assert data["next_card"]["card_id"] == "card_01"

        # 2. 第 1 轮传保留字 "custom" 触发 400/10001 统一信封
        bad_resp = await client.post(
            f"/api/v1/stories/{run_id}/onboarding/answer",
            json={
                "card_id": "card_01",
                "action": "submit",
                "selected_option_ids": ["custom"],
                "custom_text": None,
            },
        )
        assert bad_resp.status_code == 400
        assert bad_resp.json()["code"] == 10001

        # 3. 依次完成 3 轮引导问答并验证幂等重放
        r1 = await client.post(
            f"/api/v1/stories/{run_id}/onboarding/answer",
            json={
                "card_id": "card_01",
                "action": "submit",
                "selected_option_ids": ["opt_quit"],
                "custom_text": None,
            },
        )
        assert r1.status_code == 200
        assert r1.json()["data"]["completed"] is False
        assert r1.json()["data"]["next_card"]["card_id"] == "card_02"

        # 幂等重提交 card_01
        r1_idem = await client.post(
            f"/api/v1/stories/{run_id}/onboarding/answer",
            json={
                "card_id": "card_01",
                "action": "submit",
                "selected_option_ids": ["opt_quit"],
                "custom_text": None,
            },
        )
        assert r1_idem.status_code == 200
        assert r1_idem.json()["data"]["next_card"]["card_id"] == "card_02"

        r2 = await client.post(
            f"/api/v1/stories/{run_id}/onboarding/answer",
            json={
                "card_id": "card_02",
                "action": "submit",
                "selected_option_ids": ["opt_real"],
                "custom_text": None,
            },
        )
        assert r2.status_code == 200
        assert r2.json()["data"]["next_card"]["card_id"] == "card_03"

        r3 = await client.post(
            f"/api/v1/stories/{run_id}/onboarding/answer",
            json={
                "card_id": "card_03",
                "action": "skip",
                "selected_option_ids": [],
                "custom_text": None,
            },
        )
        assert r3.status_code == 200
        assert r3.json()["data"]["completed"] is True
        assert r3.json()["data"]["status"] == "intent_ready"
        assert r3.json()["data"]["intent"]["entry_mode"] == "guided"


@pytest.mark.asyncio
async def test_root_playground_and_docs_available() -> None:
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        root_resp = await client.get("/")
        assert root_resp.status_code == 200
        assert "人生岔路口" in root_resp.text
        assert "前瞻选择树" in root_resp.text

        docs_resp = await client.get("/docs")
        assert docs_resp.status_code == 200


@pytest.mark.asyncio
async def test_long_story_pacing_and_anti_ai_cliche() -> None:
    """验证：1) 默认 8 步长篇不会在 3 步草草收尾；2) 去 AI 套话、去策略前缀且篇幅扎实。"""
    banned_phrases = (
        "微凉的空气",
        "冷白的光",
        "命运的齿轮",
        "粗粝的横截面",
        "果断出击：",
        "稳中求进：",
        "另辟蹊径：",
    )
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        create_resp = await client.post(
            "/api/v1/stories",
            json={
                "entry_mode": "prompt",
                "user_prompt": "28岁大厂运营想裸辞休息半年再找工作",
                "total_stages": 8,
            },
        )
        assert create_resp.status_code == 200
        run_id = create_resp.json()["data"]["run_id"]

        open_resp = await client.post(f"/api/v1/stories/{run_id}/opening/stream", json={"regenerate": False})
        open_done = next(d for name, d in _parse_sse(open_resp.text) if name == "done")
        assert len(open_done["opening_text"]) >= 280
        for bad in banned_phrases:
            assert bad not in open_done["opening_text"]

        await client.post(f"/api/v1/stories/{run_id}/confirm")

        stage_count = 0
        stage_idx = 1
        while True:
            stage_count += 1
            st_resp = await client.post(f"/api/v1/stories/{run_id}/stages/{stage_idx}/stream")
            st_events = _parse_sse(st_resp.text)
            choices_ev = next(d for name, d in st_events if name == "choices")
            done_ev = next(d for name, d in st_events if name == "done")
            assert len(done_ev["narrative_text"]) >= 280
            for bad in banned_phrases:
                assert bad not in done_ev["narrative_text"]
                for ch in choices_ev["choices"]:
                    assert bad not in ch["label"]

            ch_resp = await client.post(
                f"/api/v1/stories/{run_id}/stages/{stage_idx}/choose",
                json={"choice_id": choices_ev["choices"][0]["id"], "custom_text": None},
            )
            ch_data = ch_resp.json()["data"]
            if ch_data["next_action"] == "ending":
                break
            stage_idx = ch_data["next_stage"]

        # 最少经历 >= 5 步，绝不 3 步草率完结
        assert stage_count >= 5

        end_resp = await client.post(f"/api/v1/stories/{run_id}/ending/stream")
        end_done = next(d for name, d in _parse_sse(end_resp.text) if name == "done")
        assert len(end_done["ending_text"]) >= 300
        for bad in banned_phrases:
            assert bad not in end_done["ending_text"]


# ============================================================
# 5. 在线知乎检索器、高优先级动态补抓与 Agent 知识分叉续写验证
# ============================================================


@pytest.mark.asyncio
async def test_zhihu_open_api_retriever_and_extra_clean_corpus() -> None:
    import httpx
    from app.config import EngineSettings
    from app.engine.adapters import ZhihuOpenApiRetriever

    # 1. 验证 LocalZhihuSourceRetriever 合并读取 data/zhihu_stories_clean.json
    local = LocalZhihuSourceRetriever(batch_size=8)
    clean_posts = local._load_all_posts()
    assert any("深夜外卖单" in p["title"] or "便利店星光" in p["title"] for p in clean_posts)

    # 2. 验证 ZhihuOpenApiRetriever 在配置 ZHIHU_ACCESS_SECRET 时现场调用知乎搜索并带鉴权头
    captured_headers: dict[str, str] = {}
    captured_params: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_headers["auth"] = request.headers.get("Authorization", "")
        captured_headers["ts"] = request.headers.get("X-Request-Timestamp", "")
        captured_params.append(request.url.params.get("Query", ""))
        return httpx.Response(
            200,
            json={
                "Code": 0,
                "Data": {
                    "Items": [
                        {
                            "ContentID": "live_zhihu_9001",
                            "ContentType": "answer",
                            "Title": "急诊科夜班护士换班后转行经历 - 知乎",
                            "AuthorName": "夜班阿林",
                            "Url": "https://www.zhihu.com/question/999/answer/9001",
                            "VoteUpCount": 128,
                            "CommentCount": 14,
                            "ContentText": (
                                "那年我在急诊科连值了半年夜班，每天凌晨三点都在核对交班本、盯着监护仪上的数字发呆，连轴转到天亮才拎着早点回出租屋。"
                                "头两个月每次下班回到家睡到下午三点醒来嘴里一点味觉都没有，手机里全是家里发来的劝转行消息和账单提醒。"
                                "后来因为身体实在吃不消决定转岗，第二个月去参加社区诊所面试却连续被压薪资，HR 拿着我的排班记录反复追问稳定性，"
                                "直到第三个月底老同事拉了我一把，才终于在康复中心重新落脚定下来，把作息和账本都慢慢掰回正轨。"
                            ),
                        }
                    ]
                },
            },
        )

    settings = EngineSettings(zhihu_access_secret="test_secret_xyz", dynamic_refetch_count=4)
    retriever = ZhihuOpenApiRetriever(
        settings=settings,
        fallback=local,
        transport=httpx.MockTransport(handler),
    )
    res = await retriever.retrieve(
        RetrievalContext(
            run_id="r_live_1",
            stage_index=2,
            total_stages=8,
            intent=StoryIntent(
                entry_mode="prompt",
                situation="急诊科值夜班想换一份作息规律的工作",
                tone="冷静写实",
                takeaway="看清转岗代价",
                extra_keywords=["急诊科", "夜班", "转行"],
            ),
            custom_queries=["急诊科 夜班 转岗 真实经历"],
            retrieval_reason="low_engagement",
        )
    )
    assert captured_headers["auth"] == "Bearer test_secret_xyz"
    assert captured_headers["ts"].isdigit()
    assert "急诊科 夜班 转岗 真实经历" in captured_params
    assert any(p.content_id == "live_zhihu_9001" for p in res.posts)


@pytest.mark.asyncio
async def test_priority1_dynamic_refetch_takes_precedence_over_knowledge_branching() -> None:
    from app.engine.blackboard.story_blackboard import StoryBlackboard
    from app.engine.protocols import ProtagonistProfile
    from app.engine.schemas.tree_node import LookaheadNode
    from app.engine.tree.lookahead_tree import LookaheadTreeManager
    from app.engine.tree.speculative_runner import SpeculativeRunner

    # 初始池只有 1 条且极度单调压抑（触发不足以续写长故事 + 低吸引度）
    weak_slice = BodySliceCapsule(
        slice_id="weak_only_1",
        source_post_id="p_weak",
        author_name="A",
        title="老帖",
        url="https://www.zhihu.com/question/1/answer/1",
        phase_score=0.22,
        stage_type="initial_attempt",
        cause_action="继续留在原地加班忍受消耗",
        turning_point="连续两周失眠，账户开销还在增加",
        vivid_details="每天晚上十一点走出写字楼，看着空荡荡的地铁口发呆",
        emotional_polarity=-0.65,
    )
    pool = SlicePoolManager(body_slices=[weak_slice])
    blackboard = StoryBlackboard(
        run_id="r_prio1",
        intent=StoryIntent(
            entry_mode="prompt",
            situation="28岁运营在高压加班与副业转行之间犹豫",
            tone="冷静写实",
            takeaway="找到破局出路",
            extra_keywords=["加班", "副业", "转行"],
        ),
        protagonist=ProtagonistProfile(name="林舟", gender="男", age="28岁", background="互联网运营"),
        slice_pool=pool,
    )
    root = LookaheadNode(
        node_id="root_p1",
        snapshot=StorySnapshot(
            current_phase=0.12,
            recent_emotions=[-0.5, -0.6],
            summary_so_far="林舟连续加班到深夜，手头只剩两万存款。",
        ),
        status=NodeRolloutStatus.READY,
    )
    tree = LookaheadTreeManager(root)

    refetch_calls: list[tuple[list[str], str]] = []

    async def fake_refetch(bb: StoryBlackboard, snap: StorySnapshot, queries: list[str], reason: str) -> int:
        refetch_calls.append((queries, reason))
        bb.dynamic_refetch_count += 1
        fresh_slices = [
            BodySliceCapsule(
                slice_id="fresh_zhihu_1",
                source_post_id="p_fresh_1",
                author_name="答主甲",
                title="副业接单三个月后我辞掉了主业",
                url="https://www.zhihu.com/question/2/answer/1",
                phase_score=0.25,
                stage_type="initial_attempt",
                cause_action="趁周末先接一单小型外包试水客户反馈",
                turning_point="第一单三天就结清了两千八百块尾款，手里第一次有了主业之外的现金流",
                vivid_details="周日晚上十点收到客户转账截图，顺手把收款码存进备忘录",
                emotional_polarity=0.55,
            ),
            BodySliceCapsule(
                slice_id="fresh_zhihu_2",
                source_post_id="p_fresh_2",
                author_name="答主乙",
                title="谈薪失败当场走人的教训",
                url="https://www.zhihu.com/question/2/answer/2",
                phase_score=0.28,
                stage_type="friction",
                cause_action="直接找总监摊牌要求调薪或调休",
                turning_point="总监当场把绩效表拍在桌上，两人谈崩后你被移出核心群",
                vivid_details="会议室空调开得很低，你合上电脑走出门时同事都在低头装作看屏幕",
                emotional_polarity=-0.35,
            ),
            BodySliceCapsule(
                slice_id="fresh_zhihu_3",
                source_post_id="p_fresh_3",
                author_name="答主丙",
                title="跨界去小团队做增长的半年",
                url="https://www.zhihu.com/question/2/answer/3",
                phase_score=0.26,
                stage_type="initial_attempt",
                cause_action="联系半年前跳槽的前同事内推冷启动项目",
                turning_point="对方约你周三下班后碰面聊具体股权和底薪方案",
                vivid_details="咖啡馆角落里对方把合同草稿划了三条红线推给你",
                emotional_polarity=0.25,
            ),
        ]
        bb.slice_pool.add_slices([], fresh_slices)
        return len(fresh_slices)

    runner = SpeculativeRunner(refetch_callback=fake_refetch, max_dynamic_refetches=4)
    await runner.expand_to_depth(root, blackboard, tree, max_depth=1, max_steps=8, background_depth2=False)

    assert len(refetch_calls) == 1
    assert len(refetch_calls[0][0]) >= 1
    assert len(root.children) == 3
    # 优先级 1 成功补足知乎切片后，应全部使用知乎切片，无需退化到 Agent 知识分叉
    assert all(c.source_kind == "zhihu" for c in root.children)
    assert blackboard.knowledge_branch_count == 0


@pytest.mark.asyncio
async def test_priority2_agent_knowledge_branches_sustain_long_story_without_fake_sources() -> None:
    from app.engine.protocols import StoryRetriever, RetrievalResult, SearchPlan, StoryFilter

    class TinyExhaustingRetriever(StoryRetriever):
        """模拟只有 1 篇帖子、后续去知乎临时补抓也搜不到更多新帖的场景。"""

        def __init__(self) -> None:
            self.calls: list[RetrievalContext] = []

        async def retrieve(self, ctx: RetrievalContext) -> RetrievalResult:
            self.calls.append(ctx)
            posts: list[ZhihuPostRef] = []
            if len(self.calls) == 1:
                posts = [
                    ZhihuPostRef(
                        content_id="tiny_post_1",
                        content_type="answer",
                        title="小众手工作坊试错记录",
                        author_name="木工阿南",
                        url="https://www.zhihu.com/question/888/answer/1",
                        content_text=(
                            "辞职回老家盘下一间三十平米老车库时，我手里一共只有四万块。\n\n"
                            "头两周每天拉材料装货架累得腰直不起来，第一笔订单只有六百块利润。\n\n"
                            "到了第二个月房东突然通知要涨租五百，账上的钱一下见了底。"
                        ),
                        vote_up_count=35,
                        story_signal=StorySignal(
                            is_story=True, has_timeline=True, has_ending=False, story_score=0.80
                        ),
                    )
                ]
            return RetrievalResult(
                plan=SearchPlan(
                    stage_goal="小众手工作坊经历",
                    queries=ctx.custom_queries or ["手工作坊 经历"],
                    story_filter=StoryFilter(),
                ),
                posts=posts,
                degraded=not bool(posts),
            )

    tiny_retriever = TinyExhaustingRetriever()
    orch = NarrativeOrchestrator(retriever=tiny_retriever)
    run = await orch.create_story(
        user_id=None,
        anon_token="anon_kb_test",
        entry_mode="prompt",
        user_prompt="30岁辞职回老家盘下一间三十平米老车库做木工手工作坊",
        total_stages=6,
    )
    _ = [ev async for ev in orch.stream_opening(run)]
    run = await orch.confirm_opening(run)

    stage_idx = 1
    steps_played = 0
    while True:
        steps_played += 1
        st_events = [ev async for ev in orch.stream_stage(run, stage_idx)]
        choices_ev = next(ev.data for ev in st_events if ev.event == "choices")
        assert len(choices_ev["choices"]) == 3
        chosen = choices_ev["choices"][0]["id"]
        res = await orch.choose_stage(run, stage_idx, choice_id=chosen, custom_text=None)
        if res["next_action"] == "ending":
            break
        stage_idx = res["next_stage"]
        run = await orch.repo.get_run(run.run_id)  # type: ignore[assignment]

    # 即使知乎原帖极少，依然顺畅推演完整长故事 (>=5 步)
    assert steps_played >= 5

    sess = orch.get_runtime_session(run.run_id)
    assert sess is not None
    # 确认先触发了优先级 1（尝试补抓知乎），再由优先级 2（Agent 知识分叉）补足后续剧情
    assert sess.blackboard.dynamic_refetch_count >= 1
    assert sess.blackboard.knowledge_branch_count >= 1
    assert len(tiny_retriever.calls) >= 2

    # 结局溯源中不能把 Agent 知识分叉伪造成知乎原帖（只允许出现真实存在的 tiny_post_1）
    sources = await orch.repo.get_run_sources(run.run_id)
    all_cids = [p.content_id for g in sources for p in g.posts]
    assert all(cid == "tiny_post_1" for cid in all_cids)


@pytest.mark.asyncio
async def test_retrieve_pipeline_upstream_alignment_and_horror_mode(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    import retrieve as rt
    import convert_retrieve
    from app.config import EngineSettings
    from app.engine.adapters import RetrievePipelineRetriever

    # 1. 验证 retrieve.py 上游过滤原理与新字段保留（mock search 避免外网）
    searched_queries: list[str] = []

    def fake_search(query: str, count: int = 6) -> list[dict]:
        searched_queries.append(query)
        return [
            {
                "ContentID": "rt_opinion_1",
                "Title": "裸辞是不是一个正确的选择？",  # 观点词标题，应被 title_is_opinion 拦截
                "AuthorName": "某讲师",
                "Url": "https://www.zhihu.com/question/1/answer/1",
                "VoteUpCount": 100,
                "CommentCount": 20,
                "ContentText": (
                    "去年我裸辞后休息了半年，后来慢慢投简历重新找工作，最后顺利入职。"
                    "其实这个事情要分情况看待，建议大家先算清存款再做决定，多留几个月的退路。"
                ),
            },
            {
                "ContentID": "rt_non_story_2",
                "Title": "分享我的备忘录",
                "AuthorName": "某网友",
                "Url": "https://www.zhihu.com/question/1/answer/2",
                "VoteUpCount": 10,
                "CommentCount": 1,
                "ContentText": "短文本不足一百二十字。",
            },
            {
                "ContentID": "rt_story_real_3",
                "ContentType": "answer",
                "Title": "裸辞三个月后我的真实账单",
                "AuthorName": "北漂小陈",
                "Url": "https://www.zhihu.com/question/1/answer/3",
                "VoteUpCount": 260,
                "CommentCount": 42,
                "EditTime": "1700000000",
                "ContentText": (
                    "去年十月我把工牌交回前台那天，银行卡里一共只剩三万二千块钱，本来以为终于能卸下加班压力轻松休息一两个月。"
                    "头两周睡到自然醒确实痛快，可结果第三周开始每天凌晨两点半就睁眼睡不着，翻开记账软件一笔笔算房租、水电和社保代缴。"
                    "后来连续跑了十几场面试又屡次因为空窗期被 HR 压薪资，房租到期那天兜里见底差点撑不住，直到第三个月底前同事拉了我一把，"
                    "我才终于在一个三十人的小团队重新落脚定下来，先把每个月的生活费稳住再说。"
                ),
            },
        ]

    monkeypatch.setattr(rt, "search", fake_search)
    monkeypatch.setattr(rt, "_active_cli", lambda: "mock-zhihu-cli")

    settings = EngineSettings(enable_zhihu_cli=True, initial_retrieve_count=6)
    retriever = RetrievePipelineRetriever(settings=settings)
    res = await retriever.retrieve(
        RetrievalContext(
            run_id="r_rt_upstream",
            stage_index=0,
            total_stages=6,
            intent=StoryIntent(
                entry_mode="prompt",
                situation="27岁想裸辞休息半年",
                tone="冷静写实",
                takeaway="看清真实代价",
                extra_keywords=["裸辞"],
            ),
        )
    )
    # Query 改写与 retrieve.build_queries("裸辞", "real") 对齐
    assert any("裸辞后来怎么样了" == q for q in searched_queries)
    assert any("裸辞后的真实经历" == q for q in searched_queries)
    # 观点词和短文本被拦截，真实故事保留且排在最前、完整保留元数据
    cids = [p.content_id for p in res.posts]
    assert "rt_opinion_1" not in cids
    assert "rt_non_story_2" not in cids
    assert cids[0] == "rt_story_real_3"
    assert res.posts[0].vote_up_count == 260
    assert res.posts[0].comment_count == 42

    # 2. 验证 horror 模式（第三人称恐怖/悬疑叙事自动放行，不必强制第一人称“我”）
    def fake_horror_search(query: str, count: int = 6) -> list[dict]:
        return [
            {
                "ContentID": "rt_horror_1",
                "ContentType": "article",
                "Title": "老宿舍楼四楼尽头的门禁卡",
                "AuthorName": "夜巡员",
                "Url": "https://www.zhihu.com/p/777777",
                "VoteUpCount": 88,
                "CommentCount": 12,
                "ContentText": (
                    "林远在深夜值班巡楼时，手里拿着手电筒沿着潮湿的楼梯走到四楼，突然发现尽头那间早就封存多年的储藏室门缝底下透出一截湿漉漉的红绳，"
                    "空气里还飘着一股像老井水一样的铁锈味。当时他以为只是保洁阿姨白天打扫落下的抹布，顺手拍了张照片发到值班群里，"
                    "后来调取走廊监控才发现画面里整晚根本没有人进过四楼，结果第二天早上六点半推开值班室大门时，"
                    "门把手上正挂着昨晚那张已经消磁的旧门禁卡，最后整栋楼的门禁系统都突然失灵了。"
                ),
            }
        ]

    monkeypatch.setattr(rt, "search", fake_horror_search)
    horror_res = await retriever.retrieve(
        RetrievalContext(
            run_id="r_rt_horror",
            stage_index=0,
            total_stages=5,
            intent=StoryIntent(
                entry_mode="prompt",
                situation="深夜值班撞见老宿舍楼灵异怪事",
                tone="高能博弈",
                takeaway="体验悬疑惊悚走向",
                extra_keywords=["灵异", "夜班"],
            ),
        )
    )
    assert horror_res.posts[0].content_id == "rt_horror_1"

    # 3. 验证 retrieve_stories() 产物经 convert_retrieve.py 转换后完全保留 id/vote/comment
    monkeypatch.setattr(rt, "search", fake_search)
    rt_out = rt.retrieve_stories(["裸辞后来怎么样了"], mode="real", classify=False)
    raw_out = {
        "theme": "裸辞",
        "mode": "real",
        "storylines": {"翻身上岸": rt_out["posts"]},
        "opinions": rt_out["opinions"],
    }
    sample_file = tmp_path / "_retrieve_裸辞_real.json"
    sample_file.write_text(json.dumps(raw_out, ensure_ascii=False), encoding="utf-8")
    converted, stats = convert_retrieve.convert(sample_file)
    assert stats["total"] == 1
    assert converted[0]["id"] == "rt_story_real_3"
    assert converted[0]["vote"] == 260
    assert converted[0]["comment"] == 42
    assert converted[0]["theme"] == "quit_job"


@pytest.mark.asyncio
async def test_story_weaver_frontend_bridge_full_flow() -> None:
    """验证方案 A：frontend React 四题引导开局 + StoryWeaverAdapter 全链路接入 Multi-Agent 引擎。"""
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. 目录与四题卡片均可玩
        cat_resp = await client.get("/api/v1/story-weaver/catalog")
        assert cat_resp.status_code == 200
        assert cat_resp.json()["playable_opening_available"] is True

        cards_resp = await client.get("/api/v1/story-weaver/intent-cards")
        assert cards_resp.status_code == 200
        assert len(cards_resp.json()["cards"]) == 4

        # 2. 用 React IntentAnswers 结构校验四题引导意图
        val_resp = await client.post(
            "/api/v1/story-weaver/intent/validate",
            json={
                "answers": {
                    "topicTags": ["resignation"],
                    "random": False,
                    "durationTier": "quick",
                    "primaryGenre": "realistic_choice",
                    "secondaryGenre": None,
                    "unlimitedGenre": False,
                    "genderPreference": "female",
                    "requiredCharacterTags": [],
                    "excludedCharacterTags": [],
                    "requiredEventTags": [],
                    "excludedEventTags": [],
                    "q4Skipped": False,
                }
            },
        )
        assert val_resp.status_code == 200
        v1_intent = val_resp.json()["intent"]
        assert v1_intent["schema_version"] == "story-weaver.intent.v1"
        assert v1_intent["duration_tier"] == "quick"

        # 3. 建局 (201) + 生成多个开场候选 + 切换预览 + 确认开局
        cr_resp = await client.post("/api/v1/stories", json={"intent": v1_intent})
        assert cr_resp.status_code == 201
        sw_run = cr_resp.json()["run"]
        run_id = sw_run["run_id"]
        assert sw_run["status"] == "intent"

        op_search = await client.post(
            "/api/v1/story-weaver/openings/search",
            json={"run_id": run_id, "intent": v1_intent},
        )
        assert op_search.status_code == 200
        candidates = op_search.json()["candidates"]
        assert len(candidates) >= 2

        put_resp = await client.put(f"/api/v1/stories/{run_id}/openings", json={"candidates": candidates})
        assert put_resp.status_code == 200
        assert put_resp.json()["run"]["status"] == "opening"

        second_id = candidates[1]["opening_id"]
        prev_resp = await client.patch(
            f"/api/v1/stories/{run_id}/openings/preview", json={"opening_id": second_id}
        )
        assert prev_resp.status_code == 200
        assert prev_resp.json()["run"]["preview_opening_id"] == second_id

        conf_resp = await client.post(f"/api/v1/stories/{run_id}/openings/{second_id}/confirm")
        assert conf_resp.status_code == 200
        run_data = conf_resp.json()["run"]
        assert run_data["status"] == "running"
        curr_node_id = run_data["current_node_id"]
        playthrough_id = run_data["active_playthrough_id"]

        # 4. 沿分支推进直至结局，再验证报告与多周目重开
        while True:
            node_resp = await client.get(f"/api/v1/stories/{run_id}/nodes/{curr_node_id}")
            assert node_resp.status_code == 200
            node = node_resp.json()["node"]
            if node["status"] == "ending":
                break
            assert len(node["choices"]) >= 1
            ch_resp = await client.post(
                f"/api/v1/stories/{run_id}/nodes/{curr_node_id}/choose",
                json={"choice_id": node["choices"][0]["id"], "candidate_index": 0},
            )
            assert ch_resp.status_code == 200
            next_node = ch_resp.json()["node"]
            curr_node_id = next_node["node_id"]
            if next_node["status"] == "ending":
                break

        rep_resp = await client.get(f"/api/v1/stories/{run_id}/playthroughs/{playthrough_id}/report")
        assert rep_resp.status_code == 200
        assert rep_resp.json()["ending_node"]["status"] == "ending"
        assert len(rep_resp.json()["decisions"]) >= 1

        replay_resp = await client.post(f"/api/v1/stories/{run_id}/playthroughs")
        assert replay_resp.status_code == 200
        assert replay_resp.json()["playthrough"]["status"] == "active"

        # 5. 验证调试接口返回实时检索 vs 本地库统计日志
        dbg_resp = await client.get(f"/api/v1/debug/runs/{run_id}/tree-and-pool")
        assert dbg_resp.status_code == 200
        dbg_data = dbg_resp.json()["data"]
        assert len(dbg_data["retrieval_logs"]) >= 1
        first_log = dbg_data["retrieval_logs"][0]
        assert first_log["total"] == (
            first_log["live_cli_count"]
            + first_log["live_api_count"]
            + first_log["local_corpus_count"]
            + first_log["fallback_synthetic_count"]
        )


@pytest.mark.asyncio
async def test_retrieval_source_counts_breakdown(monkeypatch: pytest.MonkeyPatch) -> None:
    """验证每次检索均准确统计：实时搜索（CLI/API）条数 vs 从本地库寻找条数。"""
    import httpx
    import retrieve as rt
    from app.config import EngineSettings
    from app.engine.adapters import LocalZhihuSourceRetriever, RetrievePipelineRetriever, ZhihuOpenApiRetriever

    def fake_cli_search(query: str, count: int = 6) -> list[dict]:
        return [
            {
                "ContentID": "cnt_cli_1",
                "ContentType": "answer",
                "Title": "裸辞半年后的真实日常",
                "AuthorName": "甲",
                "Url": "https://www.zhihu.com/question/1/answer/11",
                "VoteUpCount": 60,
                "CommentCount": 5,
                "ContentText": (
                    "去年十月我决定裸辞那天，把工牌交给前台后站在写字楼门口吹了十分钟风，当时账户里存了三万二千块钱，本来以为终于能彻底脱离加班、安心歇一阵。"
                    "头两周每天睡到自然醒确实痛快，可结果第三周开始就天天凌晨翻看招聘软件投简历，记账本上的房租、水电和社保代缴数字每天都在往下掉。"
                    "到了第二个月连续跑了七八场面试却一再碰壁，好几次都被 HR 追问空窗期为什么这么长，直到第三个月底以前共事过的老朋友拉了我一把介绍了一个外包单子，"
                    "我才算慢慢稳住脚步重新入职。"
                ),
            }
        ]

    def fake_api_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "Code": 0,
                "Data": {
                    "Items": [
                        {
                            "ContentID": "cnt_api_2",
                            "ContentType": "answer",
                            "Title": "离职空窗期四个月记账日记",
                            "AuthorName": "乙",
                            "Url": "https://www.zhihu.com/question/2/answer/22",
                            "VoteUpCount": 90,
                            "CommentCount": 8,
                            "ContentText": (
                                "我离职后最初没有立刻告诉家里人，怕父母跟着干着急，每天早上九点准时拎着电脑去家附近的图书馆坐到晚上闭馆，中午就在楼下便利店买两个饭团对付一顿，假装自己还在正常上班。"
                                "第一个月一共投了四十多份简历，最后只拿到三个初面机会，其中两家聊到薪资预期和空窗期时直接没了下文。后来我干脆咬牙调低预期去了一家只有二十来人的小团队做用户增长，"
                                "结果入职半年后赶上项目起量，年底调薪反而把之前降下去的薪资慢慢追了回来，现在回头看那段空窗期的日子真是又慌又实在。"
                            ),
                        }
                    ]
                },
            },
        )

    monkeypatch.setattr(rt, "search", fake_cli_search)
    monkeypatch.setattr(rt, "_active_cli", lambda: "mock-zhihu-cli")

    settings = EngineSettings(
        enable_zhihu_cli=True,
        zhihu_access_secret="sec_count_test",
        initial_retrieve_count=6,
    )
    local_fb = LocalZhihuSourceRetriever(batch_size=6)
    api_fb = ZhihuOpenApiRetriever(
        settings=settings,
        fallback=local_fb,
        transport=httpx.MockTransport(fake_api_handler),
        batch_size=6,
    )
    retriever = RetrievePipelineRetriever(
        settings=settings,
        api_fallback=api_fb,
        local_fallback=local_fb,
        batch_size=6,
    )
    res = await retriever.retrieve(
        RetrievalContext(
            run_id="r_cnt",
            stage_index=0,
            total_stages=6,
            intent=StoryIntent(
                entry_mode="prompt",
                situation="28岁运营裸辞后的半年",
                tone="冷静写实",
                takeaway="看清代价",
                extra_keywords=["裸辞"],
            ),
        )
    )
    # 1 条 CLI + 1 条 API + 剩余 4 条从本地库补足 = 共 6 条
    assert res.live_cli_count == 1
    assert res.live_api_count == 1
    assert res.live_count == 2
    assert res.local_corpus_count == 4
    assert len(res.posts) == 6
    assert "实时搜索 2 条" in res.breakdown_summary()
    assert "从本地库寻找 4 条" in res.breakdown_summary()


@pytest.mark.asyncio
async def test_nonblocking_confirm_and_choose_with_background_pregeneration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 confirm_opening 与 choose_node 不被下一层正文预生成阻塞，且能复用/取消在途任务。"""
    import asyncio
    import time
    from app.api.v1.narrative_routes import container
    from app.engine.agents.narrator_agent import NarratorAgent

    orig_bridge = NarratorAgent.compose_opening_stage_bridge
    orig_step = NarratorAgent.compose_step_narrative
    step_calls: list[str] = []

    async def slow_bridge(self, *args, **kwargs):
        await asyncio.sleep(0.15)
        return await orig_bridge(self, *args, **kwargs)

    async def slow_step(self, protagonist, snapshot_before, choice_label, slice_capsule, *, is_custom=False):
        step_calls.append(choice_label)
        await asyncio.sleep(0.35)
        return await orig_step(
            self, protagonist, snapshot_before, choice_label, slice_capsule, is_custom=is_custom
        )

    monkeypatch.setattr(NarratorAgent, "compose_opening_stage_bridge", slow_bridge)
    monkeypatch.setattr(NarratorAgent, "compose_step_narrative", slow_step)

    bridge = container.sw_bridge
    intent = bridge.validate_answers_response(
        {
            "topicTags": ["resignation"],
            "random": False,
            "durationTier": "standard",
            "primaryGenre": "realistic_choice",
            "secondaryGenre": None,
            "unlimitedGenre": False,
            "genderPreference": "female",
            "requiredCharacterTags": [],
            "excludedCharacterTags": [],
            "requiredEventTags": [],
            "excludedEventTags": [],
            "q4Skipped": False,
        }
    )["intent"]
    run_dict, _ = await bridge.create_run(intent)
    run_id = run_dict["run_id"]
    op_res = await bridge.search_openings(intent, run_id=run_id)
    candidates = op_res["candidates"]
    bridge.set_opening_candidates(run_id, candidates)

    # 1. confirm_opening 不阻塞在下一层 0.35s 的 3 份正文预生成上
    t0 = time.perf_counter()
    confirmed_run, _ = await bridge.confirm_opening(run_id, candidates[0]["opening_id"])
    confirm_elapsed = time.perf_counter() - t0
    assert confirm_elapsed < 0.32

    # 2. 模拟用户阅读完毕（后台预生成完成），此时选分支几乎 0 延迟
    await container.orchestrator.await_background_expansion(run_id)
    calls_before_choose = len(step_calls)
    curr_id = confirmed_run["current_node_id"]
    first_choice = confirmed_run["branch_tree"]["nodes"][curr_id]["choices"][0]["id"]

    t1 = time.perf_counter()
    next_node, _ = await bridge.choose_node(run_id, curr_id, first_choice)
    choose_elapsed = time.perf_counter() - t1
    assert choose_elapsed < 0.15
    assert len(step_calls) == calls_before_choose  # 命中预生成缓存，未重复调用 compose_step_narrative
    assert len(next_node["choices"]) >= 1

    # 3. 模拟用户在后台尚未写完时立刻再点下一步：只等选中分支的在途任务，不重复生文，并立即返回
    await asyncio.sleep(0.05)
    calls_mid = len(step_calls)
    second_choice = next_node["choices"][0]["id"]
    t2 = time.perf_counter()
    node3, _ = await bridge.choose_node(run_id, next_node["node_id"], second_choice)
    fast_click_elapsed = time.perf_counter() - t2
    # 在途任务已跑了 0.05s，只需等剩余 ~0.30s，且未重复触发 compose_step_narrative
    assert fast_click_elapsed < 0.45
    assert len(step_calls) == calls_mid
    assert node3["narrative_text"]

    await container.orchestrator.await_background_expansion(run_id)


@pytest.mark.asyncio
async def test_depth2_parallel_llm_execution_without_pool_lock_blocking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 pool_lock 不再包裹 LLM 调用，3 个 Depth=2 子节点真正并发推演且不撞片。"""
    import asyncio
    import time
    from app.engine.blackboard.story_blackboard import StoryBlackboard
    from app.engine.protocols import ProtagonistProfile
    from app.engine.schemas.tree_node import LookaheadNode
    from app.engine.tree.lookahead_tree import LookaheadTreeManager
    from app.engine.tree.speculative_runner import SpeculativeRunner

    orig_build = DirectorAgent.build_proposals_from_picked

    async def slow_build(self, snapshot, perception, picked, *, critic_feedback=None):
        await asyncio.sleep(0.22)
        return await orig_build(self, snapshot, perception, picked, critic_feedback=critic_feedback)

    monkeypatch.setattr(DirectorAgent, "build_proposals_from_picked", slow_build)

    retriever = LocalZhihuSourceRetriever(batch_size=12)
    intent = StoryIntent(
        entry_mode="prompt",
        situation="28岁大厂运营想裸辞休息半年再找工作",
        tone="冷静写实",
        takeaway="看清裸辞代价",
        extra_keywords=["裸辞", "空窗期", "找工作"],
    )
    ret = await retriever.retrieve(
        RetrievalContext(run_id="r_par", stage_index=0, total_stages=6, intent=intent)
    )
    heads, bodies = await SlicerAgent().slice_posts_batch(ret.posts)
    pool = SlicePoolManager(head_slices=heads, body_slices=bodies)
    blackboard = StoryBlackboard(
        run_id="r_par",
        intent=intent,
        protagonist=ProtagonistProfile(name="林舟", gender="男", age="28岁", background="互联网运营"),
        slice_pool=pool,
    )
    root = LookaheadNode(
        node_id="root_par",
        snapshot=StorySnapshot(current_phase=0.10, summary_so_far="林舟准备提交辞呈。"),
        status=NodeRolloutStatus.READY,
    )
    tree = LookaheadTreeManager(root)
    runner = SpeculativeRunner()

    t0 = time.perf_counter()
    await runner.expand_to_depth(
        root,
        blackboard,
        tree,
        max_depth=2,
        max_steps=6,
        background_depth2=False,
        background_narratives=True,
    )
    elapsed = time.perf_counter() - t0
    await tree.wait_for_subtree_tasks()

    # 若 Depth=2 3 节点被锁串行会 >= 0.88s (Depth1 0.22s + Depth2 3*0.22s)；并发应明显低于 0.70s
    assert elapsed < 0.70
    assert len(root.children) == 3
    depth2_slices = [gc.bound_slice_id for c in root.children for gc in c.children if gc.bound_slice_id]
    assert len(depth2_slices) >= 3


def test_retrieve_stories_concurrent_queries(monkeypatch: pytest.MonkeyPatch) -> None:
    """验证 retrieve_stories 对多条 query 走线程池并发搜索而非串行累加耗时。"""
    import time
    import retrieve as rt

    def slow_search(query: str, count: int = 6) -> list[dict]:
        time.sleep(0.18)
        return []

    monkeypatch.setattr(rt, "search", slow_search)
    t0 = time.perf_counter()
    rt.retrieve_stories(["q1", "q2", "q3"], count_per_query=4, classify=False)
    elapsed = time.perf_counter() - t0
    assert elapsed < 0.38


@pytest.mark.asyncio
async def test_llm_gateway_disable_thinking_and_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 LLMGateway 默认关闭思考模式防 max_tokens 被占满，且不支持该参数时自动降级并放大预算。"""
    import httpx
    from app.config import EngineSettings

    captured_payloads: list[dict] = []

    class FakeResponse:
        def __init__(self, status_code: int, json_data: dict) -> None:
            self.status_code = status_code
            self._json = json_data
            self.text = json.dumps(json_data, ensure_ascii=False)
            self.request = httpx.Request("POST", "https://mock.llm/v1/chat/completions")

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise httpx.HTTPStatusError("err", request=self.request, response=self)

        def json(self) -> dict:
            return self._json

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, headers=None, json=None):
            captured_payloads.append(dict(json))
            if len(captured_payloads) == 1:
                # 首次请求验证 enable_thinking=False 已带上
                assert json.get("enable_thinking") is False
                return FakeResponse(
                    200,
                    {"choices": [{"message": {"content": '{"approved": true}'}, "finish_reason": "stop"}]},
                )
            if len(captured_payloads) == 2:
                # 模拟某些兼容网关不支持 enable_thinking 返回 400
                return FakeResponse(400, {"error": {"message": "unknown field enable_thinking"}})
            # 降级重试时不再带 enable_thinking，且 max_tokens 自动放大到 >= 2048
            assert "enable_thinking" not in json
            assert json["max_tokens"] >= 2048
            return FakeResponse(
                200,
                {"choices": [{"message": {"content": '{"approved": false}'}, "finish_reason": "stop"}]},
            )

    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)
    monkeypatch.setattr(LLMGateway, "is_live", property(lambda self: True))
    settings = EngineSettings(deepseek_api_key="sk-test-fake", llm_disable_thinking=True)
    gw = LLMGateway(settings)

    res1 = await gw.chat_json("sys", "usr", max_tokens=400)
    assert res1 == {"approved": True}

    res2 = await gw.chat_json("sys", "usr", max_tokens=400)
    assert res2 == {"approved": False}
    assert gw._thinking_param_supported is False


@pytest.mark.asyncio
async def test_ask_user_backend_integration_both_modes() -> None:
    """验证后端与 AskUser 卡片全链路结合：补充背景透传、动态开局前/抉择前卡片、回答写入黑板。"""
    from app.api.v1.narrative_routes import container

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Story Weaver 模式下带 user_preamble 建局
        val_resp = await client.post(
            "/api/v1/story-weaver/intent/validate",
            json={
                "answers": {
                    "topicTags": ["resignation"],
                    "random": False,
                    "durationTier": "quick",
                    "primaryGenre": "realistic_choice",
                    "secondaryGenre": None,
                    "unlimitedGenre": False,
                    "genderPreference": "no_preference",
                    "requiredCharacterTags": [],
                    "excludedCharacterTags": [],
                    "requiredEventTags": [],
                    "excludedEventTags": [],
                    "q4Skipped": True,
                }
            },
        )
        v1_intent = val_resp.json()["intent"]
        cr_resp = await client.post(
            "/api/v1/stories",
            json={"intent": v1_intent, "user_preamble": "手头只有三万块存款，不敢轻易彻底断收入"},
        )
        assert cr_resp.status_code == 201
        run_id = cr_resp.json()["run"]["run_id"]
        assert cr_resp.json()["run"]["user_preamble"] == "手头只有三万块存款，不敢轻易彻底断收入"

        # 2. 开局前向后端请求 AskUser 卡片，包含补充背景提示
        ask_pre = await client.post(
            f"/api/v1/stories/{run_id}/ask-user/questions",
            json={"phase": "pre_opening"},
        )
        assert ask_pre.status_code == 200
        pre_req = ask_pre.json()["request"]
        assert len(pre_req["questions"]) == 2
        assert "三万块存款" in pre_req["questions"][0]["question"]

        # 3. 提交 AskUser 回答（选“强化成长线” + Other 自定义补充）
        ans_pre = await client.post(
            f"/api/v1/stories/{run_id}/ask-user/answer",
            json={
                "phase": "pre_opening",
                "ask_response": {
                    "requestId": pre_req["requestId"],
                    "answers": {
                        pre_req["questions"][0]["question"]: "强化成长线",
                        pre_req["questions"][1]["question"]: "严格保留限定",
                    },
                    "response": "更关注现金流与睡眠质量变化",
                    "dismissed": False,
                },
            },
        )
        assert ans_pre.status_code == 200
        assert "growth" in ans_pre.json()["run"]["intent"]["genre_tags"]

        # 4. 检索开场并确认开局
        op_search = await client.post(
            "/api/v1/story-weaver/openings/search",
            json={"run_id": run_id, "intent": ans_pre.json()["run"]["intent"]},
        )
        candidates = op_search.json()["candidates"]
        await client.put(f"/api/v1/stories/{run_id}/openings", json={"candidates": candidates})
        conf = await client.post(f"/api/v1/stories/{run_id}/openings/{candidates[0]['opening_id']}/confirm")
        curr_node_id = conf.json()["run"]["current_node_id"]
        node_detail = (await client.get(f"/api/v1/stories/{run_id}/nodes/{curr_node_id}")).json()["node"]
        first_choice_id = node_detail["choices"][0]["id"]

        # 5. 抉择前向后端请求动态 AskUser 卡片
        ask_choice = await client.post(
            f"/api/v1/stories/{run_id}/ask-user/questions",
            json={"phase": "pre_choice", "node_id": curr_node_id, "choice_id": first_choice_id},
        )
        assert ask_choice.status_code == 200
        ch_req = ask_choice.json()["request"]
        assert len(ch_req["questions"]) == 1
        assert any(o["label"] == "再想想" for o in ch_req["questions"][0]["options"])

        # 6. 带着 AskUser 回答提交分支选择 -> 验证写入黑板记忆
        choose_resp = await client.post(
            f"/api/v1/stories/{run_id}/nodes/{curr_node_id}/choose",
            json={
                "choice_id": first_choice_id,
                "ask_response": {
                    "requestId": ch_req["requestId"],
                    "answers": {ch_req["questions"][0]["question"]: "先试探对方底线再做最后决定"},
                    "dismissed": False,
                },
            },
        )
        assert choose_resp.status_code == 200
        sess = container.orchestrator.get_runtime_session(run_id)
        assert sess is not None
        assert any("先试探对方底线" in note for note in sess.blackboard.user_ask_notes)
        await container.orchestrator.await_background_expansion(run_id)


@pytest.mark.asyncio
async def test_strict_llm_enforced_no_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """验证默认 strict_llm=True 时严禁静默降级为启发式模板：无密钥或调用失败直接显式报错。"""
    from app.config import EngineSettings
    from app.engine.agents.base_agent import LLMCallError
    from app.engine.agents.narrator_agent import NarratorAgent
    from app.engine.agents.opening_agent import OpeningAgent
    from app.engine.protocols import ProtagonistProfile

    # 1. 默认配置下（strict_llm=True）且无 API Key，严禁静默降级
    monkeypatch.setattr(LLMGateway, "is_live", property(lambda self: False))
    strict_settings = EngineSettings(deepseek_api_key="", ark_api_key="", strict_llm=True)
    strict_gw = LLMGateway(strict_settings)
    assert strict_gw.strict_required is True

    with pytest.raises(LLMCallError, match="未检测到有效"):
        await strict_gw.chat_text("sys", "usr")

    opening_agent = OpeningAgent(strict_gw)
    intent = StoryIntent(entry_mode="prompt", situation="28岁裸辞", tone="冷静写实", takeaway="体验代价")
    with pytest.raises(LLMCallError):
        await opening_agent.generate_opening(intent, SlicePoolManager())

    narrator = NarratorAgent(strict_gw)
    protag = ProtagonistProfile(name="林舟", gender="男", age="28岁", background="运营")
    with pytest.raises(LLMCallError):
        await narrator.compose_step_narrative(protag, StorySnapshot(), "辞职", None)

    # 2. 即使配置了 is_live=True，若 LLM 返回空/非法格式也不得回退到启发式模板
    live_gw = LLMGateway(EngineSettings(deepseek_api_key="sk-fake", strict_llm=True))
    monkeypatch.setattr(LLMGateway, "is_live", property(lambda self: True))

    async def broken_chat_text(*args, **kwargs):
        return "太短"

    monkeypatch.setattr(live_gw, "chat_text", broken_chat_text)
    with pytest.raises(LLMCallError, match="OpeningAgent"):
        await OpeningAgent(live_gw).generate_opening(intent, SlicePoolManager())
    with pytest.raises(LLMCallError, match="NarratorAgent"):
        await NarratorAgent(live_gw).compose_step_narrative(protag, StorySnapshot(), "辞职", None)


def test_narrative_paragraph_normalization() -> None:
    """验证正文分段规范化：单换行升级为空行分段，无换行长文本按句自动切分自然段。"""
    from app.engine.agents.base_agent import normalize_narrative_paragraphs
    from app.engine.agents.narrator_agent import _split_story_and_kanshan
    from app.engine.agents.opening_agent import OpeningAgent

    # 1. 单换行升级为 \n\n
    single_nl = "第一段在地铁站门口。\n第二段进了写字楼电梯。\n第三段收到老板的微信。"
    assert normalize_narrative_paragraphs(single_nl) == (
        "第一段在地铁站门口。\n\n第二段进了写字楼电梯。\n\n第三段收到老板的微信。"
    )

    # 2. 完全无换行的 300+ 字整块文本自动切分为多自然段
    wall = (
        "周五晚上九点半，林舟坐在空了一半的工位前盯着表格里的数字，电脑右下角一直弹出产品群里的催促消息，让他先把下周版本的排期再往前提两天。"
        "他伸手摸了摸兜里只剩三百多块的零钱，又低头算了一遍下周二到期的房租两千八和高铁回程车票，桌上的冰美式早就化得只剩半杯水。"
        "十点刚过，坐在斜对面的老周收拾书包路过他桌旁，顺手拍了拍他的肩膀低声说，真扛不住就先别硬顶，下个月部门预算大概率还要缩。"
        "林舟看着老周走出玻璃门，自己却还停在原地，把那封写了三次的调岗申请在草稿箱里又点开了一次，明天早会前必须给个准信。"
    )
    normalized = normalize_narrative_paragraphs(wall)
    paras = [p for p in normalized.split("\n\n") if p.strip()]
    assert len(paras) >= 2
    assert "".join(paras) == wall

    # 3. OpeningAgent / NarratorAgent 解析输出时自动保留分段
    raw_opening = "===TITLE===\n深夜工位的选择\n===KANSHAN===\n先看清账再抬脚。\n===STORY===\n" + wall
    _, _, open_story = OpeningAgent._parse_delimited_opening(
        raw_opening,
        StoryIntent(entry_mode="prompt", situation="职场加班", tone="冷静写实", takeaway="看清选择"),
    )
    assert "\n\n" in open_story

    step_story, step_ks = _split_story_and_kanshan(f"{wall}\n---KANSHAN---\n每一步都在算数。", "默认旁白")
    assert "\n\n" in step_story
    assert step_ks == "每一步都在算数。"







