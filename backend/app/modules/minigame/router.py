"""小游戏过场挑战与等待试玩路由（/api/v2/stories/*/minigame*, /api/v2/minigames/*）。"""

from __future__ import annotations

import asyncio
from datetime import timezone, timedelta
import secrets
from typing import Any
import uuid

from fastapi import APIRouter, Depends, HTTPException

from app.common import deps
from app.core.exceptions import LLMCallError
from app.modules.auth.service import Actor, get_actor
from app.modules.minigame.context import (
    build_preview_dino_runner_config,
    build_preview_evidence_desk_config,
    build_preview_memory_sequence_config,
)
from app.modules.minigame.registry import (
    DEFAULT_MINIGAME_REGISTRY,
    MINIGAME_PRESETS,
    MiniGameNotFound,
    MiniGameValidationError,
    get_minigame_preset,
    list_minigame_catalog,
)
from app.modules.minigame.service import MiniGameError
from app.modules.story.models import MiniGameSession, utc_now

router = APIRouter(tags=["minigame"])


@router.post("/stories/{run_id}/nodes/{node_id}/choices/{choice_id}/minigame/start")
async def start_minigame(
    run_id: str,
    node_id: str,
    choice_id: str,
    payload: dict[str, Any],
    actor: Actor = Depends(get_actor),
) -> dict[str, Any]:
    run = deps._get_run(run_id, actor)
    try:
        session = await deps._MINIGAMES.start(
            run,
            node_id,
            choice_id,
            str(payload.get("client_request_id") or ""),
            deps._AGENT,
        )
    except MiniGameError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))
    return {"session": session.public_dump()}


@router.get("/stories/{run_id}/minigame-sessions/{session_id}")
async def resume_minigame(run_id: str, session_id: str, actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    run = deps._get_run(run_id, actor)
    try:
        session = await deps._MINIGAMES.resume(run, session_id, deps._AGENT)
    except MiniGameError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))
    return {"session": session.public_dump()}


@router.post("/stories/{run_id}/minigame-sessions/{session_id}/complete")
async def complete_minigame(
    run_id: str,
    session_id: str,
    payload: dict[str, Any],
    actor: Actor = Depends(get_actor),
) -> dict[str, Any]:
    run = deps._get_run(run_id, actor)
    answer = payload.get("answer")
    if answer is not None and not isinstance(answer, dict):
        raise HTTPException(status_code=400, detail="MINIGAME_ANSWER_MUST_BE_OBJECT")
    raw_commit = payload.get("commit", True)
    if not isinstance(raw_commit, bool):
        raise HTTPException(status_code=400, detail="MINIGAME_COMMIT_MUST_BE_BOOL")
    try:
        session, node = await deps._MINIGAMES.complete(
            run, session_id, answer, deps._AGENT, commit=raw_commit
        )
    except MiniGameError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))
    except LLMCallError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
    node_id = node.node_id if node is not None else session.next_node_id
    node_view = deps._AGENT.node_view(run, node_id) if node_id else None
    return {
        "session": session.public_dump(),
        "result": session.result,
        "resolved_choice_id": session.resolved_choice_id,
        "node": node_view,
        "status": run.status,
        "completed": run.status == "completed",
        "ending": run.ending_text if run.status == "completed" else None,
    }


@router.get("/minigames/catalog")
async def get_minigame_catalog() -> dict[str, Any]:
    """返回全部可游玩过场小游戏目录（供小游戏实验室展示与直接试玩）。"""
    return {"games": list_minigame_catalog()}


@router.get("/minigames/records")
async def get_minigame_records(actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    records = await asyncio.to_thread(deps._RUNS.minigame_records, actor)
    titles = {item["type"]: item["title"] for item in list_minigame_catalog()}
    for row in records:
        row["title"] = titles.get(row["game_type"], row["game_type"])
    return {"records": records}


@router.post("/minigames/preview/start")
async def start_minigame_preview(payload: dict[str, Any], actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    """记录实验室或等待期间的独立试玩，与故事树、因果账本完全隔离。"""
    raw_type = str(payload.get("game_type") or "").strip()
    is_random = raw_type.lower() == "random" or (not raw_type and payload.get("random") is True)
    if not raw_type and not is_random:
        raise HTTPException(status_code=400, detail="MINIGAME_TYPE_REQUIRED")
    try:
        if is_random:
            raw_excludes = payload.get("exclude_types")
            excluded = (
                {str(item).strip() for item in raw_excludes if isinstance(item, str) and item.strip()}
                if isinstance(raw_excludes, list)
                else set()
            )
            pool = [item for item in MINIGAME_PRESETS if item["type"] not in excluded]
            picked = secrets.choice(pool or MINIGAME_PRESETS)
            game_type = str(picked["type"])
            preset = get_minigame_preset(game_type)
        else:
            game_type = raw_type
            preset = get_minigame_preset(game_type)
        adapter = DEFAULT_MINIGAME_REGISTRY.get(game_type)
        title = str(preset["title"])
        config = dict(preset["config"])
        if game_type == "memory_sequence":
            title, config = build_preview_memory_sequence_config()
        elif game_type == "evidence_desk":
            title, config = build_preview_evidence_desk_config()
        elif game_type == "dino_runner":
            title, config = build_preview_dino_runner_config()
        challenge = adapter.create_challenge(config)
    except MiniGameNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except MiniGameValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    now = utc_now()
    deps._prune_preview_sessions(now)
    session_id = f"mg-preview-{uuid.uuid4().hex}"
    session = MiniGameSession(
        session_id=session_id,
        run_id="preview",
        node_id="preview",
        choice_id=game_type,
        game_type=game_type,
        title=title,
        status="pending",
        challenge_payload=challenge.challenge_payload,
        expected_answer=challenge.expected_answer,
        failure_choice_id="preview-fallback",
        client_request_id=session_id,
        display_deadline=None,
        expires_at=now + timedelta(minutes=15),
        created_at=now,
    )
    await asyncio.to_thread(deps._RUNS.start_preview_play, session_id, game_type, now.isoformat(), actor)
    deps._PREVIEW_SESSIONS[session_id] = session
    return {"session": session.public_dump()}


@router.post("/minigames/preview/{session_id}/submit")
async def submit_minigame_preview(
    session_id: str, payload: dict[str, Any], actor: Actor = Depends(get_actor)
) -> dict[str, Any]:
    """用原游戏裁判结算本次试玩。"""
    session = deps._PREVIEW_SESSIONS.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="MINIGAME_PREVIEW_NOT_FOUND")
    now = utc_now()
    expires_at = (
        session.expires_at
        if session.expires_at.tzinfo is not None
        else session.expires_at.replace(tzinfo=timezone.utc)
    )
    if now >= expires_at or session.status != "pending":
        deps._PREVIEW_SESSIONS.pop(session_id, None)
        raise HTTPException(status_code=409, detail="MINIGAME_SESSION_EXPIRED")

    answer = payload.get("answer")
    if not isinstance(answer, dict):
        raise HTTPException(status_code=400, detail="MINIGAME_ANSWER_MUST_BE_OBJECT")
    try:
        adapter = DEFAULT_MINIGAME_REGISTRY.get(session.game_type)
        judge_with_score = getattr(adapter, "judge_with_score", None)
        if judge_with_score:
            passed, score = judge_with_score(answer, session.expected_answer)
        else:
            passed, score = adapter.validate_answer(answer, session.expected_answer), None
    except (MiniGameNotFound, MiniGameValidationError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    finished = await asyncio.to_thread(
        deps._RUNS.finish_preview_play, session_id, now.isoformat(), passed, score, actor
    )
    if not finished:
        raise HTTPException(status_code=403, detail="MINIGAME_PREVIEW_NOT_OWNED")
    session.result = "passed" if passed else "failed"
    session.status = "committed"
    session.resolved_choice_id = session.choice_id if passed else session.failure_choice_id
    session.completed_at = now
    deps._PREVIEW_SESSIONS.pop(session_id, None)
    return {"session": session.public_dump(), "score": score}
