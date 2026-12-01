"""业务模块统一路由装配（汇总挂载 /api/v2 全部业务子路由）。"""

from __future__ import annotations

from fastapi import APIRouter

from app.modules.auth.router import router as auth_router
from app.modules.community.router import router as community_router
from app.modules.guide.router import router as guide_router
from app.modules.media.router import router as media_router
from app.modules.minigame.router import router as minigame_router
from app.modules.story.router import router as story_router
from app.modules.voice.router import router as voice_router

api_v2_router = APIRouter(prefix="/api/v2")
api_v2_router.include_router(guide_router)
api_v2_router.include_router(auth_router)
api_v2_router.include_router(story_router)
api_v2_router.include_router(minigame_router)
api_v2_router.include_router(voice_router)
api_v2_router.include_router(community_router)
api_v2_router.include_router(media_router)

__all__ = ["api_v2_router"]
