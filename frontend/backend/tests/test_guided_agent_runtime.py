from __future__ import annotations

import json
from pathlib import Path

from app.agent_runtime import ZhidaGuidedAgentRuntime
from app.service import StoryWeaverService
from app.skill_runtime import SkillRuntime
from app.store import JsonRunStore
from app.tool_router import StoryWeaverToolRouter


def build_agent(tmp_path: Path):
    skill = SkillRuntime(data_dir=tmp_path / "skill-data")
    service = StoryWeaverService(skill, JsonRunStore(tmp_path / "data"))
    router = StoryWeaverToolRouter(service, tmp_path / "tool-logs")
    agent = ZhidaGuidedAgentRuntime(
        router,
        max_turns=8,
        timeout_seconds=5,
        trace_path=tmp_path / "agent-trace.jsonl",
    )
    return agent, service


def story_tables(agent, *, include_situation=True, include_decision=True):
    tables, _ = agent.tool_router.service.runtime.dynamic_call("empty_three_tables")
    tables["user_collection"]["story_theme"] = ["创业"]
    if include_situation:
        tables["user_collection"]["situation"] = ["从打工转向创业"]
    if include_decision:
        tables["user_collection"]["decision_point"] = ["是否辞职创业"]
    return tables


def mock_chat(agent, responses):
    queue = list(responses)
    agent._captured_prompts = []

    def fake_chat(messages):
        agent._captured_prompts.append(messages)
        action = queue.pop(0)
        request_id = "mock-" + str(len(agent.request_trace) + 1)
        agent.request_trace.append({
            "request_id": request_id,
            "model": agent.model,
            "duration_ms": 1,
            "ok": True,
        })
        return {
            "request_id": request_id,
            "model": agent.model,
            "duration_ms": 1,
            "content": json.dumps(action, ensure_ascii=False),
        }

    agent._chat = fake_chat
    return queue


def summary_candidate():
    return {
        "source_id": "zhihu:answer-summary-1",
        "content_id": "answer-summary-1",
        "title": "我辞职创业后的真实经历",
        "author_id": "author-summary-1",
        "author_name": "知乎作者",
        "url": "https://www.zhihu.com/question/1/answer/summary-1",
        "full_text_status": "summary_only",
        "search_summary": "我辞职创业后经历了经济压力。",
        "matched_queries": ["辞职创业 真实经历"],
    }


def full_candidate():
    body = (
        "我当时在公司工作，后来决定辞职创业。我是女性。"
        "我拿出积蓄开始经营小店，第一年遇到困难，后来调整经营方式，最终稳定下来。"
    )
    return {
        "source_id": "zhihu:answer-full-1",
        "content_id": "answer-full-1",
        "title": "我辞职创业后的真实经历",
        "author_id": "author-full-1",
        "author_name": "知乎作者",
        "url": "https://www.zhihu.com/question/1/answer/full-1",
        "full_text_status": "full",
        "full_text": body,
        "search_summary": "我辞职创业后的真实经历。",
        "extraction": {
            "title_screen": {"is_relevant": True, "reason": "标题与创业主题匹配"},
            "story_signal": {
                "is_first_person": True,
                "is_personal_experience": True,
                "has_timeline": True,
                "has_concrete_action": True,
                "has_decision": True,
                "has_turning_point": True,
                "has_outcome": True,
                "has_ending": True,
                "is_opinion_only": False,
                "story_score": 0.95,
            },
            "preference_match": {
                "theme_match": True,
                "theme_matches": ["创业"],
                "required_elements_present": [],
                "forbidden_elements_present": [],
                "setting_match": True,
                "character_constraints_match": True,
                "tone_match": True,
                "score": 0.95,
            },
            "character_facts": [{
                "category": "identity",
                "attribute": "gender",
                "value": "女性",
                "fact_type": "immutable_fact",
                "source_type": "source_explicit",
                "valid_from": "birth",
                "valid_to": "birth",
                "evidence": "我是女性",
            }],
            "state_timeline": [],
            "events": [{
                "event_role": "decision",
                "event_sequence": 1,
                "time": "2024-01",
                "trigger": "工作发展受阻",
                "action": "我当时决定辞职创业",
                "decision": "辞职创业",
                "stated_reason": "想尝试自主经营",
                "consequence": "开始经营小店",
                "source_anchor": "我当时在公司工作，后来决定辞职创业",
                "source_type": "source_explicit",
                "requires": ["职业=在职"],
                "forbids": [],
                "before_state": [],
                "direction": "辞职创业后逐步稳定",
            }],
            "story_direction": {"direction": "辞职创业后逐步稳定"},
        },
    }


def test_runtime_asks_one_dynamic_question_and_records_it(tmp_path):
    agent, _ = build_agent(tmp_path)
    tables = story_tables(agent, include_situation=False, include_decision=False)
    mock_chat(agent, [{
        "type": "ask_user",
        "question_text": "在你想体验的创业故事里，最想了解的是怎样从打工转向创业，还是创业后如何面对经营压力？",
        "target_information": ["situation"],
        "internal_reason": "补充具体处境能明显缩小检索范围。",
        "missing_fields": ["situation"],
        "three_tables": tables,
    }])

    try:
        result = agent.run_guided_turn({
            "messages": [{"role": "user", "content": "我想体验创业。"}],
            "three_tables": tables,
        })
    finally:
        agent.close()

    assert result["action"] == "ask_user"
    assert result["status"] == "awaiting_user"
    assert result["question_text"].startswith("在你想体验的创业故事里")
    assert result["three_tables"]["user_collection"]["collection_meta"]["question_count"] == 1
    assert result["three_tables"]["user_collection"]["collection_meta"]["question_log"][0]["target_information"] == ["situation"]
    assert result["intent"]["schema_version"] == "life-crossroads.intent.v1"
    context = json.loads(agent._captured_prompts[0][-1]["content"])
    assert "highest_value_question_candidate" in context
    prompt = agent._captured_prompts[0][0]["content"]
    assert "动态问答" in prompt
    assert "不设固定追问次数" in prompt
    assert (tmp_path / "agent-trace.jsonl").is_file()


def test_intent_ready_runs_search_pipeline_and_fulltext_gate(tmp_path):
    agent, service = build_agent(tmp_path)
    tables = story_tables(agent)
    candidate = summary_candidate()
    calls = []

    def fake_search(plan, count=8):
        calls.append((plan, count))
        return {
            "search_id": "search-test",
            "queries": plan["queries"],
            "initial_queries": plan["queries"],
            "mother_questions": [{"question_id": "q-1", "title": "辞职创业后会遇到什么"}],
            "query_lanes": [{"lane_id": "mother_question", "query": "辞职创业真实经历"}],
            "degraded": False,
            "retrieval_pipeline": [{"stage": "mother_question_recommend", "status": "ok"}],
            "candidate_count": 1,
            "candidates": [candidate],
            "notice": "synthetic",
        }

    service.search_search_plan = fake_search
    mock_chat(agent, [
        {"type": "intent_ready", "message": "偏好已整理。", "three_tables": tables},
        {"type": "search_complete", "message": "已检查候选相关性。"},
    ])

    try:
        result = agent.run_guided_turn({
            "messages": [{"role": "user", "content": "我想体验从打工到创业，关注辞职和经济压力。"}],
            "three_tables": tables,
            "count_per_query": 4,
        })
    finally:
        agent.close()

    tool_names = [item["tool"] for item in result["tool_trace"]]
    assert result["action"] == "awaiting_fulltext"
    assert result["status"] == "awaiting_fulltext"
    assert {"validate_three_tables", "build_search_plan", "search_zhihu_by_plan", "check_candidate_consistency"} <= set(tool_names)
    assert len(calls) == 1 and calls[0][1] == 4
    assert result["search_result"]["mother_questions"][0]["question_id"] == "q-1"
    assert result["intent"]["schema_version"] == "life-crossroads.intent.v1"
    assert result["search_plan"]["max_expanded_queries"] == 8
    assert result["material_library"]["counts"]["pending_fulltext"] == 1
    assert result["material_library"]["counts"]["eligible_fragments"] == 0
    assert "搜索摘要" in result["pending_fulltext"][0]["reason"]


def test_upstream_fulltext_candidate_is_screened_without_duplicate_search(tmp_path):
    agent, service = build_agent(tmp_path)
    tables = story_tables(agent)
    service.search_search_plan = lambda *args, **kwargs: (_ for _ in ()).throw(
        AssertionError("upstream full-text candidates should be screened without an unnecessary second search")
    )
    mock_chat(agent, [
        {"type": "intent_ready", "message": "偏好已整理。", "three_tables": tables},
        {"type": "search_complete", "message": "完整正文已完成事件抽取。"},
    ])

    try:
        result = agent.run_guided_turn({
            "messages": [{"role": "user", "content": "我想体验创业。"}],
            "three_tables": tables,
            "candidate_posts": [full_candidate()],
        })
    finally:
        agent.close()

    tool_names = [item["tool"] for item in result["tool_trace"]]
    assert "search_zhihu_by_plan" not in tool_names
    assert "build_search_plan" in tool_names
    assert "check_candidate_consistency" in tool_names
    assert result["action"] in {"material_library_ready", "no_qualified_materials"}
    assert result["material_library"]["counts"]["pending_fulltext"] == 0
    assert result["candidate_count"] == 1


def test_search_feedback_can_trigger_a_followup_and_preserves_candidates(tmp_path):
    agent, service = build_agent(tmp_path)
    tables = story_tables(agent, include_situation=False, include_decision=False)
    candidate = summary_candidate()
    service.search_search_plan = lambda plan, count=8: {
        "search_id": "search-feedback",
        "queries": plan["queries"],
        "initial_queries": plan["queries"],
        "mother_questions": [],
        "query_lanes": [],
        "degraded": True,
        "retrieval_pipeline": [{"stage": "mother_question_recommend", "status": "degraded"}],
        "candidate_count": 1,
        "candidates": [candidate],
    }
    mock_chat(agent, [
        {"type": "intent_ready", "message": "先进行初次检索。", "three_tables": tables},
        {
            "type": "ask_user",
            "question_text": "你更想体验辞职创业前的抉择，还是创业后的经营压力？",
            "target_information": ["decision_point"],
            "internal_reason": "检索反馈显示候选方向较宽，需要区分核心岔路。",
            "three_tables": tables,
        },
    ])

    try:
        result = agent.run_guided_turn({
            "messages": [{"role": "user", "content": "我想体验创业。"}],
            "three_tables": tables,
        })
    finally:
        agent.close()

    assert result["action"] == "ask_user"
    assert result["status"] == "awaiting_user"
    assert result["search_feedback"]["candidate_count"] == 1
    assert result["search_feedback"]["degraded"] is True
    assert result["candidate_posts"][0]["content_id"] == candidate["content_id"]
    assert result["three_tables"]["user_collection"]["collection_meta"]["question_count"] == 1


def test_start_turn_asks_first_question_instead_of_searching(tmp_path):
    """入口「开始游戏」不是故事愿望：模型把它抄进 story_wish 时，不能因此直接开搜。"""
    agent, service = build_agent(tmp_path)
    seed = "开始游戏。请先了解我想体验什么，然后问我第一个问题。"
    question = "你更想体验哪一类人生岔路口？"
    tables, _ = agent.tool_router.service.runtime.dynamic_call("empty_three_tables")
    tables["user_collection"]["story_wish"] = seed
    tables["user_collection"]["collection_meta"].update({
        "asked_questions": [question],
        "question_log": [{"question_text": question, "target_information": ["story_theme"]}],
        "question_count": 1,
    })
    service.search_search_plan = lambda *args, **kwargs: (_ for _ in ()).throw(
        AssertionError("首轮还没有故事方向，不应该进入检索")
    )
    mock_chat(agent, [{
        "type": "ask_user",
        "question_text": question,
        "target_information": ["story_theme"],
        "options": ["职业与去留选择", "感情与关系抉择", "创业与事业转折", "学业与前途选择"],
        "three_tables": tables,
    }])

    try:
        result = agent.run_guided_turn({
            "messages": [{"role": "user", "content": seed}],
            "three_tables": None,
        })
    finally:
        agent.close()

    tool_names = [item["tool"] for item in result["tool_trace"]]
    assert result["action"] == "ask_user"
    assert result["question_text"] == question
    assert len(result["question_options"]) == 4
    assert "search_zhihu_by_plan" not in tool_names
    assert result["three_tables"]["user_collection"]["story_wish"] in (None, "")


def test_model_echoed_question_log_does_not_block_the_question(tmp_path):
    """模型把待问的问题先写进台账时，不能判成重复而把问题丢掉。"""
    agent, _ = build_agent(tmp_path)
    base_tables = story_tables(agent, include_situation=False, include_decision=False)
    base_tables["user_collection"]["story_theme"] = []
    question = "这个选择里最让你纠结的是什么？"
    model_tables = json.loads(json.dumps(base_tables, ensure_ascii=False))
    model_tables["user_collection"]["collection_meta"].update({
        "asked_questions": [question],
        "question_log": [{"question_text": question, "target_information": ["main_conflicts"]}],
        "question_count": 1,
    })
    mock_chat(agent, [{
        "type": "ask_user",
        "question_text": question,
        "target_information": ["main_conflicts"],
        "options": ["怕收入断档", "怕家人反对", "怕自己坚持不住", "说不清，就是不敢动"],
        "three_tables": model_tables,
    }])

    try:
        result = agent.run_guided_turn({
            "messages": [{"role": "user", "content": "我想体验创业，但还没想好具体做什么。"}],
            "three_tables": base_tables,
        })
    finally:
        agent.close()

    assert result["action"] == "ask_user"
    assert result["question_text"] == question
    assert result["three_tables"]["user_collection"]["collection_meta"]["question_count"] == 1
