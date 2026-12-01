"""新内核 API（/api/v2）：严格对应产品架构蓝图，前后端新契约。

- 前半段 AI 引导对话（入口 Agent）：/guide/chat 驱动三表收集，/stories 收三表建局。
- 后半段：建局 -> 开局铺 N 层 -> 选择 -> 子树补层 -> 结局，全部走新内核。
"""

from __future__ import annotations

import asyncio
from datetime import timedelta, timezone
import json
import logging
import os
from pathlib import Path
import secrets
import sys
from typing import Any, AsyncIterator
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from .character_registry import CharacterRegistry
from .community_store import CommunityStore, VALID_POSTER_STYLES
from .genre_prompts import list_genres
from .identity import Actor, IDENTITIES, get_actor, log_in_mock, log_out, mock_code_for_user
from .llm_gateway import LLMCallError
from .main_agent import MainAgent
from .minigame_context import (
    build_preview_dino_runner_config,
    build_preview_evidence_desk_config,
    build_preview_memory_sequence_config,
)
from .minigame_registry import (
    DEFAULT_MINIGAME_REGISTRY,
    MINIGAME_PRESETS,
    MiniGameNotFound,
    MiniGameValidationError,
    get_minigame_preset,
    list_minigame_catalog,
)
from .minigame_service import MiniGameError, MiniGameService
from .models import Intent, MiniGameSession, StoryRun, StoryNode, utc_now
from .pipeline.guide_skill import derive_initial_gap
from .pipeline.schemas import CandidateChoiceSpec, ContinuityContext, NarrativeGap
from .pipeline.story_validator_agent import StoryValidatorAgent
from .run_store import StoryRunStore
from .tts_service import TTSNotConfiguredError, TTSService, extract_spoken_dialogue_text

router = APIRouter(prefix="/api/v2", tags=["core-v2"])
logger = logging.getLogger(__name__)


def _ensure_backend_on_path() -> None:
    """把 backend/ 加进 sys.path，保证 image_assets / music_assets 可导入。

    线上 uvicorn 以 .venv/bin/uvicorn 控制台脚本启动，sys.path[0] 是 .venv/bin
    而不是 cwd（WorkingDirectory=backend），裸包名导入会 ModuleNotFoundError。
    本地 pytest 从 backend/ 运行恰好能过，所以这个坑只在线上暴露。
    """
    backend_dir = str(Path(__file__).resolve().parents[2])
    if backend_dir not in sys.path:
        sys.path.insert(0, backend_dir)


def _build_image_gen():
    """装配文生图链路；默认走本地静态库（library），保留显式关闭开关与模型兜底模式。

    模式说明（ENABLE_IMAGE_GEN）：
    - library / local（默认）：纯本地静态库模式，零 API key 直接优先匹配预置立绘库与场景库；
    - true / 1 / yes：优先本地静态库，未命中再调用已配置的 ZHIPU_API_KEY / ARK_API_KEY 实时出图；
      若未配置任何生图 key，自动降级为纯本地静态库模式而不关停出图；
    - false / 0 / no / off：显式关闭出图，返回 None（可一键无感退回纯文字版）。
    2026-11-26：方舟 key 撤除后不再强依赖 ARK_API_KEY——只配智谱也能跑全量生图。
    2026-11-29：支持 ENABLE_IMAGE_GEN=library / local（纯本地静态库模式，无需任何 API key）。
    """
    mode = os.getenv("ENABLE_IMAGE_GEN", "library").strip().lower()
    library_only = mode in ("library", "local")
    if mode not in ("1", "true", "yes", "library", "local"):
        return None
    try:
        _ensure_backend_on_path()
        from image_assets import (
            AssetService,
            CacheStore,
            LibraryOnlyProvider,
            StoryAssetGenerator,
            PortraitLibrary,
            SceneLibrary,
        )
        from image_assets.provider import (
            HTTPProvider,
            SceneRoutingProvider,
            ZhipuProvider,
            resolve_image_roles,
        )

        backend_dir = Path(__file__).resolve().parents[2]
        assets_dir = backend_dir / "public" / "assets"
        assets_dir.mkdir(parents=True, exist_ok=True)
        store = None
        roles = None if library_only else resolve_image_roles(
            os.getenv("ZHIPU_API_KEY", ""), os.getenv("ARK_API_KEY", "")
        )
        if library_only or roles is None:
            provider: Any = LibraryOnlyProvider(assets_dir=str(assets_dir))
        else:
            portrait_role, scene_role = roles

            # 立绘：方舟在位时优先方舟原生 RGBA；否则免费 cogview-3-flash 顶上。
            if portrait_role == "ark":
                # 模型名可由环境变量覆盖，不再写死在代码里（旧版 ARK_IMAGE_MODEL 是死配置）。
                ark_model = os.getenv("ARK_IMAGE_MODEL", "doubao-seedream-5-5-261028")
                portrait: Any = HTTPProvider(model=ark_model, assets_dir=str(assets_dir))
            else:
                portrait = ZhipuProvider(
                    model=os.getenv("ZHIPU_PORTRAIT_MODEL", "cogview-3-flash"),
                    assets_dir=str(assets_dir),
                )
            # 场景省钱线：默认走免费 cogview-3-flash（2026-11-26 实测画质够用，一局生图成本≈0）；
            # 想升画质时把环境变量 ZHIPU_IMAGE_MODEL 设回 cogview-4 即可（¥0.06/张）。
            scene = None
            if scene_role == "zhipu":
                scene = ZhipuProvider(
                    model=os.getenv("ZHIPU_IMAGE_MODEL", "cogview-3-flash"),
                    assets_dir=str(assets_dir),
                )
            provider = SceneRoutingProvider(portrait, scene)
            store = CacheStore(db_path=str(backend_dir / "assets_cache.db"))
        # 超时给足：Seedream 单张 10~30 秒，12 秒几乎必超时被降级成占位图（2026-11-25 线上实锤）。
        service = AssetService(provider, timeout=float(os.getenv("IMAGE_TIMEOUT", "120")), store=store)
        # 人物立绘库：优先从库挑立绘（省钱 + 稳定），匹配不到再走生图 API。
        library = None
        lib_dir = os.getenv("PORTRAIT_LIBRARY_DIR", "").strip() or \
            str(backend_dir / "portrait_library")
        if lib_dir and os.path.isdir(lib_dir):
            library = PortraitLibrary(lib_dir)
        # 背景场景库（2026-11-29 起库优先）：优先匹配预置高质量静态场景图（58 张 WebP），
        # 在线模式未命中走 AI 兜底，纯本地模式走柔和降级。
        scene_library = None
        try:
            from image_assets.scene_library import default_manifest_path

            custom_scene_dir = os.getenv("SCENE_LIBRARY_DIR", "").strip()
            if custom_scene_dir and os.path.isdir(custom_scene_dir):
                scene_library = SceneLibrary(custom_scene_dir)
            elif (backend_dir / "scene_library").is_dir():
                scene_library = SceneLibrary(str(backend_dir / "scene_library"))
            elif (backend_dir.parent / "frontend" / "public" / "bg-fallback").is_dir():
                scene_library = SceneLibrary(
                    str(backend_dir.parent / "frontend" / "public" / "bg-fallback"),
                    url_prefix="/bg-fallback",
                )
            elif (backend_dir.parent / "frontend" / "dist" / "bg-fallback").is_dir():
                scene_library = SceneLibrary(
                    str(backend_dir.parent / "frontend" / "dist" / "bg-fallback"),
                    url_prefix="/bg-fallback",
                )
            else:
                manifest = default_manifest_path()
                if manifest:
                    scene_library = SceneLibrary(manifest)
        except Exception:  # noqa: BLE001 - 场景库装配失败退回纯 AI 生图
            scene_library = None
        # style_version=7（2026-11-29）：定制立绘 prompt 注入按 character_id 派生的
        # 面部变量池（脸型/眉眼/鼻唇/肤色/发质/纹理/朝向/题材光线），打破写实族
        # 「一张脸换衣服」；v6 是背景去 composition + 画风锚点 + 去白框 + 抠图去边。
        # 必须升版本号换缓存 key，否则旧图会一直命中缓存，改动不生效。
        return StoryAssetGenerator(service, style_version=7, portrait_library=library,
                                   scene_library=scene_library)
    except Exception:  # noqa: BLE001 - 装配失败一律退回纯文字，不影响开局
        return None


# SQLite + 有界 LRU 热缓存持久化仓储（支持服务重启后恢复对局，并保护在途后台预生成对局）
_RUNS = StoryRunStore()
_COMMUNITY = CommunityStore()


def _build_music_service():
    """装配 BGM 曲库（默认开启、零外部依赖、零成本）。

    与出图不同：音乐是本地仓库里的免版权文件，选曲是纯规则打分，没有任何
    外部调用与费用，所以不设开关；曲库为空时选曲返回 None，前端静默。
    装配失败只记 warning，绝不让音乐问题影响故事生成。
    """
    try:
        _ensure_backend_on_path()
        from music_assets import MusicCurator, MusicLibraryStore, MusicService

        backend_dir = Path(__file__).resolve().parents[2]
        library_dir = backend_dir / "music_library"
        store = MusicLibraryStore(
            manifest_path=str(library_dir / "tracks.json"),
            approved_dir=str(library_dir / "approved"),
        )
        service = MusicService(store)
        service.curator = MusicCurator(
            store,
            candidates_dir=str(library_dir / "candidates"),
            approved_dir=str(library_dir / "approved"),
        )
        return service
    except Exception as exc:  # noqa: BLE001 - 曲库装配失败 → 整局无音乐但不影响叙事
        import logging

        logging.getLogger("music_assets").warning(
            "[music] 曲库装配失败（本局无 BGM）: %s: %s", type(exc).__name__, exc
        )
        return None


_MUSIC = _build_music_service()
_AGENT = MainAgent(
    on_run_mutated=_RUNS.save_async,
    image_gen=_build_image_gen(),
    music_service=_MUSIC,
)
_MINIGAMES = MiniGameService()
# Detached producers are shared by reconnecting HTTP streams.
_OPEN_JOBS: dict[str, tuple[asyncio.Task, list[dict[str, Any]], str]] = {}
_VISUAL_REPAIR_JOBS: dict[tuple[str, str], asyncio.Task[None]] = {}
_PREVIEW_SESSIONS: dict[str, MiniGameSession] = {}
_PREVIEW_SESSION_LIMIT = 200
_RUNS.set_pin_checker(_AGENT.has_active_prefetch)


def _prune_preview_sessions(now: Any) -> None:
    expired_ids = [
        sid
        for sid, sess in _PREVIEW_SESSIONS.items()
        if sess.status != "pending"
        or now
        >= (
            sess.expires_at
            if sess.expires_at.tzinfo is not None
            else sess.expires_at.replace(tzinfo=timezone.utc)
        )
    ]
    for sid in expired_ids:
        _PREVIEW_SESSIONS.pop(sid, None)
    while len(_PREVIEW_SESSIONS) >= _PREVIEW_SESSION_LIMIT:
        oldest_sid = next(iter(_PREVIEW_SESSIONS))
        _PREVIEW_SESSIONS.pop(oldest_sid, None)


def _get_run(run_id: str, actor: Actor) -> StoryRun:
    run = _RUNS.get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"RUN_NOT_FOUND: {run_id}")
    if not actor.owns(run):
        raise HTTPException(status_code=403, detail="STORY_ACCESS_DENIED")
    return run


async def _save_run(run: StoryRun) -> StoryRun:
    async with _AGENT.run_lock(run.run_id):
        return await _RUNS.save_async(run)


def _schedule_node_visual_repair(run: StoryRun, target: StoryNode | None = None) -> None:
    target = target or run.tree.nodes.get(run.tree.current_node_id or "")
    if target is None:
        return
    key = (run.run_id, target.node_id)
    existing = _VISUAL_REPAIR_JOBS.get(key)
    if existing is not None and not existing.done():
        return
    task = asyncio.create_task(_AGENT.ensure_node_visual(run, target))
    _VISUAL_REPAIR_JOBS[key] = task

    def _cleanup(done: asyncio.Task[None]) -> None:
        if _VISUAL_REPAIR_JOBS.get(key) is done:
            _VISUAL_REPAIR_JOBS.pop(key, None)
        if done.cancelled():
            return
        exc = done.exception()
        if exc is not None:
            logger.warning(
                "后台节点修复失败 run=%s node=%s: %s: %s",
                run.run_id, target.node_id, type(exc).__name__, exc,
            )

    task.add_done_callback(_cleanup)


def _cancel_node_visual_repairs(run_id: str) -> None:
    for key, task in list(_VISUAL_REPAIR_JOBS.items()):
        if key[0] != run_id:
            continue
        _VISUAL_REPAIR_JOBS.pop(key, None)
        if not task.done():
            task.cancel()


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


@router.post("/guide/chat")
async def guide_chat(payload: dict[str, Any]) -> dict[str, Any]:
    """入口对话（Skill 驱动）：表一收集 → 表二推导 → 表三定死 → 缺口追问 → 确认交付。

    请求：{messages, tables?, confirmed?, answers?, meta?}
      - tables：PRD §6.4 三表草稿（user_facts/derived/locks），前端回传增量维护；首次不传则为空。
      - answers：AskUser 卡片答案，按 targetField 键控（story_wish/tone/time_budget/protagonist_gender/__confirm__）。
      - meta：字段来源与证据（reply.meta 原样回传），不进三表。
    兼容：仍接受 intent 字段作为三表别名（旧前端）。
    响应契约见 pipeline/guide_skill.py：
      {reply, ready, need_confirm, missing_fields, tables, ask_user, meta}
    """
    messages = payload.get("messages") or []
    tables = payload.get("tables")
    if tables is None:
        tables = payload.get("intent")  # 向后兼容：旧前端把三表塞在 intent 字段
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
    return await _AGENT.guide_chat_agent.chat_turn(
        messages, tables, confirmed=bool(payload.get("confirmed")),
        answers=answers, meta=meta,
    )


@router.get("/auth/me")
async def auth_me(request: Request, response: Response, show_mock_code: bool = False) -> dict[str, Any]:
    """Resolve the session on the server; a guest may continue playing as before."""
    actor = get_actor(request, response)
    user = IDENTITIES.session_user(request.cookies.get("lks_sid")) if actor.user_id else None
    from ..config import get_settings
    settings = get_settings()
    response.headers["Cache-Control"] = "no-store"
    status = {
        "authenticated": bool(user), "auth_mode": settings.auth_mode, "user": user,
        "mock_login_available": settings.app_env == "dev" and settings.auth_mode == "mock",
    }
    if show_mock_code and status["mock_login_available"] and user and user["auth_source"] == "mock":
        status["mock_login_code"] = mock_code_for_user(request, response, user)
    return status


@router.post("/auth/mock-login")
async def auth_mock_login(
    request: Request, response: Response, payload: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Development-only account; the display nickname is not an authentication key."""
    from ..config import get_settings
    settings = get_settings()
    if settings.app_env != "dev" or settings.auth_mode != "mock":
        raise HTTPException(status_code=404, detail="MOCK_LOGIN_UNAVAILABLE")
    response.headers["Cache-Control"] = "no-store"
    actor = get_actor(request, response)
    if actor.user_id:
        user = IDENTITIES.session_user(request.cookies.get("lks_sid"))
        code = mock_code_for_user(request, response, user) if user and user["auth_source"] == "mock" else None
        return {"user": user, "claimed_runs_count": 0, "mock_login_code": code}
    nickname = str((payload or {}).get("nickname") or "看山旅人").strip()
    if not 1 <= len(nickname) <= 32:
        raise HTTPException(status_code=400, detail="INVALID_NICKNAME")
    code = str((payload or {}).get("login_code") or "").strip()
    user, code = log_in_mock(request, response, nickname, code)
    count = _RUNS.claim_anon_runs(actor.anon_token or "", user["id"])
    _COMMUNITY.claim_anon_posts(actor.anon_token or "", user["id"])
    return {"user": user, "claimed_runs_count": count, "mock_login_code": code}


@router.post("/auth/logout")
async def auth_logout(request: Request, response: Response) -> dict[str, bool]:
    from ..config import get_settings
    settings = get_settings()
    if settings.app_env == "dev" and settings.auth_mode == "mock":
        user = IDENTITIES.session_user(request.cookies.get("lks_sid"))
        if user and user["auth_source"] == "mock":
            mock_code_for_user(request, response, user)
    log_out(request, response)
    return {"logged_out": True}


@router.post("/stories")
async def create_story(payload: dict[str, Any], actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    raw = payload.get("intent") or payload
    # 蓝图：三表是入口与下游的唯一契约；下游只读三表，不读原始对话。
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
    # 主链路：三表先交主 Agent。缺口精判挪进开局流、与搜索并行，建 run 用规则兜底立即返回。
    if gap is None and isinstance(raw_tables, dict):
        gap = derive_initial_gap(raw_tables)  # 规则兜底；LLM 精判在 quick_open_stream 内补做
    run = _AGENT.create_run(
        intent,
        entry_mode=str(payload.get("entry_mode") or "guided"),
        user_id=actor.user_id,
        anon_token=actor.anon_token,
        enable_minigames=payload.get("enable_minigames") is True,
        narrative_gap=gap,
        blueprint_tables=raw_tables if isinstance(raw_tables, dict) else None,
    )
    await _save_run(run)
    return {"run": run.public_dump()}


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _stream_response(events: AsyncIterator[str]) -> StreamingResponse:
    return StreamingResponse(events, media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def _opening_job(run: StoryRun, kind: str, factory) -> tuple[asyncio.Task, list[dict[str, Any]], str]:
    """Share one opening producer per run across reconnecting clients and endpoints."""
    existing = _OPEN_JOBS.get(run.run_id)
    if existing is not None and not existing[0].done():
        if existing[2] != kind:
            raise HTTPException(status_code=409, detail="已有开局生成任务，请继续原开局")
        return existing
    events: list[dict[str, Any]] = []
    _AGENT._opening_active.add(run.run_id)

    async def produce() -> None:
        try:
            # Save a selected opening before the first model request.
            await _save_run(run)
            async with asyncio.timeout(240):
                async for ev in factory():
                    events.append(ev)
        except Exception as exc:
            code = exc.status_code if isinstance(exc, LLMCallError) else 500
            message = "开局生成超时，可继续重试" if isinstance(exc, TimeoutError) else str(exc)
            events.append({"event": "error", "data": {"code": code, "message": message}})
        finally:
            try:
                await _save_run(run)
            finally:
                _AGENT._opening_active.discard(run.run_id)

    task = asyncio.create_task(produce())
    job = (task, events, kind)
    _OPEN_JOBS[run.run_id] = job

    def cleanup(t: asyncio.Task) -> None:
        if _OPEN_JOBS.get(run.run_id, (None,))[0] is t:
            _OPEN_JOBS.pop(run.run_id, None)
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
        return _AGENT.node_view(run, node.node_id)
    if run.tree.nodes or run.entered_node_ids or run.pending_choice:
        # A missing pointer in a nonempty tree is not permission to start over.
        raise HTTPException(status_code=409, detail="存档节点不完整，已保留原有分支")
    return None


@router.post("/stories/{run_id}/quick-open/stream")
async def quick_open_stream(run_id: str, actor: Actor = Depends(get_actor)) -> StreamingResponse:
    """One detached opening producer; reconnecting readers replay existing events."""
    from ..config import get_settings
    run = _get_run(run_id, actor)
    existing = _OPEN_JOBS.get(run_id)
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
    job = _opening_job(run, "quick", lambda: _AGENT.quick_open_stream(run))
    return _stream_response(_subscribe_opening(job))


def _confirmed_opening_job(run: StoryRun, opening_id: str):
    existing = _OPEN_JOBS.get(run.run_id)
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
    # Pin the existing choice before starting work. Failed retries cannot switch it.
    run.opening_id = opening_id
    run.blueprint.selected_opening_id = opening_id
    return _opening_job(run, kind, lambda: _AGENT.confirm_opening_stream(run, opening_id))


def _confirmation_payload(run: StoryRun, node: dict[str, Any]) -> dict[str, Any]:
    return {"run": run.public_dump(), "root": node,
            "blueprint": run.blueprint.public_dump() if run.blueprint else None}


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


@router.post("/stories/{run_id}/opening")
async def open_story(run_id: str, actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    """兼容开局：自动选定最佳候选，复用已有开局或生成任务。"""
    run = _get_run(run_id, actor)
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
    run = _get_run(run_id, actor)
    if run.intent is None:
        raise HTTPException(status_code=400, detail="INTENT_MISSING")
    candidates = run.blueprint.opening_candidates if run.blueprint else []
    if not candidates:
        if _committed_opening(run) is not None or run.opening_id:
            raise HTTPException(status_code=409, detail="已有开局，请返回故事")
        existing = _OPEN_JOBS.get(run_id)
        if existing is not None and not existing[0].done() and existing[2] != "prepare":
            raise HTTPException(status_code=409, detail="开局正在生成，请继续原开局")
        # Prevent two candidate searches and the quick-open job from racing.
        async def prepare():
            result = await _AGENT.prepare_openings(run)
            await _save_run(run)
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
    run = _get_run(run_id, actor)
    if run.intent is None:
        raise HTTPException(status_code=400, detail="INTENT_MISSING")
    return await _wait_for_confirmation(run, opening_id)


@router.post("/stories/{run_id}/openings/{opening_id}/confirm/stream")
async def confirm_opening_stream(run_id: str, opening_id: str, actor: Actor = Depends(get_actor)) -> StreamingResponse:
    run = _get_run(run_id, actor)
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
    run = _get_run(run_id, actor)
    return {
        "blueprint": run.blueprint.public_dump() if run.blueprint else None,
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
async def get_node(run_id: str, node_id: str, actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    run = _get_run(run_id, actor)
    target = run.tree.nodes.get(node_id)
    if target is None:
        raise HTTPException(status_code=404, detail="NODE_NOT_FOUND")
    node = _AGENT.node_view(run, node_id)
    if not node:
        raise HTTPException(status_code=404, detail="NODE_NOT_FOUND")
    _schedule_node_visual_repair(run, target)
    return {"node": node}


def _choice_response(run: StoryRun, node: StoryNode) -> dict[str, Any]:
    return {
        "node": _AGENT.node_view(run, node.node_id),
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


@router.post("/stories/{run_id}/nodes/{node_id}/choose")
async def choose_node(
    run_id: str, node_id: str, payload: dict[str, Any],
    actor: Actor = Depends(get_actor),
) -> dict[str, Any]:
    run = _get_run(run_id, actor)
    choice_id, custom_choice, request_id, epoch = _choice_args(payload)
    try:
        node = await _AGENT.choose(run, node_id, choice_id, custom_choice=custom_choice,
                                   request_id=request_id, navigation_epoch=epoch)
    except ValueError as exc:
        raise HTTPException(status_code=409 if str(exc).startswith(("STALE_NODE", "CHOICE_PENDING", "CHOICE_REQUEST_CONFLICT")) else 400, detail=str(exc))
    except KeyError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except LLMCallError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
    except TimeoutError:
        raise HTTPException(status_code=504, detail="生成超时，可使用原请求继续")
    return _choice_response(run, node)


@router.post("/stories/{run_id}/nodes/{node_id}/choose/stream")
async def choose_node_stream(
    run_id: str, node_id: str, payload: dict[str, Any],
    actor: Actor = Depends(get_actor),
) -> StreamingResponse:
    run = _get_run(run_id, actor)
    choice_id, custom_choice, request_id, epoch = _choice_args(payload)
    request_id = request_id or uuid.uuid4().hex

    # The choice itself owns a detached, shielded task keyed by request_id.
    # This outer subscriber does not cancel it when the browser disconnects.
    task = asyncio.create_task(_AGENT.choose(
        run, node_id, choice_id, custom_choice=custom_choice,
        request_id=request_id, navigation_epoch=epoch,
    ))
    task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)
    async def event_stream() -> AsyncIterator[str]:
        last_state = None
        last_ping = asyncio.get_running_loop().time()
        while not task.done():
            # Don't expose a sibling draft or any pages until this request is accepted.
            pending = run.pending_choice
            if pending and pending.get("request_id") == request_id and pending.get("fingerprint") == [
                node_id, choice_id or "", custom_choice or "", "",
            ]:
                state = _AGENT.generation_state(run, node_id, choice_id, custom_choice, request_id)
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


@router.post("/stories/{run_id}/nodes/{node_id}/choices/{choice_id}/minigame/start")
async def start_minigame(
    run_id: str, node_id: str, choice_id: str, payload: dict[str, Any]
,
    actor: Actor = Depends(get_actor),
) -> dict[str, Any]:
    run = _get_run(run_id, actor)
    try:
        session = await _MINIGAMES.start(
            run,
            node_id,
            choice_id,
            str(payload.get("client_request_id") or ""),
            _AGENT,
        )
    except MiniGameError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))
    return {"session": session.public_dump()}


@router.get("/stories/{run_id}/minigame-sessions/{session_id}")
async def resume_minigame(run_id: str, session_id: str, actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    run = _get_run(run_id, actor)
    try:
        session = await _MINIGAMES.resume(run, session_id, _AGENT)
    except MiniGameError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))
    return {"session": session.public_dump()}


@router.post("/stories/{run_id}/minigame-sessions/{session_id}/complete")
async def complete_minigame(
    run_id: str, session_id: str, payload: dict[str, Any]
,
    actor: Actor = Depends(get_actor),
) -> dict[str, Any]:
    run = _get_run(run_id, actor)
    answer = payload.get("answer")
    if answer is not None and not isinstance(answer, dict):
        raise HTTPException(status_code=400, detail="MINIGAME_ANSWER_MUST_BE_OBJECT")
    raw_commit = payload.get("commit", True)
    if not isinstance(raw_commit, bool):
        raise HTTPException(status_code=400, detail="MINIGAME_COMMIT_MUST_BE_BOOL")
    try:
        session, node = await _MINIGAMES.complete(
            run, session_id, answer, _AGENT, commit=raw_commit
        )
    except MiniGameError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))
    except LLMCallError as exc:
        # 结果已由服务端判定并持久化；相同 session 可重试完成剧情推进。
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
    node_id = node.node_id if node is not None else session.next_node_id
    node_view = _AGENT.node_view(run, node_id) if node_id else None
    return {
        "session": session.public_dump(),
        "result": session.result,
        "resolved_choice_id": session.resolved_choice_id,
        "node": node_view,
        "status": run.status,
        "completed": run.status == "completed",
        "ending": run.ending_text if run.status == "completed" else None,
    }


@router.get("/stories/{run_id}/history")
async def get_history(run_id: str, actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    """返回当前主线走过的全部分支历程，供右侧圆点轨道与只读回看面板使用。"""
    run = _get_run(run_id, actor)
    return {
        "run_id": run.run_id,
        "current_node_id": run.tree.current_node_id,
        "history": _AGENT.path_history(run),
    }


@router.post("/stories/{run_id}/rewind")
async def rewind_story(
    run_id: str, payload: dict[str, Any] | None = None
,
    actor: Actor = Depends(get_actor),
) -> dict[str, Any]:
    """回退到上一分支或指定的祖先历史节点，同步回滚账本并恢复重选状态。"""
    run = _get_run(run_id, actor)
    prev_id = run.tree.current_node_id
    target_node_id = str((payload or {}).get("target_node_id") or "").strip() or None
    try:
        node = await _AGENT.rewind(run, target_node_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    await _save_run(run)
    return {
        "node": _AGENT.node_view(run, node.node_id),
        "status": run.status,
        "rewound_from_node_id": prev_id,
        "navigation_epoch": run.navigation_epoch,
        "history": _AGENT.path_history(run),
    }


@router.post("/stories/{run_id}/finish")
async def finish_story(run_id: str, actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    """手动收束（可选；正常由结局判定自动触发）。"""
    run = _get_run(run_id, actor)
    try:
        ending = await _AGENT.finish(run)
    except LLMCallError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
    await _save_run(run)
    return {"ending": ending, "sources": run.sources}


@router.get("/stories/{run_id}/tree")
async def get_tree(run_id: str, actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    run = _get_run(run_id, actor)
    return {"tree": _AGENT.tree_view(run)}


@router.get("/stories/{run_id}/ledger")
async def get_ledger(run_id: str, path_id: str | None = None, actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    run = _get_run(run_id, actor)
    current = run.tree.nodes.get(run.tree.current_node_id or "")
    active_path = path_id or (current.path_id if current else "root")
    ledger = run.ledger.model_dump(mode="json")
    ledger["characterProfiles"] = run.ledger.character_profiles(active_path)
    return {"ledger": ledger, "path_id": active_path}


@router.patch("/stories/{run_id}/characters/{character_id}/voice")
async def update_character_voice(
    run_id: str, character_id: str, payload: dict[str, Any]
,
    actor: Actor = Depends(get_actor),
) -> dict[str, Any]:
    """只更新当前故事路径中已有 Ledger 人物的 voice_id，不创建第二套人物库。"""
    run = _get_run(run_id, actor)
    voice_id = payload.get("voice_id")
    if not isinstance(voice_id, str) or not voice_id.strip() or len(voice_id.strip()) > 200:
        raise HTTPException(status_code=400, detail="VOICE_ID_REQUIRED")

    current = run.tree.nodes.get(run.tree.current_node_id or "")
    active_path = current.path_id if current else "root"
    registry = CharacterRegistry(run.ledger)
    person = registry.query_by_id(character_id)
    if person is None or not run.ledger.person_scope_matches(person, active_path):
        raise HTTPException(status_code=404, detail="CHARACTER_NOT_FOUND_ON_ACTIVE_PATH")

    clean_voice_id = voice_id.strip()
    updated = registry.update(character_id, {"voice_id": clean_voice_id}, path_id=active_path)
    run.voice_assignments[character_id] = clean_voice_id
    for node in run.tree.nodes.values():
        for seg in node.speech_segments:
            if seg.character_id == character_id and seg.beat_type in (None, "dialogue", "action", "expression"):
                seg.voice_id = clean_voice_id
    await _save_run(run)
    profile = next(
        (item for item in run.ledger.character_profiles(active_path) if item.get("characterId") == character_id),
        updated.model_dump(mode="json"),
    )
    return {"character": updated.model_dump(mode="json"), "character_profile": profile}


@router.get("/tts/catalog")
@router.get("/tts/voices")
async def list_tts_voices() -> dict[str, Any]:
    """返回可用云端 TTS 音色目录（默认免密钥 edge-tts；配置 BREEZE_API_KEY 时优先 Breeze Blue）。"""
    svc = TTSService()
    if not svc.is_enabled:
        return {"provider": svc.active_provider, "enabled": False, "voices": []}
    try:
        voices = await svc.list_voices()
        return {"provider": svc.active_provider, "enabled": True, "voices": voices}
    except Exception as exc:  # noqa: BLE001 - 目录拉取失败不阻断前端打开页面
        return {
            "provider": svc.active_provider,
            "enabled": True,
            "voices": [],
            "error": str(exc)[:160],
        }


@router.post("/tts/synthesize")
async def synthesize_tts_audio(payload: dict[str, Any], request: Request) -> Response:
    """将纯对白正文合成为音频（默认免密钥 edge-tts；配置 BREEZE_API_KEY 优先 Breeze，或可通过 TTS_PROVIDER=zhipu 切换智谱）。"""
    beat_type = payload.get("beat_type")
    if beat_type is not None and str(beat_type).strip():
        if str(beat_type).strip().lower() != "dialogue":
            return Response(status_code=204)

    raw_text = str(payload.get("text") or "")
    if not extract_spoken_dialogue_text(raw_text):
        return Response(status_code=204)

    svc = TTSService()
    try:
        raw_speed = payload.get("speed", 1.0)
        speed = float(raw_speed) if raw_speed is not None else 1.0
    except (TypeError, ValueError):
        speed = 1.0

    persona = payload.get("persona") if isinstance(payload.get("persona"), dict) else None
    prefer_stream = bool(payload.get("prefer_stream"))
    low_priority = str(payload.get("priority") or "").strip().lower() == "low"
    req_voice_id = str(payload.get("voice_id") or "") or None
    req_gender = str(payload.get("gender") or "") or None
    req_age = (
        str(payload.get("age") or "").strip()
        or (str(persona.get("age") or persona.get("age_range") or "").strip() if persona else "")
        or None
    )
    req_char_id = str(payload.get("character_id") or "") or None

    if prefer_stream:
        try:
            prepared = await svc.prepare_stream(
                raw_text,
                voice_id=req_voice_id,
                gender=req_gender,
                age=req_age,
                character_id=req_char_id,
                speed=speed,
                persona=persona,
            )
        except TTSNotConfiguredError as exc:
            raise HTTPException(status_code=503, detail="TTS_NOT_CONFIGURED") from exc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail="TTS_SYNTHESIS_FAILED") from exc

        if prepared is None:
            return Response(status_code=204)
        if prepared.cached_audio is not None:
            return Response(
                content=prepared.cached_audio,
                media_type=prepared.media_type,
                headers={"Cache-Control": "public, max-age=86400"},
            )
        return JSONResponse({"audio_url": f"/api/v2/tts/stream/{prepared.ticket_id}"})

    try:
        res = await svc.synthesize(
            raw_text,
            voice_id=req_voice_id,
            gender=req_gender,
            age=req_age,
            character_id=req_char_id,
            speed=speed,
            persona=persona,
            is_disconnected=request.is_disconnected,
            low_priority=low_priority,
        )
    except TTSNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail="TTS_NOT_CONFIGURED") from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail="TTS_SYNTHESIS_FAILED") from exc

    if res is None:
        return Response(status_code=204)
    audio_bytes, media_type = res
    return Response(
        content=audio_bytes,
        media_type=media_type,
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get("/tts/stream/{ticket_id}")
async def stream_tts_audio(ticket_id: str, request: Request) -> StreamingResponse:
    """按流式票据实时透传 MP3 音频分片，关闭代理缓冲以实现 0.5s~1s 首包起播。"""
    svc = TTSService()
    if not svc.has_stream_ticket(ticket_id):
        raise HTTPException(status_code=404, detail="TTS_STREAM_TICKET_NOT_FOUND")
    return StreamingResponse(
        svc.stream_by_ticket(ticket_id, is_disconnected=request.is_disconnected),
        media_type="audio/mpeg",
        headers={
            "Cache-Control": "no-transform",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/stories/{run_id}/played")
async def mark_story_played(run_id: str, actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    """Explicit archive entry; update only play time under the existing run lock."""
    run = _get_run(run_id, actor)
    async with _AGENT.run_lock(run_id):
        run.last_played_at = utc_now()
        await _RUNS.save_async(run)
    return {"last_played_at": run.last_played_at.isoformat()}


def _resolve_author_nickname(raw: str, actor: Actor, request: Request) -> str:
    nickname = str(raw or "").strip()[:24]
    if not nickname and actor.user_id:
        user = IDENTITIES.session_user(request.cookies.get("lks_sid"))
        if user and user.get("nickname"):
            nickname = str(user["nickname"]).strip()[:24]
    return nickname or "看山旅人"


@router.get("/stories/{run_id}/share-card")
async def get_story_share_card(
    run_id: str,
    request: Request,
    refresh_verdict: bool = False,
    actor: Actor = Depends(get_actor),
) -> dict[str, Any]:
    """返回已完结故事的分享海报元数据（含 DeepSeek 通关判词、抉择足迹与扫码分享 ID）。"""
    run = _get_run(run_id, actor)
    try:
        card = await _AGENT.generate_share_card(run, force_refresh_verdict=refresh_verdict)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    share_post = _COMMUNITY.ensure_share_link(
        run_id=run.run_id,
        actor=actor,
        author_nickname=_resolve_author_nickname("", actor, request),
        title=str(card.get("title") or run.title or "人生岔路口")[:24],
        genre=str(card.get("genre") or "realistic"),
        genre_label=str(card.get("genre_label") or "都市·现实"),
        tone=str(card.get("tone") or ""),
        theme=str(card.get("theme") or ""),
        cover_url=str(card.get("cover_url") or ""),
        quote=str(card.get("verdict") or "")[:80] or "有些路不是想明白了才走，而是迈出第一步才看见方向。",
        choice_trail=list(card.get("choice_trail") or []),
        ending_excerpt=str(card.get("ending_excerpt") or ""),
        stage_count=int(card.get("stage_count") or 1),
    )
    card["share_post_id"] = share_post["post_id"]
    published = share_post if share_post.get("status") == "published" else _COMMUNITY.get_post_by_run(run_id, actor)
    card["community_post"] = (
        {
            "post_id": published["post_id"],
            "user_note": published["user_note"],
            "poster_style": published["poster_style"],
            "likes_count": published["likes_count"],
            "replays_count": published["replays_count"],
        }
        if published is not None
        else None
    )
    return {"share_card": card}


# ---------------------------------------------------------------------------
# 岔路口社区广场 API（分享发布、广场浏览/筛选/排序、共鸣点赞、同主题再走一遍）
# ---------------------------------------------------------------------------


@router.post("/community/posts")
async def publish_community_post(
    payload: dict[str, Any],
    request: Request,
    actor: Actor = Depends(get_actor),
) -> dict[str, Any]:
    """将已完结的对局连同海报判词、版式与旅人感想发布到社区广场。"""
    run_id = str(payload.get("run_id") or "").strip()
    if not run_id:
        raise HTTPException(status_code=400, detail="RUN_ID_REQUIRED")
    run = _get_run(run_id, actor)
    if run.status != "completed":
        raise HTTPException(status_code=400, detail="STORY_NOT_COMPLETED")

    try:
        card = await _AGENT.generate_share_card(run, force_refresh_verdict=False)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    raw_title = (
        str(payload.get("title") or "")
        .replace("\r", " ")
        .replace("\n", " ")
        .strip()
        .strip("《》「」『』\"' ")[:24]
    )
    post_title = raw_title or str(card.get("title") or run.title or "人生岔路口")[:24]

    raw_quote = str(payload.get("quote") or "").replace("\r", " ").replace("\n", " ").strip()
    quote = (raw_quote or str(card.get("verdict") or "")).strip()[:80]
    if not quote:
        quote = "有些路不是想明白了才走，而是迈出第一步才看见方向。"

    user_note = str(payload.get("user_note") or "").replace("\r", " ").replace("\n", " ").strip()[:140]
    raw_style = str(payload.get("poster_style") or "xuan").strip().lower()
    poster_style = raw_style if raw_style in VALID_POSTER_STYLES else "xuan"

    nickname = _resolve_author_nickname(str(payload.get("author_nickname") or ""), actor, request)

    post = _COMMUNITY.publish_post(
        run_id=run.run_id,
        actor=actor,
        author_nickname=nickname,
        title=post_title,
        genre=str(card.get("genre") or "realistic"),
        genre_label=str(card.get("genre_label") or "都市·现实"),
        tone=str(card.get("tone") or ""),
        theme=str(card.get("theme") or ""),
        cover_url=str(card.get("cover_url") or ""),
        quote=quote,
        user_note=user_note,
        choice_trail=list(card.get("choice_trail") or []),
        ending_excerpt=str(card.get("ending_excerpt") or ""),
        stage_count=int(card.get("stage_count") or 1),
        poster_style=poster_style,
    )
    return {"post": post}


@router.get("/community/posts")
async def list_community_posts(
    genre: str | None = None,
    sort: str = "latest",
    limit: int = 24,
    offset: int = 0,
    actor: Actor = Depends(get_actor),
) -> dict[str, Any]:
    """公开获取社区广场作品列表，支持题材筛选与最新/最多共鸣排序。"""
    norm_sort = "popular" if sort == "popular" else "latest"
    posts, total = _COMMUNITY.list_posts(
        genre=genre,
        sort=norm_sort,
        limit=limit,
        offset=offset,
        actor=actor,
    )
    return {"posts": posts, "total": total}


@router.get("/community/posts/{post_id}")
async def get_community_post(
    post_id: str,
    actor: Actor = Depends(get_actor),
) -> dict[str, Any]:
    """公开获取单个分享作品详情及关联的完整故事历程（序章、全幕正文与岔路选项）。"""
    post = _COMMUNITY.get_post(post_id, actor=actor)
    if post is None:
        raise HTTPException(status_code=404, detail="COMMUNITY_POST_NOT_FOUND")
    story_payload: dict[str, Any] | None = None
    run = _RUNS.get(post["run_id"])
    if run is not None:
        chapters = _AGENT.path_history(run)
        prologue = [
            p.strip() for p in (run.prologue or [])
            if isinstance(p, str) and p.strip()
        ]
        story_payload = {
            "run_id": run.run_id,
            "title": post["title"],
            "genre": post["genre"],
            "genre_label": post["genre_label"],
            "prologue": prologue,
            "chapters": chapters,
        }
    return {"post": post, "story": story_payload}


@router.post("/community/posts/{post_id}/like")
async def toggle_community_like(
    post_id: str,
    actor: Actor = Depends(get_actor),
) -> dict[str, Any]:
    """为社区作品切换共鸣点赞状态（同访客/用户自动去重）。"""
    result = _COMMUNITY.toggle_like(post_id, actor)
    if result is None:
        raise HTTPException(status_code=404, detail="COMMUNITY_POST_NOT_FOUND")
    liked, likes_count = result
    return {"post_id": post_id, "liked": liked, "likes_count": likes_count}


@router.post("/community/posts/{post_id}/replay")
async def replay_community_post(
    post_id: str,
    actor: Actor = Depends(get_actor),
) -> dict[str, Any]:
    """记录同主题再走一遍次数，并返回可直接建局的种子设定。"""
    post = _COMMUNITY.record_replay(post_id, actor=actor)
    if post is None:
        raise HTTPException(status_code=404, detail="COMMUNITY_POST_NOT_FOUND")
    return {
        "post_id": post_id,
        "replays_count": post["replays_count"],
        "seed": {
            "theme": post["theme"] or post["title"],
            "genre": post["genre"],
            "tone": post["tone"] or "克制真实",
        },
    }


@router.delete("/community/posts/{post_id}")
async def delete_community_post(
    post_id: str,
    actor: Actor = Depends(get_actor),
) -> dict[str, Any]:
    """作者撤回自己发布到社区广场的作品。"""
    outcome = _COMMUNITY.delete_post(post_id, actor)
    if outcome == "not_found":
        raise HTTPException(status_code=404, detail="COMMUNITY_POST_NOT_FOUND")
    if outcome == "forbidden":
        raise HTTPException(status_code=403, detail="COMMUNITY_POST_FORBIDDEN")
    return {"deleted": True, "post_id": post_id}


@router.get("/stories/{run_id}")
async def get_story(run_id: str, actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    run = _get_run(run_id, actor)
    payload = run.public_dump()
    current = run.tree.nodes.get(run.tree.current_node_id or "")
    active_path = current.path_id if current else "root"
    payload["ledger"]["characterProfiles"] = run.ledger.character_profiles(active_path)
    from ..config import get_settings
    job = _OPEN_JOBS.get(run_id)
    settings = get_settings()
    # The offline demo can resume an unopened archive through the existing candidate picker.
    # A live quick opening, when available, still resumes its original stream.
    if job and not job[0].done():
        fast_open = job[2] == "quick"
    else:
        fast_open = settings.fast_open and (settings.strict_llm or not settings.use_mock_llm)
    _schedule_node_visual_repair(run)
    return {"run": payload, "fast_open": fast_open}


@router.get("/stories")
async def list_stories(actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    runs = _RUNS.list_owned_runs(user_id=actor.user_id, anon_token=actor.anon_token)
    return {"runs": [r.public_dump() for r in runs]}


@router.delete("/stories/{run_id}")
async def delete_story(run_id: str, actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    _get_run(run_id, actor)
    _cancel_node_visual_repairs(run_id)
    job = _OPEN_JOBS.pop(run_id, None)
    if job and not job[0].done():
        job[0].cancel()
    async with _AGENT.run_lock(run_id):
        deleted = _RUNS.delete(run_id)
    return {"deleted": deleted, "run_id": run_id}


@router.get("/minigames/catalog")
async def get_minigame_catalog() -> dict[str, Any]:
    """返回全部可游玩过场小游戏目录（供小游戏实验室展示与直接试玩）。"""
    return {"games": list_minigame_catalog()}


@router.get("/minigames/records")
async def get_minigame_records(actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    records = await asyncio.to_thread(_RUNS.minigame_records, actor)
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
    _prune_preview_sessions(now)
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
    await asyncio.to_thread(_RUNS.start_preview_play, session_id, game_type, now.isoformat(), actor)
    _PREVIEW_SESSIONS[session_id] = session
    return {"session": session.public_dump()}


@router.post("/minigames/preview/{session_id}/submit")
async def submit_minigame_preview(
    session_id: str, payload: dict[str, Any], actor: Actor = Depends(get_actor)
) -> dict[str, Any]:
    """用原游戏裁判结算本次试玩。"""
    session = _PREVIEW_SESSIONS.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="MINIGAME_PREVIEW_NOT_FOUND")
    now = utc_now()
    expires_at = (
        session.expires_at
        if session.expires_at.tzinfo is not None
        else session.expires_at.replace(tzinfo=timezone.utc)
    )
    if now >= expires_at or session.status != "pending":
        _PREVIEW_SESSIONS.pop(session_id, None)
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
        _RUNS.finish_preview_play, session_id, now.isoformat(), passed, score, actor
    )
    if not finished:
        raise HTTPException(status_code=403, detail="MINIGAME_PREVIEW_NOT_OWNED")
    session.result = "passed" if passed else "failed"
    session.status = "committed"
    session.resolved_choice_id = session.choice_id if passed else session.failure_choice_id
    session.completed_at = now
    _PREVIEW_SESSIONS.pop(session_id, None)
    return {"session": session.public_dump(), "score": score}


# ---------------------------------------------------------------------------
# BGM 曲库管理（开发模式可用，不做复杂权限；玩家侧无需接口——
# 选曲结果已随 node.bgm 随剧情下发，音频文件走 /music 静态通道）
# ---------------------------------------------------------------------------


def _require_music():
    if _MUSIC is None or not hasattr(_MUSIC, "curator"):
        raise HTTPException(status_code=503, detail="MUSIC_LIBRARY_UNAVAILABLE")
    return _MUSIC


@router.get("/music/tracks")
async def list_music_tracks(status: str | None = None) -> dict[str, Any]:
    """列出曲库档案卡；status 可选 candidate / approved / disabled。"""
    music = _require_music()
    if status and status not in ("candidate", "approved", "disabled"):
        raise HTTPException(status_code=400, detail="INVALID_STATUS")
    cards = music.store.list(status=status)
    return {"tracks": [music.track_view(c) for c in cards]}


@router.get("/music/candidates")
async def list_music_candidates() -> dict[str, Any]:
    """列出 candidates/ 目录里还没登记档案卡的音频文件。"""
    music = _require_music()
    return {"candidates": music.curator.list_candidate_files()}


@router.post("/music/tracks")
async def register_music_track(payload: dict[str, Any]) -> dict[str, Any]:
    """登记候选文件为档案卡（status=candidate），试听通过后再调 approve 转正。"""
    music = _require_music()
    filename = payload.get("filename")
    title = payload.get("title")
    if not isinstance(filename, str) or not filename.strip():
        raise HTTPException(status_code=400, detail="FILENAME_REQUIRED")
    if not isinstance(title, str) or not title.strip():
        raise HTTPException(status_code=400, detail="TITLE_REQUIRED")
    try:
        card = music.curator.register(
            filename=filename.strip(),
            title=title.strip(),
            artist=str(payload.get("artist", "") or ""),
            mood=str(payload.get("mood", "") or ""),
            timing=str(payload.get("timing", "") or ""),
            rhythm=str(payload.get("rhythm", "中") or "中"),
            source_site=str(payload.get("source_site", "") or ""),
            source_url=str(payload.get("source_url", "") or ""),
            license=str(payload.get("license", "") or ""),
            note=str(payload.get("note", "") or ""),
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    music.store.save()
    return {"track": music.track_view(card)}


@router.patch("/music/tracks/{track_id}")
async def update_music_track(track_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """改档案卡标签 / 介绍 / 播放细节（fade_seconds / volume / is_default 等）。"""
    music = _require_music()
    if not isinstance(payload, dict) or not payload:
        raise HTTPException(status_code=400, detail="EMPTY_PATCH")
    try:
        card = music.store.update(track_id, payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    music.store.save()
    return {"track": music.track_view(card)}


@router.post("/music/tracks/{track_id}/approve")
async def approve_music_track(track_id: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """试听通过：候选 → 正式（文件搬到 approved/），可顺手设默认曲与播放细节。"""
    music = _require_music()
    body = payload or {}
    try:
        card = music.curator.approve(
            track_id,
            is_default=body.get("is_default"),
            fade_seconds=body.get("fade_seconds"),
            volume=body.get("volume"),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"track": music.track_view(card)}


@router.post("/music/tracks/{track_id}/disable")
async def disable_music_track(track_id: str) -> dict[str, Any]:
    """停用一首歌（不再参与选曲，文件保留在原位）。"""
    music = _require_music()
    try:
        card = music.curator.disable(track_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"track": music.track_view(card)}
