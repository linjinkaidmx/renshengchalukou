# -*- coding: utf-8 -*-
"""画风族（art_family）：让立绘与背景出自「同一画师」。

背景库 58 张：7 个题材是写实照片/电影感，fantasy 是水墨仙山；
立绘库现有 50 张全是日漫赛璐璐，与写实背景割裂。故引入统一画风族标签，
背景与立绘共用同一套枚举，匹配时按族约束、定制生图时注入对应画风锚点。

三族：
  photo-cinematic  写实电影感（realistic/romance/healing/angst/uplift/suspense/horror）
  ink-wash         水墨国风（fantasy）
  anime-cel        日漫赛璐璐（仅当用户明确选轻小说/日漫风，或历史库存 50 张）
"""
from typing import Iterable

PHOTO_CINEMATIC = "photo-cinematic"
INK_WASH = "ink-wash"
ANIME_CEL = "anime-cel"

ALL_FAMILIES = (PHOTO_CINEMATIC, INK_WASH, ANIME_CEL)

# 题材 -> 画风族。fantasy 走水墨，其余现实向题材走写实电影感。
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

# 明确选择日漫/轻小说文风时，覆盖题材映射。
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
