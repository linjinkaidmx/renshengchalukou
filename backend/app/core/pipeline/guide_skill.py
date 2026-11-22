"""入口对话 Skill（按蓝图 §11 + 跨字段抽取方案实现）。

唯一产出：蓝图 Intent 五字段 —— world / theme / tone / duration_estimate / keywords。
不产出 user_facts / derived / locks / causality_ledger（那是 PRD 与旧实现的结构，非蓝图）。

核心机制：
  1) 每轮一次 LLM 调用，扫用户这句话里所有能落的字段（IntentPatch），不只看当前问题；
  2) 证据闸门：用户字段的 evidence 必须能在用户原话里找到，否则丢弃，防幻觉；
  3) source 追踪：user / derived 记在 reply.meta 里，不进 Intent，确认表据此标"你告诉的/我推的"；
  4) 依赖重算：theme → world / tone选项 / keywords；theme+tone → keywords；改上游清下游；
  5) 缺口驱动：能抽到、能推出来的都不再问，只问必填中仍空的第一项；
  6) 题材驱动问法：8 题材 + 按题材查表的氛围问法，自定义题材调 LLM 现场生成氛围。

ask_user 仍用 WorkBuddy AskUserQuestion 协议；自定义卡由前端追加。
无 LLM 时用确定性规则兜底，保证离线可跑。
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any

# 蓝图 §11 五字段，顺序即交付顺序
INTENT_FIELDS = ("world", "theme", "tone", "duration_estimate", "keywords")
REQUIRED_FIELDS = ("theme", "tone", "duration_estimate")
DERIVED_FIELDS = ("world", "keywords")

# ---------------- 题材与氛围表（与前端原型一致） ----------------

THEMES: list[dict[str, str]] = [
    {"label": "职场浮沉", "description": "升职、跳槽、创业、办公室政治"},
    {"label": "家庭羁绊", "description": "父母、手足、代际冲突"},
    {"label": "都市生存", "description": "租房、攒钱、大城市扎根"},
    {"label": "青春成长", "description": "考试、升学、友情、第一道岔路"},
    {"label": "婚恋现实", "description": "相亲、彩礼、柴米油盐"},
    {"label": "恋爱", "description": "相遇、心动、暗恋、复合"},
    {"label": "修仙", "description": "入门、打脸、升级、宗门大比"},
    {"label": "恐怖悬疑", "description": "怪谈、密室、连环案、反转"},
]

TONE_BY_THEME: dict[str, dict[str, Any]] = {
    "职场浮沉": {"ask": "这段职场路，你想要什么味道？", "list": ["逆袭", "憋屈", "写实", "温情", "黑色幽默", "高压", "释然", "狗血"]},
    "家庭羁绊": {"ask": "这个家，你想怎么写他们的故事？", "list": ["温情", "窒息", "和解", "遗憾", "爆笑", "平淡", "催泪", "荒诞"]},
    "都市生存": {"ask": "在这座城市，你想要什么基调？", "list": ["孤独", "小确幸", "焦虑", "烟火气", "荒诞", "逆袭", "治愈", "现实"]},
    "青春成长": {"ask": "这段青春，你想要什么滋味？", "list": ["热血", "遗憾", "甜蜜", "迷茫", "搞笑", "残酷", "逆袭", "怅然"]},
    "婚恋现实": {"ask": "这段关系，你想要什么走向？", "list": ["甜蜜", "一地鸡毛", "遗憾", "搞笑", "压抑", "相守", "反转", "释然"]},
    "恋爱": {"ask": "这段感情，你想要什么味道？", "list": ["平淡", "甜蜜", "爱而不得", "虐心", "欢喜冤家", "暗恋", "破镜重圆", "遗憾收场"]},
    "修仙": {"ask": "这一路，你想怎么爽？", "list": ["爽文打脸", "热血升级", "苟道求生", "师徒情", "宗门争斗", "轻松搞笑", "黑暗流", "无敌流"]},
    "恐怖悬疑": {"ask": "你想要的惊吓是哪一种？", "list": ["细思极恐", "惊悚刺激", "解谜烧脑", "规则怪谈", "心理压迫", "血腥", "反转再反转", "克苏鲁"]},
}
TONE_FALLBACK: dict[str, Any] = {
    "ask": "你想要什么味道？",
    "list": ["热血", "虐心", "治愈", "荒诞", "压抑", "反转", "平淡", "爽快"],
}

# 超现实信号（含口语化表达，避免"倒回填报志愿那天"被误判为现实）
_SURREAL_MARKERS = (
    "穿越", "重生", "系统", "异世界", "修仙", "修真", "魔法", "科幻", "未来", "赛博",
    "超能力", "梦境", "轮回", "平行世界", "架空", "末世", "末日", "机甲", "妖", "鬼",
    "怪谈", "克苏鲁", "超现实", "穿越到", "穿到", "回到过去", "倒回", "重来一次",
    "重新高考", "重回", "梦里", "异能", "僵尸", "吸血鬼", "无限流", "副本",
)

_TIME_RE = re.compile(r"(\d{1,2})\s*(?:分钟|分|min)", re.I)
_CN_NUM = {"十": 10, "十五": 15, "二十": 20, "三十": 30, "五": 5, "半": 30, "一": 1}
_STOP_WORDS = {
    "我想", "体验", "一个", "关于", "故事", "希望", "那种", "这段", "经历", "想要",
    "有一", "什么样", "大概", "就是", "普通", "人生", "选择", "什么", "可以", "来点",
}

# 题材 → 检索方向兜底词（无 LLM 时用，不切碎词）
_KEYWORD_BY_THEME: dict[str, list[str]] = {
    "职场浮沉": ["职场转型", "办公室政治"],
    "家庭羁绊": ["家庭关系", "代际冲突"],
    "都市生存": ["大城市生活", "租房攒钱"],
    "青春成长": ["青春选择", "升学友情"],
    "婚恋现实": ["婚恋现实", "相亲彩礼"],
    "恋爱": ["恋爱经历", "心动错过"],
    "修仙": ["修仙升级", "逆袭打脸"],
    "恐怖悬疑": ["悬疑经历", "怪谈推理"],
}

_USER_FIELDS = ("theme", "tone", "duration_estimate")


# ---------------- 基础工具 ----------------

def empty_intent() -> dict[str, Any]:
    """蓝图 §11 空 Intent：恰好五字段，不多不少。"""
    return {
        "world": "realistic",
        "theme": "",
        "tone": "",
        "duration_estimate": "",
        "keywords": [],
    }


def empty_meta() -> dict[str, Any]:
    """字段来源与证据，走 reply.meta，不进 Intent。"""
    return {"sources": {}, "evidence": {}}


def _clean(value: Any, limit: int = 400) -> str:
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", " ", value).strip()[:limit]


def _norm(text: str) -> str:
    """证据比对用：去空白与常见标点。"""
    return re.sub(r"[\s，。、！？；：,.!?;:『』「」\"'()（）]", "", _clean(text))


def validate_intent(raw: Any) -> dict[str, Any]:
    """不盲信前端回传：逐字段校验，非法值回退空。"""
    intent = empty_intent()
    if not isinstance(raw, dict):
        return intent
    world = _clean(raw.get("world"), 20).lower()
    if world in ("realistic", "surreal"):
        intent["world"] = world
    intent["theme"] = _clean(raw.get("theme"), 400)
    intent["tone"] = _clean(raw.get("tone"), 200)
    intent["duration_estimate"] = _clean(raw.get("duration_estimate"), 40)
    kws = raw.get("keywords")
    if isinstance(kws, list):
        intent["keywords"] = [_clean(k, 40) for k in kws if _clean(k, 40)][:3]
    return intent


def validate_meta(raw: Any) -> dict[str, Any]:
    meta = empty_meta()
    if not isinstance(raw, dict):
        return meta
    if isinstance(raw.get("sources"), dict):
        meta["sources"] = {k: v for k, v in raw["sources"].items() if v in ("user", "derived")}
    if isinstance(raw.get("evidence"), dict):
        meta["evidence"] = {k: _clean(v, 200) for k, v in raw["evidence"].items() if _clean(v, 200)}
    return meta


def _parse_duration(text: str) -> str:
    raw = _clean(text, 40)
    if not raw:
        return ""
    m = _TIME_RE.search(raw.lower())
    if m:
        return f"{max(3, min(180, int(m.group(1))))}分钟"
    # 长词优先，否则"三十分钟"会被"十分钟"子串先匹配成 10 分钟
    for word, num in sorted(_CN_NUM.items(), key=lambda kv: -len(kv[0])):
        if f"{word}分钟" in raw or f"{word}分" in raw:
            return f"{num}分钟"
    return raw


def infer_world(theme: str) -> str:
    text = _clean(theme)
    return "surreal" if any(m in text for m in _SURREAL_MARKERS) else "realistic"


def _rule_keywords(theme: str, tone: str) -> list[str]:
    picked: list[str] = []
    for name, words in _KEYWORD_BY_THEME.items():
        if name in _clean(theme):
            picked.extend(words)
            break
    if not picked:
        tokens = re.findall(r"[\u4e00-\u9fa5A-Za-z0-9]{2,6}", _clean(theme))
        picked = [t for t in tokens if t not in _STOP_WORDS][:2]
    if not picked:
        picked = [_clean(theme)[:12] or "人生选择"]
    tone_hint = _clean(tone, 8)
    if tone_hint and tone_hint not in picked and len(picked) < 3:
        picked.append(tone_hint)
    if len(picked) < 3:
        picked.append("命运岔路")
    return picked[:3]


def recompute(intent: dict[str, Any], *, force_world: bool = False, force_kw: bool = False) -> None:
    """依赖推导：world 依赖 theme；keywords 依赖 theme + tone。"""
    if force_world or intent.get("world") in (None, "", "realistic"):
        intent["world"] = infer_world(intent.get("theme", ""))
    if force_kw or not intent.get("keywords"):
        intent["keywords"] = _rule_keywords(intent.get("theme", ""), intent.get("tone", ""))


def missing_fields(intent: dict[str, Any]) -> list[str]:
    return [f for f in REQUIRED_FIELDS if not _clean(intent.get(f))]


# ---------------- 证据闸门 + 合并 ----------------

def _evidence_ok(evidence: str, user_says: str) -> bool:
    e, u = _norm(evidence), _norm(user_says)
    return bool(e) and bool(u) and (e in u or u in e)


def _accept_user_field(
    intent: dict[str, Any],
    meta: dict[str, Any],
    field: str,
    value: Any,
    evidence: str,
    user_says: str,
) -> bool:
    """只接受有原话依据的用户字段。证据不合格直接丢弃。"""
    if field not in _USER_FIELDS:
        return False
    text = _clean(value)
    if not text or not _evidence_ok(evidence, user_says):
        return False
    intent[field] = _parse_duration(text) if field == "duration_estimate" else text[:400]
    meta["sources"][field] = "user"
    meta["evidence"][field] = _clean(evidence, 200)
    return True


def _accept_keywords(intent: dict[str, Any], meta: dict[str, Any], value: Any) -> bool:
    if not isinstance(value, list):
        return False
    kws = [_clean(k, 40) for k in value if _clean(k, 40)][:3]
    if not kws:
        return False
    intent["keywords"] = kws
    meta["sources"]["keywords"] = "derived"
    meta["evidence"]["keywords"] = "由主题与基调语义推导"
    return True


# ---------------- LLM 一次抽取全字段 ----------------

_EXTRACT_SYSTEM = """你是《人生岔路口》的入口信息抽取 Skill。只输出 JSON，不要解释。

任务：从用户这句话里抽取所有能填进「故事意图表」的字段，不做追问、不决定提问时机。

可填字段只有三个用户字段：
- theme：故事题材/主题方向（如"修仙爽文""回到2009年重新高考""职场转型"）
- tone：情感基调（如"爽文打脸""克制真实""温暖""细思极恐"）
- duration_estimate：预计体验时长，归一成"N分钟"

输出格式：
{"fields":{"theme":{"value":"...","evidence":"用户原话片段"},...},"keywords":["检索方向1","检索方向2","检索方向3"]}

硬约束：
1. fields 只填用户明确说出的字段；用户没说的字段不要出现在输出里；
2. evidence 必须是用户这句话里真实出现的片段，不得改写、不得脑补；
3. keywords 最多 3 条，每条是能拿去知乎搜索的方向词（如"宗门杂役逆袭"），不要切成"九十年代"这种碎词；
4. 一句话给了多个字段就一次全填，不要只填一个；
5. 世界观不要在 fields 里输出，那由规则推导。"""


async def extract_patch(llm: Any, draft: dict[str, Any], user_says: str, missing: list[str]) -> dict[str, Any]:
    """一次调用：抽出用户这句话里所有能落的字段 + 语义关键词。失败返回空 patch。"""
    empty: dict[str, Any] = {"fields": {}, "keywords": []}
    if not user_says or llm is None:
        return empty
    try:
        data = await llm.chat_json(
            system=_EXTRACT_SYSTEM,
            user=json.dumps(
                {
                    "draft": {k: draft.get(k) for k in INTENT_FIELDS},
                    "user_says": user_says,
                    "still_missing": missing,
                    "known_themes": [t["label"] for t in THEMES],
                },
                ensure_ascii=False,
            ),
            temperature=0.2,
            max_tokens=700,
        )
    except Exception:  # noqa: BLE001 - LLM 失败一律回退规则，不打断对话
        return empty
    if not isinstance(data, dict):
        return empty
    out = copy.deepcopy(empty)
    fields = data.get("fields")
    if isinstance(fields, dict):
        for f in _USER_FIELDS:
            item = fields.get(f)
            if isinstance(item, dict):
                out["fields"][f] = {
                    "value": item.get("value", ""),
                    "evidence": item.get("evidence", ""),
                }
            elif isinstance(item, str):
                out["fields"][f] = {"value": item, "evidence": item}
    kws = data.get("keywords")
    if isinstance(kws, list):
        out["keywords"] = [k for k in kws if isinstance(k, str)][:3]
    return out


def apply_rule_fallback(
    intent: dict[str, Any], meta: dict[str, Any], user_says: str
) -> set[str]:
    """无 LLM / 抽取失败时的确定性兜底：整句记 theme，扫基调与时长线索。

    返回本轮实际写入的字段集合——调用方必须把它计入 accepted，
    否则会被"改上游清下游"逻辑误当成旧值清掉。
    """
    written: set[str] = set()
    raw = _clean(user_says)
    if not raw:
        return written
    if not intent.get("theme"):
        intent["theme"] = raw[:400]
        meta["sources"]["theme"] = "user"
        meta["evidence"]["theme"] = raw[:80]
        written.add("theme")
    if not intent.get("tone"):
        for w in ("克制", "温暖", "治愈", "爽", "痛快", "怅然", "压抑", "真实", "荒诞", "燃",
                  "甜", "虐", "遗憾", "窒息", "热血", "惊悚", "烧脑", "狗血", "搞笑"):
            if w in raw:
                intent["tone"] = raw[:200]
                meta["sources"]["tone"] = "user"
                meta["evidence"]["tone"] = w
                written.add("tone")
                break
    if not intent.get("duration_estimate"):
        parsed = _parse_duration(raw)
        if parsed and parsed != raw:  # 真的解析出时长，而不是整句兜底
            intent["duration_estimate"] = parsed
            meta["sources"]["duration_estimate"] = "user"
            meta["evidence"]["duration_estimate"] = raw[:40]
            written.add("duration_estimate")
    return written


# ---------------- ask_user 问题生成 ----------------

def _question(
    field: str, header: str, question: str, options: list[dict[str, str]], desc: str = ""
) -> dict[str, Any]:
    return {
        "header": header,
        "question": question,
        "description": desc,
        "options": copy.deepcopy(options),
        "multiSelect": False,
        "targetField": field,
    }


def theme_question() -> dict[str, Any]:
    return _question(
        "theme", "故事题材", "你想读一个什么样的故事？", THEMES,
        "选一个最对你胃口的题材，也可以自己写——天马行空更好。",
    )


def tone_question(theme: str, ai_options: list[str] | None = None) -> dict[str, Any]:
    hit = next((k for k in TONE_BY_THEME if k in _clean(theme)), None)
    cfg = TONE_BY_THEME.get(hit) if hit else None
    if ai_options:
        return _question(
            "tone", "故事氛围", f"「{_clean(theme, 30)}」你想要什么味道？",
            [{"label": x, "description": ""} for x in ai_options[:8]],
            "按你写的题材现场配的 8 个氛围，也可以自己写。",
        )
    if cfg:
        return _question(
            "tone", "故事氛围", str(cfg["ask"]),
            [{"label": x, "description": ""} for x in cfg["list"]],
            "这道跟着你刚选的题材来，选一个味道，也可以自己写。",
        )
    return _question(
        "tone", "故事氛围", str(TONE_FALLBACK["ask"]),
        [{"label": x, "description": ""} for x in TONE_FALLBACK["list"]],
        "先给你几个通用味道，也可以自己写。",
    )


def duration_question() -> dict[str, Any]:
    return _question(
        "duration_estimate", "阅读时长", "你打算花多久读完这个故事？",
        [
            {"label": "10 分钟", "description": "短小精悍，一口气读完"},
            {"label": "20 分钟", "description": "有起承转合，分支更丰富"},
            {"label": "30 分钟以上", "description": "沉浸长篇，多线展开"},
        ],
        "时长决定故事体量：分支多少、情节铺多长。",
    )


async def ai_tone_options(llm: Any, theme: str) -> list[str]:
    """自定义题材：调一次 LLM 现场配 8 个氛围；失败回退通用表。"""
    if llm is None or not _clean(theme):
        return list(TONE_FALLBACK["list"])
    try:
        data = await llm.chat_json(
            system=(
                "你是互动叙事的氛围设计师。用户给了一个自定义故事题材，"
                "请配 8 个贴合这个题材的氛围选项。只输出 JSON：{\"options\":[\"...\"]}。"
                "每个选项 2~5 个字，彼此区分明显，不要解释。"
            ),
            user=f"题材：{_clean(theme, 200)}",
            temperature=0.7,
            max_tokens=300,
        )
        if isinstance(data, dict):
            opts = [_clean(x, 12) for x in data.get("options", []) if _clean(x, 12)]
            if len(opts) >= 4:
                return opts[:8]
    except Exception:  # noqa: BLE001
        pass
    return list(TONE_FALLBACK["list"])


def confirm_ask(intent: dict[str, Any], meta: dict[str, Any], turn: int) -> dict[str, Any]:
    """确认表：world 作为必确认项，用户可逐行改。"""
    world_cn = "超现实" if intent.get("world") == "surreal" else "现实"
    recap = (
        f"我记下的：题材「{_clean(intent.get('theme'), 60) or '未定'}」，"
        f"氛围「{_clean(intent.get('tone'), 40) or '未定'}」，"
        f"时长「{_clean(intent.get('duration_estimate'), 20) or '未定'}」，"
        f"世界观「{world_cn}」（我按你说的推的，请你确认），"
        f"检索方向「{'、'.join(intent.get('keywords') or []) or '未定'}」。"
    )
    return {
        "requestId": f"guide-confirm-{turn}",
        "questions": [{
            "header": "确认设定",
            "question": recap + " 就按这个来找开头吗？",
            "description": "世界观是我推的，如果不对请点「改」换成你想要的。",
            "options": [
                {"label": "确认，开始", "description": "设定没问题，直接去找真实开头"},
                {"label": "改一下", "description": "点名要改的那项，其余保留"},
            ],
            "multiSelect": False,
            "targetField": "__confirm__",
            "recap": recap,
        }],
    }


# ---------------- 主执行流 ----------------

async def chat_turn(
    llm: Any,
    messages: list[dict[str, str]],
    intent: dict[str, Any] | None = None,
    *,
    confirmed: bool = False,
    answers: dict[str, Any] | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """一次执行：抽取 → 证据闸门 → 合并 → 依赖重算 → 缺口 → 追问/确认/交付。"""
    state = validate_intent(intent)
    state_meta = validate_meta(meta)

    # 本轮用户原话 + 弹窗答案（两项都算用户输入，都可触发跨字段抽取）
    user_texts = [
        _clean(m.get("content"))
        for m in (messages or [])
        if m.get("role") == "user" and _clean(m.get("content"))
    ]
    latest = user_texts[-1] if user_texts else ""
    answer_values = [v for v in (answers or {}).values() if isinstance(v, str) and _clean(v)]
    answer_text = " ".join(answer_values)
    user_says = " ".join(x for x in (latest, answer_text) if x)

    old_theme = _clean(state.get("theme"))
    old_tone = _clean(state.get("tone"))

    # ① 一次 LLM 抽取全字段（无 LLM / 失败由规则兜底）
    patch = await extract_patch(llm, state, user_says, missing_fields(state))
    accepted: dict[str, str] = {}
    for field, item in patch.get("fields", {}).items():
        if _accept_user_field(
            state, state_meta, field, item.get("value"), item.get("evidence"), user_says
        ):
            accepted[field] = "llm"

    # ② 弹窗/确认表答案按 targetField 写入
    # 用户字段仍走证据闸门；world/keywords 是确认表里的明确点选，按白名单直接采信。
    for field, value in (answers or {}).items():
        if field == "__confirm__":
            continue
        text = value[0] if isinstance(value, list) and value else value
        if field in _USER_FIELDS:
            if _accept_user_field(state, state_meta, field, text, str(text), user_says):
                accepted[field] = "answer"
        elif field == "world":
            world = _clean(text, 20).lower()
            if world in ("realistic", "surreal"):
                state["world"] = world
                state_meta["sources"]["world"] = "user"
                state_meta["evidence"]["world"] = "用户在确认表点选"
        elif field == "keywords":
            raw_kws = text if isinstance(text, str) else ""
            kws = [_clean(k, 40) for k in re.split(r"[,，、\s]+", raw_kws) if _clean(k, 40)][:3]
            if kws:
                state["keywords"] = kws
                state_meta["sources"]["keywords"] = "user"
                state_meta["evidence"]["keywords"] = "用户在确认表填写"

    # ③ 规则兜底：没有任何字段被接受时，用确定性规则从这句话里捞。
    # 写入的字段计入 accepted，避免下一步"改上游清下游"把它们当旧值清掉。
    if not accepted and user_says and not str(answer_text).startswith("确认"):
        for field in apply_rule_fallback(state, state_meta, user_says):
            accepted[field] = "fallback"

    # ④ 语义关键词（LLM 给的优先；否则规则推导，见 ⑤）
    kw_taken = _accept_keywords(state, state_meta, patch.get("keywords"))

    # ⑤ 依赖重算：上游变了清下游；本轮同时给了下游则不清
    theme_changed = _clean(state.get("theme")) != old_theme
    tone_changed = _clean(state.get("tone")) != old_tone
    if theme_changed and "tone" not in accepted:
        state["tone"] = ""
        state_meta["sources"].pop("tone", None)
        state_meta["evidence"].pop("tone", None)
    # 本轮已拿到 LLM 语义关键词时不再用规则覆盖；没有时（如改上游、LLM 未给）
    # 才强制重推，避免旧主题/旧基调的关键词赖着不走。
    recompute(
        state,
        force_world=theme_changed,
        force_kw=not kw_taken,
    )
    if not state_meta["sources"].get("world"):
        state_meta["sources"]["world"] = "derived"
        state_meta["evidence"]["world"] = "由题材语义推导，请在确认表核对"

    missing = missing_fields(state)
    turn = len(messages or [])

    # ⑥ 交付：五项齐 + 用户确认
    if not missing and confirmed:
        return {
            "reply": "好，方向定了。正在为你找真实开头…",
            "ready": True,
            "need_confirm": False,
            "missing_fields": [],
            "intent": state,
            "ask_user": None,
            "meta": state_meta,
        }

    # ⑦ 有缺口 → 动态生成下一问（按题材联动问法）
    if missing:
        field = missing[0]
        if field == "theme":
            q = theme_question()
        elif field == "tone":
            theme_text = _clean(state.get("theme"))
            known = any(k in theme_text for k in TONE_BY_THEME)
            ai_opts = await ai_tone_options(llm, theme_text) if not known else None
            q = tone_question(theme_text, ai_opts)
            q["aiGenerated"] = not known
        else:
            q = duration_question()
        return {
            "reply": "先花半分钟，把三件事定下来。" if len(missing) == 3 else "还差一点，就差这些了。",
            "ready": False,
            "need_confirm": False,
            "missing_fields": missing,
            "intent": state,
            "ask_user": {"requestId": f"guide-collect-{turn}", "questions": [q]},
            "meta": state_meta,
        }

    # ⑧ 齐了但未确认 → 确认表
    return {
        "reply": "五项都齐了，跟你核对一下。",
        "ready": False,
        "need_confirm": True,
        "missing_fields": [],
        "intent": state,
        "ask_user": confirm_ask(state, state_meta, turn),
        "meta": state_meta,
    }
