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
import re
from pathlib import Path
from typing import Any

from ..config import BACKEND_DIR, REPO_ROOT, get_settings
from .models import (
    BodySlice,
    HeadSlice,
    Intent,
    MaterialPack,
    RetrievalDirective,
    SearchResult,
    StageKind,
)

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


def title_is_opinion(title: str) -> bool:
    return any(w in (title or "") for w in OPINION_TITLE_WORDS)


def body_is_story(text: str, world: str) -> bool:
    """现实世界要求第一人称亲历（真实度信号）；超现实放宽。"""
    if len(text) < 120:
        return False
    has_timeline = any(w in text for w in TIMELINE_WORDS)
    if world == "surreal":
        return has_timeline
    return "我" in text[:300] and has_timeline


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
    """三维打分：关键词相关性 + 故事性 + 赞同数加权（沿用现有系数）。"""
    return round(
        theme_bonus + kw_hits * 0.45 + story_signal(text, vote) * 2.0 + min(0.8, vote / 300), 3
    )


def build_queries(theme: str, world: str = "realistic") -> list[str]:
    """通用检索词模板；custom_queries 有值时优先用后者。"""
    if world == "surreal":
        suffixes = ["真实经历", "亲身经历", "离奇经历"]
    else:
        suffixes = ["后来怎么样了", "后的真实经历", "现在过得怎么样", "后悔吗"]
    return [f"{theme}{s}" for s in suffixes]


def infer_world(intent: Intent) -> str:
    return "horror" if intent.world == "surreal" else "real"


_THEME_HINTS = {
    "quit_job": ["辞", "裸辞", "离职", "工作", "上班", "大厂", "空窗", "面试", "老板", "运营", "裁员", "offer", "求职"],
    "startup": ["创业", "开店", "校园", "外卖", "合伙", "摆摊", "副业", "小店", "生意"],
    "kaoyan": ["考研", "二战", "上岸", "保研", "秋招", "复试", "大三", "大四", "研究生"],
    "relationship": ["分手", "恋爱", "结婚", "离婚", "对象", "感情", "相恋"],
    "horror": ["恐怖", "灵异", "悬疑", "诡异", "鬼", "惊悚", "凶", "都市传说"],
}


def infer_preferred_themes(intent: Intent, queries: list[str], last_choice: str | None) -> set[str]:
    """从意图关键词 + 检索词 + 上一步选择推断主题倾向（相关性加权，不是硬门禁）。"""
    text = " ".join(intent.keywords) + " " + intent.theme + " " + " ".join(queries) + " " + (last_choice or "")
    preferred: set[str] = set()
    for theme, words in _THEME_HINTS.items():
        if any(w in text for w in words):
            preferred.add(theme)
    return preferred


# ---- 本地预囤池加载 --------------------------------------------------------

def _candidate_corpus_files() -> list[Path]:
    files: list[Path] = []
    for base in (
        REPO_ROOT / "backend" / "material",
        REPO_ROOT / "data",
        REPO_ROOT.parent / "data",
        REPO_ROOT / "rensheng-demo" / "src" / "data" / "sources",
    ):
        if not base.exists():
            continue
        if base.is_dir():
            files.extend(sorted(base.glob("*.json")))
        else:
            files.append(base)
    return files


_RAW_CACHE: list[dict[str, Any]] | None = None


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


def load_local_corpus() -> list[dict[str, Any]]:
    global _RAW_CACHE
    if _RAW_CACHE is not None:
        return _RAW_CACHE
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for file in _candidate_corpus_files():
        if file.name.startswith("_"):
            continue
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(data, dict):
            data = data.get("items") or data.get("stories") or data.get("data") or []
        if not isinstance(data, list):
            continue
        for raw in data:
            if not isinstance(raw, dict):
                continue
            norm = _normalize_raw(raw)
            if norm and norm["id"] not in seen:
                seen.add(norm["id"])
                items.append(norm)
    _RAW_CACHE = items
    return items


# ---- 三级降级检索 ----------------------------------------------------------

def _search_cli(queries: list[str], count: int) -> list[dict[str, Any]]:
    """级别 1：知乎官方命令行工具（若本机可用）。"""
    import shutil
    import subprocess

    cli = None
    env_path = __import__("os").environ.get("ZHIHU_CLI", "").strip()
    if env_path and (Path(env_path).exists() or shutil.which(env_path)):
        cli = env_path
    cli = cli or shutil.which("zhihu-cli")
    if not cli:
        return []
    out: list[dict[str, Any]] = []
    for q in queries[:4]:
        try:
            result = subprocess.run(
                [cli, "search", "zhihu", "--query", q, "--count", str(count)],
                capture_output=True, text=True, encoding="utf-8", timeout=60,
            )
            data = json.loads(result.stdout)
            items = (data.get("Data") or {}).get("Items") or []
            for it in items:
                out.append({
                    "id": str(it.get("ContentID") or it.get("id") or ""),
                    "title": str(it.get("Title") or it.get("title") or ""),
                    "author": str(it.get("AuthorName") or it.get("author_name") or ""),
                    "url": str(it.get("Url") or it.get("url") or ""),
                    "content": str(it.get("ContentText") or it.get("content") or ""),
                    "vote": int(it.get("VoteCount") or 0),
                    "comment": int(it.get("CommentCount") or 0),
                })
        except Exception:
            continue
    return out


async def _search_open_api(queries: list[str], count: int) -> list[dict[str, Any]]:
    """级别 2：知乎开放平台 API（含 30001 限流退避重试）。"""
    import httpx

    settings = get_settings()
    if not settings.has_zhihu_api:
        return []
    out: list[dict[str, Any]] = []

    async def one(client: httpx.AsyncClient, q: str) -> list[dict[str, Any]]:
        for attempt in range(3):
            try:
                resp = await client.post(
                    settings.zhihu_search_url,
                    json={"query": q, "count": count},
                    headers={"Authorization": f"Bearer {settings.zhihu_access_secret}"},
                )
                payload = resp.json()
                if payload.get("code") == 30001:
                    await asyncio.sleep(1.5 * (attempt + 1))
                    continue
                data = payload.get("data") or {}
                items = data.get("items") or data.get("Items") or []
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
            except Exception:
                await asyncio.sleep(0.5 * (attempt + 1))
        return []

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            results = await asyncio.gather(*(one(client, q) for q in queries[:4]))
        for group in results:
            out.extend(group)
    except Exception:
        pass
    return out


# ---- 素材封装：原文 + 切片胶囊 --------------------------------------------

_FALLBACK_TEXT = (
    "辞职那天下午我走出写字楼，阳光有点刺眼。头两周睡到自然醒，第三周开始半夜惊醒翻看银行卡余额。"
    "后来每天改简历投递，第二个月连续参加十几场面试却接连碰壁，被问起空窗期时才体会到现实的压力。"
    "转折点出现在第三个月底，我干脆调整方向换了一家规模不大但业务扎实的小团队，先重新站稳脚跟。"
    "如今回头看，那段空窗反而让我清楚了什么才是自己真正想要的生活。"
)


def _split_paragraphs(text: str) -> list[str]:
    parts = re.split(r"\n+", text.strip())
    return [p.strip() for p in parts if len(p.strip()) >= 20]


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
    for idx, para in enumerate(paras[1:6], start=1):
        phase = round(0.15 + idx * 0.16, 2)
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
    breakdown = {"live_cli": 0, "live_api": 0, "local_corpus": 0, "fallback": 0}

    settings = get_settings()
    tagged: list[tuple[dict[str, Any], str]] = []  # (raw, source)

    # 级别 1：实时 CLI（每步都先试，宁可多搜）
    if settings.enable_zhihu_cli:
        cli_items = await asyncio.to_thread(_search_cli, queries, count)
        tagged.extend((it, "live_cli") for it in cli_items)
        breakdown["live_cli"] = len(cli_items)

    # 级别 2：开放平台 API（召回不足时补）
    if len(tagged) < count:
        api_items = await _search_open_api(queries, count - len(tagged))
        if api_items:
            tagged.extend((it, "live_api") for it in api_items)
            breakdown["live_api"] = len(api_items)

    # 级别 3：本地预囤池兜底（先按主题相关性排，再按赞同数）
    if len(tagged) < count:
        local = load_local_corpus()
        need = count - len(tagged)
        preferred_local = infer_preferred_themes(intent, queries, directive.last_choice_label)
        def local_key(r: dict[str, Any]) -> tuple[int, int]:
            on_theme = 1 if (not preferred_local or r.get("theme") in preferred_local) else 0
            return (on_theme, r.get("vote", 0))
        local_sorted = sorted(local, key=local_key, reverse=True)
        picked = [r for r in local_sorted if r["id"] not in excluded][:need]
        tagged.extend((r, "local_corpus") for r in picked)
        breakdown["local_corpus"] = len(picked)

    degraded = breakdown["live_cli"] == 0 and breakdown["live_api"] == 0

    # 四道过滤 + 去重 + 三维打分（来源随条目一路带下来，不再靠切片位置猜）
    preferred = infer_preferred_themes(intent, queries, directive.last_choice_label)
    tokens = set(re.findall(r"[\u4e00-\u9fa5A-Za-z0-9]{2,}", " ".join(queries) + " " + intent.theme))
    scored: list[tuple[float, dict[str, Any], str, float]] = []
    seen: set[str] = set(excluded)
    for raw, src in tagged:
        cid = raw.get("id", "")
        if not cid or cid in seen:
            continue
        seen.add(cid)
        title = raw.get("title", "")
        content = raw.get("content", "")
        if title_is_opinion(title):
            continue
        if len(content) < 200 or not body_is_story(content, world):
            continue
        kw_hits = sum(1 for t in tokens if t and t in content)
        # 主题相关性加权：命中的主题加分，明显跑题的重罚（相关性，不是一致性门禁）
        theme = raw.get("theme", "")
        theme_bonus = 2.5 if (not preferred or theme in preferred) else -1.5
        score = rank_score(content, raw.get("vote", 0), kw_hits, theme_bonus=theme_bonus)
        scored.append((score, raw, src, story_signal(content, raw.get("vote", 0))))

    if not scored:
        # 最后兜底：合成一条占位素材，保证故事不断流
        raw = {
            "id": f"fallback-{directive.node_id or 'root'}",
            "title": "一段真实的人生转向",
            "author": "知乎用户",
            "url": "",
            "content": _FALLBACK_TEXT,
            "vote": 0,
            "comment": 0,
        }
        scored.append((0.5, raw, "fallback", story_signal(_FALLBACK_TEXT, 0)))
        breakdown["fallback"] = 1

    scored.sort(key=lambda x: x[0], reverse=True)
    top = scored[: directive.count]

    excerpt_chars = 700 if directive.step_index == 0 else 500
    materials = [
        _make_capsules(raw, directive.node_id, score, signal, src, excerpt_chars)
        for score, raw, src, signal in top
    ]
    return SearchResult(
        materials=materials,
        queries=queries,
        degraded=degraded,
        breakdown=breakdown,
    )
