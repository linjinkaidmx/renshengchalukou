"""新内核 API（/api/v2）：严格对应产品架构蓝图，前后端新契约。

- 前半段 AI 引导对话（入口 Agent）由组员实现，本路由只提供 intent 接入点，
  兼容现有 onboarding 的字段（Intent.from_legacy_intent），组员代码接进来即可。
- 后半段：建局 -> 开局铺 N 层 -> 选择 -> 子树补层 -> 结局，全部走新内核。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from .main_agent import MainAgent
from .models import Intent, StoryRun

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
    """开局：浇死身份锚 + 铺根下 N 层。"""
    run = _get_run(run_id)
    if run.intent is None:
        raise HTTPException(status_code=400, detail="INTENT_MISSING")
    root = await _AGENT.open_story(run)
    return {
        "run": run.model_dump(mode="json"),
        "root": _AGENT.node_view(run, root.node_id),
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
async def get_ledger(run_id: str, path_id: str | None = None) -> dict[str, Any]:
    run = _get_run(run_id)
    current = run.tree.nodes.get(run.tree.current_node_id or "")
    active_path = path_id or (current.path_id if current else "root")
    ledger = run.ledger.model_dump(mode="json")
    ledger["characterProfiles"] = run.ledger.character_profiles(active_path)
    return {"ledger": ledger, "path_id": active_path}


@router.get("/stories/{run_id}")
async def get_story(run_id: str) -> dict[str, Any]:
    run = _get_run(run_id)
    payload = run.model_dump(mode="json")
    current = run.tree.nodes.get(run.tree.current_node_id or "")
    active_path = current.path_id if current else "root"
    payload["ledger"]["characterProfiles"] = run.ledger.character_profiles(active_path)
    return {"run": payload}


@router.get("/stories")
async def list_stories() -> dict[str, Any]:
    runs = sorted(_RUNS.values(), key=lambda r: r.updated_at, reverse=True)
    return {"runs": [r.model_dump(mode="json") for r in runs]}
