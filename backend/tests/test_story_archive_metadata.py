"""Archive titles and metadata without regenerating saved stories."""
from datetime import timedelta
import json
import sqlite3

import pytest

from app.common import deps as api
from app.modules.story.router import mark_story_played
from app.modules.story.schemas import opening_title
from app.modules.auth.service import Actor
from app.modules.story.service import MainAgent
from app.modules.story.models import Intent, StoryNode, utc_now
from app.modules.story.agents.compose import StoryComposeAgent
from app.modules.story.repository import StoryRunStore


THEME = Intent(theme="解谜烧脑", genre="suspense")
STORIES = [
    ("消失的第十三号房间", "凌晨三点你发现走廊尽头的第十三号房间凭空消失。门口遗留着一把刻有名字的钥匙，你决定查清它的来历。"),
    ("午夜图书馆的失踪者", "午夜图书馆里一份借阅记录突然消失。你在落满灰尘的书架后面看到一张陌生人的照片和一串数字。"),
    ("无人列车的最后一站", "无人列车驶进了一座没有站名的车站。你发现车窗倒影里有一位从未上车的乘客，手里拿着你的车票。"),
]


def add_root(run, narrative):
    root = StoryNode(node_id="root", run_id=run.run_id, depth=0, narrative=narrative)
    run.tree.add(root)
    run.tree.root_id = run.tree.current_node_id = root.node_id
    run.entered_node_ids = [root.node_id]
    run.status = "running"
    return root


@pytest.mark.asyncio
async def test_opening_title_in_same_stream_and_persisted(monkeypatch, tmp_path):
    from app.modules.story import service as ma
    from app.modules.retrieval.service import assemble_opening_package

    class Model:
        is_live = True
        strict_required = False
        calls = 0
        async def stream_text(self, system, user, **kwargs):
            self.calls += 1
            assert "<<<TITLE>>>" in system
            title, prose = STORIES[self.calls - 1]
            yield prose
            yield "\n<<<CHOICES>>>\n调查现场｜寻找线索\n离开现场｜暂避危险\n<<<FORESHADOW>>>\n"
            yield "<<<TITLE>>>\n" + title

    llm = Model()
    store = StoryRunStore(tmp_path / "archive.db")
    agent = MainAgent(enable_prefetch=False, on_run_mutated=store.save_async)
    agent.compose_agent = StoryComposeAgent(llm)
    # Bypass the search only; exercise the real opening writer and root commit.
    async def search(*args, **kwargs):
        return [], [], {}
    monkeypatch.setattr(ma, "search_initial_top3_posts", search)
    now = utc_now()
    for i, (title, prose) in enumerate(STORIES):
        run = agent.create_run(THEME, anon_token="owner")
        run.opening_search = assemble_opening_package([], [], {}, digest=None)
        store.save(run)
        events = [ev async for ev in agent.quick_open_stream(run)]
        assert events[-1]["event"] == "done"
        assert run.title == title
        assert "<<<TITLE>>>" not in run.tree.nodes[run.tree.root_id].narrative
        assert events[-1]["data"]["run"]["title"] == title
        run.last_played_at = now + timedelta(minutes=i)
        run.updated_at = now + timedelta(minutes=10-i)
        store.save(run)
    assert llm.calls == 3
    fresh = StoryRunStore(store.db_path)
    runs = fresh.list_owned_runs(anon_token="owner")
    assert [r.title for r in runs] == [v[0] for v in reversed(STORIES)]
    for r in runs:
        data = r.public_dump()
        assert data["opening_preview"] and len(data["opening_preview"]) <= 60
        assert data["current_stage"] == 0
        assert data["total_stages"] == r.budget.target_nodes
        assert data["created_at"] and data["last_played_at"]
        assert data["story_type"] == "悬疑·推理"


def test_legacy_backfill_and_pending(tmp_path):
    store = StoryRunStore(tmp_path / "legacy.db")
    agent = MainAgent(enable_prefetch=False)
    pending = agent.create_run(THEME, anon_token="owner")
    pending.opening_draft = {"pages": ["这段尚未正式提交"]}
    store.save(pending)
    assert pending.public_dump()["title"].endswith("待生成")
    assert pending.public_dump()["opening_preview"] is None

    old = agent.create_run(THEME, anon_token="owner")
    add_root(old, STORIES[0][1])
    old.title = "已存在的具体标题"
    store.save(old)
    old_json = old.model_dump(mode="json")
    old_json["title"] = THEME.theme
    with sqlite3.connect(store.db_path) as conn:
        conn.execute("UPDATE story_runs SET payload_json=? WHERE run_id=?",
                     (json.dumps(old_json, ensure_ascii=False), old.run_id))
    fresh = StoryRunStore(store.db_path)
    restored = next(r for r in fresh.list_owned_runs(anon_token="owner") if r.run_id == old.run_id)
    assert restored.title != THEME.theme
    assert restored.title in STORIES[0][1]
    assert restored.tree == old.tree
    assert restored.updated_at == old.updated_at
    assert restored.version == old.version
    with sqlite3.connect(store.db_path) as conn:
        persisted = json.loads(conn.execute("SELECT payload_json FROM story_runs WHERE run_id=?", (old.run_id,)).fetchone()[0])
    assert persisted["title"] == restored.title
    assert StoryRunStore(store.db_path).get(old.run_id).title == restored.title

    restored.tree.add(StoryNode(node_id="prefetch", run_id=old.run_id, parent_id="root", depth=7, narrative="不能显示在简介里的后续内容"))
    assert restored.public_dump()["current_stage"] == 0
    assert "后续内容" not in restored.public_dump()["opening_preview"]
    restored.tree.current_node_id = "prefetch"
    assert restored.public_dump()["current_stage"] == min(7, restored.budget.target_nodes)
    fresh.save(restored)
    assert StoryRunStore(store.db_path).get(old.run_id).title == persisted["title"]
    assert opening_title("", STORIES[1][1], THEME) in STORIES[1][1]


@pytest.mark.asyncio
async def test_archive_reentry_updates_time_not_progress(monkeypatch, tmp_path):
    store = StoryRunStore(tmp_path / "touch.db")
    agent = MainAgent(enable_prefetch=False, on_run_mutated=store.save_async)
    monkeypatch.setattr(api, "_RUNS", store)
    monkeypatch.setattr(api, "_AGENT", agent)
    run = agent.create_run(THEME, anon_token="owner")
    root = add_root(run, STORIES[0][1])
    run.title = STORIES[0][0]
    run.last_played_at = utc_now() - timedelta(days=1)
    store.save(run)
    old_time = run.last_played_at
    await mark_story_played(run.run_id, Actor(anon_token="owner"))
    restored = StoryRunStore(store.db_path).get(run.run_id)
    assert restored.last_played_at > old_time
    assert restored.tree.current_node_id == root.node_id
    assert restored.title == STORIES[0][0]
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as exc:
        await mark_story_played(run.run_id, Actor(anon_token="other"))
    assert exc.value.status_code == 403


def test_clean_opening_strips_scene_marks():
    """场景标记是给配图 Agent 的机器标记，档案摘要/标题兜底里绝不能露出（2026-11-29 线上实测漏出）。"""
    from app.modules.story.schemas import clean_opening, opening_title

    narrative = "---SCENE:藏经阁后山·卯时·浓雾---\n脚步声到了石阶中段，忽然停住。你把那枚玉简攥进掌心。"
    clean = clean_opening(narrative)
    assert "---SCENE:" not in clean
    assert "藏经阁后山" not in clean
    assert clean.startswith("脚步声到了石阶中段")

    # 行内形态（模型没单独起行时）也要剥
    inline = "脚步声到了石阶中段，忽然停住。---SCENE:老屋·深夜·雨---你推开门。"
    assert "---SCENE:" not in clean_opening(inline)

    # 标题兜底截句同样不能把场景标记带进来
    title = opening_title("", narrative, THEME)
    assert "---SCENE:" not in title
    assert "藏经阁后山" not in title


def test_compose_prompt_title_guidelines_present():
    """取题 prompt 必须带美学要求与示例气质，防流水账式标题（2026-11-29 用户反馈名字不好听）。"""
    import inspect

    from app.modules.story.agents.compose import StoryComposeAgent
    src = inspect.getsource(StoryComposeAgent)
    assert "像一个短篇小说的名字" in src
    assert "严禁用题材名或类型词" in src
    assert "严禁照抄示例" in src
