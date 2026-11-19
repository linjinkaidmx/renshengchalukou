from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app
from app.skill_runtime import SkillRuntime
from app.store import JsonRunStore


def make_client(tmp_path):
    data_dir = tmp_path / "backend-data"
    runtime = SkillRuntime(data_dir=data_dir)
    store = JsonRunStore(data_dir)
    app = create_app(runtime=runtime, store=store)
    return TestClient(app), store


def valid_answers():
    return {
        "topicTags": ["career_change"],
        "random": False,
        "durationTier": "standard",
        "primaryGenre": "growth",
        "secondaryGenre": None,
        "unlimitedGenre": False,
        "genderPreference": "no_preference",
        "requiredCharacterTags": [],
        "excludedCharacterTags": [],
        "requiredEventTags": [],
        "excludedEventTags": [],
        "q4Skipped": True,
    }


def valid_intent():
    return {
        "schema_version": "story-weaver.intent.v1",
        "entry_mode": "guided",
        "topic_tags": ["career_change"],
        "genre_tags": ["growth"],
        "duration_tier": "standard",
        "target_minutes": [10, 15],
        "target_decisions": [4, 5],
        "protagonist_gender_preference": "no_preference",
        "required_character_tags": [],
        "excluded_character_tags": [],
        "required_event_tags": [],
        "excluded_event_tags": [],
    }


def test_startup_and_cards_execute_the_installed_skill(tmp_path):
    client, _ = make_client(tmp_path)
    with client:
        health = client.get("/health")
        assert health.status_code == 200
        health_body = health.json()
        assert health_body["engine"] == "story-weaver-python-skill"
        assert health_body["playable_opening_available"] is False
        assert health_body["startup_skill_execution"]["command"] == "cards"
        assert health_body["startup_skill_execution"]["exit_code"] == 0

        response = client.get("/api/v1/story-weaver/intent-cards")
        assert response.status_code == 200
        assert response.headers["x-story-weaver-engine"] == "story-weaver-python-skill"
        body = response.json()
        assert body["skill_execution"]["command"] == "cards"
        assert body["skill_execution"]["script_path"].endswith("story_weaver.py")
        assert body["playable_opening_available"] is False
        assert len(body["cards"]) == 4
        assert body["cards"][0]["options"] == []
        assert body["cards"][2]["options"] == []


def test_intent_validation_is_a_real_skill_invocation(tmp_path):
    client, _ = make_client(tmp_path)
    with client:
        response = client.post("/api/v1/story-weaver/intent/validate", json={"answers": valid_answers()})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["valid"] is True
        assert body["intent"]["schema_version"] == "story-weaver.intent.v1"
        assert body["playable_opening_available"] is False
        assert body["validation_scope"] == "schema_and_taxonomy_only"
        assert body["skill_execution"]["command"] == "intent"
        assert body["skill_execution"]["exit_code"] == 0
        assert body["skill_execution"]["script_path"].endswith("story_weaver.py")


def test_empty_approved_catalog_returns_no_playable_openings(tmp_path):
    client, _ = make_client(tmp_path)
    with client:
        response = client.post("/api/v1/story-weaver/openings/search", json={"intent": valid_intent()})
        assert response.status_code == 200
        body = response.json()
        assert body["candidates"] == []
        assert body["playable_opening_available"] is False
        assert "已授权审核" in body["notice"]
        assert body["skill_execution"]["command"] == "cards"
        assert body["skill_execution"]["exit_code"] == 0


def test_real_opening_confirmation_is_blocked_by_the_skill_gate(tmp_path):
    client, store = make_client(tmp_path)
    with client:
        created = client.post("/api/v1/stories", json={"intent": valid_intent()})
        assert created.status_code == 201, created.text
        run = created.json()["run"]
        assert run["mode"] == "api"
        assert run["status"] == "intent"
        assert created.json()["skill_execution"]["command"] == "intent"

        blocked = client.post(f"/api/v1/stories/{run['run_id']}/openings/not-approved-fragment/confirm")
        assert blocked.status_code == 409
        body = blocked.json()
        assert body["error_code"] == "NO_PLAYABLE_OPENING"
        assert body["playable_opening_available"] is False
        assert body["skill_execution"]["command"] == "cards"
        assert body["skill_execution"]["exit_code"] == 0

        persisted = store.get(run["run_id"])
        assert persisted["status"] == "intent"
        assert persisted["branch_tree"] is None


def test_demo_route_is_only_a_synthetic_test_fixture(tmp_path):
    client, store = make_client(tmp_path)
    with client:
        before = client.get("/api/v1/stories").json()["runs"]
        response = client.post("/api/v1/story-weaver/demo-route")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["mode"] == "synthetic_test"
        assert body["test_only"] is True
        assert body["synthetic_test"] is True
        assert body["skill_execution"]["command"] == "demo-route"
        assert body["skill_execution"]["exit_code"] == 0
        after = client.get("/api/v1/stories").json()["runs"]
        assert after == before
        assert store.list() == []


def test_branch_tree_requires_a_skill_confirmed_opening(tmp_path):
    client, _ = make_client(tmp_path)
    with client:
        created = client.post("/api/v1/stories", json={"intent": valid_intent()}).json()["run"]
        response = client.get(f"/api/v1/stories/{created['run_id']}/branch-tree")
        assert response.status_code == 409
        assert response.json()["error_code"] == "BRANCH_TREE_NOT_READY"


def test_material_search_keeps_candidates_out_of_the_approved_catalog(tmp_path, monkeypatch):
    client, _ = make_client(tmp_path)
    candidate = {
        "source_id": "zhihu:pending-1",
        "source_type": "zhihu",
        "content_id": "pending-1",
        "title": "检索候选",
        "url": "https://www.zhihu.com/question/1/answer/1",
        "search_summary": "仅搜索摘要",
        "full_text_status": "summary_only",
        "source_verified": False,
        "author_permission_status": "pending",
        "human_review_status": "pending",
        "privacy_review_status": "pending",
        "publish_status": "draft",
        "withdrawn": False,
        "evidence_anchors": [],
        "playable": False,
    }

    def fake_search(intent, count):
        assert intent["schema_version"] == "story-weaver.intent.v1"
        assert count == 5
        return {
            "schema_version": "story-weaver.retrieval-candidates.v1",
            "queries": ["职业转型真实经历"],
            "count_per_query": count,
            "candidate_count": 1,
            "candidates": [candidate],
            "notice": "候选素材待授权和审核",
        }, {
            "command": "search",
            "exit_code": 0,
            "script_path": str(service.runtime.script_path),
            "call_id": "test-search-call",
        }

    with client:
        service = client.app.state.service
        monkeypatch.setattr(service.runtime, "search_materials", fake_search)
        response = client.post(
            "/api/v1/story-weaver/materials/search",
            json={"intent": valid_intent(), "count": 5},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["candidate_count"] == 1
        assert body["candidates"][0]["full_text_status"] == "summary_only"
        assert body["candidates"][0]["author_permission_status"] == "pending"
        assert body["skill_execution"]["call_id"] == "test-search-call"
        assert "不会进入正式可玩素材库" in body["notice"]
        assert Path(body["candidate_queue_path"]).exists()
        catalog = service.runtime.read_catalog()
        assert catalog["sources"] == []
        assert catalog["fragments"] == []

def test_fastapi_bridge_writes_real_skill_execution_audit(tmp_path, monkeypatch):
    audit_path = tmp_path / "skill-execution.jsonl"
    monkeypatch.setenv("STORY_WEAVER_AUDIT_LOG", str(audit_path))
    client, _ = make_client(tmp_path)

    with client:
        response = client.get("/api/v1/story-weaver/intent-cards")
        assert response.status_code == 200
        assert response.headers["x-story-weaver-engine"] == "story-weaver-python-skill"
        execution = response.json()["skill_execution"]
        assert execution["engine"] == "story-weaver-python-skill"
        assert execution["command"] == "cards"
        assert execution["exit_code"] == 0
        assert execution["script_path"].endswith("story_weaver.py")
        assert execution["call_id"].startswith("sw-")

    records = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
    assert len(records) >= 2
    assert all(record["event"] == "skill_call_completed" for record in records)
    assert all(record["engine"] == "story-weaver-python-skill" for record in records)
    assert all(record["script_path"].endswith("story_weaver.py") for record in records)
    assert {record["command"] for record in records} == {"cards"}
    assert all(record["exit_code"] == 0 for record in records)
    assert all("answers" not in record and "api_key" not in record for record in records)


def test_story_weaver_rejects_custom_choice_payload_before_story_mutation(tmp_path):
    client, _ = make_client(tmp_path)
    with client:
        response = client.post(
            "/api/v1/stories/run-not-used/nodes/node-not-used/choose",
            json={"choice_id": "custom", "custom_text": "临时编一个行动"},
        )
        assert response.status_code == 422
        assert response.json()["detail"]["error_code"] == "CUSTOM_CHOICE_FORBIDDEN"

def test_v42_conversation_sse_uses_real_event_delimiters(tmp_path, monkeypatch):
    class FakeZhidaGuidedRuntime:
        def __init__(self, tool_router, *, max_turns=None, event_callback=None):
            self.event_callback = event_callback

        def run_guided_turn(self, payload):
            self.event_callback({"event": "status", "phase": "thinking"})
            self.event_callback({"event": "done", "result": {"action": "needs_input"}})

        def close(self):
            return None

    monkeypatch.setattr("app.main.ZhidaGuidedAgentRuntime", FakeZhidaGuidedRuntime)
    client, _ = make_client(tmp_path)
    with client:
        response = client.post(
            "/api/v1/agent/conversation/turn/stream",
            json={"messages": [{"role": "user", "content": "我想体验创业。"}]},
        )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert 'event: status\ndata: {"phase":"starting"}\n\n' in response.text
    assert 'event: status\ndata: {"phase": "thinking"}\n\n' in response.text
    assert 'event: done\ndata: {"result": {"action": "needs_input"}}\n\n' in response.text
    assert r"event: status\ndata" not in response.text
