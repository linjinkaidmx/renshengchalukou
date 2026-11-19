"""新内核 API（/api/v2）：严格对应产品架构蓝图，前后端新契约。

- 前半段 AI 引导对话（入口 Agent）由组员实现，本路由只提供 intent 接入点，
  兼容现有 onboarding 的字段（Intent.from_legacy_intent），组员代码接进来即可。
- 后半段：建局 -> 开局铺 N 层 -> 选择 -> 子树补层 -> 结局，全部走新内核。
"""

from __future__ import annotations

import json
from typing import Any, AsyncIterator

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from .genre_prompts import list_genres
from .main_agent import MainAgent
from .models import Intent, StoryRun
from .pipeline.schemas import CandidateChoiceSpec, ContinuityContext
from .pipeline.story_validator_agent import StoryValidatorAgent

router = APIRouter(prefix="/api/v2", tags=["core-v2"])

# 单机内存仓储（后续可替换为持久化）
_RUNS: dict[str, StoryRun] = {}
_AGENT = MainAgent()


def _get_run(run_id: str) -> StoryRun:
    run = _RUNS.get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"RUN_NOT_FOUND: {run_id}")
    return run


@router.get("/health")
async def health() -> dict[str, Any]:
    from ..config import get_settings
    settings = get_settings()
    return {
        "status": "ok",
        "kernel": "core-v2-blueprint",
        "mode": "heuristic" if settings.use_mock_llm else "live_llm",
        "runs": len(_RUNS),
    }


@router.get("/genres")
async def get_genres() -> dict[str, Any]:
    """返回全部可选题材提示词规范（供前端展示与选择）。"""
    return {"genres": list_genres()}


@router.post("/intent")
async def submit_intent(payload: dict[str, Any]) -> dict[str, Any]:
    """入口对接点：接收 AI 引导对话产出的 Intent（或现有 onboarding 字段）。"""
    intent = Intent.from_legacy_intent(payload.get("intent") or payload)
    return {"intent": intent.model_dump()}


@router.post("/stories")
async def create_story(payload: dict[str, Any]) -> dict[str, Any]:
    raw = payload.get("intent") or payload
    intent = Intent.from_legacy_intent(raw)
    run = _AGENT.create_run(
        intent,
        entry_mode=str(payload.get("entry_mode") or "guided"),
        user_id=payload.get("user_id"),
        anon_token=payload.get("anon_token"),
    )
    _RUNS[run.run_id] = run
    return {"run": run.model_dump(mode="json")}


@router.post("/stories/{run_id}/opening")
async def open_story(run_id: str) -> dict[str, Any]:
    """兼容开局：自动选定 Top 3 中最优开头为定基文并推进建蓝图。"""
    run = _get_run(run_id)
    if run.intent is None:
        raise HTTPException(status_code=400, detail="INTENT_MISSING")
    root = await _AGENT.open_story(run)
    return {
        "run": run.model_dump(mode="json"),
        "root": _AGENT.node_view(run, root.node_id),
    }


@router.post("/stories/{run_id}/openings")
async def prepare_openings(run_id: str) -> dict[str, Any]:
    """首次仅搜索 5 篇原帖并筛出 Top 3，返回 3 个开场候选供读者选定定基文。"""
    run = _get_run(run_id)
    if run.intent is None:
        raise HTTPException(status_code=400, detail="INTENT_MISSING")
    candidates = await _AGENT.prepare_openings(run)
    return {
        "run": run.model_dump(mode="json"),
        "candidates": [c.model_dump(mode="json") for c in candidates],
    }


@router.post("/stories/{run_id}/openings/{opening_id}/confirm")
async def confirm_opening(run_id: str, opening_id: str) -> dict[str, Any]:
    """选定开场作为定基文并完成收集循环、防 OOC 改写、题材润色与分支点抓取。"""
    run = _get_run(run_id)
    if run.intent is None:
        raise HTTPException(status_code=400, detail="INTENT_MISSING")
    try:
        root = await _AGENT.confirm_opening(run, opening_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return {
        "run": run.model_dump(mode="json"),
        "root": _AGENT.node_view(run, root.node_id),
        "blueprint": run.blueprint.model_dump(mode="json") if run.blueprint else None,
    }


@router.post("/stories/{run_id}/openings/{opening_id}/confirm/stream")
async def confirm_opening_stream(run_id: str, opening_id: str) -> StreamingResponse:
    """SSE 进度推送版确认开局：实时报告完整性检查 -> 补搜续集 -> 抽原型 -> 改写润色 -> 抓分支点 -> 逻辑校验。"""
    run = _get_run(run_id)
    if run.intent is None:
        raise HTTPException(status_code=400, detail="INTENT_MISSING")

    async def event_stream() -> AsyncIterator[str]:
        try:
            async for ev in _AGENT.confirm_opening_stream(run, opening_id):
                payload = json.dumps(ev.get("data") or {}, ensure_ascii=False)
                yield f"event: {ev.get('event', 'progress')}\ndata: {payload}\n\n"
        except Exception as exc:  # noqa: BLE001
            err_payload = json.dumps({"message": str(exc)}, ensure_ascii=False)
            yield f"event: error\ndata: {err_payload}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.get("/stories/{run_id}/blueprint")
async def get_blueprint(run_id: str) -> dict[str, Any]:
    run = _get_run(run_id)
    return {
        "blueprint": run.blueprint.model_dump(mode="json") if run.blueprint else None,
    }


@router.post("/continuity/check")
async def check_continuity(payload: dict[str, Any]) -> dict[str, Any]:
    """独立调用故事时间线与上下文逻辑校验子 Agent 检查并可选修复候选选项。"""
    try:
        context = ContinuityContext.model_validate(payload.get("context") or {})
        choices = [
            CandidateChoiceSpec.model_validate(item)
            for item in (payload.get("choices") or [])
        ]
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"INVALID_CONTINUITY_PAYLOAD: {exc}")

    repair = bool(payload.get("repair", True))
    validator = StoryValidatorAgent()
    if repair:
        repaired_choices, report = await validator.audit_and_repair_choices(context, choices)
        return {
            "report": report.model_dump(mode="json"),
            "choices": [c.model_dump(mode="json") for c in repaired_choices],
        }
    report = await validator.audit_choices(context, choices)
    return {
        "report": report.model_dump(mode="json"),
        "choices": [c.model_dump(mode="json") for c in choices],
    }


@router.get("/stories/{run_id}/nodes/{node_id}")
async def get_node(run_id: str, node_id: str) -> dict[str, Any]:
    run = _get_run(run_id)
    node = _AGENT.node_view(run, node_id)
    if not node:
        raise HTTPException(status_code=404, detail="NODE_NOT_FOUND")
    return {"node": node}


@router.post("/stories/{run_id}/nodes/{node_id}/choose")
async def choose_node(
    run_id: str, node_id: str, payload: dict[str, Any]
) -> dict[str, Any]:
    """用户选择 -> 子树批量补一层 -> 账本写回 -> 结局判定。"""
    run = _get_run(run_id)
    choice_id = str(payload.get("choice_id") or "")
    if not choice_id:
        raise HTTPException(status_code=400, detail="CHOICE_ID_REQUIRED")
    try:
        node = await _AGENT.choose(run, node_id, choice_id)
    except KeyError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {
        "node": _AGENT.node_view(run, node.node_id),
        "status": run.status,
        "completed": run.status == "completed",
        "ending": run.ending_text if run.status == "completed" else None,
        "ending_pages": node.pages if run.status == "completed" else None,
    }


@router.post("/stories/{run_id}/finish")
async def finish_story(run_id: str) -> dict[str, Any]:
    """手动收束（可选；正常由结局判定自动触发）。"""
    run = _get_run(run_id)
    ending = await _AGENT.finish(run)
    return {"ending": ending, "sources": run.sources}


@router.get("/stories/{run_id}/tree")
async def get_tree(run_id: str) -> dict[str, Any]:
    run = _get_run(run_id)
    return {"tree": _AGENT.tree_view(run)}


@router.get("/stories/{run_id}/ledger")
async def get_ledger(run_id: str) -> dict[str, Any]:
    run = _get_run(run_id)
    return {"ledger": run.ledger.model_dump(mode="json")}


@router.get("/stories/{run_id}")
async def get_story(run_id: str) -> dict[str, Any]:
    run = _get_run(run_id)
    return {"run": run.model_dump(mode="json")}


@router.get("/stories")
async def list_stories() -> dict[str, Any]:
    runs = sorted(_RUNS.values(), key=lambda r: r.updated_at, reverse=True)
    return {"runs": [r.model_dump(mode="json") for r in runs]}
