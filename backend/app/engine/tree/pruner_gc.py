"""
BranchPrunerGC（动态剪枝与切片垃圾回收器）：
当玩家做出某项选择时：
1. 立即停止并取消未选中另外两棵子树的全部后台推演任务；
2. 将未选中子树（含其 Depth+1 与 Depth+2 后代节点）占用的 RESERVED 切片全部回收回 AVAILABLE；
3. 将选中节点所绑定的切片状态置为 COMMITTED（永久消费），并把选中节点晋升为新树根。
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import uuid4

from app.engine.agents.narrator_agent import NarratorAgent
from app.engine.blackboard.story_blackboard import StoryBlackboard
from app.engine.cognition.perception import PerceptionModule
from app.engine.cognition.tools import AgentToolbox
from app.engine.schemas.blackboard_state import EpisodicStep
from app.engine.schemas.slice_capsule import BodySliceCapsule
from app.engine.schemas.tree_node import LookaheadNode, NodeRolloutStatus
from app.engine.tree.lookahead_tree import LookaheadTreeManager


@dataclass
class PruneResult:
    selected_node: LookaheadNode
    committed_slice: BodySliceCapsule | None
    recycled_slice_ids: list[str]
    cancelled_tasks_count: int
    narrative_text: str
    kan_shan_comment: str
    should_end: bool
    ending_reason: str | None


class BranchPrunerGC:
    """实现选择树剪枝、协程任务终止、三态切片回收及自定义输入容错挂载。"""

    def __init__(
        self,
        perception: PerceptionModule | None = None,
        narrator: NarratorAgent | None = None,
    ) -> None:
        self.perception = perception or PerceptionModule()
        self.narrator = narrator or NarratorAgent()

    async def select_branch_and_prune(
        self,
        *,
        tree_manager: LookaheadTreeManager,
        blackboard: StoryBlackboard,
        choice_id: str,
        custom_text: str | None,
        step_index: int,
        max_steps: int = 5,
    ) -> PruneResult:
        current_root = tree_manager.current_root
        is_custom = choice_id == "custom"

        selected_node: LookaheadNode | None = None
        sibling_nodes_to_prune: list[LookaheadNode] = []

        if not is_custom:
            selected_node = tree_manager.find_child_by_choice_id(choice_id)
            if selected_node is None:
                raise ValueError(f"未找到选项 {choice_id}")
            sibling_nodes_to_prune = [
                c for c in current_root.children if c.node_id != selected_node.node_id
            ]
        else:
            # 自由输入分支：先剪枝全部原 3 棵预演子树并回收切片，再用刚释放/可用池动态匹配最贴合的切片
            sibling_nodes_to_prune = list(current_root.children)

        # 1. 收集未选中子树（含全部后代节点）的 node_id
        pruned_ids: set[str] = set()
        for sib in sibling_nodes_to_prune:
            pruned_ids.update(sib.collect_descendant_ids(include_self=True))

        # 2. 立即停止未选子树的后台更新任务并标记剪枝状态
        cancelled = await tree_manager.cancel_tasks_for_nodes(pruned_ids)
        for sib in sibling_nodes_to_prune:
            sib.mark_pruned_recursive()

        # 3. 【核心 GC】回收未选分支占用的全部 RESERVED 切片，放回 AVAILABLE 池
        async with tree_manager.pool_lock:
            recycled_ids = blackboard.slice_pool.recycle_by_nodes(pruned_ids)

            if is_custom:
                selected_node = await self._build_custom_branch_node(
                    parent=current_root,
                    blackboard=blackboard,
                    tree_manager=tree_manager,
                    custom_text=(custom_text or "").strip(),
                    max_steps=max_steps,
                )

            assert selected_node is not None
            # 4. 永久提交被选中节点绑定的切片 (RESERVED -> COMMITTED)
            committed_slice: BodySliceCapsule | None = None
            if selected_node.bound_slice_id:
                committed_slice = blackboard.slice_pool.commit(
                    selected_node.bound_slice_id, step_index
                )

        # 5. 确保正文就绪（预选命中预生成缓存 0 延迟；若后台正在生成则等待其完成；自由输入则实时织入）
        if not is_custom and not selected_node.pregenerated_narrative:
            await tree_manager.wait_for_narrative(selected_node.node_id)

        if selected_node.pregenerated_narrative:
            narrative_text = selected_node.pregenerated_narrative
            kan_shan_comment = (
                selected_node.kan_shan_comment or "这一步走出去，后面的路正慢慢显形。"
            )
        else:
            assert blackboard.protagonist is not None
            narrative_text, kan_shan_comment = await self.narrator.compose_step_narrative(
                protagonist=blackboard.protagonist,
                snapshot_before=current_root.snapshot,
                choice_label=selected_node.choice_label,
                slice_capsule=committed_slice,
                is_custom=is_custom,
            )
            selected_node.pregenerated_narrative = narrative_text
            selected_node.kan_shan_comment = kan_shan_comment

        # 6. 写入全局黑板情景记忆与工作记忆
        blackboard.current_snapshot = selected_node.snapshot
        blackboard.episodic_log.append(
            EpisodicStep(
                step_index=step_index,
                choice_id=choice_id,
                chosen_label=selected_node.choice_label,
                slice_id=committed_slice.slice_id if committed_slice else None,
                source_post_id=(
                    committed_slice.source_post_id
                    if committed_slice and committed_slice.source_kind == "zhihu"
                    else None
                ),
                narrative_text=narrative_text,
                emotional_polarity=committed_slice.emotional_polarity if committed_slice else 0.0,
                phase_after=selected_node.snapshot.current_phase,
            )
        )

        # 7. 将选中节点晋升为新树根，重新校准存活子节点深度（原 Depth=2 自动变成新的 Depth=1）
        selected_node.parent_id = None
        selected_node.refresh_depths(0)
        tree_manager.current_root = selected_node

        # 8. 重新用最新全局状态判定是否触达终局收束节点
        latest_perc = self.perception.perceive(
            selected_node.snapshot,
            blackboard.slice_pool,
            player_action_label=selected_node.choice_label,
            chosen_slice=committed_slice,
            is_custom_input=is_custom,
            max_steps=max_steps,
        )
        should_end = selected_node.is_ending_node or latest_perc.should_terminate_now
        ending_reason = selected_node.ending_reason or latest_perc.termination_reason
        if should_end:
            selected_node.is_ending_node = True
            selected_node.ending_reason = ending_reason

        return PruneResult(
            selected_node=selected_node,
            committed_slice=committed_slice,
            recycled_slice_ids=recycled_ids,
            cancelled_tasks_count=cancelled,
            narrative_text=narrative_text,
            kan_shan_comment=kan_shan_comment,
            should_end=should_end,
            ending_reason=ending_reason,
        )

    async def _build_custom_branch_node(
        self,
        *,
        parent: LookaheadNode,
        blackboard: StoryBlackboard,
        tree_manager: LookaheadTreeManager,
        custom_text: str,
        max_steps: int,
    ) -> LookaheadNode:
        """为玩家自由输入行动动态构建新分支节点，并从回收后的 AVAILABLE 池中匹配最贴合的知乎切片。"""
        perc = self.perception.perceive(
            parent.snapshot,
            blackboard.slice_pool,
            player_action_label=custom_text,
            is_custom_input=True,
            max_steps=max_steps,
        )
        toolbox = AgentToolbox(blackboard.slice_pool)
        candidates = toolbox.tool_query_phase_window(
            parent.snapshot.current_phase,
            perc.recommended_phase_step,
            exclude_slice_ids=set(parent.snapshot.path_slice_ids),
        )

        # 基于自由文本关键词对候选切片打分，优先复用刚释放或匹配度最高的可用切片
        valid = toolbox.tool_filter_preconditions(
            candidates,
            parent.snapshot.active_tags | set(perc.added_tags),
            exclude_post_ids=parent.snapshot.path_post_ids,
        )
        matched_slice: BodySliceCapsule | None = valid[0] if valid else None
        node_id = f"node_custom_{uuid4().hex[:8]}"
        if matched_slice is not None:
            blackboard.slice_pool.reserve(matched_slice.slice_id, node_id)

        next_phase = round(
            min(0.95, parent.snapshot.current_phase + perc.recommended_phase_step),
            2,
        )
        add_tags = list(perc.added_tags) + (
            matched_slice.added_tags_on_commit if matched_slice else []
        )
        rem_tags = list(perc.removed_tags) + (
            matched_slice.removed_tags_on_commit if matched_slice else []
        )
        snapshot = parent.snapshot.clone_with_update(
            next_phase=next_phase,
            add_tags=add_tags,
            remove_tags=rem_tags,
            append_summary=f"自由行动「{custom_text}」",
            emotion=matched_slice.emotional_polarity if matched_slice else 0.0,
            slice_id=matched_slice.slice_id if matched_slice else None,
            post_id=matched_slice.source_post_id if matched_slice else None,
            stance=perc.player_stance,
        )
        post_perc = self.perception.perceive(
            snapshot,
            blackboard.slice_pool,
            player_action_label=custom_text,
            chosen_slice=matched_slice,
            is_custom_input=True,
            max_steps=max_steps,
        )
        node = LookaheadNode(
            node_id=node_id,
            parent_id=None,
            depth_from_root=0,
            choice_id="custom",
            choice_label=custom_text,
            tension_type="twist",
            bound_slice_id=matched_slice.slice_id if matched_slice else None,
            snapshot=snapshot,
            perception=post_perc,
            is_ending_node=post_perc.should_terminate_now,
            ending_reason=post_perc.termination_reason,
            status=NodeRolloutStatus.READY,
        )
        tree_manager.register_node(node)
        return node
