from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common import deps as api
from app.modules import api_v2_router
from app.modules.community.repository import CommunityStore
from app.modules.auth.service import Actor, get_actor
from app.modules.story.service import MainAgent
from app.modules.story.models import Choice, Intent, StoryNode, VisualAsset, utc_now
from app.modules.story.repository import StoryRunStore


def _make_completed_run(
    agent: MainAgent,
    store: StoryRunStore,
    *,
    anon_token: str,
    title: str,
    genre: str,
    theme: str,
    tone: str,
    verdict: str,
) -> str:
    run = agent.create_run(
        Intent(theme=theme, tone=tone, genre=genre),
        anon_token=anon_token,
    )
    run.title = title
    run.status = "completed"
    run.share_verdict = verdict
    root = StoryNode(
        node_id="n-root",
        run_id=run.run_id,
        depth=0,
        path_id="root",
        narrative="风起时你推开旧木门。",
        pages=["风起时你推开旧木门。"],
        genre=genre,
        choices=[Choice(choice_id="c1", label="先听对方说完")],
    )
    end = StoryNode(
        node_id="n-end",
        run_id=run.run_id,
        parent_id="n-root",
        depth=1,
        path_id="root/c1",
        chosen_from_label="先听对方说完",
        choice_id_from="c1",
        is_ending=True,
        stage_kind="ending",
        narrative="灯影落在旧桌上，一切都有了新的回声。",
        pages=["灯影落在旧桌上，一切都有了新的回声。"],
        genre=genre,
        visual=VisualAsset(
            background={"url": f"/life-crossroads/covers/{genre}.webp"},
            portraits=[],
            status="ready",
        ),
    )
    run.tree.add(root)
    run.tree.add(end)
    run.tree.root_id = root.node_id
    run.tree.current_node_id = end.node_id
    run.ending_text = end.narrative
    store.save(run)
    return run.run_id


@pytest.fixture
def community_api(monkeypatch, tmp_path):
    db_path = tmp_path / "community.db"
    run_store = StoryRunStore(db_path)
    community_store = CommunityStore(db_path)
    agent = MainAgent(enable_prefetch=False, on_run_mutated=run_store.save_async)

    monkeypatch.setattr(api, "_RUNS", run_store)
    monkeypatch.setattr(api, "_COMMUNITY", community_store)
    monkeypatch.setattr(api, "_AGENT", agent)
    monkeypatch.setattr(api, "_OPEN_JOBS", {})

    current_actor = {"actor": Actor(anon_token="author-a")}
    app = FastAPI()
    app.include_router(api_v2_router)
    app.dependency_overrides[get_actor] = lambda: current_actor["actor"]
    with TestClient(app) as client:
        yield client, run_store, agent, current_actor


def test_community_publish_browse_like_replay_and_delete(community_api) -> None:
    client, run_store, agent, current_actor = community_api

    # 1. 未完结故事不允许发布
    draft_run = agent.create_run(Intent(theme="未完待续", genre="realistic"), anon_token="author-a")
    draft_run.status = "running"
    run_store.save(draft_run)
    bad_pub = client.post(
        "/api/v2/community/posts",
        json={"run_id": draft_run.run_id, "quote": "还没写完"},
    )
    assert bad_pub.status_code == 400
    assert bad_pub.json()["detail"] == "STORY_NOT_COMPLETED"

    # 2. 作者 A 发布第一个已完结故事，share-card 应回显已发布状态
    run_a1 = _make_completed_run(
        agent,
        run_store,
        anon_token="author-a",
        title="茶馆旧灯",
        genre="healing",
        theme="老街重逢",
        tone="治愈释然",
        verdict="风铃替你接住了晚风。",
    )
    pub_resp = client.post(
        "/api/v2/community/posts",
        json={
            "run_id": run_a1,
            "quote": "风铃替你接住了晚风，这杯茶终于凉得刚刚好。",
            "user_note": "选先听对方说完真是太好了",
            "poster_style": "hearthstone",
            "author_nickname": "阿山",
        },
    )
    assert pub_resp.status_code == 200
    post1 = pub_resp.json()["post"]
    assert post1["title"] == "茶馆旧灯"
    assert post1["poster_style"] == "hearthstone"
    assert post1["author_nickname"] == "阿山"
    assert post1["user_note"] == "选先听对方说完真是太好了"
    assert post1["is_mine"] is True

    card_resp = client.get(f"/api/v2/stories/{run_a1}/share-card")
    assert card_resp.status_code == 200
    assert card_resp.json()["share_card"]["community_post"]["post_id"] == post1["post_id"]

    # 3. 同一结局重复发布沿用原分享 ID
    repub_resp = client.post(
        "/api/v2/community/posts",
        json={
            "run_id": run_a1,
            "quote": "风铃替你接住了晚风，旧事终于归位。",
            "user_note": "二刷换了书卷版式",
            "poster_style": "xuan",
            "author_nickname": "阿山",
        },
    )
    assert repub_resp.status_code == 200
    assert repub_resp.json()["post"]["post_id"] == post1["post_id"]
    assert repub_resp.json()["post"]["poster_style"] == "xuan"

    # 4. 作者 B 发布不同题材作品，且无法冒用作者 A 的 run_id
    current_actor["actor"] = Actor(user_id="user-b")
    forbid_pub = client.post("/api/v2/community/posts", json={"run_id": run_a1, "quote": "冒名顶替"})
    assert forbid_pub.status_code == 403

    run_b1 = agent.create_run(Intent(theme="雨夜末班车", tone="暗黑悬疑", genre="horror"), user_id="user-b")
    run_b1.title = "四号站台的倒影"
    run_b1.status = "completed"
    run_b1.share_verdict = "站台灯熄灭的那一秒，你的影子先一步上了车。"
    end_b = StoryNode(
        node_id="n-end-b",
        run_id=run_b1.run_id,
        depth=0,
        path_id="root",
        is_ending=True,
        stage_kind="ending",
        narrative="列车关门声响起时，玻璃窗里只有你一个人。",
        pages=["列车关门声响起时，玻璃窗里只有你一个人。"],
        genre="horror",
    )
    run_b1.tree.add(end_b)
    run_b1.tree.root_id = end_b.node_id
    run_b1.tree.current_node_id = end_b.node_id
    run_b1.ending_text = end_b.narrative
    run_store.save(run_b1)

    pub_b = client.post(
        "/api/v2/community/posts",
        json={
            "run_id": run_b1.run_id,
            "quote": "站台灯熄灭的那一秒，你的影子先一步上了车。",
            "poster_style": "hearthstone",
            "author_nickname": "夜行客",
        },
    )
    assert pub_b.status_code == 200
    post2 = pub_b.json()["post"]

    # 5. 匿名访客 C 公开浏览、筛选、多用户点赞与取消点赞
    current_actor["actor"] = Actor(anon_token="visitor-c")
    list_all = client.get("/api/v2/community/posts?sort=latest")
    assert list_all.status_code == 200
    assert list_all.json()["total"] == 2
    assert all(p["is_mine"] is False for p in list_all.json()["posts"])

    list_horror = client.get("/api/v2/community/posts?genre=horror")
    assert list_horror.status_code == 200
    assert list_horror.json()["total"] == 1
    assert list_horror.json()["posts"][0]["post_id"] == post2["post_id"]

    detail = client.get(f"/api/v2/community/posts/{post1['post_id']}")
    assert detail.status_code == 200
    assert detail.json()["post"]["title"] == "茶馆旧灯"

    like1 = client.post(f"/api/v2/community/posts/{post1['post_id']}/like")
    assert like1.status_code == 200
    assert like1.json() == {"post_id": post1["post_id"], "liked": True, "likes_count": 1}

    # 访客 D 也赞同一帖，并校验热度排序会把该帖排第一
    current_actor["actor"] = Actor(anon_token="visitor-d")
    like2 = client.post(f"/api/v2/community/posts/{post1['post_id']}/like")
    assert like2.json() == {"post_id": post1["post_id"], "liked": True, "likes_count": 2}

    pop = client.get("/api/v2/community/posts?sort=popular&limit=1&offset=0")
    assert pop.status_code == 200
    assert pop.json()["total"] == 2
    assert pop.json()["posts"][0]["post_id"] == post1["post_id"]
    assert pop.json()["posts"][0]["likes_count"] == 2

    # 取消点赞归位
    unlike = client.post(f"/api/v2/community/posts/{post1['post_id']}/like")
    assert unlike.json() == {"post_id": post1["post_id"], "liked": False, "likes_count": 1}

    # 6. 同主题再走一遍，并直接用返回的 seed 调 POST /stories 建局
    replay = client.post(f"/api/v2/community/posts/{post2['post_id']}/replay")
    assert replay.status_code == 200
    assert replay.json()["replays_count"] == 1
    seed = replay.json()["seed"]
    assert seed == {"theme": "雨夜末班车", "genre": "horror", "tone": "暗黑悬疑"}

    new_run_resp = client.post(
        "/api/v2/stories",
        json={
            "entry_mode": "direct",
            "theme": seed["theme"],
            "genre": seed["genre"],
            "tone": seed["tone"],
            "world": "realistic",
            "duration_estimate": "10分钟",
        },
    )
    assert new_run_resp.status_code == 200
    assert new_run_resp.json()["run"]["intent"]["theme"] == "雨夜末班车"

    # 7. 非作者不可撤回，作者本人可撤回且公开视图 404
    forbid_del = client.delete(f"/api/v2/community/posts/{post1['post_id']}")
    assert forbid_del.status_code == 403

    current_actor["actor"] = Actor(anon_token="author-a")
    ok_del = client.delete(f"/api/v2/community/posts/{post1['post_id']}")
    assert ok_del.status_code == 200
    assert ok_del.json()["deleted"] is True

    assert client.get(f"/api/v2/community/posts/{post1['post_id']}").status_code == 404
    assert client.get("/api/v2/community/posts").json()["total"] == 1


def test_republishing_keeps_omitted_note_and_accepts_explicit_clear(community_api) -> None:
    client, run_store, agent, _ = community_api
    run_id = _make_completed_run(
        agent, run_store, anon_token="author-a", title="两封信", genre="realistic",
        theme="重逢", tone="克制", verdict="这封信终于送到了。",
    )
    url = "/api/v2/community/posts"
    original_note = "原来保存的感想"
    created = client.post(url, json={"run_id": run_id, "user_note": original_note})
    assert created.status_code == 200
    post_id = created.json()["post"]["post_id"]

    updated = client.post(url, json={"run_id": run_id, "title": "重新拟的题名"})
    assert updated.status_code == 200
    assert updated.json()["post"]["post_id"] == post_id
    assert updated.json()["post"]["user_note"] == original_note

    cleared = client.post(url, json={"run_id": run_id, "user_note": ""})
    assert cleared.status_code == 200
    assert cleared.json()["post"]["post_id"] == post_id
    assert cleared.json()["post"]["user_note"] == ""
    assert client.get(f"{url}/{post_id}").json()["post"]["user_note"] == ""


def test_withdrawn_share_stays_inaccessible_after_reopening_and_republishing(community_api) -> None:
    client, run_store, agent, current_actor = community_api
    author = Actor(anon_token="author-a")
    visitor = Actor(anon_token="visitor")
    current_actor["actor"] = author
    run_id = _make_completed_run(
        agent, run_store, anon_token="author-a", title="旧海报", genre="realistic",
        theme="重逢", tone="克制", verdict="灯影落在桌上。",
    )
    publish_url = "/api/v2/community/posts"
    card_url = f"/api/v2/stories/{run_id}/share-card"
    original = client.post(publish_url, json={"run_id": run_id})
    assert original.status_code == 200
    old_id = original.json()["post"]["post_id"]
    old_url = f"{publish_url}/{old_id}"

    assert client.delete(old_url).status_code == 200
    for params in ({}, {"refresh_verdict": True}):
        reopened = client.get(card_url, params=params)
        assert reopened.status_code == 200
        card = reopened.json()["share_card"]
        assert card["share_post_id"] is None
        assert card["community_post"] is None

    current_actor["actor"] = visitor
    assert client.get(old_url).status_code == 404
    assert client.get(publish_url).json()["total"] == 0

    current_actor["actor"] = author
    republished = client.post(publish_url, json={"run_id": run_id})
    assert republished.status_code == 200
    new_id = republished.json()["post"]["post_id"]
    assert new_id != old_id
    assert client.get(card_url).json()["share_card"]["share_post_id"] == new_id

    current_actor["actor"] = visitor
    assert client.get(old_url).status_code == 404
    assert client.get(f"{publish_url}/{new_id}").json()["story"]["chapters"][-1]["is_ending"] is True


def test_unlisted_qr_share_keeps_full_story_after_rewind(community_api, monkeypatch) -> None:
    client, run_store, agent, current_actor = community_api
    current_actor["actor"] = Actor(anon_token="author-qr")

    run_id = _make_completed_run(
        agent,
        run_store,
        anon_token="author-qr",
        title="站台折返夜",
        genre="realistic",
        theme="离别与决定",
        tone="克制深情",
        verdict="雨停之前，你先一步把伞留给了身后的人。",
    )
    loaded = run_store.get(run_id)
    assert loaded is not None
    loaded.prologue = ["那夜候车大厅的白灯格外刺眼。", "站台广播正报着最后一班车的检票口。"]
    run_store.save(loaded)

    # 1. 作者仅仅打开分享海报（尚未点「发布到社区广场」），share-card 自动签发 unlisted share_post_id
    sc_resp = client.get(f"/api/v2/stories/{run_id}/share-card")
    assert sc_resp.status_code == 200
    card = sc_resp.json()["share_card"]
    share_post_id = card.get("share_post_id")
    assert share_post_id
    assert card["community_post"] is None

    # 2. unlisted 私密链接绝不出现在社区广场列表中
    sq_resp = client.get("/api/v2/community/posts")
    assert sq_resp.status_code == 200
    assert sq_resp.json()["total"] == 0

    original_history = client.get(f"/api/v2/stories/{run_id}/history").json()["history"]
    rewind = client.post(f"/api/v2/stories/{run_id}/rewind")
    assert rewind.status_code == 200
    assert rewind.json()["status"] == "running"
    assert len(rewind.json()["history"]) == 1
    monkeypatch.setattr(api, "_COMMUNITY", CommunityStore(run_store.db_path))

    # 3. 作者回退后，访客仍能从 SQLite 读到完整故事
    current_actor["actor"] = Actor(anon_token="qr-scanner-guest")
    full_resp = client.get(f"/api/v2/community/posts/{share_post_id}")
    assert full_resp.status_code == 200
    body = full_resp.json()
    assert body["post"]["status"] == "unlisted"
    story = body["story"]
    assert story is not None
    assert story["prologue"] == [
        "那夜候车大厅的白灯格外刺眼。",
        "站台广播正报着最后一班车的检票口。",
    ]
    assert story["chapters"] == original_history
    assert len(story["chapters"]) == 2
    assert "推开旧木门" in story["chapters"][0]["narrative"]
    assert story["chapters"][0]["choices"][0]["label"] == "先听对方说完"
    assert "新的回声" in story["chapters"][1]["narrative"]

    # 4. 作者返回原结局后发布到社区广场，沿用同一个 post_id
    current_actor["actor"] = Actor(anon_token="author-qr")
    restore = client.post(f"/api/v2/stories/{run_id}/rewind", json={"target_node_id": "n-end"})
    assert restore.status_code == 200
    assert restore.json()["status"] == "completed"
    pub_resp = client.post(
        "/api/v2/community/posts",
        json={"run_id": run_id, "user_note": "正式投到广场", "poster_style": "cinema"},
    )
    assert pub_resp.status_code == 200
    assert pub_resp.json()["post"]["post_id"] == share_post_id
    assert pub_resp.json()["post"]["status"] == "published"
    assert client.get("/api/v2/community/posts").json()["total"] == 1


def test_different_endings_of_a_run_get_distinct_share_links(community_api, monkeypatch) -> None:
    client, run_store, agent, current_actor = community_api
    run_id = _make_completed_run(
        agent, run_store, anon_token="author-a", title="两封信", genre="realistic",
        theme="重逢", tone="克制", verdict="灯影下有人重新坐回原来的位置。",
    )
    run = run_store[run_id]
    fallback_image = "/bg-fallback/realistic.webp"
    run.tree.nodes["n-end"].visual = VisualAsset(background={"url": fallback_image}, status="ready")
    alternative_pages = ["你没有回头，把信交还给了门口的邮差。", "天亮后，你登上了第一班列车。"]
    run.tree.nodes["n-root"].choices.append(Choice(choice_id="c2", label="把信交给邮差"))
    run.tree.add(StoryNode(
        node_id="n-other-ending", run_id=run_id, parent_id="n-root", depth=1, path_id="root/c2",
        chosen_from_label="把信交给邮差", choice_id_from="c2", stage_kind="ending", is_ending=True,
        narrative="\n\n".join(alternative_pages), pages=alternative_pages,
        visual=VisualAsset(background={"url": "/assets/other-ending.webp"}, status="ready"),
    ))
    run_store.save(run)
    card_url = f"/api/v2/stories/{run_id}/share-card"
    initial = client.get(card_url).json()["share_card"]
    old_id = initial["share_post_id"]
    assert client.post("/api/v2/community/posts", json={"run_id": run_id}).json()["post"]["post_id"] == old_id
    detail_url = f"/api/v2/community/posts/{old_id}"
    original_story = client.get(detail_url).json()["story"]
    assert original_story["chapters"][0]["visual"] is None
    assert original_story["chapters"][-1]["visual"]["background"]["url"] == fallback_image

    late_root_visual = VisualAsset(background={"url": "/assets/late-opening.webp"}, status="ready")
    run.tree.nodes["n-root"].visual = late_root_visual
    run_store.save(run)
    updated = client.get(detail_url).json()
    assert updated["post"]["post_id"] == old_id
    original_story["chapters"][0]["visual"] = late_root_visual.model_dump(mode="json")
    assert updated["story"] == original_story

    assert client.post(f"/api/v2/stories/{run_id}/rewind").status_code == 200
    chosen = client.post(f"/api/v2/stories/{run_id}/nodes/n-root/choose", json={"choice_id": "c2"})
    assert chosen.status_code == 200
    assert chosen.json()["completed"] is True
    assert client.get(card_url, params={"ending_node_id": "n-end"}).status_code == 409
    assert client.post(
        "/api/v2/community/posts", json={"run_id": run_id, "ending_node_id": "n-end"},
    ).status_code == 409

    new_card = client.get(card_url, params={"ending_node_id": "n-other-ending"}).json()["share_card"]
    new_id = new_card["share_post_id"]
    assert new_id != old_id
    assert new_card["community_post"] is None
    assert client.get(card_url).json()["share_card"]["share_post_id"] == new_id
    assert client.get(card_url, params={"refresh_verdict": True}).json()["share_card"]["share_post_id"] == new_id
    new_post = client.post("/api/v2/community/posts", json={"run_id": run_id}).json()["post"]
    assert new_post["post_id"] == new_id

    # The first ending's image can arrive while the author's active path points elsewhere.
    late_ending_visual = VisualAsset(background={"url": "/assets/late-original-ending.webp"}, status="ready")
    run.tree.nodes["n-end"].visual = late_ending_visual
    run_store.save(run)
    monkeypatch.setattr(api, "_RUNS", StoryRunStore(run_store.db_path))

    current_actor["actor"] = Actor(anon_token="visitor")
    old_story = client.get(detail_url).json()["story"]
    new_story = client.get(f"/api/v2/community/posts/{new_id}").json()["story"]
    original_story["chapters"][-1]["visual"] = late_ending_visual.model_dump(mode="json")
    assert old_story == original_story
    assert old_story["chapters"][0]["next_choice_id"] == "c1"
    assert old_story["chapters"][-1]["pages"] == ["灯影落在旧桌上，一切都有了新的回声。"]
    assert new_story["chapters"][0]["next_choice_id"] == "c2"
    assert new_story["chapters"][-1]["pages"] == alternative_pages
    assert new_story["chapters"][-1]["visual"]["background"]["url"] == "/assets/other-ending.webp"


@pytest.mark.parametrize("source_change", ["missing_node", "narrative", "pages", "pending", "pending_image", "placeholder"])
def test_share_preserves_snapshot_when_source_cannot_supply_ready_images(community_api, source_change) -> None:
    client, run_store, agent, current_actor = community_api
    run_id = _make_completed_run(
        agent, run_store, anon_token="author-a", title="站台折返夜", genre="realistic",
        theme="重逢", tone="克制", verdict="灯影下有人重新坐回原来的位置。",
    )
    run = run_store[run_id]
    root = run.tree.nodes["n-root"]
    root.visual = VisualAsset(background={"url": "placeholder://first-scene"}, status="pending")
    run_store.save(run)
    post_id = client.post("/api/v2/community/posts", json={"run_id": run_id}).json()["post"]["post_id"]
    detail_url = f"/api/v2/community/posts/{post_id}"
    original = client.get(detail_url).json()["story"]

    root.visual = VisualAsset(background={"url": "/assets/late-opening.webp"}, status="ready")
    if source_change == "missing_node":
        del run.tree.nodes[root.node_id]
    elif source_change == "narrative":
        root.narrative += "这段正文后来改过。"
    elif source_change == "pages":
        root.pages.append("后来新增的一页。")
    elif source_change == "pending":
        root.visual.status = "pending"
    elif source_change == "pending_image":
        root.visual.background["status"] = "pending"
    elif source_change == "placeholder":
        root.visual.background["url"] = "placeholder://second-scene"
    run_store.save(run)

    current_actor["actor"] = Actor(anon_token="visitor")
    assert client.get(detail_url).json()["story"] == original


def test_share_fills_only_missing_media_slots(community_api) -> None:
    client, run_store, agent, current_actor = community_api
    run_id = _make_completed_run(
        agent, run_store, anon_token="author-a", title="夜站台", genre="realistic",
        theme="重逢", tone="克制", verdict="灯影下有人重新坐回原来的位置。",
    )
    run = run_store[run_id]
    root = run.tree.nodes["n-root"]
    original_visual = VisualAsset(
        background={"url": "/bg-fallback/scenes/realistic/station.webp"},
        extra_backgrounds=[{"url": "", "status": "pending"}],
        portraits=[
            {"character_id": "traveler", "state": "idle", "url": "/assets/traveler.webp"},
            {"character_id": "traveler", "state": "speaking", "url": "placeholder://speaking"},
        ],
        status="partial",
    )
    root.visual = original_visual
    run_store.save(run)
    post_id = client.post("/api/v2/community/posts", json={"run_id": run_id}).json()["post"]["post_id"]
    detail_url = f"/api/v2/community/posts/{post_id}"
    before = client.get(detail_url).json()["story"]
    assert before["chapters"][0]["visual"] == original_visual.model_dump(mode="json")

    new_scene = {"url": "/assets/late-scene.webp"}
    speaking_portrait = {"character_id": "traveler", "state": "speaking", "url": "/assets/speaking.webp", "status": "ready"}
    root.visual = VisualAsset(
        background={"url": "/assets/different-opening.webp"},
        extra_backgrounds=[new_scene],
        portraits=[
            speaking_portrait,
            {"character_id": "traveler", "state": "idle", "url": "/assets/different-traveler.webp"},
        ],
        status="ready",
    )
    run_store.save(run)

    current_actor["actor"] = Actor(anon_token="visitor")
    updated_visual = client.get(detail_url).json()["story"]["chapters"][0]["visual"]
    assert updated_visual["background"] == original_visual.background
    assert updated_visual["extra_backgrounds"] == [new_scene]
    assert updated_visual["portraits"] == [original_visual.portraits[0], speaking_portrait]
    with closing(sqlite3.connect(run_store.db_path)) as conn:
        saved_json = conn.execute("SELECT story_json FROM community_posts WHERE post_id = ?", (post_id,)).fetchone()[0]
    assert json.loads(saved_json)["chapters"] == before["chapters"]


@pytest.mark.parametrize("changed_since_share", [False, True], ids=["verified", "ambiguous"])
def test_legacy_share_migrates_and_only_backfills_a_verified_story(community_api, changed_since_share) -> None:
    client, run_store, agent, current_actor = community_api
    run_id = _make_completed_run(
        agent, run_store, anon_token="author-a", title="旧海报", genre="realistic",
        theme="重逢", tone="克制", verdict="灯影落在桌上。",
    )
    run = run_store[run_id]
    shared_at = utc_now()
    if changed_since_share:
        # A matching excerpt and choice trail alone cannot prove it was the original branch.
        run.updated_at = shared_at + timedelta(seconds=1)
        run_store.save(run)

    excerpt = run.ending_text
    with closing(sqlite3.connect(run_store.db_path)) as conn, conn:
        conn.executescript("""
            CREATE TABLE community_posts (
                post_id TEXT PRIMARY KEY, run_id TEXT NOT NULL UNIQUE,
                author_user_id TEXT, author_anon_token TEXT, author_nickname TEXT NOT NULL,
                title TEXT NOT NULL, genre TEXT NOT NULL, genre_label TEXT NOT NULL,
                tone TEXT DEFAULT '', theme TEXT DEFAULT '', cover_url TEXT DEFAULT '', quote TEXT NOT NULL,
                user_note TEXT DEFAULT '', choice_trail_json TEXT DEFAULT '[]', ending_excerpt TEXT DEFAULT '',
                stage_count INTEGER DEFAULT 1, poster_style TEXT DEFAULT 'xuan',
                likes_count INTEGER DEFAULT 0, replays_count INTEGER DEFAULT 0,
                status TEXT DEFAULT 'published', created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE INDEX idx_community_posts_status_created ON community_posts(status, created_at DESC);
            CREATE TABLE community_likes (
                post_id TEXT NOT NULL, actor_key TEXT NOT NULL, created_at TEXT NOT NULL,
                PRIMARY KEY (post_id, actor_key)
            );
        """)
        conn.execute(
            """
            INSERT INTO community_posts (
                post_id, run_id, author_anon_token, author_nickname, title, genre, genre_label, quote,
                choice_trail_json, ending_excerpt, stage_count, likes_count, created_at, updated_at
            ) VALUES ('legacy-post', ?, 'author-a', '老旅人', '旧海报', 'realistic', '都市·现实', '旧判词',
                ?, ?, 2, 1, ?, ?)
            """,
            (
                run_id, json.dumps(["先听对方说完"]), excerpt, shared_at.isoformat(),
                max(shared_at, run.updated_at).isoformat(),
            ),
        )
        conn.execute(
            "INSERT INTO community_likes VALUES ('legacy-post', 'a:visitor', ?)", (shared_at.isoformat(),),
        )

    current_actor["actor"] = Actor(anon_token="visitor")
    detail = client.get("/api/v2/community/posts/legacy-post")
    assert detail.status_code == 200
    post, story = detail.json()["post"], detail.json()["story"]
    assert post["quote"] == "旧判词"
    assert post["ending_excerpt"] == excerpt
    assert post["liked_by_me"] is True
    if changed_since_share:
        assert story is None
    else:
        assert story["chapters"][-1]["narrative"] == excerpt

    current_actor["actor"] = Actor(anon_token="author-a")
    card = client.get(f"/api/v2/stories/{run_id}/share-card").json()["share_card"]
    if changed_since_share:
        assert card["share_post_id"] != "legacy-post"
    else:
        assert card["share_post_id"] == "legacy-post"
    assert client.get("/api/v2/community/posts/legacy-post").json()["story"] == story
