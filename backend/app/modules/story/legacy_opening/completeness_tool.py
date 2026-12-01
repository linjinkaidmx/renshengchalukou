"""故事完整性评估 Skill / Tool（StoryCompletenessTool）：

采用「量化硬指标（数字门禁）+ 叙事软指标（Agent 语义判断）」双层标准：
1. 硬指标：
   - 转折点数量 >= target_branch_count
   - 有效叙事字数 >= max(800, target_branch_count * 260)
2. 软指标（Agent 判断）：
   - 起承转合闭环（arc_complete）
   - 核心矛盾充分演化（conflict_evolved）
   - 转折点具备可分叉张力（branchable_enough）
若未达标，输出 current_stop_point / missing_stages / sequel_direction 供 SequelQueryAgent 补搜续集。
"""

from __future__ import annotations

import re

from app.modules.story.models import Intent
from app.modules.story.agents.base import DynamicLLMAgent
from app.modules.story.agents.schemas import (
    CompletenessVerdict,
    RawPostItem,
    TurningPointEstimate,
)
from app.infrastructure.llm import LLMCallError

_EARLY_ONLY_RE = re.compile(r"(?:刚刚|才开始|还没来得及|不知道该怎么办|明天一早|第一步)")
_RESOLUTION_RE = re.compile(r"(?:后来|半年后|一年后|最后|终于|尘埃落定|结果|如今|重新|落脚|告一段落|回头看)")
_FRICTION_RE = re.compile(r"(?:压力|冲突|争吵|压薪|亏|见底|崩溃|怀疑|拒绝|失败|逼|代价|矛盾|犹豫|挣扎)")


class StoryCompletenessTool(DynamicLLMAgent):
    """故事完整性判断 Tool/Skill。"""

    role_name = "StoryCompletenessTool"

    async def evaluate(
        self,
        posts: list[RawPostItem],
        estimate: TurningPointEstimate,
        target_branch_count: int,
        intent: Intent,
    ) -> CompletenessVerdict:
        min_required_chars = max(800, target_branch_count * 260)
        branch_count_ok = estimate.count >= target_branch_count
        chars_ok = estimate.effective_chars >= min_required_chars

        last_post = posts[-1] if posts else None
        last_tail = (last_post.content_text[-140:].replace("\n", " ") if last_post else "")

        if self.llm.strict_required and posts:
            self.llm.ensure_live()
            joined_digest = "\n\n".join(
                f"【第 {i + 1} 篇：《{p.title}》】\n{p.content_text[:1100]}"
                for i, p in enumerate(posts)
            )[:5500]
            user_prompt = (
                f"用户期望主题：{intent.theme}\n"
                f"目标分支点数：{target_branch_count}｜当前估算转折点数：{estimate.count}\n"
                f"目标有效字数：{min_required_chars}｜当前有效字数：{estimate.effective_chars}\n"
                f"当前已收集故事文本：\n{joined_digest}\n\n"
                "请严格判断当前故事集合在叙事完整性上是否足以改编成一个有起承转合的完整互动长故事：\n"
                "- arc_complete: 起、承、转、合四阶段是否齐全（停在刚高考/刚辞职/刚开端且没有后续演化，必须判 false）\n"
                "- conflict_evolved: 核心困境是否经过实质冲突、代价与转变\n"
                "- branchable_enough: 转折点是否具备真实人生抉择空间\n"
                "严格输出 JSON：\n"
                '{"arc_complete": true/false, "conflict_evolved": true/false, "branchable_enough": true/false, '
                '"current_stop_point": "25字内说明故事当前停在什么节点", '
                '"missing_stages": ["缺少的阶段"], '
                '"sequel_direction": "下一步应该搜什么方向才能接上后续经历", '
                '"reason": "一句话解释判定依据"}'
            )
            data = await self.llm.chat_json(
                "你是严谨的故事完整性评估 Skill，既看数字指标，也严查故事起承转合是否真的完整。",
                user_prompt,
                temperature=0.15,
                max_tokens=700,
                required_keys=("arc_complete", "conflict_evolved", "branchable_enough"),
            )
            if not isinstance(data, dict):
                raise LLMCallError("StoryCompletenessTool 未能从 LLM 获取合法 JSON")

            arc_complete = bool(data.get("arc_complete", False))
            conflict_evolved = bool(data.get("conflict_evolved", False))
            branchable_enough = bool(data.get("branchable_enough", False))
            is_complete = (
                branch_count_ok
                and chars_ok
                and arc_complete
                and conflict_evolved
                and branchable_enough
            )
            return CompletenessVerdict(
                is_complete=is_complete,
                branch_count_ok=branch_count_ok,
                chars_ok=chars_ok,
                arc_complete=arc_complete,
                conflict_evolved=conflict_evolved,
                branchable_enough=branchable_enough,
                detected_turning_points=estimate.count,
                target_branch_count=target_branch_count,
                effective_chars=estimate.effective_chars,
                min_required_chars=min_required_chars,
                current_stop_point=str(data.get("current_stop_point") or last_tail[-60:]),
                missing_stages=[str(x) for x in (data.get("missing_stages") or [])],
                sequel_direction=str(data.get("sequel_direction") or ""),
                reason=str(data.get("reason") or ""),
                checked_by="hybrid_llm",
            )

        # 确定性软指标评估
        all_text = "\n".join(p.content_text for p in posts)
        has_friction = bool(_FRICTION_RE.search(all_text))
        has_resolution = bool(_RESOLUTION_RE.search(all_text[-500:] if all_text else ""))
        arc_complete = (
            bool(posts)
            and estimate.has_timeline_progression
            and (has_resolution or len(posts) >= 2)
            and estimate.effective_chars >= 600
        )
        conflict_evolved = has_friction and estimate.count >= 2
        branchable_enough = estimate.count >= max(2, min(target_branch_count, 3))
        is_complete = (
            branch_count_ok
            and chars_ok
            and arc_complete
            and conflict_evolved
            and branchable_enough
        )

        missing: list[str] = []
        if not branch_count_ok:
            missing.append(f"转折点不足（{estimate.count}/{target_branch_count}）")
        if not chars_ok:
            missing.append(f"有效篇幅不足（{estimate.effective_chars}/{min_required_chars}字）")
        if not arc_complete:
            missing.append("缺少后续发展与阶段落点")
        if not conflict_evolved:
            missing.append("核心矛盾展开不足")

        stop_point = self._infer_stop_point(last_post, intent)
        sequel_dir = self._infer_sequel_direction(stop_point, intent, len(posts))
        reason = (
            "硬指标与叙事完整性全部达标"
            if is_complete
            else "；".join(missing) or "仍需补充后续阶段真实经历"
        )
        return CompletenessVerdict(
            is_complete=is_complete,
            branch_count_ok=branch_count_ok,
            chars_ok=chars_ok,
            arc_complete=arc_complete,
            conflict_evolved=conflict_evolved,
            branchable_enough=branchable_enough,
            detected_turning_points=estimate.count,
            target_branch_count=target_branch_count,
            effective_chars=estimate.effective_chars,
            min_required_chars=min_required_chars,
            current_stop_point=stop_point,
            missing_stages=missing,
            sequel_direction=sequel_dir,
            reason=reason,
            checked_by="deterministic",
        )

    @staticmethod
    def _infer_stop_point(last_post: RawPostItem | None, intent: Intent) -> str:
        if last_post is None or not last_post.content_text.strip():
            return f"刚围绕「{intent.theme[:20]}」起头"
        tail = last_post.content_text.strip()[-90:].replace("\n", " ")
        return f"当前停在《{last_post.title[:16]}》结尾：{tail}"

    @staticmethod
    def _infer_sequel_direction(stop_point: str, intent: Intent, post_count: int) -> str:
        text = f"{intent.theme} {' '.join(intent.keywords)} {stop_point}"
        if any(k in text for k in ("高考", "高中", "填报志愿", "录取")):
            stages = ("高考后的暑假生活与填报志愿抉择", "大一新生入校适应与专业落差", "大学期间打工或转方向选择")
            return stages[min(post_count - 1, len(stages) - 1)]
        if any(k in text for k in ("裸辞", "辞职", "离职", "大厂", "加班")):
            stages = ("离职后空窗期求职面试与房租压力", "连续碰壁后调整预期或接外包试水", "新团队磨合与重新站稳脚跟")
            return stages[min(post_count - 1, len(stages) - 1)]
        if any(k in text for k in ("考研", "二战", "复试", "调剂")):
            stages = ("备考后期冲刺崩溃与模考受挫", "初试出分后的调剂与秋招撕扯", "复试结果落定与新去向适应")
            return stages[min(post_count - 1, len(stages) - 1)]
        if any(k in text for k in ("创业", "开店", "合伙", "摆摊")):
            stages = ("开业后现金流吃紧与合伙人分歧", "价格战与房东涨租下的转型挣扎", "止损清算或找到稳定客源翻身")
            return stages[min(post_count - 1, len(stages) - 1)]
        if any(k in text for k in ("恋爱", "分手", "暗恋", "异地", "婚姻")):
            stages = ("暧昧挑明或异地磨合爆发矛盾", "现实阻碍与信任危机后的冷战拉扯", "当面摊牌后的离开或重新靠近")
            return stages[min(post_count - 1, len(stages) - 1)]
        if any(k in text for k in ("恐怖", "灵异", "老屋", "怪谈", "弹珠", "鬼")):
            stages = ("异常事件升级并开始影响日常作息", "向老住户或旧档案追查屋子来历", "深夜正面对峙与紧急撤离脱身")
            return stages[min(post_count - 1, len(stages) - 1)]
        return f"围绕「{intent.theme[:16]}」的下一步现实摩擦、转折与阶段结果"
