# -*- coding: utf-8 -*-
"""
曲库管理员 service.py：按幕的"基调 × 时机 × 节奏"打分选曲 + 三级兜底。

选曲是纯规则打分（零额外大模型调用）：
- 幕的"音乐需求"由节点元数据确定性推导（开局/发展/转折/高潮/结局 + 选项张力 + 正文关键词），
  这些元数据本身就是上游 AI 的产出——等价于"AI 表达需求 + 规则匹配"，但不给生成链路
  增加任何 prompt 改动与解析风险；
- 将来若续写链路顺手多吐一个 bgm_hint 字段，service.select 直接吃它覆盖推导值，匹配层不变。

三级兜底（写死，任何音乐故障不影响故事生成）：
  ① 匹配不到 → 该基调默认曲；② 该基调无默认曲 → 不放音乐；③ 曲库整体异常 → 静默不放。
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from .storage import MusicLibraryStore, TrackCard

logger = logging.getLogger("music_assets.service")

RHYTHM_ORDER = {"慢": 0, "中": 1, "快": 2}


@dataclass
class BgmNeed:
    """一幕的音乐需求：基调 / 使用时机 / 节奏（与收歌登记表字段一一对应）。"""

    mood: str
    timing: str
    rhythm: str  # 慢 / 中 / 快


@dataclass
class BgmSelection:
    """选中后随剧情下发给前端的一小包数据（前端只需要 url + 播放细节）。"""

    track_id: str
    title: str
    artist: str
    url: str            # /music/<filename>
    mood: str
    timing: str
    rhythm: str
    fade_seconds: float
    volume: int
    is_default: bool    # True = 走了默认曲兜底


# 正文关键词 → 基调（发展段没有明确 stage 归属时用内容感知兜底）。
# 13 个基调按题材全覆盖（职场/家庭/都市/青春/婚恋/恋爱/修仙/恐怖悬疑），
# 顺序即优先级：恐怖系等强特征词放最前，避免"终于""笑"这类宽泛词抢先命中。
_MOOD_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("恐怖惊悚", ("恐怖", "惊悚", "鬼", "灵异", "恶灵", "怪物", "尖叫", "凶手", "杀人", "尸体")),
    ("诡异不安", ("诡异", "阴森", "毛骨悚然", "寒意", "怪谈", "密室", "诅咒", "低语", "不对劲", "消失")),
    ("神秘空灵", ("修仙", "修炼", "灵气", "法术", "宗门", "仙", "秘境", "神秘", "古老", "预言")),
    ("失落低谷", ("失去", "离别", "告别", "哭", "泪水", "失败", "拒绝", "病", "葬", "遗憾")),
    ("心动浪漫", ("心动", "心跳", "告白", "暗恋", "喜欢", "恋爱", "约会", "脸红", "亲吻", "牵手")),
    ("温情治愈", ("温暖", "拥抱", "团聚", "回家", "母亲", "父亲", "笑", "陪伴", "回忆")),
    ("高光成就", ("成功", "录取", "获奖", "通过", "逆袭", "达成", "终于")),
    ("轻快明朗", ("开心", "快乐", "兴奋", "热闹", "庆祝", "生日", "玩笑")),
]

# 关键词命中各基调时的时机/节奏搭配（与收歌登记表的标准时机对齐）
_KEYWORD_TIMING: dict[str, tuple[str, str]] = {
    "恐怖惊悚": ("冲突紧张段", "慢"),
    "诡异不安": ("剧情推进", "慢"),
    "神秘空灵": ("剧情推进", "慢"),
    "失落低谷": ("收尾余韵", "慢"),
    "心动浪漫": ("剧情推进", "中"),
    "温情治愈": ("剧情推进", "中"),
    "高光成就": ("剧情推进", "中"),
    "轻快明朗": ("剧情推进", "中"),
}


def derive_need(
    stage_kind: str = "development",
    tension: str = "steady",
    is_ending: bool = False,
    narrative_excerpt: str = "",
) -> BgmNeed:
    """从节点元数据确定性推导音乐需求。

    stage_kind: intro / development / turn / climax / ending（起承转合）
    tension:    bold / steady / twist（选项张力，上游 AI 标注）
    """
    if is_ending or stage_kind == "ending":
        return BgmNeed(mood="结局余韵", timing="收尾余韵", rhythm="慢")
    if stage_kind == "intro":
        return BgmNeed(mood="平凡日常", timing="开场铺垫", rhythm="慢")
    if stage_kind == "climax":
        mood = "紧张追逐" if tension == "bold" else "高光成就"
        if tension == "bold":
            horror_kws = _MOOD_KEYWORDS[0][1]
            if any(re.search(re.escape(k), narrative_excerpt or "") for k in horror_kws):
                mood = "恐怖惊悚"
        rhythm = "快" if tension in ("bold", "twist") else "中"
        return BgmNeed(mood=mood, timing="高潮时刻", rhythm=rhythm)
    if stage_kind == "turn":
        rhythm = "快" if tension == "bold" else "中"
        return BgmNeed(mood="转折悬念", timing="冲突紧张段", rhythm=rhythm)

    # development：先看张力，再扫正文关键词（按 _MOOD_KEYWORDS 优先级），最后默认奋斗推进
    if tension == "twist":
        return BgmNeed(mood="转折悬念", timing="剧情推进", rhythm="中")
    text = narrative_excerpt or ""
    for mood, keywords in _MOOD_KEYWORDS:
        if any(re.search(re.escape(k), text) for k in keywords):
            timing, rhythm = _KEYWORD_TIMING[mood]
            return BgmNeed(mood=mood, timing=timing, rhythm=rhythm)
    return BgmNeed(mood="奋斗拼搏", timing="剧情推进", rhythm="中")


class MusicService:
    """曲库管理员。所有公开方法都不抛异常——音乐故障静默降级。"""

    def __init__(self, store: MusicLibraryStore):
        self.store = store

    # ---------- 对外主入口 ----------
    def select_for_node(
        self,
        stage_kind: str = "development",
        tension: str = "steady",
        is_ending: bool = False,
        narrative_excerpt: str = "",
        bgm_hint: dict | None = None,
    ) -> BgmSelection | None:
        """为一幕选曲；库里没有合适的就返回 None（前端保持上一首或静默）。"""
        try:
            if bgm_hint and str(bgm_hint.get("mood", "")).strip():
                need = BgmNeed(
                    mood=str(bgm_hint["mood"]).strip(),
                    timing=str(bgm_hint.get("timing", "")).strip() or "剧情推进",
                    rhythm=str(bgm_hint.get("rhythm", "")).strip() or "中",
                )
                if need.rhythm not in RHYTHM_ORDER:
                    need.rhythm = "中"
            else:
                need = derive_need(stage_kind, tension, is_ending, narrative_excerpt)
            return self.select(need)
        except Exception as exc:  # noqa: BLE001 - 兜底第三级：曲库整体异常 → 静默不放
            logger.warning("[music] 选曲失败（静默不放）: %s: %s", type(exc).__name__, exc)
            return None

    def select(self, need: BgmNeed) -> BgmSelection | None:
        tracks = self.store.approved_tracks()
        if not tracks:
            return None

        # 打分：基调命中(7) 绝对压倒其他维度之和(≤6)，再按时机命中(3) > 节奏接近(0~2)；
        # 同分靠编号稳定序。默认曲不参与打分——它们是兜底通道的专用曲，
        # 不允许靠默认标记+1 压过标签完全一致的真曲（实测发现的抢位问题）。
        best: tuple[int, TrackCard] | None = None
        for card in tracks:
            if card.is_default:
                continue
            if not self.store.file_exists(card):
                continue  # 清单里有但文件不在（如部署漏拉）：当不存在
            score = 0
            if card.mood == need.mood:
                score += 7
            if card.timing == need.timing:
                score += 3
            d = abs(RHYTHM_ORDER.get(card.rhythm, 1) - RHYTHM_ORDER.get(need.rhythm, 1))
            score += (2, 1, 0)[min(d, 2)]
            if best is None or score > best[0] or (score == best[0] and card.track_id < best[1].track_id):
                best = (score, card)

        if best is not None and best[1].mood == need.mood:
            return self._selection(best[1], is_default=False)

        # 兜底①：精确匹配不到本基调的曲 → 该基调默认曲
        default = self.store.default_for_mood(need.mood)
        if default is not None and self.store.file_exists(default):
            return self._selection(default, is_default=True)
        # 兜底①·全局保底：该基调还没默认曲（灌库初期常态）→ 放任意基调的默认曲，
        # 保证"有曲库就有音乐"（用户拍板：设基础音乐，没找到时放）
        any_default = sorted(
            (c for c in self.store.approved_tracks() if c.is_default and self.store.file_exists(c)),
            key=lambda c: c.track_id,
        )
        if any_default:
            return self._selection(any_default[0], is_default=True)
        # 兜底②：连全局默认曲都没有 → 不放音乐
        return None

    # ---------- 视图 ----------
    def _selection(self, card: TrackCard, is_default: bool) -> BgmSelection:
        return BgmSelection(
            track_id=card.track_id,
            title=card.title,
            artist=card.artist,
            url=f"/music/{card.filename}",
            mood=card.mood,
            timing=card.timing,
            rhythm=card.rhythm,
            fade_seconds=float(card.fade_seconds),
            volume=int(card.volume),
            is_default=is_default,
        )

    def track_view(self, card: TrackCard) -> dict:
        """管理接口/前端列表用的档案卡视图。"""
        view = card.to_dict()
        view["url"] = f"/music/{card.filename}" if card.status == "approved" else ""
        return view
