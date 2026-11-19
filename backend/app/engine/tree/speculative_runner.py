"""
SpeculativeRunner（前瞻树后台异步预演器）：
实现「当前层 + 后两层 (2-Ply Lookahead)」的后台生长与跨层回溯反思：
1. Depth=1 节点（即刻给玩家的 3 个选择）：选片审查 + 占坑 (RESERVE) + 并发预生成小说正文；
2. Depth=2 节点（后一层 9 个子节点）：后台异步选片审查 + 占坑骨架推演；
3. 跨层动态规划反思：若某 Depth=1 节点在展开 Depth=2 时提前撞上死胡同，立即触发回溯或标为合理解脱收尾。
"""

from __future__ import annotations

import asyncio
from typing import Awaitable, Callable
from uuid import uuid4

from app.core.pipeline.schemas import (
    CandidateChoiceSpec,
    ContinuityContext,
    TimelineEventRecord,
    ValidationReport,
)
from app.core.pipeline.story_validator_agent import StoryValidatorAgent
from app.engine.agents.critic_agent import CriticAgent
from app.engine.agents.director_agent import DirectorAgent, SliceProposal
from app.engine.agents.narrator_agent import NarratorAgent
from app.engine.blackboard.story_blackboard import StoryBlackboard
from app.engine.cognition.perception import PerceptionModule
from app.engine.cognition.tools import AgentToolbox
from app.engine.schemas.blackboard_state import PerceptionFrame, StorySnapshot
from app.engine.schemas.tree_node import LookaheadNode, NodeRolloutStatus
from app.engine.tree.lookahead_tree import LookaheadTreeManager

RefetchCallback = Callable[
    [StoryBlackboard, StorySnapshot, list[str], str],
    Awaitable[int],
]


class SpeculativeRunner:
    """后台异步向外生长 2 层前瞻选择树（支持高优先级知乎补抓与 Agent 知识分叉续写）。"""

    def __init__(
        self,
        perception: PerceptionModule | None = None,
        director: DirectorAgent | None = None,
        critic: CriticAgent | None = None,
        narrator: NarratorAgent | None = None,
        refetch_callback: RefetchCallback | None = None,
        max_dynamic_refetches: int = 4,
        story_validator: StoryValidatorAgent | None = None,
    ) -> None:
        self.perception = perception or PerceptionModule()
        self.director = director or DirectorAgent()
        self.critic = critic or CriticAgent()
        self.narrator = narrator or NarratorAgent()
        self.refetch_callback = refetch_callback
        self.max_dynamic_refetches = max_dynamic_refetches
        self.story_validator = story_validator or StoryValidatorAgent(self.critic.llm)

    @staticmethod
    def build_continuity_context_from_blackboard(
        blackboard: StoryBlackboard,
        snapshot: StorySnapshot,
        current_narrative: str = "",
    ) -> ContinuityContext:
        past_events: list[TimelineEventRecord] = [
            TimelineEventRecord(
                seq=idx + 1,
                step_index=step.step_index,
                chosen_action=step.chosen_label,
                narrative_excerpt=step.narrative_text[-320:],
            )
            for idx, step in enumerate(blackboard.episodic_log)
        ]
        # 若前瞻树已推进到比 episodic_log 更深的预演节点，把快照摘要补入时间线末尾
        if snapshot.step_count > len(blackboard.episodic_log) and snapshot.summary_so_far:
            past_events.append(
                TimelineEventRecord(
                    seq=len(past_events) + 1,
                    step_index=snapshot.step_count,
                    chosen_action="",
                    narrative_excerpt=snapshot.summary_so_far[-320:],
                )
            )
        protag = blackboard.protagonist
        protag_desc = (
            f"{protag.name}，{protag.gender}，{protag.age}，{protag.background}"
            if protag
            else ""
        )
        effective_narrative = (current_narrative or "").strip()
        if not effective_narrative and blackboard.episodic_log:
            effective_narrative = blackboard.episodic_log[-1].narrative_text
        if not effective_narrative:
            effective_narrative = blackboard.opening_text or snapshot.summary_so_far

        return ContinuityContext(
            protagonist_summary=protag_desc,
            ooc_redlines=[],
            world="realistic",
            genre=snapshot.genre or "realistic",
            step_index=snapshot.step_count,
            total_stages=snapshot.total_stages or 10,
            phase_score=snapshot.current_phase,
            active_tags=set(snapshot.active_tags),
            past_events=past_events,
            past_choices=[step.chosen_label for step in blackboard.episodic_log if step.chosen_label],
            current_narrative=effective_narrative,
            established_facts=[f"第{e.step_index}步：{e.chosen_label}" for e in blackboard.episodic_log],
        )

    async def verify_and_repair_lookahead_children(
        self,
        root: LookaheadNode,
        blackboard: StoryBlackboard,
        current_narrative: str = "",
    ) -> ValidationReport | None:
        """在将选项返回给前端之前，强制校验其与已发生故事的时间线和上下文逻辑关系。"""
        if not root.children:
            return None
        ctx = self.build_continuity_context_from_blackboard(
            blackboard, root.snapshot, current_narrative=current_narrative
        )
        specs = [
            CandidateChoiceSpec(
                choice_id=c.choice_id,
                label=c.choice_label,
                hint=c.choice_hint or "",
                tension=c.tension_type,
                slice_id=c.bound_slice_id,
            )
            for c in root.children
        ]
        repaired_specs, report = await self.story_validator.audit_and_repair_choices(ctx, specs)
        blackboard.continuity_audit_logs.append(
            {
                "node_id": root.node_id,
                "step_index": root.snapshot.step_count,
                **report.model_dump(mode="json"),
            }
        )
        if report.repaired_choice_ids:
            repaired_set = set(report.repaired_choice_ids)
            spec_map = {s.choice_id: s for s in repaired_specs}
            for child in root.children:
                if child.choice_id in repaired_set and child.choice_id in spec_map:
                    sp = spec_map[child.choice_id]
                    child.choice_label = sp.label
                    child.choice_hint = sp.hint
                    child.pregenerated_narrative = None
                    child.pregenerated_ask_request = None
                    child.snapshot.summary_so_far = (
                        root.snapshot.summary_so_far + f"\n选择「{sp.label}」"
                    ).strip()[-1200:]
        return report

    async def expand_to_depth(
        self,
        root: LookaheadNode,
        blackboard: StoryBlackboard,
        tree_manager: LookaheadTreeManager,
        *,
        max_depth: int = 2,
        max_steps: int = 5,
        background_depth2: bool = True,
        background_narratives: bool = False,
    ) -> None:
        """确保从 root 出发向下展开至 max_depth 层（Depth=1 预生成正文，Depth=2 异步骨架预演）。"""
        if max_depth <= 0 or root.is_ending_node or root.status == NodeRolloutStatus.PRUNED:
            return

        # 若该节点刚从 Depth=2 晋升上来且后台展开任务仍在途中，先等待其完成，避免竞态
        inflight = tree_manager.branch_tasks.get(root.node_id)
        if inflight is not None and not inflight.done():
            await asyncio.gather(inflight, return_exceptions=True)

        # 1. 若 root 还没有子节点，先通过 Perception -> Director -> Critic (含补抓/知识分叉) 锁定 Depth=1 子节点
        if not root.children and not root.is_ending_node:
            await self._populate_children(root, blackboard, tree_manager, max_steps=max_steps)

        if root.is_ending_node or not root.children:
            return

        # 2. 若这些子节点目前处于 Depth=1，并发预生成它们的正文（支持后台异步以免阻塞玩家交互）
        if root.depth_from_root == 0:
            if background_narratives:
                self._schedule_narratives_for_children(root, blackboard, tree_manager)
            else:
                await self._pregenerate_narratives_for_children(root, blackboard, tree_manager)

        if max_depth <= 1:
            return

        # 3. 为每个 Depth=1 子节点向下生长 Depth=2 骨架
        async def _expand_child(child: LookaheadNode) -> None:
            if child.status == NodeRolloutStatus.PRUNED or child.is_ending_node:
                return
            if not child.children:
                await self._populate_children(child, blackboard, tree_manager, max_steps=max_steps)
                # 跨层动态规划反思：如果一个未到收束水位的 Depth=1 节点竟然衍生不出任何 Depth=2 节点，
                # 尝试通过补抓或 Agent 知识分叉恢复通道
                if (
                    not child.children
                    and not child.is_ending_node
                    and child.snapshot.current_phase < 0.72
                ):
                    await self._reflect_and_recover_dead_end(
                        parent=root,
                        dead_child=child,
                        blackboard=blackboard,
                        tree_manager=tree_manager,
                        max_steps=max_steps,
                    )

        if background_depth2:
            for child in root.children:
                if child.node_id not in tree_manager.branch_tasks or tree_manager.branch_tasks[child.node_id].done():
                    task = asyncio.create_task(_expand_child(child))
                    tree_manager.register_task(child.node_id, task)
        else:
            await asyncio.gather(*(_expand_child(c) for c in root.children))

    async def _run_director_critic_round_unlocked(
        self,
        parent: LookaheadNode,
        snapshot: StorySnapshot,
        perc: PerceptionFrame,
        blackboard: StoryBlackboard,
        tree_manager: LookaheadTreeManager,
        tentative_ids: set[str],
    ) -> list[SliceProposal]:
        """
        在释放 pool_lock 的前提下执行 Director 润色 -> Critic 审查博弈：
        仅在纯内存选片/更换暂占切片时短暂持有 pool_lock，绝不阻塞并发节点的 LLM 请求。
        """
        rejected_ids: set[str] = set()
        feedback: str | None = None
        approved_proposals: list[SliceProposal] = []

        for attempt in range(2):
            if parent.status == NodeRolloutStatus.PRUNED:
                return []

            async with tree_manager.pool_lock:
                if parent.status == NodeRolloutStatus.PRUNED:
                    return []
                # 重试或首轮前确保干净选片与暂占，避免同层并发分支撞片
                for sid in list(tentative_ids):
                    blackboard.slice_pool.release_reservation(sid, parent.node_id)
                tentative_ids.clear()

                toolbox = AgentToolbox(blackboard.slice_pool)
                should_end, _, picked = self.director.pick_top3_slices(
                    snapshot,
                    perc,
                    toolbox,
                    rejected_slice_ids=rejected_ids or None,
                )
                if should_end or not picked:
                    return approved_proposals
                for _, cap in picked:
                    if blackboard.slice_pool.reserve(cap.slice_id, parent.node_id):
                        tentative_ids.add(cap.slice_id)

            proposals = await self.director.build_proposals_from_picked(
                snapshot,
                perc,
                picked,
                critic_feedback=feedback,
            )
            if not proposals:
                return approved_proposals

            verdict = await self.critic.review_proposals(snapshot, proposals)
            if verdict.approved:
                ctx = self.build_continuity_context_from_blackboard(blackboard, snapshot)
                specs = [
                    CandidateChoiceSpec(
                        choice_id=p.choice_id,
                        label=p.choice_label,
                        hint=p.choice_hint or "",
                        tension=p.tension_type,
                        turning_point=p.slice_capsule.turning_point,
                        slice_id=p.slice_capsule.slice_id,
                        preconditions=list(p.slice_capsule.preconditions),
                        incompatible_tags=list(p.slice_capsule.incompatible_tags),
                    )
                    for p in proposals
                ]
                val_report = await self.story_validator.audit_choices(ctx, specs)
                if val_report.passed:
                    return proposals
                prop_slice_map = {p.choice_id: p.slice_capsule.slice_id for p in proposals}
                bad_sids = [
                    i.slice_id or prop_slice_map.get(i.choice_id, "")
                    for i in val_report.issues
                    if i.severity == "critical"
                ]
                bad_sids = [s for s in bad_sids if s]
                if not bad_sids:
                    return proposals
                rejected_ids.update(bad_sids)
                feedback = "；".join(
                    f"{i.evidence_from_story} -> {i.reason}"
                    for i in val_report.issues
                    if i.severity == "critical"
                )
                approved_proposals = [
                    p for p in proposals if p.slice_capsule.slice_id not in rejected_ids
                ]
                if attempt == 1:
                    break
                continue

            rejected_ids.update(verdict.rejected_slice_ids)
            feedback = verdict.replacement_suggestions
            approved_proposals = [
                p for p in proposals if p.slice_capsule.slice_id not in rejected_ids
            ]

            if attempt == 1:
                break

        return approved_proposals

    async def _populate_children(
        self,
        parent: LookaheadNode,
        blackboard: StoryBlackboard,
        tree_manager: LookaheadTreeManager,
        *,
        max_steps: int = 5,
    ) -> None:
        """
        短锁选片占坑 + 无锁并发 LLM 博弈/评估 + [优先级1: 动态知乎补抓] +
        [优先级2: Agent 知识分叉] + 短锁提交子节点，确保多分支后台真正并发推演。
        """
        tentative_ids: set[str] = set()

        try:
            async with tree_manager.pool_lock:
                if parent.status == NodeRolloutStatus.PRUNED or parent.children:
                    return
                parent.status = NodeRolloutStatus.EXPANDING

                perc = parent.perception or self.perception.perceive(
                    parent.snapshot,
                    blackboard.slice_pool,
                    max_steps=max_steps,
                )
                parent.perception = perc

                if perc.should_terminate_now:
                    parent.is_ending_node = True
                    parent.ending_reason = perc.termination_reason
                    parent.status = NodeRolloutStatus.READY
                    return

            remaining_steps = max(0, max_steps - parent.snapshot.step_count)
            approved_proposals = await self._run_director_critic_round_unlocked(
                parent,
                parent.snapshot,
                perc,
                blackboard,
                tree_manager,
                tentative_ids,
            )
            if parent.status == NodeRolloutStatus.PRUNED:
                return

            assessment = await self.director.assess_pool_and_proposals(
                parent.snapshot,
                perc,
                approved_proposals,
                remaining_steps=remaining_steps,
                intent=blackboard.intent,
            )

            # 优先级 1（高）：不持 pool_lock 执行异步知乎补抓与切片入池
            did_refetch = False
            if (
                not assessment.sufficient
                and assessment.suggested_queries
                and self.refetch_callback is not None
                and blackboard.dynamic_refetch_count < self.max_dynamic_refetches
            ):
                async with tree_manager.refetch_lock:
                    if (
                        parent.status != NodeRolloutStatus.PRUNED
                        and blackboard.dynamic_refetch_count < self.max_dynamic_refetches
                    ):
                        await self.refetch_callback(
                            blackboard,
                            parent.snapshot,
                            assessment.suggested_queries,
                            assessment.reason,
                        )
                        did_refetch = True

            if parent.status == NodeRolloutStatus.PRUNED:
                return

            if did_refetch:
                async with tree_manager.pool_lock:
                    if parent.status == NodeRolloutStatus.PRUNED or parent.children:
                        return
                    for sid in list(tentative_ids):
                        blackboard.slice_pool.release_reservation(sid, parent.node_id)
                    tentative_ids.clear()
                    perc = self.perception.perceive(
                        parent.snapshot,
                        blackboard.slice_pool,
                        max_steps=max_steps,
                    )
                    parent.perception = perc

                approved_proposals = await self._run_director_critic_round_unlocked(
                    parent,
                    parent.snapshot,
                    perc,
                    blackboard,
                    tree_manager,
                    tentative_ids,
                )
                if parent.status == NodeRolloutStatus.PRUNED:
                    return
                assessment = await self.director.assess_pool_and_proposals(
                    parent.snapshot,
                    perc,
                    approved_proposals,
                    remaining_steps=remaining_steps,
                    intent=blackboard.intent,
                )

            # 优先级 2（兜底/补充）：若补抓后仍不足以支撑长故事或仍不够精彩，无锁由 Agent 提出分叉
            if not assessment.sufficient or len(approved_proposals) < 3:
                if assessment.reason == "low_engagement" and len(approved_proposals) >= 2:
                    seen_posts: set[str] = set()
                    kept: list[SliceProposal] = []
                    for prop in approved_proposals:
                        pid = prop.slice_capsule.source_post_id
                        if pid not in seen_posts and len(kept) < 2:
                            seen_posts.add(pid)
                            kept.append(prop)
                else:
                    kept = list(approved_proposals)

                need_count = max(0, 3 - len(kept))
                if need_count > 0:
                    kb_proposals = await self.director.propose_knowledge_branches(
                        parent.snapshot,
                        perc,
                        intent=blackboard.intent,
                        protagonist=blackboard.protagonist,
                        existing_proposals=kept,
                        count=need_count,
                        diagnostic=assessment.diagnostic,
                    )
                    if kb_proposals:
                        combined = kept + kb_proposals
                        for idx, item in enumerate(combined, start=1):
                            item.choice_id = f"c{idx}"
                        verdict = await self.critic.review_proposals(parent.snapshot, combined)
                        if verdict.approved:
                            approved_proposals = combined
                        else:
                            rej = set(verdict.rejected_slice_ids)
                            filtered = [p for p in combined if p.slice_capsule.slice_id not in rej]
                            approved_proposals = filtered or kept

            # 短锁提交最终子节点、清理未选用暂占切片并正式转移 RESERVED 归属
            async with tree_manager.pool_lock:
                for sid in list(tentative_ids):
                    blackboard.slice_pool.release_reservation(sid, parent.node_id)
                tentative_ids.clear()

                if parent.status == NodeRolloutStatus.PRUNED or parent.children:
                    return

                kb_capsules = [
                    p.slice_capsule
                    for p in approved_proposals
                    if p.slice_capsule.source_kind == "agent_knowledge"
                    and blackboard.slice_pool.get_slice(p.slice_capsule.slice_id) is None
                ]
                if kb_capsules:
                    blackboard.slice_pool.add_slices([], kb_capsules)
                    blackboard.knowledge_branch_count += len(kb_capsules)

                if not approved_proposals:
                    parent.is_ending_node = True
                    parent.ending_reason = "暂无更多合规转折切片，触发平稳收束"
                    parent.status = NodeRolloutStatus.READY
                    return

                new_children: list[LookaheadNode] = []
                for idx, prop in enumerate(approved_proposals, start=1):
                    node_id = f"node_{uuid4().hex[:8]}"
                    cap = prop.slice_capsule
                    if not blackboard.slice_pool.reserve(cap.slice_id, node_id):
                        continue

                    next_phase = round(
                        min(0.95, parent.snapshot.current_phase + perc.recommended_phase_step),
                        2,
                    )
                    child_snapshot = parent.snapshot.clone_with_update(
                        next_phase=next_phase,
                        add_tags=cap.added_tags_on_commit,
                        remove_tags=cap.removed_tags_on_commit,
                        append_summary=f"选择「{prop.choice_label}」-> {cap.turning_point[:80]}",
                        emotion=cap.emotional_polarity,
                        slice_id=cap.slice_id,
                        post_id=cap.source_post_id if cap.source_kind == "zhihu" else None,
                        stance=(
                            "bold"
                            if prop.tension_type == "bold"
                            else ("escape" if prop.tension_type == "twist" else "steady")
                        ),
                    )
                    child_perc = self.perception.perceive(
                        child_snapshot,
                        blackboard.slice_pool,
                        player_action_label=prop.choice_label,
                        chosen_slice=cap,
                        max_steps=max_steps,
                    )

                    child_node = LookaheadNode(
                        node_id=node_id,
                        parent_id=parent.node_id,
                        depth_from_root=parent.depth_from_root + 1,
                        choice_id=f"c{idx}",
                        choice_label=prop.choice_label,
                        choice_hint=prop.choice_hint,
                        tension_type=prop.tension_type,
                        bound_slice_id=cap.slice_id,
                        source_kind=cap.source_kind,
                        snapshot=child_snapshot,
                        perception=child_perc,
                        is_ending_node=child_perc.should_terminate_now,
                        ending_reason=child_perc.termination_reason,
                        status=NodeRolloutStatus.READY,
                    )
                    tree_manager.register_node(child_node)
                    new_children.append(child_node)

                parent.children = new_children
                if not new_children:
                    parent.is_ending_node = True
                    parent.ending_reason = "支线切片已全部探索完毕"
                parent.status = NodeRolloutStatus.READY
        finally:
            if tentative_ids:
                for sid in list(tentative_ids):
                    blackboard.slice_pool.release_reservation(sid, parent.node_id)
                tentative_ids.clear()

    async def _generate_narrative_for_child(
        self,
        root: LookaheadNode,
        child: LookaheadNode,
        blackboard: StoryBlackboard,
    ) -> None:
        if (
            blackboard.protagonist is None
            or child.pregenerated_narrative is not None
            or child.status == NodeRolloutStatus.PRUNED
        ):
            return
        expected_slice_id = child.bound_slice_id
        cap = blackboard.slice_pool.get_slice(expected_slice_id) if expected_slice_id else None

        async def _pregen_ask() -> dict | None:
            if not self.narrator.llm.is_live or child.pregenerated_ask_request is not None:
                return None
            data = await self.narrator.llm.chat_json(
                "你是《人生岔路口》的刘看山向导，在玩家确认选项前生成 1 条简洁口语化的反问卡片 JSON："
                '{"question":"...","options":[{"label":"4~12字姿态","description":"10~24字代价或倾向"},{"label":"4~12字姿态","description":"10~24字代价或倾向"}]}',
                f"前情：{root.snapshot.summary_so_far[-280:]}\n待确认选项：{child.choice_label}\n请给出 2 个有取舍张力的行动姿态选项（不要写“再想想”）。",
                temperature=0.45,
                max_tokens=400,
            )
            if not isinstance(data, dict) or not data.get("question") or not isinstance(data.get("options"), list):
                return None
            opts = [
                {
                    "label": str(o.get("label") or "")[:16],
                    "description": str(o.get("description") or "")[:40],
                }
                for o in data["options"]
                if isinstance(o, dict) and o.get("label")
            ][:2]
            if len(opts) < 2:
                return None
            opts.append({"label": "再想想", "description": "回到当前选项，重新考虑"})
            return {
                "requestId": f"choice-{blackboard.run_id}-{root.node_id}-{child.choice_id}",
                "questions": [
                    {
                        "question": str(data["question"])[:70],
                        "header": "抉择姿态",
                        "options": opts,
                        "multiSelect": False,
                    }
                ],
            }

        (narrative, comment), ask_req = await asyncio.gather(
            self.narrator.compose_step_narrative(
                protagonist=blackboard.protagonist,
                snapshot_before=root.snapshot,
                choice_label=child.choice_label,
                slice_capsule=cap,
                is_custom=False,
            ),
            _pregen_ask(),
        )
        if child.status != NodeRolloutStatus.PRUNED and child.bound_slice_id == expected_slice_id:
            child.pregenerated_narrative = narrative
            child.kan_shan_comment = comment
            if ask_req is not None and child.pregenerated_ask_request is None:
                child.pregenerated_ask_request = ask_req

    def _schedule_narratives_for_children(
        self,
        root: LookaheadNode,
        blackboard: StoryBlackboard,
        tree_manager: LookaheadTreeManager,
    ) -> None:
        """为 Depth=1 的即时选项在后台并发启动正文预生成，不阻塞当前响应。"""
        if blackboard.protagonist is None:
            return
        for child in root.children:
            if child.pregenerated_narrative is not None or child.status == NodeRolloutStatus.PRUNED:
                continue
            existing = tree_manager.narrative_tasks.get(child.node_id)
            if existing is None or existing.done():
                task = asyncio.create_task(
                    self._generate_narrative_for_child(root, child, blackboard)
                )
                tree_manager.register_narrative_task(child.node_id, task)

    async def _pregenerate_narratives_for_children(
        self,
        root: LookaheadNode,
        blackboard: StoryBlackboard,
        tree_manager: LookaheadTreeManager | None = None,
    ) -> None:
        """为 Depth=1 的 3 个即时选项并发预生成剧情正文（同步等待完成）。"""
        if blackboard.protagonist is None:
            return
        if tree_manager is not None:
            self._schedule_narratives_for_children(root, blackboard, tree_manager)
            pending = [
                tree_manager.narrative_tasks[c.node_id]
                for c in root.children
                if c.node_id in tree_manager.narrative_tasks
                and not tree_manager.narrative_tasks[c.node_id].done()
            ]
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            return

        await asyncio.gather(
            *(self._generate_narrative_for_child(root, c, blackboard) for c in root.children),
            return_exceptions=True,
        )

    async def _reflect_and_recover_dead_end(
        self,
        *,
        parent: LookaheadNode,
        dead_child: LookaheadNode,
        blackboard: StoryBlackboard,
        tree_manager: LookaheadTreeManager,
        max_steps: int,
    ) -> None:
        """
        【跨层动态规划与 Self-Improvement】：
        发现某个 Depth=1 节点再往下走是死胡同后：
        1. 先查池内替代切片；
        2. 优先级 1：动态去知乎补抓新帖入池；
        3. 优先级 2：由 Agent 基于已生成剧情用自身知识提出分叉切片替换；
        若均不可行，再赋予合理收束信号避免卡死。
        """
        need_refetch = False
        perc: PerceptionFrame
        queries: list[str] = []

        async with tree_manager.pool_lock:
            if dead_child.status == NodeRolloutStatus.PRUNED:
                return
            old_slice_id = dead_child.bound_slice_id
            if not old_slice_id:
                dead_child.is_ending_node = True
                return

            toolbox = AgentToolbox(blackboard.slice_pool)
            perc = parent.perception or self.perception.perceive(
                parent.snapshot, blackboard.slice_pool, max_steps=max_steps
            )
            candidates = toolbox.tool_query_phase_window(
                parent.snapshot.current_phase,
                perc.recommended_phase_step,
                exclude_slice_ids=set(parent.snapshot.path_slice_ids) | {old_slice_id},
            )
            valid = toolbox.tool_filter_preconditions(candidates, parent.snapshot.active_tags)
            viable = [s for s in valid if toolbox.tool_check_forward_viability(s, parent.snapshot)]
            if not viable:
                need_refetch = True
                queries = self.director.build_story_aware_queries(
                    parent.snapshot, perc, blackboard.intent, "分支死胡同回溯补抓"
                )

        if (
            need_refetch
            and self.refetch_callback is not None
            and blackboard.dynamic_refetch_count < self.max_dynamic_refetches
        ):
            async with tree_manager.refetch_lock:
                if (
                    dead_child.status != NodeRolloutStatus.PRUNED
                    and blackboard.dynamic_refetch_count < self.max_dynamic_refetches
                ):
                    await self.refetch_callback(
                        blackboard, parent.snapshot, queries, "dead_end_recovery"
                    )

        need_kb_generation = False
        async with tree_manager.pool_lock:
            if dead_child.status == NodeRolloutStatus.PRUNED:
                return
            old_slice_id = dead_child.bound_slice_id
            if not old_slice_id:
                dead_child.is_ending_node = True
                return

            toolbox = AgentToolbox(blackboard.slice_pool)
            perc = parent.perception or self.perception.perceive(
                parent.snapshot, blackboard.slice_pool, max_steps=max_steps
            )
            candidates = toolbox.tool_query_phase_window(
                parent.snapshot.current_phase,
                perc.recommended_phase_step,
                exclude_slice_ids=set(parent.snapshot.path_slice_ids) | {old_slice_id},
            )
            valid = toolbox.tool_filter_preconditions(candidates, parent.snapshot.active_tags)
            viable = [s for s in valid if toolbox.tool_check_forward_viability(s, parent.snapshot)]
            replacement = viable[0] if viable else None
            if replacement is None:
                need_kb_generation = True

        kb_replacement = None
        if need_kb_generation:
            kb_props = await self.director.propose_knowledge_branches(
                parent.snapshot,
                perc,
                intent=blackboard.intent,
                protagonist=blackboard.protagonist,
                count=1,
                diagnostic="前瞻分支进入死胡同，生成可延续长故事的新分叉",
            )
            if kb_props:
                kb_replacement = kb_props[0].slice_capsule

        # 替换前先取消该节点可能正在进行中的旧正文预生成任务（绝不取消当前自身的 branch_task）
        await tree_manager.cancel_narrative_tasks_for_nodes({dead_child.node_id})

        new_slice_id: str | None = None
        async with tree_manager.pool_lock:
            if dead_child.status == NodeRolloutStatus.PRUNED:
                return
            old_slice_id = dead_child.bound_slice_id
            if not old_slice_id:
                dead_child.is_ending_node = True
                return

            if replacement is None and kb_replacement is not None:
                blackboard.slice_pool.add_slices([], [kb_replacement])
                blackboard.knowledge_branch_count += 1
                replacement = kb_replacement

            if replacement is None:
                dead_child.is_ending_node = True
                dead_child.ending_reason = "该路线已触及所有关联现实经历的终点"
                return

            # 释放旧切片，换入一条后续通道畅通的切片
            blackboard.slice_pool.release_reservation(old_slice_id, dead_child.node_id)
            if blackboard.slice_pool.reserve(replacement.slice_id, dead_child.node_id):
                dead_child.bound_slice_id = replacement.slice_id
                dead_child.source_kind = replacement.source_kind
                dead_child.choice_label = replacement.cause_action[:34]
                dead_child.pregenerated_narrative = None
                dead_child.snapshot = parent.snapshot.clone_with_update(
                    next_phase=round(min(0.95, parent.snapshot.current_phase + perc.recommended_phase_step), 2),
                    add_tags=replacement.added_tags_on_commit,
                    remove_tags=replacement.removed_tags_on_commit,
                    append_summary=f"选择「{dead_child.choice_label}」-> {replacement.turning_point[:80]}",
                    emotion=replacement.emotional_polarity,
                    slice_id=replacement.slice_id,
                    post_id=replacement.source_post_id if replacement.source_kind == "zhihu" else None,
                )
                new_slice_id = replacement.slice_id
            else:
                blackboard.slice_pool.reserve(old_slice_id, dead_child.node_id)
                dead_child.is_ending_node = True
                return

        # 替换成功后，如有需要补生成新正文
        if blackboard.protagonist and dead_child.pregenerated_narrative is None and new_slice_id:
            cap = blackboard.slice_pool.get_slice(new_slice_id)
            narrative, comment = await self.narrator.compose_step_narrative(
                protagonist=blackboard.protagonist,
                snapshot_before=parent.snapshot,
                choice_label=dead_child.choice_label,
                slice_capsule=cap,
            )
            if dead_child.status != NodeRolloutStatus.PRUNED and dead_child.bound_slice_id == new_slice_id:
                dead_child.pregenerated_narrative = narrative
                dead_child.kan_shan_comment = comment
