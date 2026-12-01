# -*- coding: utf-8 -*-
"""
候选池管理 curator.py：队友收歌 → 登记候选 → 试听审核转正（候选 → 正式）。

文件通道（v3 定稿：歌曲直接进仓库）：
- 队友把 mp3 放 backend/music_library/candidates/，文件名规范「基调-时机-歌名.mp3」；
- 登记接口把候选文件 + 档案卡绑成 status=candidate；
- 审核接口 approve() 把文件搬到 approved/、状态流转为 approved，可选打默认曲标记；
- 正式曲经 main.py 的 /music 静态通道供前端取文件。

将来接免费曲库接口时，只是"往候选池灌歌"多一条脚本通道（curator.register 支持
来源标记），入库规则、审核流转、档案卡字段一字不改。
"""
from __future__ import annotations

import logging
import os
import shutil

from .storage import MusicLibraryStore, TrackCard

logger = logging.getLogger("music_assets.curator")

AUDIO_EXTS = (".mp3", ".m4a", ".ogg", ".wav", ".flac")


class MusicCurator:
    """候选池管理员。所有方法都可能抛 ValueError/KeyError，由 API 层转 4xx。"""

    def __init__(self, store: MusicLibraryStore, candidates_dir: str, approved_dir: str):
        self.store = store
        self.candidates_dir = candidates_dir
        self.approved_dir = approved_dir

    # ---------- 候选池 ----------
    def list_candidate_files(self) -> list[str]:
        """candidates/ 目录里还没登记过档案卡的音频文件（等待登记）。"""
        if not os.path.isdir(self.candidates_dir):
            return []
        registered = {c.filename for c in self.store.list()}
        out = []
        for name in sorted(os.listdir(self.candidates_dir)):
            if name.lower().endswith(AUDIO_EXTS) and name not in registered:
                out.append(name)
        return out

    def register(
        self,
        filename: str,
        title: str,
        artist: str = "",
        mood: str = "",
        timing: str = "",
        rhythm: str = "中",
        source_site: str = "",
        source_url: str = "",
        license: str = "",
        note: str = "",
    ) -> TrackCard:
        """把候选文件登记成档案卡（status=candidate）。文件留在 candidates/ 目录。"""
        if not filename or os.path.basename(filename) != filename:
            raise ValueError("INVALID_FILENAME")
        src = os.path.join(self.candidates_dir, filename)
        if not os.path.isfile(src):
            raise FileNotFoundError(f"CANDIDATE_FILE_NOT_FOUND: {filename}")
        card = TrackCard(
            track_id=self.store.next_track_id(),
            title=title.strip(),
            artist=artist.strip(),
            mood=mood.strip(),
            timing=timing.strip(),
            rhythm=rhythm if rhythm in ("慢", "中", "快") else "中",
            source_site=source_site.strip(),
            source_url=source_url.strip(),
            license=license.strip(),
            filename=filename,
            status="candidate",
            note=note.strip(),
        )
        return self.store.add(card)

    # ---------- 审核流转 ----------
    def approve(self, track_id: str, is_default: bool | None = None,
                fade_seconds: float | None = None, volume: int | None = None) -> TrackCard:
        """试听通过：文件搬进 approved/，状态转正，播放细节可顺手补。"""
        card = self.store.get(track_id)
        if card is None:
            raise KeyError(f"TRACK_NOT_FOUND: {track_id}")
        if card.status == "disabled":
            raise ValueError("TRACK_DISABLED")

        if card.status == "candidate":
            self._move_to_approved(card)

        changes: dict = {"status": "approved"}
        if is_default is not None:
            changes["is_default"] = bool(is_default)
        if fade_seconds is not None:
            changes["fade_seconds"] = float(fade_seconds)
        if volume is not None:
            changes["volume"] = int(volume)
        card = self.store.update(track_id, changes)

        # 默认曲互斥：同基调只保留一首默认曲
        if card.is_default:
            for other in self.store.approved_tracks():
                if other.track_id != card.track_id and other.mood == card.mood and other.is_default:
                    self.store.update(other.track_id, {"is_default": False})
        self.store.save()
        return card

    def disable(self, track_id: str) -> TrackCard:
        """停用：正式曲下架（文件留在原地，只是不再参与选曲）。"""
        card = self.store.update(track_id, {"status": "disabled", "is_default": False})
        self.store.save()
        return card

    def _move_to_approved(self, card: TrackCard) -> None:
        src = os.path.join(self.candidates_dir, card.filename)
        if not os.path.isfile(src):
            raise FileNotFoundError(f"CANDIDATE_FILE_NOT_FOUND: {card.filename}")
        os.makedirs(self.approved_dir, exist_ok=True)
        dest = os.path.join(self.approved_dir, card.filename)
        if os.path.abspath(src) != os.path.abspath(dest):
            shutil.move(src, dest)
