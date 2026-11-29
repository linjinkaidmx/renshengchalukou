"""
FastAPI 应用主入口：
- 统一生成 X-Request-ID
- 统一转换 RequestValidationError 与核心异常为 JSON 信封
- 仅挂载 v2 主线内核（/api/v2）与健康检查路由
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.core.http_envelope import envelope
from app.core.llm_gateway import LLMCallError
from app.core.tts_service import close_keepalive_tts_client, warmup_tts_service


@asynccontextmanager
async def _app_lifespan(_app: FastAPI):
    warmup_task = asyncio.create_task(warmup_tts_service())
    try:
        yield
    finally:
        if not warmup_task.done():
            warmup_task.cancel()
        await close_keepalive_tts_client()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="人生岔路口 · Multi-Agent 叙事引擎",
        version="0.2.0",
        docs_url="/docs" if settings.app_env == "dev" else None,
        lifespan=_app_lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_allow_origins_list(),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID"],
    )

    @app.middleware("http")
    async def attach_request_id(request: Request, call_next):
        req_id = request.headers.get("X-Request-ID") or f"req_{uuid4().hex[:12]}"
        request.state.request_id = req_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = req_id
        return response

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

    # 主线内核 v2（产品架构蓝图 v2）：中枢 + 账本三表 + 滑动窗口树
    from app.core.api import router as core_router

    app.include_router(core_router)

    # 生图资产静态挂载：/assets/xxx.webp -> backend/public/assets/xxx.webp。
    # 始终创建目录并挂载，确保纯本地静态库模式与热更新开图都能直接对外服务 /assets。
    from pathlib import Path
    from fastapi.staticfiles import StaticFiles

    assets_dir = Path(__file__).resolve().parents[1] / "public" / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    # BGM 曲库静态挂载：/music/xxx.mp3 -> backend/music_library/approved/xxx.mp3。
    # 只暴露正式曲；候选池文件不对外。目录不存在时跳过，不影响主服务。
    music_dir = Path(__file__).resolve().parents[1] / "music_library" / "approved"
    if music_dir.is_dir():
        app.mount("/music", StaticFiles(directory=str(music_dir)), name="music")

    @app.get("/", include_in_schema=False)
    async def root_info() -> dict[str, Any]:
        cur = get_settings()
        return {
            "service": "人生岔路口 · Multi-Agent 叙事引擎",
            "version": "0.2.0",
            "api_prefix": "/api/v2",
            "health": "/health",
            "docs": "/docs" if cur.app_env == "dev" else None,
        }

    @app.get("/health")
    async def health() -> dict[str, Any]:
        cur = get_settings()
        missing_key = cur.strict_llm and cur.use_mock_llm
        return {
            "status": "misconfigured" if missing_key else "ok",
            "mode": "heuristic" if cur.use_mock_llm else "live_llm",
            "strict_llm": cur.strict_llm,
            "model": cur.active_llm_model,
        }

    return app


app = create_app()
