"""把故事分页正文按六类描写分区与跨组规则拆分，并准确标注说话人与行为主体。"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from .models import Ledger, PersonRecord, SpeechSegment
from .protagonist_name import is_placeholder_character_name, pick_character_name

BeatType = Literal["dialogue", "action", "expression", "inner", "environment", "narration"]

_SCENE_MARK_RE = re.compile(r"^\s*---SCENE:([^\-\n]{1,40})---\s*$", re.MULTILINE)
_INLINE_SCENE_MARK_RE = re.compile(r"---SCENE:([^\-\n]{1,40})---")

_QUOTED_TEXT = re.compile(
    r"“([^”]{1,500})”|「([^」]{1,500})」|『([^』]{1,500})』|\"([^\"\n]{1,500})\""
)
_BRACKET_STAGE_CUE_END_RE = re.compile(r"【([^】]{1,28})】\s*$")
_BRACKET_STAGE_CUE_HEAD_RE = re.compile(r"^【([^】]{1,28})】\s*(.+)$", re.DOTALL)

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
    r"(?![的们俩]|手机|口袋|手里|手心|眼里|心里|心头|脸上|嘴角|耳边|脚边|脚步|心跳|呼吸|名字|视线|目光|声音|书包)"
)
_CLAUSE_SUBJECT_GUARD = r"(?![的们俩]|手机|书包|口袋)"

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

_FEMALE_HINT_RE = re.compile(r"(?:女生|女孩|少女|女子|女性|女友|学姐|学妹|女主|太太|妻子|姑娘|她)")
_MALE_HINT_RE = re.compile(r"(?:男生|男孩|少年|男子|男性|男友|学长|学弟|男主|先生|丈夫|他)")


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
    people = [
        person
        for person in ledger.persons
        if ledger.scope_matches(person.path_scope, path_id)
        or any(ledger.scope_matches(scope, path_id) for scope in person.path_scopes)
    ]
    return sorted(people, key=lambda person: len(person.name or ""), reverse=True)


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
    return out


def _single_pronoun_speaker(
    pronoun: str,
    protag_id: str,
    pronoun_map: dict[str, PersonRecord],
) -> tuple[str, str]:
    if pronoun == "你":
        return protag_id, "你"
    mapped = pronoun_map.get(pronoun)
    if mapped is not None:
        return mapped.person_id, _display_name_for_person(mapped)
    return f"pronoun:{pronoun}", pronoun


def _resolve_you_speaker(before_line: str, after_same_para: str, protag_id: str) -> tuple[str, str] | None:
    before_tail = before_line[-48:]
    after_head = after_same_para[:48]

    for pat in (
        rf"(你){_POSSESSIVE_BODY_GUARD}(?:[^，。！？；\n]{{0,12}}(?:，[^，。！？；\n]{{0,12}})?)?{_SPEECH_VERB}\s*[：:，,]?$",
        rf"(?:^|[，。！？；\s”」』\"])(你){_POSSESSIVE_BODY_GUARD}\s*[：:]$",
    ):
        for m in re.finditer(pat, before_tail):
            if not _OBJECT_PREP_RE.search(before_tail[: m.start(1)]):
                return protag_id, "你"

    m_after = re.search(
        rf"^[，。！？； \t]*(你){_POSSESSIVE_BODY_GUARD}(?:[^，。！？；\n]{{0,16}}(?:，[^，。！？；\n]{{0,16}})?)?{_SPEECH_VERB}",
        after_head,
    )
    if m_after and not _OBJECT_PREP_RE.search(after_head[: m_after.start(1)]):
        return protag_id, "你"
    return None


_NON_NAME_INITIAL_CHARS = frozenset(
    "你我他她它是很再太更最还就都才又也已正刚快慢并却虽因为把被让给从到往向对在有无这那怎谁什哪另各某每几两一连"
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
_FORBIDDEN_NAME_CHARS = frozenset(
    "你我他她它们齐着的了地得在把被从对向跟与和或但只就才又也因虽若让给有没不很再太更最正刚都连个些种样点半两三四五六七八九十百千万"
)
_TWO_CHAR_BAD_SUFFIX_CHARS = frozenset(
    "声光风雨天夜色桌门窗手脚腿眼眉唇嘴脸头身心里边外前后上下中内时分秒年日周月气味音字句段话事物件品式向面便法"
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
    "手机", "屏幕", "纸条", "课桌", "黑板", "粉笔", "书包", "门禁", "钥匙", "风声", "灯光", "高楼", "长发", "短发",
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
        r"^(?:这时候|这时|于是|随后|接着|然后|忽然|突然|不过|可是|但是|但|然而|只是|当即|说着|说完|而|却|(?:旁边|身旁|身边|对面|身后|面前|门口|窗边)的)[，,\s]*",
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
    if re.match(rf"^你{_CLAUSE_SUBJECT_GUARD}", c):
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
) -> tuple[str, str] | None:
    before_no_cue = _BRACKET_STAGE_CUE_END_RE.sub("", before_full.rstrip(" \t"))
    before_current_para = before_no_cue.rsplit("\n", 1)[-1].strip()
    before_clean = before_no_cue.rstrip()
    if _has_rejected_explicit_speaker(before_clean):
        return None

    after_same_para = after_full.split("\n", 1)[0].strip()
    if after_same_para:
        for person in people:
            for name in _candidate_names(person):
                guard = _POSSESSIVE_BODY_GUARD if len(name) == 1 else ""
                if re.match(rf"^{re.escape(name)}{guard}(?:说完(?:这[一]?[句番]?话)?|说完就|说完[，。])", after_same_para):
                    return person.person_id, _display_name_for_person(person)
        m_say_done = re.match(
            rf"^([你她他]){_POSSESSIVE_BODY_GUARD}(?:说完(?:这[一]?[句番]?话)?|说完就|说完[，。])",
            after_same_para,
        )
        if m_say_done:
            return _single_pronoun_speaker(m_say_done.group(1), protag_id, pronoun_map)

    raw_since_last_dlg = before_clean[last_dialogue_end or 0 :]
    if after_same_para and not before_current_para and not re.search(r"[：:]\s*[“「『\"]", after_same_para):
        first_clause = re.split(r"[，,;；。！？]", after_same_para, maxsplit=1)[0]
        hit_after = _resolve_subject_in_clause(first_clause, people, protag_id, pronoun_map)
        if hit_after is not None:
            return hit_after
        non_protag = [p for p in people if PersonRecord.normalized_role(p.role) != "protagonist"]
        if (
            len(non_protag) == 1
            and "你" in quote_text
            and re.match(r"^你(?:脚步顿了一下|脚步一顿|顿了一下|顿了顿|愣了一下|微怔|一愣)", first_clause)
        ):
            p = non_protag[0]
            return p.person_id, _display_name_for_person(p)

    since_last_dlg = raw_since_last_dlg.strip()
    if since_last_dlg:
        last_para = since_last_dlg.rsplit("\n", 1)[-1].strip()
        if last_para and not _PURE_SPEECH_TAG_RE.match(last_para):
            if _FOLLOWUP_MSG_RE.match(last_para) and last_speaker is not None:
                return last_speaker
            sents = [m.group(0).strip() for m in _SENTENCE_SPLIT_RE.finditer(last_para) if m.group(0).strip()]
            for sent in reversed(sents[-2:]):
                clauses = [c.strip() for c in re.split(r"[，,;；]+", sent) if c.strip()]
                for cl in reversed(clauses):
                    hit = _resolve_subject_in_clause(cl, people, protag_id, pronoun_map)
                    if hit is not None:
                        return hit
            if _DEVICE_PING_RE.search(last_para) and last_npc_speaker is not None:
                return last_npc_speaker

    if not before_clean:
        next_non_empty = next(
            (ln.strip() for ln in after_full.lstrip("\r\n").splitlines() if ln.strip()),
            "",
        )
        if next_non_empty and not next_non_empty.startswith(("“", "「", "『", '"')):
            if re.match(r"^[\u4e00-\u9fa5]{2,4}[，,]", quote_text) or "你" in quote_text:
                first_next = re.split(r"[，,;；。！？]", next_non_empty, maxsplit=1)[0]
                hit_next = _resolve_subject_in_clause(first_next, people, protag_id, pronoun_map)
                if hit_next is not None and hit_next[0] != protag_id:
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
    if has_explicit_speaker:
        return False
    prev_char = before_full[-1:] if before_full else ""
    next_char = after_full[:1] if after_full else ""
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

    named_hit = _resolve_unlisted_named_speaker(before_line, after_same_para, quote_text, pronoun_map)
    if named_hit is not None:
        return named_hit

    if last_speaker is not None and gap_since_last_quote is not None and "\n" not in gap_since_last_quote:
        if _CONTINUATION_GAP_RE.search(gap_since_last_quote):
            return last_speaker

    return None


def _classify_clause(clause: str) -> BeatType:
    """将单句/短分句归入五大非对白描写类型之一：环境 / 心理 / 神态 / 动作 / 旁白。"""
    text = clause.strip()
    if not text:
        return "narration"
    if _SCENE_CROWD_RE.match(text):
        return "environment"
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
        # 心理句尾的无新主语揣测延续 clause（如「心里一沉，这下被看穿了」）允许留在同张心理卡
        if (
            prev_kind == "inner"
            and curr_kind == "narration"
            and not has_curr_subject
            and (
                prev_text.rstrip("，,;；").endswith(("心里想", "心想", "暗想", "暗道", "觉得", "猜想"))
                or bool(re.search(r"(?:不会|难道|怎么办|看穿|发现|露馅|完了|糟|惨|不对|莫非|怕是)", curr_text))
            )
        ):
            return True
        return False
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
    r"^\s*([\u4e00-\u9fa5A-Za-z]{1,6})?【([^】]{1,28})】\s*(.*)$",
    re.DOTALL,
)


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
        # 容错处理模型漏写引号时的 `人物【动作/神态】，正文` 或 `人物【动作/神态】。`
        m_unq = _UNQUOTED_BRACKET_LINE_RE.match(line_clean)
        if m_unq and not _QUOTED_TEXT.search(line_clean):
            actor_raw = (m_unq.group(1) or "").strip()
            cue_raw = m_unq.group(2).strip()
            body_raw = m_unq.group(3).lstrip("，,;；：: ")
            resolved_actor: tuple[str, str] | None = None
            if actor_raw:
                resolved_actor = _resolve_subject_in_clause(actor_raw + cue_raw, people, protag_id, pronoun_map)
                if resolved_actor is None:
                    unlisted = _normalize_unlisted_name(actor_raw)
                    if unlisted:
                        resolved_actor = (f"speaker:{unlisted}", unlisted)
            if body_raw and re.sub(r"[。！？!?…，,;；：:、\s]+", "", body_raw):
                kind: BeatType = "inner" if _INNER_RE.search(body_raw) else "dialogue"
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
    if cid == protag_id or (raw_name and raw_name.strip() == "你"):
        return protag_id, "你"

    matched_person = next((p for p in people if cid and p.person_id == cid), None)
    base_name = (raw_name or "").strip()
    if matched_person is not None and not is_placeholder_character_name(matched_person.name):
        return matched_person.person_id, _display_name_for_person(matched_person)

    if not is_placeholder_character_name(base_name):
        used_names.add(base_name)
        return cid or f"speaker:{base_name}", base_name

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
        if not mentioned_real:
            for pron, prev_person in last_page_pronoun_map.items():
                if pron not in page_pronoun_map:
                    page_pronoun_map[pron] = prev_person
        last_page_pronoun_map = dict(page_pronoun_map)

        raw_pieces: list[_Piece] = []
        cursor = 0
        last_speaker: tuple[str, str] | None = None
        last_npc_speaker: tuple[str, str] | None = page_unique_npc
        last_quote_end: int | None = None
        last_quote_attributed = False

        q_spans = _collect_coalesced_quotes(page_text, people, protag_id, page_pronoun_map)
        for q_span in q_spans:
            before_full = page_text[: q_span.start]
            after_full = page_text[q_span.end :]
            gap = page_text[last_quote_end : q_span.start] if last_quote_end is not None else None
            quote_text = q_span.text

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
                    last_dialogue_end=last_quote_end,
                    last_speaker=last_speaker,
                    last_npc_speaker=last_npc_speaker,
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
            explicit_cue: str | None = None
            cue_match = _BRACKET_STAGE_CUE_END_RE.search(before_chunk)
            m_head_cue = _BRACKET_STAGE_CUE_HEAD_RE.match(quote_text)
            if cue_match and not m_head_cue:
                explicit_cue = cue_match.group(1).strip()
                before_chunk = _strip_bare_speaker_prefix(
                    before_chunk[: cue_match.start()],
                    speaker_hit[1] if speaker_hit else None,
                )
            elif speaker_hit is not None:
                before_chunk = _strip_bare_speaker_prefix(before_chunk, speaker_hit[1])

            if before_chunk.strip():
                raw_pieces.extend(
                    _split_chunk_with_para(
                        before_chunk,
                        base_para=page_text[:cursor].count("\n"),
                        after_quote=last_quote_attributed,
                        before_quote=bool(speaker_hit),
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
                if speaker_hit is not None:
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

        paired_pieces = _merge_short_group2_pieces(
            _ensure_character_beat_actors(
                _merge_cross_group_pairs(raw_pieces),
                protag_id=protag_id,
                unique_npc=page_unique_npc,
            )
        )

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
        for piece in paired_pieces:
            cleaned_text = _strip_card_trailing_punctuation(piece.text)
            if not cleaned_text:
                continue
            order += 1
            if piece.beat_type in ("narration", "environment") or piece.character_id is None:
                final_cid, final_sname = None, None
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
            if piece.beat_type in ("action", "expression"):
                cleaned_text = _format_standalone_stage_text(cleaned_text, final_sname)
            result.append(
                SpeechSegment(
                    segment_id=f"{node_id}:p{page_index}:s{order}",
                    page_index=page_index,
                    order=order,
                    speaker_type="character" if final_cid else "narrator",
                    character_id=final_cid,
                    speaker_name=final_sname,
                    beat_type=piece.beat_type,
                    text=cleaned_text,
                )
            )

    return result


_VALID_BEAT_TYPES: set[str] = {
    "dialogue",
    "action",
    "expression",
    "inner",
    "environment",
    "narration",
}

_SEGMENT_ATTR_SYSTEM = (
    "你是互动小说（Galgame）的「对话卡片人物归属校准器」。\n"
    "给定账本人物名单与已拆好的卡片列表，为每张卡片输出最终的 beat_type 与归属人 speaker：\n"
    "1. beat_type 取值必须为 dialogue / action / expression / inner / environment / narration 之一：\n"
    "   - dialogue：直接对白（含 `【动作/神态】 对白`）\n"
    "   - action：人物具体肢体动作（如伸手把杯子递过去、撑开伞、停下脚步等）\n"
    "   - expression：人物神态/目光/表情反应（如皱眉、偏头微笑、看着她等）\n"
    "   - inner：人物心理想法/记忆联想/内心感受（如「忽然想起来……」「心里一沉」等）\n"
    "   - environment：纯粹环境/时间/天气/场地氛围或路人背景描写\n"
    "   - narration：不归属单一具体人物动作/神态/心理的客观旁白叙述\n"
    "2. speaker 与神态动作逻辑规则（至关重要）：\n"
    "   - 只要 beat_type 是 dialogue / action / expression / inner 之一，speaker 必须填写明确的具体中文姓名（主角一律写「你」，配角写中文姓名如「路知遥」「温知许」）。\n"
    "   - 严禁把「她」「他」「前同事」「老板」「对象」「房东」「同事」「陌生人」作为 speaker！如果正文里还没起名，现场给该配角起一个自然真实的2~3字中文姓名。\n"
    "   - 若出现「你的朋友…」「你们…」「走廊有人…」等无法归属单人的表述，判为 narration 或 environment 并将 speaker 设为空字符串。\n"
    "   - 凡是 narration 或 environment，speaker 一律必须为 \"\"（空字符串）。\n"
    "   - 若卡片里的【动作/神态】残缺或不合逻辑（如「数着」「伸手」「很认真地」缺动作部位或对象），可额外返回可选字段 cue 将括号内改写为完整合逻辑的表述（如 \"cue\":\"掰着手指头数着\"），绝不能篡改对白正文。\n"
    "只输出严格合法 JSON：{\"cards\":[{\"idx\":0,\"beat_type\":\"dialogue\",\"speaker\":\"路知遥\"},...]}。"
)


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
    if not name or name in {"空", "无", "旁白", "环境", "None", "null", "未知"}:
        return None
    protag = next((p for p in people if p.person_id == protag_id or PersonRecord.normalized_role(p.role) == "protagonist"), None)
    if name == "你" or (protag is not None and name == (protag.name or "").strip()):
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
        used = used_names if used_names is not None else set()
        pmap = placeholder_map if placeholder_map is not None else {}
        if name in pmap:
            real_name = pmap[name]
        else:
            real_name = pick_character_name(
                seed=f"{seed_prefix}:{name}",
                gender_hint=name,
                existing_names=used,
            )
            pmap[name] = real_name
            used.add(real_name)
        return f"speaker:{real_name}", real_name
    cleaned = _normalize_unlisted_name(name) or name
    return f"speaker:{cleaned}", cleaned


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
    protag = next((p for p in people if PersonRecord.normalized_role(p.role) == "protagonist"), None)
    protag_id = protag.person_id if protag else "__protagonist__"
    protag_name = (protag.name if protag else "") or (ledger.anchor.protagonist_name or "主角")

    roster = [f"「你」（主角，原名：{protag_name}）"]
    for p in people:
        if PersonRecord.normalized_role(p.role) == "protagonist":
            continue
        meta = "/".join(x for x in (p.role, p.gender, p.identity) if x)
        roster.append(f"{_display_name_for_person(p)}（{meta or '配角'}）")

    # 按最多 40 张卡片一批并发标注，避免超长章节 JSON 输出截断
    batches: list[list[tuple[int, SpeechSegment]]] = []
    cur: list[tuple[int, SpeechSegment]] = []
    for idx, seg in enumerate(segments):
        cur.append((idx, seg))
        if len(cur) >= 40:
            batches.append(cur)
            cur = []
    if cur:
        batches.append(cur)

    async def _run_batch(batch: list[tuple[int, SpeechSegment]]) -> list[dict[str, Any]]:
        payload = {
            "characters": roster,
            "cards": [
                {
                    "idx": idx,
                    "page": seg.page_index,
                    "hint_type": seg.beat_type or "narration",
                    "hint_speaker": seg.speaker_name or "",
                    "text": seg.text,
                }
                for idx, seg in batch
            ],
        }
        user_prompt = json.dumps(payload, ensure_ascii=False)
        data = await llm.chat_json(
            _SEGMENT_ATTR_SYSTEM,
            user_prompt,
            temperature=0.1,
            max_tokens=2000,
        )
        if isinstance(data, dict) and isinstance(data.get("cards"), list):
            return [item for item in data["cards"] if isinstance(item, dict)]
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
        return []

    batch_results = await asyncio.gather(*(_run_batch(b) for b in batches), return_exceptions=True)
    by_idx: dict[int, dict[str, Any]] = {}
    for res in batch_results:
        if isinstance(res, list):
            for item in res:
                raw_idx = item.get("idx")
                if isinstance(raw_idx, int) and 0 <= raw_idx < len(segments):
                    by_idx[raw_idx] = item
    if not by_idx:
        return False

    page_maps: dict[int, dict[str, PersonRecord]] = {}
    for p_idx, p_text in enumerate(pages):
        clean_p = _INLINE_SCENE_MARK_RE.sub("", _SCENE_MARK_RE.sub("", str(p_text or ""))).strip()
        page_maps[p_idx] = _page_pronoun_map(people, clean_p)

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

        if new_beat in ("narration", "environment"):
            if (
                seg.beat_type != new_beat
                or seg.speaker_type != "narrator"
                or seg.character_id is not None
                or seg.speaker_name is not None
            ):
                seg.beat_type = new_beat
                seg.speaker_type = "narrator"
                seg.character_id = None
                seg.speaker_name = None
                changed = True
            continue

        # 人物四大描写类型：必须落到明确所属人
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
        new_text = seg.text
        raw_cue = str(item.get("cue") or "").strip().strip("【】")
        if raw_cue and new_beat in ("dialogue", "inner"):
            m_head = _BRACKET_STAGE_CUE_HEAD_RE.match(new_text.strip())
            if m_head:
                new_text = _format_paired_text(raw_cue, m_head.group(2))
        elif raw_cue and new_beat in ("action", "expression"):
            new_text = _format_standalone_stage_text(raw_cue, sname)
        elif new_beat in ("action", "expression"):
            new_text = _format_standalone_stage_text(new_text, sname)
        if (
            seg.beat_type != new_beat
            or seg.speaker_type != "character"
            or seg.character_id != cid
            or seg.speaker_name != sname
            or seg.text != new_text
        ):
            seg.beat_type = new_beat
            seg.speaker_type = "character"
            seg.character_id = cid
            seg.speaker_name = sname
            seg.text = new_text
            changed = True

    return changed
