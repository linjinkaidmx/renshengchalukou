"""Race, reconnect and incremental-page regression tests (no external model)."""
import asyncio
import time
import pytest

from app.modules.story.service import MainAgent
from app.modules.story.models import Intent, StoryNode, Choice
from app.modules.guide.prompts import select_genre
from app.modules.story.agents.continuation import ContinuationWriterAgent


@pytest.mark.asyncio
async def test_immediate_selection_joins_reserved_worker_and_replays_after_rewind(monkeypatch):
    agent = MainAgent(enable_prefetch=True)
    run = agent.create_run(Intent(theme="调查线索", genre="suspense"))
    root = StoryNode(node_id="root", run_id=run.run_id, narrative="你收到一封信。", pages=["你收到一封信。"], choices=[
        Choice(choice_id="a", label="查看信件内容"), Choice(choice_id="b", label="向朋友求助"), Choice(choice_id="c", label="暂时收好信件")
    ])
    run.tree.root_id = run.tree.current_node_id = root.node_id
    run.tree.add(root)
    run.status = "running"
    released = asyncio.Event()
    calls = []

    async def gaps(**kw):
        await released.wait()
        return {}

    async def build(snapshot, parent, *, choice_id, chosen_label, **kw):
        assert snapshot is not run
        calls.append(choice_id)
        await asyncio.sleep(0.04)
        return StoryNode(node_id="child-"+choice_id, run_id=run.run_id,
            parent_id=parent.node_id, depth=1, path_id="path-"+choice_id,
            narrative="你仔细检查了信件。", pages=["你仔细检查了信件。"],
            chosen_from_label=chosen_label, choice_id_from=choice_id), None

    monkeypatch.setattr(agent.branch_gap_agent, "derive_for_choices", gaps)
    monkeypatch.setattr(agent, "_build_child_node", build)
    agent.schedule_lookahead(run, root)
    agent.schedule_lookahead(run, root)
    assert len(agent._prefetch_tasks) == 3
    started = time.perf_counter()
    t1 = asyncio.create_task(agent.choose(run, "root", "a", request_id="once", navigation_epoch=0))
    t2 = asyncio.create_task(agent.choose(run, "root", "a", request_id="once", navigation_epoch=0))
    await asyncio.sleep(0.02)
    released.set()
    a, b = await asyncio.gather(t1,t2)
    assert a.node_id == b.node_id == run.tree.current_node_id
    assert calls.count("a") == 1
    assert run.choice_receipts["once"]["node_id"] == a.node_id
    print(f"mock joined+duplicate total={(time.perf_counter()-started)*1000:.1f}ms selected_builds={calls.count('a')}")
    await agent.rewind(run, "root")
    with pytest.raises(ValueError, match="STALE_NODE"):
        await agent.choose(run, "root", "a", request_id="once", navigation_epoch=0)
    started = time.perf_counter()
    c = await agent.choose(run, "root", "a", request_id="new", navigation_epoch=1)
    assert c.node_id == a.node_id
    assert calls.count("a") == 1
    print(f"mock cached rechoose={(time.perf_counter()-started)*1000:.1f}ms")
    await agent.cancel_prefetch(run.run_id, await_cancelled=True)


@pytest.mark.asyncio
async def test_first_complete_page_survives_interrupted_model_stream():
    first = "你打开旧信封，里面是一张泛黄的照片。照片背后的地址指向一座已经关闭多年的工厂。" * 4
    second = "第二天清晨，你沿着照片背面的地址继续寻找线索。守门人认出了照片，却没有说出他的名字。" * 4
    event = asyncio.Event()
    stop = asyncio.Event()

    class ScriptedLLM:
        calls = 0
        async def stream_text(self, system, user, **kwargs):
            self.calls += 1
            if self.calls == 1:
                await asyncio.sleep(0.03)
                yield "<<<PLAN>>>保持线索一致<<<BODY>>>" + first + "---PAGE---"
                event.set()
                await stop.wait()
            else:
                assert first in user
                assert "保持线索一致" in user
                await asyncio.sleep(0.07)
                yield second

    agent = ContinuationWriterAgent(ScriptedLLM())
    pack = select_genre(Intent(genre="suspense"))
    draft = {}
    started = time.perf_counter()
    task = asyncio.create_task(agent._stream_chapter("system","prompt",pack,(5,6),(150,220),2000,draft))
    await asyncio.wait_for(event.wait(), 1)
    assert draft["pages"] == [first]
    assert not draft.get("body_complete")
    print(f"mock first page={(time.perf_counter()-started)*1000:.1f}ms")
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    pages, narrative = await agent._stream_chapter("system","prompt",pack,(5,6),(150,220),2000,draft)
    assert pages[0] == first
    assert second in narrative
    assert "保持线索一致" not in narrative
    assert draft["body_complete"]
    print(f"mock interruption+resume completed={(time.perf_counter()-started)*1000:.1f}ms")
