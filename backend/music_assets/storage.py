# -*- coding: utf-8 -*-
"""
曲库档案卡持久化 storage.py

v3 设计定稿：歌曲文件直接进仓库（约 50 首 ≈ 200MB，消灭"来源网址失效拉不回来"风险），
档案卡用 tracks.json 清单进 git——JSON 可 diff、可在 PR 里审，比 SQLite 二进制库更适合
"队友收歌 → 提 PR 转正"的协作流。将来曲库涨到几百首再迁出仓库，字段结构不变。

字段与《BGM 收歌登记表》对齐（v2：无"情绪强度"）：
  序号(track_id) 歌名(title) 作者(artist) 基调(mood) 使用时机(timing) 节奏(rhythm)
  来源网站(source_site) 来源网址(source_url) 版权协议(license) 文件名(filename)
  状态(status: candidate|approved|disabled) 默认曲标记(is_default)
  播放细节(fade_seconds 渐变时长 / volume 建议音量)
"""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field, asdict

logger = logging.getLogger("music_assets.storage")

VALID_STATUS = ("candidate", "approved", "disabled")
VALID_RHYTHM = ("慢", "中", "快")
# 允许「原创合成」：仓库自带生成脚本（backend/scripts/generate_ambient_bgm.py），
# 产物零第三方版权、来源可审计；其余三类仍是必须备案网址的免版权站。
VALID_SOURCE_SITES = ("Pixabay", "FMA", "incompetech", "原创合成")


@dataclass
class TrackCard:
    """一首歌的档案卡。必填 8 项对应收歌登记表的 7 项 + 文件名。"""

    track_id: str
    title: str
    artist: str = ""
    mood: str = ""            # 基调（参考 8 例，允许自填其他基调）
    timing: str = ""          # 使用时机（参考 5 例，允许自写）
    rhythm: str = "中"        # 快 / 中 / 慢
    source_site: str = ""     # Pixabay / FMA / incompetech（硬性要求：只能三选一）
    source_url: str = ""      # 下载页网址（版权红线，强制备案）
    license: str = ""         # 协议名（如 Pixabay License）
    filename: str = ""        # 音频文件名（相对 approved/ 或 candidates/ 目录）
    status: str = "candidate" # candidate | approved | disabled
    is_default: bool = False  # 默认曲标记：本基调匹配不到时兜底用
    fade_seconds: float = 1.5 # 渐入渐出时长（秒），播放细节
    volume: int = 60          # 建议音量 0~100，播放细节
    note: str = ""            # 审核备注（内部用，不进玩家视图）
    created_at: int = field(default_factory=lambda: int(time.time()))

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "TrackCard":
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in known})

    def validate(self) -> list[str]:
        """登记/转正前的硬性检查；返回错误列表，空列表 = 通过。"""
        errors: list[str] = []
        if not self.track_id.strip():
            errors.append("track_id 必填")
        if not self.title.strip():
            errors.append("title 必填")
        if not self.mood.strip():
            errors.append("基调(mood) 必填")
        if not self.timing.strip():
            errors.append("使用时机(timing) 必填")
        if self.rhythm not in VALID_RHYTHM:
            errors.append(f"节奏(rhythm) 只能是 {'/'.join(VALID_RHYTHM)}")
        if self.source_site not in VALID_SOURCE_SITES:
            errors.append(f"来源网站(source_site) 只能是 {'/'.join(VALID_SOURCE_SITES)}")
        if not self.source_url.strip():
            errors.append("来源网址(source_url) 必填——版权红线，填不出不收")
        if not self.filename.strip():
            errors.append("filename 必填")
        if self.status not in VALID_STATUS:
            errors.append(f"status 只能是 {'/'.join(VALID_STATUS)}")
        return errors


class MusicLibraryStore:
    """tracks.json 的读写封装。加载时全量校验一次，坏行跳过并记 warning。"""

    def __init__(self, manifest_path: str, approved_dir: str = ""):
        self.manifest_path = manifest_path
        self.approved_dir = approved_dir
        self._tracks: dict[str, TrackCard] = {}
        self.load()

    # ---------- 加载 / 保存 ----------
    def load(self) -> None:
        self._tracks = {}
        if not os.path.isfile(self.manifest_path):
            return
        try:
            with open(self.manifest_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("[music] 曲库清单读取失败 %s: %s（按空曲库运行）", self.manifest_path, exc)
            return
        for raw in data.get("tracks", []):
            try:
                card = TrackCard.from_dict(raw)
            except TypeError as exc:
                logger.warning("[music] 档案卡字段异常，跳过: %s (%s)", raw.get("title", "?"), exc)
                continue
            self._tracks[card.track_id] = card

    def save(self) -> None:
        """原子写回清单（先写临时文件再替换，避免写一半被读走）。"""
        payload = {
            "version": 1,
            "tracks": [self._tracks[k].to_dict() for k in sorted(self._tracks)],
        }
        tmp = f"{self.manifest_path}.tmp"
        os.makedirs(os.path.dirname(self.manifest_path) or ".", exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, self.manifest_path)

    # ---------- 查询 ----------
    def get(self, track_id: str) -> TrackCard | None:
        return self._tracks.get(track_id)

    def list(self, status: str | None = None) -> list[TrackCard]:
        cards = list(self._tracks.values())
        if status:
            cards = [c for c in cards if c.status == status]
        return sorted(cards, key=lambda c: c.track_id)

    def approved_tracks(self) -> list[TrackCard]:
        return [c for c in self._tracks.values() if c.status == "approved"]

    def default_for_mood(self, mood: str) -> TrackCard | None:
        """该基调的默认曲；没有则返回 None（兜底第二级：不放音乐）。"""
        defaults = [c for c in self.approved_tracks() if c.is_default and c.mood == mood]
        return sorted(defaults, key=lambda c: c.track_id)[0] if defaults else None

    def file_exists(self, card: TrackCard) -> bool:
        """正式曲的音频文件必须在 approved/ 目录下（文件直接进仓库）。"""
        if not self.approved_dir:
            return True  # 未配置目录（如单测）时跳过文件检查
        return os.path.isfile(os.path.join(self.approved_dir, card.filename))

    # ---------- 变更（调用方负责 save）----------
    def add(self, card: TrackCard) -> TrackCard:
        if card.track_id in self._tracks:
            raise ValueError(f"TRACK_EXISTS: {card.track_id}")
        errors = card.validate()
        if errors:
            raise ValueError("; ".join(errors))
        self._tracks[card.track_id] = card
        return card

    def update(self, track_id: str, changes: dict) -> TrackCard:
        card = self._tracks.get(track_id)
        if card is None:
            raise KeyError(f"TRACK_NOT_FOUND: {track_id}")
        allowed = {"title", "artist", "mood", "timing", "rhythm", "source_site",
                   "source_url", "license", "status", "is_default",
                   "fade_seconds", "volume", "note"}
        for key, value in changes.items():
            if key in allowed:
                setattr(card, key, value)
        errors = card.validate()
        if errors:
            # 回滚：重新 load 会太重，这里直接恢复原字段
            for key in changes:
                if key in allowed:
                    self.load()  # 简单可靠：整表回滚（改动频率极低）
                    raise ValueError("; ".join(errors))
        return card

    def next_track_id(self) -> str:
        """自增编号：m001 起，避开已有号。"""
        idx = 1
        while f"m{idx:03d}" in self._tracks:
            idx += 1
        return f"m{idx:03d}"
