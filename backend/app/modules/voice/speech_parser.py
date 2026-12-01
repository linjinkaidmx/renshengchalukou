"""把故事分页正文按六类描写分区与跨组规则拆分，并准确标注说话人与行为主体。"""
from __future__ import annotations

from collections import Counter
import inspect
import logging
import math
import re
from dataclasses import dataclass
from typing import Any, Literal

from app.modules.story.models import Ledger, PersonRecord, SpeechSegment, StoryRun

logger = logging.getLogger(__name__)
from app.common.text_utils import (
    _COMMON_SURNAMES,
    _COMPOUND_SURNAMES,
    _FEMALE_CHAR_NAMES,
    _MALE_CHAR_NAMES,
    is_likely_personal_name,
    is_placeholder_character_name,
    pick_character_name,
)
from app.common.text_utils import normalize_narration_second_person

BeatType = Literal["dialogue", "action", "expression", "inner", "environment", "narration"]

UNKNOWN_SPEAKER_ID = "__unknown__"
UNKNOWN_SPEAKER_NAME = "???"

_UNKNOWN_STRANGER_EXACT = frozenset({
    "???", "？？？", "?", "？",
    "陌生人", "神秘人", "未知人物", "未知", "匿名",
    "黑影", "人影", "身影", "蒙面人", "来人", "来者", "那人",
    "那道黑影", "那道身影", "那道人影", "那个黑影", "那个身影", "那个人影",
    "陌生声音", "未知声音", "神秘声音", "一个声音",
    "陌生男人", "陌生女人", "陌生男子", "陌生女子",
    "黑衣人", "灰衣人", "白衣人", "青衣人", "红衣人", "斗笠人", "斗篷人",
    "矮个男人", "高个男人", "瘦高男人", "中年男人", "中年女人",
    "年轻男人", "年轻女人", "年轻男子", "年轻女子", "陌生青年", "陌生老者", "陌生老人",
})

_UNKNOWN_STRANGER_NOUN_PAT = (
    r"(?:(?:那道?|一道?|一个|这名?|那名?|一名?)\s*)?"
    r"(?:黑影|人影|身影|陌生人|神秘人|蒙面人|黑衣人|灰衣人|白衣人|青衣人|红衣人|斗笠人|斗篷人|来人|来者|"
    r"陌生(?:男人|女人|男子|女子|青年|少年|少女|老者|老人|声音|嗓音)|"
    r"(?:矮个|高个|瘦高|微胖|中年|年轻|白发|黑衣|灰衣|白衣|青衣)(?:男人|女人|男子|女子|老者|老人|道士|修士|女修|男修)|"
    r"(?:沙哑|低沉|陌生|神秘|冰冷|苍老|清冷|阴沉)的声音)"
)
_UNKNOWN_STRANGER_SUBJECT_RE = re.compile(_UNKNOWN_STRANGER_NOUN_PAT)
_UNKNOWN_STRANGER_SPEAK_NOUN_PAT = (
    r"(?:(?:那道?|一道?|一个|这名?|那名?|一名?)?"
    r"(?:黑影|人影|身影|陌生人|神秘人|蒙面人|黑衣人|灰衣人|白衣人|青衣人|红衣人|斗笠人|斗篷人|来人|来者|那人|"
    r"陌生(?:男人|女人|男子|女子|青年|少年|少女|老者|老人|声音|嗓音)|"
    r"(?:矮个|高个|瘦高|微胖|中年|年轻|白发|黑衣|灰衣|白衣|青衣)(?:男人|女人|男子|女子|老者|老人|道士|修士|女修|男修)|"
    r"(?:沙哑|低沉|陌生|神秘|冰冷|苍老|清冷|阴沉)的声音))"
)
_UNKNOWN_VOICE_VERB_PAT = r"(?:传来|响起|飘来|压低|开口|说道|说|叫了|叫道|喊道|冷笑|轻笑|问道|答道|低语)"


def _is_unknown_stranger_label(name: str | None) -> bool:
    t = str(name or "").strip()
    if not t:
        return False
    if t in _UNKNOWN_STRANGER_EXACT:
        return True
    return bool(_UNKNOWN_STRANGER_SUBJECT_RE.fullmatch(t))


def _contains_known_person_name(text: str, people: list[PersonRecord]) -> bool:
    for p in people:
        if PersonRecord.normalized_role(p.role) == "protagonist":
            continue
        for nm in _candidate_names(p):
            if nm and not is_placeholder_character_name(nm) and nm in text:
                return True
    return False


def _match_unknown_stranger_speaker(before_line: str, after_same_para: str) -> tuple[str, str] | None:
    """检测紧邻台词前/后是否以尚未具名的陌生人为主语发声，命中返回 ('__unknown__', '???')。"""
    before_tail = before_line[-48:]
    after_head = after_same_para[:48]
    before_pats = (
        rf"(?:^|[，。！？；\s”」』\"])({_UNKNOWN_STRANGER_SPEAK_NOUN_PAT})(?:[^，。！？；\n]{{0,12}}(?:，[^，。！？；\n]{{0,12}})?)?(?:{_SPEECH_VERB}|{_UNKNOWN_VOICE_VERB_PAT})\s*[：:，。]?$",
        rf"(?:^|[，。！？；\s”」』\"])({_UNKNOWN_STRANGER_SPEAK_NOUN_PAT})\s*[：:]$",
    )
    for pat in before_pats:
        for m in reversed(list(re.finditer(pat, before_tail))):
            prefix = before_tail[: m.start(1)]
            if _OBJECT_PREP_RE.search(prefix):
                continue
            return UNKNOWN_SPEAKER_ID, UNKNOWN_SPEAKER_NAME

    m_after = re.match(
        rf"^[，。！？； \t]*({_UNKNOWN_STRANGER_SPEAK_NOUN_PAT})(?:[^，。！？；\n]{{0,12}})?(?:{_SPEECH_VERB}|{_UNKNOWN_VOICE_VERB_PAT})",
        after_head,
    )
    if m_after and not _OBJECT_PREP_RE.search(after_head[: m_after.start(1)]):
        return UNKNOWN_SPEAKER_ID, UNKNOWN_SPEAKER_NAME
    return None

_SCENE_MARK_RE = re.compile(r"^\s*---SCENE:([^\-\n]{1,40})---\s*$", re.MULTILINE)
_INLINE_SCENE_MARK_RE = re.compile(r"---SCENE:([^\-\n]{1,40})---")

_QUOTED_TEXT = re.compile(
    r"“([^”]{1,500})”|「([^」]{1,500})」|『([^』]{1,500})』|\"([^\"\n]{1,500})\""
)
_BRACKET_STAGE_CUE_END_RE = re.compile(r"【([^】]{1,28})】\s*$")
_BRACKET_STAGE_CUE_HEAD_RE = re.compile(r"^【([^】]{1,28})】\s*(.+)$", re.DOTALL)
_BRACKET_ANY_RE = re.compile(r"【[^】]*】")
_SPOKEN_LEADING_PUNCT_RE = re.compile(r"^[\s，,、:：;；。]+")
_SPOKEN_CHARS_RE = re.compile(r"[\w\u4e00-\u9fff]")


def _has_spoken_dialogue(text: str | None) -> bool:
    """判断剥离所有【动作/神态】舞台提示后是否仍包含真实台词文本。"""
    without_cues = _BRACKET_ANY_RE.sub(" ", str(text or ""))
    collapsed = re.sub(r"\s+", " ", without_cues).strip()
    stripped = _SPOKEN_LEADING_PUNCT_RE.sub("", collapsed).strip()
    return bool(stripped and _SPOKEN_CHARS_RE.search(stripped))

# 移除孤立单字「回/笑/叹/叫」对普通动词（如“往回收”）的误命中；仅「回」紧跟冒号或明确动词组合才算说话动词
_SPEECH_VERB = (
    r"(?:轻声|低声|笑着|冷冷地|认真地|突然|忽然|小声|大声|无奈地|平静地|压低声音|又|接着|继续|忍不住)?"
    r"(?:叹了口气|发来消息|发消息|发来|打字|补了一条|补了一句|回答|回道|回应|回了句|回(?=\s*[：:])|"
    r"(?:回了?|说了?|答了?)一[句个]?字|"
    r"笑道|笑着说|叹道|叹息道|叫道|喊道|喊了一声|大喊|答道|说道|说了句|问了句|补了句|"
    r"(?<![听说话没未不])(?:说|问|开口|解释|反问|追问|打断|补充|安慰|催促|嘟囔|嘀咕|呢喃|回复|喃喃|感叹|低语|质问|轻笑|冷笑)道?)"
)
_OBJECT_PREP_RE = re.compile(
    r"(?:对着?|向着?|朝着?|跟着?|看着|望着|盯着|问|替|给|帮|为|告诉|提醒|安慰|哄|陪|拉着|扯着|抱住|叫|喊)$"
)
_CONTINUATION_GAP_RE = re.compile(
    rf"^[，,]?\s*(?:[他她你](?![的们俩])|又|接着|继续)[^。！？；\n]{{0,16}}[：:，,]?$"
)

# 无实义的纯说话归属谓词（前后紧贴已标注名牌的台词，如「你说。」「你问。」「林晚轻声说道：」「听见自己说：」「嘴里说出来的却是：」）
_PURE_SPEECH_TAG_RE = re.compile(
    r"^(?:(?:(?:你|[他她]|[A-Za-z\u4e00-\u9fa5]{1,5})\s*"
    r"(?:(?:突然|忽然|忍不住|又|也|却|正|刚|顺势|接着|继续|压低了?声音|"
    r"轻声|低声|小声|大声|沉声|冷声|淡淡地?|平静地?|无奈地?|认真地?|笑着|冷笑|轻笑)\s*)*"
    r"(?:听见自己(?:在)?|嘴里说出来的(?:却)?是|(?:回了?|说了?|答了?)一[句个]?字|"
    r"叹了口气|发来消息|发消息|发来|打字|补了一条|补了一句|回答|回道|回应|说了句|问了句|补了句|回了句|回"
    r"|(?:说|问|答|开口|喊|叫|提醒|解释|反问|追问|打断|补充|安慰|催促|嘟囔|嘀咕|呢喃|回复|喃喃|感叹|低语|质问)道?))|"
    r"(?:听见自己(?:在)?|嘴里说出来的(?:却)?是|(?:回了?|说了?|答了?)一[句个]?字|又(?:补充|补|问|答|回|说)道?|接着(?:补充|补|问|答|回|说)道?|"
    r"轻声说|低声问|小声说|笑着说|叹了口气说)道?)"
    r"[：:，,。！？!?]*$"
)

_NON_SPEAKER_NOUNS = {
    "自己", "对方", "别人", "旁人", "众人", "大家", "他们", "她们", "你们", "我们",
    "手机", "屏幕", "微信", "电话", "消息", "短信", "语音", "广播", "系统", "声音",
    "纸条", "信封", "照片", "窗户", "房门", "走廊", "外面", "里头", "里面", "那头",
    "朋友", "同学", "同事", "路人", "心里", "心中", "心头", "脸上", "嘴里", "耳边",
    "其实", "但是", "然而", "随后", "接着", "然后", "忽然", "突然", "只是", "最后",
}

_SPEAKER_MANNER_MOD = (
    r"(?:压低了?声音|轻声|低声|小声|大声|沉声|冷声|温声|柔声|"
    r"笑着|冷笑|轻笑|苦笑|微笑|笑一声|冷哼|"
    r"冷冷地?|平静地?|淡淡地?|无奈地?|认真地?|轻轻地?|缓缓地?|默默地?|"
    r"急忙|连忙|赶忙|顺势|接着|继续|压低声|点点头|摇摇头)"
)
_STRIP_MANNER_SUFFIX_RE = re.compile(
    r"(?:压低了?声音|轻声|低声|小声|大声|沉声|冷声|温声|柔声|"
    r"笑着|冷笑|轻笑|苦笑|微笑|淡淡地?|平静地?|无奈地?|认真地?|"
    r"急忙|连忙|赶忙|缓缓|默默|突然|忽然|顺势|接着|继续|又|也|却|正|刚)+$"
)
_NON_SPEAKER_PREFIXES = (
    "你的", "我的", "他的", "她的", "它的",
    "你们", "我们", "他们", "她们", "它们", "咱们",
    "这个", "那个", "这样", "那样",
    "众人", "大家", "别人", "旁人", "对方", "自己",
    "两人", "三人", "几人", "几个", "两个", "有的",
    "没有", "不是", "真是", "实在", "忽然", "突然",
)
_POSSESSIVE_BODY_GUARD = (
    r"(?![的们俩]|妈|爸|姐|弟|哥|爷|奶|叔|姨|姑|伯|妻|夫|手机|口袋|手里|手心|眼里|心里|心头|脸上|嘴角|耳边|脚边|脚步|心跳|呼吸|名字|视线|目光|声音|书包)"
)
_CLAUSE_SUBJECT_GUARD = r"(?![的们俩]|妈|爸|姐|弟|哥|爷|奶|叔|姨|姑|伯|妻|夫|手机|书包|口袋)"

_INLINE_AFTER_CITATION_RE = re.compile(
    r"^(?:这?几个字|这两个字|那几个字|几个字|两个字|三个字|四个字|字样|的意思|这句|那句)"
)
_OPEN_DELIM_CHARS = ("", " ", "\t", "\r", "\n", "。", "！", "？", "!", "?", "…", "：", ":", "”", "’", "」", "』", "）", "】")
_FOLLOWUP_MSG_RE = re.compile(r"^(?:又|接着|紧跟着|随后).{0,8}(?:补了?一[条句]|回了一[条句]|发来|说道|问)")
_DEVICE_PING_RE = re.compile(r"(?:手机(?:又)?震了?一下|屏幕(?:又)?亮了|弹出一条)")

_SENTENCE_SPLIT_RE = re.compile(r"[^。！？!?…\n]+(?:[。！？!?…]+[”’」』】）)]*|$)")
_CLAUSE_SPLIT_RE = re.compile(r"[^，；,;]+(?:[，；,;]+|$)")

# 六分法规则词表（环境 / 心理 / 神态 / 动作 / 旁白）
_ENV_HINT_RE = re.compile(
    r"(?:天色|天气|晴空|放晴|阴沉|阳光|微光|日光|月光|星光|晨光|暮色|夜色|黄昏|傍晚|清晨|午后|深夜|半夜|凌晨|"
    r"下着雨|小雨|大雨|暴雨|细雨|雨点|雨水|雪花|落雪|大雪|起风|寒风|夜风|晚风|风吹|浓雾|薄雾|"
    r"空气里|风里|窗外|门外|院子里|楼道里|灯光|路灯|台灯|白炽灯|霓虹|树影|蝉鸣|温度|气温|暖气|冷气)"
)
_HAS_PERSON_RE = re.compile(
    r"(?:你|我|他|她|他们|她们|你们|我们|大家|众人|两人|三人|几人)(?![的们俩])"
)
_PERSONAL_SUBJECT_START_RE = re.compile(
    r"^(?:你|他|她|我|他们|她们|你们|我们|大家|众人|两人|三人|后来|[A-Za-z\u4e00-\u9fa5]{2,4})"
    r"(?:却|只|又|正|刚|已经|缓缓|默默|突然|连忙|顺手)?"
    r"(?:说|问|笑|看|盯|望|推|拉|走|跑|站|坐|拿|伸|抬|低|转|皱|咬|抿|攥|握|心|觉|想|沿)"
)
_INNER_RE = re.compile(
    r"(?:心里|心头|心中|心底|内心|脑海|念头|思绪|心想|暗想|暗自|心里想|忽然想|想起来|想起|意识到|恍然|"
    r"当时.{0,4}表情|什么表情|"
    r"心一沉|心头一紧|心慌|心虚|鼻酸|愧疚|委屈|怀疑|犹豫|后悔|盘算|"
    r"觉察到|暗道|觉得|猜想|忍不住想|莫名有点|松了口气|咯噔|糟了)"
)
_EXPRESSION_RE = re.compile(
    r"(?:皱了?皱?眉|挑了?挑?眉|扬眉|蹙眉|眯眼|瞪大|瞪了|盯住|盯着|盯了|望向|看了一眼|瞥了|扫过|"
    r"目光|眼神|视线|脸色|神色|神情|表情|嘴角|唇角|微笑|轻笑|冷笑|苦笑|嗤笑|笑了笑|笑了一声|"
    r"抿了?抿?唇|抿紧嘴|咬唇|叹了口气|深吸一口气|面无表情|面不改色|耳根|脸颊发烫|泛红|头也没抬|头也不抬)"
)
_ACTION_RE = re.compile(
    r"(?:伸手|抬手|摆手|摆了?摆手|挥手|收手|点头|点了?点头|摇头|摇了?摇头|低头|抬头|垂头|仰头|抬眼|抬眸|偏过头|转过头|转身|回头|侧身|站起|起身|坐下|蹲下|"
    r"顿了顿|怔了?怔|愣了?愣|按灭|"
    r"推开|拉开|关上|合上|拧开|敲了?敲|叩了?叩|拍了?拍|按住|按下|咬着|叼着|含着|捏着|握着|攥紧|攥住|握紧|握住|拉住|扶住|打断|"
    r"撑开|收拢|扛起|一扛|背起|追上|赶上|举着|拎着|提着|"
    r"把[^，。！？\n]{1,10}(?:搁|放|摆|推|递|拿|接|端|拎|提|收|塞|抽|掏)|"
    r"拿起|端起|放下|接过|递过|抽出|抽过|掏出|拿出|翻开|收起|放回|塞进|一塞|抓起|拽住|扯住|"
    r"走过去|走近|走开|迈步|跑过去|停下脚步|停在半空|停下|退后|靠在|指着|点开|划开|挂断|拨通|推门|出门|进门|看了眼)"
)
_SCENE_CROWD_RE = re.compile(
    r"^(?:走廊|教室|楼道|操场|窗外|门外|院子里|大街上|街对面|远处|楼下).{0,14}(?:有人|没人|一群|几个|同学们|值日生|路人)"
)
_STANDALONE_GAZE_RE = re.compile(
    r"^(?:你|他|她|[\u4e00-\u9fa5]{2,4})(?:正|静静地?|默默地?)?(?:看着|望着|盯着)(?:你|他|她|[\u4e00-\u9fa5]{1,4})[。！？!?\s]*$"
)

_FEMALE_HINT_RE = re.compile(
    r"(?:女生|女孩|少女|女子|女人|女性|女士|女修|女声|女友|前女友|闺蜜|学姐|学妹|师姐|师妹|女主|太太|妻子|老婆|媳妇|姑娘|小姐|"
    r"奶奶|外婆|姥姥|阿婆|老妇|老太太|婆婆|大妈|大娘|阿姨|母亲|妈妈|姐姐|妹妹|表姐|表妹|嫂子|姑姑|闺女|她)"
)
_MALE_HINT_RE = re.compile(
    r"(?:男生|男孩|少年|男子|男人|男性|男士|男修|男声|绅士|男友|前男友|学长|学弟|师兄|师弟|男主|先生|丈夫|老公|小伙|"
    r"爷爷|外公|姥爷|阿公|老汉|老头|老翁|大爷|大叔|叔叔|大伯|伯伯|舅舅|父亲|爸爸|哥哥|弟弟|表哥|表弟|他)"
)
_POSSESSIVE_VOICE_PAT = r"(?:声音|嗓音|语气|话音|笑声)"

_FEMALE_GENDER_TOKENS = frozenset({"女", "女性", "女生", "女声", "女主", "f", "female", "woman", "girl"})
_MALE_GENDER_TOKENS = frozenset({"男", "男性", "男生", "男声", "男主", "m", "male", "man", "boy"})
_NEUTRAL_GENDER_TOKENS = frozenset({"neutral", "中性", "none", "unknown", "未知", "不指定", ""})


def _normalize_speaker_gender(raw: str | None) -> Literal["female", "male", "neutral"] | None:
    text = str(raw or "").strip()
    if not text:
        return None
    low = text.lower()
    if low in _NEUTRAL_GENDER_TOKENS:
        return "neutral" if low in ("neutral", "中性") else None
    if low in _FEMALE_GENDER_TOKENS or _FEMALE_HINT_RE.search(text):
        return "male" if low in _MALE_GENDER_TOKENS else "female"
    if low in _MALE_GENDER_TOKENS or _MALE_HINT_RE.search(text):
        return "male"
    return None


def _infer_gender_from_narrative(name: str, text: str) -> Literal["female", "male"] | None:
    clean_name = (name or "").strip()
    if not clean_name or len(clean_name) < 2 or not text:
        return None
    prose = _QUOTED_TEXT.sub(" ", text)
    f_hits = 0
    m_hits = 0
    for raw_para in re.split(r"\n+", prose):
        para = raw_para.strip()
        if not para or clean_name not in para:
            continue
        sents = [s.strip() for s in re.split(r"[。！？!?…]+", para) if s.strip()]
        for idx, sent in enumerate(sents):
            if clean_name not in sent:
                continue
            pos = sent.find(clean_name)
            same_tail = sent[pos + len(clean_name) :]
            # 只检查紧跟角色名后的叙述分句（及紧邻下一句若未切出新名字）
            local_text = same_tail
            if idx + 1 < len(sents) and not re.match(r"^(?:[\u4e00-\u9fa5]{2,4}(?:说|问|笑|看|走|站在|在|把))", sents[idx + 1]):
                # 排除含明显其他称谓的相邻句（如“妈妈在厨房喊你”）
                if not re.search(r"(?:妈妈|母亲|父亲|爸爸|奶奶|爷爷|姐姐|妹妹|哥哥|弟弟|老师|老板)", sents[idx + 1]):
                    local_text = f"{same_tail} {sents[idx + 1]}"
            f_hits += len(re.findall(r"她(?![的们俩])|她的|女士|姑娘|女友|妻子|女儿|母亲|妈妈|婆婆|阿婆|老妇|闺蜜", local_text))
            m_hits += len(re.findall(r"他(?![的们俩])|他的|先生|男士|男友|丈夫|儿子|父亲|爸爸|大爷|老汉|大叔", local_text))
    if f_hits >= 1 and m_hits == 0:
        return "female"
    if m_hits >= 1 and f_hits == 0:
        return "male"
    if f_hits >= m_hits + 2 and f_hits >= 2:
        return "female"
    if m_hits >= f_hits + 2 and m_hits >= 2:
        return "male"
    return None


def infer_person_gender(
    person: PersonRecord | None = None,
    *,
    speaker_name: str | None = None,
    character_id: str | None = None,
    narrative: str = "",
) -> Literal["female", "male", "neutral"] | None:
    """结合账本性别/外貌/身份称谓/内置男女名库/正文邻域代词推导角色性别。"""
    if person is not None:
        for raw in (person.gender, getattr(person.appearance, "gender", None)):
            g = _normalize_speaker_gender(raw)
            if g in ("female", "male"):
                return g
    cid = (character_id or (person.person_id if person else "") or "").strip()
    if cid.startswith("pronoun:她"):
        return "female"
    if cid.startswith("pronoun:他"):
        return "male"

    hint_fields: list[str] = []
    if person is not None:
        hint_fields.extend([
            person.identity,
            person.identity_hint,
            *person.aliases,
            person.name,
            person.background,
            person.user_description or "",
            *(person.appearance.distinctive_features or []),
        ])
    if speaker_name:
        hint_fields.append(speaker_name)
    for field in hint_fields:
        g = _normalize_speaker_gender(field)
        if g in ("female", "male"):
            return g

    for candidate_name in (speaker_name, person.name if person else None):
        nm = (candidate_name or "").strip()
        if not nm:
            continue
        if nm in _FEMALE_CHAR_NAMES:
            return "female"
        if nm in _MALE_CHAR_NAMES:
            return "male"

    if narrative:
        for candidate_name in (person.name if person else None, speaker_name):
            if candidate_name and candidate_name not in ("你", "我", "他", "她"):
                g_narr = _infer_gender_from_narrative(candidate_name, narrative)
                if g_narr in ("female", "male"):
                    return g_narr
    return None


def backfill_ledger_person_genders(
    ledger: Ledger,
    narrative: str = "",
    *,
    path_id: str | None = None,
) -> bool:
    """用已有身份称谓、标准男女名库及正文代词上下文补齐账本配角缺失的 gender 字段。"""
    changed = False
    for p in ledger.persons:
        if path_id and not (
            ledger.scope_matches(p.path_scope, path_id)
            or any(ledger.scope_matches(scope, path_id) for scope in p.path_scopes)
        ):
            continue
        cur = _normalize_speaker_gender(p.gender)
        if cur in ("female", "male"):
            continue
        inferred = infer_person_gender(p, narrative=narrative)
        if inferred in ("female", "male"):
            p.gender = "女" if inferred == "female" else "男"
            if not (p.appearance.gender or "").strip():
                p.appearance.gender = "女性" if inferred == "female" else "男性"
            changed = True
    return changed


@dataclass
class _Piece:
    text: str
    character_id: str | None
    speaker_name: str | None
    beat_type: BeatType
    subject_hint: tuple[str, str] | None = None
    rejected_actor: bool = False
    para_id: int = 0


def _extract_quote_text(match: re.Match[str]) -> str:
    for group in match.groups():
        if group is not None:
            return group.strip()
    return ""


def _visible_people(ledger: Ledger, path_id: str) -> list[PersonRecord]:
    raw_people = [
        person
        for person in ledger.persons
        if ledger.scope_matches(person.path_scope, path_id)
        or any(ledger.scope_matches(scope, path_id) for scope in person.path_scopes)
    ]
    # 同一路径若因旧存档或不同抽取器存在同名分身（如两个「顾屿」），按姓名去重并保留首条主记录，
    # 防止同角色被拆成 2 条导致「他/她」消歧判定为多人歧义。
    deduped: list[PersonRecord] = []
    seen_non_protag_names: set[str] = set()
    for person in raw_people:
        if PersonRecord.normalized_role(person.role) == "protagonist":
            deduped.append(person)
            continue
        key = (person.name or "").strip()
        if key and not is_placeholder_character_name(key):
            if key in seen_non_protag_names:
                continue
            seen_non_protag_names.add(key)
        deduped.append(person)
    return sorted(deduped, key=lambda person: len(person.name or ""), reverse=True)


def _display_name_for_person(person: PersonRecord) -> str:
    if PersonRecord.normalized_role(person.role) == "protagonist":
        return "你"
    return (person.name or "").strip() or "人物"


def _candidate_names(person: PersonRecord) -> list[str]:
    names = [person.name, *person.aliases]
    is_protagonist = PersonRecord.normalized_role(person.role) == "protagonist"
    if is_protagonist and "你" not in names:
        names.append("你")
    out: list[str] = []
    seen: set[str] = set()
    for raw_name in names:
        name = str(raw_name or "").strip()
        if not name:
            continue
        if len(name) < 2 and name not in {"你", "她", "他"}:
            continue
        if name not in seen:
            seen.add(name)
            out.append(name)
    return out


def _unique_gender_pronoun_map(people: list[PersonRecord]) -> dict[str, PersonRecord]:
    non_protag = [p for p in people if PersonRecord.normalized_role(p.role) != "protagonist"]
    females: list[PersonRecord] = []
    males: list[PersonRecord] = []
    for p in non_protag:
        g = (p.gender or "").strip().lower()
        hint = f"{p.name} {p.identity} {p.identity_hint}"
        is_f = g in {"女", "f", "female", "woman", "girl"} or bool(_FEMALE_HINT_RE.search(hint))
        is_m = g in {"男", "m", "male", "man", "boy"} or bool(_MALE_HINT_RE.search(hint))
        if is_f and not is_m:
            females.append(p)
        elif is_m and not is_f:
            males.append(p)
    out: dict[str, PersonRecord] = {}
    if len(females) == 1:
        out["她"] = females[0]
    elif len(non_protag) == 1 and non_protag[0].name == "她":
        out["她"] = non_protag[0]
    if len(males) == 1:
        out["他"] = males[0]
    elif len(non_protag) == 1 and non_protag[0].name == "他":
        out["他"] = non_protag[0]
    return out


def _page_pronoun_map(people: list[PersonRecord], page_text: str) -> dict[str, PersonRecord]:
    """当全局账本未锁定性别且存在多个配角时，根据当前页实际出场人物把「她/他」精准绑定到对应姓名。"""
    base = _unique_gender_pronoun_map(people)
    if "她" in base and "他" in base:
        return base
    non_protag = [p for p in people if PersonRecord.normalized_role(p.role) != "protagonist"]
    mentioned = [
        p
        for p in non_protag
        if any(name != "你" and len(name) >= 2 and name in page_text for name in _candidate_names(p))
    ]
    out = dict(base)
    pron_pairs = sorted(
        (("她", _MALE_HINT_RE), ("他", _FEMALE_HINT_RE)),
        key=lambda item: item[0] in page_text,
        reverse=True,
    )
    for pron, anti_re in pron_pairs:
        if pron in out or pron not in page_text:
            continue
        pool = mentioned or non_protag
        taken_ids = {p.person_id for p in out.values()}
        cands = [
            p
            for p in pool
            if p.person_id not in taken_ids
            and not anti_re.search(f"{p.name} {p.identity} {p.identity_hint} {p.gender}")
        ]
        if pron == "她" and mentioned:
            cands = [
                p
                for p in cands
                if "老板" not in (p.name or "") and "大叔" not in (p.name or "")
            ]
        if len(cands) == 1:
            out[pron] = cands[0]
        elif len(cands) > 1 and mentioned:
            # 本页明确提到了多个同性别具名配角时，区分「在场活跃人物」与「远景/回忆/宾语顺带提及」，
            # 防止诸如「你妈没走远……许知意偏头说」「越过你妈，门口站着许知意」把本页「她」错绑给背景人物。
            _bg_after_re = re.compile(
                r"^(?:没走远|在客厅|在厨房|在里屋|站在旁边|也等着|面前|那边)"
            )
            _bg_before_re = re.compile(
                r"(?:越过|想起|提到|关于|告诉|给|向|对)\s*$"
            )
            prose_for_rank = re.sub(r"“[^”]*”|「[^」]*」|『[^』]*』|\"[^\"\n]*\"", " ", page_text)

            def _mention_rank(person: PersonRecord) -> tuple[int, int, int]:
                active_score = 0
                raw_hits = 0
                last_active_pos = -1
                for nm in _candidate_names(person):
                    if nm == "你" or len(nm) < 2:
                        continue
                    for m in re.finditer(re.escape(nm), prose_for_rank):
                        raw_hits += 1
                        after_slice = prose_for_rank[m.end() : m.end() + 14]
                        before_slice = prose_for_rank[max(0, m.start() - 6) : m.start()]
                        is_passive = bool(
                            _bg_after_re.match(after_slice) or _bg_before_re.search(before_slice)
                        )
                        weight = 1 if is_passive else 3
                        active_score += weight
                        if not is_passive and m.start() > last_active_pos:
                            last_active_pos = m.start()
                if raw_hits == 0:
                    fallback_hits = sum(
                        page_text.count(nm)
                        for nm in _candidate_names(person)
                        if nm != "你" and len(nm) >= 2
                    )
                    return (0, fallback_hits, -1)
                return (active_score, raw_hits, last_active_pos)

            ranked = sorted(cands, key=_mention_rank, reverse=True)
            if _mention_rank(ranked[0])[1] > 0:
                out[pron] = ranked[0]
    return out


def _single_pronoun_speaker(
    pronoun: str,
    protag_id: str,
    pronoun_map: dict[str, PersonRecord],
) -> tuple[str, str]:
    if pronoun in ("你", "我"):
        return protag_id, "你"
    mapped = pronoun_map.get(pronoun)
    if mapped is not None:
        return mapped.person_id, _display_name_for_person(mapped)
    return f"pronoun:{pronoun}", pronoun


def _resolve_you_speaker(before_line: str, after_same_para: str, protag_id: str) -> tuple[str, str] | None:
    before_tail = before_line[-48:]
    after_head = after_same_para[:48]

    for pat in (
        rf"(你|我){_POSSESSIVE_BODY_GUARD}(?:[^，。！？；\n]{{0,12}}(?:，[^，。！？；\n]{{0,12}})?)?{_SPEECH_VERB}\s*[：:，,]?$",
        rf"(?:^|[，。！？；\s”」』\"])(你|我){_POSSESSIVE_BODY_GUARD}\s*[：:]$",
    ):
        for m in re.finditer(pat, before_tail):
            if not _OBJECT_PREP_RE.search(before_tail[: m.start(1)]):
                return protag_id, "你"

    m_after = re.search(
        rf"^[，。！？； \t]*(你|我){_POSSESSIVE_BODY_GUARD}(?:[^，。！？；\n]{{0,16}}(?:，[^，。！？；\n]{{0,16}})?)?{_SPEECH_VERB}",
        after_head,
    )
    if m_after and not _OBJECT_PREP_RE.search(after_head[: m_after.start(1)]):
        return protag_id, "你"
    return None


_NON_NAME_INITIAL_CHARS = frozenset(
    "你我他她它是很再太更最还就都才又也已正刚快慢并却虽因为把被让给从到往向对在有无这那怎谁什哪另各某每几两一连"
)
_FORBIDDEN_NAME_CHARS = frozenset(
    "你我他她它们齐着的了地得在把被从对向跟与和或但只就才又也因虽若让给有没不很再太更最正刚都连个些种样点半两三四五六七八九十百千万"
)
_TWO_CHAR_BAD_SUFFIX_CHARS = frozenset(
    "声光风雨天夜色桌门窗手脚腿眼眉唇嘴脸头身心里边外前后上下中内时分秒年日周月气味音字句段话事物件品式向面便法"
    "带绳链扣兜袖领袋杯碗筷盘椅床墙灯伞药盒册页纸笔"
)


def _normalize_unlisted_name(candidate: str) -> str | None:
    name = _STRIP_MANNER_SUFFIX_RE.sub("", candidate.strip()).strip()
    if len(name) < 2 or len(name) > 4:
        return None
    if name[0] in _NON_NAME_INITIAL_CHARS:
        return None
    if is_placeholder_character_name(name):
        return None
    if name in _NON_SPEAKER_NOUNS or name in _NON_ACTOR_CLAUSE_WORDS or name.startswith(_NON_SPEAKER_PREFIXES):
        return None
    if any(ch in _FORBIDDEN_NAME_CHARS for ch in name):
        return None
    is_compound = any(name.startswith(cs) for cs in _COMPOUND_SURNAMES)
    if len(name) == 4 and not is_compound:
        return None
    if not is_compound:
        valid_initial = (
            name[0] in _COMMON_SURNAMES
            or (len(name) in (2, 3) and name[0] in ("老", "小") and name[1] in _COMMON_SURNAMES)
        )
        if not valid_initial:
            return None
    if len(name) == 2 and (name[0] == name[1] or name[1] in _TWO_CHAR_BAD_SUFFIX_CHARS):
        return None
    return name


def _resolve_unlisted_named_speaker(
    before_line: str,
    after_same_para: str,
    quote_text: str,
    pronoun_map: dict[str, PersonRecord],
) -> tuple[str, str] | None:
    before_tail = before_line[-48:]
    after_head = after_same_para[:48]

    before_pats = (
        rf"(?:^|[，。！？；\s”」』\"])([\u4e00-\u9fa5]{{2,4}}?)(?:{_SPEAKER_MANNER_MOD})*{_SPEECH_VERB}\s*[：:，,]?$",
        r"(?:^|[，。！？；\s”」』\"])([\u4e00-\u9fa5]{2,4})\s*[：:]$",
    )
    for pat in before_pats:
        matches = list(re.finditer(pat, before_tail))
        for m in reversed(matches):
            name = _normalize_unlisted_name(m.group(1))
            if not name:
                continue
            if _OBJECT_PREP_RE.search(before_tail[: m.start(1)]):
                continue
            return f"speaker:{name}", name

    m_after = re.match(
        rf"^[，。！？； \t]*([\u4e00-\u9fa5]{{2,4}}?)(?:{_SPEAKER_MANNER_MOD})*{_SPEECH_VERB}",
        after_head,
    )
    if m_after:
        if quote_text.endswith(("。", "！", "？", "!", "?")) and re.match(
            r"^\s*[：:]\s*[“「『\"]", after_head[m_after.end() :]
        ):
            return None
        name = _normalize_unlisted_name(m_after.group(1))
        if name and not _OBJECT_PREP_RE.search(after_head[: m_after.start(1)]):
            return f"speaker:{name}", name

    for pat in (
        rf"([她他]){_POSSESSIVE_BODY_GUARD}(?:[^，。！？；\n]{{0,12}}(?:，[^，。！？；\n]{{0,12}})?)?{_SPEECH_VERB}\s*[：:，,]?$",
        rf"(?:^|[，。！？；\s”」』\"])([她他]){_POSSESSIVE_BODY_GUARD}\s*[：:]$",
    ):
        for m in re.finditer(pat, before_tail):
            if not _OBJECT_PREP_RE.search(before_tail[: m.start(1)]):
                return _single_pronoun_speaker(m.group(1), "", pronoun_map)

    m_pron_after = re.match(
        rf"^[，。！？； \t]*([她他]){_POSSESSIVE_BODY_GUARD}(?:[^，。！？；\n]{{0,12}})?{_SPEECH_VERB}",
        after_head,
    )
    if m_pron_after and not _OBJECT_PREP_RE.search(after_head[: m_pron_after.start(1)]):
        return _single_pronoun_speaker(m_pron_after.group(1), "", pronoun_map)

    for pat in (
        rf"(?:^|[，。！？；\s”」』\"])([她他])的{_POSSESSIVE_VOICE_PAT}[^。！？\n]{{0,18}}$",
    ):
        for m in re.finditer(pat, before_tail):
            if not _OBJECT_PREP_RE.search(before_tail[: m.start(1)]):
                return _single_pronoun_speaker(m.group(1), "", pronoun_map)

    m_voice_after = re.match(
        rf"^[，。！？； \t]*([她他])的{_POSSESSIVE_VOICE_PAT}",
        after_head,
    )
    if m_voice_after:
        return _single_pronoun_speaker(m_voice_after.group(1), "", pronoun_map)

    return None


def _has_rejected_explicit_speaker(before_clean: str) -> bool:
    tail_clause = re.split(r"[。！？!?…\n”’」』]", before_clean)[-1].strip()
    if not tail_clause or not re.search(rf"{_SPEECH_VERB}\s*[：:]$", tail_clause):
        return False
    sub = tail_clause.lstrip("，,;； ")
    if sub.startswith(_NON_SPEAKER_PREFIXES):
        return True
    for noun in _NON_SPEAKER_NOUNS:
        if sub.startswith(noun):
            return True
    return False


_NON_ACTOR_CLAUSE_WORDS = {
    "今天", "昨天", "明天", "明年", "今年", "去年", "刚才", "现在", "当时", "这时", "那时", "早上", "上午", "中午", "下午",
    "傍晚", "晚上", "深夜", "凌晨", "后来", "随后", "最后", "起初", "本来", "其实", "结果", "周末", "明白", "平常", "平时", "平静", "平安",
    "高兴", "安心", "安全", "安静", "安排", "原因", "原来", "原本", "毕竟", "时候", "时刻", "时间", "估计", "旁边", "手里", "语气", "透明胶带",
    "数学", "英语", "语文", "物理", "化学", "课堂", "教室", "走廊", "操场", "图书馆", "路灯", "水杯", "杯子", "书包拉链", "毛衣", "白纸", "白昼",
    "手机", "屏幕", "纸条", "课桌", "黑板", "粉笔", "书包", "门禁", "钥匙", "风声", "灯光", "高楼", "长发", "短发", "包带",
    "第一", "第二", "第三", "一次", "一半", "分钟", "秒钟", "左右", "里面", "外面",
    "指尖", "手指", "指腹", "掌心", "手心", "手背", "双手", "右手", "左手", "脚步", "步伐",
    "背影", "身影", "动作", "神情", "表情", "声音", "气息", "呼吸", "心跳", "胸口", "喉结",
    "肩膀", "额头", "后背", "裙摆", "衣角", "袖口", "浑身", "全身", "连问",
}
_NON_ACTOR_PREFIX_WORDS = (
    "一", "两", "几", "每", "各", "某", "这", "那", "怎", "没", "不", "别", "只", "刚", "正", "才",
    "快", "慢", "轻", "重", "狠", "猛", "悄", "默", "偷", "下意识", "忍不住", "几乎", "差点", "顺手", "顺势",
)
_INLINE_CLAUSE_PREDICATE_FOLLOW = re.compile(
    r"^(?:轻声|低声|小声|大声|沉声|冷声|笑着|冷笑|轻笑|苦笑|微笑|淡淡|平静|无奈|认真|急忙|连忙|缓缓|默默|"
    r"又|也|却|正|刚|已经|突然|忽然|顺手|顺势|低头|抬头|垂眸|抬眼|抬眸|转身|回头|侧身|起身|站起|坐下|蹲下|"
    r"伸手|抬手|摆手|挥手|收手|站在|站着|站定|蹲在|坐在|坐着|趴在|靠在|抱着|捧着|扶着|端着|手里|手里拿着|"
    r"把[^，。！？\n]{1,10}(?:搁|放|摆|推|递|拿|接|端|拎|提|扛|撑|收|塞|抽|掏|翻|丢|扔|扣|贴|拉|开|关|按|抱|背|握|攥)|"
    r"将(?:手|杯|茶|书|门|窗|伞|手机|书包|文件|纸)|"
    r"靠|撑|扛|追|赶|搁|摆|皱|挑眉|蹙眉|眯眼|瞪|盯|望|看|瞥|抿|咬|叹|攥|握|捏|按|推|拉|接|递|掏|拿|翻|收|塞|拍|敲|叩|点|划|挂|拨|心|觉|暗|忍)"
)


def _resolve_subject_in_clause(
    clause: str,
    people: list[PersonRecord],
    protag_id: str,
    pronoun_map: dict[str, PersonRecord],
) -> tuple[str, str] | None:
    c = re.sub(
        r"^(?:这时候|这时|于是|随后|接着|然后|忽然|突然|不过|可是|但是|但|然而|只是|当即|说着|说完|而|却|"
        r"(?:门口|门外|门边|窗边|楼道里|屋里|身后|对面|旁边)(?:站着|坐着|靠着|蹲着|走过来|走进来)|"
        r"(?:旁边|身旁|身边|对面|身后|面前|门口|窗边)的)[，,\s]*",
        "",
        clause.strip(),
    )
    if not c:
        return None
    for person in people:
        for name in _candidate_names(person):
            escaped = re.escape(name)
            guard = _CLAUSE_SUBJECT_GUARD if len(name) == 1 else ""
            if re.match(rf"^{escaped}{guard}", c):
                return person.person_id, _display_name_for_person(person)
    if re.match(rf"^(?:你|我){_CLAUSE_SUBJECT_GUARD}", c):
        return protag_id, "你"
    m_pron = re.match(rf"^([她他]){_CLAUSE_SUBJECT_GUARD}", c)
    if m_pron:
        return _single_pronoun_speaker(m_pron.group(1), protag_id, pronoun_map)
    for name_len in (2, 3, 4):
        if len(c) <= name_len or not re.fullmatch(r"[\u4e00-\u9fa5]+", c[:name_len]):
            continue
        cand = _normalize_unlisted_name(c[:name_len])
        rest = c[name_len:].strip()
        if (
            cand
            and cand not in _NON_ACTOR_CLAUSE_WORDS
            and not cand.startswith(_NON_ACTOR_PREFIX_WORDS)
            and not cand.endswith(("声", "光", "风", "雨", "雪", "天", "夜", "色", "桌", "门", "窗"))
            and not (_ACTION_RE.search(cand) or _EXPRESSION_RE.search(cand) or _INNER_RE.search(cand))
            and rest
            and _INLINE_CLAUSE_PREDICATE_FOLLOW.match(rest)
        ):
            return f"speaker:{cand}", cand
    return None


def _resolve_context_subject_speaker(
    before_full: str,
    after_full: str,
    quote_text: str,
    people: list[PersonRecord],
    protag_id: str,
    pronoun_map: dict[str, PersonRecord],
    *,
    last_dialogue_end: int | None,
    last_speaker: tuple[str, str] | None,
    last_npc_speaker: tuple[str, str] | None,
    consumed_after_out: list[int] | None = None,
) -> tuple[str, str] | None:
    before_no_cue = _BRACKET_STAGE_CUE_END_RE.sub("", before_full.rstrip(" \t"))
    before_current_para = before_no_cue.rsplit("\n", 1)[-1].strip()
    before_clean = before_no_cue.rstrip()
    if _has_rejected_explicit_speaker(before_clean):
        return None

    after_same_raw = after_full.split("\n", 1)[0]
    after_same_para = after_same_raw.strip()
    if after_same_para:
        for person in people:
            for name in _candidate_names(person):
                guard = _POSSESSIVE_BODY_GUARD if len(name) == 1 else ""
                if re.match(rf"^{re.escape(name)}{guard}(?:说完(?:这[一]?[句番]?话)?|说完就|说完[，。])", after_same_para):
                    if consumed_after_out is not None:
                        consumed_after_out.append(len(after_same_raw))
                    return person.person_id, _display_name_for_person(person)
        m_say_done = re.match(
            rf"^([你她他]){_POSSESSIVE_BODY_GUARD}(?:说完(?:这[一]?[句番]?话)?|说完就|说完[，。])",
            after_same_para,
        )
        if m_say_done:
            hit_say = _single_pronoun_speaker(m_say_done.group(1), protag_id, pronoun_map)
            if hit_say is not None and consumed_after_out is not None:
                consumed_after_out.append(len(after_same_raw))
            return hit_say

    raw_since_last_dlg = before_clean[last_dialogue_end or 0 :]
    if after_same_para and not before_current_para and not re.search(r"[：:]\s*[“「『\"]", after_same_para):
        first_clause = re.split(r"[，,;；。！？]", after_same_para, maxsplit=1)[0]
        hit_after = _resolve_subject_in_clause(first_clause, people, protag_id, pronoun_map)
        if hit_after is not None:
            if consumed_after_out is not None:
                consumed_after_out.append(len(after_same_raw))
            return hit_after
        non_protag = [p for p in people if PersonRecord.normalized_role(p.role) != "protagonist"]
        if (
            len(non_protag) == 1
            and "你" in quote_text
            and re.match(r"^你(?:脚步顿了一下|脚步一顿|顿了一下|顿了顿|愣了一下|微怔|一愣)", first_clause)
        ):
            p = non_protag[0]
            if consumed_after_out is not None:
                consumed_after_out.append(len(after_same_raw))
            return p.person_id, _display_name_for_person(p)

    m_next = re.search(r"[^\S\r\n]*\S[^\r\n]*", after_full)
    next_non_empty = m_next.group(0).strip() if m_next else ""

    if not before_current_para and not after_same_para and next_non_empty and not next_non_empty.startswith(("“", "「", "『", '"')):
        # 规则 2a：跨段声线归属（如「别看了。」\n\n温知许的声音在身后响起来）
        _voice_verb_tail = r"的声音(?:(?:在|从)[^，。！？\n]{0,10})?(?:响起|传来|落|压|飘|很|比|低|哑|轻|平|冷|淡|软|微|带着|听起来)"
        for person in people:
            for name in _candidate_names(person):
                if len(name) < 2:
                    continue
                if re.match(rf"^{re.escape(name)}{_voice_verb_tail}", next_non_empty):
                    if consumed_after_out is not None and m_next is not None:
                        consumed_after_out.append(m_next.end())
                    return person.person_id, _display_name_for_person(person)
        m_vp = re.match(rf"^([她他你]){_voice_verb_tail}", next_non_empty)
        if m_vp:
            hit_vp = _single_pronoun_speaker(m_vp.group(1), protag_id, pronoun_map)
            if hit_vp is not None:
                if consumed_after_out is not None and m_next is not None:
                    consumed_after_out.append(m_next.end())
                return hit_vp

        # 规则 2b：主角抬头/转头望向说话人（如「陆则衍？」\n\n你抬头，她披着外套探出半个身子）
        m_look = re.match(
            r"^你(?:抬头|抬起头|抬眼|转头|转过头|回头|回过头|侧头|侧过头|循声看去|循声望去|看过去|望过去|偏头)[，,]\s*(.+)$",
            next_non_empty,
        )
        if m_look:
            first_sub = re.split(r"[，,;；。！？]", m_look.group(1), maxsplit=1)[0]
            hit_look = _resolve_subject_in_clause(first_sub, people, protag_id, pronoun_map)
            if hit_look is not None and hit_look[0] != protag_id:
                return hit_look

    since_last_dlg = raw_since_last_dlg.strip()
    if since_last_dlg:
        last_para = since_last_dlg.rsplit("\n", 1)[-1].strip()
        if last_para and not _PURE_SPEECH_TAG_RE.match(last_para):
            if _FOLLOWUP_MSG_RE.match(last_para) and last_speaker is not None:
                return last_speaker
            if not _contains_known_person_name(last_para, people) and (
                _match_unknown_stranger_speaker(last_para, "") is not None
                or _UNKNOWN_STRANGER_SUBJECT_RE.search(last_para) is not None
            ):
                return UNKNOWN_SPEAKER_ID, UNKNOWN_SPEAKER_NAME
            if (
                not _contains_known_person_name(since_last_dlg, people)
                and not re.match(r"^你(?![们])", last_para)
                and (
                    _UNKNOWN_STRANGER_SUBJECT_RE.search(since_last_dlg) is not None
                    or (
                        last_speaker == (UNKNOWN_SPEAKER_ID, UNKNOWN_SPEAKER_NAME)
                        and re.match(r"^[她他](?![们俩])", last_para) is not None
                    )
                )
            ):
                return UNKNOWN_SPEAKER_ID, UNKNOWN_SPEAKER_NAME
            sents = [m.group(0).strip() for m in _SENTENCE_SPLIT_RE.finditer(last_para) if m.group(0).strip()]
            if (
                sents
                and re.match(r"^你(?:忽然|突然)?(?:想起|记得|回想起)", last_para.lstrip())
                and (len(sents) == 1 or sents[-1].startswith("你"))
            ):
                return protag_id, "你"
            for sent in reversed(sents[-2:]):
                if re.match(r"^你(?:忽然|突然)?(?:想起|记得|回想起)", sent):
                    return protag_id, "你"
                if not _contains_known_person_name(sent, people) and _UNKNOWN_STRANGER_SUBJECT_RE.search(sent):
                    return UNKNOWN_SPEAKER_ID, UNKNOWN_SPEAKER_NAME
                clauses = [c.strip() for c in re.split(r"[，,;；]+", sent) if c.strip()]
                for cl in reversed(clauses):
                    hit = _resolve_subject_in_clause(cl, people, protag_id, pronoun_map)
                    if hit is not None:
                        if hit[0] != protag_id and quote_text:
                            hit_person = next((p for p in people if p.person_id == hit[0]), None)
                            cand_names = _candidate_names(hit_person) if hit_person else [hit[1]]
                            stripped_q = quote_text.strip()
                            if any(
                                len(nm) >= 1
                                and nm != "你"
                                and re.match(rf"^{re.escape(nm)}(?:好|早|晚安|你好|您)(?:[，。！？\s]|$)", stripped_q)
                                for nm in cand_names
                            ):
                                continue
                        return hit
            if _DEVICE_PING_RE.search(last_para) and last_npc_speaker is not None:
                return last_npc_speaker

    if not before_clean:
        if next_non_empty and not next_non_empty.startswith(("“", "「", "『", '"')):
            if re.match(r"^[\u4e00-\u9fa5]{2,4}[，,]", quote_text) or "你" in quote_text:
                first_next = re.split(r"[，,;；。！？]", next_non_empty, maxsplit=1)[0]
                hit_next = _resolve_subject_in_clause(first_next, people, protag_id, pronoun_map)
                if hit_next is not None and hit_next[0] != protag_id:
                    if consumed_after_out is not None and m_next is not None:
                        consumed_after_out.append(m_next.end())
                    return hit_next

    return None


def _is_inline_citation(
    before_full: str,
    after_full: str,
    quote_text: str,
    has_explicit_speaker: bool,
) -> bool:
    if _INLINE_AFTER_CITATION_RE.match(after_full):
        return True
    if (
        re.search(r"】\s+说$", before_full)
        and len(quote_text) <= 6
        and not quote_text.rstrip().endswith(("。", "！", "？", "!", "?", "…"))
        and after_full.startswith(("，", ","))
    ):
        return True
    if has_explicit_speaker:
        return False
    prev_char = before_full[-1:] if before_full else ""
    next_char = after_full[:1] if after_full else ""
    if prev_char in ("，", ",") and quote_text.rstrip().endswith(("。", "！", "？", "!", "?", "…")):
        return False
    mid_sentence_start = bool(prev_char and prev_char not in _OPEN_DELIM_CHARS)
    mid_sentence_end = bool(next_char and next_char not in ("\r", "\n"))
    if mid_sentence_start and mid_sentence_end and len(quote_text) <= 15:
        return True
    return False


def _resolve_explicit_speaker(
    before_full: str,
    after_full: str,
    people: list[PersonRecord],
    protag_id: str,
    pronoun_map: dict[str, PersonRecord],
    last_speaker: tuple[str, str] | None = None,
    gap_since_last_quote: str | None = None,
    quote_text: str = "",
) -> tuple[str, str] | None:
    before_line = _BRACKET_STAGE_CUE_END_RE.sub("", before_full.rsplit("\n", 1)[-1])[-72:]
    after_same_para = after_full.split("\n", 1)[0][:72]

    before_hits: list[tuple[int, int, PersonRecord]] = []
    for person in people:
        for name in _candidate_names(person):
            escaped = re.escape(name)
            guard = _POSSESSIVE_BODY_GUARD if len(name) == 1 else ""
            before_verb_pattern = (
                rf"({escaped}){guard}(?:[^，。！？；\n]{{0,12}}(?:，[^，。！？；\n]{{0,12}})?)?"
                rf"{_SPEECH_VERB}\s*[：:，,]?$"
            )
            before_colon_pattern = rf"(?:^|[，。！？；\s”」』\"])({escaped}){guard}\s*[：:]$"
            for pattern in (before_verb_pattern, before_colon_pattern):
                for match in re.finditer(pattern, before_line):
                    name_start = match.start(1)
                    prefix = before_line[:name_start]
                    if _OBJECT_PREP_RE.search(prefix):
                        continue
                    before_hits.append((name_start, len(name), person))

    if before_hits:
        before_hits.sort(key=lambda item: (item[0], item[1]), reverse=True)
        chosen = before_hits[0][2]
        return chosen.person_id, _display_name_for_person(chosen)

    after_hits: list[tuple[int, int, PersonRecord]] = []
    for person in people:
        for name in _candidate_names(person):
            escaped = re.escape(name)
            guard = _POSSESSIVE_BODY_GUARD if len(name) == 1 else ""
            after_pattern = (
                rf"^[，。！？； \t]*({escaped}){guard}"
                rf"(?:[^，。！？；\n]{{0,14}}(?:，[^，。！？；\n]{{0,14}})?)?{_SPEECH_VERB}"
            )
            match = re.search(after_pattern, after_same_para)
            if match:
                if quote_text.endswith(("。", "！", "？", "!", "?")) and re.match(
                    r"^\s*[：:]\s*[“「『\"]", after_same_para[match.end() :]
                ):
                    continue
                name_start = match.start(1)
                prefix = after_same_para[:name_start]
                if not _OBJECT_PREP_RE.search(prefix):
                    after_hits.append((name_start, -len(name), person))

    if after_hits:
        after_hits.sort(key=lambda item: (item[0], item[1]))
        chosen = after_hits[0][2]
        return chosen.person_id, _display_name_for_person(chosen)

    you_hit = _resolve_you_speaker(before_line, after_same_para, protag_id)
    if you_hit is not None:
        return you_hit

    unknown_hit = _match_unknown_stranger_speaker(before_line, after_same_para)
    if unknown_hit is not None:
        return unknown_hit

    named_hit = _resolve_unlisted_named_speaker(before_line, after_same_para, quote_text, pronoun_map)
    if named_hit is not None:
        if (
            not _contains_known_person_name(before_line, people)
            and last_speaker == (UNKNOWN_SPEAKER_ID, UNKNOWN_SPEAKER_NAME)
            and re.search(rf"[她他]{_POSSESSIVE_BODY_GUARD}(?:[^，。！？；\n]{{0,12}})?(?:{_SPEECH_VERB})?\s*[：:，,]?$", before_line)
        ):
            return UNKNOWN_SPEAKER_ID, UNKNOWN_SPEAKER_NAME
        return named_hit

    if last_speaker is not None and gap_since_last_quote is not None and "\n" not in gap_since_last_quote:
        if _CONTINUATION_GAP_RE.search(gap_since_last_quote):
            return last_speaker

    return None


_METAPHOR_OR_TONE_RE = re.compile(
    r"(?:像在|像是|像被|仿佛|如同|一样$|似的$|得像)"
)
_EXPLANATORY_NON_STAGE_RE = re.compile(
    r"(?:^(?:不是|是|这问题|这话|那句|普通到|是在)|不像.{0,12}专门|的那种$)"
)


def _classify_clause(clause: str) -> BeatType:
    """将单句/短分句归入五大非对白描写类型之一：环境 / 心理 / 神态 / 动作 / 旁白。"""
    text = clause.strip()
    if not text:
        return "narration"
    if _SCENE_CROWD_RE.match(text):
        return "environment"
    if _EXPLANATORY_NON_STAGE_RE.search(text):
        return "inner" if _INNER_RE.search(text) else "narration"
    if _METAPHOR_OR_TONE_RE.search(text) and not re.search(r"(?:下着雨|小雨|大雨|暴雨|雪花|落雪|天色|路灯|黄昏|清晨)", text):
        return "inner" if _INNER_RE.search(text) else "narration"
    has_env = bool(_ENV_HINT_RE.search(text))
    has_person = bool(_HAS_PERSON_RE.search(text)) or bool(_PERSONAL_SUBJECT_START_RE.match(text))
    has_inner = bool(_INNER_RE.search(text))
    has_expr = bool(_EXPRESSION_RE.search(text)) or bool(_STANDALONE_GAZE_RE.match(text))
    has_action = bool(_ACTION_RE.search(text))

    if has_inner and not has_expr and not has_action:
        return "inner"
    if has_env and not has_person and not has_inner and not has_expr and not has_action:
        return "environment"
    if has_expr and not has_inner:
        return "expression"
    if has_action:
        return "action"
    if has_inner:
        return "inner"
    if has_env and not has_person:
        return "environment"
    return "narration"


_COMPOUND_ACTION_START_RE = re.compile(
    r"(伸手|抬手|摆手|挥手|收手|起身|站起|坐下|蹲下|转身|回头|"
    r"推开|拉开|拿起|端起|放下|接过|递过|抽出|掏出|翻开|按住|按下|握紧|攥紧)"
)


def _split_compound_clause(piece: str) -> list[tuple[str, BeatType]]:
    """同一无逗号分句内若出现动作与神态（第一类内部禁止并列），切分为独立短句。"""
    kind = _classify_clause(piece)
    for m in _COMPOUND_ACTION_START_RE.finditer(piece):
        if m.start() < 2:
            continue
        left = piece[: m.start()].strip()
        right = piece[m.start() :].strip()
        if not left or not right:
            continue
        left_kind = _classify_clause(left)
        right_kind = _classify_clause(right)
        if left_kind in ("expression", "inner", "environment") and right_kind == "action":
            return [(left, left_kind), (right, "action")]
    return [(piece, kind)]


def _is_pure_speech_tag(text: str) -> bool:
    t = text.strip()
    if not t:
        return True
    return bool(_PURE_SPEECH_TAG_RE.match(t))


def _assign_piece_attribution(
    kind: BeatType,
    subject: tuple[str, str] | None,
) -> tuple[str | None, str | None]:
    """在 Galgame 左上角统一呈现「谁说的 / 谁做的」：对话、心理及明确主体的人物动作/神态均标注归属人。"""
    if subject is None:
        return None, None
    if kind in ("dialogue", "inner", "action", "expression"):
        return subject
    return None, None


def _can_keep_adjacent_clauses_together(
    prev_text: str,
    prev_kind: BeatType,
    curr_text: str,
    curr_kind: BeatType,
    has_curr_subject: bool,
    is_final_cue_before_quote: bool,
) -> bool:
    """防止把正常一句话按逗号拆成「你哦了一声」「坐下。」「动作干脆」之类零碎卡；
    同时坚守：环境绝不混入人物、动作与神态组内不并列、心理不混并、紧邻台词的前置动作不粘连前句。"""
    if prev_kind == curr_kind:
        return True
    if prev_kind == "environment" and curr_kind == "narration" and not has_curr_subject:
        return True
    if "environment" in (prev_kind, curr_kind):
        return False
    # 第一类内部（动作 vs 神态）严禁并列；第二类（心理）不与其他类型随意并进旁白长句
    if {prev_kind, curr_kind} == {"action", "expression"}:
        return False
    if "inner" in (prev_kind, curr_kind):
        # 心理句尾的无新主语揣测延续 clause（如「心里一沉，这下被看穿了」「你忽然意识到，他其实早就该走了」）允许留在同张心理卡
        if (
            prev_kind == "inner"
            and curr_kind == "narration"
            and (
                not has_curr_subject
                or prev_text.rstrip("，,;；").endswith((
                    "意识到", "忽然意识到", "突然意识到", "明白", "发现", "想起", "想起来", "忽然想", "怀疑", "知道",
                ))
            )
            and (
                prev_text.rstrip("，,;；").endswith((
                    "心里想", "心想", "暗想", "暗道", "觉得", "猜想",
                    "意识到", "忽然意识到", "突然意识到", "明白", "发现", "想起", "想起来", "忽然想", "怀疑", "知道",
                ))
                or bool(re.search(r"(?:不会|难道|怎么办|看穿|发现|露馅|完了|糟|惨|不对|莫非|怕是)", curr_text))
            )
        ):
            return True
        return False
    # 「不是……，是……」「是在……的瞬间，……」等完整句式不允许拦腰切开
    if "不是" in prev_text and curr_text.lstrip().startswith("是"):
        return True
    if re.search(r"(?:是在.{1,14}瞬间|在.{1,14}时候)$", prev_text.strip()):
        return True
    # 若紧接台词前是一个短小的【动作/神态】提示，单独切出来合并进对白卡
    if is_final_cue_before_quote and curr_kind in ("action", "expression"):
        return False
    # 普通动作/神态句中的简短反应前缀（<= 10 字，如「你哦了一声，坐下。」）或伴随阐述尾巴（无新主语），保留在同一整句内
    if prev_kind == "narration" and curr_kind in ("action", "expression") and len(prev_text) <= 10 and not has_curr_subject:
        return True
    if prev_kind in ("action", "expression") and curr_kind == "narration" and not has_curr_subject:
        return True
    return False


_EXIT_MOVEMENT_RE = re.compile(r"(?:走出|出了门|出门了|离开|走了|走开|跑开|转身走|回房间|往外走|推门出去|拉门出去)")


_AMBIGUOUS_GROUP_PREFIXES = (
    "你的", "我的", "他的", "她的", "它的",
    "你们", "我们", "他们", "她们", "它们", "咱们",
    "众人", "大家", "别人", "旁人", "路人", "朋友", "同学", "同事",
    "有人", "没人", "值日生", "两人", "三人", "几人", "几个", "两个",
)


def _has_rejected_subject_prefix(text: str) -> bool:
    t = text.strip().lstrip("，,;； ")
    return t.startswith(_AMBIGUOUS_GROUP_PREFIXES)


def _strip_card_trailing_punctuation(text: str) -> str:
    """每一张卡片结尾即为一句完整表达：移除末尾陈述/悬空符号（。，；：、），保留语气符号（？！……——...）。"""
    out = text.strip()
    while out:
        if out.endswith(("。", "，", ",", "；", ";", "：", ":", "、")):
            out = out[:-1].rstrip()
        elif out.endswith(".") and not out.endswith("..") and not re.search(r"\d\.$", out):
            out = out[:-1].rstrip()
        else:
            break
    return out


_UNQUOTED_BRACKET_LINE_RE = re.compile(
    r"^\s*([\u4e00-\u9fa5A-Za-z]{1,6})?【([^】]{1,28})】([ \t，,：:]*)(.*)$",
    re.DOTALL,
)
_SILENCE_STAGE_CUE_RE = re.compile(
    r"(?:没接话|没说话|没开口|没吭声|没回|没答|沉默|闭嘴|张了张嘴|站在原地|抓起手机|把手机倒扣|低头看|盯着屏幕)"
)
_INNER_QUOTE_BEFORE_RE = re.compile(
    r"(?:(?:心里|心中|心底|内心|暗自|暗暗|默默|脑子里|脑海里)[^，。！？\n]{0,6}"
    r"(?:想|想着|暗想|心想|心道|念|默念|闪过|冒出|嘀咕|吐槽|泛起|问自己)"
    r"|(?:心想|暗想|暗道|默念|心道|自忖))\s*[：:，,]?$"
)
_INNER_QUOTE_AFTER_RE = re.compile(
    r"^[，,]?\s*(?:你(?:心里|心中|暗自|暗暗|默默)?(?:想|想着|暗想|心想|心道|默念)"
    r"|心想|暗想|暗道|默念)(?:[。！？，,\s]|$)"
)


def _is_inner_thought_quote(before_full: str, after_full: str) -> bool:
    before_line = before_full.rsplit("\n", 1)[-1].rstrip()
    if _INNER_QUOTE_BEFORE_RE.search(before_line):
        return True
    after_line = after_full.split("\n", 1)[0].lstrip()
    return bool(_INNER_QUOTE_AFTER_RE.match(after_line))


def _split_non_dialogue_piece(
    raw: str,
    *,
    after_quote: bool,
    before_quote: bool,
    people: list[PersonRecord],
    protag_id: str,
    pronoun_map: dict[str, PersonRecord],
) -> list[_Piece]:
    """切分非对白正文：彻底清理前后无用「你说。」「她问。」等说话谓词，避免逗号过碎切分，保留人物主体。"""
    out: list[_Piece] = []
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    for l_idx, line_clean in enumerate(lines):
        # 容错处理 `人物【动作/神态】 正文`：按写作规范无引号配对句默认是心理描写（inner），静默不触发 TTS；
        # 若夹带行内短引用词（如 `说「只是」，……`）也一并归为无引号心理；仅逗号/冒号直呼「你」的问句才容错为省引号对白。
        m_unq = _UNQUOTED_BRACKET_LINE_RE.match(line_clean)
        if m_unq and (
            not _QUOTED_TEXT.search(line_clean)
            or (
                not m_unq.group(4).lstrip("，,;；：: ").startswith(("「", "“", "『"))
                and all(
                    len(_extract_quote_text(qm)) <= 6
                    and not _extract_quote_text(qm).rstrip().endswith(("。", "！", "？", "!", "?", "…"))
                    for qm in _QUOTED_TEXT.finditer(line_clean)
                )
            )
        ):
            actor_raw = (m_unq.group(1) or "").strip()
            cue_raw = m_unq.group(2).strip()
            delim = m_unq.group(3)
            body_raw = m_unq.group(4).lstrip("，,;；：: ")
            resolved_actor: tuple[str, str] | None = None
            if actor_raw:
                resolved_actor = _resolve_subject_in_clause(actor_raw + cue_raw, people, protag_id, pronoun_map)
                if resolved_actor is None:
                    unlisted = _normalize_unlisted_name(actor_raw)
                    if unlisted:
                        resolved_actor = (f"speaker:{unlisted}", unlisted)
            if body_raw and re.sub(r"[。！？!?…，,;；：:、\s]+", "", body_raw):
                is_omitted_quote_dialogue = (
                    any(ch in delim for ch in "，,：:")
                    and not _SILENCE_STAGE_CUE_RE.search(cue_raw)
                    and not _INNER_RE.search(body_raw)
                    and "你" in body_raw
                    and body_raw.rstrip().endswith(("？", "?", "！", "!"))
                )
                kind: BeatType = "dialogue" if is_omitted_quote_dialogue else "inner"
                cid, sname = _assign_piece_attribution(kind, resolved_actor)
                out.append(
                    _Piece(
                        text=_format_paired_text(cue_raw, body_raw),
                        character_id=cid,
                        speaker_name=sname,
                        beat_type=kind,
                        subject_hint=resolved_actor,
                    )
                )
                continue
            unwrapped = f"{actor_raw}{cue_raw}".strip()
            u_kind = _classify_clause(unwrapped)
            if u_kind == "narration" and cue_raw:
                u_kind = "action"
            u_cid, u_sname = _assign_piece_attribution(u_kind, resolved_actor)
            out.append(
                _Piece(
                    text=unwrapped,
                    character_id=u_cid,
                    speaker_name=u_sname,
                    beat_type=u_kind,
                    subject_hint=resolved_actor,
                )
            )
            continue

        sentences = [m.group(0).strip() for m in _SENTENCE_SPLIT_RE.finditer(line_clean) if m.group(0).strip()]
        if not sentences:
            sentences = [line_clean]

        para_subject: tuple[str, str] | None = None
        for s_idx, sent in enumerate(sentences):
            is_first_after_quote = after_quote and (l_idx == 0 and s_idx == 0)
            is_last_before_quote = before_quote and (l_idx == len(lines) - 1 and s_idx == len(sentences) - 1)

            # 整句本身就是无意义「你说。」「你问。」「她轻声说道。」时直接丢弃，不生成废话卡片
            if (is_first_after_quote or is_last_before_quote) and _is_pure_speech_tag(sent):
                continue

            clauses = [m.group(0).strip() for m in _CLAUSE_SPLIT_RE.finditer(sent) if m.group(0).strip()]
            if not clauses:
                clauses = [sent]

            if is_first_after_quote and clauses and _is_pure_speech_tag(clauses[0]):
                clauses = clauses[1:]
                if not clauses:
                    continue
            if is_last_before_quote and clauses and _is_pure_speech_tag(clauses[-1]):
                clauses = clauses[:-1]
                if not clauses:
                    continue

            grouped: list[_Piece] = []
            sentence_subject: tuple[str, str] | None = None
            sentence_rejected = _has_rejected_subject_prefix(sent)
            for idx_c, clause in enumerate(clauses):
                clean_clause = clause.rstrip("，,;；") if idx_c < len(clauses) - 1 else clause
                clean_clause = clean_clause.strip()
                if not clean_clause:
                    continue
                clause_rejected = sentence_rejected or _has_rejected_subject_prefix(clean_clause)
                clause_subject = _resolve_subject_in_clause(clean_clause, people, protag_id, pronoun_map)
                if clause_subject is not None:
                    sentence_subject = clause_subject
                    para_subject = clause_subject
                effective_subject = (
                    None
                    if clause_rejected
                    else (clause_subject or sentence_subject or para_subject)
                )
                is_final_clause_before_quote = is_last_before_quote and (idx_c == len(clauses) - 1)

                sub_parts = _split_compound_clause(clean_clause)
                for sub_idx, (part_text, kind) in enumerate(sub_parts):
                    resolved_subject = effective_subject
                    if kind == "inner" and re.search(
                        r"(?:让|令|使)你[^，。！？\n]{0,8}(?:怀疑|觉得|猜|想|心)", part_text
                    ):
                        resolved_subject = (protag_id, "你")
                    elif resolved_subject is None and kind == "inner" and not clause_rejected:
                        resolved_subject = (protag_id, "你")
                    piece_cid, piece_sname = _assign_piece_attribution(kind, resolved_subject)
                    if sub_idx == 0 and grouped:
                        prev = grouped[-1]
                        if _can_keep_adjacent_clauses_together(
                            prev.text,
                            prev.beat_type,
                            part_text,
                            kind,
                            clause_subject is not None and (prev.subject_hint is None or clause_subject[0] != prev.subject_hint[0]),
                            is_final_clause_before_quote,
                        ):
                            prev_raw = clauses[idx_c - 1]
                            sep = prev_raw[-1] if prev_raw.endswith(("，", ",", "；", ";")) else ""
                            merged_kind: BeatType = (
                                prev.beat_type if prev.beat_type != "narration" else kind
                            )
                            merged_subj = prev.subject_hint or resolved_subject
                            m_cid, m_sname = _assign_piece_attribution(merged_kind, merged_subj)
                            grouped[-1] = _Piece(
                                text=f"{prev.text}{sep}{part_text}",
                                character_id=m_cid,
                                speaker_name=m_sname,
                                beat_type=merged_kind,
                                subject_hint=merged_subj,
                            )
                            continue
                    grouped.append(
                        _Piece(
                            text=part_text,
                            character_id=piece_cid,
                            speaker_name=piece_sname,
                            beat_type=kind,
                            subject_hint=resolved_subject,
                        )
                    )

            out.extend(grouped)
    return out


_ELLIPTICAL_STAGE_CUE_FIXES: dict[str, str] = {
    "数着": "掰着手指头数着",
    "数了数": "掰着手指头数了数",
    "默默数着": "默默掰着手指头数着",
    "小声数着": "小声掰着手指头数着",
    "轻声数着": "轻声掰着手指头数着",
    "伸手": "伸出手",
    "回头": "回过头来",
    "抬头": "抬起头来",
    "低头": "低下头来",
    "转头": "转过头来",
    "歪头": "歪了歪头",
    "点头": "点了点头",
    "摇头": "摇了摇头",
    "摆手": "摆了摆手",
    "挥手": "挥了挥手",
    "停下": "停下脚步",
    "忽然停下": "忽然停下脚步",
    "突然停下": "突然停下脚步",
    "顿了顿": "停顿了片刻",
    "微微一顿": "停顿了片刻",
    "愣住": "愣在原地",
    "看着": "静静看着对方",
    "盯着": "盯着眼前看了一会儿",
    "笑着": "嘴角带着笑意",
    "微笑": "嘴角微微一笑",
    "很认真地": "神情认真",
    "认真地": "神情认真",
    "很坦然": "神情坦然",
    "很平静地": "神情平静",
    "平静地": "神情平静",
    "淡淡地": "神色平淡",
    "无奈地": "神情无奈",
    "含糊地": "声音含糊",
}
_PURE_GAP_DROP_CUES = frozenset(
    {"开口", "忽然开口", "突然开口", "想起来", "忽然想起来", "突然想起来", "想起正事", "接过话"}
)


def _strip_leading_stage_actor(raw_text: str, speaker_name: str | None) -> str:
    text = raw_text.strip().rstrip("，,;；。：:!?！？")
    if not text:
        return ""
    name_alts = ["你", "她", "他"]
    if speaker_name and speaker_name not in name_alts:
        name_alts.insert(0, speaker_name)
    alt_pattern = "|".join(re.escape(n) for n in name_alts)
    stripped = re.sub(
        rf"^(?:但|但是|不过|可是|然而|于是|随后|接着|然后|顺手|正)?(?:{alt_pattern})(?![的们俩和与跟名字])[ \t]*",
        "",
        text,
    ).strip()
    if stripped and len(stripped) >= 2:
        if re.match(r"^(?:是|被|像|并|本|原|才|只|总|就|连|居然|竟然|好像|仿佛|大概|可能)", stripped):
            return text
        return stripped
    return text


def _polish_stage_cue(raw_cue: str, *, for_pair: bool = True) -> str | None:
    """将残缺的动作/神态提示润色为合乎语言逻辑、具体可感的表达（如「数着」->「掰着手指头数着」）。"""
    c = raw_cue.strip().strip("【】").strip().rstrip("，,;；。.:：、!?！？")
    if not c:
        return None
    if c in _PURE_GAP_DROP_CUES or (for_pair and _is_pure_speech_tag(c)):
        return None

    c = re.sub(r"^([^，,]{2,12}[前时])[，,\s]*(?:你|他|她)(?:忽然|突然)?", r"\1", c).strip()
    c = re.sub(r"的时候$", "时", c)

    # 剥离混入舞台动作中的纯粹环境背景分句，以及末尾悬空「……地」副词
    parts = [seg.strip() for seg in re.split(r"[，,]+", c) if seg.strip()]
    if len(parts) > 1:
        filtered = [
            seg
            for seg in parts
            if not (
                _ENV_HINT_RE.search(seg)
                and not _HAS_PERSON_RE.search(seg)
                and not _ACTION_RE.search(seg)
                and not _EXPRESSION_RE.search(seg)
            )
        ]
        if filtered:
            c = "，".join(filtered)
    if re.search(r"[，,]\s*[\u4e00-\u9fa5]{1,5}地$", c):
        trimmed_adv = re.sub(r"[，,]\s*[\u4e00-\u9fa5]{1,5}地$", "", c).strip()
        if len(trimmed_adv) >= 2:
            c = trimmed_adv

    c = re.sub(r"(?<=(?:回头|转头|偏头|挥手|摆手|站定|坐下))[喊说问道]$", "", c).strip()
    if c in _ELLIPTICAL_STAGE_CUE_FIXES:
        c = _ELLIPTICAL_STAGE_CUE_FIXES[c]
    elif c.endswith("数着") and "手指" not in c and "指头" not in c and "心" not in c and "数数" not in c:
        c = re.sub(r"数着$", "掰着手指头数着", c)

    if c in _PURE_GAP_DROP_CUES or (for_pair and _is_pure_speech_tag(c)):
        return None
    return c or None


def _format_standalone_stage_text(raw_text: str, speaker_name: str | None) -> str:
    stripped = _strip_leading_stage_actor(raw_text, speaker_name)
    polished = _polish_stage_cue(stripped, for_pair=False) or stripped or raw_text.strip()
    polished = _strip_card_trailing_punctuation(polished)
    if polished.startswith("【") and polished.endswith("】"):
        return polished
    return f"【{polished}】"


def _extract_stage_cue(raw_text: str, speaker_name: str | None) -> str | None:
    cue = _strip_leading_stage_actor(raw_text, speaker_name)
    if not cue:
        return None
    if not (2 <= len(cue) <= 22):
        return None
    if "\n" in cue or re.search(r"[。！？!?]", cue):
        return None
    if not (_ACTION_RE.search(cue) or _EXPRESSION_RE.search(cue)):
        return None
    return _polish_stage_cue(cue, for_pair=True)


def _format_paired_text(cue: str, body: str) -> str:
    clean_cue = _polish_stage_cue(cue, for_pair=True)
    clean_body = body.lstrip("，,;；。.:：、 ")
    if not clean_cue:
        return clean_body
    return f"【{clean_cue}】 {clean_body}" if clean_body else f"【{clean_cue}】"


def _merge_cross_group_pairs(pieces: list[_Piece]) -> list[_Piece]:
    """双分区双向并列规则：
    - 组内（动作+神态 / 语言+心理）严禁并列；
    - 先完成同段内配对（动作/神态在前 -> 语言/心理在后，或语言/心理在前 -> 动作/神态在后），
      再处理跨段落紧邻台词的前置动作铺垫，统一格式为 `【动作/神态】 语言/心理`。
    """
    def _pair_forward_pass(src: list[_Piece], *, same_para_only: bool) -> list[_Piece]:
        out: list[_Piece] = []
        for curr in src:
            allow_curr = curr.beat_type in ("dialogue", "inner") if same_para_only else curr.beat_type == "dialogue"
            if (
                out
                and allow_curr
                and not curr.rejected_actor
                and not _has_rejected_subject_prefix(curr.text)
                and not curr.text.lstrip().startswith("【")
            ):
                prev = out[-1]
                if (
                    prev.beat_type in ("action", "expression")
                    and (not same_para_only or prev.para_id == curr.para_id)
                    and not prev.rejected_actor
                    and not _has_rejected_subject_prefix(prev.text)
                ):
                    eff_curr_cid = curr.character_id or prev.character_id or (
                        prev.subject_hint[0] if prev.subject_hint else None
                    )
                    eff_curr_sname = curr.speaker_name or prev.speaker_name or (
                        prev.subject_hint[1] if prev.subject_hint else None
                    )
                    same_actor = (
                        eff_curr_cid is not None
                        and (prev.subject_hint is None or prev.subject_hint[0] == eff_curr_cid)
                    )
                    if same_actor:
                        cue = _extract_stage_cue(prev.text, eff_curr_sname)
                        if cue:
                            out[-1] = _Piece(
                                text=_format_paired_text(cue, curr.text),
                                character_id=eff_curr_cid,
                                speaker_name=eff_curr_sname,
                                beat_type=curr.beat_type,
                                subject_hint=curr.subject_hint or prev.subject_hint,
                                para_id=curr.para_id,
                            )
                            continue
            out.append(curr)
        return out

    # 第一趟：同段前置【动作/神态】 + 同人物【语言/心理】
    forward_same = _pair_forward_pass(pieces, same_para_only=True)

    # 第二趟：同段未前置配对的【语言/心理】 + 紧邻其后的同人物【动作/神态】
    bidirectional: list[_Piece] = []
    for curr in forward_same:
        if (
            bidirectional
            and curr.beat_type in ("action", "expression")
            and not curr.rejected_actor
            and not _has_rejected_subject_prefix(curr.text)
            and not _EXIT_MOVEMENT_RE.search(curr.text)
        ):
            prev = bidirectional[-1]
            if (
                prev.beat_type in ("dialogue", "inner")
                and curr.para_id == prev.para_id
                and not prev.rejected_actor
                and not prev.text.lstrip().startswith("【")
            ):
                prev_cid = prev.character_id or curr.character_id or (
                    curr.subject_hint[0] if curr.subject_hint else None
                )
                prev_sname = prev.speaker_name or curr.speaker_name or (
                    curr.subject_hint[1] if curr.subject_hint else None
                )
                curr_actor = curr.character_id or (curr.subject_hint[0] if curr.subject_hint else None)
                same_or_implicit = prev_cid is not None and (
                    curr_actor == prev_cid
                    or (curr_actor is None and prev.beat_type == "inner")
                )
                if same_or_implicit:
                    cue = _extract_stage_cue(curr.text, prev_sname)
                    if cue:
                        paired_text = _format_paired_text(cue, prev.text)
                        curr_tail = curr.text.rstrip()
                        if (
                            not paired_text.endswith(("。", "！", "？", "!", "?", "…", "”", "’", "」", "』"))
                            and curr_tail
                            and curr_tail[-1] in "。！？!?…"
                        ):
                            paired_text += curr_tail[-1]
                        bidirectional[-1] = _Piece(
                            text=paired_text,
                            character_id=prev_cid,
                            speaker_name=prev_sname,
                            beat_type=prev.beat_type,
                            subject_hint=prev.subject_hint or curr.subject_hint,
                            para_id=prev.para_id,
                        )
                        continue
        bidirectional.append(curr)

    # 第三趟：跨段前导【动作/神态】 + 紧邻下一段的同人物直接对白
    return _pair_forward_pass(bidirectional, same_para_only=False)


_CHAR_BEAT_TYPES: tuple[BeatType, ...] = ("dialogue", "action", "expression", "inner")


def _ensure_character_beat_actors(
    pieces: list[_Piece],
    *,
    protag_id: str,
    unique_npc: tuple[str, str] | None,
) -> list[_Piece]:
    """原则补充：凡出现语言、动作、神态、心理四种描写之一，对话卡左上角必须标出对应人物。"""
    last_actor: tuple[str, str] | None = None
    out: list[_Piece] = []
    for idx, piece in enumerate(pieces):
        if piece.beat_type not in _CHAR_BEAT_TYPES:
            out.append(piece)
            continue
        if piece.character_id and piece.speaker_name:
            last_actor = (piece.character_id, piece.speaker_name)
            out.append(piece)
            continue
        if piece.rejected_actor or _has_rejected_subject_prefix(piece.text):
            last_actor = None
            out.append(piece)
            continue

        resolved: tuple[str, str] | None = piece.subject_hint
        if resolved is None:
            next_actor: tuple[str, str] | None = None
            for nxt in pieces[idx + 1 :]:
                if nxt.beat_type in _CHAR_BEAT_TYPES and nxt.character_id and nxt.speaker_name:
                    next_actor = (nxt.character_id, nxt.speaker_name)
                    break
            if piece.beat_type == "inner":
                if last_actor and last_actor[0] == protag_id:
                    resolved = (protag_id, "你")
                elif last_actor and re.search(r"[她他]", piece.text):
                    resolved = last_actor
                else:
                    resolved = (protag_id, "你")
            elif piece.beat_type == "dialogue":
                if unique_npc and (last_actor is None or last_actor[0] == protag_id):
                    resolved = unique_npc
                elif last_actor and last_actor[0] != protag_id:
                    resolved = (protag_id, "你")
                elif next_actor is not None:
                    resolved = next_actor
                elif last_actor is not None:
                    resolved = last_actor
                else:
                    resolved = (protag_id, "你")
            else:
                if last_actor is not None:
                    resolved = last_actor
                elif next_actor is not None:
                    resolved = next_actor
                else:
                    resolved = (protag_id, "你")

        last_actor = resolved
        out.append(
            _Piece(
                text=piece.text,
                character_id=resolved[0],
                speaker_name=resolved[1],
                beat_type=piece.beat_type,
                subject_hint=resolved,
                para_id=piece.para_id,
            )
        )
    return out


_DIRECT_JOIN_ENDINGS = ("？", "！", "?", "!", "……", "...", "——")
_SHORT_GROUP2_MAX_CHARS = 3


def group2_core_char_len(text: str) -> int:
    """计算语言/心理卡片去除【动作/神态】提示和标点后的核心正文长度。"""
    m = _BRACKET_STAGE_CUE_HEAD_RE.match((text or "").strip())
    body = m.group(2) if m else (text or "")
    core = re.sub(r"[，。！？!?…—\-、；：\"'“”‘’「」『』（）()\s]+", "", body)
    return len(core)


def _split_cue_and_body(text: str) -> tuple[str | None, str]:
    m = _BRACKET_STAGE_CUE_HEAD_RE.match((text or "").strip())
    if m:
        return m.group(1).strip(), m.group(2).lstrip("，,;； ")
    return None, (text or "").strip()


def _join_prose_fragments(left: str, right: str) -> str:
    l_clean = _strip_card_trailing_punctuation(left)
    r_clean = _strip_card_trailing_punctuation(right).lstrip("，,;； ")
    if not l_clean:
        return r_clean
    if not r_clean:
        return l_clean
    if l_clean.endswith(_DIRECT_JOIN_ENDINGS):
        return f"{l_clean}{r_clean}"
    return f"{l_clean}，{r_clean}"


def _combine_same_group2(prev: _Piece, curr: _Piece) -> _Piece | None:
    if prev.beat_type != curr.beat_type or prev.beat_type not in ("dialogue", "inner"):
        return None
    if not prev.character_id or prev.character_id != curr.character_id:
        return None
    if prev.rejected_actor or curr.rejected_actor:
        return None
    cue_prev, body_prev = _split_cue_and_body(prev.text)
    cue_curr, body_curr = _split_cue_and_body(curr.text)
    if cue_prev and cue_curr:
        return None
    cue = cue_prev or cue_curr
    joined_body = _join_prose_fragments(body_prev, body_curr)
    if not joined_body:
        return None
    text = _format_paired_text(cue, joined_body) if cue else joined_body
    return _Piece(
        text=text,
        character_id=prev.character_id,
        speaker_name=prev.speaker_name or curr.speaker_name,
        beat_type=prev.beat_type,
        subject_hint=prev.subject_hint or curr.subject_hint,
        para_id=curr.para_id,
    )


def _can_pair_short_group2_with_stage(g2: _Piece, stage: _Piece) -> tuple[str, str] | None:
    if g2.beat_type not in ("dialogue", "inner") or stage.beat_type not in ("action", "expression"):
        return None
    if not g2.character_id or stage.character_id != g2.character_id:
        return None
    if g2.rejected_actor or stage.rejected_actor:
        return None
    if _has_rejected_subject_prefix(g2.text) or _has_rejected_subject_prefix(stage.text):
        return None
    if _BRACKET_STAGE_CUE_HEAD_RE.match(g2.text.strip()):
        return None
    cue = _extract_stage_cue(stage.text, g2.speaker_name)
    if not cue:
        return None
    return cue, g2.text


def _merge_short_group2_pieces(pieces: list[_Piece]) -> list[_Piece]:
    """将单页内 <=3 字的超短语言描写或心理描写与同人相邻卡片顺畅合并，避免过碎短卡。"""
    if len(pieces) <= 1:
        return pieces

    cur = list(pieces)
    changed = True
    while changed and len(cur) > 1:
        changed = False
        for i, p in enumerate(cur):
            if p.beat_type not in ("dialogue", "inner") or group2_core_char_len(p.text) > _SHORT_GROUP2_MAX_CHARS:
                continue
            cand_prev = _combine_same_group2(cur[i - 1], p) if i > 0 else None
            cand_next = _combine_same_group2(p, cur[i + 1]) if i + 1 < len(cur) else None
            if cand_prev and cand_next:
                if group2_core_char_len(cur[i - 1].text) <= group2_core_char_len(cur[i + 1].text):
                    cur[i - 1 : i + 1] = [cand_prev]
                else:
                    cur[i : i + 2] = [cand_next]
                changed = True
                break
            if cand_prev:
                cur[i - 1 : i + 1] = [cand_prev]
                changed = True
                break
            if cand_next:
                cur[i : i + 2] = [cand_next]
                changed = True
                break

    changed = True
    while changed and len(cur) > 1:
        changed = False
        for i, p in enumerate(cur):
            if p.beat_type not in ("dialogue", "inner") or group2_core_char_len(p.text) > _SHORT_GROUP2_MAX_CHARS:
                continue
            prev_pair = _can_pair_short_group2_with_stage(p, cur[i - 1]) if i > 0 else None
            if prev_pair:
                cue, body = prev_pair
                cur[i - 1 : i + 1] = [
                    _Piece(
                        text=_format_paired_text(cue, body),
                        character_id=p.character_id,
                        speaker_name=p.speaker_name,
                        beat_type=p.beat_type,
                        subject_hint=p.subject_hint,
                        para_id=p.para_id,
                    )
                ]
                changed = True
                break
            next_pair = _can_pair_short_group2_with_stage(p, cur[i + 1]) if i + 1 < len(cur) else None
            if next_pair:
                cue, body = next_pair
                cur[i : i + 2] = [
                    _Piece(
                        text=_format_paired_text(cue, body),
                        character_id=p.character_id,
                        speaker_name=p.speaker_name,
                        beat_type=p.beat_type,
                        subject_hint=p.subject_hint,
                        para_id=p.para_id,
                    )
                ]
                changed = True
                break
            if (
                p.beat_type == "inner"
                and i + 1 < len(cur)
                and cur[i + 1].beat_type == "narration"
                and cur[i + 1].character_id is None
                and not cur[i + 1].rejected_actor
                and not _has_rejected_subject_prefix(cur[i + 1].text)
                and not _BRACKET_STAGE_CUE_HEAD_RE.match(p.text.strip())
                and 1 <= len(cur[i + 1].text.strip()) <= 30
            ):
                cur[i : i + 2] = [
                    _Piece(
                        text=_join_prose_fragments(p.text, cur[i + 1].text),
                        character_id=p.character_id,
                        speaker_name=p.speaker_name,
                        beat_type="inner",
                        subject_hint=p.subject_hint,
                        para_id=p.para_id,
                    )
                ]
                changed = True
                break
    return cur


NARRATION_CHARS_PER_LINE = 42
NARRATION_MAX_LINES = 4
NARRATION_MAX_CHARS = NARRATION_CHARS_PER_LINE * NARRATION_MAX_LINES  # 168

_NARRATION_LOGIC_BREAK_RE = re.compile(
    r"^(?:然而|但是|不过|可是|只是|偏偏|于是|后来|再后来|之后|不久后|没过多久|"
    r"过了一会儿|过了片刻|片刻后|良久|与此同时|另一边|而此时|此时|这时|忽然|突然|"
    r"紧接着|接着|第二天|次日|那天|那年|直到|终于|最后|最终|其实|原来|从那以后|自那以后)"
)

_NARRATION_NO_SEP_ENDINGS = ("。", "！", "？", "!", "?", "…", "，", ",", "；", ";", "：", ":", "、", "——", "”", "’", "」", "』")


def _estimate_narration_lines(text: str) -> int:
    total = 0
    for line in (text or "").splitlines():
        clean = line.strip()
        if clean:
            total += max(1, math.ceil(len(clean) / NARRATION_CHARS_PER_LINE))
    return total


def _join_narration_unit_texts(texts: list[str]) -> str:
    out = ""
    for raw in texts:
        part = raw.strip()
        if not part:
            continue
        if not out:
            out = part
        elif out.endswith(_NARRATION_NO_SEP_ENDINGS):
            out = f"{out}{part}"
        else:
            out = f"{out}。{part}"
    return out


def _split_narration_into_units(items: list[tuple[str, int]]) -> list[tuple[str, bool]]:
    """把连续旁白片段拆成带段落边界标记的句级单元，单句超阈值时再退回分句标点。"""
    units: list[tuple[str, bool]] = []
    prev_para_id: int | None = None
    for raw_text, para_id in items:
        text = (raw_text or "").strip()
        if not text:
            continue
        sub_paras = [ln.strip() for ln in re.split(r"\n+", text) if ln.strip()]
        for p_idx, sub in enumerate(sub_paras):
            para_changed = bool(units) and (p_idx > 0 or (prev_para_id is not None and para_id != prev_para_id))
            sentences = [m.group(0).strip() for m in _SENTENCE_SPLIT_RE.finditer(sub) if m.group(0).strip()]
            if not sentences:
                sentences = [sub]
            first_in_sub = True
            for sent in sentences:
                if len(sent) <= NARRATION_MAX_CHARS:
                    units.append((sent, para_changed and first_in_sub))
                    first_in_sub = False
                    continue
                clauses = [m.group(0).strip() for m in _CLAUSE_SPLIT_RE.finditer(sent) if m.group(0).strip()]
                if not clauses:
                    clauses = [sent]
                for clause in clauses:
                    if len(clause) <= NARRATION_MAX_CHARS:
                        units.append((clause, para_changed and first_in_sub))
                        first_in_sub = False
                    else:
                        for offset in range(0, len(clause), NARRATION_MAX_CHARS):
                            units.append((clause[offset : offset + NARRATION_MAX_CHARS], para_changed and first_in_sub))
                            first_in_sub = False
        prev_para_id = para_id
    return units


def _split_overlong_narration_units(units: list[tuple[str, bool]]) -> list[str]:
    """连续旁白默认合并为一卡；仅当超过约 4 行（168 字）时按叙事逻辑与长度均衡切分。"""
    if not units:
        return []
    full_text = _join_narration_unit_texts([u[0] for u in units])
    if len(full_text) <= NARRATION_MAX_CHARS and _estimate_narration_lines(full_text) <= NARRATION_MAX_LINES:
        return [full_text]

    n = len(units)
    if n == 1:
        return [full_text]

    min_k = max(2, math.ceil(len(full_text) / NARRATION_MAX_CHARS))
    target_len = len(full_text) / min_k

    # (chunk_count, score, prev_idx)；最小化 chunk_count，最大化边界逻辑与均衡度得分
    dp: list[tuple[int, float, int]] = [(0, 0.0, -1)] + [(10**9, float("-inf"), -1) for _ in range(n)]
    for i in range(1, n + 1):
        for j in range(i):
            prev_count, prev_score, _ = dp[j]
            if prev_count >= 10**8:
                continue
            chunk = _join_narration_unit_texts([u[0] for u in units[j:i]])
            if len(chunk) > NARRATION_MAX_CHARS and i > j + 1:
                continue
            boundary_bonus = 0.0
            if j > 0:
                if units[j][1]:
                    boundary_bonus += 35.0
                if _NARRATION_LOGIC_BREAK_RE.match(units[j][0]):
                    boundary_bonus += 25.0
                if units[j - 1][0].rstrip().endswith(("！", "？", "!", "?", "…")):
                    boundary_bonus += 10.0
            balance_penalty = -abs(len(chunk) - target_len) * 0.4
            orphan_penalty = -40.0 if (len(chunk) < 22 and n > 1) else 0.0
            cand = (prev_count + 1, prev_score + boundary_bonus + balance_penalty + orphan_penalty, j)
            cur_best = dp[i]
            if cand[0] < cur_best[0] or (cand[0] == cur_best[0] and cand[1] > cur_best[1]):
                dp[i] = cand

    if dp[n][2] == -1:
        return [full_text]

    slices: list[str] = []
    idx = n
    while idx > 0:
        prev_idx = dp[idx][2]
        if prev_idx < 0:
            break
        slices.append(_join_narration_unit_texts([u[0] for u in units[prev_idx:idx]]))
        idx = prev_idx
    slices.reverse()
    return [s for s in slices if s]


def _merge_and_split_narration_pieces(pieces: list[_Piece]) -> list[_Piece]:
    """合并同一段流中的连续旁白卡片；超过 4 行时按逻辑边界分卡，不跨越其他描写类型。"""
    if len(pieces) <= 1 and not (pieces and pieces[0].beat_type == "narration"):
        return pieces

    out: list[_Piece] = []
    run: list[_Piece] = []

    def _flush_run() -> None:
        if not run:
            return
        units = _split_narration_into_units([(p.text, p.para_id) for p in run])
        chunks = _split_overlong_narration_units(units)
        tail_para = run[-1].para_id
        for chunk in chunks:
            cleaned = _strip_card_trailing_punctuation(chunk)
            if cleaned:
                out.append(
                    _Piece(
                        text=cleaned,
                        character_id=None,
                        speaker_name=None,
                        beat_type="narration",
                        para_id=tail_para,
                    )
                )
        run.clear()

    for piece in pieces:
        if piece.beat_type == "narration":
            run.append(piece)
        else:
            _flush_run()
            out.append(piece)
    _flush_run()
    return out


def merge_narration_segments(segments: list[SpeechSegment]) -> list[SpeechSegment]:
    """对同页连续 narration SpeechSegment 合并并按 4 行逻辑重切，重排同页序号。"""
    if not segments:
        return segments

    out: list[SpeechSegment] = []
    run: list[SpeechSegment] = []

    def _flush_seg_run() -> None:
        if not run:
            return
        units = _split_narration_into_units([(s.text, s.order) for s in run])
        chunks = _split_overlong_narration_units(units)
        base = run[0]
        if len(chunks) == len(run) and all(
            _strip_card_trailing_punctuation(c) == s.text for c, s in zip(chunks, run)
        ):
            out.extend(run)
        else:
            for c_idx, chunk in enumerate(chunks):
                cleaned = _strip_card_trailing_punctuation(chunk)
                if not cleaned:
                    continue
                seg_id = base.segment_id if c_idx == 0 else f"{base.segment_id}#n{c_idx}"
                out.append(
                    SpeechSegment(
                        segment_id=seg_id,
                        page_index=base.page_index,
                        order=base.order,
                        speaker_type="narrator",
                        character_id=None,
                        speaker_name=None,
                        beat_type="narration",
                        text=cleaned,
                    )
                )
        run.clear()

    for seg in segments:
        if seg.beat_type == "narration":
            if run and run[-1].page_index != seg.page_index:
                _flush_seg_run()
            run.append(seg)
        else:
            _flush_seg_run()
            out.append(seg)
    _flush_seg_run()

    page_orders: dict[int, int] = {}
    for seg in out:
        nxt_order = page_orders.get(seg.page_index, 0) + 1
        page_orders[seg.page_index] = nxt_order
        seg.order = nxt_order
    return out


def _split_chunk_with_para(
    chunk: str,
    *,
    base_para: int,
    after_quote: bool,
    before_quote: bool,
    people: list[PersonRecord],
    protag_id: str,
    pronoun_map: dict[str, PersonRecord],
) -> list[_Piece]:
    lines = chunk.split("\n")
    non_empty_indices = [i for i, ln in enumerate(lines) if ln.strip()]
    if not non_empty_indices:
        return []
    first_ne = non_empty_indices[0]
    last_ne = non_empty_indices[-1]
    out: list[_Piece] = []
    for rel_idx in non_empty_indices:
        sub_pieces = _split_non_dialogue_piece(
            lines[rel_idx],
            after_quote=after_quote and (rel_idx == first_ne),
            before_quote=before_quote and (rel_idx == last_ne),
            people=people,
            protag_id=protag_id,
            pronoun_map=pronoun_map,
        )
        para_id = base_para + rel_idx
        for p in sub_pieces:
            p.para_id = para_id
            out.append(p)
    return out


@dataclass
class _QuoteSpan:
    start: int
    end: int
    text: str
    mid_cue: str | None = None
    mid_speaker: tuple[str, str] | None = None


def _resolve_gap_speaker_and_cue(
    gap: str,
    people: list[PersonRecord],
    protag_id: str,
    pronoun_map: dict[str, PersonRecord],
) -> tuple[tuple[str, str] | None, str | None]:
    """从同一句话中断开的插叙间奏提取说话人与【动作/神态】提示（如 `路知遥【歪了歪头】`、`你举着那板东西，`）。"""
    gap_clean = gap.strip()
    if not gap_clean:
        return None, None
    m_brk = re.search(r"【([^】]{1,28})】", gap_clean)
    outside = (gap_clean[: m_brk.start()] + gap_clean[m_brk.end() :]).strip() if m_brk else gap_clean

    gap_speaker = _resolve_subject_in_clause(gap_clean, people, protag_id, pronoun_map)
    if gap_speaker is None:
        m_voice_gap = re.match(rf"^(?:[，,]\s*)?([她他])的{_POSSESSIVE_VOICE_PAT}", gap_clean)
        if m_voice_gap:
            gap_speaker = _single_pronoun_speaker(m_voice_gap.group(1), protag_id, pronoun_map)
    if gap_speaker is None and outside:
        lead_cand = re.split(r"[，,;；：:\s【]+", outside.lstrip("，,;； "))[0].strip()
        if lead_cand == "你":
            gap_speaker = (protag_id, "你")
        elif lead_cand in ("她", "他"):
            gap_speaker = _single_pronoun_speaker(lead_cand, protag_id, pronoun_map)
        else:
            unlisted = _normalize_unlisted_name(lead_cand)
            if unlisted and unlisted not in _NON_ACTOR_CLAUSE_WORDS:
                gap_speaker = (f"speaker:{unlisted}", unlisted)

    if m_brk:
        return gap_speaker, m_brk.group(1).strip()

    # 过滤纯说话谓词分句（如「你说，」「又补充道：」），保留有画面感的简短动作/神态作【...】提示
    kept_clauses: list[str] = []
    for raw_cl in re.split(r"[，,;；：:]+", gap_clean):
        cl = raw_cl.strip()
        if not cl or _is_pure_speech_tag(cl):
            continue
        kept_clauses.append(cl)
    if not kept_clauses:
        return gap_speaker, None

    cue_raw = "，".join(kept_clauses)
    cue_stripped = _strip_leading_stage_actor(cue_raw, gap_speaker[1] if gap_speaker else None)
    cue_final = _polish_stage_cue(cue_stripped or cue_raw, for_pair=True)
    if cue_final and 2 <= len(cue_final) <= 24:
        return gap_speaker, cue_final
    return gap_speaker, None


def _collect_coalesced_quotes(
    page_text: str,
    people: list[PersonRecord],
    protag_id: str,
    pronoun_map: dict[str, PersonRecord],
) -> list[_QuoteSpan]:
    """先过滤句内引用，再把同一人被中间动作/说话谓词截断的半句（如「巧克力，」你举着那板东西，「你的？」）合为一条完整对白。"""
    raw_spans: list[_QuoteSpan] = []
    for match in _QUOTED_TEXT.finditer(page_text):
        before_full = page_text[: match.start()]
        after_full = page_text[match.end() :]
        quote_text = _extract_quote_text(match)
        explicit_hit = _resolve_explicit_speaker(
            before_full,
            after_full,
            people,
            protag_id,
            pronoun_map,
            quote_text=quote_text,
        )
        if _is_inline_citation(before_full, after_full, quote_text, explicit_hit is not None):
            continue
        if quote_text:
            raw_spans.append(_QuoteSpan(start=match.start(), end=match.end(), text=quote_text))

    if len(raw_spans) <= 1:
        return raw_spans

    merged: list[_QuoteSpan] = [raw_spans[0]]
    for nxt in raw_spans[1:]:
        curr = merged[-1]
        gap = page_text[curr.end : nxt.start]
        gap_clean = gap.strip()
        curr_r = curr.text.rstrip()
        if (
            "\n" not in gap
            and curr_r.endswith(("，", ",", "、", "；", ";"))
            and len(gap_clean) <= 36
            and not gap_clean.endswith(("。", "！", "？", "!", "?"))
        ):
            before_curr = page_text[: curr.start].rsplit("\n", 1)[-1]
            curr_explicit_before = _resolve_explicit_speaker(
                before_curr,
                "",
                people,
                protag_id,
                pronoun_map,
                quote_text=curr.text,
            )
            gap_speaker, gap_cue = _resolve_gap_speaker_and_cue(gap, people, protag_id, pronoun_map)
            conflict = (
                curr_explicit_before is not None
                and gap_speaker is not None
                and curr_explicit_before[0] != gap_speaker[0]
            )
            if not conflict:
                joined_text = curr_r + nxt.text.lstrip()
                merged[-1] = _QuoteSpan(
                    start=curr.start,
                    end=nxt.end,
                    text=joined_text,
                    mid_cue=curr.mid_cue or gap_cue,
                    mid_speaker=curr.mid_speaker or curr_explicit_before or gap_speaker,
                )
                continue
        merged.append(nxt)
    return merged


def _strip_bare_speaker_prefix(chunk: str, speaker_name: str | None) -> str:
    if not speaker_name:
        return chunk
    alts = re.escape(speaker_name) if speaker_name == "你" else rf"(?:{re.escape(speaker_name)}|[她他])"
    return re.sub(rf"(?:^|(?<=\s)|(?<=[，。！？；\n])){alts}\s*[：:]?\s*$", "", chunk)


def _format_scene_mark(mark: str) -> str:
    parts = [p.strip() for p in re.split(r"[·・/|]", mark or "") if p.strip()]
    if not parts:
        return ""
    return " · ".join(parts[:3])


def _discover_page_unlisted_people(
    page_text: str,
    base_people: list[PersonRecord],
    protag_id: str,
    protag_name: str,
) -> list[PersonRecord]:
    """在整页非引号正文中发现未入账的真实姓名人物（如「温知许」「陆则衍」），供页内动作与「她/他」代词精准消歧。"""
    known_names = {protag_name.strip()} if protag_name.strip() else set()
    for p in base_people:
        known_names.update(_candidate_names(p))

    prose_only = _QUOTED_TEXT.sub("\n", page_text)
    discovered: list[PersonRecord] = []
    seen_new: set[str] = set()
    for raw_line in prose_only.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        for sent in re.split(r"[。！？!?…]+", line):
            clause = re.split(r"[，,;；]+", sent.strip(), maxsplit=1)[0].strip()
            if not clause:
                continue
            hit = _resolve_subject_in_clause(clause, [], protag_id, {})
            if hit is not None:
                cid_hit, cand_name = hit
                if (
                    not cid_hit.startswith("pronoun:")
                    and cand_name not in ("你", "她", "他")
                    and not is_placeholder_character_name(cand_name)
                    and cand_name not in known_names
                    and cand_name not in seen_new
                ):
                    seen_new.add(cand_name)
                    discovered.append(
                        PersonRecord(
                            person_id=f"speaker:{cand_name}",
                            name=cand_name,
                            role="supporting",
                            identity=cand_name,
                        )
                    )
            m_brk = re.match(r"^([\u4e00-\u9fa5]{2,4})【", clause)
            if m_brk:
                cand_name = _normalize_unlisted_name(m_brk.group(1))
                if (
                    cand_name
                    and not is_placeholder_character_name(cand_name)
                    and cand_name not in known_names
                    and cand_name not in seen_new
                ):
                    seen_new.add(cand_name)
                    discovered.append(
                        PersonRecord(
                            person_id=f"speaker:{cand_name}",
                            name=cand_name,
                            role="supporting",
                            identity=cand_name,
                        )
                    )
    return discovered


def _resolve_non_placeholder_actor(
    cid: str | None,
    raw_name: str | None,
    *,
    people: list[PersonRecord],
    protag_id: str,
    node_id: str,
    path_id: str,
    alias_map: dict[str, str],
    used_names: set[str],
) -> tuple[str | None, str | None]:
    if cid is None and raw_name is None:
        return None, None
    if cid == UNKNOWN_SPEAKER_ID or _is_unknown_stranger_label(raw_name):
        return UNKNOWN_SPEAKER_ID, UNKNOWN_SPEAKER_NAME
    base_name = (raw_name or "").strip()
    if cid in (protag_id, "__protagonist__", "pronoun:你", "pronoun:我") or base_name in ("你", "我"):
        return protag_id, "你"

    matched_person = next((p for p in people if cid and p.person_id == cid), None)
    if matched_person is not None and not is_placeholder_character_name(matched_person.name):
        return matched_person.person_id, _display_name_for_person(matched_person)

    if not is_placeholder_character_name(base_name):
        used_names.add(base_name)
        return cid or f"speaker:{base_name}", base_name

    # 若名称仍为「她/他」，优先复用当前路径已有的同性别具名配角，绝不无中生有捏造沈怀川/贺迟等新假名
    if base_name in ("她", "他") or (cid and cid.startswith(("pronoun:她", "pronoun:他"))):
        want_gender = "female" if (base_name == "她" or (cid or "").startswith("pronoun:她")) else "male"
        same_gender_people = [
            p
            for p in people
            if PersonRecord.normalized_role(p.role) != "protagonist"
            and not is_placeholder_character_name(p.name)
            and infer_person_gender(p) == want_gender
        ]
        if same_gender_people:
            chosen_existing = same_gender_people[0]
            return chosen_existing.person_id, _display_name_for_person(chosen_existing)

    # 若名称仍为「她/他/前同事/老板/旧书店老板」等占位词，分配确定性的真实中文名字
    key = cid if (cid and not cid.startswith(("pronoun:", "speaker:"))) else f"{cid or ''}:{base_name}"
    if key in alias_map:
        assigned = alias_map[key]
    else:
        hint_bits = [base_name]
        if matched_person is not None:
            hint_bits.extend([matched_person.gender, matched_person.name, matched_person.identity, matched_person.identity_hint])
        assigned = pick_character_name(
            seed=f"{node_id}:{path_id}:{key}",
            gender_hint=" ".join(x for x in hint_bits if x),
            existing_names=used_names,
        )
        alias_map[key] = assigned
        used_names.add(assigned)
    resolved_cid = matched_person.person_id if matched_person is not None else (cid or f"speaker:{assigned}")
    return resolved_cid, assigned


def build_speech_segments(
    *,
    node_id: str,
    pages: list[str],
    narrative: str,
    ledger: Ledger,
    path_id: str,
) -> list[SpeechSegment]:
    """将正文拆分为简洁不零碎的 Galgame 卡片：去除冗余说话谓词，保留人物主体与跨组【动作/神态】呈现，绝不输出无名代称。"""
    page_texts = [str(page) for page in pages if str(page).strip()]
    if not page_texts and narrative.strip():
        page_texts = [narrative]

    base_people = _visible_people(ledger, path_id)
    protag = next((p for p in base_people if PersonRecord.normalized_role(p.role) == "protagonist"), None)
    protag_id = protag.person_id if protag else "__protagonist__"
    protag_name = (protag.name if protag else "") or (ledger.anchor.protagonist_name or "")

    used_names: set[str] = {protag_name.strip()} if protag_name.strip() else set()
    for p in base_people:
        if p.name and not is_placeholder_character_name(p.name):
            used_names.add(p.name.strip())
    placeholder_alias_map: dict[str, str] = {}
    prior_discovered: list[PersonRecord] = []
    last_page_pronoun_map: dict[str, PersonRecord] = {}

    result: list[SpeechSegment] = []

    for page_index, raw_page_text in enumerate(page_texts):
        scene_match = _SCENE_MARK_RE.search(raw_page_text) or _INLINE_SCENE_MARK_RE.search(raw_page_text)
        scene_env_text = _format_scene_mark(scene_match.group(1)) if scene_match else ""
        page_text = _INLINE_SCENE_MARK_RE.sub("", _SCENE_MARK_RE.sub("", raw_page_text)).strip()

        base_and_prior = [*base_people, *prior_discovered]
        discovered = _discover_page_unlisted_people(page_text, base_and_prior, protag_id, protag_name)
        prior_discovered.extend(discovered)
        people = [*base_and_prior, *discovered]
        for p in discovered:
            used_names.add(p.name)

        non_protag_base = [p for p in base_people if PersonRecord.normalized_role(p.role) != "protagonist"]
        mentioned_real = [
            p
            for p in people
            if PersonRecord.normalized_role(p.role) != "protagonist"
            and not is_placeholder_character_name(p.name)
            and any(name != "你" and len(name) >= 2 and name in page_text for name in _candidate_names(p))
        ]
        page_unique_npc: tuple[str, str] | None = None
        if len(mentioned_real) == 1:
            page_unique_npc = (mentioned_real[0].person_id, _display_name_for_person(mentioned_real[0]))
        elif len(discovered) == 1 and not any(
            p.name in page_text for p in non_protag_base if not is_placeholder_character_name(p.name)
        ):
            page_unique_npc = (discovered[0].person_id, discovered[0].name)
        elif len(non_protag_base) == 1 and not prior_discovered:
            page_unique_npc = (non_protag_base[0].person_id, _display_name_for_person(non_protag_base[0]))

        page_pronoun_map = _page_pronoun_map(people, page_text)
        for pron, prev_person in last_page_pronoun_map.items():
            if pron in page_pronoun_map:
                continue
            anti_gender = "male" if pron == "她" else "female"
            has_same_gender_named = any(
                infer_person_gender(mp) != anti_gender
                for mp in mentioned_real
            )
            if not has_same_gender_named:
                page_pronoun_map[pron] = prev_person
        last_page_pronoun_map = {**last_page_pronoun_map, **page_pronoun_map}

        raw_pieces: list[_Piece] = []
        cursor = 0
        last_speaker: tuple[str, str] | None = None
        last_npc_speaker: tuple[str, str] | None = page_unique_npc
        last_quote_end: int | None = None
        last_consumed_after_end: int = 0
        last_quote_attributed = False

        q_spans = _collect_coalesced_quotes(page_text, people, protag_id, page_pronoun_map)
        for q_span in q_spans:
            before_full = page_text[: q_span.start]
            after_full = page_text[q_span.end :]
            effective_last_quote_end = (
                max(last_quote_end, last_consumed_after_end)
                if last_quote_end is not None and last_consumed_after_end <= q_span.start
                else last_quote_end
            )
            gap = page_text[effective_last_quote_end : q_span.start] if effective_last_quote_end is not None else None
            quote_text = q_span.text
            consumed_after_list: list[int] = []

            speaker_hit = _resolve_explicit_speaker(
                before_full,
                after_full,
                people,
                protag_id,
                page_pronoun_map,
                last_speaker=last_speaker,
                gap_since_last_quote=gap,
                quote_text=quote_text,
            )
            if speaker_hit is None and q_span.mid_speaker is not None:
                speaker_hit = q_span.mid_speaker

            if speaker_hit is None:
                speaker_hit = _resolve_context_subject_speaker(
                    before_full,
                    after_full,
                    quote_text,
                    people,
                    protag_id,
                    page_pronoun_map,
                    last_dialogue_end=effective_last_quote_end,
                    last_speaker=last_speaker,
                    last_npc_speaker=last_npc_speaker,
                    consumed_after_out=consumed_after_list,
                )

            if speaker_hit is None and last_speaker is not None and gap is not None:
                gap_clean = gap.strip()
                if (
                    (not gap_clean or _PURE_SPEECH_TAG_RE.match(gap_clean))
                    and not _has_rejected_explicit_speaker(before_full.rstrip())
                ):
                    if last_speaker[0] != protag_id:
                        speaker_hit = (protag_id, "你")
                    elif last_npc_speaker is not None:
                        speaker_hit = last_npc_speaker

            before_chunk = page_text[cursor : q_span.start]
            is_inner_quote = _is_inner_thought_quote(before_full, after_full)
            explicit_cue: str | None = None
            cue_match = _BRACKET_STAGE_CUE_END_RE.search(before_chunk)
            m_head_cue = _BRACKET_STAGE_CUE_HEAD_RE.match(quote_text)
            if cue_match and not m_head_cue:
                explicit_cue = cue_match.group(1).strip()
                before_chunk = _strip_bare_speaker_prefix(
                    before_chunk[: cue_match.start()],
                    None if is_inner_quote else (speaker_hit[1] if speaker_hit else None),
                )
            elif speaker_hit is not None and not is_inner_quote:
                before_chunk = _strip_bare_speaker_prefix(before_chunk, speaker_hit[1])

            if before_chunk.strip():
                raw_pieces.extend(
                    _split_chunk_with_para(
                        before_chunk,
                        base_para=page_text[:cursor].count("\n"),
                        after_quote=last_quote_attributed,
                        before_quote=bool(speaker_hit) and not is_inner_quote,
                        people=people,
                        protag_id=protag_id,
                        pronoun_map=page_pronoun_map,
                    )
                )

            if quote_text:
                chosen_cue = explicit_cue or q_span.mid_cue
                if m_head_cue:
                    final_quote = _format_paired_text(m_head_cue.group(1), m_head_cue.group(2))
                elif chosen_cue:
                    final_quote = _format_paired_text(chosen_cue, quote_text)
                else:
                    final_quote = quote_text
                rejected_quote = _has_rejected_explicit_speaker(before_full.rstrip())
                quote_para = page_text[: q_span.start].count("\n")
                if is_inner_quote:
                    raw_pieces.append(
                        _Piece(
                            text=final_quote,
                            character_id=None,
                            speaker_name=None,
                            beat_type="inner",
                            para_id=quote_para,
                        )
                    )
                    last_quote_attributed = False
                elif speaker_hit is not None:
                    cid, sname = speaker_hit
                    raw_pieces.append(
                        _Piece(
                            text=final_quote,
                            character_id=cid,
                            speaker_name=sname,
                            beat_type="dialogue",
                            subject_hint=speaker_hit,
                            para_id=quote_para,
                        )
                    )
                    last_speaker = speaker_hit
                    if cid != protag_id:
                        last_npc_speaker = speaker_hit
                    last_quote_attributed = True
                    last_quote_end = q_span.end
                    last_consumed_after_end = (
                        q_span.end + consumed_after_list[-1]
                        if consumed_after_list
                        else 0
                    )
                else:
                    raw_pieces.append(
                        _Piece(
                            text=final_quote,
                            character_id=None,
                            speaker_name=None,
                            beat_type="dialogue",
                            rejected_actor=rejected_quote,
                            para_id=quote_para,
                        )
                    )
                    last_speaker = None
                    last_quote_attributed = False
                    last_quote_end = q_span.end
                    last_consumed_after_end = 0
            cursor = q_span.end

        tail_chunk = page_text[cursor:]
        if tail_chunk.strip():
            raw_pieces.extend(
                _split_chunk_with_para(
                    tail_chunk,
                    base_para=page_text[:cursor].count("\n"),
                    after_quote=last_quote_attributed,
                    before_quote=False,
                    people=people,
                    protag_id=protag_id,
                    pronoun_map=page_pronoun_map,
                )
            )

        if not raw_pieces and page_text.strip():
            raw_pieces.extend(
                _split_chunk_with_para(
                    page_text.strip(),
                    base_para=0,
                    after_quote=False,
                    before_quote=False,
                    people=people,
                    protag_id=protag_id,
                    pronoun_map=page_pronoun_map,
                )
            )

        paired_pieces = _merge_and_split_narration_pieces(
            _merge_short_group2_pieces(
                _ensure_character_beat_actors(
                    _merge_cross_group_pairs(raw_pieces),
                    protag_id=protag_id,
                    unique_npc=page_unique_npc,
                )
            )
        )
        people_by_id = {p.person_id: p for p in people}
        for pc in paired_pieces:
            if pc.beat_type not in ("dialogue", "action", "expression") or not pc.character_id:
                continue
            if pc.character_id == UNKNOWN_SPEAKER_ID:
                continue
            p_rec = people_by_id.get(pc.character_id)
            if p_rec is None or PersonRecord.normalized_role(p_rec.role) == "protagonist":
                continue
            p_g = infer_person_gender(p_rec, speaker_name=pc.speaker_name, character_id=pc.character_id)
            if p_g == "female":
                last_page_pronoun_map["她"] = p_rec
            elif p_g == "male":
                last_page_pronoun_map["他"] = p_rec

        if scene_env_text and (not paired_pieces or paired_pieces[0].beat_type != "environment"):
            paired_pieces.insert(
                0,
                _Piece(
                    text=scene_env_text,
                    character_id=None,
                    speaker_name=None,
                    beat_type="environment",
                ),
            )

        order = 0
        people_by_id = {p.person_id: p for p in people}
        for piece in paired_pieces:
            cleaned_text = _strip_card_trailing_punctuation(piece.text)
            if not cleaned_text:
                continue
            order += 1
            if piece.beat_type in ("narration", "environment", "inner") or piece.character_id is None:
                final_cid, final_sname = None, None
                seg_gender: Literal["female", "male", "neutral"] | None = None
            else:
                final_cid, final_sname = _resolve_non_placeholder_actor(
                    piece.character_id,
                    piece.speaker_name,
                    people=people,
                    protag_id=protag_id,
                    node_id=node_id,
                    path_id=path_id,
                    alias_map=placeholder_alias_map,
                    used_names=used_names,
                )
                if final_cid == UNKNOWN_SPEAKER_ID:
                    quote_core = _BRACKET_STAGE_CUE_HEAD_RE.sub("", cleaned_text).strip()
                    pos = page_text.find(quote_core[:12]) if quote_core else -1
                    local_ctx = page_text[max(0, pos - 140) : pos] if pos >= 0 else ""
                    prose_ctx = _QUOTED_TEXT.sub(" ", local_ctx)
                    f_cnt = len(_FEMALE_HINT_RE.findall(prose_ctx))
                    m_cnt = len(_MALE_HINT_RE.findall(prose_ctx))
                    if f_cnt > m_cnt:
                        seg_gender = "female"
                    elif m_cnt > f_cnt:
                        seg_gender = "male"
                    else:
                        seg_gender = None
                else:
                    seg_gender = infer_person_gender(
                        people_by_id.get(final_cid) if final_cid else None,
                        speaker_name=final_sname,
                        character_id=final_cid,
                        narrative=page_text,
                    )
                    if seg_gender is None and final_cid:
                        pron_f = page_pronoun_map.get("她")
                        pron_m = page_pronoun_map.get("他")
                        is_f_map = pron_f is not None and pron_f.person_id == final_cid
                        is_m_map = pron_m is not None and pron_m.person_id == final_cid
                        if is_f_map and not is_m_map:
                            seg_gender = "female"
                        elif is_m_map and not is_f_map:
                            seg_gender = "male"
            beat_type = piece.beat_type
            if beat_type == "dialogue" and not _has_spoken_dialogue(cleaned_text):
                if "【" in cleaned_text and "】" in cleaned_text:
                    beat_type = "action"
                    cleaned_text = _format_standalone_stage_text(cleaned_text, final_sname)
                else:
                    beat_type = "narration"
                    final_cid = None
                    final_sname = None
                    seg_gender = None
            elif beat_type in ("action", "expression"):
                cleaned_text = _format_standalone_stage_text(cleaned_text, final_sname)
            cleaned_text = _normalize_segment_second_person_text(beat_type, cleaned_text)
            result.append(
                SpeechSegment(
                    segment_id=f"{node_id}:p{page_index}:s{order}",
                    page_index=page_index,
                    order=order,
                    speaker_type="character" if final_cid else "narrator",
                    character_id=final_cid,
                    speaker_name=final_sname,
                    beat_type=beat_type,
                    speaker_gender=seg_gender,
                    text=cleaned_text,
                )
            )

    return result


def _normalize_segment_second_person_text(beat_type: str, text: str) -> str:
    """仅对叙述/心理/动作/神态/环境卡片及 dialogue 开头的【舞台提示】做第二人称净化，不动台词正文。"""
    if not text:
        return text
    if beat_type in ("narration", "environment", "inner", "action", "expression"):
        return normalize_narration_second_person(text)
    if beat_type == "dialogue":
        m_head = _BRACKET_STAGE_CUE_HEAD_RE.match(text.strip())
        if m_head:
            cue = normalize_narration_second_person(m_head.group(1))
            body = m_head.group(2).strip()
            return _format_paired_text(cue, body)
    return text


_VALID_BEAT_TYPES: set[str] = {
    "dialogue",
    "action",
    "expression",
    "inner",
    "environment",
    "narration",
}

_SEGMENT_ATTR_SYSTEM = (
    "你是互动小说（Galgame）的「对话卡片人物归属与声线性别校准器」。\n"
    "给定账本人物名单 characters（含已知性别与身份）、本幕完整故事正文全部页面 pages、当前批次需核对的页码 target_pages，以及已拆好的卡片列表 cards：\n"
    "注意：cards 中刻意不提供预设说话人（避免被正则误导），其中 hint_type 也仅作卡片划分参考；你必须通读 pages 中的本幕全部页面并结合上下文做深度逻辑推理，独立给出每张卡的真实归属！\n"
    "为每张卡片输出最终的 beat_type、speaker 与 gender：\n"
    "1. beat_type 取值必须为 dialogue / action / expression / inner / environment / narration 之一：\n"
    "   - dialogue：直接对白（含 `【动作/神态】 对白`；严禁把心理描写误标为 dialogue，否则会触发 TTS 语音朗读）\n"
    "   - action：仅限单一人物简短、具体、可直接表演的肢体动作（如伸手递杯子、抬手拨头发、撑开伞等；通常不超过20字）\n"
    "   - expression：仅限单一人物简短、明确的面部神态/眼神反应（如皱眉、偏头微笑、看着她等；通常不超过18字）\n"
    "   - inner：人物心理想法/记忆联想/内心吐槽与感受（含所有原文没有中文引号「」/“”包裹的 `你【动作】 独白`，如 `你【没接话】 懂什么……`、`你【站在原地】 完了……`、`你【张了张嘴】 话到嘴边……`，以及「忽然想起来……」「心里想/暗想/默念」等；纯客观肢体动作且无内心声音可标 narration，但绝不可标为 dialogue）\n"
    "   - environment：纯粹环境/时间/天气/场地氛围或路人背景描写\n"
    "   - narration：一切比喻句、群体拥挤画面、长句叙述、解释性从句、屏幕未发出的输入框草稿/群聊匿名消息/旁白转述句子、以及不适合拆成舞台【】提示的描写（例如「连廊里的人挤得像被塞进同一个罐头」「是眼睛先弯起来、嘴角才跟上的那种」），严禁误标成 action、expression 或 dialogue！\n"
    "2. speaker 与 gender 规则（至关重要）：\n"
    "   - gender 取值必须为 \"female\" / \"male\" / \"neutral\" 之一。\n"
    "   - 只要 beat_type 是 dialogue / action / expression 之一，speaker 必须从上方 characters 人物档案中选取具体中文姓名（主角一律写「你」，严禁写「我」，配角写档案/正文中的真实中文姓名如「路知遥」「江叙」），严禁凭空编造人物档案和正文里都不存在的人名；配角 gender 必须尽可能明确填写 \"female\" 或 \"male\"（主角必须与 characters 中主角性别完全一致；配角根据称谓/她他代词/语境判断，确无法判断才填 \"neutral\"）。\n"
    "   - 姓名与称呼一致校验：若正文里主角或旁人明确称呼了某人的真名（例如喊「江叙」），必须严格沿用该真名作为 speaker，绝不可混用档案里误起的另一个名字。\n"
    "   - 全章在场人物追踪：遇到后续页面仅写「她/他」时，必须向前追溯前几页正在现场对话的主导人物，严禁被顺带提及的远景人物（例如「客厅里你妈没走远」「越过你妈」「想起某人」）抢占代词归属！\n"
    "   - 呼语与谈论对象绝非说话人：台词开头的问候/呼语对象（如「阿姨好。陈屿在吗」里的阿姨、陈屿）以及被谈论的第三人（如「她填的哪儿」「周予安呢」）绝不是说话人本人。\n"
    "   - 第三人称自指拦截：说话人不会用第三人称「她/他」指代自己（例如「你敢不敢先告诉她」里的她指向客厅里的妈妈，绝不可能是妈妈本人说的话）。\n"
    "   - 主角真名兼容：若正文直呼主角名字（如「陈屿」）且与 characters 中主角原名不同，只要文中「你」就是被喊该名的人，主角本人说的话一律标「你」，直呼该名的人一律为配角。\n"
    "   - 若 beat_type 是 inner（心理描写），输出其心理主体的 gender（\"female\" / \"male\"）并在 speaker 暂填主体名以助性别对齐；放心，客户端展示心理卡片左上角仍保持不显示人名。\n"
    "   - 尚未揭晓名字的陌生人规范：遇到刚出场、正文中尚未点出真实姓名的陌生人（如黑影、蒙面人、神秘人、矮个男人、路遇陌生人、未报姓名的声音，即便后文才揭晓姓名），在其姓名正式揭晓之前的台词/动作/神态卡片，speaker 必须填写 \"???\"，严禁用前序其他角色名字覆盖，也严禁提前剧透后文名字或凭空编造正文未出现的假名；同时仍须结合上下文（如「矮个男人」「女声」「他/她」）尽量给出明确的 gender（\"male\" / \"female\"）。\n"
    "   - 严禁把「她」「他」「前同事」「老板」「对象」「房东」「同事」作为 speaker！对这些已有具体关系/身份但暂缺本名的长期配角，可沿用账本或上下文称谓起名，但对真正的陌生人一律标 \"???\"。\n"
    "   - 若出现「你的朋友…」「你们…」「走廊有人…」等无法归属单人的表述，判为 narration 或 environment，speaker 设为 \"\"，gender 设为 \"neutral\"。\n"
    "   - 凡是 narration / environment，speaker 一律为 \"\"，gender 为 \"neutral\"。\n"
    "   - 相邻对白 A/B 防互换校验：面对问答或连续交替对白，必须结合称呼（直呼主角姓名或「你」的人绝不是主角）、问答逻辑与紧随其后的「某某的声音响起 / 你抬头，她……」逐句核对，绝不可因两句之间夹着上一说话人的动作描写而把后续整段对话的 A/B 归属整体颠倒！\n"
    "   - 舞台提示校验：若 dialogue 卡片开头【...】误把**听话人**的动作拼到了**说话人**的台词前（动作主语与说话人不是同一人），必须返回 \"cue\":\"\" 以剥离该误拼动作（绝不篡改对白正文）；若【动作/神态】残缺或不合逻辑，返回修正后的 \"cue\"。\n"
    "   - 对话内容与说话人 1 对 1 强核对：每句台词里的称呼语（如「师父」「您」「小友」）、自称（如「老夫」「奴家」「我」）与上下文动作必须和标注的 speaker 身份完全一致，严禁把相邻两人的对话张冠李戴；纯 `【...】` 动作描写无任何台词时严禁标成 dialogue，必须标 action 或 expression。\n"
    "只输出严格合法 JSON：{\"cards\":[{\"idx\":0,\"beat_type\":\"dialogue\",\"speaker\":\"路知遥\",\"gender\":\"female\"},...]}。"
)


_STAGE_NON_ACTION_GUARD_RE = re.compile(
    r"(?:像被|像是|像在|仿佛|如同|普通到|的那种$|^是在|^连廊|^走廊|^空气|^语气)"
)


def _text_appears_quoted_in_page(seg_text: str, page_text: str) -> bool:
    """判断卡片核心正文是否确实作为引号对白出现在原页文本中，防止无引号心理描写被误升格为 dialogue。"""
    if not page_text:
        return False
    core = _BRACKET_STAGE_CUE_HEAD_RE.sub("", seg_text.strip()).strip()
    core_norm = re.sub(r"[【】\s「」『』“”\"'。！？!?…，,;；：:、]+", "", core)
    if not core_norm:
        return False
    probe = core_norm[:8]
    for qm in _QUOTED_TEXT.finditer(page_text):
        if _is_inner_thought_quote(page_text[: qm.start()], page_text[qm.end() :]):
            continue
        q_body = re.sub(r"[\s「」『』“”\"'。！？!?…，,;；：:、]+", "", _extract_quote_text(qm))
        if not q_body:
            continue
        if (
            core_norm in q_body
            or (q_body in core_norm and len(q_body) >= len(core_norm) * 0.6)
            or (len(probe) >= 4 and probe in q_body)
        ):
            return True
    return False


def _resolve_llm_speaker(
    raw_speaker: str,
    *,
    people: list[PersonRecord],
    protag_id: str,
    page_pronoun_map: dict[str, PersonRecord],
    placeholder_map: dict[str, str] | None = None,
    used_names: set[str] | None = None,
    seed_prefix: str = "",
) -> tuple[str, str] | None:
    name = str(raw_speaker or "").strip()
    if not name or name in {"空", "无", "旁白", "环境", "None", "null"}:
        return None
    if _is_unknown_stranger_label(name):
        return UNKNOWN_SPEAKER_ID, UNKNOWN_SPEAKER_NAME
    protag = next((p for p in people if p.person_id == protag_id or PersonRecord.normalized_role(p.role) == "protagonist"), None)
    if name in ("你", "我", "我们", "你们") or (protag is not None and name == (protag.name or "").strip()):
        return protag_id, "你"
    for p in people:
        if name in _candidate_names(p):
            disp = _display_name_for_person(p)
            if not is_placeholder_character_name(disp):
                return p.person_id, disp
    if name in ("她", "他"):
        mapped = page_pronoun_map.get(name)
        if mapped is not None and not is_placeholder_character_name(mapped.name):
            return mapped.person_id, _display_name_for_person(mapped)
    if is_placeholder_character_name(name):
        return UNKNOWN_SPEAKER_ID, UNKNOWN_SPEAKER_NAME
    cleaned = _normalize_unlisted_name(name) or name
    return f"speaker:{cleaned}", cleaned


def _batch_needs_deep_thinking(
    batch: list[tuple[int, SpeechSegment]],
    non_protag_count: int,
) -> bool:
    """仅对多角色密集交互或存在多人名未知/占位说话人的高复杂度批次启用深度思考。

    线上同批实测：常规 1~2 人场景开启思考耗时 ~13~39s（且高概率思考写爆 max_tokens 触发空返回重试），
    而关闭思考仅 ~1.7s 且对白归属与类型完全准确；仅在含主角 ≥3 人同场且对白/未知角色密集时才按需开思考。
    """
    if non_protag_count < 2:
        return False
    dialogue_segs = [seg for _, seg in batch if (seg.beat_type or "") == "dialogue"]
    if len(dialogue_segs) >= 4:
        return True
    ambiguous_cnt = sum(
        1
        for seg in dialogue_segs
        if not (seg.speaker_name or "").strip()
        or seg.speaker_name == UNKNOWN_SPEAKER_NAME
        or is_placeholder_character_name(seg.speaker_name or "")
    )
    return ambiguous_cnt >= 2


async def attribute_speech_segments_with_llm(
    llm: Any,
    *,
    pages: list[str],
    segments: list[SpeechSegment],
    ledger: Ledger,
    path_id: str,
) -> bool:
    """在节点生成期通过结构化 LLM 为每一张卡片确认描写类型与所属人（旁白/环境一律清空）。"""
    import asyncio
    import json

    if llm is None or not getattr(llm, "is_live", False) or not segments:
        return False

    people = _visible_people(ledger, path_id)
    non_protag_count = sum(
        1 for p in people if PersonRecord.normalized_role(p.role) != "protagonist"
    )
    protag = next((p for p in people if PersonRecord.normalized_role(p.role) == "protagonist"), None)
    protag_id = protag.person_id if protag else "__protagonist__"
    protag_name = (protag.name if protag else "") or (ledger.anchor.protagonist_name or "主角")

    protag_gender_raw = (protag.gender if protag else "") or ledger.anchor.gender or ""
    protag_gender = _normalize_speaker_gender(protag_gender_raw)
    protag_gender_label = {"female": "女", "male": "男"}.get(protag_gender or "", "未知")
    roster = [f"「你」（主角，原名：{protag_name}，性别：{protag_gender_label}）"]
    for p in people:
        if PersonRecord.normalized_role(p.role) == "protagonist":
            continue
        p_gender = infer_person_gender(p, narrative="\n".join(str(x or "") for x in pages))
        p_gender_label = p.gender or ({"female": "女", "male": "男"}.get(p_gender or "", ""))
        meta = "/".join(x for x in (p.role, p_gender_label, p.identity) if x)
        roster.append(f"{_display_name_for_person(p)}（{meta or '配角'}）")

    clean_pages: dict[int, str] = {}
    for p_idx, p_text in enumerate(pages):
        clean_pages[p_idx] = _INLINE_SCENE_MARK_RE.sub("", _SCENE_MARK_RE.sub("", str(p_text or ""))).strip()

    # 按 page_index 边界聚合小批次（每批 <= 18 张卡；仅当单页超 22 张时再按 18 张切分）。
    page_groups: list[list[tuple[int, SpeechSegment]]] = []
    cur_page_id: int | None = None
    for idx, seg in enumerate(segments):
        if cur_page_id != seg.page_index or not page_groups:
            page_groups.append([(idx, seg)])
            cur_page_id = seg.page_index
        else:
            page_groups[-1].append((idx, seg))

    batches: list[list[tuple[int, SpeechSegment]]] = []
    cur: list[tuple[int, SpeechSegment]] = []
    for grp in page_groups:
        if len(grp) > 22:
            if cur:
                batches.append(cur)
                cur = []
            for start in range(0, len(grp), 18):
                batches.append(grp[start : start + 18])
            continue
        if cur and len(cur) + len(grp) > 18:
            batches.append(cur)
            cur = []
        cur.extend(grp)
    if cur:
        batches.append(cur)

    # 复杂度分级调度：需深度思考的高复杂批次再细拆成 <= 10 张/批，防止思考写爆 6144 token 重试；
    # 常规批次保持 <= 18 张/批并显式关闭思考直出。
    dispatch_batches: list[tuple[list[tuple[int, SpeechSegment]], bool]] = []
    for b in batches:
        needs_thinking = _batch_needs_deep_thinking(b, non_protag_count)
        if needs_thinking and len(b) > 10:
            for start in range(0, len(b), 10):
                dispatch_batches.append((b[start : start + 10], True))
        else:
            dispatch_batches.append((b, needs_thinking))

    chat_sig = inspect.signature(llm.chat_json)
    supports_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in chat_sig.parameters.values())
    sem = asyncio.Semaphore(6)

    all_clean_pages: dict[str, str] = {
        str(p_idx): clean_pages[p_idx]
        for p_idx in sorted(clean_pages)
        if clean_pages.get(p_idx)
    }

    async def _run_batch(
        batch: list[tuple[int, SpeechSegment]],
        needs_thinking: bool,
    ) -> list[dict[str, Any]]:
        batch_page_indices = sorted({seg.page_index for _, seg in batch})
        payload = {
            "characters": roster,
            "target_pages": batch_page_indices,
            "pages": all_clean_pages,
            "cards": [
                {
                    "idx": idx,
                    "page": seg.page_index,
                    "hint_type": seg.beat_type or "narration",
                    "text": seg.text,
                }
                for idx, seg in batch
            ],
        }
        user_prompt = json.dumps(payload, ensure_ascii=False)
        supports_thinking_flag = supports_varkw or "enable_thinking" in chat_sig.parameters
        supports_disable_flag = supports_varkw or "disable_thinking" in chat_sig.parameters
        call_kwargs: dict[str, Any] = {
            "temperature": 0.1,
            "max_tokens": (
                6144 if (needs_thinking and supports_thinking_flag) else 2000
            ),
        }
        if needs_thinking:
            if supports_thinking_flag:
                call_kwargs["enable_thinking"] = True
            if supports_varkw or "read_timeout" in chat_sig.parameters:
                call_kwargs["read_timeout"] = 60.0
        else:
            if supports_thinking_flag:
                call_kwargs["enable_thinking"] = False
            if supports_disable_flag:
                call_kwargs["disable_thinking"] = True
            if supports_varkw or "read_timeout" in chat_sig.parameters:
                call_kwargs["read_timeout"] = 45.0
        if supports_varkw or "prefer_providers" in chat_sig.parameters:
            call_kwargs["prefer_providers"] = ("deepseek",)
        async with sem:
            data = await llm.chat_json(
                _SEGMENT_ATTR_SYSTEM,
                user_prompt,
                **call_kwargs,
            )
        if isinstance(data, dict) and isinstance(data.get("cards"), list):
            return [item for item in data["cards"] if isinstance(item, dict)]
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
        return []

    batch_results = await asyncio.gather(
        *(_run_batch(b, needs_thinking) for b, needs_thinking in dispatch_batches),
        return_exceptions=True,
    )
    by_idx: dict[int, dict[str, Any]] = {}
    for b_idx, res in enumerate(batch_results):
        if isinstance(res, Exception):
            logger.warning(
                "attribute_speech_segments_with_llm batch %d/%d failed (%s): %s",
                b_idx + 1,
                len(dispatch_batches),
                type(res).__name__,
                str(res)[:200],
            )
            continue
        if isinstance(res, list):
            for item in res:
                raw_idx = item.get("idx")
                if isinstance(raw_idx, int) and 0 <= raw_idx < len(segments):
                    by_idx[raw_idx] = item
    if not by_idx:
        return False

    page_maps: dict[int, dict[str, PersonRecord]] = {
        p_idx: _page_pronoun_map(people, p_text)
        for p_idx, p_text in clean_pages.items()
    }
    people_by_id = {p.person_id: p for p in people}
    full_narrative = "\n".join(clean_pages.get(i, "") for i in sorted(clean_pages))
    gender_votes: dict[str, Counter[str]] = {}

    llm_placeholder_map: dict[str, str] = {}
    llm_used_names: set[str] = {protag_name} if protag_name else set()
    for p in people:
        if p.name and not is_placeholder_character_name(p.name):
            llm_used_names.add(p.name)

    changed = False
    for idx, seg in enumerate(segments):
        if _has_rejected_subject_prefix(seg.text) or _SCENE_CROWD_RE.match(seg.text):
            continue
        item = by_idx.get(idx)
        if not item:
            continue
        raw_beat = str(item.get("beat_type") or "").strip().lower()
        new_beat: BeatType = (
            raw_beat  # type: ignore[assignment]
            if raw_beat in _VALID_BEAT_TYPES
            else (seg.beat_type or "narration")  # type: ignore[assignment]
        )
        # 若原本已经是显式旁白场景标识卡（如 `地点 · 时段 · 天气`），保持 environment
        if seg.beat_type == "environment" and " · " in seg.text and not re.search(r"[，。！？]", seg.text):
            new_beat = "environment"
        # 代码级守卫：无引号心理描写（inner）绝不允许被 LLM 误升格回 dialogue（否则会触发 TTS 朗读）
        if (
            seg.beat_type == "inner"
            and new_beat == "dialogue"
            and not _text_appears_quoted_in_page(seg.text, clean_pages.get(seg.page_index, ""))
        ):
            new_beat = "inner"

        item_gender = _normalize_speaker_gender(
            str(item.get("gender")) if item.get("gender") is not None else None
        )

        if new_beat in ("narration", "environment", "inner"):
            new_text = seg.text
            raw_cue = str(item.get("cue") or "").strip().strip("【】")
            if raw_cue and new_beat == "inner":
                m_head = _BRACKET_STAGE_CUE_HEAD_RE.match(new_text.strip())
                if m_head:
                    new_text = _format_paired_text(raw_cue, m_head.group(2))
            inner_gender: Literal["female", "male", "neutral"] | None = None
            if new_beat == "inner":
                pmap = page_maps.get(seg.page_index, _unique_gender_pronoun_map(people))
                raw_inner_speaker = str(item.get("speaker") or "").strip()
                resolved_inner = (
                    _resolve_llm_speaker(
                        raw_inner_speaker,
                        people=people,
                        protag_id=protag_id,
                        page_pronoun_map=pmap,
                        placeholder_map=llm_placeholder_map,
                        used_names=llm_used_names,
                        seed_prefix=path_id,
                    )
                    if raw_inner_speaker
                    else None
                )
                if item_gender in ("female", "male"):
                    inner_gender = item_gender
                    if resolved_inner is not None:
                        gender_votes.setdefault(resolved_inner[0], Counter())[item_gender] += 1
                elif resolved_inner is not None:
                    inner_gender = infer_person_gender(
                        people_by_id.get(resolved_inner[0]),
                        speaker_name=resolved_inner[1],
                        character_id=resolved_inner[0],
                        narrative=clean_pages.get(seg.page_index, full_narrative),
                    )
            if (
                seg.beat_type != new_beat
                or seg.speaker_type != "narrator"
                or seg.character_id is not None
                or seg.speaker_name is not None
                or seg.speaker_gender != inner_gender
                or seg.text != new_text
            ):
                seg.beat_type = new_beat
                seg.speaker_type = "narrator"
                seg.character_id = None
                seg.speaker_name = None
                seg.speaker_gender = inner_gender
                seg.text = new_text
                changed = True
            continue

        # 人物三类外显描写（语言/动作/神态）：必须落到明确所属人
        pmap = page_maps.get(seg.page_index, _unique_gender_pronoun_map(people))
        resolved = _resolve_llm_speaker(
            str(item.get("speaker") or ""),
            people=people,
            protag_id=protag_id,
            page_pronoun_map=pmap,
            placeholder_map=llm_placeholder_map,
            used_names=llm_used_names,
            seed_prefix=path_id,
        )
        if resolved is None:
            if seg.character_id and seg.speaker_name:
                resolved = (seg.character_id, seg.speaker_name)
            else:
                resolved = (protag_id, "你")
        cid, sname = resolved
        resolved_gender = (
            item_gender
            if item_gender in ("female", "male")
            else infer_person_gender(
                people_by_id.get(cid),
                speaker_name=sname,
                character_id=cid,
                narrative=clean_pages.get(seg.page_index, full_narrative),
            )
            or item_gender
        )
        if resolved_gender in ("female", "male") and cid != UNKNOWN_SPEAKER_ID:
            gender_votes.setdefault(cid, Counter())[resolved_gender] += 1

        new_text = seg.text
        has_cue_field = "cue" in item and item.get("cue") is not None
        raw_cue = str(item.get("cue") or "").strip().strip("【】") if has_cue_field else ""
        # 代码级硬守卫：严禁把比喻/场景/长句叙述/评价强行升成 action/expression 并乱套【】
        if new_beat in ("action", "expression"):
            probe_body = (raw_cue or seg.text).strip().strip("【】").strip()
            was_stage = seg.beat_type in ("action", "expression")
            if (
                _STAGE_NON_ACTION_GUARD_RE.search(probe_body)
                or len(probe_body) > 32
                or (not was_stage and not raw_cue and len(probe_body) > 26)
            ):
                new_beat = "narration"
                stripped_plain = probe_body
                if (
                    seg.beat_type != "narration"
                    or seg.speaker_type != "narrator"
                    or seg.character_id is not None
                    or seg.speaker_name is not None
                    or seg.speaker_gender is not None
                    or seg.text != stripped_plain
                ):
                    seg.beat_type = "narration"
                    seg.speaker_type = "narrator"
                    seg.character_id = None
                    seg.speaker_name = None
                    seg.speaker_gender = None
                    seg.text = stripped_plain
                    changed = True
                continue
        if has_cue_field and not raw_cue and new_beat == "dialogue":
            m_head = _BRACKET_STAGE_CUE_HEAD_RE.match(new_text.strip())
            if m_head:
                new_text = m_head.group(2).strip()
        elif raw_cue and new_beat == "dialogue":
            m_head = _BRACKET_STAGE_CUE_HEAD_RE.match(new_text.strip())
            if m_head:
                new_text = _format_paired_text(raw_cue, m_head.group(2))
        elif raw_cue and new_beat in ("action", "expression"):
            new_text = _format_standalone_stage_text(raw_cue, sname)
        elif new_beat in ("action", "expression"):
            new_text = _format_standalone_stage_text(new_text, sname)
        if new_beat == "dialogue" and not _has_spoken_dialogue(new_text):
            if "【" in new_text and "】" in new_text:
                new_beat = "action"
                new_text = _format_standalone_stage_text(new_text, sname)
            else:
                if (
                    seg.beat_type != "narration"
                    or seg.speaker_type != "narrator"
                    or seg.character_id is not None
                    or seg.speaker_name is not None
                    or seg.speaker_gender is not None
                ):
                    seg.beat_type = "narration"
                    seg.speaker_type = "narrator"
                    seg.character_id = None
                    seg.speaker_name = None
                    seg.speaker_gender = None
                    changed = True
                continue
        new_text = _normalize_segment_second_person_text(new_beat, new_text)
        if (
            seg.beat_type != new_beat
            or seg.speaker_type != "character"
            or seg.character_id != cid
            or seg.speaker_name != sname
            or seg.speaker_gender != resolved_gender
            or seg.text != new_text
        ):
            seg.beat_type = new_beat
            seg.speaker_type = "character"
            seg.character_id = cid
            seg.speaker_name = sname
            seg.speaker_gender = resolved_gender
            seg.text = new_text
            changed = True

    for cid, votes in gender_votes.items():
        if not votes:
            continue
        f_cnt = votes.get("female", 0)
        m_cnt = votes.get("male", 0)
        if f_cnt == m_cnt:
            continue
        winner = "女" if f_cnt > m_cnt else "男"
        person = people_by_id.get(cid)
        if person is not None and PersonRecord.normalized_role(person.role) != "protagonist":
            if _normalize_speaker_gender(person.gender) not in ("female", "male"):
                person.gender = winner
                if not (person.appearance.gender or "").strip():
                    person.appearance.gender = "女性" if winner == "女" else "男性"
                changed = True

    if backfill_ledger_person_genders(ledger, full_narrative, path_id=path_id):
        changed = True
    if sync_segment_speakers_to_ledger(ledger, segments, path_id=path_id, narrative=full_narrative):
        changed = True

    merged = merge_narration_segments(segments)
    if len(merged) != len(segments) or any(
        a.text != b.text or a.beat_type != b.beat_type for a, b in zip(merged, segments)
    ):
        segments[:] = merged
        changed = True

    return changed


def reconcile_ledger_names_with_narrative(
    ledger: Ledger,
    narrative: str,
    *,
    path_id: str = "root",
    segments: list[SpeechSegment] | None = None,
) -> bool:
    """若账本非主角人物当前姓名未出现在正文中，而其 aliases 中有正文中真实出现的中文姓名（如「江叙」），将人物姓名纠偏为正文真名。"""
    if not narrative or not narrative.strip():
        return False
    _generic = {"你", "我", "他", "她", "它", "我们", "你们", "他们", "她们", "对方", "自己", "主角"}
    visible = _visible_people(ledger, path_id)
    protag = next((p for p in visible if PersonRecord.normalized_role(p.role) == "protagonist"), None)
    protag_name = (protag.name if protag else (ledger.anchor.protagonist_name or "")).strip()
    changed = False
    renamed_by_pid: dict[str, str] = {}

    for p in [*visible, *ledger.persons]:
        if PersonRecord.normalized_role(p.role) == "protagonist":
            continue
        cur_name = (p.name or "").strip()
        if cur_name and cur_name in narrative:
            continue
        real_alias = next(
            (
                al.strip()
                for al in p.aliases
                if al
                and al.strip() != protag_name
                and is_likely_personal_name(al.strip())
                and al.strip() in narrative
            ),
            None,
        )
        if not real_alias or real_alias == cur_name:
            continue
        p.name = real_alias
        p.aliases = [al for al in p.aliases if al.strip() != real_alias]
        if (p.identity or "").strip() == cur_name:
            p.identity = real_alias
        if (p.identity_hint or "").strip() == cur_name:
            p.identity_hint = real_alias
        renamed_by_pid[p.person_id] = real_alias
        changed = True

    if renamed_by_pid and segments:
        for seg in segments:
            if seg.character_id and seg.character_id in renamed_by_pid:
                new_sname = renamed_by_pid[seg.character_id]
                if seg.speaker_name != new_sname:
                    seg.speaker_name = new_sname
                    changed = True
    return changed


def sync_segment_speakers_to_ledger(
    ledger: Ledger,
    segments: list[SpeechSegment],
    *,
    path_id: str = "root",
    node_id: str = "",
    narrative: str = "",
) -> bool:
    """将对话/动作/神态卡片中出现的具名人物双向对齐到账本 persons，消除对话有人但人物表缺失的割裂。"""
    import uuid

    changed = reconcile_ledger_names_with_narrative(ledger, narrative, path_id=path_id, segments=segments)
    visible = _visible_people(ledger, path_id)
    protag = next((p for p in visible if PersonRecord.normalized_role(p.role) == "protagonist"), None)
    protag_id = protag.person_id if protag else "__protagonist__"
    by_id = {p.person_id: p for p in ledger.persons}
    by_name: dict[str, PersonRecord] = {}
    for p in visible:
        for nm in _candidate_names(p):
            if nm and nm != "你" and nm not in by_name:
                by_name[nm] = p

    for seg in segments:
        if seg.beat_type not in ("dialogue", "action", "expression"):
            continue
        sname = (seg.speaker_name or "").strip()
        cid = (seg.character_id or "").strip()
        if (
            not sname
            or sname == "你"
            or sname in ("???", "？？？")
            or cid in (protag_id, UNKNOWN_SPEAKER_ID)
            or is_placeholder_character_name(sname)
        ):
            continue
        if cid.startswith("pronoun:"):
            continue
        person = by_id.get(cid) if cid and not cid.startswith(("speaker:", "pronoun:")) else None
        if person is None:
            person = by_name.get(sname)
        if person is None:
            # 严禁把正文里从未出现过的随机占位生成名（如沈怀川/顾清晏/贺迟）写回账本人物表
            if narrative and sname not in narrative:
                continue
            inferred_g = _normalize_speaker_gender(seg.speaker_gender) or infer_person_gender(
                speaker_name=sname, character_id=cid, narrative=narrative
            )
            gender_zh = "女" if inferred_g == "female" else ("男" if inferred_g == "male" else "")
            new_pid = f"p-{uuid.uuid4().hex[:10]}"
            person = PersonRecord(
                person_id=new_pid,
                name=sname,
                role="配角",
                gender=gender_zh,
                identity=sname,
                identity_hint=sname,
                first_seen_node=node_id or None,
                path_scope=path_id,
                path_scopes=[path_id],
            )
            ledger.persons.append(person)
            by_id[new_pid] = person
            by_name[sname] = person
            changed = True
        else:
            if not (person.gender or "").strip() and seg.speaker_gender in ("female", "male"):
                person.gender = "女" if seg.speaker_gender == "female" else "男"
                if not (person.appearance.gender or "").strip():
                    person.appearance.gender = "女性" if person.gender == "女" else "男性"
                changed = True
            if node_id and not person.first_seen_node:
                person.first_seen_node = node_id
                changed = True

        if seg.character_id != person.person_id:
            seg.character_id = person.person_id
            changed = True
        if not seg.speaker_gender:
            g = infer_person_gender(person, speaker_name=sname, narrative=narrative)
            if g in ("female", "male"):
                seg.speaker_gender = g
                changed = True
    return changed


def _build_voice_persona_dict(
    person: PersonRecord,
    *,
    authoritative_gender: Literal["female", "male", "neutral"] | None,
    protagonist_name: str = "",
) -> dict[str, Any]:
    """为角色构造供 TTSService 选声线使用的精简人设字典。"""
    gender_zh = (
        "女"
        if authoritative_gender == "female"
        else ("男" if authoritative_gender == "male" else (person.gender or ""))
    )
    name = (
        protagonist_name
        if PersonRecord.normalized_role(person.role) == "protagonist" and protagonist_name
        else (person.name or "")
    )
    out: dict[str, Any] = {}
    if name:
        out["name"] = name
    if person.role:
        out["role"] = person.role
    if gender_zh:
        out["gender"] = gender_zh
    age = (person.age or person.appearance.age_range or "").strip()
    if age:
        out["age"] = age
    identity = (person.identity or person.identity_hint or "").strip()
    if identity:
        out["identity"] = identity
    if (person.background or "").strip():
        out["background"] = person.background.strip()
    if person.traits:
        out["traits"] = [t.strip() for t in person.traits if str(t).strip()]
    features = [
        x.strip()
        for x in (*(person.appearance.distinctive_features or ()), *(person.observed_behaviors or ()))
        if str(x).strip()
    ]
    if features:
        out["features"] = features
    return out


def _resolve_authoritative_person_gender(
    person: PersonRecord,
    *,
    anchor_gender: str = "",
    protagonist_hint: str = "",
    narrative: str = "",
) -> Literal["female", "male", "neutral"] | None:
    """按权威优先级提取角色性别（账本主性别 > 外貌性别 > 主角锚定/提示 > 姓名与语境推导）。"""
    for raw in (person.gender, person.appearance.gender):
        norm = _normalize_speaker_gender(raw)
        if norm in ("female", "male"):
            return norm
    if PersonRecord.normalized_role(person.role) == "protagonist":
        for raw in (anchor_gender, protagonist_hint):
            norm = _normalize_speaker_gender(raw)
            if norm in ("female", "male"):
                return norm
    inferred = infer_person_gender(person, narrative=narrative)
    if inferred in ("female", "male"):
        return inferred
    return None


def ensure_story_voice_bindings(
    run: StoryRun,
    segments: list[SpeechSegment],
    *,
    path_id: str = "root",
    node_id: str = "",
    narrative: str = "",
    tts_service: Any | None = None,
    voices: list[dict[str, Any]] | None = None,
) -> bool:
    """统一执行「角色 1 ↔ 音色 1 ↔ 切片卡片 1」精确绑定与权威性别、年龄段校准。"""
    from app.modules.voice.service import TTSService, resolve_voice_age_group

    changed = False

    # 1. 卡片类型与空台词守卫 + 非台词清空 voice_id
    for seg in segments:
        if seg.beat_type == "dialogue" and not _has_spoken_dialogue(seg.text):
            if "【" in seg.text and "】" in seg.text:
                seg.beat_type = "action"
                seg.text = _format_standalone_stage_text(seg.text, seg.speaker_name)
            else:
                seg.beat_type = "narration"
                seg.speaker_type = "narrator"
                seg.character_id = None
                seg.speaker_name = None
                seg.speaker_gender = None
                seg.voice_id = None
            changed = True
            continue
        if seg.beat_type in ("narration", "environment", "inner"):
            if seg.voice_id is not None:
                seg.voice_id = None
                changed = True

    if segments and sync_segment_speakers_to_ledger(
        run.ledger,
        segments,
        path_id=path_id,
        node_id=node_id,
        narrative=narrative,
    ):
        changed = True

    visible = _visible_people(run.ledger, path_id)
    protag = next((p for p in visible if PersonRecord.normalized_role(p.role) == "protagonist"), None)
    if protag is None:
        protag = next((p for p in run.ledger.persons if PersonRecord.normalized_role(p.role) == "protagonist"), None)

    anchor_gender = (run.ledger.anchor.gender or "") if run.ledger and run.ledger.anchor else ""
    raw_hint = run.intent.protagonist_hint if run.intent is not None else {}
    protag_hint = (
        str(raw_hint.get("gender") or raw_hint.get("description") or "")
        if isinstance(raw_hint, dict)
        else str(raw_hint or "")
    )
    if protag is not None and _normalize_speaker_gender(protag.gender) not in ("female", "male"):
        pg = _resolve_authoritative_person_gender(
            protag,
            anchor_gender=anchor_gender,
            protagonist_hint=protag_hint,
            narrative=narrative,
        )
        if pg in ("female", "male"):
            protag.gender = "女" if pg == "female" else "男"
            if not (protag.appearance.gender or "").strip():
                protag.appearance.gender = "女性" if pg == "female" else "男性"
            changed = True

    if backfill_ledger_person_genders(run.ledger, narrative, path_id=path_id):
        changed = True

    by_id = {p.person_id: p for p in run.ledger.persons}
    by_name: dict[str, PersonRecord] = {}
    for p in [*visible, *run.ledger.persons]:
        for nm in _candidate_names(p):
            if nm and nm != "你" and nm not in by_name:
                by_name[nm] = p

    # 2. 将所有人物卡片归一到账本规范 person_id（陌生人维持 __unknown__ 且不落库）
    for seg in segments:
        if seg.beat_type not in ("dialogue", "action", "expression"):
            continue
        sname = (seg.speaker_name or "").strip()
        cid = (seg.character_id or "").strip()
        if cid == UNKNOWN_SPEAKER_ID or sname in (UNKNOWN_SPEAKER_NAME, "？？？"):
            if (
                seg.character_id != UNKNOWN_SPEAKER_ID
                or seg.speaker_name != UNKNOWN_SPEAKER_NAME
                or seg.speaker_type != "character"
            ):
                seg.character_id = UNKNOWN_SPEAKER_ID
                seg.speaker_name = UNKNOWN_SPEAKER_NAME
                seg.speaker_type = "character"
                changed = True
            continue

        is_protag_seg = (
            sname in ("你", "我", "我们", "你们")
            or cid in ("__protagonist__", "pronoun:你", "pronoun:我")
            or (
                protag is not None
                and (cid == protag.person_id or (protag.name and sname == protag.name))
            )
        )
        if is_protag_seg and protag is not None:
            if (
                seg.character_id != protag.person_id
                or seg.speaker_name != "你"
                or seg.speaker_type != "character"
            ):
                seg.character_id = protag.person_id
                seg.speaker_name = "你"
                seg.speaker_type = "character"
                changed = True
            continue

        person = by_id.get(cid)
        if person is None and sname and not is_placeholder_character_name(sname):
            person = by_name.get(sname)
            if person is not None:
                seg.character_id = person.person_id
                changed = True

        if person is None:
            if cid.startswith(("pronoun:", "speaker:")) or not cid or is_placeholder_character_name(sname):
                if (
                    seg.character_id != UNKNOWN_SPEAKER_ID
                    or seg.speaker_name != UNKNOWN_SPEAKER_NAME
                    or seg.speaker_type != "character"
                ):
                    seg.character_id = UNKNOWN_SPEAKER_ID
                    seg.speaker_name = UNKNOWN_SPEAKER_NAME
                    seg.speaker_type = "character"
                    changed = True
            continue

        expected_name = _display_name_for_person(person)
        if not sname and expected_name:
            seg.speaker_name = expected_name
            changed = True
        if seg.speaker_type != "character":
            seg.speaker_type = "character"
            changed = True

    # 3. 计算每位账本人物权威性别与权威年龄段并强制同步到卡片
    authoritative_gender: dict[str, Literal["female", "male", "neutral"] | None] = {}
    authoritative_age_raw: dict[str, str] = {}
    authoritative_age_group: dict[str, str] = {}
    protag_name = (run.ledger.anchor.protagonist_name or "") if run.ledger and run.ledger.anchor else ""
    anchor_age = (run.ledger.anchor.age or "").strip() if run.ledger and run.ledger.anchor else ""
    protag_age_hint = (
        str(raw_hint.get("age") or "").strip()
        if isinstance(raw_hint, dict)
        else ""
    )
    age_label_map = {"old": "老年", "middle_aged": "中年", "young": "青年"}

    for person in run.ledger.persons:
        g = _resolve_authoritative_person_gender(
            person,
            anchor_gender=anchor_gender,
            protagonist_hint=protag_hint,
            narrative=narrative,
        )
        authoritative_gender[person.person_id] = g
        if g in ("female", "male") and _normalize_speaker_gender(person.gender) not in ("female", "male"):
            person.gender = "女" if g == "female" else "男"
            if not (person.appearance.gender or "").strip():
                person.appearance.gender = "女性" if g == "female" else "男性"
            changed = True

        raw_age = (person.age or person.appearance.age_range or "").strip()
        if not raw_age and PersonRecord.normalized_role(person.role) == "protagonist":
            raw_age = anchor_age or protag_age_hint
        persona_probe = _build_voice_persona_dict(
            person,
            authoritative_gender=g,
            protagonist_name=protag_name,
        )
        age_grp = resolve_voice_age_group(raw_age or None, persona=persona_probe, default="young")
        display_age = raw_age or age_label_map.get(age_grp, "青年")
        authoritative_age_raw[person.person_id] = raw_age or display_age
        authoritative_age_group[person.person_id] = age_grp

    for seg in segments:
        if seg.beat_type not in ("dialogue", "action", "expression"):
            continue
        cid = (seg.character_id or "").strip()
        if cid in authoritative_gender:
            ag = authoritative_gender[cid]
            if ag in ("female", "male") and seg.speaker_gender != ag:
                seg.speaker_gender = ag
                changed = True
            target_age = authoritative_age_raw.get(cid) or "青年"
            if seg.speaker_age != target_age:
                seg.speaker_age = target_age
                changed = True
        elif cid == UNKNOWN_SPEAKER_ID and not (seg.speaker_age or "").strip():
            stranger_grp = resolve_voice_age_group(None, default="young")
            seg.speaker_age = age_label_map.get(stranger_grp, "青年")
            changed = True

    # 4. 为每位账本人物分配唯一且同性别+匹配年龄段的 concrete voice_id
    svc = tts_service if tts_service is not None else TTSService()
    if not svc.is_enabled:
        return changed
    catalog = list(voices) if voices is not None else svc.get_cached_voices()
    if svc.active_provider == "breeze" and not catalog:
        return changed

    ordered_people: list[PersonRecord] = []
    seen_pids: set[str] = set()
    if protag is not None and protag.person_id not in seen_pids:
        ordered_people.append(protag)
        seen_pids.add(protag.person_id)
    for p in visible:
        if p.person_id not in seen_pids:
            ordered_people.append(p)
            seen_pids.add(p.person_id)
    for p in run.ledger.persons:
        if p.person_id not in seen_pids:
            ordered_people.append(p)
            seen_pids.add(p.person_id)

    used_voices: set[str] = set()
    for person in ordered_people:
        pid = person.person_id
        target_gender = authoritative_gender.get(pid)
        target_age = authoritative_age_raw.get(pid)
        target_age_group = authoritative_age_group.get(pid, "young")
        existing = (run.voice_assignments.get(pid) or person.voice_id or "").strip()

        chosen: str | None = None
        is_disfavored = hasattr(svc, "is_disfavored_voice") and svc.is_disfavored_voice(existing)
        has_non_disfavored = (
            any(
                (target_gender not in ("female", "male") or v.get("gender") == target_gender)
                and not svc.is_disfavored_voice(str(v.get("voice_id") or ""))
                for v in catalog
            )
            if is_disfavored and catalog
            else False
        )
        if existing.startswith("browser:"):
            chosen = existing
        elif (
            existing
            and not has_non_disfavored
            and svc.is_voice_compatible(existing, voices=catalog)
            and existing not in used_voices
        ):
            vg = svc.get_voice_gender(existing, voices=catalog)
            gender_conflict = (
                target_gender in ("female", "male")
                and vg in ("female", "male")
                and vg != target_gender
            )
            vag = svc.get_voice_age_group(existing, voices=catalog)
            # 60 岁以上才允许使用老者音；未满 60 岁或老者错配青年音色时强制重新匹配
            age_conflict = False
            if target_age_group != "old" and vag == "old":
                age_conflict = True
            elif target_age_group == "old" and vag == "young":
                same_gender_non_young = [
                    v
                    for v in catalog
                    if v.get("gender") == target_gender
                    and str(v.get("age") or "") in ("old", "middle_aged")
                ]
                if same_gender_non_young:
                    age_conflict = True
            if not gender_conflict and not age_conflict:
                chosen = existing

        if chosen is None:
            persona_dict = _build_voice_persona_dict(
                person,
                authoritative_gender=target_gender,
                protagonist_name=protag_name,
            )
            chosen = svc.resolve_voice_id(
                None,
                gender=target_gender,
                age=target_age,
                character_id=pid,
                voices=catalog,
                persona=persona_dict or None,
                exclude_voice_ids=used_voices,
            )

        if run.voice_assignments.get(pid) != chosen:
            run.voice_assignments[pid] = chosen
            changed = True
        if person.voice_id != chosen:
            person.voice_id = chosen
            changed = True
        used_voices.add(chosen)

    # 5. 将唯一 voice_id 精确写入卡片；陌生人独立配音并尽量避开已占声线
    for seg in segments:
        if seg.beat_type not in ("dialogue", "action", "expression"):
            continue
        cid = (seg.character_id or "").strip()
        if cid in run.voice_assignments:
            target_vid = run.voice_assignments[cid]
            if seg.voice_id != target_vid:
                seg.voice_id = target_vid
                changed = True
        elif cid == UNKNOWN_SPEAKER_ID:
            existing_unk = (seg.voice_id or "").strip()
            valid_unk = (
                existing_unk
                and svc.is_voice_compatible(existing_unk, voices=catalog)
                and existing_unk not in used_voices
            )
            if valid_unk and catalog and hasattr(svc, "is_disfavored_voice") and svc.is_disfavored_voice(existing_unk):
                has_better_unk = any(
                    (seg.speaker_gender not in ("female", "male") or v.get("gender") == seg.speaker_gender)
                    and not svc.is_disfavored_voice(str(v.get("voice_id") or ""))
                    for v in catalog
                )
                if has_better_unk:
                    valid_unk = False
            if valid_unk and seg.speaker_gender in ("female", "male"):
                unk_vg = svc.get_voice_gender(existing_unk, voices=catalog)
                if unk_vg in ("female", "male") and unk_vg != seg.speaker_gender:
                    valid_unk = False
            if valid_unk:
                unk_vag = svc.get_voice_age_group(existing_unk, voices=catalog)
                if unk_vag == "old" and resolve_voice_age_group(seg.speaker_age) != "old":
                    valid_unk = False
            if not valid_unk:
                chosen_unk = svc.resolve_voice_id(
                    None,
                    gender=seg.speaker_gender,
                    age=seg.speaker_age,
                    character_id=f"__unknown__:{seg.segment_id}",
                    voices=catalog,
                    exclude_voice_ids=used_voices,
                )
                if seg.voice_id != chosen_unk:
                    seg.voice_id = chosen_unk
                    changed = True

    return changed
