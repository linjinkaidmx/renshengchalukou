# -*- coding: utf-8 -*-
"""v2 StoryRunStore SQLite 持久化测试。"""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.modules.story.service import MainAgent
from app.modules.story.models import Intent, StoryRun, utc_now
from app.modules.story.agents.schemas import OpeningCandidate, RawPostItem, StoryBlueprint
from app.modules.story.repository import StoryRunStore


def test_story_run_store_persists_across_instances(tmp_path):
    db_path = tmp_path / "story_runs.db"
    store1 = StoryRunStore(db_path)

    run = StoryRun(
        run_id="run_persist_001",
        entry_mode="guided",
        intent=Intent(world="realistic", theme="裸辞转行", tone="克制"),
    )
    store1.save(run)
    assert len(store1) == 1
    assert "run_persist_001" in store1

    # 模拟服务重启：使用新实例且无进程内热缓存
    store2 = StoryRunStore(db_path)
    restored = store2.get("run_persist_001")
    assert restored is not None
    assert restored.run_id == "run_persist_001"
    assert restored.intent is not None
    assert restored.intent.theme == "裸辞转行"
    assert store2["run_persist_001"].run_id == "run_persist_001"


def test_story_run_store_updates_lists_and_deletes(tmp_path):
    db_path = tmp_path / "story_runs.db"
    store = StoryRunStore(db_path)

    t0 = utc_now()
    r1 = StoryRun(run_id="run_a", created_at=t0, updated_at=t0)
    r2 = StoryRun(run_id="run_b", created_at=t0, updated_at=t0 + timedelta(seconds=10))
    store.save(r1)
    store.save(r2)

    listed = store.list_runs()
    assert [r.run_id for r in listed] == ["run_b", "run_a"]

    # 更新 r1 为最新时间并修改状态
    r1.status = "running"
    r1.updated_at = t0 + timedelta(seconds=30)
    store.save(r1)

    fresh_store = StoryRunStore(db_path)
    reloaded = fresh_store.list_runs()
    assert [r.run_id for r in reloaded] == ["run_a", "run_b"]
    assert reloaded[0].status == "running"

    assert fresh_store.delete("run_b") is True
    assert fresh_store.get("run_b") is None
    assert fresh_store.count() == 1

    fresh_store.clear()
    assert fresh_store.count() == 0


def test_story_run_store_version_guard_and_pin_protected_lru(tmp_path):
    db_path = tmp_path / "version_lru.db"
    pinned_ids = {"run_pinned"}
    store = StoryRunStore(
        db_path,
        max_cache_size=2,
        is_pinned=lambda rid: rid in pinned_ids,
    )

    r_pinned = StoryRun(run_id="run_pinned", title="Pinned")
    r_old = StoryRun(run_id="run_old", title="Old")
    r_new = StoryRun(run_id="run_new", title="New")
    store.save(r_pinned)
    store.save(r_old)
    store.save(r_new)

    # max_cache_size=2 时应淘汰未 pin 的 run_old，保留被 pin 的 run_pinned
    assert "run_pinned" in store._cache
    assert "run_new" in store._cache
    assert "run_old" not in store._cache

    # 构造旧版本快照尝试覆盖已更新的 run_pinned -> 必须被版本号护栏拒绝
    stale_snapshot = r_pinned.model_copy(deep=True)
    r_pinned.title = "Updated Title"
    store.save(r_pinned)
    assert r_pinned.version == 2

    stale_snapshot.title = "Stale Overwrite"
    returned = store.save(stale_snapshot)
    assert returned.title == "Updated Title"

    reloaded = StoryRunStore(db_path).get("run_pinned")
    assert reloaded is not None
    assert reloaded.title == "Updated Title"
    assert reloaded.version == 2


@pytest.mark.asyncio
async def test_restart_continuity_across_openings_prefetch_and_public_dump(tmp_path, monkeypatch):
    monkeypatch.setenv("STRICT_LLM", "false")
    monkeypatch.setenv("ENABLE_ZHIHU_CLI", "false")
    monkeypatch.setenv("ENABLE_WEB_FALLBACK", "false")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "")
    monkeypatch.setenv("ARK_API_KEY", "")

    db_path = tmp_path / "restart_v2.db"
    store1 = StoryRunStore(db_path)
    agent1 = MainAgent(enable_prefetch=True, on_run_mutated=store1.save_async)
    store1.set_pin_checker(agent1.has_active_prefetch)

    intent = Intent(
        theme="28岁大厂运营想裸辞休息半年",
        tone="冷静写实",
        keywords=["裸辞", "空窗期"],
        duration_estimate="5分钟",
    )
    run = agent1.create_run(intent)
    candidates = await agent1.prepare_openings(run)
    await store1.save_async(run)
    assert run.blueprint is not None
    assert len(run.blueprint.candidate_posts) >= 1

    # 对外裁剪视图不得包含内部暂存原帖字典
    pub = run.public_dump()
    assert "candidate_posts" not in pub["blueprint"]
    assert "pending_branch_posts" not in pub["blueprint"]

    # 模拟服务重启 1：新建 store 与 MainAgent，从 SQLite 恢复后确认定基文应仍拿到完整原帖
    store2 = StoryRunStore(db_path)
    agent2 = MainAgent(enable_prefetch=True, on_run_mutated=store2.save_async)
    restored = store2.get(run.run_id)
    assert restored is not None
    expected_full_text = restored.blueprint.candidate_posts[candidates[0].source_post_id].content_text

    root = await agent2.confirm_opening(restored, candidates[0].opening_id)
    assert restored.blueprint is not None
    assert restored.blueprint.base_post is not None
    assert restored.blueprint.base_post.content_text == expected_full_text
    assert restored.blueprint.candidate_posts == {}
    assert root.node_id in restored.entered_node_ids

    # 等待 N=1 后台预生成落盘到 SQLite
    await agent2.await_prefetch(restored.run_id, root.node_id)
    await agent2.cancel_prefetch(restored.run_id)

    # 模拟服务重启 2：从全新 store 读取应已包含预生成子节点
    store3 = StoryRunStore(db_path)
    agent3 = MainAgent(enable_prefetch=False, on_run_mutated=store3.save_async)
    restarted = store3.get(run.run_id)
    assert restarted is not None
    assert len(restarted.tree.children.get(root.node_id, [])) == 3

    chosen = await agent3.choose(restarted, root.node_id, root.choices[0].choice_id)
    assert chosen.prefetched is True
    assert chosen.node_id in restarted.entered_node_ids

    # 回退再选另一条分支，验证重启后 other_explored_count 依靠 entered_node_ids 持久化不丢失
    await agent3.rewind(restarted, root.node_id)
    await agent3.choose(restarted, root.node_id, root.choices[1].choice_id)
    store4 = StoryRunStore(db_path)
    agent4 = MainAgent(enable_prefetch=False)
    restarted_after_rewind = store4.get(run.run_id)
    assert restarted_after_rewind is not None
    hist = agent4.path_history(restarted_after_rewind)
    assert hist[0]["other_explored_count"] >= 1


@pytest.mark.asyncio
async def test_api_v2_responses_exclude_internal_post_caches(monkeypatch):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from app.modules import api_v2_router

    monkeypatch.setenv("STRICT_LLM", "false")
    monkeypatch.setenv("ENABLE_ZHIHU_CLI", "false")
    monkeypatch.setenv("ENABLE_WEB_FALLBACK", "false")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "")
    monkeypatch.setenv("ARK_API_KEY", "")

    app = FastAPI()
    app.include_router(api_v2_router)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        create_resp = await client.post(
            "/api/v2/stories",
            json={"intent": {"situation": "想裸辞转行", "duration_estimate": "5分钟"}},
        )
        run_id = create_resp.json()["run"]["run_id"]
        await client.post(f"/api/v2/stories/{run_id}/openings")

        detail = (await client.get(f"/api/v2/stories/{run_id}")).json()["run"]
        bp = (await client.get(f"/api/v2/stories/{run_id}/blueprint")).json()["blueprint"]
        listed = (await client.get("/api/v2/stories")).json()["runs"]
        assert "candidate_posts" not in detail["blueprint"]
        assert "pending_branch_posts" not in detail["blueprint"]
        assert "candidate_posts" not in bp
        assert "pending_branch_posts" not in bp
        assert all("candidate_posts" not in (r.get("blueprint") or {}) for r in listed)


def test_list_owned_runs_handles_large_payloads(tmp_path):
    db_path = tmp_path / "large_runs.db"
    store = StoryRunStore(db_path)
    t0 = utc_now()
    big_text = "夜雨落在街角。" * 20000
    for i in range(6):
        r = StoryRun(
            run_id=f"run_big_{i}",
            anon_token="tok-1",
            ending_text=big_text,
            created_at=t0,
            updated_at=t0 + timedelta(seconds=i),
            last_played_at=t0 + timedelta(seconds=10 - i),
        )
        store.save(r)

    fresh = StoryRunStore(db_path)
    owned = fresh.list_owned_runs(anon_token="tok-1", limit=100)
    assert [r.run_id for r in owned] == [f"run_big_{i}" for i in range(6)]


@pytest.mark.asyncio
async def test_list_stories_returns_lightweight_archive_dump(tmp_path, monkeypatch):
    import json
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from app.modules import api_v2_router
    from app.common import deps
    from app.modules.story.models import (
        Beat,
        SceneSpec,
        SpeechSegment,
        StoryNode,
        StoryTree,
        VisualAsset,
        VisualPlan,
    )

    monkeypatch.setenv("STRICT_LLM", "false")
    monkeypatch.setenv("ENABLE_ZHIHU_CLI", "false")
    monkeypatch.setenv("ENABLE_WEB_FALLBACK", "false")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "")
    monkeypatch.setenv("ARK_API_KEY", "")
    monkeypatch.setattr(deps, "_RUNS", StoryRunStore(tmp_path / "runs.db"))
    app = FastAPI()
    app.include_router(api_v2_router)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        create_resp = await client.post(
            "/api/v2/stories",
            json={"intent": {"situation": "深夜归途", "genre": "realistic", "duration_estimate": "5分钟"}},
        )
        run_id = create_resp.json()["run"]["run_id"]
        run = deps._RUNS.get(run_id)
        assert run is not None

        big_text = "街灯下影子拉得很长。" * 400
        beats = [
            Beat(scene_id="street_night", page_index=0, mode="narration", text=big_text)
            for _ in range(40)
        ]
        segs = [SpeechSegment(segment_id=f"seg_{i}", page_index=0, text="别回头。") for i in range(10)]
        root_node = StoryNode(
            node_id="n_root",
            run_id=run_id,
            depth=0,
            genre="realistic",
            narrative=big_text,
            pages=[big_text],
            speech_segments=segs,
            visual_plan=VisualPlan(scenes=[SceneSpec(scene_id="street_night", anchor_id="street_night")], beats=beats),
            visual=VisualAsset(background={"url": "/assets/bg_root.webp", "status": "ready"}, status="ready"),
        )
        mid_node = StoryNode(
            node_id="n_mid",
            run_id=run_id,
            parent_id="n_root",
            depth=1,
            genre="realistic",
            narrative=big_text,
            pages=[big_text],
            speech_segments=segs,
            visual_plan=VisualPlan(beats=beats),
            visual=VisualAsset(background={"url": "/assets/bg_mid.webp", "status": "ready"}, status="ready"),
        )
        cur_node = StoryNode(
            node_id="n_cur",
            run_id=run_id,
            parent_id="n_mid",
            depth=2,
            genre="realistic",
            is_ending=True,
            narrative=big_text,
            pages=[big_text],
            speech_segments=segs,
            visual_plan=VisualPlan(beats=beats),
            visual=VisualAsset(background={"url": "/assets/bg_cur.webp", "status": "ready"}, status="ready"),
        )
        run.status = "completed"
        run.title = "深夜归途"
        run.ending_text = big_text
        run.sources = [{"source_id": "s1", "title": "参考帖", "content_text": big_text}]
        run.tree = StoryTree(
            run_id=run_id,
            root_id="n_root",
            current_node_id="n_cur",
            nodes={"n_root": root_node, "n_mid": mid_node, "n_cur": cur_node},
        )
        deps._RUNS.save(run)

        expected_public = run.public_dump()
        full_bytes = len(json.dumps(expected_public, ensure_ascii=False).encode("utf-8"))
        resp = await client.get("/api/v2/stories")
        assert resp.status_code == 200
        listed = resp.json()["runs"]
        assert len(listed) == 1
        item = listed[0]
        slim_bytes = len(json.dumps(item, ensure_ascii=False).encode("utf-8"))

        assert item["run_id"] == run_id
        assert item["title"] == expected_public["title"]
        assert item["story_type"] == expected_public["story_type"]
        assert item["opening_preview"] == expected_public["opening_preview"]
        assert item["current_stage"] == 2
        assert item["total_stages"] >= 0
        assert item["last_played_at"]
        assert item["tree"]["root_id"] == "n_root"
        assert item["tree"]["current_node_id"] == "n_cur"
        assert set(item["tree"]["nodes"].keys()) == {"n_root", "n_cur"}
        assert item["tree"]["nodes"]["n_root"]["visual"]["background"]["url"] == "/assets/bg_root.webp"
        assert item["tree"]["nodes"]["n_cur"]["visual"]["background"]["url"] == "/assets/bg_cur.webp"
        assert len(item["ending_text"]) <= 300

        for heavy_key in ("ledger", "sources", "blueprint", "visual_bible", "scene_registry"):
            assert heavy_key not in item
        for node_stub in item["tree"]["nodes"].values():
            for heavy_node_key in ("narrative", "pages", "speech_segments", "visual_plan"):
                assert heavy_node_key not in node_stub

        assert slim_bytes < 5000
        assert slim_bytes * 20 < full_bytes


def test_visual_plan_fallback_deduplicates_beats_per_page():
    from app.modules.story.agents.visual import VisualPlanAgent
    from app.modules.story.models import IdentityAnchor, Ledger, SpeechSegment

    agent = VisualPlanAgent.__new__(VisualPlanAgent)
    pages = [
        "---SCENE:书坊_夜_雨---\n第一页正文，共有不少台词。",
        "---SCENE:书坊_晨_晴---\n第二页正文，同样有多句对话。",
    ]
    # 故意构造：第 0 页 5 条、第 1 页 4 条，且混入一条无法对齐原文的 segment 触发 all_text_kept=False 降级
    segs = [
        SpeechSegment(segment_id="s0", page_index=0, text="不存在于原文中的改写台词"),
        SpeechSegment(segment_id="s1", page_index=0, text="第一页正文"),
        SpeechSegment(segment_id="s2", page_index=0, text="共有不少台词"),
        SpeechSegment(segment_id="s3", page_index=0, text="第一页正文"),
        SpeechSegment(segment_id="s4", page_index=0, text="共有不少台词"),
        SpeechSegment(segment_id="s5", page_index=1, text="第二页正文"),
        SpeechSegment(segment_id="s6", page_index=1, text="同样有多句对话"),
        SpeechSegment(segment_id="s7", page_index=1, text="第二页正文"),
        SpeechSegment(segment_id="s8", page_index=1, text="同样有多句对话"),
    ]
    plan = agent.build_plan(
        node_id="n1",
        pages=pages,
        speech_segments=segs,
        bible=None,
        scene_registry={},
        ledger=Ledger(anchor=IdentityAnchor(protagonist_name="林晚", gender="女", age="22", world="realistic")),
        path_id="root",
    )
    assert len(plan.beats) == 2
    assert [b.page_index for b in plan.beats] == [0, 1]
    assert plan.beats[0].text == "第一页正文，共有不少台词。"
    assert plan.beats[1].text == "第二页正文，同样有多句对话。"
