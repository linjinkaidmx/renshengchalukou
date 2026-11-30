from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core import api
from app.core.identity import Actor
from app.core.main_agent import MainAgent
from app.core.models import Choice, Intent, StoryNode, VisualAsset
from app.core.run_store import StoryRunStore


def test_share_card_endpoint_generates_and_caches_verdict(monkeypatch, tmp_path) -> None:
    store = StoryRunStore(tmp_path / "share-card.db")
    llm_calls: list[dict] = []

    class _VerdictLLM:
        is_live = True

        async def chat_json(self, system: str, user: str, **kwargs):
            llm_calls.append({"system": system, "user": user, "kwargs": kwargs})
            verdict_num = len(llm_calls)
            return {
                "verdict": (
                    "你终于把不敢开口的话说出了口，风铃替你接住了晚风。"
                    if verdict_num == 1
                    else "有些转身看着迟缓，其实早在多年前就已经决定好了方向。"
                )
            }

    agent = MainAgent(llm=_VerdictLLM(), enable_prefetch=False, on_run_mutated=store.save_async)
    monkeypatch.setattr(api, "_RUNS", store)
    monkeypatch.setattr(api, "_AGENT", agent)
    monkeypatch.setattr(api, "_OPEN_JOBS", {})

    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[api.get_actor] = lambda: Actor(anon_token="owner-share")
    client = TestClient(app)

    # 1. 未完结故事应返回 400
    running_run = agent.create_run(
        Intent(theme="老街茶馆重逢", tone="治愈、释然", genre="healing"),
        anon_token="owner-share",
    )
    running_run.status = "running"
    store.save(running_run)
    incomplete_resp = client.get(f"/api/v2/stories/{running_run.run_id}/share-card")
    assert incomplete_resp.status_code == 400

    # 2. 已完结故事生成通关判词并落库缓存
    done_run = agent.create_run(
        Intent(theme="老街茶馆重逢", tone="治愈、释然", genre="healing"),
        anon_token="owner-share",
    )
    done_run.title = "风铃响在第七年秋夜"
    done_run.status = "completed"
    root = StoryNode(
        node_id="n-root",
        run_id=done_run.run_id,
        depth=0,
        path_id="root",
        narrative="秋夜推开茶馆木门，风铃响了一串。",
        pages=["秋夜推开茶馆木门，风铃响了一串。"],
        genre="healing",
        choices=[Choice(choice_id="c1", label="先坐下来喝一口热茶")],
    )
    mid = StoryNode(
        node_id="n-mid",
        run_id=done_run.run_id,
        parent_id="n-root",
        depth=1,
        path_id="root/c1",
        chosen_from_label="先坐下来喝一口热茶",
        choice_id_from="c1",
        narrative="热茶慢慢凉下来，你们把旧账本翻到了最后一页。",
        pages=["热茶慢慢凉下来，你们把旧账本翻到了最后一页。"],
        genre="healing",
        choices=[Choice(choice_id="c2", label="把那封旧信递给她")],
    )
    ending = StoryNode(
        node_id="n-end",
        run_id=done_run.run_id,
        parent_id="n-mid",
        depth=2,
        path_id="root/c1/c2",
        chosen_from_label="把那封旧信递给她",
        choice_id_from="c2",
        is_ending=True,
        stage_kind="ending",
        narrative=(
            "她拆开信封的时候手指微微一顿，窗外的风铃又轻轻晃起来。"
            "当年没来得及说出口的抱歉与感激，终于在这个安静的夜晚各自归位。"
        ),
        pages=[
            "她拆开信封的时候手指微微一顿，窗外的风铃又轻轻晃起来。",
            "当年没来得及说出口的抱歉与感激，终于在这个安静的夜晚各自归位。",
        ],
        genre="healing",
        visual=VisualAsset(
            background={"url": "/life-crossroads/covers/healing.webp"},
            portraits=[],
            status="ready",
        ),
    )
    for n in (root, mid, ending):
        done_run.tree.add(n)
    done_run.tree.root_id = root.node_id
    done_run.tree.current_node_id = ending.node_id
    done_run.ending_text = ending.narrative
    store.save(done_run)

    first = client.get(f"/api/v2/stories/{done_run.run_id}/share-card")
    assert first.status_code == 200
    card = first.json()["share_card"]
    assert card["title"] == "风铃响在第七年秋夜"
    assert card["genre"] == "healing"
    assert card["choice_trail"] == ["先坐下来喝一口热茶", "把那封旧信递给她"]
    assert card["cover_url"] == "/life-crossroads/covers/healing.webp"
    assert card["verdict"] == "你终于把不敢开口的话说出了口，风铃替你接住了晚风。"
    assert len(card["candidate_quotes"]) >= 2
    assert len(llm_calls) == 1
    assert llm_calls[0]["kwargs"].get("prefer_providers") == ("deepseek",)
    assert "整局脉络" in llm_calls[0]["user"]
    assert "先坐下来喝一口热茶" in llm_calls[0]["user"]

    # 3. 再次读取直接复用缓存，不重复调 LLM
    second = client.get(f"/api/v2/stories/{done_run.run_id}/share-card")
    assert second.status_code == 200
    assert second.json()["share_card"]["verdict"] == card["verdict"]
    assert len(llm_calls) == 1

    # 4. refresh_verdict=true 强制重新提炼
    refreshed = client.get(f"/api/v2/stories/{done_run.run_id}/share-card?refresh_verdict=true")
    assert refreshed.status_code == 200
    assert refreshed.json()["share_card"]["verdict"] == "有些转身看着迟缓，其实早在多年前就已经决定好了方向。"
    assert len(llm_calls) == 2
