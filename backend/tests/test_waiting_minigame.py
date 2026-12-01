"""等待第一幕生成期间小游戏功能回归测试：
1. 目录、随机开局（含去重）、裁判判定、历史成绩与会话过期处理；
2. 等待小游戏与故事分支、因果账本、当前节点彻底隔离；
3. 第一幕 _OPEN_JOBS 后台生成期间同时玩多局试玩小游戏，绝不取消/重复启动生成任务，SSE 持续推进至 done。
"""
from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.common import deps as core_api
from app.modules import api_v2_router
from app.modules.story.service import MainAgent
from app.modules.minigame.registry import MINIGAME_PRESETS
from app.modules.story.models import Choice, Intent, StoryNode, utc_now
from app.modules.story.repository import StoryRunStore


@pytest.fixture
def waiting_app(monkeypatch, tmp_path):
    store = StoryRunStore(tmp_path / "waiting_mg.db")
    agent = MainAgent(enable_prefetch=False, on_run_mutated=store.save_async)
    monkeypatch.setattr(core_api, "_RUNS", store)
    monkeypatch.setattr(core_api, "_AGENT", agent)
    monkeypatch.setattr(core_api, "_OPEN_JOBS", {})
    monkeypatch.setattr(core_api, "_PREVIEW_SESSIONS", {})
    monkeypatch.setenv("FAST_OPEN", "true")
    monkeypatch.setenv("STRICT_LLM", "false")
    store.set_pin_checker(agent.has_active_prefetch)
    app = FastAPI()
    app.include_router(api_v2_router)
    return app, store, agent


@pytest.mark.asyncio
async def test_preview_catalog_random_start_and_score_recording(waiting_app):
    app, _store, _agent = waiting_app
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. 正式目录包含 8 款现役游戏
        cat_resp = await client.get("/api/v2/minigames/catalog")
        assert cat_resp.status_code == 200
        games = cat_resp.json()["games"]
        active_types = {p["type"] for p in MINIGAME_PRESETS}
        assert len(games) == 8
        assert {g["type"] for g in games} == active_types

        # 2. 空 game_type 依然返回 400
        bad_resp = await client.post("/api/v2/minigames/preview/start", json={"game_type": ""})
        assert bad_resp.status_code == 400

        # 3. 随机开局支持 exclude_types，确保命中唯一剩余款
        excluded = [p["type"] for p in MINIGAME_PRESETS[:-1]]
        expected_last = MINIGAME_PRESETS[-1]["type"]
        rand_resp = await client.post(
            "/api/v2/minigames/preview/start",
            json={"game_type": "random", "exclude_types": excluded},
        )
        assert rand_resp.status_code == 200, rand_resp.text
        session = rand_resp.json()["session"]
        assert session["game_type"] == expected_last
        assert session["run_id"] == "preview"
        assert session["node_id"] == "preview"
        assert "expected_answer" not in session

        # 4. 启动 gold_grapple 并用合法答案通关，验证返回 score 且写入个人小游戏记录
        g_start = await client.post(
            "/api/v2/minigames/preview/start",
            json={"game_type": "gold_grapple"},
        )
        assert g_start.status_code == 200
        g_sess = g_start.json()["session"]
        positive_ids = [
            item["id"]
            for item in g_sess["challenge_payload"]["items"]
            if item["value"] > 0
        ]
        expected_score = sum(
            item["value"]
            for item in g_sess["challenge_payload"]["items"]
            if item["value"] > 0
        )

        # 伪造 passed 字段必须被拒
        forged = await client.post(
            f"/api/v2/minigames/preview/{g_sess['session_id']}/submit",
            json={"answer": {"passed": True}},
        )
        assert forged.status_code == 400

        settled = await client.post(
            f"/api/v2/minigames/preview/{g_sess['session_id']}/submit",
            json={"answer": {"caught_ids": positive_ids, "elapsed_ms": 12000}},
        )
        assert settled.status_code == 200, settled.text
        settled_data = settled.json()
        assert settled_data["session"]["status"] == "committed"
        assert settled_data["session"]["result"] == "passed"
        assert settled_data["score"] == expected_score

        records_resp = await client.get("/api/v2/minigames/records")
        assert records_resp.status_code == 200
        records_by_type = {row["game_type"]: row for row in records_resp.json()["records"]}
        assert records_by_type["gold_grapple"]["play_count"] == 1
        assert records_by_type["gold_grapple"]["pass_count"] == 1
        assert records_by_type["gold_grapple"]["best_score"] == expected_score

        # 5. 会话过期应返回 409 MINIGAME_SESSION_EXPIRED
        exp_start = await client.post(
            "/api/v2/minigames/preview/start",
            json={"game_type": "clue_lock"},
        )
        exp_sid = exp_start.json()["session"]["session_id"]
        core_api._PREVIEW_SESSIONS[exp_sid].expires_at = utc_now() - timedelta(seconds=1)
        exp_submit = await client.post(
            f"/api/v2/minigames/preview/{exp_sid}/submit",
            json={"answer": {"code": "000"}},
        )
        assert exp_submit.status_code == 409
        assert "MINIGAME_SESSION_EXPIRED" in exp_submit.json()["detail"]


@pytest.mark.asyncio
async def test_waiting_minigame_does_not_interrupt_opening_job_or_mutate_story(
    waiting_app, monkeypatch
):
    app, store, agent = waiting_app
    release_story = asyncio.Event()
    progress_emitted = asyncio.Event()
    open_calls = 0

    async def slow_quick_open(saved_run):
        nonlocal open_calls
        open_calls += 1
        yield {"event": "progress", "data": {"stage": "searching", "progress": 25, "message": "正在检索真实经历…"}}
        yield {"event": "delta", "data": {"text": "雨夜路灯亮起。"}}
        progress_emitted.set()
        await release_story.wait()
        root = StoryNode(
            node_id="root-1",
            run_id=saved_run.run_id,
            depth=0,
            path_id="root",
            narrative="雨夜路灯亮起，你站在十字路口。",
            pages=["雨夜路灯亮起，你站在十字路口。"],
            choices=[
                Choice(choice_id="c1", label="左转去旧书店"),
                Choice(choice_id="c2", label="右转回出租屋"),
            ],
        )
        saved_run.tree.add(root)
        saved_run.tree.root_id = saved_run.tree.current_node_id = root.node_id
        saved_run.entered_node_ids = [root.node_id]
        saved_run.status = "running"
        await agent._persist_run(saved_run)
        yield {
            "event": "done",
            "data": {
                "run": saved_run.public_dump(),
                "node": agent.node_view(saved_run, root.node_id),
                "choices": agent.node_view(saved_run, root.node_id)["choices"],
            },
        }

    monkeypatch.setattr(agent, "quick_open_stream", slow_quick_open)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        create_resp = await client.post(
            "/api/v2/stories",
            json={"intent": {"situation": "毕业后转行", "duration_estimate": "5分钟"}},
        )
        assert create_resp.status_code == 200
        run_id = create_resp.json()["run"]["run_id"]
        initial_run = store.get(run_id)
        initial_ledger_dump = initial_run.ledger.model_dump(mode="json")

        # 后台启动第一幕 SSE 流任务（持续保持连接直到 release_story 放行）
        async def consume_sse() -> str:
            chunks: list[str] = []
            async with client.stream("POST", f"/api/v2/stories/{run_id}/quick-open/stream") as resp:
                assert resp.status_code == 200
                async for text in resp.aiter_text():
                    chunks.append(text)
            return "".join(chunks)

        sse_task = asyncio.create_task(consume_sse())
        await asyncio.wait_for(progress_emitted.wait(), timeout=5.0)
        assert run_id in core_api._OPEN_JOBS
        job_task_before = core_api._OPEN_JOBS[run_id][0]
        assert not job_task_before.done()

        # 生成进行期间：玩家进入小游戏（随机开局 + 指定开局）并完成结算
        play1 = await client.post("/api/v2/minigames/preview/start", json={"game_type": "clue_lock"})
        assert play1.status_code == 200
        sid1 = play1.json()["session"]["session_id"]
        expected_code = core_api._PREVIEW_SESSIONS[sid1].expected_answer["code"]
        sub1 = await client.post(
            f"/api/v2/minigames/preview/{sid1}/submit",
            json={"answer": {"code": expected_code}},
        )
        assert sub1.status_code == 200
        assert sub1.json()["session"]["result"] == "passed"

        play2 = await client.post(
            "/api/v2/minigames/preview/start",
            json={"game_type": "random", "exclude_types": ["clue_lock"]},
        )
        assert play2.status_code == 200
        assert play2.json()["session"]["game_type"] != "clue_lock"

        # 验证后台生成任务完全不受影响，故事树 / 账本 / pending_choice / minigame_sessions 零污染
        assert core_api._OPEN_JOBS[run_id][0] is job_task_before
        assert not job_task_before.done()
        mid_run = store.get(run_id)
        assert mid_run.minigame_sessions == {}
        assert mid_run.pending_choice is None
        assert mid_run.tree.nodes == {}
        assert mid_run.ledger.model_dump(mode="json") == initial_ledger_dump

        # 放行第一幕完成，原 SSE 流完整收到 done
        release_story.set()
        sse_output = await asyncio.wait_for(sse_task, timeout=5.0)
        assert "event: progress" in sse_output
        assert "event: delta" in sse_output
        assert "event: done" in sse_output
        assert "root-1" in sse_output

        # 再次重连只重放已落库的首幕，绝不重复启动第二次生成
        reconnect = await client.post(f"/api/v2/stories/{run_id}/quick-open/stream")
        assert reconnect.status_code == 200
        assert "event: done" in reconnect.text
        assert open_calls == 1

        final_run = store.get(run_id)
        assert set(final_run.tree.nodes) == {"root-1"}
        assert final_run.minigame_sessions == {}
        assert final_run.ledger.model_dump(mode="json") == initial_ledger_dump

        # 确认等待期间玩的小游戏记录已正常入库
        rec = await client.get("/api/v2/minigames/records")
        assert rec.status_code == 200
        rec_map = {r["game_type"]: r for r in rec.json()["records"]}
        assert rec_map["clue_lock"]["play_count"] == 1
        assert rec_map["clue_lock"]["pass_count"] == 1
