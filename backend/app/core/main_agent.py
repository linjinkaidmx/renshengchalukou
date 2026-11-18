"""主 Agent 中枢（蓝图 §2~§6）：唯一持有全局状态，调度两个无状态工具 Agent。

四样全局状态：Intent / 因果账本三表 / 体量规划 / 故事树。
运行时序：定 Intent -> 开局铺 N 层 -> 用户选择 -> 子树批量补一层 ->
          账本写回 -> 结局判定（每轮）。
"""

from __future__ import annotations

import uuid
from typing import Any

from .compose_agent import compose_step
from .models import (
    BudgetPlan,
    Choice,
    CompositionDirective,
    EventRecord,
    Intent,
    Ledger,
    PersonRecord,
    RetrievalDirective,
    RunStatus,
    SearchResult,
    StageKind,
    StoryNode,
    StoryRun,
    StoryTree,
    TimelineRecord,
)
from .search_agent import search_materials


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


class MainAgent:
    """主 Agent：无 Web 框架依赖，可被路由层或测试直接调用。"""

    # ---------------- 建局 / Intent ----------------

    def create_run(
        self,
        intent: Intent,
        *,
        entry_mode: str = "guided",
        user_id: str | None = None,
        anon_token: str | None = None,
    ) -> StoryRun:
        run_id = _new_id("run")
        budget = BudgetPlan.from_duration(intent.duration_estimate)
        run = StoryRun(
            run_id=run_id,
            entry_mode=entry_mode,
            user_id=user_id,
            anon_token=anon_token,
            title=intent.theme[:24] or "一段人生岔路口",
            intent=intent,
            budget=budget,
            status="opening",
        )
        run.tree = StoryTree(run_id=run_id, depth_limit=3)
        return run

    def set_intent(self, run: StoryRun, intent: Intent) -> None:
        run.intent = intent
        run.budget = BudgetPlan.from_duration(intent.duration_estimate)
        run.updated_at = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)

    # ---------------- 开局锚定：浇死身份承重墙 ----------------

    def _anchor_opening(self, run: StoryRun) -> None:
        """开局定死性别/身份锚/世界观/人称；之后写正文只注入，不参与选片。"""
        assert run.intent is not None
        intent = run.intent
        hint = intent.protagonist_hint or {}
        anchor = run.ledger.anchor
        anchor.protagonist_name = hint.get("name") or "林舟"
        anchor.gender = hint.get("gender") or self._infer_gender(intent.theme)
        anchor.age = hint.get("age") or "26岁"
        anchor.background = hint.get("background") or ""
        anchor.identity = hint.get("identity") or ""
        anchor.world = intent.world
        anchor.person = "second"
        anchor.factual_source_only = True
        if not run.ledger.persons:
            run.ledger.persons.append(PersonRecord(
                person_id="p-protagonist",
                name=anchor.protagonist_name,
                role="主角",
                gender=anchor.gender,
                age=anchor.age,
                background=anchor.background,
                identity=anchor.identity,
                locked=True,
                path_scope="shared",
            ))

    @staticmethod
    def _infer_gender(theme: str) -> str:
        text = theme or ""
        if any(w in text for w in ("她", "女生", "女性")):
            return "女"
        if any(w in text for w in ("他", "男生", "男性")):
            return "男"
        return "不指定"

    # ---------------- 预判关键词：每步基于账本 + 体量阶段生成 ----------------

    def build_search_hint(
        self, run: StoryRun, choice: Choice | None = None, node: StoryNode | None = None
    ) -> list[str]:
        assert run.intent is not None
        queries: list[str] = []
        if choice and choice.search_hint:
            queries.append(choice.search_hint)
        if node:
            for c in node.choices[:2]:
                if c.search_hint:
                    queries.append(c.search_hint)
        theme = run.intent.keywords[0] if run.intent.keywords else run.intent.theme[:10]
        if theme:
            queries.append(f"{theme} 后来怎么样了 亲身经历")
        # 起承转合阶段词
        stage = self._current_stage_kind(run)
        stage_word = {
            "intro": "开始", "development": "过程", "turn": "转折",
            "climax": "结果", "ending": "后来",
        }[stage]
        queries.append(f"{theme} {stage_word} 真实经历")
        seen: set[str] = set()
        out = []
        for q in queries:
            if q and q not in seen:
                seen.add(q)
                out.append(q)
        return out[:4]

    def _walked_count(self, run: StoryRun) -> int:
        """用户走过的节点数 = 从根到当前节点的路径长度（不是全树预生成节点数）。"""
        return len(run.tree.path_to(run.tree.current_node_id))

    def _current_stage_kind(self, run: StoryRun) -> StageKind:
        walked = self._walked_count(run)
        quota = run.budget.stage_quota
        cursor = 0
        for kind in ("intro", "development", "turn", "climax", "ending"):
            cursor += quota.get(kind, 0)
            if walked <= cursor:
                return kind
        return "ending"

    def _phase_score(self, run: StoryRun) -> float:
        walked = self._walked_count(run)
        target = max(1, run.budget.target_nodes)
        return round(min(0.95, 0.10 + 0.8 * walked / target), 3)

    # ---------------- 单节点生成：搜索 -> 拼接 ----------------

    async def _grow_one_node(
        self,
        run: StoryRun,
        node_id: str,
        parent_id: str | None,
        depth: int,
        path_id: str,
        *,
        is_opening: bool = False,
        is_ending: bool = False,
        search_hints: list[str] | None = None,
        last_choice_label: str | None = None,
    ) -> StoryNode:
        assert run.intent is not None
        phase = self._phase_score(run)
        stage = self._current_stage_kind(run)
        used = run.ledger.used_source_ids(path_id)

        # 每走一步搜一次，宁可多搜
        search_directive = RetrievalDirective(
            run_id=run.run_id,
            node_id=node_id,
            step_index=depth,
            intent=run.intent,
            ledger_slice=run.ledger.modal_slice(path_id),
            budget_slice={"stage": stage, "phase": phase, "target_nodes": run.budget.target_nodes},
            custom_queries=search_hints or [],
            last_choice_label=last_choice_label,
            exclude_content_ids=list(used),
            count=20 if is_opening else 10,
        )
        result: SearchResult = await search_materials(search_directive)

        compose_directive = CompositionDirective(
            run_id=run.run_id,
            node_id=node_id,
            intent=run.intent,
            ledger_slice=run.ledger.modal_slice(path_id),
            budget_slice={"stage": stage, "phase": phase},
            materials=result.materials,
            step_index=depth,
            stage_kind=stage,
            phase_score=phase,
            is_opening=is_opening,
            is_ending=is_ending,
        )
        node, _ = await compose_step(compose_directive)
        node.parent_id = parent_id
        node.depth = depth
        node.path_id = path_id
        return node

    # ---------------- 开局铺 N 层 ----------------

    async def open_story(self, run: StoryRun) -> StoryNode:
        """开局：浇死身份锚 -> 铺根 + N 层（先根，再逐层）。"""
        assert run.intent is not None
        self._anchor_opening(run)

        root_id = _new_id("node")
        root = await self._grow_one_node(
            run, root_id, None, 0, "root", is_opening=True
        )
        run.tree.root_id = root_id
        run.tree.current_node_id = root_id
        run.tree.add(root)
        self._write_back_ledger(run, root)

        # 铺 N 层：逐层把上一层每个节点的选项各生成一层
        n = run.tree.depth_limit
        frontier = [root_id]
        for depth in range(1, n + 1):
            next_frontier: list[str] = []
            for pid in frontier:
                parent = run.tree.nodes[pid]
                for choice in parent.choices:
                    child_id = _new_id("node")
                    child_path = f"{parent.path_id}/{choice.choice_id}"
                    hints = self.build_search_hint(run, choice, parent)
                    child = await self._grow_one_node(
                        run, child_id, pid, depth, child_path,
                        search_hints=hints, last_choice_label=choice.label,
                    )
                    run.tree.add(child)
                    self._write_back_ledger(run, child)
                    next_frontier.append(child_id)
            frontier = next_frontier

        run.status = "running"
        return root

    # ---------------- 用户选择 -> 子树批量补一层 ----------------

    async def choose(
        self, run: StoryRun, node_id: str, choice_id: str
    ) -> StoryNode:
        node = run.tree.nodes.get(node_id)
        if node is None:
            raise KeyError(f"节点不存在: {node_id}")
        choice = next((c for c in node.choices if c.choice_id == choice_id), None)
        if choice is None:
            raise KeyError(f"选项不存在: {choice_id}")

        # 若该分支已存在（开局铺过），直接走；否则即时补一个
        child_id = next(
            (cid for cid in run.tree.children.get(node_id, [])
             if run.tree.nodes[cid].choices and run.tree.nodes[cid].path_id.endswith(choice_id)),
            None,
        )
        if child_id is None:
            child_id = _new_id("node")
            child_path = f"{node.path_id}/{choice_id}"
            child = await self._grow_one_node(
                run, child_id, node_id, node.depth + 1, child_path,
                search_hints=self.build_search_hint(run, choice, node),
                last_choice_label=choice.label,
            )
            run.tree.add(child)
            self._write_back_ledger(run, child)

        run.tree.current_node_id = child_id
        run.tree.freeze_siblings_of(child_id)

        # 子树批量补一层：当前子树最深层所有节点各往下补一层
        await self._extend_frontier(run)

        # 结局判定（每轮检查）
        if self.should_end(run):
            await self.finish(run)

        return run.tree.nodes[child_id]

    async def _extend_frontier(self, run: StoryRun) -> None:
        """以当前节点为根，找子树当前最深层所有节点，各补一层。"""
        leaves = run.tree.deepest_leaves(run.tree.current_node_id)
        for leaf_id in leaves:
            leaf = run.tree.nodes[leaf_id]
            for choice in leaf.choices[: run.budget.branch_per_node]:
                child_id = _new_id("node")
                child_path = f"{leaf.path_id}/{choice.choice_id}"
                child = await self._grow_one_node(
                    run, child_id, leaf_id, leaf.depth + 1, child_path,
                    search_hints=self.build_search_hint(run, choice, leaf),
                    last_choice_label=choice.label,
                )
                run.tree.add(child)
                self._write_back_ledger(run, child)

    # ---------------- 账本写回：写完复核，写三表 ----------------

    def _write_back_ledger(self, run: StoryRun, node: StoryNode) -> None:
        """写完复核：把新坐实的事实登记进三表 + 因果账本（不做选片门禁）。"""
        path = node.path_id
        seq = len(run.ledger.timeline) + 1
        if node.narrative:
            run.ledger.timeline.append(TimelineRecord(
                event_id=_new_id("t"),
                seq=seq,
                node_id=node.node_id,
                description=node.narrative[:60],
                path_scope=path,
            ))
            run.ledger.events.append(EventRecord(
                fact_id=_new_id("f"),
                fact=f"节点 {node.node_id}：{node.narrative[:50]}",
                node_id=node.node_id,
                source_ids=node.source_ids,
                path_scope=path,
            ))
        for sid in node.source_ids:
            if sid and sid not in run.ledger.causality:
                run.ledger.causality.append(f"采用真实素材 {sid} 作为本段的经历依据")

    # ---------------- 结局判定：量 + 质双信号 ----------------

    def should_end(self, run: StoryRun) -> bool:
        walked = self._walked_count(run)
        quantity_ok = walked >= run.budget.ending_node_min
        current = run.tree.nodes.get(run.tree.current_node_id)
        quality_ok = bool(current and current.is_ending)
        stage_ok = self._current_stage_kind(run) == "ending"
        # 量的信号满足 + 到了收束段；或引擎自己判定的结局节点
        return (quantity_ok and stage_ok) or quality_ok

    async def finish(self, run: StoryRun) -> str:
        """生成因果结局 + 汇总本局真实原帖清单。"""
        assert run.intent is not None
        ending_id = _new_id("node")
        ending = await self._grow_one_node(
            run, ending_id, run.tree.current_node_id,
            run.tree.nodes[run.tree.current_node_id].depth + 1,
            f"{run.tree.nodes[run.tree.current_node_id].path_id}/ending",
            is_ending=True,
        )
        run.tree.add(ending)
        run.tree.current_node_id = ending_id
        run.ending_text = ending.narrative
        run.sources = self.collect_sources(run)
        run.status = "completed"
        return ending.narrative

    def collect_sources(self, run: StoryRun) -> list[dict[str, Any]]:
        """本局真实原帖清单（结局附，供溯源）。"""
        seen: set[str] = set()
        out: list[dict[str, Any]] = []
        for node in run.tree.nodes.values():
            for sid in node.source_ids:
                if sid in seen:
                    continue
                seen.add(sid)
                out.append({"source_id": sid, "node_id": node.node_id})
        return out

    # ---------------- 存档视图 ----------------

    def tree_view(self, run: StoryRun) -> dict[str, Any]:
        return {
            "run_id": run.run_id,
            "root_id": run.tree.root_id,
            "current_node_id": run.tree.current_node_id,
            "nodes": {
                nid: {
                    "node_id": n.node_id,
                    "parent_id": n.parent_id,
                    "depth": n.depth,
                    "path_id": n.path_id,
                    "choices": [c.model_dump() for c in n.choices],
                    "is_ending": n.is_ending,
                    "frozen_state": run.tree.frozen.get(nid, "active"),
                }
                for nid, n in run.tree.nodes.items()
            },
        }

    def node_view(self, run: StoryRun, node_id: str) -> dict[str, Any]:
        node = run.tree.nodes.get(node_id)
        if not node:
            return {}
        return {
            **node.model_dump(mode="json"),
            "choices": [c.model_dump() for c in node.choices],
        }
