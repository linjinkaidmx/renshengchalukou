"""主 Agent 中枢：唯一持有全局状态，只调度、不执笔。

现行主链路：
1. 入口三表 -> GapAgent 用一次 LLM 填「当前缺什么」(NarrativeGap)
2. 搜索 Agent 上网搜真实原帖、打分选 Top1、拆成叙述式拆分稿 (SourceDigest)
3. 主 Agent 把拆分稿转交拼接 Agent (StoryComposeAgent) 写首幕、定收束、出 2~3 选项
4. 主 Agent 落库并展示给用户；用户读本节时后台为每分支重新搜+拆+写整章（预生成）
5. 用户选定 -> 主 Agent 取预生成的对应整章展示 -> 循环到结局
主 Agent 自己不搜、不写正文：写故事在 StoryComposeAgent / ContinuationWriterAgent。
下方 prepare_openings / confirm_opening_stream 是旧「三开头定基文」链路，FAST_OPEN=false 时可切回。
"""

from __future__ import annotations

import asyncio
from collections.abc import Collection
from datetime import timezone
import inspect
import logging
import os
import re
import time
import uuid
from typing import Any, AsyncIterator, Callable

from ..config import get_settings
from .appearance_agent import AppearanceAgent
from .archive_metadata import opening_title
from .character_registry import CharacterRegistry
from .compose_agent import _de_ai, _split_pages, completed_stream_pages
from .pipeline.story_compose_agent import StoryComposeAgent
from .genre_prompts import select_genre
from .llm_gateway import LLMGateway, normalize_narrative_paragraphs
from .minigame_context import (
    build_dino_runner_config,
    build_evidence_desk_config,
    build_memory_sequence_config,
)
from .minigame_registry import get_minigame_preset
from .minigame_scheduler import should_attach_minigame
from image_assets.style_family import family_for

from .models import (
    AppearanceProfile,
    BudgetPlan,
    Choice,
    EventRecord,
    Intent,
    MiniGameConfig,
    NarrativeGap,
    PersonRecord,
    StageKind,
    StoryNode,
    SourceDigest,
    SpeechSegment,
    StoryRun,
    StoryTree,
    TimelineRecord,
    utc_now,
)
from .speech_segments import (
    attribute_speech_segments_with_llm,
    backfill_ledger_person_genders,
    build_speech_segments,
    ensure_story_voice_bindings,
    infer_person_gender,
    reconcile_ledger_names_with_narrative,
    sync_segment_speakers_to_ledger,
)
from .tts_service import TTSService
from .protagonist_name import (
    _FEMALE_CHAR_NAMES,
    _MALE_CHAR_NAMES,
    _NAMES,
    ensure_ledger_persons_named,
    is_placeholder_character_name,
    pick_protagonist_name,
)
from .source_trace import source_card, unverified_source
from .pipeline.topic_agent import TopicInferAgent
from .pipeline.visual_bible_agent import VisualBibleAgent
from .pipeline.visual_plan_agent import (
    VisualPlanAgent,
    compose_scene_prompt,
    sanitize_scene_clause,
    strip_scene_marks,
)
from .pipeline import (
    BranchGapAgent,
    BranchPoint,
    BranchRetrievalAgent,
    BranchRetrievalDecision,
    CandidateChoiceSpec,
    GapAgent,
    ContinuityContext,
    ContinuationWriterAgent,
    GuideChatAgent,
    LedgerDelta,
    LedgerUpdaterAgent,
    OpeningCandidate,
    OpeningSelectorAgent,
    PolishAgent,
    ProtagonistExtractorAgent,
    ProtagonistPrototype,
    RawPostItem,
    RewriteAgent,
    SequelQueryAgent,
    StoryBlueprint,
    StoryCompletenessTool,
    StoryValidatorAgent,
    TimelineEventRecord,
    TurningPointCatcherAgent,
)
from .search_agent import (
    assemble_opening_package,
    build_source_digest,
    search_initial_top3_posts,
    search_sequel_top1_post,
)

logger = logging.getLogger("app.core.main")

_TREE_WINDOW = 1
DEFAULT_MAX_SEQUEL_ROUNDS = 4
_PREFETCH_CONCURRENCY = 3


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


class MainAgent:
    """主 Agent：无 Web 框架依赖，持有全局状态并串联各无状态子 Agent。"""

    def __init__(
        self,
        *,
        llm: LLMGateway | None = None,
        max_sequel_rounds: int = DEFAULT_MAX_SEQUEL_ROUNDS,
        enable_prefetch: bool | None = None,
        on_run_mutated: Callable[[StoryRun], Any] | None = None,
        image_gen=None,
        music_service=None,
    ) -> None:
        resolved_llm = llm if llm is not None else LLMGateway()
        self.llm = resolved_llm
        self.max_sequel_rounds = max(1, max_sequel_rounds)
        self._on_run_mutated = on_run_mutated
        if enable_prefetch is None:
            # 2026-11-25 成本决策：默认关闭分支预取——此前每个玩家步把 3 个
            # 选项分支的整章正文+配套调用全部预生成，玩家只走 1 条，2/3 纯浪费
            # （运行期 token ~66%）。玩家选定后走 _build_child_node 按需现场生成，
            # 代价是点击后等待十几秒。要恢复秒开设 V2_ENABLE_PREFETCH=true。
            env_flag = os.getenv("V2_ENABLE_PREFETCH", "false").strip().lower()
            self.enable_prefetch = env_flag in ("1", "true", "yes")
        else:
            self.enable_prefetch = bool(enable_prefetch)

        self.opening_selector = OpeningSelectorAgent(resolved_llm)
        self.turning_point_agent = TurningPointCatcherAgent(resolved_llm)
        self.completeness_tool = StoryCompletenessTool(resolved_llm)
        self.sequel_query_agent = SequelQueryAgent(resolved_llm)
        self.protagonist_agent = ProtagonistExtractorAgent(resolved_llm)
        self.rewrite_agent = RewriteAgent(resolved_llm)
        self.polish_agent = PolishAgent(resolved_llm)
        self.validator_agent = StoryValidatorAgent(resolved_llm)
        self.continuation_agent = ContinuationWriterAgent(resolved_llm, validator=self.validator_agent)
        self.compose_agent = StoryComposeAgent(resolved_llm)
        self.branch_retrieval_agent = BranchRetrievalAgent(resolved_llm)
        self.branch_gap_agent = BranchGapAgent(resolved_llm)
        # GapAgent / TopicInferAgent / VisualBibleAgent 显式共享主 Agent 的实时网关实例
        self.gap_agent = GapAgent(resolved_llm)
        # 开局主题判定：只问一次大模型，结果锁进 StoryRun.resolved_topic。
        self.topic_agent = TopicInferAgent(resolved_llm)
        # 画风定稿：开局问一次，整局锁定；失败走预设模板，不依赖大模型可用性。
        self.visual_bible_agent = VisualBibleAgent(resolved_llm)
        # 分镜拆镜头是纯规则，不占大模型调用；只在初始化时挂一个空壳即可。
        self.visual_plan_agent = VisualPlanAgent(resolved_llm)
        self.ledger_updater = LedgerUpdaterAgent(resolved_llm)
        self.guide_chat_agent = GuideChatAgent(resolved_llm)
        self.appearance_agent = AppearanceAgent(resolved_llm)

        # (run_id, parent_node_id, choice_id) -> 后台 N=1 预生成任务
        self._prefetch_tasks: dict[tuple[str, str, str], asyncio.Task[StoryNode]] = {}
        # 缺口派生协调任务：先读故事派生每选项缺口，再创建各分支预生成 worker
        self._prefetch_orchestrators: list[asyncio.Task[None]] = []
        self._prefetch_semaphore = asyncio.Semaphore(_PREFETCH_CONCURRENCY)
        # run_id -> 异步写锁，序列化选择、回退与后台预生成写树/落盘
        self._run_locks: dict[str, asyncio.Lock] = {}
        self._navigation_locks: dict[str, asyncio.Lock] = {}
        self._choice_requests: dict[tuple[str, str], asyncio.Task[StoryNode]] = {}
        self._branch_drafts: dict[tuple[str, str, str], dict[str, Any]] = {}
        self._opening_active: set[str] = set()
        # 生图器（可选，注入 StoryAssetGenerator；未配置则跳过节点配图）
        self._image_gen = image_gen
        self._node_assets: dict[str, dict] = {}   # node_id -> {background, portraits}
        # 曲库管理员（可选，注入 MusicService；未配置或曲库为空则整幕静默，不影响叙事）
        self._music = music_service
        self._image_tasks: dict[tuple[str, str], asyncio.Task[None]] = {}
        self._branch_bg_tasks: dict[tuple[str, str, str], asyncio.Task[None]] = {}

    def run_lock(self, run_id: str) -> asyncio.Lock:
        lock = self._run_locks.get(run_id)
        if lock is None:
            lock = asyncio.Lock()
            self._run_locks[run_id] = lock
        return lock

    def has_active_prefetch(self, run_id: str) -> bool:
        return run_id in self._opening_active or any(
            r_id == run_id and not task.done()
            for (r_id, _p_id, _c_id), task in self._prefetch_tasks.items()
        ) or any(r_id == run_id and not task.done()
                 for (r_id, _request_id), task in self._choice_requests.items())

    @staticmethod
    def _effective_choice_id(choice_id: str | None, custom_choice: str | None, request_id: str | None) -> str:
        if custom_choice:
            return "custom_" + (uuid.uuid5(uuid.NAMESPACE_URL, request_id).hex[:16]
                                if request_id else uuid.uuid4().hex[:10])
        return choice_id or ""

    def _branch_draft(self, run_id: str, node_id: str, choice_id: str) -> dict[str, Any]:
        key = (run_id, node_id, choice_id)
        if key not in self._branch_drafts:
            # Limit inactive draft memory without evicting a worker's in-use state.
            if len(self._branch_drafts) >= 256:
                for old in list(self._branch_drafts):
                    if old not in self._prefetch_tasks and not self.has_active_prefetch(old[0]):
                        self._branch_drafts.pop(old, None)
                        if len(self._branch_drafts) < 256:
                            break
            self._branch_drafts[key] = {"stage": "planning", "pages": []}
        return self._branch_drafts[key]

    def generation_state(self, run: StoryRun, node_id: str, choice_id: str | None,
                         custom_choice: str | None, request_id: str) -> dict[str, Any]:
        effective = self._effective_choice_id(choice_id, custom_choice, request_id)
        draft = self._branch_drafts.get((run.run_id, node_id, effective), {})
        if run.tree.current_node_id != node_id:
            return {"stage": "committing", "pages": []}
        pending = run.pending_choice
        if pending and pending.get("request_id") != request_id:
            return {"stage": "waiting", "pages": []}
        return {"stage": draft.get("stage", "planning"),
                "pages": list(draft.get("pages") or [])}

    async def _checkpoint_choice(self, run: StoryRun, request_id: str) -> None:
        pending = run.pending_choice
        if not pending or pending.get("request_id") != request_id:
            return
        key = (run.run_id, pending["node_id"], pending["effective_choice_id"])
        draft = self._branch_drafts.get(key, {})
        snapshot = {k: draft[k] for k in ("pages", "plan", "body_complete") if k in draft}
        decision = draft.get("decision")
        if decision is not None:
            snapshot["decision"] = decision.model_dump(mode="json")
        if snapshot == pending.get("draft"):
            return
        async with self.run_lock(run.run_id):
            if run.pending_choice and run.pending_choice.get("request_id") == request_id:
                run.pending_choice["draft"] = snapshot
                await self._persist_run(run)

    async def _checkpoint_loop(self, run: StoryRun, request_id: str, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=1)
                return
            except TimeoutError:
                pass
            try:
                await self._checkpoint_choice(run, request_id)
            except Exception:
                logger.exception("分支草稿检查点写入失败")

    async def _persist_run(self, run: StoryRun) -> None:
        if self._on_run_mutated is None:
            return
        res = self._on_run_mutated(run)
        if inspect.isawaitable(res):
            await res

    @staticmethod
    def _mark_entered_node(run: StoryRun, node_id: str) -> None:
        if node_id:
            run.last_played_at = utc_now()
            if node_id not in run.entered_node_ids:
                run.entered_node_ids.append(node_id)

    # ---------------- 建局 / Intent ----------------

    def create_run(
        self,
        intent: Intent,
        *,
        entry_mode: str = "guided",
        user_id: str | None = None,
        anon_token: str | None = None,
        enable_minigames: bool = False,
        narrative_gap: NarrativeGap | None = None,
        blueprint_tables: dict[str, Any] | None = None,
    ) -> StoryRun:
        run_id = _new_id("run")
        resolved_genre = select_genre(intent).genre_id
        normalized_intent = intent.model_copy(update={"genre": resolved_genre})
        budget = BudgetPlan.from_duration(normalized_intent.duration_estimate)
        run = StoryRun(
            run_id=run_id,
            entry_mode=entry_mode,
            user_id=user_id,
            anon_token=anon_token,
            title=normalized_intent.theme[:24] or "一段人生岔路口",
            last_played_at=utc_now(),
            intent=normalized_intent,
            narrative_gap=narrative_gap,
            blueprint_tables=blueprint_tables,
            budget=budget,
            status="opening",
            enable_minigames=enable_minigames,
        )
        run.tree = StoryTree(run_id=run_id, depth_limit=_TREE_WINDOW)
        return run

    async def derive_gap(self, blueprint_tables: dict[str, Any] | None) -> NarrativeGap | None:
        """主 Agent 用缺口 Agent 读三表填「当前缺什么」；无三表或全空时返回 None。"""
        if not isinstance(blueprint_tables, dict) or not blueprint_tables:
            return None
        return await self.gap_agent.derive_gap(blueprint_tables)

    def set_intent(self, run: StoryRun, intent: Intent) -> None:
        resolved_genre = select_genre(intent).genre_id
        normalized_intent = intent.model_copy(update={"genre": resolved_genre})
        run.intent = normalized_intent
        run.budget = BudgetPlan.from_duration(normalized_intent.duration_estimate)
        run.updated_at = utc_now()

    # ---------------- 开局锚定：浇死身份承重墙 ----------------

    def _anchor_opening(self, run: StoryRun) -> None:
        """开局初始化身份锚，保持第二人称与主角表结构。"""
        assert run.intent is not None
        intent = run.intent
        hint = intent.protagonist_hint or {}
        anchor = run.ledger.anchor
        # 名字按本局种子现场取，不再写死"林舟"；run_id 不同则名字不同，同一局内复用已定名字。
        anchor.protagonist_name = (
            hint.get("name")
            or anchor.protagonist_name
            or pick_protagonist_name(seed=run.run_id)
        )
        anchor.gender = hint.get("gender") or anchor.gender or self._infer_gender(intent.theme)
        anchor.age = hint.get("age") or anchor.age or "26岁"
        anchor.background = hint.get("background") or anchor.background or ""
        anchor.identity = hint.get("identity") or anchor.identity or ""
        anchor.world = intent.world
        anchor.person = "second"
        anchor.factual_source_only = True
        if not run.ledger.persons:
            CharacterRegistry(run.ledger).register(PersonRecord(
                person_id="p-protagonist",
                name=anchor.protagonist_name,
                role="protagonist",
                gender=anchor.gender,
                age=anchor.age,
                background=anchor.background,
                identity=anchor.identity,
                identity_hint=anchor.identity,
                user_description=hint.get("description") or None,
                locked=True,
                path_scope="shared",
                path_scopes=["shared"],
            ), path_id="shared")

    def _apply_prototype_to_ledger(self, run: StoryRun, proto: ProtagonistPrototype) -> None:
        assert run.intent is not None
        anchor = run.ledger.anchor
        anchor.protagonist_name = proto.name
        anchor.gender = proto.gender
        anchor.age = proto.age
        anchor.background = proto.background
        anchor.identity = proto.identity
        anchor.world = run.intent.world
        anchor.person = "second"
        anchor.factual_source_only = True

        prev_protag = next(
            (p for p in run.ledger.persons if PersonRecord.normalized_role(p.role) == "protagonist"),
            None,
        )
        hint_desc = (run.intent.protagonist_hint or {}).get("description") or None
        user_desc = prev_protag.user_description if (prev_protag and prev_protag.user_description is not None) else hint_desc

        protagonist_rec = PersonRecord(
            person_id="p-protagonist",
            name=proto.name,
            role="protagonist",
            gender=proto.gender,
            age=proto.age,
            background=proto.background,
            identity=proto.identity,
            identity_hint=proto.identity,
            user_description=user_desc,
            traits=list(proto.personality_traits),
            observed_behaviors=[proto.decision_style] if proto.decision_style else [],
            locked=True,
            path_scope="shared",
            path_scopes=["shared"],
        )
        if prev_protag is not None:
            protagonist_rec.appearance = prev_protag.appearance
            protagonist_rec.first_seen_node = prev_protag.first_seen_node
        run.ledger.persons = [protagonist_rec]

    @staticmethod
    def _infer_gender(theme: str) -> str:
        text = theme or ""
        if any(w in text for w in ("她", "女生", "女性")):
            return "女"
        if any(w in text for w in ("他", "男生", "男性")):
            return "男"
        return "不指定"

    # ---------------- 快速开局：搜一次 -> 拼接 Agent 写首幕 -> 建根节点 ----------------
    # 写故事、定收束、出选项由 StoryComposeAgent 负责；主 Agent 只调度与落库。

    async def quick_open_stream(self, run: StoryRun) -> AsyncIterator[dict[str, Any]]:
        """快速开局：缺口精判与检索并行 -> 精读拆分 -> 拼接 Agent 写首幕 -> 建根节点进 running。"""
        assert run.intent is not None
        self._anchor_opening(run)

        opened_at = time.perf_counter()
        if run.opening_search is not None:
            package = run.opening_search
        else:
            # 缺口精判与搜索同时跑：建 run 用的是规则兜底缺口，这里补一次 LLM 判断，打分前收结果。
            gap_task: asyncio.Task | None = None
            if run.blueprint_tables and (
                run.narrative_gap is None or run.narrative_gap.source != "main_agent_llm"
            ):
                gap_task = asyncio.create_task(self.gap_agent.derive_gap(run.blueprint_tables))
            # 开局只问一次大模型定主题，和搜帖并行跑；老存档已有主题就不重复问。
            # 为什么只判一次：以后每章检索都复用它，既省时间，也避免修仙局中途被判成现实题材。
            topic_task: asyncio.Task | None = None
            if run.resolved_topic is None:
                topic_task = asyncio.create_task(self.topic_agent.infer(run.intent))
            # 画风与主题、检索三件事并行：开局只定一次风格，落库后整局锁定。
            # 老存档已有画风就不重复问；失败由 Agent 内部走预设模板，不挡开局。
            visual_task: asyncio.Task | None = None
            if run.visual_bible is None:
                visual_task = asyncio.create_task(self.visual_bible_agent.derive(run.intent))

            yield {"event": "progress", "data": {"stage": "searching", "message": "正在锁定与你处境相似的真实经历…"}}
            search_started = time.perf_counter()
            fetched, top3, meta = await search_initial_top3_posts(
                run.intent,
                # 配置里的 12 篇以前没人读，现在真正生效；Top4 给写手留够同主题素材。
                fetch_count=get_settings().initial_retrieve_count,
                top_k=4,
                gap=run.narrative_gap,
                gap_task=gap_task,
                topic_hint=run.resolved_topic,
                topic_task=topic_task,
            )
            logger.info("opening_search run=%s ms=%.1f", run.run_id, (time.perf_counter()-search_started)*1000)
            # 把这一局锁定的主题落到存档里，后续每章检索复用同一把门禁。
            meta_topic = meta.get("resolved_topic")
            if isinstance(meta_topic, str) and meta_topic:
                run.resolved_topic = meta_topic
            # 收并行画风结果；没有任务（老存档已有）就保持原样。
            if visual_task is not None:
                try:
                    run.visual_bible = await visual_task
                except Exception as exc:  # noqa: BLE001 - 画风绝不能挡开局，兜底模板保底
                    logger.warning("画风并行任务失败，走预设模板: %s", exc)
                    run.visual_bible = self.visual_bible_agent.fallback(run.intent)
            resolved_gap = meta.pop("resolved_gap", None)
            if isinstance(resolved_gap, NarrativeGap):
                run.narrative_gap = resolved_gap
            top1 = top3[0] if top3 else (fetched[0] if fetched else None)

            digest = None
            if top1 is not None:
                title = (top1.title or "真实经历").strip()[:24]
                yield {"event": "progress", "data": {"stage": "digesting", "message": f"已选定《{title}》，正在精读拆分…"}}
                digest_started = time.perf_counter()
                digest = await build_source_digest(
                    top1,
                    intent=run.intent,
                    gap=run.narrative_gap,
                    blueprint_tables=run.blueprint_tables,
                    llm=self.llm,
                )
                logger.info("opening_digest run=%s ms=%.1f", run.run_id, (time.perf_counter()-digest_started)*1000)
            package = assemble_opening_package(fetched, top3, meta, digest=digest)
            run.opening_search = package
        # 为什么给写手多帖：以前只用 top1，检索辛苦捞回来的备用帖全躺在抽屉里，
        # 写手看到的真实细节太少。这里把 top1 + 同主题备用帖（最多 4 篇）一起递过去；
        # 主题门禁在检索层已经做过，备用池里不会再混考研帖。
        source_posts = [
            p for p in ([package.top1] + list(package.backup or []))
            if p is not None
        ][:4]
        yield {
            "event": "progress",
            "data": {
                "stage": "materials_ready",
                "message": "素材就位，正在判断怎么用、然后落笔…",
                "detail": {
                    "breakdown": (package.meta or {}).get("breakdown"),
                    "digest_mode": package.meta.get("digest_mode"),
                    "backup_count": package.meta.get("backup_count"),
                },
            },
        }

        # 统一兜底：换开头/老存档等分支可能跳过上面的并行画风任务，写首幕前保证一定有风格。
        if run.visual_bible is None:
            run.visual_bible = self.visual_bible_agent.fallback(run.intent)

        # 主 Agent 只调度：把「信息包（主题/基调/缺口/账本/伏笔）+ 拆分稿」转交拼接 Agent。
        # 第一幕从 0 开始，没有历史账本可喂；anchor/主角设定已由 intent 承载。
        ledger_slice = run.ledger.modal_slice("shared")
        composed: dict[str, Any] | None = None
        first_page_logged = False
        writing_at = time.perf_counter()
        async for ev in self.compose_agent.compose_opening_stream(
            run.intent,
            package.digest,
            source_posts,
            gap=run.narrative_gap,
            ledger_slice=ledger_slice,
            draft=run.opening_draft,
            # 开局与续章共用同一套预算分页（8~10 页/70~110 字）：
            # 之前开局 prompt 写死 500~700 字/5~6 页，导致每页 400+ 字，分镜配图全对不上。
            pages=run.budget.pages_per_node,
            page_chars=run.budget.page_chars,
        ):
            if ev.get("event") == "decision":
                await self._persist_run(run)
            elif ev.get("event") == "prologue":
                # 序章落库：刷新/断线重连后仍能复现同一版序章（compose 侧走 draft 复用）。
                prologue_pages = [
                    p for p in (ev.get("pages") or [])
                    if isinstance(p, str) and p.strip()
                ]
                if prologue_pages:
                    run.prologue = prologue_pages
                    await self._persist_run(run)
                    yield {"event": "prologue", "data": {"pages": prologue_pages}}
            elif ev.get("event") == "delta":
                yield {"event": "delta", "data": {"text": ev.get("text") or ""}}
            elif ev.get("event") == "pages":
                if not first_page_logged:
                    first_page_logged = True
                    logger.info("opening_first_page run=%s ms=%.1f", run.run_id, (time.perf_counter()-opened_at)*1000)
                yield {"event": "pages", "data": {"pages": ev["pages"], "stage": "writing"}}
                await self._persist_run(run)
            elif ev.get("event") == "composed":
                composed = ev
                await self._persist_run(run)
        logger.info("opening_writing run=%s ms=%.1f", run.run_id, (time.perf_counter()-writing_at)*1000)

        if composed is None:
            raise RuntimeError("拼接 Agent 未返回首幕成稿")
        body_text: str = composed["body"]
        if not body_text.strip():
            raise RuntimeError("首幕正文为空，请继续生成")
        parsed_choices: list[dict[str, str]] = composed["choices"]

        pack = select_genre(run.intent)
        pages = completed_stream_pages(body_text, pack, run.budget.pages_per_node[1], final=True) if "---PAGE---" in body_text else self._ensure_paginated_pages(
            body_text, pack=pack,
            pages_range=run.budget.pages_per_node, page_chars=run.budget.page_chars,
            theme=run.intent.theme, step_index=0,
            allow_heuristic_padding=not getattr(self.llm, "is_live", False),
        )
        narrative = "\n\n".join(pages)
        if not narrative.strip():
            raise RuntimeError("首幕正文为空，请继续生成")
        top1_id = package.top1.content_id if package.top1 is not None and package.top1.content_id else ""
        choices = [
            Choice(
                choice_id=_new_id("c"),
                label=c["label"],
                hint=c["hint"],
                source_id=top1_id,
            )
            for c in parsed_choices
        ]
        node = StoryNode(
            node_id=_new_id("node"),
            run_id=run.run_id,
            parent_id=None,
            depth=0,
            path_id="root",
            narrative=narrative,
            pages=pages,
            genre=pack.genre_id,
            choices=choices,
            source_ids=[p.content_id for p in source_posts if p.content_id],
            source_refs=[source_card(p) for p in source_posts if p.content_id],
            narrative_source_post_id=(source_posts[0].content_id if source_posts and source_posts[0].content_id else None),
            stage_kind="intro",
            phase_score=run.budget.phase_for_depth(0),
            is_ending=False,
            narrative_gap=run.narrative_gap,
        )
        if getattr(self.llm, "strict_required", False) or not getattr(self.llm, "is_live", False):
            prototype = self._resolve_prototype(run)
            node.ledger_delta = (await self.ledger_updater.extract_delta(
                chosen_label="", narrative=narrative, prototype=prototype,
                existing_persons=list(run.ledger.persons), step_index=0,
                prior_active_tags=set(), branch_post=package.top1,
            )).model_dump(mode="json")
        async with self.run_lock(run.run_id):
            run.title = opening_title(composed.get("title") or "", narrative, run.intent)
            run.tree.root_id = node.node_id
            run.tree.current_node_id = node.node_id
            run.tree.add(node)
            if run.ledger.persons:
                protagonist = next(
                    (p for p in run.ledger.persons if PersonRecord.normalized_role(p.role) == "protagonist"),
                    None,
                )
                if protagonist is not None and not protagonist.first_seen_node:
                    protagonist.first_seen_node = node.node_id
            # 拼接 Agent 回传的伏笔种子落账，供后续章节呼应
            run.ledger.apply_foreshadow_delta(
                composed.get("foreshadow_delta"), node.node_id, node.path_id
            )
            self._mark_entered_node(run, node.node_id)
            if node.ledger_delta:
                self._commit_ledger_delta(run, node)
            else:
                node.speech_segments = build_speech_segments(
                    node_id=node.node_id,
                    pages=node.pages,
                    narrative=node.narrative,
                    ledger=run.ledger,
                    path_id=node.path_id or "root",
                )
            run.status = "running"
            run.opening_draft = {}
            run.updated_at = utc_now()
            self._apply_bgm(run, node)
            await self._persist_run(run)
        await self._enrich_node_speech_segments(run, node)
        # 开局节点也要出图：批次3只在选分支后的子节点调 _schedule_image，
        # 开局 root 的 visual 永远停在 pending（2026-11-25 本地实测发现）。
        self._schedule_image(run, node)
        self.schedule_lookahead(run, node)
        logger.info("opening_total run=%s ms=%.1f", run.run_id, (time.perf_counter()-opened_at)*1000)

        view = self.node_view(run, node.node_id)
        view["choices"] = [c.model_dump(mode="json") for c in choices]
        yield {"event": "done", "data": {
            "progress": 100,
            "run": run.public_dump(),
            "node": view,
            "choices": [c.model_dump(mode="json") for c in choices],
        }}

    # ---------------- 阶段 2：首次搜 5 篇 -> Top 3 -> 3 个开头 ----------------

    async def prepare_openings(self, run: StoryRun) -> list[OpeningCandidate]:
        """首次只搜 5 篇原帖（不直接切片），筛选 Top 3 并各生成 1 个开头；全空时直接调用 LLM 预测生成。"""
        assert run.intent is not None
        self._anchor_opening(run)

        # 旧开局路径同样只判一次主题：与检索并行，结果落库给后续章节共用。
        topic_task = (
            asyncio.create_task(self.topic_agent.infer(run.intent))
            if run.resolved_topic is None else None
        )
        # 画风与主题一起并行定稿，落库整局锁定；失败走预设模板。
        visual_task = (
            asyncio.create_task(self.visual_bible_agent.derive(run.intent))
            if run.visual_bible is None else None
        )
        fetched_posts, top3_posts, meta = await search_initial_top3_posts(
            run.intent, fetch_count=get_settings().initial_retrieve_count,
            top_k=3, gap=run.narrative_gap,
            topic_hint=run.resolved_topic, topic_task=topic_task,
        )
        if isinstance(meta.get("resolved_topic"), str) and meta["resolved_topic"]:
            run.resolved_topic = meta["resolved_topic"]
        if visual_task is not None:
            try:
                run.visual_bible = await visual_task
            except Exception as exc:  # noqa: BLE001 - 画风失败走预设，不挡开局
                logger.warning("旧开局路径画风任务失败，走预设模板: %s", exc)
                run.visual_bible = self.visual_bible_agent.fallback(run.intent)
        diag_entry: dict[str, Any] = {"stage": "initial_openings", **(meta or {})}

        if top3_posts:
            candidates = await self.opening_selector.generate_three_openings(top3_posts, run.intent)
            candidate_posts = {
                p.content_id: p for p in [*fetched_posts, *top3_posts] if p.content_id
            }
            if len(candidates) < 3:
                missing_count = 3 - len(candidates)
                logger.warning(
                    "有效真实开局候选仅 %d 篇，使用 LLM 预测补齐 %d 篇: %s",
                    len(candidates),
                    missing_count,
                    meta,
                )
                extra_cands, predicted_posts = await self.opening_selector.generate_llm_predicted_openings(
                    run.intent, count=missing_count
                )
                candidates.extend(extra_cands)
                for p in predicted_posts:
                    if p.content_id:
                        candidate_posts[p.content_id] = p
                diag_entry["llm_predicted_opening"] = True
                diag_entry["llm_predicted_backfill_count"] = len(extra_cands)
        else:
            logger.warning("所有检索源均未命中有效帖子，切换为 LLM 直接预测生成开局: %s", meta)
            candidates, predicted_posts = await self.opening_selector.generate_llm_predicted_openings(
                run.intent, count=3
            )
            candidate_posts = {p.content_id: p for p in predicted_posts if p.content_id}
            diag_entry["llm_predicted_opening"] = True

        run.blueprint = StoryBlueprint(
            opening_candidates=candidates,
            candidate_posts=candidate_posts,
            retrieval_diagnostics=[diag_entry],
        )
        run.status = "selecting_opening"
        run.updated_at = utc_now()
        return candidates

    # ---------------- 阶段 3~4：选定定基文 -> 收集循环 -> 改写润色 -> 抓分支点 ----------------

    async def confirm_opening_stream(
        self,
        run: StoryRun,
        opening_id: str,
    ) -> AsyncIterator[dict[str, Any]]:
        """选定开头锁定【定基文】，按 SSE 事件流实时推进完整性补全、防 OOC 改写、润色与分支点抓取。"""
        assert run.intent is not None
        if run.blueprint is None or not run.blueprint.opening_candidates:
            yield {
                "event": "progress",
                "data": {"stage": "prepare_openings", "progress": 5, "message": "正在首次检索 5 篇原帖并筛选 Top 3 开头…"},
            }
            await self.prepare_openings(run)

        assert run.blueprint is not None
        cand = next(
            (c for c in run.blueprint.opening_candidates if c.opening_id == opening_id),
            None,
        )
        if cand is None:
            raise KeyError(f"开场候选不存在: {opening_id}")

        post_map = run.blueprint.candidate_posts or {}
        base_post = post_map.get(cand.source_post_id) or RawPostItem(
            content_id=cand.source_post_id or f"base-{uuid.uuid4().hex[:6]}",
            title=cand.title,
            author_name=str(cand.source_ref.get("author_name") or ""),
            url=str(cand.source_ref.get("url") or ""),
            content_text=cand.opening_text,
            story_signal=cand.hook_tension,
            retrieval_source=str(cand.source_ref.get("retrieval_source") or "local_corpus"),
        )

        run.opening_id = opening_id
        run.blueprint.selected_opening_id = opening_id
        run.blueprint.base_post = base_post
        collected_posts: list[RawPostItem] = [base_post]
        run.blueprint.collected_posts = collected_posts
        run.blueprint.completeness_history = []
        run.blueprint.sequel_queries_history = []
        run.blueprint.needs_llm_bridge = False

        is_llm_predicted_base = base_post.retrieval_source in (
            "llm_generated",
            "llm_heuristic_fallback",
        )
        yield {
            "event": "progress",
            "data": {
                "stage": "base_post_locked",
                "progress": 12,
                "message": (
                    f"已锁定 AI 预测定基文《{base_post.title[:22] or cand.title}》，准备由 LLM 推演全篇脉络…"
                    if is_llm_predicted_base
                    else f"已锁定定基文《{base_post.title[:22] or cand.title}》，开始故事完整性检测…"
                ),
                "detail": {
                    "base_post_id": base_post.content_id,
                    "retrieval_source": base_post.retrieval_source,
                },
            },
        }

        target_branch_count = run.budget.target_nodes
        if is_llm_predicted_base:
            run.blueprint.needs_llm_bridge = True
            yield {
                "event": "progress",
                "data": {
                    "stage": "completeness_check",
                    "progress": 48,
                    "message": "未检索到匹配的真实原帖，直接由 LLM 基于您的设定预测推演后续剧情…",
                },
            }
        else:
            for round_idx in range(self.max_sequel_rounds + 1):
                estimate = await self.turning_point_agent.estimate_turning_points(
                    collected_posts, run.intent
                )
                verdict = await self.completeness_tool.evaluate(
                    collected_posts, estimate, target_branch_count, run.intent
                )
                run.blueprint.completeness_history.append(verdict)
                yield {
                    "event": "progress",
                    "data": {
                        "stage": "completeness_check",
                        "progress": min(48, 18 + round_idx * 8),
                        "message": (
                            f"完整性检验（第 {round_idx + 1} 次）：转折点 {verdict.detected_turning_points}/{verdict.target_branch_count}，"
                            f"有效字数 {verdict.effective_chars} -> {'达标' if verdict.is_complete else '需继续补全'}"
                        ),
                        "detail": verdict.model_dump(mode="json"),
                    },
                }

                if verdict.is_complete:
                    break

                if round_idx >= self.max_sequel_rounds:
                    run.blueprint.needs_llm_bridge = True
                    yield {
                        "event": "progress",
                        "data": {
                            "stage": "sequel_cap_reached",
                            "progress": 50,
                            "message": f"已达最大续集检索轮次（{self.max_sequel_rounds} 轮），将结合主人公原型平滑桥接后续",
                        },
                    }
                    break

                prev_queries = [
                    q
                    for item in run.blueprint.sequel_queries_history
                    for q in item.get("queries", [])
                ]
                queries = await self.sequel_query_agent.generate_sequel_queries(
                    collected_posts,
                    verdict,
                    run.intent,
                    previous_queries=prev_queries,
                    round_index=round_idx + 1,
                )
                exclude_ids = {p.content_id for p in collected_posts if p.content_id}
                sequel_post, sequel_meta = await search_sequel_top1_post(
                    run.intent, queries, exclude_content_ids=exclude_ids,
                    fetch_count=get_settings().dynamic_refetch_count,
                    gap=run.narrative_gap,
                    topic_hint=run.resolved_topic,
                )
                run.blueprint.sequel_queries_history.append(
                    {
                        "round": round_idx + 1,
                        "queries": queries,
                        "found_post_id": sequel_post.content_id if sequel_post else None,
                        "found_title": sequel_post.title if sequel_post else None,
                        "breakdown": (sequel_meta or {}).get("breakdown"),
                    }
                )
                if sequel_post is None:
                    run.blueprint.needs_llm_bridge = True
                    yield {
                        "event": "progress",
                        "data": {
                            "stage": "sequel_exhausted",
                            "progress": 50,
                            "message": "暂无更多不重复续集原帖，启用连贯桥接补全故事",
                        },
                    }
                    break

                collected_posts.append(sequel_post)
                run.blueprint.collected_posts = collected_posts
                yield {
                    "event": "progress",
                    "data": {
                        "stage": "sequel_collected",
                        "progress": min(52, 22 + (round_idx + 1) * 7),
                        "message": f"已补入续集 Top 1《{sequel_post.title[:22]}》（当前共 {len(collected_posts)} 篇素材）",
                        "detail": {"sequel_post_id": sequel_post.content_id, "queries": queries},
                    },
                }

        # 步骤 4.1：从定基文抽取主人公原型（防 OOC 先决条件）
        yield {
            "event": "progress",
            "data": {"stage": "extract_protagonist", "progress": 58, "message": "正在从定基文抽取主人公原型与防 OOC 红线…"},
        }
        prototype = await self.protagonist_agent.extract_from_base_post(base_post, run.intent)
        run.blueprint.protagonist_prototype = prototype
        self._apply_prototype_to_ledger(run, prototype)
        protagonist = next(
            (p for p in run.ledger.persons if PersonRecord.normalized_role(p.role) == "protagonist"),
            None,
        )
        if protagonist is not None:
            protagonist.appearance = await self.appearance_agent.extract_appearance_profile(
                protagonist.user_description,
                story_context=f"{run.intent.theme} {run.intent.tone} {run.intent.world}",
                allow_ai_default=True,
            )

        # 步骤 4.2：防 OOC 多帖融合改写
        yield {
            "event": "progress",
            "data": {"stage": "rewrite_story", "progress": 70, "message": f"正在以「{prototype.name}」为唯一原型融合改写多篇原帖…"},
        }
        rewritten = await self.rewrite_agent.rewrite_story(
            collected_posts,
            prototype,
            run.intent,
            target_branch_count=target_branch_count,
            needs_llm_bridge=run.blueprint.needs_llm_bridge,
        )
        run.blueprint.rewritten_story = rewritten

        # 步骤 4.3：语言润色 Agent 判断基调并按题材规范润色
        yield {
            "event": "progress",
            "data": {"stage": "polish_story", "progress": 80, "message": "正在对照题材写作规范检查基调并润色文字…"},
        }
        polished, score, polish_notes = await self.polish_agent.polish_story(
            rewritten, run.intent, prototype
        )
        run.blueprint.polished_story = polished
        run.blueprint.tone_alignment_score = score
        run.blueprint.polish_notes = polish_notes

        # 步骤 4.4：Catch 转折点子 Agent 精抽有序分支点（之前发生了什么 / 背景 / 触发条件）
        yield {
            "event": "progress",
            "data": {"stage": "extract_branches", "progress": 89, "message": "Catch 转折点子 Agent 正在标记分支点背景与触发条件…"},
        }
        branch_points = await self.turning_point_agent.extract_branch_points(
            polished, target_branch_count, run.intent, prototype
        )
        run.blueprint.branch_points = branch_points

        # 步骤 5：生成首幕 5~6 页正文 + 第 1 个分支点的 3 个选项 + 故事校验 Agent 把关
        yield {
            "event": "progress",
            "data": {"stage": "validate_first_choices", "progress": 96, "message": "故事时间线与逻辑校验 Agent 正在审查首批分支选项…"},
        }
        pack = select_genre(run.intent)
        first_bp = branch_points[0]
        raw_first = f"{cand.opening_text.strip()}\n\n{first_bp.segment_text.strip()}".strip()
        pages = self._ensure_paginated_pages(
            raw_first,
            pack=pack,
            pages_range=run.budget.pages_per_node,
            page_chars=run.budget.page_chars,
            theme=run.intent.theme,
            step_index=0,
            allow_heuristic_padding=not getattr(self.llm, "is_live", False),
        )
        narrative = "\n\n".join(pages)

        init_context = ContinuityContext(
            protagonist_summary=f"{prototype.name}，{prototype.gender}，{prototype.age}，{prototype.identity}。{prototype.background}",
            ooc_redlines=list(prototype.ooc_redlines),
            world=run.intent.world,
            genre=pack.genre_id,
            step_index=0,
            total_stages=run.budget.target_nodes,
            phase_score=run.budget.phase_for_depth(0),
            active_tags=set(),
            past_events=[],
            past_choices=[],
            current_narrative=narrative,
            established_facts=[],
        )
        choices, val_report = await self.continuation_agent.generate_validated_choices(
            branch_point=first_bp,
            prototype=prototype,
            intent=run.intent,
            context=init_context,
            step_index=0,
        )
        run.blueprint.validation_logs.append(
            {
                "step_index": 0,
                "branch_id": first_bp.branch_id,
                **val_report.model_dump(mode="json"),
            }
        )

        root_id = _new_id("node")
        root_source_post_id = base_post.content_id or None
        root_delta = await self.ledger_updater.extract_delta(
            chosen_label="",
            narrative=narrative,
            prototype=prototype,
            existing_persons=run.ledger.persons,
            step_index=0,
            prior_active_tags=set(),
            branch_post=base_post,
        )
        root_cards = await self.appearance_agent.extract_character_cards(
            narrative,
            known_people=run.ledger.person_identity_index("root"),
            source_node_id=root_id,
            path_id="root",
            source_post_id=root_source_post_id,
            source_slice_id=None,
        )
        root = StoryNode(
            node_id=root_id,
            run_id=run.run_id,
            parent_id=None,
            depth=0,
            path_id="root",
            narrative=narrative,
            pages=pages,
            genre=pack.genre_id,
            choices=choices,
            source_ids=[p.content_id for p in collected_posts if p.content_id],
            source_refs=[source_card(p) for p in collected_posts if p.content_id],
            narrative_source_post_id=root_source_post_id,
            character_cards=root_cards,
            stage_kind="intro",
            phase_score=run.budget.phase_for_depth(0),
            is_ending=False,
            branch_point=first_bp.model_dump(mode="json"),
            validation_report=val_report.model_dump(mode="json"),
            ledger_delta=root_delta.model_dump(mode="json"),
        )
        async with self.run_lock(run.run_id):
            run.title = opening_title(cand.title, narrative, run.intent)
            run.tree.root_id = root_id
            run.tree.current_node_id = root_id
            run.tree.add(root)
            if protagonist is not None and not protagonist.first_seen_node:
                protagonist.first_seen_node = root_id
            self._mark_entered_node(run, root_id)
            self._commit_ledger_delta(run, root)
            # 确认流水线完成后再释放暂存候选全文，避免失败重试丢原帖
            if run.blueprint is not None:
                run.blueprint.candidate_posts = {}
            run.status = "running"
            run.updated_at = utc_now()
            self._apply_bgm(run, root)
            await self._persist_run(run)
        await self._enrich_node_speech_segments(run, root)
        # 同上：旧开局路径的 root 节点也要出图，否则 visual 永远 pending。
        self._schedule_image(run, root)
        self.schedule_lookahead(run, root)

        yield {
            "event": "done",
            "data": {
                "progress": 100,
                "run": run.public_dump(),
                "root": self.node_view(run, root_id),
                "blueprint": run.blueprint.public_dump(),
            },
        }

    async def confirm_opening(self, run: StoryRun, opening_id: str) -> StoryNode:
        """同步确认开局：消费 confirm_opening_stream 并返回根节点。"""
        async for ev in self.confirm_opening_stream(run, opening_id):
            if ev.get("event") == "done":
                root_id = run.tree.current_node_id
                root = run.tree.nodes.get(root_id)
                assert root is not None
                return root
        raise RuntimeError("confirm_opening_stream 未能正常产出根节点")

    async def open_story(self, run: StoryRun) -> StoryNode:
        """兼容入口：自动完成首次 Top 5->Top 3 筛选并选定第 1 个开场作为定基文开局。"""
        candidates = await self.prepare_openings(run)
        if not candidates:
            raise RuntimeError("未能生成开局候选")
        return await self.confirm_opening(run, candidates[0].opening_id)

    # ---------------- 阶段 5：N=1 后台预生成 + 用户选择(预设/自由分支) + 动态知乎检索/续写回退 ----------------

    def _path_source_ids(self, run: StoryRun, node: StoryNode) -> set[str]:
        ids = set(self._collected_source_ids(run))
        if run.blueprint:
            ids.update(p.content_id for p in run.blueprint.branch_fetched_posts if p.content_id)
        for nid in run.tree.path_to(node.node_id):
            n = run.tree.nodes.get(nid)
            if n:
                ids.update(sid for sid in n.source_ids if sid)
        return ids

    async def _build_child_node(
        self,
        run: StoryRun,
        parent_node: StoryNode,
        *,
        choice_id: str,
        chosen_label: str,
        is_custom: bool = False,
        prefetched: bool = False,
        branch_gap: Any | None = None,
    ) -> tuple[StoryNode, BranchRetrievalDecision | None]:
        """无副作用构造子节点（严禁在预生成阶段修改 run.ledger / run.blueprint / current_node_id）。"""
        assert run.intent is not None
        next_depth = parent_node.depth + 1
        expected_ending = next_depth >= run.budget.target_nodes
        pack = select_genre(run.intent)
        prototype = self._resolve_prototype(run)
        ctx = self._build_continuity_context(run, parent_node, prototype, pack.genre_id)
        child_id = _new_id("node")
        child_path = f"{parent_node.path_id}/{choice_id}"
        draft = self._branch_draft(run.run_id, parent_node.node_id, choice_id)
        if draft.get("built") is not None:
            return draft["built"]
        build_started = time.perf_counter()

        continuity_guard_note = ""
        if is_custom:
            custom_report = await self.validator_agent.audit_choices(
                ctx,
                [
                    CandidateChoiceSpec(
                        choice_id=choice_id,
                        label=chosen_label,
                        tension="bold",
                    )
                ],
            )
            criticals = [i for i in custom_report.issues if i.severity == "critical"]
            if criticals:
                continuity_guard_note = "；".join(
                    f"{i.reason}（已发生事实：{i.evidence_from_story}）" for i in criticals[:2]
                )

        if expected_ending:
            pages, narrative = await self.continuation_agent.write_final_ending(
                chosen_label=chosen_label,
                prototype=prototype,
                intent=run.intent,
                context_before=ctx,
                pages_per_node=run.budget.pages_per_node,
                page_chars=run.budget.page_chars,
                foreshadow_slice=run.ledger.foreshadow_snapshot(child_path),
                structure_role=run.budget.structure_role_for_depth(next_depth),
                draft=draft,
            )
            pages = pages if draft.get("body_complete") else self._ensure_paginated_pages(
                "\n\n".join(pages),
                pack=pack,
                pages_range=run.budget.pages_per_node,
                page_chars=run.budget.page_chars,
                theme=run.intent.theme,
                step_index=next_depth,
                is_ending=True,
                protagonist_name=prototype.name,
                allow_heuristic_padding=not getattr(self.llm, "is_live", False),
            )
            narrative = "\n\n".join(pages)
            ending_source_post_id = parent_node.narrative_source_post_id
            ending_delta, ending_cards = await asyncio.gather(
                self.ledger_updater.extract_delta(
                chosen_label=chosen_label,
                narrative=narrative,
                prototype=prototype,
                existing_persons=list(run.ledger.persons),
                step_index=next_depth,
                prior_active_tags=ctx.active_tags,
            ),
                self.appearance_agent.extract_character_cards(
                narrative,
                known_people=run.ledger.person_identity_index(child_path),
                source_node_id=child_id,
                path_id=child_path,
                source_post_id=ending_source_post_id,
                source_slice_id=None,
            ),
            )
            child = StoryNode(
                node_id=child_id,
                run_id=run.run_id,
                parent_id=parent_node.node_id,
                depth=next_depth,
                path_id=child_path,
                narrative=narrative,
                pages=pages,
                genre=pack.genre_id,
                choices=[],
                source_ids=list(parent_node.source_ids),
                narrative_source_post_id=ending_source_post_id,
                character_cards=ending_cards,
                stage_kind="ending",
                phase_score=0.95,
                is_ending=True,
                chosen_from_label=chosen_label,
                choice_id_from=choice_id,
                is_custom_choice=is_custom,
                prefetched=prefetched,
                ledger_delta=ending_delta.model_dump(mode="json"),
            )
            draft["built"] = (child, None)
            draft["stage"] = "ready"
            return child, None

        # 非终局分支：先基于“上文梗概 + 分支梗概”动态检索知乎/素材库并评估适配度
        decision = draft.get("decision")
        if decision is None:
            draft["stage"] = "searching"
            retrieval_started = time.perf_counter()
            exclude_ids = self._path_source_ids(run, parent_node)
            decision = await self.branch_retrieval_agent.retrieve_suitable_post(
                chosen_label, ctx, prototype, run.intent,
                exclude_content_ids=exclude_ids, is_custom=is_custom, gap_override=branch_gap,
                topic_hint=run.resolved_topic,
            )
            draft["retrieval_ms"] = (time.perf_counter() - retrieval_started) * 1000
            draft["decision"] = decision
        local_gap = decision.gap or branch_gap or run.narrative_gap
        if decision.matched and decision.post is not None and decision.digest is None:
            draft["stage"] = "digesting"
            digest_started = time.perf_counter()
            decision.digest = await build_source_digest(
                decision.post, intent=run.intent, gap=local_gap,
                blueprint_tables=run.blueprint_tables, llm=self.llm,
            )
            draft["digest_ms"] = (time.perf_counter()-digest_started)*1000

        bp_list = run.blueprint.branch_points if run.blueprint else []
        current_bp = BranchPoint.model_validate(parent_node.branch_point) if parent_node.branch_point else None
        next_planned_bp = bp_list[next_depth] if next_depth < len(bp_list) else None

        continuation = draft.get("continuation")
        if continuation is None:
            continuation = await self.continuation_agent.continue_to_next_branch(
                chosen_label=chosen_label,
                current_branch_point=current_bp,
                next_planned_bp=next_planned_bp,
                prototype=prototype,
                intent=run.intent,
                context_before=ctx,
                step_index=next_depth,
                total_rounds=run.budget.target_nodes,
                pages_per_node=run.budget.pages_per_node,
                page_chars=run.budget.page_chars,
                branch_material=decision.post if decision.matched else None,
                extra_materials=decision.extra_posts if decision.matched else None,
                source_digest=decision.digest if decision.matched else None,
                is_custom_choice=is_custom,
                continuity_guard_note=continuity_guard_note,
                gap=local_gap,
                foreshadow_slice=run.ledger.foreshadow_snapshot(child_path),
                structure_role=run.budget.structure_role_for_depth(next_depth),
                draft=draft,
            )
            draft["continuation"] = continuation
        pages, narrative, next_bp, next_choices, val_report = continuation
        pages = pages if draft.get("body_complete") else self._ensure_paginated_pages(
            "\n\n".join(pages),
            pack=pack,
            pages_range=run.budget.pages_per_node,
            page_chars=run.budget.page_chars,
            theme=run.intent.theme,
            step_index=next_depth,
            allow_heuristic_padding=not getattr(self.llm, "is_live", False),
        )
        narrative = "\n\n".join(pages)


        node_sources = list(dict.fromkeys(parent_node.source_ids))
        if decision.matched and decision.post and decision.post.content_id:
            if decision.post.content_id not in node_sources:
                node_sources.append(decision.post.content_id)

        retrieval_summary = {
            "queries": decision.queries,
            "matched": decision.matched,
            "source": decision.source,
            "post_id": decision.post.content_id if decision.post else None,
            "post_title": decision.post.title if decision.post else None,
            "suitability_score": decision.suitability_score,
            "reason": decision.reason,
            "mode": decision.mode,
            "continuity_guard_note": continuity_guard_note,
        }

        child_source_post_id = (
            decision.post.content_id
            if (decision.matched and decision.post and decision.post.content_id)
            else None
        )
        draft["stage"] = "ledger"
        ledger_started = time.perf_counter()
        step_delta, child_cards = await asyncio.gather(
            self.ledger_updater.extract_delta(
            chosen_label=chosen_label,
            narrative=narrative,
            prototype=prototype,
            existing_persons=list(run.ledger.persons),
            step_index=next_depth,
            prior_active_tags=ctx.active_tags,
            branch_post=decision.post if decision.matched else None,
        ),
            self.appearance_agent.extract_character_cards(
            narrative,
            known_people=run.ledger.person_identity_index(child_path),
            source_node_id=child_id,
            path_id=child_path,
            source_post_id=child_source_post_id,
            source_slice_id=None,
        ),
        )

        child = StoryNode(
            node_id=child_id,
            run_id=run.run_id,
            parent_id=parent_node.node_id,
            depth=next_depth,
            path_id=child_path,
            narrative=narrative,
            pages=pages,
            genre=pack.genre_id,
            choices=next_choices,
            source_ids=node_sources,
            source_refs=[source_card(decision.post)] if decision.matched and decision.post else [],
            narrative_source_post_id=child_source_post_id,
            character_cards=child_cards,
            stage_kind=run.budget.stage_for_depth(next_depth),
            phase_score=run.budget.phase_for_depth(next_depth),
            is_ending=False,
            chosen_from_label=chosen_label,
            choice_id_from=choice_id,
            is_custom_choice=is_custom,
            branch_point=next_bp.model_dump(mode="json"),
            validation_report=val_report.model_dump(mode="json"),
            branch_retrieval=retrieval_summary,
            narrative_gap=local_gap,
            prefetched=prefetched,
            ledger_delta=step_delta.model_dump(mode="json"),
        )
        should_attach, used_minigame_types = should_attach_minigame(
            run, parent_node.node_id, next_depth
        )
        if should_attach:
            self._attach_demo_minigame_gate(
                child, run=run, exclude_types=used_minigame_types
            )
        draft["ledger_ms"] = (time.perf_counter()-ledger_started)*1000
        draft["built"] = (child, decision)
        draft["stage"] = "ready"
        logger.info("branch_generation run=%s parent=%s choice=%s retrieval_ms=%s digest_ms=%s ttft_ms=%s first_page_ms=%s writing_ms=%s choices_ms=%s ledger_ms=%.1f total_ms=%.1f",
                    run.run_id, parent_node.node_id, choice_id, draft.get("retrieval_ms"), draft.get("digest_ms"),
                    draft.get("ttft_ms"), draft.get("first_page_ms"), draft.get("writing_ms"),
                    draft.get("choices_ms"), draft["ledger_ms"], (time.perf_counter()-build_started)*1000)
        return child, decision

    @staticmethod
    def _attach_demo_minigame_gate(
        node: StoryNode,
        *,
        run: StoryRun | None = None,
        game_type: str | None = None,
        exclude_types: Collection[str] = (),
    ) -> None:
        """给路径中待触发节点的首个含 bold 关键选择挂载小游戏，并避开本局已用类型。"""
        if node.is_ending or len(node.choices) < 2:
            return
        if any(choice.minigame is not None for choice in node.choices):
            return
        target = next((choice for choice in node.choices if choice.tension == "bold"), None)
        if target is None:
            return
        fallback = next(
            (
                choice for choice in node.choices
                if choice.choice_id != target.choice_id and choice.tension == "steady"
            ),
            next((choice for choice in node.choices if choice.choice_id != target.choice_id), None),
        )
        if fallback is None:
            return
        preset = get_minigame_preset(
            game_type,
            exclude_types=exclude_types,
            include_legacy=bool(game_type),
        )
        gtype = str(preset["type"])
        title = str(preset["title"])
        config = dict(preset["config"])
        if gtype == "memory_sequence":
            title, config = build_memory_sequence_config(
                node, target, run, base_config=config
            )
        elif gtype == "evidence_desk":
            title, config = build_evidence_desk_config(
                node, target, run, base_config=config
            )
        elif gtype == "dino_runner":
            title, config = build_dino_runner_config(
                node, target, run, base_config=config
            )
        target.minigame = MiniGameConfig(
            type=gtype,
            title=title,
            config=config,
            failure_choice_id=fallback.choice_id,
        )

    # ---------------- BGM：节点配乐（可选，注入 music_service 才启用） ----------------

    def _apply_bgm(self, run: StoryRun, node: StoryNode) -> None:
        """为节点选一首 BGM 记在幕数据里，随剧情下发前端（零额外大模型调用）。

        音乐需求由节点元数据确定性推导（stage_kind / 选项张力 / 正文关键词），
        同槽位多首曲目按局与跨幕避重轮换；匹配不到放该基调默认曲，再没有就保持 None 静默——
        任何故障只记 warning。
        """
        if self._music is None or node.bgm is not None:
            return
        try:
            tension = next(
                (c.tension for c in node.choices if c.tension != "steady"),
                "steady",
            )
            recent_track_ids = [
                prev.bgm.track_id
                for nid in run.tree.path_to(node.node_id)
                if nid != node.node_id
                and (prev := run.tree.nodes.get(nid)) is not None
                and prev.bgm is not None
                and prev.bgm.track_id
            ]
            selection = self._music.select_for_node(
                stage_kind=node.stage_kind,
                tension=tension,
                is_ending=node.is_ending,
                narrative_excerpt=(node.narrative or "")[:600],
                run_id=run.run_id,
                recent_track_ids=recent_track_ids,
            )
            if selection is not None:
                from app.core.models import BgmSelection

                node.bgm = BgmSelection(
                    track_id=selection.track_id,
                    title=selection.title,
                    artist=selection.artist,
                    url=selection.url,
                    mood=selection.mood,
                    timing=selection.timing,
                    rhythm=selection.rhythm,
                    fade_seconds=selection.fade_seconds,
                    volume=selection.volume,
                    is_default=selection.is_default,
                )
        except Exception as exc:  # noqa: BLE001 - 音乐故障绝不影响故事生成
            logger.warning("[music] 节点选曲失败 node=%s: %s: %s",
                           node.node_id, type(exc).__name__, exc)

    # ---------------- 生图：节点分层资产（可选，注入 image_gen 才启用） ----------------

    def _schedule_image(self, run: StoryRun, node: StoryNode) -> None:
        """异步生成节点背景 + 出场角色立绘，不阻塞叙事返回。

        两个刻意的行为：
        - 结局节点也出图（收尾插画），不再跳过；
        - 只在玩家做选择、节点真正落定时调用；预生成但没走的分支不触发，避免成本翻倍。
        """
        if self._image_gen is None:
            return
        task_key = (run.run_id, node.node_id)
        existing = self._image_tasks.get(task_key)
        if existing is not None and not existing.done():
            return
        profiles = self._collect_portrait_profiles(run, node)
        task = asyncio.create_task(self._gen_node_assets(node.node_id, profiles, node, run))
        self._image_tasks[task_key] = task

        def _cleanup(done_task: asyncio.Task[None], key: tuple[str, str] = task_key) -> None:
            if self._image_tasks.get(key) is done_task:
                self._image_tasks.pop(key, None)

        task.add_done_callback(_cleanup)

    @staticmethod
    def _has_noisy_legacy_roster(run: StoryRun, target: StoryNode) -> bool:
        supporting = [
            p
            for p in run.ledger.persons
            if PersonRecord.normalized_role(p.role) != "protagonist"
            and run.ledger.scope_matches(p.path_scope, target.path_id or "root")
        ]
        for p in supporting:
            if not p.locked and not p.traits and p.observed_behaviors:
                beh = p.observed_behaviors[-1].strip()
                if beh.startswith(("。", "，", "！", "？", "」", "”")) or beh.endswith(("「", "“")):
                    return True
        return False

    async def ensure_node_visual(self, run: StoryRun, node: StoryNode | None = None) -> None:
        """重开存档或轮询节点时，自动修复未落地的分镜计划并续跑中断的配图任务。"""
        target = node or (run.tree.nodes.get(run.tree.current_node_id) if run.tree.current_node_id else None)
        if target is None:
            return
        mutated = False
        target_narr = target.narrative or "\n".join(target.pages or [])
        path = target.path_id or "root"
        llm = getattr(self, "llm", None)
        # 读档路径上的旧存档修复只尝试一次（每进程每节点）并限时：
        # 否则修复未收敛（如大模型暂时不可用）时，每次读取存档都会重复触发大模型调用而超时。
        repair_done = self.__dict__.setdefault("_legacy_repair_attempted", set())
        repair_timeout = 12.0
        if (
            llm is not None
            and getattr(llm, "is_live", False)
            and target_narr.strip()
            and hasattr(self, "ledger_updater")
            and (target.node_id, "roster") not in repair_done
            and self._has_noisy_legacy_roster(run, target)
        ):
            repair_done.add((target.node_id, "roster"))
            try:
                prototype = self._resolve_prototype(run)
                # 剔除带明显半截原文碎片的旧脏假人，保留锁定人物与主角
                clean_existing = [
                    p
                    for p in run.ledger.persons
                    if PersonRecord.normalized_role(p.role) == "protagonist"
                    or p.locked
                    or p.traits
                    or not (
                        p.observed_behaviors
                        and (
                            p.observed_behaviors[-1].strip().startswith(("。", "，", "！", "？", "」", "”"))
                            or p.observed_behaviors[-1].strip().endswith(("「", "“"))
                        )
                    )
                ]
                rebuilt_delta = await asyncio.wait_for(
                    self.ledger_updater.extract_delta(
                        chosen_label=target.chosen_from_label or "",
                        narrative=target_narr,
                        prototype=prototype,
                        existing_persons=list(clean_existing),
                        step_index=target.depth,
                        prior_active_tags=set(),
                        branch_post=None,
                    ),
                    timeout=repair_timeout,
                )
                run.ledger.persons = clean_existing
                target.ledger_delta = rebuilt_delta.model_dump(mode="json")
                self._commit_ledger_delta(run, target)
                mutated = True
            except Exception as exc:  # noqa: BLE001
                logger.warning("旧存档人物表深度修复失败 node=%s: %s", target.node_id, exc)
        if ensure_ledger_persons_named(run.ledger, seed_prefix=run.run_id, narrative=target_narr):
            mutated = True
        if backfill_ledger_person_genders(
            run.ledger,
            target_narr,
            path_id=path,
        ):
            mutated = True
        needs_segment_refresh = bool(
            (target.pages or target.narrative)
            and (target.node_id, "seg") not in repair_done
            and self._needs_segment_upgrade(target.speech_segments)
        )
        if needs_segment_refresh:
            repair_done.add((target.node_id, "seg"))
            prev_voices = {
                seg.character_id: seg.voice_id
                for seg in target.speech_segments
                if seg.character_id and seg.voice_id
            }
            rebuilt = build_speech_segments(
                node_id=target.node_id,
                pages=target.pages,
                narrative=target.narrative,
                ledger=run.ledger,
                path_id=path,
            )
            for seg in rebuilt:
                if seg.character_id and seg.character_id in prev_voices and not seg.voice_id:
                    seg.voice_id = prev_voices[seg.character_id]
            target.speech_segments = rebuilt
            mutated = bool(target.speech_segments)
            if llm is not None and getattr(llm, "is_live", False) and target.speech_segments:
                try:
                    await asyncio.wait_for(
                        attribute_speech_segments_with_llm(
                            llm,
                            pages=target.pages,
                            segments=target.speech_segments,
                            ledger=run.ledger,
                            path_id=path,
                        ),
                        timeout=repair_timeout,
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("存档升级卡片人物归属失败 node=%s: %s", target.node_id, exc)
        elif target.speech_segments:
            char_segs = [
                seg
                for seg in target.speech_segments
                if seg.beat_type in ("dialogue", "action", "expression")
            ]
            if char_segs and all(seg.speaker_gender is None for seg in char_segs):
                if (
                    llm is not None
                    and getattr(llm, "is_live", False)
                    and (target.pages or target.narrative)
                    and (target.node_id, "gender") not in repair_done
                ):
                    repair_done.add((target.node_id, "gender"))
                    try:
                        if await asyncio.wait_for(
                            attribute_speech_segments_with_llm(
                                llm,
                                pages=target.pages or [target.narrative],
                                segments=target.speech_segments,
                                ledger=run.ledger,
                                path_id=path,
                            ),
                            timeout=repair_timeout,
                        ):
                            mutated = True
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("旧存档卡片性别深度标注失败 node=%s: %s", target.node_id, exc)
                else:
                    people_by_id = {p.person_id: p for p in run.ledger.persons}
                    narr_text = target.narrative or "\n".join(target.pages or [])
                    for seg in char_segs:
                        inferred = infer_person_gender(
                            people_by_id.get(seg.character_id) if seg.character_id else None,
                            speaker_name=seg.speaker_name,
                            character_id=seg.character_id,
                            narrative=narr_text,
                        )
                        if inferred is not None and seg.speaker_gender != inferred:
                            seg.speaker_gender = inferred
                            mutated = True
        if target.speech_segments and sync_segment_speakers_to_ledger(
            run.ledger,
            target.speech_segments,
            path_id=path,
            node_id=target.node_id,
            narrative=target_narr,
        ):
            mutated = True
        try:
            tts = TTSService()
            voices = await tts.fetch_voices_safe()
            if ensure_story_voice_bindings(
                run,
                target.speech_segments,
                path_id=path,
                node_id=target.node_id,
                narrative=target_narr,
                tts_service=tts,
                voices=voices,
            ):
                mutated = True
        except Exception as exc:  # noqa: BLE001 - 音色绑定异常不阻断正文展示
            logger.warning("旧存档音色 1对1 绑定失败 node=%s: %s", target.node_id, exc)
        if target.pages and target.visual_plan is None:
            try:
                plan = self.visual_plan_agent.build_plan(
                    node_id=target.node_id,
                    pages=target.pages,
                    speech_segments=target.speech_segments,
                    bible=run.visual_bible,
                    scene_registry=run.scene_registry,
                    ledger=run.ledger,
                    path_id=target.path_id or "root",
                )
                target.visual_plan = plan
                for scene in plan.scenes:
                    if scene.anchor_id not in run.scene_registry:
                        run.scene_registry[scene.anchor_id] = {
                            "place": scene.place,
                            "time_of_day": scene.time_of_day,
                            "weather": scene.weather,
                            "prompt": scene.prompt,
                        }
                mutated = True
            except Exception as exc:  # noqa: BLE001 - 分镜修复失败不影响正文阅读
                logger.warning("恢复节点分镜失败 node=%s: %s", target.node_id, exc)

        need_schedule = False
        if self._image_gen is not None and target.pages:
            vis = target.visual
            bg_url = str((vis.background or {}).get("url") or "") if vis is not None else ""
            bg_missing = not bg_url or bg_url.startswith("placeholder://")
            if vis is None:
                from app.core.models import VisualAsset
                target.visual = VisualAsset(status="pending")
                mutated = True
                need_schedule = True
            elif vis.status in ("pending", "partial") or (
                vis.status == "failed" and bg_missing and (vis.retry_count or 0) < 1
            ):
                if vis.status == "failed":
                    vis.status = "pending"
                    mutated = True
                need_schedule = True

        if mutated:
            async with self.run_lock(run.run_id):
                await self._persist_run(run)
        if need_schedule:
            self._schedule_image(run, target)

    def _collect_portrait_profiles(self, run: StoryRun, node: StoryNode) -> list:
        """收集出场角色：主角（账本 protagonist 的 AppearanceProfile）+ 配角（CharacterCard 的 appearance_hints）。"""
        from image_assets.entry import CharacterProfile
        import hashlib
        import re

        def _age_of(text) -> int | None:
            if not text:
                return None
            m = re.search(r"(\d+)", str(text))
            return int(m.group(1)) if m else None

        def _stable_seed(cid: str) -> int:
            """所有角色（含 character_cards 配角）都要确定性 seed，避免库耗尽走定制图时撞脸。"""
            return int.from_bytes(hashlib.sha256(cid.encode("utf-8")).digest()[:4], "big") % 1000000

        # 题材与文风：优先用节点自身题材，退回 intent；古风判定看 writing_style / genre。
        genre = getattr(node, "genre", "") or getattr(run.intent, "genre", "") or ""
        writing_style = getattr(run.intent, "writing_style", "") or ""
        visual_style = "ancient" if (
            writing_style == "ancient" or genre in {"fantasy", "ancient"}
        ) else "modern"
        # 画风族：与背景库共用，决定立绘匹配约束与定制生图锚点。
        art_family = family_for(genre, writing_style)

        profiles = []
        seen_ids: set[str] = set()
        for p in run.ledger.persons:
            if p.role and PersonRecord.normalized_role(p.role) == "protagonist":
                # 人设性格 = 账本 traits（性格词）+ identity（身份职业），用于从立绘库挑气质匹配的角色
                personality = "，".join(
                    [*(p.traits or []), p.identity or "", p.background or ""]
                )
                profiles.append(CharacterProfile(
                    character_id=p.person_id,
                    name=p.name or "主角",
                    gender=p.gender or "不指定",
                    appearance=self._appearance_to_text(p.appearance),
                    age=_age_of(getattr(p.appearance, "age_range", None)),
                    genre=genre, style=visual_style, personality=personality,
                    art_family=art_family, seed=_stable_seed(p.person_id),
                ))
                seen_ids.add(p.person_id)
                break
        for card in (node.character_cards or []):
            cid = card.character_id or f"char-{card.name}"
            appearance = "，".join(card.appearance_hints) if card.appearance_hints else "普通外貌"
            personality = "，".join([*(getattr(card, "behavior_hints", None) or []),
                                     getattr(card, "identity_hint", "") or ""])
            profiles.append(CharacterProfile(
                character_id=cid,
                name=card.name,
                gender=getattr(card, "gender", "") or "不指定",
                appearance=appearance,
                age=_age_of(card.age_hint),
                genre=genre, style=visual_style, personality=personality,
                art_family=art_family, seed=_stable_seed(cid),
            ))
            seen_ids.add(cid)

        # 兜底：台词里出场、但没写进 character_cards 的配角，用账本外貌定妆。
        # 2026-11-26 线上实锤：规则怪谈局房东说话 5 次、present_characters 也在场，
        # 却因 character_cards 为空而从没进入生图队列——只有主角一张立绘。
        plan = node.visual_plan
        present = set(getattr(plan, "present_characters", None) or [])
        persons_by_id = {p.person_id: p for p in run.ledger.persons}
        for cid in present:
            if cid in seen_ids:
                continue
            person = persons_by_id.get(cid)
            if person is None:
                continue
            profiles.append(CharacterProfile(
                character_id=cid,
                name=person.name or "配角",
                gender=person.gender or "不指定",
                appearance=self._appearance_to_text(person.appearance),
                age=_age_of(getattr(person.appearance, "age_range", None)),
                genre=genre, style=visual_style,
                personality="，".join([*(person.traits or []), person.identity or ""]),
                art_family=art_family, seed=_stable_seed(cid),
            ))
            seen_ids.add(cid)
        return profiles

    @staticmethod
    def _appearance_to_text(profile) -> str:
        """把 AppearanceProfile 拼成一段用于生图 prompt 的外貌描述。"""
        parts = []
        for f in ("gender", "age_range", "hairstyle", "clothing", "body_type"):
            v = getattr(profile, f, None)
            if v:
                parts.append(str(v))
        df = getattr(profile, "distinctive_features", None)
        if df:
            parts.extend(str(x) for x in df)
        return "，".join(parts) or "普通外貌"

    def _ensure_character_visual(self, run: StoryRun, profile) -> None:
        """增量定妆：角色没有定妆时就地补一个（定稿提示词 + 固定种子），按 person_id 锁定。"""
        from app.core.models import CharacterVisual

        for p in run.ledger.persons:
            if p.person_id != profile.character_id:
                continue
            if p.visual is not None and p.visual.portrait_prompt:
                # 已有定妆：把定稿提示词/种子同步给生图 profile，保证跨章同一张脸。
                profile.appearance = p.visual.portrait_prompt
                profile.seed = p.visual.face_seed
                if p.visual.face_seed is not None:
                    profile.style_version = p.visual.style_version
                return
            appearance = self._appearance_to_text(p.appearance)
            bible_style = run.visual_bible.art_style if run.visual_bible else ""
            prompt = f"{bible_style}，{appearance}".strip("，")
            # 用 sha256 而非内置 hash：后者进程间随机化，重启后同一种子会变。
            import hashlib
            seed = int.from_bytes(hashlib.sha256(p.person_id.encode("utf-8")).digest()[:4], "big") % 1000000
            p.visual = CharacterVisual(
                portrait_prompt=prompt, face_seed=seed, status="ready",
                style_version=run.visual_bible.style_version if run.visual_bible else 1,
            )
            profile.appearance = prompt
            profile.seed = seed
            return

    def _assign_library_portrait(self, run: StoryRun, profile) -> None:
        """故事内立绘去重：定妆时给每个角色分配并锁定一张库图，跨章复用同一张脸。

        占用表挂在 run.portrait_assignments（已落库），因此：
          - 同一角色跨章命中已分配记录，直接复用，不换脸；
          - 其他角色按 exclude 排除已占用文件，不撞脸；
          - 库里没有合适图（或画风族不匹配）则留空，走定制生图（seed 已确定性）。

        同步方法且调用点无 await，单线程 asyncio 下字典读写是原子的；各 node
        任务共享同一 run 对象，persist 时带上完整占用表。
        """
        cid = profile.character_id
        assigned = run.portrait_assignments.get(cid)
        if assigned:
            profile.library_file = assigned
        elif self._image_gen is not None and getattr(self._image_gen, "portrait_library", None):
            used = set(run.portrait_assignments.values())
            entry = self._image_gen.portrait_library.match(
                profile.gender, profile.age, profile.appearance,
                genre=profile.genre, style=profile.style,
                personality=profile.personality,
                art_family=getattr(profile, "art_family", ""),
                exclude=used,
            )
            if entry is not None:
                run.portrait_assignments[cid] = entry.filename
                profile.library_file = entry.filename
        # 无论是否命中库图，都把已占用集合注入 profile，供兜底定制图路径感知。
        profile.exclude_files = set(run.portrait_assignments.values())

    def _assign_library_scene(self, run: StoryRun, scene: Any, *, genre: str, art_family: str) -> str:
        """故事内背景库去重与锁定：同 anchor_id 跨章复用同一背景，不同地点优先不撞图。"""
        anchor_id = str(getattr(scene, "anchor_id", "") or "").strip()
        if not anchor_id:
            return ""
        assigned = run.scene_assignments.get(anchor_id)
        if assigned:
            return assigned
        scene_lib = getattr(self._image_gen, "scene_library", None) if self._image_gen is not None else None
        if scene_lib is None:
            return ""
        allow_fallback = bool(getattr(self._image_gen, "is_library_only", False))
        try:
            entry = scene_lib.match(
                place=str(getattr(scene, "place", "") or ""),
                time_of_day=str(getattr(scene, "time_of_day", "") or ""),
                weather=str(getattr(scene, "weather", "") or ""),
                prompt=str(getattr(scene, "prompt", "") or ""),
                genre=genre,
                art_family=art_family,
                exclude=set(run.scene_assignments.values()),
                allow_fallback=allow_fallback,
            )
        except TypeError:
            entry = scene_lib.match(
                str(getattr(scene, "prompt", "") or anchor_id),
                genre=genre,
                art_family=art_family,
                exclude=set(run.scene_assignments.values()),
            )
        if entry is not None:
            scene_key = str(getattr(entry, "scene_key", "") or getattr(entry, "url", "") or "")
            if scene_key:
                run.scene_assignments[anchor_id] = scene_key
            return scene_key
        return ""

    @staticmethod
    def _supports_kwarg(fn: Any, kw: str) -> bool:
        try:
            sig = inspect.signature(fn)
        except (TypeError, ValueError):
            return False
        for param in sig.parameters.values():
            if param.kind == inspect.Parameter.VAR_KEYWORD or param.name == kw:
                return True
        return False

    async def _call_ensure_scene(
        self,
        anchor_id: str,
        prompt: str,
        *,
        art_family: str = "",
        style_key: str = "",
        negative_prompt: str = "",
        library_key: str = "",
        place: str = "",
        time_of_day: str = "",
        weather: str = "",
        genre: str = "",
        exclude_scenes: set[str] | None = None,
    ) -> dict[str, Any]:
        fn = self._image_gen.ensure_scene
        kwargs: dict[str, Any] = {}
        optional = {
            "art_family": art_family,
            "style_key": style_key,
            "negative_prompt": negative_prompt,
            "library_key": library_key,
            "place": place,
            "time_of_day": time_of_day,
            "weather": weather,
            "genre": genre,
            "exclude_scenes": exclude_scenes,
        }
        for k, v in optional.items():
            if v and self._supports_kwarg(fn, k):
                kwargs[k] = v
        return await fn(anchor_id, prompt, **kwargs)

    async def _call_ensure_scenes(
        self,
        scenes: list[tuple[str, str]],
        *,
        art_family: str = "",
        style_key: str = "",
        negative_prompt: str = "",
        genre: str = "",
        scene_metas: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        fn = self._image_gen.ensure_scenes
        kwargs: dict[str, Any] = {}
        if art_family and self._supports_kwarg(fn, "art_family"):
            kwargs["art_family"] = art_family
        if style_key and self._supports_kwarg(fn, "style_key"):
            kwargs["style_key"] = style_key
        if negative_prompt and self._supports_kwarg(fn, "negative_prompt"):
            kwargs["negative_prompt"] = negative_prompt
        if genre and self._supports_kwarg(fn, "genre"):
            kwargs["genre"] = genre
        if scene_metas and self._supports_kwarg(fn, "scene_metas"):
            kwargs["scene_metas"] = scene_metas
        return await fn(scenes, **kwargs)

    def _should_prefetch_branch_bg(self) -> bool:
        """是否对 lookahead 预生成分支提前画首张背景图。

        - PREFETCH_BRANCH_BG=true/false 显式控制；
        - auto（默认）：仅当场景走免费模型 cogview-3-flash 时开启，零额外费用。
        """
        if self._image_gen is None or not hasattr(self._image_gen, "ensure_scene"):
            return False
        flag = os.getenv("PREFETCH_BRANCH_BG", "auto").strip().lower()
        if flag in ("0", "false", "no"):
            return False
        if flag in ("1", "true", "yes"):
            return True
        service = getattr(self._image_gen, "service", None)
        provider = getattr(service, "provider", None)
        scene_provider = getattr(provider, "scene_provider", None)
        return getattr(scene_provider, "model", "") == "cogview-3-flash"

    def _schedule_branch_bg_prefetch(
        self, run: StoryRun, parent_node_id: str, choice_id: str, child: StoryNode,
    ) -> None:
        if not self._should_prefetch_branch_bg() or not child.pages:
            return
        plan = child.visual_plan
        if plan is None:
            try:
                plan = self.visual_plan_agent.build_plan(
                    node_id=child.node_id,
                    pages=child.pages,
                    speech_segments=child.speech_segments,
                    bible=run.visual_bible,
                    scene_registry=dict(run.scene_registry),
                    ledger=run.ledger,
                    path_id=child.path_id or "root",
                )
                child.visual_plan = plan
            except Exception:
                return
        if not plan.scenes:
            return
        task_key = (run.run_id, parent_node_id, choice_id)
        existing = self._branch_bg_tasks.get(task_key)
        if existing is not None and not existing.done():
            return
        first_scene = plan.scenes[0]
        bg_genre = getattr(child, "genre", "") or getattr(run.intent, "genre", "") or ""
        bg_family = family_for(bg_genre, getattr(run.intent, "writing_style", "") or "")
        style_key = run.visual_bible.style_fingerprint() if run.visual_bible else ""
        neg = run.visual_bible.negative_prompt if run.visual_bible else ""

        async def _run_prefetch() -> None:
            try:
                first_bg = await self._call_ensure_scene(
                    first_scene.anchor_id,
                    first_scene.prompt,
                    art_family=bg_family,
                    style_key=style_key,
                    negative_prompt=neg,
                    library_key=run.scene_assignments.get(first_scene.anchor_id, ""),
                    place=first_scene.place,
                    time_of_day=first_scene.time_of_day,
                    weather=first_scene.weather,
                    genre=bg_genre,
                    exclude_scenes=set(run.scene_assignments.values()),
                )
                url = str((first_bg or {}).get("url") or "")
                if not url or url.startswith("placeholder://"):
                    return
                async with self.run_lock(run.run_id):
                    live_child = run.tree.nodes.get(child.node_id)
                    if (
                        live_child is None
                        or run.tree.frozen.get(child.node_id) == "frozen"
                        or run.tree.current_node_id == child.node_id
                    ):
                        return
                    from app.core.models import VisualAsset
                    if live_child.visual is None:
                        live_child.visual = VisualAsset(background=first_bg, status="pending")
                    else:
                        existing_url = str((live_child.visual.background or {}).get("url") or "").strip()
                        if not existing_url or existing_url.startswith("placeholder://"):
                            live_child.visual.background = first_bg
                    run.updated_at = utc_now()
                    await self._persist_run(run)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - 分支预画图失败静默回退按需出图
                logger.debug("分支首背景预画跳过 node=%s: %s", child.node_id, exc)

        task = asyncio.create_task(_run_prefetch())
        self._branch_bg_tasks[task_key] = task

        def _cleanup(t: asyncio.Task[None], k: tuple[str, str, str] = task_key) -> None:
            if self._branch_bg_tasks.get(k) is t:
                self._branch_bg_tasks.pop(k, None)

        task.add_done_callback(_cleanup)

    async def _refine_node_scene_prompts(
        self,
        run: StoryRun,
        node: StoryNode,
        *,
        skip_anchors: set[str] | None = None,
    ) -> None:
        """在后台出图前用一次轻量 LLM 批量精炼本节点场景的纯环境视觉细节（限时 8 秒，失败静默降级）。"""
        plan = node.visual_plan
        if plan is None or not plan.scenes:
            return
        skip_set = skip_anchors or set()
        pages = node.pages or []
        to_refine = []
        for scene in plan.scenes:
            if scene.anchor_id in skip_set:
                continue
            reg = run.scene_registry.get(scene.anchor_id)
            if isinstance(reg, dict) and reg.get("refined"):
                if not scene.place and reg.get("place"):
                    scene.place = str(reg["place"])
                if not scene.light and reg.get("light"):
                    scene.light = str(reg["light"])
                if not scene.mood and reg.get("mood"):
                    scene.mood = str(reg["mood"])
                if not scene.props and isinstance(reg.get("props"), list):
                    scene.props = [str(x) for x in reg["props"][:3]]
                scene.prompt = compose_scene_prompt(scene, run.visual_bible)
            else:
                to_refine.append(scene)

        if not to_refine or self.llm is None or not getattr(self.llm, "is_live", False):
            return

        scene_items = []
        for scene in to_refine:
            rng = scene.page_range or [0, max(0, len(pages) - 1)]
            start = max(0, int(rng[0]))
            end = min(len(pages) - 1, int(rng[-1])) if pages else -1
            excerpt = ""
            if pages and start <= end:
                joined = "\n".join(strip_scene_marks(pages[i])[0] for i in range(start, end + 1))
                excerpt = joined[:240]
            scene_items.append(
                f'- anchor_id="{scene.anchor_id}" | 已知地点="{scene.place}" | 时段="{scene.time_of_day}" '
                f'| 天气="{scene.weather}" | 片段："{excerpt}"'
            )

        genre_hint = node.genre or (run.intent.genre if run.intent else "realistic")
        world_hint = run.intent.world if run.intent else "realistic"
        system_prompt = (
            "你是互动叙事游戏场景美术导演。根据片段提炼用于 16:9 纯空景文生图的环境视觉要素。"
            "只描写空间结构、陈设器物、材质质感、自然光线与天气氛围；"
            "严禁出现任何人物、人称代词、角色动作、对话内容、排版留白词或文字标牌。"
            "只输出合法 JSON 对象，不要 Markdown。"
        )
        user_prompt = (
            f"题材：{genre_hint}，世界观：{world_hint}\n"
            "请为以下场景分别提炼纯空景视觉要素：\n"
            + "\n".join(scene_items)
            + "\n\n输出 JSON 格式：\n"
            '{"scenes":[{"anchor_id":"...","place":"具体空间名(<=12字)","time_of_day":"时段(<=6字)",'
            '"weather":"天气或空气质感(<=8字)","light":"光线描述(<=16字)",'
            '"mood":"氛围词(<=8字)","visual_details":"2到3个纯静态环境陈设或建筑细节，逗号分隔(<=40字)"}]}'
        )
        try:
            data = await asyncio.wait_for(
                self.llm.chat_json(
                    system_prompt, user_prompt, temperature=0.2, max_tokens=420,
                    required_keys=("scenes",),
                ),
                timeout=8.0,
            )
        except Exception as exc:  # noqa: BLE001 - 精炼失败或超时直接沿用规则 Prompt，不挡出图
            logger.debug("场景视觉精炼跳过 node=%s: %s", node.node_id, exc)
            return

        items = data.get("scenes") if isinstance(data, dict) else None
        if not isinstance(items, list):
            return
        by_anchor = {
            str(item.get("anchor_id") or "").strip(): item
            for item in items
            if isinstance(item, dict) and str(item.get("anchor_id") or "").strip()
        }
        for scene in to_refine:
            item = by_anchor.get(scene.anchor_id)
            if not item:
                continue
            p_clean = sanitize_scene_clause(str(item.get("place") or ""), max_len=16)
            if p_clean:
                scene.place = p_clean
            t_clean = sanitize_scene_clause(str(item.get("time_of_day") or ""), max_len=10)
            if t_clean and not scene.time_of_day:
                scene.time_of_day = t_clean
            w_clean = sanitize_scene_clause(str(item.get("weather") or ""), max_len=12)
            if w_clean and not scene.weather:
                scene.weather = w_clean
            l_clean = sanitize_scene_clause(str(item.get("light") or ""), max_len=24)
            if l_clean:
                scene.light = l_clean
            m_clean = sanitize_scene_clause(str(item.get("mood") or ""), max_len=12)
            if m_clean:
                scene.mood = m_clean
            vd_clean = sanitize_scene_clause(str(item.get("visual_details") or ""), max_len=48)
            if vd_clean:
                props = [s.strip() for s in re.split(r"[，,、]+", vd_clean) if s.strip()][:3]
                if props:
                    scene.props = props
            scene.prompt = compose_scene_prompt(scene, run.visual_bible)
            run.scene_registry[scene.anchor_id] = {
                "place": scene.place,
                "time_of_day": scene.time_of_day,
                "weather": scene.weather,
                "light": scene.light,
                "mood": scene.mood,
                "props": list(scene.props),
                "prompt": scene.prompt,
                "refined": True,
            }

    @staticmethod
    def _has_valid_bg(bgs: list[dict[str, Any]]) -> bool:
        for bg in bgs:
            url = str((bg or {}).get("url") or "")
            if url and not url.startswith("placeholder://"):
                return True
        return False

    @staticmethod
    def _has_ready_portrait(portraits: list[dict[str, Any]]) -> bool:
        return any(str((pt or {}).get("status") or "") == "ready" for pt in portraits)

    async def _gen_node_assets(self, node_id: str, profiles, node: StoryNode, run: StoryRun) -> None:
        """按分镜清单出图：多场景节点先并发产出首背景+全立绘并 partial 落库（配合自动进游戏），再补齐其余场景。"""
        from app.core.models import VisualAsset

        try:
            node.visual = node.visual or VisualAsset(status="pending")
            plan = node.visual_plan
            is_library_only = bool(getattr(self._image_gen, "is_library_only", False))

            # 画风族与立绘侧同源：背景 prompt 前置同一族锚点，保证人物与背景像同一画师所画。
            bg_genre = getattr(node, "genre", "") or getattr(run.intent, "genre", "") or ""
            bg_family = family_for(bg_genre, getattr(run.intent, "writing_style", "") or "")
            style_key = run.visual_bible.style_fingerprint() if run.visual_bible else ""
            neg = run.visual_bible.negative_prompt if run.visual_bible else ""

            scenes = plan.scenes if plan and plan.scenes else []
            # 先尝试匹配静态场景库并锁定；命中库图（或纯本地库模式）无需调 LLM 精炼背景 prompt。
            assigned_map: dict[str, str] = {}
            for s in scenes:
                assigned_map[s.anchor_id] = self._assign_library_scene(
                    run, s, genre=bg_genre, art_family=bg_family,
                )
            skip_refine = {aid for aid, lib_key in assigned_map.items() if lib_key}
            if scenes and not is_library_only and len(skip_refine) < len(scenes):
                await self._refine_node_scene_prompts(run, node, skip_anchors=skip_refine)

            # 立绘：只对分镜里实际出场的人物出图；增量定妆保证跨章同一张脸。
            present_ids = set(plan.present_characters) if plan else set()
            protagonist_ids = {
                p.person_id for p in run.ledger.persons
                if p.role and PersonRecord.normalized_role(p.role) == "protagonist"
            }
            to_draw = [
                p for p in profiles
                if not (present_ids and p.character_id not in present_ids and p.character_id not in protagonist_ids)
            ]
            for p in to_draw:
                self._ensure_character_visual(run, p)
                # 定妆 prompt 落定后再分配库图：主角先挑、配角按序，exclude 保证不撞脸，
                # 结果写进 run.portrait_assignments 跨章锁定。
                self._assign_library_portrait(run, p)

            async def _one_portrait(p, state):
                portrait = await self._image_gen.ensure_portrait(p, state)
                # 瞬时超时/限流会降级成占位图，这里即时重试一次（retry_count 记数）；纯本地库模式不重试。
                if portrait.url.startswith("placeholder://") and not is_library_only:
                    node.visual.retry_count += 1
                    portrait = await self._image_gen.ensure_portrait(p, state)
                return {
                    "character_id": portrait.character_id,
                    "url": portrait.url,
                    "slot": portrait.slot,
                    "state": portrait.state,
                    "status": "ready" if not portrait.url.startswith("placeholder://") else "failed",
                }

            async def _draw_portraits() -> list[dict[str, Any]]:
                out: list[dict[str, Any]] = []
                if to_draw:
                    idles = await asyncio.gather(*[_one_portrait(p, "idle") for p in to_draw])
                    speakings = await asyncio.gather(*[_one_portrait(p, "speaking") for p in to_draw])
                    for idle, speaking in zip(idles, speakings):
                        out.append(idle)
                        out.append(speaking)
                return out

            def _scene_meta(s) -> dict[str, Any]:
                return {
                    "library_key": assigned_map.get(s.anchor_id, ""),
                    "place": s.place,
                    "time_of_day": s.time_of_day,
                    "weather": s.weather,
                    "genre": bg_genre,
                    "exclude_scenes": set(run.scene_assignments.values()),
                }

            if len(scenes) > 1 and hasattr(self._image_gen, "ensure_scene"):
                # 多场景：首背景 + 立绘并发完成后立刻 partial 落库，前端即可自动淡入游戏舞台；
                # 其余场景随后异步补齐再置 ready。
                first_scene = scenes[0]
                first_meta = _scene_meta(first_scene)
                first_bg, portraits = await asyncio.gather(
                    self._call_ensure_scene(
                        first_scene.anchor_id,
                        first_scene.prompt,
                        art_family=bg_family,
                        style_key=style_key,
                        negative_prompt=neg,
                        **first_meta,
                    ),
                    _draw_portraits(),
                )
                pending_extras = [{"url": "", "status": "pending"} for _ in scenes[1:]]
                async with self.run_lock(run.run_id):
                    node.visual.background = first_bg
                    node.visual.extra_backgrounds = pending_extras
                    node.visual.portraits = portraits
                    node.visual.status = "partial"
                    run.updated_at = utc_now()
                    await self._persist_run(run)

                rest_bgs = await self._call_ensure_scenes(
                    [(s.anchor_id, s.prompt) for s in scenes[1:]],
                    art_family=bg_family,
                    style_key=style_key,
                    negative_prompt=neg,
                    genre=bg_genre,
                    scene_metas=[_scene_meta(s) for s in scenes[1:]],
                )
                backgrounds = [first_bg, *rest_bgs]
                async with self.run_lock(run.run_id):
                    node.visual.background = first_bg
                    node.visual.extra_backgrounds = rest_bgs
                    is_ready = self._has_valid_bg(backgrounds) or (
                        is_library_only and self._has_ready_portrait(portraits)
                    )
                    node.visual.status = "ready" if is_ready else "failed"
                    run.updated_at = utc_now()
                    await self._persist_run(run)
            else:
                if scenes:
                    bg_coro = self._call_ensure_scenes(
                        [(s.anchor_id, s.prompt) for s in scenes],
                        art_family=bg_family,
                        style_key=style_key,
                        negative_prompt=neg,
                        genre=bg_genre,
                        scene_metas=[_scene_meta(s) for s in scenes],
                    )
                else:
                    async def _single_fallback_bg() -> list[dict[str, Any]]:
                        scene_desc = await self._extract_scene(node.narrative, run)
                        exclude_used = set(run.scene_assignments.values())
                        if hasattr(self._image_gen, "ensure_scene"):
                            return [await self._call_ensure_scene(
                                node_id,
                                scene_desc,
                                art_family=bg_family,
                                style_key=style_key,
                                negative_prompt=neg,
                                genre=bg_genre,
                                exclude_scenes=exclude_used,
                            )]
                        return await self._call_ensure_scenes(
                            [(node_id, scene_desc)],
                            art_family=bg_family,
                            style_key=style_key,
                            negative_prompt=neg,
                            genre=bg_genre,
                            scene_metas=[{"genre": bg_genre, "exclude_scenes": exclude_used}],
                        )
                    bg_coro = _single_fallback_bg()

                backgrounds, portraits = await asyncio.gather(bg_coro, _draw_portraits())
                async with self.run_lock(run.run_id):
                    node.visual.background = backgrounds[0] if backgrounds else {}
                    node.visual.extra_backgrounds = backgrounds[1:]
                    node.visual.portraits = portraits
                    is_ready = self._has_valid_bg(backgrounds) or (
                        is_library_only and self._has_ready_portrait(portraits)
                    )
                    node.visual.status = "ready" if is_ready else "failed"
                    run.updated_at = utc_now()
                    # 图片生成在异步任务里完成，走 run_lock + _persist_run 由 StoryRunStore 统一递增版本，
                    # 避免手动 run.version += 1 在并发写库时触发版本冲突并覆写刚生成的配图。
                    await self._persist_run(run)
        except Exception as exc:  # noqa: BLE001 - 出图失败只影响配图，不挡阅读
            logger.warning("[image] 节点生图失败 node=%s: %s", node_id, exc)
            async with self.run_lock(run.run_id):
                if node.visual is not None:
                    node.visual.status = "failed"
                    run.updated_at = utc_now()
                    await self._persist_run(run)

    async def _extract_scene(self, narrative: str, run: StoryRun) -> str:
        """用 LLM 从正文精准提取场景（复用 llm 网关）；降级用正文开头。"""
        try:
            if self.llm and self.llm.is_live:
                scene = await self.llm.chat_text(
                    "你是场景提取器。从这段故事里提取一个用于生成背景图的场景描述（地点+时间+氛围，15字内，只输出描述本身）：",
                    narrative[:200], temperature=0.3, max_tokens=50,
                )
                if scene and scene.strip():
                    return scene.strip()[:30]
        except Exception:
            pass
        return narrative[:80].strip() or (run.intent.theme if run.intent else "生活场景")

    def get_node_assets(self, node_id: str) -> dict | None:
        """取节点的分层资产（背景 + 立绘）；生图尚未完成时返回 None。"""
        return self._node_assets.get(node_id)

    @staticmethod
    def _invalidate_minigame_sessions(
        run: StoryRun,
        *,
        node_id: str | None = None,
        except_session_id: str | None = None,
    ) -> None:
        for session in run.minigame_sessions.values():
            if session.session_id == except_session_id:
                continue
            if node_id is not None and session.node_id != node_id:
                continue
            if session.status in {"pending", "passed", "failed"}:
                session.status = "invalidated"

    def _find_cached_child(
        self, run: StoryRun, parent_node_id: str, choice_id: str
    ) -> StoryNode | None:
        for cid in run.tree.children.get(parent_node_id, []):
            node = run.tree.nodes.get(cid)
            if (
                node is not None
                and not node.is_custom_choice
                and node.choice_id_from == choice_id
                and (node.narrative.strip() or any(page.strip() for page in node.pages))
            ):
                return node
        return None

    def schedule_lookahead(self, run: StoryRun, parent_node: StoryNode) -> None:
        """Register N=1 workers before yielding; each builds from an isolated snapshot."""
        if not self.enable_prefetch or parent_node.is_ending or not parent_node.choices:
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        pending = [
            ch for ch in parent_node.choices
            if self._find_cached_child(run, parent_node.node_id, ch.choice_id) is None
            and not ((task := self._prefetch_tasks.get((run.run_id, parent_node.node_id, ch.choice_id))) and not task.done())
        ]
        if not pending:
            return
        snapshot = run.model_copy(deep=True)

        async def derive_gaps() -> dict[str, Any]:
            try:
                return await self.branch_gap_agent.derive_for_choices(
                    narrative=parent_node.narrative,
                    choices=[{"choice_id": ch.choice_id, "label": ch.label, "hint": ch.hint}
                             for ch in pending],
                    intent=snapshot.intent,
                    context_before=self._build_continuity_context(
                        snapshot, snapshot.tree.nodes[parent_node.node_id],
                        self._resolve_prototype(snapshot), select_genre(snapshot.intent).genre_id,
                    ),
                )
            except Exception as exc:
                logger.warning("分支缺口派生失败: %s", exc)
                return {}

        gaps_task = asyncio.create_task(derive_gaps())
        self._prefetch_orchestrators.append(gaps_task)
        gaps_task.add_done_callback(
            lambda t: self._prefetch_orchestrators.remove(t) if t in self._prefetch_orchestrators else None
        )
        keys = [(run.run_id, parent_node.node_id, ch.choice_id) for ch in pending]
        for choice, key in zip(pending, keys):
            async def worker(ch: Choice = choice) -> StoryNode:
                # Cancelling an unselected sibling must not cancel the shared gap derivation.
                gaps = await asyncio.shield(gaps_task)
                async with self._prefetch_semaphore:
                    branch_run = snapshot.model_copy(deep=True)
                    child, decision = await self._build_child_node(
                        branch_run, branch_run.tree.nodes[parent_node.node_id],
                        choice_id=ch.choice_id, chosen_label=ch.label,
                        is_custom=False, prefetched=True, branch_gap=gaps.get(ch.choice_id),
                    )
                if not child.narrative.strip() and not any(page.strip() for page in child.pages):
                    raise RuntimeError("预生成剧情正文为空")
                async with self.run_lock(run.run_id):
                    if (
                        run.status == "running"
                        and run.tree.current_node_id == parent_node.node_id
                        and self._find_cached_child(run, parent_node.node_id, ch.choice_id) is None
                    ):
                        run.tree.add(child)
                        if decision and decision.matched and decision.post and run.blueprint:
                            run.blueprint.pending_branch_posts[child.node_id] = decision.post
                        run.updated_at = utc_now()
                        await self._persist_run(run)
                        self._schedule_branch_bg_prefetch(run, parent_node.node_id, ch.choice_id, child)
                return child

            task = asyncio.create_task(worker())
            self._prefetch_tasks[key] = task

            def cleanup(t: asyncio.Task[StoryNode], k: tuple[str, str, str] = key) -> None:
                if self._prefetch_tasks.get(k) is t:
                    self._prefetch_tasks.pop(k, None)
                if not t.cancelled():
                    exc = t.exception()
                    if exc is not None:
                        logger.warning("N=1 预生成失败: %s", exc)
                if not gaps_task.done() and not any(k in self._prefetch_tasks for k in keys):
                    gaps_task.cancel()

            task.add_done_callback(cleanup)

    async def await_prefetch(self, run_id: str, node_id: str) -> list[StoryNode]:
        """等待指定父节点下全部后台预生成完成（供测试与可观测检查使用）。"""
        # 先等缺口派生协调任务跑完，它才会创建各分支 worker
        orchs = [t for t in list(self._prefetch_orchestrators) if not t.done()]
        if orchs:
            await asyncio.gather(*orchs, return_exceptions=True)
        # 协调任务可能刚创建 worker；让出一次事件循环再收集未完成任务
        await asyncio.sleep(0)
        matching = [
            task
            for (r_id, p_id, _c_id), task in list(self._prefetch_tasks.items())
            if r_id == run_id and p_id == node_id
        ]
        if not matching:
            return []
        results = await asyncio.gather(*matching, return_exceptions=True)
        return [r for r in results if isinstance(r, StoryNode)]

    async def cancel_prefetch(
        self,
        run_id: str,
        *,
        parent_node_id: str | None = None,
        keep_choice_id: str | None = None,
        await_cancelled: bool = True,
    ) -> None:
        """取消未选兄弟或终局剩余的后台预生成任务，确保无悬空任务残留。"""
        to_cancel: list[asyncio.Task[Any]] = []
        for task_dict in (self._prefetch_tasks, self._branch_bg_tasks):
            for key, task in list(task_dict.items()):
                r_id, p_id, c_id = key
                if r_id != run_id:
                    continue
                if parent_node_id is not None and p_id != parent_node_id:
                    continue
                if keep_choice_id is not None and c_id == keep_choice_id:
                    continue
                if not task.done():
                    task.cancel()
                    to_cancel.append(task)
        if await_cancelled and to_cancel:
            await asyncio.gather(*to_cancel, return_exceptions=True)

    async def choose(
        self,
        run: StoryRun,
        node_id: str,
        choice_id: str | None = None,
        *,
        custom_choice: str | None = None,
        minigame_session_id: str | None = None,
        request_id: str | None = None,
        navigation_epoch: int | None = None,
    ) -> StoryNode:
        fingerprint = [node_id, choice_id or "", (custom_choice or "").strip(), minigame_session_id or ""]
        request_id = request_id or (f"minigame:{minigame_session_id}" if minigame_session_id else None)
        lock = self._navigation_locks.setdefault(run.run_id, asyncio.Lock())

        async def execute() -> StoryNode:
            async with lock:
                if navigation_epoch is not None and run.navigation_epoch != navigation_epoch:
                    raise ValueError("STALE_NODE: 此请求属于回退前的选择")
                if request_id:
                    receipt = run.choice_receipts.get(request_id)
                    if receipt:
                        if receipt["fingerprint"] != fingerprint:
                            raise ValueError("CHOICE_REQUEST_CONFLICT")
                        if receipt["navigation_epoch"] != run.navigation_epoch:
                            raise ValueError("STALE_NODE: 此请求属于回退前的选择")
                        return run.tree.nodes[receipt["node_id"]]
                if not request_id and not minigame_session_id:
                    current = run.tree.nodes.get(run.tree.current_node_id)
                    if current and current.parent_id == node_id and (
                        (choice_id and current.choice_id_from == choice_id)
                        or (custom_choice and current.is_custom_choice and current.chosen_from_label == custom_choice.strip())
                    ):
                        return current
                checkpoint_stop = asyncio.Event()
                checkpoint = asyncio.create_task(self._checkpoint_loop(run, request_id, checkpoint_stop)) if request_id else None
                try:
                    return await asyncio.wait_for(self._choose_once(
                        run, node_id, choice_id, custom_choice=custom_choice,
                        minigame_session_id=minigame_session_id,
                        request_id=request_id, fingerprint=fingerprint,
                    ), timeout=240)
                finally:
                    if checkpoint:
                        checkpoint_stop.set()
                        await asyncio.gather(checkpoint, return_exceptions=True)
                        await self._checkpoint_choice(run, request_id)

        if not request_id:
            return await execute()
        key = (run.run_id, request_id)
        # Each caller validates its payload under the navigation lock. Shield the
        # operation from HTTP disconnects; receipts are saved with the node.
        task = self._choice_requests.get(key)
        if task is None:
            task = asyncio.create_task(execute())
            self._choice_requests[key] = task
            def cleanup(t: asyncio.Task[StoryNode]) -> None:
                if self._choice_requests.get(key) is t:
                    self._choice_requests.pop(key, None)
                if not t.cancelled():
                    t.exception()
            task.add_done_callback(cleanup)
        result = await asyncio.shield(task)
        receipt = run.choice_receipts.get(request_id)
        if not receipt or receipt["fingerprint"] != fingerprint:
            raise ValueError("CHOICE_REQUEST_CONFLICT")
        if receipt["navigation_epoch"] != run.navigation_epoch:
            raise ValueError("STALE_NODE: 此请求属于回退前的选择")
        return result

    async def _choose_once(
        self,
        run: StoryRun,
        node_id: str,
        choice_id: str | None = None,
        *,
        custom_choice: str | None = None,
        minigame_session_id: str | None = None,
        request_id: str | None = None,
        fingerprint: list[str] | None = None,
    ) -> StoryNode:
        assert run.intent is not None
        started = time.perf_counter()
        if run.tree.current_node_id != node_id:
            raise ValueError("STALE_NODE: 只能从当前活动节点推进故事")
        node = run.tree.nodes.get(node_id)
        if node is None:
            raise KeyError(f"节点不存在: {node_id}")

        clean_custom = (custom_choice or "").strip()
        if clean_custom:
            if minigame_session_id:
                raise ValueError("MINIGAME_SESSION_CANNOT_AUTHORIZE_CUSTOM_CHOICE")
            if any(choice.minigame is not None for choice in node.choices):
                raise ValueError("MINIGAME_REQUIRED: 当前节点存在小游戏门禁，不能用自定义分支绕过")
            if len(clean_custom) < 2 or len(clean_custom) > 120:
                raise ValueError("自定义分支内容长度需在 2~120 字之间")
            is_custom = True
            chosen_label = clean_custom
            effective_choice_id = self._effective_choice_id(None, clean_custom, request_id)
        elif choice_id:
            choice = next((c for c in node.choices if c.choice_id == choice_id), None)
            if choice is None:
                raise KeyError(f"选项不存在: {choice_id}")
            is_custom = False
            chosen_label = choice.label
            effective_choice_id = choice.choice_id
            self._validate_minigame_authorization(
                run, node, effective_choice_id, minigame_session_id
            )
        else:
            raise ValueError("必须提供 choice_id 或 custom_choice")

        if run.pending_choice and not request_id:
            raise ValueError("CHOICE_PENDING: 已有未完成的选择，请使用原请求继续")
        if request_id:
            async with self.run_lock(run.run_id):
                pending = run.pending_choice
                if pending and (pending.get("request_id") != request_id or pending.get("fingerprint") != fingerprint):
                    raise ValueError("CHOICE_PENDING: 已有未完成的选择，请继续生成或回退")
                if pending is None:
                    run.pending_choice = {
                        "request_id": request_id, "fingerprint": fingerprint,
                        "node_id": node_id, "effective_choice_id": effective_choice_id,
                        "navigation_epoch": run.navigation_epoch, "draft": {},
                    }
                    await self._persist_run(run)
                elif pending.get("draft"):
                    draft = self._branch_draft(run.run_id, node_id, effective_choice_id)
                    saved = pending["draft"]
                    if not draft.get("pages"):
                        draft.update({k: saved[k] for k in ("pages", "plan", "body_complete") if k in saved})
                    if not draft.get("decision") and saved.get("decision"):
                        recovered = BranchRetrievalDecision.model_validate(saved["decision"])
                        if isinstance(recovered.digest, dict):
                            recovered.digest = SourceDigest.model_validate(recovered.digest)
                        draft["decision"] = recovered

        # 先取消未选中的兄弟在途预生成任务（自定义分支取消当前节点下全部预生成）
        await self.cancel_prefetch(
            run.run_id,
            parent_node_id=node_id,
            keep_choice_id=None if is_custom else effective_choice_id,
            await_cancelled=False,
        )

        child: StoryNode | None = None
        decision_built: BranchRetrievalDecision | None = None
        if not is_custom:
            cached = self._find_cached_child(run, node_id, effective_choice_id)
            if cached is not None:
                cached.prefetched = True
                child = cached
            else:
                inflight = self._prefetch_tasks.get(
                    (run.run_id, node_id, effective_choice_id)
                )
                if inflight is not None:
                    try:
                        built = await asyncio.shield(inflight)
                        built.prefetched = True
                        child = built
                    except asyncio.CancelledError:
                        if not inflight.cancelled():
                            raise
                        child = None
                    except Exception:
                        child = None

        if child is None:
            snapshot = run.model_copy(deep=True)
            child, decision_built = await self._build_child_node(
                snapshot,
                snapshot.tree.nodes[node_id],
                choice_id=effective_choice_id,
                chosen_label=chosen_label,
                is_custom=is_custom,
                prefetched=False,
            )

        async with self.run_lock(run.run_id):
            if run.tree.current_node_id != node_id:
                if minigame_session_id:
                    session = run.minigame_sessions.get(minigame_session_id)
                    if session is not None and session.status in {"passed", "failed"}:
                        session.status = "invalidated"
                        await self._persist_run(run)
                raise ValueError("STALE_NODE: 节点已变化，旧选择不能再次推进")
            if minigame_session_id:
                self._validate_minigame_authorization(
                    run, node, effective_choice_id, minigame_session_id
                )
            if not child.narrative.strip() and not any(page.strip() for page in child.pages):
                raise RuntimeError("后续剧情正文为空，请继续原选择")
            if child.node_id not in run.tree.nodes:
                run.tree.add(child)
            if (
                decision_built is not None
                and decision_built.matched
                and decision_built.post is not None
                and run.blueprint is not None
            ):
                run.blueprint.pending_branch_posts[child.node_id] = decision_built.post

            # 仅在玩家真实进入该分支后才提交账本、蓝图日志与兄弟冻结
            run.tree.current_node_id = child.node_id
            if child.narrative_gap is not None:
                run.narrative_gap = child.narrative_gap
            if request_id:
                run.choice_receipts[request_id] = {
                    "node_id": child.node_id, "fingerprint": fingerprint,
                    "navigation_epoch": run.navigation_epoch,
                }
                run.pending_choice = None
            self._mark_entered_node(run, child.node_id)
            self._commit_ledger_delta(run, child)
            self._invalidate_minigame_sessions(
                run, node_id=node_id, except_session_id=minigame_session_id
            )
            if minigame_session_id:
                session = run.minigame_sessions.get(minigame_session_id)
                if session is None or session.status not in {"passed", "failed"}:
                    raise ValueError("MINIGAME_SESSION_NOT_VERIFIED")
                session.status = "committed"
                session.next_node_id = child.node_id
                session.completed_at = utc_now()
            run.tree.freeze_siblings_of(child.node_id)

            if run.blueprint is not None and not child.is_ending:
                if child.validation_report:
                    run.blueprint.validation_logs.append(
                        {
                            "step_index": child.depth,
                            "branch_id": (child.branch_point or {}).get("branch_id", ""),
                            "chosen_from_label": child.chosen_from_label,
                            **child.validation_report,
                        }
                    )
                if child.branch_retrieval:
                    run.blueprint.branch_retrieval_logs.append(
                        {
                            "step_index": child.depth,
                            "node_id": child.node_id,
                            "chosen_from_label": child.chosen_from_label,
                            "is_custom_choice": child.is_custom_choice,
                            **child.branch_retrieval,
                        }
                    )

            self._apply_bgm(run, child)
            if child.is_ending:
                self._finalize_ending(run, child)
                await self._persist_run(run)
            else:
                run.updated_at = utc_now()
                await self._persist_run(run)

        self._branch_drafts.pop((run.run_id, node_id, effective_choice_id), None)
        await self._enrich_node_speech_segments(run, child)
        self._schedule_image(run, child)
        logger.info("choice_latency run=%s node=%s prefetch_hit=%s ms=%.1f",
                    run.run_id, node_id, child.prefetched, (time.perf_counter()-started)*1000)
        if child.is_ending:
            await self.cancel_prefetch(run.run_id, await_cancelled=True)
            return child

        self.schedule_lookahead(run, child)
        return child

    @staticmethod
    def _validate_minigame_authorization(
        run: StoryRun,
        node: StoryNode,
        resolved_choice_id: str,
        session_id: str | None,
    ) -> None:
        choice = next(
            (item for item in node.choices if item.choice_id == resolved_choice_id),
            None,
        )
        if session_id is None:
            has_gate = any(item.minigame is not None for item in node.choices)
            is_reserved_failure = any(
                item.minigame is not None
                and item.minigame.failure_choice_id == resolved_choice_id
                for item in node.choices
            )
            is_custom = resolved_choice_id == "custom"
            if (
                (choice is not None and choice.minigame is not None)
                or is_reserved_failure
                or (is_custom and has_gate)
            ):
                raise ValueError("MINIGAME_REQUIRED: 请先完成该选项对应的小游戏")
            return

        session = run.minigame_sessions.get(session_id)
        expires_at = (
            session.expires_at
            if session is not None and session.expires_at.tzinfo is not None
            else session.expires_at.replace(tzinfo=timezone.utc) if session is not None else None
        )
        if (
            session is None
            or session.run_id != run.run_id
            or session.node_id != node.node_id
            or session.status not in {"passed", "failed"}
            or not session.submitted_answer_hash
            or (expires_at is not None and utc_now() >= expires_at)
        ):
            raise ValueError("MINIGAME_SESSION_NOT_VERIFIED")
        original = next(
            (item for item in node.choices if item.choice_id == session.choice_id),
            None,
        )
        if original is None or original.minigame is None:
            raise ValueError("MINIGAME_CONFIG_NOT_FOUND")
        expected_resolved = (
            session.choice_id if session.result == "passed" else session.failure_choice_id
        )
        if (
            original.minigame.failure_choice_id != session.failure_choice_id
            or session.resolved_choice_id != expected_resolved
            or resolved_choice_id != expected_resolved
        ):
            raise ValueError("MINIGAME_RESOLVED_CHOICE_MISMATCH")

    # ---------------- 回退与分支历程回看 ----------------

    def _rebuild_ledger_for_path(self, run: StoryRun, target_node_id: str) -> None:
        """按目标路径从头确定性重建因果账本与蓝图记录，彻底消除被回退分支的事实残留。"""
        assert run.intent is not None
        path_ids = run.tree.path_to(target_node_id)
        path_set = set(path_ids)
        target_node = run.tree.nodes.get(target_node_id)
        max_depth = target_node.depth if target_node is not None else 0

        prev_voice_by_id = {
            p.person_id: p.voice_id
            for p in run.ledger.persons
            if p.person_id and p.voice_id
        }
        name_counts: dict[str, int] = {}
        for p in run.ledger.persons:
            key = (p.name or "").strip()
            if key:
                name_counts[key] = name_counts.get(key, 0) + 1
        prev_voice_by_unique_name = {
            (p.name or "").strip(): p.voice_id
            for p in run.ledger.persons
            if (p.name or "").strip()
            and p.voice_id
            and name_counts.get((p.name or "").strip(), 0) == 1
        }
        prev_protag = next(
            (p for p in run.ledger.persons if PersonRecord.normalized_role(p.role) == "protagonist"),
            None,
        )
        prev_protag_voice = prev_protag.voice_id if prev_protag else None
        run.ledger.timeline = []
        run.ledger.events = []
        run.ledger.causality = []
        run.ledger.persons = []
        if run.blueprint and run.blueprint.protagonist_prototype:
            self._apply_prototype_to_ledger(run, run.blueprint.protagonist_prototype)
        else:
            self._anchor_opening(run)
        if prev_protag is not None:
            new_protag = next(
                (p for p in run.ledger.persons if PersonRecord.normalized_role(p.role) == "protagonist"),
                None,
            )
            if new_protag is not None:
                if prev_protag.user_description is not None:
                    new_protag.user_description = prev_protag.user_description
                new_protag.appearance = prev_protag.appearance
                if prev_protag.first_seen_node:
                    new_protag.first_seen_node = prev_protag.first_seen_node
                if prev_protag_voice:
                    new_protag.voice_id = prev_protag_voice

        kept_source_ids: set[str] = set()
        for nid in path_ids:
            node = run.tree.nodes.get(nid)
            if node is None:
                continue
            self._commit_ledger_delta(run, node)
            kept_source_ids.update(sid for sid in node.source_ids if sid)

        for person in run.ledger.persons:
            if person.person_id in prev_voice_by_id:
                person.voice_id = prev_voice_by_id[person.person_id]
            else:
                name_key = (person.name or "").strip()
                if name_key in prev_voice_by_unique_name:
                    person.voice_id = prev_voice_by_unique_name[name_key]

        if run.blueprint is not None:
            run.blueprint.branch_retrieval_logs = [
                item
                for item in run.blueprint.branch_retrieval_logs
                if str(item.get("node_id") or "") in path_set
            ]
            run.blueprint.validation_logs = [
                item
                for item in run.blueprint.validation_logs
                if int(item.get("step_index") or 0) <= max_depth
            ]
            run.blueprint.branch_fetched_posts = [
                post
                for post in run.blueprint.branch_fetched_posts
                if post.content_id in kept_source_ids
            ]

    def path_history(self, run: StoryRun) -> list[dict[str, Any]]:
        """返回从根节点到当前节点的完整历程快照，供前端右侧回看轨道与只读复盘面板渲染。"""
        cur_id = run.tree.current_node_id
        if not cur_id or cur_id not in run.tree.nodes:
            return []
        path_ids = run.tree.path_to(cur_id)
        tl_by_node = {t.node_id: t for t in run.ledger.timeline if t.node_id}
        entered = set(run.entered_node_ids)

        items: list[dict[str, Any]] = []
        for idx, nid in enumerate(path_ids):
            node = run.tree.nodes.get(nid)
            if node is None:
                continue
            next_nid = path_ids[idx + 1] if idx + 1 < len(path_ids) else None
            next_node = run.tree.nodes.get(next_nid) if next_nid else None
            tl_rec = tl_by_node.get(nid)
            other_explored = sum(
                1
                for cid in run.tree.children.get(nid, [])
                if cid != next_nid and cid in entered
            )
            summary = (
                tl_rec.description
                if tl_rec and tl_rec.description
                else (node.pages[-1][:68] if node.pages else node.narrative[:68])
            )
            items.append(
                {
                    "node_id": node.node_id,
                    "depth": node.depth,
                    "stage_kind": node.stage_kind,
                    "chosen_from_label": node.chosen_from_label,
                    "is_custom_choice": node.is_custom_choice,
                    "is_ending": node.is_ending,
                    "is_current": node.node_id == cur_id,
                    "time_marker": tl_rec.when if tl_rec and tl_rec.when else (
                        "开局" if node.depth == 0 else f"第{node.depth + 1}幕"
                    ),
                    "summary": summary,
                    "narrative": node.narrative,
                    "pages": list(node.pages),
                    "genre": node.genre,
                    "visual": node.visual.model_dump(mode="json") if node.visual else None,
                    "visual_plan": node.visual_plan.model_dump(mode="json") if node.visual_plan else None,
                    "bgm": node.bgm.model_dump(mode="json") if node.bgm else None,
                    "speech_segments": [seg.model_dump(mode="json") for seg in node.speech_segments],
                    "choices": [c.model_dump() for c in node.choices],
                    "next_chosen_label": next_node.chosen_from_label if next_node else "",
                    "next_choice_id": next_node.choice_id_from if next_node else "",
                    "next_is_custom_choice": bool(next_node.is_custom_choice) if next_node else False,
                    "branch_retrieval": node.branch_retrieval,
                    "other_explored_count": other_explored,
                }
            )
        return items

    async def rewind(
        self, run: StoryRun, target_node_id: str | None = None
    ) -> StoryNode:
        async with self._navigation_locks.setdefault(run.run_id, asyncio.Lock()):
            return await self._rewind_once(run, target_node_id)

    async def _rewind_once(
        self, run: StoryRun, target_node_id: str | None = None
    ) -> StoryNode:
        """回退到上一个分支或指定的历史祖先节点，并同步回滚账本与恢复其余预设预生成。"""
        assert run.intent is not None
        cur_id = run.tree.current_node_id
        cur_node = run.tree.nodes.get(cur_id)
        if cur_node is None:
            raise KeyError(f"当前节点不存在: {cur_id}")

        await self.cancel_prefetch(run.run_id, await_cancelled=True)

        if not target_node_id:
            if not cur_node.parent_id:
                raise ValueError("ALREADY_AT_ROOT: 当前已在开局第一个分支点，无法继续回退")
            target_id = cur_node.parent_id
        else:
            if target_node_id not in run.tree.nodes:
                raise KeyError(f"目标节点不存在: {target_node_id}")
            target_id = target_node_id

        if target_id == cur_id:
            if run.pending_choice:
                async with self.run_lock(run.run_id):
                    run.pending_choice = None
                    run.navigation_epoch += 1
                    await self._persist_run(run)
            return cur_node

        old_path = run.tree.path_to(cur_id)
        if target_id not in old_path:
            # 若回退到当前树中已存在的另一条分支历史节点，使用其祖先链
            new_ancestors = set(run.tree.path_to(target_id))
            abandoned_child_id: str | None = None
        else:
            idx = old_path.index(target_id)
            abandoned_child_id = old_path[idx + 1] if idx + 1 < len(old_path) else None
            new_ancestors = set(old_path[: idx + 1])

        async with self.run_lock(run.run_id):
            target_node = run.tree.nodes[target_id]
            self._invalidate_minigame_sessions(run)
            run.tree.current_node_id = target_id
            run.last_played_at = utc_now()
            run.navigation_epoch += 1
            run.pending_choice = None
            run.narrative_gap = target_node.narrative_gap or run.tree.nodes[run.tree.root_id].narrative_gap

            abandoned_subtree = (
                run.tree.subtree_ids(abandoned_child_id) if abandoned_child_id else set()
            )
            # 目标节点下未选且未探入的预生成叶节点恢复 active，已被回退放弃的子分支整棵标 frozen
            entered_set = set(run.entered_node_ids)
            restorable_leaves = {
                cid
                for cid in run.tree.children.get(target_id, [])
                if cid != abandoned_child_id
                and cid not in abandoned_subtree
                and (cn := run.tree.nodes.get(cid)) is not None
                and not cn.is_custom_choice
                and not run.tree.children.get(cid)
                and cid not in entered_set
            }

            for nid in list(run.tree.nodes.keys()):
                if nid == target_id:
                    run.tree.frozen[nid] = "current"
                elif nid in abandoned_subtree:
                    run.tree.frozen[nid] = "frozen"
                elif nid in new_ancestors or nid in restorable_leaves:
                    run.tree.frozen[nid] = "active"
                else:
                    run.tree.frozen[nid] = "frozen"

            self._rebuild_ledger_for_path(run, target_id)

            if not target_node.is_ending:
                run.status = "running"
                run.ending_text = ""
                run.sources = []
                run.updated_at = utc_now()
            else:
                self._finalize_ending(run, target_node)
            await self._persist_run(run)

        if not target_node.is_ending:
            self.schedule_lookahead(run, target_node)

        return target_node

    # ---------------- 辅助与上下文拼装 ----------------

    @staticmethod
    def _ensure_paginated_pages(
        text: str,
        *,
        pack: Any,
        pages_range: tuple[int, int],
        page_chars: tuple[int, int],
        theme: str,
        step_index: int,
        is_ending: bool = False,
        protagonist_name: str = "你",
        allow_heuristic_padding: bool = False,
    ) -> list[str]:
        from .compose_agent import _GENRE_HEURISTIC_SCENES

        lo, hi = max(1, pages_range[0]), max(pages_range[0], pages_range[1])
        cleaned = normalize_narrative_paragraphs(_de_ai(text, pack))
        pages = _split_pages(cleaned, pages_range, page_chars)
        pages = [p for p in pages if p.strip()]

        if allow_heuristic_padding and len(pages) < lo:
            cfg = _GENRE_HEURISTIC_SCENES.get(pack.genre_id, _GENRE_HEURISTIC_SCENES["realistic"])
            # 一页一镜后 lo 从 5 提到 8，补位素材也要够 10 条，
            # 否则规则兜底最补到 5 页，凑不满下限（旧测试就是这样暴露出来的）。
            fillers = (
                [p.format(name=protagonist_name) for p in cfg["ending_pages"]]
                if is_ending
                else [
                    cfg["openers"][(step_index + 1) % len(cfg["openers"])],
                    cfg["middle"],
                    cfg["hooks"][step_index % len(cfg["hooks"])],
                    f"围绕「{theme[:20]}」这件牵动全局的事，眼前的每一分成本和关系变化都容不得含糊。",
                    "天色沉下来后，你把桌上的账本和消息再翻了一遍，停在必须表态的这一刻。",
                    "你没有立刻回答，先把手边能确认的几件事在心里排了一遍轻重。",
                    "窗外的光又暗了一层，屋里只剩钟表走针的声音，像在催一个不能含糊的决定。",
                    "这一路上你见过太多把话说得漂亮、最后却没人负责的人，所以你更信自己核过的细节。",
                    "手机屏幕亮了一下又暗下去，你没有去看——有些答案，其实你已经写在了心里。",
                    "真正让你停下来的不是风险本身，而是你清楚这一步迈出去，就再没有回头的余地。",
                ]
            )
            idx = 0
            while len(pages) < lo and idx < len(fillers):
                cand = _de_ai(fillers[idx], pack).strip()
                if cand and cand not in pages:
                    pages.append(cand)
                idx += 1
        return pages[:hi]

    def _resolve_prototype(self, run: StoryRun) -> ProtagonistPrototype:
        if run.blueprint and run.blueprint.protagonist_prototype:
            return run.blueprint.protagonist_prototype
        anchor = run.ledger.anchor
        return ProtagonistPrototype(
            # 与开局锚点同源：优先既有名字，否则按本局种子现场取，避免写死某一姓名。
            name=anchor.protagonist_name or pick_protagonist_name(seed=run.run_id),
            gender=anchor.gender or "不指定",
            age=anchor.age or "26岁",
            identity=anchor.identity or "",
            background=anchor.background or "",
        )

    def _build_continuity_context(
        self,
        run: StoryRun,
        current_node: StoryNode,
        prototype: ProtagonistPrototype,
        genre_id: str,
    ) -> ContinuityContext:
        assert run.intent is not None
        path_ids = run.tree.path_to(current_node.node_id)
        events_by_node: dict[str, EventRecord] = {}
        active_tags: set[str] = set()
        for ev in list(run.ledger.events):
            if run.ledger.scope_matches(ev.path_scope, current_node.path_id):
                active_tags.update(ev.added_tags)
                active_tags.difference_update(ev.removed_tags)
            if ev.node_id:
                events_by_node[ev.node_id] = ev
        timeline_by_node = {t.node_id: t for t in list(run.ledger.timeline) if t.node_id}

        past_events: list[TimelineEventRecord] = []
        past_choices: list[str] = []
        for seq_idx, nid in enumerate(path_ids, start=1):
            n = run.tree.nodes.get(nid)
            if n is None:
                continue
            if n.chosen_from_label:
                past_choices.append(n.chosen_from_label)
            ev_rec = events_by_node.get(nid)
            tl_rec = timeline_by_node.get(nid)
            past_events.append(
                TimelineEventRecord(
                    seq=seq_idx,
                    step_index=n.depth,
                    chosen_action=n.chosen_from_label or ("开局" if n.depth == 0 else ""),
                    narrative_excerpt=n.narrative[-320:],
                    facts=[ev_rec.fact] if ev_rec and ev_rec.fact else [],
                    time_marker=tl_rec.when if tl_rec else "",
                )
            )
        return ContinuityContext(
            protagonist_summary=f"{prototype.name}，{prototype.gender}，{prototype.age}，{prototype.identity}。{prototype.background}",
            ooc_redlines=list(prototype.ooc_redlines),
            world=run.intent.world,
            genre=genre_id,
            step_index=current_node.depth,
            total_stages=run.budget.target_nodes,
            phase_score=current_node.phase_score,
            active_tags=active_tags,
            past_events=past_events,
            past_choices=past_choices,
            current_narrative=current_node.narrative,
            established_facts=run.ledger.fact_snapshot(current_node.path_id, limit=12),
        )

    @staticmethod
    def _collected_source_ids(run: StoryRun) -> list[str]:
        if run.blueprint and run.blueprint.collected_posts:
            return [p.content_id for p in run.blueprint.collected_posts if p.content_id]
        return []

    def _walked_count(self, run: StoryRun) -> int:
        return len(run.tree.path_to(run.tree.current_node_id))

    def _current_depth(self, run: StoryRun) -> int:
        cur = run.tree.nodes.get(run.tree.current_node_id)
        return cur.depth if cur is not None else 0

    def _current_stage_kind(self, run: StoryRun) -> StageKind:
        return run.budget.stage_for_depth(self._current_depth(run))

    # ---------------- 账本写回 ----------------

    def _commit_ledger_delta(self, run: StoryRun, node: StoryNode) -> None:
        """将当前已进入节点的账本增量与配角卡片写回三表（时间线与人物写回幂等解耦）。"""
        already_written = any(t.node_id == node.node_id for t in run.ledger.timeline)
        path = node.path_id
        # 伏笔落账：拼接/续写 Agent 回传的新埋与回收，只在首次写回时处理，保证幂等
        if not already_written and node.foreshadow_delta:
            run.ledger.apply_foreshadow_delta(node.foreshadow_delta, node.node_id, path)
        if not already_written:
            seq = len([
                t for t in run.ledger.timeline
                if run.ledger.scope_matches(t.path_scope, path)
            ]) + 1

            if node.ledger_delta:
                delta = LedgerDelta.model_validate(node.ledger_delta)
            else:
                choice_prefix = f"选择「{node.chosen_from_label}」后：" if node.chosen_from_label else ""
                delta = LedgerDelta(
                    time_marker="开局" if node.depth == 0 else f"第{seq}阶段",
                    timeline_summary=f"{choice_prefix}{node.narrative[-60:]}",
                    facts=[f"走到第{seq}段时：{choice_prefix}{node.narrative[-60:]}"],
                    cause_effect=f"选择「{node.chosen_from_label or '开局'}」推动当前局面",
                )

            if node.narrative or delta.timeline_summary:
                run.ledger.timeline.append(TimelineRecord(
                    event_id=_new_id("t"),
                    seq=seq,
                    node_id=node.node_id,
                    description=delta.timeline_summary or node.narrative[-60:],
                    when=delta.time_marker,
                    path_scope=path,
                ))
                fact_text = "；".join(delta.facts) if delta.facts else (delta.timeline_summary or node.narrative[-60:])
                run.ledger.events.append(EventRecord(
                    fact_id=_new_id("f"),
                    fact=fact_text,
                    node_id=node.node_id,
                    source_ids=list(node.source_ids),
                    cause=delta.cause_effect,
                    path_scope=path,
                    added_tags=list(delta.added_tags),
                    removed_tags=list(delta.removed_tags),
                ))

            # 更新主角已表现行为与配角演化/新出场记录
            protagonist_rec = next((p for p in run.ledger.persons if p.person_id == "p-protagonist"), None)
            protag_name = protagonist_rec.name if protagonist_rec else run.ledger.anchor.protagonist_name or "主角"
            if protagonist_rec and delta.protagonist_behavior:
                if delta.protagonist_behavior not in protagonist_rec.observed_behaviors:
                    protagonist_rec.observed_behaviors.append(delta.protagonist_behavior)

            _generic_pronouns = {"你", "我", "他", "她", "它", "我们", "你们", "他们", "她们", "对方", "自己", "主角"}
            _pool_placeholder_names = frozenset((*_NAMES, *_FEMALE_CHAR_NAMES, *_MALE_CHAR_NAMES))
            cur_narrative_text = node.narrative or ""
            prior_story_text = " ".join(
                [
                    *(str(getattr(t, "description", "") or "") for t in run.ledger.timeline),
                    *(str(getattr(e, "fact", "") or "") for e in run.ledger.events),
                ]
            )

            for char_info in delta.new_characters:
                cname = str(char_info.get("name") or "").strip()
                if not cname or cname == protag_name or cname in {"你", "我", "我们", "你们", "主角", "自己"}:
                    continue
                aliases = [
                    str(a).strip()
                    for a in (char_info.get("aliases") or [])
                    if str(a).strip() and str(a).strip() not in _generic_pronouns
                ]
                traits = [str(t).strip() for t in (char_info.get("traits") or []) if str(t).strip()]
                behavior = re.sub(r"\s+", " ", str(char_info.get("behavior") or "").strip()).strip("。，,;；、：:「」\"' ")
                rel = str(char_info.get("relationship") or "").strip()
                age_val = str(char_info.get("age") or "").strip()[:16]
                identity_val = str(char_info.get("identity") or "").strip()
                existing = next(
                    (
                        p
                        for p in run.ledger.persons
                        if run.ledger.scope_matches(p.path_scope, path)
                        and (
                            p.name == cname
                            or cname in [al for al in p.aliases if al not in _generic_pronouns]
                            or any(
                                al not in _generic_pronouns
                                and (al == p.name or al in [ex_al for ex_al in p.aliases if ex_al not in _generic_pronouns])
                                for al in aliases
                            )
                        )
                    ),
                    None,
                )
                raw_char_gender = str(char_info.get("gender") or "").strip()
                norm_char_gender = (
                    "女"
                    if raw_char_gender.lower() in {"女", "女性", "female", "f", "woman", "girl"}
                    else ("男" if raw_char_gender.lower() in {"男", "男性", "male", "m", "man", "boy"} else "")
                )
                cname_in_narrative = bool(
                    cname and cur_narrative_text and cname in cur_narrative_text and not is_placeholder_character_name(cname)
                )
                if existing is None and cname_in_narrative:
                    placeholder_candidates = [
                        p
                        for p in run.ledger.persons
                        if PersonRecord.normalized_role(p.role) != "protagonist"
                        and run.ledger.scope_matches(p.path_scope, path)
                        and p.name
                        and p.name not in cur_narrative_text
                        and p.name not in prior_story_text
                        and (
                            p.name in _pool_placeholder_names
                            or is_placeholder_character_name(p.name)
                            or any(is_placeholder_character_name(al) for al in p.aliases)
                        )
                        and (not norm_char_gender or not p.gender or p.gender == norm_char_gender)
                    ]
                    if len(placeholder_candidates) == 1:
                        existing = placeholder_candidates[0]
                if existing is not None:
                    if cname_in_narrative and existing.name != cname and existing.name not in cur_narrative_text:
                        old_existing_name = existing.name
                        existing.name = cname
                        if (existing.identity or "").strip() in ("", old_existing_name):
                            existing.identity = identity_val or cname
                            existing.identity_hint = identity_val or cname
                        existing.aliases = [al for al in existing.aliases if al != cname]
                    if norm_char_gender and not (existing.gender or "").strip():
                        existing.gender = norm_char_gender
                        if not (existing.appearance.gender or "").strip():
                            existing.appearance.gender = "女性" if norm_char_gender == "女" else "男性"
                    if age_val and not (existing.age or "").strip():
                        existing.age = age_val
                        if not (existing.appearance.age_range or "").strip():
                            existing.appearance.age_range = age_val
                    if identity_val and (not (existing.identity or "").strip() or existing.identity == existing.name):
                        existing.identity = identity_val
                        existing.identity_hint = identity_val
                    for al in aliases:
                        if al and al not in _generic_pronouns and al != existing.name and al not in existing.aliases:
                            existing.aliases.append(al)
                    for tr in traits:
                        if tr not in existing.traits:
                            existing.traits.append(tr)
                    if behavior and behavior not in existing.observed_behaviors:
                        existing.observed_behaviors.append(behavior)
                    if rel and protag_name not in existing.relationships:
                        existing.relationships[protag_name] = rel
                    if not existing.first_seen_node:
                        existing.first_seen_node = node.node_id
                else:
                    run.ledger.persons.append(PersonRecord(
                        person_id=_new_id("p"),
                        name=cname,
                        aliases=aliases,
                        role=str(char_info.get("role") or "supporting"),
                        gender=norm_char_gender,
                        age=age_val,
                        identity=identity_val or cname,
                        identity_hint=identity_val or cname,
                        traits=traits,
                        relationships={protag_name: rel} if rel else {},
                        observed_behaviors=[behavior] if behavior else [],
                        appearance=AppearanceProfile(
                            gender=("女性" if norm_char_gender == "女" else ("男性" if norm_char_gender == "男" else None)),
                            age_range=age_val or None,
                        ),
                        first_seen_node=node.node_id,
                        locked=False,
                        path_scope=path,
                        path_scopes=[path],
                    ))

            if delta.cause_effect and delta.cause_effect not in run.ledger.causality:
                run.ledger.causality.append(delta.cause_effect)
            for sid in node.source_ids:
                if sid:
                    note = f"采用真实素材 {sid} 作为本段的经历依据"
                    if note not in run.ledger.causality:
                        run.ledger.causality.append(note)

        # 人物写回与时间线幂等检查分离：已存在 timeline 时也必须补齐人物档案。
        registry = CharacterRegistry(run.ledger)
        for card in node.character_cards:
            card.path_id = card.path_id or path
            card.source_node_id = card.source_node_id or node.node_id
            person = registry.register(card, path_id=path)
            card.character_id = person.person_id

        ensure_ledger_persons_named(run.ledger, seed_prefix=run.run_id, narrative=node.narrative or "")
        reconcile_ledger_names_with_narrative(run.ledger, node.narrative or "", path_id=path)
        backfill_ledger_person_genders(run.ledger, node.narrative or "", path_id=path)
        for card in node.character_cards:
            if card.character_id:
                p = next((item for item in run.ledger.persons if item.person_id == card.character_id), None)
                if p is not None and p.name:
                    card.name = p.name

        node.speech_segments = build_speech_segments(
            node_id=node.node_id,
            pages=node.pages,
            narrative=node.narrative,
            ledger=run.ledger,
            path_id=path,
        )
        sync_segment_speakers_to_ledger(
            run.ledger,
            node.speech_segments,
            path_id=path,
            node_id=node.node_id,
            narrative=node.narrative or "",
        )
        try:
            ensure_story_voice_bindings(
                run,
                node.speech_segments,
                path_id=path,
                node_id=node.node_id,
                narrative=node.narrative or "",
            )
        except Exception as exc:  # noqa: BLE001 - 音色绑定异常不阻断首包落库
            logger.warning("节点音色 1对1 初始化失败 node=%s: %s", node.node_id, exc)

        # 方案 C 分镜：复用刚生成的说话人结构 + 正文里的轻场景标记做确定性切片。
        # 不逐章调大模型、不改一个字；失败也只影响配图，正文照常可读。
        if node.pages:
            try:
                plan = self.visual_plan_agent.build_plan(
                    node_id=node.node_id,
                    pages=node.pages,
                    speech_segments=node.speech_segments,
                    bible=run.visual_bible,
                    scene_registry=run.scene_registry,
                    ledger=run.ledger,
                    path_id=path,
                )
                node.visual_plan = plan
                # 出图启用时先占位为 pending，前端据此知道要轮询等图；
                # 未启用时保持 None，前端直接纯文字，不做无谓轮询。
                if self._image_gen is not None:
                    from app.core.models import VisualAsset
                    node.visual = node.visual or VisualAsset(status="pending")
                # 场景登记表：新锚点记下关键词，后续章节同地点复用同一背景。
                for scene in plan.scenes:
                    if scene.anchor_id not in run.scene_registry:
                        run.scene_registry[scene.anchor_id] = {
                            "place": scene.place,
                            "time_of_day": scene.time_of_day,
                            "weather": scene.weather,
                            "prompt": scene.prompt,
                        }
            except Exception as exc:  # noqa: BLE001 - 分镜失败只影响配图，不挡叙事
                logger.warning("节点分镜生成失败，退回纯文字 node=%s: %s", node.node_id, exc)

        pending_post = (
            run.blueprint.pending_branch_posts.pop(node.node_id, None)
            if run.blueprint is not None
            else None
        )
        if pending_post is not None and run.blueprint is not None:
            if not any(p.content_id == pending_post.content_id for p in run.blueprint.branch_fetched_posts):
                run.blueprint.branch_fetched_posts.append(pending_post)

    @staticmethod
    def _needs_segment_upgrade(segments: list[SpeechSegment]) -> bool:
        from .protagonist_name import is_placeholder_character_name
        from .speech_segments import NARRATION_MAX_CHARS, group2_core_char_len

        if not segments or all(seg.beat_type is None for seg in segments):
            return True
        prev_seg: SpeechSegment | None = None
        for seg in segments:
            is_unknown = seg.character_id == "__unknown__" and seg.speaker_name == "???"
            # 主角在卡片里的合法署名就是「你」（character_id 为主角），它不是占位称谓；
            # 否则每次读档都会误判需要升级，重建卡片并反复触发大模型归属，永远收敛不了。
            is_protagonist_you = seg.speaker_name == "你" and bool(seg.character_id)
            if seg.beat_type in ("dialogue", "action", "expression") and not is_unknown and not is_protagonist_you and (
                not seg.speaker_name or not seg.character_id or is_placeholder_character_name(seg.speaker_name)
            ):
                if not seg.text.strip().startswith(("你的", "我的", "他的", "她的", "你们", "我们", "他们", "她们")):
                    return True
            if seg.beat_type == "inner" and (
                seg.speaker_name is not None or seg.character_id is not None or seg.speaker_type == "character"
            ):
                return True
            if seg.speaker_name and seg.speaker_name not in ("你", "???") and is_placeholder_character_name(seg.speaker_name):
                return True
            if seg.beat_type == "narration" and "【" in seg.text:
                return True
            if "】，" in seg.text or "】," in seg.text:
                return True
            if seg.beat_type in ("action", "expression") and not (
                seg.text.startswith("【") and seg.text.endswith("】")
            ):
                return True
            if re.search(
                r"【(?:数着|数了数|默默数着|伸手|回头|抬头|停下|顿了顿|歪头|点头|摇头|忽然开口|突然开口|(?:很|极|略微|微微)?(?:认真|平静|含糊|很快|轻声|小声|冷冷|淡淡|无奈)地)】",
                seg.text,
            ):
                return True
            if seg.text.endswith(("。", "，", ",", "；", ";", "：", ":", "、")):
                return True
            if (
                prev_seg is not None
                and prev_seg.page_index == seg.page_index
                and prev_seg.beat_type == "narration"
                and seg.beat_type == "narration"
                and len(prev_seg.text) + 1 + len(seg.text) <= NARRATION_MAX_CHARS
            ):
                return True
            if (
                prev_seg is not None
                and prev_seg.page_index == seg.page_index
                and prev_seg.beat_type == seg.beat_type
                and prev_seg.beat_type == "dialogue"
                and prev_seg.character_id
                and prev_seg.character_id == seg.character_id
                and not ("【" in prev_seg.text and "【" in seg.text)
                and min(group2_core_char_len(prev_seg.text), group2_core_char_len(seg.text)) <= 3
            ):
                return True
            prev_seg = seg
        return False

    async def _enrich_node_speech_segments(self, run: StoryRun, node: StoryNode) -> None:
        llm = getattr(self, "llm", None)
        if not node.speech_segments:
            return
        try:
            snapshot = [seg.model_copy(deep=True) for seg in node.speech_segments]
            path = node.path_id or "root"
            changed = False
            if llm is not None and getattr(llm, "is_live", False):
                changed = await attribute_speech_segments_with_llm(
                    llm,
                    pages=node.pages,
                    segments=snapshot,
                    ledger=run.ledger,
                    path_id=path,
                )
            synced = sync_segment_speakers_to_ledger(
                run.ledger,
                snapshot,
                path_id=path,
                node_id=node.node_id,
                narrative=node.narrative or "",
            )
            tts = TTSService()
            voices = await tts.fetch_voices_safe()
            bound = ensure_story_voice_bindings(
                run,
                snapshot,
                path_id=path,
                node_id=node.node_id,
                narrative=node.narrative or "",
                tts_service=tts,
                voices=voices,
            )
            if not changed and not synced and not bound:
                return
            async with self.run_lock(run.run_id):
                node.speech_segments = snapshot
                if node.pages:
                    node.visual_plan = self.visual_plan_agent.build_plan(
                        node_id=node.node_id,
                        pages=node.pages,
                        speech_segments=node.speech_segments,
                        bible=run.visual_bible,
                        scene_registry=run.scene_registry,
                        ledger=run.ledger,
                        path_id=path,
                    )
                run.updated_at = utc_now()
                await self._persist_run(run)
        except Exception as exc:  # noqa: BLE001 - 生成期署名补全失败不阻断剧情保存
            logger.warning("生成期卡片人物归属补全失败 node=%s: %s", node.node_id, exc)

    def _write_back_ledger(self, run: StoryRun, node: StoryNode) -> None:
        self._commit_ledger_delta(run, node)

    # ---------------- 结局判定 & 收束 ----------------

    def should_end(self, run: StoryRun) -> bool:
        walked = self._walked_count(run)
        quantity_ok = walked >= run.budget.ending_node_min
        current = run.tree.nodes.get(run.tree.current_node_id)
        quality_ok = bool(current and current.is_ending)
        stage_ok = self._current_stage_kind(run) == "ending"
        return (quantity_ok and stage_ok) or quality_ok

    def _finalize_ending(self, run: StoryRun, ending_node: StoryNode) -> None:
        run.tree.current_node_id = ending_node.node_id
        run.ending_text = ending_node.narrative
        run.sources = self.collect_sources(run)
        run.status = "completed"
        run.last_played_at = utc_now()
        run.updated_at = utc_now()

    async def finish(self, run: StoryRun) -> str:
        assert run.intent is not None
        await self.cancel_prefetch(run.run_id, await_cancelled=True)
        cur_id = run.tree.current_node_id
        cur_node = run.tree.nodes.get(cur_id)
        if cur_node is not None and cur_node.is_ending:
            self._finalize_ending(run, cur_node)
            return cur_node.narrative

        prototype = self._resolve_prototype(run)
        pack = select_genre(run.intent)
        ctx = (
            self._build_continuity_context(run, cur_node, prototype, pack.genre_id)
            if cur_node is not None
            else ContinuityContext(genre=pack.genre_id)
        )
        depth = (cur_node.depth + 1) if cur_node is not None else 0
        parent_path = cur_node.path_id if cur_node is not None else "root"
        ending_path = f"{parent_path}/ending"
        pages, narrative = await self.continuation_agent.write_final_ending(
            chosen_label="顺着当前的局面迈向收束",
            prototype=prototype,
            intent=run.intent,
            context_before=ctx,
            pages_per_node=run.budget.pages_per_node,
            page_chars=run.budget.page_chars,
            foreshadow_slice=run.ledger.foreshadow_snapshot(ending_path),
            structure_role=run.budget.structure_role_for_depth(depth),
        )
        ending_id = _new_id("node")
        ending_source_post_id = cur_node.narrative_source_post_id if cur_node is not None else None
        ending_cards = await self.appearance_agent.extract_character_cards(
            narrative,
            known_people=run.ledger.person_identity_index(ending_path),
            source_node_id=ending_id,
            path_id=ending_path,
            source_post_id=ending_source_post_id,
            source_slice_id=None,
        )
        ending = StoryNode(
            node_id=ending_id,
            run_id=run.run_id,
            parent_id=cur_id or None,
            depth=depth,
            path_id=ending_path,
            narrative=narrative,
            pages=pages,
            genre=pack.genre_id,
            choices=[],
            source_ids=self._collected_source_ids(run),
            narrative_source_post_id=ending_source_post_id,
            character_cards=ending_cards,
            stage_kind="ending",
            phase_score=0.95,
            is_ending=True,
        )
        async with self.run_lock(run.run_id):
            run.tree.add(ending)
            self._mark_entered_node(run, ending.node_id)
            self._commit_ledger_delta(run, ending)
            self._apply_bgm(run, ending)
            self._finalize_ending(run, ending)
            await self._persist_run(run)
        await self._enrich_node_speech_segments(run, ending)
        return ending.narrative

    def collect_sources(self, run: StoryRun) -> list[dict[str, Any]]:
        """Return attributable sources on the played path, marking AI and unknown items."""
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        active_path = [
            run.tree.nodes[nid]
            for nid in run.tree.path_to(run.tree.current_node_id)
            if nid in run.tree.nodes
        ]

        def add(card: dict[str, Any], node_id: str, role: str) -> None:
            sid = str(card.get("source_id") or "")
            if not sid or sid in seen:
                return
            seen.add(sid)
            out.append({**card, "node_id": node_id, "role": role})

        if run.blueprint:
            base_id = run.blueprint.base_post.content_id if run.blueprint.base_post else ""
            for idx, post in enumerate(run.blueprint.collected_posts):
                card = source_card(post)
                role = (
                    "AI 预测开篇"
                    if card["origin_kind"] == "ai_prediction"
                    else ("定基文" if post.content_id == base_id or idx == 0 else f"续集 {idx}")
                )
                add(card, run.tree.root_id or "blueprint", role)
            for post in run.blueprint.branch_fetched_posts:
                matched = next(
                    (n for n in active_path if post.content_id in n.source_ids),
                    None,
                )
                if matched is not None:
                    card = source_card(post)
                    add(card, matched.node_id, "分支补搜")

        for node in active_path:
            for card in node.source_refs:
                kind = card.get("origin_kind") or "unverified"
                role = "AI 预测续写" if kind == "ai_prediction" else "本幕素材"
                add(card, node.node_id, role)
            for sid in node.source_ids:
                if sid and sid not in seen:
                    # A legacy id without an original-post URL is NOT verified evidence.
                    add(unverified_source(sid), node.node_id, "来源待核实")
        return out

    # ---------------- 存档视图 ----------------

    def tree_view(self, run: StoryRun) -> dict[str, Any]:
        return {
            "run_id": run.run_id,
            "root_id": run.tree.root_id,
            "current_node_id": run.tree.current_node_id,
            "nodes": {
                nid: {
                    "node_id": n.node_id,
                    "parent_id": n.parent_id,
                    "depth": n.depth,
                    "path_id": n.path_id,
                    "choices": [c.model_dump() for c in n.choices],
                    "is_ending": n.is_ending,
                    "frozen_state": run.tree.frozen.get(nid, "active"),
                    "chosen_from_label": n.chosen_from_label,
                    "choice_id_from": n.choice_id_from,
                    "is_custom_choice": n.is_custom_choice,
                    "prefetched": n.prefetched,
                }
                for nid, n in run.tree.nodes.items()
            },
        }

    def node_view(self, run: StoryRun, node_id: str) -> dict[str, Any]:
        node = run.tree.nodes.get(node_id)
        if not node:
            return {}
        ready_choice_ids = [
            child.choice_id_from
            for cid in run.tree.children.get(node_id, [])
            if (child := run.tree.nodes.get(cid)) is not None
            and child.choice_id_from
            and not child.is_custom_choice
        ]
        return {
            **node.model_dump(mode="json"),
            "choices": [c.model_dump() for c in node.choices],
            "prefetch_ready_choice_ids": ready_choice_ids,
        }

    # ---------------- 通关分享海报与专属判词 ----------------

    @staticmethod
    def _extract_ending_quotes(text: str, *, limit: int = 3) -> list[str]:
        """从结局正文中提取 2~3 句适合放在海报上的干净余韵原句。"""
        from .archive_metadata import clean_opening

        cleaned = clean_opening(text or "")
        if not cleaned:
            return []
        banned_snippets = ("牵动全局的事", "把桌上的账本和消息再翻了一遍", "钟表走针的声音")
        candidates = [
            seg.strip(" \t\r\n—-")
            for seg in re.split(r"[。！？\n]+", cleaned)
            if seg and seg.strip()
        ]
        picked: list[str] = []
        seen: set[str] = set()
        for sent in candidates:
            if any(bad in sent for bad in banned_snippets):
                continue
            compact_len = len(re.sub(r"\s+", "", sent))
            if 14 <= compact_len <= 48:
                formatted = sent if sent.endswith(("。", "！", "？", "…")) else f"{sent}。"
                if formatted not in seen:
                    seen.add(formatted)
                    picked.append(formatted)
                    if len(picked) >= limit:
                        break
        if not picked and candidates:
            for sent in candidates:
                compact_len = len(re.sub(r"\s+", "", sent))
                if compact_len >= 8:
                    clipped = sent[:44].rstrip("，、；： ") + ("…" if len(sent) > 44 else "。")
                    if clipped not in seen:
                        seen.add(clipped)
                        picked.append(clipped)
                        if len(picked) >= limit:
                            break
        return picked

    async def generate_share_card(
        self,
        run: StoryRun,
        *,
        force_refresh_verdict: bool = False,
    ) -> dict[str, Any]:
        """组装已完结故事的海报元数据，并在首次或刷新时用 DeepSeek 生成并缓存专属通关判词。"""
        if run.status != "completed":
            raise ValueError("故事尚未完结，通关后即可生成分享海报")

        from .archive_metadata import archive_fields, clean_opening, genre_label
        from .pipeline.story_compose_agent import _prefer_deepseek_kwargs

        meta = archive_fields(run)
        pack = select_genre(run.intent)
        fallback_title = str(meta.get("title") or run.title or f"{pack.label} · 终章")
        cached_title = str(run.share_title or "").strip()
        title = cached_title or fallback_title
        genre_id = pack.genre_id
        g_label = genre_label(run)
        tone = str((run.intent.tone if run.intent else "") or pack.tone_hint or "")
        theme = str((run.intent.theme if run.intent else "") or "")

        history = self.path_history(run)
        choice_trail = [
            str(item.get("chosen_from_label") or "").strip()
            for item in history
            if int(item.get("depth") or 0) >= 1 and str(item.get("chosen_from_label") or "").strip()
        ][:4]

        ending_node = run.tree.nodes.get(run.tree.current_node_id or "")
        root_node = run.tree.nodes.get(run.tree.root_id or "")
        fallback_prefix = f"/bg-fallback/{genre_id}.webp"
        cover_url = ""
        for node in (ending_node, root_node):
            bg_url = str((node.visual.background.get("url") if node and node.visual and isinstance(node.visual.background, dict) else "") or "").strip()
            if bg_url and bg_url != fallback_prefix:
                cover_url = bg_url
                break
        if not cover_url:
            cover_url = f"/life-crossroads/covers/{genre_id}.webp"

        raw_ending = run.ending_text or (ending_node.narrative if ending_node else "")
        clean_end = clean_opening(raw_ending)
        ending_quotes = self._extract_ending_quotes(raw_ending, limit=3)

        verdict = str(run.share_verdict or "").strip()
        verdict_source = "cached" if (verdict and cached_title) else "fallback"
        verdict_error: str | None = None
        if (not verdict or not cached_title or force_refresh_verdict) and self.llm is not None and getattr(self.llm, "is_live", False):
            trail_text = " → ".join(choice_trail) if choice_trail else "直抵终章"
            act_recaps: list[str] = []
            for item in history:
                marker = str(item.get("time_marker") or f"第{int(item.get('depth') or 0) + 1}幕").strip()
                act_sum = re.sub(r"\s+", " ", str(item.get("summary") or "")).strip()
                if not act_sum:
                    act_sum = clean_opening(str(item.get("narrative") or ""))[:60]
                picked = str(item.get("chosen_from_label") or "").strip()
                prefix = f"[选：{picked}] " if picked else ""
                if act_sum:
                    act_recaps.append(f"- {marker}：{prefix}{act_sum[:72]}")
            story_arc = "\n".join(act_recaps[-8:]) or f"- 终局：{clean_end[:160]}"
            prompt = (
                f"原始存档名：《{fallback_title}》\n"
                f"题材与基调：{g_label} · {tone or '克制真实'}\n"
                f"核心主题：{theme or '人生选择'}\n"
                f"整局脉络：\n{story_arc}\n"
                f"关键抉择轨迹：{trail_text}\n"
                f"终章余韵：{clean_end[-480:]}\n\n"
                "请通览上面整段故事的起承转合、抉择代价与最终归宿，为分享海报同时创作一个「诗意故事名」和一句「通关判词」：\n"
                "【关于诗意故事名 title】\n"
                "1. 紧扣故事里的核心器物、意象、瞬间或宿命归处，像一部文艺电影片名或短篇小说题名，避免直接复用口水存档名；\n"
                "2. 凝练有余味，4~12 个汉字，不要加书名号《》、引号或标点（仅作气质参考：「风铃与第七年」「半盏未凉」「站台尽头的风」）。\n"
                "【关于通关判词 verdict】\n"
                "1. 必须是对**整个故事灵魂与命运落点**的总括性一句，而不是复述某一幕的流水账或摘抄对话；\n"
                "2. 气质要**附庸风雅、凝练隽永、一眼抓人（catching-eyes）**——善用对仗、意象反差或古典书卷/文艺电影题跋的锋利余韵（仅作气质参考：「一纸志愿压弯半生风雪，回首处万家灯火皆是归途」「暗潮起于旧案一角，步步落子终见孤灯长明」，严禁照抄参考词句）；\n"
                "3. 长度 18~34 个汉字，不要加书名号、不要加引号、禁用「在这场人生的旅途中」类 AI 套话。\n"
                '只输出 JSON：{"title":"...","verdict":"..."}'
            )
            try:
                resp = await self.llm.chat_json(
                    "你是《人生岔路口》的文学首席策展与判词官，擅长为一整段人生抉择拟定诗意动人的题名，并用一句话点破全篇宿命与余味。",
                    prompt,
                    temperature=0.82,
                    max_tokens=420,
                    required_keys=("verdict",),
                    **_prefer_deepseek_kwargs(self.llm.chat_json),
                )
                cand_title = str((resp or {}).get("title") or "").strip().strip("《》「」『』\"'。，、 \n\r")
                cand_title = re.sub(r"\s+", " ", cand_title)
                cand_verdict = str((resp or {}).get("verdict") or "").strip().strip("「」『』\"' \n\r")
                cand_verdict = re.sub(r"\s+", " ", cand_verdict)
                valid_title = 2 <= len(cand_title) <= 18
                valid_verdict = 8 <= len(cand_verdict) <= 64
                if valid_title or valid_verdict:
                    async with self.run_lock(run.run_id):
                        if valid_title:
                            run.share_title = cand_title
                            title = cand_title
                        if valid_verdict:
                            run.share_verdict = cand_verdict
                            verdict = cand_verdict
                    await self._persist_run(run)
                    verdict_source = "llm" if valid_verdict else verdict_source
                else:
                    verdict_source = "fallback"
                    verdict_error = f"大模型返回判词长度异常（{len(cand_verdict)} 字）"
            except Exception as exc:  # noqa: BLE001
                verdict_source = "fallback"
                verdict_error = str(exc) or type(exc).__name__
                logger.warning("生成诗意书名与通关判词失败，回退结局摘句: %s", exc)
        elif not verdict and (self.llm is None or not getattr(self.llm, "is_live", False)):
            verdict_error = "未检测到可用的实时大模型配置"

        if not verdict:
            verdict = ending_quotes[0] if ending_quotes else "有些路不是想明白了才走，而是迈出第一步才看见方向。"

        candidate_quotes: list[str] = []
        for q in (verdict, *ending_quotes):
            item = str(q or "").strip()
            if item and item not in candidate_quotes:
                candidate_quotes.append(item)
            if len(candidate_quotes) >= 4:
                break

        return {
            "run_id": run.run_id,
            "title": title,
            "genre": genre_id,
            "genre_label": g_label,
            "tone": tone,
            "theme": theme,
            "cover_url": cover_url,
            "completed_at": (run.last_played_at or run.updated_at).isoformat(),
            "stage_count": max(len(history), int(meta.get("current_stage") or 0) + 1),
            "choice_trail": choice_trail,
            "verdict": verdict,
            "verdict_source": verdict_source,
            "verdict_error": verdict_error,
            "candidate_quotes": candidate_quotes,
            "ending_excerpt": clean_end[:160] + ("…" if len(clean_end) > 160 else ""),
        }
