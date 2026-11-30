"""拼接 Agent（主链路唯一执笔方）：消费拆分稿写故事、定收束、出选项。

职责边界（严格）：
- 只写故事：把 SourceDigest 叙述式拆分稿 + 主 Agent 信息包（主题/基调/缺口/
  因果账本/伏笔/上文）拼成完整的第二人称正文；
- 写前先做一次契合度决策：契合就润色拼接，不契合就抽部分事件自行创作补足；
- 自己决定在哪收束、放选择节点，按剧情给 2 或 3 个方向分明的选项（自定义不做）；
- 回传伏笔增量（新埋/已回收），由主 Agent 落账；
- 不检索、不改因果账本、不改 NarrativeGap、不建 StoryNode、不落盘——属主 Agent。

主链路：搜索拆分稿 + 主 Agent 信息包 -> 本 Agent（决策 -> 执笔）-> 回传主 Agent。
"""

from __future__ import annotations

from typing import Any, AsyncIterator
import inspect
import re
import time
import logging

from ..compose_agent import _de_ai, completed_stream_pages
from ..genre_prompts import (
    format_writing_style_block,
    merge_banned_words,
    paragraph_guidance_for,
    resolve_writing_style,
    select_genre,
)
from ..llm_gateway import LLMGateway
from ..models import Intent, SourceDigest
from ..text_guards import (
    clean_markdown_title,
    looks_like_planning_outline,
    normalize_narration_second_person,
    sanitize_story_prose,
)
from ._base import DynamicLLMAgent
from .schemas import ComposeDecision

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
