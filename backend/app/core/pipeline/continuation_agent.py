"""续写与分支选项生成子 Agent（ContinuationWriterAgent）：

串联以下关键能力：
1. 根据当前 BranchPoint（之前发生了什么 / 背景是什么 / 什么情况下要做出这个选择）+ 原型 + 题材轴生成 3 个选项；
2. 每次输出选项前强制通过 StoryValidatorAgent（时间线与上下文逻辑校验闭环），冲突即重写/替换；
3. 根据读者选择续写 8~10 页正文直至下一个分支点（严格守住主人公原型不 OOC + 适配玩家偏离主干后的新因果）；
4. 走完全部分支点后生成 8~10 页因果收束大结局。
"""

from __future__ import annotations

import re
import time
import logging
from typing import Any
from uuid import uuid4

from app.core.compose_agent import (
    _GENRE_ACTION_POOLS,
    _GENRE_HEURISTIC_SCENES,
    _best_excerpt,
    _de_ai,
    completed_stream_pages,
    _parse_model_output,
    _split_pages,
    _to_second_person,
)
from app.core.genre_prompts import GenrePack, build_system_prompt, select_genre, stage_guidance
from app.core.models import Choice, Intent, SourceDigest, TensionType
from app.core.pipeline._base import DynamicLLMAgent
from app.core.pipeline.schemas import (
    BranchPoint,
    CandidateChoiceSpec,
    ContinuityContext,
    ProtagonistPrototype,
    RawPostItem,
    ValidationReport,
)
from app.core.pipeline.story_validator_agent import StoryValidatorAgent
from app.core.llm_gateway import LLMCallError, LLMGateway, normalize_narrative_paragraphs

_DYNAMIC_NEXT_BP_TRIGGERS: dict[str, list[tuple[str, str]]] = {
    "realistic": [
        ("核查过现实账单并迈出上一步后，对方突然发来一个附带苛刻期限的新条件", "时间期限和金钱缺口同时摆在面前，必须立刻给出态度"),
        ("原本指望的那条退路临时生变，一位熟人又意外抛出了另一个截然不同的方案", "两边的机会窗口明天上午就会关闭，你得当场二选一或另寻出路"),
    ],
    "romance": [
        ("那句试探落地之后，对方的态度比预想的更近半步，却又突然提起了一个现实顾虑", "聊天框亮着，对方在等你的明确回应，往前一步或退后一步在此刻分明"),
        ("一次意外的小插曲让两个人的距离突然拉近，但旧误会也在同时露出了角", "夜色已深，对方站在路灯下停住脚步看着你，现在是开口还是藏好心事的时刻"),
    ],
    "healing": [
        ("那件不起眼的小事过后，压在彼此中间多年的隔阂终于松了一点缝", "饭桌安静下来，对方低头盛汤没看你，这是很难得的开口时机"),
        ("收拾旧物时翻出了一件当年留下的小物件，电话刚好在这时响了起来", "留下多陪两天还是照原计划启程，取决于你此刻愿不愿意松口"),
    ],
    "angst": [
        ("上一步选择的代价比预想来得更快，眼下两边的诉求同时逼到了你手里", "手机屏幕接连震动，无论怎么选都要亏欠其中一方，时间只剩最后半小时"),
        ("对方没有催你，反而平静地说「你今天怎么选我都认」", "越是体谅越让你肩上的石头沉得挪不动，必须给出一个无法两全的回答"),
    ],
    "uplift": [
        ("你的上一步反击打乱了对方的阵脚，但对方转头就联系了另一拨人企图反扑", "对面敲着桌面等你妥协签字，你手里还攥着留好的另一份硬证据"),
        ("关键拍板人约你十分钟后单独碰头，另一边老对手又临时递来了妥协条件", "正面亮牌彻底掀桌，还是借力置换更大利益，就在这一步之间"),
    ],
    "suspense": [
        ("顺着刚才的行动追下去，你又拿到了一条跟此前证词对不上的关键时间线索", "走廊尽头的旧门锁扣动过，而刚提供线索的人突然失联，必须决定先查哪一头"),
        ("所有时间线差一点就能拼拢，唯独最关键的知情人正在收拾行李准备离开", "直接上去当面对质，还是暗中跟踪备份证据，时间已经不多"),
    ],
    "horror": [
        ("刚才那步之后屋里表面安静下来，但墙角传出的异响比刚才更近了一步", "楼道声控灯灭了，手机震出一声无署名提醒，你得决定下一个保命动作"),
        ("旧门框和老住户嘴里的只言片语隐约串成了一条规律，可天黑得比平时更快", "留在亮处死守规矩，还是趁夜色彻底沉下来前去查明源头，必须立刻拍板"),
    ],
    "fantasy": [
        ("规则响应了你的上一步选择，但代价清单上的数字比你预估的多跳了一格", "面前出现了用最后一次额度改写眼下困境的机会，代价却落到重要关系上"),
        ("另一位察觉异常的陌生人拦住了你，递来一张与你手里规律矛盾的记录单", "继续按原规则试探边界，还是绕开能力用普通办法破局，全看此刻判断"),
    ],
}

# 全局结构使命（主 Agent 按 BudgetPlan.structure_role_for_depth 派发，反转硬性 ≤2 次）
_STRUCTURE_PROMPTS: dict[str, str] = {
    "hook": (
        "\n【本章结构使命·开局强钩子】第一句直接落在事件、异常或反常对话上，"
        "严禁任何背景铺垫式开场（「那是个普通的下午」「认识三年了」式开头一律禁止）；"
        "前 100 字内必须出现至少一个让读者想往下看的钩子：反常细节、一句没说完的话、"
        "不该出现的东西、或与当前局面冲突的举动。\n"
    ),
    "build": (
        "\n【本章结构使命·蓄力】正常推进剧情：埋新伏笔或加深已有线索，"
        "让表象往读者预期的方向再压实一层，不要在本章强行翻案。\n"
    ),
    "twist": (
        "\n【本章结构使命·反转（全篇唯一一次中段反转）】本章必须完成一次反转："
        "必须回收【未回收伏笔】中的一根来支撑反转，禁止凭空翻案；"
        "翻的是『解读』不是『事实』——已确证事实不能推翻，但要给出让前文旧细节全部产生新含义的真相。"
        "写法：先让读者以为的方向再坐实一层，然后翻，翻完后旧细节要能重新读通。\n"
    ),
    "double_twist": (
        "\n【本章结构使命·结局二次反转】大结局章：先按读者预期的方向收出第一层真相，"
        "再翻出第二层更深的真相（同样必须能在前文伏笔中找到依据，已确证事实只能重新解读、不能推翻），"
        "最后落地到情感收束，不悬置。\n"
    ),
    "settle": (
        "\n【本章结构使命·收束】回收所有未回收伏笔，把当年抉择的因果写清楚，"
        "落地到情感结局；不再引入新反转、不开新线。\n"
    ),
}


def structure_prompt_block(role: str) -> str:
    return _STRUCTURE_PROMPTS.get(role, _STRUCTURE_PROMPTS["build"])


class ContinuationWriterAgent(DynamicLLMAgent):
    """分支选项生成 + 续写至下一分支点 + 逻辑校验集成 Agent。"""

    role_name = "ContinuationWriterAgent"

    def __init__(
        self,
        llm: LLMGateway | None = None,
        validator: StoryValidatorAgent | None = None,
    ) -> None:
        super().__init__(llm)
        self.validator = validator or StoryValidatorAgent(llm)

    @staticmethod
    def _build_heuristic_choices(
        *,
        branch_point: BranchPoint,
        intent: Intent,
        pack: GenrePack,
        step_index: int,
    ) -> list[CandidateChoiceSpec]:
        genre_pool = _GENRE_ACTION_POOLS.get(pack.genre_id, _GENRE_ACTION_POOLS["realistic"])
        tensions: tuple[TensionType, ...] = ("bold", "steady", "twist")
        specs: list[CandidateChoiceSpec] = []
        for idx, tension in enumerate(tensions):
            pool = genre_pool.get(tension) or _GENRE_ACTION_POOLS["realistic"][tension]
            label = pool[(step_index + idx) % len(pool)]
            axis = pack.choice_axes[idx] if idx < len(pack.choice_axes) else None
            hint = axis.desc if axis else "顺着该方向推进剧情"
            specs.append(
                CandidateChoiceSpec(
                    choice_id=f"c{idx + 1}",
                    label=label,
                    hint=hint[:28],
                    tension=tension,
                )
            )
        return specs

    async def _generate_raw_choices_via_llm(
        self,
        *,
        branch_point: BranchPoint,
        prototype: ProtagonistPrototype,
        intent: Intent,
        pack: GenrePack,
        context: ContinuityContext,
        conflict_feedback: str = "",
    ) -> list[CandidateChoiceSpec]:
        axes_desc = "\n".join(
            f"- {ax.tension} ({ax.name}): {ax.desc}" for ax in pack.choice_axes
        )
        history_summary = "\n".join(
            f"- 第{ev.step_index}步选了「{ev.chosen_action}」" for ev in context.past_events[-6:]
        ) or "（刚到达第 1 个分支点）"
        fb_block = f"\n【严重警告：上轮选项触发了时间线/逻辑冲突，请务必规避】：\n{conflict_feedback}\n" if conflict_feedback else ""
        user_prompt = (
            f"主题：{intent.theme}｜题材：{pack.label}\n"
            f"主角原型：{prototype.name}（{prototype.gender}，{prototype.age}，{prototype.identity}），性格：{'、'.join(prototype.personality_traits)}\n"
            f"OOC 红线：{prototype.ooc_redlines}\n"
            f"已经发生的故事轨迹：\n{history_summary}\n"
            f"刚发生的关键正文末尾：\n{context.current_narrative[-480:]}\n\n"
            f"=== 当前分支点三要素 ===\n"
            f"- 之前发生了什么：{branch_point.what_happened_before}\n"
            f"- 背景是什么：{branch_point.background}\n"
            f"- 什么情况下做出选择：{branch_point.decision_trigger}\n"
            f"{fb_block}\n"
            f"请生成 2 到 3 个紧贴此刻处境、互不雷同且完全符合前文时间线逻辑的选择："
            f"此刻若只有一个明显分岔就给 2 个，有多个方向就给 3 个，由你按剧情决定。可选张力轴：\n{axes_desc}\n"
            "要求：每条 label 12~28 字，以具体动作动词开头，绝不剧透结局，绝不重复前文已经发生过的动作，绝不违背主角性格。\n"
            '严格输出 JSON：{"choices":[{"choice_id":"c1","tension":"bold","label":"...","hint":"8~18字后果暗示"},{"choice_id":"c2","tension":"steady","label":"...","hint":"..."}]}（需要第 3 个时再加 c3）'
        )
        data = await self.llm.chat_json(
            "你是《人生岔路口》的分支抉择设计师，生成的选项必须严谨衔接前文时间线且贴合主角人设。",
            user_prompt,
            temperature=0.55,
            max_tokens=700,
        )
        if not isinstance(data, dict) or not isinstance(data.get("choices"), list):
            return []
        specs: list[CandidateChoiceSpec] = []
        tensions: tuple[TensionType, ...] = ("bold", "steady", "twist")
        for idx, item in enumerate(data["choices"][:3]):
            if not isinstance(item, dict) or not str(item.get("label") or "").strip():
                continue
            raw_t = str(item.get("tension") or tensions[idx])
            t: TensionType = raw_t if raw_t in ("bold", "steady", "twist") else tensions[idx]  # type: ignore[assignment]
            specs.append(
                CandidateChoiceSpec(
                    choice_id=f"c{len(specs) + 1}",
                    label=str(item["label"]).strip()[:34],
                    hint=str(item.get("hint") or "").strip()[:24],
                    tension=t,
                )
            )
        return specs

    async def generate_validated_choices(
        self,
        *,
        branch_point: BranchPoint,
        prototype: ProtagonistPrototype,
        intent: Intent,
        context: ContinuityContext,
        step_index: int,
    ) -> tuple[list[Choice], ValidationReport]:
        """生成 3 个选项并强制经过 StoryValidatorAgent 时间线与上下文逻辑校验闭环。"""
        pack = select_genre(intent)
        if self.llm.strict_required:
            self.llm.ensure_live()
            specs = await self._generate_raw_choices_via_llm(
                branch_point=branch_point,
                prototype=prototype,
                intent=intent,
                pack=pack,
                context=context,
            )
            if len(specs) < 2:
                raise LLMCallError("ContinuationWriterAgent 未能从 LLM 生成足够 2 个分支选项")
        else:
            specs = self._build_heuristic_choices(
                branch_point=branch_point,
                intent=intent,
                pack=pack,
                step_index=step_index,
            )

        async def _rewrite_on_conflict(
            report: ValidationReport, current_specs: list[CandidateChoiceSpec]
        ) -> list[CandidateChoiceSpec]:
            if not self.llm.strict_required:
                return current_specs
            fb = "\n".join(
                f"- 选项「{i.choice_label}」冲突({i.conflict_type})：证据={i.evidence_from_story} | 原因={i.reason}"
                for i in report.issues
                if i.severity == "critical"
            )
            regenerated = await self._generate_raw_choices_via_llm(
                branch_point=branch_point,
                prototype=prototype,
                intent=intent,
                pack=pack,
                context=context,
                conflict_feedback=fb,
            )
            if len(regenerated) == len(current_specs):
                bad_ids = {i.choice_id for i in report.issues if i.severity == "critical"}
                merged: list[CandidateChoiceSpec] = []
                for idx, old in enumerate(current_specs):
                    merged.append(regenerated[idx] if old.choice_id in bad_ids else old)
                return merged
            return current_specs

        clean_specs, val_report = await self.validator.audit_and_repair_choices(
            context,
            specs,
            rewrite_callback=_rewrite_on_conflict if self.llm.strict_required else None,
            max_rounds=2,
        )
        choices = [
            Choice(
                choice_id=s.choice_id,
                label=s.label,
                hint=s.hint,
                tension=s.tension,
                search_hint=f"{s.label} 真实经历",
                source_id=prototype.source_post_id,
            )
            for s in clean_specs
        ]
        return choices, val_report

    async def _stream_chapter(
        self, system: str, prompt: str, pack: GenrePack,
        pages_range: tuple[int, int], page_chars: tuple[int, int],
        max_tokens: int, draft: dict[str, Any] | None,
    ) -> tuple[list[str], str]:
        work = draft if draft is not None else {}
        if work.get("body_complete"):
            pages = list(work["pages"])
            return pages, "\n\n".join(pages)
        prefix = list(work.get("pages") or [])
        plan = str(work.get("plan") or "")
        system += "\n允许使用 <<<PLAN>>> 与 <<<BODY>>> 私有规划标记；正文仍按原有完整分页、篇幅及逻辑要求生成。若是结局，计划因果收束而不是新选项。"
        if prefix:
            prompt += (
                "\n【已完成、不可改写的正文】\n" + "\n---PAGE---\n".join(prefix)
                + "\n【已定计划】" + plan
                + f"\n从最后一页之后继续，只写余下约 {max(1, pages_range[0]-len(prefix))}"
                  f"~{max(1, pages_range[1]-len(prefix))} 页，绝对不要重复已完成正文，沿用原计划。"
            )
        else:
            prompt += (
                "\n先用 <<<PLAN>>> 开始输出简洁的私有章节计划：事件因果、关键线索/伏笔、"
                "最终悬停点及三条可行抉择；再输出 <<<BODY>>>，随后只写面向玩家的正文，"
                "各完整页以 ---PAGE--- 分隔。计划不要出现在正文。"
            )
        work["stage"] = "writing"
        started = time.perf_counter()
        stream = getattr(self.llm, "stream_text", None)
        raw = ""
        first_token = False
        if stream is None:
            # Compatibility for injected legacy/mock gateways, not a live-path fallback.
            raw = await self.llm.chat_text(
                system, prompt, temperature=pack.temperature, max_tokens=max_tokens,
                disable_thinking=True,
            ) or ""
        else:
            async for chunk in stream(
                system, prompt, temperature=pack.temperature, max_tokens=max_tokens,
                disable_thinking=True, require_complete=True,
            ):
                if not chunk:
                    continue
                if not first_token:
                    first_token = True
                    work["ttft_ms"] = (time.perf_counter() - started) * 1000
                raw += chunk
                if "<<<PLAN>>>" in raw and "<<<BODY>>>" in raw:
                    work["plan"] = raw.split("<<<PLAN>>>", 1)[1].split("<<<BODY>>>", 1)[0].strip()
                new_pages = completed_stream_pages(
                    raw, pack, max(1, pages_range[1] - len(prefix))
                )
                if new_pages:
                    work["pages"] = [*prefix, *new_pages]
                    work.setdefault("first_page_ms", (time.perf_counter() - started) * 1000)
        if not raw or len(raw.strip()) < (30 if prefix else 160):
            raise LLMCallError("ContinuationWriterAgent 未获取有效完整正文")
        body = raw.split("<<<BODY>>>", 1)[-1] if "<<<BODY>>>" in raw else raw
        if "<<<PLAN>>>" in body:
            raise LLMCallError("章节规划未完成，未获得有效正文")
        explicit = "---PAGE---" in body
        if explicit:
            pages = completed_stream_pages(
                body, pack, max(1, pages_range[1] - len(prefix)), final=True,
            )
        else:
            pages, _, _ = _parse_model_output(
                body, pack=pack,
                pages_range=(max(1, pages_range[0]-len(prefix)), max(1, pages_range[1]-len(prefix))),
                page_chars=page_chars,
            )
        pages = [*prefix, *pages]
        if not pages:
            raise LLMCallError("续写正文为空")
        work["pages"] = pages
        work["body_complete"] = True
        work["writing_ms"] = (time.perf_counter() - started) * 1000
        work["stage"] = "validating_choices"
        logging.getLogger(__name__).info(
            "narrative_stream ttft_ms=%s first_page_ms=%s writing_ms=%.1f pages=%s",
            work.get("ttft_ms"), work.get("first_page_ms"), work["writing_ms"], len(pages),
        )
        return pages, "\n\n".join(pages)

    async def continue_to_next_branch(
        self,
        *,
        chosen_label: str,
        current_branch_point: BranchPoint | None,
        next_planned_bp: BranchPoint | None,
        prototype: ProtagonistPrototype,
        intent: Intent,
        context_before: ContinuityContext,
        step_index: int,
        total_rounds: int,
        pages_per_node: tuple[int, int] = (5, 6),
        page_chars: tuple[int, int] = (150, 220),
        branch_material: RawPostItem | None = None,
        extra_materials: list[RawPostItem] | None = None,
        source_digest: SourceDigest | None = None,
        is_custom_choice: bool = False,
        continuity_guard_note: str = "",
        gap: Any | None = None,
        foreshadow_slice: dict[str, list[str]] | None = None,
        structure_role: str = "build",
        draft: dict[str, Any] | None = None,
    ) -> tuple[list[str], str, BranchPoint, list[Choice], ValidationReport]:
        """根据玩家选择续写 8~10 页正文直至下一分支点，并产出经过逻辑校验的新 3 个选项。"""
        pack = select_genre(intent)
        lo, hi = pages_per_node

        if self.llm.strict_required:
            self.llm.ensure_live()
            system = build_system_prompt(
                pack,
                "step",
                pages=pages_per_node,
                page_chars=page_chars,
                include_choices=False,
            )
            pacing = stage_guidance(pack, self._stage_kind(step_index, total_rounds), step_index, total_rounds)
            plan_hint = (
                f"原主干后续参考节点（若与玩家新选择无冲突可顺势融入，若已冲突则以玩家选择为准自然转向）：\n"
                f"{next_planned_bp.segment_text[:450]}"
                if next_planned_bp
                else "当前已进入玩家自主推动的新支线，请严格顺着玩家刚做的选择继续写。"
            )
            if source_digest is not None:
                # 拼接 Agent 消费搜索 Agent 的拆分稿：只喂大纲/人物/因果/可改写点与少量原文锚点，不喂整篇原文。
                anchor_text = "；".join(
                    f"第{a.paragraph_index}段：{a.quote[:80]}"
                    for a in source_digest.quote_anchors[:4] if a.quote
                )
                title = branch_material.title if branch_material is not None else "真实经历"
                material_block = (
                    f"\n【本分支真实原帖的拆分稿（据此融入主角原型「{prototype.name}」续写，不要照抄原文）】：\n"
                    f"来源：《{title}》\n"
                    f"【梗概】{source_digest.summary}\n"
                    f"【段落大纲】{source_digest.outline}\n"
                    f"【人物】{source_digest.characters}\n"
                    f"【时间线与因果】{source_digest.timeline}\n"
                    f"【可改写素材点】{source_digest.rewrite_points}\n"
                    + (f"【可引用原文细节】{anchor_text}\n" if anchor_text else "")
                )
            elif branch_material is not None:
                material_block = (
                    f"\n【动态补充检索到的真实知乎原帖素材（请将核心细节以第二人称与主角原型「{prototype.name}」自然融合，不要照抄第一人称「我」）】：\n"
                    f"标题：《{branch_material.title}》（作者：{branch_material.author_name or '匿名'}）\n"
                    f"正文参考：{branch_material.content_text[:1100]}\n"
                )
            else:
                material_block = "\n【动态检索结果】：未找到高匹配新原帖，请直接以续写 Agent 结合原型与因果账本推演下段剧情。\n"
            # 为什么要拼补充素材：每章原来只喂 1 篇原帖，真实细节太稀；第二篇经过
            # 与主帖同样的适配判定才放进来，因此不会把跑题内容硬塞给写手。
            if extra_materials:
                extra_lines = "\n".join(
                    f"《{(p.title or '真实经历').strip()[:30]}》："
                    f"{(p.content_text or '')[:420].replace(chr(13), ' ').replace(chr(10), ' ')}"
                    for p in extra_materials[:2]
                    if (p.content_text or "").strip()
                )
                if extra_lines:
                    material_block += (
                        "\n【同主题补充原帖（同样只取细节，不要照抄原文）】：\n" + extra_lines + "\n"
                    )
            guard_block = (
                f"\n【时间线与防吃书红线提醒】：{continuity_guard_note}\n"
                if continuity_guard_note
                else ""
            )
            history_lines = "\n".join(
                f"- 第{e.step_index}步「{e.chosen_action}」：{e.narrative_excerpt[:100]}"
                for e in context_before.past_events[-5:]
            ) or "开局刚做第一个选择"
            facts_line = "；".join(context_before.established_facts[-12:]) or "暂无"
            # 衔接禁令（吸收旧链路）：只给停在哪，严禁复述场景天气道具动作，不许"你想起"倒叙
            continuity_ban = (
                "\n【衔接铁律】上一段只给『停在哪』：换新时间点、新事、新对话往前推；"
                "严禁把已写过的场景/天气/道具/动作重描一遍，严禁用『你想起』把镜头倒回往事。"
                "伏笔要有因果铺垫，后期回收必须呼应前期埋下的东西。\n"
            )
            gap_block = (
                f"\n【本分支缺口（主 Agent 读故事后判定，供检索与续写参考）】{gap.missing}\n"
                if gap is not None and getattr(gap, "missing", "")
                else ""
            )
            fs = foreshadow_slice or {}
            fs_open = "；".join((fs.get("open") or [])[:6])
            fs_block = (
                f"\n【未回收伏笔（本章择机呼应/回收）】{fs_open}\n"
                if fs_open else ""
            )
            structure_block = structure_prompt_block(structure_role)
            user_prompt = (
                f"固定主角原型（全程严禁 OOC）：{prototype.name}，{prototype.gender}，{prototype.age}，{prototype.identity}\n"
                f"性格特征：{'、'.join(prototype.personality_traits)}｜决策风格：{prototype.decision_style}\n"
                f"OOC 红线：{prototype.ooc_redlines}\n"
                f"{pacing}\n"
                f"已发生时间线：\n{history_lines}\n"
                f"已确证事实：{facts_line}\n"
                f"{fs_block}"
                f"{gap_block}"
                f"{structure_block}"
                f"上一段停在：{context_before.current_narrative[-360:]}\n"
                f"{continuity_ban}"
                f"【玩家刚刚{'自由输入自定义' if is_custom_choice else '真实做出的'}选择】：{chosen_label}\n"
                f"{guard_block}"
                f"{material_block}"
                f"{plan_hint}\n\n"
                f"写 {lo}~{hi} 页，每页严格控制在 {page_chars[1]} 字以内（硬性上限，超过即违规；目标 {page_chars[0]}~{page_chars[1]} 字，一到两个自然段，宁可多分一页），"
                "先写出玩家选择后的直接行动与真实代价，再推向下一个必须拍板的岔路口并悬停，禁止提前替主角做下一步决定。"
                "以 `---PAGE---` 分页。"
            )
            pages, narrative = await self._stream_chapter(
                system, user_prompt, pack, pages_per_node, page_chars,
                16384,  # 正文顶拉满模型级上限：反转章任务重，防止写满旧顶(4K)被截断拒收
                draft,
            )
        else:
            pages, narrative = self._heuristic_continue_pages(
                chosen_label=chosen_label,
                next_planned_bp=next_planned_bp,
                prototype=prototype,
                intent=intent,
                pack=pack,
                step_index=step_index,
                pages_per_node=pages_per_node,
                page_chars=page_chars,
                branch_material=branch_material,
                continuity_guard_note=continuity_guard_note,
            )

        if draft is not None:
            draft["pages"] = pages
            draft["body_complete"] = True
            draft["stage"] = "validating_choices"
        choices_started = time.perf_counter()
        # 生成下一分支点的结构化三要素（若无预设或玩家选了偏离主干的路线则动态演化）
        next_bp = await self._build_next_branch_point(
            chosen_label=chosen_label,
            just_written_narrative=narrative,
            next_planned_bp=next_planned_bp,
            prototype=prototype,
            intent=intent,
            pack=pack,
            step_index=step_index,
        )

        # 更新上下文后立即生成并强制校验即将给出的 3 个选项
        updated_context = context_before.model_copy(
            update={
                "step_index": step_index + 1,
                "past_choices": [*context_before.past_choices, chosen_label],
                "current_narrative": narrative,
            }
        )
        choices, val_report = await self.generate_validated_choices(
            branch_point=next_bp,
            prototype=prototype,
            intent=intent,
            context=updated_context,
            step_index=step_index + 1,
        )
        if draft is not None:
            draft["choices_ms"] = (time.perf_counter() - choices_started) * 1000
            draft["stage"] = "ledger"
        return pages, narrative, next_bp, choices, val_report

    async def write_final_ending(
        self,
        *,
        chosen_label: str,
        prototype: ProtagonistPrototype,
        intent: Intent,
        context_before: ContinuityContext,
        pages_per_node: tuple[int, int] = (5, 6),
        page_chars: tuple[int, int] = (150, 220),
        foreshadow_slice: dict[str, list[str]] | None = None,
        structure_role: str = "settle",
        draft: dict[str, Any] | None = None,
    ) -> tuple[list[str], str]:
        """走完全部分支点后，写出因果收束大结局。"""
        pack = select_genre(intent)
        if self.llm.strict_required:
            self.llm.ensure_live()
            system = build_system_prompt(
                pack,
                "ending",
                pages=pages_per_node,
                page_chars=page_chars,
                include_choices=False,
            )
            trail = "\n".join(
                f"- 第{e.step_index}步 选择「{e.chosen_action}」：{e.narrative_excerpt[:100]}"
                for e in context_before.past_events
            )
            fs = foreshadow_slice or {}
            fs_open = "；".join((fs.get("open") or [])[:8])
            fs_block = (
                f"\n【必须回收的伏笔（结局前逐一交代，不许留悬案）】{fs_open}\n"
                if fs_open else ""
            )
            facts_line = "；".join(context_before.established_facts[-12:]) or "暂无"
            user_prompt = (
                f"固定主角：{prototype.name}，{prototype.gender}，{prototype.age}，{prototype.identity}\n"
                f"主题：{intent.theme}｜题材：{pack.label}\n"
                f"一路走过的全部真实选择：\n{trail}\n"
                f"已确证事实（结局只能重新解读，不能推翻）：{facts_line}\n"
                f"{fs_block}"
                f"- 最终决定：{chosen_label}\n\n"
                f"写 {pages_per_node[0]}~{pages_per_node[1]} 页因果大结局（每页严格控制在 {page_chars[1]} 字以内，超过即违规；完整自然段优先），写清当年那些抉择如何把主角带到今天，"
                "以 `---PAGE---` 分页。"
                + structure_prompt_block(structure_role)
            )
            return await self._stream_chapter(
                system, user_prompt, pack, pages_per_node, page_chars,
                16384,  # 同上：结局章也拉满，收束+伏笔回收余量充足
                draft,
            )

        cfg = _GENRE_HEURISTIC_SCENES.get(pack.genre_id, _GENRE_HEURISTIC_SCENES["realistic"])
        raw_pages = [p.format(name=prototype.name) for p in cfg["ending_pages"]]
        chosen_trail = "、".join(f"「{c}」" for c in [*context_before.past_choices[-3:], chosen_label] if c)
        raw_pages[1] = f"你一路做出{chosen_trail or '自己的取舍'}后，{raw_pages[1]}"
        pages = _split_pages("\n---PAGE---\n".join(raw_pages), pages_per_node, page_chars)
        pages = [normalize_narrative_paragraphs(_de_ai(p, pack)) for p in pages if p.strip()]
        narrative = "\n\n".join(pages)
        return pages, narrative

    def _heuristic_continue_pages(
        self,
        *,
        chosen_label: str,
        next_planned_bp: BranchPoint | None,
        prototype: ProtagonistPrototype,
        intent: Intent,
        pack: GenrePack,
        step_index: int,
        pages_per_node: tuple[int, int],
        page_chars: tuple[int, int],
        branch_material: RawPostItem | None = None,
        continuity_guard_note: str = "",
    ) -> tuple[list[str], str]:
        cfg = _GENRE_HEURISTIC_SCENES.get(pack.genre_id, _GENRE_HEURISTIC_SCENES["realistic"])
        openers: list[str] = cfg["openers"]
        hooks: list[str] = cfg["hooks"]

        guard_prefix = (
            f"在既有事实约束下（{continuity_guard_note.split('：', 1)[-1][:46]}），你没有推翻先前发生的一切，而是换了一种现实做法切入。"
            if continuity_guard_note
            else ""
        )
        p1 = f"你做出了选择：「{chosen_label}」。{guard_prefix}\n\n{openers[step_index % len(openers)]}"
        if branch_material is not None and branch_material.content_text.strip():
            raw_sec = _de_ai(_to_second_person(branch_material.content_text), pack)
            excerpt_1 = _best_excerpt(raw_sec, limit=190)
            remainder = raw_sec[len(excerpt_1) :].strip() if len(raw_sec) > len(excerpt_1) + 40 else ""
            excerpt_2 = _best_excerpt(remainder, limit=180) if remainder else cfg["middle"]
            p2 = (
                f"按照{prototype.name}一贯的脾气，你先把眼前的直接后果一一落到实处。"
                f"{excerpt_1 or f'沿着「{chosen_label}」往下走，局势很快显出新的纹理。'}"
            )
            p3 = excerpt_2 or cfg["middle"]
        elif next_planned_bp and next_planned_bp.segment_text.strip():
            # 取预设主干片段的真实事件细节，同时保持与玩家选择自然衔接
            seg = next_planned_bp.segment_text.strip()
            paras = [x.strip() for x in re.split(r"\n\n+", seg) if x.strip()]
            p2 = f"按照{prototype.name}一贯的脾气，你先把眼前的直接后果一一落到实处。{paras[0]}"
            p3 = paras[1] if len(paras) > 1 else cfg["middle"]
        else:
            p2 = (
                f"{prototype.name}沿着「{chosen_label}」往下推进时，现实反馈比预想来得更快。"
                f"围绕「{intent.theme[:24]}」牵扯到的人和账目立刻有了新动静，几句话就把原本模棱两可的局面摊亮了。"
            )
            p3 = cfg["middle"]

        trig_pair = _DYNAMIC_NEXT_BP_TRIGGERS.get(
            pack.genre_id, _DYNAMIC_NEXT_BP_TRIGGERS["realistic"]
        )[step_index % 2]
        p4 = f"眼看着局面又起了一层变化：{trig_pair[0]}。你把退路和底线在心里重新过了一遍。"
        p5 = hooks[step_index % len(hooks)]

        raw_body = "\n---PAGE---\n".join([p1, p2, p3, p4, p5])
        pages = _split_pages(raw_body, pages_per_node, page_chars)
        pages = [normalize_narrative_paragraphs(_de_ai(p, pack)) for p in pages if p.strip()]
        narrative = "\n\n".join(pages)
        return pages, narrative

    async def _build_next_branch_point(
        self,
        *,
        chosen_label: str,
        just_written_narrative: str,
        next_planned_bp: BranchPoint | None,
        prototype: ProtagonistPrototype,
        intent: Intent,
        pack: GenrePack,
        step_index: int,
    ) -> BranchPoint:
        sents = [s.strip() for s in re.split(r"(?<=[。！？!?])", just_written_narrative.strip()) if s.strip()]
        anchor = sents[-1] if sents else just_written_narrative[-70:]
        if next_planned_bp is not None:
            return BranchPoint(
                branch_id=next_planned_bp.branch_id,
                order=step_index + 1,
                segment_text=just_written_narrative,
                anchor_excerpt=anchor,
                what_happened_before=f"主角执行了「{chosen_label}」，随后局势演进为：{just_written_narrative[:110].replace(chr(10), ' ')}",
                background=next_planned_bp.background,
                decision_trigger=f"画面停在「{anchor[:68]}」，必须立刻决定下一步怎么走",
                canonical_direction=next_planned_bp.canonical_direction,
            )

        return BranchPoint(
            branch_id=f"bp_dyn_{step_index + 1}_{uuid4().hex[:6]}",
            order=step_index + 1,
            segment_text=just_written_narrative,
            anchor_excerpt=anchor,
            what_happened_before=f"主角选择了「{chosen_label}」，引发后续事件：{just_written_narrative[:110].replace(chr(10), ' ')}",
            background=f"主角{prototype.name}（{prototype.identity}）当前处于「{intent.theme[:28]}」的新进展阶段",
            decision_trigger=f"刚发生「{anchor[:68]}」，需要当场做出下一步抉择",
            canonical_direction="顺着新因果继续探索",
        )

    @staticmethod
    def _stage_kind(step_index: int, total_rounds: int) -> str:
        ratio = step_index / max(1, total_rounds)
        if ratio < 0.25:
            return "intro"
        if ratio < 0.6:
            return "development"
        if ratio < 0.85:
            return "turn"
        return "climax"
