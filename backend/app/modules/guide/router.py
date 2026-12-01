"""引导对话、题材清单与健康检查路由（/api/v2/health, /genres, /guide/chat）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.common import deps
from app.core.config import get_settings
from app.modules.guide.prompts import list_genres

router = APIRouter(tags=["guide"])


@router.get("/health")
async def health() -> dict[str, Any]:
    settings = get_settings()
    return {
        "status": "ok",
        "kernel": "core-v2-blueprint",
        "mode": "heuristic" if settings.use_mock_llm else "live_llm",
        "runs": len(deps._RUNS),
    }


@router.get("/genres")
async def get_genres() -> dict[str, Any]:
    """返回全部可选题材提示词规范（供前端展示与选择）。"""
    return {"genres": list_genres()}


@router.post("/guide/chat")
async def guide_chat(payload: dict[str, Any]) -> dict[str, Any]:
    """入口对话（Skill 驱动）：表一收集 → 表二推导 → 表三定死 → 缺口追问 → 确认交付。"""
    messages = payload.get("messages") or []
    tables = payload.get("tables")
    if tables is None:
        tables = payload.get("intent")
    answers = payload.get("answers")
    meta = payload.get("meta")
    if not isinstance(messages, list):
        raise HTTPException(status_code=400, detail="INVALID_GUIDE_MESSAGES")
    if tables is not None and not isinstance(tables, dict):
        raise HTTPException(status_code=400, detail="INVALID_GUIDE_TABLES")
    if answers is not None and not isinstance(answers, dict):
        raise HTTPException(status_code=400, detail="INVALID_GUIDE_ANSWERS")
    if meta is not None and not isinstance(meta, dict):
        raise HTTPException(status_code=400, detail="INVALID_GUIDE_META")
    return await deps._AGENT.guide_chat_agent.chat_turn(
        messages,
        tables,
        confirmed=bool(payload.get("confirmed")),
        answers=answers,
        meta=meta,
    )
