"""2 层滑动前瞻选择树节点模型。"""

from __future__ import annotations

from enum import Enum
from typing import Literal
from pydantic import BaseModel, Field

from app.engine.schemas.blackboard_state import PerceptionFrame, StorySnapshot
from app.engine.schemas.slice_capsule import SliceSourceKind

TensionType = Literal["bold", "steady", "twist"]


class NodeRolloutStatus(str, Enum):
    PENDING = "pending"
    EXPANDING = "expanding"
    READY = "ready"
    FAILED = "failed"
    PRUNED = "pruned"


class LookaheadNode(BaseModel):
    """前瞻选择树上的单个决策节点（携带预绑定切片与分支独立状态快照）。"""

    node_id: str
    parent_id: str | None = None
    depth_from_root: int = 0

    choice_id: str = "root"  # "root" | "c1" | "c2" | "c3" | "custom"
    choice_label: str = ""
    choice_hint: str | None = None
    tension_type: TensionType = "steady"
    bound_slice_id: str | None = None
    source_kind: SliceSourceKind = "zhihu"

    snapshot: StorySnapshot = Field(default_factory=StorySnapshot)
    perception: PerceptionFrame | None = None

    # Depth=1 节点会提前在后台由 NarratorAgent 预写正文，实现点击 0 延迟吐字
    pregenerated_narrative: str | None = None
    kan_shan_comment: str | None = None
    pregenerated_ask_request: dict | None = None

    is_ending_node: bool = False
    ending_reason: str | None = None

    status: NodeRolloutStatus = NodeRolloutStatus.PENDING
    children: list["LookaheadNode"] = Field(default_factory=list)

    def collect_descendant_ids(self, include_self: bool = True) -> set[str]:
        """递归收集子树中全部 node_id，用于任务取消与切片垃圾回收 (GC)。"""
        ids: set[str] = {self.node_id} if include_self else set()
        for child in self.children:
            ids.update(child.collect_descendant_ids(include_self=True))
        return ids

    def mark_pruned_recursive(self) -> None:
        """将当前子树全部节点标记为已剪枝。"""
        self.status = NodeRolloutStatus.PRUNED
        for child in self.children:
            child.mark_pruned_recursive()

    def refresh_depths(self, base_depth: int = 0) -> None:
        """当树根向下滑动晋升后，重新校准所有存活子节点的相对深度。"""
        self.depth_from_root = base_depth
        for child in self.children:
            child.refresh_depths(base_depth + 1)
