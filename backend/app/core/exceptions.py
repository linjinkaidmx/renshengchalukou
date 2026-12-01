"""统一核心异常定义与 FastAPI 全局异常处理器注册。"""

from __future__ import annotations

from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.core.response import envelope


class LLMCallError(RuntimeError):
    """强制 LLM 模式下，未配置密钥或上游大模型调用/解析失败时抛出的显式异常（严禁静默降级）。"""

    def __init__(self, message: str, *, status_code: int = 502) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def register_exception_handlers(app: FastAPI) -> None:
    """为 FastAPI 实例注册统一请求校验、LLM 与兜底异常处理器。"""

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        req_id = getattr(request.state, "request_id", f"req_{uuid4().hex[:8]}")
        return JSONResponse(
            status_code=400,
            content=envelope(
                None,
                req_id,
                code=10001,
                message=f"参数校验失败: {exc.errors()[0].get('msg', 'invalid')}",
            ),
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
