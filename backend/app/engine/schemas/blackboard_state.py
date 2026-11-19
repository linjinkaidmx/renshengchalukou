"""记忆快照、四维感知帧 (PerceptionFrame) 与督导审查结果 (CriticVerdict)。"""

from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field

PlayerStance = Literal["bold", "steady", "escape"]
PacingDirective = Literal["normal", "escalate_conflict", "offer_turning_point", "push_climax"]


class EpisodicStep(BaseModel):
    """情景记忆：记录玩家在当前故事线上真实走过的每一步。"""

    step_index: int
    choice_id: str
    chosen_label: str
    slice_id: str | None = None
    source_post_id: str | None = None
    narrative_text: str
    emotional_polarity: float = 0.0
    phase_after: float = 0.1


class StorySnapshot(BaseModel):
    """树节点携带的路径独立状态快照（支持多条分支独立平行推演）。"""

    current_phase: float = Field(0.10, ge=0.0, le=1.0)
    active_tags: set[str] = Field(default_factory=set)
    summary_so_far: str = ""
    recent_emotions: list[float] = Field(default_factory=list)
    path_slice_ids: list[str] = Field(default_factory=list)
    path_post_ids: list[str] = Field(default_factory=list)
    step_count: int = 0
    stance_history: list[PlayerStance] = Field(default_factory=list)
    # 题材与长篇分页节奏元数据（由开局 / Bridge 注入并跨分支透传，保留默认值以兼容既有单测）
    genre: str = ""
    tone: str = ""
    takeaway: str = ""
    total_stages: int = 10
    pages_per_node: tuple[int, int] = (5, 6)

    def clone_with_update(
        self,
        *,
        next_phase: float,
        add_tags: list[str] | None = None,
        remove_tags: list[str] | None = None,
        append_summary: str = "",
        emotion: float = 0.0,
        slice_id: str | None = None,
        post_id: str | None = None,
        stance: PlayerStance | None = None,
    ) -> "StorySnapshot":
        new_tags = set(self.active_tags)
        for tag in remove_tags or []:
            new_tags.discard(tag)
        for tag in add_tags or []:
            if tag:
                new_tags.add(tag)

        new_summary = self.summary_so_far
        if append_summary:
            new_summary = (new_summary + "\n" + append_summary).strip()
            # 控制记忆长度，保留最关键摘要
            if len(new_summary) > 1200:
                new_summary = new_summary[-1200:]

        new_emotions = (self.recent_emotions + [emotion])[-6:]
        new_slices = list(self.path_slice_ids)
        if slice_id:
            new_slices.append(slice_id)
        new_posts = list(self.path_post_ids)
        if post_id:
            new_posts.append(post_id)
        new_stances = list(self.stance_history)
        if stance:
            new_stances.append(stance)

        return StorySnapshot(
            current_phase=min(1.0, max(0.0, round(next_phase, 3))),
            active_tags=new_tags,
            summary_so_far=new_summary,
            recent_emotions=new_emotions,
            path_slice_ids=new_slices,
            path_post_ids=new_posts,
            step_count=self.step_count + 1,
            stance_history=new_stances,
            genre=self.genre,
            tone=self.tone,
            takeaway=self.takeaway,
            total_stages=self.total_stages,
            pages_per_node=self.pages_per_node,
        )


class PerceptionFrame(BaseModel):
    """PerceptionModule 的结构化四维感知输出。"""

    # 1. 意图与状态感知
    added_tags: list[str] = Field(default_factory=list)
    removed_tags: list[str] = Field(default_factory=list)
    player_stance: PlayerStance = "steady"
    player_mood: str = "平静观察"

    # 2. 叙事节奏与压抑度感知
    recommended_phase_step: float = Field(0.12, ge=0.03, le=0.35)
    pacing_directive: PacingDirective = "normal"
    is_monotonous_negative: bool = False

    # 3. 素材库前方余量感知
    forward_available_slices: int = 0
    need_bridge_or_refetch: bool = False

    # 4. 终局临界点感知
    should_terminate_now: bool = False
    termination_reason: str | None = None


class CriticVerdict(BaseModel):
    """CriticAgent 对候选切片提名的三尺审查结论（Self-Improvement 闭环）。"""

    approved: bool
    issues: list[str] = Field(default_factory=list)
    rejected_slice_ids: list[str] = Field(default_factory=list)
    replacement_suggestions: str | None = None


class PoolSufficiencyAssessment(BaseModel):
    """Agent 对当前临时素材库「余量 + 剧情张力/吸引度」的自主评估结果。"""

    sufficient: bool = True
    reason: Literal["ok", "insufficient_quantity", "low_engagement", "dead_end"] = "ok"
    diagnostic: str = ""
    suggested_queries: list[str] = Field(default_factory=list)
