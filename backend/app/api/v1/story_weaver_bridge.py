"""
Story Weaver 前端适配桥接层（方案 A）：
将 `frontend/`（React 4题引导开局 + StoryWeaverAdapter）无缝接到 `backend/` Multi-Agent 叙事引擎：
1. 提供 /api/v1/story-weaver/*（catalog / intent-cards / intent/validate / materials/search / openings/search）；
2. 提供 /api/v1/stories/* 的 Story Weaver 风格开局预览、确认、分支节点推演、多周目重玩与结局溯源；
3. 底层复用 NarrativeOrchestrator（retrieve.py 上游抓知乎 -> SlicerAgent -> OpeningAgent ->
   SpeculativeRunner[高优先级知乎补抓 > Agent 知识分叉] -> CriticAgent -> NarratorAgent）。
"""

from __future__ import annotations

import asyncio
import copy
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from app.config import REPO_ROOT
from app.core.compose_agent import _split_pages
from app.core.genre_prompts import get_pack, resolve_genre_id, select_genre
from app.core.models import BudgetPlan, Intent as CoreIntent
from app.engine.agents.base_agent import LLMCallError
from app.engine.agents.narrator_agent import resolve_pages_for_text
from app.engine.blackboard.slice_pool import SlicePoolManager
from app.engine.blackboard.story_blackboard import StoryBlackboard
from app.engine.orchestrator import NarrativeOrchestrator, RunRuntimeSession
from app.engine.protocols import (
    AskUserOption,
    AskUserQuestionItem,
    AskUserRequestSchema,
    AskUserResponsePayload,
    ProtagonistProfile,
    RetrievalContext,
    SearchPlan,
    StoryIntent,
    StoryRunCreate,
    StoryRunEntity,
    ZhihuPostRef,
)
from app.engine.schemas.blackboard_state import EpisodicStep, StorySnapshot
from app.engine.schemas.slice_capsule import BodySliceCapsule
from app.engine.schemas.tree_node import LookaheadNode, NodeRolloutStatus
from app.engine.tree.lookahead_tree import LookaheadTreeManager

DURATION_MAP: dict[str, dict[str, Any]] = {
    "quick": {"label": "快速体验", "target_minutes": [3, 4], "target_decisions": [2, 3]},
    "standard": {"label": "沉浸体验", "target_minutes": [10, 15], "target_decisions": [4, 5]},
    "deep": {"label": "深度体验", "target_minutes": [20, 30], "target_decisions": [6, 8]},
}

DEFAULT_TAXONOMY: dict[str, Any] = {
    "labels": {
        "career": "事业与职业",
        "career_change": "职业转型",
        "entrepreneurship": "创业",
        "resignation": "裸辞 / 辞职",
        "education": "学业与成长",
        "graduate_exam": "考研",
        "relationship": "感情与关系",
        "family": "家庭与亲情",
        "health": "健康与意外",
        "finance": "金钱与生活",
        "adventure": "冒险与生存",
        "life_decision": "人生重大选择",
        "comeback": "逆风翻盘",
        "mystery": "悬疑推理",
        "twists": "反转不断",
        "supernatural": "灵异怪谈",
        "horror": "惊悚恐怖",
        "adventure_survival": "冒险求生",
        "healing": "温情治愈",
        "realistic_choice": "现实抉择",
        "growth": "成长蜕变",
        "dark_humor": "黑色幽默",
        "tragedy": "悲剧 / 沉重",
        "light_daily": "轻松日常",
        "parents_or_elders": "父母或长辈",
        "siblings_or_relatives": "兄弟姐妹 / 其他亲属",
        "partner_spouse": "恋人 / 配偶",
        "child": "子女",
        "friend": "朋友",
        "colleague_boss_partner": "同事 / 老板 / 合作伙伴",
        "stranger_opponent": "陌生人 / 对手",
        "solo_action": "独自行动",
        "failure": "挫败失利",
        "job_offer": "收到录用 / 新机会",
        "family_care": "家庭照料",
        "debt": "负债",
        "betrayal": "背叛",
        "relocation": "迁居",
        "recovery": "康复",
        "career_failure": "事业失败",
    },
    "demo_tags": {
        "topics": [
            "career",
            "career_change",
            "entrepreneurship",
            "education",
            "relationship",
            "family",
            "health",
            "finance",
            "adventure",
            "life_decision",
        ],
        "genres": [
            "comeback",
            "mystery",
            "twists",
            "supernatural",
            "horror",
            "adventure_survival",
            "healing",
            "realistic_choice",
            "growth",
            "dark_humor",
            "tragedy",
            "light_daily",
        ],
        "characters": [
            "parents_or_elders",
            "siblings_or_relatives",
            "partner_spouse",
            "child",
            "friend",
            "colleague_boss_partner",
            "stranger_opponent",
            "solo_action",
        ],
        "events": [
            "entrepreneurship",
            "failure",
            "comeback",
            "exam",
            "resignation",
            "breakup",
            "marriage",
            "divorce",
            "illness",
            "injury",
            "debt",
            "betrayal",
            "relocation",
            "travel",
            "survival",
            "paranormal_event",
            "death",
            "violence",
            "crime",
            "recovery",
            "career_failure",
        ],
    },
}

_TOPIC_KEYWORD_HINTS: dict[str, list[str]] = {
    "career": ["职场", "工作", "辞职", "大厂"],
    "career_change": ["转行", "职业转型", "跳槽"],
    "entrepreneurship": ["创业", "开店", "合伙", "现金流"],
    "resignation": ["裸辞", "辞职", "空窗期"],
    "unemployment": ["失业", "空窗期", "找工作"],
    "job_search": ["求职", "秋招", "面试"],
    "education": ["考研", "二战", "毕业", "上岸"],
    "graduate_exam": ["考研", "二战", "上岸"],
    "relationship": ["分手", "恋爱", "感情"],
    "family": ["父母", "家庭", "返乡"],
    "finance": ["负债", "存钱", "房租", "投资"],
    "adventure": ["旅行", "陌生环境", "求生"],
    "supernatural_experience": ["灵异", "怪事", "深夜"],
    "life_decision": ["人生选择", "抉择", "辞职"],
}


def _load_taxonomy() -> dict[str, Any]:
    for candidate in (
        REPO_ROOT / "skills" / "story-weaver" / "templates" / "taxonomy.json",
        REPO_ROOT.parent / "skills" / "story-weaver" / "templates" / "taxonomy.json",
    ):
        if candidate.exists():
            try:
                data = json.loads(candidate.read_text(encoding="utf-8-sig"))
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
    return DEFAULT_TAXONOMY


def _utc_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


class BridgeError(Exception):
    def __init__(self, status_code: int, error_code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.message = message


@dataclass
class PreparedOpening:
    opening_id: str
    title: str
    subtitle: str
    root_node_id: str
    opening_text: str
    kan_shan_greeting: str
    protagonist: ProtagonistProfile
    snapshot: StorySnapshot
    topic_tags: list[str]
    genre_tags: list[str]
    source_ref: dict[str, Any]

    def to_candidate_dict(self) -> dict[str, Any]:
        return {
            "opening_id": self.opening_id,
            "title": self.title,
            "subtitle": self.subtitle,
            "root_node_id": self.root_node_id,
            "opening_text": self.opening_text,
            "topic_tags": list(self.topic_tags),
            "genre_tags": list(self.genre_tags),
            "source_ref": copy.deepcopy(self.source_ref),
        }


@dataclass
class BridgeRunState:
    run_id: str
    v1_intent: dict[str, Any]
    engine_intent: StoryIntent
    total_stages: int
    status: str = "intent"  # "intent" | "opening" | "running" | "completed"
    title: str = "未命名岔路口"
    created_at: str = field(default_factory=_utc_iso)
    updated_at: str = field(default_factory=_utc_iso)
    saved_at: str = field(default_factory=_utc_iso)
    prepared_openings: dict[str, PreparedOpening] = field(default_factory=dict)
    opening_candidates: list[dict[str, Any]] = field(default_factory=list)
    preview_opening_id: str | None = None
    selected_opening_id: str | None = None
    branch_tree: dict[str, Any] | None = None
    current_node_id: str | None = None
    active_playthrough_id: str | None = None
    # node_id -> LookaheadNode 快照与引擎上下文，支持多周目重玩保留未选分支
    node_lookahead_map: dict[str, LookaheadNode] = field(default_factory=dict)
    cached_blackboard: StoryBlackboard | None = None
    cached_search_plan: SearchPlan | None = None
    user_preamble: str | None = None
    user_notes: list[str] = field(default_factory=list)
    ask_history: list[dict[str, Any]] = field(default_factory=list)
    cached_pre_opening_ask: dict[str, Any] | None = None
    prewarm_ask_task: asyncio.Task[Any] | None = None
    bg_slice_task: asyncio.Task[Any] | None = None

    def touch(self) -> None:
        now = _utc_iso()
        self.updated_at = now
        self.saved_at = now

    def to_story_run_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "title": self.title,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "saved_at": self.saved_at,
            "status": self.status,
            "mode": "api",
            "intent": copy.deepcopy(self.v1_intent),
            "user_preamble": self.user_preamble,
            "ask_history_count": len(self.ask_history),
            "opening_candidates": copy.deepcopy(self.opening_candidates),
            "preview_opening_id": self.preview_opening_id,
            "selected_opening_id": self.selected_opening_id,
            "branch_tree": copy.deepcopy(self.branch_tree),
            "current_node_id": self.current_node_id,
            "active_playthrough_id": self.active_playthrough_id,
        }


class StoryWeaverBridgeService:
    """将 Story Weaver 四题引导前端协议映射到 NarrativeOrchestrator 实时多智能体引擎。"""

    def __init__(self, orch: NarrativeOrchestrator) -> None:
        self.orch = orch
        self.runs: dict[str, BridgeRunState] = {}

    @staticmethod
    def _skill_exec(command: str) -> dict[str, Any]:
        return {
            "engine": "multi-agent-narrative-engine",
            "command": command,
            "call_id": f"ma-{uuid4().hex[:12]}",
            "exit_code": 0,
            "timed_out": False,
        }

    def get_catalog(self) -> dict[str, Any]:
        tax = _load_taxonomy()
        labels = tax.get("labels", {})
        tags = tax.get("demo_tags") or tax.get("allowed_tags") or DEFAULT_TAXONOMY["demo_tags"]
        return {
            "schema_version": "story-weaver.catalog.v1",
            "mode": "api",
            "synthetic_test": False,
            "playable_opening_available": True,
            "notice": None,
            "topics": [{"id": t, "label": labels.get(t, t)} for t in tags.get("topics", [])],
            "genres": [{"id": g, "label": labels.get(g, g)} for g in tags.get("genres", [])],
            "characters": [{"id": c, "label": labels.get(c, c)} for c in tags.get("characters", [])],
            "events": [{"id": e, "label": labels.get(e, e)} for e in tags.get("events", [])],
            "skill_execution": self._skill_exec("cards"),
        }

    def get_intent_cards(self) -> dict[str, Any]:
        tax = _load_taxonomy()
        labels = tax.get("labels", {})
        tags = tax.get("demo_tags") or tax.get("allowed_tags") or DEFAULT_TAXONOMY["demo_tags"]
        topic_options = [{"id": t, "label": labels.get(t, t)} for t in tags.get("topics", [])]
        topic_options.append({"id": "random", "label": "完全随机"})
        genre_options = [{"id": g, "label": labels.get(g, g)} for g in tags.get("genres", [])]
        genre_options.append({"id": "unlimited", "label": "不限"})

        cards = [
            {
                "card_id": "topic",
                "round": 1,
                "type": "multiple",
                "title": "这次想经历一个什么样的故事？",
                "description": "选择 1—2 个主题，或完全随机。将由知乎检索与多智能体剧组为你实时编织开局。",
                "required": True,
                "allow_skip": False,
                "allow_custom_input": False,
                "max_select": 2,
                "options": topic_options,
            },
            {
                "card_id": "duration",
                "round": 2,
                "type": "single",
                "title": "这次想玩多长时间？",
                "required": True,
                "allow_skip": False,
                "allow_custom_input": False,
                "max_select": 1,
                "recommended_default": "standard",
                "options": [
                    {"id": "quick", "label": "快速体验 · 3—4 分钟 · 2—3 次关键决策"},
                    {"id": "standard", "label": "沉浸体验 · 10—15 分钟 · 4—5 次关键决策（默认推荐）"},
                    {"id": "deep", "label": "深度体验 · 20—30 分钟 · 6—8 次关键决策"},
                ],
            },
            {
                "card_id": "genre",
                "round": 3,
                "type": "multiple",
                "title": "你想体验哪种故事类型？",
                "description": "选择 1 个主要类型，可再选 1 个次要类型；也可以选择不限。",
                "required": True,
                "allow_skip": False,
                "allow_custom_input": False,
                "max_select": 2,
                "options": genre_options,
            },
            {
                "card_id": "restrictions",
                "round": 4,
                "type": "multiple",
                "title": "故事限定人物？事件？",
                "description": "默认不限；可以整题跳过。所有选项均为预设标签。",
                "required": False,
                "allow_skip": True,
                "allow_custom_input": False,
                "sections": [
                    {
                        "id": "gender",
                        "title": "主角性别偏好",
                        "selection": "single",
                        "options": [
                            {"id": "male", "label": "男性"},
                            {"id": "female", "label": "女性"},
                            {"id": "no_preference", "label": "不限"},
                        ],
                    },
                    {
                        "id": "include_character_tags",
                        "title": "希望出现的人物 / 关系",
                        "selection": "multiple",
                        "options": [{"id": c, "label": labels.get(c, c)} for c in tags.get("characters", [])],
                    },
                    {
                        "id": "exclude_character_tags",
                        "title": "不希望出现的人物 / 关系",
                        "selection": "multiple",
                        "options": [{"id": c, "label": labels.get(c, c)} for c in tags.get("characters", [])],
                    },
                    {
                        "id": "include_event_tags",
                        "title": "希望出现的事件",
                        "selection": "multiple",
                        "options": [{"id": e, "label": labels.get(e, e)} for e in tags.get("events", [])],
                    },
                    {
                        "id": "exclude_event_tags",
                        "title": "不希望出现的事件",
                        "selection": "multiple",
                        "options": [{"id": e, "label": labels.get(e, e)} for e in tags.get("events", [])],
                    },
                ],
            },
        ]
        return {
            "schema_version": "story-weaver.ask-cards.v1",
            "mode": "api",
            "demo_only": False,
            "playable_opening_available": True,
            "notice": None,
            "cards": cards,
            "skill_execution": self._skill_exec("cards"),
        }

    @staticmethod
    def _answers_to_v1_intent(answers: dict[str, Any]) -> dict[str, Any]:
        # 兼容 React 前端 IntentAnswers 结构与 Skill 卡片结构
        if {"topicTags", "durationTier"}.issubset(answers) or "random" in answers:
            is_random = bool(answers.get("random"))
            topic_tags = [] if is_random else [str(x) for x in (answers.get("topicTags") or []) if x]
            tier = str(answers.get("durationTier") or "standard")
            if answers.get("unlimitedGenre"):
                genre_tags = []
            else:
                genre_tags = [
                    str(v)
                    for v in (answers.get("primaryGenre"), answers.get("secondaryGenre"))
                    if v
                ]
            skipped = bool(answers.get("q4Skipped"))
            gender = "no_preference" if skipped else str(answers.get("genderPreference") or "no_preference")
            req_char = [] if skipped else list(answers.get("requiredCharacterTags") or [])
            exc_char = [] if skipped else list(answers.get("excludedCharacterTags") or [])
            req_evt = [] if skipped else list(answers.get("requiredEventTags") or [])
            exc_evt = [] if skipped else list(answers.get("excludedEventTags") or [])
            entry_mode = "random" if is_random else "guided"
        elif {"topic", "duration", "genre"}.issubset(answers):
            t_ids = list((answers.get("topic") or {}).get("selected_option_ids") or [])
            d_ids = list((answers.get("duration") or {}).get("selected_option_ids") or ["standard"])
            g_ids = list((answers.get("genre") or {}).get("selected_option_ids") or [])
            restr = answers.get("restrictions") or {}
            is_random = t_ids == ["random"]
            entry_mode = "random" if is_random else "guided"
            topic_tags = [] if is_random else t_ids
            tier = str(d_ids[0] if d_ids else "standard")
            genre_tags = [] if "unlimited" in g_ids else g_ids
            gender = str(restr.get("gender") or "no_preference")
            req_char = list(restr.get("include_character_tags") or [])
            exc_char = list(restr.get("exclude_character_tags") or [])
            req_evt = list(restr.get("include_event_tags") or [])
            exc_evt = list(restr.get("exclude_event_tags") or [])
        else:
            raise BridgeError(422, "INTENT_INVALID", "无法识别的引导问答格式。")

        return StoryWeaverBridgeService.validate_v1_intent(
            {
                "schema_version": "story-weaver.intent.v1",
                "entry_mode": entry_mode,
                "topic_tags": topic_tags,
                "genre_tags": genre_tags,
                "duration_tier": tier,
                "target_minutes": list(DURATION_MAP.get(tier, DURATION_MAP["standard"])["target_minutes"]),
                "target_decisions": list(DURATION_MAP.get(tier, DURATION_MAP["standard"])["target_decisions"]),
                "protagonist_gender_preference": gender,
                "required_character_tags": req_char,
                "excluded_character_tags": exc_char,
                "required_event_tags": req_evt,
                "excluded_event_tags": exc_evt,
            }
        )

    @staticmethod
    def validate_v1_intent(intent: dict[str, Any]) -> dict[str, Any]:
        entry_mode = str(intent.get("entry_mode") or "guided")
        if entry_mode not in ("guided", "random"):
            raise BridgeError(422, "INTENT_INVALID", "entry_mode 只能是 guided 或 random。")

        topics = [str(x) for x in (intent.get("topic_tags") or []) if x]
        if entry_mode == "guided" and not (1 <= len(topics) <= 2):
            raise BridgeError(422, "INTENT_INVALID", "guided 模式必须选择 1—2 个主题。")
        if entry_mode == "random":
            topics = []

        genres = [str(x) for x in (intent.get("genre_tags") or []) if x and x != "unlimited"]
        if len(genres) > 2:
            raise BridgeError(422, "INTENT_INVALID", "genre_tags 最多只能选择 2 个类型。")

        tier = str(intent.get("duration_tier") or "standard")
        if tier not in DURATION_MAP:
            raise BridgeError(422, "INTENT_INVALID", "duration_tier 只能是 quick / standard / deep。")

        gender = str(intent.get("protagonist_gender_preference") or "no_preference")
        if gender not in ("male", "female", "no_preference"):
            raise BridgeError(422, "INTENT_INVALID", "protagonist_gender_preference 非法。")

        req_char = [str(x) for x in (intent.get("required_character_tags") or []) if x]
        exc_char = [str(x) for x in (intent.get("excluded_character_tags") or []) if x]
        req_evt = [str(x) for x in (intent.get("required_event_tags") or []) if x]
        exc_evt = [str(x) for x in (intent.get("excluded_event_tags") or []) if x]

        if set(req_char) & set(exc_char):
            raise BridgeError(422, "INTENT_INVALID", "同一人物标签不能同时设为希望出现和不希望出现。")
        if set(req_evt) & set(exc_evt):
            raise BridgeError(422, "INTENT_INVALID", "同一事件标签不能同时设为希望出现和不希望出现。")

        dur = DURATION_MAP[tier]
        return {
            "schema_version": "story-weaver.intent.v1",
            "entry_mode": entry_mode,
            "topic_tags": topics,
            "genre_tags": genres,
            "duration_tier": tier,
            "target_minutes": list(dur["target_minutes"]),
            "target_decisions": list(dur["target_decisions"]),
            "protagonist_gender_preference": gender,
            "required_character_tags": req_char,
            "excluded_character_tags": exc_char,
            "required_event_tags": req_evt,
            "excluded_event_tags": exc_evt,
        }

    @staticmethod
    def _v1_to_engine_intent(
        v1: dict[str, Any],
        *,
        user_preamble: str | None = None,
        user_notes: list[str] | None = None,
    ) -> tuple[StoryIntent, int]:
        labels = _load_taxonomy().get("labels", {})
        topics = v1.get("topic_tags") or []
        genres = v1.get("genre_tags") or []
        topic_names = [labels.get(t, t) for t in topics]
        genre_names = [labels.get(g, g) for g in genres]

        keywords: list[str] = []
        for t in topics:
            keywords.extend(_TOPIC_KEYWORD_HINTS.get(t, [labels.get(t, t)]))
        for g in genres:
            if g in ("horror", "supernatural", "mystery"):
                keywords.append(labels.get(g, g))
        for e in v1.get("required_event_tags") or []:
            keywords.append(labels.get(e, e))
        # 去重保留顺序
        dedup_kw: list[str] = []
        for kw in keywords:
            if kw and kw not in dedup_kw:
                dedup_kw.append(kw)
        if not dedup_kw:
            dedup_kw = ["裸辞", "人生选择"]

        sit_parts = []
        if topic_names:
            sit_parts.append("、".join(topic_names))
        else:
            sit_parts.append("站在人生关键十字路口的未知抉择")
        if v1.get("required_character_tags"):
            chars = "、".join(labels.get(c, c) for c in v1["required_character_tags"])
            sit_parts.append(f"涉及{chars}")
        if v1.get("required_event_tags"):
            evts = "、".join(labels.get(e, e) for e in v1["required_event_tags"])
            sit_parts.append(f"经历{evts}")
        clean_preamble = (user_preamble or "").strip()
        if clean_preamble:
            sit_parts.append(f"背景补充：{clean_preamble[:80]}")
        clean_notes = [n.strip() for n in (user_notes or []) if n and n.strip()]
        if clean_notes:
            sit_parts.append(f"偏好补充：{'；'.join(clean_notes[-2:])[:80]}")
        situation = "，".join(sit_parts)

        tone = "、".join(genre_names) if genre_names else "冷静写实"
        if clean_notes:
            tone = f"{tone}（{clean_notes[-1][:24]}）"
        gender = v1.get("protagonist_gender_preference", "no_preference")
        if gender == "male":
            persona_hint = "男性，正面对当下现实抉择的普通人"
        elif gender == "female":
            persona_hint = "女性，正面对当下现实抉择的普通人"
        else:
            persona_hint = f"正处在「{situation}」当中的亲历者"
        if clean_preamble:
            persona_hint = f"{persona_hint}；补充背景：{clean_preamble[:60]}"

        target_minutes = v1.get("target_minutes") or DURATION_MAP.get(
            str(v1.get("duration_tier") or "standard"), DURATION_MAP["standard"]
        )["target_minutes"]
        budget = BudgetPlan.from_duration(str(target_minutes[0]))
        # 口径对齐：10 分钟档 -> 10 回合；快速体验 -> 3 回合；深度体验 -> 20 回合
        total_stages = max(3, min(20, int(budget.target_nodes)))

        eng_intent = StoryIntent(
            entry_mode="random" if v1.get("entry_mode") == "random" else "guided",
            situation=situation,
            tone=tone,
            takeaway=f"围绕「{'、'.join(topic_names) or '人生选择'}」做出取舍并承担连锁后果",
            extra_keywords=dedup_kw[:5],
            persona_hint=persona_hint,
        )
        return eng_intent, total_stages

    @staticmethod
    def _resolve_bridge_genre(
        v1: dict[str, Any],
        engine_intent: StoryIntent,
        user_notes: list[str] | None = None,
    ) -> str:
        """从 AskUser 风格笔记、v1 genre_tags 与引擎 tone/situation 精准映射 8 套题材 ID。"""
        for note in reversed(user_notes or []):
            txt = str(note).strip()
            if not txt:
                continue
            resolved = resolve_genre_id(explicit=txt, tone=txt)
            if resolved != "realistic" or txt in ("现实克制", "冷静写实", "现实", "写实"):
                return resolved

        for gtag in v1.get("genre_tags") or []:
            resolved = resolve_genre_id(explicit=str(gtag))
            if resolved != "realistic" or str(gtag) in ("realistic_choice", "growth", "dark_humor"):
                return resolved

        core_intent = CoreIntent.from_legacy_intent(
            {
                **v1,
                "tone": engine_intent.tone,
                "situation": engine_intent.situation,
                "takeaway": engine_intent.takeaway,
                "extra_keywords": list(engine_intent.extra_keywords),
            }
        )
        return select_genre(core_intent).genre_id

    def validate_answers_response(self, answers: dict[str, Any]) -> dict[str, Any]:
        v1 = self._answers_to_v1_intent(answers)
        exec_meta = self._skill_exec("intent")
        return {
            "valid": True,
            "intent": v1,
            "playable_opening_available": True,
            "validation_scope": "live_multi_agent",
            "notice": None,
            "skill_executions": [exec_meta],
            "skill_execution": exec_meta,
        }

    async def search_materials(self, intent_payload: dict[str, Any], count: int = 10) -> dict[str, Any]:
        if not 1 <= count <= 10:
            raise BridgeError(422, "INVALID_SEARCH_COUNT", "知乎候选检索数量必须为 1—10。")
        v1 = self.validate_v1_intent(intent_payload)
        eng_intent, total_stages = self._v1_to_engine_intent(v1)
        retrieval = await self.orch.retriever.retrieve(
            RetrievalContext(
                run_id="preview",
                stage_index=0,
                total_stages=total_stages,
                intent=eng_intent,
                retrieval_reason="story_weaver_materials_preview",
            )
        )
        candidates = [
            {
                "source_id": f"zhihu:{p.content_id}",
                "source_type": "zhihu",
                "content_id": p.content_id,
                "content_type": p.content_type,
                "title": p.title,
                "author_name": p.author_name,
                "url": p.url,
                "search_summary": p.content_text[:220],
                "story_score": p.story_signal.story_score,
                "retrieval_source": p.retrieval_source,
            }
            for p in retrieval.posts[:count]
        ]
        breakdown = {
            "total": len(retrieval.posts),
            "live_count": retrieval.live_count,
            "live_cli_count": retrieval.live_cli_count,
            "live_api_count": retrieval.live_api_count,
            "local_corpus_count": retrieval.local_corpus_count,
            "fallback_synthetic_count": retrieval.fallback_synthetic_count,
            "summary": retrieval.breakdown_summary(),
        }
        exec_meta = self._skill_exec("search")
        return {
            "search_id": f"search-{uuid4().hex[:12]}",
            "queries": retrieval.plan.queries,
            "count_per_query": count,
            "candidate_count": len(candidates),
            "candidates": candidates,
            "retrieval_breakdown": breakdown,
            "notice": f"检索完成（{retrieval.breakdown_summary()}）。",
            "skill_executions": [exec_meta],
            "skill_execution": exec_meta,
        }

    async def create_run(
        self, intent_payload: dict[str, Any], *, user_preamble: str | None = None
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        v1 = self.validate_v1_intent(intent_payload)
        clean_preamble = (user_preamble or "").strip() or None
        eng_intent, total_stages = self._v1_to_engine_intent(v1, user_preamble=clean_preamble)
        entity: StoryRunEntity = await self.orch.repo.create_run(
            StoryRunCreate(
                user_id=None,
                anon_token=None,
                entry_mode=eng_intent.entry_mode,
                title="未命名岔路口",
                status="intent_ready",
                total_stages=total_stages,
                intent=eng_intent,
            )
        )
        state = BridgeRunState(
            run_id=entity.run_id,
            v1_intent=v1,
            engine_intent=eng_intent,
            total_stages=total_stages,
            user_preamble=clean_preamble,
        )
        self.runs[entity.run_id] = state
        if self.orch.llm.is_live:
            state.prewarm_ask_task = asyncio.create_task(self._prewarm_pre_opening_ask(state))
        return state.to_story_run_dict(), [self._skill_exec("intent")]

    def _must_run(self, run_id: str) -> BridgeRunState:
        state = self.runs.get(run_id)
        if not state:
            raise BridgeError(404, "RUN_NOT_FOUND", "故事存档不存在。")
        return state

    async def update_intent(
        self,
        run_id: str,
        intent_payload: dict[str, Any],
        *,
        user_preamble: str | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        state = self._must_run(run_id)
        v1 = self.validate_v1_intent(intent_payload)
        if user_preamble is not None:
            state.user_preamble = user_preamble.strip() or None
        eng_intent, total_stages = self._v1_to_engine_intent(
            v1, user_preamble=state.user_preamble, user_notes=state.user_notes
        )
        state.v1_intent = v1
        state.engine_intent = eng_intent
        state.total_stages = total_stages
        state.status = "intent"
        state.prepared_openings.clear()
        state.opening_candidates = []
        state.preview_opening_id = None
        state.selected_opening_id = None
        state.branch_tree = None
        state.current_node_id = None
        state.active_playthrough_id = None
        state.node_lookahead_map.clear()
        state.cached_blackboard = None
        state.cached_search_plan = None
        state.cached_pre_opening_ask = None
        if state.prewarm_ask_task and not state.prewarm_ask_task.done():
            state.prewarm_ask_task.cancel()
        if state.bg_slice_task and not state.bg_slice_task.done():
            state.bg_slice_task.cancel()
        state.touch()
        if self.orch.llm.is_live:
            state.prewarm_ask_task = asyncio.create_task(self._prewarm_pre_opening_ask(state))
        return state.to_story_run_dict(), [self._skill_exec("intent")]

    def _build_deterministic_pre_opening_ask(self, state: BridgeRunState) -> AskUserRequestSchema:
        labels = _load_taxonomy().get("labels", {})
        topic_names = [labels.get(t, t) for t in (state.v1_intent.get("topic_tags") or [])]
        topic_str = "、".join(topic_names) if topic_names else "这段未知人生"
        preamble_hint = f"（已记住你补充的「{state.user_preamble[:24]}」）" if state.user_preamble else ""
        has_constraints = bool(
            state.v1_intent.get("required_character_tags")
            or state.v1_intent.get("excluded_character_tags")
            or state.v1_intent.get("required_event_tags")
            or state.v1_intent.get("excluded_event_tags")
            or state.v1_intent.get("protagonist_gender_preference", "no_preference") != "no_preference"
        )
        return AskUserRequestSchema(
            requestId=f"pregen-{state.run_id}",
            questions=[
                AskUserQuestionItem(
                    question=f"围绕「{topic_str}」{preamble_hint}生成开场前，想给故事定什么基调？",
                    header="故事基调",
                    options=[
                        AskUserOption(label="贴合原事件", description=f"按「{topic_str}」真实素材原貌推进，不刻意美化"),
                        AskUserOption(label="强化成长线", description="优先呈现尝试、碰撞、调整与自我重建"),
                        AskUserOption(label="突出逆风翻盘", description="优先呈现压低谷后的关键转折与破局时刻"),
                    ],
                ),
                AskUserQuestionItem(
                    question="人物与事件限定要如何处理？",
                    header="限定处理",
                    options=[
                        AskUserOption(
                            label="严格保留限定",
                            description="按当前人物与事件限定检索和筛选路线" if has_constraints else "当前未设硬限定，按主题自由匹配真实经历",
                        ),
                        AskUserOption(label="返回调整意图", description="先回去修改主题、时长、人物或事件限定"),
                    ],
                ),
            ],
        )

    async def _prewarm_pre_opening_ask(self, state: BridgeRunState) -> None:
        if state.cached_pre_opening_ask is not None:
            return
        if not self.orch.llm.strict_required:
            return
        self.orch.llm.ensure_live()
        labels = _load_taxonomy().get("labels", {})
        topic_names = [labels.get(t, t) for t in (state.v1_intent.get("topic_tags") or [])]
        genre_names = [labels.get(g, g) for g in (state.v1_intent.get("genre_tags") or [])]
        prompt = (
            f"主题：{'、'.join(topic_names) or '随机'}｜类型：{'、'.join(genre_names) or '不限'}\n"
            f"用户补充背景：{state.user_preamble or '无'}\n"
            "请围绕以上主题为开场前 AskUser 卡片润色 1 条问题与 3 个简短基调选项描述，返回 JSON：\n"
            '{"question":"...","options":[{"label":"贴合原事件","description":"..."},{"label":"强化成长线","description":"..."},{"label":"突出逆风翻盘","description":"..."}]}'
        )
        data = await self.orch.llm.chat_json(
            "你是《人生岔路口》向导助手，用简短口语中文生成开场前确认卡片。",
            prompt,
            temperature=0.4,
            max_tokens=400,
        )
        if not isinstance(data, dict) or not data.get("question") or not isinstance(data.get("options"), list):
            raise LLMCallError("开局前 AskUser 卡片未从 LLM 获取合法 JSON")
        base = self._build_deterministic_pre_opening_ask(state)
        opts = [
            AskUserOption(
                label=str(o.get("label") or "")[:16],
                description=str(o.get("description") or "")[:48],
            )
            for o in data["options"]
            if isinstance(o, dict) and o.get("label")
        ][:3]
        if len(opts) < 2:
            raise LLMCallError("开局前 AskUser 卡片 LLM 选项不足 2 个")
        base.questions[0] = AskUserQuestionItem(
            question=str(data["question"])[:60],
            header="故事基调",
            options=opts,
        )
        state.cached_pre_opening_ask = base.model_dump()

    def _build_pre_choice_ask(
        self, state: BridgeRunState, node_id: str, choice_id: str
    ) -> AskUserRequestSchema:
        tree = state.branch_tree
        if not tree or node_id not in tree.get("nodes", {}):
            raise BridgeError(404, "NODE_NOT_FOUND", "当前节点不存在。")
        sw_node = tree["nodes"][node_id]
        matched = next((c for c in sw_node.get("choices", []) if c["id"] == choice_id), None)
        if not matched:
            raise BridgeError(422, "CHOICE_REJECTED_BY_SKILL", f"选项 {choice_id} 不存在。")

        label = str(matched.get("label") or "这一步")
        hint = str(matched.get("hint") or "").strip()
        tension = "steady"
        sess = self.orch.get_runtime_session(state.run_id)
        if sess is not None and sess.tree_manager.current_root.node_id == node_id:
            child = sess.tree_manager.find_child_by_choice_id(choice_id)
            if child is not None:
                tension = child.tension_type

        if tension == "bold":
            opt1 = AskUserOption(label="果断推进、不留余地", description=hint or "直接把这步筹码押上去，承担对应后果")
            opt2 = AskUserOption(label="先试探底线再落地", description="动作迈出去，但留一步观察对方反应")
        elif tension == "twist":
            opt1 = AskUserOption(label="顺势换道、放手一试", description=hint or "跳出原路径去碰新机会，接受意外转折")
            opt2 = AskUserOption(label="先留条后路再试水", description="不完全切断旧路径，先小步试探新线索")
        else:
            opt1 = AskUserOption(label="稳妥落子、按部就班", description=hint or "守住眼前基本盘，把风险控制到最低")
            opt2 = AskUserOption(label="边走边看、暗中留余地", description="表面保持克制，同时留意下一个破局窗口")

        return AskUserRequestSchema(
            requestId=f"choice-{state.run_id}-{node_id}-{choice_id}",
            questions=[
                AskUserQuestionItem(
                    question=f"你选择了「{label}」，准备以什么姿态迈出这一步？",
                    header="抉择姿态",
                    options=[
                        opt1,
                        opt2,
                        AskUserOption(label="再想想", description="回到当前选项，重新考虑"),
                    ],
                )
            ],
        )

    async def get_ask_user_questions(
        self,
        run_id: str,
        *,
        phase: str,
        node_id: str | None = None,
        choice_id: str | None = None,
    ) -> dict[str, Any]:
        state = self._must_run(run_id)
        if phase == "pre_opening":
            if state.cached_pre_opening_ask is None and state.prewarm_ask_task is not None and not state.prewarm_ask_task.done():
                await asyncio.gather(state.prewarm_ask_task, return_exceptions=True)
            if state.cached_pre_opening_ask is not None:
                req = state.cached_pre_opening_ask
                source = "backend_llm_cached"
            elif self.orch.llm.strict_required:
                await self._prewarm_pre_opening_ask(state)
                if state.cached_pre_opening_ask is None:
                    raise LLMCallError("开局前 AskUser 卡片 LLM 生成失败")
                req = state.cached_pre_opening_ask
                source = "backend_llm"
            else:
                req = self._build_deterministic_pre_opening_ask(state).model_dump()
                source = "backend_contextual"
            return {"request": req, "phase": phase, "source": source, "skill_execution": self._skill_exec("ask-user")}

        if phase == "pre_choice":
            if not node_id or not choice_id:
                raise BridgeError(422, "INVALID_ASK_CONTEXT", "pre_choice 阶段必须提供 node_id 与 choice_id。")
            if self.orch.llm.strict_required:
                self.orch.llm.ensure_live()
                sess = self.orch.get_runtime_session(state.run_id)
                child = (
                    sess.tree_manager.find_child_by_choice_id(choice_id)
                    if sess is not None and sess.tree_manager.current_root.node_id == node_id
                    else None
                )
                if child is not None and child.pregenerated_ask_request is not None:
                    req = child.pregenerated_ask_request
                    source = "backend_llm_cached"
                else:
                    base = self._build_pre_choice_ask(state, node_id, choice_id)
                    label = base.questions[0].question
                    snap_summary = sess.tree_manager.current_root.snapshot.summary_so_far[-320:] if sess else ""
                    data = await self.orch.llm.chat_json(
                        "你是《人生岔路口》的刘看山向导，在玩家确认选项前生成 1 条简洁口语化的反问卡片 JSON："
                        '{"question":"...","options":[{"label":"4~12字姿态","description":"10~24字代价或倾向"},{"label":"4~12字姿态","description":"10~24字代价或倾向"}]}',
                        f"前情：{snap_summary}\n待确认选项：{label}\n请给出 2 个有取舍张力的行动姿态选项（不要写“再想想”）。",
                        temperature=0.45,
                        max_tokens=400,
                    )
                    if not isinstance(data, dict) or not data.get("question") or not isinstance(data.get("options"), list):
                        raise LLMCallError("抉择前 AskUser 卡片未能从 LLM 获取合法 JSON")
                    opts = [
                        AskUserOption(
                            label=str(o.get("label") or "")[:16],
                            description=str(o.get("description") or "")[:40],
                        )
                        for o in data["options"]
                        if isinstance(o, dict) and o.get("label")
                    ][:2]
                    if len(opts) < 2:
                        raise LLMCallError("抉择前 AskUser 卡片 LLM 选项不足 2 个")
                    opts.append(AskUserOption(label="再想想", description="回到当前选项，重新考虑"))
                    base.questions[0] = AskUserQuestionItem(
                        question=str(data["question"])[:70],
                        header="抉择姿态",
                        options=opts,
                    )
                    req = base.model_dump()
                    if child is not None:
                        child.pregenerated_ask_request = req
                    source = "backend_llm"
            else:
                req = self._build_pre_choice_ask(state, node_id, choice_id).model_dump()
                source = "backend_contextual"
            return {"request": req, "phase": phase, "source": source, "skill_execution": self._skill_exec("ask-user")}

        raise BridgeError(422, "INVALID_ASK_PHASE", f"不支持的 AskUser 阶段: {phase}")

    def _apply_pre_choice_ask_response(
        self,
        state: BridgeRunState,
        ask_payload: AskUserResponsePayload,
        *,
        node_id: str,
        choice_id: str,
    ) -> None:
        state.ask_history.append(
            {
                "phase": "pre_choice",
                "node_id": node_id,
                "choice_id": choice_id,
                "requestId": ask_payload.requestId,
                "answers": dict(ask_payload.answers),
                "response": ask_payload.response,
                "dismissed": ask_payload.dismissed,
                "recorded_at": _utc_iso(),
            }
        )
        if ask_payload.dismissed:
            return
        notes: list[str] = []
        for val in ask_payload.answers.values():
            items = val if isinstance(val, list) else [val]
            for item in items:
                txt = str(item).strip()
                if txt and txt not in ("再想想", "确认走这条路"):
                    notes.append(txt)
        if ask_payload.response and ask_payload.response.strip():
            notes.append(ask_payload.response.strip())
        if not notes:
            return
        joined = "；".join(notes)[:120]
        state.user_notes.append(joined)
        sess = self.orch.get_runtime_session(state.run_id)
        if sess is not None:
            sess.blackboard.user_ask_notes.append(joined)
            sess.blackboard.current_snapshot.summary_so_far = (
                sess.blackboard.current_snapshot.summary_so_far + f"\n玩家心态/补充：{joined}"
            ).strip()[-1200:]
            sess.tree_manager.current_root.snapshot.summary_so_far = (
                sess.tree_manager.current_root.snapshot.summary_so_far + f"\n玩家心态/补充：{joined}"
            ).strip()[-1200:]

    async def submit_ask_user_answer(
        self,
        run_id: str,
        *,
        phase: str,
        ask_payload: AskUserResponsePayload,
        node_id: str | None = None,
        choice_id: str | None = None,
    ) -> dict[str, Any]:
        state = self._must_run(run_id)
        if phase == "pre_choice":
            self._apply_pre_choice_ask_response(
                state, ask_payload, node_id=node_id or "", choice_id=choice_id or ""
            )
            state.touch()
            return {"run": state.to_story_run_dict(), "accepted": True, "skill_execution": self._skill_exec("ask-user")}

        if phase != "pre_opening":
            raise BridgeError(422, "INVALID_ASK_PHASE", f"不支持的 AskUser 阶段: {phase}")

        state.ask_history.append(
            {
                "phase": "pre_opening",
                "requestId": ask_payload.requestId,
                "answers": dict(ask_payload.answers),
                "response": ask_payload.response,
                "dismissed": ask_payload.dismissed,
                "recorded_at": _utc_iso(),
            }
        )
        if not ask_payload.dismissed:
            new_notes: list[str] = []
            genres = list(state.v1_intent.get("genre_tags") or [])
            _TONE_TO_GENRE_TAG = {
                "强化成长线": "growth",
                "突出逆风翻盘": "comeback",
                "温情治愈": "healing",
                "言情心动": "healing",
                "悬疑反转": "mystery",
                "惊悚恐怖": "horror",
                "虐心纠结": "tragedy",
                "现实克制": "realistic_choice",
            }
            for val in ask_payload.answers.values():
                items = val if isinstance(val, list) else [val]
                for item in items:
                    txt = str(item).strip()
                    if not txt or txt in ("严格保留限定", "返回调整意图", "贴合原事件"):
                        continue
                    mapped_tag = _TONE_TO_GENRE_TAG.get(txt)
                    if mapped_tag:
                        if mapped_tag not in genres and len(genres) < 2:
                            genres.append(mapped_tag)
                        # 保留细分题材原始措辞（如“言情心动”区分于通用 healing），供 8 题材引擎精准匹配
                        if txt not in new_notes:
                            new_notes.append(txt)
                    else:
                        new_notes.append(txt)
            if ask_payload.response and ask_payload.response.strip():
                new_notes.append(ask_payload.response.strip())

            changed = genres != list(state.v1_intent.get("genre_tags") or []) or bool(new_notes)
            if changed:
                state.v1_intent["genre_tags"] = genres
                state.user_notes.extend(n[:80] for n in new_notes)
                state.engine_intent, state.total_stages = self._v1_to_engine_intent(
                    state.v1_intent,
                    user_preamble=state.user_preamble,
                    user_notes=state.user_notes,
                )
                state.cached_blackboard = None
                state.prepared_openings.clear()
        state.touch()
        return {"run": state.to_story_run_dict(), "accepted": True, "skill_execution": self._skill_exec("ask-user")}

    @staticmethod
    def _post_to_source_ref(post: ZhihuPostRef | None, excerpt: str = "") -> dict[str, Any]:
        if post is None:
            return {
                "source_id": f"agent:{uuid4().hex[:8]}",
                "source_type": "zhihu",
                "content_id": None,
                "title": "基于前情推演的自主分叉",
                "author_name": "剧情推演延伸",
                "url": "",
                "excerpt": excerpt[:220],
                "test_only": False,
            }
        return {
            "source_id": f"zhihu:{post.content_id}",
            "source_type": "zhihu",
            "content_id": post.content_id,
            "title": post.title,
            "author_name": post.author_name,
            "url": post.url,
            "excerpt": excerpt[:220] or post.content_text[:220],
            "test_only": False,
        }

    async def search_openings(
        self, intent_payload: dict[str, Any], run_id: str | None = None
    ) -> dict[str, Any]:
        v1 = self.validate_v1_intent(intent_payload)
        eng_intent, total_stages = self._v1_to_engine_intent(v1)

        state = self.runs.get(run_id) if run_id else None
        if state and state.cached_blackboard is not None and state.prepared_openings:
            cands = [p.to_candidate_dict() for p in state.prepared_openings.values()]
            exec_meta = self._skill_exec("build-tree")
            return {
                "candidates": cands,
                "playable_opening_available": bool(cands),
                "notice": None,
                "skill_executions": [exec_meta],
                "skill_execution": exec_meta,
            }

        retrieval = await self.orch.retriever.retrieve(
            RetrievalContext(
                run_id=run_id or f"open-{uuid4().hex[:8]}",
                stage_index=0,
                total_stages=total_stages,
                intent=eng_intent,
                retrieval_reason="opening_search",
            )
        )
        initial_posts = retrieval.posts[:5]
        remaining_posts = retrieval.posts[5:]
        heads, bodies = await self.orch.slicer_agent.slice_posts_batch(initial_posts)
        pool = SlicePoolManager(head_slices=heads, body_slices=bodies)
        blackboard = StoryBlackboard(
            run_id=run_id or f"open-{uuid4().hex[:8]}",
            intent=eng_intent,
            slice_pool=pool,
        )
        blackboard.register_posts(retrieval.posts)
        self.orch._record_retrieval_log(blackboard, 0, "opening_search", retrieval)

        if state is not None and remaining_posts:
            async def _slice_remaining_in_bg() -> None:
                try:
                    ex_heads, ex_bodies = await self.orch.slicer_agent.slice_posts_batch(remaining_posts)
                except Exception:
                    return
                sess = self.orch.get_runtime_session(state.run_id)
                if sess is not None:
                    async with sess.tree_manager.pool_lock:
                        blackboard.slice_pool.add_slices(ex_heads, ex_bodies)
                else:
                    blackboard.slice_pool.add_slices(ex_heads, ex_bodies)

            if state.bg_slice_task and not state.bg_slice_task.done():
                state.bg_slice_task.cancel()
            state.bg_slice_task = asyncio.create_task(_slice_remaining_in_bg())

        num_candidates = min(3, max(1, len(heads)))
        prepared: dict[str, PreparedOpening] = {}
        fixed_protagonist = self.orch.opening_agent._derive_protagonist(eng_intent)
        hooks = self.orch.opening_agent.tool_fetch_best_hooks(pool, eng_intent, top_k=5)

        generated = await asyncio.gather(
            *(
                self.orch.opening_agent.generate_opening(
                    intent=eng_intent,
                    slice_pool=pool,
                    existing_protagonist=fixed_protagonist,
                    regenerate_index=idx,
                )
                for idx in range(num_candidates)
            )
        )

        for idx, (protagonist, snapshot, title, opening_text, greeting) in enumerate(generated):
            hook = hooks[idx % len(hooks)] if hooks else None
            hook_post = (
                blackboard.raw_posts_map.get(hook.source_post_id)
                if hook and hook.source_post_id in blackboard.raw_posts_map
                else (retrieval.posts[idx % len(retrieval.posts)] if retrieval.posts else None)
            )
            opening_id = f"open_{idx + 1}_{uuid4().hex[:6]}"
            root_node_id = f"node_root_{idx + 1}_{uuid4().hex[:6]}"
            prepared[opening_id] = PreparedOpening(
                opening_id=opening_id,
                title=title,
                subtitle=eng_intent.situation[:48],
                root_node_id=root_node_id,
                opening_text=opening_text,
                kan_shan_greeting=greeting,
                protagonist=protagonist,
                snapshot=snapshot,
                topic_tags=list(v1.get("topic_tags") or []),
                genre_tags=list(v1.get("genre_tags") or []),
                source_ref=self._post_to_source_ref(hook_post, opening_text),
            )

        if state is not None:
            state.cached_blackboard = blackboard
            state.cached_search_plan = retrieval.plan
            state.prepared_openings = prepared

        cands = [p.to_candidate_dict() for p in prepared.values()]
        exec_meta = self._skill_exec("build-tree")
        breakdown = {
            "total": len(retrieval.posts),
            "live_count": retrieval.live_count,
            "live_cli_count": retrieval.live_cli_count,
            "live_api_count": retrieval.live_api_count,
            "local_corpus_count": retrieval.local_corpus_count,
            "fallback_synthetic_count": retrieval.fallback_synthetic_count,
            "summary": retrieval.breakdown_summary(),
        }
        return {
            "candidates": cands,
            "playable_opening_available": bool(cands),
            "retrieval_breakdown": breakdown,
            "notice": (
                f"开局检索完成（{retrieval.breakdown_summary()}）"
                if cands
                else "未能生成有效开场候选，请调整意图后重试。"
            ),
            "skill_executions": [exec_meta],
            "skill_execution": exec_meta,
        }

    def set_opening_candidates(
        self, run_id: str, candidates: list[dict[str, Any]]
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        state = self._must_run(run_id)
        if not candidates:
            raise BridgeError(409, "OPENING_CANDIDATE_NOT_APPROVED", "开场候选列表不能为空。")
        state.opening_candidates = copy.deepcopy(candidates)
        state.preview_opening_id = str(candidates[0].get("opening_id") or "")
        state.status = "opening"
        state.touch()
        return state.to_story_run_dict(), self._skill_exec("opening-action")

    def set_preview_opening(self, run_id: str, opening_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        state = self._must_run(run_id)
        cand_ids = {str(c.get("opening_id")) for c in state.opening_candidates}
        if opening_id not in cand_ids:
            raise BridgeError(422, "OPENING_NOT_IN_CANDIDATES", "该开场不在当前候选列表中。")
        state.preview_opening_id = opening_id
        state.touch()
        return state.to_story_run_dict(), self._skill_exec("opening-action")

    def _to_sw_choices(
        self, children: list[LookaheadNode], duration_tier: str, existing_edges: dict[str, str] | None = None
    ) -> list[dict[str, Any]]:
        edge_map = existing_edges or {}
        out: list[dict[str, Any]] = []
        for child in children:
            target = edge_map.get(child.choice_id, "")
            by_tier = {"quick": "", "standard": "", "deep": ""}
            if target:
                by_tier[duration_tier if duration_tier in by_tier else "standard"] = target
            out.append(
                {
                    "id": child.choice_id,
                    "label": child.choice_label,
                    "hint": child.choice_hint,
                    "next_node_ids": [target] if target else [],
                    "next_node_ids_by_tier": by_tier,
                }
            )
        return out

    def _make_sw_node(
        self,
        *,
        node_id: str,
        parent_node_id: str | None,
        event_summary: str,
        narrative_text: str,
        kan_shan_comment: str,
        decision_prompt: str | None,
        choices: list[dict[str, Any]],
        source_ref: dict[str, Any],
        v1_intent: dict[str, Any],
        pages: list[str] | None = None,
        genre: str = "",
        status: str = "ready",
        ending_id: str | None = None,
    ) -> dict[str, Any]:
        resolved_pages = [p.strip() for p in (pages or []) if p and p.strip()]
        if not resolved_pages:
            resolved_pages = resolve_pages_for_text(narrative_text, (5, 6), (150, 220))
        return {
            "node_id": node_id,
            "parent_node_id": parent_node_id,
            "parent_node_ids": [parent_node_id] if parent_node_id else [],
            "fragment_id": f"frag_{node_id}",
            "event_summary": event_summary,
            "narrative_text": narrative_text,
            "pages": resolved_pages,
            "genre": genre,
            "decision_prompt": decision_prompt,
            "kan_shan_comment": kan_shan_comment,
            "choices": choices,
            "source_ref": copy.deepcopy(source_ref),
            "source_id": source_ref.get("source_id"),
            "source_fact_ids": [],
            "evidence_anchor": None,
            "source_facts": [],
            "protagonist_facts": [],
            "state_before": {},
            "state_delta": {},
            "state_after": {},
            "consistency": {"status": "VALID_TRANSITION", "compatible": True, "blocking": False},
            "adaptation": {"author_identity_transferred": False},
            "requires": [],
            "forbids": [],
            "topic_tags": list(v1_intent.get("topic_tags") or []),
            "genre_tags": list(v1_intent.get("genre_tags") or []),
            "character_tags": list(v1_intent.get("required_character_tags") or []),
            "event_tags": list(v1_intent.get("required_event_tags") or []),
            "gender_dependency": v1_intent.get("protagonist_gender_preference", "no_preference") != "no_preference",
            "required_gender": (
                None
                if v1_intent.get("protagonist_gender_preference") == "no_preference"
                else v1_intent.get("protagonist_gender_preference")
            ),
            "status": status,
            "ending_id": ending_id,
            "test_only": False,
        }

    async def confirm_opening(
        self, run_id: str, opening_id: str
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        state = self._must_run(run_id)
        prep = state.prepared_openings.get(opening_id)
        if prep is None:
            raise BridgeError(409, "OPENING_NOT_IN_CANDIDATES", "该开场不属于本次服务端筛选结果。")

        blackboard = state.cached_blackboard
        if blackboard is None:
            raise BridgeError(409, "OPENING_BUILD_REJECTED", "开局上下文尚未初始化。")

        genre_id = self._resolve_bridge_genre(state.v1_intent, state.engine_intent, state.user_notes)
        prep.snapshot.genre = genre_id
        prep.snapshot.tone = state.engine_intent.tone
        prep.snapshot.takeaway = state.engine_intent.takeaway
        prep.snapshot.total_stages = state.total_stages
        prep.snapshot.pages_per_node = (5, 6)

        blackboard.protagonist = prep.protagonist
        blackboard.title = prep.title
        blackboard.opening_text = prep.opening_text
        blackboard.kan_shan_greeting = prep.kan_shan_greeting
        blackboard.current_snapshot = prep.snapshot

        root_node = LookaheadNode(
            node_id=prep.root_node_id,
            parent_id=None,
            depth_from_root=0,
            choice_id="root",
            choice_label="开局起点",
            snapshot=prep.snapshot,
            status=NodeRolloutStatus.READY,
        )
        tree_manager = LookaheadTreeManager(root=root_node)

        # 并发：1) 仅同步锁定 Depth=1 选项骨架，将 Depth=1 正文预生成与 Depth=2 骨架推到后台；
        #       2) 并行生成第 1 步实景冲突开场正文（5~6 页），确认开局后立刻进入故事页
        _, (stage1_text, stage1_comment) = await asyncio.gather(
            self.orch.speculative_runner.expand_to_depth(
                root_node,
                blackboard,
                tree_manager,
                max_depth=self.orch.settings.lookahead_depth,
                max_steps=state.total_stages,
                background_depth2=True,
                background_narratives=True,
            ),
            self.orch.narrator_agent.compose_opening_stage_bridge(
                protagonist=prep.protagonist,
                intent=state.engine_intent,
                opening_text=prep.opening_text,
                slice_pool=blackboard.slice_pool,
            ),
        )

        self.orch._sessions[run_id] = RunRuntimeSession(
            blackboard=blackboard,
            tree_manager=tree_manager,
            search_plan=state.cached_search_plan or SearchPlan(stage_goal=state.engine_intent.situation, queries=[]),
            last_recycle_info=[],
        )

        stage1_pages = resolve_pages_for_text(stage1_text, (5, 6), (150, 220))
        raw_opening_pages = [prep.opening_text.strip(), *stage1_pages]
        opening_pages = _split_pages(
            "\n---PAGE---\n".join(p for p in raw_opening_pages if p),
            (5, 6),
            (150, 220),
        )
        opening_narrative = "\n\n".join(opening_pages)
        await self.orch.speculative_runner.verify_and_repair_lookahead_children(
            root_node, blackboard, opening_narrative
        )

        duration_tier = str(state.v1_intent.get("duration_tier") or "standard")
        playthrough_id = f"pt_{uuid4().hex[:8]}"
        sw_choices = self._to_sw_choices(root_node.children, duration_tier)
        sw_root = self._make_sw_node(
            node_id=root_node.node_id,
            parent_node_id=None,
            event_summary=prep.title,
            narrative_text=opening_narrative,
            kan_shan_comment=stage1_comment,
            decision_prompt="站在第一道岔路口，你打算怎么迈出这一步？",
            choices=sw_choices,
            source_ref=prep.source_ref,
            v1_intent=state.v1_intent,
            pages=opening_pages,
            genre=genre_id,
            status="ready",
        )
        state.node_lookahead_map[root_node.node_id] = root_node
        state.branch_tree = {
            "schema_version": "story-weaver.branch-tree.v1",
            "root_node_id": root_node.node_id,
            "current_node_id": root_node.node_id,
            "nodes": {root_node.node_id: sw_root},
            "edges": [],
            "playthroughs": [
                {
                    "playthrough_id": playthrough_id,
                    "path": [root_node.node_id],
                    "choices": {},
                    "status": "active",
                    "started_at": _utc_iso(),
                    "completed_at": None,
                }
            ],
            "active_playthrough_id": playthrough_id,
            "target_decisions": [state.total_stages, state.total_stages],
            "target_minutes": list(state.v1_intent.get("target_minutes") or [10, 15]),
            "duration_tier": duration_tier,
            "mode": "production",
        }
        state.selected_opening_id = opening_id
        state.preview_opening_id = opening_id
        state.current_node_id = root_node.node_id
        state.active_playthrough_id = playthrough_id
        state.title = prep.title
        state.status = "running"
        state.touch()

        return state.to_story_run_dict(), [
            self._skill_exec("cards"),
            self._skill_exec("opening-action"),
            self._skill_exec("build-tree"),
        ]

    def get_node(self, run_id: str, node_id: str) -> dict[str, Any]:
        state = self._must_run(run_id)
        tree = state.branch_tree
        if not tree or node_id not in tree.get("nodes", {}):
            raise BridgeError(404, "NODE_NOT_FOUND", "当前故事中不存在该节点。")
        return copy.deepcopy(tree["nodes"][node_id])

    def get_branch_tree(self, run_id: str) -> dict[str, Any]:
        state = self._must_run(run_id)
        if not state.branch_tree:
            raise BridgeError(409, "BRANCH_TREE_NOT_READY", "故事尚未确认开场，当前没有分支树。")
        return copy.deepcopy(state.branch_tree)

    async def choose_node(
        self,
        run_id: str,
        node_id: str,
        choice_id: str,
        *,
        ask_response: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        state = self._must_run(run_id)
        tree = state.branch_tree
        if not tree:
            raise BridgeError(409, "BRANCH_TREE_NOT_READY", "故事尚未确认开场。")
        if tree.get("current_node_id") != node_id:
            raise BridgeError(409, "STALE_CURRENT_NODE", "该节点已不是当前周目的活动节点，请恢复最新存档。")

        sw_curr = tree["nodes"].get(node_id)
        if not sw_curr:
            raise BridgeError(404, "NODE_NOT_FOUND", "当前节点不存在。")
        matched_choice = next((c for c in sw_curr.get("choices", []) if c["id"] == choice_id), None)
        if not matched_choice:
            raise BridgeError(422, "CHOICE_REJECTED_BY_SKILL", f"选项 {choice_id} 不存在。")

        playthrough = next(
            pt for pt in tree["playthroughs"] if pt["playthrough_id"] == tree["active_playthrough_id"]
        )
        playthrough["choices"][node_id] = choice_id

        # 若该分支在之前的周目已经探索过，直接跳转复用已有节点，保留完整分支树
        existing_targets = matched_choice.get("next_node_ids") or []
        if existing_targets and existing_targets[0] in tree["nodes"]:
            next_id = existing_targets[0]
            next_sw_node = tree["nodes"][next_id]
            playthrough["path"].append(next_id)
            tree["current_node_id"] = next_id
            state.current_node_id = next_id
            if next_sw_node["status"] == "ending":
                playthrough["status"] = "completed"
                playthrough["completed_at"] = _utc_iso()
                state.status = "completed"
            state.touch()
            return copy.deepcopy(next_sw_node), self._skill_exec("choose")

        # 否则由 Multi-Agent 叙事引擎实时推演下一步
        sess = self.orch.get_runtime_session(run_id)
        if sess is None:
            raise BridgeError(409, "BRANCH_TREE_NOT_READY", "运行时会话不存在。")

        step_index = len(playthrough["path"])
        prune_res = await self.orch.pruner_gc.select_branch_and_prune(
            tree_manager=sess.tree_manager,
            blackboard=sess.blackboard,
            choice_id=choice_id,
            custom_text=None,
            step_index=step_index,
            max_steps=state.total_stages,
        )
        state.node_lookahead_map[prune_res.selected_node.node_id] = prune_res.selected_node

        if ask_response is not None:
            ask_payload = AskUserResponsePayload.model_validate(ask_response)
            self._apply_pre_choice_ask_response(
                state, ask_payload, node_id=node_id, choice_id=choice_id
            )

        # 确定本步真实来源卡（只有知乎原帖才挂原帖链接；Agent 知识分叉诚实标明延伸推演）
        cap = prune_res.committed_slice
        post_ref = (
            sess.blackboard.raw_posts_map.get(cap.source_post_id)
            if cap and cap.source_kind == "zhihu" and cap.source_post_id in sess.blackboard.raw_posts_map
            else None
        )
        source_ref = self._post_to_source_ref(post_ref, prune_res.narrative_text)

        is_ending = prune_res.should_end or step_index >= state.total_stages
        duration_tier = str(tree.get("duration_tier") or "standard")
        next_node_id = prune_res.selected_node.node_id
        genre_id = (
            sess.blackboard.current_snapshot.genre
            if sess.blackboard.current_snapshot and sess.blackboard.current_snapshot.genre
            else self._resolve_bridge_genre(state.v1_intent, state.engine_intent, state.user_notes)
        )
        step_pages = resolve_pages_for_text(prune_res.narrative_text, (5, 6), (150, 220))

        if is_ending:
            assert sess.blackboard.protagonist is not None
            ending_intent = sess.blackboard.intent.model_copy(
                update={"tone": f"{get_pack(genre_id).label} {sess.blackboard.intent.tone}".strip()}
            )
            ending_text, kan_shan_closing = await self.orch.narrator_agent.generate_ending(
                protagonist=sess.blackboard.protagonist,
                intent=ending_intent,
                episodic_log=sess.blackboard.episodic_log,
                termination_reason=prune_res.ending_reason,
            )
            ending_pages = resolve_pages_for_text(ending_text, (5, 6), (150, 220))
            combined_pages = _split_pages(
                "\n---PAGE---\n".join([*step_pages, *ending_pages]),
                (5, 8),
                (150, 220),
            )
            sw_next = self._make_sw_node(
                node_id=next_node_id,
                parent_node_id=node_id,
                event_summary="因果收束 · 这一程的回望",
                narrative_text="\n\n".join(combined_pages),
                kan_shan_comment=kan_shan_closing,
                decision_prompt=None,
                choices=[],
                source_ref=source_ref,
                v1_intent=state.v1_intent,
                pages=combined_pages,
                genre=genre_id,
                status="ending",
                ending_id=f"end_{next_node_id}",
            )
            playthrough["status"] = "completed"
            playthrough["completed_at"] = _utc_iso()
            state.status = "completed"
        else:
            await self.orch.speculative_runner.expand_to_depth(
                sess.tree_manager.current_root,
                sess.blackboard,
                sess.tree_manager,
                max_depth=self.orch.settings.lookahead_depth,
                max_steps=state.total_stages,
                background_depth2=True,
                background_narratives=True,
            )
            await self.orch.speculative_runner.verify_and_repair_lookahead_children(
                sess.tree_manager.current_root,
                sess.blackboard,
                prune_res.narrative_text,
            )
            next_choices = self._to_sw_choices(sess.tree_manager.current_root.children, duration_tier)
            sw_next = self._make_sw_node(
                node_id=next_node_id,
                parent_node_id=node_id,
                event_summary=matched_choice["label"][:28],
                narrative_text=prune_res.narrative_text,
                kan_shan_comment=prune_res.kan_shan_comment,
                decision_prompt="事情走到了这一步，接下来你准备怎么选？",
                choices=next_choices,
                source_ref=source_ref,
                v1_intent=state.v1_intent,
                pages=step_pages,
                genre=genre_id,
                status="ready",
            )

        tree["nodes"][next_node_id] = sw_next
        tree["edges"].append(
            {
                "from_node_id": node_id,
                "choice_id": choice_id,
                "to_node_id": next_node_id,
                "duration_tier": duration_tier,
            }
        )
        matched_choice["next_node_ids"] = [next_node_id]
        matched_choice["next_node_ids_by_tier"] = {
            "quick": next_node_id if duration_tier == "quick" else "",
            "standard": next_node_id if duration_tier == "standard" else "",
            "deep": next_node_id if duration_tier == "deep" else "",
        }
        playthrough["path"].append(next_node_id)
        tree["current_node_id"] = next_node_id
        state.current_node_id = next_node_id
        state.touch()

        return copy.deepcopy(sw_next), self._skill_exec("choose")

    async def start_replay(self, run_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        """开启新周目：回到根节点重选另一条路线，同时保留已探索节点。"""
        state = self._must_run(run_id)
        tree = state.branch_tree
        if not tree:
            raise BridgeError(409, "BRANCH_TREE_NOT_READY", "当前没有可重玩的分支树。")

        for pt in tree["playthroughs"]:
            if pt["status"] == "active":
                pt["status"] = "archived"

        root_id = tree["root_node_id"]
        new_pt_id = f"pt_{uuid4().hex[:8]}"
        new_pt = {
            "playthrough_id": new_pt_id,
            "path": [root_id],
            "choices": {},
            "status": "active",
            "started_at": _utc_iso(),
            "completed_at": None,
        }
        tree["playthroughs"].append(new_pt)
        tree["active_playthrough_id"] = new_pt_id
        tree["current_node_id"] = root_id
        state.active_playthrough_id = new_pt_id
        state.current_node_id = root_id
        state.status = "running"
        state.touch()

        # 把底层引擎树根也重置回开局根并重建前瞻展开，保证选未探索分支时顺畅推进
        sess = self.orch.get_runtime_session(run_id)
        root_lookahead = state.node_lookahead_map.get(root_id)
        if sess is not None and root_lookahead is not None:
            # 释放已提交/暂占切片后重新为新周目恢复初始可用切片池（保留 raw_posts_map）
            for cap in sess.blackboard.slice_pool.body_slices:
                if cap.source_kind == "zhihu":
                    from app.engine.schemas.slice_capsule import SliceState

                    cap.state = SliceState.AVAILABLE
                    cap.reserved_by_node_id = None
                    cap.committed_at_step = None
            sess.blackboard.episodic_log.clear()
            sess.blackboard.current_snapshot = root_lookahead.snapshot
            root_lookahead.children = []
            root_lookahead.status = NodeRolloutStatus.READY
            root_lookahead.is_ending_node = False
            sess.tree_manager = LookaheadTreeManager(root=root_lookahead)
            await self.orch.speculative_runner.expand_to_depth(
                root_lookahead,
                sess.blackboard,
                sess.tree_manager,
                max_depth=self.orch.settings.lookahead_depth,
                max_steps=state.total_stages,
                background_depth2=True,
                background_narratives=True,
            )
            # 对齐新重开根节点的选项
            duration_tier = str(tree.get("duration_tier") or "standard")
            existing_edges = {
                e["choice_id"]: e["to_node_id"]
                for e in tree["edges"]
                if e["from_node_id"] == root_id
            }
            tree["nodes"][root_id]["choices"] = self._to_sw_choices(
                root_lookahead.children, duration_tier, existing_edges
            )

        return copy.deepcopy(new_pt), self._skill_exec("replay")

    def resume_run(self, run_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        state = self._must_run(run_id)
        tree = state.branch_tree
        if not tree:
            raise BridgeError(409, "BRANCH_TREE_NOT_READY", "当前没有可恢复的分支树。")
        pt = next(
            (x for x in tree["playthroughs"] if x["playthrough_id"] == tree["active_playthrough_id"]),
            None,
        )
        curr_id = tree["current_node_id"]
        resume_state = {
            "playthrough_id": pt["playthrough_id"] if pt else None,
            "status": pt["status"] if pt else state.status,
            "active_path": list(pt["path"]) if pt else [],
            "current_node_id": curr_id,
            "current_node": copy.deepcopy(tree["nodes"].get(curr_id)),
            "saved_choices": copy.deepcopy(pt["choices"]) if pt else {},
            "can_continue": bool(pt and pt["status"] == "active"),
        }
        return state.to_story_run_dict(), {
            "resume_state": resume_state,
            "skill_execution": self._skill_exec("resume"),
        }

    def get_report(self, run_id: str, playthrough_id: str) -> dict[str, Any]:
        state = self._must_run(run_id)
        tree = state.branch_tree
        if not tree:
            raise BridgeError(409, "BRANCH_TREE_NOT_READY", "当前没有结局或来源报告。")
        pt = next((x for x in tree["playthroughs"] if x["playthrough_id"] == playthrough_id), None)
        if not pt:
            raise BridgeError(404, "RUN_NOT_FOUND", f"找不到周目：{playthrough_id}")

        path = list(pt.get("path", []))
        path_nodes = [tree["nodes"][nid] for nid in path if nid in tree["nodes"]]
        decisions = []
        for node in path_nodes[:-1]:
            cid = pt.get("choices", {}).get(node["node_id"])
            ch = next((c for c in node.get("choices", []) if c["id"] == cid), None)
            if ch:
                decisions.append(
                    {
                        "node_id": node["node_id"],
                        "event_summary": node.get("event_summary", ""),
                        "choice_id": cid,
                        "choice_label": ch.get("label", ""),
                    }
                )
        ending_node = next((n for n in reversed(path_nodes) if n.get("status") == "ending"), None)

        # 只汇总真实存在 URL/content_id 的知乎原帖溯源，绝不把 Agent 知识分叉伪造成知乎链接
        sources: list[dict[str, Any]] = []
        seen_sids: set[str] = set()
        for node in path_nodes:
            ref = node.get("source_ref") or {}
            sid = ref.get("source_id")
            if sid and ref.get("content_id") and sid not in seen_sids:
                seen_sids.add(sid)
                sources.append(copy.deepcopy(ref))

        return {
            "playthrough_id": playthrough_id,
            "path": path,
            "decisions": decisions,
            "ending_node": copy.deepcopy(ending_node),
            "sources": sources,
            "summary": f"本周目经过 {len(path)} 个节点，完成 {len(decisions)} 次关键选择。",
            "skill_execution": self._skill_exec("playthrough-report"),
        }
