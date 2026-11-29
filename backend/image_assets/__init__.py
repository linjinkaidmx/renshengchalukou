# -*- coding: utf-8 -*-
"""《人生岔路口》文生图资产服务"""
import os


def _load_env():
    """从 .env 加载环境变量（简单实现，不依赖 python-dotenv），key 不硬编码进代码"""
    env_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"
    )
    if os.path.exists(env_path):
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
from .transparent import make_transparent, TransparentResult
from .entry import StoryAssetGenerator, LayeredAsset, Portrait, CharacterProfile
from .portrait_library import PortraitLibrary, PortraitEntry
from .scene_library import SceneLibrary, SceneEntry

__all__ = [
    "ImageProvider", "MockProvider", "LibraryOnlyProvider", "HTTPProvider", "GenRequest", "GenResult",
    "AssetService", "CacheStore", "make_transparent", "TransparentResult",
    "StoryAssetGenerator", "LayeredAsset", "Portrait", "CharacterProfile",
    "PortraitLibrary", "PortraitEntry",
    "SceneLibrary", "SceneEntry",
]
