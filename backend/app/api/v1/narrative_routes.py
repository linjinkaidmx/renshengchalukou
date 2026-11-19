"""
FastAPI v1 路由实现（对齐 docs/api-spec.md 定稿版 v4.2）：
- 鉴权（Mock 模式支持游客签发 lks_anon 与登录后认领游客局）
- 存档查询（GET /stories, GET /stories/{run_id}）
- 叙事引擎核心流转（/demo/cards*, POST /stories, /onboarding/answer, /opening/stream, /confirm, /stages/{n}/stream, /choose, /ending/stream）
- Dev 调试观测接口（/debug/search-preview, /debug/runs/{run_id}/tree-and-pool）
"""

from __future__ import annotations

import json
from typing import Any, AsyncIterator
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.config import EngineSettings, get_settings
from app.engine.agents.base_agent import LLMCallError
from app.engine.orchestrator import EngineError, NarrativeOrchestrator
from app.api.v1.story_weaver_bridge import BridgeError, StoryWeaverBridgeService
from app.engine.protocols import (
    AskUserResponsePayload,
    CardAnswerPayload,
    EntryMode,
    RetrievalContext,
    SSEEvent,
    StoryRunEntity,
)

# ------------------------------------------------------------
# 运行时单机依赖容器（可由后端 C/D 替换为 PG + 在线检索实现）
# ------------------------------------------------------------


class MockUserStore:
    def __init__(self) -> None:
        self.users_by_nickname: dict[str, dict[str, Any]] = {}
        self.sessions: dict[str, dict[str, Any]] = {}

    def login_mock(self, nickname: str) -> tuple[str, dict[str, Any]]:
        user = self.users_by_nickname.get(nickname)
        if user is None:
            user = {
                "id": uuid4().hex,
                "zhihu_uid": None,
                "nickname": nickname,
                "avatar_url": None,
                "auth_source": "mock",
            }
            self.users_by_nickname[nickname] = user
        sid = uuid4().hex
        self.sessions[sid] = user
        return sid, user

    def get_user(self, sid: str | None) -> dict[str, Any] | None:
        if not sid:
            return None
        return self.sessions.get(sid)

    def logout(self, sid: str | None) -> None:
        if sid:
            self.sessions.pop(sid, None)


class AppContainer:
    def __init__(self) -> None:
        self.settings: EngineSettings = get_settings()
        self.orchestrator: NarrativeOrchestrator = NarrativeOrchestrator(settings=self.settings)
        self.auth_store: MockUserStore = MockUserStore()
        self.sw_bridge: StoryWeaverBridgeService = StoryWeaverBridgeService(self.orchestrator)


container = AppContainer()


def get_orchestrator() -> NarrativeOrchestrator:
    return container.orchestrator


def get_sw_bridge() -> StoryWeaverBridgeService:
    return container.sw_bridge


def envelope(data: Any, request_id: str, code: int = 0, message: str = "ok") -> dict[str, Any]:
    return {"code": code, "message": message, "data": data, "request_id": request_id}


def format_sse_bytes(event: SSEEvent) -> str:
    payload = json.dumps(event.data, ensure_ascii=False)
    return f"event: {event.event}\ndata: {payload}\n\n"


# ------------------------------------------------------------
# Actor 与归属校验依赖（模拟后端 C 的 get_or_create_actor / get_owned_run）
# ------------------------------------------------------------


class ActorContext(BaseModel):
    user: dict[str, Any] | None = None
    anon_token: str | None = None
    new_anon_cookie: str | None = None


async def get_or_create_actor(request: Request, response: Response) -> ActorContext:
    sid = request.cookies.get("lks_sid")
    user = container.auth_store.get_user(sid)
    if user is not None:
        return ActorContext(user=user, anon_token=request.cookies.get("lks_anon"))

    anon = request.cookies.get("lks_anon")
    new_cookie = None
    if not anon:
        anon = f"anon_{uuid4().hex[:16]}"
        new_cookie = anon
        response.set_cookie(
            key="lks_anon",
            value=anon,
            max_age=30 * 24 * 3600,
            httponly=True,
            samesite="lax",
            path="/",
        )
    return ActorContext(user=None, anon_token=anon, new_anon_cookie=new_cookie)


async def get_owned_run(
    run_id: str,
    actor: ActorContext = Depends(get_or_create_actor),
    orch: NarrativeOrchestrator = Depends(get_orchestrator),
) -> StoryRunEntity:
    run = await orch.repo.get_run(run_id)
    if run is None:
        raise EngineError(404, 40004, f"故事局 {run_id} 不存在")
    is_owner = (actor.user and run.user_id == actor.user["id"]) or (
        run.anon_token and actor.anon_token and run.anon_token == actor.anon_token
    )
    if not is_owner:
        raise EngineError(403, 20003, "无权访问非本人故事局")
    return run


# ------------------------------------------------------------
# 请求体 Schema
# ------------------------------------------------------------


class MockLoginRequest(BaseModel):
    nickname: str | None = Field(default=None, max_length=32)


class CreateStoryRequest(BaseModel):
    entry_mode: EntryMode
    user_prompt: str | None = None
    total_stages: int = Field(default=8, ge=3, le=12)


class OpeningStreamRequest(BaseModel):
    regenerate: bool = False


class ChooseStageRequest(BaseModel):
    choice_id: str
    custom_text: str | None = None
    ask_response: dict[str, Any] | None = None


class AskUserQuestionsRequest(BaseModel):
    phase: str = "pre_choice"
    node_id: str | None = None
    choice_id: str | None = None


class AskUserAnswerSubmitRequest(BaseModel):
    phase: str = "pre_opening"
    node_id: str | None = None
    choice_id: str | None = None
    ask_response: AskUserResponsePayload


# ------------------------------------------------------------
# 路由注册
# ------------------------------------------------------------

router = APIRouter(prefix="/api/v1")


@router.get("/auth/me")
async def auth_me(request: Request) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", f"req_{uuid4().hex[:8]}")
    sid = request.cookies.get("lks_sid")
    user = container.auth_store.get_user(sid)
    return envelope(
        {
            "authenticated": user is not None,
            "auth_mode": container.settings.auth_mode,
            "user": user,
        },
        req_id,
    )


@router.post("/auth/mock-login")
async def mock_login(
    body: MockLoginRequest,
    request: Request,
    response: Response,
    orch: NarrativeOrchestrator = Depends(get_orchestrator),
) -> dict[str, Any]:
    if container.settings.auth_mode != "mock":
        raise EngineError(404, 40004, "当前未启用 mock 登录模式")
    req_id = getattr(request.state, "request_id", f"req_{uuid4().hex[:8]}")
    old_sid = request.cookies.get("lks_sid")
    if old_sid:
        container.auth_store.logout(old_sid)

    nickname = (body.nickname or "").strip() or "看山旅人"
    if not (1 <= len(nickname) <= 32):
        raise EngineError(400, 10001, "nickname 长度需在 1~32 字之间")

    sid, user = container.auth_store.login_mock(nickname)
    old_anon = request.cookies.get("lks_anon")
    claimed = 0
    if old_anon:
        claimed = await orch.repo.claim_anon_runs(old_anon, user["id"])

    new_anon = f"anon_{uuid4().hex[:16]}"
    response.set_cookie("lks_sid", sid, max_age=7 * 24 * 3600, httponly=True, samesite="lax", path="/")
    response.set_cookie("lks_anon", new_anon, max_age=30 * 24 * 3600, httponly=True, samesite="lax", path="/")
    return envelope({"user": user, "claimed_runs_count": claimed}, req_id)


@router.post("/auth/logout")
async def logout(request: Request, response: Response) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", f"req_{uuid4().hex[:8]}")
    container.auth_store.logout(request.cookies.get("lks_sid"))
    response.delete_cookie("lks_sid", path="/")
    response.set_cookie(
        "lks_anon", f"anon_{uuid4().hex[:16]}", max_age=30 * 24 * 3600, httponly=True, samesite="lax", path="/"
    )
    return envelope({"logged_out": True}, req_id)


@router.get("/demo/cards")
async def get_demo_cards(request: Request, orch: NarrativeOrchestrator = Depends(get_orchestrator)) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", f"req_{uuid4().hex[:8]}")
    return envelope({"cards": [c.model_dump() for c in orch.get_demo_cards()]}, req_id)


@router.post("/demo/cards/validate")
async def validate_demo_card(
    body: CardAnswerPayload,
    request: Request,
    orch: NarrativeOrchestrator = Depends(get_orchestrator),
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", f"req_{uuid4().hex[:8]}")
    card = next((c for c in orch.get_demo_cards() if c.card_id == body.card_id), None)
    if card is None:
        raise EngineError(400, 10001, f"未知演示卡片 {body.card_id}")
    normalized = orch.validate_card_answer(card, body)
    return envelope({"valid": True, "normalized_text": normalized}, req_id)


@router.get("/stories")
async def list_stories(
    request: Request,
    status: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    actor: ActorContext = Depends(get_or_create_actor),
    orch: NarrativeOrchestrator = Depends(get_orchestrator),
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", f"req_{uuid4().hex[:8]}")
    valid_statuses = {
        None,
        "in_progress",
        "completed",
        "onboarding",
        "intent_ready",
        "opening_ready",
        "running",
        "ending_ready",
    }
    if status not in valid_statuses:
        raise EngineError(400, 10001, f"非法 status 筛选值: {status}")

    total, runs = await orch.repo.list_user_runs(
        user_id=actor.user["id"] if actor.user else None,
        anon_token=actor.anon_token,
        status=status,
        limit=limit,
        offset=offset,
    )
    items = [
        {
            "run_id": r.run_id,
            "title": r.title,
            "entry_mode": r.entry_mode,
            "status": r.status,
            "current_stage": r.current_stage,
            "total_stages": r.total_stages,
            "opening_preview": r.opening_text[:60] if r.opening_text else None,
            "created_at": r.created_at,
            "updated_at": r.updated_at,
        }
        for r in runs
    ]
    res = envelope({"total": total, "items": items}, req_id)
    res["runs"] = [r.to_story_run_dict() for r in container.sw_bridge.runs.values()]
    return res


@router.get("/stories/{run_id}")
async def get_story_detail(
    run_id: str,
    request: Request,
    actor: ActorContext = Depends(get_or_create_actor),
    orch: NarrativeOrchestrator = Depends(get_orchestrator),
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", f"req_{uuid4().hex[:8]}")
    sw_state = container.sw_bridge.runs.get(run_id)
    run = await orch.repo.get_run(run_id)
    if sw_state is not None:
        detail = sw_state.to_story_run_dict()
        res = envelope(detail, req_id)
        res["run"] = detail
        return res

    if run is None:
        raise EngineError(404, 40004, f"故事局 {run_id} 不存在 (RUN_NOT_FOUND)")
    is_owner = (actor.user and run.user_id == actor.user["id"]) or (
        run.anon_token and actor.anon_token and run.anon_token == actor.anon_token
    )
    if not is_owner:
        raise EngineError(403, 20003, "无权访问非本人故事局")

    stages = await orch.repo.list_stages(run.run_id)
    sources = await orch.repo.get_run_sources(run.run_id) if run.status == "completed" else []
    detail = {
        "run_id": run.run_id,
        "title": run.title,
        "entry_mode": run.entry_mode,
        "status": run.status,
        "current_stage": run.current_stage,
        "total_stages": run.total_stages,
        "next_card": run.next_card.model_dump() if run.status == "onboarding" and run.next_card else None,
        "intent": run.intent.model_dump() if run.intent else None,
        "opening_text": run.opening_text,
        "kan_shan_greeting": run.kan_shan_greeting,
        "ending_text": run.ending_text,
        "kan_shan_closing": run.kan_shan_closing,
        "regenerate_remaining": max(0, orch.settings.max_regenerate_count - run.regenerate_count),
        "stages": [
            {
                "stage_index": st.stage_index,
                "stage_status": st.stage_status,
                "narrative_text": st.narrative_text,
                "kan_shan_comment": st.kan_shan_comment,
                "allow_custom_input": st.allow_custom_input,
                "choices": [c.model_dump() for c in st.choices],
                "chosen_choice_id": st.chosen_choice_id,
                "chosen_label": st.chosen_label,
                "custom_text": st.custom_text,
            }
            for st in stages
        ],
        "sources": [g.model_dump() for g in sources],
    }
    return envelope(detail, req_id)


@router.post("/stories")
async def create_story(
    body: dict[str, Any],
    request: Request,
    actor: ActorContext = Depends(get_or_create_actor),
    orch: NarrativeOrchestrator = Depends(get_orchestrator),
    bridge: StoryWeaverBridgeService = Depends(get_sw_bridge),
) -> Any:
    req_id = getattr(request.state, "request_id", f"req_{uuid4().hex[:8]}")
    # 分流 1：Story Weaver 前端引导开局建局（传 {intent: ...}）
    if "intent" in body and "entry_mode" not in body:
        sw_run, execs = await bridge.create_run(
            body.get("intent") or body,
            user_preamble=body.get("user_preamble"),
        )
        return JSONResponse(
            status_code=201,
            content={"run": sw_run, "skill_executions": execs, "skill_execution": execs[-1]},
            headers={"X-Request-ID": req_id},
        )

    # 分流 2：原有 NarrativeOrchestrator 建局契约
    try:
        parsed = CreateStoryRequest.model_validate(body)
    except Exception as exc:
        raise EngineError(400, 10001, f"参数校验失败: {exc}") from exc

    run = await orch.create_story(
        user_id=actor.user["id"] if actor.user else None,
        anon_token=actor.anon_token,
        entry_mode=parsed.entry_mode,
        user_prompt=parsed.user_prompt,
        total_stages=parsed.total_stages,
    )
    return envelope(
        {
            "run_id": run.run_id,
            "title": run.title,
            "status": run.status,
            "next_card": run.next_card.model_dump() if run.next_card else None,
            "intent": run.intent.model_dump() if run.intent else None,
        },
        req_id,
    )


@router.post("/stories/{run_id}/onboarding/answer")
async def answer_onboarding(
    body: CardAnswerPayload,
    request: Request,
    run: StoryRunEntity = Depends(get_owned_run),
    orch: NarrativeOrchestrator = Depends(get_orchestrator),
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", f"req_{uuid4().hex[:8]}")
    completed, status, next_card, intent = await orch.answer_onboarding(run, body)
    return envelope(
        {
            "completed": completed,
            "status": status,
            "next_card": next_card.model_dump() if next_card else None,
            "intent": intent.model_dump() if intent else None,
        },
        req_id,
    )


@router.post("/stories/{run_id}/opening/stream")
async def stream_opening(
    request: Request,
    body: OpeningStreamRequest = OpeningStreamRequest(),
    run: StoryRunEntity = Depends(get_owned_run),
    orch: NarrativeOrchestrator = Depends(get_orchestrator),
) -> StreamingResponse:
    req_id = getattr(request.state, "request_id", f"req_{uuid4().hex[:8]}")
    # 进入 StreamingResponse 前先执行前置状态校验与抢占，失败直接返 HTTP JSON 信封
    agen = orch.stream_opening(run, regenerate=body.regenerate, request_id=req_id)
    first_event = await anext(agen)

    async def event_stream() -> AsyncIterator[str]:
        yield format_sse_bytes(first_event)
        try:
            async for ev in agen:
                yield format_sse_bytes(ev)
        except LLMCallError as exc:
            yield format_sse_bytes(
                SSEEvent(
                    event="error",
                    data={"code": 50200, "message": exc.message, "request_id": req_id},
                )
            )

    return StreamingResponse(event_stream(), media_type="text/event-stream", headers={"X-Request-ID": req_id})


@router.post("/stories/{run_id}/confirm")
async def confirm_opening(
    request: Request,
    run: StoryRunEntity = Depends(get_owned_run),
    orch: NarrativeOrchestrator = Depends(get_orchestrator),
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", f"req_{uuid4().hex[:8]}")
    confirmed = await orch.confirm_opening(run)
    return envelope(
        {
            "run_id": confirmed.run_id,
            "status": confirmed.status,
            "current_stage": confirmed.current_stage,
        },
        req_id,
    )


@router.post("/stories/{run_id}/stages/{stage_index}/stream")
async def stream_stage(
    stage_index: int,
    request: Request,
    run: StoryRunEntity = Depends(get_owned_run),
    orch: NarrativeOrchestrator = Depends(get_orchestrator),
) -> StreamingResponse:
    req_id = getattr(request.state, "request_id", f"req_{uuid4().hex[:8]}")
    agen = orch.stream_stage(run, stage_index, request_id=req_id)
    first_event = await anext(agen)

    async def event_stream() -> AsyncIterator[str]:
        yield format_sse_bytes(first_event)
        try:
            async for ev in agen:
                yield format_sse_bytes(ev)
        except LLMCallError as exc:
            yield format_sse_bytes(
                SSEEvent(
                    event="error",
                    data={"code": 50200, "message": exc.message, "request_id": req_id},
                )
            )

    return StreamingResponse(event_stream(), media_type="text/event-stream", headers={"X-Request-ID": req_id})


@router.post("/stories/{run_id}/stages/{stage_index}/choose")
async def choose_stage(
    stage_index: int,
    body: ChooseStageRequest,
    request: Request,
    run: StoryRunEntity = Depends(get_owned_run),
    orch: NarrativeOrchestrator = Depends(get_orchestrator),
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", f"req_{uuid4().hex[:8]}")
    data = await orch.choose_stage(
        run,
        stage_index,
        choice_id=body.choice_id,
        custom_text=body.custom_text,
        ask_response=body.ask_response,
    )
    return envelope(data, req_id)


@router.post("/stories/{run_id}/ending/stream")
async def stream_ending(
    request: Request,
    run: StoryRunEntity = Depends(get_owned_run),
    orch: NarrativeOrchestrator = Depends(get_orchestrator),
) -> StreamingResponse:
    req_id = getattr(request.state, "request_id", f"req_{uuid4().hex[:8]}")
    agen = orch.stream_ending(run, request_id=req_id)
    first_event = await anext(agen)

    async def event_stream() -> AsyncIterator[str]:
        yield format_sse_bytes(first_event)
        try:
            async for ev in agen:
                yield format_sse_bytes(ev)
        except LLMCallError as exc:
            yield format_sse_bytes(
                SSEEvent(
                    event="error",
                    data={"code": 50200, "message": exc.message, "request_id": req_id},
                )
            )

    return StreamingResponse(event_stream(), media_type="text/event-stream", headers={"X-Request-ID": req_id})


# ------------------------------------------------------------
# Dev 调试接口 (APP_ENV=dev 挂载)
# ------------------------------------------------------------

debug_router = APIRouter(prefix="/api/v1/debug")


@debug_router.post("/search-preview")
async def debug_search_preview(
    ctx: RetrievalContext,
    request: Request,
    orch: NarrativeOrchestrator = Depends(get_orchestrator),
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", f"req_{uuid4().hex[:8]}")
    res = await orch.retriever.retrieve(ctx)
    data = res.model_dump()
    data["live_count"] = res.live_count
    data["summary"] = res.breakdown_summary()
    return envelope(data, req_id)


@debug_router.get("/runs/{run_id}/tree-and-pool")
async def debug_tree_and_pool(
    run_id: str,
    request: Request,
    orch: NarrativeOrchestrator = Depends(get_orchestrator),
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", f"req_{uuid4().hex[:8]}")
    sess = orch.get_runtime_session(run_id)
    if sess is None:
        raise EngineError(404, 40004, f"运行态会话 {run_id} 未初始化")
    await sess.tree_manager.wait_for_subtree_tasks()
    return envelope(
        {
            "run_id": run_id,
            "protagonist": sess.blackboard.protagonist.model_dump() if sess.blackboard.protagonist else None,
            "pool_stats": sess.blackboard.slice_pool.stats(),
            "last_recycled_slice_ids": sess.last_recycle_info,
            "retrieval_logs": sess.blackboard.retrieval_logs,
            "dynamic_refetch_count": sess.blackboard.dynamic_refetch_count,
            "knowledge_branch_count": sess.blackboard.knowledge_branch_count,
            "continuity_audit_logs": sess.blackboard.continuity_audit_logs,
            "lookahead_tree": sess.tree_manager.dump_tree_summary(),
        },
        req_id,
    )


# ------------------------------------------------------------
# Story Weaver 四题引导开局 & 分支前端桥接路由（方案 A）
# ------------------------------------------------------------


@router.get("/story-weaver/catalog")
async def sw_get_catalog(bridge: StoryWeaverBridgeService = Depends(get_sw_bridge)) -> dict[str, Any]:
    return bridge.get_catalog()


@router.get("/story-weaver/intent-cards")
async def sw_get_intent_cards(bridge: StoryWeaverBridgeService = Depends(get_sw_bridge)) -> dict[str, Any]:
    return bridge.get_intent_cards()


@router.post("/story-weaver/intent/validate")
async def sw_validate_intent(
    payload: dict[str, Any], bridge: StoryWeaverBridgeService = Depends(get_sw_bridge)
) -> dict[str, Any]:
    return bridge.validate_answers_response(payload.get("answers", payload))


@router.post("/story-weaver/materials/search")
async def sw_search_materials(
    payload: dict[str, Any], bridge: StoryWeaverBridgeService = Depends(get_sw_bridge)
) -> dict[str, Any]:
    return await bridge.search_materials(payload.get("intent", payload), int(payload.get("count", 10)))


@router.post("/story-weaver/openings/search")
async def sw_search_openings(
    payload: dict[str, Any], bridge: StoryWeaverBridgeService = Depends(get_sw_bridge)
) -> dict[str, Any]:
    return await bridge.search_openings(payload.get("intent", payload), payload.get("run_id"))


@router.patch("/stories/{run_id}/intent")
async def sw_update_intent(
    run_id: str, payload: dict[str, Any], bridge: StoryWeaverBridgeService = Depends(get_sw_bridge)
) -> dict[str, Any]:
    sw_run, execs = await bridge.update_intent(
        run_id,
        payload.get("intent", payload),
        user_preamble=payload.get("user_preamble"),
    )
    return {"run": sw_run, "skill_executions": execs, "skill_execution": execs[-1]}


@router.post("/stories/{run_id}/ask-user/questions")
async def get_ask_user_questions(
    run_id: str,
    payload: AskUserQuestionsRequest,
    request: Request,
    actor: ActorContext = Depends(get_or_create_actor),
    orch: NarrativeOrchestrator = Depends(get_orchestrator),
    bridge: StoryWeaverBridgeService = Depends(get_sw_bridge),
) -> dict[str, Any]:
    if run_id in bridge.runs:
        return await bridge.get_ask_user_questions(
            run_id,
            phase=payload.phase,
            node_id=payload.node_id,
            choice_id=payload.choice_id,
        )
    run = await get_owned_run(run_id, actor=actor, orch=orch)
    req_id = getattr(request.state, "request_id", f"req_{uuid4().hex[:8]}")
    res = await orch.build_ask_user_questions(run, phase=payload.phase, choice_id=payload.choice_id)
    return {**res, "request_id": req_id}


@router.post("/stories/{run_id}/ask-user/answer")
async def submit_ask_user_answer(
    run_id: str,
    payload: AskUserAnswerSubmitRequest,
    request: Request,
    actor: ActorContext = Depends(get_or_create_actor),
    orch: NarrativeOrchestrator = Depends(get_orchestrator),
    bridge: StoryWeaverBridgeService = Depends(get_sw_bridge),
) -> dict[str, Any]:
    if run_id in bridge.runs:
        return await bridge.submit_ask_user_answer(
            run_id,
            phase=payload.phase,
            ask_payload=payload.ask_response,
            node_id=payload.node_id,
            choice_id=payload.choice_id,
        )
    run = await get_owned_run(run_id, actor=actor, orch=orch)
    req_id = getattr(request.state, "request_id", f"req_{uuid4().hex[:8]}")
    res = orch.record_ask_user_answer(run, phase=payload.phase, ask_payload=payload.ask_response)
    return {**res, "request_id": req_id}


@router.put("/stories/{run_id}/openings")
async def sw_set_openings(
    run_id: str, payload: dict[str, Any], bridge: StoryWeaverBridgeService = Depends(get_sw_bridge)
) -> dict[str, Any]:
    sw_run, exc = bridge.set_opening_candidates(run_id, payload.get("candidates", []))
    return {"run": sw_run, "skill_execution": exc}


@router.patch("/stories/{run_id}/openings/preview")
async def sw_preview_opening(
    run_id: str, payload: dict[str, Any], bridge: StoryWeaverBridgeService = Depends(get_sw_bridge)
) -> dict[str, Any]:
    sw_run, exc = bridge.set_preview_opening(run_id, str(payload.get("opening_id") or ""))
    return {"run": sw_run, "skill_execution": exc}


@router.post("/stories/{run_id}/openings/{opening_id}/confirm")
async def sw_confirm_opening(
    run_id: str, opening_id: str, bridge: StoryWeaverBridgeService = Depends(get_sw_bridge)
) -> dict[str, Any]:
    sw_run, execs = await bridge.confirm_opening(run_id, opening_id)
    return {"run": sw_run, "skill_executions": execs, "skill_execution": execs[-1]}


@router.get("/stories/{run_id}/nodes/{node_id}")
async def sw_get_node(
    run_id: str, node_id: str, bridge: StoryWeaverBridgeService = Depends(get_sw_bridge)
) -> dict[str, Any]:
    return {"node": bridge.get_node(run_id, node_id)}


@router.post("/stories/{run_id}/nodes/{node_id}/choose")
async def sw_choose_node(
    run_id: str,
    node_id: str,
    payload: dict[str, Any],
    bridge: StoryWeaverBridgeService = Depends(get_sw_bridge),
) -> dict[str, Any]:
    if payload.get("custom_text") not in (None, "") or payload.get("choice_id") == "custom":
        raise HTTPException(
            status_code=422,
            detail={"code": "CUSTOM_CHOICE_FORBIDDEN", "message": "该分支模式只接受预设选项。"},
        )
    node, exc = await bridge.choose_node(
        run_id,
        node_id,
        str(payload.get("choice_id") or ""),
        ask_response=payload.get("ask_response"),
    )
    return {"node": node, "skill_execution": exc}


@router.get("/stories/{run_id}/branch-tree")
async def sw_get_branch_tree(
    run_id: str, bridge: StoryWeaverBridgeService = Depends(get_sw_bridge)
) -> dict[str, Any]:
    return {"branch_tree": bridge.get_branch_tree(run_id)}


@router.post("/stories/{run_id}/playthroughs")
async def sw_replay(
    run_id: str, bridge: StoryWeaverBridgeService = Depends(get_sw_bridge)
) -> dict[str, Any]:
    pt, exc = await bridge.start_replay(run_id)
    return {"playthrough": pt, "skill_execution": exc}


@router.post("/stories/{run_id}/resume")
async def sw_resume(
    run_id: str, bridge: StoryWeaverBridgeService = Depends(get_sw_bridge)
) -> dict[str, Any]:
    sw_run, resume_res = bridge.resume_run(run_id)
    return {"run": sw_run, **resume_res}


@router.get("/stories/{run_id}/playthroughs/{playthrough_id}/report")
async def sw_report(
    run_id: str, playthrough_id: str, bridge: StoryWeaverBridgeService = Depends(get_sw_bridge)
) -> dict[str, Any]:
    return bridge.get_report(run_id, playthrough_id)
