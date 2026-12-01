# -*- coding: utf-8 -*-
"""
静态背景图库：优先复用高质量离线 WebP 背景（零实时调用延迟、画风稳定），
未命中精准地点或时段明显冲突时返回 None，由调用方无缝回退到文生图模型。

支持目录形式：
  1. 仓库自带 `frontend/public/bg-fallback/`（读取 manifest.json + `<genre>.webp`
     + `scenes/<genre>/<scene>.webp`，通过 `url_prefix="/bg-fallback"` 直接提供静态 URL）
  2. 自定义目录（`SCENE_LIBRARY_DIR` / `backend/scene_library`），支持 manifest.json、
     可选 tags.json，以及自动发现 `scenes/<genre>/*.webp|*.png` 新文件，由上层按需复制到
     `/assets/` 目录访问。
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import os
import re

from .style_family import family_for

_IMAGE_EXTS = (".webp", ".png", ".jpg", ".jpeg")

# 每个分情景 stem / 常见关键词对应的地点同义词集合（宁精勿泛，避免硬凑误配）
_BUILTIN_SYNONYMS: dict[str, set[str]] = {
    # realistic
    "office-dusk": {"办公室", "写字楼", "工位", "办公区", "格子间", "公司", "办公桌", "加班"},
    "street-rain": {"街道", "街头", "马路", "大街", "行人道", "路边", "街角", "商业街", "便利店", "超市", "小卖部", "店门口", "便利店门口"},
    "apartment-night": {"厨房", "出租屋", "公寓", "宿舍", "家里", "家中", "卧室", "客厅", "屋里", "住宅", "玄关", "租屋", "租房", "小屋", "单间", "家门"},
    "classroom-afternoon": {"教室", "课桌", "讲台", "黑板", "自习室", "学校", "教学楼", "班级"},
    "hospital-corridor": {"医院", "走廊", "住院部", "急诊", "门诊", "诊室", "医院走廊", "药房", "挂号处", "候诊区", "门诊楼"},
    "subway-night": {"地铁", "地铁站", "站台", "车厢", "轻轨"},
    "market-morning": {"菜市场", "市场", "集市", "早市", "街市", "摊位", "便利店", "超市", "商店", "小店"},
    # romance
    "cafe-warm": {"咖啡馆", "咖啡厅", "咖啡店", "卡座", "吧台", "奶茶店", "甜品店", "饮品店"},
    "park-sakura": {"公园", "长椅", "樱花", "林荫道", "花园"},
    "street-umbrella": {"街头", "街道", "雨街", "步行街", "街口"},
    "restaurant-candle": {"餐厅", "餐馆", "西餐厅", "饭店", "包厢", "餐桌"},
    "seaside-boardwalk": {"海边", "海滨", "栈道", "沙滩", "海岸", "海滩", "码头"},
    "bookstore-cozy": {"书店", "书吧", "图书馆", "阅览室", "书架"},
    # healing
    "countryside-morning": {"乡间", "乡村", "田野", "村口", "农舍", "小村", "村庄"},
    "forest-sunbeam": {"森林", "树林", "林间", "密林", "山林"},
    "lakeside-cabin": {"湖边", "木屋", "湖畔", "小木屋", "湖面"},
    "teahouse-window": {"茶室", "茶馆", "茶楼", "茶寮", "窗边"},
    "wheatfield-sunset": {"麦田", "田野", "稻田", "郊外", "山坡"},
    "winter-snow": {"雪地", "雪景", "冬日", "雪天", "雪夜", "雪街"},
    # angst
    "hospital-night": {"病房", "医院", "病床", "急诊室", "重症室", "住院部"},
    "station-farewell": {"车站", "站台", "火车站", "高铁站", "月台", "候车厅", "公交站", "机场", "航站楼", "大巴", "候机厅", "客运站", "长途站"},
    "bedroom-messy": {"卧室", "房间", "出租屋", "公寓", "宿舍", "床边", "家里", "租屋", "租房", "单间"},
    "overpass-rain": {"天桥", "过街天桥", "高架桥", "桥上", "街道"},
    "empty-room": {"空房间", "空屋", "空房", "客厅", "老房子", "出租屋"},
    "night-window": {"窗前", "窗台", "阳台", "卧室", "房间"},
    # uplift
    "rooftop-night": {"天台", "楼顶", "顶楼", "露台"},
    "boardroom-view": {"会议室", "大会议室", "落地窗", "总裁办", "董事会"},
    "boxing-gym": {"拳馆", "健身房", "拳击馆", "训练馆", "体育馆"},
    "highway-night": {"公路", "高速路", "国道", "环路", "高架", "高速", "服务区", "高速服务区", "大巴车", "车内", "车窗"},
    "campus-night": {"校园", "操场", "大学", "教学楼", "林荫道", "校门口", "宿舍楼", "校道"},
    "office-lit": {"写字楼", "办公室", "公司", "办公楼", "大楼"},
    # suspense
    "alley-fog": {"小巷", "巷口", "胡同", "弄堂", "暗巷", "巷子"},
    "archive-room": {"档案室", "资料室", "机要室", "卷宗室", "文件库", "仓库"},
    "rainy-crossing": {"路口", "十字路口", "街口", "红绿灯", "斑马线"},
    "old-study": {"书房", "老宅", "老屋", "书斋", "古宅"},
    "basement-stairs": {"地下室", "楼梯间", "楼梯", "楼道", "地库"},
    "fog-forest": {"森林", "树林", "荒林", "迷林", "山林"},
    # horror
    "hospital-abandoned": {"废弃医院", "废墟", "旧医院", "荒废医院", "鬼屋"},
    "bathroom-mirror": {"洗手间", "卫生间", "厕所", "浴室", "盥洗室"},
    "attic-clutter": {"阁楼", "杂物间", "储藏室", "顶楼"},
    "graveyard-night": {"坟地", "墓地", "坟场", "墓园", "荒野", "乱葬岗"},
    "broken-mirror": {"穿衣镜", "镜前", "试衣间", "化妆间", "镜子"},
    "cellar-drip": {"水窖", "地窖", "地下室", "地牢", "密室"},
    # fantasy
    "immortal-market": {"仙城", "坊市", "集市", "古街", "街市", "城镇"},
    "bamboo-sword": {"竹林", "剑冢", "练剑坪", "演武场", "山门", "后山"},
    "cloud-palace": {"仙宫", "大殿", "宗门", "宫殿", "议事殿", "金殿"},
    "starlit-peak": {"观星台", "山巅", "峰顶", "山峰", "绝壁", "高台"},
    "spirit-forest": {"灵境", "密林", "灵林", "古林", "山谷", "幽谷"},
    "sea-of-clouds": {"仙山", "云海", "悬崖", "山崖", "山道", "峰峦"},
    "desert-road": {"大漠", "古道", "荒漠", "沙漠", "戈壁", "关隘"},
}

# 用于提取中文标签中的核心地点后缀或关键词
_ALL_PLACE_TOKENS: tuple[str, ...] = tuple(
    sorted(
        {kw for kws in _BUILTIN_SYNONYMS.values() for kw in kws},
        key=len,
        reverse=True,
    )
)

_DAY_TIME_RE = re.compile(r"(清晨|早晨|早上|上午|中午|晌午|午后|午休|白天|日光|晨光|morning|afternoon|noon|day)")
_DUSK_TIME_RE = re.compile(r"(傍晚|黄昏|日落|夕阳|暮色|落日|dusk|sunset|evening)")
_NIGHT_TIME_RE = re.compile(r"(深夜|夜里|夜晚|夜间|午夜|凌晨|半夜|月夜|夜色|黑夜|night|midnight)")

_RAIN_RE = re.compile(r"(雨|暴雨|细雨|大雨|小雨|阵雨|rain)")
_SNOW_RE = re.compile(r"(雪|大雪|落雪|风雪|冬雪|snow)")
_FOG_RE = re.compile(r"(雾|浓雾|大雾|迷雾|薄雾|fog|mist)")
_SUNNY_RE = re.compile(r"(晴|晴天|晴朗|阳光|烈日|sunny|sunbeam)")

_BOILERPLATE_STRIP_RE = re.compile(
    r"(16:9宽画幅满屏环境插画|无边框无白边|远中景环境空镜|画面无人物|空无一人|无人影|无文字水印|画面中只有场景与环境)"
)


def _extract_time_tags(*texts: str) -> set[str]:
    joined = " ".join(t for t in texts if t).lower()
    tags: set[str] = set()
    if _DAY_TIME_RE.search(joined):
        tags.add("day")
    if _DUSK_TIME_RE.search(joined):
        tags.add("dusk")
    if _NIGHT_TIME_RE.search(joined):
        tags.add("night")
    return tags


def _extract_weather_tags(*texts: str) -> set[str]:
    joined = " ".join(t for t in texts if t).lower()
    tags: set[str] = set()
    if _RAIN_RE.search(joined):
        tags.add("rain")
    if _SNOW_RE.search(joined):
        tags.add("snow")
    if _FOG_RE.search(joined):
        tags.add("fog")
    if _SUNNY_RE.search(joined):
        tags.add("sunny")
    return tags


@dataclass
class SceneEntry:
    scene_key: str
    filename: str
    path: str
    url_path: str
    genre: str
    art_family: str
    label: str
    is_main: bool = False
    place_keywords: set[str] = field(default_factory=set)
    time_tags: set[str] = field(default_factory=set)
    weather_tags: set[str] = field(default_factory=set)

    @property
    def url(self) -> str:
        """兼容远端 #121 `entry.url` 接口。"""
        return self.url_path


def default_manifest_path() -> str | None:
    """定位仓库内置静态场景库 manifest（优先 frontend/public/bg-fallback，次选 frontend/dist/bg-fallback 与 backend/bg_library）。"""
    here = os.path.dirname(os.path.abspath(__file__))
    backend_dir = os.path.dirname(here)
    repo_root = os.path.dirname(backend_dir)
    for cand in (
        os.path.join(repo_root, "frontend", "public", "bg-fallback", "manifest.json"),
        os.path.join(repo_root, "frontend", "dist", "bg-fallback", "manifest.json"),
        os.path.join(backend_dir, "bg_library", "manifest.json"),
    ):
        if os.path.isfile(cand):
            return cand
    return None


class SceneLibrary:
    """加载静态场景背景库并按「画风族硬隔离 + 地点强命中 + 时段兼容」精确检索。"""

    _W_EXACT_PLACE = 10
    _W_SYNONYM_PLACE = 6
    _W_GENRE = 4
    _W_TIME_MATCH = 3
    _W_WEATHER_MATCH = 3
    _PENALTY_TIME_OPPOSITE = 12   # 昼 vs 夜 强冲突直接拦下，避免“深夜教室”配“午后教室”
    _PENALTY_TIME_MILD = 2        # 黄昏 vs 白天/夜晚 允许合理过渡
    _PENALTY_WEATHER_CONFLICT = 3
    _MIN_SCORE = 6

    def __init__(self, library_dir: str, *, url_prefix: str = "") -> None:
        raw_path = (library_dir or "").strip()
        if raw_path and os.path.isfile(raw_path) and os.path.basename(raw_path).lower().endswith(".json"):
            self.library_dir = os.path.dirname(raw_path)
            self._manifest_path = raw_path
        else:
            self.library_dir = raw_path
            self._manifest_path = os.path.join(self.library_dir, "manifest.json") if self.library_dir else ""
        base_name = os.path.basename(os.path.normpath(self.library_dir)) if self.library_dir else ""
        if not url_prefix and base_name in ("bg-fallback", "bg_library"):
            url_prefix = "/bg-fallback"
        # 当加载仅含清单的 backend/bg_library 时，同步探测 sibling frontend/public|dist/bg-fallback 核实静态文件
        self._asset_dir = self.library_dir
        if base_name == "bg_library" and not os.path.isdir(os.path.join(self.library_dir, "scenes")):
            repo_root = os.path.dirname(os.path.dirname(self.library_dir))
            for sub in ("public", "dist"):
                repo_bg = os.path.join(repo_root, "frontend", sub, "bg-fallback")
                if os.path.isdir(repo_bg):
                    self._asset_dir = repo_bg
                    break
        self.url_prefix = url_prefix.rstrip("/")
        self.entries: list[SceneEntry] = []
        self._by_key: dict[str, SceneEntry] = {}
        self._load()

    def _load(self) -> None:
        if not self.library_dir or not os.path.isdir(self.library_dir):
            return
        manifest_path = self._manifest_path or os.path.join(self.library_dir, "manifest.json")
        tags_path = os.path.join(self.library_dir, "tags.json")
        extra_tags = self._read_json_dict(tags_path).get("tags", {})
        if not isinstance(extra_tags, dict):
            extra_tags = {}

        manifest = self._read_json_dict(manifest_path)
        genres_cfg = manifest.get("genres", {}) if isinstance(manifest.get("genres"), dict) else {}
        seen_paths: set[str] = set()

        for genre, info in genres_cfg.items():
            if not isinstance(info, dict):
                continue
            default_family = str(info.get("art_family") or family_for(genre)).strip()
            main_file = str(info.get("main") or "").strip()
            if main_file:
                main_abs = os.path.join(self._asset_dir, main_file)
                if os.path.isfile(main_abs) or self.url_prefix == "/bg-fallback":
                    seen_paths.add(os.path.normpath(main_abs))
                    self._register(SceneEntry(
                        scene_key=main_file,
                        filename=os.path.basename(main_file),
                        path=main_abs,
                        url_path=f"{self.url_prefix}/{main_file}" if self.url_prefix else "",
                        genre=genre,
                        art_family=default_family,
                        label=str(info.get("label") or genre),
                        is_main=True,
                    ))

            scenes_map = info.get("scenes", {})
            if isinstance(scenes_map, dict):
                for stem, meta in scenes_map.items():
                    entry = self._build_scene_entry(
                        genre=genre,
                        stem=str(stem),
                        meta=meta,
                        default_family=default_family,
                        extra_tags=extra_tags,
                    )
                    if entry is not None:
                        seen_paths.add(os.path.normpath(entry.path))
                        self._register(entry)

        # 自动发现 `scenes/<genre>/*.webp|*.png` 中尚未写入 manifest.json 的新增库图
        scenes_root = os.path.join(self._asset_dir, "scenes")
        if os.path.isdir(scenes_root):
            for genre in sorted(os.listdir(scenes_root)):
                genre_dir = os.path.join(scenes_root, genre)
                if not os.path.isdir(genre_dir):
                    continue
                default_family = family_for(genre)
                if genre in genres_cfg and isinstance(genres_cfg[genre], dict):
                    default_family = str(genres_cfg[genre].get("art_family") or default_family).strip()
                for fname in sorted(os.listdir(genre_dir)):
                    if not fname.lower().endswith(_IMAGE_EXTS):
                        continue
                    abs_path = os.path.join(genre_dir, fname)
                    if os.path.normpath(abs_path) in seen_paths or not os.path.isfile(abs_path):
                        continue
                    stem = fname.rsplit(".", 1)[0]
                    entry = self._build_scene_entry(
                        genre=genre,
                        stem=stem,
                        meta=stem.replace("-", " ").replace("_", " "),
                        default_family=default_family,
                        extra_tags=extra_tags,
                        explicit_filename=fname,
                    )
                    if entry is not None:
                        seen_paths.add(os.path.normpath(entry.path))
                        self._register(entry)

    @staticmethod
    def _read_json_dict(path: str) -> dict:
        if not os.path.isfile(path):
            return {}
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _build_scene_entry(
        self,
        *,
        genre: str,
        stem: str,
        meta: object,
        default_family: str,
        extra_tags: dict,
        explicit_filename: str | None = None,
    ) -> SceneEntry | None:
        # 兼容纯字符串描述与扩展对象元数据
        custom_keywords: list[str] = []
        custom_times: list[str] = []
        custom_weathers: list[str] = []
        file_override = ""
        art_family = default_family

        if isinstance(meta, dict):
            label = str(meta.get("label") or meta.get("name") or stem).strip()
            file_override = str(meta.get("file") or "").strip()
            art_family = str(meta.get("art_family") or default_family).strip()
            if isinstance(meta.get("keywords"), list):
                custom_keywords = [str(k).strip() for k in meta["keywords"] if str(k).strip()]
            if isinstance(meta.get("time"), list):
                custom_times = [str(k).strip().lower() for k in meta["time"] if str(k).strip()]
            if isinstance(meta.get("weather"), list):
                custom_weathers = [str(k).strip().lower() for k in meta["weather"] if str(k).strip()]
        else:
            label = str(meta or stem).strip()

        rel_file = ""
        abs_path = ""
        candidates = [file_override] if file_override else ([explicit_filename] if explicit_filename else [f"{stem}{ext}" for ext in _IMAGE_EXTS])
        for cand in candidates:
            p = os.path.join(self._asset_dir, "scenes", genre, cand)
            if os.path.isfile(p):
                rel_file = cand
                abs_path = p
                break
        if not abs_path:
            return None

        scene_key = f"{genre}/{rel_file}"
        url_path = f"{self.url_prefix}/scenes/{genre}/{rel_file}" if self.url_prefix else ""

        tag_extra = extra_tags.get(scene_key) or extra_tags.get(stem) or {}
        if isinstance(tag_extra, dict):
            if tag_extra.get("art_family"):
                art_family = str(tag_extra["art_family"]).strip()
            if isinstance(tag_extra.get("keywords"), list):
                custom_keywords.extend(str(k).strip() for k in tag_extra["keywords"] if str(k).strip())
            if isinstance(tag_extra.get("time"), list):
                custom_times.extend(str(k).strip().lower() for k in tag_extra["time"] if str(k).strip())
            if isinstance(tag_extra.get("weather"), list):
                custom_weathers.extend(str(k).strip().lower() for k in tag_extra["weather"] if str(k).strip())

        place_keywords: set[str] = set(_BUILTIN_SYNONYMS.get(stem, set()))
        place_keywords.update(custom_keywords)
        if label:
            place_keywords.add(label)
            for tok in _ALL_PLACE_TOKENS:
                if tok in label:
                    place_keywords.add(tok)

        time_tags = set(custom_times) or _extract_time_tags(label, stem.replace("-", " "))
        weather_tags = set(custom_weathers) or _extract_weather_tags(label, stem.replace("-", " "))

        return SceneEntry(
            scene_key=scene_key,
            filename=rel_file,
            path=abs_path,
            url_path=url_path,
            genre=genre,
            art_family=art_family,
            label=label,
            is_main=False,
            place_keywords=place_keywords,
            time_tags=time_tags,
            weather_tags=weather_tags,
        )

    def _register(self, entry: SceneEntry) -> None:
        self.entries.append(entry)
        self._by_key[entry.scene_key] = entry

    def get_by_key(self, scene_key: str) -> SceneEntry | None:
        return self._by_key.get(scene_key)

    @staticmethod
    def _place_query_text(place: str, prompt: str) -> str:
        """抽取地点查询文本：place 非空时绝不使用 prompt，避免画风锚点词（如“仙山”）污染地点匹配。"""
        clean_place = (place or "").strip()
        if clean_place:
            return clean_place
        # 仅当无 place 时，先剥离画风模板套话再提取可能包含的地点词
        cleaned = _BOILERPLATE_STRIP_RE.sub("", prompt or "").strip()
        return cleaned

    def _effective_art_family(self, norm_family: str, norm_genre: str, allow_fallback: bool) -> str:
        """若库中不存在目标画风族的任意分场景（如 anime-cel），仅在纯本地降级模式下回退题材默认画风族。"""
        if not norm_family:
            return ""
        has_family_scenes = any((not e.is_main) and e.art_family == norm_family for e in self.entries)
        if has_family_scenes or not allow_fallback:
            return norm_family
        fallback = family_for(norm_genre) if norm_genre else "photo-cinematic"
        if any((not e.is_main) and e.art_family == fallback for e in self.entries):
            return fallback
        return "photo-cinematic"

    def _fallback_match(
        self,
        *,
        effective_family: str,
        norm_genre: str,
        query_place: str,
        query_times: set[str],
        query_weathers: set[str],
        excluded: set[str],
    ) -> SceneEntry | None:
        """纯本地模式下未命中精确地点词表时的柔和降级：优先未占用 + 同题材 + 时段兼容 + 确定性打散。"""
        family_pool = [
            e for e in self.entries
            if (not e.is_main) and (not effective_family or e.art_family == effective_family)
        ]
        if not family_pool:
            return None
        candidates = [e for e in family_pool if e.scene_key not in excluded] or family_pool

        scored: list[tuple[int, SceneEntry]] = []
        for entry in candidates:
            score = 0
            if norm_genre and entry.genre == norm_genre:
                score += 6
            if query_times and entry.time_tags:
                if query_times & entry.time_tags:
                    score += 3
                elif ("night" in query_times and "day" in entry.time_tags) or (
                    "day" in query_times and "night" in entry.time_tags
                ):
                    score -= 4
                else:
                    score -= 1
            if query_weathers and entry.weather_tags:
                if query_weathers & entry.weather_tags:
                    score += 2
                elif ("sunny" in query_weathers and bool(entry.weather_tags & {"rain", "snow", "fog"})) or (
                    "sunny" in entry.weather_tags and bool(query_weathers & {"rain", "snow", "fog"})
                ):
                    score -= 1
            scored.append((score, entry))

        top_score = max(s for s, _ in scored)
        top_entries = sorted(
            (e for s, e in scored if s >= top_score - 1),
            key=lambda e: e.scene_key,
        )
        seed = f"{norm_genre}|{query_place}".encode("utf-8")
        idx = int(hashlib.md5(seed).hexdigest(), 16) % len(top_entries)
        return top_entries[idx]

    def match(
        self,
        place: str = "",
        *,
        time_of_day: str = "",
        weather: str = "",
        prompt: str = "",
        genre: str = "",
        art_family: str = "",
        exclude: set[str] | None = None,
        allow_fallback: bool = False,
    ) -> SceneEntry | None:
        """按「画风族硬隔离 -> 地点语义强命中 -> 时段/天气校验」挑选静态场景图；allow_fallback 时支持纯本地降级。"""
        if not self.entries:
            return None
        query_place = self._place_query_text(place, prompt)
        if not query_place and not allow_fallback:
            return None

        excluded = exclude or set()
        query_times = _extract_time_tags(time_of_day, place)
        query_weathers = _extract_weather_tags(weather, place)
        norm_genre = (genre or "").strip().lower()
        norm_family = (art_family or "").strip()
        effective_family = self._effective_art_family(norm_family, norm_genre, allow_fallback)

        best_entry: SceneEntry | None = None
        best_score = -10**9

        if query_place:
            for entry in self.entries:
                if entry.is_main or entry.scene_key in excluded:
                    continue
                if effective_family and entry.art_family != effective_family:
                    continue

                # 1) 地点强匹配：精确 label 或关键词子串命中，彻底未沾边则直接淘汰
                place_score = 0
                if entry.label and (entry.label in query_place or (len(query_place) >= 2 and query_place in entry.label)):
                    place_score = self._W_EXACT_PLACE
                else:
                    hits = sum(1 for kw in entry.place_keywords if kw and kw in query_place)
                    if hits > 0:
                        place_score = min(12, self._W_SYNONYM_PLACE * hits)
                if place_score <= 0:
                    continue

                score = place_score

                # 2) 同题材加分（允许同画风族内跨题材借用精准地点，但同题材优先）
                if norm_genre and entry.genre == norm_genre:
                    score += self._W_GENRE

                # 3) 时段协同与强冲突扣分
                if query_times and entry.time_tags:
                    if query_times & entry.time_tags:
                        score += self._W_TIME_MATCH
                    elif ("night" in query_times and "day" in entry.time_tags) or (
                        "day" in query_times and "night" in entry.time_tags
                    ):
                        score -= self._PENALTY_TIME_OPPOSITE
                    else:
                        score -= self._PENALTY_TIME_MILD

                # 4) 天气协同与冲突扣分
                if query_weathers and entry.weather_tags:
                    if query_weathers & entry.weather_tags:
                        score += self._W_WEATHER_MATCH
                    elif ("sunny" in query_weathers and bool(entry.weather_tags & {"rain", "snow", "fog"})) or (
                        "sunny" in entry.weather_tags and bool(query_weathers & {"rain", "snow", "fog"})
                    ):
                        score -= self._PENALTY_WEATHER_CONFLICT

                if score > best_score or (score == best_score and best_entry is not None and entry.scene_key < best_entry.scene_key):
                    best_score = score
                    best_entry = entry

        if best_entry is not None and best_score >= self._MIN_SCORE:
            return best_entry
        if allow_fallback:
            return self._fallback_match(
                effective_family=effective_family,
                norm_genre=norm_genre,
                query_place=query_place,
                query_times=query_times,
                query_weathers=query_weathers,
                excluded=excluded,
            )
        return None
