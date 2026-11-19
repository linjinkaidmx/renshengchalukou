from __future__ import annotations

import json
import os
import queue
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from .service import ServiceError, StoryWeaverService
from .agent_runtime import AgentRuntimeError, ZhidaGuidedAgentRuntime
from .tool_router import StoryWeaverToolRouter
from .skill_runtime import SkillRuntime
from .store import JsonRunStore


def create_app(runtime: SkillRuntime | None = None, store: JsonRunStore | None = None) -> FastAPI:
    skill_runtime = runtime or SkillRuntime()
    run_store = store or JsonRunStore(skill_runtime.data_dir)
    service = StoryWeaverService(skill_runtime, run_store)
    agent_tool_router = StoryWeaverToolRouter(
        service, Path(__file__).resolve().parents[1] / "logs" / "agent-tools"
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        cards, execution = skill_runtime.startup()
        app.state.startup_cards = cards
        app.state.startup_skill_execution = execution
        app.state.service = service
        app.state.agent_tool_router = agent_tool_router
        yield

    app = FastAPI(
        title="Story Weaver Backend E",
        version="1.0.0",
        description="FastAPI orchestration layer that executes the installed Story Weaver Python Skill.",
        lifespan=lifespan,
    )
    origins = [
        item.strip()
        for item in os.environ.get(
            "STORY_WEAVER_CORS_ORIGINS",
            "http://127.0.0.1:5173,http://127.0.0.1:5174,http://127.0.0.1:5175,http://localhost:5173",
        ).split(",")
        if item.strip()
    ]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=["X-Story-Weaver-Engine", "X-Story-Weaver-Command", "X-Story-Weaver-Call-Id"],
    )

    @app.middleware("http")
    async def attach_engine_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Story-Weaver-Engine"] = "story-weaver-python-skill"
        return response

    @app.exception_handler(AgentRuntimeError)
    async def agent_runtime_error_handler(request: Request, exc: AgentRuntimeError):
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "ok": False,
                "provider": exc.provider,
                "error_code": exc.error_code,
                "message": str(exc),
                "details": exc.details,
            },
        )

    @app.exception_handler(ServiceError)
    async def service_error_handler(request: Request, exc: ServiceError):
        payload: dict[str, Any] = {"ok": False, "error_code": exc.error_code, "message": str(exc)}
        if exc.skill_execution:
            payload["skill_execution"] = exc.skill_execution
        payload.update(exc.extra)
        response = JSONResponse(status_code=exc.status_code, content=payload)
        response.headers["X-Story-Weaver-Engine"] = "story-weaver-python-skill"
        if exc.skill_execution:
            response.headers["X-Story-Weaver-Command"] = str(exc.skill_execution.get("command", ""))
            response.headers["X-Story-Weaver-Call-Id"] = str(exc.skill_execution.get("call_id", ""))
        return response

    def with_executions(payload: dict[str, Any], executions: list[dict[str, Any]]) -> dict[str, Any]:
        payload["skill_executions"] = executions
        if executions:
            payload["skill_execution"] = executions[-1]
        return payload

    @app.get("/health")
    def health():
        cards = getattr(app.state, "startup_cards", skill_runtime.startup_cards or {})
        execution = getattr(app.state, "startup_skill_execution", skill_runtime.startup_execution or {})
        catalog = skill_runtime.read_catalog()
        return {
            "status": "ok",
            "service": "story-weaver-backend-e",
            "engine": "story-weaver-python-skill",
            "skill_root": str(skill_runtime.skill_root),
            "skill_script": str(skill_runtime.script_path),
            "approved_catalog": str(skill_runtime.catalog_path),
            "playable_opening_available": bool(cards.get("playable_opening_available")),
            "catalog_source_count": len(catalog.get("sources", [])),
            "catalog_fragment_count": len(catalog.get("fragments", [])),
            "startup_skill_execution": execution,
        }

    @app.get("/api/v1/story-weaver/catalog")
    def get_catalog():
        return service.catalog_response()

    @app.get("/api/v1/story-weaver/intent-cards")
    def get_intent_cards():
        return service.intent_cards_response()

    @app.post("/api/v1/story-weaver/intent/validate")
    def validate_intent(payload: dict[str, Any]):
        return service.validate_answers(payload.get("answers", payload))

    @app.post("/api/v1/story-weaver/materials/search")
    def search_materials(payload: dict[str, Any]):
        return service.search_materials(
            payload.get("intent", payload),
            int(payload.get("count", 10)),
        )

    @app.post("/api/v1/story-weaver/openings/search")
    def search_openings(payload: dict[str, Any]):
        return service.search_openings(payload.get("intent", payload))

    @app.post("/api/v1/stories", status_code=201)
    def create_story(payload: dict[str, Any]):
        run, executions = service.create_run(payload.get("intent", payload))
        return with_executions({"run": run}, executions)

    @app.get("/api/v1/stories")
    def list_stories():
        return {"runs": service.list_runs()}

    @app.get("/api/v1/stories/{run_id}")
    def get_story(run_id: str):
        return {"run": service.get_run(run_id)}

    @app.patch("/api/v1/stories/{run_id}/intent")
    def update_story_intent(run_id: str, payload: dict[str, Any]):
        run, executions = service.update_intent(run_id, payload.get("intent", payload))
        return with_executions({"run": run}, executions)

    @app.put("/api/v1/stories/{run_id}/openings")
    def set_openings(run_id: str, payload: dict[str, Any]):
        run, execution = service.set_opening_candidates(run_id, payload.get("candidates", []))
        return {"run": run, "skill_execution": execution}

    @app.patch("/api/v1/stories/{run_id}/openings/preview")
    def preview_opening(run_id: str, payload: dict[str, Any]):
        run, execution = service.set_preview_opening(run_id, str(payload.get("opening_id") or ""))
        return {"run": run, "skill_execution": execution}

    @app.post("/api/v1/stories/{run_id}/openings/{opening_id}/confirm")
    def confirm_opening(run_id: str, opening_id: str):
        run, executions = service.confirm_opening(run_id, opening_id)
        return with_executions({"run": run}, executions)

    @app.get("/api/v1/stories/{run_id}/nodes/{node_id}")
    def get_node(run_id: str, node_id: str):
        return {"node": service.get_node(run_id, node_id)}

    @app.post("/api/v1/stories/{run_id}/nodes/{node_id}/choose")
    def choose_node(run_id: str, node_id: str, payload: dict[str, Any]):
        if payload.get("custom_text") not in (None, "") or payload.get("choice_id") == "custom":
            raise HTTPException(
                status_code=422,
                detail={"error_code": "CUSTOM_CHOICE_FORBIDDEN", "message": "Story Weaver 只接受 Skill 提供的预设选项。"},
            )
        node, execution = service.choose(run_id, node_id, str(payload.get("choice_id") or ""))
        return {"node": node, "skill_execution": execution}

    @app.get("/api/v1/stories/{run_id}/branch-tree")
    def get_branch_tree(run_id: str):
        return {"branch_tree": service.get_branch_tree(run_id)}

    @app.post("/api/v1/stories/{run_id}/playthroughs")
    def replay(run_id: str):
        playthrough, execution = service.replay(run_id)
        return {"playthrough": playthrough, "skill_execution": execution}

    @app.post("/api/v1/stories/{run_id}/resume")
    def resume(run_id: str):
        run, resume_result = service.resume(run_id)
        return {"run": run, **resume_result}

    @app.get("/api/v1/stories/{run_id}/playthroughs/{playthrough_id}/report")
    def playthrough_report(run_id: str, playthrough_id: str):
        report, execution = service.report(run_id, playthrough_id)
        return report

    @app.post("/api/v1/story-weaver/demo-route")
    def demo_route():
        result, execution = service.demo_route()
        return result

    @app.get("/api/v1/agent/status")
    def agent_status():
        return ZhidaGuidedAgentRuntime.provider_status()

    @app.get("/api/v1/agent/quota")
    def agent_quota():
        client = ZhidaGuidedAgentRuntime(agent_tool_router)
        try:
            return client.quota()
        finally:
            client.close()

    @app.post("/api/v1/agent/story-test")
    def agent_story_test(payload: dict[str, Any]):
        intent = payload.get("intent", payload)
        client = ZhidaGuidedAgentRuntime(agent_tool_router)
        try:
            return client.run_story_test(intent)
        finally:
            client.close()

    @app.post("/api/v1/agent/story-test/stream")
    def agent_story_test_stream(payload: dict[str, Any]):
        intent = payload.get("intent", payload)
        event_queue: queue.Queue[Any] = queue.Queue()
        sentinel = object()

        def publish(event: dict[str, Any]) -> None:
            event_queue.put(event)

        def run_agent() -> None:
            client = None
            try:
                client = ZhidaGuidedAgentRuntime(agent_tool_router, event_callback=publish)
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
                event_queue.put(sentinel)

        def event_stream():
            yield 'event: status\ndata: {"phase":"starting"}\n\n'
            worker = threading.Thread(target=run_agent, daemon=True)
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

    @app.post("/api/v1/agent/conversation/turn")
    def guided_conversation_turn(payload: dict[str, Any]):
        client = ZhidaGuidedAgentRuntime(agent_tool_router, max_turns=6)
        try:
            return client.run_guided_turn(payload)
        finally:
            client.close()

    @app.post("/api/v1/agent/conversation/turn/stream")
    def guided_conversation_turn_stream(payload: dict[str, Any]):
        event_queue: queue.Queue[Any] = queue.Queue()
        sentinel = object()

        def publish(event: dict[str, Any]) -> None:
            event_queue.put(event)

        def run_agent() -> None:
            client = None
            try:
                client = ZhidaGuidedAgentRuntime(
                    agent_tool_router,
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
                event_queue.put(sentinel)

        def event_stream():
            yield 'event: status\ndata: {"phase":"starting"}\n\n'
            worker = threading.Thread(target=run_agent, daemon=True)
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

    return app


app = create_app()
