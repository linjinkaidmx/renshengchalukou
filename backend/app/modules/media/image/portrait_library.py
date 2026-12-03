# -*- coding: utf-8 -*-
"""
人物立绘库：50 张预置透明立绘（RGBA 1024×1536），作为「优先素材池」。

文件名格式：`序号_年龄段_性别+年龄_特征.webp`
  例：`29_壮年_女28岁_女高管.webp` → 壮年 / 女 / 28岁 / 女高管

2026-11-28：静态库已从 PNG 转为 WebP（保持原分辨率与 alpha 通道）；
同时兼容旧 PNG，方便从备份/历史版本回退。

生成立绘时优先从库匹配，匹配不到再走生图 API（省钱 + 稳定）。

2026-11-29 两项约束：
  1. 故事内去重——match(exclude=已占用文件名) 排除本故事其他角色已用的立绘，
     配合 StoryRun.portrait_assignments 定妆锁定，保证同故事不同角色不同脸。
    2. 画风统一——match(art_family=...) 按画风族约束，立绘与背景共用 art_family。
     2026-11-29 补图 100 张入库后已切 ART_FAMILY_STRICT 硬门槛：异族立绘不进候选。
"""
import json
import os
import random
import re
import secrets
from dataclasses import dataclass, field
from typing import Any

_DEFAULT_RNG = secrets.SystemRandom()


def age_to_group(age) -> str | None:
    if age is None:
        return None
    if age <= 6:
        return "幼儿"
    if age <= 12:
        return "儿童"
    if age <= 17:
        return "少年"
    if age <= 25:
        return "青年"
    if age <= 35:
        return "壮年"
    if age <= 50:
        return "中年"
    if age <= 60:
        return "中老年"
    return "老年"


def normalize_gender(g: str) -> str:
    """把 gender 的各种写法归一化成 男/女/中性/空。

    关键：appearance_agent 提取的是「女性/男性」，而库立绘按「女/男」索引，
    不归一化会导致 gender 匹配失效、男图女用。
    """
    g = (g or "").strip().lower()
    if any(k in g for k in ("女", "female", "girl", "woman", "女性", "女主")):
        return "女"
    if any(k in g for k in ("男", "male", "boy", "man", "男性", "男主")):
        return "男"
    if "中性" in g or "neutral" in g or "non-binary" in g:
        return "中性"
    return ""


EXCLUSIVE_GENRES: frozenset[str] = frozenset({"horror"})
OLDER_AGE_GROUPS: frozenset[str] = frozenset({"中年", "中老年", "老年"})
OLDER_AGE_MIN: int = 38
CHILD_AGE_GROUPS: frozenset[str] = frozenset({"幼儿", "儿童"})
CHILD_AGE_MAX: int = 12

_CN_TENS = {
    "十": 10, "二十": 20, "三十": 30, "四十": 40,
    "五十": 50, "六十": 60, "七十": 70, "八十": 80, "九十": 90,
}
_CN_DIGITS = {
    "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
_CN_AGE_DECADE_RE = re.compile(
    r"(二十|三十|四十|五十|六十|七十|八十|九十)\s*(?:多|余|来|几)?\s*岁"
    r"|(十|[二三四五六七八九]?十[一二两三四五六七八九]?)\s*岁"
    r"|([三四五六七八九])旬"
)
_NUM_AGE_RANGE_RE = re.compile(r"(\d{1,3})\s*[-~～到至]\s*(\d{1,3})\s*岁?")
_NUM_AGE_RE = re.compile(r"(\d{1,3})\s*(?:多|余|来|几)?\s*岁")
_NUM_RAW_RE = re.compile(r"^\s*(\d{1,3})\s*$")


def parse_age_hint(text: Any) -> int | None:
    """将数字、年龄区间或中文年龄描述解析为代表岁数；无法解析时返回 None。"""
    if text is None or isinstance(text, bool):
        return None
    if isinstance(text, (int, float)):
        val = int(text)
        return val if 0 <= val <= 120 else None
    raw = str(text).strip()
    if not raw:
        return None

    m_raw = _NUM_RAW_RE.match(raw)
    if m_raw:
        val = int(m_raw.group(1))
        return val if 0 <= val <= 120 else None

    m_range = _NUM_AGE_RANGE_RE.search(raw)
    if m_range:
        lo, hi = int(m_range.group(1)), int(m_range.group(2))
        if 0 <= lo <= 120 and 0 <= hi <= 120:
            return (lo + hi) // 2

    m_num = _NUM_AGE_RE.search(raw)
    if m_num:
        val = int(m_num.group(1))
        if 0 <= val <= 120:
            # 处理如 "40多岁"、"50多岁"
            if "多岁" in m_num.group(0) or "余岁" in m_num.group(0) or "来岁" in m_num.group(0):
                val = min(120, val + 4)
            return val

    for m_cn in _CN_AGE_DECADE_RE.finditer(raw):
        decade_word, exact_cn, xun_digit = m_cn.groups()
        if xun_digit:
            return _CN_DIGITS[xun_digit] * 10 + 5
        if decade_word and ("多" in m_cn.group(0) or "余" in m_cn.group(0) or "来" in m_cn.group(0) or "几" in m_cn.group(0)):
            base = _CN_TENS[decade_word]
            offset = 4 if base == 20 else (3 if base == 30 else 5)
            return base + offset
        token = exact_cn or decade_word or ""
        if token:
            if token in _CN_TENS:
                return _CN_TENS[token]
            if token.startswith("十"):
                return 10 + _CN_DIGITS.get(token[1:], 0)
            for ten_word, ten_val in _CN_TENS.items():
                if token.startswith(ten_word):
                    return ten_val + _CN_DIGITS.get(token[len(ten_word):], 0)

    for kw, default_age in (
        ("中老年", 56),
        ("老年", 70),
        ("老人", 70),
        ("年迈", 70),
        ("中年", 45),
        ("壮年", 30),
        ("青年", 23),
        ("少年", 16),
        ("少女", 16),
        ("儿童", 9),
        ("幼儿", 5),
    ):
        if kw in raw:
            return default_age
    return None

_HORROR_GENRE_ALIASES: frozenset[str] = frozenset(
    {"horror", "恐怖", "惊悚", "恐怖惊悚", "灵异", "规则怪谈", "怪谈"}
)


def normalize_genre(genre: str | None) -> str:
    """将题材 ID 或中文题材名归一化（恐怖/灵异/规则怪谈均映射为 horror）。"""
    g = (genre or "").strip().lower()
    if not g:
        return ""
    if g in _HORROR_GENRE_ALIASES or any(tok in g for tok in ("恐怖", "惊悚", "灵异", "怪谈")):
        return "horror"
    return g


@dataclass
class PortraitEntry:
    filename: str
    path: str
    age_group: str
    gender: str        # 男 / 女 / 中性
    age: int | None
    traits: str        # 特征描述（如「女高管」「程序员」）
    tags: dict = field(default_factory=dict)  # tags.json 的人工标注（题材/气质/性格等）


class PortraitLibrary:
    """解析人物立绘文件夹，按「题材 + 人设性格 + 性别 + 年龄」综合匹配立绘。

    匹配不到（题材与气质都不沾边）返回 None，调用方转生图 API 做定制。
    """

    def __init__(self, library_dir: str):
        self.library_dir = library_dir
        self.tags = self._load_tags(library_dir)
        self.entries = self._parse(library_dir)

    @staticmethod
    def _load_tags(library_dir: str) -> dict[str, dict]:
        """读取人工标注 tags.json；缺失或损坏时静默降级为无标签库。"""
        path = os.path.join(library_dir, "tags.json")
        if not os.path.isfile(path):
            return {}
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            raw = data.get("tags", {}) if isinstance(data, dict) else {}
            return {str(k): v for k, v in raw.items() if isinstance(v, dict)}
        except (OSError, ValueError):
            return {}

    def _parse(self, library_dir: str) -> list[PortraitEntry]:
        entries: list[PortraitEntry] = []
        if not os.path.isdir(library_dir):
            return entries
        for f in sorted(os.listdir(library_dir)):
            # WebP 为当前格式；PNG 兼容回退场景（如从备份恢复旧库）
            if not f.lower().endswith((".webp", ".png")):
                continue
            stem = f.rsplit(".", 1)[0]
            parts = stem.split("_")
            # 01_幼儿_男4岁_雨衣 → [01, 幼儿, 男4岁, 雨衣]
            age_group = parts[1] if len(parts) > 1 else ""
            gender_age = parts[2] if len(parts) > 2 else ""

            gender = ""
            if "中性" in gender_age:
                gender = "中性"
            elif "女" in gender_age:
                gender = "女"
            elif "男" in gender_age:
                gender = "男"

            age = None
            m = re.search(r"(\d+)岁", gender_age)
            if m:
                age = int(m.group(1))

            traits = "_".join(parts[3:]) if len(parts) > 3 else ""
            stem = f.rsplit(".", 1)[0]
            entries.append(PortraitEntry(
                filename=f,
                path=os.path.join(library_dir, f),
                age_group=age_group,
                gender=gender,
                age=age,
                traits=traits,
                tags=self.tags.get(stem, {}),
            ))
        return entries

    # 画风族权重最高：与背景统一是硬需求，命中同族立绘必须压倒题材/气质匹配。
    # 阶段一用「强加分」而非硬门槛，避免现有 50 张 anime-cel 被全数排除导致成本翻倍。
    _W_ART_FAMILY = 8
    # 题材分权重：命中题材是次强信号，其次视觉风格，再是具体身份/性格气质/外貌关键词。
    _W_GENRE = 6
    _W_STYLE = 4
    _W_IDENTITY = 5
    _W_TRAIT = 2
    _W_KEYWORD = 1
    _CLEAR_SPECIFIC_SCORE = 4
    # 低于此分视为「库里没有合适角色」，返回 None 让调用方走定制生图。
    _MIN_SCORE = 3
    _GENERIC_ROLES: frozenset[str] = frozenset({
        "主角", "配角", "路人", "npc", "长辈", "晚辈", "反派", "同伴", "朋友", "同事",
        "恋人", "导师", "祖母", "幼儿", "儿童", "少年", "少女", "青年", "壮年", "中年",
        "中老年", "老年",
    })
    _WESTERN_QUERY_HINTS: tuple[str, ...] = (
        "欧美", "外国", "西方", "金发", "蓝眼", "碧眼", "白人", "欧洲", "美国", "英国",
        "混血", "洋人",
    )
    _OLDER_QUERY_HINTS: tuple[str, ...] = (
        "中年", "中老年", "老年", "老人", "年迈", "年老", "年过半百", "花甲", "古稀",
        "退休", "大爷", "大妈", "大叔", "阿姨", "老伯", "阿伯", "老太太", "老奶奶",
        "老爷爷", "奶奶", "爷爷", "外公", "外婆", "姥姥", "姥爷", "祖父", "祖母",
        "老先生", "老夫人", "老妇", "老翁", "渔翁", "老丈", "老头", "长老",
        "白发苍苍", "满头白发", "两鬓斑白", "满脸皱纹",
    )
    _CHILD_QUERY_HINTS: tuple[str, ...] = (
        "幼儿", "幼童", "儿童", "小孩", "小朋友", "小学生", "幼儿园", "学童", "稚童",
    )
    # 阶段二（2026-11-29 启用）：补图 100 张已入库并打标（写实 68 + 水墨 32），
    # 逐题材男女覆盖验证充足，异族立绘直接不进候选池，画风与背景真正锁死。
    ART_FAMILY_STRICT = True

    @classmethod
    def is_older_portrait(cls, entry: PortraitEntry) -> bool:
        """判断立绘是否属于中老年（中年/中老年/老年，或标注年龄 >= OLDER_AGE_MIN）。"""
        return entry.age_group in OLDER_AGE_GROUPS or (
            entry.age is not None and entry.age >= OLDER_AGE_MIN
        )

    @classmethod
    def is_child_portrait(cls, entry: PortraitEntry) -> bool:
        """判断立绘是否属于幼儿/儿童（年龄 <= CHILD_AGE_MAX）。"""
        return entry.age_group in CHILD_AGE_GROUPS or (
            entry.age is not None and entry.age <= CHILD_AGE_MAX
        )

    @classmethod
    def wants_older(
        cls,
        age: int | None = None,
        appearance: str = "",
        personality: str = "",
    ) -> bool:
        """仅在明确要求人物年龄/身份属于中老年时返回 True，否则默认只选年轻人。"""
        if age is not None and age >= OLDER_AGE_MIN:
            return True
        text = f"{appearance or ''} {personality or ''}"
        if any(hint in text for hint in cls._OLDER_QUERY_HINTS):
            return True
        for m in _NUM_AGE_RE.finditer(text):
            val = int(m.group(1))
            if "多岁" in m.group(0) or "余岁" in m.group(0) or "来岁" in m.group(0):
                val = min(120, val + 4)
            if OLDER_AGE_MIN <= val <= 120:
                return True
        for m_range in _NUM_AGE_RANGE_RE.finditer(text):
            lo, hi = int(m_range.group(1)), int(m_range.group(2))
            if hi <= 120 and (lo + hi) // 2 >= OLDER_AGE_MIN:
                return True
        for m_cn in _CN_AGE_DECADE_RE.finditer(text):
            parsed = parse_age_hint(m_cn.group(0))
            if parsed is not None and parsed >= OLDER_AGE_MIN:
                return True
        return False

    @classmethod
    def wants_child(
        cls,
        age: int | None = None,
        appearance: str = "",
        personality: str = "",
    ) -> bool:
        """判断是否明确要求幼儿/儿童人物。"""
        if age is not None and 0 <= age <= CHILD_AGE_MAX:
            return True
        text = f"{appearance or ''} {personality or ''}"
        if any(hint in text for hint in cls._CHILD_QUERY_HINTS):
            return True
        for m in _NUM_AGE_RE.finditer(text):
            if 0 <= int(m.group(1)) <= CHILD_AGE_MAX:
                return True
        for m_cn in _CN_AGE_DECADE_RE.finditer(text):
            parsed = parse_age_hint(m_cn.group(0))
            if parsed is not None and parsed <= CHILD_AGE_MAX:
                return True
        return False

    @classmethod
    def is_allowed_for_age(
        cls,
        entry: PortraitEntry,
        *,
        age: int | None = None,
        appearance: str = "",
        personality: str = "",
    ) -> bool:
        """校验立绘是否符合年龄限定：未明确要求中老年时严禁选中老年立绘。"""
        if cls.is_older_portrait(entry) and not cls.wants_older(
            age=age, appearance=appearance, personality=personality
        ):
            return False
        return True

    @classmethod
    def is_western(cls, entry: PortraitEntry) -> bool:
        """判断立绘是否标注为欧美建模/画风（ethnicity == 'western'）。"""
        return str((entry.tags or {}).get("ethnicity") or "").strip().lower() == "western"

    @classmethod
    def wants_western(cls, appearance: str = "", personality: str = "") -> bool:
        """判断外貌或人设描述中是否明确要求欧美特征。"""
        text = f"{appearance or ''} {personality or ''}".lower()
        return any(hint in text for hint in cls._WESTERN_QUERY_HINTS)

    @classmethod
    def _prefer_asian_if_needed(
        cls,
        entries: list[PortraitEntry],
        *,
        prefer_asian: bool,
    ) -> list[PortraitEntry]:
        """非恐怖且未显式要求欧美特征时，优先仅保留非欧美（亚洲）立绘；耗尽时回退原池。"""
        if not prefer_asian or not entries:
            return entries
        asian = [e for e in entries if not cls.is_western(e)]
        return asian or entries

    @classmethod
    def exclusive_genre_of(cls, entry: PortraitEntry) -> str | None:
        """若立绘被标注为专属题材（或 genres 含 horror），代码层强制锁定仅限该题材使用。"""
        tags = entry.tags or {}
        explicit = normalize_genre(str(tags.get("exclusive_genre") or ""))
        if explicit in EXCLUSIVE_GENRES:
            return explicit
        raw_genres = tags.get("genres") or []
        if isinstance(raw_genres, (list, tuple, set)):
            for raw_g in raw_genres:
                norm = normalize_genre(str(raw_g))
                if norm in EXCLUSIVE_GENRES:
                    return norm
        return None

    @classmethod
    def is_allowed_for_genre(cls, entry: PortraitEntry, genre: str | None = "") -> bool:
        """检查立绘是否允许被指定题材选用；专属题材（如 horror）严禁被其他题材或空题材调用。"""
        exclusive = cls.exclusive_genre_of(entry)
        if exclusive is None:
            return True
        return normalize_genre(genre) == exclusive

    @staticmethod
    def _words(text) -> set[str]:
        """把人设/外貌文本切成可用于子串命中的词；中英文逗号、顿号均可分隔。"""
        if not text:
            return set()
        if isinstance(text, (list, tuple, set)):
            parts = [str(x) for x in text]
        else:
            parts = re.split(r"[,，、;；/|\s]+", str(text))
        return {p.strip() for p in parts if len(p.strip()) >= 2}

    @classmethod
    def _identity_terms(cls, entry: PortraitEntry) -> set[str]:
        """提取立绘的明确职业/身份特征词，排除泛化角色占位词。"""
        terms: set[str] = set()
        if entry.traits:
            trait = entry.traits.strip()
            if len(trait) >= 2 and trait.lower() not in cls._GENERIC_ROLES:
                terms.add(trait)
        raw_roles = (entry.tags or {}).get("roles") or []
        if isinstance(raw_roles, (list, tuple, set)):
            for raw_role in raw_roles:
                role = str(raw_role or "").strip()
                if len(role) >= 2 and role.lower() not in cls._GENERIC_ROLES:
                    terms.add(role)
        return terms

    def _score_breakdown(
        self,
        entry: PortraitEntry,
        *,
        genre: str = "",
        style: str = "",
        appearance: str = "",
        personality: str = "",
        age: int | None = None,
        art_family: str = "",
    ) -> tuple[int, int, int, int, int]:
        """返回 (total, structural, specific, identity, age_bonus) 分解打分。"""
        tags = entry.tags or {}
        structural = 0
        if art_family and tags.get("art_family") == art_family:
            structural += self._W_ART_FAMILY
        if genre and genre in tags.get("genres", []):
            structural += self._W_GENRE
        if style and style in tags.get("styles", []):
            structural += self._W_STYLE

        combined_text = f"{personality} {appearance}"
        identity = (
            self._W_IDENTITY
            if any(term in combined_text for term in self._identity_terms(entry))
            else 0
        )

        appearance_words = self._words(appearance)
        persona_words = self._words(personality)
        trait_pts = sum(
            self._W_TRAIT
            for w in tags.get("vibe", []) + tags.get("traits", [])
            if any(w in p or p in w for p in persona_words)
        )
        keyword_pts = sum(
            self._W_KEYWORD
            for w in tags.get("keywords", [])
            if any(w in p or p in w for p in appearance_words)
        )
        specific = identity + trait_pts + keyword_pts

        # 年龄接近度：0 岁差 +3，每差 6 岁减 1。题材/风格命中时仍可覆盖年龄差。
        age_bonus = 0
        if age is not None and entry.age is not None:
            age_bonus = max(0, 3 - abs(entry.age - age) // 6)

        total = structural + specific + age_bonus
        return total, structural, specific, identity, age_bonus

    def score_entry(self, entry: PortraitEntry, *, genre: str = "", style: str = "",
                    appearance: str = "", personality: str = "", age: int | None = None,
                    art_family: str = "") -> int:
        """给一张立绘打「与本次故事/人设的契合分」。性别是硬约束，不在此打分。"""
        return self._score_breakdown(
            entry,
            genre=genre,
            style=style,
            appearance=appearance,
            personality=personality,
            age=age,
            art_family=art_family,
        )[0]

    def match(self, gender: str = "", age: int | None = None,
              appearance: str = "", *, genre: str = "", style: str = "",
              personality: str = "", art_family: str = "",
              exclude: set[str] | None = None,
              rng: random.Random | None = None) -> PortraitEntry | None:
        """匹配最合适的立绘；匹配不到返回 None（调用方转生图 API 做定制）。

        硬约束：性别精确（中性可顶替空性别）、年龄偏差 <= 30；
                exclude 中的文件名一律不参与（故事内去重）；
                阶段二 ART_FAMILY_STRICT=True 时异画风族不参与。
        软打分：画风族 > 题材 > 视觉风格 > 明确身份/性格气质 > 外貌关键词。
        选择策略：
          - 有明确身份或强特异线索命中时，锁定最高分匹配候选（并列随机）；
          - 限定不明显时，在同结构层（同画风族/题材/风格）与合理年龄窗的合格候选池内近似等概率随机抽样。
        兼容：不传 genre/style/personality/appearance 时保持旧版「性别+年龄最近」范围，同距并列随机打破偏置。
        """
        if not self.entries:
            return None

        chooser = rng or _DEFAULT_RNG

        # 年龄超出合理范围视为「无合适立绘」，交给生图 API
        if age is not None and (age < 0 or age > 120):
            return None

        # 1. 性别过滤（先归一化 gender 写法，再精确匹配）
        g = normalize_gender(gender)
        if g in ("男", "女"):
            same_gender = [e for e in self.entries if e.gender == g]
            if not same_gender:
                # 该性别无立绘：宁可不从库挑、走生图，也不能拿异性立绘顶替
                return None
            candidates = same_gender
        else:
            candidates = self.entries

        # 1.5 故事内去重：排除本故事其他角色已占用的立绘。
        if exclude:
            candidates = [e for e in candidates if e.filename not in exclude]
            if not candidates:
                return None

        # 1.6 专属题材硬隔离（代码层强制拦截）：恐怖题材立绘严禁被任何非恐怖题材（含未传题材）选用。
        candidates = [e for e in candidates if self.is_allowed_for_genre(e, genre)]
        if not candidates:
            return None

        # 1.7 年龄段硬隔离：除非明确要求人物年龄/身份为中老年，否则严禁选用中老年立绘，默认只选年轻人。
        allow_older = self.wants_older(age=age, appearance=appearance, personality=personality)
        allow_child = self.wants_child(age=age, appearance=appearance, personality=personality)
        if not allow_older:
            candidates = [e for e in candidates if not self.is_older_portrait(e)]
            if not candidates:
                return None
            if not allow_child:
                young = [e for e in candidates if not self.is_child_portrait(e)]
                if young:
                    candidates = young
        elif age is None:
            older_pool = [e for e in candidates if self.is_older_portrait(e)]
            if older_pool:
                candidates = older_pool

        norm_genre = normalize_genre(genre)
        prefer_asian = norm_genre != "horror" and not self.wants_western(appearance, personality)

        # 2. 无题材/风格/人设输入：保持旧版行为（性别 + 年龄段最接近，同距离均等随机打破顺序偏置）
        if not genre and not style and not personality and not appearance:
            if age is not None:
                target_group = age_to_group(age)
                exact = [e for e in candidates if e.age_group == target_group]
                pool = exact or candidates
                min_diff = min(abs((e.age if e.age is not None else 999) - age) for e in pool)
                best_age = [
                    e for e in pool
                    if abs((e.age if e.age is not None else 999) - age) == min_diff
                ]
                return chooser.choice(
                    self._prefer_asian_if_needed(best_age, prefer_asian=prefer_asian)
                )
            return chooser.choice(
                self._prefer_asian_if_needed(candidates, prefer_asian=prefer_asian)
            )

        # 3. 题材硬门槛：显式传了题材却库里一张都不命中（如 horror 没有专用立绘），
        #    直接返回 None 走定制生图，不拿别的题材硬凑。
        valid_genres = {"realistic", "romance", "healing", "angst", "uplift",
                        "suspense", "horror", "fantasy"}
        if norm_genre in valid_genres and not any(
            norm_genre in (e.tags or {}).get("genres", []) for e in candidates
        ):
            return None

        # 3.5 画风族硬门槛（阶段二）：补齐 100 张同族立绘后开启，异族一律不进候选。
        #     阶段一 ART_FAMILY_STRICT=False，仅靠 score_entry 的强加分优先同族。
        if self.ART_FAMILY_STRICT and art_family:
            fam_pool = [e for e in candidates
                        if (e.tags or {}).get("art_family") == art_family]
            if not fam_pool:
                return None
            candidates = fam_pool

        # 4. 综合打分：题材/风格/人设主导，年龄只作接近度加分，不硬筛。
        #    年龄差 > 30 岁视为明显不合适，排除（避免给小孩配老人立绘）。
        pool = [e for e in candidates
                if age is None or e.age is None or abs(e.age - age) <= 30]
        if not pool:
            return None
        scored = [
            (*self._score_breakdown(
                e,
                genre=norm_genre or genre,
                style=style,
                appearance=appearance,
                personality=personality,
                age=age,
                art_family=art_family,
            ), e)
            for e in pool
        ]
        best_total = max(item[0] for item in scored)
        if best_total < self._MIN_SCORE:
            return None

        # 先锁定最佳结构层（画风族/题材/风格），避免为了多样化退化成异题材或把古风退化成现代
        best_structural = max(item[1] for item in scored)
        struct_pool = [item for item in scored if item[1] == best_structural]

        best_in_struct = max(item[0] for item in struct_pool)
        best_specific = max(item[2] for item in struct_pool)
        best_identity = max(item[3] for item in struct_pool)
        min_specific = min(item[2] for item in struct_pool)
        query_word_count = len(self._words(personality)) + len(self._words(appearance))

        is_clear_match = (
            best_identity > 0
            or best_specific >= self._CLEAR_SPECIFIC_SCORE
            or (
                best_specific >= 1
                and query_word_count <= 2
                and best_specific > min_specific
                and sum(1 for item in struct_pool if item[2] == best_specific) <= 2
            )
        )

        if is_clear_match:
            top = [entry for total, _, _, _, _, entry in struct_pool if total == best_in_struct]
            return chooser.choice(self._prefer_asian_if_needed(top, prefer_asian=prefer_asian))

        # 限定不明显：在同结构层内取合理年龄窗的合格候选池近似等概率随机抽样
        best_age_bonus = max(item[4] for item in struct_pool)
        broad_pool = [
            entry
            for _, _, _, _, age_bonus, entry in struct_pool
            if age_bonus >= max(0, best_age_bonus - 1)
        ]
        if age is not None:
            if age >= 18:
                adult_pool = [e for e in broad_pool if e.age is None or e.age >= 18]
                if adult_pool:
                    broad_pool = adult_pool
            elif age <= 14:
                minor_pool = [e for e in broad_pool if e.age is not None and e.age <= 17]
                if minor_pool:
                    broad_pool = minor_pool
        broad_pool = self._prefer_asian_if_needed(broad_pool, prefer_asian=prefer_asian)
        return chooser.choice(broad_pool)

    def get_by_filename(
        self,
        filename: str,
        *,
        genre: str | None = None,
        enforce_age: bool = False,
        age: int | None = None,
        appearance: str = "",
        personality: str = "",
    ) -> PortraitEntry | None:
        """按文件名取回立绘条目，供已定妆角色跨章复用同一张图；传入 genre / enforce_age 时校验硬隔离。"""
        if not filename:
            return None
        entry = next((e for e in self.entries if e.filename == filename), None)
        if entry is None:
            return None
        if genre is not None and not self.is_allowed_for_genre(entry, genre):
            return None
        if enforce_age and not self.is_allowed_for_age(
            entry, age=age, appearance=appearance, personality=personality
        ):
            return None
        return entry

    def __len__(self) -> int:
        return len(self.entries)


def resolve_allowed_portrait_by_filename(
    portrait_library: Any,
    filename: str,
    genre: str | None = "",
    *,
    enforce_age: bool = False,
    age: int | None = None,
    appearance: str = "",
    personality: str = "",
) -> PortraitEntry | None:
    """按文件名复用立绘时的统一硬隔离校验（兼容测试桩对象）。"""
    if portrait_library is None or not filename:
        return None
    target_genre = genre or ""
    try:
        return portrait_library.get_by_filename(
            filename,
            genre=target_genre,
            enforce_age=enforce_age,
            age=age,
            appearance=appearance,
            personality=personality,
        )
    except TypeError:
        try:
            entry = portrait_library.get_by_filename(filename, genre=target_genre)
        except TypeError:
            entry = portrait_library.get_by_filename(filename)
            is_allowed = getattr(portrait_library, "is_allowed_for_genre", None)
            if entry is not None and callable(is_allowed) and not is_allowed(entry, target_genre):
                return None
        if enforce_age and entry is not None:
            is_age_allowed = getattr(portrait_library, "is_allowed_for_age", None)
            if callable(is_age_allowed) and not is_age_allowed(
                entry, age=age, appearance=appearance, personality=personality
            ):
                return None
        return entry
