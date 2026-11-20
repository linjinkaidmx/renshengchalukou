"""多轮聊天引导收集子 Agent（GuideChatAgent）：

对照新版交互架构步骤 1（对话收集）：
用户与入口 Agent 聊天 -> 逐步收集「主题/处境」「题材基调」「世界观（现实/超现实）」「体验时长」->
形成结构化 Draft 与 Intent，一键衔接后续三开头生成流程。
"""

from __future__ import annotations

import logging
import re
from typing import Any

from app.core.genre_prompts import GENRE_PACKS, list_genres, resolve_genre_id
from app.core.models import Intent
from app.core.pipeline._base import DynamicLLMAgent

logger = logging.getLogger("app.core.pipeline.guide_chat")

_TOPIC_QUICK_OPTIONS: list[dict[str, str]] = [
    {
        "label": "职场转型与裸辞",
        "value": "想在大厂消耗与裸辞重启之间做出抉择，面对空窗期与真实账单压力",
        "description": "辞职、空窗期、转行试错与职场博弈",
    },
    {
        "label": "感情与亲密关系",
        "value": "面对一段让人反复心动又犹豫的感情关系，不知该靠近还是抽身",
        "description": "暗恋、暧昧拉扯、异地或分手复合",
    },
    {
        "label": "灵异怪谈与深夜异常",
        "value": "搬进一间老屋后，半夜总听见楼上弹珠声与无法解释的异常细节",
        "description": "老屋异响、都市怪谈与细思极恐体验",
    },
    {
        "label": "奇幻规则与生存考验",
        "value": "偶然触碰到一条隐秘的现实规则，每次改写处境都要付出真实代价",
        "description": "超现实规则试探、时间循环与代价抉择",
    },
]

_DURATION_QUICK_OPTIONS: list[dict[str, str]] = [
    {"label": "5 分钟 · 短篇（5 回合）", "value": "5分钟", "description": "快节奏体验，约 5 次核心抉择"},
    {"label": "10 分钟 · 标准（10 回合）", "value": "10分钟", "description": "完整起承转合，推荐体验时长"},
    {"label": "15 分钟 · 深入（15 回合）", "value": "15分钟", "description": "多轮伏笔铺陈与人际拉扯"},
    {"label": "20 分钟 · 长篇（20 回合）", "value": "20分钟", "description": "长跨度命运线与多重反转"},
]

_WORLD_QUICK_OPTIONS: list[dict[str, str]] = [
    {"label": "现实本格 · 贴近真实社会规则", "value": "现实本格", "description": "柴米油盐、职场人情、真实成本约束"},
    {"label": "超现实变革 · 带规则或异象设定", "value": "超现实变革", "description": "怪谈规则、科幻设定或超自然现象"},
]

_GENRE_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("romance", ("言情", "甜宠", "心动", "暧昧", "温情", "romance")),
    ("healing", ("治愈", "温暖", "释然", "慢节奏", "救赎", "healing")),
    ("angst", ("虐心", "纠结", "压抑", "be", "angst")),
    ("uplift", ("爽文", "逆袭", "打脸", "翻盘", "uplift")),
    ("suspense", ("悬疑", "推理", "侦探", "烧脑", "suspense")),
    ("horror", ("恐怖", "惊悚", "灵异", "细思极恐", "horror")),
    ("fantasy", ("奇幻", "科幻", "超现实", "魔法", "穿越", "时间循环", "规则怪谈", "fantasy")),
    ("realistic", ("现实主义", "克制写实", "冷峻写实", "真实感", "写实", "本格", "realistic")),
)

_DURATION_TEXT_RE = re.compile(r"(\d{1,2})\s*(?:分钟|min)")


def _apply_user_text_to_draft(text: str, draft: dict[str, Any]) -> None:
    """从一条用户输入中稳健抽取主题、题材、世界观与体验时长。"""
    raw = (text or "").strip()
    if not raw:
        return

    # 1. 时长抽取
    m_dur = _DURATION_TEXT_RE.search(raw.lower())
    matched_dur = False
    if m_dur:
        mins = max(3, min(30, int(m_dur.group(1))))
        draft["target_minutes"] = mins
        draft["duration_estimate"] = f"{mins}分钟"
        draft["duration_tier"] = "short" if mins <= 6 else ("long" if mins >= 18 else "medium")
        matched_dur = True
    elif any(k in raw for k in ("短篇", "五分钟", "快节奏")):
        draft["target_minutes"] = 5
        draft["duration_estimate"] = "5分钟"
        draft["duration_tier"] = "short"
        matched_dur = True
    elif any(k in raw for k in ("长篇", "二十分钟")):
        draft["target_minutes"] = 20
        draft["duration_estimate"] = "20分钟"
        draft["duration_tier"] = "long"
        matched_dur = True

    # 2. 世界观抽取
    matched_world = False
    if any(k in raw for k in ("超现实", "变革", "奇幻", "科幻", "规则", "灵异", "魔法", "穿越", "时间循环")):
        draft["world"] = "surreal"
        matched_world = True
    elif any(k in raw for k in ("现实本格", "现实世界", "写实", "真实社会", "不要超自然")):
        draft["world"] = "realistic"
        matched_world = True

    # 3. 题材基调抽取
    matched_genre = False
    for gid, kws in _GENRE_HINTS:
        if any(kw in raw.lower() for kw in kws):
            pack = GENRE_PACKS[gid]
            draft["genre"] = gid
            draft["tone"] = pack.tone_hint
            matched_genre = True
            if gid == "fantasy" and not matched_world:
                draft["world"] = "surreal"
            break

    # 4. 主题/处境识别：只要包含具体故事描述且非纯粹的时长/世界观选项，即更新 situation
    pure_meta_only = (
        len(raw) <= 12
        and (
            matched_dur
            or raw in {"现实本格", "超现实变革", "现实", "超现实"}
            or any(raw == p.label for p in GENRE_PACKS.values())
        )
    )
    if not pure_meta_only and len(raw) >= 4:
        prev_sit = str(draft.get("situation") or "").strip()
        if not prev_sit:
            draft["situation"] = raw
        elif len(raw) > len(prev_sit) or any(
            k in raw for k in ("想体验", "我想", "背景", "主角", "故事", "裸辞", "恋爱", "考研", "创业", "搬进")
        ):
            draft["situation"] = raw

    # 提取关键词
    kws = list(draft.get("extra_keywords") or [])
    for tok in re.findall(r"[\u4e00-\u9fa5A-Za-z0-9]{2,6}", raw):
        if tok in {"我想", "体验", "一个", "关于", "故事", "分钟", "现实", "超现实", "希望", "风格"}:
            continue
        if tok not in kws:
            kws.append(tok)
    draft["extra_keywords"] = kws[:8]


class GuideChatAgent(DynamicLLMAgent):
    """入口多轮聊天引导收集 Agent（同步补齐 /api/v2/guide/chat 对话式开局）。"""

    role_name = "GuideChatAgent"

    async def chat_turn(
        self,
        messages: list[dict[str, str]],
        current_draft: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        draft: dict[str, Any] = {
            "situation": "",
            "tone": "",
            "takeaway": "",
            "duration_tier": "",
            "target_minutes": None,
            "duration_estimate": "",
            "genre": "",
            "extra_keywords": [],
            "world": "",
        }
        if current_draft:
            for k, v in current_draft.items():
                if v not in (None, "", []):
                    draft[k] = v

        user_messages = [
            str(m.get("content") or "").strip()
            for m in (messages or [])
            if m.get("role") == "user" and str(m.get("content") or "").strip()
        ]
        # 按最近用户话语补全状态（若 draft 为空则重放全部历史 user 消息）
        scan_list = user_messages if not draft.get("situation") else user_messages[-1:]
        for um in scan_list:
            _apply_user_text_to_draft(um, draft)

        if not draft.get("world") and draft.get("genre"):
            draft["world"] = "surreal" if draft["genre"] == "fantasy" else "realistic"

        missing: list[str] = []
        if not str(draft.get("situation") or "").strip():
            missing.append("theme")
        if not str(draft.get("genre") or "").strip():
            missing.append("genre")
        if not str(draft.get("duration_estimate") or "").strip() and not draft.get("target_minutes"):
            missing.append("duration")

        ready = len(missing) == 0

        if self.llm.is_live and callable(getattr(self.llm, "chat_json", None)) and user_messages:
            try:
                genre_names = " / ".join(f"{g['genre_id']}({g['label']})" for g in list_genres())
                conv = "\n".join(
                    f"{m.get('role', 'user')}: {m.get('content', '')}" for m in (messages or [])[-8:]
                )
                user_prompt = (
                    f"可选题材：{genre_names}\n"
                    f"当前已提取草稿：{draft}\n"
                    f"对话记录：\n{conv}\n\n"
                    "请从用户最新对话中抽取并补充故事属性（situation 主题、genre 题材id、tone、world 现实realistic/超现实surreal、target_minutes 整数分钟），"
                    "若仍有缺项请自然追问最关键的一项，若已齐备则总结确认。\n"
                    '严格输出 JSON：{"reply":"自然中文回复","situation":"...","genre":"realistic","tone":"...",'
                    '"world":"realistic","target_minutes":10,"keywords":["词1"],"ready":false}'
                )
                llm_out = await self.llm.chat_json(
                    "你是《人生岔路口》的开局对话引导助手，负责亲切且高效地收集故事主题、题材基调、世界观与体验时长。",
                    user_prompt,
                    temperature=0.45,
                    max_tokens=500,
                )
                if isinstance(llm_out, dict):
                    if str(llm_out.get("situation") or "").strip():
                        draft["situation"] = str(llm_out["situation"]).strip()
                    if str(llm_out.get("genre") or "").strip():
                        gid = resolve_genre_id(explicit=str(llm_out["genre"]), tone=str(llm_out.get("tone") or ""))
                        draft["genre"] = gid
                        draft["tone"] = str(llm_out.get("tone") or GENRE_PACKS[gid].tone_hint)
                    if str(llm_out.get("world") or "").strip() in ("realistic", "surreal"):
                        draft["world"] = str(llm_out["world"]).strip()
                    if llm_out.get("target_minutes"):
                        mins = max(3, min(30, int(llm_out["target_minutes"])))
                        draft["target_minutes"] = mins
                        draft["duration_estimate"] = f"{mins}分钟"
                        draft["duration_tier"] = "short" if mins <= 6 else ("long" if mins >= 18 else "medium")
                    if isinstance(llm_out.get("keywords"), list) and llm_out["keywords"]:
                        draft["extra_keywords"] = [str(k) for k in llm_out["keywords"] if k][:8]
                    missing = []
                    if not str(draft.get("situation") or "").strip():
                        missing.append("theme")
                    if not str(draft.get("genre") or "").strip():
                        missing.append("genre")
                    if not str(draft.get("duration_estimate") or "").strip():
                        missing.append("duration")
                    ready = len(missing) == 0 or bool(llm_out.get("ready") and draft.get("situation"))
                    llm_reply = str(llm_out.get("reply") or "").strip()
                    if llm_reply:
                        return self._build_response(llm_reply, draft, missing, ready)
            except Exception as exc:  # noqa: BLE001
                logger.debug("GuideChatAgent LLM 对话回退确定性引导: %s", exc)

        # 确定性引导回复与快捷选项
        if not user_messages:
            reply = "你好！告诉我你想亲身走进一段怎样的人生岔路口？你可以直接打字描述处境，或先点下方一个方向开始。"
        elif missing and missing[0] == "theme":
            reply = "明白，我们先把想体验的主线处境定下来——你想经历一个什么样的故事？"
        elif missing and missing[0] == "genre":
            reply = f"好的，主题聚焦在「{str(draft['situation'])[:24]}」。你希望整篇读起来更偏哪种题材基调与世界观？"
        elif missing and missing[0] == "duration":
            pack = GENRE_PACKS.get(str(draft.get("genre") or "realistic"), GENRE_PACKS["realistic"])
            reply = f"收到！「{pack.label}」风格已记下。最后你想体验大概多长的篇幅？（约 1 分钟 1 个分支回合）"
        else:
            pack = GENRE_PACKS.get(str(draft.get("genre") or "realistic"), GENRE_PACKS["realistic"])
            world_zh = "超现实变革" if draft.get("world") == "surreal" else "现实本格"
            dur_zh = draft.get("duration_estimate") or "10分钟"
            reply = (
                f"信息已经齐备：主题「{str(draft['situation'])[:28]}」，风格为「{pack.label}」（{world_zh}），"
                f"预计体验 {dur_zh}。点击下方按钮即可立刻搜寻并生成 3 个开头供你挑选定基文！"
            )

        return self._build_response(reply, draft, missing, ready)

    @staticmethod
    def _build_response(
        reply: str,
        draft: dict[str, Any],
        missing: list[str],
        ready: bool,
    ) -> dict[str, Any]:
        quick_options: list[dict[str, str]] = []
        if not ready and missing:
            head_missing = missing[0]
            if head_missing == "theme":
                quick_options = _TOPIC_QUICK_OPTIONS
            elif head_missing == "genre":
                quick_options = [
                    {
                        "label": g["label"],
                        "value": f"想要{g['label']}的基调",
                        "description": g["description"] or g["tone_hint"],
                    }
                    for g in list_genres()
                ]
            elif head_missing == "duration":
                quick_options = _DURATION_QUICK_OPTIONS
        elif not draft.get("world"):
            quick_options = _WORLD_QUICK_OPTIONS

        # draft 仅保留已明确采集到的字段（未采集字段保留空值，避免下轮误判为已填）
        raw_draft = {
            "situation": str(draft.get("situation") or ""),
            "tone": str(draft.get("tone") or ""),
            "takeaway": str(draft.get("takeaway") or ""),
            "duration_tier": str(draft.get("duration_tier") or ""),
            "target_minutes": int(draft["target_minutes"]) if draft.get("target_minutes") else None,
            "duration_estimate": str(draft.get("duration_estimate") or ""),
            "genre": str(draft.get("genre") or ""),
            "extra_keywords": list(draft.get("extra_keywords") or []),
            "world": str(draft.get("world") or ""),
        }
        intent_seed = {
            **raw_draft,
            "tone": raw_draft["tone"] or "克制、真实",
            "duration_tier": raw_draft["duration_tier"] or "medium",
            "target_minutes": raw_draft["target_minutes"] or 10,
            "duration_estimate": raw_draft["duration_estimate"] or "10分钟",
            "genre": raw_draft["genre"] or "realistic",
            "world": raw_draft["world"] or "realistic",
        }
        intent_obj = Intent.from_legacy_intent(intent_seed)
        return {
            "reply": reply,
            "ready": ready,
            "missing_fields": missing,
            "quick_options": quick_options,
            "draft": raw_draft,
            "intent": intent_obj.model_dump(mode="json"),
        }
