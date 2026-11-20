#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Story Weaver: deterministic helpers for preset intent, source gates, consistency and branch trees.

Python standard library only. This script does not generate narrative prose; the Agent uses
references/prompts.md for LLM tasks and this script for validation and state transitions.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

# Keep JSON CLI output portable in Windows terminals whose default code page is not UTF-8.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass

ROOT = Path(__file__).resolve().parents[1]
TAXONOMY_PATH = ROOT / "templates" / "taxonomy.json"
DURATION = {
    "quick": {"label": "快速体验", "target_minutes": [3, 4], "target_decisions": [2, 3]},
    "standard": {"label": "沉浸体验", "target_minutes": [10, 15], "target_decisions": [4, 5]},
    "deep": {"label": "深度体验", "target_minutes": [20, 30], "target_decisions": [6, 8]},
}
STATUSES = {"HARD_CONFLICT", "VALID_TRANSITION", "CONTEXTUAL_DIFFERENCE", "NEEDS_REVIEW", "UNKNOWN"}
BANNED_INTENT_KEYS = {
    "situation", "tone", "takeaway", "persona_hint", "extra_keywords",
    "user_prompt", "custom_text", "free_text", "custom_answer", "user_profile",
    "current_situation", "user_gender", "user_age", "medical_history",
}
FIRST_PERSON = re.compile(r"(我|我们|本人|亲身经历|我当时|我曾经|我那时候)")
TIMELINE = re.compile(r"(后来|之后|此前|之前|当时|那年|第二年|几个月后|几天后|过了|直到|最终|最后|结果|如今|现在|目前|去年|今年|毕业后|工作后)")
TURNING = re.compile(r"(没想到|结果|后来|于是|直到|转折|决定|不得不|突然|却|最终|最后)")
OUTCOME = re.compile(r"(最终|最后|结果|如今|现在|目前|成功|失败|离开|留下|还清|上岸|康复|分手|结婚|离婚|辞职|入职)")
ACTION = re.compile(r"(辞职|离职|入职|创业|搬家|迁居|考试|复读|考研|借钱|贷款|还债|治疗|手术|康复|签约|投资|结婚|分手|离婚|照顾|求职|转行|出国|返乡)")
OPINION = re.compile(r"(我认为|我觉得|建议大家|首先|其次|综上|方法论|理论上|数据显示|行业分析|从本质上|总结一下|应该如何)")
ZH_URL_PREFIXES = ("https://www.zhihu.com/", "https://zhuanlan.zhihu.com/")


def read_json(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8-sig") as f:
        return json.load(f)


def write_json(path: str | Path, data: Any) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def emit(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def load_taxonomy() -> dict[str, Any]:
    return read_json(TAXONOMY_PATH) if TAXONOMY_PATH.exists() else {}


def reject_free_text(obj: Any, path: str = "$") -> list[str]:
    errors: list[str] = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key.lower() in BANNED_INTENT_KEYS and value not in (None, "", [], {}):
                errors.append(f"{path}.{key}: Story Weaver 不接受自由文本或个人画像字段")
            errors.extend(reject_free_text(value, f"{path}.{key}"))
    elif isinstance(obj, list):
        for i, value in enumerate(obj):
            errors.extend(reject_free_text(value, f"{path}[{i}]"))
    return errors


def validate_intent(intent: dict[str, Any], allowed_tags: dict[str, set[str]] | None = None) -> dict[str, Any]:
    if allowed_tags is None:
        allowed_tags = load_taxonomy().get("allowed_tags", {})
    errors = reject_free_text(intent)
    required = {
        "entry_mode", "topic_tags", "genre_tags", "duration_tier",
        "target_minutes", "target_decisions", "protagonist_gender_preference",
        "required_character_tags", "excluded_character_tags",
        "required_event_tags", "excluded_event_tags",
    }
    missing = sorted(required - set(intent))
    if missing:
        errors.append("缺少字段：" + ", ".join(missing))
    unknown_fields = sorted(set(intent) - required - {"schema_version"})
    if unknown_fields:
        errors.append("Intent 含有未定义字段；只接受四题预设选项：" + ", ".join(unknown_fields))
    if intent.get("entry_mode") not in {"guided", "random"}:
        errors.append("entry_mode 只能是 guided 或 random")
    topics = intent.get("topic_tags", [])
    if not isinstance(topics, list) or len(topics) > 2:
        errors.append("topic_tags 必须是 0—2 个预设标签")
        topics = []
    if intent.get("entry_mode") == "random" and topics:
        errors.append("完全随机模式下 topic_tags 必须为空")
    if intent.get("entry_mode") == "guided" and not topics:
        errors.append("guided 模式必须选择 1—2 个主题")
    genres = intent.get("genre_tags", [])
    if not isinstance(genres, list) or len(genres) > 2:
        errors.append("genre_tags 必须是 0—2 个预设标签")
        genres = []
    if "unlimited" in genres and len(genres) > 1:
        errors.append("选择不限时，genre_tags 只能包含 unlimited")
    tier = intent.get("duration_tier")
    if tier not in DURATION:
        errors.append("duration_tier 只能是 quick / standard / deep")
    else:
        if intent.get("target_minutes") != DURATION[tier]["target_minutes"]:
            errors.append("target_minutes 与时长档位不一致")
        if intent.get("target_decisions") != DURATION[tier]["target_decisions"]:
            errors.append("target_decisions 与时长档位不一致")
    if intent.get("protagonist_gender_preference") not in {"male", "female", "no_preference"}:
        errors.append("protagonist_gender_preference 只能是 male / female / no_preference")
    for include_key, exclude_key in (
        ("required_character_tags", "excluded_character_tags"),
        ("required_event_tags", "excluded_event_tags"),
    ):
        include = intent.get(include_key, [])
        exclude = intent.get(exclude_key, [])
        if not isinstance(include, list) or not isinstance(exclude, list):
            errors.append(f"{include_key}/{exclude_key} 必须是预设标签数组")
            continue
        overlap = set(include) & set(exclude)
        if overlap:
            errors.append(f"同一标签不能同时包含和排除：{sorted(overlap)}")
    if allowed_tags:
        for field, bucket in (
            ("topic_tags", "topics"), ("genre_tags", "genres"),
            ("required_character_tags", "characters"), ("excluded_character_tags", "characters"),
            ("required_event_tags", "events"), ("excluded_event_tags", "events"),
        ):
            values = intent.get(field, [])
            for value in values if isinstance(values, list) else []:
                if value == "unlimited":
                    continue
                if value not in allowed_tags.get(bucket, set()):
                    errors.append(f"{field} 中的 {value!r} 不在当前可玩素材标签池")
    if errors:
        raise ValueError("; ".join(errors))
    return {
        "schema_version": "story-weaver.intent.v1",
        "entry_mode": intent["entry_mode"],
        "topic_tags": list(topics),
        "genre_tags": [] if "unlimited" in genres else list(genres),
        "duration_tier": tier,
        "target_minutes": list(DURATION[tier]["target_minutes"]),
        "target_decisions": list(DURATION[tier]["target_decisions"]),
        "protagonist_gender_preference": intent["protagonist_gender_preference"],
        "required_character_tags": list(intent["required_character_tags"]),
        "excluded_character_tags": list(intent["excluded_character_tags"]),
        "required_event_tags": list(intent["required_event_tags"]),
        "excluded_event_tags": list(intent["excluded_event_tags"]),
    }


def build_intent_from_answers(answers: dict[str, Any], allowed_tags: dict[str, set[str]] | None = None) -> dict[str, Any]:
    errors = reject_free_text(answers)
    required_cards = {"topic", "duration", "genre"}
    allowed_cards = required_cards | {"restrictions"}
    if not required_cards.issubset(set(answers)) or set(answers) - allowed_cards:
        errors.append("必须提交前三张固定卡片；第四张人物/事件限定卡可以跳过")
    if errors:
        raise ValueError("; ".join(errors))
    if any(not isinstance(answers.get(card_id), dict) for card_id in ("topic", "duration", "genre")):
        raise ValueError("前三题答案必须是卡片选择对象")
    restrictions = answers.get("restrictions") or {}
    if not isinstance(restrictions, dict):
        raise ValueError("第四题只能提交预设标签；跳过时使用空对象")
    topic_ids = answers["topic"].get("selected_option_ids", [])
    duration_ids = answers["duration"].get("selected_option_ids", [])
    genre_ids = answers["genre"].get("selected_option_ids", [])
    allowed_restriction_keys = {"gender", "include_character_tags", "exclude_character_tags", "include_event_tags", "exclude_event_tags"}
    if not isinstance(restrictions, dict) or set(restrictions) - allowed_restriction_keys:
        raise ValueError("第四题只接受预设分区选项，不接受自由文本或未知字段")
    for card_id in ("topic", "duration", "genre"):
        if set(answers[card_id]) != {"selected_option_ids"}:
            raise ValueError(f"{card_id} 卡片只接受 selected_option_ids")
    if not isinstance(topic_ids, list) or len(topic_ids) > 2:
        raise ValueError("主题只能选择 1—2 个标签，或单独选择 random")
    if "random" in topic_ids and len(topic_ids) != 1:
        raise ValueError("random 不能与具体主题同时选择")
    if not topic_ids:
        raise ValueError("必须选择主题或完全随机")
    if not isinstance(duration_ids, list) or len(duration_ids) != 1 or duration_ids[0] not in DURATION:
        raise ValueError("时长必须且只能选择一个固定档位")
    if not isinstance(genre_ids, list) or not 1 <= len(genre_ids) <= 2:
        raise ValueError("故事类型必须选择 1—2 个标签，或选择 unlimited")
    if "unlimited" in genre_ids and len(genre_ids) != 1:
        raise ValueError("unlimited 不能与其他类型同时选择")
    intent = {
        "entry_mode": "random" if topic_ids == ["random"] else "guided",
        "topic_tags": [] if topic_ids == ["random"] else topic_ids,
        "genre_tags": genre_ids,
        "duration_tier": duration_ids[0],
        "target_minutes": DURATION[duration_ids[0]]["target_minutes"],
        "target_decisions": DURATION[duration_ids[0]]["target_decisions"],
        "protagonist_gender_preference": restrictions.get("gender", "no_preference"),
        "required_character_tags": restrictions.get("include_character_tags", []),
        "excluded_character_tags": restrictions.get("exclude_character_tags", []),
        "required_event_tags": restrictions.get("include_event_tags", []),
        "excluded_event_tags": restrictions.get("exclude_event_tags", []),
    }
    return validate_intent(intent, allowed_tags)


def source_is_eligible(source: dict[str, Any], mode: str = "production") -> tuple[bool, list[str]]:
    reasons: list[str] = []
    if mode == "test":
        ok = source.get("source_type") == "synthetic_test" and source.get("test_only") is True
        return ok, [] if ok else ["测试模式只接受明确标记的 synthetic_test/test_only 来源"]
    if source.get("source_type") != "zhihu":
        reasons.append("来源类型不是知乎原帖")
    if not source.get("content_id"):
        reasons.append("缺少知乎 content_id")
    url = source.get("url", "")
    if not isinstance(url, str) or not url.startswith(ZH_URL_PREFIXES):
        reasons.append("缺少有效知乎原帖 URL")
    if source.get("full_text_status") != "full" or not str(source.get("full_text", "")).strip():
        reasons.append("未读取完整原文；搜索摘要不能代替原文")
    if source.get("source_verified") is not True:
        reasons.append("原帖来源尚未核验")
    if source.get("author_permission_status") != "granted":
        reasons.append("作者授权未确认")
    elif not source.get("authorization_evidence_ref"):
        reasons.append("缺少作者授权凭据记录")
    if source.get("human_review_status") != "approved":
        reasons.append("人工内容审核未通过")
    elif not source.get("human_review_record_id"):
        reasons.append("缺少人工审核记录编号")
    if source.get("privacy_review_status") != "approved":
        reasons.append("隐私与可识别信息审核未通过")
    elif not source.get("privacy_review_record_id"):
        reasons.append("缺少隐私审核记录编号")
    if source.get("publish_status") != "published":
        reasons.append("素材尚未发布")
    if source.get("withdrawn") is True:
        reasons.append("作者已撤回许可或素材已撤回")
    if not source.get("evidence_anchors"):
        reasons.append("缺少原文证据位置")
    return not reasons, reasons


def fragment_is_eligible(fragment: dict[str, Any], sources: dict[str, dict[str, Any]], mode: str = "production") -> tuple[bool, list[str]]:
    source = sources.get(fragment.get("source_id", ""))
    if not source:
        return False, ["找不到 source_id 对应的来源记录"]
    ok, reasons = source_is_eligible(source, mode)
    reasons = list(reasons)
    if mode == "test":
        if fragment.get("test_only") is not True:
            reasons.append("测试片段缺少 test_only=true")
    else:
        if fragment.get("human_review_status") != "approved":
            reasons.append("事件片段尚未通过人工审核")
        elif not fragment.get("fragment_review_record_id"):
            reasons.append("事件片段缺少独立审核记录编号")
        if fragment.get("publish_status") != "published":
            reasons.append("事件片段尚未发布")
    for field in ("fragment_id", "evidence_anchor", "source_fact_ids", "source_facts", "adaptation"):
        if not fragment.get(field):
            reasons.append(f"事件片段缺少 {field}")
    for field in ("topic_tags", "genre_tags"):
        if not fragment.get(field):
            reasons.append(f"事件片段缺少可供固定四题筛选的 {field}")
    source_fact_ids = {x.get("fact_id") for x in fragment.get("source_facts", [])}
    missing_fact_ids = sorted(set(fragment.get("source_fact_ids", [])) - source_fact_ids)
    if missing_fact_ids:
        reasons.append("source_fact_ids 无法在 source_facts 中定位：" + ", ".join(missing_fact_ids))
    for protagonist_fact in fragment.get("protagonist_facts", []):
        origin_id = protagonist_fact.get("origin_source_fact_id")
        if not origin_id or origin_id not in source_fact_ids:
            reasons.append(f"主角事实 {protagonist_fact.get('fact_id')} 缺少可追溯的原帖事实编号")
    if mode == "production":
        anchor = fragment.get("evidence_anchor") or {}
        has_position = anchor.get("paragraph_index") is not None or anchor.get("paragraph_id")
        has_range = anchor.get("quote_hash") or (anchor.get("char_start") is not None and anchor.get("char_end") is not None)
        if not (has_position and has_range):
            reasons.append("原文证据锚点缺少段落定位或字符/摘录哈希")
    adaptation = fragment.get("adaptation") or {}
    if adaptation.get("author_identity_transferred") is not False:
        reasons.append("改编记录未明确保证 author_identity_transferred=false")
    if adaptation.get("invented_facts") not in ([], None):
        reasons.append("改编记录包含未经来源支持的新事实")
    return ok and not reasons, reasons


def catalog_tags(catalog: dict[str, Any], mode: str = "production") -> dict[str, set[str]]:
    sources = {s["source_id"]: s for s in catalog.get("sources", []) if s.get("source_id")}
    buckets = {"topics": set(), "genres": set(), "characters": set(), "events": set()}
    for fragment in catalog.get("fragments", []):
        if not fragment_is_eligible(fragment, sources, mode)[0]:
            continue
        for key, bucket in (
            ("topic_tags", "topics"), ("genre_tags", "genres"),
            ("character_tags", "characters"), ("event_tags", "events")
        ):
            buckets[bucket].update(fragment.get(key, []))
    return buckets


def opening_has_two_eligible_actions(fragment: dict[str, Any], fragments: dict[str, dict[str, Any]],
                                     sources: dict[str, dict[str, Any]], mode: str = "production") -> bool:
    choice_map = fragment.get("next_candidates", {})
    eligible_choice_count = 0
    used_child_ids: set[str] = set()
    for choice in fragment.get("choices", []):
        valid_children = []
        for child_id in choice_map.get(choice.get("id"), []):
            if child_id in used_child_ids:
                continue
            child = fragments.get(child_id)
            if child and fragment_is_eligible(child, sources, mode)[0]:
                valid_children.append(child_id)
        if valid_children:
            eligible_choice_count += 1
            used_child_ids.add(valid_children[0])
    return eligible_choice_count >= 2


def build_cards(catalog: dict[str, Any] | None = None, demo: bool = False) -> dict[str, Any]:
    taxonomy = load_taxonomy()
    if demo:
        tags = taxonomy.get("demo_tags", {})
        opening_available = True
    elif catalog:
        tags = {k: sorted(v) for k, v in catalog_tags(catalog, "production").items()}
        sources = {s["source_id"]: s for s in catalog.get("sources", [])}
        fragments = {f["fragment_id"]: f for f in catalog.get("fragments", [])}
        openings = [
            f for f in catalog.get("fragments", [])
            if f.get("opening_allowed")
            and fragment_is_eligible(f, sources, "production")[0]
            and opening_has_two_eligible_actions(f, fragments, sources, "production")
        ]
        opening_available = bool(openings)
        if opening_available:
            tags["topics"] = sorted({tag for f in openings for tag in f.get("topic_tags", [])})
            tags["genres"] = sorted({tag for f in openings for tag in f.get("genre_tags", [])})
        else:
            tags["topics"] = []
            tags["genres"] = []
    else:
        tags = {"topics": [], "genres": [], "characters": [], "events": []}
        opening_available = False
    labels = taxonomy.get("labels", {})
    topic_options = [{"id": x, "label": labels.get(x, x)} for x in tags.get("topics", [])]
    if opening_available:
        topic_options.append({"id": "random", "label": "完全随机"})
    genre_options = [{"id": x, "label": labels.get(x, x)} for x in tags.get("genres", [])]
    if opening_available:
        genre_options.append({"id": "unlimited", "label": "不限"})
    cards = [
        {
            "card_id": "topic", "round": 1, "type": "multiple", "title": "这次想经历一个什么样的故事？",
            "description": "选择 1—2 个主题，或完全随机。主题只从已授权、已审核、已发布的素材动态生成。",
            "required": True, "allow_skip": False, "allow_custom_input": False, "max_select": 2,
            "options": topic_options,
        },
        {
            "card_id": "duration", "round": 2, "type": "single", "title": "这次想玩多长时间？",
            "required": True, "allow_skip": False, "allow_custom_input": False, "max_select": 1,
            "recommended_default": "standard",
            "options": [
                {"id": "quick", "label": "快速体验 · 3—4 分钟 · 2—3 次关键决策"},
                {"id": "standard", "label": "沉浸体验 · 10—15 分钟 · 4—5 次关键决策（默认推荐）"},
                {"id": "deep", "label": "深度体验 · 20—30 分钟 · 6—8 次关键决策"},
            ],
        },
        {
            "card_id": "genre", "round": 3, "type": "multiple", "title": "你想体验哪种故事类型？",
            "description": "选择 1 个主要类型，可再选 1 个次要类型；也可以选择不限。",
            "required": True, "allow_skip": False, "allow_custom_input": False, "max_select": 2,
            "options": genre_options,
        },
        {
            "card_id": "restrictions", "round": 4, "type": "multiple", "title": "故事限定人物？事件？",
            "description": "默认不限；可以整题跳过。所有选项均为预设标签，不提供文本输入。",
            "required": False, "allow_skip": True, "allow_custom_input": False,
            "sections": [
                {"id": "gender", "title": "主角性别偏好", "selection": "single", "options": [
                    {"id": "male", "label": "男性"}, {"id": "female", "label": "女性"},
                    {"id": "no_preference", "label": "不限"},
                ]},
                {"id": "include_character_tags", "title": "希望出现的人物 / 关系", "selection": "multiple",
                 "options": [{"id": x, "label": labels.get(x, x)} for x in tags.get("characters", [])]},
                {"id": "exclude_character_tags", "title": "不希望出现的人物 / 关系", "selection": "multiple",
                 "options": [{"id": x, "label": labels.get(x, x)} for x in tags.get("characters", [])]},
                {"id": "include_event_tags", "title": "希望出现的事件", "selection": "multiple",
                 "options": [{"id": x, "label": labels.get(x, x)} for x in tags.get("events", [])]},
                {"id": "exclude_event_tags", "title": "不希望出现的事件", "selection": "multiple",
                 "options": [{"id": x, "label": labels.get(x, x)} for x in tags.get("events", [])]},
            ],
        },
    ]
    return {
        "schema_version": "story-weaver.ask-cards.v1",
        "demo_only": demo,
        "playable_opening_available": opening_available,
        "cards": cards,
        "notice": None if opening_available else "当前没有满足授权、原文、审核和发布条件的可玩开场；请先完成素材入库，不展示无素材支撑的主题。",
    }


def build_queries(intent: dict[str, Any], route_tags: list[str] | None = None) -> list[str]:
    labels = load_taxonomy().get("labels", {})
    topics = intent.get("topic_tags", [])
    genres = intent.get("genre_tags", [])
    genre = labels.get(genres[0], genres[0]) if genres else ""
    queries: list[str] = []
    if intent.get("entry_mode") == "random" or not topics:
        queries.extend([
            "知乎亲身经历 人生选择 转折 后来结果",
            "真实人生经历 当时的决定 后续变化",
            "亲历故事 矛盾 选择 结果",
        ])
    else:
        primary = labels.get(topics[0], topics[0])
        suffix = f" {genre}" if genre else ""
        queries.extend([
            f"{primary}真实经历 当时的选择 最终结果{suffix}",
            f"{primary}亲身经历 转折 后来怎么样了{suffix}",
        ])
        if len(topics) > 1:
            secondary = labels.get(topics[1], topics[1])
            queries.append(f"{primary} {secondary}真实经历 选择 结果")
    if route_tags:
        joined = " ".join(labels.get(x, x) for x in route_tags[:3])
        route_query = f"{joined}真实经历 后来 结果"
        queries = [route_query] + queries[:2]
    unique: list[str] = []
    for query in queries:
        if query not in unique:
            unique.append(query)
    return unique[:3]


def score_story(text: str, full_text_status: str = "full", min_length: int = 200) -> dict[str, Any]:
    text = text or ""
    first = bool(FIRST_PERSON.search(text))
    timeline = bool(TIMELINE.search(text))
    turning = bool(TURNING.search(text))
    outcome = bool(OUTCOME.search(text))
    action = bool(ACTION.search(text))
    opinion_hits = len(OPINION.findall(text))
    length_ok = len(text.strip()) >= min_length
    score = 0.22 * first + 0.22 * timeline + 0.18 * action + 0.16 * turning + 0.14 * outcome + 0.08 * length_ok
    if full_text_status != "full":
        classification, is_story = "preliminary_only", False
    else:
        opinion_only = opinion_hits >= 2 and not (first and timeline and action)
        is_story = bool(length_ok and first and timeline and action and score >= 0.62 and not opinion_only)
        classification = "story" if is_story else ("opinion" if opinion_only else "needs_review")
    return {
        "is_story": is_story, "has_first_person": first, "has_timeline": timeline,
        "has_turning_point": turning, "has_ending": outcome, "has_concrete_action": action,
        "content_length": len(text.strip()), "min_content_length": min_length,
        "story_score": round(score, 3), "classification": classification,
        "full_text_status": full_text_status, "opinion_signal_count": opinion_hits,
    }


def parse_time(value: Any) -> date | None:
    if value in (None, ""):
        return None
    s = str(value)
    try:
        if re.fullmatch(r"\d{4}", s):
            return date(int(s), 1, 1)
        if re.fullmatch(r"\d{4}-\d{2}", s):
            y, m = map(int, s.split("-"))
            return date(y, m, 1)
        return date.fromisoformat(s[:10])
    except Exception:
        return None


def time_bounds(fact: dict[str, Any]) -> tuple[date | None, date | None]:
    scope = fact.get("valid_time") or {}
    start = parse_time(scope.get("from"))
    end = parse_time(scope.get("to"))
    if scope.get("label") == "current":
        return date.today(), date.max
    return start, end or start


def intervals_overlap(a: dict[str, Any], b: dict[str, Any]) -> bool | None:
    a0, a1 = time_bounds(a)
    b0, b1 = time_bounds(b)
    if not all((a0, a1, b0, b1)):
        return None
    return not (a1 < b0 or b1 < a0)


def fact_key(fact: dict[str, Any]) -> tuple[str, str]:
    return (str(fact.get("domain", "")), str(fact.get("attribute", "")))


def finding(status: str, existing: dict[str, Any] | None, candidate: dict[str, Any], reason: str) -> dict[str, Any]:
    return {
        "status": status, "existing_fact_id": existing.get("fact_id") if existing else None,
        "candidate_fact_id": candidate.get("fact_id"), "domain": candidate.get("domain"),
        "attribute": candidate.get("attribute"), "reason": reason,
        "blocking": status in {"HARD_CONFLICT", "NEEDS_REVIEW"} or
                    (status == "UNKNOWN" and candidate.get("required") is True),
    }


def compare_facts(existing: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any] | None:
    if existing.get("subject_scope", "protagonist") != "protagonist":
        return None
    if candidate.get("subject_scope", "protagonist") != "protagonist":
        return finding("NEEDS_REVIEW", existing, candidate, "原帖作者身份事实不能直接移植为游戏主角事实")
    if candidate.get("certainty", "explicit") == "unknown" or candidate.get("value") is None:
        return finding("UNKNOWN", existing, candidate, "原文未说明该事实；不得推断")
    if existing.get("certainty", "explicit") == "unknown" or existing.get("value") is None:
        return finding("UNKNOWN", existing, candidate, "既有账本事实不明确；不得据此推断")
    if fact_key(existing) != fact_key(candidate):
        if existing.get("domain") == candidate.get("domain") == "personality":
            attrs = {existing.get("attribute"), candidate.get("attribute")}
            if attrs & {"stable_trait", "situational_emotion", "situational_behavior"}:
                return finding("CONTEXTUAL_DIFFERENCE", existing, candidate,
                               "稳定性格与特定事件下的情绪/行为属于不同维度")
        return None
    if existing.get("value") == candidate.get("value"):
        return None
    overlap = intervals_overlap(existing, candidate)
    if candidate.get("domain") == "personality":
        if existing.get("context") and candidate.get("context") and existing.get("context") != candidate.get("context"):
            return finding("CONTEXTUAL_DIFFERENCE", existing, candidate,
                           "性格表现发生在不同场景，不能仅按词语相反判冲突")
    if overlap is False:
        if candidate.get("transition_evidence") or candidate.get("transition_event_id"):
            return finding("VALID_TRANSITION", existing, candidate, "前后状态时间不重叠，且存在明确变化事件或证据")
        return finding("NEEDS_REVIEW", existing, candidate, "状态发生变化但缺少事件/时间证据，暂停使用")
    if overlap is True:
        return finding("HARD_CONFLICT", existing, candidate, "同一人物、同一事实、重叠时间内出现互斥取值")
    if existing.get("temporal_scope") == candidate.get("temporal_scope") == "current":
        return finding("HARD_CONFLICT", existing, candidate, "双方均明确描述当前状态，且取值互斥")
    return finding("NEEDS_REVIEW", existing, candidate, "无法确定两项事实的时间关系，不能自行补充解释")


def check_candidate_consistency(story_bible: dict[str, Any], fragment: dict[str, Any]) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    for candidate in fragment.get("protagonist_facts", []):
        origin_type = candidate.get("fact_origin_type", "source_explicit")
        if origin_type == "unknown" or candidate.get("certainty") == "unknown" or candidate.get("value") is None:
            findings.append(finding("UNKNOWN", None, candidate, "原文未说明该事实；不得推断"))
            continue
        if origin_type == "model_inference":
            findings.append(finding("NEEDS_REVIEW", None, candidate, "这是模型推断，不是原文明确事实；不得作为确定事实写入 Story Bible"))
            continue
        if candidate.get("subject_scope", "protagonist") != "protagonist":
            findings.append(finding("NEEDS_REVIEW", None, candidate, "候选事实仍属于原帖作者，尚未完成主角适配"))
            continue
        if not candidate.get("origin_source_fact_id"):
            findings.append(finding("NEEDS_REVIEW", None, candidate, "主角状态变化缺少对应的原帖事实编号"))
            continue
        for existing in story_bible.get("facts", []):
            result = compare_facts(existing, candidate)
            if result:
                findings.append(result)

    preference = story_bible.get("intent", {}).get("protagonist_gender_preference", "no_preference")
    protagonist_gender = story_bible.get("protagonist_anchor", {}).get("gender")
    if protagonist_gender is None and preference in {"male", "female"}:
        protagonist_gender = preference
    if fragment.get("gender_dependency") is True:
        author_gender = fragment.get("source_author_gender")
        if protagonist_gender is None:
            findings.append({
                "status": "NEEDS_REVIEW", "existing_fact_id": None, "candidate_fact_id": fragment.get("fragment_id"),
                "domain": "identity", "attribute": "gender_dependency",
                "reason": "该事件依赖性别，但当前主角性别未由 Intent 确定；不能借用原帖作者性别",
                "blocking": True,
            })
        elif author_gender is None:
            findings.append({
                "status": "NEEDS_REVIEW", "existing_fact_id": None, "candidate_fact_id": fragment.get("fragment_id"),
                "domain": "identity", "attribute": "gender_dependency",
                "reason": "事件依赖性别但原帖未说明作者性别，无法核对事件适配条件",
                "blocking": True,
            })
        elif author_gender != protagonist_gender:
            findings.append({
                "status": "HARD_CONFLICT", "existing_fact_id": None, "candidate_fact_id": fragment.get("fragment_id"),
                "domain": "identity", "attribute": "gender_dependency",
                "reason": "事件所需性别与 Intent 已确定的主角性别不匹配",
                "blocking": True,
            })

    excluded = set(story_bible.get("intent", {}).get("excluded_event_tags", []))
    excluded |= set(story_bible.get("intent", {}).get("excluded_character_tags", []))
    candidate_tags = set(fragment.get("event_tags", [])) | set(fragment.get("character_tags", []))
    blocked_tags = sorted(excluded & candidate_tags)
    if blocked_tags:
        findings.append({
            "status": "HARD_CONFLICT", "existing_fact_id": None, "candidate_fact_id": fragment.get("fragment_id"),
            "domain": "intent", "attribute": "excluded_tags",
            "reason": "命中用户明确排除的标签：" + ", ".join(blocked_tags), "blocking": True,
        })
    blocking = any(x.get("blocking") for x in findings)
    return {
        "compatible": not blocking, "blocking": blocking, "findings": findings,
        "summary": "存在阻断项" if blocking else ("存在需记录的合理差异" if findings else "未发现与既有事实冲突"),
    }


def update_bible(story_bible: dict[str, Any], fragment: dict[str, Any]) -> dict[str, Any]:
    updated = copy.deepcopy(story_bible)
    known = {x.get("fact_id") for x in updated.setdefault("facts", [])}
    for fact in fragment.get("protagonist_facts", []):
        if (fact.get("subject_scope", "protagonist") == "protagonist"
                and fact.get("certainty", "explicit") == "explicit"
                and fact.get("fact_origin_type", "source_explicit") == "source_explicit"
                and fact.get("origin_source_fact_id")):
            if fact.get("fact_id") not in known:
                stored = copy.deepcopy(fact)
                updated["facts"].append(stored)
                known.add(fact.get("fact_id"))
                domain = fact.get("domain")
                bucket = {
                    "family": "relationships",
                    "relationship": "relationships",
                    "education": "education_career",
                    "career": "education_career",
                    "resources": "resources",
                    "health": "health",
                    "personality": "personality",
                    "location": "locations",
                    "timeline": "timeline",
                }.get(domain)
                if bucket:
                    updated.setdefault(bucket, []).append(copy.deepcopy(stored))
                if domain != "timeline":
                    updated.setdefault("timeline", []).append({
                        "fact_id": fact.get("fact_id"),
                        "domain": domain,
                        "attribute": fact.get("attribute"),
                        "value": fact.get("value"),
                        "valid_time": copy.deepcopy(fact.get("valid_time")),
                        "origin_source_fact_id": fact.get("origin_source_fact_id"),
                    })
                if domain == "identity":
                    updated.setdefault("protagonist_anchor", {}).setdefault("stable_identity_fact_ids", []).append(fact.get("fact_id"))
    updated.setdefault("covered_event_tags", [])
    updated.setdefault("covered_character_tags", [])
    for tag in fragment.get("event_tags", []):
        if tag not in updated["covered_event_tags"]:
            updated["covered_event_tags"].append(tag)
    for tag in fragment.get("character_tags", []):
        if tag not in updated["covered_character_tags"]:
            updated["covered_character_tags"].append(tag)
    updated.setdefault("visited_fragment_ids", [])
    if fragment["fragment_id"] not in updated["visited_fragment_ids"]:
        updated["visited_fragment_ids"].append(fragment["fragment_id"])
    updated.setdefault("source_ids", [])
    if fragment["source_id"] not in updated["source_ids"]:
        updated["source_ids"].append(fragment["source_id"])
    return updated


def fragment_matches_intent(fragment: dict[str, Any], intent: dict[str, Any]) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    topics = intent.get("topic_tags", [])
    fragment_topics = set(fragment.get("topic_tags", []))
    # V3: first topic is the hard filter; second topic is a soft preference.
    if topics and topics[0] not in fragment_topics:
        reasons.append("不匹配主要故事主题")
    excluded = set(intent.get("excluded_event_tags", [])) | set(intent.get("excluded_character_tags", []))
    if excluded & (set(fragment.get("event_tags", [])) | set(fragment.get("character_tags", []))):
        reasons.append("命中明确排除的人物/事件标签")
    return not reasons, reasons


def fragment_preference_score(fragment: dict[str, Any], intent: dict[str, Any]) -> int:
    score = 0
    topics = intent.get("topic_tags", [])
    fragment_topics = set(fragment.get("topic_tags", []))
    if topics and topics[0] in fragment_topics:
        score += 4
    if len(topics) > 1 and topics[1] in fragment_topics:
        score += 1
    genres = intent.get("genre_tags", [])
    fragment_genres = set(fragment.get("genre_tags", []))
    for index, genre in enumerate(genres):
        if genre in fragment_genres:
            score += 2 if index == 0 else 1
    return score


def build_branch_tree(catalog: dict[str, Any], start_fragment_id: str, intent: dict[str, Any],
                      mode: str = "production", max_depth: int = 3) -> dict[str, Any]:
    sources = {s["source_id"]: s for s in catalog.get("sources", [])}
    fragments = {f["fragment_id"]: f for f in catalog.get("fragments", [])}
    if start_fragment_id not in fragments:
        raise ValueError(f"找不到开场片段：{start_fragment_id}")
    start = fragments[start_fragment_id]
    if start.get("opening_allowed") is not True:
        raise ValueError("指定片段未标记为 opening_allowed，不能作为开场")
    if not fragment_is_eligible(start, sources, mode)[0]:
        raise ValueError("开场素材不具备可玩资格：" + "; ".join(fragment_is_eligible(start, sources, mode)[1]))
    if not fragment_matches_intent(start, intent)[0]:
        raise ValueError("开场不符合 Intent")

    bible = {
        "schema_version": "story-weaver.story-bible.v1",
        "protagonist_anchor": {
            "narrative_person": "first_person", "name": None,
            "gender": intent.get("protagonist_gender_preference") if intent.get("protagonist_gender_preference") in {"male", "female"} else None,
            "age": None,
            "stable_identity_fact_ids": [],
            "identity_rule": "只记录本局路线中有证据的事实；原帖作者身份不等于游戏主角身份",
        },
        "intent": copy.deepcopy(intent), "intent_fact_origin_type": "user_selected",
        "fact_origin_types": ["user_selected", "source_explicit", "model_inference", "unknown"],
        "facts": [], "relationships": [], "timeline": [],
        "education_career": [], "resources": [], "health": [], "personality": [],
        "locations": [], "player_choices": [], "visited_fragment_ids": [], "source_ids": [],
        "covered_event_tags": [], "covered_character_tags": [],
    }
    tree = {
        "schema_version": "story-weaver.branch-tree.v1",
        "run_id": catalog.get("run_id", "story-weaver-run"),
        "mode": mode, "root_node_id": None, "current_node_id": None, "nodes": {},
        "consistency_ledger": [], "playthroughs": [], "active_playthrough_id": "playthrough-1",
        "pre_generation_depth": max_depth, "identity_policy": "single_first_person_protagonist",
        "duration_tier": intent.get("duration_tier"),
        "target_decisions": copy.deepcopy(intent.get("target_decisions")),
        "target_minutes": copy.deepcopy(intent.get("target_minutes")),
    }

    def recurse(fid: str, current_bible: dict[str, Any], depth: int, path: list[str]) -> str | None:
        fragment = fragments.get(fid)
        if not fragment or fid in path:
            return None
        if not fragment_is_eligible(fragment, sources, mode)[0]:
            return None
        if not fragment_matches_intent(fragment, intent)[0]:
            return None
        consistency = check_candidate_consistency(current_bible, fragment)
        tree["consistency_ledger"].append({
            "fragment_id": fid, "checked_against_fragment_ids": list(current_bible.get("visited_fragment_ids", [])),
            "result": consistency,
        })
        if consistency["blocking"]:
            return None
        node_path = "/".join(path + [fid])
        node_id = "node-" + hashlib.sha1(node_path.encode("utf-8")).hexdigest()[:10]
        after_bible = update_bible(current_bible, fragment)
        source = sources[fragment["source_id"]]
        parent_node_id = ("node-" + hashlib.sha1("/".join(path).encode("utf-8")).hexdigest()[:10]) if path else None
        node = {
            "node_id": node_id, "parent_node_id": parent_node_id,
            "parent_fragment_id": path[-1] if path else None,
            "fragment_id": fid, "depth": depth,
            "event_summary": fragment.get("event_summary") or fragment.get("narrative_text", "")[:180],
            "status": "ending" if fragment.get("ending") is True else "ready",
            "narrative_text": fragment.get("narrative_text", ""), "decision_prompt": fragment.get("decision_prompt"),
            "source_id": source["source_id"], "source_url": source.get("url"),
            "source_ref": {
                "source_id": source["source_id"], "content_id": source.get("content_id"), "url": source.get("url"),
                "author_name": source.get("author_name"), "evidence_anchor": fragment.get("evidence_anchor"),
                "source_fact_ids": fragment.get("source_fact_ids", []), "source_facts": copy.deepcopy(fragment.get("source_facts", [])),
                "adaptation": fragment.get("adaptation"), "requires": fragment.get("requires", []),
                "forbids": fragment.get("forbids", []), "source_author_is_protagonist": False,
            },
            "state_before": copy.deepcopy(current_bible),
            "state_delta": {
                "new_facts": [x for x in after_bible.get("facts", []) if x.get("fact_id") not in {old.get("fact_id") for old in current_bible.get("facts", [])}],
                "event_tags_added": [x for x in fragment.get("event_tags", []) if x not in current_bible.get("covered_event_tags", [])],
                "character_tags_added": [x for x in fragment.get("character_tags", []) if x not in current_bible.get("covered_character_tags", [])],
            },
            "state_after": copy.deepcopy(after_bible),
            "consistency": consistency, "choices": [],
            "ending_id": fragment.get("ending_id") if fragment.get("ending") else None, "visited_count": 0,
        }
        tree["nodes"][node_id] = node
        if fragment.get("ending") is True:
            required_events = set(intent.get("required_event_tags", []))
            required_characters = set(intent.get("required_character_tags", []))
            if not required_events.issubset(set(after_bible.get("covered_event_tags", []))):
                tree["nodes"].pop(node_id, None)
                return None
            if not required_characters.issubset(set(after_bible.get("covered_character_tags", []))):
                tree["nodes"].pop(node_id, None)
                return None
            return node_id
        if depth >= max_depth:
            node["status"] = "frontier"
            return node_id

        choice_map = fragment.get("next_candidates", {})
        valid_choices: list[dict[str, Any]] = []
        used_child_fragment_ids: set[str] = set()
        for choice in fragment.get("choices", []):
            child_ids: list[str] = []
            candidate_ids = sorted(
                choice_map.get(choice.get("id"), []),
                key=lambda candidate_id: fragment_preference_score(fragments.get(candidate_id, {}), intent),
                reverse=True,
            )
            for child_fid in candidate_ids:
                if child_fid in used_child_fragment_ids:
                    continue
                choice_bible = copy.deepcopy(after_bible)
                choice_bible.setdefault("player_choices", []).append({"fragment_id": fid, "choice_id": choice["id"], "label": choice["label"]})
                child_id = recurse(child_fid, choice_bible, depth + 1, path + [fid])
                if child_id:
                    child_ids.append(child_id)
                    used_child_fragment_ids.add(child_fid)
            if child_ids:
                valid_choices.append({
                    "id": choice["id"], "label": choice["label"], "hint": choice.get("hint"),
                    "next_node_ids": child_ids,
                })
        valid_choices = valid_choices[:3]
        if not 2 <= len(valid_choices) <= 3:
            if fragment.get("safe_ending") is True:
                node["status"] = "ending"
                node["choices"] = []
                return node_id
            node["status"] = "unplayable"
            tree["nodes"].pop(node_id, None)
            return None
        node["choices"] = valid_choices
        return node_id

    root_id = recurse(start_fragment_id, bible, 0, [])
    if not root_id:
        raise ValueError("开场无法形成至少两个合法分支；不得为了凑数编造后续素材")
    tree["root_node_id"] = root_id
    tree["current_node_id"] = root_id
    tree["nodes"][root_id]["visited_count"] += 1
    tree["playthroughs"] = [{
        "playthrough_id": "playthrough-1", "path": [root_id], "choices": {}, "status": "active",
    }]
    return tree


def choose_branch(tree: dict[str, Any], choice_id: str, candidate_index: int = 0) -> dict[str, Any]:
    updated = copy.deepcopy(tree)
    node = updated.get("nodes", {}).get(updated.get("current_node_id"))
    if not node:
        raise ValueError("当前节点不存在")
    choice = next((c for c in node.get("choices", []) if c["id"] == choice_id), None)
    if not choice:
        raise ValueError("choice_id 不属于当前节点的预设选项")
    targets = choice.get("next_node_ids", [])
    if not targets:
        raise ValueError("该选择没有真实、合格的后续素材")
    if candidate_index < 0 or candidate_index >= len(targets):
        raise ValueError("candidate_index 超出范围")
    target_id = targets[candidate_index]
    playthrough = next(p for p in updated["playthroughs"] if p["playthrough_id"] == updated["active_playthrough_id"])
    playthrough["choices"][node["node_id"]] = choice_id
    playthrough["path"].append(target_id)
    if updated["nodes"][target_id].get("status") == "ending":
        playthrough["status"] = "completed"
    updated["current_node_id"] = target_id
    updated["nodes"][target_id]["visited_count"] += 1
    return updated


def start_replay(tree: dict[str, Any]) -> dict[str, Any]:
    updated = copy.deepcopy(tree)
    for old_playthrough in updated.get("playthroughs", []):
        if old_playthrough.get("status") == "active":
            old_playthrough["status"] = "archived"
    pid = f"playthrough-{len(updated.get('playthroughs', [])) + 1}"
    updated["playthroughs"].append({
        "playthrough_id": pid, "path": [updated["root_node_id"]], "choices": {}, "status": "active",
    })
    updated["active_playthrough_id"] = pid
    updated["current_node_id"] = updated["root_node_id"]
    updated["nodes"][updated["root_node_id"]]["visited_count"] += 1
    return updated


def handle_opening_confirmation(action: str, candidate_ids: list[str], selected_id: str) -> dict[str, Any]:
    if selected_id not in candidate_ids:
        raise ValueError("当前开场不属于已筛选的候选列表")
    if action == "confirm":
        return {"status": "confirmed", "selected_opening_id": selected_id, "allow_free_text": False}
    if action == "replace":
        alternatives = [x for x in candidate_ids if x != selected_id]
        if not alternatives:
            raise ValueError("没有其他合格开场；请通过预设标签微调筛选条件")
        return {"status": "choose_another_opening", "selected_opening_id": None,
                "alternative_opening_ids": alternatives, "allow_free_text": False}
    if action == "retune":
        return {"status": "reselect_intent", "selected_opening_id": None,
                "required_action": "重新选择四题中的预设标签", "allow_free_text": False}
    raise ValueError("开场操作只能是 confirm / replace / retune")


def resume_playthrough(tree: dict[str, Any]) -> dict[str, Any]:
    playthrough_id = tree.get("active_playthrough_id")
    playthrough = next((x for x in tree.get("playthroughs", []) if x.get("playthrough_id") == playthrough_id), None)
    if not playthrough:
        raise ValueError("没有可恢复的活动周目")
    current_id = tree.get("current_node_id")
    node = tree.get("nodes", {}).get(current_id)
    if not node:
        raise ValueError("存档中的当前节点不存在")
    return {
        "playthrough_id": playthrough_id,
        "status": playthrough.get("status"),
        "active_path": list(playthrough.get("path", [])),
        "current_node_id": current_id,
        "current_node": copy.deepcopy(node),
        "saved_choices": copy.deepcopy(playthrough.get("choices", {})),
        "can_continue": playthrough.get("status") == "active",
    }


def playthrough_sources(tree: dict[str, Any], playthrough_id: str | None = None) -> list[dict[str, Any]]:
    pid = playthrough_id or tree.get("active_playthrough_id")
    playthrough = next((x for x in tree.get("playthroughs", []) if x.get("playthrough_id") == pid), None)
    if not playthrough:
        raise ValueError(f"找不到周目：{pid}")
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for node_id in playthrough.get("path", []):
        node = tree.get("nodes", {}).get(node_id)
        if not node:
            continue
        ref = node.get("source_ref", {})
        source_id = ref.get("source_id")
        if source_id and source_id not in seen:
            seen.add(source_id)
            result.append(copy.deepcopy(ref))
    return result


def _version_key(path: Path) -> tuple[int, ...]:
    """按版本号排序，避免依赖文件时间。"""
    parts = re.findall(r"\d+", path.name)
    return tuple(int(part) for part in parts) if parts else (0,)


def _cli_candidates() -> list[str]:
    """zhihu-cli 的候选路径，按优先级排列（与 backend/app/core/zhihu_cli.py 保持一致）。"""
    candidates: list[str] = []

    # 环境变量：ZHIHU_CLI 与历史名 ZHIHU_CLI_PATH 都认
    for env_name in ("ZHIHU_CLI", "ZHIHU_CLI_PATH"):
        value = (os.environ.get(env_name) or "").strip()
        if value:
            candidates.append(value)

    for name in ("zhihu-cli", "zhihu-cli.exe"):
        found = shutil.which(name)
        if found:
            candidates.append(found)

    local_app_data = (os.environ.get("LOCALAPPDATA") or "").strip()
    if local_app_data:
        candidates.append(
            str(Path(local_app_data) / "ZhihuCLI" / "current" / "zhihu-cli.exe")
        )
    candidates.append(
        str(Path.home() / "AppData" / "Local" / "ZhihuCLI" / "current" / "zhihu-cli.exe")
    )

    # 看山工作台（WorkBuddy 客户端）自带的 CLI：~/.box-agent-kanshan/cli/zhihu
    box_cli_dir = Path.home() / ".box-agent-kanshan" / "cli" / "zhihu"
    candidates.append(str(box_cli_dir / "current" / "zhihu-cli.exe"))
    versions_dir = box_cli_dir / "versions"
    if versions_dir.is_dir():
        try:
            newest_first = sorted(versions_dir.iterdir(), key=_version_key, reverse=True)
        except OSError:
            newest_first = []
        for version_dir in newest_first:
            exe = version_dir / "zhihu-cli.exe"
            if exe.exists():
                candidates.append(str(exe))
                break

    return candidates


def search_cli_path() -> str:
    for candidate in _cli_candidates():
        if candidate and (Path(candidate).exists() or shutil.which(candidate)):
            return candidate
    raise FileNotFoundError("找不到 zhihu-cli；设置 ZHIHU_CLI 或安装知乎官方 CLI")



def _question_items(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        data = payload.get("Data") or payload.get("data") or payload
        if isinstance(data, list):
            items = data
        elif isinstance(data, dict):
            items = (
                data.get("Items") or data.get("items")
                or data.get("Questions") or data.get("questions")
                or data.get("list") or []
            )
        else:
            items = []
    else:
        items = []
    result = []
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        title = str(
            item.get("Title") or item.get("title")
            or item.get("QuestionTitle") or item.get("question_title") or ""
        ).strip()
        url = str(
            item.get("Url") or item.get("url")
            or item.get("QuestionUrl") or item.get("question_url") or ""
        ).strip()
        key = re.sub(r"\s+", "", title).casefold()
        if not title or key in seen:
            continue
        seen.add(key)
        result.append({
            "question_id": str(item.get("QuestionID") or item.get("question_id") or "") or None,
            "title": title,
            "url": url or None,
        })
    return result


def run_zhihu_question_discovery(query: str, count: int = 5) -> dict[str, Any]:
    """Discover Zhihu mother questions through the official CLI only."""
    if not 1 <= count <= 10:
        raise ValueError("question recommend 的 count 范围为 1—10")
    cli = search_cli_path()
    proc = subprocess.run(
        [cli, "question", "recommend", "--query", query, "--count", str(count), "--pretty"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    if proc.returncode != 0:
        message = (proc.stderr.strip() or proc.stdout.strip())[:1200]
        upper = message.upper()
        error_code = "AUTH_REQUIRED" if (
            "AUTH_REQUIRED" in upper or "ACCESS SECRET" in upper
            or "NOT LOGGED IN" in upper or "UNAUTHORIZED" in upper
        ) else "QUESTION_DISCOVERY_FAILED"
        return {
            "status": "unavailable",
            "error_code": error_code,
            "error": message or f"question recommend exit={proc.returncode}",
            "questions": [],
            "query": query,
        }
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {
            "status": "invalid_response",
            "error_code": "INVALID_JSON",
            "error": "question recommend 返回内容不是 JSON",
            "questions": [],
            "query": query,
        }
    questions = _question_items(payload)
    return {
        "status": "ok" if questions else "empty",
        "error_code": None,
        "error": None,
        "questions": questions,
        "query": query,
        "returned_count": len(questions),
    }


def expand_queries_with_mother_questions(
    initial_queries: list[str],
    mother_questions: list[dict[str, Any]],
    max_queries: int = 8,
) -> tuple[list[str], list[dict[str, Any]]]:
    """Use returned mother-question titles as explicit query anchors."""
    queries = []
    lanes = []
    seen = set()
    for query in initial_queries:
        value = re.sub(r"\s+", " ", str(query)).strip()
        key = re.sub(r"\s+", "", value).casefold()
        if value and key not in seen:
            seen.add(key)
            queries.append(value)
            lanes.append({"lane_type": "table1_preference", "query": value})
    for question in mother_questions:
        title = str(question.get("title") or "").strip()
        if not title:
            continue
        variants = [
            f"{title} 真实经历 亲身经历 后来怎么样",
            f"{title} 选择过程 转折 结果",
        ]
        for query in variants:
            key = re.sub(r"\s+", "", query).casefold()
            if key in seen:
                continue
            seen.add(key)
            queries.append(query)
            lanes.append({
                "lane_type": "mother_question_anchor",
                "anchor_question_title": title,
                "anchor_question_url": question.get("url"),
                "query": query,
            })
            if len(queries) >= max_queries:
                return queries, lanes
    return queries[:max_queries], lanes[:max_queries]


_WEB_FALLBACK_MODULE: Any = None


def _load_web_fallback_module() -> Any:
    """按文件路径加载站外搜索模块，避免依赖 scripts 包可被 import 的环境。"""
    global _WEB_FALLBACK_MODULE
    if _WEB_FALLBACK_MODULE is not None:
        return _WEB_FALLBACK_MODULE
    import importlib.util

    path = Path(__file__).with_name("web_search_fallback.py")
    spec = importlib.util.spec_from_file_location("story_weaver_web_fallback", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("站外搜索模块缺失")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    _WEB_FALLBACK_MODULE = module
    return module


def build_web_fallback_candidates(queries: list[str], count: int) -> list[dict[str, Any]]:
    """知乎检索不可用时，把站外抓到长文转成同结构的候选。"""
    try:
        module = _load_web_fallback_module()
        stories = module.search_web_fallback(queries, count)
    except Exception:
        return []

    retrieved_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    candidates: list[dict[str, Any]] = []
    for story in stories:
        content = str(story.get("content") or "")
        if len(content) < 200:
            continue
        candidates.append({
            "source_id": "web:" + str(story.get("id") or ""),
            "source_type": "web",
            "content_id": str(story.get("id") or ""),
            "question_id": None,
            "content_type": "article",
            "title": story.get("title"),
            "author_name": story.get("author"),
            "author_id": None,
            "url": story.get("url"),
            "source_url": story.get("url"),
            "published_at": None,
            "updated_at": None,
            "vote_up_count": 0,
            "comment_count": 0,
            "collect_count": 0,
            "content_length": len(content),
            "search_summary": content[:800],
            "content_text": content,
            "full_text": content,
            "full_text_status": "full",
            "source_verified": True,
            "author_permission_status": "pending",
            "human_review_status": "pending",
            "privacy_review_status": "pending",
            "publish_status": "draft",
            "withdrawn": False,
            "evidence_anchors": [],
            "playable": False,
            "matched_queries": list(queries[:2]),
            "retrieved_at": retrieved_at,
        })
    return candidates


def _local_corpus_files() -> list[Path]:
    repo_root = ROOT.parents[1]
    candidates = [
        repo_root / "data" / "zhihu_stories_clean.json",
        ROOT / "data" / "zhihu_stories_clean.json",
        repo_root / "backend" / "material" / "zhihu_stories_clean.json",
    ]
    return [path for path in candidates if path.exists()]


def build_local_candidates(queries: list[str], count: int) -> list[dict[str, Any]]:
    """最后一道兜底：用仓库里已囤的真实故事，保证检索链路不给用户空手而归。"""
    files = _local_corpus_files()
    if not files:
        return []
    items: list[dict[str, Any]] = []
    for path in files[:1]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(data, dict):
            data = data.get("items") or data.get("stories") or data.get("data") or []
        if isinstance(data, list):
            items.extend(item for item in data if isinstance(item, dict))
    if not items:
        return []

    tokens = [
        token
        for token in re.findall(r"[\u4e00-\u9fa5]{2,6}", " ".join(queries))
        if token not in {"真实经历", "知乎", "故事", "经历"}
    ]

    def score(item: dict[str, Any]) -> tuple[int, int]:
        text = f"{item.get('title') or ''} {item.get('content_text') or ''}"
        hits = sum(1 for token in tokens if token in text)
        return hits, int(item.get("vote_up") or 0)

    retrieved_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    picked = sorted(items, key=score, reverse=True)[: max(1, count)]
    results: list[dict[str, Any]] = []
    for item in picked:
        content = str(item.get("content_text") or "")
        if len(content) < 200:
            continue
        content_id = str(item.get("content_id") or item.get("id") or "")
        results.append({
            "source_id": "local:" + content_id,
            "source_type": "local_corpus",
            "content_id": content_id,
            "question_id": None,
            "content_type": item.get("content_type") or "Article",
            "title": item.get("title"),
            "author_name": item.get("author"),
            "author_id": None,
            "url": item.get("url"),
            "source_url": item.get("url"),
            "published_at": None,
            "updated_at": None,
            "vote_up_count": int(item.get("vote_up") or 0),
            "comment_count": int(item.get("comment_count") or 0),
            "collect_count": 0,
            "content_length": len(content),
            "search_summary": content[:800],
            "content_text": content,
            "full_text": content,
            "full_text_status": "full",
            "source_verified": True,
            "author_permission_status": "pending",
            "human_review_status": "pending",
            "privacy_review_status": "pending",
            "publish_status": "draft",
            "withdrawn": False,
            "evidence_anchors": [],
            "playable": False,
            "matched_queries": list(queries[:2]),
            "retrieved_at": retrieved_at,
        })
    return results


def _web_fallback_diagnostic() -> str:
    """把站外兜底的失败细节压成一行，便于排查是搜不到还是抓不到。"""
    try:
        module = _load_web_fallback_module()
    except Exception as exc:
        return f"module_unavailable: {str(exc)[:80]}"
    diag = getattr(module, "LAST_DIAGNOSTIC", None) or {}
    queries = diag.get("queries") or []
    total_hits = sum(int(item.get("hits") or 0) for item in queries)
    return (
        f"query={len(queries)} search_hits={total_hits} "
        f"fetched={diag.get('fetched', 0)} kept={diag.get('kept', 0)}"
    )


def run_zhihu_search_pipeline(queries: list[str], count: int = 10) -> dict[str, Any]:
    """Mother-question discovery -> title-anchor query expansion -> official Zhihu search."""
    if not queries:
        raise ValueError("至少需要一条由表一生成的初始查询词")
    discovery_query = " ".join(queries[:2])
    try:
        discovery = run_zhihu_question_discovery(discovery_query, count=5)
    except subprocess.TimeoutExpired:
        discovery = {
            "status": "unavailable",
            "error_code": "QUESTION_DISCOVERY_TIMEOUT",
            "error": "question recommend 超时；继续使用表一初始 Query。",
            "questions": [],
            "query": discovery_query,
        }
    except FileNotFoundError as exc:
        discovery = {
            "status": "unavailable",
            "error_code": "CLI_NOT_FOUND",
            "error": str(exc)[:1200],
            "questions": [],
            "query": discovery_query,
        }
    except OSError as exc:
        discovery = {
            "status": "unavailable",
            "error_code": "QUESTION_DISCOVERY_UNAVAILABLE",
            "error": str(exc)[:1200],
            "questions": [],
            "query": discovery_query,
        }
    expanded_queries, query_lanes = expand_queries_with_mother_questions(
        queries, discovery.get("questions", []), max_queries=8
    )
    fallback_reason = ""
    try:
        result = run_zhihu_search(expanded_queries, count)
    except (RuntimeError, OSError, FileNotFoundError) as exc:
        # 站外/本地兜底优先用表一原始主题词（更贴用户选择），带上两条扩展词补召回
        fallback_queries = list(dict.fromkeys(list(queries) + list(expanded_queries[:2])))
        fallback_candidates = build_web_fallback_candidates(fallback_queries, count)
        fallback_kind = "web_search"
        if not fallback_candidates:
            fallback_candidates = build_local_candidates(fallback_queries, count)
            fallback_kind = "local_corpus"
        if not fallback_candidates:
            raise RuntimeError(
                f"{str(exc)[:200]}；站外兜底未取到素材（{_web_fallback_diagnostic()}）；本地语料也没有可用项"
            ) from exc
        fallback_reason = str(exc)[:300]
        result = {
            "schema_version": "story-weaver.retrieval-candidates.v1",
            "queries": expanded_queries,
            "count_per_query": count,
            "candidate_count": len(fallback_candidates),
            "candidates": fallback_candidates,
            "raw_search_responses": [],
            "notice": "知乎检索不可用，已切换到站外公开搜索；候选仍需核验与授权，不能直接进入游戏。",
            "fallback_source": fallback_kind,
            "fallback_reason": fallback_reason,
        }
        if fallback_kind == "local_corpus":
            result["notice"] = "知乎检索与站外搜索都不可用，已回退到本地已囤故事；候选仍需核验与授权。"
    result["mother_question_discovery"] = discovery
    result["mother_questions"] = discovery.get("questions", [])
    result["query_lanes"] = query_lanes
    result["initial_queries"] = queries
    result["queries"] = expanded_queries
    result["degraded"] = discovery.get("status") != "ok" or bool(fallback_reason)
    pipeline_steps = [
        "table1_preference_queries",
        "official_question_recommend",
        "mother_question_title_anchors",
        "multi_query_zhihu_search",
        "candidate_deduplication",
    ]
    if fallback_reason:
        pipeline_steps.append(
            "web_search_fallback" if fallback_kind == "web_search" else "local_corpus_fallback"
        )
    result["retrieval_pipeline"] = pipeline_steps
    return result


def run_zhihu_search(queries: list[str], count: int = 10) -> dict[str, Any]:
    if not 1 <= count <= 10:
        raise ValueError("zhihu-cli search zhihu 的 count 范围为 1—10")
    cli = search_cli_path()
    candidates: dict[str, dict[str, Any]] = {}
    raw_runs = []
    retrieved_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for query in queries:
        proc = subprocess.run(
            [cli, "search", "zhihu", "--query", query, "--count", str(count), "--pretty"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"知乎搜索失败（exit={proc.returncode}）：{proc.stderr.strip() or proc.stdout.strip()}")
        try:
            payload = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            raise RuntimeError("zhihu-cli 返回内容不是 JSON；已停止，不把错误响应当成无结果") from exc
        raw_runs.append({"query": query, "response": payload})
        data = payload.get("Data") or payload.get("data") or {}
        items = data.get("Items") or data.get("items") or []
        for item in items:
            cid = str(item.get("ContentID") or item.get("content_id") or "")
            if not cid:
                continue
            candidate = {
                "source_id": "zhihu:" + cid,
                "source_type": "zhihu",
                "content_id": cid,
                "question_id": item.get("QuestionID") or item.get("question_id"),
                "content_type": item.get("ContentType") or item.get("content_type"),
                "title": item.get("Title") or item.get("title"),
                "author_name": item.get("AuthorName") or item.get("author_name"),
                "author_id": item.get("AuthorID") or item.get("author_id") or item.get("AuthorUID") or item.get("author_uid"),
                "url": item.get("Url") or item.get("url"),
                "source_url": item.get("Url") or item.get("url"),
                "published_at": item.get("PublishedAt") or item.get("published_at"),
                "updated_at": item.get("UpdatedAt") or item.get("updated_at"),
                "vote_up_count": item.get("VoteupCount") or item.get("vote_up_count") or item.get("voteup_count") or 0,
                "comment_count": item.get("CommentCount") or item.get("comment_count") or 0,
                "collect_count": item.get("CollectCount") or item.get("collect_count") or 0,
                "content_length": item.get("ContentLength") or item.get("content_length"),
                "search_summary": item.get("ContentText") or item.get("content_text") or "",
                "full_text_status": "summary_only",
                "source_verified": False,
                "author_permission_status": "pending",
                "human_review_status": "pending",
                "privacy_review_status": "pending",
                "publish_status": "draft",
                "withdrawn": False,
                "evidence_anchors": [],
                "playable": False,
                "matched_queries": [],
                "retrieved_at": retrieved_at,
            }
            existing = candidates.get(cid)
            matched_queries = list(existing.get("matched_queries", [])) if existing else []
            if query not in matched_queries:
                matched_queries.append(query)
            candidate["matched_queries"] = matched_queries
            if existing:
                # Preserve the best available summary and metadata across all query lanes.
                if len(str(candidate.get("search_summary") or "")) > len(str(existing.get("search_summary") or "")):
                    existing["search_summary"] = candidate["search_summary"]
                for key, value in candidate.items():
                    if existing.get(key) in (None, "", 0, []) and value not in (None, "", 0, []):
                        existing[key] = value
                existing["matched_queries"] = matched_queries
                existing["retrieved_at"] = retrieved_at
            else:
                candidates[cid] = candidate
    return {
        "schema_version": "story-weaver.retrieval-candidates.v1", "queries": queries,
        "count_per_query": count, "candidate_count": len(candidates), "candidates": list(candidates.values()),
        "raw_search_responses": raw_runs,
        "notice": "ContentText 是搜索摘要，不是完整原文。所有候选均为待核验、待授权、待审核状态，不能直接进入游戏。",
    }


def cmd_cards(args: argparse.Namespace) -> None:
    emit(build_cards(read_json(args.catalog) if args.catalog else None, args.demo))


def cmd_intent(args: argparse.Namespace) -> None:
    data = read_json(args.input)
    allowed = None
    if args.catalog:
        catalog = read_json(args.catalog)
        allowed = catalog_tags(catalog, "production")
    result = build_intent_from_answers(data, allowed) if args.answers else validate_intent(data, allowed)
    emit({"valid": True, "intent": result})


def cmd_queries(args: argparse.Namespace) -> None:
    emit({"queries": build_queries(validate_intent(read_json(args.intent)), args.route_tag or [])})


def cmd_score(args: argparse.Namespace) -> None:
    data = read_json(args.input)
    emit(score_story(data.get("text", ""), data.get("full_text_status", "full"), args.min_length))


def cmd_source_gate(args: argparse.Namespace) -> None:
    ok, reasons = source_is_eligible(read_json(args.input), args.mode)
    emit({"eligible": ok, "mode": args.mode, "reasons": reasons})


def cmd_consistency(args: argparse.Namespace) -> None:
    emit(check_candidate_consistency(read_json(args.bible), read_json(args.candidate)))


def cmd_build_tree(args: argparse.Namespace) -> None:
    catalog = read_json(args.catalog)
    intent = validate_intent(read_json(args.intent), catalog_tags(catalog, args.mode))
    tree = build_branch_tree(catalog, args.start, intent, args.mode, args.max_depth)
    if args.output:
        write_json(args.output, tree)
    emit({
        "ok": True, "root_node_id": tree["root_node_id"], "node_count": len(tree["nodes"]),
        "playable_decision_nodes": sum(1 for n in tree["nodes"].values() if n["status"] == "ready"),
        "ending_nodes": sum(1 for n in tree["nodes"].values() if n["status"] == "ending"),
        "output": args.output, "tree": tree if args.inline else None,
    })


def cmd_choose(args: argparse.Namespace) -> None:
    updated = choose_branch(read_json(args.tree), args.choice, args.candidate_index)
    write_json(args.output, updated)
    playthrough = next(p for p in updated["playthroughs"] if p["playthrough_id"] == updated["active_playthrough_id"])
    emit({"ok": True, "current_node_id": updated["current_node_id"], "selected_path": playthrough["path"],
          "unselected_branches_preserved": True, "output": args.output})


def cmd_replay(args: argparse.Namespace) -> None:
    tree = start_replay(read_json(args.tree))
    write_json(args.output, tree)
    emit({"ok": True, "active_playthrough_id": tree["active_playthrough_id"],
          "current_node_id": tree["current_node_id"], "existing_nodes_preserved": True, "output": args.output})


def cmd_opening_action(args: argparse.Namespace) -> None:
    candidates = read_json(args.candidates)
    emit(handle_opening_confirmation(args.action, candidates, args.selected))


def cmd_resume(args: argparse.Namespace) -> None:
    emit(resume_playthrough(read_json(args.tree)))


def cmd_playthrough_report(args: argparse.Namespace) -> None:
    tree = read_json(args.tree)
    pid = args.playthrough_id or tree.get("active_playthrough_id")
    playthrough = next((x for x in tree.get("playthroughs", []) if x.get("playthrough_id") == pid), None)
    if not playthrough:
        raise ValueError(f"找不到周目：{pid}")
    nodes = [tree.get("nodes", {}).get(x) for x in playthrough.get("path", [])]
    nodes = [x for x in nodes if x]
    endings = [x for x in nodes if x.get("status") == "ending"]
    emit({
        "playthrough_id": pid,
        "status": playthrough.get("status"),
        "path": playthrough.get("path", []),
        "ending_node_id": endings[-1]["node_id"] if endings else None,
        "sources": playthrough_sources(tree, pid),
    })


def cmd_search(args: argparse.Namespace) -> None:
    queries = build_queries(validate_intent(read_json(args.intent)), args.route_tag or []) if args.intent else (args.query or [])
    if not queries:
        raise ValueError("必须提供表一生成的故事方向或查询词")
    if args.dry_run:
        expanded, lanes = expand_queries_with_mother_questions(
            queries,
            [{"title": "<知乎母问题标题>", "url": None}],
            max_queries=8,
        )
        emit({
            "dry_run": True,
            "initial_queries": queries,
            "queries": expanded,
            "query_lanes": lanes,
            "mother_question_discovery": {"status": "not_run", "reason": "dry_run"},
            "count_per_query": args.count,
            "notice": "未调用知乎 API，也未消耗搜索额度；母问题标题为占位符，仅展示扩展规则。",
        })
        return
    result = run_zhihu_search_pipeline(queries, args.count)
    if args.output:
        write_json(args.output, result)
    emit({"output": args.output, **{k: v for k, v in result.items() if k != "raw_search_responses"}})


def cmd_demo(args: argparse.Namespace) -> None:
    data = read_json(ROOT / "tests" / "fixtures" / "synthetic_route.json")
    intent = validate_intent(data["intent"], catalog_tags(data["catalog"], "test"))
    tree = build_branch_tree(data["catalog"], "F001", intent, "test", max_depth=4)
    route = []
    for choice_id in ("c_relocate", "c_budget", "c_continue"):
        node = tree["nodes"][tree["current_node_id"]]
        choice = next(c for c in node["choices"] if c["id"] == choice_id)
        target = tree["nodes"][choice["next_node_ids"][0]]
        route.append({"from": node["fragment_id"], "choice": choice["label"],
                      "to": target["fragment_id"], "source_id": target["source_ref"]["source_id"]})
        tree = choose_branch(tree, choice_id)
    ending = tree["nodes"][tree["current_node_id"]]
    replayed = start_replay(tree)
    stay_choice = next(c for c in replayed["nodes"][replayed["current_node_id"]]["choices"] if c["id"] == "c_stay")
    result = {
        "test_only": True,
        "notice": "以下全部是合成测试剧情，不是知乎真实故事，不可作为正式可玩素材。",
        "four_question_intent": intent, "route": route, "ending_fragment_id": ending["fragment_id"],
        "node_count": len(tree["nodes"]), "unselected_branches_retained": True,
        "replay_id": replayed["active_playthrough_id"], "alternative_branch_available": bool(stay_choice["next_node_ids"]),
        "source_author_is_protagonist": False,
    }
    if args.output:
        write_json(args.output, {"tree": tree, "demo": result})
    emit(result)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Story Weaver Skill deterministic runtime helpers")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("cards", help="输出四题预设卡片")
    p.add_argument("--catalog"); p.add_argument("--demo", action="store_true"); p.set_defaults(func=cmd_cards)
    p = sub.add_parser("intent", help="校验 Intent 或四张卡片的选择结果")
    p.add_argument("--input", required=True); p.add_argument("--answers", action="store_true"); p.add_argument("--catalog"); p.set_defaults(func=cmd_intent)
    p = sub.add_parser("queries", help="根据 Intent 生成故事导向知乎检索词")
    p.add_argument("--intent", required=True); p.add_argument("--route-tag", action="append"); p.set_defaults(func=cmd_queries)
    p = sub.add_parser("score-story", help="对完整原文计算故事性信号")
    p.add_argument("--input", required=True); p.add_argument("--min-length", type=int, default=200); p.set_defaults(func=cmd_score)
    p = sub.add_parser("source-gate", help="检查来源是否满足正式可玩门槛")
    p.add_argument("--input", required=True); p.add_argument("--mode", choices=("production", "test"), default="production"); p.set_defaults(func=cmd_source_gate)
    p = sub.add_parser("consistency", help="将候选片段与整本 Story Bible 比较")
    p.add_argument("--bible", required=True); p.add_argument("--candidate", required=True); p.set_defaults(func=cmd_consistency)
    p = sub.add_parser("build-tree", help="按每个选择的真实后续素材构建分支树")
    p.add_argument("--catalog", required=True); p.add_argument("--intent", required=True); p.add_argument("--start", required=True)
    p.add_argument("--mode", choices=("production", "test"), default="production"); p.add_argument("--max-depth", type=int, default=3)
    p.add_argument("--output"); p.add_argument("--inline", action="store_true"); p.set_defaults(func=cmd_build_tree)
    p = sub.add_parser("choose", help="推进当前分支，不删除未选分支")
    p.add_argument("--tree", required=True); p.add_argument("--choice", required=True); p.add_argument("--candidate-index", type=int, default=0)
    p.add_argument("--output", required=True); p.set_defaults(func=cmd_choose)
    p = sub.add_parser("replay", help="从根节点开启新周目并保留原分支树")
    p.add_argument("--tree", required=True); p.add_argument("--output", required=True); p.set_defaults(func=cmd_replay)
    p = sub.add_parser("opening-action", help="开场确认 / 换一个 / 通过预设标签微调")
    p.add_argument("--action", choices=("confirm", "replace", "retune"), required=True)
    p.add_argument("--candidates", required=True); p.add_argument("--selected", required=True); p.set_defaults(func=cmd_opening_action)
    p = sub.add_parser("resume", help="恢复当前周目的存档节点")
    p.add_argument("--tree", required=True); p.set_defaults(func=cmd_resume)
    p = sub.add_parser("playthrough-report", help="输出当前周目的路线、结局和全部来源")
    p.add_argument("--tree", required=True); p.add_argument("--playthrough-id"); p.set_defaults(func=cmd_playthrough_report)
    p = sub.add_parser("search", help="通过知乎官方 CLI 检索；默认只保存候选，不授予可玩资格")
    p.add_argument("--intent"); p.add_argument("--query", action="append"); p.add_argument("--route-tag", action="append")
    p.add_argument("--count", type=int, default=10); p.add_argument("--dry-run", action="store_true"); p.add_argument("--output")
    p.set_defaults(func=cmd_search)
    p = sub.add_parser("demo-route", help="跑通一条仅供测试的完整合成路线")
    p.add_argument("--output"); p.set_defaults(func=cmd_demo)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        args.func(args)
        return 0
    except (ValueError, FileNotFoundError, KeyError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    except subprocess.TimeoutExpired:
        print(json.dumps({"ok": False, "error": "知乎搜索超时；停止自动重试"}, ensure_ascii=False), file=sys.stderr)
        return 5
    except RuntimeError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 6


if __name__ == "__main__":
    raise SystemExit(main())
