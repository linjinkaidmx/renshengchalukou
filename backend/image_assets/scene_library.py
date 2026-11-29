# -*- coding: utf-8 -*-
"""
背景场景库：题材默认背景库（bg-fallback）作为背景「优先素材池」。

2026-11-29 用户决策：背景图与立绘同策略——库优先，AI 生图降级为兜底。
库里命中直接秒回（零 API 调用、零成本、零等待）；匹配不到再走文生图。

库的单一来源：frontend/public/bg-fallback/（8 题材主背景 + 50 张分情景图，
1536×948 横版静态图）。manifest.json 自带中文场景标签与画风族标注，
与立绘库共用同一套 art_family 枚举。

图片由前端静态托管（线上与 API 同源，/bg-fallback/... 可直接访问），
后端只读 manifest 做匹配、返回同源 URL，不复制任何图片文件。
manifest 查找顺序：环境变量 BG_FALLBACK_MANIFEST →
repo 内 frontend/public/bg-fallback/manifest.json（单一来源）→
backend/bg_library/manifest.json（随仓库分发的兜底副本，防服务器目录布局差异）。

匹配策略：
  - 画风族硬门槛：异族场景图一律不进候选（与立绘库 ART_FAMILY_STRICT 同思路）；
  - 中文标签 2-gram 命中：label 拆成二字词组，与「锚点 + 场景描述」文本求交集。
    例：label「黄昏办公室」→ {黄昏, 昏办, 办公, 公室}，场景文本含「办公室」即命中；
  - 整标签子串命中强加分（label 完整出现在场景文本里）；
  - 题材一致加分：同题材场景图优先（「医院走廊」realistic vs「深夜病房」angst）；
  - 阈值：至少命中 1 个二字词组才算命中，否则返回 None 走 AI 生图兜底。
"""
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

# manifest 兜底副本：与 frontend/public/bg-fallback/manifest.json 内容同步，
# 防止服务器上 backend 运行目录旁边没有 frontend 目录时库整体失效。
_BACKEND_MANIFEST = Path(__file__).resolve().parent.parent / "bg_library" / "manifest.json"


@dataclass
class SceneEntry:
    slug: str          # 场景英文 id，如 "office-dusk"
    genre: str         # 所属题材，如 "realistic"
    label: str         # 中文场景标签，如 "黄昏办公室"
    url: str           # 同源 URL，如 /bg-fallback/scenes/realistic/office-dusk.webp
    art_family: str    # 画风族：photo-cinematic / ink-wash


def default_manifest_path() -> str | None:
    """按优先级定位 bg-fallback manifest；都找不到返回 None（库整体停用走纯 AI）。"""
    env = os.getenv("BG_FALLBACK_MANIFEST", "").strip()
    candidates: list[str] = []
    if env:
        candidates.append(env)
    backend_dir = Path(__file__).resolve().parent.parent
    # 单一来源优先：repo 内 frontend/public/bg-fallback/manifest.json
    candidates.append(str(backend_dir.parent / "frontend" / "public" / "bg-fallback" / "manifest.json"))
    # 兜底副本：随仓库分发的 backend/bg_library/manifest.json
    candidates.append(str(_BACKEND_MANIFEST))
    for c in candidates:
        if os.path.isfile(c):
            return c
    return None


def _bigrams(text: str) -> set[str]:
    """中文场景标签切成二字词组集合；长度不足 2 返回空集。"""
    text = re.sub(r"\s+", "", text or "")
    if len(text) < 2:
        return set()
    return {text[i:i + 2] for i in range(len(text) - 1)}


class SceneLibrary:
    """解析 bg-fallback manifest，按「画风族 + 场景语义 + 题材」匹配库图。

    匹配不到返回 None，调用方走文生图 API 兜底。
    """

    # 至少命中几个 label 二字词组才视为命中库图；0 个说明语义完全不沾边，
    # 宁可花一次免费生图也不用不相关背景。
    MIN_BIGRAM_HITS = 1
    # 整标签子串命中加分（label 完整出现在场景文本里是强信号）
    _W_LABEL_CONTAIN = 3
    # 题材一致加分
    _W_GENRE = 2

    def __init__(self, manifest_path: str, url_base: str = "/bg-fallback"):
        self.manifest_path = manifest_path
        self.url_base = url_base.rstrip("/")
        self.entries = self._parse(manifest_path)

    def _parse(self, manifest_path: str) -> list[SceneEntry]:
        entries: list[SceneEntry] = []
        try:
            with open(manifest_path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return entries
        genres = data.get("genres", {}) if isinstance(data, dict) else {}
        for genre, info in genres.items():
            if not isinstance(info, dict):
                continue
            art_family = str(info.get("art_family", "") or "")
            scenes = info.get("scenes", {})
            if not isinstance(scenes, dict):
                continue
            for slug, label in scenes.items():
                label = str(label or "").strip()
                if not label:
                    continue  # 没有中文标签就没法做语义匹配，跳过
                entries.append(SceneEntry(
                    slug=str(slug),
                    genre=str(genre),
                    label=label,
                    url=f"{self.url_base}/scenes/{genre}/{slug}.webp",
                    art_family=art_family,
                ))
        return entries

    def match(self, scene_text: str, *, genre: str = "", art_family: str = "",
              exclude: set[str] | None = None) -> SceneEntry | None:
        """匹配最合适的库图；语义完全不沾边时返回 None（调用方走 AI 生图兜底）。

        硬约束：art_family 精确一致（空请求放行全部）；exclude 中的 URL 不参与
        （同一批多场景去重，避免连续几页同图）。
        """
        pool = [
            e for e in self.entries
            if (not art_family or e.art_family == art_family)
            and (not exclude or e.url not in exclude)
        ]
        if not pool:
            return None
        text_bigrams = _bigrams(scene_text)
        best: SceneEntry | None = None
        best_score = 0
        for e in pool:
            hits = _bigrams(e.label) & text_bigrams
            if len(hits) < self.MIN_BIGRAM_HITS:
                continue
            score = len(hits)
            if e.label in (scene_text or ""):
                score += self._W_LABEL_CONTAIN
            if genre and e.genre == genre:
                score += self._W_GENRE
            if score > best_score:
                best, best_score = e, score
        return best

    def __len__(self) -> int:
        return len(self.entries)
