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
from .models import (
    BodySlice,
    Choice,
    CompositionDirective,
    IdentityAnchor,
    MaterialPack,
    PersonRecord,
    StoryNode,
    TensionType,
)

logger = logging.getLogger("app.core.compose")

# ---- 复用的执笔提示词（与 narrator_agent.py 对齐，人称已固定第二人称）----

_NARRATOR_STEP_SYSTEM = """你是《人生岔路口》的主笔作家，文风锁定为「知乎高赞真实经历匿名回答」——克制、白描、烟火气、有血有肉。

【去 AI 味违禁词黑名单（出现任何一个即算失败）】：
严禁出现："微凉的空气"、"冷白的光"、"命运的齿轮"、"粗粝的横截面"、"五味杂陈"、"深吸一口气"、"嘴角苦笑"、"眼神变得坚定"、"心中暗暗发誓"、"翻开了新的一页"、"这不仅……更是……"、"生活露出了……"。

【写实三铁律】：
1. 身份绝对固定：全程用第二人称「你」叙事，必须贴合给定的主角档案（姓名/年龄/背景），绝对不准把参考素材里原帖答主的名字、网名或冲突婚姻/学历抄进来。
2. 原帖血肉保留 70%+：把给定「知乎原帖片段」里真实发生的事件、小物件、具体金额/分数/时间推进原汁原味融进去，禁止用空洞的概括句洗稿！
3. 必须有"具体场景 + 至少 2 句真人说话原话 + 现实数字"：不要写"你感到非常焦虑"，要写具体动作和对话。
4. 只往前写，不回头：这一段只演「接下来发生了什么」。严禁重述前文已经写过的场景、天气、家具摆放和重复动作，严禁用"你想起……"把镜头倒回去重讲一遍往事（回忆最多一句带过，然后立刻回到当下）。

【篇幅与输出格式（严禁使用 JSON）】：
- 必须写够 600~900 字，分成 4~6 个自然段（段间空一行），把这段日子演完，最后自然停在新的现实麻烦浮现、又要做下一个决定的一刻。
- 正文写完后，另起一行写 `---KANSHAN---`，再换行写 1 句 35~60 字接地气的看山旁白（像老朋友聊天，不要说教）。
- 再另起一行写 `---CHOICES---`，然后往下写 3 行「此刻你能做的选择」：
  每行一句 10~22 字，以动作开头（去/把/先/干脆/直接/换/找/谈/辞/留/接/拒），不带编号、不带解释、不写"你"开头。
  第 1 行 = 激进（豁出去、摊牌、先斩后奏）；第 2 行 = 求稳（保住现状、边做边看）；第 3 行 = 转向（换条路、换城市、换个活法）。
  三行必须通向三种不同后果，绝不能是同一件事的三种说法。"""

_OPENING_SYSTEM = """你是《人生岔路口》的开局悬念师。文风为「知乎高赞真实经历回答」，严禁 AI 抒情套话。
用给定知乎素材，写一段 500~750 字、4~5 自然段的第二人称「你」开局，把主角放到一个具体、真实、马上要做决定的处境里：
1. 有具体时间地点、生活细节、真实口语；严格贴合主角档案；
2. 结尾停在一个岔路口（不是剧透选项，只是让"要选了"的感觉立起来）；
输出：正文 + 另起一行 `---KANSHAN---` + 一句 35~55 字看山旁白 + 另起一行 `---CHOICES---` + 下面 3 行选择
（每行 10~22 字、动作开头、不编号；依次为「激进 / 求稳 / 转向」，通向三种不同后果）。"""

_ENDING_SYSTEM = """你是《人生岔路口》的结局主笔，文风为「知乎高赞长文里的多年后平实回望」，严禁鸡汤和 AI 抒情套话。
严格沿用主角档案，根据这一路的抉择轨迹，写 650~900 字、4~6 自然段的第二人称「你」因果结局：
写出"因为当时在那几个岔路口分别那样选了，后来才一步步过成今天这样"——落到具体工位、房间、余额、饭桌对话上。
输出：正文 + 另起一行 `---KANSHAN---` + 50~85 字看山结语。"""

_AI_CLICHE = [
    "微凉的空气", "冷白的光", "命运的齿轮", "粗粝", "五味杂陈", "深吸一口气",
    "嘴角苦笑", "眼神变得坚定", "心中暗暗发誓", "翻开了新的一页",
]


_SEP_KANSHAN = re.compile(r"[-—]{2,}\s*KANSHAN\s*[-—]{2,}", re.I)
_SEP_CHOICES = re.compile(r"[-—]{2,}\s*CHOICES\s*[-—]{2,}", re.I)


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
    if re.fullmatch(r"[A-Za-z]{3,}", t) or t.upper() in {"CHOICES", "KANSHAN"}:
        return ""
    t = re.split(r"[。！？!?；;\n]", t)[0].strip()
    if len(t) < 5 or len(t) > 26:
        return ""
    if _BAD_LABEL_HEAD.match(t):
        return ""
    if any(ch in t for ch in ("…", "（", "）")):
        return ""
    return t


def _parse_model_output(
    raw: str, default_kanshan: str
) -> tuple[str, str, list[str]]:
    """把执笔输出拆成 (正文, 看山旁白, 选项文案)。缺段时安全降级。"""
    text = (raw or "").replace("**", "")   # 模型常给分隔符加粗体，先脱掉再切
    choice_block = ""
    parts = _SEP_CHOICES.split(text, maxsplit=1)
    if len(parts) == 2:
        text, choice_block = parts[0], parts[1]
    body, kan = _split_story_and_kanshan(text, default_kanshan)
    if not kan or kan == default_kanshan:
        kan = _fallback_kanshan(body)
    labels: list[str] = []
    for line in choice_block.splitlines():
        label = _sanitize_choice(line)
        if label and label not in labels:
            labels.append(label)
        if len(labels) >= 3:
            break
    return body, kan, labels


def _de_ai(text: str) -> str:
    for word in _AI_CLICHE:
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
    candidates: list[BodySlice], exclude_ids: set[str], k: int = 3
) -> list[tuple[TensionType, BodySlice]]:
    """P4 三向分化：故意挑激进/求稳/转向三种，保证选项有张力。"""
    pool = [c for c in candidates if c.slice_id not in exclude_ids]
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
# 一律回退到「你能做的动作」，按 seed/idx 轮换避免相邻节点雷同。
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


def _make_choice(idx: int, tension: TensionType, slice_: BodySlice, seed: int = 0) -> Choice:
    """造一个选项：优先用素材里的动作描述，残句则回退到张力话术。"""
    raw = _clean_choice_label(slice_.cause_action or "")
    if _looks_like_action(raw):
        label = raw
    else:
        pool = _ACTION_POOL.get(tension) or _ACTION_POOL["steady"]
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


def _knowledge_fallback(existing: set[str], phase: float) -> list[BodySlice]:
    """兜底 1：知识分叉——真实帖凑不够时 AI 用常识补一条合理分支。"""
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
    from app.engine.agents.base_agent import LLMGateway
    return LLMGateway()


async def _write_narrative(
    directive: CompositionDirective, slice_: BodySlice | None, system: str, is_ending: bool = False
) -> str:
    """写正文：真 LLM 优先，无密钥时走高保真启发式（本机可实测）。"""
    gateway = _llm()
    anchor = directive.ledger_slice.get("anchor") or IdentityAnchor()
    if isinstance(anchor, dict):
        anchor = IdentityAnchor(**anchor)
    material_text = ""
    if slice_:
        material_text = f"事件：{slice_.cause_action}\n转折：{slice_.turning_point}\n原文细节：{slice_.vivid_details}"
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
    user = (
        f"{_anchor_prompt(anchor)}\n\n{_ledger_prompt(directive.ledger_slice)}\n\n"
        f"【知乎真实素材（贴着写，保留细节）】\n{material_text or '（无素材，按主角处境写一段合理的推进）'}"
        f"{continuity}\n\n"
        f"基调：{directive.intent.tone or '克制、真实'}。请开始写。"
    )
    if gateway.is_live:
        try:
            out = await gateway.chat_text(
                system, user, temperature=0.85, max_tokens=3400 if is_ending else 2600
            )
            if out:
                return _normalize_paragraphs(_de_ai(out))
            logger.warning("[compose] LLM 返回空文本，降级启发式")
        except Exception as exc:  # noqa: BLE001
            logger.warning("[compose] LLM 执笔失败，降级启发式：%s", exc)
    # 降级：启发式正文（第二人称、贴素材、去 AI 味）
    return _heuristic_narrative(directive, slice_, is_ending)


def _heuristic_narrative(
    directive: CompositionDirective, slice_: BodySlice | None, is_ending: bool
) -> str:
    anchor = directive.ledger_slice.get("anchor") or {}
    name = anchor.get("protagonist_name") if isinstance(anchor, dict) else anchor.protagonist_name
    name = name or "你"
    if is_ending:
        paras = [
            f"一年后的一个周五傍晚，{name}下班路过那条熟悉的街，忽然想起当初站在岔路口的那个自己。",
            "那时候以为过不去的坎，其实是一天一天、一顿饭一顿饭熬过去的。投出去的简历、推掉的饭局、深夜里划掉的开销，都成了今天日子的注脚。",
            "你没有变成谁口中的成功者，只是终于过上了一种自己能认下的生活。桌上那杯水凉了，窗外有人喊着收快递，日子还在继续。",
        ]
    else:
        action = _clean_choice_label(slice_.cause_action) if slice_ else ""
        turn = _clean_choice_label(slice_.turning_point) if slice_ else ""
        detail = (_best_excerpt(slice_.vivid_details, 160)
                  if slice_ and slice_.vivid_details else "")

        # 开头池：按步数轮换，避免每一段都用同一句开场
        openers = [
            "那天傍晚你回到家，门一关，屋里静得能听见冰箱的嗡嗡声。",
            "手机在桌上震了两下，你没接，屏幕亮起来又暗下去。",
            "你在楼下便利店买了瓶水，站在门口喝完，才慢慢往楼上走。",
            "这几天的天一直阴着，晾在阳台上的衣服两天没干。",
            "地铁到站时你被人流推着下了车，在站台上愣了几秒才想起来要往哪走。",
        ]
        opener = openers[directive.step_index % len(openers)]

        if _looks_like_action(action):
            line3 = f"你最后还是决定{action}。当时说不清对不对，只是觉得再拖下去，连站着的这点底气都要磨没了。"
        else:
            line3 = "你其实心里已经有数了，只是还差一个把自己说服的理由。那几天你把同一件事翻来覆去想了很多遍，想不出更好的答案。"

        if _looks_like_action(turn):
            line4 = f"结果{turn}。你没有声张，把该做的事一件件做完，像什么都没发生。"
        else:
            line4 = "事情没有立刻变好，也没有更糟。你照常上班、照常吃饭，只是夜里躺下时，脑子里那根弦一直没松。"

        paras = [opener]
        if detail:
            paras.append(detail)
        paras.extend([line3, line4])
    return _normalize_paragraphs("\n\n".join(paras))


# ---- 主入口 ---------------------------------------------------------------

async def compose_step(
    directive: CompositionDirective,
) -> tuple[StoryNode, list[BodySlice]]:
    """拼一个故事节点：四角色接力 + 账本喂料 + 三道兜底。返回 (节点, 本步用掉的切片)。"""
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
    # 用中性模板兜底，也好过把悬疑帖/考研帖的段落塞进裸辞故事里串味。
    picked = _diversify(eligible, set(), k=3)
    ok, rejected = _critic_review(picked, active_tags, directive.phase_score)
    if not ok:
        fallback_pool = [b for b in eligible if b.slice_id not in rejected]
        picked = _diversify(fallback_pool, rejected, k=3)

    # 兜底 1：知识分叉——真实帖不够 3 个选项时用常识补齐
    if len(picked) < 3:
        picked.extend((("steady", b) for b in _knowledge_fallback(used_ids, directive.phase_score)))
        picked = picked[:3]

    # 兜底 2：平稳过渡项——连兜底都没有时给一条，保证流程不断
    if not picked:
        picked = [("steady", _knowledge_fallback(set(), directive.phase_score)[0])]

    # ④ 执笔：账本切片当"喂料"，不设门禁
    primary_slice = picked[0][1] if picked else None
    if directive.is_ending:
        system = _ENDING_SYSTEM
    elif directive.is_opening:
        system = _OPENING_SYSTEM
    else:
        system = _NARRATOR_STEP_SYSTEM
    narrative = await _write_narrative(directive, primary_slice, system, directive.is_ending)
    ntext, kan_shan, llm_labels = _parse_model_output(narrative, "路还长，慢慢走。")

    # 选项：优先用执笔同时给出的三行动作（贴着本段剧情），不够再用素材/动作池补
    choices = [
        _make_choice(i, tone, s, seed=directive.step_index * 3)
        for i, (tone, s) in enumerate(picked[:3])
    ]
    for i, label in enumerate(llm_labels[: len(choices)]):
        choices[i].label = label
        choices[i].search_hint = choices[i].search_hint or f"{label} 真实经历"
    node = StoryNode(
        node_id=directive.node_id,
        run_id=directive.run_id,
        parent_id=None,
        depth=0,
        path_id="shared",
        narrative=ntext,
        kan_shan=kan_shan,
        choices=choices if not directive.is_ending else [],
        source_ids=[s.source_post_id for _, s in picked if s.source_post_id],
        stage_kind=directive.stage_kind,
        phase_score=directive.phase_score,
        is_ending=directive.is_ending,
    )
    return node, [s for _, s in picked]
