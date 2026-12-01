# -*- coding: utf-8 -*-
"""《人生岔路口》文生图资产服务"""
from __future__ import annotations

import os
from app.core.config import BACKEND_DIR


def _load_env() -> None:
    """从 backend/.env 加载环境变量（不依赖 python-dotenv），key 不硬编码进代码。"""
    env_path = BACKEND_DIR / ".env"
    if env_path.exists():
        with open(env_path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip())


_load_env()

from .provider import ImageProvider, MockProvider, LibraryOnlyProvider, HTTPProvider, GenRequest, GenResult
from .service import AssetService
from .storage import CacheStore
from .utils import (
    ALL_FAMILIES,
    ANIME_CEL,
    INK_WASH,
    PHOTO_CINEMATIC,
    TransparentResult,
    families_for,
    family_for,
    make_transparent,
)
from .entry import StoryAssetGenerator, LayeredAsset, Portrait, CharacterProfile
from .portrait_library import PortraitLibrary, PortraitEntry
from .scene_library import SceneLibrary, SceneEntry

__all__ = [
    "ImageProvider", "MockProvider", "LibraryOnlyProvider", "HTTPProvider", "GenRequest", "GenResult",
    "AssetService", "CacheStore", "make_transparent", "TransparentResult",
    "PHOTO_CINEMATIC", "INK_WASH", "ANIME_CEL", "ALL_FAMILIES", "family_for", "families_for",
    "StoryAssetGenerator", "LayeredAsset", "Portrait", "CharacterProfile",
    "PortraitLibrary", "PortraitEntry",
    "SceneLibrary", "SceneEntry",
]
