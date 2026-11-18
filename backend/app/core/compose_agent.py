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

# ---- 复用的执笔提示词（与 narrator_agent.py 对齐，人称已固定第二人称）----

_NARRATOR_STEP_SYSTEM = """你是《人生岔路口》的主笔作家，文风锁定为「知乎高赞真实经历匿名回答」——克制、白描、烟火气、有血有肉。

【去 AI 味违禁词黑名单（出现任何一个即算失败）】：
严禁出现："微凉的空气"、"冷白的光"、"命运的齿轮"、"粗粝的横截面"、"五味杂陈"、"深吸一口气"、"嘴角苦笑"、"眼神变得坚定"、"心中暗暗发誓"、"翻开了新的一页"、"这不仅……更是……"、"生活露出了……"。

【写实三铁律】：
1. 身份绝对固定：全程用第二人称「你」叙事，必须贴合给定的主角档案（姓名/年龄/背景），绝对不准把参考素材里原帖答主的名字、网名或冲突婚姻/学历抄进来。
2. 原帖血肉保留 70%+：把给定「知乎原帖片段」里真实发生的事件、小物件、具体金额/分数/时间推进原汁原味融进去，禁止用空洞的概括句洗稿！
3. 必须有"具体场景 + 至少 2 句真人说话原话 + 现实数字"：不要写"你感到非常焦虑"，要写具体动作和对话。

【篇幅与输出格式（严禁使用 JSON）】：
- 必须写够 600~900 字，分成 4~6 个自然段（段间空一行），把这段日子演完，最后自然停在新的现实麻烦浮现、又要做下一个决定的一刻。
- 正文写完后，另起一行写 `---KANSHAN---`，再换行写 1 句 35~60 字接地气的看山旁白（像老朋友聊天，不要说教）。"""

_OPENING_SYSTEM = """你是《人生岔路口》的开局悬念师。文风为「知乎高赞真实经历回答」，严禁 AI 抒情套话。
用给定知乎素材，写一段 500~750 字、4~5 自然段的第二人称「你」开局，把主角放到一个具体、真实、马上要做决定的处境里：
1. 有具体时间地点、生活细节、真实口语；严格贴合主角档案；
2. 结尾停在一个岔路口（不是剧透选项，只是让"要选了"的感觉立起来）；
输出：正文 + 另起一行 `---KANSHAN---` + 一句 35~55 字看山旁白（不用 JSON）。"""

_ENDING_SYSTEM = """你是《人生岔路口》的结局主笔，文风为「知乎高赞长文里的多年后平实回望」，严禁鸡汤和 AI 抒情套话。
严格沿用主角档案，根据这一路的抉择轨迹，写 650~900 字、4~6 自然段的第二人称「你」因果结局：
写出"因为当时在那几个岔路口分别那样选了，后来才一步步过成今天这样"——落到具体工位、房间、余额、饭桌对话上。
输出：正文 + 另起一行 `---KANSHAN---` + 50~85 字看山结语。"""

_AI_CLICHE = [
    "微凉的空气", "冷白的光", "命运的齿轮", "粗粝", "五味杂陈", "深吸一口气",
    "嘴角苦笑", "眼神变得坚定", "心中暗暗发誓", "翻开了新的一页",
]


def _split_story_and_kanshan(raw: str, default: str) -> tuple[str, str]:
    if "---KANSHAN---" in raw:
        left, right = raw.split("---KANSHAN---", 1)
        comment = right.strip().splitlines()[0] if right.strip() else default
        return left.strip(), comment
    return raw.strip(), default


def _de_ai(text: str) -> str:
    for word in _AI_CLICHE:
        text = text.replace(word, "")
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _normalize_paragraphs(text: str) -> str:
    """单换行升空行，保证段落之间空一行。"""
    text = text.replace("\r", "")
    lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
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
    for i in range(min(k, len(pool))):
        tone = tones[i % len(tones)]
        picked.append((tone, pool[i]))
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


def _make_choice(idx: int, tension: TensionType, slice_: BodySlice) -> Choice:
    label = _clean_choice_label(slice_.cause_action)
    return Choice(
        choice_id=f"c{idx + 1}",
        label=label,
        hint=slice_.turning_point[:30],
        tension=tension,
        search_hint=slice_.search_hint or f"{label}后来怎么样了",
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
    user = (
        f"{_anchor_prompt(anchor)}\n\n{_ledger_prompt(directive.ledger_slice)}\n\n"
        f"【知乎真实素材（贴着写，保留细节）】\n{material_text or '（无素材，按主角处境写一段合理的推进）'}\n\n"
        f"基调：{directive.intent.tone or '克制、真实'}。请开始写。"
    )
    if gateway.is_live:
        try:
            out = await gateway.chat_text(system, user, temperature=0.85, max_tokens=2000)
            if out:
                return _normalize_paragraphs(_de_ai(out))
        except Exception:
            pass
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
        action = _clean_choice_label(slice_.cause_action) if slice_ else "先把眼前的事做起来"
        turn = _clean_choice_label(slice_.turning_point) if slice_ else "方向似乎清楚了一点"
        detail = _to_second_person(slice_.vivid_details[:150]) if slice_ and slice_.vivid_details else "你在手机备忘录里划掉一笔开销，房租的数字还是那么扎眼。"
        paras = [
            f"第二天早上，你比闹钟早醒了十分钟。窗外天刚亮，楼下早餐铺的蒸汽往上冒，你站在路口把昨晚的决定又过了一遍。",
            f"{detail}",
            f"你最终还是决定{action}。当时说不清对不对，只是觉得再拖下去，连站着的这点底气都要磨没了。",
            f"结果{turn}。你没有声张，回到工位上把该做的事一件件做完，像什么都没发生。",
        ]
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
    ntext, kan_shan = _split_story_and_kanshan(narrative, "路还长，慢慢走。")

    choices = [_make_choice(i, tone, s) for i, (tone, s) in enumerate(picked[:3])]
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
