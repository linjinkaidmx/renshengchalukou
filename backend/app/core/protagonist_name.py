"""主角姓名生成：玩家自定义优先，未自定义时现场取一个自然中文名。

为什么新增这个文件：此前 6 处运行时代码写死"林舟"，导致每局主角都叫林舟。
现在把取名收敛到一处、按本局种子确定性生成，保证同一局内各处读到同一个名字，
不同局则不同。玩家显式给名字时（intent.protagonist_hint["name"]）原样使用。
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Collection
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .models import Ledger

# 中性偏中性的常见中文姓名，避免连续几局撞名；不用生僻字，方便阅读与 TTS。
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
