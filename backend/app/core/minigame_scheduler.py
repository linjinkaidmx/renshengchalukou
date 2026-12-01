"""基于故事体量与叙事重要度的小游戏调度器。

目标：
1. 在整局约 1/2 的非首幕、非结局回合插入过场小游戏（约每 2 幕一次，第 2～3 幕即首遇）；
2. 优先落在转折（turn）、高潮（climax）及全局反转（twist）等重要节点，同时在全局节奏上均匀分布；
3. 保证相邻两次小游戏至少间隔 2 个回合（绝不连续触发），并在计划节点缺少关键选择时顺延补位。
"""
from __future__ import annotations

from .models import BudgetPlan, StoryRun

_STAGE_WEIGHT: dict[str, float] = {
    "intro": 0.0,
    "development": 1.0,
    "turn": 2.2,
    "climax": 3.2,
}
_ROLE_WEIGHT: dict[str, float] = {
    "twist": 2.5,
}
_ANCHOR_PENALTY = 1.6
_GAP_PENALTY = 0.8


def plan_minigame_depths(budget: BudgetPlan) -> tuple[int, ...]:
    """为整局故事规划建议挂载小游戏的节点深度（升序，不含首幕 0 与结局 >= target_nodes）。"""
    n = max(0, int(budget.target_nodes))
    if n <= 1:
        return ()

    candidates = list(range(1, n))
    k = max(1, min(len(candidates), n // 2))
    anchors = (
        [1.0 + i * (n - 2) / (k - 1) for i in range(k)]
        if k > 1
        else [(n - 1) * 0.65]
    )
    min_gap = 2 if (2 * k - 1) <= len(candidates) else 1
    ideal_gap = (n - 2) / (k - 1) if k > 1 else float(n - 1)

    imp = {
        d: _STAGE_WEIGHT.get(budget.stage_for_depth(d), 0.0)
        + _ROLE_WEIGHT.get(budget.structure_role_for_depth(d), 0.0)
        for d in candidates
    }

    # dp[i][d] = (rank_key, raw_score, prev_d)
    dp: list[dict[int, tuple[tuple[float, float, float, int], float, int]]] = [
        {} for _ in range(k)
    ]
    for d in candidates:
        score = imp[d] - _ANCHOR_PENALTY * abs(d - anchors[0])
        rank_key = (round(score, 9), imp[d], -abs(d - anchors[0]), d)
        dp[0][d] = (rank_key, score, -1)

    for i in range(1, k):
        for d in candidates:
            slot_score = imp[d] - _ANCHOR_PENALTY * abs(d - anchors[i])
            best_entry: tuple[tuple[float, float, float, int], float, int] | None = None
            for prev_d, (_, prev_score, _) in dp[i - 1].items():
                if d - prev_d < min_gap:
                    continue
                total = prev_score + slot_score - _GAP_PENALTY * abs((d - prev_d) - ideal_gap)
                rank_key = (round(total, 9), imp[d], -abs(d - anchors[i]), d)
                if best_entry is None or rank_key > best_entry[0]:
                    best_entry = (rank_key, total, prev_d)
            if best_entry is not None:
                dp[i][d] = best_entry

    if not dp[k - 1]:
        return ()

    last_d = max(dp[k - 1], key=lambda d: dp[k - 1][d][0])
    chosen: list[int] = []
    cur = last_d
    for i in range(k - 1, -1, -1):
        chosen.append(cur)
        cur = dp[i][cur][2]
    chosen.reverse()
    return tuple(chosen)


def collect_path_minigames(
    run: StoryRun, parent_node_id: str
) -> tuple[tuple[int, ...], tuple[str, ...]]:
    """收集从根节点到 parent_node_id 的路径上已挂载过小游戏的深度（升序）和去重游戏类型。"""
    depths: list[int] = []
    used_types: list[str] = []
    for nid in run.tree.path_to(parent_node_id):
        ancestor = run.tree.nodes.get(nid)
        if ancestor is None:
            continue
        node_types = [c.minigame.type for c in ancestor.choices if c.minigame is not None]
        if node_types:
            depths.append(ancestor.depth)
            used_types.extend(node_types)
    return tuple(sorted(set(depths))), tuple(dict.fromkeys(used_types))


def should_attach_minigame(
    run: StoryRun,
    parent_node_id: str,
    next_depth: int,
) -> tuple[bool, tuple[str, ...]]:
    """判断 next_depth 的新节点是否应当挂载过场小游戏，并返回路径上已使用的游戏类型。"""
    if not run.enable_minigames or next_depth <= 0 or next_depth >= run.budget.target_nodes:
        return False, ()

    planned = plan_minigame_depths(run.budget)
    if not planned:
        return False, ()

    attached_depths, used_types = collect_path_minigames(run, parent_node_id)
    if len(attached_depths) >= len(planned):
        return False, used_types

    if attached_depths and next_depth - attached_depths[-1] < 2:
        return False, used_types

    due_count = sum(1 for d in planned if d <= next_depth)
    should_attach = (next_depth in planned) or (len(attached_depths) < due_count)
    return should_attach, used_types
