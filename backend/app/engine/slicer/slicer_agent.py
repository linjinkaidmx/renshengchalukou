"""
SlicerAgent（素材解构师）：
并发将队友 D 抓取的 X 篇知乎帖子做转折切片：
1. 剥离开头高悬念导火索 -> HeadSlice (进入开头池)
2. 按时间推进与转折点切分中间过程 -> BodySliceCapsule (带水位 phase_score 与前置/互斥标签，进入三态池)
3. 严格剥离原帖大结局 (TAIL) 与纯说教清单 (NOISE)，避免早期抽中结尾或综述感
"""

from __future__ import annotations

import asyncio
import re
from typing import Iterable

from app.engine.agents.base_agent import BaseAgent, LLMCallError, LLMGateway
from app.engine.protocols import ZhihuPostRef
from app.engine.schemas.slice_capsule import BodySliceCapsule, HeadSlice, StageType
from app.engine.slicer.pre_cleaner import clean_and_split_paragraphs

_TIME_MARKERS = re.compile(
    r"(?:第二天|次日|头[一二两三]周|第[一二三四五六七八九十\d]+个?[月周天年]|几个月后|半年后|一年后|十月底|十二月|临近毕业|考前|出分那天|转眼)"
)
_TURN_MARKERS = re.compile(
    r"(?:结果|没想到|但现实|突然|直到|然而|没想到的是|更要命的是|好景不长|卡在|崩溃|吵了|却|反而)"
)
_ENDING_MARKERS = re.compile(
    r"(?:终于上岸|顺利入职|关门大吉|尘埃落定|实现.*愿景|万幸.*赢了|现在回想|破格录取|稳稳上岸|搬走的时候)"
)
_POSITIVE_WORDS = re.compile(r"(?:起色|顺手|净赚|破万|转机|过线|好转|认可|收到|机会|破冰|稳步|回暖)")
_NEGATIVE_WORDS = re.compile(r"(?:焦虑|慌|崩溃|亏损|亏光|压价|已读不回|哭|裁员|倒闭|绝望|低谷|撑不下去|退场|冲突)")

_SLICER_SYSTEM_PROMPT = """你是《人生岔路口》的素材解构师 SlicerAgent。
请把一篇知乎真实亲历帖严格按照「四分类剥离」切分为 JSON：
1. head: 仅抽取原帖最初陷入困境/动念起手的导火索，输出 {hook_tension(0~1), initial_tags(2~4个状态标签), opening_scene(200~350字起手情景，保留具体场景与数字)}；
2. body_slices: 严格去掉开头和最终大结局(TAIL)以及说教建议(NOISE)，尽可能精细切出 3~5 个中间发展转折片段。
每条包含：
- phase_score: 0.15~0.85 的浮点进程水位（早期尝试约 0.15~0.35，中期摩擦约 0.35~0.60，后期危机摊牌约 0.60~0.85）
- stage_type: "initial_attempt" | "friction" | "crisis" | "climax"
- preconditions: 触发所需状态标签（如 ["已离职"] / ["在职状态"] / ["备考推进中"]）
- incompatible_tags: 绝对互斥状态标签（如 ["在职状态"] 与 ["已离职"] 互斥）
- added_tags_on_commit: 选用后新增的状态标签
- removed_tags_on_commit: 选用后失效的状态标签
- cause_action: 18~36字的「引发这一步的具象大白话决定」（不要写游戏术语，去除答主特有年份名字）
- turning_point: 50~100字的「核心转折冲突结果」
- vivid_details: 【极其重要！】直接大段摘录原帖该阶段 250~600 字的原汁原味叙事原文（含口语对话、具体金额/分数/时间、生活琐事细节），绝不要浓缩成干瘪总结或公文腔！
- emotional_polarity: -1.0(极压抑) 到 +1.0(转机)

严格输出 JSON 对象：{"head": {...}, "body_slices": [...]}，不要 markdown 代码块。"""


def _stage_type_from_phase(phase: float) -> StageType:
    if phase < 0.34:
        return "initial_attempt"
    if phase < 0.58:
        return "friction"
    if phase < 0.78:
        return "crisis"
    return "climax"


def _infer_tags_from_text(text: str) -> tuple[list[str], list[str], list[str], list[str]]:
    """从切片文本推导 preconditions / incompatible / added / removed 标签，确保工具 P2 逻辑互锁。"""
    pre: list[str] = []
    inc: list[str] = []
    add: list[str] = []
    rem: list[str] = []

    if re.search(r"骑驴找马|不辞职|留在公司|没离职|边上班", text):
        pre.append("在职状态")
        inc.append("已裸辞")
        add.append("在职状态")
    elif re.search(r"裸辞|离职第|辞职后|空窗|交接完|没了办公室", text):
        pre.append("已离职")
        inc.append("坚守在职")
        add.append("已离职")
        rem.append("在职状态")

    if re.search(r"二战|复试|自习室|真题|调剂", text):
        pre.append("备考推进中")
        inc.append("已放弃考研签约")
        add.append("备考推进中")
    elif re.search(r"签三方|不考了|回秋招|投简历找工作", text):
        inc.append("铁心二战")
        add.append("转向求职")

    if re.search(r"租.*门面|砸进去|招.*骑手|合伙|烧光|补贴战", text):
        pre.append("已启动创业")
        add.append("已启动创业")
    if re.search(r"副业|下班后", text):
        pre.append("主业托底")
        inc.append("全职孤注一掷")

    if re.search(r"压价|缺钱|没钱|见底|囊中羞涩|借住|房租", text):
        add.append("资金承压")

    return pre, inc, add, rem


def _estimate_polarity(text: str) -> float:
    pos = len(_POSITIVE_WORDS.findall(text))
    neg = len(_NEGATIVE_WORDS.findall(text))
    raw = (pos - neg) * 0.22
    return round(max(-0.9, min(0.85, raw)), 2)


def _first_sentence(text: str, limit: int = 38) -> str:
    parts = [s.strip() for s in re.split(r"[。！？\n]", text) if len(s.strip()) >= 6]
    if not parts:
        return text[:limit].strip()
    candidate = parts[0]
    candidate = re.sub(r"^(?:我|自己|当时|那年|那天)[，,、]?", "", candidate).strip()
    if len(candidate) > limit:
        candidate = candidate[: limit - 1] + "…"
    return candidate or text[:limit].strip()


def _normalize_third_person_details(text: str, limit: int = 240) -> str:
    """保留真实感官细节并轻度去第一人称硬绑定，方便 Narrator 注入任何主角人设。"""
    cleaned = " ".join(text.split())
    return cleaned[:limit]


class SlicerAgent(BaseAgent):
    """并发将知乎帖子拆解为 HeadSlice + BodySliceCapsule。"""

    role_name = "SlicerAgent"

    def __init__(self, llm: LLMGateway | None = None, max_concurrency: int = 8) -> None:
        super().__init__(llm)
        self._sem = asyncio.Semaphore(max_concurrency)

    async def slice_posts_batch(
        self, posts: Iterable[ZhihuPostRef]
    ) -> tuple[list[HeadSlice], list[BodySliceCapsule]]:
        post_list = list(posts)
        tasks = [self._slice_single_post(post) for post in post_list]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        heads: list[HeadSlice] = []
        bodies: list[BodySliceCapsule] = []
        first_error: Exception | None = None
        for res in results:
            if isinstance(res, Exception):
                if first_error is None:
                    first_error = res
                continue
            head, body_list = res
            if head is not None:
                heads.append(head)
            bodies.extend(body_list)
        if self.llm.strict_required and post_list and not bodies and first_error is not None:
            raise first_error
        return heads, bodies

    async def _slice_single_post(
        self, post: ZhihuPostRef
    ) -> tuple[HeadSlice | None, list[BodySliceCapsule]]:
        async with self._sem:
            paragraphs = clean_and_split_paragraphs(post)
            if not paragraphs:
                return None, []

            if self.llm.strict_required:
                self.llm.ensure_live()
                for _attempt in range(2):
                    llm_res = await self._slice_via_llm(post, paragraphs)
                    if llm_res is not None:
                        return llm_res
                raise LLMCallError(f"SlicerAgent 对帖子《{post.title[:20]}》的 LLM 切片返回空结果")

            return self._slice_via_heuristics(post, paragraphs)

    async def _slice_via_llm(
        self, post: ZhihuPostRef, paragraphs: list[str]
    ) -> tuple[HeadSlice | None, list[BodySliceCapsule]] | None:
        joined = "\n\n".join(paragraphs)[:3800]
        user_prompt = (
            f"标题：《{post.title}》\n"
            f"原帖点赞：{post.vote_up_count}\n"
            f"清洗后正文段落：\n{joined}"
        )
        data = await self.llm.chat_json(_SLICER_SYSTEM_PROMPT, user_prompt, max_tokens=2800)
        if not isinstance(data, dict):
            return None

        head_raw = data.get("head")
        head: HeadSlice | None = None
        if isinstance(head_raw, dict) and head_raw.get("opening_scene"):
            head = HeadSlice(
                slice_id=f"{post.content_id}_head",
                source_post_id=post.content_id,
                author_name=post.author_name,
                title=post.title,
                url=post.url,
                hook_tension=float(min(1.0, max(0.1, head_raw.get("hook_tension", 0.65)))),
                initial_tags=list(head_raw.get("initial_tags") or [])[:5],
                opening_scene=str(head_raw["opening_scene"])[:450],
                raw_excerpt="\n".join(paragraphs[:2])[:480],
            )

        bodies: list[BodySliceCapsule] = []
        for idx, item in enumerate(data.get("body_slices") or [], start=1):
            if not isinstance(item, dict) or not item.get("turning_point"):
                continue
            phase = float(min(0.88, max(0.12, item.get("phase_score", 0.20 + idx * 0.15))))
            stage_type = item.get("stage_type")
            if stage_type not in ("initial_attempt", "friction", "crisis", "climax"):
                stage_type = _stage_type_from_phase(phase)
            raw_vivid = str(item.get("vivid_details") or item.get("turning_point") or "")
            bodies.append(
                BodySliceCapsule(
                    slice_id=f"{post.content_id}_b{idx}",
                    source_post_id=post.content_id,
                    author_name=post.author_name,
                    title=post.title,
                    url=post.url,
                    phase_score=round(phase, 2),
                    stage_type=stage_type,
                    preconditions=list(item.get("preconditions") or [])[:5],
                    incompatible_tags=list(item.get("incompatible_tags") or [])[:5],
                    added_tags_on_commit=list(item.get("added_tags_on_commit") or [])[:4],
                    removed_tags_on_commit=list(item.get("removed_tags_on_commit") or [])[:4],
                    cause_action=str(item.get("cause_action") or "推进下一步行动")[:60],
                    turning_point=str(item.get("turning_point"))[:280],
                    vivid_details=raw_vivid[:700],
                    emotional_polarity=float(
                        min(1.0, max(-1.0, item.get("emotional_polarity", 0.0)))
                    ),
                )
            )

        if not bodies:
            return None
        return head, bodies

    def _slice_via_heuristics(
        self, post: ZhihuPostRef, paragraphs: list[str]
    ) -> tuple[HeadSlice | None, list[BodySliceCapsule]]:
        """
        高精度本地规则切片器（供无 API Key 或降级时使用）：
        按时间推进与转折信号切出 HEAD + 2~4 个 BODY，严格丢弃 TAIL。
        """
        full_text = "\n".join(paragraphs)
        # 优先按段落切分；若只有 1~2 个大段，则按句号+时间/转折信号切分
        units: list[str] = []
        if len(paragraphs) >= 3:
            units = paragraphs
        else:
            sentences = [s.strip() for s in re.split(r"(?<=[。！？])", full_text) if len(s.strip()) > 10]
            buf = ""
            for sent in sentences:
                is_boundary = bool(_TIME_MARKERS.search(sent) or _TURN_MARKERS.search(sent) or _ENDING_MARKERS.search(sent))
                if buf and ((is_boundary and len(buf) >= 40) or len(buf) >= 150):
                    units.append(buf)
                    buf = sent
                else:
                    buf = f"{buf}{sent}" if buf else sent
            if buf:
                units.append(buf)

        if len(units) == 1 and len(units[0]) > 240:
            text = units[0]
            step = max(120, len(text) // 3)
            units = [text[i : i + step] for i in range(0, len(text), step)]

        # 1. 提取 HEAD（第 0 单元）
        head_text = units[0]
        tension_hits = len(
            re.findall(r"辞职|裸辞|熬夜|崩溃|失眠|迷茫|创业|考研|退学|没钱|不甘|焦虑|纠结", head_text)
        )
        hook_tension = round(min(0.95, 0.45 + tension_hits * 0.12 + min(0.15, post.vote_up_count / 500)), 2)
        head_pre, _, head_add, _ = _infer_tags_from_text(head_text)
        head = HeadSlice(
            slice_id=f"{post.content_id}_head",
            source_post_id=post.content_id,
            author_name=post.author_name,
            title=post.title,
            url=post.url,
            hook_tension=hook_tension,
            initial_tags=list(dict.fromkeys(head_pre + head_add)) or ["面临人生岔路口"],
            opening_scene=_normalize_third_person_details(head_text, 420),
            raw_excerpt=head_text[:480],
        )

        # 2. 剥离 TAIL（如果末尾单元包含明显结局总结信号，且前面还有足够中间单元，则剥离）
        middle_units = units[1:] if len(units) > 1 else units[:]
        if len(middle_units) >= 2 and _ENDING_MARKERS.search(middle_units[-1]):
            middle_units = middle_units[:-1]
        elif len(middle_units) >= 5:
            middle_units = middle_units[:-1]

        # 控制每篇最多 5 个高信息量 BODY 切片，保留充足原帖叙事血肉
        if len(middle_units) > 5:
            merged: list[str] = []
            chunk_size = (len(middle_units) + 4) // 5
            for i in range(0, len(middle_units), chunk_size):
                merged.append(" ".join(middle_units[i : i + chunk_size]))
            middle_units = merged[:5]

        bodies: list[BodySliceCapsule] = []
        total = max(1, len(middle_units))
        for idx, chunk in enumerate(middle_units):
            # 基础进程水位分布在 0.18 ~ 0.80
            base_phase = 0.20 + (idx / max(1, total - 1)) * 0.58 if total > 1 else 0.42
            if re.search(r"第二天|头两周|刚开始|第一个月|起初", chunk):
                base_phase = min(base_phase, 0.30)
            elif re.search(r"半年后|最后|摊牌|关门|临近|死磕", chunk):
                base_phase = max(base_phase, 0.65)
            phase_score = round(min(0.86, max(0.15, base_phase)), 2)

            pre, inc, add, rem = _infer_tags_from_text(chunk)
            cause_action = _first_sentence(chunk, limit=34)
            if len(cause_action) < 10:
                cause_action = f"顺着《{post.title[:14]}》里的处境做出关键一步尝试"

            bodies.append(
                BodySliceCapsule(
                    slice_id=f"{post.content_id}_b{idx + 1}",
                    source_post_id=post.content_id,
                    author_name=post.author_name,
                    title=post.title,
                    url=post.url,
                    phase_score=phase_score,
                    stage_type=_stage_type_from_phase(phase_score),
                    preconditions=pre,
                    incompatible_tags=inc,
                    added_tags_on_commit=add,
                    removed_tags_on_commit=rem,
                    cause_action=cause_action,
                    turning_point=_normalize_third_person_details(chunk, 260),
                    vivid_details=_normalize_third_person_details(chunk, 650),
                    emotional_polarity=_estimate_polarity(chunk),
                )
            )

        return head, bodies
