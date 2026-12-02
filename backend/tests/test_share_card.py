from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common import deps as api
from app.modules import api_v2_router
from app.modules.auth.service import Actor, get_actor
from app.modules.story.service import MainAgent
from app.modules.story.models import Choice, Intent, StoryNode, VisualAsset
from app.modules.story.repository import StoryRunStore


def test_share_card_endpoint_generates_and_caches_verdict(monkeypatch, tmp_path) -> None:
    store = StoryRunStore(tmp_path / "share-card.db")
    llm_calls: list[dict] = []

    class _VerdictLLM:
        is_live = True

        async def chat_json(self, system: str, user: str, **kwargs):
            llm_calls.append({"system": system, "user": user, "kwargs": kwargs})
            verdict_num = len(llm_calls)
            return (
                {
                    "title": "秋夜茶馆铃声",
                    "verdict": "你终于把不敢开口的话说出了口，风铃替你接住了晚风。",
                }
                if verdict_num == 1
                else {
                    "title": "旧信归位时",
                    "verdict": "有些转身看着迟缓，其实早在多年前就已经决定好了方向。",
                }
            )

    agent = MainAgent(llm=_VerdictLLM(), enable_prefetch=False, on_run_mutated=store.save_async)
    monkeypatch.setattr(api, "_RUNS", store)
    monkeypatch.setattr(api, "_AGENT", agent)
    monkeypatch.setattr(api, "_OPEN_JOBS", {})

    app = FastAPI()
    app.include_router(api_v2_router)
    app.dependency_overrides[get_actor] = lambda: Actor(anon_token="owner-share")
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
    assert card["share_post_id"]
    assert card["title"] == "秋夜茶馆铃声"
    assert card["genre"] == "healing"
    assert card["choice_trail"] == ["先坐下来喝一口热茶", "把那封旧信递给她"]
    assert card["cover_url"] == "/life-crossroads/covers/healing.webp"
    assert card["verdict"] == "你终于把不敢开口的话说出了口，风铃替你接住了晚风。"
    assert len(card["candidate_quotes"]) >= 2
    assert len(llm_calls) == 1
    assert llm_calls[0]["kwargs"].get("prefer_providers") == ("deepseek",)
    assert "整局脉络" in llm_calls[0]["user"]
    assert "先坐下来喝一口热茶" in llm_calls[0]["user"]

    # 2.5 校验 verdict_source == "llm" 以及二次读取 verdict_source == "cached"
    assert card["verdict_source"] == "llm"
    assert card["verdict_error"] is None

    # 3. 再次读取直接复用缓存，不重复调 LLM
    second = client.get(f"/api/v2/stories/{done_run.run_id}/share-card")
    assert second.status_code == 200
    assert second.json()["share_card"]["title"] == "秋夜茶馆铃声"
    assert second.json()["share_card"]["verdict"] == card["verdict"]
    assert second.json()["share_card"]["verdict_source"] == "cached"
    assert second.json()["share_card"]["share_post_id"] == card["share_post_id"]
    assert len(llm_calls) == 1

    # 4. refresh_verdict=true 强制重新提炼诗意书名与通关判词
    refreshed = client.get(f"/api/v2/stories/{done_run.run_id}/share-card?refresh_verdict=true")
    assert refreshed.status_code == 200
    assert refreshed.json()["share_card"]["title"] == "旧信归位时"
    assert refreshed.json()["share_card"]["verdict"] == "有些转身看着迟缓，其实早在多年前就已经决定好了方向。"
    assert refreshed.json()["share_card"]["verdict_source"] == "llm"
    assert refreshed.json()["share_card"]["share_post_id"] == card["share_post_id"]
    assert len(llm_calls) == 2


def test_default_main_agent_wires_live_llm_gateway_for_share_verdict(monkeypatch, tmp_path) -> None:
    """回归：api.py 构造 MainAgent() 不显式传 llm 时，仍应默认挂载实时 LLMGateway 并触发大模型生成判词。"""
    import asyncio

    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-deepseek-live")
    store = StoryRunStore(tmp_path / "default-agent-share.db")
    agent = MainAgent(enable_prefetch=False, on_run_mutated=store.save_async)
    assert agent.llm is not None
    assert agent.llm.is_live is True

    calls: list[dict] = []

    async def fake_chat_json(system: str, user: str, **kwargs):
        calls.append({"system": system, "user": user, "kwargs": kwargs})
        return {
            "title": "风铃第七年",
            "verdict": "一盏旧灯穿过半生风雪，照见当年未敢落笔的选择。",
        }

    monkeypatch.setattr(agent.llm, "chat_json", fake_chat_json)

    done_run = agent.create_run(
        Intent(theme="老街重逢", tone="治愈", genre="healing"),
        anon_token="owner-default-agent",
    )
    done_run.title = "风铃旧灯"
    done_run.status = "completed"
    end_node = StoryNode(
        node_id="n-end",
        run_id=done_run.run_id,
        depth=0,
        path_id="root",
        is_ending=True,
        stage_kind="ending",
        narrative="你推开门，风铃正好响了一声。长桌上留着一碗刚凉下来的甜汤。",
        pages=["你推开门，风铃正好响了一声。长桌上留着一碗刚凉下来的甜汤。"],
        genre="healing",
    )
    done_run.tree.add(end_node)
    done_run.tree.root_id = end_node.node_id
    done_run.tree.current_node_id = end_node.node_id
    done_run.ending_text = end_node.narrative
    store.save(done_run)

    first = asyncio.run(agent.generate_share_card(done_run))
    assert len(calls) == 1
    assert first["title"] == "风铃第七年"
    assert first["verdict"] == "一盏旧灯穿过半生风雪，照见当年未敢落笔的选择。"
    assert first["verdict_source"] == "llm"

    second = asyncio.run(agent.generate_share_card(done_run))
    assert len(calls) == 1
    assert second["title"] == "风铃第七年"
    assert second["verdict_source"] == "cached"


def test_path_history_exposes_choices_bgm_and_custom_choice_flag(tmp_path) -> None:
    """回归：重走来时路需要每幕 3 个原选项、当年选中 ID、custom 标记与 BGM。"""
    from app.modules.story.models import BgmSelection

    store = StoryRunStore(tmp_path / "replay-history.db")
    agent = MainAgent(enable_prefetch=False, on_run_mutated=store.save_async)
    run = agent.create_run(Intent(theme="夜雨重逢", genre="healing"), anon_token="owner-replay")
    run.status = "completed"

    root = StoryNode(
        node_id="n1",
        run_id=run.run_id,
        depth=0,
        path_id="root",
        narrative="第一幕正文。",
        pages=["第一幕正文。"],
        genre="healing",
        bgm=BgmSelection(track_id="t1", title="夜雨", url="/music/t1.mp3", mood="治愈余韵"),
        choices=[
            Choice(choice_id="c1", label="先泡茶"),
            Choice(choice_id="c2", label="沉默抽烟"),
            Choice(choice_id="c3", label="起身离开"),
        ],
    )
    mid = StoryNode(
        node_id="n2",
        run_id=run.run_id,
        parent_id="n1",
        depth=1,
        path_id="root/c2",
        chosen_from_label="沉默抽烟",
        choice_id_from="c2",
        narrative="第二幕正文。",
        pages=["第二幕正文。"],
        genre="healing",
        choices=[
            Choice(choice_id="c4", label="递出照片"),
            Choice(choice_id="c5", label="转移话题"),
            Choice(choice_id="c6", label="推窗看雨"),
        ],
    )
    end = StoryNode(
        node_id="n3",
        run_id=run.run_id,
        parent_id="n2",
        depth=2,
        path_id="root/c2/custom",
        chosen_from_label="把旧钥匙放回桌角",
        choice_id_from="custom_1",
        is_custom_choice=True,
        is_ending=True,
        stage_kind="ending",
        narrative="终章正文。",
        pages=["终章正文。"],
        genre="healing",
    )
    for n in (root, mid, end):
        run.tree.add(n)
    run.tree.root_id = "n1"
    run.tree.current_node_id = "n3"
    run.ending_text = end.narrative

    history = agent.path_history(run)
    assert len(history) == 3
    assert len(history[0]["choices"]) == 3
    assert history[0]["next_choice_id"] == "c2"
    assert history[0]["next_chosen_label"] == "沉默抽烟"
    assert history[0]["next_is_custom_choice"] is False
    assert history[0]["bgm"]["track_id"] == "t1"
    assert history[1]["next_is_custom_choice"] is True
    assert history[1]["next_chosen_label"] == "把旧钥匙放回桌角"


def test_share_card_falls_back_to_run_title_when_llm_omits_title(monkeypatch, tmp_path) -> None:
    """若大模型只返回 verdict 未返回 title，应平稳兜底原 run.title，不影响出卡。"""
    import asyncio

    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-deepseek-live")
    store = StoryRunStore(tmp_path / "omit-title.db")
    agent = MainAgent(enable_prefetch=False, on_run_mutated=store.save_async)

    async def fake_chat_json(system: str, user: str, **kwargs):
        return {"verdict": "纵使未逢故人，长夜里自有一盏星灯替你守门。"}

    monkeypatch.setattr(agent.llm, "chat_json", fake_chat_json)

    done_run = agent.create_run(Intent(theme="独自守夜", genre="realistic"), anon_token="owner-omit")
    done_run.title = "旧值班室的灯"
    done_run.status = "completed"
    end_node = StoryNode(
        node_id="n-end",
        run_id=done_run.run_id,
        depth=0,
        path_id="root",
        is_ending=True,
        stage_kind="ending",
        narrative="天亮前你熄掉了值班室的白炽灯。",
        pages=["天亮前你熄掉了值班室的白炽灯。"],
        genre="realistic",
    )
    done_run.tree.add(end_node)
    done_run.tree.root_id = end_node.node_id
    done_run.tree.current_node_id = end_node.node_id
    done_run.ending_text = end_node.narrative
    store.save(done_run)

    card = asyncio.run(agent.generate_share_card(done_run))
    assert card["title"] == "旧值班室的灯"
    assert card["verdict"] == "纵使未逢故人，长夜里自有一盏星灯替你守门。"
    assert card["verdict_source"] == "llm"
