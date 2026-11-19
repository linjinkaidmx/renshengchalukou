"""
FastAPI 应用主入口：
- 统一生成 X-Request-ID
- 按 docs/api-spec.md §5.2 将 RequestValidationError (422) 与 EngineError 转为统一 JSON 信封
- 按 APP_ENV 决定是否挂载 /api/v1/debug/* 路由
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse

from app.api.v1.agent_routes import router as agent_router
from app.api.v1.narrative_routes import container, debug_router, envelope, router
from app.api.v1.story_weaver_bridge import BridgeError
from app.engine.agents.base_agent import LLMCallError
from app.engine.orchestrator import EngineError
from app.story_weaver_agent.agent_runtime import AgentRuntimeError
from app.story_weaver_agent.service import ServiceError


def create_app() -> FastAPI:
    app = FastAPI(
        title="人生岔路口 · Multi-Agent 叙事引擎",
        version="0.2.0",
        docs_url="/docs" if container.settings.app_env == "dev" else None,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            container.settings.frontend_base_url,
            "http://127.0.0.1:5173",
            "http://localhost:5173",
            "http://127.0.0.1:5174",
            "http://127.0.0.1:5175",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID", "X-Story-Weaver-Engine"],
    )

    @app.middleware("http")
    async def attach_request_id(request: Request, call_next):
        req_id = request.headers.get("X-Request-ID") or f"req_{uuid4().hex[:12]}"
        request.state.request_id = req_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = req_id
        return response

    @app.exception_handler(EngineError)
    async def engine_error_handler(request: Request, exc: EngineError) -> JSONResponse:
        req_id = getattr(request.state, "request_id", f"req_{uuid4().hex[:8]}")
        return JSONResponse(
            status_code=exc.http_status,
            content=envelope(None, req_id, code=exc.code, message=exc.message),
            headers={"X-Request-ID": req_id},
        )

    @app.exception_handler(BridgeError)
    async def bridge_error_handler(request: Request, exc: BridgeError) -> JSONResponse:
        req_id = getattr(request.state, "request_id", f"req_{uuid4().hex[:8]}")
        return JSONResponse(
            status_code=exc.status_code,
            content={"ok": False, "error_code": exc.error_code, "message": exc.message},
            headers={"X-Request-ID": req_id},
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        req_id = getattr(request.state, "request_id", f"req_{uuid4().hex[:8]}")
        return JSONResponse(
            status_code=400,
            content=envelope(None, req_id, code=10001, message=f"参数校验失败: {exc.errors()[0].get('msg', 'invalid')}"),
            headers={"X-Request-ID": req_id},
        )

    @app.exception_handler(LLMCallError)
    async def llm_error_handler(request: Request, exc: LLMCallError) -> JSONResponse:
        req_id = getattr(request.state, "request_id", f"req_{uuid4().hex[:8]}")
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "ok": False,
                "code": 50200,
                "error_code": "LLM_CALL_FAILED",
                "message": exc.message,
                "request_id": req_id,
            },
            headers={"X-Request-ID": req_id},
        )

    @app.exception_handler(Exception)
    async def fallback_error_handler(request: Request, exc: Exception) -> JSONResponse:
        req_id = getattr(request.state, "request_id", f"req_{uuid4().hex[:8]}")
        return JSONResponse(
            status_code=500,
            content=envelope(None, req_id, code=50000, message=f"服务内部错误: {exc}"),
            headers={"X-Request-ID": req_id},
        )

    @app.exception_handler(AgentRuntimeError)
    async def agent_runtime_error_handler(request: Request, exc: AgentRuntimeError) -> JSONResponse:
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
    async def service_error_handler(request: Request, exc: ServiceError) -> JSONResponse:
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

    app.include_router(router)
    app.include_router(agent_router)
    # 新内核（产品架构蓝图 v2）：严格按中枢 + 账本三表 + 滑动窗口树
    from app.core.api import router as core_router
    app.include_router(core_router)
    if container.settings.app_env == "dev":
        app.include_router(debug_router)

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def playground_home() -> HTMLResponse:
        html_path = Path(__file__).resolve().parent / "web_playground.html"
        return HTMLResponse(content=html_path.read_text(encoding="utf-8"))

    @app.get("/health")
    async def health() -> dict[str, Any]:
        missing_key = container.settings.strict_llm and container.settings.use_mock_llm
        return {
            "status": "misconfigured" if missing_key else "ok",
            "mode": "heuristic" if container.settings.use_mock_llm else "live_llm",
            "strict_llm": container.settings.strict_llm,
            "model": container.settings.active_llm_model,
        }

    return app


app = create_app()
