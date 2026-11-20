"""主 Agent 中枢（蓝图 §2~§6）：唯一持有全局状态，调度两个无状态工具 Agent。

四样全局状态：Intent / 因果账本三表 / 体量规划 / 故事树。
运行时序：定 Intent -> 开局铺 N 层 -> 用户选择 -> 子树批量补一层 ->
          账本写回 -> 结局判定（每轮）。
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any

from .appearance_agent import AppearanceAgent
from .character_registry import CharacterRegistry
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

logger = logging.getLogger("app.core.main")

# 真正接上大模型后，铺层是「一次生成一段正文」，串行会把开局拖到十分钟。
# 同层节点彼此独立（只共享只读的账本切片），并发生成；限流避免打爆上游。
_GROW_CONCURRENCY = 6
_GROW_LIMIT = asyncio.Semaphore(_GROW_CONCURRENCY)

# 滑动窗口：用户停在节点 A 时，A 的三个子节点必须已经写好——
# 否则点选项就要现场等 8~10 秒，体验上等于「每次选择都在加载」。
# 做法：A 一被返回就丢后台生成它的子节点；用户读 30 秒，生成早跑完了。
_TREE_WINDOW = 1


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


class MainAgent:
    """主 Agent：无 Web 框架依赖，可被路由层或测试直接调用。"""

    def __init__(self) -> None:
        # 预生成任务表：node_id -> Task，防止同一个节点被重复补层
        self._pending: dict[str, asyncio.Task[None]] = {}
        self.appearance_agent = AppearanceAgent()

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
        run.tree = StoryTree(run_id=run_id, depth_limit=_TREE_WINDOW)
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
            CharacterRegistry(run.ledger).register(PersonRecord(
                person_id="p-protagonist",
                name=anchor.protagonist_name,
                role="protagonist",
                gender=anchor.gender,
                age=anchor.age,
                background=anchor.background,
                identity=anchor.identity,
                identity_hint=anchor.identity,
                user_description=hint.get("description") or None,
                locked=True,
                path_scope="shared",
                path_scopes=["shared"],
            ), path_id="shared")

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
        extra_exclude: set[str] | None = None,
        previous_node: StoryNode | None = None,
    ) -> StoryNode:
        assert run.intent is not None
        phase = self._phase_score(run)
        stage = self._current_stage_kind(run)
        used = run.ledger.used_source_ids(path_id)
        # 同层兄弟节点已分到的帖子也排除，避免多个分支选项指向同一件事
        excluded = set(used) | set(extra_exclude or set())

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
            exclude_content_ids=list(excluded),
            count=24 if is_opening else 16,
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
            previous_tail=(
                previous_node.narrative[-240:] if previous_node and previous_node.narrative else ""
            ),
            previous_choice=last_choice_label or "",
        )
        node, used_slices = await compose_step(compose_directive)
        node.parent_id = parent_id
        node.depth = depth
        node.path_id = path_id
        # compose_step 返回的第一条切片就是实际写入正文的 primary_slice。
        primary_slice = used_slices[0] if used_slices else None
        node.narrative_source_post_id = primary_slice.source_post_id if primary_slice else None
        node.narrative_source_slice_id = primary_slice.slice_id if primary_slice else None
        node.character_cards = await self.appearance_agent.extract_character_cards(
            node.narrative,
            known_people=run.ledger.person_identity_index(path_id),
            source_node_id=node_id,
            path_id=path_id,
            source_post_id=node.narrative_source_post_id,
            source_slice_id=node.narrative_source_slice_id,
        )
        return node

    async def _grow_guarded(self, *args: Any, **kwargs: Any) -> StoryNode:
        """带并发行限的单节点生成（同层节点并发，避免串行等待）。"""
        async with _GROW_LIMIT:
            return await self._grow_one_node(*args, **kwargs)

    # ---------------- 开局铺 N 层 ----------------

    async def open_story(self, run: StoryRun) -> StoryNode:
        """开局：浇死身份锚 -> 生成根节点 -> 后台铺下一层。

        根节点一写完就返回，用户在读开局的这段时间里，三个子节点在后台生成；
        等他/她点下第一个选项时，下一段已经在树里了（秒开）。
        """
        assert run.intent is not None
        self._anchor_opening(run)
        protagonist = next(
            (p for p in run.ledger.persons if PersonRecord.normalized_role(p.role) == "protagonist"),
            None,
        )
        if protagonist is not None:
            protagonist.appearance = await self.appearance_agent.extract_appearance_profile(
                protagonist.user_description,
                story_context=f"{run.intent.theme} {run.intent.tone} {run.intent.world}",
                allow_ai_default=True,
            )

        root_id = _new_id("node")
        root = await self._grow_one_node(
            run, root_id, None, 0, "root", is_opening=True
        )
        run.tree.root_id = root_id
        run.tree.current_node_id = root_id
        run.tree.add(root)
        protagonist = next(
            (p for p in run.ledger.persons if PersonRecord.normalized_role(p.role) == "protagonist"),
            None,
        )
        if protagonist is not None and not protagonist.first_seen_node:
            protagonist.first_seen_node = root_id
        self._write_back_ledger(run, root)

        run.status = "running"
        self._schedule_extend(run, root_id)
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

        # 若下一段已在树里（后台预生成好了），直接走；没写完就先等后台那一批
        def _find_child() -> str | None:
            return next(
                (cid for cid in run.tree.children.get(node_id, [])
                 if run.tree.nodes[cid].path_id.endswith(choice_id)),
                None,
            )

        child_id = _find_child()
        if child_id is None:
            pending = self._pending.get(node_id)
            if pending is not None and not pending.done():
                try:
                    await pending
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[choose] 预生成失败 node=%s: %s", node_id, exc)
            child_id = _find_child()
        if child_id is None:
            child_id = _new_id("node")
            child_path = f"{node.path_id}/{choice_id}"
            child = await self._grow_one_node(
                run, child_id, node_id, node.depth + 1, child_path,
                search_hints=self.build_search_hint(run, choice, node),
                last_choice_label=choice.label,
                previous_node=node,
            )
            run.tree.add(child)
        else:
            # 预生成节点用的是「铺层那一刻」的素材，可能与已走过的路径撞车，
            # 撞了就重生成这一段，避免连续两段在讲同一件事。
            existing = run.tree.nodes[child_id]
            used_now = run.ledger.used_source_ids(node.path_id)
            if not existing.is_ending and set(existing.source_ids) & used_now:
                rebuilt = await self._grow_one_node(
                    run, child_id, node_id, node.depth + 1, existing.path_id,
                    search_hints=self.build_search_hint(run, choice, node),
                    last_choice_label=choice.label,
                    previous_node=node,
                )
                rebuilt.parent_id = node_id
                run.tree.nodes[child_id] = rebuilt

        run.tree.current_node_id = child_id
        # 只有用户真正走过的节点才进账本（投机铺层的节点不记账）
        self._write_back_ledger(run, run.tree.nodes[child_id])
        run.tree.freeze_siblings_of(child_id)

        # 关键：这里不 await。当前节点一返回，后台就开始写它的三个子节点，
        # 用户读完这段再点选项时，下一段已经躺在树里了。
        self._schedule_extend(run, child_id)

        # 结局判定（每轮检查）
        if self.should_end(run):
            await self.finish(run)

        return run.tree.nodes[child_id]

    def _schedule_extend(self, run: StoryRun, node_id: str) -> asyncio.Task[None] | None:
        """把「给这个节点补下一层」丢到后台（不阻塞响应）。返回复用中的任务。"""
        node = run.tree.nodes.get(node_id)
        if node is None or node.is_ending or not node.choices:
            return None
        if run.tree.children.get(node_id):      # 已有下一层，不重复生成
            return None
        task = self._pending.get(node_id)
        if task is not None and not task.done():
            return task

        task = asyncio.create_task(self._extend_from(run, node_id))
        self._pending[node_id] = task

        def _on_done(t: asyncio.Task[None]) -> None:
            self._pending.pop(node_id, None)
            if t.cancelled():
                return
            exc = t.exception()
            if exc is not None:
                logger.warning("[extend] 预生成失败 node=%s: %s", node_id, exc)

        task.add_done_callback(_on_done)
        return task

    async def _extend_from(self, run: StoryRun, node_id: str) -> None:
        """只给这一个节点的三个选项各生成下一段（并发），不做更深层的预铺。"""
        node = run.tree.nodes.get(node_id)
        if node is None or node.is_ending or not node.choices:
            return
        if run.tree.children.get(node_id):
            return
        exclude = set(node.source_ids)          # 三个子节点之间不撞父节点素材
        jobs: list[tuple[Choice, str, str, list[str]]] = []
        for choice in node.choices[: run.budget.branch_per_node]:
            child_id = _new_id("node")
            jobs.append((
                choice,
                child_id,
                f"{node.path_id}/{choice.choice_id}",
                self.build_search_hint(run, choice, node),
            ))
        if not jobs:
            return
        results = await asyncio.gather(
            *(
                self._grow_guarded(
                    run, cid, node_id, node.depth + 1, cpath,
                    search_hints=hints, last_choice_label=choice.label,
                    extra_exclude=exclude, previous_node=node,
                )
                for choice, cid, cpath, hints in jobs
            ),
            return_exceptions=True,
        )
        for (choice, cid, cpath, _hints), item in zip(jobs, results):
            if isinstance(item, BaseException):
                logger.warning("[extend] 节点生成失败 app_path=%s: %s", cpath, item)
                continue
            run.tree.add(item)

    # ---------------- 账本写回：写完复核，写三表 ----------------

    def _write_back_ledger(self, run: StoryRun, node: StoryNode) -> None:
        """写完复核：把新坐实的事实登记进三表 + 因果账本（不做选片门禁）。

        只在用户真正走过的节点上调用；同一节点重复调用幂等跳过。
        """
        already_written = any(t.node_id == node.node_id for t in run.ledger.timeline)
        path = node.path_id
        if not already_written:
            seq = len([
                t for t in run.ledger.timeline
                if run.ledger.scope_matches(t.path_scope, path)
            ]) + 1
            if node.narrative:
                run.ledger.timeline.append(TimelineRecord(
                    event_id=_new_id("t"),
                    seq=seq,
                    node_id=node.node_id,
                    description=node.narrative[-60:],
                    path_scope=path,
                ))
                run.ledger.events.append(EventRecord(
                    fact_id=_new_id("f"),
                    # 只记「这段停在哪」，不记开头场景——开头场景喂回去会被模型当新素材再抄一遍
                    fact=f"走到第{seq}段时：{node.narrative[-60:]}",
                    node_id=node.node_id,
                    source_ids=node.source_ids,
                    path_scope=path,
                ))
            for sid in node.source_ids:
                if sid and sid not in run.ledger.causality:
                    run.ledger.causality.append(f"采用真实素材 {sid} 作为本段的经历依据")

        # 人物写回与时间线幂等检查分离：已存在 timeline 时也必须补齐人物档案。
        registry = CharacterRegistry(run.ledger)
        for card in node.character_cards:
            card.path_id = card.path_id or path
            card.source_node_id = card.source_node_id or node.node_id
            person = registry.register(card, path_id=path)
            card.character_id = person.person_id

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
        cur_id = run.tree.current_node_id
        # 收束后不再需要「下一步的三个分支」，把还在后台跑的那批掐掉
        pending = self._pending.pop(cur_id, None)
        if pending is not None and not pending.done():
            pending.cancel()
        ending_id = _new_id("node")
        ending = await self._grow_one_node(
            run, ending_id, run.tree.current_node_id,
            run.tree.nodes[run.tree.current_node_id].depth + 1,
            f"{run.tree.nodes[run.tree.current_node_id].path_id}/ending",
            is_ending=True,
            previous_node=run.tree.nodes[run.tree.current_node_id],
        )
        run.tree.add(ending)
        # 结局节点也是玩家实际走过的叙事，配角档案必须一并写回 Ledger。
        self._write_back_ledger(run, ending)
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
