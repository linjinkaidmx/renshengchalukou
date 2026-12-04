"""故事主流程、分支树、账本、人物音色与存档管理路由（/api/v2/stories*, /continuity/check）。"""

from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.common import deps
from app.core.config import get_settings
from app.core.exceptions import LLMCallError
from app.modules.auth.service import Actor, get_actor
from app.modules.community.router import prepare_story_share, resolve_author_nickname
from app.modules.guide.service import derive_initial_gap
from app.modules.story.agents.schemas import CandidateChoiceSpec, ContinuityContext, NarrativeGap
from app.modules.story.agents.validator import StoryValidatorAgent
from app.modules.story.characters import CharacterRegistry
from app.modules.story.models import Intent, StoryNode, StoryRun, utc_now
from app.modules.voice.service import TTSService, known_voice_age_group, normalize_gender_hint
from app.modules.voice.speech_parser import ensure_story_voice_bindings

router = APIRouter(tags=["story"])


async def _prepare_saved_voices(run: StoryRun) -> None:
    if not run.tree.nodes or not run.ledger.persons:
        return
    tts = TTSService()
    catalog = tts.get_cached_voices() or await tts.fetch_voices_safe()
    async with deps._AGENT.run_lock(run.run_id):
        current = run.tree.nodes.get(run.tree.current_node_id or "")
        if ensure_story_voice_bindings(run, [], path_id=current.path_id if current else "root",
                                       tts_service=tts, voices=catalog):
            await deps._RUNS.save_async(run)



def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _stream_response(events: AsyncIterator[str]) -> StreamingResponse:
    return StreamingResponse(
        events,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _opening_job(run: StoryRun, kind: str, factory) -> tuple[asyncio.Task, list[dict[str, Any]], str]:
    """Share one opening producer per run across reconnecting clients and endpoints."""
    existing = deps._OPEN_JOBS.get(run.run_id)
    if existing is not None and not existing[0].done():
        if existing[2] != kind:
            raise HTTPException(status_code=409, detail="已有开局生成任务，请继续原开局")
        return existing
    events: list[dict[str, Any]] = []
    deps._AGENT._opening_active.add(run.run_id)

    async def produce() -> None:
        try:
            await deps._save_run(run)
            async with asyncio.timeout(240):
                async for ev in factory():
                    events.append(ev)
        except Exception as exc:
            code = exc.status_code if isinstance(exc, LLMCallError) else 500
            message = "开局生成超时，可继续重试" if isinstance(exc, TimeoutError) else str(exc)
            events.append({"event": "error", "data": {"code": code, "message": message}})
        finally:
            try:
                await deps._save_run(run)
            finally:
                deps._AGENT._opening_active.discard(run.run_id)

    task = asyncio.create_task(produce())
    job = (task, events, kind)
    deps._OPEN_JOBS[run.run_id] = job

    def cleanup(t: asyncio.Task) -> None:
        if deps._OPEN_JOBS.get(run.run_id, (None,))[0] is t:
            deps._OPEN_JOBS.pop(run.run_id, None)
        if not t.cancelled():
            t.exception()

    task.add_done_callback(cleanup)
    return job


async def _subscribe_opening(job) -> AsyncIterator[str]:
    task, events, _ = job
    offset = 0
    last_ping = asyncio.get_running_loop().time()
    while True:
        while offset < len(events):
            ev = events[offset]
            offset += 1
            last_ping = asyncio.get_running_loop().time()
            yield _sse(ev.get("event", "progress"), ev.get("data") or {})
        if task.done():
            break
        now = asyncio.get_running_loop().time()
        if now - last_ping >= 10:
            last_ping = now
            yield ": ping\n\n"
        await asyncio.wait({task}, timeout=0.2)


def _committed_opening(run: StoryRun) -> dict[str, Any] | None:
    node = run.tree.nodes.get(run.tree.current_node_id)
    if node is not None:
        return deps._AGENT.node_view(run, node.node_id)
    if run.tree.nodes or run.entered_node_ids or run.pending_choice:
        raise HTTPException(status_code=409, detail="存档节点不完整，已保留原有分支")
    return None


def _confirmed_opening_job(run: StoryRun, opening_id: str):
    existing = deps._OPEN_JOBS.get(run.run_id)
    kind = "confirm:" + opening_id
    if existing is not None and not existing[0].done():
        if existing[2] != kind:
            raise HTTPException(status_code=409, detail="已有开局生成任务，请继续原开局")
        return existing
    selected = run.opening_id or (run.blueprint.selected_opening_id if run.blueprint else None)
    if selected and selected != opening_id:
        raise HTTPException(status_code=409, detail="请继续已选定的开局")
    if not run.blueprint or not any(c.opening_id == opening_id for c in run.blueprint.opening_candidates):
        raise HTTPException(status_code=404, detail="开场候选不存在")
    run.opening_id = opening_id
    run.blueprint.selected_opening_id = opening_id
    return _opening_job(run, kind, lambda: deps._AGENT.confirm_opening_stream(run, opening_id))


def _confirmation_payload(run: StoryRun, node: dict[str, Any]) -> dict[str, Any]:
    return {
        "run": run.public_dump(),
        "root": node,
        "blueprint": run.blueprint.public_dump() if run.blueprint else None,
    }


async def _wait_for_confirmation(run: StoryRun, opening_id: str) -> dict[str, Any]:
    node = _committed_opening(run)
    if node is not None:
        return _confirmation_payload(run, node)
    task, events, _ = _confirmed_opening_job(run, opening_id)
    await asyncio.shield(task)
    for ev in reversed(events):
        if ev.get("event") == "done":
            return ev["data"]
        if ev.get("event") == "error":
            data = ev["data"]
            raise HTTPException(status_code=data.get("code", 500), detail=data.get("message", "开局生成失败"))
    raise HTTPException(status_code=500, detail="开局生成未完成")


def _choice_response(run: StoryRun, node: StoryNode) -> dict[str, Any]:
    return {
        "node": deps._AGENT.node_view(run, node.node_id),
        "status": run.status,
        "completed": run.status == "completed",
        "ending": run.ending_text if run.status == "completed" else None,
        "ending_pages": node.pages if run.status == "completed" else None,
        "branch_retrieval": node.branch_retrieval,
        "prefetched_hit": node.prefetched,
        "navigation_epoch": run.navigation_epoch,
    }


def _choice_args(payload: dict[str, Any]) -> tuple[str | None, str | None, str | None, int | None]:
    choice_id = str(payload.get("choice_id") or "").strip() or None
    custom_choice = str(payload.get("custom_choice") or "").strip() or None
    if not choice_id and not custom_choice:
        raise HTTPException(status_code=400, detail="CHOICE_OR_CUSTOM_REQUIRED")
    request_id = str(payload.get("request_id") or "").strip()[:128] or None
    epoch = payload.get("navigation_epoch")
    if epoch is not None and (not isinstance(epoch, int) or isinstance(epoch, bool) or epoch < 0):
        raise HTTPException(status_code=400, detail="INVALID_NAVIGATION_EPOCH")
    return choice_id, custom_choice, request_id, epoch


@router.post("/stories")
async def create_story(payload: dict[str, Any], actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    raw = payload.get("intent") or payload
    raw_tables = payload.get("tables") or (raw.get("tables") if isinstance(raw, dict) else None)
    if isinstance(raw_tables, dict) and str(raw_tables.get("schema_version") or "").startswith("story-weaver.intent"):
        intent = Intent.from_blueprint_tables(raw_tables)
    else:
        intent = Intent.from_legacy_intent(raw)
    gap_raw = payload.get("narrative_gap")
    gap: NarrativeGap | None = None
    if isinstance(gap_raw, dict):
        try:
            gap = NarrativeGap.model_validate(gap_raw)
        except Exception:
            gap = None
    if gap is None and isinstance(raw_tables, dict):
        gap = derive_initial_gap(raw_tables)
    run = deps._AGENT.create_run(
        intent,
        entry_mode=str(payload.get("entry_mode") or "guided"),
        user_id=actor.user_id,
        anon_token=actor.anon_token,
        enable_minigames=payload.get("enable_minigames") is True,
        narrative_gap=gap,
        blueprint_tables=raw_tables if isinstance(raw_tables, dict) else None,
    )
    await deps._save_run(run)
    return {"run": run.public_dump()}


@router.post("/stories/{run_id}/quick-open/stream")
async def quick_open_stream(run_id: str, actor: Actor = Depends(get_actor)) -> StreamingResponse:
    """One detached opening producer; reconnecting readers replay existing events."""
    run = deps._get_run(run_id, actor)
    existing = deps._OPEN_JOBS.get(run_id)
    if existing is not None and not existing[0].done():
        if existing[2] != "quick":
            raise HTTPException(status_code=409, detail="已有开局生成任务，请继续原开局")
        return _stream_response(_subscribe_opening(existing))
    node = _committed_opening(run)
    if node is not None:
        async def replay() -> AsyncIterator[str]:
            yield _sse("done", {"run": run.public_dump(), "node": node, "choices": node["choices"]})
        return _stream_response(replay())
    if run.intent is None:
        raise HTTPException(status_code=400, detail="INTENT_MISSING")
    if not get_settings().fast_open:
        raise HTTPException(status_code=409, detail="FAST_OPEN_DISABLED")
    if run.opening_id or (run.blueprint and run.blueprint.selected_opening_id) or run.status not in ("intent", "opening", "running"):
        raise HTTPException(status_code=409, detail="已有选定开局，请继续原开局")
    job = _opening_job(run, "quick", lambda: deps._AGENT.quick_open_stream(run))
    return _stream_response(_subscribe_opening(job))


@router.post("/stories/{run_id}/opening")
async def open_story(run_id: str, actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    """兼容开局：自动选定最佳候选，复用已有开局或生成任务。"""
    run = deps._get_run(run_id, actor)
    node = _committed_opening(run)
    if node is not None:
        return {"run": run.public_dump(), "root": node}
    if run.intent is None:
        raise HTTPException(status_code=400, detail="INTENT_MISSING")
    selected = run.opening_id or (run.blueprint.selected_opening_id if run.blueprint else None)
    if not selected:
        await prepare_openings(run_id, actor)
        if not run.blueprint or not run.blueprint.opening_candidates:
            raise HTTPException(status_code=500, detail="未能生成开局候选")
        selected = run.blueprint.opening_candidates[0].opening_id
    return await _wait_for_confirmation(run, selected)


@router.post("/stories/{run_id}/openings")
async def prepare_openings(run_id: str, actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    """读取已有候选；仅在未生成时运行检索。"""
    run = deps._get_run(run_id, actor)
    if run.intent is None:
        raise HTTPException(status_code=400, detail="INTENT_MISSING")
    candidates = run.blueprint.opening_candidates if run.blueprint else []
    if not candidates:
        if _committed_opening(run) is not None or run.opening_id:
            raise HTTPException(status_code=409, detail="已有开局，请返回故事")
        existing = deps._OPEN_JOBS.get(run_id)
        if existing is not None and not existing[0].done() and existing[2] != "prepare":
            raise HTTPException(status_code=409, detail="开局正在生成，请继续原开局")

        async def prepare():
            result = await deps._AGENT.prepare_openings(run)
            await deps._save_run(run)
            yield {"event": "done", "data": {"candidates": [c.model_dump(mode="json") for c in result]}}

        task, events, _ = _opening_job(run, "prepare", prepare)
        await asyncio.shield(task)
        if events and events[-1].get("event") == "error":
            data = events[-1]["data"]
            raise HTTPException(status_code=data.get("code", 500), detail=data["message"])
        candidates = run.blueprint.opening_candidates if run.blueprint else []
    return {"run": run.public_dump(), "candidates": [c.model_dump(mode="json") for c in candidates]}


@router.post("/stories/{run_id}/openings/{opening_id}/confirm")
async def confirm_opening(run_id: str, opening_id: str, actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    run = deps._get_run(run_id, actor)
    if run.intent is None:
        raise HTTPException(status_code=400, detail="INTENT_MISSING")
    return await _wait_for_confirmation(run, opening_id)


@router.post("/stories/{run_id}/openings/{opening_id}/confirm/stream")
async def confirm_opening_stream(run_id: str, opening_id: str, actor: Actor = Depends(get_actor)) -> StreamingResponse:
    run = deps._get_run(run_id, actor)
    if run.intent is None:
        raise HTTPException(status_code=400, detail="INTENT_MISSING")
    node = _committed_opening(run)
    if node is not None:
        async def replay() -> AsyncIterator[str]:
            yield _sse("done", _confirmation_payload(run, node))
        return _stream_response(replay())
    job = _confirmed_opening_job(run, opening_id)
    return _stream_response(_subscribe_opening(job))


@router.get("/stories/{run_id}/blueprint")
async def get_blueprint(run_id: str, actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    run = deps._get_run(run_id, actor)
    return {"blueprint": run.blueprint.public_dump() if run.blueprint else None}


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
async def get_node(run_id: str, node_id: str, actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    run = deps._get_run(run_id, actor)
    await _prepare_saved_voices(run)
    target = run.tree.nodes.get(node_id)
    if target is None:
        raise HTTPException(status_code=404, detail="NODE_NOT_FOUND")
    node = deps._AGENT.node_view(run, node_id)
    if not node:
        raise HTTPException(status_code=404, detail="NODE_NOT_FOUND")
    deps._schedule_node_visual_repair(run, target)
    return {"node": node}


@router.post("/stories/{run_id}/nodes/{node_id}/choose")
async def choose_node(
    run_id: str,
    node_id: str,
    payload: dict[str, Any],
    actor: Actor = Depends(get_actor),
) -> dict[str, Any]:
    run = deps._get_run(run_id, actor)
    choice_id, custom_choice, request_id, epoch = _choice_args(payload)
    try:
        node = await deps._AGENT.choose(
            run,
            node_id,
            choice_id,
            custom_choice=custom_choice,
            request_id=request_id,
            navigation_epoch=epoch,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=409 if str(exc).startswith(("STALE_NODE", "CHOICE_PENDING", "CHOICE_REQUEST_CONFLICT")) else 400,
            detail=str(exc),
        )
    except KeyError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except LLMCallError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
    except TimeoutError:
        raise HTTPException(status_code=504, detail="生成超时，可使用原请求继续")
    return _choice_response(run, node)


@router.post("/stories/{run_id}/nodes/{node_id}/choose/stream")
async def choose_node_stream(
    run_id: str,
    node_id: str,
    payload: dict[str, Any],
    actor: Actor = Depends(get_actor),
) -> StreamingResponse:
    run = deps._get_run(run_id, actor)
    choice_id, custom_choice, request_id, epoch = _choice_args(payload)
    request_id = request_id or uuid.uuid4().hex

    task = asyncio.create_task(
        deps._AGENT.choose(
            run,
            node_id,
            choice_id,
            custom_choice=custom_choice,
            request_id=request_id,
            navigation_epoch=epoch,
        )
    )
    task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)

    async def event_stream() -> AsyncIterator[str]:
        last_state = None
        last_ping = asyncio.get_running_loop().time()
        while not task.done():
            pending = run.pending_choice
            if pending and pending.get("request_id") == request_id and pending.get("fingerprint") == [
                node_id, choice_id or "", custom_choice or "", "",
            ]:
                state = deps._AGENT.generation_state(run, node_id, choice_id, custom_choice, request_id)
                if state != last_state:
                    last_state = state
                    yield _sse("progress", {"stage": state["stage"], "request_id": request_id})
                    if state["pages"]:
                        yield _sse("pages", {"pages": state["pages"], "request_id": request_id})
            now = asyncio.get_running_loop().time()
            if now - last_ping >= 10:
                last_ping = now
                yield ": ping\n\n"
            await asyncio.wait({task}, timeout=0.2)
        try:
            node = task.result()
            yield _sse("done", _choice_response(run, node))
        except Exception as exc:
            code = exc.status_code if isinstance(exc, LLMCallError) else (
                409 if str(exc).startswith(("STALE_NODE", "CHOICE_PENDING", "CHOICE_REQUEST_CONFLICT")) else 500
            )
            message = "生成超时，点击继续即可保留原选择" if isinstance(exc, TimeoutError) else str(exc)
            yield _sse("error", {"code": code, "message": message, "request_id": request_id})

    return _stream_response(event_stream())


@router.get("/stories/{run_id}/history")
async def get_history(run_id: str, actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    """返回当前主线走过的全部分支历程，供右侧圆点轨道与只读回看面板使用。"""
    run = deps._get_run(run_id, actor)
    await _prepare_saved_voices(run)
    return {
        "run_id": run.run_id,
        "current_node_id": run.tree.current_node_id,
        "history": deps._AGENT.path_history(run),
    }


@router.post("/stories/{run_id}/rewind")
async def rewind_story(
    run_id: str,
    payload: dict[str, Any] | None = None,
    actor: Actor = Depends(get_actor),
) -> dict[str, Any]:
    """回退到上一分支或指定的祖先历史节点，同步回滚账本并恢复重选状态。"""
    run = deps._get_run(run_id, actor)
    prev_id = run.tree.current_node_id
    target_node_id = str((payload or {}).get("target_node_id") or "").strip() or None
    try:
        node = await deps._AGENT.rewind(run, target_node_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    await deps._save_run(run)
    return {
        "node": deps._AGENT.node_view(run, node.node_id),
        "status": run.status,
        "rewound_from_node_id": prev_id,
        "navigation_epoch": run.navigation_epoch,
        "history": deps._AGENT.path_history(run),
    }


@router.post("/stories/{run_id}/finish")
async def finish_story(run_id: str, actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    """手动收束（可选；正常由结局判定自动触发）。"""
    run = deps._get_run(run_id, actor)
    try:
        ending = await deps._AGENT.finish(run)
    except LLMCallError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
    await deps._save_run(run)
    return {"ending": ending, "sources": run.sources}


@router.get("/stories/{run_id}/tree")
async def get_tree(run_id: str, actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    run = deps._get_run(run_id, actor)
    return {"tree": deps._AGENT.tree_view(run)}


@router.get("/stories/{run_id}/ledger")
async def get_ledger(run_id: str, path_id: str | None = None, actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    run = deps._get_run(run_id, actor)
    await _prepare_saved_voices(run)
    current = run.tree.nodes.get(run.tree.current_node_id or "")
    active_path = path_id or (current.path_id if current else "root")
    ledger = run.ledger.model_dump(mode="json")
    ledger["characterProfiles"] = run.ledger.character_profiles(active_path)
    return {"ledger": ledger, "path_id": active_path}


@router.patch("/stories/{run_id}/characters/{character_id}/voice")
async def update_character_voice(
    run_id: str,
    character_id: str,
    payload: dict[str, Any],
    actor: Actor = Depends(get_actor),
) -> dict[str, Any]:
    """只更新当前故事路径中已有 Ledger 人物的 voice_id，不创建第二套人物库。"""
    run = deps._get_run(run_id, actor)
    voice_id = payload.get("voice_id")
    if not isinstance(voice_id, str) or not voice_id.strip() or len(voice_id.strip()) > 200:
        raise HTTPException(status_code=400, detail="VOICE_ID_REQUIRED")

    selected = voice_id.strip()
    tts = TTSService()
    catalog = tts.get_cached_voices()
    if not catalog and not selected.startswith("browser:"):
        catalog = await tts.fetch_voices_safe()
    async with deps._AGENT.run_lock(run_id):
        current = run.tree.nodes.get(run.tree.current_node_id or "")
        active_path = current.path_id if current else "root"
        registry = CharacterRegistry(run.ledger)
        person = registry.query_by_id(character_id)
        if person is None or not run.ledger.person_scope_matches(person, active_path):
            raise HTTPException(status_code=404, detail="CHARACTER_NOT_FOUND_ON_ACTIVE_PATH")

        if selected != "browser:default":
            genders = [person.gender, person.appearance.gender]
            ages = [person.age, person.appearance.age_range]
            if person.normalized_role(person.role) == "protagonist":
                genders.append(run.ledger.anchor.gender)
                ages.append(run.ledger.anchor.age)
            gender = next((g for raw in genders if (g := normalize_gender_hint(raw)) != "neutral"), None)
            age = next((a for raw in ages if (a := known_voice_age_group(raw, None))), None)
            if not tts.binding_matches(selected, gender=gender, age_group=age, voices=catalog):
                raise HTTPException(status_code=422, detail="这个音色不适合当前人物，请重新选择。")
        voice = None if selected == "browser:default" else selected
        updated = registry.update(character_id, {"voice_id": voice}, path_id=active_path)
        run.voice_assignments[character_id] = voice
        if voice is None:
            ensure_story_voice_bindings(run, [], path_id=active_path, tts_service=tts, voices=catalog)
        for node in run.tree.nodes.values():
            for seg in node.speech_segments:
                if seg.character_id == character_id and seg.beat_type in (None, "dialogue", "action", "expression"):
                    seg.voice_id = run.voice_assignments[character_id]
        await deps._RUNS.save_async(run)
    profile = next(
        (item for item in run.ledger.character_profiles(active_path) if item.get("characterId") == character_id),
        updated.model_dump(mode="json"),
    )
    return {"character": updated.model_dump(mode="json"), "character_profile": profile}


@router.post("/stories/{run_id}/played")
async def mark_story_played(run_id: str, actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    """Explicit archive entry; update only play time under the existing run lock."""
    run = deps._get_run(run_id, actor)
    async with deps._AGENT.run_lock(run_id):
        run.last_played_at = utc_now()
        await deps._RUNS.save_async(run)
    return {"last_played_at": run.last_played_at.isoformat()}


@router.get("/stories/{run_id}/share-card")
async def get_story_share_card(
    run_id: str,
    request: Request,
    refresh_verdict: bool = False,
    ending_node_id: str | None = None,
    actor: Actor = Depends(get_actor),
) -> dict[str, Any]:
    """返回已完结故事的分享海报元数据（含 DeepSeek 通关判词、抉择足迹与扫码分享 ID）。"""
    run = deps._get_run(run_id, actor)
    card, snapshot = await prepare_story_share(
        run, refresh_verdict=refresh_verdict, expected_ending_node_id=ending_node_id,
    )

    share_post = deps._COMMUNITY.save_share_post(
        snapshot=snapshot,
        actor=actor,
        author_nickname=resolve_author_nickname("", actor, request),
        title=str(card.get("title") or run.title or "人生岔路口")[:24],
        genre=str(card.get("genre") or "realistic"),
        genre_label=str(card.get("genre_label") or "都市·现实"),
        tone=str(card.get("tone") or ""),
        theme=str(card.get("theme") or ""),
        cover_url=str(card.get("cover_url") or ""),
        quote=str(card.get("verdict") or "")[:80] or "有些路不是想明白了才走，而是迈出第一步才看见方向。",
    )
    card["share_post_id"] = share_post["post_id"] if share_post is not None else None
    card["community_post"] = (
        {
            "post_id": share_post["post_id"],
            "user_note": share_post["user_note"],
            "poster_style": share_post["poster_style"],
            "likes_count": share_post["likes_count"],
            "replays_count": share_post["replays_count"],
        }
        if share_post is not None and share_post["status"] == "published"
        else None
    )
    return {"share_card": card}


@router.get("/stories/{run_id}")
async def get_story(run_id: str, actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    run = deps._get_run(run_id, actor)
    await _prepare_saved_voices(run)
    payload = run.public_dump()
    current = run.tree.nodes.get(run.tree.current_node_id or "")
    active_path = current.path_id if current else "root"
    payload["ledger"]["characterProfiles"] = run.ledger.character_profiles(active_path)
    job = deps._OPEN_JOBS.get(run_id)
    settings = get_settings()
    if job and not job[0].done():
        fast_open = job[2] == "quick"
    else:
        fast_open = settings.fast_open and (settings.strict_llm or not settings.use_mock_llm)
    deps._schedule_node_visual_repair(run)
    return {"run": payload, "fast_open": fast_open}


@router.get("/stories")
async def list_stories(actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    runs = deps._RUNS.list_owned_runs(user_id=actor.user_id, anon_token=actor.anon_token)
    return {"runs": [r.archive_dump() for r in runs]}


@router.delete("/stories/{run_id}")
async def delete_story(run_id: str, actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    deps._get_run(run_id, actor)
    deps._cancel_node_visual_repairs(run_id)
    job = deps._OPEN_JOBS.pop(run_id, None)
    if job and not job[0].done():
        job[0].cancel()
    async with deps._AGENT.run_lock(run_id):
        deleted = deps._RUNS.delete(run_id)
    return {"deleted": deleted, "run_id": run_id}
