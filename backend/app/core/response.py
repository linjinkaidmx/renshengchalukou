"""统一 HTTP 响应信封工具（供 main.py 与全局异常处理复用）。"""

from __future__ import annotations

from typing import Any


def envelope(data: Any, request_id: str, code: int = 0, message: str = "ok") -> dict[str, Any]:
    return {"code": code, "message": message, "data": data, "request_id": request_id}
