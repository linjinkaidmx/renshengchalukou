"""
NarratorAgent（沉浸式执笔作家 & 刘看山）：
1. 跨步主角身份硬约束：每步叙事强制注入 ProtagonistProfile，只借知乎切片的真实情节与细节，绝不借答主身份。
2. 复用 app.core.genre_prompts 的 8 套题材写作规范 + 5~6 页连载分页提示词 + 去 AI 味违禁词清洗，
   写出有场景、有对话、有现实数字与悬停钩子的 5~6 页章节，并在模块缓存中保存精确分页结果。
3. 提供第 1 步实景衔接 (compose_opening_stage_bridge) 与终局因果长篇收束 (generate_ending)，
   严格保持所有公开方法签名与 (narrative_text, kan_shan_comment) 二元组返回值不变。
"""

from __future__ import annotations

from collections import OrderedDict
import re
from typing import AsyncIterator

from app.core.compose_agent import (
    _GENRE_HEURISTIC_SCENES,
    _best_excerpt,
    _de_ai,
    _parse_model_output,
    _split_pages,
)
from app.core.genre_prompts import (
    GenrePack,
    build_system_prompt,
    get_pack,
    resolve_genre_id,
    select_genre,
    stage_guidance,
)
from app.core.models import BudgetPlan, Intent as CoreIntent
from app.engine.agents.base_agent import BaseAgent, LLMCallError, normalize_narrative_paragraphs
from app.engine.blackboard.slice_pool import SlicePoolManager
from app.engine.protocols import ProtagonistProfile, StoryIntent
from app.engine.schemas.blackboard_state import EpisodicStep, StorySnapshot
from app.engine.schemas.slice_capsule import BodySliceCapsule

_PAGES_CACHE_LIMIT = 512
_PAGES_CACHE: OrderedDict[str, list[str]] = OrderedDict()


def register_pages_for_text(narrative: str, pages: list[str]) -> None:
    """记录正文对应的精确分页结果，供 StoryWeaverBridgeService 读取而不改变二元组接口。"""
    key = (narrative or "").strip()
    clean_pages = [p.strip() for p in pages if p and p.strip()]
    if not key or not clean_pages:
        return
    if key in _PAGES_CACHE:
        _PAGES_CACHE.move_to_end(key)
    _PAGES_CACHE[key] = list(clean_pages)
    while len(_PAGES_CACHE) > _PAGES_CACHE_LIMIT:
        _PAGES_CACHE.popitem(last=False)


def resolve_pages_for_text(
    narrative: str,
    pages_range: tuple[int, int] = (5, 6),
    page_chars: tuple[int, int] = (150, 220),
) -> list[str]:
    """优先取精确分页缓存，未命中时按段落/句子均衡切分为 5~6 页。"""
    key = (narrative or "").strip()
    if not key:
        return [""]
    cached = _PAGES_CACHE.get(key)
    if cached:
        _PAGES_CACHE.move_to_end(key)
        return list(cached)
    return _split_pages(key, pages_range, page_chars)


def _adapt_detail_to_second_person(text: str) -> str:
    """将知乎第一人称真实切片素材平滑转为第二人称沉浸细节，剔除明显作者签名并保留段落分隔。"""
    cleaned = re.sub(r"大家好[！!，,]?我是[^。！？\n]+[。！？]?", "", text)
    cleaned = cleaned.replace("我们", "你们").replace("我", "你")
    return re.sub(r"[ \t\r]+", " ", cleaned).strip()


def _split_story_and_kanshan(raw: str, default_comment: str) -> tuple[str, str]:
    if "---KANSHAN---" in raw:
        left, right = raw.split("---KANSHAN---", 1)
        story = normalize_narrative_paragraphs(left)
        comment = right.strip().splitlines()[0] if right.strip() else default_comment
        return story, comment
    return normalize_narrative_paragraphs(raw), default_comment


def _resolve_genre_pack(
    *,
    genre: str = "",
    tone: str = "",
    theme: str = "",
    takeaway: str = "",
    keywords: list[str] | None = None,
) -> GenrePack:
    gid = resolve_genre_id(
        explicit=genre,
        tone=tone,
        theme=theme,
        keywords=list(keywords or []),
        takeaway=takeaway,
    )
    if gid == "realistic" and tone and not genre:
        # 若显式 tone 包含别名但不在 explicit 里，再次兜底交给 select_genre
        return select_genre(
            CoreIntent(
                theme=theme,
                tone=tone,
                takeaway=takeaway,
                keywords=list(keywords or []),
            )
        )
    return get_pack(gid)


def _stage_for_step(step_index: int, total_stages: int) -> str:
    rounds = max(3, min(30, int(total_stages or 10)))
    budget = BudgetPlan.from_duration(str(rounds))
    return budget.stage_for_depth(max(0, step_index))


def _finalize_pages(
    pages: list[str],
    comment: str,
    pack: GenrePack,
) -> tuple[str, str]:
    cleaned_pages = [
        normalize_narrative_paragraphs(_de_ai(p, pack))
        for p in pages
        if p and p.strip()
    ]
    cleaned_pages = [p for p in cleaned_pages if p]
    if not cleaned_pages:
        cleaned_pages = ["你站在灯下把手头的选项重新理了一遍，知道这一步没法再往后拖了。"]
    narrative = "\n\n".join(cleaned_pages)
    clean_comment = _de_ai(comment, pack).strip() or comment
    register_pages_for_text(narrative, cleaned_pages)
    return narrative, clean_comment


def _parse_and_register_llm(
    raw: str,
    default_comment: str,
    pack: GenrePack,
    pages_range: tuple[int, int] = (5, 6),
    page_chars: tuple[int, int] = (150, 220),
) -> tuple[str, str]:
    pages, narrative, kan, _ = _parse_model_output(
        raw,
        default_comment,
        pack=pack,
        pages_range=pages_range,
        page_chars=page_chars,
    )
    if not narrative.strip():
        narrative = normalize_narrative_paragraphs(raw)
        pages = _split_pages(narrative, pages_range, page_chars)
    register_pages_for_text(narrative, pages)
    return narrative, kan


class NarratorAgent(BaseAgent):
    role_name = "NarratorAgent"

    async def compose_opening_stage_bridge(
        self,
        protagonist: ProtagonistProfile,
        intent: StoryIntent,
        opening_text: str,
        slice_pool: SlicePoolManager,
    ) -> tuple[str, str]:
        """第 1 步写满 5~6 页题材化实景冲突戏，把主角推到第一道岔路口。"""
        top_head = slice_pool.head_slices[0] if slice_pool.head_slices else None
        pack = _resolve_genre_pack(
            tone=intent.tone,
            theme=intent.situation,
            takeaway=intent.takeaway,
            keywords=list(intent.extra_keywords),
        )
        pages_range = (5, 6)
        page_chars = (150, 220)
        default_comment = "这是第一道正经岔路口，先把面前的摊子看清，再决定往哪脚踩。"

        if self.llm.strict_required:
            self.llm.ensure_live()
            system = build_system_prompt(
                pack, "opening", pages=pages_range, page_chars=page_chars, include_choices=False
            )
            pacing = stage_guidance(pack, "intro", 0, 10)
            ref_hint = (
                f"参考知乎开局氛围：《{top_head.title}》——{top_head.raw_excerpt[:520]}"
                if top_head
                else ""
            )
            user = (
                f"固定主角：{protagonist.name}，{protagonist.gender}，{protagonist.age}，{protagonist.background}\n"
                f"核心处境：{intent.situation}｜题材风格：{pack.label}（{intent.tone or pack.tone_hint}）\n"
                f"{pacing}\n"
                f"开局前文摘要：{opening_text[-360:]}\n"
                f"{ref_hint}\n"
                f"请严格写满 {pages_range[0]}~{pages_range[1]} 页（每页 {page_chars[0]}~{page_chars[1]} 字），"
                f"以 `---PAGE---` 分页并在文末附 `---KANSHAN---` 旁白。"
            )
            for _attempt in range(2):
                raw = await self.llm.chat_text(
                    system, user, temperature=pack.temperature, max_tokens=3600
                )
                if raw and len(raw.strip()) >= 160:
                    return _parse_and_register_llm(
                        raw, default_comment, pack, pages_range=pages_range, page_chars=page_chars
                    )
            raise LLMCallError("NarratorAgent 未能从 LLM 获取第 1 步开场正文")

        cfg = _GENRE_HEURISTIC_SCENES.get(pack.genre_id, _GENRE_HEURISTIC_SCENES["realistic"])
        openers: list[str] = cfg["openers"]
        hooks: list[str] = cfg["hooks"]
        ref_line = (
            _best_excerpt(top_head.raw_excerpt or top_head.opening_scene, 175)
            if top_head and (top_head.raw_excerpt or top_head.opening_scene)
            else ""
        )
        if not ref_line and top_head and top_head.raw_excerpt:
            ref_line = _adapt_detail_to_second_person(top_head.raw_excerpt[:170])

        pages = [
            (
                f"第二天一早，{protagonist.name}把包放稳没几分钟，面前这摊围绕「{intent.situation}」的实事就真切地落到了手上。"
                f"桌上摆着昨晚理出来的记账单和两页旧便签，手机屏幕上还亮着昨夜没回复的消息。"
            ),
            openers[0],
            ref_line
            or (
                "中午找机会跟相关的人碰了一面，对方直接把时间和成本摆上了桌面：“话我先搁在这儿，这周必须给个准话，"
                "拖到下礼拜谁也没法替你兜这个底。”你嗯了一声把材料收好，指节无意识按紧了塑料文件夹。"
            ),
            cfg["middle"],
            hooks[0],
        ]
        comment = cfg.get("kanshan_step") or (
            "所有大决定真正落地前，往往都是被这么几句不起眼的日常对话推了一把。选一个你此刻最想试试的动作吧。"
        )
        return _finalize_pages(pages, comment, pack)

    async def compose_step_narrative(
        self,
        protagonist: ProtagonistProfile,
        snapshot_before: StorySnapshot,
        choice_label: str,
        slice_capsule: BodySliceCapsule | None,
        *,
        is_custom: bool = False,
    ) -> tuple[str, str]:
        """将选中切片按 8 套题材提示词织成 5~6 页连载章节 + 看山点评。"""
        pack = _resolve_genre_pack(
            genre=snapshot_before.genre,
            tone=snapshot_before.tone,
            theme=choice_label,
            takeaway=snapshot_before.takeaway,
        )
        pages_range = snapshot_before.pages_per_node or (5, 6)
        page_chars = (150, 220)
        total_rounds = max(3, int(snapshot_before.total_stages or 10))
        round_idx = snapshot_before.step_count + 1
        stage = _stage_for_step(round_idx, total_rounds)
        default_comment = "这一步迈出去，账本上和关系里的代价都开始算数了。"

        if self.llm.strict_required:
            self.llm.ensure_live()
            system = build_system_prompt(
                pack, "step", pages=pages_range, page_chars=page_chars, include_choices=False
            )
            pacing = stage_guidance(pack, stage, round_idx, total_rounds)
            if slice_capsule and slice_capsule.source_kind == "agent_knowledge":
                slice_info = (
                    f"顺着已发生剧情自主推演的延伸分叉（所属阶段：{slice_capsule.stage_type}，进程水位 {slice_capsule.phase_score}）：\n"
                    f"核心转折：{slice_capsule.turning_point}\n"
                    f"关键场景、对话与数字线索（请按「{pack.label}」规范展开成 {pages_range[0]}~{pages_range[1]} 页连载）：\n"
                    f"{slice_capsule.vivid_details}"
                )
            elif slice_capsule:
                slice_info = (
                    f"借用知乎真实亲历切片（所属阶段：{slice_capsule.stage_type}，进程水位 {slice_capsule.phase_score}）：\n"
                    f"核心转折：{slice_capsule.turning_point}\n"
                    f"原帖未删减高光细节（请保留 70% 以上的具体事件、口语对话和数字细节，只改人称和缝合主角设定，严禁缩水或抄答主ID）：\n"
                    f"{slice_capsule.vivid_details}"
                )
            else:
                slice_info = "无特定切片，顺着玩家自由输入合理延展真实日常反馈、具体数字与人物对话"

            user = (
                f"固定主角锚点（全程唯一，严禁更改）：{protagonist.name}，{protagonist.gender}，{protagonist.age}，{protagonist.background}\n"
                f"当前题材：{pack.label}（{snapshot_before.tone or pack.tone_hint}）\n"
                f"{pacing}\n"
                f"前情因果（衔接用，严禁复述已写场景）：{snapshot_before.summary_so_far[-650:]}\n"
                f"主角当前客观状态标签：{sorted(snapshot_before.active_tags)}\n"
                f"玩家刚刚做出的选择{'（自主自由输入）' if is_custom else ''}：{choice_label}\n\n"
                f"{slice_info}\n\n"
                f"请严格按 {pages_range[0]}~{pages_range[1]} 页（每页 {page_chars[0]}~{page_chars[1]} 字）、"
                f"以 `---PAGE---` 分页输出完整连载章节并在末附 `---KANSHAN---` 旁白，禁用 AI 套话。"
            )
            for _attempt in range(2):
                raw = await self.llm.chat_text(
                    system, user, temperature=pack.temperature, max_tokens=3800
                )
                if raw and len(raw.strip()) >= 200:
                    return _parse_and_register_llm(
                        raw, default_comment, pack, pages_range=pages_range, page_chars=page_chars
                    )
            raise LLMCallError("NarratorAgent 未能从 LLM 获取有效的阶段正文")

        return self._compose_heuristic_step(
            protagonist, snapshot_before, choice_label, slice_capsule, is_custom, pack
        )

    def _compose_heuristic_step(
        self,
        protagonist: ProtagonistProfile,
        snapshot_before: StorySnapshot,
        choice_label: str,
        slice_capsule: BodySliceCapsule | None,
        is_custom: bool,
        pack: GenrePack | None = None,
    ) -> tuple[str, str]:
        pack = pack or _resolve_genre_pack(
            genre=snapshot_before.genre,
            tone=snapshot_before.tone,
            theme=choice_label,
            takeaway=snapshot_before.takeaway,
        )
        cfg = _GENRE_HEURISTIC_SCENES.get(pack.genre_id, _GENRE_HEURISTIC_SCENES["realistic"])
        step_num = snapshot_before.step_count + 1
        openers: list[str] = cfg["openers"]
        hooks: list[str] = cfg["hooks"]

        p1_opener = openers[step_num % len(openers)]
        page1 = (
            f"你没有走寻常路径，而是按照自己的主意去做了——「{choice_label}」。消息传出去那天晚上，你把接下来半个月的账目和退路重新算了一遍。\n\n{p1_opener}"
            if is_custom
            else f"拍板决定「{choice_label}」之后的头几天，{protagonist.name}原以为自己总算能顺一口气，真正过起日子来才发现，没算进计划里的零碎麻烦是一茬接一茬冒出来的。\n\n{p1_opener}"
        )

        if slice_capsule:
            adapted_turn = _adapt_detail_to_second_person(slice_capsule.turning_point)
            adapted_detail = _adapt_detail_to_second_person(slice_capsule.vivid_details)
            clean_excerpt = _best_excerpt(slice_capsule.vivid_details, 180)
            page2 = (
                adapted_turn
                if len(adapted_turn) >= 50
                else (clean_excerpt or cfg["middle"])
            )
            page3 = (
                adapted_detail
                if len(adapted_detail) >= 110
                else (
                    f"{adapted_detail} 中午在路边摊端着碗吃面的时候，旁边桌两个人正压低嗓子聊着眼前的变数，"
                    f"你听了一耳朵，默默把手机备忘录往后翻了翻，重新掐指算兜里还能兜住几次试错。"
                )
            )
            if slice_capsule.emotional_polarity >= 0.15:
                page4 = (
                    f"{cfg['middle']}\n\n到了这周末晚上，手机上终于弹出了一条实在的回信——对方把条件、期限和要扛的分量列在消息里，"
                    "不算十全十美，至少比前阵子干耗着强了不少。你截了图存进相册，心里清楚还得顺着这根线再往前摸一截。"
                )
                comment = (
                    cfg.get("kanshan_step")
                    or f"第 {step_num} 步终于啃出了一点真动静。现实里的转机往往不体面也不轰动，就藏在某条不起眼的回复里。"
                )
            else:
                page4 = (
                    f"{cfg['middle']}\n\n月底碰头那天夜里，对面的人把话彻底挑明：“情况就是这么个情况，你自己看着办，下周一前给我答复。”"
                    "挂完电话屋里一下安静下来，你把桌上的水杯往里推了推，知道这事已经没法再绕过去了。"
                )
                comment = (
                    cfg.get("kanshan_step")
                    or (
                        f"走到第 {step_num} 步，顺着你前面铺下的线索，新的两难已经摆上桌面了。"
                        if slice_capsule.source_kind == "agent_knowledge"
                        else f"走到第 {step_num} 步，真金白银和时间的账单开始摊在桌上了。知乎上好多过来人当年就是在这道坎上咬牙调头的。"
                    )
                )
        else:
            page2 = (
                "头两个星期你把每天的时间卡得很紧，早上七点半出门，晚上十点才拎着便当回到住处。"
                "中间遇到过一次临时改口风的扯皮，对方当面留下一句“你自己考虑清楚再报上来”。"
            )
            page3 = (
                "月底翻开记账本，房租水电加上来回奔波的花销比原先预算多出了一千多块。"
                "屋里的人半夜端着水杯经过，顺嘴问了一句“下个月还这么干吗”，你一时间没接上话。"
            )
            page4 = cfg["middle"]
            comment = cfg.get("kanshan_step") or "哪怕脱离了现成的剧本，你依然在用最真实的行动去碰现实的边界。"

        page5 = hooks[step_num % len(hooks)]
        return _finalize_pages([page1, page2, page3, page4, page5], comment, pack)

    async def generate_ending(
        self,
        protagonist: ProtagonistProfile,
        intent: StoryIntent,
        episodic_log: list[EpisodicStep],
        termination_reason: str | None = None,
    ) -> tuple[str, str]:
        """生成 5~6 页题材化因果结局正文与刘看山结语。"""
        pack = _resolve_genre_pack(
            tone=intent.tone,
            theme=intent.situation,
            takeaway=intent.takeaway,
            keywords=list(intent.extra_keywords),
        )
        pages_range = (5, 6)
        page_chars = (150, 220)
        total_rounds = max(3, len(episodic_log) or 10)
        default_comment = "这一程陪你走到这里。往下翻，看看那些在知乎上替你提前踩过这些坑、走过这些路的人吧。"

        trail_text = "\n".join(
            f"- 第{s.step_index}步 选择「{s.chosen_label}」｜片段摘要：{s.narrative_text[:110].replace(chr(10), ' ')}"
            for s in episodic_log
        )
        if self.llm.strict_required:
            self.llm.ensure_live()
            system = build_system_prompt(
                pack, "ending", pages=pages_range, page_chars=page_chars, include_choices=False
            )
            pacing = stage_guidance(pack, "ending", total_rounds, total_rounds, is_ending=True)
            user = (
                f"固定主角：{protagonist.name}，{protagonist.gender}，{protagonist.age}，{protagonist.background}\n"
                f"开局处境：{intent.situation}｜题材：{pack.label}（基调：{intent.tone or pack.tone_hint}）\n"
                f"{pacing}\n"
                f"收束节点原因：{termination_reason or '多步因果已自然合拢'}\n"
                f"主角一路走过的全部真实选择：\n{trail_text}\n\n"
                f"请严格按 {pages_range[0]}~{pages_range[1]} 页（每页 {page_chars[0]}~{page_chars[1]} 字）、"
                f"以 `---PAGE---` 分页写出因果大结局，末附 `---KANSHAN---` 结语。"
            )
            for _attempt in range(2):
                raw = await self.llm.chat_text(
                    system, user, temperature=pack.temperature, max_tokens=4000
                )
                if raw and len(raw.strip()) >= 220:
                    return _parse_and_register_llm(
                        raw, default_comment, pack, pages_range=pages_range, page_chars=page_chars
                    )
            raise LLMCallError("NarratorAgent 未能从 LLM 获取有效的因果大结局")

        cfg = _GENRE_HEURISTIC_SCENES.get(pack.genre_id, _GENRE_HEURISTIC_SCENES["realistic"])
        choices_summary = "、".join(f"「{s.chosen_label}」" for s in episodic_log[-4:]) or "自己的直觉"
        base_ending_pages = [p.format(name=protagonist.name) for p in cfg["ending_pages"]]
        pages = list(base_ending_pages[:5])
        while len(pages) < 5:
            pages.append("日子一天天往前翻页，当年那个决定带来的改变早已静静长进了日常里。")
        pages[1] = (
            f"回头细数那年因为「{intent.situation}」起意，接连做出{choices_summary}这几个选择的过程，"
            f"{pages[1]}"
        )
        kan_shan_closing = cfg.get("kanshan_ending") or (
            f"{protagonist.name}，这一局走完了。你在这些岔路口体验过的每次动摇、算账和咬牙转弯，"
            f"都来自知乎上几位真实答主当年写下的亲历故事——往下翻，看看现实里的他们最后怎么样了。"
        )
        return _finalize_pages(pages, kan_shan_closing, pack)

    @staticmethod
    async def iter_text_chunks(text: str, chunk_size: int = 24) -> AsyncIterator[str]:
        for i in range(0, len(text), chunk_size):
            yield text[i : i + chunk_size]

