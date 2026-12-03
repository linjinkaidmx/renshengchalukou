"""跨模块公共文本、命名与出处溯源工具。

合并自原 text_guards.py、protagonist_name.py 与 source_trace.py：
- 过滤大模型 <think> 思考标签、Markdown 章节标题、创作方案外泄与第一人称归一化
- 主角及配角中文姓名确定性生成与占位称谓检测
- 知乎出处 URL 校验与公开溯源卡片生成
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Collection
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from app.modules.story.models import Ledger

# ---------------------------------------------------------------------------
# 正文纯净度守卫（原 text_guards.py）
# ---------------------------------------------------------------------------

_THINK_BLOCK_RE = re.compile(r"<think\b[^>]*>.*?</think>", flags=re.DOTALL | re.IGNORECASE)
_THINK_OPEN_TAG = "<think>"
_THINK_CLOSE_TAG = "</think>"

_MD_HEADING_LINE_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*$")
_OUTLINE_STRONG_RE = re.compile(
    r"(?:^|\n)\s*(?:#{1,6}\s*)?"
    r"(?:言情|悬疑|现实|治愈|虐心|恐怖|玄幻|逆袭)?(?:小说)?(?:创作方案|写作方案|写作大纲|章纲|创作思路|分章方案|故事规划)"
    r"|(?:^|\n)\s*#{1,6}\s*[一二三四五六七八九十\d]+[、.．]\s*(?:章节定位|情感基调|开场事件|情节推进|人物与语言|明确弃用|本章结束|核心冲突|伏笔)"
    r"|(?:^|\n)\s*(?:###?\s*)?(?:一|二|三|四|五|六)[、.．]\s*(?:章节定位与情感基调|开场事件设计|本章情节推进|人物与语言要点|明确弃用的素材|本章结束时读者应获得的信号)"
    r"|本章结束时读者应获得的信号|明确弃用的素材|核心现实理由[:：]|写前决策[:：]"
)
_OUTLINE_SECTION_RE = re.compile(
    r"^\s*(?:#{1,6}\s+|\*\*)(?:第[一二三四五六七八九十\d]+段[:：]|"
    r"[一二三四五六七八九十\d]+[、.．]\s*(?:定位|基调|事件|情节|人物|素材|伏笔|信号|冲突)|"
    r"伏笔[一二三四\d]+[（(]|互怼尺度[:：]|这个理由的好处是[:：])",
    flags=re.MULTILINE,
)
_MD_BULLET_BOLD_RE = re.compile(r"^\s*[-*]\s+\*\*[^*\n]{2,24}\*\*[：:]", flags=re.MULTILINE)


def strip_think_tags(text: str) -> str:
    """移除模型输出中夹带的 <think>...</think> 或孤立残余思考标签。"""
    cleaned = _THINK_BLOCK_RE.sub("", text or "")
    lowered = cleaned.lower()
    if _THINK_CLOSE_TAG in lowered and _THINK_OPEN_TAG not in lowered:
        idx = lowered.find(_THINK_CLOSE_TAG)
        cleaned = cleaned[idx + len(_THINK_CLOSE_TAG):]
    elif _THINK_OPEN_TAG in cleaned.lower():
        idx = cleaned.lower().find(_THINK_OPEN_TAG)
        cleaned = cleaned[:idx]
    return cleaned.strip()


def strip_leading_markdown_heading(text: str) -> str:
    """若正文首行仅多出了一行 Markdown 章节标题（如 '# 第一章 忙'），剥离标题保留正文。"""
    raw = (text or "").replace("\r\n", "\n").lstrip()
    lines = raw.split("\n")
    if lines and _MD_HEADING_LINE_RE.match(lines[0]):
        rest = "\n".join(lines[1:]).lstrip("\n")
        if rest:
            return rest
    return (text or "").strip()


def looks_like_planning_outline(text: str) -> bool:
    """判断输出是否为创作方案/章纲/分析文档，而非可以直接给玩家阅读的小说正文。"""
    sample = strip_think_tags(text)
    if not sample:
        return False
    if _OUTLINE_STRONG_RE.search(sample):
        return True
    md_headings = [line for line in sample.splitlines() if _MD_HEADING_LINE_RE.match(line)]
    if len(md_headings) >= 2:
        return True
    section_hits = len(_OUTLINE_SECTION_RE.findall(sample))
    bullet_hits = len(_MD_BULLET_BOLD_RE.findall(sample))
    if section_hits >= 2:
        return True
    if (md_headings or section_hits >= 1) and bullet_hits >= 2:
        return True
    if bullet_hits >= 4:
        return True
    return False


def sanitize_story_prose(text: str) -> str:
    """清洗模型正文中的思考标签、误带的首行 Markdown 标题，以及引号外漏出的第一人称代词。"""
    cleaned = strip_think_tags(text)
    if not looks_like_planning_outline(cleaned):
        cleaned = strip_leading_markdown_heading(cleaned)
    return normalize_narration_second_person(cleaned).strip()


_QUOTED_DIALOGUE_SPAN_RE = re.compile(r'“[^”\n]*”|「[^」\n]*」|『[^』\n]*』|"[^"\n]*"')
_IDIOM_PROTECT_RE = re.compile(
    r"(?:唯我独尊|舍我其谁|我行我素|你追我赶|你推我搡|你一言我一语|你死我活|你争我夺|你来我往|卿卿我我|你我之间|你我他|"
    r"自我|忘我|无我|物我|敌我|本我|超我|故我|你我)"
)
_MARKER_LINE_RE = re.compile(r"^\s*(?:---PAGE---|---SCENE:[^-\n][^\n]*---)\s*$")
_FIRST_PERSON_PROSE_RE = re.compile(r"我自己|我们|咱们|俺们|我的|我|俺")
_FIRST_PERSON_MAP = {
    "我自己": "你自己",
    "我们": "你们",
    "咱们": "你们",
    "俺们": "你们",
    "我的": "你的",
    "我": "你",
    "俺": "你",
}


def _convert_prose_chunk_second_person(chunk: str) -> str:
    if not chunk or ("我" not in chunk and "咱" not in chunk and "俺" not in chunk):
        return chunk
    protected: list[str] = []

    def _stash(match: re.Match[str]) -> str:
        idx = len(protected)
        protected.append(match.group(0))
        return f"\x00P{idx}\x00"

    masked = _IDIOM_PROTECT_RE.sub(_stash, chunk)
    converted = _FIRST_PERSON_PROSE_RE.sub(lambda m: _FIRST_PERSON_MAP.get(m.group(0), m.group(0)), masked)
    for idx, token in enumerate(protected):
        converted = converted.replace(f"\x00P{idx}\x00", token)
    return converted


def normalize_narration_second_person(text: str) -> str:
    """将引号外叙述/心理/动作描写中漏出的「我/我的/我们」归一化为「你/你的/你们」，100% 保留引号内对白原貌。"""
    src = str(text or "")
    if not src or ("我" not in src and "咱" not in src and "俺" not in src):
        return src

    lines = src.split("\n")
    out_lines: list[str] = []
    for line in lines:
        if not line or _MARKER_LINE_RE.match(line):
            out_lines.append(line)
            continue
        if "我" not in line and "咱" not in line and "俺" not in line:
            out_lines.append(line)
            continue
        parts: list[str] = []
        cursor = 0
        for qm in _QUOTED_DIALOGUE_SPAN_RE.finditer(line):
            if qm.start() > cursor:
                parts.append(_convert_prose_chunk_second_person(line[cursor : qm.start()]))
            parts.append(qm.group(0))
            cursor = qm.end()
        if cursor < len(line):
            parts.append(_convert_prose_chunk_second_person(line[cursor:]))
        out_lines.append("".join(parts))
    return "\n".join(out_lines)


def clean_markdown_title(text: str) -> str:
    """清理标题误带的 Markdown '#' 前缀与加粗星号。"""
    cleaned = strip_think_tags(text)
    cleaned = re.sub(r"^\s*#{1,6}\s*", "", cleaned)
    cleaned = cleaned.replace("**", "").strip()
    return cleaned


class ThinkTagStreamFilter:
    """流式增量过滤器：跨分片剥离 <think>...</think>，不让思考标签半截漏出。"""

    def __init__(self) -> None:
        self._buf = ""
        self._in_think = False

    def feed(self, chunk: str) -> str:
        if not chunk:
            return ""
        self._buf += chunk
        out: list[str] = []
        while self._buf:
            low = self._buf.lower()
            if self._in_think:
                end_idx = low.find(_THINK_CLOSE_TAG)
                if end_idx >= 0:
                    self._buf = self._buf[end_idx + len(_THINK_CLOSE_TAG):]
                    self._in_think = False
                    if not out:
                        self._buf = self._buf.lstrip("\r\n")
                    continue
                keep = len(_THINK_CLOSE_TAG) - 1
                if len(self._buf) > keep:
                    self._buf = self._buf[-keep:]
                break
            start_idx = low.find(_THINK_OPEN_TAG)
            if start_idx >= 0:
                if start_idx > 0:
                    out.append(self._buf[:start_idx])
                self._buf = self._buf[start_idx + len(_THINK_OPEN_TAG):]
                self._in_think = True
                continue
            hold = 0
            max_check = min(len(low), len(_THINK_OPEN_TAG) - 1)
            for k in range(max_check, 0, -1):
                if _THINK_OPEN_TAG.startswith(low[-k:]):
                    hold = k
                    break
            if hold:
                if len(self._buf) > hold:
                    out.append(self._buf[:-hold])
                    self._buf = self._buf[-hold:]
                break
            out.append(self._buf)
            self._buf = ""
        return "".join(out)

    def flush(self) -> str:
        if self._in_think:
            self._buf = ""
            return ""
        rem = self._buf
        self._buf = ""
        return rem


# ---------------------------------------------------------------------------
# 主角与配角命名工具（原 protagonist_name.py）
# ---------------------------------------------------------------------------

_NAMES: tuple[str, ...] = (
    "林舟", "苏晚", "陈默", "江屿", "沈知", "顾言", "许清", "陆行", "温书", "宋临",
    "叶深", "周叙", "唐予", "何砚", "梁栖", "孟川", "谢临", "韩枝", "罗铮", "吴桐",
    "郑遥", "孙澈", "方觉", "白桦", "程野", "江迟", "林越", "许墨", "顾盼", "沈舟",
    "苏禾", "陈屿", "周明", "叶宁", "陆沉", "温言", "宋辞", "唐舟", "何川", "梁月",
)

_FEMALE_CHAR_NAMES: tuple[str, ...] = (
    "许知意", "林微", "沈清禾", "周南音", "陈安然", "唐映雪", "江语宁", "宋明舒",
    "程夏至", "方初晴", "叶听白", "姜可颂", "陆星遥", "顾思源", "谢云舒", "裴知暖",
    "秦思若", "白露", "夏知秋", "苏念安", "温浅", "何清越", "贺初霁", "钟意",
)
_MALE_CHAR_NAMES: tuple[str, ...] = (
    "陆则衍", "顾清晏", "陈景澄", "周予安", "沈怀川", "唐叙言", "林致远", "宋知礼",
    "江砚白", "程嘉树", "方闻", "叶时安", "谢明朗", "姜澈", "秦风", "裴景行",
    "白牧", "夏长青", "贺迟", "钟岳", "苏远", "韩凛", "徐行舟", "孟泽",
)

_PLACEHOLDER_EXACT_NAMES = frozenset({
    "", "你", "我", "他", "她", "它", "对方", "自己", "大家", "众人", "别人", "旁人",
    "陌生人", "路人", "神秘人", "未知", "人物", "匿名",
    "同事", "前同事", "老板", "店老板", "书店老板", "旧书店老板", "主管", "部门主管",
    "领导", "经理", "总监", "合伙人", "HR", "人事", "房东", "前任", "前男友", "前女友",
    "对象", "伴侣", "老同学", "同学", "闺蜜", "室友", "朋友", "邻居", "老保安", "保安",
    "老住户", "住户", "物业", "民警", "警察", "辅导员", "班主任", "老师", "客户",
    "医生", "护士", "司机", "前台", "客服", "店员", "服务员", "值日生",
    "男生", "女生", "别班男生", "别班女生", "同校男生", "同校女生",
    "男子", "女子", "青年", "老人", "大叔", "阿姨", "师兄", "师姐", "学长", "学姐", "学弟", "学妹",
    "妻子", "丈夫", "男友", "女友", "母亲", "父亲", "妈妈", "爸爸", "家人",
})
_PLACEHOLDER_SUFFIX_RE = re.compile(
    r"(?:同事|老板|房东|男生|女生|男子|女子|陌生人|路人|邻居|住户|保安|客户|对象|前任|店员|服务员|司机|室友|闺蜜|同学)$"
)
_COMMON_SURNAMES = frozenset(
    "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜戚谢邹喻"
    "柏水窦章云苏潘葛奚范彭郎鲁韦昌马苗凤花方俞任袁柳鲍史唐费廉岑薛雷贺倪汤"
    "滕殷罗毕郝邬安常乐于时傅皮卞齐康伍余元卜顾孟平黄和穆萧尹姚邵湛汪祁毛禹"
    "狄米贝明臧计伏成戴谈宋茅庞熊纪舒屈项祝董梁杜阮蓝闵席季麻强贾路娄危江童"
    "颜郭梅盛林刁钟徐邱骆高夏蔡田樊胡凌霍虞万支柯管卢莫经房裘缪解应宗丁宣邓"
    "郁单杭洪包诸左石崔吉钮龚程裴陆荣翁荀羊惠甄曲封芮储靳松井段富乌焦巴弓牧"
    "谷车侯全班秋仲宫宁仇甘厉祖武符刘景詹龙叶幸司黎薄印宿白怀蒲索赖卓屠蒙池"
    "乔阴闻辛党翟谭贡劳姬申桑桂牛边燕尚温庄晏柴瞿阎连艾鱼容向古易慎戈廖衡步"
    "都耿满弘匡国文寇冷简饶空曾沙关游竺权盖桓公楚商迟涂练端楼"
)
_COMPOUND_SURNAMES = (
    "欧阳", "司马", "诸葛", "夏侯", "上官", "慕容", "南宫", "东方", "皇甫", "令狐", "闻人",
)
_KINSHIP_OR_ROLE_ALIAS_RE = re.compile(
    r"^(?:[你我他她它的]|老|小|大)|(?:妈|爸|母|父|爹|娘|爷|奶|姥|叔|伯|姑|姨|舅|婶|兄|弟|姐|妹|哥|嫂|婆|公|总|长|师|生|员)$"
)
_FEMALE_HINT_WORDS_RE = re.compile(r"(?:女|姐|妹|妈|母|妻|嫂|姑|姨|娘|闺蜜|女友|前女友|学姐|学妹|女生|女子|她)")
_MALE_HINT_WORDS_RE = re.compile(r"(?:男|兄|弟|哥|叔|爸|父|夫|爷|大叔|男友|前男友|学长|学弟|男生|男子|保安|他)")


def is_placeholder_character_name(name: str | None) -> bool:
    """判断名字是否属于代词或职业/关系占位称谓（如 她/他/前同事/旧书店老板/对象）。"""
    t = str(name or "").strip()
    if not t:
        return True
    if t.startswith(("pronoun:", "role:")):
        return True
    if t in _PLACEHOLDER_EXACT_NAMES:
        return True
    if len(t) >= 2 and _PLACEHOLDER_SUFFIX_RE.search(t):
        return True
    return False


def is_likely_personal_name(name: str | None) -> bool:
    """判断字符串是否像真实 2~4 字中文人名（而非「你妈/他/同事/管理员」等亲属称谓或代词）。"""
    t = str(name or "").strip()
    if len(t) < 2 or len(t) > 4:
        return False
    if is_placeholder_character_name(t):
        return False
    if _KINSHIP_OR_ROLE_ALIAS_RE.search(t):
        return False
    if any(t.startswith(cs) for cs in _COMPOUND_SURNAMES):
        return True
    return t[0] in _COMMON_SURNAMES


def pick_character_name(
    *,
    seed: str = "",
    gender_hint: str = "",
    existing_names: Collection[str] = (),
) -> str:
    """为无名/泛称配角确定性分配一个自然真实的中文姓名，避开重名与泛称，并严格匹配性别。"""
    used = {str(n).strip() for n in existing_names if str(n or "").strip()}
    hint = str(gender_hint or "").strip()
    tokens = {tok.lower() for tok in re.split(r"[\s,/|]+", hint) if tok}
    explicit_f = bool(tokens & {"女", "f", "female", "woman", "girl", "她"})
    explicit_m = bool(tokens & {"男", "m", "male", "man", "boy", "他"})
    if explicit_f and not explicit_m:
        is_f, is_m = True, False
    elif explicit_m and not explicit_f:
        is_f, is_m = False, True
    else:
        is_f = bool(_FEMALE_HINT_WORDS_RE.search(hint))
        is_m = bool(_MALE_HINT_WORDS_RE.search(hint))

    if is_f and not is_m:
        primary: tuple[str, ...] = _FEMALE_CHAR_NAMES
        fallback: tuple[str, ...] = _MALE_CHAR_NAMES
    elif is_m and not is_f:
        primary = _MALE_CHAR_NAMES
        fallback = _FEMALE_CHAR_NAMES
    else:
        primary = tuple(item for pair in zip(_FEMALE_CHAR_NAMES, _MALE_CHAR_NAMES) for item in pair)
        fallback = ()

    digest = hashlib.sha256((seed or "char-default").encode("utf-8")).digest()
    start = int.from_bytes(digest[:8], "big") % len(primary)
    for offset in range(len(primary)):
        cand = primary[(start + offset) % len(primary)]
        if cand not in used:
            return cand
    for cand in fallback:
        if cand not in used:
            return cand
    return primary[start]


def ensure_ledger_persons_named(
    ledger: "Ledger",
    *,
    seed_prefix: str = "",
    narrative: str = "",
) -> bool:
    """将账本中误用为「她/他/前同事/对象/旧书店老板」等占位名的配角替换为真实中文姓名，并把原称谓保留到 aliases。"""
    changed = False
    used: set[str] = set()
    for p in ledger.persons:
        nm = (p.name or "").strip()
        if nm and not is_placeholder_character_name(nm):
            used.add(nm)
    non_protag = [p for p in ledger.persons if type(p).normalized_role(p.role) != "protagonist"]
    sole_npc_gender = ""
    if len(non_protag) == 1 and narrative:
        has_she = bool(re.search(r"她(?![们俩])", narrative))
        has_he = bool(re.search(r"他(?![们俩])", narrative))
        if has_she and not has_he:
            sole_npc_gender = "女"
        elif has_he and not has_she:
            sole_npc_gender = "男"

    for p in non_protag:
        old_name = (p.name or "").strip()
        if not is_placeholder_character_name(old_name):
            continue
        cur_gender = (p.gender or "").strip()
        explicit_gender_hint = cur_gender or (sole_npc_gender if len(non_protag) == 1 else "")
        hint = " ".join(x for x in (explicit_gender_hint, old_name, p.identity, p.identity_hint) if x)
        real_name = pick_character_name(
            seed=f"{seed_prefix}:{p.person_id}:{old_name}",
            gender_hint=hint,
            existing_names=used,
        )
        used.add(real_name)
        if old_name and old_name not in p.aliases:
            p.aliases.append(old_name)
        if not cur_gender:
            if old_name in ("她", "他"):
                p.gender = "女" if old_name == "她" else "男"
            elif explicit_gender_hint in ("女", "男"):
                p.gender = explicit_gender_hint
            elif _FEMALE_HINT_WORDS_RE.search(hint) and not _MALE_HINT_WORDS_RE.search(hint):
                p.gender = "女"
            elif _MALE_HINT_WORDS_RE.search(hint) and not _FEMALE_HINT_WORDS_RE.search(hint):
                p.gender = "男"
        if not (p.identity or "").strip() and old_name not in ("她", "他", ""):
            p.identity = old_name
        p.name = real_name
        changed = True
    return changed


def pick_protagonist_name(*, hint: dict[str, str] | None = None, seed: str = "") -> str:
    """玩家给了名字就用它，否则按 seed 确定性取一个，同 seed 恒定、不同 seed 分散。"""
    custom = (hint or {}).get("name", "")
    if custom and custom.strip():
        return custom.strip()[:16]
    digest = hashlib.sha256((seed or "rensheng-default").encode("utf-8")).digest()
    return _NAMES[int.from_bytes(digest[:8], "big") % len(_NAMES)]


# ---------------------------------------------------------------------------
# 出处溯源（原 source_trace.py）
# ---------------------------------------------------------------------------

_AI_KINDS = {"llm_generated", "llm_heuristic_fallback", "agent_knowledge"}
_QA_PATH = re.compile(r"^/question/\d+/answer/\d+/?$")
_ARTICLE_PATH = re.compile(r"^/p/\d+/?$")


def zhihu_post_url(value: str) -> str:
    """Only return an HTTPS canonical question-answer or article URL."""
    value = str(value or "").strip()
    try:
        parsed = urlsplit(value)
        if parsed.scheme != "https" or parsed.username or parsed.password:
            return ""
        if parsed.port not in (None, 443):
            return ""
        host = (parsed.hostname or "").lower()
        if host in {"www.zhihu.com", "zhihu.com"} and (
            _QA_PATH.fullmatch(parsed.path) or _ARTICLE_PATH.fullmatch(parsed.path)
        ):
            return value
        if host == "zhuanlan.zhihu.com" and _ARTICLE_PATH.fullmatch(parsed.path):
            return value
    except ValueError:
        return ""
    return ""


_BACKGROUND_SOURCES = {"live_web", "web_fallback", "web_search", "local_corpus"}


def infer_material_type(
    post: Any,
    origin_kind: str,
    *,
    material_type: str = "",
) -> str:
    """区分素材层级：知乎真实亲历 / 背景参考资料 / AI 推演续写 / 未核实。"""
    explicit = str(material_type or "").strip()
    if explicit in {"zhihu_experience", "background_info", "ai_extrapolation", "unverified"}:
        return explicit
    if origin_kind == "ai_prediction":
        return "ai_extrapolation"
    retrieval_source = str(getattr(post, "retrieval_source", "") or "").strip()
    try:
        story_signal = float(getattr(post, "story_signal", 0.0) or 0.0)
    except (TypeError, ValueError):
        story_signal = 0.0
    if origin_kind == "zhihu_post":
        if retrieval_source in {"live_web", "web_fallback", "web_search"} or story_signal < 0.35:
            return "background_info"
        return "zhihu_experience"
    if retrieval_source in _BACKGROUND_SOURCES:
        return "background_info"
    return "unverified"


def compact_borrowed_detail(value: str, *, limit: int = 80) -> str:
    cleaned = re.sub(r"\s+", " ", str(value or "")).strip(" \t\r\n—-·；;。")
    if not cleaned:
        return ""
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: max(1, limit - 1)].rstrip("，、；： ") + "…"


def source_card(
    post: Any,
    *,
    borrowed_detail: str = "",
    material_type: str = "",
) -> dict[str, Any]:
    """Convert existing RawPostItem / MaterialPack to a safe public citation."""
    sid = str(getattr(post, "content_id", "") or "")
    retrieval_source = str(getattr(post, "retrieval_source", "") or "")
    is_ai = retrieval_source in _AI_KINDS or sid.startswith("llm-")
    url = "" if is_ai else zhihu_post_url(str(getattr(post, "url", "") or ""))
    kind = "ai_prediction" if is_ai else ("zhihu_post" if url else "unverified")
    resolved_type = infer_material_type(post, kind, material_type=material_type)
    detail = compact_borrowed_detail(
        borrowed_detail or getattr(post, "borrowed_detail", "") or ""
    )
    return {
        "source_id": sid,
        "title": str(getattr(post, "title", "") or ""),
        "author_name": str(getattr(post, "author_name", "") or ""),
        "url": url,
        "retrieval_source": retrieval_source,
        "origin_kind": kind,
        "material_type": resolved_type,
        "borrowed_detail": detail,
    }


def unverified_source(sid: str) -> dict[str, Any]:
    return {
        "source_id": sid,
        "title": "",
        "author_name": "",
        "url": "",
        "retrieval_source": "",
        "origin_kind": "unverified",
        "material_type": "unverified",
        "borrowed_detail": "",
    }
