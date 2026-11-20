"""拼接 Agent（蓝图 §8）：无状态工具，读素材包写叙事、造分支。

对外一个角色，对内四角色接力（复用现有 verify 过的工艺）：
  ① 切片师：原文 -> 开头钩 + 转折片（本内核的切片在搜索 Agent 侧完成，这里消费胶囊）
  ② 选片导演：四步漏斗挑 Top3（水位窗口 / 前置互斥 / 可达性 / 三向分化）
  ③ 审查员：三尺复审（防早熟 / 防吃书 / 防雷同），不过驳回重选
  ④ 执笔：第二人称"你"、去 AI 味黑名单、70% 原帖细节

关键差异（相对旧实现）：
- 账本只当地基：身份锚浇死 + 写前喂料 + 写后复核；**不做选片阶段的硬门禁**。
- 三道兜底：知识分叉 / 平稳过渡 / 死胡同回溯（保证故事一定讲得完）。
"""

from __future__ import annotations

import logging
import re
from typing import Any

from ..config import get_settings
from .genre_prompts import (
    BASE_BANNED,
    GenrePack,
    PromptKind,
    build_system_prompt,
    get_pack,
    select_genre,
    stage_guidance,
)
from .models import (
    BodySlice,
    Choice,
    CompositionDirective,
    HeadSlice,
    IdentityAnchor,
    MaterialPack,
    PersonRecord,
    StoryNode,
    TensionType,
)

logger = logging.getLogger("app.core.compose")

# 执笔提示词已拆到 genre_prompts.py：按题材（言情/恐怖/悬疑/治愈/虐心/逆袭/奇幻/现实）
# 各一整套写作规范，再叠加通用铁律 + 分页节拍 + 输出格式。
_AI_CLICHE = list(BASE_BANNED)


_SEP_KANSHAN = re.compile(r"[-—]{2,}\s*KANSHAN\s*[-—]{2,}", re.I)
_SEP_CHOICES = re.compile(r"[-—]{2,}\s*CHOICES\s*[-—]{2,}", re.I)
_SEP_PAGE = re.compile(r"\n?\s*[-—]{2,}\s*PAGE\s*[-—]{2,}\s*\n?", re.I)
# 模型偶尔不用分页符而是写「第1页」「【第二页】」，也要能切开
_PAGE_HEADING = re.compile(r"^\s*[【\[]?\s*第\s*[0-9一二三四五六七八九十]+\s*页\s*[】\]]?\s*[:：]?\s*$", re.M)
_LEADING_PAGE_HEADING = re.compile(
    r"^\s*[【\[]?\s*第\s*[0-9一二三四五六七八九十]+\s*页\s*[】\]]?\s*[:：·.\s]*\n?"
)
_SENTENCE_BOUNDARY = re.compile(r"(?<=[。！？!?])[”’」』】》）]*")


def _split_story_and_kanshan(raw: str, default: str) -> tuple[str, str]:
    # 模型偶尔把分隔符写成 "--- KANSHAN ---" 或全角破折号，必须模糊匹配
    parts = _SEP_KANSHAN.split(raw, maxsplit=1)
    if len(parts) == 2:
        lines = [ln.strip(" -—") for ln in parts[1].strip().splitlines() if ln.strip(" -—")]
        return parts[0].strip(), (lines[0] if lines else default)
    return raw.strip(), default


def _fallback_kanshan(body: str) -> str:
    """模型没给旁白时，用正文最后一句兜底（不能每段都回同一句话术）。"""
    sents = [s.strip() for s in re.split(r"(?<=[。！？!?])", body or "") if s.strip()]
    if sents:
        last = sents[-1].strip("。！？")
        if 10 <= len(last) <= 60:
            return last
        if len(last) > 60:
            return last[-56:]
    return "路还长，慢慢走。"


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
    """尝试从页面中点附近切开，保证左右两半至少各有 min_half 字。"""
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

    # 单段长文本按句末标点切分
    matches = list(_SENTENCE_BOUNDARY.finditer(page))
    if len(matches) >= 2:
        best_pos = -1
        best_min = 0
        for m in matches[:-1]:
            pos = m.end()
            left = page[:pos].strip()
            right = page[pos:].strip()
            mn = min(len(left), len(right))
            if len(left) >= min_half and len(right) >= min_half and mn > best_min:
                best_min = mn
                best_pos = pos
        if best_pos > 0:
            return page[:best_pos].strip(), page[best_pos:].strip()
    return None


def _split_pages(
    body: str,
    pages_range: tuple[int, int] = (5, 6),
    page_chars: tuple[int, int] = (150, 220),
) -> list[str]:
    """把正文切分成连载页；优先用 ---PAGE---，缺失或偏离时做稳健均衡分页。"""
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
            longest_idx = max(range(len(pages)), key=lambda i: len(pages[i]))
            split_res = _split_one_page(pages[longest_idx], min_half=min_half)
            if not split_res:
                break
            left, right = split_res
            pages[longest_idx : longest_idx + 1] = [left, right]

    return pages or [raw]


def _parse_model_output(
    raw: str,
    default_kanshan: str,
    *,
    pack: GenrePack | None = None,
    pages_range: tuple[int, int] = (5, 6),
    page_chars: tuple[int, int] = (150, 220),
) -> tuple[list[str], str, str, list[str]]:
    """把执笔输出拆成 (分页列表, 完整正文, 看山旁白, 选项文案)。缺段时安全降级。"""
    text = (raw or "").replace("**", "")   # 模型常给分隔符加粗体，先脱掉再切
    choice_block = ""
    parts = _SEP_CHOICES.split(text, maxsplit=1)
    if len(parts) == 2:
        text, choice_block = parts[0], parts[1]
    body, kan = _split_story_and_kanshan(text, default_kanshan)

    raw_pages = _split_pages(body, pages_range, page_chars)
    pages = [_normalize_paragraphs(_de_ai(p, pack)) for p in raw_pages]
    pages = [p for p in pages if p]
    if not pages:
        fallback_body = _normalize_paragraphs(_de_ai(body, pack))
        pages = [fallback_body] if fallback_body else []
    narrative = "\n\n".join(pages)

    kan = _de_ai(_SEP_PAGE.sub("", kan).strip(), pack)
    if not kan or kan == default_kanshan:
        kan = _fallback_kanshan(narrative)

    labels: list[str] = []
    for line in choice_block.splitlines():
        label = _sanitize_choice(line)
        if label and label not in labels:
            labels.append(label)
        if len(labels) >= 3:
            break
    return pages, narrative, kan, labels


def _de_ai(text: str, pack: GenrePack | None = None) -> str:
    banned = pack.all_banned() if pack is not None else _AI_CLICHE
    for word in banned:
        text = text.replace(word, "")
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _normalize_paragraphs(text: str) -> str:
    """单换行升空行，保证段落之间空一行；顺手清掉模型留下的分隔线残渣。"""
    text = text.replace("\r", "")
    lines = [
        ln.strip() for ln in text.split("\n")
        if ln.strip() and not re.fullmatch(r"[-—*_=\s]{2,}", ln.strip())
    ]
    return "\n\n".join(lines)


def _anchor_prompt(anchor: IdentityAnchor) -> str:
    return (
        f"主角：{anchor.protagonist_name or '（未定，你按素材定一个并全程不变）'}，"
        f"性别{anchor.gender or '未定'}，{anchor.age or '年龄未定'}，"
        f"身世{anchor.background or '未定'}，身份{anchor.identity or '未定'}。\n"
        f"世界观：{'现实本格' if anchor.world == 'realistic' else '超现实变革'}。"
        f"全程第二人称「你」。只用真实素材，不编造。\n"
        + (f"用户雷区（绝不可碰）：{'、'.join(anchor.user_avoid)}。\n" if anchor.user_avoid else "")
    )


def _ledger_prompt(ledger_slice: dict[str, Any]) -> str:
    """账本切片 = 写前喂料（提醒），不是选片门禁。"""
    anchor = ledger_slice.get("anchor") or {}
    parts = ["【已坐实的事实（写这段前先读，别推翻）】"]
    persons = ledger_slice.get("persons") or []
    person_notes: list[str] = []
    for p in persons:
        if not isinstance(p, dict):
            continue
        name = str(p.get("name") or "").strip()
        role = str(p.get("role") or "").strip()
        if not name or role == "主角":
            continue
        desc_parts = [x for x in (p.get("identity"), "、".join(p.get("traits") or [])) if x]
        person_notes.append(f"- 人物 {name}（{role or '配角'}）" + (f"：{'，'.join(desc_parts)}" if desc_parts else ""))
    if person_notes:
        parts.append("【已出场人物（人设与关系别写串）】")
        parts.extend(person_notes[:6])
    for fact in ledger_slice.get("facts") or []:
        parts.append(f"- {fact}")
    for t in ledger_slice.get("timeline") or []:
        parts.append(f"- 时间线 {t}")
    if ledger_slice.get("causality"):
        parts.append("【因果账本（变化必须有铺垫）】")
        for c in ledger_slice["causality"]:
            parts.append(f"- {c}")
    if anchor.get("person") == "second":
        parts.append("【人称铁律】第二人称「你」，全程不变。")
    return "\n".join(parts) if len(parts) > 1 else ""


# ---- 四步漏斗选片（复用 cognition/tools.py 的确定性逻辑）-------------------

def _phase_window(slice_: BodySlice, phase: float) -> bool:
    """P1 水位窗口：不能从早期直接跳到高潮。"""
    return slice_.phase_score <= phase + 0.25


def _preconditions_ok(slice_: BodySlice, active_tags: set[str]) -> bool:
    """P2 前置/互斥校验：防穿帮。"""
    if any(tag not in active_tags for tag in slice_.preconditions):
        return False
    return not any(tag in active_tags for tag in slice_.incompatible_tags)


def _diversify(
    candidates: list[BodySlice],
    exclude_ids: set[str],
    k: int = 3,
    *,
    target_phase: float | None = None,
) -> list[tuple[TensionType, BodySlice]]:
    """P4 三向分化：按目标水位就近取片，故意挑激进/求稳/转向三种，保证选项有张力。"""
    pool = [c for c in candidates if c.slice_id not in exclude_ids]
    if target_phase is not None:
        pool.sort(key=lambda c: (abs(c.phase_score - target_phase), c.phase_score))
    else:
        pool.sort(key=lambda c: c.phase_score)
    if not pool:
        return []
    tones: list[TensionType] = ["bold", "steady", "twist"]
    picked: list[tuple[TensionType, BodySlice]] = []
    # 先按「不同帖子」各取一条，让三个选项真的指向三种可能
    seen_src: set[str] = set()
    for c in pool:
        if len(picked) >= k:
            break
        if c.source_post_id in seen_src:
            continue
        seen_src.add(c.source_post_id)
        picked.append((tones[len(picked) % len(tones)], c))
    # 帖子数不够才允许同帖再取
    if len(picked) < k:
        used_ids = {s.slice_id for _, s in picked}
        for c in pool:
            if len(picked) >= k:
                break
            if c.slice_id in used_ids:
                continue
            picked.append((tones[len(picked) % len(tones)], c))
    return picked


def _critic_review(
    picked: list[tuple[TensionType, BodySlice]], active_tags: set[str], phase: float
) -> tuple[bool, set[str]]:
    """审查员三尺：防早熟 / 防吃书 / 防雷同。返回 (是否通过, 被驳回的 slice_id)。"""
    rejected: set[str] = set()
    if phase < 0.28:
        for _, s in picked:
            if s.phase_score >= 0.68:
                rejected.add(s.slice_id)  # 防早熟跳步
    texts = [s.cause_action for _, s in picked]
    for i, s in enumerate(picked):
        if not s[1].cause_action.strip():
            rejected.add(s[1].slice_id)
        if any(j != i and texts[i] and texts[i] == texts[j] for j in range(len(texts))):
            rejected.add(s[1].slice_id)  # 防选项雷同
        if not _preconditions_ok(s[1], active_tags):
            rejected.add(s[1].slice_id)  # 防吃书/穿帮
    return (len(rejected) == 0, rejected)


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

# 只有以这些动词/意图开头的句子，才像「你能做的动作」，可以直接当选项
_ACTION_HEADS = (
    "去", "把", "接受", "拒绝", "辞", "留下", "找", "告诉", "放弃", "坚持",
    "试", "先", "干脆", "不再", "直接", "换", "回", "搬", "签", "谈", "跟",
    "向", "给", "接", "拒", "离", "留", "开始", "停下", "等", "硬", "赌",
)

# 明显是原文残句的开头，不能当选项
_BAD_LABEL_HEAD = re.compile(
    r"^(但|这|那|我|你|他|她|就|第|如|所|因|而且|所以|如果|虽然|因为|于是)"
)


def _looks_like_action(text: str) -> bool:
    """判断一段文本能不能当「你要做的动作」。"""
    t = (text or "").strip()
    if len(t) < 5 or len(t) > 24:
        return False
    if _BAD_LABEL_HEAD.match(t):
        return False
    # 不能带符号残片
    if any(ch in t for ch in ("…", "・", "·", "\"", "“", "”", "（", "）", "(")):
        return False
    return t.startswith(_ACTION_HEADS)


def _clean_choice_label(text: str, fallback: str = "继续把眼前这件事做完") -> str:
    """选项文案清理：取第一句、去句首语气词/编号，截到一句完整的话。"""
    t = (text or "").strip()
    t = re.sub(r"^[0-9一二三四五六七八九十、.．\s]+", "", t)
    # 取第一个句末标点前的片段（含顿号，长句常在顿号处截断）
    first = re.split(r"[。！？!?；;，,、]", t, maxsplit=1)[0].strip()
    if len(first) < 4:
        first = t[:24].strip()
    return (first[:26] or fallback)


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


def _make_choice(
    idx: int,
    tension: TensionType,
    slice_: BodySlice,
    seed: int = 0,
    pack: GenrePack | None = None,
) -> Choice:
    """造一个选项：优先用素材里的动作描述，残句则回退到对应题材的张力话术。"""
    raw = _clean_choice_label(slice_.cause_action or "")
    if _looks_like_action(raw):
        label = raw
    else:
        genre_pool = _GENRE_ACTION_POOLS.get(pack.genre_id, _ACTION_POOL) if pack else _ACTION_POOL
        pool = genre_pool.get(tension) or genre_pool.get("steady") or _ACTION_POOL["steady"]
        label = pool[(seed + idx) % len(pool)]

    hint = _clean_choice_label(slice_.turning_point or "")
    if not _looks_like_action(hint):
        hint = ""
    return Choice(
        choice_id=f"c{idx + 1}",
        label=label,
        hint=hint[:30],
        tension=tension,
        search_hint=slice_.search_hint or f"{label} 真实经历",
        source_id=slice_.source_post_id,
    )


def _knowledge_fallback(
    existing: set[str], phase: float, pack: GenrePack | None = None
) -> list[BodySlice]:
    """兜底 1：知识分叉——真实帖凑不够时 AI 用常识补一条合理分支（贴合当前题材）。"""
    if pack is not None and pack.genre_id in _GENRE_ACTION_POOLS:
        pool = _GENRE_ACTION_POOLS[pack.genre_id]
        templates = [
            (pool["bold"][0], "事情立刻往前推了一步，也把你推到了更紧要的局面里"),
            (pool["steady"][0], "你先稳住了眼前的局面，但暗处的压力并没有散去"),
            (pool["twist"][0], "换了个切入点后，原本卡住的地方露出了新的线索"),
        ]
    else:
        templates = [
            ("硬着头皮把眼前这件事做完，先稳住局面", "局面虽没好转，但你摸清了里面的门道"),
            ("找信得过的人摊开聊一次，重新盘算", "对方的一句话让你换了个角度看问题"),
            ("干脆停一停，把节奏交还给自己", "空下来之后，真正想要的东西反而清楚了"),
        ]
    out: list[BodySlice] = []
    for i, (action, turn) in enumerate(templates):
        sid = f"kb-{phase:.2f}-{i}"
        if sid in existing:
            continue
        out.append(BodySlice(
            slice_id=sid,
            source_post_id="",
            cause_action=action,
            turning_point=turn,
            vivid_details="",
            source_kind="agent_knowledge",
            search_hint=f"{action} 真实经历",
        ))
    return out


# ---- 执笔（真 LLM + 降级启发式）------------------------------------------

def _llm() -> Any:
    from app.core.llm_gateway import LLMGateway
    return LLMGateway()


def _resolve_pack(directive: CompositionDirective) -> GenrePack:
    return get_pack(directive.genre) if directive.genre else select_genre(directive.intent)


async def _write_narrative(
    directive: CompositionDirective,
    slices: list[BodySlice],
    pack: GenrePack,
    system: str,
    is_ending: bool = False,
    head: HeadSlice | None = None,
) -> str:
    """写正文：真 LLM 优先，无密钥时走高保真分题材分页启发式（本机可实测）。"""
    gateway = _llm()
    anchor = directive.ledger_slice.get("anchor") or IdentityAnchor()
    if isinstance(anchor, dict):
        anchor = IdentityAnchor(**anchor)

    material_blocks: list[str] = []
    if directive.is_opening and head and (head.raw_excerpt or head.opening_scene):
        material_blocks.append(f"【开局参考原文】\n{head.raw_excerpt or head.opening_scene}")
    if slices:
        primary = slices[0]
        material_blocks.append(
            f"【主素材（贴着写，保留事件与细节）】\n"
            f"事件：{primary.cause_action}\n"
            f"转折：{primary.turning_point}\n"
            f"原文细节：{primary.vivid_details}"
        )
        extras = [s for s in slices[1:3] if s.source_kind == "zhihu" and s.vivid_details]
        if extras:
            extra_lines = [
                f"- 片段{idx + 1}：{ex.vivid_details}" for idx, ex in enumerate(extras)
            ]
            material_blocks.append(
                "【补充真实细节素材（可化用细节/支线，不抄答主身份）】\n" + "\n".join(extra_lines)
            )
    material_text = "\n\n".join(material_blocks)

    # 全篇节奏定位
    pacing = stage_guidance(
        pack, directive.stage_kind, directive.step_index, directive.total_rounds, is_ending=is_ending
    )

    # 衔接：只给上一段「停在哪」，明确禁止重述写过的场面
    continuity = ""
    if directive.previous_tail:
        continuity = (
            "\n\n【上一段停在这里（衔接用，严禁复述）】\n"
            f"……{directive.previous_tail}\n"
        )
        if directive.previous_choice:
            continuity += f"（读者刚才选的是：{directive.previous_choice}）\n"
        continuity += (
            "要求：从上一段停下的那一刻往前推进——换新的时间点、新的事、新的对话。"
            "不许再把上一段写过的场景、天气、道具、动作重新描一遍，也不许用"
            "「你想起」把镜头倒回去重讲一遍往事。"
        )

    lo, hi = directive.pages_per_node
    c_lo, c_hi = directive.page_chars
    takeaway_line = f"｜读者想带走：{directive.intent.takeaway}" if directive.intent.takeaway else ""
    material_section = (
        f"【知乎真实素材（贴着写，保留细节）】\n{material_text}"
        if material_text
        else "【当前无外部素材，请结合主角档案与前文由 LLM 直接预测并推进接下来的故事】"
    )
    user = (
        f"{_anchor_prompt(anchor)}\n\n{_ledger_prompt(directive.ledger_slice)}\n\n"
        f"{pacing}\n\n"
        f"{material_section}"
        f"{continuity}\n\n"
        f"题材：{pack.label}｜基调：{directive.intent.tone or pack.tone_hint}{takeaway_line}。\n"
        f"请严格按 system 中的「{pack.label}」规范与 {lo}~{hi} 页（每页 {c_lo}~{c_hi} 字）分页格式开始写。"
    )
    if gateway.is_live:
        try:
            out = await gateway.chat_text(
                system,
                user,
                temperature=pack.temperature,
                max_tokens=4200 if is_ending else 3800,
            )
            if out and out.strip():
                return out
            logger.warning("[compose] LLM 返回空文本，降级启发式")
        except Exception as exc:  # noqa: BLE001
            if getattr(gateway, "strict_required", False) and not material_text:
                raise
            logger.warning("[compose] LLM 执笔失败，降级启发式：%s", exc)
    elif getattr(gateway, "strict_required", False) and not material_text:
        gateway.ensure_live()
    # 降级：分题材分页启发式正文（第二人称、贴素材、去 AI 味）
    return _heuristic_narrative(directive, slices, pack, is_ending, head=head)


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
        "kanshan_step": "账算清了，路也就摆在眼前了，下一步看你往哪边迈。",
        "kanshan_ending": "没有标准答案的人生里，你亲手走出来的这一趟，每一步都算数。",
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
        "kanshan_step": "嘴上说得越轻描淡写，心里往往越在意，这一步你打算往前还是往后退？",
        "kanshan_ending": "所有弯路和试探到最后都成了见证，还好你们没有在最关键的那一步松手。",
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
        "kanshan_step": "心里的结往往不是想通的，是在某个平常瞬间慢慢松开的。",
        "kanshan_ending": "生活照旧有琐碎和遗憾，但你已经学会把温柔留给自己，也留给在乎的人。",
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
        "kanshan_step": "真正的两难从来不是对与错，而是两条路都要割掉你身上的一块肉。",
        "kanshan_ending": "有些失去换不回补偿，人能做的只是认下自己的选择，然后带着伤疤继续生活。",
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
        "kanshan_step": "让人憋屈的人最怕你真有底牌且敢掀桌，现在筹码在你手里。",
        "kanshan_ending": "翻盘不是为了炫耀，是为了从此以后把决定权牢牢抓回自己手里。",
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
        "kanshan_step": "每个看似巧合的细节背后，往往都有人在替时间打补丁。",
        "kanshan_ending": "真相水落石出的时候，最让人回味无穷的往往不是凶手是谁，而是每个人当时为什么要那样选。",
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
        "kanshan_step": "别急着开门，先想清楚门外那个东西为什么知道你的作息。",
        "kanshan_ending": "你活下来了，但有些事情好像并没有随着搬家彻底画上句号。",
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
        "kanshan_step": "超现实能力从来不是免死金牌，它更像一张利息极高的信用卡。",
        "kanshan_ending": "奇观褪去以后，真正撑住你的还是你在普通日子里守住的那条底线。",
    },
}


def _heuristic_narrative(
    directive: CompositionDirective,
    slices: list[BodySlice],
    pack: GenrePack,
    is_ending: bool,
    head: HeadSlice | None = None,
) -> str:
    """无 LLM 密钥时的分题材分页降级模板：保证严格 5~6 页、贴素材、无 AI 味套话。"""
    anchor = directive.ledger_slice.get("anchor") or {}
    name = anchor.get("protagonist_name") if isinstance(anchor, dict) else anchor.protagonist_name
    name = name or "你"
    cfg = _GENRE_HEURISTIC_SCENES.get(pack.genre_id, _GENRE_HEURISTIC_SCENES["realistic"])
    lo = max(1, directive.pages_per_node[0])

    if is_ending:
        raw_pages = [p.format(name=name) for p in cfg["ending_pages"]]
        while len(raw_pages) < lo:
            raw_pages.insert(-1, "那天以后日子照旧往前走，那些曾经让你夜里睡不着的顾虑，也一项项有了着落。")
        pages = raw_pages[:lo]
        kan = cfg["kanshan_ending"]
        return "\n---PAGE---\n".join(pages) + f"\n---KANSHAN---\n{kan}"

    primary = slices[0] if slices else None
    secondary = slices[1] if len(slices) > 1 else None
    action = _clean_choice_label(primary.cause_action) if primary else ""
    turn = _clean_choice_label(primary.turning_point) if primary else ""

    head_excerpt = (
        _best_excerpt(head.raw_excerpt or head.opening_scene, 180)
        if directive.is_opening and head and (head.raw_excerpt or head.opening_scene)
        else ""
    )
    detail1 = _best_excerpt(primary.vivid_details, 180) if primary and primary.vivid_details else ""
    detail2 = _best_excerpt(secondary.vivid_details, 160) if secondary and secondary.vivid_details else ""

    openers: list[str] = cfg["openers"]
    opener = openers[directive.step_index % len(openers)]
    if directive.previous_choice:
        opener = f"你选了「{directive.previous_choice}」。\n\n{opener}"

    p2 = head_excerpt or detail1 or cfg["middle"]
    if head_excerpt and detail1:
        p3 = detail1
    elif detail2:
        p3 = detail2
    elif _looks_like_action(action):
        p3 = f"事情很快推到这一步，你不得不考虑要不要直接{action}。身边的人给了完全不同的提醒，让你越发摸不准哪条路代价更小。"
    else:
        p3 = cfg["middle"]

    if _looks_like_action(turn):
        p4 = f"眼看着局面又起了一层变化，下一步可能就是{turn}。你把零碎的线索和手头能动用的东西在心里过了一遍，没敢掉以轻心。"
    else:
        p4 = "到了下午局面又起了一层新波澜，原本以为已经按住的那头突然冒出新的岔子。你在原地停了几秒，把退路重新算了一遍。"

    hooks: list[str] = cfg["hooks"]
    p5 = hooks[directive.step_index % len(hooks)]

    pages = [opener, p2, p3, p4, p5]
    while len(pages) < lo:
        pages.insert(-1, "你又多问了两句确认细节，对方没直接把话说死，只留给你一个更紧迫的期限。")
    pages = pages[:lo]
    return "\n---PAGE---\n".join(pages) + f"\n---KANSHAN---\n{cfg['kanshan_step']}"


# ---- 主入口 ---------------------------------------------------------------

async def compose_step(
    directive: CompositionDirective,
) -> tuple[StoryNode, list[BodySlice]]:
    """拼一个故事节点：四角色接力 + 账本喂料 + 题材提示词 + 分页解析。返回 (节点, 本步用掉的切片)。"""
    pack = _resolve_pack(directive)
    bodies = [b for m in directive.materials for b in m.bodies]
    active_tags: set[str] = set()
    for ledger in directive.ledger_slice.get("facts") or []:
        active_tags.add(str(ledger)[:8])
    used_ids = {b.slice_id for b in (m.bodies[0] for m in directive.materials if m.bodies)}

    # ②③ 选片导演 + 审查员（四步漏斗 + 三尺复审，不过则换候选重选）
    eligible = [
        b for b in bodies
        if _phase_window(b, directive.phase_score) and b.source_kind == "zhihu"
    ]
    # 水位窗口太紧会导致「一个都选不出」直接掉到兜底模板。
    # 放宽一档：宁可用稍稍靠后的真实片段，也不要用模板凑数（真实感优先）。
    if len(eligible) < 3:
        eligible = [
            b for b in bodies
            if b.source_kind == "zhihu" and b.phase_score <= directive.phase_score + 0.55
        ]
    # 注意：不再无脑放宽到「全部切片」——同话题素材耗尽时，
    # 用题材知识分叉兜底，也好过把考研帖/裸辞帖塞进恐怖/言情里串味。
    picked = _diversify(eligible, set(), k=3, target_phase=directive.phase_score)
    ok, rejected = _critic_review(picked, active_tags, directive.phase_score)
    if not ok:
        fallback_pool = [b for b in eligible if b.slice_id not in rejected]
        picked = _diversify(fallback_pool, rejected, k=3, target_phase=directive.phase_score)

    # 兜底 1：知识分叉——真实帖不够 3 个选项时用贴合题材的常识补齐
    if len(picked) < 3:
        picked.extend(
            ("steady", b) for b in _knowledge_fallback(used_ids, directive.phase_score, pack=pack)
        )
        picked = picked[:3]

    # 兜底 2：平稳过渡项——连兜底都没有时给一条，保证流程不断
    if not picked:
        picked = [("steady", _knowledge_fallback(set(), directive.phase_score, pack=pack)[0])]

    # ④ 执笔：题材提示词 + 账本喂料 + 5~6 页连载节拍
    kind: PromptKind = (
        "ending" if directive.is_ending else ("opening" if directive.is_opening else "step")
    )
    system = build_system_prompt(
        pack, kind, pages=directive.pages_per_node, page_chars=directive.page_chars
    )
    head = (
        next((m.head for m in directive.materials if m.head is not None), None)
        if directive.is_opening
        else None
    )
    feed_slices = [s for _, s in picked]
    raw_output = await _write_narrative(
        directive, feed_slices, pack, system, directive.is_ending, head=head
    )
    pages, ntext, kan_shan, llm_labels = _parse_model_output(
        raw_output,
        "路还长，慢慢走。",
        pack=pack,
        pages_range=directive.pages_per_node,
        page_chars=directive.page_chars,
    )

    # 选项：优先用执笔同时给出的三行动作（贴着本段剧情），不够再用素材/题材动作池补
    choices = [
        _make_choice(i, tone, s, seed=directive.step_index * 3, pack=pack)
        for i, (tone, s) in enumerate(picked[:3])
    ]
    for i, label in enumerate(llm_labels[: len(choices)]):
        choices[i].label = label
        choices[i].search_hint = choices[i].search_hint or f"{label} 真实经历"

    validation_report_dict: dict[str, Any] | None = None
    if not directive.is_ending and choices:
        from .pipeline.schemas import CandidateChoiceSpec, ContinuityContext, TimelineEventRecord
        from .pipeline.story_validator_agent import StoryValidatorAgent

        anchor_raw = directive.ledger_slice.get("anchor") or {}
        if isinstance(anchor_raw, dict):
            proto_desc = (
                f"{anchor_raw.get('protagonist_name') or '主角'}，"
                f"{anchor_raw.get('gender') or ''}，"
                f"{anchor_raw.get('age') or ''}，"
                f"{anchor_raw.get('background') or ''}"
            )
        else:
            proto_desc = str(anchor_raw)
        past_events = [
            TimelineEventRecord(
                seq=idx + 1,
                step_index=idx,
                chosen_action=directive.previous_choice if idx == 0 and directive.previous_choice else "",
                narrative_excerpt=str(t_line),
            )
            for idx, t_line in enumerate(directive.ledger_slice.get("timeline") or [])
        ]
        ctx = ContinuityContext(
            protagonist_summary=proto_desc,
            world=str(directive.intent.world),
            genre=pack.genre_id,
            step_index=directive.step_index,
            total_stages=directive.total_rounds,
            phase_score=directive.phase_score,
            active_tags=active_tags,
            past_events=past_events,
            past_choices=[directive.previous_choice] if directive.previous_choice else [],
            current_narrative=ntext,
            established_facts=[str(f) for f in (directive.ledger_slice.get("facts") or [])],
        )
        specs = [
            CandidateChoiceSpec(
                choice_id=ch.choice_id,
                label=ch.label,
                hint=ch.hint,
                tension=ch.tension,
            )
            for ch in choices
        ]
        repaired_specs, val_rep = await StoryValidatorAgent().audit_and_repair_choices(ctx, specs)
        for idx, sp in enumerate(repaired_specs[: len(choices)]):
            choices[idx].label = sp.label
            choices[idx].hint = sp.hint
        validation_report_dict = val_rep.model_dump(mode="json")

    # 仅记录主素材及有实际细节喂料的素材 ID（最多 2 篇），避免单回合吃光小众题材本地池
    used_sources: list[str] = []
    for idx, (_, s) in enumerate(picked):
        sid = s.source_post_id
        if not sid or sid in used_sources:
            continue
        if idx == 0 or s.vivid_details:
            used_sources.append(sid)
        if len(used_sources) >= 2:
            break
    if not used_sources:
        used_sources = list(dict.fromkeys(s.source_post_id for _, s in picked if s.source_post_id))

    node = StoryNode(
        node_id=directive.node_id,
        run_id=directive.run_id,
        parent_id=None,
        depth=0,
        path_id="shared",
        narrative=ntext,
        pages=pages,
        genre=pack.genre_id,
        kan_shan=kan_shan,
        choices=choices if not directive.is_ending else [],
        source_ids=used_sources,
        stage_kind=directive.stage_kind,
        phase_score=directive.phase_score,
        is_ending=directive.is_ending,
        validation_report=validation_report_dict,
    )
    return node, [s for _, s in picked]
