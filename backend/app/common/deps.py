"""跨模块公共依赖、运行期单例与装配工厂。"""

from __future__ import annotations

import asyncio
from datetime import timezone
import logging
import os
from typing import Any

from fastapi import HTTPException

from app.core.config import (
    ASSETS_CACHE_DIR,
    BACKEND_DIR,
    DB_DIR,
    MUSIC_DIR,
    PORTRAITS_DIR,
    REPO_ROOT,
)
from app.modules.auth.service import Actor
from app.modules.community.repository import CommunityStore
from app.modules.minigame.service import MiniGameService
from app.modules.story.models import MiniGameSession, StoryNode, StoryRun
from app.modules.story.repository import StoryRunStore
from app.modules.story.service import MainAgent

logger = logging.getLogger("app.common.deps")


def _build_image_gen():
    """装配文生图链路；默认走本地静态库（library），保留显式关闭开关与模型兜底模式。"""
    mode = os.getenv("ENABLE_IMAGE_GEN", "library").strip().lower()
    library_only = mode in ("library", "local")
    if mode not in ("1", "true", "yes", "library", "local"):
        return None
    try:
        from app.modules.media.image import (
            AssetService,
            CacheStore,
            LibraryOnlyProvider,
            PortraitLibrary,
            SceneLibrary,
            StoryAssetGenerator,
        )
        from app.modules.media.image.provider import (
            HTTPProvider,
            SceneRoutingProvider,
            ZhipuProvider,
            resolve_image_roles,
        )
        from app.modules.media.image.scene_library import default_manifest_path

        assets_dir = ASSETS_CACHE_DIR
        assets_dir.mkdir(parents=True, exist_ok=True)
        store = None
        roles = None if library_only else resolve_image_roles(
            os.getenv("ZHIPU_API_KEY", ""), os.getenv("ARK_API_KEY", "")
        )
        if library_only or roles is None:
            provider: Any = LibraryOnlyProvider(assets_dir=str(assets_dir))
        else:
            portrait_role, scene_role = roles
            if portrait_role == "ark":
                ark_model = os.getenv("ARK_IMAGE_MODEL", "doubao-seedream-5-5-261028")
                portrait: Any = HTTPProvider(model=ark_model, assets_dir=str(assets_dir))
            else:
                portrait = ZhipuProvider(
                    model=os.getenv("ZHIPU_PORTRAIT_MODEL", "cogview-3-flash"),
                    assets_dir=str(assets_dir),
                )
            scene = None
            if scene_role == "zhipu":
                scene = ZhipuProvider(
                    model=os.getenv("ZHIPU_IMAGE_MODEL", "cogview-3-flash"),
                    assets_dir=str(assets_dir),
                )
            provider = SceneRoutingProvider(portrait, scene)
            DB_DIR.mkdir(parents=True, exist_ok=True)
            store = CacheStore(db_path=str(DB_DIR / "assets_cache.db"))
        service = AssetService(provider, timeout=float(os.getenv("IMAGE_TIMEOUT", "120")), store=store)

        library = None
        lib_dir = os.getenv("PORTRAIT_LIBRARY_DIR", "").strip() or str(PORTRAITS_DIR)
        if lib_dir and os.path.isdir(lib_dir):
            library = PortraitLibrary(lib_dir)

        scene_library = None
        try:
            custom_scene_dir = os.getenv("SCENE_LIBRARY_DIR", "").strip()
            if custom_scene_dir and os.path.isdir(custom_scene_dir):
                scene_library = SceneLibrary(custom_scene_dir)
            elif (BACKEND_DIR / "scene_library").is_dir():
                scene_library = SceneLibrary(str(BACKEND_DIR / "scene_library"))
            elif (REPO_ROOT / "frontend" / "public" / "bg-fallback").is_dir():
                scene_library = SceneLibrary(
                    str(REPO_ROOT / "frontend" / "public" / "bg-fallback"),
                    url_prefix="/bg-fallback",
                )
            elif (REPO_ROOT / "frontend" / "dist" / "bg-fallback").is_dir():
                scene_library = SceneLibrary(
                    str(REPO_ROOT / "frontend" / "dist" / "bg-fallback"),
                    url_prefix="/bg-fallback",
                )
            else:
                manifest = default_manifest_path()
                if manifest:
                    scene_library = SceneLibrary(manifest)
        except Exception:  # noqa: BLE001 - 场景库装配失败退回纯 AI 生图
            scene_library = None

        return StoryAssetGenerator(
            service,
            style_version=7,
            portrait_library=library,
            scene_library=scene_library,
        )
    except Exception:  # noqa: BLE001 - 装配失败一律退回纯文字，不影响开局
        return None


def _build_music_service():
    """装配 BGM 曲库（默认开启、零外部依赖、零成本）。"""
    try:
        from app.modules.media.music import MusicCurator, MusicLibraryStore, MusicService

        library_dir = MUSIC_DIR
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
        logging.getLogger("music_assets").warning(
            "[music] 曲库装配失败（本局无 BGM）: %s: %s", type(exc).__name__, exc
        )
        return None


_RUNS = StoryRunStore()
_COMMUNITY = CommunityStore()
_MUSIC = _build_music_service()
_AGENT = MainAgent(
    on_run_mutated=_RUNS.save_async,
    image_gen=_build_image_gen(),
    music_service=_MUSIC,
)
_MINIGAMES = MiniGameService()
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
