"""切片胶囊（Slice Capsule）与三态生命周期模型。"""

from __future__ import annotations

from enum import Enum
from typing import Literal
from pydantic import BaseModel, Field

SliceRole = Literal["HEAD", "BODY", "TAIL", "NOISE"]
StageType = Literal["initial_attempt", "friction", "crisis", "climax"]
SliceSourceKind = Literal["zhihu", "agent_knowledge"]


class SliceState(str, Enum):
    """临时素材库中切片的三态生命周期。"""

    AVAILABLE = "available"   # 空闲可用（初始入库，或未选分支剪枝回收后回到此态）
    RESERVED = "reserved"     # 被前瞻选择树的某个未来节点暂占
    COMMITTED = "committed"   # 玩家已真实选择并走过，永久消费并计入溯源


class HeadSlice(BaseModel):
    """从知乎帖子开头剥离出的悬念导火索片段，进入开局参考池。"""

    slice_id: str
    source_post_id: str
    author_name: str
    title: str
    url: str
    hook_tension: float = Field(..., ge=0.0, le=1.0, description="开局悬念张力评分")
    initial_tags: list[str] = Field(default_factory=list, description="开局确立的初始状态标签")
    opening_scene: str = Field(..., description="提取后的开局处境描述")
    raw_excerpt: str = Field(..., description="原帖开局片段原文")


class BodySliceCapsule(BaseModel):
    """去除开头与结尾后，按发展进程与转折点切分出的中间过程切片胶囊。"""

    slice_id: str
    source_post_id: str
    author_name: str
    title: str
    url: str

    phase_score: float = Field(..., ge=0.10, le=0.95, description="原帖发展进程水位 (0.10~0.95)")
    stage_type: StageType = Field(..., description="片段戏剧位置: initial_attempt|friction|crisis|climax")
    preconditions: list[str] = Field(default_factory=list, description="触发所需的客观状态标签")
    incompatible_tags: list[str] = Field(default_factory=list, description="互斥状态标签，命中任一即不可选")
    added_tags_on_commit: list[str] = Field(default_factory=list, description="选用该切片后新增的状态标签")
    removed_tags_on_commit: list[str] = Field(default_factory=list, description="选用该切片后消除的状态标签")

    cause_action: str = Field(..., description="前半截：引发该片段的触发动作（用于转化给玩家的选项）")
    turning_point: str = Field(..., description="后半截：核心冲突与转折结果")
    vivid_details: str = Field(..., description="完整保留原帖 350~700 字原汁原味叙事、口语台词与具体数字细节（严禁洗稿浓缩）")
    emotional_polarity: float = Field(0.0, ge=-1.0, le=1.0, description="情绪极性: -1.0极度压抑 ~ +1.0明显转机")

    # 素材来源标识：知乎原帖切片 vs Agent 基于已生成剧情的知识推演分叉
    source_kind: SliceSourceKind = "zhihu"
    generation_rationale: str | None = None

    # 运行时三态管理字段
    state: SliceState = SliceState.AVAILABLE
    reserved_by_node_id: str | None = None
    committed_at_step: int | None = None
