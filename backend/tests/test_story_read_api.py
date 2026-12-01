import asyncio

import pytest

from app.common import deps as api
from app.modules.auth.service import Actor
from app.modules.story.router import delete_story, get_node, get_story
from app.modules.story.service import MainAgent
from app.modules.story.models import Intent, StoryNode
from app.modules.story.repository import StoryRunStore


def _saved_ending(store: StoryRunStore, agent: MainAgent):
    run = agent.create_run(Intent(theme="人生选择"), anon_token="reader")
    node = StoryNode(
        node_id="node-ending",
        run_id=run.run_id,
        path_id="root/ending",
        narrative="故事已经完整结束。",
        pages=["故事已经完整结束。"],
        is_ending=True,
    )
    run.tree.root_id = node.node_id
    run.tree.current_node_id = node.node_id
    run.tree.add(node)
    run.status = "completed"
    run.ending_text = node.narrative
    store.save(run)
    return run, node


def _isolate_api(monkeypatch, store: StoryRunStore, agent: MainAgent) -> dict:
    jobs = {}
    monkeypatch.setattr(api, "_RUNS", store)
    monkeypatch.setattr(api, "_AGENT", agent)
    monkeypatch.setattr(api, "_OPEN_JOBS", {})
    monkeypatch.setattr(api, "_VISUAL_REPAIR_JOBS", jobs)
    return jobs


@pytest.mark.asyncio
async def test_story_reads_do_not_wait_for_visual_repair_and_dedupe_job(monkeypatch, tmp_path):
    store = StoryRunStore(tmp_path / "reads.db")
    agent = MainAgent(enable_prefetch=False, on_run_mutated=store.save_async)
    run, node = _saved_ending(store, agent)
    jobs = _isolate_api(monkeypatch, store, agent)
    actor = Actor(anon_token="reader")
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def slow_repair(_run, _node):
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()

    monkeypatch.setattr(agent, "ensure_node_visual", slow_repair)

    story = await asyncio.wait_for(get_story(run.run_id, actor=actor), timeout=0.1)
    assert story["run"]["ending_text"] == "故事已经完整结束。"
    await asyncio.wait_for(started.wait(), timeout=1)
    task = jobs[(run.run_id, node.node_id)]

    detail = await asyncio.wait_for(
        get_node(run.run_id, node.node_id, actor=actor), timeout=0.1
    )
    assert detail["node"]["narrative"] == "故事已经完整结束。"
    assert calls == 1
    assert len(jobs) == 1

    release.set()
    await asyncio.wait_for(task, timeout=1)
    await asyncio.sleep(0)
    assert jobs == {}


@pytest.mark.asyncio
async def test_delete_story_cancels_pending_visual_repair(monkeypatch, tmp_path):
    store = StoryRunStore(tmp_path / "delete.db")
    agent = MainAgent(enable_prefetch=False, on_run_mutated=store.save_async)
    run, node = _saved_ending(store, agent)
    jobs = _isolate_api(monkeypatch, store, agent)
    actor = Actor(anon_token="reader")
    started = asyncio.Event()

    async def slow_repair(_run, _node):
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(agent, "ensure_node_visual", slow_repair)
    await get_story(run.run_id, actor=actor)
    await asyncio.wait_for(started.wait(), timeout=1)
    task = jobs[(run.run_id, node.node_id)]

    result = await delete_story(run.run_id, actor=actor)
    assert result == {"deleted": True, "run_id": run.run_id}
    await asyncio.gather(task, return_exceptions=True)
    assert task.cancelled()
    assert jobs == {}
    assert store.get(run.run_id) is None
