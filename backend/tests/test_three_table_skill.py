from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from app.story_weaver_agent.skill_runtime import SkillRuntime


REPO_ROOT = Path(__file__).resolve().parents[2]
SKILL_ROOT = REPO_ROOT / "skills" / "story-weaver"
CLI_SCRIPT_PATH = SKILL_ROOT / "scripts" / "story_weaver.py"


def runtime(tmp_path):
    return SkillRuntime(data_dir=tmp_path / "skill-data")


def user_tables():
    return {
        "schema_version": "life-crossroads.three-tables.v2",
        "user_collection": {
            "story_theme": ["创业"],
            "situation": [],
            "decision_point": [],
            "desired_events": [],
            "required_elements": [],
            "forbidden_elements": ["血腥暴力"],
            "tone": "现实",
            "setting_preference": [],
            "character_constraints": [],
            "character_vibe": None,
            "time_budget": None,
            "extra_preferences": [],
            "collection_meta": {
                "asked_questions": [],
                "question_count": 0,
                "information_sufficiency": 0.3,
                "stop_reason": None,
            },
        },
        "character_facts": [],
        "state_timeline": [],
        "causality_ledger": [],
    }


def candidate(
    content_id="post-1",
    author_id="author-1",
    author_name="答主甲",
    gender="女性",
    title="我辞职创业后的真实经历",
    full_text_status="full",
    current_state_before=None,
    requires=None,
):
    body = (
        f"我当时在公司工作，后来决定辞职创业。我是{gender}。"
        "我拿出积蓄开始经营小店，第一年遇到困难，后来调整经营方式，最终稳定下来。"
    )
    extraction = {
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
            "value": gender,
            "fact_type": "immutable_fact",
            "source_type": "source_explicit",
            "valid_from": "birth",
            "valid_to": "birth",
            "evidence": f"我是{gender}",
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
            # The source text says the author was employed before resigning;
            # retain that explicit starting condition for independent openings.
            "requires": ["职业=在职"] if requires is None else requires,
            "forbids": [],
            "before_state": current_state_before or [],
            "direction": "辞职创业后逐步稳定",
        }],
        "story_direction": {"direction": "辞职创业后逐步稳定"},
    }
    if full_text_status == "summary_only":
        body = ""
    return {
        "source_id": f"zhihu:{content_id}",
        "content_id": content_id,
        "title": title,
        "author_id": author_id,
        "author_name": author_name,
        "url": f"https://www.zhihu.com/question/1/answer/{content_id}",
        "full_text_status": full_text_status,
        "full_text": body if full_text_status == "full" else None,
        "search_summary": "我辞职创业后的真实经历，后来经营逐步稳定。",
        "vote_up_count": 100,
        "comment_count": 20,
        "extraction": extraction,
    }


def load_cli_module():
    spec = importlib.util.spec_from_file_location("story_weaver_cli_test", CLI_SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_theme_alone_is_enough_for_search_and_no_fixed_questions(tmp_path):
    sw = runtime(tmp_path)
    tables = user_tables()
    validation, _ = sw.validate_three_tables(tables)
    plan, _ = sw.build_search_plan(tables)

    assert validation["valid"] is True
    assert plan["ready_for_search"] is True
    assert plan["ask_user"] is False
    assert plan["search_plan"]["schema_version"] == "life-crossroads.search-plan.v1"
    assert 1 <= len(plan["search_plan"]["queries"]) <= 3


def test_mother_question_titles_become_search_anchors(monkeypatch):
    module = load_cli_module()
    monkeypatch.setattr(
        module,
        "run_zhihu_question_discovery",
        lambda query, count=5: {
            "status": "ok",
            "questions": [{"title": "裸辞后的人生发生了什么变化？", "url": "https://www.zhihu.com/question/123"}],
            "query": query,
        },
    )
    monkeypatch.setattr(
        module,
        "run_zhihu_search",
        lambda queries, count=10: {
            "queries": queries,
            "candidate_count": 0,
            "candidates": [],
            "raw_search_responses": [],
        },
    )

    result = module.run_zhihu_search_pipeline(["裸辞真实经历 后来怎么样"], count=5)
    assert result["mother_question_discovery"]["status"] == "ok"
    assert result["mother_questions"][0]["title"] == "裸辞后的人生发生了什么变化？"
    assert any("裸辞后的人生发生了什么变化？" in query for query in result["queries"])
    assert any(lane["lane_type"] == "mother_question_anchor" for lane in result["query_lanes"])
    assert len(result["queries"]) <= 8


def test_summary_only_candidate_never_creates_facts_states_or_selected_materials(tmp_path):
    sw = runtime(tmp_path)
    result, _ = sw.check_candidate_consistency(
        user_tables(),
        {"candidates": [candidate(full_text_status="summary_only")], "select_count": 3},
    )
    library = result["story_material_library"]

    assert result["ok"] is True
    assert library["counts"]["pending_fulltext"] == 1
    assert library["counts"]["eligible_fragments"] == 0
    assert library["selected_materials"] == []
    assert library["three_tables"]["character_facts"] == []
    assert library["three_tables"]["state_timeline"] == []


def test_different_zhihu_authors_keep_independent_baseline_facts(tmp_path):
    sw = runtime(tmp_path)
    first = candidate(content_id="a-1", author_id="author-a", gender="女性")
    second = candidate(content_id="b-1", author_id="author-b", gender="男性")
    result, _ = sw.check_candidate_consistency(
        user_tables(),
        {"candidates": [first, second], "select_count": 10, "seed": 17},
    )
    library = result["story_material_library"]
    facts = library["three_tables"]["character_facts"]
    subject_ids = {fact["subject_id"] for fact in facts}

    assert len(subject_ids) == 2
    assert len(library["authors"]) == 2
    assert library["counts"]["eligible_fragments"] == 2
    assert library["counts"]["selected_fragments"] == 2


def test_same_author_immutable_fact_conflict_is_rejected(tmp_path):
    sw = runtime(tmp_path)
    first = candidate(content_id="same-1", author_id="author-same", gender="女性")
    second = candidate(content_id="same-2", author_id="author-same", gender="男性")
    result, _ = sw.check_candidate_consistency(
        user_tables(),
        {"candidates": [first, second], "select_count": 10, "seed": 17},
    )
    library = result["story_material_library"]

    assert any(item["status"] == "HARD_CONFLICT" for item in library["candidate_decisions"])
    assert library["counts"]["eligible_fragments"] == 1
    assert library["counts"]["selected_fragments"] == 1


def test_cross_author_event_requires_explicit_compatible_precondition(tmp_path):
    sw = runtime(tmp_path)
    current = {
        "subject_id": "zhihu-author:current",
        "states": {"职业": "离职"},
    }
    compatible = candidate(
        content_id="parallel-1",
        author_id="other-author",
        requires=["职业=离职"],
    )
    unrelated = candidate(
        content_id="parallel-2",
        author_id="third-author",
        requires=[],
    )
    result, _ = sw.check_candidate_consistency(
        user_tables(),
        {
            "candidates": [compatible, unrelated],
            "current_state": current,
            "select_count": 10,
            "seed": 9,
        },
    )
    library = result["story_material_library"]
    decisions = {item["source_id"]: item for item in library["candidate_decisions"]}

    assert decisions["zhihu:parallel-1"]["continuity_type"] == "compatible_cross_story"
    assert decisions["zhihu:parallel-2"]["status"] == "NOT_CONTINUOUS"
    assert library["counts"]["eligible_fragments"] == 1


def test_same_author_continuation_requires_matching_before_state(tmp_path):
    sw = runtime(tmp_path)
    current = {
        "subject_id": "zhihu-author:author-1",
        "states": {"职业": "离职"},
    }
    matching = candidate(
        content_id="continuation-1",
        author_id="author-1",
        current_state_before=["离职"],
    )
    result, _ = sw.check_candidate_consistency(
        user_tables(),
        {"candidates": [matching], "current_state": current, "select_count": 3, "seed": 1},
    )
    library = result["story_material_library"]

    assert library["eligible_pool"][0]["continuity_type"] == "direct_continuation"


def test_random_selection_only_uses_eligible_pool_and_is_reproducible(tmp_path):
    sw = runtime(tmp_path)
    eligible_a = candidate(content_id="eligible-a", author_id="author-a")
    eligible_b = candidate(content_id="eligible-b", author_id="author-b")
    rejected = candidate(content_id="rejected", author_id="author-c", title="纯理论分析")
    rejected["extraction"]["title_screen"]["is_relevant"] = False

    first, _ = sw.check_candidate_consistency(
        user_tables(),
        {"candidates": [eligible_a, eligible_b, rejected], "select_count": 5, "seed": 2026},
    )
    second, _ = sw.check_candidate_consistency(
        user_tables(),
        {"candidates": [eligible_a, eligible_b, rejected], "select_count": 5, "seed": 2026},
    )
    first_library = first["story_material_library"]
    second_library = second["story_material_library"]

    assert first_library["counts"]["eligible_fragments"] == 2
    assert first_library["counts"]["selected_fragments"] == 2
    assert first_library["selection"]["selected_fragment_ids"] == second_library["selection"]["selected_fragment_ids"]
    assert all(item["candidate_status"] == "ELIGIBLE" for item in first_library["selected_materials"])
    assert first_library["selection"]["random_selection_applied_after_all_filters"] is True


def test_runtime_loads_active_skill_file_and_batch_function(tmp_path):
    sw = runtime(tmp_path)
    assert sw.skill_root == (REPO_ROOT / "skills" / "story-weaver").resolve()
    assert sw.script_path.is_file()

    result, execution = sw.dynamic_call(
        "check_candidate_consistency",
        user_tables(),
        {"candidates": [candidate()], "select_count": 1, "seed": 1},
    )
    assert execution["engine"] == "story-weaver-python-skill"
    assert result["status"] == "material_library_built"
    assert result["story_material_library"]["counts"]["eligible_fragments"] == 1
