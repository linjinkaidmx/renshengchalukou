"""引导对话 Skill（蓝图 PRD v2.0 FR-1~FR-4）。

职责：以真实 LLM 会话与用户聊三句必填（story_wish / tone / time_budget），
增量维护蓝图 §6.4 的三表契约（user_facts / derived / locks / causality_ledger），
按需通过 ask_user 工具发问（卡片由 Skill 决定时机与内容），收尾前复述请用户确认。

设计要点：
- 只问三项必填，不追问身份 / 身世 / 性格；性别等锚定项由 AI 写开头前定死。
- 三表是入口与下游的唯一契约；下游通过 Intent.from_blueprint_tables 消费。
- Skill 是规则 + 提示词，LLM 负责自然语言理解；无 LLM 时有确定性兜底。
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any

from app.core.llm_gateway import LLMGateway

SCHEMA_VERSION = "story-weaver.intent.v2"

# 蓝图 §6.1 必问三项，顺序即追问顺序
REQUIRED_FIELDS = ("story_wish", "tone", "time_budget")

# 蓝图 §6.3 永不变项（系统铁律）
IMMUTABLE_LOCKS: dict[str, Any] = {
    "narrative_person": "second_person",
    "factual_source": "real_zhihu_only",
    "material_gate": True,
    "user_avoid": [],
}

# 用户雷区关键词 → avoid 记录
_AVOID_MARKERS = ("不要", "不想", "别", "绝不", "拒绝", "反感", "最怕", "避雷")
_TIME_MIN_RE = re.compile(r"(\d{1,2})\s*(?:分钟|min)")
_TONE_WORDS = (
    "温暖", "压抑", "克制", "痛快", "怅然", "治愈", "爽", "温柔", "冷峻",
    "真实", "留白", "燃", "轻松", "沉", "荒诞", "黑色幽默", "细腻", "平静",
)


def empty_tables() -> dict[str, Any]:
    """蓝图 §6.4 的空三表结构。"""
    return {
        "schema_version": SCHEMA_VERSION,
        "user_facts": {
            "story_wish": "",
            "tone": "",
            "time_budget": {"tier": "", "minutes": None, "decisions": None},
            "vibe": "",
            "avoid": [],
            "mentioned": {},
        },
        "derived": {
            "genre": "",
            "story_engine": "",
            "element_blacklist": [],
            "retrieval_queries": [],
            "tone_directives": "",
            "branch_budget": None,
        },
        "locks": {
            "immutable": copy.deepcopy(IMMUTABLE_LOCKS),
            "anchored": {
                "gender": "",
                "genre": "",
                "era_place": "",
                "protagonist_snapshot": {},
                "opening_fact": "",
            },
            "evolvable": ["age", "identity", "class", "background", "relationships", "circumstance"],
        },
        "causality_ledger": [],
    }


def _clean(value: Any, limit: int = 500) -> str:
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", " ", value).strip()[:limit]


def _meaningful_wish(value: Any) -> bool:
    """复用 skill 的判定口径：入口指令 / 寒暄 / 无信息回答不算故事愿望。"""
    text = _clean(value)
    if not text:
        return False
    if any(marker in text for marker in ("开始游戏", "开始体验", "开始吧", "请先了解", "第一个问题")):
        return False
    if text in {"你好", "您好", "在吗", "嗨", "哈喽", "hi", "hello", "hey"}:
        return False
    return len(re.sub(r"[\W_]+", "", text)) >= 2


def _parse_time_budget(text: str) -> dict[str, Any]:
    """口语 → time_budget：1 分钟 ≈ 1 个抉择回合（蓝图 §6.4 的 minutes/decisions）。"""
    match = _TIME_MIN_RE.search(text.lower())
    minutes: int | None = None
    if match:
        minutes = max(3, min(30, int(match.group(1))))
    elif any(w in text for w in ("短篇", "五分钟", "快节奏")):
        minutes = 5
    elif any(w in text for w in ("长篇", "二十分钟", "半小时")):
        minutes = 20 if "二十" in text or "20" in text else 30
    elif "十分钟" in text or "10分钟" in text or "十分钟" in text:
        minutes = 10
    if minutes is None:
        return {"tier": "", "minutes": None, "decisions": None}
    tier = "short" if minutes <= 6 else ("long" if minutes >= 18 else "medium")
    return {"tier": tier, "minutes": minutes, "decisions": max(3, min(20, round(minutes)))}


def _extract_avoid(text: str) -> list[str]:
    found: list[str] = []
    for marker in _AVOID_MARKERS:
        idx = text.find(marker)
        if idx < 0:
            continue
        chunk = text[idx + len(marker):].strip("，。！？,.;；:： ")
        if chunk:
            found.append(_clean(chunk, 80))
    return found[:5]


def apply_user_text(tables: dict[str, Any], text: str) -> None:
    """把用户一句话归并进表一（只写用户真实提供的字段）。"""
    raw = _clean(text, 1200)
    if not raw:
        return
    user = tables["user_facts"]

    if not user["story_wish"] and _meaningful_wish(raw):
        # 只有还没主题时才整句记为愿望；后续回合不覆盖
        user["story_wish"] = raw

    if not user["tone"]:
        hit = next((w for w in _TONE_WORDS if w in raw), "")
        if hit:
            user["tone"] = _clean(raw, 240)

    budget = user["time_budget"]
    if not budget.get("minutes"):
        parsed = _parse_time_budget(raw)
        if parsed.get("minutes"):
            user["time_budget"] = parsed

    avoid = user["avoid"]
    for item in _extract_avoid(raw):
        if item not in avoid:
            avoid.append(item)
    tables["locks"]["immutable"]["user_avoid"] = list(avoid)


def missing_fields(tables: dict[str, Any]) -> list[str]:
    user = tables["user_facts"]
    missing: list[str] = []
    if not _meaningful_wish(user.get("story_wish")):
        missing.append("story_wish")
    if not _clean(user.get("tone")):
        missing.append("tone")
    if not (user.get("time_budget") or {}).get("minutes"):
        missing.append("time_budget")
    return missing


def derive_tables(tables: dict[str, Any]) -> None:
    """从表一推导表二 + 定死表三锚定项（用户不填，AI 推导）。"""
    user = tables["user_facts"]
    derived = tables["derived"]
    derived["genre"] = derived.get("genre") or "realistic"
    derived["story_engine"] = derived.get("story_engine") or (
        f"主角面对「{_clean(user.get('story_wish'), 80) or '一个人生岔口'}」，"
        "需要在真实代价之间做出选择"
    )
    derived["element_blacklist"] = list(dict.fromkeys([
        *derived.get("element_blacklist", []),
        *(user.get("avoid") or []),
    ]))[:8]
    derived["tone_directives"] = derived.get("tone_directives") or (
        f"基调：{_clean(user.get('tone'), 120) or '克制、真实'}；第二人称叙述，不煽情不编造。"
    )
    budget = user.get("time_budget") or {}
    derived["branch_budget"] = derived.get("branch_budget") or budget.get("decisions") or 8
    if not derived.get("retrieval_queries"):
        wish = _clean(user.get("story_wish"), 80)
        tokens = re.findall(r"[\u4e00-\u9fa5A-Za-z0-9]{2,6}", wish)
        stop = {"我想", "体验", "一个", "关于", "故事", "希望", "那种", "这段", "经历"}
        picked = [t for t in tokens if t not in stop][:4]
        derived["retrieval_queries"] = [wish] + picked[:3] if wish else picked[:3]

    # 表三锚定：性别不向用户收集，由 AI 写开头前定死；此处只记录题材与快照来源
    anchors = tables["locks"]["anchored"]
    anchors["genre"] = derived["genre"]
    if not anchors["protagonist_snapshot"] and user.get("mentioned"):
        anchors["protagonist_snapshot"] = dict(user["mentioned"])


# 三个必填项的 ask_user 卡片（header / question / options）；由 Skill 决定何时调用
ASK_CARDS: dict[str, dict[str, Any]] = {
    "story_wish": {
        "header": "故事方向",
        "question": "你想经历一个什么样的故事？直接说一句就好。",
        "options": [
            {"label": "职场转型与裸辞", "description": "辞职、空窗期、转行试错与职场博弈"},
            {"label": "感情与亲密关系", "description": "暗恋、暧昧拉扯、异地或分手复合"},
            {"label": "家庭与亲情和解", "description": "代际沟通、返乡或留在大城市的拉扯"},
            {"label": "创业与副业开店", "description": "合伙、现金流压力与市场试探"},
        ],
    },
    "tone": {
        "header": "故事基调",
        "question": "想要什么感觉？这决定整套写作基调。",
        "options": [
            {"label": "克制、真实、留一点怅然", "description": "白描日常，情绪留在字缝里"},
            {"label": "温暖治愈，慢慢来", "description": "温和、释然、有人情味"},
            {"label": "爽一点，要有翻盘", "description": "逆袭、打脸、痛快收尾"},
            {"label": "带点危险的张力", "description": "悬疑、压抑、细思极恐"},
        ],
    },
    "time_budget": {
        "header": "体验时长",
        "question": "想体验多长时间？每回合 5~6 页，约 1 分钟 1 个抉择回合。",
        "options": [
            {"label": "5 分钟", "description": "约 5 个抉择回合，快节奏"},
            {"label": "10 分钟", "description": "约 10 个回合，完整起承转合"},
            {"label": "15 分钟", "description": "约 15 个回合，多轮伏笔铺陈"},
            {"label": "20 分钟", "description": "约 20 个回合，长跨度命运线"},
        ],
    },
}

_FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "story_wish": ("故事方向", "主题", "处境", "想经历", "subject", "theme"),
    "tone": ("故事基调", "基调", "感受", "感觉", "tone"),
    "time_budget": ("体验时长", "时长", "多长", "time", "duration"),
}


def normalize_answer(field: str, value: Any) -> str:
    """把卡片选项 label / 自由输入归一成写表文本。"""
    if isinstance(value, list):
        value = value[0] if value else ""
    text = _clean(value, 1200)
    if not text:
        return ""
    if field == "time_budget":
        return text
    if field == "tone":
        return text
    return text


async def chat_turn(
    llm: LLMGateway,
    messages: list[dict[str, str]],
    tables: dict[str, Any] | None = None,
    *,
    confirmed: bool = False,
) -> dict[str, Any]:
    """Skill 的一次执行：理解本轮话 → 写表 → 判断缺项 → 决定 ask_user → 复述确认。

    返回契约：
    {
      "reply": str, "ready": bool, "need_confirm": bool,
      "missing_fields": [...], "ask_user": {...} | None,
      "tables": {...}, "schema_version": str
    }
    """
    state = copy.deepcopy(tables) if isinstance(tables, dict) and tables else empty_tables()
    if state.get("schema_version") != SCHEMA_VERSION:
        state = empty_tables()
    user_texts = [
        _clean(m.get("content"))
        for m in (messages or [])
        if m.get("role") == "user" and _clean(m.get("content"))
    ]

    # 1) LLM 理解：把本轮用户话抽成三项字段（仅抽取，不决定问什么）
    llm_patch: dict[str, Any] = {}
    if llm.is_live and user_texts:
        latest = user_texts[-1]
        system = (
            "你是《人生岔路口》引导 Skill 的字段抽取器。只做信息抽取，不决定提问。"
            "严格输出 JSON，键只能是 story_wish / tone / time_budget / avoid，"
            "没有明确证据的键留空字符串或空数组。不要把'开始游戏'类指令写进 story_wish。"
        )
        payload = {
            "已知三表": {
                "story_wish": state["user_facts"].get("story_wish"),
                "tone": state["user_facts"].get("tone"),
                "time_budget": state["user_facts"].get("time_budget"),
            },
            "用户本轮": latest,
        }
        try:
            out = await llm.chat_json(system, json.dumps(payload, ensure_ascii=False), max_tokens=500)
            if isinstance(out, dict):
                llm_patch = out
        except Exception:  # noqa: BLE001 - 抽取失败走确定性兜底
            llm_patch = {}

    # 2) 写表：LLM 抽取结果与确定性规则合并（规则优先，避免模型幻觉覆盖用户原话）
    for text in user_texts:
        apply_user_text(state, text)
    if isinstance(llm_patch, dict):
        uf = state["user_facts"]
        if not uf.get("story_wish") and _meaningful_wish(llm_patch.get("story_wish")):
            uf["story_wish"] = _clean(llm_patch["story_wish"], 1200)
        if not uf.get("tone") and _clean(llm_patch.get("tone")):
            uf["tone"] = _clean(llm_patch["tone"], 240)
        if not (uf.get("time_budget") or {}).get("minutes"):
            parsed = _parse_time_budget(json.dumps(llm_patch.get("time_budget"), ensure_ascii=False))
            if parsed.get("minutes"):
                uf["time_budget"] = parsed
        for item in llm_patch.get("avoid") or []:
            text = _clean(item, 80)
            if text and text not in uf["avoid"]:
                uf["avoid"].append(text)
        state["locks"]["immutable"]["user_avoid"] = list(uf["avoid"])

    # 3) 缺项判定 → 决定 ask_user 卡片（Skill 决定时机与内容）
    missing = missing_fields(state)
    ask_user: dict[str, Any] | None = None
    if missing:
        card = ASK_CARDS[missing[0]]
        ask_user = copy.deepcopy(card)
        ask_user["requestId"] = f"guide-{missing[0]}"
    else:
        derive_tables(state)

    # 4) 收尾：复述请用户确认；确认后才 ready
    user = state["user_facts"]
    wish = _clean(user.get("story_wish"), 80) or "（未写明主题）"
    tone = _clean(user.get("tone"), 60) or "克制、真实"
    minutes = (user.get("time_budget") or {}).get("minutes") or 10
    if missing:
        label = missing[0]
        guides = {
            "story_wish": "先定方向：你想走进一段什么样的人生？",
            "tone": "方向记下了。希望读起来是什么感觉？",
            "time_budget": "很好，最后定一下想玩多大体量。",
        }
        reply = guides[label]
    elif not confirmed:
        reply = (
            f"我记下的三件事：主题「{wish}」，基调「{tone}」，时长约 {minutes} 分钟"
            f"（约 {minutes} 个抉择回合）。确认无误的话，我就去找三篇真实开头给你挑。"
        )
    else:
        reply = "好，三件事定了。正在为你寻找真实开头…"

    return {
        "reply": reply,
        "ready": bool(not missing and confirmed),
        "need_confirm": bool(not missing and not confirmed),
        "missing_fields": missing,
        "ask_user": ask_user,
        "tables": state,
        "schema_version": SCHEMA_VERSION,
    }
