"""
StoryBlackboard：单局全局共享黑板（Memory 中枢）。
同时负责将引擎内部黑板状态转换为 docs/api-spec.md 对外契约中的 WorldState 与 StageSourceGroup[]。
"""

from __future__ import annotations

from typing import Any
from pydantic import BaseModel, Field

from app.engine.blackboard.slice_pool import SlicePoolManager
from app.engine.protocols import (
    ProtagonistProfile,
    StageSourceGroup,
    StoryIntent,
    WorldState,
    ZhihuPostRef,
    post_ref_to_card,
)
from app.engine.schemas.blackboard_state import EpisodicStep, StorySnapshot


class StoryBlackboard(BaseModel):
    """单局叙事共享黑板：聚合核心记忆、工作记忆、情景轨迹与三态临时素材库。"""

    model_config = {"arbitrary_types_allowed": True}

    run_id: str
    intent: StoryIntent
    title: str = "未命名岔路口"
    opening_text: str = ""
    kan_shan_greeting: str = ""
    ending_text: str | None = None
    kan_shan_closing: str | None = None

    # 1. 不可变核心记忆 (Core Persona Memory)
    protagonist: ProtagonistProfile | None = None

    # 2. 工作记忆与实时状态快照 (Working Memory)
    current_snapshot: StorySnapshot = Field(default_factory=StorySnapshot)

    # 3. 情景记忆轨迹 (Episodic Memory)
    episodic_log: list[EpisodicStep] = Field(default_factory=list)

    # 4. 原帖映射表（供最终溯源与按需补抓去重）
    raw_posts_map: dict[str, ZhihuPostRef] = Field(default_factory=dict)

    # 5. 三态临时素材库与动态扩编计数
    slice_pool: SlicePoolManager = Field(default_factory=SlicePoolManager)
    dynamic_refetch_count: int = 0
    knowledge_branch_count: int = 0
    retrieval_logs: list[dict[str, Any]] = Field(default_factory=list)
    continuity_audit_logs: list[dict[str, Any]] = Field(default_factory=list)
    user_ask_notes: list[str] = Field(default_factory=list)

    def register_posts(self, posts: list[ZhihuPostRef]) -> list[ZhihuPostRef]:
        """登记新抓取的原帖并过滤掉本局已登记过的重复帖子。"""
        newly_added: list[ZhihuPostRef] = []
        for p in posts:
            if p.content_id not in self.raw_posts_map:
                self.raw_posts_map[p.content_id] = p
                newly_added.append(p)
        return newly_added

    def to_world_state(self) -> WorldState:
        """导出符合 docs/api-spec.md §4.2 的标准 WorldState。"""
        facts = [f"第{e.step_index}步：{e.chosen_label}" for e in self.episodic_log]
        for note in self.user_ask_notes:
            facts.append(f"玩家补充意图：{note}")
        # 从状态标签中区分线索/关系摘要
        clues = sorted(self.current_snapshot.active_tags)
        return WorldState(
            protagonist=self.protagonist,
            established_facts=facts,
            relationships=[],
            inventory_or_clues=clues,
            summary_so_far=self.current_snapshot.summary_so_far,
        )

    def to_stage_source_groups(self) -> list[StageSourceGroup]:
        """汇总本局实际 COMMITTED 切片对应的真实知乎原帖溯源分组。"""
        groups: list[StageSourceGroup] = []
        for step in self.episodic_log:
            cards = []
            if step.source_post_id and step.source_post_id in self.raw_posts_map:
                cards.append(post_ref_to_card(self.raw_posts_map[step.source_post_id]))
            groups.append(
                StageSourceGroup(
                    stage_index=step.step_index,
                    chosen_label=step.chosen_label,
                    posts=cards,
                )
            )
        return groups
