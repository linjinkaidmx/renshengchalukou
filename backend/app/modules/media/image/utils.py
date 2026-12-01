# -*- coding: utf-8 -*-
"""图像辅助工具（合并自 transparent.py 与 style_family.py）。

- make_transparent: 使用 rembg 对纯色底立绘进行抠图，未安装/失败时优雅降级
- family_for / families_for: 题材到画风族（写实/水墨/日漫）的统一隔离映射
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


@dataclass
class TransparentResult:
    image_bytes: bytes
    is_transparent: bool   # 是否真的抠出了透明底
    reason: str            # ok / no_rembg / failed


async def make_transparent(image_bytes: bytes) -> TransparentResult:
    """把纯色底立绘抠成透明底。异步包装，便于在 provider 里 await。"""
    try:
        from rembg import remove
    except ImportError:
        return TransparentResult(image_bytes, False, "no_rembg")

    try:
        from PIL import Image
        import io
        img = Image.open(io.BytesIO(image_bytes))
        out = remove(img)
        buf = io.BytesIO()
        out.save(buf, format="PNG")
        return TransparentResult(buf.getvalue(), True, "ok")
    except Exception as e:
        return TransparentResult(image_bytes, False, f"failed:{e}")


PHOTO_CINEMATIC = "photo-cinematic"
INK_WASH = "ink-wash"
ANIME_CEL = "anime-cel"

ALL_FAMILIES = (PHOTO_CINEMATIC, INK_WASH, ANIME_CEL)

_GENRE_FAMILY = {
    "realistic": PHOTO_CINEMATIC,
    "romance": PHOTO_CINEMATIC,
    "healing": PHOTO_CINEMATIC,
    "angst": PHOTO_CINEMATIC,
    "uplift": PHOTO_CINEMATIC,
    "suspense": PHOTO_CINEMATIC,
    "horror": PHOTO_CINEMATIC,
    "fantasy": INK_WASH,
    "ancient": INK_WASH,
}

_ANIME_WRITING_STYLES = {"light_novel", "anime", "manga", "轻小说", "日漫"}


def family_for(genre: str = "", writing_style: str = "") -> str:
    """按题材与文风推断本次故事应有的画风族。默认写实电影感。"""
    ws = (writing_style or "").strip().lower()
    if ws in _ANIME_WRITING_STYLES:
        return ANIME_CEL
    return _GENRE_FAMILY.get((genre or "").strip().lower(), PHOTO_CINEMATIC)


def families_for(genres: Iterable[str]) -> set[str]:
    """题材列表映射到画风族集合，用于多题材兼容匹配。"""
    return {_GENRE_FAMILY.get((g or "").strip().lower(), PHOTO_CINEMATIC) for g in genres}
