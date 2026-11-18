"""
AgentToolbox（确定性工具箱 · Tool Use）：
供 DirectorAgent 按顺序调用的多层漏斗工具链：
- Tool P1: query_phase_window (硬性水位窗口锁，防止开头出现近似结尾的切片)
- Tool P2: filter_preconditions (前置条件与互斥标签校验，防止逻辑穿帮)
- Tool P3: check_forward_viability (前瞻两步可达性探针，避免选出死胡同)
- Tool P4: diversify_top3 (按激进/求稳/转向三向张力选出分化度最高的 Top 3)
"""

from __future__ import annotations

import re
from typing import Any

from app.engine.blackboard.slice_pool import SlicePoolManager
from app.engine.schemas.blackboard_state import PacingDirective, StorySnapshot
from app.engine.schemas.slice_capsule import BodySliceCapsule
from app.engine.schemas.tree_node import TensionType

_BOLD_ACTION_RE = re.compile(r"辞|砸|全|赌|拼|冲|拒|摊牌|死磕|退|辞去")
_STEADY_ACTION_RE = re.compile(r"稳|留|攒|算|先|等|试|租|记账|复习|基础")
_TWIST_ACTION_RE = re.compile(r"换|转|改|副业|意外|发现|突然|朋友|联系|调剂|跨")


class AgentToolbox:
    """向 DirectorAgent 暴露的确定性过滤与前瞻探针工具集。"""

    def __init__(self, slice_pool: SlicePoolManager) -> None:
        self.slice_pool = slice_pool

    @staticmethod
    def get_tool_definitions() -> list[dict[str, Any]]:
        """导出标准 OpenAI Function-Calling 工具描述，供需要大模型自主规划调用时使用。"""
        return [
            {
                "type": "function",
                "function": {
                    "name": "query_phase_window",
                    "description": "按当前故事进程水位检索处于合理进度窗口内的可用知乎中间切片，严禁越级抽取结尾切片。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "current_phase": {"type": "number"},
                            "step_delta": {"type": "number"},
                            "window_width": {"type": "number"},
                        },
                        "required": ["current_phase", "step_delta"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "filter_preconditions",
                    "description": "校验候选切片的前置条件与互斥标签，剔除与主角当前处境冲突的切片。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "candidate_ids": {"type": "array", "items": {"type": "string"}},
                            "active_tags": {"type": "array", "items": {"type": "string"}},
                        },
                        "required": ["candidate_ids", "active_tags"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "check_forward_viability",
                    "description": "前瞻探针：检查选定某切片后，后续水位是否仍有可承接的切片，防止走入死胡同。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "candidate_slice_id": {"type": "string"},
                        },
                        "required": ["candidate_slice_id"],
                    },
                },
            },
        ]

    def tool_query_phase_window(
        self,
        current_phase: float,
        step_delta: float = 0.12,
        window_width: float = 0.35,
        exclude_slice_ids: set[str] | None = None,
    ) -> list[BodySliceCapsule]:
        """Tool P1：水位窗口硬锁。保持阶段渐进感，严禁早期阶段跳步抽取结尾级切片。"""
        min_phase = max(0.10, round(current_phase + 0.02, 2))
        max_phase = min(0.95, round(current_phase + step_delta + window_width, 2))
        # 严格限制：故事初期（current_phase < 0.25）绝对禁止选出 phase_score >= 0.68 的切片
        slices = self.slice_pool.query_by_phase_window(
            min_phase=min_phase,
            max_phase=max_phase,
            exclude_slice_ids=exclude_slice_ids,
            auto_widen=True,
        )
        if current_phase < 0.25:
            early_guarded = [s for s in slices if s.phase_score < 0.68]
            if early_guarded:
                return early_guarded
        return slices

    def tool_filter_preconditions(
        self,
        candidates: list[BodySliceCapsule],
        active_tags: set[str],
        exclude_post_ids: list[str] | None = None,
    ) -> list[BodySliceCapsule]:
        """Tool P2：前置状态过滤 + 同路径优先去重。"""
        filtered = self.slice_pool.filter_by_preconditions(candidates, active_tags)
        if not exclude_post_ids:
            return filtered

        used_posts = set(exclude_post_ids)
        fresh_posts = [s for s in filtered if s.source_post_id not in used_posts]
        reused_posts = [s for s in filtered if s.source_post_id in used_posts]
        # 优先排布来自尚未引用过的新知乎原帖的切片，保证素材多样性
        return fresh_posts + reused_posts

    def tool_check_forward_viability(
        self,
        candidate_slice: BodySliceCapsule,
        snapshot: StorySnapshot,
        step_delta: float = 0.18,
    ) -> bool:
        """
        Tool P3：前瞻可达性探针。
        模拟选中 candidate_slice 后，如果尚未接近结局水位 (>= 0.72)，后续是否还有至少 1 条合规切片可承接。
        """
        next_phase = min(1.0, max(snapshot.current_phase + step_delta, candidate_slice.phase_score))
        if next_phase >= 0.72 or snapshot.step_count >= 2:
            return True

        sim_tags = set(snapshot.active_tags)
        for t in candidate_slice.removed_tags_on_commit:
            sim_tags.discard(t)
        for t in candidate_slice.added_tags_on_commit:
            sim_tags.add(t)

        remaining = [
            s
            for s in self.slice_pool.body_slices
            if s.slice_id != candidate_slice.slice_id
            and s.state.value == "available"
            and s.phase_score >= next_phase - 0.05
            and not any(bad in sim_tags for bad in s.incompatible_tags)
        ]
        return len(remaining) >= 1

    def tool_diversify_top3(
        self,
        viable_slices: list[BodySliceCapsule],
        pacing_directive: PacingDirective = "normal",
        rejected_ids: set[str] | None = None,
        count: int = 3,
    ) -> list[tuple[TensionType, BodySliceCapsule]]:
        """
        Tool P4：从通过校验的候选集中挑选 3 条走向分化、且尽可能来自不同知乎原帖的 Top 3 切片。
        如果感知器发出 offer_turning_point 指令，优先保证至少入选一条正向转机切片。
        """
        rejected = rejected_ids or set()
        pool = [s for s in viable_slices if s.slice_id not in rejected]
        if not pool:
            pool = list(viable_slices)
        if not pool:
            return []

        picked: list[tuple[TensionType, BodySliceCapsule]] = []
        used_slice_ids: set[str] = set()
        used_post_ids: set[str] = set()

        def pick_for_slot(slot: TensionType, scorer) -> BodySliceCapsule | None:
            # 第一优先：未用过的帖子 + 匹配该张力槽位
            candidates = [s for s in pool if s.slice_id not in used_slice_ids]
            if not candidates:
                return None
            candidates.sort(
                key=lambda s: (
                    0 if s.source_post_id not in used_post_ids else 1,
                    -scorer(s),
                    s.phase_score,
                )
            )
            chosen = candidates[0]
            used_slice_ids.add(chosen.slice_id)
            used_post_ids.add(chosen.source_post_id)
            return chosen

        def bold_score(s: BodySliceCapsule) -> float:
            text = f"{s.cause_action} {s.turning_point}"
            score = len(_BOLD_ACTION_RE.findall(text)) * 2.0
            if s.stage_type in ("crisis", "climax"):
                score += 1.0
            return score

        def steady_score(s: BodySliceCapsule) -> float:
            text = f"{s.cause_action} {s.turning_point}"
            score = len(_STEADY_ACTION_RE.findall(text)) * 2.0
            if s.emotional_polarity > -0.2:
                score += 1.0
            return score

        def twist_score(s: BodySliceCapsule) -> float:
            text = f"{s.cause_action} {s.turning_point}"
            score = len(_TWIST_ACTION_RE.findall(text)) * 2.0
            if pacing_directive == "offer_turning_point" and s.emotional_polarity > 0:
                score += 5.0
            return score

        slots: list[tuple[TensionType, Any]] = [
            ("bold", bold_score),
            ("steady", steady_score),
            ("twist", twist_score),
        ]
        for tension, scorer in slots[:count]:
            chosen = pick_for_slot(tension, scorer)
            if chosen is not None:
                picked.append((tension, chosen))

        return picked
