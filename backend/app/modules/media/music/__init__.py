# -*- coding: utf-8 -*-
"""
音乐曲库 music_assets：故事 BGM 的入库、选曲与兜底（对应 BGM 音乐库设计方案）。

与 image_assets 同层平行，模式一致：
- storage.py   曲库档案卡持久化（tracks.json 清单进 git，音频文件进 music_library/）
- service.py   曲库管理员：按幕的基调/时机/节奏打分选曲 + 三级兜底
- curator.py   候选池管理：队友收歌 → 登记 → 试听审核转正（候选→正式）

红线：音乐链路任何故障都不允许影响故事生成——所有入口只记 warning、返回 None。
"""
from .storage import TrackCard, MusicLibraryStore
from .service import BgmNeed, BgmSelection, MusicService, derive_need
from .curator import MusicCurator

__all__ = [
    "TrackCard",
    "MusicLibraryStore",
    "BgmNeed",
    "BgmSelection",
    "MusicService",
    "derive_need",
    "MusicCurator",
]
