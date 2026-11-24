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

from .minigame_registry import (
    DEFAULT_MINIGAME_REGISTRY,
    MiniGameNotFound,
    MiniGameRegistry,
    MiniGameValidationError,
)
from .models import MiniGameSession, StoryNode, StoryRun, utc_now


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
