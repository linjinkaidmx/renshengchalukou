from __future__ import annotations

import json

import httpx
import pytest

from app.story_weaver_agent.agent_runtime import AgentRuntimeError, ZhidaAgentRuntime, ZhidaGuidedAgentRuntime
from app.story_weaver_agent.service import StoryWeaverService
from app.story_weaver_agent.skill_runtime import SkillRuntime
from app.story_weaver_agent.store import JsonRunStore
from app.story_weaver_agent.tool_router import StoryWeaverToolRouter


def make_router(tmp_path):
    data_dir = tmp_path / "backend-data"
    runtime = SkillRuntime(data_dir=data_dir)
    store = JsonRunStore(data_dir)
    service = StoryWeaverService(runtime, store)
    router = StoryWeaverToolRouter(service, tmp_path / "agent-tools")
    return runtime, service, router


def test_zhida_requires_backend_access_secret(tmp_path):
    _, _, router = make_router(tmp_path)
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(500)))
    runtime = ZhidaAgentRuntime(router, provider="zhida", access_secret="", http_client=client)
    try:
        with pytest.raises(AgentRuntimeError) as error:
            runtime.quota()
        assert error.value.error_code == "ZHIHU_ACCESS_SECRET_MISSING"
        assert error.value.status_code == 503
    finally:
        client.close()


def test_zhida_chat_uses_official_request_shape_and_backend_headers(tmp_path):
    _, _, router = make_router(tmp_path)
    seen = {}

    def handler(request: httpx.Request):
        seen["url"] = str(request.url)
        seen["authorization"] = request.headers.get("Authorization")
        seen["timestamp"] = request.headers.get("X-Request-Timestamp")
        seen["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "id": "zhida-test",
                "model": "zhida-agent",
                "choices": [{
                    "message": {"role": "assistant", "content": '{"type":"final","result":{}}'},
                    "finish_reason": "stop",
                }],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    runtime = ZhidaAgentRuntime(router, provider="zhida", access_secret="test-secret", http_client=client)
    try:
        result = runtime._chat([{"role": "user", "content": "只返回 JSON"}])
    finally:
        client.close()

    assert seen["url"] == "https://developer.zhihu.com/v1/chat/completions"
    assert seen["authorization"] == "Bearer test-secret"
    assert seen["timestamp"].isdigit()
    assert seen["body"]["model"] == "zhida-fast-1p5"
    assert seen["body"]["stream"] is False
    assert seen["body"]["messages"] == [{"role": "user", "content": "只返回 JSON"}]
    assert result["content"].startswith('{"type":"final"')
    assert runtime.request_trace[0]["ok"] is True


def test_zhida_quota_uses_official_quota_endpoint(tmp_path):
    _, _, router = make_router(tmp_path)
    seen = {}

    def handler(request: httpx.Request):
        seen["url"] = str(request.url)
        seen["authorization"] = request.headers.get("Authorization")
        return httpx.Response(
            200,
            json={
                "Code": 0,
                "Message": "success",
                "Data": [
                    {"APIID": "zhida_openai", "RemainingQuota": 100},
                    {"APIID": "zhihu_search", "RemainingQuota": 50},
                ],
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    runtime = ZhidaAgentRuntime(router, provider="zhida", access_secret="test-secret", http_client=client)
    try:
        result = runtime.quota()
    finally:
        client.close()

    assert seen["url"].startswith("https://developer.zhihu.com/api/v1/quota?")
    assert "APIIDs=zhida_openai%2Czhihu_search" in seen["url"]
    assert seen["authorization"] == "Bearer test-secret"
    assert {item["APIID"] for item in result["data"]} == {"zhida_openai", "zhihu_search"}


def test_zhida_agent_returns_skill_gated_result_after_real_python_tools(tmp_path, monkeypatch):
    _, service, router = make_router(tmp_path)
    search_candidate = {
        "source_id": "zhihu:pending-test",
        "source_type": "zhihu",
        "content_id": "pending-test",
        "title": "测试候选",
        "url": "https://www.zhihu.com/question/1/answer/1",
        "search_summary": "候选摘要，不是正式可玩故事",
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
            "candidates": [search_candidate],
            "notice": "候选素材待授权和审核",
        }, {
            "command": "search",
            "exit_code": 0,
            "script_path": str(service.runtime.script_path),
            "call_id": "fake-search-test",
        }

    monkeypatch.setattr(service.runtime, "search_materials", fake_search)

    actions = [
        {"type": "tool_call", "tool": "get_intent_cards", "arguments": {}},
        {"type": "tool_call", "tool": "validate_intent", "arguments": {}},
        {"type": "tool_call", "tool": "search_story_materials", "arguments": {"count": 5}},
        {"type": "tool_call", "tool": "build_story_openings", "arguments": {}},
        {"type": "final", "result": {"summary": "已完成检索与正式素材门禁判断。"}},
    ]
    calls = {"count": 0}

    def handler(request: httpx.Request):
        body = json.loads(request.content.decode("utf-8"))
        assert all(item["role"] in {"user", "assistant"} for item in body["messages"])
        if calls["count"] > 0:
            assert any("真实 Story Weaver 工具执行结果 JSON" in item["content"]
                       for item in body["messages"] if item["role"] == "user")
        action = actions[calls["count"]]
        calls["count"] += 1
        return httpx.Response(
            200,
            json={
                "id": f"zhida-loop-{calls['count']}",
                "model": "zhida-agent",
                "choices": [{
                    "message": {"role": "assistant", "content": json.dumps(action, ensure_ascii=False)},
                    "finish_reason": "stop",
                }],
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    runtime = ZhidaAgentRuntime(
        router,
        provider="zhida",
        access_secret="test-secret",
        http_client=client,
        trace_path=tmp_path / "zhida-agent-runtime.jsonl",
    )
    intent = {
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
    try:
        result = runtime.run_story_test(intent)
    finally:
        client.close()

    assert calls["count"] == 5
    assert result["ok"] is True
    assert result["provider"] == "zhida"
    assert result["structured_result"]["status"] == "blocked_no_approved_opening"
    assert result["structured_result"]["story"] is None
    assert result["structured_result"]["source_screening"]["candidate_count"] == 1
    assert result["structured_result"]["opening_screening"]["playable_opening_available"] is False
    assert [item["tool"] for item in result["tool_trace"]] == [
        "get_intent_cards",
        "validate_intent",
        "search_story_materials",
        "build_story_openings",
    ]
    assert (tmp_path / "zhida-agent-runtime.jsonl").exists()


def test_v42_guided_runtime_uses_direct_zhida_http_and_dynamic_question(tmp_path, monkeypatch):
    _, service, router = make_router(tmp_path)
    monkeypatch.setenv("AI_PROVIDER", "zhida")
    monkeypatch.setenv("ZHIHU_ACCESS_SECRET", "test-guided-secret")
    monkeypatch.delenv("ZHIHU_ZHIDA_MODEL", raising=False)
    tables, _ = service.runtime.dynamic_call("empty_three_tables")
    tables["user_collection"]["story_theme"] = ["创业"]
    actions = [{
        "type": "ask_user",
        "question_text": "你最想了解辞职创业前的哪一个关键选择？",
        "target_information": ["decision_point"],
        "internal_reason": "明确核心选择可以提升检索相关性。",
        "three_tables": tables,
    }]
    seen = []

    def handler(request: httpx.Request):
        body = json.loads(request.content.decode("utf-8"))
        seen.append({
            "url": str(request.url),
            "authorization": request.headers.get("Authorization"),
            "timestamp": request.headers.get("X-Request-Timestamp"),
            "body": body,
        })
        action = actions[len(seen) - 1]
        return httpx.Response(
            200,
            json={
                "id": f"zhida-guided-{len(seen)}",
                "model": "zhida-fast-1p5",
                "choices": [{
                    "message": {"role": "assistant", "content": json.dumps(action, ensure_ascii=False)},
                    "finish_reason": "stop",
                }],
            },
        )

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    trace_path = tmp_path / "zhida-guided-runtime.jsonl"
    agent = ZhidaGuidedAgentRuntime(router, http_client=http_client, trace_path=trace_path)
    try:
        result = agent.run_guided_turn({
            "messages": [{"role": "user", "content": "我想体验创业。"}],
            "three_tables": tables,
        })
    finally:
        agent.close()
        http_client.close()

    assert len(seen) == 1
    assert seen[0]["url"] == "https://developer.zhihu.com/v1/chat/completions"
    assert seen[0]["authorization"] == "Bearer test-guided-secret"
    assert seen[0]["timestamp"].isdigit()
    assert seen[0]["body"]["model"] == "zhida-fast-1p5"
    assert seen[0]["body"]["stream"] is False
    context = json.loads(seen[0]["body"]["messages"][-1]["content"])
    assert context["latest_user_message"] == "我想体验创业。"
    assert result["action"] == "ask_user"
    assert result["question_count"] == 1
    assert result["target_information"] == ["decision_point"]
    assert result["intent"]["schema_version"] == "life-crossroads.intent.v1"
    assert "validate_three_tables" in [item["tool"] for item in result["tool_trace"]]
    assert "test-guided-secret" not in trace_path.read_text(encoding="utf-8")


def test_v42_guided_runtime_model_is_configurable_from_backend_environment(tmp_path, monkeypatch):
    _, _, router = make_router(tmp_path)
    monkeypatch.setenv("AI_PROVIDER", "zhida")
    monkeypatch.setenv("ZHIHU_ACCESS_SECRET", "test-secret")
    monkeypatch.setenv("ZHIHU_ZHIDA_MODEL", "zhida-thinking-1p5")
    http_client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={})))
    agent = ZhidaGuidedAgentRuntime(router, http_client=http_client)
    try:
        assert agent.provider == "zhida"
        assert agent.model == "zhida-thinking-1p5"
        status = ZhidaGuidedAgentRuntime.provider_status()
        assert status["provider"] == "zhida"
        assert status["model"] == "zhida-thinking-1p5"
        assert status["secret_present"] is True
        assert "test-secret" not in json.dumps(status)
    finally:
        agent.close()
        http_client.close()


def test_v42_direct_http_runs_search_plan_and_summary_fulltext_gate(tmp_path, monkeypatch):
    _, service, router = make_router(tmp_path)
    monkeypatch.setenv("AI_PROVIDER", "zhida")
    monkeypatch.setenv("ZHIHU_ACCESS_SECRET", "test-v42-secret")
    monkeypatch.delenv("ZHIHU_ZHIDA_MODEL", raising=False)
    tables, _ = service.runtime.dynamic_call("empty_three_tables")
    tables["user_collection"]["story_theme"] = ["创业"]
    tables["user_collection"]["situation"] = ["从打工转向创业"]
    tables["user_collection"]["decision_point"] = ["是否辞职创业"]

    candidate = {
        "source_id": "zhihu:answer-v42",
        "content_id": "answer-v42",
        "title": "我辞职创业后的真实经历",
        "author_id": "author-v42",
        "author_name": "知乎作者",
        "url": "https://www.zhihu.com/question/42/answer/42",
        "full_text_status": "summary_only",
        "search_summary": "辞职创业后遇到现金流压力。",
        "matched_queries": ["辞职创业 真实经历"],
    }
    search_calls = []

    def fake_search(plan, count=8):
        search_calls.append((plan, count))
        return {
            "search_id": "search-v42-test",
            "queries": plan["queries"],
            "initial_queries": plan["queries"],
            "mother_questions": [{"question_id": "q-42", "title": "辞职创业要考虑什么"}],
            "query_lanes": [{"lane_id": "mother_question", "query": "辞职创业真实经历"}],
            "degraded": False,
            "retrieval_pipeline": [{"stage": "mother_question_recommend", "status": "ok"}],
            "candidate_count": 1,
            "candidates": [candidate],
        }

    service.search_search_plan = fake_search
    actions = [
        {"type": "intent_ready", "three_tables": tables, "message": "我已理解你的创业方向。"},
        {"type": "search_complete", "message": "检索结果已完成初步判断。"},
    ]
    seen = []

    def handler(request: httpx.Request):
        body = json.loads(request.content.decode("utf-8"))
        seen.append({
            "authorization": request.headers.get("Authorization"),
            "timestamp": request.headers.get("X-Request-Timestamp"),
            "body": body,
        })
        action = actions[len(seen) - 1]
        return httpx.Response(
            200,
            json={
                "id": f"zhida-v42-{len(seen)}",
                "model": "zhida-fast-1p5",
                "choices": [{
                    "message": {"role": "assistant", "content": json.dumps(action, ensure_ascii=False)},
                    "finish_reason": "stop",
                }],
            },
        )

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    trace_path = tmp_path / "zhida-v42-search.jsonl"
    agent = ZhidaGuidedAgentRuntime(router, http_client=http_client, trace_path=trace_path)
    try:
        result = agent.run_guided_turn({
            "messages": [{"role": "user", "content": "我想体验从打工到创业，现实一点。"}],
            "three_tables": tables,
            "count_per_query": 4,
        })
    finally:
        agent.close()
        http_client.close()

    assert len(seen) == 2
    assert all(item["authorization"] == "Bearer test-v42-secret" for item in seen)
    assert all(item["timestamp"].isdigit() for item in seen)
    assert all(item["body"]["model"] == "zhida-fast-1p5" for item in seen)
    assert json.loads(seen[0]["body"]["messages"][-1]["content"])["latest_user_message"] == "我想体验从打工到创业，现实一点。"
    assert len(search_calls) == 1 and search_calls[0][1] == 4
    tool_names = [item["tool"] for item in result["tool_trace"]]
    assert {"validate_three_tables", "build_search_plan", "search_zhihu_by_plan", "check_candidate_consistency"} <= set(tool_names)
    assert result["action"] == "awaiting_fulltext"
    assert result["search_result"]["mother_questions"][0]["question_id"] == "q-42"
    assert result["material_library"]["counts"]["pending_fulltext"] == 1
    assert result["material_library"]["counts"]["eligible_fragments"] == 0
    assert "test-v42-secret" not in trace_path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("provider", "base_url", "model", "expected_endpoint"),
    [
        ("ark", "", "doubao-seed-2-1-pro-260915", "https://ark.cn-beijing.volces.com/api/v3/chat/completions"),
        ("openai_compatible", "https://api.siliconflow.cn/v1", "Qwen/Qwen3.5-35B-A3B", "https://api.siliconflow.cn/v1/chat/completions"),
    ],
)
def test_openai_compatible_provider_uses_configured_api_key_and_endpoint(
    tmp_path, monkeypatch, provider, base_url, model, expected_endpoint
):
    _, _, router = make_router(tmp_path)
    monkeypatch.setenv("AI_PROVIDER", provider)
    monkeypatch.setenv("AI_API_KEY", "test-provider-api-key")
    monkeypatch.setenv("AI_MODEL", model)
    monkeypatch.setenv("AI_BASE_URL", base_url)
    monkeypatch.delenv("ARK_API_KEY", raising=False)
    monkeypatch.delenv("ZHIHU_ACCESS_SECRET", raising=False)
    monkeypatch.delenv("ZHIHU_ZHIDA_MODEL", raising=False)
    seen = {}

    def handler(request: httpx.Request):
        seen["url"] = str(request.url)
        seen["authorization"] = request.headers.get("Authorization")
        seen["timestamp"] = request.headers.get("X-Request-Timestamp")
        seen["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "id": "provider-test",
                "model": model,
                "choices": [{
                    "message": {"role": "assistant", "content": '{"type":"final","result":{"ok":true}}'},
                    "finish_reason": "stop",
                }],
            },
        )

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    trace_path = tmp_path / "provider-runtime.jsonl"
    agent = ZhidaGuidedAgentRuntime(router, http_client=http_client, trace_path=trace_path)
    try:
        result = agent._chat([{"role": "user", "content": "只返回 JSON"}])
        status = ZhidaGuidedAgentRuntime.provider_status()
    finally:
        agent.close()
        http_client.close()

    assert seen["url"] == expected_endpoint
    assert seen["authorization"] == "Bearer test-provider-api-key"
    assert seen["timestamp"] is None
    assert seen["body"]["model"] == model
    assert seen["body"]["stream"] is False
    assert result["content"] == '{"type":"final","result":{"ok":true}}'
    assert status["provider"] == provider
    assert status["configured"] is True
    assert status["secret_present"] is True
    assert "test-provider-api-key" not in json.dumps(status)
    assert "test-provider-api-key" not in json.dumps(agent.request_trace)


def test_non_zhihu_provider_does_not_use_zhihu_quota_endpoint(tmp_path, monkeypatch):
    _, _, router = make_router(tmp_path)
    monkeypatch.setenv("AI_PROVIDER", "ark")
    monkeypatch.setenv("AI_API_KEY", "test-ark-key")
    monkeypatch.setenv("AI_MODEL", "doubao-seed-2-1-pro-260915")
    http_client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(500)))
    agent = ZhidaAgentRuntime(router, http_client=http_client)
    try:
        with pytest.raises(AgentRuntimeError) as error:
            agent.quota()
        assert error.value.error_code == "PROVIDER_QUOTA_UNSUPPORTED"
        assert error.value.status_code == 501
    finally:
        agent.close()
        http_client.close()


def test_default_provider_disables_zhida_and_uses_deepseek_env(tmp_path, monkeypatch):
    _, _, router = make_router(tmp_path)
    monkeypatch.delenv("AI_PROVIDER", raising=False)
    monkeypatch.delenv("AI_API_KEY", raising=False)
    monkeypatch.delenv("AI_BASE_URL", raising=False)
    monkeypatch.delenv("AI_MODEL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.setenv("ZHIHU_ACCESS_SECRET", "zhihu-search-only-secret")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-deepseek-key")
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1")
    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-chat")
    http_client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(500)))
    agent = ZhidaAgentRuntime(router, http_client=http_client)
    try:
        status = ZhidaGuidedAgentRuntime.provider_status()
        assert agent.provider == "openai_compatible"
        assert agent.chat_url == "https://api.deepseek.com/v1/chat/completions"
        assert agent.model == "deepseek-chat"
        assert status["provider"] == "openai_compatible"
        assert status["model"] == "deepseek-chat"
    finally:
        agent.close()
        http_client.close()
