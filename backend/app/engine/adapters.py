"""
默认适配器（Adapters）：
1. LocalZhihuSourceRetriever (实现 StoryRetriever Protocol)：
   当尚未接入队友 D 的实时知乎开放平台检索服务时，默认读取仓库中 107 篇真实知乎亲历帖，
   严格执行「故事导向 query 改写」与「story_signal 故事性过滤（剔除说教文）」并返回 X 篇参考帖。
2. InMemoryStoryRepository (实现 StoryRepository Protocol)：
   当尚未挂载队友 C 的 PostgreSQL 仓储时，提供线程/协程安全的全内存条件更新与阶段锁实现。
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import re
import sys
import time
from pathlib import Path
from types import ModuleType
from typing import Any, Literal
from uuid import uuid4
import httpx

from app.config import BACKEND_DIR, EngineSettings, get_settings
from app.engine.protocols import (
    AskCardSchema,
    ContentType,
    OnboardingAnswerRecord,
    ProtagonistProfile,
    RetrievalContext,
    RetrievalResult,
    SearchPlan,
    StageSaveInput,
    StageSourceGroup,
    StoryFilter,
    StoryIntent,
    StoryRepository,
    StoryRunCreate,
    StoryRunEntity,
    StorySignal,
    StoryStageEntity,
    WorldState,
    ZhihuPostRef,
    post_ref_to_card,
    utc_now,
)

_FIRST_PERSON_RE = re.compile(r"(?:我|自己|当时|那年|那天|那会儿|亲身|经历)")
_TIMELINE_RE = re.compile(r"(?:第[一二三四五六七八九十\d]+[天周月年]|后来|结果|没想到|半年后|三个月|直到|终于)")
_ENDING_RE = re.compile(r"(?:入职|上岸|关门|终于|成功|顺利|定居|结束了|最后)")
_PREACHY_RE = re.compile(r"(?:首先|其次|综上|方法论|建议如下|一、|二、|该如何|是否可行)")


def _compute_story_signal(text: str, vote: int) -> StorySignal:
    has_fp = bool(_FIRST_PERSON_RE.search(text))
    has_tl = bool(_TIMELINE_RE.search(text))
    has_end = bool(_ENDING_RE.search(text))
    preachy_hits = len(_PREACHY_RE.findall(text[:300]))

    score = 0.25
    if has_fp:
        score += 0.28
    if has_tl:
        score += 0.25
    if has_end:
        score += 0.12
    if len(text) >= 240:
        score += 0.10
    if vote >= 20:
        score += 0.05
    score -= preachy_hits * 0.14
    score = round(min(1.0, max(0.0, score)), 3)
    return StorySignal(
        is_story=score >= 0.45 and has_fp,
        has_timeline=has_tl,
        has_ending=has_end,
        story_score=score,
    )


_HORROR_RE = re.compile(r"(?:恐怖|灵异|悬疑|诡异|怪谈|细思极恐|鬼故事|撞邪)")


def _get_retrieve_module() -> ModuleType:
    """加载上游 backend/retrieve.py 模块（无论工作目录是否在 backend/ 下均可导入）。"""
    if "retrieve" in sys.modules:
        return sys.modules["retrieve"]
    retrieve_path = BACKEND_DIR / "retrieve.py"
    spec = importlib.util.spec_from_file_location("retrieve", retrieve_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载上游 retrieve.py: {retrieve_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["retrieve"] = mod
    spec.loader.exec_module(mod)
    return mod


def _infer_retrieve_mode(ctx: RetrievalContext) -> Literal["real", "horror"]:
    if ctx.mode in ("real", "horror"):
        return ctx.mode
    text = f"{ctx.intent.situation} {' '.join(ctx.intent.extra_keywords)} {' '.join(ctx.custom_queries)}"
    return "horror" if _HORROR_RE.search(text) else "real"


def _extract_theme_for_retrieve(ctx: RetrievalContext) -> str:
    kws = [k.strip() for k in ctx.intent.extra_keywords if k and k.strip()]
    if kws:
        return kws[0][:12]
    sit = re.sub(r"^\d+\s*岁", "", ctx.intent.situation).strip()
    return (sit[:10] or ctx.intent.situation[:10] or "人生选择").strip()


def _build_aligned_queries(ctx: RetrievalContext, mode: Literal["real", "horror"]) -> list[str]:
    """
    对齐 retrieve.build_queries() 的故事导向 Query 改写原理：
    - 若 Agent 已基于当前剧情拟定 custom_queries，则直接使用（最多 4 条）；
    - 否则调用 retrieve.build_queries(theme, mode) 生成「后来怎么样了/真实经历/后悔吗」等标准故事 Query，
      并在存在 last_choice_label 时补充一条承接当前抉择的检索词。
    """
    if ctx.custom_queries:
        cleaned = [q.strip() for q in ctx.custom_queries if q and q.strip()]
        if cleaned:
            return cleaned[:4]

    rt = _get_retrieve_module()
    theme = _extract_theme_for_retrieve(ctx)
    queries = list(rt.build_queries(theme, mode))
    if ctx.last_choice_label:
        choice_q = f"{ctx.last_choice_label[:12].strip()} 后来怎么样了"
        if choice_q not in queries:
            queries.insert(0, choice_q)
    return queries[:4]


def _build_post_ref_from_raw(
    raw: dict[str, Any],
    *,
    mode: Literal["real", "horror"],
    tokens: set[str],
    min_content_length: int,
    base_bonus: float = 0.0,
    strict_retrieve_body: bool = True,
    retrieval_source: Literal["live_cli", "live_api", "local_corpus", "fallback"] = "local_corpus",
) -> ZhihuPostRef | None:
    """统一执行 retrieve.py 过滤原理（标题观点词过滤 + 正文叙事过滤）并转换为 ZhihuPostRef。"""
    rt = _get_retrieve_module()
    cid = str(raw.get("id") or raw.get("ContentID") or raw.get("content_id") or "").strip()
    if not cid:
        return None
    title = str(raw.get("title") or raw.get("Title") or "").replace(" - 知乎", "").strip()
    if rt.title_is_opinion(title):
        return None

    content = str(raw.get("content") or raw.get("ContentText") or raw.get("content_text") or "").replace("\r", "")
    if len(content) < min_content_length:
        return None

    vote = int(raw.get("vote") if raw.get("vote") is not None else (raw.get("VoteUpCount") or raw.get("vote_up") or 0))
    signal = _compute_story_signal(content, vote)
    passed_retrieve = bool(rt.body_is_story(content, mode))
    if strict_retrieve_body:
        if not passed_retrieve:
            return None
        if mode == "horror" and not signal.is_story:
            signal = StorySignal(
                is_story=True,
                has_timeline=signal.has_timeline or True,
                has_ending=signal.has_ending,
                story_score=max(0.55, signal.story_score),
            )
    else:
        if not passed_retrieve and (not signal.is_story or signal.story_score < 0.45):
            return None

    searchable = f"{title} {content[:500]}"
    kw_hits = sum(1 for tok in tokens if tok in searchable)
    rank_score = round(base_bonus + kw_hits * 0.45 + signal.story_score * 2.0 + min(0.8, vote / 300), 3)

    return ZhihuPostRef(
        content_id=cid,
        content_type=_normalize_content_type(raw.get("type") or raw.get("ContentType") or raw.get("content_type")),
        title=title,
        author_name=str(raw.get("author") or raw.get("AuthorName") or "知乎答主").strip() or "知乎答主",
        url=str(raw.get("url") or raw.get("Url") or "").strip(),
        content_text=content,
        top_comments=[],
        vote_up_count=vote,
        comment_count=int(
            raw.get("comment") if raw.get("comment") is not None else (raw.get("CommentCount") or raw.get("comment_count") or 0)
        ),
        rank_score=rank_score,
        story_signal=signal,
        retrieval_source=retrieval_source,
    )


def _count_retrieval_sources(posts: list[ZhihuPostRef]) -> dict[str, int]:
    counts = {
        "live_cli_count": 0,
        "live_api_count": 0,
        "local_corpus_count": 0,
        "fallback_synthetic_count": 0,
    }
    for p in posts:
        if p.retrieval_source == "live_cli":
            counts["live_cli_count"] += 1
        elif p.retrieval_source == "live_api":
            counts["live_api_count"] += 1
        elif p.retrieval_source == "fallback":
            counts["fallback_synthetic_count"] += 1
        else:
            counts["local_corpus_count"] += 1
    return counts


def _normalize_content_type(raw_type: str | None) -> ContentType:
    low = (raw_type or "").strip().lower()
    if low in ("answer", "article"):
        return low  # type: ignore[return-value]
    return "other"


class LocalZhihuSourceRetriever:
    """实现 StoryRetriever Protocol：支持加载真实本地知乎素材并执行故事性过滤。"""

    def __init__(
        self,
        sources_dir: Path | None = None,
        batch_size: int = 12,
        extra_sources_file: Path | None = None,
    ) -> None:
        settings: EngineSettings = get_settings()
        self.sources_dir = sources_dir or settings.sources_dir
        self.extra_sources_file = (
            extra_sources_file if extra_sources_file is not None else settings.extra_sources_file
        )
        self.batch_size = batch_size
        self._raw_cache: list[dict[str, Any]] | None = None

    @staticmethod
    def _normalize_raw_item(raw: dict[str, Any]) -> dict[str, Any] | None:
        cid = str(raw.get("id") or raw.get("content_id") or "").strip()
        content = str(raw.get("content") or raw.get("content_text") or "").replace("\r", "")
        if not cid or not content:
            return None
        title = str(raw.get("title") or "").replace(" - 知乎", "").strip()
        return {
            "id": cid,
            "type": raw.get("type") or raw.get("content_type") or "answer",
            "title": title,
            "author": str(raw.get("author") or "知乎答主").strip() or "知乎答主",
            "url": str(raw.get("url") or "").strip(),
            "content": content,
            "vote": int(raw.get("vote") if raw.get("vote") is not None else (raw.get("vote_up") or 0)),
            "comment": int(
                raw.get("comment") if raw.get("comment") is not None else (raw.get("comment_count") or 0)
            ),
            "theme": str(raw.get("theme") or raw.get("category") or "").strip(),
        }

    def _load_all_posts(self) -> list[dict[str, Any]]:
        if self._raw_cache is not None:
            return self._raw_cache
        items: list[dict[str, Any]] = []
        seen_ids: set[str] = set()

        def _ingest_list(data: Any) -> None:
            if not isinstance(data, list):
                return
            for raw in data:
                if not isinstance(raw, dict):
                    continue
                norm = self._normalize_raw_item(raw)
                if norm and norm["id"] not in seen_ids:
                    seen_ids.add(norm["id"])
                    items.append(norm)

        if self.sources_dir.exists():
            for file in sorted(self.sources_dir.glob("*.json")):
                if file.name.startswith("_"):
                    continue
                try:
                    _ingest_list(json.loads(file.read_text(encoding="utf-8")))
                except Exception:
                    continue

        if self.extra_sources_file and self.extra_sources_file.exists():
            try:
                _ingest_list(json.loads(self.extra_sources_file.read_text(encoding="utf-8")))
            except Exception:
                pass

        self._raw_cache = items
        return items

    @staticmethod
    def _build_queries(ctx: RetrievalContext) -> list[str]:
        return _build_aligned_queries(ctx, _infer_retrieve_mode(ctx))

    async def retrieve(self, ctx: RetrievalContext) -> RetrievalResult:
        all_raw = self._load_all_posts()
        excluded = set(ctx.exclude_content_ids)

        sit = ctx.intent.situation
        kws = [k for k in ctx.intent.extra_keywords if k]
        mode = _infer_retrieve_mode(ctx)
        queries = _build_aligned_queries(ctx, mode)
        plan = SearchPlan(
            stage_goal=f"围绕「{sit[:24]}」检索可切片的知乎亲历过程帖",
            queries=queries,
            prefer_types=["answer", "article"],
            story_filter=StoryFilter(
                require_first_person=(mode == "real"),
                require_timeline=True,
                min_content_length=200,
            ),
        )

        # 主题倾向推断（融合自定义补抓 Query 与当前剧情摘要）
        recent_summary = ctx.world_state.summary_so_far[-120:] if ctx.world_state.summary_so_far else ""
        text_query = f"{sit} {' '.join(kws)} {' '.join(queries)} {ctx.last_choice_label or ''} {recent_summary}"
        preferred_themes: set[str] = set()
        if any(w in text_query for w in ("辞", "工作", "上班", "大厂", "空窗", "面试", "老板", "运营")):
            preferred_themes.add("quit_job")
        if any(w in text_query for w in ("创业", "开店", "校园", "外卖", "合伙", "摆摊", "副业")):
            preferred_themes.add("startup")
        if any(w in text_query for w in ("考研", "二战", "上岸", "保研", "秋招", "复试", "大三", "大四")):
            preferred_themes.add("kaoyan")

        tokens = set(re.findall(r"[\u4e00-\u9fa5A-Za-z0-9]{2,}", text_query))

        scored: list[tuple[float, ZhihuPostRef]] = []
        for raw in all_raw:
            cid = str(raw.get("id") or "")
            if not cid or cid in excluded:
                continue
            theme = str(raw.get("theme") or "")
            theme_bonus = 2.5 if (not preferred_themes or theme in preferred_themes) else 0.0
            ref = _build_post_ref_from_raw(
                raw,
                mode=mode,
                tokens=tokens,
                min_content_length=plan.story_filter.min_content_length,
                base_bonus=theme_bonus,
                strict_retrieve_body=False,
            )
            if ref is not None:
                scored.append((ref.rank_score, ref))

        scored.sort(key=lambda item: item[0], reverse=True)
        selected = [item[1] for item in scored[: self.batch_size]]

        degraded = False
        if not selected:
            degraded = True
            if not excluded:
                selected = self._fallback_posts()

        return RetrievalResult(
            plan=plan,
            posts=selected,
            degraded=degraded,
            **_count_retrieval_sources(selected),
        )

    @staticmethod
    def _fallback_posts() -> list[ZhihuPostRef]:
        fallback_text = (
            "辞职那天下午我走出写字楼，阳光有点刺眼。头两周睡到自然醒，第三周开始半夜惊醒翻看银行卡余额。"
            "后来每天改简历投递，第二个月连续参加十几场面试却接连碰壁，被问起空窗期时才体会到现实的压力。"
            "转折点出现在第三个月底，我干脆调整方向换了一家规模不大但业务扎实的小团队，先重新站稳脚跟。"
        )
        return [
            ZhihuPostRef(
                content_id="fallback_post_1",
                content_type="answer",
                title="站在人生岔路口做出改变后的真实半年",
                author_name="看山旅人",
                url="https://www.zhihu.com",
                content_text=fallback_text,
                vote_up_count=42,
                rank_score=0.75,
                story_signal=StorySignal(
                    is_story=True,
                    has_timeline=True,
                    has_ending=True,
                    story_score=0.78,
                ),
                retrieval_source="fallback",
            )
        ]


class ZhihuOpenApiRetriever:
    """
    知乎数据开放平台在线检索器（实现 StoryRetriever Protocol）：
    - 当配置了 ZHIHU_ACCESS_SECRET 时，开局与局中动态补抓均现场调用知乎站内搜索 API；
    - 对每篇召回帖子执行故事性过滤（剔除纯说教贴）与 exclude_content_ids 去重；
    - 未配置密钥、上游限流或网络异常时，自动平滑回退/补足本地知乎亲历库。
    """

    def __init__(
        self,
        settings: EngineSettings | None = None,
        fallback: LocalZhihuSourceRetriever | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        batch_size: int | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.batch_size = batch_size or self.settings.initial_retrieve_count
        self.fallback = fallback or LocalZhihuSourceRetriever(
            sources_dir=self.settings.sources_dir,
            batch_size=self.batch_size,
            extra_sources_file=self.settings.extra_sources_file,
        )
        self._transport = transport

    async def _search_single_query(
        self, client: httpx.AsyncClient, query: str, count: int
    ) -> list[dict[str, Any]]:
        for attempt in range(3):
            headers = {
                "Authorization": f"Bearer {self.settings.zhihu_access_secret.strip()}",
                "X-Request-Timestamp": str(int(time.time())),
                "Content-Type": "application/json",
            }
            try:
                resp = await client.get(
                    self.settings.zhihu_search_url,
                    params={"Query": query, "Count": count},
                    headers=headers,
                )
                resp.raise_for_status()
                payload = resp.json()
                code = payload.get("Code")
                if code == 30001 and attempt < 2:
                    await asyncio.sleep(1.5 * (attempt + 1))
                    continue
                if code not in (0, None):
                    return []
                items = (payload.get("Data") or {}).get("Items") or []
                return [it for it in items if isinstance(it, dict)]
            except Exception:
                if attempt < 2:
                    await asyncio.sleep(0.5 * (attempt + 1))
                    continue
                return []
        return []

    async def retrieve(self, ctx: RetrievalContext) -> RetrievalResult:
        if not self.settings.has_zhihu_api:
            return await self.fallback.retrieve(ctx)

        mode = _infer_retrieve_mode(ctx)
        queries = _build_aligned_queries(ctx, mode)
        plan = SearchPlan(
            stage_goal=f"在线检索知乎亲历故事：{ctx.retrieval_reason or ctx.intent.situation[:24]}",
            queries=queries,
            prefer_types=["answer", "article"],
            story_filter=StoryFilter(
                require_first_person=(mode == "real"),
                require_timeline=True,
                min_content_length=200,
            ),
        )

        excluded = set(ctx.exclude_content_ids)
        target_count = (
            self.settings.dynamic_refetch_count
            if ctx.stage_index > 0 or ctx.custom_queries
            else self.batch_size
        )
        per_query = max(5, min(10, target_count))
        collected: dict[str, ZhihuPostRef] = {}

        client_kwargs: dict[str, Any] = {"timeout": 15.0}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport

        async with httpx.AsyncClient(**client_kwargs) as client:
            raw_batches = await asyncio.gather(
                *(self._search_single_query(client, q, per_query) for q in queries[:3]),
                return_exceptions=True,
            )

        tokens = set(re.findall(r"[\u4e00-\u9fa5A-Za-z0-9]{2,}", " ".join(queries)))
        for batch in raw_batches:
            if not isinstance(batch, list):
                continue
            for it in batch:
                cid = str(it.get("ContentID") or "").strip()
                if not cid or cid in excluded or cid in collected:
                    continue
                ref = _build_post_ref_from_raw(
                    it,
                    mode=mode,
                    tokens=tokens,
                    min_content_length=plan.story_filter.min_content_length,
                    base_bonus=2.0,
                    strict_retrieve_body=True,
                    retrieval_source="live_api",
                )
                if ref is not None:
                    collected[cid] = ref

        online_posts = sorted(collected.values(), key=lambda r: r.rank_score, reverse=True)[:target_count]

        # 若在线抓回数量不足，用本地库按相同 query 补齐剩余名额（绝不重复 exclude_content_ids）
        if len(online_posts) < max(3, target_count // 2):
            fallback_ctx = ctx.model_copy(
                update={"exclude_content_ids": list(excluded | {p.content_id for p in online_posts})}
            )
            fb_res = await self.fallback.retrieve(fallback_ctx)
            merged = (online_posts + fb_res.posts)[:target_count]
            return RetrievalResult(
                plan=plan,
                posts=merged,
                degraded=not bool(online_posts) and fb_res.degraded,
                **_count_retrieval_sources(merged),
            )

        return RetrievalResult(
            plan=plan,
            posts=online_posts,
            degraded=False,
            **_count_retrieval_sources(online_posts),
        )


class RetrievePipelineRetriever:
    """
    以 backend/retrieve.py 作为上游检索管道的统一实现（StoryRetriever Protocol）：
    1. 对齐 retrieve.py 的四步原理：
       build_queries() 故事导向改写 -> search() 调 zhihu-cli 搜索 ->
       title_is_opinion() 过滤观点文标题 -> body_is_story() 校验真实叙事性（跳过耗时直答分类）；
    2. 当本机未安装/未启用 zhihu-cli 或召回不足时，平滑衔接 ZhihuOpenApiRetriever -> LocalZhihuSourceRetriever。
    """

    def __init__(
        self,
        settings: EngineSettings | None = None,
        api_fallback: ZhihuOpenApiRetriever | None = None,
        local_fallback: LocalZhihuSourceRetriever | None = None,
        batch_size: int | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.batch_size = batch_size or self.settings.initial_retrieve_count
        self.local_fallback = local_fallback or LocalZhihuSourceRetriever(
            sources_dir=self.settings.sources_dir,
            batch_size=self.batch_size,
            extra_sources_file=self.settings.extra_sources_file,
        )
        self.api_fallback = api_fallback or ZhihuOpenApiRetriever(
            settings=self.settings,
            fallback=self.local_fallback,
            batch_size=self.batch_size,
        )

    async def retrieve(self, ctx: RetrievalContext) -> RetrievalResult:
        rt = _get_retrieve_module()
        mode = _infer_retrieve_mode(ctx)
        queries = _build_aligned_queries(ctx, mode)
        plan = SearchPlan(
            stage_goal=f"经 retrieve.py 上游管道检索知乎故事（mode={mode}）：{ctx.retrieval_reason or ctx.intent.situation[:20]}",
            queries=queries,
            prefer_types=["answer", "article"],
            story_filter=StoryFilter(
                require_first_person=(mode == "real"),
                require_timeline=True,
                min_content_length=200,
            ),
        )

        target_count = (
            self.settings.dynamic_refetch_count
            if ctx.stage_index > 0 or ctx.custom_queries
            else self.batch_size
        )
        excluded = set(ctx.exclude_content_ids)
        cli_posts: list[ZhihuPostRef] = []

        if self.settings.enable_zhihu_cli and rt._active_cli():
            per_query = max(4, min(8, target_count))
            try:
                raw_res = await asyncio.to_thread(
                    rt.retrieve_stories,
                    queries[:3],
                    mode=mode,
                    count_per_query=per_query,
                    exclude_ids=excluded,
                    classify=False,
                )
            except Exception:
                raw_res = {"posts": []}

            tokens = set(re.findall(r"[\u4e00-\u9fa5A-Za-z0-9]{2,}", " ".join(queries)))
            seen_ids: set[str] = set()
            for item in raw_res.get("posts") or []:
                cid = str(item.get("id") or "").strip()
                if not cid or cid in excluded or cid in seen_ids:
                    continue
                ref = _build_post_ref_from_raw(
                    item,
                    mode=mode,
                    tokens=tokens,
                    min_content_length=plan.story_filter.min_content_length,
                    base_bonus=2.5,
                    strict_retrieve_body=True,
                    retrieval_source="live_cli",
                )
                if ref is not None:
                    seen_ids.add(cid)
                    cli_posts.append(ref)

            cli_posts.sort(key=lambda r: r.rank_score, reverse=True)
            cli_posts = cli_posts[:target_count]

        if len(cli_posts) >= max(3, target_count // 2):
            return RetrievalResult(
                plan=plan,
                posts=cli_posts,
                degraded=False,
                **_count_retrieval_sources(cli_posts),
            )

        # CLI 不可用或条数不足时，按优先级衔接开放平台 API 或本地语料池补足
        rem_ctx = ctx.model_copy(
            update={"exclude_content_ids": list(excluded | {p.content_id for p in cli_posts})}
        )
        downstream = self.api_fallback if self.settings.has_zhihu_api else self.local_fallback
        fb_res = await downstream.retrieve(rem_ctx)
        merged = (cli_posts + fb_res.posts)[:target_count]
        return RetrievalResult(
            plan=plan,
            posts=merged,
            degraded=not bool(cli_posts) and fb_res.degraded,
            **_count_retrieval_sources(merged),
        )


class InMemoryStoryRepository:
    """实现 StoryRepository Protocol：供后端 E 独立运行、测试及与后端 C 对接过渡。"""

    def __init__(self) -> None:
        self._runs: dict[str, StoryRunEntity] = {}
        self._stages: dict[tuple[str, int], StoryStageEntity] = {}
        self._locks: dict[tuple[str, int], tuple[str, float]] = {}
        self._sources: dict[str, list[tuple[int, ZhihuPostRef]]] = {}
        self._seen_source_keys: set[tuple[str, str]] = set()

    async def create_run(self, data: StoryRunCreate) -> StoryRunEntity:
        run_id = uuid4().hex
        now = utc_now()
        entity = StoryRunEntity(
            run_id=run_id,
            user_id=data.user_id,
            anon_token=data.anon_token,
            entry_mode=data.entry_mode,
            title=data.title,
            status=data.status,
            current_stage=0,
            total_stages=data.total_stages,
            next_card=data.next_card,
            intent=data.intent,
            created_at=now,
            updated_at=now,
        )
        self._runs[run_id] = entity
        return entity

    async def get_run(self, run_id: str) -> StoryRunEntity | None:
        return self._runs.get(run_id)

    async def list_user_runs(
        self,
        user_id: str | None,
        anon_token: str | None,
        status: str | None,
        limit: int,
        offset: int,
    ) -> tuple[int, list[StoryRunEntity]]:
        in_progress_set = {"onboarding", "intent_ready", "opening_ready", "running", "ending_ready"}
        matched: list[StoryRunEntity] = []
        for r in self._runs.values():
            owner_ok = (user_id and r.user_id == user_id) or (
                not user_id and anon_token and r.anon_token == anon_token
            )
            if not owner_ok:
                continue
            if status == "in_progress" and r.status not in in_progress_set:
                continue
            elif status and status != "in_progress" and r.status != status:
                continue
            matched.append(r)
        matched.sort(key=lambda x: x.updated_at, reverse=True)
        return len(matched), matched[offset : offset + limit]

    async def claim_anon_runs(self, anon_token: str, user_id: str) -> int:
        count = 0
        for r in self._runs.values():
            if r.anon_token == anon_token and r.user_id is None:
                r.user_id = user_id
                r.anon_token = None
                r.updated_at = utc_now()
                count += 1
        return count

    async def get_onboarding_answer(
        self, run_id: str, card_id: str
    ) -> OnboardingAnswerRecord | None:
        run = self._runs.get(run_id)
        if not run:
            return None
        for rec in run.onboarding_answers:
            if rec.card_id == card_id:
                return rec
        return None

    async def save_onboarding_answer(
        self,
        run_id: str,
        record: OnboardingAnswerRecord,
        next_card: AskCardSchema | None,
        intent: StoryIntent | None,
    ) -> StoryRunEntity | None:
        run = self._runs.get(run_id)
        if not run or run.status != "onboarding":
            return None
        if not run.next_card or run.next_card.card_id != record.card_id:
            return None
        run.onboarding_answers.append(record)
        run.next_card = next_card
        if intent is not None:
            run.intent = intent
            run.status = "intent_ready"
        run.updated_at = utc_now()
        return run

    async def acquire_stage_lock(
        self, run_id: str, stage_index: int, ttl_seconds: int = 180
    ) -> str | None:
        import time

        key = (run_id, stage_index)
        now_ts = time.time()
        existing = self._locks.get(key)
        if existing and existing[1] > now_ts:
            return None
        token = uuid4().hex
        self._locks[key] = (token, now_ts + ttl_seconds)
        return token

    async def release_stage_lock(
        self, run_id: str, stage_index: int, lock_token: str
    ) -> None:
        key = (run_id, stage_index)
        existing = self._locks.get(key)
        if existing and existing[0] == lock_token:
            self._locks.pop(key, None)

    def _valid_lock(self, run_id: str, stage_index: int, lock_token: str) -> bool:
        import time

        existing = self._locks.get((run_id, stage_index))
        return bool(existing and existing[0] == lock_token and existing[1] > time.time())

    async def save_opening(
        self,
        run_id: str,
        lock_token: str,
        title: str,
        opening_text: str,
        kan_shan_greeting: str,
        is_regenerate: bool,
        protagonist: ProtagonistProfile | None = None,
    ) -> bool:
        run = self._runs.get(run_id)
        if not run or not self._valid_lock(run_id, 0, lock_token):
            return False
        if run.status not in ("intent_ready", "opening_ready"):
            return False

        run.title = title
        run.opening_text = opening_text
        run.kan_shan_greeting = kan_shan_greeting
        if is_regenerate:
            run.regenerate_count += 1
        # 主角一旦固化（或传入 None 时）严格保持原值，绝不重抽覆写
        if protagonist is not None and run.world_state.protagonist is None:
            run.world_state.protagonist = protagonist
        run.status = "opening_ready"
        run.updated_at = utc_now()
        return True

    async def confirm_opening(self, run_id: str) -> StoryRunEntity | None:
        import time

        run = self._runs.get(run_id)
        if not run or run.status != "opening_ready":
            return None
        existing = self._locks.get((run_id, 0))
        if existing and existing[1] > time.time():
            return None
        run.status = "running"
        run.current_stage = 1
        run.updated_at = utc_now()
        return run

    async def list_stages(self, run_id: str) -> list[StoryStageEntity]:
        run = self._runs.get(run_id)
        if not run:
            return []
        stages = [
            st
            for (rid, idx), st in self._stages.items()
            if rid == run_id and 1 <= idx <= run.total_stages and st.stage_status != "generating"
        ]
        stages.sort(key=lambda s: s.stage_index)
        return stages

    async def get_stage_detail(
        self, run_id: str, stage_index: int
    ) -> StoryStageEntity | None:
        st = self._stages.get((run_id, stage_index))
        if not st or st.stage_status == "generating":
            return None
        return st

    async def save_stage_result(
        self,
        stage: StageSaveInput,
        lock_token: str,
        sources: list[ZhihuPostRef],
    ) -> bool:
        if not self._valid_lock(stage.run_id, stage.stage_index, lock_token):
            return False
        now = utc_now()
        entity = StoryStageEntity(
            run_id=stage.run_id,
            stage_index=stage.stage_index,
            stage_status="ready",
            search_plan=stage.search_plan,
            narrative_text=stage.narrative_text,
            kan_shan_comment=stage.kan_shan_comment,
            allow_custom_input=stage.allow_custom_input,
            choices=stage.choices,
            created_at=now,
            updated_at=now,
        )
        self._stages[(stage.run_id, stage.stage_index)] = entity
        for src in sources:
            uniq = (stage.run_id, src.content_id)
            if uniq not in self._seen_source_keys:
                self._seen_source_keys.add(uniq)
                self._sources.setdefault(stage.run_id, []).append((stage.stage_index, src))
        return True

    async def record_choice(
        self,
        run_id: str,
        stage_index: int,
        choice_id: str,
        label: str,
        custom_text: str | None,
        next_world_state: WorldState,
        next_status: str,
        next_current_stage: int,
    ) -> bool:
        run = self._runs.get(run_id)
        st = self._stages.get((run_id, stage_index))
        if not run or not st:
            return False
        if st.stage_status != "ready" or run.status != "running" or run.current_stage != stage_index:
            return False

        st.stage_status = "chosen"
        st.chosen_choice_id = choice_id
        st.chosen_label = label
        st.custom_text = custom_text
        st.updated_at = utc_now()

        run.world_state = next_world_state
        run.status = next_status  # type: ignore[assignment]
        run.current_stage = next_current_stage
        run.updated_at = utc_now()
        return True

    async def save_ending(
        self,
        run_id: str,
        lock_token: str,
        ending_text: str,
        kan_shan_closing: str,
    ) -> bool:
        run = self._runs.get(run_id)
        if not run or not self._valid_lock(run_id, 99, lock_token):
            return False
        if run.status != "ending_ready":
            return False
        run.ending_text = ending_text
        run.kan_shan_closing = kan_shan_closing
        run.status = "completed"
        run.updated_at = utc_now()
        return True

    async def list_used_content_ids(self, run_id: str) -> list[str]:
        return [ref.content_id for _, ref in self._sources.get(run_id, [])]

    async def get_run_sources(self, run_id: str) -> list[StageSourceGroup]:
        stages = await self.list_stages(run_id)
        label_by_stage = {st.stage_index: st.chosen_label for st in stages}

        grouped: dict[int, list[ZhihuPostRef]] = {}
        for st_idx, ref in self._sources.get(run_id, []):
            grouped.setdefault(st_idx, []).append(ref)

        groups: list[StageSourceGroup] = []
        for st_idx in sorted(grouped.keys()):
            groups.append(
                StageSourceGroup(
                    stage_index=st_idx,
                    chosen_label=label_by_stage.get(st_idx),
                    posts=[post_ref_to_card(ref) for ref in grouped[st_idx]],
                )
            )
        return groups
