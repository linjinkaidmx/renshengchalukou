"""
DirectorAgent（总导演 · Planning + Tool Use + Reasoning）：
结合 PerceptionFrame 规划推进水位，按顺序调用 AgentToolbox 的多层过滤与前瞻探针工具，
在临时素材库中推理并提名走向分化（bold / steady / twist）的 Top 3 候选切片。
"""

from __future__ import annotations

import re
from uuid import uuid4
from pydantic import BaseModel, Field

from app.engine.agents.base_agent import BaseAgent, LLMCallError
from app.engine.cognition.tools import AgentToolbox
from app.engine.protocols import ProtagonistProfile, StoryIntent
from app.engine.schemas.blackboard_state import (
    PerceptionFrame,
    PoolSufficiencyAssessment,
    StorySnapshot,
)
from app.engine.schemas.slice_capsule import BodySliceCapsule, StageType
from app.engine.schemas.tree_node import TensionType


class SliceProposal(BaseModel):
    choice_id: str
    choice_label: str
    choice_hint: str | None = None
    tension_type: TensionType
    slice_capsule: BodySliceCapsule


class DirectorPlanResult(BaseModel):
    should_end: bool = False
    ending_reason: str | None = None
    proposals: list[SliceProposal] = Field(default_factory=list)


_DIRECTOR_LABEL_SYSTEM = """你是《人生岔路口》的总导演 DirectorAgent。
现已通过工具链严格筛选出 3 个符合当前剧情进度与逻辑的知乎切片（分别对应敢拼/求稳/转向三种不同人生态度）。
请把每个切片的 cause_action 改写成给主角的「真人内心大白话行动选项」：
1. 绝对不要写“果断出击：”“稳中求进：”“另辟蹊径：”这种机械游戏前缀！
2. 每条选项 16~38 字，要像一个真人在深夜权衡利弊时会做的具体动作（带细节与取舍感，比如“把写了一半的辞职信存回草稿箱，先准点下班熬过发薪日再说”）。
3. 严禁剧透大结局，三条选项之间必须有鲜明的现实张力反差。
严格输出 JSON：{"choices":[{"slice_id":"...","label":"...","hint":"8~16字现实后果暗示，如：保住现金流，但还得忍受消耗"}]}"""

_ENGAGEMENT_ASSESS_SYSTEM = """你是《人生岔路口》的总导演 DirectorAgent，负责把关剧情是否「足够引人入胜」以及「足够支撑长故事」。
请审视已经生成的故事前情、剩余步数，以及当前从素材库里挑出的候选分叉切片：
1. 这些候选切片接在当前故事后面，是否贴合前文人设与刚刚发生的事件？
2. 戏剧冲突、情绪起伏和悬念感是否够强？有没有陷入平淡水字数、重复压抑或同质化？
如果觉得后面的内容不够精彩、接不上、或者候选太少不足以撑起长故事，请果断判定 engaging=false，并给出 2~3 条适合临时去知乎站内搜新帖子的精准口语化搜索词（如“校园外卖 合伙人 撤资 经历”、“二战 调剂 上岸 转折”）。
严格输出 JSON：{"engaging": true/false, "need_more_material": true/false, "diagnostic": "20字内原因", "search_queries": ["..."]}"""

_KNOWLEDGE_BRANCH_SYSTEM = """你是《人生岔路口》的总导演 DirectorAgent。
当前知乎素材库已无法提供足够精彩或贴合的新切片，现在请你基于【已经生成的故事脉络】与【主角现实处境】，用你对真实人生、职场/创业/学业规律的知识，主动提出 {count} 个全新的剧情分叉。
要求：
1. 必须紧扣前情因果，延续主角身份与现实约束，绝不吃书、不写玄幻或鸡汤。
2. 分别对齐指定的张力方向（bold 破局冒险 / steady 审慎止损 / twist 意外转向），彼此之间要有鲜明取舍。
3. 每个分叉都要自带具体的生活细节、人物对话冲突与现实数字（如金额、时间期限、关键人物反应），严禁 AI 抒情套话。
严格输出 JSON：
{
  "branches": [
    {
      "tension_type": "bold|steady|twist",
      "choice_label": "16~38字真人内心大白话行动选项",
      "choice_hint": "8~16字现实后果暗示",
      "turning_point": "60~120字核心冲突与转折结果",
      "vivid_details": "220~420字具体场景、口语对话和数字细节，方便执笔作家展开",
      "added_tags": ["状态标签"],
      "removed_tags": [],
      "emotional_polarity": -0.5,
      "rationale": "一句说明为什么这个分叉能让故事更精彩"
    }
  ]
}"""


def _stage_type_from_phase(phase: float) -> StageType:
    if phase < 0.34:
        return "initial_attempt"
    if phase < 0.58:
        return "friction"
    if phase < 0.78:
        return "crisis"
    return "climax"


def _polish_choice_label(
    raw_action: str, tension: TensionType, idx: int, used_labels: set[str]
) -> tuple[str, str]:
    clean = re.sub(r"^(?:我|自己|当时|结果|后来|因此|所以)[，,：:\s]*", "", raw_action).strip("。；， ")
    if len(clean) > 34:
        clean = clean[:33] + "…"
    if len(clean) < 10:
        defaults = {
            "bold": "不等万全准备了，趁着手里还有点余地直接把这一步迈出去",
            "steady": "先把这口气咽下去，控制好每月开销再一边打听消息一边观察",
            "twist": "不跟眼前这道坎死磕，换个没试过的赛道或折中路子碰碰运气",
        }
        clean = defaults[tension]

    hint_map = {
        "bold": "痛快迈步，但得自己兜底代价",
        "steady": "眼下最稳妥，代价是消耗继续拉长",
        "twist": "跳出原路径，结果可能出乎意料",
    }
    hint = hint_map[tension]
    label = clean
    if label in used_labels:
        suffixes = ["（趁早落实）", "（留条后路）", "（换条路走）"]
        label = f"{clean[:26]}{suffixes[(idx - 1) % len(suffixes)]}"
    used_labels.add(label)
    return label, hint


class DirectorAgent(BaseAgent):
    role_name = "DirectorAgent"

    def pick_top3_slices(
        self,
        snapshot: StorySnapshot,
        perception: PerceptionFrame,
        toolbox: AgentToolbox,
        *,
        rejected_slice_ids: set[str] | None = None,
    ) -> tuple[bool, str | None, list[tuple[TensionType, BodySliceCapsule]]]:
        """纯内存同步执行 Tool P1 -> P2 -> P3 -> P4 漏斗选片（可在短锁内完成）。"""
        if perception.should_terminate_now:
            return (
                True,
                perception.termination_reason or "剧情已推至高潮临界点，水到渠成收束结局",
                [],
            )

        excluded = set(snapshot.path_slice_ids)
        if rejected_slice_ids:
            excluded.update(rejected_slice_ids)

        # Tool P1: 水位窗口硬过滤（防开头跳步到近似结尾）
        phase_candidates = toolbox.tool_query_phase_window(
            current_phase=snapshot.current_phase,
            step_delta=perception.recommended_phase_step,
            window_width=0.35,
            exclude_slice_ids=excluded,
        )

        # Tool P2: 前置条件与互斥标签校验（防逻辑穿帮）
        precond_valid = toolbox.tool_filter_preconditions(
            phase_candidates,
            snapshot.active_tags,
            exclude_post_ids=snapshot.path_post_ids,
        )

        # Tool P3: 前瞻两步可达性探针（过滤掉会导致下一步无路可走的死胡同切片）
        viable = [
            s
            for s in precond_valid
            if toolbox.tool_check_forward_viability(
                s, snapshot, step_delta=perception.recommended_phase_step
            )
        ]
        if len(viable) < 3:
            viable = precond_valid

        # Tool P4: 按激进 / 求稳 / 转向三向分化挑选 Top 3
        picked = toolbox.tool_diversify_top3(
            viable,
            pacing_directive=perception.pacing_directive,
            rejected_ids=rejected_slice_ids,
            count=3,
        )

        if not picked:
            return (
                True,
                "当前支线所有可用真实切片均已推演完毕，自然收束本局结局",
                [],
            )

        return False, None, picked

    async def build_proposals_from_picked(
        self,
        snapshot: StorySnapshot,
        perception: PerceptionFrame,
        picked: list[tuple[TensionType, BodySliceCapsule]],
        *,
        critic_feedback: str | None = None,
    ) -> list[SliceProposal]:
        """基于已选出的 Top 3 切片生成具象选项文案（含可选 Live LLM 润色，无需持池锁）。"""
        if not picked:
            return []

        llm_labels: dict[str, tuple[str, str | None]] = {}
        if self.llm.strict_required:
            self.llm.ensure_live()
            for _attempt in range(2):
                llm_labels = await self._refine_labels_via_llm(
                    snapshot, perception, picked, critic_feedback
                )
                if llm_labels:
                    break
            if not llm_labels:
                raise LLMCallError("DirectorAgent 未能从 LLM 获取分支选项文案")

        proposals: list[SliceProposal] = []
        used_labels: set[str] = set()
        for idx, (tension, cap) in enumerate(picked, start=1):
            choice_id = f"c{idx}"
            if cap.slice_id in llm_labels:
                label, hint = llm_labels[cap.slice_id]
                if label in used_labels:
                    label, hint = _polish_choice_label(cap.cause_action, tension, idx, used_labels)
                else:
                    used_labels.add(label)
            else:
                label, hint = _polish_choice_label(cap.cause_action, tension, idx, used_labels)

            proposals.append(
                SliceProposal(
                    choice_id=choice_id,
                    choice_label=label,
                    choice_hint=hint,
                    tension_type=tension,
                    slice_capsule=cap,
                )
            )

        return proposals

    async def plan_next_top3(
        self,
        snapshot: StorySnapshot,
        perception: PerceptionFrame,
        toolbox: AgentToolbox,
        *,
        rejected_slice_ids: set[str] | None = None,
        critic_feedback: str | None = None,
    ) -> DirectorPlanResult:
        """执行 Tool P1 -> P2 -> P3 -> P4 漏斗决策，返回终局指令或 Top 3 切片提案。"""
        should_end, ending_reason, picked = self.pick_top3_slices(
            snapshot,
            perception,
            toolbox,
            rejected_slice_ids=rejected_slice_ids,
        )
        if should_end:
            return DirectorPlanResult(should_end=True, ending_reason=ending_reason)

        proposals = await self.build_proposals_from_picked(
            snapshot,
            perception,
            picked,
            critic_feedback=critic_feedback,
        )
        return DirectorPlanResult(should_end=False, proposals=proposals)

    def build_story_aware_queries(
        self,
        snapshot: StorySnapshot,
        perception: PerceptionFrame,
        intent: StoryIntent | None = None,
        diagnostic: str = "",
    ) -> list[str]:
        """基于已经生成的故事摘要与当前状态标签，拟定用于临时去知乎搜新帖的精准 Query。"""
        base_topic = ""
        if intent and intent.extra_keywords:
            base_topic = " ".join(intent.extra_keywords[:2])
        elif intent:
            base_topic = intent.situation[:12]

        recent_lines = [ln.strip() for ln in snapshot.summary_so_far.splitlines() if ln.strip()]
        latest_event = recent_lines[-1] if recent_lines else ""
        # 提取最近剧情里的关键实词
        recent_tokens = [
            tok
            for tok in re.findall(r"[\u4e00-\u9fa5]{2,4}", latest_event)
            if tok not in {"选择", "主角", "当前", "处境", "背景", "决定", "自己", "于是"}
        ]
        event_kw = " ".join(recent_tokens[:2]) if recent_tokens else ""
        tag_kw = " ".join(sorted(snapshot.active_tags)[:2])

        if perception.pacing_directive == "offer_turning_point":
            pacing_kw = "转机 破局 柳暗花明 经历"
        elif perception.pacing_directive == "push_climax":
            pacing_kw = "摊牌 关键转折 后来怎么样"
        else:
            pacing_kw = "亲身经历 冲突 真实后续"

        queries = [
            f"{base_topic} {event_kw} {pacing_kw}".strip(),
            f"{base_topic} {tag_kw} 后来 真实经历".strip(),
            f"{event_kw or base_topic} {diagnostic[:10]} 过来人 故事".strip(),
        ]
        # 去重并过滤空串
        seen: set[str] = set()
        out: list[str] = []
        for q in queries:
            norm = " ".join(q.split())
            if norm and norm not in seen:
                seen.add(norm)
                out.append(norm)
        return out[:3]

    async def assess_pool_and_proposals(
        self,
        snapshot: StorySnapshot,
        perception: PerceptionFrame,
        proposals: list[SliceProposal],
        *,
        remaining_steps: int,
        intent: StoryIntent | None = None,
    ) -> PoolSufficiencyAssessment:
        """
        联合评估当前候选分支的「续写余量」与「戏剧吸引度」：
        1. 余量不足以续写长故事 -> 返回 insufficient_quantity；
        2. 候选内容平淡、连续压抑无破局或与前情脱节 -> 返回 low_engagement；
        两种情况均产出基于已生成故事的知乎检索 Query，驱动高优先级补抓。
        """
        if perception.should_terminate_now:
            return PoolSufficiencyAssessment(sufficient=True, reason="ok")

        # 1. 数量与长故事续航检查
        if not proposals or (len(proposals) < 3 and remaining_steps >= 2):
            diag = f"当前仅匹配到 {len(proposals)} 条合规分支，不足以支撑剩余 {remaining_steps} 步长故事分化"
            return PoolSufficiencyAssessment(
                sufficient=False,
                reason="insufficient_quantity",
                diagnostic=diag,
                suggested_queries=self.build_story_aware_queries(snapshot, perception, intent, diag),
            )

        if (
            remaining_steps >= 2
            and snapshot.current_phase < 0.75
            and perception.forward_available_slices < max(2, min(3, remaining_steps))
        ):
            diag = f"素材池前方可用水位切片仅剩 {perception.forward_available_slices} 条，后续续航吃紧"
            return PoolSufficiencyAssessment(
                sufficient=False,
                reason="insufficient_quantity",
                diagnostic=diag,
                suggested_queries=self.build_story_aware_queries(snapshot, perception, intent, diag),
            )

        # 2. 确定性精彩度与多样性检查
        if perception.is_monotonous_negative and all(
            p.slice_capsule.emotional_polarity <= -0.15 for p in proposals
        ):
            diag = "剧情已连续压抑且候选分支均无正向破局转机，容易读疲"
            return PoolSufficiencyAssessment(
                sufficient=False,
                reason="low_engagement",
                diagnostic=diag,
                suggested_queries=self.build_story_aware_queries(snapshot, perception, intent, diag),
            )

        distinct_posts = {p.slice_capsule.source_post_id for p in proposals}
        if len(proposals) >= 2 and len(distinct_posts) == 1 and remaining_steps >= 2:
            diag = "候选分叉全部来自同一篇原帖，剧情视角与转折缺少意外感"
            return PoolSufficiencyAssessment(
                sufficient=False,
                reason="low_engagement",
                diagnostic=diag,
                suggested_queries=self.build_story_aware_queries(snapshot, perception, intent, diag),
            )

        # 刚开局且已有 3 条来自不同原帖的分支及后续切片余量时直接放行，避免确认开局阶段二次补抓阻塞
        if (
            snapshot.step_count == 0
            and len(proposals) >= 3
            and len(distinct_posts) >= 2
            and perception.forward_available_slices >= 2
        ):
            return PoolSufficiencyAssessment(sufficient=True, reason="ok")

        # 3. 强制 LLM / Live LLM 模式下，让总导演从叙事吸引力视角把关
        if self.llm.strict_required and proposals:
            self.llm.ensure_live()
            cand_desc = "\n".join(
                f"- [{p.tension_type}] {p.choice_label} -> {p.slice_capsule.turning_point[:90]}"
                for p in proposals
            )
            user = (
                f"剩余步数：{remaining_steps}｜当前水位：{snapshot.current_phase}｜节奏指令：{perception.pacing_directive}\n"
                f"主角当前状态：{sorted(snapshot.active_tags)}\n"
                f"已生成故事脉络：\n{snapshot.summary_so_far[-650:]}\n\n"
                f"当前候选分支：\n{cand_desc}\n"
                f"请评估这组候选是否足够连贯且引人入胜。"
            )
            res = await self.llm.chat_json(
                _ENGAGEMENT_ASSESS_SYSTEM, user, temperature=0.25, max_tokens=500
            )
            if not isinstance(res, dict):
                raise LLMCallError("DirectorAgent 吸引度评估未能从 LLM 获取合法 JSON")
            if res.get("engaging") is False or res.get("need_more_material") is True:
                diag = str(res.get("diagnostic") or "总导演判断当前候选分叉张力不足或与前情不够贴合")
                llm_queries = [
                    str(q).strip() for q in (res.get("search_queries") or []) if str(q).strip()
                ][:3]
                return PoolSufficiencyAssessment(
                    sufficient=False,
                    reason="low_engagement",
                    diagnostic=diag,
                    suggested_queries=llm_queries
                    or self.build_story_aware_queries(snapshot, perception, intent, diag),
                )

        return PoolSufficiencyAssessment(sufficient=True, reason="ok")

    async def propose_knowledge_branches(
        self,
        snapshot: StorySnapshot,
        perception: PerceptionFrame,
        *,
        intent: StoryIntent | None = None,
        protagonist: ProtagonistProfile | None = None,
        existing_proposals: list[SliceProposal] | None = None,
        count: int = 3,
        diagnostic: str = "",
    ) -> list[SliceProposal]:
        """
        优先级 2（兜底/补充）：
        当去知乎补抓新帖后仍不足以写出长故事或缺少张力时，
        基于已生成的故事与 Agent 自身现实知识，自主提出新的合理分叉切片。
        """
        existing = list(existing_proposals or [])
        used_tensions = {p.tension_type for p in existing}
        used_labels = {p.choice_label for p in existing}
        all_tensions: list[TensionType] = ["bold", "steady", "twist"]
        needed_tensions = [t for t in all_tensions if t not in used_tensions]
        for t in all_tensions:
            if len(needed_tensions) >= count:
                break
            if t not in needed_tensions:
                needed_tensions.append(t)
        needed_tensions = needed_tensions[:count]
        if not needed_tensions:
            return []

        next_phase = round(min(0.88, max(0.18, snapshot.current_phase + perception.recommended_phase_step)), 2)
        stage_type = _stage_type_from_phase(next_phase)

        generated_items: list[dict] = []
        if self.llm.strict_required:
            self.llm.ensure_live()
            protag_desc = (
                f"{protagonist.name}，{protagonist.gender}，{protagonist.age}，{protagonist.background}"
                if protagonist
                else "主角"
            )
            intent_desc = intent.situation if intent else "面对关键人生分岔"
            existing_desc = (
                "\n".join(f"- 已保留[{p.tension_type}]：{p.choice_label}" for p in existing)
                or "暂无保留分支"
            )
            user = (
                f"固定主角：{protag_desc}\n"
                f"开局核心困境：{intent_desc}\n"
                f"当前已推进步数：第 {snapshot.step_count} 步（水位 {snapshot.current_phase}）｜节奏指令：{perception.pacing_directive}\n"
                f"当前状态标签：{sorted(snapshot.active_tags)}\n"
                f"触发补分支原因：{diagnostic or '素材库不足以支撑后续精彩长故事'}\n"
                f"需要补齐的张力方向：{needed_tensions}\n"
                f"已保留分支（勿重复）：\n{existing_desc}\n\n"
                f"已生成的故事前情：\n{snapshot.summary_so_far[-800:]}"
            )
            for _attempt in range(2):
                data = await self.llm.chat_json(
                    _KNOWLEDGE_BRANCH_SYSTEM.replace("{count}", str(len(needed_tensions))),
                    user,
                    temperature=0.72,
                    max_tokens=1800,
                )
                if isinstance(data, dict) and isinstance(data.get("branches"), list):
                    generated_items = [b for b in data["branches"] if isinstance(b, dict)]
                    if len(generated_items) >= len(needed_tensions):
                        break
            if not generated_items:
                raise LLMCallError("DirectorAgent 知识分叉未能从 LLM 获取有效分支")

        proposals: list[SliceProposal] = []
        start_idx = len(existing) + 1
        for offset, tension in enumerate(needed_tensions):
            raw_item = generated_items[offset] if offset < len(generated_items) else None
            prop = self._build_knowledge_proposal(
                raw_item=raw_item,
                tension=tension,
                choice_idx=start_idx + offset,
                snapshot=snapshot,
                perception=perception,
                next_phase=next_phase,
                stage_type=stage_type,
                intent=intent,
                used_labels=used_labels,
            )
            proposals.append(prop)
        return proposals

    def _build_knowledge_proposal(
        self,
        *,
        raw_item: dict | None,
        tension: TensionType,
        choice_idx: int,
        snapshot: StorySnapshot,
        perception: PerceptionFrame,
        next_phase: float,
        stage_type: StageType,
        intent: StoryIntent | None,
        used_labels: set[str],
    ) -> SliceProposal:
        sit = (intent.situation if intent else "眼下的局势")[:18]
        recent_lines = [ln.strip() for ln in snapshot.summary_so_far.splitlines() if ln.strip()]
        last_clue = recent_lines[-1][:36] if recent_lines else sit

        if raw_item and raw_item.get("choice_label") and raw_item.get("turning_point"):
            raw_tension = raw_item.get("tension_type")
            eff_tension: TensionType = (
                raw_tension if raw_tension in ("bold", "steady", "twist") else tension
            )
            label = str(raw_item["choice_label"]).strip()[:42]
            hint = str(raw_item.get("choice_hint") or "").strip()[:24] or None
            turning = str(raw_item["turning_point"]).strip()[:240]
            vivid = str(raw_item.get("vivid_details") or turning).strip()[:650]
            added_tags = [str(t) for t in (raw_item.get("added_tags") or []) if str(t).strip()][:4]
            removed_tags = [str(t) for t in (raw_item.get("removed_tags") or []) if str(t).strip()][:4]
            polarity = float(min(0.9, max(-0.9, raw_item.get("emotional_polarity", 0.0))))
            rationale = str(raw_item.get("rationale") or "Agent 基于已生成前情自主推演的新分叉")
        else:
            eff_tension = tension
            step_num = snapshot.step_count + 1
            templates: dict[TensionType, dict] = {
                "bold": {
                    "label": f"不再等别人给准信，明天一早直接当面摊牌把{sit[:8]}的底牌掀开",
                    "hint": "节奏瞬间拉满，但退路也会被收窄",
                    "turning": f"第 {step_num} 步你决定不再被动消耗，顺着「{last_clue}」主动约关键人物当面把账和条件摊在桌面上。",
                    "vivid": (
                        f"周三上午十点，你提前二十分钟到了约好的茶水间旁边的小会议室，笔记本里夹着昨晚重新算到凌晨一点的两页明细。"
                        f"对方进来把手机扣在桌上，听完你报出的底线数字后先笑了一声：“你确定现在按这个条件敲定？外面行情可没你想的那么宽松。”"
                        f"你没绕弯子，把上个月垫出去的开销和排期表推过去，房间里足足安静了十几秒，对面终于松口说可以重新谈一版方案。"
                    ),
                    "polarity": 0.15 if perception.is_monotonous_negative else -0.1,
                    "tags": ["主动摊牌破局"],
                },
                "steady": {
                    "label": "先稳住手头现金流和日常节奏，花两周把备选退路一笔笔落到纸上",
                    "hint": "守住基本盘，但还得熬一段磨人期",
                    "turning": f"在「{last_clue}」之后，你强迫自己把焦虑按回算盘里，砍掉一半非必要花销并暗中打听新路子。",
                    "vivid": (
                        "当天晚上你把外卖软件里的会员退了，在记账本第一页划出每月三千二的绝对红线。"
                        "接下来十天，你白天照常把眼前交代的活一项项交差，晚上九点半准时给一位前同事发语音问行业里的真实缺口。"
                        "对方语音条发了三条，末了提醒你下周二有个小闭门饭局，“想换条路别干等，先来听听一线的风声再动。”"
                    ),
                    "polarity": 0.05,
                    "tags": ["稳步蓄力留退路"],
                },
                "twist": {
                    "label": "跳出原本死磕的这条主线，联系之前半生不熟的旧相识试水跨界机会",
                    "hint": "可能撞出意外转机，也可能暴露新短板",
                    "turning": f"绕开「{last_clue}」的正面死结，你顺着一条原本没报太大希望的旁线搭上了意想不到的人脉和试错单。",
                    "vivid": (
                        "翻通讯录的时候你划到了半年前加过却只聊过三句的一位同行，对方朋友圈前天刚发过一条缺人临时救场的动态。"
                        "你试探着发了条消息过去，不到十分钟对方直接把电话打了过来：“巧了，我这边后天就要交初版，你要能顶上，先按单次结算给你开三千块。”"
                        "挂完电话你盯着屏幕愣了半分钟，原本一条道走到黑的死局，突然从斜刺里撕开了一条缝。"
                    ),
                    "polarity": 0.35,
                    "tags": ["跨界试水新线索"],
                },
            }
            tpl = templates[tension]
            label = tpl["label"][:38]
            hint = tpl["hint"]
            turning = tpl["turning"]
            vivid = tpl["vivid"]
            added_tags = tpl["tags"]
            removed_tags = []
            polarity = tpl["polarity"]
            rationale = "启发式模式基于当前故事阶段与缺失张力生成的因果续写分叉"

        if label in used_labels:
            label = f"{label[:28]}（第{snapshot.step_count + 1}步新尝试）"
        used_labels.add(label)

        slice_id = f"ak_{snapshot.step_count + 1}_{eff_tension}_{uuid4().hex[:6]}"
        capsule = BodySliceCapsule(
            slice_id=slice_id,
            source_post_id=f"agent_knowledge_{uuid4().hex[:8]}",
            author_name="剧情推演延伸",
            title="基于前情推演的自主分叉",
            url="",
            phase_score=next_phase,
            stage_type=stage_type,
            preconditions=[],
            incompatible_tags=[],
            added_tags_on_commit=added_tags,
            removed_tags_on_commit=removed_tags,
            cause_action=label,
            turning_point=turning,
            vivid_details=vivid,
            emotional_polarity=polarity,
            source_kind="agent_knowledge",
            generation_rationale=rationale,
        )
        return SliceProposal(
            choice_id=f"c{choice_idx}",
            choice_label=label,
            choice_hint=hint,
            tension_type=eff_tension,
            slice_capsule=capsule,
        )

    async def _refine_labels_via_llm(
        self,
        snapshot: StorySnapshot,
        perception: PerceptionFrame,
        picked: list[tuple[TensionType, BodySliceCapsule]],
        critic_feedback: str | None,
    ) -> dict[str, tuple[str, str | None]]:
        items_desc = "\n".join(
            f"- slice_id={cap.slice_id} | 方向={tension} | 水位={cap.phase_score} | 原因={cap.cause_action} | 转折={cap.turning_point[:80]}"
            for tension, cap in picked
        )
        feedback_note = f"\n特别注意督导驳回意见：{critic_feedback}" if critic_feedback else ""
        user = (
            f"当前水位：{snapshot.current_phase} | 节奏指令：{perception.pacing_directive}\n"
            f"前情提要：{snapshot.summary_so_far[-400:]}\n"
            f"候选切片：\n{items_desc}{feedback_note}"
        )
        data = await self.llm.chat_json(_DIRECTOR_LABEL_SYSTEM, user, max_tokens=700)
        if not isinstance(data, dict):
            return {}
        out: dict[str, tuple[str, str | None]] = {}
        for c in data.get("choices") or []:
            if isinstance(c, dict) and c.get("slice_id") and c.get("label"):
                out[str(c["slice_id"])] = (
                    str(c["label"]).strip()[:44],
                    str(c["hint"]).strip()[:24] if c.get("hint") else None,
                )
        return out
