"""P0 recovery: fault injection at generation boundary, real repository and API subscribers."""
import asyncio

import pytest
from fastapi import HTTPException

from app.common import deps as api
from app.modules.auth.service import Actor
from app.modules.story.router import (
    _confirmation_payload,
    choose_node_stream,
    confirm_opening_stream,
    quick_open_stream,
)
from app.modules.story.service import MainAgent
from app.modules.story.models import Choice, Intent, StoryNode
from app.modules.story.agents.schemas import OpeningCandidate, StoryBlueprint
from app.modules.story.repository import StoryRunStore


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    store = StoryRunStore(tmp_path / "recovery.db")
    agent = MainAgent(enable_prefetch=False, on_run_mutated=store.save_async)
    monkeypatch.setattr(api, "_RUNS", store)
    monkeypatch.setattr(api, "_AGENT", agent)
    monkeypatch.setattr(api, "_OPEN_JOBS", {})
    monkeypatch.setenv("FAST_OPEN", "true")
    store.set_pin_checker(agent.has_active_prefetch)
    actor = Actor(anon_token="owner")
    run = agent.create_run(Intent(theme="人生选择"), anon_token="owner")
    store.save(run)
    return store, agent, run, actor


def root_for(run):
    return StoryNode(node_id="root", run_id=run.run_id, narrative="已保存的首幕。",
                     pages=["已保存的首幕。"],
                     choices=[Choice(choice_id="a", label="继续"), Choice(choice_id="b", label="等待")])


async def commit_root(agent, run):
    root = root_for(run)
    run.tree.add(root)
    run.tree.root_id = run.tree.current_node_id = root.node_id
    run.entered_node_ids = [root.node_id]
    run.status = "running"
    await agent._persist_run(run)
    return root


async def collect(response):
    return "".join([chunk async for chunk in response.body_iterator])


@pytest.mark.asyncio
async def test_quick_open_failure_reentry_repeat_failure_then_replay(isolated, monkeypatch):
    store, agent, run, actor = isolated
    calls = 0

    async def generate(saved):
        nonlocal calls
        calls += 1
        yield {"event": "progress", "data": {"message": "writing"}}
        if calls <= 2:
            raise RuntimeError("forced opening failure")
        root = await commit_root(agent, saved)
        yield {"event": "done", "data": {"run": saved.public_dump(), "node": root.model_dump(mode="json"), "choices": []}}

    monkeypatch.setattr(agent, "quick_open_stream", generate)
    for _ in range(2):
        response = await quick_open_stream(run.run_id, actor)
        assert "event: error" in await collect(response)
        persisted = StoryRunStore(store.db_path).get(run.run_id)
        assert persisted.status == "opening" and not persisted.tree.nodes
    assert "event: done" in await collect(await quick_open_stream(run.run_id, actor))
    assert "event: done" in await collect(await quick_open_stream(run.run_id, actor))
    assert calls == 3
    assert len(store.list_runs()) == 1
    assert set(store.get(run.run_id).tree.nodes) == {"root"}


@pytest.mark.asyncio
async def test_disconnect_rejoins_one_opening_worker(isolated, monkeypatch):
    store, agent, run, actor = isolated
    release = asyncio.Event()
    calls = 0

    async def generate(saved):
        nonlocal calls
        calls += 1
        yield {"event": "progress", "data": {"message": "writing"}}
        await release.wait()
        root = await commit_root(agent, saved)
        yield {"event": "done", "data": {"run": saved.public_dump(), "node": root.model_dump(mode="json"), "choices": []}}

    monkeypatch.setattr(agent, "quick_open_stream", generate)
    first = await quick_open_stream(run.run_id, actor)
    assert "event: progress" in await anext(first.body_iterator)
    await first.body_iterator.aclose()
    second = await quick_open_stream(run.run_id, actor)
    assert "event: progress" in await anext(second.body_iterator)
    release.set()
    assert "event: done" in await collect(second)
    assert calls == 1 and store.get(run.run_id).tree.current_node_id == "root"


@pytest.mark.asyncio
async def test_confirmed_opening_failure_preserves_choice_and_resumes(isolated, monkeypatch):
    store, agent, run, actor = isolated
    run.status = "selecting_opening"
    run.blueprint = StoryBlueprint(opening_candidates=[
        OpeningCandidate(opening_id="one", source_post_id="1", title="one", opening_text="one"),
        OpeningCandidate(opening_id="two", source_post_id="2", title="two", opening_text="two"),
    ])
    store.save(run)
    calls = []

    async def generate(saved, opening_id):
        calls.append(opening_id)
        yield {"event": "progress", "data": {"stage": "writing"}}
        if len(calls) == 1:
            raise RuntimeError("forced first scene failure")
        root = await commit_root(agent, saved)
        yield {"event": "done", "data": _confirmation_payload(saved, agent.node_view(saved, root.node_id))}

    monkeypatch.setattr(agent, "confirm_opening_stream", generate)
    assert "event: error" in await collect(await confirm_opening_stream(run.run_id, "one", actor))
    persisted = StoryRunStore(store.db_path).get(run.run_id)
    assert persisted.opening_id == "one"
    assert persisted.blueprint.selected_opening_id == "one"
    with pytest.raises(HTTPException) as exc:
        await confirm_opening_stream(run.run_id, "two", actor)
    assert exc.value.status_code == 409
    assert "event: done" in await collect(await confirm_opening_stream(run.run_id, "one", actor))
    assert "event: done" in await collect(await confirm_opening_stream(run.run_id, "one", actor))
    assert calls == ["one", "one"]
    assert len(store.list_runs()) == 1


@pytest.mark.asyncio
async def test_branch_and_ending_retry_keeps_choice_tree_and_receipt(isolated, monkeypatch):
    store, agent, run, actor = isolated
    root = await commit_root(agent, run)
    sibling = StoryNode(node_id="sibling", run_id=run.run_id, parent_id=root.node_id, depth=1,
                        choice_id_from="b", narrative="另一个已生成分支。", pages=["另一个已生成分支。"])
    run.tree.add(sibling)
    store.save(run)
    calls = []

    async def build(snapshot, parent, *, choice_id, chosen_label, **kwargs):
        calls.append((parent.node_id, choice_id))
        if len(calls) <= 2:
            raise RuntimeError("forced branch/ending failure")
        return StoryNode(node_id="ending", run_id=run.run_id, parent_id=parent.node_id,
                         depth=1, path_id="root/a", narrative="已恢复的结局。",
                         pages=["已恢复的结局。"], choice_id_from=choice_id,
                         chosen_from_label=chosen_label, is_ending=True), None

    monkeypatch.setattr(agent, "_build_child_node", build)
    payload = {"choice_id": "a", "request_id": "same-choice", "navigation_epoch": 0}
    for _ in range(2):
        response = await choose_node_stream(run.run_id, root.node_id, payload, actor)
        assert "event: error" in await collect(response)
        persisted = StoryRunStore(store.db_path).get(run.run_id)
        assert persisted.pending_choice["request_id"] == "same-choice"
        assert persisted.pending_choice["fingerprint"][1] == "a"
        assert persisted.tree.current_node_id == "root"
        assert set(persisted.tree.nodes) == {"root", "sibling"}
        assert persisted.tree.nodes["root"].narrative == root.narrative
    assert "event: done" in await collect(await choose_node_stream(run.run_id, "root", payload, actor))
    assert "event: done" in await collect(await choose_node_stream(run.run_id, "root", payload, actor))
    persisted = StoryRunStore(store.db_path).get(run.run_id)
    assert persisted.status == "completed" and persisted.ending_text == "已恢复的结局。"
    assert persisted.pending_choice is None
    assert persisted.choice_receipts["same-choice"]["node_id"] == "ending"
    assert set(persisted.tree.nodes) == {"root", "sibling", "ending"}
    assert calls == [("root", "a")] * 3
    assert len(store.list_runs()) == 1


@pytest.mark.asyncio
async def test_missing_pointer_never_overwrites_existing_tree(isolated):
    store, agent, run, actor = isolated
    root = await commit_root(agent, run)
    run.tree.current_node_id = "missing"
    store.save(run)
    with pytest.raises(HTTPException) as exc:
        await quick_open_stream(run.run_id, actor)
    assert exc.value.status_code == 409
    assert store.get(run.run_id).tree.nodes["root"].narrative == root.narrative
