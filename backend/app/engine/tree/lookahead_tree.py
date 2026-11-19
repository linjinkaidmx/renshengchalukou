"""
LookaheadTreeManager：维护当前前瞻选择树的根节点、全节点索引与后台异步推演任务池。
"""

from __future__ import annotations

import asyncio
from typing import Any

from app.engine.schemas.tree_node import LookaheadNode, NodeRolloutStatus


class LookaheadTreeManager:
    """管理单局前瞻博弈树 (Depth=0 根 -> Depth=1 选项 -> Depth=2 预演)。"""

    def __init__(self, root: LookaheadNode) -> None:
        self.current_root: LookaheadNode = root
        self.nodes_by_id: dict[str, LookaheadNode] = {}
        self.branch_tasks: dict[str, asyncio.Task[Any]] = {}
        self.narrative_tasks: dict[str, asyncio.Task[Any]] = {}
        self.pool_lock = asyncio.Lock()
        self.refetch_lock = asyncio.Lock()
        self.register_subtree(root)

    def register_node(self, node: LookaheadNode) -> None:
        self.nodes_by_id[node.node_id] = node

    def register_subtree(self, node: LookaheadNode) -> None:
        self.register_node(node)
        for child in node.children:
            self.register_subtree(child)

    def register_task(self, node_id: str, task: asyncio.Task[Any]) -> None:
        old = self.branch_tasks.get(node_id)
        if old and not old.done():
            old.cancel()
        self.branch_tasks[node_id] = task

    def register_narrative_task(self, node_id: str, task: asyncio.Task[Any]) -> None:
        old = self.narrative_tasks.get(node_id)
        if old and not old.done():
            old.cancel()
        self.narrative_tasks[node_id] = task

    async def cancel_narrative_tasks_for_nodes(self, node_ids: set[str]) -> int:
        """取消指定节点后台仍在运行的正文预生成协程。"""
        cancelled = 0
        tasks_to_await: list[asyncio.Task[Any]] = []
        for nid in node_ids:
            task = self.narrative_tasks.pop(nid, None)
            if task and not task.done():
                task.cancel()
                tasks_to_await.append(task)
                cancelled += 1
        if tasks_to_await:
            await asyncio.gather(*tasks_to_await, return_exceptions=True)
        return cancelled

    async def cancel_tasks_for_nodes(self, node_ids: set[str]) -> int:
        """立即取消废弃子树上仍在后台运行的所有推演与正文预生成协程。"""
        cancelled = 0
        tasks_to_await: list[asyncio.Task[Any]] = []
        for nid in node_ids:
            for task_map in (self.branch_tasks, self.narrative_tasks):
                task = task_map.pop(nid, None)
                if task and not task.done():
                    task.cancel()
                    tasks_to_await.append(task)
                    cancelled += 1
        if tasks_to_await:
            await asyncio.gather(*tasks_to_await, return_exceptions=True)
        return cancelled

    async def wait_for_narrative(self, node_id: str) -> None:
        """若指定节点的正文预生成协程仍在途中，等待其完成。"""
        task = self.narrative_tasks.get(node_id)
        if task and not task.done():
            await asyncio.gather(task, return_exceptions=True)

    async def wait_for_subtree_tasks(self) -> None:
        """等待当前所有存活树枝的后台预演与正文预生成协程完成（供测试验证或需要同步等待时使用）。"""
        while True:
            pending = [
                t
                for t in (*self.branch_tasks.values(), *self.narrative_tasks.values())
                if not t.done()
            ]
            if not pending:
                break
            await asyncio.gather(*pending, return_exceptions=True)

    def find_child_by_choice_id(self, choice_id: str) -> LookaheadNode | None:
        for child in self.current_root.children:
            if child.choice_id == choice_id and child.status != NodeRolloutStatus.PRUNED:
                return child
        return None

    def dump_tree_summary(self) -> dict[str, Any]:
        """导出前瞻选择树结构快照，便于可视化调试与观测剪枝效果。"""

        def serialize(node: LookaheadNode) -> dict[str, Any]:
            return {
                "node_id": node.node_id,
                "depth": node.depth_from_root,
                "choice_id": node.choice_id,
                "choice_label": node.choice_label,
                "tension_type": node.tension_type,
                "bound_slice_id": node.bound_slice_id,
                "source_kind": node.source_kind,
                "phase": node.snapshot.current_phase,
                "has_pregenerated_narrative": bool(node.pregenerated_narrative),
                "is_ending_node": node.is_ending_node,
                "status": node.status.value,
                "children": [serialize(c) for c in node.children],
            }

        return serialize(self.current_root)
