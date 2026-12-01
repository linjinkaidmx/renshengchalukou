"""小游戏会话生命周期：持久化、恢复、服务端判定与故事分支提交。"""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from app.modules.minigame.registry import (
    DEFAULT_MINIGAME_REGISTRY,
    MiniGameNotFound,
    MiniGameRegistry,
    MiniGameValidationError,
)
from app.modules.story.models import BudgetPlan, MiniGameSession, StoryNode, StoryRun, utc_now


class MiniGameError(Exception):
    def __init__(self, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.status_code = status_code


def _answer_fingerprint(answer: dict[str, Any]) -> str:
    encoded = json.dumps(answer, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class MiniGameService:
    """小游戏会话服务；业务状态随 StoryRun 一起由 StoryRunStore 持久化。"""

    def __init__(
        self,
        registry: MiniGameRegistry | None = None,
        *,
        session_ttl: timedelta = timedelta(minutes=15),
    ) -> None:
        self.registry = registry or DEFAULT_MINIGAME_REGISTRY
        self.session_ttl = session_ttl
        self._session_locks: dict[str, tuple[asyncio.Lock, int]] = {}

    @asynccontextmanager
    async def _session_lock(self, session_id: str) -> AsyncIterator[None]:
        lock, refs = self._session_locks.get(session_id, (None, 0))
        if lock is None:
            lock = asyncio.Lock()
        self._session_locks[session_id] = (lock, refs + 1)
        try:
            async with lock:
                yield
        finally:
            cur_lock, cur_refs = self._session_locks.get(session_id, (None, 0))
            if cur_lock is lock:
                if cur_refs <= 1:
                    self._session_locks.pop(session_id, None)
                else:
                    self._session_locks[session_id] = (lock, cur_refs - 1)

    @staticmethod
    def _expire_if_needed(session: MiniGameSession, now: datetime) -> bool:
        if session.status not in {"pending", "passed", "failed"}:
            return False
        expires_at = (
            session.expires_at
            if session.expires_at.tzinfo is not None
            else session.expires_at.replace(tzinfo=timezone.utc)
        )
        if now >= expires_at:
            session.status = "expired"
            return True
        return False

    @staticmethod
    def _get_node(run: StoryRun, node_id: str) -> StoryNode:
        node = run.tree.nodes.get(node_id)
        if node is None:
            raise MiniGameError("NODE_NOT_FOUND", 404)
        return node

    @staticmethod
    def _get_session(run: StoryRun, session_id: str) -> MiniGameSession:
        session = run.minigame_sessions.get(session_id)
        if session is None or session.run_id != run.run_id:
            raise MiniGameError("MINIGAME_SESSION_NOT_FOUND", 404)
        return session

    async def _persist(self, agent: Any, run: StoryRun) -> None:
        await agent._persist_run(run)

    async def start(
        self,
        run: StoryRun,
        node_id: str,
        choice_id: str,
        client_request_id: str,
        agent: Any,
    ) -> MiniGameSession:
        request_id = str(client_request_id or "").strip()
        if not request_id or len(request_id) > 128:
            raise MiniGameError("client_request_id 必须为 1~128 字符", 400)

        async with agent.run_lock(run.run_id):
            if run.tree.current_node_id != node_id:
                raise MiniGameError("STALE_NODE: 小游戏只能从当前活动节点启动", 409)
            node = self._get_node(run, node_id)
            choice = next((item for item in node.choices if item.choice_id == choice_id), None)
            if choice is None:
                raise MiniGameError("CHOICE_NOT_FOUND", 404)
            config = choice.minigame
            if config is None:
                raise MiniGameError("MINIGAME_NOT_CONFIGURED", 400)
            if config.failure_choice_id == choice_id:
                raise MiniGameError("failure_choice_id 不能指向目标选项", 400)
            failure_choice = next(
                (item for item in node.choices if item.choice_id == config.failure_choice_id),
                None,
            )
            if failure_choice is None:
                raise MiniGameError("MINIGAME_FAILURE_CHOICE_NOT_FOUND", 400)
            if failure_choice.minigame is not None:
                raise MiniGameError("首版小游戏不允许嵌套备用小游戏", 400)

            now = utc_now()
            dirty = False
            for existing in run.minigame_sessions.values():
                if self._expire_if_needed(existing, now):
                    dirty = True

            for existing in run.minigame_sessions.values():
                if existing.client_request_id == request_id:
                    if existing.node_id != node_id or existing.choice_id != choice_id:
                        if dirty:
                            await self._persist(agent, run)
                        raise MiniGameError("client_request_id 已用于其他选择", 409)
                    if existing.status in {"pending", "passed", "failed", "committed"}:
                        if dirty:
                            await self._persist(agent, run)
                        return existing
                    if dirty:
                        await self._persist(agent, run)
                    raise MiniGameError("该小游戏请求已过期或失效，请重新开始", 409)

            reuse: MiniGameSession | None = None
            for existing in run.minigame_sessions.values():
                if existing.node_id == node_id and existing.status in {"pending", "passed", "failed"}:
                    if existing.choice_id == choice_id:
                        reuse = existing
                    else:
                        existing.status = "invalidated"
                        dirty = True
            if reuse is not None:
                if dirty:
                    await self._persist(agent, run)
                return reuse

            try:
                adapter = self.registry.get(config.type)
                challenge = adapter.create_challenge(config.config)
            except (MiniGameNotFound, MiniGameValidationError) as exc:
                if dirty:
                    await self._persist(agent, run)
                raise MiniGameError(str(exc), 400) from exc

            display_ms_raw = challenge.challenge_payload.get("display_ms")
            display_deadline: datetime | None = None
            if display_ms_raw is not None:
                try:
                    display_deadline = now + timedelta(milliseconds=int(display_ms_raw) + 4500)
                except (TypeError, ValueError):
                    display_deadline = None

            session_id = f"mg-{uuid.uuid4().hex}"
            session = MiniGameSession(
                session_id=session_id,
                run_id=run.run_id,
                node_id=node_id,
                choice_id=choice_id,
                game_type=config.type,
                title=config.title,
                status="pending",
                challenge_payload=challenge.challenge_payload,
                expected_answer=challenge.expected_answer,
                failure_choice_id=config.failure_choice_id,
                client_request_id=request_id,
                display_deadline=display_deadline,
                expires_at=now + self.session_ttl,
                created_at=now,
            )
            run.minigame_sessions[session_id] = session
            await self._persist(agent, run)
            return session

    async def resume(
        self, run: StoryRun, session_id: str, agent: Any
    ) -> MiniGameSession:
        async with agent.run_lock(run.run_id):
            changed = False
            session = self._get_session(run, session_id)
            if session.status in {"pending", "passed", "failed"}:
                if self._expire_if_needed(session, utc_now()):
                    changed = True
                elif run.tree.current_node_id != session.node_id:
                    session.status = "invalidated"
                    changed = True
            if changed:
                await self._persist(agent, run)
            return session

    async def complete(
        self,
        run: StoryRun,
        session_id: str,
        answer: dict[str, Any] | None,
        agent: Any,
        *,
        commit: bool = True,
    ) -> tuple[MiniGameSession, StoryNode | None]:
        async with self._session_lock(session_id):
            session = self._get_session(run, session_id)
            submitted_hash = _answer_fingerprint(answer) if answer is not None else None

            if session.status == "committed":
                if submitted_hash and session.submitted_answer_hash != submitted_hash:
                    raise MiniGameError("MINIGAME_ALREADY_COMMITTED_WITH_DIFFERENT_ANSWER", 409)
                node = run.tree.nodes.get(session.next_node_id or "")
                return session, node

            async with agent.run_lock(run.run_id):
                # Refresh after acquiring the run lock in case another request advanced it.
                session = self._get_session(run, session_id)
                # Concurrent duplicate complete calls can both pass the optimistic check
                # above. Re-check committed under the story lock and replay the stored result.
                if session.status == "committed":
                    if submitted_hash and session.submitted_answer_hash != submitted_hash:
                        raise MiniGameError("MINIGAME_ALREADY_COMMITTED_WITH_DIFFERENT_ANSWER", 409)
                    node = run.tree.nodes.get(session.next_node_id or "")
                    return session, node
                if session.status in {"expired", "invalidated"}:
                    raise MiniGameError(f"MINIGAME_SESSION_{session.status.upper()}", 409)

                if session.status == "pending":
                    if self._expire_if_needed(session, utc_now()):
                        await self._persist(agent, run)
                        raise MiniGameError("MINIGAME_SESSION_EXPIRED", 409)
                    if run.tree.current_node_id != session.node_id:
                        session.status = "invalidated"
                        await self._persist(agent, run)
                        raise MiniGameError("STALE_MINIGAME_SESSION", 409)
                    if answer is None:
                        raise MiniGameError("MINIGAME_ANSWER_REQUIRED", 400)

                    node = self._get_node(run, session.node_id)
                    original_choice = next(
                        (item for item in node.choices if item.choice_id == session.choice_id),
                        None,
                    )
                    if original_choice is None or original_choice.minigame is None:
                        session.status = "invalidated"
                        await self._persist(agent, run)
                        raise MiniGameError("MINIGAME_CONFIG_CHANGED", 409)
                    try:
                        adapter = self.registry.get(session.game_type)
                        passed = adapter.validate_answer(answer, session.expected_answer)
                    except (MiniGameNotFound, MiniGameValidationError) as exc:
                        raise MiniGameError(str(exc), 400) from exc

                    session.result = "passed" if passed else "failed"
                    session.status = session.result
                    session.resolved_choice_id = (
                        session.choice_id if passed else session.failure_choice_id
                    )
                    session.submitted_answer_hash = submitted_hash
                    # 先持久化服务端判定。若后续叙事生成暂时失败，可用同一会话继续完成，
                    # 且不能通过换一个答案改变已判定的结果。
                    await self._persist(agent, run)
                elif session.status in {"passed", "failed"}:
                    if submitted_hash and session.submitted_answer_hash != submitted_hash:
                        raise MiniGameError("MINIGAME_ANSWER_CONFLICT", 409)
                    if self._expire_if_needed(session, utc_now()):
                        await self._persist(agent, run)
                        raise MiniGameError("MINIGAME_SESSION_EXPIRED", 409)
                    if run.tree.current_node_id != session.node_id:
                        session.status = "invalidated"
                        await self._persist(agent, run)
                        raise MiniGameError("STALE_MINIGAME_SESSION", 409)
                else:
                    raise MiniGameError(f"MINIGAME_SESSION_{session.status.upper()}", 409)

            if not commit:
                return session, None

            try:
                node = await agent.choose(
                    run,
                    session.node_id,
                    session.resolved_choice_id,
                    minigame_session_id=session.session_id,
                )
            except ValueError as exc:
                async with agent.run_lock(run.run_id):
                    if session.status in {"passed", "failed"}:
                        session.status = "invalidated"
                        await self._persist(agent, run)
                raise MiniGameError(str(exc), 409) from exc
            except KeyError as exc:
                async with agent.run_lock(run.run_id):
                    if session.status in {"passed", "failed"}:
                        session.status = "invalidated"
                        await self._persist(agent, run)
                raise MiniGameError(str(exc), 409) from exc

            return session, node


# ---------------------------------------------------------------------------
# 小游戏调度策略（原 minigame_scheduler.py）
# ---------------------------------------------------------------------------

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

