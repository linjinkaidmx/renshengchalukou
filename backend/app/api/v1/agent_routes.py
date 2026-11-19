"""Agent 对话引导与测试路由（由原 frontend/backend 统一合入根目录 backend）。"""

from __future__ import annotations

import json
import queue
import threading
from pathlib import Path
from typing import Any

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from app.story_weaver_agent.agent_runtime import AgentRuntimeError, ZhidaGuidedAgentRuntime
from app.story_weaver_agent.service import StoryWeaverService
from app.story_weaver_agent.skill_runtime import SkillRuntime
from app.story_weaver_agent.store import JsonRunStore
from app.story_weaver_agent.tool_router import StoryWeaverToolRouter

router = APIRouter(prefix="/api/v1/agent", tags=["agent"])

_skill_runtime = SkillRuntime()
_run_store = JsonRunStore(_skill_runtime.data_dir)
_service = StoryWeaverService(_skill_runtime, _run_store)
_tool_router = StoryWeaverToolRouter(
    _service,
    Path(__file__).resolve().parents[3] / "logs" / "agent-tools",
)


def get_agent_tool_router() -> StoryWeaverToolRouter:
    """Return the shared StoryWeaverToolRouter instance."""
    return _tool_router


@router.get("/status")
def agent_status() -> dict[str, Any]:
    return ZhidaGuidedAgentRuntime.provider_status()


@router.get("/quota")
def agent_quota() -> dict[str, Any]:
    client = ZhidaGuidedAgentRuntime(get_agent_tool_router())
    try:
        return client.quota()
    finally:
        client.close()


@router.post("/story-test")
def agent_story_test(payload: dict[str, Any]) -> dict[str, Any]:
    intent = payload.get("intent", payload)
    client = ZhidaGuidedAgentRuntime(get_agent_tool_router())
    try:
        return client.run_story_test(intent)
    finally:
        client.close()


def _sse_stream(worker_fn) -> StreamingResponse:
    """Run an agent worker in a background thread and stream SSE events."""
    event_queue: queue.Queue[Any] = queue.Queue()
    sentinel = object()

    def publish(event: dict[str, Any]) -> None:
        event_queue.put(event)

    def runner() -> None:
        try:
            worker_fn(publish)
        finally:
            event_queue.put(sentinel)

    def event_stream():
        yield 'event: status\ndata: {"phase":"starting"}\n\n'
        worker = threading.Thread(target=runner, daemon=True)
        worker.start()
        while True:
            try:
                item = event_queue.get(timeout=15)
            except queue.Empty:
                yield ": keep-alive\n\n"
                continue
            if item is sentinel:
                break
            event_name = item.get("event", "progress")
            event_data = {key: value for key, value in item.items() if key != "event"}
            yield (
                f"event: {event_name}\n"
                f"data: {json.dumps(event_data, ensure_ascii=False, default=str)}\n\n"
            )
        worker.join(timeout=1)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/story-test/stream")
def agent_story_test_stream(payload: dict[str, Any]) -> StreamingResponse:
    intent = payload.get("intent", payload)

    def worker(publish) -> None:
        client = None
        try:
            client = ZhidaGuidedAgentRuntime(get_agent_tool_router(), event_callback=publish)
            client.run_story_test(intent)
        except AgentRuntimeError as exc:
            publish({
                "event": "error",
                "error_code": exc.error_code,
                "message": str(exc),
                "details": exc.details,
            })
        except Exception as exc:
            publish({
                "event": "error",
                "error_code": "AGENT_INTERNAL_ERROR",
                "message": str(exc)[:1000],
            })
        finally:
            if client is not None:
                client.close()

    return _sse_stream(worker)


@router.post("/conversation/turn")
def guided_conversation_turn(payload: dict[str, Any]) -> dict[str, Any]:
    client = ZhidaGuidedAgentRuntime(get_agent_tool_router(), max_turns=6)
    try:
        return client.run_guided_turn(payload)
    finally:
        client.close()


@router.post("/conversation/turn/stream")
def guided_conversation_turn_stream(payload: dict[str, Any]) -> StreamingResponse:
    def worker(publish) -> None:
        client = None
        try:
            client = ZhidaGuidedAgentRuntime(
                get_agent_tool_router(),
                max_turns=6,
                event_callback=publish,
            )
            client.run_guided_turn(payload)
        except AgentRuntimeError as exc:
            publish({
                "event": "error",
                "error_code": exc.error_code,
                "message": str(exc),
                "details": exc.details,
            })
        except Exception as exc:
            message = str(exc)
            if client is not None and client.access_secret:
                message = message.replace(client.access_secret, "[redacted]")
            publish({
                "event": "error",
                "error_code": "GUIDED_AGENT_INTERNAL_ERROR",
                "message": message[:1000],
            })
        finally:
            if client is not None:
                client.close()

    return _sse_stream(worker)
