"""V2 story ownership regression: two independent browsers, no external API credentials."""
from __future__ import annotations

import hashlib

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.common import deps as core_api
from app.modules import api_v2_router


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.setenv("AUTH_MODE", "mock")
    monkeypatch.setenv("STRICT_LLM", "false")
    monkeypatch.setenv("ENABLE_ZHIHU_CLI", "false")
    monkeypatch.setenv("ENABLE_WEB_FALLBACK", "false")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "")
    monkeypatch.setenv("ARK_API_KEY", "")
    test_app = FastAPI()
    test_app.include_router(api_v2_router)
    return test_app


async def create_story(client: AsyncClient, **extras):
    resp = await client.post(
        "/api/v2/stories",
        json={"intent": {"situation": "毕业后要不要转行", "duration_estimate": "5分钟"}, **extras},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["run"]


@pytest.mark.asyncio
async def test_guest_identity_cannot_be_forged_or_shared_by_run_id(app):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as alice, \
            AsyncClient(transport=transport, base_url="http://testserver") as bob:
        run = await create_story(alice, user_id="victim-user", anon_token="forged-token")
        rid = run["run_id"]
        assert run["user_id"] is None
        assert run["anon_token"] != "forged-token"
        assert "lks_anon" in alice.cookies
        assert run["anon_token"] == hashlib.sha256(alice.cookies["lks_anon"].encode()).hexdigest()

        assert [r["run_id"] for r in (await alice.get("/api/v2/stories")).json()["runs"]] == [rid]
        assert (await bob.get("/api/v2/stories")).json()["runs"] == []

        requests = [
            ("GET", f"/api/v2/stories/{rid}", None),
            ("GET", f"/api/v2/stories/{rid}/blueprint", None),
            ("GET", f"/api/v2/stories/{rid}/tree", None),
            ("GET", f"/api/v2/stories/{rid}/history", None),
            ("GET", f"/api/v2/stories/{rid}/ledger", None),
            ("GET", f"/api/v2/stories/{rid}/nodes/notfound", None),
            ("GET", f"/api/v2/stories/{rid}/minigame-sessions/notfound", None),
            ("POST", f"/api/v2/stories/{rid}/opening", {}),
            ("POST", f"/api/v2/stories/{rid}/openings", {}),
            ("POST", f"/api/v2/stories/{rid}/openings/any/confirm", {}),
            ("POST", f"/api/v2/stories/{rid}/openings/any/confirm/stream", {}),
            ("POST", f"/api/v2/stories/{rid}/quick-open/stream", {}),
            ("POST", f"/api/v2/stories/{rid}/nodes/any/choose", {"choice_id": "c1"}),
            ("POST", f"/api/v2/stories/{rid}/nodes/any/choose/stream", {"choice_id": "c1", "request_id": "x"}),
            ("POST", f"/api/v2/stories/{rid}/nodes/any/choices/c1/minigame/start", {}),
            ("POST", f"/api/v2/stories/{rid}/minigame-sessions/any/complete", {}),
            ("POST", f"/api/v2/stories/{rid}/rewind", {}),
            ("POST", f"/api/v2/stories/{rid}/finish", {}),
            ("PATCH", f"/api/v2/stories/{rid}/characters/any/voice", {"voice_id": "x"}),
            ("DELETE", f"/api/v2/stories/{rid}", None),
        ]
        for method, path, data in requests:
            resp = await bob.request(method, path, json=data)
            assert resp.status_code == 403, (method, path, resp.status_code, resp.text)
        assert (await alice.get(f"/api/v2/stories/{rid}")).status_code == 200
        # Explicitly verify no unauthorized write changed its stored version.
        assert core_api._RUNS.get(rid).version == run["version"]


@pytest.mark.asyncio
async def test_mock_login_claims_only_own_guest_runs_and_logout_rotates(app):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as alice, \
            AsyncClient(transport=transport, base_url="http://testserver") as bob:
        mine = await create_story(alice)
        other = await create_story(bob)
        my_rid, other_rid = mine["run_id"], other["run_id"]

        a = await alice.post("/api/v2/auth/mock-login", json={"nickname": "same-name"})
        b = await bob.post("/api/v2/auth/mock-login", json={"nickname": "same-name"})
        assert a.status_code == b.status_code == 200
        assert a.json()["claimed_runs_count"] == b.json()["claimed_runs_count"] == 1
        assert a.json()["user"]["id"] != b.json()["user"]["id"]
        assert "lks_sid" in alice.cookies and "lks_sid" in bob.cookies
        assert (await alice.get("/api/v2/auth/me")).json()["authenticated"]
        assert (await bob.get("/api/v2/stories")).json()["runs"][0]["run_id"] == other_rid
        assert (await alice.get(f"/api/v2/stories/{other_rid}")).status_code == 403
        assert (await bob.post(f"/api/v2/stories/{my_rid}/rewind", json={})).status_code == 403
        my_new = await create_story(alice, user_id=b.json()["user"]["id"])
        assert my_new["user_id"] == a.json()["user"]["id"]
        assert (await bob.get(f"/api/v2/stories/{my_new['run_id']}")).status_code == 403

        before_cookie = alice.cookies["lks_anon"]
        assert (await alice.post("/api/v2/auth/logout")).status_code == 200
        assert "lks_sid" not in alice.cookies
        assert alice.cookies["lks_anon"] != before_cookie
        assert (await alice.get(f"/api/v2/stories/{my_rid}")).status_code == 403
        assert (await alice.get("/api/v2/stories")).json()["runs"] == []


@pytest.mark.asyncio
async def test_mock_relogin_recovers_the_same_account_and_guest_game_records(app):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as player, \
            AsyncClient(transport=transport, base_url="http://testserver") as other:
        run = await create_story(player)
        start = await player.post("/api/v2/minigames/preview/start", json={"game_type": "gold_grapple"})
        session = start.json()["session"]
        submit = f"/api/v2/minigames/preview/{session['session_id']}/submit"
        payload = {"answer": {"caught_ids": [], "elapsed_ms": 0}}
        assert (await other.post(submit, json=payload)).status_code == 403
        guest = (await player.get("/api/v2/minigames/records")).json()["records"][0]
        assert (guest["play_count"], guest["pass_count"], guest["best_score"]) == (1, 0, None)
        login = (await player.post("/api/v2/auth/mock-login", json={"nickname": "旅人"})).json()
        user_id = login["user"]["id"]
        code = login["mock_login_code"]
        assert login["claimed_runs_count"] == 1
        items = session["challenge_payload"]["items"]
        payload["answer"]["caught_ids"] = [item["id"] for item in items if item["value"] > 0]
        score = sum(item["value"] for item in items if item["value"] > 0)
        settled = await player.post(submit, json=payload)
        assert settled.json()["session"]["result"] == "passed"
        assert (await player.post(submit, json=payload)).status_code == 404

        # Lower scores and abandoned attempts cannot erase the verified personal best.
        await player.post("/api/v2/minigames/preview/start", json={"game_type": "gold_grapple"})
        again = (await player.post("/api/v2/minigames/preview/start", json={"game_type": "gold_grapple"})).json()["session"]
        await player.post(f"/api/v2/minigames/preview/{again['session_id']}/submit",
                          json={"answer": {"caught_ids": [], "elapsed_ms": 0}})
        await player.post("/api/v2/auth/logout")
        assert (await player.get("/api/v2/stories")).json()["runs"] == []
        assert (await player.get("/api/v2/minigames/records")).json()["records"] == []
        relogin = (await player.post("/api/v2/auth/mock-login", json={"nickname": "旅人"})).json()
        assert relogin["user"]["id"] == user_id

        assert (await other.post("/api/v2/auth/mock-login", json={"login_code": "invalid"})).status_code == 401
        assert (await other.post("/api/v2/auth/mock-login", json={"login_code": code})).json()["user"]["id"] == user_id
        for client in (player, other):
            assert (await client.get("/api/v2/stories")).json()["runs"][0]["run_id"] == run["run_id"]
            record = (await client.get("/api/v2/minigames/records")).json()["records"][0]
            assert (record["game_type"], record["play_count"], record["pass_count"], record["best_score"]) == (
                "gold_grapple", 3, 1, score
            )
            assert record["last_played_at"] >= guest["last_played_at"]


@pytest.mark.asyncio
async def test_legacy_ownerless_runs_are_not_public(app):
    from app.modules.story.models import StoryRun
    core_api._RUNS.save(StoryRun(run_id="legacy-unowned"))
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        assert (await client.get("/api/v2/stories")).json()["runs"] == []
        assert (await client.get("/api/v2/stories/legacy-unowned")).status_code == 403


@pytest.mark.asyncio
async def test_mock_login_not_exposed_outside_dev(app, monkeypatch):
    monkeypatch.setenv("APP_ENV", "prod")
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post("/api/v2/auth/mock-login", json={"nickname": "x"})
        assert resp.status_code == 404
        status = (await client.get("/api/v2/auth/me?show_mock_code=true")).json()
        assert not status["mock_login_available"] and "mock_login_code" not in status


@pytest.mark.asyncio
async def test_five_choices_completion_restart_and_branch_revisit(app, monkeypatch):
    """Drive the real v2 HTTP engine, persist 5 choices, reload and revisit a branch."""
    from app.modules.story.service import MainAgent
    from app.modules.story.repository import StoryRunStore

    monkeypatch.setenv("V2_ENABLE_PREFETCH", "false")
    monkeypatch.setattr(
        core_api, "_AGENT",
        MainAgent(enable_prefetch=False, on_run_mutated=core_api._RUNS.save_async),
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        run = await create_story(client)
        rid = run["run_id"]
        assert (await client.get(f"/api/v2/stories/{rid}")).json()["fast_open"] is False
        openings_resp = await client.post(f"/api/v2/stories/{rid}/openings")
        assert openings_resp.status_code == 200, openings_resp.text
        openings = openings_resp.json()["candidates"]
        assert len(openings) == 3
        confirm = await client.post(
            f"/api/v2/stories/{rid}/openings/{openings[0]['opening_id']}/confirm"
        )
        assert confirm.status_code == 200, confirm.text
        current = confirm.json()["root"]
        root_id = current["node_id"]
        root_other_choice = current["choices"][1]["choice_id"]
        assert current["source_refs"], "opening needs material trace or explicit AI trace"

        count = 0
        while not current["is_ending"] and count < 7:
            assert current["choices"]
            resp = await client.post(
                f"/api/v2/stories/{rid}/nodes/{current['node_id']}/choose",
                json={"choice_id": current["choices"][0]["choice_id"]},
            )
            assert resp.status_code == 200, resp.text
            count += 1
            current = resp.json()["node"]

        assert count == 4
        assert current["is_ending"]
        detail = await client.get(f"/api/v2/stories/{rid}")
        assert detail.status_code == 200
        assert detail.json()["run"]["status"] == "completed"
        assert detail.json()["run"]["sources"]
        assert (await client.get(f"/api/v2/stories/{rid}/tree")).status_code == 200
        history = (await client.get(f"/api/v2/stories/{rid}/history")).json()["history"]
        assert len(history) == 5

        # A new store instance, not the in-memory cache, must recover the finished run.
        restored = StoryRunStore(core_api._RUNS.db_path).get(rid)
        assert restored is not None and restored.status == "completed"
        assert len(restored.tree.path_to(restored.tree.current_node_id)) == 5
        assert restored.sources
        assert restored.tree.nodes[root_id].source_refs

        rewind = await client.post(
            f"/api/v2/stories/{rid}/rewind", json={"target_node_id": root_id}
        )
        assert rewind.status_code == 200, rewind.text
        assert rewind.json()["node"]["node_id"] == root_id
        assert (await client.get(f"/api/v2/stories/{rid}")).json()["run"]["status"] == "running"
        alternative = await client.post(
            f"/api/v2/stories/{rid}/nodes/{root_id}/choose",
            json={"choice_id": root_other_choice},
        )
        assert alternative.status_code == 200, alternative.text
        assert alternative.json()["node"]["node_id"] != history[1]["node_id"]
        assert (await client.get(f"/api/v2/stories/{rid}/history")).status_code == 200


@pytest.mark.asyncio
async def test_stream_choice_api_duplicate_and_rewind(app, monkeypatch):
    import asyncio
    import json
    from app.modules.story.service import MainAgent
    from app.modules.story.repository import StoryRunStore

    monkeypatch.setattr(core_api, "_AGENT",
        MainAgent(enable_prefetch=False, on_run_mutated=core_api._RUNS.save_async))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        rid = (await create_story(client))["run_id"]
        openings = (await client.post(f"/api/v2/stories/{rid}/openings")).json()["candidates"]
        root = (await client.post(f"/api/v2/stories/{rid}/openings/{openings[0]['opening_id']}/confirm")).json()["root"]
        endpoint = f"/api/v2/stories/{rid}/nodes/{root['node_id']}/choose/stream"
        payload = {"choice_id": root["choices"][0]["choice_id"], "request_id": "same", "navigation_epoch": 0}

        def done(resp):
            assert resp.status_code == 200, resp.text
            for block in resp.text.strip().split("\n\n"):
                if block.startswith("event: done"):
                    return json.loads(next(x[6:] for x in block.splitlines() if x.startswith("data: ")))
            pytest.fail(resp.text)

        a, b = await asyncio.gather(client.post(endpoint, json=payload), client.post(endpoint, json=payload))
        first = done(a)["node"]["node_id"]
        assert done(b)["node"]["node_id"] == first
        restored = StoryRunStore(core_api._RUNS.db_path).get(rid)
        assert restored.choice_receipts["same"]["node_id"] == first
        resp = await client.post(f"/api/v2/stories/{rid}/rewind", json={"target_node_id":root["node_id"]})
        assert resp.status_code == 200
        assert "STALE_NODE" in (await client.post(endpoint, json=payload)).text
        payload.update(request_id="after-rewind", navigation_epoch=1)
        assert done(await client.post(endpoint, json=payload))["node"]["node_id"] == first


@pytest.mark.asyncio
async def test_owner_can_delete_story_and_cannot_delete_others(app):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as alice, \
            AsyncClient(transport=transport, base_url="http://testserver") as bob:
        mine = await create_story(alice)
        other = await create_story(bob)
        my_rid, other_rid = mine["run_id"], other["run_id"]

        # 非本人不可删
        assert (await alice.delete(f"/api/v2/stories/{other_rid}")).status_code == 403
        # 本人可删
        del_resp = await alice.delete(f"/api/v2/stories/{my_rid}")
        assert del_resp.status_code == 200, del_resp.text
        assert del_resp.json() == {"deleted": True, "run_id": my_rid}
        assert [r["run_id"] for r in (await alice.get("/api/v2/stories")).json()["runs"]] == []
        # 删除后再次查询或删除均返回 404
        assert (await alice.get(f"/api/v2/stories/{my_rid}")).status_code == 404
        assert (await alice.delete(f"/api/v2/stories/{my_rid}")).status_code == 404
