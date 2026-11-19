# -*- coding: utf-8 -*-
"""《人生岔路口》文生图资产服务"""
from .provider import ImageProvider, MockProvider, HTTPProvider, GenRequest, GenResult
from .service import AssetService
from .storage import CacheStore
from .transparent import make_transparent, TransparentResult
from .entry import StoryAssetGenerator, LayeredAsset, Portrait, CharacterProfile

__all__ = [
    "ImageProvider", "MockProvider", "HTTPProvider", "GenRequest", "GenResult",
    "AssetService", "CacheStore", "make_transparent", "TransparentResult",
    "StoryAssetGenerator", "LayeredAsset", "Portrait", "CharacterProfile",
]
