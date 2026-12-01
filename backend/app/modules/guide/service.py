"""入口对话 Skill（PRD §6.4 三表契约 + 跨字段抽取）。

产出唯一契约：schema_version + user_facts + derived + locks + causality_ledger。
流程严格按三步：表一收集（用户事实）→ 表二推导（AI 翻译层）→ 表三定死（锁与锚定）。
不再产出蓝图 §11 的五字段 Intent；下游通过 Intent.from_blueprint_tables 消费三表。

核心机制（沿用上一版）：
  1) 每轮一次 LLM 调用，扫用户这句话里所有能落表一的字段，不只看当前问题；
  2) 证据闸门：用户字段的 evidence 必须真实出现在用户原话里，否则丢弃；
  3) source 追踪：user / derived 记在 reply.meta，不进三表；
  4) 依赖重算：story_wish 变了清 tone 并重推表二、重定表三锚定；
  5) 缺口驱动：能抽到、能推出来的都不再问，只问表一必填中仍空的第一项；
  6) 题材联动问法：8 题材 + 按题材查表的氛围问法，自定义题材调 LLM 现场生成氛围；
  7) retrieval_queries 最多 5 条、不硬凑——用户提到多少写多少。
ask_user 用 WorkBuddy AskUserQuestion 协议；无 LLM 时规则兜底保证离线可跑。
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any

from app.infrastructure.llm import LLMGateway
from app.modules.story.agents.base import DynamicLLMAgent
from app.modules.story.agents.schemas import NarrativeGap

SCHEMA_VERSION = "story-weaver.intent.v2"

# 表一：向用户收集
USER_FIELDS = (
    "story_wish", "tone", "time_budget", "protagonist_gender", "writing_style",
    "vibe", "avoid", "mentioned",
)
REQUIRED_FIELDS = ("story_wish", "tone", "time_budget", "protagonist_gender", "writing_style")
ACCEPT_USER_FIELDS = ("story_wish", "tone", "time_budget", "protagonist_gender", "writing_style")  # 走证据闸门的五个必填

# 表三：系统铁律（永不变）
IMMUTABLE_LOCKS: dict[str, Any] = {
    "narrative_person": "second_person",
    "factual_source": "real_zhihu_only",
    "material_gate": True,
    "user_avoid": [],
}
EVOLVABLE = ["age", "identity", "class", "background", "relationships", "circumstance"]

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

_AVOID_MARKERS = ("不要", "不想", "别", "绝不", "拒绝", "反感", "最怕", "避雷")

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

# 题材 → 表二题材分类
_GENRE_BY_THEME: dict[str, str] = {
    "职场浮沉": "现实向", "家庭羁绊": "现实向", "都市生存": "现实向",
    "青春成长": "现实向", "婚恋现实": "现实向", "恋爱": "romance",
    "修仙": "fantasy", "恐怖悬疑": "horror",
}


# ---------------- 三表结构 ----------------

def empty_tables() -> dict[str, Any]:
    """PRD §6.4 空三表结构。"""
    return {
        "schema_version": SCHEMA_VERSION,
        "user_facts": {
            "story_wish": "",
            "tone": "",
            "time_budget": {"tier": "", "minutes": None, "decisions": None},
            "protagonist_gender": "",
            "writing_style": "",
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
            "evolvable": list(EVOLVABLE),
        },
        "causality_ledger": [],
    }


def empty_meta() -> dict[str, Any]:
    """字段来源与证据，走 reply.meta，不进三表。"""
    return {"sources": {}, "evidence": {}}


_GENDER_ANY_WORDS = (
    "都行", "随便", "不限", "都可以", "无所谓", "随机", "不指定", "男女都行",
    "any", "either", "unspecified",
)
_GENDER_ANY_STRICT = ("男女都行", "男女都可以", "性别不限", "性别都行", "性别随便", "主角男女", "主角不限")
_GENDER_FEMALE_STRICT = ("女主", "大女主", "女性主角", "女生视角", "女视角", "女人视角")
_GENDER_MALE_STRICT = ("男主", "大男主", "男性主角", "男生视角", "男视角", "男人视角")
_GENDER_FEMALE_LOOSE = ("女主", "女性", "女生", "女", "姑娘")
_GENDER_MALE_LOOSE = ("男主", "男性", "男生", "男", "小伙")


def _normalize_gender(
    value: Any,
    *,
    strict_only: bool = False,
    default_any: bool = True,
) -> str:
    """将主角性别偏好多写法归一为 male / female / any（无效返回空）。"""
    raw = _clean(value, 40).lower()
    if not raw:
        return ""
    if raw in {"male", "female", "any"}:
        return raw
    any_words = _GENDER_ANY_STRICT if strict_only else _GENDER_ANY_WORDS
    if any(w in raw for w in any_words):
        return "any"
    female_words = _GENDER_FEMALE_STRICT if strict_only else _GENDER_FEMALE_LOOSE
    male_words = _GENDER_MALE_STRICT if strict_only else _GENDER_MALE_LOOSE
    has_f = any(w in raw for w in female_words) or (
        not strict_only and bool(re.search(r"\bfemale\b", raw))
    )
    has_m = any(w in raw for w in male_words) or (
        not strict_only and bool(re.search(r"\bmale\b", raw))
    )
    if has_f and has_m:
        return "any"
    if has_f:
        return "female"
    if has_m:
        return "male"
    return "any" if (default_any and not strict_only) else ""


def _gender_display(code: Any) -> str:
    norm = _normalize_gender(code, default_any=False)
    if norm == "male":
        return "男主"
    if norm == "female":
        return "女主"
    if norm == "any":
        return "都行"
    return "未定"


def _gender_anchor(code: Any) -> str:
    norm = _normalize_gender(code, default_any=False)
    if norm == "male":
        return "男"
    if norm == "female":
        return "女"
    if norm == "any":
        return "unspecified"
    return ""


WRITING_STYLE_OPTIONS: list[dict[str, str]] = [
    {"label": "古风", "description": "古典意象与雅致语感，克制留白、对话带古韵"},
    {"label": "网文", "description": "强节奏与密集钩子，冲突直接、推进干脆利落"},
    {"label": "现代", "description": "当代都市白描口语，烟火气与真实生活质感"},
    {"label": "日轻", "description": "轻小说 / Gal 感，高密对白与冷幽默内心吐槽"},
    {"label": "默认", "description": "按所选主题自动匹配最贴合的原定文风"},
]

_WRITING_STYLE_STRICT: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("light_novel", ("日轻", "轻小说", "日系轻小说")),
    ("ancient", ("古风", "古言风", "古韵文风")),
    ("webnovel", ("网文风", "网文写法", "网文感")),
    ("modern", ("现代文风", "现代风", "都市白描")),
    ("default", ("默认文风", "按主题文风")),
)

_WRITING_STYLE_LOOSE: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("light_novel", ("日轻", "轻小说", "light_novel", "lightnovel")),
    ("ancient", ("古风", "古言", "古韵", "ancient")),
    ("webnovel", ("网文", "爽文风", "webnovel")),
    ("modern", ("现代", "现代都市", "modern")),
    ("default", ("默认", "default", "按主题", "默认（按主题）")),
)

_WRITING_STYLE_LABELS: dict[str, str] = {
    "ancient": "古风",
    "webnovel": "网文",
    "modern": "现代",
    "light_novel": "日轻",
    "default": "默认（按主题）",
}


def _normalize_writing_style(value: Any, *, strict_only: bool = False) -> str:
    """将文风选项归一为 ancient / webnovel / modern / light_novel / default（无效返回空）。"""
    raw = _clean(value, 40)
    if not raw:
        return ""
    low = raw.lower()
    table = _WRITING_STYLE_STRICT if strict_only else _WRITING_STYLE_LOOSE
    for code, words in table:
        if any(w in raw or w in low for w in words):
            return code
    return ""


def _writing_style_display(code: Any) -> str:
    norm = _normalize_writing_style(code)
    return _WRITING_STYLE_LABELS.get(norm, "未定")


def validate_tables(raw: Any) -> dict[str, Any]:
    """不盲信前端回传：逐字段校验三表，非法值回退空。"""
    tables = empty_tables()
    if not isinstance(raw, dict):
        return tables
    if str(raw.get("schema_version") or "").startswith("story-weaver.intent"):
        tables["schema_version"] = SCHEMA_VERSION
    src_user = dict(raw.get("user_facts") or {})
    src_derived = dict(raw.get("derived") or {})
    src_locks = dict(raw.get("locks") or {})
    user = tables["user_facts"]
    user["story_wish"] = _clean(src_user.get("story_wish"), 400)
    user["tone"] = _clean(src_user.get("tone"), 200)
    budget = dict(src_user.get("time_budget") or {})
    b = user["time_budget"]
    b["tier"] = _clean(budget.get("tier"), 20)
    b["minutes"] = _parse_int(budget.get("minutes"))
    b["decisions"] = _parse_int(budget.get("decisions"))
    raw_gender = _clean(src_user.get("protagonist_gender"), 40)
    user["protagonist_gender"] = _normalize_gender(raw_gender) if raw_gender else ""
    raw_style = _clean(src_user.get("writing_style"), 40)
    user["writing_style"] = _normalize_writing_style(raw_style) if raw_style else ""
    user["vibe"] = _clean(src_user.get("vibe"), 200)
    user["avoid"] = [_clean(x, 80) for x in (src_user.get("avoid") or []) if _clean(x, 80)][:10] if isinstance(src_user.get("avoid"), list) else []
    mentioned = src_user.get("mentioned")
    if isinstance(mentioned, dict):
        user["mentioned"] = {str(k): _clean(v, 120) for k, v in mentioned.items() if _clean(v, 120)}

    derived = tables["derived"]
    derived["genre"] = _clean(src_derived.get("genre"), 40)
    derived["story_engine"] = _clean(src_derived.get("story_engine"), 300)
    derived["element_blacklist"] = [_clean(x, 60) for x in (src_derived.get("element_blacklist") or []) if _clean(x, 60)][:10] if isinstance(src_derived.get("element_blacklist"), list) else []
    derived["retrieval_queries"] = [_clean(x, 60) for x in (src_derived.get("retrieval_queries") or []) if _clean(x, 60)][:5] if isinstance(src_derived.get("retrieval_queries"), list) else []
    derived["tone_directives"] = _clean(src_derived.get("tone_directives"), 200)
    derived["branch_budget"] = _parse_int(src_derived.get("branch_budget"))

    locks = tables["locks"]
    src_imm = dict(src_locks.get("immutable") or {})
    imm = locks["immutable"]
    for k in ("narrative_person", "factual_source"):
        if _clean(src_imm.get(k), 40):
            imm[k] = _clean(src_imm.get(k), 40)
    imm["material_gate"] = bool(src_imm.get("material_gate", True))
    imm["user_avoid"] = [_clean(x, 80) for x in (src_imm.get("user_avoid") or []) if _clean(x, 80)][:10] if isinstance(src_imm.get("user_avoid"), list) else []
    src_anch = dict(src_locks.get("anchored") or {})
    anch = locks["anchored"]
    for k in ("gender", "genre", "era_place", "opening_fact"):
        anch[k] = _clean(src_anch.get(k), 200)
    snap = src_anch.get("protagonist_snapshot")
    if isinstance(snap, dict):
        anch["protagonist_snapshot"] = {str(k): _clean(v, 120) for k, v in snap.items() if _clean(v, 120)}
    evolvable = src_locks.get("evolvable")
    if isinstance(evolvable, list) and evolvable:
        locks["evolvable"] = [_clean(x, 40) for x in evolvable if _clean(x, 40)]
    ledger = raw.get("causality_ledger")
    if isinstance(ledger, list):
        tables["causality_ledger"] = [x for x in ledger if isinstance(x, dict)][:200]
    return tables


def validate_meta(raw: Any) -> dict[str, Any]:
    meta = empty_meta()
    if not isinstance(raw, dict):
        return meta
    if isinstance(raw.get("sources"), dict):
        meta["sources"] = {k: v for k, v in raw["sources"].items() if v in ("user", "derived")}
    if isinstance(raw.get("evidence"), dict):
        meta["evidence"] = {k: _clean(v, 200) for k, v in raw["evidence"].items() if _clean(v, 200)}
    return meta


# ---------------- 基础工具 ----------------

def _parse_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        m = re.search(r"\d+", value)
        if m:
            return int(m.group(0))
    return None


def _clean(value: Any, limit: int = 400) -> str:
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", " ", value).strip()[:limit]


def _norm(text: str) -> str:
    return re.sub(r"[\s，。、！？；：,.!?;:『』「」\"'()（）]", "", _clean(text))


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


def _duration_budget(text: str) -> dict[str, Any]:
    """表一时间预算：从时长文本归一成 tier / minutes / decisions。"""
    parsed = _parse_duration(text)
    m = re.search(r"\d+", parsed)
    if not m:
        return {"tier": "standard", "minutes": None, "decisions": None}
    minutes = min(180, max(3, int(m.group(0))))
    if minutes <= 10:
        tier, decisions = "short", 4
    elif minutes <= 20:
        tier, decisions = "standard", 6
    else:
        tier, decisions = "long", 8
    return {"tier": tier, "minutes": minutes, "decisions": decisions}


def infer_world(theme: str) -> str:
    text = _clean(theme)
    return "surreal" if any(m in text for m in _SURREAL_MARKERS) else "realistic"


# ---------------- 表二推导 + 表三定死 ----------------

def _pick_genre(story_wish: str) -> str:
    text = _clean(story_wish)
    hit = next((name for name in _GENRE_BY_THEME if name in text), None)
    if hit:
        return _GENRE_BY_THEME[hit]
    return "fantasy" if infer_world(text) == "surreal" else "现实向"


def _rule_queries(story_wish: str, tone: str) -> list[str]:
    """无 LLM 兜底：题材映射优先，不硬凑到 5 条。"""
    text = _clean(story_wish)
    picked: list[str] = []
    for name, words in _KEYWORD_BY_THEME.items():
        if name in text:
            picked.extend(words)
            break
    if not picked:
        tokens = re.findall(r"[\u4e00-\u9fa5A-Za-z0-9]{2,6}", text)
        picked = [t for t in tokens if t not in _STOP_WORDS][:2]
    if not picked and text:
        picked = [text[:12]]
    tone_hint = _clean(tone, 8)
    if tone_hint and tone_hint not in picked:
        picked.append(tone_hint)
    return picked[:5]


def derive_tables(tables: dict[str, Any], *, force: bool = False) -> None:
    """表二推导 + 表三锚定定死。story_wish/tone 变化时重算。"""
    user = tables["user_facts"]
    derived = tables["derived"]
    locks = tables["locks"]
    wish, tone = _clean(user.get("story_wish")), _clean(user.get("tone"))
    if not wish:
        return

    if force or not derived["genre"]:
        derived["genre"] = _pick_genre(wish)
    if force or not derived["retrieval_queries"]:
        derived["retrieval_queries"] = _rule_queries(wish, tone)
    if force or not derived["story_engine"]:
        derived["story_engine"] = f"主角在「{wish[:60]}」里做选择，想要{tone or '一个说得通的结局'}。"
    if force or not derived["tone_directives"]:
        derived["tone_directives"] = f"{tone or '克制白描'}；避免煽情，结局留白。"
    if force or not derived["element_blacklist"]:
        derived["element_blacklist"] = ["超自然", "修仙"] if derived["genre"] == "现实向" else []
    if force or derived["branch_budget"] is None:
        derived["branch_budget"] = (user.get("time_budget") or {}).get("decisions")

    # 表三：immutable.user_avoid 跟表一 avoid 同步；anchored 开局一次定死
    locks["immutable"]["user_avoid"] = list(user.get("avoid") or [])
    anch = locks["anchored"]
    if force or not anch["genre"]:
        anch["genre"] = derived["genre"]
    user_gender = _clean(user.get("protagonist_gender"))
    if user_gender:
        anch["gender"] = _gender_anchor(user_gender) or anch["gender"] or "unspecified"
    elif force or not anch["gender"]:
        # 用户尚未选择主角性别前，暂按题材给初始值；选定后以用户选择为准
        anch["gender"] = "female" if derived["genre"] == "romance" else "unspecified"
    if force or not anch["era_place"]:
        m = re.search(r"(九十年代|八十年代|零几年|[12]\d{3}年|当代|古代|未来)", wish)
        anch["era_place"] = m.group(1) if m else "当代"
    if force or not anch["protagonist_snapshot"]:
        snap: dict[str, str] = {}
        mentioned = dict(user.get("mentioned") or {})
        if mentioned.get("identity"):
            snap["identity"] = mentioned["identity"]
        if user.get("vibe"):
            snap["background"] = user["vibe"]
        anch["protagonist_snapshot"] = snap
    if force or not anch["opening_fact"]:
        anch["opening_fact"] = wish[:120]


_GAP_STOP_WORDS = {
    "选择", "人生", "故事", "经历", "后来", "现在", "自己", "决定", "开始", "时候",
    "一个", "什么", "怎么", "这个", "那个", "我们", "他们", "然后", "因为", "所以",
    "想要", "觉得", "已经", "还是", "这样", "那样", "可以", "没有", "不是",
}
_GAP_TYPE_HINTS: dict[str, tuple[str, ...]] = {
    "cost": ("代价", "失去", "后果", "房租", "被拒", "失信", "还债", "后悔", "赔偿", "亏"),
    "relationship": ("关系", "父母", "家人", "朋友", "伴侣", "对象", "同事", "恋人", "吵架"),
    "turn": ("转折", "反转", "意外", "突然", "变故", "岔路", "分歧"),
    "info": ("真相", "发现", "得知", "查到", "原因", "秘密", "原来"),
    "ending": ("结局", "放下", "释然", "收尾", "告别", "和解"),
    "motivation": ("想要", "目标", "动机", "不甘", "想做", "愿望"),
}


def _gap_tokens(text: str, limit: int = 6) -> list[str]:
    out: list[str] = []
    for tok in re.findall(r"[\u4e00-\u9fa5A-Za-z0-9]{2,6}", text or ""):
        if tok in _GAP_STOP_WORDS or tok in out:
            continue
        out.append(tok)
        if len(out) >= limit:
            break
    return out


def derive_initial_gap(tables: dict[str, Any]) -> NarrativeGap:
    """从三表顺手派生开场缺口：零新增 LLM 调用，不改三表本体。

    story_engine 只在这里被读一次，用来推导"开场缺什么"；派生完成后它不再参与检索。
    """
    user = dict(tables.get("user_facts") or {})
    derived = dict(tables.get("derived") or {})
    locks = dict(tables.get("locks") or {})
    anchored = dict(locks.get("anchored") or {})
    immutable = dict(locks.get("immutable") or {})

    engine = _clean(derived.get("story_engine"), 200)
    opening = _clean(anchored.get("opening_fact"), 160)
    theme = _clean(user.get("story_wish"), 160)

    if engine:
        clauses = [c for c in re.split(r"[，,；;。]|\s*(?:却|但|可是)\s*", engine) if _clean(c)]
        missing = clauses[-1] if len(clauses) > 1 else engine
    elif opening:
        missing = f"{opening}之后，下一步往哪走还没有落点"
    else:
        missing = f"{theme[:60]}接下来缺一个真正的转折" if theme else ""

    gap_source = f"{engine} {theme}"
    gap_type = "motivation"
    for candidate, words in _GAP_TYPE_HINTS.items():
        if any(w in gap_source for w in words):
            gap_type = candidate
            break

    hints = [
        str(q).strip() for q in (derived.get("retrieval_queries") or [])
        if isinstance(q, str) and str(q).strip()
    ][:5]
    if not hints and theme:
        hints = [f"{theme[:16]} 真实经历"]

    banned: list[str] = []
    for source in (
        user.get("avoid") or [],
        immutable.get("user_avoid") or [],
        derived.get("element_blacklist") or [],
    ):
        if not isinstance(source, list):
            continue
        for word in source:
            w = _clean(str(word), 24)
            if len(w) >= 2 and w not in banned:
                banned.append(w)

    return NarrativeGap(
        phase="opening",
        current_state=opening or theme[:80],
        what_happened=opening,
        missing=_clean(missing, 160),
        gap_type=gap_type,  # type: ignore[arg-type]
        retrieval_hints=hints,
        must_have=_gap_tokens(f"{missing} {engine}"),
        must_not=banned,
        source="entry_skill",
    )


def missing_fields(tables: dict[str, Any]) -> list[str]:
    user = tables["user_facts"]
    missing = [f for f in REQUIRED_FIELDS if not _has_user_value(user, f)]
    return missing


def _has_user_value(user: dict[str, Any], field: str) -> bool:
    if field == "time_budget":
        b = dict(user.get("time_budget") or {})
        return bool(b.get("minutes") or _clean(b.get("tier")))
    return bool(_clean(user.get(field)))


# ---------------- 证据闸门 + 合并 ----------------

def _evidence_ok(evidence: str, user_says: str) -> bool:
    e, u = _norm(evidence), _norm(user_says)
    return bool(e) and bool(u) and (e in u or u in e)


def _accept_user_field(
    tables: dict[str, Any],
    meta: dict[str, Any],
    field: str,
    value: Any,
    evidence: str,
    user_says: str,
    *,
    explicit_answer: bool = False,
) -> bool:
    """只接受有原话依据的表一必填字段。证据不合格直接丢弃。"""
    if field not in ACCEPT_USER_FIELDS:
        return False
    text = _clean(value)
    if not text or not _evidence_ok(evidence, user_says):
        return False
    user = tables["user_facts"]
    if field == "time_budget":
        user["time_budget"] = _duration_budget(text)
    elif field == "protagonist_gender":
        norm = _normalize_gender(text, default_any=explicit_answer)
        if not norm or (
            not explicit_answer and not _normalize_gender(evidence, default_any=False)
        ):
            return False
        user["protagonist_gender"] = norm
    elif field == "writing_style":
        norm_style = _normalize_writing_style(text, strict_only=not explicit_answer)
        if not norm_style or (
            not explicit_answer and not _normalize_writing_style(evidence, strict_only=True)
        ):
            return False
        user["writing_style"] = norm_style
    else:
        user[field] = text[:400]
    meta["sources"][field] = "user"
    meta["evidence"][field] = _clean(evidence, 200)
    return True


def _accept_queries(tables: dict[str, Any], meta: dict[str, Any], value: Any) -> bool:
    """LLM 语义检索词：最多 5 条、不硬凑。"""
    if not isinstance(value, list):
        return False
    kws = [_clean(k, 60) for k in value if _clean(k, 60)][:5]
    if not kws:
        return False
    tables["derived"]["retrieval_queries"] = kws
    meta["sources"]["retrieval_queries"] = "derived"
    meta["evidence"]["retrieval_queries"] = "由主题与基调语义推导"
    return True


def _accept_avoid(table: dict[str, Any], user_says: str) -> set[str]:
    """雷区：提到即硬锁，写表一 avoid 并同步表三 immutable.user_avoid。"""
    written: set[str] = set()
    hit = next((m for m in _AVOID_MARKERS if m in user_says), None)
    if not hit:
        return written
    idx = user_says.find(hit)
    tail = _clean(user_says[idx + len(hit): idx + len(hit) + 30], 40)
    if tail and tail not in table["user_facts"]["avoid"]:
        table["user_facts"]["avoid"].append(tail)
        table["locks"]["immutable"]["user_avoid"] = list(table["user_facts"]["avoid"])
        written.add("avoid")
    return written


# ---------------- LLM 一次抽取全字段 ----------------

_EXTRACT_SYSTEM = """你是《人生岔路口》的入口信息抽取 Skill。只输出 JSON，不要解释。

任务：从用户这句话里抽取所有能填进「表一 · 用户事实」的字段，不做追问、不决定提问时机。
可填字段有五个必填：
- story_wish：故事题材/主题方向（如"修仙爽文""回到2009年重新高考""职场转型"）
- tone：情感基调（如"爽文打脸""克制真实""温暖""细思极恐"）
- time_budget：预计体验时长，归一成"N分钟"
- protagonist_gender：主角性别偏好，仅用户明确提到时才填，归一成"男主"/"女主"/"都行"
- writing_style：小说文风偏好，仅用户明确说出特定文风（"古风"/"网文风"/"现代文风"/"日轻"/"轻小说"/"默认文风"）时才填，不得脑补
另外三个选填字段用户主动提到才填：
- vibe：主角大概是什么人（点到为止）
- mentioned：用户主动说的身份/职业/处境，形如 {"identity": "刚毕业的大学生"}
- avoid：用户明确说的雷区（"不要XX""绝不XX"），数组

输出格式：
{"fields":{"story_wish":{"value":"...","evidence":"用户原话片段"},...},
 "vibe":"...","mentioned":{...},"avoid":["..."],
 "retrieval_queries":["检索方向1","检索方向2"],"story_engine":"主角想要什么、卡在哪"}

硬约束：
1. fields 只填用户明确说出的字段；没说的不要出现在输出里；
2. evidence 必须是用户这句话里真实出现的片段，不得改写、不得脑补；
3. retrieval_queries 最多 5 条，每条是能拿去知乎搜的方向词，提到多少写多少，不要凑数、不要切成"九十年代"这种碎词；
4. 一句话给了多个字段就一次全填；
5. 表二/表三其余字段不要输出，由规则推导与定死。"""


async def extract_patch(llm: Any, tables: dict[str, Any], user_says: str, missing: list[str]) -> dict[str, Any]:
    """一次调用：抽出用户这句话里所有能落表一的字段 + 表二语义项。失败返回空 patch。"""
    empty: dict[str, Any] = {"fields": {}, "vibe": "", "mentioned": {}, "avoid": [], "retrieval_queries": [], "story_engine": ""}
    if not user_says or llm is None:
        return empty
    try:
        data = await llm.chat_json(
            system=_EXTRACT_SYSTEM,
            user=json.dumps(
                {
                    "user_facts": dict(tables.get("user_facts") or {}),
                    "user_says": user_says,
                    "still_missing": missing,
                    "known_themes": [t["label"] for t in THEMES],
                },
                ensure_ascii=False,
            ),
            temperature=0.2,
            max_tokens=900,
        )
    except Exception:  # noqa: BLE001
        return empty
    if not isinstance(data, dict):
        return empty
    out = copy.deepcopy(empty)
    fields = data.get("fields")
    if isinstance(fields, dict):
        for f in ACCEPT_USER_FIELDS:
            item = fields.get(f)
            if isinstance(item, dict):
                out["fields"][f] = {"value": item.get("value", ""), "evidence": item.get("evidence", "")}
            elif isinstance(item, str):
                out["fields"][f] = {"value": item, "evidence": item}
    out["vibe"] = _clean(data.get("vibe"), 200)
    mentioned = data.get("mentioned")
    if isinstance(mentioned, dict):
        out["mentioned"] = {str(k): _clean(v, 120) for k, v in mentioned.items() if _clean(v, 120)}
    avoid = data.get("avoid")
    if isinstance(avoid, list):
        out["avoid"] = [_clean(x, 80) for x in avoid if _clean(x, 80)][:10]
    kws = data.get("retrieval_queries")
    if isinstance(kws, list):
        out["retrieval_queries"] = [k for k in kws if isinstance(k, str)][:5]
    out["story_engine"] = _clean(data.get("story_engine"), 300)
    return out


def apply_rule_fallback(
    tables: dict[str, Any], meta: dict[str, Any], user_says: str
) -> set[str]:
    """无 LLM / 抽取失败时的确定性兜底：整句记 story_wish，扫基调与时长。"""
    written: set[str] = set()
    raw = _clean(user_says)
    if not raw:
        return written
    user = tables["user_facts"]
    if not user.get("story_wish"):
        user["story_wish"] = raw[:400]
        meta["sources"]["story_wish"] = "user"
        meta["evidence"]["story_wish"] = raw[:80]
        written.add("story_wish")
    if not user.get("tone"):
        for w in ("克制", "温暖", "治愈", "爽", "痛快", "怅然", "压抑", "真实", "荒诞", "燃",
                  "甜", "虐", "遗憾", "窒息", "热血", "惊悚", "烧脑", "狗血", "搞笑"):
            if w in raw:
                user["tone"] = w
                meta["sources"]["tone"] = "user"
                meta["evidence"]["tone"] = w
                written.add("tone")
                break
    b = dict(user.get("time_budget") or {})
    if not (b.get("minutes") or b.get("tier")):
        parsed = _parse_duration(raw)
        if parsed and parsed != raw:  # 真的解析出时长，而不是整句兜底
            user["time_budget"] = _duration_budget(parsed)
            meta["sources"]["time_budget"] = "user"
            meta["evidence"]["time_budget"] = raw[:40]
            written.add("time_budget")
    if not user.get("protagonist_gender"):
        parsed_gender = _normalize_gender(raw, strict_only=True, default_any=False)
        if parsed_gender:
            user["protagonist_gender"] = parsed_gender
            meta["sources"]["protagonist_gender"] = "user"
            meta["evidence"]["protagonist_gender"] = raw[:40]
            written.add("protagonist_gender")
    if not user.get("writing_style"):
        parsed_style = _normalize_writing_style(raw, strict_only=True)
        if parsed_style:
            user["writing_style"] = parsed_style
            meta["sources"]["writing_style"] = "user"
            meta["evidence"]["writing_style"] = raw[:40]
            written.add("writing_style")
    return written


# ---------------- ask_user 问题生成 ----------------

def _question(
    field: str,
    header: str,
    question: str,
    options: list[dict[str, str]],
    desc: str = "",
    *,
    allow_custom: bool = True,
) -> dict[str, Any]:
    return {
        "header": header,
        "question": question,
        "description": desc,
        "options": copy.deepcopy(options),
        "multiSelect": False,
        "targetField": field,
        "allowCustom": allow_custom,
    }


def theme_question() -> dict[str, Any]:
    return _question(
        "story_wish", "故事题材", "你想读一个什么样的故事？", THEMES,
        "选一个最对你胃口的题材，也可以自己写——天马行空更好。",
    )


def tone_question(theme: str, ai_options: list[str] | None = None) -> dict[str, Any]:
    hit = next((k for k in TONE_BY_THEME if k in _clean(theme)), None)
    cfg = TONE_BY_THEME.get(hit) if hit else None
    if ai_options:
        return _question(
            "tone", "故事氛围", f"「{_clean(theme, 30)}」你想要什么味道？",
            [{"label": x, "description": ""} for x in ai_options[:8]],
            "",
        )
    if cfg:
        return _question(
            "tone", "故事氛围", str(cfg["ask"]),
            [{"label": x, "description": ""} for x in cfg["list"]],
            "",
        )
    return _question(
        "tone", "故事氛围", str(TONE_FALLBACK["ask"]),
        [{"label": x, "description": ""} for x in TONE_FALLBACK["list"]],
        "",
    )


def duration_question() -> dict[str, Any]:
    return _question(
        "time_budget", "阅读时长", "你打算花多久读完这个故事？",
        [
            {"label": "10 分钟", "description": "短小精悍，一口气读完"},
            {"label": "20 分钟", "description": "有起承转合，分支更丰富"},
            {"label": "30 分钟以上", "description": "沉浸长篇，多线展开"},
        ],
        "时长决定故事体量：分支多少、情节铺多长。",
    )


def gender_question() -> dict[str, Any]:
    return _question(
        "protagonist_gender",
        "主角性别",
        "这一段人生里，你想以什么身份代入？",
        [
            {"label": "男主", "description": "以男性主角视角展开故事"},
            {"label": "女主", "description": "以女性主角视角展开故事"},
            {"label": "都行", "description": "不限定性别，交给故事自然展开"},
        ],
        "选好后会在开局锁定主角性别；选「都行」则由剧情自由决定。",
    )


def writing_style_question() -> dict[str, Any]:
    return _question(
        "writing_style",
        "小说文风",
        "希望故事读起来是什么文风？",
        WRITING_STYLE_OPTIONS,
        "选定后会在相应提示词与示范片段里强化对应行文节奏；选「默认」则完全按主题匹配。",
        allow_custom=False,
    )


async def ai_tone_options(llm: Any, theme: str) -> list[str]:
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


def confirm_ask(tables: dict[str, Any], meta: dict[str, Any], turn: int) -> dict[str, Any]:
    """确认表：三表全貌复述，世界观/检索词为推导项，用户可逐行改。"""
    user = tables["user_facts"]
    derived = tables["derived"]
    anch = tables["locks"]["anchored"]
    recap = (
        f"【表一·你说的】题材「{_clean(user.get('story_wish'), 60) or '未定'}」，"
        f"氛围「{_clean(user.get('tone'), 40) or '未定'}」，"
        f"时长「{(user.get('time_budget') or {}).get('minutes') or '未定'}分钟」，"
        f"主角「{_gender_display(user.get('protagonist_gender', ''))}」，"
        f"文风「{_writing_style_display(user.get('writing_style', ''))}」。"
        f"【表二·我推的】题材「{_clean(derived.get('genre'), 20)}」，"
        f"故事发动机「{_clean(derived.get('story_engine'), 60)}」，"
        f"检索方向「{'、'.join(derived.get('retrieval_queries') or []) or '未定'}」。"
        f"【表三·已定死】世界观「{_clean(anch.get('genre'), 20)}」，"
        f"时代地点「{_clean(anch.get('era_place'), 20)}」。"
    )
    return {
        "requestId": f"guide-confirm-{turn}",
        "questions": [{
            "header": "确认三表",
            "question": recap + " 就按这个来找开头吗？",
            "description": "表二是我推的、表三是我按题材定死的；不对就点「改」，其余保留。",
            "options": [
                {"label": "确认，开始", "description": "三表没问题，直接去找真实开头"},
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
    tables: dict[str, Any] | None = None,
    *,
    confirmed: bool = False,
    answers: dict[str, Any] | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """一次执行：表一收集 → 表二推导 → 表三定死 → 缺口追问/确认交付。"""
    state = validate_tables(tables)
    state_meta = validate_meta(meta)

    user_texts = [
        _clean(m.get("content"))
        for m in (messages or [])
        if m.get("role") == "user" and _clean(m.get("content"))
    ]
    latest = user_texts[-1] if user_texts else ""
    answer_values = [v for v in (answers or {}).values() if isinstance(v, str) and _clean(v)]
    answer_text = " ".join(answer_values)
    user_says = " ".join(x for x in (latest, answer_text) if x)

    old_wish = _clean(state["user_facts"]["story_wish"])
    old_tone = _clean(state["user_facts"]["tone"])
    accepted: dict[str, str] = {}

    # ① 一次 LLM 抽取全字段（表一必填 + 主动提及项 + 表二语义项）
    patch = await extract_patch(llm, state, user_says, missing_fields(state))
    for field, item in patch.get("fields", {}).items():
        if _accept_user_field(state, state_meta, field, item.get("value"), item.get("evidence"), user_says):
            accepted[field] = "llm"

    # ② 主动提及项（不追问，提到才写）
    user = state["user_facts"]
    if patch.get("vibe") and not user["vibe"]:
        user["vibe"] = patch["vibe"]
        state_meta["sources"]["vibe"] = "user"
    if patch.get("mentioned") and not user["mentioned"]:
        user["mentioned"] = patch["mentioned"]
        state_meta["sources"]["mentioned"] = "user"
    for a in patch.get("avoid", []):
        if a not in user["avoid"]:
            user["avoid"].append(a)
    if user["avoid"]:
        state["locks"]["immutable"]["user_avoid"] = list(user["avoid"])

    # ③ 弹窗/确认表答案按 targetField 写入
    # 必填走证据闸门；表二/表三是用户明确点选，按白名单直接采信。
    for field, value in (answers or {}).items():
        if field == "__confirm__":
            continue
        text = value[0] if isinstance(value, list) and value else value
        if field in ACCEPT_USER_FIELDS:
            if _accept_user_field(
                state,
                state_meta,
                field,
                text,
                str(text),
                user_says,
                explicit_answer=True,
            ):
                accepted[field] = "answer"
        elif field == "retrieval_queries":
            kws = [_clean(k, 60) for k in re.split(r"[,，、\s]+", str(text)) if _clean(k, 60)][:5]
            if kws:
                state["derived"]["retrieval_queries"] = kws
                state_meta["sources"]["retrieval_queries"] = "user"
        elif field == "world":
            world = _clean(text, 20).lower()
            if world in ("realistic", "surreal", "现实", "超现实"):
                anch = state["locks"]["anchored"]
                anch["genre"] = "fantasy" if world in ("surreal", "超现实") else "现实向"
                state["derived"]["genre"] = anch["genre"]
                state_meta["sources"]["world"] = "user"
        elif field == "time_budget" and isinstance(value, str):
            user["time_budget"] = _duration_budget(value)
            accepted["time_budget"] = "answer"

    # ④ 规则兜底（含雷区）
    if not accepted and user_says and not str(answer_text).startswith("确认"):
        for field in apply_rule_fallback(state, state_meta, user_says):
            accepted[field] = "fallback"
    for field in _accept_avoid(state, user_says):
        accepted[field] = "fallback"

    # ⑤ 表二语义项：LLM 给的优先
    kw_taken = _accept_queries(state, state_meta, patch.get("retrieval_queries"))
    if patch.get("story_engine") and not state_meta["sources"].get("story_engine"):
        state["derived"]["story_engine"] = patch["story_engine"]
        state_meta["sources"]["story_engine"] = "derived"

    # ⑥ 依赖重算：story_wish 变了清 tone 并强制重推表二、重定表三
    wish_changed = _clean(state["user_facts"]["story_wish"]) != old_wish
    tone_changed = _clean(state["user_facts"]["tone"]) != old_tone
    if wish_changed and "tone" not in accepted:
        state["user_facts"]["tone"] = ""
        state_meta["sources"].pop("tone", None)
        state_meta["evidence"].pop("tone", None)
    derive_tables(state, force=wish_changed or tone_changed or not kw_taken)
    if not state_meta["sources"].get("genre"):
        state_meta["sources"]["genre"] = "derived"
        state_meta["evidence"]["genre"] = "由题材语义推导，请在确认表核对"

    missing = missing_fields(state)
    turn = len(messages or [])

    # ⑦ 交付：表一必填齐 + 用户确认
    if not missing and confirmed:
        return {
            "reply": "好，三表定稿。正在为你找真实开头…",
            "ready": True,
            "need_confirm": False,
            "missing_fields": [],
            "tables": state,
            "ask_user": None,
            "meta": state_meta,
            "narrative_gap": derive_initial_gap(state).model_dump(mode="json"),
        }

    # ⑧ 有缺口 → 动态生成下一问
    if missing:
        field = missing[0]
        if field == "story_wish":
            q = theme_question()
        elif field == "tone":
            theme_text = _clean(state["user_facts"]["story_wish"])
            known = any(k in theme_text for k in TONE_BY_THEME)
            ai_opts = await ai_tone_options(llm, theme_text) if not known else None
            q = tone_question(theme_text, ai_opts)
            q["aiGenerated"] = not known
        elif field == "time_budget":
            q = duration_question()
        elif field == "protagonist_gender":
            q = gender_question()
        else:
            q = writing_style_question()
        return {
            "reply": (
                "先花半分钟，把几件事定下来。"
                if len(missing) == len(REQUIRED_FIELDS)
                else "还差一点，就差这些了。"
            ),
            "ready": False,
            "need_confirm": False,
            "missing_fields": missing,
            "tables": state,
            "ask_user": {"requestId": f"guide-collect-{turn}", "questions": [q]},
            "meta": state_meta,
        }

    # ⑨ 齐了但未确认 → 三表确认
    return {
        "reply": "三张表都齐了，跟你核对一下。",
        "ready": False,
        "need_confirm": True,
        "missing_fields": [],
        "tables": state,
        "ask_user": confirm_ask(state, state_meta, turn),
        "meta": state_meta,
    }


class GuideChatAgent(DynamicLLMAgent):
    role_name = "GuideChatAgent"

    async def chat_turn(
        self,
        messages: list[dict[str, str]],
        tables: dict[str, Any] | None = None,
        *,
        confirmed: bool = False,
        answers: dict[str, Any] | None = None,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        llm: LLMGateway = self.llm
        return await chat_turn(
            llm, messages, tables, confirmed=confirmed, answers=answers, meta=meta
        )