"""
PerceptionModule（四维感知器）：
1. 意图与状态变化感知（解析点击或自由输入对当前现实标签的影响）
2. 叙事节奏与压抑度感知（诊断是否连续负向压抑，动态调节水位步长）
3. 素材余量感知（前瞻探测 SlicePoolManager 后续可用切片余量）
4. 终局临界点感知（动态判断故事是否到达最恰当的收束节点）
"""

from __future__ import annotations

import re

from app.engine.blackboard.slice_pool import SlicePoolManager
from app.engine.schemas.blackboard_state import (
    PacingDirective,
    PerceptionFrame,
    PlayerStance,
    StorySnapshot,
)
from app.engine.schemas.slice_capsule import BodySliceCapsule

_DECISIVE_END_RE = re.compile(
    r"(?:签.*三方|正式入职|接下.*offer|关掉.*店|清算.*结束|回老家.*定居|彻底放弃|收手|拿到录取|尘埃落定)"
)
_BOLD_RE = re.compile(r"(?:裸辞|砸进去|孤注一掷|直接辞|死磕|985|辞职|硬闯|摊牌|拼一把)")
_ESCAPE_RE = re.compile(r"(?:换个方向|转行|副业|转租|不考了|秋招|另外|转向|跨界|逃离)")


class PerceptionModule:
    """Agent 感知层：输出结构化仪表盘 PerceptionFrame 驱动后续 Planning & Tools。"""

    def perceive(
        self,
        snapshot: StorySnapshot,
        slice_pool: SlicePoolManager,
        *,
        player_action_label: str | None = None,
        chosen_slice: BodySliceCapsule | None = None,
        is_custom_input: bool = False,
        max_steps: int = 5,
    ) -> PerceptionFrame:
        action_text = player_action_label or ""

        # 1. 意图与客观状态变更感知
        added_tags: list[str] = list(chosen_slice.added_tags_on_commit) if chosen_slice else []
        removed_tags: list[str] = list(chosen_slice.removed_tags_on_commit) if chosen_slice else []

        if re.search(r"裸辞|提交辞呈|不干了|离职", action_text):
            added_tags.append("已离职")
            removed_tags.extend(["在职状态", "坚守在职"])
        elif re.search(r"骑驴找马|先不走|留在公司|攒钱|低耗能", action_text):
            added_tags.append("在职状态")
            removed_tags.append("已离职")

        if re.search(r"二战|报.*985|死磕真题", action_text):
            added_tags.append("备考推进中")
        elif re.search(r"签三方|回秋招|不考了", action_text):
            added_tags.append("转向求职")
            removed_tags.append("备考推进中")

        if re.search(r"砸进去|租下|招.*骑手|合伙创业", action_text):
            added_tags.append("已启动创业")

        # 判定立场与情绪
        if _BOLD_RE.search(action_text):
            stance: PlayerStance = "bold"
            mood = "破釜沉舟/果断出击"
        elif _ESCAPE_RE.search(action_text):
            stance = "escape"
            mood = "另辟蹊径/及时止损"
        else:
            stance = "steady"
            mood = "审慎权衡/留有余地"

        if is_custom_input and action_text:
            mood = f"自主破局({mood})"

        # 模拟更新后的临时 tags 用于探测余量
        projected_tags = set(snapshot.active_tags)
        for t in removed_tags:
            projected_tags.discard(t)
        for t in added_tags:
            projected_tags.add(t)

        # 2. 叙事节奏与连续压抑度感知
        recent_emotions = list(snapshot.recent_emotions)
        if chosen_slice is not None:
            recent_emotions = (recent_emotions + [chosen_slice.emotional_polarity])[-4:]

        is_monotonous_negative = (
            len(recent_emotions) >= 2
            and recent_emotions[-1] <= -0.28
            and recent_emotions[-2] <= -0.28
        )

        # 动态规划随总步数自适应的水位步长（支撑 3~20 步平滑推进，10 分钟 ≈ 10 回合不提前草率完结）
        base_step = round(0.74 / max(1, max_steps), 3)
        if snapshot.step_count >= max(2, max_steps // 2) and snapshot.current_phase < 0.45:
            phase_step = min(0.24, round(base_step + 0.02, 3))
        elif is_monotonous_negative:
            phase_step = min(0.24, round(base_step + 0.01, 3))
        else:
            phase_step = base_step
        phase_step = max(0.04, min(0.24, phase_step))

        if is_monotonous_negative:
            pacing_directive: PacingDirective = "offer_turning_point"
        elif snapshot.current_phase >= 0.62:
            pacing_directive = "push_climax"
        elif snapshot.step_count >= 1 and recent_emotions and recent_emotions[-1] > 0.2:
            pacing_directive = "escalate_conflict"
        else:
            pacing_directive = "normal"

        # 3. 素材库前方弹药余量感知
        projected_phase = min(1.0, snapshot.current_phase + (phase_step if player_action_label else 0.0))
        forward_available = slice_pool.inspect_forward_inventory(projected_phase, projected_tags)
        need_bridge_or_refetch = forward_available < 3 and projected_phase < 0.82

        # 4. 终局临界点感知（长篇保护：至少走完接近设定总步数，避免 10 分钟 10 回合故事提前在第 5~9 步收束）
        has_decisive_action = bool(_DECISIVE_END_RE.search(action_text))
        min_protected_steps = max_steps if max_steps >= 5 else max(2, max_steps - 1)
        should_terminate = False
        reason: str | None = None

        if snapshot.step_count >= max_steps:
            should_terminate = True
            reason = f"已完成 {snapshot.step_count} 轮核心推进，因果线已完全成熟，收束进入结局"
        elif snapshot.step_count >= min_protected_steps and (
            projected_phase >= 0.80
            or (has_decisive_action and projected_phase >= 0.65)
        ):
            should_terminate = True
            if has_decisive_action:
                reason = "主角做出了决定命运的终局性行动，核心悬念已落定"
            else:
                reason = f"剧情水位推进至 {projected_phase:.2f} 高潮区，已具备收束条件"

        return PerceptionFrame(
            added_tags=list(dict.fromkeys(added_tags)),
            removed_tags=list(dict.fromkeys(removed_tags)),
            player_stance=stance,
            player_mood=mood,
            recommended_phase_step=phase_step,
            pacing_directive=pacing_directive,
            is_monotonous_negative=is_monotonous_negative,
            forward_available_slices=forward_available,
            need_bridge_or_refetch=need_bridge_or_refetch,
            should_terminate_now=should_terminate,
            termination_reason=reason,
        )
