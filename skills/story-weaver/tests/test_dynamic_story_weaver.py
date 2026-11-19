from __future__ import annotations

import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "dynamic_story_weaver.py"
SPEC = importlib.util.spec_from_file_location("dynamic_story_weaver_test", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)


def make_tables():
    tables = MODULE.empty_three_tables()
    user = tables["user_collection"]
    user["story_theme"] = ["职业转型"]
    user["situation"] = ["工作五年后想辞职转行，但担心收入中断"]
    user["decision_point"] = ["先辞职全职学习，还是边工作边转型"]
    user["desired_events"] = ["经济压力", "第一次拿到新工作机会"]
    return tables


def full_candidate(author_id="author-1", content_id="answer-1", title="工作五年后，我决定转行"):
    body = (
        "我工作五年，一直在公司做运营。"
        "我出生于上海。"
        "2024年3月，我拿到新公司的 offer 后辞职，开始转行学习。"
        "后来我通过面试，拿到了第一份新工作。"
    )
    return {
        "source_id": f"zhihu:{content_id}",
        "source_type": "zhihu",
        "content_id": content_id,
        "content_type": "answer",
        "title": title,
        "author_id": author_id,
        "author_name": f"作者-{author_id}",
        "url": f"https://www.zhihu.com/question/1/answer/{content_id}",
        "full_text_status": "full",
        "full_text": body,
        "search_summary": "我工作五年后决定转行。",
        "vote_up_count": 120,
        "comment_count": 12,
        "extraction": {
            "title_screen": {"is_relevant": True, "reason": "命中职业转型"},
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
                "story_score": 0.92,
            },
            "preference_match": {
                "theme_match": True,
                "theme_matches": ["职业转型"],
                "required_elements_present": [],
                "forbidden_elements_present": [],
                "setting_match": True,
                "character_constraints_match": True,
                "tone_match": True,
                "score": 0.92,
            },
            "character_facts": [{
                "fact_id": f"{content_id}:fact:1",
                "category": "identity",
                "attribute": "birth_place",
                "value": "上海",
                "fact_type": "immutable_fact",
                "source_type": "source_explicit",
                "evidence": "我出生于上海",
                "valid_from": "1990-01-01",
                "valid_to": "1990-01-01",
            }],
            "state_timeline": [{
                "state_id": f"{content_id}:state:1",
                "attribute": "employment",
                "before": "在职",
                "after": "已离职",
                "event_id": f"{content_id}:event:1",
                "time": "2024-03",
                "cause": "拿到新公司的 offer 后辞职",
                "evidence": "拿到新公司的 offer 后辞职",
                "source_type": "source_explicit",
            }],
            "events": [{
                "fragment_id": f"{content_id}:fragment:1",
                "event_id": f"{content_id}:event:1",
                "event_sequence": 1,
                "event_role": "turning_point",
                "time": "2024-03",
                "action": "拿到 offer 后辞职并开始转行学习",
                "consequence": "开始新的职业路径",
                "source_anchor": "拿到新公司的 offer 后辞职",
                "source_type": "source_explicit",
                "requires": [],
                "forbids": [],
                "direction": "职业转型",
            }],
            "story_direction": {"direction": "职业转型"},
        },
    }


def test_empty_three_tables_is_valid_and_has_event_table():
    result = MODULE.validate_three_tables(MODULE.empty_three_tables())
    assert result["valid"] is True
    assert result["counts"] == {
        "character_facts": 0,
        "state_timeline": 0,
        "causality_ledger": 0,
        "event_fragments": 0,
    }


def test_validate_three_tables_rejects_real_identity_profile_fields():
    tables = make_tables()
    tables["user_collection"]["real_name"] = "测试姓名"
    result = MODULE.validate_three_tables(tables)
    assert result["valid"] is False
    assert any("real_name" in item for item in result["errors"])


def test_source_explicit_fact_requires_post_and_evidence():
    tables = make_tables()
    tables["character_facts"] = [{
        "fact_id": "f1",
        "subject_id": "zhihu-author:author-1",
        "category": "identity",
        "attribute": "birth_place",
        "value": "上海",
        "fact_type": "immutable_fact",
        "source_type": "source_explicit",
    }]
    result = MODULE.validate_three_tables(tables)
    assert result["valid"] is True
    fact = result["three_tables"]["character_facts"][0]
    assert fact["usable_as_hard_fact"] is False
    assert fact["source_type"] == "model_inference"
    assert any(item["item_type"] == "table2_fact_evidence_incomplete" for item in result["review_items"])


def test_theme_alone_is_enough_to_build_optional_upstream_plan():
    tables = MODULE.empty_three_tables()
    tables["user_collection"]["story_theme"] = ["爱情"]
    result = MODULE.build_search_plan(tables)
    assert result["ready_for_search"] is True
    assert result["ask_user"] is False
    assert result["search_plan"]["queries"]
    assert len(result["search_plan"]["queries"]) <= 3
    assert "mother_questions" not in result["search_plan"]


def test_search_plan_preserves_v1_contract_and_three_seed_queries():
    result = MODULE.build_search_plan(make_tables())
    assert result["ready_for_search"] is True
    plan = result["search_plan"]
    assert plan["schema_version"] == "life-crossroads.search-plan.v1"
    assert 1 <= len(plan["queries"]) <= 3
    assert plan["filters"]["prefer_first_person"] is True
    assert plan["hard_constraints"]["forbidden_elements"] == []


def test_summary_only_candidate_never_enters_eligible_pool():
    candidate = full_candidate()
    candidate["full_text_status"] = "summary_only"
    candidate.pop("full_text")
    result = MODULE.build_material_library(make_tables(), [candidate], seed=7)
    library = result["story_material_library"]
    assert result["ok"] is True
    assert library["counts"]["pending_fulltext"] == 1
    assert library["counts"]["eligible_fragments"] == 0
    assert library["selected_materials"] == []
    assert library["three_tables"]["character_facts"] == []
    assert library["three_tables"]["state_timeline"] == []


def test_partial_text_is_retained_only_as_locatable_temporary_evidence():
    candidate = full_candidate()
    candidate["full_text_status"] = "partial"
    candidate.pop("full_text")
    candidate["partial_text"] = "我工作五年，一直在公司做运营。2024年3月，我拿到新公司的 offer 后辞职。"
    candidate["partial_evidence"] = [
        "我工作五年",
        "这句话在部分正文中不存在",
    ]

    result = MODULE.build_material_library(make_tables(), [candidate], seed=7)
    library = result["story_material_library"]
    source = library["sources"][0]

    assert library["counts"]["pending_fulltext"] == 1
    assert library["counts"]["partial_sources"] == 1
    assert library["counts"]["eligible_fragments"] == 0
    assert library["three_tables"]["character_facts"] == []
    assert library["three_tables"]["state_timeline"] == []
    assert source["full_text_status"] == "partial"
    assert source["partial_text"].startswith("我工作五年")
    assert source["partial_evidence"] == ["我工作五年"]
    assert library["pending_fulltext"][0]["full_text_status"] == "partial"


def test_unavailable_fulltext_is_separated_and_never_eligible():
    candidate = full_candidate()
    candidate["full_text_status"] = "unavailable"
    candidate.pop("full_text")

    result = MODULE.build_material_library(make_tables(), [candidate], seed=7)
    library = result["story_material_library"]

    assert library["counts"]["unavailable_sources"] == 1
    assert library["counts"]["pending_fulltext"] == 0
    assert library["counts"]["eligible_fragments"] == 0
    assert library["unavailable_sources"][0]["full_text_status"] == "unavailable"
    assert library["candidate_decisions"][0]["status"] == "unavailable"


def test_summary_only_candidate_gets_title_summary_screen_without_fact_extraction():
    candidate = full_candidate(title="职业转型：我离开运营岗位后的经历")
    candidate["full_text_status"] = "summary_only"
    candidate.pop("full_text")
    candidate["extraction"].pop("title_screen", None)

    result = MODULE.build_material_library(make_tables(), [candidate], seed=7)
    library = result["story_material_library"]

    assert library["counts"]["pending_fulltext"] == 1
    assert library["counts"]["eligible_fragments"] == 0
    assert library["pending_fulltext"][0]["title_screen"]["is_relevant"] is True
    assert library["sources"][0]["title_screen"]["status"] == "title_anchor_match"


def test_quality_metrics_measure_this_run_story_firsthand_and_evidence_coverage():
    result = MODULE.build_material_library(make_tables(), [full_candidate()], seed=7)
    metrics = result["story_material_library"]["quality_metrics"]

    assert metrics["story_candidate_rate"] == 1.0
    assert metrics["firsthand_candidate_rate"] == 1.0
    assert metrics["fact_extraction_completeness"] == 1.0
    assert metrics["state_transition_completeness"] == 1.0
    assert metrics["fulltext_coverage"] == 1.0


def test_same_author_immutable_fact_conflict_is_hard_conflict():
    tables = make_tables()
    tables["character_facts"] = [{
        "fact_id": "existing-fact",
        "subject_id": "zhihu-author:author-1",
        "category": "identity",
        "attribute": "birth_place",
        "value": "上海",
        "fact_type": "immutable_fact",
        "source_type": "source_explicit",
        "source_post_id": "answer-old",
        "evidence": "我出生于上海",
        "valid_from": "1990-01-01",
        "valid_to": "1990-01-01",
    }]
    candidate = full_candidate(author_id="author-1", content_id="answer-new")
    candidate["extraction"]["character_facts"][0]["value"] = "北京"
    candidate["extraction"]["character_facts"][0]["evidence"] = "我出生于北京"
    candidate["full_text"] += "我出生于北京。"
    result = MODULE.build_material_library(tables, [candidate])
    decision = result["story_material_library"]["candidate_decisions"][0]
    assert decision["status"] == "HARD_CONFLICT"
    assert result["story_material_library"]["counts"]["eligible_fragments"] == 0


def test_same_author_state_transition_connects_to_previous_state():
    tables = make_tables()
    tables["state_timeline"] = [{
        "state_id": "s1",
        "subject_id": "zhihu-author:author-1",
        "attribute": "employment",
        "before": "在职",
        "after": "考虑离职",
        "event_id": "e1",
        "time": "2024-01",
        "cause": "公司组织调整",
        "evidence": "公司调整后开始考虑离职",
        "source_post_id": "answer-old",
        "source_type": "source_explicit",
    }]
    candidate = {
        "source_id": "zhihu:answer-new",
        "content_id": "answer-new",
        "author_id": "author-1",
        "full_text_status": "full",
        "full_text": "2024年3月，拿到 offer 后，我从考虑离职变成正式离职。",
        "state_timeline": [{
            "state_id": "s2",
            "attribute": "employment",
            "before": "考虑离职",
            "after": "正式离职",
            "event_id": "e2",
            "time": "2024-03",
            "cause": "拿到新工作 offer 后决定离职",
            "evidence": {"quote": "拿到 offer 后，我从考虑离职变成正式离职"},
            "source_type": "source_explicit",
        }],
    }
    result = MODULE.check_candidate_consistency(tables, candidate)
    assert result["status"] == "VALID_TRANSITION"
    assert result["blocking"] is False


def test_same_author_state_gap_requires_review():
    tables = make_tables()
    tables["state_timeline"] = [{
        "state_id": "s1",
        "subject_id": "zhihu-author:author-1",
        "attribute": "employment",
        "before": "在职",
        "after": "考虑离职",
        "event_id": "e1",
        "time": "2024-01",
        "cause": "公司组织调整",
        "evidence": "公司调整后开始考虑离职",
        "source_post_id": "answer-old",
        "source_type": "source_explicit",
    }]
    candidate = {
        "source_id": "zhihu:answer-new",
        "content_id": "answer-new",
        "author_id": "author-1",
        "full_text_status": "full",
        "full_text": "2024年3月，我从在职变成正式离职，因为拿到 offer。",
        "state_timeline": [{
            "state_id": "s2",
            "attribute": "employment",
            "before": "在职",
            "after": "正式离职",
            "event_id": "e2",
            "time": "2024-03",
            "cause": "拿到新工作 offer 后决定离职",
            "evidence": "我从在职变成正式离职",
            "source_type": "source_explicit",
        }],
    }
    result = MODULE.check_candidate_consistency(tables, candidate)
    assert result["status"] == "NEEDS_REVIEW"
    assert result["blocking"] is True


def test_cross_author_thematic_parallel_is_not_eligible_for_current_route():
    tables = make_tables()
    candidate = full_candidate(author_id="author-b", content_id="answer-b")
    # No explicit event precondition/state_before: same theme alone is parallel only.
    candidate["extraction"]["state_timeline"] = []
    current_state = {
        "subject_id": "zhihu-author:author-a",
        "states": {"employment": "在职"},
    }
    result = MODULE.build_material_library(
        tables, [candidate], current_state=current_state, seed=7
    )
    library = result["story_material_library"]
    assert library["candidate_decisions"][0]["continuity_type"] == "thematic_parallel"
    assert library["candidate_decisions"][0]["status"] == "NOT_CONTINUOUS"
    assert library["eligible_pool"] == []
    assert library["selected_materials"] == []


def test_cross_author_event_with_explicit_matching_precondition_can_be_used_as_pattern():
    tables = make_tables()
    candidate = full_candidate(author_id="author-b", content_id="answer-b")
    candidate["extraction"]["events"][0]["requires"] = ["employment=在职"]
    current_state = {
        "subject_id": "zhihu-author:author-a",
        "states": {"employment": "在职"},
    }
    result = MODULE.build_material_library(
        tables, [candidate], current_state=current_state, seed=7
    )
    library = result["story_material_library"]
    assert library["candidate_decisions"][0]["continuity_type"] == "compatible_cross_story"
    assert library["candidate_decisions"][0]["status"] == "ELIGIBLE"
    assert library["eligible_pool"]
    assert library["three_tables"]["character_facts"][0]["subject_id"] == "zhihu-author:author-b"


def test_random_selection_happens_only_after_three_table_filtering():
    tables = make_tables()
    good = full_candidate(author_id="author-1", content_id="good")
    bad = full_candidate(author_id="author-2", content_id="bad")
    bad["extraction"]["title_screen"] = {"is_relevant": False, "reason": "不符合故事方向"}
    result = MODULE.build_material_library(tables, [good, bad], select_count=10, seed=42)
    library = result["story_material_library"]
    assert library["counts"]["eligible_fragments"] == 1
    assert library["counts"]["selected_fragments"] == 1
    assert all(item["candidate_status"] == "ELIGIBLE" for item in library["selected_materials"])
    assert library["selection"]["random_selection_applied_after_all_filters"] is True
    assert library["production_gate"]["playable"] is False


def test_one_post_keeps_eligible_event_when_another_event_violates_table1():
    tables = make_tables()
    tables["user_collection"]["forbidden_elements"] = ["结婚"]
    candidate = full_candidate(content_id="multi-event")
    candidate["full_text"] += "后来我结婚了，生活进入另一个阶段。"
    candidate["extraction"]["events"] = [
        {
            "fragment_id": "multi-event:fragment:quit",
            "event_id": "multi-event:event:quit",
            "event_sequence": 1,
            "event_role": "turning_point",
            "time": "2024-03",
            "action": "拿到 offer 后辞职并开始转行",
            "consequence": "开始新的职业路径",
            "source_anchor": "拿到新公司的 offer 后辞职",
            "source_type": "source_explicit",
            "requires": [],
            "forbids": [],
            "direction": "职业转型",
            "preference_match": {"theme_match": True, "score": 0.9},
        },
        {
            "fragment_id": "multi-event:fragment:marry",
            "event_id": "multi-event:event:marry",
            "event_sequence": 2,
            "event_role": "later_event",
            "time": "2025",
            "action": "后来结婚",
            "consequence": "进入婚姻阶段",
            "source_anchor": "后来我结婚了",
            "source_type": "source_explicit",
            "requires": [],
            "forbids": [],
            "direction": "婚姻变化",
            "preference_match": {"theme_match": True, "score": 0.9},
        },
    ]
    candidate["extraction"]["state_timeline"] = []

    library = MODULE.build_material_library(
        tables,
        [candidate],
        current_state={"subject_id": "zhihu-author:author-1", "states": {}},
        select_count=5,
        seed=7,
    )["story_material_library"]

    assert library["candidate_decisions"][0]["status"] == "PARTIAL_ELIGIBLE"
    assert library["counts"]["eligible_fragments"] == 1
    assert library["eligible_pool"][0]["fragment_id"] == "multi-event:fragment:quit"
    rejected = {item["fragment_id"]: item["status"] for item in library["rejected_fragments"]}
    assert rejected["multi-event:fragment:marry"] == "PREFERENCE_CONFLICT"
    assert library["selection"]["selection_unit"] == "event_fragment"


def test_cross_author_fragments_get_independent_table3_decisions():
    tables = make_tables()
    candidate = full_candidate(author_id="author-b", content_id="two-cross-events")
    candidate["extraction"]["events"] = [
        {
            "fragment_id": "two-cross-events:fragment:compatible",
            "event_id": "two-cross-events:event:compatible",
            "action": "拿到 offer 后辞职",
            "consequence": "开始转行",
            "source_anchor": "拿到新公司的 offer 后辞职",
            "source_type": "source_explicit",
            "requires": ["employment=在职"],
            "forbids": [],
            "direction": "职业转型",
        },
        {
            "fragment_id": "two-cross-events:fragment:parallel",
            "event_id": "two-cross-events:event:parallel",
            "action": "后来决定搬家",
            "consequence": "生活环境变化",
            "source_anchor": "后来我决定搬家",
            "source_type": "source_explicit",
            "requires": [],
            "forbids": [],
            "direction": "生活变化",
        },
    ]
    candidate["full_text"] += "后来我决定搬家。"
    candidate["extraction"]["state_timeline"] = []
    current_state = {
        "subject_id": "zhihu-author:player",
        "states": {"employment": "在职"},
    }

    library = MODULE.build_material_library(
        tables, [candidate], current_state=current_state, seed=7
    )["story_material_library"]

    decisions = {item["fragment_id"]: item for item in library["candidate_decisions"][0]["fragment_decisions"]}
    assert decisions["two-cross-events:fragment:compatible"]["status"] == "ELIGIBLE"
    assert decisions["two-cross-events:fragment:parallel"]["status"] == "NOT_CONTINUOUS"
    assert library["counts"]["eligible_fragments"] == 1


def test_unverified_state_transition_blocks_only_its_linked_event_fragment():
    tables = make_tables()
    candidate = full_candidate(content_id="state-review")
    candidate["full_text"] += "后来我通过面试，拿到了第一份新工作。"
    candidate["extraction"]["events"] = [
        {
            "fragment_id": "state-review:fragment:one",
            "event_id": "state-review:event:one",
            "action": "拿到 offer 后辞职",
            "consequence": "离开原工作",
            "source_anchor": "拿到新公司的 offer 后辞职",
            "state_before": {"employment": "在职"},
            "state_after": {"employment": "已离职"},
            "source_type": "source_explicit",
            "requires": [],
            "forbids": [],
            "direction": "职业转型",
        },
        {
            "fragment_id": "state-review:fragment:two",
            "event_id": "state-review:event:two",
            "action": "通过面试并拿到新工作",
            "consequence": "获得新的职业机会",
            "source_anchor": "后来我通过面试，拿到了第一份新工作",
            "source_type": "source_explicit",
            "requires": [],
            "forbids": [],
            "direction": "职业转型",
        },
    ]
    candidate["extraction"]["state_timeline"] = [
        {
            "state_id": "state-review:state:one",
            "attribute": "employment",
            "before": "在职",
            "after": "已离职",
            "event_id": "state-review:event:one",
            "time": "2024-03",
            "cause": "",
            "evidence": "拿到新公司的 offer 后辞职",
            "source_type": "source_explicit",
        }
    ]

    library = MODULE.build_material_library(
        tables,
        [candidate],
        current_state={"subject_id": "zhihu-author:author-1", "states": {"employment": "在职"}},
        seed=7,
    )["story_material_library"]
    decisions = {item["fragment_id"]: item for item in library["candidate_decisions"][0]["fragment_decisions"]}
    assert decisions["state-review:fragment:one"]["status"] == "NEEDS_REVIEW"
    assert decisions["state-review:fragment:two"]["status"] == "ELIGIBLE"
    assert library["counts"]["eligible_fragments"] == 1


def test_conflicting_immutable_facts_inside_one_post_are_blocked():
    tables = make_tables()
    candidate = full_candidate(content_id="internal-fact-conflict")
    candidate["full_text"] += "我出生于北京。"
    candidate["extraction"]["character_facts"] = [
        {
            "fact_id": "internal-fact-conflict:fact:1",
            "category": "identity",
            "attribute": "birth_place",
            "value": "上海",
            "fact_type": "immutable_fact",
            "source_type": "source_explicit",
            "evidence": "我出生于上海",
        },
        {
            "fact_id": "internal-fact-conflict:fact:2",
            "category": "identity",
            "attribute": "birth_place",
            "value": "北京",
            "fact_type": "immutable_fact",
            "source_type": "source_explicit",
            "evidence": "我出生于北京",
        },
    ]

    library = MODULE.build_material_library(tables, [candidate])["story_material_library"]

    assert library["candidate_decisions"][0]["status"] == "HARD_CONFLICT"
    assert library["eligible_pool"] == []


def test_cross_author_state_before_mismatch_is_not_compatible():
    tables = make_tables()
    candidate = full_candidate(author_id="author-b", content_id="state-before-mismatch")
    current_state = {
        "subject_id": "zhihu-author:player",
        "states": {"employment": "失业"},
    }

    library = MODULE.build_material_library(
        tables, [candidate], current_state=current_state
    )["story_material_library"]

    assert library["candidate_decisions"][0]["status"] == "NOT_CONTINUOUS"
    assert library["candidate_decisions"][0]["continuity_type"] == "rejected_incompatible"
    assert library["eligible_pool"] == []


def test_title_without_keyword_anchor_still_reaches_body_story_screen():
    tables = make_tables()
    candidate = full_candidate(content_id="title-weak-signal")
    candidate["title"] = "三十岁那年，我做了一个决定"
    candidate["extraction"]["title_screen"] = {
        "is_relevant": None,
        "reason": "标题没有直接命中主题词",
    }

    library = MODULE.build_material_library(tables, [candidate], seed=7)["story_material_library"]

    assert library["candidate_decisions"][0]["post_level_status"] == "PASSED"
    assert library["counts"]["eligible_fragments"] == 1
