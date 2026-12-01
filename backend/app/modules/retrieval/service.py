"""搜索 Agent（蓝图 §7）：无状态工具，一次调用 = 一次搜索。

复用现有 verify 过的检索算法：
- 故事性打分 _compute_story_signal / 标题观点词 / 正文叙事性（adapters.py、retrieve.py）
- 检索词生成 build_queries
- 三级降级：实时 CLI -> 开放平台 API -> 本地预囤池

与旧实现的区别：
- 入参是 RetrievalDirective（一次一份上下文），不持有故事状态
- 传回统一 MaterialPack：原文全文 + 开头/中段胶囊
- 不做事实一致性过滤（那是拼接 Agent 的活），只做帖子质量过滤与相关性打分
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from app.core.config import BACKEND_DIR, CORPUS_DIR, DB_DIR, REPO_ROOT, get_settings
from app.modules.guide.prompts import select_genre
from app.modules.retrieval.repository import MaterialStore
from app.infrastructure.zhihu_client import _candidate_cli_paths, _version_key, resolve_zhihu_cli

logger = logging.getLogger("app.search")
from app.modules.story.models import (
    BodySlice,
    HeadSlice,
    Intent,
    MaterialPack,
    OpeningSearchPackage,
    QuoteAnchor,
    RetrievalDirective,
    SearchResult,
    SourceDigest,
    StageKind,
)
from app.modules.story.agents.schemas import NarrativeGap, RawPostItem

# ---- 复用的检索常量与纯函数（与 retrieve.py 保持一致）--------------------

OPINION_TITLE_WORDS = [
    "为什么", "如何", "是不是", "该不该", "怎么看待", "怎么评价",
    "值得", "正确", "怎样", "要不要", "攻略", "指南",
]
TIMELINE_WORDS = ["后来", "现在", "最后", "过了", "几年", "那时候", "当时", "终于", "然后"]
_FIRST_PERSON_RE = re.compile(r"我|自己|当初")
_TIMELINE_RE = re.compile(r"后来|然后|当时|最后|终于|过了|几个月|一年|那天")
_ENDING_RE = re.compile(r"最后|结果|如今|现在|后来|结局|终于")
_PREACHY_RE = re.compile(r"建议大家|希望你|我们应该|记住|一定要|总结一下|启示|道理是")
# 新闻/软文/攻略的采集标记。为什么要有它：把"前 300 字有我"放宽成全篇找"我"之后，
# 新闻稿、培训广告、清单体也会跟着进来；这些标记是实测语料里最能区分真假故事的阳性词。
_PROMO_RE = re.compile(
    r"发布于|来源[:：]|阅读(量)?\s*\d|点击量|网易|腾讯新闻|新浪新闻|新浪财经|"
    r"责任编辑|本报记者|声明[:：]|十大.{0,10}推荐|培训班|哪家好|排行榜|一文读懂|干货"
)
_OPINION_HEAD_RE = re.compile(
    r"[?？]|如何|怎么|是否|好处|必要|深刻|大结局|凭什么|该不该|值得|正确|攻略|指南"
)


def title_is_opinion(title: str) -> bool:
    return any(w in (title or "") for w in OPINION_TITLE_WORDS)


def body_is_story(text: str, world: str, title: str = "") -> bool:
    """判断一条帖子是不是真人在讲自己的故事。

    为什么要改：
    - 旧规则要求"我"出现在前 300 字，实测 93 篇被淘汰里有 55 篇其实有"我"，
      只是出现得靠后，属于误杀，所以放宽到全篇找。
    - 但裸砍会让新闻稿/培训广告/攻略/清单体涌进来，所以只给"被放宽救回"的帖子
      加一道软文与观点标题黑名单；旧规则原本通过的帖子完全不动，避免把存量故事误伤。
    - 切镜头用的第三人称恐怖/悬疑帖保持原来的宽松口径，不改。
    """
    if len(text) < 120:
        return False
    has_timeline = any(w in text for w in TIMELINE_WORDS)
    if world in ("surreal", "horror"):
        return has_timeline
    if "我" in text[:300] and has_timeline:
        return True  # 老规则通过的，保持原行为
    if "我" not in text or not has_timeline:
        return False
    head = (title or "") + " " + text[:500]
    if _PROMO_RE.search(head) or _OPINION_HEAD_RE.search(title or ""):
        return False
    return True


def story_signal(text: str, vote: int) -> float:
    """三维打分里的'故事性'维度：亲历/时间线/结局加分，说教扣分。"""
    score = 0.25
    if _FIRST_PERSON_RE.search(text):
        score += 0.28
    if _TIMELINE_RE.search(text):
        score += 0.25
    if _ENDING_RE.search(text):
        score += 0.12
    if len(text) >= 240:
        score += 0.10
    if vote >= 20:
        score += 0.05
    score -= min(0.4, len(_PREACHY_RE.findall(text)) * 0.14)
    return round(max(0.0, min(1.0, score)), 4)


def rank_score(text: str, vote: int, kw_hits: int, theme_bonus: float = 0.0) -> float:
    """旧公式：关键词相关性 + 故事性 + 赞同数。保留作影子诊断，不再作主排序。"""
    return round(
        theme_bonus + kw_hits * 0.45 + story_signal(text, vote) * 2.0 + min(0.8, vote / 300), 3
    )


_GAP_TYPE_SIGNALS: dict[str, tuple[str, ...]] = {
    "motivation": ("想", "决定", "目标", "动机", "不甘", "想明白", "终于"),
    "turn": ("转折", "突然", "没想到", "结果", "意外", "变化", "分歧"),
    "cost": ("代价", "失去", "房租", "被拒", "失信", "还债", "后悔", "赔", "压力"),
    "relationship": ("朋友", "家人", "父母", "对象", "同事", "吵架", "和解", "恋人"),
    "info": ("发现", "得知", "真相", "查到", "原来", "秘密", "明白"),
    "ending": ("后来", "最后", "如今", "现在", "放下", "释然", "结局", "告别"),
}
_GAP_GENERIC_TOKENS = {
    "选择", "人生", "故事", "经历", "后来", "现在", "自己", "决定", "开始", "时候",
    "一个", "什么", "怎么", "这样", "那样", "还是", "之后", "然后", "目前",
}
# 阶段 -> (缺口权重, 质量权重, 静态锚权重)。开局靠锚，推进后靠缺口。
_GAP_WEIGHTS: dict[str, tuple[float, float, float]] = {
    "opening": (0.50, 0.15, 0.35),
    "branch": (0.75, 0.15, 0.10),
    "ending": (0.85, 0.10, 0.05),
}


def _gap_signal_words(gap: NarrativeGap) -> list[str]:
    words: list[str] = []
    for group in (gap.must_have, gap.retrieval_hints):
        for item in group:
            for tok in re.findall(r"[\u4e00-\u9fa5A-Za-z0-9]{2,6}", str(item) or ""):
                if tok in _GAP_GENERIC_TOKENS or tok in _STOP_TOKENS or tok in words:
                    continue
                words.append(tok)
    return words


def gap_match(text: str, gap: NarrativeGap | None) -> tuple[float, list[str]]:
    """缺口匹配分 S_gap（0~10）：具象信号词命中 + 短语命中 + 缺口类型特征。"""
    if gap is None or not any((gap.must_have, gap.retrieval_hints, gap.missing)):
        return 0.0, []
    words = _gap_signal_words(gap)
    hits = [w for w in words if w in text]
    score = min(6.0, len(hits) * 2.0)
    hint_hits = sum(1 for h in gap.retrieval_hints if h and h[:6] in text)
    score += min(2.0, hint_hits * 0.5)
    if any(s in text for s in _GAP_TYPE_SIGNALS.get(gap.gap_type, ())):
        score += 1.0
    return round(min(10.0, score), 3), hits


def hard_gate_reject(raw: dict[str, Any], gap: NarrativeGap | None) -> str | None:
    """第五道闸门：命中 must_not（雷区/禁忌/已发生事实）直接淘汰。"""
    if gap is None:
        return None
    text = f"{raw.get('title') or ''} {raw.get('content') or ''}"
    for word in gap.must_not:
        if len(str(word)) >= 2 and str(word) in text:
            return f"must_not:{word}"
    return None


def build_queries(theme: str, world: str = "realistic") -> list[str]:
    """通用检索词模板；custom_queries 有值时优先用后者。

    infer_world 会把 surreal 映射成 horror，所以两种取值都要按超现实处理，
    否则修仙/恐怖题材永远套用现实后缀（历史 bug）。
    """
    if world in ("surreal", "horror"):
        suffixes = ["真实经历", "亲身经历", "离奇经历"]
    else:
        suffixes = ["后来怎么样了", "后的真实经历", "现在过得怎么样", "后悔吗"]
    return [f"{theme}{s}" for s in suffixes]


def infer_world(intent: Intent) -> str:
    return "horror" if intent.world == "surreal" else "real"


_THEME_HINTS = {
    "深夜职业见闻": ["辞", "裸辞", "离职", "工作", "上班", "大厂", "空窗", "面试", "老板", "运营", "裁员", "offer", "求职", "职场", "加班", "跳槽"],
    "在工作瓶颈与生活压力之间考虑是否裸辞转型": ["辞", "裸辞", "离职", "转型", "转行", "空窗", "职业瓶颈", "跳槽"],
    "人生抉择亲历": ["选择", "抉择", "后悔", "要不要", "该不该", "回老家", "大城市", "转行", "放弃", "坚持", "读研", "考研", "上岸"],
    "情感故事": ["分手", "恋爱", "结婚", "离婚", "对象", "感情", "相恋", "暗恋", "异地", "相亲"],
    "恋爱": ["恋爱", "暗恋", "心动", "欢喜冤家", "暧昧", "表白", "约会", "甜蜜", "复合", "前任"],
    "感情与亲密关系": ["感情", "亲密关系", "分手", "复合", "恋爱", "异地恋", "婚姻", "伴侣", "对象"],
    "寓言与温情悬疑": ["恐怖", "灵异", "悬疑", "诡异", "鬼", "惊悚", "凶", "都市传说"],
    # 为什么补这些词：线上修仙局抽到考研帖，根因之一是词表里压根没有"修仙/宗门"这类说法，
    # 题材关键词一个都没命中，主题就落空，兜底再按点赞数全库捞，考研帖赞高就冒出来了。
    "科幻与奇幻": ["科幻", "未来", "机器人", "魔法", "奇幻", "异世界",
                   "修仙", "修真", "仙侠", "宗门", "渡劫", "飞升", "筑基", "灵根", "灵力", "丹药"],
}

# 话题特征词：用来判断「这条素材讲的是哪件事」，比 category 更细
# （考研帖和裸辞帖同属"深夜职业见闻"，但讲的根本不是一件事）
# 为什么保留关键词表：LLM 只在开局判一次主题，后续每章检索仍要判「这条帖子讲的是什么」，
# 一局下来要判几十次，全交给 LLM 会把开局预算吃光；关键词负责高频判定，LLM 只管开局定调。
_TOPIC_SIGNATURES: dict[str, list[str]] = {
    "career_quit": ["裸辞", "离职", "辞职", "空窗期", "跳槽", "裁员", "被优化", "gap",
                    "工作", "上班", "职场", "面试", "简历", "offer", "同事", "老板", "工资"],
    "kaoyan": ["考研", "上岸", "复试", "保研", "研友", "专业课", "数二", "英语一", "调剂", "初试", "王道", "考不上"],
    "startup": ["创业", "开店", "合伙", "摆摊", "副业", "小店", "生意", "启动资金"],
    "romance": [
        "分手", "恋爱", "前任", "异地恋", "相亲", "告白", "暗恋", "复合",
        "心动", "暧昧", "欢喜冤家", "约会", "冷战", "表白", "谈恋爱", "甜蜜", "恋人", "感情",
    ],
    "horror": ["灵异", "恐怖", "鬼", "诡异", "凶宅", "惊悚", "民俗", "监控", "跟踪", "尸体", "失踪", "凶手"],
    "suspense": ["悬疑", "推理", "失踪", "真相", "秘密", "调查", "监控", "跟踪", "阴谋", "凶手"],
    # 为什么补这些词：玩家说"修仙/宗门/渡劫"时，原词表只认"奇幻/穿越"，识别结果为空；
    # 主题一空，检索就会退化为"全库按热度排序"，直接导致恐怖/修仙局抽到二战考研帖。
    "fantasy": ["奇幻", "科幻", "未来", "超能力", "穿越", "平行世界", "魔法", "时间循环", "异世界", "机器人",
                "修仙", "修真", "仙侠", "宗门", "渡劫", "飞升", "筑基", "灵根", "灵力", "丹药", "结丹", "元婴"],
}

# 检索模板里的通用词，不能用来判断「这条帖子跟本次故事有关」
_STOP_TOKENS = {
    "真实经历", "亲身经历", "后来怎么样了", "现在过得怎么样", "后悔吗",
    "求建议", "怎么办", "是什么样的体验", "如何评价",
}


def infer_topic(text: str, title: str = "") -> str | None:
    """判断一段文本属于哪个话题（标题命中双倍计分，命中≥2 才算数）。"""
    if not text:
        return None
    best, best_hits = None, 0
    for topic, words in _TOPIC_SIGNATURES.items():
        hits = sum(1 for w in words if w in text)
        if title:
            hits += 2 * sum(1 for w in words if w in title)
        if hits > best_hits:
            best, best_hits = topic, hits
    return best if best_hits >= 2 else None


# 话题键 -> 语料里的 theme 标签（两套语料命名不统一：英文主题名 / 中文栏目名）
_TOPIC_ALIASES: dict[str, set[str]] = {
    "career_quit": {"quit_job", "深夜职业见闻", "人生抉择亲历", "在工作瓶颈与生活压力之间考虑是否裸辞转型", "职场转型与裸辞"},
    "kaoyan": {"kaoyan", "深夜职业见闻", "人生抉择亲历"},
    "startup": {"startup", "深夜职业见闻"},
    "romance": {"romance", "情感故事", "恋爱", "感情与亲密关系"},
    "horror": {"horror", "寓言与温情悬疑", "科幻与奇幻"},
    "suspense": {"suspense", "寓言与温情悬疑"},
    "fantasy": {"fantasy", "科幻与奇幻"},
}


def infer_preferred_themes(intent: Intent, queries: list[str], last_choice: str | None) -> set[str]:
    """从意图关键词 + 题材检索词 + 检索词 + 上一步选择推断主题倾向（相关性加权，不是硬门禁）。"""
    pack_words = " ".join(select_genre(intent).retrieval_words)
    text = (
        " ".join(intent.keywords)
        + " "
        + intent.theme
        + " "
        + pack_words
        + " "
        + " ".join(queries)
        + " "
        + (last_choice or "")
    )
    preferred: set[str] = set()
    for theme, words in _THEME_HINTS.items():
        if any(w in text for w in words):
            preferred.add(theme)
    topic = infer_topic(text)
    if topic:
        preferred.add(topic)
        preferred.update(_TOPIC_ALIASES.get(topic, set()))
    return preferred


# ---- 本地预囤池加载 --------------------------------------------------------

def _candidate_corpus_files() -> list[Path]:
    files: list[Path] = []
    for base in (
        CORPUS_DIR,
        REPO_ROOT / "data",
        REPO_ROOT / "data" / "sources",
    ):
        if not base.exists():
            continue
        if base.is_dir():
            # contrib_<author>.jsonl 是开发者贡献记录，会由 bootstrap 幂等导入 db；
            # 运行时兜底池只认精选语料（corpus_pool.jsonl）与 db，避免短帖/营销帖绕过清洗。
            files.extend(sorted(base.glob("*.json")))
            files.extend(f for f in sorted(base.glob("*.jsonl")) if not f.name.startswith("contrib_"))
        else:
            files.append(base)
    return files


_RAW_CACHE: list[dict[str, Any]] | None = None
_BOOTSTRAPPED_DB_PATHS: set[str] = set()


def _normalize_raw(raw: dict[str, Any]) -> dict[str, Any] | None:
    cid = str(raw.get("id") or raw.get("content_id") or raw.get("ContentID") or "").strip()
    if not cid:
        return None
    content = str(
        raw.get("content") or raw.get("content_text") or raw.get("ContentText")
        or raw.get("text") or ""
    ).replace("\r", "")
    if not content:
        return None
    return {
        "id": cid,
        "title": str(raw.get("title") or raw.get("Title") or ""),
        "author": str(raw.get("author") or raw.get("author_name") or raw.get("AuthorName") or ""),
        "url": str(raw.get("url") or raw.get("Url") or ""),
        "content": content,
        "vote": int(raw.get("vote") or raw.get("vote_up_count") or raw.get("VoteCount") or 0),
        "comment": int(raw.get("comment") or raw.get("comment_count") or 0),
        "theme": str(raw.get("theme") or raw.get("category") or ""),
    }


def _load_records_from_file(file: Path) -> list[dict[str, Any]]:
    if file.suffix.lower() == ".jsonl":
        records: list[dict[str, Any]] = []
        try:
            for line in file.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                obj = json.loads(line)
                if isinstance(obj, dict):
                    records.append(obj)
        except Exception:
            return []
        return records
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except Exception:
        return []
    if isinstance(data, dict):
        data = data.get("items") or data.get("stories") or data.get("data") or []
    return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []


def load_local_corpus() -> list[dict[str, Any]]:
    global _RAW_CACHE
    if _RAW_CACHE is not None:
        return _RAW_CACHE
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    corpus_files = _candidate_corpus_files()
    for file in corpus_files:
        if file.name.startswith("_"):
            continue
        for raw in _load_records_from_file(file):
            norm = _normalize_raw(raw)
            if norm and norm["id"] not in seen:
                seen.add(norm["id"])
                items.append(norm)

    settings = get_settings()
    if settings.persist_search_materials:
        try:
            store = MaterialStore()
            db_key = str(store.db_path.resolve())
            if db_key not in _BOOTSTRAPPED_DB_PATHS:
                store.bootstrap_from_files(corpus_files)
                _BOOTSTRAPPED_DB_PATHS.add(db_key)
            for raw in store.list_all():
                norm = _normalize_raw(raw)
                if norm and norm["id"] not in seen:
                    seen.add(norm["id"])
                    items.append(norm)
        except Exception:
            pass

    _RAW_CACHE = items
    return items


def _persist_live_materials(
    tagged: list[tuple[dict[str, Any], str]],
    *,
    queries: list[str] | None = None,
    theme: str = "",
) -> int:
    """将线上实时搜到的非观点长帖持久化到 SQLite 素材库，并刷新本地缓存。"""
    global _RAW_CACHE
    settings = get_settings()
    if not settings.persist_search_materials:
        return 0
    live_sources = {"live_cli", "live_api", "live_web"}
    query_str = " | ".join(queries or [])[:200]
    total_saved = 0
    try:
        store = MaterialStore()
        for src in live_sources:
            batch = [
                raw
                for raw, s in tagged
                if s == src and not title_is_opinion(str(raw.get("title") or ""))
            ]
            if batch:
                total_saved += store.persist_live_batch(
                    batch, source=src, query=query_str, default_theme=theme
                )
        if total_saved > 0:
            _RAW_CACHE = None
    except Exception:
        return 0
    return total_saved


# ---- 四级降级检索 ----------------------------------------------------------


def _search_cli(queries: list[str], count: int) -> list[dict[str, Any]]:
    """级别 1：知乎官方命令行工具（若本机可用）。多条 query 并发跑，结果按 query 顺序汇总。

    知乎搜索配额按自然日计（默认 10 次/日），用尽时返回 Code=30002；
    此时自动退「全网搜索」（同样返回知乎回答/长文，配额独立计），只跑前 3 个词以省额度。
    """
    cli = resolve_zhihu_cli()
    if not cli:
        return []
    qs = queries[:8]
    quota_dead = {"zhihu": False}

    def one(q: str, mode: str = "zhihu") -> list[dict[str, Any]]:
        try:
            result = subprocess.run(
                [cli, "search", mode, "--query", q, "--count", str(count)],
                capture_output=True, text=True, encoding="utf-8", timeout=60,
            )
            data = json.loads(result.stdout)
            items = (data.get("Data") or {}).get("Items") or []
            if not items and data.get("Code") == 30002:
                quota_dead[mode] = True
            return [{
                "id": str(it.get("ContentID") or it.get("id") or ""),
                "title": str(it.get("Title") or it.get("title") or ""),
                "author": str(it.get("AuthorName") or it.get("author_name") or ""),
                "url": str(it.get("Url") or it.get("url") or ""),
                "content": str(it.get("ContentText") or it.get("content") or ""),
                "vote": int(it.get("VoteCount") or 0),
                "comment": int(it.get("CommentCount") or 0),
            } for it in items]
        except Exception as exc:
            logger.warning("zhihu-cli search failed for query=%r: %s", q, exc)
            return []

    if len(qs) <= 1:
        return one(qs[0]) if qs else []
    with ThreadPoolExecutor(max_workers=min(len(qs), 8)) as pool:
        groups = list(pool.map(one, qs))
    merged = [item for group in groups for item in group]
    if not merged and quota_dead["zhihu"]:
        logger.warning("zhihu-cli 知乎搜索配额用尽(30002)，退全网搜索（消耗 global 配额）")
        with ThreadPoolExecutor(max_workers=min(3, len(qs))) as pool:
            groups = list(pool.map(lambda q: one(q, "global"), qs[:3]))
        merged = [item for group in groups for item in group]
    return merged


async def _search_open_api(queries: list[str], count: int) -> list[dict[str, Any]]:
    """级别 2：知乎开放平台 API；支持多个 Access Secret，在限流/额度/鉴权失败时自动接力。"""
    import httpx
    import time

    settings = get_settings()
    keys = settings.zhihu_api_keys
    if not keys:
        return []
    out: list[dict[str, Any]] = []

    async def one(client: httpx.AsyncClient, q: str) -> list[dict[str, Any]]:
        for key_index, secret in enumerate(keys, start=1):
            key_failed = False
            for attempt in range(3):
                try:
                    resp = await client.post(
                        settings.zhihu_search_url,
                        json={"query": q, "count": count},
                        headers={
                            "Authorization": f"Bearer {secret}",
                            "X-Request-Timestamp": str(int(time.time())),
                            "Content-Type": "application/json",
                        },
                    )
                    try:
                        payload = resp.json()
                    except Exception:
                        payload = {}

                    raw_code = payload.get("code", payload.get("Code", 0)) if isinstance(payload, dict) else 0
                    try:
                        code = int(raw_code or 0)
                    except (TypeError, ValueError):
                        code = 0

                    if resp.status_code in (401, 403, 429) or code in (20001, 30002):
                        logger.warning(
                            "知乎搜索 Key #%d 不可用 (HTTP %d / code %s)，尝试下一把 Key",
                            key_index, resp.status_code, code,
                        )
                        key_failed = True
                        break
                    if code == 30001:
                        if attempt < 2:
                            await asyncio.sleep(1.5 * (attempt + 1))
                            continue
                        logger.warning("知乎搜索 Key #%d 触发频率限制，尝试下一把 Key", key_index)
                        key_failed = True
                        break
                    if resp.status_code >= 500:
                        if attempt < 1:
                            await asyncio.sleep(0.5 * (attempt + 1))
                            continue
                        logger.warning("知乎搜索上游 HTTP %d，尝试下一把 Key", resp.status_code)
                        key_failed = True
                        break
                    if resp.is_error:
                        logger.warning("知乎搜索请求参数/接口错误 HTTP %d，不轮换 Key", resp.status_code)
                        return []

                    data = payload.get("data") or payload.get("Data") or {}
                    items = (data.get("items") or data.get("Items") or []) if isinstance(data, dict) else []
                    return [
                        {
                            "id": str(it.get("id") or it.get("content_id") or ""),
                            "title": str(it.get("title") or ""),
                            "author": str(it.get("author_name") or ""),
                            "url": str(it.get("url") or ""),
                            "content": str(it.get("content") or it.get("content_text") or ""),
                            "vote": int(it.get("vote_up_count") or 0),
                            "comment": int(it.get("comment_count") or 0),
                        }
                        for it in items if isinstance(it, dict)
                    ]
                except (httpx.TimeoutException, httpx.RequestError) as exc:
                    logger.warning(
                        "知乎搜索 Key #%d 网络异常 (attempt %d/3): %s",
                        key_index, attempt + 1, exc,
                    )
                    if attempt < 2:
                        await asyncio.sleep(0.5 * (attempt + 1))
                        continue
                    key_failed = True
                    break
                except Exception as exc:
                    logger.warning("知乎开放平台搜索解析失败 query=%r: %s", q, exc)
                    return []
            if key_failed:
                continue
        return []

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            results = await asyncio.gather(*(one(client, q) for q in queries[:4]))
        for group in results:
            out.extend(group)
    except Exception as exc:
        logger.warning("zhihu open api batch search failed: %s", exc)
    return out


# ---- 素材封装：原文 + 切片胶囊 --------------------------------------------


def _split_paragraphs(text: str) -> list[str]:
    """切段：知乎帖常常整篇不换行，只有一段时按句子重组，否则切不出中段切片。"""
    parts = [p.strip() for p in re.split(r"\n+", text.strip()) if len(p.strip()) >= 20]
    if len(parts) >= 2:
        return parts
    # 没有换行：按句号/问号/叹号切句，再每 2~3 句合成一段
    sents = [s.strip() for s in re.split(r"(?<=[。！？!?])", text.strip()) if len(s.strip()) >= 8]
    if len(sents) < 2:
        return parts or ([text.strip()] if len(text.strip()) >= 20 else [])
    grouped: list[str] = []
    step = max(1, len(sents) // 4)
    for i in range(0, len(sents), step):
        chunk = "".join(sents[i:i + step]).strip()
        if len(chunk) >= 20:
            grouped.append(chunk)
    return grouped or [text.strip()]


def _stage_type_from_phase(phase: float) -> StageKind:
    if phase < 0.28:
        return "intro"
    if phase < 0.55:
        return "development"
    if phase < 0.78:
        return "turn"
    return "climax"


def _make_capsules(
    raw: dict[str, Any], node_id: str, rank: float, signal: float, source: str,
    excerpt_chars: int,
) -> MaterialPack:
    """把一条原文做成素材包：原文全文 + 开头胶囊 + 若干中段胶囊。"""
    cid = raw["id"]
    content = raw["content"]
    paras = _split_paragraphs(content)
    head_text = paras[0] if paras else content[:excerpt_chars]
    bodies: list[BodySlice] = []
    # 从第 2 段起切中段，每个切片保留原文细节（禁止洗稿）
    slice_paras = paras[1:7]
    for idx, para in enumerate(slice_paras, start=1):
        phase = (
            round(0.18 + (idx - 1) * (0.74 / (len(slice_paras) - 1)), 2)
            if len(slice_paras) > 1
            else 0.35
        )
        vivid = para[:excerpt_chars]
        bodies.append(BodySlice(
            slice_id=f"{cid}-b{idx}",
            source_post_id=cid,
            title=raw["title"],
            author_name=raw["author"],
            url=raw["url"],
            phase_score=phase,
            stage_type=_stage_type_from_phase(phase),
            cause_action=vivid[:60],
            turning_point=(paras[idx + 1][:60] if idx + 1 < len(paras) else ""),
            vivid_details=vivid,
            source_kind="zhihu",
            search_hint=f"{raw['title'][:12]} 后来怎么样了",
        ))
    head = HeadSlice(
        slice_id=f"{cid}-h",
        source_post_id=cid,
        title=raw["title"],
        author_name=raw["author"],
        url=raw["url"],
        opening_scene=head_text[:200],
        raw_excerpt=head_text[:excerpt_chars],
        hook_tension=min(1.0, 0.4 + signal),
    )
    return MaterialPack(
        content_id=cid,
        title=raw["title"],
        author_name=raw["author"],
        url=raw["url"],
        content_text=content,
        vote_up_count=raw["vote"],
        comment_count=raw["comment"],
        rank_score=rank,
        story_signal=signal,
        retrieval_source=source,
        head=head,
        bodies=bodies,
    )


# ---- 主入口 ---------------------------------------------------------------

async def search_materials(directive: RetrievalDirective) -> SearchResult:
    """一次搜索：拼词 -> 三级降级 -> 四道过滤 -> 三维打分 -> 封装回传。"""
    intent = directive.intent
    world = infer_world(intent)

    # 检索词：预判关键词优先，退而用意图关键词 + 通用模板
    queries = list(directive.custom_queries[:4])
    if not queries:
        theme = intent.keywords[0] if intent.keywords else intent.theme[:12]
        theme = theme or "人生选择"
        queries = build_queries(theme, world)[:4]
    if directive.last_choice_label:
        queries.insert(0, f"{directive.last_choice_label}后来怎么样了")
        queries = queries[:4]

    count = directive.count
    excluded = set(directive.exclude_content_ids)
    breakdown = {"live_cli": 0, "live_api": 0, "live_web": 0, "local_corpus": 0}
    errors: list[str] = []

    settings = get_settings()
    tagged: list[tuple[dict[str, Any], str]] = []  # (raw, source)

    # 级别 1：实时 CLI（每步都先试，宁可多搜）
    if settings.enable_zhihu_cli:
        cli_items = await asyncio.to_thread(_search_cli, queries, count)
        tagged.extend((it, "live_cli") for it in cli_items)
        breakdown["live_cli"] = len(cli_items)
        if not cli_items:
            errors.append(
                "live_cli: 未返回有效结果"
                if resolve_zhihu_cli()
                else "live_cli: 未检测到 zhihu-cli"
            )

    # 级别 2：开放平台 API（召回不足时补）
    if len(tagged) < count:
        api_items = await _search_open_api(queries, count - len(tagged))
        if api_items:
            tagged.extend((it, "live_api") for it in api_items)
            breakdown["live_api"] = len(api_items)
        else:
            errors.append(
                "live_api: 开放平台检索未命中或调用失败"
                if settings.has_zhihu_api
                else "live_api: 未配置 ZHIHU_ACCESS_SECRET"
            )

    # 级别 3：站外搜索兜底（知乎 CLI 不可用或额度用尽时，抓公开网页里的真实经历长文）
    if settings.enable_web_fallback and len(tagged) < count:
        try:
            from app.infrastructure.zhihu_client import search_web_stories

            web_items = await asyncio.to_thread(
                search_web_stories, queries, count - len(tagged)
            )
            if not web_items:
                errors.append("live_web: 站外搜索未命中可用长文")
        except Exception as exc:
            logger.warning("web_fallback search failed: %s", exc)
            errors.append(f"live_web: {exc}")
            web_items = []
        if web_items:
            tagged.extend((it, "live_web") for it in web_items)
            breakdown["live_web"] = len(web_items)

    if breakdown["live_cli"] or breakdown["live_api"] or breakdown["live_web"]:
        await asyncio.to_thread(
            _persist_live_materials, tagged, queries=queries, theme=intent.theme
        )

    pack_words = " ".join(select_genre(intent).retrieval_words)
    topic_source = f"{intent.theme} {' '.join(intent.keywords)} {pack_words}".strip()
    reusable_ids: set[str] = set()

    # 级别 4：本地预囤池兜底（先按话题相关性排，再按主题偏好，最后按赞同数）
    if len(tagged) < count:
        local = load_local_corpus()
        need = count - len(tagged)
        preferred_local = infer_preferred_themes(intent, queries, directive.last_choice_label)
        topic_now = infer_topic(topic_source, intent.theme)

        def _is_relevant_local(r: dict[str, Any]) -> bool:
            title = r.get("title", "") or ""
            raw_topic = infer_topic(title + " " + (r.get("content", "") or "")[:600], title)
            if topic_now and raw_topic == topic_now:
                return True
            if preferred_local and r.get("theme") in preferred_local:
                return True
            return not topic_now and not preferred_local

        def local_key(r: dict[str, Any]) -> tuple[int, int, int]:
            title = r.get("title", "") or ""
            raw_topic = infer_topic(title + " " + (r.get("content", "") or "")[:600], title)
            on_topic = 1 if (topic_now and raw_topic == topic_now) else 0
            on_theme = 1 if (not preferred_local or r.get("theme") in preferred_local) else 0
            return (on_topic, on_theme, r.get("vote", 0))

        local_sorted = sorted(local, key=local_key, reverse=True)
        picked = [r for r in local_sorted if r["id"] not in excluded][:need]

        # 长故事防枯竭：小众题材帖子较少，全部排除后会退回「裸辞」占位文。
        # 当未命中实时检索且同话题/同主题可用帖子 < 3 时，按 step_index 轮转复用同题材长帖。
        relevant_picked = [r for r in picked if _is_relevant_local(r)]
        if not tagged and len(relevant_picked) < 3:
            relevant_pool = [r for r in local_sorted if _is_relevant_local(r)]
            if relevant_pool:
                offset = (directive.step_index * 3) % len(relevant_pool)
                rotated = relevant_pool[offset:] + relevant_pool[:offset]
                picked_ids = {r["id"] for r in picked}
                for r in rotated:
                    if len(picked) >= need:
                        break
                    if r["id"] in picked_ids:
                        continue
                    picked.append(r)
                    picked_ids.add(r["id"])
                    reusable_ids.add(r["id"])

        tagged.extend((r, "local_corpus") for r in picked)
        breakdown["local_corpus"] = len(picked)
        if not picked:
            errors.append("local_corpus: 本地语料库无匹配帖子")

    degraded = (
        breakdown["live_cli"] == 0
        and breakdown["live_api"] == 0
        and breakdown["live_web"] == 0
    )

    # 四道过滤 + 去重 + 三维打分（来源随条目一路带下来，不再靠切片位置猜）
    preferred = infer_preferred_themes(intent, queries, directive.last_choice_label)
    tokens = {
        t for t in re.findall(
            r"[\u4e00-\u9fa5A-Za-z0-9]{2,6}",
            " ".join(queries) + " " + topic_source,
        )
        if t not in _STOP_TOKENS
    }
    scored_on: list[tuple[float, dict[str, Any], str, float]] = []
    scored_mid: list[tuple[float, dict[str, Any], str, float]] = []
    scored_off: list[tuple[float, dict[str, Any], str, float]] = []
    intent_topic = infer_topic(topic_source, intent.theme)
    seen: set[str] = set(excluded - reusable_ids)
    for raw, src in tagged:
        cid = raw.get("id", "")
        if not cid or cid in seen:
            continue
        seen.add(cid)
        title = raw.get("title", "")
        content = raw.get("content", "")
        if title_is_opinion(title):
            continue
        if len(content) < 200 or not body_is_story(content, world, title):
            continue
        kw_hits = sum(1 for t in tokens if t and t in content)
        topic_words = _TOPIC_SIGNATURES.get(intent_topic or "", [])
        topic_hits = sum(1 for w in topic_words if w in content)
        # 话题相关性分三档：同一件事 > 沾边的 > 明显讲的别的事
        # （裸辞故事里混进考研帖/悬疑帖，就是这一步之前没做对）
        raw_topic = infer_topic(title + " " + content[:600], title)
        if intent_topic is not None and raw_topic == intent_topic:
            bucket, bonus = scored_on, 2.5
        elif intent_topic is not None and raw_topic is not None and raw_topic != intent_topic:
            # 能明确认出「这条讲的是另一件事」（考研/恋爱/悬疑…），一律排后
            # 哪怕它顺带提到工作、简历，也不能拿来写裸辞故事
            bucket, bonus = scored_off, -2.0
        elif topic_hits >= 2 or (topic_hits >= 1 and kw_hits >= 1):
            # 判不出确切话题，但确实沾了同族词（辞职/职场/面试…）-> 中性可用
            bucket, bonus = scored_mid, 0.5
        else:
            # 既不是同一件事，也没沾同族词 -> 明显跑题，丢弃
            bucket, bonus = scored_off, -2.0
        score = rank_score(content, raw.get("vote", 0), kw_hits, theme_bonus=bonus)
        bucket.append((score, raw, src, story_signal(content, raw.get("vote", 0))))

    for bucket in (scored_on, scored_mid, scored_off):
        bucket.sort(key=lambda x: x[0], reverse=True)
    # 同话题先顶上，其次中性，最后才用跑题的（相关性问题，不是一致性门禁）
    scored = scored_on + scored_mid + scored_off

    # 注意：这里不再全局按分数重排，否则会把「跑题但分高」的素材顶到前面。
    # 同话题素材够用就只用同话题的；不够才补中性的；若仍全空则由上层交由 LLM 预测生成。
    if len(scored_on) >= 3:
        pool = scored_on
    else:
        pool = scored_on + scored_mid
    if not pool:
        pool = scored
    top = pool[: directive.count]

    excerpt_chars = 750 if directive.step_index == 0 else 650
    materials = [
        _make_capsules(raw, directive.node_id, score, signal, src, excerpt_chars)
        for score, raw, src, signal in top
    ]
    if not materials and "all_sources_empty: 全部检索源均未找到可用故事帖子" not in errors:
        errors.append("all_sources_empty: 全部检索源均未找到可用故事帖子")
    return SearchResult(
        materials=materials,
        queries=queries,
        degraded=degraded,
        breakdown=breakdown,
        errors=errors,
    )


def _raw_dict_to_item(
    raw: dict[str, Any], *, rank: float, signal: float, source: str
) -> RawPostItem:
    return RawPostItem(
        content_id=str(raw.get("id") or ""),
        title=str(raw.get("title") or ""),
        author_name=str(raw.get("author") or ""),
        url=str(raw.get("url") or ""),
        content_text=str(raw.get("content") or ""),
        vote_up_count=int(raw.get("vote") or 0),
        comment_count=int(raw.get("comment") or 0),
        rank_score=rank,
        story_signal=signal,
        retrieval_source=source,
        theme=str(raw.get("theme") or ""),
    )


def _score_raw_candidates(
    tagged: list[tuple[dict[str, Any], str]],
    intent: Intent,
    queries: list[str],
    *,
    exclude_ids: set[str] | None = None,
    min_chars: int = 150,
    allow_off_topic: bool = True,
    min_results: int = 0,
    gap: NarrativeGap | None = None,
    diagnostics: list[dict[str, Any]] | None = None,
    topic_hint: str | None = None,
    strict_topic: bool = False,
) -> list[tuple[float, dict[str, Any], str, float]]:
    """给候选帖打分分组。

    为什么加 topic_hint / strict_topic：
    - topic_hint 是开局时大模型只判一次得到的主题。关键词表只能认固定说法，玩家写"修仙"
      这类词以前就判空；LLM 的整句理解结果优先，关键词结果退居兜底。
    - strict_topic 是主题硬门禁。以前"同话题帖不够就按点赞补跑题帖"，恐怖/修仙局才会
      冒出二战考研帖。宁可少给素材让写手自行推演，也不能把串味素材喂进去。
    """
    world = infer_world(intent)
    phase = gap.phase if gap is not None else "opening"
    w_gap, w_craft, w_anchor = _GAP_WEIGHTS.get(phase, _GAP_WEIGHTS["opening"])
    pack_words = " ".join(select_genre(intent).retrieval_words)
    topic_source = f"{intent.theme} {' '.join(intent.keywords)} {pack_words}".strip()
    intent_topic = topic_hint or infer_topic(topic_source, intent.theme)
    query_topic = infer_topic(" ".join(queries), " ".join(queries))
    # 有 LLM 主题时只信它：检索词里偶尔带的用户原话（如"二战考研后我..."）不该
    # 把已经定好的修仙主题又搅回现实题材，所以不再并入 query_topic。
    allowed_topics = {topic_hint} if topic_hint else {t for t in (intent_topic, query_topic) if t is not None}
    tokens = {
        t
        for t in re.findall(
            r"[\u4e00-\u9fa5A-Za-z0-9]{2,6}",
            " ".join(queries) + " " + topic_source,
        )
        if t not in _STOP_TOKENS
    }
    scored_on: list[tuple[float, dict[str, Any], str, float]] = []
    scored_mid: list[tuple[float, dict[str, Any], str, float]] = []
    scored_off: list[tuple[float, dict[str, Any], str, float]] = []
    seen = set(exclude_ids or set())

    for raw, src in tagged:
        cid = str(raw.get("id") or "").strip()
        if not cid or cid in seen:
            continue
        seen.add(cid)
        title = str(raw.get("title") or "")
        content = str(raw.get("content") or "")
        if title_is_opinion(title):
            continue
        if len(content) < min_chars or not body_is_story(content, world, title):
            continue
        reject = hard_gate_reject(raw, gap)
        if reject:
            if diagnostics is not None:
                diagnostics.append({"id": cid, "rejected": reject})
            continue
        kw_hits = sum(1 for t in tokens if t and (t in content or t in title))
        topic_words = _TOPIC_SIGNATURES.get(intent_topic or "", [])
        topic_hits = sum(1 for w in topic_words if w in content or w in title)
        raw_topic = infer_topic(title + " " + content[:600], title)

        if allowed_topics and raw_topic in allowed_topics:
            bucket, bonus = scored_on, 2.5
        elif allowed_topics and raw_topic is not None and raw_topic not in allowed_topics:
            # 主题硬门禁：明确认出是另一件事的帖子，严格模式下直接淘汰，
            # 连"备用池"都不进，从根上切断"修仙局混进考研帖"。
            if strict_topic:
                if diagnostics is not None:
                    diagnostics.append({"id": cid, "rejected": f"off_topic:{raw_topic}"})
                continue
            bucket, bonus = scored_off, -2.0
        elif strict_topic and allowed_topics and raw_topic is None:
            # 有明确主题却判不出帖子话题时，只收沾边词的中性素材；
            # 完全不沾边的按老逻辑会被打 -1.5 塞进备用池，这里直接挡掉。
            if topic_hits < 2 and not (topic_hits >= 1 and kw_hits >= 1) and kw_hits < 2:
                if diagnostics is not None:
                    diagnostics.append({"id": cid, "rejected": "no_topic_match"})
                continue
            bucket, bonus = scored_mid, 0.8
        elif topic_hits >= 2 or (topic_hits >= 1 and kw_hits >= 1) or kw_hits >= 2:
            bucket, bonus = scored_mid, 0.8
        else:
            bucket, bonus = scored_off, -1.5

        vote = int(raw.get("vote") or 0)
        sig = story_signal(content, vote)
        legacy_score = rank_score(content, vote, kw_hits, theme_bonus=bonus)
        if gap is not None:
            s_gap, gap_hits = gap_match(f"{title} {content}", gap)
            anchor = bonus + kw_hits * 0.45
            score = round(w_gap * s_gap + w_craft * (sig * 3.0) + w_anchor * anchor, 3)
            if s_gap >= 3.5:
                bucket = scored_on
            elif s_gap >= 1.5:
                bucket = scored_mid
            else:
                bucket = scored_off
            if diagnostics is not None:
                diagnostics.append({
                    "id": cid,
                    "phase": phase,
                    "gap_score": s_gap,
                    "gap_hits": gap_hits,
                    "legacy_score": legacy_score,
                    "score": score,
                })
        else:
            score = legacy_score
        bucket.append((score, raw, src, sig))

    for b in (scored_on, scored_mid, scored_off):
        b.sort(key=lambda x: x[0], reverse=True)

    merged = scored_on + scored_mid
    # strict_topic 时永远不补跑题池——这是"主题对不上就不许补位"的最后一道锁。
    if allow_off_topic and not strict_topic and len(merged) < min_results:
        merged = merged + scored_off
    if merged:
        return merged
    return scored_off if (allow_off_topic and not strict_topic) else []


async def search_initial_top3_posts(
    intent: Intent,
    *,
    fetch_count: int | None = None,
    top_k: int = 3,
    gap: NarrativeGap | None = None,
    gap_task: "asyncio.Task[NarrativeGap] | None" = None,
    topic_hint: str | None = None,
    topic_task: "asyncio.Task[str | None] | None" = None,
) -> tuple[list[RawPostItem], list[RawPostItem], dict[str, Any]]:
    """首次检索仅拉取最多 fetch_count(5) 篇原帖，不切片，直接筛选最贴合主题的 Top 3。

    `gap_task`：与检索并行执行的缺口精判任务（LLM）。检索照常先跑，打分前等它出结果；
    超时或失败则沿用传入的规则缺口。
    `topic_hint`：开局大模型判出的主题（修仙/恐怖/考研…），优先于关键词推断。
    `topic_task`：与检索并行跑的主题判定任务，打分前收结果；超时退回关键词。
    为什么并行而不是串行：开局有 240 秒预算，主题判定要几秒，串在搜索前面玩家会多等；
    并行收结果既不拖慢，又能保证打分时已经用上大模型的判断。
    """
    world = infer_world(intent)
    # 开局判一次主题后全局复用：后面每一轮检索都拿它做门禁，避免各章各自判断、主题漂移。
    topic_source_for_guard = (
        f"{intent.theme} {' '.join(intent.keywords)} "
        f"{' '.join(select_genre(intent).retrieval_words)}"
    ).strip()
    resolved_topic = topic_hint or infer_topic(topic_source_for_guard, intent.theme)
    diagnostics: list[dict[str, Any]] = []
    # 有叙事缺口时优先用它转写的检索短语；没有则退回主题 + 关键词（旧行为）。
    seeds: list[str] = []
    if gap is not None:
        seeds = [
            h.strip()[:16] for h in gap.retrieval_hints[:5]
            if isinstance(h, str) and h.strip()
        ]
    if not seeds:
        if intent.theme:
            seeds.append(intent.theme[:16].strip())
        for kw in intent.keywords[:5]:
            kw = (kw or "").strip()
            if kw and kw not in seeds:
                seeds.append(kw)
    if not seeds:
        seeds = ["人生选择"]
    suffix = "真实经历" if world in ("surreal", "horror") else "后来怎么样了"
    if gap is not None and seeds:
        queries = seeds[:6]
    else:
        queries = [f"{seed}{suffix}" for seed in seeds][:6]

    settings = get_settings()
    # 为什么读配置：INITIAL_RETRIEVE_COUNT 以前写在配置里却没人用，想调开局捞多少篇
    # 得改代码里的 5。现在默认走配置，调用方也能显式覆盖（测试/特殊路径）。
    if fetch_count is None:
        fetch_count = max(1, int(getattr(settings, "initial_retrieve_count", 12)))
    breakdown = {"live_cli": 0, "live_api": 0, "live_web": 0, "local_corpus": 0}
    errors: list[str] = []
    tagged: list[tuple[dict[str, Any], str]] = []
    seen_raw: set[str] = set()

    if settings.enable_zhihu_cli:
        cli_items = await asyncio.to_thread(_search_cli, queries, fetch_count)
        for it in cli_items:
            cid = str(it.get("id") or "")
            if cid and cid not in seen_raw:
                seen_raw.add(cid)
                tagged.append((it, "live_cli"))
            if len(tagged) >= fetch_count:
                break
        breakdown["live_cli"] = len(tagged)
        if not cli_items:
            errors.append(
                "live_cli: 未返回有效结果"
                if resolve_zhihu_cli()
                else "live_cli: 未检测到 zhihu-cli"
            )

    if len(tagged) < fetch_count:
        api_items = await _search_open_api(queries, fetch_count - len(tagged))
        api_added = 0
        for it in api_items:
            cid = str(it.get("id") or "")
            if cid and cid not in seen_raw:
                seen_raw.add(cid)
                tagged.append((it, "live_api"))
                api_added += 1
            if len(tagged) >= fetch_count:
                break
        breakdown["live_api"] = api_added
        if not api_items:
            errors.append(
                "live_api: 开放平台检索未命中或调用失败"
                if settings.has_zhihu_api
                else "live_api: 未配置 ZHIHU_ACCESS_SECRET"
            )

    if settings.enable_web_fallback and len(tagged) < fetch_count:
        try:
            from app.infrastructure.zhihu_client import search_web_stories

            web_items = await asyncio.wait_for(
                asyncio.to_thread(search_web_stories, queries, fetch_count - len(tagged)),
                timeout=10.0,
            )
            if not web_items:
                errors.append("live_web: 站外搜索未命中可用长文")
        except asyncio.TimeoutError:
            logger.warning("web_fallback initial search timeout (10s)")
            errors.append("live_web: 站外搜索超时(10s)")
            web_items = []
        except Exception as exc:
            logger.warning("web_fallback initial search failed: %s", exc)
            errors.append(f"live_web: {exc}")
            web_items = []
        web_added = 0
        for it in web_items:
            cid = str(it.get("id") or "")
            if cid and cid not in seen_raw:
                seen_raw.add(cid)
                tagged.append((it, "live_web"))
                web_added += 1
            if len(tagged) >= fetch_count:
                break
        breakdown["live_web"] = web_added

    if breakdown["live_cli"] or breakdown["live_api"] or breakdown["live_web"]:
        await asyncio.to_thread(
            _persist_live_materials, tagged, queries=queries, theme=intent.theme
        )

    # 缺口精判与检索并行：打分前收结果；超时或失败沿用规则缺口。
    if gap_task is not None:
        try:
            llm_gap = await asyncio.wait_for(gap_task, timeout=30.0)
            if llm_gap is not None:
                gap = llm_gap
        except Exception as exc:  # noqa: BLE001 - 缺口精判失败不阻断检索
            logger.warning("开局缺口精判未就绪，沿用规则缺口: %s", exc)

    # 与检索并行的主题判定：4.5 秒还没出结果就放弃它，沿用关键词推断。
    # 为什么超时这么短：这一步只是"把关键词表漏掉的说法捞回来"，不能让它拖住开局。
    if topic_task is not None:
        try:
            llm_topic = await asyncio.wait_for(topic_task, timeout=4.5)
            if llm_topic:
                topic_hint = llm_topic
                resolved_topic = llm_topic
        except Exception as exc:  # noqa: BLE001 - 主题判定失败不阻断检索
            logger.warning("开局主题判定未就绪，沿用关键词推断: %s", exc)

    # 为什么这里开 strict_topic：开局是整局素材的基调来源，一旦放入跑题帖，
    # 后面写手看到的就是"修仙故事 + 考研细节"，再想纠偏已经晚了。
    scored = _score_raw_candidates(
        tagged[:fetch_count], intent, queries, min_chars=120, allow_off_topic=False,
        min_results=top_k, gap=gap, diagnostics=diagnostics,
        topic_hint=topic_hint, strict_topic=True,
    )

    # 外部 5 篇经观点/故事体过滤后若不足 top_k（默认 3 篇），继续从本地语料补足有效故事帖
    if len(tagged) < fetch_count or len(scored) < top_k:
        local = load_local_corpus()
        pack_words = " ".join(select_genre(intent).retrieval_words)
        topic_source = f"{intent.theme} {' '.join(intent.keywords)} {pack_words}".strip()
        preferred_local = infer_preferred_themes(intent, queries, None)
        # 为什么用 resolved_topic 优先：以前这里只看关键词，修仙玩家写"宗门渡劫"一个词都命中不了，
        # 于是 on_topic 全是 0，排序退化成"按点赞数"，考研帖自然排第一。
        topic_now = resolved_topic
        world_now = infer_world(intent)

        def local_key(r: dict[str, Any]) -> tuple[int, int, int, int]:
            title = r.get("title", "") or ""
            content = r.get("content", "") or ""
            raw_topic = infer_topic(title + " " + content[:600], title)
            on_topic = 1 if (topic_now and raw_topic == topic_now) else 0
            on_theme = 1 if (not preferred_local or r.get("theme") in preferred_local) else 0
            q_hits = sum(1 for q in queries if q and q[:6] in (title + content[:600]))
            return (on_topic, q_hits, on_theme, int(r.get("vote") or 0))

        local_sorted = sorted(local, key=local_key, reverse=True)
        local_added = 0
        valid_count = len(scored)
        for r in local_sorted:
            if len(tagged) >= fetch_count and valid_count >= top_k:
                break
            cid = r["id"]
            if cid in seen_raw:
                continue
            title = r.get("title", "") or ""
            content = r.get("content", "") or ""
            if title_is_opinion(title) or len(content) < 150 or not body_is_story(content, world_now, title):
                continue
            raw_topic = infer_topic(title + " " + content[:600], title)
            # 本地补位门禁：明确讲另一件事的帖子一律不补（防修仙局塞考研帖）。
            # 但主题精判失效（LLM 429/风控）时 topic_now=None，旧逻辑会把"明确属于
            # 某主题"的全拒掉 → 330 条语料全库拒收 → 素材 0 → 开局必死（2026-11-25 线上实锤）。
            # 放宽：判不出主题时不再拒收有主题的帖子，靠 q_hits/on_theme 排序贴合；
            # 仅当查询词与主题偏好全不沾边（q_hits 与 on_theme 双零）才拒。
            if topic_now is not None and raw_topic is not None and raw_topic != topic_now:
                continue
            if topic_now is None and raw_topic is None:
                row_key = local_key(r)
                if row_key[1] == 0 and row_key[2] == 0:
                    continue
            seen_raw.add(cid)
            tagged.append((r, "local_corpus"))
            local_added += 1
            valid_count += 1
        breakdown["local_corpus"] = local_added
        if local_added == 0 and len(scored) < top_k:
            errors.append("local_corpus: 本地语料库无匹配帖子")
        if local_added > 0:
            scored = _score_raw_candidates(
                tagged, intent, queries, min_chars=120, allow_off_topic=False,
                min_results=top_k, gap=gap, diagnostics=diagnostics,
                topic_hint=topic_now, strict_topic=True,
            )

    # 为什么过滤 fetched_items：这批帖子会进 package.backup，后续"给写手多帖"时
    # 写手是真的会读到它们的。备用池里混一条考研帖，修仙故事就串味了。
    def _topic_kept(raw: dict[str, Any]) -> bool:
        title = str(raw.get("title") or "")
        raw_topic = infer_topic(title + " " + str(raw.get("content") or "")[:600], title)
        if resolved_topic is not None:
            return raw_topic is None or raw_topic == resolved_topic
        return raw_topic is None

    fetched_items = [
        _raw_dict_to_item(
            raw,
            rank=float(raw.get("vote") or 0),
            signal=story_signal(str(raw.get("content") or ""), int(raw.get("vote") or 0)),
            source=src,
        )
        for raw, src in tagged[: max(fetch_count, len(tagged))]
        if _topic_kept(raw)
    ]

    if not scored:
        if "all_sources_empty: 未检索到符合质量条件的有效故事帖子" not in errors:
            errors.append("all_sources_empty: 未检索到符合质量条件的有效故事帖子")
        return fetched_items[:fetch_count], [], {
            "queries": queries,
            "resolved_topic": resolved_topic,
            "breakdown": breakdown,
            "degraded": (
                breakdown["live_cli"] == 0
                and breakdown["live_api"] == 0
                and breakdown["live_web"] == 0
            ),
            "errors": errors,
            "empty_retrieval": True,
            "gap_phase": gap.phase if gap is not None else None,
            "resolved_gap": gap,
            "scoring_shadow": diagnostics,
        }

    top_items = [
        _raw_dict_to_item(raw, rank=score, signal=sig, source=src)
        for score, raw, src, sig in scored[:top_k]
    ]
    return fetched_items[:fetch_count], top_items, {
        "queries": queries,
        "resolved_topic": resolved_topic,
        "breakdown": breakdown,
        "degraded": (
            breakdown["live_cli"] == 0
            and breakdown["live_api"] == 0
            and breakdown["live_web"] == 0
        ),
        "errors": errors,
        "empty_retrieval": False,
        "gap_phase": gap.phase if gap is not None else None,
        "resolved_gap": gap,
        "scoring_shadow": diagnostics,
    }


# ---- 开局新产物：Top1 原文 + 叙述式拆分 + 备用池 ---------------------------

def _digest_value(value: Any) -> str:
    """把三表投影里可能出现的 str/list/dict 统一成给提示词用的叙述文本。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            text = _digest_value(item)
            if text:
                parts.append(text)
        return "；".join(parts)
    if isinstance(value, dict):
        parts = []
        for key, item in value.items():
            text = _digest_value(item)
            if text:
                parts.append(f"{key}={text}")
        return "；".join(parts)
    return str(value).strip()


def _project_blueprint_for_search(
    intent: Intent,
    gap: NarrativeGap | None,
    tables: dict[str, Any] | None,
) -> dict[str, Any]:
    """把入口三表压成搜索层投影。

    实际生产里 StoryRun 保存入口三表；旧存档没有该字段时，用 Intent 与 NarrativeGap
    反推同一份投影，保证搜索 Agent 仍能统筹「想要什么 / 怎么讲 / 不能碰什么」。
    """
    source = tables if isinstance(tables, dict) else {}
    user = dict(source.get("user_facts") or {})
    derived = dict(source.get("derived") or {})
    locks = dict(source.get("locks") or {})
    gap_data = gap.model_dump(mode="json") if gap is not None else {}
    return {
        "story_wish": _digest_value(user.get("story_wish")) or intent.theme,
        "tone": _digest_value(user.get("tone")) or intent.tone,
        "vibe": _digest_value(user.get("vibe")) or intent.takeaway,
        "time_budget": _digest_value(user.get("time_budget")) or intent.duration_estimate,
        "avoid": _digest_value(user.get("avoid")),
        "mentioned": _digest_value(user.get("mentioned")),
        "genre": _digest_value(derived.get("genre")) or intent.genre,
        "story_engine": _digest_value(derived.get("story_engine")),
        "element_blacklist": _digest_value(derived.get("element_blacklist")),
        "retrieval_queries": (
            _digest_value(derived.get("retrieval_queries"))
            or "、".join(intent.keywords)
        ),
        "tone_directives": _digest_value(derived.get("tone_directives")),
        "immutable": _digest_value(locks.get("immutable")),
        "anchored": _digest_value(locks.get("anchored")),
        "evolvable": _digest_value(locks.get("evolvable")),
        "gap": gap_data,
    }


def _rule_based_source_digest(post: RawPostItem, *, gap: NarrativeGap | None = None) -> SourceDigest:
    """无 LLM 或 LLM 失败时的确定性拆分兜底，保证搜索 Agent 始终有结构化产物。"""
    content = post.content_text or ""
    paras = [p.strip() for p in _split_paragraphs(content) if p.strip()]
    if not paras:
        paras = [content.strip()] if content.strip() else []
    first = paras[0] if paras else ""
    mids = paras[1:7] if len(paras) > 1 else paras[:4]
    title = post.title or "这篇经历"

    summary = f"《{title}》以第一人称讲述：{first[:110]}" if first else f"《{title}》原文过短，暂无可拆分内容。"
    if gap is not None and gap.missing:
        summary += f" 当前缺口聚焦「{gap.missing}」。"

    outline = "；".join(f"第{i}段：{p[:70]}" for i, p in enumerate(mids[:6], 1))
    outline = outline or "原文没有清晰的中段发展，只有一句总起。"

    role_words = [
        "我", "她", "他", "老板", "同事", "朋友", "父母", "父亲", "母亲",
        "爸爸", "妈妈", "老师", "同学", "医生", "警察", "前任", "房东", "室友",
    ]
    found_roles = [w for w in role_words if w in content][:10]
    if found_roles:
        characters = (
            "叙述者为「我」；原文中可辨识的人物/身份包括："
            + "、".join(found_roles)
            + "。人物关系与诉求建议结合下方原文锚点继续辨认。"
        )
    else:
        characters = "原文以第一人称叙述为主，没有稳定人名；拼接时以「我」和对方角色承担冲突即可。"

    timeline = " → ".join(p[:36] for p in mids[:5]) or "原文事件推进过短，暂无明确时间线。"
    rewrite_points = "；".join(f"可改写动作{i}：{p[:50]}" for i, p in enumerate(mids[:4], 1))
    rewrite_points = rewrite_points or "原文太短，暂未提取出可直接改写的动作，建议直接围绕处境生成选项。"

    quote_paras = mids[:3] or paras[:3]
    anchors = [
        QuoteAnchor(paragraph_index=i, quote=p[:120], why="原文关键细节")
        for i, p in enumerate(quote_paras, 1)
        if p
    ]
    return SourceDigest(
        summary=summary,
        outline=outline,
        characters=characters,
        timeline=timeline,
        rewrite_points=rewrite_points,
        quote_anchors=anchors,
        mode="rule_based",
    )


_DIGEST_MEM_CACHE: dict[str, SourceDigest] = {}
_DEFAULT_DIGEST_CACHE_DB = DB_DIR / "digest_cache.db"


def _digest_cache_key(post: RawPostItem) -> str:
    content_id = (post.content_id or "").strip()
    if not content_id:
        return ""
    snippet_hash = hashlib.sha256((post.content_text or "")[:8000].encode("utf-8")).hexdigest()[:16]
    return f"{content_id}:{snippet_hash}"


def _read_digest_cache(cache_key: str, *, db_path: Path, use_mem: bool) -> SourceDigest | None:
    if not cache_key:
        return None
    if use_mem:
        cached = _DIGEST_MEM_CACHE.get(cache_key)
        if cached is not None:
            return cached.model_copy(deep=True)
    if not db_path.is_file():
        return None
    import sqlite3

    try:
        with sqlite3.connect(str(db_path), timeout=2.0) as conn:
            row = conn.execute(
                "SELECT payload_json FROM source_digests WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
        if not row:
            return None
        digest = SourceDigest.model_validate_json(row[0])
        if digest.mode != "llm":
            return None
        if use_mem:
            if len(_DIGEST_MEM_CACHE) > 512:
                _DIGEST_MEM_CACHE.clear()
            _DIGEST_MEM_CACHE[cache_key] = digest.model_copy(deep=True)
        return digest
    except Exception:  # noqa: BLE001 - 缓存读失败直接回退实时拆解
        return None


def _write_digest_cache(cache_key: str, digest: SourceDigest, *, db_path: Path, use_mem: bool) -> None:
    if not cache_key or digest.mode != "llm":
        return
    if use_mem:
        if len(_DIGEST_MEM_CACHE) > 512:
            _DIGEST_MEM_CACHE.clear()
        _DIGEST_MEM_CACHE[cache_key] = digest.model_copy(deep=True)
    import sqlite3

    try:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(str(db_path), timeout=2.0) as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS source_digests ("
                "cache_key TEXT PRIMARY KEY, "
                "payload_json TEXT NOT NULL, "
                "updated_at DATETIME DEFAULT CURRENT_TIMESTAMP"
                ")"
            )
            conn.execute(
                "INSERT OR REPLACE INTO source_digests (cache_key, payload_json, updated_at) "
                "VALUES (?, ?, CURRENT_TIMESTAMP)",
                (cache_key, digest.model_dump_json()),
            )
            conn.commit()
    except Exception:  # noqa: BLE001 - 缓存写失败不阻断主流程
        return


async def build_source_digest(
    post: RawPostItem,
    *,
    intent: Intent,
    gap: NarrativeGap | None = None,
    blueprint_tables: dict[str, Any] | None = None,
    llm: Any | None = None,
    cache_db_path: Path | None = None,
) -> SourceDigest:
    """在搜索 Agent 内对 Top1 原文做一次叙述式拆分；不改写原文、不写故事。"""
    context = _project_blueprint_for_search(intent, gap, blueprint_tables)
    paras = [p.strip() for p in _split_paragraphs(post.content_text or "") if p.strip()]

    if llm is None:
        try:
            from app.infrastructure.llm import LLMGateway

            llm = LLMGateway()
        except Exception as exc:  # pragma: no cover - 只在依赖缺失时触发
            logger.warning("build_source_digest 无法初始化 LLMGateway: %s", exc)
            llm = None

    use_cache = cache_db_path is not None
    if not use_cache and llm is not None:
        try:
            from app.infrastructure.llm import LLMGateway

            use_cache = isinstance(llm, LLMGateway)
        except Exception:  # pragma: no cover
            use_cache = False
    use_mem = cache_db_path is None
    eff_cache_db = cache_db_path or _DEFAULT_DIGEST_CACHE_DB
    cache_key = _digest_cache_key(post) if use_cache else ""

    if llm is not None and getattr(llm, "is_live", False) and callable(getattr(llm, "chat_json", None)):
        if cache_key:
            cached = _read_digest_cache(cache_key, db_path=eff_cache_db, use_mem=use_mem)
            if cached is not None:
                return cached
        system = (
            "你是真实经历素材的拆解助手，不是写手。只输出一个严格合法的 JSON 对象，不要 Markdown，"
            "不要解释。字段要求（保持精炼，控制篇幅）："
            "summary 一句话梗概（≤40字）；outline 段落大纲，每段一行「序号. 谁做了什么」（共3~5行）；"
            "characters 人物与关系（≤80字）；timeline 时间线与转折因果（≤80字）；"
            "rewrite_points 可改写素材点（≤80字）。"
            "quote_anchors 是最多 3 个对象的数组，每个对象含 paragraph_index / quote / why，quote 截取原文原句（≤60字）。"
            "只基于给定原文提取，不要补造事实，不要把原文洗成第二人称故事。"
        )
        user = "\n\n".join([
            "【三表在搜索层的投影】",
            "\n".join(f"{k}：{_digest_value(v)}" for k, v in context.items() if k != "gap"),
            "【当前叙事缺口】",
            _digest_value(context.get("gap")) or "无",
            "【待拆分原帖】",
            f"标题：{post.title}",
            f"作者：{post.author_name or '未知'}",
            f"正文（节选）：{(post.content_text or '')[:8000]}",
        ])
        try:
            data = await llm.chat_json(
                system,
                user,
                temperature=0.35,
                max_tokens=1200,
                required_keys=(
                    "summary", "outline", "characters", "timeline", "rewrite_points"
                ),
            )
            if isinstance(data, dict):
                fallback = _rule_based_source_digest(post, gap=gap)
                anchors: list[QuoteAnchor] = []
                raw_anchors = data.get("quote_anchors") or []
                if isinstance(raw_anchors, list):
                    max_idx = max(0, len(paras) - 1)
                    for item in raw_anchors[:4]:
                        if not isinstance(item, dict):
                            continue
                        try:
                            idx = int(item.get("paragraph_index") or 0)
                        except (TypeError, ValueError):
                            idx = 0
                        quote = _digest_value(item.get("quote"))[:240]
                        if not quote:
                            continue
                        anchors.append(QuoteAnchor(
                            paragraph_index=min(max(idx, 0), max_idx),
                            quote=quote,
                            why=_digest_value(item.get("why"))[:80],
                        ))
                result = SourceDigest(
                    summary=_digest_value(data.get("summary")) or fallback.summary,
                    outline=_digest_value(data.get("outline")) or fallback.outline,
                    characters=_digest_value(data.get("characters")) or fallback.characters,
                    timeline=_digest_value(data.get("timeline")) or fallback.timeline,
                    rewrite_points=_digest_value(data.get("rewrite_points")) or fallback.rewrite_points,
                    quote_anchors=anchors or fallback.quote_anchors,
                    mode="llm",
                )
                if cache_key:
                    _write_digest_cache(cache_key, result, db_path=eff_cache_db, use_mem=use_mem)
                return result
        except Exception as exc:
            logger.warning("build_source_digest LLM 拆分失败，回退规则拆分: %s", exc)

    return _rule_based_source_digest(post, gap=gap)


def assemble_opening_package(
    fetched: list[RawPostItem],
    top3: list[RawPostItem],
    base_meta: dict[str, Any],
    *,
    digest: SourceDigest | None,
    top_k_limit: int = 4,
) -> OpeningSearchPackage:
    """由「候选 + Top3 + 拆分稿」组装开局检索包；供 search_opening_package 与分步调用共用。"""
    if top3:
        top1 = top3[0]
        unscored_fallback = False
    elif fetched:
        top1 = fetched[0]
        unscored_fallback = True
    else:
        top1 = None
        unscored_fallback = False

    used_ids: set[str] = {top1.content_id} if top1 is not None and top1.content_id else set()
    backup: list[RawPostItem] = []
    for item in [*top3[1:], *fetched]:
        cid = item.content_id
        if cid and cid in used_ids:
            continue
        if cid:
            used_ids.add(cid)
        backup.append(item)
        if len(backup) >= top_k_limit:
            break

    meta = {
        **base_meta,
        "top1_content_id": top1.content_id if top1 is not None else "",
        "backup_count": len(backup),
        "digest_mode": digest.mode if digest is not None else None,
        "unscored_fallback": unscored_fallback,
    }
    return OpeningSearchPackage(top1=top1, digest=digest, backup=backup, meta=meta)


async def search_opening_package(
    intent: Intent,
    *,
    gap: NarrativeGap | None = None,
    fetch_count: int | None = None,
    top_k: int = 3,
    blueprint_tables: dict[str, Any] | None = None,
    llm: Any | None = None,
    gap_task: "asyncio.Task[NarrativeGap] | None" = None,
    topic_hint: str | None = None,
    topic_task: "asyncio.Task[str | None] | None" = None,
) -> OpeningSearchPackage:
    """开局检索新主入口：搜 5 篇 → 缺口打分 → 留 Top1 → 拆分 → 余下进备用池。

    `gap_task` 与检索并行：打分用精判缺口，拆分沿用同一缺口。
    `topic_hint` 是大模型开局判出的主题，透传给检索门禁，防止串味。
    """
    fetched, top3, base_meta = await search_initial_top3_posts(
        intent, fetch_count=fetch_count, top_k=top_k, gap=gap, gap_task=gap_task,
        topic_hint=topic_hint, topic_task=topic_task,
    )
    resolved_gap = base_meta.pop("resolved_gap", None)
    if not isinstance(resolved_gap, NarrativeGap):
        resolved_gap = gap

    if top3:
        top1 = top3[0]
    elif fetched:
        top1 = fetched[0]
    else:
        top1 = None

    digest = (
        await build_source_digest(
            top1,
            intent=intent,
            gap=resolved_gap,
            blueprint_tables=blueprint_tables,
            llm=llm,
        )
        if top1 is not None
        else None
    )

    return assemble_opening_package(fetched, top3, base_meta, digest=digest)


async def _search_sequel_posts(
    intent: Intent,
    queries: list[str],
    *,
    exclude_content_ids: set[str],
    fetch_count: int | None = None,
    gap: NarrativeGap | None = None,
    topic_hint: str | None = None,
    top_n: int = 1,
) -> tuple[list[RawPostItem], dict[str, Any]]:
    """按续集搜索词检索下一阶段故事候选，严格去重后返回前 top_n 篇。

    为什么要支持多篇：原来每章只补 1 篇，章节素材长期是 1→2→3 慢慢涨，
    写手能看到的真实细节太少。现在一次取 2 篇（仍同一主题、同一批检索结果，
    不额外增加搜索次数），由分支 Agent 逐篇评估适配度。

    `topic_hint` 沿用开局锁定的主题：后续每章都用它做同一把门禁，
    防止"开局是修仙、第三章突然喂进考研帖"这种跨章串味。
    """
    diagnostics: list[dict[str, Any]] = []
    clean_queries = [q.strip() for q in queries if q and q.strip()][:3]
    if not clean_queries:
        clean_queries = build_queries(intent.theme[:12] or "人生选择", infer_world(intent))[:2]

    settings = get_settings()
    # 为什么读配置：DYNAMIC_REFETCH_COUNT 以前也是死配置，分支每章补几篇写死在函数里。
    # 现在统一从配置取，调数量只改一个数字。
    if fetch_count is None:
        fetch_count = max(1, int(getattr(settings, "dynamic_refetch_count", 6)))
    breakdown = {"live_cli": 0, "live_api": 0, "live_web": 0, "local_corpus": 0}
    tagged: list[tuple[dict[str, Any], str]] = []
    seen_raw: set[str] = set(exclude_content_ids)

    if settings.enable_zhihu_cli:
        cli_items = await asyncio.to_thread(_search_cli, clean_queries, fetch_count)
        for it in cli_items:
            cid = str(it.get("id") or "")
            if cid and cid not in seen_raw:
                seen_raw.add(cid)
                tagged.append((it, "live_cli"))
        breakdown["live_cli"] = len(tagged)

    if len(tagged) < fetch_count:
        api_items = await _search_open_api(clean_queries, fetch_count - len(tagged))
        api_added = 0
        for it in api_items:
            cid = str(it.get("id") or "")
            if cid and cid not in seen_raw:
                seen_raw.add(cid)
                tagged.append((it, "live_api"))
                api_added += 1
        breakdown["live_api"] = api_added

    if settings.enable_web_fallback and len(tagged) < fetch_count:
        try:
            from app.infrastructure.zhihu_client import search_web_stories

            web_items = await asyncio.wait_for(
                asyncio.to_thread(search_web_stories, clean_queries, fetch_count - len(tagged)),
                timeout=10.0,
            )
        except asyncio.TimeoutError:
            logger.warning("web_fallback sequel search timeout (10s)")
            web_items = []
        except Exception:
            web_items = []
        web_added = 0
        for it in web_items:
            cid = str(it.get("id") or "")
            if cid and cid not in seen_raw:
                seen_raw.add(cid)
                tagged.append((it, "live_web"))
                web_added += 1
        breakdown["live_web"] = web_added

    if breakdown["live_cli"] or breakdown["live_api"] or breakdown["live_web"]:
        await asyncio.to_thread(
            _persist_live_materials, tagged, queries=clean_queries, theme=intent.theme
        )

    if len(tagged) < fetch_count:
        local = load_local_corpus()
        pack_words = " ".join(select_genre(intent).retrieval_words)
        topic_source = f"{intent.theme} {' '.join(intent.keywords)} {pack_words} {' '.join(clean_queries)}".strip()
        preferred_local = infer_preferred_themes(intent, clean_queries, None)
        topic_now = infer_topic(topic_source, intent.theme)
        query_topic_only = infer_topic(" ".join(clean_queries), " ".join(clean_queries))
        # 开局 LLM 定的主题优先，不让某章的检索词临时把主题带跑。
        sequel_topics = {topic_hint} if topic_hint else {t for t in (topic_now, query_topic_only) if t is not None}
        query_tokens = {
            t
            for t in re.findall(r"[\u4e00-\u9fa5A-Za-z0-9]{2,6}", " ".join(clean_queries))
            if t not in _STOP_TOKENS
        }

        def sequel_local_key(r: dict[str, Any]) -> tuple[int, int, int, int]:
            title = r.get("title", "") or ""
            content = r.get("content", "") or ""
            raw_topic = infer_topic(title + " " + content[:600], title)
            on_topic = 1 if (sequel_topics and raw_topic in sequel_topics) else 0
            q_hits = sum(1 for tok in query_tokens if tok in title or tok in content[:800])
            on_theme = 1 if (not preferred_local or r.get("theme") in preferred_local) else 0
            return (on_topic, q_hits, on_theme, int(r.get("vote") or 0))

        local_sorted = sorted(local, key=sequel_local_key, reverse=True)
        local_added = 0
        for r in local_sorted:
            if len(tagged) >= fetch_count:
                break
            cid = r["id"]
            if cid in seen_raw:
                continue
            if title_is_opinion(r.get("title", "")) or len(r.get("content", "")) < 150:
                continue
            # 有锁定主题时，明确讲另一件事的帖子连本地补位都不给进。
            # 为什么放在循环里：上面排序函数只负责打分，门禁要在真正取用时执行。
            if topic_hint:
                raw_topic = infer_topic(
                    str(r.get("title") or "") + " " + str(r.get("content") or "")[:600],
                    str(r.get("title") or ""),
                )
                if raw_topic is not None and raw_topic != topic_hint:
                    continue
            # 本地库兜底只取真正沾边/同话题的续集，禁止强塞明显跑题的帖子
            key_tuple = sequel_local_key(r)
            if key_tuple[0] == 0 and key_tuple[1] == 0 and (topic_now is not None or preferred_local):
                if key_tuple[2] == 0:
                    continue
            seen_raw.add(cid)
            tagged.append((r, "local_corpus"))
            local_added += 1
        breakdown["local_corpus"] = local_added

    scored = _score_raw_candidates(
        tagged,
        intent,
        clean_queries,
        exclude_ids=exclude_content_ids,
        min_chars=120,
        allow_off_topic=False,
        gap=gap,
        diagnostics=diagnostics,
        topic_hint=topic_hint,
    )
    if not scored:
        return [], {
            "queries": clean_queries,
            "breakdown": breakdown,
            "degraded": (
                breakdown["live_cli"] == 0
                and breakdown["live_api"] == 0
                and breakdown["live_web"] == 0
            ),
            "gap_phase": gap.phase if gap is not None else None,
            "scoring_shadow": diagnostics,
        }

    top_items = [
        _raw_dict_to_item(raw, rank=score, signal=sig, source=src)
        for score, raw, src, sig in scored[: max(1, top_n)]
    ]
    return top_items, {
        "queries": clean_queries,
        "breakdown": breakdown,
        "degraded": (
            breakdown["live_cli"] == 0
            and breakdown["live_api"] == 0
            and breakdown["live_web"] == 0
        ),
        "gap_phase": gap.phase if gap is not None else None,
        "scoring_shadow": diagnostics,
    }


async def search_sequel_top1_post(
    intent: Intent,
    queries: list[str],
    *,
    exclude_content_ids: set[str],
    fetch_count: int | None = None,
    gap: NarrativeGap | None = None,
    topic_hint: str | None = None,
) -> tuple[RawPostItem | None, dict[str, Any]]:
    """兼容旧调用方：只取最佳 1 篇。新链路请用 search_sequel_posts。"""
    items, meta = await _search_sequel_posts(
        intent, queries, exclude_content_ids=exclude_content_ids,
        fetch_count=fetch_count, gap=gap, topic_hint=topic_hint, top_n=1,
    )
    return (items[0] if items else None), meta


async def search_sequel_posts(
    intent: Intent,
    queries: list[str],
    *,
    exclude_content_ids: set[str],
    fetch_count: int | None = None,
    gap: NarrativeGap | None = None,
    topic_hint: str | None = None,
    top_n: int = 2,
) -> tuple[list[RawPostItem], dict[str, Any]]:
    """每章批量补素材（默认 2 篇），共用同一次检索与同一主题门禁。"""
    return await _search_sequel_posts(
        intent, queries, exclude_content_ids=exclude_content_ids,
        fetch_count=fetch_count, gap=gap, topic_hint=topic_hint, top_n=top_n,
    )

