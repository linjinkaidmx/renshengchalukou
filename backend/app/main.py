"""FastAPI 应用主入口：
- 统一生成 X-Request-ID
- 通过 app.core.exceptions 注册统一异常处理
- 通过 app.modules.api_v2_router 挂载各业务模块路由（/api/v2）
- 挂载静态资产（/assets, /music）与健康检查路由
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.core.config import ASSETS_CACHE_DIR, MUSIC_DIR, get_settings
from app.core.exceptions import register_exception_handlers
from app.modules import api_v2_router
from app.modules.voice.service import close_keepalive_tts_client, warmup_tts_service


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

    register_exception_handlers(app)
    app.include_router(api_v2_router)

    assets_dir = ASSETS_CACHE_DIR
    assets_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    music_dir = MUSIC_DIR / "approved"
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
