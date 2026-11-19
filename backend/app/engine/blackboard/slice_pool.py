"""
SlicePoolManager：管理临时素材库的入池、水位/前置过滤、暂占 (RESERVE)、提交 (COMMIT) 与剪枝垃圾回收 (GC)。
"""

from __future__ import annotations

from app.engine.schemas.slice_capsule import BodySliceCapsule, HeadSlice, SliceState


class SlicePoolManager:
    """三态临时素材库：AVAILABLE <-> RESERVED -> COMMITTED。"""

    def __init__(
        self,
        head_slices: list[HeadSlice] | None = None,
        body_slices: list[BodySliceCapsule] | None = None,
    ) -> None:
        self._heads: dict[str, HeadSlice] = {}
        self._bodies: dict[str, BodySliceCapsule] = {}
        self.add_slices(head_slices or [], body_slices or [])

    def add_slices(
        self,
        heads: list[HeadSlice],
        bodies: list[BodySliceCapsule],
    ) -> None:
        """开局入池或局内弹药补抓入池（按 slice_id 去重）。"""
        for h in heads:
            self._heads.setdefault(h.slice_id, h)
        for b in bodies:
            self._bodies.setdefault(b.slice_id, b)

    @property
    def head_slices(self) -> list[HeadSlice]:
        return list(self._heads.values())

    @property
    def body_slices(self) -> list[BodySliceCapsule]:
        return list(self._bodies.values())

    def get_slice(self, slice_id: str) -> BodySliceCapsule | None:
        return self._bodies.get(slice_id)

    def query_by_phase_window(
        self,
        min_phase: float,
        max_phase: float,
        exclude_slice_ids: set[str] | None = None,
        auto_widen: bool = True,
    ) -> list[BodySliceCapsule]:
        """
        Tool P1 底层：仅从 AVAILABLE 状态的切片中按进度水位窗口过滤（硬性防跳步/防早熟）。
        若窗口内不足 4 条且 auto_widen=True，自动略微拓宽窗口兜底，但严守不越过早期天花板原则。
        """
        excluded = exclude_slice_ids or set()
        available = [
            s
            for s in self._bodies.values()
            if s.state == SliceState.AVAILABLE and s.slice_id not in excluded
        ]

        matched = [s for s in available if min_phase <= s.phase_score <= max_phase]
        if len(matched) >= 4 or not auto_widen:
            return sorted(matched, key=lambda x: x.phase_score)

        # 微拓宽窗口 (+0.12 / -0.08)，保持水位渐进性
        widened_min = max(0.10, min_phase - 0.08)
        widened_max = min(0.95, max_phase + 0.12)
        matched = [s for s in available if widened_min <= s.phase_score <= widened_max]
        if matched:
            return sorted(matched, key=lambda x: x.phase_score)

        # 极端兜底：从可用池里挑水位最接近目标中点的若干条
        target_mid = (min_phase + max_phase) / 2.0
        return sorted(available, key=lambda x: abs(x.phase_score - target_mid))[:6]

    def filter_by_preconditions(
        self,
        candidates: list[BodySliceCapsule],
        active_tags: set[str],
    ) -> list[BodySliceCapsule]:
        """
        Tool P2 底层：前置状态与互斥标签过滤（防逻辑穿帮与吃书）。
        1. 只要命中任一 incompatible_tags 即硬剔除；
        2. 按 preconditions 与 active_tags 的重合度降序排列。
        """
        valid: list[tuple[int, BodySliceCapsule]] = []
        for s in candidates:
            if any(bad in active_tags for bad in s.incompatible_tags):
                continue
            overlap = sum(1 for req in s.preconditions if req in active_tags)
            valid.append((overlap, s))

        # 若全部因互斥被筛光，放宽互斥仅按水位最稳妥项兜底（不返回空集卡死剧情）
        if not valid and candidates:
            return candidates

        valid.sort(key=lambda item: (-item[0], item[1].phase_score))
        return [item[1] for item in valid]

    def inspect_forward_inventory(
        self,
        current_phase: float,
        active_tags: set[str],
    ) -> int:
        """前方弹药余量探针：统计比当前水位靠后的可用合规切片数量。"""
        min_next = min(0.92, current_phase + 0.08)
        available_forward = [
            s
            for s in self._bodies.values()
            if s.state == SliceState.AVAILABLE and s.phase_score >= min_next
        ]
        viable = [
            s
            for s in available_forward
            if not any(bad in active_tags for bad in s.incompatible_tags)
        ]
        return len(viable)

    def reserve(self, slice_id: str, node_id: str) -> bool:
        """前瞻树扩展节点时暂占切片：AVAILABLE -> RESERVED(node_id)。"""
        s = self._bodies.get(slice_id)
        if not s or s.state != SliceState.AVAILABLE:
            return False
        s.state = SliceState.RESERVED
        s.reserved_by_node_id = node_id
        return True

    def release_reservation(self, slice_id: str, expected_node_id: str | None = None) -> bool:
        """单节点释放暂占（如死胡同回溯替换时使用）。"""
        s = self._bodies.get(slice_id)
        if not s or s.state != SliceState.RESERVED:
            return False
        if expected_node_id is not None and s.reserved_by_node_id != expected_node_id:
            return False
        s.state = SliceState.AVAILABLE
        s.reserved_by_node_id = None
        return True

    def commit(self, slice_id: str, step_index: int) -> BodySliceCapsule | None:
        """玩家真实点击选择该节点：RESERVED / AVAILABLE -> COMMITTED（永久消费）。"""
        s = self._bodies.get(slice_id)
        if not s:
            return None
        s.state = SliceState.COMMITTED
        s.reserved_by_node_id = None
        s.committed_at_step = step_index
        return s

    def recycle_by_nodes(self, pruned_node_ids: set[str]) -> list[str]:
        """
        【核心垃圾回收 (Slice GC)】：
        玩家选中某一分支后，立即将未选中子树占用的 RESERVED 切片释放回 AVAILABLE 池，
        供后续楼层重新抽取使用。
        """
        if not pruned_node_ids:
            return []
        recycled_ids: list[str] = []
        for s in self._bodies.values():
            if s.state == SliceState.RESERVED and s.reserved_by_node_id in pruned_node_ids:
                s.state = SliceState.AVAILABLE
                s.reserved_by_node_id = None
                recycled_ids.append(s.slice_id)
        return recycled_ids

    def list_committed_slices(self) -> list[BodySliceCapsule]:
        committed = [s for s in self._bodies.values() if s.state == SliceState.COMMITTED]
        return sorted(committed, key=lambda x: x.committed_at_step or 0)

    def stats(self) -> dict[str, int]:
        counts = {
            "total_heads": len(self._heads),
            "total_bodies": len(self._bodies),
            "available": 0,
            "reserved": 0,
            "committed": 0,
            "zhihu_bodies": 0,
            "agent_knowledge_bodies": 0,
        }
        for s in self._bodies.values():
            counts[s.state.value] += 1
            if s.source_kind == "agent_knowledge":
                counts["agent_knowledge_bodies"] += 1
            else:
                counts["zhihu_bodies"] += 1
        return counts
