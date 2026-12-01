from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common import deps as api
from app.modules import api_v2_router
from app.modules.community.repository import CommunityStore
from app.modules.auth.service import Actor, get_actor
from app.modules.story.service import MainAgent
from app.modules.story.models import Choice, Intent, StoryNode, VisualAsset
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


def test_community_publish_browse_like_replay_and_delete(monkeypatch, tmp_path) -> None:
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
    client = TestClient(app)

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

    # 3. 同一 run_id 重复发布幂等覆盖，不重复建帖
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


def test_unlisted_qr_share_link_serves_full_story_and_stays_off_square(monkeypatch, tmp_path) -> None:
    db_path = tmp_path / "share_full_story.db"
    run_store = StoryRunStore(db_path)
    community_store = CommunityStore(db_path)
    agent = MainAgent(enable_prefetch=False, on_run_mutated=run_store.save_async)

    monkeypatch.setattr(api, "_RUNS", run_store)
    monkeypatch.setattr(api, "_COMMUNITY", community_store)
    monkeypatch.setattr(api, "_AGENT", agent)
    monkeypatch.setattr(api, "_OPEN_JOBS", {})

    current_actor = {"actor": Actor(anon_token="author-qr")}
    app = FastAPI()
    app.include_router(api_v2_router)
    app.dependency_overrides[get_actor] = lambda: current_actor["actor"]
    client = TestClient(app)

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

    # 3. 陌生访客扫码访问 share_post_id，可直接拿到完整故事正文（序章 + 第1幕 + 终章 + 原选项）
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
    assert len(story["chapters"]) == 2
    assert "推开旧木门" in story["chapters"][0]["narrative"]
    assert story["chapters"][0]["choices"][0]["label"] == "先听对方说完"
    assert "新的回声" in story["chapters"][1]["narrative"]

    # 4. 作者随后正式发布到社区广场，沿用同一个 post_id 并转为 published
    current_actor["actor"] = Actor(anon_token="author-qr")
    pub_resp = client.post(
        "/api/v2/community/posts",
        json={"run_id": run_id, "user_note": "正式投到广场", "poster_style": "cinema"},
    )
    assert pub_resp.status_code == 200
    assert pub_resp.json()["post"]["post_id"] == share_post_id
    assert pub_resp.json()["post"]["status"] == "published"
    assert client.get("/api/v2/community/posts").json()["total"] == 1
