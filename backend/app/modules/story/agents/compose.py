"""拼接链路的公共文本工具：模型输出解析、分页、去 AI 味、第一人称转第二人称。

现行主链路的执笔方是 pipeline/story_compose_agent.py（写首幕）与
pipeline/continuation_agent.py（写续章/结局），两者共用本模块的解析与分页工具。
旧的 compose_step 四角色接力已删除，不再有「选片/审查/执笔」内联链路。
"""

from __future__ import annotations

import inspect
import logging
import re
import time
from typing import Any, AsyncIterator

from app.modules.guide.prompts import BASE_BANNED, GenrePack

# 执笔提示词已拆到 genre_prompts.py：按题材各一整套写作规范 + 通用铁律 + 分页节拍。
_AI_CLICHE = list(BASE_BANNED)


_SEP_KANSHAN = re.compile(r"[-—]{2,}\s*KANSHAN\s*[-—]{2,}", re.I)
_SEP_CHOICES = re.compile(r"[-—]{2,}\s*CHOICES\s*[-—]{2,}", re.I)
_SEP_PAGE = re.compile(r"\n?\s*[-—]{2,}\s*PAGE\s*[-—]{2,}\s*\n?", re.I)
# 模型偶尔不用分页符而是写「第1页」「【第二页】」，也要能切开
_PAGE_HEADING = re.compile(r"^\s*[【\[]?\s*第\s*[0-9一二三四五六七八九十]+\s*页\s*[】\]]?\s*[:：]?\s*$", re.M)
_LEADING_PAGE_HEADING = re.compile(
    r"^\s*[【\[]?\s*第\s*[0-9一二三四五六七八九十]+\s*页\s*[】\]]?\s*[:：·.\s]*\n?"
)


def _strip_kanshan(raw: str) -> str:
    """模型偶尔仍会按旧习惯补一段 KANSHAN 旁白（历史提示词残留），直接切掉不展示。"""
    parts = _SEP_KANSHAN.split(raw, maxsplit=1)
    return parts[0].strip() if len(parts) == 2 else raw.strip()


def _sanitize_choice(line: str) -> str:
    """清洗 LLM 给出的单行选项：去编号/引号/句末标点，过滤残句与分隔符残留。"""
    t = (line or "").strip()
    t = re.sub(r"^[-*\s]*[0-9一二三四五六七八九十]+[.、．)）]\s*", "", t)
    t = t.strip(" \t　\"“”'‘’·•-—*#_")
    if not t:
        return ""
    # 分隔符行被粗体/井号包住时会残留成纯英文单词，必须丢掉
    if re.fullmatch(r"[A-Za-z]{3,}", t) or t.upper() in {"CHOICES", "KANSHAN", "PAGE"}:
        return ""
    t = re.split(r"[。！？!?；;\n]", t)[0].strip()
    if len(t) < 5 or len(t) > 26:
        return ""
    if _BAD_LABEL_HEAD.match(t):
        return ""
    if any(ch in t for ch in ("…", "（", "）")):
        return ""
    return t


def _pack_paragraphs_into_pages(paras: list[str], target_pages: int) -> list[str]:
    """把段落按字数尽量均衡地打包成 target_pages 页。"""
    if target_pages <= 1 or len(paras) <= 1:
        return ["\n\n".join(paras)] if paras else []
    pages: list[str] = []
    idx = 0
    total_paras = len(paras)
    rem_chars = sum(len(p) for p in paras)
    for page_idx in range(target_pages):
        rem_pages = target_pages - page_idx
        if rem_pages <= 1:
            chunk = paras[idx:]
            if chunk:
                pages.append("\n\n".join(chunk))
            break
        target = rem_chars / rem_pages
        chunk: list[str] = []
        cur_len = 0
        while idx < total_paras:
            rem_paras_after = total_paras - idx - 1
            nxt = paras[idx]
            if chunk and cur_len >= target * 0.75:
                if abs(cur_len + len(nxt) - target) > abs(cur_len - target):
                    break
            chunk.append(nxt)
            cur_len += len(nxt)
            rem_chars -= len(nxt)
            idx += 1
            if rem_paras_after <= rem_pages - 1:
                break
        if chunk:
            pages.append("\n\n".join(chunk))
    return pages


def _split_one_page(page: str, min_half: int = 60) -> tuple[str, str] | None:
    """仅在完整自然段之间切页，保证两侧都有足够内容。"""
    paras = [p.strip() for p in page.split("\n\n") if p.strip()]
    if len(paras) >= 2:
        best_idx = -1
        best_min = 0
        for i in range(1, len(paras)):
            left = "\n\n".join(paras[:i])
            right = "\n\n".join(paras[i:])
            m = min(len(left), len(right))
            if len(left) >= min_half and len(right) >= min_half and m > best_min:
                best_min = m
                best_idx = i
        if best_idx > 0:
            return "\n\n".join(paras[:best_idx]), "\n\n".join(paras[best_idx:])

    # 单个长自然段保持完整，读者可以滚动阅读。
    return None


def _split_pages(
    body: str,
    pages_range: tuple[int, int] = (8, 10),
    page_chars: tuple[int, int] = (70, 110),
) -> list[str]:
    """按作者显式分页或完整段落均衡分页；自然段不足时允许少于目标页数。"""
    lo, hi = max(1, pages_range[0]), max(pages_range[0], pages_range[1])
    raw = (body or "").strip()
    if not raw:
        return [""]

    chunks = [c.strip() for c in _SEP_PAGE.split(raw) if c.strip()]
    if len(chunks) <= 1 and _PAGE_HEADING.search(raw):
        chunks = [c.strip() for c in _PAGE_HEADING.split(raw) if c.strip()]

    pages: list[str] = []
    for c in chunks:
        cleaned = _LEADING_PAGE_HEADING.sub("", c).strip()
        norm = _normalize_paragraphs(cleaned)
        if norm:
            pages.append(norm)

    if not pages:
        return [raw]

    while len(pages) > hi:
        best_i = min(range(len(pages) - 1), key=lambda i: len(pages[i]) + len(pages[i + 1]))
        merged = f"{pages[best_i]}\n\n{pages[best_i + 1]}"
        pages[best_i : best_i + 2] = [merged]

    total_chars = sum(len(p) for p in pages)
    if len(pages) == 1 and total_chars >= lo * 30:
        paras = [p.strip() for p in pages[0].split("\n\n") if p.strip()]
        if len(paras) >= lo:
            target_n = hi if (total_chars >= hi * page_chars[0] and len(paras) >= hi) else lo
            pages = _pack_paragraphs_into_pages(paras, target_n)

    if len(pages) < lo and total_chars >= lo * 45:
        min_half = min(60, max(35, total_chars // (lo * 2)))
        while len(pages) < lo:
            candidates = sorted(range(len(pages)), key=lambda i: len(pages[i]), reverse=True)
            for idx in candidates:
                split_res = _split_one_page(pages[idx], min_half=min_half)
                if split_res:
                    pages[idx : idx + 1] = list(split_res)
                    break
            else:
                # 宁可少翻一页，也不把一个完整段落硬拆开。
                break

    return pages or [raw]


_TAG_BODY_OPEN = re.compile(r"<<<\s*BODY\s*>>>", re.I)
_TAG_PLAN_OPEN = re.compile(r"<<<\s*PLAN\s*>>>", re.I)
_TAG_CLOSING_MARKER = re.compile(r"<<<\s*/\s*(?:BODY|PLAN|STORY|END)\s*>>>|<<<\s*END\s*>>>", re.I)


def extract_stream_body(raw: str) -> str:
    """从含 <<<PLAN>>> / <<<BODY>>> 的流式输出中安全提取正文，防止成对或重复闭合标签把正文切空。"""
    text = _TAG_CLOSING_MARKER.sub("", raw or "")
    m = _TAG_BODY_OPEN.search(text)
    if not m:
        return "" if _TAG_PLAN_OPEN.search(text) else text
    before = text[:m.start()]
    after = _TAG_BODY_OPEN.sub("", text[m.end():])
    if after.strip():
        return after
    if before.strip() and not _TAG_PLAN_OPEN.search(before):
        return before
    return ""


def completed_stream_pages(
    raw: str, pack: GenrePack, max_pages: int, *, final: bool = False,
) -> list[str]:
    """Only expose explicit, completed page boundaries; never publish plan/choices.
    Keep published boundaries stable even when the model emits extra pages."""
    body = extract_stream_body((raw or "").replace("**", ""))
    if not body.strip():
        return []
    body = body.split("<<<CHOICES>>>", 1)[0].split("<<<FORESHADOW>>>", 1)[0]
    body = _strip_kanshan(_SEP_CHOICES.split(body, maxsplit=1)[0])
    chunks = _SEP_PAGE.split(body)
    if not final:
        chunks = chunks[:-1][:max(0, max_pages - 1)]
    elif len(chunks) > max_pages:
        chunks = [*chunks[:max_pages - 1], "\n\n".join(chunks[max_pages - 1:])]
    pages = []
    for chunk in chunks:
        cleaned = _normalize_paragraphs(_de_ai(_LEADING_PAGE_HEADING.sub("", chunk).strip(), pack))
        if cleaned:
            pages.append(cleaned)
    return pages


def _parse_model_output(
    raw: str,
    *,
    pack: GenrePack | None = None,
    pages_range: tuple[int, int] = (5, 6),
    page_chars: tuple[int, int] = (150, 220),
) -> tuple[list[str], str, list[str]]:
    """把执笔输出拆成 (分页列表, 完整正文, 选项文案)。缺段时安全降级。"""
    text = (raw or "").replace("**", "")   # 模型常给分隔符加粗体，先脱掉再切
    choice_block = ""
    parts = _SEP_CHOICES.split(text, maxsplit=1)
    if len(parts) == 2:
        text, choice_block = parts[0], parts[1]
    body = _strip_kanshan(text)

    raw_pages = _split_pages(body, pages_range, page_chars)
    pages = [_normalize_paragraphs(_de_ai(p, pack)) for p in raw_pages]
    pages = [p for p in pages if p]
    if not pages:
        fallback_body = _normalize_paragraphs(_de_ai(body, pack))
        pages = [fallback_body] if fallback_body else []
    narrative = "\n\n".join(pages)

    labels: list[str] = []
    for line in choice_block.splitlines():
        label = _sanitize_choice(line)
        if label and label not in labels:
            labels.append(label)
        if len(labels) >= 3:
            break
    return pages, narrative, labels


def _de_ai(text: str, pack: GenrePack | None = None) -> str:
    banned = pack.all_banned() if pack is not None else _AI_CLICHE
    for word in banned:
        text = text.replace(word, "")
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _normalize_paragraphs(text: str) -> str:
    """保留原始换行与自然段，仅清理空白和分隔线残渣。"""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [
        ln.strip() for ln in text.split("\n")
        if not (ln.strip() and re.fullmatch(r"[-—*_=\s]{2,}", ln.strip()))
    ]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


# ---- 四步漏斗选片（复用 cognition/tools.py 的确定性逻辑）-------------------


# 张力话术池：素材里的原句是「别人的经历叙述」，多数不能直接当选项。
# 一律回退到「你能做的动作」，按题材 + seed/idx 轮换避免跨题材串味或相邻节点雷同。
_ACTION_POOL: dict[str, list[str]] = {
    "bold": [
        "不再等了，明天就去把这事定下来",
        "硬扛下去，把这件事做到底",
        "把话说开，当场做个了断",
        "赌一把，先斩后奏",
        "辞了再说，后面的事后面想",
        "直接摊牌，不留退路",
    ],
    "steady": [
        "先保住手里的收入，边做边看",
        "把节奏放慢，稳住再说",
        "维持现状，等一个更稳的时机",
        "先不动，把风险摸清楚再决定",
        "按兵不动，把手里的事做完",
        "先找好下家，再谈离开",
    ],
    "twist": [
        "换条路试试，不在这件事上耗了",
        "找个信得过的人聊一次，重新盘算",
        "把注意力挪到另一件更紧要的事上",
        "干脆停下来，把节奏交还给自己",
        "换个城市，从头开始",
        "试试别的活法，不跟自己较劲了",
    ],
}

_GENRE_ACTION_POOLS: dict[str, dict[str, list[str]]] = {
    "realistic": _ACTION_POOL,
    "romance": {
        "bold": [
            "直接约对方出来，把一直没说的话讲清楚",
            "追上去叫住对方，哪怕这次还是没答案",
            "不再躲着，当面把误会和在意都摊开",
            "先发消息约今晚见面，把试探变成表态",
        ],
        "steady": [
            "先按捺住心意，若无其事地继续往下聊",
            "保持礼貌的距离，看看对方接下来怎么做",
            "把编辑好的长消息删掉，先观望两天",
            "留在原地陪着，不急着把关系往前推",
        ],
        "twist": [
            "转身回家，把重心放回自己的生活上",
            "找共同朋友旁敲侧击，先把顾虑摸清楚",
            "换个话题错开尴尬，先把体面留给彼此",
            "干脆退回朋友位置，不让彼此继续消耗",
        ],
    },
    "healing": {
        "bold": [
            "直接打电话过去，把那句欠了很久的话说出来",
            "推门坐下来，认真听完对方一直想说的话",
            "主动把旧事翻出来，当面做个温和的告别",
            "先迈出第一步，约对方一起吃顿热乎饭",
        ],
        "steady": [
            "先不急着说破，倒好热茶安静陪在旁边",
            "留下来帮着收拾屋子，用行动代替解释",
            "慢慢等对方开口，把今晚的节奏放轻",
            "先做好眼前这件小事，让彼此都有台阶下",
        ],
        "twist": [
            "放下那段较劲，去看看外面的新日子",
            "找个安静的地方独处一晚，理顺自己心事",
            "把旧物整理打包，留出空间迎接后面生活",
            "换个方式关心对方，不再用以前那套硬办法",
        ],
    },
    "angst": {
        "bold": [
            "咬牙守住底线，哪怕接下来会失去更多",
            "当面问清那句不敢问的话，接受任何结果",
            "直接扛下这份责任，不再把选择推给别人",
            "把心里憋着的那口气吐出来，正面迎上去",
        ],
        "steady": [
            "先退让半步，勉强维持住眼下还能撑的局面",
            "把手机锁屏放进口袋，等天亮后再做决定",
            "装作什么都没听见，先把眼前的日子熬过去",
            "留在原地不动，不想让本就脆弱的关系再碎",
        ],
        "twist": [
            "放弃这份执念，转身离开这段耗人的关系",
            "找一个局外人倾诉一次，把死结重新拆开",
            "把一直捏在手里的期待松开，换条路走",
            "干脆离开这座城市一段时间，让自己喘口气",
        ],
    },
    "uplift": {
        "bold": [
            "直接把手里攒下的证据拍在桌面上反击",
            "不再忍气吞声，当场亮出底牌跟对方硬刚",
            "把条件摆在明面上谈，少一分都不松口",
            "抢在对方前面拿下关键资源，先声夺人",
        ],
        "steady": [
            "先咽下这口气，暗中把对方的漏洞一一记牢",
            "保持表面配合，背地里抓紧补齐核心筹码",
            "按兵不动等对手先犯错，再把底牌亮出来",
            "先把这一单稳稳拿下来，攒够翻盘的本钱",
        ],
        "twist": [
            "绕开正面对耗，直接去找能拍板的关键人物",
            "换个赛道重新入局，不陪对方在旧规则里耗",
            "找上同样被压迫的盟友联手，从侧面破局",
            "把对方最看重的资源接过来，让局势自己反转",
        ],
    },
    "suspense": {
        "bold": [
            "直接去现场核实时间矛盾，当面拆穿谎言",
            "拿着刚找到的物证去找当事人当面对质",
            "趁对方还没反应过来，先推开那扇上锁的门",
            "追出去拦住那个人，问清刚才为什么说谎",
        ],
        "steady": [
            "先不动声色地把所有时间线记下来再比对",
            "留在暗处观察对方的举动，别打草惊蛇",
            "先把那份关键记录拍照备份，再慢慢查来源",
            "假装相信对方说法，暗中核查不在场证明",
        ],
        "twist": [
            "绕开核心当事人，从不起眼的知情者身上查起",
            "故意放出一个假消息试探，看看谁会先慌",
            "把注意力转到那件一直被忽略的小物件上",
            "换个角度重看前几天的记录，找被漏掉的缺口",
        ],
    },
    "horror": {
        "bold": [
            "伸手拧开门锁，看清走廊外面到底站着什么",
            "打开手机电筒走近那个传出响动的角落",
            "直接回拨那个未署名的来电，听清对面声音",
            "把贴在门框上的旧纸条揭下来看个明白",
        ],
        "steady": [
            "屏住呼吸退回屋里，把门反锁好再看门缝",
            "装作什么都没听见，拉紧窗帘等天亮",
            "先把屋里的灯全部打开，守在门口不动",
            "把耳朵贴在门后先听一分钟，别急着出声",
        ],
        "twist": [
            "立刻收拾必需品离开这栋楼，天亮再回来",
            "去楼下找老住户或保安打听这间屋子的旧事",
            "找个借口去明亮热闹的地方，翻查旧记录",
            "把那件带回来以后就不对劲的东西送出屋外",
        ],
    },
    "fantasy": {
        "bold": [
            "咬牙动用一次刚摸清的规则，承担对应代价",
            "跨过那道平时不准靠近的边界，亲自试一次",
            "把筹码押在异常现象上，赌规则站在自己这边",
            "直接启动那件来历不明的器物，改变眼下局面",
        ],
        "steady": [
            "先严格按已知的规矩办事，不轻易碰未知",
            "收起好奇心，先观察别人使用规则后的下场",
            "先把这次异常的时间和代价记在本子上",
            "按兵不动，把正常生活和异常规则先隔开",
        ],
        "twist": [
            "绕开超现实能力，用普通人的人情世故破局",
            "去找同样察觉到世界异常的人交换情报",
            "反向利用规则的限制条件，试着把代价转嫁",
            "把问题拆成日常小事处理，不再指望捷径",
        ],
    },
}

# 明显是原文残句的开头，不能当选项
_BAD_LABEL_HEAD = re.compile(
    r"^(但|这|那|我|你|他|她|就|第|如|所|因|而且|所以|如果|虽然|因为|于是)"
)


def _to_second_person(text: str) -> str:
    """原帖第一人称细节 -> 第二人称（人称铁律），复用现有实现的替换口径。"""
    cleaned = re.sub(r"大家好[！!，,]?我是[^。！？\n]+[。！？]?", "", text or "")
    return cleaned.replace("我们", "你们").replace("我", "你")


def _best_excerpt(text: str, limit: int = 160) -> str:
    """从原帖细节里取「完整的句子」，避免出现「至少裸辞期间，你大概率不需要…」这种半句。"""
    raw = _to_second_person(text or "").replace("\n", "")
    if not raw:
        return ""
    sents = [s.strip() for s in re.split(r"(?<=[。！？!?])", raw) if s.strip()]
    picked: list[str] = []
    total = 0
    for s in sents:
        if len(s) < 12 or len(s) > limit:
            continue
        if total + len(s) > limit:
            break
        picked.append(s)
        total += len(s)
    return "".join(picked)


# ---- 执笔（真 LLM + 降级启发式）------------------------------------------


_GENRE_HEURISTIC_SCENES: dict[str, dict[str, Any]] = {
    "realistic": {
        "openers": [
            "傍晚七点半，你从地铁站走出来，手里拎着便利店打折买的两盒便当。路过楼下房产中介时，玻璃上贴着的新房租报价又往上调了两百。",
            "手机在桌面震了两下，屏幕上是房东发来的续租通知和银行卡扣款短信。你把水杯往里推了推，腾出半张桌子放笔记本。",
            "周三上午十点，你在工位上把第三版方案发进群里，窗口等了二十分钟只有两个表情回复。茶水间里有人压低声音谈着下季度的考核名单。",
            "雨停后的巷口有点积水，你拎着两斤水果走进老旧小区，楼道里的声控灯拍了两下才亮起来。微信里还躺着昨天没回的语音。",
            "周末下午，你在街角那家常去的面馆坐下，邻桌两个刚毕业的年轻人正对着招聘软件发愁。老板娘端上面时顺嘴问了句最近忙不忙。",
        ],
        "middle": "你坐在灯下把账单和待办一件件列出来，算完房租、水电和下个月的固定支出，发现手头真正能动用的余地比预想的还要窄。电话那头的朋友问你到底打算怎么走，语气里既怕你冲动，又知道再拖下去谁也替你扛不住。",
        "hooks": [
            "第二天早上九点，两个消息几乎同时弹进你的手机，一条要求你今天之内给出明确答复，另一条把原定计划全盘打乱。你盯着屏幕上的光标，知道不能再含糊下去了。",
            "门外响起敲门声之前，你先把桌上的合同和记账本折好放进包里。接下来这一步迈出去，后面几个月的日程和开销都会跟着改写。",
        ],
        "ending_pages": [
            "两年后的一个周五傍晚，{name}下班路过那条熟悉的路口，顺手买了两袋刚出锅的煎饼。巷口的招牌换过一轮，只有五金店门口那张塑料凳还摆在老地方。",
            "回过头看，当年站在岔路口以为天要塌下来的那些时刻，其实是一天一天、一笔账一笔账走过来的。当时做下的那几个取舍，把你从旧轨道里硬生生拽了出来。",
            "你得到了想要的那点自主权，也实实在在付出过代价：换过两次住处、推掉过不合时宜的饭局、有大半年不敢随便点外卖，但也把真正靠得住的关系留在了身边。",
            "昨晚和老朋友在路边摊坐到十点，对方问起要是有机会重选会不会换条路。你夹起最后一筷子菜笑了笑，说当年手里的牌就只有那么多，走到今天已经不算亏。",
            "回到出租屋时桌上那杯凉白开还剩半杯，账户里的余额不算宽裕，但每笔去向都心里有数。窗外有人喊着收快递，你把明天的备忘录勾掉一项，关灯休息。",
        ],
    },
    "romance": {
        "openers": [
            "雨停的时候天色刚好暗下来，你在咖啡店窗边等红灯，玻璃倒影里忽然多了一个熟悉的身影。对方手里拿着两把伞，走近时把干的那把递到你面前。",
            "聚会散场走到地铁口，人群一下子分流开去，只剩下你们两个并肩走在慢行道上。路灯把影子拉得很长，他说话时特意放慢了半步，像怕踩碎什么似的。",
            "深夜十一点多，他的微信头像跳动了一下，发来一张路边夜宵摊的照片，附着一句：「路过这家店，想起你上次说它家汤底太咸。」",
            "周六下午你在旧书店二楼挑书，刚伸手去够最高那排，旁边已经有人替你取了下来。熟悉的声音在耳边响起：「这本你去年不是借过一次吗？」",
            "出差回来刚出闸机，你在接站口一眼就看见他靠在柱子边低头看表。听到你的行李箱轮子声，他抬起头笑了一下，顺手接过你肩上的包。",
        ],
        "middle": "你们绕着街区慢慢走了一圈，聊的都是些不痛不痒的小事：最近换的作息、楼下新开的店、各自忙不完的琐事。可他偏偏记得你不吃香菜，记得你坐车靠窗会晕，每句玩笑底下都藏着没敢往前再递一寸的试探。",
        "hooks": [
            "走到单元楼下时，路灯刚好暗了一盏。他手插在外套口袋里，像是还有话没讲完，电话铃声却偏偏在这时响了起来。你要不要在他转身之前，把那句憋了很久的话说出来？",
            "聊天框里的「对方正在输入」亮了又灭，最后只发来一句克制的晚安。距离其实只差最后半步，可一旦跨过去，就再也没法退回普通朋友的位置。",
        ],
        "ending_pages": [
            "三年后的一个初秋傍晚，{name}坐在阳台的藤椅上剥橘子，屋里厨房正传来水烧开的轻响。窗外飘着微弱的桂花香，手机安静地扣在茶几上。",
            "抽屉最底层还收着当年那张折了一角的电影票根和两张车票。那几次靠近、犹豫、退后又回头的瞬间，像是有人在暗处一针一线把两个人的轨迹缝到了一起。",
            "你们都学会了不再把心意全藏在反话里，也各自让渡了一部分原本不肯松口的习惯。有过冷战，也有过差点走散的夜，但每一次最终还是选择了伸手拉住对方。",
            "刚才他在厨房问你晚饭想吃清汤还是红烧，语气自然得像认识了一辈子。「顺便帮我把阳台那盆绿萝端进来，」他探出头说，「今晚风大。」",
            "你起身走过去，顺手把靠在门框上的旧围巾挂好。很多年前在那个岔路口悬着的心跳，如今变成了桌上一碗温热的汤和随时有人应答的日常。",
        ],
    },
    "healing": {
        "openers": [
            "傍晚厨房里飘着炖萝卜的香味，油烟机低低地响着。母亲系着那条洗得发白的围裙在灶台前忙活，听到门口动静只是头也不回地说了句：「先洗手，汤马上好。」",
            "老家院子里的晾衣绳上挂着晒干的被单，风吹过来带着洗衣粉的清爽味。你坐在小马扎上择菜，旁边的旧收音机断断续续播着本地戏曲。",
            "凌晨两点，街角的豆浆铺已经亮起暖黄的灯。你刚加完一轮班走进去，老板认识你，不用开口就先舀了一碗热豆浆放到桌上。",
            "周末整理外婆留下来的樟木箱子，掀开盖子是一股淡淡的木头味。最下面压着一本边角卷起的旧相册，里面夹着几张泛黄的车票。",
            "大雨把所有人困在公交站台底下，旁边抱着橘猫的大叔从包里分给你半包纸巾，说：「别急，这种阵雨十分钟就停，先把头发擦擦。」",
        ],
        "middle": "其实什么大道理都没人讲，只是那碗放在手边温度正好的热汤、那句顺口叮嘱你多穿一件的唠叨，把你紧绷了好几个月的肩膀一点点按松了。你忽然意识到，有些人一直笨拙地站在原地，只是你之前走得太快没回头看。",
        "hooks": [
            "饭桌上话聊到一半，那句搁在你们中间好几年的心结又轻飘飘地浮到了桌面。对方低下头专心挑着碗里的葱花，没催你，但你知道今晚是个难得的开口机会。",
            "天色渐渐暗下去，行李箱还立在玄关。留下来多陪一晚，还是按原计划立刻启程，此刻全看你心里那道坎愿不愿意松一点口。",
        ],
        "ending_pages": [
            "几年后的一个周末午后，{name}把阳台上几盆多肉搬出来晒太阳，泥土带着潮湿的青草味。客厅里开着一点小窗，风把窗帘角轻轻吹起来。",
            "手机相册里还存着那年一起包饺子拍糊的照片。当年那些怎么也想不通的别扭和亏欠，后来在一次次电话和几顿寻常家常菜里，慢慢磨平了棱角。",
            "并不是所有问题都得到了完美答案，有些缺口依然留在生活里，但你已经学会不再拿它反复惩罚自己，也懂得了如何在忙碌的缝隙里照顾好身边人。",
            "母亲刚才发来一条十秒钟的语音，说院子里的金桔今年结得特别密，等你有空回来摘。「不忙的话下周末带点回来煮茶喝。」她的声音听起来比前两年踏实多了。",
            "你回了个「好」，顺手给茶壶续上热水。杯口腾起一缕淡淡的热气，日子慢了下来，但每一步都踩在实处。",
        ],
    },
    "angst": {
        "openers": [
            "医院走廊的塑料椅凉得硌人，你把缴费单折成一小方块攥在手心里，指尖把纸边磨出了毛边。广播每隔十分钟叫一次号，你的手机屏幕亮了又灭。",
            "餐桌上的菜已经彻底凉了，对面的人低头剥着一颗橘子，剥完也没吃，只是把橘子皮撕成极细的小条。谁都没有先开口打破这份安静。",
            "你坐在出租屋的地板上对着打包到一半的纸箱，胶带撕到一半卡住了。微信对话框里那行打好了又删掉的话，来回改了四遍还是没发出去。",
            "深夜十一点的末班公交空荡荡的，车窗外霓虹一格格往后退。你把背包抱在胸前，听见口袋里的钥匙跟着车身颠簸轻轻碰撞。",
            "老房子门锁坏了半年没换，推开时还是会发出那声熟悉的吱呀响。桌上摊着两份截然不同的决定，每一份背后都连着你最放不下的人。",
        ],
        "middle": "最难受的地方在于这里面没有谁真的做错了什么。每个人都在自己的处境里尽力撑着，可偏偏两边的诉求像两条拧死在一起的绳子，只要朝一边使力，另一边就会勒出血印子。你试过折中，但现实留给你的缝隙越来越窄。",
        "hooks": [
            "手机在兜里震个不停，另一头的催促和眼前这边的沉默同时把你夹在中间。两条路无论选哪一条，注定都要亏欠一个你不想伤害的人，而时间只剩最后十分钟。",
            "对方抬起眼睛看着你，没有逼你，只是说：「你今天怎么选我都认。」越是这样体谅，你越觉得肩上那块石头沉得挪不动。",
        ],
        "ending_pages": [
            "很多年以后的一个阴天，{name}经过当年那个路口时下意识放慢了车速。街边的老梧桐树砍掉了两棵，新修的过街天桥把记忆里的影子遮去了一半。",
            "抽屉最里面还留着那张旧登机牌和半张作废的收据，边角已经泛黄。你偶尔还是会想，如果当时在那个晚上能更自私一点或者更勇敢一点，后来会不会不一样。",
            "只是生活从不给人重来一次的草稿纸。你保住了一部分不得不保的责任，也真真切切永远失去了一段再也找不回来的陪伴，两样东西一起刻进了你的脾气里。",
            "前几天老友发来消息，说偶遇了那个人，现在过得还算安稳。你盯着屏幕停了几秒，最后只回了一句：「挺好的，那就放心了。」",
            "合上手机时外头飘起细雨，你顺手把车窗摇上去留出一条窄缝。伤口没有完全长平，但你已经学会带着这点重量继续往前走了。",
        ],
    },
    "uplift": {
        "openers": [
            "会议室长桌对面，项目负责人当着十几个人的面把你的方案直接划掉，轻描淡写地说：「这页预算谁做的？新人不懂规矩就别硬凑数。」周围几个人低头假装翻本子。",
            "合同一拖再拖压了三个月，今天对方终于回话，却在尾款上临时砍掉三成，还笃定你资金链快断了不敢翻脸。窗外工地吊车停在半空，像悬着一口气。",
            "考核榜单贴出来那天，你的名字被人为挪到了最后一位，原本说好给你的名额转头划给了关系户。茶水间里甚至有人笑着劝你「忍一忍明年还有机会」。",
            "仓库门前停着几辆等着结算的小货车，对家故意在这个节点压低报价截你的单，话里话外都在看你什么时候撑不住关门认输。",
            "答辩前夜，原本承诺提供数据支持的搭档突然撤回权限，发来一条轻飘飘的通知说自己身体不适。台灯下只剩你一个人和一份半成品资料。",
        ],
        "middle": "他们算准了你没退路、没背景、也不敢当场撕破脸，却漏算了一件事：过去半年每一次被人丢出来的脏活累活，你全留了底单、录了流水、记了核对表。那些当时看起来像吃亏的笨功夫，现在每一页都是捏在手里的硬底牌。",
        "hooks": [
            "主座上的人敲着桌面催你表态，客厅里所有人都在等着看你低头签字。你摸了摸口袋里备份好完整证据的录音笔和U盘，决定是现在当场掀桌子，还是先退一步再放更大的线。",
            "对手刚把算盘拨到最响，却不知道你昨天已经接通了真正拍板人的电话。现在只需要你做出决定：正面亮牌，还是借力拆台？",
        ],
        "ending_pages": [
            "两年后的行业交流会上，{name}坐在前排嘉宾席上翻看议程表。门外走进来几个熟悉的面孔，当年那个拍着桌子否决你的人站在后排找座位，眼神躲闪了一下。",
            "从最憋屈的那个晚上走到今天，靠的从来不是什么天降运气。那几个关键的岔路口，你一次次在别人以为你要认栽的时候硬生生咬住牙反咬了回去。",
            "赢下那一局的代价也实实在在摆在账上：连轴转熬坏的胃、散掉的两段虚假交情、还有推翻重来时几近清零的积蓄。好在每一分投入都结成了今天桌上实打实的筹码。",
            "散场时有个年轻后辈追出来递名片，紧张得手心冒汗，像极了当初站在会议室门口的你。你接过来仔细看了一遍名字，告诉他：「先把数据做扎实，别怕跟人谈条件。」",
            "走出会场迎面吹来清爽的晚风，手机里刚弹出新项目回款到账的提示。你把西装搭在手臂上往地铁站走，这一局赢得痛快，也赢得干干净净。",
        ],
    },
    "suspense": {
        "openers": [
            "物业前台的登记本上明明写着九点十七分有人刷卡进了地下车库，可楼道监控的画面里，直到十点半都没有任何人从电梯里走出来。值班保安反复说系统可能卡顿了。",
            "失联三天的好友突然在凌晨发来一条只有六个字的语音，背景里除了风声，还有一种有规律的金属敲击声，像是火车道口或者老式机械表。",
            "你在整理前任租客留下的旧纸箱时，在夹层里摸到一把用胶带粘住的铜钥匙，标签纸上写着一个门牌号——可这栋楼明明只有十八层，标签上写的却是十九。",
            "警方笔录里所有人的时间线都完美闭合，唯独便利店小票上的打印时间比当事人口供早了二十二分钟。收银员看了一眼监控记录，脸色突然沉了下来。",
            "老同学聚会结束后第二天，群里突然多出一张昨晚没人记得拍过的合照，照片角落里站着一个半年前已经出国且失联的人。",
        ],
        "middle": "你把几张看似无关的线索摊在桌面上重新排了一遍时间顺序，越对越不对劲：如果说话的人没撒谎，那么那张门禁记录就是伪造的；如果门禁是真的，那昨晚在楼下跟你擦肩而过的到底是谁？每个人都只说了一半真话。",
        "hooks": [
            "走廊尽头那扇贴着封条的门锁扣似乎被人动过，灰尘上留着半枚新鲜的鞋印。与此同时，刚给你提供线索的知情者发来消息说「别信刚才那个人」。你必须立刻决定下一步去查哪里。",
            "证据链只差最后一块拼图就能对上，但真正掌握这块拼图的人此刻正在打包行李准备离开这座城市。追上去对质，还是先留下来暗中核实？",
        ],
        "ending_pages": [
            "几个月后的一个清晨，{name}站在派出所门口签完最后一份结案说明，阳光把台阶照得有些发白。文件夹合上的声音不大，却像把拖了很久的一口长气终于吐了出来。",
            "真相摊开在桌面上的那一刻，其实并没有多少戏剧化的尖叫。前文那些看似无关的异常——差了二十分钟的小票、错层的门牌、反常的沉默——其实全部指向同一个极其世俗却又精密的动机。",
            "你找回了真相，但也彻底看清了身边几个人藏在笑脸底下的算计。原来最难防的从来不是巧合，而是有人早就替你写好了剧本，只等你自己走进去。",
            "临走前，负责跟进这件事的警官拍了拍你的肩膀：「如果不是你当时在那个关键节点多留了个心眼，这案子差点就按意外结了。」",
            "你拎起包走下台阶，把那枚一直带在身上的备用钥匙丢进了街角的回收箱。有些门关上之后，最好一辈子都不要再打开。",
        ],
    },
    "horror": {
        "openers": [
            "半夜两点半，楼上准时传来弹珠掉在木地板上的声音，哒、哒、哒，连着滚了四下。可这栋老楼的顶楼两年前就搬空了，物业昨天刚当着你的面给那户贴了水电欠费封条。",
            "你刚租下的这间老屋通风不好，衣柜最里侧总有一股像是晒不干的湿木头混着樟脑丸的怪味。今晚睡前你清清楚楚关严了柜门，半夜翻身时，门缝却悄悄敞开了两指宽。",
            "手机在床头震了一声，是一条没有署名的本地短信，内容只有一句：「你刚才回头看走廊的时候，背后的灯是不是灭了一盏？」你抬头看了一眼门上的猫眼。",
            "回老家帮长辈收拾旧堂屋，墙角的八仙桌底下压着一张折成三角的泛黄草纸，上面写着一行陌生的生辰日期。你伸手去抽的时候，纸角传出一股冰凉的潮气。",
            "末班地铁进站时车厢几乎是空的，只有对面座位坐着一个低头抱着黑包的中年女人。列车过了两站以后，你无意间瞥见玻璃反光，对面座位上其实一直空着。",
        ],
        "middle": "起初你替自己找了全套合理的解释：老房子热胀冷缩、邻居半夜起身、系统误发的垃圾短信、加班太累出现的幻听。可当第三件不对劲的小事接连落到你身上时，房间里的温度好像悄悄降了两度，连空调外机的嗡嗡声都听起来格外刺耳。",
        "hooks": [
            "防盗门外极轻地响了三下，不是敲门，更像是指甲贴着铁皮缓缓划过。猫眼外面黑乎乎的，楼道声控灯偏偏在这个时候熄了。你的手已经搭在门把手上，拧开，还是立刻退回屋里反锁？",
            "录音笔里回放到第47秒时，空白底噪里突然插进来半声极近的呼吸，就贴在你刚才站过的位置。门外走廊尽头的电梯门，叮的一声慢慢开了。",
        ],
        "ending_pages": [
            "离开那栋楼半年之后，{name}搬进了一间采光极好的高层公寓。客厅装了双层隔音玻璃，晚上能清清楚楚看到马路对面的便利店招牌。",
            "朋友聚会听你讲起那段经历，都当成老房子的都市怪谈听个热闹。只有你自己知道，如果没有当时在最后关头做的那几个决定，你可能根本没法像现在这样安安静静坐在这里喝热茶。",
            "搬家那天你专门请人清理过所有旧纸箱，把那间屋子带出来的零碎物件一件没留。屋里的温度终于恢复了正常，晚上也很少再做乱七八糟的梦。",
            "直到昨天整理行李箱最内侧的暗袋时，你从里面抖出一张皱巴巴的小纸条——上面用淡得几乎看不清的圆珠笔写着一个门牌号，字迹和你自己平时一模一样。",
            "你盯着那张纸条看了五秒钟，阳台外面刚好吹过一阵夜风，把客厅的门轻轻带关了一半。走廊灯没有立刻亮起来。",
        ],
    },
    "fantasy": {
        "openers": [
            "早高峰挤一号线的时候，你突然发现车厢里所有人头顶上都浮着一串淡灰色的数字，正在一秒一秒往下掉。旁边那个刷手机的白领头顶只剩下「00:14:02」，而站台广播一切正常。",
            "昨晚捡到的那枚旧怀表停在三点十五分，今天早上你试着把它拨快了十分钟，结果窗外正准备收摊的早餐车倒退着把蒸笼重新搬回了推车上。",
            "你在便利店买单时，收银机小票最下面多印了一行字：「本日已使用一次后悔权，剩余额度：2，代价：失去一段关于小学同桌的记忆。」收银员却像什么都没看见一样把小票递给你。",
            "公司电梯按了一楼，下降过程中楼层数却直接跳到了「B7」。门开以后外面不是车库，而是一条挂满蓝色路牌的地下长廊，几个人正安静地排队换取某种东西。",
            "你新买的那部二手电脑每天凌晨零点会自动生成一个文本文件，里面详细写着明天十二点之前即将发生在你周围的三件小事，连外卖员撒了半杯豆浆都分毫不差。",
        ],
        "middle": "让人发怵的是这个异常世界运转得像市政自来水一样冷静：有明确的使用边界，也有账单一样准确的代价。你试着在地铁和房租的日常里悄悄动用了一次规则，困境确实立刻松动，但那天晚上你照镜子时，发现自己真的忘了某样东西。",
        "hooks": [
            "眼前这个死结用普通办法至少要半年才能解开，甚至可能彻底搭进去；而手里刚摸清的这条超现实规则只需要一秒钟就能改写结果。问题是，这次要付的代价清单上写着「重要之人对你的信任」，你动用，还是守规矩硬扛？",
            "地下长廊尽头的管理员推了推眼镜，把两份协议推到你面前：「规则可以借给你用一次，但违约的人通常回不到原来的日子。」",
        ],
        "ending_pages": [
            "风波平息后的那个周一早晨，{name}像往常一样刷卡进地铁站。头顶和窗外再也没有出现过那些怪诞的计数器和灰雾，空气里是早高峰特有的豆浆和煎饼味。",
            "你依然要算每个月的房租、交水电、赶早上的例会，但在那几个被规则放大的岔路口里，你第一次看清了自己最在乎的底线在哪里。",
            "那段越界的经历实实在在留下了一点痕迹：你少了一小段无伤大雅的记忆（或是多了一个只有自己知道的暗格），也保住了原本差点被生活碾碎的东西。",
            "前几天路过那家路口的小报亭时，老板冲你点了点头，递过来一份当天的晚报。「这周天气不错，」他说，「以后尽量别再按那个楼层了。」",
            "你接过报纸道了声谢，汇入人行道绿灯闪烁的人群里。世界还是那个普通的现实世界，只是你比大多数人多知道了一点它的脾气。",
        ],
    },
}


# ---- 主入口 ---------------------------------------------------------------


# ---------------------------------------------------------------------------
# 首幕拼接 Agent（原 pipeline/story_compose_agent.py）
# ---------------------------------------------------------------------------

from app.modules.guide.prompts import (
    format_writing_style_block,
    merge_banned_words,
    paragraph_guidance_for,
    resolve_writing_style,
    select_genre,
)
from app.infrastructure.llm import LLMGateway
from app.modules.story.models import Intent, SourceDigest
from app.common.text_utils import (
    clean_markdown_title,
    looks_like_planning_outline,
    normalize_narration_second_person,
    sanitize_story_prose,
)
from app.modules.story.agents.base import DynamicLLMAgent
from app.modules.story.agents.schemas import ComposeDecision

_CHOICE_SPLIT = "<<<CHOICES>>>"
_FS_SPLIT = "<<<FORESHADOW>>>"
_TITLE_SPLIT = "<<<TITLE>>>"
_CHOICE_SPLIT_RE = re.compile(r"<<<\s*CHOICES\s*>>>")
_FS_SPLIT_RE = re.compile(r"<<<\s*FORESHADOW\s*>>>")
_TITLE_SPLIT_RE = re.compile(r"<<<\s*TITLE\s*>>>")
_OFFLINE_SAFE_CHOICES = [
    ("当面追问清楚", "把藏着的话摊开问明白"),
    ("先按兵不动观察", "留出余地看清对方反应"),
    ("换个切入点试探", "绕开正面冲突另找线索"),
]


def _prefer_deepseek_kwargs(fn: Any) -> dict[str, Any]:
    """仅当网关方法签名支持 prefer_providers 或 **kwargs 时传入优先 DeepSeek 参数。"""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return {}
    supports_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    if supports_varkw or "prefer_providers" in sig.parameters:
        return {"prefer_providers": ("deepseek",)}
    return {}

_DECIDE_SYSTEM = (
    "你是互动叙事的『素材适配导演』，不是写手、不是检索员。"
    "判断搜来的真实经历拆分稿，与用户想要的主题/基调/当前缺口是否契合，"
    "决定这一章用哪些事件、弃哪些、缺口怎么补、埋什么伏笔。"
    "只输出严格合法 JSON，不要 Markdown、不要解释。"
)


_OPENING_HOOK_RULES: dict[str, str] = {
    "romance": (
        "【首幕开场铁律（言情）】第一句直接落在两人具体互动、交锋或带潜台词的对白上，严禁背景铺垫式开场"
        "（「那是个普通的下午」「我和他认识三年了」式开头一律禁止）；"
        "前 100 字内必须出现让读者想往下看的感情或相处钩子——不期而遇的尴尬场景 / 一句口是心非的反击 / "
        "一个下意识偏爱的小动作 / 共同任务里的观念摩擦；"
        "严禁硬编「贵重物件神秘失踪」「深夜黑影」等悬疑惊悚开局。"
    ),
    "healing": (
        "【首幕开场铁律（治愈）】第一句直接落在具体日常动作或家常对白上，严禁空洞背景铺垫；"
        "前 100 字内用一件承载记忆的小物、一句欲言又止的关心或突如其来的来电带出心里那个结。"
    ),
    "realistic": (
        "【首幕开场铁律（写实）】第一句直接落在真实处境、账单期限或关键对白上，严禁背景铺垫式开场"
        "（「那是个普通的下午」「认识三年了」式开头一律禁止）；"
        "前 100 字内给出具体现实冲突，可选切入方式：结果前置再倒回起因 / 关键对话切入 / 现实压力直击 / 悬念问句开场。"
    ),
    "angst": (
        "【首幕开场铁律（虐心）】第一句直接落在卡住人物两难的那一刻，严禁铺垫式开场；"
        "前 100 字内点出两边互相撕扯的现实条件或没法说出口的亏欠。"
    ),
    "uplift": (
        "【首幕开场铁律（逆袭）】第一句直接落在受压迫、吃闷亏或正面刁难的现场，严禁背景流水账；"
        "前 100 字内立住委屈来源与主角暗自捏紧的一张现实底牌。"
    ),
    "fantasy": (
        "【首幕开场铁律（奇幻）】第一句直接落在普通生活突然撞上超现实异变的瞬间，严禁长篇介绍世界观；"
        "前 100 字内给出第一条可感知的异常规则或代价契机。"
    ),
    "suspense": (
        "【首幕开场铁律】第一句直接落在事件、异常或反常对话上，严禁背景铺垫式开场"
        "（「那是个普通的下午」「我和他认识三年了」式开头一律禁止）；"
        "前 100 字内必须出现至少一个让读者想往下看的钩子——反常细节、一句没说完的话、"
        "不该出现的东西、或与主题冲突的举动；四种开场任选其一："
        "异常物件开场 / 关键对话切入 / 结果前置再倒回起因 / 悬念问句开场。"
    ),
}


def _opening_hook_rule(genre_id: str) -> str:
    if genre_id in ("suspense", "horror"):
        return _OPENING_HOOK_RULES["suspense"]
    return _OPENING_HOOK_RULES.get(genre_id, _OPENING_HOOK_RULES["realistic"])


def _digest_text(digest: SourceDigest | None, posts: list[Any]) -> str:
    if digest is not None:
        parts = [
            f"【梗概】{digest.summary}",
            f"【段落大纲】{digest.outline}",
            f"【人物】{digest.characters}",
            f"【时间线与转折因果】{digest.timeline}",
            f"【可改写素材点】{digest.rewrite_points}",
        ]
        anchors = "；".join(
            f"第{a.paragraph_index}段：{a.quote[:80]}" for a in digest.quote_anchors[:4] if a.quote
        )
        if anchors:
            parts.append(f"【可引用原文细节】{anchors}")
        # 为什么补这一段：top1 有精读拆分稿，但只要有拆分稿，原来的函数就完全忽略
        # 其余 posts——检索捞回来的备用帖等于白捞。这里用简短原文摘录把同主题
        # 备用帖也递到写手眼前，不改拆分稿本身，也不改写作文风要求。
        for idx, extra in enumerate(posts[1:], 2):
            excerpt = (
                (getattr(extra, "content_text", "") or "")[:420]
                .replace("\r", " ").replace("\n", " ")
            ).strip()
            if not excerpt:
                continue
            title = (getattr(extra, "title", "") or "真实经历").strip()[:30]
            parts.append(f"【同主题补充素材{idx}】《{title}》 {excerpt}")
        return "\n".join(p for p in parts if p and not p.endswith("】"))
    lines = []
    for i, p in enumerate(posts, 1):
        excerpt = (getattr(p, "content_text", "") or "")[:520].replace("\r", " ").replace("\n", " ")
        lines.append(f"【素材{i}】《{getattr(p, 'title', '')}》 {excerpt}")
    return "\n".join(lines) or "（本次检索没有可用素材，请完全依靠信息包自行创作）"


# ---------------------------------------------------------------------------
# 开局序章：纸嫁衣式沉浸开场（等图期间逐页大字流式呈现）
# ---------------------------------------------------------------------------

_PROLOGUE_SYSTEM = (
    "你是互动叙事游戏《人生岔路口》的序章写手。序章不是背景说明书，"
    "而是一场正在发生的戏：用真实细节把读者泡进场景，情绪一路爬到顶点，"
    "在最高点当场翻转，戛然而止——第一章正文将从这一刻接着写。"
    "只输出严格合法的 JSON 对象，不要 Markdown、不要解释。"
)

# 每个题材的「顶点情绪 → 翻转方向」。序章的灵魂在这一翻：
# 熟悉的东西一点点堆到你放松，再在你最没防备时变掉（参考纸嫁衣：喜堂→灵堂）。
_PROLOGUE_FLIP_HINTS: dict[str, str] = {
    "realistic": "日常的盼头被现实变故击中（盼望→变故）",
    "romance": "心动的顶点突然裂开一道缝（甜蜜→不安）",
    "healing": "最冷的时刻忽然透进一点暖光（低谷→转机）",
    "angst": "最幸福的瞬间被生生撕碎（幸福→撕裂）",
    "uplift": "跌到谷底的那一瞬露出转机的影子（绝望→不甘）",
    "suspense": "平静的日常突然露出反常的一角（正常→诡异）",
    "horror": "喜庆或熟悉的一切瞬间异化（喜→惧，可借中式婚俗/民俗仪式的异化）",
    "fantasy": "平凡日子突然撞进未知的门（平凡→未知）",
}


_SAME_SEX_INTENT_RE = re.compile(
    r"(?:同性|耽美|双男主|双女主|百合|BL|GL|gay|lesbian|男男|女女)",
    re.IGNORECASE,
)


def build_protagonist_gender_rule(intent: Intent, *, gender_override: str = "") -> str:
    """根据锁定主角性别构造相亲/恋爱对象性别一致性约束；若用户显式要求同性题材则不强翻。"""
    hint = intent.protagonist_hint or {}
    raw_gender = (gender_override or str(hint.get("gender") or "")).strip().lower()
    if raw_gender in ("男", "男性", "男主", "male", "m"):
        locked = "男"
    elif raw_gender in ("女", "女性", "女主", "female", "f"):
        locked = "女"
    else:
        return ""

    hint_text = " ".join(str(v) for v in hint.values() if v)
    intent_text = " ".join(
        [
            str(intent.theme or ""),
            str(intent.tone or ""),
            str(intent.takeaway or ""),
            str(intent.genre or ""),
            " ".join(str(k) for k in (intent.keywords or [])),
            hint_text,
        ]
    )
    if _SAME_SEX_INTENT_RE.search(intent_text):
        return f"主角「你」已锁定为{locked}性（尊重用户题材偏好，保持人物关系自然一致）。"

    if locked == "男":
        return (
            "【主角与感情对象性别铁律】主角「你」已锁定为男性。除非用户明确要求同性题材，"
            "否则相亲对象、恋人、伴侣、未婚妻/配偶等感情对象必须为女性；"
            "若参考素材原帖为女性答主视角（原帖相亲/恋爱对象为男性），"
            "改写时必须同步将该对象翻转为女性并调整对应称谓、代词（她）与细节，"
            "严禁照抄原帖男性对象导致男主与男性相亲/恋爱。"
        )
    return (
        "【主角与感情对象性别铁律】主角「你」已锁定为女性。除非用户明确要求同性题材，"
        "否则相亲对象、恋人、伴侣、未婚夫/配偶等感情对象必须为男性；"
        "若参考素材原帖为男性答主视角（原帖相亲/恋爱对象为女性），"
        "改写时必须同步将该对象翻转为男性并调整对应称谓、代词（他）与细节，"
        "严禁照抄原帖女性对象导致女主与女性相亲/恋爱。"
    )


class StoryComposeAgent(DynamicLLMAgent):
    """拼接 Agent：写前决策 -> 写整章正文 + 2~3 个选项 -> 回传伏笔种子。"""

    role_name = "StoryComposeAgent"

    def __init__(self, llm: LLMGateway | None = None) -> None:
        super().__init__(llm)

    # ---- 写前决策：拆分稿是参考，不是剧本 ----------------------------------

    async def decide(
        self,
        intent: Intent,
        digest: SourceDigest | None,
        posts: list[Any],
        gap: Any | None = None,
        ledger_slice: dict[str, Any] | None = None,
    ) -> ComposeDecision:
        """判断拆分稿契合度：契合就润色，不契合就抽部分事件自行创作。"""
        fallback = ComposeDecision(
            strategy="blend" if digest is not None else "original",
            fit_score=0.6 if digest is not None else 0.0,
            reason="LLM 未给出决策，按默认策略处理",
        )
        if self.llm is None or not getattr(self.llm, "is_live", False):
            return fallback
        ls = ledger_slice or {}
        facts = "；".join((ls.get("facts") or [])[:4])
        open_fs = "；".join((ls.get("foreshadows") or {}).get("open") or [])[:200]
        gender_rule = build_protagonist_gender_rule(intent)
        prompt = (
            f"主题：{intent.theme}\n基调：{intent.tone}\n世界观：{intent.world}\n"
            + (f"{gender_rule}\n" if gender_rule else "")
            + f"当前缺口：{getattr(gap, 'missing', '') or '（开局，尚未形成缺口）'}\n"
            f"已坐实事实：{facts or '（开局，无）'}\n"
            f"尚未回收的伏笔：{open_fs or '（无）'}\n\n"
            f"真实经历拆分稿：\n{_digest_text(digest, posts)}\n\n"
            "请输出 JSON，字段：\n"
            "- strategy：blend（很契合，润色拼接即可）/ extract（部分契合，取部分事件其余自创）/"
            " original（不契合，只用信息包自行创作）之一\n"
            "- fit_score：0~1 的契合度\n"
            "- use_points：要用的素材点（数组，最多 4 条短句）\n"
            "- drop_points：要弃掉的素材点（数组，最多 3 条短句）\n"
            "- fill_plan：缺口/不契合处怎么自行补足（1~2 句）\n"
            "- foreshadow_seed：本章要埋下的伏笔（数组，最多 2 条短句；无则空数组）\n"
            "- reason：一句话说明为什么这么决定\n"
            "注意：基调、时长不是缺口；素材与用户想要的冲突时以用户为准，不要用冲突素材。"
        )
        try:
            data = await self.llm.chat_json(
                _DECIDE_SYSTEM, prompt, temperature=0.3, max_tokens=700,
                required_keys=("strategy",),
                **_prefer_deepseek_kwargs(self.llm.chat_json),
            )
        except Exception as exc:  # noqa: BLE001 - LLM 失败按默认策略
            fallback.reason = f"决策 LLM 失败，按默认策略：{str(exc)[:80]}"
            return fallback
        if not isinstance(data, dict):
            return fallback
        strategy = data.get("strategy")
        if strategy not in ("blend", "extract", "original"):
            strategy = fallback.strategy
        def arr(key: str, n: int) -> list[str]:
            raw = data.get(key) or []
            return [x.strip()[:60] for x in raw if isinstance(x, str) and x.strip()][:n]
        try:
            score = float(data.get("fit_score", fallback.fit_score))
        except (TypeError, ValueError):
            score = fallback.fit_score
        return ComposeDecision(
            strategy=strategy,  # type: ignore[arg-type]
            fit_score=max(0.0, min(1.0, score)),
            use_points=arr("use_points", 4),
            drop_points=arr("drop_points", 3),
            fill_plan=str(data.get("fill_plan") or "")[:200],
            foreshadow_seed=arr("foreshadow_seed", 2),
            reason=str(data.get("reason") or "")[:160],
        )

    # ---- 开局序章：与首幕同一张蓝图，结构化保证承接 -------------------------

    async def compose_prologue(
        self,
        intent: Intent,
        digest: SourceDigest | None = None,
        posts: list[Any] | None = None,
        decision: ComposeDecision | None = None,
        gap: Any | None = None,
    ) -> list[str]:
        """生成开局序章：6~8 页、每页 2~3 个短句，最后一页停在翻转瞬间。

        为什么在 decision 之后单独调一次 LLM：序章要与首幕承接，必须拿到
        写前决策（素材取舍/情节安排/缺口方向）才能落笔；同一张蓝图长出来的
        序章和正文天然一致，比「正文写完再倒推序章」的关联强得多。
        任何失败都返回空列表——序章只是体验增强，绝不能挡开局。
        """
        if self.llm is None or not getattr(self.llm, "is_live", False):
            return []
        pack = select_genre(intent)
        flip = _PROLOGUE_FLIP_HINTS.get(pack.genre_id, _PROLOGUE_FLIP_HINTS["realistic"])
        parts = [
            f"故事主题：{intent.theme}",
            f"情感基调：{intent.tone}",
            f"题材：{pack.label}",
            f"本题材的翻转方向：{flip}",
        ]
        if intent.protagonist_hint:
            bits = [
                f"{k}={v}"
                for k, v in intent.protagonist_hint.items()
                if v and k in ("name", "gender", "age", "identity", "description")
            ]
            if bits:
                parts.append("主角设定：" + "，".join(bits))
        gender_rule = build_protagonist_gender_rule(intent)
        if gender_rule:
            parts.append(gender_rule)
        if decision is not None:
            pts = "；".join(decision.use_points[:4])
            if pts:
                parts.append(f"本章将使用的故事素材：{pts}")
            if decision.fill_plan:
                parts.append(f"情节安排：{decision.fill_plan}")
        missing = str(getattr(gap, "missing", "") or "").strip()
        if missing:
            parts.append(f"第一章正文要从这里接着写：{missing}")
        parts.append(f"真实素材拆分稿（参考，不是剧本）：\n{_digest_text(digest, posts or [])}")
        parts.append(
            "请按以下要求写「序章」，它将以逐页大字的形式呈现给玩家：\n"
            "1. 共 6~8 页，每页只写 2~3 个短句（每页 30~70 字；句子短、字少、画面感强）。\n"
            "2. 页与页之间情绪递进，四步走：\n"
            "   - 第 1 页（进行时）：直接演一场正在发生的事（一场婚礼/一顿年夜饭/"
            "一次搬家/一趟夜路），不要旁白式介绍背景设定。\n"
            "   - 中间几页（沉浸）：用真实细节（器物、规矩、人情、对话）把场景泡出质感，情绪慢慢爬坡。\n"
            "   - 倒数第二页（顶点）：把情绪推到最满——最喜/最暖/最期待/最平静。\n"
            "   - 最后一页（翻转）：就在这个顶点上按翻转方向当场翻转，戛然而止。\n"
            "3. 序章里出现的人物、地点、物件必须与第一章正文一致；最后一页停在翻转发生的瞬间，"
            "不要写翻转之后的事，也不要收尾总结。\n"
            "4. 全程必须使用第二人称「你/你的」称呼主角，严禁在引号外使用第一人称「我/我的」或用第三人称「他/她」指代主角；"
            "出场的重要配角姓名须与后文完全一致，严禁照抄原帖人名或中途改名。\n"
            "5. 短句白描，有画面；不要出现「序幕」「序章」字样，不要标题和解释。\n"
            '6. 只输出 JSON：{"pages": ["第一页内容", "第二页内容", ...]}'
        )
        try:
            data = await self.llm.chat_json(
                _PROLOGUE_SYSTEM, "\n".join(parts),
                temperature=0.9, max_tokens=1600, required_keys=("pages",),
                **_prefer_deepseek_kwargs(self.llm.chat_json),
            )
        except Exception as exc:  # noqa: BLE001 - 序章失败绝不挡开局
            logging.getLogger(__name__).warning("compose_prologue chat_json failed: %s", exc)
            return []
        raw = data.get("pages") if isinstance(data, dict) else None
        if not isinstance(raw, list):
            return []
        pages: list[str] = []
        for item in raw:
            if not isinstance(item, str):
                continue
            text = normalize_narration_second_person(item.strip())
            if 6 <= len(text) <= 140:
                pages.append(text)
        # 页数太少不成戏，宁缺毋滥：走无序章兜底
        if len(pages) < 4:
            return []
        return pages[:10]

    # ---- 提示词构造：完整题材规范 + 账本喂料 + 衔接禁令 ----------------------

    def _build_opening_prompt(
        self,
        intent: Intent,
        digest: SourceDigest | None,
        posts: list[Any],
        gap: Any | None = None,
        decision: ComposeDecision | None = None,
        ledger_slice: dict[str, Any] | None = None,
        pages: tuple[int, int] = (8, 10),
        page_chars: tuple[int, int] = (70, 110),
        prologue: list[str] | None = None,
    ) -> tuple[str, str]:
        pack = select_genre(intent)
        writing_style = str(getattr(intent, "writing_style", "") or "")
        style_pack = resolve_writing_style(writing_style)
        # 完整题材规范（吸收旧链路 build_system_prompt 的 persona/voice/全部铁律/禁用词 + 可选指定文风/Few-shot）
        rules = "；".join(pack.craft_rules)
        banned = "、".join(merge_banned_words(pack, writing_style)[:16])
        style_block = format_writing_style_block(writing_style)
        paragraph_guide = paragraph_guidance_for(writing_style)
        system = (
            f"{pack.persona}\n题材：{pack.label}\n【文风】{pack.voice}\n"
            + (f"{style_block}\n" if style_block else "")
            + f"【题材写作铁律】{rules}\n"
            + "【通用铁律】全程第二人称「你」；引号外叙述、心理、动作描写必须 100% 使用「你」「你的」「你们」，"
            "严禁在引号外出现第一人称「我」「我的」或用第三人称「他/她」指代主角；"
            "身份贴合主角档案，不抄原帖答主身份；"
            "正文里与「你」对话或互动的人物姓名必须与序章、人物账本完全一致，严禁中途改名或把参考素材里的原帖人名混入正文；"
            "写具体场景、动作、对白，不写空洞概括；"
            "严禁复述已写过的场景天气道具动作，回忆最多一句带过立刻回当下；"
            "到岔路口就悬停，不替主角做下一步决定；伏笔要有呼应，别埋无法收回的悬案。\n"
            + _opening_hook_rule(pack.genre_id) + "\n"
            + f"禁止套话：{banned}。\n"
            # 页数/每页字数从预算参数动态取，不再写死 500~700 字/5~6 页。
            # 为什么必须动态：一页一镜的分镜配图要求每页 70~110 字；写死旧值会让
            # 开局每页 400+ 字，分镜和背景图都对不上（2026-11-24 实测踩坑）。
            + "严格按以下格式输出，不要多余解释：\n"
            + f"1. 先写首幕正文，共约 {pages[0] * page_chars[0] // 100 * 100}~{pages[1] * page_chars[1] // 100 * 100} 字，"
            + "分页规则见下。\n"
            + paragraph_guide + "\n"
            + f"在完整自然段之间以 ---PAGE--- 分为 {pages[0]}~{pages[1]} 页，"
            + f"每页严格控制在 {page_chars[1]} 字以内（硬性上限，超过即违规；目标 {page_chars[0]}~{page_chars[1]} 字），"
            + "每页一到两个自然段；宁可多分一页，也不要把多屏内容挤进一页，"
            "第一页面必须是完整情节段落。把故事推进到一个必须拍板的岔路口就停住。\n"
            # 场景标记：与 genre_prompts 旧链路同一套约定；分镜 Agent 靠它确定场景锚点，
            # 模型不写时兜底逻辑仍能工作，但写上配图更准。
            + "- 场景标记：当这一页换了新的地点或时间段时，在这页正文最前面单独起一行写"
            " `---SCENE:地点·时间·天气---`（如 `---SCENE:老屋·深夜·雨---`）；"
            "同一场景连续几页不必重复写。这是给配图用的机器标记，不是正文，读取时会被去掉，不要解释它。\n"
            + "2. 正文写完后另起一行只写分隔符 " + _CHOICE_SPLIT + "。\n"
            + "3. 分隔符之后写 2 到 3 个分支选项（只有一个明显分岔时给 2 个，多个方向时给 3 个），"
            + "每行 `标签｜一句话提示`。标签必须是玩家能做的具体动作（6~12 字，以动词开头），"
            + "绝对不能写 bold/steady/twist 这类张力词或英文。选项必须方向分明、通向不同后果："
            + "一个偏激进冒险、一个偏稳妥守成、一个偏转向破局，但标签本身要写成具体动作。\n"
            + "4. 最后另起一行只写分隔符 " + _FS_SPLIT + "，下面每行写本章伏笔："
            + "`埋｜一句话悬念` 或 `收｜某伏笔的回收交代`；没有就留空。\n"
            + "5. 最后另起一行只写分隔符 " + _TITLE_SPLIT + "，下一行写一个6~18字的小说式故事标题。"
            + "取题标准：从刚写出的具体人物、事件、地点、物件或悬念里挑一个最有画面感的意象来命名，"
            + "像一个短篇小说的名字——具体、有张力、一读就想点开；"
            + "严禁用题材名或类型词（如「奇幻冒险」「悬疑推理」）、严禁复述用户主题、不剧透结局、不加书名号；"
            + "避免「我的XX」「XX的一天」这类平铺直叙的开头，也不要堆形容词；"
            + "风格示意：「除夕夜，我的退稿信自己飞了起来」「凌晨三点的拨号音」「第七封没寄出的信」"
            + "（仅示意气质与节奏，严禁照抄示例本身）。"
        )
        lines = [
            f"故事主题：{intent.theme}",
            f"情感基调：{intent.tone}",
            f"世界观：{'超现实' if intent.world == 'surreal' else '现实'}",
        ]
        if style_pack is not None:
            lines.append(f"指定文风：{style_pack.label}（严格遵守系统提示中的{style_pack.label}限制并参考示范微片段的节奏与语感）")
        if intent.keywords:
            lines.append("关键词：" + "、".join(intent.keywords[:8]))
        if intent.protagonist_hint:
            bits = [
                f"{k}={v}" for k, v in intent.protagonist_hint.items()
                if v and k in ("name", "gender", "age", "identity", "description")
            ]
            if bits:
                lines.append("主角设定：" + "，".join(bits))
        gender_rule = build_protagonist_gender_rule(intent)
        if gender_rule:
            lines.append(gender_rule)
        if gap is not None and str(getattr(gap, "missing", "") or "").strip():
            lines.append(f"当前缺口（开场要往这里推）：{gap.missing}")
        ls = ledger_slice or {}
        facts = "；".join((ls.get("facts") or [])[:6])
        timeline = "；".join((ls.get("timeline") or [])[:4])
        fs = ls.get("foreshadows") or {}
        open_fs = "；".join((fs.get("open") or [])[:5])
        if facts:
            lines.append(f"【已坐实事实（别推翻）】{facts}")
        if timeline:
            lines.append(f"【时间线】{timeline}")
        if open_fs:
            lines.append(f"【未回收的伏笔（本章要交代）】{open_fs}")
        if decision is not None:
            lines.append(
                f"\n【写前决策】策略={decision.strategy}（契合度 {decision.fit_score:.2f}）"
                f"｜理由：{decision.reason}"
            )
            if decision.use_points:
                lines.append("要用的素材：" + "；".join(decision.use_points))
            if decision.drop_points:
                lines.append("要弃掉的素材：" + "；".join(decision.drop_points))
            if decision.fill_plan:
                lines.append(f"缺口怎么补：{decision.fill_plan}")
            if decision.foreshadow_seed:
                lines.append("本章可埋伏笔：" + "；".join(decision.foreshadow_seed))
        if prologue:
            # 序章承接指令：玩家已经读过序章，正文从翻转瞬间的下一秒接着写。
            # 人物/地点/物件必须一致，不得复述序章，也不得矛盾——这是结构性约束，
            # 不是风格建议（2026-11-29 用户明确要求序章与正文强关联）。
            lines.append("\n【已呈现给玩家的序章（不可更改、不可复述，正文必须无缝承接）】")
            for idx, pg in enumerate(prologue, 1):
                lines.append(f"序章第{idx}页：{pg}")
            lines.append(
                "序章最后一页停在翻转发生的瞬间。首幕正文必须从这一瞬间的下一秒直接接着写："
                "人物、地点、物件与序章完全一致，不得重复叙述序章内容，不得与序章矛盾。"
            )
        lines.append("\n以下是搜索 Agent 对真实经历的拆分稿——它是参考素材，不是剧本：")
        lines.append(_digest_text(digest, posts))
        if decision is not None:
            lines.append(
                "\n按上面的写前决策处理素材：契合就润色拼接，不契合就只取契合的事件自行改写补足。"
                "以用户主题/基调/缺口为准，不要用与用户雷区冲突的素材。"
            )
        else:
            lines.append(
                "\n请以用户主题/基调/缺口为准处理上述素材：契合就自然融入故事，不契合或为空就自行构思具体事件。"
            )
        lines.append(
            "\n【直接写正文禁令】所有构思、素材取舍和伏笔安排全部只在内心完成，绝不能写进输出！"
            "严禁输出「创作方案」「章节定位」「情节推进」「明确弃用」等大纲说明或任何 Markdown 标题（# / ## / ###）。"
            "现在直接写出第二人称小说首幕正文第一句，并在结尾附上 <<<CHOICES>>>、<<<FORESHADOW>>> 和 <<<TITLE>>>。"
        )
        return system, "\n".join(lines)

    @staticmethod
    def _split_choice_line(line: str) -> tuple[str, str] | None:
        cleaned = line.strip().lstrip("-*0123456789.、 ").strip()
        if not cleaned or cleaned.startswith(("#", "<<<", "---")):
            return None
        for sep in ("｜", "|", "——", "—", "：", ":", " - "):
            if sep in cleaned:
                left, _, right = cleaned.partition(sep)
                label = left.strip()
                hint = right.strip()
                if not label:
                    return None
                if "cope" in label.lower():
                    return None
                if label.lower() in ("bold", "steady", "twist", "激进", "稳妥", "转向"):
                    cut = min(len(hint), 12)
                    for punct in ("，", "。", "；", "、", " "):
                        if punct in hint[:cut]:
                            cut = hint.index(punct)
                            break
                    label = hint[:cut].strip()[:12] or "往前走一步"
                return label[:24], hint[:80] or f"顺着「{label[:10]}」走下去"
        # 无分隔符但本身是干净的 4~24 字具体行动句，保留而不是粗暴丢弃
        if (
            4 <= len(cleaned) <= 24
            and "cope" not in cleaned.lower()
            and not any(tok in cleaned for tok in ("标签", "选项格式", "一句话提示"))
        ):
            return cleaned[:24], f"顺着「{cleaned[:12]}」走下去"
        return None

    def parse_composed(
        self, text: str
    ) -> tuple[str, list[dict[str, str]], dict[str, Any]]:
        """把输出切成正文 + 解析出的 0~3 个分化选项 + 伏笔增量（不塞入无脑兜底选项）。"""
        raw = (text or "").strip()
        choice_split = _CHOICE_SPLIT_RE.split(raw, maxsplit=1)
        if len(choice_split) == 2:
            body, tail = choice_split[0], choice_split[1]
        else:
            body, tail = raw, ""

        foreshadow_delta: dict[str, Any] = {"planted": [], "resolved": []}
        # 先从尾部剥离标题段，再切出伏笔段，避免顺序错位时把标题或伏笔行当成选项
        tail_no_title = _TITLE_SPLIT_RE.split(tail, maxsplit=1)[0]
        fs_split = _FS_SPLIT_RE.split(tail_no_title, maxsplit=1)
        choice_block = fs_split[0]
        if len(fs_split) == 2:
            fs_tail = _TITLE_SPLIT_RE.split(fs_split[1], maxsplit=1)[0]
            for line in fs_tail.splitlines():
                line = line.strip().lstrip("-*0123456789.、 ").strip()
                if "｜" not in line and "|" not in line:
                    continue
                if "｜" in line:
                    kind, _, hook = line.partition("｜")
                else:
                    kind, _, hook = line.partition("|")
                hook = hook.strip()[:120]
                if not hook:
                    continue
                key = "planted" if kind.strip() == "埋" else ("resolved" if kind.strip() == "收" else "")
                if key:
                    foreshadow_delta[key].append(hook)

        choices: list[dict[str, str]] = []
        for line in choice_block.splitlines():
            parsed = self._split_choice_line(line)
            if not parsed:
                continue
            label, hint = parsed
            if any(c["label"] == label for c in choices):
                continue
            choices.append({"label": label, "hint": hint})
            if len(choices) >= 3:
                break
        body = sanitize_story_prose(body)
        return body, choices[:3], foreshadow_delta

    async def _repair_choices_via_llm(
        self,
        body_text: str,
        intent: Intent,
        decision: ComposeDecision | None,
    ) -> list[dict[str, str]]:
        """当首幕正文已成稿但模型漏写/写坏选项标记时，基于刚写的正文现场补全 2~3 个分化抉择。"""
        if self.llm is None or not getattr(self.llm, "is_live", False) or not hasattr(self.llm, "chat_json"):
            return []
        pack = select_genre(intent)
        excerpt = (body_text or "").strip()[-900:]
        plan_hint = f"\n情节安排参考：{decision.fill_plan}" if decision and decision.fill_plan else ""
        prompt = (
            f"故事主题：{intent.theme}｜题材：{pack.label}｜基调：{intent.tone}{plan_hint}\n\n"
            f"刚才写完的首幕正文末尾：\n{excerpt}\n\n"
            "请紧接上面最后一幕的处境与在场人物，为主角「你」设计 2 到 3 个方向分明的具体行动选项：\n"
            "1. 每个 label 为 6~16 字的中文具体动作（动词开头，紧贴当下物件/对话/关系），严禁出现「cope」或任何英文词汇、严禁空洞占位语。\n"
            "2. 每个 hint 为 8~24 字的一句话后果暗示。\n"
            '严格输出 JSON：{"choices":[{"label":"...","hint":"..."},{"label":"...","hint":"..."}]}'
        )
        try:
            data = await self.llm.chat_json(
                "你是《人生岔路口》的互动分支设计总监，只输出贴合当前正文的严格合法 JSON。",
                prompt,
                temperature=0.45,
                max_tokens=500,
                required_keys=("choices",),
                **_prefer_deepseek_kwargs(self.llm.chat_json),
            )
        except Exception as exc:  # noqa: BLE001
            logging.getLogger(__name__).warning("compose_opening_stream _repair_choices_via_llm failed: %s", exc)
            return []
        raw_items = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(raw_items, list):
            return []
        repaired: list[dict[str, str]] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            label = str(item.get("label") or "").strip().lstrip("-*0123456789.、 ").strip()
            hint = str(item.get("hint") or "").strip()
            if not label or "cope" in label.lower() or len(label) < 3:
                continue
            if any(c["label"] == label[:24] for c in repaired):
                continue
            repaired.append({
                "label": label[:24],
                "hint": hint[:80] or f"顺着「{label[:12]}」走下去",
            })
            if len(repaired) >= 3:
                break
        return repaired

    async def compose_opening_stream(
        self,
        intent: Intent,
        digest: SourceDigest | None,
        posts: list[Any],
        gap: Any | None = None,
        ledger_slice: dict[str, Any] | None = None,
        *,
        max_tokens: int = 16384,  # 正文顶拉满模型级上限：反转章任务重，防止写满旧顶(4K)被截断拒收
        temperature: float = 0.85,
        draft: dict[str, Any] | None = None,
        pages: tuple[int, int] = (8, 10),
        page_chars: tuple[int, int] = (70, 110),
    ) -> AsyncIterator[dict[str, Any]]:
        """流式写首幕：先出写前决策，再边生成边吐正文 delta，最后吐 composed。"""
        work = draft if draft is not None else {}
        if work.get("composed"):
            if work.get("pages"):
                yield {"event": "pages", "pages": work["pages"]}
            yield work["composed"]
            return
        decision = (ComposeDecision.model_validate(work["decision"]) if work.get("decision")
                    else await self.decide(intent, digest, posts, gap, ledger_slice))
        work["decision"] = decision.model_dump(mode="json")
        yield {"event": "decision", "decision": work["decision"]}

        # 序章：玩家开局先读的纸嫁衣式开场（逐页大字流式）。与首幕同一张蓝图生成，
        # 最后一页的翻转瞬间就是第一章的开场事件——结构性保证承接，后续不偏离。
        # 失败返回空列表绝不挡开局；断线重连时 work（=run.opening_draft）里已有，直接复用。
        prologue_pages: list[str] = [
            p for p in (work.get("prologue") or []) if isinstance(p, str) and p.strip()
        ]
        if not prologue_pages:
            prologue_pages = await self.compose_prologue(intent, digest, posts, decision, gap)
            work["prologue"] = prologue_pages
        if prologue_pages:
            yield {"event": "prologue", "pages": prologue_pages}

        system, user = self._build_opening_prompt(
            intent, digest, posts, gap, decision, ledger_slice, pages=pages, page_chars=page_chars,
            prologue=prologue_pages or None,
        )
        prefix = list(work.get("pages") or [])
        if prefix:
            user += ("\n【已完成、不可改写的开局正文】\n" + "\n---PAGE---\n".join(prefix)
                     + f"\n从最后一页之后续写余下 {max(1, pages[0]-len(prefix))}~{max(1, pages[1]-len(prefix))} 页，"
                       "不要重写已完成开场，保留因果与伏笔；最后仍须输出完整选项、伏笔及基于整个开局的标题。")
            yield {"event": "pages", "pages": prefix}
        published = len(prefix)
        pack = select_genre(intent)
        started = time.perf_counter()
        raw = ""
        body_text = ""
        choices: list[dict[str, str]] = []
        fs_delta: dict[str, Any] = {"planted": [], "resolved": []}
        title = ""
        retry_reason = ""

        for attempt in range(2):
            cur_system = system
            cur_user = user
            if attempt > 0:
                if retry_reason == "short":
                    cur_system = system + (
                        f"\n\n【重要纠偏】必须写出完整的 {pages[0]}~{pages[1]} 页小说正文，并用 ---PAGE--- 分页，"
                        "结尾必须附带 <<<CHOICES>>>（2~3 行「标签｜提示」）、<<<FORESHADOW>>> 和 <<<TITLE>>>。"
                    )
                    cur_user = user + (
                        f"\n\n【重要纠偏】上一轮输出过短且未按要求分页和输出分支选项。"
                        f"请重新完整写出第二人称首幕故事（{pages[0]}~{pages[1]} 页，每页 {page_chars[0]}~{page_chars[1]} 字，"
                        "使用 ---PAGE--- 分页），并在末尾严格附上 <<<CHOICES>>>、<<<FORESHADOW>>> 和 <<<TITLE>>>。"
                    )
                else:
                    cur_system = system + "\n\n【重要纠偏】严禁输出创作方案、章节定位、大纲、人物要点、Markdown 标题（#）或写作思考过程。"
                    cur_user = user + (
                        "\n\n【重要纠偏】你上一轮错误输出了创作方案/大纲而非小说正文。请立即全部作废，"
                        "禁止任何「###」「创作方案」「章节定位」等规划内容，直接从第二人称故事正文第一句开写，"
                        "最后附上 <<<CHOICES>>>、<<<FORESHADOW>>> 和 <<<TITLE>>>。"
                    )
            full: list[str] = []
            pending_chunks: list[str] = []
            released = bool(prefix)
            aborted_outline = False
            stream_kwargs = {
                "max_tokens": max_tokens,
                "temperature": temperature,
                "disable_thinking": True,
                "require_complete": True,
                **_prefer_deepseek_kwargs(self.llm.stream_text),
            }
            async for chunk in self.llm.stream_text(cur_system, cur_user, **stream_kwargs):
                if not chunk:
                    continue
                if not full:
                    logging.getLogger(__name__).info("opening_llm_ttft_ms=%.1f", (time.perf_counter()-started)*1000)
                full.append(chunk)
                buf = "".join(full)
                body = _CHOICE_SPLIT_RE.split(buf, maxsplit=1)[0]
                has_choice_marker = len(_CHOICE_SPLIT_RE.split(buf, maxsplit=1)) > 1
                if not released:
                    if looks_like_planning_outline(body):
                        aborted_outline = True
                        retry_reason = "outline"
                        break
                    pending_chunks.append(chunk)
                    if len(body) >= 180 or "---PAGE---" in body or has_choice_marker:
                        released = True
                        head_body = sanitize_story_prose(body)
                        if head_body and not has_choice_marker:
                            yield {"event": "delta", "text": head_body}
                        pending_chunks.clear()
                    else:
                        continue
                else:
                    if body:
                        yield {"event": "delta", "text": chunk if not has_choice_marker else ""}
                pages_now = [
                    *prefix,
                    *[normalize_narration_second_person(p) for p in completed_stream_pages(body, pack, max(1, 6 - len(prefix)))],
                ]
                if len(pages_now) > published:
                    published = len(pages_now)
                    work["pages"] = pages_now
                    yield {"event": "pages", "pages": pages_now}

            if aborted_outline:
                logging.getLogger(__name__).warning("compose_opening_stream detected planning outline in stream head; retrying cleanly")
                continue

            raw = "".join(full)
            if not released and pending_chunks:
                head_raw = "".join(pending_chunks)
                head_body = sanitize_story_prose(_CHOICE_SPLIT_RE.split(head_raw, maxsplit=1)[0])
                if head_body and not looks_like_planning_outline(head_body):
                    yield {"event": "delta", "text": head_body}
                    pages_now = [
                        *prefix,
                        *[normalize_narration_second_person(p) for p in completed_stream_pages(_CHOICE_SPLIT_RE.split(head_raw, maxsplit=1)[0], pack, max(1, 6 - len(prefix)))],
                    ]
                    if len(pages_now) > published:
                        published = len(pages_now)
                        work["pages"] = pages_now
                        yield {"event": "pages", "pages": pages_now}

            title = ""
            raw_choice_split = _CHOICE_SPLIT_RE.split(raw, maxsplit=1)
            if len(raw_choice_split) == 2 and _TITLE_SPLIT_RE.search(raw_choice_split[1]):
                title_parts = _TITLE_SPLIT_RE.split(raw, maxsplit=1)
                raw = title_parts[0]
                title_tail = title_parts[1]
                title = title_tail.strip().splitlines()[0] if title_tail.strip() else ""
            title = clean_markdown_title(title)
            if looks_like_planning_outline(title) or "创作方案" in title or "写作方案" in title:
                title = ""

            body_text, choices, fs_delta = self.parse_composed(raw)
            if not body_text:
                if attempt == 0 and not prefix:
                    retry_reason = "short"
                    continue
                raise RuntimeError("拼接 Agent 未生成正文")
            if looks_like_planning_outline(body_text):
                if attempt == 0 and not prefix:
                    retry_reason = "outline"
                    logging.getLogger(__name__).warning("compose_opening_stream output looked like planning outline; retrying cleanly")
                    continue
                raise RuntimeError("模型输出了创作构思大纲而非故事正文，请重试")
            if (
                attempt == 0
                and not prefix
                and getattr(self.llm, "strict_required", False)
                and "---PAGE---" not in raw
                and len(body_text) < 320
                and len(choices) < 2
            ):
                retry_reason = "short"
                logging.getLogger(__name__).warning(
                    "compose_opening_stream output too short/unpaged without choices (chars=%d); retrying cleanly",
                    len(body_text),
                )
                continue
            break
        else:
            raise RuntimeError("模型输出了创作构思大纲而非故事正文，请重试")

        if len(choices) < 2:
            repaired = await self._repair_choices_via_llm(body_text, intent, decision)
            for item in repaired:
                if len(choices) >= 3:
                    break
                if not any(c["label"] == item["label"] for c in choices):
                    choices.append(item)
        if len(choices) < 2:
            if getattr(self.llm, "strict_required", False):
                raise RuntimeError("首幕未生成有效分支选项，请重试")
            for label, hint in _OFFLINE_SAFE_CHOICES:
                if len(choices) >= 2:
                    break
                if not any(c["label"] == label for c in choices):
                    choices.append({"label": label, "hint": hint})
        if prefix:
            # The original pages must remain byte-for-byte stable on retry.
            body_text = "\n---PAGE---\n".join([*prefix, body_text])
        # 模型没显式列伏笔时，用决策阶段的伏笔种子作为新埋伏笔
        if not fs_delta["planted"] and decision.foreshadow_seed:
            fs_delta["planted"] = decision.foreshadow_seed[:2]
        work["composed"] = {
            "event": "composed",
            "body": body_text,
            "title": title,
            "choices": choices,
            "foreshadow_delta": fs_delta,
            "decision": decision.model_dump(mode="json"),
        }
        yield work["composed"]

