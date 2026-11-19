from __future__ import annotations

from scripts.dynamic_story_weaver import (
    build_intent,
    build_search_plan,
    empty_three_tables,
    evaluate_preference_sufficiency,
    record_collection_turn,
    record_user_question,
    validate_three_tables,
)


def test_table_one_preserves_v42_extended_fields_and_field_metadata():
    tables = empty_three_tables()
    tables["user_collection"].update({
        "story_wish": "我想体验从稳定工作走向自主创业的过程",
        "story_theme": ["职业转型"],
        "main_conflicts": ["稳定收入与个人发展冲突"],
        "desired_directions": ["辞职后重新找到职业方向"],
        "story_type_preferences": ["现实成长"],
        "tone_preferences": ["克制、真实"],
        "setting_preferences": ["现代城市"],
        "field_meta": {
            "main_conflicts": {
                "source_type": "user_explicit",
                "strength": "hard",
                "source_text": "我不想再被稳定收入困住",
                "confidence": 0.96,
                "search_impact": "high",
                "confirmed": True,
            }
        },
    })
    result = validate_three_tables(tables)

    assert result["valid"] is True
    user = result["three_tables"]["user_collection"]
    assert user["story_wish"] == "我想体验从稳定工作走向自主创业的过程"
    assert user["main_conflicts"] == ["稳定收入与个人发展冲突"]
    assert user["desired_directions"] == ["辞职后重新找到职业方向"]
    assert user["story_type_preferences"] == ["现实成长"]
    assert user["tone_preferences"] == ["克制、真实"]
    assert user["setting_preferences"] == ["现代城市"]
    assert user["field_meta"]["main_conflicts"]["strength"] == "hard"
    assert user["field_meta"]["main_conflicts"]["confirmed"] is True


def test_theme_alone_can_start_search_and_question_candidates_are_value_ranked():
    tables = empty_three_tables()
    tables["user_collection"]["story_theme"] = ["创业"]

    result = evaluate_preference_sufficiency(tables)

    assert result["ready_for_search"] is True
    assert result["needs_input"] is False
    assert result["information_sufficiency"] > 0
    assert result["question_candidates"]
    assert result["question_candidates"][0]["target_information"] == ["situation"]
    assert result["question_candidates"][0]["value_score"] > 0


def test_dynamic_question_is_recorded_and_exact_duplicate_is_not_counted_twice():
    tables = empty_three_tables()
    tables["user_collection"]["story_theme"] = ["创业"]
    question = "你更想了解辞职前的哪一个关键选择？"

    first = record_user_question(tables, question, ["decision_point"], "核心选择会影响检索方向")
    second = record_user_question(first["three_tables"], question, ["decision_point"], "重复问题")

    assert first["ok"] is True
    assert first["duplicate"] is False
    assert first["question_count"] == 1
    assert second["ok"] is True
    assert second["duplicate"] is True
    assert second["question_count"] == 1
    assert second["three_tables"]["user_collection"]["collection_meta"]["asked_questions"] == [question]


def test_each_answer_records_new_fields_and_user_effort():
    previous = empty_three_tables()
    current = empty_three_tables()
    current["user_collection"].update({
        "story_theme": ["创业"],
        "situation": ["从打工转向创业"],
        "field_meta": {
            "required_elements": {
                "source_type": "user_explicit",
                "strength": "hard",
                "source_text": "必须包含辞职前的犹豫",
                "confidence": 0.9,
                "search_impact": "high",
                "confirmed": True,
            }
        },
        "required_elements": ["辞职前的犹豫"],
    })

    result = record_collection_turn(previous, current, "我想体验从打工转向创业，必须包含辞职前的犹豫。")

    assert result["ok"] is True
    assert result["turn_count"] == 1
    assert set(result["new_fields"]) >= {"story_theme", "situation", "required_elements"}
    meta = result["three_tables"]["user_collection"]["collection_meta"]
    assert meta["user_effort_chars"] > 0
    assert meta["new_fields_per_turn"][0]["count"] >= 3
    assert meta["hard_constraint_capture_rate"] == 1.0


def test_intent_contains_b6_fields_and_question_count():
    tables = empty_three_tables()
    tables["user_collection"].update({
        "story_wish": "我想体验从稳定工作走向自主创业的过程",
        "story_theme": ["职业转型"],
        "situation": ["工作多年后考虑辞职"],
        "decision_point": ["是否辞职"],
        "main_conflicts": ["稳定收入与职业理想冲突"],
        "story_type_preferences": ["现实成长"],
        "required_elements": ["辞职前的犹豫"],
        "forbidden_elements": ["夸张成功学"],
        "collection_meta": {"question_count": 2},
    })

    intent = build_intent(tables)

    assert intent["schema_version"] == "life-crossroads.intent.v1"
    assert intent["story_wish"].startswith("我想体验")
    assert intent["topic"] == ["职业转型"]
    assert intent["scenario"] == ["工作多年后考虑辞职"]
    assert intent["decision_point"] == ["是否辞职"]
    assert intent["conflict"] == ["稳定收入与职业理想冲突"]
    assert intent["desired_story_type"] == ["现实成长"]
    assert intent["must_have"] == ["辞职前的犹豫"]
    assert intent["avoid"] == ["夸张成功学"]
    assert intent["question_count"] == 2


def test_search_plan_uses_conflicts_and_desired_directions():
    tables = empty_three_tables()
    tables["user_collection"].update({
        "story_theme": ["职业转型"],
        "situation": ["工作多年后考虑辞职"],
        "decision_point": ["是否辞职"],
        "main_conflicts": ["稳定收入与职业理想冲突"],
        "desired_directions": ["辞职后找到新方向"],
    })

    result = build_search_plan(tables)
    plan = result["search_plan"]

    assert result["ready_for_search"] is True
    assert 1 <= len(plan["queries"]) <= 3
    assert "main_conflicts" in plan
    assert "desired_directions" in plan
    assert any(item["lane_id"] == "main_conflict" for item in plan["query_lanes"])
    assert any(item["lane_id"] == "desired_direction" for item in plan["query_lanes"])
    assert plan["intent"]["schema_version"] == "life-crossroads.intent.v1"
    assert plan["stage_goal"]
    assert plan["query_strategy"]["avoid_bare_keyword_query"] is True
    assert plan["filters"]["prefer_first_person"] is True
    assert plan["target_material_count"] == 8
    assert plan["max_expanded_queries"] == 8


def test_start_command_is_not_a_search_anchor():
    """入口指令被抄进 story_wish 时，不能当成「已有故事方向」直接开搜。"""
    tables = empty_three_tables()
    tables["user_collection"]["story_wish"] = (
        "开始游戏。请先了解我想体验什么，然后问我第一个问题。"
    )

    assessment = evaluate_preference_sufficiency(tables)
    assert assessment["ready_for_search"] is False
    assert assessment["needs_input"] is True

    plan = build_search_plan(tables)
    assert plan["ready_for_search"] is False
    assert plan["search_plan"] is None


def test_real_story_wish_still_counts_as_anchor():
    tables = empty_three_tables()
    tables["user_collection"]["story_wish"] = "我想体验从稳定工作走向自主创业的过程"

    assessment = evaluate_preference_sufficiency(tables)
    plan = build_search_plan(tables)
    assert assessment["ready_for_search"] is True
    assert plan["ready_for_search"] is True
    assert plan["search_plan"]["queries"]
