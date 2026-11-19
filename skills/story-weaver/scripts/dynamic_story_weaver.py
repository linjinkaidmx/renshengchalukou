from __future__ import annotations

"""Three-table constrained retrieval and event-level story material selection.

The functions in this module are loaded by the active Story Weaver SkillRuntime.
They deliberately keep user preferences separate from source-author facts and
source-backed state changes. Search summaries are never treated as full text.
"""

import copy
import hashlib
import json
import math
import os
import random
import re
import unicodedata
from typing import Any


# 开发/演示开关：审核链路（授权、人工、隐私、发布）尚未跑完时，是否允许继续产出故事。
# 默认关闭；打开后 source_verification 仍然是硬门槛。
RELAX_REVIEW_ENV = "STORY_WEAVER_DEV_RELAX_REVIEW"


def review_relaxed() -> bool:
    return os.environ.get(RELAX_REVIEW_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


SCHEMA_VERSION = "life-crossroads.three-tables.v2"
LEGACY_SCHEMA_VERSIONS = {"life-crossroads.three-tables.v1", SCHEMA_VERSION}
SEARCH_PLAN_VERSION = "life-crossroads.search-plan.v1"
MATERIAL_LIBRARY_VERSION = "life-crossroads.material-library.v1"

FORBIDDEN_PROFILE_KEYS = {
    "real_name", "legal_name", "phone", "email", "home_address",
    "player_age", "player_gender", "user_age", "user_gender",
    "medical_history", "id_number", "identity_card",
}

# Time-varying attributes belong to Table 3, never Table 2.
MUTABLE_STATE_ATTRIBUTES = {
    "age", "current_age", "occupation", "profession", "job", "job_title",
    "employment", "employment_status", "career_stage", "life_stage",
    "education_status", "income", "salary", "economic_status",
    "financial_status", "assets", "debt", "relationship_status",
    "marital_status", "love_status", "residence", "residence_location",
    "location", "psychological_state", "mental_state", "mood",
    "project_status", "housing_status", "living_status",
}

DEFAULT_TABLES: dict[str, Any] = {
    "schema_version": SCHEMA_VERSION,
    "user_collection": {
        "entry_mode": "guided",
        "story_wish": None,
        "story_theme": [],
        "story_type_preferences": [],
        "situation": [],
        "decision_point": [],
        "main_conflicts": [],
        "desired_events": [],
        "desired_directions": [],
        "required_elements": [],
        "forbidden_elements": [],
        "tone": None,
        "tone_preferences": [],
        "setting_preference": [],
        "setting_preferences": [],
        "character_constraints": [],
        "character_vibe": None,
        "time_budget": None,
        "extra_preferences": [],
        "field_meta": {},
        "collection_meta": {
            "asked_questions": [],
            "question_log": [],
            "question_count": 0,
            "turn_count": 0,
            "new_fields_per_turn": [],
            "unresolved_gaps": [],
            "information_sufficiency": 0.0,
            "hard_constraint_capture_rate": None,
            "user_effort_chars": 0,
            "stop_reason": None,
        },
    },
    "character_facts": [],
    "state_timeline": [],
    "causality_ledger": [],
    "event_fragments": [],
    "source_registry": [],
    "author_registry": [],
}


def empty_three_tables() -> dict[str, Any]:
    return copy.deepcopy(DEFAULT_TABLES)


def _clean(value: Any, limit: int = 500) -> str:
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", " ", value).strip()[:limit]


def _norm(value: Any) -> str:
    text = unicodedata.normalize("NFKC", _clean(value)).casefold()
    return re.sub(r"\s+", "", text)


def _strings(value: Any, limit: int = 20) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    result: list[str] = []
    seen: set[str] = set()
    for item in value:
        text = _clean(item, 240)
        key = _norm(text)
        if text and key not in seen:
            seen.add(key)
            result.append(text)
        if len(result) >= limit:
            break
    return result


def _as_record_rows(value: Any) -> list[Any] | None:
    """把常见的「空数组写成对象」情形收敛成数组；返回 None 表示类型确实不合法。

    模型经常把空列表写成 {}、把单条记录写成对象、或包一层 {items: [...]}。
    这些都是形态问题，不该让整轮对话直接失败。
    """
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        for key in ("items", "rows", "records", "data", "list"):
            nested = value.get(key)
            if isinstance(nested, list):
                return nested
        if not any(_has_value(item) for item in value.values()):
            return []
        # 只有一条记录时，模型常直接给对象而不是 [{...}]
        return [value]
    return None


def _row_is_meaningful(row: dict[str, Any]) -> bool:
    """占位行（[{}]、只带一个 note/confidence 的空壳）应当丢弃，而不是判整轮失败。"""
    return sum(1 for value in row.values() if _has_value(value)) >= 2


def _is_mutable_state_attribute(value: Any) -> bool:
    key = _norm(value).replace("-", "_").replace(" ", "_")
    return key in MUTABLE_STATE_ATTRIBUTES


def _has_value(value: Any) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, list):
        return any(_has_value(item) for item in value)
    if isinstance(value, dict):
        return any(_has_value(item) for item in value.values())
    return value is not None


# 「开始游戏」这类入口指令和寒暄不是故事愿望。
# 模型会把种子消息整句抄进 story_wish，导致「还没有主题」被误判成「已有主题」而直接开搜。
_START_COMMAND_MARKERS = (
    "开始游戏", "开始体验", "开始吧", "帮我开始", "startgame",
)
_GREETING_ONLY = {"你好", "您好", "在吗", "嗨", "哈喽", "hi", "hello", "hey"}


def is_meaningful_story_wish(value: Any) -> bool:
    """True 表示 story_wish 真的描述了想体验的故事，而不是入口指令或寒暄。"""
    text = _clean(value if isinstance(value, str) else "", 500)
    if not text:
        return False
    normalized = _norm(text).strip("。.!！?？~～,，、:：")
    if normalized in _GREETING_ONLY:
        return False
    if any(marker in normalized for marker in _START_COMMAND_MARKERS):
        return False
    if "第一个问题" in normalized or "请先了解" in normalized:
        return False
    # 去掉标点后至少两个字，避免「嗯」「好」这类无信息回答被当成愿望
    return len(re.sub(r"[\W_]+", "", normalized)) >= 2


def _contains_forbidden_profile_key(value: Any, path: str = "$") -> list[str]:
    found: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            if str(key).lower() in FORBIDDEN_PROFILE_KEYS and _has_value(child):
                found.append(f"{path}.{key}")
            found.extend(_contains_forbidden_profile_key(child, f"{path}.{key}"))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            found.extend(_contains_forbidden_profile_key(child, f"{path}[{index}]"))
    return found


def _normalize_time_budget(value: Any, errors: list[str]) -> dict[str, Any] | None:
    if value is None or value == "":
        return None
    if isinstance(value, str):
        return {"raw": _clean(value, 120)}
    if not isinstance(value, dict):
        errors.append("user_collection.time_budget 必须是对象、字符串或 null")
        return None
    result: dict[str, Any] = {}
    tier = value.get("tier")
    if isinstance(tier, str) and tier.strip():
        result["tier"] = tier.strip()[:40]
    minutes = value.get("minutes")
    if minutes is not None:
        if (
            isinstance(minutes, list) and len(minutes) == 2
            and all(isinstance(x, (int, float)) and x > 0 for x in minutes)
            and minutes[0] <= minutes[1]
        ):
            result["minutes"] = [int(minutes[0]), int(minutes[1])]
        else:
            errors.append("time_budget.minutes 必须是递增的两个正数")
    decisions = value.get("target_decisions")
    if decisions is not None:
        if (
            isinstance(decisions, list) and len(decisions) == 2
            and all(isinstance(x, int) and x > 0 for x in decisions)
            and decisions[0] <= decisions[1]
        ):
            result["target_decisions"] = list(decisions)
        else:
            errors.append("time_budget.target_decisions 必须是递增的两个正整数")
    for key in ("raw", "tier"):
        if key in value and key not in result:
            result[key] = _clean(str(value[key]), 120)
    return result or None


def validate_three_tables(tables: dict[str, Any]) -> dict[str, Any]:
    """Normalize three tables; evidence gaps become review items, not false hard facts."""
    if not isinstance(tables, dict):
        return {
            "valid": False,
            "schema_version": SCHEMA_VERSION,
            "errors": ["three_tables 必须是 JSON 对象"],
            "review_items": [],
            "three_tables": empty_three_tables(),
            "counts": {"character_facts": 0, "state_timeline": 0, "causality_ledger": 0},
        }

    errors = _contains_forbidden_profile_key(tables)
    review_items: list[dict[str, Any]] = []
    incoming_version = tables.get("schema_version")
    accepted_versions = {None, SCHEMA_VERSION, *LEGACY_SCHEMA_VERSIONS}
    if incoming_version not in accepted_versions:
        errors.append(f"schema_version 不受支持：{incoming_version}")

    normalized = empty_three_tables()
    user = tables.get("user_collection") or tables.get("user_preferences") or tables.get("table1") or {}
    if not isinstance(user, dict):
        errors.append("user_collection 必须是对象")
        user = {}

    aliases = {
        "story_theme": ("story_theme", "story_types", "themes"),
        "story_type_preferences": ("story_type_preferences", "story_types_preference", "story_genres"),
        "situation": ("situation", "current_story_situation"),
        "decision_point": ("decision_point", "key_decision"),
        "main_conflicts": ("main_conflicts", "conflicts", "core_conflicts"),
        "desired_events": ("desired_events", "preferred_events"),
        "desired_directions": ("desired_directions", "story_directions", "preferred_directions"),
        "required_elements": ("required_elements", "must_have", "required"),
        "forbidden_elements": ("forbidden_elements", "avoid_topics", "forbidden"),
        "setting_preference": ("setting_preference", "setting_preferences", "settings"),
        "setting_preferences": ("setting_preferences", "setting_preference", "settings"),
        "character_constraints": ("character_constraints", "character_requirements"),
        "tone_preferences": ("tone_preferences", "preferred_tones"),
        "extra_preferences": ("extra_preferences", "preferences", "other_preferences"),
    }
    for target, keys in aliases.items():
        value = next((user.get(key) for key in keys if key in user), None)
        if isinstance(value, dict) and ("value" in value or "values" in value):
            value = value.get("value", value.get("values"))
        normalized["user_collection"][target] = _strings(value)
    for field in ("tone", "character_vibe"):
        value = user.get(field)
        if isinstance(value, dict):
            value = value.get("value")
        normalized["user_collection"][field] = _clean(value, 240) or None
    normalized["user_collection"]["entry_mode"] = (
        "random" if _norm(user.get("entry_mode")) in {"random", "完全随机", "随机"}
        else "guided"
    )
    normalized["user_collection"]["story_wish"] = _clean(
        user.get("story_wish") or user.get("free_text_wish") or user.get("story_description"),
        1200,
    ) or None
    normalized["user_collection"]["time_budget"] = _normalize_time_budget(user.get("time_budget"), errors)

    raw_field_meta = user.get("field_meta") or user.get("metadata") or {}
    if not isinstance(raw_field_meta, dict):
        errors.append("user_collection.field_meta 必须是对象")
        raw_field_meta = {}
    field_meta: dict[str, Any] = {}
    for field, metadata in raw_field_meta.items():
        if not isinstance(metadata, dict):
            continue
        try:
            confidence = float(metadata.get("confidence", 0.5))
        except (TypeError, ValueError):
            confidence = 0.5
        field_meta[str(field)] = {
            "source_type": _clean(metadata.get("source_type"), 40) or "unknown",
            "strength": _clean(metadata.get("strength"), 24) or "unknown",
            "source_text": _clean(metadata.get("source_text"), 500) or None,
            "confidence": max(0.0, min(1.0, confidence)),
            "search_impact": _clean(metadata.get("search_impact"), 24) or "unknown",
            "confirmed": bool(metadata.get("confirmed", False)),
        }
    normalized["user_collection"]["field_meta"] = field_meta

    meta = user.get("collection_meta") or {}
    if not isinstance(meta, dict):
        errors.append("user_collection.collection_meta 必须是对象")
        meta = {}
    asked = _strings(meta.get("asked_questions"), limit=100)
    question_log = meta.get("question_log") or []
    if not isinstance(question_log, list):
        errors.append("collection_meta.question_log 必须是数组")
        question_log = []
    question_log = [copy.deepcopy(item) for item in question_log if isinstance(item, dict)]
    question_count = meta.get("question_count", max(len(asked), len(question_log)))
    if not isinstance(question_count, int) or question_count < 0:
        errors.append("question_count 必须是非负整数")
        question_count = max(len(asked), len(question_log))
    question_count = max(question_count, len(asked), len(question_log))
    turn_count = meta.get("turn_count", 0)
    if not isinstance(turn_count, int) or turn_count < 0:
        errors.append("turn_count 必须是非负整数")
        turn_count = 0
    new_fields_per_turn = meta.get("new_fields_per_turn") or []
    if not isinstance(new_fields_per_turn, list):
        errors.append("new_fields_per_turn 必须是数组")
        new_fields_per_turn = []
    new_fields_per_turn = [copy.deepcopy(item) for item in new_fields_per_turn if isinstance(item, dict)]
    unresolved_gaps = _strings(meta.get("unresolved_gaps"), limit=50)
    try:
        sufficiency = float(meta.get("information_sufficiency", 0.0))
    except (TypeError, ValueError):
        sufficiency = 0.0
    try:
        hard_capture = meta.get("hard_constraint_capture_rate")
        hard_capture = None if hard_capture is None else max(0.0, min(1.0, float(hard_capture)))
    except (TypeError, ValueError):
        hard_capture = None
    user_effort_chars = meta.get("user_effort_chars", 0)
    if not isinstance(user_effort_chars, int) or user_effort_chars < 0:
        user_effort_chars = 0
    normalized["user_collection"]["collection_meta"] = {
        "asked_questions": asked,
        "question_log": question_log,
        "question_count": question_count,
        "turn_count": turn_count,
        "new_fields_per_turn": new_fields_per_turn,
        "unresolved_gaps": unresolved_gaps,
        "information_sufficiency": max(0.0, min(1.0, sufficiency)),
        "hard_constraint_capture_rate": hard_capture,
        "user_effort_chars": user_effort_chars,
        "stop_reason": _clean(meta.get("stop_reason"), 160) or None,
    }

    for table_name in ("character_facts", "state_timeline", "causality_ledger"):
        raw_rows = _as_record_rows(tables.get(table_name))
        if raw_rows is None:
            errors.append(f"{table_name} 必须是数组")
            raw_rows = []
        dict_rows = [row for row in raw_rows if isinstance(row, dict)]
        if len(dict_rows) != len(raw_rows):
            errors.append(f"{table_name} 中只能包含对象记录")
        normalized[table_name] = [copy.deepcopy(row) for row in dict_rows if _row_is_meaningful(row)]

    for collection_name in ("event_fragments", "source_registry", "author_registry"):
        raw_rows = _as_record_rows(tables.get(collection_name))
        if raw_rows is None:
            errors.append(f"{collection_name} 必须是数组")
            raw_rows = []
        dict_rows = [row for row in raw_rows if isinstance(row, dict)]
        if len(dict_rows) != len(raw_rows):
            errors.append(f"{collection_name} 中只能包含对象记录")
        normalized[collection_name] = [copy.deepcopy(row) for row in dict_rows if _row_is_meaningful(row)]

    def normalize_subject(row: dict[str, Any], path: str) -> None:
        if row.get("subject_scope") == "game_protagonist":
            return
        author_id = _clean(row.get("author_id") or row.get("author_uid"), 180)
        source_post_id = _clean(row.get("source_post_id") or row.get("content_id"), 180)
        subject_id = _clean(row.get("subject_id") or row.get("source_subject_id"), 220)
        if author_id:
            expected = f"zhihu-author:{author_id}"
            if subject_id.startswith("zhihu-author:") and subject_id != expected:
                errors.append(f"{path}.subject_id 与 author_id 不一致")
            row["subject_id"] = expected
            row["source_subject_id"] = expected
            row["author_id"] = author_id
        elif subject_id.startswith("zhihu-author:"):
            row["author_id"] = subject_id.split(":", 1)[1]
        elif source_post_id:
            expected = f"post-scoped:{source_post_id}"
            if subject_id.startswith("post-scoped:") and subject_id != expected:
                errors.append(f"{path}.subject_id 与 source_post_id 不一致")
            row["subject_id"] = expected
            row["source_subject_id"] = expected
        elif subject_id.startswith("post-scoped:"):
            row["source_post_id"] = subject_id.split(":", 1)[1]
        else:
            errors.append(f"{path}.subject_id 缺少稳定 author_id，且无法按原帖建立 post-scoped ID")

    fact_ids: set[str] = set()
    kept_facts: list[dict[str, Any]] = []
    for index, fact in enumerate(normalized["character_facts"]):
        path = f"character_facts[{index}]"
        for field in ("fact_id", "category", "attribute", "value", "fact_type", "source_type"):
            if not _has_value(fact.get(field)):
                errors.append(f"{path}.{field} 缺失")
        normalize_subject(fact, path)
        fact_id = str(fact.get("fact_id") or "")
        if fact_id and fact_id in fact_ids:
            errors.append(f"{path}.fact_id 重复：{fact_id}")
        fact_ids.add(fact_id)
        if _is_mutable_state_attribute(fact.get("attribute")):
            review_items.append({
                "item_type": "misclassified_table2_state",
                "source_post_id": fact.get("source_post_id"),
                "subject_id": fact.get("subject_id"),
                "reason": "可演化状态误放入表二；应按事件、时间、原因和证据重建到表三。",
                "proposed": copy.deepcopy(fact),
            })
            continue
        source_type = fact.get("source_type")
        if source_type == "source_explicit" and fact.get("source_post_id") and fact.get("evidence"):
            fact["usable_as_hard_fact"] = True
        else:
            if source_type in {"source_explicit", "user_confirmed"}:
                review_items.append({
                    "item_type": "table2_fact_evidence_incomplete",
                    "source_post_id": fact.get("source_post_id"),
                    "subject_id": fact.get("subject_id"),
                    "reason": "表二硬事实必须来自知乎原文，并保留 source_post_id 与 evidence。",
                    "proposed": copy.deepcopy(fact),
                })
                fact["source_type"] = "model_inference"
            fact["certainty"] = "inferred" if fact.get("source_type") == "model_inference" else "unknown"
            fact["usable_as_hard_fact"] = False
            fact["status"] = "needs_review"
        kept_facts.append(fact)
    normalized["character_facts"] = kept_facts

    for index, state in enumerate(normalized["state_timeline"]):
        path = f"state_timeline[{index}]"
        for field in ("state_id", "attribute"):
            if not _has_value(state.get(field)):
                errors.append(f"{path}.{field} 缺失")
        normalize_subject(state, path)
        missing = [field for field in ("before", "after", "event_id", "time", "cause", "evidence") if not _has_value(state.get(field))]
        if state.get("subject_scope") != "game_protagonist" and not _has_value(state.get("source_post_id")):
            missing.append("source_post_id")
        source_type = state.get("source_type")
        valid_source = source_type == "source_explicit" or (
            state.get("subject_scope") == "game_protagonist" and source_type in {"player_choice", "system_time"}
        )
        state.setdefault("status", "active")
        state.setdefault("confidence", "medium")
        if missing or not valid_source:
            state["status"] = "needs_review"
            state["usable_for_continuity"] = False
            review_items.append({
                "item_type": "state_transition_incomplete",
                "state_id": state.get("state_id"),
                "source_post_id": state.get("source_post_id"),
                "subject_id": state.get("subject_id"),
                "missing_fields": missing,
                "reason": "状态变化缺少 before/after、事件、时间、原因、原文证据，或来源类型不足以确认。",
                "proposed": copy.deepcopy(state),
            })
        else:
            state["usable_for_continuity"] = True

    for index, cause in enumerate(normalized["causality_ledger"]):
        path = f"causality_ledger[{index}]"
        for field in ("causality_id", "event_id"):
            if not _has_value(cause.get(field)):
                errors.append(f"{path}.{field} 缺失")
        normalize_subject(cause, path)
        missing = [field for field in ("cause", "evidence") if not _has_value(cause.get(field))]
        if missing:
            review_items.append({
                "item_type": "causality_evidence_incomplete",
                "causality_id": cause.get("causality_id"),
                "source_post_id": cause.get("source_post_id"),
                "subject_id": cause.get("subject_id"),
                "missing_fields": missing,
                "proposed": copy.deepcopy(cause),
            })

    return {
        "valid": not errors,
        "schema_version": SCHEMA_VERSION,
        "errors": errors,
        "review_items": review_items,
        "three_tables": normalized,
        "counts": {
            "character_facts": len(normalized["character_facts"]),
            "state_timeline": len(normalized["state_timeline"]),
            "causality_ledger": len(normalized["causality_ledger"]),
            "event_fragments": len(normalized["event_fragments"]),
        },
    }



def evaluate_preference_sufficiency(
    tables: dict[str, Any],
    search_feedback: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assess search readiness and rank useful, non-repeated clarification gaps."""
    validation = validate_three_tables(tables)
    if not validation["valid"]:
        return {
            "ready_for_search": False,
            "ask_recommended": True,
            "needs_input": True,
            "information_sufficiency": 0.0,
            "errors": validation["errors"],
            "missing_fields": ["user_collection.story_theme"],
            "question_candidates": [{
                "target_information": ["story_theme"],
                "priority": 1.0,
                "user_cost": 0.2,
                "value_score": 1.0,
                "reason": "没有明确故事主题或人生方向，无法形成有效检索入口。",
            }],
            "reason": "当前没有可用故事方向，需要先了解用户想体验哪类人生经历。",
        }

    user = validation["three_tables"]["user_collection"]
    meta = user.get("collection_meta") or {}
    asked_targets = {
        _norm(target)
        for item in meta.get("question_log", [])
        if isinstance(item, dict)
        for target in (item.get("target_information") or [])
    }
    themes = user["story_theme"]
    situations = user["situation"]
    decisions = user["decision_point"]
    desired = user["desired_events"]
    directions = user.get("desired_directions", [])
    conflicts = user.get("main_conflicts", [])
    required = user["required_elements"]
    forbidden = user["forbidden_elements"]
    settings = user["setting_preference"] or user.get("setting_preferences", [])
    constraints = user["character_constraints"]
    random_mode = user.get("entry_mode") == "random" or any(
        _norm(x) in {"random", "完全随机", "随便", "随机"} for x in themes
    )

    story_wish = user.get("story_wish")
    story_wish_present = is_meaningful_story_wish(story_wish)
    components = {
        "story_theme": bool(themes or story_wish_present or random_mode),
        "situation": bool(situations),
        "decision_point": bool(decisions),
        "desired_events": bool(desired),
        "desired_directions": bool(directions),
        "main_conflicts": bool(conflicts),
        "hard_constraints": bool(required or forbidden),
        "setting_preference": bool(settings),
        "character_constraints": bool(constraints),
        "story_type_preferences": bool(user.get("story_type_preferences")),
        "tone_preferences": bool(user.get("tone_preferences") or user.get("tone")),
    }
    weights = {
        "story_theme": 0.24,
        "situation": 0.18,
        "decision_point": 0.15,
        "desired_events": 0.10,
        "desired_directions": 0.08,
        "main_conflicts": 0.08,
        "hard_constraints": 0.08,
        "setting_preference": 0.03,
        "character_constraints": 0.02,
        "story_type_preferences": 0.02,
        "tone_preferences": 0.02,
    }
    score = round(sum(weights[key] for key, present in components.items() if present), 2)
    has_anchor = bool(themes or story_wish_present or situations or decisions or desired or directions or random_mode)

    candidate_specs = [
        ("story_theme", 1.00, 0.20, "故事主题决定最初的检索范围。"),
        ("situation", 0.92, 0.30, "具体处境能显著缩小搜索范围，并改善故事匹配。"),
        ("decision_point", 0.88, 0.30, "核心岔路会改变搜索到的事件类型和故事走向。"),
        ("main_conflicts", 0.78, 0.35, "主要冲突能帮助区分同一主题下的不同故事。"),
        ("desired_events", 0.72, 0.30, "期望经历的事件能提升候选事件的针对性。"),
        ("desired_directions", 0.68, 0.35, "希望看到的走向可改善素材覆盖度。"),
        ("hard_constraints", 0.65, 0.40, "明确的必选项或禁忌会直接改变候选资格。"),
        ("setting_preference", 0.45, 0.35, "时代和地点偏好可用于补充筛选。"),
    ]
    question_candidates = []
    for field, gain, cost, reason in candidate_specs:
        present = components.get(field, False)
        targets = [field]
        if field == "hard_constraints":
            targets = ["required_elements", "forbidden_elements"]
        if present or any(_norm(item) in asked_targets for item in targets):
            continue
        if not has_anchor and field != "story_theme":
            continue
        value_score = round(gain * (1.0 - min(cost, 0.9)), 3)
        question_candidates.append({
            "target_information": targets,
            "priority": gain,
            "user_cost": cost,
            "value_score": value_score,
            "reason": reason,
        })
    question_candidates.sort(key=lambda item: item["value_score"], reverse=True)

    feedback = search_feedback if isinstance(search_feedback, dict) else {}
    candidate_count = feedback.get("candidate_count")
    story_candidate_rate = feedback.get("story_candidate_rate")
    if isinstance(candidate_count, int) and candidate_count > 0 and (
        story_candidate_rate is None or story_candidate_rate < 0.25
    ):
        if not situations and not decisions and not any("situation" in item["target_information"] for item in question_candidates):
            question_candidates.insert(0, {
                "target_information": ["situation", "decision_point"],
                "priority": 0.96,
                "user_cost": 0.35,
                "value_score": 0.62,
                "reason": "初次检索的故事性命中偏低；补充具体处境或核心选择可显著改善下一轮检索。",
            })

    # A single theme is a valid search entry. A question may still be worthwhile,
    # but the Agent decides using value_score and actual search feedback.
    ask_recommended = (not has_anchor) or bool(
        question_candidates and question_candidates[0]["value_score"] >= 0.60
        and score < 0.70
    )
    missing_fields = [
        field for field, present in components.items()
        if not present and field in {"story_theme", "situation", "decision_point", "desired_events", "main_conflicts"}
    ]
    return {
        "ready_for_search": has_anchor,
        "ask_recommended": ask_recommended,
        "needs_input": not has_anchor,
        "information_sufficiency": score,
        "errors": [],
        "missing_fields": missing_fields,
        "question_candidates": question_candidates[:5],
        "components": components,
        "reason": (
            "已有主题或具体处境，可以启动知乎母问题发现；是否追问由 Agent 根据问题价值和检索反馈决定。"
            if has_anchor else "缺少故事主题或具体人生方向，需要先补充检索入口。"
        ),
    }


def record_collection_turn(
    previous_tables: dict[str, Any] | None,
    current_tables: dict[str, Any],
    user_message: str = "",
) -> dict[str, Any]:
    """Record per-turn information gain and user effort without imposing a turn limit."""
    current_validation = validate_three_tables(current_tables)
    if not current_validation["valid"]:
        return {"ok": False, "errors": current_validation["errors"], "three_tables": current_tables}
    current = current_validation["three_tables"]
    previous_validation = validate_three_tables(previous_tables) if isinstance(previous_tables, dict) else None
    previous_user = (
        previous_validation["three_tables"]["user_collection"]
        if previous_validation and previous_validation.get("valid") else {}
    )
    current_user = current["user_collection"]
    fields = (
        "story_wish", "story_theme", "story_type_preferences", "situation", "decision_point",
        "main_conflicts", "desired_events", "desired_directions", "required_elements",
        "forbidden_elements", "tone", "tone_preferences", "setting_preference",
        "character_constraints", "character_vibe", "time_budget", "extra_preferences",
    )
    new_fields = []
    for field in fields:
        old_value = previous_user.get(field)
        new_value = current_user.get(field)
        if _has_value(new_value) and _norm(json.dumps(old_value, ensure_ascii=False, sort_keys=True)) != _norm(json.dumps(new_value, ensure_ascii=False, sort_keys=True)):
            if not _has_value(old_value) or new_value != old_value:
                new_fields.append(field)
    field_meta = current_user.get("field_meta") or {}
    for field in fields:
        if _has_value(current_user.get(field)) and field not in field_meta:
            field_meta[field] = {
                "source_type": "model_inference",
                "strength": "unknown",
                "source_text": None,
                "confidence": 0.5,
                "search_impact": "unknown",
                "confirmed": False,
            }
    current_user["field_meta"] = field_meta
    hard_fields = [
        item for item in field_meta.values()
        if isinstance(item, dict) and item.get("strength") == "hard"
    ]
    captured_hard = [
        item for item in hard_fields
        if item.get("source_type") in {"user_explicit", "user_confirmed"} and item.get("confirmed")
    ]
    meta = current_user["collection_meta"]
    meta["hard_constraint_capture_rate"] = (
        round(len(captured_hard) / len(hard_fields), 3) if hard_fields else None
    )
    turn_count = int(meta.get("turn_count", 0)) + 1
    per_turn = list(meta.get("new_fields_per_turn") or [])
    per_turn.append({"turn": turn_count, "fields": new_fields, "count": len(new_fields)})
    meta["turn_count"] = turn_count
    meta["new_fields_per_turn"] = per_turn[-100:]
    meta["user_effort_chars"] = int(meta.get("user_effort_chars", 0)) + len(user_message or "")
    sufficiency = evaluate_preference_sufficiency(current)
    meta["information_sufficiency"] = sufficiency["information_sufficiency"]
    meta["unresolved_gaps"] = list(sufficiency.get("missing_fields") or [])
    current["user_collection"] = current_user
    return {
        "ok": True,
        "three_tables": current,
        "new_fields": new_fields,
        "new_fields_count": len(new_fields),
        "turn_count": turn_count,
        "information_sufficiency": sufficiency["information_sufficiency"],
    }


def record_user_question(
    tables: dict[str, Any],
    question_text: str,
    target_information: list[str] | None = None,
    internal_reason: str | None = None,
) -> dict[str, Any]:
    """Append one dynamic, non-repeated user question to Table 1 collection metadata."""
    validation = validate_three_tables(tables)
    if not validation["valid"]:
        return {"ok": False, "duplicate": False, "errors": validation["errors"], "three_tables": tables}
    normalized = validation["three_tables"]
    user = normalized["user_collection"]
    meta = user["collection_meta"]
    question = _clean(question_text, 500)
    if not question:
        return {"ok": False, "duplicate": False, "errors": ["question_text 不能为空"], "three_tables": normalized}
    key = _norm(question)
    prior = meta.get("question_log") or []
    if any(_norm(item.get("question_text")) == key for item in prior if isinstance(item, dict)):
        return {"ok": True, "duplicate": True, "three_tables": normalized, "question_count": meta["question_count"]}
    targets = _strings(target_information, limit=10)
    entry = {
        "question_text": question,
        "target_information": targets,
        "internal_reason": _clean(internal_reason or "", 300) or None,
        "question_index": meta["question_count"] + 1,
    }
    meta["question_log"].append(entry)
    meta["asked_questions"].append(question)
    meta["question_count"] += 1
    meta["unresolved_gaps"] = targets
    normalized["user_collection"] = user
    return {"ok": True, "duplicate": False, "three_tables": normalized, "question_count": meta["question_count"]}


def recommend_user_question(
    tables: dict[str, Any],
    search_feedback: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the highest-value information gap; the Agent writes the natural-language question."""
    assessment = evaluate_preference_sufficiency(tables, search_feedback)
    candidate = (assessment.get("question_candidates") or [None])[0]
    return {
        "ready_for_search": assessment.get("ready_for_search", False),
        "ask_recommended": assessment.get("ask_recommended", False),
        "information_sufficiency": assessment.get("information_sufficiency", 0.0),
        "candidate": candidate,
        "missing_fields": assessment.get("missing_fields", []),
        "reason": assessment.get("reason"),
    }

def _unique_queries(lanes: list[dict[str, Any]], max_queries: int = 12) -> tuple[list[str], list[dict[str, Any]]]:
    priority = {
        "context_experience": 0,
        "story_wish": 1,
        "main_conflict": 2,
        "desired_event": 3,
        "desired_direction": 4,
        "theme_story": 5,
        "story_type": 6,
        "theme_decision": 7,
        "counterfactual_reflection": 8,
        "context_outcome": 9,
        "required_elements": 10,
        "setting": 11,
        "random_story": 12,
    }
    lanes = sorted(lanes, key=lambda item: priority.get(str(item.get("lane_id")), 99))
    seen: set[str] = set()
    queries: list[str] = []
    kept_lanes: list[dict[str, Any]] = []
    for lane in lanes:
        query = re.sub(r"\s+", " ", _clean(lane.get("query"), 240)).strip()
        key = _norm(query)
        if not query or key in seen:
            continue
        seen.add(key)
        queries.append(query)
        kept_lanes.append({**lane, "query": query})
        if len(queries) >= max_queries:
            break
    return queries, kept_lanes


def build_intent(tables: dict[str, Any]) -> dict[str, Any]:
    """Build the normalized Intent contract consumed by the retrieval Agent."""
    validation = validate_three_tables(tables)
    if not validation["valid"]:
        return {"valid": False, "errors": validation["errors"]}
    user = validation["three_tables"]["user_collection"]
    meta = user.get("collection_meta") or {}
    field_meta = user.get("field_meta") or {}
    confidence = {
        field: float(item.get("confidence", 0.5))
        for field, item in field_meta.items()
        if isinstance(item, dict)
    }
    story_wish = user.get("story_wish") or "；".join(
        value for value in [
            "、".join(user.get("story_theme", [])),
            "、".join(user.get("situation", [])),
            "、".join(user.get("decision_point", [])),
        ] if value
    )
    return {
        "schema_version": "life-crossroads.intent.v1",
        "entry_mode": user.get("entry_mode", "guided"),
        "story_wish": story_wish or None,
        "topic": copy.deepcopy(user.get("story_theme", [])),
        "scenario": copy.deepcopy(user.get("situation", [])),
        "decision_point": copy.deepcopy(user.get("decision_point", [])),
        "conflict": copy.deepcopy(user.get("main_conflicts", [])),
        "desired_story_type": copy.deepcopy(user.get("story_type_preferences", [])),
        "desired_events": copy.deepcopy(user.get("desired_events", [])),
        "desired_directions": copy.deepcopy(user.get("desired_directions", [])),
        "must_have": copy.deepcopy(user.get("required_elements", [])),
        "avoid": copy.deepcopy(user.get("forbidden_elements", [])),
        "tone_preferences": copy.deepcopy(user.get("tone_preferences", [])),
        "setting_preferences": copy.deepcopy(user.get("setting_preferences") or user.get("setting_preference", [])),
        "character_constraints": copy.deepcopy(user.get("character_constraints", [])),
        "time_budget": copy.deepcopy(user.get("time_budget")),
        "question_count": meta.get("question_count", 0),
        "confidence": confidence,
        "information_sufficiency": meta.get("information_sufficiency", 0.0),
    }


def build_search_plan(tables: dict[str, Any]) -> dict[str, Any]:
    """Build the 1—3 initial queries for the official CLI mother-question retrieval pipeline."""
    sufficiency = evaluate_preference_sufficiency(tables)
    if not sufficiency["ready_for_search"]:
        return {
            "ready_for_search": False,
            "ask_user": False,
            "needs_input": True,
            "errors": sufficiency.get("errors", []),
            "missing_fields": sufficiency.get("missing_fields", []),
            "reason": sufficiency.get("reason"),
            "information_sufficiency": sufficiency["information_sufficiency"],
            "search_plan": None,
        }

    validation = validate_three_tables(tables)
    user = validation["three_tables"]["user_collection"]
    themes = user["story_theme"]
    situations = user["situation"]
    decisions = user["decision_point"]
    desired = user["desired_events"]
    directions = user.get("desired_directions", [])
    conflicts = user.get("main_conflicts", [])
    required = user["required_elements"]
    forbidden = user["forbidden_elements"]
    settings = user["setting_preference"] or user.get("setting_preferences", [])
    constraints = user["character_constraints"]
    story_types = user.get("story_type_preferences", [])
    tone_preferences = user.get("tone_preferences", [])
    tone = user.get("tone") or "、".join(tone_preferences[:2])

    lanes: list[dict[str, Any]] = []
    story_wish = user.get("story_wish")
    topic = "、".join(themes[:2]) or "真实人生经历"
    if is_meaningful_story_wish(story_wish):
        lanes.append({
            "lane_id": "story_wish",
            "purpose": "保留用户原始表达，避免规范化字段遗漏其真实体验愿望",
            "query": f"{story_wish} 真实经历 亲身经历 过程 结果",
        })
    context = "；".join((situations + decisions)[:2])
    if context:
        lanes.append({
            "lane_id": "context_experience",
            "purpose": "围绕用户描述的具体处境或抉择找亲历过程",
            "query": f"{context} 亲身经历 当时怎么选择 后来怎么样",
        })
        lanes.append({
            "lane_id": "context_outcome",
            "purpose": "寻找同一处境下不同结果的故事",
            "query": f"{context} 真实经历 最后结果 后悔 变化",
        })
    if themes:
        lanes.append({
            "lane_id": "theme_story",
            "purpose": "按故事主题寻找亲历故事",
            "query": f"{topic} 真实经历 过程 转折 后来",
        })
        lanes.append({
            "lane_id": "theme_decision",
            "purpose": "按主题寻找有明确决策点的故事",
            "query": f"{topic} 人生选择 亲身经历 结果",
        })
    if decisions:
        lanes.append({
            "lane_id": "counterfactual_reflection",
            "purpose": "补充决策后的反思、后悔与另一种选择的真实后果",
            "query": f"{'、'.join(decisions[:2])} 如果当时 另一种选择 后悔 真实经历 反思",
        })
    if desired:
        lanes.append({
            "lane_id": "desired_event",
            "purpose": "命中用户希望体验的具体事件",
            "query": f"{'、'.join(desired[:3])} 真实故事 亲历 经过 结果",
        })
    if conflicts:
        lanes.append({
            "lane_id": "main_conflict",
            "purpose": "围绕用户关注的主要矛盾寻找不同处理方式和后果",
            "query": f"{'、'.join(conflicts[:3])} 真实经历 冲突 选择 结果",
        })
    if directions:
        lanes.append({
            "lane_id": "desired_direction",
            "purpose": "覆盖用户希望体验的故事走向",
            "query": f"{'、'.join(directions[:3])} 人生经历 转折 后来",
        })
    if story_types:
        lanes.append({
            "lane_id": "story_type",
            "purpose": "按用户偏好的故事类型补充检索",
            "query": f"{'、'.join(story_types[:2])} 真实人生经历 过程 结果",
        })
    if required:
        lanes.append({
            "lane_id": "required_elements",
            "purpose": "优先命中用户明确要求出现的元素",
            "query": f"{'、'.join(required[:3])} 人生经历 知乎 后来",
        })
    if settings:
        lanes.append({
            "lane_id": "setting",
            "purpose": "按故事发生环境补充检索",
            "query": f"{'、'.join(settings[:2])} 亲身经历 人生选择 后来",
        })
    if not lanes:
        lanes.append({
            "lane_id": "random_story",
            "purpose": "完全随机时寻找具有完整走向的真实人生故事",
            "query": "知乎 真实人生经历 当时 后来 结果 转折",
        })

    # The CLI retrieval pipeline expands these initial lanes through question recommend.
    queries, lanes = _unique_queries(lanes, max_queries=3)
    plan = {
        "schema_version": SEARCH_PLAN_VERSION,
        "story_theme": themes,
        "story_type_preferences": story_types,
        "situation": situations,
        "decision_point": decisions,
        "main_conflicts": conflicts,
        "desired_events": desired,
        "desired_directions": directions,
        "tone_preferences": tone_preferences,
        "setting_preferences": settings,
        "field_meta": copy.deepcopy(user.get("field_meta", {})),
        "query_lanes": lanes,
        "queries": queries,
        "target_material_count": 8,
        "hard_constraints": {
            "required_elements": required,
            "forbidden_elements": forbidden,
            "setting_preference": settings,
            "character_constraints": constraints,
        },
        "soft_preferences": {
            "desired_events": desired,
            "tone": tone,
            "character_vibe": user.get("character_vibe"),
            "extra_preferences": user["extra_preferences"],
        },
        "filters": {
            "prefer_first_person": True,
            "require_personal_experience": True,
            "require_timeline": True,
            "require_concrete_action": True,
            "prefer_decision_or_turning_point": True,
            "prefer_outcome": True,
            "exclude_opinion_only": True,
        },
        "time_budget": user["time_budget"],
        "information_sufficiency": sufficiency["information_sufficiency"],
    }
    intent = build_intent(validation["three_tables"])
    plan.update({
        "stage_goal": "寻找与用户当前故事愿望、处境和核心决策相匹配的知乎真实经历",
        "intent": intent,
        "story_direction": {
            "topic": themes,
            "scenario": situations,
            "decision_point": decisions,
            "conflicts": conflicts,
            "desired_events": desired,
            "desired_directions": directions,
            "story_type_preferences": story_types,
            "tone_preferences": tone_preferences,
            "setting_preferences": settings,
        },
        "initial_queries": queries,
        "query_strategy": {
            "story_suffixes": ["真实经历", "后来怎么样", "最后结果", "后悔吗", "亲身经历"],
            "avoid_bare_keyword_query": True,
        },
        "filters": {
            "prefer_first_person": True,
            "prefer_timeline": True,
            "prefer_decision": True,
            "prefer_consequence": True,
            "exclude_opinion": True,
            "exclude_news": True,
            "exclude_marketing": True,
        },
        "target_material_count": 8,
        "max_expanded_queries": 8,
        "question_count": intent.get("question_count", 0),
    })
    return {
        "ready_for_search": True,
        "ask_user": False,
        "errors": [],
        "information_sufficiency": sufficiency["information_sufficiency"],
        "intent": intent,
        "search_plan": plan,
    }


def _time_key(value: Any) -> str:
    return _clean(value, 120)


def _time_overlaps(left: dict[str, Any], right: dict[str, Any]) -> bool | None:
    left_start = _time_key(left.get("valid_from") or left.get("time"))
    left_end = _time_key(left.get("valid_to") or left_start)
    right_start = _time_key(right.get("valid_from") or right.get("time"))
    right_end = _time_key(right.get("valid_to") or right_start)
    if not left_start or not right_start:
        return None
    return left_start <= (right_end or "9999") and right_start <= (left_end or "9999")


def _author_scope(candidate: dict[str, Any]) -> dict[str, str]:
    source_id = _clean(candidate.get("source_id") or candidate.get("content_id"), 180) or "unknown-source"
    author_id = _clean(candidate.get("author_id") or candidate.get("author_uid"), 120)
    author_name = _clean(candidate.get("author_name"), 120) or "未知作者"
    if author_id:
        key = "zhihu-author:" + author_id
        return {
            "author_key": key,
            "subject_id": key,
            "source_subject_id": key,
            "author_id": author_id,
            "author_name": author_name,
            "identity_scope": "author_scoped",
        }
    # Never merge records by display name alone; the search CLI may not return a stable author ID.
    key = "post-scoped:" + source_id
    return {
        "author_key": key,
        "subject_id": key,
        "source_subject_id": key,
        "author_id": "",
        "author_name": author_name,
        "identity_scope": "post_scoped_no_author_id",
    }


def _body_for_evidence(candidate: dict[str, Any]) -> tuple[str, str]:
    status = _clean(candidate.get("full_text_status"), 40) or "summary_only"
    if status == "full":
        body = _clean(candidate.get("full_text") or candidate.get("content_text"), 1000000)
        return body, status
    if status == "partial":
        # Partial text is retained only as temporary, source-locatable evidence.
        return _clean(candidate.get("partial_text") or candidate.get("content_partial"), 100000), status
    # A summary can help title/queue triage, but cannot create Table 2 or Table 3 facts.
    return _clean(candidate.get("search_summary") or candidate.get("content_text"), 10000), status


def _evidence_text(value: Any) -> str:
    if isinstance(value, dict):
        for key in ("quote", "text", "excerpt", "snippet", "content"):
            if isinstance(value.get(key), str) and value[key].strip():
                return _clean(value[key], 500)
        return ""
    return _clean(value, 500)


def _evidence_present(body: str, evidence: Any) -> bool:
    quote = _evidence_text(evidence)
    if len(quote) < 4 or not body:
        return False
    return _norm(quote) in _norm(body)


def _heuristic_story_signal(text: str) -> dict[str, Any]:
    body = _clean(text, 1000000)
    first_person = bool(re.search(r"(^|[，。！？\s])我(当时|那时|后来|一直|决定|选择|开始|辞职|创业|结婚|分手|去了|回到|发现|没想到|觉得|是)", body))
    timeline = bool(re.search(r"后来|之后|第二年|几年后|那一年|当时|直到|终于|结果|最后|过了\d+年", body))
    action = bool(re.search(r"辞职|离职|创业|结婚|分手|搬家|回乡|留在|考研|复读|转行|借钱|卖掉|入职|离开|搬到|决定", body))
    turning = bool(re.search(r"没想到|结果|直到|转折|然而|但是|后来才|谁知道|意外", body))
    outcome = bool(re.search(r"最后|最终|结果是|现在我|如今|后来我|成功|失败|还清|离婚|上岸|回去了", body))
    return {
        "is_first_person": first_person,
        "is_personal_experience": first_person and action,
        "has_timeline": timeline,
        "has_concrete_action": action,
        "has_decision": bool(re.search(r"决定|选择|要不要|该不该|留下|离开|辞职|结婚|分手|创业", body)),
        "has_turning_point": turning,
        "has_outcome": outcome,
        "has_ending": outcome,
        "is_opinion_only": not (first_person and action) and bool(re.search(r"应该|建议|本质上|从理论上|首先|其次|总而言之", body)),
    }


def _normalize_score(value: Any, default: float = 0.0) -> float:
    try:
        score = float(value)
    except (TypeError, ValueError):
        return default
    if score > 1.0 and score <= 100.0:
        score /= 100.0
    return max(0.0, min(1.0, score))


def _merge_story_signal(body: str, extracted: Any) -> dict[str, Any]:
    heuristic = _heuristic_story_signal(body)
    if not isinstance(extracted, dict):
        extracted = {}
    result = {**heuristic}
    for key in (
        "is_first_person", "is_personal_experience", "has_timeline",
        "has_concrete_action", "has_decision", "has_turning_point",
        "has_outcome", "has_ending", "is_opinion_only",
    ):
        if isinstance(extracted.get(key), bool):
            result[key] = extracted[key]
    heuristic_score = (
        0.15 * bool(result["is_first_person"])
        + 0.15 * bool(result["is_personal_experience"])
        + 0.15 * bool(result["has_timeline"])
        + 0.15 * bool(result["has_concrete_action"])
        + 0.15 * bool(result["has_decision"])
        + 0.10 * bool(result["has_turning_point"])
        + 0.10 * bool(result["has_outcome"])
        + 0.05 * bool(result["has_ending"])
    )
    result["story_score"] = _normalize_score(extracted.get("story_score"), heuristic_score)
    result["is_story"] = (
        not result["is_opinion_only"]
        and (result["is_personal_experience"] or result["is_first_person"])
        and (result["has_timeline"] or result["has_concrete_action"])
        and result["story_score"] >= 0.55
    )
    return result


def _preference_match(
    user: dict[str, Any],
    candidate: dict[str, Any],
    extraction: dict[str, Any],
    body: str,
) -> dict[str, Any]:
    match = extraction.get("preference_match")
    match = match if isinstance(match, dict) else {}
    required = user["required_elements"]
    forbidden = user["forbidden_elements"]
    body_norm = _norm(body)
    found_forbidden = _strings(match.get("forbidden_elements_present"))
    for item in forbidden:
        if _norm(item) and _norm(item) in body_norm and item not in found_forbidden:
            found_forbidden.append(item)
    found_required = _strings(match.get("required_elements_present"))
    for item in required:
        if _norm(item) and _norm(item) in body_norm and item not in found_required:
            found_required.append(item)

    themes = user["story_theme"]
    theme_matches = _strings(match.get("theme_matches"))
    theme_match = match.get("theme_match")
    if isinstance(theme_match, bool):
        theme_ok: bool | None = theme_match
    elif themes and theme_matches:
        theme_ok = any(_norm(x) in {_norm(t) for t in themes} for x in theme_matches)
    elif not themes:
        theme_ok = True
    else:
        theme_ok = None

    required_missing = [item for item in required if _norm(item) not in {_norm(x) for x in found_required}]
    setting_match = match.get("setting_match")
    constraints_match = match.get("character_constraints_match")
    hard_conflicts = bool(
        found_forbidden
        or required_missing
        or theme_ok is False
        or setting_match is False
        or constraints_match is False
    )
    unknowns = []
    if theme_ok is None:
        unknowns.append("theme_match")
    if required_missing:
        unknowns.append("required_elements")
    if user["setting_preference"] and setting_match is None:
        unknowns.append("setting_match")
    if user["character_constraints"] and constraints_match is None:
        unknowns.append("character_constraints_match")
    score = _normalize_score(match.get("score"), 0.65 if theme_ok is True else 0.45)
    return {
        "theme_match": theme_ok,
        "theme_matches": theme_matches,
        "required_elements_present": found_required,
        "required_elements_missing": required_missing,
        "forbidden_elements_present": found_forbidden,
        "setting_match": setting_match,
        "character_constraints_match": constraints_match,
        "tone_match": match.get("tone_match"),
        "score": score,
        "hard_conflict": hard_conflicts,
        "needs_review": bool(unknowns),
        "unknowns": unknowns,
    }


def _fragment_text(fragment: dict[str, Any]) -> str:
    fields = (
        "source_anchor", "action", "decision", "trigger",
        "stated_reason", "consequence", "scene_text",
    )
    return " ".join(_clean(fragment.get(key), 800) for key in fields if _has_value(fragment.get(key)))


def _fragment_preference_match(
    user: dict[str, Any],
    candidate: dict[str, Any],
    extraction: dict[str, Any],
    fragment: dict[str, Any],
    body: str,
) -> dict[str, Any]:
    post_match = extraction.get("preference_match")
    post_match = post_match if isinstance(post_match, dict) else {}
    event_match = fragment.get("preference_match")
    event_match = event_match if isinstance(event_match, dict) else {}
    merged = {**post_match, **event_match}
    for field in ("required_elements_present", "forbidden_elements_present"):
        if field not in event_match:
            merged[field] = []
    # Never use the whole post body to satisfy a fragment-level requirement.
    # Each event must support its own Table 1 match through its own text/evidence.
    fragment_body = _fragment_text(fragment)
    result = _preference_match(
        user, candidate, {"preference_match": merged}, fragment_body
    )
    result["evaluation_scope"] = "event_fragment"
    return result


def _title_screen(user: dict[str, Any], candidate: dict[str, Any], extraction: dict[str, Any]) -> dict[str, Any]:
    screen = extraction.get("title_screen")
    screen = screen if isinstance(screen, dict) else {}
    explicit = screen.get("is_relevant", screen.get("relevant"))
    reason = _clean(screen.get("reason"), 240)
    if isinstance(explicit, bool):
        return {"is_relevant": explicit, "status": "model_screened", "reason": reason}
    title_norm = _norm(candidate.get("title"))
    summary_norm = _norm(candidate.get("search_summary") or candidate.get("content_text"))
    anchors = (
        user["story_theme"] + user["situation"] + user["decision_point"]
        + user["desired_events"] + user["required_elements"]
        + user.get("main_conflicts", []) + user.get("desired_directions", [])
    )
    title_hits = [item for item in anchors if _norm(item) and _norm(item) in title_norm]
    if title_hits:
        return {"is_relevant": True, "status": "title_anchor_match", "matched_anchors": title_hits}
    summary_hits = [item for item in anchors if _norm(item) and _norm(item) in summary_norm]
    if summary_hits:
        return {"is_relevant": True, "status": "summary_anchor_match", "matched_anchors": summary_hits}
    return {
        "is_relevant": None,
        "status": "needs_model_review",
        "reason": reason or "标题和摘要没有直接命中表一锚点，需要结合母问题和正文判断。",
    }


def _fact_records(
    candidate: dict[str, Any],
    extraction: dict[str, Any],
    scope: dict[str, str],
    body: str,
    review: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    records = []
    for index, raw in enumerate(extraction.get("character_facts") or []):
        if not isinstance(raw, dict):
            continue
        attribute = _clean(raw.get("attribute"), 120)
        if _is_mutable_state_attribute(attribute):
            if review is not None:
                review.append({
                    "candidate_id": candidate.get("source_id"),
                    "item_type": "misclassified_table2_state",
                    "reason": "年龄、职业、经济、感情、心理、居住等可演化状态应进入表三，不能锁入表二。",
                    "proposed": copy.deepcopy(raw),
                })
            continue
        evidence = _evidence_text(raw.get("evidence") or raw.get("source_anchor"))
        source_type = _clean(raw.get("source_type"), 40) or "model_inference"
        if source_type == "user_confirmed":
            source_type = "model_inference"
        explicit = source_type == "source_explicit" and _evidence_present(body, evidence)
        if source_type == "source_explicit" and not explicit:
            source_type = "model_inference"
        fact = {
            **copy.deepcopy(raw),
            "fact_id": _clean(raw.get("fact_id"), 180) or f"{candidate.get('content_id')}:fact:{index + 1}",
            "subject_id": scope["subject_id"],
            "author_key": scope["author_key"],
            "author_id": scope["author_id"] or None,
            "author_name": scope["author_name"],
            "identity_scope": scope["identity_scope"],
            "source_post_id": _clean(candidate.get("content_id") or candidate.get("source_id"), 180),
            "evidence": evidence or None,
            "source_type": source_type,
            "usable_as_hard_fact": explicit,
        }
        if not fact.get("category"):
            fact["category"] = "unclassified"
        if not fact.get("attribute"):
            fact["attribute"] = "unclassified"
        if not _has_value(fact.get("value")):
            continue
        if not fact.get("fact_type"):
            fact["fact_type"] = "unclassified"
            fact["usable_as_hard_fact"] = False
        records.append(fact)
    return records


def _state_records(candidate: dict[str, Any], extraction: dict[str, Any], scope: dict[str, str], body: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    records = []
    review = []
    for index, raw in enumerate(extraction.get("state_timeline") or []):
        if not isinstance(raw, dict):
            continue
        evidence = _evidence_text(raw.get("evidence") or raw.get("source_anchor"))
        source_type = _clean(raw.get("source_type"), 40) or "model_inference"
        evidence_ok = _evidence_present(body, evidence)
        required = (
            raw.get("attribute"), raw.get("before"), raw.get("after"),
            raw.get("event_id"), raw.get("time"), raw.get("cause"), evidence,
        )
        if not all(_has_value(x) for x in required) or not evidence_ok:
            review.append({
                "candidate_id": candidate.get("source_id"),
                "item_type": "state_transition",
                "reason": "状态变化缺少可定位的前后态、事件、时间、原因或原文证据",
                "proposed": copy.deepcopy(raw),
            })
            continue
        if source_type == "source_explicit" and not evidence_ok:
            source_type = "model_inference"
        state = {
            **copy.deepcopy(raw),
            "state_id": _clean(raw.get("state_id"), 180) or f"{candidate.get('content_id')}:state:{index + 1}",
            "subject_id": scope["subject_id"],
            "author_key": scope["author_key"],
            "source_post_id": _clean(candidate.get("content_id") or candidate.get("source_id"), 180),
            "evidence": evidence,
            "source_type": source_type,
            "status": "accepted" if source_type == "source_explicit" else "needs_review",
            "usable_for_continuity": source_type == "source_explicit",
        }
        if not state["usable_for_continuity"]:
            review.append({
                "candidate_id": candidate.get("source_id"),
                "item_type": "state_transition",
                "reason": "状态变化只有模型推断，不能作为已确认的状态衔接依据",
                "proposed": copy.deepcopy(raw),
            })
        records.append(state)
    return records, review


def _event_records(
    candidate: dict[str, Any],
    extraction: dict[str, Any],
    scope: dict[str, str],
    body: str,
    story_signal: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    records = []
    review = []
    source_post_id = _clean(candidate.get("content_id") or candidate.get("source_id"), 180)
    events = extraction.get("events") or extraction.get("event_fragments") or []
    for index, raw in enumerate(events):
        if not isinstance(raw, dict):
            continue
        anchor = _evidence_text(raw.get("source_anchor") or raw.get("evidence"))
        source_type = _clean(raw.get("source_type"), 40) or "model_inference"
        evidence_ok = _evidence_present(body, anchor)
        action = _clean(raw.get("action") or raw.get("event_summary"), 500)
        if not action or not anchor or not evidence_ok:
            review.append({
                "candidate_id": candidate.get("source_id"),
                "item_type": "event_fragment",
                "reason": "事件片段缺少具体行动或无法在完整原文中定位证据锚点",
                "proposed": copy.deepcopy(raw),
            })
        fragment_id = _clean(raw.get("fragment_id"), 180) or f"{source_post_id}:event:{index + 1}"
        records.append({
            **copy.deepcopy(raw),
            "fragment_id": fragment_id,
            "event_id": _clean(raw.get("event_id"), 180) or fragment_id,
            "source_post_id": source_post_id,
            "source_id": _clean(candidate.get("source_id"), 180),
            "subject_id": scope["subject_id"],
            "author_key": scope["author_key"],
            "author_id": scope["author_id"] or None,
            "author_name": scope["author_name"],
            "identity_scope": scope["identity_scope"],
            "event_sequence": raw.get("event_sequence", index + 1),
            "event_role": _clean(raw.get("event_role") or raw.get("role"), 60) or "middle",
            "time": _clean(raw.get("time"), 120) or None,
            "action": action or None,
            "consequence": _clean(raw.get("consequence"), 500) or None,
            "source_anchor": anchor or None,
            "state_before": copy.deepcopy(raw.get("state_before") or raw.get("before_state") or raw.get("before")),
            "state_after": copy.deepcopy(raw.get("state_after") or raw.get("after_state") or raw.get("after")),
            "before": copy.deepcopy(raw.get("before") or raw.get("state_before") or raw.get("before_state")),
            "after": copy.deepcopy(raw.get("after") or raw.get("state_after") or raw.get("after_state")),
            "cause": _clean(raw.get("cause") or raw.get("stated_reason"), 500) or None,
            "trigger": _clean(raw.get("trigger"), 500) or None,
            "decision": _clean(raw.get("decision"), 500) or None,
            "stated_reason": _clean(raw.get("stated_reason"), 500) or None,
            "constraint": _clean(raw.get("constraint"), 500) or None,
            "preference_match": copy.deepcopy(raw.get("preference_match") or {}),
            "non_transferable_facts": _strings(raw.get("non_transferable_facts")),
            "transferable_elements": _strings(raw.get("transferable_elements")),
            "evidence_status": "verified" if evidence_ok else "unverified",
            "source_type": source_type if evidence_ok and source_type == "source_explicit" else "model_inference",
            "usable_for_story": bool(
                evidence_ok
                and source_type == "source_explicit"
                and story_signal.get("is_story")
            ),
            "requires": _strings(raw.get("requires")),
            "forbids": _strings(raw.get("forbids")),
            "direction": _clean(raw.get("direction") or raw.get("story_direction"), 160) or None,
            "ending_status": _clean(raw.get("ending_status"), 80) or None,
        })
    return records, review


def _check_fact_conflicts(
    existing_facts: list[dict[str, Any]],
    proposed_facts: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    findings = []
    comparable = list(existing_facts)
    for proposed in proposed_facts:
        if not proposed.get("usable_as_hard_fact"):
            continue
        matches = [
            item for item in comparable
            if item.get("subject_id") == proposed.get("subject_id")
            and item.get("category") == proposed.get("category")
            and item.get("attribute") == proposed.get("attribute")
            and item.get("usable_as_hard_fact", True)
            and item.get("fact_id") != proposed.get("fact_id")
        ]
        for existing in matches:
            if existing.get("value") == proposed.get("value"):
                continue
            immutable = (
                existing.get("fact_type") in {"immutable_fact", "stable_identity"}
                or proposed.get("fact_type") in {"immutable_fact", "stable_identity"}
            )
            existing_has_period = any(existing.get(key) for key in ("valid_from", "valid_to", "time"))
            proposed_has_period = any(proposed.get(key) for key in ("valid_from", "valid_to", "time"))
            overlap = (
                True
                if immutable and (not existing_has_period or not proposed_has_period)
                else _time_overlaps(existing, proposed)
            )
            if overlap is True and immutable:
                findings.append({
                    "status": "HARD_CONFLICT",
                    "blocking": True,
                    "existing_fact_id": existing.get("fact_id"),
                    "candidate_fact_id": proposed.get("fact_id"),
                    "reason": "同一来源人物、同一属性、重叠有效时间内出现互斥不可演化事实",
                })
            elif overlap is None:
                findings.append({
                    "status": "NEEDS_REVIEW",
                    "blocking": True,
                    "existing_fact_id": existing.get("fact_id"),
                    "candidate_fact_id": proposed.get("fact_id"),
                    "reason": "事实值不同，但时间范围不足以判断是否为真实变化",
                })
            elif not proposed.get("transition_evidence"):
                findings.append({
                    "status": "NEEDS_REVIEW",
                    "blocking": True,
                    "existing_fact_id": existing.get("fact_id"),
                    "candidate_fact_id": proposed.get("fact_id"),
                    "reason": "事实变化缺少明确事件证据",
                })
        # Later facts in this same post must also be compared with earlier ones.
        comparable.append(proposed)
    return findings


def _state_map(value: Any) -> dict[str, str]:
    if isinstance(value, dict):
        return {_norm(key): _norm(item) for key, item in value.items() if _has_value(item)}
    if isinstance(value, list):
        return {
            _norm(item.get("attribute")): _norm(item.get("after"))
            for item in value
            if isinstance(item, dict) and _has_value(item.get("attribute")) and _has_value(item.get("after"))
        }
    return {}


def _fragment_before_map(fragment: dict[str, Any]) -> dict[str, str]:
    raw = fragment.get("state_before") or fragment.get("before_state")
    if isinstance(raw, dict):
        return {_norm(key): _norm(value) for key, value in raw.items() if _has_value(value)}
    if isinstance(raw, list):
        return {
            _norm(item.get("attribute")): _norm(item.get("before") or item.get("value"))
            for item in raw
            if isinstance(item, dict) and _has_value(item.get("attribute"))
        }
    if _has_value(raw):
        attribute = fragment.get("state_attribute") or fragment.get("attribute")
        if _has_value(attribute):
            return {_norm(attribute): _norm(raw)}
    return {}


def _continuity_type(
    subject_id: str,
    fragments: list[dict[str, Any]],
    current_state: dict[str, Any] | None,
    state_transitions: list[dict[str, Any]] | None = None,
) -> tuple[str, float, str]:
    states = _state_map(
        current_state.get("states") or current_state.get("state") or {}
        if isinstance(current_state, dict) else {}
    )
    current_subject = _clean(current_state.get("subject_id"), 180) if isinstance(current_state, dict) else ""
    transitions = [
        item for item in (state_transitions or [])
        if isinstance(item, dict) and item.get("usable_for_continuity")
    ]
    expected_before: dict[str, str] = {}
    for transition in transitions:
        attribute = _norm(transition.get("attribute"))
        before = _norm(transition.get("before"))
        if attribute and before:
            expected_before[attribute] = before
    for fragment in fragments:
        fragment_before = _fragment_before_map(fragment)
        if not fragment_before:
            raw_before = fragment.get("state_before") or fragment.get("before_state")
            if (
                isinstance(raw_before, list)
                and len(raw_before) == 1
                and not isinstance(raw_before[0], dict)
                and len(states) == 1
                and _has_value(raw_before[0])
            ):
                only_attribute = next(iter(states))
                fragment_before = {only_attribute: _norm(raw_before[0])}
        expected_before.update(fragment_before)

    required = [item for fragment in fragments for item in fragment.get("requires", [])]
    forbidden = [item for fragment in fragments for item in fragment.get("forbids", [])]
    positive_conditions = bool(expected_before) or any(
        isinstance(item, str) and "=" in item and all(part.strip() for part in item.split("=", 1))
        for item in required
    )

    if not isinstance(current_state, dict):
        if positive_conditions:
            return "independent_story", 0.60, "没有既有路线状态；该片段有明确起始前置条件，可作为独立开局，但不得移植作者个人事实。"
        return "thematic_parallel", 0.45, "没有既有路线状态，且片段没有明确前置状态；只能作为主题平行参考。"

    if current_subject and current_subject == subject_id:
        if not expected_before:
            return "same_author_alternative", 0.72, "同一来源人物，但没有可核验的事件前态；只能作为备选事件。"
        missing = [attribute for attribute in expected_before if attribute not in states]
        mismatches = [
            attribute for attribute, before in expected_before.items()
            if attribute in states and states[attribute] != before
        ]
        if mismatches:
            return "needs_review", 0.20, "同一人物的事件前态与当前状态不一致，不能直接接续。"
        if missing:
            return "needs_review", 0.25, "同一人物的事件前态缺少当前状态依据。"
        return "direct_continuation", 1.0, "同一来源人物，且事件前态与当前状态逐项相接。"

    unresolved = []
    conflicts = []
    for attribute, expected in expected_before.items():
        actual = states.get(attribute)
        if actual is None:
            unresolved.append(f"{attribute}={expected}")
        elif actual != expected:
            conflicts.append(f"{attribute}={expected}")

    for condition in required:
        key, sep, expected = str(condition).partition("=")
        if not sep or not key.strip() or not expected.strip():
            unresolved.append(str(condition))
            continue
        actual = states.get(_norm(key))
        if actual is None:
            unresolved.append(str(condition))
        elif actual != _norm(expected):
            conflicts.append(str(condition))

    for condition in forbidden:
        key, sep, expected = str(condition).partition("=")
        if sep and key.strip() and expected.strip() and states.get(_norm(key)) == _norm(expected):
            conflicts.append(str(condition))

    if conflicts:
        return "rejected_incompatible", 0.0, "候选事件的前置状态或禁止条件与当前路线状态冲突。"
    if unresolved:
        return "needs_review", 0.25, "候选事件的前置状态无法由当前路线证据确认。"
    if not positive_conditions:
        return "thematic_parallel", 0.45, "不同作者且没有可验证的正向事件前置条件；只能作为主题平行素材。"
    return (
        "compatible_cross_story",
        0.82,
        "作者不同：明确前置条件与当前状态相容；只复用事件模式，不合并人物事实或人生状态。",
    )



def _production_blockers(source: dict[str, Any]) -> list[str]:
    blockers = []
    if source.get("source_verified") not in (True, "verified"):
        blockers.append("source_verification")
    if source.get("author_permission_status") not in (True, "approved"):
        blockers.append("author_permission")
    if source.get("human_review_status") not in (True, "approved"):
        blockers.append("human_review")
    if source.get("privacy_review_status") not in (True, "approved"):
        blockers.append("privacy_review")
    if source.get("publish_status") not in (True, "published"):
        blockers.append("publish_status")
    if source.get("withdrawn"):
        blockers.append("withdrawn")
    return blockers


def _rank_score(
    preference: dict[str, Any],
    story_signal: dict[str, Any],
    continuity_score: float,
    evidence_score: float,
    community: dict[str, Any],
) -> float:
    likes = max(0, int(community.get("vote_up_count") or 0))
    comments = max(0, int(community.get("comment_count") or 0))
    # Community feedback is deliberately capped at 5% of the total.
    community_score = min(1.0, (math.log1p(likes) + 0.5 * math.log1p(comments)) / 12.0)
    outcome_score = 1.0 if story_signal.get("has_outcome") else 0.45
    score = (
        0.30 * preference.get("score", 0.0)
        + 0.25 * story_signal.get("story_score", 0.0)
        + 0.25 * continuity_score
        + 0.10 * evidence_score
        + 0.05 * outcome_score
        + 0.05 * community_score
    )
    return round(max(0.0, min(1.0, score)), 4)


def _weighted_sample_without_replacement(
    items: list[dict[str, Any]],
    count: int,
    seed: int | str | None,
) -> list[dict[str, Any]]:
    pool = list(items)
    rng = random.Random(seed)
    selected = []
    for _ in range(min(max(0, count), len(pool))):
        weights = [max(0.001, float(item.get("rank_score") or 0.001)) for item in pool]
        total = sum(weights)
        point = rng.random() * total
        cursor = 0.0
        chosen_index = len(pool) - 1
        for index, weight in enumerate(weights):
            cursor += weight
            if point <= cursor:
                chosen_index = index
                break
        selected.append(pool.pop(chosen_index))
    return selected


def build_material_library(
    tables: dict[str, Any],
    candidates: list[dict[str, Any]],
    select_count: int = 5,
    seed: int | str | None = None,
    current_state: dict[str, Any] | None = None,
    search_plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Filter each event fragment with Table 1/2/3 before ranking or random selection."""
    validation = validate_three_tables(tables)
    if not validation["valid"]:
        return {
            "ok": False,
            "status": "invalid_three_tables",
            "errors": validation["errors"],
            "story_material_library": None,
        }
    if not isinstance(candidates, list):
        return {
            "ok": False,
            "status": "invalid_candidates",
            "errors": ["candidates 必须是数组"],
            "story_material_library": None,
        }

    updated = validation["three_tables"]
    user = updated["user_collection"]
    existing_facts = list(updated["character_facts"])
    existing_states = list(updated["state_timeline"])
    existing_causes = list(updated["causality_ledger"])
    if current_state is None and existing_states:
        subjects = {item.get("subject_id") for item in existing_states if item.get("subject_id")}
        if len(subjects) == 1:
            subject = next(iter(subjects))
            route_states = {}
            for item in existing_states:
                if item.get("subject_id") == subject and item.get("usable_for_continuity"):
                    route_states[item.get("attribute")] = item.get("after")
            current_state = {"subject_id": subject, "states": route_states}

    sources: list[dict[str, Any]] = []
    authors: dict[str, dict[str, Any]] = {}
    fragments: list[dict[str, Any]] = []
    eligible: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    rejected_fragments: list[dict[str, Any]] = []
    pending_fulltext: list[dict[str, Any]] = []
    unavailable_sources: list[dict[str, Any]] = []
    review_queue: list[dict[str, Any]] = list(validation.get("review_items") or [])
    candidate_summaries: list[dict[str, Any]] = []
    extracted_facts: list[dict[str, Any]] = []
    extracted_states: list[dict[str, Any]] = []

    for index, candidate in enumerate(candidates):
        if not isinstance(candidate, dict):
            rejected.append({"candidate_index": index, "reason": "候选不是对象", "status": "invalid"})
            continue

        source_id = _clean(candidate.get("source_id") or candidate.get("content_id"), 180) or f"candidate:{index}"
        content_id = _clean(candidate.get("content_id") or source_id, 180)
        scope = _author_scope({**candidate, "source_id": source_id})
        body, full_text_status = _body_for_evidence(candidate)
        source = {
            "source_id": source_id,
            "content_id": content_id,
            "content_type": _clean(candidate.get("content_type"), 40) or None,
            "title": _clean(candidate.get("title"), 500),
            "author_name": scope["author_name"],
            "author_id": scope["author_id"] or None,
            "subject_id": scope["subject_id"],
            "identity_scope": scope["identity_scope"],
            "url": _clean(candidate.get("url") or candidate.get("source_url"), 1200) or None,
            "source_url": _clean(candidate.get("source_url") or candidate.get("url"), 1200) or None,
            "question_id": _clean(candidate.get("question_id"), 180) or None,
            "published_at": candidate.get("published_at"),
            "updated_at": candidate.get("updated_at"),
            "vote_up_count": candidate.get("vote_up_count", candidate.get("voteup_count", 0)),
            "comment_count": candidate.get("comment_count", 0),
            "collect_count": candidate.get("collect_count", 0),
            "content_length": candidate.get("content_length"),
            "matched_queries": _strings(candidate.get("matched_queries")),
            "retrieved_at": candidate.get("retrieved_at"),
            "search_summary": _clean(candidate.get("search_summary"), 4000),
            "partial_text": body if full_text_status == "partial" else None,
            "partial_evidence": [],
            "title_screen": None,
            "source_verified": candidate.get("source_verified", False),
            "full_text_status": full_text_status,
            "author_permission_status": candidate.get("author_permission_status", "pending"),
            "human_review_status": candidate.get("human_review_status", "pending"),
            "privacy_review_status": candidate.get("privacy_review_status", "pending"),
            "publish_status": candidate.get("publish_status", "draft"),
            "withdrawn": bool(candidate.get("withdrawn", False)),
        }
        sources.append(source)
        authors.setdefault(scope["subject_id"], {
            "subject_id": scope["subject_id"],
            "author_key": scope["author_key"],
            "author_id": scope["author_id"] or None,
            "author_name": scope["author_name"],
            "identity_scope": scope["identity_scope"],
            "fact_ids": [],
            "state_ids": [],
            "source_ids": [],
        })
        authors[scope["subject_id"]]["source_ids"].append(source_id)

        if full_text_status != "full" or not body:
            extraction_preview = candidate.get("extraction")
            extraction_preview = extraction_preview if isinstance(extraction_preview, dict) else {}
            title_screen = _title_screen(user, candidate, extraction_preview)
            source["title_screen"] = title_screen

            if full_text_status == "partial":
                anchors = candidate.get("partial_evidence") or candidate.get("evidence_anchors") or []
                if isinstance(anchors, list):
                    source["partial_evidence"] = [
                        _evidence_text(item.get("evidence") if isinstance(item, dict) else item)
                        for item in anchors
                        if _evidence_present(body, item.get("evidence") if isinstance(item, dict) else item)
                    ]
                reason = "仅取得部分正文；已保留可在该部分原文定位的临时证据，不能建立表二硬事实、表三已确认状态或完整事件片段。"
                queue_status = "partial"
            elif full_text_status == "unavailable":
                reason = "原文读取不可用；该来源不进入合格素材池。"
                unavailable_sources.append({
                    "source_id": source_id,
                    "content_id": content_id,
                    "title": source["title"],
                    "author_name": source["author_name"],
                    "url": source["url"],
                    "full_text_status": "unavailable",
                    "title_screen": title_screen,
                    "reason": reason,
                })
                candidate_summaries.append({
                    "source_id": source_id,
                    "status": "unavailable",
                    "subject_id": scope["subject_id"],
                    "identity_scope": scope["identity_scope"],
                    "title_screen": title_screen,
                    "fragment_decisions": [],
                })
                continue
            elif full_text_status == "summary_only":
                reason = "当前只有搜索摘要；只允许标题/摘要初筛，不能据此建立表二硬事实、表三状态变化或完整事件片段。"
                queue_status = "summary_only"
            else:
                reason = "正文状态或正文内容不完整；需要取得可核验的完整原文。"
                queue_status = full_text_status

            pending_fulltext.append({
                "source_id": source_id,
                "content_id": content_id,
                "title": source["title"],
                "author_name": source["author_name"],
                "url": source["url"],
                "full_text_status": queue_status,
                "title_screen": title_screen,
                "partial_text": source["partial_text"] if queue_status == "partial" else None,
                "partial_evidence": copy.deepcopy(source["partial_evidence"]),
                "reason": reason,
            })
            candidate_summaries.append({
                "source_id": source_id,
                "status": "pending_fulltext",
                "full_text_status": queue_status,
                "subject_id": scope["subject_id"],
                "identity_scope": scope["identity_scope"],
                "title_screen": title_screen,
                "fragment_decisions": [],
            })
            continue

        extraction = candidate.get("extraction")
        extraction = extraction if isinstance(extraction, dict) else {}
        title_screen = _title_screen(user, candidate, extraction)
        story_signal = _merge_story_signal(body, extraction.get("story_signal"))
        narrative_relation = _clean(
            extraction.get("narrative_relation") or candidate.get("narrative_relation"),
            40,
        )
        if not narrative_relation:
            narrative_relation = (
                "firsthand_story"
                if story_signal.get("is_first_person") and story_signal.get("is_personal_experience")
                else "unknown"
            )
        source["narrative_relation"] = narrative_relation
        post_preference = _preference_match(user, candidate, extraction, body)
        proposed_facts = _fact_records(candidate, extraction, scope, body, review_queue)
        proposed_states, state_review = _state_records(candidate, extraction, scope, body)
        extracted_facts.extend(proposed_facts)
        extracted_states.extend(proposed_states)
        proposed_fragments, event_review = _event_records(
            candidate, extraction, scope, body, story_signal
        )
        review_queue.extend(state_review)
        review_queue.extend(event_review)

        fact_findings = _check_fact_conflicts(existing_facts, proposed_facts)
        hard_conflict = any(item.get("status") == "HARD_CONFLICT" for item in fact_findings)
        blocking_fact_review = any(item.get("blocking") for item in fact_findings)
        for finding in fact_findings:
            review_queue.append({"source_id": source_id, **finding})

        # Keep source facts author-scoped. They never become another author's facts.
        for fact in proposed_facts:
            if fact.get("usable_as_hard_fact") or fact.get("source_type") == "model_inference":
                if not any(x.get("fact_id") == fact.get("fact_id") for x in existing_facts):
                    existing_facts.append(fact)
                    authors[scope["subject_id"]]["fact_ids"].append(fact["fact_id"])
        for state in proposed_states:
            if state.get("usable_for_continuity"):
                if not any(x.get("state_id") == state.get("state_id") for x in existing_states):
                    existing_states.append(state)
                    authors[scope["subject_id"]]["state_ids"].append(state["state_id"])
        for state in proposed_states:
            if state.get("usable_for_continuity"):
                existing_causes.append({
                    "causality_id": f"{state['state_id']}:cause",
                    "subject_id": scope["subject_id"],
                    "event_id": state["event_id"],
                    "cause": state["cause"],
                    "time": state["time"],
                    "evidence": state["evidence"],
                    "source_post_id": state["source_post_id"],
                })

        # Post-level gates. Fragment-specific preference and continuity are evaluated below.
        post_status = None
        post_reason = None
        if not source["url"] or not content_id:
            post_status, post_reason = "SOURCE_REFERENCE_INCOMPLETE", "候选缺少可回溯的知乎 content_id 或原帖 URL。"
        elif title_screen["is_relevant"] is False:
            post_status, post_reason = "TITLE_MISMATCH", title_screen.get("reason") or "标题初筛与表一检索范围不符。"
        elif hard_conflict:
            post_status, post_reason = "HARD_CONFLICT", "同一来源人物的不可演化基准事实发生硬冲突。"
        elif blocking_fact_review:
            post_status, post_reason = "NEEDS_REVIEW", "人物基准事实存在未解决冲突或时间歧义。"
        elif not story_signal["is_story"]:
            post_status, post_reason = "NOT_A_PERSONAL_STORY", "正文缺少足够的亲历、时间线、具体行动或故事转折信号。"
        elif not proposed_fragments:
            post_status, post_reason = "NO_EVENT_FRAGMENT", "没有提取出可定位到原文的独立事件片段。"

        fragment_decisions = []
        candidate_eligible = []
        candidate_rejected = []
        for fragment in proposed_fragments:
            fragment_id = fragment["fragment_id"]
            related_states = [
                state for state in proposed_states
                if state.get("event_id") == fragment.get("event_id")
            ]
            related_state_review = [
                item for item in state_review
                if isinstance(item.get("proposed"), dict)
                and item["proposed"].get("event_id") == fragment.get("event_id")
            ]
            has_fragment_state = bool(
                fragment.get("state_after") is not None
                or fragment.get("state_transition_required")
            )
            missing_linked_state = has_fragment_state and not related_states and not related_state_review

            fragment_preference = _fragment_preference_match(
                user, candidate, extraction, fragment, body
            )
            continuity_type, continuity_score, continuity_reason = _continuity_type(
                scope["subject_id"], [fragment], current_state, related_states
            )

            if post_status:
                status, reason = post_status, post_reason
            elif not fragment.get("usable_for_story"):
                status, reason = "EVENT_EVIDENCE_INSUFFICIENT", "事件片段缺少完整正文中可定位的原文证据。"
            elif fragment_preference["hard_conflict"]:
                status, reason = "PREFERENCE_CONFLICT", "该事件片段违反表一的必选、主题或禁忌条件。"
            elif fragment_preference["needs_review"]:
                status, reason = "NEEDS_REVIEW", "该事件片段的主题、必选元素、场景或人物限制缺少证据。"
            elif related_state_review or missing_linked_state:
                status, reason = "NEEDS_REVIEW", "该事件关联的状态变化缺少完整的事件、时间、原因或原文证据。"
            elif any(not state.get("usable_for_continuity") for state in related_states):
                status, reason = "NEEDS_REVIEW", "该事件关联的状态变化尚未被原文证据确认。"
            elif continuity_type == "needs_review":
                status, reason = "NEEDS_REVIEW", continuity_reason
            elif continuity_type in {"rejected_incompatible", "thematic_parallel"}:
                status, reason = "NOT_CONTINUOUS", continuity_reason
            else:
                status, reason = "ELIGIBLE", continuity_reason

            evidence_score = 1.0 if fragment.get("usable_for_story") else 0.0
            community = {
                "vote_up_count": candidate.get("vote_up_count", 0),
                "comment_count": candidate.get("comment_count", 0),
            }
            rank_score = _rank_score(
                fragment_preference, story_signal, continuity_score, evidence_score, community
            )
            direction = (
                _clean(fragment.get("direction"), 180)
                or _clean(
                    (extraction.get("story_direction") or {}).get("direction")
                    if isinstance(extraction.get("story_direction"), dict)
                    else extraction.get("story_direction"),
                    180,
                )
                or "未分类"
            )
            if status == "ELIGIBLE":
                selection_status = (
                    "qualified_direct"
                    if continuity_type in {"direct_continuation", "independent_story"}
                    else "qualified_adaptable"
                )
            elif status == "NOT_CONTINUOUS" and continuity_type == "thematic_parallel":
                selection_status = "parallel_only"
            elif status == "NEEDS_REVIEW":
                selection_status = "needs_review"
            else:
                selection_status = "rejected"

            table1_status = (
                "hard_mismatch" if fragment_preference["hard_conflict"]
                else "unknown" if fragment_preference["needs_review"]
                else "matched" if fragment_preference["theme_match"] is True
                else "soft_mismatch"
            )
            table2_status = (
                "conflict" if hard_conflict
                else "partial" if blocking_fact_review
                else "compatible"
            )
            table3_status = (
                "compatible" if continuity_type == "direct_continuation"
                else "bridgeable" if continuity_type in {"compatible_cross_story", "same_author_alternative", "independent_story"}
                else "parallel" if continuity_type == "thematic_parallel"
                else "incompatible" if continuity_type == "rejected_incompatible"
                else "unknown"
            )

            fragment_blockers = _production_blockers(source)
            hard_blockers = fragment_blockers
            if review_relaxed():
                # 只保留"来源核验"这一条硬门槛，其余审核项继续记录但不阻断
                hard_blockers = [b for b in fragment_blockers if b == "source_verification"]
            selection_eligible = status == "ELIGIBLE" and bool(fragment.get("usable_for_story"))
            production_eligible = selection_eligible and not hard_blockers
            fragment.update({
                "selection_eligible": selection_eligible,
                "production_eligible": production_eligible,
                "production_blockers": fragment_blockers,
                "review_relaxed": review_relaxed(),
                "story_direction": direction,
                "title_screen": title_screen,
                "continuity_type": continuity_type,
                "continuity_reason": continuity_reason,
                "preference_match": fragment_preference,
                "story_signal": story_signal,
                "rank_score": rank_score,
                "candidate_status": status,
                "selection_status": selection_status,
                "selection_reason": reason,
                "table1_preference_match": {"status": table1_status, "result": fragment_preference},
                "table2_fact_compatibility": {
                    "status": table2_status,
                    "findings": fact_findings,
                    "non_transferable_facts": _strings(fragment.get("non_transferable_facts")),
                    "transferable_elements": _strings(fragment.get("transferable_elements")),
                },
                "table3_state_compatibility": {
                    "status": table3_status,
                    "transition_ids": [item.get("state_id") for item in related_states],
                    "reason": continuity_reason,
                },
                "source_url": source["url"],
                "source_title": source["title"],
                "playable": production_eligible,
                "playable_blockers": fragment_blockers,
            })
            fragments.append(fragment)
            decision = {
                "fragment_id": fragment_id,
                "event_id": fragment.get("event_id"),
                "status": status,
                "selection_status": selection_status,
                "reason": reason,
                "table1_status": table1_status,
                "table2_status": table2_status,
                "table3_status": table3_status,
                "continuity_type": continuity_type,
                "rank_score": rank_score,
                "selection_eligible": selection_eligible,
                "production_eligible": production_eligible,
            }
            fragment_decisions.append(decision)
            if status == "ELIGIBLE" and fragment.get("usable_for_story"):
                eligible.append(fragment)
                candidate_eligible.append(fragment)
            else:
                rejected_fragments.append({
                    "source_id": source_id,
                    "fragment_id": fragment_id,
                    "title": source["title"],
                    "status": status,
                    "selection_status": selection_status,
                    "reason": reason,
                    "rank_score": rank_score,
                })
                candidate_rejected.append(decision)

        if post_status:
            overall_status, overall_reason = post_status, post_reason
        elif candidate_eligible and candidate_rejected:
            overall_status, overall_reason = "PARTIAL_ELIGIBLE", "帖子中有部分事件片段通过筛选；未通过的片段已单独排除。"
        elif candidate_eligible:
            overall_status, overall_reason = "ELIGIBLE", "帖子中的事件片段均通过各自的三表筛选。"
        elif not proposed_fragments:
            overall_status, overall_reason = "NO_EVENT_FRAGMENT", "没有可用的独立事件片段。"
        else:
            preferred = next(
                (item for item in fragment_decisions if item["status"] in {"HARD_CONFLICT", "PREFERENCE_CONFLICT", "NEEDS_REVIEW", "NOT_CONTINUOUS"}),
                fragment_decisions[0],
            )
            overall_status, overall_reason = preferred["status"], preferred["reason"]

        continuity_types = list(dict.fromkeys(item["continuity_type"] for item in fragment_decisions))
        candidate_summaries.append({
            "source_id": source_id,
            "subject_id": scope["subject_id"],
            "identity_scope": scope["identity_scope"],
            "status": overall_status,
            "post_level_status": post_status or "PASSED",
            "reason": overall_reason,
            "story_score": story_signal["story_score"],
            "post_preference_score": post_preference["score"],
            "continuity_type": continuity_types[0] if len(continuity_types) == 1 else "mixed",
            "rank_score": max((item.get("rank_score", 0.0) for item in candidate_eligible), default=0.0),
            "event_fragment_count": len(proposed_fragments),
            "eligible_fragment_count": len(candidate_eligible),
            "rejected_fragment_count": len(candidate_rejected),
            "fragment_decisions": fragment_decisions,
        })
        if not candidate_eligible:
            rejected.append({
                "source_id": source_id,
                "title": source["title"],
                "status": overall_status,
                "reason": overall_reason,
                "rank_score": max((item.get("rank_score", 0.0) for item in fragment_decisions), default=0.0),
            })

    eligible.sort(key=lambda item: item.get("rank_score", 0.0), reverse=True)
    selected = _weighted_sample_without_replacement(eligible, select_count, seed)
    selected_ids = {item["fragment_id"] for item in selected}

    directions: dict[str, list[dict[str, Any]]] = {}
    for item in eligible:
        directions.setdefault(item.get("story_direction") or "未分类", []).append(item)

    updated["character_facts"] = existing_facts
    updated["state_timeline"] = existing_states
    updated["causality_ledger"] = existing_causes
    updated["event_fragments"] = fragments
    updated["source_registry"] = sources
    updated["author_registry"] = list(authors.values())

    library = {
        "schema_version": MATERIAL_LIBRARY_VERSION,
        "search_plan": copy.deepcopy(search_plan or {}),
        "three_tables": updated,
        "authors": list(authors.values()),
        "sources": sources,
        "event_fragments": fragments,
        "story_directions": [
            {
                "direction": key,
                "fragment_ids": [
                    item["fragment_id"]
                    for item in sorted(value, key=lambda x: x.get("rank_score", 0), reverse=True)
                ],
                "count": len(value),
                "top_rank_score": max((item.get("rank_score", 0) for item in value), default=0),
            }
            for key, value in sorted(
                directions.items(),
                key=lambda pair: max((item.get("rank_score", 0) for item in pair[1]), default=0),
                reverse=True,
            )
        ],
        "eligible_pool": eligible,
        "selected_materials": [
            {**item, "random_selected": item["fragment_id"] in selected_ids}
            for item in selected
        ],
        "rejected_candidates": rejected,
        "rejected_fragments": rejected_fragments,
        "pending_fulltext": pending_fulltext,
        "unavailable_sources": unavailable_sources,
        "review_queue": review_queue,
        "candidate_decisions": candidate_summaries,
        "selection": {
            "method": "weighted_random_without_replacement",
            "eligible_pool_size": len(eligible),
            "selected_count": len(selected),
            "selected_fragment_ids": [item["fragment_id"] for item in selected],
            "seed": seed,
            "likes_weight_cap": 0.05,
            "random_selection_applied_after_all_filters": True,
            "selection_unit": "event_fragment",
        },
        "counts": {
            "sources": len(sources),
            "authors": len(authors),
            "event_fragments": len(fragments),
            "eligible_fragments": len(eligible),
            "selected_fragments": len(selected),
            "rejected_candidates": len(rejected),
            "rejected_fragments": len(rejected_fragments),
            "pending_fulltext": len(pending_fulltext),
            "unavailable_sources": len(unavailable_sources),
            "partial_sources": sum(1 for item in pending_fulltext if item.get("full_text_status") == "partial"),
            "summary_only_sources": sum(1 for item in pending_fulltext if item.get("full_text_status") == "summary_only"),
            "review_items": len(review_queue),
            "character_facts": len(existing_facts),
            "state_transitions": len(existing_states),
        },
        "production_gate": {
            "playable": bool(selected) and all(item.get("production_eligible") for item in selected),
            "selected_material_blockers": [
                {"fragment_id": item.get("fragment_id"), "blockers": item.get("production_blockers", [])}
                for item in selected if not item.get("production_eligible")
            ],
            "reason": "selected_materials 只代表通过三表筛选并被抽样；只有来源核验、作者授权、人工审核、隐私审核和发布状态全部通过才可正式游玩。",
        },
    }
    total_fragments = len(fragments)
    fulltext_sources = [item for item in sources if item.get("full_text_status") == "full"]
    query_candidates = [item for item in sources if item.get("matched_queries")]
    fact_rows = extracted_facts
    state_rows = extracted_states
    table2_conflicts = sum(
        1 for item in fragments
        if (item.get("table2_fact_compatibility") or {}).get("status") == "conflict"
    )
    table3_compatible = sum(
        1 for item in fragments
        if (item.get("table3_state_compatibility") or {}).get("status") in {"compatible", "bridgeable"}
    )
    table1_matched = sum(
        1 for item in fragments
        if (item.get("table1_preference_match") or {}).get("status") == "matched"
    )
    continuity_pass = sum(
        1 for item in fragments
        if item.get("continuity_type") in {
            "direct_continuation", "compatible_cross_story", "same_author_alternative", "independent_story"
        }
    )
    user_meta = updated["user_collection"].get("collection_meta") or {}
    user_field_meta = updated["user_collection"].get("field_meta") or {}
    declared_hard_fields = [
        item for item in user_field_meta.values()
        if isinstance(item, dict) and item.get("strength") == "hard"
    ]
    captured_hard_fields = [
        item for item in declared_hard_fields
        if item.get("source_type") in {"user_explicit", "user_confirmed"} and item.get("confirmed")
    ]
    desired_directions = updated["user_collection"].get("desired_directions") or []
    eligible_directions = {item.get("story_direction") for item in eligible if item.get("story_direction")}
    if desired_directions:
        direction_coverage = round(
            len([item for item in desired_directions if item in eligible_directions]) / len(desired_directions), 3
        )
    else:
        direction_coverage = len(eligible_directions)
    library["quality_metrics"] = {
        "question_count": user_meta.get("question_count", 0),
        "new_fields_per_turn": copy.deepcopy(user_meta.get("new_fields_per_turn", [])),
        "hard_constraint_capture_rate": (
            round(len(captured_hard_fields) / len(declared_hard_fields), 3)
            if declared_hard_fields else None
        ),
        "query_relevance": round(len(query_candidates) / len(sources), 3) if sources else None,
        "story_candidate_rate": (
            round(
                len({
                    item.get("source_id") for item in candidate_summaries
                    if item.get("event_fragment_count", 0) > 0
                } & {item.get("source_id") or item.get("content_id") for item in fulltext_sources}) / len(fulltext_sources),
                3,
            ) if fulltext_sources else None
        ),
        "firsthand_candidate_rate": (
            round(
                sum(1 for item in fulltext_sources if item.get("narrative_relation") == "firsthand_story")
                / len(fulltext_sources),
                3,
            ) if fulltext_sources else None
        ),
        "fact_extraction_completeness": (
            round(sum(1 for item in fact_rows if item.get("source_post_id") and item.get("evidence")) / len(fact_rows), 3)
            if fact_rows else None
        ),
        "state_transition_completeness": (
            round(
                sum(
                    1 for item in state_rows
                    if all(item.get(key) for key in ("before", "after", "event_id", "time", "cause", "evidence", "source_post_id"))
                ) / len(state_rows),
                3,
            ) if state_rows else None
        ),
        "continuity_pass_rate": round(continuity_pass / total_fragments, 3) if total_fragments else None,
        "three_table_qualification_rate": round(len(eligible) / total_fragments, 3) if total_fragments else None,
        "table1_preference_match_rate": round(table1_matched / total_fragments, 3) if total_fragments else None,
        "table2_fact_conflict_rate": round(table2_conflicts / total_fragments, 3) if total_fragments else None,
        "table3_state_compatibility_rate": round(table3_compatible / total_fragments, 3) if total_fragments else None,
        "direction_coverage": direction_coverage,
        "material_coverage": len(eligible_directions),
        "user_effort": {
            "turn_count": user_meta.get("turn_count", 0),
            "question_count": user_meta.get("question_count", 0),
            "input_characters": user_meta.get("user_effort_chars", 0),
        },
        "fulltext_coverage": round(len(fulltext_sources) / len(sources), 3) if sources else None,
        "partial_text_coverage": round(sum(1 for item in sources if item.get("full_text_status") == "partial") / len(sources), 3) if sources else None,
        "unavailable_source_rate": round(len(unavailable_sources) / len(sources), 3) if sources else None,
        "title_screened_rate": round(sum(1 for item in sources if item.get("title_screen")) / len(sources), 3) if sources else None,
        "information_sufficiency": user_meta.get("information_sufficiency", 0.0),
    }
    return {
        "ok": True,
        "status": "material_library_built",
        "story_material_library": library,
    }


def check_candidate_consistency(
    tables: dict[str, Any],
    candidate: dict[str, Any],
) -> dict[str, Any]:
    """Check one source-backed candidate or build a full event-fragment library."""
    if isinstance(candidate, dict):
        batch = candidate.get("candidates") or candidate.get("candidate_posts")
        if isinstance(batch, list):
            return build_material_library(
                tables,
                batch,
                select_count=int(candidate.get("select_count", 5)),
                seed=candidate.get("seed"),
                current_state=candidate.get("current_state"),
                search_plan=candidate.get("search_plan"),
            )

    validation = validate_three_tables(tables)
    if not validation["valid"]:
        return {
            "status": "NEEDS_REVIEW",
            "blocking": True,
            "findings": [{
                "status": "NEEDS_REVIEW",
                "reason": "当前三张表未通过结构校验",
                "errors": validation["errors"],
            }],
        }
    if not isinstance(candidate, dict):
        return {
            "status": "UNKNOWN",
            "blocking": True,
            "findings": [{"status": "UNKNOWN", "reason": "候选片段不是对象"}],
        }

    body, full_text_status = _body_for_evidence(candidate)
    scope = _author_scope(candidate)
    if full_text_status != "full" or not body:
        return {
            "status": "NEEDS_REVIEW",
            "blocking": True,
            "identity_scope": scope["identity_scope"],
            "reason": "只有搜索摘要或不完整正文，不能核验人物事实和状态变化。",
            "findings": [{
                "status": "NEEDS_REVIEW",
                "reason": "需要完整原文和可定位证据锚点",
                "full_text_status": full_text_status,
            }],
        }

    existing_tables = validation["three_tables"]
    existing_facts = existing_tables["character_facts"]
    existing_states = existing_tables["state_timeline"]
    existing_same_facts = [
        item for item in existing_facts
        if item.get("subject_id") == scope["subject_id"]
    ]
    existing_same_states = [
        item for item in existing_states
        if item.get("subject_id") == scope["subject_id"]
    ]

    # Missing author IDs remain post-scoped. Never infer identity from display names.
    if not existing_same_facts and not existing_same_states and (existing_facts or existing_states):
        return {
            "status": "CONTEXTUAL_DIFFERENCE",
            "blocking": False,
            "identity_scope": scope["identity_scope"],
            "subject_id": scope["subject_id"],
            "reason": "候选作者与现有人物主体不同；保留为独立人物，不能合并其基准事实。",
            "findings": [],
        }

    extraction = candidate.get("extraction")
    extraction = extraction if isinstance(extraction, dict) else {}
    if "character_facts" not in extraction and isinstance(candidate.get("character_facts"), list):
        extraction["character_facts"] = candidate["character_facts"]
    if "state_timeline" not in extraction and isinstance(candidate.get("state_timeline"), list):
        extraction["state_timeline"] = candidate["state_timeline"]

    proposed_facts = _fact_records(candidate, extraction, scope, body)
    proposed_states, state_review = _state_records(candidate, extraction, scope, body)
    findings = _check_fact_conflicts(existing_same_facts, proposed_facts)

    transition_findings = []
    for proposed in proposed_states:
        prior_states = [
            item for item in existing_same_states
            if item.get("attribute") == proposed.get("attribute")
            and _time_key(item.get("time")) <= _time_key(proposed.get("time"))
            and item.get("usable_for_continuity", True)
        ]
        prior_states.sort(key=lambda item: _time_key(item.get("time")))
        prior = prior_states[-1] if prior_states else None
        if prior and _norm(prior.get("after")) != _norm(proposed.get("before")):
            transition_findings.append({
                "status": "NEEDS_REVIEW",
                "blocking": True,
                "existing_state_id": prior.get("state_id"),
                "candidate_state_id": proposed.get("state_id"),
                "reason": "候选事件的 before 与该人物最近一次已确认 after 不一致，状态链断开。",
            })
        else:
            transition_findings.append({
                "status": "VALID_TRANSITION",
                "blocking": False,
                "existing_state_id": prior.get("state_id") if prior else None,
                "candidate_state_id": proposed.get("state_id"),
                "reason": (
                    "前态与已有状态相接，事件、时间、原因和正文证据完整。"
                    if prior else
                    "该事件自身包含完整前后态、事件、时间、原因和正文证据，可作为该作者的首个状态锚点。"
                ),
            })

    findings.extend(transition_findings)
    for item in state_review:
        findings.append({
            "status": "NEEDS_REVIEW",
            "blocking": True,
            "reason": item.get("reason"),
            "proposed": item.get("proposed"),
        })

    statuses = {item.get("status") for item in findings}
    if "HARD_CONFLICT" in statuses:
        overall = "HARD_CONFLICT"
    elif "NEEDS_REVIEW" in statuses:
        overall = "NEEDS_REVIEW"
    elif "VALID_TRANSITION" in statuses:
        overall = "VALID_TRANSITION"
    else:
        overall = "UNKNOWN"

    return {
        "status": overall,
        "blocking": any(item.get("blocking") for item in findings),
        "subject_id": scope["subject_id"],
        "identity_scope": scope["identity_scope"],
        "findings": findings,
        "checked_against_fact_count": len(existing_same_facts),
        "checked_against_state_count": len(existing_same_states),
        "proposed_fact_count": len(proposed_facts),
        "proposed_state_count": len(proposed_states),
    }
